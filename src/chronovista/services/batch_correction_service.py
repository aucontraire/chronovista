"""
Batch correction service for orchestrating bulk transcript corrections.

Provides configurable transaction batching with commit/rollback per chunk,
regex pre-validation, progress reporting, and find-and-replace with both
live and dry-run modes.

Feature 036 — Batch Correction Tools (T009, T010, T011, T017, T019, T021, T023, T025)
Feature 038 — Entity Mention Detection (T005, T006, T007, T011, T012, T013)
Feature 043 — Entity-Aware Corrections (T027, T028, T029, T030, T031)
"""

from __future__ import annotations

import asyncio
import csv
import difflib
import io
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid_utils import uuid7

from chronovista.api.schemas.batch_corrections import (
    BatchApplyResult,
    BatchPreviewMatch,
)
from chronovista.db.models import Channel as ChannelDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.transcript_rules import (
    segment_effective_text,
)
from chronovista.exceptions import RepositoryError
from chronovista.models.batch_correction_models import (
    BatchCorrectionResult,
    CorrectionExportRecord,
    CorrectionPattern,
    CorrectionStats,
    CrossSegmentMatch,
    SegmentPair,
)
from chronovista.models.correction_actors import ACTOR_CLI_BATCH
from chronovista.models.entity_mention import EntityMentionCreate
from chronovista.models.enums import CorrectionType, DetectionMethod
from chronovista.models.video_transcript import (
    ALL_METADATA_FIELDS,
    MetadataField,
    MetadataRepairReport,
)
from chronovista.repositories.entity_mention_repository import (
    EntityMentionRepository,
    MentionSpan,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.transcript_correction_repository import (
    TranscriptCorrectionRepository,
)
from chronovista.repositories.transcript_segment_repository import (
    MAX_KEYS_PER_CALL,
    TranscriptSegmentRepository,
)
from chronovista.services.mention_offset_rebase import TextEdit
from chronovista.services.transcript_correction_service import (
    TranscriptCorrectionService,
)
from chronovista.services.transcript_text_index import (
    SegmentInput,
    TranscriptTextIndex,
)
from chronovista.utils.text import normalize_segment_text

logger = logging.getLogger(__name__)

#: Transcripts per committed chunk of ``repair_metadata``.
REPAIR_CHUNK_SIZE = 500


def _segment_key(segment: TranscriptSegmentDB) -> tuple[str, str]:
    """A segment's transcript key, as stored (the chunk loop finalizes it)."""
    return (segment.video_id, segment.language_code)


def _normalize_literal_pattern(pattern: str, *, regex: bool) -> str:
    """Whitespace-normalize a literal search pattern before matching (#293).

    A literal (non-regex) search phrase is folded with the shared segment-text
    normalizer so a phrase written or pasted with a line break or non-breaking
    space matches the normalized stored text. Regex patterns are returned
    unchanged — their whitespace may be significant (e.g. ``\\s``).

    If the phrase is entirely whitespace/invisible characters it would normalize
    to the empty string, which a substring search reads as "match everything";
    to avoid turning a non-empty pattern into that footgun, the raw pattern is
    returned unchanged in that case.
    """
    if regex:
        return pattern
    normalized = normalize_segment_text(pattern)
    return normalized or pattern


T = TypeVar("T")


# ---------------------------------------------------------------------------
# Word-level diff analysis (Feature 045 — T021)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WordLevelDiffResult:
    """Result of a word-level diff between an original and corrected string.

    Attributes
    ----------
    changed_pairs : list[tuple[str, str]]
        Contiguous replace blocks expressed as ``(original_fragment, corrected_fragment)``
        using the *original* casing of the tokens.  Capitalization-only differences
        (e.g., ``"NATO"`` vs ``"nato"``) are excluded.
    unchanged_tokens : list[str]
        Tokens that were identical (case-insensitive) between the two strings.
    token_positions : list[tuple[str, int, int, int, int]]
        Raw opcodes from :func:`difflib.SequenceMatcher.get_opcodes` for
        positional information (tag, i1, i2, j1, j2).
    """

    changed_pairs: list[tuple[str, str]] = field(default_factory=list)
    unchanged_tokens: list[str] = field(default_factory=list)
    token_positions: list[tuple[str, int, int, int, int]] = field(default_factory=list)


def word_level_diff(original: str, corrected: str) -> WordLevelDiffResult:
    """Compute a word-level diff between *original* and *corrected* text.

    Tokenisation is performed by ``str.split()``.  Comparison is
    case-insensitive (via lowered token lists) so that capitalisation-only
    differences are **not** reported as changes.  The returned
    ``changed_pairs`` preserve the original casing of the tokens.

    Parameters
    ----------
    original : str
        The original (pre-correction) text.
    corrected : str
        The corrected text.

    Returns
    -------
    WordLevelDiffResult
        Structured result with changed pairs, unchanged tokens, and raw
        positional opcodes.
    """
    if not original and not corrected:
        return WordLevelDiffResult()

    orig_tokens = original.split()
    corr_tokens = corrected.split()

    orig_lower = [t.lower() for t in orig_tokens]
    corr_lower = [t.lower() for t in corr_tokens]

    matcher = difflib.SequenceMatcher(None, orig_lower, corr_lower, autojunk=False)
    opcodes = matcher.get_opcodes()

    changed_pairs: list[tuple[str, str]] = []
    unchanged_tokens: list[str] = []
    token_positions: list[tuple[str, int, int, int, int]] = []

    for tag, i1, i2, j1, j2 in opcodes:
        token_positions.append((tag, i1, i2, j1, j2))

        if tag == "equal":
            unchanged_tokens.extend(orig_tokens[i1:i2])
        elif tag == "replace":
            orig_fragment = " ".join(orig_tokens[i1:i2])
            corr_fragment = " ".join(corr_tokens[j1:j2])
            # Only record if the lowered forms actually differ (skip
            # capitalisation-only changes).
            if orig_fragment.lower() != corr_fragment.lower():
                changed_pairs.append((orig_fragment, corr_fragment))
        elif tag == "delete":
            orig_fragment = " ".join(orig_tokens[i1:i2])
            changed_pairs.append((orig_fragment, ""))
        elif tag == "insert":
            corr_fragment = " ".join(corr_tokens[j1:j2])
            changed_pairs.append(("", corr_fragment))

    return WordLevelDiffResult(
        changed_pairs=changed_pairs,
        unchanged_tokens=unchanged_tokens,
        token_positions=token_positions,
    )


class BatchCorrectionService:
    """
    Orchestration layer for batch transcript correction operations.

    Wraps ``TranscriptCorrectionService`` (single-segment corrections) with
    chunked transaction batching, progress reporting, and regex pre-validation.
    Each batch of items is committed independently so that a failure in one
    batch does not roll back previously committed work.

    Parameters
    ----------
    correction_service : TranscriptCorrectionService
        The single-correction service used for per-segment apply/revert.
    segment_repo : TranscriptSegmentRepository
        Repository for transcript segment queries (find_by_text_pattern, etc.).
    correction_repo : TranscriptCorrectionRepository
        Repository for transcript correction audit queries (stats, patterns).
    """

    def __init__(
        self,
        correction_service: TranscriptCorrectionService,
        segment_repo: TranscriptSegmentRepository,
        correction_repo: TranscriptCorrectionRepository,
    ) -> None:
        self._correction_service = correction_service
        self._segment_repo = segment_repo
        self._correction_repo = correction_repo

    # ------------------------------------------------------------------
    # Regex timeout constant (T011)
    # ------------------------------------------------------------------
    _REGEX_TIMEOUT_SECONDS: float = 5.0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def find_matching_segments(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        replacement: str,
        regex: bool = False,
        case_insensitive: bool = False,
        language: str | None = None,
        channel: str | None = None,
        video_ids: list[str] | None = None,
        cross_segment: bool = False,
        max_matches: int = 200,
    ) -> tuple[list[BatchPreviewMatch], int]:
        """
        Return matching segments with proposed replacement text.

        Validates the pattern, finds segments whose effective text matches,
        optionally includes cross-segment matches, computes proposed text,
        and caps the returned list at *max_matches* while reporting the
        true total count.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern (substring or regex).
        replacement : str
            The replacement text. Empty string is allowed for deletion.
        regex : bool, optional
            If True, treat *pattern* as a regular expression (default False).
        case_insensitive : bool, optional
            If True, use case-insensitive matching (default False).
        language : str or None, optional
            Filter by language_code.
        channel : str or None, optional
            Filter by channel_id.
        video_ids : list of str or None, optional
            Filter by video_id list.
        cross_segment : bool, optional
            Whether to match patterns that span segment boundaries
            (default False).
        max_matches : int, optional
            Maximum number of matches to return (default 200). The true
            total count is always reported.

        Returns
        -------
        tuple[list[BatchPreviewMatch], int]
            ``(matches, total_count)`` where *matches* is capped at
            *max_matches* and *total_count* is the uncapped total.

        Raises
        ------
        ValueError
            If *regex* is True and the pattern cannot be compiled, or
            if a regex operation times out.
        """
        _start_time = time.monotonic()
        logger.info(
            "find_matching_segments started: pattern=%r, regex=%s, "
            "case_insensitive=%s, language=%s, channel=%s, video_ids=%s, "
            "cross_segment=%s, max_matches=%d",
            pattern,
            regex,
            case_insensitive,
            language,
            channel,
            video_ids,
            cross_segment,
            max_matches,
        )

        # Step 1: Validate pattern
        self._validate_pattern(pattern, regex=regex)

        # Normalize a literal search phrase so a line break / nbsp in the
        # pattern (or in normalized stored text) still matches (#293).
        pattern = _normalize_literal_pattern(pattern, regex=regex)

        # Step 2: Find matching segments (single-segment)
        matched_segments = await self._segment_repo.find_by_text_pattern(
            session,
            pattern=pattern,
            regex=regex,
            case_insensitive=case_insensitive,
            language=language,
            channel=channel,
            video_ids=video_ids,
        )

        re_flags = re.IGNORECASE if case_insensitive else 0

        # Step 3: Cross-segment matching
        cross_segment_matches: list[CrossSegmentMatch] = []
        if cross_segment:
            cross_segment_matches = await self._find_cross_segment_matches(
                session,
                pattern=pattern,
                replacement=replacement,
                regex=regex,
                case_insensitive=case_insensitive,
                re_flags=re_flags,
                language=language,
                channel=channel,
                video_ids=video_ids,
                single_segment_ids={seg.id for seg in matched_segments},
            )

        # Step 4: Collect all video_ids for batch title/channel lookup
        all_video_ids: set[str] = set()
        for seg in matched_segments:
            all_video_ids.add(seg.video_id)
        for csm in cross_segment_matches:
            all_video_ids.add(csm.pair.segment_a.video_id)

        # Batch fetch video titles and channel titles
        video_title_map: dict[str, str] = {}
        channel_title_map: dict[str, str] = {}
        if all_video_ids:
            video_result = await session.execute(
                select(VideoDB.video_id, VideoDB.title, VideoDB.channel_id).where(
                    VideoDB.video_id.in_(list(all_video_ids))
                )
            )
            video_rows = list(video_result.all())
            channel_ids_to_fetch: set[str] = set()
            for row in video_rows:
                video_title_map[row.video_id] = row.title or ""
                if row.channel_id:
                    channel_ids_to_fetch.add(row.channel_id)

            if channel_ids_to_fetch:
                channel_result = await session.execute(
                    select(ChannelDB.channel_id, ChannelDB.title).where(
                        ChannelDB.channel_id.in_(list(channel_ids_to_fetch))
                    )
                )
                for ch_row in channel_result.all():
                    channel_title_map[ch_row.channel_id] = ch_row.title or ""

        # Build a map from video_id -> channel_id for lookups
        video_channel_map: dict[str, str | None] = {}
        for row in video_rows if all_video_ids else []:
            video_channel_map[row.video_id] = row.channel_id

        # Step 5: Fetch context segments (prev/next by sequence_number)
        # Collect (video_id, language_code, sequence_number) for all matched
        # segments, then batch-query neighbors.
        context_map: dict[int, tuple[str | None, str | None]] = {}
        if matched_segments or cross_segment_matches:
            await self._batch_fetch_context_segments(
                session,
                matched_segments,
                cross_segment_matches,
                context_map,
            )

        # Step 6: Build BatchPreviewMatch objects
        all_matches: list[BatchPreviewMatch] = []

        # Single-segment matches
        for segment in matched_segments:
            effective_text: str = segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            )

            # T011: Regex timeout enforcement
            proposed_text = await self._compute_replacement_with_timeout(
                effective_text,
                pattern,
                replacement,
                regex,
                re_flags,
                case_insensitive,
            )

            # T013: Skip no-op matches
            if proposed_text == effective_text:
                continue

            # Compute match offset
            match_start, match_end = self._find_match_offsets(
                effective_text,
                pattern,
                regex,
                re_flags,
                case_insensitive,
            )

            v_title = video_title_map.get(segment.video_id, "")
            ch_id = video_channel_map.get(segment.video_id)
            ch_title = channel_title_map.get(ch_id, "") if ch_id else ""

            ctx_before, ctx_after = context_map.get(segment.id, (None, None))

            deep_link = (
                f"/videos/{segment.video_id}"
                f"?lang={segment.language_code}"
                f"&seg={segment.id}"
                f"&t={segment.start_time}"
            )

            all_matches.append(
                BatchPreviewMatch(
                    segment_id=segment.id,
                    video_id=segment.video_id,
                    video_title=v_title,
                    channel_title=ch_title,
                    language_code=segment.language_code,
                    start_time=segment.start_time,
                    current_text=effective_text,
                    proposed_text=proposed_text,
                    match_start=match_start,
                    match_end=match_end,
                    context_before=ctx_before,
                    context_after=ctx_after,
                    has_existing_correction=segment.has_correction,
                    is_cross_segment=False,
                    pair_id=None,
                    deep_link_url=deep_link,
                )
            )

        # Cross-segment matches (two rows per pair)
        for csm in cross_segment_matches:
            pair = csm.pair
            seg_a = pair.segment_a
            seg_b = pair.segment_b
            eff_a: str = segment_effective_text(
                seg_a.text, seg_a.corrected_text, seg_a.has_correction
            )
            eff_b: str = segment_effective_text(
                seg_b.text, seg_b.corrected_text, seg_b.has_correction
            )

            # T013: Skip no-op cross-segment matches
            if csm.text_for_seg_a == eff_a and csm.text_for_seg_b == eff_b:
                continue

            pair_id_str = str(uuid.uuid4())

            # Segment A
            v_title_a = video_title_map.get(seg_a.video_id, "")
            ch_id_a = video_channel_map.get(seg_a.video_id)
            ch_title_a = channel_title_map.get(ch_id_a, "") if ch_id_a else ""
            ctx_before_a, ctx_after_a = context_map.get(seg_a.id, (None, None))

            deep_link_a = (
                f"/videos/{seg_a.video_id}"
                f"?lang={seg_a.language_code}"
                f"&seg={seg_a.id}"
                f"&t={seg_a.start_time}"
            )

            # Match offsets are relative to the combined text, so we compute
            # the offset within seg_a's text for the portion that falls in A.
            # For cross-segment, the match spans the boundary, so match_start
            # for seg_a is csm.match_start (within combined text).
            boundary = pair.boundary_offset
            a_match_start = min(csm.match_start, len(eff_a))
            a_match_end = min(csm.match_end, len(eff_a))

            all_matches.append(
                BatchPreviewMatch(
                    segment_id=seg_a.id,
                    video_id=seg_a.video_id,
                    video_title=v_title_a,
                    channel_title=ch_title_a,
                    language_code=seg_a.language_code,
                    start_time=seg_a.start_time,
                    current_text=eff_a,
                    proposed_text=csm.text_for_seg_a,
                    match_start=a_match_start,
                    match_end=a_match_end,
                    context_before=ctx_before_a,
                    context_after=ctx_after_a,
                    has_existing_correction=seg_a.has_correction,
                    is_cross_segment=True,
                    pair_id=pair_id_str,
                    deep_link_url=deep_link_a,
                )
            )

            # Segment B
            v_title_b = video_title_map.get(seg_b.video_id, "")
            ch_id_b = video_channel_map.get(seg_b.video_id)
            ch_title_b = channel_title_map.get(ch_id_b, "") if ch_id_b else ""
            ctx_before_b, ctx_after_b = context_map.get(seg_b.id, (None, None))

            deep_link_b = (
                f"/videos/{seg_b.video_id}"
                f"?lang={seg_b.language_code}"
                f"&seg={seg_b.id}"
                f"&t={seg_b.start_time}"
            )

            # For seg B the consumed portion starts at offset 0
            b_match_start = 0
            b_consumed = csm.match_end - (boundary + 1)
            b_match_end = max(b_consumed, 0)

            all_matches.append(
                BatchPreviewMatch(
                    segment_id=seg_b.id,
                    video_id=seg_b.video_id,
                    video_title=v_title_b,
                    channel_title=ch_title_b,
                    language_code=seg_b.language_code,
                    start_time=seg_b.start_time,
                    current_text=eff_b,
                    proposed_text=csm.text_for_seg_b,
                    match_start=b_match_start,
                    match_end=b_match_end,
                    context_before=ctx_before_b,
                    context_after=ctx_after_b,
                    has_existing_correction=seg_b.has_correction,
                    is_cross_segment=True,
                    pair_id=pair_id_str,
                    deep_link_url=deep_link_b,
                )
            )

        # T012: Cap at max_matches but report true total
        total_count = len(all_matches)
        capped_matches = all_matches[:max_matches]

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "find_matching_segments completed: total_count=%d, "
            "returned=%d, duration=%.2fs",
            total_count,
            len(capped_matches),
            _elapsed,
        )

        return capped_matches, total_count

    async def apply_to_segments(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        replacement: str,
        segment_ids: list[int],
        regex: bool = False,
        case_insensitive: bool = False,
        cross_segment: bool = False,
        correction_type: CorrectionType = CorrectionType.PROPER_NOUN,
        correction_note: str | None = None,
        auto_rebuild: bool = True,
        corrected_by_user_id: str = ACTOR_CLI_BATCH,
        entity_id: UUID | None = None,
        batch_id: uuid.UUID | None = None,
    ) -> BatchApplyResult:
        """
        Apply find-replace corrections to an explicit set of segment IDs.

        Fetches segments by the provided IDs, re-validates that the pattern
        still matches each segment's effective text, applies corrections
        via ``TranscriptCorrectionService``, and recomputes each affected
        transcript's correction metadata and full text (Feature 120).

        When *entity_id* is provided, entity mentions are created for each
        occurrence of the replacement text in the corrected segment text,
        with exclusion pattern filtering and counter updates (T027-T031).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern (substring or regex).
        replacement : str
            The replacement text.
        segment_ids : list[int]
            Segment IDs to apply corrections to.
        regex : bool, optional
            If True, treat *pattern* as a regex (default False).
        case_insensitive : bool, optional
            If True, use case-insensitive matching (default False).
        cross_segment : bool, optional
            Whether cross-segment matching was used (default False).
        correction_type : CorrectionType, optional
            Category of correction (default ``CorrectionType.PROPER_NOUN``).
        correction_note : str or None, optional
            Human-readable explanation for the correction.
        auto_rebuild : bool, optional
            Deprecated and ignored (Feature 120): the full text is always rebuilt
            at each commit point, because T7 must hold at every commit.
        corrected_by_user_id : str, optional
            Identifier of the user applying corrections.
        entity_id : UUID or None, optional
            Named-entity ID to associate corrections with. When provided,
            entity mentions are created for replacement text occurrences.
        batch_id : uuid.UUID or None, optional
            UUIDv7 batch identifier for provenance tracking. When provided,
            all corrections in this call share the same batch_id.

        Returns
        -------
        BatchApplyResult
            Counts of applied, skipped, and failed corrections.

        Raises
        ------
        ValueError
            If *entity_id* is provided but the entity does not exist or
            is not active.
        """
        _start_time = time.monotonic()
        logger.info(
            "apply_to_segments started: pattern=%r, segment_ids_count=%d, "
            "regex=%s, case_insensitive=%s, cross_segment=%s, "
            "correction_type=%s, auto_rebuild=%s, entity_id=%s",
            pattern,
            len(segment_ids),
            regex,
            case_insensitive,
            cross_segment,
            correction_type,
            auto_rebuild,
            entity_id,
        )

        # Step 1: Validate pattern
        self._validate_pattern(pattern, regex=regex)

        # Step 1b (T027): Validate entity if provided
        entity: NamedEntityDB | None = None
        if entity_id is not None:
            entity_result = await session.execute(
                select(NamedEntityDB).where(NamedEntityDB.id == entity_id)
            )
            entity = entity_result.scalar_one_or_none()
            if entity is None:
                raise ValueError(f"Named entity with id={entity_id} not found")
            if entity.status != "active":
                raise ValueError(
                    f"Named entity with id={entity_id} is not active "
                    f"(status={entity.status!r})"
                )

        re_flags = re.IGNORECASE if case_insensitive else 0

        # Step 2: Fetch segments by IDs
        segments_result = await session.execute(
            select(TranscriptSegmentDB).where(TranscriptSegmentDB.id.in_(segment_ids))
        )
        segments = list(segments_result.scalars().all())
        segment_map = {seg.id: seg for seg in segments}
        # Read before the loop: a savepoint rollback expires the ORM rows it touched,
        # and an expired attribute can't be loaded lazily under async (Step 3b).
        scope_video_ids = sorted({seg.video_id for seg in segments})

        total_applied = 0
        total_skipped = 0
        total_failed = 0
        failed_segment_ids: list[int] = []
        affected_video_ids: set[str] = set()
        # Feature 116 (T011): (video, language) scopes where a correction created an
        # entity mention, marked stale so proximity can be recomputed for them.
        affected_scopes: set[tuple[str, str]] = set()
        corrected_keys: set[tuple[str, str]] = set()
        matched_form_counts: dict[str, int] = {}
        # Feature 081: segments the pattern matched on their own (excluded from
        # cross-segment pairing so a span never double-counts text already
        # corrected single-segment) vs. those it did not (candidates whose only
        # occurrence may span the boundary into a neighbour).
        single_matched_ids: set[int] = set()
        no_single_match_ids: set[int] = set()

        # Step 3: Process each segment
        for seg_id in segment_ids:
            segment = segment_map.get(seg_id)
            if segment is None:
                total_skipped += 1
                logger.warning(
                    "apply_to_segments: segment %d not found, skipping",
                    seg_id,
                )
                continue

            effective_text: str = segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            )

            # Re-validate that pattern still matches
            if regex:
                match = re.search(pattern, effective_text, flags=re_flags)
            elif case_insensitive:
                match = re.search(
                    re.escape(pattern), effective_text, flags=re.IGNORECASE
                )
            else:
                match = pattern in effective_text  # type: ignore[assignment]

            if not match:
                total_skipped += 1
                no_single_match_ids.add(seg_id)
                logger.debug(
                    "apply_to_segments: pattern no longer matches "
                    "segment %d, skipping",
                    seg_id,
                )
                continue

            single_matched_ids.add(seg_id)

            # Compute replacement
            if regex:
                new_text = re.sub(pattern, replacement, effective_text, flags=re_flags)
            elif case_insensitive:
                new_text = re.sub(
                    re.escape(pattern),
                    replacement,
                    effective_text,
                    flags=re.IGNORECASE,
                )
            else:
                new_text = effective_text.replace(pattern, replacement)

            # Skip no-ops
            if new_text == effective_text:
                total_skipped += 1
                continue

            # Apply correction. A savepoint per segment, because a failure is booked
            # and the loop goes on: its partial writes must not reach the commit.
            try:
                async with session.begin_nested():
                    correction_record = await self._correction_service.apply_correction(
                        session,
                        video_id=segment.video_id,
                        language_code=segment.language_code,
                        segment_id=segment.id,
                        corrected_text=new_text,
                        correction_type=correction_type,
                        correction_note=correction_note,
                        corrected_by_user_id=corrected_by_user_id,
                        batch_id=batch_id,
                        finalize=False,
                    )
                    # T028/T029: Create entity mentions after correction
                    if entity is not None and replacement:
                        await self._create_entity_mentions_for_segment(
                            session,
                            entity=entity,
                            segment=segment,
                            corrected_text=new_text,
                            replacement=replacement,
                            correction_id=correction_record.id,
                            previous_text=effective_text,
                        )
                total_applied += 1
                if entity is not None and replacement:
                    affected_scopes.add((segment.video_id, segment.language_code))
                affected_video_ids.add(segment.video_id)
                corrected_keys.add((segment.video_id, segment.language_code))

                # Track matched forms for ASR alias registration
                if regex:
                    for m in re.findall(pattern, effective_text, flags=re_flags):
                        matched_form_counts[m] = matched_form_counts.get(m, 0) + 1
                else:
                    matched_form_counts[pattern] = (
                        matched_form_counts.get(pattern, 0) + 1
                    )
            except ValueError:
                total_skipped += 1
            except Exception:
                total_failed += 1
                failed_segment_ids.append(seg_id)
                logger.warning(
                    "apply_to_segments: failed to apply correction " "to segment %d",
                    seg_id,
                    exc_info=True,
                )

        # Step 3a (Feature 120): the single-segment corrections commit here, before
        # Step 3b, whose helper commits on its own; so they stay committed even if
        # Step 3b then fails. The order is the correction service's own (P1,
        # FR-006b): proximity scopes, then the entity's counters, then the
        # transcripts' derived metadata, then commit.
        proximity_repo = EntityPairProximityRepository()
        for scope_video_id, scope_language in sorted(affected_scopes):
            await proximity_repo.invalidate_proximity_scopes(
                session,
                video_id=scope_video_id,
                language_code=scope_language,
                reason="correction",
            )
        if entity is not None and total_applied > 0:
            mention_repo = EntityMentionRepository()
            await mention_repo.update_entity_counters(session, [entity.id])
            await mention_repo.update_alias_counters(session, [entity.id])
        finalized = await self._segment_repo.finalize_transcripts(
            session, corrected_keys, corrected_at=datetime.now(tz=UTC)
        )
        await session.commit()
        text_changed = bool(finalized.keys_changed(MetadataField.TRANSCRIPT_TEXT))

        # Step 3b (Feature 081): apply boundary-spanning corrections.
        cross_applied = False
        #
        # A name split across a segment boundary is absent from every single
        # segment, so the per-segment loop above skips it. Detect spanning
        # matches in the selected segments' videos, scope them to the anchor
        # segments the caller actually selected, and route them through the
        # shared cross-segment path — which distributes the name across the
        # pair (T026) and, when an entity is set, records ONE user_correction
        # spanning mention (T027). Runs before alias registration (Step 4) and
        # counter recompute (Step 5) so both account for the span.
        if cross_segment and replacement:
            if scope_video_ids:
                cross_matches = await self._find_cross_segment_matches(
                    session,
                    pattern=pattern,
                    replacement=replacement,
                    regex=regex,
                    case_insensitive=case_insensitive,
                    re_flags=re_flags,
                    language=None,
                    channel=None,
                    video_ids=scope_video_ids,
                    single_segment_ids=single_matched_ids,
                )
                # Selection-scoping: only correct a pair whose FIRST (anchor)
                # segment the caller selected — never a sibling pair elsewhere
                # in the same video that the user did not choose.
                requested_ids = set(segment_ids)
                cross_matches = [
                    m for m in cross_matches if m.pair.segment_a.id in requested_ids
                ]
                if cross_matches:
                    (
                        cs_applied,
                        _cs_skipped,
                        cs_failed,
                        _cs_failed_batches,
                        cs_text_changed,
                    ) = await self._apply_cross_segment_corrections(
                        session,
                        cross_matches,
                        correction_type=correction_type,
                        correction_note=correction_note,
                        # One chunk → the spans are all-or-nothing (a hard
                        # error rolls them all back; Step 3a already committed
                        # the single-segment corrections).
                        batch_size=len(cross_matches),
                        entity=entity,
                        replacement=replacement,
                        batch_id=batch_id,
                    )
                    # Re-classify only the REQUESTED segments that take part in a
                    # span. The per-segment loop booked each as skipped (a
                    # boundary-spanning name matches no single segment). A span's
                    # non-requested partner segment is collateral — never part of
                    # the caller's per-requested-segment tally — so the helper's
                    # per-physical-segment counts are NOT folded in directly;
                    # doing so is what made applied+skipped+failed drift from
                    # len(segment_ids). Moving only the requested segments keeps
                    # that invariant.
                    text_changed = text_changed or cs_text_changed
                    requested_span_segments = {
                        sid
                        for m in cross_matches
                        for sid in (m.pair.segment_a.id, m.pair.segment_b.id)
                        if sid in requested_ids
                    } & no_single_match_ids
                    if cs_failed > 0:
                        # The spans rolled back together, so the requested span
                        # segments genuinely failed.
                        total_skipped -= len(requested_span_segments)
                        total_failed += len(requested_span_segments)
                    else:
                        # ``cs_applied`` counts applied PHYSICAL segments (incl. a
                        # span's non-requested partner); capping to the requested
                        # ones moves exactly the requested segments that were
                        # corrected, leaving any no-op pair's segments skipped.
                        moved = min(len(requested_span_segments), cs_applied)
                        total_skipped -= moved
                        total_applied += moved
                        cross_applied = cs_applied > 0
                        # Register matched forms / mark videos for rebuild only
                        # for spans that actually applied (the commit succeeded).
                        for m in cross_matches:
                            affected_video_ids.add(m.pair.segment_a.video_id)
                            combined = m.pair.combined_text
                            matched_text = combined[m.match_start : m.match_end]
                            matched_form_counts[matched_text] = (
                                matched_form_counts.get(matched_text, 0) + 1
                            )

        # Step 4: Register ASR aliases
        if total_applied > 0:
            for form, count in matched_form_counts.items():
                await self._record_asr_alias_for_batch_replacement(
                    session,
                    pattern=form,
                    replacement=replacement,
                    total_applied=count,
                )

        # Step 5 (T031): recount the entity after the spans' mentions (Step 3a counted
        # the single-segment ones before its commit).
        if entity is not None and cross_applied:
            mention_repo = EntityMentionRepository()
            await mention_repo.update_entity_counters(session, [entity.id])
            await mention_repo.update_alias_counters(session, [entity.id])
            await session.flush()

            # Feature 116 (T011): the corrected scopes were marked stale at each commit
            # point (Step 3a, and per chunk in Step 3b), before the transcripts.

        # Step 6: the full text was rebuilt at each commit point (Feature 120 FR-009).
        # ``auto_rebuild`` is accepted and ignored (deprecated); ``rebuild_triggered``
        # reports whether any transcript's full text changed (research R13).
        rebuild_triggered = text_changed

        await session.commit()

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "apply_to_segments completed: applied=%d, skipped=%d, "
            "failed=%d, affected_videos=%d, rebuild=%s, duration=%.2fs",
            total_applied,
            total_skipped,
            total_failed,
            len(affected_video_ids),
            rebuild_triggered,
            _elapsed,
        )

        return BatchApplyResult(
            total_applied=total_applied,
            total_skipped=total_skipped,
            total_failed=total_failed,
            failed_segment_ids=failed_segment_ids,
            affected_video_ids=list(affected_video_ids),
            rebuild_triggered=rebuild_triggered,
        )

    async def find_and_replace(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        replacement: str,
        regex: bool = False,
        case_insensitive: bool = False,
        language: str | None = None,
        channel: str | None = None,
        video_ids: list[str] | None = None,
        correction_type: CorrectionType = CorrectionType.PROPER_NOUN,
        correction_note: str | None = None,
        batch_size: int = 100,
        dry_run: bool = False,
        progress_callback: Callable[[int], None] | None = None,
        cross_segment: bool = False,
    ) -> BatchCorrectionResult | list[tuple[str, int, float, str, str]]:
        """
        Find segments matching *pattern* and replace with *replacement*.

        In **live mode** (``dry_run=False``), corrections are applied via
        ``TranscriptCorrectionService.apply_correction`` in transaction-safe
        batches.  In **dry-run mode** (``dry_run=True``), no mutations are
        performed — a list of preview tuples is returned instead.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern (substring or regex).
        replacement : str
            The replacement text.
        regex : bool, optional
            If True, treat *pattern* as a regular expression (default False).
        case_insensitive : bool, optional
            If True, use case-insensitive matching (default False).
        language : str or None, optional
            Filter by language_code.
        channel : str or None, optional
            Filter by channel_id.
        video_ids : list of str or None, optional
            Filter by video_id list.
        correction_type : CorrectionType, optional
            Category of correction (default ``CorrectionType.PROPER_NOUN``).
        correction_note : str or None, optional
            Human-readable explanation for the correction.
        batch_size : int, optional
            Number of items per transaction chunk (default 100).
        dry_run : bool, optional
            If True, return preview tuples instead of applying corrections
            (default False).
        progress_callback : Callable[[int], None] or None, optional
            Called with the chunk length after each batch completes
            (live mode only).

        Returns
        -------
        BatchCorrectionResult
            When ``dry_run=False``: full result with counts.
        list[tuple[str, int, float, str, str]]
            When ``dry_run=True``: list of
            ``(video_id, segment_id, start_time, current_text, proposed_text)``
            preview tuples.

        Raises
        ------
        ValueError
            If *regex* is True and the pattern cannot be compiled.
        """
        # T016: Structured logging — start
        _start_time = time.monotonic()
        logger.info(
            "find_and_replace started: pattern=%r, regex=%s, case_insensitive=%s, "
            "language=%s, channel=%s, video_ids=%s, dry_run=%s, batch_size=%d, "
            "cross_segment=%s",
            pattern,
            regex,
            case_insensitive,
            language,
            channel,
            video_ids,
            dry_run,
            batch_size,
            cross_segment,
        )

        # Step 1: Validate pattern
        self._validate_pattern(pattern, regex=regex)

        # Normalize a literal search phrase so a line break / nbsp in the
        # pattern (or in normalized stored text) still matches (#293). Applied
        # before both the dry-run delegation and the live find/replace so all
        # paths use the same normalized pattern.
        pattern = _normalize_literal_pattern(pattern, regex=regex)

        # ------ Dry-run mode: delegate to find_matching_segments() ------
        if dry_run:
            preview_matches, _total = await self.find_matching_segments(
                session,
                pattern=pattern,
                replacement=replacement,
                regex=regex,
                case_insensitive=case_insensitive,
                language=language,
                channel=channel,
                video_ids=video_ids,
                cross_segment=cross_segment,
                max_matches=999_999,  # no cap for CLI dry-run
            )
            # Convert BatchPreviewMatch objects to legacy tuple format
            previews: list[tuple[str, int, float, str, str]] = []
            for m in preview_matches:
                previews.append(
                    (
                        m.video_id,
                        m.segment_id,
                        m.start_time,
                        m.current_text,
                        m.proposed_text,
                    )
                )
            _elapsed = time.monotonic() - _start_time
            logger.info(
                "find_and_replace completed (dry_run): matched=%d, " "duration=%.2fs",
                len(previews),
                _elapsed,
            )
            return previews

        # ------ Live mode: keep existing apply logic for CLI ------

        # Generate a UUIDv7 batch identifier for provenance tracking
        batch_id = uuid.UUID(bytes=uuid7().bytes)

        # Step 2: Count total segments in filter scope
        total_scanned = await self._segment_repo.count_filtered(
            session,
            language=language,
            channel=channel,
            video_ids=video_ids,
        )

        # Step 3: Find matching segments (single-segment matching)
        matched_segments = await self._segment_repo.find_by_text_pattern(
            session,
            pattern=pattern,
            regex=regex,
            case_insensitive=case_insensitive,
            language=language,
            channel=channel,
            video_ids=video_ids,
        )

        total_matched = len(matched_segments)

        # Build regex flags for Python-side replacement
        re_flags = re.IGNORECASE if case_insensitive else 0

        # Helper: compute the new text for a segment
        def _compute_new_text(segment: Any) -> str:
            effective_text: str = segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            )
            if regex:
                return re.sub(pattern, replacement, effective_text, flags=re_flags)
            if case_insensitive:
                return re.sub(
                    re.escape(pattern),
                    replacement,
                    effective_text,
                    flags=re.IGNORECASE,
                )
            return effective_text.replace(pattern, replacement)

        # ------------------------------------------------------------------
        # Cross-segment matching (T020-T025)
        # ------------------------------------------------------------------
        cross_segment_matches: list[CrossSegmentMatch] = []

        if cross_segment:
            cross_segment_matches = await self._find_cross_segment_matches(
                session,
                pattern=pattern,
                replacement=replacement,
                regex=regex,
                case_insensitive=case_insensitive,
                re_flags=re_flags,
                language=language,
                channel=channel,
                video_ids=video_ids,
                single_segment_ids={seg.id for seg in matched_segments},
            )

        # ------ Live mode ------
        # Count unique videos among matched segments
        unique_video_ids = {seg.video_id for seg in matched_segments}
        # Include cross-segment matches in unique video count
        for csm in cross_segment_matches:
            unique_video_ids.add(csm.pair.segment_a.video_id)
        unique_videos = len(unique_video_ids)

        # Add cross-segment matched segments to total_matched count
        # Each segment in a pair counts as 1
        total_matched += len(cross_segment_matches) * 2

        # Zero matches → short-circuit
        if total_matched == 0:
            _elapsed = time.monotonic() - _start_time
            logger.info(
                "find_and_replace completed (zero matches): scanned=%d, duration=%.2fs",
                total_scanned,
                _elapsed,
            )
            return BatchCorrectionResult(
                total_scanned=total_scanned,
                total_matched=0,
                total_applied=0,
                total_skipped=0,
                total_failed=0,
                failed_batches=0,
                unique_videos=0,
            )

        # Collect distinct matched forms for ASR alias registration.
        # For substring mode this is just {pattern: count}; for regex mode
        # re.findall() extracts the actual matched text from each segment.
        matched_form_counts: dict[str, int] = {}

        # Per-item processing function for _process_in_batches
        async def _apply_one(session: AsyncSession, segment: Any) -> str:
            # Capture effective text BEFORE apply_correction mutates the ORM object
            # (apply_correction sets segment.corrected_text and has_correction=True).
            effective_text: str = segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            )

            new_text = _compute_new_text(segment)
            try:
                await self._correction_service.apply_correction(
                    session,
                    video_id=segment.video_id,
                    language_code=segment.language_code,
                    segment_id=segment.id,
                    corrected_text=new_text,
                    correction_type=correction_type,
                    correction_note=correction_note,
                    corrected_by_user_id=ACTOR_CLI_BATCH,
                    batch_id=batch_id,
                    finalize=False,
                )
            except ValueError:
                # No-op: corrected_text == effective text → skip
                return "skipped"

            # Track actual matched forms for alias registration
            if regex:
                for match in re.findall(pattern, effective_text, flags=re_flags):
                    matched_form_counts[match] = matched_form_counts.get(match, 0) + 1
            else:
                matched_form_counts[pattern] = matched_form_counts.get(pattern, 0) + 1

            return "applied"

        total_applied, total_skipped, total_failed, failed_batches = (
            await self._process_in_batches(
                session,
                list(matched_segments),
                _apply_one,
                transcript_key=_segment_key,
                batch_size=batch_size,
                progress_callback=progress_callback,
            )
        )

        # ------------------------------------------------------------------
        # Apply cross-segment corrections (T023-T025)
        # ------------------------------------------------------------------
        if cross_segment_matches:
            cs_applied, cs_skipped, cs_failed, cs_failed_batches, _cs_text = (
                await self._apply_cross_segment_corrections(
                    session,
                    cross_segment_matches,
                    correction_type=correction_type,
                    correction_note=correction_note,
                    batch_size=batch_size,
                    progress_callback=progress_callback,
                    batch_id=batch_id,
                )
            )
            total_applied += cs_applied
            total_skipped += cs_skipped
            total_failed += cs_failed
            failed_batches += cs_failed_batches

            # Track matched forms for cross-segment alias registration
            for csm in cross_segment_matches:
                combined = csm.pair.combined_text
                matched_text = combined[csm.match_start : csm.match_end]
                matched_form_counts[matched_text] = (
                    matched_form_counts.get(matched_text, 0) + 1
                )

        # Auto-register ASR aliases: each distinct matched form is registered
        # as a separate alias with its own occurrence count.
        skipped_ambiguous = 0
        if total_applied > 0:
            for form, count in matched_form_counts.items():
                skipped_ambiguous += await self._record_asr_alias_for_batch_replacement(
                    session,
                    pattern=form,
                    replacement=replacement,
                    total_applied=count,
                )

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "find_and_replace completed: scanned=%d, matched=%d, applied=%d, "
            "skipped=%d, failed=%d, failed_batches=%d, unique_videos=%d, "
            "cross_segment_pairs=%d, duration=%.2fs",
            total_scanned,
            total_matched,
            total_applied,
            total_skipped,
            total_failed,
            failed_batches,
            unique_videos,
            len(cross_segment_matches),
            _elapsed,
        )

        return BatchCorrectionResult(
            total_scanned=total_scanned,
            total_matched=total_matched,
            total_applied=total_applied,
            total_skipped=total_skipped,
            total_failed=total_failed,
            failed_batches=failed_batches,
            unique_videos=unique_videos,
            skipped_ambiguous=skipped_ambiguous,
        )

    async def rebuild_text(
        self,
        session: AsyncSession,
        *,
        video_ids: list[str] | None = None,
        language: str | None = None,
        dry_run: bool = False,
        progress_callback: Callable[[int], None] | None = None,
    ) -> list[dict[str, Any]] | tuple[int, int]:
        """
        Rebuild transcript_text from corrected segments.

        Selects every transcript with a corrected segment, or a stored flag that
        says it has one (Feature 120 FR-010), and rewrites its ``transcript_text``
        through ``finalize_transcripts``: the segments' effective text in sequence
        order, joined by one space, the rule the T7 audit checks. A transcript
        with no segments keeps its text. The dry run previews the same rule.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str] or None, optional
            If provided, restrict to these video IDs.
        language : str or None, optional
            If provided, restrict to this language code.
        dry_run : bool, optional
            If True, return preview dicts instead of mutating (default False).
        progress_callback : Callable[[int], None] or None, optional
            Called with 1 per selected transcript, once its chunk is written.

        Returns
        -------
        list[dict]
            When ``dry_run=True``: list of preview dicts with keys
            ``video_id``, ``language_code``, ``current_length``, ``new_length``.
        tuple[int, int]
            When ``dry_run=False``: ``(transcripts_rebuilt, segments_processed)``,
            counting selected transcripts with segments, whether or not their
            text changed (the output kept from before Feature 120).
        """
        _start_time = time.monotonic()
        logger.info(
            "rebuild_text started: video_ids=%s, language=%s, dry_run=%s",
            video_ids,
            language,
            dry_run,
        )

        selected = await self._segment_repo.transcripts_in_text_scope(
            session, video_ids=video_ids, language=language
        )

        previews: list[dict[str, Any]] = []
        total_rebuilt = 0
        total_segments = 0
        for start in range(0, len(selected), MAX_KEYS_PER_CALL):
            chunk = selected[start : start + MAX_KEYS_PER_CALL]
            keys = [(video_id, language) for video_id, language, _len in chunk]
            # The one full-text rule (T7): what the finalizer writes, read-only here.
            rebuilt = await self._segment_repo.rebuilt_full_texts(session, keys)
            for video_id, language, current_length in chunk:
                key = (video_id, language)
                if key not in rebuilt:  # a transcript with no segments keeps its text
                    continue
                new_text, segments = rebuilt[key]
                total_rebuilt += 1
                total_segments += segments
                if dry_run:
                    previews.append(
                        {
                            "video_id": video_id,
                            "language_code": language,
                            "current_length": current_length,
                            "new_length": len(new_text),
                        }
                    )
            if not dry_run:
                await self._segment_repo.finalize_transcripts(
                    session, keys, fields=frozenset({MetadataField.TRANSCRIPT_TEXT})
                )
            if progress_callback is not None:
                for _ in chunk:  # once per transcript, after its chunk is written
                    progress_callback(1)

        _elapsed = time.monotonic() - _start_time

        if dry_run:
            logger.info(
                "rebuild_text completed (dry_run): previews=%d, duration=%.2fs",
                len(previews),
                _elapsed,
            )
            return previews

        logger.info(
            "rebuild_text completed: rebuilt=%d, segments=%d, duration=%.2fs",
            total_rebuilt,
            total_segments,
            _elapsed,
        )
        return total_rebuilt, total_segments

    async def repair_metadata(
        self,
        session: AsyncSession,
        *,
        dry_run: bool = False,
    ) -> MetadataRepairReport:
        """Recompute drifted transcripts' derived metadata once (Feature 120 US5).

        The plan is the T1-flag, T1-count and T7 audit checks' own keys
        (``metadata_drift``), so the repair and the audit can't disagree. Each field
        is written only where it differs from the segments (FR-017): the flag and
        count for the T1 keys, and the full text for the T7 keys plus any transcript
        whose flag the repair clears while its text is stale (flag true, no corrected
        segment). That flag was the only thing keeping the text in T7's scope (Phase 5
        review, finding 2b). The finalizer decides the text's scope from the stored
        flag before it reassigns the flag, so one call per chunk handles both, and
        locks the chunk's rows in key order (FR-006b).

        It commits per chunk of ``REPAIR_CHUNK_SIZE`` keys. A failure rolls back that
        chunk and stops: the report then counts what was committed (``completed=False``),
        and a re-run finishes the rest, because the drift is recomputed (FR-021a).
        ``last_corrected_at`` is never touched (FR-008). The report holds counts only.

        Parameters
        ----------
        session : AsyncSession
            The session; this method commits and rolls back itself.
        dry_run : bool, optional
            Plan only: report what a real run would write, and write nothing.

        Returns
        -------
        MetadataRepairReport
            The plan's counts (dry run), or the counts actually written.
        """
        drift = await self._segment_repo.metadata_drift(session)
        text_keys = drift.full_text | (
            await self._segment_repo.stale_texts_behind_a_clearing_flag(
                session, drift.flag
            )
        )
        examined = sorted(drift.union | text_keys)
        if dry_run:
            return MetadataRepairReport(
                examined=len(examined),
                flag=len(drift.flag),
                count=len(drift.count),
                full_text=len(text_keys),
                dry_run=True,
            )

        written = dict.fromkeys(MetadataField, 0)
        transcripts_written = 0
        for start in range(0, len(examined), REPAIR_CHUNK_SIZE):
            chunk = examined[start : start + REPAIR_CHUNK_SIZE]
            try:
                # One call locks the chunk's rows in key order (FR-006b). The finalizer
                # decides the text's scope from the stored flag before it reassigns
                # the flag, so a 2b text is rebuilt before its flag clears.
                result = await self._segment_repo.finalize_transcripts(
                    session, chunk, fields=ALL_METADATA_FIELDS
                )
                await session.commit()
            except (SQLAlchemyError, RepositoryError) as exc:
                await session.rollback()
                # No traceback: a statement error carries its bound keys (FR-020b).
                logger.warning(
                    "repair_metadata: the chunk at offset %d failed (%s) and was "
                    "rolled back",
                    start,
                    type(exc).__name__,
                )
                return MetadataRepairReport(
                    examined=len(examined),
                    flag=written[MetadataField.HAS_CORRECTIONS],
                    count=written[MetadataField.CORRECTION_COUNT],
                    full_text=written[MetadataField.TRANSCRIPT_TEXT],
                    written=transcripts_written,
                    dry_run=False,
                    completed=False,
                )
            for metadata_field, keys in result.changed.items():
                written[metadata_field] += len(keys)
            transcripts_written += len(frozenset().union(*result.changed.values()))
        return MetadataRepairReport(
            examined=len(examined),
            flag=written[MetadataField.HAS_CORRECTIONS],
            count=written[MetadataField.CORRECTION_COUNT],
            full_text=written[MetadataField.TRANSCRIPT_TEXT],
            written=transcripts_written,
            dry_run=False,
        )

    async def export_corrections(
        self,
        session: AsyncSession,
        *,
        video_ids: list[str] | None = None,
        correction_type: CorrectionType | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        compact: bool = False,
        format: str = "csv",
        progress_callback: Callable[[int], None] | None = None,
    ) -> tuple[int, str]:
        """
        Export corrections as CSV or JSON string.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str] or None, optional
            Filter by video IDs.
        correction_type : CorrectionType or None, optional
            Filter by correction type.
        since : datetime or None, optional
            Inclusive lower bound on corrected_at.
        until : datetime or None, optional
            Inclusive upper bound on corrected_at.
        compact : bool, optional
            If True, JSON output has no indentation (default False).
        format : str, optional
            Output format: ``"csv"`` or ``"json"`` (default ``"csv"``).
        progress_callback : Callable[[int], None] or None, optional
            Called with 1 after each record is processed.

        Returns
        -------
        tuple[int, str]
            ``(record_count, serialized_string)``.
        """
        _start_time = time.monotonic()
        logger.info(
            "export_corrections started: video_ids=%s, correction_type=%s, "
            "since=%s, until=%s, format=%s, compact=%s",
            video_ids,
            correction_type,
            since,
            until,
            format,
            compact,
        )

        corrections = await self._correction_repo.get_all_filtered(
            session,
            video_ids=video_ids,
            correction_type=correction_type,
            since=since,
            until=until,
        )

        records: list[CorrectionExportRecord] = []
        for c in corrections:
            record = CorrectionExportRecord(
                id=str(c.id),
                video_id=c.video_id,
                language_code=c.language_code,
                segment_id=c.segment_id,
                correction_type=c.correction_type,
                original_text=c.original_text,
                corrected_text=c.corrected_text,
                correction_note=c.correction_note,
                corrected_by_user_id=c.corrected_by_user_id,
                corrected_at=c.corrected_at.isoformat() if c.corrected_at else "",
                version_number=c.version_number,
                batch_id=c.batch_id,
            )
            records.append(record)
            if progress_callback is not None:
                progress_callback(1)

        if format == "json":
            # Custom serializer for UUID and datetime
            def _json_default(obj: Any) -> str:
                if isinstance(obj, UUID | datetime):
                    return str(obj)
                raise TypeError(
                    f"Object of type {type(obj).__name__} is not JSON serializable"
                )

            data = [r.model_dump() for r in records]
            indent = None if compact else 2
            serialized = json.dumps(data, default=_json_default, indent=indent)
        else:
            # CSV format
            output = io.StringIO()
            fieldnames = [
                "id",
                "video_id",
                "language_code",
                "segment_id",
                "correction_type",
                "original_text",
                "corrected_text",
                "correction_note",
                "corrected_by_user_id",
                "corrected_at",
                "version_number",
                "batch_id",
            ]
            writer = csv.DictWriter(output, fieldnames=fieldnames)
            writer.writeheader()
            for record in records:
                writer.writerow(record.model_dump())
            serialized = output.getvalue()

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "export_corrections completed: records=%d, format=%s, duration=%.2fs",
            len(records),
            format,
            _elapsed,
        )
        return len(records), serialized

    async def get_statistics(
        self,
        session: AsyncSession,
        *,
        language: str | None = None,
        top: int = 10,
    ) -> CorrectionStats:
        """
        Get aggregate correction statistics.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        language : str or None, optional
            Restrict statistics to this language code.
        top : int, optional
            Number of top videos to return (default 10).

        Returns
        -------
        CorrectionStats
            Aggregate statistics model.
        """
        _start_time = time.monotonic()
        logger.info(
            "get_statistics started: language=%s, top=%d",
            language,
            top,
        )

        result = await self._correction_repo.get_stats(
            session,
            language=language,
            top=top,
        )

        stats = CorrectionStats(**result)

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "get_statistics completed: total_corrections=%d, total_reverts=%d, "
            "duration=%.2fs",
            stats.total_corrections,
            stats.total_reverts,
            _elapsed,
        )
        return stats

    async def get_patterns(
        self,
        session: AsyncSession,
        *,
        min_occurrences: int = 2,
        limit: int = 25,
        show_completed: bool = False,
        with_remaining: bool = True,
    ) -> list[CorrectionPattern]:
        """
        Discover recurring correction patterns.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        min_occurrences : int, optional
            Minimum occurrences to include (default 2).
        limit : int, optional
            Maximum patterns to return (default 25).
        show_completed : bool, optional
            Include patterns with zero remaining matches (default False).
        with_remaining : bool, optional
            If ``False``, skip the per-pair remaining-match counts — the
            dominant cost of this call — leaving ``remaining_matches`` as
            ``None`` and ordering by ``occurrences``. Callers that do not read
            the count should pass ``False``.

        Returns
        -------
        list[CorrectionPattern]
            Patterns sorted by remaining_matches DESC, or by occurrences DESC
            when ``with_remaining=False``.
        """
        _start_time = time.monotonic()
        logger.info(
            "get_patterns started: min_occurrences=%d, limit=%d, show_completed=%s",
            min_occurrences,
            limit,
            show_completed,
        )

        patterns = await self._correction_repo.get_correction_patterns(
            session,
            min_occurrences=min_occurrences,
            limit=limit,
            show_completed=show_completed,
            with_remaining=with_remaining,
        )

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "get_patterns completed: patterns_found=%d, duration=%.2fs",
            len(patterns),
            _elapsed,
        )
        return patterns

    async def batch_revert(
        self,
        session: AsyncSession,
        *,
        pattern: str = "",
        regex: bool = False,
        case_insensitive: bool = False,
        language: str | None = None,
        video_ids: list[str] | None = None,
        batch_size: int = 100,
        dry_run: bool = False,
        progress_callback: Callable[[int], None] | None = None,
        batch_id: uuid.UUID | None = None,
    ) -> BatchCorrectionResult | list[tuple[str, int, float, str, bool]]:
        """
        Revert corrections on segments whose corrected_text matches *pattern*.

        When *batch_id* is provided, reverts all corrections from that batch
        instead of pattern matching.  Segments that no longer exist are
        silently skipped.

        In **live mode**, each matched segment is reverted via
        ``TranscriptCorrectionService.revert_correction`` in transaction-safe
        batches.  In **dry-run mode**, a list of preview tuples is returned.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern (substring or regex). Ignored when
            *batch_id* is provided.
        regex : bool, optional
            If True, treat *pattern* as a regular expression (default False).
        case_insensitive : bool, optional
            If True, use case-insensitive matching (default False).
        language : str or None, optional
            Filter by language_code.
        video_ids : list of str or None, optional
            Filter by video_id list.
        batch_size : int, optional
            Number of items per transaction chunk (default 100).
        dry_run : bool, optional
            If True, return preview tuples (default False).
        progress_callback : Callable[[int], None] or None, optional
            Called with the chunk length after each batch.
        batch_id : uuid.UUID or None, optional
            If provided, revert all corrections from this batch instead of
            pattern matching.

        Returns
        -------
        BatchCorrectionResult
            When ``dry_run=False``.
        list[tuple[str, int, float, str]]
            When ``dry_run=True``: list of
            ``(video_id, segment_id, start_time, corrected_text)`` tuples.

        Raises
        ------
        ValueError
            If *regex* is True and the pattern cannot be compiled.
        """
        _start_time = time.monotonic()
        logger.info(
            "batch_revert started: pattern=%r, regex=%s, case_insensitive=%s, "
            "language=%s, video_ids=%s, dry_run=%s, batch_size=%d, batch_id=%s",
            pattern,
            regex,
            case_insensitive,
            language,
            video_ids,
            dry_run,
            batch_size,
            batch_id,
        )

        # ------ batch_id mode: revert by batch provenance ------
        if batch_id is not None:
            corrections = await self._correction_repo.get_by_batch_id(session, batch_id)
            if not corrections:
                _elapsed = time.monotonic() - _start_time
                logger.info(
                    "batch_revert completed (batch_id, no corrections found): "
                    "batch_id=%s, duration=%.2fs",
                    batch_id,
                    _elapsed,
                )
                return BatchCorrectionResult(
                    total_scanned=0,
                    total_matched=0,
                    total_applied=0,
                    total_skipped=0,
                    total_failed=0,
                    failed_batches=0,
                    unique_videos=0,
                )

            # Collect unique segment IDs from the batch corrections
            batch_segment_ids = list(
                {c.segment_id for c in corrections if c.segment_id is not None}
            )

            # Fetch segments — skip deleted ones
            segments_result = await session.execute(
                select(TranscriptSegmentDB).where(
                    TranscriptSegmentDB.id.in_(batch_segment_ids)
                )
            )
            segment_map = {seg.id: seg for seg in segments_result.scalars().all()}

            total_skipped_deleted = len(batch_segment_ids) - len(segment_map)
            if total_skipped_deleted > 0:
                logger.warning(
                    "batch_revert (batch_id=%s): skipping %d corrections "
                    "for deleted/missing segments",
                    batch_id,
                    total_skipped_deleted,
                )

            # Filter to segments that exist and have active corrections
            corrected_matches = [
                segment_map[sid]
                for sid in batch_segment_ids
                if sid in segment_map and segment_map[sid].has_correction
            ]
            total_scanned = len(batch_segment_ids)
            total_matched = len(corrected_matches)

            # Dry-run mode for batch_id
            if dry_run:
                previews_batch: list[tuple[str, int, float, str, bool]] = []
                for seg in corrected_matches:
                    previews_batch.append(
                        (
                            seg.video_id,
                            seg.id,
                            seg.start_time,
                            seg.corrected_text or "",
                            False,
                        )
                    )
                return previews_batch

            # Skip further partner/cross-segment logic — go straight to revert
            unique_video_ids = {seg.video_id for seg in corrected_matches}
            unique_videos = len(unique_video_ids)

            # Entity mention cascade
            correction_ids_for_cascade = [c.id for c in corrections]
            mention_repo = EntityMentionRepository()
            affected_entity_ids_batch: list[UUID] = []
            mentions_deleted_batch = 0

            if correction_ids_for_cascade:
                affected_entity_ids_batch = (
                    await mention_repo.get_entity_ids_by_correction_ids(
                        session, correction_ids_for_cascade
                    )
                )
                # Feature 117: the deleted mentions may be proximity evidence;
                # invalidate their scopes BEFORE the delete (lock order).
                for (
                    scope_video_id,
                    scope_language,
                ) in await mention_repo.positioned_scopes_by_correction_ids(
                    session, correction_ids_for_cascade
                ):
                    await EntityPairProximityRepository().invalidate_proximity_scopes(
                        session,
                        video_id=scope_video_id,
                        language_code=scope_language,
                        reason="correction",
                    )
                mentions_deleted_batch = await mention_repo.delete_by_correction_ids(
                    session, correction_ids_for_cascade
                )
                if mentions_deleted_batch > 0:
                    await session.flush()

            reverted_ids_batch: set[int] = set()

            async def _revert_one_batch(session: AsyncSession, segment: Any) -> str:
                if segment.id in reverted_ids_batch:
                    return "skipped"
                try:
                    await self._correction_service.revert_correction(
                        session,
                        segment_id=segment.id,
                        finalize=False,
                    )
                    reverted_ids_batch.add(segment.id)
                except ValueError:
                    return "skipped"
                return "applied"

            total_applied, total_skipped_revert, total_failed, failed_batches = (
                await self._process_in_batches(
                    session,
                    corrected_matches,
                    _revert_one_batch,
                    transcript_key=_segment_key,
                    batch_size=batch_size,
                    progress_callback=progress_callback,
                )
            )

            # Recalculate entity counters
            if affected_entity_ids_batch:
                await mention_repo.update_entity_counters(
                    session, affected_entity_ids_batch
                )
                await mention_repo.update_alias_counters(
                    session, affected_entity_ids_batch
                )
                await session.flush()

            _elapsed = time.monotonic() - _start_time
            logger.info(
                "batch_revert completed (batch_id): batch_id=%s, matched=%d, "
                "applied=%d, skipped=%d (+ %d deleted segments), failed=%d, "
                "unique_videos=%d, mentions_deleted=%d, duration=%.2fs",
                batch_id,
                total_matched,
                total_applied,
                total_skipped_revert + total_skipped_deleted,
                total_skipped_deleted,
                total_failed,
                unique_videos,
                mentions_deleted_batch,
                _elapsed,
            )

            return BatchCorrectionResult(
                total_scanned=total_scanned,
                total_matched=total_matched,
                total_applied=total_applied,
                total_skipped=total_skipped_revert + total_skipped_deleted,
                total_failed=total_failed,
                failed_batches=failed_batches,
                unique_videos=unique_videos,
            )

        # ------ Pattern-based revert (original behavior) ------

        # Step 1: Validate pattern
        self._validate_pattern(pattern, regex=regex)

        # Step 2: Count total segments in filter scope
        total_scanned = await self._segment_repo.count_filtered(
            session,
            language=language,
            video_ids=video_ids,
        )

        # Step 3: Find matching segments (searches effective text)
        matched_segments = await self._segment_repo.find_by_text_pattern(
            session,
            pattern=pattern,
            regex=regex,
            case_insensitive=case_insensitive,
            language=language,
            video_ids=video_ids,
        )

        # Step 4: Filter to only segments with active corrections
        corrected_matches = [seg for seg in matched_segments if seg.has_correction]

        # Step 5: Discover cross-segment partners (T038)
        # For each matched segment, check if its latest correction has a
        # [cross-segment:partner=N] marker.  If so, include the partner
        # in the revert set even if it didn't match the search pattern.
        seen_segment_ids = {seg.id for seg in corrected_matches}
        partner_segments: list[Any] = []
        # Maps segment_id → partner_segment_id for display purposes
        partner_map: dict[int, int] = {}

        for seg in corrected_matches:
            partner_id = await self._get_cross_segment_partner_id(session, seg)
            if partner_id is not None and partner_id not in seen_segment_ids:
                partner_seg = await session.get(TranscriptSegmentDB, partner_id)
                if partner_seg is not None and partner_seg.has_correction:
                    partner_segments.append(partner_seg)
                    seen_segment_ids.add(partner_id)
                    partner_map[seg.id] = partner_id
                elif partner_seg is None:
                    # T039: Missing partner — log warning, continue
                    logger.warning(
                        "Cross-segment partner segment %d not found "
                        "(may have been re-downloaded). Reverting only "
                        "the surviving segment %d.",
                        partner_id,
                        seg.id,
                    )

        all_to_revert = list(corrected_matches) + partner_segments
        total_matched = len(all_to_revert)
        partner_cascade_count = len(partner_segments)

        # ------ Dry-run mode ------
        if dry_run:
            # Return tuples with 5 elements: the 5th is a bool indicating
            # whether the segment was added via partner cascade.
            previews: list[tuple[str, int, float, str, bool]] = []
            for seg in corrected_matches:
                previews.append(
                    (
                        seg.video_id,
                        seg.id,
                        seg.start_time,
                        seg.corrected_text or "",
                        False,
                    )
                )
            for seg in partner_segments:
                previews.append(
                    (
                        seg.video_id,
                        seg.id,
                        seg.start_time,
                        seg.corrected_text or "",
                        True,
                    )
                )
            _elapsed = time.monotonic() - _start_time
            logger.info(
                "batch_revert completed (dry_run): matched=%d, "
                "partner_cascade=%d, duration=%.2fs",
                len(previews),
                partner_cascade_count,
                _elapsed,
            )
            return previews

        # ------ Live mode ------
        unique_video_ids = {seg.video_id for seg in all_to_revert}
        unique_videos = len(unique_video_ids)

        if total_matched == 0:
            _elapsed = time.monotonic() - _start_time
            logger.info(
                "batch_revert completed (zero matches): scanned=%d, duration=%.2fs",
                total_scanned,
                _elapsed,
            )
            return BatchCorrectionResult(
                total_scanned=total_scanned,
                total_matched=0,
                total_applied=0,
                total_skipped=0,
                total_failed=0,
                failed_batches=0,
                unique_videos=0,
            )

        # ---- T033/T034: Entity mention cascade (FR-016) ----
        # Before reverting corrections, collect the correction IDs for the
        # segments being reverted, delete linked entity mentions, and record
        # which entities need counter recalculation afterward.
        #
        # We collect the *latest non-revert* correction ID per segment.
        # Using a lateral subquery avoids N+1 individual queries.
        segment_ids_to_revert = [seg.id for seg in all_to_revert]

        # Query: for each segment being reverted, find the latest correction
        # record's ID (the one that will be reverted).
        latest_correction_subq = (
            select(
                TranscriptCorrectionDB.id,
                TranscriptCorrectionDB.segment_id,
            )
            .where(
                TranscriptCorrectionDB.segment_id.in_(segment_ids_to_revert),
                TranscriptCorrectionDB.correction_type != "revert",
            )
            .distinct(TranscriptCorrectionDB.segment_id)
            .order_by(
                TranscriptCorrectionDB.segment_id,
                TranscriptCorrectionDB.version_number.desc(),
            )
            .subquery()
        )
        correction_id_result = await session.execute(
            select(latest_correction_subq.c.id)
        )
        correction_ids_to_cascade: list[UUID] = list(
            correction_id_result.scalars().all()
        )

        # Collect affected entity IDs and delete linked mentions BEFORE revert
        mention_repo = EntityMentionRepository()
        affected_entity_ids: list[UUID] = []
        mentions_deleted = 0

        if correction_ids_to_cascade:
            affected_entity_ids = await mention_repo.get_entity_ids_by_correction_ids(
                session, correction_ids_to_cascade
            )
            # Feature 117: invalidate the deleted mentions' scopes BEFORE the delete.
            for (
                scope_video_id,
                scope_language,
            ) in await mention_repo.positioned_scopes_by_correction_ids(
                session, correction_ids_to_cascade
            ):
                await EntityPairProximityRepository().invalidate_proximity_scopes(
                    session,
                    video_id=scope_video_id,
                    language_code=scope_language,
                    reason="correction",
                )
            mentions_deleted = await mention_repo.delete_by_correction_ids(
                session, correction_ids_to_cascade
            )
            if mentions_deleted > 0:
                logger.info(
                    "batch_revert mention cascade: deleted %d mentions "
                    "linked to %d corrections, %d entities affected",
                    mentions_deleted,
                    len(correction_ids_to_cascade),
                    len(affected_entity_ids),
                )
                await session.flush()

        # ---- End entity mention cascade ----

        # Track which segments have already been reverted (to avoid
        # double-reverting when both segments in a pair match the pattern).
        reverted_ids: set[int] = set()

        async def _revert_one(session: AsyncSession, segment: Any) -> str:
            if segment.id in reverted_ids:
                return "skipped"
            try:
                await self._correction_service.revert_correction(
                    session,
                    segment_id=segment.id,
                    finalize=False,
                )
                reverted_ids.add(segment.id)
            except ValueError:
                return "skipped"
            return "applied"

        total_applied, total_skipped, total_failed, failed_batches = (
            await self._process_in_batches(
                session,
                all_to_revert,
                _revert_one,
                transcript_key=_segment_key,
                batch_size=batch_size,
                progress_callback=progress_callback,
            )
        )

        # T033: Recalculate entity counters after revert completes
        if affected_entity_ids:
            await mention_repo.update_entity_counters(session, affected_entity_ids)
            await mention_repo.update_alias_counters(session, affected_entity_ids)
            await session.flush()
            logger.info(
                "batch_revert: recalculated counters for %d entities",
                len(affected_entity_ids),
            )

        _elapsed = time.monotonic() - _start_time
        logger.info(
            "batch_revert completed: scanned=%d, matched=%d, applied=%d, "
            "skipped=%d, failed=%d, failed_batches=%d, unique_videos=%d, "
            "partner_cascade=%d, mentions_deleted=%d, duration=%.2fs",
            total_scanned,
            total_matched,
            total_applied,
            total_skipped,
            total_failed,
            failed_batches,
            unique_videos,
            partner_cascade_count,
            mentions_deleted,
            _elapsed,
        )

        return BatchCorrectionResult(
            total_scanned=total_scanned,
            total_matched=total_matched,
            total_applied=total_applied,
            total_skipped=total_skipped,
            total_failed=total_failed,
            failed_batches=failed_batches,
            unique_videos=unique_videos,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _compute_replacement_with_timeout(
        self,
        effective_text: str,
        pattern: str,
        replacement: str,
        regex: bool,
        re_flags: int,
        case_insensitive: bool,
    ) -> str:
        """
        Compute replacement text with regex timeout enforcement (T011).

        Wraps the regex compilation and substitution in an asyncio timeout
        to prevent catastrophic backtracking from blocking the event loop.

        Parameters
        ----------
        effective_text : str
            The current segment text.
        pattern : str
            The search pattern.
        replacement : str
            The replacement text.
        regex : bool
            Whether the pattern is a regex.
        re_flags : int
            Pre-computed regex flags.
        case_insensitive : bool
            Whether matching is case-insensitive.

        Returns
        -------
        str
            The text after replacement.

        Raises
        ------
        ValueError
            If regex operations time out.
        """

        def _do_replace() -> str:
            if regex:
                return re.sub(pattern, replacement, effective_text, flags=re_flags)
            if case_insensitive:
                return re.sub(
                    re.escape(pattern),
                    replacement,
                    effective_text,
                    flags=re.IGNORECASE,
                )
            return effective_text.replace(pattern, replacement)

        if not regex:
            # No timeout needed for non-regex operations
            return _do_replace()

        loop = asyncio.get_running_loop()
        try:
            result = await asyncio.wait_for(
                loop.run_in_executor(None, _do_replace),
                timeout=self._REGEX_TIMEOUT_SECONDS,
            )
            return result
        except TimeoutError as exc:
            raise ValueError(
                "Pattern timed out after 5 seconds \u2014 simplify your regex"
            ) from exc

    @staticmethod
    def _find_match_offsets(
        text: str,
        pattern: str,
        regex: bool,
        re_flags: int,
        case_insensitive: bool,
    ) -> tuple[int, int]:
        """
        Find the character offsets of the first match in *text*.

        Parameters
        ----------
        text : str
            The text to search.
        pattern : str
            The search pattern.
        regex : bool
            Whether the pattern is a regex.
        re_flags : int
            Pre-computed regex flags.
        case_insensitive : bool
            Whether matching is case-insensitive.

        Returns
        -------
        tuple[int, int]
            ``(match_start, match_end)`` character offsets, or
            ``(0, 0)`` if no match is found.
        """
        if regex:
            m = re.search(pattern, text, flags=re_flags)
        elif case_insensitive:
            m = re.search(re.escape(pattern), text, flags=re.IGNORECASE)
        else:
            idx = text.find(pattern)
            if idx >= 0:
                return idx, idx + len(pattern)
            return 0, 0

        if m:
            return m.start(), m.end()
        return 0, 0

    async def _batch_fetch_context_segments(
        self,
        session: AsyncSession,
        matched_segments: Sequence[Any],
        cross_segment_matches: list[CrossSegmentMatch],
        context_map: dict[int, tuple[str | None, str | None]],
    ) -> None:
        """
        Batch-fetch context segments (prev/next by sequence_number).

        For each matched segment, queries the previous and next segment's
        effective text and populates *context_map* keyed by segment ID.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        matched_segments : Sequence
            Single-segment matches.
        cross_segment_matches : list[CrossSegmentMatch]
            Cross-segment matches.
        context_map : dict[int, tuple[str | None, str | None]]
            Output map: segment_id -> (context_before, context_after).
        """
        # Collect all segment info we need context for
        segments_info: list[tuple[int, str, str, int]] = []
        for seg in matched_segments:
            segments_info.append(
                (
                    seg.id,
                    seg.video_id,
                    seg.language_code,
                    seg.sequence_number,
                )
            )
        for csm in cross_segment_matches:
            for seg in (csm.pair.segment_a, csm.pair.segment_b):
                segments_info.append(
                    (
                        seg.id,
                        seg.video_id,
                        seg.language_code,
                        seg.sequence_number,
                    )
                )

        if not segments_info:
            return

        # Batch query: for each (video_id, language_code), get all segments
        # in that group that are neighbors of our matched segments.
        # Build a set of (video_id, lang, seq_num +/- 1) to query.
        neighbor_keys: set[tuple[str, str, int]] = set()
        for _seg_id, vid, lang, seq in segments_info:
            neighbor_keys.add((vid, lang, seq - 1))
            neighbor_keys.add((vid, lang, seq + 1))

        # Group by (video_id, language_code) for efficient querying
        from collections import defaultdict

        grouped: dict[tuple[str, str], set[int]] = defaultdict(set)
        for vid, lang, seq in neighbor_keys:
            if seq >= 0:
                grouped[(vid, lang)].add(seq)

        # Fetch all needed neighbor segments
        neighbor_map: dict[tuple[str, str, int], str] = {}
        for (vid, lang), seq_nums in grouped.items():
            result = await session.execute(
                select(
                    TranscriptSegmentDB.sequence_number,
                    TranscriptSegmentDB.text,
                    TranscriptSegmentDB.corrected_text,
                    TranscriptSegmentDB.has_correction,
                ).where(
                    and_(
                        TranscriptSegmentDB.video_id == vid,
                        TranscriptSegmentDB.language_code == lang,
                        TranscriptSegmentDB.sequence_number.in_(list(seq_nums)),
                    )
                )
            )
            for row in result.all():
                eff = segment_effective_text(
                    row.text, row.corrected_text, row.has_correction
                )
                neighbor_map[(vid, lang, row.sequence_number)] = eff

        # Populate context_map
        for seg_id, vid, lang, seq in segments_info:
            before = neighbor_map.get((vid, lang, seq - 1))
            after = neighbor_map.get((vid, lang, seq + 1))
            context_map[seg_id] = (before, after)

    _CROSS_SEGMENT_PARTNER_RE = re.compile(r"\[cross-segment:partner=(\d+)\]")

    async def _get_cross_segment_partner_id(
        self,
        session: AsyncSession,
        segment: Any,
    ) -> int | None:
        """
        Check whether a segment's latest correction has a cross-segment
        partner marker and return the partner segment ID if found.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        segment : TranscriptSegmentDB
            The segment to inspect.

        Returns
        -------
        int or None
            The partner segment ID, or ``None`` if no marker is present.
        """
        # Query the latest correction record for this segment
        latest_records = await self._correction_repo.get_by_segment(
            session,
            segment.video_id,
            segment.language_code,
            segment.id,
            limit=1,
        )
        if not latest_records:
            return None

        latest = latest_records[0]
        if not latest.correction_note:
            return None

        match = self._CROSS_SEGMENT_PARTNER_RE.search(latest.correction_note)
        if match:
            return int(match.group(1))
        return None

    @staticmethod
    def _extract_pattern_tokens(pattern: str, regex: bool) -> list[str]:
        """
        Extract meaningful word tokens from a search pattern for pre-filtering.

        For plain substring patterns the words are the whitespace-split tokens
        of the pattern itself (e.g. "Johnsen Bomb" -> ["Johnsen", "Bomb"]).

        For regex patterns we strip all regex metacharacters and split on
        whitespace, returning only tokens that are three or more characters
        long to avoid overly broad LIKE conditions.

        Single-token patterns (or regex patterns that reduce to nothing useful)
        return the original pattern string as the sole token so the caller can
        still do a simple LIKE scan.

        Parameters
        ----------
        pattern : str
            The raw search pattern.
        regex : bool
            Whether the pattern is a regular expression.

        Returns
        -------
        list of str
            Non-empty tokens suitable for ``LIKE '%token%'`` queries.
        """
        if not regex:
            tokens = pattern.split()
            return [t for t in tokens if t] or [pattern]

        # For regex: strip metacharacters and word-boundary escape sequences
        # first, then keep alphanumeric runs of length >= 3.
        # Order matters: strip \b, \B, \d, \w etc. before stripping lone backslashes
        # so that "bShine" is not left as a token when the input was "\bJohnsen\b".
        stripped = re.sub(r"\\[a-zA-Z]", " ", pattern)  # \b \B \d \w …
        stripped = re.sub(r"[\\^$.*+?()[\]{}|]", " ", stripped)  # remaining metas
        tokens = [t for t in stripped.split() if len(t) >= 3]
        return tokens if tokens else [pattern]

    async def _get_candidate_video_ids(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        regex: bool,
        case_insensitive: bool,
        language: str | None,
        channel: str | None,
    ) -> list[str]:
        """
        Return video_ids that are candidates for cross-segment matches.

        Runs a lightweight ``SELECT DISTINCT video_id`` query that checks
        segment text for the presence of any token extracted from the pattern.
        This narrows the segment fetch from the entire database down to only
        videos that could plausibly contain a cross-segment match.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            The search pattern.
        regex : bool
            Whether the pattern is a regular expression.
        case_insensitive : bool
            Whether matching should be case-insensitive.
        language : str or None
            Language filter forwarded to the repository.
        channel : str or None
            Channel filter forwarded to the repository.

        Returns
        -------
        list of str
            Candidate video_ids (may be an empty list if no segments match).
        """
        tokens = self._extract_pattern_tokens(pattern, regex)
        logger.debug(
            "Cross-segment pre-filter: querying candidate video_ids for tokens %r",
            tokens,
        )
        return await self._segment_repo.find_candidate_video_ids_for_cross_segment(
            session,
            tokens=tokens,
            language=language,
            channel=channel,
            case_insensitive=case_insensitive,
        )

    async def _find_cross_segment_matches(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        replacement: str,
        regex: bool,
        case_insensitive: bool,
        re_flags: int,
        language: str | None,
        channel: str | None,
        video_ids: list[str] | None,
        single_segment_ids: set[int],
    ) -> list[CrossSegmentMatch]:
        """
        Find cross-segment pattern matches (T020-T022).

        Fetches all segments in scope, groups by (video_id, language_code),
        pairs strictly consecutive segments, and matches the pattern against
        the combined text of each pair. Only matches that span the boundary
        between the two segments are considered cross-segment matches.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        pattern : str
            Search pattern (substring or regex).
        replacement : str
            Replacement text.
        regex : bool
            Whether pattern is a regex.
        case_insensitive : bool
            Whether to use case-insensitive matching.
        re_flags : int
            Pre-computed regex flags.
        language : str or None
            Language filter.
        channel : str or None
            Channel filter.
        video_ids : list[str] or None
            Video ID filter.
        single_segment_ids : set[int]
            IDs of segments already matched by single-segment matching.
            These segments are excluded from cross-segment pairing.

        Returns
        -------
        list[CrossSegmentMatch]
            Cross-segment matches found, with replacement text split
            across the two segments.
        """
        # T020: Fetch segments in scope.
        #
        # Optimization: when no video_ids filter is provided by the caller we
        # perform a lightweight pre-filter query that returns only the
        # video_ids whose segments contain at least one token from the
        # pattern.  This avoids loading every segment in the database for
        # broad searches (e.g. no video_id / no channel / no language filter).
        #
        # The pre-filter is intentionally a superset — it may return video_ids
        # that ultimately produce zero cross-segment matches, but it will never
        # omit a video that could produce one.
        scoped_video_ids = video_ids
        if video_ids is None:
            candidate_ids = await self._get_candidate_video_ids(
                session,
                pattern=pattern,
                regex=regex,
                case_insensitive=case_insensitive,
                language=language,
                channel=channel,
            )
            if not candidate_ids:
                logger.info(
                    "Cross-segment pre-filter returned 0 candidate videos — "
                    "no cross-segment matches possible"
                )
                return []
            scoped_video_ids = candidate_ids
            logger.debug(
                "Cross-segment pre-filter narrowed scope to %d candidate video(s)",
                len(scoped_video_ids),
            )

        all_segments = await self._segment_repo.find_segments_in_scope(
            session,
            language=language,
            channel=channel,
            video_ids=scoped_video_ids,
        )

        # Group by (video_id, language_code)
        from collections import defaultdict

        groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
        for seg in all_segments:
            groups[(seg.video_id, seg.language_code)].append(seg)

        # Build pairs of strictly consecutive segments
        pairs: list[SegmentPair] = []
        for _key, segs in groups.items():
            # Segments are already ordered by sequence_number from the repo
            for i in range(len(segs) - 1):
                seg_a = segs[i]
                seg_b = segs[i + 1]

                # Strictly consecutive: seq_b == seq_a + 1
                if seg_b.sequence_number != seg_a.sequence_number + 1:
                    continue

                # Exclude pairs where either segment has a single-segment match
                if seg_a.id in single_segment_ids or seg_b.id in single_segment_ids:
                    continue

                # Get effective text
                eff_a: str = segment_effective_text(
                    seg_a.text, seg_a.corrected_text, seg_a.has_correction
                )
                eff_b: str = segment_effective_text(
                    seg_b.text, seg_b.corrected_text, seg_b.has_correction
                )

                # Strip whitespace at boundary
                eff_a_stripped = eff_a.rstrip()
                eff_b_stripped = eff_b.lstrip()

                # Skip pairs where either segment has empty effective text
                if not eff_a_stripped or not eff_b_stripped:
                    continue

                # Build combined text and boundary offset
                combined = eff_a_stripped + " " + eff_b_stripped
                boundary = len(eff_a_stripped)

                pairs.append(
                    SegmentPair(
                        segment_a=seg_a,
                        segment_b=seg_b,
                        combined_text=combined,
                        boundary_offset=boundary,
                    )
                )

        # T021: Match pattern against combined text
        # T022: Conflict detection — track claimed segment IDs
        claimed_ids: set[int] = set()
        matches: list[CrossSegmentMatch] = []

        for pair in pairs:
            # Skip if either segment already claimed by a prior cross-segment pair
            if pair.segment_a.id in claimed_ids or pair.segment_b.id in claimed_ids:
                logger.warning(
                    "Cross-segment conflict: segment %d or %d already claimed "
                    "by an earlier pair — skipping pair (seq %d, %d)",
                    pair.segment_a.id,
                    pair.segment_b.id,
                    pair.segment_a.sequence_number,
                    pair.segment_b.sequence_number,
                )
                continue

            combined = pair.combined_text
            boundary = pair.boundary_offset

            # Find matches in combined text
            if regex:
                found_matches = list(re.finditer(pattern, combined, flags=re_flags))
            else:
                # Build match objects for substring search
                search_pattern = re.escape(pattern)
                flags = re.IGNORECASE if case_insensitive else 0
                found_matches = list(re.finditer(search_pattern, combined, flags=flags))

            # Filter to matches that span the boundary
            # A match spans the boundary if it starts at or before boundary
            # AND ends after boundary (the space at position boundary)
            cross_matches = [
                m for m in found_matches if m.start() <= boundary and m.end() > boundary
            ]

            if not cross_matches:
                continue

            # Take the first boundary-spanning match (non-overlapping patterns
            # can produce at most one match spanning any given position)
            match = cross_matches[0]
            ms, me = match.start(), match.end()

            # Compute replacement text for each segment
            # For regex with backreferences, use match.expand()
            actual_replacement = match.expand(replacement) if regex else replacement

            eff_a_stripped = combined[:boundary]
            eff_b_stripped = combined[boundary + 1 :]  # skip the space

            a_prefix = eff_a_stripped[:ms]  # seg A text before the match
            b_consumed = me - (boundary + 1)  # chars of seg B consumed by match
            b_suffix = eff_b_stripped[b_consumed:]  # seg B text after the match

            # T026: Distribute the corrected name across the boundary when it has
            # two or more whole tokens, so neither segment is forced to hold the
            # entire name. Segment A keeps the leading token(s), segment B the
            # trailing token(s), split at the point the original match crossed the
            # boundary (``n_a`` = whole matched tokens that sat on A's side, clamped
            # so each side keeps at least one token). A single-token replacement has
            # no interior split point, so it is absorbed into A (today's behavior)
            # and seg B may be emptied — the only case the FR-008 warning fires.
            repl_tokens = actual_replacement.split()
            if len(repl_tokens) >= 2:
                a_match_token_count = len(combined[ms:boundary].split())
                n_a = min(max(a_match_token_count, 1), len(repl_tokens) - 1)
                new_a = a_prefix + " " + " ".join(repl_tokens[:n_a])
                new_b = " ".join(repl_tokens[n_a:]) + " " + b_suffix
            else:
                new_a = a_prefix + actual_replacement
                new_b = b_suffix

            # Whitespace normalize
            new_a = " ".join(new_a.split()).strip()
            new_b = " ".join(new_b.split()).strip()

            # Warn if seg B becomes empty (FR-008). Only reachable for the
            # single-token absorb path; a multi-token split always leaves B
            # with at least its trailing token.
            if len(repl_tokens) < 2 and not new_b.strip():
                logger.warning(
                    "Cross-segment correction left segment %d "
                    "(seq %d) empty or whitespace-only (FR-008)",
                    pair.segment_b.id,
                    pair.segment_b.sequence_number,
                )

            csm = CrossSegmentMatch(
                pair=pair,
                match_start=ms,
                match_end=me,
                text_for_seg_a=new_a,
                text_for_seg_b=new_b,
            )
            matches.append(csm)

            # Claim both segments
            claimed_ids.add(pair.segment_a.id)
            claimed_ids.add(pair.segment_b.id)

        logger.info(
            "Cross-segment matching: %d pairs evaluated, %d matches found",
            len(pairs),
            len(matches),
        )
        return matches

    async def _apply_cross_segment_corrections(
        self,
        session: AsyncSession,
        matches: list[CrossSegmentMatch],
        *,
        correction_type: CorrectionType,
        correction_note: str | None,
        batch_size: int,
        progress_callback: Callable[[int], None] | None = None,
        entity: NamedEntityDB | None = None,
        replacement: str = "",
        batch_id: uuid.UUID | None = None,
    ) -> tuple[int, int, int, int, bool]:
        """
        Apply cross-segment corrections (T023-T025, T030).

        For each cross-segment match, applies corrections to both segments
        in the pair using ``TranscriptCorrectionService.apply_correction``.
        Each segment gets a correction note indicating its cross-segment
        partner.

        When *entity* is provided, entity mentions are created for each
        occurrence of the replacement text in the corrected segment texts.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        matches : list[CrossSegmentMatch]
            Cross-segment matches to apply.
        correction_type : CorrectionType
            Category of correction.
        correction_note : str or None
            Base correction note.
        batch_size : int
            Number of pairs per transaction chunk.
        progress_callback : Callable or None
            Progress callback.
        entity : NamedEntityDB or None
            Validated named entity for mention creation (T030).
        replacement : str
            Replacement text for mention position calculation.
        batch_id : uuid.UUID or None, optional
            UUIDv7 batch identifier for provenance tracking.

        Returns
        -------
        tuple[int, int, int, int, bool]
            ``(total_applied, total_skipped, total_failed, failed_batches,
            text_changed)``; the last says whether any transcript's full text
            changed (Feature 120).
        """
        total_applied = 0
        total_skipped = 0
        total_failed = 0
        failed_batches = 0
        text_changed = False

        # Process in batches (batch_size counts pairs)
        for offset in range(0, len(matches), batch_size):
            chunk = matches[offset : offset + batch_size]
            try:
                chunk_applied = 0
                chunk_skipped = 0
                chunk_scopes: set[tuple[str, str]] = set()
                chunk_keys: set[tuple[str, str]] = set()

                for csm in chunk:
                    pair = csm.pair
                    seg_a = pair.segment_a
                    seg_b = pair.segment_b

                    # T025: Correction notes with cross-segment partner info
                    note_a = (
                        f"{correction_note} " if correction_note else ""
                    ) + f"[cross-segment:partner={seg_b.id}]"
                    note_b = (
                        f"{correction_note} " if correction_note else ""
                    ) + f"[cross-segment:partner={seg_a.id}]"

                    previous_a = segment_effective_text(
                        seg_a.text, seg_a.corrected_text, seg_a.has_correction
                    )
                    previous_b = segment_effective_text(
                        seg_b.text, seg_b.corrected_text, seg_b.has_correction
                    )

                    # Apply correction to segment A
                    a_applied = False
                    correction_record_a = None
                    try:
                        correction_record_a = (
                            await self._correction_service.apply_correction(
                                session,
                                video_id=seg_a.video_id,
                                language_code=seg_a.language_code,
                                segment_id=seg_a.id,
                                corrected_text=csm.text_for_seg_a,
                                correction_type=correction_type,
                                correction_note=note_a,
                                corrected_by_user_id=ACTOR_CLI_BATCH,
                                batch_id=batch_id,
                                finalize=False,
                            )
                        )
                        a_applied = True
                    except ValueError:
                        # No-op: text unchanged
                        pass

                    # Apply correction to segment B
                    # FR-008: if correction empties seg B, use a single space. The
                    # shared rule reads it as the correction either way (Feature 120
                    # FR-016); the space is kept so stored rows stay as they were.
                    b_corrected_text = csm.text_for_seg_b or " "
                    b_applied = False
                    correction_record_b = None
                    try:
                        correction_record_b = (
                            await self._correction_service.apply_correction(
                                session,
                                video_id=seg_b.video_id,
                                language_code=seg_b.language_code,
                                segment_id=seg_b.id,
                                corrected_text=b_corrected_text,
                                correction_type=correction_type,
                                correction_note=note_b,
                                corrected_by_user_id=ACTOR_CLI_BATCH,
                                batch_id=batch_id,
                                finalize=False,
                            )
                        )
                        b_applied = True
                    except ValueError:
                        # No-op: text unchanged
                        pass

                    # T030: Create entity mentions on each corrected segment.
                    # For a multi-token name distributed across the boundary (T026)
                    # neither segment alone contains the full replacement, so these
                    # per-segment calls no-op and the span is recorded once by
                    # ``_create_cross_segment_entity_mention`` below. For a
                    # single-token absorb the full name sits in seg A and the
                    # per-segment call records it as an ordinary (single-segment)
                    # mention — the spanning helper then finds no boundary-crossing
                    # occurrence and adds nothing, so there is never a double count.
                    if entity is not None and replacement:
                        if a_applied and correction_record_a is not None:
                            await self._create_entity_mentions_for_segment(
                                session,
                                entity=entity,
                                segment=seg_a,
                                corrected_text=csm.text_for_seg_a,
                                replacement=replacement,
                                correction_id=correction_record_a.id,
                                previous_text=previous_a,
                            )
                        if b_applied and correction_record_b is not None:
                            await self._create_entity_mentions_for_segment(
                                session,
                                entity=entity,
                                segment=seg_b,
                                corrected_text=b_corrected_text,
                                replacement=replacement,
                                correction_id=correction_record_b.id,
                                previous_text=previous_b,
                            )
                        # T027 (FR-016): record the boundary-crossing occurrence as
                        # ONE spanning mention anchored at seg A, via the shared
                        # span-resolution primitive — the same component the
                        # detection scanner uses, so corrections and detection
                        # anchor spans identically (FR-013).
                        # Either side may be the one corrected: a garble only in
                        # segment B still leaves the name running across the
                        # boundary (#426). The mention links to segment A's record
                        # when A changed, else to B's.
                        span_record = (
                            correction_record_a
                            if a_applied and correction_record_a is not None
                            else correction_record_b if b_applied else None
                        )
                        if span_record is not None:
                            await self._create_cross_segment_entity_mention(
                                session,
                                entity=entity,
                                segment_a=seg_a,
                                segment_b=seg_b,
                                text_for_seg_a=(
                                    csm.text_for_seg_a if a_applied else previous_a
                                ),
                                text_for_seg_b=b_corrected_text,
                                replacement=replacement,
                                correction_id=span_record.id,
                            )

                    if a_applied or b_applied:
                        chunk_applied += (1 if a_applied else 0) + (
                            1 if b_applied else 0
                        )
                        # Both segments' transcripts: a pair can't cross languages,
                        # but finalizing each corrected side's key keeps that a fact,
                        # not an assumption.
                        if a_applied:
                            chunk_keys.add((seg_a.video_id, seg_a.language_code))
                        if b_applied:
                            chunk_keys.add((seg_b.video_id, seg_b.language_code))
                        if entity is not None:
                            chunk_scopes.add((seg_a.video_id, seg_a.language_code))
                    else:
                        chunk_skipped += 2

                # Feature 117 (FR-010): this chunk's entity mentions commit HERE, so
                # their proximity scopes must be invalidated in the same commit. The
                # caller's later invalidation would come after this commit, and a
                # failure in between would leave the mentions in "current" scopes.
                for scope_video_id, scope_language in sorted(chunk_scopes):
                    await EntityPairProximityRepository().invalidate_proximity_scopes(
                        session,
                        video_id=scope_video_id,
                        language_code=scope_language,
                        reason="correction",
                    )
                # Scopes first, then the transcripts (FR-006b), then commit.
                finalized = await self._segment_repo.finalize_transcripts(
                    session, chunk_keys, corrected_at=datetime.now(tz=UTC)
                )
                await session.commit()
                # Only once the commit stands does the change count.
                text_changed = text_changed or bool(
                    finalized.keys_changed(MetadataField.TRANSCRIPT_TEXT)
                )
                total_applied += chunk_applied
                total_skipped += chunk_skipped

                logger.debug(
                    "Cross-segment batch committed: offset=%d, applied=%d, "
                    "skipped=%d",
                    offset,
                    chunk_applied,
                    chunk_skipped,
                )
            except Exception:
                await session.rollback()
                failed_batches += 1
                total_failed += len(chunk) * 2  # 2 segments per pair

                logger.warning(
                    "Cross-segment batch failed and rolled back: "
                    "offset=%d, chunk_size=%d",
                    offset,
                    len(chunk),
                    exc_info=True,
                )

            if progress_callback is not None:
                progress_callback(len(chunk))

        return total_applied, total_skipped, total_failed, failed_batches, text_changed

    async def _process_in_batches(
        self,
        session: AsyncSession,
        items: Sequence[T],
        process_fn: Callable[[AsyncSession, T], Awaitable[str]],
        *,
        transcript_key: Callable[[T], tuple[str, str]],
        batch_size: int = 100,
        progress_callback: Callable[[int], None] | None = None,
    ) -> tuple[int, int, int, int]:
        """
        Process *items* in transaction-safe chunks of *batch_size*.

        After each chunk the session is committed.  If a chunk raises an
        exception the session is rolled back, the ``failed_batches`` counter
        is incremented, and processing continues with the next chunk.

        The *process_fn* is an async callable that receives ``(session, item)``
        and returns a status string:

        * ``"applied"`` — the correction was applied successfully.
        * ``"skipped"`` — the item was a no-op (e.g. text already matches).
        * Any other value is treated as ``"applied"``.

        Parameters
        ----------
        session : AsyncSession
            Database session (this method manages commit/rollback).
        items : Sequence[T]
            Items to process.
        process_fn : Callable[[AsyncSession, T], Awaitable[str]]
            Async callable invoked once per item.  Must return ``"applied"``
            or ``"skipped"``. It must call the correction service with
            ``finalize=False``: this loop finalizes the chunk.
        transcript_key : Callable[[T], tuple[str, str]]
            The ``(video_id, language_code)`` of an item's transcript. Every
            applied item's transcript is finalized just before the chunk commits
            (Feature 120 FR-006, FR-006b), so no commit leaves a transcript's
            derived metadata behind its segments.
        batch_size : int, optional
            Number of items per transaction chunk (default 100).
        progress_callback : Callable[[int], None] or None, optional
            Called with the chunk length after each chunk completes (both
            success and failure).

        Returns
        -------
        tuple[int, int, int, int]
            ``(total_applied, total_skipped, total_failed, failed_batches)``
        """
        total_applied = 0
        total_skipped = 0
        total_failed = 0
        failed_batches = 0

        for offset in range(0, len(items), batch_size):
            chunk = items[offset : offset + batch_size]
            try:
                chunk_applied = 0
                chunk_skipped = 0
                chunk_keys: set[tuple[str, str]] = set()
                for item in chunk:
                    status = await process_fn(session, item)
                    if status == "skipped":
                        chunk_skipped += 1
                    else:
                        chunk_applied += 1
                        chunk_keys.add(transcript_key(item))

                # Per-item scope marking happens inside the correction service (the
                # mention rebase), so this transaction already took the scopes; the
                # transcripts come after them (FR-006b). A --batch-size above the
                # finalizer's key cap is taken in sorted slices, so the transaction
                # still locks its transcripts in one key order.
                ordered_keys = sorted(chunk_keys)
                corrected_at = datetime.now(tz=UTC)
                for start in range(0, len(ordered_keys), MAX_KEYS_PER_CALL):
                    await self._segment_repo.finalize_transcripts(
                        session,
                        ordered_keys[start : start + MAX_KEYS_PER_CALL],
                        corrected_at=corrected_at,
                    )
                await session.commit()
                total_applied += chunk_applied
                total_skipped += chunk_skipped

                logger.debug(
                    "Batch committed: offset=%d, applied=%d, skipped=%d",
                    offset,
                    chunk_applied,
                    chunk_skipped,
                )
            except Exception:
                await session.rollback()
                failed_batches += 1
                total_failed += len(chunk)

                logger.warning(
                    "Batch failed and rolled back: offset=%d, chunk_size=%d",
                    offset,
                    len(chunk),
                    exc_info=True,
                )

            if progress_callback is not None:
                progress_callback(len(chunk))

        return total_applied, total_skipped, total_failed, failed_batches

    # ------------------------------------------------------------------
    # Entity mention helpers (T028, T029, T030)
    # ------------------------------------------------------------------

    @staticmethod
    def _find_all_occurrences(text: str, substring: str) -> list[tuple[int, int]]:
        """Find all non-overlapping case-insensitive occurrences of substring.

        Parameters
        ----------
        text : str
            The text to search in.
        substring : str
            The substring to find.

        Returns
        -------
        list[tuple[int, int]]
            List of ``(start, end)`` positions.
        """
        if not substring:
            return []
        # Matched on the original text: lower-casing first can change its length
        # ("İ" lower-cases to two characters) and shift every later offset (#426).
        return [
            (m.start(), m.end())
            for m in re.finditer(re.escape(substring), text, flags=re.IGNORECASE)
        ]

    @staticmethod
    def _is_excluded_by_patterns(
        match_start: int,
        match_end: int,
        corrected_text: str,
        exclusion_patterns: list[Any],
    ) -> bool:
        """Check if a mention position overlaps with any exclusion pattern.

        Parameters
        ----------
        match_start : int
            Start position of the candidate mention.
        match_end : int
            End position of the candidate mention.
        corrected_text : str
            The full corrected segment text.
        exclusion_patterns : list[Any]
            List of exclusion pattern strings from the entity.

        Returns
        -------
        bool
            True if the mention should be suppressed.
        """
        text_lower = corrected_text.lower()
        for exc_pattern in exclusion_patterns:
            if not isinstance(exc_pattern, str) or not exc_pattern:
                continue
            exc_lower = exc_pattern.lower()
            search_start = 0
            while search_start < len(text_lower):
                idx = text_lower.find(exc_lower, search_start)
                if idx == -1:
                    break
                pattern_start = idx
                pattern_end = idx + len(exc_pattern)
                # Overlap check: pattern_start < match_end AND pattern_end > match_start
                if pattern_start < match_end and pattern_end > match_start:
                    return True
                search_start = idx + len(exc_pattern)
        return False

    @staticmethod
    async def _name_spans(
        session: AsyncSession,
        entity: NamedEntityDB,
        text: str,
        language_code: str,
        segment_id: int,
    ) -> list[tuple[int, int]]:
        """Where the scan's matching rule finds ``entity`` in ``text`` (#426).

        No arbitration with other entities' names: a person tagged this correction
        with this entity, and another name must not override that choice.
        """
        # Imported here: the scan service imports cross-segment discovery, which
        # imports this module.
        from chronovista.services.entity_mention_scan_service import (
            EntityMentionScanService,
        )

        return [
            (match.match_start, match.match_end)
            for match in await EntityMentionScanService().detect_in_text(
                session,
                text=text,
                language_code=language_code,
                entity_ids=[entity.id],
                segment_id=segment_id,
                arbitrate_with_neighbours=False,
            )
        ]

    @staticmethod
    async def _reading_mentions(
        session: AsyncSession,
        mention_repo: EntityMentionRepository,
        entity: NamedEntityDB,
        texts: dict[int, str],
    ) -> list[MentionSpan]:
        """The entity's stored mentions in these segments that still read as their
        text: only those occupy an occurrence; a stale row must not hide the
        occurrence it no longer points at (#426)."""
        reading: list[MentionSpan] = []
        for span in await mention_repo.transcript_mention_spans(
            session, segment_ids=list(texts), entity_ids=[entity.id]
        ):
            if span.end_segment_id is None and span.segment_id in texts:
                segment_texts = [(span.segment_id, texts[span.segment_id])]
            else:
                segment_texts = await mention_repo.segment_texts(
                    session,
                    start_segment_id=span.segment_id,
                    end_segment_id=span.end_segment_id or span.segment_id,
                )
            if TranscriptTextIndex.of(segment_texts).mention_reads(
                segment_id=span.segment_id,
                end_segment_id=span.end_segment_id,
                match_start=span.match_start,
                match_end=span.match_end,
                mention_text=span.mention_text,
            ):
                reading.append(span)
        return reading

    @staticmethod
    def _widen_to_name(
        position: tuple[int, int], name_spans: Sequence[tuple[int, int]]
    ) -> tuple[int, int]:
        """The longest name occurrence overlapping ``position``, else ``position``.

        ``name_spans`` come from the scan's own matching rule
        (:meth:`EntityMentionScanService.detect_in_text`).

        Correcting part of a name (a misheard surname) records the whole name, as
        the scanner would, so a later scan finds the occurrence already recorded.
        """
        overlapping = [
            span
            for span in name_spans
            if BatchCorrectionService._overlaps_any(position, [span])
        ]
        if not overlapping:
            return position
        return max(overlapping, key=lambda span: (span[1] - span[0], -span[0]))

    @staticmethod
    def _overlaps_any(
        position: tuple[int, int], spans: Sequence[tuple[int, int]]
    ) -> bool:
        return any(start < position[1] and position[0] < end for start, end in spans)

    async def _create_entity_mentions_for_segment(
        self,
        session: AsyncSession,
        *,
        entity: NamedEntityDB,
        segment: Any,
        corrected_text: str,
        replacement: str,
        correction_id: UUID,
        previous_text: str | None = None,
    ) -> None:
        """Create entity mentions for replacement text occurrences in a segment.

        Finds all non-overlapping occurrences of the replacement text,
        filters out positions that overlap with exclusion patterns, and
        bulk-inserts entity mentions in a savepoint (T028, T029).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        entity : NamedEntityDB
            The validated named entity.
        segment : Any
            The transcript segment ORM object.
        corrected_text : str
            The corrected segment text (after replacement).
        replacement : str
            The replacement text to search for.
        correction_id : UUID
            The correction record's ID to link mentions to.
        previous_text : str | None, optional
            The segment's text before this correction. When given, only occurrences
            the correction touched are recorded; one it left alone is not what the
            person corrected (#426).
        """
        try:
            # Find all occurrences of replacement text in corrected text
            positions = self._find_all_occurrences(corrected_text, replacement)
            if previous_text is not None:
                edit = TextEdit(previous_text, corrected_text)
                positions = [p for p in positions if edit.touches(*p)]
            if not positions:
                return

            # #426: record the entity's whole name occurrence, not just the replaced
            # fragment, and never a second mention of an occurrence already recorded.
            name_spans = await self._name_spans(
                session, entity, corrected_text, segment.language_code, segment.id
            )
            mention_repo = EntityMentionRepository()
            occupied = [
                span.part_in(segment.id, len(corrected_text))
                for span in await self._reading_mentions(
                    session, mention_repo, entity, {segment.id: corrected_text}
                )
            ]

            # T029: Filter out positions overlapping with exclusion patterns
            exclusion_patterns: list[Any] = entity.exclusion_patterns or []
            mentions_to_create: list[EntityMentionCreate] = []

            for position in positions:
                match_start, match_end = self._widen_to_name(position, name_spans)
                if self._overlaps_any((match_start, match_end), occupied):
                    continue
                if exclusion_patterns and self._is_excluded_by_patterns(
                    match_start, match_end, corrected_text, exclusion_patterns
                ):
                    continue
                occupied.append((match_start, match_end))

                mentions_to_create.append(
                    EntityMentionCreate(
                        entity_id=entity.id,
                        segment_id=segment.id,
                        video_id=segment.video_id,
                        language_code=segment.language_code,
                        mention_text=corrected_text[match_start:match_end],
                        detection_method=DetectionMethod.USER_CORRECTION,
                        confidence=1.0,
                        match_start=match_start,
                        match_end=match_end,
                        correction_id=correction_id,
                    )
                )

            if not mentions_to_create:
                return

            # Use a savepoint so failures don't roll back the correction
            async with session.begin_nested():
                await mention_repo.bulk_create_with_conflict_skip(
                    session, mentions_to_create
                )

        except Exception:
            logger.warning(
                "Failed to create entity mentions for entity_id=%s, "
                "segment_id=%s: %s",
                entity.id,
                segment.id,
                "see traceback below",
                exc_info=True,
            )

    async def _create_cross_segment_entity_mention(
        self,
        session: AsyncSession,
        *,
        entity: NamedEntityDB,
        segment_a: Any,
        segment_b: Any,
        text_for_seg_a: str,
        text_for_seg_b: str,
        replacement: str,
        correction_id: UUID,
    ) -> None:
        """Record a boundary-crossing correction as one spanning mention (T027).

        When a correction distributes a multi-token name across two adjacent
        segments (T026), the full name exists only in the two segments read
        together. This assembles their corrected effective texts with the shared
        :class:`~chronovista.services.transcript_text_index.TranscriptTextIndex`
        — the same primitive the detection scanner uses (FR-013) — finds the
        corrected name across the boundary, and writes a single
        ``user_correction`` mention anchored at ``segment_a`` with
        ``end_segment_id`` at ``segment_b``. Occurrences wholly inside one
        segment are left to :meth:`_create_entity_mentions_for_segment`, so a
        single-token absorb is never double-counted.

        The mention is linked to ``segment_a``'s correction record so the
        bidirectional revert cascade (FR-009) removes it when either paired
        segment is reverted.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        entity : NamedEntityDB
            The validated named entity.
        segment_a : Any
            The first (anchor) transcript segment ORM object.
        segment_b : Any
            The second transcript segment ORM object.
        text_for_seg_a : str
            Segment A's corrected effective text.
        text_for_seg_b : str
            Segment B's corrected effective text.
        replacement : str
            The replacement (corrected name) text to locate across the boundary.
        correction_id : UUID
            Segment A's correction record ID, linking the mention for revert.
        """
        try:
            index = TranscriptTextIndex.from_segments(
                [
                    SegmentInput(segment_id=segment_a.id, text=text_for_seg_a),
                    SegmentInput(segment_id=segment_b.id, text=text_for_seg_b),
                ]
            )
            positions = self._find_all_occurrences(index.text, replacement)
            if not positions:
                return

            # #426: whole name occurrence, and no second mention of one already
            # recorded (positions compared in the assembled text of the pair).
            name_spans = await self._name_spans(
                session, entity, index.text, segment_a.language_code, segment_a.id
            )
            mention_repo = EntityMentionRepository()
            occupied: list[tuple[int, int]] = []
            for span in await self._reading_mentions(
                session,
                mention_repo,
                entity,
                {segment_a.id: text_for_seg_a, segment_b.id: text_for_seg_b},
            ):
                located = index.locate(
                    segment_id=span.segment_id,
                    end_segment_id=span.end_segment_id,
                    match_start=span.match_start,
                    match_end=span.match_end,
                )
                if located is not None:
                    occupied.append(located)

            exclusion_patterns: list[Any] = entity.exclusion_patterns or []
            mentions_to_create: list[EntityMentionCreate] = []
            for position in positions:
                match_start, match_end = self._widen_to_name(position, name_spans)
                anchor = index.resolve_span(match_start, match_end)
                # Occurrences inside a single segment belong to the per-segment
                # path; only the boundary-crossing span is recorded here.
                if anchor.end_segment_id is None:
                    continue
                if self._overlaps_any((match_start, match_end), occupied):
                    continue
                if exclusion_patterns and self._is_excluded_by_patterns(
                    match_start, match_end, index.text, exclusion_patterns
                ):
                    continue
                occupied.append((match_start, match_end))
                mentions_to_create.append(
                    EntityMentionCreate(
                        entity_id=entity.id,
                        segment_id=anchor.segment_id,
                        end_segment_id=anchor.end_segment_id,
                        video_id=segment_a.video_id,
                        language_code=segment_a.language_code,
                        mention_text=index.text[match_start:match_end],
                        detection_method=DetectionMethod.USER_CORRECTION,
                        confidence=1.0,
                        match_start=anchor.match_start,
                        match_end=anchor.match_end,
                        mention_context=index.text,
                        correction_id=correction_id,
                    )
                )

            if not mentions_to_create:
                return

            # Use a savepoint so failures don't roll back the correction
            async with session.begin_nested():
                await mention_repo.bulk_create_with_conflict_skip(
                    session, mentions_to_create
                )

        except Exception:
            logger.warning(
                "Failed to create cross-segment entity mention for entity_id=%s, "
                "segments=(%s, %s): see traceback below",
                entity.id,
                segment_a.id,
                segment_b.id,
                exc_info=True,
            )

    async def _record_asr_alias_for_batch_replacement(
        self,
        session: AsyncSession,
        *,
        pattern: str,
        replacement: str,
        total_applied: int,
    ) -> int:
        """Best-effort hook: register the search pattern as an ASR error alias.

        Delegates to :func:`~chronovista.services.asr_alias_registry.register_asr_alias`.
        A corpus-wide find-replace has no single video or adjacent token, so an
        ambiguous replacement (one shared by several entities) resolves to nothing
        rather than an arbitrary entity (Feature 111 FR-008).

        Returns
        -------
        int
            The number of registrations skipped as ambiguous (0 or 1).
        """
        from chronovista.services.asr_alias_registry import register_asr_alias

        return await register_asr_alias(
            session,
            original_text=pattern,
            corrected_text=replacement,
            occurrence_count=total_applied,
            commit=True,
            log_prefix="find-replace",
        )

    @staticmethod
    def _validate_pattern(pattern: str, *, regex: bool) -> None:
        """
        Pre-validate a search pattern before constructing SQL queries.

        When *regex* is ``True``, attempts to compile the pattern using
        ``re.compile`` and raises ``ValueError`` with a user-friendly
        message if the pattern is invalid.  When *regex* is ``False``
        (substring matching), no validation is performed.

        Parameters
        ----------
        pattern : str
            The search pattern (substring or regex).
        regex : bool
            Whether to treat *pattern* as a regular expression.

        Raises
        ------
        ValueError
            If *regex* is ``True`` and the pattern cannot be compiled.
        """
        if not regex:
            return

        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern '{pattern}': {exc}") from exc


__all__ = ["BatchCorrectionService", "WordLevelDiffResult", "word_level_diff"]
