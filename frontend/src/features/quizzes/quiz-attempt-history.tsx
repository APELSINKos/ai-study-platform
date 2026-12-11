"use client";

import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { IndexCard } from "@/components/ui/index-card";
import { cn } from "@/lib/utils";

import { quizErrorMessage } from "./error-message";
import { useQuizAttempts } from "./hooks";

function formatAttemptDate(iso: string, locale: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(
    parsed,
  );
}

interface QuizAttemptHistoryProps {
  quizId: string;
  activeAttemptId: string | null;
  className?: string;
}

/**
 * Paginated attempt history list for a quiz, linking each attempt to `?attempt=<id>`.
 */
export function QuizAttemptHistory({
  quizId,
  activeAttemptId,
  className,
}: QuizAttemptHistoryProps) {
  const t = useTranslations("Quizzes.detail");
  const tErrors = useTranslations("Quizzes.errors");
  const locale = useLocale();
  const headingId = useId();
  const attempts = useQuizAttempts(quizId);

  return (
    <section aria-labelledby={headingId} className={cn("flex flex-col gap-4", className)}>
      <h2 id={headingId} className="font-display text-xl font-semibold">
        {t("history.heading")}
      </h2>

      {attempts.isPending ? (
        <IndexCard aria-busy="true" className="p-5">
          <span className="sr-only">{t("loadingAttempt")}</span>
          <div aria-hidden className="space-y-3">
            <div className="bg-ink/10 h-4 w-1/2 rounded motion-safe:animate-pulse" />
            <div className="bg-ink/10 h-4 w-2/3 rounded motion-safe:animate-pulse" />
          </div>
        </IndexCard>
      ) : attempts.data === undefined ? (
        <div className="flex flex-col items-start gap-3">
          <p role="alert" className="text-ink-soft text-sm">
            {quizErrorMessage(attempts.error, "loadAttempts", tErrors)}
          </p>
          <Button
            variant="secondary"
            size="sm"
            isLoading={attempts.isFetching}
            onClick={() => void attempts.refetch()}
          >
            {t("history.retry")}
          </Button>
        </div>
      ) : attempts.data.length === 0 ? (
        <p className="text-ink-soft text-sm">{t("history.empty")}</p>
      ) : (
        <IndexCard className="overflow-hidden">
          <ul className="divide-rule divide-y">
            {attempts.data.map((attempt) => {
              const isCurrent = activeAttemptId === attempt.id;
              const isCompleted = attempt.status === "completed";
              const dateIso = attempt.completed_at ?? attempt.started_at;
              return (
                <li
                  key={attempt.id}
                  className={cn(
                    "flex flex-wrap items-center justify-between gap-4 px-5 py-3.5 sm:px-6",
                    isCurrent && "bg-paper",
                  )}
                >
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
                    <time dateTime={dateIso} className="text-ink font-medium">
                      {formatAttemptDate(dateIso, locale)}
                    </time>
                    <span className="text-ink-soft">
                      {isCompleted ? t("history.statusCompleted") : t("history.statusInProgress")}
                    </span>
                    {isCompleted &&
                    attempt.correct_count !== null &&
                    attempt.score_percent !== null ? (
                      <span className="text-ink tabular-nums">
                        {t("history.scoreSummary", {
                          correct: attempt.correct_count,
                          total: attempt.total_questions,
                        })}{" "}
                        ({t("history.percentSummary", { percent: attempt.score_percent })})
                      </span>
                    ) : (
                      <span className="text-ink-soft tabular-nums">
                        {t("taking.answeredCount", {
                          answered: attempt.answered_count,
                          total: attempt.total_questions,
                        })}
                      </span>
                    )}
                  </div>
                  <Button asChild variant="secondary" size="sm">
                    <Link
                      href={`/quizzes/${quizId}?attempt=${attempt.id}`}
                      aria-current={isCurrent ? "page" : undefined}
                    >
                      {isCompleted ? t("history.viewResults") : t("history.resume")}
                    </Link>
                  </Button>
                </li>
              );
            })}
          </ul>
          {attempts.hasNextPage ? (
            <div className="border-rule flex flex-wrap items-center gap-x-4 gap-y-2 border-t px-5 py-3 sm:px-6">
              <Button
                variant="secondary"
                size="sm"
                isLoading={attempts.isFetchingNextPage}
                onClick={() => void attempts.fetchNextPage()}
              >
                {t("history.showMore")}
              </Button>
              {attempts.isFetchNextPageError ? (
                <p role="alert" className="text-margin text-sm">
                  {quizErrorMessage(attempts.error, "loadMoreAttempts", tErrors)}
                </p>
              ) : null}
            </div>
          ) : null}
        </IndexCard>
      )}
    </section>
  );
}
