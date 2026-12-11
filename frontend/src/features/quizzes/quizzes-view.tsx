"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { IndexCard } from "@/components/ui/index-card";
import { workspaceErrorMessage } from "@/features/workspaces/error-message";
import { useWorkspace, useWorkspaceList } from "@/features/workspaces/hooks";
import { useFocusOnArrival } from "@/lib/use-focus-on-arrival";

import { useQuizList } from "./hooks";
import { NewQuizForm } from "./new-quiz-form";
import { QuizList } from "./quiz-list";

interface QuizzesViewProps {
  initialWorkspaceId: string | null;
}

/**
 * The `/quizzes` index page. Handles loading, error, empty-workspace state, quiz generation form,
 * workspace filter, and paginated quiz list.
 */
export function QuizzesView({ initialWorkspaceId }: QuizzesViewProps) {
  const t = useTranslations("Quizzes");
  const tWorkspaceErrors = useTranslations("Workspaces.errors");
  const workspaces = useWorkspaceList();
  const [filterWorkspaceId, setFilterWorkspaceId] = useState<string | null>(null);
  const [isFormOpen, setIsFormOpen] = useState(initialWorkspaceId !== null);
  const filterId = useId();
  const returnFocusRef = useRef(false);
  const headingRef = useRef<HTMLHeadingElement>(null);

  const needsInitialWorkspace =
    initialWorkspaceId !== null &&
    workspaces.data !== undefined &&
    workspaces.data.length > 0 &&
    !workspaces.data.some((workspace) => workspace.id === initialWorkspaceId);
  const initialWorkspace = useWorkspace(initialWorkspaceId ?? "", {
    enabled: needsInitialWorkspace,
  });
  const availableWorkspaces =
    workspaces.data === undefined
      ? undefined
      : needsInitialWorkspace && initialWorkspace.data !== undefined
        ? [initialWorkspace.data, ...workspaces.data]
        : workspaces.data;

  const isLoadingWorkspaces =
    workspaces.isPending || (needsInitialWorkspace && initialWorkspace.isPending);
  const hasWorkspaces = availableWorkspaces !== undefined && availableWorkspaces.length > 0;
  const activeFilterWorkspaceId =
    filterWorkspaceId !== null && availableWorkspaces?.some((w) => w.id === filterWorkspaceId)
      ? filterWorkspaceId
      : null;

  const quizzes = useQuizList(activeFilterWorkspaceId, { enabled: hasWorkspaces });
  const focusHeadingOnArrival = useFocusOnArrival(
    !isLoadingWorkspaces && availableWorkspaces !== undefined,
    headingRef,
  );

  const isUnfilteredEmpty =
    hasWorkspaces && activeFilterWorkspaceId === null && quizzes.data?.length === 0;
  const showForm = hasWorkspaces && (isFormOpen || isUnfilteredEmpty);

  function closeForm() {
    returnFocusRef.current = true;
    setIsFormOpen(false);
  }

  function takeReturningFocus(button: HTMLButtonElement | null) {
    if (button && returnFocusRef.current) {
      returnFocusRef.current = false;
      button.focus();
    }
  }

  function retryWorkspaces() {
    focusHeadingOnArrival();
    void workspaces.refetch();
  }

  return (
    <div className="notebook-row">
      <p className="margin-note">{t("marginNote")}</p>
      <div className="max-w-3xl">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
          <h1 ref={headingRef} tabIndex={-1} className="font-display text-title font-semibold">
            {t("title")}
          </h1>
          {hasWorkspaces &&
          !showForm &&
          !(activeFilterWorkspaceId === null && quizzes.isPending) ? (
            <Button ref={takeReturningFocus} variant="primary" onClick={() => setIsFormOpen(true)}>
              {t("newQuiz")}
            </Button>
          ) : null}
        </div>

        {isLoadingWorkspaces ? (
          <IndexCard aria-busy="true" className="mt-8 p-6">
            <span className="sr-only">{t("list.loading")}</span>
            <div aria-hidden className="space-y-3">
              <div className="bg-ink/10 h-5 w-1/2 rounded motion-safe:animate-pulse" />
              <div className="bg-ink/10 h-4 w-2/3 rounded motion-safe:animate-pulse" />
            </div>
          </IndexCard>
        ) : availableWorkspaces === undefined ? (
          <div className="mt-8 flex flex-col items-start gap-4">
            <p role="alert" className="text-ink-soft text-sm">
              {workspaceErrorMessage(workspaces.error, "load", tWorkspaceErrors)}
            </p>
            <Button variant="secondary" isLoading={workspaces.isFetching} onClick={retryWorkspaces}>
              {t("list.retry")}
            </Button>
          </div>
        ) : availableWorkspaces.length === 0 ? (
          <div className="mt-6">
            <h2 className="font-display text-xl font-semibold">{t("emptyWorkspaces.title")}</h2>
            <p className="text-ink-soft mt-3 max-w-[58ch] text-base leading-7">
              {t("emptyWorkspaces.lead")}
            </p>
            <Button asChild variant="primary" className="mt-6">
              <Link href="/workspaces?new=1">{t("emptyWorkspaces.action")}</Link>
            </Button>
          </div>
        ) : (
          <>
            {showForm ? (
              <NewQuizForm
                workspaces={availableWorkspaces}
                initialWorkspaceId={initialWorkspaceId}
                autoFocus={isFormOpen && !isUnfilteredEmpty}
                onCancel={isUnfilteredEmpty ? undefined : closeForm}
                className="mt-8"
              />
            ) : null}

            {availableWorkspaces.length > 1 &&
            (activeFilterWorkspaceId !== null || !isUnfilteredEmpty) ? (
              <div className="mt-8 flex flex-wrap items-center gap-3">
                <label htmlFor={filterId} className="text-ink-soft text-sm font-medium">
                  {t("filter.label")}
                </label>
                <select
                  id={filterId}
                  value={activeFilterWorkspaceId ?? ""}
                  onChange={(event) =>
                    setFilterWorkspaceId(event.target.value === "" ? null : event.target.value)
                  }
                  className="border-rule-strong bg-sheet text-ink focus-visible:outline-pen rounded-control h-9 border px-3 text-sm focus-visible:outline-2 focus-visible:outline-offset-2"
                >
                  <option value="">{t("filter.all")}</option>
                  {availableWorkspaces.map((workspace) => (
                    <option key={workspace.id} value={workspace.id}>
                      {workspace.name}
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            <QuizList
              workspaceId={activeFilterWorkspaceId}
              focusAfterDelete={headingRef}
              isFiltered={activeFilterWorkspaceId !== null}
              hideWhenEmpty={showForm}
              className="mt-6"
            />
          </>
        )}
      </div>
    </div>
  );
}
