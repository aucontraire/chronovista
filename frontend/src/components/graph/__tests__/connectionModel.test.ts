import { describe, it, expect } from "vitest";
import type { EdgeLayer } from "../../../api/graph";
import type { ModelEdge } from "../connectionModel";

import type { GraphEdge, GraphSubgraph } from "../../../api/graph";
import {
  KIND_LABELS,
  LAYER_LABELS,
  buildConnectionModel,
  buildSubgraphModel,
  categorySize,
  collapseParallelOverlays,
  edgeKey,
  hasKnowledgeBaseConnection,
  mergeExpansions,
  partnerPinSubgraph,
  proximityEdgeLabel,
  relationshipLabel,
  isOutsideSettings,
  mergeParallelEdges,
  verdictLabel,
} from "../connectionModel";
import { fixtureConnection, noPathConnection, node, A_ID, B_ID } from "./fixtures";

describe("buildConnectionModel", () => {
  it("marks endpoints and dedupes shared nodes", () => {
    const model = buildConnectionModel(fixtureConnection());
    const roles = Object.fromEntries(model.nodes.map((n) => [n.id, n.role]));
    expect(roles[A_ID]).toBe("endpoint-a");
    expect(roles[B_ID]).toBe("endpoint-b");
    expect(model.nodes).toHaveLength(3); // A, B, one category
  });

  it("flags co-occurrence chains as overlay and keeps KB edges distinct", () => {
    const model = buildConnectionModel(fixtureConnection());
    expect(model.edges.filter((e) => e.overlay).map((e) => e.edgeType)).toEqual([
      "CO_OCCURS_TRANSCRIPT",
    ]);
    expect(model.edges.filter((e) => !e.overlay)).toHaveLength(2);
  });

  it("honours step direction (forward=false reverses the edge)", () => {
    const model = buildConnectionModel(fixtureConnection());
    const reversed = model.edges.find((e) => e.target === A_ID);
    expect(reversed).toBeUndefined();
    const conn = fixtureConnection();
    conn.chains[0]!.steps[0]!.forward = false;
    const m2 = buildConnectionModel(conn);
    expect(m2.edges.some((e) => e.target === A_ID)).toBe(true);
  });

  it("sizes categories from server specificity without recomputing it", () => {
    expect(categorySize(null)).toBe(24);
    expect(categorySize(5)).toBeGreaterThan(categorySize(1));
    expect(categorySize(1000)).toBe(64);
    const model = buildConnectionModel(fixtureConnection());
    expect(model.nodes.find((n) => n.role === "category")?.specificity).toBe(6.5);
  });

  it("synthesizes a direct A->B edge for a reviewed relationship verdict with no chains (US1 HIGH)", () => {
    // A human-confirmed relationship the KB lacks: verdict present, chains empty. It MUST read as
    // CONNECTED (an edge exists, so the page renders the graph, not 'no path') and appear in the
    // table — not a self-contradicting "confirmed relationship" banner + "no path found".
    const conn = noPathConnection();
    conn.reviewed_verdict = {
      verdict: "relationship",
      relation: "associated_with",
      origin: "human",
      settled: true,
      judged_over: [],
      provenance: "test",
    };
    const model = buildConnectionModel(conn);
    const edge = model.edges.find((e) => e.reviewed);
    expect(edge).toBeDefined();
    expect(edge?.source).toBe(A_ID);
    expect(edge?.target).toBe(B_ID);
    expect(model.edges).toHaveLength(1);
  });
});

describe("collapseParallelOverlays", () => {
  it("collapses parallel co-occurrence edges to one 'co-occurs' edge, leaving the model intact", () => {
    const conn = fixtureConnection();
    const co = conn.chains[1]!;
    conn.chains.push(
      { ...co, kind: "co_occurrence_tags", steps: [{ ...co.steps[0]!, kind: "co_occurrence_tags", edge_type: "CO_OCCURS_TAGS" }] },
      { ...co, kind: "co_occurrence_manual", steps: [{ ...co.steps[0]!, kind: "co_occurrence_manual", edge_type: "CO_OCCURS_MANUAL" }] },
    );
    const model = buildConnectionModel(conn);
    expect(model.edges.filter((e) => e.overlay)).toHaveLength(3);
    const collapsed = collapseParallelOverlays(model.edges);
    const overlays = collapsed.filter((e) => e.overlay);
    expect(overlays).toHaveLength(1);
    expect(overlays[0]!.relationship).toBe("co-occurs");
    expect(collapsed.filter((e) => !e.overlay)).toEqual(model.edges.filter((e) => !e.overlay));
    expect(model.edges.filter((e) => e.overlay)).toHaveLength(3);
  });
});

describe("hasKnowledgeBaseConnection", () => {
  it("is false for category + co-occurrence only, and for no edges", () => {
    expect(hasKnowledgeBaseConnection(buildConnectionModel(fixtureConnection()))).toBe(false);
    expect(hasKnowledgeBaseConnection(buildConnectionModel(noPathConnection()))).toBe(false);
  });

  it("is true for a reviewed relationship (synthesized asserted edge)", () => {
    const conn = noPathConnection();
    conn.reviewed_verdict = { verdict: "relationship", relation: "related_to" } as never;
    expect(hasKnowledgeBaseConnection(buildConnectionModel(conn))).toBe(true);
  });
});

describe("Explore proximity layer (Feature 123)", () => {
  const seedA = A_ID;
  const proximityEdge = (source: string, target: string, count = 3): GraphEdge => ({
    source_key: source,
    target_key: target,
    edge_type: "PROXIMITY",
    layer: "proximity",
    forward: true,
    specificity: null,
    proximity: { video_count: count, closest_gap_seconds: 4, verdict: null, updating: false },
  });
  const subgraph = (edges: GraphEdge[]): GraphSubgraph => ({
    nodes: [
      { node_key: "key-a", node: node({ entity_id: seedA, name: "Quade Marlowe", label: "Person" }) },
      {
        node_key: "entity:p1",
        node: node({ entity_id: "p1", name: "Ilsa Varga", label: "Person" }),
      },
    ],
    edges,
    truncated: false,
    total_available: 2,
    seeds: [seedA],
    at_ceiling: false,
  });

  it("never reads a proximity or co-occurrence edge as the transcript co-occurrence kind", () => {
    const model = buildSubgraphModel(
      subgraph([
        proximityEdge("key-a", "entity:p1"),
        { source_key: "key-a", target_key: "entity:p1", edge_type: "CO_OCCURS_TAGS", layer: "co_occurrence", forward: true, specificity: null },
      ]),
    );
    const [prox, co] = model.edges;
    expect(prox?.kind).toBe("transcript_proximity");
    expect(KIND_LABELS[prox!.kind]).toBe("Transcript proximity");
    expect(co?.kind).not.toBe("co_occurrence_transcript");
    expect(LAYER_LABELS.co_occurrence).toBe("Co-occurrence (titles, descriptions, tags, manual)");
    expect(LAYER_LABELS.proximity).toBe("Transcript proximity");
  });

  it("carries the proximity detail and keeps the overlay flag to co-occurrence only", () => {
    const model = buildSubgraphModel(
      subgraph([
        proximityEdge("key-a", "entity:p1", 5),
        { source_key: "key-a", target_key: "entity:p1", edge_type: "CO_OCCURS_TAGS", layer: "co_occurrence", forward: true, specificity: null },
      ]),
    );
    expect(model.edges[0]?.proximity?.video_count).toBe(5);
    expect(model.edges[0]?.overlay).toBe(false);
    expect(model.edges[1]?.overlay).toBe(true);
    expect(model.edges[1]?.proximity).toBeUndefined();
  });

  it("labels Connect's transcript kind and edge type as 'mentioned in the same videos'", () => {
    expect(KIND_LABELS.co_occurrence_transcript).toBe("Mentioned in the same videos");
    expect(relationshipLabel("CO_OCCURS_TRANSCRIPT")).toBe("mentioned in the same videos");
  });

  it("keys a proximity pair without direction, so a merged expansion adds no second edge", () => {
    expect(edgeKey(proximityEdge("key-a", "entity:p1"))).toBe(edgeKey(proximityEdge("entity:p1", "key-a")));
    const base = subgraph([proximityEdge("key-a", "entity:p1")]);
    const expansion = subgraph([proximityEdge("entity:p1", "key-a")]);
    const { subgraph: merged } = mergeExpansions(base, [expansion], 250);
    expect(merged.edges).toHaveLength(1);
  });

  it("keeps the edge already drawn for a pair, whichever input comes later", () => {
    const base = subgraph([proximityEdge("key-a", "entity:p1", 5)]);
    const later = subgraph([proximityEdge("entity:p1", "key-a", 9)]);
    const { subgraph: merged } = mergeExpansions(base, [later], 250);
    expect(merged.edges.map((e) => e.proximity?.video_count)).toEqual([5]);
  });

  it("reports which inputs were merged: not an absent one, not a refused one", () => {
    const base = subgraph([]);
    const fits = subgraph([proximityEdge("key-a", "entity:p1")]);
    const full = {
      ...base,
      nodes: Array.from({ length: 5 }, (_, i) => ({ node_key: `x${i}`, node: base.nodes[0]!.node })),
    };
    const result = mergeExpansions(base, [fits, undefined, full], base.nodes.length + 1);
    expect(result.accepted).toEqual([true, false, false]);
    expect(result.refused).toBe(1);
  });
});

describe("verdict and updating wording (Feature 123)", () => {
  it("words each verdict", () => {
    expect(verdictLabel("co_cast")).toBe("reviewed: co-cast");
    expect(verdictLabel("associated_with")).toBe("reviewed: associated with");
  });

  describe("isOutsideSettings", () => {
    const status = (overrides: Record<string, unknown> = {}) =>
      ({ partner: {}, matches: false, pending_transcripts: 0, failed_transcripts: 0, ...overrides }) as Parameters<
        typeof isOutsideSettings
      >[0];

    it("is outside when the pair is known and does not match", () => {
      expect(isOutsideSettings(status())).toBe(true);
      expect(isOutsideSettings(status({ partner: null }))).toBe(true);
    });

    it("is not outside when unknown or matching", () => {
      expect(isOutsideSettings(undefined)).toBe(false);
      expect(isOutsideSettings(status({ matches: true }))).toBe(false);
    });

    it("never calls a pair with no partner and pending transcripts outside", () => {
      expect(isOutsideSettings(status({ partner: null, pending_transcripts: 2 }))).toBe(false);
      expect(isOutsideSettings(status({ pending_transcripts: 2 }))).toBe(true);
    });

    it("also needs a computed reading in the panel, when there is one", () => {
      expect(isOutsideSettings(status(), "passages")).toBe(true);
      expect(isOutsideSettings(status(), "not_computed")).toBe(false);
      expect(isOutsideSettings(status(), null)).toBe(false);
    });
  });

  it("shows no count for an added partner whose count is not known, and says why when it is outside", () => {
    const detail = { video_count: 0, closest_gap_seconds: 0, verdict: null, updating: false };
    expect(proximityEdgeLabel({ ...detail, uncounted: true })).toBe("count loading");
    expect(proximityEdgeLabel({ ...detail, uncounted: true, outside_settings: true })).toBe(
      "outside current settings",
    );
    expect(proximityEdgeLabel({ ...detail, video_count: 3, outside_settings: true, updating: true })).toBe(
      "3 videos · outside current settings · updating",
    );
  });

  it("suffixes an updating edge's label after any verdict", () => {
    const detail = { video_count: 1, closest_gap_seconds: 3, verdict: null, updating: true };
    expect(proximityEdgeLabel(detail)).toBe("1 video · updating");
    expect(proximityEdgeLabel({ ...detail, verdict: "coincidence" })).toBe(
      "1 video · reviewed: coincidence · updating",
    );
    expect(proximityEdgeLabel({ ...detail, updating: false })).toBe("1 video");
  });
});

describe("partnerPinSubgraph", () => {
  const partner = {
    entity_id: "p1",
    name: "Ilsa Varga",
    entity_type: "person",
    node_key: "entity:p1",
    video_count: 4,
    closest_gap_seconds: 2,
    verdict: null,
    updating: false,
  };
  const base: GraphSubgraph = {
    nodes: [{ node_key: "key-a", node: node({ entity_id: A_ID, name: "Entity A", label: "Person" }) }],
    edges: [],
    truncated: false,
    total_available: 1,
    seeds: [A_ID],
    at_ceiling: false,
  };

  it("is one node and one proximity edge from the seed, merged like an expansion", () => {
    const pin = partnerPinSubgraph("key-a", partner);
    expect(pin.nodes).toHaveLength(1);
    expect(pin.edges).toHaveLength(1);
    const merged = mergeExpansions(base, [pin], 250).subgraph;
    expect(merged.nodes.map((n) => n.node_key)).toEqual(["key-a", "entity:p1"]);
    const model = buildSubgraphModel(merged);
    expect(model.edges[0]).toMatchObject({
      source: "key-a",
      target: "entity:p1",
      layer: "proximity",
      proximity: { video_count: 4, closest_gap_seconds: 2 },
    });
  });

  it("marks an edge whose count is unknown or outside the settings", () => {
    const pin = partnerPinSubgraph("key-a", partner, { uncounted: true, outside_settings: true });
    expect(pin.edges[0]?.proximity).toMatchObject({ uncounted: true, outside_settings: true });
    expect(partnerPinSubgraph("key-a", partner).edges[0]?.proximity).not.toHaveProperty("uncounted");
  });

  it("adds no second edge when the pair is already drawn, whichever way round", () => {
    const drawn: GraphSubgraph = {
      ...base,
      nodes: [...base.nodes, ...partnerPinSubgraph("key-a", partner).nodes],
      edges: [{ ...partnerPinSubgraph("entity:p1", { ...partner, node_key: "key-a" }).edges[0]! }],
    };
    const merged = mergeExpansions(drawn, [partnerPinSubgraph("key-a", partner)], 250).subgraph;
    expect(merged.edges).toHaveLength(1);
    expect(merged.nodes).toHaveLength(2);
  });
});


describe("mergeParallelEdges (shared view, graph only)", () => {
  const edge = (id: string, source: string, target: string, layer: EdgeLayer, extra: Partial<ModelEdge> = {}): ModelEdge => ({
    id,
    source,
    target,
    edgeType: layer.toUpperCase(),
    relationship: `rel-${layer}`,
    kind: "co_occurrence_mixed",
    overlay: layer === "co_occurrence",
    layer,
    ...extra,
  });
  const prox = (id: string, source: string, target: string): ModelEdge =>
    edge(id, source, target, "proximity", {
      relationship: "mentioned close together",
      proximity: { video_count: 12, closest_gap_seconds: 4, verdict: null, updating: false },
    });

  it("draws one edge per node pair, whichever way each member points", () => {
    const merged = mergeParallelEdges([
      edge("e1", "p", "a", "verified"),
      edge("e2", "a", "p", "co_occurrence"),
      edge("e3", "p", "b", "category"),
    ]);
    expect(merged).toHaveLength(2);
    expect(merged.map((m) => m.parallel?.length)).toEqual([2, 1]);
  });

  it("styles the merged edge by the strongest member: verified, category, co-occurrence, proximity", () => {
    const layers: EdgeLayer[] = ["verified", "category", "co_occurrence", "proximity"];
    const winners = [0, 1, 2, 3].map((from) => {
      const members = layers.slice(from).reverse().map((l, i) => (l === "proximity" ? prox(`x${i}`, "a", "p") : edge(`x${i}`, "a", "p", l)));
      return mergeParallelEdges(members)[0]?.layer;
    });
    expect(winners).toEqual(["verified", "category", "co_occurrence", "proximity"]);
  });

  it("lists every member's wording, strongest first, joined by a middle dot", () => {
    const [m] = mergeParallelEdges([
      prox("e1", "a", "p"),
      edge("e2", "a", "p", "co_occurrence", { relationship: "co occurs tags" }),
      edge("e3", "p", "a", "verified", { relationship: "member of" }),
    ]);
    expect(m?.relationship).toBe("member of · co occurs tags · 12 videos");
  });

  it("keeps the proximity member reachable and its styling only when it wins", () => {
    const [withVerified] = mergeParallelEdges([edge("e1", "a", "p", "verified"), prox("e2", "a", "p")]);
    expect(withVerified?.proximity).toBeUndefined();
    expect(withVerified?.parallel?.find((m) => m.proximity)?.id).toBe("e2");
    const [alone] = mergeParallelEdges([prox("e2", "a", "p")]);
    expect(alone?.proximity?.video_count).toBe(12);
  });

  it("gives a pair the same id however many members are visible", () => {
    const both = mergeParallelEdges([edge("e1", "a", "p", "verified"), edge("e2", "p", "a", "category")]);
    const one = mergeParallelEdges([edge("e2", "p", "a", "category")]);
    expect(one[0]?.id).toBe(both[0]?.id);
  });

  it("builds nothing for a pair with no visible member", () => {
    expect(mergeParallelEdges([])).toEqual([]);
  });
});
