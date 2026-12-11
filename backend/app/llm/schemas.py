"""The analysis a model returns and how it is tidied before it is stored."""

import re
import sys
import unicodedata
from dataclasses import dataclass
from functools import cache
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.documents.cleaning import NFC_PIECE_MAX_CHARS
from app.documents.text import shorten
from app.llm.base import ProviderRequestError
from app.models.document import SUMMARY_MAX_LENGTH, TITLE_MAX_LENGTH, Difficulty
from app.models.quiz import MIN_QUIZ_QUESTIONS, QUIZ_TOPIC_MAX_LENGTH
from app.models.quiz_question import (
    QUIZ_EXPLANATION_MAX_LENGTH,
    QUIZ_OPTION_MAX_LENGTH,
    QUIZ_OPTIONS_COUNT,
    QUIZ_QUESTION_MAX_LENGTH,
)

MIN_TOPICS: Final = 1
MAX_TOPICS: Final = 8
TOPIC_MAX_LENGTH: Final = 60
# Control and format characters, and lone surrogates: UTF-8 cannot encode those, and text
# extracted from a PDF can contain them.
_DROPPED_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs"})


# What a model must return; it is also sent as the response schema. Strict structured
# output allows neither defaults nor string length limits, so normalize_analysis enforces
# lengths afterwards. No docstring: it would become the schema description sent to the
# model. No description on difficulty: strict schemas reject keywords beside a $ref.
class DocumentAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(description="A short title in the language of the document")
    summary: str = Field(description="Two or three sentences on what the material teaches")
    topics: list[str] = Field(
        min_length=MIN_TOPICS, max_length=MAX_TOPICS, description="Key topics, a few words each"
    )
    difficulty: Difficulty


# Strict structured output allows neither defaults nor field constraints, and a docstring
# would become the schema description sent to the model.
class ChatAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    answer: str
    citations: list[str]
    insufficient_context: bool


# Strict structured output allows neither defaults nor field constraints, and a docstring
# would become the schema description sent to the model. No description on difficulty:
# strict schemas reject keywords beside a $ref.
class QuizQuestionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str
    options: list[str]
    correct_answer: int
    explanation: str
    topic: str
    difficulty: Difficulty

    @field_validator("correct_answer", mode="before")
    @classmethod
    def _reject_bool_correct_answer(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("correct_answer must be an integer, not a boolean.")
        return value

    @field_validator("correct_answer")
    @classmethod
    def _require_valid_option_index(cls, value: int) -> int:
        if not 0 <= value < QUIZ_OPTIONS_COUNT:
            raise ValueError(f"correct_answer must be between 0 and {QUIZ_OPTIONS_COUNT - 1}.")
        return value

    @field_validator("options")
    @classmethod
    def _require_four_distinct_options(cls, value: list[str]) -> list[str]:
        if len(value) != QUIZ_OPTIONS_COUNT:
            raise ValueError(f"options must contain exactly {QUIZ_OPTIONS_COUNT} items.")
        tidied = [_tidy(option) for option in value]
        if any(not option for option in tidied):
            raise ValueError("options must not contain blank items.")
        if len({option.casefold() for option in tidied}) != QUIZ_OPTIONS_COUNT:
            raise ValueError("options must be pairwise distinct.")
        return value

    @field_validator("question", "explanation", "topic")
    @classmethod
    def _require_non_empty_text(cls, value: str) -> str:
        if not _collapse_visible(value):
            raise ValueError("Field must not be blank.")
        return value


class QuizGenerationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    questions: list[QuizQuestionPayload]

    @field_validator("questions")
    @classmethod
    def _require_at_least_one_question(
        cls, value: list[QuizQuestionPayload]
    ) -> list[QuizQuestionPayload]:
        if len(value) < MIN_QUIZ_QUESTIONS:
            raise ValueError("questions must contain at least one question.")
        return value


@dataclass(frozen=True, slots=True)
class NormalizedAnalysis:
    """An analysis that fits the document columns; a blank title or summary is None."""

    title: str | None
    summary: str | None
    topics: list[str]
    difficulty: Difficulty


@dataclass(frozen=True, slots=True)
class NormalizedQuizQuestion:
    """A tidied, length-bounded quiz question ready to store."""

    question: str
    options: list[str]
    correct_answer: int
    explanation: str
    topic: str
    difficulty: Difficulty


def normalize_analysis(analysis: DocumentAnalysis) -> NormalizedAnalysis:
    """Tidy an analysis from any provider so that it fits the columns it is stored in."""
    topics: list[str] = []
    seen: set[str] = set()
    for raw_topic in analysis.topics:
        topic = shorten(_tidy(raw_topic), TOPIC_MAX_LENGTH)
        if topic and topic.casefold() not in seen:
            seen.add(topic.casefold())
            topics.append(topic)
    return NormalizedAnalysis(
        title=shorten(_tidy(analysis.title), TITLE_MAX_LENGTH) or None,
        summary=shorten(_tidy(analysis.summary), SUMMARY_MAX_LENGTH) or None,
        topics=topics[:MAX_TOPICS],
        difficulty=analysis.difficulty,
    )


def normalize_quiz(
    payload: QuizGenerationPayload, *, requested_count: int
) -> list[NormalizedQuizQuestion]:
    """Tidy, bound, deduplicate and verify generated quiz questions."""
    if requested_count < MIN_QUIZ_QUESTIONS:
        raise ValueError(f"requested_count must be at least {MIN_QUIZ_QUESTIONS}")
    normalized: list[NormalizedQuizQuestion] = []
    seen_questions: set[str] = set()
    for item in payload.questions:
        question = shorten(_tidy(item.question), QUIZ_QUESTION_MAX_LENGTH)
        explanation = shorten(_tidy(item.explanation), QUIZ_EXPLANATION_MAX_LENGTH)
        topic = shorten(_tidy(item.topic), QUIZ_TOPIC_MAX_LENGTH)
        if not question or not explanation or not topic:
            raise ProviderRequestError(
                "Quiz question contained blank text after normalization.",
                code="ai_invalid_output",
            )
        options = [shorten(_tidy(option), QUIZ_OPTION_MAX_LENGTH) for option in item.options]
        if (
            len(options) != QUIZ_OPTIONS_COUNT
            or any(not option for option in options)
            or len({option.casefold() for option in options}) != QUIZ_OPTIONS_COUNT
        ):
            raise ProviderRequestError(
                "Quiz options collapsed after normalization.",
                code="ai_invalid_output",
            )
        if (
            isinstance(item.correct_answer, bool)
            or not 0 <= item.correct_answer < QUIZ_OPTIONS_COUNT
        ):
            raise ProviderRequestError(
                "Quiz answer index is out of range.",
                code="ai_invalid_output",
            )
        question_key = question.casefold()
        if question_key in seen_questions:
            continue
        seen_questions.add(question_key)
        normalized.append(
            NormalizedQuizQuestion(
                question=question,
                options=options,
                correct_answer=item.correct_answer,
                explanation=explanation,
                topic=topic,
                difficulty=item.difficulty,
            )
        )
        if len(normalized) == requested_count:
            break
    if not normalized:
        raise ProviderRequestError(
            "The AI provider returned no usable quiz questions.",
            code="ai_invalid_output",
        )
    return normalized


def _compose_nfc(text: str) -> str:
    """Compose text to NFC in bounded pieces so hostile runs stay linear."""
    pieces: list[str] = []
    start = 0
    while len(text) - start > NFC_PIECE_MAX_CHARS:
        limit = start + NFC_PIECE_MAX_CHARS
        end = max(text.rfind("\n", start + 1, limit + 1), text.rfind(" ", start + 1, limit + 1))
        if end <= start:
            end = limit
            for pos in range(limit, start, -1):
                if not unicodedata.combining(text[pos]):
                    end = pos
                    break
        pieces.append(unicodedata.normalize("NFC", text[start:end]))
        start = end
    pieces.append(unicodedata.normalize("NFC", text[start:]))
    return "".join(pieces)


@cache
def _dropped_char_re() -> re.Pattern[str]:
    """Compiled C-regex matching contiguous runs of Unicode Cc/Cf/Cs characters."""
    codepoints = [
        codepoint
        for codepoint in range(sys.maxunicode + 1)
        if unicodedata.category(chr(codepoint)) in _DROPPED_CATEGORIES
    ]
    ranges: list[str] = []
    start = end = codepoints[0]
    for codepoint in codepoints[1:]:
        if codepoint == end + 1:
            end = codepoint
            continue
        ranges.append(f"\\U{start:08x}" if start == end else f"\\U{start:08x}-\\U{end:08x}")
        start = end = codepoint
    ranges.append(f"\\U{start:08x}" if start == end else f"\\U{start:08x}-\\U{end:08x}")
    return re.compile(f"[{''.join(ranges)}]++")


def _collapse_visible(text: str) -> str:
    """Collapse whitespace, then drop invisible and unencodable characters."""
    tidy = " ".join(text.split())
    if not tidy.isprintable():
        tidy = " ".join(_dropped_char_re().sub("", tidy).split())
    return tidy


def _tidy(text: str) -> str:
    """Collapse whitespace, drop invisible and unencodable characters and compose to NFC."""
    tidy = _collapse_visible(text)
    if unicodedata.is_normalized("NFC", tidy):
        return tidy
    return _compose_nfc(tidy)
