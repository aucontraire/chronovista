/**
 * ConnectionGraph — Cytoscape rendering of a connection (Feature 113).
 *
 * Visual channels (FR-025: never colour alone):
 *  - relationship type: line colour AND an on-edge text label
 *  - connection kind: line style — solid (knowledge base), dotted (category),
 *    dashed + curved (co-occurrence overlay, FR-007)
 *  - node role: shape (endpoints = star-like large ellipses with a heavy border,
 *    categories = diamonds sized by the server log-specificity, bridges =
 *    round rectangles)
 *
 * The canvas is a single focusable `role="img"` stop (no key handling, so Tab
 * is never trapped — FR-026); the table is the interactive/accessible view.
 * Cytoscape is imported lazily so it never loads for tests or other pages.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type cytoscape from "cytoscape";
import type { ElementDefinition, Core, Layouts, StylesheetJson } from "cytoscape";
import type { FcoseLayoutOptions } from "cytoscape-fcose";

import { GRAPH_STRUCTURAL_COLORS, entityTypeGraphColor } from "../../constants/entityTypes";
import { getSavedLayout, saveLayout } from "./graphLayoutCache";
import { usePrefersReducedMotion } from "../../hooks/usePrefersReducedMotion";
import {
  MAX_RENDERED_NODES,
  collapseParallelOverlays,
  mergeParallelEdges,
  proximityEdgeLabel,
} from "./connectionModel";
import type { ConnectionModel } from "./connectionModel";

const PALETTE = ["#0369a1", "#0f766e", "#b45309", "#be123c", "#1d4ed8", "#6d28d9", "#15803d"];

/** Stable colour per relationship type (a secondary channel; labels carry the meaning). */
export function edgeColor(edgeType: string): string {
  let hash = 0;
  for (const ch of edgeType) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[hash % PALETTE.length] ?? "#475569";
}

export interface ElementOptions {
  /**
   * The shared view (Feature 127): one edge per node pair, built from the edges not in `hiddenIds`,
   * with its label hidden until the edge or one of its ends is hovered or selected.
   */
  mergeParallel?: boolean;
  hiddenIds?: ReadonlySet<string> | undefined;
}

export function toCytoscapeElements(
  model: ConnectionModel,
  options: ElementOptions = {},
): ElementDefinition[] {
  const nodes: ElementDefinition[] = model.nodes.map((n) => ({
    group: "nodes",
    data: {
      id: n.id,
      label: n.mark ? `${n.name} (${n.mark})` : n.name,
      size: n.size,
      role: n.role,
      ...(n.entityId ? { entityId: n.entityId } : {}),
      // Entities and endpoints are filled by entity type; categories/bridges keep their own look.
      ...(n.role === "entity" || n.role.startsWith("endpoint")
        ? { fill: entityTypeGraphColor(n.label) }
        : {}),
    },
    classes: n.role,
  }));
  // Connect collapses parallel co-occurrence edges; Explore edges (which carry a backend layer)
  // are never merged, so each layer stays an independent edge (FR-023).
  const { mergeParallel = false, hiddenIds } = options;
  const edgeModels = mergeParallel
    ? mergeParallelEdges(
        model.edges.filter(
          (e) => !(hiddenIds?.has(e.id) || hiddenIds?.has(e.source) || hiddenIds?.has(e.target)),
        ),
      )
    : [
        ...collapseParallelOverlays(model.edges.filter((e) => e.layer === undefined)),
        ...model.edges.filter((e) => e.layer !== undefined),
      ];
  const entityIdOf = new Map(model.nodes.map((n) => [n.id, n.entityId]));
  const edges: ElementDefinition[] = edgeModels.map((e) => {
    // A merged edge taps through to the evidence when any member is a proximity edge, whichever won.
    const tapMember = e.parallel?.find((m) => m.proximity !== undefined) ?? (e.proximity ? e : undefined);
    return {
    group: "edges",
    data: {
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.parallel ? e.relationship : e.proximity ? proximityEdgeLabel(e.proximity) : e.relationship,
      color: e.overlay ? "#475569" : edgeColor(e.edgeType),
      ...(e.layer !== undefined ? { layer: e.layer } : {}),
      ...(tapMember
        ? {
            sourceEntityId: entityIdOf.get(tapMember.source),
            targetEntityId: entityIdOf.get(tapMember.target),
          }
        : {}),
    },
    // Layered (Explore) edges are styled by `layer-*` only; Connect edges by their kind.
    classes: [
      e.overlay ? "overlay" : "kb",
      e.layer !== undefined ? `layer-${e.layer}` : e.kind,
      ...(e.proximity?.verdict ? [`verdict-${e.proximity.verdict}`] : []),
      ...(e.proximity?.updating ? ["updating"] : []),
      ...(e.proximity?.outside_settings ? ["outside-settings"] : []),
      ...(mergeParallel ? ["labels-hidden"] : []),
    ].join(" "),
    };
  });
  return [...nodes, ...edges];
}

const STYLE: StylesheetJson = [
  {
    selector: "node",
    style: {
      label: "data(label)",
      width: "data(size)",
      height: "data(size)",
      "font-size": 11,
      "text-wrap": "ellipsis",
      "text-max-width": "90px",
      "text-valign": "bottom",
      "text-margin-y": 4,
      "background-color": "#e2e8f0",
      "border-width": 1.5,
      "border-color": "#1e293b",
      shape: "ellipse",
    },
  },
  { selector: "node[fill]", style: { "background-color": "data(fill)" } },
  { selector: "node.category", style: { shape: "diamond", "background-color": GRAPH_STRUCTURAL_COLORS.category } },
  {
    selector: "node.bridge",
    // Dashed outline: "a reference value, not an entity in your library".
    style: {
      shape: "round-rectangle",
      "background-color": GRAPH_STRUCTURAL_COLORS.bridge,
      "border-style": "dashed",
    },
  },
  {
    selector: "node.endpoint-a, node.endpoint-b",
    style: { "border-width": 4, "font-weight": "bold", "font-size": 12 },
  },
  { selector: "node.endpoint-b", style: { shape: "round-hexagon" } },
  {
    selector: "edge",
    style: {
      label: "data(label)",
      "font-size": 9,
      "line-color": "data(color)",
      "target-arrow-color": "data(color)",
      "target-arrow-shape": "triangle",
      "curve-style": "bezier",
      width: 2,
      "line-style": "solid",
      "text-rotation": "autorotate",
      "text-background-color": "#ffffff",
      "text-background-opacity": 0.85,
      "text-background-padding": "2px",
    },
  },
  // The shared view: a label shows only for what is hovered or selected (see `showLabels`).
  { selector: "edge.labels-hidden", style: { label: "" } },
  { selector: "edge.labels-hidden.show-label", style: { label: "data(label)" } },
  { selector: "edge.shared_category", style: { "line-style": "dotted" } },
  {
    selector: "edge.overlay",
    style: {
      "line-style": "dashed",
      "line-dash-pattern": [8, 5],
      "target-arrow-shape": "none",
      "curve-style": "unbundled-bezier",
      "control-point-distances": [40],
      "control-point-weights": [0.5],
      width: 2.5,
    },
  },
  // Explore trust layers (FR-006): shape of the line, weight and opacity differ, not just colour.
  { selector: "edge.layer-verified", style: { "line-style": "solid", width: 3.5, opacity: 1 } },
  {
    selector: "edge.layer-category",
    style: { "line-style": "dashed", "line-dash-pattern": [6, 4], width: 1.5, opacity: 0.7 },
  },
  {
    selector: "edge.layer-co_occurrence",
    style: {
      "line-style": "dotted",
      "line-color": "#c026d3",
      "target-arrow-color": "#c026d3",
      width: 1,
      opacity: 0.45,
    },
  },
  {
    selector: "edge.layer-proximity",
    style: {
      "line-style": "dashed",
      "line-dash-pattern": [10, 3, 2, 3],
      "line-color": "#0e7490",
      "target-arrow-color": "#0e7490",
      "target-arrow-shape": "none",
      width: 2,
      opacity: 0.85,
    },
  },
  // Pending or failing work: a thinner, sparser dash-dot. Opacity stays at 0.75 or more so the
  // label stays legible, and neither state is dotted (that is the co-occurrence line).
  {
    selector: "edge.layer-proximity.updating",
    style: { "line-dash-pattern": [10, 8, 2, 8], width: 1.5, opacity: 0.75 },
  },
  // An added partner the settings no longer match: long thin dashes, so it reads without colour.
  {
    selector: "edge.layer-proximity.outside-settings",
    style: { "line-style": "dashed", "line-dash-pattern": [14, 6], width: 1, opacity: 0.75 },
  },
  // Selection/hover halo: neutral and thin, so it marks without washing the graph in one colour.
  { selector: ".filtered", style: { display: "none" } },
  {
    selector: ":focus, :selected, :active",
    style: { "overlay-color": "#334155", "overlay-opacity": 0.1, "overlay-padding": 3 },
  },
];

interface ConnectionGraphProps {
  model: ConnectionModel;
  /** DOM id of the table, referenced by the canvas for assistive tech. */
  tableId: string;
  summary: string;
  /**
   * How a model change is applied to the long-lived instance.
   *  - "replace" (default, Connect): the previous elements are swapped for the new model and the
   *    whole layout is recomputed and fitted — the same visual result as before the refactor.
   *  - "incremental" (Explore, FR-020): elements already present keep their positions, only new
   *    elements are added and laid out, and pan/zoom are untouched.
   */
  updateMode?: "replace" | "incremental";
  /** Explore: double-clicking a node that has an entity id asks to expand it in place. */
  onNodeExpand?: (entityId: string) => void;
  /** Explore: tapping a proximity edge asks to open the evidence for its two entities. */
  onEdgeSelect?: ((sourceEntityId: string, targetEntityId: string) => void) | undefined;
  /** Explore maximize (FR-017): fills its (fixed) parent instead of a fixed height. */
  maximized?: boolean;
  /** Bumping this re-fits the view (the "Fit to view" control). */
  fitToken?: number;
  /** Above this many nodes the graph is hidden (default suits Connect; Explore passes its ceiling). */
  maxRenderedNodes?: number;
  /**
   * Ids of nodes/edges hidden by the focus filters. They are hidden in place (display:none), never
   * removed, so positions survive. The table is given the same set (see `withoutHidden`).
   */
  hiddenIds?: ReadonlySet<string>;
  /**
   * Identifies this graph (e.g. the seed pair). When set, the arrangement is remembered across
   * unmounts and restored verbatim if the same graph comes back — no re-layout (see graphLayoutCache).
   */
  layoutKey?: string;
  /**
   * Explore with exactly two seeds (Feature 127): their entity ids in address order. A fresh layout
   * then fixes seed one on the left and seed two on the right and starts every other node from a
   * deterministic position, instead of a randomized one.
   */
  seedOrder?: readonly [string, string] | undefined;
  /**
   * The shared view (Feature 127): parallel edges between a pair are drawn as one and edge labels
   * show only on hover or selection. The table keeps every edge and its label.
   */
  sharedView?: boolean;
  /**
   * Feature 128: "band" places the two seeds and the shared partners by `bandPositions` instead of
   * running the force layout. Honoured only with `sharedView`, `seedOrder` and both seeds drawn;
   * otherwise (and by default) Force, exactly as before.
   */
  layout?: "force" | "band";
  /** Node keys in band order (the shared order the server returns); ignored in Force. */
  bandOrder?: readonly string[];
  /** Feature 129: how far apart the Force layout spreads the graph. Band ignores it. Default Normal. */
  spacing?: SpacingStep;
}

let fcoseRegistered = false;

type Point = { x: number; y: number };

/** A stable value in [0, 1) for a node id (FNV-1a), so the same graph starts the same way. */
function unitHash(text: string): number {
  let h = 2166136261;
  for (const ch of text) {
    h ^= ch.charCodeAt(0);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h / 4294967296;
}

/** Half the distance between the seeds: grows with the node count so dense graphs get room. */
export function seedHalfSpan(nodeCount: number): number {
  return Math.max(400, 60 * Math.sqrt(nodeCount));
}

/**
 * Where a two-seed layout starts each node (research R8). Seeds sit at (-D, 0) and (D, 0); a node
 * linked to both is in a column near the middle, one linked to one seed on that seed's outer side,
 * and the vertical spread is a hash of the node id.
 */
export function twoSeedStartPositions(
  model: ConnectionModel,
  seedKeys: readonly [string, string],
  factor = 1,
): Map<string, Point> {
  const [one, two] = seedKeys;
  const span = seedHalfSpan(model.nodes.length) * factor;
  const linked = new Map<string, Set<string>>();
  for (const e of model.edges) {
    for (const [from, to] of [[e.source, e.target], [e.target, e.source]] as const) {
      if (!linked.has(from)) linked.set(from, new Set());
      linked.get(from)?.add(to);
    }
  }
  const positions = new Map<string, Point>();
  for (const n of model.nodes) {
    const jitter = unitHash(`x:${n.id}`);
    const y = (unitHash(`y:${n.id}`) - 0.5) * span;
    const near = linked.get(n.id);
    const toOne = near?.has(one) === true;
    const toTwo = near?.has(two) === true;
    let x: number;
    if (n.id === one) x = -span;
    else if (n.id === two) x = span;
    else if (toOne && toTwo) x = (jitter - 0.5) * 0.2 * span;
    else if (toOne) x = -span * (1.1 + 0.5 * jitter);
    else if (toTwo) x = span * (1.1 + 0.5 * jitter);
    else x = (jitter - 0.5) * 2 * span;
    positions.set(n.id, { x, y: n.id === one || n.id === two ? 0 : y });
  }
  return positions;
}

/**
 * The Force layout's spacing steps. Normal is ×1, today's layout; edge length and separation scale
 * by the factor f, repulsion by f² (repulsion falls with the square of distance).
 */
export type SpacingStep = "compact" | "normal" | "roomy" | "spacious";
export const SPACING_STEPS: readonly SpacingStep[] = ["compact", "normal", "roomy", "spacious"];

export function spacingFactor(step: SpacingStep): number {
  switch (step) {
    case "compact":
      return 0.7;
    case "normal":
      return 1;
    case "roomy":
      return 1.6;
    case "spacious":
      return 2.5;
  }
}

export function parseSpacing(value: string | null): SpacingStep {
  return SPACING_STEPS.find((step) => step === value) ?? "normal";
}

export const BAND_ROWS = 12;
export const BAND_COLUMN_PITCH = 150;
export const BAND_ROW_PITCH = 96;
export const BAND_SEED_GAP = 240;

/** The keys that take a band slot: drawn, not a seed, first occurrence only, in the given order. */
function bandMembers(
  model: ConnectionModel,
  seedKeys: readonly [string, string],
  bandOrder: readonly string[],
): string[] {
  const drawn = new Set(model.nodes.map((n) => n.id));
  const seen = new Set<string>();
  const members: string[] = [];
  for (const key of bandOrder) {
    if (!drawn.has(key) || key === seedKeys[0] || key === seedKeys[1] || seen.has(key)) continue;
    seen.add(key);
    members.push(key);
  }
  return members;
}

/**
 * Where every drawn node that is neither a seed nor a band member goes: beyond seed one (linked to
 * it only), beyond seed two (linked to it only), or below the band (any other). A node is linked to
 * a seed when any model edge joins them, in either direction. Each zone is ordered by node id.
 */
function outsideZones(
  model: ConnectionModel,
  seedKeys: readonly [string, string],
  members: ReadonlySet<string>,
): { left: string[]; right: string[]; below: string[] } {
  const [one, two] = seedKeys;
  const toOne = new Set<string>();
  const toTwo = new Set<string>();
  for (const e of model.edges) {
    if (e.source === one) toOne.add(e.target);
    if (e.target === one) toOne.add(e.source);
    if (e.source === two) toTwo.add(e.target);
    if (e.target === two) toTwo.add(e.source);
  }
  const left: string[] = [];
  const right: string[] = [];
  const below: string[] = [];
  for (const { id } of model.nodes) {
    if (id === one || id === two || members.has(id)) continue;
    const a = toOne.has(id);
    const b = toTwo.has(id);
    if (a && !b) left.push(id);
    else if (b && !a) right.push(id);
    else below.push(id);
  }
  const byId = (x: string, y: string) => (x < y ? -1 : x > y ? 1 : 0);
  return { left: left.sort(byId), right: right.sort(byId), below: below.sort(byId) };
}

/**
 * The Band arrangement (Feature 128): the shared partners in columns between the two seeds, filled
 * down a column and then across, with every other drawn node outside the band.
 *
 * A member's position depends only on its index (x = column * 150, y = row * 96, from the top), so
 * adding members after it never moves it; the second seed sits one gap after the last column and
 * moves right when a column opens. Both seeds are level with the middle of the first column.
 *
 * `bandOrder` is the shared order the server returns (Feature 127 FR-010: weaker transcript count,
 * then relationship kind, then name, then id); this function applies no ordering of its own to
 * members. Keys that are not drawn, repeats and the seeds take no slot. Pure: no canvas, no
 * randomness, no time.
 */
export function bandPositions(
  model: ConnectionModel,
  seedKeys: readonly [string, string],
  bandOrder: readonly string[],
): Map<string, Point> {
  const [one, two] = seedKeys;
  const drawn = new Set(model.nodes.map((n) => n.id));
  const members = bandMembers(model, seedKeys, bandOrder);
  const isMember = new Set(members);

  const positions = new Map<string, Point>();
  const columnCount = Math.ceil(members.length / BAND_ROWS);
  // The middle of the first column: where the seeds and the side zones are centred.
  const middle = members.length > 0 ? ((Math.min(members.length, BAND_ROWS) - 1) / 2) * BAND_ROW_PITCH : 0;
  let lowest = Number.NEGATIVE_INFINITY;
  members.forEach((id, i) => {
    const y = (i % BAND_ROWS) * BAND_ROW_PITCH;
    lowest = Math.max(lowest, y);
    positions.set(id, { x: Math.floor(i / BAND_ROWS) * BAND_COLUMN_PITCH, y });
  });

  const oneX = -BAND_SEED_GAP;
  const twoX = (members.length > 0 ? (columnCount - 1) * BAND_COLUMN_PITCH : 0) + BAND_SEED_GAP;
  if (drawn.has(one)) positions.set(one, { x: oneX, y: middle });
  if (drawn.has(two)) positions.set(two, { x: twoX, y: middle });

  const { left, right, below } = outsideZones(model, seedKeys, isMember);

  const sideColumns = (ids: string[], seedX: number, direction: -1 | 1) => {
    ids.forEach((id, i) => {
      const column = Math.floor(i / BAND_ROWS);
      const inColumn = Math.min(BAND_ROWS, ids.length - column * BAND_ROWS);
      const y = middle + ((i % BAND_ROWS) - (inColumn - 1) / 2) * BAND_ROW_PITCH;
      lowest = Math.max(lowest, y);
      positions.set(id, { x: seedX + direction * (column + 1) * BAND_COLUMN_PITCH, y });
    });
  };
  sideColumns(left, oneX, -1);
  sideColumns(right, twoX, 1);

  const firstRowY = (Number.isFinite(lowest) ? lowest : middle) + BAND_ROW_PITCH;
  const centreX = members.length > 0 ? ((columnCount - 1) * BAND_COLUMN_PITCH) / 2 : 0;
  below.forEach((id, i) => {
    const row = Math.floor(i / BAND_ROWS);
    const inRow = Math.min(BAND_ROWS, below.length - row * BAND_ROWS);
    positions.set(id, {
      x: centreX + ((i % BAND_ROWS) - (inRow - 1) / 2) * BAND_COLUMN_PITCH,
      y: firstRowY + row * BAND_ROW_PITCH,
    });
  });
  return positions;
}

/**
 * What the band is made of, as two strings: `order` is the keys that take a slot, in sequence;
 * `zones` is which outside node is in which zone. Equal shapes mean nothing in the band or around
 * it needs placing again; a remembered band is restored only when its shape equals the current one.
 */
function bandShape(
  model: ConnectionModel,
  seedKeys: readonly [string, string],
  bandOrder: readonly string[],
): { order: string; zones: string } {
  const members = bandMembers(model, seedKeys, bandOrder);
  const { left, right, below } = outsideZones(model, seedKeys, new Set(members));
  return {
    order: members.join("\n"),
    zones: [`L:${left.join("\n")}`, `R:${right.join("\n")}`, `B:${below.join("\n")}`].join("|"),
  };
}

// Co-occurrence overlay edges are drawn but excluded from layout, so they do not
// pull the two poles together and imply a knowledge-base proximity.
export function layoutOptionsFor(
  animate: boolean,
  initial: boolean,
  pinned: { nodeId: string; position: { x: number; y: number } }[],
  extra: {
    /** A fresh two-seed layout: starts from the given positions and keeps the seeds where they are. */
    seeds?: { nodeId: string; position: { x: number; y: number } }[];
    /** The spacing step's factor (default 1, today's layout). */
    factor?: number;
    /** Re-space what is drawn: fresh-layout settings (fit, seeds pinned), but start from the current positions. */
    respace?: boolean;
  } = {},
): cytoscape.LayoutOptions {
  const { seeds, factor = 1, respace = false } = extra;
  const options: FcoseLayoutOptions = {
    name: "fcose",
    // Reduced motion: settle immediately, no animation (FR-027).
    animate,
    animationDuration: 400,
    // Only a from-scratch layout may randomize; an incremental one must not move what is placed,
    // and a two-seed one starts from its own deterministic positions.
    randomize: initial && seeds === undefined && !respace,
    fit: initial,
    padding: 40,
    // Keep endpoints (and any pair with no KB edges between them) clearly apart.
    nodeRepulsion: () => 12000 * factor * factor,
    idealEdgeLength: () => 140 * factor,
    nodeSeparation: 120 * factor,
    numIter: 3000,
    ...(initial ? (seeds ? { fixedNodeConstraint: seeds } : {}) : { fixedNodeConstraint: pinned }),
  };
  // @types/cytoscape-fcose is incompatible with exactOptionalPropertyTypes.
  return options as unknown as cytoscape.LayoutOptions;
}

/**
 * The key an arrangement is remembered under: the view's key at Normal and in Band (Band ignores
 * spacing), the key plus the step otherwise, so each step keeps its own picture.
 */
function memoryKeyOf(base: string | undefined, step: SpacingStep, bandDrawn: boolean): string | undefined {
  if (!base) return undefined;
  return step === "normal" || bandDrawn ? base : `${base}|spacing=${step}`;
}

/** Move every node away from (ratio > 1) or toward (ratio < 1) the centre of the box around all of them. */
function scaleNodesAbout(nodes: cytoscape.NodeSingular[], ratio: number): void {
  if (nodes.length === 0) return;
  const xs = nodes.map((n) => n.position().x);
  const ys = nodes.map((n) => n.position().y);
  const centre = { x: (Math.min(...xs) + Math.max(...xs)) / 2, y: (Math.min(...ys) + Math.max(...ys)) / 2 };
  for (const n of nodes) {
    const at = n.position();
    n.position({ x: centre.x + (at.x - centre.x) * ratio, y: centre.y + (at.y - centre.y) * ratio });
  }
}

/** The two seeds where they are now, found by their entity ids; none when this is not a two-seed view. */
function seedPinsOf(
  nodes: cytoscape.NodeSingular[],
  order: readonly [string, string] | undefined,
): { nodeId: string; position: Point }[] | undefined {
  if (!order) return undefined;
  const pins = nodes
    .filter((n) => n.data("entityId") === order[0] || n.data("entityId") === order[1])
    .map((n) => ({ nodeId: n.id(), position: { ...n.position() } }));
  return pins.length === 2 ? pins : undefined;
}

export function ConnectionGraph({
  model,
  tableId,
  summary,
  updateMode = "replace",
  onNodeExpand,
  onEdgeSelect,
  maximized = false,
  fitToken = 0,
  maxRenderedNodes = MAX_RENDERED_NODES,
  hiddenIds,
  layoutKey,
  seedOrder,
  sharedView = false,
  layout: layoutChoice = "force",
  bandOrder,
  spacing = "normal",
}: ConnectionGraphProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  const layoutRef = useRef<Layouts | null>(null);
  const reducedMotion = usePrefersReducedMotion();
  const reducedMotionRef = useRef(reducedMotion);
  reducedMotionRef.current = reducedMotion;
  // Read through a ref so a new callback identity never rebuilds the instance or its handlers.
  const onNodeExpandRef = useRef(onNodeExpand);
  onNodeExpandRef.current = onNodeExpand;
  const onEdgeSelectRef = useRef(onEdgeSelect);
  onEdgeSelectRef.current = onEdgeSelect;
  const layoutKeyRef = useRef(layoutKey);
  layoutKeyRef.current = layoutKey;
  const spacingRef = useRef(spacing);
  spacingRef.current = spacing;
  const seedOrderRef = useRef(seedOrder);
  seedOrderRef.current = seedOrder;
  const bandOrderRef = useRef(bandOrder);
  bandOrderRef.current = bandOrder;
  const bandOn = layoutChoice === "band" && sharedView;
  // The model effect re-runs when the order changes, even if the drawn nodes did not.
  const bandOrderKey = bandOn ? (bandOrder ?? []).join("\n") : "";
  // The band's order as last placed or restored (`bandShape(...).order`), to tell a changed band from an unchanged one.
  const appliedBandOrderRef = useRef<string | undefined>(undefined);
  // Which outside nodes were placed in which zone: a node's links can move it with no node added.
  const appliedBandZonesRef = useRef<string | undefined>(undefined);
  // What is on screen is a Band (so it is remembered with its order and zones).
  const bandShownRef = useRef(false);
  // Band was asked for but could not be applied (a seed is not drawn): what is on screen is the
  // Force fallback, which must not be remembered as "the band" under the band key.
  const bandUnappliedRef = useRef(false);
  // The layout key the drawn graph was last laid out under: a changed key is a different view.
  const appliedKeyRef = useRef<string | undefined>(undefined);
  // The spacing step of the positions on screen, set by every layout run or restored. A spacing
  // change alone is not a change of view: it re-spaces what is drawn (Feature 129).
  const appliedSpacingRef = useRef<SpacingStep | undefined>(undefined);
  const maximizedRef = useRef(maximized);
  maximizedRef.current = maximized;
  const layoutRunningRef = useRef(false);
  const showLabelsRef = useRef<() => void>(() => undefined);
  const [cyReady, setCyReady] = useState(false);

  // Remember the arrangement (not while a layout is mid-flight: those positions are intermediate).
  const rememberLayout = useCallback((forKey?: string) => {
    const cy = cyRef.current;
    // What is drawn, not what was last asked for: a layout can finish between a render and its effects.
    const key =
      forKey ?? memoryKeyOf(appliedKeyRef.current, appliedSpacingRef.current ?? "normal", bandShownRef.current);
    if (!cy || !key || layoutRunningRef.current || bandUnappliedRef.current || cy.nodes().length === 0) {
      return;
    }
    const positions: Record<string, { x: number; y: number }> = {};
    cy.nodes().forEach((n) => {
      positions[n.id()] = { ...n.position() };
    });
    saveLayout(key, {
      positions,
      // A maximized viewport means nothing in the normal-size canvas; re-fit instead.
      viewport: maximizedRef.current ? null : { pan: { ...cy.pan() }, zoom: cy.zoom() },
      ...(bandShownRef.current && appliedBandOrderRef.current !== undefined && appliedBandZonesRef.current !== undefined
        ? { band: { order: appliedBandOrderRef.current, zones: appliedBandZonesRef.current } }
        : {}),
    });
  }, []);
  // A stop we initiate makes cytoscape emit `layoutstop` (fCoSE and preset have no stop of their
  // own), and the layout key has already moved on by then: remembering from that event would save
  // the old picture under the new key. So a stop of ours remembers nothing.
  const stoppingRef = useRef(false);
  const stopLayout = useCallback(() => {
    stoppingRef.current = true;
    try {
      layoutRef.current?.stop();
    } finally {
      stoppingRef.current = false;
    }
  }, []);
  // Mouse-only affordance (the table carries every full name for assistive tech).
  const [hoverName, setHoverName] = useState<{ name: string; x: number; y: number } | null>(null);
  const tooLarge = model.nodes.length > maxRenderedNodes;

  // Create the single long-lived instance. It is destroyed only on unmount (or when the graph
  // is hidden as too large), never on a data change.
  useEffect(() => {
    const container = containerRef.current;
    if (!container || tooLarge) return;
    let cancelled = false;
    let observer: ResizeObserver | undefined;
    let frame = 0;
    let lastTappedEntityId: string | null = null;
    let onDoubleClick: (() => void) | undefined;

    void (async () => {
      const [{ default: cytoscape }, { default: fcose }] = await Promise.all([
        import("cytoscape"),
        import("cytoscape-fcose"),
      ]);
      if (cancelled) return;
      if (!fcoseRegistered) {
        cytoscape.use(fcose);
        fcoseRegistered = true;
      }
      const cy = cytoscape({
        container,
        elements: [],
        style: STYLE,
        // The page, not the canvas, owns keyboard focus; avoid canvas-level wheel hijack.
        userPanningEnabled: true,
        userZoomingEnabled: true,
        wheelSensitivity: 0.2,
      });
      cyRef.current = cy;
      cy.on("layoutstart", () => {
        layoutRunningRef.current = true;
      });
      cy.on("layoutstop", () => {
        layoutRunningRef.current = false;
        if (!stoppingRef.current) rememberLayout();
      });
      cy.on("mouseover", "node", (evt) => {
        const rect = container.getBoundingClientRect();
        const pos = evt.target.renderedPosition() as { x: number; y: number };
        setHoverName({
          name: String(evt.target.data("label")),
          x: rect.left + pos.x,
          y: rect.top + pos.y,
        });
      });
      cy.on("mouseout", "node", () => setHoverName(null));
      // Shared view: an edge's label shows while it, or either end, is hovered or selected.
      let hoveredId: string | null = null;
      const showLabels = () => {
        cy.edges().forEach((edge) => {
          if (!edge.hasClass("labels-hidden")) return;
          const ends = [String(edge.data("source")), String(edge.data("target"))];
          const lit =
            hoveredId !== null && (hoveredId === edge.id() || ends.includes(hoveredId)) ||
            edge.selected() ||
            ends.some((end) => cy.getElementById(end).selected());
          if (lit) edge.addClass("show-label");
          else edge.removeClass("show-label");
        });
      };
      showLabelsRef.current = showLabels;
      for (const kind of ["node", "edge"] as const) {
        cy.on("mouseover", kind, (evt) => {
          hoveredId = evt.target.id();
          showLabels();
        });
        cy.on("mouseout", kind, () => {
          hoveredId = null;
          showLabels();
        });
        cy.on("select unselect", kind, showLabels);
      }
      // A pan/zoom/drag moves nodes under a stale tooltip.
      cy.on("pan zoom drag", () => setHoverName(null));
      // Cytoscape's own dbltap needs both releases within 250 ms and a still pointer, which a
      // relaxed double-click misses; the browser's dblclick follows the OS setting instead.
      cy.on("tap", (evt) => {
        const entityId: unknown = evt.target.isNode?.() ? evt.target.data("entityId") : null;
        lastTappedEntityId = typeof entityId === "string" ? entityId : null;
      });
      // Only proximity edges carry their entities' ids.
      cy.on("tap", "edge", (evt) => {
        const source: unknown = evt.target.data("sourceEntityId");
        const target: unknown = evt.target.data("targetEntityId");
        if (typeof source === "string" && typeof target === "string") {
          onEdgeSelectRef.current?.(source, target);
        }
      });
      // The canvas caches its pixel size, so a CSS-only resize (maximize, sidebar) leaves it
      // stale. Resize only; never re-run the layout here (FR-020).
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(() => {
          cancelAnimationFrame(frame);
          frame = requestAnimationFrame(() => cy.resize());
        });
        observer.observe(container);
      }
      onDoubleClick = () => {
        const entityId = lastTappedEntityId;
        lastTappedEntityId = null;
        if (entityId !== null) onNodeExpandRef.current?.(entityId);
      };
      container.addEventListener("dblclick", onDoubleClick);
      setCyReady(true);
    })();

    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      observer?.disconnect();
      if (onDoubleClick) container.removeEventListener("dblclick", onDoubleClick);
      // Before stopping anything: stopping fires layoutstop, and a half-run layout is not worth keeping.
      rememberLayout(); // captures any drag / pan / zoom since the last layout
      stopLayout();
      layoutRef.current = null;
      cyRef.current?.destroy();
      cyRef.current = null;
      setHoverName(null);
      setCyReady(false);
    };
  }, [tooLarge, rememberLayout, stopLayout]);

  // Maximize/exit and "Fit to view": the canvas caches its pixel size, so resize explicitly (the
  // ResizeObserver also fires, but a fit before it would use the stale size), then fit. The same
  // instance is reused; nothing is rebuilt. Skips the mount run (the first layout fits itself).
  const sizeKey = `${String(maximized)}|${fitToken}`;
  const lastSizeKey = useRef(sizeKey);
  useEffect(() => {
    if (lastSizeKey.current === sizeKey) return;
    lastSizeKey.current = sizeKey;
    const frame = requestAnimationFrame(() => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.resize();
      cy.fit(undefined, 40);
    });
    return () => cancelAnimationFrame(frame);
  }, [sizeKey]);

  // Only the shared view builds its edges from what is visible; elsewhere filtering is a class.
  const mergeHidden = sharedView ? hiddenIds : undefined;

  // Apply the model to the existing instance.
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !cyReady) return;
    const next = toCytoscapeElements(model, { mergeParallel: sharedView, hiddenIds: mergeHidden });
    const nextIds = new Set(next.map((e) => String(e.data["id"])));

    // With two seeds a changed layout key (the shared control toggled, the seeds swapped) is another
    // arrangement of another set of nodes: lay it out fresh, or restore what was remembered for it.
    const keyChanged =
      seedOrderRef.current !== undefined &&
      appliedKeyRef.current !== undefined &&
      appliedKeyRef.current !== layoutKeyRef.current;
    const incremental = updateMode === "incremental" && cy.elements().length > 0 && !keyChanged;
    const existingIds = new Set<string>();
    if (incremental) {
      cy.elements().forEach((el) => {
        if (nextIds.has(el.id())) existingIds.add(el.id());
      });
    }
    // An id that is already drawn keeps its place but not its stale content: a count, a label or a
    // class can change while the id does not (window change, a correction, any refetch).
    if (incremental) {
      for (const def of next) {
        const id = String(def.data["id"]);
        if (!existingIds.has(id)) continue;
        // An edge's ends are fixed once added; only the content around them may change.
        const { source: _source, target: _target, ...content } = def.data;
        const el = cy.getElementById(id);
        el.data(content);
        // Replacing the classes drops `filtered`; the filter effect below runs on every model change.
        el.classes(def.classes ?? "");
      }
      showLabelsRef.current();
    }
    const stale = incremental ? cy.elements().filter((el) => !nextIds.has(el.id())) : cy.elements();
    const added = next.filter((e) => !existingIds.has(String(e.data["id"])));
    // A re-render can hand us a new model object with identical content. That must not interrupt a
    // layout already in flight: stopping it mid-way freezes nodes at an intermediate (collapsed,
    // line-like) stage, and nothing would restart it.
    // Band, already on screen (Feature 128, US4): the seeds as the band reads them, and whether its
    // membership or sequence changed since it was last placed.
    const resolveSeeds = (): [string, string] | null => {
      const order = seedOrderRef.current;
      if (!order) return null;
      const keyOf = (entityId: string) =>
        next.find((d) => d.group === "nodes" && d.data["entityId"] === entityId)?.data["id"];
      const one = keyOf(order[0]);
      const two = keyOf(order[1]);
      return typeof one === "string" && typeof two === "string" && one !== two ? [one, two] : null;
    };
    const liveBandSeeds = bandOn && incremental ? resolveSeeds() : null;
    const liveShape = liveBandSeeds ? bandShape(model, liveBandSeeds, bandOrderRef.current ?? []) : null;
    const bandOrderChanged = liveShape !== null && liveShape.order !== appliedBandOrderRef.current;
    const bandZonesChanged = liveShape !== null && liveShape.zones !== appliedBandZonesRef.current;
    if (added.length === 0 && stale.length === 0 && !bandOrderChanged && !bandZonesChanged) return;
    // Nodes (not only edges) coming or going.
    const nodesChanged =
      added.some((d) => d.group === "nodes") || cy.nodes().toArray().some((n) => !nextIds.has(n.id()));

    // A layout still running has only intermediate positions: nothing to keep from it.
    const midLayout = layoutRunningRef.current;
    stopLayout();
    layoutRunningRef.current = false;
    // Keep what the owner arranged under the key being left, before its nodes go.
    if (keyChanged && appliedKeyRef.current && !midLayout) {
      rememberLayout(memoryKeyOf(appliedKeyRef.current, appliedSpacingRef.current ?? "normal", bandShownRef.current));
    }
    // Another view starts with a clean slate: the band flag below describes the view being laid out.
    if (appliedKeyRef.current !== layoutKeyRef.current) bandUnappliedRef.current = false;
    appliedKeyRef.current = layoutKeyRef.current;
    stale.remove();
    const bandWork = liveBandSeeds !== null && (bandOrderChanged || bandZonesChanged || nodesChanged);
    if (added.length === 0 && !bandWork) return;
    // Two seeds, fresh: every node starts from a position decided by the graph alone.
    const seedKeys = incremental ? null : resolveSeeds();
    // Band (Feature 128): every node starts at its band position and a preset layout keeps it there.
    if (!incremental) bandUnappliedRef.current = bandOn && !seedKeys;
    const bandSeeds = bandOn ? (incremental ? liveBandSeeds : seedKeys) : null;
    const bandAt =
      bandSeeds && (!incremental || bandWork)
        ? bandPositions(model, bandSeeds, bandOrderRef.current ?? [])
        : null;
    const shape = bandSeeds ? (incremental ? liveShape : bandShape(model, bandSeeds, bandOrderRef.current ?? [])) : null;
    if (!incremental) bandShownRef.current = bandSeeds !== null;
    const factor = spacingFactor(spacingRef.current);
    // New data at another step than the picture on screen (Back/Forward): re-space what is drawn, then add.
    const respaceFrom =
      incremental && bandSeeds === null && appliedSpacingRef.current !== undefined && appliedSpacingRef.current !== spacingRef.current
        ? appliedSpacingRef.current
        : undefined;
    if (respaceFrom !== undefined) scaleNodesAbout(cy.nodes().toArray(), factor / spacingFactor(respaceFrom));
    const starts = bandAt ?? (seedKeys ? twoSeedStartPositions(model, seedKeys, factor) : null);
    cy.add(
      starts
        ? added.map((d) => {
            const at = d.group === "nodes" ? starts.get(String(d.data["id"])) : undefined;
            return at ? { ...d, position: { ...at } } : d;
          })
        : added,
    );
    // A from-scratch layout needs the canvas's real size (it caches it); an incremental one must
    // not touch the view.
    if (!incremental) cy.resize();
    // A merged edge can come back or change with a filter; edges alone move no node.
    if (sharedView && incremental && !bandWork && added.every((d) => d.group === "edges")) return;

    // Same graph coming back (every node has a remembered position): put it back exactly as it
    // was left — a preset layout, no randomized force layout — and skip the fresh layout.
    const savedKey = memoryKeyOf(layoutKeyRef.current, spacingRef.current, bandSeeds !== null);
    const saved = !incremental && savedKey ? getSavedLayout(savedKey) : undefined;
    if (
      saved &&
      added.every((e) => e.group !== "nodes" || saved.positions[String(e.data["id"])] !== undefined) &&
      // A remembered band is only the band while its order and outside zones are what they were.
      (!bandSeeds || (saved.band?.order === shape?.order && saved.band?.zones === shape?.zones))
    ) {
      const restore = cy.elements().layout({
        name: "preset",
        positions: saved.positions,
        animate: false,
        ...(saved.viewport
          ? { fit: false, pan: saved.viewport.pan, zoom: saved.viewport.zoom }
          : { fit: true, padding: 40 }),
      });
      layoutRef.current = restore;
      appliedSpacingRef.current = spacingRef.current;
      // A restored band is the band for the order now in force: a later change is measured from it.
      if (bandAt) {
        appliedBandOrderRef.current = shape?.order;
        appliedBandZonesRef.current = shape?.zones;
      }
      restore.run();
      return;
    }

    if (bandAt) {
      appliedBandOrderRef.current = shape?.order;
      appliedBandZonesRef.current = shape?.zones;
      // A changed band is laid out whole and fitted; an outside-only change moves only the nodes
      // outside it, and the view stays where it is.
      const whole = !incremental || bandOrderChanged;
      // The seeds sit where the band's width puts them, which has not changed.
      const inOrder = new Set([...(bandOrderRef.current ?? []), ...(bandSeeds ?? [])]);
      const band = cy.elements().layout({
        name: "preset",
        positions: Object.fromEntries(whole ? bandAt : [...bandAt].filter(([id]) => !inOrder.has(id))),
        animate: !reducedMotionRef.current,
        animationDuration: 400,
        fit: whole,
        padding: 40,
      });
      layoutRef.current = band;
      appliedSpacingRef.current = spacingRef.current;
      band.run();
      return;
    }

    const hasKbEdge = cy.edges().not(".overlay").length > 0;
    const layoutEles = hasKbEdge ? cy.elements().not(".overlay") : cy.elements();
    const pinned = cy
      .nodes()
      .toArray()
      .filter((n) => existingIds.has(n.id()))
      .map((n) => ({ nodeId: n.id(), position: { ...n.position() } }));
    // A seed without a start position (not expected) falls back to today's layout.
    const seedPins = (() => {
      if (!seedKeys || !starts) return undefined;
      const pins: { nodeId: string; position: Point }[] = [];
      for (const nodeId of seedKeys) {
        const at = starts.get(nodeId);
        if (at === undefined) return undefined;
        pins.push({ nodeId, position: { ...at } });
      }
      return pins;
    })();
    const respacePins = respaceFrom !== undefined ? seedPinsOf(cy.nodes().toArray(), seedOrderRef.current) : undefined;
    const layout = layoutEles.layout(
      respaceFrom !== undefined
        ? layoutOptionsFor(!reducedMotionRef.current, true, [], { ...(respacePins ? { seeds: respacePins } : {}), factor, respace: true })
        : layoutOptionsFor(!reducedMotionRef.current, !incremental, pinned, { ...(seedPins ? { seeds: seedPins } : {}), factor }),
    );
    layoutRef.current = layout;
    appliedSpacingRef.current = spacingRef.current;
    layout.run();
  }, [model, cyReady, updateMode, rememberLayout, stopLayout, sharedView, mergeHidden, bandOn, bandOrderKey, layoutKey]);

  // A change of spacing alone (Feature 129): spread the picture on screen out or pull it together,
  // or bring back what this step remembered. Never a change of view, so the model effect is not involved.
  useEffect(() => {
    const cy = cyRef.current;
    const from = appliedSpacingRef.current;
    // Band ignores spacing, but only a Band that is drawn: a Force fallback follows it.
    if (!cy || !cyReady || from === undefined || from === spacing || bandShownRef.current) return;
    const nodes = cy.nodes().toArray();
    if (nodes.length === 0) return;
    const drawnKey = appliedKeyRef.current;
    // The picture being left is remembered (unless a layout is mid-flight: those positions are intermediate).
    rememberLayout(memoryKeyOf(drawnKey, from, false));
    stopLayout();
    layoutRunningRef.current = false;
    appliedSpacingRef.current = spacing;
    const animate = !reducedMotionRef.current;
    const savedKey = memoryKeyOf(drawnKey, spacing, false);
    const saved = savedKey ? getSavedLayout(savedKey) : undefined;
    if (saved && nodes.every((n) => saved.positions[n.id()] !== undefined)) {
      const restore = cy.elements().layout({
        name: "preset",
        positions: saved.positions,
        animate,
        animationDuration: 400,
        fit: true,
        padding: 40,
      });
      layoutRef.current = restore;
      restore.run();
      return;
    }
    // Every node, hidden ones included, moves about the centre of the box around all of them.
    scaleNodesAbout(nodes, spacingFactor(spacing) / spacingFactor(from));
    const seedPins = seedPinsOf(nodes, seedOrderRef.current);
    const hasKbEdge = cy.edges().not(".overlay").length > 0;
    const layout = (hasKbEdge ? cy.elements().not(".overlay") : cy.elements()).layout(
      layoutOptionsFor(animate, true, [], { ...(seedPins ? { seeds: seedPins } : {}), factor: spacingFactor(spacing), respace: true }),
    );
    layoutRef.current = layout;
    layout.run();
  }, [spacing, cyReady, rememberLayout, stopLayout]);

  // Focus filters: toggle a class, never add/remove, so the arranged layout is untouched.
  useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !cyReady) return;
    cy.elements().forEach((el) => {
      if (hiddenIds?.has(el.id())) el.addClass("filtered");
      else el.removeClass("filtered");
    });
  }, [hiddenIds, model, cyReady]);

  if (tooLarge) {
    return (
      <p
        role="status"
        className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"
        data-testid="graph-too-large"
      >
        Large result ({model.nodes.length} nodes) — the graph is hidden to stay readable.
        Tighten the controls (lower the reach or the category size) or use the table below.
      </p>
    );
  }

  return (
    <>
      <div
        ref={containerRef}
        role="img"
        tabIndex={0}
        aria-label={summary}
        aria-describedby={tableId}
        data-testid="connection-graph"
        className={`w-full border border-slate-200 bg-white focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600 ${
          maximized ? "h-full rounded-none" : "h-[28rem] rounded-lg"
        }`}
      />
      {hoverName && (
        <div
          aria-hidden="true"
          data-testid="node-hover-name"
          style={{ left: hoverName.x, top: hoverName.y }}
          className="pointer-events-none fixed z-[60] max-w-xs -translate-x-1/2 -translate-y-full rounded bg-slate-900 px-2 py-1 text-xs text-white shadow"
        >
          {hoverName.name}
        </div>
      )}
    </>
  );
}
