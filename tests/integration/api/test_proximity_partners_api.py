"""Contract tests for ``GET /api/v1/graph/proximity/partners`` (Feature 123, US4).

The companion list pages through every partner of one entity under the layer's settings, in the
graph's order, with the panel's counts. Real HTTP boundary (ASGITransport) and real database;
the exported graph is a fake repository that the list must not need. All data
is synthetic and removed afterwards (invariant R1).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chronovista.api.deps import require_auth
from chronovista.api.main import app
from chronovista.api.routers.graph import get_graph_repository
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.graph import GraphUnavailableError
from chronovista.models.graph_connection import GraphNode, GraphSubgraph
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from tests.factories.proximity_seed import CommittedWorld

pytestmark = pytest.mark.asyncio

URL = "/api/v1/graph/proximity/partners"

_ALL_SETTINGS = {
    "window": "60",
    "min_videos": "2",
    "max_videos": "3",
    "exclude_related": "true",
    "hide_reviewed": "true",
}
_APPLIED = {
    "window_seconds": 60,
    "min_videos": 2,
    "max_videos": 3,
    "exclude_related": True,
    "hide_reviewed": True,
}


class _Graph:
    """A fake exported graph: which entities it holds, and whether it can be reached."""

    def __init__(self, in_graph: dict[UUID, str] | None = None, *, down: bool = False):
        self._in_graph = in_graph or {}
        self._down = down

    async def is_servable(self) -> bool:
        if self._down:
            raise GraphUnavailableError("graph down")
        return True

    async def nodes_for_entities(
        self, entity_ids: list[UUID]
    ) -> dict[UUID, tuple[str, GraphNode]]:
        return {
            e: (key, GraphNode(entity_id=e, name="In graph", label="person"))
            for e, key in self._in_graph.items()
            if e in entity_ids
        }

    async def neighborhood(self, seeds: list[UUID], **_: Any) -> GraphSubgraph:
        return GraphSubgraph(seeds=seeds)


@pytest.fixture
async def world(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[CommittedWorld]:
    w = CommittedWorld(integration_session_factory)
    try:
        yield w
    finally:
        await w.cleanup()


def _install(graph: _Graph) -> None:
    app.dependency_overrides[get_graph_repository] = lambda: graph
    app.dependency_overrides[require_auth] = lambda: None


def _reset() -> None:
    app.dependency_overrides.pop(get_graph_repository, None)
    app.dependency_overrides.pop(require_auth, None)


async def _get(
    client: AsyncClient, graph: _Graph, entity: UUID, **params: Any
) -> dict[str, Any]:
    _install(graph)
    try:
        resp = await client.get(URL, params={"entity": str(entity), **params})
    finally:
        _reset()
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def _hub(world: CommittedWorld, videos: list[int]) -> tuple[UUID, list[UUID]]:
    """An entity with one partner per entry, co-mentioned in that many videos."""
    hub = await world.entity()
    partners = []
    for count in videos:
        partner = await world.entity()
        for _ in range(count):
            await world.comentions(hub, partner, [(1.0, 2.0)])
        partners.append(partner)
    return hub, partners


class TestCompanionList:
    async def test_pages_in_the_graphs_order(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, (one, three, two) = await _hub(world, [1, 3, 2])
        first = await _get(async_client, _Graph(), hub, limit=2)
        second = await _get(async_client, _Graph(), hub, limit=2, offset=2)
        assert [i["entity_id"] for i in first["items"]] == [str(three), str(two)]
        assert [i["entity_id"] for i in second["items"]] == [str(one)]
        assert (first["total"], first["summary"]["matched"]) == (3, 3)

    async def test_page_one_is_what_the_graph_draws(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, _ = await _hub(world, [1, 3, 2])
        graph = _Graph()
        listed = await _get(async_client, graph, hub, limit=2)
        _install(graph)
        try:
            resp = await async_client.get(
                "/api/v1/graph/neighborhood",
                params={
                    "seed": str(hub),
                    "edge_types": "proximity",
                    "proximity_limit": "2",
                },
            )
        finally:
            _reset()
        assert resp.status_code == 200, resp.text
        drawn = {
            n["node"]["entity_id"]
            for n in resp.json()["nodes"]
            if n["node"]["entity_id"] != str(hub)
        }
        assert drawn == {i["entity_id"] for i in listed["items"]}

    async def test_counts_and_updating_equal_the_panels(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, (settled, pending) = await _hub(world, [2, 1])
        pending_video = world.videos[-1]
        async with world.factory() as session:
            await EntityPairProximityRepository().invalidate_proximity_scopes(
                session, video_id=pending_video, reason="test"
            )
            await session.commit()
        listed = await _get(async_client, _Graph(), hub)
        for item in listed["items"]:
            resp = await async_client.get(
                "/api/v1/graph/connect/passages",
                params={"a": str(hub), "b": item["entity_id"]},
            )
            panel = resp.json()
            assert item["video_count"] == panel["video_count"]
            assert item["updating"] == (
                panel["pending_scopes"] > 0 or bool(panel["failed_scopes"])
            )
        updating = {i["entity_id"]: i["updating"] for i in listed["items"]}
        assert updating == {str(settled): False, str(pending): True}

    async def test_partners_are_keyed_by_entity_and_need_no_graph(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        # Postgres only: the client maps entity:<uuid> keys onto the graph it has drawn.
        hub, partners = await _hub(world, [2, 1])
        body = await _get(async_client, _Graph(down=True), hub)
        assert {i["node_key"] for i in body["items"]} == {
            f"entity:{p}" for p in partners
        }
        assert "graph_available" not in body
        assert all("in_graph" not in i for i in body["items"])

    async def test_every_setting_reaches_the_read(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, _ = await _hub(world, [1])
        body = await _get(async_client, _Graph(), hub, **_ALL_SETTINGS)
        assert body["summary"]["settings"] == _APPLIED


class TestValidation:
    @pytest.mark.parametrize(
        "params",
        [
            {"window": "45"},
            {"min_videos": "3", "max_videos": "2"},
            {"limit": "0"},
            {"limit": "101"},
            {"offset": "-1"},
        ],
    )
    async def test_invalid_parameters_are_422(
        self, async_client: AsyncClient, params: dict[str, str]
    ) -> None:
        _install(_Graph())
        try:
            resp = await async_client.get(
                URL, params={"entity": str(uuid4()), **params}
            )
        finally:
            _reset()
        assert resp.status_code == 422

    async def test_an_unknown_or_merged_entity_is_404(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        merged, target = await world.pair()
        async with world.factory() as session:
            await session.execute(
                update(NamedEntityDB)
                .where(NamedEntityDB.id == merged)
                .values(status="merged", merged_into_id=target)
            )
            await session.commit()
        _install(_Graph())
        try:
            for entity in (uuid4(), merged):
                resp = await async_client.get(URL, params={"entity": str(entity)})
                assert resp.status_code == 404, resp.text
        finally:
            _reset()


class TestPairEndpoint:
    """GET /graph/proximity/pair: one pair, as the panel reads it, and whether it matches."""

    async def test_an_added_partner_outside_the_settings_keeps_its_live_count(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, (one, three) = await _hub(world, [1, 3])
        resp = await async_client.get(
            "/api/v1/graph/proximity/pair",
            params={"a": str(hub), "b": str(one), "min_videos": "2"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["matches"] is False
        assert body["partner"]["video_count"] == 1
        panel = (
            await async_client.get(
                "/api/v1/graph/connect/passages", params={"a": str(hub), "b": str(one)}
            )
        ).json()
        assert body["partner"]["video_count"] == panel["video_count"]
        inside = (
            await async_client.get(
                "/api/v1/graph/proximity/pair",
                params={"a": str(hub), "b": str(three), "min_videos": "2"},
            )
        ).json()
        assert (inside["matches"], inside["partner"]["video_count"]) == (True, 3)

    @pytest.mark.parametrize(
        "params", [{"window": "45"}, {"min_videos": "3", "max_videos": "2"}]
    )
    async def test_invalid_parameters_are_422(
        self, async_client: AsyncClient, params: dict[str, str]
    ) -> None:
        resp = await async_client.get(
            "/api/v1/graph/proximity/pair",
            params={"a": str(uuid4()), "b": str(uuid4()), **params},
        )
        assert resp.status_code == 422

    async def test_an_unknown_entity_is_404(self, async_client: AsyncClient) -> None:
        resp = await async_client.get(
            "/api/v1/graph/proximity/pair",
            params={"a": str(uuid4()), "b": str(uuid4())},
        )
        assert resp.status_code == 404

    async def test_a_pair_of_one_entity_is_422(self, async_client: AsyncClient) -> None:
        same = str(uuid4())
        resp = await async_client.get(
            "/api/v1/graph/proximity/pair", params={"a": same, "b": same}
        )
        assert resp.status_code == 422

    async def test_every_setting_reaches_the_read_and_an_unknown_partner_is_none(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        hub, _ = await _hub(world, [1])
        resp = await async_client.get(
            "/api/v1/graph/proximity/pair",
            params={"a": str(hub), "b": str(uuid4()), **_ALL_SETTINGS},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["settings"] == _APPLIED
        assert (body["partner"], body["matches"]) == (None, False)
