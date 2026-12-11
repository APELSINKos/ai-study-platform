"""What the processing pipeline expects from analysis and embedding providers.

EMBEDDING_DIMENSIONS and Difficulty are defined by the models and only re-exported here,
so a provider takes everything it has to agree on from this module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from app.models.chat_message import ChatMessageRole
from app.models.document import Difficulty, DocumentErrorCode
from app.models.document_chunk import EMBEDDING_DIMENSIONS
from app.models.quiz import QuizDifficultyFilter

if TYPE_CHECKING:
    from app.llm.schemas import ChatAnswer, DocumentAnalysis, QuizGenerationPayload

__all__ = [
    "EMBEDDING_DIMENSIONS",
    "AnalysisRequest",
    "AnalysisResult",
    "ChatContextPassage",
    "ChatHistoryTurn",
    "ChatMessageRole",
    "ChatRequest",
    "ChatResult",
    "Difficulty",
    "EmbeddingProvider",
    "LLMProvider",
    "ProviderError",
    "ProviderRequestError",
    "ProviderRequestErrorCode",
    "ProviderUnavailableError",
    "QuizContextPassage",
    "QuizDifficultyFilter",
    "QuizRequest",
    "QuizResult",
]

# A refusal and an answer cut off by the token limit are both ai_invalid_output.
type ProviderRequestErrorCode = Literal[
    "ai_rejected", "ai_quota_exceeded", "ai_invalid_output", "embedding_dimension_mismatch"
]


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    """What a model is shown of one document: its file name, heading outline and excerpts."""

    filename: str
    outline: str
    sample: str


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """An analysis with the model that wrote it and the tokens it took (zero offline)."""

    analysis: DocumentAnalysis
    model: str
    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True, slots=True)
class ChatContextPassage:
    """One retrieved passage shown to the chat model under a server-assigned label (S1..Sn)."""

    label: str
    document_title: str
    heading: str | None
    page_start: int | None
    page_end: int | None
    content: str


@dataclass(frozen=True, slots=True)
class ChatHistoryTurn:
    """One prior turn of a chat session, passed for conversational continuity only."""

    role: ChatMessageRole
    content: str


@dataclass(frozen=True, slots=True)
class ChatRequest:
    """What the chat model is shown: the student's question, passages and recent turns."""

    question: str
    sources: tuple[ChatContextPassage, ...]
    history: tuple[ChatHistoryTurn, ...] = ()


@dataclass(frozen=True, slots=True)
class ChatResult:
    """A structured chat answer with the model that wrote it and the tokens it took."""

    answer: ChatAnswer
    model: str
    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True, slots=True)
class QuizContextPassage:
    """One workspace passage shown to the quiz model under a server-assigned label (S1..Sn)."""

    label: str
    document_title: str
    heading: str | None
    page_start: int | None
    page_end: int | None
    content: str


@dataclass(frozen=True, slots=True)
class QuizRequest:
    """What the quiz model is shown: passages, question count, difficulty and optional topic."""

    sources: tuple[QuizContextPassage, ...]
    question_count: int
    difficulty: QuizDifficultyFilter
    topic: str | None = None


@dataclass(frozen=True, slots=True)
class QuizResult:
    """A structured quiz payload with the model that wrote it and the tokens it took."""

    quiz: QuizGenerationPayload
    model: str
    prompt_tokens: int
    completion_tokens: int


class LLMProvider(Protocol):
    """Analyses documents, answers chat questions and generates quizzes."""

    @property
    def model_name(self) -> str: ...

    def analyze_document(self, request: AnalysisRequest) -> AnalysisResult: ...

    def answer_question(
        self, request: ChatRequest, *, timeout_budget_seconds: float | None = None
    ) -> ChatResult: ...

    def generate_quiz(
        self, request: QuizRequest, *, timeout_budget_seconds: float | None = None
    ) -> QuizResult: ...


class EmbeddingProvider(Protocol):
    """Turns each text into a unit vector of EMBEDDING_DIMENSIONS floats, in input order.

    Raises ProviderError when it cannot.
    """

    @property
    def model_name(self) -> str: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class ProviderError(Exception):
    """A failed provider call, recorded on the document by its code; never an API error.

    transient tells whether a later attempt can succeed.
    """

    def __init__(
        self,
        message: str,
        *,
        code: DocumentErrorCode,
        transient: bool,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.transient = transient
        self.retry_after_seconds = retry_after_seconds


class ProviderUnavailableError(ProviderError):
    """The provider could not be reached or was overloaded; trying again later may work."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(
            message, code="ai_unavailable", transient=True, retry_after_seconds=retry_after_seconds
        )


class ProviderRequestError(ProviderError):
    """The provider refused the request or answered unusably; repeating it will not help."""

    def __init__(self, message: str, *, code: ProviderRequestErrorCode) -> None:
        super().__init__(message, code=code, transient=False)
