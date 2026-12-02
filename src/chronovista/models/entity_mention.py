"""
Entity mention models for tracking named entity occurrences in transcript segments.

Defines Pydantic models for entity mentions detected in transcript text,
supporting detection method tracking, confidence scoring, and segment linkage.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import SCAN_DETECTION_METHODS, DetectionMethod, GapKind, MentionSource
from .youtube_types import VideoId

# Detection methods that may produce a cross-segment span (``end_segment_id``
# set). The invariant is "a transcript writer, never title/description/manual":
# the regex scan (``rule_match``), the ASR-error-form scan (``asr_match``,
# Feature 111 — a transcript writer too), and the correction pipeline
# (``user_correction``). ``spacy_ner``/``llm_extraction`` do not emit spans today
# but are not manual; they are simply never constructed with ``end_segment_id``.
# Single committed home so the validator and its contract guard cannot drift.
SPANNING_DETECTION_METHODS: frozenset[DetectionMethod] = frozenset(
    {
        DetectionMethod.RULE_MATCH,
        DetectionMethod.USER_CORRECTION,
        DetectionMethod.ASR_MATCH,
    }
)


class EntityMentionBase(BaseModel):
    """Base model for entity mention data."""

    entity_id: uuid.UUID = Field(
        ..., description="UUID of the named entity being mentioned"
    )
    segment_id: int | None = Field(
        default=None,
        description="ID of the transcript segment containing the mention",
    )
    video_id: VideoId = Field(
        ..., description="YouTube video ID where the mention occurs"
    )
    language_code: str | None = Field(
        default=None,
        description="BCP-47 language code of the transcript segment",
    )
    mention_text: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Exact text span that triggered the mention",
    )
    detection_method: DetectionMethod = Field(
        default=DetectionMethod.RULE_MATCH,
        description="Method used to detect this mention",
    )
    confidence: float | None = Field(
        default=None,
        description="Confidence score of the detection (0.0 to 1.0)",
    )
    match_start: int | None = Field(
        default=None,
        description="Character offset where the mention starts in segment text",
    )
    match_end: int | None = Field(
        default=None,
        description="Character offset where the mention ends in segment text",
    )
    end_segment_id: int | None = Field(
        default=None,
        description=(
            "End segment of a cross-segment mention (Feature 081). NULL means the mention "
            "lies wholly within segment_id and match_end indexes segment_id's text (today's "
            "semantics). When set, the name spans segment_id (first) through end_segment_id "
            "(last), and match_end indexes end_segment_id's text."
        ),
    )
    correction_id: uuid.UUID | None = Field(
        default=None,
        description="UUID of the correction that created or updated this mention",
    )
    alias_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "UUID of the alias that produced this auto-detected mention (#298). "
            "Set only for rule_match mentions attributed to exactly one alias; "
            "NULL for manual/user_correction mentions and fold-ambiguous spans."
        ),
    )
    mention_source: MentionSource = Field(
        default=MentionSource.TRANSCRIPT,
        description="Source location where the mention was found (transcript, title, description)",
    )
    mention_context: str | None = Field(
        default=None,
        description="Context snippet (~150 chars) around the match, populated for description mentions",
    )
    gap_kinds: list[GapKind] | None = Field(
        default=None,
        description=(
            "How a stumbled name was spoken (Feature 122): the sorted, distinct stumble "
            "kinds a disfluency-gap match used. NULL for a fluent occurrence."
        ),
    )

    @field_validator("gap_kinds")
    @classmethod
    def validate_gap_kinds(cls, v: list[GapKind] | None) -> list[GapKind] | None:
        """Validate a stumble record is non-empty, sorted and distinct (register M9).

        Parameters
        ----------
        v : list[GapKind] | None
            The stumble kinds to validate.

        Returns
        -------
        list[GapKind] | None
            The validated kinds, or None for a fluent mention.

        Raises
        ------
        ValueError
            If the list is empty, unsorted, or repeats a kind.
        """
        if v is None:
            return None
        values = [kind.value for kind in v]
        if not values:
            raise ValueError("gap_kinds must be None or non-empty")
        if values != sorted(set(values)):
            raise ValueError("gap_kinds must be sorted and distinct")
        return v

    @field_validator("confidence")
    @classmethod
    def validate_confidence_range(cls, v: float | None) -> float | None:
        """Validate confidence is within valid range.

        Parameters
        ----------
        v : float | None
            The confidence value to validate.

        Returns
        -------
        float | None
            The validated confidence value, or None for manual mentions.

        Raises
        ------
        ValueError
            If confidence is outside the [0.0, 1.0] range.
        """
        if v is None:
            return None
        if v < 0.0 or v > 1.0:
            raise ValueError("Confidence must be between 0.0 and 1.0")
        return v

    model_config = ConfigDict(
        validate_assignment=True,
    )


class EntityMentionCreate(EntityMentionBase):
    """Model for creating entity mentions with manual vs automated validation."""

    @model_validator(mode="after")
    def validate_manual_fields(self) -> EntityMentionCreate:
        """Validate field constraints based on detection method and mention source.

        Manual mentions must have NULL segment_id, match_start, match_end,
        confidence, and language_code. Transcript mentions (non-manual) must
        have a non-NULL segment_id. Title and description mentions have
        segment_id=NULL (they are not segment-bound).

        Returns
        -------
        EntityMentionCreate
            The validated instance.

        Raises
        ------
        ValueError
            If field constraints are violated for the detection method.
        """
        if self.detection_method == DetectionMethod.MANUAL:
            if self.segment_id is not None:
                raise ValueError("segment_id must be None for manual mentions")
            if self.match_start is not None:
                raise ValueError("match_start must be None for manual mentions")
            if self.match_end is not None:
                raise ValueError("match_end must be None for manual mentions")
            if self.confidence is not None:
                raise ValueError("confidence must be None for manual mentions")
            if self.language_code is not None:
                raise ValueError("language_code must be None for manual mentions")
            if self.end_segment_id is not None:
                raise ValueError("end_segment_id must be None for manual mentions")
        else:
            # Title and description mentions are not segment-bound
            if (
                self.mention_source == MentionSource.TRANSCRIPT
                and self.segment_id is None
            ):
                raise ValueError("segment_id is required for transcript mentions")
        # A cross-segment span (Feature 081) must anchor on a start segment, be
        # transcript-sourced, and come from a transcript writer — never
        # title/description/manual. See SPANNING_DETECTION_METHODS.
        if self.end_segment_id is not None:
            if self.segment_id is None:
                raise ValueError("end_segment_id requires a non-NULL segment_id")
            if self.mention_source != MentionSource.TRANSCRIPT:
                raise ValueError("end_segment_id is only valid for transcript mentions")
            if self.detection_method not in SPANNING_DETECTION_METHODS:
                raise ValueError(
                    "end_segment_id is only valid for a transcript-writer "
                    "detection method (rule_match, user_correction, asr_match)"
                )
        # alias provenance (#298) is only meaningful for auto-detected mentions;
        # manual and correction-derived mentions must never carry a link.
        if (
            self.alias_id is not None
            and self.detection_method != DetectionMethod.RULE_MATCH
        ):
            raise ValueError("alias_id is only valid for rule_match mentions")
        # A stumble is something the scan found (Feature 122, M9).
        if (
            self.gap_kinds is not None
            and self.detection_method not in SCAN_DETECTION_METHODS
        ):
            raise ValueError("gap_kinds is only valid for rule_match or asr_match")
        return self


class EntityMention(EntityMentionBase):
    """Full entity mention model with database-assigned fields."""

    id: uuid.UUID = Field(..., description="Entity mention UUID (UUIDv7)")
    created_at: datetime = Field(
        ..., description="Timestamp when the mention record was created"
    )

    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
    )


__all__ = [
    "EntityMentionBase",
    "EntityMentionCreate",
    "EntityMention",
]
