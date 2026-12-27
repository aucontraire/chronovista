/**
 * Determinism of the two-seed layout (Feature 127, research R8, CHK033): the REAL fcose, run on a
 * headless Cytoscape twice from the same starting positions, must give the same positions, and the
 * seeds must end up at least half the drawing's width apart. If this ever fails, the fallback is a
 * seeded PRNG in place of Math.random during the run.
 */

import cytoscape from "cytoscape";
import fcose from "cytoscape-fcose";
import { describe, expect, it } from "vitest";

import { layoutOptionsFor, toCytoscapeElements, twoSeedStartPositions } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";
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
  cy.elements().not(".overlay").layout(layoutOptionsFor(false, true, [], seeds)).run();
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
