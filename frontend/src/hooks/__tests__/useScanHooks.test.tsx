/**
 * Tests for useScanEntity and useScanVideoEntities: what they launch, what
 * they report and which caches a scan refreshes. Leaving and returning to a
 * scan is covered in components/__tests__/scanReconnect.test.tsx.
 */

import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";

import {
  scanEntity,
  scanVideoEntities,
  getLatestEntityScan,
  getLatestVideoScan,
} from "../../api/entityMentions";
import { useScanEntity, useScanVideoEntities } from "../useEntityMentions";
import type { ScanJob, ScanJobKind } from "../../api/entityMentions";
import { useScanStore } from "../../stores/scanStore";

vi.mock("../../api/entityMentions", () => ({
  scanEntity: vi.fn(),
  scanVideoEntities: vi.fn(),
  getLatestEntityScan: vi.fn(),
  getLatestVideoScan: vi.fn(),
}));

const RESULT = {
  segments_scanned: 100,
  mentions_found: 5,
  mentions_skipped: 0,
  unique_entities: 2,
  unique_videos: 1,
  duration_seconds: 120.3,
  dry_run: false,
  failed_batches: 0,
};

function makeJob(
  kind: ScanJobKind,
  targetId: string,
  overrides: Partial<ScanJob> = {}
): ScanJob {
  return {
    job_id: "job-1",
    kind,
    target_id: targetId,
    status: "running",
    result: null,
    error: null,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: null,
    ...overrides,
  };
}

const CASES = [
  {
    kind: "entity" as const,
    targetId: "entity-a",
    useScan: useScanEntity,
    launch: vi.mocked(scanEntity),
    latest: vi.mocked(getLatestEntityScan),
    invalidated: [
      ["entity-detail", "entity-a"],
      ["entity-videos", "entity-a"],
      ["video-entities"],
      ["entities"],
      ["entitySearch"],
    ],
  },
  {
    kind: "video" as const,
    targetId: "video-1",
    useScan: useScanVideoEntities,
    launch: vi.mocked(scanVideoEntities),
    latest: vi.mocked(getLatestVideoScan),
    invalidated: [
      ["video-entities", "video-1"],
      ["entity-videos"],
      ["entity-detail"],
      ["entities"],
      ["entitySearch"],
    ],
  },
];

const tick = (ms = 10) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetAllMocks();
  localStorage.clear();
  useScanStore.setState({ running: {} });
});

afterEach(() => {
  vi.useRealTimers();
});

describe.each(CASES)(
  "$kind scan hook",
  ({ kind, targetId, useScan, launch, latest, invalidated }) => {
    function setup() {
      const client = new QueryClient();
      const invalidate = vi.spyOn(client, "invalidateQueries");
      const view = renderHook(() => useScan(targetId), {
        wrapper: ({ children }: { children: React.ReactNode }) =>
          React.createElement(QueryClientProvider, { client }, children),
      });
      const keys = () => invalidate.mock.calls.map((call) => call[0]?.queryKey);
      return { ...view, keys };
    }

    /** Launches a scan whose first poll returns `outcome`. */
    async function run(outcome: Partial<ScanJob>) {
      latest.mockResolvedValueOnce(null);
      latest.mockResolvedValue(makeJob(kind, targetId, outcome));
      launch.mockResolvedValue(makeJob(kind, targetId));
      const view = setup();
      await tick();
      act(() => view.result.current.scan({ full_rescan: true }));
      await tick(2100);
      return view;
    }

    it("starts idle, with nothing to report", async () => {
      latest.mockResolvedValue(null);
      const { result } = setup();
      await tick();
      expect(result.current.isScanning).toBe(false);
      expect(result.current.outcome).toBeNull();
    });

    it("launches with the target and the options", async () => {
      await run({ status: "running" });
      expect(launch).toHaveBeenCalledWith(targetId, { full_rescan: true });
    });

    it("polls every 2s while running and stops once finished", async () => {
      const { result } = await run({ status: "running" });
      const calls = latest.mock.calls.length;
      await tick(2000);
      expect(latest.mock.calls.length).toBe(calls + 1);
      expect(result.current.isScanning).toBe(true);

      latest.mockResolvedValue(
        makeJob(kind, targetId, { status: "succeeded", result: RESULT })
      );
      await tick(2000);
      expect(result.current.isScanning).toBe(false);
      const settled = latest.mock.calls.length;
      await tick(10_000);
      expect(latest.mock.calls.length).toBe(settled);
    });

    it("reports the result and refreshes what the scan changed", async () => {
      const { result, keys } = await run({
        status: "succeeded",
        result: RESULT,
      });
      expect(result.current.outcome).toEqual({
        jobId: "job-1",
        kind: "success",
        result: RESULT,
      });
      expect(keys()).toEqual(invalidated);
    });

    it("reports a partly failed scan as partial, and still refreshes", async () => {
      const partly = { ...RESULT, failed_batches: 1 };
      const { result, keys } = await run({
        status: "succeeded",
        result: partly,
      });
      expect(result.current.outcome).toEqual({
        jobId: "job-1",
        kind: "partial",
        result: partly,
      });
      expect(keys()).toEqual(invalidated);
    });

    it("reports a failed job's own reason and still refreshes", async () => {
      const { result, keys } = await run({
        status: "failed",
        error: "Sample failure",
      });
      expect(result.current.outcome).toMatchObject({
        kind: "error",
        error: { message: "Sample failure" },
      });
      expect(keys()).toEqual(invalidated);
    });

    it.each([404, 409, 500])(
      "reports a %i launch error and refreshes nothing",
      async (status) => {
        latest.mockResolvedValue(null);
        launch.mockRejectedValue({ type: "server", message: "no", status });
        const { result, keys } = setup();
        await tick();
        act(() => result.current.scan());
        await tick();
        expect(result.current.isScanning).toBe(false);
        expect(result.current.outcome).toMatchObject({
          jobId: null,
          kind: "error",
          error: { status },
        });
        expect(keys()).toEqual([]);
      }
    );

    it("dismiss() clears the outcome", async () => {
      const { result } = await run({ status: "succeeded", result: RESULT });
      act(() => result.current.dismiss());
      expect(result.current.outcome).toBeNull();
    });
  }
);
