/**
 * ExplorePanel — Explore mode body (Feature 115): the neighborhood of the selected
 * entities, rendered through the shared long-lived {@link ConnectionGraph}.
 *
 * Seeds are the current pair (or single entity) as a union (FR-009). A changed or failed
 * request never discards the view already on screen (FR-022): the hook keeps previous data
 * and the error banner is non-blocking.
 */

import { useEffect, useMemo, useRef, useState } from "react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../api/graph";
import type {
  EdgeLayer,
  GraphSubgraph,
  ProximityLayerSummary,
  ProximityPartner,
  ProximityRequest,
} from "../../api/graph";
import { useExpansions, useNeighborhood } from "../../hooks/useNeighborhood";
import { useProximityPairs } from "../../hooks/useProximityPartners";
import { ConnectionGraph } from "./ConnectionGraph";
import { ConnectionTable } from "./ConnectionTable";
import { NodeTypeLegend } from "./NodeTypeLegend";
import { MaximizeOverlay } from "./MaximizeOverlay";
import { DEFAULT_ENABLED_LAYERS, EDGE_LAYERS, EdgeLayerControls } from "./EdgeLayerControls";
import {
  NO_FILTER,
  buildSubgraphModel,
  computeHiddenIds,
  isOutsideSettings,
  mergeExpansions,
  partnerPinSubgraph,
  withoutHidden,
} from "./connectionModel";
import { failedDisclosure, pendingSentence, plural } from "./proximityCopy";
import { ProximityLayerControls } from "./ProximityLayerControls";
import { AddedPartners, ProximityPartnerList } from "./ProximityPartnerList";
import { RelationshipFilter } from "./RelationshipFilter";

const TABLE_ID = "explore-table";
/** FR-008: total node ceiling for accumulated expansion; also sent to the server. */
export const NODE_CEILING = 250;

interface ExplorePanelProps {
  seeds: string[];
  maxCategorySize?: number | undefined;
  /** Skip the request when the graph is known unservable. */
  enabled?: boolean | undefined;
  /** Proximity layer settings; the layer's defaults apply when absent. */
  proximity?: ProximityRequest | undefined;
  /** The page owns the proximity layer's on/off state and settings (they live in the address). */
  proximityOn: boolean;
  onProximityOnChange: (on: boolean) => void;
  onProximityChange: (next: ProximityRequest) => void;
  /**
   * Opens the evidence for a pair of entities (a tapped proximity edge, or a row's button). The
   * owner moves focus to the evidence.
   */
  onShowEvidence?: ((entityAId: string, entityBId: string) => void) | undefined;
}

/** A partner added to the graph from the companion list, under the explored entity it was listed for. */
interface Pin {
  seedEntityId: string;
  partner: ProximityPartner;
}

const pinKey = (pin: Pin) => `${pin.seedEntityId}|${pin.partner.entity_id}`;
const NO_PINS: ReadonlyMap<string, Pin> = new Map();

/** The notice for an explored entity whose proximity layer has no partners to draw; null when it has. */
function proximityStateNotice(summary: ProximityLayerSummary, name: string): string | null {
  const window = summary.settings.window_seconds;
  switch (summary.state) {
    case "not_computed":
      return `Proximity not computed yet for ${name}; this updates automatically.`;
    case "no_transcript":
      return `${name} has no transcript mentions.`;
    case "no_partner_in_window":
      return `No partner mentioned within ${window} s of ${name}.`;
    case "no_match":
      return `${plural(summary.at_window, "partner", "partners")} within ${window} s; none match these settings.`;
    case "partners":
      return null;
  }
}

/**
 * One explored entity's notices. The visible lines carry the running counts and are not live; one
 * polite live region announces only transitions (the state changed, updating started or finished),
 * so a count that ticks never speaks.
 */
function EntityNotices({
  summary: s,
  name,
  prefix,
  registerSeeAll,
  onSeeAll,
}: {
  summary: ProximityLayerSummary;
  name: string;
  prefix: string;
  registerSeeAll: (entityId: string, button: HTMLButtonElement | null) => void;
  onSeeAll: (entityId: string) => void;
}) {
  const updating = s.pending_transcripts > 0;
  const [announcement, setAnnouncement] = useState("");
  const previous = useRef({ state: s.state, updating });
  useEffect(() => {
    const was = previous.current;
    previous.current = { state: s.state, updating };
    if (was.state !== s.state) {
      setAnnouncement(
        s.state === "partners"
          ? `${name} has transcript partners to draw.`
          : s.state === "no_match"
            ? `No transcript partners of ${name} match these settings.`
            : (proximityStateNotice(s, name) ?? ""),
      );
    } else if (!was.updating && updating) {
      setAnnouncement(`Updating the transcript partners of ${name}.`);
    } else if (was.updating && !updating) {
      setAnnouncement(`Finished updating the transcript partners of ${name}.`);
    }
  }, [s.state, updating, name]);

  const state = proximityStateNotice(s, name);
  return (
    <>
      <p role="status" className="sr-only" data-testid="proximity-announcement">
        {announcement}
      </p>
      {state && (
        <p className="text-sm text-slate-700" data-testid="proximity-notice-state">
          {s.state === "no_match" ? `${prefix}${state}` : state}
        </p>
      )}
      {s.state === "partners" && s.shown < s.matched && (
        <p className="text-sm text-slate-700" data-testid="proximity-notice-truncated">
          Transcript partners: showing {s.shown} of {s.matched} for {name}{" "}
          <button
            ref={(el) => registerSeeAll(s.entity_id, el)}
            type="button"
            onClick={() => onSeeAll(s.entity_id)}
            className="text-indigo-700 hover:underline"
          >
            See all <span className="sr-only">transcript partners of {name}</span>
          </button>
        </p>
      )}
      {updating && s.state !== "not_computed" && (
        <p className="text-sm text-slate-700" data-testid="proximity-notice-pending">
          {prefix}
          {pendingSentence(s.pending_transcripts)}
        </p>
      )}
      {s.failed_transcripts > 0 && (
        <p className="text-sm text-slate-700" data-testid="proximity-notice-failed">
          {prefix}
          {failedDisclosure(s.failed_transcripts)}.
        </p>
      )}
    </>
  );
}

export function ExplorePanel({
  seeds,
  maxCategorySize,
  enabled = true,
  proximity,
  proximityOn,
  onProximityOnChange,
  onProximityChange,
  onShowEvidence,
}: ExplorePanelProps) {
  // Toggling a layer re-queries with the new `edge_types`. The graph is updated in place
  // (incremental mode pins surviving nodes), so the view is not reset (FR-020), and
  // co-occurrence is not fetched until enabled (FR-007).
  const [localLayers, setLayers] = useState<ReadonlySet<EdgeLayer>>(DEFAULT_ENABLED_LAYERS);
  const layers = useMemo(() => {
    const next = new Set(localLayers);
    next.delete("proximity");
    if (proximityOn) next.add("proximity");
    return next;
  }, [localLayers, proximityOn]);
  const edgeTypes = EDGE_LAYERS.filter((l) => layers.has(l));
  const noLayers = edgeTypes.length === 0;
  const queryOptions = {
    edgeTypes,
    maxCategorySize,
    proximity,
    ceiling: NODE_CEILING,
    // An empty `edge_types` means "server default", not "nothing": never send it.
    enabled: enabled && !noLayers,
  };
  const {
    subgraph: base,
    isLoading,
    isPlaceholderData,
    failure,
    refetch,
  } = useNeighborhood(seeds, queryOptions);

  // Expanded entities accumulate client-side, scoped to the current seeds. Each one is a
  // neighborhood query (so it honours the enabled layers) merged into the base view.
  const seedKey = [...seeds].sort().join("|");
  const [expansion, setExpansion] = useState<{
    seedKey: string;
    ids: string[];
    rooms: ReadonlyMap<string, number>;
  }>({ seedKey, ids: [], rooms: new Map() });
  const expandedIds = expansion.seedKey === seedKey ? expansion.ids : [];
  const rooms = expansion.seedKey === seedKey ? expansion.rooms : undefined;
  const expansions = useExpansions(expandedIds, queryOptions, rooms);

  // Added partners belong to the explored entities, so a new set of them drops every one (as it
  // drops expansions); the companion list shut with them.
  const [added, setAdded] = useState<{
    seedKey: string;
    pins: ReadonlyMap<string, Pin>;
    listFor: string | null;
  }>({ seedKey, pins: NO_PINS, listFor: null });
  if (added.seedKey !== seedKey) setAdded({ seedKey, pins: NO_PINS, listFor: null });
  const pins = added.seedKey === seedKey ? added.pins : NO_PINS;
  const listFor = added.seedKey === seedKey ? added.listFor : null;
  const proximityOnNow = layers.has("proximity");
  const settings = proximity ?? DEFAULT_PROXIMITY_REQUEST;
  const pinList = useMemo(() => [...pins.values()], [pins]);
  // Each added partner as the current settings see it, read as the evidence panel reads it (P4).
  const pairStatuses = useProximityPairs(
    proximityOnNow ? pinList.map((p) => ({ a: p.seedEntityId, b: p.partner.entity_id })) : [],
    settings,
  );

  // Expansions merge first; what they were given decides what the graph draws, what the list calls
  // "In graph", which summaries speak and whether the ceiling is reached. Added partners merge
  // after them, so they never change an edge an expansion drew, and a refused one is its own count.
  const merge = useMemo(() => {
    if (!base) return null;
    const expanded = mergeExpansions(base, expansions.results, NODE_CEILING);
    const accepted: GraphSubgraph[] = [base];
    expansions.results.forEach((g, i) => {
      if (g && expanded.accepted[i]) accepted.push(g);
    });
    const keyOfEntity = (entityId: string) => {
      for (const g of accepted) {
        const hit = g.nodes.find((n) => n.node.entity_id === entityId);
        if (hit) return hit.node_key;
      }
      return `entity:${entityId}`;
    };
    const pinGraphs = proximityOnNow
      ? pinList.map((pin, i) => {
          const status = pairStatuses[i];
          const current = status?.partner;
          const partner = current ?? {
            ...pin.partner,
            video_count: 0,
            closest_gap_seconds: 0,
            verdict: null,
            updating: false,
          };
          const outside = isOutsideSettings(status) ? { outside_settings: true } : {};
          const flags = current ? outside : status === undefined ? { uncounted: true } : { uncounted: true, ...outside };
          return partnerPinSubgraph(
            keyOfEntity(pin.seedEntityId),
            { ...partner, node_key: keyOfEntity(pin.partner.entity_id) },
            flags,
          );
        })
      : [];
    const withPins = mergeExpansions(expanded.subgraph, pinGraphs, NODE_CEILING);

    // Pairs the graph draws without any added partner, so the list offers "Add" only for the rest.
    const drawnPairs = new Set<string>();
    const byEntity = new Map<string, ProximityLayerSummary>();
    for (const g of accepted) {
      const entityOf = new Map(g.nodes.map((n) => [n.node_key, n.node.entity_id]));
      for (const e of g.edges) {
        const a = entityOf.get(e.source_key);
        const b = entityOf.get(e.target_key);
        if (e.layer === "proximity" && a && b) {
          drawnPairs.add(`${a}|${b}`);
          drawnPairs.add(`${b}|${a}`);
        }
      }
      // One summary per explored entity: the seeds' from the base view, an expanded entity's from its own.
      for (const s of g.proximity ?? []) if (!byEntity.has(s.entity_id)) byEntity.set(s.entity_id, s);
    }
    return {
      subgraph: withPins.subgraph,
      refusedExpansions: expanded.refused,
      atCeiling: expanded.refused > 0 || withPins.subgraph.nodes.length >= NODE_CEILING,
      pinsAccepted: withPins.accepted,
      drawnPairs,
      summaries: [...byEntity.values()],
    };
  }, [base, expansions.results, pinList, pairStatuses, proximityOnNow]);
  const drawnPairs = merge?.drawnPairs;
  const summaries = merge?.summaries ?? [];
  const subgraph = merge?.subgraph;
  const atCeiling = merge?.atCeiling ?? false;
  const expandedSet = useMemo(() => new Set(expandedIds), [expandedIds]);

  // The single expand handler, shared by canvas double-click and the table's Expand buttons.
  function expandNode(entityId: string) {
    // The room left is captured once per expanded node: its request keeps one key as the graph
    // grows, and the server fills no more than this (it holds the other layers at the cap).
    const room = NODE_CEILING - (subgraph?.nodes.length ?? 0);
    if (atCeiling || expandedSet.has(entityId) || room < 1) return;
    setExpansion({
      seedKey,
      ids: [...expandedIds, entityId],
      rooms: new Map([...(rooms ?? []), [entityId, room]]),
    });
  }

  function toggleLayer(layer: EdgeLayer) {
    if (layer === "proximity") {
      onProximityOnChange(!proximityOn);
      return;
    }
    setLayers((prev) => {
      const next = new Set(prev);
      if (next.has(layer)) next.delete(layer);
      else next.add(layer);
      return next;
    });
  }
  const tableRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<HTMLDivElement>(null);
  const seeAllButtons = useRef(new Map<string, HTMLButtonElement>());
  const listHeadingRef = useRef<HTMLHeadingElement>(null);
  const [listFocusRequest, setListFocusRequest] = useState(0);
  useEffect(() => {
    if (listFocusRequest > 0) listHeadingRef.current?.focus();
  }, [listFocusRequest]);
  const [addedAnnouncement, setAddedAnnouncement] = useState("");

  // The control that had focus is gone (its row, its button, its list); keep focus inside the panel.
  function focusSurvivor(preferred?: HTMLElement | null) {
    const firstControl = controlsRef.current?.querySelector<HTMLElement>("input:not([disabled]), button:not([disabled])");
    (preferred ?? firstControl ?? tableRef.current)?.focus();
  }
  const model = useMemo(() => (subgraph ? buildSubgraphModel(subgraph) : null), [subgraph]);

  // Focus filters. One computation decides what is hidden; the canvas hides exactly those ids in
  // place, and the table is built from the model minus the same ids — one model, two views.
  const [hiddenKinds, setHiddenKinds] = useState<ReadonlySet<string>>(NO_FILTER.hiddenNodeKinds);
  const [hiddenRels, setHiddenRels] = useState<ReadonlySet<string>>(NO_FILTER.hiddenRelationships);
  const hiddenIds = useMemo(
    () =>
      model
        ? computeHiddenIds(model, { hiddenNodeKinds: hiddenKinds, hiddenRelationships: hiddenRels })
        : new Set<string>(),
    [model, hiddenKinds, hiddenRels],
  );
  const visibleModel = useMemo(() => (model ? withoutHidden(model, hiddenIds) : null), [model, hiddenIds]);
  const hiddenNodeCount = model && visibleModel ? model.nodes.length - visibleModel.nodes.length : 0;

  function toggleIn(set: ReadonlySet<string>, key: string): ReadonlySet<string> {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  }
  function setAllRelationships(hide: boolean) {
    setHiddenRels(hide ? new Set((model?.edges ?? []).map((e) => e.edgeType)) : new Set());
  }

  const relationshipFilter = model && (
    <RelationshipFilter
      model={model}
      hidden={hiddenRels}
      onToggle={(edgeType) => setHiddenRels((prev) => toggleIn(prev, edgeType))}
      onSetAll={setAllRelationships}
    />
  );

  // Maximize (FR-017): same graph instance, same cap/ceiling/layers (FR-019); only the size changes.
  const graphVisible = !noLayers && model !== null;
  const [maximized, setMaximized] = useState(false);
  const [fitToken, setFitToken] = useState(0);
  const maximizeButtonRef = useRef<HTMLButtonElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    // The dialog cannot outlive its graph (e.g. the last layer was switched off).
    if (!graphVisible) setMaximized(false);
  }, [graphVisible]);

  function enterMaximize() {
    returnFocusRef.current = maximizeButtonRef.current;
    setMaximized(true);
  }
  function exitMaximize() {
    returnFocusRef.current = maximizeButtonRef.current;
    setMaximized(false);
  }
  function selectEdge(entityAId: string, entityBId: string) {
    // Evidence is page content, so reaching it leaves the dialog without sending focus back to
    // the maximize button.
    if (maximized) {
      returnFocusRef.current = null;
      setMaximized(false);
    }
    onShowEvidence?.(entityAId, entityBId);
  }
  function viewTable() {
    // The table is page content, so reaching it leaves the dialog and lands focus on it.
    returnFocusRef.current = tableRef.current;
    setMaximized(false);
  }

  const proximityControls = layers.has("proximity") && (
    <ProximityLayerControls
      settings={settings}
      maxVideoCount={summaries.reduce((most, s) => Math.max(most, s.max_video_count), 0)}
      onChange={onProximityChange}
    />
  );

  const nameOf = useMemo(() => {
    const names = new Map<string, string>();
    for (const n of subgraph?.nodes ?? []) if (n.node.entity_id) names.set(n.node.entity_id, n.node.name);
    return (entityId: string) => names.get(entityId) ?? "this entity";
  }, [subgraph]);

  // Several explored entities share these notices, so the ones that do not name theirs get a prefix.
  const proximityNotices = layers.has("proximity") && summaries.length > 0 && (
    <div className="space-y-1" data-testid="proximity-notices">
      {summaries.map((s) => {
        const name = nameOf(s.entity_id);
        return (
          <EntityNotices
            key={s.entity_id}
            summary={s}
            name={name}
            prefix={summaries.length > 1 ? `${name}: ` : ""}
            registerSeeAll={(entityId, button) => {
              if (button) seeAllButtons.current.set(entityId, button);
              else seeAllButtons.current.delete(entityId);
            }}
            onSeeAll={(entityId) => {
              setListFor(entityId);
              setListFocusRequest((n) => n + 1);
            }}
          />
        );
      })}
    </div>
  );
  const addedPartners = pinList.map((pin, i) => ({
    ...pin,
    seedName: nameOf(pin.seedEntityId),
    status: pairStatuses[i],
    refused: merge?.pinsAccepted[i] === false,
  }));
  const setListFor = (entityId: string | null) =>
    setAdded((prev) => ({ seedKey, pins: prev.seedKey === seedKey ? prev.pins : NO_PINS, listFor: entityId }));
  const setPins = (update: (pins: Map<string, Pin>) => void) =>
    setAdded((prev) => {
      const next = new Map(prev.seedKey === seedKey ? prev.pins : NO_PINS);
      update(next);
      return { seedKey, pins: next, listFor: prev.seedKey === seedKey ? prev.listFor : null };
    });

  const countText = subgraph
    ? subgraph.total_available > subgraph.nodes.length
      ? `Showing ${subgraph.nodes.length} of ${subgraph.total_available} nodes`
      : `Showing all ${subgraph.nodes.length} ${subgraph.nodes.length === 1 ? "node" : "nodes"}`
    : "";

  if (seeds.length === 0) {
    return (
      <p role="status" className="text-sm text-slate-600" data-testid="explore-pick-prompt">
        Choose an entity to explore its neighborhood.
      </p>
    );
  }

  return (
    <div className="space-y-3" data-testid="explore-panel">
      {/* While maximized the same controls live in the floating toolbar instead (FR-018). */}
      {!maximized && (
        <div ref={controlsRef} className="space-y-3">
          <EdgeLayerControls enabled={layers} onToggle={toggleLayer} />
          {proximityControls}
        </div>
      )}
      <p role="status" className="sr-only" data-testid="added-announcement">
        {addedAnnouncement}
      </p>
      {noLayers && (
        <p role="status" data-testid="explore-no-layers" className="text-sm text-slate-600">
          Turn on at least one edge layer to see the neighborhood.
        </p>
      )}
      {isLoading && (
        <p role="status" className="text-sm text-slate-500" data-testid="explore-loading">
          Loading the neighborhood…
        </p>
      )}

      {isPlaceholderData && (
        <p role="status" className="text-sm text-slate-500" data-testid="explore-updating">
          Updating graph…
        </p>
      )}

      {failure?.kind === "unavailable" && (
        <p role="status" data-testid="explore-unavailable" className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
          The connection graph isn&apos;t available yet.{" "}
          <button type="button" onClick={refetch} className="text-indigo-700 hover:underline">
            Retry
          </button>
        </p>
      )}
      {failure?.kind === "not_in_graph" && (
        <p role="status" data-testid="explore-not-in-graph" className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
          An entity here isn&apos;t in the current graph — it may be newer than the graph, which is
          not the same as having no neighbors.
        </p>
      )}
      {failure?.kind === "error" && (
        <p role="alert" data-testid="explore-error" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          Couldn&apos;t load the neighborhood.{" "}
          <button type="button" onClick={refetch} className="underline">
            Retry
          </button>
        </p>
      )}

      {!noLayers && subgraph && model && (
        <div aria-busy={isPlaceholderData} className="space-y-3">
          <p className="text-sm text-slate-700" data-testid="explore-count">
            {countText}
            {hiddenNodeCount > 0 && ` (${hiddenNodeCount} hidden by filters)`}
          </p>
          {proximityNotices}
          {addedPartners.length > 0 && layers.has("proximity") && (
            <AddedPartners
              added={addedPartners}
              onRemove={(a) => setPins((next) => void next.delete(pinKey(a)))}
              onFocusFallback={(removed) =>
                focusSurvivor(listHeadingRef.current ?? seeAllButtons.current.get(removed.seedEntityId))
              }
            />
          )}
          {listFor && layers.has("proximity") && (
            <ProximityPartnerList
              key={listFor}
              entityId={listFor}
              entityName={nameOf(listFor)}
              settings={settings}
              addedIds={new Set([...pins.values()].filter((p) => p.seedEntityId === listFor).map((p) => p.partner.entity_id))}
              isDrawn={(partner) => drawnPairs?.has(`${listFor}|${partner.entity_id}`) === true}
              onAdd={(partner) => {
                const pin = { seedEntityId: listFor, partner };
                setPins((next) => void next.set(pinKey(pin), pin));
                setAddedAnnouncement(`${partner.name} added to the graph.`);
              }}
              onRemove={(partner) =>
                setPins((next) => void next.delete(pinKey({ seedEntityId: listFor, partner })))
              }
              onShowEvidence={onShowEvidence}
              headingRef={listHeadingRef}
              onClose={() => {
                focusSurvivor(seeAllButtons.current.get(listFor));
                setListFor(null);
              }}
            />
          )}
          {expansions.pending > 0 && (
            <p role="status" className="text-sm text-slate-500" data-testid="explore-expanding">
              Expanding…
            </p>
          )}
          {expansions.failed > 0 && (
            <p role="alert" data-testid="explore-expand-error" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
              Couldn&apos;t expand {expansions.failed === 1 ? "a node" : `${expansions.failed} nodes`}.
              The current view is unchanged.
            </p>
          )}
          {atCeiling && (
            <p role="status" data-testid="explore-ceiling" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Reached the {NODE_CEILING}-node ceiling, so further expansion is unavailable. Nothing
              already shown was removed
              {merge && merge.refusedExpansions > 0 ? `; ${merge.refusedExpansions} expansion${merge.refusedExpansions === 1 ? " was" : "s were"} not added` : ""}.
            </p>
          )}
          <NodeTypeLegend
            model={model}
            hiddenKinds={hiddenKinds}
            onToggleKind={(kind) => setHiddenKinds((prev) => toggleIn(prev, kind))}
          />
          <button
            ref={maximizeButtonRef}
            type="button"
            onClick={enterMaximize}
            className="text-sm text-indigo-700 hover:underline"
          >
            Maximize graph
          </button>
          <MaximizeOverlay
            maximized={maximized}
            onExit={exitMaximize}
            label="Neighborhood graph, maximized"
            returnFocusRef={returnFocusRef}
            toolbar={
              <div
                role="toolbar"
                aria-label="Graph controls"
                className="absolute right-4 top-4 z-10 max-h-[calc(100vh-2rem)] w-80 max-w-[calc(100vw-2rem)] space-y-2 overflow-y-auto rounded-lg border border-slate-300 bg-white/95 p-3 shadow-lg"
              >
                <p className="text-xs text-slate-600" data-testid="maximized-count">
                  {countText}
                </p>
                {/* Actions first: the panel scrolls when many types are listed. */}
                <div className="flex flex-wrap gap-2 text-sm">
                  <button type="button" onClick={() => setFitToken((n) => n + 1)} className="rounded border border-slate-300 px-2 py-1">
                    Fit to view
                  </button>
                  <button type="button" onClick={viewTable} className="rounded border border-slate-300 px-2 py-1">
                    View table
                  </button>
                  <button
                    type="button"
                    onClick={exitMaximize}
                    className="rounded border border-slate-300 px-2 py-1"
                  >
                    Exit full screen
                  </button>
                </div>
                <EdgeLayerControls enabled={layers} onToggle={toggleLayer} />
                {proximityControls}
                <NodeTypeLegend
                  model={model}
                  hiddenKinds={hiddenKinds}
                  onToggleKind={(kind) => setHiddenKinds((prev) => toggleIn(prev, kind))}
                />
                {relationshipFilter}
              </div>
            }
          >
            <ConnectionGraph
              model={model}
              tableId={TABLE_ID}
              updateMode="incremental"
              onNodeExpand={expandNode}
              onEdgeSelect={onShowEvidence && selectEdge}
              maximized={maximized}
              fitToken={fitToken}
              maxRenderedNodes={NODE_CEILING}
              hiddenIds={hiddenIds}
              layoutKey={`explore|${seedKey}`}
              summary={`Neighborhood graph of ${visibleModel?.nodes.length ?? model.nodes.length} entities and ${visibleModel?.edges.length ?? model.edges.length} relationships. The table below lists the same relationships.`}
            />
          </MaximizeOverlay>
          <button
            type="button"
            onClick={() => tableRef.current?.focus()}
            className="text-sm text-indigo-700 hover:underline"
          >
            Skip to table
          </button>
          {/* Rendered in one slot at a time (this one, or the toolbar while maximized); both read
              the same state above, so a toggle in either shows in the other. */}
          {!maximized && relationshipFilter}
          <div id={TABLE_ID}>
            <ConnectionTable
              ref={tableRef}
              model={visibleModel ?? model}
              caption="Relationships in the neighborhood, one row per edge, with its trust layer"
              onExpand={expandNode}
              expandedIds={expandedSet}
              canExpand={!atCeiling}
              onShowEvidence={onShowEvidence}
            />
          </div>
        </div>
      )}
    </div>
  );
}
