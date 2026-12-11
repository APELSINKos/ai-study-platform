"use client";

import { TrashIcon } from "@phosphor-icons/react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useRef, type RefObject } from "react";

import { AlertDialog } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { IndexCard } from "@/components/ui/index-card";
import type { QuizSummaryOut } from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { quizErrorMessage } from "./error-message";
import { useDeleteQuiz, useQuizList } from "./hooks";

const SKELETON_ROWS = 3;

function formatQuizDate(iso: string, locale: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(parsed);
}

interface QuizListProps {
  workspaceId: string | null;
  focusAfterDelete: RefObject<HTMLElement | null>;
  isFiltered?: boolean;
  hideWhenEmpty?: boolean;
  className?: string;
}

/**
 * Infinite list of quizzes in a ruled index card, showing workspace, difficulty, question count,
 * attempt summary, latest score, and a delete confirmation dialog.
 */
export function QuizList({
  workspaceId,
  focusAfterDelete,
  isFiltered = false,
  hideWhenEmpty = false,
  className,
}: QuizListProps) {
  const t = useTranslations("Quizzes.list");
  const tErrors = useTranslations("Quizzes.errors");
  const quizzes = useQuizList(workspaceId);

  if (quizzes.isPending) {
    return <QuizListSkeleton className={className} />;
  }
  if (quizzes.data === undefined) {
    return (
      <div className={cn("flex flex-col items-start gap-4", className)}>
        <p role="alert" className="text-ink-soft text-sm">
          {quizErrorMessage(quizzes.error, "loadQuizzes", tErrors)}
        </p>
        <Button
          variant="secondary"
          size="sm"
          isLoading={quizzes.isFetching}
          onClick={() => void quizzes.refetch()}
        >
          {t("retry")}
        </Button>
      </div>
    );
  }
  if (quizzes.data.length === 0) {
    if (hideWhenEmpty && !isFiltered) {
      return null;
    }
    return (
      <p className={cn("text-ink-soft text-sm", className)}>
        {isFiltered ? t("emptyFiltered") : t("empty")}
      </p>
    );
  }

  return (
    <QuizRows
      quizzes={quizzes.data}
      focusAfterDelete={focusAfterDelete}
      hasMore={quizzes.hasNextPage}
      isLoadingMore={quizzes.isFetchingNextPage}
      loadMoreError={
        quizzes.isFetchNextPageError
          ? quizErrorMessage(quizzes.error, "loadMoreQuizzes", tErrors)
          : null
      }
      onLoadMore={() => void quizzes.fetchNextPage()}
      className={className}
    />
  );
}

interface QuizRowsProps {
  quizzes: QuizSummaryOut[];
  focusAfterDelete: RefObject<HTMLElement | null>;
  hasMore: boolean;
  isLoadingMore: boolean;
  loadMoreError: string | null;
  onLoadMore: () => void;
  className?: string;
}

function QuizRows({
  quizzes,
  focusAfterDelete,
  hasMore,
  isLoadingMore,
  loadMoreError,
  onLoadMore,
  className,
}: QuizRowsProps) {
  const t = useTranslations("Quizzes.list");
  const listRef = useRef<HTMLUListElement>(null);
  const firstNewRowRef = useRef<number | null>(null);

  useEffect(() => {
    const index = firstNewRowRef.current;
    if (index === null || quizzes.length <= index) {
      return;
    }
    firstNewRowRef.current = null;
    listRef.current?.children[index]?.querySelector("a")?.focus();
  }, [quizzes.length]);

  function showMore() {
    if (isLoadingMore) {
      return;
    }
    firstNewRowRef.current = quizzes.length;
    onLoadMore();
  }

  return (
    <IndexCard className={cn("overflow-hidden", className)}>
      <ul ref={listRef} aria-label={t("label")} className="divide-rule divide-y">
        {quizzes.map((quiz) => (
          <QuizRow key={quiz.id} quiz={quiz} focusAfterDelete={focusAfterDelete} />
        ))}
      </ul>
      {hasMore ? (
        <div className="border-rule flex flex-wrap items-center gap-x-4 gap-y-2 border-t px-5 py-3 sm:px-6">
          <Button variant="secondary" size="sm" isLoading={isLoadingMore} onClick={showMore}>
            {t("showMore")}
          </Button>
          {loadMoreError ? (
            <p role="alert" className="text-margin text-sm">
              {loadMoreError}
            </p>
          ) : null}
        </div>
      ) : null}
    </IndexCard>
  );
}

function QuizRow({
  quiz,
  focusAfterDelete,
}: {
  quiz: QuizSummaryOut;
  focusAfterDelete: RefObject<HTMLElement | null>;
}) {
  const t = useTranslations("Quizzes");
  const tErrors = useTranslations("Quizzes.errors");
  const locale = useLocale();
  const deletion = useDeleteQuiz(quiz.id);
  const latest = quiz.latest_attempt;

  return (
    <li className="hover:bg-paper relative px-5 py-4 pr-14 transition-colors sm:px-6 sm:pr-16">
      <div className="min-w-0">
        <Link
          href={`/quizzes/${quiz.id}`}
          className="font-display text-ink focus-visible:after:outline-pen block text-lg font-semibold break-words after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-solid"
        >
          {quiz.title}
        </Link>
        <p className="text-ink-soft mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs sm:text-sm">
          <span className="min-w-0 break-words">{quiz.workspace_name}</span>
          <span>{t(`form.difficulties.${quiz.difficulty}`)}</span>
          <span>{t("list.questionCount", { count: quiz.question_count })}</span>
          <span>{t("list.attemptCount", { count: quiz.attempt_count })}</span>
          {latest !== null ? (
            latest.status === "completed" && latest.score_percent !== null ? (
              <span className="text-ink font-medium">
                {t("list.latestScore", { percent: latest.score_percent })}
              </span>
            ) : (
              <span className="text-pen font-medium">{t("list.inProgress")}</span>
            )
          ) : null}
          {quiz.document_ids !== null ? (
            <span>{t("list.scopeCount", { count: quiz.document_ids.length })}</span>
          ) : null}
          <time dateTime={quiz.updated_at}>{formatQuizDate(quiz.updated_at, locale)}</time>
        </p>
      </div>
      <AlertDialog
        trigger={
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("list.deleteLabel", { title: quiz.title })}
            className="absolute top-2.5 right-2 sm:right-3"
          >
            <TrashIcon aria-hidden />
          </Button>
        }
        title={t("deleteDialog.title")}
        description={t("deleteDialog.description", { title: quiz.title })}
        confirmLabel={t("deleteDialog.confirm")}
        onConfirm={() => deletion.mutateAsync()}
        errorMessage={(error) => quizErrorMessage(error, "deleteQuiz", tErrors)}
        focusAfterConfirm={focusAfterDelete}
      />
    </li>
  );
}

function QuizListSkeleton({ className }: { className?: string }) {
  const t = useTranslations("Quizzes.list");
  return (
    <IndexCard aria-busy="true" className={className}>
      <span className="sr-only">{t("loading")}</span>
      <div aria-hidden className="divide-rule divide-y">
        {Array.from({ length: SKELETON_ROWS }, (_, index) => (
          <div key={index} className="px-5 py-4 sm:px-6">
            <div className="bg-ink/10 h-5 w-1/2 rounded motion-safe:animate-pulse" />
            <div className="bg-ink/10 mt-2.5 h-4 w-2/3 rounded motion-safe:animate-pulse" />
          </div>
        ))}
      </div>
    </IndexCard>
  );
}
