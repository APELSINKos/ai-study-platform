"""quizzes and attempts

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "quizzes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("topic", sa.String(length=120), nullable=True),
        sa.Column("difficulty", sa.String(length=16), server_default="mixed", nullable=False),
        sa.Column("question_count", sa.Integer(), nullable=False),
        sa.Column("document_ids", postgresql.ARRAY(sa.Uuid()), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("generation_ms", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name=op.f("ck_quizzes_completion_tokens_non_negative"),
        ),
        sa.CheckConstraint(
            "difficulty IN ('easy', 'medium', 'hard', 'mixed')",
            name=op.f("ck_quizzes_difficulty_valid"),
        ),
        sa.CheckConstraint(
            "document_ids IS NULL OR ("
            "array_ndims(document_ids) = 1"
            " AND array_position(document_ids, NULL) IS NULL"
            " AND cardinality(document_ids) >= 1"
            " AND cardinality(document_ids) <= 50)",
            name=op.f("ck_quizzes_document_ids_valid"),
        ),
        sa.CheckConstraint(
            "generation_ms >= 0",
            name=op.f("ck_quizzes_generation_ms_non_negative"),
        ),
        sa.CheckConstraint(
            "prompt_tokens IS NULL OR prompt_tokens >= 0",
            name=op.f("ck_quizzes_prompt_tokens_non_negative"),
        ),
        sa.CheckConstraint(
            "question_count >= 1 AND question_count <= 20",
            name=op.f("ck_quizzes_question_count_range"),
        ),
        sa.CheckConstraint("title <> ''", name=op.f("ck_quizzes_title_non_empty")),
        sa.CheckConstraint("topic IS NULL OR topic <> ''", name=op.f("ck_quizzes_topic_non_empty")),
        sa.ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name=op.f("fk_quizzes_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quizzes")),
        sa.UniqueConstraint("id", "user_id", name="uq_quizzes_id_user_id"),
    )
    op.create_index(
        "ix_quizzes_user_id_updated_at",
        "quizzes",
        ["user_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_quizzes_workspace_id_updated_at",
        "quizzes",
        ["workspace_id", "updated_at"],
        unique=False,
    )
    op.create_table(
        "quiz_questions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("quiz_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("correct_answer", sa.Integer(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("topic", sa.String(length=120), nullable=False),
        sa.Column("difficulty", sa.String(length=16), nullable=False),
        sa.Column("source_chunk_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "correct_answer >= 0 AND correct_answer < 4",
            name=op.f("ck_quiz_questions_correct_answer_range"),
        ),
        sa.CheckConstraint(
            "difficulty IN ('easy', 'medium', 'hard')",
            name=op.f("ck_quiz_questions_difficulty_valid"),
        ),
        sa.CheckConstraint(
            "explanation <> ''", name=op.f("ck_quiz_questions_explanation_non_empty")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(options) = 'array' AND jsonb_array_length(options) = 4",
            name=op.f("ck_quiz_questions_options_four_items"),
        ),
        sa.CheckConstraint("position >= 1", name=op.f("ck_quiz_questions_position_positive")),
        sa.CheckConstraint("question <> ''", name=op.f("ck_quiz_questions_question_non_empty")),
        sa.CheckConstraint("topic <> ''", name=op.f("ck_quiz_questions_topic_non_empty")),
        sa.ForeignKeyConstraint(
            ["quiz_id"],
            ["quizzes.id"],
            name=op.f("fk_quiz_questions_quiz_id_quizzes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_chunk_id"],
            ["document_chunks.id"],
            name=op.f("fk_quiz_questions_source_chunk_id_document_chunks"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quiz_questions")),
        sa.UniqueConstraint("id", "quiz_id", name="uq_quiz_questions_id_quiz_id"),
        sa.UniqueConstraint("quiz_id", "position", name="uq_quiz_questions_quiz_id_position"),
    )
    op.create_index(
        "ix_quiz_questions_source_chunk_id",
        "quiz_questions",
        ["source_chunk_id"],
        unique=False,
    )
    op.create_table(
        "quiz_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("quiz_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="in_progress", nullable=False),
        sa.Column("total_questions", sa.Integer(), nullable=False),
        sa.Column("answered_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("correct_count", sa.Integer(), nullable=True),
        sa.Column("score_percent", sa.Integer(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "answered_count >= 0 AND answered_count <= total_questions",
            name=op.f("ck_quiz_attempts_answered_count_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'completed' OR ("
            "correct_count IS NOT NULL AND score_percent IS NOT NULL AND completed_at IS NOT NULL)",
            name=op.f("ck_quiz_attempts_completed_has_score"),
        ),
        sa.CheckConstraint(
            "correct_count IS NULL OR (correct_count >= 0 AND correct_count <= total_questions)",
            name=op.f("ck_quiz_attempts_correct_count_valid"),
        ),
        sa.CheckConstraint(
            "status <> 'in_progress' OR ("
            "correct_count IS NULL AND score_percent IS NULL AND completed_at IS NULL)",
            name=op.f("ck_quiz_attempts_in_progress_no_score"),
        ),
        sa.CheckConstraint(
            "score_percent IS NULL OR (score_percent >= 0 AND score_percent <= 100)",
            name=op.f("ck_quiz_attempts_score_percent_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed')",
            name=op.f("ck_quiz_attempts_status_valid"),
        ),
        sa.CheckConstraint(
            "total_questions >= 1", name=op.f("ck_quiz_attempts_total_questions_positive")
        ),
        sa.ForeignKeyConstraint(
            ["quiz_id", "user_id"],
            ["quizzes.id", "quizzes.user_id"],
            name=op.f("fk_quiz_attempts_quiz_id_quizzes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quiz_attempts")),
        sa.UniqueConstraint("id", "quiz_id", name="uq_quiz_attempts_id_quiz_id"),
    )
    op.create_index(
        "ix_quiz_attempts_quiz_id_started_at",
        "quiz_attempts",
        ["quiz_id", "started_at"],
        unique=False,
    )
    op.create_index(
        "ix_quiz_attempts_user_id_started_at",
        "quiz_attempts",
        ["user_id", "started_at"],
        unique=False,
    )
    op.create_table(
        "quiz_answers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=False),
        sa.Column("quiz_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("selected_answer", sa.Integer(), nullable=False),
        sa.Column("is_correct", sa.Boolean(), nullable=False),
        sa.Column(
            "answered_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "selected_answer >= 0 AND selected_answer < 4",
            name=op.f("ck_quiz_answers_selected_answer_range"),
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id", "quiz_id"],
            ["quiz_attempts.id", "quiz_attempts.quiz_id"],
            name=op.f("fk_quiz_answers_attempt_id_quiz_attempts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["question_id", "quiz_id"],
            ["quiz_questions.id", "quiz_questions.quiz_id"],
            name=op.f("fk_quiz_answers_question_id_quiz_questions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quiz_answers")),
        sa.UniqueConstraint(
            "attempt_id", "question_id", name="uq_quiz_answers_attempt_id_question_id"
        ),
    )
    op.create_index(
        "ix_quiz_answers_question_id",
        "quiz_answers",
        ["question_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_quiz_answers_question_id", table_name="quiz_answers")
    op.drop_table("quiz_answers")
    op.drop_index("ix_quiz_attempts_user_id_started_at", table_name="quiz_attempts")
    op.drop_index("ix_quiz_attempts_quiz_id_started_at", table_name="quiz_attempts")
    op.drop_table("quiz_attempts")
    op.drop_index("ix_quiz_questions_source_chunk_id", table_name="quiz_questions")
    op.drop_table("quiz_questions")
    op.drop_index("ix_quizzes_workspace_id_updated_at", table_name="quizzes")
    op.drop_index("ix_quizzes_user_id_updated_at", table_name="quizzes")
    op.drop_table("quizzes")
