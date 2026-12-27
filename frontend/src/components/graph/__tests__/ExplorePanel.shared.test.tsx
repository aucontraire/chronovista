/**
 * ExplorePanel — the shared-partners view (Feature 127, US1): control, request, wording, failure,
 * pending polling, additions and their marks.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

import type { GraphSubgraph } from "../../../api/graph";
import type { ConnectionModel } from "../connectionModel";
import { toCytoscapeElements } from "../ConnectionGraph";
import { ExplorePanel } from "../ExplorePanel";
import { A_ID, B_ID, PANEL_STATE, fixtureSubgraph, proximitySummaryFixture, sharedPartnerFixture, sharedSubgraphFixture } from "./fixtures";

const hookMock = vi.fn();
let expansionResults: (GraphSubgraph | undefined)[] = [];
const expansionsHook = vi.fn();
vi.mock("../../../hooks/useNeighborhood", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useNeighborhood")>()),
  useNeighborhood: (...args: unknown[]) => hookMock(...args),
  useExpansions: (...args: unknown[]) => {
    expansionsHook(...args);
    return { results: expansionResults, pending: 0, failed: 0 };
  },
}));
vi.mock("../../../hooks/useProximityPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useProximityPartners")>()),
  useProximityPartners: () => ({ page: undefined, isLoading: true, isError: false, refetch: vi.fn() }),
  useProximityPairs: (pairs: unknown[]) => pairs.map(() => undefined),
}));
const sharedListHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => sharedListHook(...args),
}));

interface GraphStubProps {
  model: ConnectionModel;
  seedOrder?: [string, string];
  layoutKey?: string;
  sharedView?: boolean;
  onEdgeSelect?: (a: string, b: string) => void;
}
const graphProps: GraphStubProps[] = [];
vi.mock("../ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../ConnectionGraph")>()),
  ConnectionGraph: (props: GraphStubProps) => {
    graphProps.push(props);
    return <div data-testid="connection-graph" />;
  },
}));

const result = (overrides: Record<string, unknown> = {}) => ({
  subgraph: undefined,
  isLoading: false,
  isPlaceholderData: false,
  failure: null,
  refetch: vi.fn(),
  ...overrides,
});

type Props = Partial<React.ComponentProps<typeof ExplorePanel>>;
const panel = (props: Props = {}) => (
  <ExplorePanel
    {...PANEL_STATE}
    proximityOn={false}
    onProximityOnChange={vi.fn()}
    onProximityChange={vi.fn()}
    seeds={[A_ID, B_ID]}
    shared
    {...props}
  />
);

describe("ExplorePanel shared view", () => {
  beforeEach(() => {
    hookMock.mockReset();
    expansionsHook.mockReset();
    sharedListHook.mockReset();
    sharedListHook.mockReturnValue({ page: undefined, isLoading: true, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    graphProps.length = 0;
    expansionResults = [];
  });

  it("offers the control only with two distinct seeds, with its help text", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(2) }));
    const { rerender } = render(panel({ shared: false, seeds: [A_ID] }));
    expect(screen.queryByRole("checkbox", { name: "Only partners shared by both seeds" })).not.toBeInTheDocument();
    rerender(panel({ shared: false, seeds: [A_ID, A_ID] }));
    expect(screen.queryByRole("checkbox", { name: "Only partners shared by both seeds" })).not.toBeInTheDocument();
    rerender(panel({ shared: false }));
    const box = screen.getByRole("checkbox", { name: "Only partners shared by both seeds" });
    expect(box).not.toBeChecked();
    expect(box).toHaveAccessibleDescription(
      "Shows the two seeds and only the entities, categories and Wikidata items connected to both, on the layers that are on.",
    );
  });

  it("reports the toggle and requests shared only when on, never for an expansion", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(2) }));
    const onSharedChange = vi.fn();
    const { rerender } = render(panel({ shared: false, onSharedChange }));
    expect(hookMock.mock.calls.at(-1)?.[1]).toMatchObject({ shared: false });
    fireEvent.click(screen.getByRole("checkbox", { name: "Only partners shared by both seeds" }));
    expect(onSharedChange).toHaveBeenCalledWith(true);
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    rerender(panel({ onSharedChange }));
    expect(hookMock.mock.calls.at(-1)?.[1]).toMatchObject({ shared: true });
    expect(expansionsHook.mock.calls.at(-1)?.[1]).toMatchObject({ shared: false });
  });

  it("draws the seeds and the shared partners, with the seeds' address order", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    render(panel({ seeds: [B_ID, A_ID] }));
    const props = graphProps.at(-1)!;
    expect(props.model.nodes.map((n) => n.id).sort()).toEqual(["key-a", "key-b", "key-p0", "key-p1"]);
    expect(props.seedOrder).toEqual([B_ID, A_ID]);
    expect(props.layoutKey).toBe(`explore|${B_ID}>${A_ID}|shared`);
  });

  it("merges parallel edges and explains hidden labels only in the shared view", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    const { rerender } = render(panel());
    expect(graphProps.at(-1)?.sharedView).toBe(true);
    expect(screen.getByTestId("shared-graph-help")).toHaveTextContent(
      "Hover or select a line or partner to see its connections. The table below lists every connection.",
    );
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(2) }));
    rerender(panel({ shared: false }));
    expect(graphProps.at(-1)?.sharedView).toBe(false);
    expect(screen.queryByTestId("shared-graph-help")).not.toBeInTheDocument();
  });

  it("says how many partners are shared, with the order and help lines", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    render(panel());
    expect(screen.getByTestId("shared-count")).toHaveTextContent("2 partners shared by both");
    expect(screen.getByTestId("shared-order")).toHaveTextContent(
      "Ordered by the weaker of the two transcript connections, then by relationship kind.",
    );
    expect(screen.getByText("Categories with more than 500 members aren't compared.")).toBeInTheDocument();
    expect(screen.getByText("Verified relationships and categories are as of the last graph export.")).toBeInTheDocument();
    expect(screen.queryByTestId("explore-count")).not.toBeInTheDocument();
  });

  it("uses the singular for one partner, and names the limit in force", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1) }));
    render(panel({ maxCategorySize: 40 }));
    expect(screen.getByTestId("shared-count")).toHaveTextContent("1 partner shared by both");
    expect(screen.getByText("Categories with more than 40 members aren't compared.")).toBeInTheDocument();
  });

  it("says 'Showing n of N' when the quota cuts, and offers the whole list", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3, 90) }));
    render(panel());
    expect(screen.getByTestId("shared-count")).toHaveTextContent("Showing 3 of 90 partners shared by both");
    expect(screen.getByRole("button", { name: /See all 90/ })).toBeInTheDocument();
  });

  it("says why nothing is shared, naming the layers, window and range", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(0, 0, { layers: ["verified", "category", "proximity"] }) }));
    render(panel({ proximityOn: true }));
    expect(screen.getByTestId("shared-count")).toHaveTextContent(
      "No partners shared by both under the current settings: verified relationships, shared categories, transcript proximity; 30 s; any number of videos.",
    );
    expect(screen.queryByTestId("shared-order")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /See all/ })).not.toBeInTheDocument();
  });

  it("omits the window and range when the transcript layer is off", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(0, 0) }));
    render(panel());
    expect(screen.getByTestId("shared-count")).toHaveTextContent(
      "No partners shared by both under the current settings: verified relationships, shared categories.",
    );
    expect(screen.getByTestId("shared-count").textContent).not.toContain(" s;");
  });

  it("names the layers that could not be compared and the seed outside the graph", () => {
    const g = sharedSubgraphFixture(1, 1, { unavailable_layers: ["verified", "category"] });
    g.nodes[0] = { node_key: `entity:${A_ID}`, node: g.nodes[0]!.node };
    hookMock.mockReturnValue(result({ subgraph: g }));
    render(panel());
    expect(screen.getByTestId("shared-unavailable-layers")).toHaveTextContent(
      "Verified relationships and shared categories can't be compared: Entity A isn't in the exported graph.",
    );
  });

  it("names transcript proximity when a seed is not a live library entity", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1, 1, { unavailable_layers: ["proximity"] }) }));
    render(panel({ proximityOn: true }));
    expect(screen.getByTestId("shared-unavailable-layers")).toHaveTextContent(
      "Transcript proximity can't be compared:",
    );
  });

  it("shows 'Shared partners unavailable.' with Retry and no count when the read fails", () => {
    const refetch = vi.fn();
    hookMock.mockReturnValue(result({ failure: { kind: "error" }, refetch }));
    render(panel());
    expect(screen.getByTestId("shared-unavailable")).toHaveTextContent("Shared partners unavailable.");
    expect(screen.queryByTestId("shared-count")).not.toBeInTheDocument();
    expect(screen.queryByTestId("explore-error")).not.toBeInTheDocument();
    fireEvent.click(within(screen.getByTestId("shared-unavailable")).getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalled();
  });

  it("shows the pending notice for a seed whose transcripts are updating, and drops it when they settle", () => {
    const pending = sharedSubgraphFixture(1, 1, { layers: ["verified", "proximity"] });
    pending.proximity = [proximitySummaryFixture(A_ID, { pending_transcripts: 2 }), proximitySummaryFixture(B_ID)];
    hookMock.mockReturnValue(result({ subgraph: pending }));
    const { rerender } = render(panel({ proximityOn: true }));
    expect(screen.getByTestId("proximity-notice-pending")).toHaveTextContent("2 transcripts are being recomputed");
    const settled = { ...pending, proximity: [proximitySummaryFixture(A_ID), proximitySummaryFixture(B_ID)] };
    hookMock.mockReturnValue(result({ subgraph: settled }));
    rerender(panel({ proximityOn: true }));
    expect(screen.queryByTestId("proximity-notice-pending")).not.toBeInTheDocument();
  });

  it("draws an expansion's neighbours and marks them 'added by expansion'", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1) }));
    const extra = fixtureSubgraph(1);
    expansionResults = [{ ...extra, nodes: [...extra.nodes, { node_key: "key-x", node: { ...extra.nodes[2]!.node, name: "Neighbour X" } }] }];
    render(panel());
    const nodes = graphProps.at(-1)!.model.nodes;
    expect(nodes.find((n) => n.id === "key-p0")?.mark).toBeUndefined();
    expect(nodes.find((n) => n.id === "key-x")?.mark).toBe("added by expansion");
    // The mark is what is read: in the canvas label and in the table.
    const label = toCytoscapeElements(graphProps.at(-1)!.model).find((e) => e.data["id"] === "key-x")?.data["label"];
    expect(label).toBe("Neighbour X (added by expansion)");
    // The table lists edges, so it shows the mark on a node that has one.
    expect(screen.getByRole("table")).toHaveTextContent("Neighbor 0 (added by expansion)");
  });

  it("an edge click in the shared graph opens the evidence as today", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1) }));
    const onShowEvidence = vi.fn();
    render(panel({ onShowEvidence }));
    act(() => graphProps.at(-1)!.onEdgeSelect?.(B_ID, "partner-0"));
    expect(onShowEvidence).toHaveBeenCalledWith(B_ID, "partner-0");
  });

  it("opens the list from 'See all', passing the neighbourhood's first partners, and Add draws the partner with both edges", () => {
    const g = sharedSubgraphFixture(1, 3);
    hookMock.mockReturnValue(result({ subgraph: g }));
    const row = sharedPartnerFixture(7);
    sharedListHook.mockReturnValue({
      page: { summary: g.shared, items: [row], limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(panel());
    fireEvent.click(screen.getByRole("button", { name: /See all 3/ }));
    expect(sharedListHook.mock.calls.at(-1)![0]).toMatchObject({ first: { items: g.shared_first_page } });
    fireEvent.click(screen.getByRole("button", { name: /^Add to graph/ }));
    const model = graphProps.at(-1)!.model;
    expect(model.nodes.find((n) => n.id === "key-p7")).toBeDefined();
    expect(model.edges.filter((e) => e.source === "key-a" || e.target === "key-p7").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: /^Remove/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Remove/ }));
    expect(graphProps.at(-1)!.model.nodes.find((n) => n.id === "key-p7")).toBeUndefined();
  });

  it("marks an added partner 'outside current settings' once a layer it relied on is off", () => {
    const g = sharedSubgraphFixture(1, 3);
    hookMock.mockReturnValue(result({ subgraph: g }));
    const row = sharedPartnerFixture(7);
    sharedListHook.mockReturnValue({
      page: { summary: g.shared, items: [row], limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    // Seed B's side is a verified edge here, so it needs the verified layer.
    row.to_b = { seed_entity_id: B_ID, edges: [{ ...row.to_a.edges[0]!, source_key: "key-b" }] };
    const withLayers = (layers: ReadonlySet<"verified" | "category">) => panel({ layers });
    const { rerender } = render(withLayers(new Set(["verified", "category"])));
    fireEvent.click(screen.getByRole("button", { name: /See all 3/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Add to graph/ }));
    expect(graphProps.at(-1)!.model.nodes.find((n) => n.id === "key-p7")?.mark).toBeUndefined();
    rerender(withLayers(new Set(["category"])));
    expect(graphProps.at(-1)!.model.nodes.find((n) => n.id === "key-p7")?.mark).toBe("outside current settings");
  });
});
