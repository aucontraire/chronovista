"""The graph loaders count the edges they wrote, not the rows they sent (#455).

Each edge loader matches both endpoints and then MERGEs, so a row whose endpoint is not in
the graph (an entity added since the last full reload, during a partial reload) writes
nothing. The loaders used to add ``len(batch)`` anyway and overstate their "Wrote" line.

A fake session stands in for Neo4j: it lands only the rows whose endpoints it holds, and
answers with that count only when the query asks for it, as the real MATCH would. A loader
that goes back to counting rows sent reports the wrong total here. Placeholder ids only.
"""

from __future__ import annotations

import importlib
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

_GRAPH_DIR = Path(__file__).resolve().parents[3] / "scripts" / "graph"
_PRESENT = {"entity-1", "entity-2", "Q-placeholder-1", "category-1"}


def _module(name: str) -> types.ModuleType:
    if str(_GRAPH_DIR) not in sys.path:
        sys.path.insert(0, str(_GRAPH_DIR))
    return importlib.import_module(name)


class _Result:
    def __init__(self, written: int | None) -> None:
        self._written = written

    def single(self) -> dict[str, int]:
        assert self._written is not None, "the query did not return a count"
        return {"written": self._written}

    def consume(self) -> None:
        return None


class _FakeGraph:
    """Lands a row only when every endpoint it names is in the graph."""

    def __init__(self, endpoints: Callable[[dict[str, Any]], list[str]]) -> None:
        self._endpoints = endpoints

    def run(self, cypher: str, rows: list[dict[str, Any]]) -> _Result:
        landed = sum(all(e in _PRESENT for e in self._endpoints(row)) for row in rows)
        return _Result(landed if "AS written" in cypher else None)


def _semantic(
    rows_missing: int,
) -> tuple[Callable[..., int], list[dict[str, Any]], Any]:
    rows = [
        {
            "src": "entity-1",
            "reltype": "EMPLOYER",
            "targetqid": "Q-placeholder-1",
            "targetIsEntity": "0",
        },
        {
            "src": "entity-2",
            "reltype": "EMPLOYER",
            "targetqid": "Q-placeholder-1",
            "targetIsEntity": "0",
        },
    ] + [
        {
            "src": f"entity-new-{i}",
            "reltype": "EMPLOYER",
            "targetqid": "Q-placeholder-1",
            "targetIsEntity": "0",
        }
        for i in range(rows_missing)
    ]
    return (
        _module("load_semantic").load_edges,
        rows,
        lambda r: [r["src"], r["targetqid"]],
    )


def _cooccur(rows_missing: int) -> tuple[Callable[..., int], list[dict[str, Any]], Any]:
    rows = [
        {"e1": "entity-1", "e2": "entity-2", "reltype": "CO_OCCURS_TITLE", "n": "5"}
    ] + [
        {
            "e1": "entity-1",
            "e2": f"entity-new-{i}",
            "reltype": "CO_OCCURS_TITLE",
            "n": "5",
        }
        for i in range(rows_missing)
    ]
    return _module("load_neo4j").load_edges, rows, lambda r: [r["e1"], r["e2"]]


def _category(
    rows_missing: int,
) -> tuple[Callable[..., int], list[dict[str, Any]], Any]:
    rows = [
        {"entityId": "entity-1", "categoryName": "category-1"},
        {"entityId": "entity-2", "categoryName": "category-1"},
    ] + [
        {"entityId": f"entity-new-{i}", "categoryName": "category-1"}
        for i in range(rows_missing)
    ]
    return (
        _module("load_categories").load_category_edges,
        rows,
        lambda r: [r["entityId"], r["categoryName"]],
    )


_LOADERS = {"semantic": _semantic, "cooccur": _cooccur, "category": _category}


@pytest.mark.parametrize("loader", sorted(_LOADERS))
def test_a_row_without_its_endpoint_is_not_counted_and_is_reported(
    loader: str, capsys: pytest.CaptureFixture[str]
) -> None:
    load, rows, endpoints = _LOADERS[loader](rows_missing=2)
    written = load(_FakeGraph(endpoints), rows, 2)
    out = capsys.readouterr().out
    assert written == len(rows) - 2
    assert "2 rows skipped: endpoint not in graph" in out
    assert "full reload" in out


@pytest.mark.parametrize("loader", sorted(_LOADERS))
def test_no_skip_line_when_every_row_lands(
    loader: str, capsys: pytest.CaptureFixture[str]
) -> None:
    load, rows, endpoints = _LOADERS[loader](rows_missing=0)
    assert load(_FakeGraph(endpoints), rows, 2) == len(rows)
    assert "skipped: endpoint" not in capsys.readouterr().out
