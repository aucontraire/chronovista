"""Behavioural tests for every entity-counter PRODUCER (Feature 121, register C3).

A *counter producer* is any code path that changes the inputs of the stored-counter rule
(``_mention_counts_toward_totals``): a mention row added, removed or re-pointed, or an
entity's visible names changed. Each must recount the entities it affected with
``EntityMentionRepository.update_entity_counters``, in the same transaction as the write
and before its commit (FR-002). Each test drives one producer through its real entry
point and asserts the affected entities' stored ``mention_count`` / ``video_count``
equal a recount by the shared builder (FR-004, SC-003). Where the builder is also the code under
test's source, the test pins the expected values too, so the two can't agree by being
wrong together.

The ``Mutation`` line in each docstring names the change that turns the test red.

Everything is synthetic: placeholder names and generated video ids.
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import CanonicalTag as CanonicalTagDB
from chronovista.db.models import EntityAlias as EntityAliasDB
from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import EntityOperationLog as EntityOperationLogDB
from chronovista.db.models import EntityPairProximity as EntityPairProximityDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import Video as VideoDB
from chronovista.models.enums import (
    CorrectionType,
    DownloadReason,
    EntityType,
    TranscriptType,
)
from chronovista.models.video_transcript import VideoTranscriptCreate
from chronovista.repositories.entity_mention_repository import (
    EntityMentionRepository,
    _entity_counter_recount,
)
from chronovista.repositories.video_transcript_repository import (
    VideoTranscriptRepository,
)
from chronovista.services.batch_correction_service import BatchCorrectionService
from chronovista.services.entity_mention_scan_service import EntityMentionScanService
from tests.factories.entity_association_orm_factory import CanonicalTagDBFactory
from tests.factories.mention_world import (
    A_NAME,
    B_NAME,
    GARBLE,
    World,
    add_alias,
    alias_occurrences,
    batch_service,
    correct,
    curation_service,
    invoke_cli,
    is_current,
    make_entity,
    new_batch_id,
    place,
    scan,
    scope_state,
    seed_tag_link_world,
    seed_world,
    session_factory,
    set_text,
    settle,
    tag_management_service,
)
from tests.factories.proximity_seed import seed_mention

pytestmark = pytest.mark.asyncio

ACTOR = "test:counter-producer"
NICK = "Zeta Nik"
TAG_NAME = "Plinth Varrow"
TAG_FORM = "plinth varrow"


# ---------------------------------------------------------------------------
# Observation helpers
# ---------------------------------------------------------------------------


async def stored_counts(
    session: AsyncSession, entity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, int]]:
    rows = await session.execute(
        select(NamedEntityDB.id, NamedEntityDB.mention_count, NamedEntityDB.video_count)
        .where(NamedEntityDB.id.in_(entity_ids))
        .execution_options(populate_existing=True)
    )
    return {r.id: (r.mention_count, r.video_count) for r in rows}


async def assert_counts_equal_recount(
    session: AsyncSession, entity_ids: list[uuid.UUID]
) -> None:
    """Each entity's stored counters equal the shared recount (0 when it has none)."""
    recount = _entity_counter_recount(entity_ids)
    expected = {
        row.entity_id: (row.mention_count, row.video_count)
        for row in await session.execute(select(recount))
    }
    stored = await stored_counts(session, entity_ids)
    for entity_id in entity_ids:
        want = expected.get(entity_id, (0, 0))
        assert stored.get(entity_id) == want, (
            f"entity {entity_id}: stored (mention_count, video_count) "
            f"{stored.get(entity_id)} != recount {want}"
        )


async def alias_count(session: AsyncSession, name: str) -> int:
    """The stored ``occurrence_count`` of the one alias with this name."""
    alias_id = (
        await session.execute(
            select(EntityAliasDB.id).where(EntityAliasDB.alias_name == name)
        )
    ).scalar_one()
    return await alias_occurrences(session, alias_id)


async def _pairs_of(session: AsyncSession, entity_id: uuid.UUID) -> int:
    return len(
        (
            await session.execute(
                select(EntityPairProximityDB.id).where(
                    or_(
                        EntityPairProximityDB.entity_a_id == entity_id,
                        EntityPairProximityDB.entity_b_id == entity_id,
                    )
                )
            )
        ).all()
    )


async def recount_now(session: AsyncSession, entity_ids: list[uuid.UUID]) -> None:
    """Bring the seeded entities' stored counters to their recount (the baseline)."""
    await EntityMentionRepository().update_entity_counters(session, entity_ids)
    await session.commit()


async def assert_seen(
    api: AsyncClient, entity_id: uuid.UUID, mention_count: int
) -> None:
    """The entity page shows the stored mention count.

    The detail and list endpoints both read ``named_entities.mention_count``; their
    ``video_count`` is the live association total, so the stored ``video_count`` is
    checked against the recount instead.
    """
    response = await api.get(f"/api/v1/entities/{entity_id}")
    assert response.status_code == 200, response.text
    assert response.json()["data"]["mention_count"] == mention_count


async def nick_world(session: AsyncSession, *, alias: str | None) -> World:
    """A mention of A reading NICK, A's extra alias if any, and counters at recount."""
    world = await seed_world(session, a_mention_text=NICK)
    if alias is not None:
        await add_alias(session, world.a, alias)
    await recount_now(session, [world.a])
    return world


async def _classified_entity_with_a_mention(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[World, uuid.UUID, uuid.UUID]:
    """A tag classified to a NEW entity, which then gets a mention next to B's.

    Returns ``(world, created_entity_id, classify_operation_id)``. The world's scopes
    are settled (current), and the new entity has a proximity pair with B.
    """
    world = await seed_world(session)
    session.add(
        CanonicalTagDBFactory(
            canonical_form=TAG_NAME, normalized_form=TAG_FORM, entity_type=None
        )
    )
    await session.flush()
    result = await tag_management_service().classify(
        session, TAG_FORM, EntityType.PERSON, actor=ACTOR
    )
    assert result.entity_created, "classify must create a new entity here"
    tag = (
        await session.execute(
            select(CanonicalTagDB).where(CanonicalTagDB.normalized_form == TAG_FORM)
        )
    ).scalar_one()
    assert tag.entity_id is not None
    created = uuid.UUID(str(tag.entity_id))
    await seed_mention(
        session,
        entity_id=created,
        video_id=world.video_id,
        language_code="en",
        segment_id=world.seg_a["en"],
        mention_text=TAG_NAME,
    )
    await session.commit()
    await settle(session, monkeypatch, world)
    assert await _pairs_of(session, created) > 0, "precondition: a pair to cascade"
    return world, created, result.operation_id


async def _assert_entity_gone_and_scope_stale(
    session: AsyncSession, world: World, entity_id: uuid.UUID
) -> None:
    assert (
        await session.get(NamedEntityDB, entity_id, populate_existing=True)
    ) is None, "the entity should be deleted"
    remaining = (
        await session.execute(
            select(EntityMentionDB.id).where(EntityMentionDB.entity_id == entity_id)
        )
    ).all()
    assert remaining == [], "the entity's mentions should cascade with it"
    assert await _pairs_of(session, entity_id) == 0, "its proximity rows should cascade"
    state = await scope_state(session, world.video_id, "en")
    assert not is_current(state), "the scope must be marked stale before the delete"


# ---------------------------------------------------------------------------
# Entity deletes (FR-005a, research R3)
# ---------------------------------------------------------------------------


class TestEntityDeleteWithMentions:
    """The deleting branch of two counter producers (classify, undo-classify).

    The deleted entity has no counter left to check; what can go wrong is the delete
    itself (FR-005a) and the scope it must mark stale first (P1).
    """

    async def test_undo_classify_deletes_an_entity_that_has_mentions(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Undoing a classify removes the entity it created, even after a scan.

        Entry point: ``TagManagementService.undo`` (the CREATE operation).
        Mutation: drop ``passive_deletes=True`` from ``NamedEntity.mentions`` (the delete
        fails); remove the scope invalidation, or move it after the delete (the scope
        selection reads the entity's mentions, gone by then, so the scope stays current).
        """
        world, created, operation_id = await _classified_entity_with_a_mention(
            db_session, monkeypatch
        )

        await tag_management_service().undo(db_session, operation_id)
        await db_session.commit()

        await _assert_entity_gone_and_scope_stale(db_session, world, created)

    async def test_reclassify_with_force_replaces_an_entity_that_has_mentions(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``classify --force`` deletes the previous user-created entity and its mentions.

        Entry point: ``TagManagementService.classify(force=True)``.
        Mutation: as above, in the ``force`` branch.
        """
        world, created, _operation_id = await _classified_entity_with_a_mention(
            db_session, monkeypatch
        )

        await tag_management_service().classify(
            db_session, TAG_FORM, EntityType.ORGANIZATION, force=True, actor=ACTOR
        )
        await db_session.commit()

        await _assert_entity_gone_and_scope_stale(db_session, world, created)


# ---------------------------------------------------------------------------
# Visible-name producers (FR-006): each path, then what a user sees
# ---------------------------------------------------------------------------


class TestVisibleNameProducers:
    async def test_api_alias_create(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """A new alias makes the entity's existing mentions of that text count.

        Entry point: ``POST /api/v1/entities/{id}/aliases``.
        Mutation: remove the ``update_entity_counters`` call in ``create_entity_alias``.
        """
        world = await seed_world(
            db_session, languages=("en", "fr"), a_mention_text=NICK
        )
        await db_session.commit()
        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)

        response = await api.post(
            f"/api/v1/entities/{world.a}/aliases", json={"alias_name": NICK}
        )

        assert response.status_code == 201, response.text
        # One mention per language, both in the one video.
        assert (await stored_counts(db_session, [world.a]))[world.a] == (2, 1)
        assert await alias_count(db_session, NICK) == 2
        assert response.json()["data"]["occurrence_count"] == 2
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 2)

    async def test_api_alias_rename(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Renaming an alias to the mention's text makes the mention count.

        Entry point: ``PATCH /api/v1/entities/{id}/aliases/{alias_id}``.
        Mutation: remove the ``update_entity_counters`` call in ``update_entity_alias``.
        """
        world = await nick_world(db_session, alias="Zeta Nikk")
        alias_id = (
            await db_session.execute(
                select(EntityAliasDB.id).where(EntityAliasDB.alias_name == "Zeta Nikk")
            )
        ).scalar_one()
        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)

        response = await api.patch(
            f"/api/v1/entities/{world.a}/aliases/{alias_id}",
            json={"alias_name": NICK},
        )

        assert response.status_code == 200, response.text
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        assert await alias_count(db_session, NICK) == 1
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 1)

    async def test_cli_add_alias(
        self,
        api: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Adding an alias from the CLI makes the mention count.

        Entry point: ``chronovista entities add-alias``.
        Mutation: remove the ``update_entity_counters`` call in ``add_alias._run``.
        """
        world = await nick_world(db_session, alias=None)

        await invoke_cli(
            monkeypatch, db_session, ["add-alias", A_NAME, "--alias", NICK]
        )

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        assert await alias_count(db_session, NICK) == 1
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 1)

    async def test_cli_remove_alias(
        self,
        api: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The mention stays but its text is no longer a name, so it stops counting.

        Entry point: ``chronovista entities remove-alias``.
        Mutation: remove the ``update_entity_counters`` call in ``remove_alias._run``.
        """
        world = await nick_world(db_session, alias=NICK)
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)

        await invoke_cli(
            monkeypatch, db_session, ["remove-alias", A_NAME, "--alias", NICK]
        )

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 0)

    async def test_cli_edit_alias_rename(
        self,
        api: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Renaming an alias from the CLI makes the mention count.

        Entry point: ``chronovista entities edit-alias --new-name``.
        Mutation: remove the ``update_entity_counters`` call in ``edit_alias._run``.
        """
        world = await nick_world(db_session, alias="Zeta Nikk")

        await invoke_cli(
            monkeypatch,
            db_session,
            ["edit-alias", A_NAME, "--alias", "Zeta Nikk", "--new-name", NICK],
        )

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        assert await alias_count(db_session, NICK) == 1
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 1)

    async def test_entity_rename_and_its_undo(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """The canonical name is a visible name: renaming un-counts old-name mentions,
        and undoing the rename counts them again.

        Entry points: ``EntityCurationService.update_entity`` then ``undo_operation``.
        Mutation: remove the ``update_entity_counters`` call in ``update_entity``;
        separately, the one in ``undo_operation``'s name restore.
        """
        world = await seed_world(db_session, a_alias=False)
        await recount_now(db_session, [world.a])
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        service = curation_service()

        await service.update_entity(
            db_session, world.a, canonical_name="Wexford Plinth", actor=ACTOR
        )
        await db_session.commit()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)
        await assert_seen(api, world.a, 0)

        op_id = (
            await db_session.execute(
                select(EntityOperationLogDB.id).where(
                    EntityOperationLogDB.entity_id == world.a,
                    EntityOperationLogDB.operation_type == "update",
                )
            )
        ).scalar_one()
        await service.undo_operation(db_session, op_id, actor=ACTOR)
        await db_session.commit()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 1)

    async def test_alias_delete_undo(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Undoing an alias deletion restores the alias and its mentions.

        The order (restore, then scopes, then recount) is the parity guard's to check.

        Entry point: ``EntityCurationService.undo_operation`` on an ``alias_delete``.
        Mutation: remove the ``update_entity_counters`` call in ``_undo_alias_delete``.
        """
        world = await nick_world(db_session, alias=NICK)
        service = curation_service()
        entity = await db_session.get(NamedEntityDB, world.a)
        alias = (
            await db_session.execute(
                select(EntityAliasDB).where(
                    EntityAliasDB.entity_id == world.a,
                    EntityAliasDB.alias_name == NICK,
                )
            )
        ).scalar_one()
        assert entity is not None
        _removed, op_id = await service.delete_alias(
            db_session, entity=entity, alias=alias, actor=ACTOR
        )
        await db_session.commit()
        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)

        await service.undo_operation(db_session, op_id, actor=ACTOR)
        await db_session.commit()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 1)

    async def test_classify_link_and_its_undo(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Classify links a tag to an existing entity and adds an alias; undo removes it
        (the world is described in ``seed_tag_link_world``).

        Entry points: ``TagManagementService.classify`` then ``undo``.
        Mutation: remove the ``update_entity_counters`` call after classify's alias
        create; separately, the one in ``_undo_classify``.
        """
        world = await seed_tag_link_world(db_session)
        await recount_now(db_session, [world.a])
        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)

        result = await tag_management_service().classify(
            db_session, "zeta quux", EntityType.PERSON, actor=ACTOR
        )
        await db_session.commit()

        assert not result.entity_created, "classify must link, not create"
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        assert await alias_count(db_session, "Zeta Quux") == 1
        await assert_seen(api, world.a, 1)

        await tag_management_service().undo(db_session, result.operation_id)
        await db_session.commit()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)
        await assert_counts_equal_recount(db_session, [world.a])
        await assert_seen(api, world.a, 0)


class TestManualLinkRecounts:
    async def test_linking_and_unlinking_a_video_updates_the_alias_count(
        self, db_session: AsyncSession
    ) -> None:
        """A manual link is a mention reading the entity's name, so its alias of that
        name counts it at once, not at the next scan.

        Entry points: ``create_manual_association``, ``delete_manual_association``.
        Mutation: remove either one's ``update_alias_counters`` call.
        """
        world = await seed_world(db_session, a_mentioned=False)
        await db_session.commit()
        repo = EntityMentionRepository()

        await repo.create_manual_association(db_session, world.video_id, world.a)
        assert await alias_count(db_session, A_NAME) == 1
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)

        await repo.delete_manual_association(db_session, world.video_id, world.a)
        assert await alias_count(db_session, A_NAME) == 0
        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)


class TestVisibleNameEdges:
    async def test_a_failed_alias_rename_rolls_back_with_its_recount(
        self,
        api: AsyncClient,
        db_session: AsyncSession,
    ) -> None:
        """The recount runs in the rename's transaction and rolls back with it.

        Mutation: remove the ``update_entity_counters`` call in ``update_entity_alias``
        (the in-transaction (1, 1) is never reached).
        """
        world = await nick_world(db_session, alias="Zeta Nikk")
        alias_id = (
            await db_session.execute(
                select(EntityAliasDB.id).where(EntityAliasDB.alias_name == "Zeta Nikk")
            )
        ).scalar_one()

        async def _refuse() -> None:
            raise RuntimeError("commit refused")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(db_session, "commit", _refuse)
            with pytest.raises(RuntimeError):
                await api.patch(
                    f"/api/v1/entities/{world.a}/aliases/{alias_id}",
                    json={"alias_name": NICK},
                )
            assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await db_session.rollback()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)
        names = (
            await db_session.execute(
                select(EntityAliasDB.alias_name).where(
                    EntityAliasDB.entity_id == world.a
                )
            )
        ).scalars()
        assert NICK not in set(names), "the rename rolled back too"

    async def test_an_alias_on_one_entity_recounts_only_that_entity(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Only the entity whose names changed is recounted.

        Mutation: recount every entity in ``create_entity_alias`` (the other entity's
        deliberately stale counters are rewritten).
        """
        world = await nick_world(db_session, alias=None)
        other = await make_entity(db_session, "Quilt Nimbus")
        await db_session.execute(
            update(NamedEntityDB)
            .where(NamedEntityDB.id == other)
            .values(mention_count=5, video_count=5)
        )
        await db_session.commit()

        response = await api.post(
            f"/api/v1/entities/{world.a}/aliases", json={"alias_name": NICK}
        )

        assert response.status_code == 201, response.text
        assert (await stored_counts(db_session, [other]))[other] == (5, 5)
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)

    async def test_a_case_only_rename_leaves_the_counts(
        self, api: AsyncClient, db_session: AsyncSession
    ) -> None:
        """Visible names compare folded, so a case change counts the same mentions.

        No ``Mutation`` line: this tests the counting rule, not the producer.
        """
        world = await nick_world(db_session, alias=NICK.lower())
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        alias_id = (
            await db_session.execute(
                select(EntityAliasDB.id).where(
                    EntityAliasDB.entity_id == world.a,
                    EntityAliasDB.alias_name == NICK.lower(),
                )
            )
        ).scalar_one()

        response = await api.patch(
            f"/api/v1/entities/{world.a}/aliases/{alias_id}",
            json={"alias_name": NICK.upper()},
        )

        assert response.status_code == 200, response.text
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)


# ---------------------------------------------------------------------------
# Transcript re-download (FR-007, register T3)
# ---------------------------------------------------------------------------


async def redownload(
    session: AsyncSession, video_id: str, snippets: list[dict[str, object]]
) -> None:
    """Re-download the English transcript with new snippets.

    Every entry point (``sync transcripts --force`` and both API downloads) writes
    through ``create_or_update``, the only caller of the segment rewrite, so this
    drives the producer itself.
    """
    await VideoTranscriptRepository().create_or_update(
        session,
        VideoTranscriptCreate(
            video_id=video_id,
            language_code="en",
            transcript_text="replacement transcript",
            transcript_type=TranscriptType.MANUAL,
            download_reason=DownloadReason.USER_REQUEST,
        ),
        raw_transcript_data={"snippets": snippets, "source": "youtube_transcript_api"},
    )


class TestRedownloadRecounts:
    @pytest.mark.parametrize(
        "snippets",
        [[{"text": "replacement", "start": 0.0, "duration": 2.0}], []],
        ids=["new-segments", "no-segments"],
    )
    async def test_the_entities_whose_mentions_go_are_recounted(
        self,
        api: AsyncClient,
        db_session: AsyncSession,
        snippets: list[dict[str, object]],
    ) -> None:
        """A re-download cascades every mention on the old segments away, including one
        that spans two of them; the entities are recounted in the same transaction.

        Entry point: ``VideoTranscriptRepository.create_or_update`` with raw data.
        Mutation: remove the ``update_entity_counters`` call in
        ``create_or_update``; separately, collect the entities after the rewrite
        instead of before (nothing is left to collect).
        """
        world = await seed_world(db_session)
        await place(
            db_session,
            entity_id=world.a,
            video_id=world.video_id,
            segment_id=world.seg_a["en"],
            start=0,
            mention_text=A_NAME,
            end_segment_id=world.seg_b["en"],
        )
        await recount_now(db_session, [world.a, world.b])
        assert await stored_counts(db_session, [world.a, world.b]) == {
            world.a: (2, 1),
            world.b: (1, 1),
        }

        await redownload(db_session, world.video_id, snippets)
        await db_session.commit()

        assert await stored_counts(db_session, [world.a, world.b]) == {
            world.a: (0, 0),
            world.b: (0, 0),
        }
        await assert_counts_equal_recount(db_session, [world.a, world.b])
        await assert_seen(api, world.a, 0)

    async def test_a_corrected_transcript_is_refused_and_counts_stay(
        self, db_session: AsyncSession
    ) -> None:
        """Corrections are protected by ``ON DELETE RESTRICT``: the segment delete is
        refused before anything is recounted, and the counts are unchanged."""
        world = await seed_world(db_session)
        await set_text(db_session, world.seg_a["en"], f"we saw {A_NAME} today")
        await correct(db_session, world.seg_a["en"], "today", "yesterday")
        await recount_now(db_session, [world.a, world.b])
        before = await stored_counts(db_session, [world.a, world.b])

        with pytest.raises(IntegrityError):
            await redownload(
                db_session,
                world.video_id,
                [{"text": "replacement", "start": 0.0, "duration": 2.0}],
            )
        await db_session.rollback()

        assert await stored_counts(db_session, [world.a, world.b]) == before


# ---------------------------------------------------------------------------
# US6: batch paths recount before the commit that makes a mention change durable
# ---------------------------------------------------------------------------


class _AfterTheCommit(RuntimeError):
    pass


async def _fail(*_: object, **__: object) -> int:
    raise _AfterTheCommit("failure after the first commit")


def _fail_on_progress(_: int) -> None:
    raise _AfterTheCommit("failure after the first commit")


class TestBatchRecountsBeforeCommit:
    """FR-008: a failure after a batch's first commit leaves the committed mentions
    counted. Before Feature 121 the recount ran after the loop, so it never ran."""

    async def test_a_cross_segment_chunk_counts_its_spans_before_it_commits(
        self, db_session: AsyncSession
    ) -> None:
        """The span's chunk commits, then alias registration fails.

        Mutation: move the chunk's recount after its commit (or back to Step 5).
        """
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text="we saw Zita",
            b_segment_text=f"Quuks then {B_NAME} replied",
        )
        await recount_now(db_session, [world.a, world.b])

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                BatchCorrectionService, "_record_asr_alias_for_batch_replacement", _fail
            )
            with pytest.raises(_AfterTheCommit):
                await batch_service().apply_to_segments(
                    db_session,
                    pattern="Zita Quuks",
                    replacement=A_NAME,
                    segment_ids=[world.seg_a["en"]],
                    correction_type=CorrectionType.PROPER_NOUN,
                    auto_rebuild=False,
                    entity_id=world.a,
                    batch_id=new_batch_id(),
                    cross_segment=True,
                )
        await db_session.rollback()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await assert_counts_equal_recount(db_session, [world.a, world.b])

    @pytest.mark.parametrize("mode", ["batch_id", "pattern"])
    async def test_a_batch_revert_counts_its_deletes_before_its_first_commit(
        self, db_session: AsyncSession, mode: str
    ) -> None:
        """The revert's first chunk commits, then the run fails (here, its progress
        callback). Both branches delete the batch's mentions before that commit.

        Mutation: move either branch's recount back after ``_process_in_batches``.
        """
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"we saw {GARBLE} here",
            b_segment_text=f"then {B_NAME} replied",
        )
        await recount_now(db_session, [world.a, world.b])
        batch_id = new_batch_id()
        service = batch_service()
        await service.apply_to_segments(
            db_session,
            pattern=GARBLE,
            replacement=A_NAME,
            segment_ids=[world.seg_a["en"]],
            correction_type=CorrectionType.PROPER_NOUN,
            auto_rebuild=False,
            entity_id=world.a,
            batch_id=batch_id,
        )
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)

        with pytest.raises(_AfterTheCommit):
            if mode == "batch_id":
                await service.batch_revert(
                    db_session, batch_id=batch_id, progress_callback=_fail_on_progress
                )
            else:
                await service.batch_revert(
                    db_session,
                    pattern=A_NAME,
                    video_ids=[world.video_id],
                    progress_callback=_fail_on_progress,
                )
        await db_session.rollback()

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)
        await assert_counts_equal_recount(db_session, [world.a, world.b])


class TestScanAndCorrectionRecounts:
    """Producers whose counts no other test pins on their own."""

    async def test_a_cross_segment_scan_counts_its_spanning_mention(
        self, db_session: AsyncSession
    ) -> None:
        """A name split over a segment boundary is found only by the span pass, so the
        per-segment pass recounts nothing for it.

        Entry point: ``EntityMentionScanService.scan`` (cross-segment path).
        Mutation: remove the ``update_entity_counters`` call in ``_scan_cross_segment``.
        """
        first, second = A_NAME.split(" ")
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"the guest is {first}",
            b_segment_text=f"{second} is speaking",
        )
        await recount_now(db_session, [world.a])

        await scan(db_session, world.video_id, [world.a], full=False)

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await assert_counts_equal_recount(db_session, [world.a])

    async def test_an_entity_aware_correction_counts_its_mention(
        self, db_session: AsyncSession
    ) -> None:
        """Entry point: ``BatchCorrectionService.apply_to_segments(entity_id=...)``.
        Mutation: remove Step 3a's ``update_entity_counters`` call."""
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"we saw {GARBLE} here",
            b_segment_text=f"then {B_NAME} replied",
        )
        await recount_now(db_session, [world.a])

        await batch_service().apply_to_segments(
            db_session,
            pattern=GARBLE,
            replacement=A_NAME,
            segment_ids=[world.seg_a["en"]],
            correction_type=CorrectionType.PROPER_NOUN,
            auto_rebuild=False,
            entity_id=world.a,
            batch_id=new_batch_id(),
        )

        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)
        await assert_counts_equal_recount(db_session, [world.a])


class TestFullRescanOfOneVideo:
    """A full rescan of named videos recounts what those videos hold, not the library.

    A video page's Scan button runs this over every entity. With no recount at the end,
    each batch's own recount is all that keeps the counters right. ``DRIFTED`` marks a
    counter that only a recount would change.
    """

    DRIFTED = 99

    async def _full_scan(
        self, session: AsyncSession, source: str, video_ids: list[str] | None
    ) -> None:
        service = EntityMentionScanService(session_factory=session_factory(session))
        if source == "transcript":
            await service.scan(video_ids=video_ids, full_rescan=True)
        else:
            await service.scan_metadata(
                sources=[source], video_ids=video_ids, full_rescan=True
            )

    async def _put_text(
        self, session: AsyncSession, world: World, source: str, text: str
    ) -> None:
        if source == "transcript":
            await set_text(session, world.seg_a["en"], text)
        else:
            await session.execute(
                update(VideoDB)
                .where(VideoDB.video_id == world.video_id)
                .values(title=text)
            )
            await session.commit()

    async def _world_with_text(
        self, session: AsyncSession, source: str, text: str
    ) -> World:
        world = await seed_world(
            session,
            a_mentioned=False,
            a_segment_text="nobody is named here",
            b_segment_text="nor here",
        )
        await self._put_text(session, world, source, text)
        return world

    @pytest.mark.parametrize("source", ["transcript", "title"])
    async def test_only_a_library_scan_recounts_entities_the_video_lacks(
        self, db_session: AsyncSession, source: str
    ) -> None:
        """Mutation: drop the ``video_ids is None`` condition from either final recount."""
        world = await self._world_with_text(db_session, source, f"we met {A_NAME}")
        absent = await make_entity(db_session, "Quillon Absent")
        await db_session.execute(
            update(NamedEntityDB)
            .where(NamedEntityDB.id == absent)
            .values(mention_count=self.DRIFTED)
        )
        await db_session.commit()

        await self._full_scan(db_session, source, [world.video_id])
        counts = await stored_counts(db_session, [world.a, absent])
        assert counts[world.a] == (1, 1)
        assert counts[absent][0] == self.DRIFTED

        await self._full_scan(db_session, source, None)
        assert (await stored_counts(db_session, [absent]))[absent] == (0, 0)

    @pytest.mark.parametrize("source", ["transcript", "title"])
    async def test_an_entity_that_loses_its_last_mention_is_counted_at_zero(
        self, db_session: AsyncSession, source: str
    ) -> None:
        """Mutation: drop the deleted rows' entities from the batch's recount."""
        world = await self._world_with_text(db_session, source, f"we met {A_NAME}")
        await self._full_scan(db_session, source, [world.video_id])
        assert (await stored_counts(db_session, [world.a]))[world.a] == (1, 1)

        await self._put_text(db_session, world, source, "nobody at all")
        await self._full_scan(db_session, source, [world.video_id])

        assert (await stored_counts(db_session, [world.a]))[world.a] == (0, 0)

    async def test_a_name_lost_from_the_description_alone_is_uncounted(
        self, db_session: AsyncSession
    ) -> None:
        """The Scan button sends title and description together.

        Mutation: collect the deleted rows' entities for the first source only.
        """
        world = await self._world_with_text(db_session, "title", "nobody is named")
        service = EntityMentionScanService(session_factory=session_factory(db_session))
        for description, expected in ((f"with {A_NAME}", (1, 1)), ("alone", (0, 0))):
            await db_session.execute(
                update(VideoDB)
                .where(VideoDB.video_id == world.video_id)
                .values(description=description)
            )
            await db_session.commit()

            await service.scan_metadata(
                sources=["title", "description"],
                video_ids=[world.video_id],
                full_rescan=True,
            )

            assert (await stored_counts(db_session, [world.a]))[world.a] == expected

    async def test_a_name_inside_another_entitys_split_name_is_uncounted(
        self, db_session: AsyncSession
    ) -> None:
        """The per-segment pass counts the short name; the span pass then removes it.

        Mutation: drop the suppressed rows' entities from the span pass's recount.
        """
        first, second = A_NAME.split(" ")
        world = await seed_world(
            db_session,
            a_mentioned=False,
            a_segment_text=f"the guest is {first}",
            b_segment_text=f"{second} is speaking",
        )
        short = await make_entity(db_session, second)
        await db_session.commit()

        await self._full_scan(db_session, "transcript", [world.video_id])

        counts = await stored_counts(db_session, [world.a, short])
        assert counts == {world.a: (1, 1), short: (0, 0)}
        assert await alias_count(db_session, second) == 0
