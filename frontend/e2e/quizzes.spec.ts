import { expect, test, type Page } from "@playwright/test";

import { newAccount, registerThroughUi } from "./account";

// The worker needs well under a second for these files; the list asks again every 2 s.
const PROCESSING_TIMEOUT_MS = 20_000;
const QUESTION_COUNT = 4;
const BUILT_IN_MODEL = /^mock-/;
const CSRF_COOKIE = "recall_csrf";
const CSRF_HEADER = "X-CSRF-Token";
const WORKSPACE_URL = /\/workspaces\/[0-9a-f-]{36}$/;
const QUIZ_URL = /\/quizzes\/[0-9a-f-]{36}$/;

const ACCOUNT = newAccount("quiz", "E2E Quiz Learner");
const WORKSPACE_NAME = "Retrieval practice";
const QUIZ_TOPIC = "Memory recall";

const NOTES = {
  filename: "memory-retrieval.md",
  title: "Memory retrieval and recall",
  sections: [
    {
      heading: "Forgetting curve",
      body: "Without review, memory recall drops sharply within the first few days after a lecture.",
    },
    {
      heading: "Spaced repetition",
      body: "Spaced repetition slows memory decay by scheduling each recall review just before forgetting.",
    },
    {
      heading: "Testing effect",
      body: "Active recall practice strengthens memory traces more effectively than passive rereading.",
    },
    {
      heading: "Interleaved practice",
      body: "Mixing related topics during recall sessions improves discrimination between similar concepts.",
    },
  ],
};

interface UploadFile {
  name: string;
  mimeType: string;
  buffer: Buffer;
}

function notesFile(): UploadFile {
  const lines = [`# ${NOTES.title}`];
  for (const section of NOTES.sections) {
    lines.push(`## ${section.heading}`, section.body);
  }
  return {
    name: NOTES.filename,
    mimeType: "text/markdown",
    buffer: Buffer.from(`${lines.join("\n\n")}\n`),
  };
}

async function chooseFiles(page: Page, files: UploadFile[]): Promise<void> {
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Upload files" }).click();
  await (await chooser).setFiles(files);
}

function questionGroup(page: Page, position: number) {
  return page.getByRole("group", { name: new RegExp(`^Question ${position}:`) });
}

async function selectQuestionOption(
  page: Page,
  quizId: string,
  position: number,
  optionIndex: number,
): Promise<void> {
  const saveResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "PUT" &&
      new RegExp(`/api/v1/quizzes/${quizId}/attempts/[^/]+/answers/[^/]+$`).test(
        new URL(response.url()).pathname,
      ),
  );
  await questionGroup(page, position).getByRole("radio").nth(optionIndex).check();
  expect((await saveResponse).status()).toBe(200);
}

/** Deletes a workspace the way the web app does, and fails when the workspace is left behind. */
async function deleteWorkspace(page: Page, id: string): Promise<void> {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((cookie) => cookie.name === CSRF_COOKIE);
  if (csrf === undefined) {
    throw new Error(`Workspace ${id} is left behind: the session has no ${CSRF_COOKIE} cookie.`);
  }
  const response = await page.request.delete(`/api/v1/workspaces/${id}`, {
    headers: { [CSRF_HEADER]: csrf.value },
  });
  expect(response.status(), `Workspace ${id} is left behind`).toBe(204);
}

// Registration is rate-limited per IP, so this suite registers one account and walks one
// workspace through quiz generation, mid-attempt reload resume, grading, retake, history, and delete.
test.describe.serial("quizzes generation, taking, results and history", () => {
  let page: Page;
  let hasPage = false;
  let workspaceId: string | null = null;
  let quizId: string | null = null;
  let firstAttemptId: string | null = null;

  test.beforeAll(async ({ browser }) => {
    page = await browser.newPage();
    hasPage = true;
  });

  test.afterAll(async () => {
    if (!hasPage) {
      return;
    }
    try {
      if (workspaceId !== null) {
        await deleteWorkspace(page, workspaceId);
      }
    } finally {
      await page.close();
    }
  });

  test("runs against the built-in offline models and exposes quiz bounds", async () => {
    const response = await page.request.get("/api/v1/meta");
    expect(response.ok()).toBe(true);
    const meta: unknown = await response.json();

    expect(meta, "Run the stack without OPENAI_API_KEY and EMBEDDING_API_KEY").toMatchObject({
      ai: {
        mode: "offline",
        chat_model: expect.stringMatching(BUILT_IN_MODEL),
        embedding_model: expect.stringMatching(BUILT_IN_MODEL),
      },
      quiz: {
        min_questions: 1,
        max_questions: 20,
        default_questions: 5,
      },
    });
  });

  test("registers, creates a workspace and uploads notes until ready", async () => {
    await registerThroughUi(page, ACCOUNT);

    await page.getByRole("link", { name: "New workspace" }).click();
    await page.getByLabel("Name").fill(WORKSPACE_NAME);
    await page.getByRole("button", { name: "Create workspace" }).click();

    await expect(page).toHaveURL(WORKSPACE_URL);
    workspaceId = new URL(page.url()).pathname.split("/").pop() ?? null;
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(WORKSPACE_NAME);

    await chooseFiles(page, [notesFile()]);
    await expect(page.getByText("The file is ready.")).toBeVisible({
      timeout: PROCESSING_TIMEOUT_MS,
    });
    await expect(
      page
        .getByRole("list", { name: "Documents in this workspace" })
        .getByRole("listitem")
        .filter({ hasText: NOTES.title }),
    ).toContainText("Ready");
  });

  test("opens Quizzes from the workspace and generates a quiz", async () => {
    await page.getByRole("main").getByRole("link", { name: "Quizzes", exact: true }).click();

    await expect(page).toHaveURL(new RegExp(`/quizzes\\?workspace=${workspaceId}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Quizzes");

    await page.getByLabel("Topic").fill(QUIZ_TOPIC);
    await page.getByLabel("Questions").fill(String(QUESTION_COUNT));
    await page.getByLabel("Difficulty").selectOption("mixed");
    await page.getByRole("button", { name: "Generate quiz" }).click();

    await expect(page).toHaveURL(QUIZ_URL);
    quizId = new URL(page.url()).pathname.split("/").pop() ?? null;

    await expect(page.getByRole("heading", { level: 1 })).toContainText(QUIZ_TOPIC);
    await expect(page.getByText("Offline generation")).toBeVisible();
    await expect(page.getByText(`${QUESTION_COUNT} questions`)).toBeVisible();
    await expect(page.getByRole("status")).toHaveText(`0 of ${QUESTION_COUNT} answered`);
    await expect(page.getByRole("group", { name: /^Question \d+:/ })).toHaveCount(QUESTION_COUNT);
  });

  test("saves partial answers and resumes the in-progress attempt across reload", async () => {
    if (quizId === null) {
      throw new Error("Expected quizId to be captured after quiz generation.");
    }

    await selectQuestionOption(page, quizId, 1, 0);
    await selectQuestionOption(page, quizId, 2, 0);
    await expect(page.getByRole("status")).toHaveText(`2 of ${QUESTION_COUNT} answered`);

    await page.reload();

    await expect(page.getByRole("status")).toHaveText(`2 of ${QUESTION_COUNT} answered`);
    await expect(questionGroup(page, 1).getByRole("radio").nth(0)).toBeChecked();
    await expect(questionGroup(page, 2).getByRole("radio").nth(0)).toBeChecked();
    await expect(questionGroup(page, 3).locator("input[type='radio']:checked")).toHaveCount(0);
    await expect(questionGroup(page, 4).locator("input[type='radio']:checked")).toHaveCount(0);

    const history = page.getByRole("region", { name: "Attempt history" });
    await expect(history).toContainText("In progress");
    await expect(history).toContainText(`2 of ${QUESTION_COUNT} answered`);
  });

  test("blocks incomplete submit, grades remaining answers, and renders results breakdown", async () => {
    if (quizId === null) {
      throw new Error("Expected quizId to be captured before submitting.");
    }

    await page.getByRole("button", { name: "Submit quiz" }).click();
    await expect(page.getByRole("main").getByRole("alert")).toHaveText(
      "Answer all remaining questions before submitting.",
    );

    await selectQuestionOption(page, quizId, 3, 0);
    await selectQuestionOption(page, quizId, 4, 0);
    await expect(page.getByRole("status")).toHaveText(
      `${QUESTION_COUNT} of ${QUESTION_COUNT} answered`,
    );

    await page.getByRole("button", { name: "Submit quiz" }).click();

    const results = page.getByRole("region", { name: "Results" });
    await expect(results).toBeVisible();
    await expect(results.getByText(/^\d+%$/)).toBeVisible();
    await expect(
      results.getByText(new RegExp(`^\\d+ of ${QUESTION_COUNT} correct$`)),
    ).toBeVisible();

    const breakdown = page.getByRole("region", { name: "Topic breakdown" });
    await expect(breakdown).toBeVisible();
    await expect(breakdown.getByRole("listitem").first()).toContainText(/\d+ \/ \d+ \(\d+%\)/);

    const review = page.getByRole("region", { name: "Question review" });
    const cards = review.locator("> ol > li");
    await expect(cards).toHaveCount(QUESTION_COUNT);
    await expect(cards.first()).toContainText("Explanation");
    await expect(cards.first()).toContainText("Correct answer");
    await expect(cards.first()).toContainText("Your answer");
    await expect(cards.first().getByRole("listitem").nth(0)).toContainText("Your answer");
    await expect(review.getByText(/^(Correct|Incorrect)$/)).toHaveCount(QUESTION_COUNT);

    const history = page.getByRole("region", { name: "Attempt history" });
    const firstViewResults = history.getByRole("link", { name: "View results" }).first();
    await expect(firstViewResults).toBeVisible();
    const href = await firstViewResults.getAttribute("href");
    firstAttemptId = href ? new URL(href, "http://example.org").searchParams.get("attempt") : null;
    expect(firstAttemptId).toMatch(/^[0-9a-f-]{36}$/);
  });

  test("retakes clearing ?attempt=, completes a second attempt, and opens historical results", async () => {
    if (quizId === null || firstAttemptId === null) {
      throw new Error("Expected quizId and firstAttemptId before retaking.");
    }

    const history = page.getByRole("region", { name: "Attempt history" });
    const attempt1Link = history.locator(`a[href="/quizzes/${quizId}?attempt=${firstAttemptId}"]`);
    await attempt1Link.click();

    await expect(page).toHaveURL(new RegExp(`/quizzes/${quizId}\\?attempt=${firstAttemptId}$`));
    await expect(attempt1Link).toHaveAttribute("aria-current", "page");

    await page.getByRole("button", { name: "Retake quiz" }).click();

    await expect(page).toHaveURL(new RegExp(`/quizzes/${quizId}$`));
    await expect(page.getByRole("status")).toHaveText(`0 of ${QUESTION_COUNT} answered`);
    await expect(page.getByRole("button", { name: "Submit quiz" })).toBeVisible();

    for (let position = 1; position <= QUESTION_COUNT; position += 1) {
      await selectQuestionOption(page, quizId, position, 1);
    }
    await expect(page.getByRole("status")).toHaveText(
      `${QUESTION_COUNT} of ${QUESTION_COUNT} answered`,
    );

    await page.getByRole("button", { name: "Submit quiz" }).click();

    const review = page.getByRole("region", { name: "Question review" });
    await expect(review).toBeVisible();
    await expect(review.locator("> ol > li").first().getByRole("listitem").nth(1)).toContainText(
      "Your answer",
    );

    await expect(history.getByRole("link", { name: "View results" })).toHaveCount(2);

    await attempt1Link.click();
    await expect(page).toHaveURL(new RegExp(`/quizzes/${quizId}\\?attempt=${firstAttemptId}$`));
    await expect(attempt1Link).toHaveAttribute("aria-current", "page");
    await expect(review.locator("> ol > li").first().getByRole("listitem").nth(0)).toContainText(
      "Your answer",
    );
  });

  test("deletes the quiz via confirmation dialog", async () => {
    await page.getByRole("button", { name: "Delete quiz" }).click();
    const dialog = page.getByRole("alertdialog", { name: "Delete this quiz?" });
    await expect(dialog).toBeVisible();
    await dialog.getByRole("button", { name: "Delete quiz" }).click();

    await expect(page).toHaveURL(/\/quizzes$/);
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Quizzes");
    await expect(page.getByRole("list", { name: "Quizzes" })).toHaveCount(0);
    quizId = null;
  });
});
