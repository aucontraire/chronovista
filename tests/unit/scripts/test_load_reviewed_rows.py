"""The reviewed-layer loader's pure functions and its run paths (Feature 124, US2).

``scripts/graph/load_reviewed.py`` derives the graph's reviewed layer from the library's
verdicts. These tests pin the edges it builds, the parity check that follows a load, and the
loader's exits: declared-not-expected skips, an empty record fails, a dry run prints counts
only, and a parity mismatch exits non-zero without closing the serving-state bracket.

The file-based loader this replaced is frozen below as an oracle (``_old_*``), so the edge
properties Connect reads (type, origin, source, confidence, directed) are shown unchanged for
every file code. Placeholder ids and names only.
"""

from __future__ import annotations

import importlib
import sys
import types
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from chronovista.models.relationship_candidate import PairVerdictRow
from chronovista.services.verdict_import_service import (
    VerdictFileRecord,
    planned_values,
)

_GRAPH_DIR = Path(__file__).resolve().parents[3] / "scripts" / "graph"
_A = uuid.UUID("00000000-0000-4000-8000-000000000001")
_B = uuid.UUID("00000000-0000-4000-8000-000000000002")


@pytest.fixture
def loader() -> types.ModuleType:
    if str(_GRAPH_DIR) not in sys.path:
        sys.path.insert(0, str(_GRAPH_DIR))
    return importlib.import_module("load_reviewed")


def _row(status: str = "associated_with", **over: Any) -> PairVerdictRow:
    base: dict[str, Any] = {
        "entity_a_id": _A,
        "entity_b_id": _B,
        "review_status": status,
        "provenance": {"source": "placeholder-source"},
        "reviewed_by": "placeholder-reviewer",
        "reviewed_at": datetime(2026, 11, 1, tzinfo=UTC),
        "shared_video_count": 7,
        "lift": 12.5,
        "home": "candidate",
    }
    base.update(over)
    return PairVerdictRow(**base)


# --- rows ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "edge_type"),
    [
        ("associated_with", "ASSOCIATED_WITH"),
        ("co_cast", "CO_CAST"),
        ("covers", "COVERS"),
        ("coincidence", "REVIEWED_COINCIDENCE"),
    ],
)
def test_each_verdict_gives_its_mapped_edge(
    loader: types.ModuleType, status: str, edge_type: str
) -> None:
    plan = loader.build_edge_rows([_row(status)], high_only=False)
    assert list(plan.edges) == [edge_type]
    assert plan.edges[edge_type][0].verdict == status


def test_artifact_gives_no_edge(loader: types.ModuleType) -> None:
    plan = loader.build_edge_rows([_row("artifact")], high_only=False)
    assert plan.edges == {} and plan.skipped_medium == {}


@pytest.mark.parametrize(
    ("origin", "confidence"),
    [("suggested-agreed", "medium"), ("reaudited-C", "high"), (None, "high")],
)
def test_confidence_comes_from_the_origin(
    loader: types.ModuleType, origin: str | None, confidence: str
) -> None:
    provenance = {} if origin is None else {"origin": origin}
    # a stale stored confidence is not read: the rule is derived from origin
    provenance["confidence"] = "stale"
    plan = loader.build_edge_rows([_row(provenance=provenance)], high_only=False)
    edge = plan.edges["ASSOCIATED_WITH"][0]
    assert edge.confidence == confidence and edge.origin == origin


@pytest.mark.parametrize(
    ("status", "directed"),
    [
        ("associated_with", True),
        ("co_cast", True),
        ("covers", False),
        ("coincidence", False),
    ],
)
def test_covers_and_coincidence_are_undirected(
    loader: types.ModuleType, status: str, directed: bool
) -> None:
    plan = loader.build_edge_rows([_row(status)], high_only=False)
    (rows,) = plan.edges.values()
    assert rows[0].directed is directed


def test_reviewer_and_date_come_from_the_review_columns(
    loader: types.ModuleType,
) -> None:
    plan = loader.build_edge_rows(
        [_row(provenance={"confirmed_by": "not-this", "source": "s"})],
        high_only=False,
    )
    edge = plan.edges["ASSOCIATED_WITH"][0]
    assert (edge.cb, edge.ca) == ("placeholder-reviewer", "2026-11-01")
    undated = loader.build_edge_rows(
        [_row(reviewed_at=None, reviewed_by=None)], high_only=False
    )
    assert (
        undated.edges["ASSOCIATED_WITH"][0].cb,
        undated.edges["ASSOCIATED_WITH"][0].ca,
    ) == (
        None,
        None,
    )


def test_evidence_is_the_candidates_and_null_for_the_second_home(
    loader: types.ModuleType,
) -> None:
    plan = loader.build_edge_rows(
        [
            _row(),
            _row(
                entity_b_id=uuid.UUID("00000000-0000-4000-8000-000000000003"),
                home="pair",
                shared_video_count=None,
                lift=None,
            ),
        ],
        high_only=False,
    )
    candidate, second = plan.edges["ASSOCIATED_WITH"]
    assert (candidate.sv, candidate.lift) == (7, 12.5)
    assert (second.sv, second.lift) == (None, None)


def test_high_only_keeps_the_high_subset_and_counts_what_it_left_out(
    loader: types.ModuleType,
) -> None:
    plan = loader.build_edge_rows(
        [
            _row(provenance={"origin": "suggested-agreed"}),
            _row("covers", provenance={"origin": "suggested-agreed"}),
            _row("covers"),
        ],
        high_only=True,
    )
    assert {k: len(v) for k, v in plan.edges.items()} == {"COVERS": 1}
    assert plan.skipped_medium == {"ASSOCIATED_WITH": 1, "COVERS": 1}


def test_names_fill_the_endpoint_names_and_missing_ones_are_null(
    loader: types.ModuleType,
) -> None:
    plan = loader.build_edge_rows(
        [_row()], high_only=False, names={_A: "placeholder-name"}
    )
    edge = plan.edges["ASSOCIATED_WITH"][0]
    assert (edge.a, edge.b, edge.na, edge.nb) == (
        str(_A),
        str(_B),
        "placeholder-name",
        None,
    )


def test_the_edge_types_are_the_mappings(loader: types.ModuleType) -> None:
    assert set(loader.REL_TYPES) == {
        "ASSOCIATED_WITH",
        "CO_CAST",
        "COVERS",
        "REVIEWED_COINCIDENCE",
    }


# --- parity ---------------------------------------------------------------------------------

_COUNTS = {
    "associated_with": 594,
    "co_cast": 10,
    "covers": 241,
    "coincidence": 131,
    "artifact": 4,
}
_EDGES = {
    "ASSOCIATED_WITH": 594,
    "CO_CAST": 10,
    "COVERS": 241,
    "REVIEWED_COINCIDENCE": 131,
}


def test_expected_counts_map_the_record_and_leave_artifact_out(
    loader: types.ModuleType,
) -> None:
    assert loader.expected_edge_counts(_COUNTS) == _EDGES


def test_expected_counts_honour_high_only(loader: types.ModuleType) -> None:
    expected = loader.expected_edge_counts(
        _COUNTS, skipped_medium={"ASSOCIATED_WITH": 30}
    )
    assert expected["ASSOCIATED_WITH"] == 564 and expected["COVERS"] == 241


def test_equal_counts_pass(loader: types.ModuleType) -> None:
    assert loader.compare_parity(dict(_EDGES), _EDGES) == []


def test_one_type_off_fails_with_both_counts(loader: types.ModuleType) -> None:
    found = {**_EDGES, "CO_CAST": 9}
    (mismatch,) = loader.compare_parity(found, _EDGES)
    assert (mismatch.edge_type, mismatch.expected, mismatch.found) == ("CO_CAST", 10, 9)
    table = loader.parity_table(found, _EDGES).splitlines()
    assert table[0].split() == ["type", "expected", "found"]
    assert ["CO_CAST", "10", "9", "<-", "differs"] in [line.split() for line in table]
    assert ["COVERS", "241", "241"] in [line.split() for line in table]


def test_a_missing_type_and_an_unexpected_type_both_fail(
    loader: types.ModuleType,
) -> None:
    found = {k: v for k, v in _EDGES.items() if k != "COVERS"}
    found["SOMETHING_ELSE"] = 2
    mismatches = loader.compare_parity(found, _EDGES)
    assert [(m.edge_type, m.expected, m.found) for m in mismatches] == [
        ("COVERS", 241, 0),
        ("SOMETHING_ELSE", 0, 2),
    ]


# --- equivalence with the file-based loader -------------------------------------------------
# Frozen copy of the removed loader's ``edge_type``/``confidence``/row logic. Do not edit.


def _old_edge_type(rec: dict[str, Any]) -> str | None:
    v = rec.get("verdict")
    if v == "R":
        return (
            "CO_CAST"
            if str(rec.get("via", "")).startswith("cast:")
            else "ASSOCIATED_WITH"
        )
    if v == "T":
        return "COVERS"
    if v == "C":
        return "REVIEWED_COINCIDENCE"
    return None


def _old_confidence(rec: dict[str, Any]) -> str:
    return "medium" if rec.get("origin") == "suggested-agreed" else "high"


def _old_row(rec: dict[str, Any]) -> dict[str, Any] | None:
    et = _old_edge_type(rec)
    if not et:
        return None
    return {
        "type": et,
        "confidence": _old_confidence(rec),
        "source": rec.get("source"),
        "origin": rec.get("origin"),
        "directed": et not in {"COVERS", "REVIEWED_COINCIDENCE"},
    }


_FILE_RECORDS: list[dict[str, Any]] = [
    {"verdict": "R"},
    {"verdict": "R", "via": "cast:placeholder-work", "origin": "suggested-agreed"},
    {"verdict": "R", "via": "placeholder-link", "origin": "reaudited-C"},
    {"verdict": "T", "source": "placeholder-source"},
    {"verdict": "T", "via": "cast:placeholder-work", "origin": "suggested-agreed"},
    {"verdict": "C", "origin": "suggested-agreed", "source": "placeholder-source"},
    {"verdict": "C"},
    {"verdict": "A"},
    {"verdict": "?"},
]


@pytest.mark.parametrize("rec", _FILE_RECORDS, ids=lambda r: str(sorted(r.items())))
def test_connects_edge_properties_are_unchanged_from_the_file_loader(
    loader: types.ModuleType, rec: dict[str, Any]
) -> None:
    record = VerdictFileRecord(
        pair=f"{_A}__{_B}", confirmed_by="r", confirmed_at=date(2026, 11, 1), **rec
    )
    stored = planned_values(record)
    row = _row(
        stored.review_status,
        provenance=stored.provenance,
        reviewed_by=stored.reviewed_by,
        reviewed_at=stored.reviewed_at,
    )
    plan = loader.build_edge_rows([row], high_only=False)
    old = _old_row(rec)
    if old is None:
        assert plan.edges == {}
        return
    ((edge_type, (edge,)),) = plan.edges.items()
    new = {
        "type": edge_type,
        "confidence": edge.confidence,
        "source": edge.source,
        "origin": edge.origin,
        "directed": edge.directed,
    }
    assert new == old
    assert (edge.cb, edge.ca) == ("r", "2026-11-01")


def test_both_loaders_write_layer_reviewed(loader: types.ModuleType) -> None:
    src = (_GRAPH_DIR / "load_reviewed.py").read_text()
    assert "e.layer='reviewed'" in src


# --- run paths ------------------------------------------------------------------------------


def _library(loader: types.ModuleType, verdicts: list[PairVerdictRow]) -> Any:
    counts = dict.fromkeys(_COUNTS, 0)
    for v in verdicts:
        counts[v.review_status] += 1
    return loader.LibraryRead(
        verdicts=verdicts, counts=counts, names={_A: "placeholder-name-a"}
    )


@pytest.fixture
def run(loader: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {
        "library": _library(loader, [_row(), _row("artifact")]),
        "found": None,  # graph counts the fake returns; None = whatever was written
        "calls": [],
    }

    async def _read(database_url: str, *, allow_dev: bool) -> Any:
        state["calls"].append("read")
        return state["library"]

    monkeypatch.setattr(loader, "read_library", _read)
    monkeypatch.delenv("CHRONO_REVIEWED_EXPECTED", raising=False)
    return state


def test_declared_not_expected_skips_without_reading(
    loader: types.ModuleType, run: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHRONO_REVIEWED_EXPECTED", "0")
    assert loader.main(["--dry-run"]) == 0
    assert run["calls"] == []


def test_an_expected_layer_with_an_empty_record_fails(
    loader: types.ModuleType, run: dict[str, Any]
) -> None:
    run["library"] = _library(loader, [])
    with pytest.raises(SystemExit) as raised:
        loader.main(["--dry-run"])
    assert raised.value.code not in (0, None)


@pytest.mark.parametrize(
    ("verdicts", "argv"),
    [
        ([_row("artifact")], ["--dry-run"]),
        (
            [_row(provenance={"origin": "suggested-agreed"})],
            ["--dry-run", "--high-only"],
        ),
    ],
    ids=["only-artifacts", "high-only-all-medium"],
)
def test_an_expected_layer_with_no_edges_to_write_fails(
    loader: types.ModuleType,
    run: dict[str, Any],
    verdicts: list[PairVerdictRow],
    argv: list[str],
) -> None:
    run["library"] = _library(loader, verdicts)
    with pytest.raises(SystemExit) as raised:
        loader.main(argv)
    assert raised.value.code not in (0, None)


def test_the_dry_run_prints_counts_and_no_names_or_ids(
    loader: types.ModuleType, run: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert loader.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "placeholder-name-a" not in out and str(_A) not in out
    assert "artifact 1, no edge" in out
    lines = [line.split() for line in out.splitlines()]
    assert [
        ":ASSOCIATED_WITH",
        "1",
        "(high",
        "1,",
        "medium",
        "0,",
        "0",
        "without",
        "candidate",
        "evidence)",
    ] in lines
    assert [
        ":COVERS",
        "0",
        "(high",
        "0,",
        "medium",
        "0,",
        "0",
        "without",
        "candidate",
        "evidence)",
    ] in lines


class _Result:
    def __init__(self, data: list[dict[str, Any]] | None = None) -> None:
        self._data = data or []

    def consume(self) -> None:
        return None

    def single(self) -> dict[str, Any] | None:
        return self._data[0] if self._data else None

    def data(self) -> list[dict[str, Any]]:
        return self._data


class _FakeSession:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state
        self.written: dict[str, int] = {}

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def run(self, cypher: str, **params: Any) -> _Result:
        self.state["cypher"].append(cypher)
        if cypher.startswith("UNWIND"):
            rel = cypher.split("[e:")[1].split("]")[0]
            self.written[rel] = self.written.get(rel, 0) + len(params["rows"])
        if "RETURN type(r) AS t" in cypher:
            found = self.state["found"]
            counts = self.written if found is None else found
            return _Result([{"t": t, "n": n} for t, n in counts.items()])
        if "RETURN count(n) AS n" in cypher:
            return _Result([{"n": 0}])
        if "RETURN m.bracketDepth AS depth" in cypher:
            return _Result([{"depth": self.state["depth_before"]}])
        if "RETURN m.status AS status" in cypher:
            return _Result([self.state["meta_after"]])
        return _Result()


@pytest.fixture
def neo4j(
    loader: types.ModuleType, run: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    run["cypher"] = []
    run["bracket"] = []
    run["depth_before"] = 0
    run["meta_after"] = {"status": "complete", "depth": 0}

    class _Driver:
        def verify_connectivity(self) -> None:
            return None

        def session(self, database: str) -> _FakeSession:
            return _FakeSession(run)

        def close(self) -> None:
            run["bracket"].append("closed")

    fake = types.ModuleType("neo4j")
    fake.GraphDatabase = types.SimpleNamespace(driver=lambda uri, auth: _Driver())  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "neo4j", fake)
    monkeypatch.setattr(
        loader.neo4j_target,
        "resolve",
        lambda allow_remote: ("bolt://x", "u", "p", "db"),
    )
    monkeypatch.setattr(
        loader.serving_state, "enter", lambda s: run["bracket"].append("enter")
    )
    monkeypatch.setattr(
        loader.serving_state, "leave", lambda s: run["bracket"].append("leave")
    )
    return run


def test_a_load_replaces_the_layer_then_leaves_the_bracket_on_parity(
    loader: types.ModuleType, neo4j: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert loader.main([]) == 0
    assert neo4j["bracket"] == ["enter", "leave", "closed"]
    deletes = [c for c in neo4j["cypher"] if "DELETE" in c]
    assert "MATCH ()-[r]->() WHERE r.layer = 'reviewed' DELETE r" in deletes
    assert neo4j["cypher"].index(deletes[0]) < next(
        i for i, c in enumerate(neo4j["cypher"]) if c.startswith("UNWIND")
    )
    out = capsys.readouterr().out
    assert "parity holds" in out and out.splitlines()[-1] == "Done."


def test_the_edge_carries_the_properties_connect_and_explore_read(
    loader: types.ModuleType, neo4j: dict[str, Any]
) -> None:
    assert loader.main([]) == 0
    (cypher,) = [c for c in neo4j["cypher"] if c.startswith("UNWIND")]
    sets = {
        part.split("=")[0].strip() for part in cypher.rsplit(" SET ", 1)[-1].split(",")
    }
    assert sets == {
        "e.verdict",
        "e.confidence",
        "e.source",
        "e.origin",
        "e.confirmedBy",
        "e.confirmedAt",
        "e.via",
        "e.reason",
        "e.sharedVideos",
        "e.lift",
        "e.directed",
        "e.layer",
    }
    assert (
        "e.layer='reviewed'" in cypher
        and "MERGE (a)-[e:ASSOCIATED_WITH]->(b)" in cypher
    )


def test_a_standalone_pass_over_an_open_bracket_says_the_graph_is_not_servable(
    loader: types.ModuleType, neo4j: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    neo4j["meta_after"] = {"status": "loading", "depth": 1}
    assert loader.main([]) == 1
    out = capsys.readouterr().out
    assert "still marked not servable" in out and "serving_state_cli.py end" in out
    assert "Done." not in out


def test_inside_the_orchestrators_bracket_loading_is_expected(
    loader: types.ModuleType, neo4j: dict[str, Any]
) -> None:
    neo4j["depth_before"] = 1
    neo4j["meta_after"] = {"status": "loading", "depth": 1}
    assert loader.main([]) == 0


def test_a_parity_mismatch_exits_non_zero_and_leaves_the_graph_unservable(
    loader: types.ModuleType, neo4j: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    neo4j["found"] = {"ASSOCIATED_WITH": 0}
    assert loader.main([]) == 1
    assert "leave" not in neo4j["bracket"]
    out = capsys.readouterr().out
    assert "Parity check FAILED" in out and "Done." not in out
    assert "parity holds" not in out
    assert ["ASSOCIATED_WITH", "1", "0", "<-", "differs"] in [
        line.split() for line in out.splitlines()
    ]


def test_wipe_reviewed_is_still_accepted(
    loader: types.ModuleType, neo4j: dict[str, Any]
) -> None:
    assert loader.main(["--wipe-reviewed"]) == 0


def test_rows_that_disagree_with_the_counts_stop_before_neo4j(
    loader: types.ModuleType, neo4j: dict[str, Any]
) -> None:
    library = _library(loader, [_row()])
    run_counts = {**library.counts, "covers": 1}
    neo4j["library"] = loader.LibraryRead(
        verdicts=library.verdicts, counts=run_counts, names={}
    )
    assert loader.main([]) == 1
    assert neo4j["bracket"] == [] and neo4j["cypher"] == []


def test_via_and_reason_come_from_the_provenance(loader: types.ModuleType) -> None:
    plan = loader.build_edge_rows(
        [
            _row(
                provenance={
                    "via": "cast:placeholder-work",
                    "reason": "placeholder-reason",
                }
            )
        ],
        high_only=False,
    )
    edge = plan.edges["ASSOCIATED_WITH"][0]
    assert (edge.via, edge.reason) == ("cast:placeholder-work", "placeholder-reason")


def test_a_non_live_endpoint_count_is_reported(
    loader: types.ModuleType, run: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    library = _library(loader, [_row()])
    run["library"] = loader.LibraryRead(
        verdicts=library.verdicts, counts=library.counts, names={}, not_live=1
    )
    assert loader.main(["--dry-run"]) == 0
    assert "of them merged or deprecated: 1" in capsys.readouterr().out


# --- the Postgres target ------------------------------------------------------------------


def _db_target(monkeypatch: pytest.MonkeyPatch, **env: str) -> types.ModuleType:
    for name in (
        "CHRONO_GRAPH_PG_URL",
        "CHRONO_PGHOST",
        "CHRONO_PGPORT",
        "CHRONO_PGUSER",
        "CHRONO_PGDB",
        "CHRONO_PGPASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    if str(_GRAPH_DIR) not in sys.path:
        sys.path.insert(0, str(_GRAPH_DIR))
    return importlib.reload(importlib.import_module("db_target"))


def test_on_a_host_with_nothing_set_the_target_is_the_local_production_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = _db_target(monkeypatch)
    assert target.DEFAULT_URL == (
        "postgresql+asyncpg://chronovista:chronovista@localhost:5435/chronovista"
    )


def test_inside_the_container_the_target_follows_the_chrono_pg_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Receipt: the 2026-12-15 production reload. ``load_reviewed.py`` runs as its own step of
    ``reload_all.sh``, outside ``export_graph.sh``'s exported URL, and reached for localhost.

    Mutation: drop the ``CHRONO_PG*`` fallback from ``db_target``; this goes red.
    """
    target = _db_target(
        monkeypatch,
        CHRONO_PGHOST="postgres",
        CHRONO_PGPORT="5432",
        CHRONO_PGUSER="placeholder-user",
        CHRONO_PGPASSWORD="placeholder-pw",
        CHRONO_PGDB="placeholder-db",
    )
    assert target.DEFAULT_URL == (
        "postgresql+asyncpg://placeholder-user:placeholder-pw@postgres:5432/placeholder-db"
    )


def test_an_explicit_graph_url_still_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    target = _db_target(
        monkeypatch,
        CHRONO_GRAPH_PG_URL="postgresql+asyncpg://u:p@elsewhere:1/x",
        CHRONO_PGHOST="postgres",
    )
    assert target.DEFAULT_URL == "postgresql+asyncpg://u:p@elsewhere:1/x"


def test_the_fallback_defaults_match_export_graph_sh() -> None:
    """The two target mechanisms must agree (Feature 113); pin their defaults together."""
    import re

    script = (_GRAPH_DIR / "export_graph.sh").read_text()
    shell = dict(re.findall(r"\$\{(CHRONO_PG[A-Z]+):-([^}]*)\}", script))
    source = (_GRAPH_DIR / "db_target.py").read_text()
    python = dict(re.findall(r"env\('(CHRONO_PG[A-Z]+)', '([^']*)'\)", source))
    assert python == shell
