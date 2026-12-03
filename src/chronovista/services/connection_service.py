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

from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.models.connection_evidence import (
    ProximityEdgeDetail,
    ProximityLayerSummary,
    ProximitySettings,
)
from chronovista.models.graph_connection import (
    EdgeLayer,
    GraphConnection,
    GraphEdge,
    GraphNode,
    GraphSubgraph,
    SubgraphNode,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.neo4j_graph_repository import (
    DEFAULT_EXPLORE_LAYERS,
    EntityNotInGraphError,
    Neo4jGraphRepository,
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


def proximity_edge_key(a: UUID, b: UUID) -> tuple[UUID, UUID]:
    """One transcript edge per pair, whichever entity was explored (Feature 123, FR-001).

    Proximity is symmetric and stored canonically (smaller id first), so A–B read from A and
    B–A read from B are the same edge.
    """
    return (a, b) if a < b else (b, a)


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
    ) -> GraphSubgraph:
        """Explore-mode neighborhood subgraph (Feature 115), with the transcript layer (Feature 123).

        Without ``EdgeLayer.PROXIMITY`` this is a read-only passthrough: the repository owns the
        Cypher, ranking and assembly, and nothing changes. With it, :meth:`_with_proximity` merges
        each seed's transcript partners, read from Postgres in ``session``, into the graph's
        layers.
        """
        wanted = layers if layers is not None else DEFAULT_EXPLORE_LAYERS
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
                key_of = {seed: seed_keys[seed], partner.entity_id: partner.node_key}
                edges.append(
                    GraphEdge(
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
