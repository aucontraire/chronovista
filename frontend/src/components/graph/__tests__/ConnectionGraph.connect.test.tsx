/**
 * FR-026 guard: ConnectionGraph still renders Connect chains correctly after the
 * long-lived-instance refactor (Feature 115). Cytoscape is replaced by a recording fake.
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { GraphEdge, GraphSubgraph } from "../../../api/graph";
import { buildConnectionModel, buildSubgraphModel } from "../connectionModel";
import { A_ID, B_ID, fixtureConnection, fixtureSubgraph, noPathConnection } from "./fixtures";

import { fake as h } from "./fakeCytoscape";
import type { FakeCy } from "./fakeCytoscape";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

import { ConnectionGraph, toCytoscapeElements } from "../ConnectionGraph";

describe("ConnectionGraph (Connect no-regression, FR-026)", () => {
  beforeEach(() => {
    h.reset();
    // The global test setup's ResizeObserver stub is not constructible.
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it("adds Connect's chain nodes and edges with their roles and kinds", async () => {
    const model = buildConnectionModel(fixtureConnection());
    render(<ConnectionGraph model={model} tableId="t" summary="s" />);
    await waitFor(() => expect(h.instances).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    await waitFor(() => expect(cy.added.length).toBeGreaterThan(0));

    const nodes = cy.added.filter((e) => e.group === "nodes");
    expect(nodes).toHaveLength(model.nodes.length);
    expect(nodes.map((n) => n.classes).sort()).toEqual(model.nodes.map((n) => n.role).sort());
    const edges = cy.added.filter((e) => e.group === "edges");
    expect(edges.some((e) => e.classes?.includes("shared_category"))).toBe(true);
    expect(edges.some((e) => e.classes?.includes("overlay"))).toBe(true);
  });

  it("runs a full randomized, fitted layout excluding overlay edges", async () => {
    render(<ConnectionGraph model={buildConnectionModel(fixtureConnection())} tableId="t" summary="s" />);
    await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
    expect(h.layoutCalls[0]).toMatchObject({ name: "fcose", randomize: true, fit: true });
  });

  it("applies a new model in place: never destroys the instance, replaces elements, re-lays out", async () => {
    const { rerender } = render(
      <ConnectionGraph model={buildConnectionModel(fixtureConnection())} tableId="t" summary="s" />,
    );
    await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;

    rerender(<ConnectionGraph model={buildConnectionModel(noPathConnection())} tableId="t" summary="s" />);
    await waitFor(() => expect(h.layoutCalls.length).toBeGreaterThanOrEqual(2));
    expect(h.instances).toHaveLength(1);
    expect(cy.destroy).not.toHaveBeenCalled();
    // Connect semantics preserved: "replace" mode re-randomizes and fits.
    expect(h.layoutCalls[1]).toMatchObject({ randomize: true, fit: true });
  });

  it("destroys the instance only on unmount", async () => {
    const { unmount } = render(
      <ConnectionGraph model={buildConnectionModel(fixtureConnection())} tableId="t" summary="s" />,
    );
    await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    unmount();
    expect(cy.destroy).toHaveBeenCalledTimes(1);
  });

  it("keeps positions in incremental mode: no randomize/fit, existing nodes pinned", async () => {
    const model = buildConnectionModel(fixtureConnection());
    const { rerender } = render(
      <ConnectionGraph model={{ ...model, nodes: model.nodes.slice(0, 2), edges: [] }} tableId="t" summary="s" updateMode="incremental" />,
    );
    await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
    rerender(<ConnectionGraph model={model} tableId="t" summary="s" updateMode="incremental" />);
    await waitFor(() => expect(h.layoutCalls).toHaveLength(2));
    expect(h.layoutCalls[1]).toMatchObject({ randomize: false, fit: false });
    expect((h.layoutCalls[1] as { fixedNodeConstraint: unknown[] }).fixedNodeConstraint).toHaveLength(2);
  });

  it("resizes the canvas (without re-laying out) when the container resizes", async () => {
    let trigger: () => void = () => undefined;
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: () => void) {
          trigger = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    vi.stubGlobal("requestAnimationFrame", (cb: () => void) => {
      cb();
      return 1;
    });
    render(<ConnectionGraph model={buildConnectionModel(fixtureConnection())} tableId="t" summary="s" />);
    await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    const resizesBefore = cy.resize.mock.calls.length;
    trigger();
    expect(cy.resize).toHaveBeenCalledTimes(resizesBefore + 1);
    expect(h.layoutCalls).toHaveLength(1);
  });

  it("draws a proximity edge with its own class, a video-count label and both entity ids", async () => {
    const base = fixtureSubgraph(1);
    const model = buildSubgraphModel({
      ...base,
      nodes: [
        ...base.nodes,
        { node_key: "entity:p1", node: { ...base.nodes[2]!.node, entity_id: "p1", name: "Ilsa Varga" } },
      ],
      edges: [
        {
          source_key: "key-a",
          target_key: "entity:p1",
          edge_type: "PROXIMITY",
          layer: "proximity",
          forward: true,
          specificity: null,
          proximity: { video_count: 1, closest_gap_seconds: 3, verdict: null, updating: false },
        },
      ],
    });
    render(<ConnectionGraph model={model} tableId="t" summary="s" />);
    await waitFor(() => expect(h.instances).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    await waitFor(() => expect(cy.added.length).toBeGreaterThan(0));

    const edge = cy.added.find((e) => e.group === "edges");
    expect(edge?.classes).toContain("layer-proximity");
    expect(edge?.classes).not.toContain("overlay");
    expect(edge?.data["label"]).toBe("1 video");
    expect(edge?.data["sourceEntityId"]).toBe("11111111-1111-4111-8111-111111111111");
    expect(edge?.data["targetEntityId"]).toBe("p1");
  });

  describe("proximity edge updates and verdict badges", () => {
    function proximityModel(
      videoCount: number,
      verdict: "coincidence" | null = null,
    ): ReturnType<typeof buildSubgraphModel> {
      const base = fixtureSubgraph(1);
      return buildSubgraphModel({
        ...base,
        nodes: [
          ...base.nodes,
          { node_key: "entity:p1", node: { ...base.nodes[2]!.node, entity_id: "p1", name: "Ilsa Varga" } },
        ],
        edges: [
          {
            source_key: "key-a",
            target_key: "entity:p1",
            edge_type: "PROXIMITY",
            layer: "proximity",
            forward: true,
            specificity: null,
            proximity: { video_count: videoCount, closest_gap_seconds: 3, verdict, updating: false },
          },
        ],
      });
    }

    it("updates an existing edge's label and classes in place, without a layout", async () => {
      const { rerender } = render(
        <ConnectionGraph model={proximityModel(2)} tableId="t" summary="s" updateMode="incremental" />,
      );
      await waitFor(() => expect(h.layoutCalls).toHaveLength(1));
      const cy = h.instances[0] as FakeCy;
      const edgeId = cy.added.find((e) => e.group === "edges")!.data["id"] as string;
      expect(cy.added.find((e) => e.data["id"] === edgeId)?.data["label"]).toBe("2 videos");

      rerender(
        <ConnectionGraph model={proximityModel(5, "coincidence")} tableId="t" summary="s" updateMode="incremental" />,
      );
      await waitFor(() => expect(cy.withClass("verdict-coincidence")).toContain(edgeId));

      expect(cy.added.find((e) => e.data["id"] === edgeId)?.data["label"]).toBe(
        "5 videos · reviewed: coincidence",
      );
      expect(cy.withClass("layer-proximity")).toContain(edgeId);
      expect(h.layoutCalls).toHaveLength(1);
      expect(cy.added.filter((e) => e.group === "edges")).toHaveLength(1);
    });

    it("labels a reviewed proximity edge with its verdict in words and a verdict class", async () => {
      render(<ConnectionGraph model={proximityModel(3, "coincidence")} tableId="t" summary="s" />);
      await waitFor(() => expect(h.instances[0]?.added.length).toBeGreaterThan(0));
      const edge = h.instances[0]!.added.find((e) => e.group === "edges");
      expect(edge?.data["label"]).toBe("3 videos · reviewed: coincidence");
      expect(edge?.classes).toContain("verdict-coincidence");
    });
  });
});

const proximityEdge = (updating = false): GraphEdge => ({
  source_key: "key-a",
  target_key: "key-b",
  edge_type: "PROXIMITY",
  layer: "proximity",
  forward: true,
  specificity: null,
  proximity: { video_count: 2, closest_gap_seconds: 3, verdict: null, updating },
});

const verifiedEdge: GraphEdge = {
  source_key: "key-a",
  target_key: "key-b",
  edge_type: "RELATED_TO",
  layer: "verified",
  forward: true,
  specificity: null,
};

function subgraph(...edges: GraphEdge[]): GraphSubgraph {
  return { ...fixtureSubgraph(0), edges };
}

const edgeId = (cy: FakeCy, layer: string) =>
  String(cy.added.find((e) => e.group === "edges" && e.data["layer"] === layer)!.data["id"]);

describe("ConnectionGraph edge selection", () => {
  beforeEach(() => {
    h.reset();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  async function mount(sub: GraphSubgraph, onEdgeSelect = vi.fn(), onNodeExpand = vi.fn()) {
    render(
      <ConnectionGraph
        model={buildSubgraphModel(sub)}
        tableId="t"
        summary="s"
        updateMode="incremental"
        onEdgeSelect={onEdgeSelect}
        onNodeExpand={onNodeExpand}
      />,
    );
    await waitFor(() => expect(h.instances).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    await waitFor(() => expect(cy.added.length).toBeGreaterThan(0));
    return { cy, onEdgeSelect, onNodeExpand };
  }

  it("calls onEdgeSelect once with the two entities when a proximity edge is tapped", async () => {
    const { cy, onEdgeSelect } = await mount(subgraph(proximityEdge()));
    cy.emit("tap", edgeId(cy, "proximity"));
    expect(onEdgeSelect).toHaveBeenCalledTimes(1);
    expect(onEdgeSelect).toHaveBeenCalledWith(A_ID, B_ID);
  });

  it("does not call it for a tapped node or for a non-proximity edge", async () => {
    const { cy, onEdgeSelect, onNodeExpand } = await mount(subgraph(proximityEdge(), verifiedEdge));
    cy.emit("tap", "key-a");
    cy.emit("tap", edgeId(cy, "verified"));
    expect(onEdgeSelect).not.toHaveBeenCalled();
    // A node's double-click is still an expansion, not a selection.
    cy.emit("tap", "key-a");
    fireEvent.doubleClick(screen.getByTestId("connection-graph"));
    expect(onNodeExpand).toHaveBeenCalledWith(A_ID);
    expect(onEdgeSelect).not.toHaveBeenCalled();
    // A double-click after the last tap landed on an edge expands nothing.
    cy.emit("tap", "key-a");
    cy.emit("tap", edgeId(cy, "verified"));
    fireEvent.doubleClick(screen.getByTestId("connection-graph"));
    expect(onNodeExpand).toHaveBeenCalledTimes(1);
  });

  it("reads the latest callback without rebuilding the instance", async () => {
    const first = vi.fn();
    const second = vi.fn();
    const sub = subgraph(proximityEdge());
    const { rerender } = render(
      <ConnectionGraph model={buildSubgraphModel(sub)} tableId="t" summary="s" onEdgeSelect={first} />,
    );
    await waitFor(() => expect(h.instances).toHaveLength(1));
    const cy = h.instances[0] as FakeCy;
    await waitFor(() => expect(cy.added.length).toBeGreaterThan(0));
    rerender(<ConnectionGraph model={buildSubgraphModel(sub)} tableId="t" summary="s" onEdgeSelect={second} />);
    cy.emit("tap", edgeId(cy, "proximity"));
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
    expect(h.instances).toHaveLength(1);
  });
});

const classesOf = (el: { classes?: string | string[] | undefined }) =>
  [el.classes ?? []].flat().flatMap((c) => c.split(" "));

describe("an updating proximity edge", () => {
  const edgeOf = (updating: boolean) =>
    toCytoscapeElements(buildSubgraphModel(subgraph(proximityEdge(updating)))).find((e) => e.group === "edges")!;

  it("carries a class for its dashed style and a label that says so", () => {
    const edge = edgeOf(true);
    expect(classesOf(edge)).toContain("updating");
    expect(classesOf(edge)).toContain("layer-proximity");
    expect(edge.data["label"]).toBe("2 videos · updating");
  });

  it("has neither when its transcripts are settled", () => {
    const edge = edgeOf(false);
    expect(classesOf(edge)).not.toContain("updating");
    expect(edge.data["label"]).toBe("2 videos");
  });
});
