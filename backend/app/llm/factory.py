"""Choosing the analysis and embedding providers that the settings ask for."""

from dataclasses import dataclass
from functools import cache, lru_cache
from typing import Final

import structlog
from openai import OpenAI, Timeout

from app.core.config import DEFAULT_OPENAI_BASE_URL, ProviderEndpoint, ResolvedProvider, Settings
from app.llm.base import EmbeddingProvider, LLMProvider
from app.llm.mock_provider import (
    MOCK_ANALYSIS_MODEL,
    MOCK_EMBEDDING_MODEL,
    HashingEmbeddingProvider,
    MockLLMProvider,
)
from app.llm.openai_provider import OpenAIEmbeddingProvider, OpenAILLMProvider
from app.llm.structured import ChatOptions

logger = structlog.get_logger(__name__)

CONNECT_TIMEOUT_SECONDS: Final = 5.0
# A search or chat turn waits for its remote calls, and a retry would exceed the web app's
# 30 s proxy limit.
QUERY_EMBEDDING_MAX_RETRIES: Final = 0
CHAT_LLM_MAX_RETRIES: Final = 0
QUIZ_LLM_MAX_RETRIES: Final = 0


@dataclass(frozen=True, slots=True)
class ModelChoice:
    """A provider and the name of its model, as stored with each document it processes."""

    provider: ResolvedProvider
    model: str


@dataclass(frozen=True, slots=True)
class ModelSelection:
    """The model that analyses documents and the one that embeds their chunks."""

    chat: ModelChoice
    embedding: ModelChoice


def selected_models(settings: Settings) -> ModelSelection:
    """The models that the builders below pick for these settings, found without a client."""
    chat = ModelChoice("mock", MOCK_ANALYSIS_MODEL)
    if chat_endpoint(settings) is not None:
        chat = ModelChoice("openai", settings.llm_model)
    embedding = ModelChoice("mock", MOCK_EMBEDDING_MODEL)
    if embedding_endpoint(settings) is not None:
        embedding = ModelChoice("openai", settings.embedding_model)
    return ModelSelection(chat=chat, embedding=embedding)


def build_llm_provider(settings: Settings) -> LLMProvider:
    """The chat model the settings select, or the offline heuristic analysis."""
    return _llm_provider(
        settings,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
        max_output_tokens=settings.llm_max_output_tokens,
    )


def build_chat_llm_provider(settings: Settings) -> LLMProvider:
    """The chat model held to a chat turn's time and output limits, never retried."""
    return _llm_provider(
        settings,
        timeout_seconds=settings.chat_llm_timeout_seconds,
        max_retries=CHAT_LLM_MAX_RETRIES,
        max_output_tokens=settings.chat_max_output_tokens,
    )


def build_quiz_llm_provider(settings: Settings) -> LLMProvider:
    """The chat model held to quiz generation's time and output limits, never retried."""
    return _llm_provider(
        settings,
        timeout_seconds=settings.quiz_llm_timeout_seconds,
        max_retries=QUIZ_LLM_MAX_RETRIES,
        max_output_tokens=settings.quiz_max_output_tokens,
    )


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """The embeddings model the settings select, or the offline hashing embeddings."""
    return _embedding_provider(
        settings, settings.embedding_timeout_seconds, settings.llm_max_retries
    )


def build_query_embedder(settings: Settings) -> EmbeddingProvider:
    """The embeddings model of build_embedding_provider, held to a search's time limits.

    A search waits for its query's embedding, so each call gets the shorter
    search_embedding_timeout_seconds and is never retried.
    """
    return _embedding_provider(
        settings, settings.search_embedding_timeout_seconds, QUERY_EMBEDDING_MAX_RETRIES
    )


def build_chat_query_embedder(settings: Settings) -> EmbeddingProvider:
    """The embeddings model held to a chat turn's shorter query-embedding timeout."""
    return _embedding_provider(
        settings, settings.chat_embedding_timeout_seconds, QUERY_EMBEDDING_MAX_RETRIES
    )


def build_quiz_query_embedder(settings: Settings) -> EmbeddingProvider:
    """The embeddings model held to quiz topic retrieval's shorter timeout."""
    return _embedding_provider(
        settings, settings.quiz_embedding_timeout_seconds, QUERY_EMBEDDING_MAX_RETRIES
    )


@lru_cache
def get_openai_client(
    api_key: str, base_url: str, timeout_seconds: float, max_retries: int
) -> OpenAI:
    """One client per endpoint and limits, so its connections are reused between documents
    and between searches.

    Keyed by plain values because Settings are not hashable. A client is made on first use,
    never at import, so each forked worker process makes its own. The key and URL are always
    given, so the SDK never falls back to OPENAI_API_KEY or OPENAI_BASE_URL itself.
    """
    client = OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=Timeout(timeout_seconds, connect=min(CONNECT_TIMEOUT_SECONDS, timeout_seconds)),
        max_retries=max_retries,
    )
    # No argument keeps the SDK from filling these from OPENAI_ORG_ID, OPENAI_PROJECT_ID and
    # OPENAI_CUSTOM_HEADERS, and it would send them with every request, whatever the URL;
    # the custom headers could even replace the key. The settings configure none of them.
    client.organization = None
    client.project = None
    client._custom_headers = {}
    return client


def chat_endpoint(settings: Settings) -> ProviderEndpoint | None:
    """Where analysis requests go, or None for the offline analysis."""
    if settings.resolved_llm_provider == "mock" or settings.openai_api_key is None:
        return None
    # The chat key is only ever sent to LLM_BASE_URL, or to OpenAI when that is blank.
    return ProviderEndpoint(
        api_key=settings.openai_api_key,
        base_url=settings.llm_base_url or DEFAULT_OPENAI_BASE_URL,
    )


def embedding_endpoint(settings: Settings) -> ProviderEndpoint | None:
    """Where embedding requests go, or None for the offline embeddings."""
    if settings.resolved_embedding_provider == "mock":
        return None
    return settings.embedding_endpoint


def _llm_provider(
    settings: Settings, *, timeout_seconds: float, max_retries: int, max_output_tokens: int
) -> LLMProvider:
    _log_selection(settings)
    endpoint = chat_endpoint(settings)
    if endpoint is None:
        return MockLLMProvider()
    options = ChatOptions(
        model=settings.llm_model,
        structured_output=settings.llm_structured_output,
        max_output_tokens=max_output_tokens,
    )
    client = _client(endpoint, timeout_seconds, max_retries)
    return OpenAILLMProvider(client=client, options=options)


def _embedding_provider(
    settings: Settings, timeout_seconds: float, max_retries: int
) -> EmbeddingProvider:
    """The model that embeds chunks and queries alike, with these limits on each call."""
    _log_selection(settings)
    endpoint = embedding_endpoint(settings)
    if endpoint is None:
        return HashingEmbeddingProvider()
    client = _client(endpoint, timeout_seconds, max_retries)
    return OpenAIEmbeddingProvider(client=client, model=settings.embedding_model)


def _client(endpoint: ProviderEndpoint, timeout_seconds: float, max_retries: int) -> OpenAI:
    return get_openai_client(
        endpoint.api_key.get_secret_value(), endpoint.base_url, timeout_seconds, max_retries
    )


def _log_selection(settings: Settings) -> None:
    _log_once(selected_models(settings))


# Cached so that a process logs its providers once, not for every document or search. Keys
# and URLs are never logged.
@cache
def _log_once(selection: ModelSelection) -> None:
    logger.info(
        "ai_providers_selected",
        llm_provider=selection.chat.provider,
        llm_model=selection.chat.model,
        embedding_provider=selection.embedding.provider,
        embedding_model=selection.embedding.model,
    )
