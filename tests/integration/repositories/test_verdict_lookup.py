"""The one verdict lookup across both homes, on a real database (Feature 124, FR-003).

A pair's verdict lives on its candidate row or, for a pair that is not a candidate, in
``pair_verdicts``. ``_verdicts()`` reads both, with the candidate's verdict taking precedence;
``review_status_for``, ``all_verdicts`` and ``verdict_counts`` all go through it. Aggregate
reads are asserted as differences around the rows each test seeds. Placeholder ids only.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.models.relationship_candidate import PairVerdictRow
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)
from tests.factories.named_entity_orm_factory import create_named_entity_db
from tests.factories.relationship_verdict_factory import (
    canonical_pair,
    create_candidate_with_verdict_db,
    create_pair_verdict_db,
)

pytestmark = pytest.mark.asyncio

repo = RelationshipCandidateRepository()


async def _entities(session: AsyncSession, n: int) -> list[uuid.UUID]:
    rows = [create_named_entity_db() for _ in range(n)]
    session.add_all(rows)
    await session.flush()
    return [row.id for row in rows]


def _mine(rows: list[PairVerdictRow], ids: set[uuid.UUID]) -> list[PairVerdictRow]:
    return [r for r in rows if r.entity_a_id in ids or r.entity_b_id in ids]


class TestReviewStatusFor:
    async def test_a_candidate_verdict_is_found(self, db_session: AsyncSession) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="covers"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "covers"}

    async def test_a_second_home_verdict_is_found(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_pair_verdict_db(x, p, review_status="coincidence"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "coincidence"}

    async def test_both_homes_agreeing_give_one_verdict(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="co_cast"))
        db_session.add(create_pair_verdict_db(x, p, review_status="co_cast"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "co_cast"}
        rows = _mine(await repo.all_verdicts(db_session), {x, p})
        assert [(r.review_status, r.home) for r in rows] == [("co_cast", "candidate")]

    async def test_when_the_homes_differ_the_candidate_wins(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="covers"))
        db_session.add(create_pair_verdict_db(x, p, review_status="artifact"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "covers"}
        assert await repo.review_status_for(db_session, p, [x]) == {x: "covers"}

    async def test_either_pair_order_finds_the_verdict(
        self, db_session: AsyncSession
    ) -> None:
        x, p, q = await _entities(db_session, 3)
        db_session.add(create_pair_verdict_db(x, p, review_status="associated_with"))
        db_session.add(create_candidate_with_verdict_db(x, q, review_status="covers"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p, q]) == {
            p: "associated_with",
            q: "covers",
        }
        assert await repo.review_status_for(db_session, p, [x]) == {
            x: "associated_with"
        }
        assert await repo.review_status_for(db_session, q, [x]) == {x: "covers"}

    async def test_an_unreviewed_candidate_is_absent(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(
            create_candidate_with_verdict_db(
                x, p, review_status=None, review_taxonomy_version=None
            )
        )
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {}

    async def test_an_unreviewed_candidate_does_not_hide_a_second_home_verdict(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status=None))
        db_session.add(create_pair_verdict_db(x, p, review_status="coincidence"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "coincidence"}

    async def test_a_status_outside_the_set_is_no_verdict(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_pair_verdict_db(x, p, review_status="not-a-verdict"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {}
        assert _mine(await repo.all_verdicts(db_session), {x, p}) == []

    async def test_an_invalid_candidate_status_does_not_hide_a_second_home_verdict(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await _entities(db_session, 2)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="bogus"))
        db_session.add(create_pair_verdict_db(x, p, review_status="covers"))
        await db_session.flush()
        assert await repo.review_status_for(db_session, x, [p]) == {p: "covers"}
        rows = _mine(await repo.all_verdicts(db_session), {x, p})
        assert [(r.review_status, r.home) for r in rows] == [("covers", "pair")]


class TestAllVerdictsAndCounts:
    async def test_rows_carry_their_home_and_evidence(
        self, db_session: AsyncSession
    ) -> None:
        x, p, q = await _entities(db_session, 3)
        db_session.add(
            create_candidate_with_verdict_db(
                x, p, review_status="covers", shared_video_count=7, lift=12.5
            )
        )
        db_session.add(
            create_pair_verdict_db(
                x, q, review_status="associated_with", provenance={"origin": "o"}
            )
        )
        await db_session.flush()
        rows = {
            canonical_pair(r.entity_a_id, r.entity_b_id): r
            for r in _mine(await repo.all_verdicts(db_session), {x, p, q})
        }
        cand = rows[canonical_pair(x, p)]
        assert (cand.home, cand.shared_video_count, cand.lift) == (
            "candidate",
            7,
            12.5,
        )
        second = rows[canonical_pair(x, q)]
        assert (second.home, second.shared_video_count, second.lift) == (
            "pair",
            None,
            None,
        )
        assert second.provenance == {"origin": "o"}
        assert second.reviewed_by == "placeholder-reviewer"

    async def test_counts_cover_both_homes_once_per_pair(
        self, db_session: AsyncSession
    ) -> None:
        before = await repo.verdict_counts(db_session)
        x, p, q, r = await _entities(db_session, 4)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="covers"))
        db_session.add(create_pair_verdict_db(x, q, review_status="covers"))
        db_session.add(create_pair_verdict_db(x, r, review_status="artifact"))
        # shadowed by the candidate verdict: counted once, as the candidate's
        db_session.add(create_pair_verdict_db(x, p, review_status="coincidence"))
        await db_session.flush()
        after = await repo.verdict_counts(db_session)
        delta = {k: after[k] - before[k] for k in after}
        assert delta == {
            "associated_with": 0,
            "co_cast": 0,
            "covers": 2,
            "coincidence": 0,
            "artifact": 1,
        }


class TestEntityDeletion:
    async def test_deleting_an_entity_removes_its_verdicts_from_both_homes(
        self, db_session: AsyncSession
    ) -> None:
        x, p, q = await _entities(db_session, 3)
        db_session.add(create_candidate_with_verdict_db(x, p, review_status="covers"))
        db_session.add(create_pair_verdict_db(x, q, review_status="coincidence"))
        await db_session.flush()
        await db_session.execute(delete(NamedEntityDB).where(NamedEntityDB.id == x))
        await db_session.flush()
        assert await repo.review_status_for(db_session, p, [x]) == {}
        assert await repo.review_status_for(db_session, q, [x]) == {}
        assert _mine(await repo.all_verdicts(db_session), {x}) == []
