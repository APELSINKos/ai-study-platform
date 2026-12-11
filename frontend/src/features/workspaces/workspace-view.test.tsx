import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Locale } from "@/i18n/config";
import {
  documentFixture,
  documentPageFixture,
  readyDocumentFixture,
} from "@/features/documents/test-fixtures";
import { searchResultsFixture } from "@/features/search/test-fixtures";
import { apiFetch } from "@/lib/api/client";
import { ApiError, NETWORK_ERROR_CODE } from "@/lib/api/errors";
import type { DocumentOut, MetaOut, WorkspaceOut, WorkspaceUpdateRequest } from "@/lib/api/types";
import { queryKeys } from "@/lib/query-keys";
import { renderWithIntl } from "@/test/render";

import { workspaceFixture } from "./test-fixtures";
import { WorkspaceView } from "./workspace-view";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));

// One function for every render, so that a test sees each navigation the page asked for.
const push = vi.fn();
const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace }) }));

const apiFetchMock = vi.mocked(apiFetch);

const META_PATH = "/meta";
const META: MetaOut = {
  max_upload_bytes: 20_971_520,
  allowed_extensions: [".pdf", ".md", ".txt"],
  max_pdf_pages: 500,
  max_active_documents_per_user: 10,
  max_storage_bytes_per_user: 1_073_741_824,
  ai: { mode: "offline", chat_model: "mock-heuristic-v1", embedding_model: "mock-hashing-v1" },
  search: { max_query_chars: 200 },
  chat: { max_message_chars: 2000, max_scope_documents: 50, max_messages_per_session: 200 },
  quiz: {
    min_questions: 1,
    max_questions: 20,
    default_questions: 5,
    max_scope_documents: 50,
    max_topic_chars: 120,
    max_title_chars: 200,
  },
};

function isDocumentsPath(path: string): boolean {
  return path.includes("/documents");
}

function isSearchPath(path: string): boolean {
  return path.startsWith("/search?");
}

/** A request for the workspace itself, not for its documents, a search or the upload limits. */
function isWorkspacePath(path: string): boolean {
  return !isDocumentsPath(path) && !isSearchPath(path) && path !== META_PATH;
}

function searchCalls() {
  return apiFetchMock.mock.calls.filter(([path]) => isSearchPath(path));
}

const WORKSPACE = workspaceFixture(1, {
  name: "Organic chemistry",
  description: "Midterm on reaction mechanisms",
  exam_date: "2026-10-28",
  stats: { document_count: 5, ready_count: 5 },
});

// The API spells ids in lowercase; an address typed by hand may not.
const LETTERED = { ...WORKSPACE, id: "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d" };
const CAPITALISED_ID = LETTERED.id.toUpperCase();

function renderView(id = WORKSPACE.id, locale: Locale = "en", query: string | null = null) {
  const rendered = renderWithIntl(<WorkspaceView id={id} query={query} />, { locale });
  return {
    ...rendered,
    /** The page after a navigation to another `?q=` of the same workspace. */
    showQuery: (next: string | null) => rendered.rerender(<WorkspaceView id={id} query={next} />),
  };
}

/**
 * Answers like the API would, keeping the changes a PATCH makes and the files uploaded. Every
 * search finds three passages.
 */
function serve(workspace: WorkspaceOut, documents: DocumentOut[] = []) {
  let current = workspace;
  let stored = documents;
  apiFetchMock.mockImplementation(async (path, init) => {
    if (path === META_PATH) {
      return META;
    }
    if (isSearchPath(path)) {
      return searchResultsFixture(3);
    }
    if (isDocumentsPath(path) && init?.method === "POST") {
      const file = init.body instanceof FormData ? init.body.get("file") : null;
      const uploaded = documentFixture(stored.length + 1, {
        workspace_id: current.id,
        original_filename: file instanceof File ? file.name : "",
      });
      stored = [uploaded, ...stored];
      return uploaded;
    }
    if (isDocumentsPath(path)) {
      return documentPageFixture(stored);
    }
    if (init?.method === "PATCH") {
      current = { ...current, ...(init.json as WorkspaceUpdateRequest) };
    }
    return current;
  });
}

function primaryActions(): string[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-variant="primary"]')).map(
    (element) => element.textContent ?? "",
  );
}

describe("WorkspaceView", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
    push.mockReset();
    replace.mockReset();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 9, 16, 12, 0));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows that the workspace is loading under the page's one heading", () => {
    apiFetchMock.mockReturnValue(new Promise(() => {}));
    renderView();

    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 1, name: "Workspace" })).toBeInTheDocument();
    expect(screen.getByText("Loading the workspace…")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("asks for the workspace the address names", async () => {
    serve(WORKSPACE);
    renderView();

    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });
    expect(apiFetchMock).toHaveBeenCalledWith(`/workspaces/${WORKSPACE.id}`);
  });

  it("keeps an odd id inside its own path segment", async () => {
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 422, code: "validation_error", message: "x" }),
    );
    renderView("../auth/me");

    await screen.findByRole("heading", { level: 1, name: "Workspace not found" });
    expect(apiFetchMock).toHaveBeenCalledWith("/workspaces/..%2Fauth%2Fme");
  });

  it("shows the workspace with the days to its exam in the margin", async () => {
    serve(WORKSPACE);
    renderView();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Organic chemistry" }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByText("Midterm on reaction mechanisms")).toBeInTheDocument();
    const countdown = screen.getByText("Exam in 12 days");
    expect(countdown.closest("p")).toHaveClass("margin-note");
    expect(screen.getByText("October 28, 2026")).toHaveAttribute("dateTime", "2026-10-28");
  });

  it("counts the documents in the margin when no exam date is set", async () => {
    serve({ ...WORKSPACE, exam_date: null });
    renderView();

    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });
    expect(screen.queryByText(/Exam/)).not.toBeInTheDocument();
    const margin = document.querySelector(".margin-note");
    expect(margin).toHaveTextContent("5 documents");
  });

  it("lists the workspace's documents under the upload zone, whose Upload files is the page's one primary action", async () => {
    serve(WORKSPACE, [readyDocumentFixture(1, { title: "Reaction mechanisms" })]);
    renderView();

    const region = await screen.findByRole("region", { name: "Documents" });
    expect(
      await within(region).findByRole("link", { name: "Reaction mechanisms" }),
    ).toBeInTheDocument();
    const list = within(region).getByRole("list", { name: "Documents in this workspace" });
    const upload = within(region).getByRole("button", { name: "Upload files" });
    // The zone comes first, so the list keeps its place under it as files are added.
    expect(upload.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("The file is ready.")).toHaveAttribute("role", "status");
    await waitFor(() => expect(upload).not.toHaveAttribute("aria-busy"));
    expect(primaryActions()).toEqual(["Upload files"]);
  });

  it("uploads a dropped file into this workspace and lists it at once", async () => {
    serve(WORKSPACE, [readyDocumentFixture(1, { title: "Reaction mechanisms" })]);
    renderView();
    const region = await screen.findByRole("region", { name: "Documents" });
    const upload = within(region).getByRole("button", { name: "Upload files" });
    await waitFor(() => expect(upload).not.toHaveAttribute("aria-busy"));
    const zone = upload.closest("[data-dragging]");
    if (!zone) {
      throw new Error("The drop zone is not on the page.");
    }

    fireEvent.drop(zone, {
      dataTransfer: { files: [new File(["# Alkenes"], "alkenes.md")], types: ["Files"] },
    });

    expect(await within(region).findByRole("link", { name: "alkenes.md" })).toBeInTheDocument();
    expect(apiFetchMock).toHaveBeenCalledWith(`/workspaces/${WORKSPACE.id}/documents`, {
      method: "POST",
      body: expect.any(FormData),
    });
    expect(screen.getByText("1 file uploaded.")).toHaveAttribute("role", "status");
  });

  it("reveals Ask in chat once a processing document finishes and becomes ready", async () => {
    let isReady = false;
    apiFetchMock.mockImplementation(async (path) => {
      if (path === META_PATH) {
        return META;
      }
      if (isDocumentsPath(path)) {
        return documentPageFixture([
          isReady
            ? readyDocumentFixture(1, { workspace_id: WORKSPACE.id, title: "Reaction mechanisms" })
            : documentFixture(1, {
                workspace_id: WORKSPACE.id,
                status: "processing",
              }),
        ]);
      }
      return {
        ...WORKSPACE,
        stats: {
          ...WORKSPACE.stats,
          document_count: 1,
          ready_count: isReady ? 1 : 0,
          processing_count: isReady ? 0 : 1,
        },
      };
    });
    const { queryClient } = renderView();
    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });
    await screen.findByText("Processing the file.");
    expect(screen.queryByRole("link", { name: "Ask in chat" })).not.toBeInTheDocument();

    isReady = true;
    await act(() =>
      queryClient.refetchQueries({ queryKey: queryKeys.workspaceDocuments(WORKSPACE.id) }),
    );

    expect(await screen.findByRole("link", { name: "Ask in chat" })).toHaveAttribute(
      "href",
      `/chat?workspace=${WORKSPACE.id}`,
    );
  });

  it("searches the workspace for the query of the address, between its header and its documents", async () => {
    serve(WORKSPACE, [readyDocumentFixture(1, { title: "Reaction mechanisms" })]);
    renderView(WORKSPACE.id, "en", "light");

    const search = await screen.findByRole("region", { name: "Search" });
    await within(search).findByText("3 passages match.");
    expect(within(search).getByRole("status")).toHaveTextContent("3 passages match.");
    expect(within(search).getByRole("searchbox", { name: "Words to look for" })).toHaveValue(
      "light",
    );
    expect(searchCalls()).toEqual([
      [
        `/search?workspace_id=${WORKSPACE.id}&q=light&limit=10`,
        { signal: expect.any(AbortSignal) },
      ],
    ]);
    const title = screen.getByRole("heading", { level: 1, name: "Organic chemistry" });
    const documents = screen.getByRole("region", { name: "Documents" });
    expect(title.compareDocumentPosition(search) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(
      search.compareDocumentPosition(documents) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("keeps Upload files as the page's one primary action beside the search and its results", async () => {
    serve(WORKSPACE, [readyDocumentFixture(1, { title: "Reaction mechanisms" })]);
    renderView(WORKSPACE.id, "en", "light");

    await screen.findByText("3 passages match.");
    const upload = screen.getByRole("button", { name: "Upload files" });
    await waitFor(() => expect(upload).not.toHaveAttribute("aria-busy"));
    expect(primaryActions()).toEqual(["Upload files"]);
  });

  it("offers no search before the workspace has a document", async () => {
    serve({ ...WORKSPACE, stats: { ...WORKSPACE.stats, document_count: 0, ready_count: 0 } });
    renderView(WORKSPACE.id, "en", "light");

    const documents = await screen.findByRole("region", { name: "Documents" });
    expect(await within(documents).findByText("No documents yet.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Search" })).not.toBeInTheDocument();
    expect(searchCalls()).toHaveLength(0);
  });

  it("puts a search into the address of the workspace", async () => {
    serve(WORKSPACE);
    renderView();

    await userEvent.type(
      await screen.findByRole("searchbox", { name: "Words to look for" }),
      "alkenes{Enter}",
    );

    expect(push).toHaveBeenCalledWith(`/workspaces/${WORKSPACE.id}?q=alkenes`, { scroll: false });
  });

  it("keeps the page, the box and its focus when the address brings another query", async () => {
    serve(WORKSPACE);
    const { showQuery } = renderView();
    const box = await screen.findByRole("searchbox", { name: "Words to look for" });
    await userEvent.click(box);

    showQuery("light");

    expect(await screen.findByText("3 passages match.")).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Words to look for" })).toBe(box);
    expect(box).toHaveValue("light");
    expect(box).toHaveFocus();
  });

  it("searches again once a document is deleted, since its passages may be among the results", async () => {
    let documents = [readyDocumentFixture(1, { title: "Reaction mechanisms" })];
    apiFetchMock.mockImplementation(async (path, init) => {
      if (path === META_PATH) {
        return META;
      }
      if (isSearchPath(path)) {
        return searchResultsFixture(documents.length === 0 ? 0 : 3);
      }
      if (init?.method === "DELETE") {
        documents = [];
        return undefined;
      }
      return isDocumentsPath(path) ? documentPageFixture(documents) : WORKSPACE;
    });
    renderView(WORKSPACE.id, "en", "light");
    await screen.findByText("3 passages match.");
    await userEvent.click(screen.getByRole("button", { name: "Delete lecture-1.pdf" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete this document?" });

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete document" }));

    expect(await screen.findByText("No passages match.")).toBeInTheDocument();
    expect(searchCalls()).toHaveLength(2);
  });

  it("moves focus to the documents heading once a document is deleted", async () => {
    let documents = [readyDocumentFixture(1, { title: "Reaction mechanisms" })];
    apiFetchMock.mockImplementation(async (path, init) => {
      if (path === META_PATH) {
        return META;
      }
      if (init?.method === "DELETE") {
        documents = [];
        return undefined;
      }
      return isDocumentsPath(path) ? documentPageFixture(documents) : WORKSPACE;
    });
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: "Delete lecture-1.pdf" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Delete this document?" });

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete document" }));

    const heading = screen.getByRole("heading", { level: 2, name: "Documents", hidden: true });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(heading).toHaveAttribute("tabindex", "-1");
    expect(screen.getByRole("heading", { level: 1, name: "Organic chemistry" })).toBeVisible();
  });

  it("asks for the documents by the id the API spells, whatever the address", async () => {
    serve(LETTERED);
    renderView(CAPITALISED_ID);

    const region = await screen.findByRole("region", { name: "Documents" });
    expect(await within(region).findByText("No documents yet.")).toHaveAttribute("role", "status");
    expect(apiFetchMock).toHaveBeenCalledWith(
      `/workspaces/${LETTERED.id}/documents?page=1&page_size=50`,
      { signal: expect.any(AbortSignal) },
    );
  });

  it("searches by the id the API spells, whatever the address", async () => {
    serve(LETTERED, [readyDocumentFixture(1, { workspace_id: LETTERED.id })]);
    const { queryClient } = renderView(CAPITALISED_ID, "en", "light");

    await screen.findByText("3 passages match.");
    expect(searchCalls()).toEqual([
      [`/search?workspace_id=${LETTERED.id}&q=light&limit=10`, { signal: expect.any(AbortSignal) }],
    ]);
    // The key a document delete invalidates and a workspace delete removes.
    expect(queryClient.getQueryData(queryKeys.search(LETTERED.id, "light"))).toBeDefined();
  });

  it("uploads into the workspace by the id the API spells, whatever the address", async () => {
    serve(LETTERED);
    renderView(CAPITALISED_ID);
    const upload = await screen.findByRole("button", { name: "Upload files" });
    await waitFor(() => expect(upload).not.toHaveAttribute("aria-busy"));
    const zone = upload.closest("[data-dragging]");
    if (!zone) {
      throw new Error("The drop zone is not on the page.");
    }

    fireEvent.drop(zone, {
      dataTransfer: { files: [new File(["# Alkenes"], "alkenes.md")], types: ["Files"] },
    });

    expect(await screen.findByRole("link", { name: "alkenes.md" })).toBeInTheDocument();
    expect(apiFetchMock).toHaveBeenCalledWith(`/workspaces/${LETTERED.id}/documents`, {
      method: "POST",
      body: expect.any(FormData),
    });
  });

  it("says a workspace that does not exist was not found", async () => {
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "workspace_not_found", message: "Not found." }),
    );
    renderView();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Workspace not found" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("It may have been deleted, or the link is incomplete."),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "All workspaces" })).toHaveAttribute(
      "href",
      "/workspaces",
    );
    expect(primaryActions()).toEqual(["All workspaces"]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("Not found.")).not.toBeInTheDocument();
  });

  it("treats an address that is no workspace id as not found", async () => {
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 422, code: "validation_error", message: "x" }),
    );
    renderView("not-a-uuid");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Workspace not found" }),
    ).toBeInTheDocument();
  });

  it("reports any other failure and loads again on request", async () => {
    serve(WORKSPACE);
    apiFetchMock.mockRejectedValueOnce(
      new ApiError({ status: 0, code: NETWORK_ERROR_CODE, message: "x" }),
    );
    renderView();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The API could not be reached. Check your connection and try again.",
    );
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);

    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    const title = await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // Try again had the focus and the workspace took its place.
    await waitFor(() => expect(title).toHaveFocus());
  });

  it("names a server failure without its English message", async () => {
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 500, code: "internal_error", message: "Internal server error." }),
    );
    renderView();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This workspace could not be loaded.",
    );
    expect(screen.queryByText("Internal server error.")).not.toBeInTheDocument();
  });

  it("shows the new name once the changes are saved", async () => {
    serve(WORKSPACE);
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    await userEvent.clear(screen.getByLabelText("Name"));
    await userEvent.type(screen.getByLabelText("Name"), "Organic chemistry II");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Organic chemistry II" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Edit workspace" })).not.toBeInTheDocument();
  });

  it("shows the saved name at once on an address that spells the id in capitals", async () => {
    let loaded = false;
    apiFetchMock.mockImplementation((path, init) => {
      if (path === META_PATH) {
        return Promise.resolve(META);
      }
      if (isDocumentsPath(path)) {
        return Promise.resolve(documentPageFixture([]));
      }
      if (init?.method === "PATCH") {
        return Promise.resolve({ ...LETTERED, ...(init.json as WorkspaceUpdateRequest) });
      }
      if (loaded) {
        // The refresh after saving never lands, so only the saved workspace can change the page.
        return new Promise(() => {});
      }
      loaded = true;
      return Promise.resolve(LETTERED);
    });
    renderView(CAPITALISED_ID);
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));

    await userEvent.clear(screen.getByLabelText("Name"));
    await userEvent.type(screen.getByLabelText("Name"), "Organic chemistry II");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Organic chemistry II" }),
    ).toBeInTheDocument();
  });

  it("forgets the searches of a deleted workspace", async () => {
    serve(WORKSPACE);
    const { queryClient } = renderView(WORKSPACE.id, "en", "light");
    await screen.findByText("3 passages match.");
    apiFetchMock.mockResolvedValue(undefined);
    await userEvent.click(screen.getByRole("button", { name: "Delete workspace" }));
    const dialog = await screen.findByRole("alertdialog");

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete workspace" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/workspaces"));
    expect(queryClient.getQueryData(queryKeys.search(WORKSPACE.id, "light"))).toBeUndefined();
  });

  it("forgets a workspace deleted on an address that spells its id in capitals", async () => {
    apiFetchMock.mockImplementation((path, init) => {
      if (path === META_PATH) {
        return Promise.resolve(META);
      }
      if (isDocumentsPath(path)) {
        return Promise.resolve(documentPageFixture([]));
      }
      return Promise.resolve(init?.method === "DELETE" ? undefined : LETTERED);
    });
    renderView(CAPITALISED_ID);
    await userEvent.click(await screen.findByRole("button", { name: "Delete workspace" }));
    const dialog = await screen.findByRole("alertdialog");

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete workspace" }));

    await waitFor(() => expect(replace).toHaveBeenCalledWith("/workspaces"));
    // The load and the delete only: the page's copy is dropped, not fetched again to a 404.
    const workspaceRequests = apiFetchMock.mock.calls.filter(([path]) => isWorkspacePath(path));
    expect(workspaceRequests).toHaveLength(2);
  });

  it("turns into not found once the workspace is gone, though a copy is cached", async () => {
    serve(WORKSPACE);
    const { queryClient } = renderView();
    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });

    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "workspace_not_found", message: "x" }),
    );
    await act(() => queryClient.refetchQueries({ queryKey: queryKeys.workspace(WORKSPACE.id) }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Workspace not found" }),
    ).toBeInTheDocument();
  });

  it("turns into not found when saving finds the workspace deleted elsewhere", async () => {
    serve(WORKSPACE);
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "workspace_not_found", message: "x" }),
    );

    await userEvent.clear(screen.getByLabelText("Name"));
    await userEvent.type(screen.getByLabelText("Name"), "Organic chemistry II");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Workspace not found" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete workspace" })).not.toBeInTheDocument();
  });

  it("keeps showing the workspace when a later refresh fails for another reason", async () => {
    serve(WORKSPACE);
    const { queryClient } = renderView();
    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });

    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 0, code: NETWORK_ERROR_CODE, message: "x" }),
    );
    await act(() => queryClient.refetchQueries({ queryKey: queryKeys.workspace(WORKSPACE.id) }));

    await waitFor(() =>
      expect(queryClient.getQueryState(queryKeys.workspace(WORKSPACE.id))?.status).toBe("error"),
    );
    expect(screen.getByRole("heading", { level: 1, name: "Organic chemistry" })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("speaks Russian", async () => {
    serve(WORKSPACE);
    renderView(WORKSPACE.id, "ru", "light");

    const region = await screen.findByRole("region", { name: "Документы" });
    expect(await within(region).findByText("Документов пока нет.")).toHaveAttribute(
      "role",
      "status",
    );
    expect(screen.getByText("Экзамен через 12 дней")).toBeInTheDocument();
    expect(screen.getByText("28 октября 2026 г.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Изменить" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Удалить пространство" })).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: "Загрузить файлы" })).toBeInTheDocument();
    const search = screen.getByRole("region", { name: "Поиск" });
    await within(search).findByText("Запросу соответствуют 3 фрагмента.");
    expect(within(search).getByRole("status")).toHaveTextContent(
      "Запросу соответствуют 3 фрагмента.",
    );
  });

  it("counts documents in the margin in Russian", async () => {
    serve({ ...WORKSPACE, exam_date: null, stats: { ...WORKSPACE.stats, document_count: 3 } });
    renderView(WORKSPACE.id, "ru");

    await screen.findByRole("heading", { level: 1, name: "Organic chemistry" });
    expect(document.querySelector(".margin-note")).toHaveTextContent("3 документа");
  });

  it("is loading and not found in Russian", async () => {
    apiFetchMock.mockReturnValueOnce(new Promise(() => {}));
    const { unmount } = renderView(WORKSPACE.id, "ru");
    expect(screen.getByRole("heading", { level: 1, name: "Пространство" })).toBeInTheDocument();
    expect(screen.getByText("Загрузка пространства…")).toBeInTheDocument();
    unmount();

    apiFetchMock.mockRejectedValue(
      new ApiError({ status: 404, code: "workspace_not_found", message: "x" }),
    );
    renderView(WORKSPACE.id, "ru");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Пространство не найдено" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Все пространства" })).toBeInTheDocument();
  });
});
