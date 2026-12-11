import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, type InfiniteData } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { QuizAttemptPage, QuizDetailOut, QuizPage } from "@/lib/api/types";
import { queryKeys } from "@/lib/query-keys";

import {
  uniqueAttempts,
  uniqueQuizzes,
  useDeleteQuiz,
  useSaveQuizAnswer,
  useStartQuizAttempt,
  useSubmitQuizAttempt,
} from "./hooks";
import {
  questionId,
  quizAttemptDetailFixture,
  quizAttemptPageFixture,
  quizAttemptSummaryFixture,
  quizDetailFixture,
  quizPageFixture,
  quizSummaryFixture,
} from "./test-fixtures";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));

const apiFetchMock = vi.mocked(apiFetch);

function renderWithClient<T>(hook: () => T) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  }
  return { ...renderHook(hook, { wrapper: Wrapper }), queryClient };
}

describe("quizzes hooks", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("deduplicates overlapping pages in uniqueQuizzes and uniqueAttempts", () => {
    const q1 = quizSummaryFixture(1);
    const q2 = quizSummaryFixture(2);
    const q3 = quizSummaryFixture(3);
    const quizData: InfiniteData<QuizPage, number> = {
      pages: [
        quizPageFixture([q1, q2], { page: 1, pageSize: 2, total: 3 }),
        quizPageFixture([q2, q3], { page: 2, pageSize: 2, total: 3 }),
      ],
      pageParams: [1, 2],
    };
    expect(uniqueQuizzes(quizData).map((q) => q.id)).toEqual([q1.id, q2.id, q3.id]);

    const a1 = quizAttemptSummaryFixture(1);
    const a2 = quizAttemptSummaryFixture(2);
    const a3 = quizAttemptSummaryFixture(3);
    const attemptData: InfiniteData<QuizAttemptPage, number> = {
      pages: [
        quizAttemptPageFixture([a1, a2], { page: 1, pageSize: 2, total: 3 }),
        quizAttemptPageFixture([a2, a3], { page: 2, pageSize: 2, total: 3 }),
      ],
      pageParams: [1, 2],
    };
    expect(uniqueAttempts(attemptData).map((a) => a.id)).toEqual([a1.id, a2.id, a3.id]);
  });

  it("treats 404 quiz_not_found on delete as already deleted and cleans cache", async () => {
    const quiz = quizDetailFixture(1);
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "quiz_not_found", message: "Gone" }),
    );
    const { result, queryClient } = renderWithClient(() => useDeleteQuiz(quiz.id));
    queryClient.setQueryData(queryKeys.quiz(quiz.id), quiz);
    queryClient.setQueryData(queryKeys.quizList(null), {
      pages: [quizPageFixture([quiz])],
      pageParams: [1],
    });

    await act(async () => {
      await result.current.mutateAsync();
    });

    expect(queryClient.getQueryData(queryKeys.quiz(quiz.id))).toBeUndefined();
    const list = queryClient.getQueryData<InfiniteData<QuizPage, number>>(queryKeys.quizList(null));
    expect(list?.pages[0]?.items).toEqual([]);
    expect(list?.pages[0]?.total).toBe(0);
  });

  it("updates active_attempt, saves answer progress, and transitions to completed on submit", async () => {
    const quiz = quizDetailFixture(1);
    const started = quizAttemptDetailFixture(1, {
      quiz_id: quiz.id,
      status: "in_progress",
      answered_count: 0,
      answers: [],
      topic_breakdown: [],
    });
    const completed = quizAttemptDetailFixture(1, {
      quiz_id: quiz.id,
      status: "completed",
      answered_count: 2,
      correct_count: 1,
      score_percent: 50,
    });

    apiFetchMock.mockImplementation(async (path, init) => {
      if (path === `/quizzes/${quiz.id}/attempts` && init?.method === "POST") {
        return started;
      }
      if (
        path === `/quizzes/${quiz.id}/attempts/${started.id}/answers/${questionId(1)}` &&
        init?.method === "PUT"
      ) {
        return {
          attempt_id: started.id,
          question_id: questionId(1),
          selected_answer: 1,
          answered_count: 1,
          total_questions: 2,
          answered_at: "2026-12-10T10:01:00Z",
        };
      }
      if (path === `/quizzes/${quiz.id}/attempts/${started.id}/submit` && init?.method === "POST") {
        return completed;
      }
      throw new Error(`Unexpected path: ${path}`);
    });

    const { result, queryClient } = renderWithClient(() => ({
      start: useStartQuizAttempt(quiz.id),
      save: useSaveQuizAnswer(quiz.id),
      submit: useSubmitQuizAttempt(quiz.id),
    }));
    queryClient.setQueryData(queryKeys.quiz(quiz.id), quiz);

    await act(async () => {
      await result.current.start.mutateAsync();
    });
    expect(
      queryClient.getQueryData<QuizDetailOut>(queryKeys.quiz(quiz.id))?.active_attempt?.id,
    ).toBe(started.id);

    await act(async () => {
      await result.current.save.mutateAsync({
        attemptId: started.id,
        questionId: questionId(1),
        selectedAnswer: 1,
      });
    });
    await waitFor(() =>
      expect(
        queryClient.getQueryData<QuizDetailOut>(queryKeys.quiz(quiz.id))?.active_attempt
          ?.answered_count,
      ).toBe(1),
    );

    await act(async () => {
      await result.current.submit.mutateAsync({ attemptId: started.id });
    });

    const afterSubmit = queryClient.getQueryData<QuizDetailOut>(queryKeys.quiz(quiz.id));
    expect(afterSubmit?.active_attempt).toBeNull();
    expect(afterSubmit?.latest_attempt?.status).toBe("completed");
    expect(afterSubmit?.latest_attempt?.score_percent).toBe(50);
  });

  it("keeps a newer active_attempt when submitting an older attempt completes", async () => {
    const newerActive = quizAttemptDetailFixture(2, {
      quiz_id: quizDetailFixture(1).id,
      status: "in_progress",
      answered_count: 0,
      answers: [],
      topic_breakdown: [],
    });
    const olderCompleted = quizAttemptDetailFixture(1, {
      quiz_id: quizDetailFixture(1).id,
      status: "completed",
      answered_count: 2,
      correct_count: 2,
      score_percent: 100,
    });
    const quiz = quizDetailFixture(1, { active_attempt: newerActive });

    apiFetchMock.mockResolvedValue(olderCompleted);
    const { result, queryClient } = renderWithClient(() => useSubmitQuizAttempt(quiz.id));
    queryClient.setQueryData(queryKeys.quiz(quiz.id), quiz);

    await act(async () => {
      await result.current.mutateAsync({ attemptId: olderCompleted.id });
    });

    const updated = queryClient.getQueryData<QuizDetailOut>(queryKeys.quiz(quiz.id));
    expect(updated?.active_attempt?.id).toBe(newerActive.id);
    expect(updated?.latest_attempt?.id).toBe(olderCompleted.id);
  });
});
