import uuid
from datetime import datetime
from typing import Final, Literal, get_args

import sqlalchemy as sa
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.chat_session import MAX_SCOPE_DOCUMENTS
from app.models.document import MODEL_NAME_MAX_LENGTH

type QuizDifficultyFilter = Literal["easy", "medium", "hard", "mixed"]

QUIZ_DIFFICULTIES: Final[tuple[QuizDifficultyFilter, ...]] = get_args(
    QuizDifficultyFilter.__value__
)
QUIZ_TITLE_MAX_LENGTH: Final = 200
QUIZ_TOPIC_MAX_LENGTH: Final = 120
QUIZ_DIFFICULTY_MAX_LENGTH: Final = 16
MIN_QUIZ_QUESTIONS: Final = 1
MAX_QUIZ_QUESTIONS: Final = 20
DEFAULT_QUIZ_QUESTIONS: Final = 5


def _one_of(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class Quiz(TimestampMixin, Base):
    __tablename__ = "quizzes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspaces.id", "workspaces.owner_id"],
            ondelete="CASCADE",
        ),
        # Target of quiz_attempts' composite FK, enforcing attempt owner == quiz owner.
        UniqueConstraint("id", "user_id", name="uq_quizzes_id_user_id"),
        CheckConstraint("title <> ''", name="title_non_empty"),
        CheckConstraint("topic IS NULL OR topic <> ''", name="topic_non_empty"),
        CheckConstraint(_one_of("difficulty", QUIZ_DIFFICULTIES), name="difficulty_valid"),
        CheckConstraint(
            f"question_count >= {MIN_QUIZ_QUESTIONS} AND question_count <= {MAX_QUIZ_QUESTIONS}",
            name="question_count_range",
        ),
        CheckConstraint(
            "document_ids IS NULL OR ("
            "array_ndims(document_ids) = 1"
            " AND array_position(document_ids, NULL) IS NULL"
            " AND cardinality(document_ids) >= 1"
            f" AND cardinality(document_ids) <= {MAX_SCOPE_DOCUMENTS})",
            name="document_ids_valid",
        ),
        CheckConstraint("generation_ms >= 0", name="generation_ms_non_negative"),
        CheckConstraint(
            "prompt_tokens IS NULL OR prompt_tokens >= 0",
            name="prompt_tokens_non_negative",
        ),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="completion_tokens_non_negative",
        ),
        Index("ix_quizzes_user_id_updated_at", "user_id", "updated_at"),
        Index("ix_quizzes_workspace_id_updated_at", "workspace_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    title: Mapped[str] = mapped_column(String(QUIZ_TITLE_MAX_LENGTH), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(QUIZ_TOPIC_MAX_LENGTH), default=None)
    difficulty: Mapped[QuizDifficultyFilter] = mapped_column(
        String(QUIZ_DIFFICULTY_MAX_LENGTH),
        nullable=False,
        default="mixed",
        server_default="mixed",
    )
    question_count: Mapped[int] = mapped_column(Integer, nullable=False)
    document_ids: Mapped[list[uuid.UUID] | None] = mapped_column(
        postgresql.ARRAY(sa.Uuid()), default=None
    )
    model: Mapped[str] = mapped_column(String(MODEL_NAME_MAX_LENGTH), nullable=False)
    generation_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, default=None)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, default=None)
    # Every write sets it from the application's clock; no onupdate for the same reason
    # as Workspace.updated_at.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
