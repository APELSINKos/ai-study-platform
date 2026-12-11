import { apiFetch } from "@/lib/api/client";
import type {
  QuizAnswerProgressOut,
  QuizAnswerPutRequest,
  QuizAttemptDetailOut,
  QuizAttemptPage,
  QuizAttemptSubmitRequest,
  QuizCreateRequest,
  QuizDetailOut,
  QuizPage,
} from "@/lib/api/types";

/** Encodes an id that may come from the address bar so it stays one path segment. */
function quizPath(id: string): string {
  return `/quizzes/${encodeURIComponent(id)}`;
}

function attemptPath(quizId: string, attemptId: string): string {
  return `${quizPath(quizId)}/attempts/${encodeURIComponent(attemptId)}`;
}

/** One page of the signed-in user's quizzes, most recently updated first. */
export function fetchQuizPage(
  workspaceId: string | null,
  page: number,
  pageSize: number,
  signal?: AbortSignal,
): Promise<QuizPage> {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (workspaceId !== null) {
    query.set("workspace_id", workspaceId);
  }
  return apiFetch<QuizPage>(`/quizzes?${query.toString()}`, { signal });
}

/** Quiz details including questions (without answers/explanations), active attempt, and recent attempts. */
export function fetchQuiz(id: string, signal?: AbortSignal): Promise<QuizDetailOut> {
  return apiFetch<QuizDetailOut>(quizPath(id), { signal });
}

/** Generates a new multiple-choice quiz from workspace materials. */
export function createQuiz(payload: QuizCreateRequest): Promise<QuizDetailOut> {
  return apiFetch<QuizDetailOut>("/quizzes", { method: "POST", json: payload });
}

/** Deletes a quiz and all of its questions, attempts, and answers. */
export function deleteQuiz(id: string): Promise<void> {
  return apiFetch<void>(quizPath(id), { method: "DELETE" });
}

/** Starts a new `in_progress` attempt on a quiz. */
export function startQuizAttempt(quizId: string): Promise<QuizAttemptDetailOut> {
  return apiFetch<QuizAttemptDetailOut>(`${quizPath(quizId)}/attempts`, { method: "POST" });
}

/** One page of a quiz's attempt history, most recently started first. */
export function fetchQuizAttemptPage(
  quizId: string,
  page: number,
  pageSize: number,
  signal?: AbortSignal,
): Promise<QuizAttemptPage> {
  const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  return apiFetch<QuizAttemptPage>(`${quizPath(quizId)}/attempts?${query.toString()}`, {
    signal,
  });
}

/** One attempt detail (reveals correctness & explanations when status is `completed`). */
export function fetchQuizAttempt(
  quizId: string,
  attemptId: string,
  signal?: AbortSignal,
): Promise<QuizAttemptDetailOut> {
  return apiFetch<QuizAttemptDetailOut>(attemptPath(quizId, attemptId), { signal });
}

/** Saves or updates an answer for one question in an `in_progress` attempt. */
export function saveQuizAnswer(
  quizId: string,
  attemptId: string,
  questionId: string,
  payload: QuizAnswerPutRequest,
): Promise<QuizAnswerProgressOut> {
  return apiFetch<QuizAnswerProgressOut>(
    `${attemptPath(quizId, attemptId)}/answers/${encodeURIComponent(questionId)}`,
    { method: "PUT", json: payload },
  );
}

/** Submits and grades an `in_progress` attempt. */
export function submitQuizAttempt(
  quizId: string,
  attemptId: string,
  payload?: QuizAttemptSubmitRequest,
): Promise<QuizAttemptDetailOut> {
  return apiFetch<QuizAttemptDetailOut>(`${attemptPath(quizId, attemptId)}/submit`, {
    method: "POST",
    json: payload ?? {},
  });
}
