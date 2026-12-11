import uuid
from http import HTTPStatus
from typing import Annotated, Final

from fastapi import APIRouter, Body, Query

from app.api.deps import CurrentUser, QuizServiceDep, RedisClient, SettingsDep
from app.api.errors import error_responses
from app.api.pagination import PageParamsDep
from app.core.rate_limit import RateLimit, enforce_rate_limit, rate_limit_key
from app.models.quiz_attempt import MAX_SCORE_PERCENT, QuizAttempt
from app.models.quiz_question import QuizQuestion
from app.repositories.quizzes import QuizSummary
from app.schemas.quizzes import (
    QuizAnswerOut,
    QuizAnswerProgressOut,
    QuizAnswerPutRequest,
    QuizAttemptDetailOut,
    QuizAttemptPage,
    QuizAttemptSubmitRequest,
    QuizAttemptSummaryOut,
    QuizCreateRequest,
    QuizDetailOut,
    QuizPage,
    QuizQuestionOut,
    QuizSummaryOut,
    TopicBreakdownItem,
)
from app.services.quizzes import QuizAttemptData, QuizDetailData

_HOUR_SECONDS: Final = 3600
_QUIZ_GENERATE_RATE_LIMIT_SCOPE: Final = "quizzes_generate_user"

router = APIRouter(prefix="/quizzes", tags=["quizzes"])


def _attempt_summary_out(attempt: QuizAttempt) -> QuizAttemptSummaryOut:
    return QuizAttemptSummaryOut(
        id=attempt.id,
        quiz_id=attempt.quiz_id,
        status=attempt.status,
        total_questions=attempt.total_questions,
        answered_count=attempt.answered_count,
        correct_count=attempt.correct_count,
        score_percent=attempt.score_percent,
        started_at=attempt.started_at,
        completed_at=attempt.completed_at,
    )


def _quiz_summary_out(summary: QuizSummary) -> QuizSummaryOut:
    quiz = summary.quiz
    return QuizSummaryOut(
        id=quiz.id,
        workspace_id=quiz.workspace_id,
        workspace_name=summary.workspace_name,
        title=quiz.title,
        topic=quiz.topic,
        difficulty=quiz.difficulty,
        question_count=quiz.question_count,
        document_ids=list(quiz.document_ids) if quiz.document_ids is not None else None,
        model=quiz.model,
        generation_ms=quiz.generation_ms,
        attempt_count=summary.attempt_count,
        latest_attempt=(
            _attempt_summary_out(summary.latest_attempt)
            if summary.latest_attempt is not None
            else None
        ),
        created_at=quiz.created_at,
        updated_at=quiz.updated_at,
    )


def _question_out(question: QuizQuestion) -> QuizQuestionOut:
    return QuizQuestionOut(
        id=question.id,
        position=question.position,
        question=question.question,
        options=list(question.options),
        topic=question.topic,
        difficulty=question.difficulty,
        source_chunk_id=question.source_chunk_id,
    )


def _attempt_detail_out(data: QuizAttemptData) -> QuizAttemptDetailOut:
    attempt = data.attempt
    completed = attempt.status == "completed"
    questions_by_id = {question.id: question for question in data.questions}
    answers_out: list[QuizAnswerOut] = []
    for answer in data.answers:
        if completed:
            question = questions_by_id.get(answer.question_id)
            answers_out.append(
                QuizAnswerOut(
                    question_id=answer.question_id,
                    selected_answer=answer.selected_answer,
                    answered_at=answer.answered_at,
                    is_correct=answer.is_correct,
                    correct_answer=question.correct_answer if question is not None else None,
                    explanation=question.explanation if question is not None else None,
                )
            )
        else:
            answers_out.append(
                QuizAnswerOut(
                    question_id=answer.question_id,
                    selected_answer=answer.selected_answer,
                    answered_at=answer.answered_at,
                    is_correct=None,
                    correct_answer=None,
                    explanation=None,
                )
            )

    topic_breakdown: list[TopicBreakdownItem] = []
    if completed:
        answers_by_question = {answer.question_id: answer for answer in data.answers}
        counts: dict[str, list[int]] = {}
        for question in data.questions:
            bucket = counts.setdefault(question.topic, [0, 0])
            bucket[0] += 1
            ans = answers_by_question.get(question.id)
            if ans is not None and ans.is_correct:
                bucket[1] += 1
        topic_breakdown = [
            TopicBreakdownItem(
                topic=topic_name,
                total=total,
                correct=correct,
                accuracy_percent=round(correct * MAX_SCORE_PERCENT / total),
            )
            for topic_name, (total, correct) in counts.items()
        ]

    return QuizAttemptDetailOut(
        id=attempt.id,
        quiz_id=attempt.quiz_id,
        status=attempt.status,
        total_questions=attempt.total_questions,
        answered_count=attempt.answered_count,
        correct_count=attempt.correct_count if completed else None,
        score_percent=attempt.score_percent if completed else None,
        started_at=attempt.started_at,
        completed_at=attempt.completed_at if completed else None,
        answers=answers_out,
        topic_breakdown=topic_breakdown,
    )


def _quiz_detail_out(data: QuizDetailData) -> QuizDetailOut:
    base = _quiz_summary_out(data.summary)
    return QuizDetailOut(
        **base.model_dump(),
        questions=[_question_out(question) for question in data.questions],
        active_attempt=(
            _attempt_detail_out(data.active_attempt) if data.active_attempt is not None else None
        ),
        recent_attempts=[_attempt_summary_out(attempt) for attempt in data.recent_attempts],
    )


@router.post(
    "",
    status_code=HTTPStatus.CREATED,
    summary="Generate a multiple-choice quiz from workspace materials",
    responses=error_responses(
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
        HTTPStatus.TOO_MANY_REQUESTS,
        HTTPStatus.SERVICE_UNAVAILABLE,
    ),
)
def generate_quiz(
    payload: QuizCreateRequest,
    current_user: CurrentUser,
    service: QuizServiceDep,
    settings: SettingsDep,
    redis: RedisClient,
) -> QuizDetailOut:
    """Rate-limited per signed-in user before generation. Questions omit answers and
    explanations until an attempt is completed."""
    rule = RateLimit(_QUIZ_GENERATE_RATE_LIMIT_SCOPE, settings.quizzes_per_hour, _HOUR_SECONDS)
    enforce_rate_limit(redis, rule, rate_limit_key(str(current_user.id)))
    return _quiz_detail_out(service.generate_quiz(user=current_user, request=payload))


@router.get(
    "",
    summary="List your quizzes, the most recently updated first",
    responses=error_responses(HTTPStatus.UNAUTHORIZED, HTTPStatus.NOT_FOUND),
)
def list_quizzes(
    current_user: CurrentUser,
    service: QuizServiceDep,
    page: PageParamsDep,
    workspace_id: Annotated[
        uuid.UUID | None, Query(description="Only quizzes in this workspace.")
    ] = None,
) -> QuizPage:
    items, total = service.list_quizzes(
        user=current_user,
        workspace_id=workspace_id,
        offset=page.offset,
        limit=page.limit,
    )
    return QuizPage(
        items=[_quiz_summary_out(item) for item in items],
        total=total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{quiz_id}",
    summary="Get quiz details, questions, active attempt and recent attempts",
    responses=error_responses(HTTPStatus.UNAUTHORIZED, HTTPStatus.NOT_FOUND),
)
def get_quiz(
    quiz_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
) -> QuizDetailOut:
    return _quiz_detail_out(service.get_quiz(user=current_user, quiz_id=quiz_id))


@router.delete(
    "/{quiz_id}",
    status_code=HTTPStatus.NO_CONTENT,
    summary="Delete a quiz and all of its questions, attempts and answers",
    responses=error_responses(HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND),
)
def delete_quiz(
    quiz_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
) -> None:
    service.delete_quiz(user=current_user, quiz_id=quiz_id)


@router.post(
    "/{quiz_id}/attempts",
    status_code=HTTPStatus.CREATED,
    summary="Start a new in-progress attempt on a quiz",
    responses=error_responses(
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
    ),
)
def start_attempt(
    quiz_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
) -> QuizAttemptDetailOut:
    return _attempt_detail_out(service.start_attempt(user=current_user, quiz_id=quiz_id))


@router.get(
    "/{quiz_id}/attempts",
    summary="List attempts for a quiz, the most recently started first",
    responses=error_responses(HTTPStatus.UNAUTHORIZED, HTTPStatus.NOT_FOUND),
)
def list_attempts(
    quiz_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
    page: PageParamsDep,
) -> QuizAttemptPage:
    items, total = service.list_attempts(
        user=current_user,
        quiz_id=quiz_id,
        offset=page.offset,
        limit=page.limit,
    )
    return QuizAttemptPage(
        items=[_attempt_summary_out(item) for item in items],
        total=total,
        page=page.page,
        page_size=page.page_size,
    )


@router.get(
    "/{quiz_id}/attempts/{attempt_id}",
    summary="Get one quiz attempt; answers and explanations are revealed only after completion",
    responses=error_responses(HTTPStatus.UNAUTHORIZED, HTTPStatus.NOT_FOUND),
)
def get_attempt(
    quiz_id: uuid.UUID,
    attempt_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
) -> QuizAttemptDetailOut:
    return _attempt_detail_out(
        service.get_attempt(user=current_user, quiz_id=quiz_id, attempt_id=attempt_id)
    )


@router.put(
    "/{quiz_id}/attempts/{attempt_id}/answers/{question_id}",
    summary="Save or update the selected answer for one question in an in-progress attempt",
    responses=error_responses(
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
    ),
)
def put_answer(  # noqa: PLR0913, PLR0917 -- FastAPI path and dependency parameters
    quiz_id: uuid.UUID,
    attempt_id: uuid.UUID,
    question_id: uuid.UUID,
    payload: QuizAnswerPutRequest,
    current_user: CurrentUser,
    service: QuizServiceDep,
) -> QuizAnswerProgressOut:
    progress = service.put_answer(
        user=current_user,
        quiz_id=quiz_id,
        attempt_id=attempt_id,
        question_id=question_id,
        selected_answer=payload.selected_answer,
    )
    return QuizAnswerProgressOut(
        attempt_id=progress.attempt_id,
        question_id=progress.question_id,
        selected_answer=progress.selected_answer,
        answered_count=progress.answered_count,
        total_questions=progress.total_questions,
        answered_at=progress.answered_at,
    )


@router.post(
    "/{quiz_id}/attempts/{attempt_id}/submit",
    summary="Submit and grade an in-progress quiz attempt",
    responses=error_responses(
        HTTPStatus.UNAUTHORIZED,
        HTTPStatus.FORBIDDEN,
        HTTPStatus.NOT_FOUND,
        HTTPStatus.CONFLICT,
    ),
)
def submit_attempt(
    quiz_id: uuid.UUID,
    attempt_id: uuid.UUID,
    current_user: CurrentUser,
    service: QuizServiceDep,
    payload: Annotated[QuizAttemptSubmitRequest | None, Body()] = None,
) -> QuizAttemptDetailOut:
    return _attempt_detail_out(
        service.submit_attempt(
            user=current_user,
            quiz_id=quiz_id,
            attempt_id=attempt_id,
            answers=payload.answers if payload is not None else None,
        )
    )
