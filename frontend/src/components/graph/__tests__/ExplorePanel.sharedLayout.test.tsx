/**
 * Toggling the shared control while the previous data is still showing (Feature 127, FR-017): the
 * fresh two-seed layout runs on the shared nodes, and nothing from the full view is remembered
 * under the shared key. Real ExplorePanel and ConnectionGraph over the fake Cytoscape.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { ExplorePanel } from "../ExplorePanel";
import { clearSavedLayouts, getSavedLayout } from "../graphLayoutCache";
import { fake } from "./fakeCytoscape";
import { A_ID, B_ID, PANEL_STATE, fixtureSubgraph, sharedPartnerFixture, sharedSubgraphFixture } from "./fixtures";
import type { SharedPartner } from "../../../api/graph";

const graphProps: Record<string, unknown>[] = [];
vi.mock("../ConnectionGraph", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../ConnectionGraph")>();
  return {
    ...actual,
    ConnectionGraph: (props: Record<string, unknown>) => {
      graphProps.push(props);
      return createElement(actual.ConnectionGraph, props as never);
    },
  };
});
const listHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => listHook(...args),
}));
vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("./fakeCytoscape")).fakeCytoscapeModule);
const hookMock = vi.fn();
vi.mock("../../../hooks/useNeighborhood", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useNeighborhood")>()),
  useNeighborhood: (...args: unknown[]) => hookMock(...args),
  useExpansions: () => ({ results: [], pending: 0, failed: 0 }),
}));
vi.mock("../../../hooks/useProximityPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useProximityPartners")>()),
  useProximityPairs: (pairs: unknown[]) => pairs.map(() => undefined),
}));

/** Lets every pending effect and state update run, so "nothing happened" is a settled fact. */
const flush = async () => {
  for (let i = 0; i < 5; i++) await act(async () => {});
};
const result = (overrides: Record<string, unknown>) => ({
  subgraph: undefined,
  isLoading: false,
  isPlaceholderData: false,
  failure: null,
  refetch: vi.fn(),
  ...overrides,
});
const panel = (
  shared: boolean,
  layout: "force" | "band" = "force",
  onLayoutChange: (l: "force" | "band") => void = vi.fn(),
  seeds: string[] = [A_ID, B_ID],
) => (
  <ExplorePanel {...PANEL_STATE} shared={shared} layout={layout} onLayoutChange={onLayoutChange} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={seeds} />
);
const KEY = `explore|${A_ID}>${B_ID}`;

describe("toggling the shared control over data still on screen", () => {
  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    hookMock.mockReset();
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("lays the shared nodes out fresh when they arrive, and saves nothing of the full view under |shared", async () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(6) }));
    const { rerender } = render(panel(false));
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    // The control is on, but the full graph is still what is showing.
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(6), isPlaceholderData: true }));
    rerender(panel(true));
    fake.instances[0]!.emit("layoutstop");
    expect(getSavedLayout(`${KEY}|shared`)).toBeUndefined();
    // The shared answer arrives.
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    rerender(panel(true));
    await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThanOrEqual(2));
    const call = fake.layoutCalls.at(-1)!;
    expect(call).toMatchObject({ name: "fcose", randomize: false, fit: true });
    expect((call["fixedNodeConstraint"] as { nodeId: string }[]).map((p) => p.nodeId)).toEqual(["key-a", "key-b"]);
    fake.instances[0]!.emit("layoutstop");
    expect(Object.keys(getSavedLayout(`${KEY}|shared`)!.positions).sort()).toEqual(["key-a", "key-b", "key-p0", "key-p1"]);
    expect(Object.keys(getSavedLayout(`${KEY}|full`)!.positions)).toContain("key-n0");
  });

  it("does the same turning it off while the shared data is still showing", async () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    const { rerender } = render(panel(true));
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2), isPlaceholderData: true }));
    rerender(panel(false));
    fake.instances[0]!.emit("layoutstop");
    expect(getSavedLayout(`${KEY}|full`)).toBeUndefined();
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(6) }));
    rerender(panel(false));
    await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThanOrEqual(2));
    expect(fake.layoutCalls.at(-1)).toMatchObject({ name: "fcose", randomize: false, fit: true });
  });
});

describe("the Layout menu (Feature 128)", () => {
  const last = () => graphProps.at(-1)!;
  const reversed = (n: number) => {
    const g = sharedSubgraphFixture(n);
    return { ...g, shared_first_page: [...g.shared_first_page!].reverse() };
  };
  beforeEach(() => {
    fake.reset();
    clearSavedLayouts();
    hookMock.mockReset();
    graphProps.length = 0;
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is offered only while the shared view is on", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
    const { rerender } = render(panel(false));
    expect(screen.queryByLabelText("Layout")).toBeNull();
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    rerender(panel(true));
    expect(screen.getByLabelText("Layout")).toBeInTheDocument();
  });

  it("lists Force then Band, with Force chosen by default", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    render(panel(true));
    const select = screen.getByLabelText("Layout") as HTMLSelectElement;
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Force", "Band"]);
    expect(select.value).toBe("force");
  });

  it("shows Band when it is the effective layout, and reports a choice", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    const onLayoutChange = vi.fn();
    render(panel(true, "band", onLayoutChange));
    const select = screen.getByLabelText("Layout") as HTMLSelectElement;
    expect(select.value).toBe("band");
    fireEvent.change(select, { target: { value: "force" } });
    expect(onLayoutChange).toHaveBeenCalledWith("force");
    fireEvent.change(select, { target: { value: "band" } });
    expect(onLayoutChange).toHaveBeenCalledWith("band");
  });

  it("gives the graph the band, in the server's shared order, under a |shared|band key", () => {
    const data = reversed(4);
    hookMock.mockReturnValue(result({ subgraph: data }));
    render(panel(true, "band"));
    expect(last()["layout"]).toBe("band");
    expect(last()["bandOrder"]).toEqual(data.shared_first_page!.map((r) => r.node_key));
    expect(last()["bandOrder"]).toEqual(["key-p3", "key-p2", "key-p1", "key-p0"]);
    expect(last()["layoutKey"]).toBe(`${KEY}|shared|band`);
  });

  it("keeps the Force keys as they were", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    const { rerender } = render(panel(true));
    expect(last()["layoutKey"]).toBe(`${KEY}|shared`);
    expect(last()["layout"]).toBe("force");
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
    rerender(panel(false));
    expect(last()["layoutKey"]).toBe(`${KEY}|full`);
    rerender(
      <ExplorePanel {...PANEL_STATE} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID]} />,
    );
    expect(last()["layoutKey"]).toBe(`explore|${A_ID}`);
  });

  it("is Force while the data on screen is not the shared view", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4), isPlaceholderData: true }));
    render(panel(true, "band"));
    expect(last()["layout"]).toBe("force");
    expect(last()["layoutKey"]).toBe(`${KEY}|full`);
  });

  it("keeps the last settled band order while placeholder data shows", () => {
    const settled = reversed(3);
    hookMock.mockReturnValue(result({ subgraph: settled }));
    const { rerender } = render(panel(true, "band"));
    const order = ["key-p2", "key-p1", "key-p0"];
    expect(last()["bandOrder"]).toEqual(order);
    hookMock.mockReturnValue(result({ subgraph: { ...settled, shared_first_page: [] }, isPlaceholderData: true }));
    rerender(panel(true, "band"));
    expect(last()["bandOrder"]).toEqual(order);
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    rerender(panel(true, "band"));
    expect(last()["bandOrder"]).toEqual(["key-p0", "key-p1", "key-p2"]);
  });

  it("runs no layout when the control is turned off while Band is chosen and the shared data still shows", async () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    const { rerender } = render(panel(true, "band"));
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    fake.instances[0]!.emit("layoutstop");
    // The page keeps layout=band from the address; the shared data is the placeholder.
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3), isPlaceholderData: true }));
    rerender(panel(false, "band"));
    await flush();
    expect(fake.layoutCalls).toHaveLength(1);
    expect(last()["layoutKey"]).toBe(`${KEY}|shared|band`);
    expect(screen.queryByLabelText("Layout")).toBeNull();
  });

  describe("when the seeds change under a Band address", () => {
    const C_ID = "33333333-3333-4333-8333-333333333333";
    const pairC = () => {
      const g = reversed(4);
      return {
        ...g,
        seeds: [A_ID, C_ID],
        nodes: g.nodes.map((n) => (n.node_key === "key-b" ? { ...n, node: { ...n.node, entity_id: C_ID } } : n)),
        shared: { ...g.shared!, seeds: [A_ID, C_ID] },
      };
    };

    it("builds no band from the previous pair's data, and builds this pair's when it settles", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
      const { rerender } = render(panel(true, "band"));
      await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
      fake.instances[0]!.emit("layoutstop");

      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3), isPlaceholderData: true }));
      rerender(panel(true, "band", vi.fn(), [A_ID, C_ID]));
      await flush();
      expect(last()["layout"]).toBe("force");
      expect(last()["layoutKey"]).toBe(`explore|${A_ID}>${C_ID}|shared`);
      expect(last()["bandOrder"]).toEqual([]);
      expect(fake.layoutCalls.slice(1).some((c) => c["name"] === "preset")).toBe(false);
      fake.instances[0]!.emit("layoutstop");

      const settled = pairC();
      hookMock.mockReturnValue(result({ subgraph: settled }));
      rerender(panel(true, "band", vi.fn(), [A_ID, C_ID]));
      await waitFor(() => expect(fake.layoutCalls.at(-1)!["name"]).toBe("preset"));
      expect(fake.layoutCalls.at(-1)).toMatchObject({ fit: true });
      expect(last()["layoutKey"]).toBe(`explore|${A_ID}>${C_ID}|shared|band`);
      expect(last()["bandOrder"]).toEqual(["key-p3", "key-p2", "key-p1", "key-p0"]);
    });

    it("does not carry the previous pair's settled order over to a pair whose data has not settled", () => {
      hookMock.mockReturnValue(result({ subgraph: reversed(3) }));
      const { rerender } = render(panel(true, "band"));
      expect(last()["bandOrder"]).toEqual(["key-p2", "key-p1", "key-p0"]);
      hookMock.mockReturnValue(result({ subgraph: reversed(3), isPlaceholderData: true }));
      rerender(panel(true, "band", vi.fn(), [A_ID, C_ID]));
      expect(last()["bandOrder"]).toEqual([]);
    });
  });

  it("recognises its pair's shared data whichever order the response lists the seeds in", async () => {
    // The request sorts the seeds; a response may list them either way round.
    const g = sharedSubgraphFixture(3);
    hookMock.mockReturnValue(result({ subgraph: { ...g, shared: { ...g.shared!, seeds: [B_ID, A_ID] } } }));
    render(panel(true, "band"));
    await waitFor(() => expect(fake.layoutCalls).toHaveLength(1));
    expect(last()["layout"]).toBe("band");
    expect(last()["bandOrder"]).toEqual(["key-p0", "key-p1", "key-p2"]);
    expect(fake.layoutCalls[0]!["name"]).toBe("preset");
  });

  it("is Force when Band is in the address but the shared view is off, or there is one seed", () => {
    hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(4) }));
    const { rerender } = render(panel(false, "band"));
    expect(last()["layout"]).toBe("force");
    expect(last()["layoutKey"]).toBe(`${KEY}|full`);
    rerender(panel(false, "band", vi.fn(), [A_ID]));
    expect(last()["layout"]).toBe("force");
    expect(last()["layoutKey"]).toBe(`explore|${A_ID}`);
  });

  it("keys a swapped pair separately, so the swap never restores the other order's band", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
    const { rerender } = render(panel(true, "band"));
    expect(last()["layoutKey"]).toBe(`explore|${A_ID}>${B_ID}|shared|band`);
    rerender(panel(true, "band", vi.fn(), [B_ID, A_ID]));
    expect(last()["layoutKey"]).toBe(`explore|${B_ID}>${A_ID}|shared|band`);
  });

  describe("added shared partners in the band order", () => {
    /** The list's row at a rank. Keys fall as the rank rises, so an id sort differs from a rank sort. */
    const rowAt = (n: number, overrides: Partial<SharedPartner> = {}): SharedPartner => {
      const base = sharedPartnerFixture(n);
      const key = `key-z${String(100 - n).padStart(3, "0")}`;
      const retarget = (side: SharedPartner["to_a"]) => ({ ...side, edges: side.edges.map((e) => ({ ...e, target_key: key })) });
      // Both sides on the verified layer, which is on by default (a proximity side would be "outside" with that layer off).
      const toA = retarget(base.to_a);
      const toB = { seed_entity_id: B_ID, edges: toA.edges.map((e) => ({ ...e, source_key: "key-b" })) };
      return { ...base, node_key: key, to_a: toA, to_b: toB, ...overrides };
    };
    const first = () => sharedSubgraphFixture(3, 120);
    const firstKeys = ["key-p0", "key-p1", "key-p2"];
    const serveList = (rowsAt: (offset: number) => SharedPartner[] = (o) => Array.from({ length: 25 }, (_, i) => rowAt(o + i))) =>
      listHook.mockImplementation(({ offset = 0 }: { offset?: number }) => ({
        page: { summary: first().shared!, items: rowsAt(offset), limit: 25, offset },
        isLoading: false,
        isPlaceholderData: false,
        isError: false,
        refetch: vi.fn(),
      }));
    const addAt = (offsetPages: number, index: number) => {
      // Page back to the start, then forward, so each add is made on the page it names.
      while (screen.queryByRole("button", { name: "Previous page" })?.getAttribute("aria-disabled") !== "true") {
        fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
      }
      for (let k = 0; k < offsetPages; k++) fireEvent.click(screen.getByRole("button", { name: "Next page" }));
      fireEvent.click(within(screen.getAllByTestId("shared-partner-row")[index]!).getByRole("button", { name: /^Add/ }));
    };
    beforeEach(() => {
      listHook.mockReset();
      hookMock.mockReturnValue(result({ subgraph: first() }));
      serveList();
    });

    it("places them after the first page, by rank then key, whatever order they were added in", () => {
      render(panel(true, "band"));
      fireEvent.click(screen.getByRole("button", { name: /See all 120/ }));
      addAt(3, 0); // rank 75
      addAt(2, 1); // rank 51
      const added = [rowAt(51).node_key, rowAt(75).node_key];
      expect(last()["bandOrder"]).toEqual([...firstKeys, ...added]);
      // The same two, added the other way round, read the same.
      expect(added).toEqual(["key-z049", "key-z025"]);
    });

    it("does not count an added partner twice once the first page holds it", () => {
      const { rerender } = render(panel(true, "band"));
      fireEvent.click(screen.getByRole("button", { name: /See all 120/ }));
      addAt(2, 1); // rank 51, key-z049
      const g = first();
      const same = rowAt(51);
      hookMock.mockReturnValue(
        result({
          subgraph: {
            ...g,
            nodes: [...g.nodes.slice(0, 3), { node_key: same.node_key, node: same.node }, ...g.nodes.slice(3)],
            shared_first_page: [g.shared_first_page![0]!, same, ...g.shared_first_page!.slice(1)],
          },
        }),
      );
      rerender(panel(true, "band"));
      expect(last()["bandOrder"]).toEqual(["key-p0", "key-z049", "key-p1", "key-p2"]);
    });

    it("leaves out an added partner the current settings no longer connect to both seeds", () => {
      const outside = rowAt(0);
      serveList((o) => (o === 0 ? [outside] : []));
      const withLayers = (layers: ReadonlySet<"verified" | "category">) => (
        <ExplorePanel {...PANEL_STATE} layers={layers} shared layout="band" onLayoutChange={vi.fn()} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} />
      );
      const { rerender } = render(withLayers(new Set(["verified", "category"])));
      fireEvent.click(screen.getByRole("button", { name: /See all 120/ }));
      fireEvent.click(screen.getByRole("button", { name: /^Add/ }));
      expect(last()["bandOrder"]).toEqual([...firstKeys, outside.node_key]);
      rerender(withLayers(new Set(["category"])));
      expect(last()["bandOrder"]).toEqual(firstKeys);
    });

    it("keeps the settled band order, and lays nothing out, while placeholder data shows", async () => {
      const outside = rowAt(0);
      serveList((o) => (o === 0 ? [outside] : []));
      const withLayers = (layers: ReadonlySet<"verified" | "category">) => (
        <ExplorePanel {...PANEL_STATE} layers={layers} shared layout="band" onLayoutChange={vi.fn()} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} />
      );
      const { rerender } = render(withLayers(new Set(["verified", "category"])));
      fireEvent.click(screen.getByRole("button", { name: /See all 120/ }));
      fireEvent.click(screen.getByRole("button", { name: /^Add/ }));
      await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThan(0));
      rerender(withLayers(new Set(["category"])));
      expect(last()["bandOrder"]).toEqual(firstKeys);
      await waitFor(() => expect(fake.layoutCalls.length).toBeGreaterThan(1));
      const settledCalls = fake.layoutCalls.length;
      // The same data comes back as the previous request's placeholder: nothing of the band changes.
      hookMock.mockReturnValue(result({ subgraph: first(), isPlaceholderData: true }));
      rerender(withLayers(new Set(["category"])));
      await flush();
      expect(last()["bandOrder"]).toEqual(firstKeys);
      expect(fake.layoutCalls).toHaveLength(settledCalls);
      // It settles with the same order: still nothing.
      hookMock.mockReturnValue(result({ subgraph: first() }));
      rerender(withLayers(new Set(["category"])));
      await flush();
      expect(fake.layoutCalls).toHaveLength(settledCalls);
    });
  });
});
