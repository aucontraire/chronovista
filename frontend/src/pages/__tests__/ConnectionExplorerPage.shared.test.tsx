/**
 * ConnectionExplorerPage — the shared-partners view and the visible layers in the address
 * (Feature 127, FR-008, FR-008a). The panel is stubbed; assertions read what it is given and the
 * address the page writes.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import {
  MemoryRouter,
  RouterProvider,
  ScrollRestoration,
  createMemoryRouter,
  useLocation,
} from "react-router-dom";

import type { EdgeLayer } from "../../api/graph";
import { ConnectionExplorerPage } from "../ConnectionExplorerPage";
import { A_ID, B_ID } from "../../components/graph/__tests__/fixtures";

const connectionMock = vi.fn();
vi.mock("../../hooks/useConnection", () => ({
  useConnection: (...args: unknown[]) => connectionMock(...args),
  useGraphHealth: () => ({
    health: { status: "complete", servable: true, loaded_at: null, declared_layers: [] },
    isLoading: false,
  }),
  useGraphPresence: () => ({ present: new Set<string>(), isLoading: false }),
}));
vi.mock("../../hooks/useEntitySearch", () => ({
  useEntitySearch: () => ({ entities: [], isLoading: false, isFetched: false, isError: false, isBelowMinChars: true }),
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
}
const panelProps = vi.fn();
vi.mock("../../components/graph/ExplorePanel", () => ({
  ExplorePanel: (props: PanelProps) => {
    panelProps(props);
    return (
      <div>
        <button type="button" onClick={() => props.onSharedChange(!props.shared)}>
          toggle shared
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
  return <output data-testid="search">{search}</output>;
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
});
