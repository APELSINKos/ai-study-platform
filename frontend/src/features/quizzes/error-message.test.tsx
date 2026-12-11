import { screen } from "@testing-library/react";
import { useTranslations } from "next-intl";
import { describe, expect, it } from "vitest";

import type { Locale } from "@/i18n/config";
import { ApiError, NETWORK_ERROR_CODE } from "@/lib/api/errors";
import { renderWithIntl } from "@/test/render";

import { quizErrorMessage, type QuizAction } from "./error-message";

function ErrorProbe({ error, action }: { error: unknown; action: QuizAction }) {
  const t = useTranslations("Quizzes.errors");
  return <p>{quizErrorMessage(error, action, t)}</p>;
}

function messageFor(error: unknown, action: QuizAction = "createQuiz", locale: Locale = "en") {
  const { unmount } = renderWithIntl(<ErrorProbe error={error} action={action} />, { locale });
  const text = screen.getByRole("paragraph").textContent ?? "";
  unmount();
  return text;
}

describe("quizErrorMessage", () => {
  it.each([
    [
      new ApiError({ status: 0, code: NETWORK_ERROR_CODE, message: "raw" }),
      "The API could not be reached. Check your connection and try again.",
    ],
    [
      new ApiError({ status: 403, code: "csrf_failed", message: "raw" }),
      "Your session could not be confirmed. Reload the page and try again.",
    ],
    [
      new ApiError({ status: 401, code: "not_authenticated", message: "raw" }),
      "Your session has ended. Sign in again to continue.",
    ],
    [
      new ApiError({ status: 401, code: "token_expired", message: "raw" }),
      "Your session has ended. Sign in again to continue.",
    ],
    [
      new ApiError({ status: 401, code: "invalid_token", message: "raw" }),
      "Your session has ended. Sign in again to continue.",
    ],
    [
      new ApiError({ status: 404, code: "workspace_not_found", message: "raw" }),
      "This workspace no longer exists.",
    ],
    [
      new ApiError({ status: 404, code: "document_not_found", message: "raw" }),
      "One of the selected documents no longer exists. Refresh the list and try again.",
    ],
    [
      new ApiError({ status: 404, code: "quiz_not_found", message: "raw" }),
      "This quiz no longer exists.",
    ],
    [
      new ApiError({ status: 404, code: "quiz_question_not_found", message: "raw" }),
      "This question could not be found in the quiz.",
    ],
    [
      new ApiError({ status: 404, code: "quiz_attempt_not_found", message: "raw" }),
      "This attempt no longer exists.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_no_ready_documents", message: "raw" }),
      "This workspace has no ready documents to generate a quiz from.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_no_matching_passages", message: "raw" }),
      "No passages matching this topic were found in the selected materials.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_attempt_already_completed", message: "raw" }),
      "This attempt has already been submitted.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_attempt_incomplete", message: "raw" }),
      "Answer all questions before submitting.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_attempt_limit_reached", message: "raw" }),
      "This quiz has reached the maximum number of attempts.",
    ],
    [
      new ApiError({ status: 422, code: "validation_error", message: "raw" }),
      "Check your input and try again.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 1 }),
      "Too many quiz generations. Try again in 1 second.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 25 }),
      "Too many quiz generations. Try again in 25 seconds.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 61 }),
      "Too many quiz generations. Try again in 2 minutes.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw" }),
      "Too many quiz generations. Try again in a moment.",
    ],
    [
      new ApiError({
        status: 503,
        code: "quiz_unavailable",
        message: "raw",
        retryAfterSeconds: 30,
      }),
      "The AI quiz service is temporarily unavailable. Try again in 30 seconds.",
    ],
    [
      new ApiError({
        status: 503,
        code: "quiz_unavailable",
        message: "raw",
        retryAfterSeconds: 120,
      }),
      "The AI quiz service is temporarily unavailable. Try again in 2 minutes.",
    ],
    [
      new ApiError({ status: 503, code: "quiz_unavailable", message: "raw" }),
      "The AI quiz service is temporarily unavailable. Try again later.",
    ],
    [
      new ApiError({ status: 503, code: "quiz_quota_exceeded", message: "raw" }),
      "The AI service has reached its usage limit.",
    ],
    [
      new ApiError({ status: 503, code: "quiz_invalid_output", message: "raw" }),
      "The AI service could not produce a valid quiz. Try again or adjust the topic.",
    ],
  ])("maps API error %j in English without leaking error.message", (error, expected) => {
    expect(messageFor(error)).toBe(expected);
  });

  it.each([
    ["loadQuizzes", "Your quizzes could not be loaded."],
    ["loadMoreQuizzes", "More quizzes could not be loaded."],
    ["createQuiz", "The quiz could not be generated. Try again."],
    ["openQuiz", "This quiz could not be loaded."],
    ["deleteQuiz", "The quiz could not be deleted. Try again."],
    ["startAttempt", "A new attempt could not be started. Try again."],
    ["loadAttempt", "This attempt could not be loaded."],
    ["loadAttempts", "Attempt history could not be loaded."],
    ["loadMoreAttempts", "More attempts could not be loaded."],
    ["saveAnswer", "Your answer could not be saved. Try again."],
    ["submitAttempt", "Your answers could not be submitted. Try again."],
  ] as const)("falls back per action for %s", (action, expected) => {
    const unknown = new ApiError({ status: 500, code: "internal_error", message: "Server boom" });
    expect(messageFor(unknown, action)).toBe(expected);
    expect(messageFor(new Error("boom"), action)).toBe(expected);
  });

  it.each([
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 1 }),
      "Слишком много запросов на создание тестов. Повторите через 1 секунду.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 2 }),
      "Слишком много запросов на создание тестов. Повторите через 2 секунды.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 5 }),
      "Слишком много запросов на создание тестов. Повторите через 5 секунд.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 60 }),
      "Слишком много запросов на создание тестов. Повторите через 1 минуту.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 120 }),
      "Слишком много запросов на создание тестов. Повторите через 2 минуты.",
    ],
    [
      new ApiError({ status: 429, code: "rate_limited", message: "raw", retryAfterSeconds: 300 }),
      "Слишком много запросов на создание тестов. Повторите через 5 минут.",
    ],
    [
      new ApiError({
        status: 503,
        code: "quiz_unavailable",
        message: "raw",
        retryAfterSeconds: 21,
      }),
      "Сервис создания тестов временно недоступен. Повторите через 21 секунду.",
    ],
    [
      new ApiError({ status: 503, code: "quiz_unavailable", message: "raw" }),
      "Сервис создания тестов временно недоступен. Попробуйте позже.",
    ],
    [
      new ApiError({ status: 409, code: "quiz_attempt_limit_reached", message: "raw" }),
      "Для этого теста достигнут предел количества попыток.",
    ],
  ])("formats Russian errors and plurals for %j", (error, expected) => {
    expect(messageFor(error, "createQuiz", "ru")).toBe(expected);
  });
});
