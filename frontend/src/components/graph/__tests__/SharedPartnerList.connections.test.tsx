import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";

import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { GraphEdge, SharedPartner } from "../../../api/graph";
import { SharedPartnerList } from "../SharedPartnerList";
import { A_ID, B_ID, node, proximityEdgeFixture, sharedPartnerFixture } from "./fixtures";

const sharedHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => sharedHook(...args),
}));

function show(items: SharedPartner[]) {
  sharedHook.mockReturnValue({
    page: {
      summary: { seeds: [A_ID, B_ID], total: items.length, shown: items.length, layers: [], unavailable_layers: [], proximity: [] },
      items,
      limit: 25,
      offset: 0,
    },
    isLoading: false,
    isPlaceholderData: false,
    isError: false,
    refetch: vi.fn(),
  });
}

function renderList(seeds: [string, string] = [A_ID, B_ID], names: [string, string] = ["Seed A", "Seed B"]) {
  const onShowEvidence = vi.fn();
  render(
    <SharedPartnerList
      seeds={seeds}
      seedNames={names}
      edgeTypes={["verified", "proximity"]}
      maxCategorySize={500}
      settings={DEFAULT_PROXIMITY_REQUEST}
      first={undefined}
      addedKeys={new Set()}
      isDrawn={() => false}
      isOutside={() => false}
      onAdd={vi.fn()}
      onRemove={vi.fn()}
      onShowEvidence={onShowEvidence}
      onClose={vi.fn()}
    />,
  );
  return { onShowEvidence };
}

const edge = (layer: GraphEdge["layer"], edgeType: string, key: string, seedKey: string): GraphEdge => ({
  source_key: seedKey,
  target_key: key,
  edge_type: edgeType,
  layer,
  forward: true,
  specificity: null,
});

describe("SharedPartnerList connections", () => {
  beforeEach(() => {
    sharedHook.mockReset();
  });

  it("gives each seed its own cell, named for the seed, in seed order", () => {
    show([sharedPartnerFixture(0)]);
    renderList();
    const row = screen.getByTestId("shared-partner-row");
    const cells = within(row).getAllByRole("group");
    expect(cells.map((c) => c.getAttribute("aria-label"))).toEqual(["Connection to Seed A", "Connection to Seed B"]);
    expect(cells[0]).toHaveTextContent("member of");
    expect(cells[1]).toHaveTextContent("5 videos · closest 4 s");
  });

  it("follows the address's seed order, not the response's to_a / to_b", () => {
    // to_a belongs to seed A in the response, but the address lists seed B first.
    show([sharedPartnerFixture(0)]);
    renderList([B_ID, A_ID], ["Seed B", "Seed A"]);
    const cells = within(screen.getByTestId("shared-partner-row")).getAllByRole("group");
    expect(cells.map((c) => c.getAttribute("aria-label"))).toEqual(["Connection to Seed B", "Connection to Seed A"]);
    expect(cells[0]).toHaveTextContent("5 videos");
    expect(cells[1]).toHaveTextContent("member of");
  });

  it("shows a transcript cell with the count, gap, a review badge and Show evidence for that pair", () => {
    show([
      sharedPartnerFixture(0, {
        to_a: { seed_entity_id: A_ID, edges: [proximityEdgeFixture("key-a", "key-p0", { video_count: 1, closest_gap_seconds: 7.6, verdict: "coincidence" })] },
      }),
    ]);
    const { onShowEvidence } = renderList();
    const cell = within(screen.getByTestId("shared-partner-row")).getByRole("group", { name: "Connection to Seed A" });
    expect(cell).toHaveTextContent("1 video · closest 8 s");
    expect(cell).toHaveTextContent("reviewed: coincidence");
    fireEvent.click(within(cell).getByRole("button", { name: /Show evidence/ }));
    expect(onShowEvidence).toHaveBeenCalledWith(A_ID, "partner-0");
  });

  it("puts a badge on each side when both are reviewed", () => {
    show([
      sharedPartnerFixture(0, {
        to_a: { seed_entity_id: A_ID, edges: [proximityEdgeFixture("key-a", "key-p0", { verdict: "co_cast" })] },
        to_b: { seed_entity_id: B_ID, edges: [proximityEdgeFixture("key-b", "key-p0", { verdict: "coincidence" })] },
      }),
    ]);
    renderList();
    const cells = within(screen.getByTestId("shared-partner-row")).getAllByRole("group");
    expect(cells[0]).toHaveTextContent("reviewed: ");
    expect(cells[1]).toHaveTextContent("reviewed: ");
  });

  it("names the relationship for a verified edge, and the layer for category and co-occurrence", () => {
    show([
      sharedPartnerFixture(0, {
        to_a: { seed_entity_id: A_ID, edges: [edge("verified", "MEMBER_OF", "key-p0", "key-a")] },
        to_b: { seed_entity_id: B_ID, edges: [edge("category", "IN_CATEGORY", "key-p0", "key-b")] },
      }),
      sharedPartnerFixture(1, {
        to_a: { seed_entity_id: A_ID, edges: [edge("co_occurrence", "CO_OCCURS_TAGS", "key-p1", "key-a")] },
        to_b: { seed_entity_id: B_ID, edges: [edge("verified", "EMPLOYED_BY", "key-p1", "key-b")] },
      }),
    ]);
    renderList();
    const [first, second] = screen.getAllByTestId("shared-partner-row");
    const a0 = within(first!).getAllByRole("group");
    expect(a0[0]).toHaveTextContent("member of");
    expect(a0[1]).toHaveTextContent("Shared category");
    const a1 = within(second!).getAllByRole("group");
    expect(a1[0]).toHaveTextContent("Co-occurrence (titles, descriptions, tags, manual)");
    expect(a1[1]).toHaveTextContent("employed by");
    // No evidence control without a transcript edge.
    expect(within(first!).queryByRole("button", { name: /Show evidence/ })).not.toBeInTheDocument();
  });

  it("names the type: the entity's type, 'Category' and 'Wikidata item'", () => {
    show([
      sharedPartnerFixture(0),
      sharedPartnerFixture(1, { node: node({ name: "Shared Category", label: "Category", is_bridge: true }) }),
      sharedPartnerFixture(2, { node: node({ name: "Reference Item", label: "WikidataItem", is_bridge: true }) }),
    ]);
    renderList();
    const types = screen.getAllByTestId("shared-partner-type").map((t) => t.textContent);
    expect(types).toEqual(["Person", "Category", "Wikidata item"]);
  });

  it("stacks the two cells below 640 px", () => {
    show([sharedPartnerFixture(0)]);
    renderList();
    const grid = within(screen.getByTestId("shared-partner-row")).getAllByRole("group")[0]!.parentElement!;
    expect(grid.className).toContain("grid-cols-1");
    expect(grid.className).toContain("sm:grid-cols-2");
  });
});
