from typing import Literal

from pydantic import BaseModel, Field

type AiMode = Literal["offline", "live"]


class AiInfo(BaseModel):
    mode: AiMode = Field(
        description="offline: the built-in analysis, embeddings and chat, which need no API key;"
        " live: the configured models."
    )
    chat_model: str = Field(
        description="The model that analyses documents and answers chat questions."
    )
    embedding_model: str = Field(
        description="The model that embeds chunks and queries for search and chat."
    )


class SearchInfo(BaseModel):
    max_query_chars: int = Field(
        description="The longest query a search accepts, not counting surrounding spaces."
    )


class ChatInfo(BaseModel):
    max_message_chars: int = Field(
        description="The longest message a chat turn accepts, not counting surrounding spaces."
    )
    max_scope_documents: int = Field(
        description="The most documents a chat session can be narrowed to."
    )
    max_messages_per_session: int = Field(
        description="The most messages one chat session can hold."
    )


class QuizInfo(BaseModel):
    min_questions: int = Field(description="The fewest questions a quiz can request.")
    max_questions: int = Field(description="The most questions a quiz can request.")
    default_questions: int = Field(description="The default number of questions in a new quiz.")
    max_scope_documents: int = Field(description="The most documents a quiz can be narrowed to.")
    max_topic_chars: int = Field(
        description="The longest quiz topic accepted, not counting surrounding spaces."
    )
    max_title_chars: int = Field(
        description="The longest quiz title accepted, not counting surrounding spaces."
    )


class MetaOut(BaseModel):
    max_upload_bytes: int = Field(description="The largest file that can be uploaded.")
    allowed_extensions: list[str] = Field(
        description="File name extensions that can be uploaded, in lower case with the dot."
    )
    max_pdf_pages: int = Field(description="A PDF with more pages is not processed.")
    max_active_documents_per_user: int = Field(
        description="How many of a user's documents may wait for, or go through, processing"
        " at once."
    )
    max_storage_bytes_per_user: int = Field(description="The total size of a user's files.")
    ai: AiInfo
    search: SearchInfo
    chat: ChatInfo
    quiz: QuizInfo
