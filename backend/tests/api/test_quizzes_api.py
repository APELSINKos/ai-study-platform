import hashlib
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any, Final

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.api.deps import get_quiz_llm_provider, get_quiz_query_embedder
from app.core.body_limit import MAX_REQUEST_BODY_BYTES
from app.core.config import Settings
from app.llm.base import (
    AnalysisRequest,
    AnalysisResult,
    ChatRequest,
    ChatResult,
    ProviderRequestError,
    ProviderUnavailableError,
    QuizRequest,
    QuizResult,
)
from app.llm.mock_provider import (
    MOCK_ANALYSIS_MODEL,
    MOCK_EMBEDDING_MODEL,
    HashingEmbeddingProvider,
    MockLLMProvider,
)
from app.llm.schemas import QuizGenerationPayload, QuizQuestionPayload
from app.models.document import Document, DocumentStatus
from app.models.quiz import Quiz
from app.models.quiz_answer import QuizAnswer
from app.models.quiz_attempt import QuizAttempt
from app.models.quiz_question import QuizQuestion
from app.models.user import User
from app.repositories.document_chunks import ChunkRow, DocumentChunkRepository
from app.repositories.documents import DocumentRepository
from app.services.quizzes import MAX_ATTEMPTS_PER_QUIZ
from tests.api.conftest import csrf_headers, register

pytestmark = pytest.mark.integration

_WORKSPACES_PATH: Final = "/api/v1/workspaces"
_QUIZZES_PATH: Final = "/api/v1/quizzes"
_NOW: Final = datetime(2026, 12, 11, 10, 0, tzinfo=UTC)
_STATUS_FIELDS: Final[dict[DocumentStatus, dict[str, object]]] = {
    "ready": {"chunk_count": 1, "embedding_model": MOCK_EMBEDDING_MODEL, "processed_at": _NOW},
    "failed": {"error_code": "no_text"},
}


class _FakeQuizEmbedder:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._builtin = HashingEmbeddingProvider()
        self.calls: list[list[str]] = []
        self.in_transaction: list[bool] = []
        self.error: Exception | None = None

    @property
    def model_name(self) -> str:
        return MOCK_EMBEDDING_MODEL

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        self.in_transaction.append(self._session.in_transaction())
        if self.error is not None:
            raise self.error
        return self._builtin.embed(texts)


class _FakeQuizLLM:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._builtin = MockLLMProvider()
        self.requests: list[QuizRequest] = []
        self.in_transaction: list[bool] = []
        self.users_expired: list[list[bool]] = []
        self.error: Exception | None = None
        self.fixed_result: QuizResult | None = None

    @property
    def model_name(self) -> str:
        return MOCK_ANALYSIS_MODEL

    def analyze_document(self, request: AnalysisRequest) -> AnalysisResult:
        return self._builtin.analyze_document(request)

    def answer_question(
        self, request: ChatRequest, *, timeout_budget_seconds: float | None = None
    ) -> ChatResult:
        return self._builtin.answer_question(request, timeout_budget_seconds=timeout_budget_seconds)

    def generate_quiz(
        self, request: QuizRequest, *, timeout_budget_seconds: float | None = None
    ) -> QuizResult:
        self.requests.append(request)
        self.in_transaction.append(self._session.in_transaction())
        loaded = self._session.identity_map.values()
        self.users_expired.append(
            [inspect(user).expired for user in loaded if isinstance(user, User)]
        )
        if self.error is not None:
            raise self.error
        if self.fixed_result is not None:
            return self.fixed_result
        return self._builtin.generate_quiz(request, timeout_budget_seconds=timeout_budget_seconds)


@pytest.fixture(autouse=True)
def quiz_embedder(auth_app: FastAPI, db_session: Session) -> _FakeQuizEmbedder:
    fake = _FakeQuizEmbedder(db_session)
    auth_app.dependency_overrides[get_quiz_query_embedder] = lambda: fake
    return fake


@pytest.fixture(autouse=True)
def quiz_llm(auth_app: FastAPI, db_session: Session) -> _FakeQuizLLM:
    fake = _FakeQuizLLM(db_session)
    auth_app.dependency_overrides[get_quiz_llm_provider] = lambda: fake
    return fake


def _quiz_path(quiz_id: str) -> str:
    return f"{_QUIZZES_PATH}/{quiz_id}"


def _attempts_path(quiz_id: str) -> str:
    return f"{_QUIZZES_PATH}/{quiz_id}/attempts"


def _attempt_path(quiz_id: str, attempt_id: str) -> str:
    return f"{_QUIZZES_PATH}/{quiz_id}/attempts/{attempt_id}"


def _answer_path(quiz_id: str, attempt_id: str, question_id: str) -> str:
    return f"{_QUIZZES_PATH}/{quiz_id}/attempts/{attempt_id}/answers/{question_id}"


def _submit_path(quiz_id: str, attempt_id: str) -> str:
    return f"{_QUIZZES_PATH}/{quiz_id}/attempts/{attempt_id}/submit"


def _create_workspace(client: TestClient, name: str = "Memory and learning") -> str:
    response = client.post(_WORKSPACES_PATH, json={"name": name}, headers=csrf_headers(client))
    assert response.status_code == HTTPStatus.CREATED
    workspace_id: str = response.json()["id"]
    return workspace_id


def _add_document(
    session: Session, workspace_id: str, status: DocumentStatus = "ready", **values: object
) -> Document:
    document_id = uuid.uuid4()
    fields: dict[str, object] = {
        "id": document_id,
        "workspace_id": uuid.UUID(workspace_id),
        "original_filename": "forgetting.md",
        "content_type": "text/markdown",
        "size_bytes": 1024,
        "sha256": hashlib.sha256(document_id.bytes).hexdigest(),
        "storage_key": f"{workspace_id}/{document_id}.md",
        "status": status,
        **_STATUS_FIELDS.get(status, {}),
    }
    fields.update(values)
    document = DocumentRepository(session).add(Document(**fields))
    session.commit()
    return document


def _add_chunks(session: Session, document: Document, *contents: tuple[str, str | None]) -> None:
    rows = []
    for idx, (text_content, heading) in enumerate(contents):
        [vector] = HashingEmbeddingProvider().embed([text_content])
        rows.append(
            ChunkRow(
                chunk_index=idx,
                content=text_content,
                heading=heading,
                page_start=None,
                page_end=None,
                char_count=len(text_content),
                embedding=vector,
            )
        )
    DocumentChunkRepository(session).replace_for_document(document.id, document.workspace_id, rows)
    session.commit()


def _create_quiz(client: TestClient, workspace_id: str, **fields: object) -> dict[str, Any]:
    response = client.post(
        _QUIZZES_PATH,
        json={"workspace_id": workspace_id, **fields},
        headers=csrf_headers(client),
    )
    assert response.status_code == HTTPStatus.CREATED, response.text
    body: dict[str, Any] = response.json()
    return body


def _assert_error(response: httpx2.Response, status: HTTPStatus, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


# --- authentication, CSRF, body limits and tenant isolation ---------------------


def test_all_nine_quiz_endpoints_require_authentication(
    auth_client: TestClient, quiz_embedder: _FakeQuizEmbedder, quiz_llm: _FakeQuizLLM
) -> None:
    qid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    question_id = str(uuid.uuid4())
    responses = [
        auth_client.post(_QUIZZES_PATH, json={"workspace_id": str(uuid.uuid4())}),
        auth_client.get(_QUIZZES_PATH),
        auth_client.get(_quiz_path(qid)),
        auth_client.delete(_quiz_path(qid)),
        auth_client.post(_attempts_path(qid)),
        auth_client.get(_attempts_path(qid)),
        auth_client.get(_attempt_path(qid, aid)),
        auth_client.put(_answer_path(qid, aid, question_id), json={"selected_answer": 0}),
        auth_client.post(_submit_path(qid, aid)),
    ]

    for response in responses:
        _assert_error(response, HTTPStatus.UNAUTHORIZED, "not_authenticated")
        assert response.headers["www-authenticate"] == "Bearer"
    assert quiz_embedder.calls == []
    assert quiz_llm.requests == []


def test_all_mutating_quiz_endpoints_require_csrf(
    user_client: TestClient, db_session: Session, quiz_llm: _FakeQuizLLM
) -> None:
    ws_id = _create_workspace(user_client)
    doc = _add_document(db_session, ws_id, title="Memory")
    _add_chunks(db_session, doc, ("Spaced repetition slows forgetting.", "Memory"))
    quiz = _create_quiz(user_client, ws_id, question_count=2)
    quiz_id = quiz["id"]
    question_id = quiz["questions"][0]["id"]
    attempt = user_client.post(_attempts_path(quiz_id), headers=csrf_headers(user_client)).json()
    attempt_id = attempt["id"]

    responses = [
        user_client.post(_QUIZZES_PATH, json={"workspace_id": ws_id}),
        user_client.delete(_quiz_path(quiz_id)),
        user_client.post(_attempts_path(quiz_id)),
        user_client.put(
            _answer_path(quiz_id, attempt_id, question_id), json={"selected_answer": 0}
        ),
        user_client.post(_submit_path(quiz_id, attempt_id)),
    ]

    for response in responses:
        _assert_error(response, HTTPStatus.FORBIDDEN, "csrf_failed")
    assert len(quiz_llm.requests) == 1


def test_bearer_token_authenticates_all_nine_quiz_endpoints_without_csrf(
    auth_app: FastAPI, auth_client: TestClient, db_session: Session
) -> None:
    registered = register(auth_client, email="quiz-bearer@example.com").json()
    headers = {"Authorization": f"Bearer {registered['access_token']}"}
    ws_id = _create_workspace(auth_client, "Bearer workspace")
    doc = _add_document(db_session, ws_id, title="Recall")
    _add_chunks(
        db_session,
        doc,
        ("Active recall beats passive reading.", "Recall"),
        ("Spaced intervals strengthen retention.", "Intervals"),
    )

    with TestClient(auth_app) as bearer:
        created = bearer.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id, "question_count": 2},
            headers=headers,
        )
        assert created.status_code == HTTPStatus.CREATED, created.text
        quiz_id = created.json()["id"]
        q1_id = created.json()["questions"][0]["id"]
        q2_id = created.json()["questions"][1]["id"]

        assert bearer.get(_QUIZZES_PATH, headers=headers).status_code == HTTPStatus.OK
        assert bearer.get(_quiz_path(quiz_id), headers=headers).status_code == HTTPStatus.OK

        started = bearer.post(_attempts_path(quiz_id), headers=headers)
        assert started.status_code == HTTPStatus.CREATED
        attempt_id = started.json()["id"]

        put_res = bearer.put(
            _answer_path(quiz_id, attempt_id, q1_id),
            json={"selected_answer": 0},
            headers=headers,
        )
        assert put_res.status_code == HTTPStatus.OK

        get_att = bearer.get(_attempt_path(quiz_id, attempt_id), headers=headers)
        assert get_att.status_code == HTTPStatus.OK
        assert get_att.json()["answers"][0]["correct_answer"] is None

        submitted = bearer.post(
            _submit_path(quiz_id, attempt_id),
            json={"answers": [{"question_id": q2_id, "selected_answer": 1}]},
            headers=headers,
        )
        assert submitted.status_code == HTTPStatus.OK
        assert submitted.json()["status"] == "completed"

        listed_attempts = bearer.get(_attempts_path(quiz_id), headers=headers)
        assert listed_attempts.status_code == HTTPStatus.OK
        assert listed_attempts.json()["total"] == 1

        deleted = bearer.delete(_quiz_path(quiz_id), headers=headers)
        assert deleted.status_code == HTTPStatus.NO_CONTENT


def test_request_body_over_one_mib_is_rejected_on_quiz_mutating_routes(
    user_client: TestClient, db_session: Session
) -> None:
    ws_id = _create_workspace(user_client)
    doc = _add_document(db_session, ws_id, title="Notes")
    _add_chunks(db_session, doc, ("One useful note.", "Notes"))
    quiz = _create_quiz(user_client, ws_id, question_count=1)
    attempt = user_client.post(_attempts_path(quiz["id"]), headers=csrf_headers(user_client)).json()
    oversized = b'{"padding":"' + (b"a" * MAX_REQUEST_BODY_BYTES) + b'"}'
    headers = {**csrf_headers(user_client), "Content-Type": "application/json"}

    for url, method in (
        (_QUIZZES_PATH, user_client.post),
        (_answer_path(quiz["id"], attempt["id"], quiz["questions"][0]["id"]), user_client.put),
        (_submit_path(quiz["id"], attempt["id"]), user_client.post),
    ):
        _assert_error(
            method(url, content=oversized, headers=headers),
            HTTPStatus.CONTENT_TOO_LARGE,
            "payload_too_large",
        )


def test_two_user_isolation_across_all_quiz_endpoints_returns_404_with_zero_ai_calls(
    user_client: TestClient,
    other_user_client: TestClient,
    db_session: Session,
    quiz_embedder: _FakeQuizEmbedder,
    quiz_llm: _FakeQuizLLM,
) -> None:
    ws_id = _create_workspace(user_client, "Owner WS")
    doc = _add_document(db_session, ws_id, title="Private")
    _add_chunks(db_session, doc, ("Private study content.", "Private"))
    quiz = _create_quiz(user_client, ws_id, question_count=2)
    quiz_id = quiz["id"]
    question_id = quiz["questions"][0]["id"]
    attempt = user_client.post(_attempts_path(quiz_id), headers=csrf_headers(user_client)).json()
    attempt_id = attempt["id"]
    other_ws_id = _create_workspace(other_user_client, "Stranger WS")

    quiz_embedder.calls.clear()
    quiz_llm.requests.clear()

    other_list = other_user_client.get(_QUIZZES_PATH)
    assert other_list.status_code == HTTPStatus.OK
    assert other_list.json()["items"] == []

    _assert_error(
        other_user_client.get(_QUIZZES_PATH, params={"workspace_id": ws_id}),
        HTTPStatus.NOT_FOUND,
        "workspace_not_found",
    )
    _assert_error(
        other_user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id},
            headers=csrf_headers(other_user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "workspace_not_found",
    )
    _assert_error(
        other_user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": other_ws_id, "document_ids": [str(doc.id)]},
            headers=csrf_headers(other_user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "document_not_found",
    )
    _assert_error(
        other_user_client.get(_quiz_path(quiz_id)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.delete(_quiz_path(quiz_id), headers=csrf_headers(other_user_client)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.post(_attempts_path(quiz_id), headers=csrf_headers(other_user_client)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.get(_attempts_path(quiz_id)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.get(_attempt_path(quiz_id, attempt_id)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.put(
            _answer_path(quiz_id, attempt_id, question_id),
            json={"selected_answer": 0},
            headers=csrf_headers(other_user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    _assert_error(
        other_user_client.post(
            _submit_path(quiz_id, attempt_id),
            headers=csrf_headers(other_user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    assert quiz_embedder.calls == []
    assert quiz_llm.requests == []


# --- generation, listing, redaction, grading and error mapping ------------------


def test_generate_quiz_redacts_answers_and_supports_topic_and_scope(
    user_client: TestClient,
    db_session: Session,
    quiz_embedder: _FakeQuizEmbedder,
    quiz_llm: _FakeQuizLLM,
) -> None:
    ws_id = _create_workspace(user_client, "Databases")
    doc1 = _add_document(db_session, ws_id, title="Normal Forms")
    doc2 = _add_document(db_session, ws_id, title="Indexing")
    _add_chunks(
        db_session,
        doc1,
        ("First normal form requires atomic values in every column.", "1NF"),
    )
    _add_chunks(
        db_session,
        doc2,
        ("B-tree indexes accelerate range queries in relational databases.", "B-trees"),
    )

    quiz = _create_quiz(
        user_client,
        ws_id,
        topic="  B-tree\nindexes  ",
        question_count=3,
        difficulty="hard",
        document_ids=[str(doc2.id)],
    )

    assert quiz_embedder.calls == [["B-tree indexes"]]
    assert quiz_embedder.in_transaction == [False]
    assert quiz_llm.in_transaction == [False]
    assert quiz["title"] == "B-tree indexes — Quiz"
    assert quiz["topic"] == "B-tree indexes"
    assert quiz["difficulty"] == "hard"
    assert quiz["question_count"] == 3
    assert quiz["document_ids"] == [str(doc2.id)]
    assert quiz["attempt_count"] == 0
    assert quiz["latest_attempt"] is None
    assert quiz["active_attempt"] is None
    assert quiz["recent_attempts"] == []
    for question in quiz["questions"]:
        assert "correct_answer" not in question
        assert "explanation" not in question
        assert len(question["options"]) == 4


def test_generate_quiz_conflict_and_provider_error_codes(
    user_client: TestClient,
    db_session: Session,
    quiz_llm: _FakeQuizLLM,
) -> None:
    empty_ws = _create_workspace(user_client, "Empty WS")
    _assert_error(
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": empty_ws},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.CONFLICT,
        "quiz_no_ready_documents",
    )

    ws_id = _create_workspace(user_client, "Populated WS")
    doc = _add_document(db_session, ws_id, title="Biology")
    _add_chunks(db_session, doc, ("Photosynthesis converts sunlight into chemical energy.", "Bio"))

    _assert_error(
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id, "topic": "quantum chromodynamics"},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.CONFLICT,
        "quiz_no_matching_passages",
    )

    quiz_llm.error = ProviderUnavailableError("Busy", retry_after_seconds=45.0)
    res_unavail = user_client.post(
        _QUIZZES_PATH,
        json={"workspace_id": ws_id},
        headers=csrf_headers(user_client),
    )
    _assert_error(res_unavail, HTTPStatus.SERVICE_UNAVAILABLE, "quiz_unavailable")
    assert res_unavail.headers["retry-after"] == "45"

    quiz_llm.error = ProviderRequestError("Quota out", code="ai_quota_exceeded")
    _assert_error(
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.SERVICE_UNAVAILABLE,
        "quiz_quota_exceeded",
    )

    quiz_llm.error = ProviderRequestError("Bad JSON", code="ai_invalid_output")
    _assert_error(
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.SERVICE_UNAVAILABLE,
        "quiz_invalid_output",
    )


def test_generate_quiz_rate_limit_enforces_hourly_quota(
    user_client: TestClient,
    db_session: Session,
    integration_settings: Settings,
) -> None:
    integration_settings.quizzes_per_hour = 2
    ws_id = _create_workspace(user_client, "Rate Limit")
    doc = _add_document(db_session, ws_id, title="Notes")
    _add_chunks(db_session, doc, ("Spaced repetition helps recall.", "Memory"))

    assert (
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id, "question_count": 1},
            headers=csrf_headers(user_client),
        ).status_code
        == HTTPStatus.CREATED
    )
    assert (
        user_client.post(
            _QUIZZES_PATH,
            json={"workspace_id": ws_id, "question_count": 1},
            headers=csrf_headers(user_client),
        ).status_code
        == HTTPStatus.CREATED
    )
    limited = user_client.post(
        _QUIZZES_PATH,
        json={"workspace_id": ws_id, "question_count": 1},
        headers=csrf_headers(user_client),
    )
    _assert_error(limited, HTTPStatus.TOO_MANY_REQUESTS, "rate_limited")
    assert int(limited.headers["retry-after"]) >= 1


@pytest.mark.parametrize(
    ("payload_factory", "field"),
    [
        (lambda ws: {"workspace_id": ws, "question_count": 0}, "question_count"),
        (lambda ws: {"workspace_id": ws, "question_count": 21}, "question_count"),
        (lambda ws: {"workspace_id": ws, "question_count": True}, "question_count"),
        (lambda ws: {"workspace_id": ws, "difficulty": "extreme"}, "difficulty"),
        (lambda ws: {"workspace_id": ws, "document_ids": []}, "document_ids"),
        (lambda ws: {"workspace_id": ws, "title": "T" * 201}, "title"),
        (lambda ws: {"workspace_id": ws, "topic": "T" * 121}, "topic"),
        (lambda ws: {"workspace_id": ws, "topic": "Bad\x00topic"}, "topic"),
    ],
    ids=[
        "count-0",
        "count-21",
        "count-bool",
        "bad-difficulty",
        "empty-docs",
        "long-title",
        "long-topic",
        "nul-topic",
    ],
)
def test_generate_quiz_validation_errors(
    user_client: TestClient,
    payload_factory: Callable[[str], dict[str, object]],
    field: str,
) -> None:
    ws_id = _create_workspace(user_client)
    response = user_client.post(
        _QUIZZES_PATH, json=payload_factory(ws_id), headers=csrf_headers(user_client)
    )
    _assert_error(response, HTTPStatus.UNPROCESSABLE_ENTITY, "validation_error")
    assert [d["field"] for d in response.json()["error"]["details"]] == [field]


def test_attempt_lifecycle_redaction_and_topic_breakdown(
    user_client: TestClient,
    db_session: Session,
    quiz_llm: _FakeQuizLLM,
) -> None:
    ws1 = _create_workspace(user_client, "WS One")
    doc1 = _add_document(db_session, ws1, title="Course Notes")
    _add_chunks(db_session, doc1, ("SQL joins combine rows across tables.", "SQL"))

    quiz_llm.fixed_result = QuizResult(
        quiz=QuizGenerationPayload(
            questions=[
                QuizQuestionPayload(
                    question="Question 1 on SQL?",
                    options=["Ans A", "Ans B", "Ans C", "Ans D"],
                    correct_answer=0,
                    explanation="Because Ans A is right.",
                    topic="SQL",
                    difficulty="easy",
                ),
                QuizQuestionPayload(
                    question="Question 2 on SQL?",
                    options=["Opt 0", "Opt 1", "Opt 2", "Opt 3"],
                    correct_answer=2,
                    explanation="Because Opt 2 is right.",
                    topic="SQL",
                    difficulty="medium",
                ),
                QuizQuestionPayload(
                    question="Question 3 on Indexing?",
                    options=["Idx 0", "Idx 1", "Idx 2", "Idx 3"],
                    correct_answer=3,
                    explanation="Because Idx 3 is right.",
                    topic="Indexing",
                    difficulty="hard",
                ),
            ]
        ),
        model=MOCK_ANALYSIS_MODEL,
        prompt_tokens=15,
        completion_tokens=45,
    )
    q_main = _create_quiz(user_client, ws1, title="SQL & Indexing Quiz", question_count=3)
    quiz_llm.fixed_result = None
    q1_id, q2_id, q3_id = [q["id"] for q in q_main["questions"]]

    att1 = user_client.post(_attempts_path(q_main["id"]), headers=csrf_headers(user_client)).json()
    att1_id = att1["id"]
    assert att1["status"] == "in_progress"
    assert att1["topic_breakdown"] == []

    # Save Q1 (wrong -> 1) then update Q1 (right -> 0), and save Q2 (wrong -> 0).
    user_client.put(
        _answer_path(q_main["id"], att1_id, q1_id),
        json={"selected_answer": 1},
        headers=csrf_headers(user_client),
    )
    put1 = user_client.put(
        _answer_path(q_main["id"], att1_id, q1_id),
        json={"selected_answer": 0},
        headers=csrf_headers(user_client),
    )
    assert put1.json()["answered_count"] == 1
    put2 = user_client.put(
        _answer_path(q_main["id"], att1_id, q2_id),
        json={"selected_answer": 0},
        headers=csrf_headers(user_client),
    )
    assert put2.json()["answered_count"] == 2

    # GET quiz shows active_attempt with redacted answer grading details.
    detail = user_client.get(_quiz_path(q_main["id"])).json()
    assert detail["active_attempt"]["id"] == att1_id
    for ans in detail["active_attempt"]["answers"]:
        assert ans["is_correct"] is None
        assert ans["correct_answer"] is None
        assert ans["explanation"] is None

    # Submit with Q3 (correct -> 3): 2/3 correct -> 67%, SQL 1/2 (50%), Indexing 1/1 (100%).
    submit_res = user_client.post(
        _submit_path(q_main["id"], att1_id),
        json={"answers": [{"question_id": q3_id, "selected_answer": 3}]},
        headers=csrf_headers(user_client),
    )
    assert submit_res.status_code == HTTPStatus.OK, submit_res.text
    graded = submit_res.json()
    assert graded["status"] == "completed"
    assert graded["correct_count"] == 2
    assert graded["score_percent"] == 67
    assert graded["topic_breakdown"] == [
        {"topic": "SQL", "total": 2, "correct": 1, "accuracy_percent": 50},
        {"topic": "Indexing", "total": 1, "correct": 1, "accuracy_percent": 100},
    ]
    assert [
        (a["selected_answer"], a["is_correct"], a["correct_answer"], a["explanation"])
        for a in graded["answers"]
    ] == [
        (0, True, 0, "Because Ans A is right."),
        (0, False, 2, "Because Opt 2 is right."),
        (3, True, 3, "Because Idx 3 is right."),
    ]

    # Start attempt 2 and submit via empty body after PUTs.
    att2 = user_client.post(_attempts_path(q_main["id"]), headers=csrf_headers(user_client)).json()
    for q_id, choice in ((q1_id, 0), (q2_id, 2), (q3_id, 3)):
        user_client.put(
            _answer_path(q_main["id"], att2["id"], q_id),
            json={"selected_answer": choice},
            headers=csrf_headers(user_client),
        )
    submit2 = user_client.post(
        _submit_path(q_main["id"], att2["id"]),
        json={},
        headers=csrf_headers(user_client),
    )
    assert submit2.status_code == HTTPStatus.OK
    assert submit2.json()["score_percent"] == 100

    # Attempt history pagination (newest first) and workspace filter.
    att_page1 = user_client.get(
        _attempts_path(q_main["id"]), params={"page": 1, "page_size": 1}
    ).json()
    att_page2 = user_client.get(
        _attempts_path(q_main["id"]), params={"page": 2, "page_size": 1}
    ).json()
    assert att_page1["total"] == 2
    assert att_page1["items"][0]["id"] == att2["id"]
    assert att_page2["items"][0]["id"] == att1_id

    ws1_quizzes = user_client.get(_QUIZZES_PATH, params={"workspace_id": ws1}).json()
    assert ws1_quizzes["total"] == 1
    assert ws1_quizzes["items"][0]["attempt_count"] == 2
    assert ws1_quizzes["items"][0]["latest_attempt"]["id"] == att2["id"]


def test_attempt_validation_foreign_questions_incomplete_and_completed_guards(
    user_client: TestClient, db_session: Session
) -> None:
    ws1 = _create_workspace(user_client, "WS Guards")
    ws2 = _create_workspace(user_client, "WS Foreign")
    doc1 = _add_document(db_session, ws1, title="Notes 1")
    doc2 = _add_document(db_session, ws2, title="Notes 2")
    _add_chunks(db_session, doc1, ("First topic sentence.", "T1"))
    _add_chunks(db_session, doc2, ("Second topic sentence.", "T2"))

    q_main = _create_quiz(user_client, ws1, question_count=2)
    q_other = _create_quiz(user_client, ws2, question_count=1)
    q1_id, q2_id = [q["id"] for q in q_main["questions"]]
    att1_id = user_client.post(
        _attempts_path(q_main["id"]), headers=csrf_headers(user_client)
    ).json()["id"]

    _assert_error(
        user_client.put(
            _answer_path(q_main["id"], att1_id, q1_id),
            json={"selected_answer": True},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_error",
    )
    _assert_error(
        user_client.put(
            _answer_path(q_main["id"], att1_id, q_other["questions"][0]["id"]),
            json={"selected_answer": 0},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "quiz_question_not_found",
    )
    _assert_error(
        user_client.post(_submit_path(q_main["id"], att1_id), headers=csrf_headers(user_client)),
        HTTPStatus.CONFLICT,
        "quiz_attempt_incomplete",
    )
    _assert_error(
        user_client.post(
            _submit_path(q_main["id"], att1_id),
            json={
                "answers": [
                    {"question_id": q1_id, "selected_answer": 0},
                    {"question_id": q1_id, "selected_answer": 1},
                ]
            },
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "validation_error",
    )
    _assert_error(
        user_client.post(
            _submit_path(q_main["id"], att1_id),
            json={
                "answers": [{"question_id": q_other["questions"][0]["id"], "selected_answer": 0}]
            },
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.NOT_FOUND,
        "quiz_question_not_found",
    )

    completed = user_client.post(
        _submit_path(q_main["id"], att1_id),
        json={
            "answers": [
                {"question_id": q1_id, "selected_answer": 0},
                {"question_id": q2_id, "selected_answer": 1},
            ]
        },
        headers=csrf_headers(user_client),
    )
    assert completed.status_code == HTTPStatus.OK

    _assert_error(
        user_client.put(
            _answer_path(q_main["id"], att1_id, q1_id),
            json={"selected_answer": 1},
            headers=csrf_headers(user_client),
        ),
        HTTPStatus.CONFLICT,
        "quiz_attempt_already_completed",
    )
    _assert_error(
        user_client.post(_submit_path(q_main["id"], att1_id), headers=csrf_headers(user_client)),
        HTTPStatus.CONFLICT,
        "quiz_attempt_already_completed",
    )


def test_delete_quiz_cascades_questions_attempts_and_answers(
    user_client: TestClient, db_session: Session
) -> None:
    ws_id = _create_workspace(user_client, "Delete Cascade")
    doc = _add_document(db_session, ws_id, title="Cascade Notes")
    _add_chunks(db_session, doc, ("Cascading delete check.", "Cascade"))
    quiz = _create_quiz(user_client, ws_id, question_count=1)
    quiz_id = quiz["id"]
    attempt = user_client.post(_attempts_path(quiz_id), headers=csrf_headers(user_client)).json()
    user_client.put(
        _answer_path(quiz_id, attempt["id"], quiz["questions"][0]["id"]),
        json={"selected_answer": 0},
        headers=csrf_headers(user_client),
    )

    del_res = user_client.delete(_quiz_path(quiz_id), headers=csrf_headers(user_client))
    assert del_res.status_code == HTTPStatus.NO_CONTENT
    _assert_error(
        user_client.get(_quiz_path(quiz_id)),
        HTTPStatus.NOT_FOUND,
        "quiz_not_found",
    )
    assert (
        db_session.execute(
            select(func.count()).select_from(QuizQuestion).where(QuizQuestion.quiz_id == quiz_id)
        ).scalar_one()
        == 0
    )
    assert (
        db_session.execute(
            select(func.count()).select_from(QuizAttempt).where(QuizAttempt.quiz_id == quiz_id)
        ).scalar_one()
        == 0
    )
    assert (
        db_session.execute(
            select(func.count()).select_from(QuizAnswer).where(QuizAnswer.quiz_id == quiz_id)
        ).scalar_one()
        == 0
    )


def test_start_attempt_enforces_max_attempts_per_quiz(
    user_client: TestClient, db_session: Session
) -> None:
    ws_id = _create_workspace(user_client)
    doc = _add_document(db_session, ws_id, title="Limits")
    _add_chunks(db_session, doc, ("Attempt limit check.", "Limits"))
    quiz = _create_quiz(user_client, ws_id, question_count=1)
    quiz_id = uuid.UUID(quiz["id"])
    owner_id = db_session.execute(select(Quiz.user_id).where(Quiz.id == quiz_id)).scalar_one()
    db_session.add_all(
        [
            QuizAttempt(
                quiz_id=quiz_id,
                user_id=owner_id,
                status="in_progress",
                total_questions=1,
                answered_count=0,
                started_at=_NOW + timedelta(seconds=i),
                updated_at=_NOW + timedelta(seconds=i),
                created_at=_NOW + timedelta(seconds=i),
            )
            for i in range(MAX_ATTEMPTS_PER_QUIZ)
        ]
    )
    db_session.commit()

    response = user_client.post(_attempts_path(str(quiz_id)), headers=csrf_headers(user_client))
    _assert_error(response, HTTPStatus.CONFLICT, "quiz_attempt_limit_reached")
