/**
 * ExplorePanel — Explore renders a neighborhood subgraph, not chains (Feature 115, US1).
 * The Cytoscape canvas is stubbed; the stub records the model it is given and the panel's
 * table is asserted by role.
 */

import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

import type {
  GraphEdge,
  GraphSubgraph,
  ProximityLayerSummary,
  ProximityPairStatus,
  ProximityPartner,
  ProximityPartnerPage,
  ProximityRequest,
} from "../../../api/graph";
import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";

import type { ConnectionModel } from "../connectionModel";
import { toCytoscapeElements } from "../ConnectionGraph";
import { ExplorePanel, NODE_CEILING } from "../ExplorePanel";
import { PANEL_STATE, fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";

const hookMock = vi.fn();
let expansionResults: (GraphSubgraph | undefined)[] = [];
vi.mock("../../../hooks/useNeighborhood", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useNeighborhood")>()),
  useNeighborhood: (...args: unknown[]) => hookMock(...args),
  useExpansions: () => ({ results: expansionResults, pending: 0, failed: 0 }),
}));

const partnersHook = vi.fn();
const pairsHook = vi.fn();
vi.mock("../../../hooks/useProximityPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useProximityPartners")>()),
  useProximityPartners: (...args: unknown[]) => partnersHook(...args),
  useProximityPairs: (...args: unknown[]) => pairsHook(...args),
}));

interface GraphStubProps {
  model: ConnectionModel;
  updateMode?: string;
  layoutKey?: string;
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

function result(overrides: Record<string, unknown> = {}) {
  return { subgraph: undefined, isLoading: false, failure: null, refetch: vi.fn(), ...overrides };
}

describe("ExplorePanel", () => {
  beforeEach(() => {
    hookMock.mockReset();
    partnersHook.mockReset();
    pairsHook.mockReset();
    pairsHook.mockImplementation((pairs: unknown[]) => pairs.map(() => undefined));
    graphProps.length = 0;
    expansionResults = [];
  });

  it("renders a subgraph of >=10 nodes across >=2 trust layers, carrying each backend layer", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(12) }));
    render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a", "b"]} />);

    const props = graphProps.at(-1);
    expect(props?.updateMode).toBe("incremental");
    const elements = toCytoscapeElements(props!.model);
    const nodes = elements.filter((e) => e.group === "nodes");
    const edges = elements.filter((e) => e.group === "edges");
    expect(nodes.length).toBeGreaterThanOrEqual(10);
    // Cytoscape element ids are the server node_key.
    expect(nodes.map((n) => n.data["id"])).toContain("key-n3");
    const layers = new Set(edges.map((e) => e.data["layer"]));
    expect(layers.size).toBeGreaterThanOrEqual(2);
    for (const e of edges) expect(e.classes).toContain(`layer-${String(e.data["layer"])}`);
    // Seeds get the endpoint roles; the accessible table lists every edge.
    expect(nodes.find((n) => n.data["id"] === "key-a")?.classes).toBe("endpoint-a");
    const rows = within(screen.getByRole("table")).getAllByRole("row");
    expect(rows).toHaveLength(1 + 12);
  });

  it("shows 'showing N of M' only when more neighbors exist than are rendered", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(12, 340) }));
    const { rerender } = render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
    expect(screen.getByTestId("explore-count")).toHaveTextContent("Showing 14 of 340 nodes");

    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(12) }));
    rerender(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
    expect(screen.getByTestId("explore-count")).toHaveTextContent("Showing all 14 nodes");
  });

  it("keys the remembered arrangement by the ordered seeds and the shared state, so another pair never restores it", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(5) }));
    const panel = (seeds: string[], shared = false) => (
      <ExplorePanel {...PANEL_STATE} shared={shared} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={seeds} />
    );
    const { rerender } = render(panel(["a", "b"]));
    const first = graphProps.at(-1)?.layoutKey;
    expect(first).toBe("explore|a>b|full");
    // Deliberately order-dependent since Feature 127: seed one sits left and seed two right, so
    // swapping the seeds mirrors the picture and must not restore the other order's arrangement.
    // (The request and its cache stay order-independent; see useNeighborhood.)
    rerender(panel(["b", "a"]));
    expect(graphProps.at(-1)?.layoutKey).toBe("explore|b>a|full");
    rerender(panel(["a", "c"]));
    expect(graphProps.at(-1)?.layoutKey).not.toBe(first);
    // Each state of the shared view is remembered on its own, named by the data on screen: the
    // control alone (the full graph still showing) does not change the key.
    rerender(panel(["a", "b"], true));
    expect(graphProps.at(-1)?.layoutKey).toBe(first);
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    rerender(panel(["a", "b"], true));
    expect(graphProps.at(-1)?.layoutKey).toBe("explore|a>b|shared");
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(5) }));
    rerender(panel(["a", "b"], false));
    expect(graphProps.at(-1)?.layoutKey).toBe(first);
    // One seed keeps today's key.
    rerender(panel(["a"]));
    expect(graphProps.at(-1)?.layoutKey).toBe("explore|a");
  });

  it("shows a loading state", () => {
    hookMock.mockReturnValue(result({ isLoading: true }));
    render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
    expect(screen.getByTestId("explore-loading")).toBeInTheDocument();
  });

  it("shows a non-blocking error that keeps the current view", () => {
    hookMock.mockReturnValue(
      result({ subgraph: fixtureSubgraph(10), failure: { kind: "error" } }),
    );
    render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
    expect(screen.getByTestId("explore-error")).toBeInTheDocument();
    expect(screen.getByTestId("connection-graph")).toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("distinguishes graph-unavailable from a generic error", () => {
    hookMock.mockReturnValue(result({ failure: { kind: "unavailable" } }));
    render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
    expect(screen.getByTestId("explore-unavailable")).toBeInTheDocument();
    expect(screen.queryByTestId("explore-error")).not.toBeInTheDocument();
  });

  it("seeds the hook with the given entities and the default layers", () => {
    hookMock.mockReturnValue(result());
    render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a", "b"]} maxCategorySize={500} />);
    expect(hookMock).toHaveBeenCalledWith(
      ["a", "b"],
      expect.objectContaining({ edgeTypes: ["verified", "category"], maxCategorySize: 500 }),
    );
  });

  describe("transcript proximity layer", () => {
    it("when the page owns the layer, shows the settings only while it is on and reports toggles", () => {
      hookMock.mockReturnValue(result({ subgraph: proximitySubgraph() }));
      const onOn = vi.fn();
      const onChange = vi.fn();
      const { rerender } = render(
        <ExplorePanel {...PANEL_STATE} seeds={["a", "b"]} proximityOn={false} onProximityOnChange={onOn} onProximityChange={onChange} />,
      );
      expect(screen.queryByTestId("proximity-controls")).not.toBeInTheDocument();
      expect(hookMock.mock.calls.at(-1)?.[1].edgeTypes).not.toContain("proximity");

      fireEvent.click(screen.getByRole("checkbox", { name: /transcript proximity/i }));
      expect(onOn).toHaveBeenCalledWith(true);

      rerender(
        <ExplorePanel {...PANEL_STATE} seeds={["a", "b"]} proximityOn onProximityOnChange={onOn} onProximityChange={onChange} />,
      );
      expect(hookMock.mock.calls.at(-1)?.[1].edgeTypes).toContain("proximity");
      expect(screen.getByTestId("proximity-controls")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("radio", { name: "60 s" }));
      expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ window: 60 }));
    });

    const PARTNER_ID = "33333333-3333-4333-8333-333333333333";
    const proximityEdge = (source: string, target: string, count: number): GraphEdge => ({
      source_key: source,
      target_key: target,
      edge_type: "PROXIMITY",
      layer: "proximity",
      forward: true,
      specificity: null,
      proximity: { video_count: count, closest_gap_seconds: 4, verdict: null, updating: false },
    });

    function proximitySubgraph(): GraphSubgraph {
      const base = fixtureSubgraph(0);
      return {
        ...base,
        nodes: [
          ...base.nodes,
          {
            node_key: `entity:${PARTNER_ID}`,
            node: { ...base.nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" },
          },
        ],
        edges: [proximityEdge("key-a", `entity:${PARTNER_ID}`, 3)],
      };
    }

    it("requests the layer only once the page turns it on, and its toggle only reports", () => {
      hookMock.mockReturnValue(result({ subgraph: proximitySubgraph() }));
      const onOn = vi.fn();
      const { rerender } = render(
        <ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={onOn} onProximityChange={vi.fn()} seeds={["a"]} />,
      );
      expect(hookMock.mock.calls.at(-1)?.[1].edgeTypes).not.toContain("proximity");
      fireEvent.click(screen.getByRole("checkbox", { name: /transcript proximity/i }));
      expect(onOn).toHaveBeenCalledWith(true);
      expect(hookMock.mock.calls.at(-1)?.[1].edgeTypes).not.toContain("proximity");
      rerender(<ExplorePanel {...PANEL_STATE} proximityOn onProximityOnChange={onOn} onProximityChange={vi.fn()} seeds={["a"]} />);
      expect(hookMock.mock.calls.at(-1)?.[1].edgeTypes).toContain("proximity");
    });

    it("renders the edge with its video count and the entity: node with its name", () => {
      hookMock.mockReturnValue(result({ subgraph: proximitySubgraph() }));
      render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
      const row = within(screen.getByRole("table", { name: /Relationships in the neighborhood/ })).getByRole("row", { name: /Ilsa Varga/ });
      expect(row).toHaveTextContent("3 videos");
      expect(row).toHaveTextContent("Transcript proximity");
      const edge = toCytoscapeElements(graphProps.at(-1)!.model).find((e) => e.group === "edges");
      expect(edge?.data["label"]).toBe("3 videos");
    });

    it("no longer mentions transcripts in the co-occurrence label", () => {
      hookMock.mockReturnValue(result({ subgraph: proximitySubgraph() }));
      render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
      const label = screen.getByRole("checkbox", {
        name: /co-occurrence \(titles, descriptions, tags, manual\)/i,
      });
      expect(label).toBeInTheDocument();
      expect(label.closest("label")).not.toHaveTextContent(/transcript/i);
    });

    it("does not add a second edge when expanding a partner returns the same pair", () => {
      hookMock.mockReturnValue(result({ subgraph: proximitySubgraph() }));
      const expansion: GraphSubgraph = {
        ...proximitySubgraph(),
        edges: [proximityEdge(`entity:${PARTNER_ID}`, "key-a", 3)],
      };
      expansionResults = [expansion];
      render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} />);
      expect(graphProps.at(-1)?.model.edges).toHaveLength(1);
      expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(2);
    });
  });
  describe("transcript partners: notices, the companion list and added partners (Feature 123)", () => {
    const PARTNER_ID = "33333333-3333-4333-8333-333333333333";
    const SEED_ID = "11111111-1111-4111-8111-111111111111";
    const OTHER_ID = "55555555-5555-4555-8555-555555555555";

    function summary(overrides: Partial<ProximityLayerSummary> = {}): ProximityLayerSummary {
      return {
        entity_id: SEED_ID,
        settings: {
          window_seconds: 30,
          min_videos: 1,
          max_videos: null,
          exclude_related: false,
          hide_reviewed: false,
        },
        state: "partners",
        at_window: 5,
        matched: 5,
        shown: 5,
        max_video_count: 4,
        pending_transcripts: 0,
        failed_transcripts: 0,
        ...overrides,
      };
    }

    const withSummaries = (...proximity: ProximityLayerSummary[]) =>
      result({ subgraph: { ...fixtureSubgraph(2), proximity } });

    function partner(overrides: Partial<ProximityPartner> = {}): ProximityPartner {
      return {
        entity_id: PARTNER_ID,
        name: "Ilsa Varga",
        entity_type: "person",
        node_key: `entity:${PARTNER_ID}`,
        video_count: 3,
        closest_gap_seconds: 4,
        verdict: null,
        updating: false,
        ...overrides,
      };
    }

    function pairStatus(overrides: Partial<ProximityPairStatus> = {}): ProximityPairStatus {
      return {
        entity_id: SEED_ID,
        partner_id: PARTNER_ID,
        settings: summary().settings,
        partner: partner(),
        matches: true,
        pending_transcripts: 0,
        failed_transcripts: 0,
        ...overrides,
      };
    }

    function page(items: ProximityPartner[], total = items.length): ProximityPartnerPage {
      return {
        summary: summary(),
        items,
        limit: 25,
        offset: 0,
        total,
      };
    }

    const renderOn = (props: Record<string, unknown> = {}) =>
      render(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} {...props} />);

    it.each([
      ["not_computed", {}, "Proximity not computed yet for Entity A; this updates automatically."],
      ["no_transcript", {}, "Entity A has no transcript mentions."],
      ["no_partner_in_window", {}, "No partner mentioned within 30 s of Entity A."],
      ["no_match", { at_window: 7 }, "7 partners within 30 s; none match these settings."],
    ] as const)("says what %s means, in a line that is not itself live", (state, extra, text) => {
      hookMock.mockReturnValue(withSummaries(summary({ state, ...extra })));
      renderOn();
      const notice = screen.getByText(text);
      expect(notice).not.toHaveAttribute("role");
      expect(notice.closest("[aria-live], [role=status]")).toBeNull();
    });

    it("says nothing for a layer that has partners to draw, and nothing while the layer is off", () => {
      hookMock.mockReturnValue(withSummaries(summary()));
      const { unmount } = renderOn();
      expect(screen.queryByTestId("proximity-notice-state")).not.toBeInTheDocument();
      expect(screen.queryByTestId("proximity-notice-pending")).not.toBeInTheDocument();
      expect(screen.getByTestId("proximity-announcement")).toBeEmptyDOMElement();
      unmount();
      hookMock.mockReturnValue(withSummaries(summary({ state: "no_transcript" })));
      render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a", "b"]} />);
      expect(screen.queryByText(/no transcript mentions/)).not.toBeInTheDocument();
    });

    it("uses the panel's wording and unit for pending and failing transcripts", () => {
      hookMock.mockReturnValue(
        withSummaries(summary({ pending_transcripts: 1, failed_transcripts: 2 })),
      );
      renderOn();
      const pending = screen.getByTestId("proximity-notice-pending");
      expect(pending).toHaveTextContent("Updating: 1 transcript is being recomputed; counts may change.");
      const failed = screen.getByTestId("proximity-notice-failed");
      expect(failed).toHaveTextContent("2 transcripts could not be computed; counts may be incomplete.");
      // Running counts are not announced: only the one live region per entity speaks.
      for (const line of [pending, failed]) expect(line.closest("[aria-live], [role=status]")).toBeNull();
    });

    it("does not show the pending line beside a layer that is not computed yet", () => {
      hookMock.mockReturnValue(withSummaries(summary({ state: "not_computed", pending_transcripts: 3 })));
      renderOn();
      expect(screen.getByTestId("proximity-notice-state")).toBeInTheDocument();
      expect(screen.queryByTestId("proximity-notice-pending")).not.toBeInTheDocument();
    });

    it("says the graph is updating, and marks it busy, only while a changed request shows the previous one", () => {
      hookMock.mockReturnValue({ ...withSummaries(summary()), isPlaceholderData: true });
      const { rerender } = renderOn();
      expect(screen.getByTestId("explore-updating")).toHaveTextContent("Updating graph…");
      expect(screen.getByTestId("explore-updating")).toHaveAttribute("role", "status");
      expect(screen.getByTestId("explore-count").parentElement).toHaveAttribute("aria-busy", "true");

      hookMock.mockReturnValue(withSummaries(summary()));
      rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} />);
      expect(screen.queryByTestId("explore-updating")).not.toBeInTheDocument();
      expect(screen.getByTestId("explore-count").parentElement).not.toHaveAttribute("aria-busy", "true");
    });

    describe("announcements: one live region per entity, transitions only", () => {
      const live = () => screen.getAllByTestId("proximity-announcement");
      const rerenderWith = (rerender: (ui: ReactElement) => void, ...proximity: ProximityLayerSummary[]) => {
        hookMock.mockReturnValue(withSummaries(...proximity));
        rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} />);
      };

      it("is silent at first, announces a state change, and does not announce a ticking count", () => {
        hookMock.mockReturnValue(withSummaries(summary({ state: "no_transcript" })));
        const { rerender } = renderOn();
        expect(live()).toHaveLength(1);
        expect(live()[0]).toHaveAttribute("role", "status");
        expect(live()[0]).toBeEmptyDOMElement();

        rerenderWith(rerender, summary({ state: "partners" }));
        expect(live()[0]).toHaveTextContent("Entity A has transcript partners to draw.");

        rerenderWith(rerender, summary({ state: "partners", shown: 3, matched: 9 }));
        expect(live()[0]).toHaveTextContent("Entity A has transcript partners to draw.");
        expect(live()[0]).not.toHaveTextContent(/\d/);
      });

      it("announces updating starting and finishing, not the count in between", () => {
        hookMock.mockReturnValue(withSummaries(summary()));
        const { rerender } = renderOn();
        rerenderWith(rerender, summary({ pending_transcripts: 4 }));
        expect(live()[0]).toHaveTextContent("Updating the transcript partners of Entity A.");
        rerenderWith(rerender, summary({ pending_transcripts: 2 }));
        expect(live()[0]).toHaveTextContent("Updating the transcript partners of Entity A.");
        rerenderWith(rerender, summary());
        expect(live()[0]).toHaveTextContent("Finished updating the transcript partners of Entity A.");
      });

      it("keeps the See all button out of every live region", () => {
        hookMock.mockReturnValue(withSummaries(summary({ shown: 60, matched: 140 })));
        renderOn();
        const button = screen.getByRole("button", { name: "See all transcript partners of Entity A" });
        expect(button.closest("[aria-live], [role=status]")).toBeNull();
      });
    });

    it("names the entity in the notices that do not, once there is more than one explored", () => {
      hookMock.mockReturnValue(
        withSummaries(
          summary({ state: "no_match", at_window: 2 }),
          summary({ entity_id: OTHER_ID, pending_transcripts: 3 }),
        ),
      );
      renderOn();
      expect(screen.getByTestId("proximity-notice-state")).toHaveTextContent(
        "Entity A: 2 partners within 30 s; none match these settings.",
      );
      expect(screen.getByTestId("proximity-notice-pending")).toHaveTextContent(
        "this entity: Updating: 3 transcripts are being recomputed",
      );
    });

    it("reads an expanded entity's own summary as well as the seeds'", () => {
      hookMock.mockReturnValue(withSummaries(summary()));
      expansionResults = [
        { ...fixtureSubgraph(1), proximity: [summary({ entity_id: "n0", shown: 2, matched: 9 })] },
      ];
      renderOn();
      expect(screen.getByTestId("proximity-notice-truncated")).toHaveTextContent(
        "Transcript partners: showing 2 of 9 for Neighbor 0",
      );
    });

    it("discloses a capped layer with a See all button that opens the list for that entity", () => {
      hookMock.mockReturnValue(withSummaries(summary({ shown: 60, matched: 140 })));
      partnersHook.mockReturnValue({ page: page([partner()], 140), isLoading: false, isError: false, refetch: vi.fn() });
      renderOn();
      expect(screen.getByTestId("proximity-notice-truncated")).toHaveTextContent(
        "Transcript partners: showing 60 of 140 for Entity A",
      );
      expect(screen.queryByTestId("proximity-partner-list")).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
      expect(screen.getByTestId("proximity-partner-list")).toBeInTheDocument();
      expect(partnersHook).toHaveBeenLastCalledWith(
        expect.objectContaining({ entity: SEED_ID, settings: DEFAULT_PROXIMITY_REQUEST }),
      );
      fireEvent.click(screen.getByRole("button", { name: "Close list" }));
      expect(screen.queryByTestId("proximity-partner-list")).not.toBeInTheDocument();
    });

    it("does not call a layer capped when everything it matched is shown", () => {
      hookMock.mockReturnValue(withSummaries(summary({ shown: 5, matched: 5 })));
      renderOn();
      expect(screen.queryByText(/showing 5 of 5/)).not.toBeInTheDocument();
    });

    describe("added partners", () => {
      // The partners' current reading, as the pair read serves it.
      beforeEach(() => {
        pairsHook.mockImplementation((pairs: { b: string }[]) => pairs.map(() => pairStatus()));
      });
      const open = () => {
        hookMock.mockReturnValue(withSummaries(summary({ shown: 1, matched: 3 })));
        partnersHook.mockReturnValue({ page: page([partner()], 3), isLoading: false, isError: false, refetch: vi.fn() });
        const view = renderOn();
        fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
        return view;
      };
      const proximityEdges = () =>
        graphProps.at(-1)!.model.edges.filter((e) => e.layer === "proximity");
      const addPartner = () => fireEvent.click(screen.getByRole("button", { name: "Add to graph Ilsa Varga" }));

      it("adds a partner as a node and a proximity edge from its entity, and removes it again", () => {
        open();
        expect(proximityEdges()).toHaveLength(0);
        addPartner();

        const model = graphProps.at(-1)!.model;
        expect(model.nodes.map((n) => n.id)).toContain(`entity:${PARTNER_ID}`);
        expect(proximityEdges()).toHaveLength(1);
        expect(proximityEdges()[0]).toMatchObject({
          source: "key-a",
          target: `entity:${PARTNER_ID}`,
          proximity: { video_count: 3, closest_gap_seconds: 4 },
        });
        expect(screen.getByTestId("added-partners")).toHaveTextContent("Ilsa Varga (added from Entity A)");
        expect(screen.queryByRole("button", { name: "Add to graph Ilsa Varga" })).not.toBeInTheDocument();

        fireEvent.click(within(screen.getByTestId("proximity-partner-list")).getByRole("button", { name: "Remove Ilsa Varga" }));
        expect(proximityEdges()).toHaveLength(0);
        expect(graphProps.at(-1)!.model.nodes.map((n) => n.id)).not.toContain(`entity:${PARTNER_ID}`);
        expect(screen.queryByTestId("added-partners")).not.toBeInTheDocument();
      });

      it("reads every added partner once, in the panel, under the current settings", () => {
        open();
        addPartner();
        expect(pairsHook).toHaveBeenLastCalledWith(
          [{ a: SEED_ID, b: PARTNER_ID }],
          DEFAULT_PROXIMITY_REQUEST,
        );
      });

      it("announces an added partner in one persistent polite region, and keeps the row's notes plain text", () => {
        open();
        const region = screen.getByTestId("added-announcement");
        expect(region).toHaveAttribute("role", "status");
        expect(region).toBeEmptyDOMElement();
        pairsHook.mockImplementation((pairs: unknown[]) => pairs.map(() => pairStatus({ matches: false })));
        addPartner();
        expect(screen.getByTestId("added-announcement")).toBe(region);
        expect(region).toHaveTextContent("Ilsa Varga added to the graph.");
        const note = within(screen.getByTestId("added-partners")).getByText("outside current settings");
        expect(note.closest("[role=status]")).toBeNull();
      });

      it("removes an added partner from the added list as well", () => {
        open();
        addPartner();
        fireEvent.click(within(screen.getByTestId("added-partners")).getByRole("button", { name: "Remove Ilsa Varga" }));
        expect(proximityEdges()).toHaveLength(0);
      });

      it("offers no Add for a pair the graph already draws", () => {
        const drawn: GraphSubgraph = {
          ...fixtureSubgraph(0),
          nodes: [
            ...fixtureSubgraph(0).nodes,
            { node_key: `entity:${PARTNER_ID}`, node: { ...fixtureSubgraph(0).nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" } },
          ],
          edges: [
            {
              source_key: "key-a",
              target_key: `entity:${PARTNER_ID}`,
              edge_type: "PROXIMITY",
              layer: "proximity",
              forward: true,
              specificity: null,
              proximity: { video_count: 3, closest_gap_seconds: 4, verdict: null, updating: false },
            },
          ],
          proximity: [summary({ shown: 1, matched: 3 })],
        };
        hookMock.mockReturnValue(result({ subgraph: drawn }));
        partnersHook.mockReturnValue({ page: page([partner()], 3), isLoading: false, isError: false, refetch: vi.fn() });
        renderOn();
        fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
        expect(screen.queryByRole("button", { name: "Add to graph Ilsa Varga" })).not.toBeInTheDocument();
        expect(screen.getByText("In graph")).toBeInTheDocument();
      });

      it("does not count a pair as drawn when the expansion that draws it was refused", () => {
        const base = { ...fixtureSubgraph(0), proximity: [summary({ shown: 1, matched: 3 })] };
        hookMock.mockReturnValue(result({ subgraph: base }));
        const crowded: GraphSubgraph = {
          ...fixtureSubgraph(NODE_CEILING),
          proximity: [],
          edges: [
            {
              source_key: "key-a",
              target_key: `entity:${PARTNER_ID}`,
              edge_type: "PROXIMITY",
              layer: "proximity",
              forward: true,
              specificity: null,
              proximity: { video_count: 9, closest_gap_seconds: 1, verdict: null, updating: false },
            },
          ],
        };
        expansionResults = [
          { ...crowded, nodes: [...crowded.nodes, { node_key: `entity:${PARTNER_ID}`, node: crowded.nodes[0]!.node }] },
        ];
        partnersHook.mockReturnValue({ page: page([partner()], 3), isLoading: false, isError: false, refetch: vi.fn() });
        renderOn();
        fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
        expect(screen.getByRole("button", { name: "Add to graph Ilsa Varga" })).toBeInTheDocument();
        expect(screen.queryByText("In graph")).not.toBeInTheDocument();
      });

      it("keeps an added partner through a settings change, marked when the settings no longer match it", () => {
        const { rerender } = open();
        addPartner();
        expect(screen.queryByText("outside current settings")).not.toBeInTheDocument();

        pairsHook.mockImplementation((pairs: unknown[]) =>
          pairs.map(() => pairStatus({ partner: null, matches: false })),
        );
        const next: ProximityRequest = { ...DEFAULT_PROXIMITY_REQUEST, window: 15, minVideos: 4 };
        rerender(
          <ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} proximity={next} />,
        );
        expect(pairsHook).toHaveBeenLastCalledWith([{ a: SEED_ID, b: PARTNER_ID }], next);
        expect(proximityEdges()).toHaveLength(1);
        expect(within(screen.getByTestId("added-partners")).getByText("outside current settings")).toBeInTheDocument();
        // No count: the pair has none at these settings, and the add-time one would be stale.
        expect(proximityEdges()[0]?.proximity).toMatchObject({ uncounted: true, outside_settings: true });
        const row = within(screen.getByRole("table", { name: /Relationships in the neighborhood/ })).getByRole("row", { name: /Ilsa Varga/ });
        expect(row).toHaveTextContent("outside current settings");
        expect(row).not.toHaveTextContent("3 videos");
      });

      it("shows no count while the current one is not yet known, not the one from when it was added", () => {
        const { rerender } = open();
        addPartner();
        pairsHook.mockImplementation((pairs: unknown[]) => pairs.map(() => undefined));
        rerender(
          <ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} proximity={{ ...DEFAULT_PROXIMITY_REQUEST, window: 120 }} />,
        );
        expect(proximityEdges()[0]?.proximity).toMatchObject({ uncounted: true });
        expect(proximityEdges()[0]?.proximity).not.toHaveProperty("outside_settings");
        const row = within(screen.getByRole("table", { name: /Relationships in the neighborhood/ })).getByRole("row", { name: /Ilsa Varga/ });
        expect(row).not.toHaveTextContent("3 videos");
        expect(screen.queryByText("outside current settings")).not.toBeInTheDocument();
      });

      it("shows an added partner that still matches with the current settings' count", () => {
        const { rerender } = open();
        addPartner();
        pairsHook.mockImplementation((pairs: unknown[]) =>
          pairs.map(() => pairStatus({ partner: partner({ video_count: 9, updating: true }) })),
        );
        rerender(
          <ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} proximity={{ ...DEFAULT_PROXIMITY_REQUEST, window: 120 }} />,
        );
        expect(proximityEdges()[0]?.proximity).toMatchObject({ video_count: 9, updating: true });
        expect(screen.queryByText("outside current settings")).not.toBeInTheDocument();
      });

      it("shows the count of a pair outside the range, marked as outside the current settings", () => {
        const { rerender } = open();
        addPartner();
        pairsHook.mockImplementation((pairs: unknown[]) =>
          pairs.map(() => pairStatus({ partner: partner({ video_count: 1 }), matches: false })),
        );
        rerender(
          <ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} proximity={{ ...DEFAULT_PROXIMITY_REQUEST, minVideos: 2 }} />,
        );
        expect(proximityEdges()[0]?.proximity).toMatchObject({ video_count: 1, outside_settings: true });
        expect(proximityEdges()[0]?.proximity).not.toHaveProperty("uncounted");
        const row = within(screen.getByRole("table", { name: /Relationships in the neighborhood/ })).getByRole("row", { name: /Ilsa Varga/ });
        expect(row).toHaveTextContent("1 video · outside current settings");
        expect(within(screen.getByTestId("added-partners")).getByText("outside current settings")).toBeInTheDocument();
      });

      it("draws the partner from the node the graph already has for it, not a made-up key", () => {
        const base = fixtureSubgraph(0);
        hookMock.mockReturnValue(
          result({
            subgraph: {
              ...base,
              nodes: [
                ...base.nodes,
                { node_key: "4:graph:77", node: { ...base.nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" } },
              ],
              proximity: [summary({ shown: 1, matched: 3 })],
            },
          }),
        );
        partnersHook.mockReturnValue({ page: page([partner()], 3), isLoading: false, isError: false, refetch: vi.fn() });
        renderOn();
        fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
        addPartner();
        const model = graphProps.at(-1)!.model;
        expect(model.nodes.map((n) => n.id).filter((id) => id.includes("77") || id.startsWith("entity:"))).toEqual([
          "4:graph:77",
        ]);
        expect(proximityEdges()[0]).toMatchObject({ source: "key-a", target: "4:graph:77" });
      });

      it("does not change an edge the graph already draws for the pair, when it draws it later", () => {
        open();
        pairsHook.mockImplementation((pairs: unknown[]) =>
          pairs.map(() => pairStatus({ partner: partner({ video_count: 2 }) })),
        );
        addPartner();
        expect(proximityEdges()[0]?.proximity?.video_count).toBe(2);

        const base = fixtureSubgraph(0);
        hookMock.mockReturnValue(
          result({
            subgraph: {
              ...base,
              nodes: [
                ...base.nodes,
                { node_key: `entity:${PARTNER_ID}`, node: { ...base.nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" } },
              ],
              edges: [
                {
                  source_key: "key-a",
                  target_key: `entity:${PARTNER_ID}`,
                  edge_type: "PROXIMITY",
                  layer: "proximity" as const,
                  forward: true,
                  specificity: null,
                  proximity: { video_count: 5, closest_gap_seconds: 4, verdict: null, updating: false },
                },
              ],
              proximity: [summary({ shown: 1, matched: 3 })],
            },
          }),
        );
        fireEvent.click(screen.getByRole("button", { name: "Close list" }));
        expect(proximityEdges()).toHaveLength(1);
        expect(proximityEdges()[0]?.proximity?.video_count).toBe(5);
      });

      it("marks an added partner the full graph could not take, and counts it apart from the expansions", () => {
        open();
        hookMock.mockReturnValue({
          ...withSummaries(summary({ shown: 1, matched: 3 })),
          subgraph: { ...fixtureSubgraph(NODE_CEILING - 2), proximity: [summary({ shown: 1, matched: 3 })] },
        });
        addPartner();
        expect(screen.getByTestId("added-partners")).toHaveTextContent("not added: graph is full");
        expect(proximityEdges()).toHaveLength(0);
        // A refused partner is not a refused expansion: the notice does not claim one.
        expect(screen.getByTestId("explore-ceiling")).not.toHaveTextContent(/expansions? (was|were) not added/);
      });

      it("drops every added partner, and the list, when the explored entities change", () => {
        const { rerender } = open();
        addPartner();
        expect(proximityEdges()).toHaveLength(1);

        rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "c"]} proximityOn onProximityOnChange={vi.fn()} />);
        expect(proximityEdges()).toHaveLength(0);
        expect(screen.queryByTestId("added-partners")).not.toBeInTheDocument();
        expect(screen.queryByTestId("proximity-partner-list")).not.toBeInTheDocument();

        // Coming back to the first pair does not bring them back either.
        rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} />);
        expect(proximityEdges()).toHaveLength(0);
      });

      it("hides the added partners' edges while the layer is off", () => {
        const { rerender } = open();
        addPartner();
        rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn={false} onProximityOnChange={vi.fn()} />);
        expect(proximityEdges()).toHaveLength(0);
      });

      describe("focus", () => {
        const twoPartners = () => {
          const second = partner({ entity_id: "66666666-6666-4666-8666-666666666666", name: "Odo Brandt", node_key: "entity:66666666-6666-4666-8666-666666666666" });
          hookMock.mockReturnValue(withSummaries(summary({ shown: 1, matched: 3 })));
          partnersHook.mockReturnValue({ page: page([partner(), second], 3), isLoading: false, isError: false, refetch: vi.fn() });
          renderOn();
          fireEvent.click(screen.getByRole("button", { name: "See all transcript partners of Entity A" }));
          fireEvent.click(screen.getByRole("button", { name: "Add to graph Ilsa Varga" }));
          fireEvent.click(screen.getByRole("button", { name: "Add to graph Odo Brandt" }));
        };
        const addedRemove = (name: string) =>
          within(screen.getByTestId("added-partners")).getByRole("button", { name: `Remove ${name}` });

        it("moves from a removed row to the next row's Remove, then to the list's heading", () => {
          twoPartners();
          fireEvent.click(addedRemove("Ilsa Varga"));
          expect(addedRemove("Odo Brandt")).toHaveFocus();
          fireEvent.click(addedRemove("Odo Brandt"));
          expect(screen.getByRole("heading", { name: "Transcript partners of Entity A" })).toHaveFocus();
        });

        it("moves focus to the list's heading when See all opens it", () => {
          open();
          expect(screen.getByRole("heading", { name: "Transcript partners of Entity A" })).toHaveFocus();
        });

        it("falls back to the first layer control when the See all button is gone", () => {
          const { rerender } = open();
          addPartner();
          hookMock.mockReturnValue(withSummaries(summary({ shown: 3, matched: 3 })));
          rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} />);
          expect(screen.queryByRole("button", { name: /^See all/ })).not.toBeInTheDocument();
          fireEvent.click(screen.getByRole("button", { name: "Close list" }));
          expect(screen.getAllByRole("checkbox")[0]).toHaveFocus();
        });

        it("falls back to the first layer control after the last added partner is removed with no list or See all", () => {
          const { rerender } = open();
          addPartner();
          fireEvent.click(screen.getByRole("button", { name: "Close list" }));
          hookMock.mockReturnValue(withSummaries(summary({ shown: 3, matched: 3 })));
          rerender(<ExplorePanel {...PANEL_STATE} onProximityChange={vi.fn()} seeds={["a", "b"]} proximityOn onProximityOnChange={vi.fn()} />);
          fireEvent.click(addedRemove("Ilsa Varga"));
          expect(screen.getAllByRole("checkbox")[0]).toHaveFocus();
        });

        it("returns focus to See all when the list is closed", () => {
          open();
          fireEvent.click(screen.getByRole("button", { name: "Close list" }));
          expect(screen.getByRole("button", { name: "See all transcript partners of Entity A" })).toHaveFocus();
        });
      });
    });

    it("reports one settings change for a slider dragged through several steps", () => {
      hookMock.mockReturnValue(withSummaries(summary({ max_video_count: 6 })));
      const onChange = vi.fn();
      renderOn({ onProximityChange: onChange });
      const min = screen.getByRole("slider", { name: "Minimum videos" });
      for (const value of ["2", "3", "4"]) fireEvent.input(min, { target: { value } });
      expect(onChange).not.toHaveBeenCalled();
      fireEvent(min, new Event("change", { bubbles: true }));
      expect(onChange).toHaveBeenCalledTimes(1);
      expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ minVideos: 4 }));
    });

    it("tops the sliders at the largest count among the seeds and the expanded entities", () => {
      hookMock.mockReturnValue(withSummaries(summary({ max_video_count: 3 })));
      expansionResults = [{ ...fixtureSubgraph(1), proximity: [summary({ entity_id: "n0", max_video_count: 8 })] }];
      renderOn({ onProximityChange: vi.fn() });
      expect(screen.getByRole("slider", { name: "Minimum videos" })).toHaveAttribute("max", "8");
    });

    describe("opening evidence", () => {
      it("passes a tapped proximity edge's two entities on, and gives the table its Show evidence button", () => {
        hookMock.mockReturnValue(
          result({
            subgraph: {
              ...fixtureSubgraph(0),
              nodes: [
                ...fixtureSubgraph(0).nodes,
                { node_key: `entity:${PARTNER_ID}`, node: { ...fixtureSubgraph(0).nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" } },
              ],
              edges: [
                {
                  source_key: "key-a",
                  target_key: `entity:${PARTNER_ID}`,
                  edge_type: "PROXIMITY",
                  layer: "proximity" as const,
                  forward: true,
                  specificity: null,
                  proximity: { video_count: 3, closest_gap_seconds: 4, verdict: null, updating: false },
                },
              ],
            },
          }),
        );
        const onShowEvidence = vi.fn();
        render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} onShowEvidence={onShowEvidence} />);
        graphProps.at(-1)!.onEdgeSelect!(SEED_ID, PARTNER_ID);
        expect(onShowEvidence).toHaveBeenCalledWith(SEED_ID, PARTNER_ID);
        fireEvent.click(screen.getByRole("button", { name: /Show evidence/ }));
        expect(onShowEvidence).toHaveBeenLastCalledWith(SEED_ID, PARTNER_ID);
      });

      it("leaves the maximized graph before showing the evidence of a tapped edge", () => {
        const base = fixtureSubgraph(0);
        hookMock.mockReturnValue(
          result({
            subgraph: {
              ...base,
              nodes: [
                ...base.nodes,
                { node_key: `entity:${PARTNER_ID}`, node: { ...base.nodes[0]!.node, entity_id: PARTNER_ID, name: "Ilsa Varga" } },
              ],
              edges: [
                {
                  source_key: "key-a",
                  target_key: `entity:${PARTNER_ID}`,
                  edge_type: "PROXIMITY",
                  layer: "proximity" as const,
                  forward: true,
                  specificity: null,
                  proximity: { video_count: 3, closest_gap_seconds: 4, verdict: null, updating: false },
                },
              ],
            },
          }),
        );
        const onShowEvidence = vi.fn();
        render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} onShowEvidence={onShowEvidence} />);
        fireEvent.click(screen.getByRole("button", { name: "Maximize graph" }));
        expect(screen.getByRole("dialog")).toBeInTheDocument();

        act(() => graphProps.at(-1)!.onEdgeSelect!(SEED_ID, PARTNER_ID));
        expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
        expect(onShowEvidence).toHaveBeenCalledWith(SEED_ID, PARTNER_ID);
        // Focus is the page's to place on the evidence, not the maximize button's.
        expect(screen.getByRole("button", { name: "Maximize graph" })).not.toHaveFocus();
      });

      it("has no Evidence column for a graph with no proximity edge", () => {
        hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3) }));
        render(<ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={["a"]} onShowEvidence={vi.fn()} />);
        expect(screen.queryByRole("columnheader", { name: "Evidence" })).not.toBeInTheDocument();
      });
    });
  });

  describe("count live region", () => {
    const panel = (shared = false, seeds = ["a", "b"]) => (
      <ExplorePanel {...PANEL_STATE} shared={shared} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={seeds} />
    );
    const region = () => screen.getByTestId("count-announcement");

    it("is present and empty on first render, before any toggle, with shared off", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      render(panel());
      expect(region()).toBeEmptyDOMElement();
    });

    it("speaks the new node count once the data settles, not while it is a placeholder", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      const { rerender } = render(panel());
      // The layer changed; the previous subgraph is kept as a placeholder while it refetches.
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(7), isPlaceholderData: true }));
      rerender(panel());
      expect(region()).toBeEmptyDOMElement();
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(9) }));
      rerender(panel());
      expect(region()).toHaveTextContent("Showing all 11 nodes");
    });

    it("keeps one element through full to shared and back, speaking the shared sentence, never the stale node count", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      const { rerender } = render(panel());
      const node = region();
      // Ticking shared: the old full-view data is still on screen as a placeholder.
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4), isPlaceholderData: true }));
      rerender(panel(true));
      expect(region()).toBeEmptyDOMElement();
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      rerender(panel(true));
      expect(region()).toBe(node);
      expect(region()).toHaveTextContent("2 partners shared by both");
      expect(region()).not.toHaveTextContent("nodes");
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      rerender(panel(false));
      expect(region()).toBe(node);
      expect(region()).toHaveTextContent("Showing all 6 nodes");
    });

    it("does not re-set its text for a re-render with identical data", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      const { rerender } = render(panel());
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(9) }));
      rerender(panel());
      const text = region().firstChild;
      expect(text).not.toBeNull();
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(9) }));
      rerender(panel());
      expect(region().firstChild).toBe(text);
    });

    it("is the only live region carrying the count", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      const { rerender } = render(panel());
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(9) }));
      rerender(panel());
      const carriers = screen.getAllByRole("status").filter((el) => /nodes/.test(el.textContent ?? ""));
      expect(carriers).toEqual([region()]);
    });

    it("stays mounted, and keeps speaking, while the graph is maximized", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
      const { rerender } = render(panel(false, ["a"]));
      const node = region();
      fireEvent.click(screen.getByRole("button", { name: "Maximize graph" }));
      expect(region()).toBe(node);
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(9) }));
      rerender(panel(false, ["a"]));
      expect(region()).toBe(node);
      expect(region()).toHaveTextContent("Showing all 11 nodes");
    });
  });

});
