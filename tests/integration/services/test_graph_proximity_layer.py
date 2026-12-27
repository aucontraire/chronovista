"""The graph proximity layer reports what the evidence panel reports (Feature 123, P4).

The graph reads every partner of one entity at once and the panel reads one pair's passages,
so they are two reads by necessity. These tests pin that they agree, on exactly the states in
which they could differ: a stored record whose anchor mention no longer qualifies (the library
changed and the scope is pending), an excluded (entity, video), a pending scope, parallel
language transcripts, and a dropped record that widens a video's closest gap. Every name is a
factory placeholder (invariant R1).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

import pytest
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import ProximityScopeState as ProximityScopeStateDB
from chronovista.models.connection_evidence import (
    PROXIMITY_WINDOWS,
    ProximityPartnerPage,
    ProximitySettings,
    ProximityWindow,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)
from chronovista.services import proximity_service
from chronovista.services import relationship_candidate_service as svc
from chronovista.services.proximity_service import (
    FAILING_ATTEMPTS,
    MEASUREMENT_RULE_VERSION,
)
from tests.factories.named_entity_orm_factory import create_named_entity_db
from tests.factories.proximity_seed import (
    measure_scope,
    seed_entity,
    seed_exclusion,
    seed_imported_relation,
    seed_review,
    seed_scope_state,
    seed_timed_comentions,
    seed_video,
)
from tests.factories.relationship_verdict_factory import create_pair_verdict_db

pytestmark = pytest.mark.asyncio

_repo = EntityPairProximityRepository()


def _video() -> str:
    return f"g{uuid.uuid4().hex[:10]}"


async def _drop_mention(
    session: AsyncSession, *, entity_id: uuid.UUID, segment_id: int
) -> None:
    """Remove one mention without remeasuring: its scope is now pending."""
    await session.execute(
        delete(EntityMentionDB).where(
            EntityMentionDB.entity_id == entity_id,
            EntityMentionDB.segment_id == segment_id,
        )
    )


async def _invalidate(session: AsyncSession, video_id: str) -> None:
    await _repo.invalidate_proximity_scopes(session, video_id=video_id, reason="test")


def _at(video_gaps: Mapping[str, float], window: int) -> tuple[int, float | None]:
    """Supporting videos and closest gap within ``window``, from per-video closest gaps."""
    within = [gap for gap in video_gaps.values() if gap <= window]
    return len(within), (min(within) if within else None)


class _World:
    """One explored entity and five partners, each built to stress one divergence."""

    def __init__(self, explored: uuid.UUID, partners: dict[str, uuid.UUID]) -> None:
        self.explored = explored
        self.partners = partners


@pytest.fixture(params=["explored_is_lo", "explored_is_hi"])
async def world(db_session: AsyncSession, request: pytest.FixtureRequest) -> _World:
    """The same world built from both sides of the canonical pair order.

    Records store the smaller entity id first, so the explored entity being the smaller or
    the larger id takes different branches of every per-entity read (test-suite review H1).
    Entity ids are time-ordered, so creating the explored entity first or last fixes its side;
    the fixture asserts it rather than trusting the order.
    """
    names = (
        "removed",
        "pending",
        "languages",
        "excluded",
        "widened",
        "close_current_far_pending",
        "close_pending_far_current",
        "two_gaps_pending",
        "two_gaps_current",
        "own_mention_removed",
        "boundary_and_outside",
        "records_without_state",
    )
    explored_is_lo = request.param == "explored_is_lo"
    if explored_is_lo:
        x = await seed_entity(db_session)
    partners = {name: await seed_entity(db_session) for name in names}
    if not explored_is_lo:
        x = await seed_entity(db_session)
    assert all((x < p) is explored_is_lo for p in partners.values())

    # (a) Removal: co-mentioned in two videos, then the partner's mention in one is removed.
    kept, removed = _video(), _video()
    await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["removed"],
        video_id=kept,
        moments=[(10.0, 14.0)],
    )
    removed_segments = await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["removed"],
        video_id=removed,
        moments=[(10.0, 14.0)],
    )
    await _invalidate(db_session, removed)
    await _drop_mention(
        db_session,
        entity_id=partners["removed"],
        segment_id=removed_segments[0][1],
    )

    # (b) Pending: measured, then invalidated with nothing changed.
    pending_video = _video()
    await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["pending"],
        video_id=pending_video,
        moments=[(20.0, 40.0)],
    )
    await _invalidate(db_session, pending_video)

    # (c) Parallel languages: one video, two transcripts, both co-mentioning.
    bilingual = _video()
    await seed_video(db_session, bilingual, ("en", "es"))
    for language in ("en", "es"):
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["languages"],
            video_id=bilingual,
            moments=[(5.0, 9.0)],
            language_code=language,
            create_video=False,
        )

    # (d) Excluded after measuring: the record stays, the exclusion now rejects it, and the
    # scope is pending, as every exclusion path leaves it (P1).
    excluded_video = _video()
    await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["excluded"],
        video_id=excluded_video,
        moments=[(30.0, 33.0)],
    )
    await seed_exclusion(
        db_session, entity_id=partners["excluded"], video_id=excluded_video
    )
    await _invalidate(db_session, excluded_video)  # as the exclusion path does (P1)

    # (e) Widened: a close moment and a far one; the close one's mention is removed, so the
    # video's closest kept gap moves from 2 s to 50 s (outside 15 and 30, inside 60 and 120).
    widened_video = _video()
    widened_segments = await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["widened"],
        video_id=widened_video,
        moments=[(100.0, 102.0), (200.0, 250.0)],
    )
    await _invalidate(db_session, widened_video)
    await _drop_mention(
        db_session,
        entity_id=partners["widened"],
        segment_id=widened_segments[0][1],
    )

    # (f) One video, two languages, different gaps, one transcript current and one pending, in
    # both orientations: the video's closest gap must be the smaller one whichever path read it.
    for name, close_lang, far_lang in (
        ("close_current_far_pending", "en", "es"),
        ("close_pending_far_current", "es", "en"),
    ):
        mixed = _video()
        await seed_video(db_session, mixed, ("en", "es"))
        for language, moment in ((close_lang, (10.0, 20.0)), (far_lang, (10.0, 50.0))):
            await seed_timed_comentions(
                db_session,
                entity_a=x,
                entity_b=partners[name],
                video_id=mixed,
                moments=[moment],
                language_code=language,
                create_video=False,
            )
        await _repo.invalidate_proximity_scopes(
            db_session,
            video_id=mixed,
            language_code=far_lang if name.endswith("pending") else close_lang,
            reason="test",
        )

    # (g) Two kept records of different gaps in one video, pending and current: the video's
    # closest gap is the smaller on each path.
    for name, pending in (("two_gaps_pending", True), ("two_gaps_current", False)):
        two = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners[name],
            video_id=two,
            moments=[(10.0, 12.0), (300.0, 340.0)],
        )
        if pending:
            await _invalidate(db_session, two)

    # (h) The EXPLORED entity's own mention removed (not the partner's): the explored side of
    # the keep rule drops the record.
    gone = _video()
    gone_segments = await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["own_mention_removed"],
        video_id=gone,
        moments=[(10.0, 14.0)],
    )
    await _invalidate(db_session, gone)
    await _drop_mention(db_session, entity_id=x, segment_id=gone_segments[0][0])

    # (i) One video with a gap exactly on the 30 s boundary, one video outside 30 s: the window
    # filter is inclusive, and only the video within the window counts at 15 and 30.
    for moment in ((100.0, 130.0), (100.0, 150.0)):
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["boundary_and_outside"],
            video_id=_video(),
            moments=[moment],
        )

    # (j) Records whose scope has no state row, then the partner's mention removed. A missing
    # state row is not current, so the keep rule must still drop the record.
    stateless = _video()
    stateless_segments = await seed_timed_comentions(
        db_session,
        entity_a=x,
        entity_b=partners["records_without_state"],
        video_id=stateless,
        moments=[(10.0, 14.0)],
    )
    await db_session.execute(
        delete(ProximityScopeStateDB).where(ProximityScopeStateDB.video_id == stateless)
    )
    await _drop_mention(
        db_session,
        entity_id=partners["records_without_state"],
        segment_id=stateless_segments[0][1],
    )
    return _World(x, partners)


class TestGraphAgreesWithPanel:
    """P4: per partner and window, the graph's count and closest gap equal the panel's."""

    @pytest.mark.parametrize("window", PROXIMITY_WINDOWS)
    async def test_every_partner_agrees_at_every_window(
        self, db_session: AsyncSession, world: _World, window: ProximityWindow
    ) -> None:
        """Both the repository read and the service's own windowing (what the graph and the
        companion list show) equal the panel, count, closest gap and "updating"."""
        graph = (
            await _repo.entity_partner_videos(
                db_session,
                entity_id=world.explored,
                rule_version=MEASUREMENT_RULE_VERSION,
            )
        ).videos
        listed = {
            p.entity_id: p
            for p in (
                await proximity_service.entity_partners(
                    db_session,
                    entity_id=world.explored,
                    settings=ProximitySettings(window_seconds=window),
                    limit=100,
                )
            ).items
        }
        for name, partner in world.partners.items():
            panel = await proximity_service.pair_passages(
                db_session,
                entity_a=world.explored,
                entity_b=partner,
                window=window,
                limit=50,
                offset=0,
            )
            count, closest = _at(graph.get(partner, {}), window)
            assert count == panel.video_count, (name, window)
            assert closest == panel.closest_gap_seconds, (name, window)
            shown = listed.get(partner)
            assert (shown.video_count if shown else 0) == panel.video_count, (
                name,
                window,
            )
            if shown is not None:
                assert shown.closest_gap_seconds == panel.closest_gap_seconds
                assert shown.updating == (
                    panel.pending_scopes > 0 or bool(panel.failed_scopes)
                ), (name, window)

    async def test_health_from_the_scan_equals_health_from_the_tables(
        self, db_session: AsyncSession, world: _World
    ) -> None:
        """The per-entity read hands its record scopes to the health read so the records are
        scanned once; that must give exactly what reading them again would."""
        read = await _repo.entity_partner_videos(
            db_session, entity_id=world.explored, rule_version=MEASUREMENT_RULE_VERSION
        )
        from_scan = await _repo.entity_scope_health(
            db_session,
            entity_id=world.explored,
            rule_version=MEASUREMENT_RULE_VERSION,
            failing_threshold=FAILING_ATTEMPTS,
            record_scopes=read.record_scopes,
        )
        from_tables = await _repo.entity_scope_health(
            db_session,
            entity_id=world.explored,
            rule_version=MEASUREMENT_RULE_VERSION,
            failing_threshold=FAILING_ATTEMPTS,
        )
        assert from_scan == from_tables
        assert from_scan.pending > 0  # the world has pending scopes to compare

    async def test_the_fixtures_reach_the_states_that_could_diverge(
        self, db_session: AsyncSession, world: _World
    ) -> None:
        """Guard the guard: each fixture really is in the state it claims, so the
        agreement above is not passing on trivially empty or trivially equal data."""
        graph = (
            await _repo.entity_partner_videos(
                db_session,
                entity_id=world.explored,
                rule_version=MEASUREMENT_RULE_VERSION,
            )
        ).videos
        p = world.partners
        assert _at(graph[p["removed"]], 120) == (1, 4.0)  # one record dropped
        assert _at(graph[p["languages"]], 120) == (1, 4.0)  # two languages, one video
        assert p["excluded"] not in graph  # its only record is excluded now
        assert _at(graph[p["widened"]], 30) == (0, None)
        assert _at(graph[p["widened"]], 60) == (1, 50.0)
        pending, failed = await _repo.pair_scope_health(
            db_session,
            entity_a=world.explored,
            entity_b=p["pending"],
            rule_version=MEASUREMENT_RULE_VERSION,
            failing_threshold=FAILING_ATTEMPTS,
        )
        assert (pending, failed) == (1, [])
        assert _at(graph[p["pending"]], 30) == (1, 20.0)
        assert _at(graph[p["pending"]], 15) == (0, None)
        for name in ("close_current_far_pending", "close_pending_far_current"):
            assert _at(graph[p[name]], 15) == (1, 10.0), name
        for name in ("two_gaps_pending", "two_gaps_current"):
            assert _at(graph[p[name]], 15) == (1, 2.0), name
        assert p["own_mention_removed"] not in graph  # the explored side dropped it
        assert p["records_without_state"] not in graph  # no state row is not current
        assert _at(graph[p["boundary_and_outside"]], 30) == (1, 30.0)  # inclusive
        assert _at(graph[p["boundary_and_outside"]], 60) == (2, 30.0)

    async def test_an_entity_with_no_records_has_no_partners(
        self, db_session: AsyncSession
    ) -> None:
        lonely = await seed_entity(db_session)
        read = await _repo.entity_partner_videos(
            db_session, entity_id=lonely, rule_version=MEASUREMENT_RULE_VERSION
        )
        assert (read.videos, read.record_scopes) == ({}, set())

    async def test_a_measured_scope_needs_no_remeasure_to_agree(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A current scope's records all keep: the graph's count is the stored count."""
        x, y = await seed_entity(db_session), await seed_entity(db_session)
        video = _video()
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=y, video_id=video, moments=[(1.0, 3.0)]
        )
        await measure_scope(db_session, video_id=video, language_code="en")
        statements = 0
        execute = db_session.execute

        async def counting(*args: Any, **kwargs: Any) -> Any:
            nonlocal statements
            statements += 1
            return await execute(*args, **kwargs)

        monkeypatch.setattr(db_session, "execute", counting)
        read = await _repo.entity_partner_videos(
            db_session, entity_id=y, rule_version=MEASUREMENT_RULE_VERSION
        )
        # Every scope current: one scan, and the keep rule never runs.
        assert statements == 1
        assert read.videos == {x: {video: 2.0}}
        assert read.record_scopes == {(video, "en")}


class TestEntityHealthMatchesPairHealth:
    """An edge is "updating" exactly when the panel reports the pair pending or failed (FR-025).

    The graph asks once per explored entity which of its partners touch an unsettled transcript;
    the panel asks per pair. Both must name the same partners, or an edge could read as settled
    while its panel says "updating" (or the reverse).
    """

    @pytest.mark.parametrize("explored_is_lo", [True, False])
    async def test_updating_partners_equal_the_pairs_with_pending_or_failed_scopes(
        self, db_session: AsyncSession, explored_is_lo: bool
    ) -> None:
        names = ("no_state_row", "stale", "failing", "co_present_only", "settled")
        if explored_is_lo:
            x = await seed_entity(db_session)
        partners = {name: await seed_entity(db_session) for name in names}
        if not explored_is_lo:
            x = await seed_entity(db_session)
        assert all((x < p) is explored_is_lo for p in partners.values())

        # Never measured: no state row at all, which the panel counts as pending.
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["no_state_row"],
            video_id=_video(),
            moments=[(10.0, 12.0)],
            measure=False,
        )
        stale = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["stale"],
            video_id=stale,
            moments=[(10.0, 12.0)],
        )
        await _invalidate(db_session, stale)
        failing = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["failing"],
            video_id=failing,
            moments=[(10.0, 12.0)],
            measure=False,
        )
        await seed_scope_state(
            db_session,
            video_id=failing,
            language_code="en",
            state="failing",
            attempts=FAILING_ATTEMPTS,
        )
        # Both spoken in the transcript but never within 120 s: no record, yet the scope is
        # part of the pair's evidence, so a pending one makes the pair "updating".
        far = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["co_present_only"],
            video_id=far,
            moments=[(10.0, 600.0)],
        )
        await _invalidate(db_session, far)
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=partners["settled"],
            video_id=_video(),
            moments=[(10.0, 12.0)],
        )

        health = await _repo.entity_scope_health(
            db_session,
            entity_id=x,
            rule_version=MEASUREMENT_RULE_VERSION,
            failing_threshold=FAILING_ATTEMPTS,
        )
        for name, partner in partners.items():
            pending, failed = await _repo.pair_scope_health(
                db_session,
                entity_a=x,
                entity_b=partner,
                rule_version=MEASUREMENT_RULE_VERSION,
                failing_threshold=FAILING_ATTEMPTS,
            )
            assert (partner in health.updating_partners) == (
                pending + len(failed) > 0
            ), name
        assert partners["settled"] not in health.updating_partners
        assert health.pending == 3
        assert health.failed == [(failing, "en")]

    async def test_a_settled_entity_has_nothing_updating(
        self, db_session: AsyncSession
    ) -> None:
        x, y = await seed_entity(db_session), await seed_entity(db_session)
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=y, video_id=_video(), moments=[(1.0, 2.0)]
        )
        health = await _repo.entity_scope_health(
            db_session,
            entity_id=x,
            rule_version=MEASUREMENT_RULE_VERSION,
            failing_threshold=FAILING_ATTEMPTS,
        )
        assert (health.pending, health.failed, health.updating_partners) == (
            0,
            [],
            set(),
        )


class TestLiveSummaries:
    """Partners are drawn from library data, and only live ones (Feature 123, FR-005)."""

    async def test_only_active_unmerged_entities_are_returned(
        self, db_session: AsyncSession
    ) -> None:
        live = await seed_entity(db_session)
        target = await seed_entity(db_session)
        merged = create_named_entity_db(status="merged", merged_into_id=target)
        deprecated = create_named_entity_db(status="deprecated")
        db_session.add_all([merged, deprecated])
        await db_session.flush()
        unknown = uuid.uuid4()

        summaries = await NamedEntityRepository().live_summaries(
            db_session,
            [live, uuid.UUID(str(merged.id)), uuid.UUID(str(deprecated.id)), unknown],
        )

        assert set(summaries) == {live}
        name, entity_type = summaries[live]
        assert name and entity_type


async def _partners(
    session: AsyncSession, entity_id: uuid.UUID, **settings: object
) -> ProximityPartnerPage:
    return await proximity_service.entity_partners(
        session,
        entity_id=entity_id,
        settings=ProximitySettings(**settings),  # type: ignore[arg-type]
        limit=50,
    )


class TestEntityPartners:
    """US1: an explored entity's partners, rare ones included (FR-001, FR-003, FR-027)."""

    async def test_story_one_partners_at_thirty_and_one_twenty_seconds(
        self, db_session: AsyncSession
    ) -> None:
        a, b, c, d = [await seed_entity(db_session) for _ in range(4)]
        await seed_timed_comentions(
            db_session,
            entity_a=a,
            entity_b=b,
            video_id=_video(),
            moments=[(10.0, 14.0)],
        )
        for _ in range(3):
            await seed_timed_comentions(
                db_session,
                entity_a=a,
                entity_b=c,
                video_id=_video(),
                moments=[(10.0, 30.0)],
            )
        await seed_timed_comentions(
            db_session,
            entity_a=a,
            entity_b=d,
            video_id=_video(),
            moments=[(10.0, 100.0)],
        )

        at_30 = await _partners(db_session, a)
        assert [(p.entity_id, p.video_count) for p in at_30.items] == [(c, 3), (b, 1)]
        assert at_30.summary.state == "partners"
        assert (at_30.summary.at_window, at_30.summary.matched) == (2, 2)
        assert at_30.summary.max_video_count == 3

        at_120 = await _partners(db_session, a, window_seconds=120)
        assert {(p.entity_id, p.video_count) for p in at_120.items} == {
            (c, 3),
            (b, 1),
            (d, 1),
        }
        assert all(p.node_key == f"entity:{p.entity_id}" for p in at_120.items)

    async def test_no_limit_returns_every_matched_partner_in_order(
        self, db_session: AsyncSession
    ) -> None:
        # Feature 127 (research R4): the shared view intersects complete partner sets, so
        # `limit=None` must return every matched partner, in the page order an int limit uses.
        a = await seed_entity(db_session)
        partners = [await seed_entity(db_session) for _ in range(3)]
        for count, partner in zip((1, 3, 2), partners, strict=True):
            for _ in range(count):
                await seed_timed_comentions(
                    db_session,
                    entity_a=a,
                    entity_b=partner,
                    video_id=_video(),
                    moments=[(10.0, 12.0)],
                )

        everything = await proximity_service.entity_partners(
            db_session, entity_id=a, settings=ProximitySettings(), limit=None
        )
        first_two = await proximity_service.entity_partners(
            db_session, entity_id=a, settings=ProximitySettings(), limit=2
        )

        assert [p.video_count for p in everything.items] == [3, 2, 1]
        assert (everything.total, everything.summary.shown) == (3, 3)
        assert everything.limit == 3
        assert first_two.items == everything.items[:2]
        assert first_two.summary.shown == 2

    async def test_a_merged_partner_is_never_drawn(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        await seed_timed_comentions(
            db_session, entity_a=a, entity_b=b, video_id=_video(), moments=[(1.0, 2.0)]
        )
        target = await seed_entity(db_session)
        await db_session.execute(
            update(NamedEntityDB)
            .where(NamedEntityDB.id == b)
            .values(status="merged", merged_into_id=target)
        )
        page = await _partners(db_session, a)
        assert page.items == []
        assert page.summary.state == "no_partner_in_window"

    async def test_states_no_transcript_and_no_partner_in_window(
        self, db_session: AsyncSession
    ) -> None:
        silent = await seed_entity(db_session)
        assert (await _partners(db_session, silent)).summary.state == "no_transcript"

        a, b = await seed_entity(db_session), await seed_entity(db_session)
        await seed_timed_comentions(
            db_session, entity_a=a, entity_b=b, video_id=_video(), moments=[(1.0, 90.0)]
        )
        page = await _partners(db_session, a)
        assert page.summary.state == "no_partner_in_window"
        assert (await _partners(db_session, a, window_seconds=120)).summary.state == (
            "partners"
        )

    async def test_an_entity_whose_only_mentions_are_excluded_has_no_transcript_evidence(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        video = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=a,
            entity_b=b,
            video_id=video,
            moments=[(1.0, 2.0)],
            measure=False,
        )
        await seed_exclusion(db_session, entity_id=a, video_id=video)
        await measure_scope(db_session, video_id=video, language_code="en")
        assert (await _partners(db_session, a)).summary.state == "no_transcript"

    async def test_not_computed_until_a_transcript_is(
        self, db_session: AsyncSession
    ) -> None:
        a, b = await seed_entity(db_session), await seed_entity(db_session)
        await seed_timed_comentions(
            db_session,
            entity_a=a,
            entity_b=b,
            video_id=_video(),
            moments=[(1.0, 2.0)],
            measure=False,
        )
        page = await _partners(db_session, a)
        assert page.summary.state == "not_computed"
        assert page.summary.pending_transcripts == 1


class TestSupportRange:
    """US2: the supporting-video range filters after the window (FR-008)."""

    async def test_presets_and_the_counts_before_filters(
        self, db_session: AsyncSession
    ) -> None:
        a, one, three = [await seed_entity(db_session) for _ in range(3)]
        await seed_timed_comentions(
            db_session,
            entity_a=a,
            entity_b=one,
            video_id=_video(),
            moments=[(1.0, 2.0)],
        )
        for _ in range(3):
            await seed_timed_comentions(
                db_session,
                entity_a=a,
                entity_b=three,
                video_id=_video(),
                moments=[(1.0, 2.0)],
            )
        one_video = await _partners(db_session, a, min_videos=1, max_videos=1)
        assert [p.entity_id for p in one_video.items] == [one]
        two_up = await _partners(db_session, a, min_videos=2)
        assert [p.entity_id for p in two_up.items] == [three]
        none = await _partners(db_session, a, min_videos=4)
        assert none.items == []
        assert none.summary.state == "no_match"
        assert (none.summary.at_window, none.summary.max_video_count) == (2, 3)


class TestRelationshipFilter:
    """US3 (FR-011 to FR-016): what the library already explains is hidden on request."""

    async def _partner_of(self, session: AsyncSession, x: uuid.UUID) -> uuid.UUID:
        partner = await seed_entity(session)
        await seed_timed_comentions(
            session,
            entity_a=x,
            entity_b=partner,
            video_id=_video(),
            moments=[(1.0, 2.0)],
        )
        return partner

    async def test_story_three_b_to_f(self, db_session: AsyncSession) -> None:
        x = await seed_entity(db_session)
        b, c, d, e, f = [await self._partner_of(db_session, x) for _ in range(5)]
        await seed_imported_relation(db_session, source=x, target=b)  # x -> b
        await seed_imported_relation(db_session, source=c, target=x)  # c -> x
        await seed_review(db_session, entity_a=x, entity_b=d, verdict="associated_with")
        await seed_review(db_session, entity_a=x, entity_b=e, verdict="coincidence")

        everyone = await _partners(db_session, x)
        assert {p.entity_id for p in everyone.items} == {b, c, d, e, f}
        badges = {p.entity_id: p.verdict for p in everyone.items if p.verdict}
        assert badges == {
            d: "associated_with",
            e: "coincidence",
        }  # badged unfiltered too

        novel = await _partners(db_session, x, exclude_related=True)
        assert {p.entity_id: p.verdict for p in novel.items} == {
            e: "coincidence",
            f: None,
        }
        assert (novel.summary.at_window, novel.summary.matched) == (5, 2)

        unreviewed = await _partners(
            db_session, x, exclude_related=True, hide_reviewed=True
        )
        assert [p.entity_id for p in unreviewed.items] == [f]

        reviewed_hidden = await _partners(db_session, x, hide_reviewed=True)
        assert {p.entity_id for p in reviewed_hidden.items} == {b, c, f}

    @pytest.mark.parametrize(
        ("verdict", "hidden"),
        [
            ("associated_with", True),
            ("covers", True),
            ("co_cast", True),
            ("coincidence", False),
            ("artifact", False),
        ],
    )
    async def test_each_verdict_under_the_filter(
        self, db_session: AsyncSession, verdict: str, hidden: bool
    ) -> None:
        x = await seed_entity(db_session)
        partner = await self._partner_of(db_session, x)
        await seed_review(db_session, entity_a=x, entity_b=partner, verdict=verdict)
        novel = await _partners(db_session, x, exclude_related=True)
        assert (partner not in {p.entity_id for p in novel.items}) is hidden

    async def test_only_a_direct_relationship_hides_a_pair(
        self, db_session: AsyncSession
    ) -> None:
        x = await seed_entity(db_session)
        via, shared = (
            await self._partner_of(db_session, x),
            await self._partner_of(db_session, x),
        )
        middle = await seed_entity(db_session)
        # x -> middle -> via: an indirect path, not a direct relationship.
        await seed_imported_relation(db_session, source=x, target=middle)
        await seed_imported_relation(db_session, source=middle, target=via)
        # x and shared both name the same third entity: a shared tie, not a direct one.
        hub = await seed_entity(db_session)
        await seed_imported_relation(
            db_session, source=x, target=hub, field="member_of"
        )
        await seed_imported_relation(
            db_session, source=shared, target=hub, field="member_of"
        )
        novel = await _partners(db_session, x, exclude_related=True)
        assert {via, shared} <= {p.entity_id for p in novel.items}


class TestSecondHomeVerdict:
    """Feature 124 (FR-003, FR-017): a verdict held only in ``pair_verdicts`` filters and
    badges exactly like a candidate's, and changes nothing about the partner's evidence (P4).
    """

    async def _partner_of(self, session: AsyncSession, x: uuid.UUID) -> uuid.UUID:
        partner = await seed_entity(session)
        await seed_timed_comentions(
            session,
            entity_a=x,
            entity_b=partner,
            video_id=_video(),
            moments=[(1.0, 2.0)],
        )
        return partner

    @staticmethod
    def _evidence(page: ProximityPartnerPage) -> dict[uuid.UUID, tuple[Any, ...]]:
        return {
            p.entity_id: (p.video_count, p.closest_gap_seconds, p.updating)
            for p in page.items
        }

    async def test_both_filters_read_the_second_home(
        self, db_session: AsyncSession
    ) -> None:
        x = await seed_entity(db_session)
        related, coincidence, plain = [
            await self._partner_of(db_session, x) for _ in range(3)
        ]
        before = await _partners(db_session, x)
        without = self._evidence(before)

        db_session.add_all(
            [
                create_pair_verdict_db(x, related, review_status="associated_with"),
                create_pair_verdict_db(x, coincidence, review_status="coincidence"),
            ]
        )
        await db_session.flush()

        everyone = await _partners(db_session, x)
        assert self._evidence(everyone) == without  # P4: the verdict moves no evidence
        assert everyone.summary.at_window == before.summary.at_window
        assert {p.entity_id: p.verdict for p in everyone.items} == {
            related: "associated_with",
            coincidence: "coincidence",
            plain: None,
        }

        novel = await _partners(db_session, x, exclude_related=True)
        assert {p.entity_id: p.verdict for p in novel.items} == {
            coincidence: "coincidence",  # badged, not hidden
            plain: None,
        }

        unreviewed = await _partners(db_session, x, hide_reviewed=True)
        assert [p.entity_id for p in unreviewed.items] == [plain]

        # The panel's read agrees, asked from either side of the pair.
        for entity, partner, settings, matches in [
            (x, related, {"exclude_related": True}, False),
            (related, x, {"exclude_related": True}, False),
            (x, coincidence, {"exclude_related": True}, True),
            (coincidence, x, {"hide_reviewed": True}, False),
            (x, plain, {"hide_reviewed": True}, True),
        ]:
            status = await proximity_service.pair_status(
                db_session,
                entity_id=entity,
                partner_id=partner,
                settings=ProximitySettings(**settings),  # type: ignore[arg-type]
            )
            assert status.matches is matches, (entity == x, settings)


class TestPendingState:
    """US6 (FR-026, FR-026a, FR-027): pending and failing work is counted in transcripts, in
    the panel's unit, and shown beside the partners rather than instead of them."""

    async def test_pending_and_failing_transcripts_beside_the_partners(
        self, db_session: AsyncSession
    ) -> None:
        x = await seed_entity(db_session)
        settled, pending, failing = [await seed_entity(db_session) for _ in range(3)]
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=settled,
            video_id=_video(),
            moments=[(1.0, 2.0)],
        )
        pending_video = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=pending,
            video_id=pending_video,
            moments=[(1.0, 2.0)],
        )
        await _invalidate(db_session, pending_video)
        failing_video = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=failing,
            video_id=failing_video,
            moments=[(1.0, 2.0)],
            measure=False,
        )
        await seed_scope_state(
            db_session,
            video_id=failing_video,
            language_code="en",
            state="failing",
            attempts=FAILING_ATTEMPTS,
        )

        page = await _partners(db_session, x)
        assert page.summary.state == "partners"
        assert (page.summary.pending_transcripts, page.summary.failed_transcripts) == (
            1,
            1,
        )
        updating = {p.entity_id: p.updating for p in page.items}
        # The failing pair has no record yet, so it is not a partner; the other two are.
        assert updating == {settled: False, pending: True}

    async def test_pending_beside_no_match_and_no_partner_in_window(
        self, db_session: AsyncSession
    ) -> None:
        x, y = await seed_entity(db_session), await seed_entity(db_session)
        video = _video()
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=y, video_id=video, moments=[(1.0, 90.0)]
        )
        other = _video()
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=y, video_id=other, moments=[(1.0, 2.0)]
        )
        await _invalidate(db_session, other)
        no_match = await _partners(db_session, x, min_videos=2)
        assert (no_match.summary.state, no_match.summary.pending_transcripts) == (
            "no_match",
            1,
        )
        # One current and one pending transcript, neither with a partner within 30 s (an
        # entity whose every transcript is pending reads "not computed" instead).
        x2, y2 = await seed_entity(db_session), await seed_entity(db_session)
        for pending in (False, True):
            far = _video()
            await seed_timed_comentions(
                db_session,
                entity_a=x2,
                entity_b=y2,
                video_id=far,
                moments=[(1.0, 90.0)],
            )
            if pending:
                await _invalidate(db_session, far)
        quiet = await _partners(db_session, x2)
        assert (quiet.summary.state, quiet.summary.pending_transcripts) == (
            "no_partner_in_window",
            1,
        )

    async def test_an_entity_whose_transcripts_all_fail_is_not_called_not_computed(
        self, db_session: AsyncSession
    ) -> None:
        x, y = await seed_entity(db_session), await seed_entity(db_session)
        video = _video()
        await seed_timed_comentions(
            db_session,
            entity_a=x,
            entity_b=y,
            video_id=video,
            moments=[(1.0, 2.0)],
            measure=False,
        )
        await seed_scope_state(
            db_session,
            video_id=video,
            language_code="en",
            state="failing",
            attempts=FAILING_ATTEMPTS,
        )
        page = await _partners(db_session, x)
        assert page.summary.state != "not_computed"
        assert page.summary.failed_transcripts == 1


class TestRelationshipFilterBothOrders:
    """Pairs are stored canonically (smaller id first) and entity ids are time-ordered, so an
    entity created after its partners has the LARGER id. These tests build that case, so both
    sides of the review lookup and of the relationship check are exercised (US2/US3 review).
    """

    async def test_an_explored_entity_with_the_larger_id(
        self, db_session: AsyncSession
    ) -> None:
        related, reviewed, odd_status = [
            await seed_entity(db_session) for _ in range(3)
        ]
        x = await seed_entity(db_session)
        assert all(p < x for p in (related, reviewed, odd_status))
        for partner in (related, reviewed, odd_status):
            await seed_timed_comentions(
                db_session,
                entity_a=x,
                entity_b=partner,
                video_id=_video(),
                moments=[(1.0, 2.0)],
            )
        await seed_imported_relation(db_session, source=related, target=x)
        await seed_review(db_session, entity_a=x, entity_b=reviewed, verdict="covers")
        await seed_review(
            db_session, entity_a=x, entity_b=odd_status, verdict="not-a-verdict"
        )

        everyone = await _partners(db_session, x)
        assert {p.entity_id: p.verdict for p in everyone.items} == {
            related: None,
            reviewed: "covers",
            odd_status: None,  # a status outside the verdict set is no verdict
        }
        novel = await _partners(db_session, x, exclude_related=True)
        assert [p.entity_id for p in novel.items] == [odd_status]

    async def test_review_lookup_matches_either_canonical_side(
        self, db_session: AsyncSession
    ) -> None:
        before = await seed_entity(db_session)
        x = await seed_entity(db_session)
        after = await seed_entity(db_session)
        await seed_review(
            db_session, entity_a=x, entity_b=before, verdict="coincidence"
        )
        await seed_review(db_session, entity_a=x, entity_b=after, verdict="artifact")
        verdicts = await RelationshipCandidateRepository().review_status_for(
            db_session, x, [before, after, uuid.uuid4()]
        )
        assert verdicts == {before: "coincidence", after: "artifact"}

    async def test_a_shared_qid_resolves_as_the_full_library_does(
        self, db_session: AsyncSession
    ) -> None:
        # P (a partner) and M (not a partner, created later so with the larger id) share a
        # Wikidata id, and X names it. The full build resolves the id to M, so X and P have no
        # direct relationship: the filter must not hide P (FR-012, one definition).
        x = await seed_entity(db_session)
        p = await seed_entity(db_session)
        m = await seed_entity(db_session)
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=p, video_id=_video(), moments=[(1.0, 2.0)]
        )
        shared = f"Qt{uuid.uuid4().hex[:10]}"
        for entity_id in (p, m):
            await db_session.execute(
                update(NamedEntityDB)
                .where(NamedEntityDB.id == entity_id)
                .values(external_ids={"wikidata": {"id": shared}})
            )
        await db_session.execute(
            update(NamedEntityDB)
            .where(NamedEntityDB.id == x)
            .values(properties={"author": {"qids": [shared]}})
        )
        rows = await RelationshipCandidateRepository().fetch_entity_property_rows(
            db_session, ids=[x, p, m]
        )
        full = svc.direct_relation_pairs(
            {e: props for e, _, props in rows}, svc.qid_to_entity(rows)
        )
        assert full == {tuple(sorted((x, m)))}
        novel = await _partners(db_session, x, exclude_related=True)
        assert [q.entity_id for q in novel.items] == [p]


class TestPairStatus:
    """One pair under the settings, read as the panel reads it (FR-021, FR-024, P4)."""

    async def test_counts_equal_the_panels_whatever_the_settings(
        self, db_session: AsyncSession, world: _World
    ) -> None:
        for name, partner in world.partners.items():
            for window in PROXIMITY_WINDOWS:
                status = await proximity_service.pair_status(
                    db_session,
                    entity_id=world.explored,
                    partner_id=partner,
                    settings=ProximitySettings(window_seconds=window, min_videos=9),  # type: ignore[arg-type]
                )
                panel = await proximity_service.pair_passages(
                    db_session,
                    entity_a=world.explored,
                    entity_b=partner,
                    window=window,  # type: ignore[arg-type]
                    limit=50,
                    offset=0,
                )
                count = status.partner.video_count if status.partner else 0
                assert count == panel.video_count, (name, window)
                assert status.matches is False  # nobody reaches nine videos
                assert status.pending_transcripts == panel.pending_scopes, (
                    name,
                    window,
                )
                if status.partner is not None:
                    assert status.partner.updating == (
                        panel.pending_scopes > 0 or bool(panel.failed_scopes)
                    )

    async def test_matches_follows_the_range_and_filters(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await seed_entity(db_session), await seed_entity(db_session)
        for _ in range(2):
            await seed_timed_comentions(
                db_session,
                entity_a=x,
                entity_b=p,
                video_id=_video(),
                moments=[(1.0, 2.0)],
            )
        await seed_review(db_session, entity_a=x, entity_b=p, verdict="covers")

        async def status(**settings: object) -> tuple[int | None, bool]:
            got = await proximity_service.pair_status(
                db_session,
                entity_id=x,
                partner_id=p,
                settings=ProximitySettings(**settings),  # type: ignore[arg-type]
            )
            return (got.partner.video_count if got.partner else None), got.matches

        assert await status() == (2, True)
        assert await status(max_videos=1) == (2, False)
        assert await status(exclude_related=True) == (2, False)  # a known relation
        assert await status(hide_reviewed=True) == (2, False)

    async def test_a_pair_with_nothing_within_the_window(
        self, db_session: AsyncSession
    ) -> None:
        x, p = await seed_entity(db_session), await seed_entity(db_session)
        await seed_timed_comentions(
            db_session, entity_a=x, entity_b=p, video_id=_video(), moments=[(1.0, 90.0)]
        )
        status = await proximity_service.pair_status(
            db_session, entity_id=x, partner_id=p, settings=ProximitySettings()
        )
        assert (status.partner, status.matches) == (None, False)
