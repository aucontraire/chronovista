"""Unit tests for ConnectionService + the connection-explorer Cypher safety guards (F112).

Two layers:

* **Service policy** (mocked repository): token resolution (id vs exact name, not-found,
  ambiguous) and parameter-preserving delegation.
* **Cypher contract guards** (real repository + a recording fake driver): FR-008 (the read
  path issues no write clause) and FR-016 (no ``LIMIT``-as-filter on a variable-length
  match — which would make "no connection" a sampling artifact rather than a proven
  absence). These run the *real* repository query-builders against a fake session that
  records every query, so a future edit that adds a write or bounds the traversal with
  ``LIMIT`` fails right here.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from chronovista.models.connection_evidence import (
    ProximityLayerSummary,
    ProximityPartner,
    ProximityPartnerPage,
    ProximitySettings,
)
from chronovista.models.graph_connection import (
    ConnectionChain,
    ConnectionKind,
    EdgeLayer,
    GraphConnection,
    GraphNode,
    GraphSubgraph,
    PathStep,
    ReviewedVerdict,
    SubgraphNode,
)
from chronovista.repositories import neo4j_graph_repository
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.neo4j_graph_repository import (
    EntityNotInGraphError,
    Neo4jGraphRepository,
)
from chronovista.services import proximity_service
from chronovista.services.connection_service import (
    AmbiguousEntityError,
    ConnectionService,
)

pytestmark = pytest.mark.asyncio


def _node(name: str = "E") -> GraphNode:
    return GraphNode(entity_id=uuid4(), name=name)


def _chain(kind: ConnectionKind, end: GraphNode, **kw: Any) -> ConnectionChain:
    return ConnectionChain(
        kind=kind, steps=[PathStep(edge_type="E", kind=kind, to_node=end)], **kw
    )


# --- Service policy (mocked repository) ---------------------------------------------------


class TestConnectionServicePolicy:
    async def test_connect_delegates_with_all_params(self) -> None:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        a, b = uuid4(), uuid4()
        expected = GraphConnection(
            entity_a=_node(), entity_b=_node(), searched_max_hops=4
        )
        repo.connection.return_value = expected
        service = ConnectionService(repo)

        result = await service.connect(a, b, max_hops=3, max_category_size=500)

        assert result is expected
        repo.connection.assert_awaited_once_with(
            a, b, max_hops=3, max_category_size=500
        )

    async def test_resolve_uuid_token_looks_up_by_id(self) -> None:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        node = _node()
        repo.get_entity_node.return_value = node
        service = ConnectionService(repo)

        resolved = await service.resolve(str(uuid4()))

        assert resolved is node
        repo.get_entity_node.assert_awaited_once()
        repo.find_entities_by_name.assert_not_awaited()

    async def test_resolve_exact_name_single_match(self) -> None:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        node = _node("Alpha")
        repo.find_entities_by_name.return_value = [node]
        service = ConnectionService(repo)

        resolved = await service.resolve("Alpha")

        assert resolved is node
        repo.get_entity_node.assert_not_awaited()

    async def test_resolve_name_not_found_raises(self) -> None:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        repo.find_entities_by_name.return_value = []
        service = ConnectionService(repo)

        with pytest.raises(EntityNotInGraphError):
            await service.resolve("nobody")

    async def test_resolve_ambiguous_name_raises_with_matches(self) -> None:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        matches = [_node("Dup"), _node("Dup")]
        repo.find_entities_by_name.return_value = matches
        service = ConnectionService(repo)

        with pytest.raises(AmbiguousEntityError) as excinfo:
            await service.resolve("Dup")
        assert excinfo.value.matches == matches
        assert excinfo.value.token == "Dup"


# --- Cypher contract guards (real repository + recording fake driver) ---------------------


class _FakeResult:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def single(self) -> dict[str, Any] | None:
        return self._records[0] if self._records else None

    def __aiter__(self) -> Any:
        return self._agen()

    async def _agen(self) -> Any:
        for record in self._records:
            yield record


class _FakeSession:
    def __init__(self, log: list[str]) -> None:
        self._log = log

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, query: str, **params: Any) -> _FakeResult:
        self._log.append(query)
        # Only get_entity_node must yield a row (else EntityNotInGraphError short-circuits
        # the traversal before the other tiers run); every other query returns empty so all
        # the tier queries still get issued and recorded.
        if "AS kb_degree" in query:
            return _FakeResult(
                [
                    {
                        "entity_id": str(uuid4()),
                        "name": "E",
                        "entity_type": "PERSON",
                        "kb_degree": 3,
                    }
                ]
            )
        if "(m:Meta" in query:
            # A complete build with one declared layer, so health() does not short-circuit and
            # goes on to issue the per-layer presence probes (which this guard then scans).
            return _FakeResult(
                [
                    {
                        "status": "complete",
                        "loaded_at": None,
                        "declared_layers": ["observed"],
                    }
                ]
            )
        return _FakeResult([])


class _RecordingClient:
    """A duck-typed Neo4jClient whose session records every Cypher query issued."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def session(self) -> _FakeSession:
        return _FakeSession(self.queries)


# Enforce the PROPERTY (read-only), not the uppercase convention that currently satisfies it:
# case-insensitive, and catch the APOC write procedures a bare-keyword scan would miss.
_WRITE_CLAUSE = re.compile(
    r"\b(?:CREATE|MERGE|SET|DELETE|REMOVE|DROP)\b|\bapoc\.(?:create|merge|refactor)\.",
    re.IGNORECASE,
)

# A variable-length relationship pattern — `[*1..4]`, `[r*1..3]`, `[:T*]`, etc. A bare
# `"[*" in q` check misses the named/typed forms, so match a `[` then any non-`]` run then `*`.
_VAR_LENGTH = re.compile(r"\[[^\]]*\*")

# The repository methods the recording guards actually drive: connection() transitively, plus
# resolve()'s name path (find_entities_by_name) and the serving-state reads (health → read_meta +
# the presence probes; entity_ids_in_graph for the picker). Pinned against the AST truth below so a
# NEW query-builder method can't escape the FR-008/FR-016 guards by living off another path.
_EXERCISED_QUERY_METHODS = {
    "get_entity_node",
    "find_entities_by_name",
    "_entity_count",
    "get_reviewed_verdict",
    "get_coincidence_verdict",
    "chain",
    "shared_referents",
    "shared_category_chain",
    "co_occurrence_chains",
    "entity_ids_in_graph",
    "health",
    "read_meta",
    "nodes_for_entities",
    "_neighbor_edges",
    "_mesh_edges",
}


async def _exercise_all_query_methods(repo: Neo4jGraphRepository) -> None:
    """Drive every query-issuing path so the recording client sees every query it builds."""
    await repo.connection(uuid4(), uuid4())
    await repo.find_entities_by_name("x")
    await repo.health()  # exercises read_meta + the per-layer presence probes
    await repo.entity_ids_in_graph([uuid4()])
    # Feature 115 Explore-mode query builders. Issued directly so the FR-008/FR-016 scans see
    # them: neighborhood() delegates to these three and holds no session.run of its own.
    await repo.nodes_for_entities([uuid4()])
    await repo._neighbor_edges(["node-a"], 500)
    await repo._mesh_edges(["node-a", "node-b"], frozenset())


def _query_builder_methods() -> set[str]:
    """AST: names of Neo4jGraphRepository methods that issue a ``session.run(...)`` query."""
    tree = ast.parse(Path(neo4j_graph_repository.__file__).read_text())
    cls = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "Neo4jGraphRepository"
    )
    found: set[str] = set()
    for method in cls.body:
        if not isinstance(method, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for sub in ast.walk(method):
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and sub.func.attr == "run"
                and isinstance(sub.func.value, ast.Name)
                and sub.func.value.id == "session"
            ):
                found.add(method.name)
                break
    return found


# Cypher-shaped string literals (uppercase clause keywords). Used by the companion guard so a
# method issuing Cypher via a path other than session.run (e.g. the driver's top-level
# execute_query) is still caught — the session.run scan alone would miss it.
_CYPHER_LITERAL = re.compile(r"\b(?:MATCH|MERGE|CREATE|DELETE|RETURN|UNWIND)\b")


def _cypher_literal_methods() -> set[str]:
    """AST: Neo4jGraphRepository methods holding a Cypher-shaped string literal."""
    tree = ast.parse(Path(neo4j_graph_repository.__file__).read_text())
    cls = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "Neo4jGraphRepository"
    )
    found: set[str] = set()
    for method in cls.body:
        if not isinstance(method, ast.AsyncFunctionDef | ast.FunctionDef):
            continue
        for sub in ast.walk(method):
            if (
                isinstance(sub, ast.Constant)
                and isinstance(sub.value, str)
                and _CYPHER_LITERAL.search(sub.value)
            ):
                found.add(method.name)
                break
    return found


class TestConnectionCypherGuards:
    async def test_connection_issues_no_write_clause(self) -> None:
        client = _RecordingClient()
        repo = Neo4jGraphRepository(client)  # type: ignore[arg-type]

        await _exercise_all_query_methods(repo)

        assert client.queries, "expected the traversal to issue queries"
        offenders = [q for q in client.queries if _WRITE_CLAUSE.search(q)]
        assert offenders == [], f"FR-008: write clause(s) in read path: {offenders}"

    async def test_variable_length_match_carries_no_limit(self) -> None:
        client = _RecordingClient()
        repo = Neo4jGraphRepository(client)  # type: ignore[arg-type]

        await _exercise_all_query_methods(repo)

        # A variable-length pattern is written `[*...]`; it must never be bounded by LIMIT.
        offenders = [
            q for q in client.queries if _VAR_LENGTH.search(q) and "LIMIT" in q.upper()
        ]
        assert (
            offenders == []
        ), f"FR-016: variable-length match bounded by LIMIT: {offenders}"

    async def test_guard_exercises_every_query_builder(self) -> None:
        # The guards only see queries the exercised methods issue; pin the exercised set to
        # the AST truth so adding (or dropping) a query-builder method fails here loudly.
        builders = _query_builder_methods()
        assert builders == _EXERCISED_QUERY_METHODS, (
            "query-builder methods drifted from the guard's exercised set — "
            f"new/unguarded: {sorted(builders - _EXERCISED_QUERY_METHODS)}; "
            f"stale: {sorted(_EXERCISED_QUERY_METHODS - builders)}"
        )

    async def test_no_cypher_builder_escapes_via_a_non_session_path(self) -> None:
        # Companion guard: a method could issue Cypher via the driver's top-level
        # execute_query() and be invisible to a session.run-keyed scan. Pin every method
        # holding a Cypher-shaped literal to the exercised set, so one fails here instead of
        # slipping both the session.run scan and the FR-008/FR-016 guards.
        literal_methods = _cypher_literal_methods()
        # Subset, not equality: a method may issue Cypher via session.run using a Cypher CONSTANT
        # imported from serving_state (health, read_meta) — exercised and caught by the session.run
        # scan above, but holding no inline literal. The contract this guard enforces is the
        # converse — every method that DOES hold a Cypher literal is in the exercised set, so one
        # issuing it via a non-session path (driver.execute_query) cannot escape the scans.
        assert literal_methods <= _EXERCISED_QUERY_METHODS, (
            "a method holding a Cypher literal is not in the guard's exercised set — "
            f"unguarded: {sorted(literal_methods - _EXERCISED_QUERY_METHODS)}"
        )


# --- US2 self-suppression (SC-002): a broad-grouping-only overlap is never emitted ---------


class _ScriptedSession:
    def __init__(self, script: dict[str, list[dict[str, Any]]]) -> None:
        self._script = script

    async def __aenter__(self) -> _ScriptedSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, query: str, **params: Any) -> _FakeResult:
        for substring, rows in self._script.items():
            if substring in query:
                return _FakeResult(rows)
        return _FakeResult([])


class _ScriptedClient:
    """A fake client returning canned rows for the first query matching a substring key."""

    def __init__(self, script: dict[str, list[dict[str, Any]]]) -> None:
        self._script = script

    def session(self) -> _ScriptedSession:
        return _ScriptedSession(self._script)


def _category_row(global_size: int, b_id: str) -> dict[str, Any]:
    return {
        "cat_name": "C",
        "global_size": global_size,
        "b_id": b_id,
        "b_name": "B",
        "b_type": "PERSON",
    }


class TestUS2CategorySelfSuppression:
    async def test_broad_only_category_is_not_emitted(self) -> None:
        # Every shared category near-universal (globalSize >= 1e6) ⇒ each term 0 ⇒ score 0 ⇒
        # None. SC-002: a broad-grouping-only overlap is absent, not shown-and-labeled.
        client = _ScriptedClient(
            {"IN_CATEGORY": [_category_row(2_000_000, str(uuid4()))]}
        )
        repo = Neo4jGraphRepository(client)  # type: ignore[arg-type]
        assert await repo.shared_category_chain(uuid4(), uuid4()) is None

    async def test_specific_category_is_emitted_with_positive_score(self) -> None:
        client = _ScriptedClient({"IN_CATEGORY": [_category_row(5, str(uuid4()))]})
        repo = Neo4jGraphRepository(client)  # type: ignore[arg-type]
        chain = await repo.shared_category_chain(uuid4(), uuid4())
        assert chain is not None and chain.score is not None and chain.score > 0.0

    async def test_one_specific_among_broad_is_emitted(self) -> None:
        # The count enters as the number of terms: a single specific category rescues an
        # otherwise-broad overlap (sum > 0), so it is emitted rather than suppressed.
        bid = str(uuid4())
        client = _ScriptedClient(
            {"IN_CATEGORY": [_category_row(2_000_000, bid), _category_row(10, bid)]}
        )
        repo = Neo4jGraphRepository(client)  # type: ignore[arg-type]
        chain = await repo.shared_category_chain(uuid4(), uuid4())
        assert chain is not None and chain.score is not None and chain.score > 0.0


# --- US2 coincidence policy: scoped, origin-gated co-occurrence suppression (T023) ----------


class TestUS2CoincidencePolicy:
    @staticmethod
    def _result(
        end: GraphNode, verdict: ReviewedVerdict, chains: list[ConnectionChain]
    ) -> GraphConnection:
        return GraphConnection(
            entity_a=_node("A"),
            entity_b=end,
            reviewed_verdict=verdict,
            chains=chains,
            searched_max_hops=4,
        )

    async def _connect_through(self, result: GraphConnection) -> GraphConnection:
        repo = AsyncMock(spec=Neo4jGraphRepository)
        repo.connection.return_value = result
        return await ConnectionService(repo).connect(uuid4(), uuid4())

    async def test_high_coincidence_suppresses_co_occurrence_keeps_rest(self) -> None:
        # origin 'human' ⇒ high confidence ⇒ the pair's co-occurrence is dropped, but the
        # asserted and shared_category chains (never in judged_over) are kept and shown.
        b = _node("B")
        verdict = ReviewedVerdict(verdict="coincidence", origin="human")
        out = await self._connect_through(
            self._result(
                b,
                verdict,
                [
                    _chain(ConnectionKind.ASSERTED, b, score=3.0),
                    _chain(ConnectionKind.SHARED_CATEGORY, b, score=5.0),
                    _chain(ConnectionKind.CO_OCCURRENCE_TRANSCRIPT, b),
                    _chain(ConnectionKind.CO_OCCURRENCE_TAGS, b),
                ],
            )
        )
        kinds = {c.kind for c in out.chains}
        assert ConnectionKind.CO_OCCURRENCE_TRANSCRIPT not in kinds
        assert ConnectionKind.CO_OCCURRENCE_TAGS not in kinds
        assert {ConnectionKind.ASSERTED, ConnectionKind.SHARED_CATEGORY} <= kinds

    async def test_medium_coincidence_suppresses_nothing(self) -> None:
        # origin 'suggested_agreed' ⇒ medium ⇒ treated as no verdict: co-occurrence survives.
        b = _node("B")
        verdict = ReviewedVerdict(verdict="coincidence", origin="suggested_agreed")
        out = await self._connect_through(
            self._result(
                b, verdict, [_chain(ConnectionKind.CO_OCCURRENCE_TRANSCRIPT, b)]
            )
        )
        assert ConnectionKind.CO_OCCURRENCE_TRANSCRIPT in {c.kind for c in out.chains}
        assert out.reviewed_verdict is None  # dropped: treated as no verdict

    async def test_relationship_verdict_never_suppresses_chains(self) -> None:
        # A relationship verdict is a positive — the inferred chains are always shown alongside.
        b = _node("B")
        verdict = ReviewedVerdict(
            verdict="relationship", relation="associated_with", origin="human"
        )
        out = await self._connect_through(
            self._result(
                b, verdict, [_chain(ConnectionKind.CO_OCCURRENCE_TRANSCRIPT, b)]
            )
        )
        assert ConnectionKind.CO_OCCURRENCE_TRANSCRIPT in {c.kind for c in out.chains}


# ----- Feature 123: the transcript proximity layer merged into the neighbourhood ----------


class _GraphFake:
    """A graph repository that honours ``limit`` and ``ceiling`` like the real one: it draws
    the seeds plus as many synthetic neighbours as the caps allow, out of ``available``.
    """

    def __init__(self, in_graph: set[UUID], available: int = 1000) -> None:
        self.in_graph = in_graph
        self.available = available
        self.calls: list[dict[str, Any]] = []

    async def nodes_for_entities(
        self, entity_ids: list[UUID]
    ) -> dict[UUID, tuple[str, GraphNode]]:
        return {
            e: (f"n-{e}", GraphNode(entity_id=e, name="In graph", label="person"))
            for e in entity_ids
            if e in self.in_graph
        }

    async def neighborhood(self, seeds: list[UUID], **kwargs: Any) -> GraphSubgraph:
        self.calls.append(kwargs)
        room = max(0, min(kwargs["limit"], kwargs["ceiling"]) - len(seeds))
        drawn = min(room, self.available)
        nodes = [
            SubgraphNode(
                node_key=f"n-{s}", node=GraphNode(entity_id=s, name="S", label="person")
            )
            for s in seeds
        ] + [
            SubgraphNode(
                node_key=f"g{i}", node=GraphNode(entity_id=uuid4(), name="G", label="x")
            )
            for i in range(drawn)
        ]
        return GraphSubgraph(
            nodes=nodes,
            truncated=drawn < self.available,
            total_available=len(seeds) + self.available,
            seeds=seeds,
        )


def _page(
    entity_id: UUID, partners: list[tuple[UUID, int]], limit: int = 60
) -> ProximityPartnerPage:
    items = [
        ProximityPartner(
            entity_id=p,
            name="Ilsa Varga",
            entity_type="person",
            node_key=f"entity:{p}",
            video_count=videos,
            closest_gap_seconds=1.0,
        )
        for p, videos in partners
    ]
    return ProximityPartnerPage(
        summary=ProximityLayerSummary(
            entity_id=entity_id,
            settings=ProximitySettings(),
            state="partners" if items else "no_partner_in_window",
            at_window=len(items),
            matched=len(items),
            shown=min(len(items), limit),
        ),
        items=items[:limit],
        limit=limit,
        total=len(items),
    )


class TestProximityMerge:
    """FR-001, FR-005, FR-019: how ``_with_proximity`` composes the layers (tested and
    mutation-verified, as FR-019 and FR-028 require). Postgres reads are stubbed."""

    @pytest.fixture
    def stub_reads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> dict[UUID, list[tuple[UUID, int]]]:
        partners: dict[UUID, list[tuple[UUID, int]]] = {}

        async def entity_partners(
            session: Any, *, entity_id: UUID, settings: Any, limit: int, **_: Any
        ) -> ProximityPartnerPage:
            return _page(entity_id, partners.get(entity_id, []), limit)

        async def live_summaries(
            self: Any, session: Any, ids: list[UUID]
        ) -> dict[UUID, tuple[str, str]]:
            return dict.fromkeys(ids, ("Quade Marlowe", "person"))

        monkeypatch.setattr(proximity_service, "entity_partners", entity_partners)
        monkeypatch.setattr(NamedEntityRepository, "live_summaries", live_summaries)
        return partners

    @staticmethod
    async def _merge(
        graph: _GraphFake, seeds: list[UUID], **kwargs: Any
    ) -> GraphSubgraph:
        params: dict[str, Any] = {"limit": 60, "ceiling": 250, "proximity_limit": 60}
        params.update(kwargs)
        return await ConnectionService(graph).neighborhood(  # type: ignore[arg-type]
            seeds,
            layers=frozenset({EdgeLayer.VERIFIED, EdgeLayer.PROXIMITY}),
            session=object(),  # type: ignore[arg-type]
            **params,
        )

    async def test_room_is_reserved_only_for_partners_that_exist(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        seed = uuid4()
        stub_reads[seed] = [(uuid4(), 1) for _ in range(3)]
        graph = _GraphFake({seed})
        await self._merge(graph, [seed])
        assert graph.calls[0]["ceiling"] == 247  # 3 partners reserved, not 60

    async def test_no_partners_leaves_the_graph_its_whole_ceiling(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        seed = uuid4()
        graph = _GraphFake({seed})
        await self._merge(graph, [seed], radius=2)
        assert graph.calls[0]["ceiling"] == 250

    async def test_partners_get_what_the_ceiling_leaves_after_imported_context(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        seed = uuid4()
        stub_reads[seed] = [(uuid4(), 1) for _ in range(100)]
        graph = _GraphFake({seed})
        sg = await self._merge(graph, [seed], ceiling=100)
        assert graph.calls[0]["ceiling"] == 60  # imported context keeps its limit
        assert len(sg.nodes) == 100  # 60 graph nodes + 40 partners: the ceiling
        (summary,) = sg.proximity
        assert (summary.shown, summary.matched) == (40, 100)
        assert sg.truncated is True
        assert sg.at_ceiling is True
        assert sg.total_available >= len(sg.nodes)

    async def test_a_limit_equal_to_the_ceiling_leaves_no_room_for_partners(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        # Imported context owns the whole ceiling, so no partner fits; the summary still
        # discloses how many matched (FR-020), so the layer never silently reads as empty.
        seed = uuid4()
        stub_reads[seed] = [(uuid4(), 1) for _ in range(5)]
        sg = await self._merge(_GraphFake({seed}), [seed], limit=250)
        (summary,) = sg.proximity
        assert (summary.shown, summary.matched) == (0, 5)
        assert len(sg.nodes) <= 250

    async def test_many_seeds_never_squeeze_imported_context_below_its_limit(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        seeds = [uuid4() for _ in range(5)]
        for seed in seeds:
            stub_reads[seed] = [(uuid4(), 1) for _ in range(60)]
        graph = _GraphFake(set(seeds))
        sg = await self._merge(graph, seeds)
        assert graph.calls[0]["ceiling"] >= 60
        assert len(sg.nodes) <= 250

    async def test_two_seeds_partnered_with_each_other_are_one_edge(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        a, b = uuid4(), uuid4()
        stub_reads[a] = [(b, 3)]
        stub_reads[b] = [(a, 3)]
        sg = await self._merge(_GraphFake({a, b}), [a, b])
        edges = [e for e in sg.edges if e.layer is EdgeLayer.PROXIMITY]
        assert len(edges) == 1
        assert edges[0].proximity is not None and edges[0].proximity.video_count == 3
        lo, hi = sorted((a, b))
        assert (edges[0].source_key, edges[0].target_key) == (f"n-{lo}", f"n-{hi}")

    async def test_proximity_only_counts_its_seeds_in_the_total(
        self, stub_reads: dict[UUID, list[tuple[UUID, int]]]
    ) -> None:
        seed = uuid4()
        stub_reads[seed] = [(uuid4(), 1) for _ in range(61)]
        sg = await ConnectionService(_GraphFake(set())).neighborhood(  # type: ignore[arg-type]
            [seed],
            layers=frozenset({EdgeLayer.PROXIMITY}),
            session=object(),  # type: ignore[arg-type]
        )
        assert len(sg.nodes) == 61  # the absent seed + 60 partners
        assert sg.total_available == 62  # one partner beyond the quota
        assert sg.truncated is True
