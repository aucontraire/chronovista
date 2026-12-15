"""
Factories for review verdicts in both homes (Feature 124).

- ``canonical_pair`` orders two entity ids the way both tables require.
- ``RelationshipCandidateWithVerdictDBFactory`` builds a ``relationship_candidates`` row that
  satisfies ``chk_relationship_shared_min`` and carries a verdict with file-style provenance,
  as the import writes it.
- ``PairVerdictDBFactory`` builds a ``pair_verdicts`` row (the second home).

Both build in-memory ORM rows; the caller adds and flushes them, and must pass a canonical
pair. Placeholder values only (invariant R1).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import factory
from factory import LazyFunction
from uuid_utils import uuid7

from chronovista.db.models import PairVerdict as PairVerdictDB
from chronovista.db.models import RelationshipCandidate as RelationshipCandidateDB


def _uuid7() -> uuid.UUID:
    return uuid.UUID(bytes=uuid7().bytes)


def canonical_pair(a: uuid.UUID, b: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """The two ids in canonical order (smaller first)."""
    return (a, b) if a < b else (b, a)


def file_provenance(code: str = "R", **extra: Any) -> dict[str, Any]:
    """Provenance as the verdict import writes it, for a verdict of file code ``code``."""
    return {
        "verdict_source": "verdicts.jsonl",
        "verdict_code": code,
        "source": "placeholder-review",
        "confidence": "high",
        **extra,
    }


class RelationshipCandidateWithVerdictDBFactory(
    factory.Factory[RelationshipCandidateDB]
):
    """A candidate row with a verdict (the first home)."""

    class Meta:
        model = RelationshipCandidateDB

    id: Any = LazyFunction(_uuid7)
    channel: Any = LazyFunction(lambda: "title_description")
    shared_video_count: Any = LazyFunction(lambda: 5)
    lift: Any = LazyFunction(lambda: 10.0)
    entity_a_video_count: Any = LazyFunction(lambda: 5)
    entity_b_video_count: Any = LazyFunction(lambda: 5)
    channel_video_universe: Any = LazyFunction(lambda: 100)
    both_typed_eligible: Any = LazyFunction(lambda: False)
    kb_corroboration_count: Any = LazyFunction(lambda: 0)
    kb_corroboration_detail: Any = LazyFunction(dict)
    provenance: Any = LazyFunction(file_provenance)
    review_status: Any = LazyFunction(lambda: "associated_with")
    review_taxonomy_version: Any = LazyFunction(lambda: "rtca-v1")
    reviewed_by: Any = LazyFunction(lambda: "placeholder-reviewer")
    reviewed_at: Any = LazyFunction(lambda: datetime(2026, 11, 1, tzinfo=UTC))


class PairVerdictDBFactory(factory.Factory[PairVerdictDB]):
    """A ``pair_verdicts`` row (the second home)."""

    class Meta:
        model = PairVerdictDB

    id: Any = LazyFunction(_uuid7)
    review_status: Any = LazyFunction(lambda: "associated_with")
    review_taxonomy_version: Any = LazyFunction(lambda: "rtca-v1")
    reviewed_by: Any = LazyFunction(lambda: "placeholder-reviewer")
    reviewed_at: Any = LazyFunction(lambda: datetime(2026, 11, 1, tzinfo=UTC))
    provenance: Any = LazyFunction(file_provenance)


def create_candidate_with_verdict_db(
    a: uuid.UUID, b: uuid.UUID, **kwargs: Any
) -> RelationshipCandidateDB:
    """A candidate row with a verdict for the pair ``a``, ``b`` (ordered here)."""
    lo, hi = canonical_pair(a, b)
    result = RelationshipCandidateWithVerdictDBFactory.build(
        entity_a_id=lo, entity_b_id=hi, **kwargs
    )
    assert isinstance(result, RelationshipCandidateDB)
    return result


def create_pair_verdict_db(a: uuid.UUID, b: uuid.UUID, **kwargs: Any) -> PairVerdictDB:
    """A ``pair_verdicts`` row for the pair ``a``, ``b`` (ordered here)."""
    lo, hi = canonical_pair(a, b)
    result = PairVerdictDBFactory.build(entity_a_id=lo, entity_b_id=hi, **kwargs)
    assert isinstance(result, PairVerdictDB)
    return result
