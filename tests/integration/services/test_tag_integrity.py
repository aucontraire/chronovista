"""Tag aliases and their counts at their writers (Feature 121, register G1 and G3).

G1: every alias of a non-merged tag carries its tag's ``normalized_form``, and no alias
sits on a merged tag. G3: every active tag's ``alias_count`` and ``video_count`` equal a
recount by the shared builders (``tag_alias_count_query``, ``tag_video_count_query``);
merged tags' counts are frozen.

Each test drives a real tag operation against a real database and reads what it left,
because a mocked session can't see a foreign key or a count that drifted. Where the
builders are also the code under test's source, the test pins the expected counts too.

Everything is synthetic: placeholder tag forms and generated video ids.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Sequence
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from rich.console import Console
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.api.deps import get_db, get_tag_management_service
from chronovista.api.main import app
from chronovista.db.models import CanonicalTag as CanonicalTagDB
from chronovista.db.models import TagAlias as TagAliasDB
from chronovista.db.models import TagOperationLog as TagOperationLogDB
from chronovista.db.models import VideoTag as VideoTagDB
from chronovista.models.enums import TagStatus
from chronovista.repositories.canonical_tag_repository import (
    tag_alias_count_query,
    tag_video_count_query,
)
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.services.tag_backfill import TagBackfillService
from chronovista.services.tag_management import OrphanRepairReport
from chronovista.services.tag_normalization import TagNormalizationService
from tests.factories.entity_association_orm_factory import (
    CanonicalTagDBFactory,
    TagAliasDBFactory,
    VideoTagDBFactory,
    seed_alias_tag_association,
    seed_alias_with_wrong_form,
)
from tests.factories.mention_world import new_video_id, tag_management_service
from tests.factories.proximity_seed import seed_video

pytestmark = pytest.mark.asyncio

ACTOR = "test:tag-integrity"


# ---------------------------------------------------------------------------
# Seeding and observation helpers
# ---------------------------------------------------------------------------


async def seed_tag(
    session: AsyncSession,
    normalized_form: str,
    *,
    raw_forms: Sequence[str] = (),
    alias_count: int | None = None,
    video_count: int = 0,
    status: str = TagStatus.ACTIVE.value,
    merged_into: uuid.UUID | None = None,
) -> uuid.UUID:
    """A canonical tag with one alias (of the tag's form) per raw form.

    ``alias_count`` defaults to the number of aliases (a correct count). Passing
    ``merged_into`` makes it a merged tag pointing at that (already seeded) target.
    """
    tag = CanonicalTagDBFactory(
        canonical_form=normalized_form.title(),
        normalized_form=normalized_form,
        alias_count=len(raw_forms) if alias_count is None else alias_count,
        video_count=video_count,
        entity_type=None,
        status=TagStatus.MERGED.value if merged_into else status,
        merged_into_id=merged_into,
    )
    session.add(tag)
    await session.flush()
    for raw in raw_forms:
        session.add(
            TagAliasDBFactory(
                raw_form=raw, normalized_form=normalized_form, canonical_tag_id=tag.id
            )
        )
    await session.flush()
    return uuid.UUID(str(tag.id))


async def tag_videos(session: AsyncSession, raw_form: str, count: int) -> None:
    """``count`` new videos, each tagged ``raw_form``."""
    for _ in range(count):
        video_id = new_video_id()
        await seed_video(session, video_id)
        session.add(VideoTagDBFactory(video_id=video_id, tag=raw_form))
    await session.flush()


async def stored_tag_counts(
    session: AsyncSession, tag_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, int]]:
    rows = await session.execute(
        select(
            CanonicalTagDB.id, CanonicalTagDB.alias_count, CanonicalTagDB.video_count
        )
        .where(CanonicalTagDB.id.in_(tag_ids))
        .execution_options(populate_existing=True)
    )
    return {r.id: (r.alias_count, r.video_count) for r in rows}


async def assert_tag_counts_equal_recount(
    session: AsyncSession, tag_ids: list[uuid.UUID]
) -> None:
    """Each tag's stored counts equal the shared builders' recount (0 when none)."""
    aliases_q = tag_alias_count_query().subquery()
    videos_q = tag_video_count_query().subquery()
    alias_counts = {
        r.canonical_tag_id: r.alias_count
        for r in await session.execute(select(aliases_q))
    }
    video_counts = {
        r.canonical_tag_id: r.video_count
        for r in await session.execute(select(videos_q))
    }
    stored = await stored_tag_counts(session, tag_ids)
    for tag_id in tag_ids:
        want = (alias_counts.get(tag_id, 0), video_counts.get(tag_id, 0))
        assert stored.get(tag_id) == want, (
            f"tag {tag_id}: stored (alias_count, video_count) {stored.get(tag_id)} "
            f"!= recount {want}"
        )


async def alias_forms(session: AsyncSession, raw_forms: Sequence[str]) -> set[str]:
    rows = await session.execute(
        select(TagAliasDB.normalized_form)
        .where(TagAliasDB.raw_form.in_(raw_forms))
        .execution_options(populate_existing=True)
    )
    return set(rows.scalars())


# ---------------------------------------------------------------------------
# Split (FR-010, FR-011)
# ---------------------------------------------------------------------------


class TestSplitWritesForm:
    """The moved aliases came from earlier merges: they hold the source tag's form, and
    their raw forms normalize to two different things, as merges leave them."""

    MOVED = ("Bravo Quux", "Brava Kwux")

    async def _split(self, session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
        source = await seed_tag(
            session, "alpha quux", raw_forms=("Alpha Quux", *self.MOVED)
        )
        await tag_videos(session, "Alpha Quux", 2)
        await tag_videos(session, "Bravo Quux", 1)
        await session.commit()

        await tag_management_service().split(
            session, "alpha quux", list(self.MOVED), actor=ACTOR
        )
        await session.commit()

        new_tag = (
            await session.execute(
                select(TagAliasDB.canonical_tag_id)
                .where(TagAliasDB.raw_form == self.MOVED[0])
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert new_tag != source, "the moved aliases must be on the new tag"
        return source, uuid.UUID(str(new_tag))

    async def test_both_tags_are_recounted(self, db_session: AsyncSession) -> None:
        """After a split each tag counts its own aliases and videos.

        Entry point: ``TagManagementService.split``.
        Mutation: remove either ``_recalculate_counts`` call in split.
        """
        source, new_tag = await self._split(db_session)

        assert await stored_tag_counts(db_session, [source, new_tag]) == {
            source: (1, 2),
            new_tag: (2, 1),
        }
        await assert_tag_counts_equal_recount(db_session, [source, new_tag])

    async def test_moved_aliases_take_the_new_tags_form(
        self, db_session: AsyncSession
    ) -> None:
        """Every alias split off a tag carries the new tag's form, whatever its raw form.

        Entry point: ``TagManagementService.split``.
        Mutation: drop ``normalized_form=`` from split's alias UPDATE.
        """
        _source, new_tag = await self._split(db_session)
        tag = await db_session.get(CanonicalTagDB, new_tag, populate_existing=True)
        assert tag is not None

        assert await alias_forms(db_session, self.MOVED) == {tag.normalized_form}


# ---------------------------------------------------------------------------
# The operator recount (FR-017)
# ---------------------------------------------------------------------------


class TestRecountWritesZero:
    async def test_active_tags_get_zero_and_merged_tags_stay_frozen(
        self, db_session: AsyncSession
    ) -> None:
        """An active tag with no videos, or no aliases, gets 0; a merged tag is left.

        Entry point: ``TagBackfillService.run_recount``.
        Mutation: restore the grouped UPDATE...FROM write (it never reaches a tag with
        no row, so the zeros are never written); drop the active-only scope (the merged
        tag is rewritten).
        """
        no_videos = await seed_tag(
            db_session, "charlie quux", raw_forms=("Charlie Quux",), video_count=3
        )
        no_aliases = await seed_tag(db_session, "delta quux", alias_count=2)
        target = await seed_tag(db_session, "echo quux", raw_forms=("Echo Quux",))
        frozen = await seed_tag(
            db_session,
            "foxtrot quux",
            alias_count=4,
            video_count=5,
            merged_into=target,
        )
        await db_session.commit()

        await TagBackfillService(TagNormalizationService()).run_recount(db_session)

        assert await stored_tag_counts(db_session, [no_videos, no_aliases, frozen]) == {
            no_videos: (1, 0),
            no_aliases: (0, 0),
            frozen: (4, 5),
        }
        await assert_tag_counts_equal_recount(db_session, [no_videos, no_aliases])


# ---------------------------------------------------------------------------
# The builders' union count (FR-016)
# ---------------------------------------------------------------------------


class TestUnionVideoCount:
    async def test_a_video_shared_by_two_tags_counts_once(
        self, db_session: AsyncSession
    ) -> None:
        """``grouped=False`` counts a shared video once; grouped rows count it per tag.

        Mutation: group the ungrouped form by tag (the sum becomes 2).
        """
        first = await seed_tag(db_session, "golf quux", raw_forms=("Golf Quux",))
        second = await seed_tag(db_session, "hotel quux", raw_forms=("Hotel Quux",))
        video_id = new_video_id()
        await seed_video(db_session, video_id)
        db_session.add_all(
            [
                VideoTagDBFactory(video_id=video_id, tag="Golf Quux"),
                VideoTagDBFactory(video_id=video_id, tag="Hotel Quux"),
            ]
        )
        await db_session.flush()

        union = (
            await db_session.execute(
                tag_video_count_query([first, second], grouped=False)
            )
        ).scalar_one()
        rows = await db_session.execute(tag_video_count_query([first, second]))
        per_tag = dict(rows.tuples().all())

        assert union == 1
        assert per_tag == {first: 1, second: 1}


# ---------------------------------------------------------------------------
# The alias arm reads only live tags' aliases (FR-013)
# ---------------------------------------------------------------------------


class TestAliasArmIgnoresMergedTags:
    """One alias-tag association per tag status, read through the association counts
    (the repository surface behind the entity pages) and the video list API. Every arm
    shares one predicate, pinned by ``test_the_alias_arms_read_only_live_tags_aliases``,
    so these two surfaces stand for the rest (the video panel and the channel ranking
    are not driven here)."""

    async def _associated(self, session: AsyncSession, status: str) -> uuid.UUID:
        video_id = new_video_id()
        await seed_video(session, video_id)
        entity = await seed_alias_tag_association(session, video_ids=[video_id])
        tag_id = (
            await session.execute(
                select(TagAliasDB.canonical_tag_id)
                .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
                .where(VideoTagDB.video_id == video_id)
            )
        ).scalar_one()
        if status != TagStatus.ACTIVE.value:
            values: dict[str, object] = {"status": status}
            if status == TagStatus.MERGED.value:
                values["merged_into_id"] = await seed_tag(session, "india quux")
            await session.execute(
                update(CanonicalTagDB).where(CanonicalTagDB.id == tag_id).values(values)
            )
            await session.commit()
        return uuid.UUID(str(entity.id))

    async def test_merged_tags_aliases_do_not_associate(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """An alias on a merged tag (the undone-repair state) associates nothing;
        aliases on active and deprecated tags still do.

        Mutation: drop ``_alias_on_live_tag()`` from ``_alias_tag_pairs`` (the merged
        entity's count becomes 1); write it as ``status == 'active'`` (the deprecated
        entity's count becomes 0).
        """
        active = await self._associated(db_session, TagStatus.ACTIVE.value)
        deprecated = await self._associated(db_session, TagStatus.DEPRECATED.value)
        merged = await self._associated(db_session, TagStatus.MERGED.value)

        counts = await EntityMentionRepository().get_association_counts(
            db_session, [active, deprecated, merged]
        )
        totals = {entity: c.total for entity, c in counts.items()}
        assert totals.get(active) == 1
        assert totals.get(deprecated) == 1
        assert totals.get(merged, 0) == 0

        response = await api.get(
            "/api/v1/videos",
            params={"entity_id": str(merged), "include_unavailable": "true"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"] == []


# ---------------------------------------------------------------------------
# The orphan repair recounts (FR-011)
# ---------------------------------------------------------------------------


class TestOrphanRepairRecounts:
    async def _seed(self, session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
        """A merged tag still holding one alias (tagging one video), and its active target.

        Returns ``(merged, target)``. The merged tag's counts are a frozen (3, 3).
        """
        target = await seed_tag(
            session, "kilo quux", raw_forms=("Kilo Quux",), video_count=1
        )
        await tag_videos(session, "Kilo Quux", 1)
        merged = await seed_tag(
            session,
            "lima quux",
            raw_forms=("Lima Quux",),
            alias_count=3,
            video_count=3,
            merged_into=target,
        )
        await tag_videos(session, "Lima Quux", 1)
        await session.commit()
        return merged, target

    async def test_the_repair_and_its_undo_recount_the_target(
        self, db_session: AsyncSession
    ) -> None:
        """The target gains the orphan (and its video), then loses it on undo; the
        merged tag's counts stay frozen throughout.

        Entry points: ``TagManagementService.repair_orphaned_aliases`` then ``undo``.
        Mutation: remove the ``_recalculate_counts`` loop in the repair; separately,
        the one in ``_undo_repair``.
        """
        merged, target = await self._seed(db_session)
        assert await stored_tag_counts(db_session, [merged, target]) == {
            merged: (3, 3),
            target: (1, 1),
        }
        service = tag_management_service()

        report = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )

        assert len(report.repaired) == 1 and report.operation_id is not None
        assert await stored_tag_counts(db_session, [merged, target]) == {
            merged: (3, 3),
            target: (2, 2),
        }
        await assert_tag_counts_equal_recount(db_session, [target])

        await service.undo(db_session, report.operation_id)
        await db_session.commit()

        assert await stored_tag_counts(db_session, [merged, target]) == {
            merged: (3, 3),
            target: (1, 1),
        }
        await assert_tag_counts_equal_recount(db_session, [target])


class TestUndoRepairWithAMismatchedOrphan:
    async def test_the_orphan_returns_with_its_merged_tags_form(
        self, db_session: AsyncSession
    ) -> None:
        """An orphan stranded with another form goes back with its merged tag's form:
        the key refuses the logged form.

        Mutation: restore the logged ``previous_normalized_form`` in ``_undo_repair``
        (the update fails on ``fk_tag_aliases_tag_form``).
        """
        target = await seed_tag(db_session, "charlie kwux", raw_forms=("Charlie Kwux",))
        merged = await seed_tag(db_session, "delta kwux", merged_into=target)
        alias = await seed_alias_with_wrong_form(
            db_session,
            raw_form="Delta Kwux",
            normalized_form="delta kwux old",
            canonical_tag_id=merged,
        )
        await db_session.commit()
        service = tag_management_service()
        report = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )
        assert report.operation_id is not None

        await service.undo(db_session, report.operation_id)
        await db_session.commit()

        row = await db_session.get(TagAliasDB, alias, populate_existing=True)
        assert row is not None
        assert (row.canonical_tag_id, row.normalized_form) == (merged, "delta kwux")


# ---------------------------------------------------------------------------
# An undo whose original tag is gone fails cleanly (FR-012)
# ---------------------------------------------------------------------------


class TestUndoWithAMissingTag:
    async def test_the_api_answers_404_and_writes_nothing(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """A merge whose source tag was deleted since can't be undone; the API says so
        (404, RFC 7807) instead of a database error, and the aliases stay put.

        Entry point: ``POST /api/v1/canonical-tags/operations/{id}/undo``.
        Mutation: restore the foreign-key-only fallback in ``_undo_merge`` (the write
        fails at the database, a 500).
        """
        source = await seed_tag(db_session, "mike quux", raw_forms=("Mike Quux",))
        target = await seed_tag(db_session, "nova quux", raw_forms=("Nova Quux",))
        await db_session.commit()
        result = await tag_management_service().merge(
            db_session, ["mike quux"], "nova quux", actor=ACTOR
        )
        await db_session.commit()
        await db_session.execute(
            delete(CanonicalTagDB).where(CanonicalTagDB.id == source)
        )
        await db_session.commit()

        response = await api.post(
            f"/api/v1/canonical-tags/operations/{result.operation_id}/undo"
        )

        assert response.status_code == 404, response.text
        assert "not found" in response.json()["detail"]
        on_target = (
            await db_session.execute(
                select(TagAliasDB.raw_form).where(TagAliasDB.canonical_tag_id == target)
            )
        ).scalars()
        assert set(on_target) == {"Mike Quux", "Nova Quux"}


# ---------------------------------------------------------------------------
# The merge preview counts by the builders (FR-016)
# ---------------------------------------------------------------------------


class TestMergePreview:
    async def test_the_preview_equals_the_merge(self, db_session: AsyncSession) -> None:
        """Two tags sharing a video: the preview counts it once, as the merge does.

        Entry points: ``TagManagementService.merge_preview`` then ``merge``.
        Mutation: compute the preview's video count by summing the grouped per-tag
        counts (the shared video counts twice).
        """
        await seed_tag(db_session, "oscar quux", raw_forms=("Oscar Quux",))
        await seed_tag(db_session, "papa quux", raw_forms=("Papa Quux",))
        video_id = new_video_id()
        await seed_video(db_session, video_id)
        db_session.add_all(
            [
                VideoTagDBFactory(video_id=video_id, tag="Oscar Quux"),
                VideoTagDBFactory(video_id=video_id, tag="Papa Quux"),
            ]
        )
        await tag_videos(db_session, "Papa Quux", 1)
        await db_session.commit()
        service = tag_management_service()

        preview = await service.merge_preview(db_session, ["oscar quux"], "papa quux")
        result = await service.merge(
            db_session, ["oscar quux"], "papa quux", actor=ACTOR
        )
        await db_session.commit()

        assert (preview.resulting_alias_count, preview.resulting_video_count) == (2, 2)
        assert (result.new_alias_count, result.new_video_count) == (2, 2)


# ---------------------------------------------------------------------------
# The backfills follow a merge and recount (FR-010, FR-016, FR-017)
# ---------------------------------------------------------------------------


class TestBackfillsFollowMerges:
    @pytest.mark.parametrize("kind", ["full", "incremental"])
    async def test_a_raw_tag_folding_to_a_merged_form_lands_on_the_target(
        self, db_session: AsyncSession, kind: str
    ) -> None:
        """The new alias takes the merge target's id and form (G1), the target's counts
        equal a recount, and the merged tag's counts stay frozen (G3).

        Entry points: ``TagBackfillService.run_backfill`` and
        ``run_incremental_backfill``.
        Mutation: write the alias's own normalized form instead of the target's in
        ``_normalize_and_group`` (G1); separately, drop the active-only scope from
        ``_write_active_tag_count`` (the merged tag is rewritten).
        """
        target = await seed_tag(
            db_session, "romeo quux", raw_forms=("Romeo Quux",), video_count=1
        )
        await tag_videos(db_session, "Romeo Quux", 1)
        merged = await seed_tag(
            db_session,
            "sierra quux",
            raw_forms=("Sierra Quux",),
            alias_count=7,
            video_count=7,
            merged_into=target,
        )
        await tag_videos(db_session, "SIERRA QUUX", 1)  # unresolved: no alias yet
        await db_session.commit()

        service = TagBackfillService(TagNormalizationService())
        if kind == "full":
            await service.run_backfill(db_session)
        else:
            await service.run_incremental_backfill(db_session)

        alias = (
            await db_session.execute(
                select(TagAliasDB.canonical_tag_id, TagAliasDB.normalized_form)
                .where(TagAliasDB.raw_form == "SIERRA QUUX")
                .execution_options(populate_existing=True)
            )
        ).one()
        assert (alias.canonical_tag_id, alias.normalized_form) == (target, "romeo quux")
        stored = await stored_tag_counts(db_session, [target, merged])
        assert stored[merged] == (7, 7)
        assert stored[target] == (2, 2)
        await assert_tag_counts_equal_recount(db_session, [target])


# ---------------------------------------------------------------------------
# Undos that change a tag's status
# ---------------------------------------------------------------------------


class TestUndosKeepG1AndG3:
    async def test_undoing_a_deprecation_recounts_the_tag(
        self, db_session: AsyncSession
    ) -> None:
        """A deprecated tag's counts aren't maintained; when it becomes active again
        its counts are recounted (G3).

        Entry points: ``deprecate``, an alias added meanwhile (as the backfill can),
        then ``undo``.
        Mutation: remove the ``_recalculate_counts`` call in ``_undo_deprecate``.
        """
        tag = await seed_tag(db_session, "tango quux", raw_forms=("Tango Quux",))
        await db_session.commit()
        service = tag_management_service()
        result = await service.deprecate(db_session, "tango quux", actor=ACTOR)
        await db_session.commit()
        db_session.add(
            TagAliasDBFactory(
                raw_form="TANGO QUUX",
                normalized_form="tango quux",
                canonical_tag_id=tag,
            )
        )
        await tag_videos(db_session, "TANGO QUUX", 1)
        await db_session.commit()

        await service.undo(db_session, result.operation_id)
        await db_session.commit()

        assert (await stored_tag_counts(db_session, [tag]))[tag] == (2, 1)
        await assert_tag_counts_equal_recount(db_session, [tag])

    async def test_a_split_whose_original_was_merged_is_not_undone(
        self, db_session: AsyncSession
    ) -> None:
        """Undoing the split would put aliases back on a merged tag (G1) and rewrite
        its frozen counts (G3); it is refused, and nothing moves.

        Entry point: ``undo`` of a split whose original tag was merged since.
        Mutation: remove the merged-original check in ``_undo_split``.
        """
        await seed_tag(
            db_session, "uniform quux", raw_forms=("Uniform Quux", "Victor Quux")
        )
        await seed_tag(db_session, "whiskey quux", raw_forms=("Whiskey Quux",))
        await db_session.commit()
        service = tag_management_service()
        split = await service.split(
            db_session, "uniform quux", ["Victor Quux"], actor=ACTOR
        )
        await db_session.commit()
        await service.merge(db_session, ["uniform quux"], "whiskey quux", actor=ACTOR)
        await db_session.commit()
        before = await alias_forms(db_session, ["Victor Quux"])

        with pytest.raises(ValueError, match="has since been merged"):
            await service.undo(db_session, split.operation_id)
        await db_session.rollback()

        assert await alias_forms(db_session, ["Victor Quux"]) == before


# ---------------------------------------------------------------------------
# The composite key (FR-014; register G1)
# ---------------------------------------------------------------------------


class TestTagAliasKey:
    """``fk_tag_aliases_tag_form`` refuses an alias whose form differs from its tag's.

    The integration schema is built by ``create_all``, so the key is fully valid here;
    production gets it ``NOT VALID`` from the migration, which these tests reproduce
    with ``seed_alias_with_wrong_form``.
    """

    @pytest.mark.parametrize(
        "status", [TagStatus.ACTIVE.value, TagStatus.DEPRECATED.value]
    )
    async def test_a_mismatched_alias_is_refused(
        self, db_session: AsyncSession, status: str
    ) -> None:
        """Mutation: drop the key from ``TagAlias.__table_args__`` (it inserts)."""
        tag = await seed_tag(db_session, "xray quux", status=status)
        db_session.add(
            TagAliasDBFactory(
                raw_form="Xray Kwux", normalized_form="xray kwux", canonical_tag_id=tag
            )
        )
        with pytest.raises(IntegrityError, match="fk_tag_aliases_tag_form"):
            await db_session.flush()
        await db_session.rollback()

    async def test_an_update_that_mismatches_the_form_is_refused(
        self, db_session: AsyncSession
    ) -> None:
        """Re-pointing an alias without its form (as split once did) fails."""
        await seed_tag(db_session, "yankee quux", raw_forms=("Yankee Quux",))
        other = await seed_tag(db_session, "zulu quux")
        await db_session.commit()

        with pytest.raises(IntegrityError, match="fk_tag_aliases_tag_form"):
            await db_session.execute(
                update(TagAliasDB)
                .where(TagAliasDB.raw_form == "Yankee Quux")
                .values(canonical_tag_id=other)
            )
        await db_session.rollback()

    async def test_a_seeded_mismatch_still_takes_writes_to_other_columns(
        self, db_session: AsyncSession
    ) -> None:
        """Between the migration and the repair, production's mismatched rows keep
        working: Postgres re-checks a key only when one of its columns changes."""
        tag = await seed_tag(db_session, "alfa kwux")
        alias = await seed_alias_with_wrong_form(
            db_session,
            raw_form="Alfa Kwux",
            normalized_form="alfa quux",
            canonical_tag_id=tag,
        )
        await db_session.commit()

        await db_session.execute(
            update(TagAliasDB).where(TagAliasDB.id == alias).values(occurrence_count=5)
        )
        await db_session.commit()

        row = await db_session.get(TagAliasDB, alias, populate_existing=True)
        assert row is not None and row.occurrence_count == 5

    async def test_deleting_a_tag_still_cascades_to_its_aliases(
        self, db_session: AsyncSession
    ) -> None:
        tag = await seed_tag(db_session, "bravo kwux", raw_forms=("Bravo Kwux",))
        await db_session.commit()

        await db_session.execute(delete(CanonicalTagDB).where(CanonicalTagDB.id == tag))
        await db_session.commit()

        assert await alias_forms(db_session, ["Bravo Kwux"]) == set()


# ---------------------------------------------------------------------------
# repair-orphans: the G1 repair and the key's validation (FR-018 to FR-020, D2, D3)
# ---------------------------------------------------------------------------


async def alias_form_key_is_valid(session: AsyncSession) -> bool:
    """Read from the catalog directly, not through the repository's method of the same
    name: the service's ``already_valid`` branch uses that method, so asserting with
    it would test the code against itself."""
    valid: bool = (
        await session.execute(
            text(
                "SELECT convalidated FROM pg_constraint "
                "WHERE conname = 'fk_tag_aliases_tag_form'"
            )
        )
    ).scalar_one()
    return valid


async def alias_row(
    session: AsyncSession, alias_id: uuid.UUID
) -> tuple[uuid.UUID, str]:
    row = await session.get(TagAliasDB, alias_id, populate_existing=True)
    assert row is not None
    return row.canonical_tag_id, row.normalized_form


def planned(report: OrphanRepairReport) -> tuple[object, ...]:
    """What a repair does, field by field, without the run's own identity."""
    return (
        [
            (
                r.alias_id,
                r.kind,
                r.from_canonical_tag_id,
                r.to_canonical_tag_id,
                r.from_normalized_form,
                r.to_normalized_form,
            )
            for r in report.repaired
        ],
        [(s.alias_id, s.reason) for s in report.skipped],
        report.tags_recounted,
        report.violations,
    )


class TestRepairOrphans:
    async def _seed(self, session: AsyncSession) -> dict[str, uuid.UUID]:
        """One orphan, one orphan behind a merge chain (skipped, but carrying its
        merged tag's form, so it doesn't break the key), and two form mismatches, on
        an active and a deprecated tag."""
        target = await seed_tag(session, "quebec kwux", raw_forms=("Quebec Kwux",))
        merged = await seed_tag(
            session, "romeo kwux", raw_forms=("Romeo Kwux",), merged_into=target
        )
        chain_end = await seed_tag(session, "sierra kwux")
        chain_mid = await seed_tag(session, "tango kwux", merged_into=chain_end)
        chained = await seed_tag(
            session, "uniform kwux", raw_forms=("Uniform Kwux",), merged_into=chain_mid
        )
        active = await seed_tag(session, "victor kwux", raw_forms=("Victor Kwux",))
        deprecated = await seed_tag(
            session, "whiskey kwux", status=TagStatus.DEPRECATED.value
        )
        ids = {
            "target": target,
            "merged": merged,
            "chained": chained,
            "active": active,
            "deprecated": deprecated,
            "active_alias": await seed_alias_with_wrong_form(
                session,
                raw_form="Victor  Kwux",
                normalized_form="victor kwux old",
                canonical_tag_id=active,
            ),
            "deprecated_alias": await seed_alias_with_wrong_form(
                session,
                raw_form="Whiskey Kwux",
                normalized_form="whiskey kwux old",
                canonical_tag_id=deprecated,
            ),
        }
        orphan = await session.execute(
            select(TagAliasDB.id).where(TagAliasDB.raw_form == "Romeo Kwux")
        )
        ids["orphan"] = orphan.scalar_one()
        await session.commit()
        return ids

    async def test_dry_run_equals_the_real_run_and_a_second_run_changes_nothing(
        self, db_session: AsyncSession
    ) -> None:
        """Entry point: ``TagManagementService.repair_orphaned_aliases``, then ``undo``.

        Mutations: drop the form-fix SELECT (forms_fixed 0, the key not validated);
        don't exclude the plan's aliases from the dry run's violation count ("would
        validate" becomes "skipped_violations"); skip ``_validate_alias_form_key``
        (the key stays NOT VALID); undo form fixes too in ``_undo_repair`` (it
        reports 3 restored; writing the tag's current form back is otherwise a no-op).
        """
        ids = await self._seed(db_session)
        service = tag_management_service()
        assert not await alias_form_key_is_valid(db_session)

        dry = await service.repair_orphaned_aliases(
            db_session, dry_run=True, actor=ACTOR
        )

        assert (dry.repaired_count, dry.forms_fixed, dry.skipped_count) == (1, 2, 1)
        assert (dry.constraint, dry.tags_recounted, dry.operation_id) == (
            "would_validate",
            1,
            None,
        )
        assert await alias_row(db_session, ids["active_alias"]) == (
            ids["active"],
            "victor kwux old",
        ), "a dry run writes nothing"
        assert not await alias_form_key_is_valid(db_session)

        real = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )

        assert planned(real) == planned(dry)
        assert real.constraint == "validated" and real.operation_id is not None
        assert await alias_form_key_is_valid(db_session)
        assert await alias_row(db_session, ids["orphan"]) == (
            ids["target"],
            "quebec kwux",
        )
        assert await alias_row(db_session, ids["active_alias"]) == (
            ids["active"],
            "victor kwux",
        )
        assert await alias_row(db_session, ids["deprecated_alias"]) == (
            ids["deprecated"],
            "whiskey kwux",
        )
        await assert_tag_counts_equal_recount(db_session, [ids["target"]])

        again = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )

        assert (again.repaired, again.operation_id) == ([], None)
        assert [s.alias_id for s in again.skipped] == [s.alias_id for s in real.skipped]
        assert again.constraint == "already_valid"

        undone = await service.undo(db_session, real.operation_id)
        await db_session.commit()

        assert undone.details.startswith("Restored 1 alias(es)")
        assert "2 form fix(es) left in place" in undone.details
        assert await alias_row(db_session, ids["orphan"]) == (
            ids["merged"],
            "romeo kwux",
        )
        assert await alias_row(db_session, ids["active_alias"]) == (
            ids["active"],
            "victor kwux",
        )
        log = await db_session.get(
            TagOperationLogDB, real.operation_id, populate_existing=True
        )
        assert log is not None and log.rolled_back
        flags = {e["alias_id"]: e.get("restored") for e in log.rollback_data["aliases"]}
        assert flags == {
            str(ids["orphan"]): None,
            str(ids["active_alias"]): False,
            str(ids["deprecated_alias"]): False,
        }

    async def test_a_violation_it_cannot_fix_leaves_the_key_unvalidated(
        self, db_session: AsyncSession
    ) -> None:
        """An orphan behind a merge chain with another form can be neither moved nor
        given a form; the repair fixes the rest, reports it, and doesn't validate.

        Mutation: validate without counting the violations first (the validation
        fails, reported as ``failed`` instead).
        """
        ids = await self._seed(db_session)
        await seed_alias_with_wrong_form(
            db_session,
            raw_form="Uniform  Kwux",
            normalized_form="uniform kwux odd",
            canonical_tag_id=ids["chained"],
        )
        await db_session.commit()
        service = tag_management_service()

        dry = await service.repair_orphaned_aliases(
            db_session, dry_run=True, actor=ACTOR
        )
        real = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )

        assert (dry.constraint, dry.violations) == ("skipped_violations", 1)
        assert (real.constraint, real.violations) == ("skipped_violations", 1)
        assert planned(real) == planned(dry)
        assert real.forms_fixed == 2 and real.skipped_count == 2
        assert not await alias_form_key_is_valid(db_session)

    async def test_a_failed_validation_keeps_the_repairs(
        self, db_session: AsyncSession
    ) -> None:
        """Validation runs after the repair's commit, so its failure loses nothing."""
        ids = await self._seed(db_session)
        service = tag_management_service()
        service._canonical_tag_repo.validate_alias_form_key = AsyncMock(  # type: ignore[method-assign]
            side_effect=DBAPIError("ALTER TABLE ...", {}, Exception("boom"))
        )

        report = await service.repair_orphaned_aliases(
            db_session, dry_run=False, actor=ACTOR
        )

        assert report.constraint == "failed"
        assert await alias_row(db_session, ids["active_alias"]) == (
            ids["active"],
            "victor kwux",
        )
        assert not await alias_form_key_is_valid(db_session)


# ---------------------------------------------------------------------------
# recount: the G3 repair (FR-021, FR-022, D2, D3)
# ---------------------------------------------------------------------------


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


async def run_recount(session: AsyncSession, *, dry_run: bool) -> str:
    console = Console(record=True, width=250)
    await TagBackfillService(TagNormalizationService()).run_recount(
        session, dry_run=dry_run, console=console
    )
    return console.export_text()


class TestRecountRepair:
    async def test_dry_run_lists_what_the_real_run_writes_and_a_second_run_is_clean(
        self, db_session: AsyncSession
    ) -> None:
        """Entry point: ``TagBackfillService.run_recount``.

        Mutations: print "Total updated: 0" again for an empty write (the second
        run's message); drop the active-only filter from the dry run's current
        counts (it lists the merged tag).
        """
        under = await seed_tag(
            db_session,
            "xray kwux",
            raw_forms=("Xray Kwux", "xray-kwux"),
            alias_count=1,
        )
        await tag_videos(db_session, "Xray Kwux", 1)
        over = await seed_tag(
            db_session,
            "yankee kwux",
            raw_forms=("Yankee Kwux",),
            alias_count=5,
            video_count=7,
        )
        to_zero = await seed_tag(db_session, "zulu kwux", alias_count=3)
        correct = await seed_tag(db_session, "alfa kwux", raw_forms=("Alfa Kwux",))
        frozen = await seed_tag(
            db_session, "bravo kwux", alias_count=4, video_count=5, merged_into=correct
        )
        await db_session.commit()
        before = await stored_tag_counts(
            db_session, [under, over, to_zero, correct, frozen]
        )

        dry = await run_recount(db_session, dry_run=True)

        listed = {uuid.UUID(m) for m in _UUID.findall(dry)}
        assert listed == {under, over, to_zero}
        assert (
            await stored_tag_counts(db_session, [under, over, to_zero, correct, frozen])
            == before
        ), "a dry run writes nothing"

        real = await run_recount(db_session, dry_run=False)

        assert f"Total updated: {len(listed)}" in real
        after = await stored_tag_counts(
            db_session, [under, over, to_zero, correct, frozen]
        )
        assert {t for t in after if after[t] != before[t]} == listed
        assert after == {
            under: (2, 1),
            over: (1, 0),
            to_zero: (0, 0),
            correct: (1, 0),
            frozen: (4, 5),
        }

        assert "All counts are correct." in await run_recount(db_session, dry_run=False)
        assert "All counts are correct." in await run_recount(db_session, dry_run=True)


# ---------------------------------------------------------------------------
# The API keeps a key refusal's text out of its response (FR-023a)
# ---------------------------------------------------------------------------


class TestApiKeyRefusalBody:
    @pytest.mark.parametrize(
        ("method", "path", "body"),
        [
            (
                "merge",
                "/api/v1/canonical-tags/merge",
                {
                    "source_normalized_forms": ["alpha"],
                    "target_normalized_form": "beta",
                },
            ),
            (
                "undo",
                "/api/v1/canonical-tags/operations/12345678-1234-5678-1234-567812345678/undo",
                None,
            ),
        ],
    )
    async def test_the_500_body_is_generic(
        self, db_session: AsyncSession, method: str, path: str, body: object
    ) -> None:
        """A router seam test, not a reproduction: no correct writer can make the key
        refuse a write, so the service is mocked. It shows no router catches the error
        before the generic handler, so the alias form in the database's message
        reaches the log only."""
        form = "charlie kwux placeholder"
        service = AsyncMock()
        getattr(service, method).side_effect = IntegrityError(
            "UPDATE tag_aliases ...",
            {},
            Exception(
                f'violates foreign key constraint "fk_tag_aliases_tag_form" ({form})'
            ),
        )

        async def _get_db() -> AsyncIterator[AsyncSession]:
            yield db_session

        app.dependency_overrides[get_db] = _get_db
        app.dependency_overrides[get_tag_management_service] = lambda: service
        try:
            with patch("chronovista.api.deps.youtube_oauth") as oauth:
                oauth.is_authenticated.return_value = True
                transport = ASGITransport(app=app, raise_app_exceptions=False)
                async with AsyncClient(
                    transport=transport, base_url="http://test"
                ) as c:
                    response = await c.post(path, json=body)
        finally:
            app.dependency_overrides.pop(get_db, None)
            app.dependency_overrides.pop(get_tag_management_service, None)

        assert response.status_code == 500
        assert response.json()["detail"] == "An unexpected error occurred"
        assert form not in response.text
