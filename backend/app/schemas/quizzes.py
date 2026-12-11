import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StringConstraints,
    model_validator,
)

from app.api.pagination import Page
from app.models.document import Difficulty
from app.models.quiz import (
    DEFAULT_QUIZ_QUESTIONS,
    MAX_QUIZ_QUESTIONS,
    MIN_QUIZ_QUESTIONS,
    QUIZ_TITLE_MAX_LENGTH,
    QUIZ_TOPIC_MAX_LENGTH,
    QuizDifficultyFilter,
)
from app.models.quiz_attempt import QuizAttemptStatus
from app.models.quiz_question import QUIZ_OPTIONS_COUNT
from app.rag.citations import clean_chat_text
from app.schemas.chat import ScopeDocumentIds
from app.schemas.text import reject_nul


def _reject_bool(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("must be an integer, not a boolean")
    return value


def _sanitize_text(value: object) -> object:
    if not isinstance(value, str):
        return value
    reject_nul(value)
    return " ".join(clean_chat_text(value).split())


def _blank_as_none(value: str | None) -> str | None:
    return value or None


_TitleText = Annotated[
    str,
    BeforeValidator(_sanitize_text),
    StringConstraints(strip_whitespace=True, max_length=QUIZ_TITLE_MAX_LENGTH),
]
QuizTitle = Annotated[_TitleText | None, AfterValidator(_blank_as_none)]

_TopicText = Annotated[
    str,
    BeforeValidator(_sanitize_text),
    StringConstraints(strip_whitespace=True, max_length=QUIZ_TOPIC_MAX_LENGTH),
]
QuizTopic = Annotated[_TopicText | None, AfterValidator(_blank_as_none)]

NonBoolOptionIndex = Annotated[
    Annotated[int, Field(ge=0, le=QUIZ_OPTIONS_COUNT - 1)],
    BeforeValidator(_reject_bool),
]
NonBoolQuestionCount = Annotated[
    Annotated[int, Field(ge=MIN_QUIZ_QUESTIONS, le=MAX_QUIZ_QUESTIONS)],
    BeforeValidator(_reject_bool),
]


class QuizCreateRequest(BaseModel):
    workspace_id: uuid.UUID
    title: QuizTitle = None
    topic: QuizTopic = None
    question_count: NonBoolQuestionCount = DEFAULT_QUIZ_QUESTIONS
    difficulty: QuizDifficultyFilter = "mixed"
    document_ids: ScopeDocumentIds | None = None


class QuizQuestionOut(BaseModel):
    id: uuid.UUID
    position: int
    question: str
    options: list[str]
    topic: str
    difficulty: Difficulty
    source_chunk_id: uuid.UUID | None


class QuizAttemptSummaryOut(BaseModel):
    id: uuid.UUID
    quiz_id: uuid.UUID
    status: QuizAttemptStatus
    total_questions: int
    answered_count: int
    correct_count: int | None
    score_percent: int | None
    started_at: datetime
    completed_at: datetime | None


class QuizSummaryOut(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    workspace_name: str
    title: str
    topic: str | None
    difficulty: QuizDifficultyFilter
    question_count: int
    document_ids: list[uuid.UUID] | None
    model: str
    generation_ms: int
    attempt_count: int
    latest_attempt: QuizAttemptSummaryOut | None
    created_at: datetime
    updated_at: datetime


QuizOut = QuizSummaryOut


class QuizPage(Page[QuizSummaryOut]):
    pass


class QuizAttemptPage(Page[QuizAttemptSummaryOut]):
    pass


class TopicBreakdownItem(BaseModel):
    topic: str
    total: int
    correct: int
    accuracy_percent: int


class QuizAnswerOut(BaseModel):
    question_id: uuid.UUID
    selected_answer: int
    answered_at: datetime
    is_correct: bool | None
    correct_answer: int | None
    explanation: str | None


class QuizAttemptDetailOut(BaseModel):
    id: uuid.UUID
    quiz_id: uuid.UUID
    status: QuizAttemptStatus
    total_questions: int
    answered_count: int
    correct_count: int | None
    score_percent: int | None
    started_at: datetime
    completed_at: datetime | None
    answers: list[QuizAnswerOut]
    topic_breakdown: list[TopicBreakdownItem]

    @model_validator(mode="after")
    def _enforce_in_progress_redaction(self) -> "QuizAttemptDetailOut":
        if self.status == "in_progress":
            if (
                self.correct_count is not None
                or self.score_percent is not None
                or self.completed_at is not None
                or self.topic_breakdown
            ):
                raise ValueError("in-progress attempts cannot expose score or topic breakdown")
            for answer in self.answers:
                if (
                    answer.is_correct is not None
                    or answer.correct_answer is not None
                    or answer.explanation is not None
                ):
                    raise ValueError("in-progress answers cannot expose grading details")
        return self


class QuizDetailOut(QuizSummaryOut):
    questions: list[QuizQuestionOut]
    active_attempt: QuizAttemptDetailOut | None
    recent_attempts: list[QuizAttemptSummaryOut]


class QuizAnswerPutRequest(BaseModel):
    selected_answer: NonBoolOptionIndex


class QuizAnswerProgressOut(BaseModel):
    attempt_id: uuid.UUID
    question_id: uuid.UUID
    selected_answer: int
    answered_count: int
    total_questions: int
    answered_at: datetime


class QuizAnswerSubmitItem(BaseModel):
    question_id: uuid.UUID
    selected_answer: NonBoolOptionIndex


class QuizAttemptSubmitRequest(BaseModel):
    answers: list[QuizAnswerSubmitItem] | None = Field(default=None, max_length=MAX_QUIZ_QUESTIONS)

    @model_validator(mode="after")
    def _reject_duplicate_question_ids(self) -> "QuizAttemptSubmitRequest":
        if self.answers is not None:
            seen: set[uuid.UUID] = set()
            for item in self.answers:
                if item.question_id in seen:
                    raise ValueError("duplicate question_id in answers")
                seen.add(item.question_id)
        return self
