/**
 * useNeighborhood — the Explore-mode subgraph around one or more seed entities (Feature 115).
 *
 * Failure classification is shared with Connect (`classifyConnectionError`): 503 = graph
 * unavailable, 404 = a seed absent from the graph, anything else = error.
 */

import { keepPreviousData, useQueries, useQuery } from "@tanstack/react-query";

import { DEFAULT_PROXIMITY_REQUEST, fetchNeighborhood } from "../api/graph";
import type { GraphSubgraph, NeighborhoodParams } from "../api/graph";
import { isApiError } from "../api/config";
import { classifyConnectionError } from "./useConnection";
import type { ConnectionFailure } from "./useConnection";
import { PENDING_REFETCH_MS } from "./usePairPassages";

export interface UseNeighborhoodOptions extends Omit<NeighborhoodParams, "seeds"> {
  /** Set false to skip the request (e.g. the graph is known unservable). */
  enabled?: boolean;
}

interface UseNeighborhoodReturn {
  subgraph: GraphSubgraph | undefined;
  isLoading: boolean;
  /** Any request in flight, including the background polling of pending proximity work. */
  isFetching: boolean;
  /** True while a changed request loads and `subgraph` is still the previous request's answer. */
  isPlaceholderData: boolean;
  failure: ConnectionFailure | null;
  refetch: () => void;
}

/** Poll every 3 s while any summary has transcripts being recomputed; failures alone do not poll. */
export function proximityRefetchInterval(data: GraphSubgraph | undefined): number | false {
  const summaries = [...(data?.proximity ?? []), ...(data?.shared?.proximity ?? [])];
  return summaries.some((p) => p.pending_transcripts > 0) ? PENDING_REFETCH_MS : false;
}

/** Mirrors the server's default `limit`: no request asks for more than this many nodes of one kind. */
const REQUEST_CAP = 60;

/**
 * An expansion that carries the transcript layer splits its captured room between the other
 * layers and the partners, so partners get room however full the graph already is. The partner
 * share is at least 1, which the server requires.
 */
export function expansionSplit(room: number): { limit: number; proximityLimit: number } {
  return {
    limit: Math.min(REQUEST_CAP, Math.ceil(room / 2)),
    proximityLimit: Math.min(REQUEST_CAP, Math.max(1, Math.floor(room / 2))),
  };
}

function neighborhoodQuery(seeds: string[], options: UseNeighborhoodOptions) {
  const { enabled = true, radius, limit, ceiling, edgeTypes, maxCategorySize, proximity, proximityLimit, shared = false } =
    options;
  // Seed order is not meaningful; sort so equal sets share a cache entry.
  const seedKey = [...seeds].sort();
  const edgeKey = edgeTypes ? [...edgeTypes].sort() : null;
  // The settings only shape the response when the layer is requested, or the shared set reads it.
  const proximityKey =
    shared || edgeKey?.includes("proximity") ? (proximity ?? DEFAULT_PROXIMITY_REQUEST) : null;
  return {
    queryKey: [
      "graphNeighborhood",
      seedKey,
      radius ?? null,
      limit ?? null,
      ceiling ?? null,
      edgeKey,
      maxCategorySize ?? null,
      proximityKey,
      proximityKey ? (proximityLimit ?? null) : null,
      shared,
    ],
    queryFn: ({ signal }: { signal: AbortSignal }) =>
      fetchNeighborhood(
        {
          seeds: seedKey,
          radius,
          limit,
          ceiling,
          edgeTypes: edgeKey ?? undefined,
          maxCategorySize,
          proximity: proximityKey ?? undefined,
          proximityLimit: proximityKey ? proximityLimit : undefined,
          shared,
        },
        signal,
      ),
    enabled: seeds.length > 0 && enabled,
    staleTime: 60 * 1000,
    refetchInterval: (query: { state: { data: GraphSubgraph | undefined } }) =>
      proximityRefetchInterval(query.state.data),
    // Keep the current view on screen while a changed request loads or fails (FR-022).
    placeholderData: keepPreviousData,
    retry: (count: number, err: unknown) => {
      const status = isApiError(err) ? err.status : undefined;
      if (status === 503 || status === 404 || status === 422) return false;
      return count < 1;
    },
  };
}

export function useNeighborhood(
  seeds: string[],
  options: UseNeighborhoodOptions = {},
): UseNeighborhoodReturn {
  const { data, isLoading, isFetching, isPlaceholderData, error, refetch } = useQuery(
    neighborhoodQuery(seeds, options),
  );
  return {
    subgraph: data,
    isLoading,
    isFetching,
    isPlaceholderData,
    failure: error ? classifyConnectionError(error) : null,
    refetch: () => void refetch(),
  };
}

interface UseExpansionsReturn {
  /** One entry per expanded entity, in expansion order; undefined while loading or failed. */
  results: (GraphSubgraph | undefined)[];
  pending: number;
  failed: number;
}

/**
 * The neighborhoods of nodes the user has expanded (Feature 115, FR-020). One query per expanded
 * entity, so they follow the layer toggles (`edgeTypes`) and are cached; the caller merges them
 * into the base view. Order is the order of `entityIds`. `ceilings` gives an entity its own node
 * ceiling (the room left when it was expanded), so the server does not return more than fits; with the
 * transcript layer on, that room is also split evenly between the other layers and the partners.
 */
export function useExpansions(
  entityIds: string[],
  options: UseNeighborhoodOptions = {},
  ceilings?: ReadonlyMap<string, number>,
): UseExpansionsReturn {
  return useQueries({
    queries: entityIds.map((id) => {
      const room = ceilings?.get(id);
      const split =
        room === undefined
          ? {}
          : options.edgeTypes?.includes("proximity")
            ? expansionSplit(room)
            : { limit: Math.min(REQUEST_CAP, room) };
      return neighborhoodQuery([id], { ...options, ceiling: room ?? options.ceiling, ...split });
    }),
    combine: (queries) => ({
      results: queries.map((q) => q.data),
      pending: queries.filter((q) => q.isLoading).length,
      failed: queries.filter((q) => q.isError).length,
    }),
  });
}
