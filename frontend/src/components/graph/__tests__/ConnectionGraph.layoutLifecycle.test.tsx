/**
 * Initial-layout robustness on the real ConnectionGraph over the fake Cytoscape:
 *  - a from-scratch layout runs only after the canvas was resized to its real size;
 *  - a re-render that hands over an identical model never interrupts a layout in flight;
 *  - incremental updates and maximize stay resize-only (no new layout, no pre-layout resize).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, waitFor } from "@testing-library/react";

import type { SpacingStep } from "../ConnectionGraph";
import { ConnectionGraph } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { clearSavedLayouts, getSavedLayout, saveLayout } from "../graphLayoutCache";
import { fake } from "./fakeCytoscape";
import { A_ID, B_ID, fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

describe("ConnectionGraph initial layout", () => {
  beforeEach(() => {
    fake.reset();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  const props = { tableId: "t", summary: "s", updateMode: "incremental" as const };

  it("resizes the canvas to its real size immediately before the from-scratch layout", async () => {
    render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const at = fake.events.indexOf("layout");
    expect(fake.events[at - 1]).toBe("resize");
    expect(fake.layoutCalls[0]).toMatchObject({ randomize: true, fit: true });
  });

  it("with two seeds the first run is no longer randomized: it starts from fixed positions", async () => {
    render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...props} seedOrder={[A_ID, B_ID]} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const at = fake.events.indexOf("layout");
    expect(fake.events[at - 1]).toBe("resize");
    expect(fake.layoutCalls[0]).toMatchObject({ randomize: false, fit: true });
    expect(fake.layoutCalls[0]).toHaveProperty("fixedNodeConstraint");
  });

  it("does not resize before, or re-lay-out on, an incremental update", async () => {
    const { rerender } = render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(2))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const resizes = fake.events.filter((e) => e === "resize").length;
    rerender(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(6))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.events.filter((e) => e === "resize")).toHaveLength(resizes);
    expect(fake.layoutCalls[1]).toMatchObject({ randomize: false, fit: false });
  });

  it("leaves a layout in flight alone when re-rendered with an identical model", async () => {
    const { rerender } = render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    for (let i = 0; i < 3; i++) {
      // Same content, new object identity (what a parent re-render produces).
      rerender(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...props} />);
    }
    expect(fake.layoutStops).toBe(0);
    expect(fake.layoutCalls).toHaveLength(1);
  });

  it("still stops and replaces the layout when the content really changes", async () => {
    const { rerender } = render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    rerender(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(8))} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutStops).toBeGreaterThan(0);
  });

  it("maximize stays resize + fit only: no layout", async () => {
    const model = buildSubgraphModel(fixtureSubgraph(4));
    const { rerender } = render(<ConnectionGraph model={model} {...props} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    rerender(<ConnectionGraph model={model} {...props} maximized />);
    await waitFor(() => expect(fake.instances[0]!.fit).toHaveBeenCalledTimes(1));
    expect(fake.layoutCalls).toHaveLength(1);
  });
});

describe("spacing", () => {
  type Pt = { x: number; y: number };
  const fcoseRuns = () => fake.layoutCalls.filter((c) => c["name"] === "fcose");
  const presetRuns = () => fake.layoutCalls.filter((c) => c["name"] === "preset");
  const reduced = (matches: boolean) =>
    vi.stubGlobal("matchMedia", (q: string) => ({ matches, media: q, addEventListener() {}, removeEventListener() {} }));
  const base = { tableId: "t", summary: "s", updateMode: "incremental" as const };
  const edge = (call: Record<string, unknown> | undefined) => (call?.["idealEdgeLength"] as () => number)();
  const near = (at: Pt | undefined, x: number, y: number) => {
    expect(at!.x).toBeCloseTo(x, 6);
    expect(at!.y).toBeCloseTo(y, 6);
  };
  const quiet = () => act(async () => void (await new Promise((r) => setTimeout(r, 20))));
  const modelOf = (n: number) => buildSubgraphModel(fixtureSubgraph(n));

  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    reduced(false);
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  });
  afterEach(() => vi.unstubAllGlobals());

  /** First layout done: nodes placed at `at` and the layout reported finished. */
  async function settled(at: Record<string, [number, number]>) {
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const cy = fake.instances[0]!;
    for (const [id, [x, y]] of Object.entries(at)) cy.setPosition(id, { x, y });
    cy.emit("layoutstop");
    return cy;
  }
  const spread: Record<string, [number, number]> = {
    "key-a": [0, 0],
    "key-b": [100, 0],
    "key-n0": [200, 0],
    "key-n1": [0, 200],
    "key-n2": [100, 100],
    "key-n3": [400, 400],
  };

  it("(a) re-spaces the picture on a spacing change alone: scale about the centre of every node, then fCoSE without randomizing", async () => {
    const model = modelOf(4);
    const hidden = new Set(["key-n3"]); // the far node is filtered out, and still sets the centre
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" hiddenIds={hidden} />);
    const cy = await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" hiddenIds={hidden} spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    const call = fcoseRuns()[1]!;
    expect(call).toMatchObject({ randomize: false, fit: true });
    expect(call).not.toHaveProperty("fixedNodeConstraint");
    expect(edge(call)).toBeCloseTo(224, 6);
    // Centre of the bounding box of all six nodes is (200, 200); each moves 1.6x away from it.
    near(cy.positionOf("key-a"), -120, -120);
    near(cy.positionOf("key-n3"), 520, 520);
    near(cy.positionOf("key-n2"), 40, 40);
    expect(fake.instances).toHaveLength(1);
  });

  it("(b) saves the old step's picture under the old key first, and saves nothing while a layout is mid-flight", async () => {
    const model = modelOf(4);
    const first = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    const cy = await settled(spread);
    cy.emit("layoutstart"); // a later layout is running: whatever is on screen is intermediate
    cy.emit("layoutstop");
    cy.setPosition("key-a", { x: 7, y: 7 });
    first.rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(getSavedLayout("k")!.positions["key-a"]).toEqual({ x: 7, y: 7 });
    first.unmount();

    fake.reset();
    clearSavedLayouts();
    const second = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    const cy2 = await settled(spread);
    cy2.emit("layoutstart");
    cy2.setPosition("key-a", { x: 7, y: 7 });
    second.rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    // What was remembered when the first layout settled stays: the intermediate picture is not saved over it.
    expect(getSavedLayout("k")!.positions["key-a"]).toEqual({ x: 0, y: 0 });
  });

  it("(c) going back to a step with a remembered picture restores it and fits, ignoring its saved view", async () => {
    const model = modelOf(4);
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    const cy = await settled(spread);
    cy.setViewport({ pan: { x: 5, y: 6 }, zoom: 0.5 });
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    cy.emit("layoutstop"); // the Roomy picture settles and is remembered under its own key
    expect(getSavedLayout("k|spacing=roomy")).toBeDefined();
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="normal" />);
    await waitFor(() => expect(presetRuns()).toHaveLength(1));
    const call = presetRuns()[0]!;
    const positions = call["positions"] as Record<string, Pt>;
    expect(positions["key-a"]).toEqual({ x: 0, y: 0 });
    expect(positions["key-n3"]).toEqual({ x: 400, y: 400 });
    expect(call).toMatchObject({ fit: true, padding: 40 });
    expect(call).not.toHaveProperty("pan");
    expect(call).not.toHaveProperty("zoom");
    expect(fcoseRuns()).toHaveLength(2);
  });

  it("(d) a remembered picture that misses a drawn node is not used", async () => {
    const model = modelOf(4);
    saveLayout("k|spacing=roomy", { positions: { "key-a": { x: 1, y: 1 }, "key-b": { x: 2, y: 2 } }, viewport: null });
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(presetRuns()).toHaveLength(0);
  });

  it("(e) with nothing drawn a spacing change runs nothing, and the step applies to the next layout", async () => {
    const empty = buildSubgraphModel({ ...fixtureSubgraph(0), nodes: [], edges: [] });
    const { rerender } = render(<ConnectionGraph model={empty} {...base} layoutKey="k" />);
    await quiet();
    rerender(<ConnectionGraph model={empty} {...base} layoutKey="k" spacing="roomy" />);
    await quiet();
    expect(fake.layoutCalls).toHaveLength(0);
    rerender(<ConnectionGraph model={modelOf(3)} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(edge(fake.layoutCalls[0])).toBeCloseTo(224, 6);
  });

  it("(f) an expand at Roomy lays out the new nodes at Roomy settings, pins the rest and does not fit", async () => {
    const { rerender } = render(<ConnectionGraph model={modelOf(2)} {...base} layoutKey="k" spacing="roomy" />);
    await settled({});
    rerender(<ConnectionGraph model={modelOf(5)} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    const call = fcoseRuns()[1]!;
    expect(call).toMatchObject({ randomize: false, fit: false });
    expect(edge(call)).toBeCloseTo(224, 6);
    expect((call["fixedNodeConstraint"] as unknown[]).length).toBe(4);
  });

  it("(g) a fresh layout at Roomy uses Roomy settings", async () => {
    render(<ConnectionGraph model={modelOf(3)} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const call = fake.layoutCalls[0]!;
    expect(call).toMatchObject({ randomize: true, fit: true, });
    expect(call["nodeSeparation"]).toBeCloseTo(192, 6);
    expect(edge(call)).toBeCloseTo(224, 6);
    expect((call["nodeRepulsion"] as () => number)()).toBeCloseTo(30720, 6);
  });

  it("(h) a spacing change arriving with new data re-spaces the whole drawn graph in one layout", async () => {
    const { rerender } = render(<ConnectionGraph model={modelOf(2)} {...base} layoutKey="k" />);
    const cy = await settled({ "key-a": [0, 0], "key-b": [100, 0], "key-n0": [200, 0], "key-n1": [0, 200] });
    rerender(<ConnectionGraph model={modelOf(5)} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    await quiet();
    expect(fake.layoutCalls).toHaveLength(2);
    const call = fake.layoutCalls[1]!;
    expect(call).toMatchObject({ name: "fcose", randomize: false, fit: true });
    expect(call).not.toHaveProperty("fixedNodeConstraint");
    expect(edge(call)).toBeCloseTo(224, 6);
    // The nodes already drawn were scaled about the centre (100, 100) of their box.
    near(cy.positionOf("key-a"), -60, -60);
    near(cy.positionOf("key-n0"), 260, -60);
  });

  it("(h2) the same with two seeds: the seeds stay pinned while the whole drawn graph is re-spaced", async () => {
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={modelOf(2)} {...base} seedOrder={seeds} layoutKey="k|full" />);
    await settled({ "key-a": [0, 0], "key-b": [100, 0], "key-n0": [200, 0], "key-n1": [0, 200] });
    rerender(<ConnectionGraph model={modelOf(5)} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    const call = fake.layoutCalls[1]!;
    expect(call).toMatchObject({ name: "fcose", randomize: false, fit: true });
    expect((call["fixedNodeConstraint"] as { nodeId: string }[]).map((c) => c.nodeId).sort()).toEqual(["key-a", "key-b"]);
  });

  it("(h3) with no layout key a spacing change still re-spaces, and remembers nothing", async () => {
    const model = modelOf(4);
    const { rerender } = render(<ConnectionGraph model={model} {...base} />);
    const cy = await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    near(cy.positionOf("key-a"), -120, -120);
    expect(presetRuns()).toHaveLength(0);
    expect(getSavedLayout("spacing=roomy")).toBeUndefined();
  });

  it("(i) under reduced motion neither the layout nor its fit animates", async () => {
    reduced(true);
    const model = modelOf(4);
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(fcoseRuns()[1]).toMatchObject({ animate: false, fit: true });
  });

  it("(j) a node moved in the same tick as the change is scaled from where it is now", async () => {
    const model = modelOf(4);
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    const cy = await settled({ "key-a": [0, 0], "key-b": [100, 0], "key-n0": [0, 0], "key-n1": [0, 0], "key-n2": [0, 0], "key-n3": [0, 0] });
    cy.setPosition("key-b", { x: 300, y: 0 });
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    // Box is x 0..300, y 0..0: centre (150, 0); the moved node lands at 150 + 150 * 1.6.
    near(cy.positionOf("key-b"), 390, 0);
    near(cy.positionOf("key-a"), -90, 0);
  });

  it("(k) a graph of one node: at most one layout, nothing raised, and the step is kept", async () => {
    const one = fixtureSubgraph(0);
    const model = buildSubgraphModel({ ...one, nodes: one.nodes.slice(0, 1), edges: [] });
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await settled({ "key-a": [10, 20] });
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await quiet();
    expect(fake.layoutCalls.length).toBeLessThanOrEqual(2);
    expect(fake.instances[0]!.positionOf("key-a")).toEqual({ x: 10, y: 20 });
    const runs = fake.layoutCalls.length;
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing={"roomy" satisfies SpacingStep} />);
    await quiet();
    expect(fake.layoutCalls).toHaveLength(runs);
  });

  it("(l) a layout finishing between the render that sets a step and its effect saves under the step on screen", async () => {
    const model = modelOf(3);
    let cy: (typeof fake.instances)[number] | undefined;
    let fired = false;
    // Runs in the same commit, after ConnectionGraph's render body but before any effect.
    function Spy({ on }: { on: boolean }) {
      if (on && !fired && cy) {
        fired = true;
        cy.emit("layoutstop");
      }
      return null;
    }
    const { rerender } = render(<><ConnectionGraph model={model} {...base} layoutKey="k" /><Spy on={false} /></>);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    cy = fake.instances[0]!;
    cy.setPosition("key-a", { x: 5, y: 5 });
    rerender(<><ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" /><Spy on /></>);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(presetRuns()).toHaveLength(0);
    expect(getSavedLayout("k")!.positions["key-a"]).toEqual({ x: 5, y: 5 });
  });

  it("(m) reopening at Roomy restores the Roomy picture and its view, not the Normal one", async () => {
    const model = modelOf(3);
    const first = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const cy = fake.instances[0]!;
    cy.setPosition("key-a", { x: 1, y: 1 });
    cy.emit("layoutstop");
    first.rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    cy.setPosition("key-a", { x: 99, y: 99 });
    cy.setViewport({ pan: { x: 3, y: 4 }, zoom: 0.4 });
    cy.emit("layoutstop");
    first.unmount();
    fake.reset();
    render(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const call = fake.layoutCalls[0]!;
    expect(call).toMatchObject({ name: "preset", fit: false, zoom: 0.4, pan: { x: 3, y: 4 } });
    expect((call["positions"] as Record<string, unknown>)["key-a"]).toEqual({ x: 99, y: 99 });
  });

  it("(n) a spacing change together with a change of view: the old picture goes under the old step, and the restore needs no second layout", async () => {
    const m = modelOf(3);
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={m} {...base} seedOrder={seeds} layoutKey="A" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const cy = fake.instances[0]!;
    cy.setPosition("key-a", { x: 1, y: 1 });
    cy.emit("layoutstop");
    rerender(<ConnectionGraph model={m} {...base} seedOrder={seeds} layoutKey="A" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    cy.setPosition("key-a", { x: 50, y: 50 });
    cy.emit("layoutstop");
    rerender(<ConnectionGraph model={m} {...base} seedOrder={seeds} layoutKey="B" spacing="normal" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
    expect(getSavedLayout("A")!.positions["key-a"]).toEqual({ x: 1, y: 1 });
    expect(getSavedLayout("A|spacing=roomy")!.positions["key-a"]).toEqual({ x: 50, y: 50 });
    cy.emit("layoutstop");
    rerender(<ConnectionGraph model={m} {...base} seedOrder={seeds} layoutKey="A" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(4));
    await quiet();
    expect(fake.layoutCalls).toHaveLength(4);
    expect(fake.layoutCalls[3]).toMatchObject({ name: "preset" });
  });

  it("(o) a spacing change is not a change of view, even for the next expand on the same model object", async () => {
    const m3 = modelOf(3);
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={m3} {...base} seedOrder={seeds} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={m3} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={modelOf(5)} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
    expect(fake.layoutCalls[2]).toMatchObject({ name: "fcose", fit: false, randomize: false });
    expect(fake.instances).toHaveLength(1);
  });

  it("(p) reduced motion: restoring a step's picture does not animate either", async () => {
    reduced(true);
    const model = modelOf(3);
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="normal" />);
    await waitFor(() => expect(presetRuns()).toHaveLength(1));
    expect(presetRuns()[0]).toMatchObject({ animate: false });
  });

  it("(q) a layout running when the step changes is stopped, and its intermediate picture is not saved", async () => {
    const model = modelOf(3);
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstart");
    const stops = fake.layoutStops;
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(fake.layoutStops).toBeGreaterThan(stops);
    expect(getSavedLayout("k|spacing=roomy")).toBeUndefined();
  });

  it("(r) when everything was removed after a layout a spacing change runs nothing", async () => {
    const { rerender } = render(<ConnectionGraph model={modelOf(3)} {...base} layoutKey="k" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    const empty = buildSubgraphModel({ ...fixtureSubgraph(0), nodes: [], edges: [] });
    rerender(<ConnectionGraph model={empty} {...base} layoutKey="k" />);
    await quiet();
    const runs = fake.layoutCalls.length;
    rerender(<ConnectionGraph model={empty} {...base} layoutKey="k" spacing="roomy" />);
    await quiet();
    expect(fake.layoutCalls).toHaveLength(runs);
  });

  it("(s) a re-space runs on the same elements as any other layout: the co-occurrence overlay stays out", async () => {
    const model = modelOf(4); // edge n2 is a co-occurrence overlay
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" />);
    await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    const overlay = fake.instances[0]!.withClass("overlay");
    expect(overlay.length).toBeGreaterThan(0);
    for (const id of overlay) expect(fake.layoutIds[1]).not.toContain(id);
    expect(fake.layoutIds[1]).toEqual(fake.layoutIds[0]);
  });

  it("(t) the seeds are found by their entity ids, not by their place in the node list", async () => {
    const g = fixtureSubgraph(4);
    const seedsLast = { ...g, nodes: [...g.nodes.slice(2), ...g.nodes.slice(0, 2)] };
    const model = buildSubgraphModel(seedsLast);
    const seeds = [A_ID, B_ID] as const;
    const { rerender } = render(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" />);
    await settled({ "key-a": [-400, 0], "key-b": [400, 0], "key-n0": [-500, 100], "key-n1": [500, -100], "key-n2": [0, 50], "key-n3": [0, -50] });
    rerender(<ConnectionGraph model={model} {...base} seedOrder={seeds} layoutKey="k|full" spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    const pins = fcoseRuns()[1]!["fixedNodeConstraint"] as { nodeId: string; position: Pt }[];
    expect(pins.map((p) => p.nodeId).sort()).toEqual(["key-a", "key-b"]);
    near(pins.find((p) => p.nodeId === "key-a")!.position, -640, 0);
  });

  it("(u) a remembered picture that misses only a filtered node is not used", async () => {
    const model = modelOf(4);
    const hidden = new Set(["key-n3"]);
    const covered = Object.fromEntries(Object.entries(spread).filter(([id]) => id !== "key-n3").map(([id, [x, y]]) => [id, { x, y }]));
    saveLayout("k|spacing=roomy", { positions: covered, viewport: null });
    const { rerender } = render(<ConnectionGraph model={model} {...base} layoutKey="k" hiddenIds={hidden} />);
    await settled(spread);
    rerender(<ConnectionGraph model={model} {...base} layoutKey="k" hiddenIds={hidden} spacing="roomy" />);
    await waitFor(() => expect(fcoseRuns()).toHaveLength(2));
    expect(presetRuns()).toHaveLength(0);
  });

  it("(v) with Band asked for but a seed missing, Force is what is drawn and a spacing change re-spaces it", async () => {
    const shared = buildSubgraphModel(sharedSubgraphFixture(5));
    const without = { ...shared, nodes: shared.nodes.filter((n) => n.id !== "key-b") };
    const p = { ...base, sharedView: true, layout: "band" as const, bandOrder: ["key-p0"], seedOrder: [A_ID, B_ID] as const, layoutKey: "k|shared|band" };
    const { rerender } = render(<ConnectionGraph model={without} {...p} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ name: "fcose" });
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={without} {...p} spacing="roomy" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutCalls[1]).toMatchObject({ name: "fcose", randomize: false, fit: true });
  });
});
