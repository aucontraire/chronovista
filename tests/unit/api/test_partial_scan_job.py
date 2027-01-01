"""A scan that left text unscanned says so on its job."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

import chronovista.api.routers.entity_mentions as em_router
from chronovista.api.schemas.entity_mentions import ScanJobData
from chronovista.services.entity_mention_scan_service import ScanResult

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("transcript_failed", "metadata_failed", "expected"),
    [(0, 0, 0), (1, 0, 1), (0, 1, 1), (2, 1, 3)],
)
async def test_job_reports_batches_left_unscanned_by_either_pass(
    monkeypatch: pytest.MonkeyPatch,
    transcript_failed: int,
    metadata_failed: int,
    expected: int,
) -> None:
    """The job still succeeds: what was scanned is saved, and the page refreshes it."""
    service = AsyncMock()
    service.scan.return_value = ScanResult(failed_batches=transcript_failed)
    service.scan_metadata.return_value = ScanResult(failed_batches=metadata_failed)
    monkeypatch.setattr(em_router, "_get_scan_service", lambda: service)
    job = ScanJobData(
        job_id=str(uuid.uuid4()),
        kind="video",
        target_id="video-1",
        status="running",
        result=None,
        error=None,
        started_at=datetime.now(UTC),
        finished_at=None,
    )
    monkeypatch.setattr(em_router, "_scan_jobs", {job.job_id: job})

    await em_router._run_scan_job(
        job.job_id, "guard", sources=["transcript", "title"], video_ids=["video-1"]
    )

    assert job.status == "succeeded"
    assert job.result is not None
    assert job.result.failed_batches == expected
