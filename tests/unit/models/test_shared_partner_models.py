"""Validators of the shared-partners models (Feature 127).

These tests construct the models directly because the constructor and its validators are what
is under test; there is no library data here, so there is nothing for a factory to generate.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from chronovista.models.connection_evidence import ProximityEdgeDetail
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphEdge,
    GraphNode,
    SharedConnection,
    SharedPartner,
    SharedSummary,
)


def _verified(seed_key: str, partner_key: str) -> GraphEdge:
    return GraphEdge(
        source_key=seed_key,
        target_key=partner_key,
        edge_type="MEMBER_OF",
        layer=EdgeLayer.VERIFIED,
    )


def _transcript(seed_key: str, partner_key: str, videos: int) -> GraphEdge:
    return GraphEdge(
        source_key=seed_key,
        target_key=partner_key,
        edge_type="PROXIMITY",
        layer=EdgeLayer.PROXIMITY,
        proximity=ProximityEdgeDetail(video_count=videos, closest_gap_seconds=4.0),
    )


def _partner(
    a: UUID, b: UUID, to_a: list[GraphEdge], to_b: list[GraphEdge]
) -> SharedPartner:
    return SharedPartner(
        node_key="p",
        node=GraphNode(entity_id=uuid4(), name="Partner P"),
        to_a=SharedConnection(seed_entity_id=a, edges=to_a),
        to_b=SharedConnection(seed_entity_id=b, edges=to_b),
    )


class TestSharedConnection:
    def test_needs_at_least_one_edge(self) -> None:
        with pytest.raises(ValidationError):
            SharedConnection(seed_entity_id=uuid4(), edges=[])

    def test_transcript_videos_is_the_proximity_edges_count(self) -> None:
        conn = SharedConnection(
            seed_entity_id=uuid4(),
            edges=[_verified("a", "p"), _transcript("a", "p", 7)],
        )
        assert conn.transcript_videos == 7

    def test_transcript_videos_is_zero_without_a_proximity_edge(self) -> None:
        conn = SharedConnection(seed_entity_id=uuid4(), edges=[_verified("a", "p")])
        assert conn.transcript_videos == 0


class TestSharedPartner:
    def test_the_two_sides_are_different_seeds(self) -> None:
        seed = uuid4()
        with pytest.raises(ValidationError):
            _partner(seed, seed, [_verified("a", "p")], [_verified("b", "p")])

    def test_a_partner_with_both_sides(self) -> None:
        a, b = uuid4(), uuid4()
        partner = _partner(a, b, [_transcript("a", "p", 3)], [_verified("b", "p")])
        assert partner.to_a.transcript_videos == 3
        assert partner.to_b.transcript_videos == 0

    def test_every_edge_has_the_partner_as_one_end(self) -> None:
        a, b = uuid4(), uuid4()
        with pytest.raises(ValidationError):
            _partner(a, b, [_verified("a", "someone-else")], [_verified("b", "p")])


class TestSharedSummary:
    def test_round_trips_through_json(self) -> None:
        summary = SharedSummary(seeds=[uuid4(), uuid4()], total=1, shown=1)
        # JSON input goes through model_validate_json: strict mode also rejects UUID strings
        # in Python mode, as for every strict model here.
        assert SharedSummary.model_validate_json(summary.model_dump_json()) == summary

    def test_needs_exactly_two_seeds(self) -> None:
        with pytest.raises(ValidationError):
            SharedSummary(seeds=[uuid4()], total=0, shown=0)

    def test_shown_cannot_exceed_total(self) -> None:
        with pytest.raises(ValidationError):
            SharedSummary(
                seeds=[uuid4(), uuid4()], total=2, shown=3, layers=[EdgeLayer.VERIFIED]
            )

    def test_the_seeds_are_two_different_entities(self) -> None:
        seed = uuid4()
        with pytest.raises(ValidationError):
            SharedSummary(seeds=[seed, seed], total=0, shown=0, layers=[])

    def test_a_valid_summary(self) -> None:
        summary = SharedSummary(
            seeds=[uuid4(), uuid4()],
            total=4,
            shown=2,
            layers=[EdgeLayer.VERIFIED, EdgeLayer.PROXIMITY],
        )
        assert summary.unavailable_layers == []
        assert summary.proximity == []
