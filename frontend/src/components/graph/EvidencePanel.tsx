/**
 * EvidencePanel — "Where they're discussed together" (Features 114/118).
 *
 * Discussion passages where both entities are mentioned, one row per video (FR-009), closest-first,
 * streamed in by infinite scroll (FR-016 — a dense pair is never collapsed away). This is co-mention
 * evidence, not a statement that the entities are related. A failure degrades to a panel-level alert.
 */

import { useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { DEFAULT_PROXIMITY_WINDOW, PROXIMITY_WINDOW_OPTIONS } from "../../api/graph";
import type {
  FailedScope,
  PairPassages,
  ProximityRequest,
  ProximityWindow,
} from "../../api/graph";
import { useFartherVideos, usePairPassages } from "../../hooks/usePairPassages";
import { useProximityPair } from "../../hooks/useProximityPartners";
import { formatTimestamp } from "../../utils/formatTimestamp";
import { buildVideoDeepLink } from "../../utils/videoDeepLink";
import { SegmentedRadio } from "../SegmentedRadio";
import { EvidenceItem } from "./EvidenceItem";
import { isOutsideSettings } from "./connectionModel";
import { failedDisclosure, pendingSentence, plural } from "./proximityCopy";

interface EvidencePanelProps {
  entityAId: string;
  entityBId: string;
  /** Proximity window in seconds; defaults to the server default. */
  window?: ProximityWindow;
  /** Called with the chosen window; the page writes it to the URL. */
  onWindowChange?: (window: ProximityWindow) => void;
  /**
   * The transcript layer's settings. When given, the panel says so if this pair does not match them
   * (a pair the graph's cap leaves undrawn still matches, so it says nothing).
   */
  settings?: ProximityRequest;
  /**
   * Set by the page when the user chose this pair: the heading takes focus at once, and the panel
   * scrolls to the top of the viewport once its first passages have loaded (scrolling earlier
   * lands short, because the page grows as they arrive).
   */
  revealRequest?: number | null;
  /** Called once the panel has scrolled for a request. */
  onRevealed?: (() => void) | undefined;
  className?: string;
}

function OutsideSettingsNotice({
  entityAId,
  entityBId,
  settings,
  panelState,
}: {
  entityAId: string;
  entityBId: string;
  settings: ProximityRequest;
  /** The panel's own reading of the pair; undefined until it is known. */
  panelState: PairPassages["state"] | undefined;
}) {
  const { status, isLoading, isError } = useProximityPair({ a: entityAId, b: entityBId, settings });
  if (isLoading || isError || !isOutsideSettings(status, panelState ?? null)) return null;
  return (
    <p role="status" className="mb-3 text-sm text-amber-800" data-testid="evidence-outside-settings">
      This pair is outside the current settings.
    </p>
  );
}

/** Co-mention totals over every video in the window — never a claim of relationship. */
function summarySentence(first: PairPassages): string {
  const base = `${plural(first.passage_count, "discussion passage", "discussion passages")} across ${plural(first.video_count, "video", "videos")}, ${plural(first.channel_count, "channel", "channels")}`;
  return first.closest_gap_seconds === null
    ? `${base}.`
    : `${base}; closest mentions ${Math.round(first.closest_gap_seconds)} s apart.`;
}

function emptyMessage(first: PairPassages, window: ProximityWindow): string {
  switch (first.state) {
    case "no_passage_in_window":
      return `No passage within ${window} s.`;
    case "not_computed":
      return "Not computed yet; this updates automatically.";
    case "no_transcript":
      return first.basis_when_empty
        ? `Not spoken together in any transcript. These entities co-occur through ${first.basis_when_empty} mentions, but no readable transcript passage mentions both.`
        : "Not spoken together in any transcript.";
    default:
      return "There are no more transcript passages to show.";
  }
}

const toggleClass =
  "rounded text-xs text-indigo-700 hover:underline focus:outline-none focus:ring-2 focus:ring-indigo-500";

function FailedScopes({ scopes }: { scopes: FailedScope[] }) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  return (
    <div role="status" className="mb-2" data-testid="evidence-failed">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((v) => !v)}
        className={toggleClass}
      >
        {failedDisclosure(scopes.length)}
      </button>
      {open && (
        <ul id={listId} className="mt-1 space-y-1 text-xs text-slate-600">
          {scopes.map((scope) => (
            <li key={`${scope.video_id}-${scope.language_code}`}>
              {scope.video_title ?? "Untitled video"}
              {scope.channel_title ? ` · ${scope.channel_title}` : ""} ·{" "}
              {scope.language_code}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Videos where both are spoken but never within the window; fetched only once expanded. */
function FartherVideosSection({
  entityAId,
  entityBId,
  window,
  count,
}: {
  entityAId: string;
  entityBId: string;
  window: ProximityWindow;
  count: number;
}) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const farther = useFartherVideos(entityAId, entityBId, window, open);
  return (
    <div className="mb-3" data-testid="evidence-farther">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((v) => !v)}
        className={toggleClass}
      >
        Plus {plural(count, "video", "videos")} where both are spoken farther
        apart
      </button>
      <div id={listId}>
        {open && farther.isLoading && (
          <p role="status" className="mt-1 text-xs text-slate-500">
            Loading…
          </p>
        )}
        {open && farther.isError && (
          <p role="alert" className="mt-1 text-xs text-amber-800">
            Couldn&apos;t load these videos.
          </p>
        )}
        {open && farther.items.length > 0 && (
          <ul className="mt-1 space-y-1 text-xs text-slate-600">
            {farther.items.map((video) => {
              const title = video.video_title ?? "Untitled video";
              const stamp = formatTimestamp(video.nearest_start_time);
              return (
                <li key={`${video.video_id}-${video.language_code}`}>
                  {title}
                  {video.channel_title ? ` · ${video.channel_title}` : ""} ·{" "}
                  {video.language_code} ·{" "}
                  {Math.round(video.nearest_gap_seconds)}s apart ·{" "}
                  <Link
                    to={buildVideoDeepLink(video.video_id, {
                      lang: video.language_code,
                      t: video.nearest_start_time,
                    })}
                    aria-label={`Open at ${stamp} – ${title} (${video.language_code})`}
                    className="font-mono text-indigo-700 hover:underline focus:outline-none focus:ring-2 focus:ring-indigo-500 rounded"
                  >
                    Open at {stamp}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
        {open && farther.hasNextPage && (
          <button
            type="button"
            onClick={farther.fetchNextPage}
            aria-disabled={farther.isFetchingNextPage}
            className={`mt-1 ${toggleClass}`}
          >
            {farther.isFetchingNextPage ? "Loading more…" : "Show more"}
          </button>
        )}
      </div>
    </div>
  );
}

export function EvidencePanel({
  entityAId,
  entityBId,
  window = DEFAULT_PROXIMITY_WINDOW,
  onWindowChange,
  settings,
  revealRequest = null,
  onRevealed,
  className = "",
}: EvidencePanelProps) {
  const {
    items,
    first,
    isLoading,
    isError,
    hasNextPage,
    isFetchingNextPage,
    isFetchNextPageError,
    fetchNextPage,
    refetch,
  } = usePairPassages(entityAId, entityBId, window);

  const sectionRef = useRef<HTMLElement | null>(null);
  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const focusedFor = useRef<number | null>(null);
  const scrolledFor = useRef<number | null>(null);
  useEffect(() => {
    if (revealRequest === null) return;
    if (focusedFor.current !== revealRequest) {
      focusedFor.current = revealRequest;
      // preventScroll: focus() alone scrolls the least it can, leaving the heading on the bottom edge.
      headingRef.current?.focus({ preventScroll: true });
    }
    if (isLoading || scrolledFor.current === revealRequest) return;
    scrolledFor.current = revealRequest;
    const reduceMotion =
      typeof globalThis.matchMedia === "function" &&
      globalThis.matchMedia("(prefers-reduced-motion: reduce)").matches;
    sectionRef.current?.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
    onRevealed?.();
  }, [revealRequest, isLoading, onRevealed]);

  // Infinite scroll: load the next page when a sentinel near the end scrolls into view. The visible
  // "Load more" button below is the keyboard-accessible fallback (and the path tests exercise).
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasNextPage || isFetchNextPageError) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting && !isFetchingNextPage) fetchNextPage();
      },
      { rootMargin: "200px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);

  return (
    <section
      ref={sectionRef}
      className={`scroll-mt-4 rounded-lg border border-slate-200 bg-white p-4 ${className}`.trim()}
      aria-labelledby="evidence-heading"
      data-testid="evidence-panel"
    >
      <h2
        ref={headingRef}
        id="evidence-heading"
        tabIndex={-1}
        className="mb-3 text-sm font-semibold text-slate-800 focus:outline-none"
      >
        Where they&apos;re discussed together
      </h2>

      <SegmentedRadio
        name="proximity-window"
        legend="Mentioned within"
        caption="Mentioned within"
        className="mb-3"
        options={PROXIMITY_WINDOW_OPTIONS}
        value={window}
        onChange={(value) => onWindowChange?.(value)}
      />

      {settings && (
        <OutsideSettingsNotice
          entityAId={entityAId}
          entityBId={entityBId}
          settings={settings}
          panelState={first?.state}
        />
      )}

      {isLoading && (
        <p
          role="status"
          className="text-sm text-slate-500"
          data-testid="evidence-loading"
        >
          Finding passages…
        </p>
      )}

      {!isLoading && isError && items.length === 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <p
            role="alert"
            className="text-sm text-amber-800"
            data-testid="evidence-error"
          >
            Couldn&apos;t load transcript passages. The rest of this page is
            unaffected.
          </p>
          <button
            type="button"
            onClick={refetch}
            className="rounded border border-slate-300 px-2 py-1 text-xs text-indigo-700 hover:underline focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            Retry
          </button>
        </div>
      )}

      {!isLoading && !(isError && items.length === 0) && first && (
        <>
          {items.length > 0 ? (
            <p
              className="mb-3 text-xs text-slate-500"
              data-testid="evidence-counts"
              aria-live="polite"
              aria-atomic="true"
            >
              {summarySentence(first)}
            </p>
          ) : (
            <div
              role="status"
              data-testid="evidence-empty"
              className="mb-3 text-sm text-slate-600"
            >
              {emptyMessage(first, window)}
            </div>
          )}

          {first.pending_scopes > 0 && (
            <p
              role="status"
              className="mb-2 text-xs text-slate-600"
              data-testid="evidence-pending"
            >
              {pendingSentence(first.pending_scopes)}
            </p>
          )}

          {first.failed_scopes.length > 0 && (
            <FailedScopes scopes={first.failed_scopes} />
          )}

          {first.farther_video_count > 0 && (
            <FartherVideosSection
              key={window}
              entityAId={entityAId}
              entityBId={entityBId}
              window={window}
              count={first.farther_video_count}
            />
          )}

          {items.length > 0 && (
            <ul className="space-y-2" aria-label="Transcript passages">
              {items.map((item) => (
                <EvidenceItem key={`${item.video_id}-${window}`} item={item} />
              ))}
            </ul>
          )}

          {items.length > 0 && hasNextPage && (
            <div
              ref={sentinelRef}
              className="mt-2 flex items-center gap-3 text-xs text-slate-500"
            >
              <button
                type="button"
                onClick={() => {
                  if (!isFetchingNextPage) fetchNextPage();
                }}
                aria-disabled={isFetchingNextPage}
                aria-label="Show more co-mention videos"
                className="rounded text-indigo-700 hover:underline focus:outline-none focus:ring-2 focus:ring-indigo-500 aria-disabled:text-slate-400"
              >
                {isFetchingNextPage ? "Loading more…" : "Show more"}
              </button>
              {isFetchNextPageError && (
                <span role="alert" className="text-amber-800">
                  Couldn&apos;t load more. Try again.
                </span>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
