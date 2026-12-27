/**
 * The shared view's graph (Feature 127): one edge per node pair, labels shown only for what is
 * hovered or selected. Fake Cytoscape. The full view keeps every edge and every label.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

import type { GraphEdge } from "../../../api/graph";
import { ConnectionGraph, toCytoscapeElements } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { fake } from "./fakeCytoscape";
import { A_ID, B_ID, proximityEdgeFixture, sharedSubgraphFixture } from "./fixtures";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

const base = { tableId: "t", summary: "s", updateMode: "incremental" as const };

/** Partner 0 has a verified edge and a co-occurrence edge to seed A, and a proximity edge to seed B. */
function parallelModel() {
  const graph = sharedSubgraphFixture(2);
  const extra: GraphEdge = {
    source_key: "key-a",
    target_key: "key-p0",
    edge_type: "CO_OCCURS_TAGS",
    layer: "co_occurrence",
    forward: true,
    specificity: null,
  };
  graph.edges.push(extra);
  return buildSubgraphModel(graph);
}

describe("toCytoscapeElements, merged", () => {
  it("draws one edge per pair, styled by the strongest member, labelled with all of them", () => {
    const model = parallelModel();
    const edges = toCytoscapeElements(model, { mergeParallel: true }).filter((d) => d.group === "edges");
    expect(model.edges).toHaveLength(5);
    expect(edges).toHaveLength(4);
    const toA = edges.find((d) => d.data["source"] === "key-a" && d.data["target"] === "key-p0");
    expect(toA?.classes).toContain("layer-verified");
    expect(toA?.data["label"]).toBe("member of · co occurs tags");
  });

  it("leaves the full view's edges alone", () => {
    const edges = toCytoscapeElements(parallelModel()).filter((d) => d.group === "edges");
    expect(edges).toHaveLength(5);
    expect(edges.some((d) => String(d.classes).includes("labels-hidden"))).toBe(false);
  });

  it("builds a merged edge only from visible members", () => {
    const model = parallelModel();
    const verified = model.edges.find((e) => e.layer === "verified" && e.target === "key-p0")!;
    const edges = toCytoscapeElements(model, { mergeParallel: true, hiddenIds: new Set([verified.id]) }).filter(
      (d) => d.group === "edges",
    );
    const toA = edges.find((d) => d.data["source"] === "key-a" && d.data["target"] === "key-p0");
    expect(toA?.classes).toContain("layer-co_occurrence");
    expect(toA?.data["label"]).toBe("co occurs tags");
    const all = model.edges.filter((e) => e.target === "key-p1" || e.source === "key-p1").map((e) => e.id);
    expect(toCytoscapeElements(model, { mergeParallel: true, hiddenIds: new Set(all) }).filter(
      (d) => d.group === "edges" && (d.data["source"] === "key-p1" || d.data["target"] === "key-p1"),
    )).toHaveLength(0);
  });

  it("keeps the evidence tap data on a merged edge whose proximity member is not the winner", () => {
    const graph = sharedSubgraphFixture(1);
    graph.edges.push(proximityEdgeFixture("key-a", "key-p0", { verdict: "coincidence" }));
    const model = buildSubgraphModel(graph);
    const edges = toCytoscapeElements(model, { mergeParallel: true }).filter((d) => d.group === "edges");
    const toA = edges.find((d) => d.data["source"] === "key-a" && d.data["target"] === "key-p0");
    expect(toA?.classes).toContain("layer-verified");
    expect(toA?.classes).not.toContain("verdict-");
    expect(toA?.data["sourceEntityId"]).toBe(A_ID);
    expect(toA?.data["targetEntityId"]).toBe("partner-0");
    // No proximity member: nothing to open.
    const toB = edges.find((d) => String(d.data["id"]).includes("key-b"));
    expect(toB?.data["sourceEntityId"]).toBe(B_ID);
    const model2 = buildSubgraphModel(sharedSubgraphFixture(1));
    const verifiedOnly = toCytoscapeElements(model2, { mergeParallel: true }).find(
      (d) => d.group === "edges" && d.data["layer"] === "verified",
    );
    expect(verifiedOnly?.data["sourceEntityId"]).toBeUndefined();
  });
});

describe("ConnectionGraph in the shared view", () => {
  beforeEach(() => {
    fake.reset();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  const start = async (shared: boolean) => {
    const onEdgeSelect = vi.fn();
    render(<ConnectionGraph model={parallelModel()} {...base} sharedView={shared} onEdgeSelect={onEdgeSelect} />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    return { cy: fake.instances[0]!, onEdgeSelect };
  };
  const edgeIds = (cy: (typeof fake.instances)[number]) => cy.added.filter((d) => d.group === "edges").map((d) => String(d.data["id"]));

  it("hides every edge label until something is hovered or selected", async () => {
    const { cy } = await start(true);
    expect(cy.withClass("labels-hidden")).toHaveLength(4);
    expect(cy.withClass("show-label")).toEqual([]);
  });

  it("shows a label on a hovered edge, and hides it again on leaving", async () => {
    const { cy } = await start(true);
    const [first, second] = edgeIds(cy);
    cy.emit("mouseover", first!);
    expect(cy.withClass("show-label")).toEqual([first]);
    cy.emit("mouseout", first!);
    cy.emit("select", second!);
    expect(cy.withClass("show-label")).toEqual([second]);
    cy.emit("unselect", second!);
    expect(cy.withClass("show-label")).toEqual([]);
  });

  it("shows the labels of both connections of a selected or hovered partner", async () => {
    const { cy } = await start(true);
    cy.emit("select", "key-p0");
    const lit = cy.withClass("show-label");
    expect(lit).toHaveLength(2);
    cy.emit("unselect", "key-p0");
    cy.emit("mouseover", "key-p1");
    expect(cy.withClass("show-label")).toHaveLength(2);
    cy.emit("mouseout", "key-p1");
    expect(cy.withClass("show-label")).toEqual([]);
  });

  it("opens the evidence for a tapped merged edge with a proximity member", async () => {
    const { cy, onEdgeSelect } = await start(true);
    const toB = edgeIds(cy).find((id) => id.includes("key-b"))!;
    cy.emit("tap", toB);
    expect(onEdgeSelect).toHaveBeenCalledWith(B_ID, "partner-0");
    onEdgeSelect.mockClear();
    const toA = edgeIds(cy).find((id) => id.includes("key-a") && id.includes("key-p0"))!;
    cy.emit("tap", toA);
    expect(onEdgeSelect).not.toHaveBeenCalled();
  });

  it("keeps every edge and no hidden label in the full view", async () => {
    const { cy } = await start(false);
    expect(edgeIds(cy)).toHaveLength(5);
    expect(cy.withClass("labels-hidden")).toEqual([]);
    cy.emit("mouseover", edgeIds(cy)[0]!);
    expect(cy.withClass("show-label")).toEqual([]);
  });
});
