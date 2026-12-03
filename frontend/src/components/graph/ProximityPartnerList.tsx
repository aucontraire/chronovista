/**
 * ProximityPartnerList — every transcript partner of one explored entity, paged in the graph's
 * order (Feature 123, FR-021), beside the graph's capped drawing of them. A partner can be added to
 * the graph from here, and its evidence opened.
 */

import { useRef, useState } from "react";
import type { RefObject } from "react";

import type { ProximityPairStatus, ProximityPartner, ProximityRequest } from "../../api/graph";
import { PARTNER_PAGE_SIZE, useProximityPartners } from "../../hooks/useProximityPartners";
import { isOutsideSettings, verdictLabel, videoCountLabel } from "./connectionModel";

const buttonClass =
  "rounded border border-slate-300 px-2 py-0.5 text-xs text-indigo-700 hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-indigo-500 aria-disabled:cursor-not-allowed aria-disabled:text-slate-400";

interface ProximityPartnerListProps {
  entityId: string;
  entityName: string;
  settings: ProximityRequest;
  /** Entity ids of the partners already added from this list for this entity. */
  addedIds: ReadonlySet<string>;
  /** True when the graph already draws this pair's proximity edge. */
  isDrawn: (partner: ProximityPartner) => boolean;
  onAdd: (partner: ProximityPartner) => void;
  onRemove: (partner: ProximityPartner) => void;
  onShowEvidence?: ((entityAId: string, entityBId: string) => void) | undefined;
  onClose: () => void;
  /** Lets the owner move focus here, e.g. after the last added partner is removed. */
  headingRef?: RefObject<HTMLHeadingElement | null>;
}

export function ProximityPartnerList({
  entityId,
  entityName,
  settings,
  addedIds,
  isDrawn,
  onAdd,
  onRemove,
  onShowEvidence,
  onClose,
  headingRef,
}: ProximityPartnerListProps) {
  // The page belongs to the settings it was chosen under: other settings start again at the first.
  const settingsKey = JSON.stringify(settings);
  const [paging, setPaging] = useState({ settingsKey, offset: 0 });
  const offset = paging.settingsKey === settingsKey ? paging.offset : 0;
  const { page, isLoading, isPlaceholderData, isError, refetch } = useProximityPartners({
    entity: entityId,
    settings,
    limit: PARTNER_PAGE_SIZE,
    offset,
  });
  // Fewer matches than the page's start (the settings or the data changed): go to the last page.
  if (page && offset > 0 && offset >= page.total) {
    setPaging({
      settingsKey,
      offset: Math.max(0, Math.floor((page.total - 1) / PARTNER_PAGE_SIZE) * PARTNER_PAGE_SIZE),
    });
  }
  const total = page?.total ?? 0;
  const items = page?.items ?? [];
  const shownFrom = page?.offset ?? 0;
  const hasPrevious = shownFrom > 0;
  const hasNext = shownFrom + PARTNER_PAGE_SIZE < total;
  // A disabled button would drop keyboard focus when the last page is reached; this one keeps it.
  const goTo = (to: number) => setPaging({ settingsKey, offset: to });

  return (
    <section
      aria-label={`Transcript partners of ${entityName}`}
      aria-busy={isPlaceholderData}
      className="space-y-2 rounded-lg border border-slate-200 bg-white p-3"
      data-testid="proximity-partner-list"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 ref={headingRef} tabIndex={-1} className="text-sm font-semibold text-slate-800 focus:outline-none">
          Transcript partners of {entityName}
        </h3>
        <button type="button" onClick={onClose} className={buttonClass}>
          Close list
        </button>
      </div>

      {isLoading && (
        <p role="status" className="text-sm text-slate-500">
          Loading transcript partners…
        </p>
      )}
      {isError && !page && (
        <p role="alert" className="text-sm text-amber-800">
          Couldn&apos;t load the transcript partners.{" "}
          <button type="button" onClick={refetch} className="underline">
            Retry
          </button>
        </p>
      )}
      {page && items.length === 0 && (
        <p role="status" className="text-sm text-slate-600">
          No transcript partners match these settings.
        </p>
      )}

      {items.length > 0 && (
        <div className="overflow-x-auto">
          <table className="min-w-full text-left text-sm">
            <caption className="sr-only">
              Transcript partners of {entityName}, most supporting videos first
            </caption>
            <thead className="text-slate-600">
              <tr>
                <th scope="col" className="px-2 py-1 font-medium">Partner</th>
                <th scope="col" className="px-2 py-1 font-medium">Videos</th>
                <th scope="col" className="px-2 py-1 font-medium">Closest</th>
                <th scope="col" className="px-2 py-1 font-medium">Status</th>
                <th scope="col" className="px-2 py-1 font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {items.map((partner) => {
                const added = addedIds.has(partner.entity_id);
                return (
                  <tr key={partner.entity_id} className="border-t border-slate-100">
                    <td className="px-2 py-1">
                      <span className="font-medium text-slate-800">{partner.name}</span>{" "}
                      <span className="text-slate-500">({partner.entity_type})</span>
                    </td>
                    <td className="px-2 py-1">{videoCountLabel(partner.video_count)}</td>
                    <td className="px-2 py-1">closest {Math.round(partner.closest_gap_seconds)} s</td>
                    <td className="px-2 py-1 text-slate-600">
                      {[partner.verdict ? verdictLabel(partner.verdict) : null, partner.updating ? "Updating" : null]
                        .filter(Boolean)
                        .join(" · ")}
                    </td>
                    <td className="px-2 py-1">
                      <div className="flex flex-wrap gap-2">
                        {added ? (
                          <button type="button" onClick={() => onRemove(partner)} className={buttonClass}>
                            Remove <span className="sr-only">{partner.name}</span>
                          </button>
                        ) : isDrawn(partner) ? (
                          <span className="text-xs text-slate-500">In graph</span>
                        ) : (
                          <button type="button" onClick={() => onAdd(partner)} className={buttonClass}>
                            Add to graph <span className="sr-only">{partner.name}</span>
                          </button>
                        )}
                        {onShowEvidence && (
                          <button
                            type="button"
                            onClick={() => onShowEvidence(entityId, partner.entity_id)}
                            className={buttonClass}
                          >
                            Show evidence <span className="sr-only">for {entityName} and {partner.name}</span>
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {page && total > 0 && (
        <nav aria-label="Transcript partner pages" className="flex flex-wrap items-center gap-3 text-sm">
          <button
            type="button"
            onClick={() => hasPrevious && goTo(Math.max(0, shownFrom - PARTNER_PAGE_SIZE))}
            aria-disabled={!hasPrevious}
            className={buttonClass}
          >
            Previous
          </button>
          <span aria-live="polite" className="text-slate-600">
            {shownFrom + 1}–{Math.min(shownFrom + PARTNER_PAGE_SIZE, total)} of {total}
          </span>
          <button
            type="button"
            onClick={() => hasNext && goTo(shownFrom + PARTNER_PAGE_SIZE)}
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

export interface AddedPartner {
  seedEntityId: string;
  seedName: string;
  partner: ProximityPartner;
  /** The pair as the current settings see it; undefined until that is known. */
  status: ProximityPairStatus | undefined;
  /** True when the graph had no room to draw it. */
  refused: boolean;
}

interface AddedPartnersProps {
  added: readonly AddedPartner[];
  onRemove: (added: AddedPartner) => void;
  /** Called when the removed row had no row after it, so focus has nowhere in this list to go. */
  onFocusFallback: (removed: AddedPartner) => void;
}

const addedKey = (a: AddedPartner) => `${a.seedEntityId}|${a.partner.entity_id}`;

/** The partners added to the graph, each marked when the settings no longer match it. */
export function AddedPartners({ added, onRemove, onFocusFallback }: AddedPartnersProps) {
  const removeButtons = useRef(new Map<string, HTMLButtonElement>());

  function remove(index: number) {
    const removed = added[index];
    if (!removed) return;
    const next = added[index + 1];
    const target = next ? removeButtons.current.get(addedKey(next)) : undefined;
    if (target) target.focus();
    else onFocusFallback(removed);
    onRemove(removed);
  }

  return (
    <ul aria-label="Partners added to the graph" className="space-y-1 text-sm" data-testid="added-partners">
      {added.map((a, i) => (
        <li key={addedKey(a)} className="flex flex-wrap items-center gap-2">
          <span>
            {a.partner.name} <span className="text-slate-500">(added from {a.seedName})</span>
          </span>
          {isOutsideSettings(a.status) && <span className="text-xs text-amber-800">outside current settings</span>}
          {a.refused && <span className="text-xs text-amber-800">not added: graph is full</span>}
          <button
            ref={(el) => {
              if (el) removeButtons.current.set(addedKey(a), el);
              else removeButtons.current.delete(addedKey(a));
            }}
            type="button"
            onClick={() => remove(i)}
            className={buttonClass}
          >
            Remove <span className="sr-only">{a.partner.name}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}
