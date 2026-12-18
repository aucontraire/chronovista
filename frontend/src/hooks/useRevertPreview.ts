/**
 * useRevertPreview hook: where would reverting a segment land? (Feature 125, FR-008)
 *
 * A separate query hook rather than part of useRevertSegment: the preview is a
 * read that runs while the confirmation is open, the revert is a write that runs
 * on confirm. Mixing them would make one hook own two lifecycles.
 *
 * @module hooks/useRevertPreview
 */

import { useQuery, UseQueryResult } from "@tanstack/react-query";

import { apiFetch } from "../api/config";
import type { RevertPreviewResponse } from "../types/corrections";

/** Query key factory; invalidated after a revert or a new correction on the segment. */
export const revertPreviewQueryKey = (
  videoId: string,
  languageCode: string,
  segmentId: number
) => ["revertPreview", videoId, languageCode, segmentId] as const;

/**
 * Fetches the revert preview. Only fetches while `enabled` (confirmation open).
 * No retries: a failed preview must fall back to the generic wording quickly.
 */
export function useRevertPreview(
  videoId: string,
  languageCode: string,
  segmentId: number,
  options: { enabled: boolean }
): UseQueryResult<RevertPreviewResponse, Error> {
  return useQuery<RevertPreviewResponse, Error>({
    queryKey: revertPreviewQueryKey(videoId, languageCode, segmentId),
    queryFn: () =>
      apiFetch<RevertPreviewResponse>(
        `/videos/${videoId}/transcript/segments/${segmentId}/corrections/revert-preview?language_code=${encodeURIComponent(languageCode)}`
      ),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    enabled: options.enabled,
  });
}
