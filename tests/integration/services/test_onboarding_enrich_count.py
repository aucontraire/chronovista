"""The Enrich step's counts, against a real database.

The onboarding page offers Enrich Metadata again while the enriched count is
below the available count. A video enriched before it went unavailable keeps
its ``view_count``, so counting every enriched video let each such video offset
one available video still waiting to be enriched, and the button disappeared
with work left. The enriched count must cover available videos only.

The unit tests mock ``session.execute`` and cannot see the WHERE clause, so
this is the test that fails if the availability filter is dropped. The
integration database is shared, so every assertion is a difference measured
around this test's own rows, never a total.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import Video
from chronovista.services.onboarding_service import OnboardingService

pytestmark = pytest.mark.asyncio


def _video(video_id: str, *, status: str, view_count: int | None) -> Video:
    return Video(
        video_id=video_id,
        title="Placeholder title",
        upload_date=datetime(2026, 1, 1, tzinfo=UTC),
        duration=60,
        availability_status=status,
        view_count=view_count,
    )


async def _gap(session: AsyncSession) -> int:
    """Available videos the Enrich step would still see as un-enriched."""
    available = await OnboardingService._count_available_videos(session)
    enriched = await OnboardingService._count_enriched_videos(session)
    return available - enriched


class TestEnrichStepCounts:
    async def test_an_unavailable_enriched_video_is_not_counted(
        self, db_session: AsyncSession
    ) -> None:
        before = await OnboardingService._count_enriched_videos(db_session)

        db_session.add(_video("enrcntTEST1", status="unavailable", view_count=100))
        await db_session.flush()

        assert await OnboardingService._count_enriched_videos(db_session) == before

    async def test_an_unavailable_enriched_video_does_not_hide_one_left_to_enrich(
        self, db_session: AsyncSession
    ) -> None:
        before = await _gap(db_session)

        db_session.add_all(
            [
                _video("enrcntTEST2", status="unavailable", view_count=100),
                _video("enrcntTEST3", status="available", view_count=None),
            ]
        )
        await db_session.flush()

        assert await _gap(db_session) == before + 1
