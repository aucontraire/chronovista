"""Mentions of a name the speaker stumbled over (Feature 122, #405).

A stumbled mention records which form matched (its detection method and alias) and
how it was spoken (``gap_kinds``). It counts when its kinds are admitted
(``ADMITTED_GAP_KINDS``); a stumble of a non-admitted kind is never emitted, so the
clean name inside it is found and counts instead (C2).

These tests drive the real entry points (scan, correction, repair, alias deletion)
against a real database and read the results through the surfaces that count. Names
are synthetic (``tests.factories.mention_world``).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import EntityAlias as EntityAliasDB
from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import EntityPairProximity as EntityPairProximityDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import Video as VideoDB
from chronovista.models.entity_mention import EntityMentionCreate
from chronovista.models.enums import GapKind
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.repositories.entity_video_exclusion_repository import (
    EntityVideoExclusionRepository,
)
from chronovista.services.entity_mention_scan_service import EntityMentionScanService
from chronovista.services.mention_audit_service import (
    MentionAuditSnapshot,
    compare,
    take_snapshot,
)
from tests.factories.mention_world import (
    A_FILLER,
    A_FIRST,
    A_LAST,
    A_NAME,
    A_REPEAT,
    GARBLE,
    World,
    add_alias,
    add_asr_form,
    admit,
    alias_occurrences,
    correct,
    curation_service,
    invoke_cli,
    make_entity,
    mentions,
    new_video_id,
    scan,
    scope_state,
    seed_segments,
    seed_world,
    session_factory,
    set_text,
    settle,
    stored_mention_count,
)
from tests.factories.proximity_seed import canonical, seed_segment, seed_video

pytestmark = pytest.mark.asyncio

GARBLED_LAST = GARBLE.split(" ")[1]
MIDDLE = "Bel"

_repo = EntityMentionRepository()


class TestNothingAdmitted:
    """FR-014a: a release with no admitted kinds lowers no count and counts no stumble."""

    async def test_a_scan_records_the_clean_name_inside_a_repeat_and_no_filler_stumble(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch)
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"we met {A_REPEAT} and then {A_FILLER} again",
        )

        await scan(db_session, world.video_id, [world.a], full=True)

        rows = await mentions(db_session, world.a, world.seg_a["en"])
        assert [(row.mention_text, row.gap_kinds) for row in rows] == [(A_NAME, None)]
        assert await stored_mention_count(db_session, world.a) == 1


async def _surfaces(session: AsyncSession, world: World) -> dict[str, bool]:
    """Whether A shows in the video on each surface that counts (register C1, P2)."""
    videos, _total = await _repo.get_entity_video_list(session, world.a)
    starts = await _repo.pair_mention_starts(
        session, entity_a=world.a, entity_b=world.b
    )
    a_id, b_id = canonical(world.a, world.b)
    records = (
        await session.execute(
            select(EntityPairProximityDB.id).where(
                EntityPairProximityDB.entity_a_id == a_id,
                EntityPairProximityDB.entity_b_id == b_id,
            )
        )
    ).all()
    return {
        "video list": any(v["video_id"] == world.video_id for v in videos),
        "counters": await stored_mention_count(session, world.a) > 0,
        "evidence": any(entity_id == world.a for entity_id, *_ in starts),
        "proximity": bool(records),
    }


class TestEverySurfaceCounts:
    """FR-006 (C1, P2): an admitted stumble counts everywhere; a revoked one nowhere."""

    async def test_an_admitted_stumble_counts_and_a_revoked_one_stops(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text=f"so {A_FILLER} said"
        )
        await scan(db_session, world.video_id, [world.a], full=True)
        [row] = await mentions(db_session, world.a, world.seg_a["en"])
        assert (row.mention_text, row.gap_kinds) == (A_FILLER, ["filler"])
        await settle(db_session, monkeypatch, world)

        assert await _surfaces(db_session, world) == dict.fromkeys(
            ("video list", "counters", "evidence", "proximity"), True
        )

        # Revoke the kind (a release): the stored row stops counting everywhere.
        admit(monkeypatch)
        await _repo.update_entity_counters(db_session, [world.a])
        await settle(db_session, monkeypatch, world)

        assert await _surfaces(db_session, world) == dict.fromkeys(
            ("video list", "counters", "evidence", "proximity"), False
        )


class TestScanAndDatabaseAgree:
    """FR-006: the scan's own counting decision equals the database rule, row by row."""

    async def test_text_match_counts_equals_the_stored_counter_rule(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        # A three-word alias lets one row carry two kinds: a filler and a repeat. With
        # only fillers admitted it must not count, which only "every kind admitted"
        # (`<@`) gets right; "any kind admitted" (`&&`) would count it.
        mixed = f"{A_FIRST} uh {MIDDLE} {MIDDLE} {A_LAST}"
        text = (
            f"{A_NAME}, then {GARBLE}, then {A_FILLER}, then {A_REPEAT}, "
            f"then {A_FIRST} uh {GARBLED_LAST}, then {A_FIRST} {A_FIRST} {GARBLED_LAST}, "
            f"then {mixed}"
        )
        world = await seed_world(db_session, a_mentioned=False, a_segment_text=text)
        await add_asr_form(db_session, world.a, GARBLE)
        alias_id = await add_alias(db_session, world.a, f"{A_FIRST} {MIDDLE} {A_LAST}")
        found = await EntityMentionScanService().detect_in_text(
            db_session,
            text=text,
            language_code="en",
            entity_ids=[world.a],
            admit_all=True,
        )
        await _repo.bulk_create_with_conflict_skip(
            db_session,
            [
                EntityMentionCreate(
                    entity_id=world.a,
                    segment_id=world.seg_a["en"],
                    video_id=world.video_id,
                    language_code="en",
                    mention_text=m.mention_text,
                    detection_method=m.detection_method,
                    match_start=m.match_start,
                    match_end=m.match_end,
                    alias_id=m.alias_id,
                    gap_kinds=m.gap_kinds,
                )
                for m in found
            ],
        )
        stored = {
            span.match_start: span.counts
            for span in await _repo.transcript_mention_spans(
                db_session, segment_ids=[world.seg_a["en"]]
            )
        }

        scan_says = {
            m.mention_text: (m.detection_method.value, m.gap_kinds, m.counts)
            for m in found
        }
        assert scan_says == {
            A_NAME: ("rule_match", None, True),
            GARBLE: ("asr_match", None, True),
            mixed: ("rule_match", [GapKind.FILLER, GapKind.REPEAT], False),
            A_FILLER: ("rule_match", [GapKind.FILLER], True),
            A_REPEAT: ("rule_match", [GapKind.REPEAT], False),
            f"{A_FIRST} uh {GARBLED_LAST}": ("asr_match", [GapKind.FILLER], True),
            f"{A_FIRST} {A_FIRST} {GARBLED_LAST}": (
                "asr_match",
                [GapKind.REPEAT],
                False,
            ),
        }
        assert {m.match_start: m.counts for m in found} == stored
        assert [m.alias_id for m in found if m.mention_text == mixed] == [alias_id]


class TestCorrectionsKeepTheStumble:
    """Edge case: correcting the misheard word inside a stumble keeps the filler."""

    async def test_a_corrected_error_form_stumble_becomes_a_name_stumble(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {A_FIRST} uh {GARBLED_LAST} said",
        )
        await add_asr_form(db_session, world.a, GARBLE)
        await scan(db_session, world.video_id, [world.a], full=True)
        [before] = await mentions(db_session, world.a, world.seg_a["en"])
        assert (before.detection_method, before.gap_kinds) == ("asr_match", ["filler"])

        await correct(db_session, world.seg_a["en"], GARBLED_LAST, A_LAST)

        [after] = await mentions(db_session, world.a, world.seg_a["en"])
        assert after.id == before.id
        assert (after.mention_text, after.detection_method, after.gap_kinds) == (
            A_FILLER,
            "rule_match",
            ["filler"],
        )
        assert await stored_mention_count(db_session, world.a) == 1


class TestExclusionsWin:
    """FR-009: a manual exclusion of the (entity, video) pair beats a counting stumble."""

    async def test_an_excluded_pair_stays_out_of_the_video_list(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text=f"so {A_FILLER} said"
        )
        await scan(db_session, world.video_id, [world.a], full=True)
        await EntityVideoExclusionRepository().add(
            db_session, world.a, world.video_id, excluded_by="test"
        )

        videos, _total = await _repo.get_entity_video_list(db_session, world.a)

        assert all(v["video_id"] != world.video_id for v in videos)


class TestFullRescanKeepsWhatCounted:
    """FR-007, FR-020: C2 for an entity's own name inside its own stumble, `scan --full`.

    Measured two ways at every step: the production audit (``compare``, per entity and
    segment) and the stored ``mention_count`` (per occurrence), because two counted
    occurrences in one segment are a single audit entry.
    """

    async def test_full_scan_keeps_every_counted_occurrence(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A clean name beside a repeat in one segment, and a filler in another
        # entity's video: three occurrences in all.
        repeat = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {A_NAME} and {A_REPEAT} said",
        )
        filler_entity = await make_entity(db_session, "Ora Vell")
        filler_video = new_video_id()
        await seed_video(db_session, filler_video)
        filler_segment = await seed_segment(db_session, filler_video, "en", 10.0, 0)
        await set_text(db_session, filler_segment, "so Ora uh Vell said")

        async def rescan() -> tuple[MentionAuditSnapshot, int, int]:
            await scan(db_session, repeat.video_id, [repeat.a], full=True)
            await scan(db_session, filler_video, [filler_entity], full=True)
            return (
                await take_snapshot(db_session),
                await stored_mention_count(db_session, repeat.a),
                await stored_mention_count(db_session, filler_entity),
            )

        admit(monkeypatch)
        nothing_admitted, repeat_count, filler_count = await rescan()
        assert (repeat_count, filler_count) == (2, 0)
        assert [
            (m.mention_text, m.gap_kinds)
            for m in await mentions(db_session, repeat.a, repeat.seg_a["en"])
        ] == [(A_NAME, None), (A_NAME, None)]

        # Admitting repeats: the stumble replaces the clean name inside it, still counted.
        admit(monkeypatch, GapKind.REPEAT)
        repeats_admitted, repeat_count, filler_count = await rescan()
        assert compare(nothing_admitted, repeats_admitted).holds
        assert (repeat_count, filler_count) == (2, 0)
        assert [
            (m.mention_text, m.gap_kinds)
            for m in await mentions(db_session, repeat.a, repeat.seg_a["en"])
        ] == [(A_NAME, None), (A_REPEAT, ["repeat"])]

        # Admitting fillers later (FR-014a): a rescan finds the filler stumble, and
        # nothing that counted is lost.
        admit(monkeypatch, GapKind.REPEAT, GapKind.FILLER)
        both_admitted, repeat_count, filler_count = await rescan()
        comparison = compare(repeats_admitted, both_admitted)
        assert comparison.holds
        assert comparison.counted_segments_gained == 1
        assert (repeat_count, filler_count) == (2, 1)

    async def test_a_full_scan_over_other_writers_rows_keeps_what_counted(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The production event: one admission, `scan --full` over rows other writers
        left (an incremental scan, a pre-Feature-122 stumble row). A second run changes
        nothing (D3)."""
        admit(monkeypatch, GapKind.REPEAT)
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {A_NAME} and {A_REPEAT}, then {A_FILLER} said",
        )
        await scan(db_session, world.video_id, [world.a], full=False)
        before = await take_snapshot(db_session)
        count_before = await stored_mention_count(db_session, world.a)

        await scan(db_session, world.video_id, [world.a], full=True)
        after = await take_snapshot(db_session)
        assert compare(before, after).holds
        assert await stored_mention_count(db_session, world.a) == count_before == 2

        await scan(db_session, world.video_id, [world.a], full=True)
        assert await take_snapshot(db_session) == after
        assert await stored_mention_count(db_session, world.a) == 2


class TestOtherWritersKeepWhatCounted:
    """FR-007: the cross-segment pass and the title scan keep C2 too."""

    async def test_a_stumble_split_across_segments_keeps_the_occurrence(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entity, video_id, first_seg, second_seg = await seed_segments(
            db_session, f"we saw {A_FIRST} {A_FIRST}", f"{A_LAST} replied"
        )
        admit(monkeypatch)
        await scan(db_session, video_id, [entity], full=True)
        before = await take_snapshot(db_session)
        [clean] = await mentions(db_session, entity, first_seg)
        assert (clean.end_segment_id, clean.gap_kinds) == (second_seg, None)
        assert await stored_mention_count(db_session, entity) == 1

        admit(monkeypatch, GapKind.REPEAT)
        await scan(db_session, video_id, [entity], full=True)

        assert compare(before, await take_snapshot(db_session)).holds
        [stumble] = await mentions(db_session, entity, first_seg)
        assert (stumble.end_segment_id, stumble.gap_kinds) == (second_seg, ["repeat"])
        assert await stored_mention_count(db_session, entity) == 1

    async def test_a_stumble_in_a_title_keeps_the_count(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        world = await seed_world(db_session, a_mentioned=False)
        video = await db_session.get(VideoDB, world.video_id)
        assert video is not None
        video.title = f"{A_REPEAT} live"
        await db_session.flush()
        service = EntityMentionScanService(session_factory=session_factory(db_session))

        async def scan_title() -> list[tuple[str, list[str] | None]]:
            await service.scan_metadata(
                sources=["title"],
                video_ids=[world.video_id],
                entity_ids=[world.a],
                full_rescan=True,
            )
            titled = (
                await db_session.execute(
                    select(EntityMentionDB.mention_text, EntityMentionDB.gap_kinds)
                    .where(
                        EntityMentionDB.entity_id == world.a,
                        EntityMentionDB.mention_source == "title",
                    )
                    .execution_options(populate_existing=True)
                )
            ).all()
            return [(text, kinds) for text, kinds in titled]

        async def video_listed() -> bool:
            videos, _total = await _repo.get_entity_video_list(db_session, world.a)
            return any(v["video_id"] == world.video_id for v in videos)

        admit(monkeypatch)
        assert await scan_title() == [(A_NAME, None)]
        assert await video_listed()
        admit(monkeypatch, GapKind.REPEAT)
        assert await scan_title() == [(A_REPEAT, ["repeat"])]
        assert await video_listed()


class TestAnotherEntityInsideAStumble:
    """Edge case: arbitration between entities is unchanged (spec; reviews F1).

    A stumble, written or not, hides another entity's name inside it, in one segment
    or split across two, exactly as before stumbles were admitted by kind.
    """

    async def _each_admission_keeps(
        self,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        video_id: str,
        entities: list[uuid.UUID],
        surname: uuid.UUID,
        segment_id: int,
    ) -> list[list[int]]:
        """Scan under no admission, then fillers admitted; per step, the surname's
        stored starts in ``segment_id``. Each step loses nothing counted."""
        starts: list[list[int]] = []
        previous = await take_snapshot(session)
        for admitted in ((), (GapKind.FILLER,)):
            admit(monkeypatch, *admitted)
            await scan(session, video_id, entities, full=True)
            current = await take_snapshot(session)
            assert compare(previous, current).holds
            previous = current
            starts.append(
                [m.match_start for m in await mentions(session, surname, segment_id)]
            )
        return starts

    async def test_a_surname_entity_gains_nothing_from_a_stumble(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        text = f"so {A_FILLER} said, and {A_LAST} left"
        world = await seed_world(db_session, a_mentioned=False, a_segment_text=text)
        surname = await make_entity(db_session, A_LAST)
        standalone = text.rindex(A_LAST)

        starts = await self._each_admission_keeps(
            db_session,
            monkeypatch,
            world.video_id,
            [world.a, surname],
            surname,
            world.seg_a["en"],
        )

        assert starts == [[standalone], [standalone]]

    async def test_a_split_stumble_hides_a_surname_in_its_second_half(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entity, video_id, _first, second = await seed_segments(
            db_session, f"so {A_FIRST} uh", f"{A_LAST} said, and {A_LAST} left"
        )
        surname = await make_entity(db_session, A_LAST)
        standalone = f"{A_LAST} said, and {A_LAST} left".rindex(A_LAST)

        starts = await self._each_admission_keeps(
            db_session, monkeypatch, video_id, [entity, surname], surname, second
        )

        assert starts == [[standalone], [standalone]]


class TestProvenanceScopedRemovals:
    """US3: a stumble keeps which form it matched, so provenance-scoped removals
    reach it (FR-004, FR-010)."""

    async def test_undoing_error_forms_removes_only_stumbles_over_them(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FR-010: Feature 111's undo is "delete every asr_match row" (its FR-014)."""
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {A_FIRST} uh {GARBLED_LAST} and {A_FILLER} said",
        )
        await add_asr_form(db_session, world.a, GARBLE)
        await scan(db_session, world.video_id, [world.a], full=True)
        assert await stored_mention_count(db_session, world.a) == 2

        await db_session.execute(
            delete(EntityMentionDB).where(
                EntityMentionDB.detection_method == "asr_match"
            )
        )
        await _repo.update_entity_counters(db_session, [world.a])

        [kept] = await mentions(db_session, world.a, world.seg_a["en"])
        assert (kept.mention_text, kept.detection_method) == (A_FILLER, "rule_match")
        assert await stored_mention_count(db_session, world.a) == 1

    async def test_deleting_an_alias_takes_its_stumbles_and_undo_restores_them(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FR-004: a stumble spoken as an alias carries it, counts toward it, goes
        with it, and comes back with it on undo, still a stumble."""
        admit(monkeypatch, GapKind.FILLER)
        nickname = f"{MIDDLE} {A_LAST}"
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {MIDDLE} uh {A_LAST} and {A_FILLER} said",
        )
        alias_id = await add_alias(db_session, world.a, nickname)
        await scan(db_session, world.video_id, [world.a], full=True)
        await _repo.update_alias_counters(db_session, [world.a])
        by_text = {
            m.mention_text: m
            for m in await mentions(db_session, world.a, world.seg_a["en"])
        }
        assert by_text[f"{MIDDLE} uh {A_LAST}"].alias_id == alias_id
        assert await alias_occurrences(db_session, alias_id) == 1
        assert await stored_mention_count(db_session, world.a) == 2

        entity = await db_session.get(NamedEntityDB, world.a)
        alias = await db_session.get(EntityAliasDB, alias_id)
        assert entity is not None and alias is not None
        service = curation_service()
        removed, op_id = await service.delete_alias(
            db_session, entity=entity, alias=alias, actor="test"
        )

        assert removed == 1
        assert [
            m.mention_text
            for m in await mentions(db_session, world.a, world.seg_a["en"])
        ] == [A_FILLER]
        assert await stored_mention_count(db_session, world.a) == 1

        await service.undo_operation(db_session, op_id, actor="test")

        restored = {
            m.mention_text: m
            for m in await mentions(db_session, world.a, world.seg_a["en"])
        }
        assert restored[f"{MIDDLE} uh {A_LAST}"].gap_kinds == ["filler"]
        assert await stored_mention_count(db_session, world.a) == 2
        assert await alias_occurrences(db_session, alias_id) == 1

    async def test_a_non_admitted_stumble_does_not_count_toward_its_alias(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {MIDDLE} uh {A_LAST} said",
        )
        alias_id = await add_alias(db_session, world.a, f"{MIDDLE} {A_LAST}")
        await scan(db_session, world.video_id, [world.a], full=True)
        await _repo.update_alias_counters(db_session, [world.a])
        assert await alias_occurrences(db_session, alias_id) == 1

        admit(monkeypatch)
        await _repo.update_alias_counters(db_session, [world.a])

        assert await alias_occurrences(db_session, alias_id) == 0


async def _alias_named(
    session: AsyncSession, entity_id: uuid.UUID, name: str
) -> EntityAliasDB:
    return (
        await session.execute(
            select(EntityAliasDB).where(
                EntityAliasDB.entity_id == entity_id, EntityAliasDB.alias_name == name
            )
        )
    ).scalar_one()


class TestRemovingANameCleansItsStumbles:
    """A stumble counts by its record, not its text, so every path that removes a
    name clears that name's stumbles itself (Phase 6 review F1, F2, F4)."""

    async def test_deleting_the_self_alias_keeps_stumbles_over_the_canonical_name(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text=f"so {A_FILLER} said"
        )
        await scan(db_session, world.video_id, [world.a], full=True)
        self_alias = await _alias_named(db_session, world.a, A_NAME)
        [stumble] = await mentions(db_session, world.a, world.seg_a["en"])
        assert stumble.alias_id == self_alias.id
        entity = await db_session.get(NamedEntityDB, world.a)
        assert entity is not None

        removed, _op = await curation_service().delete_alias(
            db_session, entity=entity, alias=self_alias, actor="test"
        )

        assert removed == 0
        assert [
            m.gap_kinds for m in await mentions(db_session, world.a, world.seg_a["en"])
        ] == [["filler"]]
        assert await stored_mention_count(db_session, world.a) == 1

    async def test_cli_remove_alias_makes_its_stumbles_stop_counting(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        nickname = f"{MIDDLE} {A_LAST}"
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {MIDDLE} uh {A_LAST} and {A_FILLER} said",
        )
        await add_alias(db_session, world.a, nickname)
        await scan(db_session, world.video_id, [world.a], full=True)
        assert await stored_mention_count(db_session, world.a) == 2
        before = (await scope_state(db_session, world.video_id)).revision

        await invoke_cli(
            monkeypatch,
            db_session,
            ["remove-alias", A_NAME, "--alias", nickname],
        )

        kept = {
            m.mention_text: m.gap_kinds
            for m in await mentions(db_session, world.a, world.seg_a["en"])
        }
        # The alias's stumble remains, like its fluent mentions would, but plain and
        # uncounted; the canonical name's stumble is untouched.
        assert kept == {f"{MIDDLE} uh {A_LAST}": None, A_FILLER: ["filler"]}
        assert await stored_mention_count(db_session, world.a) == 1
        assert (await scope_state(db_session, world.video_id)).revision > before

    async def test_undo_recounts_the_alias_instead_of_trusting_the_snapshot(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        nickname = f"{MIDDLE} {A_LAST}"
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"so {MIDDLE} uh {A_LAST} said",
        )
        alias_id = await add_alias(db_session, world.a, nickname)
        await scan(db_session, world.video_id, [world.a], full=True)
        await _repo.update_alias_counters(db_session, [world.a])
        assert await alias_occurrences(db_session, alias_id) == 1
        entity = await db_session.get(NamedEntityDB, world.a)
        alias = await db_session.get(EntityAliasDB, alias_id)
        assert entity is not None and alias is not None
        service = curation_service()
        _removed, op_id = await service.delete_alias(
            db_session, entity=entity, alias=alias, actor="test"
        )

        # A release revokes fillers before the undo: the snapshot said 1.
        admit(monkeypatch)
        await service.undo_operation(db_session, op_id, actor="test")

        assert await alias_occurrences(db_session, alias_id) == 0
        assert await stored_mention_count(db_session, world.a) == 0


class TestAdmissionIsReadWhenAQueryRuns:
    """Some counting statements are built once at import (the span columns); the
    admitted kinds must be read when each one runs, not when it was built."""

    async def test_a_span_read_follows_a_change_to_the_admitted_kinds(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        admit(monkeypatch, GapKind.FILLER)
        world = await seed_world(
            db_session, a_mentioned=False, a_segment_text=f"so {A_FILLER} said"
        )
        await scan(db_session, world.video_id, [world.a], full=True)

        async def counts() -> list[bool]:
            return [
                span.counts
                for span in await _repo.transcript_mention_spans(
                    db_session, segment_ids=[world.seg_a["en"]]
                )
            ]

        assert await counts() == [True]
        admit(monkeypatch)
        assert await counts() == [False]
        admit(monkeypatch, GapKind.FILLER)
        assert await counts() == [True]


class TestTheDatabaseRefusesABadStumbleRecord:
    """M9 / FR-004: the constraints hold for rows written around the model."""

    @pytest.mark.parametrize(
        ("method", "kinds"),
        [
            ("rule_match", []),
            ("rule_match", ["mumble"]),
            ("user_correction", ["filler"]),
        ],
        ids=["empty", "unknown kind", "not a scan row"],
    )
    async def test_a_bad_record_is_refused(
        self, db_session: AsyncSession, method: str, kinds: list[str]
    ) -> None:
        world = await seed_world(db_session, a_mentioned=False)
        with pytest.raises(IntegrityError, match="chk_entity_mention_gap_kinds"):
            async with db_session.begin_nested():
                db_session.add(
                    EntityMentionDB(
                        entity_id=world.a,
                        video_id=world.video_id,
                        language_code="en",
                        segment_id=world.seg_a["en"],
                        mention_text=A_FILLER,
                        detection_method=method,
                        mention_source="transcript",
                        match_start=0,
                        match_end=len(A_FILLER),
                        gap_kinds=kinds,
                    )
                )
                await db_session.flush()
