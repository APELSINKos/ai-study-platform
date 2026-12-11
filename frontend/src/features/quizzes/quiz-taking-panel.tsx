"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { IndexCard } from "@/components/ui/index-card";
import type { QuizAttemptDetailOut, QuizDetailOut } from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { quizErrorMessage, type QuizAction } from "./error-message";
import { useSaveQuizAnswer, useStartQuizAttempt, useSubmitQuizAttempt } from "./hooks";

const OPTION_LETTERS = ["A", "B", "C", "D"] as const;

function buildAnswerMap(attempt: QuizAttemptDetailOut | null): Record<string, number> {
  if (attempt === null) {
    return {};
  }
  const map: Record<string, number> = {};
  for (const answer of attempt.answers) {
    map[answer.question_id] = answer.selected_answer;
  }
  return map;
}

interface QuizTakingPanelProps {
  quiz: QuizDetailOut;
  attempt: QuizAttemptDetailOut | null;
  className?: string;
}

/**
 * Interactive quiz-taking view. Lazily creates an attempt on the first answer selection,
 * coalescing rapid clicks onto a single `POST .../attempts` promise and serializing
 * `PUT .../answers/{question_id}` saves so reload mid-attempt preserves every choice.
 */
export function QuizTakingPanel({ quiz, attempt, className }: QuizTakingPanelProps) {
  const t = useTranslations("Quizzes.detail");
  const tForm = useTranslations("Quizzes.form");
  const tErrors = useTranslations("Quizzes.errors");

  const startAttempt = useStartQuizAttempt(quiz.id);
  const saveAnswer = useSaveQuizAnswer(quiz.id);
  const submitAttempt = useSubmitQuizAttempt(quiz.id);

  const [localAnswers, setLocalAnswers] = useState<Record<string, number>>({});
  const [incompleteError, setIncompleteError] = useState(false);
  const [actionError, setActionError] = useState<{ action: QuizAction; error: unknown } | null>(
    null,
  );
  const [isPreparingSubmit, setIsPreparingSubmit] = useState(false);

  const activeAttemptIdRef = useRef<string | null>(attempt?.id ?? null);
  const propAttemptIdRef = useRef<string | null>(attempt?.id ?? null);
  const pendingAttemptPromiseRef = useRef<Promise<string> | null>(null);
  const saveChainRef = useRef<Promise<void>>(Promise.resolve());
  const questionSaveGenRef = useRef<Record<string, number>>({});
  const unsavedQuestionIdsRef = useRef<Set<string>>(new Set());
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    propAttemptIdRef.current = attempt?.id ?? null;
  }, [attempt?.id]);

  const mergedAnswers: Record<string, number> = {
    ...buildAnswerMap(attempt),
    ...localAnswers,
  };
  const totalQuestions = quiz.questions.length;
  const answeredCount = quiz.questions.filter((q) => mergedAnswers[q.id] !== undefined).length;
  const isSubmitting = isPreparingSubmit || submitAttempt.isPending;

  function ensureAttemptId(): Promise<string> {
    const knownId = propAttemptIdRef.current ?? activeAttemptIdRef.current;
    if (knownId !== null) {
      return Promise.resolve(knownId);
    }
    if (pendingAttemptPromiseRef.current !== null) {
      return pendingAttemptPromiseRef.current;
    }
    const promise = startAttempt
      .mutateAsync()
      .then((created) => {
        activeAttemptIdRef.current = created.id;
        return created.id;
      })
      .finally(() => {
        pendingAttemptPromiseRef.current = null;
      });
    pendingAttemptPromiseRef.current = promise;
    return promise;
  }

  function handleSelectOption(questionId: string, optionIndex: number) {
    if (isSubmitting) {
      return;
    }
    setLocalAnswers((prev) => ({ ...prev, [questionId]: optionIndex }));
    setIncompleteError(false);
    setActionError(null);
    unsavedQuestionIdsRef.current.add(questionId);
    const questionGen = (questionSaveGenRef.current[questionId] ?? 0) + 1;
    questionSaveGenRef.current[questionId] = questionGen;
    let stepAction: QuizAction = "startAttempt";

    saveChainRef.current = saveChainRef.current
      .catch(() => undefined)
      .then(async () => {
        const targetAttemptId = await ensureAttemptId();
        stepAction = "saveAnswer";
        await saveAnswer.mutateAsync({
          attemptId: targetAttemptId,
          questionId,
          selectedAnswer: optionIndex,
        });
        if (questionSaveGenRef.current[questionId] === questionGen) {
          unsavedQuestionIdsRef.current.delete(questionId);
          if (mountedRef.current && unsavedQuestionIdsRef.current.size === 0) {
            setActionError(null);
          }
        }
      })
      .catch((error: unknown) => {
        if (mountedRef.current && questionSaveGenRef.current[questionId] === questionGen) {
          setActionError({ action: stepAction, error });
        }
      });
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }
    if (answeredCount < totalQuestions) {
      setIncompleteError(true);
      setActionError(null);
      return;
    }

    setIncompleteError(false);
    setActionError(null);
    setIsPreparingSubmit(true);

    let stepAction: QuizAction = "startAttempt";
    try {
      await saveChainRef.current.catch(() => undefined);
      let targetAttemptId = activeAttemptIdRef.current ?? attempt?.id ?? null;
      if (targetAttemptId === null) {
        targetAttemptId = await ensureAttemptId();
      }
      stepAction = "submitAttempt";
      const needsBatchAnswers = unsavedQuestionIdsRef.current.size > 0;
      const payload = needsBatchAnswers
        ? {
            answers: quiz.questions.flatMap((question) => {
              const selected = mergedAnswers[question.id];
              return selected === undefined
                ? []
                : [{ question_id: question.id, selected_answer: selected }];
            }),
          }
        : undefined;
      await submitAttempt.mutateAsync({ attemptId: targetAttemptId, payload });
      unsavedQuestionIdsRef.current.clear();
    } catch (error) {
      if (mountedRef.current) {
        setActionError({ action: stepAction, error });
      }
    } finally {
      if (mountedRef.current) {
        setIsPreparingSubmit(false);
      }
    }
  }

  return (
    <form onSubmit={handleSubmit} className={cn("flex flex-col gap-6", className)}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status" className="text-ink-soft text-sm font-medium">
          {t("taking.answeredCount", { answered: answeredCount, total: totalQuestions })}
        </p>
        {saveAnswer.isPending || startAttempt.isPending ? (
          <span className="text-ink-soft text-xs">{t("taking.saving")}</span>
        ) : null}
      </div>

      <ol className="flex flex-col gap-5">
        {quiz.questions.map((question) => {
          const selected = mergedAnswers[question.id];
          return (
            <li key={question.id}>
              <IndexCard className="p-5 sm:p-6">
                <fieldset className="flex min-w-0 flex-col gap-4">
                  <legend className="font-display text-ink w-full text-lg leading-snug font-semibold break-words">
                    {t("taking.questionLegend", {
                      position: question.position,
                      question: question.question,
                    })}
                  </legend>
                  <div className="text-ink-soft flex flex-wrap gap-x-3 gap-y-1 text-xs">
                    <span className="max-w-full min-w-0 break-words">{question.topic}</span>
                    <span>{tForm(`difficulties.${question.difficulty}`)}</span>
                  </div>
                  <div className="flex flex-col gap-2.5">
                    {question.options.map((option, optionIndex) => {
                      const letter = OPTION_LETTERS[optionIndex] ?? String(optionIndex + 1);
                      const isChecked = selected === optionIndex;
                      return (
                        <label
                          key={optionIndex}
                          className={cn(
                            "flex cursor-pointer items-start gap-3 rounded-md border px-3.5 py-3 text-sm transition-colors",
                            isChecked
                              ? "border-pen bg-paper text-ink"
                              : "border-rule bg-sheet text-ink hover:bg-paper/60",
                          )}
                        >
                          <input
                            type="radio"
                            name={question.id}
                            value={optionIndex}
                            checked={isChecked}
                            disabled={isSubmitting}
                            onChange={() => handleSelectOption(question.id, optionIndex)}
                            className="accent-pen focus-visible:outline-pen mt-0.5 size-4 shrink-0 focus-visible:outline-2 focus-visible:outline-offset-2"
                          />
                          <span className="text-ink-soft font-mono text-xs font-semibold">
                            {letter}.
                          </span>
                          <span className="max-w-full min-w-0 break-words">{option}</span>
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              </IndexCard>
            </li>
          );
        })}
      </ol>

      {incompleteError ? (
        <p role="alert" className="text-margin text-sm">
          {t("taking.incompleteAlert")}
        </p>
      ) : null}

      {actionError !== null ? (
        <p role="alert" className="text-margin text-sm">
          {quizErrorMessage(actionError.error, actionError.action, tErrors)}
        </p>
      ) : null}

      <div className="flex items-center justify-end">
        <Button type="submit" variant="primary" isLoading={isSubmitting}>
          {t("taking.submit")}
        </Button>
      </div>
    </form>
  );
}
