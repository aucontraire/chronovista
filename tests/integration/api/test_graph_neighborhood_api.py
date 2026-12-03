"""Contract tests for GET /graph/neighborhood (Feature 115, Explore mode).

Seam tests between the router/service and the graph repository via a FAKE repository
(``dependency_overrides``) — the real graph needs Neo4j; what these assert is the servability
gate, the RFC-7807 error mapping, the parameter validation, and the layer-param plumbing, all
mutation-verifiable (break any and the matching test fails). Live-graph behaviour is in
``tests/integration/graph/test_neighborhood.py``. Entity ids are synthetic (no library content).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chronovista.api.deps import require_auth
from chronovista.api.main import app
from chronovista.api.routers.graph import get_graph_repository
from chronovista.graph import GraphUnavailableError
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphEdge,
    GraphNode,
    GraphSubgraph,
    SubgraphNode,
)
from chronovista.repositories.neo4j_graph_repository import EntityNotInGraphError
from tests.factories.proximity_seed import (
    CommittedWorld,
    seed_imported_relation,
    seed_review,
)

pytestmark = pytest.mark.asyncio


def _sample_subgraph(seed: UUID) -> GraphSubgraph:
    return GraphSubgraph(
        nodes=[
            SubgraphNode(
                node_key="n1",
                node=GraphNode(entity_id=seed, name="A", label="person"),
            ),
            SubgraphNode(
                node_key="n2",
                node=GraphNode(
                    entity_id=None, name="Cat", label="Category", is_bridge=True
                ),
            ),
        ],
        edges=[
            GraphEdge(
                source_key="n1",
                target_key="n2",
                edge_type="IN_CATEGORY",
                layer=EdgeLayer.CATEGORY,
            )
        ],
        truncated=False,
        total_available=5,
        seeds=[seed],
        at_ceiling=False,
    )


class _FakeRepo:
    """Stand-in exposing exactly what the endpoint + ConnectionService.neighborhood call."""

    def __init__(
        self,
        *,
        servable: bool = True,
        down: bool = False,
        missing: bool = False,
        in_graph: dict[UUID, str] | None = None,
    ) -> None:
        self._servable = servable
        self._down = down
        self._missing = missing
        self._in_graph = in_graph or {}
        self.last_kwargs: dict[str, Any] = {}

    async def nodes_for_entities(
        self, entity_ids: list[UUID]
    ) -> dict[UUID, tuple[str, GraphNode]]:
        return {
            e: (key, GraphNode(entity_id=e, name="In graph", label="person"))
            for e, key in self._in_graph.items()
            if e in entity_ids
        }

    async def is_servable(self) -> bool:
        if self._down:
            raise GraphUnavailableError("graph down")
        return self._servable

    async def neighborhood(self, seeds: list[UUID], **kwargs: Any) -> GraphSubgraph:
        self.last_kwargs = kwargs
        if self._missing:
            raise EntityNotInGraphError(seeds[0], kind="id")
        return _sample_subgraph(seeds[0])


def _install(fake: _FakeRepo) -> None:
    app.dependency_overrides[get_graph_repository] = lambda: fake
    app.dependency_overrides[require_auth] = lambda: None


def _reset() -> None:
    app.dependency_overrides.pop(get_graph_repository, None)
    app.dependency_overrides.pop(require_auth, None)


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_rebuilding_graph_returns_503() -> None:
    _install(_FakeRepo(servable=False))
    try:
        async with _client() as client:
            resp = await client.get(f"/api/v1/graph/neighborhood?seed={uuid4()}")
        assert resp.status_code == 503
    finally:
        _reset()


async def test_unreachable_graph_returns_503() -> None:
    _install(_FakeRepo(down=True))
    try:
        async with _client() as client:
            resp = await client.get(f"/api/v1/graph/neighborhood?seed={uuid4()}")
        assert resp.status_code == 503
    finally:
        _reset()


async def test_missing_seed_returns_404() -> None:
    _install(_FakeRepo(servable=True, missing=True))
    try:
        async with _client() as client:
            resp = await client.get(f"/api/v1/graph/neighborhood?seed={uuid4()}")
        assert resp.status_code == 404
    finally:
        _reset()


async def test_ceiling_below_limit_is_422() -> None:
    _install(_FakeRepo(servable=True))
    try:
        async with _client() as client:
            resp = await client.get(
                f"/api/v1/graph/neighborhood?seed={uuid4()}&limit=60&ceiling=10"
            )
        assert resp.status_code == 422
    finally:
        _reset()


async def test_unknown_edge_type_is_422() -> None:
    _install(_FakeRepo(servable=True))
    try:
        async with _client() as client:
            resp = await client.get(
                f"/api/v1/graph/neighborhood?seed={uuid4()}&edge_types=bogus"
            )
        assert resp.status_code == 422
    finally:
        _reset()


async def test_no_seed_is_422() -> None:
    _install(_FakeRepo(servable=True))
    try:
        async with _client() as client:
            resp = await client.get("/api/v1/graph/neighborhood")
        assert resp.status_code == 422
    finally:
        _reset()


async def test_radius_out_of_range_is_422() -> None:
    _install(_FakeRepo(servable=True))
    try:
        async with _client() as client:
            resp = await client.get(
                f"/api/v1/graph/neighborhood?seed={uuid4()}&radius=3"
            )
        assert resp.status_code == 422
    finally:
        _reset()


async def test_servable_returns_200_subgraph() -> None:
    seed = uuid4()
    _install(_FakeRepo(servable=True))
    try:
        async with _client() as client:
            resp = await client.get(f"/api/v1/graph/neighborhood?seed={seed}")
        assert resp.status_code == 200
        body = resp.json()
        assert {n["node_key"] for n in body["nodes"]} == {"n1", "n2"}
        assert body["edges"][0]["layer"] == "category"
        assert body["total_available"] == 5
    finally:
        _reset()


async def test_default_edge_types_passed_as_none() -> None:
    # FR-007 default visibility is the repository's job; the endpoint must pass layers=None when
    # edge_types is omitted (so the repo applies verified+category), not an empty set.
    fake = _FakeRepo(servable=True)
    _install(fake)
    try:
        async with _client() as client:
            await client.get(f"/api/v1/graph/neighborhood?seed={uuid4()}")
        assert fake.last_kwargs["layers"] is None
    finally:
        _reset()


async def test_edge_types_resolved_to_layer_set() -> None:
    fake = _FakeRepo(servable=True)
    _install(fake)
    try:
        async with _client() as client:
            await client.get(
                f"/api/v1/graph/neighborhood?seed={uuid4()}"
                "&edge_types=verified&edge_types=co_occurrence"
            )
        assert fake.last_kwargs["layers"] == frozenset(
            {EdgeLayer.VERIFIED, EdgeLayer.CO_OCCURRENCE}
        )
    finally:
        _reset()


# ----- Feature 123: the transcript proximity layer -----------------------------------------


@pytest.fixture
async def world(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[CommittedWorld]:
    w = CommittedWorld(integration_session_factory)
    try:
        yield w
    finally:
        await w.cleanup()


async def _neighborhood(
    client: AsyncClient, seed: UUID, **params: Any
) -> dict[str, Any]:
    resp = await client.get(
        "/api/v1/graph/neighborhood", params={"seed": str(seed), **params}
    )
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


class TestProximityLayer:
    """US1 (FR-001, FR-005, FR-019): the layer is merged into the subgraph, from Postgres."""

    async def test_partners_absent_from_the_graph_are_drawn_from_the_library(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(in_graph={a: "n-a"}))
        try:
            body = await _neighborhood(async_client, a, edge_types="proximity")
        finally:
            _reset()
        keys = {n["node_key"] for n in body["nodes"]}
        assert keys == {"n-a", f"entity:{b}"}
        (edge,) = [e for e in body["edges"] if e["layer"] == "proximity"]
        assert {edge["source_key"], edge["target_key"]} == keys
        panel = (
            await async_client.get(
                "/api/v1/graph/connect/passages", params={"a": str(a), "b": str(b)}
            )
        ).json()
        detail = edge["proximity"]
        assert detail["video_count"] == panel["video_count"] == 1
        assert detail["closest_gap_seconds"] == panel["closest_gap_seconds"]
        assert detail["updating"] == (
            panel["pending_scopes"] > 0 or bool(panel["failed_scopes"])
        )
        (summary,) = body["proximity"]
        assert (summary["state"], summary["matched"], summary["shown"]) == (
            "partners",
            1,
            1,
        )

    async def test_a_partner_in_the_graph_reuses_its_node_key(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(in_graph={a: "n-a", b: "n-b"}))
        try:
            body = await _neighborhood(async_client, a, edge_types="proximity")
        finally:
            _reset()
        assert {n["node_key"] for n in body["nodes"]} == {"n-a", "n-b"}

    async def test_a_seed_absent_from_the_graph_is_served_its_partners(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(missing=True))
        try:
            with_layer = await async_client.get(
                "/api/v1/graph/neighborhood",
                params={"seed": str(a), "edge_types": "proximity"},
            )
            without = await async_client.get(
                "/api/v1/graph/neighborhood", params={"seed": str(a)}
            )
        finally:
            _reset()
        assert with_layer.status_code == 200, with_layer.text
        assert {n["node_key"] for n in with_layer.json()["nodes"]} == {
            f"entity:{a}",
            f"entity:{b}",
        }
        assert without.status_code == 404

    async def test_a_seed_neither_in_the_graph_nor_live_is_404(
        self, async_client: AsyncClient
    ) -> None:
        _install(_FakeRepo(missing=True))
        try:
            with_layer = await async_client.get(
                "/api/v1/graph/neighborhood",
                params={"seed": str(uuid4()), "edge_types": "proximity"},
            )
            without = await async_client.get(
                "/api/v1/graph/neighborhood", params={"seed": str(uuid4())}
            )
        finally:
            _reset()
        assert with_layer.status_code == 404
        assert "live library entity" in with_layer.text
        assert without.status_code == 404
        assert "live library entity" not in without.text

    async def test_a_repeated_seed_is_explored_once(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(in_graph={a: "n-a"}))
        try:
            resp = await async_client.get(
                "/api/v1/graph/neighborhood",
                params=[
                    ("seed", str(a)),
                    ("seed", str(a)),
                    ("edge_types", "proximity"),
                ],
            )
        finally:
            _reset()
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["proximity"]) == 1

    async def test_every_setting_reaches_the_layer(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(in_graph={a: "n-a"}))
        try:
            body = await _neighborhood(
                async_client,
                a,
                edge_types="proximity",
                window="60",
                min_videos="2",
                max_videos="3",
                exclude_related="true",
                hide_reviewed="true",
            )
        finally:
            _reset()
        (summary,) = body["proximity"]
        assert summary["settings"] == {
            "window_seconds": 60,
            "min_videos": 2,
            "max_videos": 3,
            "exclude_related": True,
            "hide_reviewed": True,
        }

    async def test_two_seeds_partnered_with_each_other_are_one_edge(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        a, b = await world.pair()
        await world.comentions(a, b, [(10.0, 14.0)])
        _install(_FakeRepo(in_graph={a: "n-a", b: "n-b"}))
        try:
            resp = await async_client.get(
                "/api/v1/graph/neighborhood",
                params=[
                    ("seed", str(a)),
                    ("seed", str(b)),
                    ("edge_types", "proximity"),
                ],
            )
        finally:
            _reset()
        assert resp.status_code == 200, resp.text
        edges = [e for e in resp.json()["edges"] if e["layer"] == "proximity"]
        assert len(edges) == 1

    async def test_without_the_layer_the_response_is_unchanged(self) -> None:
        seed = uuid4()
        fake = _FakeRepo()
        _install(fake)
        try:
            async with _client() as client:
                resp = await client.get(
                    "/api/v1/graph/neighborhood", params={"seed": str(seed)}
                )
        finally:
            _reset()
        assert resp.status_code == 200
        body = resp.json()
        assert body.pop("proximity") == []
        expected = _sample_subgraph(seed).model_dump(mode="json")
        expected.pop("proximity")
        for edge in expected["edges"]:
            edge.pop("proximity")
        for edge in body["edges"]:
            assert edge.pop("proximity") is None
        assert body == expected
        assert set(fake.last_kwargs) == {
            "radius",
            "limit",
            "ceiling",
            "layers",
            "max_category_size",
        }

    @pytest.mark.parametrize(
        "params",
        [
            {"edge_types": "proximity", "window": "45"},
            {"edge_types": "proximity", "min_videos": "3", "max_videos": "2"},
            {"edge_types": "proximity", "proximity_limit": "0"},
        ],
    )
    async def test_invalid_proximity_settings_are_422(
        self, params: dict[str, str]
    ) -> None:
        _install(_FakeRepo())
        try:
            async with _client() as client:
                resp = await client.get(
                    "/api/v1/graph/neighborhood",
                    params={"seed": str(uuid4()), **params},
                )
        finally:
            _reset()
        assert resp.status_code == 422


class TestProximityFilters:
    """US3 through the API: the filters change what is drawn; verdicts ride on the edges."""

    async def test_filters_and_verdict_details(
        self, async_client: AsyncClient, world: CommittedWorld
    ) -> None:
        x, related = await world.pair()
        coincidental = await world.entity()
        for partner in (related, coincidental):
            await world.comentions(x, partner, [(1.0, 2.0)])
        async with world.factory() as session:
            await seed_imported_relation(session, source=x, target=related)
            await seed_review(
                session, entity_a=x, entity_b=coincidental, verdict="coincidence"
            )
            await session.commit()
        _install(_FakeRepo())
        try:
            everyone = await _neighborhood(async_client, x, edge_types="proximity")
            novel = await _neighborhood(
                async_client, x, edge_types="proximity", exclude_related="true"
            )
            unreviewed = await _neighborhood(
                async_client,
                x,
                edge_types="proximity",
                exclude_related="true",
                hide_reviewed="true",
            )
        finally:
            _reset()

        def drawn(body: dict[str, Any]) -> dict[str, str | None]:
            return {
                (
                    e["target_key"]
                    if e["source_key"] == f"entity:{x}"
                    else e["source_key"]
                ): (e["proximity"]["verdict"])
                for e in body["edges"]
                if e["layer"] == "proximity"
            }

        assert drawn(everyone) == {
            f"entity:{related}": None,
            f"entity:{coincidental}": "coincidence",
        }
        assert drawn(novel) == {f"entity:{coincidental}": "coincidence"}
        assert drawn(unreviewed) == {}
