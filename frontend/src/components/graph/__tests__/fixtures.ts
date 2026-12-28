import type { GraphConnection, GraphNode } from "../../../api/graph";

export const A_ID = "11111111-1111-4111-8111-111111111111";
export const B_ID = "22222222-2222-4222-8222-222222222222";

export function node(overrides: Partial<GraphNode> = {}): GraphNode {
  return {
    entity_id: null,
    name: "Node",
    label: "",
    is_bridge: false,
    kb_degree: null,
    specificity: null,
    ...overrides,
  };
}

export const entityA = node({ entity_id: A_ID, name: "Entity A", label: "Person", kb_degree: 7 });
export const entityB = node({ entity_id: B_ID, name: "Entity B", label: "Person", kb_degree: 0 });

/** A -> shared category -> B, plus a transcript co-occurrence overlay. */
export function fixtureConnection(): GraphConnection {
  const category = node({
    name: "Shared Category",
    label: "Category",
    is_bridge: true,
    specificity: 6.5,
  });
  return {
    entity_a: entityA,
    entity_b: entityB,
    reviewed_verdict: null,
    searched_max_hops: 3,
    any_truncated: false,
    has_connection: true,
    chains: [
      {
        kind: "shared_category",
        truncated: false,
        score: 6.5,
        steps: [
          { edge_type: "IN_CATEGORY", kind: "shared_category", to_node: category, specificity: 6.5, forward: true },
          { edge_type: "IN_CATEGORY", kind: "shared_category", to_node: entityB, specificity: 6.5, forward: false },
        ],
      },
      {
        kind: "co_occurrence_transcript",
        truncated: false,
        score: null,
        steps: [
          { edge_type: "CO_OCCURS_TRANSCRIPT", kind: "co_occurrence_transcript", to_node: entityB, specificity: null, forward: true },
        ],
      },
    ],
  };
}

export function noPathConnection(): GraphConnection {
  return { ...fixtureConnection(), chains: [], has_connection: false };
}

// --- Features 114/118: discussion passages -----------------------------------
import type {
  GroupedPassage,
  LanguagePassage,
  MentionRef,
  PairPassages,
  PassageSegment,
  VideoPassages,
} from "../../../api/graph";

export function fixtureMention(
  overrides: Partial<MentionRef> = {},
): MentionRef {
  return {
    segment_id: 101,
    end_segment_id: null,
    language_code: "en",
    sequence_number: 1,
    start_time: 12.4,
    mention_text: "Alpha",
    match_start: 0,
    match_end: 5,
    detection_method: "rule_match",
    ...overrides,
  };
}

/** Two mention segments (one per name) followed by one dimmed context segment. */
export function fixtureSegments(): PassageSegment[] {
  return [
    { segment_id: 101, sequence_number: 20, start_time: 12.4, text: "Alpha came up first.", is_context: false },
    { segment_id: 102, sequence_number: 21, start_time: 16, text: "Then Beta was named.", is_context: false },
    { segment_id: 103, sequence_number: 22, start_time: 20, text: "Afterwards they moved on.", is_context: true },
  ];
}

/** One (video, language) passage: its closest co-mention as segments, plus other moments. */
export function fixtureLanguagePassage(
  overrides: Partial<LanguagePassage> = {},
): LanguagePassage {
  return {
    language_code: "en",
    start_time: 12.4,
    end_time: 80,
    co_mention_count: 1,
    closest_gap_seconds: 7.6,
    closest: {
      gap_seconds: 7.6,
      start_time: 12.4,
      segment_id: 101,
      mention_a: fixtureMention(),
      mention_b: fixtureMention({ segment_id: 102, mention_text: "Beta", start_time: 16 }),
      segments: fixtureSegments(),
    },
    other_moments: [],
    name_list: false,
    ...overrides,
  };
}

export function fixtureGroupedPassage(
  overrides: Partial<GroupedPassage> = {},
): GroupedPassage {
  return {
    start_time: 12.4,
    end_time: 80,
    closest_gap_seconds: 7.6,
    variants: [fixtureLanguagePassage()],
    ...overrides,
  };
}

export function fixtureVideoPassages(
  overrides: Partial<VideoPassages> = {},
): VideoPassages {
  return {
    video_id: "vid00000001",
    video_title: "Generic Video Title",
    channel_title: "Generic Channel",
    closest_gap_seconds: 7.6,
    passages: [fixtureGroupedPassage()],
    ...overrides,
  };
}

export function fixturePairPassages(
  overrides: Partial<PairPassages> = {},
): PairPassages {
  return {
    entity_a_id: A_ID,
    entity_b_id: B_ID,
    window_seconds: 30,
    passage_rule_version: "v1",
    items: [fixtureVideoPassages()],
    offset: 0,
    video_count: 1,
    passage_count: 1,
    channel_count: 1,
    closest_gap_seconds: 7.6,
    farther_video_count: 0,
    pending_scopes: 0,
    failed_scopes: [],
    state: "passages",
    basis_when_empty: null,
    returned: 1,
    truncated: false,
    ...overrides,
  };
}

// --- Feature 115: Explore subgraph -------------------------------------------
import type { EdgeLayer, GraphEdge, GraphSubgraph } from "../../../api/graph";

/** Synthetic neighborhood: 2 seeds + `neighbors` others, edges alternating verified/category. */
export function fixtureSubgraph(neighbors = 10, totalAvailable = neighbors): GraphSubgraph {
  const nodes = [
    { node_key: "key-a", node: entityA },
    { node_key: "key-b", node: entityB },
    ...Array.from({ length: neighbors }, (_, i) => ({
      node_key: `key-n${i}`,
      node: node({ entity_id: `n${i}`, name: `Neighbor ${i}`, label: "Person" }),
    })),
  ];
  const layers: EdgeLayer[] = ["verified", "category", "co_occurrence"];
  const edges: GraphEdge[] = Array.from({ length: neighbors }, (_, i) => ({
    source_key: i % 2 === 0 ? "key-a" : "key-b",
    target_key: `key-n${i}`,
    edge_type: "RELATED_TO",
    layer: layers[i % layers.length] ?? "verified",
    forward: true,
    specificity: null,
  }));
  return {
    nodes,
    edges,
    truncated: totalAvailable > neighbors,
    total_available: totalAvailable,
    seeds: [A_ID, B_ID],
    at_ceiling: false,
  };
}

// --- Feature 127: shared partners of two seeds -------------------------------
import type { ProximityLayerSummary, ProximityEdgeDetail, SharedPartner, SharedSummary } from "../../../api/graph";
import type { SpacingStep } from "../ConnectionGraph";

/** A proximity edge between a seed's key and a partner's key. */
export function proximityEdgeFixture(
  seedKey: string,
  partnerKey: string,
  detail: Partial<ProximityEdgeDetail> = {},
): GraphEdge {
  return {
    source_key: seedKey,
    target_key: partnerKey,
    edge_type: "PROXIMITY",
    layer: "proximity",
    forward: true,
    specificity: null,
    proximity: { video_count: 3, closest_gap_seconds: 4, verdict: null, updating: false, ...detail },
  };
}

/** One shared partner: a verified edge to seed A and a transcript edge to seed B (placeholder names). */
export function sharedPartnerFixture(i: number, overrides: Partial<SharedPartner> = {}): SharedPartner {
  const key = `key-p${i}`;
  return {
    node_key: key,
    node: node({ entity_id: `partner-${i}`, name: `Partner ${i}`, label: "Person" }),
    to_a: {
      seed_entity_id: A_ID,
      edges: [{ source_key: "key-a", target_key: key, edge_type: "MEMBER_OF", layer: "verified", forward: true, specificity: null }],
    },
    to_b: { seed_entity_id: B_ID, edges: [proximityEdgeFixture("key-b", key, { video_count: 5 - i })] },
    ...overrides,
  };
}

export function proximitySummaryFixture(
  entityId: string,
  overrides: Partial<ProximityLayerSummary> = {},
): ProximityLayerSummary {
  return {
    entity_id: entityId,
    settings: { window_seconds: 30, min_videos: 1, max_videos: null, exclude_related: false, hide_reviewed: false },
    state: "partners",
    at_window: 4,
    matched: 4,
    shown: 4,
    max_video_count: 5,
    pending_transcripts: 0,
    failed_transcripts: 0,
    ...overrides,
  };
}

/** The shared view's response: both seeds and `shown` partners out of `total`. */
export function sharedSubgraphFixture(
  shown = 2,
  total = shown,
  summary: Partial<SharedSummary> = {},
): GraphSubgraph {
  const rows = Array.from({ length: shown }, (_, i) => sharedPartnerFixture(i));
  return {
    nodes: [
      { node_key: "key-a", node: entityA },
      { node_key: "key-b", node: entityB },
      ...rows.map((r) => ({ node_key: r.node_key, node: r.node })),
    ],
    edges: rows.flatMap((r) => [...r.to_a.edges, ...r.to_b.edges]),
    truncated: total > shown,
    total_available: total,
    seeds: [A_ID, B_ID],
    at_ceiling: false,
    shared: {
      seeds: [A_ID, B_ID],
      total,
      shown,
      layers: ["verified", "category"],
      unavailable_layers: [],
      proximity: [],
      ...summary,
    },
    shared_first_page: rows,
  };
}

/** The page-owned state ExplorePanel is given: default layers, shared view off. */
export const PANEL_STATE = {
  layers: new Set<EdgeLayer>(["verified", "category"]),
  onLayersChange: () => {},
  shared: false,
  onSharedChange: () => {},
  layout: "force" as "force" | "band",
  onLayoutChange: () => {},
  spacing: "normal" as SpacingStep,
  onSpacingChange: () => {},
};
