"""
Repository for TranscriptSegment database operations.

Provides timestamp-based query methods following the repository pattern
with half-open interval semantics per Decision 11 (FR-EDGE-01).

This repository supports Feature 008: Transcript Segment Table (Phase 2)
User Story 6: Repository Methods and Tests (T019-T025).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterable, Sequence
from datetime import datetime

from sqlalchemy import (
    ColumnElement,
    SQLColumnExpression,
    String,
    and_,
    delete,
    distinct,
    exists,
    func,
    literal,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import Subquery

from chronovista.db.models import Channel as ChannelDB
from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.models import VideoTranscript as TranscriptDB
from chronovista.db.transcript_rules import (
    edited_segment_sql,
    effective_text_ilike_sql,
    effective_text_sql,
    language_code_matches,
)
from chronovista.exceptions import RepositoryError
from chronovista.models.enums import AvailabilityStatus
from chronovista.models.transcript_segment import TranscriptSegmentCreate
from chronovista.models.video_transcript import (
    ALL_METADATA_FIELDS,
    FinalizeResult,
    MetadataField,
    TranscriptMetadataDrift,
)
from chronovista.models.youtube_types import VideoId
from chronovista.repositories.base import (
    BaseSQLAlchemyRepository,
    escape_like_pattern,
)
from chronovista.repositories.transcript_correction_repository import ID_CHUNK


def translate_python_regex_to_posix(pattern: str) -> str:
    """Translate Python regex word-boundary syntax to PostgreSQL POSIX equivalents.

    Python's ``re`` module uses ``\\b`` and ``\\B`` for word-boundary and
    non-word-boundary assertions respectively.  PostgreSQL's POSIX ``~``
    operator uses ``\\y`` and ``\\Y`` instead.

    The function validates the pattern with ``re.compile()`` first and
    raises ``ValueError`` for malformed patterns.

    Parameters
    ----------
    pattern : str
        A Python-flavoured regular expression string.

    Returns
    -------
    str
        The pattern with ``\\b`` → ``\\y`` and ``\\B`` → ``\\Y`` outside
        character classes.  ``\\b`` inside ``[...]`` (backspace) and
        escaped backslashes (``\\\\b``) are left unchanged.

    Raises
    ------
    ValueError
        If the pattern is not a valid regular expression.
    """
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Invalid regex pattern '{pattern}': {exc}") from exc

    result: list[str] = []
    i = 0
    in_char_class = False

    while i < len(pattern):
        ch = pattern[i]

        if ch == "\\" and i + 1 < len(pattern):
            next_ch = pattern[i + 1]
            if next_ch == "\\":
                # Escaped backslash — emit both and skip ahead
                result.append("\\\\")
                i += 2
                continue
            if not in_char_class and next_ch in ("b", "B"):
                # Word-boundary assertion outside char class
                result.append("\\y" if next_ch == "b" else "\\Y")
                i += 2
                continue
            # Any other escape sequence — pass through unchanged
            result.append(ch)
            result.append(next_ch)
            i += 2
            continue

        if ch == "[" and not in_char_class:
            in_char_class = True
        elif ch == "]" and in_char_class:
            in_char_class = False

        result.append(ch)
        i += 1

    return "".join(result)


#: Two bind parameters per key in ``(video_id, language_code) IN keys``; asyncpg
#: allows 32,767 per statement, so a call stays well under it.
MAX_KEYS_PER_CALL = 5000


class TranscriptSegmentRepository(
    BaseSQLAlchemyRepository[
        TranscriptSegmentDB,
        TranscriptSegmentCreate,
        TranscriptSegmentCreate,  # No separate Update schema for now
        int,  # Primary key is integer id
    ]
):
    """Repository for TranscriptSegment database operations.

    Implements timestamp-based queries with half-open interval semantics:
    - A segment contains timestamp t if: start_time <= t < end_time
    - Timestamp at exact boundary (e.g., 2.5) returns segment starting at 2.5
    - Gap handling: if timestamp is in a gap, returns the previous segment

    This follows Decision 11 (FR-EDGE-01) for half-open intervals.

    Attributes
    ----------
    model : type[TranscriptSegmentDB]
        The SQLAlchemy model class for transcript segments.

    Examples
    --------
    >>> repo = TranscriptSegmentRepository()
    >>> segment = await repo.get_segment_at_time(session, "dQw4w9WgXcQ", "en", 1.5)
    >>> segments = await repo.get_segments_in_range(session, "dQw4w9WgXcQ", "en", 0.0, 10.0)
    """

    def __init__(self) -> None:
        """Initialize repository with TranscriptSegment model."""
        super().__init__(TranscriptSegmentDB)

    async def get(self, session: AsyncSession, id: int) -> TranscriptSegmentDB | None:
        """
        Get segment by primary key (id).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        id : int
            Segment primary key.

        Returns
        -------
        Optional[TranscriptSegmentDB]
            The segment if found, None otherwise.
        """
        result = await session.execute(
            select(TranscriptSegmentDB).where(TranscriptSegmentDB.id == id)
        )
        return result.scalar_one_or_none()

    async def exists(self, session: AsyncSession, id: int) -> bool:
        """
        Check if segment exists by primary key.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        id : int
            Segment primary key.

        Returns
        -------
        bool
            True if segment exists, False otherwise.
        """
        result = await session.execute(
            select(TranscriptSegmentDB.id).where(TranscriptSegmentDB.id == id)
        )
        return result.first() is not None

    async def get_segment_at_time(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
        timestamp: float,
    ) -> TranscriptSegmentDB | None:
        """
        Get the segment containing the given timestamp.

        Uses half-open interval [start, end) per FR-EDGE-01.
        If timestamp is in a gap, returns the previous segment.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        timestamp : float
            Time in seconds.

        Returns
        -------
        Optional[TranscriptSegmentDB]
            The segment at that time, or None if before first segment.

        Notes
        -----
        Half-open interval semantics mean:
        - Segment [0.0, 2.5) contains timestamps 0.0, 1.0, 2.4999 but NOT 2.5
        - Timestamp 2.5 would be contained by segment [2.5, 5.0)

        Gap handling: if timestamp falls between two segments (gap),
        returns the previous segment that ended before the timestamp.
        """
        # First, try exact match with half-open interval [start, end)
        stmt = (
            select(TranscriptSegmentDB)
            .where(
                and_(
                    TranscriptSegmentDB.video_id == str(video_id),
                    TranscriptSegmentDB.language_code == language_code,
                    TranscriptSegmentDB.start_time <= timestamp,
                    TranscriptSegmentDB.end_time > timestamp,
                )
            )
            .order_by(TranscriptSegmentDB.start_time.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        segment = result.scalar_one_or_none()

        if segment:
            return segment

        # If no exact match, timestamp might be in a gap - return previous segment
        # Find the segment that ends at or before the timestamp
        stmt = (
            select(TranscriptSegmentDB)
            .where(
                and_(
                    TranscriptSegmentDB.video_id == str(video_id),
                    TranscriptSegmentDB.language_code == language_code,
                    TranscriptSegmentDB.end_time <= timestamp,
                )
            )
            .order_by(TranscriptSegmentDB.end_time.desc())
            .limit(1)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_segments_in_range(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
        start: float,
        end: float,
    ) -> Sequence[TranscriptSegmentDB]:
        """
        Get all segments overlapping with the given time range.

        Overlap defined as: segment.start_time < range_end AND segment.end_time > range_start
        per spec US6 acceptance criteria.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        start : float
            Range start time in seconds.
        end : float
            Range end time in seconds.

        Returns
        -------
        Sequence[TranscriptSegmentDB]
            All segments overlapping the range, ordered by start_time.

        Notes
        -----
        A segment overlaps with range [start, end] if:
        - The segment starts before the range ends: segment.start_time < end
        - The segment ends after the range starts: segment.end_time > start

        Zero-duration segments at the boundary may or may not be included
        depending on the exact boundary conditions.
        """
        stmt = (
            select(TranscriptSegmentDB)
            .where(
                and_(
                    TranscriptSegmentDB.video_id == str(video_id),
                    TranscriptSegmentDB.language_code == language_code,
                    TranscriptSegmentDB.start_time < end,
                    TranscriptSegmentDB.end_time > start,
                )
            )
            .order_by(TranscriptSegmentDB.start_time)
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    async def get_context_window(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
        timestamp: float,
        window_seconds: float,
    ) -> Sequence[TranscriptSegmentDB]:
        """
        Get segments within a context window around a timestamp.

        Returns segments from (timestamp - window_seconds) to (timestamp + window_seconds).
        Start time is clamped to 0.0 (no negative times).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        timestamp : float
            Center timestamp in seconds.
        window_seconds : float
            Window size in seconds (applied both before and after).

        Returns
        -------
        Sequence[TranscriptSegmentDB]
            All segments within the window, ordered by start_time.

        Examples
        --------
        >>> # Get 5 seconds of context around timestamp 30.0
        >>> segments = await repo.get_context_window(session, "vid", "en", 30.0, 5.0)
        >>> # Returns segments overlapping with range [25.0, 35.0]
        """
        start = max(0.0, timestamp - window_seconds)
        end = timestamp + window_seconds
        return await self.get_segments_in_range(
            session, video_id, language_code, start, end
        )

    async def bulk_create_segments(
        self,
        session: AsyncSession,
        segments: list[TranscriptSegmentCreate],
    ) -> int:
        """
        Create multiple segments in bulk.

        This method is optimized for creating many segments at once,
        such as during transcript migration or backfill operations.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segments : List[TranscriptSegmentCreate]
            Segments to create.

        Returns
        -------
        int
            Number of segments created.

        Notes
        -----
        Uses session.add_all() for efficient bulk insertion.
        The caller is responsible for committing the transaction.
        """
        db_segments = [
            TranscriptSegmentDB(
                video_id=str(seg.video_id),
                language_code=seg.language_code,
                text=seg.text,
                start_time=seg.start_time,
                duration=seg.duration,
                end_time=seg.end_time,
                sequence_number=seg.sequence_number,
            )
            for seg in segments
        ]
        session.add_all(db_segments)
        await session.flush()
        return len(db_segments)

    async def delete_segments_for_transcript(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
    ) -> int:
        """
        Delete all segments for a transcript (for idempotent backfill).

        This method supports idempotent migration operations where
        segments may need to be recreated from raw transcript data.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.

        Returns
        -------
        int
            Number of segments deleted.

        Notes
        -----
        This operation is idempotent - calling it when no segments exist
        returns 0 without error. The caller is responsible for committing
        the transaction.
        """
        stmt = delete(TranscriptSegmentDB).where(
            and_(
                TranscriptSegmentDB.video_id == str(video_id),
                TranscriptSegmentDB.language_code == language_code,
            )
        )
        result = await session.execute(stmt)
        return result.rowcount

    async def get_segments_for_transcript(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
    ) -> Sequence[TranscriptSegmentDB]:
        """
        Get all segments for a transcript, ordered by sequence number.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.

        Returns
        -------
        Sequence[TranscriptSegmentDB]
            All segments for the transcript, ordered by sequence_number.
        """
        stmt = (
            select(TranscriptSegmentDB)
            .where(
                and_(
                    TranscriptSegmentDB.video_id == str(video_id),
                    TranscriptSegmentDB.language_code == language_code,
                )
            )
            .order_by(TranscriptSegmentDB.sequence_number)
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    async def count_segments_for_transcript(
        self,
        session: AsyncSession,
        video_id: VideoId,
        language_code: str,
    ) -> int:
        """
        Count segments for a transcript.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video ID.
        language_code : str
            BCP-47 language code.

        Returns
        -------
        int
            Number of segments for the transcript.
        """
        stmt = select(func.count()).where(
            and_(
                TranscriptSegmentDB.video_id == str(video_id),
                TranscriptSegmentDB.language_code == language_code,
            )
        )
        result = await session.execute(stmt)
        return result.scalar() or 0

    async def find_by_text_pattern(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        regex: bool = False,
        case_insensitive: bool = False,
        language: str | None = None,
        channel: str | None = None,
        video_ids: list[str] | None = None,
    ) -> Sequence[TranscriptSegmentDB]:
        """
        Find segments whose effective text matches a pattern.

        Effective text is the shared rule (``effective_text_sql``, M4): the
        correction when the segment is corrected and the correction is not
        missing, otherwise the original text. Filtering is done database-side.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern (substring or regex).
        regex : bool, optional
            If True, use PostgreSQL regex operators (~ or ~*).
            If False (default), use LIKE/ILIKE substring matching.
        case_insensitive : bool, optional
            If True, use case-insensitive matching (ILIKE or ~*).
            If False (default), use case-sensitive matching (LIKE or ~).
        language : str, optional
            Filter by language_code column.
        channel : str, optional
            Filter by channel_id via join to videos table.
        video_ids : list of str, optional
            Filter by video_id column (list of video IDs).

        Returns
        -------
        Sequence[TranscriptSegmentDB]
            Matching segment ORM objects, ordered by video_id and
            sequence_number.

        Raises
        ------
        ValueError
            If regex=True and the pattern is not a valid regular expression.
        """
        # Pre-validate regex pattern before constructing SQL query
        if regex:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"Invalid regex pattern '{pattern}': {exc}") from exc

        # Translate Python word-boundary syntax to PostgreSQL POSIX equivalent
        sql_pattern = translate_python_regex_to_posix(pattern) if regex else pattern

        # Build the effective text expression using SQL CASE
        effective_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )

        # Build pattern matching condition
        if regex:
            if case_insensitive:
                text_condition = effective_text.op("~*")(sql_pattern)
            else:
                text_condition = effective_text.op("~")(sql_pattern)
        else:
            escaped = escape_like_pattern(pattern)
            like_pattern = f"%{escaped}%"
            if case_insensitive:
                text_condition = effective_text.ilike(like_pattern)
            else:
                text_condition = effective_text.like(like_pattern)

        # Start building the query
        conditions: list[ColumnElement[bool]] = [text_condition]

        if language is not None:
            conditions.append(
                language_code_matches(TranscriptSegmentDB.language_code, language)
            )

        if video_ids is not None:
            conditions.append(TranscriptSegmentDB.video_id.in_(video_ids))

        # Build query — join to videos table only when channel filter is needed
        if channel is not None:
            stmt = (
                select(TranscriptSegmentDB)
                .join(
                    VideoDB,
                    TranscriptSegmentDB.video_id == VideoDB.video_id,
                )
                .where(and_(*conditions, VideoDB.channel_id == channel))
                .order_by(
                    TranscriptSegmentDB.video_id,
                    TranscriptSegmentDB.sequence_number,
                )
            )
        else:
            stmt = (
                select(TranscriptSegmentDB)
                .where(and_(*conditions))
                .order_by(
                    TranscriptSegmentDB.video_id,
                    TranscriptSegmentDB.sequence_number,
                )
            )

        result = await session.execute(stmt)
        return result.scalars().all()

    async def count_whole_word_matches(
        self,
        session: AsyncSession,
        token: str,
        whole_word_regex: str,
        *,
        cap: int,
    ) -> int:
        r"""Count segments whose effective text contains ``token`` as a whole word.

        Word-boundary, **not** substring: the token does not match inside a larger
        word, so ``"ACME"`` does not count ``"ACMES"``. The caller supplies
        ``whole_word_regex`` (a POSIX ``\y…\y`` pattern) as the exact recheck; this
        is the same boundary rule the Find & Replace search uses, so the count
        agrees with what a replace would actually change. Case-sensitive.

        The trigram-eligible substring super-set on the raw columns is kept as an
        index prefilter (a whole-word match implies the substring is present, so
        nothing true is dropped), with the word-boundary regex as the exact
        recheck on the effective (post-correction) text. The count is capped at
        ``cap`` (#212).

        Parameters
        ----------
        session : AsyncSession
            The database session.
        token : str
            The raw token, used for the trigram-index substring prefilter.
        whole_word_regex : str
            POSIX regex matching ``token`` as a whole word, used for the exact
            recheck against the effective text.
        cap : int
            Upper bound on the count (bounds the heap fetch; #212).

        Returns
        -------
        int
            Number of matching segments, capped at ``cap``.
        """
        effective_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )
        matching_rows = (
            select(literal(1))
            .select_from(TranscriptSegmentDB)
            .where(
                # Index-eligible super-set on the RAW columns so PostgreSQL can use
                # the pg_trgm GIN indexes (idx_segments_text_trgm /
                # idx_segments_corrected_text_trgm). A CASE expression is opaque to
                # them and forces a parallel seq scan of ~2M rows — once per token.
                # Same fix as #150.
                or_(
                    TranscriptSegmentDB.text.contains(token),
                    TranscriptSegmentDB.corrected_text.contains(token),
                ),
                # Exact recheck against the super-set: whole-word (word boundary),
                # not substring. A segment whose correction removed the token is
                # excluded too, because the recheck runs on the effective
                # (post-correction) text.
                effective_text.op("~")(whole_word_regex),
            )
            # The ceiling bounds the heap fetch (#212).
            .limit(cap)
            .subquery()
        )
        result = await session.execute(select(func.count()).select_from(matching_rows))
        return int(result.scalar_one())

    async def count_filtered(
        self,
        session: AsyncSession,
        *,
        language: str | None = None,
        channel: str | None = None,
        video_ids: list[str] | None = None,
    ) -> int:
        """
        Count segments matching the given filter criteria.

        Returns the total number of segments that match the filter parameters
        before any text pattern matching. This count is used to populate
        the ``total_scanned`` field in batch correction summaries.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        language : str, optional
            Filter by language_code column.
        channel : str, optional
            Filter by channel_id via join to videos table.
        video_ids : list of str, optional
            Filter by video_id column (list of video IDs).

        Returns
        -------
        int
            Total number of segments matching the filters.
        """
        conditions: list[ColumnElement[bool]] = []

        if language is not None:
            conditions.append(
                language_code_matches(TranscriptSegmentDB.language_code, language)
            )

        if video_ids is not None:
            conditions.append(TranscriptSegmentDB.video_id.in_(video_ids))

        if channel is not None:
            stmt = (
                select(func.count())
                .select_from(TranscriptSegmentDB)
                .join(
                    VideoDB,
                    TranscriptSegmentDB.video_id == VideoDB.video_id,
                )
                .where(and_(*conditions, VideoDB.channel_id == channel))
            )
        else:
            stmt = select(func.count()).select_from(TranscriptSegmentDB)
            if conditions:
                stmt = stmt.where(and_(*conditions))

        result = await session.execute(stmt)
        return result.scalar() or 0

    async def find_candidate_video_ids_for_cross_segment(
        self,
        session: AsyncSession,
        *,
        tokens: list[str],
        language: str | None = None,
        channel: str | None = None,
        case_insensitive: bool = False,
    ) -> list[str]:
        """
        Return distinct video_ids that contain at least one of the given tokens.

        This is a lightweight pre-filter for cross-segment search: instead of
        loading every segment in the database, we first identify which videos
        could possibly contribute to a cross-segment match by finding videos
        that already contain any token from the search pattern. Only those
        videos are then passed to ``find_segments_in_scope()``.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        tokens : list of str
            Substring tokens to search for (e.g. individual words of the
            pattern, or boundary fragments).  An empty list causes every
            video_id to be returned — callers must guard against this.
        language : str, optional
            Filter by language_code column (applied before DISTINCT).
        channel : str, optional
            Filter by channel_id via join to the videos table.
        case_insensitive : bool, optional
            When True use ILIKE instead of LIKE for token matching.

        Returns
        -------
        list of str
            Distinct video_ids whose segments contain at least one token.
            Returns an empty list when ``tokens`` is empty.
        """
        if not tokens:
            return []

        # Build effective-text expression (mirrors find_by_text_pattern)
        effective_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )

        # OR together a LIKE/ILIKE condition for every token
        like_conditions: list[ColumnElement[bool]] = []
        for token in tokens:
            like_pat = f"%{token}%"
            if case_insensitive:
                like_conditions.append(effective_text.ilike(like_pat))
            else:
                like_conditions.append(effective_text.like(like_pat))

        token_condition: ColumnElement[bool] = or_(*like_conditions)

        # Optional scope filters
        scope_conditions: list[ColumnElement[bool]] = [token_condition]
        if language is not None:
            scope_conditions.append(
                language_code_matches(TranscriptSegmentDB.language_code, language)
            )

        if channel is not None:
            stmt = (
                select(distinct(TranscriptSegmentDB.video_id))
                .join(
                    VideoDB,
                    TranscriptSegmentDB.video_id == VideoDB.video_id,
                )
                .where(and_(*scope_conditions, VideoDB.channel_id == channel))
            )
        else:
            stmt = select(distinct(TranscriptSegmentDB.video_id)).where(
                and_(*scope_conditions)
            )

        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def find_segments_in_scope(
        self,
        session: AsyncSession,
        *,
        language: str | None = None,
        channel: str | None = None,
        video_ids: list[str] | None = None,
    ) -> Sequence[TranscriptSegmentDB]:
        """
        Return all segments matching filter criteria without pattern filtering.

        This method retrieves every segment within the specified scope,
        ordered for cross-segment pairing. It applies the same filter
        logic as ``find_by_text_pattern()`` (language, channel, video_ids)
        but omits the text/pattern matching step, returning all segments
        in scope.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        language : str, optional
            Filter by language_code column.
        channel : str, optional
            Filter by channel_id via join to videos table.
        video_ids : list of str, optional
            Filter by video_id column (list of video IDs).

        Returns
        -------
        Sequence[TranscriptSegmentDB]
            All segments matching the filters, ordered by
            ``(video_id, language_code, sequence_number)`` for
            cross-segment pairing.
        """
        conditions: list[ColumnElement[bool]] = []

        if language is not None:
            conditions.append(
                language_code_matches(TranscriptSegmentDB.language_code, language)
            )

        if video_ids is not None:
            conditions.append(TranscriptSegmentDB.video_id.in_(video_ids))

        order = (
            TranscriptSegmentDB.video_id,
            TranscriptSegmentDB.language_code,
            TranscriptSegmentDB.sequence_number,
        )

        if channel is not None:
            stmt = (
                select(TranscriptSegmentDB)
                .join(
                    VideoDB,
                    TranscriptSegmentDB.video_id == VideoDB.video_id,
                )
                .where(and_(*conditions, VideoDB.channel_id == channel))
                .order_by(*order)
            )
        else:
            stmt = select(TranscriptSegmentDB).order_by(*order)
            if conditions:
                stmt = stmt.where(and_(*conditions))

        result = await session.execute(stmt)
        return result.scalars().all()

    @staticmethod
    def _segment_text_matches(query_text: str) -> ColumnElement[bool]:
        """A segment matches when its effective text contains the phrase (M4).

        The planner-estimable form of the rule: each side's plain ``ILIKE`` uses that
        column's trigram index (a BitmapOr), and the estimate stays close to the real
        match count, as before Feature 120.
        """
        return effective_text_ilike_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
            f"%{escape_like_pattern(query_text)}%",
        )

    async def search_segments(
        self,
        session: AsyncSession,
        *,
        query_text: str,
        video_id: str | None = None,
        language: str | None = None,
        include_unavailable: bool = False,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[
        list[tuple[TranscriptSegmentDB, TranscriptDB, VideoDB, ChannelDB | None]],
        int,
    ]:
        """Search transcript segments by literal text, with paginated results.

        Case-insensitive substring (ILIKE) match against each segment's effective
        text (M4), so a correction is findable and a word it corrected away is not.
        The query is escaped for literal matching. Joins the transcript (for the
        language row), the video (for title / upload date / availability), and
        left-joins the channel (for display title — ``None`` when absent).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        query_text : str
            The already-validated search phrase (escaped internally).
        video_id : str, optional
            Restrict to a single video.
        language : str, optional
            Restrict to a single language code (case-insensitive comparison for
            BCP-47 casing variations). Applied to the results and the count, but
            NOT to :meth:`get_matching_languages` — the facet reflects every
            language the phrase matches so a caller can switch.
        include_unavailable : bool, optional
            Include segments of unavailable videos (default False).
        skip : int, optional
            Pagination offset (default 0).
        limit : int, optional
            Page size (default 20).

        Returns
        -------
        tuple[list[tuple[TranscriptSegmentDB, TranscriptDB, VideoDB, ChannelDB | None]], int]
            The page of ``(segment, transcript, video, channel)`` rows and the
            total matching count (before pagination).

        Notes
        -----
        Ordered by ``upload_date DESC, start_time ASC, id ASC``. The trailing
        ``id`` tiebreak makes the page boundary deterministic — without it,
        segments sharing an ``(upload_date, start_time)`` could be silently
        repeated or skipped across pages of this paginated endpoint.
        """
        text_match = self._segment_text_matches(query_text)

        query = (
            select(TranscriptSegmentDB, TranscriptDB, VideoDB, ChannelDB)
            .join(
                TranscriptDB,
                and_(
                    TranscriptSegmentDB.video_id == TranscriptDB.video_id,
                    TranscriptSegmentDB.language_code == TranscriptDB.language_code,
                ),
            )
            .join(VideoDB, TranscriptSegmentDB.video_id == VideoDB.video_id)
            .outerjoin(ChannelDB, VideoDB.channel_id == ChannelDB.channel_id)
        )

        if not include_unavailable:
            query = query.where(
                VideoDB.availability_status == AvailabilityStatus.AVAILABLE
            )

        query = query.where(text_match)

        if video_id:
            query = query.where(TranscriptSegmentDB.video_id == video_id)

        if language:
            query = query.where(
                language_code_matches(TranscriptSegmentDB.language_code, language)
            )

        count_query = select(func.count()).select_from(query.subquery())
        total = (await session.execute(count_query)).scalar() or 0

        query = (
            query.order_by(
                VideoDB.upload_date.desc(),
                TranscriptSegmentDB.start_time.asc(),
                TranscriptSegmentDB.id.asc(),
            )
            .offset(skip)
            .limit(limit)
        )
        result = await session.execute(query)
        rows: list[
            tuple[TranscriptSegmentDB, TranscriptDB, VideoDB, ChannelDB | None]
        ] = [(row[0], row[1], row[2], row[3]) for row in result.all()]
        return rows, total

    async def get_matching_languages(
        self,
        session: AsyncSession,
        *,
        query_text: str,
        video_id: str | None = None,
        include_unavailable: bool = False,
    ) -> list[str]:
        """Return the distinct language codes whose segments match the phrase.

        The text / availability / video filters mirror :meth:`search_segments`,
        but the ``language`` filter is intentionally omitted so the result is
        the full set of languages a caller could switch to for the same phrase.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        query_text : str
            The already-validated search phrase (escaped internally).
        video_id : str, optional
            Restrict to a single video.
        include_unavailable : bool, optional
            Include segments of unavailable videos (default False).

        Returns
        -------
        list[str]
            Distinct matching language codes, sorted ascending.
        """
        query = select(TranscriptSegmentDB.language_code).join(
            VideoDB, TranscriptSegmentDB.video_id == VideoDB.video_id
        )

        if not include_unavailable:
            query = query.where(
                VideoDB.availability_status == AvailabilityStatus.AVAILABLE
            )

        query = query.where(self._segment_text_matches(query_text))

        if video_id:
            query = query.where(TranscriptSegmentDB.video_id == video_id)

        result = await session.execute(query.distinct())
        return sorted(lang for (lang,) in result.all())

    async def get_adjacent_segment_text(
        self,
        session: AsyncSession,
        *,
        segment_ids: list[int],
        video_ids: list[str],
        language_codes: list[str],
    ) -> dict[int, tuple[str | None, str | None]]:
        """Return the previous / next segment text for each given segment.

        Batch-fetches adjacent-segment context for a page of search results in a
        single query, eliminating the per-result N+1. ``LAG``/``LEAD`` window
        functions run over each ``(video_id, language_code)`` partition ordered
        by ``start_time``; the window computation is bounded to the supplied
        ``video_ids`` / ``language_codes`` (the partitions the results live in).
        Adjacent text uses ``corrected_text`` when present, else ``text``.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segment_ids : list[int]
            The result segment ids to return context for.
        video_ids : list[str]
            Distinct video ids of the result set (bounds the window scan).
        language_codes : list[str]
            Distinct language codes of the result set (bounds the window scan).

        Returns
        -------
        dict[int, tuple[str | None, str | None]]
            Maps each in-scope segment id to ``(previous_text, next_text)``;
            either side is ``None`` at a partition boundary. Empty when
            ``segment_ids`` is empty.
        """
        if not segment_ids:
            return {}

        partition = [TranscriptSegmentDB.video_id, TranscriptSegmentDB.language_code]
        order = TranscriptSegmentDB.start_time.asc()
        display_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )

        context_cte = (
            select(
                TranscriptSegmentDB.id.label("seg_id"),
                func.lag(display_text, 1)
                .over(partition_by=partition, order_by=order)
                .label("prev_text"),
                func.lead(display_text, 1)
                .over(partition_by=partition, order_by=order)
                .label("next_text"),
            )
            .where(
                and_(
                    TranscriptSegmentDB.video_id.in_(video_ids),
                    TranscriptSegmentDB.language_code.in_(language_codes),
                )
            )
            .cte("context_cte")
        )

        context_query = select(
            context_cte.c.seg_id,
            context_cte.c.prev_text,
            context_cte.c.next_text,
        ).where(context_cte.c.seg_id.in_(segment_ids))
        result = await session.execute(context_query)
        return {
            seg_id: (prev_text, next_text)
            for seg_id, prev_text, next_text in result.all()
        }

    async def lock_for_history(
        self, session: AsyncSession, segment_ids: Sequence[int]
    ) -> None:
        """Lock segment rows before reading or writing their correction history.

        Every writer of a segment's correction history (apply, revert, the batch
        chunks, the repair) calls this first, so two writers of one segment run one
        after the other and never both see the same history (Feature 125, FR-007). It
        locks the segment, not its history rows: when a segment has no history yet
        there are no history rows to lock, which is how two first corrections both
        wrote version 1.

        Segments are locked in id order, so any two callers lock shared rows in the
        same order and cannot deadlock on them. A long list is locked in chunks of
        ``ID_CHUNK`` ids, ascending across chunks, so the order holds and no statement
        passes the driver's parameter cap (#460). Taking these
        locks before any proximity scope makes the global order segments (key order)
        → scopes → counters → transcripts (key order) → commit (P1). Locking a row
        this transaction already holds is a no-op. Dry runs and previews never call
        it.

        The lock is FOR NO KEY UPDATE, not FOR UPDATE: two history writers still
        exclude each other, but a writer that only inserts a row referencing the
        segment (a mention, a proximity record) takes KEY SHARE and is not blocked.
        FOR UPDATE would block it, and a scan holding a scope while inserting a
        mention on a segment held here would deadlock with this transaction waiting
        for that scope (the trap ``finalize_transcripts`` documents too).

        The rows are loaded with ``populate_existing``, so a segment this session
        read before taking the lock is refreshed to its committed state under the
        lock (a batch loads its segments, then locks them).

        Parameters
        ----------
        session : AsyncSession
            Database session (its transaction holds the locks until it ends).
        segment_ids : Sequence[int]
            The segments to lock; duplicates and order do not matter.
        """
        ids = sorted(set(segment_ids))
        for start in range(0, len(ids), ID_CHUNK):
            await session.execute(
                select(TranscriptSegmentDB)
                .where(TranscriptSegmentDB.id.in_(ids[start : start + ID_CHUNK]))
                .order_by(TranscriptSegmentDB.id)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )

    async def get_video_ids_with_corrections(
        self, session: AsyncSession, video_ids: list[str]
    ) -> set[str]:
        """Return which of the given video ids have a corrected segment.

        A single batched lookup for a page of results (avoids an N+1 over rows).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str]
            Candidate video ids (typically one page of results).

        Returns
        -------
        set[str]
            The subset of ``video_ids`` that have at least one segment with
            ``has_correction`` set. Empty when ``video_ids`` is empty.
        """
        if not video_ids:
            return set()
        result = await session.execute(
            select(TranscriptSegmentDB.video_id)
            .where(
                TranscriptSegmentDB.video_id.in_(video_ids),
                TranscriptSegmentDB.has_correction.is_(True),
            )
            .distinct()
        )
        return {row[0] for row in result.all()}

    async def video_has_corrections(
        self, session: AsyncSession, video_id: VideoId
    ) -> bool:
        """Return whether a single video has any corrected segment.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : VideoId
            YouTube video identifier.

        Returns
        -------
        bool
            True if at least one segment for the video has ``has_correction``
            set, False otherwise.
        """
        result = await session.execute(
            select(TranscriptSegmentDB.id)
            .where(
                TranscriptSegmentDB.video_id == video_id,
                TranscriptSegmentDB.has_correction.is_(True),
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    # -- Invariant audit (register T1, T7). Each returns ``video_id/language_code``
    # keys of the transcripts that break the rule; nothing here writes.

    @staticmethod
    def _corrected_segment_count() -> ColumnElement[int]:
        return (
            select(func.count())
            .where(
                TranscriptSegmentDB.video_id == TranscriptDB.video_id,
                TranscriptSegmentDB.language_code == TranscriptDB.language_code,
                TranscriptSegmentDB.has_correction.is_(True),
            )
            .scalar_subquery()
        )

    async def correction_flag_mismatches(self, session: AsyncSession) -> set[str]:
        """T1: transcripts whose ``has_corrections`` disagrees with their segments."""
        result = await session.execute(
            select(TranscriptDB.video_id, TranscriptDB.language_code).where(
                TranscriptDB.has_corrections.is_distinct_from(
                    self._corrected_segment_count() > 0
                )
            )
        )
        return {f"{video_id}/{language}" for video_id, language in result.all()}

    async def correction_count_mismatches(self, session: AsyncSession) -> set[str]:
        """T1: transcripts whose ``correction_count`` is not the number of segments
        currently carrying a correction ("active corrections", Feature 033 FR-014a;
        re-correcting a segment adds a version, not a count).
        """
        result = await session.execute(
            select(TranscriptDB.video_id, TranscriptDB.language_code).where(
                TranscriptDB.correction_count != self._corrected_segment_count()
            )
        )
        return {f"{video_id}/{language}" for video_id, language in result.all()}

    @staticmethod
    def _full_texts(scope: ColumnElement[bool]) -> Subquery:
        """Each in-scope transcript's full text, rebuilt from its segments (T7).

        The one full-text rule: every segment's effective text (``effective_text_sql``),
        in ``sequence_number`` order, joined with one space. ``scope`` filters the
        segments **before** grouping, so a few keys read only their own segments. The
        finalizer and the T7 check both build from here, so they cannot disagree.
        """
        return (
            select(
                TranscriptSegmentDB.video_id,
                TranscriptSegmentDB.language_code,
                func.string_agg(
                    effective_text_sql(
                        TranscriptSegmentDB.text,
                        TranscriptSegmentDB.corrected_text,
                        TranscriptSegmentDB.has_correction,
                    ),
                    aggregate_order_by(
                        literal(" "), TranscriptSegmentDB.sequence_number
                    ),
                ).label("text"),
                # For rebuilt_full_texts' segment totals (rebuild-text's report).
                func.count().label("segments"),
            )
            .where(scope)
            .group_by(TranscriptSegmentDB.video_id, TranscriptSegmentDB.language_code)
            .subquery()
        )

    @staticmethod
    def _keys_filter(
        video_id: SQLColumnExpression[str],
        language_code: SQLColumnExpression[str],
        keys: Sequence[tuple[str, str]],
    ) -> ColumnElement[bool]:
        """``(video_id, language_code) IN (SELECT * FROM unnest(:videos, :languages))``.

        The keys go in as two array parameters, whatever their number. A literal row
        list (``IN ((v1, l1), …)``) becomes one bitmap arm per key, and every heap row
        is then rechecked against all of them: on a production copy, 500 keys took
        3.8 s and the whole library minutes. The unnested set is joined as a hashed
        semi-join instead.
        """
        ordered = list(keys)
        wanted = (
            func.unnest(
                literal([v for v, _ in ordered], ARRAY(String())),
                literal([lang for _, lang in ordered], ARRAY(String())),
            )
            .table_valued("video_id", "language_code")
            .render_derived(name="wanted_keys")
        )
        return tuple_(video_id, language_code).in_(
            select(wanted.c.video_id, wanted.c.language_code)
        )

    async def transcript_keys_of(
        self, session: AsyncSession, segment_ids: Sequence[int]
    ) -> set[tuple[str, str]]:
        """The stored ``(video_id, language_code)`` keys of these segments.

        Parameters
        ----------
        session : AsyncSession
            The session.
        segment_ids : Sequence[int]
            Segment ids, from one video in practice (the whitespace backfill).

        Returns
        -------
        set[tuple[str, str]]
            Each distinct transcript key the segments belong to.
        """
        if not segment_ids:
            return set()
        result = await session.execute(
            select(TranscriptSegmentDB.video_id, TranscriptSegmentDB.language_code)
            .where(TranscriptSegmentDB.id.in_(list(segment_ids)))
            .distinct()
        )
        return {(video_id, language) for video_id, language in result.all()}

    async def blank_corrected_segments(
        self, session: AsyncSession, *, video_ids: Sequence[str] | None = None
    ) -> list[int]:
        """Corrected segments that now read as nothing but whitespace (M4).

        Parameters
        ----------
        session : AsyncSession
            The session.
        video_ids : Sequence[str] | None, optional
            Only these videos.

        Returns
        -------
        list[int]
            The segments' ids.
        """
        stmt = select(TranscriptSegmentDB.id).where(
            TranscriptSegmentDB.has_correction.is_(True),
            func.btrim(
                effective_text_sql(
                    TranscriptSegmentDB.text,
                    TranscriptSegmentDB.corrected_text,
                    TranscriptSegmentDB.has_correction,
                )
            )
            == "",
        )
        if video_ids:
            stmt = stmt.where(TranscriptSegmentDB.video_id.in_(list(video_ids)))
        return list((await session.execute(stmt)).scalars().all())

    async def transcripts_in_text_scope(
        self,
        session: AsyncSession,
        *,
        video_ids: Sequence[str] | None = None,
        language: str | None = None,
    ) -> list[tuple[str, str, int]]:
        """Transcripts whose full text follows their segments, with its current length.

        FR-010: a transcript is selected when it has a corrected segment, or when its
        stored flag says so (its last correction was just reverted); never by the
        stored flag alone, which can be wrong (T1). The corrected keys are one
        non-correlated set, so the database computes it once rather than per row.

        Parameters
        ----------
        session : AsyncSession
            The session.
        video_ids : Sequence[str] | None, optional
            Only these videos.
        language : str | None, optional
            Only this language, matched ignoring case (T2).

        Returns
        -------
        list[tuple[str, str, int]]
            ``(video_id, language_code, current text length)`` per transcript.
        """
        corrected = (
            select(TranscriptSegmentDB.video_id, TranscriptSegmentDB.language_code)
            .where(TranscriptSegmentDB.has_correction.is_(True))
            .distinct()
        )
        conditions: list[ColumnElement[bool]] = [
            or_(
                tuple_(TranscriptDB.video_id, TranscriptDB.language_code).in_(
                    corrected
                ),
                TranscriptDB.has_corrections.is_(True),
            )
        ]
        if video_ids is not None:
            conditions.append(TranscriptDB.video_id.in_(list(video_ids)))
        if language is not None:
            conditions.append(
                language_code_matches(TranscriptDB.language_code, language)
            )
        result = await session.execute(
            select(
                TranscriptDB.video_id,
                TranscriptDB.language_code,
                func.coalesce(func.length(TranscriptDB.transcript_text), 0),
            ).where(*conditions)
        )
        return [
            (video_id, language, length) for video_id, language, length in result.all()
        ]

    async def rebuilt_full_texts(
        self, session: AsyncSession, keys: Iterable[tuple[str, str]]
    ) -> dict[tuple[str, str], tuple[str, int]]:
        """Each key's full text by the one rule, and its segment count; read-only.

        The text :meth:`finalize_transcripts` would write, for a dry run to preview.
        A key with no segments is absent.
        """
        ordered = sorted(set(keys))
        if not ordered:
            return {}
        rebuilt = self._full_texts(
            self._keys_filter(
                TranscriptSegmentDB.video_id,
                TranscriptSegmentDB.language_code,
                ordered,
            )
        )
        rows = await session.execute(
            select(
                rebuilt.c.video_id,
                rebuilt.c.language_code,
                rebuilt.c.text,
                rebuilt.c.segments,
            )
        )
        return {
            (video_id, language): (text, segments)
            for video_id, language, text, segments in rows.all()
        }

    async def stale_full_texts(self, session: AsyncSession) -> set[str]:
        """T7: corrected transcripts whose stored full text is not their segments'.

        The expected text is :meth:`_full_texts`, the rule the finalizer writes. Only
        transcripts with a corrected segment are in scope: uncorrected text is built
        at download by another rule.
        """
        corrected = aliased(TranscriptSegmentDB)
        # The planner turns this into a hash join; it still reads every segment once
        # (about 3 s on production), which is acceptable for an audit.
        rebuilt = self._full_texts(
            tuple_(TranscriptSegmentDB.video_id, TranscriptSegmentDB.language_code).in_(
                select(corrected.video_id, corrected.language_code)
                .where(corrected.has_correction.is_(True))
                .distinct()
            )
        )
        result = await session.execute(
            select(TranscriptDB.video_id, TranscriptDB.language_code)
            .join(
                rebuilt,
                and_(
                    rebuilt.c.video_id == TranscriptDB.video_id,
                    rebuilt.c.language_code == TranscriptDB.language_code,
                ),
            )
            .where(
                func.coalesce(TranscriptDB.transcript_text, "").is_distinct_from(
                    rebuilt.c.text
                )
            )
        )
        return {f"{video_id}/{language}" for video_id, language in result.all()}

    async def metadata_drift(self, session: AsyncSession) -> TranscriptMetadataDrift:
        """The T1 and T7 checks' keys, as ``(video_id, language_code)`` tuples.

        The repair's plan, computed by the audit's own queries so the two cannot
        disagree. An audit key is ``video_id/language_code``; neither part contains a
        ``/``, so it splits on the first one.
        """

        def keys(found: set[str]) -> frozenset[tuple[str, str]]:
            return frozenset(
                (video_id, language)
                for video_id, _, language in (key.partition("/") for key in found)
            )

        return TranscriptMetadataDrift(
            flag=keys(await self.correction_flag_mismatches(session)),
            count=keys(await self.correction_count_mismatches(session)),
            full_text=keys(await self.stale_full_texts(session)),
        )

    async def stale_texts_behind_a_clearing_flag(
        self, session: AsyncSession, keys: Iterable[tuple[str, str]]
    ) -> set[tuple[str, str]]:
        """Keys whose stored flag is true, with no segment corrected now, and whose
        stored full text differs from the one rule's text.

        Recomputing such a transcript's flag clears it, and the flag was the only
        thing keeping its text in T7's scope (FR-010). So the repair rebuilds these
        texts first, while the flag still marks them (Phase 5 review, finding 2b).
        """
        ordered = sorted(set(keys))
        stale: set[tuple[str, str]] = set()
        for start in range(0, len(ordered), MAX_KEYS_PER_CALL):
            stale |= await self._stale_texts(
                session, ordered[start : start + MAX_KEYS_PER_CALL]
            )
        return stale

    async def _stale_texts(
        self, session: AsyncSession, ordered: Sequence[tuple[str, str]]
    ) -> set[tuple[str, str]]:
        stored = {
            (video_id, language): text
            for video_id, language, text in (
                await session.execute(
                    select(
                        TranscriptDB.video_id,
                        TranscriptDB.language_code,
                        TranscriptDB.transcript_text,
                    ).where(
                        self._keys_filter(
                            TranscriptDB.video_id, TranscriptDB.language_code, ordered
                        ),
                        TranscriptDB.has_corrections.is_(True),
                        self._corrected_segment_count() == 0,
                    )
                )
            ).all()
        }
        rebuilt = await self.rebuilt_full_texts(session, sorted(stored))
        return {
            key
            for key, text in stored.items()
            if key in rebuilt and rebuilt[key][0] != text
        }

    async def finalize_transcripts(
        self,
        session: AsyncSession,
        keys: Iterable[tuple[str, str]],
        *,
        fields: frozenset[MetadataField] = ALL_METADATA_FIELDS,
        corrected_at: datetime | None = None,
    ) -> FinalizeResult:
        """Recompute transcripts' derived metadata from their segments (T1, T7).

        The only writer of ``has_corrections``, ``correction_count`` and
        ``transcript_text`` outside the download (Feature 120;
        ``test_transcript_finalizer_fitness.py`` pins it). For each key:

        - the correction count is the number of segments corrected now (Feature 033
          FR-014a), by :meth:`_corrected_segment_count`, the T1 check's own rule; the
          flag is "that count is above zero";
        - the full text is :meth:`_full_texts`, the T7 check's own rule. It is
          written only for a transcript that is corrected now or was until this call
          (its stored flag is true), so a never-corrected transcript keeps its
          download-time text (FR-010). A transcript with no segments keeps its text.

        The rows are locked first, in the database's ``ORDER BY`` (which decides the
        lock order, not Python's sort), as their own statement, so a
        concurrent writer that committed while this one waited is seen by the
        computation that follows. Callers mark proximity scopes stale **before**
        calling this: the global lock order is scope, then transcript (FR-006b).
        Only values that differ are assigned, among ``fields``; ``last_corrected_at``
        is set when ``corrected_at`` is given (a correction event, FR-008).

        Parameters
        ----------
        session : AsyncSession
            The caller's transaction; this flushes and never commits.
        keys : Iterable[tuple[str, str]]
            ``(video_id, language_code)`` keys, as stored.
        fields : frozenset[MetadataField]
            Which derived fields to write (default: all three).
        corrected_at : datetime | None
            The correction event's time, or ``None`` to leave ``last_corrected_at``.

        Returns
        -------
        FinalizeResult
            The keys whose stored value changed, per requested field.

        Raises
        ------
        RepositoryError
            If a key has no transcript row. Callers take keys from stored rows, so a
            missing one is an integrity problem: raised, so the caller's transaction
            rolls back, never skipped (the T2 bug class: a silent skip is how 80
            flags drifted).
        """
        ordered = sorted(set(keys))
        if len(ordered) > MAX_KEYS_PER_CALL:
            raise RepositoryError(
                f"finalize_transcripts takes at most {MAX_KEYS_PER_CALL} keys per call "
                f"(got {len(ordered)}); chunk them",
                operation="finalize_transcripts",
            )
        changed: dict[MetadataField, set[tuple[str, str]]] = {f: set() for f in fields}
        if not ordered:
            return FinalizeResult(changed={f: frozenset() for f in fields})

        transcripts = (
            (
                await session.execute(
                    select(TranscriptDB)
                    .where(
                        self._keys_filter(
                            TranscriptDB.video_id, TranscriptDB.language_code, ordered
                        )
                    )
                    .order_by(TranscriptDB.video_id, TranscriptDB.language_code)
                    # FOR NO KEY UPDATE: it serializes finalizers but not the
                    # foreign-key KEY SHARE each correction's insert takes on this
                    # row; FOR UPDATE would deadlock two writers that both inserted.
                    .with_for_update(key_share=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        counts = {
            (video_id, language): count
            for video_id, language, count in (
                await session.execute(
                    select(
                        TranscriptDB.video_id,
                        TranscriptDB.language_code,
                        self._corrected_segment_count(),
                    ).where(
                        self._keys_filter(
                            TranscriptDB.video_id, TranscriptDB.language_code, ordered
                        )
                    )
                )
            ).all()
        }
        texts: dict[tuple[str, str], str] = {}
        if MetadataField.TRANSCRIPT_TEXT in fields:
            texts = {
                key: text
                for key, (text, _segments) in (
                    await self.rebuilt_full_texts(session, ordered)
                ).items()
            }

        missing = set(ordered) - {(t.video_id, t.language_code) for t in transcripts}
        if missing:
            raise RepositoryError(
                f"{len(missing)} transcript key(s) to finalize have no transcript row",
                operation="finalize_transcripts",
                entity_type="VideoTranscript",
            )
        for transcript in transcripts:
            key = (transcript.video_id, transcript.language_code)
            count = counts.get(key, 0)
            # Read before the flag is reassigned: "was corrected until this call".
            in_text_scope = count > 0 or transcript.has_corrections
            if (
                MetadataField.HAS_CORRECTIONS in fields
                and transcript.has_corrections != (count > 0)
            ):
                transcript.has_corrections = count > 0
                changed[MetadataField.HAS_CORRECTIONS].add(key)
            if (
                MetadataField.CORRECTION_COUNT in fields
                and transcript.correction_count != count
            ):
                transcript.correction_count = count
                changed[MetadataField.CORRECTION_COUNT].add(key)
            text = texts.get(key)
            if (
                MetadataField.TRANSCRIPT_TEXT in fields
                and text is not None
                and in_text_scope
                and transcript.transcript_text != text
            ):
                transcript.transcript_text = text
                changed[MetadataField.TRANSCRIPT_TEXT].add(key)
            if corrected_at is not None:
                transcript.last_corrected_at = corrected_at
        await session.flush()
        return FinalizeResult(changed={f: frozenset(v) for f, v in changed.items()})

    async def list_segments_page(
        self,
        session: AsyncSession,
        video_id: str,
        language: str,
        *,
        start_time: float | None,
        end_time: float | None,
        offset: int,
        limit: int,
        edited_only: bool = False,
    ) -> tuple[int, list[TranscriptSegmentDB]]:
        """List a page of segments for a video+language, with total count.

        Matches the language case-insensitively (RFC 5646), applies optional
        time-window filters, derives the total from the same filtered query, and
        returns the page ordered by ``start_time`` ascending. With ``edited_only``
        it keeps only edited segments (:func:`edited_segment_sql`, Feature 126); the
        filter is on the base query, so the total counts the same rows.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_id : str
            YouTube video identifier.
        language : str
            BCP-47 language code (matched case-insensitively).
        start_time : float | None
            When set, keep segments with ``start_time >= start_time``.
        end_time : float | None
            When set, keep segments with ``end_time <= end_time``.
        offset, limit : int
            Pagination window.
        edited_only : bool
            When true, keep only segments that are corrected or have correction
            history. When false, the query is exactly as before Feature 126.

        Returns
        -------
        tuple[int, list[TranscriptSegmentDB]]
            The total matching count and the page of segments.
        """
        base_query = (
            select(TranscriptSegmentDB)
            .where(TranscriptSegmentDB.video_id == video_id)
            .where(language_code_matches(TranscriptSegmentDB.language_code, language))
        )
        if start_time is not None:
            base_query = base_query.where(TranscriptSegmentDB.start_time >= start_time)
        if end_time is not None:
            base_query = base_query.where(TranscriptSegmentDB.end_time <= end_time)
        if edited_only:
            base_query = base_query.where(
                edited_segment_sql(
                    TranscriptSegmentDB.has_correction,
                    exists().where(
                        TranscriptCorrectionDB.segment_id == TranscriptSegmentDB.id
                    ),
                )
            )

        count_query = select(func.count()).select_from(base_query.subquery())
        total = (await session.execute(count_query)).scalar() or 0

        ordered = base_query.order_by(TranscriptSegmentDB.start_time.asc())
        if edited_only:
            # The step-through control pages this list and checks it read every row
            # once; a tie on start_time at a page boundary must not repeat or skip one.
            # The default ordering is left as it was (Feature 126 SC-005).
            ordered = ordered.order_by(TranscriptSegmentDB.id.asc())
        paginated_query = ordered.offset(offset).limit(limit)
        result = await session.execute(paginated_query)
        segments = list(result.scalars().all())
        return total, segments

    async def stream_segments_for_grounding(
        self, session: AsyncSession, *, batch_size: int = 10_000
    ) -> AsyncIterator[tuple[str, str, int, str, str | None, bool]]:
        """Stream every segment's grounding inputs, ordered for per-video assembly (Feature 106).

        Yields ``(video_id, language_code, sequence_number, text, corrected_text, has_correction)``
        for all segments, ordered by ``(video_id, sequence_number)`` so the caller can group
        consecutive rows by video and assemble each video's effective transcript text in sequence
        order. A **server-side cursor** (``session.stream`` + ``yield_per``) — NOT a single
        ``.all()`` read — so the millions of segment rows are never materialized in Python at once:
        measured, loading them all peaked the generation process at ~2.4 GB; streaming holds only
        ``batch_size`` rows plus the caller's per-video accumulator, keeping peak near the index's
        own ~730 MB (T005, ADR 015 §3).

        Language filtering and the effective-text (correction vs raw) rule are intentionally NOT
        applied here — they live in the caller's pure, unit-testable assembly helper
        (``_assemble_one_video``), so the restrictive language branch (which never runs on the
        owner's own data) can still be proven by a synthetic fixture.

        Parameters
        ----------
        session : AsyncSession
            The active database session.
        batch_size : int
            Server-side cursor fetch size (``yield_per``).

        Yields
        ------
        tuple[str, str, int, str, str | None, bool]
            ``(video_id, language_code, sequence_number, text, corrected_text, has_correction)``.
        """
        stmt = (
            select(
                TranscriptSegmentDB.video_id,
                TranscriptSegmentDB.language_code,
                TranscriptSegmentDB.sequence_number,
                TranscriptSegmentDB.text,
                TranscriptSegmentDB.corrected_text,
                TranscriptSegmentDB.has_correction,
            )
            .order_by(
                TranscriptSegmentDB.video_id.asc(),
                TranscriptSegmentDB.sequence_number.asc(),
            )
            .execution_options(yield_per=batch_size)
        )
        result = await session.stream(stmt)
        async for row in result:
            # ._tuple() (underscored to avoid column-name conflicts) is the non-deprecated form.
            yield row._tuple()


__all__ = ["TranscriptSegmentRepository"]
