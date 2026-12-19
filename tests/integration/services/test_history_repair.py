"""``corrections repair-history`` puts pre-125 history in line with the undo rule.

Feature 125 (#431, FR-015, research R6). Each test builds a legacy shape the way
production holds it: the check constraint dropped, unlinked reverts written, the
constraint re-added ``NOT VALID``. Placeholder text only (R1).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uuid_utils import uuid7

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.models.enums import REPAIR_NOTE, CorrectionType
from chronovista.models.transcript_correction import HistoryRepairReport
from chronovista.repositories.transcript_correction_repository import (
    TranscriptCorrectionRepository,
)
from chronovista.repositories.transcript_segment_repository import (
    TranscriptSegmentRepository,
)
from chronovista.services.invariant_audit_service import (
    REGISTRY,
    run_checks,
    select_checks,
)
from tests.factories.mention_world import (
    correction_service,
    make_entity,
    new_video_id,
)
from tests.factories.proximity_seed import seed_segment, seed_video

pytestmark = pytest.mark.asyncio

_CHECK = "chk_transcript_corrections_revert_link"
_CHECK_SQL = (
    "(correction_type <> 'revert' AND reverts_correction_id IS NULL) OR "
    "(correction_type = 'revert' AND (reverts_correction_id IS NOT NULL OR "
    f"correction_note IS NOT DISTINCT FROM '{REPAIR_NOTE}'))"
)


def _id() -> uuid.UUID:
    return uuid.UUID(bytes=uuid7().bytes)


def _row(
    video_id: str,
    language: str,
    segment_id: int,
    version: int,
    before: str,
    after: str,
    *,
    revert: bool = False,
) -> TranscriptCorrectionDB:
    return TranscriptCorrectionDB(
        id=_id(),
        video_id=video_id,
        language_code=language,
        segment_id=segment_id,
        correction_type=(
            CorrectionType.REVERT.value if revert else CorrectionType.SPELLING.value
        ),
        original_text=before,
        corrected_text=after,
        version_number=version,
    )


async def _legacy(
    factory: async_sessionmaker[AsyncSession],
    rows: list[tuple[int, str, str, bool]],
    *,
    language: str = "en",
    stored: tuple[bool, str | None] = (False, None),
    owned_by_version: int | None = None,
) -> tuple[str, int, list[uuid.UUID]]:
    """One segment reading "alpha" with a pre-125 history, written as production
    holds it. ``rows`` is (version, before, after, is_revert); ``stored`` is the
    segment's stored (has_correction, corrected_text)."""
    async with factory() as s:
        await s.execute(
            text(
                f"ALTER TABLE transcript_corrections DROP CONSTRAINT IF EXISTS {_CHECK}"
            )
        )
        video_id = new_video_id()
        await seed_video(s, video_id, (language,))
        seg = await seed_segment(s, video_id, language, 0.0, 0, text="alpha")
        records = [
            _row(video_id, language, seg, v, b, a, revert=r) for v, b, a, r in rows
        ]
        s.add_all(records)
        segment = await s.get(TranscriptSegmentDB, seg)
        assert segment is not None
        segment.has_correction, segment.corrected_text = stored
        if owned_by_version is not None:
            entity = await make_entity(s, "Zeta Quux")
            owner = next(r for r in records if r.version_number == owned_by_version)
            s.add(
                EntityMentionDB(
                    entity_id=entity,
                    segment_id=seg,
                    video_id=video_id,
                    language_code=language,
                    mention_text="alpha",
                    detection_method="user_correction",
                    mention_source="transcript",
                    correction_id=owner.id,
                )
            )
        await s.flush()
        # Production holds T1/T7 (Feature 120): the transcript agrees with its segment.
        await TranscriptSegmentRepository().finalize_transcripts(
            s, [(video_id, language)], corrected_at=datetime.now(tz=UTC)
        )
        ids = [r.id for r in records]
        await s.execute(
            text(
                f"ALTER TABLE transcript_corrections ADD CONSTRAINT {_CHECK} "
                f"CHECK ({_CHECK_SQL}) NOT VALID"
            )
        )
        await s.commit()
    return video_id, seg, ids


async def _repair(
    factory: async_sessionmaker[AsyncSession], *, dry_run: bool
) -> HistoryRepairReport:
    return await correction_service().repair_history(factory, dry_run=dry_run)


async def _snapshot(factory: async_sessionmaker[AsyncSession]) -> list[object]:
    async with factory() as s:
        records = (
            await s.execute(
                select(
                    TranscriptCorrectionDB.id,
                    TranscriptCorrectionDB.reverts_correction_id,
                    TranscriptCorrectionDB.correction_note,
                ).order_by(TranscriptCorrectionDB.id)
            )
        ).all()
        segments = (
            await s.execute(
                select(
                    TranscriptSegmentDB.id,
                    TranscriptSegmentDB.has_correction,
                    TranscriptSegmentDB.corrected_text,
                ).order_by(TranscriptSegmentDB.id)
            )
        ).all()
        mentions = (
            await s.execute(
                select(EntityMentionDB.id, EntityMentionDB.correction_id).order_by(
                    EntityMentionDB.id
                )
            )
        ).all()
        return [list(records), list(segments), list(mentions)]


async def _t8_holds(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as s:
        run = await run_checks(
            s,
            select_checks(
                REGISTRY,
                [
                    "T8-history-derives-text",
                    "T1-correction-flag",
                    "T7-stored-full-text",
                ],
            ),
            database_url="postgresql+asyncpg://audit@localhost:5434/x",
            take_snapshot=False,
        )
        for result in run.results:
            assert result.outcome != "error", result.error
            assert not result.keys, (result.check_id, result.keys)


async def _reads(
    factory: async_sessionmaker[AsyncSession], seg: int
) -> tuple[bool, str | None]:
    async with factory() as s:
        segment = await s.get(TranscriptSegmentDB, seg)
        assert segment is not None
        return segment.has_correction, segment.corrected_text


@pytest.mark.timeout(120)
class TestHistoryRepair:
    """Mutation: link a legacy revert by its before text (not where it landed) and
    the toggled test goes red; resolve duplicates after linking and the
    duplicate-plus-revert test resurrects the undone copy; skip the dry-run branch's
    shared plan and D2 goes red."""

    @pytest.mark.parametrize("language", ["en", "es-MX"])
    async def test_an_unlinked_revert_is_linked_then_a_second_run_does_nothing(
        self, committed_sessions: async_sessionmaker[AsyncSession], language: str
    ) -> None:
        _video, seg, (c1, r1) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (2, "beta", "alpha", True)],
            language=language,
        )

        dry = await _repair(committed_sessions, dry_run=True)
        real = await _repair(committed_sessions, dry_run=False)

        assert dry.model_dump(exclude={"constraint"}) == real.model_dump(
            exclude={"constraint"}
        )  # D2
        assert (dry.constraint, real.constraint) == ("would validate", "validated")
        assert (real.segments_needing_repair, real.reverts_linked) == (1, 1)
        async with committed_sessions() as s:
            revert = await s.get(TranscriptCorrectionDB, r1)
            assert revert is not None and revert.reverts_correction_id == c1
            assert (
                await TranscriptCorrectionRepository().revert_link_constraint_is_valid(
                    s
                )
            )
        assert await _reads(committed_sessions, seg) == (False, None)
        await _t8_holds(committed_sessions)

        again = await _repair(committed_sessions, dry_run=False)  # D3
        assert again == HistoryRepairReport(constraint="already valid")

    async def test_the_toggled_history_keeps_the_users_final_text(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Production's one toggled segment: correct, correct, revert, a revert of
        that revert, revert to the original. It reads the original, uncorrected."""
        _video, seg, ids = await _legacy(
            committed_sessions,
            [
                (1, "alpha", "beta", False),
                (2, "beta", "gamma", False),
                (3, "gamma", "beta", True),
                (4, "beta", "gamma", True),
                (5, "gamma", "alpha", True),
            ],
        )

        report = await _repair(committed_sessions, dry_run=False)

        assert (
            report.reverts_linked,
            report.reverts_marked,
            report.segments_reset,
        ) == (
            2,
            1,
            0,
        )
        assert report.constraint == "validated"
        assert await _reads(committed_sessions, seg) == (False, None)
        async with committed_sessions() as s:
            rows = {
                r.id: r
                for r in (await s.execute(select(TranscriptCorrectionDB))).scalars()
            }
            assert rows[ids[2]].reverts_correction_id == ids[1]
            assert rows[ids[4]].reverts_correction_id == ids[0]
            assert rows[ids[3]].correction_note == REPAIR_NOTE
        await _t8_holds(committed_sessions)

    async def test_duplicates_keep_the_copy_that_owns_mentions(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Two first corrections that raced: one copy stays, the other is undone by
        a linked repair revert that changes no text; the mention keeps counting."""
        _video, seg, (first, second) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (1, "alpha", "beta", False)],
            stored=(True, "beta"),
            owned_by_version=1,
        )
        async with committed_sessions() as s:
            owner = (
                await s.execute(select(EntityMentionDB.correction_id))
            ).scalar_one()

        report = await _repair(committed_sessions, dry_run=False)

        assert report.duplicate_segments_resolved == 1
        assert report.mentions_removed == 0
        assert await _reads(committed_sessions, seg) == (True, "beta")
        async with committed_sessions() as s:
            repair = (
                await s.execute(
                    select(TranscriptCorrectionDB).where(
                        TranscriptCorrectionDB.correction_note == REPAIR_NOTE
                    )
                )
            ).scalar_one()
            extra = second if owner == first else first
            assert repair.reverts_correction_id == extra
            assert repair.original_text == repair.corrected_text == "beta"
            assert (
                await s.execute(select(EntityMentionDB.correction_id))
            ).scalar_one() == owner
        await _t8_holds(committed_sessions)

    async def test_duplicates_then_a_revert_stay_reverted(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Phase 2 review #4: the user undid the duplicated step; the repair must not
        leave the other copy in effect."""
        _video, seg, _ids = await _legacy(
            committed_sessions,
            [
                (1, "alpha", "beta", False),
                (1, "alpha", "beta", False),
                (2, "beta", "alpha", True),
            ],
        )

        report = await _repair(committed_sessions, dry_run=False)

        assert (report.reverts_linked, report.duplicate_segments_resolved) == (1, 1)
        assert report.segments_reset == 0
        assert await _reads(committed_sessions, seg) == (False, None)
        await _t8_holds(committed_sessions)

    async def test_a_segment_whose_state_differs_is_reset_with_a_record(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Stored corrected although its history, once linked, says nothing is in
        effect: reset through the revert's write path, with an unlinked repair record.
        """
        _video, seg, _ids = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (2, "beta", "alpha", True)],
            stored=(True, "beta"),
        )

        dry = await _repair(committed_sessions, dry_run=True)
        real = await _repair(committed_sessions, dry_run=False)

        assert dry.segments_reset == real.segments_reset == 1
        assert await _reads(committed_sessions, seg) == (False, None)
        async with committed_sessions() as s:
            record = (
                await s.execute(
                    select(TranscriptCorrectionDB).where(
                        TranscriptCorrectionDB.correction_note == REPAIR_NOTE
                    )
                )
            ).scalar_one()
            assert record.reverts_correction_id is None
            assert (record.original_text, record.corrected_text) == ("beta", "alpha")
        await _t8_holds(committed_sessions)

    async def test_the_dry_run_writes_nothing(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (1, "alpha", "beta", False)],
            stored=(True, "beta"),
            owned_by_version=1,
        )
        before = await _snapshot(committed_sessions)

        await _repair(committed_sessions, dry_run=True)

        assert await _snapshot(committed_sessions) == before

    async def test_a_lost_update_is_superseded_without_changing_the_text(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Two batches raced: v2 started from the raw text, not v1's result (5
        production segments, 2026-12-18). The segment shows v2's text; v1 is undone by
        a linked repair revert and nothing the user sees changes. Mutation: drop the
        superseded step and the segment is unlinkable."""
        _video, seg, (v1, _v2) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (2, "alpha", "gamma", False)],
            stored=(True, "gamma"),
        )

        dry = await _repair(committed_sessions, dry_run=True)
        real = await _repair(committed_sessions, dry_run=False)

        assert dry.model_dump(exclude={"constraint"}) == real.model_dump(
            exclude={"constraint"}
        )
        assert (real.unlinkable_reverts, real.segments_reset) == (0, 0)
        assert real.constraint == "validated"
        assert await _reads(committed_sessions, seg) == (True, "gamma")
        async with committed_sessions() as s:
            repair = (
                await s.execute(
                    select(TranscriptCorrectionDB).where(
                        TranscriptCorrectionDB.correction_note == REPAIR_NOTE
                    )
                )
            ).scalar_one()
            assert repair.reverts_correction_id == v1
            assert repair.original_text == repair.corrected_text == "gamma"
        await _t8_holds(committed_sessions)
        assert (
            await _repair(committed_sessions, dry_run=False)
        ).segments_needing_repair == 0

    async def test_whitespace_drift_in_the_stored_correction_is_not_a_reset(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """The whitespace backfill (#293) normalized stored corrections but not their
        records (19 production segments). Stored and derived agree through the
        stored-text fold: no candidate, nothing visible changes. Mutation: compare
        without the fold and the segment is reset to the record's line break."""
        _video, seg, _ids = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta\ngamma", False)],
            stored=(True, "beta gamma"),
        )

        report = await _repair(committed_sessions, dry_run=False)

        assert report.segments_needing_repair == 0
        assert await _reads(committed_sessions, seg) == (True, "beta gamma")
        await _t8_holds(committed_sessions)

    async def test_an_unfollowable_history_is_left_alone_and_does_not_block_validation(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """A revert linked to another segment's correction: no repair step resolves
        it, so the segment is left as it is and reported; the check is still
        validated, because no revert lacks a link."""
        video_id, seg, (c1,) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False)],
            stored=(True, "beta"),
        )
        async with committed_sessions() as s:
            other = await seed_segment(s, video_id, "en", 4.0, 1, text="delta")
            foreign = _row(video_id, "en", other, 1, "delta", "epsilon")
            s.add(foreign)
            other_segment = await s.get(TranscriptSegmentDB, other)
            assert other_segment is not None
            other_segment.has_correction, other_segment.corrected_text = True, "epsilon"
            await s.flush()
            await TranscriptSegmentRepository().finalize_transcripts(
                s, [(video_id, "en")], corrected_at=datetime.now(tz=UTC)
            )
            stray = _row(video_id, "en", seg, 2, "beta", "alpha", revert=True)
            stray.reverts_correction_id = foreign.id
            s.add(stray)
            await s.commit()
        before = await _snapshot(committed_sessions)

        report = await _repair(committed_sessions, dry_run=False)

        assert report.unlinkable_reverts == 1
        assert report.constraint == "validated"
        assert await _snapshot(committed_sessions) == before
        assert c1 is not None

    async def test_a_failing_segment_rolls_back_alone(
        self,
        committed_sessions: async_sessionmaker[AsyncSession],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _v1, seg1, (_c1, r1) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (2, "beta", "alpha", True)],
        )
        _v2, seg2, (c2, r2) = await _legacy(
            committed_sessions,
            [(1, "alpha", "beta", False), (2, "beta", "alpha", True)],
        )
        original = TranscriptCorrectionRepository.link_revert

        async def fail_on_first(
            self: TranscriptCorrectionRepository,
            session: AsyncSession,
            *,
            revert_id: uuid.UUID,
            correction_id: uuid.UUID,
        ) -> bool:
            if revert_id == r1:
                raise RuntimeError("placeholder failure")
            return await original(
                self, session, revert_id=revert_id, correction_id=correction_id
            )

        monkeypatch.setattr(
            TranscriptCorrectionRepository, "link_revert", fail_on_first
        )

        report = await _repair(committed_sessions, dry_run=False)

        assert (report.failed_segments, report.reverts_linked) == (1, 1)
        assert report.constraint == "not validated"
        async with committed_sessions() as s:
            failed = await s.get(TranscriptCorrectionDB, r1)
            done = await s.get(TranscriptCorrectionDB, r2)
            assert failed is not None and failed.reverts_correction_id is None
            assert done is not None and done.reverts_correction_id == c2
        assert seg1 != seg2
