"""Integration tests for search endpoint (US3)."""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chronovista.db.models import Channel as ChannelDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.models import VideoTranscript as VideoTranscriptDB


class TestSearchSegments:
    """Tests for GET /api/v1/search/segments endpoint."""

    async def test_search_requires_auth(self, async_client: AsyncClient) -> None:
        """Test that search requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get("/api/v1/search/segments?q=test")
            assert response.status_code == 401
            data = response.json()
            # Auth errors still use old format (HTTPException detail dict)
            assert data["detail"]["code"] == "NOT_AUTHENTICATED"

    async def test_search_returns_paginated_response(
        self, async_client: AsyncClient
    ) -> None:
        """Test search returns paginated response structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test")
            assert response.status_code == 200
            data = response.json()
            assert "data" in data
            assert "pagination" in data
            assert isinstance(data["data"], list)

    async def test_search_requires_query(self, async_client: AsyncClient) -> None:
        """Test that search requires q parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments")
            assert response.status_code == 422  # Missing required parameter

    async def test_search_query_min_length(self, async_client: AsyncClient) -> None:
        """Test query must be at least 2 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=a")
            assert response.status_code == 422

    async def test_search_query_max_length(self, async_client: AsyncClient) -> None:
        """Test query must be at most 500 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            long_query = "a" * 501
            response = await async_client.get(f"/api/v1/search/segments?q={long_query}")
            assert response.status_code == 422

    async def test_search_query_whitespace_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test query cannot be empty after stripping whitespace."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=%20%20")
            assert response.status_code == 400  # Bad request for empty query
            data = response.json()
            # RFC 7807 format: code is at top level
            assert data["code"] == "BAD_REQUEST"

    async def test_search_empty_results(self, async_client: AsyncClient) -> None:
        """Test empty results for non-matching query."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=xyznonexistentquery123"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["data"] == []
            assert data["pagination"]["total"] == 0

    async def test_search_pagination_defaults(self, async_client: AsyncClient) -> None:
        """Test default pagination values."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test")
            assert response.status_code == 200
            data = response.json()
            assert data["pagination"]["limit"] == 20
            assert data["pagination"]["offset"] == 0

    async def test_search_custom_pagination(self, async_client: AsyncClient) -> None:
        """Test custom pagination parameters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&limit=10&offset=5"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["pagination"]["limit"] == 10
            assert data["pagination"]["offset"] == 5

    async def test_search_limit_validation(self, async_client: AsyncClient) -> None:
        """Test limit validation (max 100)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&limit=200"
            )
            assert response.status_code == 422

    async def test_search_limit_minimum_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test limit validation (minimum 1)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test&limit=0")
            assert response.status_code == 422

    async def test_search_offset_validation(self, async_client: AsyncClient) -> None:
        """Test offset validation (minimum 0)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&offset=-1"
            )
            assert response.status_code == 422

    async def test_search_video_filter(self, async_client: AsyncClient) -> None:
        """Test video_id filter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&video_id=dQw4w9WgXcQ"
            )
            assert response.status_code == 200

    async def test_search_video_filter_validation_too_short(
        self, async_client: AsyncClient
    ) -> None:
        """Test video_id filter must be exactly 11 characters (too short)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&video_id=short"
            )
            assert response.status_code == 422

    async def test_search_video_filter_validation_too_long(
        self, async_client: AsyncClient
    ) -> None:
        """Test video_id filter must be exactly 11 characters (too long)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&video_id=waytoolongvideoid"
            )
            assert response.status_code == 422

    async def test_search_language_filter(self, async_client: AsyncClient) -> None:
        """Test language filter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&language=en"
            )
            assert response.status_code == 200

    async def test_search_result_structure(self, async_client: AsyncClient) -> None:
        """Test search result item structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # Check required fields
                assert "segment_id" in result
                assert "video_id" in result
                assert "video_title" in result
                assert "text" in result
                assert "start_time" in result
                assert "end_time" in result
                assert "match_count" in result
                assert "video_upload_date" in result
                assert "language_code" in result
                # Types
                assert isinstance(result["segment_id"], int)
                assert isinstance(result["video_id"], str)
                assert isinstance(result["video_title"], str)
                assert isinstance(result["text"], str)
                assert isinstance(result["start_time"], int | float)
                assert isinstance(result["end_time"], int | float)
                assert isinstance(result["match_count"], int)
                assert isinstance(result["language_code"], str)

    async def test_search_context_fields(self, async_client: AsyncClient) -> None:
        """Test context_before and context_after fields."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # Context fields should exist (may be null)
                assert "context_before" in result
                assert "context_after" in result
                # If present, should be strings
                if result["context_before"] is not None:
                    assert isinstance(result["context_before"], str)
                if result["context_after"] is not None:
                    assert isinstance(result["context_after"], str)

    async def test_search_pagination_has_more(self, async_client: AsyncClient) -> None:
        """Test has_more flag in pagination."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the&limit=5")
            assert response.status_code == 200
            data = response.json()
            pagination = data["pagination"]
            assert "has_more" in pagination
            assert isinstance(pagination["has_more"], bool)
            # Verify has_more logic
            total = pagination["total"]
            limit = pagination["limit"]
            offset = pagination["offset"]
            assert pagination["has_more"] == ((offset + limit) < total)

    async def test_search_combined_filters(self, async_client: AsyncClient) -> None:
        """Test combining multiple filters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&limit=10&offset=0&language=en"
            )
            assert response.status_code == 200

    async def test_search_match_count(self, async_client: AsyncClient) -> None:
        """Test match_count field represents query term matches."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # match_count should be >= 1 since it matched the query
                assert result["match_count"] >= 1

    async def test_search_multi_word_query(self, async_client: AsyncClient) -> None:
        """Test multi-word search query (implicit AND)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test%20query")
            assert response.status_code == 200

    async def test_search_special_characters_escaped(
        self, async_client: AsyncClient
    ) -> None:
        """Test special SQL characters are properly escaped."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Test with SQL wildcard characters
            response = await async_client.get("/api/v1/search/segments?q=test%25")
            assert response.status_code == 200
            # Should not cause SQL errors

    async def test_search_ordering_by_upload_date(
        self, async_client: AsyncClient
    ) -> None:
        """Test results are ordered by video upload date (desc), then start time (asc)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the&limit=20")
            assert response.status_code == 200
            data = response.json()
            if len(data["data"]) > 1:
                # Check upload dates are in descending order
                upload_dates = [result["video_upload_date"] for result in data["data"]]
                # Convert to comparable format
                from datetime import datetime

                dates = [
                    datetime.fromisoformat(d.replace("Z", "+00:00"))
                    for d in upload_dates
                ]
                # Check dates are in descending order (most recent first)
                # Allow same dates (for segments from same video)
                for i in range(len(dates) - 1):
                    assert dates[i] >= dates[i + 1]

    async def test_search_excludes_deleted_videos(
        self, async_client: AsyncClient
    ) -> None:
        """Test search excludes videos marked as deleted."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test")
            assert response.status_code == 200
            # Implementation should filter availability_status = available
            # This test validates the endpoint doesn't crash with this filter

    async def test_search_channel_title_optional(
        self, async_client: AsyncClient
    ) -> None:
        """Test channel_title is optional in response."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                assert "channel_title" in result
                # channel_title may be None or a string
                if result["channel_title"] is not None:
                    assert isinstance(result["channel_title"], str)

    async def test_search_context_truncation(self, async_client: AsyncClient) -> None:
        """Test context text is truncated to 200 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # Context should be max 200 characters
                if result["context_before"] is not None:
                    assert len(result["context_before"]) <= 200
                if result["context_after"] is not None:
                    assert len(result["context_after"]) <= 200


class TestSearchEdgeCases:
    """Tests for search endpoint edge cases."""

    async def test_search_case_insensitive(self, async_client: AsyncClient) -> None:
        """Test search is case-insensitive."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Both should work and return results
            response_lower = await async_client.get("/api/v1/search/segments?q=test")
            response_upper = await async_client.get("/api/v1/search/segments?q=TEST")
            assert response_lower.status_code == 200
            assert response_upper.status_code == 200
            # Should return same results (if any exist)
            data_lower = response_lower.json()
            data_upper = response_upper.json()
            assert (
                data_lower["pagination"]["total"] == data_upper["pagination"]["total"]
            )

    async def test_search_with_quotes(self, async_client: AsyncClient) -> None:
        """Test search with quoted text."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get('/api/v1/search/segments?q="test query"')
            assert response.status_code == 200

    async def test_search_unicode_query(self, async_client: AsyncClient) -> None:
        """Test search with Unicode characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=café")
            assert response.status_code == 200

    async def test_search_numeric_query(self, async_client: AsyncClient) -> None:
        """Test search with numeric query."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=123")
            assert response.status_code == 200

    async def test_search_pagination_beyond_results(
        self, async_client: AsyncClient
    ) -> None:
        """Test pagination offset beyond available results."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/segments?q=test&offset=10000"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["data"] == []
            assert data["pagination"]["has_more"] is False

    async def test_search_available_languages(self, async_client: AsyncClient) -> None:
        """Test that available_languages field contains all languages from full result set."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/segments?q=test")
            assert response.status_code == 200
            data = response.json()
            # available_languages field should exist
            assert "available_languages" in data
            assert isinstance(data["available_languages"], list)
            # All language codes should be strings
            for lang in data["available_languages"]:
                assert isinstance(lang, str)


class TestSearchTitles:
    """Tests for GET /api/v1/search/titles endpoint."""

    async def test_title_search_requires_auth(self, async_client: AsyncClient) -> None:
        """Test that title search requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get("/api/v1/search/titles?q=test")
            assert response.status_code == 401

    async def test_title_search_returns_response_structure(
        self, async_client: AsyncClient
    ) -> None:
        """Test title search returns correct response structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=test")
            assert response.status_code == 200
            data = response.json()
            assert "data" in data
            assert "total_count" in data
            assert isinstance(data["data"], list)
            assert isinstance(data["total_count"], int)

    async def test_title_search_requires_query(self, async_client: AsyncClient) -> None:
        """Test that title search requires q parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles")
            assert response.status_code == 422  # Missing required parameter

    async def test_title_search_query_min_length(
        self, async_client: AsyncClient
    ) -> None:
        """Test query must be at least 2 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=a")
            assert response.status_code == 422

    async def test_title_search_query_max_length(
        self, async_client: AsyncClient
    ) -> None:
        """Test query must be at most 500 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            long_query = "a" * 501
            response = await async_client.get(f"/api/v1/search/titles?q={long_query}")
            assert response.status_code == 422

    async def test_title_search_empty_after_trim(
        self, async_client: AsyncClient
    ) -> None:
        """Test query cannot be empty after stripping whitespace."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=%20%20")
            assert response.status_code == 400  # Bad request for empty query
            data = response.json()
            assert data["code"] == "BAD_REQUEST"

    async def test_title_search_empty_results(self, async_client: AsyncClient) -> None:
        """Test empty results for non-matching query."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/titles?q=xyznonexistentquery123"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["data"] == []
            assert data["total_count"] == 0

    async def test_title_search_default_limit(self, async_client: AsyncClient) -> None:
        """Test default limit returns at most 50 results."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=the")
            assert response.status_code == 200
            data = response.json()
            # Default limit is 50, so should return at most 50 results
            assert len(data["data"]) <= 50

    async def test_title_search_custom_limit(self, async_client: AsyncClient) -> None:
        """Test custom limit parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=the&limit=5")
            assert response.status_code == 200
            data = response.json()
            # Should return at most 5 results
            assert len(data["data"]) <= 5

    async def test_title_search_limit_validation(
        self, async_client: AsyncClient
    ) -> None:
        """Test limit validation (min 1, max 50)."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Test limit = 0
            response = await async_client.get("/api/v1/search/titles?q=test&limit=0")
            assert response.status_code == 422
            # Test limit = 51
            response = await async_client.get("/api/v1/search/titles?q=test&limit=51")
            assert response.status_code == 422

    async def test_title_search_result_fields(self, async_client: AsyncClient) -> None:
        """Test title search result item fields."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/titles?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # Check required fields
                assert "video_id" in result
                assert "title" in result
                assert "channel_title" in result
                assert "upload_date" in result
                # Types
                assert isinstance(result["video_id"], str)
                assert isinstance(result["title"], str)
                # channel_title may be None
                if result["channel_title"] is not None:
                    assert isinstance(result["channel_title"], str)
                assert isinstance(result["upload_date"], str)

    async def test_title_search_special_characters(
        self, async_client: AsyncClient
    ) -> None:
        """Test special SQL characters are properly escaped."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Test with SQL wildcard characters
            response = await async_client.get("/api/v1/search/titles?q=test%25query")
            assert response.status_code == 200
            # Should not cause SQL errors


class TestSearchDescriptions:
    """Tests for GET /api/v1/search/descriptions endpoint."""

    async def test_description_search_requires_auth(
        self, async_client: AsyncClient
    ) -> None:
        """Test that description search requires authentication."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = False
            response = await async_client.get("/api/v1/search/descriptions?q=test")
            assert response.status_code == 401

    async def test_description_search_returns_response_structure(
        self, async_client: AsyncClient
    ) -> None:
        """Test description search returns correct response structure."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=test")
            assert response.status_code == 200
            data = response.json()
            assert "data" in data
            assert "total_count" in data
            assert isinstance(data["data"], list)
            assert isinstance(data["total_count"], int)

    async def test_description_search_requires_query(
        self, async_client: AsyncClient
    ) -> None:
        """Test that description search requires q parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions")
            assert response.status_code == 422  # Missing required parameter

    async def test_description_search_query_min_length(
        self, async_client: AsyncClient
    ) -> None:
        """Test query must be at least 2 characters."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=a")
            assert response.status_code == 422

    async def test_description_search_empty_after_trim(
        self, async_client: AsyncClient
    ) -> None:
        """Test query cannot be empty after stripping whitespace."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=%20%20")
            assert response.status_code == 400  # Bad request for empty query
            data = response.json()
            assert data["code"] == "BAD_REQUEST"

    async def test_description_search_empty_results(
        self, async_client: AsyncClient
    ) -> None:
        """Test empty results for non-matching query."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/descriptions?q=xyznonexistentquery123"
            )
            assert response.status_code == 200
            data = response.json()
            assert data["data"] == []
            assert data["total_count"] == 0

    async def test_description_search_default_limit(
        self, async_client: AsyncClient
    ) -> None:
        """Test default limit returns at most 50 results."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=the")
            assert response.status_code == 200
            data = response.json()
            # Default limit is 50, so should return at most 50 results
            assert len(data["data"]) <= 50

    async def test_description_search_custom_limit(
        self, async_client: AsyncClient
    ) -> None:
        """Test custom limit parameter."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get(
                "/api/v1/search/descriptions?q=the&limit=5"
            )
            assert response.status_code == 200
            data = response.json()
            # Should return at most 5 results
            assert len(data["data"]) <= 5

    async def test_description_search_result_fields(
        self, async_client: AsyncClient
    ) -> None:
        """Test description search result item fields."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                # Check required fields
                assert "video_id" in result
                assert "title" in result
                assert "channel_title" in result
                assert "upload_date" in result
                assert "snippet" in result
                # Types
                assert isinstance(result["video_id"], str)
                assert isinstance(result["title"], str)
                # channel_title may be None
                if result["channel_title"] is not None:
                    assert isinstance(result["channel_title"], str)
                assert isinstance(result["upload_date"], str)
                assert isinstance(result["snippet"], str)

    async def test_description_search_snippet_present(
        self, async_client: AsyncClient
    ) -> None:
        """Test snippet is a non-empty string when results exist."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await async_client.get("/api/v1/search/descriptions?q=the")
            assert response.status_code == 200
            data = response.json()
            if data["data"]:
                result = data["data"][0]
                assert "snippet" in result
                assert isinstance(result["snippet"], str)
                assert len(result["snippet"]) > 0

    async def test_description_search_special_characters(
        self, async_client: AsyncClient
    ) -> None:
        """Test special SQL characters are properly escaped."""
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            # Test with SQL wildcard characters
            response = await async_client.get(
                "/api/v1/search/descriptions?q=test%25query"
            )
            assert response.status_code == 200
            # Should not cause SQL errors


_M4_CHANNEL = "UCsearch_m4_test01"
_M4_VIDEO = "srchm4vid01"  # 11 chars: the video endpoints validate it


@pytest.fixture
async def corrected_away(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[None, None]:
    """One video:

    - ``es``: a segment whose original word "zorblax" was corrected to "quintar", then
      an uncorrected neighbour carrying a stale ``corrected_text`` (not flagged);
    - ``fr``: an uncorrected segment that still says "zorblax";
    - ``de``: a flagged segment whose correction is missing, so it reads as its
      original "zorblax" (FR-016).
    """

    async def clean(session: AsyncSession) -> None:
        for model in (TranscriptSegmentDB, VideoTranscriptDB, VideoDB):
            await session.execute(delete(model).where(model.video_id == _M4_VIDEO))
        await session.execute(
            delete(ChannelDB).where(ChannelDB.channel_id == _M4_CHANNEL)
        )
        await session.commit()

    async with integration_session_factory() as session:
        await clean(session)  # a crashed earlier run may have left rows
        session.add(ChannelDB(channel_id=_M4_CHANNEL, title="Search M4 channel"))
        session.add(
            VideoDB(
                video_id=_M4_VIDEO,
                channel_id=_M4_CHANNEL,
                title="Search M4 video",
                upload_date=datetime(2024, 1, 1, tzinfo=UTC),
                duration=60,
            )
        )
        for language in ("es", "fr", "de"):
            session.add(
                VideoTranscriptDB(
                    video_id=_M4_VIDEO,
                    language_code=language,
                    transcript_text="placeholder",
                    transcript_type="MANUAL",
                    download_reason="USER_REQUEST",
                    is_cc=False,
                    is_auto_synced=False,
                    track_kind="standard",
                )
            )
        await session.flush()
        rows = (
            ("es", 0, "zorblax palabra", "quintar palabra", True),
            ("es", 1, "vecino", "stale neighbour", False),
            ("fr", 0, "zorblax palabra", None, False),
            ("de", 0, "zorblax palabra", None, True),
        )
        for language, sequence, text, corrected, flagged in rows:
            session.add(
                TranscriptSegmentDB(
                    video_id=_M4_VIDEO,
                    language_code=language,
                    text=text,
                    corrected_text=corrected,
                    has_correction=flagged,
                    start_time=2.0 * sequence,
                    duration=2.0,
                    end_time=2.0 * sequence + 2.0,
                    sequence_number=sequence,
                )
            )
        await session.commit()

        yield

        await clean(session)


class TestSearchUsesEffectiveText:
    """US4 scenario 4 (M4): search reads each segment's effective text. A word that
    was corrected away isn't found, in the results or in the language facet; the
    corrected word is. Mutation: drop the effective-text recheck from
    ``_segment_text_matches``; the ``es`` segment is then found by its old word."""

    async def _search(self, client: AsyncClient, q: str) -> dict[str, Any]:
        with patch("chronovista.api.deps.youtube_oauth") as mock_oauth:
            mock_oauth.is_authenticated.return_value = True
            response = await client.get(
                "/api/v1/search/segments", params={"q": q, "video_id": _M4_VIDEO}
            )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def test_a_corrected_away_word_is_not_found(
        self, async_client: AsyncClient, corrected_away: None
    ) -> None:
        body = await self._search(async_client, "zorblax")

        assert sorted((s["language_code"], s["text"]) for s in body["data"]) == [
            ("de", "zorblax palabra"),  # a missing correction reads as the original
            ("fr", "zorblax palabra"),
        ]
        assert body["available_languages"] == ["de", "fr"]
        assert body["pagination"]["total"] == 2

    async def test_the_corrected_word_is_found(
        self, async_client: AsyncClient, corrected_away: None
    ) -> None:
        body = await self._search(async_client, "quintar")

        assert [(s["language_code"], s["text"]) for s in body["data"]] == [
            ("es", "quintar palabra")
        ]
        assert body["available_languages"] == ["es"]
        assert body["pagination"]["total"] == 1
        # The context reads by the same rule: the unflagged neighbour's stale
        # correction is not its text (Phase 7 review, finding 1).
        assert body["data"][0]["context_after"] == "vecino"
