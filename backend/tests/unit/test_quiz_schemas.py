# ruff: noqa: RUF001 -- Cyrillic test strings are intended

import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Final

import pytest
from pydantic import ValidationError

from app.documents.text import ELLIPSIS
from app.llm.base import ProviderRequestError
from app.llm.schemas import (
    NormalizedQuizQuestion,
    QuizGenerationPayload,
    QuizQuestionPayload,
    normalize_quiz,
)
from app.models.document import DIFFICULTIES
from app.models.quiz import (
    DEFAULT_QUIZ_QUESTIONS,
    MAX_QUIZ_QUESTIONS,
    QUIZ_TITLE_MAX_LENGTH,
    QUIZ_TOPIC_MAX_LENGTH,
)
from app.models.quiz_question import (
    QUIZ_EXPLANATION_MAX_LENGTH,
    QUIZ_OPTION_MAX_LENGTH,
    QUIZ_QUESTION_MAX_LENGTH,
)
from app.schemas.quizzes import (
    QuizAnswerOut,
    QuizAnswerPutRequest,
    QuizAttemptDetailOut,
    QuizAttemptSubmitRequest,
    QuizCreateRequest,
)

HOSTILE_TEXT_LENGTH: Final = 2_000_000
HOSTILE_TIME_LIMIT_SECONDS: Final = 2.0

VALID_QUESTION: Final[dict[str, Any]] = {
    "question": "Why does spaced repetition flatten the forgetting curve?",
    "options": [
        "Each review happens just before memory fades.",
        "It removes the need for sleep.",
        "It stores notes only once without review.",
        "It replaces active recall with passive rereading.",
    ],
    "correct_answer": 0,
    "explanation": "Reviewing right before forgetting slows the subsequent rate of decay.",
    "topic": "Spaced repetition",
    "difficulty": "medium",
}
VALID_QUIZ: Final[dict[str, Any]] = {"questions": [VALID_QUESTION]}


def _question(**changes: Any) -> QuizQuestionPayload:
    return QuizQuestionPayload.model_validate(VALID_QUESTION | changes)


def test_quiz_wire_schema_is_strict_with_bare_difficulty_ref_and_no_constraints() -> None:
    schema = QuizGenerationPayload.model_json_schema()
    schema_text = json.dumps(schema)

    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == {"questions"}
    assert "description" not in schema
    for keyword in ('"default"', '"maxLength"', '"minLength"', '"minItems"', '"maxItems"'):
        assert keyword not in schema_text

    q_schema = schema["$defs"]["QuizQuestionPayload"]
    assert q_schema["additionalProperties"] is False
    assert set(q_schema["required"]) == set(q_schema["properties"]) == set(VALID_QUESTION)
    assert q_schema["properties"]["difficulty"] == {"$ref": "#/$defs/Difficulty"}
    assert schema["$defs"]["Difficulty"]["enum"] == list(DIFFICULTIES)


def test_valid_quiz_payload_is_accepted() -> None:
    payload = QuizGenerationPayload.model_validate(VALID_QUIZ)

    assert payload.model_dump() == VALID_QUIZ


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": "field"},
        {"correct_answer": True},
        {"correct_answer": False},
        {"correct_answer": -1},
        {"correct_answer": 4},
        {"correct_answer": 1.5},
        {"options": ["Only one", "Only two", "Only three"]},
        {"options": ["A", "B", "C", "D", "E"]},
        {"options": ["Same", "same", "C", "D"]},
        {"options": ["  Alpha ", "\u200balpha\t", "Beta", "Gamma"]},
        {"options": ["\u200b\n ", "B", "C", "D"]},
        {"question": "  \u200b\t "},
        {"explanation": "\x07\u202e"},
        {"topic": "   "},
        {"difficulty": "expert"},
    ],
    ids=[
        "extra-field",
        "bool-true-answer",
        "bool-false-answer",
        "negative-answer",
        "answer-out-of-range",
        "float-answer",
        "too-few-options",
        "too-many-options",
        "duplicate-options-casefold",
        "duplicate-options-after-tidy",
        "blank-option",
        "blank-question",
        "blank-explanation",
        "blank-topic",
        "unknown-difficulty",
    ],
)
def test_invalid_quiz_question_payload_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _question(**changes)


@pytest.mark.parametrize("missing", sorted(VALID_QUESTION))
def test_every_quiz_question_field_is_required(missing: str) -> None:
    values = {key: value for key, value in VALID_QUESTION.items() if key != missing}

    with pytest.raises(ValidationError):
        QuizQuestionPayload.model_validate(values)


def test_quiz_generation_payload_rejects_empty_questions_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        QuizGenerationPayload.model_validate({"questions": []})
    with pytest.raises(ValidationError):
        QuizGenerationPayload.model_validate({"questions": [VALID_QUESTION], "extra": 1})


def test_normalize_quiz_tidies_composes_nfc_deduplicates_and_caps() -> None:
    q1 = _question(
        question="  \u0415\u0308\u043b\u043a\u0430\u200b\r\n  и\tбазы\ud800  ",
        options=["  One\u200b ", "Two\x07", "Three", "Four"],
        explanation="  Line\n\nexplanation\u202e ",
        topic="  Нормализация  ",
    )
    q1_dup = _question(question="Ёлка и базы")
    q2 = _question(question="Second distinct question?")
    q3 = _question(question="Third distinct question?")

    payload = QuizGenerationPayload(questions=[q1, q1_dup, q2, q3])
    normalized = normalize_quiz(payload, requested_count=2)

    assert normalized == [
        NormalizedQuizQuestion(
            question="\u0401\u043b\u043a\u0430 \u0438 \u0431\u0430\u0437\u044b",
            options=["One", "Two", "Three", "Four"],
            correct_answer=0,
            explanation="Line explanation",
            topic="Нормализация",
            difficulty="medium",
        ),
        NormalizedQuizQuestion(
            question=q2.question,
            options=q2.options,
            correct_answer=0,
            explanation=q2.explanation,
            topic=q2.topic,
            difficulty="medium",
        ),
    ]


def test_normalize_quiz_truncates_at_word_boundaries() -> None:
    payload = QuizGenerationPayload(
        questions=[
            _question(
                question="Word " * 400,
                options=["Alpha " * 100, "Beta", "Gamma", "Delta"],
                explanation="Detail " * 400,
                topic="Topic " * 50,
            )
        ]
    )

    [item] = normalize_quiz(payload, requested_count=5)

    assert len(item.question) <= QUIZ_QUESTION_MAX_LENGTH
    assert item.question.endswith(ELLIPSIS)
    assert len(item.options[0]) <= QUIZ_OPTION_MAX_LENGTH
    assert item.options[0].endswith(ELLIPSIS)
    assert len(item.explanation) <= QUIZ_EXPLANATION_MAX_LENGTH
    assert item.explanation.endswith(ELLIPSIS)
    assert len(item.topic) <= QUIZ_TOPIC_MAX_LENGTH
    assert item.topic.endswith(ELLIPSIS)


def test_normalize_quiz_rejects_options_that_collapse_after_shortening() -> None:
    shared_prefix = "A" * QUIZ_OPTION_MAX_LENGTH
    payload = QuizGenerationPayload(
        questions=[
            _question(
                options=[
                    f"{shared_prefix} ending one",
                    f"{shared_prefix} ending two",
                    "Distinct C",
                    "Distinct D",
                ]
            )
        ]
    )

    with pytest.raises(ProviderRequestError) as caught:
        normalize_quiz(payload, requested_count=1)

    assert caught.value.code == "ai_invalid_output"
    assert "collapsed" in caught.value.message


def test_normalize_quiz_rejects_unconstructed_empty_or_blank_payload() -> None:
    empty_payload = QuizGenerationPayload.model_construct(questions=[])
    with pytest.raises(ProviderRequestError) as caught_empty:
        normalize_quiz(empty_payload, requested_count=1)
    assert caught_empty.value.code == "ai_invalid_output"

    blank_question = QuizQuestionPayload.model_construct(
        question="\u200b",
        options=["A", "B", "C", "D"],
        correct_answer=0,
        explanation="Exp",
        topic="Topic",
        difficulty="easy",
    )
    with pytest.raises(ProviderRequestError) as caught_blank:
        normalize_quiz(
            QuizGenerationPayload.model_construct(questions=[blank_question]), requested_count=1
        )
    assert caught_blank.value.code == "ai_invalid_output"

    with pytest.raises(ValueError, match="requested_count"):
        normalize_quiz(QuizGenerationPayload(questions=[_question()]), requested_count=0)


def test_rest_quiz_schemas_validate_sanitization_bounds_and_redaction() -> None:
    ws_id = uuid.uuid4()
    req = QuizCreateRequest(
        workspace_id=ws_id,
        title="  \x1bQuiz\u202e\nTitle  ",
        topic="  \u200b\t  ",
        document_ids=[ws_id, ws_id],
    )
    assert req.title == "Quiz Title"
    assert req.topic is None
    assert req.question_count == DEFAULT_QUIZ_QUESTIONS
    assert req.document_ids == [ws_id]

    for bad_bool in (True, False):
        with pytest.raises(ValidationError):
            QuizCreateRequest(workspace_id=ws_id, question_count=bad_bool)
        with pytest.raises(ValidationError):
            QuizAnswerPutRequest(selected_answer=bad_bool)

    with pytest.raises(ValidationError):
        QuizCreateRequest(workspace_id=ws_id, question_count=MAX_QUIZ_QUESTIONS + 1)
    with pytest.raises(ValidationError):
        QuizCreateRequest(workspace_id=ws_id, title="T" * (QUIZ_TITLE_MAX_LENGTH + 1))
    with pytest.raises(ValidationError):
        QuizCreateRequest(workspace_id=ws_id, topic="T" * (QUIZ_TOPIC_MAX_LENGTH + 1))

    q_id = uuid.uuid4()
    with pytest.raises(ValidationError):
        QuizAttemptSubmitRequest.model_validate(
            {
                "answers": [
                    {"question_id": str(q_id), "selected_answer": 0},
                    {"question_id": str(q_id), "selected_answer": 1},
                ]
            }
        )

    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    with pytest.raises(ValidationError):
        QuizAttemptDetailOut(
            id=uuid.uuid4(),
            quiz_id=uuid.uuid4(),
            status="in_progress",
            total_questions=1,
            answered_count=1,
            correct_count=None,
            score_percent=None,
            started_at=now,
            completed_at=None,
            answers=[
                QuizAnswerOut(
                    question_id=q_id,
                    selected_answer=0,
                    answered_at=now,
                    is_correct=True,
                    correct_answer=None,
                    explanation=None,
                )
            ],
            topic_breakdown=[],
        )


@pytest.mark.no_cover
@pytest.mark.parametrize(
    "unit",
    ["\u212b", "e\u0301", "\u200ba", "word "],
    ids=["angstrom-run", "combining-run", "invisible-chars", "words"],
)
def test_quiz_payload_and_normalization_stay_linear_on_hostile_text(unit: str) -> None:
    hostile = unit * (HOSTILE_TEXT_LENGTH // len(unit))
    option_tail = hostile[: HOSTILE_TEXT_LENGTH // 4]

    started = time.perf_counter()
    payload = QuizGenerationPayload.model_validate(
        {
            "questions": [
                {
                    "question": hostile,
                    "options": [
                        f"1 {option_tail}",
                        f"2 {option_tail}",
                        f"3 {option_tail}",
                        f"4 {option_tail}",
                    ],
                    "correct_answer": 2,
                    "explanation": hostile,
                    "topic": option_tail,
                    "difficulty": "hard",
                }
            ]
        }
    )
    normalized = normalize_quiz(payload, requested_count=1)

    assert time.perf_counter() - started < HOSTILE_TIME_LIMIT_SECONDS
    assert len(normalized) == 1
    assert len(normalized[0].question) <= QUIZ_QUESTION_MAX_LENGTH
