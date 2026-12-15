"""
Novel-relationship candidate models (Feature 107).

A relationship candidate is one undirected pair of existing library entities that
co-occur strongly on the title+description channel (lift >= 5 and support >= 5)
with no typed Wikidata tie between them. It is a read-only measurement surface: a
row asserts nothing beyond "candidate." Pairs are stored canonically ordered
(entity_a_id < entity_b_id) so the undirected pair has exactly one representation.

The verdict columns (review_status / review_taxonomy_version /
review_pass_logged_rejections) are forward-compatibility only: the MVP writes no
verdicts. ``review_status`` is a *versioned category*, not a boolean — the concrete
taxonomy (e.g. related-only vs related-or-about) is decided at the confirm/reject
stage and recorded per-row in ``review_taxonomy_version`` — so the field is typed
``str | None`` rather than a hard enum, to keep later taxonomy versions valid
without a migration. The verdict categories of taxonomy ``rtca-v1`` are
``VerdictCategory`` below (written by the review migration script, read by the
candidates page and, since Feature 123, by the graph proximity layer).

Contract (Feature 123, FR-013 to FR-015a): the verdicts are partitioned exactly
into ``KNOWN_RELATION_VERDICTS``, a real relationship, which the graph's "No direct
imported relationship" filter hides like an imported one, and ``BADGED_VERDICTS``,
judged on titles and descriptions only, which stay visible with a badge because
that judgement does not settle what the transcripts show. A new verdict must be
placed in one group; a contract guard fails until it is.

Contract (Feature 124, #446): the library is the one record of verdicts, in two homes.
A candidate row carries its pair's verdict; a pair that is not a candidate keeps its
verdict in ``pair_verdicts``. When both homes hold a verdict for one pair, the
candidate's verdict takes precedence (audit V1 reports the disagreement). Every reader
goes through ``RelationshipCandidateRepository._verdicts()``.

The graph's reviewed layer is derived from that record through ``GRAPH_EDGE_FOR_VERDICT``:
associated_with -> ASSOCIATED_WITH, co_cast -> CO_CAST, covers -> COVERS,
coincidence -> REVIEWED_COINCIDENCE, and artifact -> no edge. Edge type names are
unchanged from the file-based loader. The verdicts file's codes translate by
``verdict_from_code`` (the one-time import), and a verdict's confidence comes from its
origin by ``confidence_for_origin``, which the import and the graph loader share.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# The rtca-v1 verdict categories: a row carries one as its review_status once judged.
VerdictCategory = Literal[
    "associated_with", "co_cast", "covers", "coincidence", "artifact"
]
KNOWN_RELATION_VERDICTS: frozenset[VerdictCategory] = frozenset(
    {"associated_with", "co_cast", "covers"}
)
BADGED_VERDICTS: frozenset[VerdictCategory] = frozenset({"coincidence", "artifact"})

# The verdict -> graph edge type of the derived reviewed layer; ``None`` means no edge.
GRAPH_EDGE_FOR_VERDICT: Mapping[VerdictCategory, str | None] = MappingProxyType(
    {
        "associated_with": "ASSOCIATED_WITH",
        "co_cast": "CO_CAST",
        "covers": "COVERS",
        "coincidence": "REVIEWED_COINCIDENCE",
        "artifact": None,
    }
)

_CODE_VERDICTS: Mapping[str, VerdictCategory] = MappingProxyType(
    {"T": "covers", "C": "coincidence", "A": "artifact"}
)


def verdict_from_code(code: str, via: str | None) -> VerdictCategory:
    """Translate a verdicts-file code into the verdict set (taxonomy ``rtca-v1``).

    ``R`` is co_cast when ``via`` names a shared cast (``cast:<work>``) and associated_with
    otherwise; ``T`` is covers, ``C`` coincidence, and ``A``, ``?`` or anything else artifact.
    """
    if code == "R":
        return "co_cast" if (via or "").startswith("cast:") else "associated_with"
    return _CODE_VERDICTS.get(code, "artifact")


def confidence_for_origin(origin: str | None) -> Literal["high", "medium"]:
    """A verdict's confidence: medium when machine-proposed and kept (``suggested-agreed``).

    Every other origin, and none (a human-originated verdict), is high.
    """
    return "medium" if origin == "suggested-agreed" else "high"


class RelationshipCandidateBase(BaseModel):
    """Shared fields of a novel-relationship candidate (the measured evidence)."""

    entity_a_id: uuid.UUID = Field(
        ..., description="Canonically the smaller of the two entity ids"
    )
    entity_b_id: uuid.UUID = Field(
        ..., description="Canonically the larger of the two entity ids"
    )
    channel: str = Field(
        default="title_description",
        max_length=30,
        description="Co-occurrence channel the pair was measured on",
    )
    shared_video_count: int = Field(
        ..., ge=5, description="Videos where both entities co-occur on the channel (s)"
    )
    lift: float | None = Field(
        default=None,
        ge=5.0,
        description=(
            "s*N/(A*B) — the title/description ranking key. None for a transcript-only "
            "parent (which ranks by support); for a dual-signal pair it holds the "
            "title/description lift. The lift↔signal coupling is enforced per-signal on "
            "the child (RelationshipCandidateSignal), not here."
        ),
    )
    entity_a_video_count: int = Field(
        ..., ge=0, description="A — entity_a's channel video count (provenance)"
    )
    entity_b_video_count: int = Field(
        ..., ge=0, description="B — entity_b's channel video count (provenance)"
    )
    channel_video_universe: int = Field(
        ..., ge=0, description="N — videos with >=1 channel mention at generation time"
    )
    both_typed_eligible: bool = Field(
        default=False,
        description="Both entities carry >=1 tie/attribute property (measured-precision population)",
    )
    kb_corroboration_count: int = Field(
        default=0,
        ge=0,
        description="Count of shared captured properties (excl. P5008/P1343)",
    )
    kb_corroboration_detail: dict[str, Any] = Field(
        default_factory=dict,
        description="Contributing shared property keys, for display",
    )
    provenance: dict[str, Any] = Field(
        default_factory=dict,
        description="channel, N, corpus_size, generator_version, generated_run_id",
    )

    @model_validator(mode="after")
    def _canonical_order(self) -> RelationshipCandidateBase:
        """Enforce the undirected-pair invariant (mirrors the DB CHECK constraints)."""
        if self.entity_a_id == self.entity_b_id:
            raise ValueError(
                "a relationship candidate cannot pair an entity with itself"
            )
        if self.entity_a_id >= self.entity_b_id:
            raise ValueError(
                "entity_a_id must be < entity_b_id (canonical order); "
                "order the pair before constructing the candidate"
            )
        return self


class RelationshipCandidateCreate(RelationshipCandidateBase):
    """What the generator upserts. Carries no verdict — the generator never judges."""


class RelationshipCandidateUpdate(BaseModel):
    """Refreshable metric fields updated in place on regeneration (never verdicts)."""

    shared_video_count: int | None = Field(default=None, ge=5)
    lift: float | None = Field(default=None, ge=5.0)
    entity_a_video_count: int | None = Field(default=None, ge=0)
    entity_b_video_count: int | None = Field(default=None, ge=0)
    channel_video_universe: int | None = Field(default=None, ge=0)
    both_typed_eligible: bool | None = None
    kb_corroboration_count: int | None = Field(default=None, ge=0)
    kb_corroboration_detail: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None


class RelationshipCandidateRead(RelationshipCandidateBase):
    """A persisted candidate row, including identity, verdict slot, and timestamps."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    review_status: str | None = None
    review_taxonomy_version: str | None = None
    review_pass_logged_rejections: bool | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    last_generated_at: datetime
    created_at: datetime
    updated_at: datetime


class CandidateSignal(str, Enum):
    """The co-occurrence channel a candidate's evidence came from (Feature 116).

    One pair can carry evidence from more than one signal; each signal's evidence is a
    separate child row (``relationship_candidate_signals``), so a third signal is additive —
    no migration. The values are the channel strings stored on
    ``relationship_candidates.channel`` and matched by the per-channel read funnel
    (``RelationshipCandidateRepository.list_ranked(signal=...)``).
    """

    TITLE_DESCRIPTION = "title_description"
    TRANSCRIPT = "transcript"


class RelationshipCandidateSignalBase(BaseModel):
    """One signal's evidence for a candidate pair (Option-C child, Feature 116).

    Per-signal because the two channels are not the same shape. The title/description signal
    ranks by ``lift``; the transcript signal ranks by ``support`` (close co-mention count) and
    carries no lift (``lift`` is NULL for transcript). ``support`` is the signal's native
    magnitude — a shared-video count for title/description, a 30s close-co-mention count for
    transcript. This model enforces the *structural* invariant (which fields each signal
    carries); the numeric qualifying floors (title/desc support ≥ 5 ∧ lift ≥ 5; the tuned
    transcript bar, FR-022) are DB CHECK constraints, not model validation, because the
    transcript floor is still being calibrated.
    """

    candidate_id: uuid.UUID = Field(
        ..., description="FK to the parent relationship_candidates row"
    )
    signal: CandidateSignal = Field(
        ..., description="Which channel this evidence came from"
    )
    support: int = Field(
        ...,
        ge=1,
        description="Native magnitude: shared videos (title/desc) or close-30s count (transcript)",
    )
    lift: float | None = Field(
        default=None,
        ge=5.0,
        description="title/description lift; NULL for transcript (it ranks by proximity, not lift)",
    )
    min_gap_seconds: float | None = Field(
        default=None,
        ge=0.0,
        description="Transcript only — the closest co-mention gap in seconds; NULL otherwise",
    )
    entity_a_video_count: int = Field(
        ..., ge=0, description="A — provenance for this signal's denominator"
    )
    entity_b_video_count: int = Field(
        ..., ge=0, description="B — provenance for this signal's denominator"
    )
    signal_universe: int = Field(
        ...,
        ge=0,
        description="N — videos with >=1 mention on this signal at generation time",
    )
    both_typed_eligible: bool = Field(
        default=False,
        description="Both entities carry >=1 tie/attribute property (measured-precision population)",
    )
    kb_corroboration_count: int = Field(
        default=0,
        ge=0,
        description="Count of shared captured properties (excl. P5008/P1343)",
    )
    kb_corroboration_detail: dict[str, Any] = Field(
        default_factory=dict,
        description="Contributing shared property keys, for display",
    )
    provenance: dict[str, Any] = Field(
        default_factory=dict,
        description="channel, N, generator_version, run id, outer window",
    )

    @model_validator(mode="after")
    def _lift_matches_signal(self) -> RelationshipCandidateSignalBase:
        """Encode the definitional per-signal shape: title/description has a lift, transcript
        does not (it ranks by proximity). Catches a generator that mixes the two channels'
        evidence — the structural analogue of the parent's canonical-order check."""
        if self.signal is CandidateSignal.TITLE_DESCRIPTION and self.lift is None:
            raise ValueError("a title_description signal must carry a lift (>= 5)")
        if self.signal is CandidateSignal.TRANSCRIPT and self.lift is not None:
            raise ValueError(
                "a transcript signal must not carry a lift (it ranks by proximity)"
            )
        return self


class RankedCandidate(BaseModel):
    """A per-signal view of a candidate for the ranked read funnel (Feature 116, T027).

    ``list_ranked(signal=...)`` returns these. Pair identity and verdict come from the PARENT,
    but every per-signal metric — ``lift``, ``shared_video_count`` (the child's ``support``),
    ``channel`` (the child's ``signal``), eligibility, corroboration, and the denominator ``N`` —
    is read from the queried signal's CHILD, never the parent's vestigial columns. This is what
    makes a dual-signal pair report the RIGHT numbers on each channel's head (the parent carries
    only one channel's values), and it lets Migration B drop the parent's per-signal columns
    without touching any reader. The attribute surface mirrors the parent fields the API already
    reads, so consumers are unchanged.
    """

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID
    entity_a_id: uuid.UUID
    entity_b_id: uuid.UUID
    channel: str  # the queried signal (child.signal)
    shared_video_count: int  # child.support
    lift: float | None  # child.lift (None for transcript)
    both_typed_eligible: bool
    kb_corroboration_count: int
    kb_corroboration_detail: dict[str, Any]
    channel_video_universe: int  # child.signal_universe
    review_status: str | None
    reviewed_at: datetime | None


class RelationshipCandidateSignalCreate(RelationshipCandidateSignalBase):
    """What the generator upserts for one (pair, signal)."""


class RelationshipCandidateSignalRead(RelationshipCandidateSignalBase):
    """A persisted signal-evidence row."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID


class PairVerdictCreate(BaseModel):
    """A verdict for the second home, ``pair_verdicts`` (Feature 124): a pair with no candidate."""

    entity_a_id: uuid.UUID = Field(
        ..., description="Canonically the smaller of the two entity ids"
    )
    entity_b_id: uuid.UUID = Field(
        ..., description="Canonically the larger of the two entity ids"
    )
    review_status: VerdictCategory
    review_taxonomy_version: str | None = Field(default=None, max_length=30)
    reviewed_by: str | None = Field(default=None, max_length=255)
    reviewed_at: AwareDatetime | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _canonical_order(self) -> PairVerdictCreate:
        """Enforce the undirected-pair invariant (mirrors the table's CHECK constraints)."""
        if self.entity_a_id == self.entity_b_id:
            raise ValueError("a pair verdict cannot pair an entity with itself")
        if self.entity_a_id >= self.entity_b_id:
            raise ValueError(
                "entity_a_id must be < entity_b_id (canonical order); "
                "order the pair before constructing the verdict"
            )
        return self


class PairVerdictRow(BaseModel):
    """One pair's verdict as the lookup rule reads it, from either home (Feature 124).

    ``home`` says where it is stored. ``shared_video_count`` and ``lift`` are the candidate's
    evidence and are ``None`` for a verdict in ``pair_verdicts``.
    """

    model_config = ConfigDict(frozen=True)

    entity_a_id: uuid.UUID
    entity_b_id: uuid.UUID
    review_status: VerdictCategory
    provenance: dict[str, Any]
    reviewed_by: str | None
    reviewed_at: datetime | None
    shared_video_count: int | None
    lift: float | None
    home: Literal["candidate", "pair"]


# Provenance keys a verdict owns, in either home. A candidate's provenance also carries its
# generation keys (``N``, ``channel``, ...), which a verdict write keeps and never compares.
VERDICT_PROVENANCE_KEYS: frozenset[str] = frozenset(
    {
        "verdict_source",
        "verdict_code",
        "source",
        "confidence",
        "origin",
        "reason",
        "resort",
        "repaired",
        "via",
        "direction",
    }
)
# When a verdict was written; replaced on every write and never compared.
VERDICT_TIMESTAMP_KEYS: frozenset[str] = frozenset({"imported_at", "migrated_at"})


class VerdictValues(BaseModel):
    """The verdict columns one write sets, in either home (Feature 124)."""

    model_config = ConfigDict(frozen=True)

    review_status: VerdictCategory
    review_taxonomy_version: str = Field(..., max_length=30)
    reviewed_by: str | None = Field(default=None, max_length=255)
    reviewed_at: AwareDatetime | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class StoredVerdict(BaseModel):
    """A pair's stored verdict columns in one home, as read for planning (Feature 124).

    ``review_status`` is ``None`` for an unreviewed candidate, and may hold a value outside the
    verdict set, which planning treats as a verdict to replace only if it came from the file.
    """

    model_config = ConfigDict(frozen=True)

    review_status: str | None
    review_taxonomy_version: str | None
    reviewed_by: str | None
    reviewed_at: datetime | None
    provenance: dict[str, Any]
