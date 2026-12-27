"""`seed_neighbors` against a real graph (Feature 127, analyze K4).

Skipped like ``test_neighborhood.py`` when the configured graph is unreachable or empty (CI, or
a native run without a loaded dev graph). Run locally with
``NEO4J_URI=bolt://localhost:7688 NEO4J_USER=neo4j NEO4J_PWD=dev_password``.

The seed pair is discovered by structural query and referred to only by id: no entity names or
QIDs in this committed file (R1). The expected set is computed by an independent Cypher match,
not by the code under test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from neo4j.exceptions import DriverError, Neo4jError

from chronovista.graph import GraphUnavailableError, Neo4jClient
from chronovista.models.graph_connection import EdgeLayer
from chronovista.repositories.neo4j_graph_repository import (
    Neo4jGraphRepository,
    SeedNeighbors,
)

pytestmark = pytest.mark.asyncio

_MAXCAT = 500
_ALL_GRAPH_LAYERS = frozenset(
    {EdgeLayer.VERIFIED, EdgeLayer.CATEGORY, EdgeLayer.CO_OCCURRENCE}
)

# Two entities that share at least one category under the size limit and at least one entity.
_PAIR_SHARING_A_CATEGORY = (
    "MATCH (a:Entity)-[:IN_CATEGORY]->(c:Category)<-[:IN_CATEGORY]-(b:Entity) "
    "WHERE a.entityId < b.entityId AND (c.globalSize IS NULL OR c.globalSize <= $maxcat) "
    "AND EXISTS { MATCH (a)--(m:Entity)--(b) } "
    "RETURN a.entityId AS a, b.entityId AS b, elementId(a) AS ak, elementId(b) AS bk "
    "LIMIT 1"
)

# The independent count: every node adjacent to both seeds through a drawable edge, with the
# neighbourhood's node rule (entity, category under the limit, or Wikidata item).
_COMMON = (
    "MATCH (a) WHERE elementId(a) = $ak MATCH (b) WHERE elementId(b) = $bk "
    "MATCH (a)-[r1]-(n)-[r2]-(b) "
    "WHERE (n:Entity OR n:Category OR n:WikidataItem) AND n <> a AND n <> b "
    "AND type(r1) <> 'CO_OCCURS_TRANSCRIPT' AND type(r2) <> 'CO_OCCURS_TRANSCRIPT' "
    "AND (NOT n:Category OR n.globalSize IS NULL OR n.globalSize <= $maxcat) "
    "RETURN DISTINCT elementId(n) AS k"
)


@pytest.fixture
async def client() -> AsyncIterator[Neo4jClient]:
    graph = Neo4jClient.from_settings()
    try:
        async with graph.session() as session:
            await (await session.run("RETURN 1 AS ok")).single()
    except (GraphUnavailableError, Neo4jError, DriverError) as exc:
        await graph.close()
        pytest.skip(f"Neo4j graph unavailable or not usable ({type(exc).__name__})")
    try:
        yield graph
    finally:
        await graph.close()


async def _pair(graph: Neo4jClient) -> tuple[UUID, UUID, str, str] | None:
    async with graph.session() as session:
        record = await (
            await session.run(_PAIR_SHARING_A_CATEGORY, maxcat=_MAXCAT)
        ).single()
    if record is None:
        return None
    return UUID(record["a"]), UUID(record["b"]), record["ak"], record["bk"]


async def _common(graph: Neo4jClient, ak: str, bk: str) -> set[str]:
    async with graph.session() as session:
        result = await session.run(_COMMON, ak=ak, bk=bk, maxcat=_MAXCAT)
        return {record["k"] async for record in result}


def _graph_shared(neighbors: SeedNeighbors, ak: str, bk: str) -> set[str]:
    return (set(neighbors.edges[ak]) & set(neighbors.edges[bk])) - {ak, bk}


# A pair sharing a category over the size limit, to see the limit applied.
_PAIR_SHARING_A_BIG_CATEGORY = (
    "MATCH (a:Entity)-[:IN_CATEGORY]->(c:Category)<-[:IN_CATEGORY]-(b:Entity) "
    "WHERE a.entityId < b.entityId AND c.globalSize > $maxcat "
    "RETURN elementId(a) AS ak, elementId(b) AS bk, elementId(c) AS ck LIMIT 1"
)


class TestSeedNeighborsOnTheRealGraph:
    async def test_the_graph_overlap_equals_an_independent_common_neighbour_match(
        self, client: Neo4jClient
    ) -> None:
        pair = await _pair(client)
        if pair is None:
            pytest.skip("no pair sharing a category and an entity in this graph")
        _, _, ak, bk = pair

        got = await Neo4jGraphRepository(client).seed_neighbors(
            [ak, bk], layers=_ALL_GRAPH_LAYERS, max_category_size=_MAXCAT
        )

        shared = _graph_shared(got, ak, bk)
        assert shared == await _common(client, ak, bk)
        assert any(got.nodes[key].label == "Category" for key in shared)

    async def test_every_edge_joins_its_seed_to_that_neighbour(
        self, client: Neo4jClient
    ) -> None:
        pair = await _pair(client)
        if pair is None:
            pytest.skip("no pair sharing a category and an entity in this graph")
        _, _, ak, bk = pair

        got = await Neo4jGraphRepository(client).seed_neighbors(
            [ak, bk], layers=_ALL_GRAPH_LAYERS, max_category_size=_MAXCAT
        )

        for seed in (ak, bk):
            assert got.edges[seed]
            for neighbor, edges in got.edges[seed].items():
                assert edges
                # Oriented as the mesh read orients them: smaller element id first.
                assert all(
                    {e.source_key, e.target_key} == {seed, neighbor}
                    and e.source_key < e.target_key
                    for e in edges
                )

    async def test_a_category_over_the_size_limit_is_left_out(
        self, client: Neo4jClient
    ) -> None:
        async with client.session() as session:
            record = await (
                await session.run(_PAIR_SHARING_A_BIG_CATEGORY, maxcat=_MAXCAT)
            ).single()
        if record is None:
            pytest.skip("no pair sharing a category over the limit in this graph")
        ak, bk, ck = record["ak"], record["bk"], record["ck"]
        repo = Neo4jGraphRepository(client)

        limited = await repo.seed_neighbors(
            [ak, bk], layers=_ALL_GRAPH_LAYERS, max_category_size=_MAXCAT
        )
        unlimited = await repo.seed_neighbors(
            [ak, bk], layers=_ALL_GRAPH_LAYERS, max_category_size=None
        )

        assert ck not in _graph_shared(limited, ak, bk)
        assert ck in _graph_shared(unlimited, ak, bk)
