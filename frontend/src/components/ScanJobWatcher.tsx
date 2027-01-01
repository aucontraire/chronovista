import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import type { ScanJob } from "../api/entityMentions";
import { invalidateAfterScan, latestScanQuery } from "../lib/scanJobs";
import { useScanStore } from "../stores/scanStore";

function RunningScans({ scans }: { scans: ScanJob[] }) {
  const queryClient = useQueryClient();
  const results = useQueries({
    queries: scans.map((scan) => latestScanQuery(scan.kind, scan.target_id)),
  });

  useEffect(() => {
    results.forEach(({ data }, index) => {
      const scan = scans[index];
      if (!scan || !data || data.status === "running") return;
      // An older finished job can still be cached when tracking starts.
      if (Date.parse(data.started_at) < Date.parse(scan.started_at)) return;
      invalidateAfterScan(queryClient, data);
      useScanStore.getState().untrack(scan);
    });
  }, [results, scans, queryClient]);

  return null;
}

/** Follows running scans whichever page is open. Renders nothing. */
export function ScanJobWatcher() {
  const running = useScanStore((state) => state.running);
  const scans = Object.values(running);
  return scans.length > 0 ? <RunningScans scans={scans} /> : null;
}
