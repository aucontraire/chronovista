"""Batch correction API request/response schemas.

This module defines Pydantic V2 models for the batch corrections API endpoints,
including preview, apply, rebuild-text, batch listing, and batch revert operations.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from chronovista.api.schemas.types import CoercedUUID


class BatchPreviewRequest(BaseModel):
    """Request body for POST /batch-corrections/preview.

    Describes the find-replace pattern and optional scope filters
    used to preview matching segments before applying corrections.

    Attributes
    ----------
    pattern : str
        The search pattern (literal string or regex).
    replacement : str
        The replacement text. Empty string is allowed for deletion.
    is_regex : bool
        Whether the pattern should be interpreted as a regular expression.
    case_insensitive : bool
        Whether matching should ignore case.
    cross_segment : bool
        Whether to match patterns that span across segment boundaries.
    language : str | None
        Optional language code filter (e.g. 'en', 'es').
    channel_id : str | None
        Optional channel ID to restrict the search scope.
    video_ids : list[str] | None
        Optional list of video IDs to restrict the search scope (max 50).
    """

    model_config = ConfigDict(strict=True, str_strip_whitespace=True)

    pattern: str = Field(
        ..., min_length=1, max_length=500, description="Search pattern"
    )
    replacement: str = Field(
        ..., max_length=2000, description="Replacement text (empty string for deletion)"
    )
    is_regex: bool = Field(default=False, description="Interpret pattern as regex")
    case_insensitive: bool = Field(
        default=False, description="Case-insensitive matching"
    )
    cross_segment: bool = Field(
        default=False, description="Match across segment boundaries"
    )
    language: str | None = Field(
        default=None, description="Optional language code filter"
    )
    channel_id: str | None = Field(
        default=None, description="Optional channel ID filter"
    )
    video_ids: list[str] | None = Field(
        default=None, description="Optional video ID filter (max 50)"
    )

    @field_validator("video_ids")
    @classmethod
    def validate_video_ids_length(
        cls,
        v: list[str] | None,
    ) -> list[str] | None:
        """Ensure video_ids list does not exceed 50 items.

        Parameters
        ----------
        v : list[str] | None
            The video IDs list to validate.

        Returns
        -------
        list[str] | None
            The validated list.

        Raises
        ------
        ValueError
            If the list exceeds 50 items.
        """
        if v is not None and len(v) > 50:
            raise ValueError("video_ids must contain at most 50 items")
        return v


class BatchPreviewMatch(BaseModel):
    """A single match result in the batch preview response.

    Attributes
    ----------
    segment_id : int
        The database ID of the matched segment.
    video_id : str
        The YouTube video ID containing the segment.
    video_title : str
        Title of the video.
    channel_title : str
        Title of the channel.
    language_code : str
        Language code of the transcript.
    start_time : float
        Segment start time in seconds.
    current_text : str
        The current segment text.
    proposed_text : str
        The text after applying the replacement.
    match_start : int
        Character offset where the match starts in current_text.
    match_end : int
        Character offset where the match ends in current_text.
    context_before : str | None
        Text from the preceding segment for context.
    context_after : str | None
        Text from the following segment for context.
    has_existing_correction : bool
        Whether this segment already has a correction applied.
    is_cross_segment : bool
        Whether this match spans across segment boundaries.
    pair_id : str | None
        Identifier linking paired cross-segment matches.
    deep_link_url : str
        URL to view this segment in context.
    """

    model_config = ConfigDict(strict=True, from_attributes=True)

    segment_id: int
    video_id: str
    video_title: str
    channel_title: str
    language_code: str
    start_time: float
    current_text: str
    proposed_text: str
    match_start: int
    match_end: int
    context_before: str | None
    context_after: str | None
    has_existing_correction: bool
    is_cross_segment: bool
    pair_id: str | None
    deep_link_url: str


class BatchPreviewResponse(BaseModel):
    """Response envelope for the batch preview endpoint.

    Attributes
    ----------
    matches : list[BatchPreviewMatch]
        List of matching segments with proposed replacements.
    total_count : int
        Total number of matches found.
    pattern : str
        The search pattern that was used.
    replacement : str
        The replacement text that was used.
    is_regex : bool
        Whether the pattern was interpreted as regex.
    case_insensitive : bool
        Whether case-insensitive matching was used.
    cross_segment : bool
        Whether cross-segment matching was enabled.
    """

    model_config = ConfigDict(strict=True)

    matches: list[BatchPreviewMatch]
    total_count: int
    pattern: str
    replacement: str
    is_regex: bool
    case_insensitive: bool
    cross_segment: bool


class BatchApplyRequest(BaseModel):
    """Request body for POST /batch-corrections/apply.

    Applies the find-replace pattern to a specific set of segment IDs
    previously identified through the preview endpoint.

    Attributes
    ----------
    pattern : str
        The search pattern (must match what was used in preview).
    replacement : str
        The replacement text. Empty string allowed for deletion.
    is_regex : bool
        Whether the pattern should be interpreted as a regular expression.
    case_insensitive : bool
        Whether matching should ignore case.
    cross_segment : bool
        Whether to match patterns that span across segment boundaries.
    segment_ids : list[int]
        Segment IDs to apply corrections to (1-200 items).
    correction_type : str
        The type of correction being applied.
    correction_note : str | None
        Optional note explaining the correction (max 500 chars).
    auto_rebuild : bool
        Deprecated and ignored: the full text is always rebuilt (Feature 120).
    entity_id : UUID | None
        Optional named-entity ID to associate corrections with.
    """

    model_config = ConfigDict(strict=True, str_strip_whitespace=True)

    pattern: str = Field(
        ..., min_length=1, max_length=500, description="Search pattern"
    )
    replacement: str = Field(
        ..., max_length=2000, description="Replacement text (empty string for deletion)"
    )
    is_regex: bool = Field(default=False, description="Interpret pattern as regex")
    case_insensitive: bool = Field(
        default=False, description="Case-insensitive matching"
    )
    cross_segment: bool = Field(
        default=False, description="Match across segment boundaries"
    )
    segment_ids: list[int] = Field(
        ..., description="Segment IDs to apply corrections to (1-200 items)"
    )
    correction_type: str = Field(
        default="proper_noun", description="Type of correction"
    )
    correction_note: str | None = Field(
        default=None, max_length=500, description="Optional correction note"
    )
    auto_rebuild: bool = Field(
        default=True,
        description=(
            "Deprecated and ignored: every correction path rebuilds the full text, "
            "so it always matches the segments"
        ),
        # Marks it deprecated in OpenAPI only; Field(deprecated=True) would warn on
        # every read, and the router still reads it.
        json_schema_extra={"deprecated": True},
    )
    entity_id: CoercedUUID | None = Field(
        default=None, description="Optional entity ID to associate corrections with"
    )

    @field_validator("segment_ids")
    @classmethod
    def validate_segment_ids_length(cls, v: list[int]) -> list[int]:
        """Ensure segment_ids list has between 1 and 200 items.

        Parameters
        ----------
        v : list[int]
            The segment IDs list to validate.

        Returns
        -------
        list[int]
            The validated list.

        Raises
        ------
        ValueError
            If the list is empty or exceeds 200 items.
        """
        if len(v) < 1:
            raise ValueError("segment_ids must contain at least 1 item")
        if len(v) > 200:
            raise ValueError("segment_ids must contain at most 200 items")
        return v


class BatchApplyResult(BaseModel):
    """Response for the batch apply endpoint.

    Attributes
    ----------
    total_applied : int
        Number of corrections successfully applied.
    total_skipped : int
        Number of segments skipped (e.g. no match found).
    total_failed : int
        Number of segments that failed to apply.
    failed_segment_ids : list[int]
        IDs of segments that failed.
    affected_video_ids : list[str]
        Video IDs that had corrections applied.
    rebuild_triggered : bool
        Whether any affected transcript's full text changed (Feature 120).
    """

    model_config = ConfigDict(strict=True, from_attributes=True)

    total_applied: int
    total_skipped: int
    total_failed: int
    failed_segment_ids: list[int]
    affected_video_ids: list[str]
    rebuild_triggered: bool = Field(
        description=(
            "True when the full text of at least one affected transcript changed"
        )
    )


class BatchRebuildRequest(BaseModel):
    """Request body for POST /batch-corrections/rebuild-text.

    Triggers a full-text rebuild for the specified videos.

    Attributes
    ----------
    video_ids : list[str]
        Video IDs to rebuild full text for (1-50 items).
    """

    model_config = ConfigDict(strict=True, str_strip_whitespace=True)

    video_ids: list[str] = Field(..., description="Video IDs to rebuild (1-50 items)")

    @field_validator("video_ids")
    @classmethod
    def validate_video_ids_length(cls, v: list[str]) -> list[str]:
        """Ensure video_ids list has between 1 and 50 items.

        Parameters
        ----------
        v : list[str]
            The video IDs list to validate.

        Returns
        -------
        list[str]
            The validated list.

        Raises
        ------
        ValueError
            If the list is empty or exceeds 50 items.
        """
        if len(v) < 1:
            raise ValueError("video_ids must contain at least 1 item")
        if len(v) > 50:
            raise ValueError("video_ids must contain at most 50 items")
        return v


class BatchRebuildResult(BaseModel):
    """Response for the rebuild-text endpoint.

    Attributes
    ----------
    videos_rebuilt : int
        Number of videos successfully rebuilt.
    video_ids : list[str]
        IDs of videos that were rebuilt.
    failed_video_ids : list[str]
        IDs of videos that failed to rebuild.
    """

    model_config = ConfigDict(strict=True, from_attributes=True)

    videos_rebuilt: int
    video_ids: list[str]
    failed_video_ids: list[str]


class BatchListItemResponse(BaseModel):
    """Response model for a single batch in the batch list.

    Attributes
    ----------
    batch_id : uuid.UUID
        UUIDv7 identifying the batch.
    correction_count : int
        Number of corrections in this batch.
    corrected_by_user_id : str
        Identifier of the user/actor who submitted the batch.
    pattern : str
        The search pattern used for the batch find-replace.
    replacement : str
        The replacement text applied by the batch.
    batch_timestamp : datetime
        Timestamp of the batch operation.
    """

    model_config = ConfigDict(strict=True, from_attributes=True)

    batch_id: uuid.UUID
    correction_count: int
    corrected_by_user_id: str
    pattern: str
    replacement: str
    batch_timestamp: datetime


class BatchRevertResponse(BaseModel):
    """Response model for the batch revert (DELETE) endpoint.

    Attributes
    ----------
    reverted_count : int
        Number of corrections successfully reverted.
    skipped_count : int
        Number of corrections skipped (already reverted or missing segments).
    skipped_corrected_again_count : int
        Segments left unchanged because a later correction sits on top of the
        batch's (Feature 125, FR-013). Not included in ``skipped_count``.
    skipped_needs_repair_count : int
        Segments left unchanged because their history needs
        ``chronovista corrections repair-history`` (Feature 125). Not included in
        ``skipped_count``.

    The four counts add up to the batch's segments (SC-004).
    """

    model_config = ConfigDict(strict=True)

    reverted_count: int
    skipped_count: int
    skipped_corrected_again_count: int = 0
    skipped_needs_repair_count: int = 0


class DiffErrorPatternResponse(BaseModel):
    """A recurring ASR error pattern with optional entity association.

    Attributes
    ----------
    error_token : str
        The original (incorrect) text pattern.
    canonical_form : str
        The corrected text that replaced the original.
    frequency : int
        Number of times this correction has been applied.
    remaining_matches : int
        Number of un-corrected instances remaining. When
        ``remaining_matches_capped`` is true this is a floor, not a total.
    remaining_matches_capped : bool
        True when counting stopped at the ceiling and the real figure is
        higher. Present because a bare ``1000`` would be indistinguishable
        from exactly one thousand remaining, and clients render "1000+".
    entity_id : uuid.UUID | None
        Associated named entity UUID, if any.
    entity_name : str | None
        Associated named entity canonical name, if any.
    """

    model_config = ConfigDict(from_attributes=True)

    error_token: str
    canonical_form: str
    frequency: int
    remaining_matches: int
    remaining_matches_capped: bool = False
    entity_id: uuid.UUID | None = None
    entity_name: str | None = None


class CrossSegmentCandidateResponse(BaseModel):
    """A cross-segment ASR error candidate.

    Attributes
    ----------
    segment_n_id : int
        Primary key of the first segment.
    segment_n_text : str
        Effective text of the first segment.
    segment_n1_id : int
        Primary key of the second segment.
    segment_n1_text : str
        Effective text of the second segment.
    proposed_correction : str
        The corrected form derived from the source pattern.
    source_pattern : str
        The original ASR error text from the correction pattern.
    confidence : float
        Confidence score in [0.0, 1.0].
    is_partially_corrected : bool
        Whether one of the two segments has already been corrected.
    video_id : str
        YouTube video ID where the candidate was found.
    """

    model_config = ConfigDict(from_attributes=True)

    segment_n_id: int
    segment_n_text: str
    segment_n1_id: int
    segment_n1_text: str
    proposed_correction: str
    source_pattern: str
    confidence: float
    is_partially_corrected: bool
    video_id: str
    discovery_source: str = "correction_pattern"
