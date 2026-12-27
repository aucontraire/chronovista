/**
 * Pure GraphConnection -> renderable model transform (Feature 113).
 *
 * The graph (Cytoscape) and the accessible table are BOTH built from the one
 * model returned here, so they cannot disagree about which nodes and edges
 * exist (FR-005). No DOM or Cytoscape dependency, so it is unit-testable.
 *
 * Co-occurrence chains (`kind` starts with `co_occurrence_`) are marked
 * `overlay: true`: they are a separate evidence class (two entities appearing
 * together) from knowledge-base edges and must stay visually distinct (FR-007).
 */

import type {
  ConnectionKind,
  EdgeLayer,
  GraphConnection,
  GraphEdge,
  GraphNode,
  GraphSubgraph,
  PairPassages,
  ProximityEdgeDetail,
  ProximityPairStatus,
  ProximityPartner,
  SharedPartner,
  VerdictCategory,
} from "../../api/graph";
import { VERDICT_BADGES } from "../relationship/RelationshipCandidateRow";
import { plural } from "./proximityCopy";

export type NodeRole = "endpoint-a" | "endpoint-b" | "category" | "bridge" | "entity";

/**
 * Why a drawn node is there when the shared view would not have drawn it (Feature 127, FR-006a).
 * The graph's label and the table both read it.
 */
export type NodeMark = "added by expansion" | "not shared by both" | "outside current settings";

export interface ModelNode {
  id: string;
  name: string;
  label: string;
  role: NodeRole;
  /** Explore only: the entity to navigate/expand by (the id above is the graph wiring key). */
  entityId?: string | null;
  /** Explore, shared view only: a deliberate addition, and why it is not part of the shared set. */
  mark?: NodeMark;
  /** Server specificity, passed through untouched (FR-008). */
  specificity: number | null;
  /** Pixel diameter; category nodes scale with the server's log-specificity. */
  size: number;
}

/**
 * What an Explore edge reads as. Extends the backend Connect kinds with two display-only kinds so
 * the proximity layer and the remaining co-occurrence layer never read as the transcript edge
 * Connect still shows (FR-002).
 */
export type ExploreKind = ConnectionKind | "transcript_proximity" | "co_occurrence_mixed";

export interface ModelEdge {
  id: string;
  source: string;
  target: string;
  edgeType: string;
  /** Human-readable relationship label. */
  relationship: string;
  kind: ExploreKind;
  overlay: boolean;
  /** A human-confirmed reviewed relationship (not an inferred chain) — rendered distinctly. */
  reviewed?: boolean;
  /** Explore only: the backend-assigned trust layer, carried through untouched (FR-024). */
  layer?: EdgeLayer;
  /** Explore only: the proximity layer's per-pair detail, set exactly on proximity edges. */
  proximity?: ProximityEdgeDetail;
  /** Shared view only: the visible edges this one stands for, strongest first (graph-only merge). */
  parallel?: ModelEdge[];
}

export interface ConnectionModel {
  nodes: ModelNode[];
  edges: ModelEdge[];
  endpointAId: string;
  endpointBId: string;
}

/** Above this many nodes the graph is not rendered (FR-024); the table still is. */
export const MAX_RENDERED_NODES = 150;

const ENDPOINT_SIZE = 56;
const DEFAULT_SIZE = 32;
const CATEGORY_MIN = 24;
const CATEGORY_MAX = 64;

/**
 * Category node diameter from the server's log-specificity. The log is already
 * applied server-side, so this is a linear map of that value — never recompute
 * the log client-side.
 */
export function categorySize(specificity: number | null): number {
  if (specificity === null || !Number.isFinite(specificity)) return CATEGORY_MIN;
  return Math.min(CATEGORY_MAX, Math.max(CATEGORY_MIN, CATEGORY_MIN + specificity * 4));
}

export function isOverlayKind(kind: ConnectionKind): boolean {
  return kind.startsWith("co_occurrence_");
}

export function nodeId(node: GraphNode): string {
  return node.entity_id ?? `bridge:${node.label}:${node.name}`;
}

/** "IN_CATEGORY" -> "in category". */
export function relationshipLabel(edgeType: string): string {
  if (edgeType === "CO_OCCURS_TRANSCRIPT") return "mentioned in the same videos";
  return edgeType.replace(/_/g, " ").toLowerCase();
}

export function videoCountLabel(count: number): string {
  return plural(count, "video", "videos");
}

/** "reviewed: coincidence": the non-colour cue for a reviewed pair (FR-006, FR-014). */
export function verdictLabel(verdict: VerdictCategory): string {
  return `reviewed: ${VERDICT_BADGES[verdict]?.label ?? verdict}`;
}

/**
 * Whether a pair's status says the current settings do not match it. A pair with no counted
 * partner whose transcripts are still being recomputed is not a mismatch: nothing is known yet.
 * `panelState` is the evidence panel's own reading of the pair: `null` means it has none yet, and a
 * pair not yet computed there is not a mismatch either; omit it where there is no panel.
 */
export function isOutsideSettings(
  status: ProximityPairStatus | undefined,
  panelState?: PairPassages["state"] | null,
): boolean {
  if (!status || status.matches) return false;
  if (status.partner === null && status.pending_transcripts > 0) return false;
  return panelState !== null && panelState !== "not_computed";
}

/**
 * A proximity edge's canvas label: its video count, then any review verdict, then "outside current
 * settings" and "updating". An added partner whose count is not known shows none.
 */
export function proximityEdgeLabel(detail: ProximityEdgeDetail): string {
  const parts: string[] = [];
  if (!detail.uncounted) {
    parts.push(videoCountLabel(detail.video_count));
    if (detail.verdict) parts.push(verdictLabel(detail.verdict));
  } else if (!detail.outside_settings) {
    parts.push("count loading");
  }
  if (detail.outside_settings) parts.push("outside current settings");
  if (detail.updating) parts.push("updating");
  return parts.join(" · ");
}

export const KIND_LABELS: Record<ExploreKind, string> = {
  asserted: "Knowledge-base path",
  shared_referent: "Shared referent",
  shared_category: "Shared category",
  co_occurrence_transcript: "Mentioned in the same videos",
  co_occurrence_titledesc: "Co-occurrence (titles/descriptions)",
  co_occurrence_tags: "Co-occurrence (tags)",
  co_occurrence_manual: "Co-occurrence (manual)",
  transcript_proximity: "Transcript proximity",
  co_occurrence_mixed: "Co-occurrence (titles, descriptions, tags, manual)",
};

export function buildConnectionModel(connection: GraphConnection): ConnectionModel {
  const endpointAId = nodeId(connection.entity_a);
  const endpointBId = nodeId(connection.entity_b);
  const nodes = new Map<string, ModelNode>();
  const edges = new Map<string, ModelEdge>();

  const addNode = (node: GraphNode): string => {
    const id = nodeId(node);
    const existing = nodes.get(id);
    // Keep the first sighting, but upgrade a missing specificity if a later one has it.
    if (existing) {
      if (existing.specificity === null && node.specificity !== null) {
        existing.specificity = node.specificity;
        if (existing.role === "category") existing.size = categorySize(node.specificity);
      }
      return id;
    }
    let role: NodeRole;
    let size = DEFAULT_SIZE;
    if (id === endpointAId) {
      role = "endpoint-a";
      size = ENDPOINT_SIZE;
    } else if (id === endpointBId) {
      role = "endpoint-b";
      size = ENDPOINT_SIZE;
    } else if (node.label === "Category") {
      role = "category";
      size = categorySize(node.specificity);
    } else if (node.is_bridge) {
      role = "bridge";
    } else {
      role = "entity";
    }
    nodes.set(id, {
      id,
      name: node.name,
      label: node.label,
      role,
      specificity: node.specificity,
      size,
    });
    return id;
  };

  addNode(connection.entity_a);
  addNode(connection.entity_b);

  for (const chain of connection.chains) {
    let previous = endpointAId;
    for (const step of chain.steps) {
      const to = addNode(step.to_node);
      const source = step.forward ? previous : to;
      const target = step.forward ? to : previous;
      const key = `${source}|${target}|${step.edge_type}|${step.kind}`;
      if (!edges.has(key)) {
        edges.set(key, {
          id: `e${edges.size}`,
          source,
          target,
          edgeType: step.edge_type,
          relationship: relationshipLabel(step.edge_type),
          kind: step.kind,
          overlay: isOverlayKind(step.kind),
        });
      }
      previous = to;
    }
  }

  // A reviewed "relationship" verdict is a human-confirmed tie the knowledge base may lack.
  // Synthesize a direct A->B edge so it appears in BOTH the graph and the table (FR-005), and the
  // result reads as CONNECTED rather than "no path" (FR-009) — the human knows what the KB does
  // not. (A "coincidence" verdict is a negative and adds no edge.)
  const verdict = connection.reviewed_verdict;
  if (verdict && verdict.verdict === "relationship") {
    const edgeType = verdict.relation ?? "reviewed_relationship";
    const key = `${endpointAId}|${endpointBId}|${edgeType}|reviewed`;
    if (!edges.has(key)) {
      edges.set(key, {
        id: `e${edges.size}`,
        source: endpointAId,
        target: endpointBId,
        edgeType,
        relationship: `reviewed: ${relationshipLabel(edgeType)}`,
        kind: "asserted",
        overlay: false,
        reviewed: true,
      });
    }
  }

  return {
    nodes: [...nodes.values()],
    edges: [...edges.values()],
    endpointAId,
    endpointBId,
  };
}

/**
 * True when a knowledge-base connection exists: an asserted chain (including a reviewed
 * relationship) or a shared referent. Shared-category and co-occurrence do NOT count — this
 * mirrors the CLI's coverage-gap rule so the coverage view shows alongside such overlays.
 */
export function hasKnowledgeBaseConnection(model: ConnectionModel): boolean {
  return model.edges.some((e) => e.kind === "asserted" || e.kind === "shared_referent");
}

/**
 * Graph-only: collapse parallel co-occurrence edges between the same node pair into one
 * overlay edge labelled "co-occurs" (no channel count — multiplicity must not read as
 * strength). The table keeps every channel; non-co-occurrence edges pass through untouched.
 */
export function collapseParallelOverlays(edges: ModelEdge[]): ModelEdge[] {
  const out: ModelEdge[] = [];
  const seen = new Set<string>();
  for (const e of edges) {
    if (!e.overlay) {
      out.push(e);
      continue;
    }
    const key = [e.source, e.target].sort().join("|");
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ ...e, relationship: "co-occurs" });
  }
  return out;
}

/**
 * Strongest first: verified, then category, then co-occurrence (the backend's `_LAYER_RANK`, which
 * orders the shared partners), then transcript proximity, which that order does not rank.
 */
const MERGE_RANK: Record<EdgeLayer, number> = {
  verified: 0,
  category: 1,
  co_occurrence: 2,
  proximity: 3,
};

function mergeRank(e: ModelEdge): number {
  return e.layer === undefined ? Object.keys(MERGE_RANK).length : MERGE_RANK[e.layer];
}

/**
 * Graph-only (the shared view): every edge between the same two nodes, in either direction, becomes
 * ONE edge. It takes the strongest member's look and ends, its label lists every member's wording
 * in that order, and `parallel` keeps the members (the tap target still needs a proximity one).
 * The table keeps every edge. Callers pass only the visible edges, so a hidden type is left out.
 */
export function mergeParallelEdges(edges: ModelEdge[]): ModelEdge[] {
  const groups = new Map<string, ModelEdge[]>();
  for (const e of edges) {
    const key = [e.source, e.target].sort().join("|");
    const group = groups.get(key);
    if (group) group.push(e);
    else groups.set(key, [e]);
  }
  return [...groups].map(([key, members]) => {
    const ranked = [...members].sort((a, b) => mergeRank(a) - mergeRank(b));
    const winner = ranked[0] as ModelEdge;
    const label = [
      ...new Set(
        ranked
          .map((m) => (m.proximity ? proximityEdgeLabel(m.proximity) : m.relationship))
          .filter((text) => text !== ""),
      ),
    ].join(" · ");
    return { ...winner, id: `pair:${key}`, relationship: label, parallel: ranked };
  });
}

/** Layer-accurate wording for Explore (FR-006); the table and legend both read this. */
export const LAYER_LABELS: Record<EdgeLayer, string> = {
  verified: "Verified relationship (knowledge base)",
  category: "Shared category",
  co_occurrence: "Co-occurrence (titles, descriptions, tags, manual)",
  proximity: "Transcript proximity",
};

/**
 * Explore mode: GraphSubgraph -> the same ConnectionModel Connect uses, so the graph and the
 * table render it through the unchanged Connect code path. Element ids are the server's
 * `node_key` and a content-derived edge key that includes the layer (stable across refetches,
 * and distinct for parallel edges in different layers — FR-023). The backend `layer` is carried
 * through as-is; it is never derived from `edge_type` (FR-024). Styling and wording read
 * `layer`; `kind` below only satisfies the Connect-shaped `ModelEdge` type.
 */
/** Composite edge identity: dedupes merged expansions and keeps parallel layers distinct. */
export function edgeKey(e: GraphEdge): string {
  // A proximity pair is undirected: one edge per pair however an expansion orders its ends.
  if (e.layer === "proximity") {
    return `${[e.source_key, e.target_key].sort().join("|")}|${e.edge_type}|${e.layer}`;
  }
  return `${e.source_key}|${e.target_key}|${e.edge_type}|${e.layer}`;
}

const LAYER_KIND: Record<EdgeLayer, ExploreKind> = {
  verified: "asserted",
  category: "shared_category",
  co_occurrence: "co_occurrence_mixed",
  proximity: "transcript_proximity",
};

export function buildSubgraphModel(
  subgraph: GraphSubgraph,
  marks?: ReadonlyMap<string, NodeMark>,
): ConnectionModel {
  const [seedA, seedB] = subgraph.seeds;
  const isSeed = (seed: string | undefined, key: string, entityId: string | null) =>
    seed !== undefined && (seed === key || seed === entityId);

  const nodes: ModelNode[] = subgraph.nodes.map(({ node_key, node }) => {
    const mark = marks?.get(node_key);
    let role: NodeRole = "entity";
    let size = DEFAULT_SIZE;
    if (isSeed(seedA, node_key, node.entity_id)) {
      role = "endpoint-a";
      size = ENDPOINT_SIZE;
    } else if (isSeed(seedB, node_key, node.entity_id)) {
      role = "endpoint-b";
      size = ENDPOINT_SIZE;
    } else if (node.label === "Category") {
      role = "category";
      size = categorySize(node.specificity);
    } else if (node.is_bridge) {
      role = "bridge";
    }
    return {
      id: node_key,
      name: node.name,
      label: node.label,
      role,
      specificity: node.specificity,
      size,
      entityId: node.entity_id,
      ...(mark !== undefined ? { mark } : {}),
    };
  });

  const edges: ModelEdge[] = subgraph.edges.map((e) => {
    const source = e.forward ? e.source_key : e.target_key;
    const target = e.forward ? e.target_key : e.source_key;
    return {
      id: edgeKey(e),
      source,
      target,
      edgeType: e.edge_type,
      relationship:
        e.layer === "proximity" ? "mentioned close together" : relationshipLabel(e.edge_type),
      kind: LAYER_KIND[e.layer],
      overlay: e.layer === "co_occurrence",
      layer: e.layer,
      ...(e.proximity ? { proximity: e.proximity } : {}),
    };
  });

  const idOf = (role: NodeRole) => nodes.find((n) => n.role === role)?.id ?? "";
  return {
    nodes,
    edges,
    endpointAId: idOf("endpoint-a"),
    endpointBId: idOf("endpoint-b"),
  };
}

export interface MergedNeighborhood {
  subgraph: GraphSubgraph;
  /** Expansions refused because merging them would pass the ceiling (FR-008). */
  refused: number;
  /** Aligned with the inputs: whether each was merged (false when absent or refused). */
  accepted: boolean[];
  /** True when the ceiling is reached or an expansion was refused. */
  atCeiling: boolean;
}

/**
 * Client-side accumulation of expansions into the base neighborhood (FR-020/FR-008). Nodes are
 * deduped by `node_key`, edges by {@link edgeKey}; an edge already present is kept, so a later
 * input never changes what the graph already draws for a pair. An expansion that would take the node count
 * past `ceiling` is refused whole: nothing already shown is ever dropped. `total_available`
 * grows by the nodes added plus each expansion's own unseen remainder.
 */
export function mergeExpansions(
  base: GraphSubgraph,
  expansions: readonly (GraphSubgraph | undefined)[],
  ceiling: number,
): MergedNeighborhood {
  const nodes = new Map(base.nodes.map((n) => [n.node_key, n]));
  const edges = new Map(base.edges.map((e) => [edgeKey(e), e]));
  let total = base.total_available;
  let truncated = base.truncated;
  let refused = 0;
  const accepted = expansions.map(() => false);

  expansions.forEach((exp, i) => {
    if (!exp) return;
    const incoming = exp.nodes.filter((n) => !nodes.has(n.node_key));
    if (nodes.size + incoming.length > ceiling) {
      refused += 1;
      return;
    }
    accepted[i] = true;
    for (const n of incoming) nodes.set(n.node_key, n);
    for (const e of exp.edges) if (!edges.has(edgeKey(e))) edges.set(edgeKey(e), e);
    total += incoming.length + Math.max(0, exp.total_available - exp.nodes.length);
    truncated = truncated || exp.truncated;
  });

  return {
    subgraph: {
      ...base,
      nodes: [...nodes.values()],
      edges: [...edges.values()],
      truncated,
      total_available: Math.max(total, nodes.size),
    },
    refused,
    accepted,
    atCeiling: refused > 0 || nodes.size >= ceiling,
  };
}

/**
 * A partner the user added from the companion list, as a one-node, one-edge expansion of the seed
 * it was listed under, so it merges through {@link mergeExpansions} like any other expansion.
 * `flags` marks an edge whose count is not known, or whose pair the settings no longer match.
 */
export function partnerPinSubgraph(
  seedKey: string,
  partner: ProximityPartner,
  flags: Pick<ProximityEdgeDetail, "uncounted" | "outside_settings"> = {},
): GraphSubgraph {
  return {
    nodes: [
      {
        node_key: partner.node_key,
        node: {
          entity_id: partner.entity_id,
          name: partner.name,
          label: partner.entity_type,
          is_bridge: false,
          kb_degree: null,
          specificity: null,
        },
      },
    ],
    edges: [
      {
        source_key: seedKey,
        target_key: partner.node_key,
        edge_type: "PROXIMITY",
        layer: "proximity",
        forward: true,
        specificity: null,
        proximity: {
          video_count: partner.video_count,
          closest_gap_seconds: partner.closest_gap_seconds,
          verdict: partner.verdict,
          updating: partner.updating,
          ...flags,
        },
      },
    ],
    truncated: false,
    total_available: 1,
    seeds: [],
    at_ceiling: false,
  };
}

/** The category size limit the server applies when none is given. */
export const DEFAULT_CATEGORY_SIZE = 500;

/** What the current view settings say about an added shared partner: the one judgement the graph and the list share. */
export interface SharedJudgement {
  /** The visible layers other than the transcript layer, plus it when it is on. */
  layers: ReadonlySet<EdgeLayer>;
  proximityOn: boolean;
  /** The seed-partner pair as the current settings read it (P4); undefined until known. */
  statusOf: (seedEntityId: string, partnerEntityId: string) => ProximityPairStatus | undefined;
  /** The node key a seed is drawn under. */
  seedKeyOf: (seedEntityId: string) => string;
}

/**
 * One seed's connection to an added shared partner under the current settings: the edges to draw
 * (a layer that is off, or a category over the limit, draws none; the transcript edge is the
 * pair's current one, not the one the partner had when it was added) and whether it still counts
 * as a connection.
 */
export function currentConnection(
  row: SharedPartner,
  side: SharedPartner["to_a"],
  j: SharedJudgement,
): { edges: GraphEdge[]; connected: boolean } {
  // A category connection is NOT re-judged against a lowered category size limit here: the size is
  // only on the server (the log-specificity is never recomputed in the browser). The shared view is
  // re-read when the limit changes, so drawn partners are right; a partner added from the list keeps
  // its category edge until it is removed.
  const edges = side.edges.filter((e) => e.layer !== "proximity" && j.layers.has(e.layer));
  let connected = edges.length > 0;
  const partnerId = row.node.entity_id;
  if (j.proximityOn && partnerId !== null) {
    const status = j.statusOf(side.seed_entity_id, partnerId);
    const stored = side.edges.find((e) => e.layer === "proximity");
    if (status?.partner) {
      const flags = status.matches ? {} : { outside_settings: true };
      const drawn = partnerPinSubgraph(j.seedKeyOf(side.seed_entity_id), { ...status.partner, node_key: row.node_key }, flags);
      edges.push(...drawn.edges);
      connected = connected || status.matches;
    } else if (status === undefined && stored?.proximity) {
      // Not read yet: keep what it had, without a count.
      edges.push({ ...stored, proximity: { ...stored.proximity, uncounted: true } });
      connected = true;
    }
  }
  return { edges, connected };
}

/** True when the current settings no longer connect an added shared partner to both seeds. */
export function sharedRowOutside(row: SharedPartner, j: SharedJudgement): boolean {
  return !(currentConnection(row, row.to_a, j).connected && currentConnection(row, row.to_b, j).connected);
}

/**
 * A shared partner the user added from the shared list, as a one-node expansion carrying its
 * edges to both seeds as the current settings see them, so it merges through
 * {@link mergeExpansions} like any other.
 */
export function sharedPinSubgraph(row: SharedPartner, j: SharedJudgement): GraphSubgraph {
  return {
    nodes: [{ node_key: row.node_key, node: row.node }],
    edges: [...currentConnection(row, row.to_a, j).edges, ...currentConnection(row, row.to_b, j).edges],
    truncated: false,
    total_available: 1,
    seeds: [],
    at_ceiling: false,
  };
}

/** What kind of thing a shared partner is: its entity type, or "Category" / "Wikidata item". */
export function partnerTypeLabel(node: SharedPartner["node"]): string {
  if (node.label === "Category") return "Category";
  if (node.label === "WikidataItem") return "Wikidata item";
  return node.label || "Entity";
}

// --- Focus filters (node kinds + relationship types) --------------------------------------
// One computation decides what is hidden; the canvas (display:none, positions untouched) and the
// accessible table (a filtered copy of the model) both consume its result, so they cannot
// disagree about what is visible (SC-004).

export interface ModelFilter {
  /** Node kinds to hide: an entity type (lower-case label) or "category" / "bridge". */
  hiddenNodeKinds: ReadonlySet<string>;
  /** Relationship types (`ModelEdge.edgeType`) to hide. */
  hiddenRelationships: ReadonlySet<string>;
}

export const NO_FILTER: ModelFilter = {
  hiddenNodeKinds: new Set(),
  hiddenRelationships: new Set(),
};

/** The legend/filter key of a node: its structural kind, else its entity type. */
export function nodeKind(node: ModelNode): string {
  if (node.role === "category") return "category";
  if (node.role === "bridge") return "bridge";
  return node.label.toLowerCase();
}

export function isEndpoint(node: ModelNode): boolean {
  return node.role === "endpoint-a" || node.role === "endpoint-b";
}

/**
 * Ids of the nodes and edges to hide. Endpoints are never hidden; an edge is hidden when its
 * relationship type is hidden or either end is hidden (it cannot be drawn without its node).
 */
export function computeHiddenIds(model: ConnectionModel, filter: ModelFilter): ReadonlySet<string> {
  const hidden = new Set<string>();
  for (const n of model.nodes) {
    if (!isEndpoint(n) && filter.hiddenNodeKinds.has(nodeKind(n))) hidden.add(n.id);
  }
  for (const e of model.edges) {
    if (
      filter.hiddenRelationships.has(e.edgeType) ||
      hidden.has(e.source) ||
      hidden.has(e.target)
    ) {
      hidden.add(e.id);
    }
  }
  return hidden;
}

/** The model as the table must show it: the same elements the canvas leaves visible. */
export function withoutHidden(model: ConnectionModel, hidden: ReadonlySet<string>): ConnectionModel {
  if (hidden.size === 0) return model;
  return {
    ...model,
    nodes: model.nodes.filter((n) => !hidden.has(n.id)),
    edges: model.edges.filter((e) => !hidden.has(e.id)),
  };
}
