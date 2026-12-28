/**
 * Determinism of the two-seed layout (Feature 127, research R8, CHK033): the REAL fcose, run on a
 * headless Cytoscape twice from the same starting positions, must give the same positions, and the
 * seeds must end up at least half the drawing's width apart. If this ever fails, the fallback is a
 * seeded PRNG in place of Math.random during the run.
 */

import cytoscape from "cytoscape";
import fcose from "cytoscape-fcose";
import { describe, expect, it } from "vitest";

import {
  SPACING_STEPS,
  layoutOptionsFor,
  parseSpacing,
  spacingFactor,
  toCytoscapeElements,
  twoSeedStartPositions,
} from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { fixtureSubgraph, node, sharedSubgraphFixture } from "./fixtures";
import type { GraphSubgraph } from "../../../api/graph";

cytoscape.use(fcose);

/** Seeds A and B, shared partners linked to both, and one-sided neighbours: a realistic two-seed graph. */
function twoSeedGraph(): GraphSubgraph {
  const shared = sharedSubgraphFixture(12);
  const one = fixtureSubgraph(16);
  // Neighbours n0..n15 hang off seed A (even) or seed B (odd), as the fixture alternates them.
  return {
    ...shared,
    nodes: [...shared.nodes, ...one.nodes.slice(2)],
    edges: [...shared.edges, ...one.edges],
  };
}

function runLayout(): Map<string, { x: number; y: number }> {
  const model = buildSubgraphModel(twoSeedGraph());
  const starts = twoSeedStartPositions(model, ["key-a", "key-b"]);
  const elements = toCytoscapeElements(model).map((d) => {
    const at = d.group === "nodes" ? starts.get(String(d.data["id"])) : undefined;
    return at ? { ...d, position: { ...at } } : d;
  });
  const cy = cytoscape({ headless: true, elements });
  const seeds = ["key-a", "key-b"].map((nodeId) => ({ nodeId, position: { ...starts.get(nodeId)! } }));
  cy.elements().not(".overlay").layout(layoutOptionsFor(false, true, [], { seeds })).run();
  const out = new Map<string, { x: number; y: number }>();
  cy.nodes().forEach((n) => void out.set(n.id(), { ...n.position() }));
  cy.destroy();
  return out;
}

describe("two-seed layout determinism (real fcose, headless)", () => {
  it("gives the same position for every node on two runs of the same graph", () => {
    const first = runLayout();
    const second = runLayout();
    expect(first.size).toBeGreaterThan(20);
    // The layout really ran: it moved nodes off their starting positions.
    const starts = twoSeedStartPositions(buildSubgraphModel(twoSeedGraph()), ["key-a", "key-b"]);
    expect([...first].some(([id, p]) => Math.hypot(p.x - starts.get(id)!.x, p.y - starts.get(id)!.y) > 5)).toBe(true);
    for (const [id, a] of first) {
      const b = second.get(id)!;
      expect(Math.abs(a.x - b.x), `${id} x`).toBeLessThanOrEqual(0.5);
      expect(Math.abs(a.y - b.y), `${id} y`).toBeLessThanOrEqual(0.5);
    }
  });

  it("keeps seed one left of seed two, at least half the drawing's width apart", () => {
    const at = runLayout();
    const xs = [...at.values()].map((p) => p.x);
    const width = Math.max(...xs) - Math.min(...xs);
    const one = at.get("key-a")!;
    const two = at.get("key-b")!;
    expect(one.x).toBeLessThan(two.x);
    expect(two.x - one.x).toBeGreaterThanOrEqual(width / 2);
  });

  it("is unchanged by what Math.random would say", () => {
    const real = Math.random;
    try {
      Math.random = () => 0.123456;
      const a = runLayout();
      Math.random = () => 0.987654;
      const b = runLayout();
      for (const [id, p] of a) {
        expect(Math.abs(p.x - b.get(id)!.x)).toBeLessThanOrEqual(0.5);
        expect(Math.abs(p.y - b.get(id)!.y)).toBeLessThanOrEqual(0.5);
      }
    } finally {
      Math.random = real;
    }
  });
});

describe("spacing", () => {
  const field = (options: object, key: string): unknown => Object.entries(options).find(([k]) => k === key)?.[1];
  /** A force setting as a number, whether the option holds the number or a function returning it. */
  const numberAt = (options: object, key: string): number => {
    const value = field(options, key);
    if (typeof value === "number") return value;
    if (typeof value === "function") {
      const called: unknown = value();
      if (typeof called === "number") return called;
    }
    throw new Error(`${key} is not a number`);
  };
  const optionsAt = (factor?: number) =>
    layoutOptionsFor(false, true, [], factor === undefined ? {} : { factor });

  it("lists the four steps in order, with their factors", () => {
    expect(SPACING_STEPS).toEqual(["compact", "normal", "roomy", "spacious"]);
    expect(SPACING_STEPS.map(spacingFactor)).toEqual([0.7, 1, 1.6, 2.5]);
  });

  it("parses a step exactly and falls back to normal for anything else", () => {
    for (const step of ["compact", "roomy", "spacious"] as const) expect(parseSpacing(step)).toBe(step);
    for (const value of [null, "", "ROOMY", "huge", "normal"]) expect(parseSpacing(value)).toBe("normal");
  });

  it("leaves today's force options unchanged at factor 1, and when the factor is omitted", () => {
    for (const options of [optionsAt(), optionsAt(1)]) {
      expect(numberAt(options, "idealEdgeLength")).toBe(140);
      expect(numberAt(options, "nodeSeparation")).toBe(120);
      expect(numberAt(options, "nodeRepulsion")).toBe(12000);
    }
  });

  it("scales edge length and separation by the factor and repulsion by its square", () => {
    const options = optionsAt(1.5);
    expect(numberAt(options, "idealEdgeLength")).toBe(210);
    expect(numberAt(options, "nodeSeparation")).toBe(180);
    expect(numberAt(options, "nodeRepulsion")).toBe(27000);
    const spacious = optionsAt(2.2);
    expect(numberAt(spacious, "idealEdgeLength")).toBeCloseTo(308, 9);
    expect(numberAt(spacious, "nodeSeparation")).toBeCloseTo(264, 9);
    expect(numberAt(spacious, "nodeRepulsion")).toBeCloseTo(58080, 6);
  });

  it("never scales the iteration count, and never sets gravity (fcose keeps it in module globals)", () => {
    for (const factor of [undefined, ...SPACING_STEPS.map(spacingFactor)]) {
      const options = optionsAt(factor);
      expect(numberAt(options, "numIter")).toBe(3000);
      expect("gravity" in options).toBe(false);
      expect(field(options, "gravity")).toBeUndefined();
    }
  });

  it("a re-space keeps the picture: no randomize, fit, and only the seeds pinned when given", () => {
    const seeds = [{ nodeId: "key-a", position: { x: -1, y: 0 } }];
    expect(layoutOptionsFor(false, true, [], { respace: true, factor: 1.5 })).toMatchObject({
      randomize: false,
      fit: true,
    });
    expect("fixedNodeConstraint" in layoutOptionsFor(false, true, [], { respace: true })).toBe(false);
    expect(layoutOptionsFor(false, true, [], { respace: true, seeds })).toMatchObject({ fixedNodeConstraint: seeds });
  });

  it("starts a two-seed layout from exactly these positions at Normal (golden)", () => {
    const shared = sharedSubgraphFixture(12);
    const one = fixtureSubgraph(16);
    const lone = { node_key: "key-lone", node: node({ entity_id: "lone", name: "Lone", label: "Person" }) };
    const model = buildSubgraphModel({
      ...shared,
      nodes: [...shared.nodes, ...one.nodes.slice(2), lone],
      edges: [...shared.edges, ...one.edges],
    });
    const at = twoSeedStartPositions(model, ["key-a", "key-b"]);
    const golden: [string, number, number][] = [
      ["key-a", -400, 0],
      ["key-b", 400, 0],
      ["key-p0", 22.2566, 34.2732],
      ["key-p5", 23.1941, 29.5856],
      ["key-n0", -486.1309, -159.628],
      ["key-n1", 485.3496, -158.0655],
      ["key-lone", 44.1109, -103.5799],
    ];
    for (const [id, x, y] of golden) {
      expect(at.get(id)!.x, `${id} x`).toBeCloseTo(x, 3);
      expect(at.get(id)!.y, `${id} y`).toBeCloseTo(y, 3);
    }
  });

  it("scales the two-seed start positions by the factor", () => {
    const model = buildSubgraphModel(twoSeedGraph());
    const seeds: [string, string] = ["key-a", "key-b"];
    const base = twoSeedStartPositions(model, seeds);
    expect(twoSeedStartPositions(model, seeds, 1)).toEqual(base);
    const doubled = twoSeedStartPositions(model, seeds, 2);
    expect(doubled.size).toBe(base.size);
    for (const [id, p] of base) {
      expect(doubled.get(id)!.x).toBeCloseTo(p.x * 2, 9);
      expect(doubled.get(id)!.y).toBeCloseTo(p.y * 2, 9);
    }
  });
});
