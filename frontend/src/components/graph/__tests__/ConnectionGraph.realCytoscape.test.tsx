/**
 * The Force <-> Band round trip against the REAL cytoscape and fCoSE (headless), not the fake: the
 * fake can only say what the component asked for, this says what ended up on the canvas. Reduced
 * motion keeps every layout instant.
 */

import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";
import type { Core } from "cytoscape";

import { ConnectionGraph, bandPositions } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { clearSavedLayouts } from "../graphLayoutCache";
import type { GraphSubgraph } from "../../../api/graph";
import type { SpacingStep } from "../ConnectionGraph";
import { A_ID, B_ID, fixtureSubgraph, node, sharedSubgraphFixture } from "./fixtures";

const holder: { cy: Core | null; layouts: string[]; stops: number } = { cy: null, layouts: [], stops: 0 };
vi.mock("cytoscape", async () => {
  const real = (await vi.importActual<{ default: typeof import("cytoscape") }>("cytoscape")).default;
  const headless = ((opts: Record<string, unknown>) => {
    const { container: _container, ...rest } = opts;
    const cy = real({ ...rest, headless: true, styleEnabled: true } as never);
    (cy as unknown as { resize: () => void }).resize = () => undefined;
    cy.on("layoutstart", (e: unknown) => {
      holder.layouts.push(String((e as { layout: { options: { name: string } } }).layout.options.name));
    });
    cy.on("layoutstop", () => void holder.stops++);
    holder.cy = cy;
    return cy;
  }) as unknown as typeof real;
  (headless as unknown as { use: typeof real.use }).use = real.use.bind(real);
  return { default: headless };
});

type Positions = Record<string, { x: number; y: number }>;
const base = { tableId: "t", summary: "s", updateMode: "incremental" as const, sharedView: true };
const order = ["key-p0", "key-p1", "key-p2"];
const model = buildSubgraphModel(sharedSubgraphFixture(3));
const props = (layout: "force" | "band", seeds: [string, string] = [A_ID, B_ID]) => ({
  ...base,
  seedOrder: seeds,
  bandOrder: order,
  layout,
  layoutKey: `${seeds[0] === A_ID ? "k|shared" : "k2|shared"}${layout === "band" ? "|band" : ""}`,
});
const onCanvas = (): Positions => Object.fromEntries(holder.cy!.nodes().map((n) => [n.id(), { ...n.position() }]));
const expected = (seeds: [string, string]): Positions => Object.fromEntries(bandPositions(model, seeds, order));
const sameAs = (a: Positions, b: Positions) =>
  Object.keys(b).every((k) => Math.abs(a[k]!.x - b[k]!.x) < 0.5 && Math.abs(a[k]!.y - b[k]!.y) < 0.5);
const laid = (n: number) => waitFor(() => expect(holder.layouts.length).toBeGreaterThanOrEqual(n));

describe("Force and Band on the real canvas", () => {
  beforeEach(() => {
    clearSavedLayouts();
    holder.layouts.length = 0;
    holder.stops = 0;
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("draws the band, brings Force back as it was, keeps a drag in Band, and mirrors a seed swap", async () => {
    const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
    await laid(1);
    await waitFor(() => expect(holder.cy!.nodes().length).toBe(5));
    await waitFor(() => expect(holder.stops).toBeGreaterThanOrEqual(1));
    const force = onCanvas();

    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await laid(2);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-a", "key-b"]))).toBe(true));

    holder.cy!.getElementById("key-p1").position({ x: 999, y: 777 });
    rerender(<ConnectionGraph model={model} {...props("force")} />);
    // Back in Force the picture is a cache restore of what was left, not a new fCoSE run.
    await waitFor(() => expect(sameAs(onCanvas(), force)).toBe(true));

    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await waitFor(() => expect(onCanvas()["key-p1"]).toEqual({ x: 999, y: 777 }));

    rerender(<ConnectionGraph model={model} {...props("band", [B_ID, A_ID])} />);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-b", "key-a"]))).toBe(true));
    expect(onCanvas()["key-b"]!.x).toBeLessThan(onCanvas()["key-a"]!.x);
  });

  it("switching in the middle of a Force layout still ends on the band", async () => {
    const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
    await laid(1);
    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-a", "key-b"]))).toBe(true));
  });
});

/** A star: seed A and `partners` partners linked to it, and a partner-to-partner edge every fifth partner. */
function starGraph(partners: number): GraphSubgraph {
  const one = fixtureSubgraph(0);
  const nodes = Array.from({ length: partners }, (_, i) => ({
    node_key: `key-n${i}`,
    node: node({ entity_id: `n${i}`, name: `Partner ${i}`, label: "Person" }),
  }));
  const link = (source_key: string, target_key: string) => ({
    source_key, target_key, edge_type: "RELATED_TO", layer: "verified" as const, forward: true, specificity: null,
  });
  const edges = [
    ...nodes.map((n) => link("key-a", n.node_key)),
    ...nodes.filter((_, i) => i % 5 === 0 && i + 1 < partners).map((n, k) => link(n.node_key, `key-n${k * 5 + 1}`)),
  ];
  return { ...one, nodes: [...one.nodes.slice(0, 1), ...nodes], edges, seeds: [A_ID, A_ID] };
}

describe("spacing on the real canvas", () => {
  const measured: string[] = [];
  beforeEach(() => {
    clearSavedLayouts();
    holder.layouts.length = 0;
    holder.stops = 0;
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());
  afterAll(() => console.info(measured.join("\n")));

  const meanEdge = (): number => {
    const lengths = holder.cy!.edges().map((e) => {
      const a = e.source().position();
      const b = e.target().position();
      return Math.hypot(a.x - b.x, a.y - b.y);
    });
    return lengths.reduce((sum, l) => sum + l, 0) / lengths.length;
  };
  /** Share of a fixed sample of node pairs whose left/right order is the same in both pictures. */
  const orderKept = (before: Positions, after: Positions): number => {
    const ids = Object.keys(before);
    let same = 0;
    let total = 0;
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j += 7) {
        const [a, b] = [ids[i]!, ids[j]!];
        total++;
        if (Math.sign(before[a]!.x - before[b]!.x) === Math.sign(after[a]!.x - after[b]!.x)) same++;
      }
    }
    return same / total;
  };
  const stopped = (n: number) => waitFor(() => expect(holder.stops).toBeGreaterThanOrEqual(n), { timeout: 20000 });

  const cases: [number, SpacingStep, (ratio: number) => boolean, string][] = [
    [60, "roomy", (r) => r >= 1.3, ">= 1.3"],
    [60, "spacious", (r) => r >= 1.8, ">= 1.8"],
    [60, "compact", (r) => r <= 0.85, "<= 0.85"],
    [200, "roomy", (r) => r >= 1.3, ">= 1.3"],
    [200, "spacious", (r) => r >= 1.8, ">= 1.8"],
    [200, "compact", (r) => r <= 0.85, "<= 0.85"],
  ];
  it.each(cases)("%i partners, Normal then %s: edge length ratio %s, left/right order kept", async (partners, step, ok, bound) => {
    const model = buildSubgraphModel(starGraph(partners));
    const view = { tableId: "t", summary: "s", updateMode: "incremental" as const, layoutKey: "k", maxRenderedNodes: 500 };
    const { rerender } = render(<ConnectionGraph model={model} {...view} />);
    await stopped(1);
    const normalLength = meanEdge();
    const normal = onCanvas();
    rerender(<ConnectionGraph model={model} {...view} spacing={step} />);
    await stopped(2);
    const ratio = meanEdge() / normalLength;
    const kept = orderKept(normal, onCanvas());
    measured.push(`${partners} partners ${step}: ratio ${ratio.toFixed(2)} (want ${bound}), order kept ${(kept * 100).toFixed(1)}%`);
    expect(ok(ratio), `ratio ${ratio}`).toBe(true);
    expect(kept).toBeGreaterThanOrEqual(0.85);
  }, 30000);

  it("12 partners, Normal then compact: shorter edges, and no two nodes overlap", async () => {
    const model = buildSubgraphModel(starGraph(12));
    const view = { tableId: "t", summary: "s", updateMode: "incremental" as const, layoutKey: "k", maxRenderedNodes: 500 };
    const { rerender } = render(<ConnectionGraph model={model} {...view} />);
    await stopped(1);
    const normalLength = meanEdge();
    rerender(<ConnectionGraph model={model} {...view} spacing="compact" />);
    await stopped(2);
    expect(meanEdge()).toBeLessThan(normalLength);
    // The gap between two nodes' edges: centre distance less both half-sizes (32 ordinary, 56 endpoint).
    const nodes = holder.cy!.nodes().map((n) => ({ ...n.position(), size: Number(n.data("size")) }));
    expect(nodes.length).toBe(13);
    let tightest = Infinity;
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const [p, q] = [nodes[i]!, nodes[j]!];
        tightest = Math.min(tightest, Math.hypot(p.x - q.x, p.y - q.y) - (p.size + q.size) / 2);
      }
    }
    measured.push(`12 partners compact: mean edge ${(meanEdge() / normalLength).toFixed(2)}x, tightest gap ${tightest.toFixed(1)} px`);
    expect(tightest).toBeGreaterThanOrEqual(0);
  }, 30000);

  it("keeps seed one left of seed two when a two-seed view is re-spaced", async () => {
    const model = buildSubgraphModel(fixtureSubgraph(40));
    const view = { tableId: "t", summary: "s", updateMode: "incremental" as const, layoutKey: "k|full", seedOrder: [A_ID, B_ID] as [string, string] };
    const { rerender } = render(<ConnectionGraph model={model} {...view} />);
    await stopped(1);
    const normalGap = onCanvas()["key-b"]!.x - onCanvas()["key-a"]!.x;
    rerender(<ConnectionGraph model={model} {...view} spacing="roomy" />);
    await stopped(2);
    const at = onCanvas();
    expect(at["key-a"]!.x).toBeLessThan(at["key-b"]!.x);
    expect(at["key-b"]!.x - at["key-a"]!.x).toBeCloseTo(normalGap * 1.6, 0);
  }, 30000);
});
