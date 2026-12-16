"""Contract guard: every review verdict is either a known relationship or a badged one (Feature 123).

The graph proximity layer's "No direct imported relationship" filter hides pairs whose verdict is
a known relationship and keeps coincidence and artifact pairs visible with a badge (FR-013,
FR-014). That partition has to cover the verdict set exactly: a new verdict that lands in neither
group would silently show (or hide) pairs nobody decided about. The two copies of the verdicts
already disagree once (the exported graph splits them differently), which is what earned this
guard (FR-015a).

Mutation-verify (before merge): add a verdict to ``VerdictCategory``, put one verdict in both
groups, or delete the contract sentence from the module docstring → this guard goes red.

Feature 124 (#446) adds the graph treatment. The reviewed layer is derived from the library
through ``GRAPH_EDGE_FOR_VERDICT``, and Connect still reads it by hard-coded edge types, so the
mapping, the layer classification and Connect's query must agree. Mutations, each verified red
then reverted:

1. drop a verdict from ``GRAPH_EDGE_FOR_VERDICT``;
2. map a known-relation verdict to an edge ``edge_layer_for`` does not call verified (e.g.
   ``"CO_OCCURS_TAGS"``);
3. map coincidence to ``"ASSOCIATED_WITH"``;
4. add or remove a type in ``get_reviewed_verdict``'s ``IN [...]`` list, or in
   ``_REVIEWED_RELATION``;
5. delete the mapping lines or the precedence sentence from the module docstring.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from pathlib import Path
from typing import get_args

from chronovista.models import relationship_candidate
from chronovista.models.graph_connection import EdgeLayer, edge_layer_for
from chronovista.models.relationship_candidate import (
    BADGED_VERDICTS,
    GRAPH_EDGE_FOR_VERDICT,
    KNOWN_RELATION_VERDICTS,
    VerdictCategory,
)
from chronovista.repositories import neo4j_graph_repository
from chronovista.repositories.neo4j_graph_repository import Neo4jGraphRepository

_REPO = Path(__file__).resolve().parents[3]


def test_the_verdict_set_is_the_one_the_filter_was_decided_for() -> None:
    assert set(get_args(VerdictCategory)) == {
        "associated_with",
        "co_cast",
        "covers",
        "coincidence",
        "artifact",
    }, "The verdict set changed: decide in models/relationship_candidate.py whether the "
    "graph filter hides the new verdict or badges it, then update this guard."


def test_every_verdict_is_hidden_or_badged_and_never_both() -> None:
    assert set(get_args(VerdictCategory)) == KNOWN_RELATION_VERDICTS | BADGED_VERDICTS
    assert not KNOWN_RELATION_VERDICTS & BADGED_VERDICTS


def test_the_partition_is_stated_where_the_verdicts_are_defined() -> None:
    doc = relationship_candidate.__doc__ or ""
    assert "KNOWN_RELATION_VERDICTS" in doc and "BADGED_VERDICTS" in doc


def test_every_verdict_has_a_graph_treatment() -> None:
    assert set(GRAPH_EDGE_FOR_VERDICT) == set(
        get_args(VerdictCategory)
    ), "Every verdict needs an entry in GRAPH_EDGE_FOR_VERDICT (None means no edge)."


def test_a_known_relation_is_a_verified_edge() -> None:
    for verdict in KNOWN_RELATION_VERDICTS:
        edge = GRAPH_EDGE_FOR_VERDICT[verdict]
        assert edge is not None, f"{verdict} must have an edge"
        assert edge_layer_for(edge, "reviewed") is EdgeLayer.VERIFIED, verdict


def test_a_coincidence_is_a_co_occurrence_edge() -> None:
    edge = GRAPH_EDGE_FOR_VERDICT["coincidence"]
    assert edge is not None
    assert edge_layer_for(edge, "reviewed") is EdgeLayer.CO_OCCURRENCE


def _reviewed_verdict_query_types() -> set[str]:
    """The edge types in ``get_reviewed_verdict``'s ``type(r) IN [...]`` Cypher list."""
    source = inspect.getsource(Neo4jGraphRepository.get_reviewed_verdict)
    cypher = "".join(
        node.value
        for node in ast.walk(ast.parse(textwrap.dedent(source)))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )
    start = cypher.index("type(r) IN [") + len("type(r) IN [")
    listed = cypher[start : cypher.index("]", start)]
    return {item.strip().strip("'\"") for item in listed.split(",")}


def test_connect_reads_exactly_the_known_relation_edges() -> None:
    known = {GRAPH_EDGE_FOR_VERDICT[v] for v in KNOWN_RELATION_VERDICTS}
    assert _reviewed_verdict_query_types() == known
    assert set(neo4j_graph_repository._REVIEWED_RELATION) == known
    assert all(
        GRAPH_EDGE_FOR_VERDICT[relation] == edge
        for edge, relation in neo4j_graph_repository._REVIEWED_RELATION.items()
    )


def test_connect_reads_only_the_reviewed_layer() -> None:
    """Edge types are shared, so only the layer says an edge is a verdict (#452).

    Mutation: drop ``AND r.layer = 'reviewed'`` from ``get_reviewed_verdict``, or change the
    loader's stamp; this goes red.
    """
    source = inspect.getsource(Neo4jGraphRepository.get_reviewed_verdict)
    assert "r.layer = 'reviewed'" in source
    loader = (_REPO / "scripts" / "graph" / "load_reviewed.py").read_text()
    assert "e.layer='reviewed'" in loader


def test_the_mapping_and_precedence_are_stated_where_the_verdicts_are_defined() -> None:
    doc = relationship_candidate.__doc__ or ""
    assert "GRAPH_EDGE_FOR_VERDICT" in doc
    for verdict, edge in GRAPH_EDGE_FOR_VERDICT.items():
        assert f"{verdict} -> {edge or 'no edge'}" in doc, verdict
    assert "candidate's verdict takes precedence" in doc
