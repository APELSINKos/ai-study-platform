"""QuizService transaction boundaries, locking order, and concurrency tests."""

import hashlib
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import pytest
from sqlalchemy import Connection, Engine, delete, event, inspect, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError, NotFoundError
from app.db.session import get_engine
from app.llm.base import (
    AnalysisRequest,
    AnalysisResult,
    ChatRequest,
    ChatResult,
    ProviderUnavailableError,
    QuizRequest,
    QuizResult,
)
from app.llm.mock_provider import (
    MOCK_ANALYSIS_MODEL,
    MOCK_EMBEDDING_MODEL,
    HashingEmbeddingProvider,
    MockLLMProvider,
)
from app.llm.schemas import QuizGenerationPayload, QuizQuestionPayload
from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.quiz_attempt import QuizAttempt
from app.models.user import User
from app.models.workspace import Workspace
from app.repositories.document_chunks import ChunkRow, DocumentChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.quizzes import QuizRepository
from app.repositories.users import UserRepository
from app.repositories.workspaces import WorkspaceRepository
from app.schemas.quizzes import QuizCreateRequest
from app.services.quizzes import MAX_ATTEMPTS_PER_QUIZ, QUIZ_PROXY_BUDGET_SECONDS, QuizService

pytestmark = pytest.mark.integration

_START: Final = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
_WAIT_SECONDS: Final = 10.0
_POLL_SECONDS: Final = 0.01
_BLOCKS_ANOTHER: Final = text(
    "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE :pid = ANY (pg_blocking_pids(pid)))"
)
_LOCK_STATEMENT_RE: Final = re.compile(
    r"UPDATE workspaces\b|FOR UPDATE OF quizzes\b|FOR UPDATE OF quiz_attempts\b",
    re.IGNORECASE,
)
_DELETE_LOCK_RE: Final = re.compile(
    r"SELECT workspaces\.id\b.*FOR UPDATE\b|DELETE FROM quizzes\b",
    re.IGNORECASE | re.DOTALL,
)
_CHUNK_TEXT_1: Final = "Spaced repetition schedules reviews just before the student forgets."
_CHUNK_TEXT_2: Final = "Active recall strengthens long-term memory more than passive rereading."


class _FakeClock:
    def __init__(self, start: datetime = _START) -> None:
        self._now = start

    def __call__(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now += delta


class _SteppingClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _SpyEmbedder:
    def __init__(
        self,
        session: Session,
        *,
        clock: _SteppingClock | None = None,
        duration: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self._session = session
        self._builtin = HashingEmbeddingProvider()
        self._clock = clock
        self._duration = duration
        self.error = error
        self.calls: list[list[str]] = []
        self.in_transaction: list[bool] = []
        self.users_expired: list[list[bool]] = []

    @property
    def model_name(self) -> str:
        return MOCK_EMBEDDING_MODEL

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        self.in_transaction.append(self._session.in_transaction())
        loaded = self._session.identity_map.values()
        self.users_expired.append(
            [inspect(user).expired for user in loaded if isinstance(user, User)]
        )
        if self._clock is not None and self._duration:
            self._clock.advance(self._duration)
        if self.error is not None:
            raise self.error
        return self._builtin.embed(texts)


class _SpyLLM:
    def __init__(
        self,
        session: Session,
        *,
        clock: _SteppingClock | None = None,
        duration: float = 0.0,
        on_call: Callable[[QuizRequest], None] | None = None,
        fixed_result: QuizResult | None = None,
    ) -> None:
        self._session = session
        self._builtin = MockLLMProvider()
        self._clock = clock
        self._duration = duration
        self.on_call = on_call
        self.fixed_result = fixed_result
        self.requests: list[QuizRequest] = []
        self.timeout_budgets: list[float | None] = []
        self.in_transaction: list[bool] = []
        self.users_expired: list[list[bool]] = []

    @property
    def model_name(self) -> str:
        return MOCK_ANALYSIS_MODEL

    def analyze_document(self, request: AnalysisRequest) -> AnalysisResult:
        return self._builtin.analyze_document(request)

    def answer_question(
        self, request: ChatRequest, *, timeout_budget_seconds: float | None = None
    ) -> ChatResult:
        return self._builtin.answer_question(request, timeout_budget_seconds=timeout_budget_seconds)

    def generate_quiz(
        self, request: QuizRequest, *, timeout_budget_seconds: float | None = None
    ) -> QuizResult:
        self.requests.append(request)
        self.timeout_budgets.append(timeout_budget_seconds)
        self.in_transaction.append(self._session.in_transaction())
        loaded = self._session.identity_map.values()
        self.users_expired.append(
            [inspect(user).expired for user in loaded if isinstance(user, User)]
        )
        if self._clock is not None and self._duration:
            self._clock.advance(self._duration)
        if self.on_call is not None:
            self.on_call(request)
        if self.fixed_result is not None:
            return self.fixed_result
        return self._builtin.generate_quiz(request, timeout_budget_seconds=timeout_budget_seconds)


def _seed_workspace(
    session: Session,
    *,
    docs: Sequence[tuple[str, str]] = (("memory.md", _CHUNK_TEXT_1), ("recall.md", _CHUNK_TEXT_2)),
) -> tuple[User, Workspace, list[Document], list[uuid.UUID]]:
    owner = UserRepository(session).add(
        User(
            email=f"quiz-svc-{uuid.uuid4().hex}@example.com",
            password_hash="hash",
            display_name="Owner",
        )
    )
    workspace = WorkspaceRepository(session).add(
        Workspace(owner_id=owner.id, name="Memory Science", updated_at=_START - timedelta(days=1))
    )
    created_docs: list[Document] = []
    chunk_ids: list[uuid.UUID] = []
    for idx, (filename, text_content) in enumerate(docs):
        doc_id = uuid.uuid4()
        doc = DocumentRepository(session).add(
            Document(
                id=doc_id,
                workspace_id=workspace.id,
                original_filename=filename,
                content_type="text/markdown",
                size_bytes=256,
                sha256=hashlib.sha256(doc_id.bytes).hexdigest(),
                storage_key=f"{workspace.id}/{doc_id}.md",
                title=filename.removesuffix(".md").title(),
                status="ready",
                chunk_count=1,
                embedding_model=MOCK_EMBEDDING_MODEL,
                processed_at=_START,
                created_at=_START + timedelta(seconds=idx),
                updated_at=_START + timedelta(seconds=idx),
            )
        )
        [vector] = HashingEmbeddingProvider().embed([text_content])
        DocumentChunkRepository(session).replace_for_document(
            doc.id,
            workspace.id,
            [
                ChunkRow(
                    chunk_index=0,
                    content=text_content,
                    heading=f"Section {idx + 1}",
                    page_start=None,
                    page_end=None,
                    char_count=len(text_content),
                    embedding=vector,
                )
            ],
        )
        chunk_id = session.execute(
            select(DocumentChunk.id).where(DocumentChunk.document_id == doc.id)
        ).scalar_one()
        created_docs.append(doc)
        chunk_ids.append(chunk_id)
    session.commit()
    return owner, workspace, created_docs, chunk_ids


def test_generate_quiz_ends_transactions_before_embedder_and_llm_and_forwards_budget(
    db_session: Session, integration_settings: Settings
) -> None:
    owner, workspace, _, _ = _seed_workspace(db_session)
    mono = _SteppingClock()
    embedder = _SpyEmbedder(db_session, clock=mono, duration=1.5)
    llm = _SpyLLM(db_session, clock=mono, duration=0.25)
    service = QuizService(
        db_session,
        integration_settings,
        embedder,
        llm,
        clock=_FakeClock(),
        monotonic_clock=mono,
    )

    detail = service.generate_quiz(
        user=owner,
        request=QuizCreateRequest(
            workspace_id=workspace.id,
            topic="spaced repetition",
            question_count=3,
        ),
    )

    assert embedder.in_transaction == [False]
    assert embedder.users_expired == [[False]]
    assert llm.in_transaction == [False]
    assert llm.users_expired == [[False]]
    assert len(llm.timeout_budgets) == 1
    assert llm.timeout_budgets[0] == pytest.approx(
        min(integration_settings.quiz_llm_timeout_seconds, QUIZ_PROXY_BUDGET_SECONDS - 1.5)
    )
    assert detail.summary.quiz.question_count == 3
    assert detail.summary.quiz.title == "spaced repetition — Quiz"


def test_blank_topic_uses_sampling_and_embedding_failure_falls_back_to_keyword(
    db_session: Session, integration_settings: Settings
) -> None:
    owner, workspace, _, _ = _seed_workspace(db_session)
    embedder_sampling = _SpyEmbedder(db_session)
    llm_sampling = _SpyLLM(db_session)
    svc_sampling = QuizService(
        db_session, integration_settings, embedder_sampling, llm_sampling, clock=_FakeClock()
    )

    sampled_quiz = svc_sampling.generate_quiz(
        user=owner,
        request=QuizCreateRequest(
            workspace_id=workspace.id,
            topic="\u200b\n  ",
            question_count=2,
        ),
    )
    assert embedder_sampling.calls == []
    assert sampled_quiz.summary.quiz.topic is None
    assert sampled_quiz.summary.quiz.title == "Memory Science — Quiz"
    assert len(llm_sampling.requests[0].sources) == 2

    embedder_failing = _SpyEmbedder(db_session, error=ProviderUnavailableError("Embeddings down"))
    llm_keyword = _SpyLLM(db_session)
    svc_keyword = QuizService(
        db_session, integration_settings, embedder_failing, llm_keyword, clock=_FakeClock()
    )

    keyword_quiz = svc_keyword.generate_quiz(
        user=owner,
        request=QuizCreateRequest(
            workspace_id=workspace.id,
            topic="active recall",
            question_count=2,
        ),
    )
    assert embedder_failing.in_transaction == [False]
    assert llm_keyword.in_transaction == [False]
    assert keyword_quiz.summary.quiz.question_count == 2


def test_partial_llm_count_persists_actual_question_count(
    db_session: Session, integration_settings: Settings
) -> None:
    owner, workspace, _, _ = _seed_workspace(db_session)
    partial = QuizResult(
        quiz=QuizGenerationPayload(
            questions=[
                QuizQuestionPayload(
                    question="What slows memory decay?",
                    options=["Spaced repetition", "Cramming", "Skipping review", "Guessing"],
                    correct_answer=0,
                    explanation="Spaced repetition slows memory decay.",
                    topic="Spaced repetition",
                    difficulty="easy",
                )
            ]
        ),
        model=MOCK_ANALYSIS_MODEL,
        prompt_tokens=10,
        completion_tokens=20,
    )
    llm = _SpyLLM(db_session, fixed_result=partial)
    service = QuizService(
        db_session, integration_settings, _SpyEmbedder(db_session), llm, clock=_FakeClock()
    )

    detail = service.generate_quiz(
        user=owner,
        request=QuizCreateRequest(workspace_id=workspace.id, question_count=5),
    )

    assert detail.summary.quiz.question_count == 1
    assert len(detail.questions) == 1


def test_concurrent_chunk_deletion_sets_missing_source_chunk_id_to_none(
    db_session: Session, db_connection: Connection, integration_settings: Settings
) -> None:
    owner, workspace, docs, _ = _seed_workspace(db_session)

    def delete_first_doc_during_llm(_request: QuizRequest) -> None:
        db_connection.execute(text("DELETE FROM documents WHERE id = :id"), {"id": docs[0].id})

    llm = _SpyLLM(db_session, on_call=delete_first_doc_during_llm)
    service = QuizService(
        db_session, integration_settings, _SpyEmbedder(db_session), llm, clock=_FakeClock()
    )

    detail = service.generate_quiz(
        user=owner,
        request=QuizCreateRequest(workspace_id=workspace.id, question_count=2),
    )

    assert detail.summary.quiz.question_count == 2
    # Questions matched to the deleted document's chunk must have source_chunk_id cleared cleanly.
    surviving_chunk_ids = set(
        db_session.scalars(
            text("SELECT id FROM document_chunks WHERE workspace_id = :ws"),
            {"ws": workspace.id},
        )
    )
    for question in detail.questions:
        assert question.source_chunk_id is None or question.source_chunk_id in surviving_chunk_ids


def test_concurrent_workspace_or_scoped_doc_deletion_during_llm_rolls_back_cleanly(
    db_session: Session, db_connection: Connection, integration_settings: Settings
) -> None:
    owner, workspace, docs, _ = _seed_workspace(db_session)
    touched_before = workspace.updated_at

    def delete_scoped_doc(_request: QuizRequest) -> None:
        db_connection.execute(text("DELETE FROM documents WHERE id = :id"), {"id": docs[0].id})

    clock = _FakeClock()
    clock.advance(timedelta(minutes=10))
    svc_doc = QuizService(
        db_session,
        integration_settings,
        _SpyEmbedder(db_session),
        _SpyLLM(db_session, on_call=delete_scoped_doc),
        clock=clock,
    )
    with pytest.raises(NotFoundError) as doc_exc:
        svc_doc.generate_quiz(
            user=owner,
            request=QuizCreateRequest(
                workspace_id=workspace.id,
                document_ids=[docs[0].id],
                question_count=2,
            ),
        )
    assert doc_exc.value.code == "document_not_found"
    db_session.expire_all()
    assert workspace.updated_at == touched_before

    def delete_workspace(_request: QuizRequest) -> None:
        db_connection.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace.id})

    svc_ws = QuizService(
        db_session,
        integration_settings,
        _SpyEmbedder(db_session),
        _SpyLLM(db_session, on_call=delete_workspace),
        clock=clock,
    )
    with pytest.raises(NotFoundError) as ws_exc:
        svc_ws.generate_quiz(
            user=owner,
            request=QuizCreateRequest(workspace_id=workspace.id, question_count=2),
        )
    assert ws_exc.value.code == "workspace_not_found"


def test_create_quiz_maps_concurrent_workspace_delete_fk_error_to_404(
    db_session: Session, integration_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, workspace, _, _ = _seed_workspace(db_session)
    real_get = WorkspaceRepository.get_for_owner
    vanished = Workspace(id=workspace.id, owner_id=owner.id, name="Vanished")
    calls = 0

    def fake_get_for_owner(
        repo: WorkspaceRepository, ws_id: uuid.UUID, owner_id: uuid.UUID
    ) -> Workspace | None:
        nonlocal calls
        calls += 1
        if calls == 2:
            # Simulate workspace disappearing between Tx 3's get_for_owner and INSERT.
            db_session.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace.id})
            return vanished
        return real_get(repo, ws_id, owner_id)

    monkeypatch.setattr(WorkspaceRepository, "get_for_owner", fake_get_for_owner)
    service = QuizService(
        db_session,
        integration_settings,
        _SpyEmbedder(db_session),
        _SpyLLM(db_session),
        clock=_FakeClock(),
    )

    with pytest.raises(NotFoundError) as exc_info:
        service.generate_quiz(
            user=owner,
            request=QuizCreateRequest(workspace_id=workspace.id, question_count=2),
        )

    assert exc_info.value.code == "workspace_not_found"


def test_write_operations_acquire_locks_in_cascade_order(
    db_session: Session, integration_settings: Settings
) -> None:
    owner, _, _, _ = _seed_workspace(db_session)
    # Use a fresh workspace seeded via service so everything is committed.
    owner2, workspace2, _, _ = _seed_workspace(db_session)
    _ = owner
    service = QuizService(
        db_session,
        integration_settings,
        HashingEmbeddingProvider(),
        MockLLMProvider(),
        clock=_FakeClock(),
    )
    detail = service.generate_quiz(
        user=owner2,
        request=QuizCreateRequest(workspace_id=workspace2.id, question_count=2),
    )
    quiz_id = detail.summary.quiz.id
    q1_id = detail.questions[0].id
    q2_id = detail.questions[1].id

    connection = db_session.connection()

    def _capture_locks(target_pattern: re.Pattern[str]) -> tuple[list[str], Callable[..., None]]:
        recorded: list[str] = []

        def listener(**event_args: Any) -> None:
            for match in target_pattern.finditer(event_args["statement"]):
                recorded.append(" ".join(match.group().split()))

        event.listen(connection, "before_cursor_execute", listener, named=True)
        return recorded, listener

    recorded_start, l_start = _capture_locks(_LOCK_STATEMENT_RE)
    try:
        attempt = service.start_attempt(user=owner2, quiz_id=quiz_id)
    finally:
        event.remove(connection, "before_cursor_execute", l_start)
    assert recorded_start == ["UPDATE workspaces", "FOR UPDATE OF quizzes"]

    recorded_put, l_put = _capture_locks(_LOCK_STATEMENT_RE)
    try:
        service.put_answer(
            user=owner2,
            quiz_id=quiz_id,
            attempt_id=attempt.attempt.id,
            question_id=q1_id,
            selected_answer=0,
        )
    finally:
        event.remove(connection, "before_cursor_execute", l_put)
    assert recorded_put == [
        "UPDATE workspaces",
        "FOR UPDATE OF quizzes",
        "FOR UPDATE OF quiz_attempts",
    ]

    recorded_submit, l_submit = _capture_locks(_LOCK_STATEMENT_RE)
    try:
        service.put_answer(
            user=owner2,
            quiz_id=quiz_id,
            attempt_id=attempt.attempt.id,
            question_id=q2_id,
            selected_answer=1,
        )
        service.submit_attempt(
            user=owner2,
            quiz_id=quiz_id,
            attempt_id=attempt.attempt.id,
            answers=None,
        )
    finally:
        event.remove(connection, "before_cursor_execute", l_submit)
    assert recorded_submit == [
        "UPDATE workspaces",
        "FOR UPDATE OF quizzes",
        "FOR UPDATE OF quiz_attempts",
        "UPDATE workspaces",
        "FOR UPDATE OF quizzes",
        "FOR UPDATE OF quiz_attempts",
    ]

    recorded_del, l_del = _capture_locks(_DELETE_LOCK_RE)
    try:
        service.delete_quiz(user=owner2, quiz_id=quiz_id)
    finally:
        event.remove(connection, "before_cursor_execute", l_del)
    assert len(recorded_del) == 2
    assert "FOR UPDATE" in recorded_del[0]
    assert recorded_del[1].startswith("DELETE FROM quizzes")


# --- true two-connection concurrency --------------------------------------------


@dataclass(frozen=True, slots=True)
class _CommittedQuiz:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    quiz_id: uuid.UUID
    question_ids: tuple[uuid.UUID, uuid.UUID]


class _QuizRace:
    """Two simultaneous quiz mutations held under the first transaction's row locks."""

    def __init__(self, engine: Engine, settings: Settings, target: _CommittedQuiz) -> None:
        self._engine = engine
        self._settings = settings
        self._target = target
        self._first_in_tx = threading.Event()
        self._second_done = threading.Event()
        self._first_thread: threading.Thread | None = None
        self._first_pid: int | None = None

    def hold_the_first(self) -> None:
        if threading.current_thread() is not self._first_thread:
            return
        self._first_in_tx.set()
        deadline = time.monotonic() + _WAIT_SECONDS
        while not (self._second_done.is_set() or self._first_blocks_another()):
            if time.monotonic() > deadline:
                raise TimeoutError("The second quiz call neither finished nor waited on a lock.")
            time.sleep(_POLL_SECONDS)

    def run(
        self,
        first_fn: Callable[[QuizService, User], str],
        second_fn: Callable[[QuizService, User], str],
    ) -> tuple[str, str]:
        results: dict[str, str] = {}
        first_thread = threading.Thread(target=self._record, args=(results, "first", first_fn))
        second_thread = threading.Thread(target=self._record, args=(results, "second", second_fn))
        self._first_thread = first_thread
        first_thread.start()
        self._first_in_tx.wait(_WAIT_SECONDS)
        second_thread.start()
        for thread in (first_thread, second_thread):
            thread.join(_WAIT_SECONDS * 2)
        return results.get("first", "unfinished"), results.get("second", "unfinished")

    def _record(
        self,
        results: dict[str, str],
        name: str,
        fn: Callable[[QuizService, User], str],
    ) -> None:
        try:
            results[name] = self._exec(fn, is_first=name == "first")
        except AppError as error:
            results[name] = error.code
        except Exception as error:
            results[name] = repr(error)
        finally:
            if name == "second":
                self._second_done.set()

    def _exec(self, fn: Callable[[QuizService, User], str], *, is_first: bool) -> str:
        with self._engine.connect() as connection:
            pid: int = connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            connection.commit()
            if is_first:
                self._first_pid = pid
            with Session(bind=connection, autoflush=False, expire_on_commit=False) as session:
                user = session.get(User, self._target.user_id)
                assert user is not None
                service = QuizService(
                    session,
                    self._settings,
                    HashingEmbeddingProvider(),
                    MockLLMProvider(),
                )
                return fn(service, user)

    def _first_blocks_another(self) -> bool:
        with self._engine.connect() as connection:
            blocks: bool = connection.execute(
                _BLOCKS_ANOTHER, {"pid": self._first_pid}
            ).scalar_one()
        return blocks


@pytest.fixture
def engine(database_url: str, _migrated_database: None) -> Engine:
    return get_engine(database_url)


@pytest.fixture
def committed_quiz(engine: Engine, integration_settings: Settings) -> Iterator[_CommittedQuiz]:
    with Session(engine, expire_on_commit=False) as session:
        owner, workspace, _, _ = _seed_workspace(session)
        service = QuizService(
            session,
            integration_settings,
            HashingEmbeddingProvider(),
            MockLLMProvider(),
        )
        detail = service.generate_quiz(
            user=owner,
            request=QuizCreateRequest(workspace_id=workspace.id, question_count=2),
        )
        target = _CommittedQuiz(
            user_id=owner.id,
            workspace_id=workspace.id,
            quiz_id=detail.summary.quiz.id,
            question_ids=(detail.questions[0].id, detail.questions[1].id),
        )
    try:
        yield target
    finally:
        with Session(engine) as session:
            session.execute(delete(User).where(User.id == target.user_id))
            session.commit()


def test_two_simultaneous_start_attempts_at_limit_allow_one_and_reject_other(
    engine: Engine,
    integration_settings: Settings,
    committed_quiz: _CommittedQuiz,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Session(engine) as session:
        for i in range(MAX_ATTEMPTS_PER_QUIZ - 1):
            session.add(
                QuizAttempt(
                    quiz_id=committed_quiz.quiz_id,
                    user_id=committed_quiz.user_id,
                    status="in_progress",
                    total_questions=2,
                    answered_count=0,
                    started_at=_START + timedelta(seconds=i),
                    updated_at=_START + timedelta(seconds=i),
                    created_at=_START + timedelta(seconds=i),
                )
            )
        session.commit()

    race = _QuizRace(engine, integration_settings, committed_quiz)
    orig_create = QuizRepository.create_attempt

    def create_and_hold(repo: QuizRepository, attempt: QuizAttempt) -> QuizAttempt:
        res = orig_create(repo, attempt)
        race.hold_the_first()
        return res

    monkeypatch.setattr(QuizRepository, "create_attempt", create_and_hold)

    def _start(svc: QuizService, user: User) -> str:
        svc.start_attempt(user=user, quiz_id=committed_quiz.quiz_id)
        return "created"

    results = race.run(_start, _start)
    assert results == ("created", "quiz_attempt_limit_reached")


def test_two_simultaneous_submits_and_concurrent_puts_serialize_cleanly(
    engine: Engine,
    integration_settings: Settings,
    committed_quiz: _CommittedQuiz,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Session(engine, expire_on_commit=False) as session:
        user = session.get(User, committed_quiz.user_id)
        assert user is not None
        svc = QuizService(
            session, integration_settings, HashingEmbeddingProvider(), MockLLMProvider()
        )
        attempt = svc.start_attempt(user=user, quiz_id=committed_quiz.quiz_id).attempt

    # Concurrent PUTs on two different questions must serialize and leave answered_count == 2.
    race_put = _QuizRace(engine, integration_settings, committed_quiz)
    orig_count = QuizRepository.count_answers_for_attempt

    def count_and_hold(repo: QuizRepository, attempt_id: uuid.UUID) -> int:
        res = orig_count(repo, attempt_id)
        race_put.hold_the_first()
        return res

    monkeypatch.setattr(QuizRepository, "count_answers_for_attempt", count_and_hold)

    put_results = race_put.run(
        lambda svc, u: (
            svc.put_answer(
                user=u,
                quiz_id=committed_quiz.quiz_id,
                attempt_id=attempt.id,
                question_id=committed_quiz.question_ids[0],
                selected_answer=0,
            ),
            "put0",
        )[1],
        lambda svc, u: (
            svc.put_answer(
                user=u,
                quiz_id=committed_quiz.quiz_id,
                attempt_id=attempt.id,
                question_id=committed_quiz.question_ids[1],
                selected_answer=1,
            ),
            "put1",
        )[1],
    )
    assert put_results == ("put0", "put1")

    with Session(engine) as session:
        reloaded = session.get(QuizAttempt, attempt.id)
        assert reloaded is not None
        assert reloaded.answered_count == 2

    # Restore count_answers_for_attempt and race two simultaneous submits.
    monkeypatch.undo()
    race_submit = _QuizRace(engine, integration_settings, committed_quiz)
    orig_complete = QuizRepository.complete_attempt

    def complete_and_hold(
        repo: QuizRepository,
        att: QuizAttempt,
        *,
        correct_count: int,
        score_percent: int,
        completed_at: datetime,
    ) -> QuizAttempt:
        res = orig_complete(
            repo,
            att,
            correct_count=correct_count,
            score_percent=score_percent,
            completed_at=completed_at,
        )
        race_submit.hold_the_first()
        return res

    monkeypatch.setattr(QuizRepository, "complete_attempt", complete_and_hold)

    submit_results = race_submit.run(
        lambda svc, u: (
            svc.submit_attempt(
                user=u, quiz_id=committed_quiz.quiz_id, attempt_id=attempt.id, answers=None
            ),
            "completed",
        )[1],
        lambda svc, u: (
            svc.submit_attempt(
                user=u, quiz_id=committed_quiz.quiz_id, attempt_id=attempt.id, answers=None
            ),
            "completed",
        )[1],
    )
    assert submit_results == ("completed", "quiz_attempt_already_completed")
