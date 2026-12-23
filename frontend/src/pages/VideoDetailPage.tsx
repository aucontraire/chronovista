/**
 * VideoDetailPage component displays comprehensive video information.
 *
 * Features:
 * - Video metadata display (title, channel, upload date, duration, views, likes)
 * - Full description with fallback for missing content
 * - Tags displayed as badges (hidden if no tags per edge case)
 * - Back to Videos navigation link (FR-004)
 * - Watch on YouTube external link (FR-006, FR-007, FR-008)
 * - Loading, error, and 404 states
 * - Cascading failure handling (FR-026 through FR-030):
 *   - When video API fails, TranscriptPanel is NOT rendered
 *   - Unified error message with Retry and Back to Videos options
 *   - Consistent error styling using CONTRAST_SAFE_COLORS
 * - Alternative URL form for unavailable videos (T028, FR-015)
 */

import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useBlocker } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { ClassificationSection } from "../components/ClassificationSection";
import { EntityMentionsPanel } from "../components/EntityMentionsPanel";
import { LoadingState } from "../components/LoadingState";
import { TranscriptPanel } from "../components/transcript";
import { UnavailabilityBanner } from "../components/UnavailabilityBanner";
import { VideoEmbed } from "../components/video/VideoEmbed";
import { useDeepLinkParams } from "../hooks/useDeepLinkParams";
import { useVideoDetail } from "../hooks/useVideoDetail";
import { useVideoPlaylists } from "../hooks/useVideoPlaylists";
import { useVideoEntities } from "../hooks/useEntityMentions";
import { useOnboardingStatus } from "../hooks/useOnboarding";
import { useTranscriptDownload } from "../hooks/useTranscriptDownload";
import { useYouTubePlayer } from "../hooks/useYouTubePlayer";
import type { TranscriptSegment } from "../types/transcript";
import { CONTRAST_SAFE_COLORS } from "../styles/tokens";
import { API_BASE_URL, apiFetch, RECOVERY_TIMEOUT } from "../api/config";
import type { RecoveryResultData } from "../types/recovery";
import { useRecoveryStore } from "../stores/recoveryStore";

/**
 * Placeholder image URL for videos without thumbnails.
 * Uses a play icon SVG on gray background matching project patterns.
 */
const PLACEHOLDER_THUMBNAIL = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='640' height='480' viewBox='0 0 640 480'%3E%3Crect fill='%23e2e8f0' width='640' height='480'/%3E%3Cpath fill='%2394a3b8' d='M256 120l96 60-96 60z'/%3E%3C/svg%3E";

/** Default page title when no video is loaded */
const DEFAULT_PAGE_TITLE = "Chronovista";

/**
 * Formats a duration in seconds to MM:SS or HH:MM:SS format.
 */
function formatDuration(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const secs = seconds % 60;

  if (hours > 0) {
    return `${hours}:${minutes.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
  }
  return `${minutes}:${secs.toString().padStart(2, "0")}`;
}

/**
 * Formats a date string to a readable absolute date (e.g., "Jan 15, 2024").
 *
 * @param dateString - ISO 8601 date string
 * @returns Formatted date string in "MMM D, YYYY" format
 */
function formatAbsoluteDate(dateString: string): string {
  const date = new Date(dateString);
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

/**
 * Formats view count with K/M suffixes for readability.
 */
function formatViewCount(count: number | null): string {
  if (count === null) {
    return "-- views";
  }

  if (count >= 1000000) {
    return `${(count / 1000000).toFixed(1)}M views`;
  }

  if (count >= 1000) {
    return `${(count / 1000).toFixed(1)}K views`;
  }

  return `${count} views`;
}

/**
 * Formats like count with K/M suffixes for readability.
 */
function formatLikeCount(count: number | null): string {
  if (count === null) {
    return "-- likes";
  }

  if (count >= 1000000) {
    return `${(count / 1000000).toFixed(1)}M likes`;
  }

  if (count >= 1000) {
    return `${(count / 1000).toFixed(1)}K likes`;
  }

  return `${count} likes`;
}

/**
 * Arrow left icon for back navigation.
 */
function ArrowLeftIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M10.5 19.5 3 12m0 0 7.5-7.5M3 12h18"
      />
    </svg>
  );
}

/**
 * External link icon for YouTube link.
 */
function ExternalLinkIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M13.5 6H5.25A2.25 2.25 0 0 0 3 8.25v10.5A2.25 2.25 0 0 0 5.25 21h10.5A2.25 2.25 0 0 0 18 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25"
      />
    </svg>
  );
}

/**
 * Warning icon for not found state.
 */
function WarningIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M12 9v3.75m9-.75a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-9 3.75h.008v.008H12v-.008Z"
      />
    </svg>
  );
}

/**
 * Exclamation triangle icon for error state.
 */
function ExclamationTriangleIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126ZM12 15.75h.007v.008H12v-.008Z"
      />
    </svg>
  );
}

/**
 * Refresh/retry icon for retry button.
 */
function RefreshIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0 3.181 3.183a8.25 8.25 0 0 0 13.803-3.7M4.031 9.865a8.25 8.25 0 0 1 13.803-3.7l3.181 3.182m0-4.991v4.99"
      />
    </svg>
  );
}

/**
 * Check/checkmark icon for success state.
 */
function CheckIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M4.5 12.75l6 6 9-13.5"
      />
    </svg>
  );
}

/**
 * X/close icon for clear button.
 */
function XMarkIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M6 18L18 6M6 6l12 12"
      />
    </svg>
  );
}

/**
 * Animated spinner icon for loading states.
 */
function SpinnerIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      className={className}
      aria-hidden="true"
    >
      <circle
        className="opacity-25"
        cx="12"
        cy="12"
        r="10"
        stroke="currentColor"
        strokeWidth="4"
      />
      <path
        className="opacity-75"
        fill="currentColor"
        d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
      />
    </svg>
  );
}

/**
 * Download icon for the transcript download button.
 */
function DownloadIcon({ className }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      strokeWidth={1.5}
      stroke="currentColor"
      className={className}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5M16.5 12 12 16.5m0 0L7.5 12m4.5 4.5V3"
      />
    </svg>
  );
}

/**
 * Returns a human-readable error message for a transcript download failure,
 * differentiated by HTTP status code (FR-006).
 *
 * @param status - HTTP status code from the ApiError, or undefined
 * @returns User-facing error message string
 */
function getDownloadErrorMessage(status: number | undefined): string {
  if (status === 503) {
    return "YouTube is temporarily blocking transcript requests. Please wait a few minutes and try again.";
  }
  if (status === 404) {
    return "No transcript is available for this video in any language.";
  }
  return "Failed to download transcript. Please try again.";
}

/**
 * Props for TranscriptDownloadButton component.
 */
interface TranscriptDownloadButtonProps {
  /** The YouTube video ID to download a transcript for */
  videoId: string;
  /** Whether the current user is authenticated with YouTube OAuth */
  isAuthenticated: boolean;
}

/**
 * TranscriptDownloadButton renders a "Download Transcript" action that triggers
 * the backend transcript-fetch pipeline.
 *
 * Implements:
 * - FR-002: Show button only when transcript_summary.count === 0
 * - FR-003: Disabled with tooltip for unauthenticated users
 * - FR-004: Three button label states — idle / loading / error
 * - FR-006: Differentiated error messages for 503, 404, and generic failures
 *
 * After a successful download the parent query cache is invalidated by the
 * useTranscriptDownload hook, which causes VideoDetailPage to re-render with
 * an updated transcript_summary.count > 0 — making this button disappear and
 * the TranscriptPanel appear in its place.
 */
function TranscriptDownloadButton({
  videoId,
  isAuthenticated,
}: TranscriptDownloadButtonProps) {
  const { mutate: download, isPending, isError, error, reset } = useTranscriptDownload({ videoId });

  // Determine button label based on current mutation state (FR-004)
  let buttonLabel: React.ReactNode;
  if (isPending) {
    buttonLabel = (
      <>
        <SpinnerIcon className="w-4 h-4 mr-2 animate-spin" />
        Downloading...
      </>
    );
  } else if (isError) {
    buttonLabel = (
      <>
        <RefreshIcon className="w-4 h-4 mr-2" />
        Download Failed — Retry
      </>
    );
  } else {
    buttonLabel = (
      <>
        <DownloadIcon className="w-4 h-4 mr-2" />
        Download Transcript
      </>
    );
  }

  // Error message differentiated by HTTP status (FR-006)
  const errorMessage = isError ? getDownloadErrorMessage(error?.status) : null;

  const handleClick = () => {
    if (isError) {
      // Reset before retrying so we get a clean mutation state
      reset();
    }
    download({});
  };

  return (
    <div className="mt-6">
      <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-6">
        <h3 className="text-base font-semibold text-slate-900 mb-1">
          Transcript
        </h3>
        <p className="text-sm text-slate-500 mb-4">
          No transcript has been downloaded for this video yet.
        </p>

        {/* Wrap in a span to allow tooltip on disabled button (FR-003) */}
        <span
          title={
            !isAuthenticated
              ? "Sign in to download transcripts."
              : undefined
          }
          className="inline-block"
        >
          <button
            type="button"
            onClick={handleClick}
            disabled={!isAuthenticated || isPending}
            aria-disabled={!isAuthenticated || isPending}
            aria-label={
              isPending
                ? "Downloading transcript, please wait"
                : isError
                  ? "Download failed. Click to retry"
                  : "Download transcript for this video"
            }
            className={`
              inline-flex items-center px-4 py-2
              text-sm font-medium
              rounded-lg
              focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2
              transition-colors
              ${
                !isAuthenticated || isPending
                  ? "bg-slate-300 text-slate-500 cursor-not-allowed"
                  : isError
                    ? "bg-red-600 text-white hover:bg-red-700"
                    : "bg-blue-600 text-white hover:bg-blue-700"
              }
            `}
          >
            {buttonLabel}
          </button>
        </span>

        {/* Differentiated error message (FR-006) */}
        {errorMessage && (
          <p
            className="mt-3 text-sm text-red-600"
            role="alert"
            aria-live="polite"
          >
            {errorMessage}
          </p>
        )}
      </div>
    </div>
  );
}

/**
 * Props for AlternativeUrlForm component.
 */
interface AlternativeUrlFormProps {
  videoId: string;
  currentUrl: string | null;
}

/**
 * AlternativeUrlForm component for setting/updating alternative URLs.
 *
 * Implements:
 * - T028: Alternative URL input form
 * - FR-015: Set/update/clear alternative URL for unavailable videos
 *
 * Features:
 * - Client-side URL validation (HTTP/HTTPS, max 500 chars)
 * - Inline error display
 * - Success feedback
 * - Clear button when URL exists
 * - TanStack Query mutation with cache invalidation
 */
function AlternativeUrlForm({ videoId, currentUrl }: AlternativeUrlFormProps) {
  const [inputValue, setInputValue] = useState(currentUrl ?? "");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [showSuccess, setShowSuccess] = useState(false);

  const queryClient = useQueryClient();

  // Mutation for updating alternative URL
  const updateMutation = useMutation({
    mutationFn: async (url: string | null) => {
      await apiFetch(`/videos/${videoId}/alternative-url`, {
        method: "PATCH",
        body: JSON.stringify({ alternative_url: url }),
      });
    },
    onSuccess: () => {
      // Invalidate video detail query to refresh the banner
      void queryClient.invalidateQueries({ queryKey: ["video", videoId] });

      // Show success message
      setShowSuccess(true);
      setTimeout(() => setShowSuccess(false), 3000);
    },
    onError: (error: unknown) => {
      // Handle API errors
      if (typeof error === "object" && error !== null && "message" in error) {
        setValidationError((error as { message: string }).message);
      } else {
        setValidationError("Failed to update alternative URL.");
      }
    },
  });

  // Validate URL format and length
  const validateUrl = (url: string): string | null => {
    if (!url.trim()) {
      return null; // Empty is valid (will be treated as clear)
    }

    if (url.length > 500) {
      return "URL must be 500 characters or less.";
    }

    try {
      const parsed = new URL(url);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        return "URL must start with http:// or https://.";
      }
    } catch {
      return "Please enter a valid URL.";
    }

    return null;
  };

  // Handle input change
  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const value = e.target.value;
    setInputValue(value);
    setValidationError(null);
    setShowSuccess(false);
  };

  // Handle form submission
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    const trimmedValue = inputValue.trim();
    const error = validateUrl(trimmedValue);

    if (error) {
      setValidationError(error);
      return;
    }

    // Empty string means clear the URL
    const urlToSubmit = trimmedValue === "" ? null : trimmedValue;
    updateMutation.mutate(urlToSubmit);
  };

  // Handle clear button
  const handleClear = () => {
    setInputValue("");
    setValidationError(null);
    setShowSuccess(false);
    updateMutation.mutate(null);
  };

  const hasCurrentUrl = currentUrl !== null && currentUrl !== "";

  return (
    <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-6 mb-6">
      <h3 className="text-lg font-semibold text-slate-900 mb-3">
        Set Alternative URL
      </h3>
      <p className="text-sm text-slate-600 mb-4">
        If this content is available on another platform (e.g., Vimeo, personal website),
        you can save the URL here for future reference.
      </p>

      <form onSubmit={handleSubmit} className="space-y-4">
        <div>
          <label htmlFor="alternative-url-input" className="sr-only">
            Set Alternative URL
          </label>
          <input
            id="alternative-url-input"
            type="text"
            value={inputValue}
            onChange={handleInputChange}
            placeholder="https://example.com/alternative-video"
            aria-describedby="alternative-url-hint"
            aria-invalid={validationError !== null}
            disabled={updateMutation.isPending}
            className={`
              w-full px-4 py-2.5
              text-base
              border rounded-lg
              bg-white
              text-slate-900
              placeholder-slate-400
              focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent
              disabled:bg-slate-50 disabled:text-slate-500 disabled:cursor-not-allowed
              ${validationError ? "border-red-500" : "border-slate-300"}
            `}
          />

          {/* Validation error */}
          {validationError && (
            <p
              id="alternative-url-hint"
              className="mt-2 text-sm text-red-600"
              role="alert"
            >
              {validationError}
            </p>
          )}

          {/* Success message */}
          {showSuccess && !validationError && (
            <p className="mt-2 text-sm text-green-600 flex items-center gap-2">
              <CheckIcon className="w-4 h-4" />
              Alternative URL {inputValue.trim() === "" ? "cleared" : "saved"} successfully.
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* Save/Update button */}
          <button
            type="submit"
            disabled={updateMutation.isPending}
            className="inline-flex items-center px-4 py-2 bg-blue-600 text-white font-medium rounded-lg hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2 disabled:bg-slate-300 disabled:cursor-not-allowed transition-colors"
          >
            {updateMutation.isPending ? "Saving..." : hasCurrentUrl ? "Update URL" : "Save URL"}
          </button>

          {/* Clear button (only show when there's a current URL) */}
          {hasCurrentUrl && !updateMutation.isPending && (
            <button
              type="button"
              onClick={handleClear}
              className="inline-flex items-center gap-2 px-4 py-2 bg-slate-100 text-slate-700 font-medium rounded-lg hover:bg-slate-200 focus:outline-none focus:ring-2 focus:ring-slate-500 focus:ring-offset-2 transition-colors"
            >
              <XMarkIcon className="w-4 h-4" />
              Clear URL
            </button>
          )}
        </div>
      </form>
    </div>
  );
}

/**
 * VideoDetailPage displays comprehensive video metadata.
 *
 * Route: /videos/:videoId
 *
 * Implements:
 * - FR-001: Dedicated video detail page at /videos/{video_id}
 * - FR-002: Display video title, channel, upload date, view count, duration, description
 * - FR-003: Display video tags as badges (if exist)
 * - FR-004: Back to Videos navigation link
 * - FR-006/FR-007/FR-008: Watch on YouTube external link
 * - FR-024: Video not found handling
 */
export function VideoDetailPage() {
  const { videoId } = useParams<{ videoId: string }>();
  const { lang, segmentId, timestamp, clearDeepLinkParams } = useDeepLinkParams();
  const queryClient = useQueryClient();

  // Note: error is destructured but not displayed directly per FR-027 (unified error message)
  const { data: video, isLoading, isError, error: _error, refetch } = useVideoDetail(
    videoId ?? ""
  );

  // Fetch playlists containing this video (T026)
  const { playlists: containingPlaylists } = useVideoPlaylists(videoId ?? "");

  // Fetch entity mentions for this video (T029, Feature 038 US7)
  const { entities: videoEntities, isLoading: entitiesLoading } =
    useVideoEntities(videoId ?? "", lang ?? undefined);

  // Auth state from onboarding status (FR-003: disable download button for unauthenticated users)
  // useOnboardingStatus is likely cached from the onboarding page visit; select avoids re-renders
  // on unrelated onboarding status changes.
  const { data: onboardingStatus } = useOnboardingStatus();
  const isAuthenticated = onboardingStatus?.is_authenticated ?? false;

  // ---------------------------------------------------------------------------
  // YouTube player state (Feature 048) — lifted to this level so seekTo,
  // activeSegmentId, followPlayback, and toggleFollowPlayback can be shared
  // between VideoEmbed (which houses the player iframe) and TranscriptPanel
  // (which renders clickable segments and auto-scrolls during playback).
  //
  // The hook is called unconditionally to satisfy React's rules of hooks.
  // Its containerRef is forwarded to VideoEmbed; its controls are forwarded
  // to TranscriptPanel. When the video has no transcript (hasTranscript=false)
  // the embed is not rendered and those props are not passed to TranscriptPanel.
  //
  // Segments start as [] and are updated via handlePlayerSegmentsChange, which
  // TranscriptPanel calls once segments finish loading from the API. The hook
  // uses a ref internally to track the latest segments array so updating them
  // does not recreate the polling loop.
  // ---------------------------------------------------------------------------
  const [playerSegments, setPlayerSegments] = useState<TranscriptSegment[]>([]);

  const handlePlayerSegmentsChange = useCallback(
    (segments: TranscriptSegment[]) => {
      setPlayerSegments(segments);
    },
    []
  );

  // Enable the player only when the video has a transcript AND is available.
  // This prevents the hook from injecting the YT script and starting the
  // 10-second API-load timeout before the VideoEmbed container div exists in
  // the DOM. When enabled transitions false → true (e.g. after a transcript
  // is downloaded and TanStack Query invalidates the video detail cache) the
  // hook's useEffect re-runs, clears the stale error state, and creates the
  // player normally. Uses optional chaining because `video` may still be
  // undefined at this point in the render (before the null-guard below).
  const playerEnabled =
    (video?.transcript_summary?.count ?? 0) > 0 &&
    video?.availability_status === "available";

  const {
    containerRef: playerContainerRef,
    error: playerError,
    seekTo,
    seekWithoutPlay,
    canSeekWithoutStarting,
    isPlayingOrBuffering,
    activeSegmentId,
    followPlayback,
    toggleFollowPlayback,
  } = useYouTubePlayer({
    videoId: videoId ?? "",
    segments: playerSegments,
    enabled: playerEnabled,
    startSeconds: timestamp,
  });

  // Recovery store actions and session
  const { startRecovery, updatePhase, setResult, setError, setAbortController } = useRecoveryStore();

  // Check if recovery is in progress for navigation blocker
  const isRecoveryActive = useRecoveryStore(
    (s) => s.getActiveSession(videoId ?? "")?.phase === "in-progress"
  );

  // Block navigation when recovery is in progress
  // Note: useBlocker requires a data router (BrowserRouter/RouterProvider), not MemoryRouter
  // In test environments without data router, this will return a safe default state
  let blocker;
  try {
    blocker = useBlocker(isRecoveryActive);
  } catch {
    // Fallback for test environments or non-data-router contexts
    blocker = {
      state: 'unblocked' as const,
      reset: undefined,
      proceed: undefined,
      location: undefined,
    };
  }

  // Recovery mutation (Feature 025, T021, T032 timeout fix, T041 cancel, T044 Zustand integration)
  const recoveryMutation = useMutation({
    mutationFn: async (options?: { startYear?: number; endYear?: number }) => {
      // Start recovery session and get sessionId
      const sessionId = startRecovery(
        videoId ?? "",
        "video",
        video?.title ?? null,
        options
      );

      // Update phase to in-progress
      updatePhase(sessionId, "in-progress");

      // T041: Create AbortController for cancellation
      const controller = new AbortController();
      setAbortController(sessionId, controller);

      const params = new URLSearchParams();
      if (options?.startYear) params.set("start_year", String(options.startYear));
      if (options?.endYear) params.set("end_year", String(options.endYear));
      const qs = params.toString();
      const endpoint = `/videos/${videoId}/recover${qs ? `?${qs}` : ""}`;
      const response = await apiFetch<{ data: RecoveryResultData }>(
        endpoint,
        {
          method: "POST",
          timeout: RECOVERY_TIMEOUT,
          signal: controller.signal,
        }
      );

      return { sessionId, data: response.data };
    },
    onSuccess: ({ sessionId, data }) => {
      // Set result in store
      setResult(sessionId, data);
      // Invalidate video detail query to refresh page data
      void queryClient.invalidateQueries({ queryKey: ["video", videoId] });
    },
    onError: (error: unknown) => {
      // Extract sessionId from context (we need to store it)
      // Since we can't access sessionId from the mutationFn return on error,
      // we get it from the active session
      const session = useRecoveryStore.getState().getActiveSession(videoId ?? "");
      if (session) {
        const errorMessage =
          typeof error === "object" && error !== null && "message" in error
            ? (error as { message: string }).message
            : "Recovery failed";
        setError(session.sessionId, errorMessage);
      }
    },
  });

  // Set browser tab title to "Channel - Video Title" when video loads
  useEffect(() => {
    if (video) {
      const channelName = video.channel_title ?? "Unknown Channel";
      document.title = `${channelName} - ${video.title}`;
    }

    // Reset title on unmount
    return () => {
      document.title = DEFAULT_PAGE_TITLE;
    };
  }, [video]);

  // Loading state
  if (isLoading) {
    return (
      <div className="p-6 lg:p-8">
        <LoadingState count={1} />
      </div>
    );
  }

  // Error state with unified error message (FR-026, FR-027, FR-029, FR-030)
  // When video API fails, TranscriptPanel is NOT rendered (FR-026)
  // Single unified error message prevents multiple error messages (FR-029)
  if (isError) {
    return (
      <div className="p-6 lg:p-8">
        {/* Unified error display with Retry and Back to Videos (FR-027) */}
        <div
          className="bg-gradient-to-br from-red-50 to-amber-50 border border-red-200 rounded-xl shadow-lg p-8 text-center max-w-lg mx-auto"
          role="alert"
          aria-live="polite"
        >
          {/* Error Icon */}
          <div className="mx-auto w-16 h-16 mb-5 text-red-500 bg-red-100 rounded-full p-3">
            <ExclamationTriangleIcon className="w-full h-full" />
          </div>

          {/* Error Message with CONTRAST_SAFE_COLORS (FR-030, NFR-A18) */}
          {/* Using text-gray-900 (16.6:1 contrast ratio) for error title */}
          <p className={`text-xl font-semibold ${CONTRAST_SAFE_COLORS.bodyText} mb-4`}>
            Could not load video.
          </p>

          {/* Action buttons: Retry and Back to Videos */}
          <div className="flex flex-col sm:flex-row items-center justify-center gap-4">
            {/* Retry Button */}
            <button
              type="button"
              onClick={() => void refetch()}
              className="inline-flex items-center px-6 py-3 bg-red-600 text-white font-semibold rounded-lg shadow-md hover:bg-red-700 hover:shadow-lg focus:outline-none focus:ring-2 focus:ring-red-500 focus:ring-offset-2 transition-all duration-200"
            >
              <RefreshIcon className="w-5 h-5 mr-2" />
              Retry
            </button>

            {/* Back to Videos Link */}
            <Link
              to="/videos"
              className="inline-flex items-center px-6 py-3 bg-slate-600 text-white font-semibold rounded-lg shadow-md hover:bg-slate-700 hover:shadow-lg focus:outline-none focus:ring-2 focus:ring-slate-500 focus:ring-offset-2 transition-all duration-200"
            >
              <ArrowLeftIcon className="w-5 h-5 mr-2" />
              Back to Videos
            </Link>
          </div>
        </div>
      </div>
    );
  }

  // 404 state when video not found (FR-024)
  if (!video) {
    return (
      <div className="flex flex-col items-center justify-center min-h-[calc(100vh-4rem)] p-8">
        <div className="bg-white rounded-xl shadow-sm border border-slate-200 p-12 text-center max-w-md">
          {/* Warning Icon */}
          <div className="mx-auto w-16 h-16 mb-6 text-slate-400 bg-slate-100 rounded-full p-4">
            <WarningIcon className="w-full h-full" />
          </div>

          {/* Heading */}
          <h2 className="text-2xl font-bold text-slate-900 mb-3">
            Video Not Found
          </h2>

          {/* Description */}
          <p className="text-slate-600">
            The video you're looking for doesn't exist or has been removed.
          </p>

          {/* Navigation Link */}
          <Link
            to="/videos"
            className="inline-flex items-center mt-6 px-6 py-3 bg-slate-900 text-white font-semibold rounded-lg hover:bg-slate-800 transition-colors focus:outline-none focus:ring-2 focus:ring-slate-900 focus:ring-offset-2"
          >
            <ArrowLeftIcon className="w-5 h-5 mr-2" />
            Back to Videos
          </Link>
        </div>
      </div>
    );
  }

  const {
    video_id,
    title,
    description,
    channel_id,
    channel_title,
    upload_date,
    duration,
    view_count,
    like_count,
    tags,
    category_id,
    category_name,
    topics = [],
    availability_status,
    alternative_url,
    recovered_at,
  } = video;

  const youtubeUrl = `https://www.youtube.com/watch?v=${video_id}`;
  const hasTranscript = (video.transcript_summary?.count ?? 0) > 0;

  return (
    <>
      {/* Navigation Blocker Modal */}
      {blocker.state === "blocked" && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50"
          role="dialog"
          aria-modal="true"
          aria-labelledby="nav-guard-title"
        >
          <div className="bg-white rounded-xl shadow-xl max-w-md mx-4 p-6">
            <h2
              id="nav-guard-title"
              className="text-lg font-semibold text-slate-900 mb-3"
            >
              Recovery in progress
            </h2>
            <p className="text-sm text-slate-600 mb-6">
              Navigating away will not cancel the recovery, but you will lose visibility of the result.
              The AppShell indicator will still show progress.
            </p>
            <div className="flex justify-end gap-3">
              <button
                type="button"
                onClick={() => blocker.reset?.()}
                className="px-4 py-2 text-sm font-medium text-slate-700 bg-white border border-slate-300 rounded-lg hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-500 focus:ring-offset-2"
                autoFocus
              >
                Stay
              </button>
              <button
                type="button"
                onClick={() => blocker.proceed?.()}
                className="px-4 py-2 text-sm font-medium text-white bg-slate-700 rounded-lg hover:bg-slate-800 focus:outline-none focus:ring-2 focus:ring-slate-500 focus:ring-offset-2"
              >
                Leave
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="p-6 lg:p-8">
        {/* Navigation Header */}
        <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
          <Link
            to="/videos"
            className="inline-flex items-center text-slate-600 hover:text-slate-900 transition-colors"
          >
            <ArrowLeftIcon className="w-5 h-5 mr-2" />
            Back to Videos
          </Link>

          <a
            href={youtubeUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center px-4 py-2 bg-red-600 text-white font-semibold rounded-lg hover:bg-red-700 transition-colors focus:outline-none focus:ring-2 focus:ring-red-500 focus:ring-offset-2"
          >
            <ExternalLinkIcon className="w-5 h-5 mr-2" />
            Watch on YouTube
            <span className="sr-only">(opens in new tab)</span>
          </a>
        </div>

        {/* Unavailability Banner (FR-012, FR-020, Feature 025, T044 Zustand integration) */}
        <UnavailabilityBanner
          availabilityStatus={availability_status}
          entityType="video"
          alternativeUrl={alternative_url}
          entityId={video_id}
          onRecover={(options) => recoveryMutation.mutate(options)}
          recoveredAt={recovered_at}
        />

        {/* Alternative URL Form (T028, FR-015) - only for unavailable videos */}
        {availability_status !== "available" && (
          <AlternativeUrlForm videoId={video_id} currentUrl={alternative_url} />
        )}

        {hasTranscript ? (
          <>
            {/* Two-column layout: player (left) + transcript (right) (FR-011, NFR-005) */}
            <div className="grid grid-cols-1 lg:grid-cols-[minmax(400px,1fr)_minmax(400px,1.2fr)] gap-6 items-start">
              {/* Left column: VideoEmbed (sticky on desktop).
                  containerRef and playerError come from useYouTubePlayer (lifted
                  to VideoDetailPage so seekTo/activeSegmentId can be shared with
                  TranscriptPanel — Feature 048 wiring fix). */}
              <div className="lg:sticky lg:top-4">
                <VideoEmbed
                  videoId={video_id}
                  availabilityStatus={availability_status}
                  containerRef={playerContainerRef}
                  playerError={playerError}
                />
              </div>

              {/* Right column: TranscriptPanel.
                  Player controls are forwarded so clicking a segment seeks the
                  player and the active segment is highlighted (Feature 048). */}
              <div>
                <TranscriptPanel
                  videoId={video_id}
                  initialLanguage={lang ?? undefined}
                  targetSegmentId={segmentId ?? undefined}
                  targetTimestamp={timestamp ?? undefined}
                  onDeepLinkComplete={clearDeepLinkParams}
                  seekTo={seekTo}
                  activeSegmentId={activeSegmentId}
                  followPlayback={followPlayback}
                  toggleFollowPlayback={toggleFollowPlayback}
                  seekWithoutPlay={seekWithoutPlay}
                  canSeekWithoutStarting={canSeekWithoutStarting}
                  isPlayingOrBuffering={isPlayingOrBuffering}
                  onSegmentsChange={handlePlayerSegmentsChange}
                />
              </div>
            </div>

            {/* Video metadata below the two-column area */}
            <article className="mt-6 bg-white rounded-xl shadow-md border border-gray-100 overflow-hidden">
              <div className="p-6 lg:p-8">
                <h1 className="text-2xl lg:text-3xl font-bold text-gray-900 mb-4">
                  {title}
                </h1>

                {channel_id && channel_title ? (
                  <Link
                    to={`/channels/${channel_id}`}
                    className="text-lg text-blue-500 hover:text-blue-600 hover:underline transition-colors mb-4 inline-block focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2 rounded"
                  >
                    {channel_title}
                  </Link>
                ) : (
                  <p className="text-lg text-gray-600 mb-4">Unknown Channel</p>
                )}

                <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-gray-500 mb-6">
                  <span className="inline-flex items-center">
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      fill="none"
                      viewBox="0 0 24 24"
                      strokeWidth={1.5}
                      stroke="currentColor"
                      className="w-4 h-4 mr-1"
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 0 1 2.25-2.25h13.5A2.25 2.25 0 0 1 21 7.5v11.25m-18 0A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75m-18 0v-7.5A2.25 2.25 0 0 1 5.25 9h13.5A2.25 2.25 0 0 1 21 11.25v7.5"
                      />
                    </svg>
                    {formatAbsoluteDate(upload_date)}
                  </span>

                  <span className="inline-flex items-center bg-gray-100 px-2 py-0.5 rounded font-mono text-xs">
                    {formatDuration(duration)}
                  </span>

                  <span className="inline-flex items-center">
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      fill="none"
                      viewBox="0 0 24 24"
                      strokeWidth={1.5}
                      stroke="currentColor"
                      className="w-4 h-4 mr-1"
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z"
                      />
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"
                      />
                    </svg>
                    {formatViewCount(view_count)}
                  </span>

                  <span className="inline-flex items-center">
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      fill="none"
                      viewBox="0 0 24 24"
                      strokeWidth={1.5}
                      stroke="currentColor"
                      className="w-4 h-4 mr-1"
                      aria-hidden="true"
                    >
                      <path
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        d="M6.633 10.25c.806 0 1.533-.446 2.031-1.08a9.041 9.041 0 0 1 2.861-2.4c.723-.384 1.35-.956 1.653-1.715a4.498 4.498 0 0 0 .322-1.672V2.75a.75.75 0 0 1 .75-.75 2.25 2.25 0 0 1 2.25 2.25c0 1.152-.26 2.243-.723 3.218-.266.558.107 1.282.725 1.282m0 0h3.126c1.026 0 1.945.694 2.054 1.715.045.422.068.85.068 1.285a11.95 11.95 0 0 1-2.649 7.521c-.388.482-.987.729-1.605.729H13.48c-.483 0-.964-.078-1.423-.23l-3.114-1.04a4.501 4.501 0 0 0-1.423-.23H5.904m10.598-9.75H14.25M5.904 18.5c.083.205.173.405.27.602.197.4-.078.898-.523.898h-.908c-.889 0-1.713-.518-1.972-1.368a12 12 0 0 1-.521-3.507c0-1.553.295-3.036.831-4.398C3.387 9.953 4.167 9.5 5 9.5h1.053c.472 0 .745.556.5.96a8.958 8.958 0 0 0-1.302 4.665c0 1.194.232 2.333.654 3.375Z"
                      />
                    </svg>
                    {formatLikeCount(like_count)}
                  </span>

                  {(video.transcript_summary?.has_corrections ?? false) && (
                    <span
                      className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-amber-100 text-amber-800 border border-amber-200"
                      aria-label="Transcript has corrections"
                    >
                      Corrections
                    </span>
                  )}
                </div>

                <div className="border-t border-gray-100 pt-6">
                  <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wider mb-3">
                    Description
                  </h2>
                  <div className="prose prose-sm max-w-none text-gray-600 whitespace-pre-wrap">
                    {description || "No description available"}
                  </div>
                </div>
              </div>
            </article>
          </>
        ) : (
          /* Single-column layout when no transcript exists (FR-008) */
          <article className="bg-white rounded-xl shadow-md border border-gray-100 overflow-hidden">
            <img
              src={`${API_BASE_URL}/images/videos/${video_id}?quality=sddefault`}
              alt={title}
              className="w-full aspect-video object-cover"
              onError={(e) => {
                e.currentTarget.src = PLACEHOLDER_THUMBNAIL;
              }}
            />

            <div className="p-6 lg:p-8">
              <h1 className="text-2xl lg:text-3xl font-bold text-gray-900 mb-4">
                {title}
              </h1>

              {channel_id && channel_title ? (
                <Link
                  to={`/channels/${channel_id}`}
                  className="text-lg text-blue-500 hover:text-blue-600 hover:underline transition-colors mb-4 inline-block focus:outline-none focus:ring-2 focus:ring-blue-500 focus:ring-offset-2 rounded"
                >
                  {channel_title}
                </Link>
              ) : (
                <p className="text-lg text-gray-600 mb-4">Unknown Channel</p>
              )}

              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-gray-500 mb-6">
                <span className="inline-flex items-center">
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    strokeWidth={1.5}
                    stroke="currentColor"
                    className="w-4 h-4 mr-1"
                    aria-hidden="true"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 0 1 2.25-2.25h13.5A2.25 2.25 0 0 1 21 7.5v11.25m-18 0A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75m-18 0v-7.5A2.25 2.25 0 0 1 5.25 9h13.5A2.25 2.25 0 0 1 21 11.25v7.5"
                    />
                  </svg>
                  {formatAbsoluteDate(upload_date)}
                </span>

                <span className="inline-flex items-center bg-gray-100 px-2 py-0.5 rounded font-mono text-xs">
                  {formatDuration(duration)}
                </span>

                <span className="inline-flex items-center">
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    strokeWidth={1.5}
                    stroke="currentColor"
                    className="w-4 h-4 mr-1"
                    aria-hidden="true"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z"
                    />
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z"
                    />
                  </svg>
                  {formatViewCount(view_count)}
                </span>

                <span className="inline-flex items-center">
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    strokeWidth={1.5}
                    stroke="currentColor"
                    className="w-4 h-4 mr-1"
                    aria-hidden="true"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M6.633 10.25c.806 0 1.533-.446 2.031-1.08a9.041 9.041 0 0 1 2.861-2.4c.723-.384 1.35-.956 1.653-1.715a4.498 4.498 0 0 0 .322-1.672V2.75a.75.75 0 0 1 .75-.75 2.25 2.25 0 0 1 2.25 2.25c0 1.152-.26 2.243-.723 3.218-.266.558.107 1.282.725 1.282m0 0h3.126c1.026 0 1.945.694 2.054 1.715.045.422.068.85.068 1.285a11.95 11.95 0 0 1-2.649 7.521c-.388.482-.987.729-1.605.729H13.48c-.483 0-.964-.078-1.423-.23l-3.114-1.04a4.501 4.501 0 0 0-1.423-.23H5.904m10.598-9.75H14.25M5.904 18.5c.083.205.173.405.27.602.197.4-.078.898-.523.898h-.908c-.889 0-1.713-.518-1.972-1.368a12 12 0 0 1-.521-3.507c0-1.553.295-3.036.831-4.398C3.387 9.953 4.167 9.5 5 9.5h1.053c.472 0 .745.556.5.96a8.958 8.958 0 0 0-1.302 4.665c0 1.194.232 2.333.654 3.375Z"
                    />
                  </svg>
                  {formatLikeCount(like_count)}
                </span>

                {(video.transcript_summary?.has_corrections ?? false) && (
                  <span
                    className="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-amber-100 text-amber-800 border border-amber-200"
                    aria-label="Transcript has corrections"
                  >
                    Corrections
                  </span>
                )}
              </div>

              <div className="border-t border-gray-100 pt-6">
                <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wider mb-3">
                  Description
                </h2>
                <div className="prose prose-sm max-w-none text-gray-600 whitespace-pre-wrap">
                  {description || "No description available"}
                </div>
              </div>
            </div>
          </article>
        )}

        {/* Classification Section (T038-T042, T067-T070) */}
        <div className="mt-6">
          <ClassificationSection
            tags={tags}
            categoryId={category_id}
            categoryName={category_name}
            topics={topics}
            playlists={containingPlaylists}
          />
        </div>

        {/* Entity Mentions Panel (Feature 038, T029, US7; Feature 050, T025; T012 scan button) */}
        <div className="mt-6">
          <EntityMentionsPanel
            videoId={video_id}
            entities={videoEntities}
            isLoading={entitiesLoading}
            hasTranscript={hasTranscript}
          />
        </div>

        {/* Download Transcript Button - shown when no transcript exists (FR-002, FR-003, FR-004, FR-006) */}
        {!hasTranscript && (
          <TranscriptDownloadButton
            videoId={video_id}
            isAuthenticated={isAuthenticated}
          />
        )}

        {/* Back to Videos Link */}
        <div className="mt-6">
          <Link
            to="/videos"
            className="inline-flex items-center text-slate-600 hover:text-slate-900 transition-colors"
          >
            <ArrowLeftIcon className="w-5 h-5 mr-2" />
            Back to Videos
          </Link>
        </div>
      </div>
    </>
  );
}
