/**
 * Expanding a node grows the graph IN PLACE (Feature 115, US3: FR-020 / SC-010): the real
 * ConnectionGraph over a fake Cytoscape — no rebuild, positions/pan/zoom preserved, and the
 * double-click wiring. Merge, ceiling and the table action are in ExplorePanel.expand.test.tsx.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { ConnectionGraph } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { fake } from "./fakeCytoscape";
import { fixtureSubgraph } from "./fixtures";

vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);

describe("ConnectionGraph in-place growth (FR-020 / SC-010)", () => {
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

  it("adds neighbors without rebuilding, pinning placed nodes and leaving pan/zoom alone", async () => {
    const small = buildSubgraphModel(fixtureSubgraph(2));
    const big = buildSubgraphModel(fixtureSubgraph(6));
    const { rerender } = render(
      <ConnectionGraph model={small} tableId="t" summary="s" updateMode="incremental" />,
    );
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    const cy = fake.instances[0]!;
    cy.setPosition("key-a", { x: 10, y: 20 });
    cy.setPosition("key-n0", { x: -30, y: 5 });

    rerender(<ConnectionGraph model={big} tableId="t" summary="s" updateMode="incremental" />);
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(2));

    expect(fake.instances).toHaveLength(1);
    expect(cy.destroy).not.toHaveBeenCalled();
    expect(cy.fit).not.toHaveBeenCalled();
    expect(cy.zoom).not.toHaveBeenCalled();
    expect(cy.pan).not.toHaveBeenCalled();
    expect(fake.layoutCalls[1]).toMatchObject({ randomize: false, fit: false });
    const pinned = fake.layoutCalls[1]!["fixedNodeConstraint"] as {
      nodeId: string;
      position: { x: number; y: number };
    }[];
    expect(pinned).toHaveLength(small.nodes.length);
    expect(pinned.find((p) => p.nodeId === "key-a")?.position).toEqual({ x: 10, y: 20 });
    expect(pinned.find((p) => p.nodeId === "key-n0")?.position).toEqual({ x: -30, y: 5 });
    // Only the new elements were added to the live instance.
    const addedNodes = cy.added.filter((d) => d.group === "nodes").map((d) => d.data["id"]);
    expect(addedNodes).toHaveLength(big.nodes.length);
    expect(new Set(addedNodes).size).toBe(big.nodes.length);
  });

  describe("double-click expansion", () => {
    async function mountWithCategory() {
      const onNodeExpand = vi.fn();
      const sub = fixtureSubgraph(2);
      sub.nodes.push({
        node_key: "key-cat",
        node: { entity_id: null, name: "Cat", label: "Category", is_bridge: true, kb_degree: null, specificity: 3 },
      });
      render(
        <ConnectionGraph
          model={buildSubgraphModel(sub)}
          tableId="t"
          summary="s"
          updateMode="incremental"
          onNodeExpand={onNodeExpand}
        />,
      );
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      return { cy: fake.instances[0]!, onNodeExpand, container: screen.getByTestId("connection-graph") };
    }

    it("expands the node last tapped when the browser reports a double-click, and ignores one without an entity id", async () => {
      const { cy, onNodeExpand, container } = await mountWithCategory();
      cy.emit("tap", "key-cat");
      fireEvent.doubleClick(container);
      expect(onNodeExpand).not.toHaveBeenCalled();
      cy.emit("tap", "key-n1");
      fireEvent.doubleClick(container);
      expect(onNodeExpand).toHaveBeenCalledExactlyOnceWith("n1");
    });

    it("expands once for one tap and one double-click, and not again without a new tap", async () => {
      const { cy, onNodeExpand, container } = await mountWithCategory();
      cy.emit("tap", "key-n1");
      fireEvent.doubleClick(container);
      fireEvent.doubleClick(container);
      expect(onNodeExpand).toHaveBeenCalledTimes(1);
    });

    it("does not expand when the last tap was on the background or an edge", async () => {
      const { cy, onNodeExpand, container } = await mountWithCategory();
      cy.emit("tap", "key-n1");
      cy.emit("tap");
      fireEvent.doubleClick(container);
      expect(onNodeExpand).not.toHaveBeenCalled();
    });

    it("no longer expands on Cytoscape's own dbltap", async () => {
      const { cy, onNodeExpand } = await mountWithCategory();
      cy.emit("tap", "key-n1");
      cy.emit("dbltap", "key-n1");
      expect(onNodeExpand).not.toHaveBeenCalled();
    });
  });
});
