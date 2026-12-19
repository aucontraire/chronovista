/**
 * Feature 125: the "Reverted" badge appears straight after a full revert.
 *
 * Unlike the sibling suites, this one mocks only the network (apiFetch), so the
 * real useRevertSegment cache patch drives the real segment row.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { TranscriptSegments } from "../TranscriptSegments";
import { apiFetch } from "../../../api/config";
import type { TranscriptSegment } from "../../../types/transcript";

vi.mock("../../../api/config", () => ({ apiFetch: vi.fn() }));

vi.mock("../../../hooks/usePrefersReducedMotion", () => ({
  usePrefersReducedMotion: vi.fn().mockReturnValue(false),
}));

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: vi.fn(() => ({
    getVirtualItems: () => [],
    getTotalSize: () => 0,
    measureElement: vi.fn(),
    scrollToIndex: vi.fn(),
  })),
}));

const mockedApiFetch = vi.mocked(apiFetch);

const correctedSegment: TranscriptSegment = {
  id: 7,
  start_time: 0,
  end_time: 5,
  duration: 5,
  text: "Corrected words",
  has_correction: true,
  corrected_at: "2024-01-15T10:00:00Z",
  correction_count: 1,
};

beforeEach(() => {
  vi.clearAllMocks();
  Element.prototype.scrollIntoView = vi.fn();
  mockedApiFetch.mockImplementation(async (endpoint: string) => {
    if (endpoint.includes("/corrections/revert-preview")) {
      return { data: { target: "original", text: "Original words" } };
    }
    if (endpoint.includes("/corrections/revert")) {
      return {
        data: {
          correction: {
            id: "00000000-0000-0000-0000-000000000001",
            video_id: "test-video",
            language_code: "en",
            segment_id: 7,
            correction_type: "revert",
            original_text: "Corrected words",
            corrected_text: "Original words",
            correction_note: null,
            corrected_by_user_id: null,
            corrected_at: "2024-01-15T12:00:00Z",
            version_number: 2,
            reverts_correction_id: null,
            undone: false,
          },
          segment_state: { has_correction: false, effective_text: "Original words" },
        },
      };
    }
    return {
      data: [correctedSegment],
      pagination: { total: 1, offset: 0, limit: 50, has_more: false },
    };
  });
});

afterEach(() => {
  vi.useRealTimers();
});

describe("Reverted badge after a full revert", () => {
  it("swaps Corrected for Reverted without a reload", async () => {
    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
      <QueryClientProvider client={queryClient}>
        <TranscriptSegments videoId="test-video" languageCode="en" />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Corrected")).toBeInTheDocument();
    expect(screen.queryByText("Reverted")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /revert correction for segment 7/i }));
    await user.click(await screen.findByRole("button", { name: /confirm/i }));

    await waitFor(() => expect(screen.getByText("Reverted")).toBeInTheDocument());
    expect(screen.queryByText("Corrected")).not.toBeInTheDocument();
    expect(screen.getByText("Original words")).toBeInTheDocument();
  });
});
