/**
 * ExplorePanel — what the review of the shared view found (Feature 127): added partners follow the
 * current settings, marks are not guessed, failure shows no count, and the notices name the right seed.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import type { GraphSubgraph, ProximityPairStatus, SharedPartner } from "../../../api/graph";
import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { ConnectionModel } from "../connectionModel";
import { ExplorePanel } from "../ExplorePanel";
import {
  A_ID,
  B_ID,
  PANEL_STATE,
  fixtureSubgraph,
  node,
  proximityEdgeFixture,
  proximitySummaryFixture,
  sharedPartnerFixture,
  sharedSubgraphFixture,
} from "./fixtures";

const hookMock = vi.fn();
vi.mock("../../../hooks/useNeighborhood", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useNeighborhood")>()),
  useNeighborhood: (...args: unknown[]) => hookMock(...args),
  useExpansions: () => ({ results: [], pending: 0, failed: 0 }),
}));
const pairsHook = vi.fn();
const partnersHook = vi.fn();
vi.mock("../../../hooks/useProximityPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useProximityPartners")>()),
  useProximityPartners: (...args: unknown[]) => partnersHook(...args),
  useProximityPairs: (...args: unknown[]) => pairsHook(...args),
}));
const listHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => listHook(...args),
}));
const graphProps: { model: ConnectionModel }[] = [];
vi.mock("../ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../ConnectionGraph")>()),
  ConnectionGraph: (props: { model: ConnectionModel }) => {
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

const status = (seed: string, partner: string, matches: boolean, videos = 9): ProximityPairStatus => ({
  entity_id: seed,
  partner_id: partner,
  settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
  partner: {
    entity_id: partner,
    name: "P",
    entity_type: "person",
    node_key: `entity:${partner}`,
    video_count: videos,
    closest_gap_seconds: 2,
    verdict: null,
    updating: false,
  },
  matches,
  pending_transcripts: 0,
  failed_transcripts: 0,
});

/** A row connected to each seed by one edge on the given layers. */
function rowOf(i: number, a: "verified" | "category" | "proximity", b: "verified" | "category" | "proximity", overrides: Partial<SharedPartner> = {}): SharedPartner {
  const key = `key-p${i}`;
  const edge = (seed: string, layer: typeof a) =>
    layer === "proximity"
      ? proximityEdgeFixture(seed, key, { video_count: 3 })
      : { source_key: seed, target_key: key, edge_type: layer === "verified" ? "MEMBER_OF" : "IN_CATEGORY", layer, forward: true, specificity: null };
  return sharedPartnerFixture(i, {
    to_a: { seed_entity_id: A_ID, edges: [edge("key-a", a)] },
    to_b: { seed_entity_id: B_ID, edges: [edge("key-b", b)] },
    ...overrides,
  });
}

function listServes(g: GraphSubgraph, rows: SharedPartner[]) {
  listHook.mockReturnValue({
    page: { summary: g.shared, items: rows, limit: 25, offset: 0 },
    isLoading: false,
    isPlaceholderData: false,
    isError: false,
    refetch: vi.fn(),
  });
}

function addFromList() {
  fireEvent.click(screen.getByRole("button", { name: /See all/ }));
  fireEvent.click(screen.getByRole("button", { name: /^Add to graph/ }));
}
const drawn = (id: string) => graphProps.at(-1)!.model.nodes.find((n) => n.id === id);
const edgesOf = (id: string) => graphProps.at(-1)!.model.edges.filter((e) => e.source === id || e.target === id);

describe("shared view review fixes", () => {
  beforeEach(() => {
    hookMock.mockReset();
    pairsHook.mockReset();
    partnersHook.mockReset();
    listHook.mockReset();
    pairsHook.mockImplementation((pairs: unknown[]) => pairs.map(() => undefined));
    partnersHook.mockReturnValue({ page: undefined, isLoading: true, isError: false, refetch: vi.fn() });
    graphProps.length = 0;
  });

  describe("an added shared partner follows the current settings (bug 2)", () => {
    it("drops the edges of a layer that has been turned off", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const row = rowOf(7, "verified", "category");
      listServes(g, [row]);
      const { rerender } = render(panel());
      addFromList();
      expect(edgesOf("key-p7")).toHaveLength(2);
      rerender(panel({ layers: new Set(["verified"]) }));
      expect(edgesOf("key-p7").map((e) => e.layer)).toEqual(["verified"]);
    });

    it("takes the transcript edge from the pair's current status, not the one it had when added", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const row = rowOf(7, "verified", "proximity");
      listServes(g, [row]);
      const { rerender } = render(panel({ proximityOn: true }));
      addFromList();
      expect(edgesOf("key-p7").find((e) => e.proximity)?.proximity?.video_count).toBe(3);
      pairsHook.mockImplementation((pairs: { a: string; b: string }[]) =>
        pairs.map((p) => (p.a === B_ID ? status(B_ID, p.b, true, 9) : undefined)),
      );
      rerender(panel({ proximityOn: true, proximity: { ...DEFAULT_PROXIMITY_REQUEST, minVideos: 2 } }));
      expect(edgesOf("key-p7").find((e) => e.proximity)?.proximity?.video_count).toBe(9);
    });
  });

  describe("'outside current settings' (item 4)", () => {
    it("does not judge an added category against a lowered size limit on the client", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const category = node({ name: "A Category", label: "Category", is_bridge: true, specificity: Math.log(1e6 / 100) });
      listServes(g, [rowOf(7, "category", "category", { node: category })]);
      const { rerender } = render(panel({ maxCategorySize: 500 }));
      addFromList();
      rerender(panel({ maxCategorySize: 50 }));
      expect(drawn("key-p7")?.mark).toBeUndefined();
      expect(edgesOf("key-p7")).toHaveLength(2);
    });

    it("reads the transcript status of a partner added while the transcript layer was off, once it is on", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const row = rowOf(7, "verified", "verified");
      listServes(g, [row]);
      const { rerender } = render(panel());
      addFromList();
      pairsHook.mockClear();
      rerender(panel({ proximityOn: true }));
      const pairs = pairsHook.mock.calls.at(-1)![0] as { a: string; b: string }[];
      expect(pairs).toEqual(expect.arrayContaining([{ a: A_ID, b: "partner-7" }, { a: B_ID, b: "partner-7" }]));
    });

    it("looks each side's status up by the connection's seed, not by the address order", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const row = rowOf(7, "proximity", "proximity");
      listServes(g, [row]);
      // Seed A does not match; seed B does. The address lists B first, so seeds[0] is the matching one.
      pairsHook.mockImplementation((pairs: { a: string; b: string }[]) =>
        pairs.map((p) => status(p.a, p.b, p.a === B_ID)),
      );
      render(panel({ proximityOn: true, seeds: [B_ID, A_ID] }));
      addFromList();
      expect(drawn("key-p7")?.mark).toBe("outside current settings");
    });

    it("uses the same judgement in the graph and in the list", () => {
      const g = sharedSubgraphFixture(1, 3);
      hookMock.mockReturnValue(result({ subgraph: g }));
      const row = rowOf(7, "verified", "verified");
      listServes(g, [row]);
      const { rerender } = render(panel());
      addFromList();
      rerender(panel({ layers: new Set(["category"]) }));
      expect(drawn("key-p7")?.mark).toBe("outside current settings");
      expect(screen.getByTestId("shared-partner-list")).toHaveTextContent("outside current settings");
    });
  });

  describe("'not shared by both' is not guessed (item 3)", () => {
    function setup() {
      const per = { ...fixtureSubgraph(2), proximity: [proximitySummaryFixture(A_ID, { shown: 1, matched: 5 }), proximitySummaryFixture(B_ID)] };
      hookMock.mockReturnValue(result({ subgraph: per }));
      partnersHook.mockReturnValue({
        page: {
          summary: per.proximity[0],
          items: [{ entity_id: "partner-9", name: "Partner 9", entity_type: "person", node_key: "entity:partner-9", video_count: 3, closest_gap_seconds: 4, verdict: null, updating: false }],
          limit: 25,
          offset: 0,
          total: 1,
        },
        isLoading: false,
        isError: false,
        refetch: vi.fn(),
      });
      const { rerender } = render(panel({ shared: false, proximityOn: true }));
      fireEvent.click(screen.getByRole("button", { name: /See all/ }));
      fireEvent.click(screen.getByRole("button", { name: /^Add to graph/ }));
      return rerender;
    }
    const sharedNow = () => sharedSubgraphFixture(1, 3, { layers: ["verified", "proximity"] });

    it("closes an open per-seed list when the shared view turns on", () => {
      const rerender = setup();
      // Reopen so a list is open at the moment shared turns on.
      hookMock.mockReturnValue(result({ subgraph: sharedNow() }));
      rerender(panel({ shared: true, proximityOn: true }));
      expect(screen.queryByTestId("proximity-partner-list")).not.toBeInTheDocument();
    });

    it("marks an added partner only when the other seed is read and does not connect to it", () => {
      const rerender = setup();
      hookMock.mockReturnValue(result({ subgraph: sharedNow() }));
      // Unknown: not marked.
      rerender(panel({ shared: true, proximityOn: true }));
      expect(drawn("entity:partner-9")?.mark).toBeUndefined();
      // The other seed (B) does connect to it: it is shared, not marked.
      pairsHook.mockImplementation((pairs: { a: string; b: string }[]) => pairs.map((p) => (p.a === B_ID ? status(B_ID, p.b, true) : undefined)));
      rerender(panel({ shared: true, proximityOn: true }));
      expect(drawn("entity:partner-9")?.mark).toBeUndefined();
      // The other seed does not.
      pairsHook.mockImplementation((pairs: { a: string; b: string }[]) => pairs.map((p) => (p.a === B_ID ? status(B_ID, p.b, false) : undefined)));
      rerender(panel({ shared: true, proximityOn: true }));
      expect(drawn("entity:partner-9")?.mark).toBe("not shared by both");
    });

    it("never marks while the previous data is still showing", () => {
      const rerender = setup();
      pairsHook.mockImplementation((pairs: { a: string; b: string }[]) => pairs.map((p) => (p.a === B_ID ? status(B_ID, p.b, false) : undefined)));
      hookMock.mockReturnValue(result({ subgraph: sharedNow(), isPlaceholderData: true }));
      rerender(panel({ shared: true, proximityOn: true }));
      expect(drawn("entity:partner-9")?.mark).toBeUndefined();
    });
  });

  it("shows no count beside 'Shared partners unavailable.' when a refetch fails (item 5)", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2), failure: { kind: "error" } }));
    render(panel());
    expect(screen.getByTestId("shared-unavailable")).toHaveTextContent("Shared partners unavailable.");
    expect(screen.queryByTestId("shared-count")).not.toBeInTheDocument();
    expect(screen.queryByTestId("explore-count")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /See all/ })).not.toBeInTheDocument();
  });

  describe("unavailable layers name the right seed (item 6)", () => {
    it("names the seed absent from the graph, and separately the seed that is not live", () => {
      // Seed A is outside the exported graph (keyed by its id alone); only seed A has a transcript summary,
      // so seed B is the one that is not a live library entity.
      const g = sharedSubgraphFixture(1, 1, {
        layers: ["verified", "proximity"],
        unavailable_layers: ["verified", "proximity"],
        proximity: [proximitySummaryFixture(A_ID)],
      });
      g.nodes[0] = { node_key: `entity:${A_ID}`, node: g.nodes[0]!.node };
      hookMock.mockReturnValue(result({ subgraph: g }));
      render(panel({ proximityOn: true }));
      const text = screen.getByTestId("shared-unavailable-layers").textContent;
      expect(text).toContain("Verified relationships and shared categories can't be compared: Entity A isn't in the exported graph.");
      expect(text).toContain("Transcript proximity can't be compared: Entity B isn't a live library entity.");
    });

    it("says 'one of the seeds' when it cannot tell which", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1, 1, { unavailable_layers: ["verified"] }) }));
      render(panel());
      expect(screen.getByTestId("shared-unavailable-layers")).toHaveTextContent(
        "Verified relationships and shared categories can't be compared: one of the seeds isn't in the exported graph.",
      );
    });
  });

  it("returns focus to 'See all' when the list is closed", () => {
    const g = sharedSubgraphFixture(1, 3);
    hookMock.mockReturnValue(result({ subgraph: g }));
    listServes(g, [rowOf(7, "verified", "verified")]);
    render(panel());
    fireEvent.click(screen.getByRole("button", { name: /See all/ }));
    fireEvent.click(screen.getByRole("button", { name: "Close list" }));
    expect(screen.getByRole("button", { name: /See all/ })).toHaveFocus();
  });
});
