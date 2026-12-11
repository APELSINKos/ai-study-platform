import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type QueryClient,
} from "@tanstack/react-query";

import { ApiError } from "@/lib/api/errors";
import type {
  QuizAttemptDetailOut,
  QuizAttemptPage,
  QuizAttemptSubmitRequest,
  QuizAttemptSummaryOut,
  QuizDetailOut,
  QuizPage,
  QuizSummaryOut,
} from "@/lib/api/types";
import { QUIZ_ATTEMPT_LIST_PAGE_SIZE, QUIZ_LIST_PAGE_SIZE, queryKeys } from "@/lib/query-keys";

import {
  createQuiz,
  deleteQuiz,
  fetchQuiz,
  fetchQuizAttempt,
  fetchQuizAttemptPage,
  fetchQuizPage,
  saveQuizAnswer,
  startQuizAttempt,
  submitQuizAttempt,
} from "./api";
import { QUIZ_NOT_FOUND_CODE } from "./error-message";

const FIRST_PAGE = 1;
const MAX_RECENT_ATTEMPTS = 10;

type QuizPages = InfiniteData<QuizPage, number>;
type QuizAttemptPages = InfiniteData<QuizAttemptPage, number>;

function nextPageAfter<T extends { page: number; page_size: number; total: number }>(
  lastPage: T,
): number | undefined {
  return lastPage.page * lastPage.page_size < lastPage.total ? lastPage.page + 1 : undefined;
}

/**
 * Flattens loaded quiz pages into one list. Offset pagination over quizzes ordered by `updated_at`
 * can deliver the same quiz on two consecutive pages if an attempt updates it mid-scroll; the
 * first occurrence stays.
 */
export function uniqueQuizzes(data: QuizPages): QuizSummaryOut[] {
  const seen = new Set<string>();
  return data.pages
    .flatMap((page) => page.items)
    .filter((quiz) => {
      if (seen.has(quiz.id)) {
        return false;
      }
      seen.add(quiz.id);
      return true;
    });
}

/** Flattens loaded attempt pages into one list, deduplicating by attempt id. */
export function uniqueAttempts(data: QuizAttemptPages): QuizAttemptSummaryOut[] {
  const seen = new Set<string>();
  return data.pages
    .flatMap((page) => page.items)
    .filter((attempt) => {
      if (seen.has(attempt.id)) {
        return false;
      }
      seen.add(attempt.id);
      return true;
    });
}

interface QuizQueryOptions {
  enabled?: boolean;
}

/** The user's quizzes (all workspaces or one workspace), loaded a page at a time. */
export function useQuizList(workspaceId: string | null, { enabled = true }: QuizQueryOptions = {}) {
  const normalizedWorkspaceId = workspaceId?.toLowerCase() ?? null;
  return useInfiniteQuery({
    queryKey: queryKeys.quizList(normalizedWorkspaceId),
    queryFn: ({ pageParam, signal }) =>
      fetchQuizPage(normalizedWorkspaceId, pageParam, QUIZ_LIST_PAGE_SIZE, signal),
    initialPageParam: FIRST_PAGE,
    getNextPageParam: nextPageAfter,
    select: uniqueQuizzes,
    enabled,
  });
}

/** One quiz with its questions, active attempt, and recent attempts. */
export function useQuiz(id: string, { enabled = true }: QuizQueryOptions = {}) {
  const normalizedId = id.toLowerCase();
  return useQuery({
    queryKey: queryKeys.quiz(normalizedId),
    queryFn: ({ signal }) => fetchQuiz(normalizedId, signal),
    enabled,
  });
}

/** One attempt detail for a quiz. */
export function useQuizAttempt(
  quizId: string,
  attemptId: string,
  { enabled = true }: QuizQueryOptions = {},
) {
  const normalizedQuizId = quizId.toLowerCase();
  const normalizedAttemptId = attemptId.toLowerCase();
  return useQuery({
    queryKey: queryKeys.quizAttempt(normalizedQuizId, normalizedAttemptId),
    queryFn: ({ signal }) => fetchQuizAttempt(normalizedQuizId, normalizedAttemptId, signal),
    enabled,
  });
}

/** Paginated attempt history for one quiz, newest started first. */
export function useQuizAttempts(quizId: string, { enabled = true }: QuizQueryOptions = {}) {
  const normalizedQuizId = quizId.toLowerCase();
  return useInfiniteQuery({
    queryKey: queryKeys.quizAttempts(normalizedQuizId),
    queryFn: ({ pageParam, signal }) =>
      fetchQuizAttemptPage(normalizedQuizId, pageParam, QUIZ_ATTEMPT_LIST_PAGE_SIZE, signal),
    initialPageParam: FIRST_PAGE,
    getNextPageParam: nextPageAfter,
    select: uniqueAttempts,
    enabled,
  });
}

function toAttemptSummary(attempt: QuizAttemptDetailOut): QuizAttemptSummaryOut {
  return {
    id: attempt.id,
    quiz_id: attempt.quiz_id,
    status: attempt.status,
    total_questions: attempt.total_questions,
    answered_count: attempt.answered_count,
    correct_count: attempt.correct_count,
    score_percent: attempt.score_percent,
    started_at: attempt.started_at,
    completed_at: attempt.completed_at,
  };
}

function removeCachedQuizFromLists(queryClient: QueryClient, quizId: string): void {
  for (const query of queryClient.getQueryCache().findAll({ queryKey: queryKeys.quizLists })) {
    queryClient.setQueryData<QuizPages>(query.queryKey, (data) => {
      if (data === undefined) {
        return undefined;
      }
      const exists = data.pages.some((page) => page.items.some((item) => item.id === quizId));
      if (!exists) {
        return data;
      }
      return {
        ...data,
        pages: data.pages.map((page) => ({
          ...page,
          items: page.items.filter((item) => item.id !== quizId),
          total: Math.max(0, page.total - 1),
        })),
      };
    });
  }
}

export function useCreateQuiz() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: createQuiz,
    onSuccess: (created) => {
      queryClient.setQueryData<QuizDetailOut>(queryKeys.quiz(created.id), created);
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizLists });
    },
  });
}

export function useDeleteQuiz(id: string) {
  const queryClient = useQueryClient();
  const normalizedId = id.toLowerCase();
  return useMutation({
    mutationFn: async () => {
      try {
        await deleteQuiz(normalizedId);
      } catch (error) {
        // Already deleted elsewhere: what the user asked for is done.
        if (!(error instanceof ApiError && error.code === QUIZ_NOT_FOUND_CODE)) {
          throw error;
        }
      }
    },
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: queryKeys.quiz(normalizedId) });
      removeCachedQuizFromLists(queryClient, normalizedId);
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizLists });
    },
  });
}

export function useStartQuizAttempt(quizId: string) {
  const queryClient = useQueryClient();
  const normalizedId = quizId.toLowerCase();
  return useMutation({
    retry: false,
    mutationFn: () => startQuizAttempt(normalizedId),
    onSuccess: (created) => {
      const summary = toAttemptSummary(created);
      queryClient.setQueryData<QuizAttemptDetailOut>(
        queryKeys.quizAttempt(normalizedId, created.id),
        created,
      );
      queryClient.setQueryData<QuizDetailOut>(queryKeys.quiz(normalizedId), (current) => {
        if (current === undefined) {
          return undefined;
        }
        const recent = [
          summary,
          ...current.recent_attempts.filter((item) => item.id !== summary.id),
        ].slice(0, MAX_RECENT_ATTEMPTS);
        return {
          ...current,
          attempt_count: current.attempt_count + 1,
          latest_attempt: summary,
          active_attempt: created,
          recent_attempts: recent,
        };
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizAttempts(normalizedId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizLists });
    },
  });
}

export interface SaveAnswerVariables {
  attemptId: string;
  questionId: string;
  selectedAnswer: number;
}

export function useSaveQuizAnswer(quizId: string) {
  const queryClient = useQueryClient();
  const normalizedId = quizId.toLowerCase();
  return useMutation({
    retry: false,
    mutationFn: ({ attemptId, questionId, selectedAnswer }: SaveAnswerVariables) =>
      saveQuizAnswer(normalizedId, attemptId.toLowerCase(), questionId.toLowerCase(), {
        selected_answer: selectedAnswer,
      }),
    onSuccess: (progress) => {
      const attemptId = progress.attempt_id.toLowerCase();
      const applyProgress = (attempt: QuizAttemptDetailOut): QuizAttemptDetailOut => {
        const nextAnswer = {
          question_id: progress.question_id,
          selected_answer: progress.selected_answer,
          answered_at: progress.answered_at,
          is_correct: null,
          correct_answer: null,
          explanation: null,
        };
        const exists = attempt.answers.some((item) => item.question_id === progress.question_id);
        return {
          ...attempt,
          answered_count: progress.answered_count,
          answers: exists
            ? attempt.answers.map((item) =>
                item.question_id === progress.question_id ? nextAnswer : item,
              )
            : [...attempt.answers, nextAnswer],
        };
      };

      queryClient.setQueryData<QuizAttemptDetailOut>(
        queryKeys.quizAttempt(normalizedId, attemptId),
        (current) => (current === undefined ? undefined : applyProgress(current)),
      );
      queryClient.setQueryData<QuizDetailOut>(queryKeys.quiz(normalizedId), (current) => {
        if (current === undefined || current.active_attempt?.id.toLowerCase() !== attemptId) {
          return current;
        }
        const updatedActive = applyProgress(current.active_attempt);
        const updatedSummary = toAttemptSummary(updatedActive);
        return {
          ...current,
          active_attempt: updatedActive,
          latest_attempt:
            current.latest_attempt?.id.toLowerCase() === attemptId
              ? updatedSummary
              : current.latest_attempt,
          recent_attempts: current.recent_attempts.map((item) =>
            item.id.toLowerCase() === attemptId ? updatedSummary : item,
          ),
        };
      });
    },
  });
}

export interface SubmitAttemptVariables {
  attemptId: string;
  payload?: QuizAttemptSubmitRequest;
}

export function useSubmitQuizAttempt(quizId: string) {
  const queryClient = useQueryClient();
  const normalizedId = quizId.toLowerCase();
  return useMutation({
    retry: false,
    mutationFn: ({ attemptId, payload }: SubmitAttemptVariables) =>
      submitQuizAttempt(normalizedId, attemptId.toLowerCase(), payload),
    onSuccess: async (completed) => {
      const attemptId = completed.id.toLowerCase();
      await queryClient.cancelQueries({ queryKey: queryKeys.quiz(normalizedId) });
      queryClient.setQueryData<QuizAttemptDetailOut>(
        queryKeys.quizAttempt(normalizedId, attemptId),
        completed,
      );
      const summary = toAttemptSummary(completed);
      queryClient.setQueryData<QuizDetailOut>(queryKeys.quiz(normalizedId), (current) => {
        if (current === undefined) {
          return undefined;
        }
        const recent = [
          summary,
          ...current.recent_attempts.filter((item) => item.id.toLowerCase() !== attemptId),
        ].slice(0, MAX_RECENT_ATTEMPTS);
        return {
          ...current,
          active_attempt:
            current.active_attempt?.id.toLowerCase() === attemptId ? null : current.active_attempt,
          latest_attempt: summary,
          recent_attempts: recent,
        };
      });
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizAttempts(normalizedId) });
      void queryClient.invalidateQueries({ queryKey: queryKeys.quizLists });
    },
  });
}
