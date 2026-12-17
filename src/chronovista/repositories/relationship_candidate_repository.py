"""
Relationship-candidate repository (Feature 107).

Backs the novel-relationship queue: an idempotent bulk upsert on the canonical
pair key that refreshes metric fields on re-generation and never touches a verdict
(mirroring the candidate-suggestion queue), the lift-ranked read, a stale-row
reconciliation for pairs that no longer qualify, and the two bulk read-helpers the
generator needs (channel co-occurrence inputs + entity property rows).

All reads are async; data access for the generator lives here rather than in a
service so the repository pattern (Principle III) is not bypassed.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast, get_args

from sqlalchemy import (
    Float,
    Integer,
    Row,
    Select,
    String,
    Subquery,
    any_,
    bindparam,
    delete,
    exists,
    func,
    literal,
    null,
    select,
    tuple_,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import NamedEntity
from chronovista.db.models import PairVerdict as PairVerdictDB
from chronovista.db.models import RelationshipCandidate as RelationshipCandidateDB
from chronovista.db.models import (
    RelationshipCandidateGenerationRun as RelationshipCandidateGenerationRunDB,
)
from chronovista.db.models import (
    RelationshipCandidateSignal as RelationshipCandidateSignalDB,
)
from chronovista.models.relationship_candidate import (
    VERDICT_PROVENANCE_KEYS,
    VERDICT_TIMESTAMP_KEYS,
    CandidateSignal,
    PairVerdictCreate,
    PairVerdictRow,
    RankedCandidate,
    RelationshipCandidateCreate,
    RelationshipCandidateSignalCreate,
    RelationshipCandidateUpdate,
    StoredVerdict,
    VerdictCategory,
    VerdictValues,
)
from chronovista.repositories.base import BaseSQLAlchemyRepository

# Metric fields refreshed in place when a generation re-run re-emits a pair.
# Identity (entity ids), verdict fields, and created_at are deliberately excluded.
_REFRESHABLE_FIELDS = (
    "channel",
    "shared_video_count",
    "lift",
    "entity_a_video_count",
    "entity_b_video_count",
    "channel_video_universe",
    "both_typed_eligible",
    "kb_corroboration_count",
    "kb_corroboration_detail",
    "provenance",
)

# Child (per-signal) evidence refreshed in place on a re-run. The key (candidate_id, signal)
# and the server-defaulted id are excluded; there is no verdict column on the child (verdicts
# live on the parent), so the child refresh carries no "WHERE review_status IS NULL" guard.
_SIGNAL_REFRESHABLE_FIELDS = (
    "support",
    "lift",
    "min_gap_seconds",
    "entity_a_video_count",
    "entity_b_video_count",
    "signal_universe",
    "both_typed_eligible",
    "kb_corroboration_count",
    "kb_corroboration_detail",
    "provenance",
)

# Feature 108: the queue is scoped to its top-HEAD_CUTOFF head (the measured support-falloff
# boundary; §22). Enforced as a hard cap in list_ranked (the shared read funnel) so no consumer
# can page past it; the tail is retained in storage and reachable only via head_only=False.
HEAD_CUTOFF = 500

# Feature 116: head membership is PER CHANNEL, not a single global top-HEAD_CUTOFF pool. The
# table's unique key is the pair (no channel), so a NULL-`lift` transcript row (once the
# `lift >= 5` CHECK is relaxed to admit the transcript channel) would otherwise sort NULLS-FIRST
# into the ONE global head and the LIMIT would EVICT the whole title/description queue — the
# surface the reviewed verdicts live on (silent: the symptom is absence). Scoping the head by
# channel keeps each signal in its own top-HEAD_CUTOFF and keeps NULL `lift` out of the
# title/description sort entirely. `HEAD_CUTOFF` is borrowed from the title/description
# support-falloff; the transcript channel's own falloff is unmeasured (deferred follow-up).
# Channel selector for the per-channel head (Feature 116). Single source of truth is the
# CandidateSignal enum (models layer); a mistyped channel is a type error, not a silently-empty
# queue. CandidateSignal is a str-Enum, so it binds as its string value in the `channel == signal`
# filter.
_DEFAULT_CHANNEL = CandidateSignal.TITLE_DESCRIPTION


# The PER-SIGNAL head ordering (FR-002; Feature 116, cdwa-reviewed 2026-11-22). Scoped to the
# CHILD (`relationship_candidate_signals`), because the parent's per-signal columns are retired:
# title/description ranks by child `lift`, transcript by child `support` (close30 is evidence,
# never the ranking key — the gate decision; and the transcript ordering key is ASSUMED, not
# measured, see FR-009a(e)). The terminal parent `id` is the regen-stable tiebreak; it MUST
# remain last for BOTH signals, or the head boundary flickers on ties (§22) — the contract guard
# asserts that structurally for each signal.
def _head_order_by(signal: CandidateSignal) -> tuple[Any, ...]:
    child = RelationshipCandidateSignalDB
    if signal is CandidateSignal.TRANSCRIPT:
        return (
            child.support.desc(),
            child.kb_corroboration_count.desc(),
            RelationshipCandidateDB.id,
        )
    return (
        child.lift.desc().nulls_last(),
        child.kb_corroboration_count.desc(),
        child.support.desc(),
        RelationshipCandidateDB.id,
    )


# Valid list_ranked review/sort values — the API router validates against these same sets.
ReviewFilter = Literal["all", "reviewed", "unreviewed"]
SortBy = Literal[
    "rank", "lift", "shared_video_count", "kb_corroboration_count", "reviewed_at"
]
SortDir = Literal["asc", "desc"]

# Per-signal display-sort columns (Feature 116): lift/support/corroboration live on the CHILD;
# reviewed_at is pair-level on the parent. The sort reorders the SHOWN page within the head.
_SORT_COLUMNS = {
    "lift": RelationshipCandidateSignalDB.lift,
    "shared_video_count": RelationshipCandidateSignalDB.support,
    "kb_corroboration_count": RelationshipCandidateSignalDB.kb_corroboration_count,
    "reviewed_at": RelationshipCandidateDB.reviewed_at,
}


def _display_order_by(
    sort_by: SortBy, sort_dir: SortDir, signal: CandidateSignal
) -> tuple[Any, ...]:
    # tuple[Any, ...]: SQLAlchemy order_by elements are heterogeneous clause types
    # (InstrumentedAttribute / UnaryExpression) with no single precise annotation.
    col = _SORT_COLUMNS.get(sort_by)
    if (
        col is None
    ):  # "rank" -> the per-signal head ordering (sort_dir has no effect here)
        return _head_order_by(signal)
    ordered = col.desc() if sort_dir == "desc" else col.asc()
    if sort_by in (
        "reviewed_at",
        "lift",
    ):  # nullable (child lift is NULL for transcript; unreviewed rows have no reviewed_at)
        ordered = ordered.nulls_last()
    return (ordered, RelationshipCandidateDB.id)


# asyncpg rejects a statement with > 32,767 bind parameters. Each candidate row
# binds ~14 params (12 create fields + last_generated_at + the uuid7 id default),
# so a single multi-row INSERT breaks at ~2,340 rows — and the generator emits
# thousands. Chunk well under that ceiling.
_UPSERT_CHUNK_SIZE = 1000


class RelationshipCandidateRepository(
    BaseSQLAlchemyRepository[
        RelationshipCandidateDB,
        RelationshipCandidateCreate,
        RelationshipCandidateUpdate,
        uuid.UUID,
    ]
):
    """CRUD + lift-ranked read + idempotent reconciliation for relationship candidates."""

    def __init__(self) -> None:
        super().__init__(RelationshipCandidateDB)

    async def get(
        self, session: AsyncSession, id: uuid.UUID
    ) -> RelationshipCandidateDB | None:
        """Get a relationship candidate by UUID primary key."""
        result = await session.execute(
            select(RelationshipCandidateDB).where(RelationshipCandidateDB.id == id)
        )
        return result.scalar_one_or_none()

    async def upsert_many(
        self,
        session: AsyncSession,
        *,
        candidates: list[RelationshipCandidateCreate],
    ) -> int:
        """Bulk insert/refresh candidates on the canonical pair key.

        ``INSERT ... ON CONFLICT (entity_a_id, entity_b_id) DO UPDATE ... WHERE
        review_status IS NULL`` — a re-run refreshes an unverdicted pair's metrics
        in place (preserving its row identity, so a future verdict survives
        regeneration) and never overwrites a verdicted row. Returns the number of
        distinct pairs upserted.

        The input is deduplicated by canonical pair (last wins) before insert, so
        ON CONFLICT never tries to affect the same row twice in one statement, and
        the insert is chunked under asyncpg's bind-parameter ceiling
        (``_UPSERT_CHUNK_SIZE``) so a multi-thousand-row generation does not exceed it.
        """
        if not candidates:
            return 0

        # Dedupe by canonical pair: a repeated (a, b) in one statement raises
        # "ON CONFLICT DO UPDATE command cannot affect row a second time".
        by_pair: dict[tuple[uuid.UUID, uuid.UUID], RelationshipCandidateCreate] = {
            (c.entity_a_id, c.entity_b_id): c for c in candidates
        }
        deduped = list(by_pair.values())

        now = datetime.now(UTC)
        for start in range(0, len(deduped), _UPSERT_CHUNK_SIZE):
            chunk = deduped[start : start + _UPSERT_CHUNK_SIZE]
            values = [{**c.model_dump(), "last_generated_at": now} for c in chunk]
            insert_stmt = pg_insert(RelationshipCandidateDB).values(values)
            refresh_set: dict[str, Any] = {
                field: insert_stmt.excluded[field] for field in _REFRESHABLE_FIELDS
            }
            refresh_set["last_generated_at"] = insert_stmt.excluded.last_generated_at
            refresh_set["updated_at"] = now
            stmt = insert_stmt.on_conflict_do_update(
                index_elements=["entity_a_id", "entity_b_id"],
                set_=refresh_set,
                where=RelationshipCandidateDB.review_status.is_(None),
            )
            await session.execute(stmt)
        await session.flush()
        return len(deduped)

    async def upsert_signals(
        self,
        session: AsyncSession,
        *,
        signals: list[RelationshipCandidateSignalCreate],
    ) -> int:
        """Bulk insert/refresh per-signal evidence children on ``(candidate_id, signal)``.

        ``INSERT ... ON CONFLICT (candidate_id, signal) DO UPDATE`` refreshes a signal's evidence
        in place, but the UPDATE is **guarded by the parent's verdict** (T027): it applies only
        when the parent is unreviewed. Since ``list_ranked`` now reads a reviewed row's displayed
        metrics FROM the child (Feature 116), an unguarded refresh would silently change a
        reviewed row's lift/support — breaking the same freeze ``upsert_many`` enforces on the
        parent. The guard is on the UPDATE only, so a NEW child still INSERTs onto a reviewed
        parent (the T026b dual-signal calibration attach is preserved); only overwriting an
        existing reviewed child's metrics is blocked. Returns the number of distinct
        ``(pair, signal)`` rows submitted (an INSERT, or an UPDATE that the guard may skip for a
        reviewed parent). Deduped by key and chunked under the bind-parameter ceiling.
        """
        if not signals:
            return 0

        # The UPDATE-on-conflict guard: refresh the child only when its parent has no verdict.
        # A NON-correlated IN over the unreviewed parents' ids, keyed by the conflicting child's
        # candidate_id. An EXISTS here does NOT correlate — an INSERT has no enclosing SELECT, so
        # SQLAlchemy would put `relationship_candidate_signals` in the subquery's own FROM and the
        # predicate would read "does ANY reviewed parent have ANY child", a GLOBAL freeze (cdwa
        # validator 2026-11-22). The IN form references the target child row by name and is per-row.
        # The INSERT path is unaffected, so calibration children still attach to reviewed parents
        # (T026b).
        parent_not_reviewed = RelationshipCandidateSignalDB.candidate_id.in_(
            select(RelationshipCandidateDB.id).where(
                RelationshipCandidateDB.review_status.is_(None)
            )
        )

        # Dedupe by (candidate_id, signal): a repeated key in one statement would raise
        # "ON CONFLICT DO UPDATE command cannot affect row a second time".
        by_key: dict[
            tuple[uuid.UUID, CandidateSignal], RelationshipCandidateSignalCreate
        ] = {(s.candidate_id, s.signal): s for s in signals}
        deduped = list(by_key.values())

        for start in range(0, len(deduped), _UPSERT_CHUNK_SIZE):
            chunk = deduped[start : start + _UPSERT_CHUNK_SIZE]
            # Bind `signal` as its string value (the column is varchar); the id column is
            # left to the server-side uuid7 default (Create carries no id).
            values = [{**s.model_dump(), "signal": s.signal.value} for s in chunk]
            insert_stmt = pg_insert(RelationshipCandidateSignalDB).values(values)
            refresh_set: dict[str, Any] = {
                field: insert_stmt.excluded[field]
                for field in _SIGNAL_REFRESHABLE_FIELDS
            }
            stmt = insert_stmt.on_conflict_do_update(
                index_elements=["candidate_id", "signal"],
                set_=refresh_set,
                where=parent_not_reviewed,
            )
            await session.execute(stmt)
        await session.flush()
        return len(deduped)

    async def list_ranked(
        self,
        session: AsyncSession,
        *,
        eligible_only: bool = False,
        min_support: int = 5,
        signal: CandidateSignal = _DEFAULT_CHANNEL,
        review: ReviewFilter = "all",
        verdicts: tuple[VerdictCategory, ...] = (),
        sort_by: SortBy = "rank",
        sort_dir: SortDir = "desc",
        skip: int = 0,
        limit: int = 50,
        head_only: bool = True,
    ) -> tuple[list[RankedCandidate], int, int]:
        """Return a page of head candidates + (scoped total, pre-scoping total).

        Ordering is PER-SIGNAL on the child (Feature 116, ``_head_order_by``): title/description
        by ``child.lift DESC`` (NULLS LAST), transcript by ``child.support DESC``, each ending in
        the regen-stable ``parent.id`` tiebreak (the upsert preserves a pair's id), so the head
        boundary is deterministic even on ties (Feature 108, §22) — do NOT drop the terminal id.

        ``head_only`` (default True) scopes the result to the queue's HEAD: the per-SIGNAL
        (``signal``) top-``HEAD_CUTOFF`` of the qualifying floor (the CHILD of ``signal`` with
        ``child.support >= 5``) by that signal's ranking. Membership is defined by the child join
        (a pair is "in" a channel iff it has a child of that signal, Feature 116), NOT by
        ``parent.channel``; a dual-signal pair appears in both channels' heads. ``signal`` defaults
        to ``title_description``; callers that omit it see the title/description queue.
        Head membership is independent of the user filters — ``min_support``, ``eligible_only`` and
        ``review`` ({all, reviewed, unreviewed}) subset WITHIN the head, they never promote a
        below-head row into it (Feature 108 §23 /
        FR-001), so those parameters keep their documented "only filters rows, never re-floors the
        ranking" contract. A large ``limit`` cannot reach the tail because the head is bounded to
        ``HEAD_CUTOFF`` rows by construction (FR-004). The API always uses the default; the
        CLI/measurement path passes ``head_only=False`` to read the retained tail (no cap).

        ``sort_by``/``sort_dir`` reorder only the DISPLAYED page (default ``"rank"`` = the lift
        ranking; ``sort_dir`` has no effect on ``"rank"``). They never change head membership or
        either count.

        Returns ``(rows, total, total_before_scoping)``, both over the SAME active-filter
        population so the "N of M" provenance is coherent: ``total`` is how many rows match the
        filters AND are in the head (what a reviewer pages through); ``total_before_scoping`` is
        how many match the filters across the whole ``signal`` channel (FR-006). With no filter
        these are ``HEAD_CUTOFF`` and the full qualifying count for that channel.

        ``signal`` selects the channel (default ``title_description``); head membership and both
        counts are scoped to it, so one channel never evicts another's head (Feature 116).
        """
        # Active filters: the floor (>= 5) merged with any user narrowing. Used for the
        # pre-scoping count and (within the head) for the shown rows.
        # Per-signal scoping lives on the CHILD (Feature 116, cdwa 2026-11-22): a pair is "in" a
        # channel iff it has a child of that signal. `parent.channel` is NO LONGER the scoping
        # mechanism (vestigial; dropped in Migration B). CRITICAL: the outer row filter AND both
        # counts scope by the SAME child predicate as the head — else a dual-signal pair takes a
        # head slot via the join then is filtered out, silently shrinking the head below
        # HEAD_CUTOFF (the same LIMIT-budget trap as the eviction bug).
        child = RelationshipCandidateSignalDB
        active_filters: list[Any] = [
            child.signal == signal,
            # min_support floors on the CHILD's support — the SAME column the head floors on, or
            # §23 (filters only subset within the head) breaks for a dual-signal pair.
            child.support >= max(min_support, 5),
        ]
        if eligible_only:
            # Per-signal: the child's eligibility, not the parent's vestigial column (T027), so a
            # dual-signal pair is filtered by the queried signal's own eligibility.
            active_filters.append(child.both_typed_eligible.is_(True))
        # Review filter subsets WITHIN the head, exactly like eligible_only — it never promotes a
        # below-head row into view, so the head-membership contract (§23) is preserved.
        if review == "reviewed":
            active_filters.append(RelationshipCandidateDB.review_status.isnot(None))
        elif review == "unreviewed":
            active_filters.append(RelationshipCandidateDB.review_status.is_(None))
        if (
            verdicts
        ):  # verdict-CATEGORY dimension; ANDs with the review-state filter, within the head
            active_filters.append(RelationshipCandidateDB.review_status.in_(verdicts))

        # total_before_scoping = the full per-signal population matching the active filters — the
        # "M" in "N of M", about the SAME population as `total`.
        total_before_scoping = (
            await session.execute(
                select(func.count())
                .select_from(RelationshipCandidateDB)
                .join(child, child.candidate_id == RelationshipCandidateDB.id)
                .where(*active_filters)
            )
        ).scalar() or 0

        if head_only:
            # Head membership = the per-signal top-HEAD_CUTOFF of the floor population (the CHILD of
            # `signal`, support >= 5), by the per-signal ranking — NOT of the filtered population,
            # so a narrow min_support cannot drag below-head rows into view (§23). UNIQUE
            # (candidate_id, signal) ⇒ ≤1 join row per parent, so the LIMIT is not dup-inflated.
            head_ids = (
                select(RelationshipCandidateDB.id)
                .join(child, child.candidate_id == RelationshipCandidateDB.id)
                .where(child.signal == signal, child.support >= 5)
                .order_by(*_head_order_by(signal))
                .limit(HEAD_CUTOFF)
            )
            row_where: list[Any] = [
                RelationshipCandidateDB.id.in_(head_ids),
                *active_filters,
            ]
            total = (
                await session.execute(
                    select(func.count())
                    .select_from(RelationshipCandidateDB)
                    .join(child, child.candidate_id == RelationshipCandidateDB.id)
                    .where(*row_where)
                )
            ).scalar() or 0
        else:
            row_where = list(active_filters)
            total = total_before_scoping

        stmt = (
            # Select BOTH the parent (pair identity + verdict) and the queried signal's child
            # (every per-signal metric). The view reads per-signal fields from the child, so a
            # dual-signal pair reports the RIGHT numbers on each channel and Migration B can drop
            # the parent's per-signal columns without touching any reader (T027).
            select(RelationshipCandidateDB, child)
            .join(child, child.candidate_id == RelationshipCandidateDB.id)
            .where(*row_where)
            .order_by(*_display_order_by(sort_by, sort_dir, signal))
            .offset(skip)
            .limit(limit)
            # A bulk Core upsert does not sync cached ORM instances; force the read
            # to reflect committed DB state so a same-session read-after-upsert
            # (and the generator's own re-reads) never return stale metrics.
            .execution_options(populate_existing=True)
        )
        result = await session.execute(stmt)
        rows = [
            RankedCandidate(
                id=parent.id,
                entity_a_id=parent.entity_a_id,
                entity_b_id=parent.entity_b_id,
                channel=signal_row.signal,  # the queried signal
                shared_video_count=signal_row.support,
                lift=signal_row.lift,
                both_typed_eligible=signal_row.both_typed_eligible,
                kb_corroboration_count=signal_row.kb_corroboration_count,
                kb_corroboration_detail=signal_row.kb_corroboration_detail or {},
                channel_video_universe=signal_row.signal_universe,
                review_status=parent.review_status,
                reviewed_at=parent.reviewed_at,
            )
            for parent, signal_row in result.all()
        ]
        return rows, total, total_before_scoping

    async def delete_stale(
        self, session: AsyncSession, *, run_started_at: datetime
    ) -> int:
        """Delete unverdicted pairs not re-emitted by the current run (delete-if-absent).

        A pair re-emitted this run has ``last_generated_at >= run_started_at``; one
        that no longer qualifies keeps its older timestamp and is removed. Verdicted
        rows (``review_status`` set) are never deleted here — the MVP writes no
        verdicts, so this deletes unverdicted stale pairs only. (A future
        mark-no-longer-qualifying transition for verdicted rows is NOT implemented
        yet; it would be added when confirm/reject ships.) Returns rows removed.

        Caller contract: capture ``run_started_at`` BEFORE the first upsert, and
        only call this after a non-empty generation — on an empty/degraded read the
        caller must skip reconciliation or it would wipe every unverdicted row.
        """
        stmt = delete(RelationshipCandidateDB).where(
            RelationshipCandidateDB.last_generated_at < run_started_at,
            RelationshipCandidateDB.review_status.is_(None),
        )
        result = await session.execute(stmt)
        await session.flush()
        return result.rowcount or 0

    async def fetch_cooccurrence_inputs(
        self, session: AsyncSession, *, sources: tuple[str, ...]
    ) -> list[tuple[uuid.UUID, str]]:
        """All ``(entity_id, video_id)`` mention rows on the given channel sources.

        The generator builds the all-pairs co-occurrence graph from these. Scoped to
        ``mention_source IN sources`` (e.g. ``("title", "description")``) and
        ``DISTINCT`` so multiple hits of one entity in one video's title/description
        collapse to a single ``(entity_id, video_id)`` pair — the co-occurrence
        metric is over distinct videos, and distinct also shrinks the result.

        Note: no ``entity_video_exclusion`` (Feature 091 manual unlink) filter is
        applied — the precision calibration was measured on unexcluded title/
        description mentions, so excluding here would diverge the queue from the
        calibrated set. Revisit if confirm/reject later wants exclusions honoured.
        """
        result = await session.execute(
            select(EntityMentionDB.entity_id, EntityMentionDB.video_id)
            .where(EntityMentionDB.mention_source.in_(sources))
            .distinct()
        )
        return [(row[0], row[1]) for row in result.all()]

    async def existing_pair_keys(
        self, session: AsyncSession
    ) -> set[tuple[uuid.UUID, uuid.UUID]]:
        """Every ``(entity_a_id, entity_b_id)`` already present as a candidate parent.

        The transcript generator anti-joins against this so it emits ONLY net-new pairs
        (Feature 116). A transcript pair that already exists as a parent is deferred to the
        dual-signal merge (its own step, with a verdict-preserving guard) — it is NEVER
        upserted here: ``upsert_many`` refreshes ``channel`` and ``lift``
        (``_REFRESHABLE_FIELDS``) and its guard only spares reviewed rows, so an upsert onto
        an unreviewed title/description parent would null its lift and relabel its channel.
        """
        result = await session.execute(
            select(
                RelationshipCandidateDB.entity_a_id,
                RelationshipCandidateDB.entity_b_id,
            )
        )
        return {(row[0], row[1]) for row in result.all()}

    async def transcript_entity_video_counts(
        self, session: AsyncSession
    ) -> tuple[dict[uuid.UUID, int], int]:
        """Per-entity transcript video counts and the transcript universe ``N``.

        ``(counts, N)`` where ``counts[entity_id]`` is the number of DISTINCT videos the
        entity is mentioned in on the transcript channel, and ``N`` is the number of DISTINCT
        videos with >=1 transcript mention. These are the transcript-scoped denominator
        provenance for a transcript candidate (FR-010): they MUST be transcript-scoped (never
        copied from title/description) and are only capturable at generation time, since the
        universe grows monotonically and cannot be reconstructed for an old row. Computed as
        an aggregate (not raw rows) because the transcript channel is large.
        """
        count_rows = (
            await session.execute(
                select(
                    EntityMentionDB.entity_id,
                    func.count(func.distinct(EntityMentionDB.video_id)),
                )
                .where(EntityMentionDB.mention_source == "transcript")
                .group_by(EntityMentionDB.entity_id)
            )
        ).all()
        counts = {row[0]: int(row[1]) for row in count_rows}
        universe = (
            await session.execute(
                select(func.count(func.distinct(EntityMentionDB.video_id))).where(
                    EntityMentionDB.mention_source == "transcript"
                )
            )
        ).scalar() or 0
        return counts, int(universe)

    async def ids_for_pairs(
        self,
        session: AsyncSession,
        *,
        pairs: list[tuple[uuid.UUID, uuid.UUID]],
    ) -> dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID]:
        """Map each canonical ``(entity_a_id, entity_b_id)`` to its parent id.

        Used by the transcript generator to link freshly-upserted parents to their
        per-signal children (``upsert_many`` returns a count, not ids). Chunked under the
        bind-parameter ceiling; a pair with no parent is simply absent from the result.
        """
        out: dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID] = {}
        pair_cols = tuple_(
            RelationshipCandidateDB.entity_a_id, RelationshipCandidateDB.entity_b_id
        )
        for start in range(0, len(pairs), _UPSERT_CHUNK_SIZE):
            chunk = pairs[start : start + _UPSERT_CHUNK_SIZE]
            rows = await session.execute(
                select(
                    RelationshipCandidateDB.entity_a_id,
                    RelationshipCandidateDB.entity_b_id,
                    RelationshipCandidateDB.id,
                ).where(pair_cols.in_(chunk))
            )
            for row in rows.all():
                out[(row[0], row[1])] = row[2]
        return out

    async def count_childless_parents(self, session: AsyncSession) -> int:
        """Parents with NO per-signal child — an Option-C invariant violation (Feature 116).

        Every parent must carry >=1 ``relationship_candidate_signals`` row: the migration
        backfilled them and every generator maintains them. This is the consistency check that
        makes the child-join read (T032) SAFE rather than hopeful — a non-zero count means some
        parent would be invisible under the INNER JOIN (absent, not mis-ranked), on the queue
        the verdicts live on. Usable as a CLI check. Uses a LEFT JOIN ... IS NULL anti-join
        (not a correlated subquery).
        """
        result = await session.execute(
            select(func.count())
            .select_from(RelationshipCandidateDB)
            .outerjoin(
                RelationshipCandidateSignalDB,
                RelationshipCandidateSignalDB.candidate_id
                == RelationshipCandidateDB.id,
            )
            .where(RelationshipCandidateSignalDB.id.is_(None))
        )
        return result.scalar() or 0

    async def fetch_entity_property_rows(
        self, session: AsyncSession, ids: Sequence[uuid.UUID] | None = None
    ) -> list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]]:
        """Entities as ``(id, external_ids, properties)`` for the novelty filter.

        The generator derives each entity's QID (``external_ids['wikidata']['id']``)
        and its captured relation/attribute targets (``properties[field]['qids']``)
        from these rows to build the direct-edge, co-membership, and attribute arms.
        ``ids`` limits the rows to those entities: the graph proximity layer needs only an
        entity and its partners to decide their direct relationships (Feature 123).
        """
        stmt = select(NamedEntity.id, NamedEntity.external_ids, NamedEntity.properties)
        if ids is not None:
            stmt = stmt.where(NamedEntity.id.in_(list(ids)))
        result = await session.execute(stmt)
        return [(row[0], row[1] or {}, row[2] or {}) for row in result.all()]

    async def fetch_entity_property_rows_by_qid(
        self, session: AsyncSession, qids: Collection[str]
    ) -> list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]]:
        """Every entity whose Wikidata id is one of ``qids``, as ``(id, external_ids, properties)``.

        Bound as one array parameter, so a hub's tens of thousands of QIDs stay one statement.
        """
        if not qids:
            return []
        result = await session.execute(
            select(
                NamedEntity.id, NamedEntity.external_ids, NamedEntity.properties
            ).where(
                NamedEntity.external_ids["wikidata"]["id"].astext
                == any_(bindparam("qids", value=sorted(qids), type_=ARRAY(String)))
            )
        )
        return [(row[0], row[1] or {}, row[2] or {}) for row in result.all()]

    def _verdicts(self) -> Subquery:
        """The one rule for "the verdict for a pair", across both homes (Feature 124, FR-003).

        A ``UNION ALL`` of candidate rows that carry a verdict and ``pair_verdicts`` rows whose
        pair has no candidate verdict, so each pair yields at most one row and the candidate's
        verdict takes precedence. Only values in the verdict set count, in either home: a
        status outside it is no verdict and never hides a valid one. A disagreement between
        the homes, and a status outside the set, are reported by audit V1, not resolved here.
        Columns: the pair, ``review_status``, ``provenance``, ``reviewed_by``,
        ``reviewed_at``, ``shared_video_count`` and ``lift`` (null in the second home) and
        ``home``.
        """
        rc = RelationshipCandidateDB
        pv = PairVerdictDB
        verdict_set = get_args(VerdictCategory)
        candidate_home = select(
            rc.entity_a_id,
            rc.entity_b_id,
            rc.review_status,
            rc.provenance,
            rc.reviewed_by,
            rc.reviewed_at,
            rc.shared_video_count,
            rc.lift,
            literal("candidate", String).label("home"),
        ).where(rc.review_status.in_(verdict_set))
        pair_home = select(
            pv.entity_a_id,
            pv.entity_b_id,
            pv.review_status,
            pv.provenance,
            pv.reviewed_by,
            pv.reviewed_at,
            null().cast(Integer).label("shared_video_count"),
            null().cast(Float).label("lift"),
            literal("pair", String).label("home"),
        ).where(
            pv.review_status.in_(verdict_set),
            ~exists().where(
                rc.entity_a_id == pv.entity_a_id,
                rc.entity_b_id == pv.entity_b_id,
                rc.review_status.in_(verdict_set),
            ),
        )
        return union_all(candidate_home, pair_home).subquery("verdicts")

    async def review_status_for(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
        partner_ids: Sequence[uuid.UUID],
    ) -> dict[uuid.UUID, VerdictCategory]:
        """``partner -> verdict`` for the reviewed pairs of ``entity_id`` among ``partner_ids``.

        Read through :meth:`_verdicts`, so a verdict in either home counts (Feature 124). Pairs
        are stored canonically (``entity_a_id < entity_b_id``), so each side is matched on its
        own. An unreviewed pair, or a status outside the verdict set, is absent.
        """
        partners = list(partner_ids)
        if not partners:
            return {}
        v = self._verdicts()
        rows = await session.execute(
            union_all(
                select(v.c.entity_b_id, v.c.review_status).where(
                    v.c.entity_a_id == entity_id, v.c.entity_b_id.in_(partners)
                ),
                select(v.c.entity_a_id, v.c.review_status).where(
                    v.c.entity_b_id == entity_id, v.c.entity_a_id.in_(partners)
                ),
            )
        )
        return {
            partner: cast(VerdictCategory, status) for partner, status in rows.all()
        }

    async def all_verdicts(self, session: AsyncSession) -> list[PairVerdictRow]:
        """Every pair's verdict from both homes, in pair order (the graph loader's read).

        A status outside the verdict set is left out; audit V1 reports it.
        """
        v = self._verdicts()
        rows = await session.execute(
            select(v).order_by(v.c.entity_a_id, v.c.entity_b_id)
        )
        return [
            PairVerdictRow.model_validate(dict(row)) for row in rows.mappings().all()
        ]

    async def verdict_counts(self, session: AsyncSession) -> dict[VerdictCategory, int]:
        """How many pairs hold each verdict, across both homes (the reload's parity check).

        Every verdict is a key, with 0 when none holds it. A status outside the set is not
        counted; audit V1 reports it.
        """
        v = self._verdicts()
        rows = await session.execute(
            select(v.c.review_status, func.count()).group_by(v.c.review_status)
        )
        counts: dict[VerdictCategory, int] = dict.fromkeys(get_args(VerdictCategory), 0)
        for status, n in rows.all():
            counts[cast(VerdictCategory, status)] = n
        return counts

    async def verdict_record_violations(self, session: AsyncSession) -> set[str]:
        """Audit V1: pairs whose verdict does not have exactly one valid home (Feature 124).

        A key is ``<entity_a_id>__<entity_b_id>:<reason>``, one per reason a pair breaks:

        - ``second-home-on-candidate``: a ``pair_verdicts`` row for a pair that has a candidate
          row. The second home is only for pairs that are not candidates, so this covers two
          homes that disagree, two that agree, and a verdict the candidate row does not show
          (regeneration made the pair a candidate after its verdict was recorded).
        - ``candidate-status-outside-set`` / ``pair-status-outside-set``: a stored status that
          is not a ``VerdictCategory``; the lookup treats it as no verdict.
        """
        rc = RelationshipCandidateDB
        pv = PairVerdictDB
        verdict_set = get_args(VerdictCategory)
        found: list[tuple[str, Select[tuple[uuid.UUID, uuid.UUID]]]] = [
            (
                "second-home-on-candidate",
                select(pv.entity_a_id, pv.entity_b_id).join(
                    rc,
                    (rc.entity_a_id == pv.entity_a_id)
                    & (rc.entity_b_id == pv.entity_b_id),
                ),
            ),
            (
                "candidate-status-outside-set",
                select(rc.entity_a_id, rc.entity_b_id).where(
                    rc.review_status.is_not(None),
                    rc.review_status.not_in(verdict_set),
                ),
            ),
            (
                "pair-status-outside-set",
                select(pv.entity_a_id, pv.entity_b_id).where(
                    pv.review_status.not_in(verdict_set)
                ),
            ),
        ]
        keys: set[str] = set()
        for reason, query in found:
            for a, b in (await session.execute(query)).all():
                keys.add(f"{a}__{b}:{reason}")
        return keys

    async def candidate_verdicts_for(
        self, session: AsyncSession, pairs: Collection[tuple[uuid.UUID, uuid.UUID]]
    ) -> dict[tuple[uuid.UUID, uuid.UUID], StoredVerdict]:
        """The verdict columns of the candidate rows among canonical ``pairs`` (import planning).

        Every candidate row is returned, reviewed or not; a pair with no row is absent.
        """
        if not pairs:
            return {}
        rc = RelationshipCandidateDB
        rows = await session.execute(
            select(
                rc.entity_a_id,
                rc.entity_b_id,
                rc.review_status,
                rc.review_taxonomy_version,
                rc.reviewed_by,
                rc.reviewed_at,
                rc.provenance,
            ).where(tuple_(rc.entity_a_id, rc.entity_b_id).in_(list(pairs)))
        )
        return {(r.entity_a_id, r.entity_b_id): _stored(r) for r in rows.all()}

    async def pair_verdicts_for(
        self, session: AsyncSession, pairs: Collection[tuple[uuid.UUID, uuid.UUID]]
    ) -> dict[tuple[uuid.UUID, uuid.UUID], StoredVerdict]:
        """The ``pair_verdicts`` rows among canonical ``pairs`` (import planning)."""
        if not pairs:
            return {}
        pv = PairVerdictDB
        rows = await session.execute(
            select(
                pv.entity_a_id,
                pv.entity_b_id,
                pv.review_status,
                pv.review_taxonomy_version,
                pv.reviewed_by,
                pv.reviewed_at,
                pv.provenance,
            ).where(tuple_(pv.entity_a_id, pv.entity_b_id).in_(list(pairs)))
        )
        return {(r.entity_a_id, r.entity_b_id): _stored(r) for r in rows.all()}

    async def pair_verdicts_on_candidates(
        self, session: AsyncSession
    ) -> list[tuple[tuple[uuid.UUID, uuid.UUID], StoredVerdict, StoredVerdict]]:
        """``pair_verdicts`` rows whose pair has a candidate row, with both homes' columns (#450).

        Each item is ``(pair, pair_verdicts row, candidate row)``, in pair order: the pairs a
        generation run made candidates after their verdicts were recorded, which audit V1
        reports as ``second-home-on-candidate``.
        """
        rc = RelationshipCandidateDB
        pv = PairVerdictDB
        rows = await session.execute(
            select(
                pv.entity_a_id,
                pv.entity_b_id,
                pv.review_status,
                pv.review_taxonomy_version,
                pv.reviewed_by,
                pv.reviewed_at,
                pv.provenance,
                rc.review_status.label("c_review_status"),
                rc.review_taxonomy_version.label("c_review_taxonomy_version"),
                rc.reviewed_by.label("c_reviewed_by"),
                rc.reviewed_at.label("c_reviewed_at"),
                rc.provenance.label("c_provenance"),
            )
            .join(
                rc,
                (rc.entity_a_id == pv.entity_a_id) & (rc.entity_b_id == pv.entity_b_id),
            )
            .order_by(pv.entity_a_id, pv.entity_b_id)
        )
        return [
            (
                (r.entity_a_id, r.entity_b_id),
                _stored(r),
                StoredVerdict(
                    review_status=r.c_review_status,
                    review_taxonomy_version=r.c_review_taxonomy_version,
                    reviewed_by=r.c_reviewed_by,
                    reviewed_at=r.c_reviewed_at,
                    provenance=r.c_provenance or {},
                ),
            )
            for r in rows.all()
        ]

    async def delete_pair_verdict(
        self, session: AsyncSession, *, entity_a_id: uuid.UUID, entity_b_id: uuid.UUID
    ) -> int:
        """Delete the ``pair_verdicts`` row of one canonical pair; returns the rows deleted."""
        pv = PairVerdictDB
        result = await session.execute(
            delete(pv).where(
                pv.entity_a_id == entity_a_id, pv.entity_b_id == entity_b_id
            )
        )
        return result.rowcount or 0

    async def set_candidate_verdict(
        self,
        session: AsyncSession,
        *,
        entity_a_id: uuid.UUID,
        entity_b_id: uuid.UUID,
        values: VerdictValues,
        expected_status: str | None,
    ) -> int:
        """Write a verdict onto a candidate row still holding ``expected_status``.

        A compare-and-set: it updates the row only if its ``review_status`` is still the one
        the caller planned against, and returns the rows updated (0 or 1), so a row deleted or
        re-judged in between is not overwritten. Sets only the verdict columns and
        ``updated_at``; the provenance's verdict keys and timestamps are replaced and its
        generation keys kept.
        """
        rc = RelationshipCandidateDB
        dropped = sorted(VERDICT_PROVENANCE_KEYS | VERDICT_TIMESTAMP_KEYS)
        result = await session.execute(
            update(rc)
            .where(
                rc.entity_a_id == entity_a_id,
                rc.entity_b_id == entity_b_id,
                rc.review_status.is_not_distinct_from(expected_status),
            )
            .values(
                review_status=values.review_status,
                review_taxonomy_version=values.review_taxonomy_version,
                reviewed_by=values.reviewed_by,
                reviewed_at=values.reviewed_at,
                provenance=rc.provenance.op("-")(
                    bindparam("dropped", dropped, type_=ARRAY(String))
                ).op("||")(bindparam("added", values.provenance, type_=JSONB)),
                updated_at=func.now(),
            )
        )
        return result.rowcount or 0

    async def upsert_pair_verdict(
        self, session: AsyncSession, *, verdict: PairVerdictCreate
    ) -> None:
        """Insert or replace a verdict in ``pair_verdicts``, keyed by the canonical pair.

        ``updated_at`` is set explicitly, because ``ON CONFLICT DO UPDATE`` does not fire the
        ORM's ``onupdate``.
        """
        insert_stmt = pg_insert(PairVerdictDB).values(**verdict.model_dump())
        await session.execute(
            insert_stmt.on_conflict_do_update(
                index_elements=["entity_a_id", "entity_b_id"],
                set_={
                    "review_status": insert_stmt.excluded.review_status,
                    "review_taxonomy_version": insert_stmt.excluded.review_taxonomy_version,
                    "reviewed_by": insert_stmt.excluded.reviewed_by,
                    "reviewed_at": insert_stmt.excluded.reviewed_at,
                    "provenance": insert_stmt.excluded.provenance,
                    "updated_at": func.now(),
                },
            )
        )

    async def fetch_entity_summaries(
        self, session: AsyncSession, *, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[str, str]]:
        """Map ``entity_id -> (canonical_name, entity_type)`` for display/navigation.

        Batched for the ids on one page of the queue, so the read-only list endpoint
        resolves both ends of each pair in a single query (no N+1).
        """
        if not ids:
            return {}
        result = await session.execute(
            select(
                NamedEntity.id, NamedEntity.canonical_name, NamedEntity.entity_type
            ).where(NamedEntity.id.in_(ids))
        )
        return {row[0]: (row[1], row[2]) for row in result.all()}

    async def latest_generated_at(self, session: AsyncSession) -> datetime | None:
        """The most recent generation time across candidates, or None if empty.

        Lets the read endpoint report how current the queue is.
        """
        result = await session.execute(
            select(func.max(RelationshipCandidateDB.last_generated_at))
        )
        return result.scalar_one_or_none()

    async def start_run(
        self, session: AsyncSession, *, channel: str, generator_version: str
    ) -> RelationshipCandidateGenerationRunDB | None:
        """Insert a 'running' generation run, or return None if one is already active.

        The partial unique index on ``channel WHERE status='running'`` is the real
        concurrency guard; the insert is wrapped in a SAVEPOINT so a concurrent-run
        IntegrityError rolls back only this insert, leaving the transaction usable.
        """
        run = RelationshipCandidateGenerationRunDB(
            channel=channel, status="running", generator_version=generator_version
        )
        try:
            async with session.begin_nested():
                session.add(run)
                await session.flush()
        except IntegrityError:
            return None
        await session.refresh(run)
        return run

    async def finish_run(
        self,
        session: AsyncSession,
        *,
        run_id: uuid.UUID,
        status: str,
        channel_video_universe: int,
        corpus_size: int,
        candidates_written: int,
        candidates_removed: int,
    ) -> None:
        """Transition a run to a terminal status with its result counts.

        Guarded by ``status='running'`` so a run already reaped is not resurrected.
        """
        await session.execute(
            update(RelationshipCandidateGenerationRunDB)
            .where(
                RelationshipCandidateGenerationRunDB.id == run_id,
                RelationshipCandidateGenerationRunDB.status == "running",
            )
            .values(
                status=status,
                channel_video_universe=channel_video_universe,
                corpus_size=corpus_size,
                candidates_written=candidates_written,
                candidates_removed=candidates_removed,
                completed_at=datetime.now(UTC),
            )
        )
        await session.flush()


def _stored(row: Row[Any]) -> StoredVerdict:
    return StoredVerdict(
        review_status=row.review_status,
        review_taxonomy_version=row.review_taxonomy_version,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        provenance=row.provenance or {},
    )
