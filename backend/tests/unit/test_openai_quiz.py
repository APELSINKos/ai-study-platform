import json
from collections.abc import Callable, Iterator
from typing import Any, Final

import httpx2
import pytest
from openai import OpenAI, Timeout
from pydantic import SecretStr

from app.api.deps import get_quiz_llm_provider, get_quiz_query_embedder
from app.core.config import Settings, StructuredOutputMode
from app.llm.base import (
    ProviderRequestError,
    ProviderUnavailableError,
    QuizContextPassage,
    QuizRequest,
    QuizResult,
)
from app.llm.factory import (
    CONNECT_TIMEOUT_SECONDS,
    QUIZ_LLM_MAX_RETRIES,
    build_quiz_llm_provider,
    build_quiz_query_embedder,
    get_openai_client,
)
from app.llm.mock_provider import HashingEmbeddingProvider, MockLLMProvider
from app.llm.openai_provider import OpenAIEmbeddingProvider, OpenAILLMProvider
from app.llm.prompts import quiz_messages
from app.llm.schemas import QuizGenerationPayload
from app.llm.structured import ChatOptions

type Handler = Callable[[httpx2.Request], httpx2.Response]

API_KEY: Final = "test-quiz-api-key-for-fake-endpoint-000"
BASE_URL: Final = "http://llm.test/v1"
CHAT_MODEL: Final = "chat-model-test"
MAX_OUTPUT_TOKENS: Final = 2500

QUIZ_REQUEST: Final = QuizRequest(
    sources=(
        QuizContextPassage(
            label="S1",
            document_title="forgetting-curve.md",
            heading="Spaced repetition",
            page_start=None,
            page_end=None,
            content="Each review makes the next loss slower than the one before.",
        ),
    ),
    question_count=2,
    difficulty="mixed",
    topic="Spaced repetition",
)

VALID_QUIZ_JSON: Final[dict[str, Any]] = {
    "questions": [
        {
            "question": "What effect does each spaced review have on memory loss?",
            "options": [
                "It accelerates forgetting immediately.",
                "It makes the next loss slower than before.",
                "It erases prior lecture notes.",
                "It removes the need for practice.",
            ],
            "correct_answer": 1,
            "explanation": "The passage notes that each review slows subsequent memory loss.",
            "topic": "Spaced repetition",
            "difficulty": "easy",
        },
        {
            "question": "When is spaced repetition most effective?",
            "options": [
                "Only after a year of zero practice.",
                "When reviewing happens repeatedly over intervals.",
                "Only during passive highlighting.",
                "When skipping difficult topics completely.",
            ],
            "correct_answer": 1,
            "explanation": "Repeated reviews across intervals slow forgetting.",
            "topic": "Spaced repetition",
            "difficulty": "medium",
        },
    ]
}


class FakeEndpoint:
    def __init__(self) -> None:
        self.answers: list[httpx2.Response | Handler] = []
        self.requests: list[httpx2.Request] = []
        self.client = OpenAI(
            api_key=API_KEY,
            base_url=BASE_URL,
            max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(self._answer)),
        )

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        return answer if isinstance(answer, httpx2.Response) else answer(request)

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture
def endpoint() -> Iterator[FakeEndpoint]:
    fake = FakeEndpoint()
    yield fake
    fake.client.close()


@pytest.fixture
def _fresh_clients() -> Iterator[None]:
    get_openai_client.cache_clear()
    yield
    get_openai_client.cache_clear()


def _llm(client: OpenAI, mode: StructuredOutputMode = "json_schema") -> OpenAILLMProvider:
    return OpenAILLMProvider(
        client=client,
        options=ChatOptions(
            model=CHAT_MODEL,
            structured_output=mode,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        ),
    )


def _chat(
    content: str | None,
    *,
    finish_reason: str = "stop",
    refusal: str | None = None,
    usage: tuple[int, int] | None = None,
) -> httpx2.Response:
    body: dict[str, Any] = {
        "id": "chatcmpl-quiz-test",
        "object": "chat.completion",
        "created": 0,
        "model": f"{CHAT_MODEL}-2026-12-01",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"content": content, "refusal": refusal},
            }
        ],
    }
    if usage is not None:
        prompt_tokens, completion_tokens = usage
        body["usage"] = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
    return httpx2.Response(200, json=body)


def _error(
    status: int,
    *,
    code: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx2.Response:
    return httpx2.Response(
        status,
        headers=headers,
        json={"error": {"message": "Request failed.", "type": None, "code": code}},
    )


def test_generate_quiz_sends_strict_schema_and_returns_validated_result(
    endpoint: FakeEndpoint,
) -> None:
    endpoint.answers.append(_chat(json.dumps(VALID_QUIZ_JSON), usage=(220, 140)))

    result = _llm(endpoint.client).generate_quiz(QUIZ_REQUEST, timeout_budget_seconds=18.0)

    [body] = endpoint.bodies()
    assert body["model"] == CHAT_MODEL
    assert body["max_completion_tokens"] == MAX_OUTPUT_TOKENS
    assert body["messages"] == quiz_messages(QUIZ_REQUEST)
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "QuizGenerationPayload",
            "schema": QuizGenerationPayload.model_json_schema(),
            "strict": True,
        },
    }
    assert result == QuizResult(
        quiz=QuizGenerationPayload.model_validate(VALID_QUIZ_JSON),
        model=CHAT_MODEL,
        prompt_tokens=220,
        completion_tokens=140,
    )


def test_generate_quiz_repairs_schema_violation_once_and_accumulates_tokens(
    endpoint: FakeEndpoint,
) -> None:
    bad_bool_answer = {"questions": [VALID_QUIZ_JSON["questions"][0] | {"correct_answer": True}]}
    endpoint.answers += [
        _chat(json.dumps(bad_bool_answer), usage=(100, 30)),
        _chat(json.dumps(VALID_QUIZ_JSON), usage=(120, 90)),
    ]

    result = _llm(endpoint.client).generate_quiz(QUIZ_REQUEST, timeout_budget_seconds=20.0)

    assert len(endpoint.requests) == 2
    assert result.quiz == QuizGenerationPayload.model_validate(VALID_QUIZ_JSON)
    assert (result.prompt_tokens, result.completion_tokens) == (220, 120)


@pytest.mark.parametrize(
    "answers",
    [
        [_chat('{"questions": []}'), _chat('{"questions": [{"question": "Only one field"}]}')],
        [_chat("not json at all"), _chat('{"questions": "not-a-list"}')],
        [_chat(None, refusal="I cannot comply.")],
        [_chat('{"questions": [', finish_reason="length")],
        [_chat(None, finish_reason="content_filter")],
    ],
    ids=["unrepairable-schema", "invalid-json", "refusal", "cut-off", "filtered"],
)
def test_generate_quiz_maps_invalid_answers_to_ai_invalid_output(
    endpoint: FakeEndpoint, answers: list[httpx2.Response]
) -> None:
    endpoint.answers.extend(answers)

    with pytest.raises(ProviderRequestError) as caught:
        _llm(endpoint.client).generate_quiz(QUIZ_REQUEST)

    assert caught.value.code == "ai_invalid_output"
    assert not caught.value.transient


def test_generate_quiz_maps_timeout_and_quota_and_exhausted_budget(
    endpoint: FakeEndpoint,
) -> None:
    with pytest.raises(ProviderUnavailableError) as caught_budget:
        _llm(endpoint.client).generate_quiz(QUIZ_REQUEST, timeout_budget_seconds=0.0)
    assert caught_budget.value.code == "ai_unavailable"
    assert endpoint.requests == []

    endpoint.answers.append(_error(503, headers={"retry-after": "15"}))
    with pytest.raises(ProviderUnavailableError) as caught_503:
        _llm(endpoint.client).generate_quiz(QUIZ_REQUEST)
    assert caught_503.value.retry_after_seconds == 15.0

    endpoint.answers.append(_error(429, code="insufficient_quota"))
    with pytest.raises(ProviderRequestError) as caught_quota:
        _llm(endpoint.client).generate_quiz(QUIZ_REQUEST)
    assert caught_quota.value.code == "ai_quota_exceeded"


def test_quiz_factory_and_deps_builders_respect_offline_and_live_limits(
    settings: Settings,
) -> None:
    assert isinstance(build_quiz_llm_provider(settings), MockLLMProvider)
    assert isinstance(build_quiz_query_embedder(settings), HashingEmbeddingProvider)
    assert isinstance(get_quiz_llm_provider(settings), MockLLMProvider)
    assert isinstance(get_quiz_query_embedder(settings), HashingEmbeddingProvider)


@pytest.mark.usefixtures("_fresh_clients")
def test_quiz_factory_live_providers_use_quiz_timeouts_tokens_and_zero_retries() -> None:
    live = Settings(
        environment="test",
        openai_api_key=SecretStr(API_KEY),
        llm_max_retries=3,
        quiz_llm_timeout_seconds=22.0,
        quiz_embedding_timeout_seconds=5.0,
        quiz_max_output_tokens=2500,
    )

    llm = build_quiz_llm_provider(live)
    embedder = build_quiz_query_embedder(live)

    assert isinstance(llm, OpenAILLMProvider)
    assert llm.client.timeout == Timeout(22.0, connect=CONNECT_TIMEOUT_SECONDS)
    assert llm.client.max_retries == QUIZ_LLM_MAX_RETRIES == 0
    assert llm.options.max_output_tokens == 2500
    assert isinstance(embedder, OpenAIEmbeddingProvider)
    assert embedder.client.timeout == Timeout(5.0, connect=CONNECT_TIMEOUT_SECONDS)
    assert embedder.client.max_retries == 0
