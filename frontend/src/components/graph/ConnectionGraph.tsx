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
): Map<string, Point> {
  const [one, two] = seedKeys;
  const span = seedHalfSpan(model.nodes.length);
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

// Co-occurrence overlay edges are drawn but excluded from layout, so they do not
// pull the two poles together and imply a knowledge-base proximity.
export function layoutOptionsFor(
  animate: boolean,
  initial: boolean,
  pinned: { nodeId: string; position: { x: number; y: number } }[],
  /** A fresh two-seed layout: starts from the given positions and keeps the seeds where they are. */
  seeds?: { nodeId: string; position: { x: number; y: number } }[],
): cytoscape.LayoutOptions {
  const options: FcoseLayoutOptions = {
    name: "fcose",
    // Reduced motion: settle immediately, no animation (FR-027).
    animate,
    animationDuration: 400,
    // Only a from-scratch layout may randomize; an incremental one must not move what is placed,
    // and a two-seed one starts from its own deterministic positions.
    randomize: initial && seeds === undefined,
    fit: initial,
    padding: 40,
    // Keep endpoints (and any pair with no KB edges between them) clearly apart.
    nodeRepulsion: () => 12000,
    idealEdgeLength: () => 140,
    nodeSeparation: 120,
    numIter: 3000,
    ...(initial ? (seeds ? { fixedNodeConstraint: seeds } : {}) : { fixedNodeConstraint: pinned }),
  };
  // @types/cytoscape-fcose is incompatible with exactOptionalPropertyTypes.
  return options as unknown as cytoscape.LayoutOptions;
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
  const seedOrderRef = useRef(seedOrder);
  seedOrderRef.current = seedOrder;
  // The layout key the drawn graph was last laid out under: a changed key is a different view.
  const appliedKeyRef = useRef<string | undefined>(undefined);
  const maximizedRef = useRef(maximized);
  maximizedRef.current = maximized;
  const layoutRunningRef = useRef(false);
  const showLabelsRef = useRef<() => void>(() => undefined);
  const [cyReady, setCyReady] = useState(false);

  // Remember the arrangement (not while a layout is mid-flight: those positions are intermediate).
  const rememberLayout = useCallback((forKey?: string) => {
    const cy = cyRef.current;
    const key = forKey ?? layoutKeyRef.current;
    if (!cy || !key || layoutRunningRef.current || cy.nodes().length === 0) return;
    const positions: Record<string, { x: number; y: number }> = {};
    cy.nodes().forEach((n) => {
      positions[n.id()] = { ...n.position() };
    });
    saveLayout(key, {
      positions,
      // A maximized viewport means nothing in the normal-size canvas; re-fit instead.
      viewport: maximizedRef.current ? null : { pan: { ...cy.pan() }, zoom: cy.zoom() },
    });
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
        rememberLayout();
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
      layoutRef.current?.stop();
      layoutRef.current = null;
      cyRef.current?.destroy();
      cyRef.current = null;
      setHoverName(null);
      setCyReady(false);
    };
  }, [tooLarge, rememberLayout]);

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
    if (added.length === 0 && stale.length === 0) return;

    layoutRef.current?.stop();
    layoutRunningRef.current = false;
    // Keep what the owner arranged under the key being left, before its nodes go.
    if (keyChanged && appliedKeyRef.current) rememberLayout(appliedKeyRef.current);
    appliedKeyRef.current = layoutKeyRef.current;
    stale.remove();
    if (added.length === 0) return;
    // Two seeds, fresh: every node starts from a position decided by the graph alone.
    const seedKeys = (() => {
      const order = seedOrderRef.current;
      if (incremental || !order) return null;
      const keyOf = (entityId: string) =>
        next.find((d) => d.group === "nodes" && d.data["entityId"] === entityId)?.data["id"];
      const one = keyOf(order[0]);
      const two = keyOf(order[1]);
      return typeof one === "string" && typeof two === "string" && one !== two
        ? ([one, two] as [string, string])
        : null;
    })();
    const starts = seedKeys ? twoSeedStartPositions(model, seedKeys) : null;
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
    if (sharedView && incremental && added.every((d) => d.group === "edges")) return;

    // Same graph coming back (every node has a remembered position): put it back exactly as it
    // was left — a preset layout, no randomized force layout — and skip the fresh layout.
    const saved = !incremental && layoutKeyRef.current ? getSavedLayout(layoutKeyRef.current) : undefined;
    if (
      saved &&
      added.every((e) => e.group !== "nodes" || saved.positions[String(e.data["id"])] !== undefined)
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
      restore.run();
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
    const layout = layoutEles.layout(
      layoutOptionsFor(!reducedMotionRef.current, !incremental, pinned, seedPins),
    );
    layoutRef.current = layout;
    layout.run();
  }, [model, cyReady, updateMode, rememberLayout, sharedView, mergeHidden]);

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
