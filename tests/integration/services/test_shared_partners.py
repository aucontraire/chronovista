"""The shared view against real proximity data (Feature 127, FR-021, FR-022).

Transcript partners, verdicts and imported relations are real Postgres rows read through the
real reads; the exported graph is a small fake keyed by the same entity ids (the graph side has
its own real-graph test, `tests/integration/graph/test_shared_neighbors.py`). Every name is a
factory placeholder (invariant R1).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.models.connection_evidence import ProximitySettings, ProximityWindow
from chronovista.models.graph_connection import EdgeLayer, GraphEdge, GraphNode
from chronovista.repositories.neo4j_graph_repository import SeedNeighbors
from chronovista.services import proximity_service
from chronovista.services.connection_service import ConnectionService
from tests.factories.proximity_seed import (
    seed_entity,
    seed_review,
    seed_timed_comentions,
)

pytestmark = pytest.mark.asyncio

WINDOWS: tuple[ProximityWindow, ...] = (15, 30, 60, 120)
TRANSCRIPT = frozenset({EdgeLayer.PROXIMITY})
WITH_VERIFIED = frozenset({EdgeLayer.VERIFIED, EdgeLayer.PROXIMITY})


class _Graph:
    """A fake exported graph over real entity ids: which are nodes, and verified links."""

    def __init__(self, members: set[uuid.UUID]) -> None:
        self.members = members
        self.links: dict[uuid.UUID, set[uuid.UUID]] = {}

    @staticmethod
    def key(entity: uuid.UUID) -> str:
        return f"elem-{entity}"

    def link(self, a: uuid.UUID, b: uuid.UUID) -> None:
        self.links.setdefault(a, set()).add(b)
        self.links.setdefault(b, set()).add(a)

    async def nodes_for_entities(
        self, entity_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[str, GraphNode]]:
        return {
            e: (self.key(e), GraphNode(entity_id=e, name=f"Node {e.hex[:6]}"))
            for e in entity_ids
            if e in self.members
        }

    async def seed_neighbors(
        self,
        seed_keys: list[str],
        *,
        layers: frozenset[EdgeLayer],
        max_category_size: int | None,
    ) -> SeedNeighbors:
        result = SeedNeighbors()
        if EdgeLayer.VERIFIED not in layers:
            return result
        by_key = {self.key(e): e for e in self.members}
        for seed_key in seed_keys:
            neighbors = self.links.get(by_key[seed_key], set())
            result.edges[seed_key] = {
                self.key(n): [
                    GraphEdge(
                        source_key=seed_key,
                        target_key=self.key(n),
                        edge_type="MEMBER_OF",
                        layer=EdgeLayer.VERIFIED,
                    )
                ]
                for n in neighbors
            }
            for n in neighbors:
                if self.key(n) not in seed_keys:
                    result.nodes[self.key(n)] = GraphNode(
                        entity_id=n, name=f"Node {n.hex[:6]}"
                    )
        return result


def _video() -> str:
    return uuid.uuid4().hex[:11]


async def _co_mention(
    session: AsyncSession, a: uuid.UUID, b: uuid.UUID, gap: float = 2.0
) -> None:
    await seed_timed_comentions(
        session, entity_a=a, entity_b=b, video_id=_video(), moments=[(10.0, 10.0 + gap)]
    )


async def _shared(
    session: AsyncSession,
    graph: _Graph,
    a: uuid.UUID,
    b: uuid.UUID,
    layers: frozenset[EdgeLayer] = TRANSCRIPT,
    **settings: object,
) -> list[uuid.UUID | None]:
    page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
        [a, b],
        session=session,
        layers=layers,
        max_category_size=500,
        proximity=ProximitySettings(**settings),  # type: ignore[arg-type]
    )
    return [p.node.entity_id for p in page.items]


class TestTheSharedSetIsComplete:
    async def test_it_holds_partners_the_full_view_would_not_draw(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        shared = [await seed_entity(db_session) for _ in range(3)]
        only_a = await seed_entity(db_session)
        for p in shared:
            await _co_mention(db_session, a, p)
            await _co_mention(db_session, b, p)
        await _co_mention(db_session, a, only_a)
        graph = _Graph(set())
        service = ConnectionService(graph)  # type: ignore[arg-type]

        full = await service.neighborhood(
            [a, b],
            layers=TRANSCRIPT,
            session=db_session,
            proximity_limit=1,
        )
        drawn = {n.node.entity_id for n in full.nodes} - {a, b}
        got = await _shared(db_session, graph, a, b)

        # An independent intersection of the two complete partner sets.
        sides = []
        for seed in (a, b):
            page = await proximity_service.entity_partners(
                db_session, entity_id=seed, settings=ProximitySettings(), limit=None
            )
            sides.append({p.entity_id for p in page.items} - {a, b})
        expected = sides[0] & sides[1]

        assert set(got) == expected == set(shared)
        assert not set(shared) <= drawn  # the full view's cap left some out

    async def test_a_filter_on_one_side_removes_only_that_connection(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        transcript_only, also_verified = (
            await seed_entity(db_session),
            await seed_entity(db_session),
        )
        for p in (transcript_only, also_verified):
            await _co_mention(db_session, a, p)
            await _co_mention(db_session, b, p)
            # Reviewed as a real relationship with A only: the filter hides A's side.
            await seed_review(
                db_session, entity_a=a, entity_b=p, verdict="associated_with"
            )
        graph = _Graph({a, b, transcript_only, also_verified})
        graph.link(a, also_verified)

        unfiltered = await _shared(db_session, graph, a, b, WITH_VERIFIED)
        filtered = await _shared(
            db_session, graph, a, b, WITH_VERIFIED, exclude_related=True
        )

        assert set(unfiltered) == {transcript_only, also_verified}
        assert filtered == [also_verified]

    async def test_a_seed_outside_the_graph_is_compared_on_transcripts(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        p = await seed_entity(db_session)
        await _co_mention(db_session, a, p)
        await _co_mention(db_session, b, p)
        graph = _Graph({a, p})  # B is not in the exported graph

        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=db_session,
            layers=WITH_VERIFIED,
            max_category_size=500,
            proximity=ProximitySettings(),
        )

        assert [item.node.entity_id for item in page.items] == [p]
        assert page.summary.unavailable_layers == [EdgeLayer.VERIFIED]


class TestTheSharedViewAgreesWithThePanel:
    """FR-022, P4: a seed–partner pair reached through the shared view reports what the
    evidence panel reports, at every window."""

    @pytest.mark.parametrize("window", WINDOWS)
    async def test_each_side_equals_the_panel(
        self, db_session: AsyncSession, window: ProximityWindow
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        p = await seed_entity(db_session)
        await _co_mention(db_session, a, p, gap=5.0)
        await _co_mention(db_session, a, p, gap=40.0)
        await _co_mention(db_session, b, p, gap=100.0)
        await _co_mention(db_session, b, p, gap=12.0)
        graph = _Graph(set())

        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=db_session,
            layers=TRANSCRIPT,
            max_category_size=500,
            proximity=ProximitySettings(window_seconds=window),
        )

        panels = {
            seed: await proximity_service.pair_passages(
                db_session, entity_a=seed, entity_b=p, window=window, limit=50, offset=0
            )
            for seed in (a, b)
        }
        # The closest gaps (5 s and 12 s) put the partner within every window on both sides.
        assert all(panel.video_count > 0 for panel in panels.values())
        (partner,) = page.items
        for seed, side in ((a, partner.to_a), (b, partner.to_b)):
            (edge,) = [e for e in side.edges if e.proximity is not None]
            assert edge.proximity is not None
            panel = panels[seed]
            assert edge.proximity.video_count == panel.video_count, (seed, window)
            assert edge.proximity.closest_gap_seconds == panel.closest_gap_seconds
            assert edge.proximity.updating == (
                panel.pending_scopes > 0 or bool(panel.failed_scopes)
            )
