"""Read-only connection-graph API (Features 112/113).

Three endpoints for the connection-explorer frontend: serving-state health (``/graph/health``),
graph-membership for the picker (``POST /graph/entities``), and the neighbourhood itself
(``/graph/connect``). Read-only: all access goes through ``Neo4jGraphRepository`` (Principle III).

Errors are RFC-7807 problems (Feature 013). The frontend keys on the HTTP **status** (503 / 404 /
422), not a graph-specific ``type`` URI: a non-servable graph is a 503 with the shared
``SERVICE_UNAVAILABLE`` code, and an id absent from the current graph is a 404 with the shared
``NOT_FOUND`` code (the dedicated ``/graph/connect`` endpoint, plus the detail/hint text, is what
distinguishes "valid id, not in this graph" from any other not-found — not a bespoke type string).

The Neo4j client is a single long-lived instance reused across requests. The reconnect fix
(Feature 112, #408) makes a reused client safe: a mid-session outage surfaces as
``GraphUnavailableError`` and the cached driver is invalidated so the next request reconnects.
``/graph/health`` and ``/graph/entities`` degrade gracefully on an unavailable graph (Principle
VIII) rather than 500; ``/graph/connect`` returns 503.
"""

from __future__ import annotations

from functools import lru_cache
from typing import cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.api.deps import get_db, require_auth
from chronovista.api.routers.connection_evidence import WindowParam
from chronovista.exceptions import APIError, APIValidationError, NotFoundError
from chronovista.graph import GraphUnavailableError, Neo4jClient
from chronovista.models.connection_evidence import (
    ProximityPairStatus,
    ProximityPartnerPage,
    ProximitySettings,
    ProximityWindow,
)
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphConnection,
    GraphSubgraph,
    ServingHealth,
    SharedPartnerPage,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.neo4j_graph_repository import (
    DEFAULT_EXPLORE_LAYERS,
    EntityNotInGraphError,
    Neo4jGraphRepository,
)
from chronovista.services import proximity_service
from chronovista.services.connection_service import ConnectionService


class GraphUnavailableAPIError(APIError):
    """503 problem for a rebuilding / not-yet-loaded / unreachable graph (FR-010).

    Distinct from the internal :class:`~chronovista.graph.GraphUnavailableError` (which the
    endpoints catch and translate here) — this is the API-layer RFC-7807 response.
    """

    status_code = 503
    _error_code_value = "SERVICE_UNAVAILABLE"


@lru_cache(maxsize=1)
def _graph_client() -> Neo4jClient:
    """One long-lived client for the app (lazy-connect; reused safely — see module docstring)."""
    return Neo4jClient.from_settings()


def get_graph_repository() -> Neo4jGraphRepository:
    """FastAPI dependency: the read-only graph repository over the shared client."""
    return Neo4jGraphRepository(_graph_client())


router = APIRouter(dependencies=[Depends(require_auth)])


@router.get(
    "/graph/health",
    response_model=ServingHealth,
    summary="Connection-graph serving state",
)
async def graph_health(
    repo: Neo4jGraphRepository = Depends(get_graph_repository),
) -> ServingHealth:
    """Whether the graph may be served. A down/unreachable graph reads as **not servable** (the
    honest 'not available' state), never a 500 — the frontend distinguishes this from a real
    'no connection' result (FR-009/FR-010).
    """
    try:
        return await repo.health()
    except GraphUnavailableError:
        return ServingHealth(
            status=None, loaded_at=None, declared_layers=[], servable=False
        )


class GraphMembershipRequest(BaseModel):
    entity_ids: list[UUID] = Field(
        max_length=500,
        description="Entity ids to test for graph membership (bounded — the picker probes a page).",
    )


class GraphMembershipResponse(BaseModel):
    present: list[UUID]


@router.post(
    "/graph/entities",
    response_model=GraphMembershipResponse,
    summary="Which of these entity ids are present in the graph",
)
async def graph_entities(
    body: GraphMembershipRequest,
    repo: Neo4jGraphRepository = Depends(get_graph_repository),
) -> GraphMembershipResponse:
    """Return the subset of the given ids present in the graph — for the graph-present-only picker
    (FR-002). On an unavailable graph, returns an empty set (nothing is known to be present).
    """
    try:
        present = await repo.entity_ids_in_graph(body.entity_ids)
    except GraphUnavailableError:
        present = set()
    return GraphMembershipResponse(present=sorted(present, key=str))


@router.get(
    "/graph/connect",
    response_model=GraphConnection,
    summary="How two entities connect (the allShortestPaths neighbourhood)",
)
async def graph_connect(
    a: UUID = Query(..., description="first entity id"),
    b: UUID = Query(..., description="second entity id"),
    max_hops: int = Query(
        3,
        ge=3,
        le=6,
        description=(
            "reach (floor 3; 2 reliably returns empty). Capped at 6: real KB paths here are "
            "shallow, and a served endpoint must not run an unbounded allShortestPaths on a "
            "disconnected pair (which would exhaust the reachable component) — FR-013"
        ),
    ),
    max_category_size: int = Query(
        500,
        ge=1,
        description="category-specificity floor; broader categories excluded — FR-014",
    ),
    repo: Neo4jGraphRepository = Depends(get_graph_repository),
) -> GraphConnection:
    """Return the connection between two entities.

    Precondition (FR-010): the graph MUST be servable — a rebuilding / not-yet-loaded /
    unreachable graph returns **503**, never a connection or a 'no connection' result. A valid id
    absent from the current graph returns **404** (the detail explains the id is valid but not in
    the current graph — distinct from a connection that genuinely has no path). Two equal ids
    return **422**. ``AmbiguousEntityError`` cannot occur — the picker sends ids, and an id
    resolves to at most one entity.
    """
    if a == b:
        raise APIValidationError(
            message="The two entities must be different (a and b are the same id)."
        )
    # Servability gate: never serve a result from a non-servable graph (FR-010).
    try:
        servable = await repo.is_servable()
    except GraphUnavailableError as exc:
        raise GraphUnavailableAPIError("The connection graph is unavailable.") from exc
    if not servable:
        raise GraphUnavailableAPIError(
            "The connection graph is rebuilding or not yet loaded."
        )

    service = ConnectionService(repo)
    try:
        node_a = await service.resolve(str(a))
        node_b = await service.resolve(str(b))
        if node_a.entity_id is None or node_b.entity_id is None:
            raise NotFoundError(
                resource_type="Entity",
                identifier=f"{a} / {b}",
                hint="An endpoint resolved to a non-entity node.",
            )
        return await service.connect(
            node_a.entity_id,
            node_b.entity_id,
            max_hops=max_hops,
            max_category_size=max_category_size,
        )
    except GraphUnavailableError as exc:
        raise GraphUnavailableAPIError(
            "The connection graph became unavailable."
        ) from exc
    except EntityNotInGraphError as exc:
        hint = (
            "The id is valid but is not in the current graph (the graph may be older than the "
            "library)."
            if exc.kind == "id"
            else "No entity matches that name."
        )
        raise NotFoundError(
            resource_type="Entity", identifier=str(exc.identifier), hint=hint
        ) from exc


def proximity_settings(
    window: WindowParam = 30,
    min_videos: int = Query(1, ge=1, description="fewest supporting videos to show"),
    max_videos: int | None = Query(
        None, ge=1, description="most supporting videos to show (absent: any)"
    ),
    exclude_related: bool = Query(
        False,
        description=(
            "hide partners with a direct imported relationship (either direction) or a "
            "known-relation review verdict"
        ),
    ),
    hide_reviewed: bool = Query(
        False, description="hide every reviewed pair, whatever its verdict"
    ),
) -> ProximitySettings:
    """The transcript proximity layer's settings, read and validated once for every endpoint.

    The neighbourhood, the companion list and the one-pair read take them alike, so the three
    cannot validate or name them differently (Feature 123).
    """
    if max_videos is not None and max_videos < min_videos:
        raise APIValidationError(
            message="max_videos must be greater than or equal to min_videos."
        )
    return ProximitySettings(
        window_seconds=cast(ProximityWindow, window),
        min_videos=min_videos,
        max_videos=max_videos,
        exclude_related=exclude_related,
        hide_reviewed=hide_reviewed,
    )


def _parse_layers(edge_types: list[str] | None) -> frozenset[EdgeLayer] | None:
    """The requested layers, or ``None`` for the server default; 422 for an unknown name."""
    if edge_types is None:
        return None
    try:
        return frozenset(EdgeLayer(value) for value in edge_types)
    except ValueError as exc:
        raise APIValidationError(
            message=(
                "edge_types must be layer names: verified, category, co_occurrence, "
                "proximity."
            )
        ) from exc


async def _require_live(session: AsyncSession, entity_id: UUID) -> None:
    """404 unless ``entity_id`` is an active, unmerged entity of the library."""
    if entity_id not in await NamedEntityRepository().live_summaries(
        session, [entity_id]
    ):
        raise NotFoundError(
            resource_type="Entity",
            identifier=str(entity_id),
            hint="Not a live entity of this library (it may have been merged).",
        )


@router.get(
    "/graph/neighborhood",
    response_model=GraphSubgraph,
    summary="A bounded neighborhood subgraph around one or more seed entities",
)
async def graph_neighborhood(
    seed: list[UUID] = Query(
        ...,
        description="seed entity id(s): 1 = single-entity, 2 = pair (the explorer default)",
    ),
    radius: int = Query(
        1, ge=1, le=2, description="hop radius (1 default, 2 max) — FR-014"
    ),
    limit: int = Query(60, ge=1, description="initial node cap — FR-003"),
    ceiling: int = Query(
        250, ge=1, description="total node ceiling for accumulated expansion — FR-008"
    ),
    edge_types: list[str] | None = Query(
        None,
        description=(
            "layers to include: verified, category, co_occurrence, proximity "
            "(default: verified + category; co-occurrence and proximity hidden — FR-007)"
        ),
    ),
    max_category_size: int = Query(
        500,
        ge=1,
        description="category-specificity floor; broader categories excluded — FR-013",
    ),
    settings: ProximitySettings = Depends(proximity_settings),
    proximity_limit: int = Query(
        60,
        ge=1,
        le=250,
        description="proximity: partners drawn per explored seed (shrinks first at the ceiling)",
    ),
    shared: bool = Query(
        False,
        description=(
            "only the partners both seeds share (needs exactly two seeds): the seeds, the "
            "first `limit` shared partners and their edges to each seed. With it, `limit` is "
            "the number of shared partners drawn (at most `ceiling` - 2), and `radius` and "
            "`proximity_limit` do not apply. Every graph layer needs a servable graph (503 "
            "otherwise), as the neighbourhood always does; the companion list "
            "`/graph/shared-partners` can serve transcript-only comparisons without it"
        ),
    ),
    repo: Neo4jGraphRepository = Depends(get_graph_repository),
    session: AsyncSession = Depends(get_db),
) -> GraphSubgraph:
    """Return the Explore-mode neighborhood subgraph for the seed(s).

    Read-only (FR-012). Same servability contract as ``/graph/connect``: a rebuilding /
    not-yet-loaded / unreachable graph returns **503**; a seed id valid but absent from the
    current graph returns **404**; invalid parameters (no seed, ``ceiling < limit``, unknown
    layer name, out-of-range bounds) return **422**.

    With ``proximity`` (Feature 123) the transcript partners are read from Postgres in one
    read-only snapshot, as the evidence panel reads; a seed absent from the graph but live in
    the library is then served its partners alone instead of a 404. The layer's settings
    (:func:`proximity_settings`) apply only to it, and are validated whatever the layers.

    With ``shared`` (Feature 127) it draws the two seeds and only the partners connected to
    both, on any of the requested layers, from each seed's complete partner set; ``shared``
    and ``shared_first_page`` describe them. Exactly two distinct seeds are required (422
    otherwise). Without it, the response is unchanged.
    """
    if not seed:
        raise APIValidationError(message="At least one seed entity id is required.")
    seed = list(dict.fromkeys(seed))
    if shared and len(seed) != 2:
        raise APIValidationError(
            message="shared needs exactly two different seed entity ids."
        )
    if ceiling < limit:
        raise APIValidationError(
            message="ceiling must be greater than or equal to limit."
        )
    layers = _parse_layers(edge_types)
    # Servability gate (FR-010): never serve from a non-servable graph.
    try:
        servable = await repo.is_servable()
    except GraphUnavailableError as exc:
        raise GraphUnavailableAPIError("The connection graph is unavailable.") from exc
    if not servable:
        raise GraphUnavailableAPIError(
            "The connection graph is rebuilding or not yet loaded."
        )
    with_proximity = layers is not None and EdgeLayer.PROXIMITY in layers
    reads_postgres = with_proximity or shared
    if reads_postgres:
        await proximity_service.begin_read_snapshot(session)
    service = ConnectionService(repo)
    try:
        return await service.neighborhood(
            seed,
            radius=radius,
            limit=limit,
            ceiling=ceiling,
            layers=layers,
            max_category_size=max_category_size,
            session=session if reads_postgres else None,
            proximity=settings,
            proximity_limit=proximity_limit,
            shared=shared,
        )
    except GraphUnavailableError as exc:
        raise GraphUnavailableAPIError(
            "The connection graph became unavailable."
        ) from exc
    except EntityNotInGraphError as exc:
        hint = (
            "The id is valid but is not in the current graph (the graph may be older "
            "than the library)."
        )
        if reads_postgres:
            hint += " It is not a live library entity either."
        raise NotFoundError(
            resource_type="Entity", identifier=str(exc.identifier), hint=hint
        ) from exc


@router.get(
    "/graph/proximity/partners",
    response_model=ProximityPartnerPage,
    summary="Every transcript partner of one entity, paged in the graph's order",
)
async def proximity_partners(
    entity: UUID = Query(..., description="the explored entity"),
    settings: ProximitySettings = Depends(proximity_settings),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_db),
) -> ProximityPartnerPage:
    """The companion list (Feature 123, FR-021): the partners the graph draws, and the rest.

    Same order, settings and counts as the neighbourhood's proximity layer: page 1 with
    ``limit = proximity_limit`` holds exactly the partners the graph draws for this entity.
    Postgres only: every partner is keyed ``entity:<uuid>``, and the client maps it onto the
    graph it has drawn. Read in one read-only snapshot. An unknown, merged or deprecated
    entity is a 404.
    """
    await proximity_service.begin_read_snapshot(session)
    await _require_live(session, entity)
    return await proximity_service.entity_partners(
        session, entity_id=entity, settings=settings, limit=limit, offset=offset
    )


@router.get(
    "/graph/proximity/pair",
    response_model=ProximityPairStatus,
    summary="One pair under the transcript layer's settings, read as the evidence panel reads it",
)
async def proximity_pair(
    a: UUID = Query(..., description="the explored entity"),
    b: UUID = Query(..., description="its partner"),
    settings: ProximitySettings = Depends(proximity_settings),
    session: AsyncSession = Depends(get_db),
) -> ProximityPairStatus:
    """One pair's count, closest gap and "updating" at the window, and whether it matches.

    For a partner added to the graph and the panel's "outside the current settings" notice
    (Feature 123, FR-021, FR-024): read through the panel's own query, so it agrees with the
    panel (P4). Postgres only; ``partner.node_key`` is ``entity:<uuid>``. A pair of one entity
    with itself is a 422 (as for the passages); an unknown, merged or deprecated ``a`` is a
    404. An unknown or non-live ``b`` reads like a partner with nothing within the window
    (``partner`` null), deliberately: the answer to "is it a partner here" is the same.
    """
    if a == b:
        raise APIValidationError(message="a and b must be different entities.")
    await proximity_service.begin_read_snapshot(session)
    await _require_live(session, a)
    return await proximity_service.pair_status(
        session, entity_id=a, partner_id=b, settings=settings
    )


@router.get(
    "/graph/shared-partners",
    response_model=SharedPartnerPage,
    summary="Every partner two seeds share, paged in the shared view's order",
)
async def shared_partners(
    seed: list[UUID] = Query(..., description="exactly two seed entity ids"),
    edge_types: list[str] | None = Query(
        None,
        description=(
            "layers to compare: verified, category, co_occurrence, proximity "
            "(default: verified + category, as the neighbourhood)"
        ),
    ),
    max_category_size: int = Query(
        500, ge=1, description="categories with more members are not compared"
    ),
    settings: ProximitySettings = Depends(proximity_settings),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    repo: Neo4jGraphRepository = Depends(get_graph_repository),
    session: AsyncSession = Depends(get_db),
) -> SharedPartnerPage:
    """The shared view's companion list (Feature 127, FR-012).

    Same set, order and settings as ``/graph/neighborhood?shared=true``: page 1 with
    ``limit`` equal to the neighbourhood's holds exactly the partners it draws. Each page reads
    the complete set again, as the transcript layer's list does. Exactly two distinct seeds
    (422 otherwise); 503 when a graph layer is asked and the graph is not servable (a
    transcript-only list is still served, reading nothing from the graph); 404 for a seed in
    neither the graph nor the library. Read in one read-only snapshot.
    """
    seed = list(dict.fromkeys(seed))
    if len(seed) != 2:
        raise APIValidationError(
            message="shared partners need exactly two different seed entity ids."
        )
    layers = _parse_layers(edge_types) or DEFAULT_EXPLORE_LAYERS
    try:
        servable = await repo.is_servable()
    except GraphUnavailableError as exc:
        if layers - {EdgeLayer.PROXIMITY}:
            raise GraphUnavailableAPIError(
                "The connection graph is unavailable."
            ) from exc
        servable = False
    if not servable and layers - {EdgeLayer.PROXIMITY}:
        raise GraphUnavailableAPIError(
            "The connection graph is rebuilding or not yet loaded."
        )
    await proximity_service.begin_read_snapshot(session)
    try:
        page = await ConnectionService(repo).shared_partners(
            seed,
            session=session,
            layers=layers,
            max_category_size=max_category_size,
            proximity=settings,
            # A transcript-only list still works while the graph is down or rebuilding: it
            # then reads nothing from the graph (a half-loaded one would give wrong keys).
            use_graph=servable,
        )
    except GraphUnavailableError as exc:
        raise GraphUnavailableAPIError(
            "The connection graph became unavailable."
        ) from exc
    except EntityNotInGraphError as exc:
        raise NotFoundError(
            resource_type="Entity",
            identifier=str(exc.identifier),
            hint="The id is in neither the current graph nor the library.",
        ) from exc
    items = page.items[offset : offset + limit]
    return page.model_copy(
        update={
            "items": items,
            "limit": limit,
            "offset": offset,
            "total": len(page.items),
            "summary": page.summary.model_copy(update={"shown": len(items)}),
        }
    )
