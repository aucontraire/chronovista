/**
 * Tests for useEditedSegments (Feature 126, FR-001, FR-009, FR-013).
 * Placeholder data only.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "../../api/config";
import type { SegmentListResponse, TranscriptSegment } from "../../types/transcript";
import { editedSegmentsQueryKey, useEditedSegments } from "../useEditedSegments";
import { segmentsQueryKey } from "../useTranscriptSegments";

vi.mock("../../api/config", () => ({
  apiFetch: vi.fn(),
}));

const mockedApiFetch = vi.mocked(apiFetch);

const VIDEO_ID = "video-placeholder";

function seg(
  id: number,
  start: number,
  hasCorrection: boolean,
  count: number
): TranscriptSegment {
  return {
    id,
    text: `Placeholder ${id}`,
    start_time: start,
    end_time: start + 1,
    duration: 1,
    has_correction: hasCorrection,
    corrected_at: hasCorrection ? "2024-01-01T00:00:00Z" : null,
    correction_count: count,
  };
}

function page(
  data: TranscriptSegment[],
  offset: number,
  total: number,
  hasMore: boolean
): SegmentListResponse {
  return { data, pagination: { total, limit: 200, offset, has_more: hasMore } };
}

function createClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function wrapperFor(client: QueryClient) {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return React.createElement(QueryClientProvider, { client }, children);
  };
}

describe("useEditedSegments", () => {
  let client: QueryClient;

  beforeEach(() => {
    client = createClient();
    vi.clearAllMocks();
  });

  it("reads one page and splits corrected from reverted in start_time order", async () => {
    mockedApiFetch.mockResolvedValueOnce(
      // Segment 9 starts first, and the page is out of order: sorting must follow start_time, not id
      page([seg(3, 20, true, 3), seg(9, 5, true, 1), seg(2, 10, false, 2)], 0, 3, false)
    );

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    expect(result.current.status).toBe("loading");
    await waitFor(() => expect(result.current.status).toBe("ready"));

    expect(result.current.corrected).toBe(2);
    expect(result.current.reverted).toBe(1);
    expect(result.current.edited).toBe(3);
    expect(result.current.lists.corrected.map((e) => e.id)).toEqual([9, 3]);
    expect(result.current.lists.reverted).toEqual([
      { id: 2, start_time: 10, state: "reverted" },
    ]);
    expect(result.current.lists.edited.map((e) => e.id)).toEqual([9, 2, 3]);

    expect(mockedApiFetch).toHaveBeenCalledTimes(1);
    const endpoint = mockedApiFetch.mock.calls[0]?.[0] ?? "";
    const params = new URLSearchParams(endpoint.split("?")[1]);
    expect(endpoint.startsWith(`/videos/${VIDEO_ID}/transcript/segments?`)).toBe(true);
    expect(params.get("language")).toBe("en");
    expect(params.get("edited_only")).toBe("true");
    expect(params.get("limit")).toBe("200");
    expect(params.get("offset")).toBe("0");
  });

  it("follows has_more across three pages", async () => {
    mockedApiFetch
      .mockResolvedValueOnce(page([seg(1, 1, true, 1)], 0, 3, true))
      .mockResolvedValueOnce(page([seg(2, 2, false, 1)], 200, 3, true))
      .mockResolvedValueOnce(page([seg(3, 3, true, 2)], 400, 3, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));

    expect(mockedApiFetch).toHaveBeenCalledTimes(3);
    const offsets = mockedApiFetch.mock.calls.map((c) =>
      new URLSearchParams(c[0].split("?")[1]).get("offset")
    );
    expect(offsets).toEqual(["0", "200", "400"]);
    expect(result.current.edited).toBe(3);
  });

  it("is unavailable, never smaller counts, when fewer items arrive than the total", async () => {
    mockedApiFetch.mockResolvedValueOnce(page([seg(1, 1, true, 1)], 0, 5, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));

    expect(result.current.corrected).toBe(0);
    expect(result.current.edited).toBe(0);
    expect(result.current.lists.edited).toEqual([]);
  });

  it("is unavailable after exactly one round of page reads under the app's retry policy", async () => {
    const retrying = new QueryClient({
      defaultOptions: { queries: { retry: 3, retryDelay: 1 } },
    });
    mockedApiFetch.mockResolvedValue(page([seg(1, 1, true, 1)], 0, 5, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(retrying),
    });
    // "unavailable" is only reached once retries are exhausted, so the count is final here
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
    expect(mockedApiFetch).toHaveBeenCalledTimes(1);
  });

  it("retries three times when the app sets no default retry policy", async () => {
    const unset = new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } });
    mockedApiFetch.mockRejectedValue(new Error("network"));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(unset),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
    expect(mockedApiFetch).toHaveBeenCalledTimes(4); // the read plus three retries
  });

  it("does not retry when the app's default retry is false", async () => {
    const noRetry = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    mockedApiFetch.mockRejectedValue(new Error("network"));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(noRetry),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
    expect(mockedApiFetch).toHaveBeenCalledTimes(1);
  });

  it("still retries a failed request under the app's retry policy", async () => {
    const retrying = new QueryClient({
      defaultOptions: { queries: { retry: 1, retryDelay: 1 } },
    });
    mockedApiFetch
      .mockRejectedValueOnce(new Error("network"))
      .mockResolvedValueOnce(page([seg(1, 1, true, 1)], 0, 1, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(retrying),
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    expect(mockedApiFetch).toHaveBeenCalledTimes(2);
  });

  it("counts unique ids: a repeated segment cannot stand in for a missed one", async () => {
    // total 3, three rows received, but one id repeats (an edit between page reads)
    mockedApiFetch
      .mockResolvedValueOnce(page([seg(1, 1, true, 1), seg(2, 2, true, 1)], 0, 3, true))
      .mockResolvedValueOnce(page([seg(2, 2, true, 1)], 200, 3, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
  });

  it("de-duplicates a repeat when every unique segment was still read", async () => {
    mockedApiFetch
      .mockResolvedValueOnce(page([seg(1, 1, true, 1), seg(2, 2, true, 1)], 0, 2, true))
      .mockResolvedValueOnce(page([seg(2, 2, true, 1)], 200, 2, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    expect(result.current.edited).toBe(2);
  });

  it("stops on an empty page that still says has_more and ends unavailable", async () => {
    mockedApiFetch
      .mockResolvedValueOnce(page([seg(1, 1, true, 1)], 0, 3, true))
      .mockResolvedValue(page([], 200, 3, true));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
    expect(mockedApiFetch).toHaveBeenCalledTimes(2);
  });

  it("is unavailable when a request fails", async () => {
    mockedApiFetch.mockRejectedValueOnce(new Error("network"));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
  });

  it("is unavailable when a later page fails", async () => {
    mockedApiFetch
      .mockResolvedValueOnce(page([seg(1, 1, true, 1)], 0, 2, true))
      .mockRejectedValueOnce(new Error("network"));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("unavailable"));
  });

  it("discards the old language's result when the language switches while loading", async () => {
    let resolveOld: (value: SegmentListResponse) => void = () => undefined;
    mockedApiFetch.mockImplementationOnce(
      () =>
        new Promise<SegmentListResponse>((resolve) => {
          resolveOld = resolve;
        }) as never
    );
    mockedApiFetch.mockResolvedValueOnce(page([seg(9, 9, false, 1)], 0, 1, false));

    const { result, rerender } = renderHook(
      ({ lang }: { lang: string }) => useEditedSegments(VIDEO_ID, lang),
      { wrapper: wrapperFor(client), initialProps: { lang: "en" } }
    );
    expect(result.current.status).toBe("loading");

    rerender({ lang: "es" });
    await waitFor(() => expect(result.current.status).toBe("ready"));
    expect(result.current.lists.edited.map((e) => e.id)).toEqual([9]);

    // The old language's response arrives late: it must not replace what is shown.
    await act(async () => {
      resolveOld(page([seg(1, 1, true, 1), seg(2, 2, true, 1)], 0, 2, false));
    });
    expect(result.current.status).toBe("ready");
    expect(result.current.edited).toBe(1);
    expect(result.current.lists.edited.map((e) => e.id)).toEqual([9]);
  });

  it("does not fetch when the video id or language is missing", () => {
    renderHook(() => useEditedSegments("", "en"), { wrapper: wrapperFor(client) });
    renderHook(() => useEditedSegments(VIDEO_ID, ""), { wrapper: wrapperFor(client) });
    expect(mockedApiFetch).not.toHaveBeenCalled();
  });

  it("nests its key under the segment list's key without sharing its cache entry", async () => {
    const listKey = segmentsQueryKey(VIDEO_ID, "en");
    const editedKey = editedSegmentsQueryKey(VIDEO_ID, "en");
    expect(editedKey.slice(0, listKey.length)).toEqual([...listKey]);
    expect(editedKey).toHaveLength(listKey.length + 1);

    const listData = { pages: [page([seg(1, 1, false, 0)], 0, 1, false)], pageParams: [{ offset: 0, limit: 50 }] };
    client.setQueryData(listKey, listData);
    mockedApiFetch.mockResolvedValueOnce(page([seg(2, 2, true, 1)], 0, 1, false));

    const { result } = renderHook(() => useEditedSegments(VIDEO_ID, "en"), {
      wrapper: wrapperFor(client),
    });
    await waitFor(() => expect(result.current.status).toBe("ready"));

    // The infinite list's entry is untouched and distinct from the edited entry.
    expect(client.getQueryData(listKey)).toBe(listData);
    expect(client.getQueryData(editedKey)).not.toBe(listData);
    expect(client.getQueryCache().findAll({ queryKey: listKey })).toHaveLength(2);
    expect(client.getQueryCache().find({ queryKey: listKey, exact: true })?.queryKey).toEqual([
      ...listKey,
    ]);
  });
});
