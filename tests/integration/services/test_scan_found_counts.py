"""What a scan reports it FOUND (#481): each entity and video once, written or not.

The Scan buttons run a full rescan of the transcript, the title and the description, and
show ``unique_entities`` or ``unique_videos``. Each test goes through ``_dispatch_scan``,
as they do. Names are placeholders.
"""

from __future__ import annotations

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.api.routers.entity_mentions import _dispatch_scan
from chronovista.db.models import Video as VideoDB
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    ScanResult,
)
from tests.factories.mention_world import (
    A_NAME,
    GARBLE,
    World,
    correct,
    place,
    seed_world,
    session_factory,
)

pytestmark = pytest.mark.asyncio

FIRST, SECOND = A_NAME.split(" ")
SOURCES = ["transcript", "title", "description"]


async def _world(
    session: AsyncSession, first: str, second: str = "nobody here", title: str = "none"
) -> World:
    world = await seed_world(
        session, a_mentioned=False, a_segment_text=first, b_segment_text=second
    )
    await session.execute(
        update(VideoDB)
        .where(VideoDB.video_id == world.video_id)
        .values(title=title, description="nothing to see")
    )
    await session.commit()
    return world


async def _scan(
    session: AsyncSession,
    world: World,
    *,
    sources: list[str] = SOURCES,
    full: bool = True,
    dry_run: bool = False,
) -> ScanResult:
    return await _dispatch_scan(
        service=EntityMentionScanService(session_factory=session_factory(session)),
        sources=sources,
        video_ids=[world.video_id],
        full_rescan=full,
        dry_run=dry_run,
    )


def _found(result: ScanResult) -> tuple[int, int]:
    return result.unique_entities, result.unique_videos


async def _assert_found_but_not_new(session: AsyncSession, world: World) -> None:
    """Only a real full rescan counts a name a correction already recorded.

    A preview says what WOULD BE created, and a normal scan counts what is new.
    Mutations: count recorded names in a dry run, or in a normal scan.
    """
    preview = await _scan(session, world, dry_run=True)
    assert (preview.mentions_found, *_found(preview)) == (0, 0, 0)
    normal = await _scan(session, world, sources=["transcript"], full=False)
    assert (normal.mentions_found, *_found(normal)) == (0, 0, 0)

    result = await _scan(session, world)

    assert (result.mentions_found, *_found(result)) == (0, 1, 1)


async def test_a_name_in_the_transcript_and_the_title_is_one_entity_in_one_video(
    db_session: AsyncSession,
) -> None:
    """Mutation: sum the two passes' counts in ``merge_scan_results``."""
    world = await _world(db_session, f"we met {A_NAME}", title=f"With {A_NAME}")

    assert _found(await _scan(db_session, world)) == (1, 1)


async def test_a_name_only_in_the_title_is_found(db_session: AsyncSession) -> None:
    """Mutation: drop the ``add_found`` in ``scan_metadata``."""
    world = await _world(db_session, "nobody here", title=f"With {A_NAME}")

    assert _found(await _scan(db_session, world)) == (1, 1)


@pytest.mark.parametrize(
    ("first", "second"),
    [(f"we met {A_NAME}", "nobody here"), (f"we met {FIRST}", f"{SECOND} spoke")],
    ids=["whole", "split"],
)
async def test_an_unchanged_rescan_still_finds_the_name(
    db_session: AsyncSession, first: str, second: str
) -> None:
    """Nothing is written the second time, and the page must not say nothing was found.

    Mutation: count the span pass's names only after the unchanged ones are dropped.
    """
    world = await _world(db_session, first, second)
    assert _found(await _scan(db_session, world)) == (1, 1)

    again = await _scan(db_session, world)

    assert again.mentions_found == 0
    assert _found(again) == (1, 1)


async def test_a_name_a_correction_recorded_is_found(db_session: AsyncSession) -> None:
    """The scan leaves the correction's mention in place and writes none of its own.

    Mutation: do not fill ``recorded`` in ``_scan_batch``.
    """
    world = await _world(db_session, f"we saw {GARBLE} here")
    await correct(db_session, world.seg_a["en"], GARBLE, A_NAME, world.a)
    await db_session.commit()

    await _assert_found_but_not_new(db_session, world)


async def test_a_split_name_a_correction_recorded_is_found(
    db_session: AsyncSession,
) -> None:
    """Mutation: drop the ``add_found`` where the span pass skips a recorded name."""
    world = await _world(db_session, f"we met {FIRST}", f"{SECOND} spoke")
    await place(
        db_session,
        entity_id=world.a,
        video_id=world.video_id,
        segment_id=world.seg_a["en"],
        end_segment_id=world.seg_b["en"],
        start=len("we met "),
        end=len(SECOND),
        mention_text=A_NAME,
        method="user_correction",
    )
    await db_session.commit()

    await _assert_found_but_not_new(db_session, world)


@pytest.mark.parametrize(
    ("first", "second"),
    [(f"we met {A_NAME}", "nobody here"), (f"we met {FIRST}", f"{SECOND} spoke")],
    ids=["whole", "split"],
)
async def test_a_normal_scan_counts_only_new_mentions(
    db_session: AsyncSession, first: str, second: str
) -> None:
    """The CLI says "N mentions would be created across V videos for E entities"."""
    world = await _world(db_session, first, second)
    preview = await _scan(
        db_session, world, sources=["transcript"], full=False, dry_run=True
    )
    assert (preview.mentions_found, *_found(preview)) == (1, 1, 1)
    first_scan = await _scan(db_session, world, sources=["transcript"], full=False)
    assert (first_scan.mentions_found, *_found(first_scan)) == (1, 1, 1)

    after = await _scan(db_session, world, sources=["transcript"], full=False)

    assert (after.mentions_found, *_found(after)) == (0, 0, 0)
