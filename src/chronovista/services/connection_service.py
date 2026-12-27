"""ConnectionService — the policy seam over the Neo4j connection repository (Feature 112).

The repository owns the Cypher; this service owns the *policy*. It exists to keep domain
decisions out of the Typer presentation command: ``resolve()`` (token → entity, with the
ambiguous-name policy) and ``_apply_coincidence_policy`` (the US2 scoped, origin-gated
suppression) are real policy that should not live in a CLI renderer. In US1 the policy is
thin — the reviewed-relationship short-circuit, the by-kind ordering, and the single
log-specificity ranking all come from the repository and the result model and flow through
unchanged; US2 adds the coincidence suppression. That a future API could reuse the same seam
is a bonus, not the reason it exists.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.models.connection_evidence import (
    ProximityEdgeDetail,
    ProximityLayerSummary,
    ProximityPartner,
    ProximitySettings,
)
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphConnection,
    GraphEdge,
    GraphNode,
    GraphSubgraph,
    SharedConnection,
    SharedPartner,
    SharedPartnerPage,
    SharedSummary,
    SubgraphNode,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.neo4j_graph_repository import (
    DEFAULT_EXPLORE_LAYERS,
    EntityNotInGraphError,
    Neo4jGraphRepository,
    SeedNeighbors,
    connection_rank,
)
from chronovista.services import proximity_service


def cap_proximity_partners(
    partners_by_entity: Sequence[Sequence[str]],
    *,
    graph_keys: Collection[str],
    quota: int,
    floor: int,
    ceiling: int,
) -> tuple[list[list[str]], bool]:
    """The transcript proximity layer's own quota (Feature 123, FR-019) — pure, beside the cap.

    The other layers are capped by :func:`rank_and_cap_neighbors` and arrive as ``graph_keys``,
    untouched. Each explored entity contributes the first ``quota`` of its already-ordered
    partners (node keys). A partner already among ``graph_keys`` is one node. When the union
    would pass ``ceiling``, the quota shrinks first, one partner at a time for every entity, but
    never below ``floor``, which the caller sizes (at most ``min(proximity_limit, limit)``) and
    reserves room for when it fetches the other layers, so the floor always fits. Returns the
    kept keys per entity, and whether the quota shrank.
    """
    graph = set(graph_keys)
    size = quota
    while True:
        kept = [list(partners[:size]) for partners in partners_by_entity]
        drawn = graph.union(*kept)
        if len(drawn) <= ceiling or size <= floor:
            return kept, size < quota
        size -= 1


# The order layers are listed in a shared summary: the order Explore offers them.
_LAYER_ORDER = (
    EdgeLayer.VERIFIED,
    EdgeLayer.CATEGORY,
    EdgeLayer.CO_OCCURRENCE,
    EdgeLayer.PROXIMITY,
)


def _proximity_edge(
    seed: UUID,
    seed_key: str,
    partner: ProximityPartner,
    partner_key: str,
) -> GraphEdge:
    """A transcript edge between a seed and one of its partners, in canonical order."""
    pair = proximity_edge_key(seed, partner.entity_id)
    key_of = {seed: seed_key, partner.entity_id: partner_key}
    return GraphEdge(
        source_key=key_of[pair[0]],
        target_key=key_of[pair[1]],
        edge_type="PROXIMITY",
        layer=EdgeLayer.PROXIMITY,
        proximity=ProximityEdgeDetail(
            video_count=partner.video_count,
            closest_gap_seconds=partner.closest_gap_seconds,
            verdict=partner.verdict,
            updating=partner.updating,
        ),
    )


def proximity_edge_key(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    """One transcript edge per pair, whichever entity was explored (Feature 123, FR-001).

    Proximity is symmetric and stored canonically (smaller id first), so A–B read from A and
    B–A read from B are the same edge.
    """
    return (a, b) if a < b else (b, a)


class _SharedRead(BaseModel):
    """What the shared view read: the ordered page, the seeds' nodes and their direct edges."""

    page: SharedPartnerPage
    seed_nodes: list[SubgraphNode]
    direct_edges: list[GraphEdge]


class AmbiguousEntityError(LookupError):
    """A CLI token matched more than one entity by name; the user must disambiguate by id."""

    def __init__(self, token: str, matches: list[GraphNode]) -> None:
        super().__init__(f"'{token}' matches {len(matches)} entities")
        self.token = token
        self.matches = matches


class ConnectionService:
    """Answer "how are entity A and entity B connected?" with policy applied."""

    def __init__(self, repository: Neo4jGraphRepository) -> None:
        self._repository = repository

    async def resolve(self, token: str) -> GraphNode:
        """Resolve a CLI token (an entity UUID, or an exact entity name) to a :class:`GraphNode`.

        A token that parses as a UUID is looked up by id directly; anything else is treated as
        an exact (case-insensitive) name. Name resolution is the only branch that can be
        ambiguous — an id matches at most one entity.

        Parameters
        ----------
        token : str
            The user-supplied token: an entity ``entityId`` (UUID) or an exact entity name.

        Returns
        -------
        GraphNode
            The single resolved entity node.

        Raises
        ------
        EntityNotInGraphError
            No entity matches the token.
        AmbiguousEntityError
            The name matches more than one entity (the user must pick by id).
        """
        try:
            entity_id: UUID | None = UUID(token)
        except ValueError:
            entity_id = None
        if entity_id is not None:
            return await self._repository.get_entity_node(entity_id)
        matches = await self._repository.find_entities_by_name(token)
        if not matches:
            raise EntityNotInGraphError(token, kind="name")
        if len(matches) > 1:
            raise AmbiguousEntityError(token, matches)
        return matches[0]

    async def connect(
        self,
        a_id: UUID,
        b_id: UUID,
        *,
        max_hops: int = 4,
        max_category_size: int | None = None,
    ) -> GraphConnection:
        """Every connecting kind between two entities, in by-kind order, plus the reviewed verdict.

        Parameters
        ----------
        a_id, b_id : UUID
            The two entities to connect.
        max_hops : int
            Traversal hop budget for the asserted tier (default 4).
        max_category_size : int | None
            A named tractability bound on a shared category's global size (default ``None`` —
            no cut; rank by log-specificity, never filter by breadth).

        Returns
        -------
        GraphConnection
            ``has_connection`` is False when neither a verdict nor any inferred chain exists.
        """
        result = await self._repository.connection(
            a_id, b_id, max_hops=max_hops, max_category_size=max_category_size
        )
        return self._apply_coincidence_policy(result)

    async def neighborhood(
        self,
        seeds: list[UUID],
        *,
        radius: int = 1,
        limit: int = 60,
        ceiling: int = 250,
        layers: frozenset[EdgeLayer] | None = None,
        max_category_size: int | None = 500,
        session: AsyncSession | None = None,
        proximity: ProximitySettings | None = None,
        proximity_limit: int = 60,
        shared: bool = False,
    ) -> GraphSubgraph:
        """Explore-mode neighborhood subgraph (Feature 115), with the transcript layer (Feature 123).

        Without ``EdgeLayer.PROXIMITY`` this is a read-only passthrough: the repository owns the
        Cypher, ranking and assembly, and nothing changes. With it, :meth:`_with_proximity` merges
        each seed's transcript partners, read from Postgres in ``session``, into the graph's
        layers. With ``shared`` (Feature 127) it is :meth:`_shared_subgraph`: the two seeds and
        the first ``limit`` partners they share; ``radius`` and ``proximity_limit`` do not apply
        there.
        """
        wanted = layers if layers is not None else DEFAULT_EXPLORE_LAYERS
        if shared:
            if session is None:
                raise ValueError("the shared view reads Postgres: pass a session")
            return await self._shared_subgraph(
                seeds,
                session=session,
                layers=wanted,
                max_category_size=max_category_size,
                proximity=proximity or ProximitySettings(),
                limit=min(limit, max(0, ceiling - 2)),
                ceiling=ceiling,
            )
        if EdgeLayer.PROXIMITY not in wanted:
            return await self._repository.neighborhood(
                seeds,
                radius=radius,
                limit=limit,
                ceiling=ceiling,
                layers=layers,
                max_category_size=max_category_size,
            )
        if session is None:
            raise ValueError("the proximity layer reads Postgres: pass a session")
        return await self._with_proximity(
            seeds,
            session=session,
            settings=proximity or ProximitySettings(),
            proximity_limit=proximity_limit,
            graph_layers=wanted - {EdgeLayer.PROXIMITY},
            radius=radius,
            limit=limit,
            ceiling=ceiling,
            max_category_size=max_category_size,
        )

    async def _with_proximity(
        self,
        seeds: list[UUID],
        *,
        session: AsyncSession,
        settings: ProximitySettings,
        proximity_limit: int,
        graph_layers: frozenset[EdgeLayer],
        radius: int,
        limit: int,
        ceiling: int,
        max_category_size: int | None,
    ) -> GraphSubgraph:
        """The graph's layers plus each seed's transcript partners (FR-001, FR-005, FR-019).

        - The partners are read first, so room is reserved only for partners that exist: each
          seed's floor of ``min(proximity_limit, limit)`` partners, capped by how many it has,
          and lowered when many seeds would otherwise leave the other layers below their
          ``limit``. The graph's layers get the rest of the ceiling, with their own limit and
          order, so transcript settings never remove imported context (milestone §2.5), the
          quota can always shrink to its floor, and the whole graph fits the ceiling.
        - A seed absent from the exported graph but live in the library is served its partners
          alone (no imported context); a seed missing from the library is a 404, as before. A
          seed that is no longer live (merged or deprecated since the export) keeps its graph
          layers but gets no transcript partners: a pair with such an entity is never drawn.
        - A partner already in the graph reuses its node key; one absent is ``entity:<uuid>``.
        - A pair is one undirected edge, whichever of its entities was explored.
        """
        seed_nodes = await self._repository.nodes_for_entities(seeds)
        live = await NamedEntityRepository().live_summaries(session, seeds)
        for seed in seeds:
            if seed not in seed_nodes and seed not in live:
                raise EntityNotInGraphError(seed, kind="id")
        explored = [seed for seed in seeds if seed in live]
        absent = [seed for seed in seeds if seed not in seed_nodes]
        pages = [
            await proximity_service.entity_partners(
                session, entity_id=seed, settings=settings, limit=proximity_limit
            )
            for seed in explored
        ]
        spare = ceiling - min(limit, ceiling) - len(absent)
        floor = min(proximity_limit, limit, max(0, spare) // max(1, len(explored)))
        reserved = sum(min(floor, len(page.items)) for page in pages)
        graph_ceiling = max(1, ceiling - len(absent) - reserved)
        present = [seed for seed in seeds if seed in seed_nodes]
        if present and graph_layers:
            base = await self._repository.neighborhood(
                present,
                radius=radius,
                limit=min(limit, graph_ceiling),
                ceiling=graph_ceiling,
                layers=graph_layers,
                max_category_size=max_category_size,
                seed_nodes={seed: seed_nodes[seed] for seed in present},
            )
        else:
            base = GraphSubgraph(
                nodes=[
                    SubgraphNode(node_key=key, node=node)
                    for key, node in (seed_nodes[seed] for seed in present)
                ],
                total_available=len(present),
                seeds=present,
            )
        nodes = {node.node_key: node for node in base.nodes}
        seed_keys: dict[UUID, str] = {}
        for seed in seeds:
            if seed in seed_nodes:
                seed_keys[seed] = seed_nodes[seed][0]
                continue
            seed_keys[seed] = f"entity:{seed}"
            name, entity_type = live[seed]
            nodes[seed_keys[seed]] = SubgraphNode(
                node_key=seed_keys[seed],
                node=GraphNode(
                    entity_id=seed, name=name, label=entity_type, is_bridge=False
                ),
            )

        in_graph = await self._repository.nodes_for_entities(
            sorted({p.entity_id for page in pages for p in page.items})
        )
        # A partner already in the graph reuses its key, or it would be drawn twice.
        placed = [
            [
                (
                    p.model_copy(update={"node_key": in_graph[p.entity_id][0]})
                    if p.entity_id in in_graph
                    else p
                )
                for p in page.items
            ]
            for page in pages
        ]
        kept, shrunk = cap_proximity_partners(
            [[p.node_key for p in partners] for partners in placed],
            graph_keys=nodes.keys(),
            quota=proximity_limit,
            floor=floor,
            ceiling=ceiling,
        )

        edges = list(base.edges)
        drawn: set[tuple[UUID, UUID]] = set()
        added: set[str] = set()
        summaries: list[ProximityLayerSummary] = []
        for seed, page, partners, keep in zip(
            explored, pages, placed, kept, strict=True
        ):
            keep_keys = set(keep)
            shown = 0
            for partner in partners:
                if partner.node_key not in keep_keys:
                    continue
                shown += 1
                if partner.node_key not in nodes:
                    added.add(partner.node_key)
                    nodes[partner.node_key] = SubgraphNode(
                        node_key=partner.node_key,
                        node=(
                            in_graph[partner.entity_id][1]
                            if partner.entity_id in in_graph
                            else GraphNode(
                                entity_id=partner.entity_id,
                                name=partner.name,
                                label=partner.entity_type,
                                is_bridge=False,
                            )
                        ),
                    )
                pair = proximity_edge_key(seed, partner.entity_id)
                if pair in drawn:
                    continue
                drawn.add(pair)
                edges.append(
                    _proximity_edge(seed, seed_keys[seed], partner, partner.node_key)
                )
            summaries.append(page.summary.model_copy(update={"shown": shown}))

        return GraphSubgraph(
            nodes=list(nodes.values()),
            edges=edges,
            truncated=base.truncated or any(s.shown < s.matched for s in summaries),
            # Drawn partners are counted once however many seeds share them; partners beyond
            # each seed's page are counted per seed, so with several seeds M is an upper bound.
            total_available=base.total_available
            + len(absent)
            + len(added)
            + sum(s.matched - s.shown for s in summaries),
            seeds=list(seeds),
            at_ceiling=base.at_ceiling or shrunk or len(nodes) >= ceiling,
            proximity=summaries,
        )

    async def shared_partners(
        self,
        seeds: Sequence[UUID],
        *,
        session: AsyncSession,
        layers: frozenset[EdgeLayer],
        max_category_size: int | None,
        proximity: ProximitySettings,
        use_graph: bool = True,
    ) -> SharedPartnerPage:
        """Every partner two seeds share, in the shared view's order: the ONE home (Feature 127).

        A partner is shared when it is connected to each seed on at least one visible layer; the
        two connections may be on different layers (FR-002), so the intersection is taken here,
        across both stores. Complete, not capped (FR-003): the graph side reads each seed's
        uncapped neighbours (:meth:`Neo4jGraphRepository.seed_neighbors`), the transcript side
        each seed's every matched partner (:func:`proximity_service.entity_partners` with
        ``limit=None``), so its values are the layer's and the panel's (P4). The transcript
        layer's filters apply per seed: a filter that hides one side's pair removes only that
        connection. A seed outside the exported graph can be compared on transcripts only, and a
        seed that is not live (merged or deprecated) on graph layers only; ``unavailable_layers``
        says which. ``use_graph=False`` (a transcript-only request while the graph is
        unavailable or rebuilding) reads nothing from the graph, so partners are keyed
        ``entity:<uuid>``.

        Order (FR-010, FR-011): the weaker of the two transcript connections, more videos first
        (a side without one counts 0); then the strongest other connection to either seed, by
        the neighbourhood's own rank (:func:`connection_rank`); then the name, case-insensitive;
        then the entity id, or the graph key for a category or Wikidata item. So the same data
        and settings always give the same order, and page one of the list is what the graph
        draws. Read-only, meant to run inside one snapshot.
        """
        read = await self._shared_read(
            seeds,
            session=session,
            layers=layers,
            max_category_size=max_category_size,
            proximity=proximity,
            use_graph=use_graph,
        )
        return read.page

    async def _shared_read(
        self,
        seeds: Sequence[UUID],
        *,
        session: AsyncSession,
        layers: frozenset[EdgeLayer],
        max_category_size: int | None,
        proximity: ProximitySettings,
        use_graph: bool = True,
    ) -> _SharedRead:
        """The reads behind :meth:`shared_partners`, with the seeds' own nodes and direct edges."""
        a, b = self._two_seeds(seeds)
        seed_nodes = (
            await self._repository.nodes_for_entities([a, b]) if use_graph else {}
        )
        live = await NamedEntityRepository().live_summaries(session, [a, b])
        for seed in (a, b):
            if seed not in seed_nodes and seed not in live:
                raise EntityNotInGraphError(seed, kind="id")
        keys = {
            seed: seed_nodes[seed][0] if seed in seed_nodes else f"entity:{seed}"
            for seed in (a, b)
        }
        graph_layers = frozenset(layers) - {EdgeLayer.PROXIMITY}
        present = [seed for seed in (a, b) if seed in seed_nodes]
        graph = (
            await self._repository.seed_neighbors(
                [keys[seed] for seed in present],
                layers=graph_layers,
                max_category_size=max_category_size,
            )
            if present and graph_layers
            else SeedNeighbors()
        )
        reach: dict[UUID, dict[str, list[GraphEdge]]] = {
            seed: {k: list(v) for k, v in graph.edges.get(keys[seed], {}).items()}
            for seed in (a, b)
        }
        nodes = dict(graph.nodes)

        summaries: list[ProximityLayerSummary] = []
        if EdgeLayer.PROXIMITY in layers:
            pages = {
                seed: await proximity_service.entity_partners(
                    session, entity_id=seed, settings=proximity, limit=None
                )
                for seed in (a, b)
                if seed in live
            }
            in_graph = (
                await self._repository.nodes_for_entities(
                    sorted({p.entity_id for page in pages.values() for p in page.items})
                )
                if use_graph
                else {}
            )
            for seed, page in pages.items():
                summaries.append(page.summary)
                for partner in page.items:
                    if partner.entity_id in keys:
                        partner_key = keys[partner.entity_id]
                    elif partner.entity_id in in_graph:
                        partner_key, node = in_graph[partner.entity_id]
                        nodes.setdefault(partner_key, node)
                    else:
                        partner_key = f"entity:{partner.entity_id}"
                        nodes.setdefault(
                            partner_key,
                            GraphNode(
                                entity_id=partner.entity_id,
                                name=partner.name,
                                label=partner.entity_type,
                                is_bridge=False,
                            ),
                        )
                    reach[seed].setdefault(partner_key, []).append(
                        _proximity_edge(seed, keys[seed], partner, partner_key)
                    )

        seed_keys = set(keys.values())
        shared_keys = (set(reach[a]) & set(reach[b])) - seed_keys

        def order(row: SharedPartner) -> tuple[int, tuple[int, int], str, str]:
            node = row.node
            weaker = min(row.to_a.transcript_videos, row.to_b.transcript_videos)
            stable = str(node.entity_id) if node.entity_id is not None else row.node_key
            return (
                -weaker,
                connection_rank(graph.best.get(row.node_key)),
                node.name.casefold(),
                stable,
            )

        items = sorted(
            (
                SharedPartner(
                    node_key=key,
                    node=nodes[key],
                    to_a=SharedConnection(seed_entity_id=a, edges=reach[a][key]),
                    to_b=SharedConnection(seed_entity_id=b, edges=reach[b][key]),
                )
                for key in shared_keys
            ),
            key=order,
        )
        compared = [layer for layer in _LAYER_ORDER if layer in layers]
        unavailable = [
            layer
            for layer in compared
            if (layer in graph_layers and len(present) < 2)
            or (layer is EdgeLayer.PROXIMITY and len(live) < 2)
        ]
        # The seeds' direct edges, each once: the graph's from one side (an undirected read
        # returns each from both), the transcript edge from whichever side read it.
        direct = list(reach[a].get(keys[b], []))
        if not any(edge.proximity is not None for edge in direct):
            direct += [e for e in reach[b].get(keys[a], []) if e.proximity is not None]
        seed_subnodes = []
        for seed in (a, b):
            if seed in seed_nodes:
                node = seed_nodes[seed][1]
            else:
                name, entity_type = live[seed]
                node = GraphNode(entity_id=seed, name=name, label=entity_type)
            seed_subnodes.append(SubgraphNode(node_key=keys[seed], node=node))
        return _SharedRead(
            page=SharedPartnerPage(
                summary=SharedSummary(
                    seeds=[a, b],
                    total=len(items),
                    shown=len(items),
                    layers=compared,
                    unavailable_layers=unavailable,
                    proximity=summaries,
                ),
                items=items,
                limit=max(1, len(items)),
                total=len(items),
            ),
            seed_nodes=seed_subnodes,
            direct_edges=direct,
        )

    async def _shared_subgraph(
        self,
        seeds: Sequence[UUID],
        *,
        session: AsyncSession,
        layers: frozenset[EdgeLayer],
        max_category_size: int | None,
        proximity: ProximitySettings,
        limit: int,
        ceiling: int,
    ) -> GraphSubgraph:
        """The shared view's graph (FR-006, FR-009): the seeds and the first ``limit`` partners.

        Only seed–seed and seed–partner edges are drawn, never partner–partner: the view shows
        each partner's two connections. ``shared_first_page`` repeats the drawn partners, so the
        companion list's first page costs no second read.
        """
        read = await self._shared_read(
            seeds,
            session=session,
            layers=layers,
            max_category_size=max_category_size,
            proximity=proximity,
        )
        page = read.page
        drawn = page.items[:limit]
        nodes = {node.node_key: node for node in read.seed_nodes}
        edges = list(read.direct_edges)
        for partner in drawn:
            nodes[partner.node_key] = SubgraphNode(
                node_key=partner.node_key, node=partner.node
            )
            edges.extend(partner.to_a.edges)
            edges.extend(partner.to_b.edges)
        return GraphSubgraph(
            nodes=list(nodes.values()),
            edges=edges,
            truncated=len(drawn) < len(page.items),
            total_available=len(page.items),
            seeds=list(page.summary.seeds),
            at_ceiling=len(nodes) >= ceiling,
            proximity=page.summary.proximity,
            shared=page.summary.model_copy(update={"shown": len(drawn)}),
            shared_first_page=drawn,
        )

    @staticmethod
    def _two_seeds(seeds: Sequence[UUID]) -> tuple[UUID, UUID]:
        if len(seeds) != 2 or seeds[0] == seeds[1]:
            raise ValueError("the shared view compares two different seeds")
        return seeds[0], seeds[1]

    @staticmethod
    def _apply_coincidence_policy(result: GraphConnection) -> GraphConnection:
        """Scoped, origin-gated coincidence suppression (US2).

        A HIGH-confidence coincidence (origin human / reaudited_c) is a reliable negative over
        its ``judged_over`` co-occurrence channels: those chains are dropped. It NEVER suppresses
        an asserted / shared_category / shared_referent chain (the model forbids those in
        ``judged_over``), and every surviving chain is still shown. A ``suggested_agreed``
        coincidence is medium-confidence — treated as no verdict, so nothing is suppressed.
        """
        verdict = result.reviewed_verdict
        if verdict is None or verdict.verdict != "coincidence":
            return result
        if verdict.confidence != "high":
            # suggested_agreed (medium) → treated as no verdict: drop it entirely and suppress
            # nothing, so a medium-only pair doesn't read as having a (negative) verdict.
            return result.model_copy(update={"reviewed_verdict": None})
        suppressed = set(verdict.judged_over)
        kept = [chain for chain in result.chains if chain.kind not in suppressed]
        return result.model_copy(update={"chains": kept})
