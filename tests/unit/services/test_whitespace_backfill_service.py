"""Unit tests for the whitespace-normalization backfill (Feature 076 / #293, US3).

Uses scripted fake sessions so the multi-session flow (candidate query, then a
per-video session) is exercised without a DB. Verifies the core guarantees:
dry-run writes nothing; apply updates only changed segments' `text` and
re-scans with full_rescan=True; the UPDATE's SET touches `text` only.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chronovista.models.video_transcript import MetadataField
from chronovista.services.transcript_whitespace_service import (
    _ARTIFACT_CLASS,
    TranscriptWhitespaceBackfillService,
    WhitespaceBackfillSummary,
)

pytestmark = pytest.mark.asyncio


class _Result:
    def __init__(self, *, rows: list[Any] | None = None, scalar: Any = None) -> None:
        self._rows = rows or []
        self._scalar = scalar

    def all(self) -> list[Any]:
        return self._rows

    @property
    def rowcount(self) -> int:
        """Mirror SQLAlchemy's ``CursorResult.rowcount`` (rows affected)."""
        return len(self._rows)

    def scalars(self) -> _Result:
        return self

    def scalar_one(self) -> Any:
        return self._scalar


class _FakeSession:
    def __init__(self, results: list[_Result]) -> None:
        self._results = list(results)
        self.executed: list[Any] = []
        self.commits = 0

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: Any) -> bool:
        return False

    async def execute(self, stmt: Any, *a: Any, **k: Any) -> _Result:
        self.executed.append(stmt)
        return self._results.pop(0) if self._results else _Result()

    async def commit(self) -> None:
        self.commits += 1


def _factory(sessions: list[_FakeSession]):
    it = iter(sessions)

    def _make() -> _FakeSession:
        return next(it)

    return _make


def _stmt_is_update(stmt: Any) -> bool:
    return type(stmt).__name__ == "Update"


class TestArtifactClass:
    def test_class_contains_newline_nbsp_zerowidth(self) -> None:
        assert "\n" in _ARTIFACT_CLASS
        assert chr(0x00A0) in _ARTIFACT_CLASS  # nbsp
        assert chr(0x200B) in _ARTIFACT_CLASS  # zwsp
        assert chr(0x00AD) in _ARTIFACT_CLASS  # soft hyphen
        assert _ARTIFACT_CLASS != " "  # a plain space is not, on its own, listed


class TestCandidateShortcut:
    async def test_single_video_id_shortcut_runs_no_query(self) -> None:
        svc = TranscriptWhitespaceBackfillService(
            _factory([]), scan_service=AsyncMock()
        )
        # candidate resolution with an explicit video_id must not touch the DB
        session = _FakeSession([])
        ids = await svc._candidate_video_ids(session, video_id="vidX", limit=None)
        assert ids == ["vidX"]
        assert session.executed == []


class TestDryRun:
    async def test_dry_run_writes_nothing(self) -> None:
        scan = AsyncMock()
        # candidate session: seg ids {v1}, mention ids {}
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        # per-video session: rows (id, text) then the rule_match count
        pv = _FakeSession(
            [
                _Result(rows=[(1, "foo\nbar"), (2, "clean text")]),
                _Result(scalar=3),  # existing rule_match mentions
            ]
        )
        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )
        summary = await svc.run(apply=False)

        assert isinstance(summary, WhitespaceBackfillSummary)
        assert summary.dry_run is True
        assert summary.segments_normalized == 1  # only seg 1 changes
        assert summary.mentions_regenerated == 3  # projected
        assert pv.commits == 0
        assert not any(_stmt_is_update(s) for s in pv.executed)
        scan.scan.assert_not_called()


@pytest.fixture(autouse=True)
def _repositories(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service's transcript lookups and finalizer, as async stubs: the fake
    sessions here script only the normalization's own statements."""
    from chronovista.services import transcript_whitespace_service as module

    segments = MagicMock()
    segments.return_value.transcript_keys_of = AsyncMock(
        return_value={("v1", "en"), ("v1", "es-MX")}
    )
    segments.return_value.finalize_transcripts = AsyncMock()
    monkeypatch.setattr(module, "TranscriptSegmentRepository", segments)


class TestApply:
    async def test_apply_updates_only_changed_and_rescans(self) -> None:
        scan = AsyncMock()
        scan.scan.return_value = type("R", (), {"mentions_found": 5})()
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        pv = _FakeSession([_Result(rows=[(1, "foo\nbar"), (2, "clean text")])])
        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )
        summary = await svc.run(apply=True)

        assert summary.dry_run is False
        assert summary.segments_normalized == 1
        # exactly one UPDATE (for the changed segment), then a commit
        updates = [s for s in pv.executed if _stmt_is_update(s)]
        assert len(updates) == 1
        assert pv.commits == 1
        # re-scan called for the video with full_rescan
        scan.scan.assert_awaited_once()
        assert scan.scan.await_args.kwargs["video_ids"] == ["v1"]
        assert scan.scan.await_args.kwargs["full_rescan"] is True
        assert summary.mentions_regenerated == 5
        # Feature 120: the video's full text is rebuilt inside the same transaction,
        # before its commit, text field only.
        finalize = svc._segment_repo.finalize_transcripts
        finalize.assert_awaited_once()
        assert finalize.await_args.args[0] is pv
        # only the changed segments' transcripts (FR-004a "affected")
        svc._segment_repo.transcript_keys_of.assert_awaited_once_with(pv, [1])
        assert finalize.await_args.args[1] == {("v1", "en"), ("v1", "es-MX")}
        assert finalize.await_args.kwargs["fields"] == frozenset(
            {MetadataField.TRANSCRIPT_TEXT}
        )

    async def test_update_set_touches_text_only(self) -> None:
        scan = AsyncMock()
        scan.scan.return_value = type("R", (), {"mentions_found": 0})()
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        pv = _FakeSession([_Result(rows=[(1, "a\nb")])])
        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )
        await svc.run(apply=True)

        update_stmt = next(s for s in pv.executed if _stmt_is_update(s))
        compiled = str(update_stmt).lower()
        assert "set" in compiled and "text" in compiled
        assert "corrected_text" not in compiled
        assert "transcript_corrections" not in compiled

    async def test_no_changed_segments_skips_rescan(self) -> None:
        scan = AsyncMock()
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        pv = _FakeSession([_Result(rows=[(1, "already clean")])])
        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )
        summary = await svc.run(apply=True)

        assert summary.segments_normalized == 0
        assert pv.commits == 0
        scan.scan.assert_not_called()


class TestFinalizeOrder:
    async def test_scopes_then_finalize_then_commit(self) -> None:
        """FR-006b on the backfill: scopes are marked stale, then the transcripts
        are finalized, then the work commits. Mutation: finalize before marking the
        scopes; this goes red."""
        order: list[str] = []
        scan = AsyncMock()
        scan.scan.return_value = type("R", (), {"mentions_found": 0})()
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        pv = _FakeSession([_Result(rows=[(1, "a\nb")])])
        real_commit = pv.commit

        async def commit() -> None:
            order.append("commit")
            await real_commit()

        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )

        async def scopes(*_a: object, **_k: object) -> int:
            order.append("scopes")
            return 1

        async def finalize(*_a: object, **_k: object) -> None:
            order.append("finalize")

        with (
            patch.object(pv, "commit", commit),
            patch.object(svc._proximity_repo, "invalidate_proximity_scopes", scopes),
            patch.object(svc._segment_repo, "finalize_transcripts", finalize),
        ):
            await svc.run(apply=True)

        assert order == ["scopes", "finalize", "commit"]

    async def test_a_dry_run_never_finalizes(self) -> None:
        scan = AsyncMock()
        cand = _FakeSession([_Result(rows=["v1"]), _Result(rows=[])])
        pv = _FakeSession([_Result(rows=[(1, "a\nb")])])
        svc = TranscriptWhitespaceBackfillService(
            _factory([cand, pv]), scan_service=scan
        )

        await svc.run(apply=False)

        svc._segment_repo.finalize_transcripts.assert_not_awaited()
