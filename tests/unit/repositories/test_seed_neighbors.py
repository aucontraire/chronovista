"""`seed_neighbors`: each seed's complete neighbours in the exported graph (Feature 127).

The query method it uses (`_neighbor_edges`) is replaced by a stub returning rows shaped as
the real Cypher returns them, so this tests what the method does with them: the layer filter,
bridges, direction, the best connection and the seeds' direct edges. The real graph is
exercised by `tests/integration/graph/test_shared_neighbors.py`, and this stub is
mutation-verified (quickstart §2). Names are placeholders (R1).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from chronovista.models.graph_connection import EdgeLayer
from chronovista.repositories.neo4j_graph_repository import Neo4jGraphRepository

pytestmark = pytest.mark.asyncio

A, B = "elem-a", "elem-b"


def _row(
    rtype: str,
    n_elem: str,
    *,
    name: str,
    layer: str | None = "wikidata",
    entity: bool = True,
    size: int | None = None,
    label: str = "Person",
    seed_is_start: bool = True,
) -> dict[str, Any]:
    return {
        "rtype": rtype,
        "rlayer": layer,
        "n_elem": n_elem,
        "s_src": seed_is_start,
        "n_entity_id": str(uuid4()) if entity else None,
        "n_name": name,
        "n_globalsize": size,
        "n_label": label,
    }


def _category(n_elem: str, size: int) -> dict[str, Any]:
    return _row(
        "IN_CATEGORY",
        n_elem,
        name="Category " + n_elem,
        layer=None,
        entity=False,
        size=size,
        label="Category",
    )


class _Repo(Neo4jGraphRepository):
    def __init__(self, rows: dict[str, list[dict[str, Any]]]):
        super().__init__(client=None)  # type: ignore[arg-type]
        self._rows = rows
        self.asked: list[tuple[str, int | None]] = []

    async def _neighbor_edges(
        self, frontier: list[str], max_category_size: int | None
    ) -> list[dict[str, Any]]:
        assert len(frontier) == 1, "one read per seed"
        self.asked.append((frontier[0], max_category_size))
        return self._rows[frontier[0]]


def _fixture() -> _Repo:
    # Undirected reads: each seed sees the other, as the real graph returns them.
    return _Repo(
        {
            A: [
                _row("MEMBER_OF", "n-shared", name="Org Shared"),
                _category("c-shared", 40),
                _row("MEMBER_OF", "n-only-a", name="Org Only A"),
                _row("CO_OCCURS_TRANSCRIPT", "n-old", name="Old Edge", layer=None),
                _row("MEMBER_OF", B, name="Seed B"),
                _row("MEMBER_OF", A, name="Seed A"),  # a self-loop
            ],
            B: [
                _row(
                    "CO_OCCURS_TITLE",
                    "n-shared",
                    name="Org Shared",
                    layer=None,
                    seed_is_start=False,
                ),
                _category("c-shared", 40),
                _row("MEMBER_OF", "n-only-b", name="Org Only B"),
                _row("CO_OCCURS_TRANSCRIPT", "n-old", name="Old Edge", layer=None),
                _row("MEMBER_OF", A, name="Seed A", seed_is_start=False),
            ],
        }
    )


ALL = frozenset({EdgeLayer.VERIFIED, EdgeLayer.CATEGORY, EdgeLayer.CO_OCCURRENCE})


async def test_each_seed_gets_its_complete_visible_neighbours() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    assert set(got.edges[A]) == {"n-shared", "c-shared", "n-only-a", B}
    assert set(got.edges[B]) == {"n-shared", "c-shared", "n-only-b", A}


async def test_the_seeds_are_never_neighbour_nodes_and_a_self_loop_is_dropped() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    assert A not in got.nodes and B not in got.nodes
    assert A not in got.edges[A]
    assert A not in got.best and B not in got.best


async def test_the_seeds_direct_edge_is_kept_from_each_side() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    assert [e.edge_type for e in got.edges[A][B]] == ["MEMBER_OF"]
    assert [e.edge_type for e in got.edges[B][A]] == ["MEMBER_OF"]


async def test_a_hidden_layer_contributes_nothing() -> None:
    got = await _fixture().seed_neighbors(
        [A, B],
        layers=frozenset({EdgeLayer.VERIFIED, EdgeLayer.CATEGORY}),
        max_category_size=500,
    )
    assert "n-shared" not in got.edges[B]
    assert "n-shared" in got.edges[A]


async def test_the_old_same_video_edge_never_counts() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    assert "n-old" not in got.edges[A] and "n-old" not in got.edges[B]
    assert "n-old" not in got.nodes


async def test_a_shared_category_is_a_bridge_with_its_specificity() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    category = got.nodes["c-shared"]
    assert category.is_bridge and category.entity_id is None
    assert category.label == "Category" and category.specificity is not None


async def test_edges_carry_the_layer_and_the_stored_direction() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    (to_b,) = got.edges[B]["n-shared"]
    assert to_b.layer is EdgeLayer.CO_OCCURRENCE
    assert (to_b.source_key, to_b.target_key, to_b.forward) == (B, "n-shared", False)


async def test_edges_are_oriented_as_the_mesh_read_orients_them() -> None:
    # Smaller element id first, `forward` the stored direction from it, so a relationship has
    # one identity in the shared and the full view ("c-shared" sorts before "elem-a").
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    (to_a,) = got.edges[A]["c-shared"]
    assert (to_a.source_key, to_a.target_key) == ("c-shared", A)
    assert to_a.forward is False  # stored A -> category, read from the category's end


async def test_the_best_connection_is_the_strongest_to_either_seed() -> None:
    got = await _fixture().seed_neighbors([A, B], layers=ALL, max_category_size=500)
    # n-shared is verified to A and co-occurrence to B: verified wins.
    assert got.best["n-shared"].layer is EdgeLayer.VERIFIED
    assert got.best["c-shared"].layer is EdgeLayer.CATEGORY
    assert got.best["c-shared"].sort_size == 40


async def test_the_category_size_limit_is_passed_to_every_read() -> None:
    repo = _fixture()
    await repo.seed_neighbors([A, B], layers=ALL, max_category_size=77)
    assert repo.asked == [(A, 77), (B, 77)]


async def test_no_graph_layer_requested_reads_nothing() -> None:
    repo = _fixture()
    got = await repo.seed_neighbors(
        [A, B], layers=frozenset({EdgeLayer.PROXIMITY}), max_category_size=500
    )
    assert got.edges == {} and got.nodes == {}
    assert repo.asked == []
