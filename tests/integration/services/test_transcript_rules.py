"""Transcript rules across every correction path (Feature 120).

The metadata a transcript stores about its segments (the correction flag and count, the
full text) must agree with the segments after every path that changes one (FR-004a),
on region-coded transcripts as on bare-coded ones (FR-004, SC-002). Reverting a segment
removes the mention its correction created (#420, FR-022).

Everything is synthetic: generated video ids and placeholder names (R1).
"""

from __future__ import annotations

import asyncio
import itertools
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, MultipleResultsFound
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import aliased

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import VideoTranscript as VideoTranscriptDB
from chronovista.db.transcript_rules import (
    effective_text_ilike_sql,
    effective_text_sql,
    segment_effective_text,
)
from chronovista.models.enums import CorrectionType, DownloadReason, TranscriptType
from chronovista.models.video_transcript import MetadataField, VideoTranscriptCreate
from chronovista.repositories.entity_mention_repository import (
    EntityMentionRepository,
    _effective_segment_text,
)
from chronovista.repositories.transcript_segment_repository import (
    TranscriptSegmentRepository,
    escape_like_pattern,
)
from chronovista.repositories.video_transcript_repository import (
    VideoTranscriptRepository,
)
from chronovista.services.entity_mention_scan_service import EntityMentionScanService
from tests.factories.mention_world import (
    A_NAME,
    GARBLE,
    World,
    batch_service,
    correct,
    correction_service,
    is_current,
    make_entity,
    mark_corrected,
    new_video_id,
    scan,
    scope_state,
    seed_segments,
    session_factory,
    set_text,
    settle,
)
from tests.factories.proximity_seed import seed_mention, seed_segment, seed_video

pytestmark = pytest.mark.asyncio


class RegionWorld(BaseModel):
    """One video with a region-coded transcript of two segments, and no entities."""

    video_id: str
    language: str
    seg_a: int
    seg_b: int

    @property
    def key(self) -> tuple[str, str]:
        return (self.video_id, self.language)


async def _region_world(session: AsyncSession, language: str = "es-MX") -> RegionWorld:
    """One video whose transcript is stored as ``language`` (region in capitals)."""
    video_id = new_video_id()
    await seed_video(session, video_id, (language,))
    return RegionWorld(
        video_id=video_id,
        language=language,
        seg_a=await seed_segment(session, video_id, language, 10.0, 0),
        seg_b=await seed_segment(session, video_id, language, 14.0, 1),
    )


async def _mentions(
    session: AsyncSession, entity_id: uuid.UUID, video_id: str
) -> list[EntityMentionDB]:
    result = await session.execute(
        select(EntityMentionDB)
        .where(
            EntityMentionDB.entity_id == entity_id,
            EntityMentionDB.video_id == video_id,
        )
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


def _assert_correction_owned(rows: list[EntityMentionDB]) -> None:
    """The mention is the correction's own, so the test proves #420 and nothing else."""
    assert len(rows) == 1
    assert rows[0].detection_method == "user_correction"
    assert rows[0].correction_id is not None


class TestRevertRemovesCorrectionMention:
    """#420: reverting a segment removes the mention its correction created.

    The mention a tagged batch correction records asserts the corrected words. When a
    single-segment revert takes those words away, the mention goes, the entity's stored
    counters equal a recount, and the transcript's proximity scope is marked stale. That
    the scope is marked stale *before* the delete (P1) is pinned by
    ``test_proximity_single_source_fitness.py``, not here.

    Mutation: make ``_rebase_segment_mentions`` return early on a revert; the mention
    survives and every test here goes red.
    """

    async def _assert_cleaned(
        self, session: AsyncSession, entity_id: uuid.UUID, video_id: str
    ) -> None:
        assert await _mentions(session, entity_id, video_id) == []
        drift = await EntityMentionRepository().entity_counter_drift(session)
        assert str(entity_id) not in drift
        assert not is_current(await scope_state(session, video_id))

    async def test_a_single_segment_mention(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        a, video, seg, _ = await seed_segments(db_session, f"we saw {GARBLE} here")
        await correct(db_session, seg, GARBLE, A_NAME, entity_id=a)
        _assert_correction_owned(await _mentions(db_session, a, video))
        await settle(db_session, monkeypatch, _as_world(a, video))

        await correction_service().revert_correction(db_session, segment_id=seg)

        await self._assert_cleaned(db_session, a, video)

    @pytest.mark.parametrize("reverted", ["start", "end"])
    async def test_a_spanning_mention(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        reverted: str,
    ) -> None:
        # Both halves garbled, so the correction changes (and a revert can undo) each.
        a, video, sa, sb = await seed_segments(
            db_session, "we saw Zeda", "Quuks is here"
        )
        await correct(
            db_session, sa, "Zeda Quuks", A_NAME, entity_id=a, cross_segment=True
        )
        spans = await _mentions(db_session, a, video)
        _assert_correction_owned(spans)
        assert spans[0].end_segment_id == sb
        await settle(db_session, monkeypatch, _as_world(a, video))

        await correction_service().revert_correction(
            db_session, segment_id=sa if reverted == "start" else sb
        )

        await self._assert_cleaned(db_session, a, video)


def _as_world(entity_id: uuid.UUID, video_id: str) -> World:
    """The minimal ``World`` that ``settle`` needs: the video and its language."""
    return World(
        video_id=video_id,
        languages=("en",),
        a=entity_id,
        b=entity_id,
        seg_a={},
        seg_b={},
    )


#: Every class of correction the rule distinguishes (FR-016).
_CORRECTIONS: tuple[str | None, ...] = (None, "", " ", "the corrected words")


class TestEffectiveTextEquivalence:
    """One rule, every form (FR-013, FR-016).

    The rule's output depends only on the correction's class (missing, empty, blank or
    text) and the corrected flag, so these 8 cases are complete: the Python function,
    the SQL twin over an aliased table and the mention side's helper must all agree on
    each.

    Mutation: drop ``is_not(None)`` from ``effective_text_sql``; a corrected segment with
    a missing correction then reads as NULL in SQL and the test goes red.
    """

    async def test_every_form_agrees_on_every_case(
        self, db_session: AsyncSession
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("en",))
        cases = list(itertools.product(_CORRECTIONS, (False, True)))
        ids: list[int] = []
        for n, (corrected, flag) in enumerate(cases):
            seg = await seed_segment(
                db_session, video, "en", float(n), n, text=f"original {n}"
            )
            await db_session.execute(
                update(TranscriptSegmentDB)
                .where(TranscriptSegmentDB.id == seg)
                .values(corrected_text=corrected, has_correction=flag)
            )
            ids.append(seg)
        await db_session.flush()

        seg_alias = aliased(TranscriptSegmentDB)
        rows = (
            await db_session.execute(
                select(
                    TranscriptSegmentDB,
                    effective_text_sql(
                        seg_alias.text,
                        seg_alias.corrected_text,
                        seg_alias.has_correction,
                    ),
                    _effective_segment_text(TranscriptSegmentDB),
                )
                .join(seg_alias, seg_alias.id == TranscriptSegmentDB.id)
                .where(TranscriptSegmentDB.id.in_(ids))
                .order_by(TranscriptSegmentDB.sequence_number)
                .execution_options(populate_existing=True)
            )
        ).all()

        assert len(rows) == 8
        for (corrected, flag), (seg, twin, mention_side) in zip(
            cases, rows, strict=True
        ):
            expected = segment_effective_text(seg.text, corrected, flag)
            assert expected == (
                corrected if flag and corrected is not None else seg.text
            ), (corrected, flag)
            assert twin == expected, (corrected, flag)
            assert mention_side == expected, (corrected, flag)
            # The planner-estimable ILIKE form agrees with the CASE form (search): it
            # matches the effective text, and not the side the rule didn't choose.
            other = seg.text if expected != seg.text else corrected
            probes = [expected] + ([other] if other else [])

            def ilike(probe: str) -> Any:
                return effective_text_ilike_sql(
                    TranscriptSegmentDB.text,
                    TranscriptSegmentDB.corrected_text,
                    TranscriptSegmentDB.has_correction,
                    f"%{escape_like_pattern(probe)}%",
                )

            got = (
                await db_session.execute(
                    select(*(ilike(probe) for probe in probes)).where(
                        TranscriptSegmentDB.id == seg.id
                    )
                )
            ).one()
            assert list(got) == [probe in expected for probe in probes], (
                corrected,
                flag,
            )


async def _stored(
    session: AsyncSession, video_id: str, language: str
) -> VideoTranscriptDB:
    return (
        await session.execute(
            select(VideoTranscriptDB)
            .where(
                VideoTranscriptDB.video_id == video_id,
                VideoTranscriptDB.language_code == language,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


class TestFinalizeTranscripts:
    """The one writer of a transcript's derived metadata (FR-005, FR-009, FR-012).

    Mutation: assign a field unconditionally; the clean transcript is then reported as
    changed and a test here goes red. The key filter in ``_full_texts`` is about cost,
    not correctness (only the locked rows are assigned), so no test here can see it;
    SC-007's measurement on a production copy does.
    """

    async def test_recomputes_flag_count_and_text_from_segments(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        key = world.key
        await set_text(db_session, world.seg_a, "first words")
        await set_text(db_session, world.seg_b, "second words")
        await mark_corrected(db_session, world.seg_b, "fixed words")
        other = await _region_world(db_session)  # untouched: must not leak

        result = await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [key]
        )

        stored = await _stored(db_session, *key)
        assert (stored.has_corrections, stored.correction_count) == (True, 1)
        assert stored.transcript_text == "first words fixed words"
        for field in MetadataField:
            assert result.keys_changed(field) == {key}
        untouched = await _stored(db_session, *other.key)
        assert untouched.transcript_text == "placeholder"

    async def test_writes_only_what_differs(self, db_session: AsyncSession) -> None:
        world = await _region_world(db_session)
        key = world.key
        await mark_corrected(db_session, world.seg_a, "fixed words")
        repo = TranscriptSegmentRepository()
        await repo.finalize_transcripts(db_session, [key])

        again = await repo.finalize_transcripts(db_session, [key])

        assert all(not again.keys_changed(field) for field in MetadataField)

    async def test_fields_and_corrected_at_are_respected(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        key = world.key
        await mark_corrected(db_session, world.seg_a, "fixed words")
        before = await _stored(db_session, *key)
        last = before.last_corrected_at

        result = await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [key], fields=frozenset({MetadataField.TRANSCRIPT_TEXT})
        )

        stored = await _stored(db_session, *key)
        assert (stored.has_corrections, stored.correction_count) == (False, 0)
        assert stored.transcript_text == "fixed words placeholder"
        assert MetadataField.CORRECTION_COUNT not in result.changed
        assert stored.last_corrected_at == last

        now = datetime.now(tz=UTC)
        await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [key], corrected_at=now
        )
        assert (await _stored(db_session, *key)).last_corrected_at == now

    async def test_a_transcript_with_no_segments_keeps_its_text(
        self, db_session: AsyncSession
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("es-MX",))

        result = await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [(video, "es-MX")]
        )

        assert (await _stored(db_session, video, "es-MX")).transcript_text == (
            "placeholder"
        )
        assert result.keys_changed(MetadataField.TRANSCRIPT_TEXT) == frozenset()

    async def test_a_never_corrected_transcript_keeps_its_download_text(
        self, db_session: AsyncSession
    ) -> None:
        """FR-010: only a transcript corrected now, or until this call, is rebuilt.

        Mutation: drop the ``in_text_scope`` condition; the download-time text is then
        rewritten and this goes red.
        """
        world = await _region_world(db_session)

        result = await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [world.key]
        )

        assert (await _stored(db_session, *world.key)).transcript_text == "placeholder"
        assert result.keys_changed(MetadataField.TRANSCRIPT_TEXT) == frozenset()

    async def test_a_just_reverted_transcript_is_rebuilt_to_its_originals(
        self, db_session: AsyncSession
    ) -> None:
        """Its stored flag is still true, so it is in scope one last time (FR-010)."""
        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "first words")
        await set_text(db_session, world.seg_b, "second words")
        stored = await _stored(db_session, *world.key)
        stored.has_corrections, stored.correction_count = True, 1
        stored.transcript_text = "first fixed second words"
        await db_session.flush()

        await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [world.key]
        )

        stored = await _stored(db_session, *world.key)
        assert (stored.has_corrections, stored.correction_count) == (False, 0)
        assert stored.transcript_text == "first words second words"

    async def test_many_keys_each_get_their_own_values(
        self, db_session: AsyncSession
    ) -> None:
        """Mutation: replace the correlated count with a global one; the keys' counts
        then agree and this goes red."""
        region = await _region_world(db_session)
        bare = await _region_world(db_session, language="en")
        await mark_corrected(db_session, region.seg_a, "one")
        await mark_corrected(db_session, bare.seg_a, "two")
        await mark_corrected(db_session, bare.seg_b, "three")

        await TranscriptSegmentRepository().finalize_transcripts(
            db_session, [region.key, bare.key]
        )

        r = await _stored(db_session, *region.key)
        b = await _stored(db_session, *bare.key)
        assert (r.correction_count, r.transcript_text) == (1, "one placeholder")
        assert (b.correction_count, b.transcript_text) == (2, "two three")

    async def test_a_key_with_no_transcript_is_refused(
        self, db_session: AsyncSession
    ) -> None:
        """A differently cased code is not the stored key: refused, never skipped.

        Mutation: drop the missing-key check; the call then finalizes the one real key
        and returns, and this goes red."""
        from chronovista.exceptions import RepositoryError

        world = await _region_world(db_session)
        wrong = (world.video_id, "es-mx")

        with pytest.raises(RepositoryError):
            await TranscriptSegmentRepository().finalize_transcripts(
                db_session, [world.key, wrong]
            )


def _spellings(code: str) -> list[str]:
    """Every upper/lower spelling of ``code``'s letters (16 for ``es-MX``)."""
    letters = [i for i, ch in enumerate(code) if ch.isalpha()]
    out = []
    for mask in range(2 ** len(letters)):
        chars = list(code.lower())
        for bit, i in enumerate(letters):
            if mask >> bit & 1:
                chars[i] = chars[i].upper()
        out.append("".join(chars))
    return out


class TestRegionCodedLookups:
    """FR-001: a single-transcript lookup folds both sides, and only case.

    Mutation: compare ``language_code == code.lower()`` in ``get`` (one side only, as
    before Feature 120); every spelling then misses the stored ``es-MX``.
    """

    async def test_every_case_spelling_finds_the_transcript(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        repo = VideoTranscriptRepository()
        spellings = _spellings("es-MX")
        assert len(spellings) == 16

        for spelling in spellings:
            found = await repo.get_by_composite_key(
                db_session, world.video_id, spelling
            )
            assert found is not None and found.language_code == "es-MX", spelling
            assert await repo.exists(db_session, (world.video_id, spelling)), spelling

    async def test_a_non_canonical_stored_code_is_found_by_its_canonical_spelling(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session, language="es-mx")
        found = await VideoTranscriptRepository().get_by_composite_key(
            db_session, world.video_id, "es-MX"
        )
        assert found is not None and found.language_code == "es-mx"

    async def test_only_case_is_folded(self, db_session: AsyncSession) -> None:
        world = await _region_world(db_session)
        repo = VideoTranscriptRepository()
        assert (
            await repo.get_by_composite_key(db_session, world.video_id, "es_MX") is None
        )
        assert await repo.get_by_composite_key(db_session, world.video_id, "es") is None

    async def test_two_codes_differing_only_in_case_fail_loudly(
        self, db_session: AsyncSession
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("en-US", "en-us"))
        with pytest.raises(MultipleResultsFound):
            await VideoTranscriptRepository().get_by_composite_key(
                db_session, video, "en-US"
            )


class TestLibraryWideLanguageFilters:
    """FR-001: a ``--language`` filter matches stored codes ignoring case.

    Mutation: compare the segment column exactly (as before Feature 120); ``es-mx``
    then finds nothing on ``es-MX`` and every test here goes red.
    """

    async def test_the_segment_filters_find_a_differently_cased_code(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "una palabra rara")
        repo = TranscriptSegmentRepository()
        videos = [world.video_id]

        found = await repo.find_by_text_pattern(
            db_session, pattern="rara", language="es-mx", video_ids=videos
        )
        assert [s.id for s in found] == [world.seg_a]
        assert (
            await repo.count_filtered(db_session, language="es-mx", video_ids=videos)
            == 2
        )
        in_scope = await repo.find_segments_in_scope(
            db_session, language="es-mx", video_ids=videos
        )
        assert {s.id for s in in_scope} == {world.seg_a, world.seg_b}
        candidates = await repo.find_candidate_video_ids_for_cross_segment(
            db_session, tokens=["rara"], language="es-mx"
        )
        assert world.video_id in candidates

    async def test_rebuild_text_and_the_scan_find_a_differently_cased_code(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await mark_corrected(db_session, world.seg_a, "fixed words")
        # The flag is set by hand: this tests the language filter only. Selecting by
        # segments rather than the flag is FR-010's own test.
        (await _stored(db_session, *world.key)).has_corrections = True
        await db_session.flush()

        rebuilt = await batch_service().rebuild_text(
            db_session, video_ids=[world.video_id], language="es-mx", dry_run=False
        )
        assert rebuilt == (1, 2)

        scan = EntityMentionScanService(session_factory=session_factory(db_session))
        assert await scan._fetch_transcripts_in_scope(
            db_session, [world.video_id], "es-mx"
        ) == [world.key]
        batch = await scan._fetch_segment_batch(
            db_session, [world.video_id], "es-mx", batch_size=10, after_id=0
        )
        assert len(batch) == 2


def _download(video_id: str, language: str) -> VideoTranscriptCreate:
    return VideoTranscriptCreate(
        video_id=video_id,
        language_code=language,
        transcript_text="nuevo texto",
        transcript_type=TranscriptType.MANUAL,
        download_reason=DownloadReason.USER_REQUEST,
    )


_RAW = {"snippets": [{"text": "nuevo texto", "start": 0.0, "duration": 2.0}]}


class TestRegionCodedRedownload:
    """Research R2a and the spec's T3 entry: a forced re-download of a region-coded
    transcript now takes the same path as a bare code's (owner decision, 2026-11-27).

    Before Feature 120 the lookup missed, the insert hit the primary key and nothing
    was written. Mutation: delete and insert the segments with ``obj_in``'s canonical
    code instead of the stored one; the non-canonical case then fails the foreign key.
    """

    async def test_an_uncorrected_transcript_is_updated_and_its_mentions_cascade(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        entity = await make_entity(db_session, "Quux Redownload")
        await seed_mention(
            db_session,
            entity_id=entity,
            video_id=world.video_id,
            language_code="es-MX",
            segment_id=world.seg_a,
            mention_text="placeholder",
            match_start=0,
            match_end=11,
        )
        entity_row = await db_session.get(NamedEntityDB, entity)
        assert entity_row is not None
        # The counter as the scan would have left it; seed_mention doesn't count.
        entity_row.mention_count, entity_row.video_count = 1, 1
        await db_session.flush()
        stored_counter = entity_row.mention_count

        await VideoTranscriptRepository().create_or_update(
            db_session, _download(world.video_id, "es-MX"), raw_transcript_data=_RAW
        )

        assert (await _stored(db_session, *world.key)).transcript_text == "nuevo texto"
        assert await _mentions(db_session, entity, world.video_id) == []
        refreshed = await db_session.get(NamedEntityDB, entity, populate_existing=True)
        # The cascade deletes the mention and recounts nothing (register T3): the
        # stored counter keeps its old value. Branch 3 (the counter producer map)
        # makes this recount, and this assertion should then become 0.
        assert refreshed is not None and refreshed.mention_count == stored_counter == 1

    async def test_a_corrected_transcript_is_refused_and_nothing_is_written(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await correction_service().apply_correction(
            db_session,
            video_id=world.video_id,
            language_code="es-MX",
            segment_id=world.seg_a,
            corrected_text="fixed words",
            correction_type=CorrectionType.SPELLING,
        )
        await db_session.flush()

        with pytest.raises(IntegrityError) as refused:
            async with db_session.begin_nested():
                await VideoTranscriptRepository().create_or_update(
                    db_session,
                    _download(world.video_id, "es-MX"),
                    raw_transcript_data=_RAW,
                )
        # The corrections' ON DELETE RESTRICT, not a duplicate primary key.
        assert "transcript_corrections" in str(refused.value)

    async def test_a_non_canonical_stored_code_is_rewritten_through_itself(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session, language="es-mx")

        await VideoTranscriptRepository().create_or_update(
            db_session, _download(world.video_id, "es-MX"), raw_transcript_data=_RAW
        )

        stored = await _stored(db_session, *world.key)
        assert stored.transcript_text == "nuevo texto"
        segments = (
            (
                await db_session.execute(
                    select(TranscriptSegmentDB.text).where(
                        TranscriptSegmentDB.video_id == world.video_id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert list(segments) == ["nuevo texto"]


def _transcripts_go_missing(
    real: Callable[..., Awaitable[object]],
) -> Callable[..., Awaitable[object]]:
    """``AsyncSession.get`` that finds no transcript row (and every other row as usual).

    The composite foreign key makes a missing transcript unreachable in real data, so
    the exact primary-key lookup is forced to miss.
    """

    async def get(
        self: AsyncSession, entity: object, *args: object, **kwargs: object
    ) -> object:
        if entity is VideoTranscriptDB:
            return None
        return await real(self, entity, *args, **kwargs)

    return get


class TestMissingTranscriptInABatch:
    """FR-003: a batch counts a missing transcript as a failure, never a skip.

    Mutation: make ``SegmentTranscriptMissingError`` subclass ``ValueError``; the batch then
    counts it as skipped and this goes red.
    """

    async def test_it_is_counted_failed_and_writes_nothing(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "una palabra rara")

        monkeypatch.setattr(
            AsyncSession, "get", _transcripts_go_missing(AsyncSession.get)
        )
        result = await batch_service().apply_to_segments(
            db_session,
            pattern="rara",
            replacement="buena",
            segment_ids=[world.seg_a],
            correction_type=CorrectionType.SPELLING,
            auto_rebuild=False,
        )

        assert (result.total_failed, result.total_skipped) == (1, 0)
        segment = await db_session.get(
            TranscriptSegmentDB, world.seg_a, populate_existing=True
        )
        assert segment is not None and segment.has_correction is False


class TestTranscriptCommandsFindRegionCodes:
    """FR-001: ``transcript segment | context | range --language`` find a region-coded
    transcript in any case, then query its segments by the stored code.

    Before Feature 120 they reported "not found" for every region-coded transcript.
    Mutation: pass the user's ``language`` to the segment query instead of the
    transcript's stored code; ``es-mx`` then finds no segment and this goes red.
    """

    @pytest.mark.parametrize(
        "args",
        [["segment", "0:11"], ["context", "0:11"], ["range", "0:09", "0:16"]],
        ids=["segment", "context", "range"],
    )
    async def test_a_differently_cased_language_finds_the_segments(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        args: list[str],
    ) -> None:
        from typer.testing import CliRunner

        from chronovista.cli import transcript_commands
        from chronovista.cli.main import app as cli_app
        from tests.factories.mention_world import FixedSessionDbManager

        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "palabra uno")
        await set_text(db_session, world.seg_b, "palabra dos")
        captured: list[Callable[[], Awaitable[int]]] = []
        monkeypatch.setattr(
            transcript_commands, "db_manager", FixedSessionDbManager(db_session)
        )
        monkeypatch.setattr(
            transcript_commands,
            "run_sync_operation",
            lambda fn, _name: captured.append(fn),
        )

        cli = CliRunner().invoke(
            cli_app,
            ["transcript", args[0], world.video_id, *args[1:], "--language", "es-mx"],
        )

        assert cli.exit_code == 0, cli.output
        [query] = captured
        capsys.readouterr()
        assert await query() == transcript_commands.EXIT_SUCCESS
        # "No segments found" also exits 0, so the segments must be in the output.
        assert "palabra" in capsys.readouterr().out

    async def _query(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        video_id: str,
        language: str,
    ) -> Callable[[], Awaitable[int]]:
        from typer.testing import CliRunner

        from chronovista.cli import transcript_commands
        from chronovista.cli.main import app as cli_app
        from tests.factories.mention_world import FixedSessionDbManager

        captured: list[Callable[[], Awaitable[int]]] = []
        monkeypatch.setattr(
            transcript_commands, "db_manager", FixedSessionDbManager(db_session)
        )
        monkeypatch.setattr(
            transcript_commands,
            "run_sync_operation",
            lambda fn, _name: captured.append(fn),
        )
        cli = CliRunner().invoke(
            cli_app, ["transcript", "segment", video_id, "0:11", "--language", language]
        )
        assert cli.exit_code == 0, cli.output
        [query] = captured
        return query

    async def test_no_matching_transcript_exits_with_the_no_transcript_code(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from chronovista.cli import transcript_commands

        world = await _region_world(db_session)
        query = await self._query(db_session, monkeypatch, world.video_id, "es_MX")

        assert await query() == transcript_commands.EXIT_NO_TRANSCRIPT
        assert "No transcript found" in capsys.readouterr().err

    async def test_a_case_conflict_is_named_and_refused(
        self,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Two stored codes that differ only in case: the lookup refuses to guess."""
        import typer

        from chronovista.cli import transcript_commands

        world = await _region_world(db_session)
        await seed_video_language(db_session, world.video_id, "es-mx")
        query = await self._query(db_session, monkeypatch, world.video_id, "ES-MX")

        with pytest.raises(typer.Exit) as exit_info:
            await query()
        assert exit_info.value.exit_code == transcript_commands.EXIT_NO_TRANSCRIPT
        assert "more than one transcript" in capsys.readouterr().err


class TestOtherLanguageFilters:
    """FR-001 for the remaining surfaces: ``corrections stats``, the correction history,
    and the entity-mention endpoints' ``language_code`` filters. Each answers a
    differently cased code exactly as the stored one.

    Mutation: compare the filtered column exactly; ``es-mx`` then finds nothing and
    the test goes red.
    """

    async def test_correction_stats_and_history(self, db_session: AsyncSession) -> None:
        from chronovista.repositories.transcript_correction_repository import (
            TranscriptCorrectionRepository,
        )

        world = await _region_world(db_session)
        await correction_service().apply_correction(
            db_session,
            video_id=world.video_id,
            language_code="es-MX",
            segment_id=world.seg_a,
            corrected_text="fixed words",
            correction_type=CorrectionType.SPELLING,
        )
        repo = TranscriptCorrectionRepository()

        history = await repo.get_by_segment(
            db_session, world.video_id, "es-mx", world.seg_a
        )
        assert len(history) == 1
        folded = await repo.get_stats(db_session, language="es-mx")
        exact = await repo.get_stats(db_session, language="es-MX")
        assert folded["total_corrections"] == exact["total_corrections"] >= 1

    async def test_entity_mention_filters(self, db_session: AsyncSession) -> None:
        world = await _region_world(db_session)
        entity = await make_entity(db_session, "Quux Filter")
        await set_text(db_session, world.seg_a, "Quux Filter said")
        await seed_mention(
            db_session,
            entity_id=entity,
            video_id=world.video_id,
            language_code="es-MX",
            segment_id=world.seg_a,
            mention_text="Quux Filter",
            match_start=0,
            match_end=11,
        )
        repo = EntityMentionRepository()

        for spelling in ("es-MX", "es-mx"):
            summary = await repo.get_video_entity_summary(
                db_session, world.video_id, spelling
            )
            assert str(entity) in {row["entity_id"] for row in summary}, spelling
            videos, total = await repo.get_entity_video_list(
                db_session, entity, language_code=spelling
            )
            assert total == 1 and videos[0]["video_id"] == world.video_id, spelling


class TestExactBelowTheLookup:
    """T2: below a lookup the stored code is compared exactly, so two transcripts whose
    codes differ only in case are each corrected without ambiguity.

    Mutation: look the segment's transcript up with the folding ``get`` in
    ``_checked_transcript``; it then raises ``MultipleResultsFound`` and this goes red.
    """

    async def test_a_correction_on_one_of_two_case_variants_succeeds(
        self, db_session: AsyncSession
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("en-US", "en-us"))
        segment = await seed_segment(db_session, video, "en-us", 10.0, 0)

        record = await correction_service().apply_correction(
            db_session,
            video_id=video,
            language_code="en-us",
            segment_id=segment,
            corrected_text="fixed words",
            correction_type=CorrectionType.SPELLING,
        )

        assert record.language_code == "en-us"


class TestRegionCodedPreference:
    """The same one-sided lookup on language preferences: a stored ``es-MX``
    preference (the model canonicalizes the region) is found by ``es-mx``.

    Mutation: compare ``language_code == code.lower()`` (as before); this goes red.
    """

    async def test_a_region_coded_preference_is_found(
        self, db_session: AsyncSession
    ) -> None:
        from chronovista.models.enums import LanguagePreferenceType
        from chronovista.models.user_language_preference import (
            UserLanguagePreferenceCreate,
        )
        from chronovista.repositories.user_language_preference_repository import (
            UserLanguagePreferenceRepository,
        )

        repo = UserLanguagePreferenceRepository()
        user = f"test_user_{uuid.uuid4().hex[:8]}"
        await repo.save_preferences(
            db_session,
            user,
            [
                UserLanguagePreferenceCreate(
                    user_id=user,
                    language_code="es-MX",
                    preference_type=LanguagePreferenceType.LEARNING,
                    priority=1,
                )
            ],
        )

        assert await repo.get_by_composite_key(db_session, user, "es-mx") is not None
        assert await repo.exists_by_composite_key(db_session, user, "es-mx")


async def _correct(
    session: AsyncSession, world: RegionWorld, segment: int, text: str
) -> None:
    await correction_service().apply_correction(
        session,
        video_id=world.video_id,
        language_code=world.language,
        segment_id=segment,
        corrected_text=text,
        correction_type=CorrectionType.SPELLING,
    )


async def _flag_and_count(
    session: AsyncSession, world: RegionWorld
) -> tuple[bool, int]:
    stored = await _stored(session, *world.key)
    return stored.has_corrections, stored.correction_count


class TestCountSemantics:
    """US2: the count is the number of segments corrected now (Feature 033 FR-014a).

    Mutation: restore the ``+1`` on every apply (the drift that left 346 counts wrong);
    re-correcting a segment then counts 2 and this goes red.
    """

    async def test_recorrecting_a_segment_keeps_the_count(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await _correct(db_session, world, world.seg_a, "first fix")
        await _correct(db_session, world, world.seg_a, "second fix")
        assert await _flag_and_count(db_session, world) == (True, 1)

    async def test_revert_to_prior_keeps_and_to_original_decrements(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await _correct(db_session, world, world.seg_a, "first fix")
        await _correct(db_session, world, world.seg_a, "second fix")
        await _correct(db_session, world, world.seg_b, "other fix")
        assert await _flag_and_count(db_session, world) == (True, 2)

        # Feature 033: a revert returns to the original only when the latest record is
        # version 1; otherwise it restores the text before the latest record.
        service = correction_service()
        await service.revert_correction(db_session, segment_id=world.seg_a)  # to prior
        assert await _flag_and_count(db_session, world) == (True, 2)
        await service.revert_correction(db_session, segment_id=world.seg_b)  # original
        assert await _flag_and_count(db_session, world) == (True, 1)

    async def test_the_last_revert_to_the_original_clears_the_flag(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await _correct(db_session, world, world.seg_a, "only fix")
        await correction_service().revert_correction(db_session, segment_id=world.seg_a)
        assert await _flag_and_count(db_session, world) == (False, 0)

    async def test_a_batch_across_two_transcripts(
        self, db_session: AsyncSession
    ) -> None:
        first = await _region_world(db_session)
        second = await _region_world(db_session, language="en")
        for world in (first, second):
            await set_text(db_session, world.seg_a, "una palabra rara")
            await set_text(db_session, world.seg_b, "otra palabra rara")

        await batch_service().apply_to_segments(
            db_session,
            pattern="rara",
            replacement="buena",
            segment_ids=[first.seg_a, first.seg_b, second.seg_a],
            correction_type=CorrectionType.SPELLING,
            auto_rebuild=False,
        )

        assert await _flag_and_count(db_session, first) == (True, 2)
        assert await _flag_and_count(db_session, second) == (True, 1)


@pytest.fixture
async def committed_sessions(
    db_session: AsyncSession,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Independent sessions on their own engine, for data that must be committed.

    ``db_session`` builds (and afterwards drops) the schema; this engine is disposed
    first, so the drop isn't blocked by its connections.
    """
    assert db_session.bind is not None
    url = db_session.bind.url  # the same database db_session builds and drops
    engine = create_async_engine(url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.mark.timeout(60)
class TestConcurrentCorrections:
    """FR-006a: concurrent corrections on one transcript never lose a recount.

    The finalizer locks the transcript row, as its own statement, before it counts.
    Mutation: remove ``with_for_update()``; B then counts from a snapshot without A's
    committed segment and overwrites A's count, and the first test goes red. Mutation:
    drop ``populate_existing``; B then keeps a stale count in its identity map, skips
    the write as "unchanged", and the second test goes red.
    """

    async def test_two_writers_both_count(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        async with committed_sessions() as setup:
            world = await _region_world(setup)
            await setup.commit()

        held = asyncio.Event()
        release = asyncio.Event()
        b_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()

        async def writer_a() -> None:
            async with committed_sessions() as a:
                await _correct_without_finalize(a, world, world.seg_a, "fix a")
                await TranscriptSegmentRepository().finalize_transcripts(
                    a, [world.key], corrected_at=datetime.now(tz=UTC)
                )
                held.set()
                await release.wait()
                await a.commit()

        async def writer_b() -> None:
            async with committed_sessions() as b:
                b_pid.set_result(await _backend_pid(b))
                await _correct(b, world, world.seg_b, "fix b")  # finalizes: blocks
                await b.commit()

        task_a = asyncio.create_task(writer_a())
        task_b: asyncio.Task[None] | None = None
        try:
            # A failing before it holds the lock must fail the test, not hang it.
            waiting_for_a = asyncio.ensure_future(held.wait())
            await asyncio.wait(
                {waiting_for_a, task_a},
                timeout=10,
                return_when=asyncio.FIRST_COMPLETED,
            )
            waiting_for_a.cancel()
            if task_a.done():
                task_a.result()  # re-raise A's error
            assert held.is_set(), "A never took the lock"

            task_b = asyncio.create_task(writer_b())
            pid = await asyncio.wait_for(asyncio.shield(b_pid), timeout=10)
            # B itself must be blocked by another backend (A's row lock), not
            # merely slow, and not some other session's wait.
            assert await _until_blocked(committed_sessions, pid), "B never waited"
            assert not task_b.done()
            release.set()
            await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=20)
        finally:
            release.set()
            for task in (task_a, task_b):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (task_a, task_b) if t is not None),
                return_exceptions=True,
            )

        async with committed_sessions() as check:
            stored = await _stored(check, *world.key)
            assert (stored.has_corrections, stored.correction_count) == (True, 2)
            assert stored.transcript_text == "fix a fix b"

    async def test_both_insert_before_either_finalizes(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """Each correction's insert takes the foreign-key ``KEY SHARE`` lock on the
        transcript row. A finalizer that locked ``FOR UPDATE`` would conflict with the
        other writer's ``KEY SHARE`` and deadlock; ``FOR NO KEY UPDATE`` does not.

        Mutation: lock ``with_for_update()`` (without ``key_share``); PostgreSQL then
        reports a deadlock and this goes red.
        """
        async with committed_sessions() as setup:
            world = await _region_world(setup)
            await setup.commit()

        async with committed_sessions() as a, committed_sessions() as b:
            await _correct_without_finalize(a, world, world.seg_a, "fix a")
            await _correct_without_finalize(b, world, world.seg_b, "fix b")
            repo = TranscriptSegmentRepository()

            async def finalize_and_commit(session: AsyncSession) -> None:
                await repo.finalize_transcripts(session, [world.key])
                await session.commit()

            first = asyncio.create_task(finalize_and_commit(a))
            # A head start for A's lock (FOR UPDATE would make A wait on B's insert).
            await _until_waiting_on_a_lock(committed_sessions, timeout=1.0)
            second = asyncio.create_task(finalize_and_commit(b))
            try:
                await asyncio.wait_for(asyncio.gather(first, second), timeout=20)
            finally:
                # A deadlock aborts one writer; never leave the other holding locks,
                # or the schema teardown waits on them forever.
                for task in (first, second):
                    task.cancel()
                await asyncio.gather(first, second, return_exceptions=True)
                await a.rollback()
                await b.rollback()

        async with committed_sessions() as check:
            stored = await _stored(check, *world.key)
            assert (stored.has_corrections, stored.correction_count) == (True, 2)
            assert stored.transcript_text == "fix a fix b"

    async def test_the_repair_waits_for_a_correction_and_recounts(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """FR-006a: a correction holds the transcript while the repair runs. The repair
        planned from the committed drift, then waits for the row and recomputes under
        the lock, so the correction's segment is counted. Mutation: drop
        ``with_for_update``; the repair then writes from a stale count and this goes
        red."""
        async with committed_sessions() as setup:
            world = await _region_world(setup)
            await mark_corrected(setup, world.seg_a, "fix a")  # flag and count drift
            await setup.commit()

        held = asyncio.Event()
        release = asyncio.Event()

        async def correction() -> None:
            async with committed_sessions() as c:
                await _correct_without_finalize(c, world, world.seg_b, "fix b")
                await TranscriptSegmentRepository().finalize_transcripts(
                    c, [world.key], corrected_at=datetime.now(tz=UTC)
                )
                held.set()
                await release.wait()
                await c.commit()

        task_c = asyncio.create_task(correction())
        task_r: asyncio.Task[Any] | None = None
        try:
            await asyncio.wait_for(held.wait(), timeout=10)
            async with committed_sessions() as r:
                pid = await _backend_pid(r)
                task_r = asyncio.create_task(
                    batch_service().repair_metadata(r, dry_run=False)
                )
                assert await _until_blocked(committed_sessions, pid), "never waited"
                release.set()
                report = await asyncio.wait_for(task_r, timeout=20)
                await asyncio.wait_for(task_c, timeout=20)
        finally:
            release.set()
            for task in (task_c, task_r):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (task_c, task_r) if t is not None), return_exceptions=True
            )

        assert report.completed
        async with committed_sessions() as check:
            stored = await _stored(check, *world.key)
            assert (stored.has_corrections, stored.correction_count) == (True, 2)
            assert stored.transcript_text == "fix a fix b"

    async def test_a_stale_identity_map_is_refreshed(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        async with committed_sessions() as setup:
            world = await _region_world(setup)
            await _correct(setup, world, world.seg_a, "fix a")
            await setup.commit()

        async with committed_sessions() as b:
            # Held, as a caller would: the identity map keeps objects only weakly,
            # so an unreferenced row would be rebuilt fresh and hide the staleness.
            cached = await _stored_plain(b, world)
            assert cached.correction_count == 1
            async with committed_sessions() as a:
                await correction_service().revert_correction(a, segment_id=world.seg_a)
                await a.commit()  # stored count is now 0
            # Only the finalizer may refresh B's cached row: no other code runs here.
            await mark_corrected(b, world.seg_b, "fix b")  # recount: 1, cached: 1
            await TranscriptSegmentRepository().finalize_transcripts(b, [world.key])
            await b.commit()
            assert cached.correction_count == 1  # refreshed, then rewritten

        async with committed_sessions() as check:
            assert (await _stored(check, *world.key)).correction_count == 1


async def _until_waiting_on_a_lock(
    factory: async_sessionmaker[AsyncSession], timeout: float = 5.0
) -> bool:
    """Whether some backend of this database waits on a lock within ``timeout``.

    Polls ``pg_stat_activity`` rather than sleeping, so a writer that is merely slow
    cannot pass for one that is blocked.
    """
    from sqlalchemy import text

    deadline = asyncio.get_running_loop().time() + timeout
    async with factory() as probe:
        while asyncio.get_running_loop().time() < deadline:
            waiting = (
                await probe.execute(
                    text(
                        "select count(*) from pg_stat_activity "
                        "where datname = current_database() "
                        "and wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
            await probe.rollback()
            if waiting:
                return True
            await asyncio.sleep(0.05)
    return False


async def _backend_pid(session: AsyncSession) -> int:
    from sqlalchemy import text

    pid: int = (await session.execute(text("select pg_backend_pid()"))).scalar_one()
    return pid


async def _until_blocked(
    factory: async_sessionmaker[AsyncSession], pid: int, timeout: float = 5.0
) -> bool:
    """Whether backend ``pid`` is blocked by another backend within ``timeout``.

    ``pg_blocking_pids`` names the backends holding the lock it waits for, so only
    that writer's wait counts.
    """
    from sqlalchemy import text

    deadline = asyncio.get_running_loop().time() + timeout
    async with factory() as probe:
        while asyncio.get_running_loop().time() < deadline:
            blockers = (
                await probe.execute(
                    text("select cardinality(pg_blocking_pids(:pid))"), {"pid": pid}
                )
            ).scalar_one()
            await probe.rollback()
            if blockers:
                return True
            await asyncio.sleep(0.05)
    return False


async def _correct_without_finalize(
    session: AsyncSession, world: RegionWorld, segment: int, text: str
) -> None:
    await correction_service().apply_correction(
        session,
        video_id=world.video_id,
        language_code=world.language,
        segment_id=segment,
        corrected_text=text,
        correction_type=CorrectionType.SPELLING,
        finalize=False,
    )


async def _stored_plain(session: AsyncSession, world: RegionWorld) -> VideoTranscriptDB:
    """Load the transcript into the session's identity map, without refreshing it."""
    found = await session.get(VideoTranscriptDB, world.key)
    assert found is not None
    return found


async def _two_words(session: AsyncSession, world: RegionWorld) -> None:
    await set_text(session, world.seg_a, "una palabra rara")
    await set_text(session, world.seg_b, "otra palabra rara")


class TestBatchPathsKeepMetadata:
    """FR-005 / FR-009 on every batch path: find-and-replace, both batch reverts and
    the cross-segment apply each leave the flag, the count and the full text equal to
    the segments (Phase 4 review, finding 3).

    Mutation: make the chunk loop's ``finalize_transcripts`` a no-op; the
    find-and-replace and revert tests then go red. Mutation: the same in the
    cross-segment helper; the cross-segment test goes red.
    """

    async def test_find_and_replace_across_two_transcripts(
        self, db_session: AsyncSession
    ) -> None:
        first = await _region_world(db_session)
        second = await _region_world(db_session, language="en")
        for world in (first, second):
            await _two_words(db_session, world)

        await batch_service().find_and_replace(
            db_session,
            pattern="rara",
            replacement="buena",
            video_ids=[first.video_id, second.video_id],
        )

        for world in (first, second):
            stored = await _stored(db_session, *world.key)
            assert (stored.has_corrections, stored.correction_count) == (True, 2)
            assert stored.transcript_text == "una palabra buena otra palabra buena"

    @pytest.mark.parametrize("mode", ["pattern", "batch_id"])
    async def test_a_batch_revert_restores_the_metadata(
        self, db_session: AsyncSession, mode: str
    ) -> None:
        world = await _region_world(db_session)
        await _two_words(db_session, world)
        batch_id = uuid.UUID(int=uuid.uuid4().int)
        await batch_service().apply_to_segments(
            db_session,
            pattern="rara",
            replacement="buena",
            segment_ids=[world.seg_a, world.seg_b],
            correction_type=CorrectionType.SPELLING,
            batch_id=batch_id,
        )

        if mode == "pattern":
            await batch_service().batch_revert(
                db_session, pattern="buena", video_ids=[world.video_id]
            )
        else:
            await batch_service().batch_revert(db_session, batch_id=batch_id)

        stored = await _stored(db_session, *world.key)
        assert (stored.has_corrections, stored.correction_count) == (False, 0)
        assert stored.transcript_text == "una palabra rara otra palabra rara"

    async def test_a_cross_segment_correction_that_empties_segment_b(
        self, db_session: AsyncSession
    ) -> None:
        """US3 scenario 5: both segments count, B reads blank, the words appear once.
        It also covers ``rebuild_triggered`` when only the cross step changed text."""
        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "we saw Zeda")
        await set_text(db_session, world.seg_b, "Quuks")

        result = await batch_service().apply_to_segments(
            db_session,
            pattern="Zeda Quuks",
            replacement="Zq",
            segment_ids=[world.seg_a],
            correction_type=CorrectionType.SPELLING,
            cross_segment=True,
        )

        stored = await _stored(db_session, *world.key)
        assert (stored.has_corrections, stored.correction_count) == (True, 2)
        assert stored.transcript_text == "we saw Zq  "  # B is " ", joined by " "
        assert result.rebuild_triggered is True

    async def test_rebuild_triggered_is_false_when_nothing_changed(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await _two_words(db_session, world)

        result = await batch_service().apply_to_segments(
            db_session,
            pattern="ausente",
            replacement="nada",
            segment_ids=[world.seg_a],
            correction_type=CorrectionType.SPELLING,
        )

        assert (result.total_applied, result.rebuild_triggered) == (0, False)

    async def test_a_failure_after_the_write_rolls_back_only_that_segment(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The savepoint: the first segment's correction is written, then fails; the
        second commits, and the metadata counts only it.

        Mutation: drop the ``begin_nested()``; the failed segment's write then commits
        with the second, and the count is 2.
        """
        from chronovista.services.transcript_correction_service import (
            TranscriptCorrectionService,
        )

        world = await _region_world(db_session)
        await _two_words(db_session, world)
        real = TranscriptCorrectionService._rebase_segment_mentions

        async def fail_first(
            self: TranscriptCorrectionService, session: AsyncSession, **kwargs: Any
        ) -> None:
            if kwargs["segment_id"] == world.seg_a:
                raise RuntimeError("fails after the segment was written")
            await real(self, session, **kwargs)

        monkeypatch.setattr(
            TranscriptCorrectionService, "_rebase_segment_mentions", fail_first
        )
        result = await batch_service().apply_to_segments(
            db_session,
            pattern="rara",
            replacement="buena",
            segment_ids=[world.seg_a, world.seg_b],
            correction_type=CorrectionType.SPELLING,
        )

        assert (result.total_applied, result.total_failed) == (1, 1)
        stored = await _stored(db_session, *world.key)
        assert (stored.has_corrections, stored.correction_count) == (True, 1)
        assert stored.transcript_text == "una palabra rara otra palabra buena"


async def _assert_t7(session: AsyncSession, world: RegionWorld) -> str:
    """The stored full text is the one rule's text for this transcript (T7)."""
    stored = await _stored(session, *world.key)
    [(text, _segments)] = (
        await TranscriptSegmentRepository().rebuilt_full_texts(session, [world.key])
    ).values()
    assert stored.transcript_text == text
    return text


async def seed_video_language(
    session: AsyncSession, video_id: str, language: str
) -> None:
    """Add one more uncorrected transcript to an existing video (as ``seed_video``)."""
    session.add(
        VideoTranscriptDB(
            video_id=video_id,
            language_code=language,
            transcript_text="placeholder",
            transcript_type="manual",
            download_reason="user_request",
            is_cc=False,
            is_auto_synced=False,
            track_kind="standard",
            source="youtube_transcript_api",
            has_corrections=False,
            correction_count=0,
        )
    )
    await session.flush()


class TestFullTextEveryPath:
    """T040 (FR-009, SC-004): after each path in FR-004a the stored full text is the
    one rule's text. The batch paths are in ``TestBatchPathsKeepMetadata``.

    Mutation: drop the text field from ``apply_correction``'s finalize; the stored
    text then stays the download-time placeholder and these go red.
    """

    async def test_single_apply_and_both_reverts(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await _correct(db_session, world, world.seg_a, "first fix")
        assert await _assert_t7(db_session, world) == "first fix placeholder"
        await _correct(db_session, world, world.seg_a, "second fix")
        await correction_service().revert_correction(db_session, segment_id=world.seg_a)
        assert await _assert_t7(db_session, world) == "first fix placeholder"

    async def test_the_last_revert_leaves_the_original_text(
        self, db_session: AsyncSession
    ) -> None:
        """FR-010: rebuilt once from the originals, then out of T7's scope."""
        world = await _region_world(db_session)
        await _correct(db_session, world, world.seg_a, "only fix")
        await correction_service().revert_correction(db_session, segment_id=world.seg_a)
        stored = await _stored(db_session, *world.key)
        assert stored.transcript_text == "placeholder placeholder"
        assert stored.has_corrections is False

    async def test_the_whitespace_backfill(
        self, committed_sessions: async_sessionmaker[AsyncSession]
    ) -> None:
        """FR-004a: the backfill rewrites segment ``text``; a corrected transcript's
        full text follows it in the same transaction."""
        from chronovista.services.transcript_whitespace_service import (
            TranscriptWhitespaceBackfillService,
        )

        async with committed_sessions() as setup:
            world = await _region_world(setup)
            await set_text(setup, world.seg_b, "  spaced\n  out  ")
            await _correct(setup, world, world.seg_a, "fixed words")
            # The same video's uncorrected transcript: its text must stay (FR-010).
            await seed_video_language(setup, world.video_id, "en")
            other = await seed_segment(setup, world.video_id, "en", 1.0, 0)
            await set_text(setup, other, "  raw\n  text  ")
            await setup.commit()

        scan = AsyncMock()
        scan.scan.return_value = SimpleNamespace(mentions_found=0)
        await TranscriptWhitespaceBackfillService(
            committed_sessions, scan_service=scan
        ).run(apply=True, video_id=world.video_id)

        async with committed_sessions() as check:
            text = await _assert_t7(check, world)
            assert text == "fixed words spaced out"
            untouched = await _stored(check, world.video_id, "en")
            assert untouched.transcript_text == "placeholder"  # download-time text


class TestRebuildTextSelection:
    """T042 (FR-010, FR-020a): ``rebuild_text`` selects by segments or flag, never by
    the flag alone, and rebuilds a flagged transcript with no corrected segment to its
    originals. Mutation: select by the stored flag alone (as before); the first test
    goes red."""

    async def test_a_corrected_transcript_with_a_wrong_false_flag(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await mark_corrected(db_session, world.seg_a, "fixed words")

        rebuilt = await batch_service().rebuild_text(
            db_session, video_ids=[world.video_id], dry_run=False
        )

        assert rebuilt == (1, 2)
        assert await _assert_t7(db_session, world) == "fixed words placeholder"

    async def test_a_flagged_transcript_with_no_corrected_segment(
        self, db_session: AsyncSession
    ) -> None:
        world = await _region_world(db_session)
        await set_text(db_session, world.seg_a, "original words")
        stored = await _stored(db_session, *world.key)
        stored.has_corrections, stored.transcript_text = True, "stale corrected text"
        await db_session.flush()

        previews = await batch_service().rebuild_text(
            db_session, video_ids=[world.video_id], dry_run=True
        )
        assert isinstance(previews, list) and previews[0]["new_length"] == len(
            "original words placeholder"
        )
        await batch_service().rebuild_text(
            db_session, video_ids=[world.video_id], dry_run=False
        )
        assert (await _stored(db_session, *world.key)).transcript_text == (
            "original words placeholder"
        )


class TestBatchRebuildCount:
    """T043 (SC-007a): a batch rebuilds each transcript at most once per chunk.
    Mutation: finalize per item instead of per chunk; the count then reaches 250."""

    async def test_250_segments_in_chunks_of_100(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("es-MX",))
        for n in range(250):
            await seed_segment(
                db_session, video, "es-MX", float(n), n, text=f"palabra rara {n}"
            )
        calls: list[set[tuple[str, str]]] = []
        real = TranscriptSegmentRepository.finalize_transcripts

        async def counting(
            self: TranscriptSegmentRepository,
            session: AsyncSession,
            keys: Any,
            **kwargs: Any,
        ) -> Any:
            keys = set(keys)
            if MetadataField.TRANSCRIPT_TEXT in kwargs.get(
                "fields", frozenset(MetadataField)
            ):
                calls.append(keys)
            return await real(self, session, keys, **kwargs)

        monkeypatch.setattr(
            TranscriptSegmentRepository, "finalize_transcripts", counting
        )
        await batch_service().find_and_replace(
            db_session,
            pattern="rara",
            replacement="buena",
            video_ids=[video],
            batch_size=100,
        )

        # Exactly one text rebuild per committed chunk: ceil(250 / 100) = 3. Fewer
        # would mean a commit left unfinalized; more, a rebuild per item.
        assert sum((video, "es-MX") in keys for keys in calls) == 3
        stored = await _stored(db_session, video, "es-MX")
        assert stored.correction_count == 250


_SPELLINGS = ("es-MX", "es-mx", "ES-MX")


class TestRegionCodedMatrix:
    """T048 / SC-002: every cell of the region-coded matrix leaves the flag, the count
    and the full text equal to the segments.

    Paths that take a requested code run with each spelling; the batch paths take the
    segments' own (stored) codes. One transcript is stored in non-canonical form.
    """

    @pytest.mark.parametrize("stored", ["es-MX", "es-mx"], ids=["canonical", "lower"])
    @pytest.mark.parametrize("spelling", _SPELLINGS)
    @pytest.mark.parametrize("path", ["apply", "revert-to-prior", "revert-to-original"])
    async def test_requested_code_paths(
        self, db_session: AsyncSession, path: str, spelling: str, stored: str
    ) -> None:
        world = await _region_world(db_session, language=stored)
        service = correction_service()

        async def apply(text: str) -> None:
            await service.apply_correction(
                db_session,
                video_id=world.video_id,
                language_code=spelling,
                segment_id=world.seg_a,
                corrected_text=text,
                correction_type=CorrectionType.SPELLING,
            )

        await apply("first fix")
        if path == "revert-to-prior":
            await apply("second fix")
        if path != "apply":
            await service.revert_correction(
                db_session,
                segment_id=world.seg_a,
                video_id=world.video_id,
                language_code=spelling,
            )

        expected = {"apply": 1, "revert-to-prior": 1, "revert-to-original": 0}[path]
        row = await _stored(db_session, *world.key)
        assert (row.has_corrections, row.correction_count) == (expected > 0, expected)
        assert row.last_corrected_at is not None  # every path is a correction event
        assert (
            row.transcript_text
            == (
                await TranscriptSegmentRepository().rebuilt_full_texts(
                    db_session, [world.key]
                )
            )[world.key][0]
        )

    @pytest.mark.parametrize("stored", ["es-MX", "es-mx"], ids=["canonical", "lower"])
    @pytest.mark.parametrize("path", ["batch-apply", "batch-revert", "cross-segment"])
    async def test_batch_paths(
        self, db_session: AsyncSession, path: str, stored: str
    ) -> None:
        world = await _region_world(db_session, language=stored)
        if path == "cross-segment":
            await set_text(db_session, world.seg_a, "we saw Zeda")
            await set_text(db_session, world.seg_b, "Quuks")
            pattern, replacement, ids = "Zeda Quuks", "Zeta Quux", [world.seg_a]
        else:
            await _two_words(db_session, world)
            pattern, replacement, ids = "rara", "buena", [world.seg_a, world.seg_b]
        await batch_service().apply_to_segments(
            db_session,
            pattern=pattern,
            replacement=replacement,
            segment_ids=ids,
            correction_type=CorrectionType.SPELLING,
            cross_segment=path == "cross-segment",
        )
        if path == "batch-revert":
            await batch_service().batch_revert(
                db_session, pattern="buena", video_ids=[world.video_id]
            )

        expected = 0 if path == "batch-revert" else 2
        row = await _stored(db_session, *world.key)
        assert (row.has_corrections, row.correction_count) == (expected > 0, expected)
        assert row.last_corrected_at is not None
        assert row.transcript_text == await _assert_t7(db_session, world)


_EARLIER = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


async def _drifted(
    session: AsyncSession,
    *,
    corrected: bool,
    flag: bool,
    count: int,
    text: str | None = None,
) -> RegionWorld:
    """A transcript whose stored metadata is set by hand, to drift as asked.

    ``corrected`` makes segment a corrected to "fixed"; ``text=None`` stores the one
    rule's text, so the full text does not drift.
    """
    world = await _region_world(session)
    if corrected:
        await mark_corrected(session, world.seg_a, "fixed")
    rule = "fixed placeholder" if corrected else "placeholder placeholder"
    await session.execute(
        update(VideoTranscriptDB)
        .where(
            VideoTranscriptDB.video_id == world.video_id,
            VideoTranscriptDB.language_code == world.language,
        )
        .values(
            has_corrections=flag,
            correction_count=count,
            transcript_text=rule if text is None else text,
            last_corrected_at=_EARLIER,
        )
    )
    await session.flush()
    return world


class _Library(BaseModel):
    flag_only: RegionWorld
    count_only: RegionWorld
    text_only: RegionWorld
    all_three: RegionWorld
    count_no_segment: RegionWorld
    flag_clearing: RegionWorld
    clean: RegionWorld

    def worlds(self) -> list[RegionWorld]:
        return [getattr(self, name) for name in type(self).model_fields]


async def _library(session: AsyncSession) -> _Library:
    return _Library(
        flag_only=await _drifted(session, corrected=True, flag=False, count=1),
        count_only=await _drifted(session, corrected=True, flag=True, count=5),
        text_only=await _drifted(
            session, corrected=True, flag=True, count=1, text="stale"
        ),
        all_three=await _drifted(
            session, corrected=True, flag=False, count=0, text="stale"
        ),
        # R7: a count drift with no corrected segment; its text is download-time text.
        count_no_segment=await _drifted(
            session, corrected=False, flag=False, count=3, text="download text"
        ),
        # Phase 5 review 2b: the flag is the only thing marking this text as stale.
        flag_clearing=await _drifted(
            session, corrected=False, flag=True, count=0, text="reverted words"
        ),
        clean=await _drifted(session, corrected=True, flag=True, count=1),
    )


class TestRepairMetadata:
    """T049 (US5, FR-017–FR-021, D2, D3): the repair fixes exactly the audited drift.

    Mutations, each red: drop the 2b keys, or finalize flag and count before the text
    (``flag_clearing`` then keeps its stale text); pass a ``corrected_at`` (FR-008).
    R7 (``count_no_segment`` keeps its text) holds through the finalizer's own scope
    rule, so writing the text for every key does not break it. That the report counts
    writes rather than the plan is pinned in the unit tests.
    """

    @pytest.mark.parametrize("chunk", [500, 2], ids=["one-chunk", "chunks-of-2"])
    async def test_dry_run_then_real_run_then_nothing(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, chunk: int
    ) -> None:
        from chronovista.services import batch_correction_service

        monkeypatch.setattr(batch_correction_service, "REPAIR_CHUNK_SIZE", chunk)
        library = await _library(db_session)
        service = batch_service()

        dry = await service.repair_metadata(db_session, dry_run=True)
        assert (dry.examined, dry.flag, dry.count, dry.full_text) == (6, 3, 3, 3)
        for world in library.worlds():  # the dry run writes nothing
            row = await _stored(db_session, *world.key)
            assert row.last_corrected_at == _EARLIER
        assert (await _stored(db_session, *library.all_three.key)).transcript_text == (
            "stale"
        )

        real = await service.repair_metadata(db_session, dry_run=False)
        # D2: what the dry run planned is what the real run wrote, field by field.
        assert real.model_dump(exclude={"dry_run", "written"}) == dry.model_dump(
            exclude={"dry_run", "written"}
        )
        assert real.completed and real.written == 6

        drift = await TranscriptSegmentRepository().metadata_drift(db_session)
        keys = {world.key for world in library.worlds()}
        assert not drift.union & keys  # T1 and T7 hold afterwards

        expected = {
            "flag_only": (True, 1, "fixed placeholder"),
            "count_only": (True, 1, "fixed placeholder"),
            "text_only": (True, 1, "fixed placeholder"),
            "all_three": (True, 1, "fixed placeholder"),
            "count_no_segment": (False, 0, "download text"),  # R7: text kept
            "flag_clearing": (False, 0, "placeholder placeholder"),  # 2b: rebuilt
            "clean": (True, 1, "fixed placeholder"),
        }
        for name, (flag, count, text) in expected.items():
            row = await _stored(db_session, *getattr(library, name).key)
            assert (row.has_corrections, row.correction_count, row.transcript_text) == (
                flag,
                count,
                text,
            ), name
            assert row.last_corrected_at == _EARLIER, name  # FR-008

        # D3: a second run changes nothing.
        again = await service.repair_metadata(db_session, dry_run=False)
        assert (again.examined, again.flag, again.count, again.full_text) == (
            0,
            0,
            0,
            0,
        )

        # FR-020b: the report holds counts only.
        dumped = real.model_dump_json() + dry.model_dump_json()
        assert not any(world.video_id in dumped for world in library.worlds())

    async def test_partial_failure_leaves_committed_chunks_correct(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T050 (FR-021a): a failing chunk rolls back alone, text included; the report
        counts what was committed before it, and a re-run finishes. Mutations: carry
        on after the failure (``completed`` stays true); commit before the failing
        call's writes are undone (chunk 2's text is then rebuilt). Each goes red."""
        from sqlalchemy.exc import SQLAlchemyError

        from chronovista.services import batch_correction_service

        monkeypatch.setattr(batch_correction_service, "REPAIR_CHUNK_SIZE", 2)
        worlds = sorted(
            [
                await _drifted(
                    db_session, corrected=True, flag=False, count=0, text="stale"
                )
                for _ in range(4)
            ],
            key=lambda w: w.key,
        )
        real = TranscriptSegmentRepository.finalize_transcripts
        calls = itertools.count()

        async def failing(self: TranscriptSegmentRepository, *a: Any, **k: Any) -> Any:
            result = await real(self, *a, **k)
            if next(calls) == 1:  # chunk 2, after its writes are flushed
                raise SQLAlchemyError("injected")
            return result

        monkeypatch.setattr(
            TranscriptSegmentRepository, "finalize_transcripts", failing
        )
        report = await batch_service().repair_metadata(db_session, dry_run=False)

        assert not report.completed
        assert (report.flag, report.count, report.full_text, report.written) == (
            2,
            2,
            2,
            2,
        )
        for world, fixed in zip(worlds, [True, True, False, False], strict=True):
            row = await _stored(db_session, *world.key)
            assert (row.has_corrections, row.correction_count, row.transcript_text) == (
                (True, 1, "fixed placeholder") if fixed else (False, 0, "stale")
            )

        monkeypatch.setattr(TranscriptSegmentRepository, "finalize_transcripts", real)
        rerun = await batch_service().repair_metadata(db_session, dry_run=False)
        assert rerun.completed and rerun.written == 2


class TestScanReadsAnEmptyCorrection:
    """Phase 7 (M4, M1, C2): the scan no longer skips a segment corrected to empty.
    Rescanning it finds nothing there, so ``scan --full`` deletes the stale rule match
    and recounts. Mutation: restore the exclusion of empty corrections; the stale
    mention then survives and this goes red."""

    async def test_a_full_rescan_drops_the_stale_match(
        self, db_session: AsyncSession
    ) -> None:
        a, video, seg, _ = await seed_segments(db_session, f"we saw {A_NAME} here")
        await scan(db_session, video, [a], full=True)
        assert [m.detection_method for m in await _mentions(db_session, a, video)] == [
            "rule_match"
        ]

        await mark_corrected(db_session, seg, "")
        await scan(db_session, video, [a], full=True)

        assert await _mentions(db_session, a, video) == []
        entity = await db_session.get(NamedEntityDB, a, populate_existing=True)
        assert entity is not None and entity.mention_count == 0


class TestFullTextOrder:
    """FR-011: the full text joins segments in ``sequence_number`` order, which is total,
    not in ``start_time`` order, which can disagree or tie (26 production pairs share a
    start time). The oracle is a literal, not the builder under test. Mutation: order
    ``_full_texts`` by ``start_time``; this goes red."""

    async def test_sequence_order_wins_over_start_time(
        self, db_session: AsyncSession
    ) -> None:
        video = new_video_id()
        await seed_video(db_session, video, ("es-MX",))
        # (start_time, sequence_number, text): start times disagree with the
        # sequence at 0/1 and tie at 2/3.
        for start, sequence, text in (
            (14.0, 0, "uno"),
            (10.0, 1, "dos"),
            (20.0, 3, "cuatro"),
            (20.0, 2, "tres"),
        ):
            segment = await seed_segment(db_session, video, "es-MX", start, sequence)
            await set_text(db_session, segment, text)
            if sequence == 0:
                await mark_corrected(db_session, segment, "UNO")

        repo = TranscriptSegmentRepository()
        await repo.finalize_transcripts(db_session, [(video, "es-MX")])

        stored = await _stored(db_session, video, "es-MX")
        assert stored.transcript_text == "UNO dos tres cuatro"
        assert f"{video}/es-MX" not in await repo.stale_full_texts(db_session)
