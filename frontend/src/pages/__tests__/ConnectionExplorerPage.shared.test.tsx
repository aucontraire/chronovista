/**
 * ConnectionExplorerPage — the shared-partners view and the visible layers in the address
 * (Feature 127, FR-008, FR-008a). The panel is stubbed; assertions read what it is given and the
 * address the page writes.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import {
  MemoryRouter,
  RouterProvider,
  ScrollRestoration,
  createMemoryRouter,
  useLocation,
  useNavigationType,
} from "react-router-dom";

import type { EdgeLayer } from "../../api/graph";
import type { SpacingStep } from "../../components/graph/ConnectionGraph";
import { ConnectionExplorerPage } from "../ConnectionExplorerPage";
import { A_ID, B_ID } from "../../components/graph/__tests__/fixtures";

const connectionMock = vi.fn();
vi.mock("../../hooks/useConnection", () => ({
  useConnection: (...args: unknown[]) => connectionMock(...args),
  useGraphHealth: () => ({
    health: { status: "complete", servable: true, loaded_at: null, declared_layers: [] },
    isLoading: false,
  }),
  useGraphPresence: () => ({ present: new Set<string>([PICKED_ID]), isLoading: false }),
}));
const PICKED_ID = "55555555-5555-4555-8555-555555555555";
const searchMock = vi.fn();
vi.mock("../../hooks/useEntitySearch", () => ({
  useEntitySearch: (text: string) => searchMock(text),
}));
vi.mock("../../hooks/useEntityDetail", () => ({
  useEntityDetail: () => ({ entityDetail: undefined, aliasNames: [], isLoading: false }),
}));
vi.mock("../../components/graph/EvidencePanel", () => ({ EvidencePanel: () => null }));

interface PanelProps {
  seeds: string[];
  layers: ReadonlySet<EdgeLayer>;
  onLayersChange: (next: ReadonlySet<EdgeLayer>) => void;
  shared: boolean;
  onSharedChange: (on: boolean) => void;
  layout: "force" | "band";
  onLayoutChange: (next: "force" | "band") => void;
  spacing: SpacingStep;
  onSpacingChange: (next: SpacingStep) => void;
  onProximityOnChange: (on: boolean) => void;
  onProximityChange: (next: { window: number; minVideos: number; maxVideos: number | null; excludeRelated: boolean; hideReviewed: boolean }) => void;
  onShowEvidence: (a: string, b: string) => void;
}
const PARTNER_A = "33333333-3333-4333-8333-333333333333";
const PARTNER_B = "44444444-4444-4444-8444-444444444444";
const panelProps = vi.fn();
vi.mock("../../components/graph/ExplorePanel", () => ({
  ExplorePanel: (props: PanelProps) => {
    panelProps(props);
    return (
      <div>
        <button type="button" onClick={() => props.onSharedChange(!props.shared)}>
          toggle shared
        </button>
        <button type="button" onClick={() => props.onProximityOnChange(true)}>
          proximity on
        </button>
        <button
          type="button"
          onClick={() => props.onProximityChange({ window: 120, minVideos: 2, maxVideos: null, excludeRelated: true, hideReviewed: false })}
        >
          proximity settings
        </button>
        <button type="button" onClick={() => props.onShowEvidence(PARTNER_A, PARTNER_B)}>
          show evidence
        </button>
        <button type="button" onClick={() => props.onLayersChange(new Set<EdgeLayer>(["verified", "co_occurrence"]))}>
          set layers
        </button>
        <button type="button" onClick={() => props.onLayersChange(new Set<EdgeLayer>(["verified", "category"]))}>
          default layers
        </button>
        <button type="button" onClick={() => props.onLayersChange(new Set<EdgeLayer>())}>
          no layers
        </button>
      </div>
    );
  },
}));

function Probe() {
  const { search } = useLocation();
  const type = useNavigationType();
  return (
    <>
      <output data-testid="search">{search}</output>
      <output data-testid="nav-type">{type}</output>
    </>
  );
}
const search = () => screen.getByTestId("search").textContent ?? "";
const latest = () => panelProps.mock.calls.at(-1)![0] as PanelProps;
const base = `/connections?a=${A_ID}&b=${B_ID}&mode=explore`;
function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <ConnectionExplorerPage />
      <Probe />
    </MemoryRouter>,
  );
}
const layerList = (l: ReadonlySet<EdgeLayer>) => [...l].sort();

describe("ConnectionExplorerPage shared view in the address", () => {
  beforeEach(() => {
    panelProps.mockReset();
    searchMock.mockReset();
    searchMock.mockReturnValue({ entities: [], isLoading: false, isFetched: false, isError: false, isBelowMinChars: true });
    connectionMock.mockReset();
    connectionMock.mockReturnValue({ connection: undefined, isLoading: false, failure: null, refetch: vi.fn() });
  });

  it("round-trips shared=1, and anything else is off", () => {
    renderAt(`${base}&shared=1`);
    expect(latest().shared).toBe(true);
    renderAt(`${base}&shared=yes`);
    expect(latest().shared).toBe(false);
    renderAt(base);
    expect(latest().shared).toBe(false);
  });

  it("writes shared on and off, keeping the seeds and mode", () => {
    renderAt(base);
    fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
    expect(search()).toContain("shared=1");
    expect(search()).toContain(`a=${A_ID}`);
    expect(search()).toContain("mode=explore");
    fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
    expect(search()).not.toContain("shared");
  });

  it("clears shared when either seed changes", () => {
    // The page's pickers are real here; clearing seed A goes through setEndpoint.
    renderAt(`${base}&shared=1`);
    fireEvent.click(screen.getByRole("button", { name: "Change Entity A" }));
    expect(search()).not.toContain("shared");
  });

  it("reads layers from the address: absent is verified + category", () => {
    renderAt(base);
    expect(layerList(latest().layers)).toEqual(["category", "verified"]);
  });

  it("round-trips layers in any order and ignores unknown values and proximity", () => {
    renderAt(`${base}&layers=co_occurrence,bogus,verified,proximity`);
    expect(layerList(latest().layers)).toEqual(["co_occurrence", "verified"]);
  });

  it("falls back to the default when no listed value is known, and to no layers for an empty list", () => {
    renderAt(`${base}&layers=bogus`);
    expect(layerList(latest().layers)).toEqual(["category", "verified"]);
    renderAt(`${base}&layers=`);
    expect(layerList(latest().layers)).toEqual([]);
  });

  it("writes layers, and drops the parameter when they are the default", () => {
    renderAt(base);
    fireEvent.click(screen.getByRole("button", { name: "set layers" }));
    expect(search()).toContain("layers=verified%2Cco_occurrence");
    expect(layerList(latest().layers)).toEqual(["co_occurrence", "verified"]);
    fireEvent.click(screen.getByRole("button", { name: "default layers" }));
    expect(search()).not.toContain("layers");
    fireEvent.click(screen.getByRole("button", { name: "no layers" }));
    expect(search()).toContain("layers=");
    expect(layerList(latest().layers)).toEqual([]);
  });

  it("does not scroll when shared or layers are written", () => {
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
        { initialEntries: [base] },
      );
      render(<RouterProvider router={router} />);
      scrollTo.mockClear();
      fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
      fireEvent.click(screen.getByRole("button", { name: "set layers" }));
      expect(router.state.location.search).toContain("shared=1");
      expect(router.state.location.search).toContain("layers=");
      expect(scrollTo).not.toHaveBeenCalled();
    } finally {
      scrollTo.mockRestore();
    }
  });

  it("passes the seeds in address order", () => {
    renderAt(`/connections?a=${B_ID}&b=${A_ID}&mode=explore`);
    expect(latest().seeds).toEqual([B_ID, A_ID]);
  });

  describe("the layout in the address", () => {
    it("passes band only for layout=band, and force otherwise", () => {
      renderAt(`${base}&shared=1&layout=band`);
      expect(latest().layout).toBe("band");
      renderAt(`${base}&shared=1&layout=junk`);
      expect(latest().layout).toBe("force");
      renderAt(`${base}&shared=1`);
      expect(latest().layout).toBe("force");
    });

    it("keeps passing band when the shared control is turned off, so the panel decides from its data", () => {
      renderAt(`${base}&shared=1&layout=band`);
      fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
      expect(search()).not.toContain("shared");
      expect(search()).toContain("layout=band");
      expect(latest().shared).toBe(false);
      expect(latest().layout).toBe("band");
    });

    it("writes and removes layout, replacing the history entry each time", () => {
      renderAt(`${base}&shared=1`);
      expect(screen.getByTestId("nav-type").textContent).toBe("POP");
      act(() => latest().onLayoutChange("band"));
      expect(search()).toContain("layout=band");
      expect(screen.getByTestId("nav-type").textContent).toBe("REPLACE");
      act(() => latest().onLayoutChange("force"));
      expect(search()).not.toContain("layout");
      expect(screen.getByTestId("nav-type").textContent).toBe("REPLACE");
    });

    it("keeps layout=band in the address while the shared view is off, and uses it again when it is turned on", () => {
      renderAt(`${base}&layout=band`);
      expect(latest().shared).toBe(false);
      expect(search()).toContain("layout=band");
      fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
      expect(search()).toContain("shared=1");
      expect(search()).toContain("layout=band");
      expect(latest().shared).toBe(true);
      expect(latest().layout).toBe("band");
    });

    it("does not make the shared view of one seed", () => {
      renderAt(`/connections?a=${A_ID}&mode=explore&shared=1&layout=band`);
      expect(latest().shared).toBe(false);
      expect(search()).toContain("layout=band");
    });

    it("selecting a new entity as a seed clears shared and layout too", () => {
      searchMock.mockReturnValue({
        entities: [{ entity_id: PICKED_ID, canonical_name: "Placeholder Entity" }],
        isLoading: false, isFetched: true, isError: false, isBelowMinChars: false,
      });
      renderAt(`/connections?b=${B_ID}&mode=explore&shared=1&layout=band`);
      fireEvent.change(screen.getByLabelText("Entity A"), { target: { value: "pl" } });
      fireEvent.click(screen.getByRole("button", { name: "Placeholder Entity" }));
      expect(search()).toContain(`a=${PICKED_ID}`);
      expect(search()).not.toContain("shared");
      expect(search()).not.toContain("layout");
    });

    it("keeps layout=band through every other address writer", () => {
      const keeps = (label: string, act: () => void, from = `${base}&shared=1&layout=band`) => {
        const { unmount } = renderAt(from);
        act();
        expect(search(), label).toContain("layout=band");
        unmount();
      };
      keeps("mode to Connect", () => fireEvent.click(screen.getByRole("radio", { name: "Connect" })));
      keeps("mode to Explore", () => fireEvent.click(screen.getByRole("radio", { name: "Explore" })), `/connections?a=${A_ID}&b=${B_ID}&shared=1&layout=band`);
      keeps("proximity on", () => fireEvent.click(screen.getByRole("button", { name: "proximity on" })));
      keeps("proximity settings", () => fireEvent.click(screen.getByRole("button", { name: "proximity settings" })));
      keeps("layers", () => fireEvent.click(screen.getByRole("button", { name: "set layers" })));
      keeps("evidence for a pair", () => fireEvent.click(screen.getByRole("button", { name: "show evidence" })));
      keeps(
        "the selected pair's evidence",
        () => fireEvent.click(screen.getByRole("button", { name: "Show the selected pair instead" })),
        `${base}&shared=1&layout=band&ea=${PARTNER_A}&eb=${PARTNER_B}`,
      );
    });

    it("replaces the history entry for the shared control, as for the layout", () => {
      renderAt(`${base}&shared=1`);
      fireEvent.click(screen.getByRole("button", { name: "toggle shared" }));
      expect(screen.getByTestId("nav-type").textContent).toBe("REPLACE");
    });

    it.each(["Change Entity A", "Change Entity B"])("removes shared and layout when a seed changes (%s)", (name) => {
      renderAt(`${base}&shared=1&layout=band`);
      fireEvent.click(screen.getByRole("button", { name }));
      expect(search()).not.toContain("shared");
      expect(search()).not.toContain("layout");
    });
  });

  describe("the spacing in the address", () => {
    it("passes the step named by an exact spacing value", () => {
      renderAt(`${base}&spacing=roomy`);
      expect(latest().spacing).toBe("roomy");
    });

    it.each(["", "&spacing=huge", "&spacing=ROOMY", "&spacing="])(
      "passes normal and leaves the address alone for %j",
      async (suffix) => {
        renderAt(`${base}${suffix}`);
        await act(async () => {});
        expect(latest().spacing).toBe("normal");
        expect(search()).toBe(`?a=${A_ID}&b=${B_ID}&mode=explore${suffix}`);
      },
    );

    it("writes spacing and removes it at normal, replacing the history entry each time", () => {
      renderAt(base);
      expect(screen.getByTestId("nav-type").textContent).toBe("POP");
      act(() => latest().onSpacingChange("roomy"));
      expect(search()).toContain("spacing=roomy");
      expect(latest().spacing).toBe("roomy");
      expect(screen.getByTestId("nav-type").textContent).toBe("REPLACE");
      act(() => latest().onSpacingChange("normal"));
      expect(search()).not.toContain("spacing");
      expect(latest().spacing).toBe("normal");
      expect(screen.getByTestId("nav-type").textContent).toBe("REPLACE");
    });

    it("does not scroll when spacing is written", () => {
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
          { initialEntries: [base] },
        );
        render(<RouterProvider router={router} />);
        scrollTo.mockClear();
        act(() => latest().onSpacingChange("compact"));
        expect(router.state.location.search).toContain("spacing=compact");
        expect(scrollTo).not.toHaveBeenCalled();
      } finally {
        scrollTo.mockRestore();
      }
    });

    it("keeps spacing when a seed changes (setEndpoint), unlike shared and layout", () => {
      renderAt(`${base}&shared=1&layout=band&spacing=spacious`);
      fireEvent.click(screen.getByRole("button", { name: "Change Entity A" }));
      expect(search()).not.toContain("shared");
      expect(search()).not.toContain("layout");
      expect(search()).toContain("spacing=spacious");
    });

    it("keeps spacing through the shared toggle, the layout change and the other writers", () => {
      const keeps = (label: string, change: () => void, from = `${base}&shared=1&spacing=compact`) => {
        const { unmount } = renderAt(from);
        change();
        expect(search(), label).toContain("spacing=compact");
        unmount();
      };
      keeps("shared toggle", () => fireEvent.click(screen.getByRole("button", { name: "toggle shared" })));
      keeps("layout to band", () => act(() => latest().onLayoutChange("band")));
      keeps("layout to force", () => act(() => latest().onLayoutChange("force")), `${base}&shared=1&layout=band&spacing=compact`);
      keeps("proximity on", () => fireEvent.click(screen.getByRole("button", { name: "proximity on" })));
      keeps("proximity settings", () => fireEvent.click(screen.getByRole("button", { name: "proximity settings" })));
      keeps("layers", () => fireEvent.click(screen.getByRole("button", { name: "set layers" })));
      keeps("evidence for a pair", () => fireEvent.click(screen.getByRole("button", { name: "show evidence" })));
      keeps(
        "the selected pair's evidence",
        () => fireEvent.click(screen.getByRole("button", { name: "Show the selected pair instead" })),
        `${base}&shared=1&spacing=compact&ea=${PARTNER_A}&eb=${PARTNER_B}`,
      );
    });

    it("keeps spacing from Explore to Connect and back, and renders no panel in Connect", () => {
      renderAt(`${base}&spacing=roomy`);
      fireEvent.click(screen.getByRole("radio", { name: "Connect" }));
      expect(search()).toContain("spacing=roomy");
      expect(screen.queryByRole("button", { name: "toggle shared" })).toBeNull();
      panelProps.mockClear();
      fireEvent.click(screen.getByRole("radio", { name: "Explore" }));
      expect(search()).toContain("spacing=roomy");
      expect(latest().spacing).toBe("roomy");
    });
  });
});
