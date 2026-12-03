/**
 * useProximityPartners — an entity's transcript partners, paged in the graph's order (Feature 123,
 * FR-021), and useProximityPair — one pair read exactly as the evidence panel reads it (P4). They
 * back the companion list, the added partners' current counts and the evidence panel's "outside
 * the current settings" notice.
 */

import { keepPreviousData, useQueries, useQuery } from "@tanstack/react-query";

import { fetchProximityPair, fetchProximityPartners } from "../api/graph";
import type { ProximityPairStatus, ProximityPartnerPage, ProximityRequest } from "../api/graph";
import { PENDING_REFETCH_MS } from "./usePairPassages";

const PROXIMITY_PARTNERS_KEY = "proximityPartners" as const;
const PROXIMITY_PAIR_KEY = "proximityPair" as const;

/** Rows per page of the companion list. */
export const PARTNER_PAGE_SIZE = 25;

interface UseProximityPartnersParams {
  entity: string | null;
  settings: ProximityRequest;
  limit?: number;
  offset?: number;
  enabled?: boolean;
}

interface UseProximityPartnersReturn {
  page: ProximityPartnerPage | undefined;
  isLoading: boolean;
  /** True while a changed page's request is loading and the previous page is still shown. */
  isPlaceholderData: boolean;
  isError: boolean;
  refetch: () => void;
}

export function useProximityPartners({
  entity,
  settings,
  limit = PARTNER_PAGE_SIZE,
  offset = 0,
  enabled = true,
}: UseProximityPartnersParams): UseProximityPartnersReturn {
  const query = useQuery({
    queryKey: [PROXIMITY_PARTNERS_KEY, entity, settings, limit, offset],
    queryFn: ({ signal }) => {
      if (!entity) throw new Error("No entity to list partners for");
      return fetchProximityPartners({ entity, settings, limit, offset }, signal);
    },
    enabled: Boolean(entity) && enabled,
    staleTime: 60 * 1000,
    refetchInterval: (q) =>
      (q.state.data?.summary.pending_transcripts ?? 0) > 0 ? PENDING_REFETCH_MS : false,
    // Paging keeps the page on screen until the next arrives.
    placeholderData: keepPreviousData,
  });
  return {
    page: query.data,
    isLoading: query.isLoading,
    isPlaceholderData: query.isPlaceholderData,
    isError: query.isError,
    refetch: () => void query.refetch(),
  };
}

interface PairParams {
  a: string | null;
  b: string | null;
  settings: ProximityRequest;
}

function pairQuery({ a, b, settings }: PairParams) {
  return {
    queryKey: [PROXIMITY_PAIR_KEY, a, b, settings],
    queryFn: ({ signal }: { signal: AbortSignal }) => {
      if (!a || !b) throw new Error("No pair to read");
      return fetchProximityPair({ a, b, settings }, signal);
    },
    enabled: Boolean(a && b),
    staleTime: 60 * 1000,
    // Only this pair's own pending work keeps it polling, never its neighbours'.
    refetchInterval: (query: { state: { data: ProximityPairStatus | undefined } }) => {
      const data = query.state.data;
      return data?.partner?.updating || (data?.pending_transcripts ?? 0) > 0 ? PENDING_REFETCH_MS : (false as const);
    },
  };
}

interface UseProximityPairReturn {
  status: ProximityPairStatus | undefined;
  isLoading: boolean;
  isError: boolean;
}

export function useProximityPair(params: PairParams & { enabled?: boolean }): UseProximityPairReturn {
  const base = pairQuery(params);
  // No placeholder: a changed setting's answer must not read as the current one while it loads.
  const query = useQuery({ ...base, enabled: base.enabled && (params.enabled ?? true) });
  return { status: query.data, isLoading: query.isLoading, isError: query.isError };
}

const combineStatuses = (queries: readonly { data: ProximityPairStatus | undefined }[]) =>
  queries.map((q) => q.data);

/** Each pair's status under the settings, aligned with `pairs`; undefined until it is known. */
export function useProximityPairs(
  pairs: readonly { a: string; b: string }[],
  settings: ProximityRequest,
): (ProximityPairStatus | undefined)[] {
  return useQueries({
    queries: pairs.map((pair) => pairQuery({ ...pair, settings })),
    combine: combineStatuses,
  });
}
