import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, delete, exists, func, select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

from app.models.document import Document
from app.models.document_chunk import DocumentChunk
from app.models.quiz import Quiz
from app.models.quiz_answer import QuizAnswer
from app.models.quiz_attempt import QuizAttempt
from app.models.quiz_question import QuizQuestion
from app.models.workspace import Workspace


@dataclass(frozen=True, slots=True)
class QuizSummary:
    quiz: Quiz
    workspace_name: str
    attempt_count: int
    latest_attempt: QuizAttempt | None


@dataclass(frozen=True, slots=True)
class SampledChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    chunk_index: int
    heading: str | None
    page_start: int | None
    page_end: int | None
    content: str
    char_count: int


class QuizRepository:
    """Direct database access for quizzes, questions, attempts and answers. Never commits."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_quiz(self, quiz: Quiz, questions: Sequence[QuizQuestion]) -> Quiz:
        self._session.add(quiz)
        self._session.flush()
        if questions:
            for question in questions:
                if question.quiz_id is None:
                    question.quiz_id = quiz.id
            self._session.add_all(questions)
            self._session.flush()
        return quiz

    def get_for_owner(
        self, quiz_id: uuid.UUID, owner_id: uuid.UUID, *, for_update: bool = False
    ) -> tuple[Quiz, str] | None:
        statement = (
            select(Quiz, Workspace.name)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(
                Quiz.id == quiz_id,
                Quiz.user_id == owner_id,
                Workspace.owner_id == owner_id,
            )
        )
        if for_update:
            # Lock only quizzes (never workspaces) to preserve workspaces -> quizzes lock order.
            statement = statement.with_for_update(of=Quiz).execution_options(populate_existing=True)
        row = self._session.execute(statement).one_or_none()
        if row is None:
            return None
        return row[0], row[1]

    def get_for_owner_for_update(
        self, quiz_id: uuid.UUID, owner_id: uuid.UUID
    ) -> tuple[Quiz, str] | None:
        return self.get_for_owner(quiz_id, owner_id, for_update=True)

    def list_questions(self, quiz_id: uuid.UUID) -> list[QuizQuestion]:
        statement = (
            select(QuizQuestion)
            .where(QuizQuestion.quiz_id == quiz_id)
            .order_by(QuizQuestion.position.asc())
        )
        return list(self._session.execute(statement).scalars())

    def get_question_for_quiz(
        self, quiz_id: uuid.UUID, question_id: uuid.UUID
    ) -> QuizQuestion | None:
        statement = select(QuizQuestion).where(
            QuizQuestion.id == question_id,
            QuizQuestion.quiz_id == quiz_id,
        )
        return self._session.execute(statement).scalar_one_or_none()

    def list_for_owner(
        self,
        owner_id: uuid.UUID,
        offset: int,
        limit: int,
        *,
        workspace_id: uuid.UUID | None = None,
    ) -> tuple[list[QuizSummary], int]:
        criteria: list[ColumnElement[bool]] = [
            Quiz.user_id == owner_id,
            Workspace.owner_id == owner_id,
        ]
        if workspace_id is not None:
            criteria.append(Quiz.workspace_id == workspace_id)

        # LATERAL subqueries aggregate attempts only for the quizzes on the requested page.
        attempt_counts = (
            select(func.count().label("attempt_count"))
            .where(QuizAttempt.quiz_id == Quiz.id)
            .lateral("quiz_attempt_counts")
        )
        latest_subquery = (
            select(QuizAttempt)
            .where(QuizAttempt.quiz_id == Quiz.id)
            .order_by(QuizAttempt.started_at.desc(), QuizAttempt.id.desc())
            .limit(1)
            .lateral("quiz_latest_attempt")
        )
        latest_attempt = aliased(QuizAttempt, latest_subquery)

        statement = (
            select(
                Quiz,
                Workspace.name.label("workspace_name"),
                attempt_counts.c.attempt_count,
                latest_attempt,
            )
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .join(attempt_counts, true())
            .outerjoin(latest_attempt, true())
            .where(*criteria)
            .order_by(Quiz.updated_at.desc(), Quiz.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = [
            QuizSummary(
                quiz=row[0],
                workspace_name=row[1],
                attempt_count=row[2],
                latest_attempt=row[3],
            )
            for row in self._session.execute(statement)
        ]
        total_statement = (
            select(func.count())
            .select_from(Quiz)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(*criteria)
        )
        return items, self._session.execute(total_statement).scalar_one()

    def delete_for_owner(self, quiz_id: uuid.UUID, owner_id: uuid.UUID) -> bool:
        owns_workspace = exists(
            select(1).where(
                Workspace.id == Quiz.workspace_id,
                Workspace.owner_id == owner_id,
            )
        )
        statement = (
            delete(Quiz)
            .where(
                Quiz.id == quiz_id,
                Quiz.user_id == owner_id,
                owns_workspace,
            )
            .returning(Quiz.id)
        )
        return self._session.execute(statement).first() is not None

    def sample_ready_chunks(
        self,
        workspace_id: uuid.UUID,
        *,
        document_ids: Sequence[uuid.UUID] | None = None,
        limit: int,
    ) -> list[SampledChunk]:
        if limit <= 0 or (document_ids is not None and not document_ids):
            return []
        criteria: list[ColumnElement[bool]] = [
            DocumentChunk.workspace_id == workspace_id,
            Document.workspace_id == workspace_id,
            Document.status == "ready",
        ]
        if document_ids is not None:
            criteria.append(DocumentChunk.document_id.in_(list(dict.fromkeys(document_ids))))

        round_number = (
            func.row_number()
            .over(
                partition_by=DocumentChunk.document_id,
                order_by=DocumentChunk.chunk_index.asc(),
            )
            .label("round_number")
        )
        ranked = (
            select(
                DocumentChunk.id.label("chunk_id"),
                DocumentChunk.document_id.label("document_id"),
                func.coalesce(Document.title, Document.original_filename).label("document_title"),
                DocumentChunk.chunk_index.label("chunk_index"),
                DocumentChunk.heading.label("heading"),
                DocumentChunk.page_start.label("page_start"),
                DocumentChunk.page_end.label("page_end"),
                DocumentChunk.content.label("content"),
                DocumentChunk.char_count.label("char_count"),
                Document.created_at.label("document_created_at"),
                round_number,
            )
            .join(
                Document,
                (Document.id == DocumentChunk.document_id)
                & (Document.workspace_id == DocumentChunk.workspace_id),
            )
            .where(*criteria)
            .subquery("ranked_ready_chunks")
        )
        statement = (
            select(
                ranked.c.chunk_id,
                ranked.c.document_id,
                ranked.c.document_title,
                ranked.c.chunk_index,
                ranked.c.heading,
                ranked.c.page_start,
                ranked.c.page_end,
                ranked.c.content,
                ranked.c.char_count,
            )
            .order_by(
                ranked.c.round_number.asc(),
                ranked.c.document_created_at.asc(),
                ranked.c.document_id.asc(),
                ranked.c.chunk_index.asc(),
            )
            .limit(limit)
        )
        return [
            SampledChunk(
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                document_title=row.document_title,
                chunk_index=row.chunk_index,
                heading=row.heading,
                page_start=row.page_start,
                page_end=row.page_end,
                content=row.content,
                char_count=row.char_count,
            )
            for row in self._session.execute(statement)
        ]

    def existing_document_ids(
        self, workspace_id: uuid.UUID, document_ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        if not document_ids:
            return set()
        statement = select(Document.id).where(
            Document.workspace_id == workspace_id,
            Document.id.in_(list(dict.fromkeys(document_ids))),
        )
        return set(self._session.execute(statement).scalars())

    def existing_chunk_ids(
        self, workspace_id: uuid.UUID, chunk_ids: Sequence[uuid.UUID]
    ) -> set[uuid.UUID]:
        if not chunk_ids:
            return set()
        statement = select(DocumentChunk.id).where(
            DocumentChunk.workspace_id == workspace_id,
            DocumentChunk.id.in_(list(dict.fromkeys(chunk_ids))),
        )
        return set(self._session.execute(statement).scalars())

    def create_attempt(self, attempt: QuizAttempt) -> QuizAttempt:
        self._session.add(attempt)
        self._session.flush()
        return attempt

    def count_attempts(self, quiz_id: uuid.UUID) -> int:
        statement = (
            select(func.count()).select_from(QuizAttempt).where(QuizAttempt.quiz_id == quiz_id)
        )
        return self._session.execute(statement).scalar_one()

    def get_attempt_for_owner(
        self,
        quiz_id: uuid.UUID,
        attempt_id: uuid.UUID,
        owner_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> QuizAttempt | None:
        statement = (
            select(QuizAttempt)
            .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(
                QuizAttempt.id == attempt_id,
                QuizAttempt.quiz_id == quiz_id,
                QuizAttempt.user_id == owner_id,
                Quiz.user_id == owner_id,
                Workspace.owner_id == owner_id,
            )
        )
        if for_update:
            # Lock only quiz_attempts to preserve workspaces -> quizzes -> quiz_attempts order.
            statement = statement.with_for_update(of=QuizAttempt).execution_options(
                populate_existing=True
            )
        return self._session.execute(statement).scalar_one_or_none()

    def get_attempt_for_owner_for_update(
        self, quiz_id: uuid.UUID, attempt_id: uuid.UUID, owner_id: uuid.UUID
    ) -> QuizAttempt | None:
        return self.get_attempt_for_owner(quiz_id, attempt_id, owner_id, for_update=True)

    def get_latest_in_progress_attempt(
        self, quiz_id: uuid.UUID, owner_id: uuid.UUID
    ) -> QuizAttempt | None:
        statement = (
            select(QuizAttempt)
            .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(
                QuizAttempt.quiz_id == quiz_id,
                QuizAttempt.user_id == owner_id,
                QuizAttempt.status == "in_progress",
                Quiz.user_id == owner_id,
                Workspace.owner_id == owner_id,
            )
            .order_by(QuizAttempt.started_at.desc(), QuizAttempt.id.desc())
            .limit(1)
        )
        return self._session.execute(statement).scalar_one_or_none()

    def list_attempts_for_quiz(
        self, quiz_id: uuid.UUID, owner_id: uuid.UUID, offset: int, limit: int
    ) -> tuple[list[QuizAttempt], int]:
        criteria: list[ColumnElement[bool]] = [
            QuizAttempt.quiz_id == quiz_id,
            QuizAttempt.user_id == owner_id,
            Quiz.user_id == owner_id,
            Workspace.owner_id == owner_id,
        ]
        statement = (
            select(QuizAttempt)
            .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(*criteria)
            .order_by(QuizAttempt.started_at.desc(), QuizAttempt.id.desc())
            .offset(offset)
            .limit(limit)
        )
        items = list(self._session.execute(statement).scalars())
        total_statement = (
            select(func.count())
            .select_from(QuizAttempt)
            .join(Quiz, Quiz.id == QuizAttempt.quiz_id)
            .join(Workspace, Workspace.id == Quiz.workspace_id)
            .where(*criteria)
        )
        return items, self._session.execute(total_statement).scalar_one()

    def upsert_answer(  # noqa: PLR0913 -- explicit column arguments keep answer upserts clear
        self,
        *,
        attempt_id: uuid.UUID,
        quiz_id: uuid.UUID,
        question_id: uuid.UUID,
        selected_answer: int,
        is_correct: bool,
        answered_at: datetime,
    ) -> QuizAnswer:
        statement = (
            pg_insert(QuizAnswer)
            .values(
                id=uuid.uuid4(),
                attempt_id=attempt_id,
                quiz_id=quiz_id,
                question_id=question_id,
                selected_answer=selected_answer,
                is_correct=is_correct,
                answered_at=answered_at,
                created_at=answered_at,
            )
            .on_conflict_do_update(
                constraint="uq_quiz_answers_attempt_id_question_id",
                set_={
                    "selected_answer": selected_answer,
                    "is_correct": is_correct,
                    "answered_at": answered_at,
                },
            )
            .returning(QuizAnswer)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        return self._session.scalars(statement).one()

    def count_answers_for_attempt(self, attempt_id: uuid.UUID) -> int:
        statement = (
            select(func.count()).select_from(QuizAnswer).where(QuizAnswer.attempt_id == attempt_id)
        )
        return self._session.execute(statement).scalar_one()

    def list_answers_for_attempt(self, attempt_id: uuid.UUID) -> list[QuizAnswer]:
        statement = (
            select(QuizAnswer)
            .join(
                QuizQuestion,
                (QuizQuestion.id == QuizAnswer.question_id)
                & (QuizQuestion.quiz_id == QuizAnswer.quiz_id),
            )
            .where(QuizAnswer.attempt_id == attempt_id)
            .order_by(QuizQuestion.position.asc())
        )
        return list(self._session.execute(statement).scalars())

    def complete_attempt(
        self,
        attempt: QuizAttempt,
        *,
        correct_count: int,
        score_percent: int,
        completed_at: datetime,
    ) -> QuizAttempt:
        attempt.status = "completed"
        attempt.correct_count = correct_count
        attempt.score_percent = score_percent
        attempt.completed_at = completed_at
        attempt.updated_at = completed_at
        self._session.flush()
        return attempt
