/**
 * The Band arrangement (Feature 128): a pure placement of the shared partners in columns between the
 * two seeds, with every other drawn node outside the band. No Cytoscape.
 */

import { describe, expect, it } from "vitest";

import {
  BAND_COLUMN_PITCH,
  BAND_ROWS,
  BAND_ROW_PITCH,
  BAND_SEED_GAP,
  bandPositions,
} from "../ConnectionGraph";
import type { ConnectionModel, ModelEdge, ModelNode } from "../connectionModel";

const S1 = "seed-1";
const S2 = "seed-2";
const SEEDS = [S1, S2] as const;

const mk = (id: string): ModelNode => ({
  id,
  name: id,
  label: id,
  role: "entity",
  specificity: null,
  size: 32,
});
const link = (source: string, target: string, n = 0): ModelEdge => ({
  id: `${source}>${target}#${n}`,
  source,
  target,
  edgeType: "X",
  relationship: "x",
  kind: "shared_category",
  overlay: false,
});

function model(ids: string[], edges: ModelEdge[] = []): ConnectionModel {
  return {
    nodes: [S1, S2, ...ids].map(mk),
    edges,
    endpointAId: S1,
    endpointBId: S2,
  };
}
const names = (n: number, prefix = "m") =>
  Array.from({ length: n }, (_, i) => `${prefix}${String(i).padStart(3, "0")}`);
/** A model whose partners are all linked to both seeds. */
function shared(order: string[]): ConnectionModel {
  return model(order, order.flatMap((id) => [link(S1, id), link(id, S2)]));
}
const at = (m: Map<string, { x: number; y: number }>, id: string) => {
  const p = m.get(id);
  if (!p) throw new Error(`no position for ${id}`);
  return p;
};

describe("bandPositions", () => {
  it("has the documented constants and takes exactly three parameters", () => {
    expect([BAND_ROWS, BAND_COLUMN_PITCH, BAND_ROW_PITCH, BAND_SEED_GAP]).toEqual([12, 150, 96, 240]);
    expect(bandPositions.length).toBe(3);
  });

  it("puts the first seed on the left and the second on the right, 480 apart with no partners", () => {
    const p = bandPositions(model([]), SEEDS, []);
    expect(at(p, S1)).toEqual({ x: -240, y: 0 });
    expect(at(p, S2)).toEqual({ x: 240, y: 0 });
  });

  it("mirrors when the seed keys are swapped", () => {
    const order = names(5);
    const m = model(
      [...order, "l-only"],
      [...order.flatMap((id) => [link(S1, id), link(id, S2)]), link(S1, "l-only")],
    );
    const a = bandPositions(m, [S1, S2], order);
    const b = bandPositions(m, [S2, S1], order);
    expect(at(b, S2).x).toBe(at(a, S1).x);
    expect(at(b, S1).x).toBe(at(a, S2).x);
    // A node linked to seed one only is beyond seed one, or beyond seed two once the seeds swap.
    expect(at(a, "l-only").x).toBeLessThan(at(a, S1).x);
    expect(at(b, "l-only").x).toBeGreaterThan(at(b, S1).x);
    expect(at(b, "l-only").x).toBe(at(b, S1).x + 150);
    // Members depend on their index only, so swapping the seeds does not move them.
    for (const id of order) expect(at(b, id)).toEqual(at(a, id));
  });

  it("places members down a column, then across, in band order", () => {
    const order = names(14);
    const p = bandPositions(shared(order), SEEDS, order);
    // 14 members: two columns of 12 and 2.
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(p, "m001")).toEqual({ x: 0, y: 96 });
    expect(at(p, "m011")).toEqual({ x: 0, y: 11 * 96 });
    expect(at(p, "m012")).toEqual({ x: 150, y: 0 });
    expect(at(p, "m013")).toEqual({ x: 150, y: 96 });
  });

  it.each([
    [13, 2],
    [24, 2],
    [25, 3],
    [60, 5],
  ])("with %i members uses %i columns of at most 12", (n, columns) => {
    const order = names(n);
    const p = bandPositions(shared(order), SEEDS, order);
    const perColumn = new Map<number, number>();
    for (const id of order) perColumn.set(at(p, id).x, (perColumn.get(at(p, id).x) ?? 0) + 1);
    expect(perColumn.size).toBe(columns);
    for (const count of perColumn.values()) expect(count).toBeLessThanOrEqual(12);
    const xs = [...perColumn.keys()].sort((a, b) => a - b);
    xs.forEach((x, i) => expect(x).toBe(i * 150));
  });

  it("aligns a short last column with the top of the others", () => {
    const order = names(15);
    const p = bandPositions(shared(order), SEEDS, order);
    const last = ["m012", "m013", "m014"].map((id) => at(p, id).y);
    expect(last).toEqual([0, 96, 192]);
  });

  it("handles one member and none", () => {
    const one = bandPositions(shared(["m000"]), SEEDS, ["m000"]);
    expect(at(one, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(one, S1).x).toBe(-240);
    const none = bandPositions(shared([]), SEEDS, []);
    expect([...none.keys()].sort()).toEqual([S1, S2]);
  });

  it("puts the seeds beyond the band's width", () => {
    const order = names(30); // 3 columns, W = 300
    const p = bandPositions(shared(order), SEEDS, order);
    expect(at(p, S1)).toEqual({ x: -240, y: 5.5 * 96 });
    expect(at(p, S2)).toEqual({ x: 300 + 240, y: 5.5 * 96 });
  });

  it("keeps both seeds level with the middle of the first column", () => {
    for (const [n, middle] of [[1, 0], [2, 48], [5, 192], [12, 528], [13, 528], [40, 528]] as const) {
      const order = names(n);
      const p = bandPositions(shared(order), SEEDS, order);
      expect(at(p, S1).y).toBe(middle);
      expect(at(p, S2).y).toBe(middle);
    }
  });

  it("moves only the second seed when a column opens", () => {
    const base = bandPositions(shared(names(12)), SEEDS, names(12));
    const more = bandPositions(shared(names(13)), SEEDS, names(13));
    expect(at(more, S1)).toEqual(at(base, S1));
    expect(at(base, S2).x).toBe(240);
    expect(at(more, S2).x).toBe(150 + 240);
  });

  it("keeps every pair of nodes apart by the pitches", () => {
    const order = names(60);
    const p = bandPositions(shared(order), SEEDS, order);
    const pts = [...p.values()];
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        const a = pts[i]!;
        const b = pts[j]!;
        const dx = Math.abs(a.x - b.x);
        const dy = Math.abs(a.y - b.y);
        if (dx < 1e-9) expect(dy).toBeGreaterThanOrEqual(96 - 1e-9);
        else expect(dx).toBeGreaterThanOrEqual(150 - 1e-9);
      }
    }
  });

  it("is deterministic", () => {
    const order = names(20);
    const m = shared(order);
    expect(bandPositions(m, SEEDS, order)).toEqual(bandPositions(m, SEEDS, order));
  });

  it("gives a key that is not drawn no slot", () => {
    const order = ["m000", "ghost", "m001"];
    const p = bandPositions(shared(["m000", "m001"]), SEEDS, order);
    expect(p.has("ghost")).toBe(false);
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(p, "m001")).toEqual({ x: 0, y: 96 });
  });

  it("counts a repeated key once and ignores a seed key", () => {
    const order = ["m000", S1, "m000", S2, "m001"];
    const p = bandPositions(shared(["m000", "m001"]), SEEDS, order);
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(p, "m001")).toEqual({ x: 0, y: 96 });
    expect(at(p, S1).x).toBe(-240);
  });

  it("does not throw when a seed is not drawn", () => {
    const m: ConnectionModel = { ...model(["m000"]), nodes: [mk(S2), mk("m000")] };
    const p = bandPositions(m, SEEDS, ["m000"]);
    expect(p.has(S1)).toBe(false);
    expect(at(p, S2).x).toBe(240);
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
  });

  describe("outside the band", () => {
    const order = names(13); // 2 columns; the lowest node is row 12 of the first, y = 1056, so y0 = 1152
    const edges = [
      ...order.flatMap((id) => [link(S1, id), link(id, S2)]),
      link(S1, "l-b"), link("l-a", S1), link(S1, "l-a"), // one-sided left, a doubly linked
      link("r-b", S2), link(S2, "r-a"),
      link(S1, "both-b"), link("both-b", S2), link("both-a", S1), link(S2, "both-a"),
    ];
    const m = model([...order, "l-b", "l-a", "r-b", "r-a", "both-b", "both-a", "none-b", "none-a"], edges);
    const p = bandPositions(m, SEEDS, order);

    it("puts nodes linked to seed one only in columns beyond it, ordered by id", () => {
      const s1x = at(p, S1).x;
      expect(at(p, "l-a")).toEqual({ x: s1x - 150, y: 5.5 * 96 - 48 });
      expect(at(p, "l-b")).toEqual({ x: s1x - 150, y: 5.5 * 96 + 48 });
    });

    it("mirrors that beyond seed two", () => {
      const s2x = at(p, S2).x;
      expect(at(p, "r-a")).toEqual({ x: s2x + 150, y: 5.5 * 96 - 48 });
      expect(at(p, "r-b")).toEqual({ x: s2x + 150, y: 5.5 * 96 + 48 });
    });

    it("puts linked-to-both non-members and unlinked nodes in rows below, ordered by id", () => {
      const y0 = 11 * 96 + 96;
      const below = ["both-a", "both-b", "none-a", "none-b"];
      below.forEach((id) => expect(at(p, id).y).toBe(y0));
      const xs = below.map((id) => at(p, id).x);
      // Centred on the band's middle, x = 75 for two columns.
      expect(xs).toEqual([-150, 0, 150, 300]);
    });

    it("starts the below rows at 96 when there are no members, and wraps after 12", () => {
      const ids = names(13, "z");
      const q = bandPositions(model(ids), SEEDS, []);
      expect(at(q, "z000").y).toBe(96);
      expect(at(q, "z012")).toEqual({ x: 0, y: 192 });
      expect(at(q, "z000").x).toBe(-5.5 * 150);
    });

    it("compares ids as plain strings, not by locale", () => {
      const q = bandPositions(model(["b", "B", "a"]), SEEDS, []);
      // plain order: "B" < "a" < "b"
      expect(at(q, "B").x).toBeLessThan(at(q, "a").x);
      expect(at(q, "a").x).toBeLessThan(at(q, "b").x);
    });
  });

  it("gives a band order that is not id order its own order", () => {
    const order = names(14).reverse();
    const p = bandPositions(shared(order), SEEDS, order);
    expect(at(p, "m013")).toEqual({ x: 0, y: 0 });
    expect(at(p, "m002")).toEqual({ x: 0, y: 11 * 96 });
    expect(at(p, "m001")).toEqual({ x: 150, y: 0 });
    expect(at(p, "m000")).toEqual({ x: 150, y: 96 });
  });

  it("fills columns left to right, three or more", () => {
    const order = names(30);
    const p = bandPositions(shared(order), SEEDS, order);
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(p, "m012")).toEqual({ x: 150, y: 0 });
    expect(at(p, "m024")).toEqual({ x: 300, y: 0 });
    expect(at(p, "m029")).toEqual({ x: 300, y: 5 * 96 });
  });

  it("places the seeds beyond four columns", () => {
    const order = names(48);
    const p = bandPositions(shared(order), SEEDS, order);
    expect(at(p, S1).x).toBe(-240);
    expect(at(p, S2).x).toBe(3 * 150 + 240);
  });

  it("gives an undrawn seed no position and still places the rest", () => {
    const m: ConnectionModel = { ...model(["m000", "o"], [link(S2, "o")]), nodes: [mk(S2), mk("m000"), mk("o")] };
    const p = bandPositions(m, SEEDS, ["m000"]);
    expect(p.has(S1)).toBe(false);
    expect([...p.keys()].sort()).toEqual(["m000", "o", S2].sort());
  });

  it("gives every drawn node exactly one position", () => {
    const order = names(7);
    const right = names(15, "r");
    const m = model(
      [...order, ...right, "x"],
      [...order.flatMap((id) => [link(S1, id), link(id, S2)]), ...right.map((id) => link(id, S2))],
    );
    const p = bandPositions(m, SEEDS, order);
    expect([...p.keys()].sort()).toEqual(m.nodes.map((n) => n.id).sort());
  });

  it("counts an overlay edge as a link when choosing a zone", () => {
    const m = model(["o"], [{ ...link(S1, "o"), overlay: true }]);
    const p = bandPositions(m, SEEDS, []);
    expect(at(p, "o").x).toBe(at(p, S1).x - 150);
  });

  describe("side zones", () => {
    const side = (n: number, seed: string, prefix: string) =>
      names(n, prefix).map((id) => link(seed, id));
    it("wraps after 12 into a column one pitch further out and centres the short one", () => {
      const ids = names(14, "l");
      const m = model(ids, side(14, S1, "l"));
      const p = bandPositions(m, SEEDS, []);
      const s1x = at(p, S1).x;
      expect(at(p, "l000")).toEqual({ x: s1x - 150, y: -5.5 * 96 });
      expect(at(p, "l011")).toEqual({ x: s1x - 150, y: 5.5 * 96 });
      expect(at(p, "l012")).toEqual({ x: s1x - 300, y: -48 });
      expect(at(p, "l013")).toEqual({ x: s1x - 300, y: 48 });
    });
    it("does the same beyond seed two, outward", () => {
      const ids = names(13, "r");
      const m = model(ids, side(13, S2, "r"));
      const p = bandPositions(m, SEEDS, []);
      const s2x = at(p, S2).x;
      expect(at(p, "r011")).toEqual({ x: s2x + 150, y: 5.5 * 96 });
      expect(at(p, "r012")).toEqual({ x: s2x + 300, y: 0 });
    });
    it("orders a side zone by plain string comparison", () => {
      const m = model(["b", "B", "a"], [link(S1, "b"), link(S1, "B"), link(S1, "a")]);
      const p = bandPositions(m, SEEDS, []);
      expect(at(p, "B").y).toBeLessThan(at(p, "a").y);
      expect(at(p, "a").y).toBeLessThan(at(p, "b").y);
    });
  });

  it("gives an undrawn second seed no position and still places the rest", () => {
    const m: ConnectionModel = { ...model(["m000", "o"], [link(S1, "o")]), nodes: [mk(S1), mk("m000"), mk("o")] };
    const p = bandPositions(m, SEEDS, ["m000"]);
    expect(p.has(S2)).toBe(false);
    expect(at(p, S1).x).toBe(-240);
    expect(at(p, "m000")).toEqual({ x: 0, y: 0 });
    expect(at(p, "o").x).toBe(-240 - 150);
    expect([...p.keys()].sort()).toEqual(["m000", "o", S1].sort());
  });

  it("starts the below rows under the tallest of band and both side zones", () => {
    const mem = names(3, "m");
    const l = names(5, "l");
    const r = names(9, "r");
    const b = names(2, "b");
    const m = model(
      [...mem, ...l, ...r, ...b],
      [
        ...mem.flatMap((id) => [link(S1, id), link(id, S2)]),
        ...l.map((id) => link(S1, id)),
        ...r.map((id) => link(S2, id)),
      ],
    );
    const p = bandPositions(m, SEEDS, mem);
    // The band's middle is y = 96; the right zone (9 nodes) reaches 96 + 4 * 96 = 480, the lowest of all.
    expect(at(p, "b000").y).toBe(480 + 96);
    expect(at(p, "b001").y).toBe(480 + 96);
  });

  it("centres the below rows on the middle of the band", () => {
    const order = names(48);
    const m = model([...order, "b0", "b1", "b2"], order.flatMap((id) => [link(S1, id), link(id, S2)]));
    const p = bandPositions(m, SEEDS, order);
    expect(["b0", "b1", "b2"].map((id) => at(p, id).x)).toEqual([75, 225, 375]);
  });

  it("never lets two nodes or their labels overlap, whatever the zone sizes", () => {
    const passes: Record<string, number>[] = [
      { seed: 56, m: 64, l: 64, r: 64, b: 64 },
      { seed: 56, m: 24, l: 32, r: 64, b: 32 },
      { seed: 64, m: 64, l: 24, r: 32, b: 64 },
    ];
    const box = (x: number, y: number, s: number) => ({
      x0: x - Math.max(s, 90) / 2,
      x1: x + Math.max(s, 90) / 2,
      y0: y - s / 2,
      y1: y + s / 2 + 18,
    });
    for (const nm of [0, 1, 5, 11, 12, 13, 24, 60])
      for (const nl of [0, 1, 2, 12, 13, 30])
        for (const nr of [0, 2, 12, 13, 30])
          for (const nb of [0, 1, 5, 6, 12, 13, 30]) {
            const order = names(nm, "m");
            const l = names(nl, "l");
            const r = names(nr, "r");
            const b = names(nb, "b");
            const m = model(
              [...order, ...l, ...r, ...b],
              [
                ...order.flatMap((id) => [link(S1, id), link(id, S2)]),
                ...l.map((id) => link(S1, id)),
                ...r.map((id) => link(S2, id)),
                ...b.filter((_, i) => i % 2 === 0).flatMap((id) => [link(S1, id), link(id, S2)]),
              ],
            );
            const p = bandPositions(m, SEEDS, order);
            for (const sizes of passes) {
              const sizeOf = (id: string) =>
                id === S1 || id === S2 ? sizes["seed"]! : sizes[id.charAt(0)]!;
              const boxes = [...p.entries()].map(([id, pt]) => ({ id, ...box(pt.x, pt.y, sizeOf(id)) }));
              for (let i = 0; i < boxes.length; i++)
                for (let j = i + 1; j < boxes.length; j++) {
                  const a = boxes[i]!;
                  const c = boxes[j]!;
                  const hit = a.x0 < c.x1 && c.x0 < a.x1 && a.y0 < c.y1 && c.y0 < a.y1;
                  if (hit) throw new Error(`${a.id} overlaps ${c.id} (m${nm} l${nl} r${nr} b${nb})`);
                }
            }
          }
  });

  it("keeps a member where it is when more members follow it (depends only on its index)", () => {
    const all = names(80);
    for (const n of [1, 5, 11, 12, 13, 23, 24, 25, 36, 48, 59, 60]) {
      const before = bandPositions(shared(all.slice(0, n)), SEEDS, all.slice(0, n));
      for (const k of [1, 2, 11, 12, 13, 20]) {
        const after = bandPositions(shared(all.slice(0, n + k)), SEEDS, all.slice(0, n + k));
        for (const id of all.slice(0, n)) {
          expect(after.get(id), `member ${id} with ${n}+${k}`).toEqual(before.get(id));
        }
      }
    }
  });
});
