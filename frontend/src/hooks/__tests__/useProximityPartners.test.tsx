import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../api/graph";
import type { ProximityPairStatus, ProximityPartner, ProximityPartnerPage } from "../../api/graph";

const fetchPartners = vi.fn();
const fetchPair = vi.fn();
vi.mock("../../api/graph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/graph")>()),
  fetchProximityPartners: (...args: unknown[]) => fetchPartners(...args),
  fetchProximityPair: (...args: unknown[]) => fetchPair(...args),
}));

import {
  PARTNER_PAGE_SIZE,
  useProximityPair,
  useProximityPairs,
  useProximityPartners,
} from "../useProximityPartners";

/** Timers fire state updates, so they advance inside `act`. */
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

const partner = (id: string): ProximityPartner => ({
  entity_id: id,
  name: `Partner ${id}`,
  entity_type: "person",
  node_key: `entity:${id}`,
  video_count: 2,
  closest_gap_seconds: 3,
  verdict: null,
  updating: false,
});

function page(items: ProximityPartner[], pending = 0): ProximityPartnerPage {
  return {
    summary: {
      entity_id: "seed",
      settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
      state: "partners",
      at_window: items.length,
      matched: items.length,
      shown: 0,
      max_video_count: 2,
      pending_transcripts: pending,
      failed_transcripts: 0,
    },
    items,
    limit: 25,
    offset: 0,
    total: items.length,
  };
}

describe("useProximityPartners", () => {
  beforeEach(() => {
    fetchPartners.mockReset();
  });

  it("fetches one page of 25 by entity and settings", async () => {
    fetchPartners.mockResolvedValue(page([partner("p1")]));
    const { result } = renderHook(
      () => useProximityPartners({ entity: "seed", settings: DEFAULT_PROXIMITY_REQUEST }),
      { wrapper: wrapper() },
    );
    await waitFor(() => expect(result.current.page).toBeDefined());
    expect(fetchPartners).toHaveBeenCalledWith(
      { entity: "seed", settings: DEFAULT_PROXIMITY_REQUEST, limit: PARTNER_PAGE_SIZE, offset: 0 },
      expect.anything(),
    );
    expect(PARTNER_PAGE_SIZE).toBe(25);
    expect(result.current.page?.items).toHaveLength(1);
  });

  it("keys the cache by settings, limit and offset", async () => {
    fetchPartners.mockResolvedValue(page([partner("p1")]));
    const { rerender } = renderHook(
      (props: { offset: number; window: 15 | 30 }) =>
        useProximityPartners({
          entity: "seed",
          settings: { ...DEFAULT_PROXIMITY_REQUEST, window: props.window },
          offset: props.offset,
        }),
      { wrapper: wrapper(), initialProps: { offset: 0, window: 30 } },
    );
    await waitFor(() => expect(fetchPartners).toHaveBeenCalledTimes(1));
    rerender({ offset: 25, window: 30 });
    await waitFor(() => expect(fetchPartners).toHaveBeenCalledTimes(2));
    expect(fetchPartners.mock.calls[1]![0]).toMatchObject({ offset: 25 });
    rerender({ offset: 25, window: 15 });
    await waitFor(() => expect(fetchPartners).toHaveBeenCalledTimes(3));
    expect(fetchPartners.mock.calls[2]![0].settings.window).toBe(15);
    rerender({ offset: 25, window: 30 });
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchPartners).toHaveBeenCalledTimes(3); // cached
  });

  it("does not fetch while disabled or without an entity", async () => {
    const { result } = renderHook(
      () => useProximityPartners({ entity: null, settings: DEFAULT_PROXIMITY_REQUEST }),
      { wrapper: wrapper() },
    );
    renderHook(
      () => useProximityPartners({ entity: "seed", settings: DEFAULT_PROXIMITY_REQUEST, enabled: false }),
      { wrapper: wrapper() },
    );
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchPartners).not.toHaveBeenCalled();
    expect(result.current.page).toBeUndefined();
  });

  it("reports an error and refetches on request", async () => {
    fetchPartners.mockRejectedValueOnce(new Error("boom")).mockResolvedValue(page([]));
    const { result } = renderHook(
      () => useProximityPartners({ entity: "seed", settings: DEFAULT_PROXIMITY_REQUEST }),
      { wrapper: wrapper() },
    );
    await waitFor(() => expect(result.current.isError).toBe(true));
    result.current.refetch();
    await waitFor(() => expect(result.current.page).toBeDefined());
  });

  describe("polling (fake timers)", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("re-polls every 3 s while transcripts are pending, then stops", async () => {
      fetchPartners.mockResolvedValueOnce(page([], 2)).mockResolvedValue(page([]));
      renderHook(() => useProximityPartners({ entity: "seed", settings: DEFAULT_PROXIMITY_REQUEST }), {
        wrapper: wrapper(),
      });
      await advance(0);
      await advance(3000);
      expect(fetchPartners).toHaveBeenCalledTimes(2);
      await advance(30000);
      expect(fetchPartners).toHaveBeenCalledTimes(2);
    });
  });
});

const pairStatus = (
  b: string,
  overrides: Partial<ProximityPairStatus> = {},
): ProximityPairStatus => ({
  entity_id: "seed",
  partner_id: b,
  settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
  partner: partner(b),
  matches: true,
  pending_transcripts: 0,
  failed_transcripts: 0,
  ...overrides,
});

describe("useProximityPairs", () => {
  beforeEach(() => {
    fetchPair.mockReset();
  });

  it("returns the same array across an unrelated re-render", async () => {
    fetchPair.mockImplementation(async ({ b }: { b: string }) => pairStatus(b));
    const pairs = [{ a: "seed", b: "p1" }];
    const { result, rerender } = renderHook(
      (_props: { unrelated: number }) => useProximityPairs(pairs, DEFAULT_PROXIMITY_REQUEST),
      { wrapper: wrapper(), initialProps: { unrelated: 0 } },
    );
    await waitFor(() => expect(result.current[0]).toBeDefined());
    const settled = result.current;
    rerender({ unrelated: 1 });
    expect(result.current).toBe(settled);
  });
});

describe("useProximityPair", () => {
  beforeEach(() => {
    fetchPair.mockReset();
  });

  it("reads the pair under the settings, and does not fetch without both entities or while disabled", async () => {
    fetchPair.mockResolvedValue(pairStatus("p1"));
    const { result } = renderHook(
      () => useProximityPair({ a: "seed", b: "p1", settings: DEFAULT_PROXIMITY_REQUEST }),
      { wrapper: wrapper() },
    );
    await waitFor(() => expect(result.current.status).toBeDefined());
    expect(fetchPair).toHaveBeenCalledWith(
      { a: "seed", b: "p1", settings: DEFAULT_PROXIMITY_REQUEST },
      expect.anything(),
    );

    fetchPair.mockClear();
    renderHook(() => useProximityPair({ a: "seed", b: null, settings: DEFAULT_PROXIMITY_REQUEST }), {
      wrapper: wrapper(),
    });
    renderHook(
      () => useProximityPair({ a: "seed", b: "p1", settings: DEFAULT_PROXIMITY_REQUEST, enabled: false }),
      { wrapper: wrapper() },
    );
    await new Promise((r) => setTimeout(r, 20));
    expect(fetchPair).not.toHaveBeenCalled();
  });

  it("does not show one setting's answer while another's loads", async () => {
    fetchPair.mockResolvedValueOnce(pairStatus("p1")).mockReturnValue(new Promise(() => undefined));
    const { result, rerender } = renderHook(
      (props: { window: 15 | 30 }) =>
        useProximityPair({ a: "seed", b: "p1", settings: { ...DEFAULT_PROXIMITY_REQUEST, window: props.window } }),
      { wrapper: wrapper(), initialProps: { window: 30 } },
    );
    await waitFor(() => expect(result.current.status).toBeDefined());
    rerender({ window: 15 });
    expect(result.current.status).toBeUndefined();
    expect(result.current.isLoading).toBe(true);
  });

  describe("polling (fake timers)", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it.each([
      ["its partner is updating", { partner: { ...partner("p1"), updating: true } }],
      ["its transcripts are pending", { partner: null, pending_transcripts: 2 }],
    ])("re-polls every 3 s while %s, then stops", async (_label, pending) => {
      fetchPair.mockResolvedValueOnce(pairStatus("p1", pending)).mockResolvedValue(pairStatus("p1"));
      renderHook(() => useProximityPair({ a: "seed", b: "p1", settings: DEFAULT_PROXIMITY_REQUEST }), {
        wrapper: wrapper(),
      });
      await advance(0);
      await advance(3000);
      expect(fetchPair).toHaveBeenCalledTimes(2);
      await advance(30000);
      expect(fetchPair).toHaveBeenCalledTimes(2);
    });

    it("does not poll for failed transcripts alone", async () => {
      fetchPair.mockResolvedValue(pairStatus("p1", { failed_transcripts: 3 }));
      renderHook(() => useProximityPair({ a: "seed", b: "p1", settings: DEFAULT_PROXIMITY_REQUEST }), {
        wrapper: wrapper(),
      });
      await advance(0);
      await advance(10000);
      expect(fetchPair).toHaveBeenCalledTimes(1);
    });
  });
});

describe("useProximityPairs", () => {
  beforeEach(() => {
    fetchPair.mockReset();
  });

  it("returns each pair's status aligned with the pairs, undefined while unknown, and a stable array", async () => {
    fetchPair.mockImplementation(({ b }: { b: string }) =>
      Promise.resolve(pairStatus(b, b === "p2" ? { partner: null, matches: false } : {})),
    );
    const pairs = [
      { a: "seed", b: "p1" },
      { a: "seed", b: "p2" },
    ];
    const { result, rerender } = renderHook(() => useProximityPairs(pairs, DEFAULT_PROXIMITY_REQUEST), {
      wrapper: wrapper(),
    });
    expect(result.current).toEqual([undefined, undefined]);
    await waitFor(() => expect(result.current[1]).toBeDefined());
    expect(result.current[0]).toMatchObject({ partner_id: "p1", matches: true });
    expect(result.current[1]).toMatchObject({ partner: null, matches: false });

    const settled = result.current;
    rerender();
    expect(result.current).toBe(settled);
  });
});
