"""Translation, confidence rule, graph mapping and pair-verdict model (Feature 124).

The file-code translation must stay byte-for-byte the rule the earlier (untracked, now
retired) migration script applied, because 933 stored verdicts were written by it. Its
table is copied here as a literal, since the script is not importable.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import get_args

import pytest
from pydantic import ValidationError

from chronovista.models.relationship_candidate import (
    GRAPH_EDGE_FOR_VERDICT,
    PairVerdictCreate,
    VerdictCategory,
    confidence_for_origin,
    verdict_from_code,
)

# The earlier script's ``review_status(v)`` rule, as (code, via) -> verdict.
_SCRIPT_TABLE: list[tuple[str, str | None, str]] = [
    ("R", None, "associated_with"),
    ("R", "", "associated_with"),
    ("R", "cast:placeholder-work", "co_cast"),
    ("R", "placeholder-link", "associated_with"),
    ("R", "Cast:placeholder-work", "associated_with"),
    ("T", None, "covers"),
    ("T", "cast:placeholder-work", "covers"),
    ("C", None, "coincidence"),
    ("A", None, "artifact"),
    ("?", None, "artifact"),
    ("", None, "artifact"),
    ("X", None, "artifact"),
    ("r", None, "artifact"),
]


@pytest.mark.parametrize(("code", "via", "expected"), _SCRIPT_TABLE)
def test_translation_matches_the_earlier_scripts_table(
    code: str, via: str | None, expected: str
) -> None:
    assert verdict_from_code(code, via) == expected


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("suggested-agreed", "medium"),
        ("reaudited-C", "high"),
        ("placeholder-origin", "high"),
        (None, "high"),
    ],
)
def test_confidence_is_medium_only_for_a_kept_suggestion(
    origin: str | None, expected: str
) -> None:
    assert confidence_for_origin(origin) == expected


def test_every_verdict_has_exactly_one_graph_treatment() -> None:
    assert set(GRAPH_EDGE_FOR_VERDICT) == set(get_args(VerdictCategory))
    assert GRAPH_EDGE_FOR_VERDICT["artifact"] is None


def test_the_mapping_cannot_be_changed_at_runtime() -> None:
    with pytest.raises(TypeError):
        GRAPH_EDGE_FOR_VERDICT["artifact"] = "ASSOCIATED_WITH"  # type: ignore[index]


def _ids() -> tuple[uuid.UUID, uuid.UUID]:
    a, b = uuid.uuid4(), uuid.uuid4()
    return (a, b) if a < b else (b, a)


def test_a_canonical_pair_verdict_is_accepted() -> None:
    lo, hi = _ids()
    made = PairVerdictCreate(entity_a_id=lo, entity_b_id=hi, review_status="covers")
    assert made.provenance == {}


def test_a_reversed_pair_is_rejected() -> None:
    lo, hi = _ids()
    with pytest.raises(ValidationError, match="canonical order"):
        PairVerdictCreate(entity_a_id=hi, entity_b_id=lo, review_status="covers")


def test_a_self_pair_is_rejected() -> None:
    lo, _ = _ids()
    with pytest.raises(ValidationError, match="itself"):
        PairVerdictCreate(entity_a_id=lo, entity_b_id=lo, review_status="covers")


def test_a_status_outside_the_verdict_set_is_rejected() -> None:
    lo, hi = _ids()
    with pytest.raises(ValidationError):
        PairVerdictCreate(
            entity_a_id=lo,
            entity_b_id=hi,
            review_status="not-a-verdict",  # type: ignore[arg-type]
        )


def test_a_naive_review_time_is_rejected() -> None:
    lo, hi = _ids()
    with pytest.raises(ValidationError):
        PairVerdictCreate(
            entity_a_id=lo,
            entity_b_id=hi,
            review_status="covers",
            reviewed_at=datetime(2026, 11, 1),
        )
    made = PairVerdictCreate(
        entity_a_id=lo,
        entity_b_id=hi,
        review_status="covers",
        reviewed_at=datetime(2026, 11, 1, tzinfo=UTC),
    )
    assert made.reviewed_at == datetime(2026, 11, 1, tzinfo=UTC)
