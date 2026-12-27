/**
 * Accessibility check (axe) of the open shared-partners list and the panel's shared notices
 * (Feature 127). `color-contrast` and `region` are off: jsdom cannot evaluate them meaningfully.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { axe } from "jest-axe";

import { ExplorePanel } from "../ExplorePanel";
import { SharedPartnerList } from "../SharedPartnerList";
import { DEFAULT_PROXIMITY_REQUEST } from "../../../api/graph";
import type { SharedPartner } from "../../../api/graph";
import { A_ID, B_ID, PANEL_STATE, node, proximityEdgeFixture, sharedPartnerFixture, sharedSubgraphFixture } from "./fixtures";

const sharedHook = vi.fn();
vi.mock("../../../hooks/useSharedPartners", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../../hooks/useSharedPartners")>()),
  useSharedPartners: (...args: unknown[]) => sharedHook(...args),
}));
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
vi.mock("../ConnectionGraph", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../ConnectionGraph")>()),
  ConnectionGraph: () => <div data-testid="connection-graph" />,
}));

const rules = { rules: { "color-contrast": { enabled: false }, region: { enabled: false } } };

function rows(): SharedPartner[] {
  return [
    sharedPartnerFixture(0),
    sharedPartnerFixture(1, { node: node({ name: "A Category", label: "Category", is_bridge: true }) }),
    sharedPartnerFixture(2, {
      to_a: { seed_entity_id: A_ID, edges: [proximityEdgeFixture("key-a", "key-p2", { verdict: "coincidence", updating: true })] },
    }),
  ];
}

describe("shared view axe", () => {
  beforeEach(() => {
    sharedHook.mockReset();
    hookMock.mockReset();
  });

  it("the open list has no violations", async () => {
    const items = rows();
    sharedHook.mockReturnValue({
      page: { summary: { seeds: [A_ID, B_ID], total: 3, shown: 3, layers: [], unavailable_layers: [], proximity: [] }, items, limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    const { container } = render(
      <SharedPartnerList
        seeds={[A_ID, B_ID]}
        seedNames={["Seed A", "Seed B"]}
        edgeTypes={["verified", "proximity"]}
        maxCategorySize={500}
        settings={DEFAULT_PROXIMITY_REQUEST}
        first={undefined}
        addedKeys={new Set(["key-p2"])}
        isDrawn={(row) => row.node_key === "key-p1"}
        isOutside={(row) => row.node_key === "key-p2"}
        onAdd={vi.fn()}
        onRemove={vi.fn()}
        onShowEvidence={vi.fn()}
        onClose={vi.fn()}
      />,
    );
    expect(screen.getByText("outside current settings")).toBeInTheDocument();
    expect(await axe(container, rules)).toHaveNoViolations();
  });

  it("the panel's shared notices, control and open list have no violations", async () => {
    const g = sharedSubgraphFixture(2, 40, { unavailable_layers: ["verified"] });
    hookMock.mockReturnValue({ subgraph: g, isLoading: false, isPlaceholderData: false, failure: null, refetch: vi.fn() });
    sharedHook.mockReturnValue({
      page: { summary: g.shared, items: rows(), limit: 25, offset: 0 },
      isLoading: false,
      isPlaceholderData: false,
      isError: false,
      refetch: vi.fn(),
    });
    const { container } = render(
      <ExplorePanel {...PANEL_STATE} shared proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} onShowEvidence={vi.fn()} />,
    );
    expect(await axe(container, rules)).toHaveNoViolations();
    fireEvent.click(screen.getByRole("button", { name: /See all 40/ }));
    expect(await axe(container, rules)).toHaveNoViolations();
  });

  it("is not vacuous: a button with no name is reported", async () => {
    const { container } = render(<button type="button" />);
    await expect(axe(container, rules).then((r) => expect(r).toHaveNoViolations())).rejects.toThrow();
  });
});
