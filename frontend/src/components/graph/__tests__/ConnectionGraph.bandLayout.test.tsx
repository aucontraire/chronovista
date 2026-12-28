/**
 * The Band layout in the graph (Feature 128, US1): the first layout of a two-seed shared view is a
 * preset placement from `bandPositions`, never fCoSE; anything else falls back to Force exactly as
 * before. Fake Cytoscape.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, waitFor } from "@testing-library/react";

import { ConnectionGraph, bandPositions } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import type { ConnectionModel, ModelEdge, ModelNode } from "../connectionModel";
import { clearSavedLayouts, getSavedLayout } from "../graphLayoutCache";
import { fake } from "./fakeCytoscape";
import type { FakeDef } from "./fakeCytoscape";
import { A_ID, B_ID, fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

const base = { tableId: "t", summary: "s", updateMode: "incremental" as const };
const sharedModel = () => buildSubgraphModel(sharedSubgraphFixture(5));
const order = ["key-p3", "key-p0", "key-p4", "key-p1", "key-p2"];
const defs = (run = 0) => fake.instances[run]!.added as FakeDef[];
/** Lets every pending effect and state update run, so "nothing happened" is a settled fact, not a guess. */
const flush = async () => {
  for (let i = 0; i < 5; i++) await act(async () => {});
};

describe("Band layout", () => {
  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("runs one preset layout with exactly the band positions, fitted, and no fCoSE", async () => {
    const model = sharedModel();
    render(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const call = fake.layoutCalls[0]!;
    expect(call).toMatchObject({ name: "preset", fit: true, padding: 40, animate: true, animationDuration: 400 });
    const expected = bandPositions(model, ["key-a", "key-b"], order);
    expect(call["positions"]).toEqual(Object.fromEntries(expected));
    expect(fake.layoutCalls.some((c) => c["name"] === "fcose")).toBe(false);
  });

  it("puts seed two on the left when the address lists it first", async () => {
    render(<ConnectionGraph model={sharedModel()} {...base} sharedView layout="band" bandOrder={order} seedOrder={[B_ID, A_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const positions = fake.layoutCalls[0]!["positions"] as Record<string, { x: number }>;
    expect(positions["key-b"]!.x).toBeLessThan(positions["key-a"]!.x);
  });

  it("does not animate under reduced motion", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
    render(<ConnectionGraph model={sharedModel()} {...base} sharedView layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ name: "preset", animate: false });
  });

  it("draws edges and labels as Force does, and leaves node labels alone", async () => {
    const model = sharedModel();
    render(<ConnectionGraph model={model} {...base} sharedView seedOrder={[A_ID, B_ID]} layoutKey="k|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    render(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    const edgesOf = (run: number) =>
      defs(run).filter((d) => d.group === "edges").map((d) => [d.data["id"], d.classes ?? ""]);
    expect(edgesOf(1)).toEqual(edgesOf(0));
    expect(edgesOf(1).some(([, c]) => String(c).includes("labels-hidden"))).toBe(true);
    const nodes = defs(1).filter((d) => d.group === "nodes");
    for (const n of nodes) {
      expect(n.data["label"]).toBe(model.nodes.find((m) => m.id === n.data["id"])!.name);
      expect(n.classes ?? "").not.toMatch(/hidden|filtered/);
    }
  });

  it("runs Force when Band is asked for without the shared view", async () => {
    render(<ConnectionGraph model={buildSubgraphModel(fixtureSubgraph(4))} {...base} layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|full" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ name: "fcose", randomize: false, fit: true });
  });

  it("runs Force when a seed is not drawn", async () => {
    const model = sharedModel();
    const without = { ...model, nodes: model.nodes.filter((n) => n.id !== "key-b") };
    render(<ConnectionGraph model={without} {...base} sharedView layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ name: "fcose" });
  });

  it("runs Force when no seed order is given", async () => {
    render(<ConnectionGraph model={sharedModel()} {...base} sharedView layout="band" bandOrder={order} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(fake.layoutCalls[0]).toMatchObject({ name: "fcose" });
  });

  it("switches from Force to Band when only the layout and its key change", async () => {
    const model = sharedModel();
    const { rerender } = render(<ConnectionGraph model={model} {...base} sharedView seedOrder={[A_ID, B_ID]} layoutKey="k|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={order} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutCalls[1]).toMatchObject({ name: "preset", fit: true });
    expect(fake.layoutCalls[1]!["positions"]).toEqual(Object.fromEntries(bandPositions(model, ["key-a", "key-b"], order)));
  });

  it("places nodes the same whatever the size of the container", async () => {
    const size = (w: number, h: number) => {
      vi.stubGlobal("innerWidth", w);
      vi.stubGlobal("innerHeight", h);
      vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(w);
      vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(h);
      vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
        x: 0, y: 0, top: 0, left: 0, right: w, bottom: h, width: w, height: h, toJSON: () => ({}),
      });
    };
    const model = buildSubgraphModel(sharedSubgraphFixture(30));
    const wide = Array.from({ length: 30 }, (_, i) => `key-p${i}`);
    size(1400, 900);
    const first = render(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={wide} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    first.unmount();
    size(360, 640);
    render(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={wide} seedOrder={[A_ID, B_ID]} layoutKey="k|shared|band2" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(fake.layoutCalls[1]!["positions"]).toEqual(fake.layoutCalls[0]!["positions"]);
  });

  it("reads left to right from the first-listed seed: seeds and side zones swap, partner columns do not", async () => {
    const model = buildSubgraphModel(sharedSubgraphFixture(14));
    const many = Array.from({ length: 14 }, (_, i) => `key-p${i}`);
    const run = async (seeds: [string, string], key: string) => {
      const before = fake.layoutCalls.length;
      render(<ConnectionGraph model={model} {...base} sharedView layout="band" bandOrder={many} seedOrder={seeds} layoutKey={key} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(before + 1));
      return fake.layoutCalls[before]!["positions"] as Record<string, { x: number; y: number }>;
    };
    const ab = await run([A_ID, B_ID], "k1|shared|band");
    const ba = await run([B_ID, A_ID], "k2|shared|band");
    // The first-listed seed is on the left.
    expect(ab["key-a"]!.x).toBeLessThan(0);
    expect(ba["key-b"]!.x).toBeLessThan(0);
    expect(ba["key-b"]).toEqual(ab["key-a"]);
    expect(ba["key-a"]).toEqual(ab["key-b"]);
    // The partners read the same way in both: member 0 in the leftmost column, member 12 in the next.
    for (const at of [ab, ba]) {
      expect(at["key-p0"]!.x).toBeLessThan(at["key-p12"]!.x);
      expect(at["key-p0"]!.x).toBe(at["key-p11"]!.x);
      expect(at["key-p12"]!.x).toBe(at["key-p13"]!.x);
    }
    for (const id of many) expect(ba[id]).toEqual(ab[id]);
  });

  describe("each layout's arrangement is remembered under its own key", () => {
    const K = "explore|k|shared";
    const modelNow = () => sharedModel();
    const props = (layout: "force" | "band") => ({
      ...base,
      sharedView: true,
      seedOrder: [A_ID, B_ID] as [string, string],
      bandOrder: order,
      layout,
      layoutKey: layout === "band" ? `${K}|band` : K,
    });
    const expectedBand = () => Object.fromEntries(bandPositions(modelNow(), ["key-a", "key-b"], order));
    const positionsOf = (call: number) =>
      fake.layoutCalls[call]!["positions"] as Record<string, { x: number; y: number }>;

    it("restores Force, then the band, with no new placement, and keeps a drag made in either", async () => {
      const model = modelNow();
      const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      const cy = fake.instances[0]!;
      cy.setPosition("key-p1", { x: 999, y: 777 });
      cy.emit("layoutstop");

      // Force -> Band: a fresh band placement.
      rerender(<ConnectionGraph model={model} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      expect(fake.layoutCalls[1]).toMatchObject({ name: "preset", fit: true, animate: true });
      expect(positionsOf(1)).toEqual(expectedBand());
      cy.emit("layoutstop");

      // Band -> Force: the Force arrangement comes back with the moved node.
      rerender(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
      expect(fake.layoutCalls[2]).toMatchObject({ name: "preset", animate: false });
      expect(positionsOf(2)["key-p1"]).toEqual({ x: 999, y: 777 });
      expect(fake.layoutCalls.filter((c) => c["name"] === "fcose")).toHaveLength(1);

      // Force -> Band: the band is restored, not placed again.
      rerender(<ConnectionGraph model={model} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(4));
      expect(fake.layoutCalls[3]).toMatchObject({ name: "preset", animate: false });
      expect(positionsOf(3)).toEqual(expectedBand());

      // A drag made in Band survives Band -> Force -> Band.
      cy.setPosition("key-p0", { x: 5, y: 6 });
      cy.emit("layoutstop");
      rerender(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(5));
      rerender(<ConnectionGraph model={model} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(6));
      expect(fake.layoutCalls[5]).toMatchObject({ name: "preset", animate: false });
      expect(positionsOf(5)["key-p0"]).toEqual({ x: 5, y: 6 });
      expect(positionsOf(5)["key-p1"]).toEqual(expectedBand()["key-p1"]);
    });

    it("remembers nothing under the band key when Band was asked for but a seed is not drawn", async () => {
      const model = modelNow();
      const without = { ...model, nodes: model.nodes.filter((n) => n.id !== "key-b") };
      const { unmount } = render(<ConnectionGraph model={without} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      expect(fake.layoutCalls[0]).toMatchObject({ name: "fcose" });
      fake.instances[0]!.emit("layoutstop");
      unmount();
      expect(getSavedLayout(`${K}|band`)).toBeUndefined();
    });

    it("gives seeds listed the other way, on the same nodes, their own fresh layout", async () => {
      const model = modelNow();
      const { rerender } = render(<ConnectionGraph model={model} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      rerender(<ConnectionGraph model={model} {...props("band")} seedOrder={[B_ID, A_ID]} layoutKey={`${K}|swapped|band`} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      expect(fake.layoutCalls[1]).toMatchObject({ name: "preset", animate: true, fit: true });
      const swapped = positionsOf(1);
      expect(swapped["key-b"]).toEqual(positionsOf(0)["key-a"]);
      expect(swapped["key-a"]).toEqual(positionsOf(0)["key-b"]);
    });

    it("saves nothing intermediate under either key when switching in the middle of a layout", async () => {
      const model = modelNow();
      const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstart");
      fake.instances[0]!.setPosition("key-p1", { x: 1, y: 2 });
      rerender(<ConnectionGraph model={model} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      expect(getSavedLayout(K)).toBeUndefined();
      expect(getSavedLayout(`${K}|band`)).toBeUndefined();
      fake.instances[0]!.emit("layoutstart");
      rerender(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
      expect(getSavedLayout(K)).toBeUndefined();
      expect(getSavedLayout(`${K}|band`)).toBeUndefined();
    });

    it("remembers normally in a Force view entered after a Band view that could not apply", async () => {
      const model = modelNow();
      const without = { ...model, nodes: model.nodes.filter((n) => n.id !== "key-b") };
      const { rerender, unmount } = render(<ConnectionGraph model={without} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      rerender(<ConnectionGraph model={model} {...props("force")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      fake.instances[0]!.setPosition("key-p1", { x: 31, y: 41 });
      fake.instances[0]!.emit("layoutstop");
      unmount();
      expect(getSavedLayout(K)!.positions["key-p1"]).toEqual({ x: 31, y: 41 });
    });

    it("remembers a drag in a one-seed view entered after a Band view that could not apply", async () => {
      const model = modelNow();
      const without = { ...model, nodes: model.nodes.filter((n) => n.id !== "key-b"), edges: model.edges.filter((x) => x.source !== "key-b" && x.target !== "key-b") };
      const { rerender, unmount } = render(<ConnectionGraph model={without} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      rerender(<ConnectionGraph model={model} {...base} layoutKey="explore|one" />);
      await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThanOrEqual(2));
      fake.instances[0]!.setPosition("key-p1", { x: 51, y: 61 });
      fake.instances[0]!.emit("layoutstop");
      unmount();
      expect(getSavedLayout("explore|one")!.positions["key-p1"]).toEqual({ x: 51, y: 61 });
    });

    it("still remembers after an incremental change in Band", async () => {
      const small = buildSubgraphModel(sharedSubgraphFixture(3));
      const { rerender, unmount } = render(<ConnectionGraph model={small} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      rerender(<ConnectionGraph model={modelNow()} {...props("band")} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      fake.instances[0]!.setPosition("key-p0", { x: 71, y: 81 });
      fake.instances[0]!.emit("layoutstop");
      unmount();
      expect(getSavedLayout(`${K}|band`)!.positions["key-p0"]).toEqual({ x: 71, y: 81 });
    });
  });

  describe("nodes added or removed while in Band (Feature 128, US4)", () => {
    const K = "explore|inc|shared|band";
    const keys = (n: number) => Array.from({ length: n }, (_, i) => `key-p${i}`);
    const node = (id: string): ModelNode => ({ id, name: id, label: "Person", role: "entity", entityId: `ent-${id}`, specificity: null, size: 32 });
    const edge = (source: string, target: string, id = `${source}>${target}`): ModelEdge => ({
      id, source, target, edgeType: "RELATED_TO", relationship: "related to", kind: "shared_category", overlay: false, layer: "verified",
    });
    /** The shared fixture with `n` partners, plus extra nodes each linked to the given seed. */
    const modelOf = (n: number, extra: { id: string; seed?: "key-a" | "key-b" }[] = [], moreEdges: ModelEdge[] = []): ConnectionModel => {
      const m = buildSubgraphModel(sharedSubgraphFixture(n));
      return {
        ...m,
        nodes: [...m.nodes, ...extra.map((e) => node(e.id))],
        edges: [...m.edges, ...extra.filter((e) => e.seed).map((e) => edge(e.seed!, e.id)), ...moreEdges],
      };
    };
    const props = (order: string[], over: Record<string, unknown> = {}) => ({
      ...base, sharedView: true, layout: "band" as const, seedOrder: [A_ID, B_ID] as [string, string], bandOrder: order, layoutKey: K, ...over,
    });
    const pos = (call: number) => fake.layoutCalls[call]!["positions"] as Record<string, { x: number; y: number }>;
    const bandOf = (m: ConnectionModel, order: string[]) => Object.fromEntries(bandPositions(m, ["key-a", "key-b"], order));
    const mount = async (m: ConnectionModel, order: string[], over: Record<string, unknown> = {}) => {
      const view = render(<ConnectionGraph model={m} {...props(order, over)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      return view;
    };
    const next = async (view: ReturnType<typeof render>, m: ConnectionModel, order: string[], calls: number, over: Record<string, unknown> = {}) => {
      view.rerender(<ConnectionGraph model={m} {...props(order, over)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(calls));
    };

    it("lays every node out again when a partner is added, the first 60 where they were", async () => {
      const first = keys(60);
      const outside = [{ id: "x-left", seed: "key-a" as const }, { id: "x-right", seed: "key-b" as const }];
      const m0 = modelOf(60, outside);
      const view = await mount(m0, first);
      const before = pos(0);
      // Rank 60 opens a sixth column; nothing before it moves, only what sits after the last column.
      const m1 = modelOf(61, outside);
      const order1 = [...first, "key-p60"];
      await next(view, m1, order1, 2);
      expect(fake.layoutCalls[1]).toMatchObject({ name: "preset", fit: true, animate: true });
      expect(pos(1)).toEqual(bandOf(m1, order1));
      for (const k of [...first, "key-a", "x-left"]) expect(pos(1)[k]).toEqual(before[k]);
      expect(pos(1)["key-p60"]).toEqual({ x: 5 * 150, y: 0 });
      for (const k of ["key-b", "x-right"]) {
        expect(pos(1)[k]!.x).toBe(before[k]!.x + 150);
        expect(pos(1)[k]!.y).toBe(before[k]!.y);
      }
    });

    it("closes the gap when an added partner is removed", async () => {
      const m0 = modelOf(28);
      const order0 = keys(28);
      const view = await mount(m0, order0);
      const gone = modelOf(28);
      const m1 = { ...gone, nodes: gone.nodes.filter((n) => n.id !== "key-p26"), edges: gone.edges.filter((e) => e.source !== "key-p26" && e.target !== "key-p26") };
      const order1 = order0.filter((k) => k !== "key-p26");
      await next(view, m1, order1, 2);
      expect(pos(1)).toEqual(bandOf(m1, order1));
      expect(pos(1)["key-p27"]).toEqual(pos(0)["key-p26"]);
      expect(fake.layoutCalls[1]).toMatchObject({ fit: true });
    });

    it("re-sequences when only the order changes, with no node added or removed", async () => {
      const m = modelOf(4);
      const view = await mount(m, keys(4));
      const swapped = ["key-p1", "key-p0", "key-p2", "key-p3"];
      await next(view, m, swapped, 2);
      expect(pos(1)).toEqual(bandOf(m, swapped));
      expect(fake.layoutCalls[1]).toMatchObject({ fit: true });
    });

    it("places only the nodes outside the band, unfitted, when a neighbour is added", async () => {
      const order = keys(30);
      const m0 = modelOf(30, [{ id: "x-old", seed: "key-a" }]);
      const view = await mount(m0, order);
      const m1 = modelOf(30, [{ id: "x-old", seed: "key-a" }, { id: "x-new", seed: "key-b" }]);
      await next(view, m1, order, 2);
      const call = pos(1);
      expect(Object.keys(call).sort()).toEqual(["x-new", "x-old"]);
      expect(call["x-new"]).toEqual(bandOf(m1, order)["x-new"]);
      expect(call["x-new"]!.x).toBeGreaterThan(bandOf(m1, order)["key-b"]!.x);
      expect(fake.layoutCalls[1]).toMatchObject({ name: "preset", fit: false });
    });

    it("places the outside nodes again, unfitted, when a neighbour is removed", async () => {
      const order = keys(5);
      const m0 = modelOf(5, [{ id: "x-a", seed: "key-a" }, { id: "x-b", seed: "key-a" }]);
      const view = await mount(m0, order);
      const m1 = modelOf(5, [{ id: "x-b", seed: "key-a" }]);
      await next(view, m1, order, 2);
      expect(Object.keys(pos(1))).toEqual(["x-b"]);
      expect(fake.layoutCalls[1]).toMatchObject({ fit: false });
    });

    it("moves nothing for a focus filter, an edge-only change or a model with the same order", async () => {
      const order = keys(6);
      const m = modelOf(6);
      const view = await mount(m, order);
      await act(async () => {
        view.rerender(<ConnectionGraph model={m} {...props(order, { hiddenIds: new Set(["key-p2"]) })} />);
      });
      await act(async () => {
        view.rerender(<ConnectionGraph model={m} {...props(order, { hiddenIds: new Set<string>() })} />);
      });
      const withEdge = modelOf(6, [], [edge("key-p0", "key-p1", "extra-edge")]);
      await act(async () => {
        view.rerender(<ConnectionGraph model={withEdge} {...props(order)} />);
      });
      // The same model again as a new object, as a placeholder transition hands it back.
      await act(async () => {
        view.rerender(<ConnectionGraph model={{ ...withEdge, nodes: [...withEdge.nodes] }} {...props([...order])} />);
      });
      await flush();
      expect(fake.layoutCalls).toHaveLength(1);
    });

    it("moves an outside node whose links to the seeds change, with no node added or removed", async () => {
      const order = keys(3);
      const both = modelOf(3, [{ id: "x-1" }], [edge("key-a", "x-1"), edge("x-1", "key-b")]);
      const view = await mount(both, order);
      expect(bandOf(both, order)["x-1"]!.y).toBeGreaterThan(bandOf(both, order)["key-a"]!.y);
      // Seed two's link goes: the node now belongs beyond seed one.
      const onlyOne = modelOf(3, [{ id: "x-1", seed: "key-a" }]);
      await next(view, onlyOne, order, 2);
      expect(Object.keys(pos(1))).toEqual(["x-1"]);
      expect(pos(1)["x-1"]).toEqual(bandOf(onlyOne, order)["x-1"]);
      expect(pos(1)["x-1"]!.x).toBeLessThan(bandOf(onlyOne, order)["key-a"]!.x);
      expect(fake.layoutCalls[1]).toMatchObject({ fit: false });
    });

    it("runs nothing for an edge change that moves no node between zones", async () => {
      const order = keys(3);
      const m0 = modelOf(3, [{ id: "x-1", seed: "key-a" }]);
      const view = await mount(m0, order);
      const m1 = modelOf(3, [{ id: "x-1", seed: "key-a" }], [edge("x-1", "key-p0", "x-extra")]);
      await act(async () => {
        view.rerender(<ConnectionGraph model={m1} {...props(order)} />);
      });
      await flush();
      expect(fake.layoutCalls).toHaveLength(1);
    });

    it("puts an ordered partner into its band slot once it is drawn, having been left out while undrawn", async () => {
      const order = keys(4);
      const missing = modelOf(4);
      const m0 = { ...missing, nodes: missing.nodes.filter((n) => n.id !== "key-p1"), edges: missing.edges.filter((e) => e.source !== "key-p1" && e.target !== "key-p1") };
      const view = await mount(m0, order);
      expect(pos(0)["key-p1"]).toBeUndefined();
      await next(view, missing, order, 2);
      expect(fake.layoutCalls[1]).toMatchObject({ fit: true });
      expect(pos(1)).toEqual(bandOf(missing, order));
      expect(pos(1)["key-p1"]).toEqual({ x: 0, y: 96 });
    });

    describe("a remembered band is restored only if it is still the band", () => {
      const forceProps = (order: string[]) => props(order, { layout: "force", layoutKey: "explore|inc|shared" });

      it("places the band afresh, in the current order, when the order changed while in Force", async () => {
        const m = modelOf(3);
        const order = keys(3);
        const view = await mount(m, order);
        fake.instances[0]!.emit("layoutstop");
        await next(view, m, order, 2, { layout: "force", layoutKey: "explore|inc|shared" });
        const reversed = [...order].reverse();
        view.rerender(<ConnectionGraph model={m} {...props(reversed)} />);
        await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
        expect(fake.layoutCalls[2]).toMatchObject({ name: "preset", fit: true, animate: true });
        expect(pos(2)).toEqual(bandOf(m, reversed));
        expect(pos(2)["key-p2"]).toEqual({ x: 0, y: 0 });
      });

      it("restores it, with a drag kept, when the order and the zones are as it was left", async () => {
        const m = modelOf(3, [{ id: "x-1", seed: "key-a" }]);
        const order = keys(3);
        const view = await mount(m, order);
        fake.instances[0]!.setPosition("key-p1", { x: 7, y: 8 });
        fake.instances[0]!.emit("layoutstop");
        await next(view, m, order, 2, { layout: "force", layoutKey: "explore|inc|shared" });
        view.rerender(<ConnectionGraph model={m} {...props(order)} />);
        await waitFor(() => expect(fake.layoutCalls).toHaveLength(3));
        expect(fake.layoutCalls[2]).toMatchObject({ name: "preset", animate: false });
        expect(pos(2)["key-p1"]).toEqual({ x: 7, y: 8 });
      });

      it("places the band afresh when an outside node changed zone while in Force", async () => {
        const order = keys(3);
        const left = modelOf(3, [{ id: "x-1", seed: "key-a" }]);
        const view = await mount(left, order);
        fake.instances[0]!.emit("layoutstop");
        await next(view, left, order, 2, { layout: "force", layoutKey: "explore|inc|shared" });
        const right = modelOf(3, [{ id: "x-1", seed: "key-b" }]);
        view.rerender(<ConnectionGraph model={right} {...forceProps(order)} />);
        await act(async () => {});
        const before = fake.layoutCalls.length;
        view.rerender(<ConnectionGraph model={right} {...props(order)} />);
        await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThan(before));
        const call = fake.layoutCalls.at(-1)!;
        expect(call).toMatchObject({ name: "preset", fit: true, animate: true });
        expect(call["positions"]).toEqual(bandOf(right, order));
      });
    });

    it("leaves the outside nodes alone for an unrelated change after the band was restored", async () => {
      const order = keys(4);
      const m = modelOf(4, [{ id: "x-1", seed: "key-a" }]);
      const first = await mount(m, order);
      fake.instances[0]!.emit("layoutstop");
      first.unmount();
      fake.layoutCalls.length = 0;
      const view = render(<ConnectionGraph model={m} {...props(order)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      const withEdge = modelOf(4, [{ id: "x-1", seed: "key-a" }], [edge("x-1", "key-p0", "x-extra")]);
      await act(async () => {
        view.rerender(<ConnectionGraph model={withEdge} {...props(order)} />);
      });
      await act(async () => {
        view.rerender(<ConnectionGraph model={withEdge} {...props(order, { hiddenIds: new Set(["key-p2"]) })} />);
      });
      await flush();
      expect(fake.layoutCalls).toHaveLength(1);
    });

    it("keeps an outside node's drag until the outside nodes change, and never touches the members", async () => {
      const order = keys(4);
      const m0 = modelOf(4, [{ id: "x-1", seed: "key-a" }]);
      const view = await mount(m0, order);
      fake.instances[0]!.setPosition("x-1", { x: 1, y: 2 });
      const withEdge = modelOf(4, [{ id: "x-1", seed: "key-a" }], [edge("x-1", "key-p0", "x-extra")]);
      await act(async () => {
        view.rerender(<ConnectionGraph model={withEdge} {...props(order)} />);
      });
      expect(fake.layoutCalls).toHaveLength(1);
      const grown = modelOf(4, [{ id: "x-1", seed: "key-a" }, { id: "x-2", seed: "key-b" }]);
      await next(view, grown, order, 2);
      expect(Object.keys(pos(1)).sort()).toEqual(["x-1", "x-2"]);
    });

    it("runs every Band placement without animation under reduced motion", async () => {
      vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
      const order = keys(4);
      const m0 = modelOf(4, [{ id: "x-1", seed: "key-a" }]);
      // A fresh placement.
      const view = await mount(m0, order);
      // A membership change.
      const m1 = modelOf(5, [{ id: "x-1", seed: "key-a" }]);
      await next(view, m1, keys(5), 2);
      // An outside-only change.
      const m2 = modelOf(5, [{ id: "x-1", seed: "key-a" }, { id: "x-2", seed: "key-b" }]);
      await next(view, m2, keys(5), 3);
      // An outside node changing zone.
      const m3 = modelOf(5, [{ id: "x-1", seed: "key-b" }, { id: "x-2", seed: "key-b" }]);
      await next(view, m3, keys(5), 4);
      // A layout switch and back (a restore).
      await next(view, m3, keys(5), 5, { layout: "force", layoutKey: "explore|inc|shared" });
      await next(view, m3, keys(5), 6);
      expect(fake.layoutCalls.filter((c) => c["name"] === "preset").map((c) => c["animate"])).toEqual([false, false, false, false, false]);
    });

    it("saves a Force arrangement without a band tag, and restores it after a Band view whose order changed", async () => {
      const m = modelOf(4);
      const order = keys(4);
      const forceProps = { layout: "force" as const, layoutKey: "explore|inc|shared" };
      const view = render(<ConnectionGraph model={m} {...props(order, forceProps)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.setPosition("key-p1", { x: 33, y: 44 });
      fake.instances[0]!.emit("layoutstop");
      expect(getSavedLayout("explore|inc|shared")!.band).toBeUndefined();
      await next(view, m, order, 2);
      fake.instances[0]!.emit("layoutstop");
      expect(getSavedLayout(K)!.band).toBeDefined();
      // In Band the order changes.
      await next(view, m, [...order].reverse(), 3);
      // Back to Force: restored, not rejected.
      await next(view, m, [...order].reverse(), 4, forceProps);
      expect(fake.layoutCalls[3]).toMatchObject({ name: "preset", animate: false });
      expect(pos(3)["key-p1"]).toEqual({ x: 33, y: 44 });
    });

    it("does not lay the band out again for an outside-only change after the band was restored", async () => {
      const order = keys(8);
      const m = modelOf(8);
      const first = await mount(m, order);
      fake.instances[0]!.emit("layoutstop");
      first.unmount();
      // Back to the same graph: the band is restored, not placed.
      fake.layoutCalls.length = 0;
      const view = render(<ConnectionGraph model={m} {...props(order)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      expect(fake.layoutCalls[0]).toMatchObject({ name: "preset", animate: false });
      const withNeighbour = modelOf(8, [{ id: "x-new", seed: "key-a" }]);
      view.rerender(<ConnectionGraph model={withNeighbour} {...props(order)} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
      expect(Object.keys(pos(1))).toEqual(["x-new"]);
      expect(fake.layoutCalls[1]).toMatchObject({ fit: false });
    });
  });

  it("remembers nothing under the band key when the key changes after Band could not apply", async () => {
    const model = sharedModel();
    const without = { ...model, nodes: model.nodes.filter((n) => n.id !== "key-b"), edges: model.edges.filter((e) => e.source !== "key-b" && e.target !== "key-b") };
    const common = { ...base, sharedView: true, seedOrder: [A_ID, B_ID] as [string, string], bandOrder: order };
    const { rerender } = render(<ConnectionGraph model={without} {...common} layout="band" layoutKey="explore|r8|shared|band" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    rerender(<ConnectionGraph model={model} {...common} layout="force" layoutKey="explore|r8|shared" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));
    expect(getSavedLayout("explore|r8|shared|band")).toBeUndefined();
  });

  describe("spacing", () => {
    const p = { ...base, sharedView: true, layout: "band" as const, bandOrder: order, seedOrder: [A_ID, B_ID] as [string, string], layoutKey: "k|shared|band" };

    it("places the band identically at every step", async () => {
      const model = sharedModel();
      const expected = Object.fromEntries(bandPositions(model, ["key-a", "key-b"], order));
      for (const step of ["compact", "normal", "roomy", "spacious"] as const) {
        fake.reset();
        const view = render(<ConnectionGraph model={model} {...p} spacing={step} />);
        await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
        const at = fake.layoutCalls[0]!["positions"] as Record<string, { x: number; y: number }>;
        for (const [id, pos] of Object.entries(expected)) {
          expect(Math.abs(at[id]!.x - pos.x), `${step} ${id} x`).toBeLessThanOrEqual(0.5);
          expect(Math.abs(at[id]!.y - pos.y), `${step} ${id} y`).toBeLessThanOrEqual(0.5);
        }
        view.unmount();
      }
    });

    it("a spacing change while Band is drawn runs no layout and saves nothing under a spacing key", async () => {
      const model = sharedModel();
      const { rerender, unmount } = render(<ConnectionGraph model={model} {...p} />);
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");
      rerender(<ConnectionGraph model={model} {...p} spacing="roomy" />);
      await flush();
      expect(fake.layoutCalls).toHaveLength(1);
      fake.instances[0]!.emit("layoutstop");
      unmount();
      expect(getSavedLayout("k|shared|band|spacing=roomy")).toBeUndefined();
      expect(getSavedLayout("k|shared|band")).toBeDefined();
    });
  });
});
