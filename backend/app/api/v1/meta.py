from fastapi import APIRouter

from app.api.deps import SettingsDep
from app.core.config import Settings
from app.documents.validation import ALLOWED_EXTENSIONS
from app.llm.factory import selected_models
from app.models.chat_session import MAX_SCOPE_DOCUMENTS
from app.models.quiz import (
    DEFAULT_QUIZ_QUESTIONS,
    MAX_QUIZ_QUESTIONS,
    MIN_QUIZ_QUESTIONS,
    QUIZ_TITLE_MAX_LENGTH,
    QUIZ_TOPIC_MAX_LENGTH,
)
from app.schemas.chat import CHAT_MESSAGE_MAX_CHARS, MAX_MESSAGES_PER_SESSION
from app.schemas.meta import AiInfo, ChatInfo, MetaOut, QuizInfo, SearchInfo
from app.schemas.search import QUERY_MAX_CHARS

router = APIRouter(prefix="/meta", tags=["meta"])


def _ai_info(settings: Settings) -> AiInfo:
    # The worker builds its providers by the same rule, so these are the models in use.
    selection = selected_models(settings)
    offline = "mock" in (selection.chat.provider, selection.embedding.provider)
    return AiInfo(
        mode="offline" if offline else "live",
        chat_model=selection.chat.model,
        embedding_model=selection.embedding.model,
    )


@router.get(
    "", summary="Upload, search, chat and quiz limits, accepted file types and the AI models in use"
)
def get_meta(settings: SettingsDep) -> MetaOut:
    """Public, so the web app can check a file, query, message or quiz before it is sent.
    Names the models in use, never their keys or addresses."""
    return MetaOut(
        max_upload_bytes=settings.max_upload_bytes,
        allowed_extensions=list(ALLOWED_EXTENSIONS),
        max_pdf_pages=settings.max_pdf_pages,
        max_active_documents_per_user=settings.max_active_documents_per_user,
        max_storage_bytes_per_user=settings.max_storage_bytes_per_user,
        ai=_ai_info(settings),
        search=SearchInfo(max_query_chars=QUERY_MAX_CHARS),
        chat=ChatInfo(
            max_message_chars=CHAT_MESSAGE_MAX_CHARS,
            max_scope_documents=MAX_SCOPE_DOCUMENTS,
            max_messages_per_session=MAX_MESSAGES_PER_SESSION,
        ),
        quiz=QuizInfo(
            min_questions=MIN_QUIZ_QUESTIONS,
            max_questions=MAX_QUIZ_QUESTIONS,
            default_questions=DEFAULT_QUIZ_QUESTIONS,
            max_scope_documents=MAX_SCOPE_DOCUMENTS,
            max_topic_chars=QUIZ_TOPIC_MAX_LENGTH,
            max_title_chars=QUIZ_TITLE_MAX_LENGTH,
        ),
    )
