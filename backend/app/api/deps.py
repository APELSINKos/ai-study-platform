import ipaddress
from collections.abc import Iterator
from typing import Annotated, Final, cast

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
from redis import Redis
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.redis import get_redis_client
from app.core.request_auth import authenticate_request, check_csrf
from app.db.session import get_session_factory
from app.documents.queue import CeleryDocumentQueue, DocumentQueue
from app.documents.storage import FileStorage
from app.llm.base import EmbeddingProvider, LLMProvider
from app.llm.factory import (
    build_chat_llm_provider,
    build_chat_query_embedder,
    build_query_embedder,
    build_quiz_llm_provider,
    build_quiz_query_embedder,
)
from app.models.user import User
from app.services.auth import AuthService
from app.services.chat import ChatService
from app.services.documents import DocumentService
from app.services.quizzes import QuizService
from app.services.search import SearchService
from app.services.workspaces import WorkspaceService
from app.workers.celery_app import celery_app

_IPV6_RATE_LIMIT_PREFIX_BITS: Final = 64


def get_request_settings(request: Request) -> Settings:
    return cast("Settings", request.app.state.settings)


SettingsDep = Annotated[Settings, Depends(get_request_settings)]


def get_db(settings: SettingsDep) -> Iterator[Session]:
    with get_session_factory(settings.database_url)() as session:
        yield session


DbSession = Annotated[Session, Depends(get_db)]


def get_redis(settings: SettingsDep) -> Redis:
    return get_redis_client(settings.redis_url)


RedisClient = Annotated[Redis, Depends(get_redis)]


def get_auth_service(db: DbSession, settings: SettingsDep) -> AuthService:
    return AuthService(db, settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


def get_storage(settings: SettingsDep) -> FileStorage:
    return FileStorage(settings.storage_dir)


StorageDep = Annotated[FileStorage, Depends(get_storage)]


def get_workspace_service(db: DbSession, storage: StorageDep) -> WorkspaceService:
    return WorkspaceService(db, storage)


WorkspaceServiceDep = Annotated[WorkspaceService, Depends(get_workspace_service)]


def get_document_queue() -> DocumentQueue:
    return CeleryDocumentQueue(celery_app)


DocumentQueueDep = Annotated[DocumentQueue, Depends(get_document_queue)]


def get_document_service(
    db: DbSession, storage: StorageDep, queue: DocumentQueueDep, settings: SettingsDep
) -> DocumentService:
    return DocumentService(db, storage, queue, settings)


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


def get_query_embedder(settings: SettingsDep) -> EmbeddingProvider:
    # Built for each request, since Settings cannot be a cache key: the client behind a live
    # model is cached by get_openai_client, and the built-in embedder costs nothing to make.
    return build_query_embedder(settings)


QueryEmbedderDep = Annotated[EmbeddingProvider, Depends(get_query_embedder)]


def get_search_service(
    db: DbSession, settings: SettingsDep, embedder: QueryEmbedderDep
) -> SearchService:
    return SearchService(db, settings, embedder)


SearchServiceDep = Annotated[SearchService, Depends(get_search_service)]


def get_chat_query_embedder(settings: SettingsDep) -> EmbeddingProvider:
    return build_chat_query_embedder(settings)


ChatQueryEmbedderDep = Annotated[EmbeddingProvider, Depends(get_chat_query_embedder)]


def get_chat_llm_provider(settings: SettingsDep) -> LLMProvider:
    return build_chat_llm_provider(settings)


ChatLLMDep = Annotated[LLMProvider, Depends(get_chat_llm_provider)]


def get_chat_service(
    db: DbSession,
    settings: SettingsDep,
    embedder: ChatQueryEmbedderDep,
    llm: ChatLLMDep,
) -> ChatService:
    return ChatService(db, settings, embedder, llm)


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]


def get_quiz_query_embedder(settings: SettingsDep) -> EmbeddingProvider:
    return build_quiz_query_embedder(settings)


QuizQueryEmbedderDep = Annotated[EmbeddingProvider, Depends(get_quiz_query_embedder)]


def get_quiz_llm_provider(settings: SettingsDep) -> LLMProvider:
    return build_quiz_llm_provider(settings)


QuizLLMDep = Annotated[LLMProvider, Depends(get_quiz_llm_provider)]


def get_quiz_service(
    db: DbSession,
    settings: SettingsDep,
    embedder: QuizQueryEmbedderDep,
    llm: QuizLLMDep,
) -> QuizService:
    return QuizService(db, settings, embedder, llm)


QuizServiceDep = Annotated[QuizService, Depends(get_quiz_service)]

# tokenUrl points Swagger's "Authorize" dialog at /api/v1/auth/token; auto_error is
# disabled because a missing bearer token is not necessarily a failure here, the
# recall_access cookie is an equally valid way to authenticate.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


def collapse_ipv6(address: str) -> str:
    """Collapse an IPv6 address to its /64 network (one host can own a whole /64);
    IPv4 addresses and non-IP strings pass through unchanged."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return address
    if not isinstance(parsed, ipaddress.IPv6Address):
        return address
    network = ipaddress.ip_network(f"{address}/{_IPV6_RATE_LIMIT_PREFIX_BITS}", strict=False)
    return str(network.network_address)


def client_ip(request: Request) -> str:
    host = request.client.host if request.client is not None else "unknown"
    return collapse_ipv6(host)


def verify_csrf(request: Request) -> None:
    check_csrf(request.headers, request.cookies)


def get_current_user(
    request: Request,
    auth_service: AuthServiceDep,
    settings: SettingsDep,
    # Never read (authenticate_request parses the header itself); declared so that OpenAPI
    # documents the bearer scheme on every route that needs a signed-in user.
    _bearer_token: Annotated[str | None, Depends(oauth2_scheme)] = None,
) -> User:
    user_id = authenticate_request(
        request.method,
        request.headers,
        request.cookies,
        secret=settings.secret_key.get_secret_value(),
    )
    user = auth_service.get_active_user(user_id)
    request.state.user_id = str(user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
