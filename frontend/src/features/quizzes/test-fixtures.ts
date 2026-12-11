import type {
  MetaOut,
  QuizAnswerOut,
  QuizAttemptDetailOut,
  QuizAttemptPage,
  QuizAttemptSummaryOut,
  QuizDetailOut,
  QuizPage,
  QuizQuestionOut,
  QuizSummaryOut,
  TopicBreakdownItem,
} from "@/lib/api/types";

export const QUIZ_WORKSPACE_ID = "00000000-0000-4000-8000-000000000001";
export const QUIZ_DOCUMENT_ID = "00000000-0000-4000-9000-000000000001";

export const QUIZ_META_FIXTURE: MetaOut = {
  max_upload_bytes: 20_971_520,
  allowed_extensions: [".pdf", ".md", ".txt"],
  max_pdf_pages: 500,
  max_active_documents_per_user: 10,
  max_storage_bytes_per_user: 1_073_741_824,
  ai: { mode: "offline", chat_model: "mock-heuristic-v1", embedding_model: "mock-hashing-v1" },
  search: { max_query_chars: 200 },
  chat: { max_message_chars: 2000, max_scope_documents: 50, max_messages_per_session: 200 },
  quiz: {
    min_questions: 1,
    max_questions: 20,
    default_questions: 5,
    max_scope_documents: 50,
    max_topic_chars: 120,
    max_title_chars: 200,
  },
};

export function quizId(index: number): string {
  return `00000000-0000-4000-d000-${String(index).padStart(12, "0")}`;
}

export function questionId(index: number): string {
  return `00000000-0000-4000-e000-${String(index).padStart(12, "0")}`;
}

export function attemptId(index: number): string {
  return `00000000-0000-4000-f000-${String(index).padStart(12, "0")}`;
}

export function quizQuestionFixture(
  position: number,
  overrides: Partial<QuizQuestionOut> = {},
): QuizQuestionOut {
  return {
    id: questionId(position),
    position,
    question: `Question ${position} about memory consolidation?`,
    options: [
      `Option A for question ${position}`,
      `Option B for question ${position}`,
      `Option C for question ${position}`,
      `Option D for question ${position}`,
    ],
    topic: position % 2 === 1 ? "Forgetting curve" : "Spacing effect",
    difficulty: position % 2 === 1 ? "easy" : "medium",
    source_chunk_id: null,
    ...overrides,
  };
}

export function quizAttemptSummaryFixture(
  index: number,
  overrides: Partial<QuizAttemptSummaryOut> = {},
): QuizAttemptSummaryOut {
  const status = overrides.status ?? "completed";
  const total = overrides.total_questions ?? 2;
  const isCompleted = status === "completed";
  return {
    id: attemptId(index),
    quiz_id: quizId(1),
    status,
    total_questions: total,
    answered_count: overrides.answered_count ?? (isCompleted ? total : 0),
    correct_count: isCompleted ? (overrides.correct_count ?? total) : null,
    score_percent: isCompleted ? (overrides.score_percent ?? 100) : null,
    started_at: "2026-12-10T10:00:00Z",
    completed_at: isCompleted ? "2026-12-10T10:05:00Z" : null,
    ...overrides,
  };
}

export function quizAnswerFixture(
  questionPosition: number,
  overrides: Partial<QuizAnswerOut> = {},
): QuizAnswerOut {
  return {
    question_id: questionId(questionPosition),
    selected_answer: 1,
    answered_at: "2026-12-10T10:02:00Z",
    is_correct: true,
    correct_answer: 1,
    explanation: `Explanation for question ${questionPosition}.`,
    ...overrides,
  };
}

export function quizAttemptDetailFixture(
  index: number,
  overrides: Partial<QuizAttemptDetailOut> = {},
): QuizAttemptDetailOut {
  const { answers, topic_breakdown, ...rest } = overrides;
  const summary = quizAttemptSummaryFixture(index, rest);
  const isCompleted = summary.status === "completed";
  const defaultAnswers: QuizAnswerOut[] = isCompleted
    ? [
        quizAnswerFixture(1, { selected_answer: 1, correct_answer: 1, is_correct: true }),
        quizAnswerFixture(2, { selected_answer: 0, correct_answer: 2, is_correct: false }),
      ]
    : [];
  const defaultBreakdown: TopicBreakdownItem[] = isCompleted
    ? [
        { topic: "Forgetting curve", total: 1, correct: 1, accuracy_percent: 100 },
        { topic: "Spacing effect", total: 1, correct: 0, accuracy_percent: 0 },
      ]
    : [];
  return {
    ...summary,
    answers: answers ?? defaultAnswers,
    topic_breakdown: topic_breakdown ?? defaultBreakdown,
  };
}

export function quizSummaryFixture(
  index: number,
  overrides: Partial<QuizSummaryOut> = {},
): QuizSummaryOut {
  return {
    id: quizId(index),
    workspace_id: QUIZ_WORKSPACE_ID,
    workspace_name: "Psychology 101",
    title: `Quiz ${index}`,
    topic: "Memory",
    difficulty: "mixed",
    question_count: 2,
    document_ids: null,
    model: "mock-heuristic-v1",
    generation_ms: 42,
    attempt_count: 0,
    latest_attempt: null,
    created_at: "2026-12-10T09:00:00Z",
    updated_at: "2026-12-10T10:00:00Z",
    ...overrides,
  };
}

export function quizDetailFixture(
  index: number,
  overrides: Partial<QuizDetailOut> = {},
): QuizDetailOut {
  const { questions, active_attempt, recent_attempts, ...rest } = overrides;
  const resolvedQuestions = questions ?? [quizQuestionFixture(1), quizQuestionFixture(2)];
  const base = quizSummaryFixture(index, {
    question_count: overrides.question_count ?? resolvedQuestions.length,
    ...rest,
  });
  return {
    ...base,
    questions: resolvedQuestions,
    active_attempt: active_attempt ?? null,
    recent_attempts: recent_attempts ?? [],
  };
}

export function quizPageFixture(
  items: QuizSummaryOut[],
  { page = 1, pageSize = 20, total = items.length } = {},
): QuizPage {
  return { items, total, page, page_size: pageSize };
}

export function quizAttemptPageFixture(
  items: QuizAttemptSummaryOut[],
  { page = 1, pageSize = 20, total = items.length } = {},
): QuizAttemptPage {
  return { items, total, page, page_size: pageSize };
}
