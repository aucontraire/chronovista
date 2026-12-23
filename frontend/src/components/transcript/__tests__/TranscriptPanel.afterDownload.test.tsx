/**
 * Feature 126: the edited-segments query runs when the panel mounts after an
 * in-page transcript download, on a language switch, and after a correction.
 *
 * Real QueryClient, real hooks and components; only apiFetch (the network
 * boundary) is mocked. The harness mirrors VideoDetailPage: the panel is
 * rendered only once the download has succeeded.
 */

import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "../../../api/config";
import { queryClient as appQueryClient } from "../../../lib/queryClient";
import { useTranscriptDownload } from "../../../hooks/useTranscriptDownload";
import { TranscriptPanel } from "../TranscriptPanel";

vi.mock("../../../api/config", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../api/config")>()),
  apiFetch: vi.fn(),
}));
vi.mock("../../../hooks/usePrefersReducedMotion", () => ({
  usePrefersReducedMotion: vi.fn().mockReturnValue(false),
}));
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: vi.fn(() => ({
    getVirtualItems: () => [],
    getTotalSize: () => 0,
    measureElement: vi.fn(),
    scrollToIndex: vi.fn(),
  })),
}));

const mockedApiFetch = vi.mocked(apiFetch);
const VIDEO = "test-video";
const LANGS = ["ar", "es", "en"];

let requests: string[] = [];
let downloaded = false;
/** Segments edited per language; the en list grows when a correction is posted. */
let editedCount: Record<string, number> = {};

function route(endpoint: string): unknown {
  const url = new URL(endpoint, "http://test");
  if (url.pathname === `/videos/${VIDEO}`) return { count: downloaded ? 1 : 0 };
  if (url.pathname.endsWith("/transcript/download")) {
    downloaded = true;
    return {
      video_id: VIDEO, language_code: "ar", language_name: "Arabic",
      transcript_type: "manual", segment_count: 3, downloaded_at: "2024-01-01T00:00:00Z",
    };
  }
  if (/\/corrections$/.test(url.pathname)) {
    editedCount["en"] = (editedCount["en"] ?? 0) + 1;
    return {
      data: {
        correction: { corrected_at: "2024-02-01T00:00:00Z" },
        segment_state: { has_correction: true, effective_text: "Fixed" },
      },
    };
  }
  if (url.pathname.endsWith("/transcript/languages")) {
    return {
      data: LANGS.map((code) => ({
        language_code: code, language_name: code, transcript_type: "manual",
        is_translatable: true, downloaded_at: "2024-01-01T00:00:00Z",
      })),
    };
  }
  if (url.pathname.endsWith("/transcript/segments")) {
    const lang = url.searchParams.get("language") ?? "";
    const editedOnly = url.searchParams.get("edited_only") === "true";
    const n = editedCount[lang] ?? 0;
    const all = [1, 2, 3].map((i) => ({
      id: `${lang}`.charCodeAt(0) * 10 + i, start_time: i * 10, end_time: i * 10 + 9, duration: 9,
      text: `Placeholder ${i}`, has_correction: i <= n, corrected_at: i <= n ? "2024-01-01T00:00:00Z" : null,
      correction_count: i <= n ? 1 : 0,
    }));
    const data = editedOnly ? all.filter((s) => s.has_correction) : all;
    return { data, pagination: { total: data.length, offset: 0, limit: 50, has_more: false } };
  }
  throw new Error(`Unrouted: ${endpoint}`);
}

/** Like VideoDetailPage: the panel shows as soon as the refetched video reports a transcript. */
function Harness() {
  const download = useTranscriptDownload({ videoId: VIDEO });
  const video = useQuery({
    queryKey: ["video", VIDEO],
    queryFn: async () => route(`/videos/${VIDEO}`),
    staleTime: 10_000,
  });
  const has = (video.data as { count: number } | undefined)?.count ? true : false;
  return (
    <>
      <button onClick={() => download.mutate({})}>Download Transcript</button>
      {has && <TranscriptPanel videoId={VIDEO} />}
    </>
  );
}

const editedRequests = (lang: string) =>
  requests.filter((r) => r.includes("edited_only=true") && r.includes(`language=${lang}`));

beforeEach(() => {
  requests = [];
  downloaded = false;
  editedCount = { ar: 1, es: 1, en: 1 };
  Element.prototype.scrollIntoView = vi.fn();
  withLatency(() => 0);
});
afterEach(() => vi.clearAllMocks());

function renderHarness(): QueryClient {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { ...appQueryClient.getDefaultOptions().queries },
      mutations: { retry: false },
    },
  });
  const orig = queryClient.cancelQueries.bind(queryClient);
  queryClient.cancelQueries = ((f?: unknown, o?: unknown) => {
    console.log("CANCEL", JSON.stringify(f));
    return orig(f as never, o as never);
  }) as never;
  render(
    <QueryClientProvider client={queryClient}>
      <Harness />
    </QueryClientProvider>
  );
  return queryClient;
}

/** Serves every request through `route` after the latency `latency(endpoint)` asks for. */
function withLatency(latency: (endpoint: string) => number): void {
  mockedApiFetch.mockImplementation(async (endpoint: string) => {
    requests.push(endpoint);
    const wait = latency(endpoint);
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    return route(endpoint) as never;
  });
}

const expandPanel = async () =>
  fireEvent.click(await screen.findByRole("button", { name: /Show transcript/ }));

const selectTab = (code: string) =>
  fireEvent.click(document.getElementById(`tab-${code}`) as HTMLElement);

describe("edited segments after an in-page download", () => {
  it("asks for the edited list on mount, on a language switch, and after a correction", async () => {
    renderHarness();
    fireEvent.click(screen.getByRole("button", { name: "Download Transcript" }));
    await waitFor(() => expect(editedRequests("ar").length).toBe(1));
    await expandPanel();
    await screen.findByRole("button", { name: "Corrected (1) segments" });

    selectTab("es");
    await waitFor(() => expect(editedRequests("es").length).toBe(1));
    selectTab("en");
    await waitFor(() => expect(editedRequests("en").length).toBe(1));
    await screen.findByRole("button", { name: "Corrected (1) segments" });

    // Correct a second en segment: the edited list is read again and the count follows
    fireEvent.click(await screen.findByRole("button", { name: "Edit segment 1013" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "Edit segment text" }), {
      target: { value: "Placeholder fixed" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(editedRequests("en").length).toBe(2));
    await screen.findByRole("button", { name: "Corrected (2) segments" });
  });

  it("reads the edited list when the panel mounts while the download is still running", async () => {
    withLatency((e) => (e.includes("/download") ? 600 : e.includes("edited_only") ? 150 : 40));
    const queryClient = renderHarness();
    fireEvent.click(screen.getByRole("button", { name: "Download Transcript" }));
    await new Promise((r) => setTimeout(r, 100));
    // The server has stored the first language; a focus refetch of the video shows the panel
    downloaded = true;
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["video", VIDEO] });
    });
    await expandPanel();
    await screen.findByRole("button", { name: "Corrected (1) segments" });
  });

  it("reads the edited list again when a language is left mid-read and returned to", async () => {
    withLatency((e) => (e.includes("edited_only") ? 400 : 20));
    renderHarness();
    fireEvent.click(screen.getByRole("button", { name: "Download Transcript" }));
    await waitFor(() => expect(editedRequests("ar").length).toBe(1));
    selectTab("es");
    await waitFor(() => expect(editedRequests("es").length).toBe(1));
    selectTab("ar");
    await expandPanel();
    await screen.findByRole("button", { name: "Corrected (1) segments" });
  });
});
