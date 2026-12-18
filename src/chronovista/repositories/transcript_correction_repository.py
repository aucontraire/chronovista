"""
Repository for TranscriptCorrection database operations.

Provides append-only audit log access following the repository pattern.
Records are immutable once created (FR-018): update() and delete() raise
NotImplementedError.

This repository supports Feature 033: Transcript Corrections Audit (FR-012,
FR-018, NFR-005).
"""

from __future__ import annotations

import datetime
from collections.abc import Collection
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, distinct, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.transcript_rules import (
    UndoRecord,
    correction_undo_state,
    effective_text_sql,
    language_code_matches,
    segment_agrees_with_history,
)
from chronovista.models.batch_correction_models import (
    BatchListItem,
    CorrectionPattern,
    TypeCount,
    VideoCount,
)
from chronovista.models.enums import REPAIR_NOTE, CorrectionType
from chronovista.models.transcript_correction import TranscriptCorrectionCreate
from chronovista.repositories.base import BaseSQLAlchemyRepository
from chronovista.utils.text import normalize_segment_text

#: Ids per statement for Feature 125's bulk reads (asyncpg caps a statement at 32,767
#: parameters). Shared by the history reads here and the repair's mention lookups.
ID_CHUNK = 5_000


class TranscriptCorrectionRepository(
    BaseSQLAlchemyRepository[
        TranscriptCorrectionDB,
        TranscriptCorrectionCreate,
        TranscriptCorrectionCreate,  # No separate Update schema — immutable
        UUID,
    ]
):
    """Repository for TranscriptCorrection database operations.

    This is an **append-only** repository. The ``update()`` and ``delete()``
    methods are overridden to raise ``NotImplementedError`` because transcript
    corrections form an immutable audit trail (FR-018).

    Attributes
    ----------
    model : type[TranscriptCorrectionDB]
        The SQLAlchemy model class for transcript corrections.
    """

    def __init__(self) -> None:
        """Initialize repository with TranscriptCorrection model."""
        super().__init__(TranscriptCorrectionDB)

    # ------------------------------------------------------------------
    # Immutability guards (FR-018)
    # ------------------------------------------------------------------

    async def update(
        self,
        session: AsyncSession,
        *,
        db_obj: TranscriptCorrectionDB,
        obj_in: TranscriptCorrectionCreate | dict[str, Any],
    ) -> TranscriptCorrectionDB:
        """Raise unconditionally — corrections are immutable.

        Raises
        ------
        NotImplementedError
            Always. Transcript corrections are an append-only audit table.
        """
        raise NotImplementedError(
            "TranscriptCorrection records are immutable — append-only audit table"
        )

    async def delete(
        self,
        session: AsyncSession,
        *,
        id: UUID,
    ) -> TranscriptCorrectionDB | None:
        """Raise unconditionally — corrections are immutable.

        Raises
        ------
        NotImplementedError
            Always. Transcript corrections are an append-only audit table.
        """
        raise NotImplementedError(
            "TranscriptCorrection records are immutable — append-only audit table"
        )

    # ------------------------------------------------------------------
    # Primary-key lookups
    # ------------------------------------------------------------------

    async def get(
        self,
        session: AsyncSession,
        id: UUID,
    ) -> TranscriptCorrectionDB | None:
        """
        Get a correction by its UUID primary key.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        id : UUID
            Correction primary key (UUIDv7).

        Returns
        -------
        Optional[TranscriptCorrectionDB]
            The correction if found, None otherwise.
        """
        result = await session.execute(
            select(TranscriptCorrectionDB).where(TranscriptCorrectionDB.id == id)
        )
        return result.scalar_one_or_none()

    async def exists(
        self,
        session: AsyncSession,
        id: UUID,
    ) -> bool:
        """
        Check if a correction exists by UUID primary key.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        id : UUID
            Correction primary key (UUIDv7).

        Returns
        -------
        bool
            True if the correction exists, False otherwise.
        """
        result = await session.execute(
            select(TranscriptCorrectionDB.id).where(TranscriptCorrectionDB.id == id)
        )
        return result.first() is not None

    # ------------------------------------------------------------------
    # Domain-specific queries
    # ------------------------------------------------------------------

    async def get_by_segment(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
        segment_id: int,
        *,
        skip: int = 0,
        limit: int = 50,
    ) -> list[TranscriptCorrectionDB]:
        """
        Get corrections for a specific segment, ordered by version DESC.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        segment_id : int
            FK to transcript_segments.id.
        skip : int, optional
            Number of rows to skip (default 0).
        limit : int, optional
            Maximum rows to return (default 50).

        Returns
        -------
        list[TranscriptCorrectionDB]
            Corrections ordered by version_number DESC (newest first).
        """
        stmt = (
            select(TranscriptCorrectionDB)
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    language_code_matches(
                        TranscriptCorrectionDB.language_code, language_code
                    ),
                    TranscriptCorrectionDB.segment_id == segment_id,
                )
            )
            .order_by(TranscriptCorrectionDB.version_number.desc())
            .offset(skip)
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_video(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
        *,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[TranscriptCorrectionDB], int]:
        """
        Get paginated corrections for a video transcript.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        skip : int, optional
            Number of rows to skip (default 0).
        limit : int, optional
            Maximum rows to return (default 50).

        Returns
        -------
        tuple[list[TranscriptCorrectionDB], int]
            A tuple of (items, total_count). ``total_count`` reflects all
            corrections for the (video_id, language_code) pair, not just
            the current page.
        """
        # Count query first
        count_stmt = (
            select(func.count())
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    TranscriptCorrectionDB.language_code == language_code,
                )
            )
            .select_from(TranscriptCorrectionDB)
        )
        count_result = await session.execute(count_stmt)
        total = count_result.scalar_one()

        # Items query
        items_stmt = (
            select(TranscriptCorrectionDB)
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    TranscriptCorrectionDB.language_code == language_code,
                )
            )
            .order_by(TranscriptCorrectionDB.corrected_at.desc())
            .offset(skip)
            .limit(limit)
        )
        items_result = await session.execute(items_stmt)
        items = list(items_result.scalars().all())

        return items, total

    async def count_by_video(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
    ) -> int:
        """
        Count total corrections for a video transcript.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.

        Returns
        -------
        int
            Total number of corrections for the (video_id, language_code) pair.
        """
        stmt = (
            select(func.count())
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    TranscriptCorrectionDB.language_code == language_code,
                )
            )
            .select_from(TranscriptCorrectionDB)
        )
        result = await session.execute(stmt)
        return result.scalar_one()

    async def count_by_segment(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
        segment_id: int,
    ) -> int:
        """
        Count total corrections for a single transcript segment.

        Companion to :meth:`get_by_segment` for pagination totals (issue #256).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        segment_id : int
            Transcript segment primary key.

        Returns
        -------
        int
            Total corrections for the (video_id, language_code, segment_id) tuple.
        """
        stmt = (
            select(func.count())
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    language_code_matches(
                        TranscriptCorrectionDB.language_code, language_code
                    ),
                    TranscriptCorrectionDB.segment_id == segment_id,
                )
            )
            .select_from(TranscriptCorrectionDB)
        )
        result = await session.execute(stmt)
        return result.scalar_one()

    async def get_all_filtered(
        self,
        session: AsyncSession,
        *,
        video_ids: list[str] | None = None,
        correction_type: CorrectionType | None = None,
        since: datetime.datetime | None = None,
        until: datetime.datetime | None = None,
    ) -> list[TranscriptCorrectionDB]:
        """
        Get corrections matching the provided filters.

        All filters are optional and combined with AND semantics.  When no
        filters are supplied every correction record is returned.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str] or None, optional
            If provided, restrict results to these YouTube video IDs.
        correction_type : CorrectionType or None, optional
            If provided, restrict results to this correction type.
        since : datetime or None, optional
            Inclusive lower bound (``>=``) on ``corrected_at``.
        until : datetime or None, optional
            Inclusive upper bound (``<=``) on ``corrected_at``.  Date-only
            values (``time() == 00:00:00``) are interpreted as end-of-day
            (``23:59:59.999999``).

        Returns
        -------
        list[TranscriptCorrectionDB]
            Matching corrections ordered by ``corrected_at`` ascending.
        """
        conditions: list[Any] = []

        if video_ids is not None:
            conditions.append(TranscriptCorrectionDB.video_id.in_(video_ids))

        if correction_type is not None:
            conditions.append(
                TranscriptCorrectionDB.correction_type == correction_type.value
            )

        if since is not None:
            conditions.append(TranscriptCorrectionDB.corrected_at >= since)

        if until is not None:
            # Interpret date-only values (midnight) as end-of-day
            effective_until = until
            if until.time() == datetime.time(0, 0, 0):
                effective_until = until.replace(
                    hour=23, minute=59, second=59, microsecond=999999
                )
            conditions.append(TranscriptCorrectionDB.corrected_at <= effective_until)

        stmt = select(TranscriptCorrectionDB)
        if conditions:
            stmt = stmt.where(and_(*conditions))
        stmt = stmt.order_by(TranscriptCorrectionDB.corrected_at.asc())

        result = await session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    # Aggregate statistics (Feature 036 — T007)
    # ------------------------------------------------------------------

    async def get_stats(
        self,
        session: AsyncSession,
        *,
        language: str | None = None,
        top: int = 10,
    ) -> dict[str, Any]:
        """
        Compute aggregate correction statistics.

        Returns a dict whose keys match the ``CorrectionStats`` model fields
        so the service layer can construct the model via
        ``CorrectionStats(**result)``.

        Uses at most 3 SQL round-trips:
        1. Conditional aggregation for totals (corrections, reverts,
           unique segments, unique videos).
        2. GROUP BY correction_type for the ``by_type`` breakdown.
        3. Top-N most-corrected videos with LEFT JOIN for title.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        language : str or None, optional
            If provided, restrict statistics to corrections with this
            ``language_code``.
        top : int, optional
            Number of top videos to return (default 10).

        Returns
        -------
        dict[str, Any]
            Keys: ``total_corrections``, ``total_reverts``,
            ``unique_segments``, ``unique_videos``, ``by_type``,
            ``top_videos``.
        """
        revert_value = CorrectionType.REVERT.value

        # Shared language filter condition
        lang_conditions: list[Any] = []
        if language is not None:
            lang_conditions.append(
                language_code_matches(TranscriptCorrectionDB.language_code, language)
            )

        # ---- Query 1: conditional aggregation for scalar totals ----
        is_not_revert = TranscriptCorrectionDB.correction_type != revert_value
        is_revert = TranscriptCorrectionDB.correction_type == revert_value

        totals_stmt = select(
            func.count(case((is_not_revert, 1))).label("total_corrections"),
            func.count(case((is_revert, 1))).label("total_reverts"),
            func.count(
                distinct(case((is_not_revert, TranscriptCorrectionDB.segment_id)))
            ).label("unique_segments"),
            func.count(
                distinct(case((is_not_revert, TranscriptCorrectionDB.video_id)))
            ).label("unique_videos"),
        ).select_from(TranscriptCorrectionDB)
        if lang_conditions:
            totals_stmt = totals_stmt.where(and_(*lang_conditions))

        totals_result = await session.execute(totals_stmt)
        totals_row = totals_result.one()

        # ---- Query 2: by_type breakdown (excluding reverts) ----
        by_type_conditions = [is_not_revert] + lang_conditions
        by_type_stmt = (
            select(
                TranscriptCorrectionDB.correction_type,
                func.count().label("cnt"),
            )
            .where(and_(*by_type_conditions))
            .group_by(TranscriptCorrectionDB.correction_type)
            .order_by(func.count().desc())
            .select_from(TranscriptCorrectionDB)
        )

        by_type_result = await session.execute(by_type_stmt)
        by_type = [
            TypeCount(correction_type=row.correction_type, count=row.cnt)
            for row in by_type_result.all()
        ]

        # ---- Query 3: top N most-corrected videos (excluding reverts) ----
        top_conditions = [is_not_revert] + lang_conditions
        top_subq = (
            select(
                TranscriptCorrectionDB.video_id,
                func.count().label("cnt"),
            )
            .where(and_(*top_conditions))
            .group_by(TranscriptCorrectionDB.video_id)
            .order_by(func.count().desc())
            .limit(top)
            .subquery()
        )

        top_stmt = (
            select(
                top_subq.c.video_id,
                VideoDB.title,
                top_subq.c.cnt,
            )
            .outerjoin(VideoDB, top_subq.c.video_id == VideoDB.video_id)
            .order_by(top_subq.c.cnt.desc())
        )

        top_result = await session.execute(top_stmt)
        top_videos = [
            VideoCount(video_id=row.video_id, title=row.title, count=row.cnt)
            for row in top_result.all()
        ]

        return {
            "total_corrections": totals_row.total_corrections,
            "total_reverts": totals_row.total_reverts,
            "unique_segments": totals_row.unique_segments,
            "unique_videos": totals_row.unique_videos,
            "by_type": by_type,
            "top_videos": top_videos,
        }

    # ------------------------------------------------------------------
    # Pattern discovery (Feature 036 — T008)
    # ------------------------------------------------------------------

    async def get_correction_patterns(
        self,
        session: AsyncSession,
        *,
        min_occurrences: int = 2,
        limit: int = 25,
        show_completed: bool = False,
        with_remaining: bool = True,
    ) -> list[CorrectionPattern]:
        """
        Discover recurring correction patterns across all transcripts.

        Groups transcript corrections by ``(original_text, corrected_text)``
        pairs (excluding reverts) and counts how many distinct segments share
        each pattern.  For each pair a ``remaining_matches`` count is computed
        by scanning transcript segments whose *effective text* (respecting
        ``has_correction``) still contains the original text — i.e. segments
        that have not yet been corrected.

        That count is the expensive part: one query per pair, and ``limit`` is
        applied afterwards, so every pair is counted however few are returned.
        Measured over 106 pairs on a ~2M-segment corpus it was 4.68s against
        0.13s for the grouping query — and 101 of those 106 counts came back
        zero. Callers that never read ``remaining_matches`` should pass
        ``with_remaining=False``.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        min_occurrences : int, optional
            Minimum number of distinct segments with this correction before
            the pattern is included (default 2).
        limit : int, optional
            Maximum number of patterns to return (default 25).
        show_completed : bool, optional
            If ``False`` (default), exclude patterns where
            ``remaining_matches == 0`` (all instances already corrected).
        with_remaining : bool, optional
            If ``True`` (default), count remaining matches per pair and order
            by that count. If ``False``, skip the counts entirely, leave
            ``remaining_matches`` as ``None`` and order by ``occurrences``.

        Returns
        -------
        list[CorrectionPattern]
            Patterns limited to *limit* rows, sorted by ``remaining_matches``
            DESC when it was computed and by ``occurrences`` DESC otherwise.

        Raises
        ------
        ValueError
            If ``show_completed=False`` is combined with
            ``with_remaining=False``. Excluding fully-applied patterns is a
            filter on a count that would not be computed, so the combination
            has no coherent meaning and silently returning everything would
            be worse than refusing.
        """
        if not with_remaining and not show_completed:
            raise ValueError(
                "show_completed=False requires with_remaining=True: patterns "
                "cannot be filtered by a remaining-match count that is not "
                "computed."
            )
        revert_value = CorrectionType.REVERT.value

        # ---- Step 1: grouped pairs with occurrence counts ----
        pairs_stmt = (
            select(
                TranscriptCorrectionDB.original_text,
                TranscriptCorrectionDB.corrected_text,
                func.count(distinct(TranscriptCorrectionDB.segment_id)).label(
                    "occurrences"
                ),
            )
            .where(TranscriptCorrectionDB.correction_type != revert_value)
            .group_by(
                TranscriptCorrectionDB.original_text,
                TranscriptCorrectionDB.corrected_text,
            )
            .having(
                func.count(distinct(TranscriptCorrectionDB.segment_id))
                >= min_occurrences
            )
        )

        pairs_result = await session.execute(pairs_stmt)
        pairs = pairs_result.all()

        if not pairs:
            return []

        if not with_remaining:
            # The whole cost of this method is the loop below. Skipping it is
            # not an optimisation of the counting — it is not counting.
            # Ordering falls back to `occurrences`, which the grouping query
            # already produced, and which does not tie 95% of rows the way a
            # remaining-match count does once most corrections are applied.
            uncounted: list[CorrectionPattern] = [
                CorrectionPattern(
                    original_text=row.original_text,
                    corrected_text=row.corrected_text,
                    occurrences=row.occurrences,
                    remaining_matches=None,
                )
                for row in pairs
            ]
            uncounted.sort(key=lambda p: p.occurrences, reverse=True)
            return uncounted[:limit]

        # ---- Step 2: remaining_matches for each pair ----
        # Build the effective text expression for transcript segments
        effective_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )

        patterns: list[CorrectionPattern] = []
        for row in pairs:
            # One count per pair, and `limit` is applied after this loop, so
            # every pair is scanned however few are returned. Filtering the RAW
            # text/corrected_text columns first gives PostgreSQL an
            # index-eligible predicate (idx_segments_text_trgm /
            # idx_segments_corrected_text_trgm); the CASE expression alone is
            # opaque to those indexes and turns each iteration into a parallel
            # seq scan of the whole segment corpus.
            remaining_stmt = (
                select(func.count())
                .select_from(TranscriptSegmentDB)
                .where(
                    or_(
                        TranscriptSegmentDB.text.contains(row.original_text),
                        TranscriptSegmentDB.corrected_text.contains(row.original_text),
                    ),
                    # The super-set is a candidate filter only. This keeps the
                    # exact semantics: a segment whose raw text matches but
                    # whose correction removed the phrase is not remaining.
                    effective_text.contains(row.original_text),
                )
            )
            remaining_result = await session.execute(remaining_stmt)
            remaining = remaining_result.scalar_one()

            if not show_completed and remaining == 0:
                continue

            patterns.append(
                CorrectionPattern(
                    original_text=row.original_text,
                    corrected_text=row.corrected_text,
                    occurrences=row.occurrences,
                    remaining_matches=remaining,
                )
            )

        # Sort by remaining_matches DESC, then limit. Every pattern on this
        # path has a computed count; the `or 0` satisfies the optional type
        # without inventing an ordering for a value that cannot occur here.
        patterns.sort(key=lambda p: p.remaining_matches or 0, reverse=True)
        return patterns[:limit]

    async def get_by_batch_id(
        self,
        session: AsyncSession,
        batch_id: UUID,
    ) -> list[TranscriptCorrectionDB]:
        """
        Get all corrections belonging to a specific batch.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        batch_id : UUID
            The batch identifier (UUIDv7).

        Returns
        -------
        list[TranscriptCorrectionDB]
            Corrections sharing the given batch_id, ordered by
            ``corrected_at`` ascending.
        """
        stmt = (
            select(TranscriptCorrectionDB)
            .where(TranscriptCorrectionDB.batch_id == batch_id)
            .order_by(TranscriptCorrectionDB.corrected_at.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_batch_list(
        self,
        session: AsyncSession,
        *,
        offset: int = 0,
        limit: int = 20,
        corrected_by_user_id: str | None = None,
    ) -> list[BatchListItem]:
        """
        List batch correction groups with aggregated metadata.

        Aggregates corrections by ``batch_id`` (excluding NULLs), returning
        summary rows sorted by earliest ``corrected_at`` descending (most
        recent batches first).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        offset : int, optional
            Number of rows to skip (default 0).
        limit : int, optional
            Maximum rows to return (default 20).
        corrected_by_user_id : str or None, optional
            If provided, restrict to batches by this user/actor.

        Returns
        -------
        list[BatchListItem]
            Summary rows for each batch group.
        """
        conditions: list[Any] = [
            TranscriptCorrectionDB.batch_id.isnot(None),
        ]
        if corrected_by_user_id is not None:
            conditions.append(
                TranscriptCorrectionDB.corrected_by_user_id == corrected_by_user_id
            )

        stmt = (
            select(
                TranscriptCorrectionDB.batch_id,
                func.count().label("correction_count"),
                func.min(TranscriptCorrectionDB.corrected_by_user_id).label(
                    "corrected_by_user_id"
                ),
                func.min(TranscriptCorrectionDB.original_text).label("pattern"),
                func.min(TranscriptCorrectionDB.corrected_text).label("replacement"),
                func.min(TranscriptCorrectionDB.corrected_at).label("batch_timestamp"),
            )
            .where(and_(*conditions))
            .group_by(TranscriptCorrectionDB.batch_id)
            .order_by(func.min(TranscriptCorrectionDB.corrected_at).desc())
            .offset(offset)
            .limit(limit)
        )

        result = await session.execute(stmt)
        return [
            BatchListItem(
                batch_id=row.batch_id,
                correction_count=row.correction_count,
                corrected_by_user_id=row.corrected_by_user_id or "",
                pattern=row.pattern or "",
                replacement=row.replacement or "",
                batch_timestamp=row.batch_timestamp,
            )
            for row in result.all()
        ]

    async def get_latest_version(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
        segment_id: int,
    ) -> int:
        """
        Get the highest version_number for a segment's correction chain.

        Uses ``SELECT ... FOR UPDATE`` to prevent concurrent inserts from
        creating duplicate version numbers (NFR-005).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        segment_id : int
            FK to transcript_segments.id.

        Returns
        -------
        int
            The highest version_number, or 0 if no corrections exist yet.
        """
        # Lock the matching rows first, then compute max in Python.
        # PostgreSQL does not allow FOR UPDATE with aggregate functions.
        stmt = (
            select(TranscriptCorrectionDB.version_number)
            .where(
                and_(
                    TranscriptCorrectionDB.video_id == video_id,
                    TranscriptCorrectionDB.language_code == language_code,
                    TranscriptCorrectionDB.segment_id == segment_id,
                )
            )
            .with_for_update()
        )
        result = await session.execute(stmt)
        versions = result.scalars().all()
        return max(versions) if versions else 0

    async def get_undo_history(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str,
        segment_id: int,
    ) -> list[UndoRecord]:
        """Return every correction record of one segment, as the undo rule reads them.

        Ordered by version, then id (UUIDv7, creation order). Takes no lock: a writer
        holds the segment's lock (``TranscriptSegmentRepository.lock_for_history``)
        before calling this, and readers (the history API, the revert preview, dry
        runs) must never block a writer (Feature 125).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video ID, as stored.
        language_code : str
            The transcript's stored language code, compared exactly (T2: this is a
            row's own key, not a code from outside).
        segment_id : int
            FK to transcript_segments.id.

        Returns
        -------
        list[UndoRecord]
            The segment's records, oldest first.
        """
        stmt = (
            select(TranscriptCorrectionDB)
            .where(
                TranscriptCorrectionDB.video_id == video_id,
                TranscriptCorrectionDB.language_code == language_code,
                TranscriptCorrectionDB.segment_id == segment_id,
            )
            .order_by(TranscriptCorrectionDB.version_number, TranscriptCorrectionDB.id)
        )
        rows = (await session.execute(stmt)).scalars().all()
        return [undo_record(row) for row in rows]

    async def get_correction_metadata(
        self, session: AsyncSession, segment_ids: list[int]
    ) -> dict[int, tuple[datetime.datetime | None, int]]:
        """Return per-segment correction metadata for a set of segments.

        One grouped query for a page of segments (avoids an N+1 over rows):
        for each segment id, the latest ``corrected_at`` and the correction
        count.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segment_ids : list[int]
            Segment primary keys (typically one page of results).

        Returns
        -------
        dict[int, tuple[datetime.datetime | None, int]]
            Maps ``segment_id`` -> ``(latest_corrected_at, correction_count)``
            for segments that have at least one correction. Empty when
            ``segment_ids`` is empty.
        """
        if not segment_ids:
            return {}
        stmt = (
            select(
                TranscriptCorrectionDB.segment_id,
                func.max(TranscriptCorrectionDB.corrected_at).label(
                    "latest_corrected_at"
                ),
                func.count().label("correction_count"),
            )
            .where(TranscriptCorrectionDB.segment_id.in_(segment_ids))
            .group_by(TranscriptCorrectionDB.segment_id)
        )
        result = await session.execute(stmt)
        return {
            row.segment_id: (row.latest_corrected_at, row.correction_count)
            for row in result.all()
        }

    async def history_state_violations(self, session: AsyncSession) -> set[str]:
        """Segments whose stored state is not what their history derives (T8).

        For every segment with a correction history, the undo rule
        (``correction_undo_state``) derives whether it should be corrected and with
        which text. A segment is reported when its stored ``has_correction`` or
        ``corrected_text`` differs, or when its history needs
        ``corrections repair-history`` (Feature 125, #431).

        Parameters
        ----------
        session : AsyncSession
            Database session (the audit's read-only snapshot).

        Returns
        -------
        set[str]
            The violating segments' ids.
        """
        violations: set[str] = set()
        for segment_id, (raw_text, has_correction, corrected_text, history) in (
            await self.segment_histories(session, None)
        ).items():
            state = correction_undo_state(history, original_text=raw_text)
            if not segment_agrees_with_history(
                state,
                has_correction=has_correction,
                corrected_text=corrected_text,
                fold=normalize_segment_text,
            ):
                violations.add(str(segment_id))
        return violations

    async def undone_correction_ids(
        self, session: AsyncSession, segment_ids: Collection[int]
    ) -> set[UUID]:
        """The corrections of these segments that a revert has undone (Feature 125).

        Judged by the undo rule over each segment's whole history, so a filtered
        export marks a correction undone even when the revert that undid it is
        outside the filter (FR-022).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segment_ids : Collection[int]
            The segments whose corrections are asked about.

        Returns
        -------
        set[UUID]
            Ids of their undone corrections.
        """
        undone: set[UUID] = set()
        for raw_text, _flag, _corrected, history in (
            await self.segment_histories(session, segment_ids)
        ).values():
            undone |= correction_undo_state(history, original_text=raw_text).undone
        return undone

    async def revert_link_constraint_is_valid(self, session: AsyncSession) -> bool:
        """Whether ``chk_transcript_corrections_revert_link`` has been validated.

        Parameters
        ----------
        session : AsyncSession
            Database session.

        Returns
        -------
        bool
            True once validated; False while ``NOT VALID`` or when absent.
        """
        result = await session.execute(
            text(
                "SELECT convalidated FROM pg_constraint "
                "WHERE conname = 'chk_transcript_corrections_revert_link'"
            )
        )
        return bool(result.scalar_one_or_none())

    async def unlinked_revert_count(self, session: AsyncSession) -> int:
        """Reverts the revert-link check would refuse: no link and no repair note.

        Parameters
        ----------
        session : AsyncSession
            Database session.

        Returns
        -------
        int
            How many such rows remain; validation succeeds only at zero.
        """
        result = await session.execute(
            select(func.count())
            .select_from(TranscriptCorrectionDB)
            .where(
                TranscriptCorrectionDB.correction_type == CorrectionType.REVERT.value,
                TranscriptCorrectionDB.reverts_correction_id.is_(None),
                TranscriptCorrectionDB.correction_note.is_distinct_from(REPAIR_NOTE),
            )
        )
        return int(result.scalar_one())

    async def validate_revert_link_constraint(self, session: AsyncSession) -> None:
        """Validate the check the migration added NOT VALID (Feature 125, R4).

        Parameters
        ----------
        session : AsyncSession
            Database session; the caller commits. Fails if any row still breaks
            the check.
        """
        await session.execute(
            text(
                "ALTER TABLE transcript_corrections "
                "VALIDATE CONSTRAINT chk_transcript_corrections_revert_link"
            )
        )

    async def mark_revert_as_repair(
        self, session: AsyncSession, *, revert_id: UUID
    ) -> bool:
        """Keep a pre-125 revert that undid a revert as a repair record (Feature 125).

        Such a revert (the old toggle, #431) has nothing the undo model can link it
        to; given the repair note, the undo rule leaves it out of the stack and the
        check constraint accepts it. Only a revert with no note and no link is
        marked, so no note is ever overwritten.

        Returns
        -------
        bool
            Whether the revert was marked.
        """
        result = await session.execute(
            update(TranscriptCorrectionDB)
            .where(
                TranscriptCorrectionDB.id == revert_id,
                TranscriptCorrectionDB.correction_type == CorrectionType.REVERT.value,
                TranscriptCorrectionDB.reverts_correction_id.is_(None),
                TranscriptCorrectionDB.correction_note.is_(None),
            )
            .values(correction_note=REPAIR_NOTE)
        )
        return bool(result.rowcount)

    async def link_revert(
        self, session: AsyncSession, *, revert_id: UUID, correction_id: UUID
    ) -> bool:
        """Record on a revert written before Feature 125 which correction it undid.

        The one update the append-only history allows, made only by
        ``corrections repair-history`` (Feature 125, FR-015). The partial unique
        index refuses a second link to one correction.

        Parameters
        ----------
        session : AsyncSession
            Database session (the caller holds the segment's lock and commits).
        revert_id : UUID
            The revert, which must have no link yet.
        correction_id : UUID
            The correction it undid.

        Returns
        -------
        bool
            Whether the revert was linked (False when it already had a link).
        """
        result = await session.execute(
            update(TranscriptCorrectionDB)
            .where(
                TranscriptCorrectionDB.id == revert_id,
                TranscriptCorrectionDB.correction_type == CorrectionType.REVERT.value,
                TranscriptCorrectionDB.reverts_correction_id.is_(None),
            )
            .values(reverts_correction_id=correction_id)
        )
        return bool(result.rowcount)

    async def segment_histories(
        self, session: AsyncSession, segment_ids: Collection[int] | None
    ) -> dict[int, tuple[str, bool, str | None, list[UndoRecord]]]:
        """Each segment's raw text, stored state and history (oldest first).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segment_ids : Collection[int] | None
            The segments to read, in chunks of ``ID_CHUNK``; None reads every
            segment with a history.

        Returns
        -------
        dict[int, tuple[str, bool, str | None, list[UndoRecord]]]
            Per segment: raw text, ``has_correction``, ``corrected_text``, history.
        """
        stmt = (
            select(
                TranscriptCorrectionDB,
                TranscriptSegmentDB.text,
                TranscriptSegmentDB.has_correction,
                TranscriptSegmentDB.corrected_text,
            )
            .join(
                TranscriptSegmentDB,
                TranscriptSegmentDB.id == TranscriptCorrectionDB.segment_id,
            )
            .order_by(
                TranscriptCorrectionDB.segment_id,
                TranscriptCorrectionDB.version_number,
                TranscriptCorrectionDB.id,
            )
        )
        if segment_ids is None:
            statements = [stmt]
        else:
            ids = sorted(set(segment_ids))
            statements = [
                stmt.where(TranscriptCorrectionDB.segment_id.in_(ids[i : i + ID_CHUNK]))
                for i in range(0, len(ids), ID_CHUNK)
            ]
        found: dict[int, tuple[str, bool, str | None, list[UndoRecord]]] = {}
        for statement in statements:
            for row, raw_text, has_correction, corrected_text in (
                await session.execute(statement)
            ).all():
                segment_id = int(row.segment_id)
                if segment_id not in found:
                    found[segment_id] = (
                        raw_text,
                        bool(has_correction),
                        corrected_text,
                        [],
                    )
                found[segment_id][3].append(undo_record(row))
        return found


def undo_record(row: TranscriptCorrectionDB) -> UndoRecord:
    """Convert a correction row into the undo rule's input (Feature 125).

    The one place that decides what a revert and a repair record are, so the rule in
    ``db/transcript_rules.py`` can stay free of application imports.

    Parameters
    ----------
    row : TranscriptCorrectionDB
        A ``transcript_corrections`` row.

    Returns
    -------
    UndoRecord
        The record as ``correction_undo_state`` reads it.
    """
    return UndoRecord(
        id=row.id,
        segment_id=row.segment_id,
        version_number=row.version_number,
        is_revert=row.correction_type == CorrectionType.REVERT.value,
        is_repair=row.correction_note == REPAIR_NOTE,
        reverts_correction_id=row.reverts_correction_id,
        original_text=row.original_text,
        corrected_text=row.corrected_text,
    )


__all__ = ["TranscriptCorrectionRepository", "undo_record"]
