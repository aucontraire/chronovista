/**
 * TranscriptSegments component for displaying transcript segments with infinite scroll.
 *
 * Implements:
 * - FR-018: Timestamped segments with timestamp on left, text on right
 * - FR-020c-f: Infinite scroll with trigger 200px from bottom
 * - FR-020d: 3 skeleton segments during loading
 * - FR-020e: "End of transcript" indicator
 * - FR-020f: User can scroll during loading
 * - FR-025a-d: Error handling with retry and segment preservation
 * - NFR-A11-A15: Keyboard scrolling and accessibility
 * - NFR-P12-P16: Virtualization for 500+ segments
 * - NFR-R06: Responsive text sizing
 * - Feature 035 (T023): Inline correction edit mode
 *   - US-4: Inline editing with validation
 *   - US-8: Screen reader announcements for correction state
 *   - US-10: Optimistic update feedback
 *   - NFR-003: Virtualizer height notification on edit mode toggle
 *   - NFR-004: Motion preferences for transition animations
 * - Feature 048 (T013): Click-to-seek with edit-mode guard and keyboard accessibility
 *   - FR-013: Click a segment row to seek the YouTube player to that timestamp
 *   - CHK062: Edit-mode guard — seek is suppressed when the inline editor is open
 *   - FR-A01: Enter/Space on a focused segment row triggers seek
 * - Feature 048 (T014): Active segment highlighting synced to playback position
 *   - FR-014: Blue left-border + bg-blue-50 highlight on the active playback segment
 *   - FR-017: Highlight persists when paused (activeSegmentId holds the last value)
 *   - Edge Case 6: null activeSegmentId (gap between segments) — no row is highlighted
 *   - Correction precedence: amber highlight takes priority over blue when both apply
 *
 * @module components/transcript/TranscriptSegments
 */

import { useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState } from "react";
import type React from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { scrollWithin } from "../../utils/scrollWithin";

import { useTranscriptSegments } from "../../hooks/useTranscriptSegments";
import { useCorrectSegment } from "../../hooks/useCorrectSegment";
import { useRevertSegment } from "../../hooks/useRevertSegment";
import { useRevertPreview } from "../../hooks/useRevertPreview";
import { isApiError } from "../../api/config";
import { useSegmentCorrectionHistory } from "../../hooks/useSegmentCorrectionHistory";
import { usePrefersReducedMotion } from "../../hooks/usePrefersReducedMotion";
import { formatTimestamp } from "../../utils/formatTimestamp";
import {
  INFINITE_SCROLL_CONFIG,
  VIRTUALIZATION_CONFIG,
  RESPONSIVE_CONFIG,
  CONTRAST_SAFE_COLORS,
} from "../../styles/tokens";
import type { TranscriptSegment } from "../../types/transcript";
import type {
  SegmentEditState,
  CorrectionType,
  CorrectionAuditRecord,
} from "../../types/corrections";
import type { TranscriptSearchMatch } from "../../hooks/useTranscriptSearch";
import { TextHighlighter } from "./TextHighlighter";
import {
  CorrectionBadge,
  SegmentEditForm,
  RevertConfirmation,
  revertQuestion,
  type RevertConfirmationView,
  CorrectionHistoryPanel,
} from "./corrections";

/**
 * A segment to jump to on behalf of the segment-state control (Feature 126).
 *
 * Unlike the URL deep link, which is one-shot, a step target is re-armed by a
 * new `seq`. Its highlight persists until the target changes or is cleared.
 */
export interface StepTarget {
  segmentId: number;
  /** Start time in seconds; the targeted seek's destination when not loaded. */
  startTime: number;
  /** Monotonic; a new value re-arms the jump even for the same segment. */
  seq: number;
  /**
   * False for a reposition after an edit: the current segment is highlighted
   * only if it is already loaded, and nothing scrolls, seeks a page or reports
   * a miss. Defaults to true (a step).
   */
  reveal?: boolean;
}

/**
 * Props for the TranscriptSegments component.
 */
export interface TranscriptSegmentsProps {
  /** The YouTube video ID */
  videoId: string;
  /** BCP-47 language code for the transcript */
  languageCode: string;
  /** Callback when scroll position resets (e.g., on view mode change) */
  onScrollPositionReset?: () => void;
  /** Segment ID to scroll to and highlight (FR-005) */
  targetSegmentId?: number | undefined;
  /** Timestamp fallback for scroll in seconds (FR-006) */
  targetTimestamp?: number | undefined;
  /** Callback when deep link navigation completes (FR-011) */
  onDeepLinkComplete?: (() => void) | undefined;
  /** Whether the parent panel is expanded (for deep link abort on collapse) */
  isExpanded?: boolean | undefined;
  /**
   * Seeks the YouTube player to the given time in seconds and starts playback.
   * Passed down from the player hook via VideoDetailPage or TranscriptPanel.
   * When undefined (no player available), click-to-seek is a no-op (FR-013).
   */
  seekTo?: ((seconds: number) => void) | undefined;
  /**
   * ID of the transcript segment currently active under the playback cursor.
   * Comes directly from useYouTubePlayer.activeSegmentId (derived via binary
   * search on start_time inside the hook). Null when the playhead is in a gap
   * between segments or before the first segment (Edge Case 6 / FR-017).
   * When undefined (no player mounted), no active highlight is rendered.
   */
  activeSegmentId?: number | null | undefined;
  /** Segment-state step target (Feature 126). Null clears the step highlight. */
  stepTarget?: StepTarget | null | undefined;
  /**
   * Called when a step target's segment is still absent after the targeted
   * seek (deleted or re-timed since the edited list was read). The step is
   * never redirected to a nearby segment (Feature 126, R5).
   */
  onStepMiss?: ((segmentId: number) => void) | undefined;
  /** Called when the targeted seek itself failed; the step highlight is cleared (Feature 126). */
  onStepSeekFailed?: ((segmentId: number) => void) | undefined;
  /**
   * Reports whether a segment is open for inline editing or a revert
   * confirmation is showing, so stepping can be disabled meanwhile (Feature 126).
   */
  onEditBusyChange?: ((busy: boolean) => void) | undefined;
  /**
   * Search props for client-side transcript search (Feature 042 US4).
   * When provided, segment text is rendered through TextHighlighter.
   */
  searchProps?: {
    /** All search matches across all segments */
    matches: TranscriptSearchMatch[];
    /** Index of the currently active match (global, across all segments) */
    activeMatchIndex: number;
    /** Callback to expose loaded segments to the parent for search indexing */
    onSegmentsChange: (segments: TranscriptSegment[]) => void;
    /** Ref for the active match DOM element, used by parent for scrollIntoView */
    activeMatchContainerRef: React.RefObject<HTMLDivElement | null>;
    /** Current debounced search query — triggers eager page fetching when non-empty */
    searchQuery: string;
    /**
     * Segment index (into the loaded segments array) of the active match.
     * Used by TranscriptSegments to imperatively scroll the container to the
     * match using scrollTop — avoids DOM-ref failures for off-screen virtual segments.
     * undefined when there is no active match.
     */
    activeSegmentIndex: number | undefined;
  } | undefined;
}

/**
 * Search rendering props for a single segment, derived from parent searchProps.
 */
interface SegmentSearchProps {
  /** All matches across all segments */
  allMatches: TranscriptSearchMatch[];
  /** Index of the globally active match */
  activeMatchIndex: number;
  /** Index of this segment in the segments array */
  segmentIndex: number;
  /** Ref to attach to the segment row when it contains the active match */
  activeMatchContainerRef: React.RefObject<HTMLDivElement | null>;
}

/**
 * Shared edit mode props threaded through SegmentItem, StandardSegmentList, and VirtualizedSegmentList.
 */
interface EditModeProps {
  editState: SegmentEditState;
  isPending: boolean;
  correctionError: string | null;
  onEdit: (segmentId: number) => void;
  /**
   * Seeks the player to a timestamp in seconds and starts playback (FR-013).
   * Undefined when no player is mounted; click-to-seek is a no-op in that case.
   */
  seekTo?: ((seconds: number) => void) | undefined;
  onSave: (data: {
    corrected_text: string;
    correction_type: CorrectionType;
    correction_note: string | null;
  }) => void;
  onCancel: () => void;
  editButtonRef: React.RefObject<HTMLButtonElement | null>;
  // Revert workflow props (T026)
  revertIsPending: boolean;
  /** Where the revert lands, for the open confirmation (Feature 125) */
  revertView: RevertConfirmationView;
  onRevert: (segmentId: number) => void;
  onRevertConfirm: () => void;
  onRevertCancel: () => void;
  revertButtonRef: React.RefObject<HTMLButtonElement | null>;
  // History panel props (T027-T029)
  onHistory: (segmentId: number) => void;
  onHistoryClose: () => void;
  onHistoryLoadMore: () => void;
  historyRecords: CorrectionAuditRecord[];
  historyIsLoading: boolean;
  historyHasMore: boolean;
  historyButtonRef: React.RefObject<HTMLButtonElement | null>;
}

/**
 * SegmentItem component renders a single transcript segment.
 *
 * Supports optional highlight state for deep link navigation (FR-008, FR-009, FR-015).
 * Supports inline edit mode (Feature 035): shows SegmentEditForm when this segment is active.
 * Supports search highlighting (Feature 042 US4): renders text through TextHighlighter.
 */
function SegmentItem({
  segment,
  isVirtualized,
  isHighlighted,
  highlightTransitionClass,
  isActive,
  segmentSearchProps,
  editState,
  isPending,
  correctionError,
  onEdit,
  onSave,
  onCancel,
  editButtonRef,
  revertIsPending,
  revertView,
  onRevert,
  onRevertConfirm,
  onRevertCancel,
  revertButtonRef,
  onHistory,
  onHistoryClose,
  onHistoryLoadMore,
  historyRecords,
  historyIsLoading,
  historyHasMore,
  historyButtonRef,
  seekTo,
}: {
  segment: TranscriptSegment;
  isVirtualized: boolean;
  isHighlighted?: boolean;
  highlightTransitionClass?: string;
  /**
   * True when this segment is currently under the playback cursor (FR-014).
   * Drives the blue left-border + bg-blue-50 active highlight. Amber correction
   * highlight takes precedence when both isActive and has_correction are true.
   */
  isActive?: boolean;
  segmentSearchProps?: SegmentSearchProps | undefined;
} & EditModeProps) {
  const isEditing =
    editState.mode === "editing" && editState.segmentId === segment.id;
  const isConfirmingRevert =
    editState.mode === "confirming-revert" && editState.segmentId === segment.id;
  const isHistory =
    editState.mode === "history" && editState.segmentId === segment.id;

  /** True when any active edit-mode action is open for this specific segment (CHK062). */
  const isThisSegmentActive = isEditing || isConfirmingRevert || isHistory;

  /**
   * Click-to-seek handler (FR-013, CHK062).
   * Guard: if this segment currently has an active edit/revert/history panel open,
   * clicking the row should NOT seek — the user's intent is to interact with the edit UI.
   * When seekTo is undefined (no player mounted), this is a no-op.
   */
  const handleSegmentClick = useCallback(() => {
    if (isThisSegmentActive) return;
    seekTo?.(segment.start_time);
  }, [isThisSegmentActive, seekTo, segment.start_time]);

  /**
   * Keyboard seek handler (FR-A01).
   * Enter and Space trigger seek when the row itself is focused (not a child button).
   * Guard: same edit-mode guard as click handler.
   */
  const handleSegmentKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      // Only fire when the row itself is the focus target, not a child button/input.
      if (e.target !== e.currentTarget) return;
      e.preventDefault();
      if (isThisSegmentActive) return;
      seekTo?.(segment.start_time);
    },
    [isThisSegmentActive, seekTo, segment.start_time]
  );

  // Highlight styles with three-tier precedence (FR-008, FR-014):
  //   1. Deep-link / search highlight (yellow) — highest visual priority
  //   2. Correction highlight (amber) — takes precedence over active-playback blue
  //   3. Active playback segment (blue) — lowest priority
  //   4. Default: transparent left border (placeholder for layout stability)
  const highlightClasses = isHighlighted
    ? "bg-yellow-100 border-l-4 border-yellow-400"
    : segment.has_correction
      ? "border-l-4 border-amber-400 bg-amber-50"
      : isActive
        ? "border-l-4 border-blue-500 bg-blue-50 transition-all duration-150"
        : "border-l-4 border-transparent";

  // Determine if this segment contains the active search match (Feature 042 US4)
  const activeMatch = segmentSearchProps?.allMatches[segmentSearchProps.activeMatchIndex];
  const isActiveMatchSegment =
    segmentSearchProps !== undefined &&
    activeMatch !== undefined &&
    activeMatch.segmentIndex === segmentSearchProps.segmentIndex;

  return (
    <div>
      {/* Segment row */}
      <div
        // Attach ref when this segment row contains the active search match (T025)
        ref={isActiveMatchSegment ? segmentSearchProps.activeMatchContainerRef : undefined}
        className={`group flex gap-4 py-2 hover:bg-slate-50 ${seekTo && !isThisSegmentActive ? "cursor-pointer" : ""} ${isVirtualized ? "px-2" : ""} ${highlightClasses} ${highlightTransitionClass ?? ""}`}
        data-segment-id={segment.id}
        // FR-015: Make highlighted segment focusable for programmatic focus.
        // FR-A01 / FR-013: tabIndex={0} makes every segment keyboard-focusable for click-to-seek.
        // When highlighted, -1 keeps it reachable via programmatic focus but out of tab order;
        // otherwise 0 puts it in the natural tab sequence for seek accessibility.
        tabIndex={isHighlighted ? -1 : 0}
        // FR-A01: Declare interactive role so assistive technologies announce the segment
        // as activatable. Only applied when a player is available and the row is not in edit mode.
        role={seekTo && !isThisSegmentActive ? "button" : undefined}
        aria-label={
          seekTo && !isThisSegmentActive
            ? `Seek to ${formatTimestamp(segment.start_time)}`
            : undefined
        }
        // US-10: Indicate when a mutation is in-flight on this segment
        aria-busy={
          (isEditing && isPending) || (isConfirmingRevert && revertIsPending)
            ? "true"
            : undefined
        }
        onClick={handleSegmentClick}
        onKeyDown={handleSegmentKeyDown}
      >
        {/* Timestamp - left side (NFR-A17, NFR-A18: text-gray-600 for 7.0:1 contrast) */}
        <span
          className={`flex-shrink-0 w-16 ${CONTRAST_SAFE_COLORS.timestamp} font-mono ${RESPONSIVE_CONFIG.segmentTextSize.mobile} lg:${RESPONSIVE_CONFIG.segmentTextSize.desktop}`}
        >
          {formatTimestamp(segment.start_time)}
        </span>

        {/* Content area: edit form, revert confirmation, or normal read view */}
        <div className="flex-1 min-w-0">
          {isEditing ? (
            /* Inline edit form when this segment is in edit mode */
            <SegmentEditForm
              initialText={segment.text}
              segmentId={segment.id}
              isPending={isPending}
              onSave={onSave}
              onCancel={onCancel}
              serverError={correctionError}
            />
          ) : isConfirmingRevert ? (
            /* Inline revert confirmation row — shown instead of text when confirming revert */
            <RevertConfirmation
              view={revertView}
              isPending={revertIsPending}
              onConfirm={onRevertConfirm}
              onCancel={onRevertCancel}
            />
          ) : (
            /* Normal read view */
            <div className="flex items-start gap-2">
              <p
                className={`flex-1 ${CONTRAST_SAFE_COLORS.bodyText} ${RESPONSIVE_CONFIG.segmentTextSize.mobile} lg:${RESPONSIVE_CONFIG.segmentTextSize.desktop}`}
              >
                {segmentSearchProps && segmentSearchProps.allMatches.length > 0 ? (
                  <TextHighlighter
                    text={segment.text}
                    matches={segmentSearchProps.allMatches}
                    segmentIndex={segmentSearchProps.segmentIndex}
                    activeMatchIndex={segmentSearchProps.activeMatchIndex}
                    allMatches={segmentSearchProps.allMatches}
                  />
                ) : (
                  segment.text
                )}
              </p>

              {/* Correction badge — Corrected when a correction is in effect, Reverted when all were undone (Features 035, 125) */}
              <CorrectionBadge
                hasCorrection={segment.has_correction}
                correctionCount={segment.correction_count}
                correctedAt={segment.corrected_at}
                onViewHistory={() => onHistory(segment.id)}
              />
            </div>
          )}
        </div>

        {/* Action buttons — visible on hover/focus-within, hidden during edit or confirming-revert mode */}
        {!isEditing && !isConfirmingRevert && (
          <>
            {/* Edit button */}
            <button
              ref={editState.mode === "read" ? editButtonRef : undefined}
              type="button"
              onClick={(e) => { e.stopPropagation(); onEdit(segment.id); }}
              title="Edit segment"
              aria-label={`Edit segment ${segment.id}`}
              className="
                opacity-0 group-hover:opacity-100 group-focus-within:opacity-100
                flex-shrink-0 p-1 text-slate-500 hover:text-slate-700 hover:bg-slate-100
                rounded focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:opacity-100
                transition-opacity
              "
            >
              {/* Pencil icon */}
              <svg
                className="w-4 h-4"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M15.232 5.232l3.536 3.536m-2.036-5.036a2.5 2.5 0 113.536 3.536L6.5 21.036H3v-3.572L16.732 3.732z"
                />
              </svg>
            </button>

            {/* Revert button — only visible when the segment has an active correction */}
            {segment.has_correction && (
              <button
                ref={editState.mode === "read" ? revertButtonRef : undefined}
                type="button"
                onClick={(e) => { e.stopPropagation(); onRevert(segment.id); }}
                title="Revert to previous version"
                aria-label={`Revert correction for segment ${segment.id}`}
                className="
                  opacity-0 group-hover:opacity-100 group-focus-within:opacity-100
                  flex-shrink-0 p-1 text-slate-500 hover:text-slate-700 hover:bg-slate-100
                  rounded focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:opacity-100
                  transition-opacity
                "
              >
                {/* Undo/revert arrow icon */}
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M3 10h10a5 5 0 0 1 0 10H9M3 10l4-4M3 10l4 4"
                  />
                </svg>
              </button>
            )}

            {/* History button — only visible when segment has recorded corrections */}
            {segment.correction_count > 0 && (
              <button
                ref={editState.mode === "read" ? historyButtonRef : undefined}
                type="button"
                onClick={(e) => { e.stopPropagation(); onHistory(segment.id); }}
                title="View correction history"
                aria-label={`View correction history for segment ${segment.id}`}
                className="
                  opacity-0 group-hover:opacity-100 group-focus-within:opacity-100
                  flex-shrink-0 p-1 text-slate-500 hover:text-slate-700 hover:bg-slate-100
                  rounded focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:opacity-100
                  transition-opacity
                "
              >
                {/* Clock/history icon */}
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"
                  />
                </svg>
              </button>
            )}
          </>
        )}
      </div>

      {/* History panel — renders below the segment row, segment text stays visible */}
      {isHistory && (
        <CorrectionHistoryPanel
          records={historyRecords}
          isLoading={historyIsLoading}
          hasMore={historyHasMore}
          onLoadMore={onHistoryLoadMore}
          onClose={onHistoryClose}
        />
      )}
    </div>
  );
}

/**
 * SkeletonSegment component renders a loading placeholder segment.
 */
function SkeletonSegment() {
  return (
    <div className="flex gap-4 py-2 animate-pulse" aria-hidden="true">
      {/* Skeleton timestamp */}
      <div className="flex-shrink-0 w-16 h-5 bg-gray-200 rounded" />
      {/* Skeleton text (random width for visual variety) */}
      <div className="flex-1 h-5 bg-gray-200 rounded" style={{ width: "85%" }} />
    </div>
  );
}

/**
 * EndOfTranscript indicator shown when all segments are loaded.
 */
function EndOfTranscript() {
  return (
    <div
      className="flex justify-center py-4 text-sm text-gray-500"
      role="status"
      aria-live="polite"
    >
      <span className="flex items-center gap-2">
        <svg
          className="w-4 h-4"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M5 13l4 4L19 7"
          />
        </svg>
        End of transcript
      </span>
    </div>
  );
}

/**
 * ErrorRetry component for displaying inline retry option on partial failure.
 */
function ErrorRetry({
  onRetry,
  hasLoadedSegments,
}: {
  onRetry: () => void;
  hasLoadedSegments: boolean;
}) {
  return (
    <div
      className="flex flex-col items-center gap-3 py-4 px-4 bg-red-50 border border-red-200 rounded-lg mx-2"
      role="alert"
      aria-live="polite"
    >
      <p className="text-sm text-red-800">
        {hasLoadedSegments
          ? "Could not load more segments."
          : "Could not load transcript segments."}
      </p>
      <button
        type="button"
        onClick={onRetry}
        className="px-4 py-2 text-sm font-medium text-red-800 bg-white border border-red-300 rounded-md hover:bg-red-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-red-500 focus-visible:ring-offset-2"
      >
        Retry
      </button>
    </div>
  );
}

/** A queued reveal of one segment in the virtualized list. */
interface PendingReveal {
  segmentId: number;
  attempts: number;
}

/** Re-applications of a reveal before giving up (each is one scrollToIndex). */
const REVEAL_MAX_ATTEMPTS = 6;

/** Whether the row's centre is within a row's height of the container's centre. */
function isRowCentred(container: HTMLElement, row: Element): boolean {
  const box = container.getBoundingClientRect();
  const rect = row.getBoundingClientRect();
  return Math.abs(rect.top + rect.height / 2 - (box.top + box.height / 2)) <= 24;
}

/**
 * VirtualizedSegmentList component for rendering 500+ segments efficiently.
 *
 * Uses @tanstack/react-virtual for windowed rendering (NFR-P12-P16).
 * When a segment enters/exits edit mode, the virtual item wrapper uses a ref callback
 * so the virtualizer can re-measure the item's height (NFR-003).
 */
function VirtualizedSegmentList({
  segments,
  containerRef,
  pendingRevealRef,
  revealHandleRef,
  onScroll,
  highlightedSegmentId,
  highlightTransitionClass,
  activeSegmentId,
  editModeProps,
  searchProps,
}: {
  segments: TranscriptSegment[];
  containerRef: React.RefObject<HTMLDivElement | null>;
  /** A reveal the parent has asked for and this list has not finished yet. */
  pendingRevealRef: React.MutableRefObject<PendingReveal | null>;
  /** Filled with this list's "apply the pending reveal" function. */
  revealHandleRef: React.MutableRefObject<(() => void) | null>;
  onScroll: () => void;
  highlightedSegmentId: number | null;
  highlightTransitionClass: string;
  /** ID of the segment currently active under the playback cursor (FR-014). */
  activeSegmentId?: number | null | undefined;
  editModeProps: EditModeProps;
  searchProps?: TranscriptSegmentsProps["searchProps"];
}) {
  const virtualizer = useVirtualizer({
    count: segments.length,
    getScrollElement: () => containerRef.current,
    estimateSize: () => VIRTUALIZATION_CONFIG.estimatedHeight, // NFR-P15: 48px
    overscan: VIRTUALIZATION_CONFIG.overscan, // NFR-P14: 5 segments
    // Key measurements by segment id, not positional index. When
    // fetchPreviousPage prepends earlier segments, every existing segment's
    // index shifts — without a stable key the virtualizer would reattach
    // index-keyed measured heights to the wrong (new) segments at those
    // indices, corrupting the scroll-anchor math on prepend.
    getItemKey: (index) => segments[index]?.id ?? index,
  });

  const virtualItems = virtualizer.getVirtualItems();

  // Apply the parent's pending reveal through the virtualizer. It is queued,
  // never dropped: on the commit that mounts this list the virtualizer has no
  // scroll element yet (its layout effect runs before the parent's div ref is
  // attached), and virtual-core's scrollToIndex silently returns without one.
  // So this waits for a laid-out list and an attached virtualizer, and keeps
  // re-applying on later renders (size changes, scroll events) until the row
  // sits at the centre, because a re-attach scrolls to its stale offset and a
  // panel still expanding gives scrollToIndex too little room.
  // "smooth" is not supported with dynamic sizes, so the jump is instant.
  const [, forceRender] = useReducer((n: number) => n + 1, 0);
  const forcedAttachRef = useRef(false);
  const applyPendingReveal = () => {
    const pending = pendingRevealRef.current;
    if (!pending) return;
    const index = segments.findIndex((s) => s.id === pending.segmentId);
    if (index < 0) {
      pendingRevealRef.current = null;
      return;
    }
    const container = containerRef.current;
    // A collapsed or still-collapsing panel: the resize re-renders this list
    if (!container || container.clientHeight <= 0) return;
    if (!virtualizer.scrollElement) {
      // Attach on the next render, once the container's ref exists
      if (!forcedAttachRef.current) {
        forcedAttachRef.current = true;
        forceRender();
      }
      return;
    }
    forcedAttachRef.current = false;
    if (pending.attempts > 0) {
      const row = container.querySelector(`[data-segment-id="${pending.segmentId}"]`);
      if (row && isRowCentred(container, row)) {
        pendingRevealRef.current = null;
        return;
      }
    }
    if (pending.attempts >= REVEAL_MAX_ATTEMPTS) {
      pendingRevealRef.current = null;
      return;
    }
    pending.attempts += 1;
    virtualizer.scrollToIndex(index, { align: "center" });
  };

  useLayoutEffect(() => {
    revealHandleRef.current = applyPendingReveal;
    return () => {
      revealHandleRef.current = null;
    };
  });
  useEffect(() => {
    applyPendingReveal();
  });

  // Track the previously-scrolled activeSegmentIndex so we only scroll when
  // the user navigates to a *different* match (not when new pages load and
  // searchMatches changes while currentIndex stays the same). Local to this
  // component — VirtualizedSegmentList and StandardSegmentList are mutually
  // exclusive mounts (the outer component renders one or the other), so a
  // shared ref isn't needed.
  const prevActiveSegmentIndexRef = useRef<number | undefined>(undefined);

  // Scroll to the active search match via the virtualizer's own
  // scrollToIndex, which uses measured item offsets and re-corrects once the
  // target renders — unlike a fixed index * estimatedHeight calculation,
  // this stays accurate no matter how much variable-height rows have thrown
  // off the naive estimate by this point in the list (the bug: later matches
  // were never rendered because the old math scrolled past/short of them).
  // align: "center" also no-ops/adjusts gracefully for already-visible
  // targets, so nearby matches don't jump.
  const activeSegmentIndex = searchProps?.activeSegmentIndex;
  useEffect(() => {
    if (activeSegmentIndex === undefined) {
      prevActiveSegmentIndexRef.current = undefined;
      return;
    }

    // Skip — same segment as last time (e.g. new pages loaded but user didn't
    // press next/prev, so the active match index is unchanged).
    if (activeSegmentIndex === prevActiveSegmentIndexRef.current) return;
    prevActiveSegmentIndexRef.current = activeSegmentIndex;

    virtualizer.scrollToIndex(activeSegmentIndex, { align: "center" });
    // virtualizer is intentionally omitted: the instance is stable, and this
    // must refire only when the active match changes, not on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSegmentIndex]);

  return (
    <div
      style={{
        height: `${virtualizer.getTotalSize()}px`,
        width: "100%",
        position: "relative",
      }}
      onScroll={onScroll}
    >
      {virtualItems.map((virtualItem) => {
        const segment = segments[virtualItem.index];
        if (!segment) return null;

        const isHighlighted = segment.id === highlightedSegmentId;
        const isActive = activeSegmentId != null && segment.id === activeSegmentId;
        const segmentSearchProps: SegmentSearchProps | undefined = searchProps
          ? {
              allMatches: searchProps.matches,
              activeMatchIndex: searchProps.activeMatchIndex,
              segmentIndex: virtualItem.index,
              activeMatchContainerRef: searchProps.activeMatchContainerRef,
            }
          : undefined;

        const isActiveSegment =
          editModeProps.editState.mode !== "read" &&
          editModeProps.editState.segmentId === segment.id;

        return (
          <div
            key={virtualItem.key}
            data-index={virtualItem.index}
            // NFR-003: ref callback so the virtualizer re-measures on edit mode toggle
            ref={(el) => {
              if (el) virtualizer.measureElement(el);
            }}
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              width: "100%",
              transform: `translateY(${virtualItem.start}px)`,
              // Raise editing/confirming/history rows above neighboring virtual rows
              zIndex: isActiveSegment ? 10 : undefined,
            }}
          >
            <SegmentItem
              segment={segment}
              isVirtualized={true}
              isHighlighted={isHighlighted}
              highlightTransitionClass={isHighlighted ? highlightTransitionClass : ""}
              isActive={isActive}
              segmentSearchProps={segmentSearchProps}
              {...editModeProps}
            />
          </div>
        );
      })}
    </div>
  );
}

/**
 * StandardSegmentList component for rendering segments without virtualization.
 */
function StandardSegmentList({
  segments,
  containerRef,
  highlightedSegmentId,
  highlightTransitionClass,
  activeSegmentId,
  editModeProps,
  searchProps,
}: {
  segments: TranscriptSegment[];
  /** Scoped querySelector target for the search-nav scroll effect below. */
  containerRef: React.RefObject<HTMLDivElement | null>;
  highlightedSegmentId: number | null;
  highlightTransitionClass: string;
  /** ID of the segment currently active under the playback cursor (FR-014). */
  activeSegmentId?: number | null | undefined;
  editModeProps: EditModeProps;
  searchProps?: TranscriptSegmentsProps["searchProps"];
}) {
  // Track the previously-scrolled activeSegmentIndex so we only scroll when
  // the user navigates to a *different* match (not when new pages load and
  // searchMatches changes while currentIndex stays the same). Local to this
  // component — VirtualizedSegmentList and StandardSegmentList are mutually
  // exclusive mounts (the outer component renders one or the other), so a
  // shared ref isn't needed.
  const prevActiveSegmentIndexRef = useRef<number | undefined>(undefined);

  // Scroll to the active search match. Every row is already in the DOM here
  // (no virtualization), so a direct querySelector + scroll within the list is all
  // that's needed — no pre-scroll-then-refine step like the deep link
  // handler uses for the virtualized case.
  const activeSegmentIndex = searchProps?.activeSegmentIndex;
  useEffect(() => {
    if (activeSegmentIndex === undefined) {
      prevActiveSegmentIndexRef.current = undefined;
      return;
    }

    // Skip — same segment as last time (e.g. new pages loaded but user didn't
    // press next/prev, so the active match index is unchanged).
    if (activeSegmentIndex === prevActiveSegmentIndexRef.current) return;
    prevActiveSegmentIndexRef.current = activeSegmentIndex;

    const segmentId = segments[activeSegmentIndex]?.id;
    if (segmentId === undefined) return;

    const container = containerRef.current;
    const el = container?.querySelector(`[data-segment-id="${segmentId}"]`);
    if (container && el) scrollWithin(container, el, "center", "auto");
  }, [activeSegmentIndex, segments, containerRef]);

  return (
    <>
      {segments.map((segment, segmentIndex) => {
        const isHighlighted = segment.id === highlightedSegmentId;
        const isActive = activeSegmentId != null && segment.id === activeSegmentId;
        const segmentSearchProps: SegmentSearchProps | undefined = searchProps
          ? {
              allMatches: searchProps.matches,
              activeMatchIndex: searchProps.activeMatchIndex,
              segmentIndex,
              activeMatchContainerRef: searchProps.activeMatchContainerRef,
            }
          : undefined;
        return (
          <SegmentItem
            key={segment.id}
            segment={segment}
            isVirtualized={false}
            isHighlighted={isHighlighted}
            highlightTransitionClass={isHighlighted ? highlightTransitionClass : ""}
            isActive={isActive}
            segmentSearchProps={segmentSearchProps}
            {...editModeProps}
          />
        );
      })}
    </>
  );
}

/**
 * Finds the index of the segment nearest to the target timestamp.
 * Returns the index of the segment with the smallest absolute start_time difference.
 *
 * @param segments - Array of transcript segments
 * @param targetTimestamp - Target timestamp in seconds
 * @returns Index of nearest segment, or null if no segments available
 */
function findNearestSegmentByTimestamp(
  segments: TranscriptSegment[],
  targetTimestamp: number
): number | null {
  if (segments.length === 0) return null;

  let nearestIndex = 0;
  const firstSegment = segments[0];
  if (!firstSegment) return null;

  let smallestDiff = Math.abs(firstSegment.start_time - targetTimestamp);

  for (let i = 1; i < segments.length; i++) {
    const segment = segments[i];
    if (!segment) continue;

    const diff = Math.abs(segment.start_time - targetTimestamp);
    if (diff < smallestDiff) {
      smallestDiff = diff;
      nearestIndex = i;
    }
  }

  return nearestIndex;
}

/**
 * TranscriptSegments displays transcript segments with infinite scroll and virtualization.
 *
 * Features:
 * - Timestamped display with timestamp on left, text on right (FR-018)
 * - Infinite scroll triggered 200px from bottom (FR-020c)
 * - 3 skeleton segments during loading (FR-020d)
 * - "End of transcript" indicator when all loaded (FR-020e)
 * - User can scroll during loading (FR-020f)
 * - Virtualization for 500+ segments using @tanstack/react-virtual (NFR-P12-P16)
 * - Keyboard scrolling: Arrow Up/Down, Page Up/Down, Home/End (NFR-A11-A14)
 * - Accessible container with tabindex, role, aria-label (NFR-A15)
 * - Responsive text sizing: text-sm mobile, text-base desktop (NFR-R06)
 * - Error handling with retry button and segment preservation (FR-025a-d)
 * - Inline correction editing with optimistic update (Feature 035)
 * - Click-to-seek: clicking a segment row seeks the YouTube player to that timestamp (FR-013)
 * - Edit-mode guard: seek is suppressed when the inline editor is open for that segment (CHK062)
 * - Keyboard seek: Enter/Space on a focused segment row triggers seek (FR-A01)
 *
 * @example
 * ```tsx
 * <TranscriptSegments
 *   videoId="dQw4w9WgXcQ"
 *   languageCode="en"
 *   seekTo={seekTo}
 *   onScrollPositionReset={() => console.log('Scroll reset')}
 * />
 * ```
 */
export function TranscriptSegments({
  videoId,
  languageCode,
  onScrollPositionReset,
  targetSegmentId,
  targetTimestamp,
  onDeepLinkComplete,
  isExpanded = true,
  searchProps,
  seekTo,
  activeSegmentId,
  stepTarget,
  onStepMiss,
  onStepSeekFailed,
  onEditBusyChange,
}: TranscriptSegmentsProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const pendingRevealRef = useRef<PendingReveal | null>(null);
  const revealHandleRef = useRef<(() => void) | null>(null);
  const standardScrollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const focusTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (standardScrollTimerRef.current !== null) clearTimeout(standardScrollTimerRef.current);
      if (focusTimerRef.current !== null) clearTimeout(focusTimerRef.current);
    },
    []
  );
  const loadMoreRef = useRef<HTMLDivElement>(null);
  const loadPreviousRef = useRef<HTMLDivElement>(null);
  const previousLanguageRef = useRef<string>(languageCode);

  // Scroll anchor captured just before fetchPreviousPage prepends earlier
  // segments, so the viewport can be restored after the prepend renders
  // (see the useLayoutEffect below).
  const scrollAnchorRef = useRef<{ scrollTop: number; scrollHeight: number } | null>(null);

  // Deep link highlight state (FR-008)
  const [highlightedSegmentId, setHighlightedSegmentId] = useState<number | null>(null);

  // Screen reader announcement for deep link navigation (FR-010)
  const [deepLinkAnnouncement, setDeepLinkAnnouncement] = useState("");

  // Track whether deep link scroll has been completed to prevent re-triggering
  const deepLinkCompletedRef = useRef(false);

  // Track fetch-until-found iteration count for deep link navigation (FR-006)
  const fetchIterationRef = useRef(0);

  // Track whether a targeted deep link seek has been attempted
  const deepLinkSeekAttemptedRef = useRef(false);

  // Track whether a targeted seek is currently in-flight
  const [deepLinkSeeking, setDeepLinkSeeking] = useState(false);

  // Step-target highlight (Feature 126): persists until the target changes or clears
  const [stepHighlightedId, setStepHighlightedId] = useState<number | null>(null);
  const handledStepSeqRef = useRef<number | null>(null);
  const stepSeekSeqRef = useRef<number | null>(null);
  const [stepSeeking, setStepSeeking] = useState(false);
  // A step waits for a pending URL deep link to complete or abort, so the two
  // never race on the segment cache or on focus (Feature 126).
  const [deepLinkSettled, setDeepLinkSettled] = useState(false);
  const hasDeepLink = !!targetSegmentId || targetTimestamp != null;
  const deepLinkHolds = hasDeepLink && !deepLinkSettled;

  // Reduced motion preference for highlight animation (FR-009) and segment transitions (NFR-004)
  const prefersReducedMotion = usePrefersReducedMotion();

  // --- Feature 035: Edit mode state ---

  /** Current edit state — controls which segment (if any) shows an inline form */
  const [editState, setEditState] = useState<SegmentEditState>({ mode: "read" });

  // Stepping is disabled while an inline edit or revert confirmation is open (Feature 126)
  const editBusy = editState.mode === "editing" || editState.mode === "confirming-revert";
  useEffect(() => {
    onEditBusyChange?.(editBusy);
    return () => onEditBusyChange?.(false);
  }, [editBusy, onEditBusyChange]);

  /** Screen reader announcement for correction submission (US-8) */
  const [correctionAnnouncement, setCorrectionAnnouncement] = useState("");

  /** Server-side error message to surface inside SegmentEditForm (US-4) */
  const [correctionError, setCorrectionError] = useState<string | null>(null);

  /** Ref to the edit button of the segment that most recently exited edit mode */
  const editButtonRef = useRef<HTMLButtonElement>(null);

  /** Ref to the revert button for focus restoration after revert cancel (T026) */
  const revertButtonRef = useRef<HTMLButtonElement>(null);

  /** Ref to the history button for focus restoration after history panel close (T029) */
  const historyButtonRef = useRef<HTMLButtonElement>(null);

  /** Pagination offset for the history panel (T029) */
  const [historyOffset, setHistoryOffset] = useState(0);

  /** Mutation hook for submitting corrections (Feature 035) */
  const correctSegment = useCorrectSegment(videoId, languageCode);

  /** Mutation hook for reverting corrections (T026) */
  const revertSegment = useRevertSegment(videoId, languageCode);

  /** True once the revert POST reported that the history must be repaired first (Feature 125) */
  const [revertRepairSegmentId, setRevertRepairSegmentId] = useState<number | null>(null);

  /** Where the revert lands — fetched only while the confirmation is open (Feature 125, FR-008) */
  const confirmingSegmentId =
    editState.mode === "confirming-revert" ? editState.segmentId : 0;
  const revertPreview = useRevertPreview(videoId, languageCode, confirmingSegmentId, {
    enabled: editState.mode === "confirming-revert",
  });

  const revertView: RevertConfirmationView = (() => {
    // The 409 applies only to the segment whose POST returned it
    if (revertRepairSegmentId !== null && revertRepairSegmentId === confirmingSegmentId) {
      return { kind: "needs-repair" };
    }
    // Error before data: TanStack v5 keeps stale data after a failed refetch,
    // which would otherwise hide a 409 behind the old destination.
    if (revertPreview.isError) {
      const err: unknown = revertPreview.error;
      if (isApiError(err) && err.code === "CORRECTION_HISTORY_NEEDS_REPAIR") {
        return { kind: "needs-repair" };
      }
      if (isApiError(err) && err.code === "NO_ACTIVE_CORRECTION") {
        return { kind: "nothing-to-revert" };
      }
      return { kind: "unknown" };
    }
    if (revertPreview.data) {
      return { kind: revertPreview.data.data.target, text: revertPreview.data.data.text };
    }
    return { kind: "loading" };
  })();

  // Announce where the revert lands through the existing live region (US-8)
  const revertAnnouncement =
    editState.mode === "confirming-revert" &&
    revertView.kind !== "loading" &&
    !revertSegment.isPending
      ? revertQuestion(revertView)
      : "";
  useEffect(() => {
    if (!revertAnnouncement) return;
    setCorrectionAnnouncement(`${revertAnnouncement} Press Escape to cancel.`);
    const timer = setTimeout(() => setCorrectionAnnouncement(""), 3000);
    return () => clearTimeout(timer);
  }, [revertAnnouncement]);

  /** Query hook for correction history panel (T029) */
  const historySegmentId =
    editState.mode === "history" ? editState.segmentId : 0;
  const historyQuery = useSegmentCorrectionHistory(
    videoId,
    languageCode,
    historySegmentId,
    {
      enabled: editState.mode === "history",
      offset: historyOffset,
    }
  );

  const {
    segments,
    isLoading,
    isFetchingNextPage,
    hasNextPage,
    isFetchingPreviousPage,
    hasPreviousPage,
    isError,
    // error is available but not displayed; we use isError for conditional rendering
    fetchNextPage,
    fetchPreviousPage,
    retry,
    seekToTimestamp,
  } = useTranscriptSegments(videoId, languageCode);

  // Determine if virtualization should be used (NFR-P12)
  const useVirtualization = segments.length >= INFINITE_SCROLL_CONFIG.initialBatchSize;

  // Notify parent of loaded segments so it can run client-side search (Feature 042 US4)
  const onSegmentsChange = searchProps?.onSegmentsChange;
  useEffect(() => {
    if (onSegmentsChange && segments.length > 0) {
      onSegmentsChange(segments);
    }
  }, [segments, onSegmentsChange]);

  // Eager-fetch all remaining pages when a search query is active so the full
  // transcript is available for client-side searching (Feature 042 — same pattern
  // as ChannelsPage eager-load). Without this, only the initially-loaded 50
  // segments are searched and later matches won't appear until the user scrolls.
  const searchQuery = searchProps?.searchQuery ?? "";
  useEffect(() => {
    if (searchQuery.trim() && hasNextPage && !isFetchingNextPage) {
      fetchNextPage();
    }
  }, [searchQuery, hasNextPage, isFetchingNextPage, fetchNextPage]);

  // Highlight transition: fade-out unless reduced motion (FR-009)
  const highlightTransitionClass = prefersReducedMotion
    ? ""
    : "transition-all duration-1000 ease-out";

  // Reset scroll position when language changes (FR-016a-c)
  useEffect(() => {
    if (previousLanguageRef.current !== languageCode) {
      if (containerRef.current) {
        containerRef.current.scrollTop = 0;
      }
      onScrollPositionReset?.();
      previousLanguageRef.current = languageCode;
    }
  }, [languageCode, onScrollPositionReset]);

  /**
   * Scrolls the segment at `targetIndex` to the centre and highlights it.
   * Shared by the URL deep link and the segment-state step (Feature 126).
   */
  const revealSegmentAt = useCallback(
    (targetIndex: number, behavior: ScrollBehavior) => {
      const targetSegment = segments[targetIndex];
      if (!targetSegment) return;
      const segmentId = targetSegment.id;

      // A virtualized list owns its scroll element and its own offset, so a
      // manual scrollTop is undone by its next size-change adjustment. Queue
      // the reveal; the list applies it through the virtualizer once it is
      // attached and laid out (see applyPendingReveal).
      if (useVirtualization) {
        pendingRevealRef.current = { segmentId, attempts: 0 };
        revealHandleRef.current?.();
        return;
      }

      // Standard list: every row is in the DOM (FR-005, FR-013). Scroll the
      // list only; scrollIntoView would also move the panel and the window.
      if (standardScrollTimerRef.current !== null) clearTimeout(standardScrollTimerRef.current);
      standardScrollTimerRef.current = setTimeout(() => {
        standardScrollTimerRef.current = null;
        const container = containerRef.current;
        const el = container?.querySelector(`[data-segment-id="${segmentId}"]`);
        if (container && el) scrollWithin(container, el, "center", behavior);
      }, 50);
    },
    [segments, useVirtualization]
  );

  /**
   * Handles the deep link scroll, highlight, focus, and cleanup sequence.
   *
   * Flow: scroll to element -> highlight -> announce -> focus -> clear after 3s
   * (FR-005, FR-008, FR-010, FR-011, FR-015)
   */
  const handleDeepLinkScroll = useCallback(
    (targetIndex: number | null) => {
      if (deepLinkCompletedRef.current) return;
      deepLinkCompletedRef.current = true;

      if (targetIndex === null || segments.length === 0) {
        // No valid target -- clean up immediately
        setDeepLinkSettled(true);
        onDeepLinkComplete?.();
        return;
      }

      const targetSegment = segments[targetIndex];
      if (!targetSegment) {
        setDeepLinkSettled(true);
        onDeepLinkComplete?.();
        return;
      }

      const segmentId = targetSegment.id;

      revealSegmentAt(targetIndex, "smooth");

      // Set highlight after scroll starts (FR-008)
      setHighlightedSegmentId(segmentId);

      // Screen reader announcement (FR-010)
      setDeepLinkAnnouncement(
        `Navigated to matched transcript segment at ${formatTimestamp(targetSegment.start_time)}`
      );

      // Focus management (FR-015) -- focus the highlighted element once the
      // row exists. A virtualized row renders only after the virtualizer has
      // scrolled to it, so retry briefly instead of trusting one fixed delay.
      const focusedBefore = document.activeElement;
      const focusTarget = (attemptsLeft: number) => {
        focusTimerRef.current = null;
        // The user moved focus meanwhile: do not pull it back
        if (document.activeElement !== focusedBefore) return;
        const el = containerRef.current?.querySelector(
          `[data-segment-id="${segmentId}"]`
        ) as HTMLElement | null;
        if (el) {
          // preventScroll: focusing must not scroll ancestors or fight the reveal
          el.focus({ preventScroll: true });
        } else if (attemptsLeft > 0) {
          focusTimerRef.current = setTimeout(() => focusTarget(attemptsLeft - 1), 50);
        }
      };
      if (focusTimerRef.current !== null) clearTimeout(focusTimerRef.current);
      focusTimerRef.current = setTimeout(() => focusTarget(20), 250);

      // Clear highlight after 3 seconds (FR-008, FR-009)
      setTimeout(() => {
        setHighlightedSegmentId(null);
        setDeepLinkAnnouncement("");
        setDeepLinkSettled(true);
        onDeepLinkComplete?.(); // FR-011: triggers URL cleanup
      }, 3000);
    },
    [segments, revealSegmentAt, onDeepLinkComplete]
  );

  // Deep link scroll-to-segment with targeted seek and timestamp fallback (FR-005, FR-006, FR-007, FR-013)
  useEffect(() => {
    // Skip if already completed or still loading initial batch
    if (deepLinkCompletedRef.current || isLoading) return;
    // Skip if no deep link target at all
    if (!targetSegmentId && targetTimestamp == null) return;
    // Skip if no segments loaded yet
    if (segments.length === 0) return;
    // Skip if currently fetching a page — wait for it to complete
    if (isFetchingNextPage) return;
    // Skip if a targeted seek is in-flight — wait for it to complete
    if (deepLinkSeeking) return;

    // Step 1: Try to find by segment ID (if provided)
    if (targetSegmentId) {
      const targetIndex = segments.findIndex((s) => s.id === targetSegmentId);

      if (targetIndex !== -1) {
        // Found the segment — scroll to it
        handleDeepLinkScroll(targetIndex);
        return;
      }

      // Segment not found — try a few sequential pages first (FR-006)
      if (hasNextPage && fetchIterationRef.current < 3) {
        fetchIterationRef.current += 1;
        fetchNextPage();
        return;
      }

      // After 3 sequential pages, jump directly to the estimated position.
      // This avoids fetching 20+ pages sequentially for segments deep in long transcripts.
      // Only attempt seek when there are more pages available on the backend.
      if (!deepLinkSeekAttemptedRef.current && targetTimestamp != null && hasNextPage) {
        deepLinkSeekAttemptedRef.current = true;
        setDeepLinkSeeking(true);

        seekToTimestamp(targetTimestamp).finally(() => {
          setDeepLinkSeeking(false);
        });
        return;
      }

      // Seek completed or skipped — fall through to timestamp fallback
    }

    // Step 2: Timestamp fallback (FR-007)
    // Reached when: segment ID not found after seek, or only timestamp provided
    if (targetTimestamp != null) {
      const nearestIndex = findNearestSegmentByTimestamp(segments, targetTimestamp);
      if (nearestIndex !== null) {
        handleDeepLinkScroll(nearestIndex);
        return;
      }
    }

    // Step 3: No valid target — clean up
    handleDeepLinkScroll(null);
  }, [segments, targetSegmentId, targetTimestamp, isLoading, isFetchingNextPage, hasNextPage, fetchNextPage, handleDeepLinkScroll, deepLinkSeeking, seekToTimestamp]);

  // Abort deep link on panel collapse (T017 — edge case from spec.md)
  useEffect(() => {
    if (!isExpanded && highlightedSegmentId !== null) {
      // Panel collapsed while highlight is active — abort immediately
      setHighlightedSegmentId(null);
      setDeepLinkAnnouncement("");
      deepLinkCompletedRef.current = true;
      setDeepLinkSettled(true);
      onDeepLinkComplete?.();
    }
  }, [isExpanded, highlightedSegmentId, onDeepLinkComplete]);

  // Segment-state step (Feature 126, research R5). Unlike the one-shot URL deep
  // link, each new `seq` re-arms the jump. A loaded segment is revealed at once;
  // otherwise it goes straight to the targeted seek (no sequential page probe,
  // because the start time is known). If the id is still absent after the seek,
  // the miss is reported and nothing nearby is highlighted instead.
  const stepSeq = stepTarget?.seq;
  const stepSegmentId = stepTarget?.segmentId;
  const stepStartTime = stepTarget?.startTime;
  const stepReveal = stepTarget?.reveal ?? true;
  useEffect(() => {
    if (stepSeq === undefined || stepSegmentId === undefined || stepStartTime === undefined) {
      setStepHighlightedId(null);
      return;
    }
    if (handledStepSeqRef.current === stepSeq) return;
    if (deepLinkHolds) return;
    if (!stepReveal) {
      // A reposition moves the highlight only: no scroll, no page seek, no miss
      handledStepSeqRef.current = stepSeq;
      setStepHighlightedId(
        segments.some((s) => s.id === stepSegmentId) ? stepSegmentId : null
      );
      return;
    }
    // An in-flight page fetch would rebuild the cache from the pages it held when it began
    if (isLoading || isFetchingNextPage || isFetchingPreviousPage || stepSeeking) return;
    if (segments.length === 0) return;

    const index = segments.findIndex((s) => s.id === stepSegmentId);
    if (index !== -1) {
      handledStepSeqRef.current = stepSeq;
      revealSegmentAt(index, prefersReducedMotion ? "auto" : "smooth");
      setStepHighlightedId(stepSegmentId);
      return;
    }

    if (stepSeekSeqRef.current !== stepSeq) {
      stepSeekSeqRef.current = stepSeq;
      setStepSeeking(true);
      seekToTimestamp(stepStartTime)
        .then((landed) => {
          // A failed fetch says nothing about the segment: do not report a miss.
          if (!landed) {
            handledStepSeqRef.current = stepSeq;
            setStepHighlightedId(null);
            onStepSeekFailed?.(stepSegmentId);
          }
        })
        .finally(() => setStepSeeking(false));
      return;
    }

    handledStepSeqRef.current = stepSeq;
    onStepMiss?.(stepSegmentId);
  }, [
    stepSeq,
    stepSegmentId,
    stepStartTime,
    stepReveal,
    segments,
    isLoading,
    isFetchingNextPage,
    isFetchingPreviousPage,
    stepSeeking,
    deepLinkHolds,
    seekToTimestamp,
    revealSegmentAt,
    prefersReducedMotion,
    onStepMiss,
    onStepSeekFailed,
  ]);

  // Intersection Observer for infinite scroll (FR-020c)
  useEffect(() => {
    const loadMoreElement = loadMoreRef.current;
    if (!loadMoreElement || !hasNextPage || isFetchingNextPage || stepSeeking) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry?.isIntersecting) {
          fetchNextPage();
        }
      },
      {
        root: containerRef.current,
        // FR-020c: Trigger 200px from bottom
        rootMargin: `0px 0px ${INFINITE_SCROLL_CONFIG.triggerDistance}px 0px`,
        threshold: 0,
      }
    );

    observer.observe(loadMoreElement);

    return () => {
      observer.disconnect();
    };
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, stepSeeking]);

  // Fetches earlier segments (bidirectional paging around a deep-link
  // window), capturing a scroll anchor first so the viewport can be restored
  // once the prepended segments render (see the useLayoutEffect below).
  const handleFetchPreviousPage = useCallback(() => {
    // Not during a step's targeted seek: that fetch would rebuild the window it replaces
    if (!hasPreviousPage || isFetchingPreviousPage || stepSeeking) return;
    const container = containerRef.current;
    if (container) {
      scrollAnchorRef.current = {
        scrollTop: container.scrollTop,
        scrollHeight: container.scrollHeight,
      };
    }
    fetchPreviousPage();
  }, [hasPreviousPage, isFetchingPreviousPage, fetchPreviousPage, stepSeeking]);

  // Restores scroll position after fetchPreviousPage prepends earlier
  // segments. Prepending grows the container's scrollHeight and shifts every
  // existing segment's index/offset, which would otherwise visually jump the
  // viewport. useLayoutEffect runs after the DOM commits the new segments
  // but before the browser paints, so the adjustment is invisible to the
  // user. Guarded by scrollAnchorRef — only does work right after a
  // handleFetchPreviousPage call, not on every segments change (e.g. a
  // normal fetchNextPage append needs no adjustment).
  useLayoutEffect(() => {
    const anchor = scrollAnchorRef.current;
    if (!anchor) return;
    scrollAnchorRef.current = null;

    const container = containerRef.current;
    if (!container) return;

    const heightDelta = container.scrollHeight - anchor.scrollHeight;
    if (heightDelta > 0) {
      container.scrollTop = anchor.scrollTop + heightDelta;
    }
  }, [segments]);

  // The anchor belongs to one fetch. If that fetch ends without new segments
  // (it failed), disarm it, or a later unrelated data change would be treated as
  // a prepend and jump the scroll. Declared after the effect above so, when the
  // fetch succeeds, that effect has already consumed it.
  useLayoutEffect(() => {
    if (!isFetchingPreviousPage) scrollAnchorRef.current = null;
  }, [isFetchingPreviousPage]);

  // Intersection Observer for bidirectional infinite scroll — earlier
  // segments load when the user scrolls near the top (mirrors the bottom
  // sentinel above).
  useEffect(() => {
    const loadPreviousElement = loadPreviousRef.current;
    if (!loadPreviousElement || !hasPreviousPage || isFetchingPreviousPage) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry?.isIntersecting) {
          handleFetchPreviousPage();
        }
      },
      {
        root: containerRef.current,
        // Trigger 200px from top (mirrors FR-020c's 200px-from-bottom trigger)
        rootMargin: `${INFINITE_SCROLL_CONFIG.triggerDistance}px 0px 0px 0px`,
        threshold: 0,
      }
    );

    observer.observe(loadPreviousElement);

    return () => {
      observer.disconnect();
    };
  }, [hasPreviousPage, isFetchingPreviousPage, handleFetchPreviousPage]);

  // Keyboard navigation handler (NFR-A11-A14)
  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      const container = containerRef.current;
      if (!container) return;

      const segmentHeight = VIRTUALIZATION_CONFIG.estimatedHeight; // ~48px
      const viewportHeight = container.clientHeight;

      switch (event.key) {
        case "ArrowUp":
          // NFR-A12: Scroll up by one segment
          event.preventDefault();
          container.scrollBy({ top: -segmentHeight, behavior: "smooth" });
          break;

        case "ArrowDown":
          // NFR-A12: Scroll down by one segment
          event.preventDefault();
          container.scrollBy({ top: segmentHeight, behavior: "smooth" });
          break;

        case "PageUp":
          // NFR-A13: Scroll up by viewport height
          event.preventDefault();
          container.scrollBy({ top: -viewportHeight, behavior: "smooth" });
          break;

        case "PageDown":
          // NFR-A13: Scroll down by viewport height
          event.preventDefault();
          container.scrollBy({ top: viewportHeight, behavior: "smooth" });
          break;

        case "Home":
          // NFR-A14: Scroll to beginning
          event.preventDefault();
          container.scrollTo({ top: 0, behavior: "smooth" });
          break;

        case "End":
          // NFR-A14: Scroll to end
          event.preventDefault();
          container.scrollTo({
            top: container.scrollHeight,
            behavior: "smooth",
          });
          break;
      }
    },
    []
  );

  // Handle scroll for manual infinite scroll trigger (fallback) — both
  // directions: 200px from bottom loads later segments (FR-020c), 200px
  // from top loads earlier segments (bidirectional paging fallback,
  // mirrors FR-020c for the IntersectionObserver-unavailable case).
  const handleScroll = useCallback(() => {
    const container = containerRef.current;
    if (!container) return;

    const { scrollTop, scrollHeight, clientHeight } = container;

    if (hasNextPage && !isFetchingNextPage && !stepSeeking) {
      const distanceFromBottom = scrollHeight - scrollTop - clientHeight;
      if (distanceFromBottom < INFINITE_SCROLL_CONFIG.triggerDistance) {
        fetchNextPage();
      }
    }

    if (scrollTop < INFINITE_SCROLL_CONFIG.triggerDistance) {
      handleFetchPreviousPage();
    }
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, handleFetchPreviousPage, stepSeeking]);

  // --- Feature 035: Edit mode handlers ---

  /**
   * Enters edit mode for a segment.
   * Single-edit constraint: setEditState replaces the entire state,
   * so entering edit on segment B automatically cancels segment A.
   */
  const handleEdit = useCallback((segmentId: number) => {
    setEditState({ mode: "editing", segmentId });
    setCorrectionError(null);
    // US-8: Announce edit mode entry to screen readers
    setCorrectionAnnouncement("Editing segment. Press Escape to cancel.");
    // Clear the announcement after 3s so the same message can be re-announced on next edit
    setTimeout(() => setCorrectionAnnouncement(""), 3000);
  }, []);

  /**
   * Submits a correction via the mutation hook.
   * On success: returns to read mode and focuses the edit button.
   * On error: surfaces the error message inside SegmentEditForm via correctionError state.
   */
  const handleSave = useCallback(
    (data: {
      corrected_text: string;
      correction_type: CorrectionType;
      correction_note: string | null;
    }) => {
      if (editState.mode !== "editing") return;

      correctSegment.mutate(
        { segmentId: editState.segmentId, ...data },
        {
          onSuccess: () => {
            setEditState({ mode: "read" });
            setCorrectionError(null);
            // US-8: Announce successful save
            setCorrectionAnnouncement("Correction saved.");
            setTimeout(() => setCorrectionAnnouncement(""), 3000);
            // Return focus to the edit button after state update settles
            setTimeout(() => editButtonRef.current?.focus(), 0);
          },
          onError: (error) => {
            const message =
              error instanceof Error
                ? error.message
                : "Failed to save correction.";
            setCorrectionError(message);
            // US-8: Announce the error assertively
            setCorrectionAnnouncement(message);
            setTimeout(() => setCorrectionAnnouncement(""), 3000);
          },
        }
      );
    },
    [editState, correctSegment]
  );

  /**
   * Cancels the current edit, returns to read mode, and restores focus to the edit button.
   */
  const handleCancel = useCallback(() => {
    setEditState({ mode: "read" });
    setCorrectionError(null);
    setCorrectionAnnouncement("");
    setTimeout(() => editButtonRef.current?.focus(), 0);
  }, []);

  // --- Feature 035 (T026): Revert workflow handlers ---

  /**
   * Enters confirming-revert mode for a segment.
   * Cancels any other active mode on any other segment (same single-action constraint).
   */
  const handleRevert = useCallback((segmentId: number) => {
    setEditState({ mode: "confirming-revert", segmentId });
    setCorrectionError(null);
    setRevertRepairSegmentId(null);
    // US-8: The destination wording is announced by the effect on revertView
    // once the preview resolves (neutral until then).
  }, []);

  /**
   * Executes the revert mutation after user confirms.
   * On success: returns to read mode, announces result, focuses edit button.
   * On error: announces error, auto-dismisses after 4 seconds (per spec).
   */
  const handleRevertConfirm = useCallback(() => {
    if (editState.mode !== "confirming-revert") return;
    const { segmentId } = editState;

    revertSegment.mutate(
      { segmentId },
      {
        onSuccess: () => {
          setEditState({ mode: "read" });
          setCorrectionError(null);
          // US-8: Announce successful revert
          setCorrectionAnnouncement("Correction reverted.");
          setTimeout(() => setCorrectionAnnouncement(""), 3000);
          // Focus edit button — revert button may no longer exist after revert clears has_correction
          setTimeout(() => editButtonRef.current?.focus(), 0);
        },
        onError: (error) => {
          // Feature 125: the history must be repaired first — keep the
          // confirmation open and explain, instead of the auto-dismissed error.
          if (isApiError(error) && error.code === "CORRECTION_HISTORY_NEEDS_REPAIR") {
            setRevertRepairSegmentId(segmentId);
            return;
          }
          const message =
            error instanceof Error
              ? error.message
              : "Failed to revert correction.";
          setCorrectionError(message);
          // US-8: Announce the error assertively
          setCorrectionAnnouncement(message);
          setTimeout(() => setCorrectionAnnouncement(""), 3000);
          // Auto-dismiss error and return to read after 4 seconds (per spec)
          setTimeout(() => {
            setCorrectionError(null);
            setEditState({ mode: "read" });
          }, 4000);
        },
      }
    );
  }, [editState, revertSegment]);

  /**
   * Cancels the revert confirmation, returns to read mode, and restores focus to the revert button.
   */
  const handleRevertCancel = useCallback(() => {
    setEditState({ mode: "read" });
    setCorrectionAnnouncement("");
    // Restore focus to the revert button so keyboard users don't lose their place
    setTimeout(() => revertButtonRef.current?.focus(), 0);
  }, []);

  // --- Feature 035 (T029): History panel handlers ---

  /**
   * Opens the correction history panel for the given segment.
   * Resets the pagination offset and announces the action to screen readers.
   */
  const handleHistory = useCallback((segmentId: number) => {
    setEditState({ mode: "history", segmentId });
    setHistoryOffset(0);
    // US-8: Announce history loading to screen readers
    setCorrectionAnnouncement("Loading correction history...");
    setTimeout(() => setCorrectionAnnouncement(""), 3000);
  }, []);

  /**
   * Closes the history panel and restores focus to the history button.
   */
  const handleHistoryClose = useCallback(() => {
    setEditState({ mode: "read" });
    setCorrectionAnnouncement("");
    setTimeout(() => historyButtonRef.current?.focus(), 0);
  }, []);

  /**
   * Loads the next page of history records by incrementing the offset.
   */
  const handleHistoryLoadMore = useCallback(() => {
    setHistoryOffset((prev) => prev + 50);
  }, []);

  // Announce history data when it loads (US-8)
  useEffect(() => {
    if (editState.mode !== "history") return;
    if (!historyQuery.data) return;

    const count = historyQuery.data.data.length;
    const noun = count === 1 ? "record" : "records";
    setCorrectionAnnouncement(
      `Correction history opened. ${count} ${noun}.`
    );
    setTimeout(() => setCorrectionAnnouncement(""), 3000);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [historyQuery.data]);

  /** Bundle edit mode props to pass through list components to SegmentItem */
  const editModeProps: EditModeProps = {
    editState,
    isPending: correctSegment.isPending,
    correctionError,
    onEdit: handleEdit,
    onSave: handleSave,
    onCancel: handleCancel,
    editButtonRef,
    revertIsPending: revertSegment.isPending,
    revertView,
    onRevert: handleRevert,
    onRevertConfirm: handleRevertConfirm,
    onRevertCancel: handleRevertCancel,
    revertButtonRef,
    // History panel props (T029)
    onHistory: handleHistory,
    onHistoryClose: handleHistoryClose,
    onHistoryLoadMore: handleHistoryLoadMore,
    historyRecords: historyQuery.data?.data ?? [],
    historyIsLoading: historyQuery.isLoading,
    historyHasMore: historyQuery.data?.pagination.has_more ?? false,
    historyButtonRef,
    // FR-013: Click-to-seek — forwarded from the player hook via parent (TranscriptPanel/VideoDetailPage)
    seekTo,
  };

  // Initial loading state
  if (isLoading && segments.length === 0) {
    return (
      <div
        className="p-2"
        role="status"
        aria-label="Loading transcript segments"
      >
        {/* FR-020d: Show 3 skeleton segments */}
        {Array.from({ length: INFINITE_SCROLL_CONFIG.skeletonCount }).map(
          (_, index) => (
            <SkeletonSegment key={index} />
          )
        )}
        <span className="sr-only">Loading transcript segments...</span>
      </div>
    );
  }

  // Error state with no segments loaded (FR-025a)
  if (isError && segments.length === 0) {
    return (
      <ErrorRetry onRetry={retry} hasLoadedSegments={false} />
    );
  }

  // No segments available
  if (segments.length === 0 && !isLoading) {
    return (
      <div className="p-4 text-center text-sm text-gray-500" role="status">
        No transcript segments available for this language.
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      // NFR-A11: Focusable container
      tabIndex={0}
      // NFR-A15: Accessible region
      role="region"
      aria-label="Transcript segments"
      onKeyDown={handleKeyDown}
      onScroll={handleScroll}
      className={`
        min-h-0 flex-1 overflow-y-auto
        focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500
      `}
    >
      {/* Intersection observer target for bidirectional infinite scroll (earlier segments) */}
      {hasPreviousPage && !isFetchingPreviousPage && (
        <div
          ref={loadPreviousRef}
          className="h-1"
          aria-hidden="true"
        />
      )}

      {/* Loading indicator for earlier segments (bidirectional paging) */}
      {isFetchingPreviousPage && (
        <div role="status" aria-label="Loading earlier segments">
          {Array.from({ length: INFINITE_SCROLL_CONFIG.skeletonCount }).map(
            (_, index) => (
              <SkeletonSegment key={`loading-previous-${index}`} />
            )
          )}
          <span className="sr-only">Loading earlier segments...</span>
        </div>
      )}

      {/* Segment list - virtualized or standard based on count */}
      {useVirtualization ? (
        <VirtualizedSegmentList
          segments={segments}
          containerRef={containerRef}
          pendingRevealRef={pendingRevealRef}
          revealHandleRef={revealHandleRef}
          onScroll={handleScroll}
          highlightedSegmentId={stepHighlightedId ?? highlightedSegmentId}
          highlightTransitionClass={highlightTransitionClass}
          activeSegmentId={activeSegmentId}
          editModeProps={editModeProps}
          searchProps={searchProps}
        />
      ) : (
        <StandardSegmentList
          segments={segments}
          containerRef={containerRef}
          highlightedSegmentId={stepHighlightedId ?? highlightedSegmentId}
          highlightTransitionClass={highlightTransitionClass}
          activeSegmentId={activeSegmentId}
          editModeProps={editModeProps}
          searchProps={searchProps}
        />
      )}

      {/* Loading indicator for infinite scroll (FR-020d) */}
      {isFetchingNextPage && (
        <div role="status" aria-label="Loading more segments">
          {Array.from({ length: INFINITE_SCROLL_CONFIG.skeletonCount }).map(
            (_, index) => (
              <SkeletonSegment key={`loading-${index}`} />
            )
          )}
          <span className="sr-only">Loading more segments...</span>
        </div>
      )}

      {/* Error state with loaded segments (FR-025b, FR-025d) */}
      {isError && segments.length > 0 && (
        <ErrorRetry onRetry={retry} hasLoadedSegments={true} />
      )}

      {/* End of transcript indicator (FR-020e) */}
      {!hasNextPage && !isLoading && !isError && segments.length > 0 && (
        <EndOfTranscript />
      )}

      {/* Intersection observer target for infinite scroll */}
      {hasNextPage && !isFetchingNextPage && (
        <div
          ref={loadMoreRef}
          className="h-1"
          aria-hidden="true"
        />
      )}

      {/* Deep link navigation announcement for screen readers (FR-010) */}
      {deepLinkAnnouncement && (
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="sr-only"
        >
          {deepLinkAnnouncement}
        </div>
      )}

      {/* Correction state announcement for screen readers (US-8) */}
      {correctionAnnouncement && (
        <div
          role="status"
          aria-live={correctionError ? "assertive" : "polite"}
          aria-atomic="true"
          className="sr-only"
          data-correction-announcement="true"
        >
          {correctionAnnouncement}
        </div>
      )}
    </div>
  );
}
