import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Locale } from "@/i18n/config";
import { apiFetch } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { QuizAttemptDetailOut, QuizAttemptSummaryOut, QuizDetailOut } from "@/lib/api/types";
import { renderWithIntl } from "@/test/render";

import { QuizDetailView } from "./quiz-detail-view";
import {
  attemptId,
  quizAnswerFixture,
  quizAttemptDetailFixture,
  quizAttemptPageFixture,
  quizAttemptSummaryFixture,
  quizDetailFixture,
  quizQuestionFixture,
} from "./test-fixtures";
import type { AttemptParam } from "./url-params";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace }) }));

const apiFetchMock = vi.mocked(apiFetch);

const Q1 = quizQuestionFixture(1, {
  question: "What did Ebbinghaus measure?",
  options: ["Reaction time", "Forgetting rate", "Brain volume", "Sleep stages"],
  topic: "Forgetting curve",
  difficulty: "easy",
});
const Q2 = quizQuestionFixture(2, {
  question: "Why does spacing help?",
  options: ["No rest needed", "Slower memory decay", "Shorter notes", "Fewer lectures"],
  topic: "Spacing effect",
  difficulty: "medium",
});

function primaryActions(): string[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-variant="primary"]')).map(
    (element) => element.textContent ?? "",
  );
}

function renderDetail({
  quizId,
  attemptParam = { kind: "none" } as AttemptParam,
  locale = "en" as Locale,
}: {
  quizId: string;
  attemptParam?: AttemptParam;
  locale?: Locale;
}) {
  const rendered = renderWithIntl(<QuizDetailView id={quizId} attemptParam={attemptParam} />, {
    locale,
  });
  return {
    ...rendered,
    navigate: (nextAttemptParam: AttemptParam) =>
      rendered.rerender(<QuizDetailView id={quizId} attemptParam={nextAttemptParam} />),
  };
}

interface MockQuizState {
  quiz?: QuizDetailOut;
  attempts?: QuizAttemptDetailOut[];
  startAttemptError?: ApiError;
  attemptPages?: Record<
    number,
    { items: QuizAttemptSummaryOut[]; total: number; pageSize: number }
  >;
}

function serveQuiz(initial: MockQuizState = {}) {
  const quiz = initial.quiz ?? quizDetailFixture(1, { questions: [Q1, Q2] });
  const attempts = new Map<string, QuizAttemptDetailOut>(
    (initial.attempts ?? []).map((a) => [a.id, { ...a, answers: [...a.answers] }]),
  );
  let nextAttemptNumber = attempts.size + 10;

  function toSummary(a: QuizAttemptDetailOut): QuizAttemptSummaryOut {
    return {
      id: a.id,
      quiz_id: a.quiz_id,
      status: a.status,
      total_questions: a.total_questions,
      answered_count: a.answered_count,
      correct_count: a.correct_count,
      score_percent: a.score_percent,
      started_at: a.started_at,
      completed_at: a.completed_at,
    };
  }

  apiFetchMock.mockImplementation(async (path, init) => {
    if (path === `/quizzes/${quiz.id}` && init?.method === "DELETE") {
      return undefined;
    }
    if (path === `/quizzes/${quiz.id}`) {
      const allAttempts = Array.from(attempts.values());
      const active = allAttempts.find((a) => a.status === "in_progress") ?? null;
      const recent = allAttempts.map(toSummary).reverse();
      return {
        ...quiz,
        attempt_count: allAttempts.length,
        latest_attempt: recent[0] ?? null,
        active_attempt: active,
        recent_attempts: recent,
      };
    }
    if (path === `/quizzes/${quiz.id}/attempts` && init?.method === "POST") {
      if (initial.startAttemptError) {
        throw initial.startAttemptError;
      }
      nextAttemptNumber += 1;
      const created = quizAttemptDetailFixture(nextAttemptNumber, {
        quiz_id: quiz.id,
        status: "in_progress",
        total_questions: quiz.questions.length,
        answered_count: 0,
        answers: [],
        topic_breakdown: [],
      });
      attempts.set(created.id, created);
      return created;
    }
    if (path.startsWith(`/quizzes/${quiz.id}/attempts?`)) {
      const url = new URL(`http://example.org${path}`);
      const page = Number(url.searchParams.get("page") ?? "1");
      if (initial.attemptPages?.[page]) {
        const custom = initial.attemptPages[page];
        return quizAttemptPageFixture(custom.items, {
          page,
          pageSize: custom.pageSize,
          total: custom.total,
        });
      }
      const list = Array.from(attempts.values()).map(toSummary).reverse();
      return quizAttemptPageFixture(list);
    }
    const answerMatch = new RegExp(`^/quizzes/${quiz.id}/attempts/([^/]+)/answers/([^/]+)$`).exec(
      path,
    );
    if (answerMatch && init?.method === "PUT") {
      const aId = decodeURIComponent(answerMatch[1] ?? "");
      const qId = decodeURIComponent(answerMatch[2] ?? "");
      const found = attempts.get(aId);
      if (!found) {
        throw new ApiError({ status: 404, code: "quiz_attempt_not_found", message: "Not found" });
      }
      const body = init.json as { selected_answer: number };
      const existing = found.answers.find((a) => a.question_id === qId);
      if (existing) {
        existing.selected_answer = body.selected_answer;
      } else {
        found.answers.push({
          question_id: qId,
          selected_answer: body.selected_answer,
          answered_at: "2026-12-10T10:01:00Z",
          is_correct: null,
          correct_answer: null,
          explanation: null,
        });
      }
      found.answered_count = found.answers.length;
      return {
        attempt_id: aId,
        question_id: qId,
        selected_answer: body.selected_answer,
        answered_count: found.answered_count,
        total_questions: found.total_questions,
        answered_at: "2026-12-10T10:01:00Z",
      };
    }
    const submitMatch = new RegExp(`^/quizzes/${quiz.id}/attempts/([^/]+)/submit$`).exec(path);
    if (submitMatch && init?.method === "POST") {
      const aId = decodeURIComponent(submitMatch[1] ?? "");
      const found = attempts.get(aId);
      if (!found) {
        throw new ApiError({ status: 404, code: "quiz_attempt_not_found", message: "Not found" });
      }
      const gradedAnswers = found.answers.map((ans) => {
        const isFirst = ans.question_id === Q1.id;
        const correctAnswer = 1;
        const isCorrect = ans.selected_answer === correctAnswer;
        return {
          ...ans,
          correct_answer: correctAnswer,
          is_correct: isCorrect,
          explanation: isFirst
            ? "Ebbinghaus measured forgetting rates over time."
            : "Spacing slows memory decay between sessions.",
        };
      });
      const correctCount = gradedAnswers.filter((a) => a.is_correct).length;
      const scorePercent = Math.round((correctCount * 100) / found.total_questions);
      const completed: QuizAttemptDetailOut = {
        ...found,
        status: "completed",
        correct_count: correctCount,
        score_percent: scorePercent,
        completed_at: "2026-12-10T10:05:00Z",
        answers: gradedAnswers,
        topic_breakdown: [
          {
            topic: "Forgetting curve",
            total: 1,
            correct: gradedAnswers.find((a) => a.question_id === Q1.id)?.is_correct ? 1 : 0,
            accuracy_percent: gradedAnswers.find((a) => a.question_id === Q1.id)?.is_correct
              ? 100
              : 0,
          },
          {
            topic: "Spacing effect",
            total: 1,
            correct: gradedAnswers.find((a) => a.question_id === Q2.id)?.is_correct ? 1 : 0,
            accuracy_percent: gradedAnswers.find((a) => a.question_id === Q2.id)?.is_correct
              ? 100
              : 0,
          },
        ],
      };
      attempts.set(aId, completed);
      return completed;
    }
    const attemptDetailMatch = new RegExp(`^/quizzes/${quiz.id}/attempts/([^/]+)$`).exec(path);
    if (attemptDetailMatch) {
      const aId = decodeURIComponent(attemptDetailMatch[1] ?? "");
      const found = attempts.get(aId);
      if (!found) {
        throw new ApiError({ status: 404, code: "quiz_attempt_not_found", message: "Not found" });
      }
      return { ...found, answers: [...found.answers] };
    }
    throw new Error(`Unexpected path: ${path}`);
  });
  return { quiz, attempts };
}

describe("QuizDetailView", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    replace.mockReset();
  });

  it("shows 404 Quiz not found without leaking raw messages", async () => {
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "quiz_not_found", message: "Raw backend 404" }),
    );
    renderDetail({ quizId: "00000000-0000-4000-d000-000000000099" });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Quiz not found" }),
    ).toBeInTheDocument();
    expect(screen.queryByText("Raw backend 404")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to quizzes" })).toHaveAttribute(
      "href",
      "/quizzes",
    );
    expect(primaryActions()).toEqual(["Back to quizzes"]);
  });

  it("shows Attempt not found alert for invalid or 404 ?attempt= with link back to quiz", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    serveQuiz({ quiz });

    const { unmount } = renderDetail({ quizId: quiz.id, attemptParam: { kind: "invalid" } });
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Attempt not found")).toBeInTheDocument();
    expect(within(alert).getByRole("link", { name: "Back to quiz" })).toHaveAttribute(
      "href",
      `/quizzes/${quiz.id}`,
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    unmount();

    const missingAttemptId = attemptId(999);
    renderDetail({ quizId: quiz.id, attemptParam: { kind: "valid", id: missingAttemptId } });
    const alert2 = await screen.findByRole("alert");
    expect(within(alert2).getByText("Attempt not found")).toBeInTheDocument();
    expect(within(alert2).getByRole("link", { name: "Back to quiz" })).toHaveAttribute(
      "href",
      `/quizzes/${quiz.id}`,
    );
  });

  it("coalesces rapid multi-question clicks onto a single POST /attempts, saves via PUT, validates incomplete submit, and grades into Results Breakdown", async () => {
    const startGate = Promise.withResolvers<QuizAttemptDetailOut>();
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const { attempts } = serveQuiz({ quiz });
    const baseImpl = apiFetchMock.getMockImplementation();
    const createdAttempt = quizAttemptDetailFixture(11, {
      quiz_id: quiz.id,
      status: "in_progress",
      total_questions: 2,
      answered_count: 0,
      answers: [],
      topic_breakdown: [],
    });

    let postCount = 0;
    apiFetchMock.mockImplementation((path, init) => {
      if (path === `/quizzes/${quiz.id}/attempts` && init?.method === "POST") {
        postCount += 1;
        attempts.set(createdAttempt.id, { ...createdAttempt, answers: [] });
        return startGate.promise;
      }
      return baseImpl ? baseImpl(path, init) : Promise.reject(new Error("no impl"));
    });

    renderDetail({ quizId: quiz.id });

    await screen.findByRole("heading", { level: 1, name: quiz.title });
    expect(screen.getByText("Offline generation")).toBeInTheDocument();
    expect(primaryActions()).toEqual(["Submit quiz"]);
    expect(screen.getByRole("status")).toHaveTextContent("0 of 2 answered");

    // Incomplete submit shows inline alert without calling /submit.
    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Answer all remaining questions before submitting.",
    );

    // Rapidly select options on Q1 and Q2 while POST /attempts is still pending!
    const q1Fieldset = screen.getByRole("group", { name: /Question 1:/ });
    const q2Fieldset = screen.getByRole("group", { name: /Question 2:/ });
    await userEvent.click(within(q1Fieldset).getByRole("radio", { name: /Forgetting rate/ }));
    await userEvent.click(within(q2Fieldset).getByRole("radio", { name: /No rest needed/ }));

    expect(postCount).toBe(1);
    expect(screen.getByRole("status")).toHaveTextContent("2 of 2 answered");

    // Resolve the single coalesced POST /attempts call.
    startGate.resolve(createdAttempt);

    // Both PUT answers should be sent against the single createdAttempt.id.
    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/quizzes/${quiz.id}/attempts/${createdAttempt.id}/answers/${Q1.id}`,
        { method: "PUT", json: { selected_answer: 1 } },
      ),
    );
    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/quizzes/${quiz.id}/attempts/${createdAttempt.id}/answers/${Q2.id}`,
        { method: "PUT", json: { selected_answer: 0 } },
      ),
    );
    expect(postCount).toBe(1);

    // Submit quiz -> Results Breakdown mode.
    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));

    const resultsRegion = await screen.findByRole("region", { name: "Results" });
    expect(within(resultsRegion).getByText("50%")).toBeInTheDocument();
    expect(within(resultsRegion).getByText("1 of 2 correct")).toBeInTheDocument();
    const breakdownRegion = screen.getByRole("region", { name: "Topic breakdown" });
    expect(within(breakdownRegion).getByText("Forgetting curve")).toBeInTheDocument();
    expect(within(breakdownRegion).getByText("1 / 1 (100%)")).toBeInTheDocument();
    expect(within(breakdownRegion).getByText("Spacing effect")).toBeInTheDocument();
    expect(within(breakdownRegion).getByText("0 / 1 (0%)")).toBeInTheDocument();

    // Per-question review shows text labels ("Correct", "Incorrect", "Your answer", "Correct answer") + explanations.
    const reviewRegion = screen.getByRole("region", { name: "Question review" });
    expect(within(reviewRegion).getByText("Correct")).toBeInTheDocument();
    expect(within(reviewRegion).getByText("Incorrect")).toBeInTheDocument();
    expect(within(reviewRegion).getAllByText("Your answer")).toHaveLength(2);
    expect(within(reviewRegion).getAllByText("Correct answer")).toHaveLength(2);
    expect(
      within(reviewRegion).getByText("Ebbinghaus measured forgetting rates over time."),
    ).toBeInTheDocument();
    expect(
      within(reviewRegion).getByText("Spacing slows memory decay between sessions."),
    ).toBeInTheDocument();
    expect(primaryActions()).toEqual(["Retake quiz"]);
  });

  it("resumes quiz.active_attempt on reload with previously saved answers pre-selected", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const inProgress = quizAttemptDetailFixture(5, {
      quiz_id: quiz.id,
      status: "in_progress",
      total_questions: 2,
      answered_count: 1,
      answers: [
        quizAnswerFixture(1, {
          question_id: Q1.id,
          selected_answer: 1,
          is_correct: null,
          correct_answer: null,
          explanation: null,
        }),
      ],
      topic_breakdown: [],
    });
    serveQuiz({ quiz, attempts: [inProgress] });

    renderDetail({ quizId: quiz.id });

    const q1Fieldset = await screen.findByRole("group", { name: /Question 1:/ });
    expect(within(q1Fieldset).getByRole("radio", { name: /Forgetting rate/ })).toBeChecked();
    expect(screen.getByRole("status")).toHaveTextContent("1 of 2 answered");
  });

  it("surfaces 409 quiz_attempt_limit_reached cleanly on lazy start or retake", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    serveQuiz({
      quiz,
      startAttemptError: new ApiError({
        status: 409,
        code: "quiz_attempt_limit_reached",
        message: "Limit reached",
      }),
    });

    renderDetail({ quizId: quiz.id });

    const q1Fieldset = await screen.findByRole("group", { name: /Question 1:/ });
    await userEvent.click(within(q1Fieldset).getByRole("radio", { name: /Forgetting rate/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This quiz has reached the maximum number of attempts.",
    );
  });

  it("opens recent completed attempt by default, retakes clearing ?attempt= via router.replace, and paginates Attempt History", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const completed1 = quizAttemptDetailFixture(1, {
      quiz_id: quiz.id,
      status: "completed",
      total_questions: 2,
      answered_count: 2,
      correct_count: 2,
      score_percent: 100,
      answers: [
        quizAnswerFixture(1, {
          question_id: Q1.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
        quizAnswerFixture(2, {
          question_id: Q2.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
      ],
    });
    const completed2 = quizAttemptSummaryFixture(2, {
      quiz_id: quiz.id,
      status: "completed",
      total_questions: 2,
      answered_count: 2,
      correct_count: 1,
      score_percent: 50,
    });
    const completed3 = quizAttemptSummaryFixture(3, {
      quiz_id: quiz.id,
      status: "completed",
      total_questions: 2,
      answered_count: 2,
      correct_count: 0,
      score_percent: 0,
    });

    serveQuiz({
      quiz,
      attempts: [completed1],
      attemptPages: {
        1: { items: [completed1, completed2], total: 3, pageSize: 2 },
        2: { items: [completed3], total: 3, pageSize: 2 },
      },
    });

    const { navigate } = renderDetail({
      quizId: quiz.id,
      attemptParam: { kind: "valid", id: completed1.id },
    });

    const resultsSection = await screen.findByRole("region", { name: "Results" });
    expect(within(resultsSection).getByText("100%")).toBeInTheDocument();

    // Attempt History shows View results links and Show more pagination.
    const historySection = screen.getByRole("region", { name: "Attempt history" });
    expect(within(historySection).getAllByRole("link", { name: "View results" })).toHaveLength(2);
    await userEvent.click(within(historySection).getByRole("button", { name: "Show more" }));
    await waitFor(() =>
      expect(within(historySection).getAllByRole("link", { name: "View results" })).toHaveLength(3),
    );

    // Retake quiz clears ?attempt= via router.replace and switches to Quiz-Taking Mode.
    await userEvent.click(screen.getByRole("button", { name: "Retake quiz" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith(`/quizzes/${quiz.id}`));
    navigate({ kind: "none" });
    expect(await screen.findByRole("button", { name: "Submit quiz" })).toBeInTheDocument();
    expect(primaryActions()).toEqual(["Submit quiz"]);
  });

  it("deletes quiz via AlertDialog and navigates to /quizzes", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    serveQuiz({ quiz });

    renderDetail({ quizId: quiz.id });

    await screen.findByRole("heading", { level: 1, name: quiz.title });
    await userEvent.click(screen.getByRole("button", { name: "Delete quiz" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete this quiz?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete quiz" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/quizzes"));
  });

  it("speaks Russian in taking and results modes", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2], title: "Тест по памяти" });
    const completed = quizAttemptDetailFixture(1, {
      quiz_id: quiz.id,
      status: "completed",
      total_questions: 2,
      answered_count: 2,
      correct_count: 2,
      score_percent: 100,
      answers: [
        quizAnswerFixture(1, {
          question_id: Q1.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
        quizAnswerFixture(2, {
          question_id: Q2.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
      ],
    });
    serveQuiz({ quiz, attempts: [completed] });

    renderDetail({ quizId: quiz.id, locale: "ru" });

    expect(
      await screen.findByRole("heading", { level: 1, name: "Тест по памяти" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { level: 2, name: "Результаты" }),
    ).toBeInTheDocument();
    expect(screen.getByText("2 правильных из 2")).toBeInTheDocument();
    expect(screen.getByText("Разбор по темам")).toBeInTheDocument();
    expect(screen.getByText("Разбор вопросов")).toBeInTheDocument();
    expect(screen.getByText("История попыток")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Пройти ещё раз" })).toBeInTheDocument();
  });

  it("keeps question unsaved when rapid option B save fails after option A succeeded, and submits option B in batch", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const inProgress = quizAttemptDetailFixture(5, {
      quiz_id: quiz.id,
      status: "in_progress",
      total_questions: 2,
      answered_count: 0,
      answers: [],
      topic_breakdown: [],
    });
    const { attempts } = serveQuiz({ quiz, attempts: [inProgress] });
    const baseImpl = apiFetchMock.getMockImplementation();
    const save1Gate = Promise.withResolvers<{
      attempt_id: string;
      question_id: string;
      selected_answer: number;
      answered_count: number;
      total_questions: number;
      answered_at: string;
    }>();

    apiFetchMock.mockImplementation((path, init) => {
      if (
        path === `/quizzes/${quiz.id}/attempts/${inProgress.id}/answers/${Q1.id}` &&
        init?.method === "PUT"
      ) {
        const body = init.json as { selected_answer: number };
        if (body.selected_answer === 0) {
          return save1Gate.promise;
        }
        if (body.selected_answer === 1) {
          return Promise.reject(
            new ApiError({ status: 500, code: "internal_error", message: "Save B failed" }),
          );
        }
      }
      if (
        path === `/quizzes/${quiz.id}/attempts/${inProgress.id}/submit` &&
        init?.method === "POST"
      ) {
        const body = init.json as {
          answers?: Array<{ question_id: string; selected_answer: number }>;
        };
        const found = attempts.get(inProgress.id);
        if (found && body.answers) {
          for (const item of body.answers) {
            const existing = found.answers.find((a) => a.question_id === item.question_id);
            if (existing) {
              existing.selected_answer = item.selected_answer;
            } else {
              found.answers.push({
                question_id: item.question_id,
                selected_answer: item.selected_answer,
                answered_at: "2026-12-10T10:02:00Z",
                is_correct: null,
                correct_answer: null,
                explanation: null,
              });
            }
          }
          found.answered_count = found.answers.length;
        }
      }
      return baseImpl ? baseImpl(path, init) : Promise.reject(new Error("no impl"));
    });

    renderDetail({ quizId: quiz.id });

    const q1Fieldset = await screen.findByRole("group", { name: /Question 1:/ });
    const q2Fieldset = screen.getByRole("group", { name: /Question 2:/ });

    await userEvent.click(within(q1Fieldset).getByRole("radio", { name: /Reaction time/ }));
    await userEvent.click(within(q1Fieldset).getByRole("radio", { name: /Forgetting rate/ }));
    await userEvent.click(within(q2Fieldset).getByRole("radio", { name: /Slower memory decay/ }));

    save1Gate.resolve({
      attempt_id: inProgress.id,
      question_id: Q1.id,
      selected_answer: 0,
      answered_count: 1,
      total_questions: 2,
      answered_at: "2026-12-10T10:01:00Z",
    });

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your answer could not be saved. Try again.",
    );

    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(
        `/quizzes/${quiz.id}/attempts/${inProgress.id}/submit`,
        {
          method: "POST",
          json: {
            answers: [
              { question_id: Q1.id, selected_answer: 1 },
              { question_id: Q2.id, selected_answer: 1 },
            ],
          },
        },
      ),
    );
    const results = await screen.findByRole("region", { name: "Results" });
    expect(within(results).getByText("100%")).toBeInTheDocument();
  });

  it("shows saveAnswer error message when a save fails after an earlier submit failure", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const inProgress = quizAttemptDetailFixture(6, {
      quiz_id: quiz.id,
      status: "in_progress",
      total_questions: 2,
      answered_count: 2,
      answers: [
        quizAnswerFixture(1, {
          question_id: Q1.id,
          selected_answer: 1,
          is_correct: null,
          correct_answer: null,
          explanation: null,
        }),
        quizAnswerFixture(2, {
          question_id: Q2.id,
          selected_answer: 1,
          is_correct: null,
          correct_answer: null,
          explanation: null,
        }),
      ],
      topic_breakdown: [],
    });
    serveQuiz({ quiz, attempts: [inProgress] });
    const baseImpl = apiFetchMock.getMockImplementation();

    apiFetchMock.mockImplementation((path, init) => {
      if (
        path === `/quizzes/${quiz.id}/attempts/${inProgress.id}/submit` &&
        init?.method === "POST"
      ) {
        return Promise.reject(
          new ApiError({ status: 500, code: "internal_error", message: "Submit failed" }),
        );
      }
      if (
        path === `/quizzes/${quiz.id}/attempts/${inProgress.id}/answers/${Q1.id}` &&
        init?.method === "PUT"
      ) {
        return Promise.reject(
          new ApiError({ status: 500, code: "internal_error", message: "Save failed" }),
        );
      }
      return baseImpl ? baseImpl(path, init) : Promise.reject(new Error("no impl"));
    });

    renderDetail({ quizId: quiz.id });

    await screen.findByRole("button", { name: "Submit quiz" });
    await userEvent.click(screen.getByRole("button", { name: "Submit quiz" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your answers could not be submitted. Try again.",
    );

    const q1Fieldset = screen.getByRole("group", { name: /Question 1:/ });
    await userEvent.click(within(q1Fieldset).getByRole("radio", { name: /Reaction time/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your answer could not be saved. Try again.",
    );
  });

  it("keeps Retake quiz busy and guards double-click until navigation settles when ?attempt= is present", async () => {
    const quiz = quizDetailFixture(1, { questions: [Q1, Q2] });
    const completed = quizAttemptDetailFixture(1, {
      quiz_id: quiz.id,
      status: "completed",
      total_questions: 2,
      answered_count: 2,
      correct_count: 2,
      score_percent: 100,
      answers: [
        quizAnswerFixture(1, {
          question_id: Q1.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
        quizAnswerFixture(2, {
          question_id: Q2.id,
          selected_answer: 1,
          correct_answer: 1,
          is_correct: true,
        }),
      ],
    });
    serveQuiz({ quiz, attempts: [completed] });

    renderDetail({ quizId: quiz.id, attemptParam: { kind: "valid", id: completed.id } });

    const retakeButton = await screen.findByRole("button", { name: "Retake quiz" });
    await userEvent.click(retakeButton);
    await waitFor(() => expect(replace).toHaveBeenCalledWith(`/quizzes/${quiz.id}`));
    expect(retakeButton).toHaveAttribute("aria-busy", "true");

    await userEvent.click(retakeButton);
    const startCalls = apiFetchMock.mock.calls.filter(
      ([path, init]) => path === `/quizzes/${quiz.id}/attempts` && init?.method === "POST",
    );
    expect(startCalls).toHaveLength(1);
  });
});
