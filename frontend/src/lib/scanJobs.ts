/**
 * The "latest scan of this target" query, shared by the pages and the
 * app-level watcher, and the cache refresh a finished scan calls for.
 */
import type { QueryClient, QueryFunctionContext } from "@tanstack/react-query";

import {
  getLatestEntityScan,
  getLatestVideoScan,
  type ScanJob,
  type ScanJobKind,
} from "../api/entityMentions";
import { useScanStore } from "../stores/scanStore";

const SCAN_POLL_INTERVAL_MS = 2000;

export const SCAN_LOST_MESSAGE =
  "The scan stopped before it finished. The server may have restarted. Please scan again.";

export function latestScanKey(kind: ScanJobKind, targetId: string) {
  return ["latest-scan", kind, targetId] as const;
}

export function latestScanQuery(kind: ScanJobKind, targetId: string) {
  const queryKey = latestScanKey(kind, targetId);
  return {
    queryKey,
    queryFn: async ({
      client,
      signal,
    }: QueryFunctionContext): Promise<ScanJob | null> => {
      const fetchLatest =
        kind === "entity" ? getLatestEntityScan : getLatestVideoScan;
      const found = await fetchLatest(targetId, signal);
      const cached = client.getQueryData<ScanJob | null>(queryKey) ?? null;
      // The server keeps jobs in memory: forgetting a running one means it died.
      const job =
        found ??
        (cached?.status === "running"
          ? { ...cached, status: "failed" as const, error: SCAN_LOST_MESSAGE }
          : cached);
      if (job?.status === "running" && !signal.aborted) {
        useScanStore.getState().track(job);
      }
      return job;
    },
    refetchInterval: (query: {
      state: { data?: ScanJob | null | undefined };
    }) =>
      query.state.data?.status === "running" ? SCAN_POLL_INTERVAL_MS : false,
    refetchIntervalInBackground: true,
    refetchOnMount: "always" as const,
    staleTime: 0,
    // A "server restarted" result exists only here, so it must not be collected.
    gcTime: Infinity,
    retry: false as const,
  };
}

const invalidated = new WeakMap<QueryClient, Set<string>>();

/**
 * Refreshes what a finished scan may have changed; a failed or lost one keeps
 * what it had already saved. Acts once per job and client.
 */
export function invalidateAfterScan(client: QueryClient, job: ScanJob): void {
  if (job.status === "running") return;
  const done = invalidated.get(client) ?? new Set<string>();
  invalidated.set(client, done);
  if (done.has(job.job_id)) return;
  done.add(job.job_id);

  const queryKeys =
    job.kind === "entity"
      ? [
          ["entity-detail", job.target_id],
          ["entity-videos", job.target_id],
          // An entity scan can change associations on any video.
          ["video-entities"],
          ["entities"],
          ["entitySearch"],
        ]
      : [
          ["video-entities", job.target_id],
          // A video scan can change associations of any entity.
          ["entity-videos"],
          ["entity-detail"],
          ["entities"],
          ["entitySearch"],
        ];
  for (const queryKey of queryKeys) {
    void client.invalidateQueries({ queryKey });
  }
}
