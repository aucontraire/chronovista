/**
 * SharedPartnerList — constitution-review findings (Feature 127): focus, keyboard, empty cells,
 * one persistent status region, and no evidence control without entity ids.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { SharedPartner, SharedPartnerPage } from "../../../api/graph";
import { SharedPartnerList } from "../SharedPartnerList";
import { A_ID, B_ID, node, sharedPartnerFixture } from "./fixtures";

const sharedHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => sharedHook(...args),
}));

function pageOf(total: number, offset: number): SharedPartnerPage {
  const items = Array.from({ length: Math.max(0, Math.min(25, total - offset)) }, (_, k) => sharedPartnerFixture(offset + k));
  return { summary: { seeds: [A_ID, B_ID], total, shown: total, layers: [], unavailable_layers: [], proximity: [] }, items, limit: 25, offset };
}
function serve(total: number) {
  sharedHook.mockImplementation(({ offset = 0 }: { offset?: number }) => ({
    page: pageOf(total, offset),
    isLoading: false,
    isPlaceholderData: false,
    isError: false,
    refetch: vi.fn(),
  }));
}
function showRows(items: SharedPartner[]) {
  sharedHook.mockReturnValue({
    page: { summary: { seeds: [A_ID, B_ID], total: items.length, shown: items.length, layers: [], unavailable_layers: [], proximity: [] }, items, limit: 25, offset: 0 },
    isLoading: false,
    isPlaceholderData: false,
    isError: false,
    refetch: vi.fn(),
  });
}
function props(overrides: Partial<React.ComponentProps<typeof SharedPartnerList>> = {}): React.ComponentProps<typeof SharedPartnerList> {
  return {
    seeds: [A_ID, B_ID],
    seedNames: ["Seed A", "Seed B"],
    edgeTypes: ["verified", "proximity"],
    maxCategorySize: 500,
    settings: DEFAULT_PROXIMITY_REQUEST,
    first: undefined,
    addedKeys: new Set<string>(),
    isDrawn: () => false,
    isOutside: () => false,
    onAdd: vi.fn(),
    onRemove: vi.fn(),
    onShowEvidence: vi.fn(),
    onClose: vi.fn(),
    ...overrides,
  };
}

describe("SharedPartnerList review fixes", () => {
  beforeEach(() => {
    sharedHook.mockReset();
  });

  it("offers no Show evidence for a partner without an entity id, even with a transcript edge", () => {
    showRows([sharedPartnerFixture(0, { node: node({ name: "A Category", label: "Category", is_bridge: true }) })]);
    render(<SharedPartnerList {...props()} />);
    expect(screen.queryByRole("button", { name: /Show evidence/ })).not.toBeInTheDocument();
  });

  it("says so in a seed's cell when it has no edge to show", () => {
    showRows([sharedPartnerFixture(0, { to_b: { seed_entity_id: B_ID, edges: [] } })]);
    render(<SharedPartnerList {...props()} />);
    const cell = screen.getByRole("group", { name: "Connection to Seed B" });
    expect(cell).toHaveTextContent("No direct connection shown");
    expect(screen.getByRole("group", { name: "Connection to Seed A" })).not.toHaveTextContent("No direct connection shown");
  });

  it("changes the one status region's text for the empty list, instead of inserting a new region", () => {
    sharedHook.mockReturnValue({ page: pageOf(1, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    const { rerender } = render(<SharedPartnerList {...props()} />);
    const region = screen.getByTestId("shared-list-status");
    expect(region).toBeEmptyDOMElement();
    sharedHook.mockReturnValue({ page: pageOf(0, 0), isLoading: false, isPlaceholderData: false, isError: false, refetch: vi.fn() });
    rerender(<SharedPartnerList {...props()} />);
    expect(screen.getByTestId("shared-list-status")).toBe(region);
    expect(region).toHaveTextContent("No partners shared by both.");
    expect(screen.getAllByRole("status")).toHaveLength(1);
  });

  it("names the list without an order claim and points to the order sentence", () => {
    serve(2);
    render(
      <>
        <p id="the-order">Ordered by the weaker of the two transcript connections.</p>
        <SharedPartnerList {...props({ describedBy: "the-order" })} />
      </>,
    );
    const list = screen.getByRole("list", { name: "Partners shared by both seeds" });
    expect(list).toHaveAccessibleDescription("Ordered by the weaker of the two transcript connections.");
  });

  it("moves focus to the partner's name after Remove, which may leave no button behind", async () => {
    const user = userEvent.setup();
    showRows([sharedPartnerFixture(0)]);
    let drawn = true;
    const onRemove = vi.fn(() => {
      drawn = true;
    });
    const p = props({ addedKeys: new Set(["key-p0"]), isDrawn: () => drawn, onRemove });
    const { rerender } = render(<SharedPartnerList {...p} />);
    const remove = screen.getByRole("button", { name: /^Remove/ });
    remove.focus();
    await user.keyboard("{Enter}");
    rerender(<SharedPartnerList {...p} addedKeys={new Set()} />);
    expect(screen.getByText("In graph")).toBeInTheDocument();
    expect(document.activeElement).toBe(screen.getByText("Partner 0"));
  });

  it("keeps focus on Next and Previous across page changes, and on the last page", async () => {
    const user = userEvent.setup();
    serve(60);
    render(<SharedPartnerList {...props()} />);
    const next = screen.getByRole("button", { name: "Next page" });
    next.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByText("26–50 of 60")).toBeInTheDocument();
    expect(next).toHaveFocus();
    await user.keyboard(" ");
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();
    expect(next).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByText("51–60 of 60")).toBeInTheDocument();
    const previous = screen.getByRole("button", { name: "Previous page" });
    previous.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByText("26–50 of 60")).toBeInTheDocument();
    expect(previous).toHaveFocus();
  });

  it("operates Add, Remove and Show evidence from the keyboard (Enter and Space)", async () => {
    const user = userEvent.setup();
    showRows([sharedPartnerFixture(0), sharedPartnerFixture(1)]);
    const p = props({ addedKeys: new Set(["key-p1"]) });
    render(<SharedPartnerList {...p} />);
    const rows = screen.getAllByTestId("shared-partner-row");
    const add = within(rows[0]!).getByRole("button", { name: /^Add to graph/ });
    add.focus();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    expect(p.onAdd).toHaveBeenCalledTimes(2);
    const remove = within(rows[1]!).getByRole("button", { name: /^Remove/ });
    remove.focus();
    await user.keyboard(" ");
    expect(p.onRemove).toHaveBeenCalledTimes(1);
    const evidence = within(rows[0]!).getByRole("button", { name: /Show evidence/ });
    evidence.focus();
    await user.keyboard("{Enter}");
    expect(p.onShowEvidence).toHaveBeenCalledWith(B_ID, "partner-0");
  });
});
