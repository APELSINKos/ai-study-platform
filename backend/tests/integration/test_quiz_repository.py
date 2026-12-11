import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Final

import psycopg
import pytest
from sqlalchemy import delete, event, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models.chat_session import MAX_SCOPE_DOCUMENTS
from app.models.document import Document, DocumentStatus
from app.models.document_chunk import EMBEDDING_DIMENSIONS, DocumentChunk
from app.models.quiz import MAX_QUIZ_QUESTIONS, MIN_QUIZ_QUESTIONS, Quiz
from app.models.quiz_answer import QuizAnswer
from app.models.quiz_attempt import QuizAttempt
from app.models.quiz_question import QuizQuestion
from app.models.user import User
from app.models.workspace import Workspace
from app.repositories.document_chunks import ChunkRow, DocumentChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.quizzes import QuizRepository, QuizSummary
from app.repositories.users import UserRepository
from app.repositories.workspaces import WorkspaceRepository

pytestmark = pytest.mark.integration

_NOW: Final = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
_UNIT_VECTOR: Final = [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


def _user(session: Session, email: str = "owner@example.com") -> User:
    return UserRepository(session).add(
        User(email=email, password_hash="hash", display_name="Owner")
    )


def _workspace(session: Session, owner: User, name: str = "Algorithms") -> Workspace:
    return WorkspaceRepository(session).add(Workspace(owner_id=owner.id, name=name))


def _document(
    session: Session,
    workspace: Workspace,
    *,
    title: str | None = None,
    status: DocumentStatus = "uploaded",
    created_at: datetime = _NOW,
) -> Document:
    document_id = uuid.uuid4()
    extra: dict[str, object] = {}
    if status == "ready":
        extra = {
            "chunk_count": 1,
            "embedding_model": "mock-hashing-v1",
            "processed_at": created_at,
        }
    elif status == "failed":
        extra = {"error_code": "no_text"}
    return DocumentRepository(session).add(
        Document(
            id=document_id,
            workspace_id=workspace.id,
            original_filename=f"{title or 'notes'}.md",
            content_type="text/markdown",
            size_bytes=512,
            sha256=hashlib.sha256(document_id.bytes).hexdigest(),
            storage_key=f"{workspace.id}/{document_id}.md",
            title=title,
            status=status,
            created_at=created_at,
            updated_at=created_at,
            **extra,
        )
    )


def _chunks(
    session: Session, document: Document, contents: list[str], *, heading: str | None = "Intro"
) -> list[DocumentChunk]:
    rows = [
        ChunkRow(
            chunk_index=idx,
            content=content,
            heading=heading,
            page_start=None,
            page_end=None,
            char_count=len(content),
            embedding=list(_UNIT_VECTOR),
        )
        for idx, content in enumerate(contents)
    ]
    DocumentChunkRepository(session).replace_for_document(document.id, document.workspace_id, rows)
    session.flush()
    return list(
        session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(DocumentChunk.chunk_index.asc())
        )
    )


def _quiz(
    repository: QuizRepository,
    workspace: Workspace,
    **overrides: object,
) -> tuple[Quiz, list[QuizQuestion]]:
    title = str(overrides.get("title", "Algorithms Quiz"))
    topic_raw = overrides.get("topic")
    topic = str(topic_raw) if isinstance(topic_raw, str) else None
    difficulty = str(overrides.get("difficulty", "mixed"))
    question_count_raw = overrides.get("question_count", 2)
    question_count = int(question_count_raw) if isinstance(question_count_raw, int) else 2
    document_ids_raw = overrides.get("document_ids")
    document_ids = list(document_ids_raw) if isinstance(document_ids_raw, list) else None
    updated_at_raw = overrides.get("updated_at")
    updated_at = updated_at_raw if isinstance(updated_at_raw, datetime) else _NOW
    with_questions = bool(overrides.get("with_questions", True))
    source_chunk_raw = overrides.get("source_chunk_id")
    source_chunk_id = source_chunk_raw if isinstance(source_chunk_raw, uuid.UUID) else None

    quiz = Quiz(
        id=uuid.uuid4(),
        workspace_id=workspace.id,
        user_id=workspace.owner_id,
        title=title,
        topic=topic,
        difficulty=difficulty,
        question_count=question_count,
        document_ids=document_ids,
        model="mock-chat-v1",
        generation_ms=120,
        prompt_tokens=0,
        completion_tokens=0,
        created_at=updated_at,
        updated_at=updated_at,
    )
    questions: list[QuizQuestion] = []
    if with_questions:
        for pos in range(1, question_count + 1):
            questions.append(
                QuizQuestion(
                    quiz_id=quiz.id,
                    position=pos,
                    question=f"Question {pos}?",
                    options=[
                        f"Option {pos}A",
                        f"Option {pos}B",
                        f"Option {pos}C",
                        f"Option {pos}D",
                    ],
                    correct_answer=(pos - 1) % 4,
                    explanation=f"Explanation {pos}.",
                    topic=topic or "General",
                    difficulty="medium",
                    source_chunk_id=source_chunk_id if pos == 1 else None,
                    created_at=updated_at,
                )
            )
    repository.create_quiz(quiz, questions)
    return quiz, questions


def _attempt(
    repository: QuizRepository,
    quiz: Quiz,
    **overrides: object,
) -> QuizAttempt:
    started_at_raw = overrides.get("started_at")
    started_at = started_at_raw if isinstance(started_at_raw, datetime) else _NOW
    completed_at_raw = overrides.get("completed_at")
    completed_at = completed_at_raw if isinstance(completed_at_raw, datetime) else None
    fields: dict[str, object] = {
        "quiz_id": quiz.id,
        "user_id": quiz.user_id,
        "status": "in_progress",
        "total_questions": quiz.question_count,
        "answered_count": 0,
        "correct_count": None,
        "score_percent": None,
        "started_at": started_at,
        "completed_at": completed_at,
        "created_at": started_at,
        "updated_at": completed_at or started_at,
    }
    fields.update(overrides)
    return repository.create_attempt(QuizAttempt(**fields))


def _violated_constraint(error: IntegrityError) -> str | None:
    assert isinstance(error.orig, psycopg.Error)
    return error.orig.diag.constraint_name


def test_create_quiz_and_get_for_owner_return_quiz_questions_and_workspace_name(
    db_session: Session,
) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner, "Linear Algebra")
    doc = _document(db_session, workspace, title="Matrices", status="ready")
    chunks = _chunks(db_session, doc, ["Matrix multiplication is associative."])

    quiz, questions = _quiz(
        repository,
        workspace,
        title="Matrix Basics",
        topic="Matrices",
        document_ids=[doc.id],
        question_count=2,
        source_chunk_id=chunks[0].id,
    )

    found = repository.get_for_owner(quiz.id, owner.id)
    assert found == (quiz, "Linear Algebra")
    assert repository.get_for_owner(uuid.uuid4(), owner.id) is None

    loaded_questions = repository.list_questions(quiz.id)
    assert [q.position for q in loaded_questions] == [1, 2]
    assert loaded_questions[0].id == questions[0].id
    assert loaded_questions[0].source_chunk_id == chunks[0].id
    assert repository.get_question_for_quiz(quiz.id, questions[1].id) == questions[1]
    assert repository.get_question_for_quiz(quiz.id, uuid.uuid4()) is None

    unlinked_quiz = Quiz(
        workspace_id=workspace.id,
        user_id=owner.id,
        title="Auto-linked Quiz",
        question_count=1,
        model="mock-chat-v1",
        generation_ms=10,
        updated_at=_NOW,
    )
    unlinked_question = QuizQuestion(
        position=1,
        question="Auto-linked?",
        options=["A", "B", "C", "D"],
        correct_answer=0,
        explanation="Yes.",
        topic="General",
        difficulty="easy",
    )
    repository.create_quiz(unlinked_quiz, [unlinked_question])
    assert unlinked_question.quiz_id == unlinked_quiz.id


def test_list_for_owner_returns_lateral_attempt_summary_and_count(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    ws_a = _workspace(db_session, owner, "Algorithms")
    ws_b = _workspace(db_session, owner, "Databases")

    older_quiz, _ = _quiz(repository, ws_a, title="Older", updated_at=_NOW - timedelta(days=2))
    tied_quizzes = [
        _quiz(repository, ws_b, title=f"Tied {i}", updated_at=_NOW)[0] for i in range(3)
    ]

    _attempt(
        repository,
        older_quiz,
        started_at=_NOW - timedelta(hours=2),
        status="completed",
        answered_count=2,
        correct_count=1,
        score_percent=50,
        completed_at=_NOW - timedelta(hours=1),
    )
    latest_for_older = _attempt(repository, older_quiz, started_at=_NOW)
    latest_for_tied0 = _attempt(
        repository,
        tied_quizzes[0],
        started_at=_NOW,
        status="completed",
        answered_count=2,
        correct_count=2,
        score_percent=100,
        completed_at=_NOW,
    )

    items, total = repository.list_for_owner(owner.id, offset=0, limit=10)
    expected_tied = sorted(tied_quizzes, key=lambda q: q.id, reverse=True)
    assert [item.quiz for item in items] == [*expected_tied, older_quiz]
    assert total == 4

    by_id = {item.quiz.id: item for item in items}
    assert by_id[older_quiz.id] == QuizSummary(
        quiz=older_quiz,
        workspace_name="Algorithms",
        attempt_count=2,
        latest_attempt=latest_for_older,
    )
    assert by_id[tied_quizzes[0].id] == QuizSummary(
        quiz=tied_quizzes[0],
        workspace_name="Databases",
        attempt_count=1,
        latest_attempt=latest_for_tied0,
    )
    assert by_id[tied_quizzes[1].id] == QuizSummary(
        quiz=tied_quizzes[1],
        workspace_name="Databases",
        attempt_count=0,
        latest_attempt=None,
    )


def test_list_for_owner_supports_pagination_and_workspace_filter(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    target = _workspace(db_session, owner, "Target")
    other = _workspace(db_session, owner, "Other")

    for day in range(5):
        _quiz(repository, target, title=f"Target {day}", updated_at=_NOW - timedelta(days=day))
    _quiz(repository, other, title="Other 0", updated_at=_NOW)

    page, total = repository.list_for_owner(owner.id, offset=2, limit=2, workspace_id=target.id)
    beyond, beyond_total = repository.list_for_owner(
        owner.id, offset=10, limit=2, workspace_id=target.id
    )
    all_items, all_total = repository.list_for_owner(owner.id, offset=0, limit=10)

    assert [item.quiz.title for item in page] == ["Target 2", "Target 3"]
    assert total == 5
    assert beyond == []
    assert beyond_total == 5
    assert len(all_items) == 6
    assert all_total == 6


def test_owner_isolation_hides_another_users_quizzes_and_attempts(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session, "owner@example.com")
    stranger = _user(db_session, "stranger@example.com")
    workspace = _workspace(db_session, owner, "Private")
    quiz, _ = _quiz(repository, workspace, title="Secret Quiz")
    attempt = _attempt(repository, quiz)

    assert repository.get_for_owner(quiz.id, stranger.id) is None
    assert repository.get_for_owner_for_update(quiz.id, stranger.id) is None
    assert repository.list_for_owner(stranger.id, offset=0, limit=10) == ([], 0)
    assert repository.list_for_owner(
        stranger.id, offset=0, limit=10, workspace_id=workspace.id
    ) == ([], 0)
    assert repository.delete_for_owner(quiz.id, stranger.id) is False
    assert repository.get_attempt_for_owner(quiz.id, attempt.id, stranger.id) is None
    assert repository.get_attempt_for_owner_for_update(quiz.id, attempt.id, stranger.id) is None
    assert repository.get_latest_in_progress_attempt(quiz.id, stranger.id) is None
    assert repository.list_attempts_for_quiz(quiz.id, stranger.id, offset=0, limit=10) == ([], 0)


def test_cross_tenant_quiz_and_attempt_inserts_are_rejected_by_composite_fks(
    db_session: Session,
) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session, "owner@example.com")
    stranger = _user(db_session, "stranger@example.com")
    workspace = _workspace(db_session, owner)
    quiz, _ = _quiz(repository, workspace)

    with pytest.raises(IntegrityError) as caught_quiz:
        repository.create_quiz(
            Quiz(
                workspace_id=workspace.id,
                user_id=stranger.id,
                title="Cross-tenant",
                question_count=1,
                model="mock-chat-v1",
                generation_ms=10,
                updated_at=_NOW,
            ),
            [],
        )
    assert _violated_constraint(caught_quiz.value) == "fk_quizzes_workspace_id_workspaces"
    db_session.rollback()

    owner = _user(db_session, "owner2@example.com")
    stranger = _user(db_session, "stranger2@example.com")
    workspace = _workspace(db_session, owner)
    quiz, _ = _quiz(repository, workspace)

    with pytest.raises(IntegrityError) as caught_attempt:
        repository.create_attempt(
            QuizAttempt(
                quiz_id=quiz.id,
                user_id=stranger.id,
                total_questions=quiz.question_count,
                started_at=_NOW,
                updated_at=_NOW,
            )
        )
    assert _violated_constraint(caught_attempt.value) == "fk_quiz_attempts_quiz_id_quizzes"


def test_quiz_answer_composite_fk_blocks_question_from_another_quiz(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner)
    quiz_a, _ = _quiz(repository, workspace, title="Quiz A")
    _, questions_b = _quiz(repository, workspace, title="Quiz B")
    attempt_a = _attempt(repository, quiz_a)

    with pytest.raises(IntegrityError) as caught:
        repository.upsert_answer(
            attempt_id=attempt_a.id,
            quiz_id=quiz_a.id,
            question_id=questions_b[0].id,
            selected_answer=0,
            is_correct=True,
            answered_at=_NOW,
        )

    assert _violated_constraint(caught.value) == "fk_quiz_answers_question_id_quiz_questions"


def test_quiz_constraints_enforce_bounds_and_valid_values(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner)

    valid_min, _ = _quiz(
        repository,
        workspace,
        title="Min",
        question_count=MIN_QUIZ_QUESTIONS,
        document_ids=[uuid.uuid4()],
    )
    valid_max, _ = _quiz(
        repository,
        workspace,
        title="Max",
        question_count=MAX_QUIZ_QUESTIONS,
        document_ids=[uuid.uuid4() for _ in range(MAX_SCOPE_DOCUMENTS)],
    )
    assert valid_min.question_count == MIN_QUIZ_QUESTIONS
    assert valid_max.question_count == MAX_QUIZ_QUESTIONS

    bad_cases: list[tuple[dict[str, object], str]] = [
        ({"title": ""}, "ck_quizzes_title_non_empty"),
        ({"topic": ""}, "ck_quizzes_topic_non_empty"),
        ({"difficulty": "impossible"}, "ck_quizzes_difficulty_valid"),
        ({"question_count": 0}, "ck_quizzes_question_count_range"),
        ({"question_count": MAX_QUIZ_QUESTIONS + 1}, "ck_quizzes_question_count_range"),
        ({"document_ids": []}, "ck_quizzes_document_ids_valid"),
        (
            {"document_ids": [uuid.uuid4() for _ in range(MAX_SCOPE_DOCUMENTS + 1)]},
            "ck_quizzes_document_ids_valid",
        ),
        ({"generation_ms": -1}, "ck_quizzes_generation_ms_non_negative"),
        ({"prompt_tokens": -1}, "ck_quizzes_prompt_tokens_non_negative"),
        ({"completion_tokens": -1}, "ck_quizzes_completion_tokens_non_negative"),
    ]
    for overrides, expected_constraint in bad_cases:
        nested = db_session.begin_nested()
        fields: dict[str, object] = {
            "workspace_id": workspace.id,
            "user_id": owner.id,
            "title": "Valid",
            "question_count": 5,
            "model": "mock-chat-v1",
            "generation_ms": 0,
            "updated_at": _NOW,
        }
        fields.update(overrides)
        with pytest.raises(IntegrityError) as caught:
            repository.create_quiz(Quiz(**fields), [])
        assert _violated_constraint(caught.value) == expected_constraint
        nested.rollback()


def test_question_attempt_and_answer_constraints(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner)
    quiz, questions = _quiz(repository, workspace, question_count=2)

    bad_question_cases: list[tuple[dict[str, object], str]] = [
        ({"position": 0}, "ck_quiz_questions_position_positive"),
        ({"question": ""}, "ck_quiz_questions_question_non_empty"),
        ({"options": ["A", "B", "C"]}, "ck_quiz_questions_options_four_items"),
        ({"correct_answer": 4}, "ck_quiz_questions_correct_answer_range"),
        ({"correct_answer": -1}, "ck_quiz_questions_correct_answer_range"),
        ({"explanation": ""}, "ck_quiz_questions_explanation_non_empty"),
        ({"topic": ""}, "ck_quiz_questions_topic_non_empty"),
        ({"difficulty": "mixed"}, "ck_quiz_questions_difficulty_valid"),
    ]
    for overrides, expected_constraint in bad_question_cases:
        nested = db_session.begin_nested()
        fields: dict[str, object] = {
            "quiz_id": quiz.id,
            "position": 3,
            "question": "Q3?",
            "options": ["A", "B", "C", "D"],
            "correct_answer": 0,
            "explanation": "Exp",
            "topic": "Topic",
            "difficulty": "easy",
        }
        fields.update(overrides)
        db_session.add(QuizQuestion(**fields))
        with pytest.raises(IntegrityError) as caught:
            db_session.flush()
        assert _violated_constraint(caught.value) == expected_constraint
        nested.rollback()

    bad_attempt_cases: list[tuple[dict[str, object], str]] = [
        ({"status": "abandoned"}, "ck_quiz_attempts_status_valid"),
        ({"total_questions": 0}, "ck_quiz_attempts_total_questions_positive"),
        ({"answered_count": -1}, "ck_quiz_attempts_answered_count_valid"),
        ({"answered_count": 3}, "ck_quiz_attempts_answered_count_valid"),
        (
            {
                "status": "completed",
                "correct_count": 2,
                "score_percent": 101,
                "completed_at": _NOW,
            },
            "ck_quiz_attempts_score_percent_valid",
        ),
        (
            {
                "status": "completed",
                "correct_count": None,
                "score_percent": 50,
                "completed_at": _NOW,
            },
            "ck_quiz_attempts_completed_has_score",
        ),
        (
            {"status": "in_progress", "correct_count": 1},
            "ck_quiz_attempts_in_progress_no_score",
        ),
    ]
    for overrides, expected_constraint in bad_attempt_cases:
        nested = db_session.begin_nested()
        fields = {
            "quiz_id": quiz.id,
            "user_id": owner.id,
            "status": "in_progress",
            "total_questions": 2,
            "answered_count": 0,
            "started_at": _NOW,
            "updated_at": _NOW,
        }
        fields.update(overrides)
        with pytest.raises(IntegrityError) as caught:
            repository.create_attempt(QuizAttempt(**fields))
        assert _violated_constraint(caught.value) == expected_constraint
        nested.rollback()

    attempt = _attempt(repository, quiz)
    with pytest.raises(IntegrityError) as caught_ans:
        repository.upsert_answer(
            attempt_id=attempt.id,
            quiz_id=quiz.id,
            question_id=questions[0].id,
            selected_answer=4,
            is_correct=False,
            answered_at=_NOW,
        )
    assert _violated_constraint(caught_ans.value) == "ck_quiz_answers_selected_answer_range"


def test_sample_ready_chunks_round_robin_and_existing_ids(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    ws = _workspace(db_session, owner)
    other_ws = _workspace(db_session, owner, "Other")

    doc_a = _document(db_session, ws, title="Doc A", status="ready", created_at=_NOW)
    doc_b = _document(
        db_session, ws, title="Doc B", status="ready", created_at=_NOW + timedelta(seconds=1)
    )
    doc_pending = _document(
        db_session, ws, title="Pending", status="uploaded", created_at=_NOW + timedelta(seconds=2)
    )
    doc_other = _document(db_session, other_ws, title="Foreign", status="ready", created_at=_NOW)

    chunks_a = _chunks(db_session, doc_a, ["A0", "A1", "A2"])
    chunks_b = _chunks(db_session, doc_b, ["B0"])
    chunks_pending = _chunks(db_session, doc_pending, ["P0"])
    chunks_other = _chunks(db_session, doc_other, ["O0"])

    sampled = repository.sample_ready_chunks(ws.id, limit=10)
    assert [chunk.content for chunk in sampled] == ["A0", "B0", "A1", "A2"]
    assert [chunk.document_title for chunk in sampled] == ["Doc A", "Doc B", "Doc A", "Doc A"]

    scoped = repository.sample_ready_chunks(ws.id, document_ids=[doc_b.id], limit=10)
    assert [chunk.content for chunk in scoped] == ["B0"]
    assert repository.sample_ready_chunks(ws.id, document_ids=[], limit=10) == []
    assert repository.sample_ready_chunks(ws.id, limit=0) == []

    found_docs = repository.existing_document_ids(
        ws.id, [doc_a.id, doc_other.id, uuid.uuid4(), doc_a.id]
    )
    assert found_docs == {doc_a.id}

    found_chunks = repository.existing_chunk_ids(
        ws.id, [chunks_a[0].id, chunks_b[0].id, chunks_pending[0].id, chunks_other[0].id]
    )
    assert found_chunks == {chunks_a[0].id, chunks_b[0].id, chunks_pending[0].id}


def test_source_chunk_delete_sets_null_and_workspace_delete_cascades_all(
    db_session: Session,
) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    ws_removed = _workspace(db_session, owner, "Removed")
    ws_kept = _workspace(db_session, owner, "Kept")

    doc = _document(db_session, ws_removed, title="Source", status="ready")
    chunks = _chunks(db_session, doc, ["Chunk content."])

    quiz_removed, q_removed = _quiz(
        repository, ws_removed, title="Removed Quiz", source_chunk_id=chunks[0].id
    )
    attempt_removed = _attempt(repository, quiz_removed)
    repository.upsert_answer(
        attempt_id=attempt_removed.id,
        quiz_id=quiz_removed.id,
        question_id=q_removed[0].id,
        selected_answer=0,
        is_correct=True,
        answered_at=_NOW,
    )

    quiz_kept, q_kept = _quiz(repository, ws_kept, title="Kept Quiz")
    attempt_kept = _attempt(repository, quiz_kept)
    repository.upsert_answer(
        attempt_id=attempt_kept.id,
        quiz_id=quiz_kept.id,
        question_id=q_kept[0].id,
        selected_answer=0,
        is_correct=True,
        answered_at=_NOW,
    )

    DocumentRepository(db_session).delete(doc)
    db_session.expire_all()
    reloaded_question = repository.get_question_for_quiz(quiz_removed.id, q_removed[0].id)
    assert reloaded_question is not None
    assert reloaded_question.source_chunk_id is None

    WorkspaceRepository(db_session).delete(ws_removed)
    assert db_session.scalars(select(Quiz.id)).all() == [quiz_kept.id]
    assert db_session.scalars(select(QuizQuestion.quiz_id).distinct()).all() == [quiz_kept.id]
    assert db_session.scalars(select(QuizAttempt.id)).all() == [attempt_kept.id]
    assert db_session.scalars(select(QuizAnswer.attempt_id)).all() == [attempt_kept.id]


def test_upsert_answer_ordering_count_and_complete_attempt(db_session: Session) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner)
    quiz, questions = _quiz(repository, workspace, question_count=3)
    attempt = _attempt(repository, quiz)

    assert repository.count_attempts(quiz.id) == 1
    assert repository.get_latest_in_progress_attempt(quiz.id, owner.id) == attempt
    assert repository.count_answers_for_attempt(attempt.id) == 0

    # Answer out of question position order and update an existing answer.
    repository.upsert_answer(
        attempt_id=attempt.id,
        quiz_id=quiz.id,
        question_id=questions[2].id,
        selected_answer=1,
        is_correct=False,
        answered_at=_NOW,
    )
    repository.upsert_answer(
        attempt_id=attempt.id,
        quiz_id=quiz.id,
        question_id=questions[0].id,
        selected_answer=1,
        is_correct=False,
        answered_at=_NOW + timedelta(seconds=1),
    )
    updated_first = repository.upsert_answer(
        attempt_id=attempt.id,
        quiz_id=quiz.id,
        question_id=questions[0].id,
        selected_answer=0,
        is_correct=True,
        answered_at=_NOW + timedelta(seconds=2),
    )

    assert updated_first.selected_answer == 0
    assert updated_first.is_correct is True
    assert repository.count_answers_for_attempt(attempt.id) == 2

    ordered = repository.list_answers_for_attempt(attempt.id)
    assert [ans.question_id for ans in ordered] == [questions[0].id, questions[2].id]

    attempt.answered_count = 2
    completed = repository.complete_attempt(
        attempt,
        correct_count=1,
        score_percent=33,
        completed_at=_NOW + timedelta(minutes=1),
    )
    assert completed.status == "completed"
    assert completed.correct_count == 1
    assert completed.score_percent == 33
    assert repository.get_latest_in_progress_attempt(quiz.id, owner.id) is None

    attempts_page, total_attempts = repository.list_attempts_for_quiz(
        quiz.id, owner.id, offset=0, limit=10
    )
    assert attempts_page == [completed]
    assert total_attempts == 1


def test_for_update_methods_refresh_stale_columns_and_emit_targeted_locks(
    db_session: Session,
) -> None:
    repository = QuizRepository(db_session)
    owner = _user(db_session)
    workspace = _workspace(db_session, owner, "Original")
    quiz, _ = _quiz(repository, workspace, title="Initial Quiz")
    attempt = _attempt(repository, quiz)

    db_session.execute(
        text("UPDATE quizzes SET title = :title WHERE id = :id"),
        {"title": "Updated Quiz", "id": quiz.id},
    )
    db_session.execute(
        text("UPDATE quiz_attempts SET answered_count = 1 WHERE id = :id"),
        {"id": attempt.id},
    )

    executed_sql: list[str] = []

    def _capture_sql(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        executed_sql.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _capture_sql)
    try:
        locked_quiz = repository.get_for_owner_for_update(quiz.id, owner.id)
        locked_attempt = repository.get_attempt_for_owner_for_update(quiz.id, attempt.id, owner.id)
    finally:
        event.remove(connection, "before_cursor_execute", _capture_sql)

    assert locked_quiz is not None
    assert locked_quiz[0].title == "Updated Quiz"
    assert locked_attempt is not None
    assert locked_attempt.answered_count == 1
    assert any("FOR UPDATE OF quizzes" in sql for sql in executed_sql)
    assert any("FOR UPDATE OF quiz_attempts" in sql for sql in executed_sql)


@pytest.mark.usefixtures("_migrated_database")
def test_for_update_locks_only_targeted_table(database_url: str) -> None:
    engine = get_engine(database_url)
    email = f"quiz-lock-{uuid.uuid4()}@example.com"
    owner_id: uuid.UUID | None = None
    try:
        with Session(engine, expire_on_commit=False) as setup:
            owner = _user(setup, email)
            workspace = _workspace(setup, owner, "Concurrency")
            quiz, _ = _quiz(QuizRepository(setup), workspace)
            attempt = _attempt(QuizRepository(setup), quiz)
            owner_id = owner.id
            workspace_id = workspace.id
            quiz_id = quiz.id
            attempt_id = attempt.id
            setup.commit()

        with (
            Session(engine, expire_on_commit=False) as holder,
            Session(engine, expire_on_commit=False) as observer,
        ):
            assert (
                QuizRepository(holder).get_attempt_for_owner_for_update(
                    quiz_id, attempt_id, owner_id
                )
                is not None
            )

            # Workspaces and quizzes stay unlocked when only locking quiz_attempts.
            assert (
                observer.execute(
                    text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE NOWAIT"),
                    {"id": workspace_id},
                ).scalar_one()
                == workspace_id
            )
            assert (
                observer.execute(
                    text("SELECT id FROM quizzes WHERE id = :id FOR UPDATE NOWAIT"),
                    {"id": quiz_id},
                ).scalar_one()
                == quiz_id
            )

            with pytest.raises(OperationalError) as caught:
                observer.execute(
                    text("SELECT id FROM quiz_attempts WHERE id = :id FOR UPDATE NOWAIT"),
                    {"id": attempt_id},
                )
            assert isinstance(caught.value.orig, psycopg.errors.LockNotAvailable)
            observer.rollback()
            holder.rollback()
    finally:
        if owner_id is not None:
            with Session(engine) as cleanup:
                cleanup.execute(delete(User).where(User.id == owner_id))
                cleanup.commit()
