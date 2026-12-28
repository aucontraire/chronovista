/**
 * SharedPartnerList — every partner two seeds share, paged in the shared view's order (Feature
 * 127, FR-012), beside the graph's capped drawing of them. Each row shows the partner's connection
 * to each seed side by side; a partner can be added to the graph from here, and the evidence of a
 * transcript connection opened.
 */

import { useRef, useState } from "react";
import type { RefObject } from "react";

import type { GraphEdge, ProximityRequest, SharedConnection, SharedPartner, SharedPartnerPage, SharedSummary } from "../../api/graph";
import { SHARED_PAGE_SIZE, useSharedPartners } from "../../hooks/useSharedPartners";
import { LAYER_LABELS, partnerTypeLabel, relationshipLabel, verdictLabel, videoCountLabel } from "./connectionModel";

export const buttonClass =
  "rounded border border-slate-300 px-2 py-0.5 text-xs text-indigo-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 aria-disabled:cursor-not-allowed aria-disabled:text-slate-400";

interface SharedPartnerListProps {
  /** The two seeds, in address order: the cells follow it. */
  seeds: readonly [string, string];
  seedNames: readonly [string, string];
  /** The visible graph layers, transcript proximity included when it is on. */
  edgeTypes: readonly string[];
  maxCategorySize: number | undefined;
  settings: ProximityRequest;
  /** The neighbourhood's own first partners; a page they cover is not read again. */
  first: { summary: SharedSummary; items: SharedPartner[] } | undefined;
  /** True while the neighbourhood for the current settings is loading: page one waits for it. */
  awaitingFirst?: boolean;
  /** Node keys of the partners added to the graph from this list. */
  addedKeys: ReadonlySet<string>;
  /** True when the graph already draws the partner. */
  isDrawn: (row: SharedPartner) => boolean;
  /** True when the current settings no longer connect an added partner to both seeds. */
  isOutside: (row: SharedPartner) => boolean;
  /** `rank` is the partner's place in the shared order: the page's offset plus its index on the page. */
  onAdd: (row: SharedPartner, rank: number) => void;
  onRemove: (row: SharedPartner) => void;
  onShowEvidence?: ((entityAId: string, entityBId: string) => void) | undefined;
  onClose: () => void;
  headingRef?: RefObject<HTMLHeadingElement | null>;
  /** Id of the sentence stating the order, announced with the list. */
  describedBy?: string;
}

/** What one edge says on its own line in a seed's cell. */
function edgeText(edge: GraphEdge): string {
  if (edge.proximity) {
    return `${videoCountLabel(edge.proximity.video_count)} · closest ${Math.round(edge.proximity.closest_gap_seconds)} s`;
  }
  return edge.layer === "verified" ? relationshipLabel(edge.edge_type) : LAYER_LABELS[edge.layer];
}

function ConnectionCell({
  connection,
  seedName,
  partner,
  onShowEvidence,
}: {
  connection: SharedConnection | undefined;
  seedName: string;
  partner: SharedPartner["node"];
  onShowEvidence: SharedPartnerListProps["onShowEvidence"];
}) {
  // A category or Wikidata item has no entity id, and no transcript edge to open evidence for.
  const partnerId = partner.entity_id;
  return (
    <div role="group" aria-label={`Connection to ${seedName}`} className="space-y-1 rounded bg-slate-50 p-2 text-sm">
      <p className="text-xs font-medium text-slate-500" aria-hidden="true">
        {seedName}
      </p>
      {(connection?.edges ?? []).length === 0 && (
        <p className="text-slate-500">No direct connection shown</p>
      )}
      {(connection?.edges ?? []).map((edge, i) => (
        <div key={`${edge.layer}|${edge.edge_type}|${i}`} className="flex flex-wrap items-center gap-2">
          <span className="text-slate-800">{edgeText(edge)}</span>
          {edge.proximity?.verdict && <span className="text-xs text-slate-600">{verdictLabel(edge.proximity.verdict)}</span>}
          {edge.proximity?.updating && <span className="text-xs text-amber-800">Updating</span>}
          {edge.proximity && onShowEvidence && connection && partnerId !== null && (
            <button
              type="button"
              onClick={() => onShowEvidence(connection.seed_entity_id, partnerId)}
              className={buttonClass}
            >
              Show evidence <span className="sr-only">for {seedName} and {partner.name}</span>
            </button>
          )}
        </div>
      ))}
    </div>
  );
}

export function SharedPartnerList({
  seeds,
  seedNames,
  edgeTypes,
  maxCategorySize,
  settings,
  first,
  awaitingFirst = false,
  addedKeys,
  isDrawn,
  isOutside,
  onAdd,
  onRemove,
  onShowEvidence,
  onClose,
  headingRef,
  describedBy,
}: SharedPartnerListProps) {
  const nameRefs = useRef(new Map<string, HTMLSpanElement>());
  // The page belongs to the settings it was chosen under: other settings start again at the first.
  const settingsKey = JSON.stringify([settings, edgeTypes, maxCategorySize]);
  const [paging, setPaging] = useState({ settingsKey, offset: 0 });
  const offset = paging.settingsKey === settingsKey ? paging.offset : 0;
  const { page, isLoading, isPlaceholderData, isError, refetch } = useSharedPartners({
    seeds,
    edgeTypes,
    maxCategorySize,
    settings,
    offset,
    first,
    awaitingFirst,
  });
  // A failed page leaves the last good one on screen, with the error above it.
  const lastGood = useRef<SharedPartnerPage | undefined>(undefined);
  if (page) lastGood.current = page;
  const shownPage = page ?? lastGood.current;
  // Rows kept from an earlier page or settings stay readable but cannot be added to the graph.
  const stale = page === undefined || isPlaceholderData;
  const total = shownPage?.summary.total ?? 0;
  // Fewer partners than the page's start (the count changed): go to the last page.
  if (page && offset > 0 && offset >= page.summary.total) {
    setPaging({
      settingsKey,
      offset: Math.max(0, Math.floor((page.summary.total - 1) / SHARED_PAGE_SIZE) * SHARED_PAGE_SIZE),
    });
  }
  const items = shownPage?.items ?? [];
  const shownFrom = shownPage?.offset ?? 0;
  const hasPrevious = shownFrom > 0;
  const hasNext = shownFrom + SHARED_PAGE_SIZE < total;
  // A disabled button would drop keyboard focus when the last page is reached; this one keeps it.
  const goTo = (to: number) => setPaging({ settingsKey, offset: to });

  return (
    <section
      aria-label="Shared partners"
      aria-busy={isPlaceholderData}
      className="space-y-2 rounded-lg border border-slate-200 bg-white p-3"
      data-testid="shared-partner-list"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 ref={headingRef} tabIndex={-1} className="text-sm font-semibold text-slate-800 focus:outline-none">
          Shared partners
        </h3>
        <button type="button" onClick={onClose} className={buttonClass}>
          Close list
        </button>
      </div>

      {/* Always rendered, so the text arriving in it is announced. */}
      <p role="status" data-testid="shared-list-status" className="text-sm text-slate-500">
        {isLoading || isPlaceholderData
          ? "Loading shared partners…"
          : shownPage && items.length === 0
            ? "No partners shared by both."
            : ""}
      </p>
      {isError && !page && (
        <p role="alert" className="text-sm text-amber-800">
          Couldn&apos;t load the shared partners.{" "}
          <button type="button" onClick={refetch} className={buttonClass}>
            Retry
          </button>
        </p>
      )}
      {items.length > 0 && (
        <ul aria-label="Partners shared by both seeds" aria-describedby={describedBy} className="space-y-2">
          {items.map((row, index) => {
            const added = addedKeys.has(row.node_key);
            return (
              <li key={row.node_key} className="space-y-1 border-t border-slate-100 pt-2" data-testid="shared-partner-row">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    ref={(el) => {
                      if (el) nameRefs.current.set(row.node_key, el);
                      else nameRefs.current.delete(row.node_key);
                    }}
                    tabIndex={-1}
                    className="font-medium text-slate-800 focus:outline-none"
                  >
                    {row.node.name}
                  </span>
                  <span className="text-slate-500" data-testid="shared-partner-type">
                    {partnerTypeLabel(row.node)}
                  </span>
                  {added && isOutside(row) && <span className="text-xs text-amber-800">outside current settings</span>}
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {seeds.map((seed, i) => (
                    <ConnectionCell
                      key={seed}
                      connection={[row.to_a, row.to_b].find((c) => c.seed_entity_id === seed)}
                      seedName={seedNames[i] ?? "seed"}
                      partner={row.node}
                      onShowEvidence={onShowEvidence}
                    />
                  ))}
                </div>
                <div className="flex flex-wrap gap-2">
                  {added ? (
                    <button
                      type="button"
                      onClick={() => {
                        // The button may become the non-focusable "In graph": keep focus on the row.
                        nameRefs.current.get(row.node_key)?.focus();
                        onRemove(row);
                      }}
                      className={buttonClass}
                    >
                      Remove <span className="sr-only">{row.node.name}</span>
                    </button>
                  ) : isDrawn(row) ? (
                    <span className="text-xs text-slate-500">In graph</span>
                  ) : (
                    <button
                      type="button"
                      aria-disabled={stale}
                      onClick={() => !stale && onAdd(row, shownFrom + index)}
                      className={buttonClass}
                    >
                      Add to graph <span className="sr-only">{row.node.name}</span>
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {shownPage && total > 0 && (
        <nav aria-label="Shared partner pages" className="flex flex-wrap items-center gap-3 text-sm">
          <button
            type="button"
            aria-label="Previous page"
            onClick={() => hasPrevious && goTo(Math.max(0, shownFrom - SHARED_PAGE_SIZE))}
            aria-disabled={!hasPrevious}
            className={buttonClass}
          >
            Previous
          </button>
          <span aria-live="polite" className="text-slate-600">
            {shownFrom + 1}–{Math.min(shownFrom + SHARED_PAGE_SIZE, total)} of {total}
          </span>
          <button
            type="button"
            aria-label="Next page"
            onClick={() => hasNext && goTo(shownFrom + SHARED_PAGE_SIZE)}
            aria-disabled={!hasNext}
            className={buttonClass}
          >
            Next
          </button>
        </nav>
      )}
    </section>
  );
}
