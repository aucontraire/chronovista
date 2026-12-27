import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import type { GraphSubgraph, ProximityLayerSummary } from "../../api/graph";
import { fixtureSubgraph } from "../../components/graph/__tests__/fixtures";

const fetchHood = vi.fn();
vi.mock("../../api/graph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/graph")>()),
  fetchNeighborhood: (...args: unknown[]) => fetchHood(...args),
}));

import { PENDING_REFETCH_MS } from "../usePairPassages";
import { expansionSplit, proximityRefetchInterval, useExpansions, useNeighborhood } from "../useNeighborhood";

/** Timers fire state updates, so they advance inside `act`. */
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

function summary(overrides: Partial<ProximityLayerSummary> = {}): ProximityLayerSummary {
  return {
    entity_id: "e1",
    settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
    state: "partners",
    at_window: 1,
    matched: 1,
    shown: 1,
    max_video_count: 1,
    pending_transcripts: 0,
    failed_transcripts: 0,
    ...overrides,
  };
}

const graph = (...proximity: ProximityLayerSummary[] | [undefined]): GraphSubgraph => {
  const base = fixtureSubgraph(1);
  return proximity[0] === undefined ? base : { ...base, proximity: proximity as ProximityLayerSummary[] };
};

describe("proximityRefetchInterval", () => {
  it("polls every PENDING_REFETCH_MS while any summary has pending transcripts", () => {
    expect(proximityRefetchInterval(graph(summary(), summary({ pending_transcripts: 2 })))).toBe(PENDING_REFETCH_MS);
  });

  it("stops when none are pending, and before any data or any summary", () => {
    expect(proximityRefetchInterval(graph(summary()))).toBe(false);
    expect(proximityRefetchInterval(graph(undefined))).toBe(false);
    expect(proximityRefetchInterval(undefined)).toBe(false);
  });

  it("does not poll for failing transcripts alone", () => {
    expect(proximityRefetchInterval(graph(summary({ failed_transcripts: 4 })))).toBe(false);
  });
});

describe("expansionSplit", () => {
  it("splits the room evenly, the odd one to the other layers, each at least 1 and at most 60", () => {
    expect(expansionSplit(60)).toEqual({ limit: 30, proximityLimit: 30 });
    expect(expansionSplit(61)).toEqual({ limit: 31, proximityLimit: 30 });
    expect(expansionSplit(121)).toEqual({ limit: 60, proximityLimit: 60 });
    expect(expansionSplit(250)).toEqual({ limit: 60, proximityLimit: 60 });
    expect(expansionSplit(1)).toEqual({ limit: 1, proximityLimit: 1 });
  });
});

describe("useNeighborhood polling (fake timers)", () => {
  beforeEach(() => {
    fetchHood.mockReset();
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  it("re-polls every 3 s while pending, and stops once the transcripts settle", async () => {
    fetchHood
      .mockResolvedValueOnce(graph(summary({ pending_transcripts: 2 })))
      .mockResolvedValueOnce(graph(summary({ pending_transcripts: 1 })))
      .mockResolvedValue(graph(summary()));
    renderHook(() => useNeighborhood(["e1"], { edgeTypes: ["verified", "proximity"] }), { wrapper: wrapper() });
    await advance(0);
    expect(fetchHood).toHaveBeenCalledTimes(1);
    await advance(PENDING_REFETCH_MS);
    expect(fetchHood).toHaveBeenCalledTimes(2);
    await advance(PENDING_REFETCH_MS);
    expect(fetchHood).toHaveBeenCalledTimes(3);
    await advance(10 * PENDING_REFETCH_MS);
    expect(fetchHood).toHaveBeenCalledTimes(3);
  });

  it("does not poll when nothing is pending, or when transcripts only failed", async () => {
    fetchHood.mockResolvedValue(graph(summary({ failed_transcripts: 3 })));
    renderHook(() => useNeighborhood(["e1"], { edgeTypes: ["verified", "proximity"] }), { wrapper: wrapper() });
    await advance(0);
    await advance(10000);
    expect(fetchHood).toHaveBeenCalledTimes(1);
  });
});

describe("useExpansions", () => {
  beforeEach(() => {
    fetchHood.mockReset();
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  it("polls an expansion with pending transcripts, and stops when they settle", async () => {
    fetchHood
      .mockResolvedValueOnce(graph(summary({ pending_transcripts: 1 })))
      .mockResolvedValue(graph(summary()));
    renderHook(() => useExpansions(["n0"], { edgeTypes: ["verified", "proximity"] }), { wrapper: wrapper() });
    await advance(0);
    expect(fetchHood).toHaveBeenCalledTimes(1);
    await advance(PENDING_REFETCH_MS);
    expect(fetchHood).toHaveBeenCalledTimes(2);
    await advance(10 * PENDING_REFETCH_MS);
    expect(fetchHood).toHaveBeenCalledTimes(2);
  });

  it("splits an expansion's room between the other layers and the partners when the layer is on", async () => {
    fetchHood.mockResolvedValue(graph(summary()));
    renderHook(
      () =>
        useExpansions(["n0"], { edgeTypes: ["verified", "proximity"] }, new Map([["n0", 60]])),
      { wrapper: wrapper() },
    );
    await advance(0);
    expect(fetchHood.mock.calls[0]![0]).toMatchObject({
      seeds: ["n0"],
      ceiling: 60,
      limit: 30,
      proximityLimit: 30,
    });
  });

  it("asks for no more than the room, nor 60, when the layer is off", async () => {
    fetchHood.mockResolvedValue(graph(undefined));
    renderHook(
      () => useExpansions(["n0"], { edgeTypes: ["verified", "category"] }, new Map([["n0", 60]])),
      { wrapper: wrapper() },
    );
    await advance(0);
    const params = fetchHood.mock.calls[0]![0] as Record<string, unknown>;
    expect(params["ceiling"]).toBe(60);
    expect(params["limit"]).toBe(60);
    expect(params["proximityLimit"]).toBeUndefined();
  });

  it("asks for a small room whole, and caps a large one at 60, when the layer is off", async () => {
    fetchHood.mockResolvedValue(graph(undefined));
    renderHook(
      () =>
        useExpansions(
          ["n0", "n1"],
          { edgeTypes: ["verified"] },
          new Map([
            ["n0", 10],
            ["n1", 200],
          ]),
        ),
      { wrapper: wrapper() },
    );
    await advance(0);
    const limits = fetchHood.mock.calls.map((c) => (c[0] as Record<string, unknown>)["limit"]);
    expect(limits).toEqual([10, 60]);
  });
});

describe("useNeighborhood shared view (Feature 127)", () => {
  beforeEach(() => {
    fetchHood.mockReset();
  });

  it("sends shared, and a shared and a full request do not share a cache entry", async () => {
    fetchHood.mockResolvedValue(fixtureSubgraph(1));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrap = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result, rerender } = renderHook(
      ({ shared }: { shared: boolean }) => useNeighborhood(["e2", "e1"], { edgeTypes: ["verified"], shared }),
      { wrapper: wrap, initialProps: { shared: false } },
    );
    await vi.waitFor(() => expect(result.current.subgraph).toBeDefined());
    rerender({ shared: true });
    await vi.waitFor(() => expect(fetchHood).toHaveBeenCalledTimes(2));
    expect(fetchHood.mock.calls[0]![0]).toMatchObject({ seeds: ["e1", "e2"], shared: false });
    expect(fetchHood.mock.calls[1]![0]).toMatchObject({ seeds: ["e1", "e2"], shared: true });
  });

  it("keeps a shared and a full request apart when the transcript layer is on", async () => {
    fetchHood.mockResolvedValue(fixtureSubgraph(1));
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrap = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
    const { result, rerender } = renderHook(
      ({ shared }: { shared: boolean }) =>
        useNeighborhood(["e1", "e2"], { edgeTypes: ["verified", "proximity"], shared }),
      { wrapper: wrap, initialProps: { shared: false } },
    );
    await vi.waitFor(() => expect(result.current.subgraph).toBeDefined());
    rerender({ shared: true });
    await vi.waitFor(() => expect(fetchHood).toHaveBeenCalledTimes(2));
    rerender({ shared: false });
    // The full request is cached: coming back does not read again.
    await vi.waitFor(() => expect(result.current.isPlaceholderData).toBe(false));
    expect(fetchHood).toHaveBeenCalledTimes(2);
  });

  it("polls on a pending seed named only in the shared summary", () => {
    const g: GraphSubgraph = {
      ...fixtureSubgraph(1),
      shared: {
        seeds: ["e1", "e2"],
        total: 1,
        shown: 1,
        layers: ["proximity"],
        unavailable_layers: [],
        proximity: [summary({ pending_transcripts: 1 })],
      },
    };
    expect(proximityRefetchInterval(g)).toBe(PENDING_REFETCH_MS);
  });
});
