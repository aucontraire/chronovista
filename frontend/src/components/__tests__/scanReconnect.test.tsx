/**
 * A scan outlives the page that started it. These tests run the real pages,
 * hooks and watcher against a fake server standing in for `apiFetch`.
 */

import { render, screen, fireEvent, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  MemoryRouter,
  Routes,
  Route,
  useNavigate,
  useParams,
  type NavigateFunction,
} from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";

import { apiFetch } from "../../api/config";
import type { ScanJob, ScanJobKind } from "../../api/entityMentions";
import { SCAN_LOST_MESSAGE } from "../../lib/scanJobs";
import { EntityDetailPage } from "../../pages/EntityDetailPage";
import { recordSeenScan, useScanStore } from "../../stores/scanStore";
import { EntityMentionsPanel } from "../EntityMentionsPanel";
import { ScanJobWatcher } from "../ScanJobWatcher";

vi.mock("../../api/config", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/config")>()),
  apiFetch: vi.fn(),
}));

// ---------------------------------------------------------------------------
// Fake server
// ---------------------------------------------------------------------------

let jobs: Map<string, ScanJob>;
let jobCount: number;
/** Lookups fail while true. */
let down: boolean;
let launchFailure: number | null;
let holdEntityDetail: boolean;
/** When set, the next lookup waits for `release` and answers as of now. */
let holdNextLookup: boolean;
let release: () => void;

function startJob(kind: ScanJobKind, targetId: string): ScanJob {
  jobCount += 1;
  const job: ScanJob = {
    job_id: `job-${jobCount}`,
    kind,
    target_id: targetId,
    status: "running",
    result: null,
    error: null,
    started_at: `2026-01-01T00:00:0${jobCount}Z`,
    finished_at: null,
  };
  jobs.set(`${kind}:${targetId}`, job);
  return job;
}

function succeed(
  kind: ScanJobKind,
  targetId: string,
  count = 3,
  dryRun = false,
  failedBatches = 0
) {
  const job = jobs.get(`${kind}:${targetId}`)!;
  jobs.set(`${kind}:${targetId}`, {
    ...job,
    status: "succeeded",
    result: {
      segments_scanned: 10,
      mentions_found: count,
      mentions_skipped: 0,
      unique_entities: count,
      unique_videos: count,
      duration_seconds: 1,
      dry_run: dryRun,
      failed_batches: failedBatches,
    },
  });
}

function fail(kind: ScanJobKind, targetId: string, error: string) {
  const job = jobs.get(`${kind}:${targetId}`)!;
  jobs.set(`${kind}:${targetId}`, { ...job, status: "failed", error });
}

async function fakeApi(url: string, options?: { method?: string }) {
  const scan = /^\/(entities|videos)\/([^/]+)\/(scan|scan-entities)$/.exec(url);
  if (scan) {
    const kind: ScanJobKind = scan[1] === "entities" ? "entity" : "video";
    const id = scan[2]!;
    const current = jobs.get(`${kind}:${id}`) ?? null;
    if (options?.method === "POST") {
      const status =
        launchFailure ?? (current?.status === "running" ? 409 : null);
      if (status !== null) throw { type: "server", message: "no", status };
      return { data: startJob(kind, id) };
    }
    if (down) throw new TypeError("fetch failed");
    if (holdNextLookup) {
      holdNextLookup = false;
      await new Promise<void>((resolve) => (release = resolve));
    }
    return { data: current };
  }
  const detail = /^\/entities\/([^/]+)$/.exec(url);
  if (detail && !holdEntityDetail) {
    return {
      data: {
        entity_id: detail[1],
        canonical_name: "Sample Entity",
        entity_type: "person",
        description: null,
        status: "active",
        mention_count: 0,
        video_count: 0,
        by_source: {},
        aliases: [],
        exclusion_patterns: [],
      },
    };
  }
  return new Promise(() => {});
}

// ---------------------------------------------------------------------------
// App harness
// ---------------------------------------------------------------------------

let navigate: NavigateFunction;

function CaptureNavigate() {
  navigate = useNavigate();
  return null;
}

function VideoRoute() {
  const { videoId } = useParams<{ videoId: string }>();
  return (
    <EntityMentionsPanel
      videoId={videoId!}
      entities={[]}
      isLoading={false}
      hasTranscript
    />
  );
}

function openApp(path: string, { strict = false } = {}) {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const app = (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <CaptureNavigate />
        <ScanJobWatcher />
        <Routes>
          <Route path="/entities/:entityId" element={<EntityDetailPage />} />
          <Route path="/videos/:videoId" element={<VideoRoute />} />
          <Route path="/other" element={<p>Elsewhere</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(strict ? <StrictMode>{app}</StrictMode> : app);
  const refreshes = (key: unknown[]) =>
    invalidate.mock.calls.filter(
      (call) => JSON.stringify(call[0]?.queryKey) === JSON.stringify(key)
    ).length;
  return { ...view, invalidate, refreshes };
}

/** What a reload keeps: the server and localStorage, nothing in memory. */
function reload(view: { unmount: () => void }, path: string) {
  view.unmount();
  useScanStore.setState({ running: {} });
  return openApp(path);
}

const tick = (ms = 10) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

async function go(path: string) {
  act(() => void navigate(path));
  await tick();
}

const A = "/entities/entity-a";
const B = "/entities/entity-b";
const VIDEO = "/videos/video-1";

const button = () =>
  screen.getByRole("button", { name: /scan for (entity )?mentions|scanning/i });

async function clickScan() {
  fireEvent.click(button());
  await tick();
}

const found = (count: number) => `Scan complete. Found in ${count} videos.`;
const message = () => screen.queryByText(/scan complete|scan incomplete|scan stopped/i);

function expectScanning() {
  expect(button()).toHaveTextContent("Scanning...");
  expect(button()).toBeDisabled();
}

function expectIdle() {
  expect(button()).toBeEnabled();
  expect(screen.queryByText(/scanning/i)).not.toBeInTheDocument();
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.mocked(apiFetch).mockReset().mockImplementation(fakeApi as typeof apiFetch);
  jobs = new Map();
  jobCount = 0;
  down = false;
  launchFailure = null;
  holdEntityDetail = false;
  holdNextLookup = false;
  localStorage.clear();
  useScanStore.setState({ running: {} });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("coming back to a scan", () => {
  it("shows it still running after leaving the page", async () => {
    openApp(A);
    await tick();
    await clickScan();
    expectScanning();

    await go("/other");
    await go(A);
    expectScanning();

    succeed("entity", "entity-a");
    await tick(2100);
    expectIdle();
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });

  it.each([
    ["entity", "entity-a", A, found(3)],
    ["video", "video-1", VIDEO, "Scan complete. 3 entities found in this video."],
  ] as const)(
    "finds a running %s scan after a reload",
    async (kind, id, path, text) => {
      const view = openApp(path);
      await tick();
      await clickScan();
      reload(view, path);
      await tick();
      expectScanning();

      succeed(kind, id);
      await tick(2100);
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  );

  it("shows a result that arrived meanwhile, refreshes, and does not repeat it", async () => {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a");
    const view = openApp(A);
    await tick();
    expect(screen.getByText(found(3))).toBeInTheDocument();
    expect(view.refreshes(["entity-detail", "entity-a"])).toBe(1);

    await go("/other");
    await go(A);
    expect(message()).not.toBeInTheDocument();

    const next = reload(view, A);
    await tick();
    expect(message()).not.toBeInTheDocument();
    expect(next.invalidate).not.toHaveBeenCalled();
  });

  it.each([
    ["entity", "on the page", "entity-a", A, ["entity-detail", "entity-a"]],
    ["entity", "while away", "entity-a", A, ["entity-detail", "entity-a"]],
    ["video", "on the page", "video-1", VIDEO, ["video-entities", "video-1"]],
    ["video", "while away", "video-1", VIDEO, ["video-entities", "video-1"]],
  ] as const)(
    "shows a failed %s scan (%s) and refreshes once",
    async (kind, where, id, path, key) => {
      const view = openApp(path);
      await tick();
      await clickScan();
      if (where === "while away") await go("/other");
      fail(kind, id, "Sample failure");
      await tick(2100);
      if (where === "while away") await go(path);

      expect(screen.getByRole("alert")).toHaveTextContent("Sample failure");
      expect(view.refreshes([...key])).toBe(1);
    }
  );

  it("keeps two running scans on their own pages", async () => {
    openApp(A);
    await tick();
    await clickScan();
    await go(B);
    expectIdle();
    await clickScan();

    succeed("entity", "entity-a", 11);
    await tick(2100);
    expectScanning();
    expect(message()).not.toBeInTheDocument();

    succeed("entity", "entity-b", 22);
    await tick(2100);
    expect(screen.getByText(found(22))).toBeInTheDocument();
    expect(screen.queryByText(found(11))).not.toBeInTheDocument();

    await go(A);
    expect(screen.getByText(found(11))).toBeInTheDocument();
    expect(screen.queryByText(found(22))).not.toBeInTheDocument();
  });
});

describe("a partly failed scan", () => {
  it.each([
    [
      "entity",
      "entity-a",
      A,
      ["entity-detail", "entity-a"],
      "Found in 3 videos so far.",
    ],
    [
      "video",
      "video-1",
      VIDEO,
      ["video-entities", "video-1"],
      "3 entities found so far.",
    ],
  ] as const)(
    "on the %s page: refreshes, is shown once and can be dismissed",
    async (kind, id, path, key, text) => {
      const view = openApp(path);
      await tick();
      await clickScan();
      succeed(kind, id, 3, false, 2);
      await tick(2100);
      expect(message()).toHaveTextContent(text);
      expect(message()).toHaveTextContent(/^Scan incomplete/);
      expect(view.refreshes([...key])).toBe(1);

      const dismiss = screen.getByRole("button", {
        name: "Dismiss scan message",
      });
      dismiss.focus();
      fireEvent.click(dismiss);
      expect(message()).not.toBeInTheDocument();
      expect(button()).toHaveFocus();

      reload(view, path);
      await tick();
      expect(message()).not.toBeInTheDocument();
    }
  );

  it("is not repeated once it has been shown", async () => {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a", 3, false, 1);
    openApp(A);
    await tick();
    expect(message()).toHaveTextContent(/^Scan incomplete/);

    await go(B);
    await go(A);
    expect(message()).not.toBeInTheDocument();
  });
});

describe("the watcher", () => {
  it("refreshes exactly once for a scan that ends with no page open", async () => {
    const view = openApp(A);
    await tick();
    await clickScan();
    await go("/other");
    succeed("entity", "entity-a");
    await tick(2100);
    expect(view.refreshes(["entity-detail", "entity-a"])).toBe(1);

    await go(A);
    expect(screen.getByText(found(3))).toBeInTheDocument();
    expect(view.refreshes(["entity-detail", "entity-a"])).toBe(1);
  });

  it("keeps polling while the document is hidden", async () => {
    const view = openApp(A);
    await tick();
    await clickScan();

    const visibility = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("hidden");
    act(() => void window.dispatchEvent(new Event("visibilitychange")));
    succeed("entity", "entity-a");
    await tick(2100);
    expect(view.refreshes(["entity-detail", "entity-a"])).toBe(1);

    visibility.mockReturnValue("visible");
    act(() => void window.dispatchEvent(new Event("visibilitychange")));
  });
});

describe("a server that goes away", () => {
  it.each(["on the page", "while away"])(
    "reports a scan lost to a restart (%s)",
    async (where) => {
      const view = openApp(A);
      await tick();
      await clickScan();
      if (where === "while away") await go("/other");
      jobs.clear();
      await tick(2100);
      if (where === "while away") await go(A);

      expect(screen.getByRole("alert")).toHaveTextContent(SCAN_LOST_MESSAGE);
      expectIdle();
      expect(view.refreshes(["entity-detail", "entity-a"])).toBe(1);
    }
  );

  it("keeps scanning through failed polls and recovers", async () => {
    openApp(A);
    await tick();
    await clickScan();
    down = true;
    await tick(6100);
    expectScanning();

    down = false;
    succeed("entity", "entity-a");
    await tick(2100);
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });
});

describe("launching", () => {
  it("is not overwritten by an older lookup that answers late", async () => {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a");
    recordSeenScan("job-1");
    holdNextLookup = true;
    openApp(A);
    await tick();
    await clickScan();

    await act(async () => release());
    await tick();
    expectScanning();
  });

  it("clears the old result and reads as scanning before the server answers", async () => {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a");
    openApp(A);
    await tick();
    expect(screen.getByText(found(3))).toBeInTheDocument();

    const held = vi.fn(() => new Promise(() => {}));
    vi.mocked(apiFetch).mockImplementation(held as typeof apiFetch);
    await clickScan();
    expectScanning();
    expect(message()).not.toBeInTheDocument();
  });

  it("attaches to the running scan on a 409, then shows its result", async () => {
    openApp(A);
    await tick();
    startJob("entity", "entity-a");
    await clickScan();
    expectScanning();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "A scan is already running for this entity."
    );

    await tick(2100);
    expect(screen.getByRole("alert")).toHaveTextContent(/already running/);

    succeed("entity", "entity-a");
    await tick(2100);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });

  it("shows a launch error only on the target it was for", async () => {
    launchFailure = 500;
    openApp(A);
    await tick();
    await clickScan();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Scan service unavailable. Please try again later."
    );

    await go(B);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await go(A);
    expect(screen.getByRole("alert")).toHaveTextContent(/unavailable/);
  });
});

describe("the result message", () => {
  async function finishedScan(path = A, options?: { strict?: boolean }) {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a");
    const view = openApp(path, options);
    await tick();
    return view;
  }

  it("stays until dismissed", async () => {
    await finishedScan();
    await tick(60_000);
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });

  it("is not repeated after going to another entity and back", async () => {
    await finishedScan();
    await go(B);
    await go(A);
    expect(screen.getByRole("heading", { name: "Sample Entity" })).toBeVisible();
    expect(message()).not.toBeInTheDocument();
  });

  it("stays through StrictMode's double effects", async () => {
    await finishedScan(A, { strict: true });
    await tick(5000);
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });

  it("is dismissed for good, with focus returning to the scan button", async () => {
    const view = await finishedScan();
    const dismiss = screen.getByRole("button", {
      name: "Dismiss scan message",
    });
    dismiss.focus();
    fireEvent.click(dismiss);
    expect(message()).not.toBeInTheDocument();
    expect(button()).toHaveFocus();

    reload(view, A);
    await tick();
    expect(message()).not.toBeInTheDocument();
  });

  it("is not counted as seen while the page is still loading", async () => {
    holdEntityDetail = true;
    const view = await finishedScan();
    expect(message()).not.toBeInTheDocument();

    holdEntityDetail = false;
    reload(view, A);
    await tick();
    expect(screen.getByText(found(3))).toBeInTheDocument();
  });

  it("is not shown for a dry run", async () => {
    startJob("entity", "entity-a");
    succeed("entity", "entity-a", 3, true);
    openApp(A);
    await tick();
    expect(message()).not.toBeInTheDocument();
    expectIdle();
  });

  it.each(["{not json", '{"a":1}'])(
    "is shown when stored history is %s",
    async (stored) => {
      localStorage.setItem("chronovista:seen-scan-jobs", stored);
      await finishedScan();
      expect(screen.getByText(found(3))).toBeInTheDocument();
      expect(localStorage.getItem("chronovista:seen-scan-jobs")).toBe(
        '["job-1"]'
      );
    }
  );

  it("is shown and dismissable when storage is unavailable", async () => {
    const blocked = () => {
      throw new Error("blocked");
    };
    vi.stubGlobal("localStorage", { getItem: blocked, setItem: blocked });
    await finishedScan();
    expect(screen.getByText(found(3))).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Dismiss scan message" })
    );
    expect(message()).not.toBeInTheDocument();
  });

  it("keeps only the latest 100 seen job ids", () => {
    for (let i = 0; i < 105; i += 1) recordSeenScan(`job-${i}`);
    const stored = JSON.parse(
      localStorage.getItem("chronovista:seen-scan-jobs")!
    ) as string[];
    expect(stored).toHaveLength(100);
    expect(stored[0]).toBe("job-5");
  });
});
