/**
 * ExplorePanel — Explore mode body (Feature 115): the neighborhood of the selected
 * entities, rendered through the shared long-lived {@link ConnectionGraph}.
 *
 * Seeds are the current pair (or single entity) as a union (FR-009). A changed or failed
 * request never discards the view already on screen (FR-022): the hook keeps previous data
 * and the error banner is non-blocking.
 */

import { useEffect, useId, useMemo, useRef, useState } from "react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../api/graph";
import type {
  EdgeLayer,
  GraphSubgraph,
  ProximityLayerSummary,
  ProximityPartner,
  ProximityRequest,
  SharedPartner,
} from "../../api/graph";
import { useExpansions, useNeighborhood } from "../../hooks/useNeighborhood";
import { useProximityPairs } from "../../hooks/useProximityPartners";
import { ConnectionGraph, SPACING_STEPS, parseSpacing } from "./ConnectionGraph";
import type { SpacingStep } from "./ConnectionGraph";
import { ConnectionTable } from "./ConnectionTable";
import { NodeTypeLegend } from "./NodeTypeLegend";
import { MaximizeOverlay } from "./MaximizeOverlay";
import { EDGE_LAYERS, EdgeLayerControls } from "./EdgeLayerControls";
import { ToggleRow } from "./ToggleRow";
import { SharedPartnerList, buttonClass } from "./SharedPartnerList";
import {
  DEFAULT_CATEGORY_SIZE,
  NO_FILTER,
  buildSubgraphModel,
  computeHiddenIds,
  isOutsideSettings,
  mergeExpansions,
  partnerPinSubgraph,
  sharedPinSubgraph,
  sharedRowOutside,
  withoutHidden,
} from "./connectionModel";
import type { NodeMark, SharedJudgement } from "./connectionModel";
import { failedDisclosure, pendingSentence, plural } from "./proximityCopy";
import { ProximityLayerControls, videosPhrase } from "./ProximityLayerControls";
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
  /** The visible graph layers other than transcript proximity; the page keeps them in the address. */
  layers: ReadonlySet<EdgeLayer>;
  onLayersChange: (next: ReadonlySet<EdgeLayer>) => void;
  /** Feature 127: show only the partners both seeds share. Offered with exactly two distinct seeds. */
  shared: boolean;
  onSharedChange: (on: boolean) => void;
  /** Feature 128: how the shared view is arranged. The page keeps it in the address. */
  layout: "force" | "band";
  onLayoutChange: (next: "force" | "band") => void;
  /** Feature 129: how far apart the Force layout spreads the graph. The page keeps it in the address. */
  spacing: SpacingStep;
  onSpacingChange: (next: SpacingStep) => void;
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

// Lower-case wording for the empty-state sentence; the legend's LAYER_LABELS are title-case and longer.
const SHARED_LAYER_NAMES: Record<EdgeLayer, string> = {
  verified: "verified relationships",
  category: "shared categories",
  co_occurrence: "co-occurrence",
  proximity: "transcript proximity",
};

const SPACING_HELP = "Spreads the graph out or pulls it together. Applies to the Force layout.";
const LAYOUT_HELP = "Band lines the shared partners up in columns, in the order of the list.";
const BAND_SUMMARY = " Arranged in columns, in the order of the Shared partners list.";
const SHARED_HELP =
  "Shows the two seeds and only the entities, categories and Wikidata items connected to both, on the layers that are on.";
const SHARED_ORDER = "Ordered by the weaker of the two transcript connections, then by relationship kind.";

const pinKey = (pin: Pin) => `${pin.seedEntityId}|${pin.partner.entity_id}`;
const NO_PINS: ReadonlyMap<string, Pin> = new Map();
/** A partner added from the shared list, with its place in the shared order when it was added. */
interface AddedSharedPartner {
  row: SharedPartner;
  rank: number;
}
const NO_SHARED_PINS: ReadonlyMap<string, AddedSharedPartner> = new Map();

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

/**
 * The panel's one persistent live region for the node count (research R11). It is always mounted
 * (a region inserted together with its text is often not spoken by real screen readers) and speaks
 * only when the settled count sentence changes, never because the panel re-rendered. `text` is
 * null while the answer is not settled (loading, or placeholder data from the previous query), and
 * empty when there is nothing to say; neither is spoken. The first settled count of the plain view is
 * a baseline, not an announcement; the first one of the shared view (`speakFirst`) is spoken. The visible sentences are separate and not live.
 */
function CountAnnouncer({ text, speakFirst }: { text: string | null; speakFirst: boolean }) {
  const [announcement, setAnnouncement] = useState("");
  const previous = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (text === null || text === "") return;
    const first = previous.current === undefined;
    previous.current = text;
    if (!first || speakFirst) setAnnouncement(text);
  }, [text]);
  return (
    <p role="status" className="sr-only" data-testid="count-announcement">
      {announcement}
    </p>
  );
}

const countSentence = (n: number) => `${n} ${n === 1 ? "partner" : "partners"} shared by both`;

export function ExplorePanel({
  seeds,
  maxCategorySize,
  enabled = true,
  proximity,
  proximityOn,
  onProximityOnChange,
  onProximityChange,
  layers: pageLayers,
  onLayersChange,
  shared,
  onSharedChange,
  layout,
  onLayoutChange,
  spacing,
  onSpacingChange,
  onShowEvidence,
}: ExplorePanelProps) {
  // Toggling a layer re-queries with the new `edge_types`. The graph is updated in place
  // (incremental mode pins surviving nodes), so the view is not reset (FR-020), and
  // co-occurrence is not fetched until enabled (FR-007).
  const twoSeeds = seeds.length === 2 && seeds[0] !== seeds[1];
  const sharedActive = shared && twoSeeds;
  const layers = useMemo(() => {
    const next = new Set(pageLayers);
    next.delete("proximity");
    if (proximityOn) next.add("proximity");
    return next;
  }, [pageLayers, proximityOn]);
  const edgeTypes = EDGE_LAYERS.filter((l) => layers.has(l));
  const noLayers = edgeTypes.length === 0;
  const queryOptions = {
    edgeTypes,
    maxCategorySize,
    proximity,
    ceiling: NODE_CEILING,
    // An empty `edge_types` means "server default", not "nothing": never send it.
    enabled: enabled && !noLayers,
    shared: sharedActive,
  };
  const {
    subgraph: base,
    isLoading,
    isPlaceholderData,
    failure,
    refetch,
  } = useNeighborhood(seeds, queryOptions);
  // The shared view's settings are the transcript layer's, whether or not it is drawn.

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
  // An expansion is one entity's neighbourhood, never a shared view.
  const expansions = useExpansions(expandedIds, { ...queryOptions, shared: false }, rooms);

  // Added partners belong to the explored entities, so a new set of them drops every one (as it
  // drops expansions); the companion list shut with them.
  interface Added {
    seedKey: string;
    pins: ReadonlyMap<string, Pin>;
    listFor: string | null;
    /** Partners added from the shared list, by node key. */
    sharedPins: ReadonlyMap<string, AddedSharedPartner>;
    sharedListOpen: boolean;
  }
  const emptyAdded = (key: string): Added => ({
    seedKey: key,
    pins: NO_PINS,
    listFor: null,
    sharedPins: NO_SHARED_PINS,
    sharedListOpen: false,
  });
  const [addedState, setAdded] = useState<Added>(emptyAdded(seedKey));
  if (addedState.seedKey !== seedKey) setAdded(emptyAdded(seedKey));
  const added = addedState.seedKey === seedKey ? addedState : emptyAdded(seedKey);
  const pins = added.pins;
  const listFor = added.listFor;
  const sharedPins = added.sharedPins;
  const sharedListOpen = added.sharedListOpen && sharedActive;
  const proximityOnNow = layers.has("proximity");
  const settings = proximity ?? DEFAULT_PROXIMITY_REQUEST;
  const pinList = useMemo(() => [...pins.values()], [pins]);
  // Each added shared partner's transcript sides as the current settings see them (P4): both seeds,
  // whatever it had when added, so turning the layer on later has the answer ready.
  const sharedPinList = useMemo(() => [...sharedPins.values()].map((p) => p.row), [sharedPins]);
  const sharedPinPairs = useMemo(
    () =>
      proximityOnNow && sharedActive
        ? sharedPinList.flatMap((row) => {
            const partnerId = row.node.entity_id;
            return partnerId === null
              ? []
              : [row.to_a, row.to_b].map((c) => ({ a: c.seed_entity_id, b: partnerId }));
          })
        : [],
    [sharedPinList, proximityOnNow, sharedActive],
  );
  // A partner added from one seed's transcript list is "not shared by both" only if the other seed
  // does not connect to it either, so the other seed's pair is read too.
  const otherSeedPairs = useMemo(
    () =>
      proximityOnNow && sharedActive
        ? pinList.flatMap((p) => {
            const other = seeds.find((id) => id !== p.seedEntityId);
            return other === undefined ? [] : [{ a: other, b: p.partner.entity_id }];
          })
        : [],
    [pinList, proximityOnNow, sharedActive, seeds],
  );
  // Each added partner as the current settings see it, read as the evidence panel reads it (P4).
  // One read for every added partner: the single-seed ones, then the shared ones' sides, then the others'.
  const pinPairs = proximityOnNow ? pinList.map((p) => ({ a: p.seedEntityId, b: p.partner.entity_id })) : [];
  const allStatuses = useProximityPairs([...pinPairs, ...sharedPinPairs, ...otherSeedPairs], settings);
  const pairStatuses = useMemo(() => allStatuses.slice(0, pinPairs.length), [allStatuses, pinPairs.length]);
  const sharedPinStatuses = useMemo(
    () => allStatuses.slice(pinPairs.length, pinPairs.length + sharedPinPairs.length),
    [allStatuses, pinPairs.length, sharedPinPairs.length],
  );
  const otherSeedStatuses = useMemo(
    () => allStatuses.slice(pinPairs.length + sharedPinPairs.length),
    [allStatuses, pinPairs.length, sharedPinPairs.length],
  );
  const judgement: SharedJudgement = useMemo(() => {
    const byPair = new Map(sharedPinPairs.map((p, i) => [`${p.a}|${p.b}`, sharedPinStatuses[i]]));
    return {
      layers,
      proximityOn: proximityOnNow,
      statusOf: (seed, partner) => byPair.get(`${seed}|${partner}`),
      seedKeyOf: (seed) => base?.nodes.find((n) => n.node.entity_id === seed)?.node_key ?? `entity:${seed}`,
    };
  }, [layers, proximityOnNow, sharedPinPairs, sharedPinStatuses, base]);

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
    const sharedPinGraphs = sharedActive ? sharedPinList.map((row) => sharedPinSubgraph(row, judgement)) : [];
    const withSharedPins = mergeExpansions(withPins.subgraph, sharedPinGraphs, NODE_CEILING);

    // FR-006a: what the shared view would not have drawn, and why it is drawn. Nothing is marked
    // while the previous request's data is still on screen: it is not this view's answer.
    const marks = new Map<string, NodeMark>();
    if (sharedActive && !isPlaceholderData) {
      const baseKeys = new Set(base.nodes.map((n) => n.node_key));
      const sharedKeys = new Set([...(base.shared_first_page ?? []).map((r) => r.node_key), ...sharedPins.keys()]);
      accepted.forEach((g) => {
        for (const n of g.nodes) if (!baseKeys.has(n.node_key)) marks.set(n.node_key, "added by expansion");
      });
      pinList.forEach((pin, i) => {
        if (!withPins.accepted[i]) return;
        const key = keyOfEntity(pin.partner.entity_id);
        const other = otherSeedStatuses[i];
        // Only when the other seed's pair is read and neither it nor the drawn set connects it.
        if (!baseKeys.has(key) && !marks.has(key) && !sharedKeys.has(key) && other !== undefined && !other.matches) {
          marks.set(key, "not shared by both");
        }
      });
      sharedPinList.forEach((row, i) => {
        if (withSharedPins.accepted[i] && !baseKeys.has(row.node_key) && !marks.has(row.node_key) && sharedRowOutside(row, judgement)) {
          marks.set(row.node_key, "outside current settings");
        }
      });
    }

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
      subgraph: withSharedPins.subgraph,
      marks,
      drawnKeys: new Set(withSharedPins.subgraph.nodes.map((n) => n.node_key)),
      refusedExpansions: expanded.refused,
      atCeiling: expanded.refused > 0 || withSharedPins.subgraph.nodes.length >= NODE_CEILING,
      pinsAccepted: withPins.accepted,
      drawnPairs,
      summaries: [...byEntity.values()],
    };
  }, [base, expansions.results, pinList, pairStatuses, otherSeedStatuses, proximityOnNow, sharedActive, sharedPinList, sharedPins, judgement, isPlaceholderData]);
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
    const next = new Set(pageLayers);
    if (next.has(layer)) next.delete(layer);
    else next.add(layer);
    onLayersChange(next);
  }
  const tableRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<HTMLDivElement>(null);
  const seeAllButtons = useRef(new Map<string, HTMLButtonElement>());
  const listHeadingRef = useRef<HTMLHeadingElement>(null);
  const sharedSeeAllRef = useRef<HTMLButtonElement>(null);
  const [listFocusRequest, setListFocusRequest] = useState(0);
  useEffect(() => {
    if (listFocusRequest > 0) listHeadingRef.current?.focus();
  }, [listFocusRequest]);
  const [addedAnnouncement, setAddedAnnouncement] = useState("");
  // The per-seed transcript list belongs to the full view; the shared view has its own list.
  useEffect(() => {
    if (sharedActive) setAdded((prev) => (prev.listFor === null ? prev : { ...prev, listFor: null }));
  }, [sharedActive]);

  // The control that had focus is gone (its row, its button, its list); keep focus inside the panel.
  function focusSurvivor(preferred?: HTMLElement | null) {
    const firstControl = controlsRef.current?.querySelector<HTMLElement>("input:not([disabled]), button:not([disabled])");
    (preferred ?? firstControl ?? tableRef.current)?.focus();
  }
  const nodeMarks = merge?.marks;
  const model = useMemo(
    () => (subgraph ? buildSubgraphModel(subgraph, nodeMarks) : null),
    [subgraph, nodeMarks],
  );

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

  // The band's order is the server's shared order, from settled data only: while a refetch's
  // placeholder shows, the last settled order stays, so the band does not move until the new data
  // settles.
  const settledBandOrder = useRef<{ pair: string; order: readonly string[] }>({ pair: "", order: [] });
  // The shared data on screen answers this pair (not the previous one's, shown as a placeholder
  // while the new pair loads): the request carries the seeds sorted, like `seedKey`.
  const sharedIsThisPair = Boolean(base?.shared) && [...(base?.shared?.seeds ?? [])].sort().join("|") === seedKey;
  // The whole order (first page, then the partners added from the list, at the place they had in the
  // shared order: not those the first page already holds, nor those the current settings no longer
  // connect to both seeds) is built from settled data only. A placeholder carries no marks, so
  // building from it would re-list an excluded partner and move the band.
  if (!isPlaceholderData && sharedIsThisPair && base?.shared_first_page) {
    const first = base.shared_first_page.map((r) => r.node_key);
    const inFirst = new Set(first);
    const extra = [...sharedPins.values()]
      .filter((p) => !inFirst.has(p.row.node_key) && merge?.marks.get(p.row.node_key) !== "outside current settings")
      .sort((x, y) => x.rank - y.rank || (x.row.node_key < y.row.node_key ? -1 : x.row.node_key > y.row.node_key ? 1 : 0))
      .map((p) => p.row.node_key);
    settledBandOrder.current = { pair: seedKey, order: [...first, ...extra] };
  }
  const bandOrder = settledBandOrder.current.pair === seedKey ? settledBandOrder.current.order : [];
  // Band only describes this pair's shared data on screen, not the control's state while other data shows.
  const bandOn = layout === "band" && sharedIsThisPair;

  const layoutId = useId();
  const layoutHelpId = useId();
  const spacingId = useId();
  const spacingHelpId = useId();
  // Feature 129. Where the layout is Force (the Layout menu's value, not what is drawn) and nothing
  // is drawn yet, it is still here: a change applies to the next layout.
  const spacingControl = (
    <div data-testid="spacing-control">
      <div className="flex flex-col gap-1 text-sm sm:flex-row sm:items-center sm:gap-2">
        <label htmlFor={spacingId} className="text-slate-700">
          Spacing
        </label>
        <select
          id={spacingId}
          aria-describedby={spacingHelpId}
          value={spacing}
          onChange={(e) => onSpacingChange(parseSpacing(e.target.value))}
          className="rounded-md border border-slate-500 px-2 py-1 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600"
        >
          {SPACING_STEPS.map((step) => (
            <option key={step} value={step}>
              {step.charAt(0).toUpperCase() + step.slice(1)}
            </option>
          ))}
        </select>
      </div>
      <p id={spacingHelpId} className="mt-1 text-xs text-slate-600">
        {SPACING_HELP}
      </p>
    </div>
  );
  const sharedGroupOn = twoSeeds && shared;
  const sharedControl = twoSeeds && (
    <div data-testid="shared-control">
      <ToggleRow checked={shared} onChange={() => onSharedChange(!shared)} describedBy="shared-help" className="text-sm">
        Only partners shared by both seeds
      </ToggleRow>
      <p id="shared-help" className="ml-6 text-xs text-slate-600">
        {SHARED_HELP}
      </p>
      {shared && (
        <div className="mt-2 ml-6">
          <div className="flex flex-col gap-1 text-sm sm:flex-row sm:items-center sm:gap-2">
          <label htmlFor={layoutId} className="text-slate-700">
            Layout
          </label>
          <select
            id={layoutId}
            aria-describedby={layoutHelpId}
            value={layout}
            onChange={(e) => onLayoutChange(e.target.value === "band" ? "band" : "force")}
            className="rounded-md border border-slate-500 px-2 py-1 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600"
          >
            <option value="force">Force</option>
            <option value="band">Band</option>
          </select>
          </div>
          <p id={layoutHelpId} className="mt-1 text-xs text-slate-600">
            {LAYOUT_HELP}
          </p>
          {layout === "force" && <div className="mt-2">{spacingControl}</div>}
        </div>
      )}
    </div>
  );
  // Elsewhere it is its own row after the shared-view control (or after the layer controls).
  const spacingRow = !sharedGroupOn && spacingControl;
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
    setAdded((prev) => ({ ...(prev.seedKey === seedKey ? prev : emptyAdded(seedKey)), listFor: entityId }));
  const setPins = (update: (pins: Map<string, Pin>) => void) =>
    setAdded((prev) => {
      const cur = prev.seedKey === seedKey ? prev : emptyAdded(seedKey);
      const next = new Map(cur.pins);
      update(next);
      return { ...cur, pins: next };
    });
  const setSharedPins = (update: (pins: Map<string, AddedSharedPartner>) => void) =>
    setAdded((prev) => {
      const cur = prev.seedKey === seedKey ? prev : emptyAdded(seedKey);
      const next = new Map(cur.sharedPins);
      update(next);
      return { ...cur, sharedPins: next };
    });
  const setSharedListOpen = (open: boolean) =>
    setAdded((prev) => ({ ...(prev.seedKey === seedKey ? prev : emptyAdded(seedKey)), sharedListOpen: open }));

  const sharedSummary = sharedActive ? (base?.shared ?? null) : null;
  const sharedFailed = sharedActive && failure?.kind === "error";
  const categoryLimit = maxCategorySize ?? DEFAULT_CATEGORY_SIZE;
  const emptySentence = sharedSummary
    ? `No partners shared by both under the current settings: ${sharedSummary.layers.map((l) => SHARED_LAYER_NAMES[l]).join(", ")}${
        sharedSummary.layers.includes("proximity")
          ? `; ${settings.window} s; ${videosPhrase(settings.minVideos, settings.maxVideos)}`
          : ""
      }.`
    : "";
  const sharedCountText = sharedSummary
    ? sharedSummary.total === 0
      ? emptySentence
      : sharedSummary.shown < sharedSummary.total
        ? `Showing ${sharedSummary.shown} of ${sharedSummary.total} partners shared by both`
        : countSentence(sharedSummary.total)
    : "";
  // Which seed lost which layer, told apart: a seed outside the exported graph is keyed by its
  // entity id alone; a seed that is not a live entity has no transcript summary.
  const seedName = (id: string) => base?.nodes.find((n) => n.node.entity_id === id)?.node.name ?? "a seed";
  const absentFromGraph = seeds.filter((id) =>
    base?.nodes.some((n) => n.node.entity_id === id && n.node_key.startsWith("entity:")),
  );
  const notLive = seeds.filter((id) => !sharedSummary?.proximity.some((p) => p.entity_id === id));
  const who = (ids: string[]) =>
    ids.length === 0 ? "one of the seeds isn't" : `${ids.map(seedName).join(" and ")} ${ids.length > 1 ? "aren't" : "isn't"}`;
  const unavailableSentence = (() => {
    const lost = sharedSummary?.unavailable_layers ?? [];
    const parts: string[] = [];
    if (lost.some((l) => l !== "proximity")) {
      parts.push(`Verified relationships and shared categories can't be compared: ${who(absentFromGraph)} in the exported graph.`);
    }
    if (lost.includes("proximity")) {
      parts.push(`Transcript proximity can't be compared: ${who(notLive)} a live library entity.`);
    }
    return parts.length > 0 ? parts.join(" ") : null;
  })();

  const countText = sharedSummary
    ? sharedCountText
    : subgraph
    ? subgraph.total_available > subgraph.nodes.length
      ? `Showing ${subgraph.nodes.length} of ${subgraph.total_available} nodes`
      : `Showing all ${subgraph.nodes.length} ${subgraph.nodes.length === 1 ? "node" : "nodes"}`
    : "";
  // Spoken only once settled: a refetch keeps the previous data as a placeholder, and its count is stale.
  const announcedCount = isLoading || isPlaceholderData ? null : sharedFailed ? "Shared partners unavailable." : countText;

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
          {sharedControl}
          {spacingRow}
        </div>
      )}
      <CountAnnouncer text={announcedCount} speakFirst={sharedActive} />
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
      {sharedFailed && (
        // Not an alert: the pair's status region already announces it.
        <p data-testid="shared-unavailable" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          Shared partners unavailable.{" "}
          <button type="button" onClick={refetch} className={buttonClass}>
            Retry
          </button>
        </p>
      )}
      {failure?.kind === "error" && !sharedFailed && (
        <p role="alert" data-testid="explore-error" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          Couldn&apos;t load the neighborhood.{" "}
          <button type="button" onClick={refetch} className="underline">
            Retry
          </button>
        </p>
      )}

      {!noLayers && subgraph && model && (
        <div aria-busy={isPlaceholderData} className="space-y-3">
          {sharedFailed ? null : sharedSummary ? (
            <div className="space-y-1 text-sm text-slate-700" data-testid="shared-notices">
              <p data-testid="shared-count">
                {sharedCountText}{" "}
                {sharedSummary.total > 0 && (
                  <button
                    ref={sharedSeeAllRef}
                    type="button"
                    onClick={() => {
                      setSharedListOpen(true);
                      setListFocusRequest((n) => n + 1);
                    }}
                    className={buttonClass}
                  >
                    See all {sharedSummary.total} <span className="sr-only">shared partners</span>
                  </button>
                )}
                {hiddenNodeCount > 0 && ` (${hiddenNodeCount} hidden by filters)`}
              </p>
              {sharedSummary.total > 0 && (
                <p id="shared-order" data-testid="shared-order">
                  {SHARED_ORDER}
                </p>
              )}
              {unavailableSentence && <p data-testid="shared-unavailable-layers">{unavailableSentence}</p>}
              {layers.has("category") && (
                <p className="text-xs text-slate-600">Categories with more than {categoryLimit} members aren&apos;t compared.</p>
              )}
              {(layers.has("verified") || layers.has("category")) && (
                <p className="text-xs text-slate-600">Verified relationships and categories are as of the last graph export.</p>
              )}
            </div>
          ) : (
            <p className="text-sm text-slate-700" data-testid="explore-count">
              {countText}
              {hiddenNodeCount > 0 && ` (${hiddenNodeCount} hidden by filters)`}
            </p>
          )}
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
          {sharedListOpen && twoSeeds && seeds[0] !== undefined && seeds[1] !== undefined && (
            <SharedPartnerList
              seeds={[seeds[0], seeds[1]]}
              seedNames={[nameOf(seeds[0]), nameOf(seeds[1])]}
              edgeTypes={edgeTypes}
              maxCategorySize={maxCategorySize}
              settings={settings}
              first={base?.shared && base.shared_first_page && !isPlaceholderData ? { summary: base.shared, items: base.shared_first_page } : undefined}
              awaitingFirst={isPlaceholderData}
              describedBy="shared-order"
              addedKeys={new Set(sharedPins.keys())}
              isDrawn={(row) => merge?.drawnKeys.has(row.node_key) === true}
              isOutside={(row) => sharedRowOutside(row, judgement)}
              onAdd={(row, rank) => {
                setSharedPins((next) => void next.set(row.node_key, { row, rank }));
                setAddedAnnouncement(`${row.node.name} added to the graph.`);
              }}
              onRemove={(row) => setSharedPins((next) => void next.delete(row.node_key))}
              onShowEvidence={onShowEvidence}
              headingRef={listHeadingRef}
              onClose={() => {
                focusSurvivor(sharedSeeAllRef.current);
                setSharedListOpen(false);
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
          {base?.shared && (
            <p data-testid="shared-graph-help" className="text-xs text-slate-600">
              Hover or select a line or partner to see its connections. The table below lists every connection.
            </p>
          )}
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
                {sharedControl}
                {spacingRow}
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
              sharedView={Boolean(base?.shared)}
              layout={bandOn ? "band" : "force"}
              spacing={spacing}
              bandOrder={bandOrder}
              {...(twoSeeds && seeds[0] !== undefined && seeds[1] !== undefined
                ? { seedOrder: [seeds[0], seeds[1]] as [string, string] }
                : {})}
              // Two seeds: the arrangement is ordered (swapping the seeds mirrors the picture, so
              // the other order must not restore it) and each state of the shared view is its own.
              // The state is the one of the data on screen, not of the control: while the other
              // state's data still shows, its arrangement is not saved under this key.
              layoutKey={
                twoSeeds
                  ? `explore|${seeds[0]}>${seeds[1]}|${base?.shared ? "shared" : "full"}${bandOn ? "|band" : ""}`
                  : `explore|${seedKey}`
              }
              summary={`Neighborhood graph of ${visibleModel?.nodes.length ?? model.nodes.length} entities and ${visibleModel?.edges.length ?? model.edges.length} relationships. The table below lists the same relationships.${bandOn ? BAND_SUMMARY : ""}`}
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
