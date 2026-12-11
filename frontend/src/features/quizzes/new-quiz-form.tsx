"use client";

import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useId, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { IndexCard, IndexCardBody, IndexCardHeader } from "@/components/ui/index-card";
import { Input } from "@/components/ui/input";
import { useMeta } from "@/features/meta/hooks";
import type { QuizDifficultyFilter, WorkspaceOut } from "@/lib/api/types";

import { quizErrorMessage } from "./error-message";
import { useCreateQuiz } from "./hooks";
import { QuizScopePicker, type ScopeMode } from "./quiz-scope-picker";

const DEFAULT_MIN_QUESTIONS = 1;
const DEFAULT_MAX_QUESTIONS = 20;
const DEFAULT_QUESTION_COUNT = 5;
const DEFAULT_MAX_SCOPE_DOCUMENTS = 50;
const DEFAULT_MAX_TOPIC_CHARS = 120;
const DEFAULT_MAX_TITLE_CHARS = 200;

const DIFFICULTIES: readonly QuizDifficultyFilter[] = ["mixed", "easy", "medium", "hard"];

interface NewQuizFormProps {
  workspaces: WorkspaceOut[];
  initialWorkspaceId: string | null;
  autoFocus?: boolean;
  onCancel?: () => void;
  className?: string;
}

/**
 * Generates a new multiple-choice quiz from one workspace (optionally scoped to selected ready
 * documents, topic, question count, difficulty, and custom title) and navigates to it.
 */
export function NewQuizForm({
  workspaces,
  initialWorkspaceId,
  autoFocus = false,
  onCancel,
  className,
}: NewQuizFormProps) {
  const t = useTranslations("Quizzes.form");
  const tErrors = useTranslations("Quizzes.errors");
  const router = useRouter();
  const headingId = useId();
  const meta = useMeta().data;
  const createQuiz = useCreateQuiz();

  const minQuestions = meta?.quiz.min_questions ?? DEFAULT_MIN_QUESTIONS;
  const maxQuestions = meta?.quiz.max_questions ?? DEFAULT_MAX_QUESTIONS;
  const defaultQuestions = meta?.quiz.default_questions ?? DEFAULT_QUESTION_COUNT;
  const maxScopeDocuments = meta?.quiz.max_scope_documents ?? DEFAULT_MAX_SCOPE_DOCUMENTS;
  const maxTopicChars = meta?.quiz.max_topic_chars ?? DEFAULT_MAX_TOPIC_CHARS;
  const maxTitleChars = meta?.quiz.max_title_chars ?? DEFAULT_MAX_TITLE_CHARS;

  const [chosenWorkspaceId, setChosenWorkspaceId] = useState<string | null>(initialWorkspaceId);
  const [scopeMode, setScopeMode] = useState<ScopeMode>("all");
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [topic, setTopic] = useState("");
  const [questionCountInput, setQuestionCountInput] = useState<string | null>(null);
  const [difficulty, setDifficulty] = useState<QuizDifficultyFilter>("mixed");
  const [title, setTitle] = useState("");
  const [scopeValidationError, setScopeValidationError] = useState<string | null>(null);
  const [questionCountError, setQuestionCountError] = useState<string | null>(null);

  const fallbackWorkspaceId =
    (initialWorkspaceId !== null && workspaces.some((w) => w.id === initialWorkspaceId)
      ? initialWorkspaceId
      : workspaces[0]?.id) ?? "";
  const selectedWorkspaceId =
    chosenWorkspaceId !== null && workspaces.some((w) => w.id === chosenWorkspaceId)
      ? chosenWorkspaceId
      : fallbackWorkspaceId;

  const displayedQuestionCount = questionCountInput ?? String(defaultQuestions);
  const isSubmitting = createQuiz.isPending || createQuiz.isSuccess;

  function handleWorkspaceChange(nextWorkspaceId: string) {
    setChosenWorkspaceId(nextWorkspaceId);
    setScopeMode("all");
    setSelectedDocIds([]);
    setScopeValidationError(null);
    createQuiz.reset();
  }

  function handleScopeModeChange(nextMode: ScopeMode) {
    setScopeMode(nextMode);
    setScopeValidationError(null);
    createQuiz.reset();
  }

  function handleSelectedIdsChange(nextIds: string[]) {
    setSelectedDocIds(nextIds);
    setScopeValidationError(null);
    createQuiz.reset();
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting || selectedWorkspaceId === "") {
      return;
    }

    let valid = true;
    if (scopeMode === "selected" && selectedDocIds.length === 0) {
      setScopeValidationError(t("scopeSelectionRequired"));
      valid = false;
    } else {
      setScopeValidationError(null);
    }

    const trimmedCount = displayedQuestionCount.trim();
    const parsedCount = /^\d+$/.test(trimmedCount) ? Number(trimmedCount) : Number.NaN;
    if (
      !Number.isInteger(parsedCount) ||
      parsedCount < minQuestions ||
      parsedCount > maxQuestions
    ) {
      setQuestionCountError(t("questionCountInvalid", { min: minQuestions, max: maxQuestions }));
      valid = false;
    } else {
      setQuestionCountError(null);
    }

    if (!valid) {
      return;
    }

    const cleanedTopic = topic.trim().toWellFormed();
    const cleanedTitle = title.trim().toWellFormed();

    createQuiz.mutate(
      {
        workspace_id: selectedWorkspaceId,
        document_ids: scopeMode === "all" ? null : selectedDocIds,
        topic: cleanedTopic === "" ? null : cleanedTopic,
        question_count: parsedCount,
        difficulty,
        title: cleanedTitle === "" ? null : cleanedTitle,
      },
      {
        onSuccess: (created) => {
          router.push(`/quizzes/${created.id}`);
        },
      },
    );
  }

  return (
    <IndexCard className={className}>
      <IndexCardHeader>
        <h2 id={headingId} className="font-display text-xl font-semibold">
          {t("title")}
        </h2>
      </IndexCardHeader>
      <IndexCardBody
        as="form"
        aria-labelledby={headingId}
        onSubmit={handleSubmit}
        noValidate
        className="flex flex-col gap-5"
      >
        <Field label={t("workspaceLabel")}>
          <select
            value={selectedWorkspaceId}
            onChange={(event) => handleWorkspaceChange(event.target.value)}
            autoFocus={autoFocus}
            className="border-rule-strong bg-sheet text-ink focus-visible:outline-pen rounded-control h-10 w-full border px-3 text-sm focus-visible:outline-2 focus-visible:outline-offset-2"
          >
            {workspaces.map((workspace) => (
              <option key={workspace.id} value={workspace.id}>
                {workspace.name}
              </option>
            ))}
          </select>
        </Field>

        {selectedWorkspaceId !== "" ? (
          <QuizScopePicker
            workspaceId={selectedWorkspaceId}
            scopeMode={scopeMode}
            onScopeModeChange={handleScopeModeChange}
            selectedIds={selectedDocIds}
            onSelectedIdsChange={handleSelectedIdsChange}
            maxScopeDocuments={maxScopeDocuments}
            validationError={scopeValidationError}
          />
        ) : null}

        <Field label={t("topicLabel")} hint={t("topicHint")}>
          <Input
            value={topic}
            onChange={(event) => {
              setTopic(event.target.value);
              if (createQuiz.error) {
                createQuiz.reset();
              }
            }}
            placeholder={t("topicPlaceholder")}
            maxLength={maxTopicChars}
          />
        </Field>

        <div className="grid gap-5 sm:grid-cols-2">
          <Field
            label={t("questionCountLabel")}
            hint={t("questionCountHint", { min: minQuestions, max: maxQuestions })}
            error={questionCountError ?? undefined}
          >
            <Input
              type="number"
              inputMode="numeric"
              min={minQuestions}
              max={maxQuestions}
              step={1}
              value={displayedQuestionCount}
              onChange={(event) => {
                setQuestionCountInput(event.target.value);
                setQuestionCountError(null);
                if (createQuiz.error) {
                  createQuiz.reset();
                }
              }}
            />
          </Field>

          <Field label={t("difficultyLabel")}>
            <select
              value={difficulty}
              onChange={(event) => {
                setDifficulty(event.target.value as QuizDifficultyFilter);
                if (createQuiz.error) {
                  createQuiz.reset();
                }
              }}
              className="border-rule-strong bg-sheet text-ink focus-visible:outline-pen rounded-control h-10 w-full border px-3 text-sm focus-visible:outline-2 focus-visible:outline-offset-2"
            >
              {DIFFICULTIES.map((level) => (
                <option key={level} value={level}>
                  {t(`difficulties.${level}`)}
                </option>
              ))}
            </select>
          </Field>
        </div>

        <Field label={t("titleLabel")} hint={t("titleHint")}>
          <Input
            value={title}
            onChange={(event) => {
              setTitle(event.target.value);
              if (createQuiz.error) {
                createQuiz.reset();
              }
            }}
            placeholder={t("titlePlaceholder")}
            maxLength={maxTitleChars}
          />
        </Field>

        {createQuiz.error ? (
          <p role="alert" className="text-margin text-sm">
            {quizErrorMessage(createQuiz.error, "createQuiz", tErrors)}
          </p>
        ) : null}

        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" variant="primary" isLoading={isSubmitting}>
            {t("submit")}
          </Button>
          {onCancel ? (
            <Button variant="ghost" onClick={onCancel}>
              {t("cancel")}
            </Button>
          ) : null}
        </div>
      </IndexCardBody>
    </IndexCard>
  );
}
