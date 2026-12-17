"""Import the owner's frozen review verdicts into the library (Feature 124, #446).

A one-time operator command, kept as an operator command rather than a migration (D1). Each
verdict in the file becomes the verdict of its pair in the library's one record:

- a pair with a candidate row gets the verdict on that row: written when the row is
  unreviewed, or was set from this file and differs; unchanged when it already holds it; a
  *conflict* when it holds a different verdict from another source;
- a pair with no candidate row gets it in ``pair_verdicts``, by the same rules;
- a pair with an entity no longer in the library is skipped.

The whole file is validated before anything is planned, and any conflict means nothing is
written (exit 2). The plan is computed once and the real run applies that same plan in one
transaction, so the dry run's report equals the real run's (D2). A row is unchanged when its
verdict, reviewer, review time and verdict provenance equal the plan, and an unchanged row is
never rewritten, so a second run writes nothing (D3).

``promote_pair_verdicts`` (#450) keeps the two homes apart afterwards: a generation run calls it
in its own transaction, so a ``pair_verdicts`` row whose pair has become a candidate moves onto
the candidate (when unreviewed) or is deleted as a duplicate (when the candidate already holds
the same verdict, by ``row_matches``); any other candidate verdict is reported, not overwritten.

Reports and errors give counts and line numbers only, never names or identifiers (R1).
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.config.database import db_manager
from chronovista.config.settings import settings
from chronovista.models.relationship_candidate import (
    VERDICT_PROVENANCE_KEYS,
    PairVerdictCreate,
    StoredVerdict,
    VerdictCategory,
    VerdictValues,
    confidence_for_origin,
    verdict_from_code,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)

TAXONOMY_VERSION = "rtca-v1"
VERDICT_SOURCE = "verdicts.jsonl"
KNOWN_CODES = frozenset({"R", "T", "C", "A", "?"})
_OPTIONAL_KEYS = ("origin", "reason", "resort", "repaired", "via")

Home = Literal["candidate", "pair"]
Action = Literal["write", "unchanged", "conflict", "entity_missing"]

_repo = RelationshipCandidateRepository()
_entities = NamedEntityRepository()


class VerdictImportError(Exception):
    """The file can't be imported. The message carries a line number or a count, never content."""


class VerdictFileRecord(BaseModel):
    """One line of the verdicts file. Names in the file are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    pair: str
    verdict: str
    source: str | None = None
    confirmed_by: str | None = Field(default=None, max_length=255)
    confirmed_at: date | None = None
    origin: str | None = None
    reason: str | None = None
    resort: str | None = None
    repaired: str | None = None
    via: str | None = None

    @field_validator("confirmed_at", mode="before")
    @classmethod
    def _a_calendar_date(cls, value: object) -> object:
        """Only ``YYYY-MM-DD`` (or null): a number would otherwise be read as a timestamp."""
        if value is None or isinstance(value, date):
            return value
        if not isinstance(value, str):
            raise ValueError("confirmed_at must be a YYYY-MM-DD date")
        return date.fromisoformat(value)

    @model_validator(mode="after")
    def _storable_text(self) -> VerdictFileRecord:
        """Reject text Postgres JSONB refuses (NUL, lone surrogates) before any write."""
        for value in self.model_dump().values():
            if isinstance(value, str):
                if "\x00" in value:
                    raise ValueError("a field holds a NUL character")
                try:
                    value.encode("utf-8")
                except UnicodeEncodeError:
                    raise ValueError("a field holds an unpaired surrogate") from None
        return self


class ParsedVerdict(BaseModel):
    """A validated record with its canonical pair."""

    model_config = ConfigDict(frozen=True)

    line: int
    entity_a_id: uuid.UUID
    entity_b_id: uuid.UUID
    record: VerdictFileRecord


class PlannedVerdict(BaseModel):
    """What the import does with one verdict."""

    model_config = ConfigDict(frozen=True)

    entity_a_id: uuid.UUID
    entity_b_id: uuid.UUID
    home: Home
    action: Action
    values: VerdictValues
    expected_status: str | None = None


class HomeCounts(BaseModel):
    written: int = 0
    unchanged: int = 0
    skipped: int = 0


class ImportReport(BaseModel):
    """Counts only. Equal for a dry run and the real run of the same plan (D2)."""

    target: str
    in_file: int
    candidates: HomeCounts = Field(default_factory=HomeCounts)
    pair_verdicts: HomeCounts = Field(default_factory=HomeCounts)
    written_by_verdict: dict[VerdictCategory, int] = Field(default_factory=dict)
    entity_missing: int = 0
    conflicts: int = 0


class ImportPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: list[PlannedVerdict]
    report: ImportReport


# --- parse and validate -------------------------------------------------------------------


def parse_verdicts(path: Path) -> list[ParsedVerdict]:
    """Read and validate the whole file before anything is planned (exit 1 on failure).

    Rejects an unreadable or malformed line, an unknown verdict code, a pair that is not two
    ids in canonical order, and a pair listed more than once.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise VerdictImportError("the verdicts file can't be read") from exc
    parsed: list[ParsedVerdict] = []
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    duplicates = 0
    # newlines only: str.splitlines() also splits inside a JSON string (U+2028, ...)
    for line_no, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            record = VerdictFileRecord.model_validate(json.loads(line))
        except (json.JSONDecodeError, ValidationError, TypeError):
            raise VerdictImportError(
                f"line {line_no} is not a valid verdict record"
            ) from None
        if record.verdict not in KNOWN_CODES:
            raise VerdictImportError(f"line {line_no} has an unknown verdict code")
        a, b = _pair_ids(record.pair, line_no)
        if (a, b) in seen:
            duplicates += 1
        seen.add((a, b))
        parsed.append(
            ParsedVerdict(line=line_no, entity_a_id=a, entity_b_id=b, record=record)
        )
    if duplicates:
        raise VerdictImportError(f"{duplicates} pair(s) are listed more than once")
    return parsed


def _pair_ids(pair: str, line_no: int) -> tuple[uuid.UUID, uuid.UUID]:
    parts = pair.split("__")
    try:
        if len(parts) != 2:
            raise ValueError
        a, b = uuid.UUID(parts[0]), uuid.UUID(parts[1])
    except ValueError:
        raise VerdictImportError(f"line {line_no} has a malformed pair") from None
    if not a < b:
        raise VerdictImportError(f"line {line_no} has a pair not in canonical order")
    return a, b


# --- pure planning rules (property-tested) ------------------------------------------------


def planned_values(record: VerdictFileRecord) -> VerdictValues:
    """The verdict columns the import stores for ``record``, without the write timestamp.

    The translation and confidence rule are the ones the earlier migration script used, so the
    verdicts it already stored compare as unchanged. A bare review date is midnight UTC, as the
    script's ``::timestamptz`` cast stored it on a UTC server.
    """
    status = verdict_from_code(record.verdict, record.via)
    provenance: dict[str, Any] = {
        "verdict_source": VERDICT_SOURCE,
        "verdict_code": record.verdict,
        "source": record.source,
        "confidence": confidence_for_origin(record.origin),
    }
    for key in _OPTIONAL_KEYS:
        provenance[key] = getattr(record, key)
    if status == "covers":
        provenance["direction"] = "unknown"
    reviewed_at = (
        datetime(
            record.confirmed_at.year,
            record.confirmed_at.month,
            record.confirmed_at.day,
            tzinfo=UTC,
        )
        if record.confirmed_at
        else None
    )
    return VerdictValues(
        review_status=status,
        review_taxonomy_version=TAXONOMY_VERSION,
        reviewed_by=record.confirmed_by,
        reviewed_at=reviewed_at,
        provenance={k: v for k, v in provenance.items() if v is not None},
    )


def _verdict_provenance(provenance: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in provenance.items() if k in VERDICT_PROVENANCE_KEYS}


def row_matches(existing: StoredVerdict, planned: VerdictValues) -> bool:
    """Whether a stored verdict already equals the plan, so it is left untouched (D3).

    Compares the verdict, taxonomy, reviewer, review time and the verdict's provenance keys.
    Generation keys and write timestamps are not compared.
    """
    return (
        existing.review_status == planned.review_status
        and existing.review_taxonomy_version == planned.review_taxonomy_version
        and existing.reviewed_by == planned.reviewed_by
        and existing.reviewed_at == planned.reviewed_at
        and _verdict_provenance(existing.provenance)
        == _verdict_provenance(planned.provenance)
    )


def decide(existing: StoredVerdict | None, planned: VerdictValues) -> Action:
    """Write, leave unchanged, or refuse a verdict this file did not set.

    Stricter than "a different verdict": a verdict from another source that differs only in
    its reviewer, date or provenance is refused too. Refusing never overwrites anything.
    """
    if existing is None or existing.review_status is None:
        return "write"
    if row_matches(existing, planned):
        return "unchanged"
    if existing.provenance.get("verdict_source") == VERDICT_SOURCE:
        return "write"
    return "conflict"


# --- plan and apply -----------------------------------------------------------------------


async def plan(
    session: AsyncSession, verdicts: list[ParsedVerdict], *, target: str
) -> ImportPlan:
    """Decide every verdict's home and action from the library's current state."""
    pairs = [(v.entity_a_id, v.entity_b_id) for v in verdicts]
    candidates = await _repo.candidate_verdicts_for(session, pairs)
    second_home = await _repo.pair_verdicts_for(session, pairs)
    present = await _entities.get_existing_ids(
        session, list({i for pair in pairs for i in pair})
    )
    report = ImportReport(target=target, in_file=len(verdicts))
    written: Counter[VerdictCategory] = Counter()
    items: list[PlannedVerdict] = []
    for v in verdicts:
        pair = (v.entity_a_id, v.entity_b_id)
        values = planned_values(v.record)
        home: Home = "candidate" if pair in candidates else "pair"
        counts = report.candidates if home == "candidate" else report.pair_verdicts
        action: Action
        stored = candidates.get(pair) if home == "candidate" else second_home.get(pair)
        if not {v.entity_a_id, v.entity_b_id} <= present:
            action = "entity_missing"
            report.entity_missing += 1
            counts.skipped += 1
        else:
            action = decide(stored, values)
            if action == "write":
                counts.written += 1
                written[values.review_status] += 1
            elif action == "unchanged":
                counts.unchanged += 1
            else:
                report.conflicts += 1
                counts.skipped += 1
        items.append(
            PlannedVerdict(
                entity_a_id=v.entity_a_id,
                entity_b_id=v.entity_b_id,
                home=home,
                action=action,
                values=values,
                expected_status=stored.review_status if stored else None,
            )
        )
    report.written_by_verdict = dict(written)
    return ImportPlan(items=items, report=report)


async def apply(session: AsyncSession, import_plan: ImportPlan) -> int:
    """Write the plan's writes in the caller's transaction. Returns the rows written.

    Writes nothing when the plan has a conflict. The caller commits; on any error it rolls
    back, so both homes are unchanged (FR-007a).
    """
    if import_plan.report.conflicts:
        return 0
    stamp = datetime.now(UTC).isoformat()
    count = 0
    for item in import_plan.items:
        if item.action != "write":
            continue
        values = item.values.model_copy(
            update={"provenance": {**item.values.provenance, "imported_at": stamp}}
        )
        if item.home == "candidate":
            updated = await _repo.set_candidate_verdict(
                session,
                entity_a_id=item.entity_a_id,
                entity_b_id=item.entity_b_id,
                values=values,
                expected_status=item.expected_status,
            )
            if updated != 1:
                raise VerdictImportError(
                    "a candidate changed while importing; nothing was written, run again"
                )
        else:
            await _repo.upsert_pair_verdict(
                session,
                verdict=PairVerdictCreate(
                    entity_a_id=item.entity_a_id,
                    entity_b_id=item.entity_b_id,
                    **values.model_dump(),
                ),
            )
        count += 1
    await session.flush()
    return count


class PromotionReport(BaseModel):
    """What moving ``pair_verdicts`` rows onto their candidates did (#450)."""

    moved: int = 0
    duplicates_removed: int = 0
    left: list[str] = Field(
        default_factory=list,
        description="Pairs (``<entity_a_id>__<entity_b_id>``) left in both homes; audit V1 lists them",
    )


def _as_values(stored: StoredVerdict) -> VerdictValues | None:
    """A ``pair_verdicts`` row as the verdict it would write, or None if it is not a valid one."""
    try:
        return VerdictValues.model_validate(stored.model_dump())
    except ValidationError:
        return None


async def promote_pair_verdicts(session: AsyncSession) -> PromotionReport:
    """Move each pair verdict whose pair is now a candidate onto that candidate (#450).

    Runs in the caller's transaction, so the move commits or rolls back with it. An unreviewed
    candidate takes the verdict with its reviewer, date and provenance, through the same
    compare-and-set the import uses; a candidate already holding it (``row_matches``) makes the
    ``pair_verdicts`` row a duplicate. Either way that row is deleted. Anything else, including
    a ``pair_verdicts`` row that is not a valid verdict, is reported and left alone. Nothing
    moved is left to move, so a second run changes nothing (D3).
    """
    report = PromotionReport()
    for (a, b), second, candidate in await _repo.pair_verdicts_on_candidates(session):
        values = _as_values(second)
        if values is not None and candidate.review_status is None:
            updated = await _repo.set_candidate_verdict(
                session,
                entity_a_id=a,
                entity_b_id=b,
                values=values,
                expected_status=None,
            )
            if updated != 1:
                raise VerdictImportError(
                    "a candidate changed while moving verdicts; nothing was written, run again"
                )
            report.moved += 1
        elif values is not None and row_matches(candidate, values):
            report.duplicates_removed += 1
        else:
            report.left.append(f"{a}__{b}")
            continue
        await _repo.delete_pair_verdict(session, entity_a_id=a, entity_b_id=b)
    await session.flush()
    return report


def target_database() -> str:
    """The configured database as ``host:port/name``, never credentials."""
    url = make_url(settings.effective_database_url)
    return f"{url.host}:{url.port or 5432}/{url.database}"


SessionScope = Callable[..., AbstractAsyncContextManager[AsyncSession]]


async def import_verdicts(
    path: Path, *, dry_run: bool, session_scope: SessionScope | None = None
) -> ImportReport:
    """Validate, plan and (unless ``dry_run``) apply in one transaction. Returns the report.

    A dry run plans on a read-only session and writes nothing. Raises
    :class:`VerdictImportError` before touching the database when the file is invalid.
    """
    verdicts = parse_verdicts(path)
    scope = session_scope or db_manager.session
    target = target_database()
    async with scope(read_only=dry_run) as session:
        import_plan = await plan(session, verdicts, target=target)
        if not dry_run:
            await apply(session, import_plan)
    return import_plan.report
