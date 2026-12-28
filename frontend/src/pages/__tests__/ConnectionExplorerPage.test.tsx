/**
 * ConnectionExplorerPage — result states and deep-link prefill (Feature 113).
 * The Cytoscape canvas cannot rasterise in jsdom, so the graph and the picker's
 * search are stubbed; assertions run against the role-queryable table and states.
 */

import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ConnectionKind, GraphSubgraph, ProximityRequest } from "../../api/graph";
import {
  createMemoryRouter,
  MemoryRouter,
  RouterProvider,
  ScrollRestoration,
  useLocation,
  useNavigationType,
} from "react-router-dom";

import { ConnectionExplorerPage } from "../ConnectionExplorerPage";
import {
  A_ID,
  B_ID,
  entityB,
  fixtureConnection,
  fixturePairPassages,
  fixtureSubgraph,
  node as graphNode,
  noPathConnection,
} from "../../components/graph/__tests__/fixtures";

const PARTNER_A = "33333333-3333-4333-8333-333333333333";
const PARTNER_B = "44444444-4444-4444-8444-444444444444";

const connectionMock = vi.fn();
const healthMock = vi.fn();
vi.mock("../../hooks/useConnection", () => ({
  useConnection: (...args: unknown[]) => connectionMock(...args),
  useGraphHealth: () => healthMock(),
  useGraphPresence: () => ({ present: new Set<string>(), isLoading: false }),
}));
vi.mock("../../hooks/usePairPassages", () => ({
  EVIDENCE_PAGE_SIZE: 12,
  usePairPassages: () => ({ items: [], first: undefined, isLoading: true, isError: false, error: null }),
}));
vi.mock("../../components/graph/EvidencePanel", () => ({
  EvidencePanel: ({
    entityAId,
    entityBId,
    window,
    onWindowChange,
    settings,
    revealRequest,
    onRevealed,
  }: {
    revealRequest?: number | null;
    onRevealed?: () => void;
    entityAId: string;
    entityBId: string;
    window: number;
    onWindowChange: (w: number) => void;
    settings?: { window: number };
  }) => (
    <div
      data-testid="evidence-panel"
      data-window={window}
      data-a={entityAId}
      data-b={entityBId}
      data-settings-window={settings?.window ?? ""}
      data-reveal-request={revealRequest ?? ""}
    >
      <h2 id="evidence-heading" tabIndex={-1}>
        Evidence heading
      </h2>
      <button type="button" onClick={() => onWindowChange(120)}>
        pick 120
      </button>
      <button type="button" onClick={() => onRevealed?.()}>
        revealed
      </button>
    </div>
  ),
}));
const explorePanelProps = vi.fn();
vi.mock("../../components/graph/ExplorePanel", () => ({
  ExplorePanel: (props: {
    proximity: ProximityRequest;
    proximityOn: boolean;
    onProximityOnChange: (on: boolean) => void;
    onProximityChange: (next: ProximityRequest) => void;
    onShowEvidence: (a: string, b: string) => void;
  }) => {
    explorePanelProps(props);
    return (
      <div data-testid="explore-panel">
        <button type="button" onClick={() => props.onProximityOnChange(!props.proximityOn)}>
          toggle layer
        </button>
        <button
          type="button"
          onClick={() =>
            props.onProximityChange({
              window: 60,
              minVideos: 2,
              maxVideos: 4,
              excludeRelated: true,
              hideReviewed: true,
            })
          }
        >
          change settings
        </button>
        <button type="button" onClick={() => props.onProximityChange({ ...props.proximity, maxVideos: null })}>
          any maximum
        </button>
        <button type="button" onClick={() => props.onShowEvidence(PARTNER_A, PARTNER_B)}>
          show evidence
        </button>
      </div>
    );
  },
}));
vi.mock("../../hooks/useEntitySearch", () => ({
  useEntitySearch: () => ({ entities: [], isLoading: false, isFetched: false, isError: false, isBelowMinChars: true }),
}));
vi.mock("../../hooks/useEntityDetail", () => ({
  useEntityDetail: () => ({ entityDetail: undefined, aliasNames: [], isLoading: false }),
}));
const connectionGraphProps = vi.fn();
vi.mock("../../components/graph/ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../components/graph/ConnectionGraph")>()),
  ConnectionGraph: (props: Record<string, unknown>) => {
    connectionGraphProps(props);
    return <div data-testid="connection-graph" />;
  },
}));
vi.mock("cytoscape-fcose", () => ({ default: {} }));
vi.mock("cytoscape", async () => (await import("../../components/graph/__tests__/fakeCytoscape")).fakeCytoscapeModule);

function result(overrides: Record<string, unknown> = {}) {
  return { connection: undefined, isLoading: false, failure: null, refetch: vi.fn(), ...overrides };
}

function LocationProbe() {
  const { search } = useLocation();
  const navigationType = useNavigationType();
  return (
    <>
      <output data-testid="location-search">{search}</output>
      <output data-testid="navigation-type">{navigationType}</output>
    </>
  );
}

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <ConnectionExplorerPage />
      <LocationProbe />
    </MemoryRouter>,
  );
}

describe("ConnectionExplorerPage", () => {
  beforeEach(() => {
    connectionMock.mockReset();
    healthMock.mockReset();
    explorePanelProps.mockReset();
    healthMock.mockReturnValue({ health: { status: "complete", servable: true, loaded_at: null, declared_layers: [] }, isLoading: false });
  });

  it("mounts the evidence panel even when there is no KB edge (gap case)", () => {
    connectionMock.mockReturnValue(result({ connection: noPathConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("evidence-panel")).toBeInTheDocument();
  });

  describe("proximity layer in the URL", () => {
    const base = `/connections?a=${A_ID}&b=${B_ID}&mode=explore`;
    const latest = () => explorePanelProps.mock.calls.at(-1)![0] as {
      proximity: ProximityRequest;
      proximityOn: boolean;
    };

    beforeEach(() => {
      connectionMock.mockReturnValue(result());
    });

    it("restores the layer, window, range and both filters from the address", () => {
      renderAt(`${base}&px=1&window=120&vmin=2&vmax=5&novel=1&hidereviewed=1`);
      expect(latest().proximityOn).toBe(true);
      expect(latest().proximity).toEqual({
        window: 120,
        minVideos: 2,
        maxVideos: 5,
        excludeRelated: true,
        hideReviewed: true,
      });
      expect(screen.getByTestId("evidence-panel")).toHaveAttribute("data-window", "120");
    });

    it("defaults to layer off, 30 s, one to Any, and both filters off", () => {
      renderAt(base);
      expect(latest().proximityOn).toBe(false);
      expect(latest().proximity).toEqual({
        window: 30,
        minVideos: 1,
        maxVideos: null,
        excludeRelated: false,
        hideReviewed: false,
      });
    });

    it("falls back to the defaults for invalid values, leaving the address alone", () => {
      renderAt(`${base}&px=yes&window=45&vmin=0&vmax=abc&novel=true&hidereviewed=2`);
      expect(latest().proximityOn).toBe(false);
      expect(latest().proximity).toEqual({
        window: 30,
        minVideos: 1,
        maxVideos: null,
        excludeRelated: false,
        hideReviewed: false,
      });
      expect(screen.getByTestId("location-search").textContent).toContain("vmax=abc");
    });

    it("treats a maximum below the minimum, or a fraction, as Any and Any minimum as 1", () => {
      renderAt(`${base}&vmin=3&vmax=2`);
      expect(latest().proximity).toMatchObject({ minVideos: 3, maxVideos: null });
      renderAt(`${base}&vmin=1.5&vmax=2.5`);
      expect(latest().proximity).toMatchObject({ minVideos: 1, maxVideos: null });
    });

    it("writes the layer's on/off state, keeping the seeds, mode and other settings", () => {
      renderAt(`${base}&window=60`);
      fireEvent.click(screen.getByRole("button", { name: "toggle layer" }));
      let search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).toContain("px=1");
      expect(search).toContain("window=60");
      expect(search).toContain(`a=${A_ID}`);
      expect(search).toContain("mode=explore");
      fireEvent.click(screen.getByRole("button", { name: "toggle layer" }));
      search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).not.toContain("px");
    });

    it("writes every setting on a change, and drops vmax for Any and a filter that is switched off", () => {
      renderAt(`${base}&px=1`);
      fireEvent.click(screen.getByRole("button", { name: "change settings" }));
      let search = screen.getByTestId("location-search").textContent ?? "";
      for (const part of ["px=1", "window=60", "vmin=2", "vmax=4", "novel=1", "hidereviewed=1"]) {
        expect(search).toContain(part);
      }
      expect(latest().proximity.maxVideos).toBe(4);
      fireEvent.click(screen.getByRole("button", { name: "any maximum" }));
      search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).not.toContain("vmax");
      expect(latest().proximity.maxVideos).toBeNull();
    });

    it("does not restore expansions from the address", () => {
      renderAt(`${base}&px=1&expanded=some-entity&expand=some-entity`);
      const props = explorePanelProps.mock.calls.at(-1)![0] as Record<string, unknown>;
      expect(Object.keys(props).sort()).toEqual(
        [
          "enabled",
          "layers",
          "layout",
          "maxCategorySize",
          "onLayersChange",
          "onLayoutChange",
          "onProximityChange",
          "onProximityOnChange",
          "onSharedChange",
          "onShowEvidence",
          "onSpacingChange",
          "proximity",
          "proximityOn",
          "seeds",
          "shared",
          "spacing",
        ],
      );
      // Only the seeds and the settings reach the panel as data, and none of it names the entity.
      expect(props["seeds"]).toEqual([A_ID, B_ID]);
      const data = Object.fromEntries(Object.entries(props).filter(([, v]) => typeof v !== "function"));
      expect(JSON.stringify(data)).not.toContain("some-entity");
    });

    it("parses vmin and vmax as plain digits within a safe cap, else the default", () => {
      renderAt(`${base}&vmin=1e21&vmax=1e21`);
      expect(latest().proximity).toMatchObject({ minVideos: 1, maxVideos: null });
      renderAt(`${base}&vmin=10001&vmax=99999`);
      expect(latest().proximity).toMatchObject({ minVideos: 1, maxVideos: null });
      renderAt(`${base}&vmin=+2&vmax=0x5`);
      expect(latest().proximity).toMatchObject({ minVideos: 1, maxVideos: null });
      renderAt(`${base}&vmin=10000&vmax=10000`);
      expect(latest().proximity).toMatchObject({ minVideos: 10000, maxVideos: 10000 });
    });

    it("replaces rather than stacks history entries for settings, but not for the layer toggle", () => {
      renderAt(`${base}&px=1`);
      fireEvent.click(screen.getByRole("button", { name: "change settings" }));
      expect(screen.getByTestId("navigation-type").textContent).toBe("REPLACE");
      fireEvent.click(screen.getByRole("button", { name: "pick 120" }));
      expect(screen.getByTestId("navigation-type").textContent).toBe("REPLACE");
      fireEvent.click(screen.getByRole("button", { name: "toggle layer" }));
      expect(screen.getByTestId("navigation-type").textContent).toBe("PUSH");
    });

    it("drops window and vmin from the address when they are set back to their defaults", () => {
      renderAt(`${base}&px=1&window=60&vmin=2`);
      const props = explorePanelProps.mock.calls.at(-1)![0] as {
        proximity: ProximityRequest;
        onProximityChange: (next: ProximityRequest) => void;
      };
      act(() => props.onProximityChange({ ...props.proximity, window: 30, minVideos: 1 }));
      const search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).not.toContain("window");
      expect(search).not.toContain("vmin");
      expect(latest().proximity).toMatchObject({ window: 30, minVideos: 1 });
    });
  });

  describe("evidence pair in the URL", () => {
    const base = `/connections?a=${A_ID}&b=${B_ID}&mode=explore&px=1&window=60`;
    const panel = () => screen.getByTestId("evidence-panel");

    beforeEach(() => {
      connectionMock.mockReturnValue(result());
    });

    it("shows the selected pair until an edge or row opens another", () => {
      renderAt(base);
      expect(panel()).toHaveAttribute("data-a", A_ID);
      expect(panel()).toHaveAttribute("data-b", B_ID);

      const before = explorePanelProps.mock.calls.at(-1)![0] as { seeds: string[] };
      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));

      const search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).toContain(`ea=${PARTNER_A}`);
      expect(search).toContain(`eb=${PARTNER_B}`);
      expect(search).toContain(`a=${A_ID}`);
      expect(search).toContain(`b=${B_ID}`);
      expect(panel()).toHaveAttribute("data-a", PARTNER_A);
      expect(panel()).toHaveAttribute("data-b", PARTNER_B);
      // The explored graph, its layers and its window are as they were.
      const after = explorePanelProps.mock.calls.at(-1)![0] as {
        seeds: string[];
        proximityOn: boolean;
        proximity: ProximityRequest;
      };
      expect(after.seeds).toEqual(before.seeds);
      expect(after.proximityOn).toBe(true);
      expect(after.proximity.window).toBe(60);
      expect(panel()).toHaveAttribute("data-window", "60");
    });

    it("changing the window in the panel changes the graph's request, keeping the evidence pair", () => {
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      fireEvent.click(screen.getByRole("button", { name: "pick 120" }));
      expect((explorePanelProps.mock.calls.at(-1)![0] as { proximity: ProximityRequest }).proximity.window).toBe(120);
      expect(panel()).toHaveAttribute("data-a", PARTNER_A);
      expect(panel()).toHaveAttribute("data-window", "120");
    });

    it("restores the evidence pair on reload, even with a single seed", () => {
      renderAt(`/connections?a=${A_ID}&mode=explore&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      expect(panel()).toHaveAttribute("data-a", PARTNER_A);
      expect(panel()).toHaveAttribute("data-b", PARTNER_B);
    });

    it("goes back to the selected pair on request", () => {
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      fireEvent.click(screen.getByRole("button", { name: "Show the selected pair instead" }));
      expect(screen.getByTestId("location-search").textContent).not.toContain("ea=");
      expect(panel()).toHaveAttribute("data-a", A_ID);
    });

    it("asks the panel to reveal itself when evidence is shown, not on load, and clears the request when done", () => {
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      expect(panel()).toHaveAttribute("data-reveal-request", "");
      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));
      expect(panel()).toHaveAttribute("data-reveal-request", "1");
      fireEvent.click(screen.getByRole("button", { name: "revealed" }));
      expect(panel()).toHaveAttribute("data-reveal-request", "");
    });

    it("gives every Show evidence click a request id it has not used before", () => {
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      const requestId = () => panel().getAttribute("data-reveal-request");
      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));
      const first = requestId();
      fireEvent.click(screen.getByRole("button", { name: "revealed" }));
      expect(requestId()).toBe("");
      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));
      const second = requestId();
      expect(first).not.toBe("");
      expect(second).not.toBe("");
      expect(second).not.toBe(first);
    });

    it("hands the reveal request to a panel that appears with it, when evidence is opened with a single seed", () => {
      renderAt(`/connections?a=${A_ID}&mode=explore&px=1`);
      expect(screen.queryByTestId("evidence-panel")).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));
      expect(panel()).toHaveAttribute("data-reveal-request", "1");
    });

    it("ignores an evidence pair that is not made of entity ids", () => {
      renderAt(`${base}&ea=not-an-id&eb=${PARTNER_B}`);
      expect(panel()).toHaveAttribute("data-a", A_ID);
      expect(screen.queryByTestId("evidence-pair-notice")).not.toBeInTheDocument();
    });

    it("offers the selected pair only when the evidence pair is another one", () => {
      renderAt(`${base}&ea=${A_ID}&eb=${B_ID}`);
      expect(screen.getByTestId("evidence-pair-notice")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Show the selected pair instead" })).not.toBeInTheDocument();
    });

    it("treats the selected pair the same in either order", () => {
      renderAt(`${base}&ea=${B_ID}&eb=${A_ID}`);
      expect(screen.queryByRole("button", { name: "Show the selected pair instead" })).not.toBeInTheDocument();
    });

    it("drops the evidence pair when switching to Connect", () => {
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_B}`);
      fireEvent.click(screen.getByRole("radio", { name: "Connect" }));
      const search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).not.toContain("ea=");
      expect(search).not.toContain("eb=");
      expect(search).not.toContain("mode=");
      expect(search).toContain(`a=${A_ID}`);
    });

    it("ignores an incomplete or degenerate evidence pair", () => {
      renderAt(`${base}&ea=${PARTNER_A}`);
      expect(panel()).toHaveAttribute("data-a", A_ID);
      renderAt(`${base}&ea=${PARTNER_A}&eb=${PARTNER_A}`);
      expect(screen.getAllByTestId("evidence-panel").at(-1)).toHaveAttribute("data-a", A_ID);
    });

    it("gives the panel the layer's settings only while the layer is on", () => {
      renderAt(base);
      expect(panel()).toHaveAttribute("data-settings-window", "60");
      renderAt(`/connections?a=${A_ID}&b=${B_ID}&mode=explore&window=60`);
      expect(screen.getAllByTestId("evidence-panel").at(-1)).toHaveAttribute("data-settings-window", "");
    });
  });

  describe("proximity window in the URL", () => {
    const base = `/connections?a=${A_ID}&b=${B_ID}`;
    function panelWindow() {
      return screen.getByTestId("evidence-panel").getAttribute("data-window");
    }

    beforeEach(() => {
      connectionMock.mockReturnValue(result({ connection: noPathConnection() }));
    });

    it("defaults to 30 and leaves the URL untouched when window is missing", () => {
      renderAt(base);
      expect(panelWindow()).toBe("30");
      expect(screen.getByTestId("location-search")).toHaveTextContent(
        `?a=${A_ID}&b=${B_ID}`,
      );
      expect(screen.getByTestId("location-search").textContent).not.toContain("window");
    });

    it("reads window=60", () => {
      renderAt(`${base}&window=60`);
      expect(panelWindow()).toBe("60");
    });

    it("falls back to 30 for an unsupported value without rewriting the URL", () => {
      renderAt(`${base}&window=45`);
      expect(panelWindow()).toBe("30");
      expect(screen.getByTestId("location-search").textContent).toContain("window=45");
    });

    it("writes window=120 on choosing it and keeps a, b and mode", () => {
      renderAt(`${base}&mode=explore`);
      fireEvent.click(screen.getByRole("button", { name: "pick 120" }));
      const search = screen.getByTestId("location-search").textContent ?? "";
      expect(search).toContain("window=120");
      expect(search).toContain(`a=${A_ID}`);
      expect(search).toContain(`b=${B_ID}`);
      expect(search).toContain("mode=explore");
      expect(panelWindow()).toBe("120");
    });
  });

  it("asks for both entities when none are chosen", () => {
    connectionMock.mockReturnValue(result());
    renderAt("/connections");
    expect(screen.getByTestId("pick-prompt")).toBeInTheDocument();
  });

  it("prefills both endpoints from ?a=&b= and requests that pair", () => {
    connectionMock.mockReturnValue(result({ connection: fixtureConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(connectionMock).toHaveBeenCalledWith(A_ID, B_ID, expect.anything());
    const selected = screen.getAllByTestId("picker-selected").map((n) => n.textContent);
    expect(selected).toEqual(["Entity A", "Entity B"]);
  });

  it("renders table rows with endpoints marked for a connected pair", () => {
    connectionMock.mockReturnValue(result({ connection: fixtureConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getAllByRole("row").length).toBeGreaterThan(1);
    expect(screen.getAllByText(/\(endpoint A\)/).length).toBeGreaterThan(0);
  });

  it("gives Connect's graph no spacing, even with spacing in the address", () => {
    connectionGraphProps.mockClear();
    connectionMock.mockReturnValue(result({ connection: fixtureConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}&spacing=roomy`);
    expect(connectionGraphProps).toHaveBeenCalled();
    for (const [props] of connectionGraphProps.mock.calls) {
      expect((props as Record<string, unknown>)["spacing"]).toBeUndefined();
    }
  });

  it("shows the coverage view (kb_degree) for a no-path result, not an error", () => {
    connectionMock.mockReturnValue(result({ connection: noPathConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("no-connection")).toBeInTheDocument();
    expect(screen.getByText("7 knowledge-base facts")).toBeInTheDocument();
    expect(screen.getByText("0 knowledge-base facts")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByTestId("graph-unavailable")).not.toBeInTheDocument();
  });

  it("shows 'not available yet' when the connect call returns 503", () => {
    connectionMock.mockReturnValue(result({ failure: { kind: "unavailable" } }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("graph-unavailable")).toHaveTextContent(/isn.t available yet/);
    expect(screen.queryByTestId("no-connection")).not.toBeInTheDocument();
  });

  it("shows 'not available yet' with the rebuild action when health says loading", () => {
    healthMock.mockReturnValue({ health: { status: "loading", servable: false, loaded_at: null, declared_layers: [] }, isLoading: false });
    connectionMock.mockReturnValue(result());
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("graph-unavailable")).toHaveTextContent(/being rebuilt/);
    expect(connectionMock.mock.calls[0]?.[2]).toMatchObject({ enabled: false });
  });

  it("distinguishes an entity missing from the graph from 'no connection'", () => {
    connectionMock.mockReturnValue(result({ failure: { kind: "not_in_graph", detail: undefined } }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("not-in-graph")).toHaveTextContent(/older than your library/);
    expect(screen.queryByTestId("no-connection")).not.toBeInTheDocument();
  });

  it("never presents two outcomes at once — unavailable excludes result/no-path/not-in-graph (SC-005)", () => {
    healthMock.mockReturnValue({ health: { status: "loading", servable: false, loaded_at: "2026-11-18T00:00:00Z", declared_layers: [] }, isLoading: false });
    connectionMock.mockReturnValue(result({ failure: { kind: "unavailable" } }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("graph-unavailable")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByTestId("no-connection")).not.toBeInTheDocument();
    expect(screen.queryByTestId("not-in-graph")).not.toBeInTheDocument();
    // FR-017: the 'graph as of' line is hidden when the graph is not servable.
    expect(screen.queryByTestId("graph-as-of")).not.toBeInTheDocument();
  });

  it("shows the 'graph as of' line when the graph is servable (FR-017)", () => {
    healthMock.mockReturnValue({ health: { status: "complete", servable: true, loaded_at: "2026-11-18T12:00:00Z", declared_layers: ["observed"] }, isLoading: false });
    connectionMock.mockReturnValue(result({ connection: fixtureConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("graph-as-of")).toHaveTextContent(/Graph as of/);
  });

  it("offers an external lookup for each endpoint in the no-path coverage view (US3, FR-012)", () => {
    connectionMock.mockReturnValue(result({ connection: noPathConnection() }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    // useEntityDetail is mocked with no enrichment, so the fallback Wikidata lookup renders —
    // one per endpoint, so the gap case is always actionable (not blank for un-enriched entities).
    expect(screen.getAllByText("Look up on Wikidata")).toHaveLength(2);
  });

  it("enforces the reach floor (3) and the category-size default (500) in the controls (US4, FR-013/FR-014)", () => {
    connectionMock.mockReturnValue(result());
    renderAt("/connections");
    const reach = screen.getByLabelText(/reach/i) as HTMLInputElement;
    expect(reach.min).toBe("3");
    expect(reach.max).toBe("6"); // mirror the server le=6 cap
    expect(reach.value).toBe("3");
    // Typing above the ceiling clamps to 6 (never sent as 8 → avoids a 422 the user can't read).
    fireEvent.change(reach, { target: { value: "8" } });
    expect(reach.value).toBe("6");
    const cat = screen.getByLabelText(/largest category size/i) as HTMLInputElement;
    expect(cat.value).toBe("500");
  });

  it("surfaces 'not available' up-front when health is unservable, before any entity is picked (FR-010)", () => {
    // Regression: the banner used to be gated on `ready` (both entities picked), so an unloaded
    // or down graph looked fully functional until you tried to connect. Health alone must trigger
    // it — and the pick-prompt yields to it.
    healthMock.mockReturnValue({ health: { status: null, servable: false, loaded_at: null, declared_layers: [] }, isLoading: false });
    connectionMock.mockReturnValue(result());
    renderAt("/connections"); // no ?a=&b= → not ready
    expect(screen.getByTestId("graph-unavailable")).toHaveTextContent(/isn.t available yet/);
    expect(screen.queryByTestId("pick-prompt")).not.toBeInTheDocument();
  });

  function withChains(kinds: ConnectionKind[], kbDegreeA = 7, kbDegreeB = 7) {
    const base = noPathConnection();
    return {
      ...base,
      entity_a: { ...base.entity_a, kb_degree: kbDegreeA },
      entity_b: { ...entityB, kb_degree: kbDegreeB },
      has_connection: true,
      chains: kinds.map((kind) => ({
        kind,
        truncated: false,
        score: null,
        steps: [{ edge_type: "LINKED", kind, to_node: { ...entityB, kb_degree: kbDegreeB }, specificity: null, forward: true }],
      })),
    };
  }

  it("shows the coverage view alongside co-occurrence rows for a co-occurrence-only pair", () => {
    connectionMock.mockReturnValue(
      result({ connection: withChains(["co_occurrence_transcript", "co_occurrence_tags"]) }),
    );
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("no-connection")).toBeInTheDocument();
    expect(screen.getAllByText("7 knowledge-base facts").length).toBe(2);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getAllByRole("row").length).toBe(3); // header + one row per channel
  });

  it("does not show the coverage view for a shared-referent connection", () => {
    connectionMock.mockReturnValue(result({ connection: withChains(["shared_referent"]) }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.queryByTestId("no-connection")).not.toBeInTheDocument();
    expect(screen.getByRole("table")).toBeInTheDocument();
  });

  it("shows the coverage view for a shared-category-only pair (not a KB connection)", () => {
    connectionMock.mockReturnValue(result({ connection: withChains(["shared_category"]) }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("no-connection")).toBeInTheDocument();
  });

  it("omits the hop-limit advice when there is no KB connection, keeps it when connected", () => {
    connectionMock.mockReturnValue(
      result({ connection: { ...withChains(["co_occurrence_tags"]), any_truncated: true } }),
    );
    const { unmount } = renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.queryByText(/hop limit; a longer path may exist/)).not.toBeInTheDocument();
    unmount();
    connectionMock.mockReturnValue(
      result({ connection: { ...withChains(["asserted"]), any_truncated: true } }),
    );
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByText(/hop limit; a longer path may exist/)).toBeInTheDocument();
  });

  it("uses enrichment-gap wording and no larger-reach advice when an endpoint has kb_degree < 3", () => {
    connectionMock.mockReturnValue(
      result({ connection: { ...withChains(["co_occurrence_tags"], 7, 1), any_truncated: true } }),
    );
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    const view = screen.getByTestId("no-connection");
    expect(view).toHaveTextContent(/barely in the knowledge base/);
    expect(view).toHaveTextContent(/enrichment gap/);
    expect(view).not.toHaveTextContent(/larger reach/);
  });

  it("keeps the unrelated-or-thin wording when both endpoints have kb_degree >= 3", () => {
    connectionMock.mockReturnValue(result({ connection: withChains(["co_occurrence_tags"], 5, 9) }));
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    expect(screen.getByTestId("no-connection")).toHaveTextContent(/unrelated, or that one is thinly covered/);
  });

  it("says 'maximum reach', not 'try a larger reach', when truncated at the hop cap", () => {
    // Regression: the advice used to say "try a larger reach" even at the ceiling (reach 6),
    // which is unactionable exactly when shown.
    connectionMock.mockReturnValue(
      result({
        connection: {
          ...withChains(["co_occurrence_tags"], 5, 9),
          any_truncated: true,
          searched_max_hops: 6,
        },
      }),
    );
    renderAt(`/connections?a=${A_ID}&b=${B_ID}`);
    const view = screen.getByTestId("no-connection");
    expect(view).toHaveTextContent(/maximum reach/);
    expect(view).not.toHaveTextContent(/try a larger reach/);
  });
});

/**
 * SC-001, end to end: the real page, panel, controls and hooks. Only the network (`apiFetch`) and
 * the canvas (`cytoscape`) are replaced, so a break between any two of the parts fails here.
 */
describe("Explore journey: layer on, one video, a tapped edge opens its evidence (SC-001)", () => {
  const PARTNER_ID = "33333333-3333-4333-8333-333333333333";
  const apiFetch = vi.fn();

  const withProximityEdge = (): GraphSubgraph => {
    const base = fixtureSubgraph(0);
    return {
      ...base,
      nodes: [
        ...base.nodes,
        { node_key: `entity:${PARTNER_ID}`, node: graphNode({ entity_id: PARTNER_ID, name: "Ilsa Varga", label: "Person" }) },
      ],
      edges: [
        {
          source_key: "key-a",
          target_key: `entity:${PARTNER_ID}`,
          edge_type: "PROXIMITY",
          layer: "proximity",
          forward: true,
          specificity: null,
          proximity: { video_count: 1, closest_gap_seconds: 4, verdict: null, updating: false },
        },
      ],
      proximity: [
        {
          entity_id: A_ID,
          settings: { window_seconds: 60, min_videos: 1, max_videos: 1, exclude_related: false, hide_reviewed: false },
          state: "partners",
          at_window: 1,
          matched: 1,
          shown: 1,
          max_video_count: 1,
          pending_transcripts: 0,
          failed_transcripts: 0,
        },
      ],
    };
  };

  beforeEach(() => {
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
    apiFetch.mockReset();
    apiFetch.mockImplementation(async (url: string) => {
      if (url.startsWith("/graph/health")) {
        return { status: "complete", servable: true, loaded_at: null, declared_layers: [] };
      }
      if (url.startsWith("/graph/neighborhood")) {
        return new URLSearchParams(url.split("?")[1]).getAll("edge_types").includes("proximity")
          ? withProximityEdge()
          : fixtureSubgraph(0);
      }
      if (url.startsWith("/graph/connect/passages?")) return fixturePairPassages();
      throw new Error(`unrouted request: ${url}`);
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("requests the tapped pair's passages at the graph's window", async () => {
    for (const mocked of [
      "../../hooks/useConnection",
      "../../hooks/usePairPassages",
      "../../hooks/useEntitySearch",
      "../../hooks/useEntityDetail",
      "../../components/graph/EvidencePanel",
      "../../components/graph/ExplorePanel",
      "../../components/graph/ConnectionGraph",
    ]) {
      vi.doUnmock(mocked);
    }
    vi.doMock("../../api/config", async (importOriginal) => ({
      ...(await importOriginal<typeof import("../../api/config")>()),
      apiFetch: (...args: unknown[]) => apiFetch(...args),
    }));
    vi.resetModules();
    const { ConnectionExplorerPage: RealPage } = await import("../ConnectionExplorerPage");
    const { fake } = await import("../../components/graph/__tests__/fakeCytoscape");
    fake.reset();

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[`/connections?mode=explore&a=${A_ID}&b=${B_ID}`]}>
          <RealPage />
          <LocationProbe />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByTestId("explore-count");
    await userEvent.click(screen.getByRole("checkbox", { name: /Transcript proximity/ }));
    const windowGroup = await screen.findByRole("group", { name: "Graph window: mentioned within" });
    await userEvent.click(within(windowGroup).getByRole("radio", { name: "60 s" }));
    await userEvent.click(screen.getByRole("radio", { name: "One video" }));
    expect(screen.getByTestId("location-search").textContent).toContain("px=1");
    expect(screen.getByTestId("location-search").textContent).toContain("vmax=1");

    const proximityEdge = () =>
      fake.instances[0]?.added.find((d) => d.group === "edges" && d.classes?.includes("layer-proximity"));
    await waitFor(() => expect(proximityEdge()).toBeDefined());
    const neighborhoodUrls = apiFetch.mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith("/graph/neighborhood"));
    expect(neighborhoodUrls.at(-1)).toContain("window=60");
    expect(neighborhoodUrls.at(-1)).toContain("max_videos=1");

    act(() => fake.instances[0]!.emit("tap", String(proximityEdge()!.data["id"])));

    await waitFor(() => {
      const passageUrls = apiFetch.mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith("/graph/connect/passages?"));
      const params = new URLSearchParams(passageUrls.at(-1)?.split("?")[1]);
      expect(params.get("a")).toBe(A_ID);
      expect(params.get("b")).toBe(PARTNER_ID);
      expect(params.get("window")).toBe("60");
    });
    expect(screen.getByTestId("location-search").textContent).toContain(`ea=${A_ID}`);
    expect(screen.getByTestId("location-search").textContent).toContain(`eb=${PARTNER_ID}`);
  });
});

describe("ConnectionExplorerPage under a data router with scroll restoration", () => {
  beforeEach(() => {
    connectionMock.mockReset();
    healthMock.mockReset();
    explorePanelProps.mockReset();
    healthMock.mockReturnValue({ health: { status: "complete", servable: true, loaded_at: null, declared_layers: [] }, isLoading: false });
    connectionMock.mockReturnValue(result());
  });

  it("keeps the scroll position when evidence is shown or a setting is changed in the address", () => {
    const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    try {
      const router = createMemoryRouter(
        [
          {
            path: "/connections",
            element: (
              <>
                <ConnectionExplorerPage />
                <ScrollRestoration />
              </>
            ),
          },
        ],
        { initialEntries: [`/connections?a=${A_ID}&mode=explore&px=1`] },
      );
      render(<RouterProvider router={router} />);
      scrollTo.mockClear();

      fireEvent.click(screen.getByRole("button", { name: "show evidence" }));
      expect(router.state.location.search).toContain("ea=");
      fireEvent.click(screen.getByRole("button", { name: "pick 120" }));
      expect(router.state.location.search).toContain("window=120");
      expect(scrollTo).not.toHaveBeenCalled();
    } finally {
      scrollTo.mockRestore();
    }
  });
});
