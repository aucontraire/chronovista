"""Relationship-candidate generation CLI (Feature 107).

Operator command to (re)generate the novel-relationship candidate queue. Generation
is the only writer; the API and frontend are read-only. ``--dry-run`` computes and
reports counts but writes nothing (the run is rolled back, leaving no trace and no
lingering 'running' lock).
"""

from __future__ import annotations

import asyncio
from enum import Enum
from pathlib import Path

import typer
from rich.console import Console
from sqlalchemy.exc import SQLAlchemyError

from chronovista.services.relationship_candidate_service import (
    generate_relationship_candidates,
    generate_transcript_candidates,
)
from chronovista.services.verdict_import_service import (
    ImportReport,
    VerdictImportError,
    import_verdicts,
    target_database,
)


class CandidateChannel(str, Enum):
    """Evidence channel a generation run reads."""

    TITLE_DESCRIPTION = "title_description"
    TRANSCRIPT = "transcript"


relationship_app = typer.Typer(
    help="🔗 Novel-relationship candidate queue (co-occur, no typed tie).",
    no_args_is_help=True,
)
console = Console()


@relationship_app.callback()
def _relationship_main() -> None:
    """Novel-relationship candidate queue (read-only MVP).

    A no-op group callback so Typer keeps the ``generate`` subcommand NAME rather
    than collapsing a single-command app (which would make the path
    ``candidates relationships`` instead of ``candidates relationships generate``).
    """


@relationship_app.command("generate")
def generate(
    channel: CandidateChannel = typer.Option(
        CandidateChannel.TITLE_DESCRIPTION,
        "--channel",
        help="Evidence channel to generate from: title_description (default) or transcript.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Compute and report counts, but write nothing (rolls back).",
    ),
) -> None:
    """Generate the novel-relationship candidate queue for an evidence channel.

    title_description (default): co-occurring entity pairs with lift >= 5 and
    support >= 5 and no typed Wikidata tie, ranked by lift. Re-running upserts in
    place (preserving row identity) and removes pairs that no longer qualify.

    transcript: pairs that co-occur in video transcripts, ranked by SUPPORT (shared
    videos), not lift. A run is additive: net-new pairs become transcript parents, and
    a pair already present as a candidate is MERGED as a dual signal — a transcript
    child is attached to the existing parent, which is never modified (so reviewed rows
    pick up transcript evidence with no risk to the verdict). Nothing is removed.
    """
    if channel is CandidateChannel.TRANSCRIPT:
        transcript_summary = asyncio.run(
            generate_transcript_candidates(dry_run=dry_run)
        )
        _print_transcript_summary(transcript_summary, dry_run)
        return

    summary = asyncio.run(generate_relationship_candidates(dry_run=dry_run))
    console.print(f"[bold cyan]{_label(dry_run)}[/bold cyan]")
    console.print(f"  candidates written:          {summary['written']}")
    console.print(f"  candidates removed (stale):  {summary['removed']}")
    console.print(f"  channel video universe (N):  {summary['channel_video_universe']}")
    console.print(f"  corpus size (entities):      {summary.get('corpus_size', 0)}")
    _print_verdict_moves(summary)


def _label(dry_run: bool) -> str:
    return "DRY RUN — nothing written" if dry_run else "Generation complete"


def _print_transcript_summary(summary: dict[str, int], dry_run: bool) -> None:
    console.print(f"[bold cyan]{_label(dry_run)}[/bold cyan]")
    console.print(f"  new candidates written:      {summary['written']}")
    console.print(f"  evidence rows (children):    {summary['children']}")
    console.print(
        f"  merged (existing parents):   {summary['merged']}"
        "  [dim]transcript child added; parent untouched[/dim]"
    )
    console.print(
        f"  dropped (not novel):         {summary['dropped']}"
        "  [dim]net-new pairs the novelty filter rejected[/dim]"
    )
    console.print(f"  channel video universe (N):  {summary['channel_video_universe']}")
    console.print(f"  corpus size (entities):      {summary.get('corpus_size', 0)}")
    _print_verdict_moves(summary)


def _print_verdict_moves(summary: dict[str, int]) -> None:
    """Pair verdicts this run moved onto new candidates (#450), and any it had to leave."""
    console.print(
        f"  pair verdicts moved:         {summary.get('verdicts_moved', 0)}"
        "  [dim]onto pairs that just became candidates[/dim]"
    )
    console.print(
        f"  duplicate verdicts removed:  {summary.get('verdicts_duplicates_removed', 0)}"
    )
    left = summary.get("verdicts_left", 0)
    if left:
        console.print(
            f"  [yellow]pair verdicts left:          {left}[/yellow]"
            "  [dim]the candidate holds another verdict; "
            "`chronovista audit-invariants --check V1` lists them[/dim]"
        )


@relationship_app.command("import-verdicts")
def import_verdicts_command(
    file: Path = typer.Option(
        ...,
        "--file",
        help="JSON Lines, one verdict per line; names in the file are ignored.",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Plan and report without writing. The report equals the real run's.",
    ),
) -> None:
    """Import the owner's review verdicts into the library (one-time).

    A pair that is a candidate gets its verdict on the candidate row; any other pair is recorded in the pair-verdicts table. The whole file is validated first and written in one transaction, so a failure leaves nothing changed. Running it again changes nothing. The database is read even with --dry-run.

    \b
    Exit codes:
      0  success (including nothing to do)
      1  file unreadable or malformed, a pair out of order or listed twice,
         or the database refused a write
      2  a candidate already holds a different verdict from another source
    Nothing is written in any failure case.
    """
    console.print(f"[bold]Target database:[/bold] {target_database()}")
    try:
        report = asyncio.run(import_verdicts(file, dry_run=dry_run))
    except VerdictImportError as exc:
        console.print(f"[red]Nothing imported:[/red] {exc}")
        raise typer.Exit(code=1) from None
    except SQLAlchemyError as exc:
        # Never print the statement or its parameters: they hold library identifiers.
        console.print(
            "[red]Nothing imported:[/red] the database refused a write "
            f"({type(exc).__name__}); the transaction was rolled back."
        )
        raise typer.Exit(code=1) from None
    console.print(f"Verdicts in file: {report.in_file}")
    if report.conflicts:
        console.print(
            f"[red]Nothing written: {report.conflicts} conflicting verdict(s). A "
            "candidate already holds a different verdict from another source.[/red]"
        )
        raise typer.Exit(code=2)
    _print_import_report(report)
    if dry_run:
        console.print(
            '(dry run — nothing written; "written" is what a real run would write)'
        )
    elif report.candidates.written or report.pair_verdicts.written:
        console.print("Written in one transaction.")
    else:
        console.print("Nothing to write (every verdict is already imported).")


def _print_import_report(report: ImportReport) -> None:
    console.print(f"{'':20} {'written':>8} {'unchanged':>10} {'skipped':>8}")
    for label, counts in (
        ("candidates", report.candidates),
        ("pair verdicts", report.pair_verdicts),
    ):
        console.print(
            f"  {label:18} {counts.written:>8} {counts.unchanged:>10} "
            f"{counts.skipped:>8}"
        )
    by_verdict = ", ".join(
        f"{verdict} {n}" for verdict, n in sorted(report.written_by_verdict.items())
    )
    console.print(f"  by verdict (written): {by_verdict or 'none'}")
    console.print(f"  skipped: entity missing {report.entity_missing}")
