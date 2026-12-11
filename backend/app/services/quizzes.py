"""Quiz generation, taking, grading, and attempt history service.

Quiz generation uses three short database transactions so no connection or row lock is held
while waiting on external embedding or chat models:
  Tx 1 (read): verify ownership/scope, sample ready chunks (when no topic) or commit before
               embedding a topic query.
  Tx 2 (read, topic mode only): retrieve ranked passages, then commit before calling the LLM.
  Tx 3 (write): lock workspaces, re-verify workspace/documents/chunk IDs, persist quiz & questions.
"""

import math
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

import psycopg
import structlog
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    UnprocessableContentError,
)
from app.core.metrics import LLM_REQUEST_DURATION, LLM_TOKENS, RETRIEVAL_DURATION
from app.core.timing import to_ms
from app.documents.text import STOPWORDS_EN, STOPWORDS_RU, shorten, word_matches
from app.llm.base import (
    EmbeddingProvider,
    LLMProvider,
    ProviderError,
    ProviderRequestError,
    ProviderUnavailableError,
    QuizContextPassage,
    QuizRequest,
    QuizResult,
)
from app.llm.schemas import NormalizedQuizQuestion, normalize_quiz
from app.models.quiz import QUIZ_TITLE_MAX_LENGTH, Quiz
from app.models.quiz_answer import QuizAnswer
from app.models.quiz_attempt import MAX_SCORE_PERCENT, QuizAttempt
from app.models.quiz_question import QuizQuestion
from app.models.user import User
from app.models.workspace import Workspace
from app.rag.citations import clean_chat_text
from app.rag.query import MAX_EMBEDDING_QUERY_CHARS, build_chat_keyword_query
from app.rag.retriever import Retriever
from app.rag.service import _effective_retrieval_mode
from app.rag.vector_store import VectorStore
from app.repositories.quizzes import QuizRepository, QuizSummary
from app.repositories.workspaces import WorkspaceRepository
from app.schemas.quizzes import QuizAnswerSubmitItem, QuizCreateRequest
from app.services.documents import document_not_found
from app.services.workspaces import workspace_not_found

logger = structlog.get_logger(__name__)

QUIZ_CONTEXT_MAX_CHUNKS: Final = 12
QUIZ_MAX_CONTEXT_CHARS: Final = 16_000
MAX_ATTEMPTS_PER_QUIZ: Final = 100
QUIZ_PROXY_BUDGET_SECONDS: Final = 26.0
QUIZ_WORKSPACE_FOREIGN_KEY: Final = "fk_quizzes_workspace_id_workspaces"
QUIZ_RECENT_ATTEMPTS_LIMIT: Final = 10

MIN_QUIZ_RETRY_AFTER_SECONDS: Final = 1
DEFAULT_QUIZ_RETRY_AFTER_SECONDS: Final = 30
MAX_QUIZ_RETRY_AFTER_SECONDS: Final = 300

_QUERY_EMBEDDING_OPERATION: Final = "query_embedding"
_QUIZ_OPERATION: Final = "quiz"
_PROMPT_KIND: Final = "prompt"
_COMPLETION_KIND: Final = "completion"
_MIN_MATCH_WORD_CHARS: Final = 2
_STOPWORDS: Final = STOPWORDS_EN | STOPWORDS_RU

_QUIZ_NOT_FOUND_MESSAGE: Final = "The quiz was not found."
_QUIZ_QUESTION_NOT_FOUND_MESSAGE: Final = "The quiz question was not found."
_QUIZ_ATTEMPT_NOT_FOUND_MESSAGE: Final = "The quiz attempt was not found."
_QUIZ_NO_READY_DOCUMENTS_MESSAGE: Final = (
    "This workspace has no ready documents to generate a quiz from."
)
_QUIZ_NO_MATCHING_PASSAGES_MESSAGE: Final = (
    "No passages matching this topic were found in the selected materials."
)
_QUIZ_ATTEMPT_COMPLETED_MESSAGE: Final = "This quiz attempt has already been completed."
_QUIZ_ATTEMPT_INCOMPLETE_MESSAGE: Final = (
    "All questions must be answered before submitting the quiz."
)
_QUIZ_ATTEMPT_LIMIT_MESSAGE: Final = "This quiz has reached the maximum number of attempts."
_QUIZ_UNAVAILABLE_MESSAGE: Final = (
    "The AI quiz service is temporarily unavailable. Try again later."
)
_QUIZ_QUOTA_EXCEEDED_MESSAGE: Final = "The AI provider quota has been exceeded."
_QUIZ_INVALID_OUTPUT_MESSAGE: Final = "The AI provider returned an invalid quiz format. Try again."


class _ChunkLike(Protocol):
    @property
    def chunk_id(self) -> uuid.UUID: ...

    @property
    def document_title(self) -> str: ...

    @property
    def heading(self) -> str | None: ...

    @property
    def page_start(self) -> int | None: ...

    @property
    def page_end(self) -> int | None: ...

    @property
    def content(self) -> str: ...


@dataclass(frozen=True, slots=True)
class _PackedSource:
    chunk_id: uuid.UUID
    passage: QuizContextPassage
    tokens: frozenset[str]


@dataclass(frozen=True, slots=True)
class QuizAttemptData:
    attempt: QuizAttempt
    answers: list[QuizAnswer]
    questions: list[QuizQuestion]


@dataclass(frozen=True, slots=True)
class QuizDetailData:
    summary: QuizSummary
    questions: list[QuizQuestion]
    active_attempt: QuizAttemptData | None
    recent_attempts: list[QuizAttempt]


@dataclass(frozen=True, slots=True)
class QuizAnswerProgressData:
    attempt_id: uuid.UUID
    question_id: uuid.UUID
    selected_answer: int
    answered_count: int
    total_questions: int
    answered_at: datetime


def quiz_not_found() -> NotFoundError:
    """The error for a quiz that does not exist or belongs to another user."""
    return NotFoundError(_QUIZ_NOT_FOUND_MESSAGE, code="quiz_not_found")


def quiz_question_not_found() -> NotFoundError:
    """The error for a question that does not belong to the requested quiz."""
    return NotFoundError(_QUIZ_QUESTION_NOT_FOUND_MESSAGE, code="quiz_question_not_found")


def quiz_attempt_not_found() -> NotFoundError:
    """The error for an attempt that does not exist or belongs to another quiz or user."""
    return NotFoundError(_QUIZ_ATTEMPT_NOT_FOUND_MESSAGE, code="quiz_attempt_not_found")


def quiz_no_ready_documents() -> ConflictError:
    return ConflictError(_QUIZ_NO_READY_DOCUMENTS_MESSAGE, code="quiz_no_ready_documents")


def quiz_no_matching_passages() -> ConflictError:
    return ConflictError(_QUIZ_NO_MATCHING_PASSAGES_MESSAGE, code="quiz_no_matching_passages")


def quiz_attempt_already_completed() -> ConflictError:
    return ConflictError(_QUIZ_ATTEMPT_COMPLETED_MESSAGE, code="quiz_attempt_already_completed")


def quiz_attempt_incomplete() -> ConflictError:
    return ConflictError(_QUIZ_ATTEMPT_INCOMPLETE_MESSAGE, code="quiz_attempt_incomplete")


def quiz_attempt_limit_reached() -> ConflictError:
    return ConflictError(_QUIZ_ATTEMPT_LIMIT_MESSAGE, code="quiz_attempt_limit_reached")


def _violated_constraint(error: IntegrityError) -> str | None:
    if isinstance(error.orig, psycopg.Error):
        return error.orig.diag.constraint_name
    return None


def _clamped_retry_after(retry_after_seconds: float | None) -> int:
    if retry_after_seconds is None or not math.isfinite(retry_after_seconds):
        return DEFAULT_QUIZ_RETRY_AFTER_SECONDS
    seconds = math.ceil(retry_after_seconds)
    return max(MIN_QUIZ_RETRY_AFTER_SECONDS, min(MAX_QUIZ_RETRY_AFTER_SECONDS, seconds))


def _quiz_provider_error(error: ProviderError) -> ServiceUnavailableError:
    if isinstance(error, ProviderUnavailableError):
        retry_after = _clamped_retry_after(error.retry_after_seconds)
        return ServiceUnavailableError(
            _QUIZ_UNAVAILABLE_MESSAGE,
            code="quiz_unavailable",
            headers={"Retry-After": str(retry_after)},
        )
    if error.code == "ai_quota_exceeded":
        return ServiceUnavailableError(_QUIZ_QUOTA_EXCEEDED_MESSAGE, code="quiz_quota_exceeded")
    if error.code == "ai_invalid_output":
        return ServiceUnavailableError(_QUIZ_INVALID_OUTPUT_MESSAGE, code="quiz_invalid_output")
    return ServiceUnavailableError(_QUIZ_UNAVAILABLE_MESSAGE, code="quiz_unavailable")


def _normalize_topic(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = " ".join(clean_chat_text(raw).split())
    return cleaned or None


def _auto_quiz_title(topic: str | None, workspace_name: str) -> str:
    base = topic or workspace_name
    return shorten(f"{base} — Quiz", QUIZ_TITLE_MAX_LENGTH)


def _match_tokens(text: str) -> frozenset[str]:
    tokens: set[str] = set()
    for match in word_matches(text):
        folded = match.group().casefold().replace("ё", "\u0435")
        if len(folded) >= _MIN_MATCH_WORD_CHARS and folded not in _STOPWORDS:
            tokens.add(folded)
    return frozenset(tokens)


def _pack_context(
    chunks: Sequence[_ChunkLike], *, max_chars: int = QUIZ_MAX_CONTEXT_CHARS
) -> list[_PackedSource]:
    """Pack selected chunks into S1..Sn passages within max_chars."""
    if not chunks:
        return []
    first = chunks[0]
    first_content = (
        shorten(first.content, max_chars) if len(first.content) > max_chars else first.content
    )
    packed = [
        _PackedSource(
            chunk_id=first.chunk_id,
            passage=QuizContextPassage(
                label="S1",
                document_title=first.document_title,
                heading=first.heading,
                page_start=first.page_start,
                page_end=first.page_end,
                content=first_content,
            ),
            tokens=_match_tokens(f"{first.heading or ''} {first.content}"),
        )
    ]
    total_chars = len(first_content)
    for rank, chunk in enumerate(chunks[1:], start=2):
        if total_chars + len(chunk.content) > max_chars:
            break
        packed.append(
            _PackedSource(
                chunk_id=chunk.chunk_id,
                passage=QuizContextPassage(
                    label=f"S{rank}",
                    document_title=chunk.document_title,
                    heading=chunk.heading,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    content=chunk.content,
                ),
                tokens=_match_tokens(f"{chunk.heading or ''} {chunk.content}"),
            )
        )
        total_chars += len(chunk.content)
    return packed


def _resolve_source_chunk_id(
    question: NormalizedQuizQuestion, sources: Sequence[_PackedSource]
) -> uuid.UUID | None:
    if not sources:
        return None
    q_tokens = _match_tokens(
        f"{question.question} {question.explanation} {question.options[question.correct_answer]}"
    )
    if not q_tokens:
        return None
    best_chunk_id: uuid.UUID | None = None
    best_overlap = 0
    for source in sources:
        overlap = len(q_tokens & source.tokens)
        if overlap > best_overlap:
            best_overlap = overlap
            best_chunk_id = source.chunk_id
    return best_chunk_id


class QuizService:
    """Manages quiz generation, attempts, answer persistence, grading and history."""

    def __init__(  # noqa: PLR0913, PLR0917 -- injected session, settings, AI providers and clocks
        self,
        session: Session,
        settings: Settings,
        embedder: EmbeddingProvider,
        llm: LLMProvider,
        clock: Callable[[], datetime] = utcnow,
        monotonic_clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._session = session
        self._settings = settings
        self._embedder = embedder
        self._llm = llm
        self._clock = clock
        self._monotonic = monotonic_clock
        self._quizzes = QuizRepository(session)
        self._workspaces = WorkspaceRepository(session)
        self._store = VectorStore(session)

    def generate_quiz(self, *, user: User, request: QuizCreateRequest) -> QuizDetailData:
        topic = _normalize_topic(request.topic)
        document_ids = list(request.document_ids) if request.document_ids is not None else None

        # Tx 1 (read): ownership, document scope and ready-document check.
        workspace = self._workspaces.get_for_owner(request.workspace_id, user.id)
        if workspace is None:
            raise workspace_not_found()
        user_id = user.id
        workspace_id = workspace.id
        if document_ids is not None:
            self._require_workspace_documents(workspace_id, document_ids)
        scope = self._store.scope(
            workspace_id,
            embedding_model=self._embedder.model_name,
            document_ids=document_ids,
        )
        if scope.ready_documents == 0:
            self._session.commit()
            raise quiz_no_ready_documents()

        budget = min(
            QUIZ_PROXY_BUDGET_SECONDS,
            self._settings.quiz_embedding_timeout_seconds + self._settings.quiz_llm_timeout_seconds,
        )
        deadline = self._monotonic() + budget
        packed_sources = self._select_context_sources(
            workspace_id,
            topic=topic,
            document_ids=document_ids,
            has_fresh_embeddings=scope.ready_documents > scope.stale_documents,
        )

        # External LLM call with no open database transaction.
        result, generation_seconds = self._invoke_quiz_llm(
            workspace_id,
            sources=packed_sources,
            request=request,
            topic=topic,
            timeout_budget=min(
                self._settings.quiz_llm_timeout_seconds, max(0.0, deadline - self._monotonic())
            ),
        )
        try:
            normalized_questions = normalize_quiz(
                result.quiz, requested_count=request.question_count
            )
        except ProviderRequestError as error:
            logger.warning(
                "quiz_normalization_failed",
                workspace_id=str(workspace_id),
                error_code=error.code,
            )
            raise _quiz_provider_error(error) from error

        # Tx 3 (write): lock workspace first, re-verify workspace/docs/chunks, persist quiz.
        return self._persist_generated_quiz(
            user_id=user_id,
            workspace_id=workspace_id,
            request=request,
            topic=topic,
            document_ids=document_ids,
            packed_sources=packed_sources,
            normalized_questions=normalized_questions,
            result_model=result.model,
            generation_ms=max(0, round(to_ms(generation_seconds))),
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
        )

    def _select_context_sources(
        self,
        workspace_id: uuid.UUID,
        *,
        topic: str | None,
        document_ids: list[uuid.UUID] | None,
        has_fresh_embeddings: bool,
    ) -> list[_PackedSource]:
        if topic is None:
            sampled = self._quizzes.sample_ready_chunks(
                workspace_id, document_ids=document_ids, limit=QUIZ_CONTEXT_MAX_CHUNKS
            )
            self._session.commit()
            if not sampled:
                raise quiz_no_ready_documents()
            return _pack_context(sampled)

        self._session.commit()
        vector = self._embed_topic(workspace_id, topic) if has_fresh_embeddings else None
        retrieval_mode = _effective_retrieval_mode("hybrid", has_vector=vector is not None)
        keyword_query = build_chat_keyword_query(topic)
        retrieval_started = self._monotonic()
        chunks = Retriever(
            self._store, min_similarity=self._settings.search_min_similarity
        ).retrieve(
            workspace_id,
            keyword_query,
            vector,
            embedding_model=self._embedder.model_name,
            mode=retrieval_mode,
            limit=QUIZ_CONTEXT_MAX_CHUNKS,
            document_ids=document_ids,
        )
        self._session.commit()
        RETRIEVAL_DURATION.labels(mode=retrieval_mode).observe(
            max(0.0, self._monotonic() - retrieval_started)
        )
        if not chunks:
            raise quiz_no_matching_passages()
        return _pack_context(chunks)

    def _invoke_quiz_llm(
        self,
        workspace_id: uuid.UUID,
        *,
        sources: Sequence[_PackedSource],
        request: QuizCreateRequest,
        topic: str | None,
        timeout_budget: float,
    ) -> tuple[QuizResult, float]:
        quiz_request = QuizRequest(
            sources=tuple(item.passage for item in sources),
            question_count=request.question_count,
            difficulty=request.difficulty,
            topic=topic,
        )
        generation_started = self._monotonic()
        try:
            result = self._llm.generate_quiz(quiz_request, timeout_budget_seconds=timeout_budget)
        except ProviderError as error:
            LLM_REQUEST_DURATION.labels(operation=_QUIZ_OPERATION, outcome="error").observe(
                max(0.0, self._monotonic() - generation_started)
            )
            logger.warning(
                "quiz_generation_failed",
                workspace_id=str(workspace_id),
                error_code=error.code,
            )
            raise _quiz_provider_error(error) from error

        generation_seconds = max(0.0, self._monotonic() - generation_started)
        LLM_REQUEST_DURATION.labels(operation=_QUIZ_OPERATION, outcome="ok").observe(
            generation_seconds
        )
        LLM_TOKENS.labels(operation=_QUIZ_OPERATION, kind=_PROMPT_KIND).inc(result.prompt_tokens)
        LLM_TOKENS.labels(operation=_QUIZ_OPERATION, kind=_COMPLETION_KIND).inc(
            result.completion_tokens
        )
        return result, generation_seconds

    def _persist_generated_quiz(  # noqa: PLR0913 -- explicit persistence fields
        self,
        *,
        user_id: uuid.UUID,
        workspace_id: uuid.UUID,
        request: QuizCreateRequest,
        topic: str | None,
        document_ids: list[uuid.UUID] | None,
        packed_sources: Sequence[_PackedSource],
        normalized_questions: Sequence[NormalizedQuizQuestion],
        result_model: str,
        generation_ms: int,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> QuizDetailData:
        now = self._clock()
        self._workspaces.touch(workspace_id, now)
        locked_workspace = self._workspaces.get_for_owner(workspace_id, user_id)
        if locked_workspace is None:
            self._session.rollback()
            raise workspace_not_found()
        if document_ids is not None:
            try:
                self._require_workspace_documents(workspace_id, document_ids)
            except NotFoundError:
                self._session.rollback()
                raise

        candidate_chunk_ids = [
            _resolve_source_chunk_id(item, packed_sources) for item in normalized_questions
        ]
        existing_chunks = self._quizzes.existing_chunk_ids(
            workspace_id, [chunk_id for chunk_id in candidate_chunk_ids if chunk_id is not None]
        )

        title = (
            request.title
            if request.title is not None
            else _auto_quiz_title(topic, locked_workspace.name)
        )
        quiz = Quiz(
            workspace_id=workspace_id,
            user_id=user_id,
            title=title,
            topic=topic,
            difficulty=request.difficulty,
            question_count=len(normalized_questions),
            document_ids=document_ids,
            model=result_model,
            generation_ms=generation_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            created_at=now,
            updated_at=now,
        )
        question_models = [
            QuizQuestion(
                position=position,
                question=item.question,
                options=list(item.options),
                correct_answer=item.correct_answer,
                explanation=item.explanation,
                topic=item.topic,
                difficulty=item.difficulty,
                source_chunk_id=chunk_id if chunk_id in existing_chunks else None,
                created_at=now,
            )
            for position, (item, chunk_id) in enumerate(
                zip(normalized_questions, candidate_chunk_ids, strict=True), start=1
            )
        ]
        try:
            self._quizzes.create_quiz(quiz, question_models)
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            if _violated_constraint(exc) == QUIZ_WORKSPACE_FOREIGN_KEY:
                raise workspace_not_found() from exc
            raise

        summary = QuizSummary(
            quiz=quiz,
            workspace_name=locked_workspace.name,
            attempt_count=0,
            latest_attempt=None,
        )
        return QuizDetailData(
            summary=summary,
            questions=question_models,
            active_attempt=None,
            recent_attempts=[],
        )

    def list_quizzes(
        self,
        *,
        user: User,
        workspace_id: uuid.UUID | None,
        offset: int,
        limit: int,
    ) -> tuple[list[QuizSummary], int]:
        if (
            workspace_id is not None
            and self._workspaces.get_for_owner(workspace_id, user.id) is None
        ):
            raise workspace_not_found()
        return self._quizzes.list_for_owner(user.id, offset, limit, workspace_id=workspace_id)

    def get_quiz(self, *, user: User, quiz_id: uuid.UUID) -> QuizDetailData:
        found = self._quizzes.get_for_owner(quiz_id, user.id)
        if found is None:
            raise quiz_not_found()
        quiz, workspace_name = found
        questions = self._quizzes.list_questions(quiz.id)
        recent_attempts, attempt_count = self._quizzes.list_attempts_for_quiz(
            quiz.id, user.id, offset=0, limit=QUIZ_RECENT_ATTEMPTS_LIMIT
        )
        latest_attempt = recent_attempts[0] if recent_attempts else None
        active_row = self._quizzes.get_latest_in_progress_attempt(quiz.id, user.id)
        active_attempt = (
            QuizAttemptData(
                attempt=active_row,
                answers=self._quizzes.list_answers_for_attempt(active_row.id),
                questions=questions,
            )
            if active_row is not None
            else None
        )
        return QuizDetailData(
            summary=QuizSummary(
                quiz=quiz,
                workspace_name=workspace_name,
                attempt_count=attempt_count,
                latest_attempt=latest_attempt,
            ),
            questions=questions,
            active_attempt=active_attempt,
            recent_attempts=recent_attempts,
        )

    def delete_quiz(self, *, user: User, quiz_id: uuid.UUID) -> None:
        found = self._quizzes.get_for_owner(quiz_id, user.id)
        if found is None:
            raise quiz_not_found()
        quiz, _ = found
        # Lock workspaces before deleting quiz to match cascade lock order.
        locked_ws = self._session.execute(
            select(Workspace.id)
            .where(Workspace.id == quiz.workspace_id, Workspace.owner_id == user.id)
            .with_for_update()
        ).scalar_one_or_none()
        if locked_ws is None:
            self._session.rollback()
            raise quiz_not_found()
        if not self._quizzes.delete_for_owner(quiz_id, user.id):
            self._session.rollback()
            raise quiz_not_found()
        self._session.commit()

    def start_attempt(self, *, user: User, quiz_id: uuid.UUID) -> QuizAttemptData:
        found = self._quizzes.get_for_owner(quiz_id, user.id)
        if found is None:
            raise quiz_not_found()
        workspace_id = found[0].workspace_id

        now = self._clock()
        self._workspaces.touch(workspace_id, now)
        locked = self._quizzes.get_for_owner_for_update(quiz_id, user.id)
        if locked is None:
            self._session.rollback()
            raise quiz_not_found()
        quiz, _ = locked
        if self._quizzes.count_attempts(quiz.id) >= MAX_ATTEMPTS_PER_QUIZ:
            self._session.rollback()
            raise quiz_attempt_limit_reached()

        attempt = self._quizzes.create_attempt(
            QuizAttempt(
                quiz_id=quiz.id,
                user_id=user.id,
                status="in_progress",
                total_questions=quiz.question_count,
                answered_count=0,
                started_at=now,
                updated_at=now,
                created_at=now,
            )
        )
        quiz.updated_at = now
        self._session.commit()
        return QuizAttemptData(attempt=attempt, answers=[], questions=[])

    def list_attempts(
        self, *, user: User, quiz_id: uuid.UUID, offset: int, limit: int
    ) -> tuple[list[QuizAttempt], int]:
        if self._quizzes.get_for_owner(quiz_id, user.id) is None:
            raise quiz_not_found()
        return self._quizzes.list_attempts_for_quiz(quiz_id, user.id, offset, limit)

    def get_attempt(
        self, *, user: User, quiz_id: uuid.UUID, attempt_id: uuid.UUID
    ) -> QuizAttemptData:
        if self._quizzes.get_for_owner(quiz_id, user.id) is None:
            raise quiz_not_found()
        attempt = self._quizzes.get_attempt_for_owner(quiz_id, attempt_id, user.id)
        if attempt is None:
            raise quiz_attempt_not_found()
        answers = self._quizzes.list_answers_for_attempt(attempt.id)
        questions = self._quizzes.list_questions(quiz_id)
        return QuizAttemptData(attempt=attempt, answers=answers, questions=questions)

    def put_answer(
        self,
        *,
        user: User,
        quiz_id: uuid.UUID,
        attempt_id: uuid.UUID,
        question_id: uuid.UUID,
        selected_answer: int,
    ) -> QuizAnswerProgressData:
        found = self._quizzes.get_for_owner(quiz_id, user.id)
        if found is None:
            raise quiz_not_found()
        workspace_id = found[0].workspace_id

        now = self._clock()
        self._workspaces.touch(workspace_id, now)
        locked_quiz = self._quizzes.get_for_owner_for_update(quiz_id, user.id)
        if locked_quiz is None:
            self._session.rollback()
            raise quiz_not_found()
        quiz, _ = locked_quiz

        attempt = self._quizzes.get_attempt_for_owner_for_update(quiz.id, attempt_id, user.id)
        if attempt is None:
            self._session.rollback()
            raise quiz_attempt_not_found()
        if attempt.status != "in_progress":
            self._session.rollback()
            raise quiz_attempt_already_completed()

        question = self._quizzes.get_question_for_quiz(quiz.id, question_id)
        if question is None:
            self._session.rollback()
            raise quiz_question_not_found()

        answer = self._quizzes.upsert_answer(
            attempt_id=attempt.id,
            quiz_id=quiz.id,
            question_id=question.id,
            selected_answer=selected_answer,
            is_correct=selected_answer == question.correct_answer,
            answered_at=now,
        )
        answered_count = self._quizzes.count_answers_for_attempt(attempt.id)
        attempt.answered_count = answered_count
        attempt.updated_at = now
        quiz.updated_at = now
        self._session.commit()
        return QuizAnswerProgressData(
            attempt_id=attempt.id,
            question_id=question.id,
            selected_answer=answer.selected_answer,
            answered_count=answered_count,
            total_questions=attempt.total_questions,
            answered_at=answer.answered_at,
        )

    def submit_attempt(
        self,
        *,
        user: User,
        quiz_id: uuid.UUID,
        attempt_id: uuid.UUID,
        answers: Sequence[QuizAnswerSubmitItem] | None,
    ) -> QuizAttemptData:
        if answers is not None:
            seen_ids: set[uuid.UUID] = set()
            for item in answers:
                if item.question_id in seen_ids:
                    raise UnprocessableContentError(
                        "Duplicate question_id in answers.", code="validation_error"
                    )
                seen_ids.add(item.question_id)

        found = self._quizzes.get_for_owner(quiz_id, user.id)
        if found is None:
            raise quiz_not_found()
        workspace_id = found[0].workspace_id

        now = self._clock()
        self._workspaces.touch(workspace_id, now)
        locked_quiz = self._quizzes.get_for_owner_for_update(quiz_id, user.id)
        if locked_quiz is None:
            self._session.rollback()
            raise quiz_not_found()
        quiz, _ = locked_quiz

        attempt = self._quizzes.get_attempt_for_owner_for_update(quiz.id, attempt_id, user.id)
        if attempt is None:
            self._session.rollback()
            raise quiz_attempt_not_found()
        if attempt.status != "in_progress":
            self._session.rollback()
            raise quiz_attempt_already_completed()

        questions = self._quizzes.list_questions(quiz.id)
        questions_by_id = {question.id: question for question in questions}
        if answers:
            for item in answers:
                if item.question_id not in questions_by_id:
                    self._session.rollback()
                    raise quiz_question_not_found()
            for item in answers:
                question = questions_by_id[item.question_id]
                self._quizzes.upsert_answer(
                    attempt_id=attempt.id,
                    quiz_id=quiz.id,
                    question_id=question.id,
                    selected_answer=item.selected_answer,
                    is_correct=item.selected_answer == question.correct_answer,
                    answered_at=now,
                )

        answered_count = self._quizzes.count_answers_for_attempt(attempt.id)
        attempt.answered_count = answered_count
        if answered_count != attempt.total_questions:
            self._session.rollback()
            raise quiz_attempt_incomplete()

        saved_answers = self._quizzes.list_answers_for_attempt(attempt.id)
        correct_count = sum(
            1
            for answer in saved_answers
            if answer.selected_answer == questions_by_id[answer.question_id].correct_answer
        )
        score_percent = round(correct_count * MAX_SCORE_PERCENT / attempt.total_questions)
        self._quizzes.complete_attempt(
            attempt,
            correct_count=correct_count,
            score_percent=score_percent,
            completed_at=now,
        )
        quiz.updated_at = now
        self._session.commit()
        return QuizAttemptData(attempt=attempt, answers=saved_answers, questions=questions)

    def _embed_topic(self, workspace_id: uuid.UUID, topic: str) -> list[float] | None:
        started = self._monotonic()
        try:
            [vector] = self._embedder.embed([shorten(topic, MAX_EMBEDDING_QUERY_CHARS)])
        except ProviderError as error:
            LLM_REQUEST_DURATION.labels(
                operation=_QUERY_EMBEDDING_OPERATION, outcome="error"
            ).observe(max(0.0, self._monotonic() - started))
            logger.warning(
                "quiz_embedding_failed",
                workspace_id=str(workspace_id),
                error_code=error.code,
            )
            return None
        LLM_REQUEST_DURATION.labels(operation=_QUERY_EMBEDDING_OPERATION, outcome="ok").observe(
            max(0.0, self._monotonic() - started)
        )
        return vector

    def _require_workspace_documents(
        self, workspace_id: uuid.UUID, document_ids: Sequence[uuid.UUID]
    ) -> None:
        existing = self._quizzes.existing_document_ids(workspace_id, document_ids)
        if len(existing) != len(set(document_ids)):
            raise document_not_found()
