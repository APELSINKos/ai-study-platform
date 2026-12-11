"use client";

import { CheckCircleIcon, XCircleIcon } from "@phosphor-icons/react";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { IndexCard, IndexCardBody, IndexCardHeader } from "@/components/ui/index-card";
import type { QuizAttemptDetailOut, QuizDetailOut } from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { quizErrorMessage } from "./error-message";
import { useStartQuizAttempt } from "./hooks";

const OPTION_LETTERS = ["A", "B", "C", "D"] as const;

function formatCompletedDate(iso: string | null, locale: string): string {
  if (iso === null) {
    return "";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
    parsed,
  );
}

interface QuizResultsPanelProps {
  quiz: QuizDetailOut;
  attempt: QuizAttemptDetailOut;
  hasAttemptParam: boolean;
  className?: string;
}

/**
 * Displays completed attempt score, per-topic accuracy breakdown, per-question review with
 * explanations, and a primary `Retake quiz` action.
 */
export function QuizResultsPanel({
  quiz,
  attempt,
  hasAttemptParam,
  className,
}: QuizResultsPanelProps) {
  const t = useTranslations("Quizzes.detail");
  const tForm = useTranslations("Quizzes.form");
  const tErrors = useTranslations("Quizzes.errors");
  const locale = useLocale();
  const router = useRouter();
  const resultsHeadingId = useId();
  const topicsHeadingId = useId();
  const reviewHeadingId = useId();

  const startAttempt = useStartQuizAttempt(quiz.id);
  const [retakeError, setRetakeError] = useState<unknown>(null);
  const isRetaking = startAttempt.isPending || (hasAttemptParam && startAttempt.isSuccess);

  const answersByQuestionId = new Map(
    attempt.answers.map((answer) => [answer.question_id, answer]),
  );
  const scorePercent = attempt.score_percent ?? 0;
  const correctCount = attempt.correct_count ?? 0;

  async function handleRetake() {
    if (isRetaking) {
      return;
    }
    setRetakeError(null);
    try {
      await startAttempt.mutateAsync();
      if (hasAttemptParam) {
        router.replace(`/quizzes/${quiz.id}`);
      }
    } catch (error) {
      setRetakeError(error);
    }
  }

  return (
    <div className={cn("flex flex-col gap-8", className)}>
      <section aria-labelledby={resultsHeadingId}>
        <IndexCard>
          <IndexCardHeader className="flex flex-wrap items-center justify-between gap-4">
            <h2 id={resultsHeadingId} className="font-display text-xl font-semibold">
              {t("results.heading")}
            </h2>
            {attempt.completed_at !== null ? (
              <time dateTime={attempt.completed_at} className="text-ink-soft text-xs sm:text-sm">
                {t("results.completedAt", {
                  date: formatCompletedDate(attempt.completed_at, locale),
                })}
              </time>
            ) : null}
          </IndexCardHeader>
          <IndexCardBody className="flex flex-wrap items-center justify-between gap-6">
            <div className="flex flex-col gap-1">
              <span className="text-ink-soft text-xs font-medium tracking-wide uppercase">
                {t("results.scoreLabel")}
              </span>
              <p className="font-display text-ink text-4xl font-semibold">
                {t("results.scorePercent", { percent: scorePercent })}
              </p>
              <p className="text-ink-soft text-sm">
                {t("results.correctCount", {
                  correct: correctCount,
                  total: attempt.total_questions,
                })}
              </p>
            </div>
            <Button variant="primary" isLoading={isRetaking} onClick={handleRetake}>
              {t("results.retake")}
            </Button>
          </IndexCardBody>
        </IndexCard>
        {retakeError !== null ? (
          <p role="alert" className="text-margin mt-3 text-sm">
            {quizErrorMessage(retakeError, "startAttempt", tErrors)}
          </p>
        ) : null}
      </section>

      {attempt.topic_breakdown.length > 0 ? (
        <section aria-labelledby={topicsHeadingId}>
          <IndexCard>
            <IndexCardHeader>
              <h2 id={topicsHeadingId} className="font-display text-lg font-semibold">
                {t("results.topicBreakdownHeading")}
              </h2>
            </IndexCardHeader>
            <IndexCardBody className="flex flex-col gap-4">
              <ul className="divide-rule divide-y">
                {attempt.topic_breakdown.map((item) => (
                  <li key={item.topic} className="py-3 first:pt-0 last:pb-0">
                    <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
                      <span className="text-ink max-w-full min-w-0 font-medium break-words">
                        {item.topic}
                      </span>
                      <span className="text-ink-soft tabular-nums">
                        {t("results.topicScore", {
                          correct: item.correct,
                          total: item.total,
                          percent: item.accuracy_percent,
                        })}
                      </span>
                    </div>
                    <div
                      aria-hidden="true"
                      className="bg-rule mt-2 h-1.5 w-full overflow-hidden rounded-full"
                    >
                      <div
                        className="bg-pen h-full rounded-full"
                        style={{ width: `${item.accuracy_percent}%` }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            </IndexCardBody>
          </IndexCard>
        </section>
      ) : null}

      <section aria-labelledby={reviewHeadingId} className="flex flex-col gap-4">
        <h2 id={reviewHeadingId} className="font-display text-xl font-semibold">
          {t("results.reviewHeading")}
        </h2>
        <ol className="flex flex-col gap-5">
          {quiz.questions.map((question) => {
            const answer = answersByQuestionId.get(question.id);
            const isCorrect = answer?.is_correct === true;
            return (
              <li key={question.id}>
                <IndexCard className="p-5 sm:p-6">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <h3 className="font-display text-ink max-w-full min-w-0 text-lg leading-snug font-semibold break-words">
                      {t("taking.questionLegend", {
                        position: question.position,
                        question: question.question,
                      })}
                    </h3>
                    <span className="border-rule bg-paper text-ink inline-flex shrink-0 items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium">
                      {isCorrect ? (
                        <CheckCircleIcon aria-hidden className="text-ok size-4" weight="fill" />
                      ) : (
                        <XCircleIcon aria-hidden className="text-margin size-4" weight="fill" />
                      )}
                      {isCorrect ? t("results.statusCorrect") : t("results.statusIncorrect")}
                    </span>
                  </div>

                  <div className="text-ink-soft mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs">
                    <span className="max-w-full min-w-0 break-words">{question.topic}</span>
                    <span>{tForm(`difficulties.${question.difficulty}`)}</span>
                  </div>

                  <ul className="mt-4 flex flex-col gap-2">
                    {question.options.map((option, optionIndex) => {
                      const letter = OPTION_LETTERS[optionIndex] ?? String(optionIndex + 1);
                      const isSelected = answer?.selected_answer === optionIndex;
                      const isRightOption = answer?.correct_answer === optionIndex;
                      const isWrongSelection = isSelected && !isRightOption;

                      return (
                        <li
                          key={optionIndex}
                          className={cn(
                            "flex flex-wrap items-start justify-between gap-2 rounded-md border px-3.5 py-2.5 text-sm",
                            isRightOption
                              ? "border-ok bg-paper text-ink"
                              : isWrongSelection
                                ? "border-margin bg-paper text-ink"
                                : "border-rule bg-sheet text-ink-soft",
                          )}
                        >
                          <div className="flex max-w-full min-w-0 items-start gap-2.5">
                            <span className="font-mono text-xs font-semibold">{letter}.</span>
                            <span className="max-w-full min-w-0 break-words">{option}</span>
                          </div>
                          <div className="flex shrink-0 flex-wrap items-center gap-2 text-xs font-medium">
                            {isSelected ? (
                              <span className="text-ink inline-flex items-center gap-1">
                                {isWrongSelection ? (
                                  <XCircleIcon
                                    aria-hidden
                                    className="text-margin size-4"
                                    weight="fill"
                                  />
                                ) : null}
                                {t("results.yourAnswer")}
                              </span>
                            ) : null}
                            {isRightOption ? (
                              <span className="text-ink inline-flex items-center gap-1">
                                <CheckCircleIcon
                                  aria-hidden
                                  className="text-ok size-4"
                                  weight="fill"
                                />
                                {t("results.correctAnswer")}
                              </span>
                            ) : null}
                          </div>
                        </li>
                      );
                    })}
                  </ul>

                  {answer?.explanation ? (
                    <div className="border-rule mt-4 border-t pt-3 text-sm">
                      <p className="text-ink font-medium">{t("results.explanation")}</p>
                      <p className="text-ink-soft mt-1 leading-relaxed break-words">
                        {answer.explanation}
                      </p>
                    </div>
                  ) : null}
                </IndexCard>
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}
