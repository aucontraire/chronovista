"""`ConnectionService.shared_partners` and the shared neighbourhood (Feature 127).

The exported graph and the Postgres reads are stubbed, so these tests pin the composition: the
cross-layer intersection (FR-002), completeness (FR-003), the order (FR-010), transcript values
taken verbatim from `entity_partners` (FR-022) and the drawn subgraph (FR-006, FR-009). The
real collaborators are exercised by `tests/integration/services/test_shared_partners.py`, and
these stubs are mutation-verified (quickstart §2). Names are placeholders (R1).
"""

from __future__ import annotations

import asyncio
import random
from typing import Any
from uuid import UUID, uuid4

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.models.connection_evidence import (
    ProximityLayerSummary,
    ProximityPartner,
    ProximityPartnerPage,
    ProximitySettings,
)
from chronovista.models.graph_connection import EdgeLayer, GraphEdge, GraphNode
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.neo4j_graph_repository import (
    EntityNotInGraphError,
    NeighborCandidate,
    SeedNeighbors,
    connection_rank,
)
from chronovista.services import proximity_service
from chronovista.services.connection_service import ConnectionService

ALL = frozenset(
    {
        EdgeLayer.VERIFIED,
        EdgeLayer.CATEGORY,
        EdgeLayer.CO_OCCURRENCE,
        EdgeLayer.PROXIMITY,
    }
)
GRAPH_ONLY = ALL - {EdgeLayer.PROXIMITY}


class _Graph:
    """A fake exported graph: entity → node key, and each seed key's neighbours."""

    def __init__(self) -> None:
        self.keys: dict[UUID, str] = {}
        self.node_of: dict[str, GraphNode] = {}
        self.reach: dict[str, dict[str, list[tuple[EdgeLayer, str, int]]]] = {}
        self.asked: list[list[str]] = []
        self.asked_layers: list[frozenset[EdgeLayer]] = []
        self.asked_maxcat: list[int | None] = []

    def entity(self, name: str) -> UUID:
        entity_id = uuid4()
        key = f"elem-{name}"
        self.keys[entity_id] = key
        self.node_of[key] = GraphNode(entity_id=entity_id, name=name, label="Person")
        return entity_id

    def category(self, name: str) -> str:
        key = f"cat-{name}"
        self.node_of[key] = GraphNode(
            name=name, label="Category", is_bridge=True, specificity=1.0
        )
        return key

    def link(
        self,
        seed: UUID,
        neighbor: str,
        layer: EdgeLayer = EdgeLayer.VERIFIED,
        rtype: str = "MEMBER_OF",
        size: int = 0,
    ) -> None:
        self.reach.setdefault(self.keys[seed], {}).setdefault(neighbor, []).append(
            (layer, rtype, size)
        )

    async def nodes_for_entities(
        self, entity_ids: list[UUID]
    ) -> dict[UUID, tuple[str, GraphNode]]:
        return {
            e: (self.keys[e], self.node_of[self.keys[e]])
            for e in entity_ids
            if e in self.keys
        }

    async def seed_neighbors(
        self,
        seed_keys: list[str],
        *,
        layers: frozenset[EdgeLayer],
        max_category_size: int | None,
    ) -> SeedNeighbors:
        self.asked.append(list(seed_keys))
        self.asked_layers.append(layers)
        self.asked_maxcat.append(max_category_size)
        # Deliberately no PROXIMITY subtraction here: the tests assert the service never asks.
        wanted = layers
        result = SeedNeighbors()
        for seed in seed_keys:
            by_neighbor: dict[str, list[GraphEdge]] = {}
            for neighbor, links in self.reach.get(seed, {}).items():
                for layer, rtype, size in links:
                    if layer not in wanted:
                        continue
                    by_neighbor.setdefault(neighbor, []).append(
                        GraphEdge(
                            source_key=seed,
                            target_key=neighbor,
                            edge_type=rtype,
                            layer=layer,
                        )
                    )
                    if neighbor in seed_keys:
                        continue
                    result.nodes[neighbor] = self.node_of[neighbor]
                    candidate = NeighborCandidate(
                        node_key=neighbor, layer=layer, sort_size=size
                    )
                    held = result.best.get(neighbor)
                    if held is None or connection_rank(candidate) < connection_rank(
                        held
                    ):
                        result.best[neighbor] = candidate
            result.edges[seed] = by_neighbor
        return result


# The `limit` each `entity_partners` call received in the current test.
transcript_calls: list[list[int | None]] = []


@pytest.fixture
def transcript(monkeypatch: pytest.MonkeyPatch) -> dict[UUID, list[ProximityPartner]]:
    """Each seed's matched transcript partners, as `entity_partners` would return them."""
    partners: dict[UUID, list[ProximityPartner]] = {}
    calls: list[int | None] = []

    async def entity_partners(
        session: Any,
        *,
        entity_id: UUID,
        settings: ProximitySettings,
        limit: int | None,
        offset: int = 0,
    ) -> ProximityPartnerPage:
        calls.append(limit)
        items = partners.get(entity_id, [])
        return ProximityPartnerPage(
            summary=ProximityLayerSummary(
                entity_id=entity_id,
                settings=settings,
                state="partners" if items else "no_partner_in_window",
                at_window=len(items),
                matched=len(items),
                shown=len(items),
            ),
            items=items,
            limit=max(1, len(items)),
            total=len(items),
        )

    async def live_summaries(
        self: Any, session: Any, ids: list[UUID]
    ) -> dict[UUID, tuple[str, str]]:
        return dict.fromkeys(ids, ("Quade Marlowe", "person"))

    monkeypatch.setattr(proximity_service, "entity_partners", entity_partners)
    monkeypatch.setattr(NamedEntityRepository, "live_summaries", live_summaries)
    transcript_calls[:] = [calls]
    return partners


def _tx(
    partner: UUID,
    videos: int,
    *,
    gap: float = 3.0,
    name: str = "Partner",
    verdict: Any = None,
    updating: bool = False,
) -> ProximityPartner:
    return ProximityPartner(
        entity_id=partner,
        name=name,
        entity_type="person",
        node_key=f"entity:{partner}",
        video_count=videos,
        closest_gap_seconds=gap,
        verdict=verdict,
        updating=updating,
    )


async def _shared(
    graph: _Graph, a: UUID, b: UUID, layers: frozenset[EdgeLayer] = ALL
) -> list[tuple[str, int, int]]:
    page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
        [a, b],
        session=object(),  # type: ignore[arg-type]
        layers=layers,
        max_category_size=500,
        proximity=ProximitySettings(),
    )
    return [
        (p.node.name, p.to_a.transcript_videos, p.to_b.transcript_videos)
        for p in page.items
    ]


@pytest.mark.asyncio
class TestTheSharedSet:
    async def test_two_connections_on_different_layers_make_a_partner_shared(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        p = graph.entity("Org Mixed")
        graph.link(a, graph.keys[p])  # verified to A
        transcript[b] = [_tx(p, 4)]  # transcript to B
        assert await _shared(graph, a, b) == [("Org Mixed", 0, 4)]

    async def test_a_partner_of_one_seed_only_is_not_shared(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        only_a, both = graph.entity("Only A"), graph.entity("Both")
        graph.link(a, graph.keys[only_a])
        graph.link(a, graph.keys[both])
        graph.link(b, graph.keys[both], EdgeLayer.CO_OCCURRENCE, "CO_OCCURS_TITLE")
        transcript[a] = [_tx(only_a, 9)]
        assert [name for name, *_ in await _shared(graph, a, b)] == ["Both"]

    async def test_a_shared_category_is_a_partner(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        cat = graph.category("Shared Category")
        graph.link(a, cat, EdgeLayer.CATEGORY, "IN_CATEGORY", 40)
        graph.link(b, cat, EdgeLayer.CATEGORY, "IN_CATEGORY", 40)
        assert await _shared(graph, a, b) == [("Shared Category", 0, 0)]

    async def test_the_seeds_are_never_partners_of_each_other(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        graph.link(a, graph.keys[b])
        graph.link(b, graph.keys[a])
        transcript[a] = [_tx(b, 5)]
        transcript[b] = [_tx(a, 5)]
        assert await _shared(graph, a, b) == []

    async def test_a_side_hidden_by_a_filter_keeps_its_other_visible_connection(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        # The relationship filter hid the transcript pair on B's side (entity_partners did
        # not return it); the verified edge to B is still a visible connection.
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        kept, lost = graph.entity("Kept"), graph.entity("Lost")
        graph.link(b, graph.keys[kept])
        transcript[a] = [_tx(kept, 3), _tx(lost, 3)]
        assert await _shared(graph, a, b) == [("Kept", 3, 0)]

    async def test_transcript_only_partners_outside_the_graph_are_shared(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        outside = uuid4()  # not in the exported graph
        transcript[a] = [_tx(outside, 2, name="Outside")]
        transcript[b] = [_tx(outside, 6, name="Outside")]
        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=ALL,
            max_category_size=500,
            proximity=ProximitySettings(),
        )
        (partner,) = page.items
        assert partner.node_key == f"entity:{outside}"
        assert (partner.to_a.transcript_videos, partner.to_b.transcript_videos) == (
            2,
            6,
        )

    async def test_the_complete_transcript_set_is_read(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        await _shared(graph, a, b)
        assert transcript_calls[0] == [None, None]

    async def test_a_seed_outside_the_graph_discloses_the_graph_layers(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a = graph.entity("Seed A")
        b = uuid4()  # live in the library, absent from the export
        p = graph.entity("Org Mixed")
        graph.link(a, graph.keys[p])
        transcript[b] = [_tx(p, 2)]
        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=ALL,
            max_category_size=500,
            proximity=ProximitySettings(),
        )
        assert set(page.summary.unavailable_layers) == GRAPH_ONLY
        assert [p.node.name for p in page.items] == ["Org Mixed"]

    async def test_a_seed_that_is_not_live_discloses_the_transcript_layer(
        self,
        transcript: dict[UUID, list[ProximityPartner]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")

        async def only_a_is_live(
            self: Any, session: Any, ids: list[UUID]
        ) -> dict[UUID, tuple[str, str]]:
            return {a: ("Quade Marlowe", "person")}

        monkeypatch.setattr(NamedEntityRepository, "live_summaries", only_a_is_live)
        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=ALL,
            max_category_size=500,
            proximity=ProximitySettings(),
        )
        assert page.summary.unavailable_layers == [EdgeLayer.PROXIMITY]

    async def test_without_the_graph_nothing_is_read_from_it(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        p = graph.entity("Partner P")
        transcript[a] = [_tx(p, 2)]
        transcript[b] = [_tx(p, 3)]
        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=frozenset({EdgeLayer.PROXIMITY}),
            max_category_size=500,
            proximity=ProximitySettings(),
            use_graph=False,
        )
        assert graph.asked == []
        assert [item.node_key for item in page.items] == [f"entity:{p}"]

    async def test_the_graph_is_asked_for_graph_layers_and_the_category_limit(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=ALL,
            max_category_size=77,
            proximity=ProximitySettings(),
        )
        assert graph.asked_layers == [GRAPH_ONLY]
        assert graph.asked_maxcat == [77]

    async def test_a_seed_in_neither_store_is_refused(
        self,
        transcript: dict[UUID, list[ProximityPartner]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        graph = _Graph()
        a = graph.entity("Seed A")
        unknown = uuid4()  # in neither the graph nor the library

        async def only_a_is_live(
            self: Any, session: Any, ids: list[UUID]
        ) -> dict[UUID, tuple[str, str]]:
            return {a: ("Quade Marlowe", "person")}

        monkeypatch.setattr(NamedEntityRepository, "live_summaries", only_a_is_live)
        with pytest.raises(EntityNotInGraphError):
            await _shared(graph, a, unknown)

    async def test_two_identical_seeds_are_refused(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a = graph.entity("Seed A")
        with pytest.raises(ValueError, match="two different seeds"):
            await _shared(graph, a, a)


@pytest.mark.asyncio
class TestTranscriptValues:
    async def test_values_are_taken_verbatim_from_the_partner_read(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        p = graph.entity("Partner P")
        transcript[a] = [_tx(p, 3, gap=7.5, verdict="coincidence", updating=True)]
        transcript[b] = [_tx(p, 8, gap=1.0)]
        page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
            [a, b],
            session=object(),  # type: ignore[arg-type]
            layers=ALL,
            max_category_size=500,
            proximity=ProximitySettings(),
        )
        (partner,) = page.items
        (edge_a,) = [e for e in partner.to_a.edges if e.proximity is not None]
        assert edge_a.proximity is not None
        assert edge_a.proximity.video_count == 3
        assert edge_a.proximity.closest_gap_seconds == 7.5
        assert edge_a.proximity.verdict == "coincidence"
        assert edge_a.proximity.updating is True
        assert partner.node_key == graph.keys[p]


@pytest.mark.asyncio
class TestOrder:
    async def test_the_weaker_transcript_side_orders_first(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        lopsided, balanced = graph.entity("Lopsided"), graph.entity("Balanced")
        transcript[a] = [_tx(lopsided, 20), _tx(balanced, 5)]
        transcript[b] = [_tx(lopsided, 1), _tx(balanced, 4)]
        assert [n for n, *_ in await _shared(graph, a, b)] == ["Balanced", "Lopsided"]

    async def test_then_the_strongest_other_connection_then_name(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        verified, co_occ = graph.entity("Zed Verified"), graph.entity("Ann CoOccur")
        broad, narrow = graph.category("Broad"), graph.category("Narrow")
        for seed in (a, b):
            graph.link(seed, graph.keys[verified])
            graph.link(
                seed, graph.keys[co_occ], EdgeLayer.CO_OCCURRENCE, "CO_OCCURS_TITLE"
            )
            graph.link(seed, broad, EdgeLayer.CATEGORY, "IN_CATEGORY", 400)
            graph.link(seed, narrow, EdgeLayer.CATEGORY, "IN_CATEGORY", 12)
        assert [n for n, *_ in await _shared(graph, a, b)] == [
            "Zed Verified",
            "Narrow",
            "Broad",
            "Ann CoOccur",
        ]

    async def test_transcript_partners_come_before_graph_only_ones(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        tx, kb = graph.entity("Talked About"), graph.entity("Known Link")
        for seed in (a, b):
            graph.link(seed, graph.keys[kb])
        transcript[a] = [_tx(tx, 1)]
        transcript[b] = [_tx(tx, 1)]
        assert [n for n, *_ in await _shared(graph, a, b)] == [
            "Talked About",
            "Known Link",
        ]


class TestOrderProperty:
    """Hypothesis drives sync tests here, so the service runs through asyncio.run."""

    @settings(deadline=None, max_examples=40)
    @given(
        counts=st.lists(
            st.tuples(st.integers(1, 4), st.integers(1, 4)), min_size=1, max_size=8
        ),
        only_a=st.integers(0, 3),
        seed=st.integers(0, 10_000),
    )
    def test_order_is_total_and_the_set_is_the_intersection(
        self, counts: list[tuple[int, int]], only_a: int, seed: int
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        shared = [graph.entity(f"Shared {i:02}") for i in range(len(counts))]
        extra = [graph.entity(f"Extra {i:02}") for i in range(only_a)]
        side_a = [
            _tx(p, ca, name=f"S{i}")
            for i, (p, (ca, _)) in enumerate(zip(shared, counts, strict=True))
        ]
        side_b = [
            _tx(p, cb, name=f"S{i}")
            for i, (p, (_, cb)) in enumerate(zip(shared, counts, strict=True))
        ]
        side_a += [_tx(p, 1) for p in extra]

        async def run(order_seed: int) -> list[str]:
            rng = random.Random(order_seed)
            pages = {a: side_a[:], b: side_b[:]}
            for items in pages.values():
                rng.shuffle(items)

            async def entity_partners(
                session: Any,
                *,
                entity_id: UUID,
                settings: Any,
                limit: Any,
                offset: int = 0,
            ) -> ProximityPartnerPage:
                items = pages[entity_id]
                return ProximityPartnerPage(
                    summary=ProximityLayerSummary(
                        entity_id=entity_id, settings=settings, state="partners"
                    ),
                    items=items,
                    limit=max(1, len(items)),
                    total=len(items),
                )

            async def live(
                self: Any, session: Any, ids: list[UUID]
            ) -> dict[UUID, tuple[str, str]]:
                return dict.fromkeys(ids, ("Quade Marlowe", "person"))

            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(proximity_service, "entity_partners", entity_partners)
                mp.setattr(NamedEntityRepository, "live_summaries", live)
                page = await ConnectionService(graph).shared_partners(  # type: ignore[arg-type]
                    [a, b],
                    session=object(),  # type: ignore[arg-type]
                    layers=ALL,
                    max_category_size=500,
                    proximity=ProximitySettings(),
                )
            return [p.node_key for p in page.items]

        first, second = asyncio.run(run(seed)), asyncio.run(run(seed + 1))
        assert first == second
        assert set(first) == {graph.keys[p] for p in shared}
        mins = {graph.keys[p]: min(c) for p, c in zip(shared, counts, strict=True)}
        assert [mins[k] for k in first] == sorted(mins.values(), reverse=True)


@pytest.mark.asyncio
class TestSharedNeighborhood:
    async def test_draws_the_seeds_and_the_first_shared_partners_only(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        partners = [graph.entity(f"Partner {i:02}") for i in range(5)]
        only_a = graph.entity("Only A")
        for seed in (a, b):
            for p in partners:
                graph.link(seed, graph.keys[p])
        graph.link(a, graph.keys[only_a])
        graph.link(a, graph.keys[b])
        graph.link(b, graph.keys[a])

        sg = await ConnectionService(graph).neighborhood(  # type: ignore[arg-type]
            [a, b],
            limit=3,
            layers=GRAPH_ONLY,
            session=object(),  # type: ignore[arg-type]
            shared=True,
        )

        drawn = {n.node.name for n in sg.nodes}
        assert drawn == {"Seed A", "Seed B", "Partner 00", "Partner 01", "Partner 02"}
        assert sg.shared is not None
        assert (sg.shared.total, sg.shared.shown) == (5, 3)
        assert sg.truncated is True and sg.total_available == 5
        assert sg.shared_first_page is not None
        assert [p.node.name for p in sg.shared_first_page] == [
            "Partner 00",
            "Partner 01",
            "Partner 02",
        ]
        seeds = {graph.keys[a], graph.keys[b]}
        assert all(e.source_key in seeds or e.target_key in seeds for e in sg.edges)
        direct = [e for e in sg.edges if {e.source_key, e.target_key} == seeds]
        assert len(direct) == 1  # the seeds' edge once, not once from each side

    async def test_the_ceiling_is_reported_when_the_seeds_fill_it(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a, b = graph.entity("Seed A"), graph.entity("Seed B")
        p = graph.entity("Partner P")
        for seed in (a, b):
            graph.link(seed, graph.keys[p])
        sg = await ConnectionService(graph).neighborhood(  # type: ignore[arg-type]
            [a, b],
            limit=1,
            ceiling=2,
            layers=GRAPH_ONLY,
            session=object(),  # type: ignore[arg-type]
            shared=True,
        )
        assert {n.node.name for n in sg.nodes} == {"Seed A", "Seed B"}
        assert sg.at_ceiling is True
        assert sg.shared is not None and (sg.shared.total, sg.shared.shown) == (1, 0)

    async def test_shared_needs_exactly_two_seeds(
        self, transcript: dict[UUID, list[ProximityPartner]]
    ) -> None:
        graph = _Graph()
        a = graph.entity("Seed A")
        with pytest.raises(ValueError, match="two different seeds"):
            await ConnectionService(graph).neighborhood(  # type: ignore[arg-type]
                [a],
                layers=GRAPH_ONLY,
                session=object(),  # type: ignore[arg-type]
                shared=True,
            )
