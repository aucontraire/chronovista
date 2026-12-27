import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../api/graph";
import type { SharedPartnerPage } from "../../api/graph";
import { A_ID, B_ID, sharedPartnerFixture } from "../../components/graph/__tests__/fixtures";

const fetchShared = vi.fn();
vi.mock("../../api/graph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/graph")>()),
  fetchSharedPartners: (...args: unknown[]) => fetchShared(...args),
}));

import { useSharedPartners } from "../useSharedPartners";

function wrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const summary = (total: number): SharedPartnerPage["summary"] => ({
  seeds: [A_ID, B_ID],
  total,
  shown: Math.min(total, 60),
  layers: ["verified"],
  unavailable_layers: [],
  proximity: [],
});

const base = { seeds: [B_ID, A_ID], edgeTypes: ["verified"], maxCategorySize: 500, settings: DEFAULT_PROXIMITY_REQUEST };

describe("useSharedPartners", () => {
  beforeEach(() => {
    fetchShared.mockReset();
  });

  it("serves a page the neighbourhood's first partners cover, without a request", () => {
    const items = Array.from({ length: 30 }, (_, i) => sharedPartnerFixture(i));
    const { result } = renderHook(() => useSharedPartners({ ...base, offset: 0, first: { summary: summary(30), items } }), {
      wrapper: wrapper(),
    });
    expect(result.current.page?.items).toHaveLength(25);
    expect(result.current.page?.items[0]?.node_key).toBe("key-p0");
  });

  it("reads a page beyond the first partners, with the seeds sorted", async () => {
    fetchShared.mockResolvedValue({ summary: summary(100), items: [], limit: 25, offset: 50 });
    const items = Array.from({ length: 30 }, (_, i) => sharedPartnerFixture(i));
    renderHook(() => useSharedPartners({ ...base, offset: 50, first: { summary: summary(100), items } }), {
      wrapper: wrapper(),
    });
    await waitFor(() => expect(fetchShared).toHaveBeenCalledTimes(1));
    expect(fetchShared.mock.calls[0]![0]).toMatchObject({ seeds: [A_ID, B_ID], offset: 50, limit: 25 });
  });

  it("reads every page when there are no first partners", async () => {
    fetchShared.mockResolvedValue({ summary: summary(1), items: [], limit: 25, offset: 0 });
    renderHook(() => useSharedPartners({ ...base }), { wrapper: wrapper() });
    await waitFor(() => expect(fetchShared).toHaveBeenCalledTimes(1));
  });

  it("serves page two from the first partners when they cover it: the right slice, no request", () => {
    const items = Array.from({ length: 60 }, (_, i) => sharedPartnerFixture(i));
    const { result } = renderHook(() => useSharedPartners({ ...base, offset: 25, first: { summary: summary(90), items } }), {
      wrapper: wrapper(),
    });
    expect(result.current.page?.offset).toBe(25);
    expect(result.current.page?.items.map((r) => r.node_key)).toEqual(items.slice(25, 50).map((r) => r.node_key));
    expect(fetchShared).not.toHaveBeenCalled();
  });

  it("follows the neighbourhood's refreshed first partners without reading or polling itself", async () => {
    const one = Array.from({ length: 30 }, (_, i) => sharedPartnerFixture(i));
    const pendingSummary = { ...summary(30), proximity: [{ pending_transcripts: 2 }] } as unknown as SharedPartnerPage["summary"];
    const { result, rerender } = renderHook(
      ({ items }: { items: typeof one }) => useSharedPartners({ ...base, first: { summary: pendingSummary, items } }),
      { wrapper: wrapper(), initialProps: { items: one } },
    );
    expect(result.current.page?.items[0]?.node_key).toBe("key-p0");
    rerender({ items: one.slice(5) });
    expect(result.current.page?.items[0]?.node_key).toBe("key-p5");
    await new Promise((r) => setTimeout(r, 50));
    expect(fetchShared).not.toHaveBeenCalled();
  });

  it("reads page one once after a settings change: it waits for the neighbourhood's, then takes it", async () => {
    const items = Array.from({ length: 30 }, (_, i) => sharedPartnerFixture(i));
    interface P {
      minVideos: number;
      first: { summary: SharedPartnerPage["summary"]; items: typeof items } | undefined;
      awaitingFirst: boolean;
    }
    const initial: P = { minVideos: 1, first: { summary: summary(30), items }, awaitingFirst: false };
    const { result, rerender } = renderHook(
      ({ minVideos, first, awaitingFirst }: P) =>
        useSharedPartners({ ...base, settings: { ...DEFAULT_PROXIMITY_REQUEST, minVideos }, first, awaitingFirst }),
      { wrapper: wrapper(), initialProps: initial },
    );
    rerender({ minVideos: 2, first: undefined, awaitingFirst: true });
    expect(result.current.isPlaceholderData).toBe(true);
    await new Promise((r) => setTimeout(r, 30));
    rerender({ minVideos: 2, first: { summary: summary(30), items: items.slice(1) }, awaitingFirst: false });
    expect(result.current.page?.items[0]?.node_key).toBe("key-p1");
    expect(fetchShared).not.toHaveBeenCalled();
  });

  it("includes the settings in the request key", async () => {
    fetchShared.mockResolvedValue({ summary: summary(100), items: [], limit: 25, offset: 50 });
    const { rerender } = renderHook(
      ({ minVideos }: { minVideos: number }) =>
        useSharedPartners({ ...base, offset: 50, settings: { ...DEFAULT_PROXIMITY_REQUEST, minVideos } }),
      { wrapper: wrapper(), initialProps: { minVideos: 1 } },
    );
    await waitFor(() => expect(fetchShared).toHaveBeenCalledTimes(1));
    rerender({ minVideos: 3 });
    await waitFor(() => expect(fetchShared).toHaveBeenCalledTimes(2));
    expect(fetchShared.mock.calls[1]![0].settings.minVideos).toBe(3);
  });
});
