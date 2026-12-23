/**
 * Tests for useRevertSegment hook.
 *
 * Implements tests for T013: Correction revert with server-confirmed cache
 * patching (no optimistic update) and error handling.
 */

import { describe, it, expect, beforeEach, vi } from "vitest";
import { renderHook, act, waitFor } from "@testing-library/react";
import {
  QueryClient,
  QueryClientProvider,
  InfiniteData,
} from "@tanstack/react-query";
import React from "react";

import { apiFetch } from "../../api/config";
import { useRevertSegment } from "../useRevertSegment";
import { editedSegmentsQueryKey, useEditedSegments } from "../useEditedSegments";
import { segmentsQueryKey } from "../useTranscriptSegments";
import type { SegmentListResponse, TranscriptSegment } from "../../types/transcript";
import type { CorrectionRevertResponse } from "../../types/corrections";

// Mock the apiFetch function
vi.mock("../../api/config", () => ({
  apiFetch: vi.fn(),
}));

const mockedApiFetch = vi.mocked(apiFetch);

// --- Test Fixtures ---

const VIDEO_ID = "test-video-id";
const LANGUAGE_CODE = "en";

function makeSegment(overrides: Partial<TranscriptSegment> = {}): TranscriptSegment {
  return {
    id: 1,
    text: "Corrected text",
    start_time: 0,
    end_time: 5,
    duration: 5,
    has_correction: true,
    corrected_at: "2024-01-01T10:00:00Z",
    correction_count: 2,
    ...overrides,
  };
}

function makeSegmentListResponse(
  segments: TranscriptSegment[]
): SegmentListResponse {
  return {
    data: segments,
    pagination: {
      total: segments.length,
      offset: 0,
      limit: 50,
      has_more: false,
    },
  };
}

function makeInfiniteData(
  pages: SegmentListResponse[]
): InfiniteData<SegmentListResponse> {
  return {
    pages,
    pageParams: pages.map((_, i) => ({ offset: i * 50, limit: 50 })),
  };
}

function makeRevertApiResponse(
  overrides: Partial<CorrectionRevertResponse> = {}
): { data: CorrectionRevertResponse } {
  return {
    data: {
      correction: {
        id: "uuid-revert-1",
        video_id: VIDEO_ID,
        language_code: LANGUAGE_CODE,
        segment_id: 1,
        correction_type: "revert",
        original_text: "Corrected text",
        corrected_text: "Original text",
        correction_note: null,
        corrected_by_user_id: null,
        corrected_at: "2024-01-01T12:00:00Z",
        version_number: 2,
        reverts_correction_id: null,
        undone: false,
      },
      segment_state: {
        has_correction: false,
        effective_text: "Original text",
      },
      ...overrides,
    },
  };
}

// --- Test Helpers ---

function createWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return React.createElement(
      QueryClientProvider,
      { client: queryClient },
      children
    );
  };
}

function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
}

// --- Tests ---

describe("useRevertSegment", () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = createQueryClient();
    vi.clearAllMocks();
  });

  it("patches cache with server-confirmed segment state on successful revert", async () => {
    const segment = makeSegment({ id: 1, text: "Corrected text", has_correction: true });
    const initialData = makeInfiniteData([makeSegmentListResponse([segment])]);
    const qKey = segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);

    queryClient.setQueryData(qKey, initialData);

    const apiResponse = makeRevertApiResponse();
    mockedApiFetch.mockResolvedValueOnce(apiResponse);

    const { result } = renderHook(
      () => useRevertSegment(VIDEO_ID, LANGUAGE_CODE),
      { wrapper: createWrapper(queryClient) }
    );

    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const cached = queryClient.getQueryData<InfiniteData<SegmentListResponse>>(qKey);
    const updatedSegment = cached?.pages[0]?.data[0];

    expect(updatedSegment?.has_correction).toBe(false);
    expect(updatedSegment?.text).toBe("Original text");
  });

  it("sets corrected_at to null and increments correction_count when reverting to the original (a revert adds an audit record, so the history stays reachable)", async () => {
    const segment = makeSegment({
      id: 1,
      has_correction: true,
      correction_count: 1,
      corrected_at: "2024-01-01T10:00:00Z",
    });
    const initialData = makeInfiniteData([makeSegmentListResponse([segment])]);
    const qKey = segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);

    queryClient.setQueryData(qKey, initialData);

    // Server says no more corrections remain
    const apiResponse = makeRevertApiResponse({
      segment_state: { has_correction: false, effective_text: "Original text" },
    });
    mockedApiFetch.mockResolvedValueOnce(apiResponse);

    const { result } = renderHook(
      () => useRevertSegment(VIDEO_ID, LANGUAGE_CODE),
      { wrapper: createWrapper(queryClient) }
    );

    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const cached = queryClient.getQueryData<InfiniteData<SegmentListResponse>>(qKey);
    const updatedSegment = cached?.pages[0]?.data[0];

    expect(updatedSegment?.has_correction).toBe(false);
    expect(updatedSegment?.corrected_at).toBeNull();
    expect(updatedSegment?.correction_count).toBe(2); // 1 + the revert record
  });

  it("sets corrected_at from correction record and increments correction_count when has_correction remains true (a revert adds an audit record)", async () => {
    const segment = makeSegment({
      id: 1,
      has_correction: true,
      correction_count: 3,
      corrected_at: "2024-01-01T10:00:00Z",
    });
    const initialData = makeInfiniteData([makeSegmentListResponse([segment])]);
    const qKey = segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);

    queryClient.setQueryData(qKey, initialData);

    // Server says a prior correction still exists after partial revert
    const partialRevertTimestamp = "2023-12-15T08:30:00Z";
    const apiResponse = makeRevertApiResponse({
      correction: {
        id: "uuid-revert-2",
        video_id: VIDEO_ID,
        language_code: LANGUAGE_CODE,
        segment_id: 1,
        correction_type: "revert",
        original_text: "Latest correction",
        corrected_text: "Earlier correction",
        correction_note: null,
        corrected_by_user_id: null,
        corrected_at: partialRevertTimestamp,
        version_number: 3,
        reverts_correction_id: null,
        undone: false,
      },
      segment_state: {
        has_correction: true,
        effective_text: "Earlier correction",
      },
    });
    mockedApiFetch.mockResolvedValueOnce(apiResponse);

    const { result } = renderHook(
      () => useRevertSegment(VIDEO_ID, LANGUAGE_CODE),
      { wrapper: createWrapper(queryClient) }
    );

    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    const cached = queryClient.getQueryData<InfiniteData<SegmentListResponse>>(qKey);
    const updatedSegment = cached?.pages[0]?.data[0];

    expect(updatedSegment?.has_correction).toBe(true);
    expect(updatedSegment?.text).toBe("Earlier correction");
    expect(updatedSegment?.corrected_at).toBe(partialRevertTimestamp);
    expect(updatedSegment?.correction_count).toBe(4); // 3 + the revert record
  });

  it("does not modify cache before server responds (no optimistic update)", async () => {
    const segment = makeSegment({
      id: 1,
      text: "Corrected text",
      has_correction: true,
      correction_count: 1,
    });
    const initialData = makeInfiniteData([makeSegmentListResponse([segment])]);
    const qKey = segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);

    queryClient.setQueryData(qKey, initialData);

    // Delay the API response so we can inspect mid-flight state
    let resolveApiFetch!: (value: unknown) => void;
    const pendingApiFetch = new Promise((resolve) => {
      resolveApiFetch = resolve;
    });
    mockedApiFetch.mockReturnValueOnce(pendingApiFetch as Promise<never>);

    const { result } = renderHook(
      () => useRevertSegment(VIDEO_ID, LANGUAGE_CODE),
      { wrapper: createWrapper(queryClient) }
    );

    act(() => {
      result.current.mutate({ segmentId: 1 });
    });

    await waitFor(() => expect(result.current.isPending).toBe(true));

    // While mutation is pending, cache should be unchanged
    const cached = queryClient.getQueryData<InfiniteData<SegmentListResponse>>(qKey);
    const segmentDuringMutation = cached?.pages[0]?.data[0];

    expect(segmentDuringMutation?.text).toBe("Corrected text");
    expect(segmentDuringMutation?.has_correction).toBe(true);
    expect(segmentDuringMutation?.correction_count).toBe(1);

    // Resolve the API call to clean up
    resolveApiFetch(makeRevertApiResponse());
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
  });

  it("calls invalidateQueries on error", async () => {
    const qKey = segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);
    queryClient.setQueryData(qKey, makeInfiniteData([makeSegmentListResponse([])]));

    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    mockedApiFetch.mockRejectedValueOnce(new Error("Revert failed"));

    const { result } = renderHook(
      () => useRevertSegment(VIDEO_ID, LANGUAGE_CODE),
      { wrapper: createWrapper(queryClient) }
    );

    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });

    await waitFor(() => expect(result.current.isError).toBe(true));

    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: qKey,
      exact: true,
    });

    invalidateSpy.mockRestore();
  });

  it("invalidates the segment's revert preview after a successful revert (Feature 125)", async () => {
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    mockedApiFetch.mockResolvedValueOnce(makeRevertApiResponse());

    const { result } = renderHook(() => useRevertSegment(VIDEO_ID, LANGUAGE_CODE), {
      wrapper: createWrapper(queryClient),
    });
    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: ["revertPreview", VIDEO_ID, LANGUAGE_CODE, 1],
    });
  });

  it("refetches the edited segments entry after a successful revert (Feature 126, FR-012)", async () => {
    const editedKey = editedSegmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);
    queryClient.setQueryData(editedKey, { corrected: [], reverted: [], edited: [] });
    mockedApiFetch.mockResolvedValueOnce(makeRevertApiResponse());

    const { result } = renderHook(() => useRevertSegment(VIDEO_ID, LANGUAGE_CODE), {
      wrapper: createWrapper(queryClient),
    });
    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(queryClient.getQueryState(editedKey)?.isInvalidated).toBe(true);
  });

  it("leaves the edited segments entry untouched when the revert fails", async () => {
    const editedKey = editedSegmentsQueryKey(VIDEO_ID, LANGUAGE_CODE);
    const edited = { corrected: [], reverted: [], edited: [] };
    queryClient.setQueryData(editedKey, edited);
    queryClient.setQueryData(
      segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE),
      makeInfiniteData([makeSegmentListResponse([])])
    );
    mockedApiFetch.mockRejectedValueOnce(new Error("Revert failed"));

    const { result } = renderHook(() => useRevertSegment(VIDEO_ID, LANGUAGE_CODE), {
      wrapper: createWrapper(queryClient),
    });
    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });
    await waitFor(() => expect(result.current.isError).toBe(true));

    expect(queryClient.getQueryData(editedKey)).toBe(edited);
    expect(queryClient.getQueryState(editedKey)?.isInvalidated).toBe(false);
  });

  it("a revert that fails while the edited list's first read is in flight still ends with a ready edited list", async () => {
    let resolveEdited: (value: SegmentListResponse) => void = () => undefined;
    mockedApiFetch.mockImplementation((endpoint: string) => {
      if (endpoint.includes("edited_only=true")) {
        return new Promise<SegmentListResponse>((resolve) => {
          resolveEdited = resolve;
        }) as never;
      }
      return Promise.reject(new Error("unexpected"));
    });
    const wrapper = createWrapper(queryClient);
    const { result: edited } = renderHook(
      () => useEditedSegments(VIDEO_ID, LANGUAGE_CODE),
      { wrapper }
    );
    await waitFor(() => expect(mockedApiFetch).toHaveBeenCalledTimes(1));
    queryClient.setQueryData(
      segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE),
      makeInfiniteData([makeSegmentListResponse([makeSegment()])])
    );

    mockedApiFetch.mockImplementation((endpoint: string) => {
      if (endpoint.includes("edited_only=true")) {
        return Promise.resolve({
          data: [],
          pagination: { total: 0, limit: 200, offset: 0, has_more: false },
        }) as never;
      }
      return Promise.reject(new Error("failure")) as never;
    });
    const { result } = renderHook(() => useRevertSegment(VIDEO_ID, LANGUAGE_CODE), { wrapper });
    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });
    await waitFor(() => expect(result.current.isError).toBe(true));
    // The first read may have been dropped by the mutation; it must not stay loading.
    await act(async () => {
      resolveEdited({
        data: [],
        pagination: { total: 0, limit: 200, offset: 0, has_more: false },
      });
    });
    await waitFor(() => expect(edited.current.status).toBe("ready"));
  });

  it("a revert that succeeds while the edited list's first read is in flight still ends with a ready edited list", async () => {
    let resolveEdited: (value: SegmentListResponse) => void = () => undefined;
    mockedApiFetch.mockImplementation((endpoint: string) => {
      if (endpoint.includes("edited_only=true")) {
        return new Promise<SegmentListResponse>((resolve) => {
          resolveEdited = resolve;
        }) as never;
      }
      return Promise.reject(new Error("unexpected"));
    });
    const wrapper = createWrapper(queryClient);
    const { result: edited } = renderHook(
      () => useEditedSegments(VIDEO_ID, LANGUAGE_CODE),
      { wrapper }
    );
    await waitFor(() => expect(mockedApiFetch).toHaveBeenCalledTimes(1));
    queryClient.setQueryData(
      segmentsQueryKey(VIDEO_ID, LANGUAGE_CODE),
      makeInfiniteData([makeSegmentListResponse([makeSegment()])])
    );

    mockedApiFetch.mockImplementation((endpoint: string) => {
      if (endpoint.includes("edited_only=true")) {
        return Promise.resolve({
          data: [],
          pagination: { total: 0, limit: 200, offset: 0, has_more: false },
        }) as never;
      }
      return Promise.resolve(makeRevertApiResponse()) as never;
    });
    const { result } = renderHook(() => useRevertSegment(VIDEO_ID, LANGUAGE_CODE), { wrapper });
    await act(async () => {
      result.current.mutate({ segmentId: 1 });
    });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    // The first read may have been dropped by the mutation; it must not stay loading.
    await act(async () => {
      resolveEdited({
        data: [],
        pagination: { total: 0, limit: 200, offset: 0, has_more: false },
      });
    });
    await waitFor(() => expect(edited.current.status).toBe("ready"));
  });
});
