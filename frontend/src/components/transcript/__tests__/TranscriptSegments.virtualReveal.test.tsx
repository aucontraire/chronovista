/**
 * Revealing a segment in a virtualized list goes through the virtualizer.
 *
 * The virtualizer owns the scroll element and its own offset. Assigning
 * `scrollTop = index * estimatedHeight` behind its back was undone by its
 * size-change adjustment, so a deep link or step to a segment in the first
 * page never landed. These tests pin that the reveal asks the virtualizer.
 */

import { render, screen } from "@testing-library/react";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TranscriptSegments } from "../TranscriptSegments";
import type { TranscriptSegment } from "../../../types/transcript";

const { scrollToIndexMock } = vi.hoisted(() => ({ scrollToIndexMock: vi.fn() }));

// happy-dom has no layout: give lists a height so a reveal is not deferred as "collapsed"
Object.defineProperty(HTMLElement.prototype, "clientHeight", {
  configurable: true,
  get: () => 300,
});

vi.mock("../../../hooks/useTranscriptSegments", () => ({
  useTranscriptSegments: vi.fn(),
}));
vi.mock("../../../hooks/usePrefersReducedMotion", () => ({
  usePrefersReducedMotion: vi.fn(() => false),
}));
vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: vi.fn(() => ({
    getVirtualItems: () => [],
    getTotalSize: () => 0,
    measureElement: vi.fn(),
    scrollToIndex: scrollToIndexMock,
    scrollElement: {},
  })),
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

describe("TranscriptSegments - virtualized reveal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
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

  it("deep link to a first-page segment asks the virtualizer to centre it, without writing scrollTop", () => {
    render(<TranscriptSegments videoId="vid" languageCode="en" targetSegmentId={26} />);
    act(() => {
      vi.advanceTimersByTime(400);
    });

    expect(scrollToIndexMock).toHaveBeenCalledWith(25, { align: "center" });
    const list = screen.getByRole("region", { name: "Transcript segments" });
    expect(list.scrollTop).toBe(0);
  });

  it("a step reveal asks the virtualizer for the target index", () => {
    render(
      <TranscriptSegments
        videoId="vid"
        languageCode="en"
        stepTarget={{ segmentId: 41, startTime: 200, seq: 1 }}
      />
    );
    act(() => {
      vi.advanceTimersByTime(400);
    });

    expect(scrollToIndexMock).toHaveBeenCalledWith(40, { align: "center" });
    const list = screen.getByRole("region", { name: "Transcript segments" });
    expect(list.scrollTop).toBe(0);
  });

  it("a reveal:false step does not scroll at all", () => {
    render(
      <TranscriptSegments
        videoId="vid"
        languageCode="en"
        stepTarget={{ segmentId: 41, startTime: 200, seq: 1, reveal: false }}
      />
    );
    act(() => {
      vi.advanceTimersByTime(400);
    });

    expect(scrollToIndexMock).not.toHaveBeenCalled();
  });
});
