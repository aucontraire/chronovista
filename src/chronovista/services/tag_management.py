"""
Tag management service for CLI curation operations.

Orchestrates merge, split, undo, rename, classify, deprecate, and collision
review operations on the canonical tag system. All mutations are atomic
(single transaction) and logged to tag_operation_logs with self-contained
rollback_data for undo capability.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import CanonicalTag as CanonicalTagDB
from chronovista.db.models import EntityAlias as EntityAliasDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TagAlias as TagAliasDB
from chronovista.db.models import TagOperationLog as TagOperationLogDB
from chronovista.models.enums import (
    ENTITY_PRODUCING_TYPES,
    TAG_ONLY_ENTITY_TYPES,
    DiscoveryMethod,
    EntityAliasType,
    EntityType,
    TagOperationType,
    TagStatus,
)
from chronovista.models.tag_operation_log import TagOperationLogCreate
from chronovista.repositories.canonical_tag_repository import (
    CanonicalTagRepository,
    alias_form_differs,
    tag_alias_count_query,
    tag_video_count_query,
)
from chronovista.repositories.entity_alias_repository import EntityAliasRepository
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.repositories.tag_alias_repository import TagAliasRepository
from chronovista.repositories.tag_operation_log_repository import (
    TagOperationLogRepository,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result types — service-layer return types for CLI formatting
# ---------------------------------------------------------------------------


@dataclass
class MergeResult:
    """Result of a merge operation."""

    source_tags: list[str]
    target_tag: str
    aliases_moved: int
    new_alias_count: int
    new_video_count: int
    operation_id: uuid.UUID
    entity_hint: str | None = None


@dataclass
class OrphanRepair:
    """One alias repaired (register G1).

    ``orphan``: moved off a merged canonical tag onto its merge target. ``form``: left on
    its active or deprecated tag, given that tag's normalized form (Feature 121).
    """

    alias_id: uuid.UUID
    raw_form: str
    from_canonical_tag_id: uuid.UUID
    to_canonical_tag_id: uuid.UUID
    from_normalized_form: str
    to_normalized_form: str
    kind: Literal["orphan", "form"] = "orphan"


@dataclass
class OrphanSkip:
    """An orphan left alone, with the reason it could not be repaired."""

    alias_id: uuid.UUID
    raw_form: str
    reason: str


AliasFormKeyOutcome = Literal[
    "validated", "already_valid", "would_validate", "skipped_violations", "failed"
]


@dataclass
class OrphanRepairReport:
    """Result of an orphaned-alias repair (dry-run or applied).

    ``constraint`` is what happened to ``fk_tag_aliases_tag_form`` (FR-020):
    ``validated``, ``already_valid``, ``would_validate`` (dry run),
    ``skipped_violations`` (``violations`` rows still break it) or ``failed``.
    """

    dry_run: bool
    repaired: list[OrphanRepair]
    skipped: list[OrphanSkip]
    operation_id: uuid.UUID | None = None
    tags_recounted: int = 0
    constraint: AliasFormKeyOutcome = field(kw_only=True)
    violations: int = 0

    @property
    def repaired_count(self) -> int:
        """Orphans re-pointed (form fixes are counted by ``forms_fixed``)."""
        return sum(1 for r in self.repaired if r.kind == "orphan")

    @property
    def forms_fixed(self) -> int:
        return sum(1 for r in self.repaired if r.kind == "form")

    @property
    def key_left_unvalidated(self) -> bool:
        """The run ended with the key unvalidated: the CLI exits 1."""
        return self.constraint in ("skipped_violations", "failed")

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)


@dataclass
class SplitResult:
    """Result of a split operation."""

    original_tag: str
    new_tag: str
    new_canonical_form: str
    new_normalized_form: str
    aliases_moved: int
    original_alias_count: int
    original_video_count: int
    new_alias_count: int
    new_video_count: int
    operation_id: uuid.UUID


@dataclass
class RenameResult:
    """Result of a rename operation."""

    normalized_form: str
    old_form: str
    new_form: str
    operation_id: uuid.UUID


@dataclass
class ClassifyResult:
    """Result of a classify operation."""

    normalized_form: str
    canonical_form: str
    entity_type: str
    entity_created: bool
    entity_alias_count: int
    operation_id: uuid.UUID


@dataclass
class DeprecateResult:
    """Result of a deprecate operation."""

    normalized_form: str
    canonical_form: str
    alias_count: int
    operation_id: uuid.UUID


@dataclass
class UndoResult:
    """Result of an undo operation."""

    operation_type: str
    operation_id: uuid.UUID
    details: str


class TagFootprintMatch(BaseModel):
    """A canonical tag matching an entity/candidate by name, with its claim delta (F097).

    ``would_newly_associate`` is the count of the tag's videos NOT already
    associated with the entity (SC-008, no double-count). ``owned_by_entity_id``
    is the tag's current owner, if any — set and different from the target means
    a link would re-assign ownership.
    """

    normalized_form: str
    would_newly_associate: int
    owned_by_entity_id: uuid.UUID | None = None


@dataclass
class MergePreviewResult:
    """Read-only preview of a merge's impact (no mutation)."""

    source_tags: list[str]
    target_tag: str
    resulting_alias_count: int
    resulting_video_count: int
    source_alias_count: int
    source_video_count: int


@dataclass
class CollisionGroup:
    """A group of aliases that may represent a diacritic collision."""

    canonical_form: str
    normalized_form: str
    canonical_tag_id: uuid.UUID
    aliases: list[dict[str, Any]] = field(default_factory=list)
    total_occurrence_count: int = 0


class UndoNotImplementedError(Exception):
    """Raised when undo for a specific operation type is not yet implemented."""

    pass


class TagManagementService:
    """
    Service for managing canonical tags via CLI curation operations.

    All operations are atomic (single transaction), logged with self-contained
    rollback data, and reversible via the undo mechanism.
    """

    def __init__(
        self,
        canonical_tag_repo: CanonicalTagRepository,
        tag_alias_repo: TagAliasRepository,
        named_entity_repo: NamedEntityRepository,
        entity_alias_repo: EntityAliasRepository,
        operation_log_repo: TagOperationLogRepository,
    ) -> None:
        self._canonical_tag_repo = canonical_tag_repo
        self._tag_alias_repo = tag_alias_repo
        self._named_entity_repo = named_entity_repo
        self._entity_alias_repo = entity_alias_repo
        self._operation_log_repo = operation_log_repo

    async def tag_footprint(
        self,
        session: AsyncSession,
        *,
        normalized_form: str,
        associated_video_ids: set[str] | None = None,
    ) -> list[TagFootprintMatch]:
        """Compute an entity/candidate's claimable tag footprint (Feature 097).

        A canonical tag matches by name (``normalized_form`` is unique, so at most
        one match). The claim delta is the tag's videos minus a baseline:
        ``associated_video_ids`` (the entity's current association set — all arms —
        for the post-approval view, SC-008) when provided, else the derived
        alias-tag coverage for the name (the pre-approval view, where the entity
        does not exist yet). Returns ``[]`` when no canonical tag matches.
        """
        tag = await self._canonical_tag_repo.get_by_normalized_form(
            session, normalized_form
        )
        if tag is None:
            return []
        tag_video_ids = await self._canonical_tag_repo.get_video_ids_by_normalized_form(
            session, normalized_form
        )
        if associated_video_ids is None:
            baseline = await self._canonical_tag_repo.get_name_matched_video_ids(
                session, normalized_form
            )
        else:
            baseline = associated_video_ids
        return [
            TagFootprintMatch(
                normalized_form=normalized_form,
                would_newly_associate=len(tag_video_ids - baseline),
                owned_by_entity_id=tag.entity_id,
            )
        ]

    # -------------------------------------------------------------------
    # Shared private utilities
    # -------------------------------------------------------------------

    async def _validate_active_tag(
        self, session: AsyncSession, normalized_form: str
    ) -> CanonicalTagDB:
        """
        Look up a canonical tag by normalized form and validate it is active.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        normalized_form : str
            Normalized form to look up.

        Returns
        -------
        CanonicalTagDB
            The active canonical tag.

        Raises
        ------
        ValueError
            If the tag does not exist or is not active.
        """
        tag = await self._canonical_tag_repo.get_by_normalized_form(
            session, normalized_form
        )
        if tag is None:
            # Check if it exists with any status
            any_status_tag = await self._canonical_tag_repo.get_by_normalized_form(
                session, normalized_form, status="merged"
            )
            if any_status_tag is None:
                any_status_tag = await self._canonical_tag_repo.get_by_normalized_form(
                    session, normalized_form, status="deprecated"
                )
            if any_status_tag is not None:
                raise ValueError(
                    f"Tag '{normalized_form}' exists but has status "
                    f"'{any_status_tag.status}' (expected 'active')"
                )
            raise ValueError(f"Tag '{normalized_form}' not found")
        return tag

    async def _recalculate_counts(
        self, session: AsyncSession, canonical_tag_id: uuid.UUID
    ) -> tuple[int, int]:
        """
        Recalculate alias_count and video_count for a canonical tag.

        Counts by the shared builders scoped to the one tag, not a full table
        recount; a tag with no aliases or videos gets 0.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        canonical_tag_id : uuid.UUID
            The canonical tag to recalculate counts for.

        Returns
        -------
        tuple[int, int]
            (alias_count, video_count)
        """
        alias_count, video_count = await self._count_over_tag_ids(
            session, [canonical_tag_id]
        )

        # Update the canonical tag
        await session.execute(
            update(CanonicalTagDB)
            .where(CanonicalTagDB.id == canonical_tag_id)
            .values(alias_count=alias_count, video_count=video_count)
        )

        return alias_count, video_count

    async def _log_operation(
        self,
        session: AsyncSession,
        *,
        operation_type: str,
        source_ids: list[uuid.UUID],
        target_id: uuid.UUID | None,
        alias_ids: list[uuid.UUID],
        reason: str | None,
        rollback_data: dict[str, Any],
        actor: str = "cli",
    ) -> uuid.UUID:
        """
        Create a tag_operation_logs entry for an operation.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        operation_type : str
            One of: merge, split, rename, delete, create.
        source_ids : list[uuid.UUID]
            Source canonical tag IDs involved.
        target_id : Optional[uuid.UUID]
            Target canonical tag ID (if applicable).
        alias_ids : list[uuid.UUID]
            Affected alias IDs.
        reason : Optional[str]
            Human-readable reason for the operation.
        rollback_data : dict[str, Any]
            Self-contained data for reversing the operation.
        actor : str
            Actor string recorded as ``performed_by`` (default ``"cli"`` to
            preserve existing CLI behavior). API/web callers pass the web
            actor (e.g. ``"user:local"``) so operations are attributed to the
            correct source (FR-018).

        Returns
        -------
        uuid.UUID
            The operation log entry ID.
        """
        # Convert UUID objects to strings for JSONB serialization.
        # source_canonical_ids and affected_alias_ids are JSONB columns;
        # Python's json.dumps() cannot serialize uuid.UUID objects.
        serialized_source_ids = [str(s) for s in source_ids]
        serialized_alias_ids = [str(a) for a in alias_ids]

        log_create = TagOperationLogCreate(
            operation_type=operation_type,
            source_canonical_ids=serialized_source_ids,
            target_canonical_id=target_id,
            affected_alias_ids=serialized_alias_ids,
            reason=reason,
            rollback_data=rollback_data,
            performed_by=actor,
        )
        log_entry = await self._operation_log_repo.create(session, obj_in=log_create)
        logger.info(
            "Operation logged: type=%s, id=%s, sources=%s, target=%s",
            operation_type,
            log_entry.id,
            [str(s) for s in source_ids],
            str(target_id) if target_id else None,
        )
        return log_entry.id

    # -------------------------------------------------------------------
    # Public operation methods (stubs — implemented in later phases)
    # -------------------------------------------------------------------

    async def merge_preview(
        self,
        session: AsyncSession,
        source_normalized_forms: list[str],
        target_normalized_form: str,
    ) -> MergePreviewResult:
        """
        Compute the exact impact of a merge without mutating any data.

        Validates the same way ``merge`` does (non-empty sources, no
        self-merge, all tags active) so the preview matches what the merge
        would actually produce, then computes resulting counts over the union
        of source + target tags. Video count is a distinct count, so a video
        tagged with more than one selected tag is counted once (Feature 056,
        FR-008a). This method performs only SELECTs.

        Parameters
        ----------
        session : AsyncSession
            Database session (no transaction mutation occurs).
        source_normalized_forms : list[str]
            Normalized forms of the source tags to be absorbed.
        target_normalized_form : str
            Normalized form of the surviving target tag.

        Returns
        -------
        MergePreviewResult
            Exact resulting alias and video counts, plus source-only context.

        Raises
        ------
        ValueError
            If validation fails (empty sources, self-merge, missing/non-active).
        """
        if not source_normalized_forms:
            raise ValueError("At least one source tag is required")

        target = await self._validate_active_tag(session, target_normalized_form)

        for src_form in source_normalized_forms:
            if src_form == target_normalized_form:
                raise ValueError(f"Cannot merge tag '{src_form}' into itself")

        sources: list[CanonicalTagDB] = []
        for src_form in source_normalized_forms:
            sources.append(await self._validate_active_tag(session, src_form))

        source_ids = [s.id for s in sources]
        union_ids = [*source_ids, target.id]

        resulting_alias, resulting_video = await self._count_over_tag_ids(
            session, union_ids
        )
        source_alias, source_video = await self._count_over_tag_ids(session, source_ids)

        return MergePreviewResult(
            source_tags=[s.canonical_form for s in sources],
            target_tag=target.canonical_form,
            resulting_alias_count=resulting_alias,
            resulting_video_count=resulting_video,
            source_alias_count=source_alias,
            source_video_count=source_video,
        )

    async def _count_over_tag_ids(
        self, session: AsyncSession, canonical_tag_ids: list[uuid.UUID]
    ) -> tuple[int, int]:
        """
        Count aliases and distinct videos across a set of canonical tags.

        Read-only. Video count uses ``COUNT(DISTINCT video_id)`` so videos
        shared across the given tags are counted once. ``_recalculate_counts``
        writes its result for one tag.
        """
        if not canonical_tag_ids:
            return 0, 0

        # By the shared builders (register G3). An alias belongs to one tag, so the
        # per-tag alias counts sum exactly; a video shared by two tags counts once.
        aliases = tag_alias_count_query(canonical_tag_ids).subquery()
        alias_count_result = await session.execute(
            select(func.coalesce(func.sum(aliases.c.alias_count), 0))
        )
        # coalesce(sum(count)) is numeric in Postgres; the count is an int.
        alias_count: int = int(alias_count_result.scalar_one())
        video_count_result = await session.execute(
            tag_video_count_query(canonical_tag_ids, grouped=False)
        )
        video_count: int = int(video_count_result.scalar_one())

        return alias_count, video_count

    async def merge(
        self,
        session: AsyncSession,
        source_normalized_forms: list[str],
        target_normalized_form: str,
        *,
        reason: str | None = None,
        actor: str = "cli",
    ) -> MergeResult:
        """
        Merge one or more source canonical tags into a target.

        Reassigns all aliases from source tags to the target, marks sources
        as merged, recalculates target counts, and logs the operation with
        self-contained rollback data.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        source_normalized_forms : list[str]
            Normalized forms of source tags to merge.
        target_normalized_form : str
            Normalized form of the target tag.
        reason : Optional[str]
            Human-readable reason for the merge.

        Returns
        -------
        MergeResult
            Summary of the merge for CLI display.

        Raises
        ------
        ValueError
            If validation fails (self-merge, missing tags, non-active tags).
        """
        if not source_normalized_forms:
            raise ValueError("At least one source tag is required")

        # Validate target
        target = await self._validate_active_tag(session, target_normalized_form)

        # Validate no self-merge
        for src_form in source_normalized_forms:
            if src_form == target_normalized_form:
                raise ValueError(f"Cannot merge tag '{src_form}' into itself")

        # Validate all sources are active
        sources: list[CanonicalTagDB] = []
        for src_form in source_normalized_forms:
            src = await self._validate_active_tag(session, src_form)
            sources.append(src)

        # Build rollback data
        rollback_sources = []
        all_moved_alias_ids: list[uuid.UUID] = []
        total_aliases_moved = 0

        for src in sources:
            # Get all aliases for this source
            alias_result = await session.execute(
                select(TagAliasDB).where(TagAliasDB.canonical_tag_id == src.id)
            )
            source_aliases = list(alias_result.scalars().all())
            alias_ids = [a.id for a in source_aliases]

            rollback_sources.append(
                {
                    "canonical_tag_id": str(src.id),
                    "previous_status": src.status,
                    "previous_alias_count": src.alias_count,
                    "previous_video_count": src.video_count,
                    "previous_entity_type": (
                        src.entity_type if src.entity_type else None
                    ),
                    "previous_entity_id": (
                        str(src.entity_id) if src.entity_id else None
                    ),
                    "alias_ids": [str(a) for a in alias_ids],
                }
            )

            # Reassign aliases to target — update both FK and normalized_form
            # so that the lookup path (raw_form -> normalized_form -> canonical_tag)
            # remains consistent after the merge.
            if alias_ids:
                await session.execute(
                    update(TagAliasDB)
                    .where(TagAliasDB.canonical_tag_id == src.id)
                    .values(
                        canonical_tag_id=target.id,
                        normalized_form=target.normalized_form,
                    )
                )
                all_moved_alias_ids.extend(alias_ids)
                total_aliases_moved += len(alias_ids)

            # Mark source as merged, and drop its entity link.
            #
            # A merged tag owns nothing: its aliases have just moved to the
            # target, so it cannot reach a video and has no business claiming
            # an entity. Leaving entity_id set makes the column mean two
            # different things — "this tag represents an entity" and "this tag
            # used to" — and every caller then has to remember to filter on
            # status or it will count one entity as having two linked tags.
            # ``previous_entity_id`` above preserves it for undo.
            src.status = TagStatus.MERGED.value
            src.merged_into_id = target.id
            src.entity_id = None
            session.add(src)

        rollback_data = {
            "sources": rollback_sources,
            "target": {
                "canonical_tag_id": str(target.id),
                "previous_alias_count": target.alias_count,
                "previous_video_count": target.video_count,
            },
        }

        # Recalculate target counts
        new_alias_count, new_video_count = await self._recalculate_counts(
            session, target.id
        )

        # Log operation
        operation_id = await self._log_operation(
            session,
            operation_type=TagOperationType.MERGE.value,
            source_ids=[s.id for s in sources],
            target_id=target.id,
            alias_ids=all_moved_alias_ids,
            reason=reason,
            rollback_data=rollback_data,
            actor=actor,
        )

        # FR-005a: entity hint if target is unclassified but sources had types
        entity_hint = None
        if target.entity_type is None:
            source_types = [s.entity_type for s in sources if s.entity_type is not None]
            if source_types:
                entity_hint = (
                    f"Source tag(s) had entity type(s): "
                    f"{', '.join(source_types)}. "
                    f"Consider classifying target '{target_normalized_form}'."
                )

        logger.info(
            "Merge complete: %s -> %s, %d aliases moved",
            [s.normalized_form for s in sources],
            target_normalized_form,
            total_aliases_moved,
        )

        return MergeResult(
            source_tags=[s.normalized_form for s in sources],
            target_tag=target_normalized_form,
            aliases_moved=total_aliases_moved,
            new_alias_count=new_alias_count,
            new_video_count=new_video_count,
            operation_id=operation_id,
            entity_hint=entity_hint,
        )

    async def split(
        self,
        session: AsyncSession,
        normalized_form: str,
        alias_raw_forms: list[str],
        *,
        reason: str | None = None,
        actor: str = "cli",
    ) -> SplitResult:
        """
        Split specific aliases from a canonical tag into a new canonical tag.

        Creates a new canonical tag from the specified aliases, using the
        existing select_canonical_form algorithm and TagNormalizationService
        for normalized form computation.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        normalized_form : str
            Normalized form of the source tag to split from.
        alias_raw_forms : list[str]
            Raw forms of aliases to move to the new tag.
        reason : Optional[str]
            Human-readable reason for the split.

        Returns
        -------
        SplitResult
            Summary of the split for CLI display.

        Raises
        ------
        ValueError
            If validation fails.
        """
        from chronovista.services.tag_normalization import TagNormalizationService

        if not alias_raw_forms:
            raise ValueError("At least one alias must be specified for split")

        # Validate source tag is active
        source_tag = await self._validate_active_tag(session, normalized_form)

        # Get all aliases for the source tag
        all_aliases_result = await session.execute(
            select(TagAliasDB).where(TagAliasDB.canonical_tag_id == source_tag.id)
        )
        all_aliases = list(all_aliases_result.scalars().all())
        all_raw_forms = {a.raw_form for a in all_aliases}

        # Validate all specified aliases belong to this tag (all-or-nothing FR-010)
        invalid_aliases = [rf for rf in alias_raw_forms if rf not in all_raw_forms]
        if invalid_aliases:
            raise ValueError(
                f"Alias(es) not found on tag '{normalized_form}': "
                f"{', '.join(invalid_aliases)}"
            )

        # Ensure at least one alias remains on the original tag
        remaining_count = len(all_aliases) - len(alias_raw_forms)
        if remaining_count < 1:
            raise ValueError(
                f"Cannot split all aliases from '{normalized_form}'. "
                "At least one alias must remain. Use 'deprecate' to remove a tag entirely."
            )

        # Select canonical form from moved aliases using existing algorithm
        normalization_service = TagNormalizationService()
        moved_aliases = [a for a in all_aliases if a.raw_form in alias_raw_forms]
        forms_with_counts = [(a.raw_form, a.occurrence_count) for a in moved_aliases]
        new_canonical_form = normalization_service.select_canonical_form(
            forms_with_counts
        )

        # Compute normalized form
        new_normalized_form = normalization_service.normalize(new_canonical_form)
        if new_normalized_form is None:
            raise ValueError(
                f"Normalization of '{new_canonical_form}' produced empty result"
            )

        # Check for collision with existing active or deprecated tag (FR-010)
        existing = await self._canonical_tag_repo.get_by_normalized_form(
            session, new_normalized_form
        )
        if existing is not None:
            raise ValueError(
                f"Normalized form '{new_normalized_form}' already exists as an "
                f"active canonical tag. Consider using 'merge' instead."
            )
        # Also check deprecated
        existing_deprecated = await self._canonical_tag_repo.get_by_normalized_form(
            session, new_normalized_form, status="deprecated"
        )
        if existing_deprecated is not None:
            raise ValueError(
                f"Normalized form '{new_normalized_form}' already exists as a "
                f"deprecated canonical tag."
            )

        # Create new canonical tag
        from chronovista.models.canonical_tag import CanonicalTagCreate

        new_tag_create = CanonicalTagCreate(
            canonical_form=new_canonical_form,
            normalized_form=new_normalized_form,
            alias_count=0,
            video_count=0,
        )
        new_tag = await self._canonical_tag_repo.create(session, obj_in=new_tag_create)

        # Reassign aliases to the new tag
        moved_alias_ids = [a.id for a in moved_aliases]
        # An alias's form is its tag's form (register G1), as merge writes it.
        await session.execute(
            update(TagAliasDB)
            .where(TagAliasDB.id.in_(moved_alias_ids))
            .values(
                canonical_tag_id=new_tag.id, normalized_form=new_tag.normalized_form
            )
        )

        # Build rollback data
        rollback_data = {
            "original_canonical_id": str(source_tag.id),
            "created_canonical_id": str(new_tag.id),
            "moved_alias_ids": [str(a) for a in moved_alias_ids],
            "previous_counts": {
                "original_alias_count": source_tag.alias_count,
                "original_video_count": source_tag.video_count,
            },
        }

        # Recalculate counts on both tags
        orig_alias_count, orig_video_count = await self._recalculate_counts(
            session, source_tag.id
        )
        new_alias_count, new_video_count = await self._recalculate_counts(
            session, new_tag.id
        )

        # Log operation
        operation_id = await self._log_operation(
            session,
            operation_type=TagOperationType.SPLIT.value,
            source_ids=[source_tag.id],
            target_id=new_tag.id,
            alias_ids=moved_alias_ids,
            reason=reason,
            rollback_data=rollback_data,
            actor=actor,
        )

        logger.info(
            "Split complete: %s -> %s, %d aliases moved",
            normalized_form,
            new_normalized_form,
            len(moved_alias_ids),
        )

        return SplitResult(
            original_tag=normalized_form,
            new_tag=new_normalized_form,
            new_canonical_form=new_canonical_form,
            new_normalized_form=new_normalized_form,
            aliases_moved=len(moved_alias_ids),
            original_alias_count=orig_alias_count,
            original_video_count=orig_video_count,
            new_alias_count=new_alias_count,
            new_video_count=new_video_count,
            operation_id=operation_id,
        )

    async def repair_orphaned_aliases(
        self,
        session: AsyncSession,
        *,
        dry_run: bool,
        actor: str = "cli",
    ) -> OrphanRepairReport:
        """Re-point aliases stranded on merged canonical tags at their target.

        A merge reassigns the source's aliases to the target and rewrites their
        ``normalized_form``. Aliases that were never moved sit on a deprecated
        tag: the canonical relationship cannot reach them, because a merged tag
        holds no ``entity_id``, while anything matching on
        ``tag_aliases.normalized_form`` still finds them. The two entity
        association paths therefore disagree by exactly the videos those rows
        reach — and the rows are invisible in the UI, since canonical-tag search
        filters to ``status = 'active'``.

        Completing the move is what a merge would have done. Each tag records
        ``merged_into_id``, so the destination is read rather than inferred; an
        orphan whose target is missing or itself merged is reported and left
        alone rather than guessed at.

        Idempotent: a second run finds nothing. One transaction, rolled back
        entirely on ``dry_run``.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        dry_run : bool
            Compute the report without writing.
        actor : str
            Recorded as ``performed_by`` on the operation log.

        Returns
        -------
        OrphanRepairReport
            What was (or would be) moved, plus what was skipped and why.
        """
        orphan_rows = (
            await session.execute(
                select(TagAliasDB, CanonicalTagDB)
                .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
                .where(CanonicalTagDB.status == "merged")
                .order_by(TagAliasDB.id)
            )
        ).all()

        repairs: list[OrphanRepair] = []
        skipped: list[OrphanSkip] = []

        for alias, source_tag in orphan_rows:
            target_id = source_tag.merged_into_id
            if target_id is None:
                skipped.append(
                    OrphanSkip(
                        alias_id=alias.id,
                        raw_form=alias.raw_form,
                        reason="source tag is merged but records no merged_into_id",
                    )
                )
                continue

            target = await session.get(CanonicalTagDB, target_id)
            if target is None:
                skipped.append(
                    OrphanSkip(
                        alias_id=alias.id,
                        raw_form=alias.raw_form,
                        reason=f"merge target {target_id} no longer exists",
                    )
                )
                continue
            if target.status == "merged":
                # Chasing a chain of merges would need cycle detection and a
                # decision about which link is authoritative. Surface it.
                skipped.append(
                    OrphanSkip(
                        alias_id=alias.id,
                        raw_form=alias.raw_form,
                        reason="merge target is itself merged (chained merge)",
                    )
                )
                continue

            repairs.append(
                OrphanRepair(
                    alias_id=alias.id,
                    raw_form=alias.raw_form,
                    from_canonical_tag_id=source_tag.id,
                    to_canonical_tag_id=target.id,
                    from_normalized_form=alias.normalized_form,
                    to_normalized_form=target.normalized_form,
                )
            )

        # Form fixes (Feature 121, FR-018): an alias on an active or deprecated tag
        # whose form differs from its tag's keeps its tag and takes its form, as
        # fk_tag_aliases_tag_form requires; the key can't be validated until none is left.
        mismatched = (
            await session.execute(
                select(TagAliasDB, CanonicalTagDB)
                .join(CanonicalTagDB, CanonicalTagDB.id == TagAliasDB.canonical_tag_id)
                .where(
                    CanonicalTagDB.status != "merged",
                    alias_form_differs(),
                )
                .order_by(TagAliasDB.id)
            )
        ).all()
        for alias, tag in mismatched:
            repairs.append(
                OrphanRepair(
                    alias_id=alias.id,
                    raw_form=alias.raw_form,
                    from_canonical_tag_id=tag.id,
                    to_canonical_tag_id=tag.id,
                    from_normalized_form=alias.normalized_form,
                    to_normalized_form=tag.normalized_form,
                    kind="form",
                )
            )

        operation_id: uuid.UUID | None = None
        # The targets gained aliases (register G3). The merged sources' counts are
        # frozen, as after a merge, and a form fix moves nothing, so only the orphans'
        # targets are recounted, in id order so concurrent writers lock tags alike.
        recount_ids = sorted(
            {r.to_canonical_tag_id for r in repairs if r.kind == "orphan"}
        )

        if repairs and not dry_run:
            for r in repairs:
                # Only if the alias is still where it was read: a merge or split
                # since then has already put it right, and must not be undone.
                await session.execute(
                    update(TagAliasDB)
                    .where(
                        TagAliasDB.id == r.alias_id,
                        TagAliasDB.canonical_tag_id == r.from_canonical_tag_id,
                    )
                    .values(
                        canonical_tag_id=r.to_canonical_tag_id,
                        normalized_form=r.to_normalized_form,
                    )
                )
            for tag_id in recount_ids:
                await self._recalculate_counts(session, tag_id)

            # The orphans exist because something skipped the operation log.
            # Repairing them without one would repeat that mistake, and there
            # would be no way to reverse this.
            operation_id = await self._log_operation(
                session,
                operation_type=TagOperationType.REPAIR.value,
                source_ids=sorted({r.from_canonical_tag_id for r in repairs}),
                target_id=None,
                alias_ids=[r.alias_id for r in repairs],
                reason="Re-point stranded aliases and give aliases their tag's form",
                rollback_data={
                    "aliases": [
                        {
                            "alias_id": str(r.alias_id),
                            "previous_canonical_tag_id": str(r.from_canonical_tag_id),
                            "previous_normalized_form": r.from_normalized_form,
                            "kind": r.kind,
                        }
                        for r in repairs
                    ]
                },
                actor=actor,
            )
            await session.commit()
        elif not dry_run:
            # Idempotent no-op: nothing to move, nothing to log.
            await session.commit()
        else:
            await session.rollback()

        constraint, violations = await self._validate_alias_form_key(
            session, dry_run=dry_run, pending=[r.alias_id for r in repairs]
        )
        return OrphanRepairReport(
            dry_run=dry_run,
            repaired=repairs,
            skipped=skipped,
            operation_id=operation_id,
            tags_recounted=len(recount_ids),
            constraint=constraint,
            violations=violations,
        )

    async def _validate_alias_form_key(
        self, session: AsyncSession, *, dry_run: bool, pending: list[uuid.UUID]
    ) -> tuple[AliasFormKeyOutcome, int]:
        """Validate ``fk_tag_aliases_tag_form`` once nothing breaks it (FR-020).

        Runs after the repair has committed, so a failed validation leaves the repairs
        in place and the key ``NOT VALID``. Returns ``(outcome, violations)``; see
        ``OrphanRepairReport.constraint``. A dry run counts the violations its plan
        would leave (``pending`` is what the plan fixes) and validates nothing.
        """
        if await self._canonical_tag_repo.alias_form_key_is_valid(session):
            return "already_valid", 0
        left = await self._canonical_tag_repo.alias_form_key_violations(
            session, excluding=pending if dry_run else ()
        )
        if left:
            return "skipped_violations", left
        if dry_run:
            return "would_validate", 0
        try:
            await self._canonical_tag_repo.validate_alias_form_key(session)
            await session.commit()
        except DBAPIError as exc:
            await session.rollback()
            # The error's text names the offending alias's form (library content,
            # FR-023a), so only its type is logged.
            logger.warning(
                "Validating fk_tag_aliases_tag_form failed: %s", type(exc).__name__
            )
            return "failed", 0
        return "validated", 0

    async def undo(
        self,
        session: AsyncSession,
        operation_id: uuid.UUID,
    ) -> UndoResult:
        """
        Undo a previously logged operation.

        Looks up the operation by ID, dispatches to the appropriate undo
        handler based on operation type, marks the log entry as rolled back,
        and returns a summary for CLI display.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        operation_id : uuid.UUID
            The operation log entry ID to undo.

        Returns
        -------
        UndoResult
            Summary of the undo for CLI display.

        Raises
        ------
        ValueError
            If the operation is not found, already undone, or has an unknown type.
        UndoNotImplementedError
            If undo for the operation type is not yet implemented.
        """
        # Look up the operation
        log_entry = await self._operation_log_repo.get(session, operation_id)
        if log_entry is None:
            raise ValueError(f"Operation '{operation_id}' not found")

        if log_entry.rolled_back is True:
            raise ValueError(f"Operation '{operation_id}' has already been undone")

        # Dispatch based on operation type
        op_type = log_entry.operation_type
        if op_type == TagOperationType.MERGE.value:
            details = await self._undo_merge(session, log_entry)
        elif op_type == TagOperationType.SPLIT.value:
            details = await self._undo_split(session, log_entry)
        elif op_type == TagOperationType.RENAME.value:
            details = await self._undo_rename(session, log_entry)
        elif op_type == TagOperationType.CREATE.value:
            details = await self._undo_classify(session, log_entry)
        elif op_type == TagOperationType.DELETE.value:
            details = await self._undo_deprecate(session, log_entry)
        elif op_type == TagOperationType.REPAIR.value:
            details = await self._undo_repair(session, log_entry)
        else:
            raise ValueError(f"Unknown operation type: {op_type}")

        # Mark the log entry as rolled back
        log_entry.rolled_back = True
        log_entry.rolled_back_at = datetime.now(UTC)
        session.add(log_entry)

        logger.info(
            "Undo complete: type=%s, operation_id=%s",
            op_type,
            operation_id,
        )

        return UndoResult(
            operation_type=op_type,
            operation_id=operation_id,
            details=details,
        )

    async def list_recent_operations(
        self,
        session: AsyncSession,
        *,
        limit: int = 20,
    ) -> list[TagOperationLogDB]:
        """List recent operations from the audit log."""
        return await self._operation_log_repo.get_recent(session, limit=limit)

    async def rename(
        self,
        session: AsyncSession,
        normalized_form: str,
        new_display_form: str,
        *,
        reason: str | None = None,
        actor: str = "cli",
    ) -> RenameResult:
        """
        Rename a canonical tag's display form (canonical_form).

        Updates the canonical_form on the tag without changing the
        normalized_form or any alias mappings. Logged with rollback data
        for undo capability.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        normalized_form : str
            Normalized form of the tag to rename.
        new_display_form : str
            New display form (canonical_form) for the tag.
        reason : Optional[str]
            Human-readable reason for the rename.

        Returns
        -------
        RenameResult
            Summary of the rename for CLI display.

        Raises
        ------
        ValueError
            If the tag is not found/active or new_display_form is empty.
        """
        # Validate new display form is not empty
        new_display_form = new_display_form.strip()
        if not new_display_form:
            raise ValueError("New display form cannot be empty")

        # Validate tag is active
        tag = await self._validate_active_tag(session, normalized_form)

        old_form = tag.canonical_form

        # Update canonical_form
        tag.canonical_form = new_display_form
        session.add(tag)

        # Build rollback data
        rollback_data = {
            "canonical_id": str(tag.id),
            "previous_form": old_form,
            "new_form": new_display_form,
        }

        # Log operation
        operation_id = await self._log_operation(
            session,
            operation_type=TagOperationType.RENAME.value,
            source_ids=[tag.id],
            target_id=None,
            alias_ids=[],
            reason=reason,
            rollback_data=rollback_data,
            actor=actor,
        )

        logger.info(
            "Rename complete: '%s' -> '%s' (normalized: %s)",
            old_form,
            new_display_form,
            normalized_form,
        )

        return RenameResult(
            normalized_form=normalized_form,
            old_form=old_form,
            new_form=new_display_form,
            operation_id=operation_id,
        )

    async def classify(
        self,
        session: AsyncSession,
        normalized_form: str,
        entity_type: EntityType,
        *,
        force: bool = False,
        reason: str | None = None,
        description: str | None = None,
        auto_case: bool = True,
        link_entity_id: uuid.UUID | None = None,
        display_name: str | None = None,
        external_ids: dict[str, Any] | None = None,
        actor: str = "cli",
    ) -> ClassifyResult:
        """
        Classify a canonical tag with an entity type.

        For entity-producing types (person, organization, place, event, work,
        technical_term), creates or links a NamedEntity record and copies
        tag aliases as entity aliases. For tag-only types (topic, descriptor),
        only sets entity_type on the canonical tag with no entity record.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        normalized_form : str
            Normalized form of the tag to classify.
        entity_type : EntityType
            The entity type to assign.
        force : bool
            If True, override existing classification.
        reason : Optional[str]
            Human-readable reason for the classification.
        description : Optional[str]
            Entity description. If not provided, falls back to reason.
        auto_case : bool
            If True (default), auto-title-case the canonical form for
            entity-producing types when it is not already title-cased.
        display_name : Optional[str]
            Explicit entity display name (verbatim). When provided, the
            created entity's ``canonical_name`` is this value exactly (no
            ``str.title()`` re-casing), while the normalized form is still
            derived from it so the tag link is matched case-insensitively
            (FR-009/FR-011). When ``None``, the auto-derived name is used
            (FR-010, backward compatible).
        actor : str
            Actor string recorded in the operation log (default ``"cli"``;
            API/web callers pass ``"user:local"`` — FR-018).

        Returns
        -------
        ClassifyResult
            Summary of the classification for CLI display.

        Raises
        ------
        ValueError
            If the tag is not found/active or already classified without force.
        """
        from chronovista.models.entity_alias import EntityAliasCreate
        from chronovista.models.named_entity import NamedEntityCreate
        from chronovista.services.entity_creation import create_and_ground_entity

        # 1. Validate tag is active
        tag = await self._validate_active_tag(session, normalized_form)

        # 2. Check existing classification
        previous_entity_type = tag.entity_type
        if previous_entity_type is not None and not force:
            raise ValueError(
                f"Tag '{normalized_form}' is already classified as "
                f"'{previous_entity_type}'. Use --force to override."
            )

        if previous_entity_type is not None and force:
            # If old entity was user_created, delete it and its aliases
            if tag.entity_id is not None:
                old_entity = await self._named_entity_repo.get(session, tag.entity_id)
                if (
                    old_entity is not None
                    and old_entity.discovery_method
                    == DiscoveryMethod.USER_CREATED.value
                ):
                    # The scope selection reads the entity's mentions and proximity
                    # rows, which the delete cascades away, so mark them first (P1).
                    await EntityPairProximityRepository().invalidate_proximity_scopes(
                        session, entity_id=old_entity.id, reason="entity_delete"
                    )
                    # Delete entity aliases for old entity
                    old_aliases_result = await session.execute(
                        select(EntityAliasDB).where(
                            EntityAliasDB.entity_id == old_entity.id
                        )
                    )
                    for old_alias in old_aliases_result.scalars().all():
                        await session.delete(old_alias)
                    await session.flush()
                    # Delete the entity itself
                    await session.delete(old_entity)
                    await session.flush()

            # Clear entity_type and entity_id on the tag
            tag.entity_type = None
            tag.entity_id = None

        # 3. Determine entity-producing vs tag-only types.
        # Single source: chronovista.models.enums.ENTITY_PRODUCING_TYPES / TAG_ONLY_ENTITY_TYPES.
        entity_producing_types = {EntityType(t) for t in ENTITY_PRODUCING_TYPES}
        tag_only_types = {EntityType(t) for t in TAG_ONLY_ENTITY_TYPES}

        created_entity_id: uuid.UUID | None = None
        linked_existing_entity_id: uuid.UUID | None = None
        created_entity_alias_ids: list[uuid.UUID] = []
        entity_created = False

        if entity_type in entity_producing_types:
            from chronovista.services.tag_normalization import TagNormalizationService

            normalizer = TagNormalizationService()

            # 3b. Determine the entity display name and its normalized form.
            # When an explicit display_name is supplied (US2/FR-009), use it
            # verbatim as the entity canonical_name and skip the auto-title-case
            # block entirely — the tag's own canonical_form is left untouched
            # (FR-003). The normalized form is still derived from the chosen
            # name so the tag link/uniqueness stay case-insensitive (FR-011).
            if display_name is not None:
                entity_display_name = display_name
                entity_display_normalized = (
                    normalizer.normalize(display_name) or display_name.lower()
                )
            else:
                if auto_case and not tag.canonical_form.istitle():
                    tag.canonical_form = tag.canonical_form.title()
                    session.add(tag)
                entity_display_name = tag.canonical_form
                entity_display_normalized = tag.normalized_form

            # 3c. --link-entity: link to a specific existing entity by ID
            if link_entity_id is not None:
                target_entity = await self._named_entity_repo.get(
                    session, link_entity_id
                )
                if target_entity is None:
                    raise ValueError(f"Entity '{link_entity_id}' not found.")
                if target_entity.status != "active":
                    raise ValueError(
                        f"Entity '{target_entity.canonical_name}' is not active "
                        f"(status: {target_entity.status})."
                    )
                tag.entity_type = entity_type.value
                tag.entity_id = target_entity.id
                linked_existing_entity_id = target_entity.id
            else:
                # 4. Route creation through the shared core (Feature 101, FR-002/005). The core
                # owns the all-status duplicate lookup, keyed on the SAME normalized value the
                # entity will be stored with (``entity_display_normalized``) — when a custom
                # display_name is supplied it may normalize differently from the tag, so matching
                # on ``tag.normalized_form`` here could miss an existing entity and then hit the
                # global-unique IntegrityError. Classify's policy on a name+type collision is
                # LINK: point the tag at the existing entity and create no new row. Grounding
                # (Feature 067, US3) applies only on the create path; linking leaves the existing
                # entity's own identifiers alone.
                entity_description = description or reason
                entity_create = NamedEntityCreate(
                    canonical_name=entity_display_name,
                    canonical_name_normalized=entity_display_normalized,
                    entity_type=entity_type,
                    description=entity_description,
                    discovery_method=DiscoveryMethod.USER_CREATED,
                    confidence=1.0,
                    external_ids=external_ids or {},
                )
                linked_on_conflict: NamedEntityDB | None = None

                async def _link(found: NamedEntityDB) -> NamedEntityDB | None:
                    nonlocal linked_on_conflict
                    linked_on_conflict = found
                    return found

                entity = await create_and_ground_entity(
                    session,
                    entity_create,
                    on_conflict=_link,
                    entity_repo=self._named_entity_repo,
                    alias_repo=self._entity_alias_repo,
                )
                assert entity is not None
                tag.entity_type = entity_type.value
                tag.entity_id = entity.id
                if linked_on_conflict is not None:
                    linked_existing_entity_id = entity.id
                else:
                    created_entity_id = entity.id
                    entity_created = True
                    # The core created the canonical NAME_VARIANT self-alias; capture its id so
                    # entity_alias_count and the undo rollback_data match the pre-refactor
                    # behavior (the alias block below now runs only for the name-match link).
                    self_alias = (
                        await self._entity_alias_repo.get_by_entity_and_normalized(
                            session, entity.id, entity_display_normalized
                        )
                    )
                    if self_alias is not None:
                        created_entity_alias_ids.append(self_alias.id)

            # Create self-alias (entity display name as name_variant).
            # Tag aliases are NOT copied — they represent YouTube tag
            # variations (show names, SEO tags), not entity name variants.
            #
            # Skipped entirely when linking to an existing entity. A new entity
            # needs a self-alias: its own name is a legitimate pattern to detect
            # in transcripts. An entity that already exists has its own curated
            # aliases, and the tag's form is a YouTube convention that may be
            # nothing like a name anyone says aloud. Writing it here produced
            # zero-occurrence entries on entities the caller only meant to point
            # a tag at, and polluted the detection ruleset (issue #183, FR-004).
            # The create path's canonical self-alias is now made inside the shared core
            # (Feature 101) and its id captured above. Here we only add a self-alias when the tag
            # was LINKED to an existing entity by name match (nothing was created) — that entity
            # may still be missing this display name as a detectable variant.
            if link_entity_id is None and not entity_created:
                entity_id_for_aliases = tag.entity_id
                self_norm = (
                    normalizer.normalize(entity_display_name)
                    or entity_display_name.lower()
                )

                existing_result = await session.execute(
                    select(EntityAliasDB).where(
                        EntityAliasDB.entity_id == entity_id_for_aliases,
                        EntityAliasDB.alias_name_normalized == self_norm,
                    )
                )
                existing_db = existing_result.scalar_one_or_none()

                if existing_db is None:
                    ea_create = EntityAliasCreate(
                        entity_id=entity_id_for_aliases,
                        alias_name=entity_display_name,
                        alias_name_normalized=self_norm,
                        alias_type=EntityAliasType.NAME_VARIANT,
                        occurrence_count=0,
                    )
                    ea_db = await self._entity_alias_repo.create(
                        session, obj_in=ea_create
                    )
                    # Feature 117: an EXISTING entity gains a visible name, which
                    # can make its stored mentions qualify as proximity evidence.
                    await EntityPairProximityRepository().invalidate_proximity_scopes(
                        session, entity_id=entity_id_for_aliases, reason="alias"
                    )
                    await EntityMentionRepository().update_entity_counters(
                        session, [entity_id_for_aliases]
                    )
                    await EntityMentionRepository().update_alias_counters(
                        session, [entity_id_for_aliases]
                    )
                    created_entity_alias_ids.append(ea_db.id)

        elif entity_type in tag_only_types:
            # 5. Tag-only types: set entity_type only
            tag.entity_type = entity_type.value
            # No entity record, no entity_aliases, entity_id stays None

        session.add(tag)

        # 6. Build rollback_data
        rollback_data: dict[str, Any] = {
            "canonical_id": str(tag.id),
            "previous_entity_type": previous_entity_type,
            "new_entity_type": entity_type.value,
            "created_entity_id": (
                str(created_entity_id) if created_entity_id else None
            ),
            "linked_existing_entity_id": (
                str(linked_existing_entity_id) if linked_existing_entity_id else None
            ),
            "created_entity_alias_ids": [
                str(ea_id) for ea_id in created_entity_alias_ids
            ],
            "display_name": display_name,
        }

        # 7. Log operation
        operation_id = await self._log_operation(
            session,
            operation_type=TagOperationType.CREATE.value,
            source_ids=[tag.id],
            target_id=None,
            alias_ids=[],
            reason=reason,
            rollback_data=rollback_data,
            actor=actor,
        )

        logger.info(
            "Classify complete: %s -> %s (entity_created=%s, aliases=%d)",
            normalized_form,
            entity_type.value,
            entity_created,
            len(created_entity_alias_ids),
        )

        # 8. Return ClassifyResult
        return ClassifyResult(
            normalized_form=normalized_form,
            canonical_form=tag.canonical_form,
            entity_type=entity_type.value,
            entity_created=entity_created,
            entity_alias_count=len(created_entity_alias_ids),
            operation_id=operation_id,
        )

    async def classify_top_unclassified(
        self,
        session: AsyncSession,
        *,
        limit: int = 20,
    ) -> list[CanonicalTagDB]:
        """
        Get top unclassified canonical tags by video count.

        Queries active canonical tags that have no entity_type set,
        ordered by video_count descending so the most impactful tags
        are surfaced first for classification.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        limit : int
            Maximum number of tags to return (default 20).

        Returns
        -------
        list[CanonicalTagDB]
            Unclassified active canonical tags, ordered by video_count desc.
        """
        result = await session.execute(
            select(CanonicalTagDB)
            .where(CanonicalTagDB.entity_type.is_(None))
            .where(CanonicalTagDB.status == TagStatus.ACTIVE.value)
            .order_by(CanonicalTagDB.video_count.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_collisions(
        self,
        session: AsyncSession,
        *,
        limit: int | None = None,
        include_reviewed: bool = False,
    ) -> list[CollisionGroup]:
        """
        Get diacritic collision candidates from active canonical tags.

        Detects groups where a single canonical tag has aliases whose
        casefolded forms (after stripping # and whitespace but preserving
        diacritics) are distinct — indicating potential false merges from
        Tier 1 diacritic stripping.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        limit : Optional[int]
            Maximum number of collision groups to return.
        include_reviewed : bool
            If True, include collisions that have been previously reviewed
            (marked via collision_reviewed log entries).

        Returns
        -------
        list[CollisionGroup]
            Collision candidates sorted by total occurrence count descending.
        """
        # Query all active canonical tags with their aliases
        result = await session.execute(
            select(CanonicalTagDB).where(
                CanonicalTagDB.status == TagStatus.ACTIVE.value
            )
        )
        active_tags = list(result.scalars().all())

        # Get reviewed collision tag IDs (if filtering)
        reviewed_tag_ids: set[str] = set()
        if not include_reviewed:
            reviewed_result = await session.execute(
                select(TagOperationLogDB).where(
                    TagOperationLogDB.operation_type == TagOperationType.CREATE.value,
                    TagOperationLogDB.reason == "collision_reviewed",
                    TagOperationLogDB.rolled_back == False,  # noqa: E712
                )
            )
            for log_entry in reviewed_result.scalars().all():
                if log_entry.source_canonical_ids:
                    for sid in log_entry.source_canonical_ids:
                        reviewed_tag_ids.add(str(sid))

        collisions: list[CollisionGroup] = []

        for tag in active_tags:
            if not include_reviewed and str(tag.id) in reviewed_tag_ids:
                continue

            # Get aliases for this tag
            alias_result = await session.execute(
                select(TagAliasDB).where(TagAliasDB.canonical_tag_id == tag.id)
            )
            aliases = list(alias_result.scalars().all())

            if len(aliases) < 2:
                continue

            # Detect collision: distinct casefolded forms (preserving diacritics)
            casefolded_set: set[str] = set()
            for alias in aliases:
                cleaned = alias.raw_form.strip()
                if cleaned.startswith("#"):
                    cleaned = cleaned[1:]
                cleaned = cleaned.strip().casefold()
                casefolded_set.add(cleaned)

            if len(casefolded_set) < 2:
                continue

            total_count = sum(a.occurrence_count for a in aliases)

            collisions.append(
                CollisionGroup(
                    canonical_form=tag.canonical_form,
                    normalized_form=tag.normalized_form,
                    canonical_tag_id=tag.id,
                    aliases=[
                        {
                            "raw_form": a.raw_form,
                            "occurrence_count": a.occurrence_count,
                        }
                        for a in aliases
                    ],
                    total_occurrence_count=total_count,
                )
            )

        # Sort by total occurrence count descending
        collisions.sort(key=lambda c: c.total_occurrence_count, reverse=True)

        if limit is not None:
            collisions = collisions[:limit]

        return collisions

    async def log_collision_reviewed(
        self,
        session: AsyncSession,
        canonical_tag_id: uuid.UUID,
        *,
        actor: str = "cli",
    ) -> uuid.UUID:
        """
        Log that a collision was reviewed and kept as-is.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        canonical_tag_id : uuid.UUID
            The canonical tag that was reviewed.

        Returns
        -------
        uuid.UUID
            The operation log entry ID.
        """
        return await self._log_operation(
            session,
            operation_type=TagOperationType.CREATE.value,
            source_ids=[canonical_tag_id],
            target_id=None,
            alias_ids=[],
            reason="collision_reviewed",
            rollback_data={"canonical_id": str(canonical_tag_id)},
            actor=actor,
        )

    async def deprecate(
        self,
        session: AsyncSession,
        normalized_form: str,
        *,
        reason: str | None = None,
        actor: str = "cli",
    ) -> DeprecateResult:
        """
        Deprecate a canonical tag (soft delete).

        Sets the tag status to deprecated, preserving all aliases and
        video associations. The operation is logged and reversible via undo.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        normalized_form : str
            Normalized form of the tag to deprecate.
        reason : Optional[str]
            Human-readable reason for the deprecation.

        Returns
        -------
        DeprecateResult
            Summary of the deprecation for CLI display.

        Raises
        ------
        ValueError
            If the tag does not exist or is not active.
        """
        # Validate tag is active (rejects merged/deprecated)
        tag = await self._validate_active_tag(session, normalized_form)

        # Build rollback data before mutation
        rollback_data: dict[str, Any] = {
            "canonical_id": str(tag.id),
            "previous_status": tag.status,
        }

        # Mark as deprecated
        tag.status = TagStatus.DEPRECATED.value
        session.add(tag)

        # Log operation (operation_type=DELETE per spec)
        operation_id = await self._log_operation(
            session,
            operation_type=TagOperationType.DELETE.value,
            source_ids=[tag.id],
            target_id=None,
            alias_ids=[],
            reason=reason,
            rollback_data=rollback_data,
            actor=actor,
        )

        logger.info(
            "Deprecate complete: %s (canonical: %s), alias_count=%d",
            normalized_form,
            tag.canonical_form,
            tag.alias_count,
        )

        return DeprecateResult(
            normalized_form=normalized_form,
            canonical_form=tag.canonical_form,
            alias_count=tag.alias_count,
            operation_id=operation_id,
        )

    async def list_deprecated(
        self,
        session: AsyncSession,
    ) -> list[CanonicalTagDB]:
        """
        List all deprecated canonical tags.

        Parameters
        ----------
        session : AsyncSession
            Database session.

        Returns
        -------
        list[CanonicalTagDB]
            All canonical tags with status 'deprecated', ordered by
            canonical_form alphabetically.
        """
        result = await session.execute(
            select(CanonicalTagDB)
            .where(CanonicalTagDB.status == TagStatus.DEPRECATED.value)
            .order_by(CanonicalTagDB.canonical_form)
        )
        return list(result.scalars().all())

    # -------------------------------------------------------------------
    # Private undo reversal methods (stubs — implemented per phase)
    # -------------------------------------------------------------------

    async def _undo_merge(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """
        Reverse a merge operation.

        Reassigns aliases back to their original source canonical tags,
        restores source status to active, clears merged_into_id, and
        recalculates counts on all affected tags.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.
        """
        rollback = log_entry.rollback_data
        sources = rollback["sources"]
        target_info = rollback["target"]
        target_id = uuid.UUID(target_info["canonical_tag_id"])

        restored_tags = []

        # Every source must still exist (status='merged'): its normalized_form is what
        # the aliases go back to, and an alias can't point at a missing tag. Check them
        # all before writing anything, so a failed undo changes nothing.
        found_sources: list[tuple[dict[str, Any], CanonicalTagDB]] = []
        for source_data in sources:
            source_id = uuid.UUID(source_data["canonical_tag_id"])
            found = await self._canonical_tag_repo.get(session, source_id)
            if found is None:
                raise ValueError(
                    f"Cannot undo merge: original tag {source_id} not found"
                )
            found_sources.append((source_data, found))

        for source_data, source_tag in found_sources:
            source_id = source_tag.id
            alias_ids = [uuid.UUID(a) for a in source_data["alias_ids"]]

            # Reassign aliases back to the source — restore both FK and
            # normalized_form so the lookup path is correct after undo.
            if alias_ids:
                await session.execute(
                    update(TagAliasDB)
                    .where(TagAliasDB.id.in_(alias_ids))
                    .values(
                        canonical_tag_id=source_id,
                        normalized_form=source_tag.normalized_form,
                    )
                )

            # Restore source tag to active
            source_tag.status = TagStatus.ACTIVE.value
            source_tag.merged_into_id = None
            # Merge clears entity_id; undo must put it back or reversing a
            # merge would silently strip the entity link the source held.
            # Older log entries predate the clearing and simply record null.
            previous_entity_id = source_data.get("previous_entity_id")
            if previous_entity_id is not None:
                source_tag.entity_id = uuid.UUID(previous_entity_id)
            session.add(source_tag)

            # Recalculate counts on source
            await self._recalculate_counts(session, source_id)
            restored_tags.append(source_tag.normalized_form)

        # Recalculate counts on target
        await self._recalculate_counts(session, target_id)

        return f"Unmerged {', '.join(restored_tags)} from target"

    async def _undo_split(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """
        Reverse a split operation.

        Moves aliases back to the original canonical tag, deletes the
        created canonical tag, and recalculates counts. Blocked if the
        created tag has subsequent non-rolled-back operations (FR-012a).

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.

        Raises
        ------
        ValueError
            If the created tag has subsequent operations (FR-012a), or the original
            tag no longer exists.
        """
        rollback = log_entry.rollback_data
        original_id = uuid.UUID(rollback["original_canonical_id"])
        created_id = uuid.UUID(rollback["created_canonical_id"])
        moved_alias_ids = [uuid.UUID(a) for a in rollback["moved_alias_ids"]]

        # FR-012a: Check for subsequent operations on the created tag
        subsequent_ops_result = await session.execute(
            select(TagOperationLogDB).where(
                TagOperationLogDB.id != log_entry.id,
                TagOperationLogDB.rolled_back == False,  # noqa: E712
                (
                    TagOperationLogDB.source_canonical_ids.contains([str(created_id)])
                    | (TagOperationLogDB.target_canonical_id == created_id)
                ),
            )
        )
        subsequent_ops = list(subsequent_ops_result.scalars().all())
        if subsequent_ops:
            op_types = [op.operation_type for op in subsequent_ops]
            raise ValueError(
                f"Cannot undo split: tag created by this split has "
                f"{len(subsequent_ops)} subsequent operation(s) "
                f"({', '.join(op_types)}). Undo those operations first."
            )

        # The original tag's normalized_form is what the aliases go back to, and an
        # alias can't point at a missing tag; refuse before writing anything.
        original_tag_for_nf = await self._canonical_tag_repo.get(session, original_id)
        if original_tag_for_nf is None:
            raise ValueError(f"Cannot undo split: original tag {original_id} not found")
        if original_tag_for_nf.status == TagStatus.MERGED.value:
            # Its aliases belong to its merge target now (G1); undo that merge first.
            raise ValueError(
                f"Cannot undo split: original tag {original_id} has since been merged"
            )

        # Move aliases back to original — restore both FK and normalized_form
        if moved_alias_ids:
            await session.execute(
                update(TagAliasDB)
                .where(TagAliasDB.id.in_(moved_alias_ids))
                .values(
                    canonical_tag_id=original_id,
                    normalized_form=original_tag_for_nf.normalized_form,
                )
            )

        # Delete the created canonical tag
        created_tag = await self._canonical_tag_repo.get(session, created_id)
        if created_tag is not None:
            await session.delete(created_tag)
            await session.flush()

        # Recalculate counts on original
        await self._recalculate_counts(session, original_id)

        original_tag = await self._canonical_tag_repo.get(session, original_id)
        original_name = (
            original_tag.normalized_form if original_tag else str(original_id)
        )
        return f"Reunited {len(moved_alias_ids)} aliases back into '{original_name}'"

    async def _undo_rename(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """
        Reverse a rename operation.

        Restores the canonical_form to its previous value using the
        rollback data stored in the operation log entry.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.
        """
        rollback = log_entry.rollback_data
        canonical_id = uuid.UUID(rollback["canonical_id"])
        previous_form = rollback["previous_form"]
        new_form = rollback["new_form"]

        tag = await self._canonical_tag_repo.get(session, canonical_id)
        if tag is None:
            raise ValueError(
                f"Cannot undo rename: canonical tag {canonical_id} not found"
            )

        tag.canonical_form = previous_form
        session.add(tag)

        return f"Renamed '{new_form}' back to '{previous_form}'"

    async def _undo_classify(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """
        Reverse a classify operation.

        Clears entity_type and entity_id on the canonical tag. If a new
        entity was created (created_entity_id), deletes its entity aliases
        and the entity itself (only if user_created). If an existing entity
        was linked (linked_existing_entity_id), only clears the link and
        deletes entity aliases that were created during the classify.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.

        Raises
        ------
        ValueError
            If the canonical tag cannot be found.
        """
        rollback = log_entry.rollback_data
        canonical_id = uuid.UUID(rollback["canonical_id"])
        previous_entity_type = rollback.get("previous_entity_type")
        created_entity_id_str = rollback.get("created_entity_id")
        linked_entity_id_str = rollback.get("linked_existing_entity_id")
        created_entity_alias_ids = [
            uuid.UUID(ea_id) for ea_id in rollback.get("created_entity_alias_ids", [])
        ]

        # Look up the canonical tag
        tag = await self._canonical_tag_repo.get(session, canonical_id)
        if tag is None:
            raise ValueError(
                f"Cannot undo classify: canonical tag {canonical_id} not found"
            )

        # Clear entity_type and entity_id on the tag
        tag.entity_type = previous_entity_type
        tag.entity_id = None
        session.add(tag)

        # Removing the aliases (or the created entity) changes which mentions count
        # and qualify; mark the scopes while the entity's mentions still exist (P1).
        affected_entity_str = created_entity_id_str or (
            linked_entity_id_str if created_entity_alias_ids else None
        )
        if affected_entity_str is not None:
            await EntityPairProximityRepository().invalidate_proximity_scopes(
                session,
                entity_id=uuid.UUID(affected_entity_str),
                reason="classify_undo",
            )

        # Delete created entity aliases
        if created_entity_alias_ids:
            for ea_id in created_entity_alias_ids:
                ea = await self._entity_alias_repo.get(session, ea_id)
                if ea is not None:
                    await session.delete(ea)
            await session.flush()

        if created_entity_id_str is not None:
            # We created a new entity — delete it if user_created
            created_entity_id = uuid.UUID(created_entity_id_str)
            entity = await self._named_entity_repo.get(session, created_entity_id)
            if (
                entity is not None
                and entity.discovery_method == DiscoveryMethod.USER_CREATED.value
            ):
                await session.delete(entity)
                await session.flush()

        # If linked_existing_entity_id, we only clear the link (already done above)
        # and deleted the created aliases (also done above). No entity deletion, but
        # the surviving entity lost a visible name.
        if linked_entity_id_str is not None and created_entity_alias_ids:
            await EntityMentionRepository().update_entity_counters(
                session, [uuid.UUID(linked_entity_id_str)]
            )

        new_entity_type = rollback.get("new_entity_type", "unknown")
        return (
            f"Unclassified '{tag.normalized_form}' "
            f"(removed type '{new_entity_type}')"
        )

    async def _undo_repair(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """Reverse an orphaned-alias repair.

        Puts each alias back on the merged canonical tag it was stranded on, with
        that tag's ``normalized_form`` (an alias carries its tag's form). That
        reinstates the broken state, which is the point of an undo — the repair may
        have been run against data someone was mid-way through fixing by hand.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.
        """
        all_entries = (log_entry.rollback_data or {}).get("aliases", [])
        # A form fix (Feature 121) isn't undone: its old form is one the database now
        # refuses (fk_tag_aliases_tag_form). Older entries have no kind: orphans.
        entries = [e for e in all_entries if e.get("kind", "orphan") == "orphan"]
        form_fixes = [e for e in all_entries if e.get("kind") == "form"]
        alias_ids = [uuid.UUID(entry["alias_id"]) for entry in entries]
        # The tags the aliases leave lose them (register G3); the merged tags they
        # return to keep their frozen counts. Recounted in id order, as the repair is.
        left_tags = set(
            (
                await session.execute(
                    select(TagAliasDB.canonical_tag_id).where(
                        TagAliasDB.id.in_(alias_ids)
                    )
                )
            ).scalars()
        )
        # An alias carries its tag's current form (fk_tag_aliases_tag_form), which
        # may differ from the form logged at repair time; check every previous tag
        # before writing, so a failed undo changes nothing.
        previous_forms: dict[uuid.UUID, str] = {}
        for tag_id in {uuid.UUID(e["previous_canonical_tag_id"]) for e in entries}:
            previous = await self._canonical_tag_repo.get(session, tag_id)
            if previous is None:
                raise ValueError(f"Cannot undo repair: original tag {tag_id} not found")
            previous_forms[tag_id] = previous.normalized_form
        restored = 0
        for entry in entries:
            previous_id = uuid.UUID(entry["previous_canonical_tag_id"])
            await session.execute(
                update(TagAliasDB)
                .where(TagAliasDB.id == uuid.UUID(entry["alias_id"]))
                .values(
                    canonical_tag_id=previous_id,
                    normalized_form=previous_forms[previous_id],
                )
            )
            restored += 1
        for tag_id in sorted(left_tags):
            await self._recalculate_counts(session, tag_id)

        if form_fixes:
            # Reassigned, not mutated in place: SQLAlchemy doesn't track JSONB edits.
            log_entry.rollback_data = {
                **log_entry.rollback_data,
                "aliases": [
                    {**e, "restored": False} if e.get("kind") == "form" else e
                    for e in all_entries
                ],
            }
            return (
                f"Restored {restored} alias(es) to their previous canonical tag; "
                f"{len(form_fixes)} form fix(es) left in place: restoring them would "
                f"recreate a mismatch the database refuses"
            )
        return f"Restored {restored} alias(es) to their previous canonical tag"

    async def _undo_deprecate(
        self, session: AsyncSession, log_entry: TagOperationLogDB
    ) -> str:
        """
        Reverse a deprecate operation.

        Restores the canonical tag's status to its previous value
        (typically 'active') using the rollback data stored in the
        operation log entry.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        log_entry : TagOperationLogDB
            The operation log entry with rollback_data.

        Returns
        -------
        str
            Human-readable description of what was reversed.

        Raises
        ------
        ValueError
            If the canonical tag cannot be found.
        """
        rollback = log_entry.rollback_data
        canonical_id = uuid.UUID(rollback["canonical_id"])
        previous_status = rollback["previous_status"]

        tag = await self._canonical_tag_repo.get(session, canonical_id)
        if tag is None:
            raise ValueError(
                f"Cannot undo deprecate: canonical tag {canonical_id} not found"
            )

        tag.status = previous_status
        session.add(tag)
        # While deprecated its counts weren't maintained (G3 covers active tags), and
        # the backfill can add aliases to a deprecated tag; recount it as it returns.
        await self._recalculate_counts(session, canonical_id)

        return f"Restored '{tag.normalized_form}' from deprecated to {previous_status}"
