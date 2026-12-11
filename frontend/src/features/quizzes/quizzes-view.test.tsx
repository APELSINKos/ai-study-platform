import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  documentFixture,
  documentPageFixture,
  readyDocumentFixture,
} from "@/features/documents/test-fixtures";
import { workspaceFixture, workspacePageFixture } from "@/features/workspaces/test-fixtures";
import type { Locale } from "@/i18n/config";
import { apiFetch } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type {
  DocumentOut,
  MetaOut,
  QuizCreateRequest,
  QuizDetailOut,
  WorkspaceOut,
} from "@/lib/api/types";
import { queryKeys } from "@/lib/query-keys";
import { renderWithIntl } from "@/test/render";

import { QuizzesView } from "./quizzes-view";
import {
  QUIZ_META_FIXTURE,
  quizAttemptSummaryFixture,
  quizDetailFixture,
  quizSummaryFixture,
  quizPageFixture,
} from "./test-fixtures";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }) }));

const apiFetchMock = vi.mocked(apiFetch);

const WORKSPACE_A = workspaceFixture(1, {
  name: "Psychology 101",
  stats: { document_count: 2, ready_count: 2 },
});
const WORKSPACE_B = workspaceFixture(2, {
  name: "Organic chemistry",
  stats: { document_count: 1, ready_count: 1 },
});

const DOC_1 = readyDocumentFixture(1, {
  workspace_id: WORKSPACE_A.id,
  title: "Forgetting curve",
});
const DOC_2 = readyDocumentFixture(2, {
  workspace_id: WORKSPACE_A.id,
  title: "Spaced repetition",
});
const DOC_PROCESSING = documentFixture(3, {
  workspace_id: WORKSPACE_A.id,
  status: "processing",
  title: "Processing lecture",
});

const QUIZ_1 = quizDetailFixture(1, {
  workspace_id: WORKSPACE_A.id,
  workspace_name: WORKSPACE_A.name,
  title: "Memory check",
  attempt_count: 1,
  latest_attempt: quizAttemptSummaryFixture(1, {
    status: "completed",
    correct_count: 2,
    total_questions: 2,
    score_percent: 100,
  }),
});
const QUIZ_2 = quizDetailFixture(2, {
  workspace_id: WORKSPACE_B.id,
  workspace_name: WORKSPACE_B.name,
  title: "Alkenes quiz",
  difficulty: "hard",
  attempt_count: 1,
  latest_attempt: quizAttemptSummaryFixture(2, {
    status: "in_progress",
    answered_count: 1,
  }),
});

function primaryActions(): string[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-variant="primary"]')).map(
    (element) => element.textContent ?? "",
  );
}

function renderQuizzes({
  initialWorkspaceId = null as string | null,
  locale = "en" as Locale,
} = {}) {
  return renderWithIntl(<QuizzesView initialWorkspaceId={initialWorkspaceId} />, { locale });
}

interface MockServerState {
  meta?: MetaOut;
  workspaces?: WorkspaceOut[];
  documentsByWorkspace?: Record<string, DocumentOut[]>;
  quizzes?: QuizDetailOut[];
}

function serveQuizzes(initial: MockServerState = {}) {
  const meta = initial.meta ?? QUIZ_META_FIXTURE;
  const workspaces = initial.workspaces ?? [WORKSPACE_A, WORKSPACE_B];
  const documentsByWorkspace = initial.documentsByWorkspace ?? {
    [WORKSPACE_A.id]: [DOC_1, DOC_2, DOC_PROCESSING],
    [WORKSPACE_B.id]: [],
  };
  let quizzes = (initial.quizzes ?? [QUIZ_1, QUIZ_2]).map((q) => ({ ...q }));

  apiFetchMock.mockImplementation(async (path, init) => {
    if (path === "/meta") {
      return meta;
    }
    if (path.startsWith("/workspaces?")) {
      return workspacePageFixture(workspaces);
    }
    const docsMatch = /^\/workspaces\/([^/]+)\/documents\?(.*)$/.exec(path);
    if (docsMatch) {
      const workspaceId = decodeURIComponent(docsMatch[1] ?? "");
      return documentPageFixture(documentsByWorkspace[workspaceId] ?? []);
    }
    if (path.startsWith("/quizzes?")) {
      const url = new URL(`http://example.org${path}`);
      const wsFilter = url.searchParams.get("workspace_id");
      const filtered = wsFilter ? quizzes.filter((q) => q.workspace_id === wsFilter) : quizzes;
      return quizPageFixture(filtered);
    }
    if (path === "/quizzes" && init?.method === "POST") {
      const body = init.json as QuizCreateRequest;
      const ws = workspaces.find((w) => w.id === body.workspace_id) ?? WORKSPACE_A;
      const created = quizDetailFixture(quizzes.length + 10, {
        workspace_id: ws.id,
        workspace_name: ws.name,
        title: body.title ?? `${body.topic ?? ws.name} — Quiz`,
        topic: body.topic ?? null,
        difficulty: body.difficulty,
        question_count: body.question_count,
        document_ids: body.document_ids ?? null,
      });
      quizzes = [created, ...quizzes];
      return created;
    }
    const detailMatch = /^\/quizzes\/([^/]+)$/.exec(path);
    if (detailMatch && init?.method === "DELETE") {
      const id = decodeURIComponent(detailMatch[1] ?? "");
      quizzes = quizzes.filter((q) => q.id !== id);
      return undefined;
    }
    throw new Error(`Unexpected apiFetch path: ${path}`);
  });
}

describe("QuizzesView", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    push.mockReset();
  });

  it("shows loading skeleton, error retry, and empty-workspace state with <= 1 primary button", async () => {
    apiFetchMock.mockReturnValueOnce(new Promise(() => {}));
    const { unmount } = renderQuizzes();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByText("Loading quizzes…")).toBeInTheDocument();
    expect(primaryActions()).toEqual([]);
    unmount();

    apiFetchMock.mockRejectedValueOnce(
      new ApiError({ status: 500, code: "internal_error", message: "Secret" }),
    );
    const { unmount: unmountErr } = renderQuizzes();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your workspaces could not be loaded.",
    );
    expect(screen.queryByText("Secret")).not.toBeInTheDocument();
    expect(primaryActions()).toEqual([]);
    unmountErr();

    serveQuizzes({ workspaces: [], quizzes: [] });
    renderQuizzes();
    expect(
      await screen.findByRole("heading", { level: 2, name: "Start with a workspace" }),
    ).toBeInTheDocument();
    const createLink = screen.getByRole("link", { name: "Create workspace" });
    expect(createLink).toHaveAttribute("href", "/workspaces?new=1");
    expect(primaryActions()).toEqual(["Create workspace"]);
  });

  it("opens New quiz automatically when user has workspaces but zero quizzes, without auto-POST", async () => {
    serveQuizzes({ quizzes: [] });
    renderQuizzes();

    expect(await screen.findByRole("button", { name: "Generate quiz" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(primaryActions()).toEqual(["Generate quiz"]);
    expect(
      apiFetchMock.mock.calls.filter(
        ([path, init]) => path === "/quizzes" && init?.method === "POST",
      ),
    ).toHaveLength(0);
  });

  it("pre-selects ?workspace=, validates inputs, submits NewQuizForm and navigates to /quizzes/[id]", async () => {
    serveQuizzes({ quizzes: [QUIZ_1] });
    renderQuizzes({ initialWorkspaceId: WORKSPACE_B.id });

    const wsSelect = await screen.findByLabelText("Workspace");
    expect(wsSelect).toHaveValue(WORKSPACE_B.id);
    expect(primaryActions()).toEqual(["Generate quiz"]);

    // Switch back to Workspace A to test ready document scope picker and form validation.
    await userEvent.selectOptions(wsSelect, WORKSPACE_A.id);
    await userEvent.click(screen.getByRole("radio", { name: "Selected documents" }));
    const doc1 = await screen.findByRole("checkbox", { name: "Forgetting curve" });
    expect(screen.queryByRole("checkbox", { name: "Processing lecture" })).not.toBeInTheDocument();

    // Empty selected docs + invalid question count shows inline validation without POST.
    const countInput = screen.getByLabelText("Questions");
    await userEvent.clear(countInput);
    await userEvent.type(countInput, "25");
    await userEvent.click(screen.getByRole("button", { name: "Generate quiz" }));

    expect(
      await screen.findByText("Select at least one document, or choose all ready documents."),
    ).toBeInTheDocument();
    expect(screen.getByText("Enter a whole number between 1 and 20.")).toBeInTheDocument();
    expect(
      apiFetchMock.mock.calls.filter(
        ([path, init]) => path === "/quizzes" && init?.method === "POST",
      ),
    ).toHaveLength(0);

    // Fix validation and submit.
    await userEvent.click(doc1);
    await userEvent.clear(countInput);
    await userEvent.type(countInput, "7");
    await userEvent.type(screen.getByLabelText("Topic"), "Memory consolidation");
    await userEvent.selectOptions(screen.getByLabelText("Difficulty"), "hard");
    await userEvent.type(screen.getByLabelText("Title"), "Chapter 1 drill");
    await userEvent.click(screen.getByRole("button", { name: "Generate quiz" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith(expect.stringMatching(/^\/quizzes\//)));
    expect(apiFetchMock).toHaveBeenCalledWith("/quizzes", {
      method: "POST",
      json: {
        workspace_id: WORKSPACE_A.id,
        document_ids: [DOC_1.id],
        topic: "Memory consolidation",
        question_count: 7,
        difficulty: "hard",
        title: "Chapter 1 drill",
      },
    });
  });

  it("lists quizzes with attempt summary, toggles New quiz with <=1 primary button, and filters by workspace", async () => {
    serveQuizzes();
    renderQuizzes();

    const list = await screen.findByRole("list", { name: "Quizzes" });
    expect(within(list).getByRole("link", { name: "Memory check" })).toHaveAttribute(
      "href",
      `/quizzes/${QUIZ_1.id}`,
    );
    expect(within(list).getByText("Latest score: 100%")).toBeInTheDocument();
    expect(within(list).getByRole("link", { name: "Alkenes quiz" })).toBeInTheDocument();
    expect(within(list).getByText("In progress")).toBeInTheDocument();
    expect(list.textContent).not.toContain("·");
    expect(primaryActions()).toEqual(["New quiz"]);

    await userEvent.click(screen.getByRole("button", { name: "New quiz" }));
    expect(primaryActions()).toEqual(["Generate quiz"]);
    expect(screen.getByLabelText("Workspace")).toHaveFocus();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "New quiz" })).toHaveFocus();
    expect(primaryActions()).toEqual(["New quiz"]);

    await userEvent.selectOptions(screen.getByLabelText("Filter by workspace"), WORKSPACE_B.id);
    await waitFor(() =>
      expect(
        within(screen.getByRole("list", { name: "Quizzes" })).queryByText("Memory check"),
      ).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("link", { name: "Alkenes quiz" })).toBeInTheDocument();
  });

  it("deletes a quiz via AlertDialog and returns focus to page heading", async () => {
    serveQuizzes({ quizzes: [QUIZ_1] });
    renderQuizzes();

    await screen.findByRole("link", { name: "Memory check" });
    await userEvent.click(screen.getByRole("button", { name: "Delete Memory check" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete this quiz?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete quiz" }));

    await waitFor(() =>
      expect(apiFetchMock).toHaveBeenCalledWith(`/quizzes/${QUIZ_1.id}`, { method: "DELETE" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1, name: "Quizzes" })).toHaveFocus(),
    );
  });

  it("paginates quizzes with Show more and deduplicates overlapping rows", async () => {
    const quiz3 = quizSummaryFixture(3, {
      workspace_id: WORKSPACE_A.id,
      workspace_name: WORKSPACE_A.name,
      title: "Third quiz",
    });
    apiFetchMock.mockImplementation(async (path) => {
      if (path === "/meta") {
        return QUIZ_META_FIXTURE;
      }
      if (path.startsWith("/workspaces?")) {
        return workspacePageFixture([WORKSPACE_A]);
      }
      if (path.startsWith("/quizzes?") && path.includes("page=1")) {
        return quizPageFixture([QUIZ_1, QUIZ_2], { page: 1, pageSize: 2, total: 3 });
      }
      if (path.startsWith("/quizzes?") && path.includes("page=2")) {
        return quizPageFixture([QUIZ_2, quiz3], { page: 2, pageSize: 2, total: 3 });
      }
      throw new Error(`Unexpected path: ${path}`);
    });

    renderQuizzes();

    const list = await screen.findByRole("list", { name: "Quizzes" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);

    await userEvent.click(screen.getByRole("button", { name: "Show more" }));

    expect(await within(list).findByRole("link", { name: "Third quiz" })).toBeInTheDocument();
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    expect(within(list).getAllByRole("link", { name: "Alkenes quiz" })).toHaveLength(1);
  });

  it("reconciles filterWorkspaceId when the filtered workspace disappears", async () => {
    let currentWorkspaces = [WORKSPACE_A, WORKSPACE_B];
    serveQuizzes({ workspaces: currentWorkspaces, quizzes: [QUIZ_1, QUIZ_2] });
    const baseImpl = apiFetchMock.getMockImplementation();
    apiFetchMock.mockImplementation((path, init) => {
      if (path.startsWith("/workspaces?")) {
        return Promise.resolve(workspacePageFixture(currentWorkspaces));
      }
      return baseImpl ? baseImpl(path, init) : Promise.reject(new Error("no impl"));
    });

    const { queryClient } = renderQuizzes();
    await screen.findByRole("list", { name: "Quizzes" });

    await userEvent.selectOptions(screen.getByLabelText("Filter by workspace"), WORKSPACE_B.id);
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Memory check" })).not.toBeInTheDocument(),
    );

    currentWorkspaces = [WORKSPACE_A];
    await act(() => queryClient.refetchQueries({ queryKey: queryKeys.workspaceList }));

    expect(await screen.findByRole("link", { name: "Memory check" })).toBeInTheDocument();
  });

  it("speaks Russian", async () => {
    const quizRu = quizDetailFixture(1, {
      workspace_id: WORKSPACE_A.id,
      workspace_name: WORKSPACE_A.name,
      title: "Проверка памяти",
      question_count: 5,
      attempt_count: 2,
      latest_attempt: quizAttemptSummaryFixture(1, {
        status: "completed",
        score_percent: 80,
      }),
    });
    serveQuizzes({ quizzes: [quizRu] });
    renderQuizzes({ locale: "ru" });

    expect(await screen.findByRole("heading", { level: 1, name: "Тесты" })).toBeInTheDocument();
    expect(await screen.findByText("5 вопросов")).toBeInTheDocument();
    expect(screen.getByText("2 попытки")).toBeInTheDocument();
    expect(screen.getByText("Последний результат: 80%")).toBeInTheDocument();
    expect(primaryActions()).toEqual(["Новый тест"]);
  });
});
