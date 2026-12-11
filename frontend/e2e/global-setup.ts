import { request } from "@playwright/test";

import { baseURL } from "../playwright.config";

const WARMUP_TIMEOUT_MS = 30_000;
// Without this hint the proxy redirects the signed-in pages to /login and they never compile.
const SESSION_HINT_COOKIE = "recall_csrf=warm-up";
// Any id compiles the workspace, document, and quiz pages; the browser fetches their data itself.
const ANY_WORKSPACE_PATH = "/workspaces/00000000-0000-4000-8000-000000000000";
const ANY_DOCUMENT_PATH = "/documents/00000000-0000-4000-8000-000000000000";
const ANY_QUIZ_PATH = "/quizzes/00000000-0000-4000-8000-000000000000";

// next dev compiles each page on first request; with several workers hitting a cold
// server in parallel, the slowest compile can exceed a test's timeout. Requesting every
// page once here, before any test runs, avoids that.
export default async function globalSetup(): Promise<void> {
  const context = await request.newContext({ baseURL, timeout: WARMUP_TIMEOUT_MS });
  await context.get("/");
  await context.get("/status");
  await context.get("/login");
  await context.get("/register");
  await context.get("/dashboard", { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get("/workspaces", { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get(ANY_WORKSPACE_PATH, { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get(ANY_DOCUMENT_PATH, { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get("/chat", { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get("/quizzes", { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.get(ANY_QUIZ_PATH, { headers: { cookie: SESSION_HINT_COOKIE } });
  await context.dispose();
}
