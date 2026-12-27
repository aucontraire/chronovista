/**
 * ExplorePanel — the shared view for keyboard and assistive technology (Feature 127, US5).
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ExplorePanel } from "../ExplorePanel";
import { A_ID, B_ID, PANEL_STATE, sharedPartnerFixture, sharedSubgraphFixture } from "./fixtures";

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
const listHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => listHook(...args),
}));
vi.mock("../ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../ConnectionGraph")>()),
  ConnectionGraph: () => <div data-testid="connection-graph" />,
}));

const result = (overrides: Record<string, unknown> = {}) => ({
  subgraph: undefined,
  isLoading: false,
  isPlaceholderData: false,
  failure: null,
  refetch: vi.fn(),
  ...overrides,
});
const panel = (shared = true) => (
  <ExplorePanel
    {...PANEL_STATE}
    shared={shared}
    proximityOn={false}
    onProximityOnChange={vi.fn()}
    onProximityChange={vi.fn()}
    seeds={[A_ID, B_ID]}
    onShowEvidence={vi.fn()}
  />
);
const region = () => screen.getByTestId("count-announcement");

describe("shared view accessibility", () => {
  beforeEach(() => {
    hookMock.mockReset();
    listHook.mockReset();
  });

  it("has a toggle that Tab reaches and Space operates, its state exposed as checked", async () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1) }));
    const onSharedChange = vi.fn();
    const user = userEvent.setup();
    render(<ExplorePanel {...PANEL_STATE} onSharedChange={onSharedChange} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} />);
    const box = screen.getByRole("checkbox", { name: "Only partners shared by both seeds" });
    for (let i = 0; i < 12 && document.activeElement !== box; i++) await user.tab();
    expect(box).toHaveFocus();
    await user.keyboard(" ");
    expect(onSharedChange).toHaveBeenCalledWith(true);
  });

  it("keeps one persistent status region, silent until the first answer, then announcing the count", () => {
    hookMock.mockReturnValue(result({ isLoading: true }));
    const { rerender } = render(panel());
    expect(region()).toHaveAttribute("role", "status");
    expect(region()).toBeEmptyDOMElement();
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    rerender(panel());
    expect(region()).toHaveTextContent("2 partners shared by both");
    expect(screen.getAllByTestId("count-announcement")).toHaveLength(1);
  });

  it("gives the count region no accessible name, so only its content is spoken", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    render(panel());
    expect(region()).toHaveAttribute("role", "status");
    expect(region()).not.toHaveAttribute("aria-label");
    expect(region()).not.toHaveAttribute("aria-labelledby");
  });

  it("does not announce again on a re-render with the same answer, but does when it changes", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    const { rerender } = render(panel());
    const node = region();
    expect(node).toHaveTextContent("2 partners shared by both");
    // A fresh object with the same content: the region's text node is left alone.
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    const before = node.firstChild;
    rerender(panel());
    expect(region()).toBe(node);
    expect(region().firstChild).toBe(before);
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3, 90) }));
    rerender(panel());
    expect(region()).toHaveTextContent("Showing 3 of 90 partners shared by both");
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(0, 0) }));
    rerender(panel());
    expect(region()).toHaveTextContent("No partners shared by both under the current settings");
    hookMock.mockReturnValue(result({ failure: { kind: "error" } }));
    rerender(panel());
    expect(region()).toHaveTextContent("Shared partners unavailable.");
  });

  it("labels the list's buttons and each seed's cell", () => {
    const g = sharedSubgraphFixture(1, 40);
    hookMock.mockReturnValue(result({ subgraph: g }));
    listHook.mockReturnValue({
      page: { summary: g.shared, items: [sharedPartnerFixture(7)], limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(panel());
    fireEvent.click(screen.getByRole("button", { name: /See all 40/ }));
    const list = screen.getByRole("region", { name: "Shared partners" });
    for (const name of ["Previous page", "Next page"]) {
      expect(within(list).getByRole("button", { name })).toBeInTheDocument();
    }
    expect(within(list).getByRole("button", { name: /^Add to graph Partner 7/ })).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: /^Show evidence for Entity B and Partner 7/ })).toBeInTheDocument();
    expect(within(list).getByRole("group", { name: "Connection to Entity A" })).toBeInTheDocument();
    expect(within(list).getByRole("group", { name: "Connection to Entity B" })).toBeInTheDocument();
    fireEvent.click(within(list).getByRole("button", { name: /^Add to graph/ }));
    expect(within(list).getByRole("button", { name: /^Remove Partner 7/ })).toBeInTheDocument();
  });

  it("announces a failure exactly once: the visible block is not an alert", () => {
    hookMock.mockReturnValue(result({ failure: { kind: "error" } }));
    render(panel());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(region()).toHaveTextContent("Shared partners unavailable.");
    expect(screen.getByText(/Shared partners unavailable\./, { selector: "p:not(.sr-only)" })).toBeInTheDocument();
  });

  it("stays silent for a loading-only change", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
    const { rerender } = render(panel());
    const before = region().firstChild;
    expect(region()).toHaveTextContent("2 partners shared by both");
    hookMock.mockReturnValue(result({ isLoading: true }));
    rerender(panel());
    expect(region()).toHaveTextContent("2 partners shared by both");
    expect(region().firstChild).toBe(before);
  });

  it("gives See all and Retry the shared focus ring", () => {
    hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(1, 3) }));
    const { rerender } = render(panel());
    expect(screen.getByRole("button", { name: /See all 3/ }).className).toContain("focus:ring-2");
    hookMock.mockReturnValue(result({ failure: { kind: "error" } }));
    rerender(panel());
    expect(screen.getByRole("button", { name: "Retry" }).className).toContain("focus:ring-2");
  });

  it("moves focus to the list's heading when See all opens it, and describes the list by the order sentence", () => {
    const g = sharedSubgraphFixture(1, 3);
    hookMock.mockReturnValue(result({ subgraph: g }));
    listHook.mockReturnValue({
      page: { summary: g.shared, items: [sharedPartnerFixture(7)], limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(panel());
    fireEvent.click(screen.getByRole("button", { name: /See all 3/ }));
    expect(screen.getByRole("heading", { name: "Shared partners" })).toHaveFocus();
    expect(screen.getByRole("list", { name: "Partners shared by both seeds" })).toHaveAccessibleDescription(
      "Ordered by the weaker of the two transcript connections, then by relationship kind.",
    );
  });
});
