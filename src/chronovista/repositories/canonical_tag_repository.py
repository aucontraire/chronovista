"""
Canonical tag repository for tag normalization management.

Handles CRUD operations for canonical tags that represent the normalized,
deduplicated form of video tags with lifecycle management and merge tracking.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from typing import Any, Literal, overload

from sqlalchemy import case, desc, distinct, exists, func, or_, select, text, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from sqlalchemy.sql import ColumnElement, Select

from chronovista.db.models import TAG_ALIAS_FORM_KEY, VideoTag
from chronovista.db.models import CanonicalTag as CanonicalTagDB
from chronovista.db.models import TagAlias as TagAliasDB
from chronovista.db.models import TagOperationLog as TagOperationLogDB
from chronovista.db.models import Video as VideoDB
from chronovista.models.canonical_tag import CanonicalTagCreate, CanonicalTagUpdate
from chronovista.models.enums import TagStatus
from chronovista.repositories.base import BaseSQLAlchemyRepository


def tag_alias_count_query(
    tag_ids: Sequence[uuid.UUID] | None = None,
) -> Select[tuple[uuid.UUID, int]]:
    """Each canonical tag's alias count, from its ``tag_aliases`` rows.

    The one home of the tag-counter rule, shared by every writer of the stored counts
    and by the invariant audit (register G3). A tag with no aliases has no row; writers
    write 0 for it. ``tag_ids`` limits the count to those tags. An alias belongs to
    exactly one tag, so summing these rows over several tags is exact.
    """
    stmt = select(
        TagAliasDB.canonical_tag_id, func.count().label("alias_count")
    ).group_by(TagAliasDB.canonical_tag_id)
    if tag_ids is not None:
        stmt = stmt.where(TagAliasDB.canonical_tag_id.in_(tag_ids))
    return stmt


@overload
def tag_video_count_query(
    tag_ids: Sequence[uuid.UUID] | None = None, *, grouped: Literal[True] = True
) -> Select[tuple[uuid.UUID, int]]: ...


@overload
def tag_video_count_query(
    tag_ids: Sequence[uuid.UUID] | None = None, *, grouped: Literal[False]
) -> Select[tuple[int]]: ...


def tag_video_count_query(
    tag_ids: Sequence[uuid.UUID] | None = None, *, grouped: bool = True
) -> Select[tuple[uuid.UUID, int]] | Select[tuple[int]]:
    """Each canonical tag's video count: distinct videos whose tag is one of its
    aliases' raw forms (an exact match, the same join every tag surface uses).

    A tag with no videos has no row; writers write 0 for it. ``tag_ids`` limits the
    count to those tags. ``grouped=False`` counts the distinct videos over all of them
    together, once each, as a merge of those tags would (the merge preview).
    """
    video_count = func.count(distinct(VideoTag.video_id)).label("video_count")
    on_raw_form = VideoTag.tag == TagAliasDB.raw_form
    if not grouped:
        across = select(video_count).join_from(TagAliasDB, VideoTag, on_raw_form)
        if tag_ids is not None:
            across = across.where(TagAliasDB.canonical_tag_id.in_(tag_ids))
        return across
    per_tag = select(TagAliasDB.canonical_tag_id, video_count).join(
        VideoTag, on_raw_form
    )
    if tag_ids is not None:
        per_tag = per_tag.where(TagAliasDB.canonical_tag_id.in_(tag_ids))
    return per_tag.group_by(TagAliasDB.canonical_tag_id)


def alias_form_differs() -> ColumnElement[bool]:
    """Predicate: the tag alias's normalized form is not its tag's (register G1).

    The rule ``fk_tag_aliases_tag_form`` enforces, for a statement that joins
    ``tag_aliases`` to ``canonical_tags``: the G1 audit, the key's violation count, and
    the orphan repair's form fixes. One home, so the dry run's "would validate" (the
    count minus what the repair plans to fix) can't drift from the real run (D2).
    """
    return TagAliasDB.normalized_form != CanonicalTagDB.normalized_form


def alias_on_live_tag() -> ColumnElement[bool]:
    """Predicate: the tag alias row belongs to a tag that is not merged (register G1).

    The ONE rule for which tag aliases may associate an entity with videos, shared by
    every alias arm (the five in ``EntityMentionRepository`` and the pre-approval
    footprint here). A merged tag owns no aliases by G1, but undoing an orphan repair
    puts aliases back on one deliberately, so the arms exclude them rather than trust
    the data. Aliases of active and deprecated tags still associate. Correlated to
    ``tag_aliases`` explicitly, so an arm that also joins ``canonical_tags`` can't turn
    it into a self-match.
    """
    return (
        exists()
        .where(
            CanonicalTagDB.id == TagAliasDB.canonical_tag_id,
            CanonicalTagDB.status != TagStatus.MERGED.value,
        )
        .correlate(TagAliasDB)
    )


class CanonicalTagRepository(
    BaseSQLAlchemyRepository[
        CanonicalTagDB,
        CanonicalTagCreate,
        CanonicalTagUpdate,
        uuid.UUID,
    ]
):
    """Repository for canonical tag CRUD operations."""

    def __init__(self) -> None:
        """Initialize repository with CanonicalTag model."""
        super().__init__(CanonicalTagDB)

    async def get(self, session: AsyncSession, id: uuid.UUID) -> CanonicalTagDB | None:
        """Get canonical tag by UUID primary key."""
        result = await session.execute(
            select(CanonicalTagDB).where(CanonicalTagDB.id == id)
        )
        return result.scalar_one_or_none()

    async def exists(self, session: AsyncSession, id: uuid.UUID) -> bool:
        """Check if canonical tag exists by UUID primary key."""
        result = await session.execute(
            select(CanonicalTagDB.id).where(CanonicalTagDB.id == id)
        )
        return result.first() is not None

    async def get_fuzzy_candidate_pool(
        self,
        session: AsyncSession,
        *,
        pool_size: int,
        exclude_linked: bool = False,
    ) -> list[CanonicalTagDB]:
        """
        Load the candidate pool for fuzzy tag-name suggestions (issue #256).

        Returns up to ``pool_size`` active canonical tags ordered by video count
        descending — the pool the search endpoint scans with a Levenshtein
        matcher when a prefix search returns nothing.

        Parameters
        ----------
        session : AsyncSession
            The database session.
        pool_size : int
            Maximum number of candidate tags to load.
        exclude_linked : bool, optional
            When True, only tags not yet linked to an entity
            (``entity_id IS NULL``) are returned; default False.

        Returns
        -------
        list[CanonicalTagDB]
            Active canonical tags ordered by video_count descending.
        """
        query = (
            select(CanonicalTagDB)
            .where(CanonicalTagDB.status == "active")
            .order_by(desc(CanonicalTagDB.video_count))
            .limit(pool_size)
        )
        if exclude_linked:
            query = query.where(CanonicalTagDB.entity_id.is_(None))
        result = await session.execute(query)
        return list(result.scalars().all())

    async def search(
        self,
        session: AsyncSession,
        *,
        q: str | None = None,
        status: str = "active",
        match_mode: str = "prefix",
        exclude_linked: bool = False,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[CanonicalTagDB], int]:
        """
        Search canonical tags with optional prefix or contains matching.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        q : str | None, optional
            Search query applied to canonical_form, normalized_form, and alias
            raw_form via ILIKE (case-insensitive). When None, no text filter is
            applied.
        status : str, optional
            Tag lifecycle status filter (default ``"active"``).
        match_mode : str, optional
            ``"prefix"`` (default) matches from the start of the value
            (``q%``); ``"contains"`` matches a substring at any position
            (``%q%``). Prefix mode preserves the historical behavior of this
            method exactly. Contains mode additionally orders results by a
            relevance tier (exact, then prefix, then mid-string) so that the
            most likely intended tag surfaces first (Feature 056).
        exclude_linked : bool, optional
            When True, omit tags that already carry an ``entity_id`` (default
            False, leaving every existing caller unchanged). One condition
            covers two cases the entity-tag surface must both avoid: offering a
            tag that represents a *different* entity, which acting on would
            steal it, and offering the entity's *own* tag, which cannot be
            merged into itself (Feature 064, FR-007).
        skip : int, optional
            Number of rows to skip for pagination (default 0).
        limit : int, optional
            Maximum rows to return (default 20).

        Returns
        -------
        tuple[list[CanonicalTagDB], int]
            A tuple of ``(items, total_count)``. In prefix mode items are
            ordered by ``video_count DESC``. In contains mode items are ordered
            by relevance tier, then ``video_count DESC`` within each tier.
            Tiering only affects ordering — every matching row is returned.
        """
        base_query = select(CanonicalTagDB).where(CanonicalTagDB.status == status)

        if exclude_linked:
            base_query = base_query.where(CanonicalTagDB.entity_id.is_(None))

        contains = match_mode == "contains"

        if q is not None:
            pattern = f"%{q}%" if contains else f"{q}%"
            if contains:
                # Contains mode: match via a UNION of three id lookups, one per
                # searched column. Each branch can use its own pg_trgm GIN
                # index, and the outer query then selects by primary key. An OR
                # across the three ILIKEs cannot use the trigram indexes and
                # degrades to a sequential scan (~130ms on the production data
                # set); this UNION form stays ~5ms (Feature 056, SC-007). It
                # matches exactly the same rows as the OR.
                matching_ids = union(
                    select(CanonicalTagDB.id).where(
                        CanonicalTagDB.canonical_form.ilike(pattern)
                    ),
                    select(CanonicalTagDB.id).where(
                        CanonicalTagDB.normalized_form.ilike(pattern)
                    ),
                    select(TagAliasDB.canonical_tag_id).where(
                        TagAliasDB.raw_form.ilike(pattern)
                    ),
                ).subquery()
                base_query = base_query.where(
                    CanonicalTagDB.id.in_(select(matching_ids.c.id))
                )
            else:
                # Prefix mode (default): unchanged. A correlated EXISTS is cheap
                # for the small, prefix-anchored result sets of the video filter.
                alias_match = exists(
                    select(TagAliasDB.id).where(
                        TagAliasDB.canonical_tag_id == CanonicalTagDB.id,
                        TagAliasDB.raw_form.ilike(pattern),
                    )
                )
                base_query = base_query.where(
                    or_(
                        CanonicalTagDB.canonical_form.ilike(pattern),
                        CanonicalTagDB.normalized_form.ilike(pattern),
                        alias_match,
                    )
                )

        # Total count (without pagination)
        count_subquery = base_query.subquery()
        count_query = select(func.count()).select_from(count_subquery)
        total_result = await session.execute(count_query)
        total_count: int = total_result.scalar_one()

        # Ordering. Prefix mode keeps video_count DESC unchanged. Contains mode
        # prepends a relevance tier: 0 = exact, 1 = prefix, 2 = mid-string.
        # The tier is ordering-only and never filters the result set.
        if contains and q is not None:
            tier = case(
                (func.lower(CanonicalTagDB.canonical_form) == q.lower(), 0),
                (CanonicalTagDB.canonical_form.ilike(f"{q}%"), 1),
                else_=2,
            )
            items_query = (
                base_query.order_by(tier, desc(CanonicalTagDB.video_count))
                .offset(skip)
                .limit(limit)
            )
        else:
            items_query = (
                base_query.order_by(desc(CanonicalTagDB.video_count))
                .offset(skip)
                .limit(limit)
            )

        items_result = await session.execute(items_query)
        items: list[CanonicalTagDB] = list(items_result.scalars().all())

        return items, total_count

    async def get_linked_tags(
        self,
        session: AsyncSession,
        entity_id: uuid.UUID,
    ) -> list[CanonicalTagDB]:
        """
        Return the **active** canonical tags linked to an entity.

        Normally exactly one (Feature 064, FR-028 / invariant I1). Returns a
        list rather than a single row because legacy data reached a two-tag
        state that the browser can no longer create, and the entity page must
        render it rather than raise (FR-011a).

        The status filter is belt-and-braces: merging clears the source's
        ``entity_id`` (FR-026), so a merged tag should never appear here. It is
        kept so a regression in that clearing degrades to a stale row rather
        than to an entity that silently appears to have two tags.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        entity_id : uuid.UUID
            The named entity whose tags are wanted.

        Returns
        -------
        list[CanonicalTagDB]
            Active linked tags, largest video count first.
        """
        result = await session.execute(
            select(CanonicalTagDB)
            .where(
                CanonicalTagDB.entity_id == entity_id,
                CanonicalTagDB.status == "active",
            )
            .order_by(desc(CanonicalTagDB.video_count))
        )
        return list(result.scalars().all())

    async def get_merged_into(
        self,
        session: AsyncSession,
        target_id: uuid.UUID,
    ) -> list[tuple[CanonicalTagDB, uuid.UUID | None, int]]:
        """
        Return the canonical tags merged into *target_id*, with their operation.

        Only tags a curator merged. Raw-form variants produced by automatic
        normalization are not included: those came from a data process rather
        than a decision, and are not separately reversible (Feature 064,
        FR-013).

        The operation is found by containment against
        ``tag_operation_logs.source_canonical_ids``, a top-level JSONB array of
        the ids a merge absorbed. Operations already reversed are skipped, and
        the most recent match wins — a tag can be merged, un-merged and merged
        again, and only the live merge is reversible.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        target_id : uuid.UUID
            The surviving canonical tag.

        Returns
        -------
        list[tuple[CanonicalTagDB, uuid.UUID | None, int]]
            ``(merged_tag, operation_id, source_count)`` per absorbed tag.
            ``operation_id`` is None when no live operation is found, which
            makes the tag un-reversible from the interface rather than
            reversible by guess. ``source_count`` is how many tags that one
            operation folded, so a caller can tell in advance whether reversing
            it needs confirmation (FR-016).
        """
        merged_result = await session.execute(
            select(CanonicalTagDB)
            .where(CanonicalTagDB.merged_into_id == target_id)
            .order_by(desc(CanonicalTagDB.video_count))
        )
        merged_tags = list(merged_result.scalars().all())

        out: list[tuple[CanonicalTagDB, uuid.UUID | None, int]] = []
        for tag in merged_tags:
            op_row = (
                await session.execute(
                    select(
                        TagOperationLogDB.id,
                        func.jsonb_array_length(TagOperationLogDB.source_canonical_ids),
                    )
                    .where(
                        TagOperationLogDB.operation_type == "merge",
                        TagOperationLogDB.rolled_back.is_(False),
                        TagOperationLogDB.source_canonical_ids.op("@>")(
                            func.jsonb_build_array(str(tag.id))
                        ),
                    )
                    .order_by(desc(TagOperationLogDB.performed_at))
                    .limit(1)
                )
            ).first()
            if op_row is None:
                out.append((tag, None, 0))
            else:
                out.append((tag, op_row[0], int(op_row[1] or 0)))
        return out

    async def get_by_normalized_form(
        self,
        session: AsyncSession,
        normalized_form: str,
        *,
        status: str | None = "active",
    ) -> CanonicalTagDB | None:
        """
        Look up a single canonical tag by its unique normalized form.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        normalized_form : str
            The normalized (lowered, stripped) tag string.
        status : str, optional
            Required lifecycle status (default ``"active"``).

        Returns
        -------
        CanonicalTagDB | None
            The matching canonical tag, or ``None`` if not found.
        """
        query = select(CanonicalTagDB).where(
            CanonicalTagDB.normalized_form == normalized_form
        )
        if status is not None:
            query = query.where(CanonicalTagDB.status == status)
        result = await session.execute(query)
        return result.scalar_one_or_none()

    async def get_top_aliases(
        self,
        session: AsyncSession,
        canonical_tag_id: uuid.UUID,
        *,
        limit: int = 5,
    ) -> list[TagAliasDB]:
        """
        Return the top aliases for a canonical tag ordered by usage frequency.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        canonical_tag_id : uuid.UUID
            Primary key of the canonical tag.
        limit : int, optional
            Maximum number of aliases to return (default 5).

        Returns
        -------
        list[TagAliasDB]
            Aliases ordered by ``occurrence_count DESC``.
        """
        result = await session.execute(
            select(TagAliasDB)
            .where(TagAliasDB.canonical_tag_id == canonical_tag_id)
            .order_by(desc(TagAliasDB.occurrence_count))
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_videos_by_normalized_form(
        self,
        session: AsyncSession,
        normalized_form: str,
        *,
        include_unavailable: bool = False,
        skip: int = 0,
        limit: int = 20,
    ) -> tuple[list[VideoDB], int]:
        """
        Fetch videos linked to a canonical tag via the 3-table join path.

        Join path: ``canonical_tags -> tag_aliases (canonical_tag_id)
        -> video_tags (raw_form = tag) -> videos (video_id)``.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        normalized_form : str
            The normalized tag string to look up.
        include_unavailable : bool, optional
            When ``False`` (default), only videos with
            ``availability_status = 'available'`` are returned.
        skip : int, optional
            Pagination offset (default 0).
        limit : int, optional
            Maximum rows to return (default 20).

        Returns
        -------
        tuple[list[VideoDB], int]
            A tuple of ``(items, total_count)`` where *items* are distinct
            videos ordered by ``upload_date DESC`` with eagerly-loaded
            ``channel``, ``transcripts``, and ``category`` relationships,
            and *total_count* is the full count ignoring pagination.
        """
        # --- Total count (distinct videos, no eager loading) ---
        count_query = (
            select(func.count(distinct(VideoDB.video_id)))
            .select_from(CanonicalTagDB)
            .join(TagAliasDB, TagAliasDB.canonical_tag_id == CanonicalTagDB.id)
            .join(VideoTag, VideoTag.tag == TagAliasDB.raw_form)
            .join(VideoDB, VideoDB.video_id == VideoTag.video_id)
            .where(
                CanonicalTagDB.normalized_form == normalized_form,
                CanonicalTagDB.status == "active",
            )
        )
        if not include_unavailable:
            count_query = count_query.where(VideoDB.availability_status == "available")

        total_result = await session.execute(count_query)
        total_count: int = total_result.scalar_one()

        # --- Paginated items with eagerly-loaded channel, transcripts, and category ---
        items_query = (
            select(VideoDB)
            .distinct()
            .join(VideoTag, VideoTag.video_id == VideoDB.video_id)
            .join(TagAliasDB, TagAliasDB.raw_form == VideoTag.tag)
            .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
            .where(
                CanonicalTagDB.normalized_form == normalized_form,
                CanonicalTagDB.status == "active",
            )
            .options(selectinload(VideoDB.channel))
            .options(selectinload(VideoDB.transcripts))
            .options(selectinload(VideoDB.category))
            .order_by(desc(VideoDB.upload_date))
            .offset(skip)
            .limit(limit)
        )
        if not include_unavailable:
            items_query = items_query.where(VideoDB.availability_status == "available")

        items_result = await session.execute(items_query)
        items: list[VideoDB] = list(items_result.scalars().all())

        return items, total_count

    async def get_video_ids_by_normalized_form(
        self,
        session: AsyncSession,
        normalized_form: str,
        *,
        include_unavailable: bool = False,
    ) -> set[str]:
        """Distinct video ids under a canonical tag's full alias cluster (F097).

        Same join path as :meth:`get_videos_by_normalized_form` but returns the
        unpaginated id set — the footprint delta intersects this with the
        entity's already-associated videos (SC-008, no double-count).
        """
        query = (
            select(distinct(VideoDB.video_id))
            .select_from(CanonicalTagDB)
            .join(TagAliasDB, TagAliasDB.canonical_tag_id == CanonicalTagDB.id)
            .join(VideoTag, VideoTag.tag == TagAliasDB.raw_form)
            .join(VideoDB, VideoDB.video_id == VideoTag.video_id)
            .where(
                CanonicalTagDB.normalized_form == normalized_form,
                CanonicalTagDB.status == "active",
            )
        )
        if not include_unavailable:
            query = query.where(VideoDB.availability_status == "available")
        result = await session.execute(query)
        return set(result.scalars().all())

    async def get_name_matched_video_ids(
        self,
        session: AsyncSession,
        normalized_form: str,
        *,
        include_unavailable: bool = False,
    ) -> set[str]:
        """Distinct video ids the derived alias-tag arm would cover for a name (F097).

        Videos tagged with a raw form whose tag-alias ``normalized_form`` equals
        ``normalized_form`` — i.e. the coverage an entity gets for free once its
        canonical self-alias exists. This is the pre-approval footprint baseline
        (the entity does not exist yet, so its would-be derived coverage is what a
        link must be measured against).
        """
        query = (
            select(distinct(VideoDB.video_id))
            .select_from(TagAliasDB)
            .join(VideoTag, VideoTag.tag == TagAliasDB.raw_form)
            .join(VideoDB, VideoDB.video_id == VideoTag.video_id)
            .where(TagAliasDB.normalized_form == normalized_form)
            .where(alias_on_live_tag())
        )
        if not include_unavailable:
            query = query.where(VideoDB.availability_status == "available")
        result = await session.execute(query)
        return set(result.scalars().all())

    async def resolve_by_raw_form(
        self,
        session: AsyncSession,
        raw_form: str,
    ) -> CanonicalTagDB | None:
        """
        Resolve a raw tag string to its canonical tag via exact alias lookup.

        Performs case-insensitive exact match on tag_aliases.raw_form,
        returning the linked active canonical tag or None.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        raw_form : str
            The exact raw tag string to look up.

        Returns
        -------
        CanonicalTagDB | None
            The linked canonical tag if found and active, else None.
        """
        result = await session.execute(
            select(CanonicalTagDB)
            .join(TagAliasDB, TagAliasDB.canonical_tag_id == CanonicalTagDB.id)
            .where(
                TagAliasDB.raw_form.ilike(raw_form),
                CanonicalTagDB.status == "active",
            )
        )
        return result.scalars().first()

    async def build_canonical_tag_video_subqueries(
        self,
        session: AsyncSession,
        normalized_forms: list[str],
    ) -> list[Select[Any]]:
        """
        Build SQLAlchemy subqueries for filtering videos by canonical tags.

        For each normalized_form, builds a subquery that selects video_ids
        linked to that canonical tag via the 3-table join path:
        canonical_tags -> tag_aliases -> video_tags.

        Uses OR semantics: the caller UNIONs the subqueries so that
        videos matching ANY of the canonical tags are returned.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        normalized_forms : list[str]
            List of canonical tag normalized forms to filter by.

        Returns
        -------
        list[Select[Any]]
            List of SQLAlchemy Select subqueries for recognized canonical
            tags.  Unrecognized normalized_forms are silently skipped
            (OR semantics — valid tags still produce results).
        """
        if not normalized_forms:
            return []

        subqueries: list[Select[Any]] = []

        for nf in normalized_forms:
            # Check if the canonical tag exists and is active
            ct = await self.get_by_normalized_form(session, nf, status="active")
            if ct is None:
                # Skip unrecognized tags — OR semantics means we still
                # show results for the remaining valid tags.
                continue

            # Build subquery for this canonical tag
            sq = (
                select(VideoTag.video_id)
                .join(TagAliasDB, TagAliasDB.raw_form == VideoTag.tag)
                .join(
                    CanonicalTagDB,
                    CanonicalTagDB.id == TagAliasDB.canonical_tag_id,
                )
                .where(
                    CanonicalTagDB.normalized_form == nf,
                    CanonicalTagDB.status == "active",
                )
                .distinct()
            )
            subqueries.append(sq)

        return subqueries

    # -- Invariant audit (register G1, G2, G3). Each returns the keys of the rows
    # that break the rule; nothing here writes.

    async def alias_placement_violations(self, session: AsyncSession) -> set[str]:
        """G1: aliases on a merged tag, or on any other tag with another normalized form.

        Deprecation keeps a tag's aliases by design, but they still carry its form, as
        the composite key ``fk_tag_aliases_tag_form`` requires of every alias (Feature
        121).
        """
        result = await session.execute(
            select(TagAliasDB.id)
            .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
            .where(
                or_(
                    CanonicalTagDB.status == "merged",
                    alias_form_differs(),
                )
            )
        )
        return {str(alias_id) for alias_id in result.scalars().all()}

    async def alias_form_key_is_valid(self, session: AsyncSession) -> bool:
        """Whether ``fk_tag_aliases_tag_form`` has been validated (FR-020).

        The migration adds it ``NOT VALID``: new and changed rows are checked, existing
        ones are not, until ``validate_alias_form_key`` runs.
        """
        valid: bool = (
            await session.execute(
                text(
                    "SELECT convalidated FROM pg_constraint "
                    "WHERE conname = :name AND conrelid = 'tag_aliases'::regclass"
                ),
                {"name": TAG_ALIAS_FORM_KEY},
            )
        ).scalar_one()
        return valid

    async def alias_form_key_violations(
        self, session: AsyncSession, *, excluding: Collection[uuid.UUID] = ()
    ) -> int:
        """How many aliases ``fk_tag_aliases_tag_form`` would refuse, by its own rule.

        An alias whose form differs from its tag's, whatever the tag's status. An alias
        on a merged tag with that tag's form is allowed by the key (G1 still flags it).
        ``excluding`` leaves out aliases a pending repair will fix (the dry run).
        """
        stmt = (
            select(func.count())
            .select_from(TagAliasDB)
            .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
            .where(alias_form_differs())
        )
        if excluding:
            stmt = stmt.where(TagAliasDB.id.not_in(list(excluding)))
        count: int = (await session.execute(stmt)).scalar_one()
        return count

    async def validate_alias_form_key(self, session: AsyncSession) -> None:
        """Validate ``fk_tag_aliases_tag_form`` (FR-020).

        ``VALIDATE CONSTRAINT`` takes SHARE UPDATE EXCLUSIVE on ``tag_aliases``: it
        blocks schema changes only, not reads or writes. The scan of every alias can
        outlast the app's 60 s statement timeout, so this transaction allows 10 minutes;
        waiting for the lock behind a schema change is capped at 30 s, so the command
        fails (and can be re-run) instead of hanging.
        """
        await session.execute(text("SET LOCAL statement_timeout = '10min'"))
        await session.execute(text("SET LOCAL lock_timeout = '30s'"))
        await session.execute(
            text(f"ALTER TABLE tag_aliases VALIDATE CONSTRAINT {TAG_ALIAS_FORM_KEY}")
        )

    async def merge_state_violations(self, session: AsyncSession) -> set[str]:
        """G2: merged tags that point nowhere, at themselves, keep an entity link or own
        aliases; and entities linked to more than one active tag (``entity:<id>``).
        """
        target = aliased(CanonicalTagDB)
        bad_merges = await session.execute(
            select(CanonicalTagDB.id)
            .outerjoin(target, target.id == CanonicalTagDB.merged_into_id)
            .where(
                CanonicalTagDB.status == "merged",
                or_(
                    target.id.is_(None),
                    CanonicalTagDB.merged_into_id == CanonicalTagDB.id,
                    CanonicalTagDB.entity_id.is_not(None),
                    exists().where(TagAliasDB.canonical_tag_id == CanonicalTagDB.id),
                ),
            )
        )
        shared_entities = await session.execute(
            select(CanonicalTagDB.entity_id)
            .where(
                CanonicalTagDB.status == "active",
                CanonicalTagDB.entity_id.is_not(None),
            )
            .group_by(CanonicalTagDB.entity_id)
            .having(func.count() > 1)
        )
        return {str(tag_id) for tag_id in bad_merges.scalars().all()} | {
            f"entity:{entity_id}" for entity_id in shared_entities.scalars().all()
        }

    async def tag_counter_drift(self, session: AsyncSession) -> set[str]:
        """G3: active tags whose stored alias or video count differs from a recount.

        A merged tag's counts are deliberately frozen, so only active tags count.
        """
        aliases = tag_alias_count_query().subquery()
        videos = tag_video_count_query().subquery()
        result = await session.execute(
            select(CanonicalTagDB.id)
            .outerjoin(aliases, aliases.c.canonical_tag_id == CanonicalTagDB.id)
            .outerjoin(videos, videos.c.canonical_tag_id == CanonicalTagDB.id)
            .where(
                CanonicalTagDB.status == "active",
                or_(
                    CanonicalTagDB.alias_count
                    != func.coalesce(aliases.c.alias_count, 0),
                    CanonicalTagDB.video_count
                    != func.coalesce(videos.c.video_count, 0),
                ),
            )
        )
        return {str(tag_id) for tag_id in result.scalars().all()}
