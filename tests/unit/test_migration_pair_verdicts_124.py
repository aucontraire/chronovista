"""Feature 124 migration ``0788f59d87b0``: its chain, and a downgrade that refuses to lose data.

The integration database is built from the models (``create_all``), so the migration's own
code is never run there. Once verdicts are imported, ``pair_verdicts`` is their only home, so
the downgrade must refuse while the table holds rows (as ``e8c4a2f6b137`` does for its column).
This loads the module directly and replaces Alembic's ``op`` with a recorder. No database.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "src/chronovista/db/migrations/versions/0788f59d87b0_pair_verdicts_124.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mig_0788f59d87b0", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _recording_op(rows: int) -> tuple[SimpleNamespace, list[str]]:
    calls: list[str] = []

    def bind_execute(_statement: Any) -> SimpleNamespace:
        return SimpleNamespace(scalar_one=lambda: rows)

    op = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(execute=bind_execute),
        drop_index=lambda name, **kw: calls.append(f"drop_index {name}"),
        drop_table=lambda name, **kw: calls.append(f"drop_table {name}"),
    )
    return op, calls


def test_revision_chain() -> None:
    m = _load()
    assert (m.revision, m.down_revision) == ("0788f59d87b0", "e8c4a2f6b137")


def test_the_downgrade_refuses_while_verdicts_are_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mutation: remove the row-count guard; the table is dropped and this goes red."""
    m = _load()
    op, calls = _recording_op(rows=3)
    monkeypatch.setattr(m, "op", op)
    with pytest.raises(RuntimeError, match="3 verdict"):
        m.downgrade()
    assert calls == []


def test_an_empty_table_downgrades_completely(monkeypatch: pytest.MonkeyPatch) -> None:
    m = _load()
    op, calls = _recording_op(rows=0)
    monkeypatch.setattr(m, "op", op)
    m.downgrade()
    assert calls == [
        "drop_index idx_pair_verdicts_entity_b",
        "drop_index idx_pair_verdicts_entity_a",
        "drop_table pair_verdicts",
    ]
