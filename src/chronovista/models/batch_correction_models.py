"""
Pydantic V2 models for batch transcript correction results.

This module provides immutable result models for Feature 036 batch correction
operations, including find-replace results, export records, pattern discovery,
and aggregate statistics.

All result models use ``ConfigDict(frozen=True)`` to enforce immutability,
since they represent computed outputs that should not be mutated after creation.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from chronovista.models.enums import BatchRevertOutcome


class TypeCount(BaseModel):
    """Breakdown row for correction_type statistics.

    Represents a single row in the ``by_type`` aggregate, pairing a
    correction type string with its occurrence count.

    Attributes
    ----------
    correction_type : str
        The correction type label (e.g. ``"spelling"``, ``"proper_noun"``).
    count : int
        Number of corrections of this type (must be >= 0).
    """

    correction_type: str = Field(
        ...,
        description="The correction type label (e.g. 'spelling', 'proper_noun')",
    )
    count: int = Field(
        ...,
        ge=0,
        description="Number of corrections of this type",
    )

    model_config = ConfigDict(frozen=True)


class VideoCount(BaseModel):
    """Row for most-corrected videos ranking.

    Represents a single entry in the ``top_videos`` aggregate, identifying
    a video and its correction count.

    Attributes
    ----------
    video_id : str
        YouTube video ID.
    title : str | None
        Video title, or ``None`` if the title has not been loaded.
    count : int
        Number of corrections for this video (must be >= 0).
    """

    video_id: str = Field(
        ...,
        description="YouTube video ID",
    )
    title: str | None = Field(
        default=None,
        description="Video title (may be None if not loaded)",
    )
    count: int = Field(
        ...,
        ge=0,
        description="Number of corrections for this video",
    )

    model_config = ConfigDict(frozen=True)


class BatchCorrectionResult(BaseModel):
    """Result of a find-replace or batch-revert operation.

    Captures the full outcome of a batch correction pass, including how many
    segments were scanned, matched, applied, skipped, and failed.

    Attributes
    ----------
    total_scanned : int
        Total segments within filter scope (before pattern matching).
    total_matched : int
        Segments matching the search pattern.
    total_applied : int
        Corrections successfully applied.
    total_skipped : int
        No-ops where the segment was already correct.
    total_failed : int
        Errors encountered during apply.
    failed_batches : int
        Transaction batches that failed entirely.
    unique_videos : int
        Distinct video_ids affected by the operation.
    skipped_ambiguous : int
        ASR-alias registrations skipped because the replacement form matched
        several entities and no context could single one out (Feature 111
        FR-008). These are not attached to any entity.
    skipped_corrected_again_count : int
        Batch revert: segments left unchanged because a later correction sits on
        top of the batch's (Feature 125, FR-013). Not in ``total_skipped``.
    skipped_needs_repair_count : int
        Batch revert: segments left unchanged because their history needs
        ``corrections repair-history`` (Feature 125). Not in ``total_skipped``.
    """

    total_scanned: int = Field(
        ...,
        ge=0,
        description="Total segments within filter scope (before pattern matching)",
    )
    total_matched: int = Field(
        ...,
        ge=0,
        description="Segments matching the search pattern",
    )
    total_applied: int = Field(
        ...,
        ge=0,
        description="Corrections successfully applied",
    )
    total_skipped: int = Field(
        ...,
        ge=0,
        description="No-ops where the segment was already correct",
    )
    total_failed: int = Field(
        ...,
        ge=0,
        description="Errors encountered during apply",
    )
    failed_batches: int = Field(
        ...,
        ge=0,
        description="Transaction batches that failed entirely",
    )
    unique_videos: int = Field(
        ...,
        ge=0,
        description="Distinct video_ids affected by the operation",
    )
    skipped_ambiguous: int = Field(
        default=0,
        ge=0,
        description=(
            "ASR-alias registrations skipped as ambiguous (matched several "
            "entities with no disambiguating context)"
        ),
    )
    skipped_corrected_again_count: int = Field(
        default=0,
        ge=0,
        description="Batch revert: left unchanged, a later correction is on top",
    )
    skipped_needs_repair_count: int = Field(
        default=0,
        ge=0,
        description="Batch revert: left unchanged, the history needs repair-history",
    )

    model_config = ConfigDict(frozen=True)


class BatchRevertPlanItem(BaseModel):
    """One segment of a batch revert's dry run (Feature 125, data-model.md)."""

    video_id: str = Field(..., description="The segment's video")
    segment_id: int = Field(..., description="The segment")
    start_time: float = Field(..., description="Where the segment starts, in seconds")
    current_text: str = Field(..., description="What the segment reads now")
    target_text: str | None = Field(
        default=None,
        description="What it reads after the revert; None unless outcome is revert",
    )
    is_partner: bool = Field(
        default=False, description="Reverted as a cross-segment correction's partner"
    )
    outcome: BatchRevertOutcome = Field(..., description="What the real run does")

    model_config = ConfigDict(frozen=True)


class BatchRevertPlan(BaseModel):
    """A batch revert's dry run: the counts the real run returns, and each segment.

    ``result`` equals the real run's ``BatchCorrectionResult`` field by field on the
    same data (D2, SC-004). A dry run reads without locks and writes nothing.
    """

    result: BatchCorrectionResult
    items: list[BatchRevertPlanItem]

    model_config = ConfigDict(frozen=True)


class CorrectionExportRecord(BaseModel):
    """Flat record for CSV/JSON export of a single correction.

    All fields are serialised as strings or primitives suitable for
    tabular export. The ``id`` is a UUID rendered as a string, and
    ``corrected_at`` is an ISO 8601 datetime string.

    Attributes
    ----------
    id : str
        Correction UUID as a string.
    video_id : str
        YouTube video ID.
    language_code : str
        BCP-47 language code for the corrected transcript.
    segment_id : int | None
        Optional transcript segment reference.
    correction_type : str
        Category of correction applied.
    original_text : str
        Original transcript text before correction.
    corrected_text : str
        Corrected transcript text after applying the correction.
    correction_note : str | None
        Optional human-readable explanation for the correction.
    corrected_by_user_id : str | None
        Identifier of the user who made the correction.
    corrected_at : str
        ISO 8601 datetime string when the correction was recorded.
    version_number : int
        Version number of this correction (must be >= 1).
    """

    id: str = Field(
        ...,
        description="Correction UUID as a string",
    )
    video_id: str = Field(
        ...,
        description="YouTube video ID",
    )
    language_code: str = Field(
        ...,
        description="BCP-47 language code for the corrected transcript",
    )
    segment_id: int | None = Field(
        default=None,
        description="Optional transcript segment reference",
    )
    correction_type: str = Field(
        ...,
        description="Category of correction applied",
    )
    original_text: str = Field(
        ...,
        description="Original transcript text before correction",
    )
    corrected_text: str = Field(
        ...,
        description="Corrected transcript text after applying the correction",
    )
    correction_note: str | None = Field(
        default=None,
        description="Optional human-readable explanation for the correction",
    )
    corrected_by_user_id: str | None = Field(
        default=None,
        description="Identifier of the user who made the correction",
    )
    corrected_at: str = Field(
        ...,
        description="ISO 8601 datetime string when the correction was recorded",
    )
    version_number: int = Field(
        ...,
        ge=1,
        description="Version number of this correction (must be >= 1)",
    )
    batch_id: uuid.UUID | None = Field(
        default=None,
        description="Optional batch ID linking corrections from the same batch operation",
    )
    reverts_correction_id: uuid.UUID | None = Field(
        default=None,
        description="On a revert, the correction it undid (Feature 125, FR-022)",
    )
    undone: bool = Field(
        default=False,
        description="This correction has been undone by a revert (Feature 125, FR-022)",
    )

    model_config = ConfigDict(frozen=True)


class CorrectionPattern(BaseModel):
    """Result row for correction pattern discovery.

    Represents a recurring original-to-corrected text transformation
    that has been applied multiple times, along with how many un-corrected
    instances remain.

    Attributes
    ----------
    original_text : str
        The original (incorrect) text pattern.
    corrected_text : str
        The corrected text that replaced the original.
    occurrences : int
        Number of times this correction has been applied (must be >= 0).
    remaining_matches : int | None
        Number of remaining segments that still contain the original text
        (must be >= 0), or ``None`` when the caller asked not to compute it.

        ``None`` means *unknown*, never *zero*. Counting this is by far the
        most expensive part of pattern discovery, and callers that never read
        it can skip it; representing "not computed" as 0 would make a skipped
        count indistinguishable from a correction that has been fully applied.
    """

    original_text: str = Field(
        ...,
        description="The original (incorrect) text pattern",
    )
    corrected_text: str = Field(
        ...,
        description="The corrected text that replaced the original",
    )
    occurrences: int = Field(
        ...,
        ge=0,
        description="Number of times this correction has been applied",
    )
    remaining_matches: int | None = Field(
        ...,
        ge=0,
        description=(
            "Number of remaining segments still containing the original text, "
            "or null when not computed. Null means unknown, not zero."
        ),
    )

    model_config = ConfigDict(frozen=True)


class CorrectionStats(BaseModel):
    """Aggregate correction statistics.

    Provides a high-level summary of all corrections, including totals,
    breakdowns by correction type, and a ranking of the most-corrected videos.

    Attributes
    ----------
    total_corrections : int
        Total number of corrections excluding reverts (must be >= 0).
    total_reverts : int
        Total number of revert operations (must be >= 0).
    unique_segments : int
        Number of distinct segments that have been corrected (must be >= 0).
    unique_videos : int
        Number of distinct videos with corrections (must be >= 0).
    by_type : list[TypeCount]
        Breakdown of corrections by type.
    top_videos : list[VideoCount]
        Ranking of the most-corrected videos.
    """

    total_corrections: int = Field(
        ...,
        ge=0,
        description="Total number of corrections excluding reverts",
    )
    total_reverts: int = Field(
        ...,
        ge=0,
        description="Total number of revert operations",
    )
    unique_segments: int = Field(
        ...,
        ge=0,
        description="Number of distinct segments that have been corrected",
    )
    unique_videos: int = Field(
        ...,
        ge=0,
        description="Number of distinct videos with corrections",
    )
    by_type: list[TypeCount] = Field(
        default_factory=list,
        description="Breakdown of corrections by type",
    )
    top_videos: list[VideoCount] = Field(
        default_factory=list,
        description="Ranking of the most-corrected videos",
    )

    model_config = ConfigDict(frozen=True)


class SegmentPair(BaseModel):
    """Two adjacent transcript segments concatenated for cross-segment matching.

    Represents a conceptual pair of consecutive segments whose effective texts
    are joined with a single space separator.  The ``boundary_offset`` marks
    where segment A's text ends and the space separator sits in
    ``combined_text``.

    Attributes
    ----------
    segment_a : Any
        The first segment (lower ``sequence_number``).
        Expected type: ``chronovista.db.models.TranscriptSegmentDB``.
    segment_b : Any
        The second segment (higher ``sequence_number``).
        Expected type: ``chronovista.db.models.TranscriptSegmentDB``.
    combined_text : str
        ``effective_text(a) + " " + effective_text(b)``.
    boundary_offset : int
        ``len(effective_text(a))`` — position of the space separator
        in ``combined_text`` (must be >= 0).
    """

    segment_a: Any = Field(
        ...,
        description=(
            "The first segment (lower sequence_number). "
            "Expected type: chronovista.db.models.TranscriptSegmentDB"
        ),
    )
    segment_b: Any = Field(
        ...,
        description=(
            "The second segment (higher sequence_number). "
            "Expected type: chronovista.db.models.TranscriptSegmentDB"
        ),
    )
    combined_text: str = Field(
        ...,
        description="effective_text(a) + ' ' + effective_text(b)",
    )
    boundary_offset: int = Field(
        ...,
        ge=0,
        description="len(effective_text(a)), position of space separator",
    )

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)


class CrossSegmentMatch(BaseModel):
    """A pattern match that spans the boundary between two adjacent segments.

    Captures the match location within the combined text of a
    :class:`SegmentPair` and the replacement text split across both segments.

    Attributes
    ----------
    pair : SegmentPair
        The matched segment pair.
    match_start : int
        Start position in ``combined_text`` (must be >= 0).
    match_end : int
        End position in ``combined_text`` (must be >= 0).
    text_for_seg_a : str
        Replacement text placed in segment A.
    text_for_seg_b : str
        Remaining replacement text for segment B.
    """

    pair: SegmentPair = Field(
        ...,
        description="The matched segment pair",
    )
    match_start: int = Field(
        ...,
        ge=0,
        description="Start position in combined_text",
    )
    match_end: int = Field(
        ...,
        ge=0,
        description="End position in combined_text",
    )
    text_for_seg_a: str = Field(
        ...,
        description="Replacement text placed in segment A",
    )
    text_for_seg_b: str = Field(
        ...,
        description="Remaining replacement text for segment B",
    )

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)


class BatchListItem(BaseModel):
    """Summary row for a batch correction group.

    Represents a single batch of corrections sharing the same ``batch_id``,
    aggregating the correction count, actor, pattern/replacement pair, and
    timestamp.  This is a read-only aggregation result — not a database entity.

    Attributes
    ----------
    batch_id : uuid.UUID
        UUIDv7 identifying the batch.
    correction_count : int
        Number of corrections in this batch (must be >= 1).
    corrected_by_user_id : str
        Identifier of the user/actor who submitted the batch.
    pattern : str
        The search pattern used for the batch find-replace.
    replacement : str
        The replacement text applied by the batch.
    batch_timestamp : datetime
        Timestamp of the batch operation.
    """

    batch_id: uuid.UUID = Field(
        ...,
        description="UUIDv7 identifying the batch",
    )
    correction_count: int = Field(
        ...,
        ge=1,
        description="Number of corrections in this batch",
    )
    corrected_by_user_id: str = Field(
        ...,
        description="Identifier of the user/actor who submitted the batch",
    )
    pattern: str = Field(
        ...,
        description="The search pattern used for the batch find-replace",
    )
    replacement: str = Field(
        ...,
        description="The replacement text applied by the batch",
    )
    batch_timestamp: datetime = Field(
        ...,
        description="Timestamp of the batch operation",
    )

    model_config = ConfigDict(frozen=True)


__all__ = [
    "TypeCount",
    "VideoCount",
    "BatchCorrectionResult",
    "CorrectionExportRecord",
    "CorrectionPattern",
    "CorrectionStats",
    "SegmentPair",
    "CrossSegmentMatch",
    "BatchListItem",
]
