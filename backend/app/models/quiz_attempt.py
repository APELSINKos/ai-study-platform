import uuid
from datetime import datetime
from typing import Final, Literal, get_args

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

type QuizAttemptStatus = Literal["in_progress", "completed"]

QUIZ_ATTEMPT_STATUSES: Final[tuple[QuizAttemptStatus, ...]] = get_args(QuizAttemptStatus.__value__)
QUIZ_ATTEMPT_STATUS_MAX_LENGTH: Final = 16
MAX_SCORE_PERCENT: Final = 100


def _one_of(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class QuizAttempt(TimestampMixin, Base):
    __tablename__ = "quiz_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["quiz_id", "user_id"],
            ["quizzes.id", "quizzes.user_id"],
            ondelete="CASCADE",
        ),
        # Target of quiz_answers' composite FK, keeping an answer inside the same quiz.
        UniqueConstraint("id", "quiz_id", name="uq_quiz_attempts_id_quiz_id"),
        Index("ix_quiz_attempts_quiz_id_started_at", "quiz_id", "started_at"),
        Index("ix_quiz_attempts_user_id_started_at", "user_id", "started_at"),
        CheckConstraint(_one_of("status", QUIZ_ATTEMPT_STATUSES), name="status_valid"),
        CheckConstraint("total_questions >= 1", name="total_questions_positive"),
        CheckConstraint(
            "answered_count >= 0 AND answered_count <= total_questions",
            name="answered_count_valid",
        ),
        CheckConstraint(
            "correct_count IS NULL OR (correct_count >= 0 AND correct_count <= total_questions)",
            name="correct_count_valid",
        ),
        CheckConstraint(
            f"score_percent IS NULL OR (score_percent >= 0"
            f" AND score_percent <= {MAX_SCORE_PERCENT})",
            name="score_percent_valid",
        ),
        CheckConstraint(
            "status <> 'completed' OR ("
            "correct_count IS NOT NULL AND score_percent IS NOT NULL AND completed_at IS NOT NULL)",
            name="completed_has_score",
        ),
        CheckConstraint(
            "status <> 'in_progress' OR ("
            "correct_count IS NULL AND score_percent IS NULL AND completed_at IS NULL)",
            name="in_progress_no_score",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    quiz_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    status: Mapped[QuizAttemptStatus] = mapped_column(
        String(QUIZ_ATTEMPT_STATUS_MAX_LENGTH),
        nullable=False,
        default="in_progress",
        server_default="in_progress",
    )
    total_questions: Mapped[int] = mapped_column(Integer, nullable=False)
    answered_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    correct_count: Mapped[int | None] = mapped_column(Integer, default=None)
    score_percent: Mapped[int | None] = mapped_column(Integer, default=None)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Every write sets it from the application's clock; no onupdate for the same reason
    # as Workspace.updated_at.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
