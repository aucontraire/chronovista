"""Integration tests for transcript endpoints (US2)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import Channel as ChannelDB
from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.models import VideoTranscript as VideoTranscriptDB

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import async_sessionmaker


class TestTranscriptLanguages:
    """Tests for GET /api/v1/videos/{video_id}/transcript/languages endpoint."""

    async def test_get_languages_requires_auth(self, async_client: AsyncClient) -> None:
        """Test that transcript languages requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/languages"
            )
            assert response.status_code == 401

    async def test_get_languages_returns_list(self, async_client: AsyncClient) -> None:
        """Test languages endpoint returns list structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/languages"
            )
            # Either 200 with languages or 404 if video doesn't exist
            assert response.status_code in [200, 404]

    async def test_get_languages_response_structure(
        self, async_client: AsyncClient
    ) -> None:
        """Test languages endpoint response has correct structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/languages"
            )
            if response.status_code == 200:
                data = response.json()
                assert "data" in data
                assert isinstance(data["data"], list)
                if data["data"]:
                    language = data["data"][0]
                    assert "language_code" in language
                    assert "language_name" in language
                    assert "transcript_type" in language
                    assert "is_translatable" in language
                    assert "downloaded_at" in language

    async def test_get_languages_404_for_nonexistent_video(
        self, async_client: AsyncClient
    ) -> None:
        """Test 404 for non-existent video."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/NONEXISTENT/transcript/languages"
            )
            assert response.status_code == 404
            data = response.json()
            # RFC 7807 format: code is at top level
            assert data["code"] == "NOT_FOUND"

    async def test_get_languages_video_id_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test video_id validation (11 characters)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Too short
            response = await async_client.get(
                "/api/v1/videos/short/transcript/languages"
            )
            assert response.status_code == 422


class TestTranscriptFull:
    """Tests for GET /api/v1/videos/{video_id}/transcript endpoint."""

    async def test_get_transcript_requires_auth(
        self, async_client: AsyncClient
    ) -> None:
        """Test that full transcript requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get("/api/v1/videos/dQw4w9WgXcQ/transcript")
            assert response.status_code == 401

    async def test_get_transcript_response_structure(
        self, async_client: AsyncClient
    ) -> None:
        """Test transcript endpoint returns correct structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/videos/dQw4w9WgXcQ/transcript")
            if response.status_code == 200:
                data = response.json()
                assert "data" in data
                assert "video_id" in data["data"]
                assert "language_code" in data["data"]
                assert "full_text" in data["data"]
                assert "segment_count" in data["data"]
                assert "transcript_type" in data["data"]
                assert "downloaded_at" in data["data"]

    async def test_get_transcript_with_language_param(
        self, async_client: AsyncClient
    ) -> None:
        """Test transcript with specific language parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript?language=en"
            )
            assert response.status_code in [200, 404]

    async def test_get_transcript_404_for_nonexistent_video(
        self, async_client: AsyncClient
    ) -> None:
        """Test 404 for video with no transcripts."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/videos/NONEXISTENT/transcript")
            assert response.status_code == 404
            data = response.json()
            # RFC 7807 format: code is at top level
            assert data["code"] == "NOT_FOUND"

    async def test_get_transcript_404_for_missing_language(
        self, async_client: AsyncClient
    ) -> None:
        """Test 404 when requesting non-existent language."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript?language=xx"
            )
            # Should be 404 if video exists but language doesn't
            assert response.status_code == 404

    async def test_get_transcript_default_language_selection(
        self, async_client: AsyncClient
    ) -> None:
        """Test that default language prefers manual/CC transcripts."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/videos/dQw4w9WgXcQ/transcript")
            # Test should succeed or return 404 if no transcripts
            assert response.status_code in [200, 404]


class TestTranscriptSegments:
    """Tests for GET /api/v1/videos/{video_id}/transcript/segments endpoint."""

    async def test_get_segments_requires_auth(self, async_client: AsyncClient) -> None:
        """Test that segments endpoint requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments"
            )
            assert response.status_code == 401

    async def test_get_segments_returns_paginated_list(
        self, async_client: AsyncClient
    ) -> None:
        """Test segments endpoint returns paginated list."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments"
            )
            assert response.status_code == 200
            data = response.json()
            assert "data" in data
            assert "pagination" in data
            assert isinstance(data["data"], list)

    async def test_get_segments_pagination_defaults(
        self, async_client: AsyncClient
    ) -> None:
        """Test default pagination values (limit=50, offset=0)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments"
            )
            data = response.json()
            assert data["pagination"]["limit"] == 50
            assert data["pagination"]["offset"] == 0

    async def test_get_segments_custom_pagination(
        self, async_client: AsyncClient
    ) -> None:
        """Test custom pagination parameters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?limit=10&offset=5"
            )
            data = response.json()
            assert data["pagination"]["limit"] == 10
            assert data["pagination"]["offset"] == 5

    async def test_get_segments_limit_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test limit validation (max 200)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?limit=300"
            )
            assert response.status_code == 422

    async def test_get_segments_limit_minimum_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test limit validation (minimum 1)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?limit=0"
            )
            assert response.status_code == 422

    async def test_get_segments_offset_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test offset validation (minimum 0)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?offset=-1"
            )
            assert response.status_code == 422

    async def test_get_segments_time_filter_start(
        self, async_client: AsyncClient
    ) -> None:
        """Test start_time filter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?start_time=60.0"
            )
            assert response.status_code == 200

    async def test_get_segments_time_filter_end(
        self, async_client: AsyncClient
    ) -> None:
        """Test end_time filter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?end_time=120.0"
            )
            assert response.status_code == 200

    async def test_get_segments_time_range_filter(
        self, async_client: AsyncClient
    ) -> None:
        """Test combined start_time and end_time filters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?start_time=30.0&end_time=90.0"
            )
            assert response.status_code == 200

    async def test_get_segments_time_validation_negative_start(
        self, async_client: AsyncClient
    ) -> None:
        """Test start_time validation (must be >= 0)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?start_time=-10.0"
            )
            assert response.status_code == 422

    async def test_get_segments_time_validation_negative_end(
        self, async_client: AsyncClient
    ) -> None:
        """Test end_time validation (must be >= 0)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?end_time=-10.0"
            )
            assert response.status_code == 422

    async def test_get_segments_empty_for_no_transcripts(
        self, async_client: AsyncClient
    ) -> None:
        """Test empty response when video has no transcripts."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Non-existent video should return empty segments with 200
            response = await async_client.get(
                "/api/v1/videos/NONEXISTENT/transcript/segments"
            )
            data = response.json()
            assert data["data"] == []
            assert data["pagination"]["total"] == 0

    async def test_get_segments_response_structure(
        self, async_client: AsyncClient
    ) -> None:
        """Test segment response structure when segments exist."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments"
            )
            data = response.json()
            if data["data"]:  # If segments exist
                segment = data["data"][0]
                assert "id" in segment
                assert "text" in segment
                assert "start_time" in segment
                assert "end_time" in segment
                assert "duration" in segment
                assert isinstance(segment["start_time"], int | float)
                assert isinstance(segment["end_time"], int | float)

    async def test_get_segments_pagination_has_more(
        self, async_client: AsyncClient
    ) -> None:
        """Test has_more flag in pagination."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?limit=10"
            )
            data = response.json()
            pagination = data["pagination"]
            assert "has_more" in pagination
            assert isinstance(pagination["has_more"], bool)
            # Verify has_more logic
            total = pagination["total"]
            limit = pagination["limit"]
            offset = pagination["offset"]
            assert pagination["has_more"] == ((offset + limit) < total)

    async def test_get_segments_ordering_by_time(
        self, async_client: AsyncClient
    ) -> None:
        """Test segments are ordered by start_time ascending."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?limit=20"
            )
            data = response.json()
            if len(data["data"]) > 1:
                # Check that start times are in ascending order
                start_times = [seg["start_time"] for seg in data["data"]]
                assert start_times == sorted(start_times)

    async def test_get_segments_with_language_param(
        self, async_client: AsyncClient
    ) -> None:
        """Test segments endpoint with explicit language parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/dQw4w9WgXcQ/transcript/segments?language=en"
            )
            assert response.status_code == 200

    async def test_get_segments_video_id_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test video_id validation (11 characters)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/videos/short/transcript/segments"
            )
            assert response.status_code == 422


# ---------------------------------------------------------------------------
# Feature 126: edited_only (find corrected and reverted segments)
# ---------------------------------------------------------------------------

_ED_CHANNEL_ID = "UCedited_test_ch01"
_ED_VIDEO_ID = "edonlyvid01"  # 11 chars: the segments endpoint validates it
_ED_REGION_VIDEO_ID = "edonlyvid02"
_ED_LANGUAGE = "en"
_ED_REGION_LANGUAGE = "es-MX"  # stored with the region in capitals (T2)

# The fields every segment item carries today; SC-005 pins that the default response
# keeps exactly this shape.
_SEGMENT_FIELDS = {
    "id",
    "text",
    "start_time",
    "end_time",
    "duration",
    "has_correction",
    "corrected_at",
    "correction_count",
}


def _ed_segments_url(video_id: str) -> str:
    return f"/api/v1/videos/{video_id}/transcript/segments"


def _ed_corrections_url(video_id: str, segment_id: int) -> str:
    return f"/api/v1/videos/{video_id}/transcript/segments/{segment_id}/corrections"


async def _ed_correct(
    client: AsyncClient, video_id: str, segment_id: int, language: str, text: str
) -> None:
    response = await client.post(
        _ed_corrections_url(video_id, segment_id),
        params={"language_code": language},
        json={"corrected_text": text, "correction_type": "spelling"},
    )
    assert response.status_code == 201, response.text


async def _ed_revert(
    client: AsyncClient, video_id: str, segment_id: int, language: str
) -> None:
    response = await client.post(
        _ed_corrections_url(video_id, segment_id) + "/revert",
        params={"language_code": language},
    )
    assert response.status_code == 200, response.text


@pytest.fixture
async def seed_edited_states(
    integration_session_factory: async_sessionmaker[AsyncSession],
    async_client: AsyncClient,
) -> AsyncGenerator[dict[str, Any], None]:
    """A transcript holding every segment state, built through the real endpoints.

    ``en`` segments, 2 s apart (placeholder text):

    - ``untouched``: no history;
    - ``once``: corrected once (corrected);
    - ``partial``: corrected twice, reverted once (still corrected);
    - ``reverted``: corrected, then reverted to the original (reverted);
    - ``drifted``: flagged corrected with no correction rows (a T8 drift, built directly);
    - ``tail``: no history.

    Plus an ``es-MX`` transcript of another video with one corrected segment.
    """
    # The integration database is never reset: clear leftovers of an aborted run first,
    # and clean up in ``finally`` even if seeding fails part way.
    await _ed_cleanup(integration_session_factory)
    try:
        ids, region_id = await _ed_seed_rows(integration_session_factory)
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            await _ed_seed_corrections(async_client, ids, region_id)
        yield {"ids": ids, "region_id": region_id}
    finally:
        await _ed_cleanup(integration_session_factory)


async def _ed_seed_rows(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> tuple[dict[str, int], int]:
    """Insert the channel, videos, transcripts and segments; return their ids."""
    names = ["untouched", "once", "partial", "reverted", "drifted", "tail"]
    async with integration_session_factory() as session:
        if not (
            await session.execute(
                select(ChannelDB).where(ChannelDB.channel_id == _ED_CHANNEL_ID)
            )
        ).scalar_one_or_none():
            session.add(
                ChannelDB(channel_id=_ED_CHANNEL_ID, title="Edited test channel")
            )
        for video_id, language in (
            (_ED_VIDEO_ID, _ED_LANGUAGE),
            (_ED_REGION_VIDEO_ID, _ED_REGION_LANGUAGE),
        ):
            session.add(
                VideoDB(
                    video_id=video_id,
                    channel_id=_ED_CHANNEL_ID,
                    title="Edited test video",
                    upload_date=datetime(2024, 1, 1, tzinfo=UTC),
                    duration=60,
                )
            )
            session.add(
                VideoTranscriptDB(
                    video_id=video_id,
                    language_code=language,
                    transcript_text="placeholder",
                    transcript_type="MANUAL",
                    download_reason="USER_REQUEST",
                    is_cc=False,
                    is_auto_synced=False,
                    track_kind="standard",
                )
            )
        await session.commit()

        segments: dict[str, TranscriptSegmentDB] = {}
        for index, name in enumerate(names):
            segment = TranscriptSegmentDB(
                video_id=_ED_VIDEO_ID,
                language_code=_ED_LANGUAGE,
                text=f"alpha {index}",
                start_time=index * 2.0,
                duration=2.0,
                end_time=index * 2.0 + 2.0,
                sequence_number=index,
                has_correction=name == "drifted",
                corrected_text="beta drift" if name == "drifted" else None,
            )
            session.add(segment)
            segments[name] = segment
        region_segment = TranscriptSegmentDB(
            video_id=_ED_REGION_VIDEO_ID,
            language_code=_ED_REGION_LANGUAGE,
            text="gamma",
            start_time=0.0,
            duration=2.0,
            end_time=2.0,
            sequence_number=0,
            has_correction=False,
        )
        session.add(region_segment)
        await session.commit()
        ids = {name: segment.id for name, segment in segments.items()}
        region_id = region_segment.id
    return ids, region_id


async def _ed_seed_corrections(
    async_client: AsyncClient, ids: dict[str, int], region_id: int
) -> None:
    await _ed_correct(async_client, _ED_VIDEO_ID, ids["once"], _ED_LANGUAGE, "beta 1")
    await _ed_correct(
        async_client, _ED_VIDEO_ID, ids["partial"], _ED_LANGUAGE, "beta 2"
    )
    await _ed_correct(
        async_client, _ED_VIDEO_ID, ids["partial"], _ED_LANGUAGE, "beta 2b"
    )
    await _ed_revert(async_client, _ED_VIDEO_ID, ids["partial"], _ED_LANGUAGE)
    await _ed_correct(
        async_client, _ED_VIDEO_ID, ids["reverted"], _ED_LANGUAGE, "beta 3"
    )
    await _ed_revert(async_client, _ED_VIDEO_ID, ids["reverted"], _ED_LANGUAGE)
    await _ed_correct(
        async_client, _ED_REGION_VIDEO_ID, region_id, _ED_REGION_LANGUAGE, "delta"
    )


async def _ed_cleanup(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        for video_id in (_ED_VIDEO_ID, _ED_REGION_VIDEO_ID):
            for model in (
                TranscriptCorrectionDB,
                TranscriptSegmentDB,
                VideoTranscriptDB,
            ):
                await session.execute(delete(model).where(model.video_id == video_id))
            await session.execute(delete(VideoDB).where(VideoDB.video_id == video_id))
        await session.execute(
            delete(ChannelDB).where(ChannelDB.channel_id == _ED_CHANNEL_ID)
        )
        await session.commit()


class TestSegmentsEditedOnly:
    """Feature 126 (#463): ``edited_only`` lists corrected and reverted segments.

    Contract: specs/126-segment-state-filter/contracts/segments-state-filter.md.
    """

    async def _get(
        self, client: AsyncClient, video_id: str, **params: Any
    ) -> dict[str, Any]:
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await client.get(_ed_segments_url(video_id), params=params)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def test_lists_exactly_the_edited_segments_in_order(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """SC-003 (server half): corrected, partly reverted, fully reverted and drifted
        segments are listed in start-time order; untouched ones are not. Each item carries
        what the badge needs. Mutation: drop the filter and ``untouched`` appears."""
        ids = seed_edited_states["ids"]
        body = await self._get(
            async_client, _ED_VIDEO_ID, language=_ED_LANGUAGE, edited_only="true"
        )
        listed = [item["id"] for item in body["data"]]
        assert listed == [ids["once"], ids["partial"], ids["reverted"], ids["drifted"]]
        assert body["pagination"]["total"] == 4
        by_id = {item["id"]: item for item in body["data"]}
        assert by_id[ids["once"]]["has_correction"] is True
        assert by_id[ids["partial"]]["has_correction"] is True
        assert by_id[ids["reverted"]]["has_correction"] is False
        assert by_id[ids["reverted"]]["correction_count"] == 2  # correction + revert
        assert by_id[ids["once"]]["correction_count"] == 1

    async def test_a_drifted_flag_is_still_selected(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """A segment flagged corrected with no history (T8 drift) is selected, as its
        badge shows Corrected. Mutation: select on history alone and this goes red."""
        ids = seed_edited_states["ids"]
        body = await self._get(
            async_client, _ED_VIDEO_ID, language=_ED_LANGUAGE, edited_only="true"
        )
        drifted = [item for item in body["data"] if item["id"] == ids["drifted"]]
        assert drifted and drifted[0]["correction_count"] == 0

    async def test_pages_beyond_the_limit(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """The total counts every edited segment, and pages cover them all. Mutation:
        apply the filter to the page query only and the total reports 6."""
        ids = seed_edited_states["ids"]
        first = await self._get(
            async_client,
            _ED_VIDEO_ID,
            language=_ED_LANGUAGE,
            edited_only="true",
            limit=2,
        )
        second = await self._get(
            async_client,
            _ED_VIDEO_ID,
            language=_ED_LANGUAGE,
            edited_only="true",
            limit=2,
            offset=2,
        )
        assert first["pagination"]["total"] == 4
        assert first["pagination"]["has_more"] is True
        assert second["pagination"]["has_more"] is False
        assert [i["id"] for i in first["data"] + second["data"]] == [
            ids["once"],
            ids["partial"],
            ids["reverted"],
            ids["drifted"],
        ]

    async def test_ties_on_start_time_page_without_repeats(
        self,
        async_client: AsyncClient,
        seed_edited_states: dict[str, Any],
        integration_session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """Two edited segments sharing a start time are each read exactly once across
        pages of one (id breaks the tie). Mutation: drop the id tiebreaker and a page
        can repeat or skip one of them."""
        ids = seed_edited_states["ids"]
        async with integration_session_factory() as session:
            for name in ("once", "partial", "reverted", "drifted"):
                segment = await session.get(TranscriptSegmentDB, ids[name])
                assert segment is not None
                segment.start_time = 4.0
            await session.commit()
        seen: list[int] = []
        for offset in range(4):
            page = await self._get(
                async_client,
                _ED_VIDEO_ID,
                language=_ED_LANGUAGE,
                edited_only="true",
                limit=1,
                offset=offset,
            )
            seen.extend(item["id"] for item in page["data"])
        # All four tie on start_time, so the id tiebreaker alone decides the order:
        # each appears once, in id order, across four one-row pages.
        assert seen == sorted(
            ids[n] for n in ("once", "partial", "reverted", "drifted")
        )

    async def test_combines_with_the_time_window(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """Filters narrow together: 3 s to 9 s keeps only the edited segments inside it."""
        ids = seed_edited_states["ids"]
        body = await self._get(
            async_client,
            _ED_VIDEO_ID,
            language=_ED_LANGUAGE,
            edited_only="true",
            start_time=3,
            end_time=9,
        )
        assert [item["id"] for item in body["data"]] == [
            ids["partial"],
            ids["reverted"],
        ]
        assert body["pagination"]["total"] == 2

    async def test_a_region_coded_transcript_is_matched_by_t2(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """``es-mx`` finds the ``es-MX`` transcript's edited segment (register T2)."""
        body = await self._get(
            async_client, _ED_REGION_VIDEO_ID, language="es-mx", edited_only="true"
        )
        assert [item["id"] for item in body["data"]] == [
            seed_edited_states["region_id"]
        ]

    async def test_a_differently_spelled_code_finds_nothing(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """T2 folds case and nothing else: ``es_MX`` does not find ``es-MX``."""
        body = await self._get(
            async_client, _ED_REGION_VIDEO_ID, language="es_MX", edited_only="true"
        )
        assert body["data"] == []
        assert body["pagination"]["total"] == 0

    async def test_without_a_language_it_narrows_the_default_transcript(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        """With ``language`` omitted, the filter applies inside the transcript the
        endpoint picks by default (contract: it narrows within the language). The client
        always sends the language it displays."""
        body = await self._get(async_client, _ED_VIDEO_ID, edited_only="true")
        assert body["pagination"]["total"] == 4

    async def test_an_invalid_value_is_a_problem_422(
        self, async_client: AsyncClient, seed_edited_states: dict[str, Any]
    ) -> None:
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                _ed_segments_url(_ED_VIDEO_ID),
                params={"language": _ED_LANGUAGE, "edited_only": "maybe"},
            )
        assert response.status_code == 422
        assert response.headers["content-type"].startswith("application/problem+json")

    @pytest.mark.parametrize(
        "params",
        [
            {},
            {"limit": 2, "offset": 1},
            {"start_time": 3, "end_time": 9},
        ],
    )
    async def test_omitting_it_changes_nothing(
        self,
        async_client: AsyncClient,
        seed_edited_states: dict[str, Any],
        params: dict[str, Any],
    ) -> None:
        """SC-005: with the parameter omitted the response equals ``edited_only=false``
        byte for byte, lists every segment, and keeps today's item shape."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            omitted = await async_client.get(
                _ed_segments_url(_ED_VIDEO_ID),
                params={"language": _ED_LANGUAGE, **params},
            )
            off = await async_client.get(
                _ed_segments_url(_ED_VIDEO_ID),
                params={"language": _ED_LANGUAGE, "edited_only": "false", **params},
            )
        assert omitted.status_code == 200
        assert omitted.content == off.content
        body = omitted.json()
        assert all(set(item) == _SEGMENT_FIELDS for item in body["data"])
        if not params:
            assert body["pagination"]["total"] == 6
