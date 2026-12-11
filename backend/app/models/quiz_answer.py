import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.quiz_question import QUIZ_OPTIONS_COUNT


class QuizAnswer(TimestampMixin, Base):
    __tablename__ = "quiz_answers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["attempt_id", "quiz_id"],
            ["quiz_attempts.id", "quiz_attempts.quiz_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["question_id", "quiz_id"],
            ["quiz_questions.id", "quiz_questions.quiz_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "attempt_id", "question_id", name="uq_quiz_answers_attempt_id_question_id"
        ),
        Index("ix_quiz_answers_question_id", "question_id"),
        CheckConstraint(
            f"selected_answer >= 0 AND selected_answer < {QUIZ_OPTIONS_COUNT}",
            name="selected_answer_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    attempt_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    quiz_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    question_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    selected_answer: Mapped[int] = mapped_column(Integer, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False)
    answered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
