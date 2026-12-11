import type { useTranslations } from "next-intl";

import { DOCUMENT_NOT_FOUND_CODE, waitOf } from "@/features/documents/error-message";
import { WORKSPACE_NOT_FOUND_CODE } from "@/features/workspaces/error-message";
import { ApiError, NETWORK_ERROR_CODE } from "@/lib/api/errors";

type QuizErrorsTranslator = ReturnType<typeof useTranslations<"Quizzes.errors">>;

/** Error code for a quiz that does not exist or belongs to someone else. */
export const QUIZ_NOT_FOUND_CODE = "quiz_not_found";
/** Error code for an attempt that does not exist or belongs to someone else. */
export const QUIZ_ATTEMPT_NOT_FOUND_CODE = "quiz_attempt_not_found";
/** Error code when a quiz already has the maximum number of attempts. */
export const QUIZ_ATTEMPT_LIMIT_REACHED_CODE = "quiz_attempt_limit_reached";
/** Error code when submitting an attempt with unanswered questions. */
export const QUIZ_ATTEMPT_INCOMPLETE_CODE = "quiz_attempt_incomplete";
/** Error code when mutating an attempt that is already completed. */
export const QUIZ_ATTEMPT_ALREADY_COMPLETED_CODE = "quiz_attempt_already_completed";

/** What the user was doing; it words the message when the failure has no wording of its own. */
export type QuizAction =
  | "loadQuizzes"
  | "loadMoreQuizzes"
  | "createQuiz"
  | "openQuiz"
  | "deleteQuiz"
  | "startAttempt"
  | "loadAttempt"
  | "loadAttempts"
  | "loadMoreAttempts"
  | "saveAnswer"
  | "submitAttempt";

const FAILED_ACTION_KEYS = {
  loadQuizzes: "loadQuizzesFailed",
  loadMoreQuizzes: "loadMoreQuizzesFailed",
  createQuiz: "createFailed",
  openQuiz: "openFailed",
  deleteQuiz: "deleteFailed",
  startAttempt: "startAttemptFailed",
  loadAttempt: "loadAttemptFailed",
  loadAttempts: "loadAttemptsFailed",
  loadMoreAttempts: "loadMoreAttemptsFailed",
  saveAnswer: "saveAnswerFailed",
  submitAttempt: "submitAttemptFailed",
} as const satisfies Record<QuizAction, string>;

function rateLimitedMessage(t: QuizErrorsTranslator, retryAfterSeconds: number | null): string {
  const wait = waitOf(retryAfterSeconds);
  if (wait === null) {
    return t("rateLimitedGeneric");
  }
  return "minutes" in wait ? t("rateLimitedMinutes", wait) : t("rateLimited", wait);
}

function unavailableMessage(t: QuizErrorsTranslator, retryAfterSeconds: number | null): string {
  const wait = waitOf(retryAfterSeconds);
  if (wait === null) {
    return t("unavailableGeneric");
  }
  return "minutes" in wait ? t("unavailableMinutes", wait) : t("unavailable", wait);
}

/** A translated sentence for a failed quiz request; the backend's English never shows. */
export function quizErrorMessage(
  error: unknown,
  action: QuizAction,
  t: QuizErrorsTranslator,
): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case NETWORK_ERROR_CODE:
        return t("networkError");
      case "csrf_failed":
        return t("csrfFailed");
      case "not_authenticated":
      case "token_expired":
      case "invalid_token":
        return t("sessionExpired");
      case WORKSPACE_NOT_FOUND_CODE:
        return t("workspaceNotFound");
      case DOCUMENT_NOT_FOUND_CODE:
        return t("documentNotFound");
      case QUIZ_NOT_FOUND_CODE:
        return t("quizNotFound");
      case "quiz_question_not_found":
        return t("quizQuestionNotFound");
      case QUIZ_ATTEMPT_NOT_FOUND_CODE:
        return t("quizAttemptNotFound");
      case "quiz_no_ready_documents":
        return t("noReadyDocuments");
      case "quiz_no_matching_passages":
        return t("noMatchingPassages");
      case QUIZ_ATTEMPT_ALREADY_COMPLETED_CODE:
        return t("attemptAlreadyCompleted");
      case QUIZ_ATTEMPT_INCOMPLETE_CODE:
        return t("attemptIncomplete");
      case QUIZ_ATTEMPT_LIMIT_REACHED_CODE:
        return t("attemptLimitReached");
      case "validation_error":
        return t("validationError");
      case "rate_limited":
        return rateLimitedMessage(t, error.retryAfterSeconds);
      case "quiz_unavailable":
        return unavailableMessage(t, error.retryAfterSeconds);
      case "quiz_quota_exceeded":
        return t("quotaExceeded");
      case "quiz_invalid_output":
        return t("invalidOutput");
    }
  }
  return t(FAILED_ACTION_KEYS[action]);
}
