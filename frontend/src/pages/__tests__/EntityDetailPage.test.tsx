/**
 * Tests for EntityDetailPage component.
 *
 * Coverage (Feature 038, T034):
 * - Renders loading skeleton during data fetch
 * - Renders 404 state when entity is not found
 * - Renders entity header with canonical name, type badge, description
 * - Shows total mention count and video count in stats row
 * - Renders video list cards with title, channel, mention count, first timestamp
 * - Video card links contain correct deep-link params (?seg=...&t=...)
 * - Empty state when no videos exist for the entity
 * - "Loading more" indicator when isFetchingNextPage
 * - "All N videos loaded" message at end of list
 * - Loads more videos when hasNextPage is true (via hook)
 *
 * Coverage (Feature 052, T008 — Scan for Mentions button):
 * - Renders "Scan for Mentions" button
 * - Button is disabled and shows "Scanning..." during pending state
 * - Button has aria-busy="true" during pending state
 * - Button has title tooltip "A scan is already running" during pending state
 * - Success message with the video count appears after scan
 * - Zero-result success message "No entity mentions found." appears
 * - Error message appears and uses role="alert" for persistence
 * - Scan button triggers the mutation when clicked
 */

import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, within, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  MemoryRouter,
  Routes,
  Route,
  useNavigate,
  type NavigateFunction,
} from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { EntityDetailPage } from "../EntityDetailPage";

// ---------------------------------------------------------------------------
// Mock hooks
// ---------------------------------------------------------------------------

vi.mock("../../hooks/useEntityMentions", () => ({
  useEntityVideos: vi.fn(),
  useVideoEntities: vi.fn(() => ({ entities: [], isLoading: false, isError: false, error: null })),
  useDeleteManualAssociation: vi.fn(() => ({
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    isSuccess: false,
  })),
  useScanEntity: vi.fn(() => ({
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    data: null,
    reset: vi.fn(),
  })),
  useScanVideoEntities: vi.fn(() => ({
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    data: null,
    reset: vi.fn(),
  })),
  useUpdateEntity: vi.fn(() => ({
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    isSuccess: false,
    reset: vi.fn(),
  })),
}));

// Mock PhoneticVariantsSection to avoid it calling useQuery independently,
// which would conflict with the global useQuery mock below.
vi.mock("../../components/corrections/PhoneticVariantsSection", () => ({
  PhoneticVariantsSection: () => <div data-testid="phonetic-variants-stub" />,
}));

// Mock ExclusionPatternsSection to keep tests focused on EntityDetailPage.
vi.mock("../../components/corrections/ExclusionPatternsSection", () => ({
  ExclusionPatternsSection: () => <div data-testid="exclusion-patterns-stub" />,
}));

// Stub the two category panels' hooks so the Categories group framing can be
// asserted deterministically (the global useQuery mock below would otherwise
// feed them the entity payload).
vi.mock("../../hooks/useDistinctiveCategories", () => ({
  DISTINCTIVE_CATEGORY_PAGE_SIZE: 50,
  useDistinctiveCategories: vi.fn(() => ({
    categories: [{ id: "cat-1", name: "Sample Category A" }],
    isLoading: false,
    isError: false,
    error: null,
  })),
}));
vi.mock("../../hooks/useAllCategories", () => ({
  DEFAULT_ENTITY_CATEGORIES_PAGE_SIZE: 50,
  useAllCategories: vi.fn(() => ({
    categories: [
      { id: "cat-all-1", name: "Sample Category B", member_count: 3 },
    ],
    isLoading: false,
    isError: false,
    error: null,
  })),
}));
vi.mock("../../hooks/useSharedCategoryNeighbours", () => ({
  SHARED_CATEGORY_PAGE_SIZE: 12,
  useSharedCategoryNeighbours: vi.fn(() => ({
    neighbours: [],
    isLoading: false,
    isError: false,
    error: null,
  })),
}));

// We need to mock the TanStack Query useQuery to control entity detail fetch
vi.mock("@tanstack/react-query", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@tanstack/react-query")>();
  return {
    ...actual,
    useQuery: vi.fn(),
  };
});

import { useQuery } from "@tanstack/react-query";
import { useEntityVideos, useScanEntity } from "../../hooks/useEntityMentions";
import { useDistinctiveCategories } from "../../hooks/useDistinctiveCategories";
import { useSharedCategoryNeighbours } from "../../hooks/useSharedCategoryNeighbours";
import type { EntityVideoResult } from "../../api/entityMentions";

// ---------------------------------------------------------------------------
// Test data
// ---------------------------------------------------------------------------

const mockEntity = {
  entity_id: "entity-uuid-001",
  canonical_name: "Ada Lovelace",
  entity_type: "person",
  description: "American linguist and political commentator.",
  status: "active",
  mention_count: 42,
  video_count: 3,
  by_source: { manual: 0, transcript: 3, title: 0, description: 0, tag: 0 },
  aliases: [] as { alias_name: string; alias_type: string; occurrence_count: number }[],
  exclusion_patterns: [] as string[],
};

function createMockVideo(overrides: Partial<EntityVideoResult> = {}): EntityVideoResult {
  return {
    video_id: "vid123",
    video_title: "Lovelace on Language",
    channel_name: "Lectures Channel",
    mention_count: 7,
    mentions: [
      { segment_id: 101, start_time: 30.5, mention_text: "Lovelace" },
    ],
    sources: ["transcript"],
    has_manual: false,
    first_mention_time: 30.5,
    upload_date: "2024-06-15T00:00:00+00:00",
    ...overrides,
  };
}

/** Default mock return for useEntityVideos (empty). */
const defaultUseEntityVideos = {
  videos: [],
  total: null,
  pagination: null,
  isLoading: false,
  isError: false,
  error: null,
  hasNextPage: false,
  isFetchingNextPage: false,
  fetchNextPage: vi.fn(),
  loadMoreRef: { current: null },
};

// ---------------------------------------------------------------------------
// Render helper
// ---------------------------------------------------------------------------

function renderPage(entityId = "entity-uuid-001") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/entities/${entityId}`]}>
        <Routes>
          <Route path="/entities/:entityId" element={<EntityDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

// ---------------------------------------------------------------------------
// Setup
// ---------------------------------------------------------------------------

beforeEach(() => {
  vi.clearAllMocks();

  // Default: scan mutation in idle state
  vi.mocked(useScanEntity).mockReturnValue({
    mutate: vi.fn(),
    isPending: false,
    isError: false,
    error: null,
    data: undefined,
    reset: vi.fn(),
    mutateAsync: vi.fn(),
    isSuccess: false,
    isIdle: true,
    status: "idle",
    variables: undefined,
    context: undefined,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    submittedAt: 0,
  } as ReturnType<typeof useScanEntity>);

  // Default: entity loads successfully
  vi.mocked(useQuery).mockReturnValue({
    data: mockEntity,
    isLoading: false,
    isError: false,
    error: null,
    // Required TanStack Query shape fields
    status: "success",
    isFetching: false,
    isPending: false,
    isSuccess: true,
    isRefetching: false,
    isLoadingError: false,
    isRefetchError: false,
    isPaused: false,
    isPlaceholderData: false,
    isStale: false,
    dataUpdatedAt: Date.now(),
    errorUpdatedAt: 0,
    failureCount: 0,
    failureReason: null,
    errorUpdateCount: 0,
    fetchStatus: "idle" as const,
    isFetched: true,
    isFetchedAfterMount: true,
    isInitialLoading: false,
    isEnabled: true,
    refetch: vi.fn(),
    promise: Promise.resolve(mockEntity),
  } as ReturnType<typeof useQuery>);

  // Default: empty video list
  vi.mocked(useEntityVideos).mockReturnValue(defaultUseEntityVideos);
});

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("EntityDetailPage", () => {
  describe("Loading state", () => {
    it("renders loading skeleton when entity is loading", () => {
      vi.mocked(useQuery).mockReturnValue({
        ...({} as ReturnType<typeof useQuery>),
        data: undefined,
        isLoading: true,
        isError: false,
        error: null,
        status: "pending",
        isPending: true,
        isSuccess: false,
        isFetching: true,
        fetchStatus: "fetching" as const,
      } as ReturnType<typeof useQuery>);

      renderPage();
      // Skeleton has aria-label
      expect(screen.getByLabelText(/loading entity details/i)).toBeInTheDocument();
    });
  });

  describe("404 state", () => {
    it("renders 404 message when entity is null", () => {
      vi.mocked(useQuery).mockReturnValue({
        ...({} as ReturnType<typeof useQuery>),
        data: null,
        isLoading: false,
        isError: false,
        error: null,
        status: "success",
        isPending: false,
        isSuccess: true,
        isFetching: false,
        fetchStatus: "idle" as const,
      } as ReturnType<typeof useQuery>);

      renderPage();
      expect(screen.getByText("Entity Not Found")).toBeInTheDocument();
    });

    it("renders 404 with back-to-videos link", () => {
      vi.mocked(useQuery).mockReturnValue({
        ...({} as ReturnType<typeof useQuery>),
        data: null,
        isLoading: false,
        isError: false,
        error: null,
        status: "success",
        isPending: false,
        isSuccess: true,
        isFetching: false,
        fetchStatus: "idle" as const,
      } as ReturnType<typeof useQuery>);

      renderPage();
      const link = screen.getByRole("link", { name: /back to videos/i });
      expect(link).toHaveAttribute("href", "/videos");
    });
  });

  describe("Entity header", () => {
    it("renders the canonical name as the page heading", () => {
      renderPage();
      expect(screen.getByRole("heading", { name: "Ada Lovelace", level: 1 })).toBeInTheDocument();
    });

    it("renders the entity type badge", () => {
      renderPage();
      expect(screen.getByText("Person")).toBeInTheDocument();
    });

    it("renders the entity description", () => {
      renderPage();
      expect(
        screen.getByText("American linguist and political commentator.")
      ).toBeInTheDocument();
    });

    it("shows 'No description available' when description is null", () => {
      vi.mocked(useQuery).mockReturnValue({
        ...({} as ReturnType<typeof useQuery>),
        data: { ...mockEntity, description: null },
        isLoading: false,
        isError: false,
        error: null,
        status: "success",
        isPending: false,
        isSuccess: true,
        isFetching: false,
        fetchStatus: "idle" as const,
      } as ReturnType<typeof useQuery>);

      renderPage();
      expect(screen.getByText(/no description available/i)).toBeInTheDocument();
    });

    it("renders total mention count from entity", () => {
      renderPage();
      expect(screen.getByText("42")).toBeInTheDocument();
    });

    it("renders the association count from entity.video_count, not the paginated total", () => {
      // FR-002: the headline association count must use entity.video_count
      // from the detail response, not the paginated video-list total.
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        total: 10,
      });
      renderPage();
      expect(screen.getByText("3")).toBeInTheDocument();
      expect(screen.getByText(/associations?/i)).toBeInTheDocument();
      expect(screen.queryByText("10")).not.toBeInTheDocument();
    });
  });

  describe("Header portrait", () => {
    function mockEntityWithImage(imageOverrides: Record<string, unknown> = {}) {
      vi.mocked(useQuery).mockReturnValue({
        ...({} as ReturnType<typeof useQuery>),
        data: {
          ...mockEntity,
          enrichment: {
            grounded: true,
            properties: {
              image: {
                values: ["Placeholder_File.jpg"],
                set_at: "2026-02-03T04:05:06Z",
                ...imageOverrides,
              },
            },
            identifiers: [],
          },
        },
        isLoading: false,
        isError: false,
        error: null,
        status: "success",
        isPending: false,
        isSuccess: true,
        isFetching: false,
        fetchStatus: "idle" as const,
      } as ReturnType<typeof useQuery>);
    }

    it("renders the portrait image with the entity image proxy src, including the `?v=` cache-buster", () => {
      mockEntityWithImage();

      renderPage();

      const img = screen.getByRole("img", { name: "Ada Lovelace" });
      expect(img).toHaveAttribute(
        "src",
        expect.stringContaining("/images/entities/entity-uuid-001")
      );
      expect(img.getAttribute("src")).toContain(
        `?v=${encodeURIComponent("2026-02-03T04:05:06Z")}`
      );
    });

    it("wraps the portrait in a link that opens the full-size image in a new tab", () => {
      mockEntityWithImage();

      renderPage();

      const link = screen.getByRole("link", {
        name: /open full-size portrait of ada lovelace/i,
      });
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener");
      expect(link).toHaveAttribute(
        "href",
        expect.stringContaining("/images/entities/entity-uuid-001")
      );
    });

    it("renders a placeholder (not an <img>) when the entity has no image enrichment property", () => {
      renderPage();

      expect(screen.queryByRole("img", { name: "Ada Lovelace" })).not.toBeInTheDocument();
      expect(screen.getByLabelText(/no portrait available/i)).toBeInTheDocument();
    });
  });

  describe("Video list", () => {
    it("renders video cards with title and channel", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [createMockVideo()],
        total: 1,
      });
      renderPage();
      expect(screen.getByText("Lovelace on Language")).toBeInTheDocument();
      expect(screen.getByText("Lectures Channel")).toBeInTheDocument();
    });

    it("renders mention count on video card", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [createMockVideo({ mention_count: 7 })],
        total: 1,
      });
      renderPage();
      expect(screen.getByText("7 mentions")).toBeInTheDocument();
    });

    it("renders first mention timestamp on video card", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mentions: [{ segment_id: 101, start_time: 90.0, mention_text: "Lovelace" }],
            first_mention_time: 90.0,
          }),
        ],
        total: 1,
      });
      renderPage();
      // 90s = 1:30
      expect(screen.getByText(/first at 1:30/i)).toBeInTheDocument();
    });

    it("video card links to the video with deep-link params", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            video_id: "abc123",
            mentions: [{ segment_id: 101, start_time: 30.5, mention_text: "Lovelace" }],
          }),
        ],
        total: 1,
      });
      renderPage();
      const link = screen.getByRole("link", { name: /Lovelace on Language/i });
      expect(link).toHaveAttribute("href", expect.stringContaining("/videos/abc123"));
      expect(link).toHaveAttribute("href", expect.stringContaining("seg=101"));
      expect(link).toHaveAttribute("href", expect.stringContaining("t=30"));
    });

    it("renders empty state when no videos are found", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [],
        total: 0,
      });
      renderPage();
      expect(
        screen.getByText("No videos found for this entity.")
      ).toBeInTheDocument();
    });
  });

  describe("Infinite scroll states", () => {
    it("shows loading indicator when isFetchingNextPage is true", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [createMockVideo()],
        total: 2,
        hasNextPage: true,
        isFetchingNextPage: true,
      });
      renderPage();
      expect(screen.getByText(/loading more videos/i)).toBeInTheDocument();
    });

    it("shows 'all videos loaded' message at end of list", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [createMockVideo()],
        total: 1,
        hasNextPage: false,
        isFetchingNextPage: false,
      });
      renderPage();
      expect(screen.getByText(/1 video loaded/i)).toBeInTheDocument();
    });
  });

  describe("Video list loading", () => {
    it("shows video list skeleton while videos are loading", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        isLoading: true,
      });
      renderPage();
      // Skeleton is present — header should still be visible
      expect(screen.getByRole("heading", { name: "Ada Lovelace", level: 1 })).toBeInTheDocument();
    });
  });

  describe("Source badges (Feature 050 US2)", () => {
    it("shows transcript badge for transcript source", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mention_count: 5,
            sources: ["transcript"],
            has_manual: false,
          }),
        ],
        total: 1,
      });
      renderPage();
      const badge = screen.getByTestId("transcript-badge");
      expect(badge).toBeInTheDocument();
      expect(badge.textContent).toContain("5");
    });

    it("shows manual badge when has_manual is true", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mention_count: 3,
            sources: ["manual", "transcript"],
            has_manual: true,
          }),
        ],
        total: 1,
      });
      renderPage();
      expect(screen.getByTestId("manual-badge")).toBeInTheDocument();
    });

    it("shows combined badges for dual-source video", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mention_count: 4,
            sources: ["transcript", "manual"],
            has_manual: true,
          }),
        ],
        total: 1,
      });
      renderPage();
      expect(screen.getByTestId("transcript-badge")).toBeInTheDocument();
      expect(screen.getByTestId("manual-badge")).toBeInTheDocument();
    });

    it("shows 'Manually linked' label for manual-only video", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mention_count: 0,
            mentions: [],
            sources: ["manual"],
            has_manual: true,
            first_mention_time: null,
          }),
        ],
        total: 1,
      });
      renderPage();
      expect(screen.getByText("Manually linked")).toBeInTheDocument();
    });

    it("links to video with timestamp for transcript mention", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            video_id: "abc_ts",
            mention_count: 2,
            mentions: [{ segment_id: 50, start_time: 60.0, mention_text: "Lovelace" }],
            sources: ["transcript"],
            has_manual: false,
            first_mention_time: 60.0,
          }),
        ],
        total: 1,
      });
      renderPage();
      const link = screen.getByRole("link", { name: /Lovelace on Language/i });
      expect(link).toHaveAttribute("href", expect.stringContaining("t=60"));
    });

    it("links to video without timestamp for manual-only", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            video_id: "abc_manual",
            mention_count: 0,
            mentions: [],
            sources: ["manual"],
            has_manual: true,
            first_mention_time: null,
          }),
        ],
        total: 1,
      });
      renderPage();
      const link = screen.getByRole("link", { name: /Lovelace on Language/i });
      expect(link).toHaveAttribute("href", "/videos/abc_manual");
      expect(link).not.toHaveAttribute("href", expect.stringContaining("t="));
    });

    it("does not show transcript badge for manual-only video", () => {
      vi.mocked(useEntityVideos).mockReturnValue({
        ...defaultUseEntityVideos,
        videos: [
          createMockVideo({
            mention_count: 0,
            mentions: [],
            sources: ["manual"],
            has_manual: true,
            first_mention_time: null,
          }),
        ],
        total: 1,
      });
      renderPage();
      expect(screen.queryByTestId("transcript-badge")).not.toBeInTheDocument();
      expect(screen.getByTestId("manual-badge")).toBeInTheDocument();
    });
  });

  // ---------------------------------------------------------------------------
  // Scan for Mentions button (Feature 052, T008)
  // ---------------------------------------------------------------------------

  describe("Scan for Mentions button", () => {
    it("renders a 'Scan for Mentions' button in the entity header", () => {
      renderPage();
      expect(
        screen.getByRole("button", { name: /scan for mentions/i })
      ).toBeInTheDocument();
    });

    it("always requests a full rebuild, never an incremental scan", () => {
      // The behaviour, as opposed to the label. An incremental scan only ADDS
      // mentions, so any subtractive edit — removing an alias, adding an
      // exclusion pattern, and later enabling case-sensitivity — leaves the
      // matches it should have retracted in place. The scan then reports
      // success while the wrong mentions survive, which is worse than an
      // error. Renaming the button would pass every other test in this file.
      const mockMutate = vi.fn();
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();
      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      expect(mockMutate).toHaveBeenCalledTimes(1);
      const [variables] = mockMutate.mock.calls[0] as [
        { options?: { full_rescan?: boolean; sources?: string[] } },
      ];
      expect(variables.options?.full_rescan).toBe(true);
      // All three sources, or a "rebuild" silently skips two of them.
      expect(variables.options?.sources).toEqual([
        "transcript",
        "title",
        "description",
      ]);
    });

    it("tells the user hand-curated mentions survive the rebuild", () => {
      // The delete is scoped to detection_method='rule_match', so manual and
      // correction-derived mentions are preserved — but nobody can infer that
      // from a button labelled "Scan", and the cost of guessing wrong is
      // that they never press it.
      renderPage();
      expect(
        screen.getByText(/added or corrected by hand are kept/i)
      ).toBeInTheDocument();
    });

    it("button is enabled in idle state", () => {
      renderPage();
      const button = screen.getByRole("button", { name: /scan for mentions/i });
      expect(button).not.toBeDisabled();
    });

    it("button is disabled and shows 'Scanning...' text when isPending is true", () => {
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: vi.fn(),
        isPending: true,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        // Required mutation shape fields
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: false,
        status: "pending",
        variables: { entityId: "test-entity-id" },
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: Date.now(),
      } as ReturnType<typeof useScanEntity>);

      renderPage();
      // Pending is shown only for the target whose scan was launched here.
      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      const button = screen.getByRole("button", { name: /scanning/i });
      expect(button).toBeDisabled();
      expect(button).toHaveTextContent(/scanning/i);
    });

    it("button has aria-busy='true' when isPending is true", () => {
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: vi.fn(),
        isPending: true,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: false,
        status: "pending",
        variables: { entityId: "test-entity-id" },
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: Date.now(),
      } as ReturnType<typeof useScanEntity>);

      renderPage();
      // Pending is shown only for the target whose scan was launched here.
      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      const button = screen.getByRole("button", { name: /scanning/i });
      expect(button).toHaveAttribute("aria-busy", "true");
    });

    it("button has tooltip 'A scan is already running' when isPending is true", () => {
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: vi.fn(),
        isPending: true,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: false,
        status: "pending",
        variables: { entityId: "test-entity-id" },
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: Date.now(),
      } as ReturnType<typeof useScanEntity>);

      renderPage();
      // Pending is shown only for the target whose scan was launched here.
      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      const button = screen.getByRole("button", { name: /scanning/i });
      expect(button).toHaveAttribute("title", "A scan is already running");
    });

    it("button does not have title tooltip in idle state", () => {
      renderPage();
      const button = screen.getByRole("button", { name: /scan for mentions/i });
      expect(button).not.toHaveAttribute("title");
    });

    it("calls scanMutation.mutate with the entityId when the scan button is clicked", () => {
      const mockMutate = vi.fn();
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage("entity-uuid-001");

      const button = screen.getByRole("button", { name: /scan for mentions/i });
      fireEvent.click(button);

      expect(mockMutate).toHaveBeenCalledOnce();
      expect(mockMutate).toHaveBeenCalledWith(
        expect.objectContaining({ entityId: "entity-uuid-001" }),
        expect.any(Object)
      );
    });

    it("success message with the video count appears after a scan finds results", () => {
      // Simulate the component having received scan result data by rendering
      // with a mutate that immediately calls onSuccess in the click handler.
      // We verify the component shows success message text patterns that match
      // the actual implementation strings: "Scan complete. Found in N video(s)."
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        // Simulate an immediate onSuccess callback
        callbacks?.onSuccess?.({
          data: {
            mentions_found: 7,
            unique_videos: 3,
            segments_scanned: 100,
            mentions_skipped: 0,
            unique_entities: 1,
            duration_seconds: 0.5,
            dry_run: false,
          },
        });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      const button = screen.getByRole("button", { name: /scan for mentions/i });
      fireEvent.click(button);

      expect(screen.getByText("Scan complete. Found in 3 videos.")).toBeInTheDocument();
    });

    it("success message 'No entity mentions found.' appears when scan returns zero results", () => {
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onSuccess?.({
          data: {
            mentions_found: 0,
            unique_videos: 0,
            segments_scanned: 80,
            mentions_skipped: 0,
            unique_entities: 0,
            duration_seconds: 0.2,
            dry_run: false,
          },
        });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      const button = screen.getByRole("button", { name: /scan for mentions/i });
      fireEvent.click(button);

      expect(screen.getByText("No entity mentions found.")).toBeInTheDocument();
    });

    it.each([
      [212, "Scan complete. Found in 212 videos."],
      [1, "Scan complete. Found in 1 video."],
    ])(
      "reports the scan as complete when %i video(s) matched but no mention was newly written",
      (uniqueVideos, expected) => {
        const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
          callbacks?.onSuccess?.({
            data: {
              mentions_found: 0,
              unique_videos: uniqueVideos,
              segments_scanned: 80,
              mentions_skipped: 0,
              unique_entities: 1,
              duration_seconds: 0.2,
              dry_run: false,
            },
          });
        });

        vi.mocked(useScanEntity).mockReturnValue({
          mutate: mockMutate,
          isPending: false,
          isError: false,
          error: null,
          data: undefined,
          reset: vi.fn(),
          mutateAsync: vi.fn(),
          isSuccess: false,
          isIdle: true,
          status: "idle",
          variables: undefined,
          context: undefined,
          failureCount: 0,
          failureReason: null,
          isPaused: false,
          submittedAt: 0,
        } as ReturnType<typeof useScanEntity>);

        renderPage();
        fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

        // Exact text: the message carries no mention count.
        expect(screen.getByText(expected)).toBeInTheDocument();
        expect(screen.queryByText(/no entity mentions found/i)).not.toBeInTheDocument();
      }
    );

    it("success message uses role='status' for polite announcement", () => {
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onSuccess?.({
          data: {
            mentions_found: 5,
            unique_videos: 2,
            segments_scanned: 100,
            mentions_skipped: 0,
            unique_entities: 1,
            duration_seconds: 0.3,
            dry_run: false,
          },
        });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      // Other panels on the page (e.g. "Referenced by" empty state) also use role=status.
      const statusEl = screen
        .getAllByRole("status")
        .find((el) => /scan complete/i.test(el.textContent ?? ""));
      expect(statusEl).toBeInTheDocument();
    });

    it("error message appears with role='alert' when scan fails", () => {
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onError?.({ status: 500, message: "Internal server error" });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      const alertEl = screen.getByRole("alert");
      expect(alertEl).toBeInTheDocument();
      expect(alertEl).toHaveTextContent(/scan service unavailable|scan failed/i);
    });

    it("shows 404-specific error message when entity is not found during scan", () => {
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onError?.({ status: 404, message: "Entity not found" });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      expect(screen.getByRole("alert")).toHaveTextContent(/entity not found/i);
    });

    it("shows a distinct 'already running' message on a 409 launch conflict", () => {
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onError?.({ status: 409, message: "A scan is already in progress for this entity" });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      expect(screen.getByRole("alert")).toHaveTextContent(/already running/i);
    });

    it("shows the job's real failure reason (not a generic message) when the async scan job fails", () => {
      // A job that fails asynchronously (after launch succeeded) surfaces via
      // onError with no HTTP status — just the backend's real error string.
      const mockMutate = vi.fn().mockImplementation((_vars, callbacks) => {
        callbacks?.onError?.({ message: "Database connection lost during scan" });
      });

      vi.mocked(useScanEntity).mockReturnValue({
        mutate: mockMutate,
        isPending: false,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: true,
        status: "idle",
        variables: undefined,
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: 0,
      } as ReturnType<typeof useScanEntity>);

      renderPage();

      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      expect(screen.getByRole("alert")).toHaveTextContent(
        "Database connection lost during scan"
      );
    });

    it("shows a 'Scanning… (this can take a few minutes)' status message while the job is running", () => {
      vi.mocked(useScanEntity).mockReturnValue({
        mutate: vi.fn(),
        isPending: true,
        isError: false,
        error: null,
        data: undefined,
        reset: vi.fn(),
        mutateAsync: vi.fn(),
        isSuccess: false,
        isIdle: false,
        status: "pending",
        variables: { entityId: "entity-uuid-001" },
        context: undefined,
        failureCount: 0,
        failureReason: null,
        isPaused: false,
        submittedAt: Date.now(),
      } as ReturnType<typeof useScanEntity>);

      renderPage();
      // Pending is shown only for the target whose scan was launched here.
      fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));

      expect(
        screen.getByText(/scanning.*this can take a few minutes/i)
      ).toBeInTheDocument();
    });
  });

  // -------------------------------------------------------------------------
  // Feature 089: accordion grouping
  // -------------------------------------------------------------------------

  describe("Accordion groups (Feature 089)", () => {
    const GROUPS = [
      { id: "knowledge-base", title: "Knowledge base", open: true },
      { id: "mention-matching", title: "Mention matching", open: false },
      { id: "categories", title: "Categories", open: true },
      { id: "appears-with", title: "Appears with", open: true },
      { id: "videos", title: "Videos", open: true },
    ] as const;

    function getGroup(id: string): HTMLElement {
      return screen.getByTestId(`entity-group-${id}`);
    }

    function headerOf(group: HTMLElement): HTMLElement {
      // The header is the group's first button.
      const header = group.querySelector<HTMLElement>(":scope > button");
      if (header === null) throw new Error("accordion header not found");
      return header;
    }

    function expandAll() {
      for (const g of GROUPS) {
        const header = headerOf(getGroup(g.id));
        if (header.getAttribute("aria-expanded") === "false") {
          fireEvent.click(header);
        }
      }
    }

    describe("zero-regression guard (FR-002 / SC-001)", () => {
      it("keeps every pre-reorg capability reachable inside exactly one group", () => {
        vi.mocked(useEntityVideos).mockReturnValue({
          ...defaultUseEntityVideos,
          videos: [createMockVideo()],
        });
        renderPage();
        expandAll();

        // Header card (not a group): name editor.
        expect(
          screen.getByRole("button", {
            name: /edit name and description for ada lovelace/i,
          })
        ).toBeInTheDocument();

        const knowledge = within(getGroup("knowledge-base"));
        expect(knowledge.getByRole("heading", { name: "Enrichment" })).toBeInTheDocument();
        expect(knowledge.getByRole("heading", { name: "Referenced by" })).toBeInTheDocument();

        const matching = within(getGroup("mention-matching"));
        expect(matching.getByRole("heading", { name: "Aliases" })).toBeInTheDocument();
        expect(matching.getByRole("textbox", { name: "Alias name" })).toBeInTheDocument();
        expect(matching.getByRole("button", { name: "Add" })).toBeInTheDocument();
        expect(matching.getByTestId("phonetic-variants-stub")).toBeInTheDocument();
        expect(matching.getByTestId("exclusion-patterns-stub")).toBeInTheDocument();
        expect(matching.getByRole("heading", { name: "Tags" })).toBeInTheDocument();

        const categories = within(getGroup("categories"));
        expect(
          categories.getByRole("heading", { name: "All categories" })
        ).toBeInTheDocument();
        // Non-default views are behind lazy-mounted tabs (Feature 090).
        fireEvent.click(categories.getByTestId("category-tab-distinctive"));
        expect(
          categories.getByRole("heading", { name: "Distinctive — only this entity" })
        ).toBeInTheDocument();
        fireEvent.click(categories.getByTestId("category-tab-shared"));
        expect(
          categories.getByRole("heading", { name: "Shares categories with" })
        ).toBeInTheDocument();

        const appearsWith = within(getGroup("appears-with"));
        expect(appearsWith.getByRole("heading", { name: "Appears with" })).toBeInTheDocument();
        expect(appearsWith.queryByRole("heading", { name: "Referenced by" })).not.toBeInTheDocument();

        const videos = within(getGroup("videos"));
        expect(videos.getByRole("heading", { name: "Videos" })).toBeInTheDocument();
        expect(videos.getByLabelText("Include unavailable videos")).toBeInTheDocument();
        expect(videos.getByText("Lovelace on Language")).toBeInTheDocument();
      });
    });

    describe("grouping", () => {
      it("renders the five named groups with the expected default state", () => {
        renderPage();
        for (const g of GROUPS) {
          const header = headerOf(getGroup(g.id));
          expect(header).toHaveTextContent(g.title);
          expect(header).toHaveAttribute("aria-expanded", String(g.open));
        }
      });

      it("keeps the header card outside the accordion groups", () => {
        renderPage();
        const nameEditor = screen.getByRole("heading", { name: "Ada Lovelace", level: 1 });
        for (const g of GROUPS) {
          expect(getGroup(g.id)).not.toContainElement(nameEditor);
        }
      });

      it("collapses and expands each group independently", () => {
        renderPage();
        const appearsWith = headerOf(getGroup("appears-with"));
        const categories = headerOf(getGroup("categories"));

        fireEvent.click(appearsWith);
        expect(appearsWith).toHaveAttribute("aria-expanded", "false");
        expect(categories).toHaveAttribute("aria-expanded", "true");
        expect(headerOf(getGroup("videos"))).toHaveAttribute("aria-expanded", "true");

        fireEvent.click(appearsWith);
        expect(appearsWith).toHaveAttribute("aria-expanded", "true");
      });

      it("shows each section's own empty state inside its open group for a sparse entity", () => {
        renderPage();
        expect(
          within(getGroup("mention-matching")).getByText("No aliases registered.")
        ).toBeInTheDocument();
        expect(
          within(getGroup("videos")).getByText("No videos found for this entity.")
        ).toBeInTheDocument();
        // Mention matching (low-frequency knobs) stays collapsed.
        expect(headerOf(getGroup("mention-matching"))).toHaveAttribute(
          "aria-expanded",
          "false"
        );
      });

      it("renders content in every group for a maximal entity", () => {
        vi.mocked(useQuery).mockReturnValue({
          ...({} as ReturnType<typeof useQuery>),
          data: {
            ...mockEntity,
            aliases: [
              {
                id: "alias-1",
                alias_name: "Countess Ada",
                alias_type: "name_variant",
                occurrence_count: 2,
              },
            ],
          },
          isLoading: false,
          isError: false,
          error: null,
          status: "success",
          isPending: false,
          isSuccess: true,
          isFetching: false,
          fetchStatus: "idle" as const,
        } as ReturnType<typeof useQuery>);
        vi.mocked(useEntityVideos).mockReturnValue({
          ...defaultUseEntityVideos,
          videos: [createMockVideo()],
        });
        renderPage();
        expandAll();

        expect(within(getGroup("mention-matching")).getByText("Countess Ada")).toBeInTheDocument();
        expect(
          within(getGroup("videos")).getByText("Lovelace on Language")
        ).toBeInTheDocument();
        for (const g of GROUPS) {
          const region = document.getElementById(
            headerOf(getGroup(g.id)).getAttribute("aria-controls") ?? ""
          );
          expect(region).not.toBeNull();
          expect(region).toBeVisible();
        }
      });
    });

    describe("accessibility (FR-006 / SC-006)", () => {
      it("exposes every group header as a focusable button in document order", () => {
        renderPage();
        const headers = GROUPS.map((g) => headerOf(getGroup(g.id)));
        for (const h of headers) {
          expect(h.tagName).toBe("BUTTON");
          expect(h).toHaveAttribute("type", "button");
          expect(h).not.toHaveAttribute("tabindex", "-1");
        }
        for (let i = 1; i < headers.length; i++) {
          const prev = headers[i - 1];
          const cur = headers[i];
          if (prev === undefined || cur === undefined) throw new Error("missing header");
          expect(
            prev.compareDocumentPosition(cur) & Node.DOCUMENT_POSITION_FOLLOWING
          ).toBeTruthy();
        }
      });

      it("reaches each header with Tab and toggles it with Enter and Spacebar", async () => {
        const user = userEvent.setup();
        renderPage();
        const matching = headerOf(getGroup("mention-matching"));
        const appearsWith = headerOf(getGroup("appears-with"));

        // Tab forward until the Mention matching header is focused.
        for (let i = 0; i < 200 && document.activeElement !== matching; i++) {
          await user.tab();
        }
        expect(matching).toHaveFocus();

        await user.keyboard("{Enter}");
        expect(matching).toHaveAttribute("aria-expanded", "true");
        await user.keyboard(" ");
        expect(matching).toHaveAttribute("aria-expanded", "false");

        for (let i = 0; i < 200 && document.activeElement !== appearsWith; i++) {
          await user.tab();
        }
        expect(appearsWith).toHaveFocus();
        await user.keyboard("{Enter}");
        expect(appearsWith).toHaveAttribute("aria-expanded", "false");
      });

      it("links each header to a labelled region via aria-controls", () => {
        renderPage();
        for (const g of GROUPS) {
          const header = headerOf(getGroup(g.id));
          const controlsId = header.getAttribute("aria-controls");
          expect(controlsId).toBeTruthy();
          const region = document.getElementById(controlsId ?? "");
          expect(region).not.toBeNull();
          expect(region).toHaveAttribute("aria-labelledby", header.id);
        }
      });
    });
  });
  describe("Categories group framing (Feature 089, SC-004)", () => {
    // Known state for every test: distinctive has content (so its heading
    // renders), shared is empty. Error tests override locally; this reset
    // stops that state leaking into the next test.
    beforeEach(() => {
      vi.mocked(useDistinctiveCategories).mockReturnValue({
        categories: [{ id: "cat-1", name: "Sample Category A" }],
        isLoading: false,
        isError: false,
        error: null,
      });
      vi.mocked(useSharedCategoryNeighbours).mockReturnValue({
        neighbours: [],
        isLoading: false,
        isError: false,
        error: null,
      });
    });

    function activate(key: string) {
      fireEvent.click(screen.getByTestId(`category-tab-${key}`));
    }

    it("renders a tablist defaulting to All categories with its panel shown", () => {
      renderPage();
      const group = screen.getByTestId("entity-group-categories");
      expect(
        within(group).getByRole("button", { name: "Categories" })
      ).toBeInTheDocument();
      expect(within(group).getByTestId("entity-category-tabs")).toBeInTheDocument();
      expect(within(group).getByRole("tablist")).toBeInTheDocument();
      expect(screen.getByTestId("category-tab-all")).toHaveAttribute(
        "aria-selected",
        "true"
      );
      expect(within(group).getByTestId("all-categories-panel")).toBeInTheDocument();
    });

    it("orders the tabs All, Shares, Category members, Distinctive", () => {
      renderPage();
      expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual([
        "All categories",
        "Shares categories with",
        "Category members",
        "Distinctive — only this entity",
      ]);
    });

    it("shows one panel at a time and keeps the others unmounted (SC-002)", () => {
      renderPage();
      expect(screen.queryByTestId("shared-categories-panel")).not.toBeInTheDocument();
      expect(
        screen.queryByTestId("distinctive-categories-panel")
      ).not.toBeInTheDocument();

      activate("shared");
      expect(screen.getByTestId("shared-categories-panel")).toBeInTheDocument();
      expect(screen.queryByTestId("all-categories-panel")).not.toBeInTheDocument();
      expect(
        screen.queryByTestId("distinctive-categories-panel")
      ).not.toBeInTheDocument();

      activate("distinctive");
      expect(
        screen.getByTestId("distinctive-categories-panel")
      ).toBeInTheDocument();
      expect(screen.queryByTestId("shared-categories-panel")).not.toBeInTheDocument();
    });

    it("reaches the shared and distinctive panels by tab (SC-003)", () => {
      renderPage();
      activate("shared");
      expect(
        screen.getByRole("heading", { name: "Shares categories with" })
      ).toBeInTheDocument();
      activate("distinctive");
      expect(
        screen.getByRole("heading", { name: "Distinctive — only this entity" })
      ).toBeInTheDocument();
    });

    it("distinctive panel errors inside its tab without affecting the others", () => {
      vi.mocked(useDistinctiveCategories).mockReturnValue({
        categories: [],
        isLoading: false,
        isError: true,
        error: new Error("boom"),
      });
      renderPage();
      activate("distinctive");
      expect(screen.getByTestId("distinctive-categories-error")).toHaveAttribute(
        "role",
        "alert"
      );
      activate("shared");
      expect(screen.getByTestId("shared-categories-panel")).toBeInTheDocument();
    });

    it("keeps every category panel inside the Categories group", () => {
      renderPage();
      const group = screen.getByTestId("entity-group-categories");
      const views: ReadonlyArray<readonly [string, string]> = [
        ["all", "All categories"],
        ["shared", "Shares categories with"],
        ["distinctive", "Distinctive — only this entity"],
      ];
      for (const [key, name] of views) {
        activate(key);
        const heading = screen.getByRole("heading", { name });
        expect(group.contains(heading)).toBe(true);
      }
    });
  });
});

// ---------------------------------------------------------------------------
// The page instance is reused across entities; scan state must not follow
// ---------------------------------------------------------------------------

describe("EntityDetailPage scan state across entities", () => {
  const FIRST = "entity-uuid-001";
  const SECOND = "entity-uuid-002";

  let navigate: NavigateFunction;
  let pending: boolean;
  let callbacks: {
    onSuccess?: (data: unknown) => void;
    onError?: (error: unknown) => void;
  };

  function CaptureNavigate() {
    navigate = useNavigate();
    return null;
  }

  function startScanOnFirst() {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={[`/entities/${FIRST}`]}>
          <CaptureNavigate />
          <Routes>
            <Route path="/entities/:entityId" element={<EntityDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );
    fireEvent.click(screen.getByRole("button", { name: /scan for mentions/i }));
  }

  const goTo = (entityId: string) =>
    act(() => {
      void navigate(`/entities/${entityId}`);
    });

  beforeEach(() => {
    pending = false;
    vi.mocked(useScanEntity).mockImplementation(
      () =>
        ({
          isPending: pending,
          mutate: (_variables: unknown, next: typeof callbacks) => {
            pending = true;
            callbacks = next;
          },
        }) as unknown as ReturnType<typeof useScanEntity>
    );
  });

  function expectIdle() {
    const button = screen.getByRole("button", { name: /scan for mentions/i });
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute("aria-busy");
    expect(button).not.toHaveAttribute("title");
    expect(screen.queryByText(/scanning/i)).not.toBeInTheDocument();
  }

  it("shows an idle button on another entity while the first one scans", () => {
    startScanOnFirst();
    goTo(SECOND);
    expectIdle();
  });

  it("shows 'Scanning...' again on returning to the first entity mid-scan", () => {
    startScanOnFirst();
    goTo(SECOND);
    expectIdle();
    goTo(FIRST);
    expect(screen.getByRole("button", { name: /scanning/i })).toBeDisabled();
  });

  it("does not show the first entity's success on the second", () => {
    startScanOnFirst();
    goTo(SECOND);
    act(() => {
      pending = false;
      callbacks.onSuccess?.({ data: { unique_videos: 3 } });
    });
    expect(screen.queryByText(/scan complete/i)).not.toBeInTheDocument();
  });

  it("does not show the first entity's error on the second", () => {
    startScanOnFirst();
    goTo(SECOND);
    act(() => {
      pending = false;
      callbacks.onError?.({ message: "Sample failure" });
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    goTo(FIRST);
    expect(screen.getByRole("alert")).toHaveTextContent("Sample failure");
  });
});
