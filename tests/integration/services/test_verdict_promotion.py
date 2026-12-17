"""A pair verdict moves onto its candidate when the pair becomes one (#450; invariant V1).

``pair_verdicts`` holds verdicts for pairs that are not candidates. When a generation run makes
such a pair a candidate, the verdict moves onto the candidate row and the ``pair_verdicts`` row
is deleted, in the run's own transaction, keeping the reviewer, date and provenance:

- an unreviewed candidate takes the verdict;
- a candidate already holding the same verdict (same reviewer, date and verdict provenance)
  makes the ``pair_verdicts`` row a duplicate, which is deleted;
- a candidate holding anything else is reported and nothing is changed.

A dry run reports what the real run does (D2), and a second run changes nothing (D3).
Placeholder values only (invariant R1).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import chronovista.config.database as db_mod
from chronovista.db.models import EntityPairProximity as EntityPairProximityDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import PairVerdict as PairVerdictDB
from chronovista.db.models import RelationshipCandidate as RelationshipCandidateDB
from chronovista.models.relationship_candidate import RelationshipCandidateCreate
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)
from chronovista.services import relationship_candidate_service as svc
from chronovista.services.verdict_import_service import promote_pair_verdicts
from tests.factories.relationship_verdict_factory import (
    canonical_pair,
    create_candidate_with_verdict_db,
    create_pair_verdict_db,
    file_provenance,
)

pytestmark = pytest.mark.asyncio

_GENERATION = {"generator_version": "placeholder-gen"}
_IMPORTED = file_provenance("R", imported_at="2026-12-01T00:00:00+00:00")


async def _pair(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    ids = []
    for _ in range(2):
        eid = uuid.uuid4()
        name = f"Placeholder {eid.hex[:8]}"
        session.add(
            NamedEntityDB(
                id=eid,
                canonical_name=name,
                canonical_name_normalized=name.lower(),
                entity_type="person",
            )
        )
        ids.append(eid)
    await session.flush()
    return canonical_pair(ids[0], ids[1])


async def _clear(session: AsyncSession) -> None:
    await session.execute(delete(RelationshipCandidateDB))
    await session.execute(delete(PairVerdictDB))
    await session.execute(delete(EntityPairProximityDB))
    await session.flush()


def _unreviewed(lo: uuid.UUID, hi: uuid.UUID) -> RelationshipCandidateDB:
    return create_candidate_with_verdict_db(
        lo,
        hi,
        review_status=None,
        review_taxonomy_version=None,
        reviewed_by=None,
        reviewed_at=None,
        provenance=dict(_GENERATION),
    )


async def _candidate(session: AsyncSession, lo: uuid.UUID) -> RelationshipCandidateDB:
    return (
        await session.execute(
            select(RelationshipCandidateDB)
            .where(RelationshipCandidateDB.entity_a_id == lo)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _pair_rows(session: AsyncSession) -> list[tuple[Any, ...]]:
    rows = await session.execute(
        select(
            PairVerdictDB.entity_a_id,
            PairVerdictDB.entity_b_id,
            PairVerdictDB.review_status,
            PairVerdictDB.provenance,
        )
        .order_by(PairVerdictDB.entity_a_id)
        .execution_options(populate_existing=True)
    )
    return [tuple(r) for r in rows]


async def _candidate_rows(session: AsyncSession) -> list[tuple[Any, ...]]:
    rows = await session.execute(
        select(
            RelationshipCandidateDB.entity_a_id,
            RelationshipCandidateDB.review_status,
            RelationshipCandidateDB.review_taxonomy_version,
            RelationshipCandidateDB.reviewed_by,
            RelationshipCandidateDB.reviewed_at,
            RelationshipCandidateDB.provenance,
        )
        .order_by(RelationshipCandidateDB.entity_a_id)
        .execution_options(populate_existing=True)
    )
    return [tuple(r) for r in rows]


def _patch_session(monkeypatch: pytest.MonkeyPatch, session: AsyncSession) -> None:
    @asynccontextmanager
    async def _scope() -> AsyncGenerator[AsyncSession, None]:
        yield session

    monkeypatch.setattr(db_mod.db_manager, "session", _scope)


class TestPromotePairVerdicts:
    async def test_an_unreviewed_candidate_takes_the_verdict(
        self, db_session: AsyncSession
    ) -> None:
        repo = RelationshipCandidateRepository()
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        reviewed_at = datetime(2026, 10, 3, tzinfo=UTC)
        db_session.add(_unreviewed(lo, hi))
        db_session.add(
            create_pair_verdict_db(
                lo,
                hi,
                review_status="covers",
                reviewed_by="placeholder-owner",
                reviewed_at=reviewed_at,
                provenance=dict(_IMPORTED),
            )
        )
        await db_session.flush()

        report = await promote_pair_verdicts(db_session)

        assert (report.moved, report.duplicates_removed, report.left) == (1, 0, [])
        row = await _candidate(db_session, lo)
        assert row.review_status == "covers"
        assert row.review_taxonomy_version == "rtca-v1"
        assert row.reviewed_by == "placeholder-owner"
        assert row.reviewed_at == reviewed_at
        assert row.provenance == {**_GENERATION, **_IMPORTED}
        assert await _pair_rows(db_session) == []
        assert await repo.verdict_record_violations(db_session) == set()
        assert await repo.review_status_for(db_session, lo, [hi]) == {hi: "covers"}

    async def test_the_same_verdict_on_the_candidate_removes_the_duplicate(
        self, db_session: AsyncSession
    ) -> None:
        repo = RelationshipCandidateRepository()
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        db_session.add(
            create_candidate_with_verdict_db(
                lo, hi, provenance={**_GENERATION, **file_provenance("R")}
            )
        )
        db_session.add(create_pair_verdict_db(lo, hi, provenance=dict(_IMPORTED)))
        await db_session.flush()
        before = await _candidate_rows(db_session)

        report = await promote_pair_verdicts(db_session)

        assert (report.moved, report.duplicates_removed, report.left) == (0, 1, [])
        assert await _candidate_rows(db_session) == before
        assert await _pair_rows(db_session) == []
        assert await repo.verdict_record_violations(db_session) == set()

    @pytest.mark.parametrize(
        "candidate_values",
        [
            {"review_status": "coincidence"},
            {"reviewed_by": "someone-else"},
            {"provenance": {**_GENERATION, **file_provenance("T")}},
        ],
        ids=["other-verdict", "other-reviewer", "other-provenance"],
    )
    async def test_a_candidate_with_another_verdict_is_reported_not_overwritten(
        self, db_session: AsyncSession, candidate_values: dict[str, Any]
    ) -> None:
        repo = RelationshipCandidateRepository()
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        db_session.add(create_candidate_with_verdict_db(lo, hi, **candidate_values))
        db_session.add(create_pair_verdict_db(lo, hi, provenance=dict(_IMPORTED)))
        await db_session.flush()
        before = (await _candidate_rows(db_session), await _pair_rows(db_session))

        report = await promote_pair_verdicts(db_session)

        assert (report.moved, report.duplicates_removed) == (0, 0)
        assert report.left == [f"{lo}__{hi}"]
        assert (await _candidate_rows(db_session), await _pair_rows(db_session)) == (
            before
        )
        assert await repo.verdict_record_violations(db_session) == {
            f"{lo}__{hi}:second-home-on-candidate"
        }

    async def test_a_pair_verdict_without_a_candidate_stays(
        self, db_session: AsyncSession
    ) -> None:
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        db_session.add(create_pair_verdict_db(lo, hi))
        await db_session.flush()
        before = await _pair_rows(db_session)

        report = await promote_pair_verdicts(db_session)

        assert (report.moved, report.duplicates_removed, report.left) == (0, 0, [])
        assert await _pair_rows(db_session) == before

    async def test_a_second_run_changes_nothing(self, db_session: AsyncSession) -> None:
        await _clear(db_session)
        moved, kept = await _pair(db_session), await _pair(db_session)
        db_session.add(_unreviewed(*moved))
        db_session.add(create_pair_verdict_db(*moved, provenance=dict(_IMPORTED)))
        db_session.add(
            create_candidate_with_verdict_db(*kept, review_status="artifact")
        )
        db_session.add(create_pair_verdict_db(*kept))
        await db_session.flush()
        await promote_pair_verdicts(db_session)
        after_first = (await _candidate_rows(db_session), await _pair_rows(db_session))

        report = await promote_pair_verdicts(db_session)

        assert (report.moved, report.duplicates_removed) == (0, 0)
        assert report.left == [f"{kept[0]}__{kept[1]}"]
        assert (
            await _candidate_rows(db_session),
            await _pair_rows(db_session),
        ) == after_first


async def _rollup(
    session: AsyncSession, lo: uuid.UUID, hi: uuid.UUID, *, shared: int
) -> None:
    """Co-mention records in ``shared`` videos, so the transcript generator emits the pair."""
    from tests.factories.proximity_seed import seed_segment, seed_video

    for n in range(shared):
        video_id = f"vp{uuid.uuid4().hex[:12]}{n:02d}"
        await seed_video(session, video_id)
        seg_a = await seed_segment(session, video_id, "en", 10.0, 0)
        seg_b = await seed_segment(session, video_id, "en", 13.0, 1)
        session.add(
            EntityPairProximityDB(
                entity_a_id=lo,
                entity_b_id=hi,
                video_id=video_id,
                language_code="en",
                segment_a_id=seg_a,
                segment_b_id=seg_b,
                gap_seconds=3.0,
            )
        )
    await session.flush()


class TestGenerationPromotes:
    async def test_the_transcript_run_moves_the_verdict_and_its_dry_run_says_so(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = RelationshipCandidateRepository()
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        db_session.add(
            create_pair_verdict_db(
                lo, hi, review_status="co_cast", provenance=dict(_IMPORTED)
            )
        )
        await _rollup(db_session, lo, hi, shared=7)
        # Committed, so the dry run's rollback undoes only the run, as on a real database.
        await db_session.commit()
        _patch_session(monkeypatch, db_session)

        dry = await svc.generate_transcript_candidates(dry_run=True)
        assert await _candidate_rows(db_session) == []
        assert len(await _pair_rows(db_session)) == 1

        real = await svc.generate_transcript_candidates()

        assert dry == real  # D2: the dry run reports what the real run does
        assert (real["verdicts_moved"], real["verdicts_duplicates_removed"]) == (1, 0)
        assert real["verdicts_left"] == 0
        assert await _pair_rows(db_session) == []
        assert (await _candidate(db_session, lo)).review_status == "co_cast"
        assert await repo.verdict_record_violations(db_session) == set()

    async def test_the_title_description_run_moves_the_verdict(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = RelationshipCandidateRepository()
        await _clear(db_session)
        lo, hi = await _pair(db_session)
        db_session.add(create_pair_verdict_db(lo, hi, provenance=dict(_IMPORTED)))
        await db_session.flush()
        candidate = RelationshipCandidateCreate(
            entity_a_id=lo,
            entity_b_id=hi,
            channel="title_description",
            shared_video_count=9,
            lift=42.0,
            entity_a_video_count=10,
            entity_b_video_count=12,
            channel_video_universe=400,
        )

        async def _inputs(*_: Any, **__: Any) -> list[Any]:
            return [object()]  # non-empty, so the run reconciles as a real one does

        async def _entities(*_: Any, **__: Any) -> list[Any]:
            return []

        monkeypatch.setattr(repo.__class__, "fetch_cooccurrence_inputs", _inputs)
        monkeypatch.setattr(repo.__class__, "fetch_entity_property_rows", _entities)
        monkeypatch.setattr(svc, "compute_candidates", lambda **_: ([candidate], 400))
        _patch_session(monkeypatch, db_session)

        summary = await svc.generate_relationship_candidates()

        assert summary["verdicts_moved"] == 1
        assert await _pair_rows(db_session) == []
        assert (await _candidate(db_session, lo)).review_status == "associated_with"
        assert await repo.verdict_record_violations(db_session) == set()
