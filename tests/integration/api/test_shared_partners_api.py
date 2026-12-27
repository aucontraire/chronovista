"""Contract tests for the shared view (Feature 127): `GET /graph/neighborhood?shared=true` and
`GET /graph/shared-partners`.

The exported graph is a FAKE repository (``dependency_overrides``), as in
``test_graph_neighborhood_api.py``; transcript partners are committed Postgres rows read by the
app's own sessions. Entity ids are synthetic and names are factory placeholders (R1).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chronovista.api.deps import require_auth
from chronovista.api.main import app
from chronovista.api.routers.graph import get_graph_repository
from chronovista.graph import GraphUnavailableError
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphNode,
    GraphSubgraph,
    SubgraphNode,
)
from chronovista.repositories.neo4j_graph_repository import SeedNeighbors
from tests.factories.proximity_seed import CommittedWorld

pytestmark = pytest.mark.asyncio


class _FakeRepo:
    """The graph calls the shared view and the plain neighbourhood make; nothing in the graph."""

    def __init__(self, *, servable: bool = True, down: bool = False) -> None:
        self._servable = servable
        self._down = down
        self.lookups = 0

    async def is_servable(self) -> bool:
        if self._down:
            raise GraphUnavailableError("graph down")
        return self._servable

    async def nodes_for_entities(
        self, entity_ids: list[UUID]
    ) -> dict[UUID, tuple[str, GraphNode]]:
        self.lookups += 1
        if self._down:
            raise GraphUnavailableError("graph down")
        return {}

    async def seed_neighbors(self, seed_keys: list[str], **_: Any) -> SeedNeighbors:
        return SeedNeighbors()

    async def neighborhood(self, seeds: list[UUID], **_: Any) -> GraphSubgraph:
        return GraphSubgraph(
            nodes=[
                SubgraphNode(
                    node_key=f"n-{seed}", node=GraphNode(entity_id=seed, name="Seed")
                )
                for seed in seeds
            ],
            seeds=list(seeds),
            total_available=len(seeds),
        )


@pytest.fixture
async def world(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[CommittedWorld]:
    w = CommittedWorld(integration_session_factory)
    try:
        yield w
    finally:
        await w.cleanup()


@pytest.fixture
async def client(async_client: AsyncClient) -> AsyncIterator[AsyncClient]:
    """The integration client (the app reads the test database), with a fake graph."""
    app.dependency_overrides[get_graph_repository] = lambda: _FakeRepo()
    app.dependency_overrides[require_auth] = lambda: None
    try:
        yield async_client
    finally:
        app.dependency_overrides.pop(get_graph_repository, None)
        app.dependency_overrides.pop(require_auth, None)


async def _three_shared(world: CommittedWorld) -> tuple[UUID, UUID, list[UUID]]:
    a, b = await world.pair()
    shared = [await world.entity() for _ in range(3)]
    for count, p in enumerate(shared, start=1):
        for _ in range(count):
            await world.comentions(a, p, [(10.0, 12.0)])
            await world.comentions(b, p, [(10.0, 12.0)])
    lonely = await world.entity()
    await world.comentions(a, lonely, [(10.0, 12.0)])
    return a, b, shared


def _params(seeds: list[UUID], **extra: Any) -> list[tuple[str, str]]:
    return [("seed", str(s)) for s in seeds] + [(k, str(v)) for k, v in extra.items()]


class TestSharedNeighborhood:
    @pytest.mark.parametrize("count", [1, 3])
    async def test_shared_needs_exactly_two_seeds(
        self, client: AsyncClient, count: int
    ) -> None:
        resp = await client.get(
            "/api/v1/graph/neighborhood",
            params=_params([uuid4() for _ in range(count)], shared="true"),
        )
        assert resp.status_code == 422

    async def test_the_same_seed_twice_is_one_seed(self, client: AsyncClient) -> None:
        seed = uuid4()
        resp = await client.get(
            "/api/v1/graph/neighborhood", params=_params([seed, seed], shared="true")
        )
        assert resp.status_code == 422

    async def test_draws_the_seeds_and_the_first_shared_partners(
        self, client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b, shared = await _three_shared(world)
        resp = await client.get(
            "/api/v1/graph/neighborhood",
            params=_params([a, b], shared="true", edge_types="proximity", limit=2),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

        drawn = {n["node"]["entity_id"] for n in body["nodes"]}
        assert drawn == {str(a), str(b), str(shared[2]), str(shared[1])}
        assert (body["shared"]["total"], body["shared"]["shown"]) == (3, 2)
        assert body["truncated"] is True and body["total_available"] == 3
        assert [p["node"]["entity_id"] for p in body["shared_first_page"]] == [
            str(shared[2]),
            str(shared[1]),
        ]
        seed_keys = {f"entity:{a}", f"entity:{b}"}
        assert all(
            e["source_key"] in seed_keys or e["target_key"] in seed_keys
            for e in body["edges"]
        )

    async def test_without_shared_the_response_is_unchanged(
        self, client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b, _ = await _three_shared(world)
        params = _params([a, b], edge_types="proximity")
        absent = await client.get("/api/v1/graph/neighborhood", params=params)
        off = await client.get(
            "/api/v1/graph/neighborhood", params=[*params, ("shared", "false")]
        )
        assert absent.status_code == off.status_code == 200
        assert absent.content == off.content
        # The response carries exactly the keys it had before Feature 127.
        assert set(absent.json()) == {
            "nodes",
            "edges",
            "truncated",
            "total_available",
            "seeds",
            "at_ceiling",
            "proximity",
        }

    async def test_an_unservable_graph_is_503(self, client: AsyncClient) -> None:
        app.dependency_overrides[get_graph_repository] = lambda: _FakeRepo(
            servable=False
        )
        resp = await client.get(
            "/api/v1/graph/neighborhood",
            params=_params([uuid4(), uuid4()], shared="true"),
        )
        assert resp.status_code == 503

    async def test_a_seed_in_neither_store_is_404(self, client: AsyncClient) -> None:
        resp = await client.get(
            "/api/v1/graph/neighborhood",
            params=_params(
                [uuid4(), uuid4()], shared="true", edge_types=EdgeLayer.PROXIMITY.value
            ),
        )
        assert resp.status_code == 404


class TestSharedPartnerList:
    """`GET /graph/shared-partners`: the companion list (FR-012, contract)."""

    async def test_page_one_is_what_the_graph_draws(
        self, client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b, _ = await _three_shared(world)
        graph = (
            await client.get(
                "/api/v1/graph/neighborhood",
                params=_params([a, b], shared="true", edge_types="proximity", limit=2),
            )
        ).json()
        page = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([a, b], edge_types="proximity", limit=2),
        )
        assert page.status_code == 200, page.text
        assert page.json()["items"] == graph["shared_first_page"]

    async def test_paging_reaches_every_partner_once_in_order(
        self, client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b, shared = await _three_shared(world)
        seen: list[str] = []
        for offset in (0, 2, 4):
            body = (
                await client.get(
                    "/api/v1/graph/shared-partners",
                    params=_params(
                        [a, b], edge_types="proximity", limit=2, offset=offset
                    ),
                )
            ).json()
            seen += [p["node"]["entity_id"] for p in body["items"]]
            assert body["summary"]["total"] == body["total"] == 3
        assert seen == [str(p) for p in reversed(shared)]

    @pytest.mark.parametrize("count", [1, 3])
    async def test_needs_exactly_two_seeds(
        self, client: AsyncClient, count: int
    ) -> None:
        resp = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([uuid4() for _ in range(count)]),
        )
        assert resp.status_code == 422

    @pytest.mark.parametrize("limit", [0, 101])
    async def test_limit_out_of_range_is_422(
        self, client: AsyncClient, limit: int
    ) -> None:
        resp = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([uuid4(), uuid4()], limit=limit),
        )
        assert resp.status_code == 422

    async def test_a_seed_in_neither_store_is_404(self, client: AsyncClient) -> None:
        resp = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([uuid4(), uuid4()], edge_types="proximity"),
        )
        assert resp.status_code == 404

    async def test_an_unservable_graph_is_503_when_a_graph_layer_is_asked(
        self, client: AsyncClient
    ) -> None:
        app.dependency_overrides[get_graph_repository] = lambda: _FakeRepo(
            servable=False
        )
        resp = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([uuid4(), uuid4()], edge_types="verified"),
        )
        assert resp.status_code == 503

    @pytest.mark.parametrize("graph", ["down", "rebuilding"])
    async def test_a_transcript_only_list_is_served_without_the_graph(
        self, client: AsyncClient, world: CommittedWorld, graph: str
    ) -> None:
        a, b, shared = await _three_shared(world)
        fake = _FakeRepo(down=graph == "down", servable=False)
        app.dependency_overrides[get_graph_repository] = lambda: fake
        resp = await client.get(
            "/api/v1/graph/shared-partners",
            params=_params([a, b], edge_types="proximity", limit=10),
        )
        assert resp.status_code == 200, resp.text
        assert [p["node_key"] for p in resp.json()["items"]] == [
            f"entity:{p}" for p in reversed(shared)
        ]
        assert fake.lookups == 0  # nothing read from a down or half-loaded graph
