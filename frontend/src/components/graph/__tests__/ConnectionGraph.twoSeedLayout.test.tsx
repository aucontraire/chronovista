/**
 * The two-seed fresh layout (Feature 127, US4): seed one left, seed two right, fixed apart, with
 * deterministic starting positions and a layout that does not randomize. Fake Cytoscape.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

import type { GraphSubgraph } from "../../../api/graph";
import { ConnectionGraph, twoSeedStartPositions } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { clearSavedLayouts, getSavedLayout } from "../graphLayoutCache";
import { fake } from "./fakeCytoscape";
import type { FakeDef } from "./fakeCytoscape";
import { A_ID, B_ID, fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

const base = { tableId: "t", summary: "s", updateMode: "incremental" as const };
const modelOf = (g: GraphSubgraph) => buildSubgraphModel(g);
const fixed = (call: Record<string, unknown>) =>
  call["fixedNodeConstraint"] as { nodeId: string; position: { x: number; y: number } }[];
const startOf = (id: string, run = 0) => {
  const defs = fake.instances[run]!.added as FakeDef[];
  return defs.find((d) => d.data["id"] === id)?.position;
};

describe("two-seed fresh layout", () => {
  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("fixes seed one at (-D, 0) and seed two at (D, 0), without randomizing", async () => {
    render(<ConnectionGraph model={modelOf(fixtureSubgraph(4))} {...base} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const call = fake.layoutCalls[0]!;
    expect(call).toMatchObject({ name: "fcose", randomize: false, fit: true, animate: true });
    expect(fixed(call)).toEqual([
      { nodeId: "key-a", position: { x: -400, y: 0 } },
      { nodeId: "key-b", position: { x: 400, y: 0 } },
    ]);
  });

  it("puts seed two on the left when the address lists it first", async () => {
    render(<ConnectionGraph model={modelOf(fixtureSubgraph(4))} {...base} seedOrder={[B_ID, A_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fixed(fake.layoutCalls[0]!)).toEqual([
      { nodeId: "key-b", position: { x: -400, y: 0 } },
      { nodeId: "key-a", position: { x: 400, y: 0 } },
    ]);
  });

  it("grows the separation with the node count: D = max(400, 60·√n)", async () => {
    render(<ConnectionGraph model={modelOf(fixtureSubgraph(98))} {...base} seedOrder={[A_ID, B_ID]} maxRenderedNodes={500} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const d = 60 * Math.sqrt(100);
    expect(fixed(fake.layoutCalls[0]!)[1]!.position.x).toBeCloseTo(d, 5);
  });

  it("starts every node from the same position on two runs of the same model", async () => {
    const first = render(<ConnectionGraph model={modelOf(fixtureSubgraph(12))} {...base} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    first.unmount();
    render(<ConnectionGraph model={modelOf(fixtureSubgraph(12))} {...base} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    const ids = (fake.instances[0]!.added as FakeDef[]).filter((d) => d.group === "nodes").map((d) => String(d.data["id"]));
    expect(ids).toHaveLength(14);
    for (const id of ids) {
      expect(startOf(id, 0)).toBeDefined();
      expect(startOf(id, 1)).toEqual(startOf(id, 0));
    }
  });

  it("starts shared partners between the seeds, and one-sided nodes on their seed's side", async () => {
    // Fixture: partners are linked to both seeds; add two one-sided nodes.
    const g = sharedSubgraphFixture(3);
    g.edges.push({ ...g.edges[0]!, source_key: "key-b", target_key: "key-p0", edge_type: "X" });
    const lone = fixtureSubgraph(2);
    const merged: GraphSubgraph = {
      ...g,
      nodes: [...g.nodes, lone.nodes[2]!, lone.nodes[3]!],
      edges: [...g.edges, ...lone.edges.slice(0, 2)],
    };
    // key-n0 hangs off seed A, key-n1 off seed B.
    render(<ConnectionGraph model={modelOf(merged)} {...base} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    for (const id of ["key-p0", "key-p1", "key-p2"]) {
      const at = startOf(id)!;
      expect(Math.abs(at.x)).toBeLessThan(400);
    }
    expect(startOf("key-n0")!.x).toBeLessThan(-400);
    expect(startOf("key-n1")!.x).toBeGreaterThan(400);
    expect(startOf("key-a")).toEqual({ x: -400, y: 0 });
  });

  it("keeps one-seed and Connect-style layouts as they are", async () => {
    const g = fixtureSubgraph(4);
    render(<ConnectionGraph model={modelOf(g)} {...base} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ randomize: true, fit: true });
    expect(fake.layoutCalls[0]).not.toHaveProperty("fixedNodeConstraint");
    expect(startOf("key-a")).toBeUndefined();
  });

  it("does not animate under reduced motion", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
    render(<ConnectionGraph model={modelOf(fixtureSubgraph(4))} {...base} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ animate: false });
  });

  it("an incremental run still pins what is placed, and does not randomize or fit", async () => {
    const { rerender } = render(<ConnectionGraph model={modelOf(fixtureSubgraph(2))} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    rerender(<ConnectionGraph model={modelOf(fixtureSubgraph(5))} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutCalls[1]).toMatchObject({ randomize: false, fit: false });
    expect(fixed(fake.layoutCalls[1]!).map((p) => p.nodeId).sort()).toEqual(["key-a", "key-b", "key-n0", "key-n1"]);
  });

  it("lays out fresh when the layout key changes, and restores each state's arrangement after", async () => {
    const full = modelOf(fixtureSubgraph(6));
    const shared = modelOf(sharedSubgraphFixture(2));
    const { rerender } = render(<ConnectionGraph model={full} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={shared} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutCalls[1]).toMatchObject({ name: "fcose", randomize: false, fit: true });
    expect(fixed(fake.layoutCalls[1]!).map((p) => p.nodeId)).toEqual(["key-a", "key-b"]);
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={full} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
    expect(fake.layoutCalls[2]).toMatchObject({ name: "preset" });
    rerender(<ConnectionGraph model={shared} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(4));
    expect(fake.layoutCalls[3]).toMatchObject({ name: "preset" });
  });

  it("keeps what was dragged under the key being left, and brings it back", async () => {
    const full = modelOf(fixtureSubgraph(6));
    const shared = modelOf(sharedSubgraphFixture(2));
    const { rerender } = render(<ConnectionGraph model={full} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    // The owner drags a node; no layout event follows.
    fake.instances[0]!.setPosition("key-a", { x: 99, y: 77 });
    rerender(<ConnectionGraph model={shared} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    rerender(<ConnectionGraph model={full} {...base} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
    const positions = fake.layoutCalls[2]!["positions"] as Record<string, { x: number; y: number }>;
    expect(positions["key-a"]).toEqual({ x: 99, y: 77 });
  });
});

describe("spacing in a two-seed view", () => {
  const edge = (call: Record<string, unknown> | undefined) => (call?.["idealEdgeLength"] as () => number)();
  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("a spacing change is not a change of view: no fresh layout, the seeds pinned at their scaled places", async () => {
    const model = modelOf(fixtureSubgraph(4));
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const cy = fake.instances[0]!;
    // A picture centred on the origin, so scaling is a plain multiplication.
    const at: Record<string, [number, number]> = {
      "key-a": [-400, 0], "key-b": [400, 0], "key-n0": [-500, 100], "key-n1": [500, -100], "key-n2": [0, 50], "key-n3": [0, -50],
    };
    for (const [id, [x, y]] of Object.entries(at)) cy.setPosition(id, { x, y });
    cy.emit("layoutstop");
    const added = cy.added.length;
    rerender(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    const call = fake.layoutCalls[1]!;
    expect(call).toMatchObject({ name: "fcose", randomize: false, fit: true });
    expect(edge(call)).toBeCloseTo(224, 6);
    expect(fixed(call).map((p) => p.nodeId)).toEqual(["key-a", "key-b"]);
    expect(fixed(call)[0]!.position.x).toBeCloseTo(-640, 6);
    expect(fixed(call)[1]!.position.x).toBeCloseTo(640, 6);
    expect(fake.instances).toHaveLength(1);
    expect(cy.added).toHaveLength(added);
  });

  it("a fresh two-seed layout at Roomy starts from the positions scaled by 1.6, seeds pinned there", async () => {
    const g = fixtureSubgraph(4);
    render(<ConnectionGraph model={modelOf(g)} {...base} seedOrder={[A_ID, B_ID]} spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const expected = twoSeedStartPositions(modelOf(g), ["key-a", "key-b"], 1.6);
    for (const id of ["key-a", "key-b", "key-n0", "key-n3"]) expect(startOf(id)).toEqual(expected.get(id));
    const pins = fixed(fake.layoutCalls[0]!);
    expect(pins.map((p) => p.nodeId)).toEqual(["key-a", "key-b"]);
    expect(pins[0]!.position.x).toBeCloseTo(-640, 6);
    expect(pins[1]!.position.x).toBeCloseTo(640, 6);
    expect(edge(fake.layoutCalls[0])).toBeCloseTo(224, 6);
  });

  it("remembers Normal under the layout key and Roomy under the key plus the step", async () => {
    const model = modelOf(fixtureSubgraph(4));
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    expect(getSavedLayout("k|full")).toBeDefined();
    expect(getSavedLayout("k|full|spacing=roomy")).toBeUndefined();
    rerender(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    fake.instances[0]!.emit("layoutstop");
    expect(getSavedLayout("k|full|spacing=roomy")).toBeDefined();
  });
});
