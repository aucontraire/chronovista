/**
 * useEditedSegments: the corrected and reverted segments of one transcript
 * (Feature 126, FR-001, FR-002, FR-009, FR-012, FR-013).
 *
 * Reads every page of `GET .../transcript/segments?edited_only=true` and keeps
 * only what the segment filter needs: id, start time and state. It is a separate
 * query from the infinite segment list, nested under that list's key so a
 * prefix invalidation reaches both, while the list's cache entry stays its own.
 *
 * A read that does not account for every segment the server counted is
 * `unavailable`: a partial read must never show smaller counts (FR-013).
 *
 * @module hooks/useEditedSegments
 */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { apiFetch } from "../api/config";
import { segmentCorrectionState } from "../types/corrections";
import type { SegmentListResponse } from "../types/transcript";
import { segmentsQueryKey } from "./useTranscriptSegments";

const PAGE_SIZE = 200;

/** One corrected or reverted segment. */
export interface EditedEntry {
  id: number;
  start_time: number;
  state: "corrected" | "reverted";
}

export interface EditedLists {
  corrected: EditedEntry[];
  reverted: EditedEntry[];
  edited: EditedEntry[];
}

export interface UseEditedSegmentsResult {
  status: "loading" | "ready" | "unavailable";
  corrected: number;
  reverted: number;
  edited: number;
  /** Each list is in start_time order. */
  lists: EditedLists;
  refetch: () => void;
}

/** The read did not account for every segment the server counted; retrying will not fix it. */
class PartialReadError extends Error {}

/** Key of the edited-segments query; nested under the segment list's key. */
export const editedSegmentsQueryKey = (videoId: string, languageCode: string) =>
  [...segmentsQueryKey(videoId, languageCode), "edited"] as const;

async function fetchAllEdited(
  videoId: string,
  languageCode: string,
  signal: AbortSignal
): Promise<EditedLists> {
  const byId = new Map<number, EditedEntry>();
  let offset = 0;
  let total = 0;

  for (;;) {
    const params = new URLSearchParams({
      language: languageCode,
      edited_only: "true",
      limit: PAGE_SIZE.toString(),
      offset: offset.toString(),
    });
    const page = await apiFetch<SegmentListResponse>(
      `/videos/${videoId}/transcript/segments?${params.toString()}`,
      { externalSignal: signal }
    );
    total = page.pagination.total;
    for (const segment of page.data) {
      const state = segmentCorrectionState(
        segment.has_correction,
        segment.correction_count
      );
      if (state !== null) {
        byId.set(segment.id, { id: segment.id, start_time: segment.start_time, state });
      }
    }
    // An empty page with has_more would loop forever; stop and let the count check fail.
    if (!page.pagination.has_more || page.data.length === 0) break;
    offset += PAGE_SIZE;
  }

  // Unique ids, not rows: an edit between page reads can repeat a segment, and a
  // repeat must not stand in for one that was missed.
  if (byId.size !== total) {
    throw new PartialReadError(
      `Edited segments read was partial: received ${byId.size} of ${total}`
    );
  }

  const edited = [...byId.values()].sort((a, b) => a.start_time - b.start_time);
  return {
    corrected: edited.filter((e) => e.state === "corrected"),
    reverted: edited.filter((e) => e.state === "reverted"),
    edited,
  };
}

const EMPTY_LISTS: EditedLists = { corrected: [], reverted: [], edited: [] };

/**
 * While `videoId` or `languageCode` is missing the query is disabled and the
 * status stays `"loading"` (callers hide the control while loading).
 *
 * @param videoId - The YouTube video ID
 * @param languageCode - BCP-47 language code of the open transcript
 */
export function useEditedSegments(
  videoId: string,
  languageCode: string
): UseEditedSegmentsResult {
  const queryClient = useQueryClient();
  const query = useQuery<EditedLists, Error>({
    // The key carries the language, so the hook only ever returns the entry for
    // the language it was given: a late response for another language lands in
    // that language's entry and is never shown here.
    queryKey: editedSegmentsQueryKey(videoId, languageCode),
    queryFn: ({ signal }) => fetchAllEdited(videoId, languageCode, signal),
    enabled: !!videoId && !!languageCode,
    staleTime: 5 * 60 * 1000, // same as the segment list
    // A partial read is not transient: re-reading every page will not change it.
    // Everything else keeps the app's retry policy.
    retry: (failureCount, error) => {
      if (error instanceof PartialReadError) return false;
      const fallback = queryClient.getDefaultOptions().queries?.retry;
      if (typeof fallback === "function") return fallback(failureCount, error);
      if (typeof fallback === "number") return failureCount < fallback;
      return fallback ?? failureCount < 3;
    },
  });

  const { refetch: queryRefetch } = query;
  const refetch = useCallback(() => {
    void queryRefetch();
  }, [queryRefetch]);

  if (query.isError) {
    return { status: "unavailable", corrected: 0, reverted: 0, edited: 0, lists: EMPTY_LISTS, refetch };
  }
  if (query.data === undefined) {
    return { status: "loading", corrected: 0, reverted: 0, edited: 0, lists: EMPTY_LISTS, refetch };
  }
  const lists = query.data;
  return {
    status: "ready",
    corrected: lists.corrected.length,
    reverted: lists.reverted.length,
    edited: lists.edited.length,
    lists,
    refetch,
  };
}
