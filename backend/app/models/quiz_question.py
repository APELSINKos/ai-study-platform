import uuid
from typing import Final

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.models.document import DIFFICULTIES, DIFFICULTY_MAX_LENGTH, Difficulty
from app.models.quiz import QUIZ_TOPIC_MAX_LENGTH

QUIZ_OPTIONS_COUNT: Final = 4
QUIZ_QUESTION_MAX_LENGTH: Final = 1000
QUIZ_OPTION_MAX_LENGTH: Final = 300
QUIZ_EXPLANATION_MAX_LENGTH: Final = 1500


def _one_of(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({quoted})"


class QuizQuestion(TimestampMixin, Base):
    __tablename__ = "quiz_questions"
    __table_args__ = (
        UniqueConstraint("quiz_id", "position", name="uq_quiz_questions_quiz_id_position"),
        # Target of quiz_answers' composite FK, keeping an answer on a question of the same quiz.
        UniqueConstraint("id", "quiz_id", name="uq_quiz_questions_id_quiz_id"),
        Index("ix_quiz_questions_source_chunk_id", "source_chunk_id"),
        CheckConstraint("position >= 1", name="position_positive"),
        CheckConstraint("question <> ''", name="question_non_empty"),
        CheckConstraint(
            f"jsonb_typeof(options) = 'array'"
            f" AND jsonb_array_length(options) = {QUIZ_OPTIONS_COUNT}",
            name="options_four_items",
        ),
        CheckConstraint(
            f"correct_answer >= 0 AND correct_answer < {QUIZ_OPTIONS_COUNT}",
            name="correct_answer_range",
        ),
        CheckConstraint("explanation <> ''", name="explanation_non_empty"),
        CheckConstraint("topic <> ''", name="topic_non_empty"),
        CheckConstraint(_one_of("difficulty", DIFFICULTIES), name="difficulty_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    quiz_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("quizzes.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[str]] = mapped_column(JSONB(none_as_null=True), nullable=False)
    correct_answer: Mapped[int] = mapped_column(Integer, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str] = mapped_column(String(QUIZ_TOPIC_MAX_LENGTH), nullable=False)
    difficulty: Mapped[Difficulty] = mapped_column(String(DIFFICULTY_MAX_LENGTH), nullable=False)
    source_chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_chunks.id", ondelete="SET NULL"), default=None
    )
