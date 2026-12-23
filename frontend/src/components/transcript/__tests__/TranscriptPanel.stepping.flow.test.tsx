/**
 * Feature 126, SC-003: the badge, the step lists and the counts agree.
 *
 * Unlike TranscriptPanel.stepping.test.tsx this suite stubs no hook. Only the
 * network (apiFetch) and two browser-environment hooks are mocked, so the real
 * TranscriptPanel, TranscriptSegments, useEditedSegments, useTranscriptSegments
 * and CorrectionBadge run against one data set, served consistently for both the
 * segment list and the edited_only list (as the real endpoint does).
 *
 * `routeApi` and `FIXTURE` are shared so later flow tests (position and counts
 * after an edit) can extend this file.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "../../../api/config";
import type { TranscriptSegment } from "../../../types/transcript";
import { TranscriptPanel } from "../TranscriptPanel";

vi.mock("../../../api/config", () => ({ apiFetch: vi.fn() }));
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

/**
 * The server's record of one segment: how many corrections are in effect (a
 * stack, as the undo model has it) and how many history records exist.
 */
interface ServerSegment {
  id: number;
  start_time: number;
  /** Corrections in effect, oldest first. */
  active: string[];
  /** History records, reverts included. */
  records: number;
}

/**
 * One transcript holding every state. The expected state of each segment is
 * written out so the test compares the app against the fixture's intent, not
 * against its own rule. Segment 8 starts between segments 3 and 4, so a sort
 * by id instead of start time would show.
 */
const FIXTURE: Array<{
  id: number;
  start: number;
  active: number;
  records: number;
  expected: "corrected" | "reverted" | null;
}> = [
  { id: 1, start: 0, active: 0, records: 0, expected: null }, // never touched
  { id: 2, start: 10, active: 1, records: 1, expected: "corrected" }, // corrected once
  { id: 3, start: 20, active: 1, records: 3, expected: "corrected" }, // corrected twice, reverted once
  { id: 8, start: 25, active: 0, records: 2, expected: "reverted" }, // corrected, then reverted
  { id: 4, start: 30, active: 0, records: 2, expected: "reverted" }, // corrected, then reverted to the original
  { id: 5, start: 40, active: 1, records: 1, expected: "corrected" }, // cross-segment pair, first half
  { id: 6, start: 50, active: 1, records: 1, expected: "corrected" }, // cross-segment pair, second half
  { id: 7, start: 60, active: 0, records: 0, expected: null },
  { id: 9, start: 70, active: 0, records: 0, expected: null },
];

/** The fake server. Reset before every test; the POST routes mutate it. */
let server: ServerSegment[] = [];
let failWrites = false;
let writes = 0;

function seedServer(): void {
  server = FIXTURE.map((f) => ({
    id: f.id,
    start_time: f.start,
    active: Array.from({ length: f.active }, (_, i) => `Placeholder correction ${f.id}.${i}`),
    records: f.records,
  }));
  failWrites = false;
  writes = 0;
}

const originalText = (id: number) => `Placeholder text ${id}`;
const effectiveText = (s: ServerSegment) => s.active.at(-1) ?? originalText(s.id);

function toSegment(s: ServerSegment): TranscriptSegment {
  return {
    id: s.id,
    start_time: s.start_time,
    end_time: s.start_time + 10,
    duration: 10,
    text: effectiveText(s),
    has_correction: s.active.length > 0,
    corrected_at: s.active.length > 0 ? "2024-01-15T10:00:00Z" : null,
    correction_count: s.records,
  };
}

const byStart = (a: { start: number }, b: { start: number }) => a.start - b.start;

/** Ids with the given state, in transcript (start_time) order. */
const idsOf = (state: "corrected" | "reverted" | "edited"): number[] =>
  [...FIXTURE]
    .sort(byStart)
    .filter((f) => (state === "edited" ? f.expected !== null : f.expected === state))
    .map((f) => f.id);

/** Serves the languages, the segment list and the edited_only list, and applies writes. */
function routeApi(endpoint: string, options?: { method?: string; body?: unknown }): unknown {
  const url = new URL(endpoint, "http://test");
  const write = /\/transcript\/segments\/(\d+)\/corrections(\/revert(-preview)?)?$/.exec(url.pathname);
  if (write) {
    const target = server.find((s) => s.id === Number(write[1]));
    if (!target) throw new Error(`No segment ${write[1]}`);
    if (write[3]) {
      return {
        data: {
          target: target.active.length > 1 ? "previous_correction" : "original",
          text: target.active.at(-2) ?? originalText(target.id),
        },
      };
    }
    writes += 1;
    if (failWrites) throw new Error("The server refused the write");
    if (write[2]) {
      if (target.active.length === 0) throw new Error("Nothing to revert");
      target.active.pop();
    } else {
      const body = JSON.parse(String(options?.body)) as { corrected_text: string };
      target.active.push(body.corrected_text);
    }
    target.records += 1;
    return {
      data: {
        correction: { corrected_at: "2024-02-01T00:00:00Z" },
        segment_state: {
          has_correction: target.active.length > 0,
          effective_text: effectiveText(target),
        },
      },
    };
  }
  if (url.pathname.endsWith("/transcript/languages")) {
    return {
      data: [
        {
          language_code: "en",
          language_name: "English",
          transcript_type: "manual",
          is_translatable: true,
          downloaded_at: "2024-01-01T00:00:00Z",
        },
      ],
    };
  }
  if (url.pathname.endsWith("/transcript/segments")) {
    const editedOnly = url.searchParams.get("edited_only") === "true";
    const offset = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number(url.searchParams.get("limit") ?? "50");
    const all = [...server]
      .sort((a, b) => a.start_time - b.start_time)
      .map(toSegment)
      .filter((s) => !editedOnly || s.has_correction || s.correction_count > 0);
    return {
      data: all.slice(offset, offset + limit),
      pagination: { total: all.length, offset, limit, has_more: offset + limit < all.length },
    };
  }
  throw new Error(`Unrouted request in flow test: ${endpoint}`);
}

function renderPanel() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <TranscriptPanel videoId={VIDEO} initialLanguage="en" />
    </QueryClientProvider>
  );
}

/** What the row's own badge says. */
function badgeState(row: Element): "corrected" | "reverted" | null {
  if (row.querySelector('[aria-label="Corrected segment"]')) return "corrected";
  if (row.querySelector('[title^="Back to the original text"]')) return "reverted";
  return null;
}

const rowIds = (): number[] =>
  Array.from(document.querySelectorAll("[data-segment-id]")).map((r) =>
    Number((r as HTMLElement).dataset["segmentId"])
  );

const highlightedId = (): number | null => {
  const row = document.querySelector("[data-segment-id].bg-yellow-100");
  return row ? Number((row as HTMLElement).dataset["segmentId"]) : null;
};

/** Chooses a state, steps through it once around, and returns the ids reached in order. */
async function walk(label: string, count: number): Promise<number[]> {
  fireEvent.click(await screen.findByRole("button", { name: `${label} (${count}) segments` }));
  await waitFor(() => expect(highlightedId()).not.toBeNull());
  const visited = [highlightedId() as number];
  const noun = label.toLowerCase();
  for (let i = 1; i < count; i++) {
    const previous = highlightedId();
    fireEvent.click(screen.getByRole("button", { name: `Next ${noun} segment` }));
    await waitFor(() => {
      expect(highlightedId()).not.toBeNull();
      expect(highlightedId()).not.toBe(previous);
    });
    visited.push(highlightedId() as number);
  }
  // Back to the first: clear so the next state starts fresh
  fireEvent.click(screen.getByRole("button", { name: `${label} (${count}) segments` }));
  await waitFor(() => expect(highlightedId()).toBeNull());
  return visited;
}

beforeEach(() => {
  vi.clearAllMocks();
  Element.prototype.scrollIntoView = vi.fn();
  seedServer();
  mockedApiFetch.mockImplementation(
    async (endpoint: string, options?: RequestInit) => routeApi(endpoint, options) as never
  );
});

afterEach(() => {
  vi.useRealTimers();
});

describe("Segment-state agreement (SC-003)", () => {
  it("gives every segment the badge its fixture intends", async () => {
    renderPanel();
    await screen.findByRole("button", { name: /^Corrected \(\d+\) segments$/ });
    await waitFor(() => expect(rowIds()).toHaveLength(FIXTURE.length));
    for (const { id, expected } of FIXTURE) {
      const row = document.querySelector(`[data-segment-id="${id}"]`) as Element;
      expect(badgeState(row), `segment ${id}`).toBe(expected);
    }
    // Rows are in transcript order, which is not id order
    expect(rowIds()).toEqual([...FIXTURE].sort(byStart).map((f) => f.id));
  });

  it("counts equal the badges, and corrected plus reverted equals edited", async () => {
    renderPanel();
    await waitFor(() => expect(rowIds()).toHaveLength(FIXTURE.length));
    const rows = rowIds().map((id) => document.querySelector(`[data-segment-id="${id}"]`) as Element);
    const corrected = rows.filter((r) => badgeState(r) === "corrected").length;
    const reverted = rows.filter((r) => badgeState(r) === "reverted").length;

    expect(
      await screen.findByRole("button", { name: `Corrected (${corrected}) segments` })
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Reverted (${reverted}) segments` })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: `Edited (${corrected + reverted}) segments` })
    ).toBeInTheDocument();
    // The cross-segment pair counts twice, in Corrected
    expect(corrected).toBe(4);
    expect(reverted).toBe(2);
  });

  it("a segment is in a state's step list exactly when its badge says so", async () => {
    renderPanel();
    await waitFor(() => expect(rowIds()).toHaveLength(FIXTURE.length));
    const badgeIds = (state: "corrected" | "reverted") =>
      rowIds().filter(
        (id) => badgeState(document.querySelector(`[data-segment-id="${id}"]`) as Element) === state
      );

    const corrected = await walk("Corrected", idsOf("corrected").length);
    const reverted = await walk("Reverted", idsOf("reverted").length);
    const edited = await walk("Edited", idsOf("edited").length);

    expect(corrected).toEqual(badgeIds("corrected"));
    expect(reverted).toEqual(badgeIds("reverted"));
    // Edited interleaves both, in transcript order, and omits untouched segments
    expect(edited).toEqual(idsOf("edited"));
    expect(edited.indexOf(8)).toBeLessThan(edited.indexOf(4)); // start_time order, not id order
    for (const { id, expected } of FIXTURE) {
      expect(edited.includes(id), `segment ${id}`).toBe(expected !== null);
    }
  });

  it("asks the server for the edited list once, in a single request", async () => {
    renderPanel();
    await screen.findByRole("button", { name: /^Corrected \(\d+\) segments$/ });
    const editedCalls = mockedApiFetch.mock.calls.filter(([e]) =>
      String(e).includes("edited_only=true")
    );
    expect(editedCalls).toHaveLength(1);
    expect(within(screen.getByRole("group", { name: "Show segments by edit state" })).getAllByRole("button"))
      .toHaveLength(3);
  });
});

// --- SC-004 / FR-012: counts stay true across edits, with no reload ---------------------------

/** Asserts the offered buttons: a count of 0 is never offered, Edited only when both are. */
async function expectCounts(corrected: number, reverted: number): Promise<void> {
  const name = (label: string, n: number) => `${label} (${n}) segments`;
  await waitFor(() => {
    for (const [label, n] of [
      ["Corrected", corrected],
      ["Reverted", reverted],
    ] as const) {
      if (n > 0) {
        expect(screen.getByRole("button", { name: name(label, n) })).toBeInTheDocument();
      } else {
        expect(screen.queryByRole("button", { name: new RegExp(`^${label} \\(`) })).toBeNull();
      }
    }
    if (corrected > 0 && reverted > 0) {
      expect(
        screen.getByRole("button", { name: name("Edited", corrected + reverted) })
      ).toBeInTheDocument();
    } else {
      expect(screen.queryByRole("button", { name: /^Edited \(/ })).toBeNull();
    }
  });
}

async function editSegment(id: number, text: string): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name: `Edit segment ${id}` }));
  fireEvent.change(await screen.findByRole("textbox", { name: "Edit segment text" }), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
}

async function revertSegment(id: number): Promise<void> {
  fireEvent.click(await screen.findByRole("button", { name: `Revert correction for segment ${id}` }));
  const confirm = await screen.findByRole("button", { name: /confirm/i });
  await waitFor(() => expect(confirm).toBeEnabled()); // enabled once the revert preview has loaded
  fireEvent.click(confirm);
}

const editedListReads = () =>
  mockedApiFetch.mock.calls.filter(([e]) => String(e).includes("edited_only=true")).length;

describe("Counts after an edit (SC-004, FR-012)", () => {
  beforeEach(async () => {
    renderPanel();
    await expectCounts(4, 2);
    await waitFor(() => expect(rowIds()).toHaveLength(FIXTURE.length));
  });

  it("correcting an untouched segment adds one to Corrected", async () => {
    await editSegment(1, "Placeholder fix");
    await expectCounts(5, 2);
    expect(badgeState(document.querySelector('[data-segment-id="1"]') as Element)).toBe("corrected");
  });

  it("correcting an already corrected segment leaves the counts alone", async () => {
    const reads = editedListReads();
    await editSegment(2, "Placeholder second fix");
    await waitFor(() => expect(editedListReads()).toBe(reads + 1)); // re-read after the server confirmed
    await expectCounts(4, 2);
  });

  it("a partial revert leaves the segment Corrected, so the counts do not change", async () => {
    await editSegment(2, "Placeholder second fix");
    await waitFor(() => expect(server.find((s) => s.id === 2)?.active).toHaveLength(2));
    await revertSegment(2);
    await waitFor(() => expect(server.find((s) => s.id === 2)?.active).toHaveLength(1));
    await expectCounts(4, 2);
    expect(badgeState(document.querySelector('[data-segment-id="2"]') as Element)).toBe("corrected");
  });

  it("a full revert moves the segment from Corrected to Reverted", async () => {
    await revertSegment(5);
    await expectCounts(3, 3);
    expect(badgeState(document.querySelector('[data-segment-id="5"]') as Element)).toBe("reverted");
  });

  it("re-correcting a reverted segment moves it from Reverted to Corrected", async () => {
    await editSegment(4, "Placeholder again");
    await expectCounts(5, 1);
    expect(badgeState(document.querySelector('[data-segment-id="4"]') as Element)).toBe("corrected");
  });

  it("a failed edit leaves the counts as they were", async () => {
    failWrites = true;
    const reads = editedListReads();
    await editSegment(1, "Placeholder fix");
    await waitFor(() => expect(writes).toBe(1));
    await screen.findByRole("alert");
    await expectCounts(4, 2);
    expect(editedListReads()).toBe(reads); // a failed write changes nothing, so nothing is re-read
  });

  it("reverting the current match while stepping moves to the next match, and the counter shrinks", async () => {
    fireEvent.click(await screen.findByRole("button", { name: "Corrected (4) segments" }));
    await waitFor(() => expect(highlightedId()).toBe(2));
    const next = screen.getByRole("button", { name: "Next corrected segment" });
    fireEvent.click(next);
    fireEvent.click(next);
    await waitFor(() => expect(highlightedId()).toBe(5)); // 3 of 4
    expect(screen.getByText("3 of 4")).toBeInTheDocument();

    await revertSegment(5);
    await expectCounts(3, 3);
    await waitFor(() => expect(highlightedId()).toBe(6));
    expect(screen.getByText("3 of 3")).toBeInTheDocument();
  });

  it("announces the new counts once the server has confirmed", async () => {
    await editSegment(1, "Placeholder fix");
    await expectCounts(5, 2);
    await waitFor(() =>
      expect(screen.getByTestId("step-announcement")).toHaveTextContent("Corrected 5, Reverted 2")
    );
  });
});
