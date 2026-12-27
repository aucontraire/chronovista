/**
 * useSharedPartners — the partners two seeds share, paged in the shared view's order (Feature 127,
 * FR-012). The first page can come with the neighbourhood: when it already holds the page asked
 * for, no second read is made.
 */

import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { fetchSharedPartners } from "../api/graph";
import type { ProximityRequest, SharedPartner, SharedPartnerPage, SharedSummary } from "../api/graph";
import { PENDING_REFETCH_MS } from "./usePairPassages";

const SHARED_PARTNERS_KEY = "sharedPartners" as const;

/** Rows per page of the companion list. */
export const SHARED_PAGE_SIZE = 25;

interface UseSharedPartnersParams {
  seeds: readonly string[];
  /** The visible graph layers, transcript proximity included when it is on. */
  edgeTypes: readonly string[];
  maxCategorySize: number | undefined;
  settings: ProximityRequest;
  offset?: number;
  /** The neighbourhood's own first partners, in the same order; a page they cover is read from them. */
  first?: { summary: SharedSummary; items: SharedPartner[] } | undefined;
  /** True while the neighbourhood for the current settings is still loading: page one waits for it. */
  awaitingFirst?: boolean;
}

interface UseSharedPartnersReturn {
  page: SharedPartnerPage | undefined;
  isLoading: boolean;
  /** True while the page for the current request is not here yet and an earlier one may still show. */
  isPlaceholderData: boolean;
  isError: boolean;
  refetch: () => void;
}

export function useSharedPartners({
  seeds,
  edgeTypes,
  maxCategorySize,
  settings,
  offset = 0,
  first,
  awaitingFirst = false,
}: UseSharedPartnersParams): UseSharedPartnersReturn {
  // The seed order does not change the answer (rows map to seeds by id), so equal pairs share it.
  const seedKey = [...seeds].sort();
  const limit = SHARED_PAGE_SIZE;
  // A page the neighbourhood's partners cover is read from them on every render, so it follows the
  // neighbourhood's own polling and costs no request of its own.
  const have = first?.items.length ?? 0;
  const covered = first !== undefined && (offset + limit <= have || (have >= first.summary.total && offset <= have));
  const seeded: SharedPartnerPage | undefined =
    first && covered
      ? { summary: first.summary, items: first.items.slice(offset, offset + limit), limit, offset }
      : undefined;
  // Page one is always covered once the neighbourhood arrives, so it is not read while it is awaited.
  const waiting = seeded === undefined && awaitingFirst && offset === 0;
  const query = useQuery({
    queryKey: [SHARED_PARTNERS_KEY, seedKey, [...edgeTypes].sort(), maxCategorySize ?? null, settings, limit, offset],
    queryFn: ({ signal }) =>
      fetchSharedPartners({ seeds: seedKey, edgeTypes: [...edgeTypes], maxCategorySize, settings, limit, offset }, signal),
    enabled: seeded === undefined && !waiting,
    staleTime: 60 * 1000,
    // Only a page of its own (beyond page one) polls; page one follows the neighbourhood's poll.
    refetchInterval: (q) =>
      (q.state.data?.summary.proximity.some((p) => p.pending_transcripts > 0) ?? false)
        ? PENDING_REFETCH_MS
        : false,
    placeholderData: keepPreviousData,
  });
  return {
    page: seeded ?? query.data,
    isLoading: seeded === undefined && query.isLoading && !waiting,
    isPlaceholderData: seeded === undefined && (waiting || query.isPlaceholderData),
    isError: seeded === undefined && query.isError,
    refetch: () => void query.refetch(),
  };
}
