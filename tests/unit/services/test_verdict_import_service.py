"""Pure rules of the verdict import (Feature 124): planning and "unchanged" (D3).

D3 fails in practice when a stored value comes back from JSONB in another form (a datetime
as a string, a tuple as a list) and an unchanged row looks changed. These properties round
the planned values through JSON, as JSONB stores them, and require the row still to match;
and require any change to a compared field to be seen.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.models.relationship_candidate import StoredVerdict, VerdictValues
from chronovista.services.verdict_import_service import (
    VERDICT_SOURCE,
    VerdictFileRecord,
    decide,
    planned_values,
    row_matches,
)

# Text Postgres JSONB can store: the record refuses NUL and lone surrogates before any write.
_storable = st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00")
_text = st.one_of(st.none(), st.text(_storable, max_size=20))
records = st.builds(
    VerdictFileRecord,
    pair=st.just("a__b"),
    verdict=st.sampled_from(["R", "T", "C", "A", "?"]),
    source=_text,
    confirmed_by=_text,
    confirmed_at=st.one_of(st.none(), st.dates(date(2020, 1, 1), date(2030, 12, 31))),
    origin=st.one_of(st.none(), st.sampled_from(["suggested-agreed", "reaudited-C"])),
    reason=_text,
    resort=_text,
    repaired=_text,
    via=st.one_of(
        st.none(), st.just("cast:placeholder"), st.text(_storable, max_size=10)
    ),
)


def _stored(values: VerdictValues, **extra_provenance: Any) -> StoredVerdict:
    """The row as read back: provenance through JSON, plus generation keys and a stamp."""
    provenance = json.loads(json.dumps(values.provenance))
    return StoredVerdict(
        review_status=values.review_status,
        review_taxonomy_version=values.review_taxonomy_version,
        reviewed_by=values.reviewed_by,
        reviewed_at=values.reviewed_at,
        provenance={**provenance, **extra_provenance},
    )


@settings(deadline=None)
@given(records)
def test_a_stored_plan_matches_itself(record: VerdictFileRecord) -> None:
    planned = planned_values(record)
    stored = _stored(
        planned, N=3, channel="td", imported_at="2026-12-14T00:00:00+00:00"
    )
    assert row_matches(stored, planned)
    assert decide(stored, planned) == "unchanged"


@settings(deadline=None)
@given(
    records,
    st.sampled_from(
        [
            "review_status",
            "review_taxonomy_version",
            "reviewed_by",
            "reviewed_at",
            "origin",
        ]
    ),
)
def test_changing_a_compared_field_is_seen(
    record: VerdictFileRecord, field: str
) -> None:
    planned = planned_values(record)
    stored = _stored(planned)
    if field == "origin":
        changed = stored.model_copy(
            update={
                "provenance": {**stored.provenance, "origin": "placeholder-changed"}
            }
        )
    elif field == "review_status":
        other = "artifact" if planned.review_status != "artifact" else "covers"
        changed = stored.model_copy(update={"review_status": other})
    elif field == "reviewed_at":
        changed = stored.model_copy(
            update={"reviewed_at": datetime(1999, 1, 1, tzinfo=UTC)}
        )
    else:
        changed = stored.model_copy(update={field: "placeholder-changed"})
    assert not row_matches(changed, planned)
    # set from this file before: re-synced; from elsewhere: refused
    assert decide(changed, planned) == (
        "write"
        if changed.provenance.get("verdict_source") == VERDICT_SOURCE
        else "conflict"
    )


def test_a_bare_date_is_midnight_utc() -> None:
    record = VerdictFileRecord(pair="a__b", verdict="C", confirmed_at=date(2026, 11, 1))
    assert planned_values(record).reviewed_at == datetime(2026, 11, 1, tzinfo=UTC)


def test_absent_and_null_optional_fields_are_left_out() -> None:
    record = VerdictFileRecord(pair="a__b", verdict="T", source="s", resort=None)
    assert planned_values(record).provenance == {
        "verdict_source": "verdicts.jsonl",
        "verdict_code": "T",
        "source": "s",
        "confidence": "high",
        "direction": "unknown",
    }


def test_an_unreviewed_row_is_written() -> None:
    planned = planned_values(VerdictFileRecord(pair="a__b", verdict="R"))
    unreviewed = StoredVerdict(
        review_status=None,
        review_taxonomy_version=None,
        reviewed_by=None,
        reviewed_at=None,
        provenance={"N": 1},
    )
    assert decide(None, planned) == "write"
    assert decide(unreviewed, planned) == "write"


@settings(deadline=None)
@given(
    records,
    st.sampled_from(["review_status", "reviewed_by", "reviewed_at", "no_source_key"]),
)
def test_a_verdict_another_source_set_is_refused_however_it_differs(
    record: VerdictFileRecord, field: str
) -> None:
    """FR-005a, stricter: any difference on a verdict this file did not set is a conflict.

    Mutation: make ``decide`` return ``write`` instead of ``conflict``; this goes red.
    """
    planned = planned_values(record)
    foreign = {**_stored(planned).provenance, "verdict_source": "placeholder-other"}
    if field == "no_source_key":
        foreign.pop("verdict_source")
    stored = _stored(planned).model_copy(update={"provenance": foreign})
    if field == "review_status":
        other = "artifact" if planned.review_status != "artifact" else "covers"
        stored = stored.model_copy(update={"review_status": other})
    elif field == "reviewed_by":
        stored = stored.model_copy(update={"reviewed_by": "placeholder-other"})
    elif field == "reviewed_at":
        stored = stored.model_copy(
            update={"reviewed_at": datetime(1999, 1, 1, tzinfo=UTC)}
        )
    assert decide(stored, planned) == "conflict"


def test_an_unreadable_file_is_an_import_error(tmp_path: Any) -> None:
    import pytest

    from chronovista.services.verdict_import_service import (
        VerdictImportError,
        parse_verdicts,
    )

    bad = tmp_path / "v.jsonl"
    bad.write_bytes(b"\xff\xfe\xfa not utf-8")
    with pytest.raises(VerdictImportError, match="can't be read"):
        parse_verdicts(bad)
    with pytest.raises(VerdictImportError, match="can't be read"):
        parse_verdicts(tmp_path / "missing.jsonl")


def test_the_target_is_host_port_and_name_never_credentials(
    monkeypatch: Any,
) -> None:
    from chronovista.services import verdict_import_service as svc

    monkeypatch.setattr(svc.settings, "development_mode", False)
    monkeypatch.setattr(
        svc.settings, "database_url", "postgresql+asyncpg://user:secret@db-host/db-name"
    )
    assert svc.target_database() == "db-host:5432/db-name"


def test_the_planning_reads_skip_the_database_for_no_pairs() -> None:
    import asyncio
    from unittest.mock import AsyncMock

    from chronovista.repositories.relationship_candidate_repository import (
        RelationshipCandidateRepository,
    )

    repo = RelationshipCandidateRepository()
    session = AsyncMock()
    assert asyncio.run(repo.candidate_verdicts_for(session, [])) == {}
    assert asyncio.run(repo.pair_verdicts_for(session, [])) == {}
    assert asyncio.run(repo.review_status_for(session, uuid4(), [])) == {}
    session.execute.assert_not_called()
