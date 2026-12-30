"""The mention bulk insert survives more rows than one statement can bind (#473).

asyncpg refuses a statement with more than 32,767 bound values, so an insert of
a few thousand mentions in one statement failed. On a real database: every row
of an oversized batch is inserted, and on a second call the existing rows are
still skipped across chunk boundaries, with only the new rows counted.

Name-free placeholders only (Constitution VI).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.models.entity_mention import EntityMentionCreate
from chronovista.models.enums import DetectionMethod, MentionSource
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from tests.factories.entity_association_orm_factory import (
    _new_entity,
    seed_channel_with_videos,
)

pytestmark = pytest.mark.asyncio

_CH = ("UCchunk473" + "0" * 24)[:24]
_VIDEO = "chunk473v01"
_ROWS = 2500  # 2,500 rows × 16 bound values each is past the 32,767 cap


def _description_mention(entity_id: object, n: int) -> EntityMentionCreate:
    text = f"Widget Works {n:05d}"
    return EntityMentionCreate(
        entity_id=entity_id,
        segment_id=None,
        video_id=_VIDEO,
        language_code=None,
        mention_text=text,
        detection_method=DetectionMethod.RULE_MATCH,
        confidence=1.0,
        match_start=0,
        match_end=len(text),
        mention_source=MentionSource.DESCRIPTION,
    )


class TestBulkInsertChunking:
    async def test_oversized_batch_inserts_every_row_and_skips_existing(
        self, db_session: AsyncSession
    ) -> None:
        repo = EntityMentionRepository()
        await seed_channel_with_videos(db_session, channel_id=_CH, available=[_VIDEO])
        entity = _new_entity(None)
        db_session.add(entity)
        await db_session.commit()

        first = [_description_mention(entity.id, n) for n in range(_ROWS)]
        inserted = await repo.bulk_create_with_conflict_skip(db_session, first)
        await db_session.commit()
        assert inserted == _ROWS

        again = first + [
            _description_mention(entity.id, n) for n in range(_ROWS, _ROWS + 10)
        ]
        inserted = await repo.bulk_create_with_conflict_skip(db_session, again)
        await db_session.commit()
        assert inserted == 10

        stored = await db_session.scalar(
            select(func.count())
            .select_from(EntityMentionDB)
            .where(EntityMentionDB.entity_id == entity.id)
        )
        assert stored == _ROWS + 10
