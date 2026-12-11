import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { QuizzesView } from "@/features/quizzes/quizzes-view";
import { workspaceParamFrom } from "@/features/quizzes/url-params";

type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("Quizzes");
  return { title: t("metaTitle") };
}

/**
 * `/quizzes` shows the quiz generator and quiz list; `?workspace=<id>` pre-selects a workspace
 * for generating a new quiz.
 */
export default async function QuizzesPage({ searchParams }: { searchParams: SearchParams }) {
  const { workspace } = await searchParams;
  const initialWorkspaceId = workspaceParamFrom(workspace);
  return <QuizzesView key={initialWorkspaceId ?? "all"} initialWorkspaceId={initialWorkspaceId} />;
}
