import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { QuizDetailView } from "@/features/quizzes/quiz-detail-view";
import { attemptParamFrom } from "@/features/quizzes/url-params";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

// A static title: the server never sees the session, so it cannot know the quiz's title.
export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("Quizzes.detail");
  return { title: t("metaTitle") };
}

/**
 * `/quizzes/[id]` opens a quiz for taking, resuming, or viewing results; `?attempt=<id>`
 * targets a specific attempt.
 */
export default async function QuizDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: SearchParams;
}) {
  const { id } = await params;
  const { attempt } = await searchParams;
  return <QuizDetailView id={id} attemptParam={attemptParamFrom(attempt)} />;
}
