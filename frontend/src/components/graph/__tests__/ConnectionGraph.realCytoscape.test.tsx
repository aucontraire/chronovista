/**
 * The Force <-> Band round trip against the REAL cytoscape and fCoSE (headless), not the fake: the
 * fake can only say what the component asked for, this says what ended up on the canvas. Reduced
 * motion keeps every layout instant.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";
import type { Core } from "cytoscape";

import { ConnectionGraph, bandPositions } from "../ConnectionGraph";
import { buildSubgraphModel } from "../connectionModel";
import { clearSavedLayouts } from "../graphLayoutCache";
import { A_ID, B_ID, sharedSubgraphFixture } from "./fixtures";

const holder: { cy: Core | null; layouts: string[]; stops: number } = { cy: null, layouts: [], stops: 0 };
vi.mock("cytoscape", async () => {
  const real = (await vi.importActual<{ default: typeof import("cytoscape") }>("cytoscape")).default;
  const headless = ((opts: Record<string, unknown>) => {
    const { container: _container, ...rest } = opts;
    const cy = real({ ...rest, headless: true, styleEnabled: true } as never);
    (cy as unknown as { resize: () => void }).resize = () => undefined;
    cy.on("layoutstart", (e: unknown) => {
      holder.layouts.push(String((e as { layout: { options: { name: string } } }).layout.options.name));
    });
    cy.on("layoutstop", () => void holder.stops++);
    holder.cy = cy;
    return cy;
  }) as unknown as typeof real;
  (headless as unknown as { use: typeof real.use }).use = real.use.bind(real);
  return { default: headless };
});

type Positions = Record<string, { x: number; y: number }>;
const base = { tableId: "t", summary: "s", updateMode: "incremental" as const, sharedView: true };
const order = ["key-p0", "key-p1", "key-p2"];
const model = buildSubgraphModel(sharedSubgraphFixture(3));
const props = (layout: "force" | "band", seeds: [string, string] = [A_ID, B_ID]) => ({
  ...base,
  seedOrder: seeds,
  bandOrder: order,
  layout,
  layoutKey: `${seeds[0] === A_ID ? "k|shared" : "k2|shared"}${layout === "band" ? "|band" : ""}`,
});
const onCanvas = (): Positions => Object.fromEntries(holder.cy!.nodes().map((n) => [n.id(), { ...n.position() }]));
const expected = (seeds: [string, string]): Positions => Object.fromEntries(bandPositions(model, seeds, order));
const sameAs = (a: Positions, b: Positions) =>
  Object.keys(b).every((k) => Math.abs(a[k]!.x - b[k]!.x) < 0.5 && Math.abs(a[k]!.y - b[k]!.y) < 0.5);
const laid = (n: number) => waitFor(() => expect(holder.layouts.length).toBeGreaterThanOrEqual(n));

describe("Force and Band on the real canvas", () => {
  beforeEach(() => {
    clearSavedLayouts();
    holder.layouts.length = 0;
    holder.stops = 0;
    vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("draws the band, brings Force back as it was, keeps a drag in Band, and mirrors a seed swap", async () => {
    const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
    await laid(1);
    await waitFor(() => expect(holder.cy!.nodes().length).toBe(5));
    await waitFor(() => expect(holder.stops).toBeGreaterThanOrEqual(1));
    const force = onCanvas();

    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await laid(2);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-a", "key-b"]))).toBe(true));

    holder.cy!.getElementById("key-p1").position({ x: 999, y: 777 });
    rerender(<ConnectionGraph model={model} {...props("force")} />);
    // Back in Force the picture is a cache restore of what was left, not a new fCoSE run.
    await waitFor(() => expect(sameAs(onCanvas(), force)).toBe(true));

    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await waitFor(() => expect(onCanvas()["key-p1"]).toEqual({ x: 999, y: 777 }));

    rerender(<ConnectionGraph model={model} {...props("band", [B_ID, A_ID])} />);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-b", "key-a"]))).toBe(true));
    expect(onCanvas()["key-b"]!.x).toBeLessThan(onCanvas()["key-a"]!.x);
  });

  it("switching in the middle of a Force layout still ends on the band", async () => {
    const { rerender } = render(<ConnectionGraph model={model} {...props("force")} />);
    await laid(1);
    rerender(<ConnectionGraph model={model} {...props("band")} />);
    await waitFor(() => expect(sameAs(onCanvas(), expected(["key-a", "key-b"]))).toBe(true));
  });
});
