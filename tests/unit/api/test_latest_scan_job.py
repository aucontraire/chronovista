"""Tests for looking up the latest scan job of one entity or video (#483)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Literal
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

import chronovista.api.routers.entity_mentions as em_router
from chronovista.api.deps import require_auth
from chronovista.api.main import app
from chronovista.api.schemas.entity_mentions import ScanJobData

pytestmark = pytest.mark.asyncio

ENTITY_A = "11111111-1111-4111-8111-aaaaaaaaaaaa"
ENTITY_B = "22222222-2222-4222-8222-bbbbbbbbbbbb"


@pytest.fixture
def jobs(monkeypatch: pytest.MonkeyPatch) -> dict[str, ScanJobData]:
    """Replace the job registry with an empty one."""
    registry: dict[str, ScanJobData] = {}
    monkeypatch.setattr(em_router, "_scan_jobs", registry)
    return registry


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    """Client with authentication bypassed."""
    app.dependency_overrides[require_auth] = lambda: None
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides.pop(require_auth, None)


def _add(
    jobs: dict[str, ScanJobData],
    kind: Literal["entity", "video"],
    target_id: str,
    status: Literal["running", "succeeded", "failed"] = "running",
    error: str | None = None,
) -> str:
    job_id = str(uuid.uuid4())
    jobs[job_id] = ScanJobData(
        job_id=job_id,
        kind=kind,
        target_id=target_id,
        status=status,
        result=None,
        error=error,
        started_at=datetime.now(UTC),
        finished_at=None if status == "running" else datetime.now(UTC),
    )
    return job_id


@pytest.mark.parametrize(
    "url",
    [f"/api/v1/entities/{ENTITY_A}/scan", "/api/v1/videos/video-1/scan-entities"],
)
async def test_no_scan_is_a_normal_answer(
    client: AsyncClient, jobs: dict[str, ScanJobData], url: str
) -> None:
    response = await client.get(url)
    assert response.status_code == 200
    assert response.json() == {"data": None}


async def test_returns_the_newest_job_of_that_entity_only(
    client: AsyncClient, jobs: dict[str, ScanJobData]
) -> None:
    _add(jobs, "entity", ENTITY_A, "succeeded")
    newest = _add(jobs, "entity", ENTITY_A)
    other = _add(jobs, "entity", ENTITY_B)
    _add(jobs, "video", "video-1")

    a = (await client.get(f"/api/v1/entities/{ENTITY_A}/scan")).json()["data"]
    b = (await client.get(f"/api/v1/entities/{ENTITY_B}/scan")).json()["data"]
    assert (a["job_id"], a["status"]) == (newest, "running")
    assert b["job_id"] == other


async def test_video_lookup_ignores_an_entity_job_with_the_same_target(
    client: AsyncClient, jobs: dict[str, ScanJobData]
) -> None:
    video_job = _add(jobs, "video", "video-1", "failed", error="it broke")
    _add(jobs, "entity", "video-1")

    data = (await client.get("/api/v1/videos/video-1/scan-entities")).json()["data"]
    assert (data["job_id"], data["status"]) == (video_job, "failed")
    assert data["error"] == "it broke"


async def test_a_failed_scan_logs_the_error_and_reports_none_of_it(
    jobs: dict[str, ScanJobData],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = OperationalError(
        "SELECT secret_column", {"name": "Sample Name"}, Exception("lost connection")
    )
    monkeypatch.setattr(em_router, "_dispatch_scan", AsyncMock(side_effect=error))
    job_id = _add(jobs, "entity", ENTITY_A)

    await em_router._run_scan_job(job_id, "guard", sources=["transcript"])

    assert jobs[job_id].status == "failed"
    assert jobs[job_id].error == em_router._SCAN_FAILED_MESSAGE
    assert "lost connection" in caplog.text


async def test_entity_id_is_matched_however_it_is_written(
    client: AsyncClient, jobs: dict[str, ScanJobData]
) -> None:
    job_id = _add(jobs, "entity", ENTITY_A)
    data = (await client.get(f"/api/v1/entities/{ENTITY_A.upper()}/scan")).json()
    assert data["data"]["job_id"] == job_id


async def test_lookup_requires_authentication() -> None:
    paths = {"/entities/{entity_id}/scan", "/videos/{video_id}/scan-entities"}
    routes = [
        route
        for route in em_router.router.routes
        if getattr(route, "path", None) in paths
        and "GET" in getattr(route, "methods", set())
    ]
    assert len(routes) == 2
    for route in routes:
        calls = [d.call for d in route.dependant.dependencies]  # type: ignore[attr-defined]
        assert require_auth in calls
