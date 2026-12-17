"""Unit tests for the relationship-candidate CLI (Feature 107).

Mocks the generator service so these test only the command wiring: the --dry-run
flag reaches the service, and the result counts are rendered.
"""

from __future__ import annotations

from typing import Any

import pytest
from typer.testing import CliRunner

from chronovista.cli import relationship_candidate_commands as mod

runner = CliRunner()


@pytest.fixture
def _capture(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {}

    async def _fake(*, dry_run: bool) -> dict[str, int]:
        calls["dry_run"] = dry_run
        return {
            "written": 42,
            "removed": 3,
            "channel_video_universe": 1000,
            "corpus_size": 50,
        }

    monkeypatch.setattr(mod, "generate_relationship_candidates", _fake)
    return calls


def test_generate_reports_counts(_capture: dict[str, Any]) -> None:
    result = runner.invoke(mod.relationship_app, ["generate"])
    assert result.exit_code == 0
    assert _capture["dry_run"] is False
    assert "42" in result.stdout
    assert "Generation complete" in result.stdout


def test_generate_dry_run_passes_flag(_capture: dict[str, Any]) -> None:
    result = runner.invoke(mod.relationship_app, ["generate", "--dry-run"])
    assert result.exit_code == 0
    assert _capture["dry_run"] is True
    assert "DRY RUN" in result.stdout


@pytest.fixture
def _capture_transcript(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {}

    async def _fake_transcript(*, dry_run: bool) -> dict[str, int]:
        calls["transcript_dry_run"] = dry_run
        return {
            "written": 17,
            "children": 23,
            "merged": 9,
            "dropped": 4,
            "channel_video_universe": 777,
            "corpus_size": 60,
        }

    async def _fake_title(*, dry_run: bool) -> dict[str, int]:
        calls["title_called"] = True
        return {}

    monkeypatch.setattr(mod, "generate_transcript_candidates", _fake_transcript)
    monkeypatch.setattr(mod, "generate_relationship_candidates", _fake_title)
    return calls


def test_transcript_channel_dispatches_and_renders_fields(
    _capture_transcript: dict[str, Any],
) -> None:
    result = runner.invoke(
        mod.relationship_app, ["generate", "--channel", "transcript"]
    )
    assert result.exit_code == 0
    assert _capture_transcript["transcript_dry_run"] is False
    assert "title_called" not in _capture_transcript
    assert "Generation complete" in result.stdout
    assert "merged" in result.stdout and "9" in result.stdout
    assert "dropped" in result.stdout and "4" in result.stdout
    assert "evidence rows" in result.stdout and "23" in result.stdout
    assert "17" in result.stdout


def test_transcript_channel_dry_run_passes_flag(
    _capture_transcript: dict[str, Any],
) -> None:
    result = runner.invoke(
        mod.relationship_app, ["generate", "--channel", "transcript", "--dry-run"]
    )
    assert result.exit_code == 0
    assert _capture_transcript["transcript_dry_run"] is True
    assert "DRY RUN" in result.stdout


def test_default_channel_does_not_call_transcript(
    _capture: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(*, dry_run: bool) -> dict[str, int]:
        raise AssertionError("transcript generator must not run by default")

    monkeypatch.setattr(mod, "generate_transcript_candidates", _boom)
    result = runner.invoke(mod.relationship_app, ["generate"])
    assert result.exit_code == 0
    assert "removed (stale)" in result.stdout


@pytest.mark.parametrize("channel", ["title_description", "transcript"])
def test_both_channels_report_moved_and_left_verdicts(
    channel: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#450: a run reports the pair verdicts it moved, and points to V1 for any it left."""

    async def _fake(*, dry_run: bool) -> dict[str, int]:
        return {
            "written": 0,
            "removed": 0,
            "children": 0,
            "merged": 0,
            "dropped": 0,
            "channel_video_universe": 1,
            "verdicts_moved": 5,
            "verdicts_duplicates_removed": 2,
            "verdicts_left": 1,
        }

    monkeypatch.setattr(mod, "generate_relationship_candidates", _fake)
    monkeypatch.setattr(mod, "generate_transcript_candidates", _fake)
    result = runner.invoke(mod.relationship_app, ["generate", "--channel", channel])
    assert result.exit_code == 0
    out = " ".join(result.stdout.split())
    assert "pair verdicts moved: 5" in out
    assert "duplicate verdicts removed: 2" in out
    assert "pair verdicts left: 1" in out
    assert "audit-invariants --check V1" in out


def test_no_left_line_when_every_verdict_moved(_capture: dict[str, Any]) -> None:
    result = runner.invoke(mod.relationship_app, ["generate"])
    assert "pair verdicts moved: 0" in " ".join(result.stdout.split())
    assert "verdicts left" not in result.stdout


def test_invalid_channel_rejected() -> None:
    result = runner.invoke(mod.relationship_app, ["generate", "--channel", "bogus"])
    assert result.exit_code != 0


# --- import-verdicts (Feature 124) ---------------------------------------------------------

from pathlib import Path  # noqa: E402

from chronovista.services.verdict_import_service import (  # noqa: E402
    HomeCounts,
    ImportReport,
    VerdictImportError,
)

_SECRET_ID = "00000000-0000-4000-8000-00000000abcd"


def _report(**over: Any) -> ImportReport:
    base: dict[str, Any] = {
        "target": "db-host:5432/db-name",
        "in_file": 980,
        "candidates": HomeCounts(written=0, unchanged=933, skipped=0),
        "pair_verdicts": HomeCounts(written=47, unchanged=0, skipped=0),
        "written_by_verdict": {
            "associated_with": 34,
            "co_cast": 9,
            "coincidence": 2,
            "artifact": 2,
        },
    }
    base.update(over)
    return ImportReport(**base)


@pytest.fixture
def _import(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    calls: dict[str, Any] = {"report": _report()}

    async def _fake(path: Path, *, dry_run: bool) -> ImportReport:
        calls["path"], calls["dry_run"] = path, dry_run
        error = calls.get("error")
        if error is not None:
            raise error
        report: ImportReport = calls["report"]
        return report

    monkeypatch.setattr(mod, "import_verdicts", _fake)
    monkeypatch.setattr(mod, "target_database", lambda: "db-host:5432/db-name")
    return calls


def _run(*args: str) -> Any:
    return runner.invoke(
        mod.relationship_app, ["import-verdicts", "--file", "v.jsonl", *args]
    )


def test_import_prints_target_first_then_the_counts_table(
    _import: dict[str, Any],
) -> None:
    result = _run("--dry-run")
    assert result.exit_code == 0
    assert _import["dry_run"] is True and _import["path"] == Path("v.jsonl")
    lines = result.stdout.splitlines()
    assert lines[0] == "Target database: db-host:5432/db-name"
    assert "Verdicts in file: 980" in lines
    assert any(
        line.split() == ["candidates", "0", "933", "0"] for line in lines
    ), result.stdout
    assert any(line.split() == ["pair", "verdicts", "47", "0", "0"] for line in lines)
    assert (
        "  by verdict (written): artifact 2, associated_with 34, co_cast 9, "
        "coincidence 2" in lines
    )
    assert "  skipped: entity missing 0" in lines
    assert lines[-1] == (
        '(dry run — nothing written; "written" is what a real run would write)'
    )


def test_the_target_line_never_shows_credentials(_import: dict[str, Any]) -> None:
    result = _run()
    assert "password" not in result.stdout and "@" not in result.stdout


def test_a_real_run_exits_0_without_the_dry_run_note(_import: dict[str, Any]) -> None:
    result = _run()
    assert result.exit_code == 0
    assert _import["dry_run"] is False
    assert "dry run" not in result.stdout
    assert result.stdout.splitlines()[-1] == "Written in one transaction."


def test_a_real_run_with_nothing_to_do_says_so(_import: dict[str, Any]) -> None:
    _import["report"] = _report(
        candidates=HomeCounts(unchanged=933),
        pair_verdicts=HomeCounts(unchanged=47),
        written_by_verdict={},
    )
    result = _run()
    assert result.exit_code == 0
    assert result.stdout.splitlines()[-1] == (
        "Nothing to write (every verdict is already imported)."
    )


def test_a_database_error_exits_1_without_parameters(_import: dict[str, Any]) -> None:
    from sqlalchemy.exc import IntegrityError

    _import["error"] = IntegrityError(
        "INSERT INTO pair_verdicts ...", {"entity_a_id": _SECRET_ID}, Exception("fk")
    )
    result = _run()
    assert result.exit_code == 1
    assert "the database refused a write (IntegrityError)" in result.stdout
    assert _SECRET_ID not in result.stdout and "INSERT" not in result.stdout


def test_an_invalid_file_exits_1(_import: dict[str, Any]) -> None:
    _import["error"] = VerdictImportError("line 3 has a malformed pair")
    result = _run()
    assert result.exit_code == 1
    assert "Nothing imported: line 3 has a malformed pair" in result.stdout


def test_a_conflict_exits_2_and_says_nothing_was_written(
    _import: dict[str, Any],
) -> None:
    _import["report"] = _report(
        conflicts=1,
        candidates=HomeCounts(written=0, unchanged=932, skipped=1),
    )
    result = _run()
    assert result.exit_code == 2
    # an aborted run shows no planned counts, which would read as written
    assert "by verdict" not in result.stdout and "933" not in result.stdout
    assert "Nothing written: 1 conflicting verdict(s)." in result.stdout


def test_output_carries_no_identifiers(_import: dict[str, Any]) -> None:
    _import["error"] = VerdictImportError("1 pair(s) are listed more than once")
    for result in (_run(), _run("--dry-run")):
        assert _SECRET_ID not in result.stdout
        assert "__" not in result.stdout
