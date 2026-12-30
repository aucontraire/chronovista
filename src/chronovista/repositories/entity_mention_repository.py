"""
Entity mention repository for tracking named entity occurrences in transcripts.

Handles bulk insert, scoped deletion, aggregation queries, and counter updates
for the entity_mentions table.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, NamedTuple

from sqlalchemy import (
    ColumnElement,
    ColumnExpressionArgument,
    CompoundSelect,
    Integer,
    ScalarSelect,
    Select,
    String,
    Subquery,
    Uuid,
    and_,
    any_,
    bindparam,
    case,
    cast,
    delete,
    distinct,
    exists,
    func,
    literal,
    null,
    or_,
    select,
    text,
    tuple_,
    type_coerce,
    union,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from uuid_utils import uuid7

from chronovista.db.models import (
    CanonicalTag as CanonicalTagDB,
)
from chronovista.db.models import (
    Channel,
)
from chronovista.db.models import (
    EntityAlias as EntityAliasDB,
)
from chronovista.db.models import (
    EntityMention as EntityMentionDB,
)
from chronovista.db.models import (
    EntityVideoExclusion as EntityVideoExclusionDB,
)
from chronovista.db.models import (
    NamedEntity as NamedEntityDB,
)
from chronovista.db.models import (
    TagAlias as TagAliasDB,
)
from chronovista.db.models import (
    TranscriptSegment as TranscriptSegmentDB,
)
from chronovista.db.models import (
    Video as VideoDB,
)
from chronovista.db.models import (
    VideoTag as VideoTagDB,
)
from chronovista.db.transcript_rules import effective_text_sql, language_code_matches
from chronovista.exceptions import APIValidationError, ConflictError, NotFoundError
from chronovista.models.connection_evidence import (
    DetectionMethod,
    MentionRef,
    NonTranscriptBasis,
    PassageSegment,
)
from chronovista.models.entity_association import (
    AssociationCount,
    AssociationSourceBreakdown,
    ChannelEntityRankingRow,
)
from chronovista.models.entity_mention import EntityMentionCreate
from chronovista.models.entity_operation_log import MentionSnapshot
from chronovista.models.enums import (
    ALIAS_LINKABLE_DETECTION_METHODS,
    NAME_EXEMPT_DETECTION_METHODS,
    SCAN_DETECTION_METHODS,
    AvailabilityStatus,
    EvidenceScope,
    GapKind,
    MentionSource,
    admitted_gap_kind_values,
)
from chronovista.repositories.base import BaseSQLAlchemyRepository
from chronovista.repositories.canonical_tag_repository import alias_on_live_tag
from chronovista.services.tag_normalization import TagNormalizationService
from chronovista.utils.text import INVISIBLE_CPS, WHITESPACE_CPS

# The mention sources that count as "spoken/vouched" evidence under
# EvidenceScope.TRANSCRIPT (Feature 062 entity intersection). Manual assertions
# are the highest-trust evidence and are deliberately retained here — before
# Feature 066 US4 they carried a false ``transcript`` source and so were
# included by value; after the reclassification they carry ``manual`` and must
# be included explicitly, or the intersection would silently shed them.
_TRANSCRIPT_SCOPE_SOURCES = (
    MentionSource.TRANSCRIPT.value,
    MentionSource.MANUAL.value,
)

# asyncpg refuses a statement with more bound values than this (the wire
# protocol's parameter count is 16-bit).
_MAX_BIND_PARAMS = 32767


# The counting fold's constants, inlined as SQL text rather than bound values (bound
# values would add to every statement's parameter count). Text, not ``literal_column``:
# a literal column belongs to no table, and SQLAlchemy then cannot infer the left side
# of a join whose ON clause compares a folded column.
_FOLD_INVISIBLES = text(" || ".join(f"chr({c})" for c in sorted(INVISIBLE_CPS)))
_FOLD_WHITESPACE_RUN = text(
    "'[" + "".join(f"\\u{c:04x}" for c in sorted(WHITESPACE_CPS)) + "]+'"
)


def _folded(col: ColumnExpressionArgument[str]) -> ColumnElement[str]:
    """Fold a name column to the form visible-name matching compares.

    The ONE fold shared by every visible-name membership site (video panel, entity video
    list, the Feature 066 shared resolver, provenance filter) and by the stored-counter
    recompute, so they cannot drift apart (FR-011, single definition). It drops invisible
    characters, collapses every run of whitespace to one space, then takes
    ``lower(unaccent(...))``.

    This is how mention **detection** reads a name (``_fold_diacritics``): it drops the same
    invisibles and collapses the same whitespace (both sets live in ``utils.text``), and
    ``unaccent`` folds the same Latin diacritics and apostrophe look-alikes. So a mention
    detection accepted is not then hidden by membership, for example a name a description
    wrapped across a line break (C1, #437). It deliberately does NOT match the stored
    ``*_normalized`` columns, which retain Tier-2 marks (tilde, cedilla) — those are for tag
    identity, not membership, and are out of scope.

    Applying it is safe even though ``unaccent`` folds slightly more aggressively than
    detection (e.g. ``ø→o``): membership is always evaluated per entity
    (``entity_id = mention.entity_id``), so a wider fold can only ever match a mention to its
    own entity — never introduce a cross-entity association (data-model INV-2). It is applied
    to both sides of every comparison, so strengthening it can only make more strings equal:
    nothing that counted stops counting (C2). Requires the ``unaccent`` extension (enabled by
    migration).
    """
    return func.lower(
        func.unaccent(
            func.regexp_replace(
                func.translate(col, _FOLD_INVISIBLES, text("''")),
                _FOLD_WHITESPACE_RUN,
                text("' '"),
                text("'g'"),
            )
        )
    )


def _visible_names_subquery(
    entity_ids: list[uuid.UUID] | Select[tuple[uuid.UUID]] | None,
) -> Subquery:
    """The folded "visible names" (canonical name + non-ASR aliases) for the
    visible-name mention rule (#89).

    The ONE definition shared by every mention-qualification site —
    :meth:`EntityMentionRepository._mention_assoc_stmt`,
    :meth:`EntityMentionRepository.get_entity_video_list`, and
    :meth:`EntityMentionRepository.get_page_entity_matches` — so a mention that
    counts on one surface counts on all of them (the #262 class of bug: a surface
    counting raw ``entity_mentions`` instead of visible-name-matched ones).

    ``entity_ids=None`` covers ALL entities (the video-set-anchored co-occurrence
    shape); a list, or a non-correlated SELECT of entity ids, bounds it. Bound it
    whenever possible: Postgres cannot push a join condition into a ``UNION``, so an
    unbounded set is folded and hashed in full on every execution. Exposes ``entity_id`` and ``name_lower``; a
    single-entity caller may ignore the ``entity_id`` column.
    """
    canonical = select(
        NamedEntityDB.id.label("entity_id"),
        _folded(NamedEntityDB.canonical_name).label("name_lower"),
    )
    alias = select(
        EntityAliasDB.entity_id.label("entity_id"),
        _folded(EntityAliasDB.alias_name).label("name_lower"),
    )
    if entity_ids is not None:
        canonical = canonical.where(NamedEntityDB.id.in_(entity_ids))
        alias = alias.where(EntityAliasDB.entity_id.in_(entity_ids))
    return union(canonical, alias).subquery()


def _gap_ok(mention: type[EntityMentionDB]) -> ColumnElement[bool]:
    """A mention was spoken fluently, or every kind of stumble in it is admitted.

    The admitted kinds (``GapKind``) are bound when the statement executes, not when it
    is built, because some statements using this rule are built once at import.
    """
    admitted = bindparam(
        "admitted_gap_kinds",
        callable_=admitted_gap_kind_values,
        type_=ARRAY(String(12)),
        unique=True,
    )
    return or_(mention.gap_kinds.is_(None), mention.gap_kinds.contained_by(admitted))


def _stumble_kept_by_canonical_name(
    entity_id: uuid.UUID, alias_name: str
) -> ColumnElement[bool]:
    """A stumble that removing the alias ``alias_name`` must leave alone.

    A stumble over the canonical name (Feature 122) is linked to the self-alias, whose
    text is the canonical name, but its own text has the interruption in it, so no
    text comparison protects it. Removing the self-alias leaves the canonical name,
    which still produces the stumble.
    """
    removing_the_self_alias = (
        select(NamedEntityDB.id)
        .where(
            NamedEntityDB.id == entity_id,
            _folded(NamedEntityDB.canonical_name) == _folded(literal(alias_name)),
        )
        .exists()
    )
    return and_(EntityMentionDB.gap_kinds.is_not(None), removing_the_self_alias)


def _mention_qualifies_as_association(
    visible_names: Subquery, mention: type[EntityMentionDB] = EntityMentionDB
) -> ColumnElement[bool]:
    """Predicate: a mention row counts as a real entity->video association.

    The ONE committed qualification rule, shared by every association surface so a
    mention that counts on one counts on all of them (#262). A row qualifies when
    its stumble kinds, if any, are all admitted (:func:`_gap_ok`, Feature 122) and:

    - its text folds to one of the entity's **visible names** (the name arm —
      canonical name or a non-ASR alias), OR
    - its ``detection_method`` is **name-exempt** (``manual`` — hand-asserted, no
      text anchor; ``asr_match`` — a recovered ASR-error form whose text is a
      garble by construction but whose provenance vouches for it). See
      ``NAME_EXEMPT_DETECTION_METHODS``, OR
    - it is a **stumble** (``gap_kinds`` set): its text has the interruption in it,
      but the matcher found a name or an error form across it.

    This separates **qualification** ("is this mention real?") from **display**
    ("is its text a name?"): a name-exempt row qualifies here but still DISPLAYS
    its entity's canonical name, with the stored ``mention_text`` available as
    detail. Callers LEFT OUTER JOIN ``visible_names`` (on entity_id + folded text)
    so the name arm can be evaluated; name-exempt rows pass via the method arm even
    with no join match. ``mention`` is the (possibly aliased) mention entity the
    predicate is evaluated for; a self-join passes each alias in turn.
    """
    return and_(
        _gap_ok(mention),
        or_(
            _folded(mention.mention_text) == visible_names.c.name_lower,
            mention.detection_method.in_(NAME_EXEMPT_DETECTION_METHODS),
            mention.gap_kinds.is_not(None),
        ),
    )


def _mention_counts_toward_totals(
    visible_names: Subquery, mention: type[EntityMentionDB] = EntityMentionDB
) -> ColumnElement[bool]:
    """Predicate: a mention counts toward the stored ``mention_count`` / ``video_count``.

    The one stored-counter rule: its stumble kinds, if any, are all admitted
    (:func:`_gap_ok`), and its text folds to one of the entity's visible names, or it
    is a recovered ``asr_match`` (the garble, admitted by provenance, FR-014), or it is
    a stumble (Feature 122). Unlike :func:`_mention_qualifies_as_association` it does
    NOT exempt ``manual``: a hand-linked row counts only when its text is a visible
    name, so a manual-only entity keeps ``mention_count == 0`` on the per-video
    surfaces that read it. Callers LEFT OUTER JOIN ``visible_names`` on entity_id +
    folded text, or evaluate it inside an EXISTS bounded to the mention's entity
    (:data:`_MENTION_SPAN_COLUMNS`).
    """
    return and_(
        _gap_ok(mention),
        or_(
            _folded(mention.mention_text) == visible_names.c.name_lower,
            mention.detection_method == "asr_match",
            mention.gap_kinds.is_not(None),
        ),
    )


def positioned_transcript_mention_qualifies(
    mention: type[EntityMentionDB], visible_names: Subquery
) -> ColumnElement[bool]:
    """Predicate: a mention counts as positioned transcript evidence for a pair.

    The ONE rule shared by the evidence panel (:meth:`EntityMentionRepository.pair_qualifying_mentions`)
    and the proximity record computation (``entity_pair_proximity_repository._instance_select``),
    so the passages a reviewer opens and the co-mentions proximity counts are drawn from the same
    mentions (Feature 117, FR-001..FR-003). A mention qualifies when it is:

    - transcript-sourced and anchored to a segment (positioned), and
    - not a ``manual`` assertion (manual is name-exempt for association, but has no position), and
    - real by the association rule (:func:`_mention_qualifies_as_association`): its folded text is
      one of the entity's visible names, or its detection method is name-exempt (``asr_match``), or
      it is a stumble (``gap_kinds`` set), and any stumble kinds it has are all admitted
      (Feature 122).

    The caller owns the rest of the join: ``visible_names`` must be LEFT OUTER JOINed **for this
    alias** (``entity_id = mention.entity_id`` and the folded text equal), the segment join must
    match on id AND language, and manual (entity, video) exclusions are the caller's anti-join.
    A self-join applies this once per endpoint, with its own visible-names join each.

    Window semantics (contract C3) are not part of qualification: two qualifying mentions
    co-occur within a window ``w`` when they are in the same video and language and
    ``abs(start(A) - start(B)) <= w``, start-anchored (a cross-segment mention is positioned by its
    start segment), inclusive.
    """
    return and_(
        mention.mention_source == "transcript",
        mention.segment_id.is_not(None),
        mention.detection_method != "manual",
        _mention_qualifies_as_association(visible_names, mention),
    )


class _EvMention(NamedTuple):
    """A located transcript mention for the evidence panel (typed row — no ``Any`` in signatures)."""

    entity_id: uuid.UUID
    video_id: str
    language_code: str
    segment_id: int
    end_segment_id: int | None
    mention_text: str
    match_start: int | None
    match_end: int | None
    detection_method: DetectionMethod
    sequence_number: int
    start_time: float


def positioned_transcript_mention() -> ColumnElement[bool]:
    """A transcript mention with a position: transcript-sourced, segment-linked, with a language.

    Positioned, not qualifying (a superset of the shared evidence rule). The scopes an entity's
    proximity evidence can come from, for the pair (:func:`co_positioned_scopes`) and per entity
    (``entity_pair_proximity_repository``), are both built on this one predicate (Feature 123).
    """
    return and_(
        EntityMentionDB.mention_source == "transcript",
        EntityMentionDB.segment_id.is_not(None),
        EntityMentionDB.language_code.is_not(None),
    )


def co_positioned_scopes(
    entity_a: uuid.UUID, entity_b: uuid.UUID
) -> CompoundSelect[tuple[str, str]]:
    """``(video_id, language_code)`` where BOTH entities have positioned transcript mentions.

    Positioned, not qualifying: a superset, cheap to compute from the mention indexes. Feature 118
    uses it to bound reads before the shared rule runs, and as the "both mentioned here" half of
    the transcripts a pair's evidence depends on.
    """

    def positioned(entity_id: uuid.UUID) -> Select[Any]:
        return select(EntityMentionDB.video_id, EntityMentionDB.language_code).where(
            EntityMentionDB.entity_id == entity_id, positioned_transcript_mention()
        )

    return positioned(entity_a).intersect(positioned(entity_b))


def _effective_segment_text(segment: type[TranscriptSegmentDB]) -> ColumnElement[str]:
    """A segment's effective text, by the one rule (register M4).

    The text the evidence passages and the mention readers use (Feature 118, research
    D4). Delegates to :func:`chronovista.db.transcript_rules.effective_text_sql`.
    """
    return effective_text_sql(
        segment.text, segment.corrected_text, segment.has_correction
    )


class PassageText(NamedTuple):
    """A Feature 118 passage moment's rendered parts, oriented to the canonical (lo, hi) pair."""

    mention_lo: MentionRef
    mention_hi: MentionRef
    segments: list[PassageSegment]


def _counts() -> ColumnElement[bool]:
    """Whether the selected mention counts toward the stored totals."""
    names = _visible_names_subquery(None)
    return exists(
        select(literal(1))
        .select_from(names)
        .where(
            names.c.entity_id == EntityMentionDB.entity_id,
            # Every entity has its canonical name here, so the rule's other arms hold too.
            _mention_counts_toward_totals(names),
        )
    )


def _counts_column() -> ColumnElement[bool]:
    """Whether the selected mention counts toward the stored totals, as a column."""
    return _counts().label("counts")


# The columns a MentionSpan is built from, in its field order.
_MENTION_SPAN_COLUMNS = (
    EntityMentionDB.id,
    EntityMentionDB.entity_id,
    EntityMentionDB.video_id,
    EntityMentionDB.language_code,
    EntityMentionDB.segment_id,
    EntityMentionDB.end_segment_id,
    EntityMentionDB.match_start,
    EntityMentionDB.match_end,
    EntityMentionDB.mention_text,
    EntityMentionDB.detection_method,
    _counts_column(),
    EntityMentionDB.alias_id,
    EntityMentionDB.gap_kinds,
)


def _transcript_of(mention: Any) -> tuple[ColumnElement[str], ColumnElement[str]]:
    """A mention row's transcript, as labelled columns for a candidate query."""
    return (
        mention.video_id.label("video_id"),
        mention.language_code.label("language_code"),
    )


class MentionMove(NamedTuple):
    """New offsets for one mention (#426); a start that did not change is not rewritten."""

    id: uuid.UUID
    match_start: int
    match_end: int
    start_changed: bool


class MentionRelabel(NamedTuple):
    """What a mention reads as after an edit re-pointed it (#426)."""

    id: uuid.UUID
    mention_text: str
    detection_method: str
    alias_id: uuid.UUID | None
    gap_kinds: list[GapKind] | None
    """How it was spoken (Feature 122); ``None`` writes a fluent mention. Required, so a
    caller that forgets it cannot turn a stumble into a fluent row."""


def _stored_gap_kinds(kinds: Sequence[GapKind | str] | None) -> list[str] | None:
    """Stumble kinds as the column stores them (enum values), or None."""
    return None if kinds is None else [GapKind(kind).value for kind in kinds]


class MentionSpan(NamedTuple):
    """A positioned transcript mention's identity and offsets (#426)."""

    id: uuid.UUID
    entity_id: uuid.UUID
    video_id: str
    language_code: str
    segment_id: int
    end_segment_id: int | None
    match_start: int
    match_end: int
    mention_text: str
    detection_method: str
    counts: bool
    alias_id: uuid.UUID | None = None
    gap_kinds: list[str] | None = None

    def survivor_rank(self) -> tuple[int, int, int, str]:
        """Order for which of two mentions of one occurrence is kept (#426).

        A mention that counts toward the entity's totals first, so keeping one row
        never loses a counted occurrence (a stumble of a kind that is not admitted is
        longer than the clean name inside it but does not count). Then the longer
        name (a full name over a fragment, a split name over an alias inside it), then
        a correction over a scan match (a person tagged it), then the oldest row (ids
        are UUIDv7, so their text sorts by creation). Lowest first. Used by the
        correction rebase and the repair, so both keep the same row.
        """
        scan_owned = self.detection_method in SCAN_DETECTION_METHODS
        return (
            0 if self.counts else 1,
            -len(self.mention_text),
            1 if scan_owned else 0,
            str(self.id),
        )

    def part_in(self, segment_id: int, text_length: int) -> tuple[int, int]:
        """The ``[start, end)`` of ``segment_id``'s text this mention covers: all of a
        single-segment mention, the tail from ``match_start`` of its start segment, or
        the head up to ``match_end`` of its end segment."""
        if self.end_segment_id is None:
            return self.match_start, self.match_end
        if self.segment_id == segment_id:
            return self.match_start, text_length
        return 0, self.match_end


def _available_video_id_subquery() -> Select[Any]:
    """The ONE definition of "available" for association surfaces (Feature 080).

    Returns ``SELECT video_id FROM videos WHERE availability_status = 'available'``
    — the single availability predicate shared by ``get_association_counts`` and
    the co-occurrence ranking. Availability is an explicit dimension of the
    association definition (FR-006), gated by ``include_unavailable``: callers
    restrict association ``video_id``\\ s to this set unless the caller asked for
    unavailable videos. The ``/videos`` list applies the same predicate when it
    joins the association set to ``videos`` (``list_videos_filtered``), so every
    surface agrees on what "available" means without a second copy of the rule.
    """
    return select(VideoDB.video_id).where(
        VideoDB.availability_status == AvailabilityStatus.AVAILABLE
    )


def _entity_counter_recount(entity_ids: list[uuid.UUID] | None) -> Subquery:
    """Each entity's stored-counter values recomputed from its mentions.

    The one place the stored ``mention_count`` / ``video_count`` rule is built, used
    by :meth:`EntityMentionRepository.update_entity_counters` to write it and by the
    invariant audit (register C3) to compare it. ``None`` covers every entity.
    """
    # Visible names (canonical + non-ASR aliases) from the ONE shared builder,
    # so the stored counters are recomputed under the exact rule the counts,
    # the filter, and the page matches use (the #262 single-definition rule).
    visible_names = _visible_names_subquery(entity_ids)

    # The stored totals count DETECTED mentions, not associations, by
    # _mention_counts_toward_totals. LEFT OUTER JOIN so a row whose text matches no
    # visible name (a recovered garble, a stumble) can still count by another arm.
    stmt = (
        select(
            EntityMentionDB.entity_id,
            func.count(distinct(EntityMentionDB.id)).label("mention_count"),
            func.count(distinct(EntityMentionDB.video_id)).label("video_count"),
        )
        .outerjoin(
            visible_names,
            and_(
                EntityMentionDB.entity_id == visible_names.c.entity_id,
                _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
            ),
        )
        .where(_mention_counts_toward_totals(visible_names))
        .group_by(EntityMentionDB.entity_id)
    )
    if entity_ids is not None:
        stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
    return stmt.subquery()


class EntityMentionRepository(
    BaseSQLAlchemyRepository[
        EntityMentionDB,
        EntityMentionCreate,
        dict[str, Any],
        uuid.UUID,
    ]
):
    """Repository for entity mention CRUD and aggregation operations."""

    def __init__(self) -> None:
        """Initialize repository with EntityMention model."""
        super().__init__(EntityMentionDB)

    async def get(self, session: AsyncSession, id: uuid.UUID) -> EntityMentionDB | None:
        """Get entity mention by UUID primary key.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        id : uuid.UUID
            The entity mention UUID.

        Returns
        -------
        Optional[EntityMentionDB]
            The entity mention or None if not found.
        """
        result = await session.execute(
            select(EntityMentionDB).where(EntityMentionDB.id == id)
        )
        return result.scalar_one_or_none()

    async def exists(self, session: AsyncSession, id: uuid.UUID) -> bool:
        """Check if entity mention exists by UUID primary key.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        id : uuid.UUID
            The entity mention UUID.

        Returns
        -------
        bool
            True if the mention exists.
        """
        result = await session.execute(
            select(EntityMentionDB.id).where(EntityMentionDB.id == id)
        )
        return result.first() is not None

    async def bulk_create_with_conflict_skip(
        self,
        session: AsyncSession,
        mentions: list[EntityMentionCreate],
    ) -> int:
        """Bulk insert entity mentions, skipping duplicates on conflict.

        Uses INSERT ... ON CONFLICT DO NOTHING for efficient bulk insertion
        with automatic deduplication.  Conflicts are detected by the applicable
        partial unique indexes: ``uq_entity_mentions_transcript`` for
        segment-bound mentions and ``uq_entity_mentions_manual`` for manual
        mentions.

        Rows are sent in chunks that stay under the database driver's cap on
        bound values per statement (#473), all in the caller's transaction, so
        the batch is still atomic.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        mentions : list[EntityMentionCreate]
            List of entity mentions to insert.

        Returns
        -------
        int
            Count of actually inserted rows (excludes skipped duplicates).
        """
        if not mentions:
            return 0

        values = [m.model_dump() for m in mentions]
        # Convert enum fields to their string values
        for v in values:
            if hasattr(v["detection_method"], "value"):
                v["detection_method"] = v["detection_method"].value
            if hasattr(v.get("mention_source"), "value"):
                v["mention_source"] = v["mention_source"].value
            v["gap_kinds"] = _stored_gap_kinds(v.get("gap_kinds"))

        # A row binds its own values plus one per Python-side column default (the
        # generated id), so a new column or default cannot bring the limit back.
        per_row = len(
            set(values[0])
            | {
                c.key
                for c in EntityMentionDB.__table__.columns
                if c.default is not None
            }
        )
        rows_per_statement = _MAX_BIND_PARAMS // per_row
        inserted = 0
        for start in range(0, len(values), rows_per_statement):
            chunk = values[start : start + rows_per_statement]
            stmt = insert(EntityMentionDB).values(chunk).on_conflict_do_nothing()
            result = await session.execute(stmt)
            inserted += int(result.rowcount)
        return inserted

    async def delete_by_scope(
        self,
        session: AsyncSession,
        entity_ids: list[uuid.UUID] | None = None,
        video_ids: list[str] | None = None,
        language_code: str | None = None,
        detection_method: str = "rule_match",
        mention_source: str | None = None,
    ) -> int:
        """Delete mentions matching the given scope filters.

        Used by --full rescan to clear existing mentions before re-detection.
        The optional ``mention_source`` parameter enables FR-010 source-scoped
        deletion: ``--sources title --full`` deletes only title-sourced mentions
        without touching transcript or description mentions.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_ids : list[uuid.UUID] | None
            Filter by specific entity IDs.
        video_ids : list[str] | None
            Filter by specific video IDs.
        language_code : str | None
            Filter by language code.
        detection_method : str
            Filter by detection method (default: "rule_match").
        mention_source : str | None
            When provided, restrict deletion to mentions with this
            ``mention_source`` value (e.g. ``"title"``, ``"description"``,
            ``"transcript"``).  When ``None`` (default), no source filter is
            applied and all sources matching the other criteria are deleted.

        Returns
        -------
        int
            Count of deleted rows.
        """
        stmt = delete(EntityMentionDB).where(
            EntityMentionDB.detection_method == detection_method
        )

        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        if video_ids is not None:
            stmt = stmt.where(EntityMentionDB.video_id.in_(video_ids))
        if language_code is not None:
            stmt = stmt.where(
                language_code_matches(EntityMentionDB.language_code, language_code)
            )
        if mention_source is not None:
            stmt = stmt.where(EntityMentionDB.mention_source == mention_source)

        result = await session.execute(stmt)
        return int(result.rowcount)

    async def entities_with_transcript_mentions_in_segments(
        self,
        session: AsyncSession,
        *,
        segment_ids: list[int],
        entity_ids: list[uuid.UUID] | None = None,
    ) -> list[uuid.UUID]:
        """Return entity ids with a ``rule_match``/``transcript`` mention in the
        given segments.

        Used by the resumable ``--full`` rescan (#291): before a batch deletes its
        segments' machine-detected mentions, the caller collects the entities
        whose counts that delete will change, so their counters can be recomputed
        in the same per-batch commit (keeping counters consistent with committed
        mentions even for an entity that matches nothing new in the batch).

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        segment_ids : list[int]
            Transcript segment ids to look within. An empty list returns ``[]``.
        entity_ids : list[uuid.UUID] | None, optional
            Restrict to these entities. ``None`` (default) applies no entity
            restriction; an empty list matches no entities.

        Returns
        -------
        list[uuid.UUID]
            Distinct entity ids with a matching mention.
        """
        if not segment_ids:
            return []
        stmt = select(distinct(EntityMentionDB.entity_id)).where(
            EntityMentionDB.segment_id.in_(segment_ids),
            # Must match what the --full delete removes (SCAN_DETECTION_METHODS):
            # an entity whose only batch mentions are asr_match still has rows
            # deleted, so its counters must be recomputed or they go stale.
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            EntityMentionDB.mention_source == "transcript",
        )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        return list((await session.execute(stmt)).scalars().all())

    async def entity_ids_with_mentions_on_transcript(
        self, session: AsyncSession, video_id: str, language_code: str
    ) -> list[uuid.UUID]:
        """Entities with any mention that starts or ends on one of a transcript's segments.

        A re-download deletes the transcript's segments, and the foreign keys cascade
        every such mention away, whatever its detection method or source. The caller
        collects these entities before that delete and recounts them after it
        (register C3, T3; Feature 121, FR-007). The ``end_segment_id`` arm mirrors that
        cascade too, for a row that ends here but starts elsewhere, which only a row
        breaking M9 can do.
        """
        segments = select(TranscriptSegmentDB.id).where(
            TranscriptSegmentDB.video_id == video_id,
            TranscriptSegmentDB.language_code == language_code,
        )
        stmt = select(distinct(EntityMentionDB.entity_id)).where(
            or_(
                EntityMentionDB.segment_id.in_(segments),
                EntityMentionDB.end_segment_id.in_(segments),
            )
        )
        return list((await session.execute(stmt)).scalars().all())

    async def delete_transcript_mentions_by_segments(
        self,
        session: AsyncSession,
        *,
        segment_ids: list[int],
        entity_ids: list[uuid.UUID] | None = None,
    ) -> int:
        """Delete the rule-scan's own transcript mentions for the given segments.

        The per-batch, segment-scoped counterpart of ``delete_by_scope`` used by
        the resumable ``--full`` rescan (#291): deleting only the current batch's
        segments' rule-scan mentions (``SCAN_DETECTION_METHODS`` = ``rule_match`` +
        ``asr_match``, the methods the scan re-derives) and re-inserting them in
        the same commit closes the "deleted but not re-detected" window. Manual and
        correction-derived mentions (and other detection methods / sources) are
        never touched, so a rescan never clobbers human corrections.

        **Cross-segment (Feature 081):** only NON-spanning mentions
        (``end_segment_id IS NULL``) are deleted here. A spanning mention is
        anchored at its first segment but derived from adjacent segments that may
        fall in a different per-``id`` batch, so the per-segment batch delete would
        drop it without re-detecting it. Spanning mentions are owned by the
        per-transcript cross-segment pass, which deletes and re-inserts them under
        its own transcript-scoped unit.

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        segment_ids : list[int]
            Transcript segment ids whose mentions to delete. Empty ``→`` no-op.
        entity_ids : list[uuid.UUID] | None, optional
            Restrict the delete to these entities. ``None`` (default) applies no
            entity restriction; an empty list deletes nothing.

        Returns
        -------
        int
            Number of mention rows deleted.
        """
        if not segment_ids:
            return 0
        stmt = delete(EntityMentionDB).where(
            EntityMentionDB.segment_id.in_(segment_ids),
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            EntityMentionDB.mention_source == "transcript",
            # Spanning mentions are owned by the per-transcript cross-segment pass.
            EntityMentionDB.end_segment_id.is_(None),
        )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        result = await session.execute(stmt)
        return int(result.rowcount)

    async def delete_spanning_mentions_by_segments(
        self,
        session: AsyncSession,
        *,
        segment_ids: list[int],
        entity_ids: list[uuid.UUID] | None = None,
    ) -> int:
        """Delete the rule-scan's SPANNING transcript mentions for these segments.

        The cross-segment counterpart of ``delete_transcript_mentions_by_segments``
        (Feature 081): the per-transcript cross-segment pass owns spanning mentions
        (``end_segment_id IS NOT NULL``), deleting and re-inserting them under a
        transcript-scoped ``--full`` unit so a span anchored in one per-``id`` batch
        but derived from adjacent segments is never dropped without being
        re-detected. A spanning mention's anchor ``segment_id`` is always one of the
        transcript's segments, so scoping by ``segment_id`` covers it.

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        segment_ids : list[int]
            The transcript's segment ids. Empty ``→`` no-op.
        entity_ids : list[uuid.UUID] | None, optional
            Restrict the delete to these entities. ``None`` applies no restriction;
            an empty list deletes nothing.

        Returns
        -------
        int
            Number of spanning mention rows deleted.
        """
        if not segment_ids:
            return 0
        stmt = delete(EntityMentionDB).where(
            EntityMentionDB.segment_id.in_(segment_ids),
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            EntityMentionDB.mention_source == "transcript",
            EntityMentionDB.end_segment_id.is_not(None),
        )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        result = await session.execute(stmt)
        return int(result.rowcount)

    async def delete_in_segment_mentions_at(
        self,
        session: AsyncSession,
        *,
        targets: list[tuple[int, uuid.UUID, int, int]],
    ) -> int:
        """Delete specific in-segment transcript mentions by exact coordinates.

        Feature 111 US4 (FR-005/FR-006, single longest-match-wins pool). The
        per-transcript cross-segment pass unifies spanning and in-segment matches
        into one longest-match-wins pool. When a surviving spanning match
        suppresses an overlapping in-segment match, the in-segment row was already
        written by the per-segment pass in its own pool; this deletes exactly those
        suppressed rows, identified by their ``(segment_id, entity_id, match_start,
        match_end)`` coordinates.

        Only machine-detected (``rule_match``/``asr_match``) in-segment
        (``end_segment_id IS NULL``) transcript mentions are eligible, so a manual
        or correction-derived mention that happens to share coordinates is never
        removed.

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        targets : list[tuple[int, uuid.UUID, int, int]]
            ``(segment_id, entity_id, match_start, match_end)`` tuples naming the
            exact in-segment rows to delete. An empty list is a no-op.

        Returns
        -------
        int
            Number of mention rows deleted.
        """
        if not targets:
            return 0
        stmt = delete(EntityMentionDB).where(
            tuple_(
                EntityMentionDB.segment_id,
                EntityMentionDB.entity_id,
                EntityMentionDB.match_start,
                EntityMentionDB.match_end,
            ).in_(targets),
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            EntityMentionDB.mention_source == "transcript",
            EntityMentionDB.end_segment_id.is_(None),
        )
        result = await session.execute(stmt)
        return int(result.rowcount)

    async def transcript_mention_spans(
        self,
        session: AsyncSession,
        *,
        segment_ids: Sequence[int] = (),
        transcript: tuple[str, str] | None = None,
        entity_ids: Sequence[uuid.UUID] | None = None,
        exclude_methods: Sequence[str] = (),
    ) -> list[MentionSpan]:
        """Positioned transcript mentions that start or end in these segments (#426).

        A cross-segment mention is returned for both its start and its end segment,
        since an edit of either moves its offsets. ``exclude_methods`` leaves out
        detection methods the caller is about to re-derive (a full rescan's own).

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        segment_ids : Sequence[int], optional
            Segments to read.
        transcript : tuple[str, str] | None, optional
            ``(video_id, language_code)``: every mention in one transcript instead of
            ``segment_ids``. Uses the (video, language) index, which stays fast for a
            long transcript where a list of all its segment ids would not.
        entity_ids : Sequence[uuid.UUID] | None, optional
            Restrict to these entities; ``None`` applies no restriction.
        exclude_methods : Sequence[str], optional
            Detection methods to leave out.

        Returns
        -------
        list[MentionSpan]
            One per mention, unordered.
        """
        if transcript is None and not segment_ids:
            return []
        stmt = select(*_MENTION_SPAN_COLUMNS).where(
            EntityMentionDB.mention_source == "transcript",
            EntityMentionDB.match_start.is_not(None),
            EntityMentionDB.match_end.is_not(None),
        )
        if transcript is not None:
            stmt = stmt.where(
                EntityMentionDB.video_id == transcript[0],
                EntityMentionDB.language_code == transcript[1],
                EntityMentionDB.segment_id.is_not(None),
            )
        else:
            ids = list(segment_ids)
            stmt = stmt.where(
                or_(
                    EntityMentionDB.segment_id.in_(ids),
                    EntityMentionDB.end_segment_id.in_(ids),
                )
            )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(list(entity_ids)))
        if exclude_methods:
            stmt = stmt.where(
                EntityMentionDB.detection_method.not_in(list(exclude_methods))
            )
        return [MentionSpan(*row) for row in (await session.execute(stmt)).all()]

    async def counted_mention_segments(
        self, session: AsyncSession
    ) -> set[tuple[uuid.UUID, int]]:
        """Every ``(entity_id, segment_id)`` a counted transcript mention covers.

        A mention covers its start segment and, when split, its end segment. A
        snapshot of this before a change to mention data, compared with one after,
        shows where an entity stopped being counted: removing a duplicate leaves the
        pair in place, removing the only counted row of a spot takes it out. Counted
        means :func:`_mention_counts_toward_totals`.
        """
        names = _visible_names_subquery(None)
        counted = and_(
            EntityMentionDB.mention_source == "transcript",
            _mention_counts_toward_totals(names),
        )
        joined = and_(
            names.c.entity_id == EntityMentionDB.entity_id,
            _folded(EntityMentionDB.mention_text) == names.c.name_lower,
        )
        starts = (
            select(EntityMentionDB.entity_id, EntityMentionDB.segment_id)
            .outerjoin(names, joined)
            .where(counted, EntityMentionDB.segment_id.is_not(None))
        )
        ends = (
            select(EntityMentionDB.entity_id, EntityMentionDB.end_segment_id)
            .outerjoin(names, joined)
            .where(counted, EntityMentionDB.end_segment_id.is_not(None))
        )
        rows = await session.execute(union(starts, ends))
        return {(row[0], int(row[1])) for row in rows.all()}

    async def transcript_associations(
        self, session: AsyncSession
    ) -> set[tuple[uuid.UUID, str]]:
        """Every ``(entity_id, video_id)`` a qualifying transcript mention links.

        Qualifying means :func:`_mention_qualifies_as_association`, the rule every
        association surface uses.
        """
        names = _visible_names_subquery(None)
        rows = await session.execute(
            select(EntityMentionDB.entity_id, EntityMentionDB.video_id)
            .distinct()
            .outerjoin(
                names,
                and_(
                    names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == names.c.name_lower,
                ),
            )
            .where(
                EntityMentionDB.mention_source == "transcript",
                _mention_qualifies_as_association(names),
            )
        )
        return {(row[0], row[1]) for row in rows.all()}

    async def mention_repair_candidates(
        self, session: AsyncSession, *, video_ids: Sequence[str] | None = None
    ) -> list[tuple[int, str, str]]:
        """Segment ids whose transcript mentions may be stale or duplicated (#426).

        - segments with a correction holding positioned mentions (an edit can have
          left offsets behind);
        - segments where one entity has two overlapping single-segment mentions;
        - start and end segments of a cross-segment mention that a single-segment
          mention of the same entity overlaps there;
        - the start segment of a cross-segment mention with a corrected middle
          segment;
        - segments holding a positioned, scan-found mention that does not count (a
          stumble recorded before Feature 122, or one of a kind no longer admitted).

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        video_ids : Sequence[str] | None, optional
            Restrict to these videos; ``None`` reads the whole library.

        Returns
        -------
        list[tuple[int, str, str]]
            ``(segment_id, video_id, language_code)``, distinct, grouped by
            transcript.
        """
        a = aliased(EntityMentionDB, name="a")
        b = aliased(EntityMentionDB, name="b")
        corrected = (
            select(
                EntityMentionDB.segment_id.label("segment_id"),
                EntityMentionDB.video_id.label("video_id"),
                EntityMentionDB.language_code.label("language_code"),
            )
            .join(
                TranscriptSegmentDB,
                TranscriptSegmentDB.id == EntityMentionDB.segment_id,
            )
            .where(
                TranscriptSegmentDB.has_correction.is_(True),
                EntityMentionDB.mention_source == "transcript",
                EntityMentionDB.match_start.is_not(None),
            )
        )
        corrected_end = (
            select(
                EntityMentionDB.end_segment_id.label("segment_id"),
                EntityMentionDB.video_id.label("video_id"),
                EntityMentionDB.language_code.label("language_code"),
            )
            .join(
                TranscriptSegmentDB,
                TranscriptSegmentDB.id == EntityMentionDB.end_segment_id,
            )
            .where(
                TranscriptSegmentDB.has_correction.is_(True),
                EntityMentionDB.mention_source == "transcript",
                EntityMentionDB.match_start.is_not(None),
            )
        )
        overlapping = select(a.segment_id.label("segment_id"), *_transcript_of(a)).join(
            b,
            and_(
                b.entity_id == a.entity_id,
                b.segment_id == a.segment_id,
                b.id != a.id,
                a.end_segment_id.is_(None),
                b.end_segment_id.is_(None),
                a.match_start < b.match_end,
                b.match_start < a.match_end,
            ),
        )
        # a spans segments; b is a single-segment mention of the same entity inside
        # a's part of its start segment (after match_start) or end segment (before
        # match_end).
        in_span_start = select(
            a.segment_id.label("segment_id"), *_transcript_of(a)
        ).join(
            b,
            and_(
                b.entity_id == a.entity_id,
                b.segment_id == a.segment_id,
                a.end_segment_id.is_not(None),
                b.end_segment_id.is_(None),
                b.match_end > a.match_start,
            ),
        )
        in_span_end = select(
            a.end_segment_id.label("segment_id"), *_transcript_of(a)
        ).join(
            b,
            and_(
                b.entity_id == a.entity_id,
                b.segment_id == a.end_segment_id,
                b.end_segment_id.is_(None),
                b.match_start < a.match_end,
            ),
        )
        # a spans three or more segments and one of its middle segments is corrected.
        span_start = aliased(TranscriptSegmentDB, name="span_start")
        span_end = aliased(TranscriptSegmentDB, name="span_end")
        middle = aliased(TranscriptSegmentDB, name="span_middle")
        corrected_middle = (
            select(a.segment_id.label("segment_id"), *_transcript_of(a))
            .join(span_start, span_start.id == a.segment_id)
            .join(span_end, span_end.id == a.end_segment_id)
            .join(
                middle,
                and_(
                    middle.video_id == span_start.video_id,
                    middle.language_code == span_start.language_code,
                    middle.sequence_number > span_start.sequence_number,
                    middle.sequence_number < span_end.sequence_number,
                    middle.has_correction.is_(True),
                ),
            )
        )
        uncounted = select(
            EntityMentionDB.segment_id.label("segment_id"),
            *_transcript_of(EntityMentionDB),
        ).where(
            EntityMentionDB.mention_source == "transcript",
            EntityMentionDB.match_start.is_not(None),
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            ~_counts(),
        )
        candidates = union(
            corrected,
            corrected_end,
            overlapping,
            in_span_start,
            in_span_end,
            corrected_middle,
            uncounted,
        ).subquery()
        # Each arm carries its mention's transcript (entity_mentions stores it), so
        # no join back to the 4M-row segments table is needed: on the production
        # copy that join was misestimated and spilled past temp_file_limit.
        stmt = select(
            candidates.c.segment_id,
            candidates.c.video_id,
            candidates.c.language_code,
        ).where(candidates.c.segment_id.is_not(None))
        if video_ids is not None:
            stmt = stmt.where(candidates.c.video_id.in_(list(video_ids)))
        # The self-joins hash every positioned mention. Measured on a production copy
        # (375k mentions): with the default 4MB work_mem they spill past the 100MB
        # temp_file_limit, by a margin that parallel workers only sometimes hide, and
        # raising work_mem with parallelism on exhausts the container's shared memory.
        # Serial with 64MB of backend memory runs in about 5s without spilling. SET
        # LOCAL ends with the transaction; this is an operator-run repair, not a
        # request path.
        await session.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
        await session.execute(text("SET LOCAL work_mem = '64MB'"))
        rows = await session.execute(
            stmt.order_by(
                candidates.c.video_id,
                candidates.c.language_code,
                candidates.c.segment_id,
            )
        )
        return [
            (int(row.segment_id), row.video_id, row.language_code) for row in rows.all()
        ]

    async def spans_crossing_segment(
        self, session: AsyncSession, *, segment_id: int
    ) -> list[MentionSpan]:
        """Cross-segment mentions whose middle runs through ``segment_id`` (#426).

        A name spread over three or more segments starts before and ends after this
        one; :meth:`transcript_mention_spans` reads only mentions that start or end in
        a segment, so an edit of a middle segment needs this to be checked too.
        """
        start = aliased(TranscriptSegmentDB, name="span_start")
        end = aliased(TranscriptSegmentDB, name="span_end")
        middle = aliased(TranscriptSegmentDB, name="span_middle")
        stmt = (
            select(*_MENTION_SPAN_COLUMNS)
            .join(middle, middle.id == segment_id)
            .join(start, start.id == EntityMentionDB.segment_id)
            .join(end, end.id == EntityMentionDB.end_segment_id)
            .where(
                EntityMentionDB.video_id == middle.video_id,
                EntityMentionDB.language_code == middle.language_code,
                EntityMentionDB.mention_source == "transcript",
                EntityMentionDB.match_start.is_not(None),
                EntityMentionDB.match_end.is_not(None),
                start.sequence_number < middle.sequence_number,
                end.sequence_number > middle.sequence_number,
            )
        )
        return [MentionSpan(*row) for row in (await session.execute(stmt)).all()]

    async def transcript_texts(
        self, session: AsyncSession, *, video_id: str, language_code: str
    ) -> list[tuple[int, str]]:
        """``(segment_id, effective_text)`` of a whole transcript, in order (#426)."""
        rows = await session.execute(
            select(
                TranscriptSegmentDB.id,
                _effective_segment_text(TranscriptSegmentDB).label("text"),
            )
            .where(
                TranscriptSegmentDB.video_id == video_id,
                TranscriptSegmentDB.language_code == language_code,
            )
            .order_by(TranscriptSegmentDB.sequence_number)
        )
        return [(row.id, row.text or "") for row in rows.all()]

    async def segment_texts(
        self, session: AsyncSession, *, start_segment_id: int, end_segment_id: int
    ) -> list[tuple[int, str]]:
        """``(segment_id, effective_text)`` from one segment to another, in order.

        The segments a cross-segment mention spans, in its transcript, so the caller
        can read the mention across all of them (#426).
        """
        start = aliased(TranscriptSegmentDB, name="from_segment")
        end = aliased(TranscriptSegmentDB, name="to_segment")
        rows = await session.execute(
            select(
                TranscriptSegmentDB.id,
                _effective_segment_text(TranscriptSegmentDB).label("text"),
            )
            .join(start, start.id == start_segment_id)
            .join(end, end.id == end_segment_id)
            .where(
                TranscriptSegmentDB.video_id == start.video_id,
                TranscriptSegmentDB.language_code == start.language_code,
                TranscriptSegmentDB.sequence_number >= start.sequence_number,
                TranscriptSegmentDB.sequence_number <= end.sequence_number,
            )
            .order_by(TranscriptSegmentDB.sequence_number)
        )
        return [(row.id, row.text or "") for row in rows.all()]

    async def move_mention_offsets(
        self,
        session: AsyncSession,
        moves: Sequence[MentionMove],
    ) -> int:
        """Set new offsets on mentions by id (#426).

        ``uq_entity_mentions_transcript`` keys on ``match_start`` and is checked row
        by row, so moving two mentions of one entity in one segment past each other
        would clash halfway through. Every moved start is first parked on a unique
        negative value, then set to its final value. A move whose start did not
        change (the end side of a cross-segment mention) writes only ``match_end``,
        so it cannot overwrite a start another edit moved.

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        moves : Sequence[MentionMove]
            The caller guarantees the final starts collide neither with each other
            nor with mentions it is not moving.

        Returns
        -------
        int
            Number of mentions moved.
        """
        starts = [move for move in moves if move.start_changed]
        for parked, move in enumerate(starts):
            await session.execute(
                update(EntityMentionDB)
                .where(EntityMentionDB.id == move.id)
                .values(match_start=-1 - parked)
            )
        for move in starts:
            await session.execute(
                update(EntityMentionDB)
                .where(EntityMentionDB.id == move.id)
                .values(match_start=move.match_start, match_end=move.match_end)
            )
        for move in moves:
            if not move.start_changed:
                await session.execute(
                    update(EntityMentionDB)
                    .where(EntityMentionDB.id == move.id)
                    .values(match_end=move.match_end)
                )
        return len(moves)

    async def relabel_mentions(
        self, session: AsyncSession, relabels: Sequence[MentionRelabel]
    ) -> int:
        """Set what re-pointed mentions read as: text, method, alias, stumble kinds (#426).

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        relabels : Sequence[MentionRelabel]
            One per mention.

        Returns
        -------
        int
            Number of mentions relabelled.
        """
        for relabel in relabels:
            await session.execute(
                update(EntityMentionDB)
                .where(EntityMentionDB.id == relabel.id)
                .values(
                    mention_text=relabel.mention_text,
                    detection_method=relabel.detection_method,
                    alias_id=relabel.alias_id,
                    gap_kinds=_stored_gap_kinds(relabel.gap_kinds),
                )
            )
        return len(relabels)

    async def entities_with_metadata_mentions_in_videos(
        self,
        session: AsyncSession,
        *,
        video_ids: list[str],
        sources: list[str],
        entity_ids: list[uuid.UUID] | None = None,
    ) -> list[uuid.UUID]:
        """Return entity ids with a ``rule_match`` metadata mention in the given
        videos for the given sources.

        The metadata counterpart of
        ``entities_with_transcript_mentions_in_segments`` (#291), so a per-batch
        ``--full`` metadata rescan can recompute the counters its delete changes.

        Parameters
        ----------
        session : AsyncSession
            Active async session.
        video_ids : list[str]
            Video ids to look within. An empty list returns ``[]``.
        sources : list[str]
            Metadata sources to match (e.g. ``"title"``, ``"description"``). An
            empty list returns ``[]``.
        entity_ids : list[uuid.UUID] | None, optional
            Restrict to these entities. ``None`` (default) applies no entity
            restriction; an empty list matches no entities.

        Returns
        -------
        list[uuid.UUID]
            Distinct entity ids with a matching mention.
        """
        if not video_ids or not sources:
            return []
        stmt = select(distinct(EntityMentionDB.entity_id)).where(
            EntityMentionDB.video_id.in_(video_ids),
            # Must match the --full metadata delete set (SCAN_DETECTION_METHODS)
            # so an asr_match-only entity's counters are recomputed, not left stale.
            EntityMentionDB.detection_method.in_(SCAN_DETECTION_METHODS),
            EntityMentionDB.mention_source.in_(sources),
        )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        return list((await session.execute(stmt)).scalars().all())

    async def unstamp_alias_stumbles(
        self,
        session: AsyncSession,
        *,
        entity_id: uuid.UUID,
        alias_id: uuid.UUID,
        alias_name: str,
    ) -> int:
        """Make an alias's stumbles plain, uncounted rows before the alias goes.

        The CLI keeps an alias's mentions when it removes the alias: a fluent one stops
        counting because its text is no longer a visible name. A stumble (Feature 122)
        counts by its record, not its text, so this clears the record instead and it
        stops counting the same way. Stumbles over the canonical name are kept. Call it
        before deleting the alias, which clears the ``alias_id`` it selects by, and
        after marking the proximity scopes stale (P1).

        Parameters
        ----------
        session : AsyncSession
            Active async session; the caller recounts and commits.
        entity_id : uuid.UUID
            The entity the alias belongs to.
        alias_id : uuid.UUID
            The alias about to be removed.
        alias_name : str
            Its text, to recognise the canonical self-alias.

        Returns
        -------
        int
            Number of stumbles made plain.
        """
        result = await session.execute(
            update(EntityMentionDB)
            .where(
                EntityMentionDB.entity_id == entity_id,
                EntityMentionDB.alias_id == alias_id,
                EntityMentionDB.gap_kinds.is_not(None),
                ~_stumble_kept_by_canonical_name(entity_id, alias_name),
            )
            .values(gap_kinds=None)
        )
        return int(result.rowcount)

    async def select_mentions_for_alias_removal(
        self,
        session: AsyncSession,
        *,
        entity_id: uuid.UUID,
        alias_id: uuid.UUID,
        alias_name: str,
    ) -> Sequence[EntityMentionDB]:
        """Return the auto-detected mentions an alias deletion should remove (#298).

        A ``rule_match`` mention of this entity is selected when it is EITHER
        recorded against this alias (``alias_id == {alias_id}`` — the #298
        provenance link, exact and rename-stable) OR unlinked (``alias_id IS
        NULL``) and matched by the #289 case/accent fold
        (``_folded(mention_text) == _folded(alias_name)``) **while not covered by
        another surviving alias** (the ``NOT EXISTS`` guard, since the fold is
        coarser than the stored normalized form and ``pena``/``peña`` fold
        alike). Manual and ``user_correction`` mentions never carry a link and
        never fold-match into removal.

        Returns the rows (not a count) so the caller can capture them for an
        undoable rollback before deleting by id.
        """
        other_alias_covers = (
            select(EntityAliasDB.id)
            .where(
                EntityAliasDB.entity_id == entity_id,
                EntityAliasDB.id != alias_id,
                _folded(EntityAliasDB.alias_name)
                == _folded(EntityMentionDB.mention_text),
            )
            .exists()
        )
        # The entity's canonical_name is a covering name too, and it survives the
        # alias deletion (it lives on named_entities, not this alias row). A
        # mention whose text folds to the canonical name is therefore never
        # removed — deleting the canonical self-alias must not strip the entity's
        # own-name coverage, and a rescan would immediately re-create it anyway.
        canonical_covers = (
            select(NamedEntityDB.id)
            .where(
                NamedEntityDB.id == entity_id,
                _folded(NamedEntityDB.canonical_name)
                == _folded(EntityMentionDB.mention_text),
            )
            .exists()
        )
        stmt = select(EntityMentionDB).where(
            EntityMentionDB.entity_id == entity_id,
            EntityMentionDB.detection_method.in_(ALIAS_LINKABLE_DETECTION_METHODS),
            ~canonical_covers,
            ~_stumble_kept_by_canonical_name(entity_id, alias_name),
            or_(
                EntityMentionDB.alias_id == alias_id,
                and_(
                    EntityMentionDB.alias_id.is_(None),
                    _folded(EntityMentionDB.mention_text)
                    == _folded(literal(alias_name)),
                    ~other_alias_covers,
                ),
            ),
        )
        result = await session.execute(stmt)
        return result.scalars().all()

    async def delete_mentions_by_ids(
        self, session: AsyncSession, ids: Sequence[uuid.UUID]
    ) -> int:
        """Delete specific mention rows by id (used with the capture-then-delete
        flow so the deleted set exactly equals what was recorded for undo)."""
        if not ids:
            return 0
        result = await session.execute(
            delete(EntityMentionDB).where(EntityMentionDB.id.in_(list(ids)))
        )
        return int(result.rowcount)

    async def restore_mentions(
        self, session: AsyncSession, snapshots: Sequence[MentionSnapshot]
    ) -> tuple[int, int]:
        """Re-insert mentions from an alias-delete rollback (#298 undo).

        Restores each snapshot verbatim (same id, to preserve identity),
        **skipping** any whose ``segment_id`` no longer exists — the
        transcript_segments FK would reject those, and an undo must never
        hard-fail on a since-deleted segment (FR-011). Returns
        ``(restored, skipped)``.
        """
        if not snapshots:
            return (0, 0)
        # Both segment_id and end_segment_id carry a transcript_segments FK (Feature 081),
        # so the since-deleted-segment guard must cover the end segment too.
        seg_ids = {s.segment_id for s in snapshots if s.segment_id is not None}
        seg_ids |= {s.end_segment_id for s in snapshots if s.end_segment_id is not None}
        existing: set[int] = set()
        if seg_ids:
            rows = await session.execute(
                select(TranscriptSegmentDB.id).where(
                    TranscriptSegmentDB.id.in_(list(seg_ids))
                )
            )
            existing = {r for (r,) in rows}
        restored = 0
        skipped = 0
        for s in snapshots:
            if (s.segment_id is not None and s.segment_id not in existing) or (
                s.end_segment_id is not None and s.end_segment_id not in existing
            ):
                skipped += 1
                continue
            session.add(
                EntityMentionDB(
                    id=s.id,
                    entity_id=s.entity_id,
                    segment_id=s.segment_id,
                    end_segment_id=s.end_segment_id,
                    video_id=s.video_id,
                    language_code=s.language_code,
                    mention_text=s.mention_text,
                    detection_method=s.detection_method,
                    confidence=s.confidence,
                    match_start=s.match_start,
                    match_end=s.match_end,
                    correction_id=s.correction_id,
                    mention_source=s.mention_source,
                    mention_context=s.mention_context,
                    alias_id=s.alias_id,
                    gap_kinds=_stored_gap_kinds(s.gap_kinds),
                )
            )
            restored += 1
        await session.flush()
        return (restored, skipped)

    async def backfill_alias_links(
        self, session: AsyncSession, *, apply: bool
    ) -> tuple[int, int]:
        """Populate ``alias_id`` on historical auto-detected mentions (#298, T018).

        For every entity, groups its aliases by folded name and
        keeps only the folds that map to exactly ONE alias (ambiguous folds like
        ``pena``/``peña`` are skipped — the matcher couldn't tell them apart, so
        neither can a backfill). A ``rule_match`` mention with ``alias_id IS
        NULL`` whose folded ``mention_text`` equals one of those unambiguous
        folds is linked to that alias. Manual and ``user_correction`` mentions
        are never touched. Idempotent (only NULL rows are considered).

        Returns ``(linked, remaining_null)`` — how many were (or would be)
        linked, and how many rule_match mentions still have a NULL link after.
        With ``apply=False`` nothing is written (the counts are what an apply
        would produce).
        """
        unambiguous_folds = (
            select(
                EntityAliasDB.entity_id.label("entity_id"),
                _folded(EntityAliasDB.alias_name).label("fold"),
                # Postgres has no MIN(uuid); the HAVING count()==1 guarantees a
                # single alias per fold, so aggregate on the text form.
                func.min(cast(EntityAliasDB.id, String)).label("alias_id"),
            )
            .group_by(EntityAliasDB.entity_id, _folded(EntityAliasDB.alias_name))
            .having(func.count() == 1)
            .cte("unambiguous_folds")
        )
        match = and_(
            EntityMentionDB.entity_id == unambiguous_folds.c.entity_id,
            EntityMentionDB.detection_method.in_(ALIAS_LINKABLE_DETECTION_METHODS),
            EntityMentionDB.alias_id.is_(None),
            _folded(EntityMentionDB.mention_text) == unambiguous_folds.c.fold,
        )

        if apply:
            result = await session.execute(
                update(EntityMentionDB)
                .where(match)
                .values(alias_id=cast(unambiguous_folds.c.alias_id, Uuid))
            )
            linked = int(result.rowcount)
            # Post-update: the linked rows now have a link, so this is the true
            # count that remains NULL.
            remaining = await session.execute(
                select(func.count()).where(
                    EntityMentionDB.detection_method.in_(
                        ALIAS_LINKABLE_DETECTION_METHODS
                    ),
                    EntityMentionDB.alias_id.is_(None),
                )
            )
            remaining_null = int(remaining.scalar() or 0)
        else:
            would = await session.execute(
                select(func.count()).select_from(
                    EntityMentionDB.__table__.join(unambiguous_folds, match)
                )
            )
            linked = int(would.scalar() or 0)
            # Nothing written yet, so subtract what an apply WOULD link to report
            # the count that would remain NULL.
            null_now = await session.execute(
                select(func.count()).where(
                    EntityMentionDB.detection_method.in_(
                        ALIAS_LINKABLE_DETECTION_METHODS
                    ),
                    EntityMentionDB.alias_id.is_(None),
                )
            )
            remaining_null = int(null_now.scalar() or 0) - linked
        return linked, remaining_null

    async def delete_by_correction_ids(
        self,
        session: AsyncSession,
        correction_ids: list[uuid.UUID],
    ) -> int:
        """Delete mentions linked to specific correction IDs.

        Used when corrections are reverted to remove entity mentions that
        were created as a result of those corrections.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        correction_ids : list[uuid.UUID]
            Correction IDs whose linked mentions should be deleted.

        Returns
        -------
        int
            Count of deleted rows.
        """
        if not correction_ids:
            return 0

        stmt = delete(EntityMentionDB).where(
            EntityMentionDB.correction_id.in_(correction_ids)
        )
        result = await session.execute(stmt)
        return int(result.rowcount)

    async def count_by_correction_ids(
        self, session: AsyncSession, correction_ids: list[uuid.UUID]
    ) -> int:
        """How many mentions the given corrections created (Feature 125 repair).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        correction_ids : list[uuid.UUID]
            The corrections.

        Returns
        -------
        int
            Mentions whose ``correction_id`` is one of them.
        """
        if not correction_ids:
            return 0
        result = await session.execute(
            select(func.count())
            .select_from(EntityMentionDB)
            .where(EntityMentionDB.correction_id.in_(correction_ids))
        )
        return int(result.scalar_one())

    async def correction_ids_with_mentions(
        self, session: AsyncSession, correction_ids: list[uuid.UUID]
    ) -> set[uuid.UUID]:
        """Which of the given corrections created at least one mention.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        correction_ids : list[uuid.UUID]
            The corrections to ask about (chunk large lists; see ``ID_CHUNK``).

        Returns
        -------
        set[uuid.UUID]
            Those that some mention names as its creator.
        """
        if not correction_ids:
            return set()
        result = await session.execute(
            select(EntityMentionDB.correction_id)
            .where(EntityMentionDB.correction_id.in_(correction_ids))
            .distinct()
        )
        return {row[0] for row in result.all() if row[0] is not None}

    async def repoint_correction_ids(
        self,
        session: AsyncSession,
        from_correction_ids: list[uuid.UUID],
        to_correction_id: uuid.UUID,
    ) -> int:
        """Move the "created by" link of mentions from duplicate correction records to
        the copy kept (Feature 125 repair). Positions, text and what counts are
        unchanged, so neither proximity nor counters move.

        Parameters
        ----------
        session : AsyncSession
            Database session; the caller commits.
        from_correction_ids : list[uuid.UUID]
            The duplicate copies being undone.
        to_correction_id : uuid.UUID
            The copy kept.

        Returns
        -------
        int
            Mentions moved.
        """
        if not from_correction_ids:
            return 0
        result = await session.execute(
            update(EntityMentionDB)
            .where(EntityMentionDB.correction_id.in_(from_correction_ids))
            .values(correction_id=to_correction_id)
        )
        return int(result.rowcount)

    async def positioned_scopes_by_correction_ids(
        self,
        session: AsyncSession,
        correction_ids: list[uuid.UUID],
    ) -> list[tuple[str, str]]:
        """Distinct ``(video_id, language_code)`` scopes of correction-linked mentions.

        Only positioned transcript mentions carry a proximity scope. Returned sorted,
        the lock order producers must invalidate in (Feature 117).
        """
        if not correction_ids:
            return []
        result = await session.execute(
            select(EntityMentionDB.video_id, EntityMentionDB.language_code)
            .where(
                EntityMentionDB.correction_id.in_(correction_ids),
                EntityMentionDB.mention_source == MentionSource.TRANSCRIPT.value,
                EntityMentionDB.segment_id.is_not(None),
                EntityMentionDB.language_code.is_not(None),
            )
            .distinct()
            .order_by(EntityMentionDB.video_id, EntityMentionDB.language_code)
        )
        return [(row[0], row[1]) for row in result.all()]

    async def get_entity_ids_by_correction_ids(
        self,
        session: AsyncSession,
        correction_ids: list[uuid.UUID],
    ) -> list[uuid.UUID]:
        """Return distinct entity IDs linked to the given correction IDs.

        Used before deleting correction-linked mentions to know which entity
        counters need recalculation after the deletion.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        correction_ids : list[uuid.UUID]
            Correction IDs to look up.

        Returns
        -------
        list[uuid.UUID]
            Distinct entity IDs that have mentions linked to those corrections.
        """
        if not correction_ids:
            return []

        stmt = select(distinct(EntityMentionDB.entity_id)).where(
            EntityMentionDB.correction_id.in_(correction_ids)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_entities_with_zero_mentions(
        self,
        session: AsyncSession,
        entity_type: str | None = None,
    ) -> list[uuid.UUID]:
        """Return entity IDs that have zero entity_mentions rows.

        Used by --new-entities-only to find entities needing initial detection.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_type : str | None
            Optional filter by entity type.

        Returns
        -------
        list[uuid.UUID]
            List of entity IDs with no mentions.
        """
        # Subquery: entity IDs that DO have mentions
        mentioned_subq = select(distinct(EntityMentionDB.entity_id)).scalar_subquery()

        stmt = select(NamedEntityDB.id).where(
            NamedEntityDB.id.notin_(mentioned_subq),
            NamedEntityDB.status == "active",
        )

        if entity_type is not None:
            stmt = stmt.where(NamedEntityDB.entity_type == entity_type)

        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def lock_entities(
        self, session: AsyncSession, entity_ids: Sequence[uuid.UUID]
    ) -> None:
        """Lock these entities' rows in id order, as the recount does, until commit.

        A writer that will recount entities after writing transcripts takes these locks
        first, to keep the global order (scopes, entity counters, transcripts; register
        P1). The recount then re-takes them cheaply.
        """
        if not entity_ids:
            return
        await session.execute(
            select(NamedEntityDB.id)
            .where(NamedEntityDB.id.in_(entity_ids))
            .order_by(NamedEntityDB.id)
            .with_for_update(key_share=True)
        )

    async def update_entity_counters(
        self,
        session: AsyncSession,
        entity_ids: list[uuid.UUID],
    ) -> None:
        """Update mention_count and video_count on named_entities.

        Computes aggregate counts from entity_mentions and applies them to
        the named_entities table for the specified entity IDs.

        The entities are locked in id order first, so two calls recounting
        overlapping entities wait for each other instead of deadlocking: the two
        UPDATEs below lock rows in whatever order their plans visit them. The order
        holds within one call only; a transaction that recounts several times takes
        each call's locks after the last. The ids are bound about four times in the
        recount statement, so it stays under asyncpg's 32,767-parameter limit only up to
        roughly 8,000 entities.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_ids : list[uuid.UUID]
            Entity IDs whose counters should be refreshed.
        """
        if not entity_ids:
            return

        await self.lock_entities(session, entity_ids)

        agg_subq = _entity_counter_recount(list(entity_ids))

        # Update entities that have visible mentions
        stmt = (
            update(NamedEntityDB)
            .where(NamedEntityDB.id == agg_subq.c.entity_id)
            .values(
                mention_count=agg_subq.c.mention_count,
                video_count=agg_subq.c.video_count,
            )
        )
        await session.execute(stmt)

        # Set counters to 0 for entities with no visible mentions
        entities_with_visible_mentions = select(agg_subq.c.entity_id).scalar_subquery()
        zero_stmt = (
            update(NamedEntityDB)
            .where(
                NamedEntityDB.id.in_(entity_ids),
                NamedEntityDB.id.notin_(entities_with_visible_mentions),
            )
            .values(mention_count=0, video_count=0)
        )
        await session.execute(zero_stmt)

    # -- Invariant audit (register C3, M9). Each returns the keys of the rows that
    # break the rule; nothing here writes.

    async def entity_counter_drift(self, session: AsyncSession) -> set[str]:
        """C3: entities whose stored counters differ from a recount by the one rule."""
        recount = _entity_counter_recount(None)
        result = await session.execute(
            select(NamedEntityDB.id)
            .outerjoin(recount, recount.c.entity_id == NamedEntityDB.id)
            .where(
                or_(
                    NamedEntityDB.mention_count
                    != func.coalesce(recount.c.mention_count, 0),
                    NamedEntityDB.video_count
                    != func.coalesce(recount.c.video_count, 0),
                )
            )
        )
        return {str(entity_id) for entity_id in result.scalars().all()}

    async def mention_shape_violations(self, session: AsyncSession) -> set[str]:
        """M9: mentions whose row shape breaks the mention model's rules.

        A manual mention has no segment, position or end segment; an alias link only
        appears on a rule match; a mention's video and language are its start and end
        segments'; a stumble record (Feature 122) appears only on a scan row and is
        sorted and distinct, which the database constraints do not check. Not checked
        here, deliberately: the model also forbids a confidence
        or language on a manual mention, a transcript mention without a segment, and an
        end segment without a spanning method. The confidence rule has historical
        violations (an observation); the others have none in production.
        """
        start = aliased(TranscriptSegmentDB)
        end = aliased(TranscriptSegmentDB)
        result = await session.execute(
            select(EntityMentionDB.id)
            .outerjoin(start, start.id == EntityMentionDB.segment_id)
            .outerjoin(end, end.id == EntityMentionDB.end_segment_id)
            .where(
                or_(
                    and_(
                        EntityMentionDB.detection_method == "manual",
                        or_(
                            EntityMentionDB.segment_id.is_not(None),
                            EntityMentionDB.match_start.is_not(None),
                            EntityMentionDB.match_end.is_not(None),
                            EntityMentionDB.end_segment_id.is_not(None),
                        ),
                    ),
                    and_(
                        EntityMentionDB.alias_id.is_not(None),
                        EntityMentionDB.detection_method != "rule_match",
                    ),
                    and_(
                        EntityMentionDB.gap_kinds.is_not(None),
                        or_(
                            EntityMentionDB.detection_method.not_in(
                                SCAN_DETECTION_METHODS
                            ),
                            text(
                                "entity_mentions.gap_kinds IS DISTINCT FROM ARRAY("
                                "SELECT DISTINCT kind FROM "
                                "unnest(entity_mentions.gap_kinds) AS kind "
                                "ORDER BY kind)::varchar[]"
                            ),
                        ),
                    ),
                    and_(
                        start.id.is_not(None),
                        or_(
                            start.video_id != EntityMentionDB.video_id,
                            start.language_code.is_distinct_from(
                                EntityMentionDB.language_code
                            ),
                        ),
                    ),
                    and_(
                        end.id.is_not(None),
                        or_(
                            end.video_id != EntityMentionDB.video_id,
                            end.language_code.is_distinct_from(
                                EntityMentionDB.language_code
                            ),
                        ),
                    ),
                )
            )
        )
        return {str(mention_id) for mention_id in result.scalars().all()}

    async def update_alias_counters(
        self,
        session: AsyncSession,
        entity_ids: list[uuid.UUID],
    ) -> None:
        """Update occurrence_count on entity_aliases from entity_mentions.

        For each alias belonging to the given entities, counts how many
        mentions have a ``mention_text`` that matches the alias name
        (case-insensitive), plus the stumbles linked to it whose kinds are admitted
        (Feature 122), and writes the count back to
        ``entity_aliases.occurrence_count``.

        It takes no lock of its own: every caller recounts the same entities with
        :meth:`update_entity_counters` first, whose entity locks serialize two
        transactions before they reach these rows.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_ids : list[uuid.UUID]
            Entity IDs whose alias counters should be refreshed.
        """
        if not entity_ids:
            return

        # Aggregate mention_text counts per (entity_id, lower(mention_text))
        mention_counts_subq = (
            select(
                EntityMentionDB.entity_id,
                _folded(EntityMentionDB.mention_text).label("mention_lower"),
                func.count().label("cnt"),
            )
            .where(
                EntityMentionDB.entity_id.in_(entity_ids),
                # Stumbles are counted by their alias link, below.
                EntityMentionDB.gap_kinds.is_(None),
            )
            .group_by(
                EntityMentionDB.entity_id,
                _folded(EntityMentionDB.mention_text),
            )
            .subquery()
        )

        # Join aliases to mention counts on (entity_id, lower(alias_name))
        # and update occurrence_count
        update_stmt = (
            update(EntityAliasDB)
            .where(
                EntityAliasDB.entity_id == mention_counts_subq.c.entity_id,
                _folded(EntityAliasDB.alias_name)
                == mention_counts_subq.c.mention_lower,
            )
            .values(occurrence_count=mention_counts_subq.c.cnt)
        )
        await session.execute(update_stmt)

        # Zero out aliases that have no matching mentions
        aliases_with_mentions = (
            select(EntityAliasDB.id)
            .join(
                mention_counts_subq,
                (EntityAliasDB.entity_id == mention_counts_subq.c.entity_id)
                & (
                    _folded(EntityAliasDB.alias_name)
                    == mention_counts_subq.c.mention_lower
                ),
            )
            .scalar_subquery()
        )
        zero_stmt = (
            update(EntityAliasDB)
            .where(
                EntityAliasDB.entity_id.in_(entity_ids),
                EntityAliasDB.id.notin_(aliases_with_mentions),
            )
            .values(occurrence_count=0)
        )
        await session.execute(zero_stmt)

        # A stumble spoken as an alias (Feature 122) has the interruption in its text,
        # so it is counted by its alias link, when its kinds are admitted.
        stumbles = (
            select(EntityMentionDB.alias_id, func.count().label("cnt"))
            .where(
                EntityMentionDB.entity_id.in_(entity_ids),
                EntityMentionDB.gap_kinds.is_not(None),
                _gap_ok(EntityMentionDB),
            )
            .group_by(EntityMentionDB.alias_id)
            .subquery()
        )
        await session.execute(
            update(EntityAliasDB)
            .where(EntityAliasDB.id == stumbles.c.alias_id)
            .values(occurrence_count=EntityAliasDB.occurrence_count + stumbles.c.cnt)
        )

    # Category mapping for detection methods → source categories.
    #
    # Retained only for callers that genuinely classify by *detection method*.
    # It must NOT be used to report where a mention was found: it predates
    # Feature 054's ``mention_source`` column and hardcodes the assumption that
    # a rule-matched mention came from a transcript, which stopped being true
    # the moment title and description scanning shipped (GitHub #172).
    async def get_video_entity_summary(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get entity summary for a video.

        Feature 091: this is mention-only and is NOT exclusion-aware. It must stay
        funnelled through :meth:`get_video_entity_associations` (which subtracts
        excluded entities from its ``members`` before consulting this summary) — do
        not call it raw as a user-facing surface, or excluded pairs would leak back.

        GROUP BY entity_id with COUNT(distinct segment_id) as mention_count,
        MIN(start_time) as first_mention_time. JOINs named_entities for
        canonical_name, entity_type, description. Uses LEFT JOIN on
        transcript_segments to include manual mentions (segment_id=NULL).
        Sorted by mention_count DESC.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        video_id : str
            YouTube video ID.
        language_code : str | None
            Optional language filter.

        Returns
        -------
        list[dict[str, Any]]
            List of dicts matching VideoEntitySummary schema including
            sources, has_manual, and nullable first_mention_time.
        """
        # What counts as one mention (Feature 066 FR-012).
        #
        # Transcript = frequency: counted per distinct segment, so an entity
        # said three times in one segment counts once but across three segments
        # counts three — the long-standing behaviour, preserved.
        #
        # Description = presence, title = presence: these collapse to one per
        # entity per video, so metadata boilerplate does not read as strong
        # signal. A name repeated in the description (5,610 (entity, video)
        # pairs carry more than one description row, up to five) contributes
        # exactly one; without this it inflated the count by its text-variant
        # count. Title already had at most one row (a partial unique index),
        # so collapsing it is a no-op that states the rule rather than relying
        # on the constraint. Both are keyed on ``mention_source`` (a constant
        # per branch) so every such row folds to a single token; the else
        # branch's tokens are segment/uuid strings and never collide with the
        # literal source names.
        #
        # Manual associations stay excluded, which is deliberate rather than
        # incidental: ``has_manual`` reports them, and the web client treats
        # ``mention_count == 0`` as "linked by hand, never actually detected"
        # when it optimistically removes an association. Counting them here
        # would silently break that removal.
        # Bring this per-video breakdown under the ONE shared association rule, so
        # a row counts here exactly when it counts on every other surface (#262).
        visible_names = _visible_names_subquery(None)
        countable_mention = case(
            (EntityMentionDB.detection_method == "manual", null()),
            (
                EntityMentionDB.mention_source.in_(("description", "title")),
                EntityMentionDB.mention_source,
            ),
            else_=func.coalesce(
                cast(EntityMentionDB.segment_id, String),
                cast(EntityMentionDB.id, String),
            ),
        )
        mention_count = func.count(distinct(countable_mention))

        # Use array_agg to collect distinct detection methods per entity
        stmt = (
            select(
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
                NamedEntityDB.description,
                mention_count.label("mention_count"),
                func.min(TranscriptSegmentDB.start_time).label("first_mention_time"),
                func.array_agg(distinct(EntityMentionDB.detection_method)).label(
                    "detection_methods"
                ),
                # Where the mentions were actually found. Reported from
                # mention_source, never inferred from detection method.
                #
                # Manual rows are excluded: they carry mention_source
                # 'transcript' regardless of whether the entity was ever said,
                # so including them would have a hand-linked entity claim a
                # transcript appearance it does not have. That a human added it
                # is reported by has_manual instead.
                func.array_agg(
                    distinct(
                        case(
                            (EntityMentionDB.detection_method == "manual", null()),
                            else_=EntityMentionDB.mention_source,
                        )
                    )
                ).label("mention_sources"),
                func.bool_or(EntityMentionDB.detection_method == "manual").label(
                    "has_manual"
                ),
            )
            .join(
                NamedEntityDB,
                EntityMentionDB.entity_id == NamedEntityDB.id,
            )
            .outerjoin(
                TranscriptSegmentDB,
                EntityMentionDB.segment_id == TranscriptSegmentDB.id,
            )
            .outerjoin(
                visible_names,
                and_(
                    visible_names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                ),
            )
            .where(
                EntityMentionDB.video_id == video_id,
                _mention_qualifies_as_association(visible_names),
            )
            .group_by(
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
                NamedEntityDB.description,
            )
            .order_by(mention_count.desc())
        )

        if language_code is not None:
            # Language filter applies to transcript-derived mentions only;
            # manual mentions (language_code=NULL) are always included.
            stmt = stmt.where(
                or_(
                    language_code_matches(EntityMentionDB.language_code, language_code),
                    EntityMentionDB.detection_method == "manual",
                )
            )

        result = await session.execute(stmt)
        rows = result.all()

        return [
            {
                "entity_id": str(row.entity_id),
                "canonical_name": row.canonical_name,
                "entity_type": row.entity_type,
                "description": row.description,
                "mention_count": row.mention_count,
                "first_mention_time": (
                    float(row.first_mention_time)
                    if row.first_mention_time is not None
                    else None
                ),
                # Where the mentions were found, plus "manual" when the entity
                # was also linked by hand. Previously derived by mapping
                # detection_method, which reported a title-only mention as
                # "transcript" because rule_match was hardcoded to mean
                # transcript. Location comes from mention_source; the manual
                # marker is a detection-method fact and still comes from there.
                # array_agg emits a NULL element for every manual row the CASE
                # blanked, so None is filtered rather than assumed absent.
                "sources": sorted(
                    {s for s in (row.mention_sources or []) if s is not None}
                    | ({"manual"} if row.has_manual else set())
                ),
                "has_manual": bool(row.has_manual),
            }
            for row in rows
        ]

    # Transcript-derived detection methods (excludes manual). ``asr_match``
    # (Feature 111) is transcript-derived too — a recovered ASR-error-form
    # mention — so it is counted here; omitting it undercounts recovered
    # mentions per video in ``get_entity_video_list`` (FR-014).
    _TRANSCRIPT_METHODS = {
        "rule_match",
        "spacy_ner",
        "llm_extraction",
        "user_correction",
        "asr_match",
    }

    async def get_entity_video_list(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
        language_code: str | None = None,
        source_filter: Sequence[str] | None = None,
        limit: int = 20,
        offset: int = 0,
        include_unavailable: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        """Get paginated list of videos associated with an entity.

        Returns videos from three sources:
        1. **Transcript mentions** — entity_mentions rows (existing behaviour)
        2. **Canonical tag associations** — videos tagged with the entity's
           linked canonical tag (Feature 053, US1)
        3. **Alias-matched tag associations** — videos tagged with terms
           matching entity aliases via normalization (Feature 053, US2)

        Both tag sources (canonical and alias-matched) use the same ``"tag"``
        source indicator.  Videos appearing in multiple sources are
        deduplicated by video_id; the transcript-mention data (mention_count,
        mentions, first_mention_time) is preserved and ``"tag"`` is appended
        to the ``sources`` list (only once, regardless of how many tag paths
        matched — T020).

        Sort order: transcript-mention videos first (mention_count DESC,
        upload_date DESC), then tag-only videos (upload_date DESC).  This
        uses a composite key ``(has_transcript_mention DESC, mention_count
        DESC, upload_date DESC)`` per research.md Decision 5.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_id : uuid.UUID
            The named entity UUID.
        language_code : str | None
            Optional language filter. Manual mentions (language_code=NULL) are
            always included regardless of this filter.
        source_filter : Sequence[str] | None
            Optional provenance filter over ``{"transcript", "title",
            "description", "tag", "manual"}``. A video is kept when its
            ``sources`` list intersects the requested set (union / OR — a
            single value gives "that source only"). ``None`` or empty means all
            sources. Affects both the result set and the total count. This is
            provenance, not detection method (FR-007/FR-009).
        limit : int
            Maximum results per page.
        offset : int
            Pagination offset.
        include_unavailable : bool
            When ``False`` (default) the list and its total cover available videos
            only, matching the entity header count and the ``/videos`` list; when
            ``True`` unavailable (e.g. deleted/recovered) videos are included
            (Feature 080, #252/FR-011).

        Returns
        -------
        tuple[list[dict[str, Any]], int]
            Tuple of (results list, total deduplicated count of distinct
            videos across transcript mentions and tag associations).
        """
        # Visible names (canonical + non-ASR aliases) from the ONE shared builder,
        # so this list's mention qualification matches the counts and the filter
        # (the #262 single-definition rule). Single entity here; the extra
        # entity_id column on the subquery is unused by the name-only joins below.
        visible_names = _visible_names_subquery([entity_id])

        # Mention filter: visible-name match OR manual detection method.
        # Manual mentions always use mention_text=canonical_name which is
        # already in visible_names, but we include them via OR to be safe.
        mention_filter = and_(
            EntityMentionDB.entity_id == entity_id,
            _mention_qualifies_as_association(visible_names),
        )

        # Language filter: manual mentions (language_code=NULL) always pass.
        lang_filter = (
            or_(
                language_code_matches(EntityMentionDB.language_code, language_code),
                EntityMentionDB.detection_method == "manual",
            )
            if language_code is not None
            else None
        )

        # ------------------------------------------------------------------
        # Step 1: Fetch transcript-mention video_ids (for total count)
        # ------------------------------------------------------------------
        transcript_vid_stmt = (
            select(distinct(EntityMentionDB.video_id))
            .outerjoin(
                visible_names,
                _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
            )
            .where(mention_filter)
        )
        if lang_filter is not None:
            transcript_vid_stmt = transcript_vid_stmt.where(lang_filter)

        transcript_vid_result = await session.execute(transcript_vid_stmt)
        transcript_video_ids: set[str] = set(transcript_vid_result.scalars().all())

        # ------------------------------------------------------------------
        # Step 2: Fetch tag-associated video_ids (Sources 2 & 3)
        # ------------------------------------------------------------------
        # Source 2: canonical tag path
        canonical_tag_video_ids = await self._get_tag_associated_video_ids(
            session, entity_id
        )
        # Source 3: alias-matched tag path (T019)
        alias_tag_video_ids = await self._get_alias_matched_tag_video_ids(
            session, entity_id
        )
        # Union both tag sources — same "tag" indicator for both paths
        tag_video_ids = canonical_tag_video_ids | alias_tag_video_ids

        # Feature 091: subtract manual (entity, video) exclusions so this list AND
        # its total match the association count and the /videos filter (FR-004).
        # Drop from the source sets here (feeds all_video_ids + tag_only_ids) and,
        # unconditionally, from the assembled rows below — Step 3's detail query is
        # driven by the mention filter, not the restricted set, so the
        # include_unavailable path would otherwise re-surface an excluded video.
        excluded_video_ids = await self._excluded_video_ids(session, entity_id)
        if excluded_video_ids:
            transcript_video_ids -= excluded_video_ids
            tag_video_ids -= excluded_video_ids

        # Deduplicated total count across all sources (T015, T020)
        all_video_ids = transcript_video_ids | tag_video_ids

        # Availability dimension (Feature 080, #252/FR-004): restrict the video set
        # to available videos unless the caller asked for unavailable, using the ONE
        # shared predicate. This keeps the entity detail page's list AND its total in
        # step with the header association count (which is availability-aware) and
        # with the /videos list. One array bind, bind-ceiling safe.
        if not include_unavailable and all_video_ids:
            available_ids = set(
                (
                    await session.execute(
                        select(VideoDB.video_id).where(
                            VideoDB.video_id
                            == any_(
                                bindparam(
                                    "evl_video_ids",
                                    value=list(all_video_ids),
                                    type_=ARRAY(String),
                                )
                            ),
                            VideoDB.availability_status == AvailabilityStatus.AVAILABLE,
                        )
                    )
                )
                .scalars()
                .all()
            )
            all_video_ids = all_video_ids & available_ids
        total_count = len(all_video_ids)

        if total_count == 0:
            return [], 0

        # ------------------------------------------------------------------
        # Step 3: Fetch transcript-mention video details (existing logic)
        # ------------------------------------------------------------------
        # We still need the grouped query for transcript-mention videos
        # to get mention_count, detection_methods, first_mention_time, etc.
        results_dict: dict[str, dict[str, Any]] = {}

        if transcript_video_ids:
            main_stmt = (
                select(
                    EntityMentionDB.video_id,
                    VideoDB.title.label("video_title"),
                    func.coalesce(
                        Channel.title, VideoDB.channel_name_hint, "Unknown"
                    ).label("channel_name"),
                    # Transcript-only mention count (excludes manual)
                    func.count()
                    .filter(
                        EntityMentionDB.detection_method.in_(self._TRANSCRIPT_METHODS),
                        EntityMentionDB.mention_source == "transcript",
                    )
                    .label("mention_count"),
                    # Collect distinct detection methods for source mapping
                    func.array_agg(distinct(EntityMentionDB.detection_method)).label(
                        "detection_methods"
                    ),
                    # Collect distinct mention sources
                    func.array_agg(distinct(EntityMentionDB.mention_source)).label(
                        "mention_sources"
                    ),
                    # Has manual flag
                    func.bool_or(EntityMentionDB.detection_method == "manual").label(
                        "has_manual"
                    ),
                    # First mention time from transcript segments (LEFT JOIN)
                    func.min(TranscriptSegmentDB.start_time).label(
                        "first_mention_time"
                    ),
                    # Upload date for sorting
                    VideoDB.upload_date,
                )
                .outerjoin(
                    visible_names,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                )
                .join(VideoDB, EntityMentionDB.video_id == VideoDB.video_id)
                .outerjoin(Channel, VideoDB.channel_id == Channel.channel_id)
                .outerjoin(
                    TranscriptSegmentDB,
                    EntityMentionDB.segment_id == TranscriptSegmentDB.id,
                )
                .where(mention_filter)
            )
            if lang_filter is not None:
                main_stmt = main_stmt.where(lang_filter)

            main_stmt = main_stmt.group_by(
                EntityMentionDB.video_id,
                VideoDB.title,
                Channel.title,
                VideoDB.channel_name_hint,
                VideoDB.upload_date,
            )

            main_result = await session.execute(main_stmt)
            video_rows = main_result.all()

            for row in video_rows:
                # Provenance comes from mention_source, not detection_method
                # (#172 / Feature 066): a rule_match mention found in a title or
                # description is a title/description association, not a
                # transcript one. Deriving 'transcript' from detection_method
                # mislabelled every title/description video as transcript. Manual
                # is reported by has_manual; tag is appended below. This mirrors
                # the shared resolver's source labelling, so this filter and the
                # entity's per-source breakdown agree (FR-016).
                sources_set: set[str] = {
                    ms
                    for ms in (row.mention_sources or [])
                    if ms in ("transcript", "title", "description")
                }
                if row.has_manual:
                    sources_set.add("manual")
                sources = sorted(sources_set)

                # T013: If this video is also in tag results, append "tag"
                if row.video_id in tag_video_ids and "tag" not in sources:
                    sources.append("tag")
                    sources.sort()

                # Previews and description context are NOT fetched here. Doing so
                # per video was an N+1 over the entity's ENTIRE video population
                # (a 20-item page still ran ~10k preview queries), which timed
                # out for high-volume entities (#269). They are fetched in Step 7
                # for the paginated page only. Sorting (Step 5) and the source
                # filter (Step 5b) need only the metadata below.
                results_dict[row.video_id] = {
                    "video_id": row.video_id,
                    "video_title": row.video_title,
                    "channel_name": row.channel_name,
                    "mention_count": row.mention_count,
                    "mentions": [],
                    "sources": sources,
                    "has_manual": bool(row.has_manual),
                    "first_mention_time": (
                        float(row.first_mention_time)
                        if row.first_mention_time is not None
                        else None
                    ),
                    "upload_date": (
                        row.upload_date.isoformat()
                        if row.upload_date is not None
                        else None
                    ),
                    "description_context": None,
                }

        # ------------------------------------------------------------------
        # Step 4: Fetch tag-only video details (T012)
        # ------------------------------------------------------------------
        tag_only_ids = tag_video_ids - transcript_video_ids
        if tag_only_ids:
            tag_meta_stmt = (
                select(
                    VideoDB.video_id,
                    VideoDB.title.label("video_title"),
                    func.coalesce(
                        Channel.title, VideoDB.channel_name_hint, "Unknown"
                    ).label("channel_name"),
                    VideoDB.upload_date,
                )
                .outerjoin(Channel, VideoDB.channel_id == Channel.channel_id)
                .where(VideoDB.video_id.in_(tag_only_ids))
            )
            tag_meta_result = await session.execute(tag_meta_stmt)
            tag_meta_rows = tag_meta_result.all()

            for row in tag_meta_rows:
                results_dict[row.video_id] = {
                    "video_id": row.video_id,
                    "video_title": row.video_title,
                    "channel_name": row.channel_name,
                    "mention_count": 0,
                    "mentions": [],
                    "sources": ["tag"],
                    "has_manual": False,
                    "first_mention_time": None,
                    "upload_date": (
                        row.upload_date.isoformat()
                        if row.upload_date is not None
                        else None
                    ),
                    "description_context": None,
                }

        # Feature 091: excluded videos must never appear, including on the
        # include_unavailable path (Step 3's detail query ignores the restricted
        # set). Unconditional, independent of availability.
        if excluded_video_ids:
            results_dict = {
                vid: row
                for vid, row in results_dict.items()
                if vid not in excluded_video_ids
            }

        # Availability (Feature 080, #252): drop rows for videos excluded above.
        # The transcript-detail query (Step 3) is driven by the mention filter, not
        # the restricted set, so it can populate results_dict with unavailable
        # videos; keep only those in the availability-restricted `all_video_ids` so
        # the listed/paginated rows match `total_count`.
        if not include_unavailable:
            results_dict = {
                vid: row for vid, row in results_dict.items() if vid in all_video_ids
            }

        # ------------------------------------------------------------------
        # Step 5: Sort — transcript-mention videos first, then tag-only (T014)
        # ------------------------------------------------------------------
        # Composite sort key: (has_transcript_mention DESC, mention_count DESC,
        # upload_date DESC)  — per research.md Decision 5
        def _sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
            has_transcript = (
                1
                if item["mention_count"] > 0
                or any(s in ("transcript", "manual") for s in item["sources"])
                else 0
            )
            return (
                has_transcript,
                item["mention_count"],
                item["upload_date"] or "",
            )

        sorted_results = sorted(results_dict.values(), key=_sort_key, reverse=True)

        # ------------------------------------------------------------------
        # Step 5b: Apply the provenance filter if provided (T064, FR-031;
        # multi-select union, Feature 066 US3). Empty means all sources.
        # ------------------------------------------------------------------
        wanted = set(source_filter) if source_filter else None
        if wanted is not None:
            sorted_results = [
                item for item in sorted_results if wanted & set(item["sources"])
            ]

        # ------------------------------------------------------------------
        # Step 6: Apply pagination to the merged, sorted results (T015)
        # ------------------------------------------------------------------
        filtered_total = len(sorted_results)
        paginated = sorted_results[offset : offset + limit]

        # ------------------------------------------------------------------
        # Step 7: Enrich the PAGE only — mention previews + description context
        # for the transcript videos on this page. Fetching these for every video
        # before pagination was an N+1 over the entity's whole population that
        # timed out for high-volume entities (#269); scoped to the ~20 returned
        # rows the cost is O(page).
        # ------------------------------------------------------------------
        for item in paginated:
            video_id = item["video_id"]
            if video_id not in transcript_video_ids:
                continue  # tag-only video has no transcript previews

            preview_stmt = (
                select(
                    EntityMentionDB.segment_id,
                    TranscriptSegmentDB.start_time,
                    EntityMentionDB.mention_text,
                )
                .join(
                    TranscriptSegmentDB,
                    EntityMentionDB.segment_id == TranscriptSegmentDB.id,
                )
                .outerjoin(
                    visible_names,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                )
                .where(
                    EntityMentionDB.entity_id == entity_id,
                    EntityMentionDB.video_id == video_id,
                    # Manual mentions have no transcript segment; the join drops
                    # them, and this keeps the preview transcript-only.
                    EntityMentionDB.detection_method != "manual",
                    # A recovered (asr_match) mention previews its real transcript
                    # snippet, consistent with it now counting as an association.
                    _mention_qualifies_as_association(visible_names),
                )
            )
            if language_code is not None:
                preview_stmt = preview_stmt.where(
                    language_code_matches(EntityMentionDB.language_code, language_code)
                )
            preview_stmt = preview_stmt.order_by(
                TranscriptSegmentDB.start_time.asc()
            ).limit(5)
            preview_result = await session.execute(preview_stmt)
            item["mentions"] = [
                {
                    "segment_id": p.segment_id,
                    "start_time": p.start_time,
                    "mention_text": p.mention_text,
                }
                for p in preview_result.all()
            ]

            # Description context, only when this video has a description mention.
            if "description" in item["sources"]:
                desc_ctx_stmt = (
                    select(EntityMentionDB.mention_context)
                    .where(
                        EntityMentionDB.entity_id == entity_id,
                        EntityMentionDB.video_id == video_id,
                        EntityMentionDB.mention_source == "description",
                        EntityMentionDB.mention_context.isnot(None),
                    )
                    .limit(1)
                )
                item["description_context"] = (
                    await session.execute(desc_ctx_stmt)
                ).scalar_one_or_none()

        return paginated, filtered_total if wanted is not None else total_count

    async def _excluded_video_ids(
        self, session: AsyncSession, entity_id: uuid.UUID
    ) -> set[str]:
        """Video ids manually excluded from ``entity_id`` (Feature 091).

        The set-shaped counterpart to :meth:`_without_exclusions` (which subtracts in
        SQL at the arms-union sites): the video-id-set readers
        (:meth:`get_entity_video_list`, :meth:`get_combined_video_count`) subtract this
        from their assembled sets, so their list/total match the association count and
        the ``/videos`` filter (FR-004).
        """
        return set(
            (
                await session.execute(
                    select(EntityVideoExclusionDB.video_id).where(
                        EntityVideoExclusionDB.entity_id == entity_id
                    )
                )
            )
            .scalars()
            .all()
        )

    def _without_exclusions(self, assoc_src: Subquery, out_name: str) -> Subquery:
        """Subtract manual entity↔video exclusions from an association selectable (Feature 091).

        THE single definition of the exclusion subtraction. Wraps any arms-union
        selectable that exposes ``entity_id`` and ``video_id`` (plus whatever else it
        carries) and removes every ``(entity_id, video_id)`` present in
        ``entity_video_exclusions`` via a **LEFT JOIN anti-join** (outer join on the
        pair, keep rows where the exclusion side ``IS NULL``). A correlated ``EXISTS``
        is deliberately NOT used — the count path forbids it (the #56 perf guard). It
        is applied at EVERY arms-union site — the entity filter, the association counts, and the
        co-occurrence shape — so all three honor exclusions identically and the filter
        and counts cannot drift (spec FR-004).

        NOTE: the arms union is (historically) assembled in three separate methods, not
        one shared selectable, so this helper is invoked at three call sites. It is the
        single *definition* of the subtraction even though there are three *call sites*;
        the Feature 091 plan carries the standing recommendation to unify the three
        builders so a future consumer inherits the subtraction automatically.

        Implemented as a **non-correlated LEFT JOIN anti-join** (not a correlated
        ``EXISTS``): the count path forbids correlated ``EXISTS`` (the #56 perf
        regression). The exclusion PK is one row per ``(entity_id, video_id)``, so the
        outer join is 1:0-or-1 and never multiplies association rows.
        """
        return (
            select(assoc_src)
            .outerjoin(
                EntityVideoExclusionDB,
                and_(
                    EntityVideoExclusionDB.entity_id == assoc_src.c.entity_id,
                    EntityVideoExclusionDB.video_id == assoc_src.c.video_id,
                ),
            )
            .where(EntityVideoExclusionDB.entity_id.is_(None))
            .subquery(out_name)
        )

    async def _tag_inclusive_association_arms(
        self,
        session: AsyncSession,
        entity_ids: list[uuid.UUID],
        evidence_scope: EvidenceScope,
    ) -> Subquery:
        """UNION ALL of the association arms for ``entity_ids``.

        Exposes ``(entity_id, video_id, mention_weight)`` -- the **single**
        association definition shared with :meth:`get_association_counts`
        (Feature 066), so the entity filter and the counts cannot drift
        (FR-005). One row per association event:

        - **mention arm** -- :meth:`_mention_assoc_stmt` (the visible-name /
          manual rule, #89), ``mention_weight = 1``. This is the count's own
          mention builder, adopted here so the filter's mention side matches the
          count by construction (research R6); it replaces the older
          ``entity_id IN (…)`` any-mention rule.
        - **canonical-tag arm** and **alias-tag arm** -- ``mention_weight = 0``,
          included **only at** ``EvidenceScope.ANY`` (FR-007). A tag is not
          transcript-strength evidence, so stricter scopes stay mention-only.

        ``mention_weight`` lets the qualification sum mention volume while tags
        contribute 0 (FR-006), with no second query.

        The alias-tag pairs are Python-normalised (:meth:`_alias_tag_pairs`; the
        #207 duplicate-normaliser trap keeps them out of SQL) and injected via
        **two** ``unnest`` **array binds** -- never a row-per-pair ``VALUES`` --
        so a heavy page's tens of thousands of pairs stay two binds and never
        approach asyncpg's 32,767 bind-parameter ceiling (mirrors
        :meth:`get_association_counts`).

        Because both the qualification (required-AND, in
        :meth:`build_entity_qualification_subquery`) and the exclusion
        (excluded-OR, in :meth:`build_entity_exclusion_subquery`) build their
        video set from this one selectable, they use the identical definition of
        "associated" by construction (FR-003).

        Parameters
        ----------
        session : AsyncSession
            Session used to fetch the alias-tag pairs (Python normalisation).
        entity_ids : list[uuid.UUID]
            The entities whose associations to assemble. Assumed already
            deduplicated by the caller.
        evidence_scope : EvidenceScope
            ``ANY`` includes the tag arms; ``TRANSCRIPT`` restricts the mention
            arm to ``_TRANSCRIPT_SCOPE_SOURCES`` and omits the tag arms.

        Returns
        -------
        Subquery
            ``assoc`` exposing ``entity_id``, ``video_id`` and
            ``mention_weight``.
        """
        mention_stmt = self._mention_assoc_stmt(entity_ids)
        if evidence_scope is EvidenceScope.TRANSCRIPT:
            mention_stmt = mention_stmt.where(
                EntityMentionDB.mention_source.in_(_TRANSCRIPT_SCOPE_SOURCES)
            )
        mention_sub = mention_stmt.subquery()
        arms: list[Any] = [
            select(
                mention_sub.c.entity_id.label("entity_id"),
                mention_sub.c.video_id.label("video_id"),
                literal(1).label("mention_weight"),
            )
        ]

        # Tag associations qualify only at the default ANY scope (FR-007); a tag
        # is not transcript-strength evidence.
        if evidence_scope is EvidenceScope.ANY:
            canonical_sub = self._canonical_tag_assoc_stmt(entity_ids).subquery()
            arms.append(
                select(
                    canonical_sub.c.entity_id.label("entity_id"),
                    canonical_sub.c.video_id.label("video_id"),
                    literal(0).label("mention_weight"),
                )
            )
            alias_pairs = await self._alias_tag_pairs(session, entity_ids)
            if alias_pairs:
                # Two array binds + unnest, NOT a row-per-pair VALUES: two binds
                # regardless of pair count keeps a heavy page under asyncpg's
                # 32,767 bind-parameter cap (mirrors get_association_counts).
                arms.append(
                    text(
                        "SELECT e AS entity_id, v AS video_id, "
                        "0 AS mention_weight "
                        "FROM unnest(:alias_entity_ids, :alias_video_ids) "
                        "AS t(e, v)"
                    )
                    .bindparams(
                        bindparam(
                            "alias_entity_ids",
                            value=[eid for eid, _ in alias_pairs],
                            type_=ARRAY(Uuid),
                        ),
                        bindparam(
                            "alias_video_ids",
                            value=[vid for _, vid in alias_pairs],
                            type_=ARRAY(String),
                        ),
                    )
                    .columns(entity_id=Uuid, video_id=String, mention_weight=Integer)
                )

        return self._without_exclusions(union_all(*arms).subquery("assoc_src"), "assoc")

    async def get_associated_video_ids(
        self, session: AsyncSession, entity_id: uuid.UUID
    ) -> set[str]:
        """Video ids associated with an entity through any arm (Feature 097).

        Wraps :meth:`build_entity_qualification_subquery` at ``ANY`` scope for a
        single entity — mention, canonical-tag, and alias-tag arms — so the
        footprint delta can subtract what a candidate's entity is already
        associated with (SC-008, no double-count).
        """
        subquery = await self.build_entity_qualification_subquery(
            session, [entity_id], EvidenceScope.ANY
        )
        result = await session.execute(select(subquery.c.video_id))
        return set(result.scalars().all())

    async def build_entity_qualification_subquery(
        self,
        session: AsyncSession,
        entity_ids: Sequence[uuid.UUID],
        evidence_scope: EvidenceScope = EvidenceScope.ANY,
    ) -> Subquery:
        """
        Build the qualification subquery for an entity intersection.

        Produces ``(video_id, total_mentions)`` for exactly those videos
        **associated with every** requested entity, where "associated" means the
        same thing the entity counts mean (Feature 066): a mention **or** a tag
        (canonical-tag or alias-tag) at the default ``ANY`` scope, mentions only
        at ``TRANSCRIPT`` (FR-001/FR-007). This is what makes the filter and
        :meth:`get_association_counts` agree for every entity (FR-002).

        The association set comes from :meth:`_tag_inclusive_association_arms`,
        the one selectable that also feeds the counts, so there is no parallel
        definition of "associated" to drift (FR-005).

        The ``count == filter`` parity (FR-002) assumes referential integrity
        between ``entity_mentions`` / ``video_tags`` and ``videos``:
        :meth:`get_association_counts` does not join ``videos`` (it counts
        association rows directly), whereas this subquery is joined to
        ``videos`` by the caller. A mention or video-tag row pointing at a
        ``video_id`` with no ``videos`` row would be counted but not returned,
        breaking the equality. FK constraints on those tables keep that from
        happening.

        ``total_mentions`` is ``SUM(mention_weight)`` -- mention-arm rows only,
        since tag arms carry weight 0 -- so a tag-only video scores 0 and the
        RELEVANCE sort ranks by mention volume alone (FR-006).

        Duplicate-safe by construction. The association arms hold multiple rows
        per ``(entity_id, video_id)`` by design -- across sources, and within a
        source. Qualification counts *distinct* entity ids, so row multiplicity
        can neither make a video qualify for an entity it is not associated with
        nor raise the bar for one it is (FR-003, FR-004).

        ``transcript_segments`` is deliberately NOT joined here. Joining it
        before pagination returns byte-identical results at roughly eight times
        the cost (research R1). Timestamps are fetched for the returned page
        only, by :meth:`get_page_entity_matches`.

        Parameters
        ----------
        session : AsyncSession
            Session used to fetch the Python-normalised alias-tag pairs.
        entity_ids : Sequence[uuid.UUID]
            Required entities. Deduplicated internally, so requesting the same
            entity twice is idempotent and does not raise the bar.
        evidence_scope : EvidenceScope
            Which associations qualify. ``ANY`` accepts mentions and tags;
            ``TRANSCRIPT`` restricts to transcript-sourced mentions (retaining
            every human-added mention, FR-020c) and excludes tags (FR-007).

        Returns
        -------
        Subquery
            Joinable subquery exposing ``video_id`` and ``total_mentions``.
        """
        distinct_ids = list(dict.fromkeys(entity_ids))
        assoc = await self._tag_inclusive_association_arms(
            session, distinct_ids, evidence_scope
        )
        return (
            select(
                assoc.c.video_id.label("video_id"),
                # SUM of the per-row weight = mention-arm row count (mention
                # VOLUME); tag rows weigh 0. Deliberately NOT a distinct count:
                # each mention row is a distinct event, and relevance ranks by
                # volume (FR-006, research R3).
                func.sum(assoc.c.mention_weight).label("total_mentions"),
            )
            .group_by(assoc.c.video_id)
            .having(func.count(distinct(assoc.c.entity_id)) == len(distinct_ids))
            .subquery()
        )

    async def build_entity_exclusion_subquery(
        self,
        session: AsyncSession,
        entity_ids: Sequence[uuid.UUID],
        evidence_scope: EvidenceScope = EvidenceScope.ANY,
    ) -> ScalarSelect[str]:
        """
        Build the set of video ids disqualified by an excluded-entity filter.

        A video **associated with any** of the excluded entities is
        disqualified, regardless of how many required entities it matches
        (FR-014). This is OR semantics, in deliberate contrast to the AND
        semantics of qualification.

        "Associated" is the **same** tag-inclusive definition qualification
        uses: the excluded-video set is the distinct ``video_id``\\ s in
        :meth:`_tag_inclusive_association_arms` for the excluded entities —
        a mention **or** a tag (canonical-tag or alias-tag) at the default
        ``ANY`` scope, mentions only at ``TRANSCRIPT`` (FR-003/FR-007). Both
        sides consuming that one selectable is what keeps them symmetric by
        construction: a video excluded by ``exclude_entity_id=E`` is exactly a
        video that ``entity_id=E`` would include, so no request can treat the
        same video as both associated and not-associated (the incoherence the
        old asymmetric definition risked).

        The evidence scope is applied symmetrically with qualification: under
        ``TRANSCRIPT``, tags do not disqualify (they are not transcript-strength
        evidence) and a mention whose text is not one of the entity's visible
        names does not disqualify, because it does not qualify on the other side
        either.

        Parameters
        ----------
        session : AsyncSession
            Session used to fetch the Python-normalised alias-tag pairs (via the
            shared association helper).
        entity_ids : Sequence[uuid.UUID]
            Excluded entities. Deduplicated internally.
        evidence_scope : EvidenceScope
            Which associations count as associating. Must match the scope used
            for qualification.

        Returns
        -------
        ScalarSelect[str]
            Scalar subquery of ``video_id`` suitable for ``notin_()``.
        """
        distinct_ids = list(dict.fromkeys(entity_ids))
        assoc = await self._tag_inclusive_association_arms(
            session, distinct_ids, evidence_scope
        )
        return select(assoc.c.video_id).distinct().scalar_subquery()

    async def build_cooccurrence_query(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
        limit: int = 12,
        evidence_scope: EvidenceScope = EvidenceScope.ANY,
        include_unavailable: bool = False,
    ) -> Select[Any]:
        """
        Return the statement for entities sharing the most videos with ``entity_id``.

        Powers the appears-with panel (US3). Computes co-occurrence over the ONE
        shared association definition — mention (visible-name/manual) ∪
        canonical-tag ∪ alias-tag — the entity counts and the ``/videos``
        intersection already use (Feature 080, FR-005), so a partner's
        ``shared_video_count`` equals the intersection's ``pagination.total`` for
        the same pair, scope, and availability setting (#321 / FR-024b). Before
        Feature 080 this read ``entity_mentions`` raw (no tags, no visible-name
        rule) and diverged.

        Two uses of the one rule: the subject's associated video set comes from
        :meth:`_subject_video_ids` (the entity-bounded arms for one entity), and
        the partner set from :meth:`_associations_in_video_set` (the video-set-
        anchored arms, unbounded by entity). Ranked by distinct shared videos,
        tiebroken by partner id so a bounded list is deterministic (R5).

        **Availability** is an explicit dimension (FR-006/FR-011): partners are
        restricted to the shared available-video predicate unless
        ``include_unavailable``, matching the ``/videos`` list default.

        Async because the subject video set and the inverted alias arm are
        prepared against the database; the returned statement is unexecuted, so
        tests can still inspect the tiebreak and the availability predicate
        (mirrors :meth:`build_entity_qualification_subquery`).

        Parameters
        ----------
        session : AsyncSession
            Session used to prepare the subject video set and alias pairs.
        entity_id : uuid.UUID
            The subject entity.
        limit : int
            Maximum partners to return.
        evidence_scope : EvidenceScope
            Which evidence counts as co-occurrence; must match the scope the
            surrounding view uses, or the panel and the intersection it opens
            will disagree (FR-024a).
        include_unavailable : bool
            When ``False`` (default) partners are counted over available videos
            only, matching the default video list; when ``True`` unavailable
            shared videos are included (FR-011).

        Returns
        -------
        Select[Any]
            The unexecuted ranking statement.
        """
        subject_video_ids = await self._subject_video_ids(
            session, entity_id, evidence_scope
        )
        if not subject_video_ids:
            return self._empty_cooccurrence_select()
        partner_assoc = await self._associations_in_video_set(
            session, subject_video_ids, evidence_scope
        )
        return self._build_cooccurrence_ranking(
            partner_assoc, entity_id, limit, include_unavailable
        )

    def _build_cooccurrence_ranking(
        self,
        partner_assoc: Subquery,
        subject_id: uuid.UUID,
        limit: int,
        include_unavailable: bool,
    ) -> Select[Any]:
        """Rank co-occurrence partners by distinct shared videos.

        Takes the video-set-anchored association relation (partner side),
        excludes the subject as its own partner, applies the shared availability
        predicate unless ``include_unavailable``, counts DISTINCT shared videos
        per partner, and orders by shared count descending with the partner-id
        tiebreak that makes the bounded list deterministic (R5 / FR-007). Pure
        statement construction so it stays inspectable without a database.
        """
        base = select(
            partner_assoc.c.entity_id.label("partner_id"),
            partner_assoc.c.video_id.label("video_id"),
        ).where(partner_assoc.c.entity_id != subject_id)
        if not include_unavailable:
            base = base.where(
                partner_assoc.c.video_id.in_(_available_video_id_subquery())
            )
        base_sub = base.subquery()
        grouped = (
            select(
                base_sub.c.partner_id,
                func.count(distinct(base_sub.c.video_id)).label("shared"),
            )
            .group_by(base_sub.c.partner_id)
            .subquery()
        )
        return (
            select(
                grouped.c.partner_id,
                grouped.c.shared,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
            )
            .join(NamedEntityDB, NamedEntityDB.id == grouped.c.partner_id)
            .order_by(grouped.c.shared.desc(), grouped.c.partner_id.asc())
            .limit(limit)
        )

    def _empty_cooccurrence_select(self) -> Select[Any]:
        """A well-formed co-occurrence statement that yields no rows.

        Returned when the subject entity has no associated videos under the
        scope — "nothing appears alongside this" is an answer, delivered as an
        empty set rather than a branch the caller must handle.
        """
        return select(
            NamedEntityDB.id.label("partner_id"),
            literal(0).label("shared"),
            NamedEntityDB.canonical_name,
            NamedEntityDB.entity_type,
        ).where(literal(False))

    async def get_cooccurring_entities(
        self,
        session: AsyncSession,
        *,
        entity_id: uuid.UUID,
        limit: int = 12,
        evidence_scope: EvidenceScope = EvidenceScope.ANY,
        include_unavailable: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Execute :meth:`build_cooccurrence_query` and shape the rows.

        The statement is built separately so it can be compiled and inspected;
        the ordering tiebreak that keeps a bounded list stable (R5) cannot be
        verified from returned rows -- Postgres happens to return small groups in
        ascending-id order whether or not the ``ORDER BY`` asks for it -- so the
        only way to assert it is to look at the statement.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        entity_id : uuid.UUID
            The subject entity.
        limit : int
            Maximum partners to return.
        evidence_scope : EvidenceScope
            Which evidence counts as co-occurrence.
        include_unavailable : bool
            Include unavailable shared videos when ``True`` (FR-011).

        Returns
        -------
        list[dict[str, Any]]
            Dicts with ``entity_id``, ``entity_type``, ``canonical_name``, and
            ``shared_video_count``.
        """
        stmt = await self.build_cooccurrence_query(
            session,
            entity_id,
            limit=limit,
            evidence_scope=evidence_scope,
            include_unavailable=include_unavailable,
        )
        result = await session.execute(stmt)
        return [
            {
                "entity_id": row.partner_id,
                "entity_type": row.entity_type,
                "canonical_name": row.canonical_name,
                "shared_video_count": row.shared,
            }
            for row in result
        ]

    async def get_page_entity_matches(
        self,
        session: AsyncSession,
        *,
        video_ids: Sequence[str],
        entity_ids: Sequence[uuid.UUID],
        evidence_scope: EvidenceScope = EvidenceScope.ANY,
    ) -> dict[str, list[dict[str, Any]]]:
        """
        Fetch per-entity evidence for the videos on the returned page only.

        This is the sole place ``transcript_segments`` is joined. Restricting
        it to the page (at most ``limit`` videos) rather than the full
        qualifying set is the 806 ms -> 98 ms optimization recorded in research
        R1, and the two steps must not be recombined.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : Sequence[str]
            Videos on the page being returned. Pass only the page.
        entity_ids : Sequence[uuid.UUID]
            Required entities, matching the qualification subquery.
        evidence_scope : EvidenceScope
            Must match the scope used for qualification, or counts will
            disagree with the set they describe.

        Returns
        -------
        dict[str, list[dict[str, Any]]]
            Keyed by ``video_id``. Each value holds one dict per required
            entity with ``entity_id``, ``entity_type``, ``canonical_name``,
            ``mention_count``, and ``first_timestamp`` (``None`` when the
            entity appears only in the title or description).
        """
        if not video_ids or not entity_ids:
            return {}

        ids = list(dict.fromkeys(entity_ids))

        # Count only mentions that qualify under the shared visible-name / manual
        # rule (#89), the SAME rule the relevance sort key uses
        # (``build_entity_qualification_subquery`` → ``_mention_assoc_stmt``). Before
        # this (#262), the displayed per-video ``mention_count`` counted *every*
        # ``entity_mentions`` row, so a video whose only mention was a non-visible-name
        # (ASR-noise) form displayed a higher count than its relevance contribution.
        visible_names = _visible_names_subquery(ids)

        stmt = (
            select(
                EntityMentionDB.video_id,
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
                func.count().label("mention_count"),
                func.min(TranscriptSegmentDB.start_time).label("first_timestamp"),
            )
            .join(NamedEntityDB, NamedEntityDB.id == EntityMentionDB.entity_id)
            # Outer join: segment_id is nullable, since title and description
            # mentions have no segment and therefore no timestamp.
            .outerjoin(
                TranscriptSegmentDB,
                TranscriptSegmentDB.id == EntityMentionDB.segment_id,
            )
            .outerjoin(
                visible_names,
                and_(
                    visible_names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                ),
            )
            .where(
                EntityMentionDB.video_id.in_(list(video_ids)),
                EntityMentionDB.entity_id.in_(ids),
                # Visible-name match OR manual — the qualifying-mention rule (#262).
                _mention_qualifies_as_association(visible_names),
            )
            .group_by(
                EntityMentionDB.video_id,
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
            )
        )

        if evidence_scope is EvidenceScope.TRANSCRIPT:
            stmt = stmt.where(
                EntityMentionDB.mention_source.in_(_TRANSCRIPT_SCOPE_SOURCES)
            )

        result = await session.execute(stmt)
        matches: dict[str, list[dict[str, Any]]] = {}
        for row in result:
            matches.setdefault(row.video_id, []).append(
                {
                    "entity_id": row.entity_id,
                    "entity_type": row.entity_type,
                    "canonical_name": row.canonical_name,
                    "mention_count": row.mention_count,
                    "first_timestamp": (
                        float(row.first_timestamp)
                        if row.first_timestamp is not None
                        else None
                    ),
                }
            )
        return matches

    # ── Canonical association resolver (Feature 066) ──────────────────────────
    #
    # One engine behind every association surface — entity list/detail counts,
    # the video panel, and the provenance filter — so the views cannot disagree.
    # `tag` is a derived label, never a stored mention_source (data-model I4).
    _PROVENANCE_SOURCES = ("manual", "transcript", "title", "description", "tag")

    def _mention_assoc_stmt(
        self,
        entity_ids: list[uuid.UUID] | None = None,
        video_ids: Sequence[str] | None = None,
    ) -> Select[Any]:
        """``(entity_id, video_id, source)`` for the mention associations.

        A non-manual mention counts only where its text matches one of the
        entity's visible names (canonical + non-ASR aliases, #89); a manual
        mention always counts and is labelled ``manual`` regardless of its
        stored source. One non-correlated relation, no per-row work.

        The SAME visible-name/manual rule serves two entry shapes (Feature 080,
        FR-005); the bounds are parameters, never a second definition:

        - **entity-bounded** (``entity_ids`` given): restricts the visible names
          and the mentions to those entities — the shape ``association_triples``,
          ``get_association_counts`` and ``_tag_inclusive_association_arms`` use.
        - **video-set-anchored** (``entity_ids`` is ``None``, ``video_ids``
          given): evaluates the visible-name rule for *every* entity over the
          mentions in that video set — the shape the co-occurrence partner side
          needs, where the partner entity is unknown in advance. The join stays
          per-row on ``entity_id`` + folded text, so a wider name set can only
          ever match a mention to its own entity (data-model INV-2), never a
          cross-entity association.
        """
        visible_names = _visible_names_subquery(entity_ids)

        source_label = case(
            (EntityMentionDB.detection_method == "manual", literal("manual")),
            else_=EntityMentionDB.mention_source,
        )
        stmt = (
            select(
                EntityMentionDB.entity_id.label("entity_id"),
                EntityMentionDB.video_id.label("video_id"),
                source_label.label("source"),
            )
            .outerjoin(
                visible_names,
                and_(
                    visible_names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                ),
            )
            .where(
                _mention_qualifies_as_association(visible_names),
            )
        )
        if entity_ids is not None:
            stmt = stmt.where(EntityMentionDB.entity_id.in_(entity_ids))
        if video_ids is not None:
            # ONE array bind, not one-param-per-id: a heavy subject's video set
            # must not approach asyncpg's 32,767-bind ceiling, and a constant
            # statement avoids churning the prepared-statement cache per page size.
            stmt = stmt.where(
                EntityMentionDB.video_id
                == any_(
                    bindparam(
                        "mention_video_ids",
                        value=list(video_ids),
                        type_=ARRAY(String),
                    )
                )
            )
        return stmt

    def _canonical_tag_assoc_stmt(
        self,
        entity_ids: list[uuid.UUID] | None = None,
        video_ids: Sequence[str] | None = None,
    ) -> Select[Any]:
        """``(entity_id, video_id, 'tag')`` for canonical-tag associations.

        entity → canonical_tag → tag_alias.raw_form → video_tags, all
        non-correlated joins. One definition of the canonical-tag rule, with
        parameterised bounds (Feature 080): ``entity_ids`` for the count/filter
        shape, ``video_ids`` for the co-occurrence video-set-anchored shape.
        """
        stmt = (
            select(
                CanonicalTagDB.entity_id.label("entity_id"),
                VideoTagDB.video_id.label("video_id"),
                literal("tag").label("source"),
            )
            .join(TagAliasDB, TagAliasDB.canonical_tag_id == CanonicalTagDB.id)
            .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
        )
        if entity_ids is not None:
            stmt = stmt.where(CanonicalTagDB.entity_id.in_(entity_ids))
        if video_ids is not None:
            # One array bind (see _mention_assoc_stmt) — bounded binds, stable SQL.
            stmt = stmt.where(
                VideoTagDB.video_id
                == any_(
                    bindparam(
                        "canonical_video_ids",
                        value=list(video_ids),
                        type_=ARRAY(String),
                    )
                )
            )
        return stmt

    async def _alias_tag_pairs(
        self, session: AsyncSession, ids: list[uuid.UUID]
    ) -> list[tuple[uuid.UUID, str]]:
        """``(entity_id, video_id)`` for alias-matched-tag associations.

        Normalisation runs in Python (``TagNormalizationService``) — it cannot
        move into SQL without reimplementing the normalizer, the #207
        duplicate-definition trap. Non-correlated: one alias fetch, one tag
        lookup, mapped back in Python. A normalised form may belong to more
        than one entity. Shared by the triple builder and the count aggregator.
        """
        alias_rows = (
            await session.execute(
                select(EntityAliasDB.entity_id, EntityAliasDB.alias_name).where(
                    EntityAliasDB.entity_id.in_(ids),
                )
            )
        ).all()
        normalizer = TagNormalizationService()
        form_to_entities: dict[str, set[uuid.UUID]] = {}
        for entity_id, alias_name in alias_rows:
            normalized = normalizer.normalize(alias_name)
            if normalized is not None:
                form_to_entities.setdefault(normalized, set()).add(entity_id)
        if not form_to_entities:
            return []
        pairs: list[tuple[uuid.UUID, str]] = []
        alias_tag_stmt = (
            select(TagAliasDB.normalized_form, VideoTagDB.video_id)
            .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
            .where(TagAliasDB.normalized_form.in_(list(form_to_entities)))
            .where(alias_on_live_tag())
            .distinct()
        )
        for norm, video_id in (await session.execute(alias_tag_stmt)).all():
            for entity_id in form_to_entities.get(norm, set()):
                pairs.append((entity_id, video_id))
        return pairs

    async def _subject_video_ids(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
        evidence_scope: EvidenceScope,
    ) -> list[str]:
        """Distinct video ids the subject entity is associated with (shared rule).

        Reuses :meth:`_tag_inclusive_association_arms` for the single subject
        entity, so the subject side of co-occurrence uses the SAME association
        definition as the intersection and the counts (FR-005). Cheap — one
        entity's arms.
        """
        assoc = await self._tag_inclusive_association_arms(
            session, [entity_id], evidence_scope
        )
        rows = (await session.execute(select(assoc.c.video_id).distinct())).all()
        return [row[0] for row in rows]

    async def _alias_tag_pairs_in_videos(
        self,
        session: AsyncSession,
        video_ids: Sequence[str],
    ) -> list[tuple[uuid.UUID, str]]:
        """Inverted alias-tag resolver anchored to a video set (Feature 080).

        The dual of :meth:`_alias_tag_pairs`: that one normalises a *known entity
        list's* aliases; this one has no entity bound (the co-occurrence partner
        is unknown in advance), so it inverts the lookup. The normalised tag
        forms present on the video set come from the DB
        (``tag_aliases.normalized_form`` is stored), then ALL non-ASR entity
        aliases are normalised in Python (``TagNormalizationService`` — the #207
        single-normaliser rule) and kept only where their form is present. One
        bounded Python pass over the alias table, no per-video work.
        """
        ids = list(video_ids)
        if not ids:
            return []
        # One pass over the video set's tags: (normalized_form, video_id). This
        # yields BOTH the present forms and the form→video mapping, so there is no
        # second join. One array bind for the video set (bind-ceiling safe).
        tag_rows = (
            await session.execute(
                select(TagAliasDB.normalized_form, VideoTagDB.video_id)
                .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
                .where(
                    VideoTagDB.video_id
                    == any_(
                        bindparam(
                            "alias_scan_video_ids",
                            value=ids,
                            type_=ARRAY(String),
                        )
                    )
                )
                .where(alias_on_live_tag())
                .distinct()
            )
        ).all()
        if not tag_rows:
            return []
        present_forms = {norm for norm, _ in tag_rows if norm is not None}
        # Normalise ALL entity aliases in Python (TagNormalizationService,
        # the #207 single-normaliser rule) and keep those whose form is present.
        alias_rows = (
            await session.execute(
                select(EntityAliasDB.entity_id, EntityAliasDB.alias_name)
            )
        ).all()
        normalizer = TagNormalizationService()
        form_to_entities: dict[str, set[uuid.UUID]] = {}
        for entity_id, alias_name in alias_rows:
            normalized = normalizer.normalize(alias_name)
            if normalized is not None and normalized in present_forms:
                form_to_entities.setdefault(normalized, set()).add(entity_id)
        if not form_to_entities:
            return []
        # Map matched forms back to videos using the rows already fetched.
        pairs: list[tuple[uuid.UUID, str]] = []
        for norm, video_id in tag_rows:
            for entity_id in form_to_entities.get(norm, set()):
                pairs.append((entity_id, video_id))
        return pairs

    async def _associations_in_video_set(
        self,
        session: AsyncSession,
        video_ids: Sequence[str],
        evidence_scope: EvidenceScope,
    ) -> Subquery:
        """``(entity_id, video_id)`` for every entity associated with a video in the set.

        The video-set-anchored dual of :meth:`_tag_inclusive_association_arms`
        (Feature 080): unbounded by entity, bounded by ``video_ids``. Built from
        the same three rule arms — mention (visible-name/manual), canonical-tag,
        and the inverted alias-tag resolver — under ``evidence_scope`` (tag arms
        only at ``ANY``, FR-007). Powers the co-occurrence partner side so it
        shares the one association definition (FR-005) rather than reading
        ``entity_mentions`` raw. The alias arm injects its Python-derived pairs
        via two ``unnest`` array binds, never a row-per-pair ``VALUES`` — two
        binds regardless of pair count stays under asyncpg's 32,767 ceiling.
        """
        ids = list(video_ids)
        mention_stmt = self._mention_assoc_stmt(video_ids=ids)
        if evidence_scope is EvidenceScope.TRANSCRIPT:
            mention_stmt = mention_stmt.where(
                EntityMentionDB.mention_source.in_(_TRANSCRIPT_SCOPE_SOURCES)
            )
        mention_sub = mention_stmt.subquery()
        arms: list[Any] = [
            select(
                mention_sub.c.entity_id.label("entity_id"),
                mention_sub.c.video_id.label("video_id"),
            )
        ]

        # Tag arms qualify only at the default ANY scope (FR-007); a tag is not
        # transcript-strength evidence. NOTE: this arm-assembly + scope-gating is
        # the dual of `_tag_inclusive_association_arms` — a 4th arm or a change to
        # scope-gating must be applied in BOTH (the rule expressions are shared,
        # but the two assemblers are parallel by construction).
        if evidence_scope is EvidenceScope.ANY:
            canonical_sub = self._canonical_tag_assoc_stmt(video_ids=ids).subquery()
            arms.append(
                select(
                    canonical_sub.c.entity_id.label("entity_id"),
                    canonical_sub.c.video_id.label("video_id"),
                )
            )
            alias_pairs = await self._alias_tag_pairs_in_videos(session, ids)
            if alias_pairs:
                arms.append(
                    text(
                        "SELECT e AS entity_id, v AS video_id "
                        "FROM unnest(:assoc_alias_entity_ids, :assoc_alias_video_ids) "
                        "AS t(e, v)"
                    )
                    .bindparams(
                        bindparam(
                            "assoc_alias_entity_ids",
                            value=[eid for eid, _ in alias_pairs],
                            type_=ARRAY(Uuid),
                        ),
                        bindparam(
                            "assoc_alias_video_ids",
                            value=[vid for _, vid in alias_pairs],
                            type_=ARRAY(String),
                        ),
                    )
                    .columns(entity_id=Uuid, video_id=String)
                )

        return self._without_exclusions(
            union_all(*arms).subquery("assoc_in_videos_src"), "assoc_in_videos"
        )

    async def association_triples(
        self,
        session: AsyncSession,
        entity_ids: Sequence[uuid.UUID],
    ) -> list[tuple[uuid.UUID, str, str]]:
        """`(entity_id, video_id, source)` for every association of these entities.

        Batched over a page of entities: a fixed number of queries, never
        per-row, and free of correlated subqueries (research.md query-shape
        hazards — correlated EXISTS and join-before-paginate have both regressed
        this repo). ``source`` is one of ``_PROVENANCE_SOURCES``.

        Keyed on ``video_id``, from which per-channel provenance is derivable, so
        a future false-positive-remediation feature can consume these triples and
        join channels without re-plumbing (FR-013). This is the shared hook point
        for the count aggregator, the video panel, and the provenance filter.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_ids : Sequence[uuid.UUID]
            The page of entities to resolve. Empty input returns ``[]``.

        Returns
        -------
        list[tuple[uuid.UUID, str, str]]
            ``(entity_id, video_id, source)`` triples, deduplicated per query but
            possibly repeating a (entity, video) across sources — that is the
            point, since a video may be reached through more than one source.
        """
        if not entity_ids:
            return []
        ids = list(entity_ids)
        triples: list[tuple[uuid.UUID, str, str]] = []

        # Mention triples (visible-name / manual rule) and canonical-tag triples
        # come from the shared path builders; `.distinct()` collapses the join
        # fan-out on the projected tuple, not on a pre-aggregated count.
        for row in (
            await session.execute(self._mention_assoc_stmt(ids).distinct())
        ).all():
            triples.append((row.entity_id, row.video_id, row.source))

        for row in (
            await session.execute(self._canonical_tag_assoc_stmt(ids).distinct())
        ).all():
            triples.append((row.entity_id, row.video_id, "tag"))

        # Alias-matched-tag triples: normalisation is Python-side (#207 trap),
        # so this path yields (entity_id, video_id) pairs rather than a SELECT.
        for entity_id, video_id in await self._alias_tag_pairs(session, ids):
            triples.append((entity_id, video_id, "tag"))

        # Feature 091: subtract manual (entity, video) exclusions so this shared
        # hook point (count aggregator / video panel / provenance filter) cannot
        # silently inherit the drift. Done in Python since the alias arm is already
        # Python-side; the exclusion set is small and bounded by `ids`.
        excluded_pairs: set[tuple[uuid.UUID, str]] = {
            (row.entity_id, row.video_id)
            for row in (
                await session.execute(
                    select(
                        EntityVideoExclusionDB.entity_id,
                        EntityVideoExclusionDB.video_id,
                    ).where(EntityVideoExclusionDB.entity_id.in_(ids))
                )
            ).all()
        }
        if excluded_pairs:
            triples = [t for t in triples if (t[0], t[1]) not in excluded_pairs]

        return triples

    @staticmethod
    def pair_qualifying_mentions(entity_ids: Sequence[uuid.UUID]) -> Select[Any]:
        """The entities' qualifying positioned mentions: the passage panel's ONE source (Feature 118).

        Every reader of mentions behind the passage panel (a co-mention's interval end, the
        highlighted mention, the farther-apart list) goes through this SELECT, so none can use a
        mention the shared rule rejects. A proximity record only proves that ONE mention of each
        entity in its segments qualified; the same entity can carry a rejected mention in the same
        segment. Applies ``positioned_transcript_mention_qualifies`` and the manual (entity, video)
        exclusions, as the measurement does.

        Columns: the mention's identity and text (``entity_id`` … ``detection_method``), its start
        segment's ``start_time`` and ``sequence_number``, and its END (``end_time``,
        ``end_sequence_number``): the end segment's when the mention spans segments, else its own.

        Returned as a SELECT so each caller narrows it (``.where(...)`` on ``EntityMentionDB``
        columns) before it runs: two hub entities carry tens of thousands of mentions, and the
        planner cannot estimate the visible-name join, so an unnarrowed set reused per row goes
        quadratic. No DISTINCT: the visible names are a UNION (one row per entity and folded name)
        and exclusions are unique per (entity, video), so the joins cannot duplicate a mention.
        """
        visible_names = _visible_names_subquery(list(entity_ids))
        start = aliased(TranscriptSegmentDB, name="mention_start")
        end = aliased(TranscriptSegmentDB, name="mention_end")
        excluded = aliased(EntityVideoExclusionDB, name="excluded")
        return (
            select(
                EntityMentionDB.entity_id,
                EntityMentionDB.video_id,
                EntityMentionDB.language_code,
                EntityMentionDB.segment_id,
                EntityMentionDB.end_segment_id,
                EntityMentionDB.mention_text,
                EntityMentionDB.match_start,
                EntityMentionDB.match_end,
                EntityMentionDB.detection_method,
                start.start_time.label("start_time"),
                start.sequence_number.label("sequence_number"),
                func.coalesce(end.end_time, start.end_time).label("end_time"),
                func.coalesce(end.sequence_number, start.sequence_number).label(
                    "end_sequence_number"
                ),
            )
            .join(
                start,
                and_(
                    start.id == EntityMentionDB.segment_id,
                    start.language_code == EntityMentionDB.language_code,
                ),
            )
            .outerjoin(
                end,
                and_(
                    end.id == EntityMentionDB.end_segment_id,
                    end.language_code == EntityMentionDB.language_code,
                ),
            )
            .outerjoin(
                visible_names,
                and_(
                    visible_names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                ),
            )
            .outerjoin(
                excluded,
                and_(
                    excluded.entity_id == EntityMentionDB.entity_id,
                    excluded.video_id == EntityMentionDB.video_id,
                ),
            )
            .where(
                EntityMentionDB.entity_id.in_(list(entity_ids)),
                positioned_transcript_mention_qualifies(EntityMentionDB, visible_names),
                excluded.entity_id.is_(None),
            )
        )

    async def has_qualifying_transcript_mention(
        self, session: AsyncSession, entity_id: uuid.UUID
    ) -> bool:
        """Whether the entity has any transcript mention the shared rule counts as evidence.

        Read through :meth:`pair_qualifying_mentions`, so an entity whose positioned mentions
        are all excluded, or none reads as a visible name, has none. The graph layer uses it to
        say "no transcript evidence" rather than "not computed" (Feature 123, FR-027).
        """
        found = await session.execute(
            EntityMentionRepository.pair_qualifying_mentions([entity_id]).limit(1)
        )
        return found.first() is not None

    async def passage_texts(
        self,
        session: AsyncSession,
        *,
        entity_lo: uuid.UUID,
        entity_hi: uuid.UUID,
        moments: Sequence[tuple[str, str, int, int]],
    ) -> dict[tuple[str, str, int, int], PassageText]:
        """Rendered parts of one page of passage moments, in a fixed number of queries (Feature 118).

        ``moments`` are ``(video_id, language_code, segment_lo_id, segment_hi_id)``: a passage's
        closest co-mention, in the canonical pair order. For each, returns the two mentions (from
        :meth:`pair_qualifying_mentions`, so a rejected mention is never highlighted; the lowest
        offset when an entity has several qualifying mentions in a segment) and the segments to
        show: each mention's start and end segment, plus the segment after each mention's end as
        context (FR-003), so at most six per moment; empty-text segments are skipped.
        """
        if not moments:
            return {}
        video_ids = sorted({m[0] for m in moments})
        segment_ids = sorted({m[2] for m in moments} | {m[3] for m in moments})
        qm = (
            self.pair_qualifying_mentions([entity_lo, entity_hi])
            .where(
                EntityMentionDB.video_id.in_(video_ids),
                EntityMentionDB.segment_id.in_(segment_ids),
            )
            .subquery("pair_qualifying_mentions")
        )
        # (entity, start segment) -> the lowest-offset qualifying mention there, with its end
        # sequence number (a name split across a segment boundary ends in a later segment).
        chosen: dict[tuple[uuid.UUID, int], tuple[_EvMention, int]] = {}
        for row in (
            await session.execute(
                select(qm).order_by(
                    qm.c.entity_id,
                    qm.c.segment_id,
                    func.coalesce(qm.c.match_start, -1),
                    qm.c.mention_text,
                )
            )
        ).all():
            key = (row.entity_id, row.segment_id)
            if key in chosen:
                continue
            chosen[key] = (
                _EvMention(
                    row.entity_id,
                    row.video_id,
                    row.language_code,
                    row.segment_id,
                    row.end_segment_id,
                    row.mention_text,
                    row.match_start,
                    row.match_end,
                    row.detection_method,
                    row.sequence_number,
                    float(row.start_time),
                ),
                int(row.end_sequence_number),
            )

        # (video, language) -> sequence numbers to show, and which of them are context.
        wanted: dict[tuple[str, str], set[int]] = {}
        context: dict[tuple[str, str], set[int]] = {}
        resolved: dict[
            tuple[str, str, int, int],
            tuple[tuple[_EvMention, int], tuple[_EvMention, int]],
        ] = {}
        for moment in moments:
            video_id, language_code, seg_lo, seg_hi = moment
            lo_end = chosen.get((entity_lo, seg_lo))
            hi_end = chosen.get((entity_hi, seg_hi))
            if lo_end is None or hi_end is None:
                continue  # unreachable while records and the shared rule agree
            resolved[moment] = (lo_end, hi_end)
            scope = (video_id, language_code)
            for m, end_seq in (lo_end, hi_end):
                wanted.setdefault(scope, set()).update({m.sequence_number, end_seq})
                context.setdefault(scope, set()).add(end_seq + 1)
        if not resolved:
            return {}

        # One predicate per (video, language), so each seeks the (video_id, language_code, ...)
        # segment index; a row-value IN over (video, language, sequence) cannot use an index and
        # was measured at 2.5 s on a dense page.
        per_scope = [
            and_(
                TranscriptSegmentDB.video_id == video_id,
                TranscriptSegmentDB.language_code == language_code,
                TranscriptSegmentDB.sequence_number.in_(
                    sorted(seqs | context[(video_id, language_code)])
                ),
            )
            for (video_id, language_code), seqs in wanted.items()
        ]
        segments: dict[tuple[str, str, int], tuple[int, float, str]] = {}
        for row in (
            await session.execute(
                select(
                    TranscriptSegmentDB.video_id,
                    TranscriptSegmentDB.language_code,
                    TranscriptSegmentDB.sequence_number,
                    TranscriptSegmentDB.id,
                    TranscriptSegmentDB.start_time,
                    _effective_segment_text(TranscriptSegmentDB).label("text"),
                ).where(or_(*per_scope))
            )
        ).all():
            segments[(row.video_id, row.language_code, row.sequence_number)] = (
                row.id,
                float(row.start_time),
                row.text or "",
            )

        result: dict[tuple[str, str, int, int], PassageText] = {}
        for moment, ((m_lo, lo_end_seq), (m_hi, hi_end_seq)) in resolved.items():
            video_id, language_code, _, _ = moment
            # Each mention's start and end segment (a name split across a boundary), plus the
            # segment after each mention as context: at most six segments.
            shown = {
                m_lo.sequence_number,
                lo_end_seq,
                m_hi.sequence_number,
                hi_end_seq,
            }
            after = {lo_end_seq + 1, hi_end_seq + 1} - shown
            parts: list[PassageSegment] = []
            for seq in sorted(shown | after):
                found = segments.get((video_id, language_code, seq))
                if found is None or not found[2].strip():
                    continue
                segment_id, start_time, text = found
                parts.append(
                    PassageSegment(
                        segment_id=segment_id,
                        sequence_number=seq,
                        start_time=start_time,
                        text=text,
                        is_context=seq in after,
                    )
                )
            if not parts:
                # Every shown segment has empty text: still render the moment, or the passage
                # it belongs to would vanish while the counts include it.
                parts = [
                    PassageSegment(
                        segment_id=m_lo.segment_id,
                        sequence_number=m_lo.sequence_number,
                        start_time=min(m_lo.start_time, m_hi.start_time),
                        text="…",
                    )
                ]
            result[moment] = PassageText(
                mention_lo=self._mention_ref(m_lo),
                mention_hi=self._mention_ref(m_hi),
                segments=parts,
            )
        return result

    async def pair_mention_starts(
        self, session: AsyncSession, *, entity_a: uuid.UUID, entity_b: uuid.UUID
    ) -> list[tuple[uuid.UUID, str, str, float]]:
        """``(entity_id, video_id, language_code, start_time)`` of both entities' qualifying
        mentions, in the transcripts where both are positioned (Feature 118).

        Answers "where are both spoken" (FR-010, FR-015b: qualifying mentions of both in one
        transcript language) and gives the farther-apart list its nearest moments, from one read.
        Narrowed BEFORE the shared rule runs to the scopes holding positioned mentions of both
        (:func:`co_positioned_scopes`), so two hub entities are not scanned in full, and with no
        bind list that could grow with the library.
        """
        qualifying = (
            self.pair_qualifying_mentions([entity_a, entity_b])
            .where(
                tuple_(EntityMentionDB.video_id, EntityMentionDB.language_code).in_(
                    co_positioned_scopes(entity_a, entity_b)
                )
            )
            .subquery("pair_qualifying_mentions")
        )
        rows = await session.execute(
            select(
                qualifying.c.entity_id,
                qualifying.c.video_id,
                qualifying.c.language_code,
                qualifying.c.start_time,
            )
        )
        return [
            (r.entity_id, r.video_id, r.language_code, float(r.start_time))
            for r in rows.all()
        ]

    @staticmethod
    def non_transcript_basis(
        triples: list[tuple[uuid.UUID, str, str]],
        entity_a: uuid.UUID,
        entity_b: uuid.UUID,
    ) -> NonTranscriptBasis | None:
        """Name the source of a non-transcript co-occurring video, if any (FR-012)."""
        a_src: dict[str, set[str]] = {}
        b_src: dict[str, set[str]] = {}
        for eid, vid, src in triples:
            tgt = a_src if eid == entity_a else b_src if eid == entity_b else None
            if tgt is not None:
                tgt.setdefault(src, set()).add(vid)
        candidates: tuple[NonTranscriptBasis, ...] = (
            "title",
            "description",
            "tag",
            "manual",
        )
        for src in candidates:
            if a_src.get(src, set()) & b_src.get(src, set()):
                return src
        return None

    @staticmethod
    async def video_titles(
        session: AsyncSession, video_ids: list[str]
    ) -> dict[str, tuple[str | None, str | None]]:
        """(video_title, channel_title) for the page's videos, in one bounded query (≤ limit)."""
        if not video_ids:
            return {}
        rows = (
            await session.execute(
                select(
                    VideoDB.video_id,
                    VideoDB.title,
                    Channel.title.label("channel_title"),
                )
                .outerjoin(Channel, Channel.channel_id == VideoDB.channel_id)
                .where(VideoDB.video_id.in_(video_ids))
            )
        ).all()
        return {r.video_id: (r.title, r.channel_title) for r in rows}

    @staticmethod
    def _mention_ref(m: _EvMention) -> MentionRef:
        return MentionRef(
            segment_id=m.segment_id,
            end_segment_id=m.end_segment_id,
            language_code=m.language_code,
            sequence_number=m.sequence_number,
            start_time=m.start_time,
            mention_text=m.mention_text,
            match_start=m.match_start,
            match_end=m.match_end,
            detection_method=m.detection_method,
        )

    async def get_association_counts(
        self,
        session: AsyncSession,
        entity_ids: Sequence[uuid.UUID],
        include_unavailable: bool = False,
    ) -> dict[uuid.UUID, AssociationCount]:
        """Distinct-video association count + per-source breakdown, per entity.

        The single definition the entity list and detail both consume, so they
        cannot disagree (FR-001/FR-002). ``total`` is distinct videos across all
        sources — repetition of a name within one field never inflates it
        (FR-003) — and the per-source parts need not sum to ``total`` because a
        video reached through two sources counts once in ``total`` and in each
        contributing source.

        **Availability** (Feature 080, #252/FR-004): counts are restricted to the
        shared available-video predicate unless ``include_unavailable``, so a
        count never exceeds the default (available-only) video list for the same
        entity. The restriction is applied to both ``total`` and every
        ``by_source`` part. Default ``False`` matches the video list default.

        Every requested entity is present in the result, all-zero when it has no
        associations, so a caller iterating a page never hits a missing key.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_ids : Sequence[uuid.UUID]
            The page of entities to count.
        include_unavailable : bool
            When ``False`` (default) count available videos only; when ``True``
            include unavailable associated videos (FR-011).

        Returns
        -------
        dict[uuid.UUID, AssociationCount]
            One entry per requested entity.
        """
        ids = list(entity_ids)

        def _zero() -> AssociationCount:
            return AssociationCount(
                total=0,
                by_source=AssociationSourceBreakdown(
                    manual=0, transcript=0, title=0, description=0, tag=0
                ),
            )

        counts: dict[uuid.UUID, AssociationCount] = {eid: _zero() for eid in ids}
        if not ids:
            return counts

        # The distinct-video counting happens in Postgres, not Python: the two
        # SQL paths and the Python-derived alias pairs are UNION ALLed and the
        # totals computed with COUNT(DISTINCT video_id) — so a heavy entity's
        # thousands of association rows never cross into Python (only the one
        # aggregated row per entity does). `total` is the union across all
        # sources; each `by_source` part is that source's distinct videos, so
        # the parts need not sum to `total` (a video reached two ways counts
        # once in each and once in the total).
        arms: list[Any] = [
            self._mention_assoc_stmt(ids),
            self._canonical_tag_assoc_stmt(ids),
        ]
        alias_pairs = await self._alias_tag_pairs(session, ids)
        if alias_pairs:
            # Inject the Python-derived alias pairs via two array binds and
            # ``unnest``, NOT a row-per-pair VALUES literal: a heavy page yields
            # tens of thousands of pairs, and three binds each would blow past
            # asyncpg's 32,767 bind-parameter ceiling. Two arrays is two binds
            # regardless of pair count. Expressed as text() because SQLAlchemy's
            # table_valued() does not render the column-alias list for a
            # multi-argument unnest (unnest(a, b) AS t(col1, col2)).
            alias_arm = (
                text(
                    "SELECT e AS entity_id, v AS video_id, 'tag' AS source "
                    "FROM unnest(:alias_entity_ids, :alias_video_ids) AS t(e, v)"
                )
                .bindparams(
                    bindparam(
                        "alias_entity_ids",
                        value=[eid for eid, _ in alias_pairs],
                        type_=ARRAY(Uuid),
                    ),
                    bindparam(
                        "alias_video_ids",
                        value=[vid for _, vid in alias_pairs],
                        type_=ARRAY(String),
                    ),
                )
                .columns(entity_id=Uuid, video_id=String, source=String)
            )
            arms.append(alias_arm)

        assoc = self._without_exclusions(
            union_all(*arms).subquery("assoc_src"), "assoc"
        )
        count_stmt = select(
            assoc.c.entity_id,
            func.count(distinct(assoc.c.video_id)).label("total"),
            *[
                func.count(distinct(assoc.c.video_id))
                .filter(assoc.c.source == src)
                .label(src)
                for src in self._PROVENANCE_SOURCES
            ],
        ).group_by(assoc.c.entity_id)

        # Availability dimension (#252/FR-004): count available videos only unless
        # the caller asked for unavailable, using the ONE shared predicate. Applied
        # before the GROUP BY, so it restricts `total` and every `by_source` part.
        if not include_unavailable:
            count_stmt = count_stmt.where(
                assoc.c.video_id.in_(_available_video_id_subquery())
            )

        for row in (await session.execute(count_stmt)).all():
            counts[row.entity_id] = AssociationCount(
                total=row.total,
                by_source=AssociationSourceBreakdown(
                    manual=row.manual,
                    transcript=row.transcript,
                    title=row.title,
                    description=row.description,
                    tag=row.tag,
                ),
            )
        return counts

    async def get_channel_entity_rankings(
        self,
        session: AsyncSession,
        channel_id: str,
    ) -> list[ChannelEntityRankingRow]:
        """Entities on a channel, ranked by distinctiveness (Feature 070 / #171).

        Returns one :class:`ChannelEntityRankingRow` per entity associated with
        any of the channel's videos, ordered: the share-ranked group
        (``channel_video_count >= 2``) by ``share`` descending — tie-broken by
        ``channel_video_count`` desc, then ``corpus_video_count`` asc (rarer
        wins), then display name — followed by the "also appears" group
        (``channel_video_count == 1``) by display name (FR-002/FR-008).

        "Associated" is the **single** Feature 066 definition: a mention (the
        visible-name / manual rule, #89) or a tag (canonical-tag or alias-tag) at
        ``ANY`` scope. Both the channel count and the corpus denominator are
        derived from that one definition — the shared association arms
        (:meth:`_tag_inclusive_association_arms`). The corpus denominator counts
        association videos regardless of availability, so it equals the
        **all-videos basis** ``get_association_counts(..., include_unavailable=True).total``
        by construction. (Feature 080 made ``get_association_counts`` default to
        available-only for #252, so the *default* count is ≤ this corpus for an
        entity with unavailable videos; the corpus and the pinned
        ``/videos?channel_id=&entity_id=&include_unavailable=true`` filter stay in
        step because both use the same arms and the same all-videos basis.)

        Query shape (research R2): channel video ids are resolved once; a superset
        of candidate entity ids is discovered through the three association paths
        (over-inclusion is safe — an entity that does not actually appear on the
        channel gets ``channel_video_count == 0`` and is dropped). The channel
        count and the corpus denominator are then computed in **one** set-based
        pass over the arms via a conditional aggregate
        (``COUNT(DISTINCT video_id) FILTER (WHERE <on this channel>)`` for the
        channel count, plain ``COUNT(DISTINCT video_id)`` for the corpus) — no
        second corpus-wide counts query, no correlated subquery, no
        join-before-paginate. The small per-entity result set is scored and
        sorted in Python. (The separate ``get_association_counts`` call this
        previously made dominated latency on entity-dense channels; folding it
        into the same aggregate is the SC-007 optimization — see research R4.)

        Parameters
        ----------
        session : AsyncSession
            The database session.
        channel_id : str
            The channel whose entities to rank.

        Returns
        -------
        list[ChannelEntityRankingRow]
            Ranked rows; empty when the channel has no videos or no associated
            entities. The caller (endpoint) handles the unknown-channel 404.
        """
        # 1. Resolve the channel's video ids (all-videos basis — no availability
        #    filter; FR-003).
        channel_video_ids = list(
            (
                await session.execute(
                    select(VideoDB.video_id).where(VideoDB.channel_id == channel_id)
                )
            ).scalars()
        )
        if not channel_video_ids:
            return []

        # Bind the channel's video-id list as a single Postgres array + ``unnest``
        # rather than one bind per id. Mirrors the arms' own workaround
        # (:meth:`_tag_inclusive_association_arms`) so even a very large channel
        # stays a single bind and never approaches asyncpg's 32,767
        # bind-parameter ceiling. Used at all four channel-video filter sites.
        # ``col`` is a video-id column expression (an ORM attribute or a subquery
        # column); typed ``Any`` to accept both, matching this file's convention
        # for SQLAlchemy expression internals.
        def _in_channel_videos(col: Any) -> Any:
            return col.in_(
                select(
                    func.unnest(
                        bindparam(
                            "channel_video_ids",
                            value=channel_video_ids,
                            type_=ARRAY(String),
                            unique=True,
                        )
                    )
                )
            )

        # 2. Discover a SUPERSET of the entity ids associated with those videos,
        #    via the same three association paths the resolver uses. Over-inclusion
        #    is safe: step 3 recomputes the exact channel count through the shared
        #    arms and drops anything that does not actually qualify.
        candidate_ids: set[uuid.UUID] = set()

        # 2a. mention-path candidates. The visible-name rule (#89) is applied for
        #     real in step 3; this any-mention scan is deliberately a superset.
        candidate_ids.update(
            (
                await session.execute(
                    select(distinct(EntityMentionDB.entity_id)).where(
                        _in_channel_videos(EntityMentionDB.video_id)
                    )
                )
            ).scalars()
        )

        # 2b. canonical-tag-path candidates. ``CanonicalTag.entity_id`` is nullable
        #     (unlinked tags), so drop NULLs even though the WHERE excludes them.
        candidate_ids.update(
            eid
            for eid in (
                await session.execute(
                    select(distinct(CanonicalTagDB.entity_id))
                    .join(TagAliasDB, TagAliasDB.canonical_tag_id == CanonicalTagDB.id)
                    .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
                    .where(
                        _in_channel_videos(VideoTagDB.video_id),
                        CanonicalTagDB.entity_id.is_not(None),
                    )
                )
            ).scalars()
            if eid is not None
        )

        # 2c. alias-tag-path candidates. Normalisation is Python-side (the #207
        #     duplicate-normaliser trap — the stored ``alias_name_normalized`` is
        #     the ENTITY normaliser's output, not the TAG normaliser's, so it must
        #     not be relied on here). Collect the channel's tag normalized_forms,
        #     then keep entities whose non-ASR alias normalises into that set.
        #     Note: the channel_forms query IS channel-scoped, but the alias fetch
        #     below scans the whole (non-ASR) entity_aliases table — its cost is
        #     O(total aliases), not O(channel size). Cheap at current corpus size
        #     (~1.7k rows); revisit if the alias table grows large (perf T019).
        channel_forms = set(
            (
                await session.execute(
                    select(distinct(TagAliasDB.normalized_form))
                    .join(VideoTagDB, VideoTagDB.tag == TagAliasDB.raw_form)
                    .where(_in_channel_videos(VideoTagDB.video_id))
                    .where(alias_on_live_tag())
                )
            ).scalars()
        )
        if channel_forms:
            normalizer = TagNormalizationService()
            alias_rows = (
                await session.execute(
                    select(EntityAliasDB.entity_id, EntityAliasDB.alias_name)
                )
            ).all()
            for entity_id, alias_name in alias_rows:
                normalized = normalizer.normalize(alias_name)
                if normalized is not None and normalized in channel_forms:
                    candidate_ids.add(entity_id)

        if not candidate_ids:
            return []

        # 3. Compute BOTH the channel count and the corpus denominator in ONE pass
        #    over the shared association arms. The arms hold every candidate's
        #    associations corpus-wide (they are filtered by entity_id, NOT by
        #    channel), so a conditional aggregate yields the channel count (rows
        #    restricted to the channel's videos) and the corpus count (all rows) at
        #    once — the corpus count equals the all-videos basis
        #    ``get_association_counts(..., include_unavailable=True).total`` by
        #    construction (same arms, same COUNT(DISTINCT video_id); the default
        #    count is available-only since Feature 080/#252), so FR-004 and the
        #    ``corpus >= channel`` invariant hold, and the separate, corpus-wide
        #    counts query is avoided (it dominated the latency on large channels).
        assoc = await self._tag_inclusive_association_arms(
            session, list(candidate_ids), EvidenceScope.ANY
        )
        channel_pred = _in_channel_videos(assoc.c.video_id)
        counts_stmt = select(
            assoc.c.entity_id.label("entity_id"),
            func.count(distinct(assoc.c.video_id))
            .filter(channel_pred)
            .label("channel_video_count"),
            func.count(distinct(assoc.c.video_id)).label("corpus_video_count"),
        ).group_by(assoc.c.entity_id)
        # (entity_id -> (channel_count, corpus_count)); keep only entities that
        # actually appear on the channel (discovery over-includes by design).
        counts: dict[uuid.UUID, tuple[int, int]] = {
            row.entity_id: (row.channel_video_count, row.corpus_video_count)
            for row in (await session.execute(counts_stmt)).all()
            if row.channel_video_count > 0
        }
        if not counts:
            return []

        surviving_ids = list(counts)

        # 4. Display fields for the surviving entities.
        display: dict[uuid.UUID, tuple[str, str]] = {
            row.id: (row.canonical_name, row.entity_type)
            for row in (
                await session.execute(
                    select(
                        NamedEntityDB.id,
                        NamedEntityDB.canonical_name,
                        NamedEntityDB.entity_type,
                    ).where(NamedEntityDB.id.in_(surviving_ids))
                )
            ).all()
        }

        # 5. Build rows + share; floor + tie-break in Python over the small set.
        rows: list[ChannelEntityRankingRow] = []
        for eid, (ch_count, corpus_total) in counts.items():
            name, etype = display[eid]
            rows.append(
                ChannelEntityRankingRow(
                    entity_id=eid,
                    display_name=name,
                    entity_type=etype,
                    channel_video_count=ch_count,
                    corpus_video_count=corpus_total,
                    share=ch_count / corpus_total,
                    is_ranked=ch_count >= 2,
                )
            )

        # Ordering (data-model): ranked group first, by share desc, tie-break
        # channel desc -> corpus asc -> display name; then the "also appears"
        # group (channel == 1), by display name. The uniform key keeps the
        # also-appears constants (share/corpus terms) from perturbing its order.
        def _sort_key(r: ChannelEntityRankingRow) -> tuple[int, float, int, int, str]:
            return (
                0 if r.is_ranked else 1,
                -r.share if r.is_ranked else 0.0,
                -r.channel_video_count,
                r.corpus_video_count if r.is_ranked else 0,
                r.display_name,
            )

        rows.sort(key=_sort_key)
        return rows

    async def _visible_name_mention_entity_ids(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str | None = None,
    ) -> set[uuid.UUID]:
        """Entities with a *visible-name* (or manual) mention on this video.

        Mirrors the entity-detail membership rule (``get_entity_video_list``): a
        non-manual mention counts only where its text matches one of the entity's
        visible names — canonical name or non-ASR alias, the #89 rule — while a
        manual mention always counts. Applying the identical rule here is what
        makes the video panel and the entity detail agree on membership by
        construction (FR-006 / data-model I2). The language filter narrows
        transcript-derived mentions; manual mentions (``language_code`` NULL)
        always pass, exactly as on the entity side.
        """
        # The ONE shared visible-names builder (all entities), so the video panel
        # and the entity detail agree on membership by construction (FR-006).
        visible_names = _visible_names_subquery(None)

        stmt = (
            select(distinct(EntityMentionDB.entity_id))
            .outerjoin(
                visible_names,
                and_(
                    visible_names.c.entity_id == EntityMentionDB.entity_id,
                    _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
                ),
            )
            .where(
                EntityMentionDB.video_id == video_id,
                _mention_qualifies_as_association(visible_names),
            )
        )
        if language_code is not None:
            stmt = stmt.where(
                or_(
                    language_code_matches(EntityMentionDB.language_code, language_code),
                    EntityMentionDB.detection_method == "manual",
                )
            )
        return set((await session.execute(stmt)).scalars().all())

    async def _video_tag_entity_ids(
        self, session: AsyncSession, video_id: str
    ) -> set[uuid.UUID]:
        """Entity IDs tag-associated with a video (canonical + alias-matched paths).

        The video-keyed inverse of ``_get_tag_associated_video_ids`` and
        ``_get_alias_matched_tag_video_ids``, using the identical joins and the
        identical Python normalisation, so the video panel and the entity detail
        agree on tag membership by construction (FR-006 / I2). Normalisation runs
        in Python because expressing ``TagNormalizationService`` in SQL is the
        duplicate-definition trap of #207. Tags carry no language.
        """
        # Canonical path: video_tags.tag -> tag_aliases.raw_form ->
        # canonical_tags.entity_id.
        canonical_stmt = (
            select(CanonicalTagDB.entity_id)
            .select_from(VideoTagDB)
            .join(TagAliasDB, TagAliasDB.raw_form == VideoTagDB.tag)
            .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
            .where(
                VideoTagDB.video_id == video_id,
                CanonicalTagDB.entity_id.is_not(None),
            )
            .distinct()
        )
        entity_ids: set[uuid.UUID] = {
            row[0]
            for row in (await session.execute(canonical_stmt)).all()
            if row[0] is not None
        }

        # Alias-matched path: the normalised forms of this video's tags, matched
        # against each entity alias normalised by the SAME service.
        video_forms_stmt = (
            select(TagAliasDB.normalized_form)
            .select_from(VideoTagDB)
            .join(TagAliasDB, TagAliasDB.raw_form == VideoTagDB.tag)
            .where(VideoTagDB.video_id == video_id)
            .where(alias_on_live_tag())
            .distinct()
        )
        video_forms = {
            f
            for f in (await session.execute(video_forms_stmt)).scalars().all()
            if f is not None
        }
        if video_forms:
            alias_rows = (
                await session.execute(
                    select(EntityAliasDB.entity_id, EntityAliasDB.alias_name)
                )
            ).all()
            normalizer = TagNormalizationService()
            for entity_id, alias_name in alias_rows:
                normalized = normalizer.normalize(alias_name)
                if normalized is not None and normalized in video_forms:
                    entity_ids.add(entity_id)
        return entity_ids

    async def get_video_entity_associations(
        self,
        session: AsyncSession,
        video_id: str,
        language_code: str | None = None,
    ) -> list[dict[str, Any]]:
        """Entities associated with a video through **any** source (US2).

        The video panel's read model: the mention-only ``get_video_entity_summary``
        made tag-only and manual-only associations invisible on the video side
        while the entity side listed them (#240). This composes the shared
        membership rules so the two views cannot disagree (FR-005/FR-006 / I2):

        - **Membership** is the strict association set — visible-name/manual
          mentions (``_visible_name_mention_entity_ids``) unioned with tag
          associations (``_video_tag_entity_ids``) — the same rules the entity
          detail applies. A pair supported only by a non-visible-name mention is
          excluded here just as it is there.
        - **Count fields** (``mention_count``, ``first_mention_time``,
          ``has_manual``) come unchanged from ``get_video_entity_summary``; its
          ``mention_count`` still excludes manual, so a manual-only entity reads
          0 — the live optimistic-removal contract the web client relies on.
        - **``sources``** adds ``tag`` to the mention-derived set where the entity
          is tag-associated; tag-only entities report ``["tag"]``.

        Returns dicts matching ``VideoEntitySummary``, sorted by ``mention_count``
        descending then name.
        """
        summary = await self.get_video_entity_summary(session, video_id, language_code)
        summary_by_id = {uuid.UUID(row["entity_id"]): row for row in summary}

        strict_mention_ids = await self._visible_name_mention_entity_ids(
            session, video_id, language_code
        )
        tag_ids = await self._video_tag_entity_ids(session, video_id)

        members = strict_mention_ids | tag_ids

        # Feature 091: the exclusion is symmetric — a (entity, video) unlink must
        # drop that entity from the video's panel too, so this inverse view cannot
        # disagree with the entity side (FR-003/FR-004).
        excluded_entity_ids: set[uuid.UUID] = set(
            (
                await session.execute(
                    select(EntityVideoExclusionDB.entity_id).where(
                        EntityVideoExclusionDB.video_id == video_id
                    )
                )
            )
            .scalars()
            .all()
        )
        members -= excluded_entity_ids

        if not members:
            return []

        # Names for tag-only members — they have no mention row to borrow from.
        missing = [eid for eid in members if eid not in summary_by_id]
        names: dict[uuid.UUID, tuple[str, str, str | None]] = {}
        if missing:
            name_rows = (
                await session.execute(
                    select(
                        NamedEntityDB.id,
                        NamedEntityDB.canonical_name,
                        NamedEntityDB.entity_type,
                        NamedEntityDB.description,
                    ).where(NamedEntityDB.id.in_(missing))
                )
            ).all()
            names = {
                r.id: (r.canonical_name, r.entity_type, r.description)
                for r in name_rows
            }

        out: list[dict[str, Any]] = []
        for eid in members:
            base = summary_by_id.get(eid)
            if base is not None:
                sources = set(base["sources"])
                if eid in tag_ids:
                    sources.add("tag")
                out.append({**base, "sources": sorted(sources)})
            else:
                canonical_name, entity_type, description = names.get(
                    eid, ("", "", None)
                )
                out.append(
                    {
                        "entity_id": str(eid),
                        "canonical_name": canonical_name,
                        "entity_type": entity_type,
                        "description": description,
                        "mention_count": 0,
                        "first_mention_time": None,
                        "sources": ["tag"],
                        "has_manual": False,
                    }
                )

        out.sort(key=lambda r: (-r["mention_count"], r["canonical_name"].lower()))
        return out

    async def get_combined_video_count(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
    ) -> int:
        """Get the combined deduplicated video count for an entity.

        Computes the total number of unique videos associated with an entity
        across all three sources (transcript mentions, canonical tag
        associations, alias-matched tag associations) without fetching
        full video details.

        This is a lightweight alternative to ``get_entity_video_list()``
        for use cases that only need the count (e.g., entity detail header
        video_count field per FR-007 / T030).

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_id : uuid.UUID
            The named entity UUID.

        Returns
        -------
        int
            The deduplicated count of distinct video IDs from all sources.
        """
        # Step 1: Fetch transcript-mention video IDs (no language filter — the
        # header count should reflect all languages). Visible names from the ONE
        # shared builder; single entity, so the name-only joins below ignore the
        # extra entity_id column (the #262 single-definition rule).
        visible_names = _visible_names_subquery([entity_id])

        mention_filter = and_(
            EntityMentionDB.entity_id == entity_id,
            _mention_qualifies_as_association(visible_names),
        )

        transcript_vid_stmt = (
            select(distinct(EntityMentionDB.video_id))
            .outerjoin(
                visible_names,
                _folded(EntityMentionDB.mention_text) == visible_names.c.name_lower,
            )
            .where(mention_filter)
        )
        transcript_vid_result = await session.execute(transcript_vid_stmt)
        transcript_video_ids: set[str] = set(transcript_vid_result.scalars().all())

        # Step 2: Fetch tag-associated video IDs
        canonical_tag_video_ids = await self._get_tag_associated_video_ids(
            session, entity_id
        )
        alias_tag_video_ids = await self._get_alias_matched_tag_video_ids(
            session, entity_id
        )
        tag_video_ids = canonical_tag_video_ids | alias_tag_video_ids

        # Deduplicated union
        all_video_ids = transcript_video_ids | tag_video_ids
        # Feature 091: subtract manual exclusions so this lightweight count agrees
        # with get_association_counts and the video list (FR-004).
        all_video_ids -= await self._excluded_video_ids(session, entity_id)
        return len(all_video_ids)

    async def get_statistics(
        self,
        session: AsyncSession,
        entity_type: str | None = None,
    ) -> dict[str, Any]:
        """Get aggregate statistics about entity mentions.

        Feature 091: these are raw mention statistics and are exclusion-agnostic by
        design (and tag-agnostic, as before 091). They do not claim to report
        associations, so manual exclusions deliberately do not affect them.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_type : str | None
            Optional filter by entity type.

        Returns
        -------
        dict[str, Any]
            Dictionary with total_mentions, unique_entities_with_mentions,
            unique_videos_with_mentions, total_entities, coverage_pct,
            type_breakdown, and top_entities.
        """
        mention_filters: list[Any] = []
        entity_filters: list[Any] = []

        if entity_type is not None:
            # Filter mentions to only those for entities of this type
            entity_ids_subq = (
                select(NamedEntityDB.id)
                .where(NamedEntityDB.entity_type == entity_type)
                .scalar_subquery()
            )
            mention_filters.append(EntityMentionDB.entity_id.in_(entity_ids_subq))
            entity_filters.append(NamedEntityDB.entity_type == entity_type)

        # Total mentions
        total_mentions_stmt = select(func.count()).select_from(EntityMentionDB)
        if mention_filters:
            total_mentions_stmt = total_mentions_stmt.where(*mention_filters)
        total_mentions = (await session.execute(total_mentions_stmt)).scalar() or 0

        # Unique entities with mentions
        unique_entities_stmt = select(func.count(distinct(EntityMentionDB.entity_id)))
        if mention_filters:
            unique_entities_stmt = unique_entities_stmt.where(*mention_filters)
        unique_entities = (await session.execute(unique_entities_stmt)).scalar() or 0

        # Unique videos with mentions
        unique_videos_stmt = select(func.count(distinct(EntityMentionDB.video_id)))
        if mention_filters:
            unique_videos_stmt = unique_videos_stmt.where(*mention_filters)
        unique_videos = (await session.execute(unique_videos_stmt)).scalar() or 0

        # Total entities (all, regardless of mentions)
        total_entities_stmt = select(func.count()).select_from(NamedEntityDB)
        if entity_filters:
            total_entities_stmt = total_entities_stmt.where(*entity_filters)
        total_entities = (await session.execute(total_entities_stmt)).scalar() or 0

        # Coverage percentage
        coverage_pct = (
            round((unique_entities / total_entities) * 100, 2)
            if total_entities > 0
            else 0.0
        )

        # Type breakdown: count mentions per entity_type
        type_breakdown_stmt = (
            select(
                NamedEntityDB.entity_type,
                func.count().label("mention_count"),
                func.count(distinct(EntityMentionDB.entity_id)).label("entity_count"),
            )
            .join(NamedEntityDB, EntityMentionDB.entity_id == NamedEntityDB.id)
            .group_by(NamedEntityDB.entity_type)
            .order_by(func.count().desc())
        )
        if mention_filters:
            type_breakdown_stmt = type_breakdown_stmt.where(*mention_filters)
        type_rows = (await session.execute(type_breakdown_stmt)).all()
        type_breakdown = [
            {
                "entity_type": row.entity_type,
                "mention_count": row.mention_count,
                "entity_count": row.entity_count,
            }
            for row in type_rows
        ]

        # Top entities by video_count
        top_entities_stmt = (
            select(
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
                func.count().label("mention_count"),
                func.count(distinct(EntityMentionDB.video_id)).label("video_count"),
            )
            .join(NamedEntityDB, EntityMentionDB.entity_id == NamedEntityDB.id)
            .group_by(
                EntityMentionDB.entity_id,
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
            )
            .order_by(func.count(distinct(EntityMentionDB.video_id)).desc())
            .limit(20)
        )
        if mention_filters:
            top_entities_stmt = top_entities_stmt.where(*mention_filters)
        top_rows = (await session.execute(top_entities_stmt)).all()
        top_entities = [
            {
                "entity_id": str(row.entity_id),
                "canonical_name": row.canonical_name,
                "entity_type": row.entity_type,
                "mention_count": row.mention_count,
                "video_count": row.video_count,
            }
            for row in top_rows
        ]

        return {
            "total_mentions": total_mentions,
            "unique_entities_with_mentions": unique_entities,
            "unique_videos_with_mentions": unique_videos,
            "total_entities": total_entities,
            "coverage_pct": coverage_pct,
            "type_breakdown": type_breakdown,
            "top_entities": top_entities,
        }

    async def get_entity_video_ids(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
    ) -> set[str]:
        """Return all video IDs associated with an entity via two paths.

        Path 1: Direct entity mentions — ``entity_mentions.video_id``
        where ``entity_id`` matches.

        Path 2: Tag-based — canonical tags linked to the entity, through
        ``canonical_tags`` -> ``tag_aliases`` -> ``video_tags``.

        The union of both paths ensures forward-compatibility: any new
        association type adding rows to ``entity_mentions`` automatically
        expands scope.

        Feature 091 note: this DELIBERATELY does not subtract manual
        ``entity_video_exclusions``. It feeds the phonetic matcher (scan /
        candidate discovery); for v1 an exclusion governs the association
        *display and count* surfaces, not match discovery. Revisit if a future
        suppression layer should also gate discovery.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_id : uuid.UUID
            The named entity UUID.

        Returns
        -------
        set[str]
            Unique video IDs associated with the entity.
        """
        # Path 1: direct entity mentions
        path1 = select(distinct(EntityMentionDB.video_id).label("video_id")).where(
            EntityMentionDB.entity_id == entity_id
        )

        # Path 2: tag-based — canonical_tags → tag_aliases → video_tags
        path2 = (
            select(distinct(VideoTagDB.video_id).label("video_id"))
            .join(
                TagAliasDB,
                VideoTagDB.tag == TagAliasDB.raw_form,
            )
            .join(
                CanonicalTagDB,
                TagAliasDB.canonical_tag_id == CanonicalTagDB.id,
            )
            .where(CanonicalTagDB.entity_id == entity_id)
        )

        combined = union(path1, path2)
        result = await session.execute(combined)
        return set(result.scalars().all())

    async def search_entities(
        self,
        session: AsyncSession,
        query: str,
        video_id: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search named entities by canonical name or alias for autocomplete.

        Performs ILIKE prefix search on ``named_entities.canonical_name`` and
        ``entity_aliases.alias_name``, deduplicates by entity_id, and
        optionally checks whether each entity is already linked to a video.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        query : str
            Search query (minimum 2 characters).
        video_id : str | None
            Optional video ID; when provided, each result includes
            ``is_linked`` and ``link_sources`` fields.
        limit : int
            Maximum number of results to return (default 10).

        Returns
        -------
        list[dict[str, Any]]
            List of entity dicts matching EntitySearchResult schema.

        Raises
        ------
        ValueError
            If query is shorter than 2 characters.
        """
        if len(query) < 2:
            raise ValueError("Search query must be at least 2 characters")

        pattern = f"{query}%"

        # Canonical name matches
        canonical_stmt = select(
            NamedEntityDB.id.label("entity_id"),
            NamedEntityDB.canonical_name,
            NamedEntityDB.entity_type,
            NamedEntityDB.description,
            NamedEntityDB.status,
            type_coerce(literal(None), String).label("matched_alias"),
        ).where(NamedEntityDB.canonical_name.ilike(pattern))

        # Alias matches — only include if canonical name did NOT match
        alias_stmt = (
            select(
                NamedEntityDB.id.label("entity_id"),
                NamedEntityDB.canonical_name,
                NamedEntityDB.entity_type,
                NamedEntityDB.description,
                NamedEntityDB.status,
                EntityAliasDB.alias_name.label("matched_alias"),
            )
            .join(EntityAliasDB, NamedEntityDB.id == EntityAliasDB.entity_id)
            .where(
                EntityAliasDB.alias_name.ilike(pattern),
                ~NamedEntityDB.canonical_name.ilike(pattern),
            )
        )

        combined = union(canonical_stmt, alias_stmt).subquery()
        outer_stmt = select(combined)
        result = await session.execute(outer_stmt)
        rows = result.all()

        # Deduplicate by entity_id (keep first occurrence — canonical match
        # appears first from UNION which removes exact duplicates)
        seen: set[uuid.UUID] = set()
        unique_rows: list[Any] = []
        for row in rows:
            eid = row.entity_id
            if eid not in seen:
                seen.add(eid)
                unique_rows.append(row)

        # Sort by relevance tiers:
        # 1. Exact canonical match (canonical_name ILIKE query exactly)
        # 2. Prefix canonical match (matched_alias is None)
        # 3. Alias match (matched_alias is not None)
        # Within each tier: alphabetical by canonical_name
        query_lower = query.lower()

        def sort_key(row: Any) -> tuple[int, str]:
            if row.matched_alias is None:
                # Canonical name matched
                if row.canonical_name.lower() == query_lower:
                    return (0, row.canonical_name.lower())
                return (1, row.canonical_name.lower())
            return (2, row.canonical_name.lower())

        unique_rows.sort(key=sort_key)
        unique_rows = unique_rows[:limit]

        # Build is_linked / link_sources if video_id provided
        linked_map: dict[uuid.UUID, list[str]] = {}
        if video_id is not None:
            entity_ids = [r.entity_id for r in unique_rows]
            if entity_ids:
                link_stmt = select(
                    EntityMentionDB.entity_id,
                    EntityMentionDB.detection_method,
                ).where(
                    EntityMentionDB.entity_id.in_(entity_ids),
                    EntityMentionDB.video_id == video_id,
                )
                link_result = await session.execute(link_stmt)
                for link_row in link_result.all():
                    eid = link_row.entity_id
                    if eid not in linked_map:
                        linked_map[eid] = []
                    method = link_row.detection_method
                    if method not in linked_map[eid]:
                        linked_map[eid].append(method)

        results: list[dict[str, Any]] = []
        for row in unique_rows:
            entry: dict[str, Any] = {
                "entity_id": str(row.entity_id),
                "canonical_name": row.canonical_name,
                "entity_type": row.entity_type,
                "description": row.description,
                "status": row.status,
                "matched_alias": row.matched_alias,
            }
            if video_id is not None:
                sources = linked_map.get(row.entity_id, [])
                entry["is_linked"] = len(sources) > 0
                entry["link_sources"] = sorted(sources)
            else:
                entry["is_linked"] = None
                entry["link_sources"] = None
            results.append(entry)

        return results

    async def create_manual_association(
        self,
        session: AsyncSession,
        video_id: str,
        entity_id: uuid.UUID,
    ) -> EntityMentionDB:
        """Create a manual entity-video association.

        Validates that the video and entity exist, the entity is not
        deprecated, and no duplicate manual association exists before
        creating a new ``entity_mentions`` row with
        ``detection_method='manual'``.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        video_id : str
            YouTube video ID.
        entity_id : uuid.UUID
            Named entity UUID.

        Returns
        -------
        EntityMentionDB
            The created entity mention row.

        Raises
        ------
        NotFoundError
            If the video or entity does not exist.
        APIValidationError
            If the entity is deprecated.
        ConflictError
            If a manual association already exists for this entity+video.
        """
        # 1. Check video exists
        video_result = await session.execute(
            select(VideoDB.video_id).where(VideoDB.video_id == video_id)
        )
        if video_result.scalar_one_or_none() is None:
            raise NotFoundError(resource_type="Video", identifier=video_id)

        # 2. Check entity exists
        entity_result = await session.execute(
            select(NamedEntityDB).where(NamedEntityDB.id == entity_id)
        )
        entity = entity_result.scalar_one_or_none()
        if entity is None:
            raise NotFoundError(resource_type="Entity", identifier=str(entity_id))

        # 3. Check entity not deprecated
        if entity.status == "deprecated":
            raise APIValidationError(
                message=(
                    f"Entity '{entity.canonical_name}' has been deprecated "
                    f"and cannot be manually associated"
                ),
                details={
                    "entity_id": str(entity_id),
                    "status": entity.status,
                },
            )

        # 4. Check no existing manual association
        existing_result = await session.execute(
            select(EntityMentionDB).where(
                EntityMentionDB.entity_id == entity_id,
                EntityMentionDB.video_id == video_id,
                EntityMentionDB.detection_method == "manual",
            )
        )
        if existing_result.scalar_one_or_none() is not None:
            raise ConflictError(
                message=(
                    f"Manual association already exists for entity "
                    f"'{entity.canonical_name}' on video '{video_id}'"
                ),
                details={
                    "entity_id": str(entity_id),
                    "video_id": video_id,
                },
            )

        # 5. Create the mention. A manual assertion has no text anchor, so its
        # provenance is honestly 'manual' — not 'transcript' (Feature 066 US4).
        mention = EntityMentionDB(
            id=uuid.UUID(bytes=uuid7().bytes),
            entity_id=entity_id,
            segment_id=None,
            video_id=video_id,
            language_code=None,
            mention_text=entity.canonical_name,
            mention_source=MentionSource.MANUAL.value,
            detection_method="manual",
            confidence=None,
            match_start=None,
            match_end=None,
        )
        session.add(mention)
        await session.flush()

        # 6. Update entity counters
        await self.update_entity_counters(session, [entity_id])

        return mention

    async def delete_manual_association(
        self,
        session: AsyncSession,
        video_id: str,
        entity_id: uuid.UUID,
    ) -> None:
        """Delete a manual entity-video association.

        Finds and removes the ``entity_mentions`` row with
        ``detection_method='manual'`` for the given video and entity,
        then updates the entity counters within the same transaction.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        video_id : str
            YouTube video ID.
        entity_id : uuid.UUID
            Named entity UUID.

        Raises
        ------
        NotFoundError
            If no manual association exists for this entity+video.
        """
        result = await session.execute(
            select(EntityMentionDB).where(
                EntityMentionDB.entity_id == entity_id,
                EntityMentionDB.video_id == video_id,
                EntityMentionDB.detection_method == "manual",
            )
        )
        mention = result.scalar_one_or_none()
        if mention is None:
            raise NotFoundError(
                resource_type="ManualAssociation",
                identifier=f"entity={entity_id}, video={video_id}",
            )

        await session.delete(mention)
        await session.flush()

        await self.update_entity_counters(session, [entity_id])

    async def _get_tag_associated_video_ids(
        self, session: AsyncSession, entity_id: uuid.UUID
    ) -> set[str]:
        """Get video IDs associated with an entity via canonical tag linkage.

        Follows the query path: canonical_tags (entity_id) -> tag_aliases
        (canonical_tag_id) -> video_tags (tag = raw_form).

        Does NOT filter by canonical_tags.status -- deprecated tags still
        return their associated videos (Decision 8).

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_id : uuid.UUID
            The named entity UUID.

        Returns
        -------
        set[str]
            Set of video_id strings from the tag association path.
            Empty set if the entity has no linked canonical tags.
        """
        stmt = (
            select(VideoTagDB.video_id)
            .select_from(CanonicalTagDB)
            .join(
                TagAliasDB,
                TagAliasDB.canonical_tag_id == CanonicalTagDB.id,
            )
            .join(
                VideoTagDB,
                VideoTagDB.tag == TagAliasDB.raw_form,
            )
            .where(CanonicalTagDB.entity_id == entity_id)
            .distinct()
        )
        result = await session.execute(stmt)
        return set(result.scalars().all())

    async def _get_alias_matched_tag_video_ids(
        self, session: AsyncSession, entity_id: uuid.UUID
    ) -> set[str]:
        """Get video IDs by matching entity aliases against tag normalized forms.

        For each entity alias, normalizes the alias_name using
        TagNormalizationService, then matches against tag_aliases.normalized_form
        to find associated videos via video_tags.

        ASR-error strings are no longer present in ``entity_aliases`` (Feature 110
        relocated them to the dedicated ``entity_asr_errors`` store), so this path
        matches only genuine names against tags and needs no per-reader exclusion.

        Aliases whose normalized form is None are silently skipped (Decision 7).
        Uses exact equality matching, not ILIKE (Decision 10).

        Parameters
        ----------
        session : AsyncSession
            The database session.
        entity_id : uuid.UUID
            The named entity UUID.

        Returns
        -------
        set[str]
            Set of video_id strings from the alias-matched tag path.
            Empty set if the entity has no aliases or no aliases match tags.
        """
        # Fetch this entity's aliases. ASR-error forms no longer live in
        # entity_aliases (Feature 110 relocated them to entity_asr_errors), so the
        # name store holds only names and no per-reader exclusion is needed here.
        alias_stmt = select(EntityAliasDB.alias_name).where(
            EntityAliasDB.entity_id == entity_id,
        )
        alias_result = await session.execute(alias_stmt)
        alias_names: list[str] = list(alias_result.scalars().all())

        if not alias_names:
            return set()

        # Normalize each alias using the tag normalization pipeline
        normalizer = TagNormalizationService()
        normalized_forms: list[str] = []
        for alias_name in alias_names:
            normalized = normalizer.normalize(alias_name)
            if normalized is not None:
                normalized_forms.append(normalized)

        if not normalized_forms:
            return set()

        # Query: tag_aliases WHERE normalized_form IN (...) -> video_tags
        stmt = (
            select(VideoTagDB.video_id)
            .select_from(TagAliasDB)
            .join(
                VideoTagDB,
                VideoTagDB.tag == TagAliasDB.raw_form,
            )
            .where(TagAliasDB.normalized_form.in_(normalized_forms))
            .where(alias_on_live_tag())
            .distinct()
        )
        result = await session.execute(stmt)
        return set(result.scalars().all())
