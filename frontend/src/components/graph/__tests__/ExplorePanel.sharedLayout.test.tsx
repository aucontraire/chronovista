/**
 * Toggling the shared control while the previous data is still showing (Feature 127, FR-017): the
 * fresh two-seed layout runs on the shared nodes, and nothing from the full view is remembered
 * under the shared key. Real ExplorePanel and ConnectionGraph over the fake Cytoscape.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

import { ExplorePanel } from "../ExplorePanel";
import { clearSavedLayouts, getSavedLayout } from "../graphLayoutCache";
import { fake } from "./fakeCytoscape";
import { A_ID, B_ID, PANEL_STATE, fixtureSubgraph, sharedSubgraphFixture } from "./fixtures";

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

const result = (overrides: Record<string, unknown>) => ({
  subgraph: undefined,
  isLoading: false,
  isPlaceholderData: false,
  failure: null,
  refetch: vi.fn(),
  ...overrides,
});
const panel = (shared: boolean) => (
  <ExplorePanel {...PANEL_STATE} shared={shared} proximityOn={false} onProximityOnChange={vi.fn()} onProximityChange={vi.fn()} seeds={[A_ID, B_ID]} />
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
