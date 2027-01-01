/**
 * Scans this app instance has seen running, and which results were shown.
 */
import { create } from "zustand";

import type { ScanJob } from "../api/entityMentions";

interface ScanStore {
  /** Keyed by target, so one target has one entry. */
  running: Record<string, ScanJob>;
  track: (job: ScanJob) => void;
  untrack: (job: ScanJob) => void;
}

const targetKey = (job: ScanJob) => `${job.kind}:${job.target_id}`;

export const useScanStore = create<ScanStore>((set) => ({
  running: {},
  track: (job) =>
    set((state) =>
      state.running[targetKey(job)]?.job_id === job.job_id
        ? state
        : { running: { ...state.running, [targetKey(job)]: job } }
    ),
  untrack: (job) =>
    set((state) => {
      const { [targetKey(job)]: _removed, ...running } = state.running;
      return { running };
    }),
}));

const SEEN_KEY = "chronovista:seen-scan-jobs";
const SEEN_LIMIT = 100;

/** Job ids whose result has been on screen. Empty if storage is unusable. */
export function readSeenScans(): Set<string> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(SEEN_KEY) ?? "[]");
    return new Set(
      Array.isArray(stored)
        ? stored.filter((id): id is string => typeof id === "string")
        : []
    );
  } catch {
    return new Set();
  }
}

export function recordSeenScan(jobId: string): void {
  const seen = readSeenScans();
  if (seen.has(jobId)) return;
  try {
    localStorage.setItem(
      SEEN_KEY,
      JSON.stringify([...seen, jobId].slice(-SEEN_LIMIT))
    );
  } catch {
    // Without storage a result is shown again on a later visit; nothing else.
  }
}
