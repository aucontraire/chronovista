/**
 * ExplorePanel — the shared view for keyboard and assistive technology (Feature 127, US5).
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { axe } from "jest-axe";

import { ExplorePanel } from "../ExplorePanel";
import { StatefulPanel } from "./StatefulPanel";
import { A_ID, B_ID, PANEL_STATE, fixtureSubgraph, sharedPartnerFixture, sharedSubgraphFixture } from "./fixtures";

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
const graphProps: Record<string, unknown>[] = [];
vi.mock("../ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../ConnectionGraph")>()),
  ConnectionGraph: (props: Record<string, unknown>) => {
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

  describe("the Layout menu (Feature 128)", () => {
    const withLayout = (layout: "force" | "band", onLayoutChange = vi.fn(), shared = true) => (
      <ExplorePanel
        {...PANEL_STATE}
        shared={shared}
        layout={layout}
        onLayoutChange={onLayoutChange}
        proximityOn={false}
        onProximityOnChange={vi.fn()}
        onProximityChange={vi.fn()}
        seeds={[A_ID, B_ID]}
        onShowEvidence={vi.fn()}
      />
    );
    const select = () => screen.getByRole("combobox", { name: "Layout" }) as HTMLSelectElement;
    const liveText = () =>
      [...document.querySelectorAll('[role="status"], [aria-live]')].map((n) => n.textContent);
    beforeEach(() => {
      graphProps.length = 0;
    });

    it("is named Layout, exposes its value, is reached by Tab and changed from the keyboard", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const onLayoutChange = vi.fn();
      const user = userEvent.setup();
      render(withLayout("force", onLayoutChange));
      expect(select()).toHaveDisplayValue("Force");
      for (let i = 0; i < 15 && document.activeElement !== select(); i++) await user.tab();
      expect(select()).toHaveFocus();
      await user.selectOptions(select(), "band");
      expect(onLayoutChange).toHaveBeenCalledWith("band");
    });

    const stateful = () => (
      <StatefulPanel initialShared proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} onShowEvidence={vi.fn()} />
    );

    it("says nothing in any live region when the layout is chosen from the select", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const user = userEvent.setup();
      render(stateful());
      const before = liveText();
      expect(before.some((t) => t?.includes("2 partners shared by both"))).toBe(true);
      await user.selectOptions(select(), "band");
      expect(select()).toHaveDisplayValue("Band");
      expect(liveText()).toEqual(before);
    });

    it("asks for nothing when the layout is chosen from the select", async () => {
      const refetch = vi.fn();
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2), refetch }));
      const listRefetch = vi.fn();
      listHook.mockReturnValue({ page: undefined, isLoading: true, isPlaceholderData: false, isError: false, refetch: listRefetch });
      const user = userEvent.setup();
      render(stateful());
      const request = JSON.stringify(hookMock.mock.calls.at(-1));
      const calls = hookMock.mock.calls.length;
      await user.selectOptions(select(), "band");
      expect(select()).toHaveDisplayValue("Band");
      expect(refetch).not.toHaveBeenCalled();
      expect(listRefetch).not.toHaveBeenCalled();
      // Every query call after the change carries the arguments it had before it.
      for (const call of hookMock.mock.calls.slice(calls - 1)) expect(JSON.stringify(call)).toBe(request);
    });

    it("can be changed while placeholder data shows, and applies once the shared data settles", async () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3), isPlaceholderData: true }));
      const user = userEvent.setup();
      const { rerender } = render(stateful());
      expect(select()).toBeEnabled();
      await user.selectOptions(select(), "band");
      expect(select()).toHaveDisplayValue("Band");
      expect(graphProps.at(-1)!["layout"]).toBe("force");
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      rerender(stateful());
      expect(select()).toHaveDisplayValue("Band");
      expect(graphProps.at(-1)!["layout"]).toBe("band");
    });

    it("is the next stop after the shared toggle, below it and its help text", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const user = userEvent.setup();
      render(stateful());
      const box = screen.getByRole("checkbox", { name: "Only partners shared by both seeds" });
      box.focus();
      await user.tab();
      expect(select()).toHaveFocus();
      const help = document.getElementById("shared-help")!;
      expect(box.compareDocumentPosition(help) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(help.compareDocumentPosition(select()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it("describes the select, and describes the graph as columns only when Band is applied", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const { rerender } = render(withLayout("force"));
      expect(select()).toHaveAccessibleDescription("Band lines the shared partners up in columns, in the order of the list.");
      const force = String(graphProps.at(-1)!["summary"]);
      expect(force).not.toContain("Arranged in columns");
      const live = liveText();
      rerender(withLayout("band"));
      const band = String(graphProps.at(-1)!["summary"]);
      expect(band).toBe(`${force} Arranged in columns, in the order of the Shared partners list.`);
      expect(liveText()).toEqual(live);
      // Band asked for but the data on screen is not the shared view: still the Force wording.
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3), isPlaceholderData: true }));
      rerender(withLayout("band"));
      expect(String(graphProps.at(-1)!["summary"])).not.toContain("Arranged in columns");
    });

    it("gives the select a generated id, not a fixed one", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      render(withLayout("force"));
      expect(select().id).not.toBe("explore-layout");
      expect(select().id).not.toBe("");
      expect(screen.getByText("Layout", { selector: "label" })).toHaveAttribute("for", select().id);
    });

    it("draws the select's border dark enough to see", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      render(withLayout("force"));
      expect(select().className).toContain("border-slate-500");
    });

    it("is in the maximized toolbar, with its value", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const user = userEvent.setup();
      render(withLayout("band"));
      await user.click(screen.getByRole("button", { name: "Maximize graph" }));
      const dialog = screen.getByRole("dialog", { name: /maximized/i });
      expect(within(dialog).getByRole("combobox", { name: "Layout" })).toHaveDisplayValue("Band");
    });

    it("has no axe violations with the menu in the shared view", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const { container } = render(withLayout("band"));
      expect(await axe(container, { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } })).toHaveNoViolations();
    });

    it("stacks the label above the select below 640 px, with the toggle's focus ring", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      render(withLayout("force"));
      const row = select().parentElement!;
      expect(row.className).toContain("flex-col");
      expect(row.className).toContain("sm:flex-row");
      expect(select().className).toContain("focus-visible:ring-2");
      expect(screen.getByText("Layout", { selector: "label" })).toHaveAttribute("for", select().id);
    });

    it("asks for nothing when the layout changes", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      listHook.mockReturnValue({ page: undefined, isLoading: true, isPlaceholderData: false, isError: false, refetch: vi.fn() });
      const { rerender } = render(withLayout("force"));
      const request = JSON.stringify(hookMock.mock.calls.at(-1));
      rerender(withLayout("band"));
      expect(JSON.stringify(hookMock.mock.calls.at(-1))).toBe(request);
    });

    it("applies a choice made while placeholder data shows once the shared data settles", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3), isPlaceholderData: true }));
      const { rerender } = render(withLayout("force"));
      rerender(withLayout("band"));
      expect(select()).toHaveDisplayValue("Band");
      expect(graphProps.at(-1)!["layout"]).toBe("force");
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      rerender(withLayout("band"));
      expect(graphProps.at(-1)!["layout"]).toBe("band");
      expect(graphProps.at(-1)!["bandOrder"]).toEqual(["key-p0", "key-p1"]);
    });

    it("keeps its value when the shared read fails, and lays the band out from the data after a retry", () => {
      const refetch = vi.fn();
      hookMock.mockReturnValue(result({ failure: { kind: "error" }, refetch }));
      const { rerender } = render(withLayout("band"));
      expect(screen.getByTestId("shared-unavailable")).toBeInTheDocument();
      expect(select()).toHaveDisplayValue("Band");
      expect(graphProps.at(-1)?.["layout"] ?? "force").toBe("force");
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(3) }));
      rerender(withLayout("band"));
      expect(select()).toHaveDisplayValue("Band");
      expect(graphProps.at(-1)!["layout"]).toBe("band");
      expect(graphProps.at(-1)!["bandOrder"]).toEqual(["key-p0", "key-p1", "key-p2"]);
    });
  });

  describe("the Spacing control (Feature 129)", () => {
    const HELP = "Spreads the graph out or pulls it together. Applies to the Force layout.";
    const select = () => screen.getByRole("combobox", { name: "Spacing" }) as HTMLSelectElement;
    const liveText = () =>
      [...document.querySelectorAll('[role="status"], [aria-live]')].map((n) => n.textContent);
    const one = (shared: boolean) => (
      <StatefulPanel
        initialShared={shared}
        proximityOn={false}
        onProximityOnChange={vi.fn()}
        onProximityChange={vi.fn()}
        seeds={shared ? [A_ID, B_ID] : [A_ID]}
        onShowEvidence={vi.fn()}
      />
    );

    it("is named Spacing and lists Compact, Normal, Roomy, Spacious in order, with Normal chosen", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3) }));
      render(one(false));
      const options = within(select()).getAllByRole("option") as HTMLOptionElement[];
      expect(options.map((o) => o.textContent)).toEqual(["Compact", "Normal", "Roomy", "Spacious"]);
      expect(options.map((o) => o.value)).toEqual(["compact", "normal", "roomy", "spacious"]);
      expect(select()).toHaveDisplayValue("Normal");
    });

    it("is described by the sentence, exactly", () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3) }));
      render(one(false));
      const id = select().getAttribute("aria-describedby")!;
      expect(id).toBeTruthy();
      expect(document.getElementById(id)!.textContent).toBe(HELP);
      expect(select()).toHaveAccessibleDescription(HELP);
    });

    it("is reached by Tab, changes by keyboard, keeps focus, and says nothing in a live region", async () => {
      hookMock.mockReturnValue(result({ subgraph: fixtureSubgraph(3) }));
      const onSpacingChange = vi.fn();
      const user = userEvent.setup();
      render(
        <ExplorePanel {...PANEL_STATE} onSpacingChange={onSpacingChange} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID]} />,
      );
      const before = liveText();
      for (let i = 0; i < 15 && document.activeElement !== select(); i++) await user.tab();
      expect(select()).toHaveFocus();
      // jsdom does not turn an arrow key into a change on a native select; selectOptions is the
      // same change event the browser fires for one, and focus is checked after it.
      await user.selectOptions(select(), "roomy");
      expect(onSpacingChange).toHaveBeenLastCalledWith("roomy");
      expect(select()).toHaveFocus();
      expect(liveText()).toEqual(before);
    });

    it("changes through the real select without moving focus or touching a live region (shared view)", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const user = userEvent.setup();
      render(one(true));
      const before = liveText();
      await user.selectOptions(select(), "spacious");
      expect(select()).toHaveDisplayValue("Spacious");
      expect(select()).toHaveFocus();
      expect(liveText()).toEqual(before);
    });

    it("is the next stop after the Layout select in the shared view", async () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      const user = userEvent.setup();
      render(one(true));
      screen.getByRole("combobox", { name: "Layout" }).focus();
      await user.tab();
      expect(select()).toHaveFocus();
    });

    it.each([
      ["the shared view", true],
      ["a one-seed view", false],
    ])("has no accessibility violations in %s", async (_name, shared) => {
      hookMock.mockReturnValue(result({ subgraph: shared ? sharedSubgraphFixture(2) : fixtureSubgraph(3) }));
      const { container } = render(one(shared));
      expect(select()).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();
    });

    it("gives the select a generated id, and its own description element", () => {
      hookMock.mockReturnValue(result({ subgraph: sharedSubgraphFixture(2) }));
      render(one(true));
      const layout = screen.getByRole("combobox", { name: "Layout" });
      expect(select().id).not.toBe(layout.id);
      expect(select().getAttribute("aria-describedby")).not.toBe(layout.getAttribute("aria-describedby"));
    });
  });
});

