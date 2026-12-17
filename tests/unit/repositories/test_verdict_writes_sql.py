"""The verdict writes set exactly the verdict columns (Feature 124, constitution: SQL is checked).

Each write is captured as a statement and compiled, and its SET clause compared with the
verdict columns. A write that dropped ``updated_at`` (``ON CONFLICT DO UPDATE`` does not fire
the ORM's ``onupdate``), or that touched a candidate's evidence or identity, fails here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql.dml import OnConflictDoUpdate
from sqlalchemy.sql.dml import Delete, Insert, Update

from chronovista.models.relationship_candidate import PairVerdictCreate, VerdictValues
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)

pytestmark = pytest.mark.asyncio

VERDICT_COLUMNS = {
    "review_status",
    "review_taxonomy_version",
    "reviewed_by",
    "reviewed_at",
    "provenance",
    "updated_at",
}


def _session() -> tuple[MagicMock, list[Any]]:
    captured: list[Any] = []

    async def execute(statement: Any, *args: Any, **kwargs: Any) -> MagicMock:
        captured.append(statement)
        return MagicMock(rowcount=1)

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute)
    return session, captured


def _ids() -> tuple[uuid.UUID, uuid.UUID]:
    a, b = uuid.uuid4(), uuid.uuid4()
    return (a, b) if a < b else (b, a)


async def test_the_candidate_write_sets_only_the_verdict_columns() -> None:
    session, captured = _session()
    lo, hi = _ids()
    await RelationshipCandidateRepository().set_candidate_verdict(
        session,
        entity_a_id=lo,
        entity_b_id=hi,
        values=VerdictValues(
            review_status="covers",
            review_taxonomy_version="rtca-v1",
            reviewed_at=datetime(2026, 11, 1, tzinfo=UTC),
            provenance={"verdict_source": "verdicts.jsonl"},
        ),
        expected_status=None,
    )
    (statement,) = captured
    assert isinstance(statement, Update)
    assert {c.key for c in statement._values} == VERDICT_COLUMNS  # type: ignore[union-attr]
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    # the provenance keeps generation keys: verdict keys removed, then the new ones added
    assert "provenance=((relationship_candidates.provenance - " in sql
    # the row is chosen by both ids, each bound to its own side (a swap or a dropped id fails)
    where = sql.split(" WHERE ", 1)[1]
    assert "relationship_candidates.entity_a_id = %(entity_a_id_1)s" in where
    assert "relationship_candidates.entity_b_id = %(entity_b_id_1)s" in where
    assert (compiled.params["entity_a_id_1"], compiled.params["entity_b_id_1"]) == (
        lo,
        hi,
    )
    # compare-and-set: only a row still holding the planned-against status is written
    assert "relationship_candidates.review_status IS NOT DISTINCT FROM " in sql


async def test_the_pair_verdict_upsert_updates_only_the_verdict_columns() -> None:
    session, captured = _session()
    lo, hi = _ids()
    await RelationshipCandidateRepository().upsert_pair_verdict(
        session,
        verdict=PairVerdictCreate(
            entity_a_id=lo, entity_b_id=hi, review_status="artifact"
        ),
    )
    (statement,) = captured
    assert isinstance(statement, Insert)
    conflict = statement._post_values_clause
    assert isinstance(conflict, OnConflictDoUpdate)
    assert {
        c if isinstance(c, str) else c.key for c, _ in conflict.update_values_to_set
    } == (VERDICT_COLUMNS)
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (entity_a_id, entity_b_id) DO UPDATE SET" in sql


async def test_the_pair_verdict_delete_removes_only_its_pair() -> None:
    """#450: moving a verdict deletes that pair's second-home row, chosen by both ids."""
    session, captured = _session()
    lo, hi = _ids()
    deleted = await RelationshipCandidateRepository().delete_pair_verdict(
        session, entity_a_id=lo, entity_b_id=hi
    )
    assert deleted == 1
    (statement,) = captured
    assert isinstance(statement, Delete)
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert sql.startswith("DELETE FROM pair_verdicts WHERE ")
    where = sql.split(" WHERE ", 1)[1]
    assert "pair_verdicts.entity_a_id = %(entity_a_id_1)s" in where
    assert "pair_verdicts.entity_b_id = %(entity_b_id_1)s" in where
    assert " OR " not in where
    assert (compiled.params["entity_a_id_1"], compiled.params["entity_b_id_1"]) == (
        lo,
        hi,
    )
