"""
Pydantic models for transcript corrections.

This module provides Pydantic V2 models for transcript correction management,
following the Base/Create/Full model hierarchy per the project Constitution.

Transcript corrections are append-only (FR-018): no update model is provided.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from chronovista.models.enums import REPAIR_NOTE, CorrectionType


class TranscriptCorrectionBase(BaseModel):
    """Base model for transcript corrections with validation.

    Contains common fields and validators for all transcript correction
    operations. Follows the Base/Create/Full model hierarchy per the
    project Constitution.

    Notes
    -----
    Corrections are append-only (FR-018). No update operations are
    supported on this entity.
    """

    video_id: str = Field(
        ...,
        max_length=20,
        description="YouTube video ID",
    )
    language_code: str = Field(
        ...,
        max_length=10,
        description="BCP-47 language code for the transcript being corrected",
    )
    segment_id: int | None = Field(
        default=None,
        description="Optional reference to the transcript segment being corrected",
    )
    correction_type: CorrectionType = Field(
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
        max_length=100,
        description="Identifier of the user who made the correction",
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
        description="On a revert, the correction it undid (Feature 125); None otherwise",
    )

    @field_validator("version_number")
    @classmethod
    def validate_version_number(cls, v: int) -> int:
        """Ensure version_number is at least 1.

        Parameters
        ----------
        v : int
            The version_number value to validate.

        Returns
        -------
        int
            The validated version_number value.

        Raises
        ------
        ValueError
            If version_number is less than 1.
        """
        if v < 1:
            raise ValueError(f"version_number must be >= 1, got {v}")
        return v

    @model_validator(mode="after")
    def validate_corrected_text_differs(self) -> Self:
        """Ensure corrected_text differs from original_text (no-op prevention).

        A revert is exempt (Feature 125): it undoes a correction, which is never
        meaningless even when the text reads the same before and after. That happens
        when the repair resolves a duplicate copy, and when a segment's raw text was
        rewritten to equal its correction (#293) and the revert returns to it.

        Returns
        -------
        Self
            The validated model.

        Raises
        ------
        ValueError
            If corrected_text is identical to original_text on a non-repair record.
        """
        is_revert = self.correction_type == CorrectionType.REVERT
        if self.corrected_text == self.original_text and not is_revert:
            raise ValueError(
                "corrected_text must differ from original_text; "
                "no-op corrections are not permitted"
            )
        return self

    model_config = ConfigDict(
        validate_assignment=True,
        str_strip_whitespace=True,
    )


class TranscriptCorrectionCreate(TranscriptCorrectionBase):
    """Model for creating transcript corrections (used as creation input).

    Extends TranscriptCorrectionBase with no additional fields. This model
    is used as the input payload when recording a new correction. Updates
    are not supported (FR-018 — append-only entity).

    It mirrors ``chk_transcript_corrections_revert_link`` so the create path refuses
    a bad row before the database does. The read model does not: the constraint is
    added ``NOT VALID``, and reverts written before Feature 125 have no link until
    ``corrections repair-history`` runs, so reading them must still work.
    """

    @model_validator(mode="after")
    def validate_revert_link(self) -> Self:
        """Ensure the revert link appears exactly where the schema allows it.

        Returns
        -------
        Self
            The validated model.

        Raises
        ------
        ValueError
            If a non-revert carries a link, or a revert lacks one without being a
            repair record.
        """
        is_revert = self.correction_type == CorrectionType.REVERT
        if not is_revert and self.reverts_correction_id is not None:
            raise ValueError("only a revert may link to the correction it undid")
        if (
            is_revert
            and self.reverts_correction_id is None
            and self.correction_note != REPAIR_NOTE
        ):
            raise ValueError("a revert must link to the correction it undid")
        return self


class TranscriptCorrectionRead(TranscriptCorrectionBase):
    """Full transcript correction model with database fields.

    Extends TranscriptCorrectionBase with database-specific fields such as
    the surrogate primary key and the timestamp recorded at insertion time.
    Used when reading corrections back from the database.
    """

    id: uuid.UUID = Field(
        ...,
        description="Surrogate primary key (UUIDv7)",
    )
    corrected_at: datetime = Field(
        ...,
        description="Timestamp when the correction was recorded",
    )

    model_config = ConfigDict(
        from_attributes=True,
        validate_assignment=True,
    )


__all__ = [
    "HistoryRepairReport",
    "TranscriptCorrectionBase",
    "TranscriptCorrectionCreate",
    "TranscriptCorrectionRead",
]


class HistoryRepairReport(BaseModel):
    """What ``chronovista corrections repair-history`` did, or would do (Feature 125).

    Counts only: no segment text and no identifiers (R1, FR-020). The dry run reports
    the same counts the real run does on the same data (D2); a second run reports
    zeros (D3).
    """

    model_config = ConfigDict(frozen=True)

    segments_needing_repair: int = Field(default=0, ge=0)
    reverts_linked: int = Field(default=0, ge=0)
    reverts_marked: int = Field(default=0, ge=0)
    duplicate_segments_resolved: int = Field(default=0, ge=0)
    segments_reset: int = Field(default=0, ge=0)
    mentions_removed: int = Field(default=0, ge=0)
    unlinkable_reverts: int = Field(default=0, ge=0)
    failed_segments: int = Field(default=0, ge=0)
    constraint: Literal[
        "validated", "would validate", "already valid", "not validated"
    ] = "not validated"
