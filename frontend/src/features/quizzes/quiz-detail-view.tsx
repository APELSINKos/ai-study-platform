"use client";

import { TrashIcon } from "@phosphor-icons/react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useRef, useState, type RefObject } from "react";

import { AlertDialog } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { IndexCard } from "@/components/ui/index-card";
import { isBuiltInModel } from "@/features/meta/models";
import { ApiError } from "@/lib/api/errors";
import type { QuizDetailOut } from "@/lib/api/types";
import { useFocusOnArrival } from "@/lib/use-focus-on-arrival";

import {
  QUIZ_ATTEMPT_NOT_FOUND_CODE,
  QUIZ_NOT_FOUND_CODE,
  quizErrorMessage,
} from "./error-message";
import { useDeleteQuiz, useQuiz, useQuizAttempt } from "./hooks";
import { QuizAttemptHistory } from "./quiz-attempt-history";
import { QuizResultsPanel } from "./quiz-results-panel";
import { QuizTakingPanel } from "./quiz-taking-panel";
import type { AttemptParam } from "./url-params";

const MISSING_QUIZ_CODES: ReadonlySet<string> = new Set([QUIZ_NOT_FOUND_CODE, "validation_error"]);
const MISSING_ATTEMPT_CODES: ReadonlySet<string> = new Set([
  QUIZ_ATTEMPT_NOT_FOUND_CODE,
  "validation_error",
]);

function isMissingQuiz(error: unknown): boolean {
  return error instanceof ApiError && MISSING_QUIZ_CODES.has(error.code);
}

function isMissingAttempt(error: unknown): boolean {
  return error instanceof ApiError && MISSING_ATTEMPT_CODES.has(error.code);
}

type HeadingRef = RefObject<HTMLHeadingElement | null>;

interface QuizDetailViewProps {
  id: string;
  attemptParam: AttemptParam;
}

/**
 * `/quizzes/[id]` detail page. Follows view precedence:
 * 1) `?attempt=<id>` (invalid or missing shows alert with link back to quiz),
 * 2) `quiz.active_attempt` (`in_progress` taking mode),
 * 3) `quiz.recent_attempts[0]` (latest completed results breakdown),
 * 4) fresh quiz-taking mode (0 attempts yet).
 */
export function QuizDetailView({ id, attemptParam }: QuizDetailViewProps) {
  // Keep showing the quiz while deleting so it does not flash Not Found mid-redirect.
  const [deleting, setDeleting] = useState<QuizDetailOut | null>(null);
  const query = useQuiz(id, { enabled: deleting === null });
  const headingRef = useRef<HTMLHeadingElement>(null);

  const isMissing = deleting === null && isMissingQuiz(query.error);
  const quiz = deleting ?? (isMissing ? undefined : query.data);

  const focusHeadingOnArrival = useFocusOnArrival(
    isMissing ? "missing" : quiz === undefined ? "absent" : "shown",
    headingRef,
  );

  if (isMissing) {
    return <QuizNotFound headingRef={headingRef} />;
  }
  if (quiz !== undefined) {
    return (
      <ActiveQuizPage
        quiz={quiz}
        attemptParam={attemptParam}
        headingRef={headingRef}
        onDeleting={setDeleting}
      />
    );
  }
  if (query.isPending) {
    return <QuizDetailSkeleton />;
  }
  return (
    <QuizLoadError
      error={query.error}
      isRetrying={query.isFetching}
      onRetry={() => {
        focusHeadingOnArrival();
        void query.refetch();
      }}
    />
  );
}

interface ActiveQuizPageProps {
  quiz: QuizDetailOut;
  attemptParam: AttemptParam;
  headingRef: HeadingRef;
  onDeleting: (quiz: QuizDetailOut | null) => void;
}

function ActiveQuizPage({ quiz, attemptParam, headingRef, onDeleting }: ActiveQuizPageProps) {
  const t = useTranslations("Quizzes");
  const tErrors = useTranslations("Quizzes.errors");
  const router = useRouter();
  const deleteQuiz = useDeleteQuiz(quiz.id);

  // Determine target attempt ID to fetch if needed (for `?attempt=` or latest completed attempt).
  const latestSummaryId =
    attemptParam.kind === "none" && quiz.active_attempt === null
      ? (quiz.recent_attempts[0]?.id ?? null)
      : null;
  const targetAttemptId = attemptParam.kind === "valid" ? attemptParam.id : latestSummaryId;

  const attemptQuery = useQuizAttempt(quiz.id, targetAttemptId ?? "", {
    enabled: targetAttemptId !== null,
  });

  async function handleDelete() {
    onDeleting(quiz);
    try {
      await deleteQuiz.mutateAsync();
    } catch (error) {
      onDeleting(null);
      throw error;
    }
    router.replace("/quizzes");
  }

  // Decide which main content panel to display according to precedence.
  const explicitInvalid = attemptParam.kind === "invalid";
  const explicitMissing = attemptParam.kind === "valid" && isMissingAttempt(attemptQuery.error);

  const resolvedAttempt =
    attemptParam.kind === "valid"
      ? attemptQuery.data
      : quiz.active_attempt !== null
        ? quiz.active_attempt
        : latestSummaryId !== null
          ? attemptQuery.data
          : null;

  const displayedAttemptId =
    explicitInvalid || explicitMissing ? null : (resolvedAttempt?.id ?? targetAttemptId);

  return (
    <div className="notebook-row">
      <div className="margin-note flex flex-wrap gap-x-3 gap-y-1 md:flex-col md:items-end">
        <Link
          href={`/workspaces/${quiz.workspace_id}`}
          aria-label={`${t("detail.workspaceLabel")}: ${quiz.workspace_name}`}
          className="decoration-pen/50 hover:decoration-pen line-clamp-3 pb-0.5 break-words underline underline-offset-4"
        >
          {quiz.workspace_name}
        </Link>
        <span className="text-ink-soft text-xs not-italic">
          {quiz.document_ids === null
            ? t("detail.scopeAll")
            : t("detail.scopeSelected", { count: quiz.document_ids.length })}
        </span>
        {isBuiltInModel(quiz.model) ? (
          <span className="text-ink-soft text-xs not-italic">{t("detail.offlineGeneration")}</span>
        ) : null}
      </div>

      <div className="max-w-3xl min-w-0">
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <h1
              ref={headingRef}
              tabIndex={-1}
              className="font-display text-title w-fit max-w-full font-semibold break-words"
            >
              {quiz.title}
            </h1>
            <div className="flex flex-wrap items-center gap-2">
              <Button asChild variant="ghost" size="sm">
                <Link href="/quizzes">{t("detail.allQuizzes")}</Link>
              </Button>
              <AlertDialog
                trigger={
                  <Button variant="danger" size="sm">
                    <TrashIcon aria-hidden />
                    {t("detail.deleteButton")}
                  </Button>
                }
                title={t("deleteDialog.title")}
                description={t("deleteDialog.description", { title: quiz.title })}
                confirmLabel={t("deleteDialog.confirm")}
                onConfirm={handleDelete}
                errorMessage={(error) => quizErrorMessage(error, "deleteQuiz", tErrors)}
              />
            </div>
          </div>

          <div className="text-ink-soft flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
            <span>{t(`detail.difficulties.${quiz.difficulty}`)}</span>
            <span>{t("detail.questionCount", { count: quiz.question_count })}</span>
            {quiz.topic ? (
              <span className="max-w-full min-w-0 break-words">{quiz.topic}</span>
            ) : null}
          </div>
        </div>

        <div className="mt-8">
          {explicitInvalid || explicitMissing ? (
            <IndexCard role="alert" className="border-margin p-5 sm:p-6">
              <h2 className="font-display text-ink text-lg font-semibold">
                {t("detail.attemptNotFound.title")}
              </h2>
              <p className="text-ink-soft mt-2 text-sm">{t("detail.attemptNotFound.lead")}</p>
              <Button asChild variant="secondary" size="sm" className="mt-4">
                <Link href={`/quizzes/${quiz.id}`}>{t("detail.attemptNotFound.back")}</Link>
              </Button>
            </IndexCard>
          ) : targetAttemptId !== null &&
            attemptQuery.isPending &&
            resolvedAttempt === undefined ? (
            <IndexCard aria-busy="true" className="p-6">
              <span className="sr-only">{t("detail.loadingAttempt")}</span>
              <div aria-hidden className="space-y-3">
                <div className="bg-ink/10 h-5 w-1/3 rounded motion-safe:animate-pulse" />
                <div className="bg-ink/10 h-4 w-2/3 rounded motion-safe:animate-pulse" />
              </div>
            </IndexCard>
          ) : targetAttemptId !== null && attemptQuery.error && resolvedAttempt === undefined ? (
            <div className="flex flex-col items-start gap-4">
              <p role="alert" className="text-ink-soft text-sm">
                {quizErrorMessage(attemptQuery.error, "loadAttempt", tErrors)}
              </p>
              <Button
                variant="secondary"
                size="sm"
                isLoading={attemptQuery.isFetching}
                onClick={() => void attemptQuery.refetch()}
              >
                {t("detail.retry")}
              </Button>
            </div>
          ) : resolvedAttempt !== undefined &&
            resolvedAttempt !== null &&
            resolvedAttempt.status === "completed" ? (
            <QuizResultsPanel
              quiz={quiz}
              attempt={resolvedAttempt}
              hasAttemptParam={attemptParam.kind === "valid"}
            />
          ) : (
            <QuizTakingPanel
              key={attemptParam.kind === "valid" ? attemptParam.id : "active"}
              quiz={quiz}
              attempt={resolvedAttempt ?? null}
            />
          )}
        </div>

        <QuizAttemptHistory
          quizId={quiz.id}
          activeAttemptId={displayedAttemptId}
          className="mt-12"
        />
      </div>
    </div>
  );
}

/** Shown for a missing, deleted, or malformed quiz id. */
export function QuizNotFound({ headingRef }: { headingRef?: HeadingRef }) {
  const t = useTranslations("Quizzes.detail.notFound");
  return (
    <div className="notebook-row">
      <div className="max-w-3xl">
        <h1 ref={headingRef} tabIndex={-1} className="font-display text-title w-fit font-semibold">
          {t("title")}
        </h1>
        <p className="text-ink-soft mt-4 max-w-[58ch] text-lg leading-8">{t("lead")}</p>
        <Button asChild variant="primary" className="mt-8">
          <Link href="/quizzes">{t("back")}</Link>
        </Button>
      </div>
    </div>
  );
}

function QuizDetailSkeleton() {
  const t = useTranslations("Quizzes.detail");
  return (
    <div className="notebook-row">
      <div aria-busy="true" className="max-w-3xl">
        <h1 className="sr-only">{t("metaTitle")}</h1>
        <p className="sr-only">{t("loading")}</p>
        <div aria-hidden>
          <div className="bg-ink/10 h-10 w-72 max-w-full rounded motion-safe:animate-pulse" />
          <div className="bg-ink/10 mt-6 h-16 w-full max-w-xl rounded motion-safe:animate-pulse" />
          <div className="bg-ink/10 mt-4 h-24 w-full max-w-2xl rounded motion-safe:animate-pulse" />
        </div>
      </div>
    </div>
  );
}

function QuizLoadError({
  error,
  isRetrying,
  onRetry,
}: {
  error: unknown;
  isRetrying: boolean;
  onRetry: () => void;
}) {
  const t = useTranslations("Quizzes.detail");
  const tErrors = useTranslations("Quizzes.errors");
  return (
    <div className="notebook-row">
      <div className="flex max-w-3xl flex-col items-start gap-4">
        <h1 className="sr-only">{t("metaTitle")}</h1>
        <p role="alert" className="text-ink-soft">
          {quizErrorMessage(error, "openQuiz", tErrors)}
        </p>
        <Button variant="secondary" isLoading={isRetrying} onClick={onRetry}>
          {t("retry")}
        </Button>
      </div>
    </div>
  );
}
