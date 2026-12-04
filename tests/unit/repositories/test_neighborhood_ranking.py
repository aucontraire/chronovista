"""Mutation-verified tests for the Explore neighborhood cap-ranking (Feature 115, FR-004/SC-005).

The load-bearing guarantee: when the node cap binds, co-occurrence neighbors are dropped
BEFORE verified / category ones. These test the pure ``rank_and_cap_neighbors`` core directly,
so the guarantee holds without a live graph. Node keys are synthetic (no library content).
Mutation check: swap _LAYER_RANK so co-occurrence sorts first, and
``test_co_occurrence_dropped_first`` fails.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

from chronovista.models.graph_connection import EdgeLayer, GraphNode
from chronovista.repositories.neo4j_graph_repository import (
    NeighborCandidate,
    Neo4jGraphRepository,
    rank_and_cap_neighbors,
)
from chronovista.services.connection_service import (
    cap_proximity_partners,
    proximity_edge_key,
)


def _c(
    key: str, layer: EdgeLayer, sort_size: int = 0, name: str = ""
) -> NeighborCandidate:
    return NeighborCandidate(
        node_key=key, layer=layer, sort_size=sort_size, name=name or key
    )


def test_co_occurrence_dropped_first_when_cap_binds() -> None:
    # 2 verified + 2 co-occurrence, room for only 2 neighbors (limit 3, 1 seed) → the two
    # verified survive, both co-occurrence are dropped (FR-004/SC-005).
    candidates = [
        _c("v1", EdgeLayer.VERIFIED),
        _c("v2", EdgeLayer.VERIFIED),
        _c("co1", EdgeLayer.CO_OCCURRENCE),
        _c("co2", EdgeLayer.CO_OCCURRENCE),
    ]
    kept, truncated, total = rank_and_cap_neighbors(
        candidates, seed_count=1, limit=3, ceiling=250
    )
    assert set(kept) == {"v1", "v2"}
    assert truncated is True
    assert total == 4


def test_category_kept_over_co_occurrence() -> None:
    candidates = [_c("cat", EdgeLayer.CATEGORY), _c("co", EdgeLayer.CO_OCCURRENCE)]
    kept, _, _ = rank_and_cap_neighbors(candidates, seed_count=1, limit=2, ceiling=250)
    assert kept == ["cat"]


def test_more_specific_category_first() -> None:
    # smaller sort_size (globalSize) = more specific = kept first within the category layer
    candidates = [
        _c("broad", EdgeLayer.CATEGORY, sort_size=900),
        _c("specific", EdgeLayer.CATEGORY, sort_size=10),
    ]
    kept, _, _ = rank_and_cap_neighbors(candidates, seed_count=1, limit=2, ceiling=250)
    assert kept == ["specific"]


def test_dedupe_keeps_best_rank() -> None:
    # same neighbor seen as both a verified and a co-occurrence edge → deduped to verified.
    candidates = [
        _c("n", EdgeLayer.CO_OCCURRENCE),
        _c("n", EdgeLayer.VERIFIED),
    ]
    kept, truncated, total = rank_and_cap_neighbors(
        candidates, seed_count=1, limit=10, ceiling=250
    )
    assert kept == ["n"]
    assert total == 1
    assert truncated is False


def test_ceiling_caps_below_limit() -> None:
    candidates = [_c(f"v{i}", EdgeLayer.VERIFIED, name=f"v{i:02d}") for i in range(20)]
    kept, truncated, total = rank_and_cap_neighbors(
        candidates, seed_count=2, limit=60, ceiling=5
    )
    assert len(kept) == 3  # ceiling 5 - 2 seeds
    assert truncated is True
    assert total == 20


def test_not_truncated_when_all_fit() -> None:
    candidates = [_c("v1", EdgeLayer.VERIFIED), _c("cat", EdgeLayer.CATEGORY)]
    kept, truncated, total = rank_and_cap_neighbors(
        candidates, seed_count=1, limit=60, ceiling=250
    )
    assert set(kept) == {"v1", "cat"}
    assert truncated is False
    assert total == 2


class TestProximityQuota:
    """Feature 123 (FR-019, research R4): the transcript layer has its own quota.

    The other layers are capped by ``rank_and_cap_neighbors`` with their own limit and order,
    unchanged. Proximity partners are a separate, already-ordered list per explored entity.
    When the union would pass the ceiling, the proximity quota shrinks first, but never below
    ``floor``, which the caller sizes (at most ``min(proximity_limit, limit)``). Node keys are
    synthetic.
    """

    def test_each_explored_entity_gets_its_own_quota(self) -> None:
        kept, shrunk = cap_proximity_partners(
            [["p1", "p2", "p3"], ["q1", "q2", "q3"]],
            graph_keys={"s1", "s2"},
            quota=2,
            floor=1,
            ceiling=250,
        )
        assert kept == [["p1", "p2"], ["q1", "q2"]]
        assert shrunk is False

    def test_a_partner_already_in_the_graph_is_one_node(self) -> None:
        # "g1" is both a graph neighbour and a transcript partner: the union counts it once,
        # so a ceiling that fits only with the overlap counted once is not shrunk.
        kept, shrunk = cap_proximity_partners(
            [["g1", "p1"]], graph_keys={"s1", "g1"}, quota=2, floor=1, ceiling=3
        )
        assert (kept, shrunk) == ([["g1", "p1"]], False)

    def test_the_ceiling_shrinks_the_proximity_quota_first(self) -> None:
        graph = {f"g{n}" for n in range(6)}
        kept, shrunk = cap_proximity_partners(
            [[f"p{n}" for n in range(5)]], graph_keys=graph, quota=5, floor=1, ceiling=8
        )
        assert kept == [["p0", "p1"]]  # 6 graph nodes + 2 partners = the ceiling
        assert shrunk is True
        assert not graph & set(kept[0])  # the shrink only ever drops partners

    def test_the_quota_never_shrinks_below_its_floor(self) -> None:
        kept, shrunk = cap_proximity_partners(
            [[f"p{n}" for n in range(5)]],
            graph_keys={f"g{n}" for n in range(10)},
            quota=5,
            floor=3,
            ceiling=8,
        )
        assert kept == [["p0", "p1", "p2"]]
        assert shrunk is True

    def test_a_quota_already_at_its_floor_is_not_shrunk_by_the_ceiling(self) -> None:
        # proximity_limit 2 below limit 60 makes the floor min(2, 60) = 2: under ceiling
        # pressure the quota stays at 2 rather than dropping toward 0.
        kept, shrunk = cap_proximity_partners(
            [["p1", "p2", "p3"]],
            graph_keys={f"g{n}" for n in range(9)},
            quota=2,
            floor=2,
            ceiling=10,
        )
        assert (kept, shrunk) == ([["p1", "p2"]], False)

    def test_two_explored_partners_of_each_other_are_one_edge(self) -> None:
        a, b = uuid4(), uuid4()
        assert proximity_edge_key(a, b) == proximity_edge_key(b, a)
        assert proximity_edge_key(a, b) == tuple(sorted((a, b)))


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def __aiter__(self) -> AsyncIterator[dict[str, object]]:
        async def gen() -> AsyncIterator[dict[str, object]]:
            for row in self._rows:
                yield row

        return gen()


class _Session:
    """Answers the neighbour fetch and the mesh read; every row is synthetic."""

    def __init__(self, seed: str) -> None:
        self._seed = seed

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def run(self, query: str, **_: object) -> _Result:
        def neighbour(rtype: str, key: str) -> dict[str, object]:
            return {
                "rtype": rtype,
                "rlayer": None,
                "n_elem": key,
                "n_entity_id": uuid4(),
                "n_name": key,
                "n_globalsize": None,
                "n_label": "person",
            }

        def mesh(rtype: str, key: str) -> dict[str, object]:
            return {
                "a_elem": self._seed,
                "b_elem": key,
                "rtype": rtype,
                "rlayer": None,
                "a_src": True,
            }

        if "a_elem" in query:
            return _Result(
                [
                    mesh("CO_OCCURS_TRANSCRIPT", "n-tags"),
                    mesh("CO_OCCURS_TAGS", "n-tags"),
                ]
            )
        return _Result(
            [
                neighbour("CO_OCCURS_TRANSCRIPT", "n-transcript"),
                neighbour("CO_OCCURS_TAGS", "n-tags"),
            ]
        )


class _Client:
    def __init__(self, seed: str) -> None:
        self._seed = seed

    def session(self) -> _Session:
        return _Session(self._seed)


async def test_explore_never_draws_the_same_video_transcript_edge() -> None:
    """FR-002: the old transcript edge is dropped from BOTH the neighbour fetch (so it adds no
    node) and the mesh among kept nodes (so it adds no edge between nodes kept for another
    reason). Mutation check: remove either ``EXPLORE_EXCLUDED_EDGE_TYPES`` test and this fails.
    """
    seed = uuid4()
    repo = Neo4jGraphRepository(_Client("n-seed"))  # type: ignore[arg-type]
    sub = await repo.neighborhood(
        [seed],
        layers=frozenset({EdgeLayer.CO_OCCURRENCE}),
        seed_nodes={seed: ("n-seed", GraphNode(entity_id=seed, name="s", label="x"))},
    )
    assert {n.node_key for n in sub.nodes} == {"n-seed", "n-tags"}
    assert [e.edge_type for e in sub.edges] == ["CO_OCCURS_TAGS"]
