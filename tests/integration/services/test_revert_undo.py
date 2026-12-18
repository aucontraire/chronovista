"""A revert is an editor's undo (Feature 125, #431).

Each revert steps back one correction still in effect, never a revert; when nothing is
left the segment reads its original text and is no longer corrected. Every revert
records the correction it undid, and undoing a correction removes the mentions it
created (FR-023). Placeholder text only (R1).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from uuid_utils import uuid7

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import VideoTranscript as VideoTranscriptDB
from chronovista.db.transcript_rules import segment_effective_text
from chronovista.exceptions import (
    CorrectionHistoryNeedsRepairError,
)
from chronovista.models.batch_correction_models import BatchRevertPlan
from chronovista.models.enums import BatchRevertOutcome, CorrectionType
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.services.invariant_audit_service import (
    REGISTRY,
    run_checks,
    select_checks,
)
from tests.factories.mention_world import (
    A_NAME,
    assert_mentions_ok,
    correct,
    correction_service,
    count_of,
    is_current,
    new_video_id,
    scope_state,
    seed_world,
    set_text,
    settle,
    stored_mention_count,
)
from tests.factories.proximity_seed import seed_mention, seed_segment, seed_video
from tests.integration.db_locks import backend_pid, until_blocked

pytestmark = pytest.mark.asyncio

_METADATA_CHECKS = ("T1-correction-flag", "T1-correction-count", "T7-stored-full-text")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _undo_world(
    session: AsyncSession, language: str = "en", text: str = "alpha"
) -> tuple[str, int]:
    """One video, one transcript in ``language``, one segment reading ``text``."""
    video_id = new_video_id()
    await seed_video(session, video_id, (language,))
    segment_id = await seed_segment(session, video_id, language, 0.0, 0, text=text)
    return video_id, segment_id


async def _apply(
    session: AsyncSession, video_id: str, language: str, segment_id: int, text: str
) -> TranscriptCorrectionDB:
    return await correction_service().apply_correction(
        session,
        video_id=video_id,
        language_code=language,
        segment_id=segment_id,
        corrected_text=text,
        correction_type=CorrectionType.SPELLING,
    )


async def _revert(
    session: AsyncSession,
    video_id: str,
    language: str,
    segment_id: int,
) -> TranscriptCorrectionDB:
    return await correction_service().revert_correction(
        session,
        segment_id=segment_id,
        video_id=video_id,
        language_code=language,
    )


async def _reads(session: AsyncSession, segment_id: int) -> tuple[str, bool]:
    """What the segment reads as, and whether it is marked corrected."""
    segment = (
        await session.execute(
            select(TranscriptSegmentDB)
            .where(TranscriptSegmentDB.id == segment_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    text = segment_effective_text(
        segment.text, segment.corrected_text, segment.has_correction
    )
    return text, segment.has_correction


async def _history(
    session: AsyncSession, segment_id: int
) -> list[TranscriptCorrectionDB]:
    return list(
        (
            await session.execute(
                select(TranscriptCorrectionDB)
                .where(TranscriptCorrectionDB.segment_id == segment_id)
                .order_by(
                    TranscriptCorrectionDB.version_number, TranscriptCorrectionDB.id
                )
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def _correction_count(session: AsyncSession, video_id: str) -> int:
    return int(
        (
            await session.execute(
                select(VideoTranscriptDB.correction_count)
                .where(VideoTranscriptDB.video_id == video_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
    )


def _url(session: AsyncSession) -> str:
    assert session.bind is not None
    return session.bind.url.render_as_string(hide_password=True)


async def _assert_metadata_holds(session: AsyncSession) -> None:
    """T1 and T7, by the audit's own checks (each test's schema is its own)."""
    run = await run_checks(
        session,
        select_checks(REGISTRY, list(_METADATA_CHECKS)),
        database_url=_url(session),
        take_snapshot=False,
    )
    for result in run.results:
        assert result.outcome != "error", result.error
        assert not result.keys, f"{result.check_id}: {sorted(result.keys)}"


async def _seed_duplicate_first_corrections(
    session: AsyncSession, video_id: str, language: str, segment_id: int
) -> None:
    """Two identical version-1 records, as two concurrent first corrections wrote
    before the segment lock (the production shape the repair resolves)."""
    for _ in range(2):
        session.add(
            TranscriptCorrectionDB(
                # A standard UUID: several rows in one flush are matched back by id.
                id=uuid.UUID(bytes=uuid7().bytes),
                video_id=video_id,
                language_code=language,
                segment_id=segment_id,
                correction_type=CorrectionType.SPELLING.value,
                original_text="alpha",
                corrected_text="beta",
                version_number=1,
            )
        )
    segment = await session.get(TranscriptSegmentDB, segment_id)
    assert segment is not None
    segment.corrected_text = "beta"
    segment.has_correction = True
    await session.flush()


# ---------------------------------------------------------------------------
# US1: each revert steps back one correction
# ---------------------------------------------------------------------------


class TestRevertSteps:
    """The #431 reproduction (quickstart §2), on a plain and a region-coded transcript.

    Mutation: revert the newest record of any kind (the pre-125 rule) and the second
    revert toggles back to ``gamma`` instead of stepping to ``alpha``.
    """

    @pytest.mark.parametrize("language", ["en", "es-MX"])
    async def test_each_revert_steps_back_one_correction(
        self, db_session: AsyncSession, language: str
    ) -> None:
        video_id, seg = await _undo_world(db_session, language)
        beta = await _apply(db_session, video_id, language, seg, "beta")
        gamma = await _apply(db_session, video_id, language, seg, "gamma")
        assert await _correction_count(db_session, video_id) == 1

        # US1-1: back to the previous correction, still corrected.
        first = await _revert(db_session, video_id, language, seg)
        assert await _reads(db_session, seg) == ("beta", True)
        assert first.reverts_correction_id == gamma.id  # US1-6
        await _assert_metadata_holds(db_session)

        # US1-2/3: back to the original, no longer corrected or counted.
        second = await _revert(db_session, video_id, language, seg)
        assert await _reads(db_session, seg) == ("alpha", False)
        assert second.reverts_correction_id == beta.id
        assert await _correction_count(db_session, video_id) == 0
        await _assert_metadata_holds(db_session)

        # US1-4 / FR-004: nothing in effect — refused, nothing written.
        before = len(await _history(db_session, seg))
        with pytest.raises(ValueError, match="no active correction"):
            await _revert(db_session, video_id, language, seg)
        assert len(await _history(db_session, seg)) == before

        # US1-5 / FR-003: a new correction never brings back an undone one.
        delta = await _apply(db_session, video_id, language, seg, "delta")
        assert await _reads(db_session, seg) == ("delta", True)
        third = await _revert(db_session, video_id, language, seg)
        assert third.reverts_correction_id == delta.id
        assert await _reads(db_session, seg) == ("alpha", False)
        await _assert_metadata_holds(db_session)

        # Every revert record says what it undid, and versions keep counting up.
        history = await _history(db_session, seg)
        assert [r.version_number for r in history] == [1, 2, 3, 4, 5, 6]
        assert all(
            (r.reverts_correction_id is not None)
            == (r.correction_type == CorrectionType.REVERT.value)
            for r in history
        )

    async def test_history_needing_repair_is_refused_with_nothing_written(
        self, db_session: AsyncSession
    ) -> None:
        """FR-015a: duplicate first records — the rule will not guess which a revert
        undoes; the segment, its history and the transcript stay as they are."""
        video_id, seg = await _undo_world(db_session)
        await _seed_duplicate_first_corrections(db_session, video_id, "en", seg)
        before = len(await _history(db_session, seg))

        with pytest.raises(CorrectionHistoryNeedsRepairError):
            await _revert(db_session, video_id, "en", seg)

        assert len(await _history(db_session, seg)) == before
        assert await _reads(db_session, seg) == ("beta", True)

    async def test_a_segment_whose_state_differs_from_its_history_is_refused(
        self, db_session: AsyncSession
    ) -> None:
        """The stored segment says uncorrected while its history says beta is in
        effect: a revert would land where no preview says, so it is refused like a
        history needing repair, with nothing written (T8). Mutation: drop the
        agreement check and the revert writes a no-op record, or lands elsewhere."""
        video_id, seg = await _undo_world(db_session)
        await _apply(db_session, video_id, "en", seg, "beta")
        segment = await db_session.get(TranscriptSegmentDB, seg)
        assert segment is not None
        segment.has_correction = False
        segment.corrected_text = None
        await db_session.flush()
        before = len(await _history(db_session, seg))

        with pytest.raises(CorrectionHistoryNeedsRepairError):
            await _revert(db_session, video_id, "en", seg)

        assert len(await _history(db_session, seg)) == before

    async def test_a_raw_text_rewritten_to_equal_the_correction_still_reverts(
        self, db_session: AsyncSession
    ) -> None:
        """The whitespace backfill (#293) can make a segment's raw text equal its
        correction (one production segment, 2026-12-18). The revert still steps
        back: the text reads the same, but the segment is no longer corrected."""
        video_id, seg = await _undo_world(db_session)
        beta = await _apply(db_session, video_id, "en", seg, "beta")
        segment = await db_session.get(TranscriptSegmentDB, seg)
        assert segment is not None
        segment.text = "beta"
        await db_session.flush()

        revert = await _revert(db_session, video_id, "en", seg)

        assert revert.reverts_correction_id == beta.id
        assert (revert.original_text, revert.corrected_text) == ("beta", "beta")
        assert await _reads(db_session, seg) == ("beta", False)
        await _assert_metadata_holds(db_session)


# ---------------------------------------------------------------------------
# FR-023: undoing a correction removes the mentions it created
# ---------------------------------------------------------------------------


class TestRevertRemovesCorrectionMentions:
    """US1-7. Mutation: drop the correction-linked cascade from the revert and
    ``test_a_mention_the_revert_does_not_touch_is_still_removed`` goes red (the rebase
    alone keeps a mention whose words the revert leaves as they were)."""

    async def test_a_batch_created_mention_goes_with_its_correction(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text="we met Zeta Quuks today"
        )
        seg = world.seg_a["en"]
        await correct(db_session, seg, "Quuks", "Quux", entity_id=world.a)
        assert await count_of(db_session, world.a, world.video_id) == 1
        assert await stored_mention_count(db_session, world.a) == 1
        await settle(db_session, monkeypatch, world)

        await _revert(db_session, world.video_id, "en", seg)

        assert await count_of(db_session, world.a, world.video_id) == 0
        assert await stored_mention_count(db_session, world.a) == 0  # C3
        assert not is_current(await scope_state(db_session, world.video_id))  # P1
        await assert_mentions_ok(db_session, world.video_id)  # M1
        await _assert_metadata_holds(db_session)

    async def test_a_mention_the_revert_does_not_touch_is_still_removed(
        self, db_session: AsyncSession
    ) -> None:
        """A correction-linked mention outside the words the revert rewrites: the
        rebase would only keep it in place; FR-023 removes it because the correction
        that created it is undone."""
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text=f"{A_NAME} met alpha"
        )
        seg = world.seg_a["en"]
        correction = await _apply(
            db_session, world.video_id, "en", seg, f"{A_NAME} met beta"
        )
        db_session.add(
            EntityMentionDB(
                entity_id=world.a,
                segment_id=seg,
                video_id=world.video_id,
                language_code="en",
                mention_text=A_NAME,
                detection_method="user_correction",
                mention_source="transcript",
                match_start=0,
                match_end=len(A_NAME),
                correction_id=correction.id,
            )
        )
        await db_session.flush()
        await EntityMentionRepository().update_entity_counters(db_session, [world.a])
        assert await stored_mention_count(db_session, world.a) == 1

        await _revert(db_session, world.video_id, "en", seg)

        assert await count_of(db_session, world.a, world.video_id) == 0
        assert await stored_mention_count(db_session, world.a) == 0
        await assert_mentions_ok(db_session, world.video_id)

    async def test_a_mention_of_another_correction_stays(
        self, db_session: AsyncSession
    ) -> None:
        """Only the undone correction's mentions go: undoing a later correction keeps
        the mention an earlier one created."""
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text="we met Zeta Quuks today"
        )
        seg = world.seg_a["en"]
        await correct(db_session, seg, "Quuks", "Quux", entity_id=world.a)
        await _apply(db_session, world.video_id, "en", seg, "we met Zeta Quux tonight")

        await _revert(db_session, world.video_id, "en", seg)

        assert await _reads(db_session, seg) == ("we met Zeta Quux today", True)
        assert await count_of(db_session, world.a, world.video_id) == 1
        assert await stored_mention_count(db_session, world.a) == 1
        await assert_mentions_ok(db_session, world.video_id)


class TestDownstreamReadersAfterRevert:
    """Cross-Feature Data Contract: after a revert removes a correction's mention, the
    entity's video list and the videos filter agree with the mentions left."""

    async def _video_ids_for(self, api: AsyncClient, entity_id: uuid.UUID) -> set[str]:
        listed = await api.get(
            "/api/v1/videos", params={"entity_id": str(entity_id), "limit": 100}
        )
        assert listed.status_code == 200, listed.text
        entity_videos = await api.get(f"/api/v1/entities/{entity_id}/videos")
        assert entity_videos.status_code == 200, entity_videos.text
        filtered = {row["video_id"] for row in listed.json()["data"]}
        per_entity = {row["video_id"] for row in entity_videos.json()["data"]}
        assert filtered == per_entity
        return filtered

    async def test_the_video_leaves_the_entity_when_its_only_mention_goes(
        self, db_session: AsyncSession, api: AsyncClient
    ) -> None:
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text="we met Zeta Quuks today"
        )
        await correct(db_session, world.seg_a["en"], "Quuks", "Quux", entity_id=world.a)
        assert world.video_id in await self._video_ids_for(api, world.a)

        await _revert(db_session, world.video_id, "en", world.seg_a["en"])

        assert world.video_id not in await self._video_ids_for(api, world.a)

    async def test_the_video_stays_when_another_mention_qualifies(
        self, db_session: AsyncSession, api: AsyncClient
    ) -> None:
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text="we met Zeta Quuks today",
            b_segment_text=f"{A_NAME} replied",
        )
        await seed_mention(
            db_session,
            entity_id=world.a,
            video_id=world.video_id,
            language_code="en",
            segment_id=world.seg_b["en"],
            match_start=0,
        )
        await correct(db_session, world.seg_a["en"], "Quuks", "Quux", entity_id=world.a)

        await _revert(db_session, world.video_id, "en", world.seg_a["en"])

        assert world.video_id in await self._video_ids_for(api, world.a)


# ---------------------------------------------------------------------------
# FR-007: concurrent writers of one segment's history
# ---------------------------------------------------------------------------


async def _committed_world(
    factory: async_sessionmaker[AsyncSession], corrections: Sequence[str]
) -> tuple[str, int]:
    async with factory() as setup:
        video_id, seg = await _undo_world(setup)
        for text in corrections:
            await _apply(setup, video_id, "en", seg, text)
        await setup.commit()
    return video_id, seg


async def _first_waits_for_second(
    factory: async_sessionmaker[AsyncSession],
    holder: object,
    waiter: object,
) -> None:
    """Run ``holder`` until it holds the segment lock, start ``waiter``, prove it is
    blocked by ``holder``, then let both finish."""
    held = asyncio.Event()
    release = asyncio.Event()
    waiter_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def run_holder() -> None:
        async with factory() as a:
            await holder(a)  # type: ignore[operator]
            held.set()
            await release.wait()
            await a.commit()

    async def run_waiter() -> None:
        async with factory() as b:
            waiter_pid.set_result(await backend_pid(b))
            await waiter(b)  # type: ignore[operator]
            await b.commit()

    task_a = asyncio.create_task(run_holder())
    task_b: asyncio.Task[None] | None = None
    try:
        waiting = asyncio.ensure_future(held.wait())
        await asyncio.wait({waiting, task_a}, timeout=10, return_when="FIRST_COMPLETED")
        waiting.cancel()
        if task_a.done():
            task_a.result()
        assert held.is_set(), "the first writer never took the lock"
        task_b = asyncio.create_task(run_waiter())
        pid = await asyncio.wait_for(asyncio.shield(waiter_pid), timeout=10)
        assert await until_blocked(factory, pid), "the second writer never waited"
        release.set()
        await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=20)
    finally:
        release.set()
        for task in (task_a, task_b):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(t for t in (task_a, task_b) if t is not None), return_exceptions=True
        )


@pytest.mark.timeout(60)
class TestConcurrentHistoryWriters:
    """Mutation: remove ``lock_for_history`` from ``revert_correction`` (or from
    ``apply_correction``) and the second writer no longer waits, so the first
    assertion goes red; without it two reverts both undo ``gamma`` (the unique index
    then rejects the second) and two first corrections both write version 1."""

    async def test_two_reverts_undo_two_steps(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        video_id, seg = await _committed_world(committed_sessions, ["beta", "gamma"])

        async def revert(session: AsyncSession) -> None:
            await _revert(session, video_id, "en", seg)

        await _first_waits_for_second(committed_sessions, revert, revert)

        async with committed_sessions() as check:
            history = await _history(check, seg)
            assert await _reads(check, seg) == ("alpha", False)
            undone = [
                r.reverts_correction_id for r in history if r.reverts_correction_id
            ]
            assert sorted(undone) == sorted(r.id for r in history[:2])

    async def test_two_first_corrections_write_versions_one_and_two(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        video_id, seg = await _committed_world(committed_sessions, [])

        async def correct_beta(session: AsyncSession) -> None:
            await _apply(session, video_id, "en", seg, "beta")

        async def correct_gamma(session: AsyncSession) -> None:
            await _apply(session, video_id, "en", seg, "gamma")

        await _first_waits_for_second(committed_sessions, correct_beta, correct_gamma)

        async with committed_sessions() as check:
            history = await _history(check, seg)
            assert [(r.version_number, r.original_text) for r in history] == [
                (1, "alpha"),
                (2, "beta"),  # the second writer read the first's committed text
            ]

    async def test_a_correction_is_undone_at_most_once(
        self, db_session: AsyncSession
    ) -> None:
        """The partial unique index on the link is the database's own guard."""
        video_id, seg = await _undo_world(db_session)
        beta = await _apply(db_session, video_id, "en", seg, "beta")
        await _revert(db_session, video_id, "en", seg)
        db_session.add(
            TranscriptCorrectionDB(
                video_id=video_id,
                language_code="en",
                segment_id=seg,
                correction_type=CorrectionType.REVERT.value,
                original_text="beta",
                corrected_text="alpha",
                version_number=3,
                reverts_correction_id=beta.id,
            )
        )
        with pytest.raises(IntegrityError, match="uq_transcript_corrections_reverts"):
            await db_session.flush()


@pytest.mark.timeout(60)
class TestBatchChunkLocksItsSegmentsFirst:
    """T019: a batch chunk locks all of its segments before its first write, so a
    single correction on one of them waits at the segment instead of deadlocking.

    Script: the batch applies S1 (now holding S1, S2 and the transcript's scope) and
    pauses; a single correction on S2 starts and must wait for the batch; the batch
    resumes and commits; the single correction finishes. Mutation: remove the chunk's
    up-front ``lock_for_history`` in ``apply_to_segments``; the single correction then
    takes S2 and waits for the scope, the batch waits for S2, Postgres aborts one as a
    deadlock victim, and the batch reports a failed segment.
    """

    async def test_a_batch_and_a_single_correction_on_one_of_its_segments(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        from tests.factories.mention_world import (
            batch_service,
            make_entity,
            new_batch_id,
        )

        async with committed_sessions() as setup:
            video_id = new_video_id()
            await seed_video(setup, video_id, ("en",))
            entity = await make_entity(setup, A_NAME)
            segments = []
            for n, tail in enumerate(("spoke", "replied")):
                seg = await seed_segment(
                    setup, video_id, "en", float(n * 4), n, text=f"{A_NAME} {tail}"
                )
                await seed_mention(
                    setup,
                    entity_id=entity,
                    video_id=video_id,
                    language_code="en",
                    segment_id=seg,
                    match_start=0,
                )
                segments.append(seg)
            await setup.commit()
        s1, s2 = segments

        batch = batch_service()
        original_apply = batch._correction_service.apply_correction
        held = asyncio.Event()
        release = asyncio.Event()

        async def apply_then_pause(*args: object, **kwargs: object) -> object:
            record = await original_apply(*args, **kwargs)  # type: ignore[arg-type]
            if not held.is_set():
                held.set()
                await release.wait()
            return record

        batch._correction_service.apply_correction = apply_then_pause  # type: ignore[method-assign]
        single_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        outcome: dict[str, object] = {}

        async def run_batch() -> None:
            async with committed_sessions() as a:
                outcome["batch"] = await batch.apply_to_segments(
                    a,
                    pattern=A_NAME,
                    replacement="someone",
                    segment_ids=[s1, s2],
                    correction_type=CorrectionType.PROPER_NOUN,
                    auto_rebuild=False,
                    batch_id=new_batch_id(),
                )

        async def run_single() -> None:
            async with committed_sessions() as b:
                single_pid.set_result(await backend_pid(b))
                await _apply(b, video_id, "en", s2, "nobody replied")
                await b.commit()

        task_a = asyncio.create_task(run_batch())
        task_b: asyncio.Task[None] | None = None
        try:
            waiting = asyncio.ensure_future(held.wait())
            await asyncio.wait(
                {waiting, task_a}, timeout=10, return_when="FIRST_COMPLETED"
            )
            waiting.cancel()
            if task_a.done():
                task_a.result()
            assert held.is_set(), "the batch never applied its first segment"
            task_b = asyncio.create_task(run_single())
            pid = await asyncio.wait_for(asyncio.shield(single_pid), timeout=10)
            assert await until_blocked(committed_sessions, pid), "B never waited"
            release.set()
            await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=30)
        finally:
            release.set()
            for task in (task_a, task_b):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (task_a, task_b) if t is not None), return_exceptions=True
            )

        result = outcome["batch"]
        assert result.total_failed == 0, result  # type: ignore[attr-defined]
        assert result.total_applied == 2, result  # type: ignore[attr-defined]
        async with committed_sessions() as check:
            history = await _history(check, s2)
            assert [r.version_number for r in history] == [1, 2]
            assert await _reads(check, s2) == ("nobody replied", True)


# ---------------------------------------------------------------------------
# US3: batch revert follows the same rule (FR-012 to FR-014, D2, SC-004)
# ---------------------------------------------------------------------------


class TestBatchRevertUndo:
    """Mutation: drop the corrected-again outcome and the by-ID
    run steps S2's manual correction back; drop the dry run's shared decision and
    the plan's counts stop equalling the real run's."""

    async def test_by_id_reverts_only_where_the_batch_is_on_top(
        self, db_session: AsyncSession
    ) -> None:
        from tests.factories.mention_world import batch_service, new_batch_id

        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text="we met Zeta Quuks today"
        )
        s1 = world.seg_a["en"]
        s2 = world.seg_b["en"]
        s3 = await seed_segment(
            db_session, world.video_id, "en", 20.0, 2, text="we met Zeta Quuks again"
        )
        await set_text(db_session, s2, "we met Zeta Quuks tonight")
        batch_id = new_batch_id()
        applied = await batch_service().apply_to_segments(
            db_session,
            pattern="Quuks",
            replacement="Quux",
            segment_ids=[s1, s2, s3],
            correction_type=CorrectionType.PROPER_NOUN,
            auto_rebuild=False,
            entity_id=world.a,
            batch_id=batch_id,
        )
        assert applied.total_applied == 3, applied
        assert await count_of(db_session, world.a, world.video_id) == 3
        # S2: corrected again after the batch (outside the mention's words).
        await _apply(db_session, world.video_id, "en", s2, "we met Zeta Quux late")
        # S3: a duplicate copy of its batch record (the shape the repair resolves).
        [s3_record] = await _history(db_session, s3)
        db_session.add(
            TranscriptCorrectionDB(
                id=uuid.UUID(bytes=uuid7().bytes),
                video_id=world.video_id,
                language_code="en",
                segment_id=s3,
                correction_type=s3_record.correction_type,
                original_text=s3_record.original_text,
                corrected_text=s3_record.corrected_text,
                version_number=1,
                batch_id=batch_id,
            )
        )
        await db_session.flush()

        service = batch_service()
        plan = await service.batch_revert(db_session, batch_id=batch_id, dry_run=True)
        result = await service.batch_revert(db_session, batch_id=batch_id)

        assert isinstance(plan, BatchRevertPlan)
        assert plan.result == result  # D2: the dry run is the real run's report
        assert {i.segment_id: i.outcome for i in plan.items} == {
            s1: BatchRevertOutcome.REVERT,
            s2: BatchRevertOutcome.CORRECTED_AGAIN,
            s3: BatchRevertOutcome.NEEDS_REPAIR,
        }
        assert (
            result.total_applied,
            result.total_skipped,
            result.skipped_corrected_again_count,
            result.skipped_needs_repair_count,
        ) == (
            1,
            0,
            1,
            1,
        )  # SC-004: the four counts sum to the batch's segments
        assert await _reads(db_session, s1) == ("we met Zeta Quuks today", False)
        assert await _reads(db_session, s2) == ("we met Zeta Quux late", True)
        # FR-023: S1's batch-created mention went with its correction; S2's and S3's
        # stayed, because those segments were left unchanged.
        mentions = [
            m.segment_id
            for m in (
                await db_session.execute(
                    select(EntityMentionDB).where(
                        EntityMentionDB.video_id == world.video_id,
                        EntityMentionDB.entity_id == world.a,
                    )
                )
            ).scalars()
        ]
        assert sorted(mentions) == sorted([s2, s3])
        assert await stored_mention_count(db_session, world.a) == 2
        await assert_mentions_ok(db_session, world.video_id)
        await _assert_metadata_holds(db_session)

        # D3: a second run changes nothing (S1's batch correction is already undone).
        before = [len(await _history(db_session, s)) for s in (s1, s2, s3)]
        again = await service.batch_revert(db_session, batch_id=batch_id)
        assert again.total_applied == 0
        assert (again.total_skipped, again.skipped_corrected_again_count) == (1, 1)
        assert [len(await _history(db_session, s)) for s in (s1, s2, s3)] == before

    async def test_by_pattern_each_segment_steps_back_once_per_run(
        self, db_session: AsyncSession
    ) -> None:
        from tests.factories.mention_world import batch_service

        video_id = new_video_id()
        await seed_video(db_session, video_id, ("en",))
        p1 = await seed_segment(db_session, video_id, "en", 0.0, 0, text="alpha")
        p2 = await seed_segment(db_session, video_id, "en", 4.0, 1, text="beta")
        await _apply(db_session, video_id, "en", p1, "alpha zz")
        await _apply(db_session, video_id, "en", p2, "beta zz")
        await _apply(db_session, video_id, "en", p2, "beta zz2")
        service = batch_service()

        plan = await service.batch_revert(db_session, pattern="zz", dry_run=True)
        first = await service.batch_revert(db_session, pattern="zz")

        assert isinstance(plan, BatchRevertPlan)
        assert plan.result == first
        assert {i.segment_id: i.target_text for i in plan.items} == {
            p1: "alpha",
            p2: "beta zz",
        }
        assert first.total_applied == 2
        assert await _reads(db_session, p1) == ("alpha", False)
        assert await _reads(db_session, p2) == ("beta zz", True)  # one step, not two

        # FR-014: the same run again steps back again (only P2 still matches).
        second = await service.batch_revert(db_session, pattern="zz")
        assert second.total_applied == 1
        assert await _reads(db_session, p2) == ("beta", False)
        await _assert_metadata_holds(db_session)

    async def test_by_id_already_undone_is_a_skip_and_a_redone_top_reverts(
        self, db_session: AsyncSession
    ) -> None:
        """S1: the batch's correction was undone, then a new correction made: the
        batch is not on top and not in effect, so S1 is skipped (not "corrected
        again"). S2: a later correction was undone, so the batch's correction is on
        top again: S2 is reverted. Mutation: judge "corrected again" over all the
        batch's records instead of those in effect, and S1 goes red."""
        from tests.factories.mention_world import batch_service, new_batch_id

        video_id = new_video_id()
        await seed_video(db_session, video_id, ("en",))
        s1 = await seed_segment(db_session, video_id, "en", 0.0, 0, text="alpha one")
        s2 = await seed_segment(db_session, video_id, "en", 4.0, 1, text="alpha two")
        batch_id = new_batch_id()
        await batch_service().apply_to_segments(
            db_session,
            pattern="alpha",
            replacement="beta",
            segment_ids=[s1, s2],
            correction_type=CorrectionType.SPELLING,
            auto_rebuild=False,
            batch_id=batch_id,
        )
        await _revert(db_session, video_id, "en", s1)
        await _apply(db_session, video_id, "en", s1, "gamma one")
        await _apply(db_session, video_id, "en", s2, "gamma two")
        await _revert(db_session, video_id, "en", s2)

        plan = await batch_service().batch_revert(
            db_session, batch_id=batch_id, dry_run=True
        )

        assert isinstance(plan, BatchRevertPlan)
        assert {i.segment_id: i.outcome for i in plan.items} == {
            s1: BatchRevertOutcome.SKIPPED,
            s2: BatchRevertOutcome.REVERT,
        }

    async def _pair(self, session: AsyncSession) -> tuple[str, int, int]:
        """Two segments a cross-segment correction joins, changing both halves
        ("Zeta" | "Quuks" → "Zita" | "Quux")."""
        from tests.factories.mention_world import batch_service

        video_id = new_video_id()
        await seed_video(session, video_id, ("en",))
        a = await seed_segment(session, video_id, "en", 0.0, 0, text="we met Zeta")
        b = await seed_segment(session, video_id, "en", 4.0, 1, text="Quuks today")
        result = await batch_service().find_and_replace(
            session,
            pattern="Zeta Quuks",
            replacement="Zita Quux",  # both halves change: "Zita" | "Quux"
            video_ids=[video_id],
            cross_segment=True,
        )
        assert result.total_applied >= 1, result  # type: ignore[union-attr]
        return video_id, a, b

    async def test_a_pair_steps_back_on_both_sides_under_a_later_revert(
        self, db_session: AsyncSession
    ) -> None:
        """The pair correction is on top of A again after a later correction on A
        was undone, so A's newest record is a revert; the partner is still found
        from the correction on top. Phase 5 review #1 (a)."""
        from tests.factories.mention_world import batch_service

        video_id, a, b = await self._pair(db_session)
        a_pair, _ = await _reads(db_session, a)
        b_pair, _ = await _reads(db_session, b)
        await _apply(db_session, video_id, "en", a, a_pair + " indeed")
        await _revert(db_session, video_id, "en", a)

        result = await batch_service().batch_revert(db_session, pattern=a_pair)

        assert result.total_applied == 2, result  # type: ignore[union-attr]
        assert await _reads(db_session, a) == ("we met Zeta", False)
        assert await _reads(db_session, b) == ("Quuks today", False)
        assert b_pair != "Quuks today"
        await _assert_metadata_holds(db_session)

    async def test_a_partner_corrected_again_is_left_and_counted(
        self, db_session: AsyncSession
    ) -> None:
        """The user corrected the partner again after the pair: reverting the pair by
        pattern steps A back, leaves B's later correction alone and counts it
        "corrected again". Phase 5 review #1 (b)."""
        from tests.factories.mention_world import batch_service

        video_id, a, b = await self._pair(db_session)
        a_pair, _ = await _reads(db_session, a)
        b_pair, _ = await _reads(db_session, b)
        await _apply(db_session, video_id, "en", b, b_pair + " again")

        plan = await batch_service().batch_revert(
            db_session, pattern=a_pair, dry_run=True
        )
        result = await batch_service().batch_revert(db_session, pattern=a_pair)

        assert isinstance(plan, BatchRevertPlan)
        assert plan.result == result
        assert {(i.segment_id, i.is_partner, i.outcome) for i in plan.items} == {
            (a, False, BatchRevertOutcome.REVERT),
            (b, True, BatchRevertOutcome.CORRECTED_AGAIN),
        }
        assert await _reads(db_session, a) == ("we met Zeta", False)
        assert await _reads(db_session, b) == (b_pair + " again", True)
