/**
 * Reveal with the REAL virtualizer (not mocked).
 *
 * The virtualizer owns the scroll element and its own offset. Assigning
 * `scrollTop = index * estimatedHeight` behind its back was undone by its
 * size-change adjustment, so a deep link or step to a segment in the first
 * page never landed. These tests pin that the reveal asks the virtualizer.
 */

import { render } from "@testing-library/react";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TranscriptSegments } from "../TranscriptSegments";
import type { TranscriptSegment } from "../../../types/transcript";

// The list mounts in the same commit as the deep link fires. The real
// virtualizer attaches to its scroll element in a layout effect that runs
// before the list's parent has attached the element's ref, so a scrollToIndex
// issued at once is a silent no-op (virtual-core returns when it has no
// targetWindow) and the later attach scrolls to offset 0.
const { calls } = vi.hoisted(() => ({
  calls: [] as { index: number; attached: boolean }[],
}));

vi.mock("@tanstack/react-virtual", async () => {
  const actual = await vi.importActual<typeof import("@tanstack/react-virtual")>(
    "@tanstack/react-virtual"
  );
  return {
    ...actual,
    useVirtualizer: ((options: Parameters<typeof actual.useVirtualizer>[0]) => {
      const v = actual.useVirtualizer(options);
      const tagged = v as typeof v & { __spied?: boolean };
      if (!tagged.__spied) {
        tagged.__spied = true;
        const original = v.scrollToIndex;
        v.scrollToIndex = (index, opts) => {
          calls.push({ index, attached: v.scrollElement !== null });
          return original(index, opts);
        };
      }
      return v;
    }) as typeof actual.useVirtualizer,
  };
});

// happy-dom has no layout: give lists a height so a reveal is not deferred as "collapsed"
Object.defineProperty(HTMLElement.prototype, "clientHeight", {
  configurable: true,
  get: () => 300,
});

class FakeResizeObserver {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
vi.stubGlobal("ResizeObserver", FakeResizeObserver);

vi.mock("../../../hooks/useTranscriptSegments", () => ({
  useTranscriptSegments: vi.fn(),
}));
vi.mock("../../../hooks/usePrefersReducedMotion", () => ({
  usePrefersReducedMotion: vi.fn(() => false),
}));
vi.mock("../../../hooks/useCorrectSegment", () => ({
  useCorrectSegment: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false, error: null })),
}));
vi.mock("../../../hooks/useRevertPreview", () => ({
  useRevertPreview: vi.fn(() => ({
    data: { data: { target: "previous_correction", text: "alpha" } },
    isError: false,
    error: null,
  })),
}));
vi.mock("../../../hooks/useRevertSegment", () => ({
  useRevertSegment: vi.fn(() => ({ mutate: vi.fn(), isPending: false, isError: false, error: null })),
}));
vi.mock("../../../hooks/useSegmentCorrectionHistory", () => ({
  useSegmentCorrectionHistory: vi.fn().mockReturnValue({ data: undefined, isLoading: false, isError: false }),
}));

import { useTranscriptSegments } from "../../../hooks/useTranscriptSegments";

function makeSegments(count: number): TranscriptSegment[] {
  return Array.from({ length: count }, (_, i) => ({
    id: i + 1,
    text: `Segment ${i + 1} text`,
    start_time: i * 5,
    end_time: (i + 1) * 5,
    duration: 5,
    has_correction: false,
    corrected_at: null,
    correction_count: 0,
  }));
}

function hookReturn(segments: TranscriptSegment[]) {
  return {
    segments,
    totalCount: segments.length,
    isLoading: false,
    isFetchingNextPage: false,
    hasNextPage: false,
    isFetchingPreviousPage: false,
    hasPreviousPage: false,
    isError: false,
    error: null,
    fetchNextPage: vi.fn(),
    fetchPreviousPage: vi.fn(),
    retry: vi.fn(),
    cancelRequests: vi.fn(),
    seekToTimestamp: vi.fn().mockResolvedValue(true),
  };
}

describe("TranscriptSegments - reveal with the real virtualizer", () => {
  beforeEach(() => {
    calls.length = 0;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Element.prototype.scrollIntoView = vi.fn() as unknown as typeof Element.prototype.scrollIntoView;
    vi.mocked(useTranscriptSegments).mockReturnValue(hookReturn(makeSegments(60)));
  });

  afterEach(() => {
    act(() => {
      vi.runOnlyPendingTimers();
    });
    vi.useRealTimers();
  });

  it("a deep link on first mount scrolls once the virtualizer is attached to its scroll element", () => {
    render(<TranscriptSegments videoId="vid" languageCode="en" targetSegmentId={26} />);
    act(() => {
      vi.advanceTimersByTime(500);
    });

    const atTarget = calls.filter((c) => c.index === 25);
    expect(atTarget.length).toBeGreaterThan(0);
    expect(atTarget.every((c) => c.attached)).toBe(true);
  });

  it("a step on first mount is likewise applied only once attached", () => {
    render(
      <TranscriptSegments
        videoId="vid"
        languageCode="en"
        stepTarget={{ segmentId: 41, startTime: 200, seq: 1 }}
      />
    );
    act(() => {
      vi.advanceTimersByTime(500);
    });

    const atTarget = calls.filter((c) => c.index === 40);
    expect(atTarget.length).toBeGreaterThan(0);
    expect(atTarget.every((c) => c.attached)).toBe(true);
  });
});
