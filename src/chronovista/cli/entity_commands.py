"""
Entity CLI commands for chronovista.

Commands for creating, browsing, and scanning named entities. Entities represent
real-world people, organizations, places, events, and other typed objects
discovered from or associated with video tags.

Feature 037 — Entity Classify Improvements (#69)
Feature 038 — Entity Mention Detection (scan command)
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
)
from rich.table import Table
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.config.database import db_manager
from chronovista.config.settings import settings
from chronovista.db.models import EntityAlias as EntityAliasDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TagOperationLog as TagOperationLogDB
from chronovista.models.entity_alias import EntityAliasCreate
from chronovista.models.enums import (
    ENTITY_PRODUCING_TYPES,
    DiscoveryMethod,
    EntityAliasType,
    EntityType,
    GapKind,
)
from chronovista.models.named_entity import NamedEntityCreate
from chronovista.models.wikipedia_image import FallbackOutcome
from chronovista.repositories.entity_alias_repository import EntityAliasRepository
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.named_entity_repository import NamedEntityRepository
from chronovista.services import wikidata_properties as wp
from chronovista.services.entity_creation import (
    build_grounding,
    create_and_ground_entity,
)
from chronovista.services.entity_enrichment_loader import (
    load_enrichment,
    parse_ledger,
)
from chronovista.services.entity_enrichment_service import get_enrichment_service
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    ScanResult,
)
from chronovista.services.tag_normalization import TagNormalizationService
from chronovista.services.wikidata_client import WikidataClient, WikidataUnavailable
from chronovista.services.wikipedia_image_fallback import WikipediaImageFallback

logger = logging.getLogger(__name__)

console = Console()

entity_app = typer.Typer(
    name="entities",
    help="Named entity management",
    no_args_is_help=True,
)

# Entity types that are valid for standalone entity creation.
# "topic" and "descriptor" are tag-only types, not entity types.
# Single source of truth: chronovista.models.enums.ENTITY_PRODUCING_TYPES.
_ENTITY_PRODUCING_TYPES = frozenset(ENTITY_PRODUCING_TYPES)


@entity_app.command("create")
def create_entity(
    name: str = typer.Argument(
        ..., help="Canonical name for the entity (e.g., 'Ada Lovelace')."
    ),
    type_str: str = typer.Option(
        ...,
        "--type",
        help=("Entity type. Valid values: " + ", ".join(ENTITY_PRODUCING_TYPES) + "."),
    ),
    description: str | None = typer.Option(
        None,
        "--description",
        help="Human-readable description of the entity.",
    ),
    alias: list[str] | None = typer.Option(
        None,
        "--alias",
        help="Additional alias name (repeatable).",
    ),
) -> None:
    """Create a standalone named entity (not linked to an existing canonical tag)."""

    async def _run() -> None:
        # Validate entity type
        if type_str not in _ENTITY_PRODUCING_TYPES:
            console.print(
                Panel(
                    f"[red]Entity type '{type_str}' is not valid for entities.[/red]\n"
                    "Only entity-producing types are allowed: "
                    + ", ".join(ENTITY_PRODUCING_TYPES),
                    title="Invalid Type",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        try:
            entity_type = EntityType(type_str)
        except ValueError:
            valid_types = ", ".join(t.value for t in EntityType)
            console.print(
                Panel(
                    f"[red]Invalid entity type '{type_str}'. "
                    f"Valid values: {valid_types}[/red]",
                    title="Invalid --type",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1) from None

        # Normalize the name
        normalizer = TagNormalizationService()
        normalized_name = normalizer.normalize(name)

        if normalized_name is None:
            console.print(
                Panel(
                    "[red]Name normalizes to empty string. "
                    "Please provide a valid entity name.[/red]",
                    title="Invalid Name",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        # Store the name verbatim (whitespace-trimmed only) — casing is a human decision and must
        # not be flattened (Feature 057 / Feature 101 FR-006; fixes the prior .title() bug).
        canonical_name = name.strip()

        entity_repo = NamedEntityRepository()
        alias_repo = EntityAliasRepository()

        async with db_manager.session(echo=False) as session:
            # Route creation through the shared core (Feature 101, FR-002). The CLI's policy on a
            # name+type collision is reject (print + exit 1). The core owns the all-status lookup,
            # the insert, the canonical NAME_VARIANT self-alias, and extra-alias dedup.
            async def _reject(existing: NamedEntityDB) -> NamedEntityDB | None:
                console.print(
                    Panel(
                        f"[red]A named entity with normalized name "
                        f"'{normalized_name}' and type '{entity_type.value}' "
                        f"already exists.[/red]",
                        title="Duplicate Entity",
                        border_style="red",
                    )
                )
                raise typer.Exit(code=1)

            entity_create = NamedEntityCreate(
                canonical_name=canonical_name,
                canonical_name_normalized=normalized_name,
                entity_type=entity_type,
                description=description,
                discovery_method=DiscoveryMethod.USER_CREATED,
                confidence=1.0,
            )
            new_entity = await create_and_ground_entity(
                session,
                entity_create,
                extra_aliases=alias or [],
                on_conflict=_reject,
                entity_repo=entity_repo,
                alias_repo=alias_repo,
            )
            assert new_entity is not None  # the reject policy exits on a collision

            await session.commit()
            reloaded = await entity_repo.get_with_aliases(session, new_entity.id)
            assert reloaded is not None

            # Display result; alias count reflects the persisted aliases (dedup is in the core).
            details = (
                f"[bold]ID:[/bold] {reloaded.id}\n"
                f"[bold]Name:[/bold] {reloaded.canonical_name}\n"
                f"[bold]Type:[/bold] {reloaded.entity_type}\n"
                f"[bold]Description:[/bold] "
                f"{reloaded.description or '(none)'}\n"
                f"[bold]Aliases:[/bold] {len(reloaded.aliases)}"
            )

            console.print(
                Panel(
                    details,
                    title="[green]Entity Created[/green]",
                    border_style="green",
                )
            )

    asyncio.run(_run())


@entity_app.command("ground")
def ground_entity(
    name_or_id: str = typer.Argument(
        ..., help="Entity id (UUID) or exact canonical name to ground."
    ),
    qid: str = typer.Option(
        ..., "--wikidata", help="Wikidata QID to ground to, e.g. Q42."
    ),
    type_str: str | None = typer.Option(
        None,
        "--type",
        help="Entity type — required only when resolving by name (to disambiguate).",
    ),
) -> None:
    """Ground an EXISTING entity to a Wikidata QID, then enrich it.

    Fills the gap between ``entities create`` (which makes an *ungrounded* entity) and the
    candidate-approval path (which only grounds candidates it generated from graph neighbours):
    neither can link a known entity to a QID you name. This sets the structured ``wikidata``
    grounding via the sole ``build_grounding`` constructor and runs the same on-approval
    enrichment (properties/P31, Wikipedia image, DBpedia id, Wikipedia categories). Enrichment is
    best-effort and never rolls back the grounding.
    """

    async def _run() -> None:
        if not (qid.startswith("Q") and qid[1:].isdigit()):
            console.print(
                Panel(
                    f"[red]'{qid}' is not a Wikidata QID (expected Q followed by digits).[/red]",
                    title="Invalid --wikidata",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        entity_repo = NamedEntityRepository()
        async with db_manager.session() as session:
            # Resolve by UUID if the argument parses as one, else by canonical name + type.
            entity = None
            try:
                parsed_id = uuid.UUID(name_or_id)
            except ValueError:
                parsed_id = None
            if parsed_id is not None:
                entity = await entity_repo.get(session, parsed_id)
            else:
                if type_str is None:
                    console.print(
                        Panel(
                            "[red]Resolving by name requires --type to disambiguate.[/red]",
                            title="Missing --type",
                            border_style="red",
                        )
                    )
                    raise typer.Exit(code=1)
                normalized = TagNormalizationService().normalize(name_or_id)
                if normalized is not None:
                    entity = await entity_repo.find_by_normalized_and_type(
                        session, normalized, type_str
                    )

            if entity is None:
                console.print(
                    Panel(
                        f"[red]No entity found for '{name_or_id}'"
                        + (f" (type '{type_str}')." if type_str else ".")
                        + "[/red]",
                        title="Not Found",
                        border_style="red",
                    )
                )
                raise typer.Exit(code=1)

            entity_id = entity.id
            # The sole sanctioned grounding constructor (FR-003); add_external_id merges it in,
            # preserving any other identifiers already present.
            await entity_repo.add_external_id(
                session,
                entity_id,
                source="wikidata",
                identifier=build_grounding(
                    "wikidata", qid, verified=True, status="verified"
                )["wikidata"],
            )
            await session.commit()

        # Enrichment opens its own session and never raises (best-effort, FR-006).
        await get_enrichment_service().enrich_on_approval(entity_id, qid)

        async with db_manager.session(echo=False) as session:
            reloaded = await entity_repo.get_with_aliases(session, entity_id)
            assert reloaded is not None
            props = reloaded.properties or {}
            wikidata = (reloaded.external_ids or {}).get("wikidata", {})
            details = (
                f"[bold]ID:[/bold] {reloaded.id}\n"
                f"[bold]Name:[/bold] {reloaded.canonical_name}\n"
                f"[bold]Type:[/bold] {reloaded.entity_type}\n"
                f"[bold]Wikidata:[/bold] {wikidata.get('id', '(none)')}\n"
                f"[bold]Description:[/bold] {reloaded.description or '(none)'}\n"
                f"[bold]Properties:[/bold] {len(props)} field(s)"
            )
            console.print(
                Panel(
                    details,
                    title="[green]Entity Grounded[/green]",
                    border_style="green",
                )
            )

    asyncio.run(_run())


@entity_app.command("add-alias")
def add_alias(
    entity_name: str = typer.Argument(
        ..., help="Canonical name of the entity to add alias to."
    ),
    alias: list[str] = typer.Option(
        ...,
        "--alias",
        help="Alias name to add (repeatable).",
    ),
) -> None:
    """Add one or more aliases to an existing named entity."""

    async def _run() -> None:
        normalizer = TagNormalizationService()
        alias_repo = EntityAliasRepository()

        normalized_entity = normalizer.normalize(entity_name)
        if normalized_entity is None:
            console.print(
                Panel(
                    "[red]Entity name normalizes to empty string.[/red]",
                    title="Invalid Name",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        async with db_manager.session(echo=False) as session:
            # Look up entity by normalized name
            result = await session.execute(
                select(NamedEntityDB).where(
                    NamedEntityDB.canonical_name_normalized == normalized_entity,
                )
            )
            entity = result.scalar_one_or_none()

            if entity is None:
                console.print(
                    Panel(
                        f"[red]No entity found with name '{entity_name}'.[/red]",
                        title="Entity Not Found",
                        border_style="red",
                    )
                )
                raise typer.Exit(code=1)

            added = 0
            skipped = 0

            for alias_text in alias:
                normalized_alias = normalizer.normalize(alias_text)
                if normalized_alias is None:
                    console.print(
                        f"[yellow]Skipping alias '{alias_text}' "
                        f"(normalizes to empty).[/yellow]"
                    )
                    skipped += 1
                    continue

                # Check for duplicate alias on this entity
                existing = await session.execute(
                    select(EntityAliasDB).where(
                        EntityAliasDB.entity_id == entity.id,
                        EntityAliasDB.alias_name_normalized == normalized_alias,
                    )
                )
                if existing.scalar_one_or_none() is not None:
                    console.print(
                        f"[yellow]Alias '{alias_text}' already exists "
                        f"for '{entity.canonical_name}', skipping.[/yellow]"
                    )
                    skipped += 1
                    continue

                alias_create = EntityAliasCreate(
                    entity_id=entity.id,
                    alias_name=alias_text,
                    alias_name_normalized=normalized_alias,
                    alias_type=EntityAliasType.NAME_VARIANT,
                    occurrence_count=0,
                )
                await alias_repo.create(session, obj_in=alias_create)
                added += 1

            if added:
                # Feature 117: new aliases are new visible names for its mentions.
                await EntityPairProximityRepository().invalidate_proximity_scopes(
                    session, entity_id=entity.id, reason="alias"
                )
                await EntityMentionRepository().update_entity_counters(
                    session, [entity.id]
                )
                await EntityMentionRepository().update_alias_counters(
                    session, [entity.id]
                )
            await session.commit()

            details = (
                f"[bold]Entity:[/bold] {entity.canonical_name}\n"
                f"[bold]Type:[/bold] {entity.entity_type}\n"
                f"[bold]Aliases added:[/bold] {added}\n"
                f"[bold]Skipped:[/bold] {skipped}"
            )

            if added > 0:
                console.print(
                    Panel(
                        details,
                        title="[green]Alias(es) Added[/green]",
                        border_style="green",
                    )
                )
            else:
                console.print(
                    Panel(
                        details,
                        title="[yellow]No Aliases Added[/yellow]",
                        border_style="yellow",
                    )
                )

    asyncio.run(_run())


async def _resolve_entity_and_alias(
    session: AsyncSession,
    normalizer: TagNormalizationService,
    alias_repo: EntityAliasRepository,
    *,
    entity_name: str,
    alias: str | None,
    alias_id: str | None,
) -> tuple[NamedEntityDB, EntityAliasDB]:
    """Resolve the (entity, alias) pair for remove/edit, or exit with an error.

    Exactly one of ``alias`` (text, matched case/accent-insensitively) or
    ``alias_id`` (UUID) selects the alias; the alias must belong to the named
    entity. Raises ``typer.Exit`` after printing a panel on any failure.
    """
    if (alias is None) == (alias_id is None):
        console.print(
            Panel(
                "[red]Provide exactly one of --alias or --alias-id.[/red]",
                title="Invalid Options",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)

    normalized_entity = normalizer.normalize(entity_name)
    if normalized_entity is None:
        console.print(
            Panel(
                "[red]Entity name normalizes to empty string.[/red]",
                title="Invalid Name",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)

    entity = (
        await session.execute(
            select(NamedEntityDB).where(
                NamedEntityDB.canonical_name_normalized == normalized_entity,
            )
        )
    ).scalar_one_or_none()
    if entity is None:
        console.print(
            Panel(
                f"[red]No entity found with name '{entity_name}'.[/red]",
                title="Entity Not Found",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)

    if alias_id is not None:
        try:
            parsed = uuid.UUID(alias_id)
        except ValueError as exc:
            console.print(
                Panel(
                    f"[red]'{alias_id}' is not a valid alias UUID.[/red]",
                    title="Invalid Alias ID",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1) from exc
        found = await alias_repo.get(session, parsed)
        # Ownership guard: the alias must belong to the named entity.
        if found is None or found.entity_id != entity.id:
            console.print(
                Panel(
                    f"[red]No alias '{alias_id}' on '{entity.canonical_name}'.[/red]",
                    title="Alias Not Found",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)
        return entity, found

    normalized_alias = normalizer.normalize(alias or "")
    if normalized_alias is None:
        console.print(
            Panel(
                "[red]Alias text normalizes to empty string.[/red]",
                title="Invalid Alias",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)
    found = await alias_repo.get_by_entity_and_normalized(
        session, entity.id, normalized_alias
    )
    if found is None:
        console.print(
            Panel(
                f"[red]No alias matching '{alias}' on "
                f"'{entity.canonical_name}'.[/red]",
                title="Alias Not Found",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)
    return entity, found


@entity_app.command("remove-alias")
def remove_alias(
    entity_name: str = typer.Argument(
        ..., help="Canonical name of the entity to remove the alias from."
    ),
    alias: str | None = typer.Option(
        None,
        "--alias",
        help="Alias text to remove (matched case/accent-insensitively).",
    ),
    alias_id: str | None = typer.Option(
        None, "--alias-id", help="Alias UUID to remove."
    ),
) -> None:
    """Remove a single alias from a named entity (by text or by id).

    Mentions already detected via this alias are keyed to the entity, not the
    alias, so they are not removed — the alias just stops matching on future
    scans.
    """

    async def _run() -> None:
        normalizer = TagNormalizationService()
        alias_repo = EntityAliasRepository()

        async with db_manager.session(echo=False) as session:
            entity, found = await _resolve_entity_and_alias(
                session,
                normalizer,
                alias_repo,
                entity_name=entity_name,
                alias=alias,
                alias_id=alias_id,
            )
            removed_name = found.alias_name
            occurrences = found.occurrence_count
            # Feature 117: the mentions remain, but their text is no longer a
            # visible name, so they stop qualifying as proximity evidence. Marked
            # before any mention is rewritten (P1).
            await EntityPairProximityRepository().invalidate_proximity_scopes(
                session, entity_id=found.entity_id, reason="alias_delete"
            )
            # Feature 122: a stumble counts by its record, not its text; make the
            # alias's stumbles plain so they stop counting too.
            await EntityMentionRepository().unstamp_alias_stumbles(
                session,
                entity_id=found.entity_id,
                alias_id=found.id,
                alias_name=found.alias_name,
            )
            await alias_repo.delete(session, id=found.id)
            await EntityMentionRepository().update_entity_counters(
                session, [found.entity_id]
            )
            await session.commit()

            note = (
                ""
                if occurrences == 0
                else (
                    f"\n[yellow]Note:[/yellow] it had matched {occurrences} "
                    f"mention(s); those remain on the entity but no longer "
                    f"count toward its totals."
                )
            )
            console.print(
                Panel(
                    f"[bold]Entity:[/bold] {entity.canonical_name}\n"
                    f"[bold]Removed alias:[/bold] {removed_name}{note}",
                    title="[green]Alias Removed[/green]",
                    border_style="green",
                )
            )

    asyncio.run(_run())


@entity_app.command("edit-alias")
def edit_alias(
    entity_name: str = typer.Argument(
        ..., help="Canonical name of the entity that owns the alias."
    ),
    alias: str | None = typer.Option(
        None, "--alias", help="Current alias text to edit (case/accent-insensitive)."
    ),
    alias_id: str | None = typer.Option(None, "--alias-id", help="Alias UUID to edit."),
    new_name: str | None = typer.Option(None, "--new-name", help="New alias text."),
    new_type: str | None = typer.Option(
        None,
        "--new-type",
        help=(
            "New alias type: name_variant, abbreviation, nickname, "
            "translated_name, former_name."
        ),
    ),
    case_sensitive: bool | None = typer.Option(
        None,
        "--case-sensitive/--no-case-sensitive",
        help="Set whether the alias matches case-sensitively.",
    ),
) -> None:
    """Edit an alias's text, type, and/or case-sensitivity.

    Renaming re-normalizes and is re-checked against the entity's other aliases
    for a duplicate. Existing mentions are unaffected; matching-rule changes
    take effect on the next scan.
    """
    allowed_types = {
        "name_variant",
        "abbreviation",
        "nickname",
        "translated_name",
        "former_name",
    }

    async def _run() -> None:
        if new_name is None and new_type is None and case_sensitive is None:
            console.print(
                Panel(
                    "[red]Provide at least one of --new-name, --new-type, "
                    "--case-sensitive/--no-case-sensitive.[/red]",
                    title="Nothing to Change",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)
        if new_type is not None and new_type not in allowed_types:
            console.print(
                Panel(
                    f"[red]'{new_type}' is not a valid alias type.[/red]\n"
                    f"Allowed: {', '.join(sorted(allowed_types))}.",
                    title="Invalid Type",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        normalizer = TagNormalizationService()
        alias_repo = EntityAliasRepository()

        async with db_manager.session(echo=False) as session:
            entity, found = await _resolve_entity_and_alias(
                session,
                normalizer,
                alias_repo,
                entity_name=entity_name,
                alias=alias,
                alias_id=alias_id,
            )

            changes: list[str] = []
            if new_name is not None:
                normalized = normalizer.normalize(new_name)
                if normalized is None:
                    console.print(
                        Panel(
                            "[red]New alias name normalizes to empty string.[/red]",
                            title="Invalid Name",
                            border_style="red",
                        )
                    )
                    raise typer.Exit(code=1)
                if normalized != found.alias_name_normalized:
                    clash = await alias_repo.get_by_entity_and_normalized(
                        session, entity.id, normalized
                    )
                    if clash is not None and clash.id != found.id:
                        console.print(
                            Panel(
                                f"[red]'{new_name}' collides with existing alias "
                                f"'{clash.alias_name}'.[/red]",
                                title="Duplicate Alias",
                                border_style="red",
                            )
                        )
                        raise typer.Exit(code=1)
                changes.append(f"name → {new_name}")
                found.alias_name = new_name
                found.alias_name_normalized = normalized
                # Feature 117: a renamed alias changes the entity's visible names.
                await EntityPairProximityRepository().invalidate_proximity_scopes(
                    session, entity_id=found.entity_id, reason="alias"
                )
                # The rename is an unflushed attribute change; the recount must see it.
                await session.flush()
                await EntityMentionRepository().update_entity_counters(
                    session, [found.entity_id]
                )
                await EntityMentionRepository().update_alias_counters(
                    session, [found.entity_id]
                )
            if new_type is not None:
                # 'asr_error' is already rejected upstream by `allowed_types`
                # (it lists only the five name types), so the free-form type
                # change cannot file a known-error string among names (FR-007a).
                changes.append(f"type → {new_type}")
                found.alias_type = EntityAliasType(new_type)
            if case_sensitive is not None:
                changes.append(f"case_sensitive → {case_sensitive}")
                found.case_sensitive = case_sensitive

            await session.commit()

            console.print(
                Panel(
                    f"[bold]Entity:[/bold] {entity.canonical_name}\n"
                    f"[bold]Alias:[/bold] {found.alias_name}\n"
                    f"[bold]Changes:[/bold] {'; '.join(changes)}",
                    title="[green]Alias Updated[/green]",
                    border_style="green",
                )
            )

    asyncio.run(_run())


@entity_app.command("backfill-alias-links")
def backfill_alias_links(
    apply: bool = typer.Option(
        False, "--apply", help="Write the links (default: dry-run, no writes)."
    ),
) -> None:
    """Backfill alias→mention provenance on historical auto-detected mentions (#298).

    Links each ``rule_match`` mention with no recorded alias to the entity alias
    whose folded name matches its text — but only where that fold maps to exactly
    ONE alias (ambiguous folds like ``pena``/``peña`` stay unlinked). Manual and
    correction-derived mentions are never touched. Dry-run by default.
    """

    async def _run() -> None:
        mention_repo = EntityMentionRepository()
        async with db_manager.session(echo=False) as session:
            linked, remaining = await mention_repo.backfill_alias_links(
                session, apply=apply
            )
            if apply:
                await session.commit()
            else:
                # Dry-run does only reads, but the session scope auto-commits
                # on exit — roll back explicitly so nothing can slip through.
                await session.rollback()

            verb = "Linked" if apply else "Would link"
            note = (
                "" if apply else "\n[yellow]Dry run — pass --apply to write.[/yellow]"
            )
            console.print(
                Panel(
                    f"[bold]{verb}:[/bold] {linked}\n"
                    f"[bold]Still unlinked (ambiguous / no matching alias):[/bold] "
                    f"{remaining}{note}",
                    title="[green]Alias-link Backfill[/green]",
                    border_style="green",
                )
            )

    asyncio.run(_run())


@entity_app.command("list")
def list_entities(
    type_str: str | None = typer.Option(
        None,
        "--type",
        help="Filter by entity type.",
    ),
    limit: int = typer.Option(
        50, "--limit", "-l", help="Maximum number of entities to show."
    ),
    search: str | None = typer.Option(
        None,
        "--search",
        "-q",
        help="Search by canonical name (case-insensitive).",
    ),
    has_mentions: Annotated[
        bool,
        typer.Option("--has-mentions", help="Show only entities with mentions"),
    ] = False,
    no_mentions: Annotated[
        bool,
        typer.Option("--no-mentions", help="Show only entities without mentions"),
    ] = False,
    sort: Annotated[
        str | None,
        typer.Option("--sort", help="Sort by: name (default), mentions"),
    ] = None,
) -> None:
    """List named entities in a table."""

    # Validate mutually exclusive flags
    if has_mentions and no_mentions:
        console.print(
            Panel(
                "[red]Cannot use --has-mentions and --no-mentions together.[/red]",
                title="Invalid Options",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)

    async def _run() -> None:
        # Validate entity type filter if provided
        parsed_type: EntityType | None = None
        if type_str is not None:
            try:
                parsed_type = EntityType(type_str)
            except ValueError:
                valid_types = ", ".join(t.value for t in EntityType)
                console.print(
                    Panel(
                        f"[red]Invalid entity type '{type_str}'. "
                        f"Valid values: {valid_types}[/red]",
                        title="Invalid --type",
                        border_style="red",
                    )
                )
                raise typer.Exit(code=1) from None

        async with db_manager.session(echo=False) as session:
            # Build query
            query = select(NamedEntityDB).where(NamedEntityDB.status == "active")

            if parsed_type is not None:
                query = query.where(NamedEntityDB.entity_type == parsed_type.value)

            if search is not None:
                query = query.where(NamedEntityDB.canonical_name.ilike(f"%{search}%"))

            if has_mentions:
                query = query.where(NamedEntityDB.mention_count > 0)
            if no_mentions:
                query = query.where(NamedEntityDB.mention_count == 0)

            if sort == "mentions":
                query = query.order_by(
                    NamedEntityDB.mention_count.desc(),
                    NamedEntityDB.canonical_name.asc(),
                )
            else:
                query = query.order_by(NamedEntityDB.canonical_name.asc())

            query = query.limit(limit)

            result = await session.execute(query)
            entities = list(result.scalars().all())

            # Total count query
            count_query = select(func.count(NamedEntityDB.id)).where(
                NamedEntityDB.status == "active"
            )
            if parsed_type is not None:
                count_query = count_query.where(
                    NamedEntityDB.entity_type == parsed_type.value
                )
            if search is not None:
                count_query = count_query.where(
                    NamedEntityDB.canonical_name.ilike(f"%{search}%")
                )
            if has_mentions:
                count_query = count_query.where(NamedEntityDB.mention_count > 0)
            if no_mentions:
                count_query = count_query.where(NamedEntityDB.mention_count == 0)
            total_result = await session.execute(count_query)
            total_count = total_result.scalar() or 0

            if not entities:
                console.print(
                    Panel(
                        "[yellow]No entities found matching the criteria.[/yellow]",
                        title="No Entities",
                        border_style="yellow",
                    )
                )
                return

            # Build table
            entity_table = Table(
                title="Named Entities",
                show_header=True,
                header_style="bold blue",
            )
            entity_table.add_column("ID", style="dim", width=10)
            entity_table.add_column("Name", style="cyan", width=30)
            entity_table.add_column("Type", style="magenta", width=16)
            entity_table.add_column("Description", style="white", width=50)
            entity_table.add_column("Aliases", style="green", width=8)
            entity_table.add_column(
                "Exclusions", style="red", justify="right", width=10
            )
            entity_table.add_column(
                "Mentions", style="yellow", justify="right", width=10
            )
            entity_table.add_column("Created", style="dim", width=12)

            for entity in entities:
                # Get alias count
                alias_count_result = await session.execute(
                    select(func.count(EntityAliasDB.id)).where(
                        EntityAliasDB.entity_id == entity.id
                    )
                )
                alias_count = alias_count_result.scalar() or 0

                # Truncate values for display
                short_id = str(entity.id)[:8]
                desc = entity.description or ""
                short_desc = (desc[:47] + "...") if len(desc) > 50 else desc
                created = (
                    entity.created_at.strftime("%Y-%m-%d") if entity.created_at else ""
                )

                exclusion_count = len(entity.exclusion_patterns or [])

                entity_table.add_row(
                    short_id,
                    entity.canonical_name,
                    entity.entity_type,
                    short_desc,
                    str(alias_count),
                    str(exclusion_count) if exclusion_count else "-",
                    f"{entity.mention_count:,}" if entity.mention_count else "0",
                    created,
                )

            console.print(entity_table)
            console.print(f"\nShowing {len(entities)} of {total_count} total entities")

    asyncio.run(_run())


@entity_app.command("add-exclusion")
def add_exclusion(
    entity_name: str = typer.Argument(
        ..., help="Canonical name of the entity to add exclusion pattern(s) to."
    ),
    pattern: list[str] = typer.Option(
        ...,
        "--pattern",
        help="Exclusion pattern to add (repeatable).",
    ),
) -> None:
    """Add one or more exclusion patterns to a named entity.

    Exclusion patterns prevent false-positive matches during entity mention
    detection. For example, adding 'New Peru' as an exclusion on the 'Peru'
    entity ensures that 'New Peru' segments are not counted as mentions of Peru.
    """

    async def _run() -> None:
        normalizer = TagNormalizationService()
        normalized_entity = normalizer.normalize(entity_name)

        if normalized_entity is None:
            console.print(
                Panel(
                    "[red]Entity name normalizes to empty string.[/red]",
                    title="Invalid Name",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        async with db_manager.session(echo=False) as session:
            # Look up entity by normalized canonical name (case-insensitive)
            result = await session.execute(
                select(NamedEntityDB).where(
                    NamedEntityDB.canonical_name_normalized == normalized_entity,
                )
            )
            entity = result.scalar_one_or_none()

            if entity is None:
                console.print(f'[red]Error: Entity "{entity_name}" not found[/red]')
                raise typer.Exit(code=1)

            # Validate all patterns before mutating state
            for pat in pattern:
                trimmed = pat.strip()
                if not trimmed:
                    console.print(
                        "[red]Error: Exclusion pattern must not be empty[/red]"
                    )
                    raise typer.Exit(code=1)
                if len(trimmed) > 500:
                    console.print(
                        "[red]Error: Exclusion pattern exceeds 500 character limit[/red]"
                    )
                    raise typer.Exit(code=1)

            # Build updated list, checking for duplicates
            current_patterns: list[str] = list(entity.exclusion_patterns or [])

            if len(current_patterns) >= 10:
                console.print(
                    f'[yellow]Warning: Entity "{entity.canonical_name}" already has '
                    f"{len(current_patterns)} exclusion patterns. Consider reviewing "
                    f"whether all patterns are still necessary.[/yellow]"
                )

            added_patterns: list[str] = []
            for pat in pattern:
                trimmed = pat.strip()
                if trimmed in current_patterns:
                    console.print(
                        f'[yellow]Warning: Pattern "{trimmed}" already exists '
                        f'on entity "{entity.canonical_name}"[/yellow]'
                    )
                    continue
                current_patterns.append(trimmed)
                added_patterns.append(trimmed)

            if added_patterns:
                entity.exclusion_patterns = current_patterns
                session.add(entity)
                await session.commit()

                for trimmed in added_patterns:
                    console.print(
                        f'Added exclusion pattern "{trimmed}" to entity '
                        f'"{entity.canonical_name}"'
                    )
                console.print(
                    f'Entity "{entity.canonical_name}" now has '
                    f"{len(current_patterns)} exclusion pattern(s)"
                )
            else:
                console.print(
                    f"[yellow]No new exclusion patterns added to "
                    f'"{entity.canonical_name}".[/yellow]'
                )

    asyncio.run(_run())


@entity_app.command("remove-exclusion")
def remove_exclusion(
    entity_name: str = typer.Argument(
        ..., help="Canonical name of the entity to remove an exclusion pattern from."
    ),
    pattern: str = typer.Option(
        ...,
        "--pattern",
        help="Exclusion pattern to remove.",
    ),
) -> None:
    """Remove an exclusion pattern from a named entity."""

    async def _run() -> None:
        normalizer = TagNormalizationService()
        normalized_entity = normalizer.normalize(entity_name)

        if normalized_entity is None:
            console.print(
                Panel(
                    "[red]Entity name normalizes to empty string.[/red]",
                    title="Invalid Name",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        async with db_manager.session(echo=False) as session:
            # Look up entity by normalized canonical name (case-insensitive)
            result = await session.execute(
                select(NamedEntityDB).where(
                    NamedEntityDB.canonical_name_normalized == normalized_entity,
                )
            )
            entity = result.scalar_one_or_none()

            if entity is None:
                console.print(f'[red]Error: Entity "{entity_name}" not found[/red]')
                raise typer.Exit(code=1)

            trimmed = pattern.strip()
            current_patterns: list[str] = list(entity.exclusion_patterns or [])

            if trimmed not in current_patterns:
                console.print(
                    f'[yellow]Warning: Pattern "{trimmed}" not found '
                    f'on entity "{entity.canonical_name}"[/yellow]'
                )
                return

            current_patterns.remove(trimmed)
            entity.exclusion_patterns = current_patterns
            session.add(entity)
            await session.commit()

            console.print(
                f'Removed exclusion pattern "{trimmed}" from entity '
                f'"{entity.canonical_name}"'
            )
            console.print(
                f'Entity "{entity.canonical_name}" now has '
                f"{len(current_patterns)} exclusion pattern(s)"
            )

    asyncio.run(_run())


@entity_app.command("backfill-descriptions")
def backfill_descriptions(
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        is_flag=True,
        help="Preview which entities would be updated without writing.",
    ),
) -> None:
    """Copy classify --reason text into named_entities.description for entities with NULL descriptions."""

    async def _run() -> None:
        import uuid as uuid_mod

        async with db_manager.session(echo=False) as session:
            # Find classify operations (operation_type='create') with a reason,
            # where the created entity still has description = NULL.
            # rollback_data->'created_entity_id' holds the entity UUID string.
            query = (
                select(
                    TagOperationLogDB.reason,
                    TagOperationLogDB.rollback_data["created_entity_id"]
                    .as_string()
                    .label("entity_id_str"),
                )
                .where(
                    TagOperationLogDB.operation_type == "create",
                    TagOperationLogDB.reason.isnot(None),
                    TagOperationLogDB.rolled_back.is_(False),
                    TagOperationLogDB.rollback_data["created_entity_id"].isnot(None),
                )
                .order_by(TagOperationLogDB.performed_at.asc())
            )
            result = await session.execute(query)
            rows = list(result.all())

            if not rows:
                console.print(
                    Panel(
                        "[yellow]No classify operations with reasons found.[/yellow]",
                        title="Nothing to Backfill",
                        border_style="yellow",
                    )
                )
                return

            updated = 0
            skipped = 0

            if dry_run:
                preview_table = Table(
                    title="Backfill Preview (dry run)",
                    show_header=True,
                    header_style="bold blue",
                )
                preview_table.add_column("Entity ID", style="dim", width=10)
                preview_table.add_column("Name", style="cyan", width=30)
                preview_table.add_column("Reason", style="white", width=50)

            for row in rows:
                entity_id_str = row.entity_id_str
                reason = row.reason

                if not entity_id_str or entity_id_str == "null":
                    skipped += 1
                    continue

                try:
                    entity_id = uuid_mod.UUID(entity_id_str)
                except ValueError:
                    skipped += 1
                    continue

                # Check if entity exists and has NULL description
                entity_result = await session.execute(
                    select(NamedEntityDB).where(
                        NamedEntityDB.id == entity_id,
                        NamedEntityDB.description.is_(None),
                    )
                )
                entity = entity_result.scalar_one_or_none()

                if entity is None:
                    skipped += 1
                    continue

                if dry_run:
                    preview_table.add_row(
                        str(entity.id)[:8],
                        entity.canonical_name,
                        reason[:50] if reason else "",
                    )
                else:
                    entity.description = reason
                    session.add(entity)

                updated += 1

            if dry_run:
                console.print(preview_table)
                console.print(
                    f"\n[bold]Dry run:[/bold] {updated} entities would be updated, "
                    f"{skipped} skipped"
                )
            else:
                await session.commit()
                console.print(
                    Panel(
                        f"[bold]Updated:[/bold] {updated} entities\n"
                        f"[bold]Skipped:[/bold] {skipped} (already has description, "
                        f"entity not found, or invalid ID)",
                        title="[green]Backfill Complete[/green]",
                        border_style="green",
                    )
                )

    asyncio.run(_run())


def _redact_dsn(dsn: str) -> str:
    """Hide the password in a DSN for display (``user:pass@host`` -> ``user:***@host``)."""
    if "://" not in dsn or "@" not in dsn:
        return dsn
    scheme, rest = dsn.split("://", 1)
    creds, tail = rest.split("@", 1)
    if ":" in creds:
        user = creds.split(":", 1)[0]
        creds = f"{user}:***"
    return f"{scheme}://{creds}@{tail}"


def _block_without_set_at(block: Any) -> Any:
    """Structural view of a property block, ignoring the per-run ``set_at`` timestamp."""
    if isinstance(block, dict):
        return {k: v for k, v in block.items() if k != "set_at"}
    return block


def _property_diff_counts(
    current: dict[str, Any], merged: dict[str, Any]
) -> tuple[int, int]:
    """Return ``(added, updated)`` field counts between two property bags (ignoring ``set_at``)."""
    added = sum(1 for key in merged if key not in current)
    updated = sum(
        1
        for key in merged
        if key in current
        and _block_without_set_at(merged[key]) != _block_without_set_at(current[key])
    )
    return added, updated


@entity_app.command("backfill-wikidata-properties")
def backfill_wikidata_properties(
    apply: bool = typer.Option(
        False,
        "--apply",
        is_flag=True,
        help="Write changes. Without this, runs a read-only dry run (default).",
    ),
    allow_dev: bool = typer.Option(
        False,
        "--allow-dev",
        is_flag=True,
        help="Permit --apply against a dev database (otherwise refused).",
    ),
    limit: int | None = typer.Option(
        None,
        "--limit",
        help="Process at most N grounded entities (mainly for testing).",
    ),
    pause: float = typer.Option(
        3.5,
        "--pause",
        help="Seconds to wait between Wikidata requests (courtesy pacing).",
    ),
) -> None:
    """Re-fetch expanded Wikidata properties for grounded entities and refresh them (Feature 079).

    Dry run (default) reports per-entity added/updated field counts and writes nothing. ``--apply``
    prints the effective database, requires confirmation, writes a pre-change JSON backup, then
    upserts each entity's properties — fully replacing the Wikidata-sourced blocks while preserving
    any non-Wikidata (e.g. DBpedia) blocks (FR-015). Idempotent and resumable (commits per entity).
    """

    async def _run() -> None:
        dsn = settings.effective_database_url
        redacted = _redact_dsn(dsn)
        is_dev = "chronovista_dev" in dsn or ":5434" in dsn

        if apply:
            if is_dev and not allow_dev:
                console.print(
                    Panel(
                        f"[red]Refusing --apply against a dev database:[/red] {redacted}\n"
                        "Pass --allow-dev to backfill a dev database intentionally.",
                        title="Blocked",
                        border_style="red",
                    )
                )
                raise typer.Exit(1)
            console.print(f"[bold]Target database:[/bold] {redacted}")
            if not typer.confirm(
                f"Apply the Wikidata-property backfill to {redacted}?"
            ):
                console.print("[yellow]Aborted.[/yellow]")
                raise typer.Exit(1)

        client = WikidataClient()
        repo = NamedEntityRepository()

        async with db_manager.session(echo=False) as session:
            grounded = list(await repo.list_wikidata_grounded(session))
            if limit is not None:
                grounded = grounded[:limit]

            if not grounded:
                console.print(
                    Panel(
                        "[yellow]No Wikidata-grounded entities found.[/yellow]",
                        title="Nothing to Backfill",
                        border_style="yellow",
                    )
                )
                if not apply:
                    await session.rollback()
                return

            # Pre-change backup (apply only): id + prior properties for every entity in scope (FR-016).
            if apply:
                backup_dir = Path("backups")
                backup_dir.mkdir(exist_ok=True)
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                backup_path = backup_dir / f"enrichment_backfill_{stamp}.json"
                backup_path.write_text(
                    json.dumps(
                        [
                            {"id": str(e.id), "properties": e.properties}
                            for e in grounded
                        ],
                        indent=2,
                    )
                )
                console.print(
                    f"[dim]Backup written: {backup_path} ({len(grounded)} rows)[/dim]"
                )

            preview = Table(
                title="Wikidata Properties Backfill" + ("" if apply else " (dry run)"),
                show_header=True,
                header_style="bold blue",
            )
            preview.add_column("Entity", style="cyan", width=30)
            preview.add_column("+added", justify="right", width=8)
            preview.add_column("~updated", justify="right", width=9)

            changed = unchanged = errors = 0
            for index, entity in enumerate(grounded):
                external_ids = entity.external_ids or {}
                qid = external_ids.get("wikidata", {}).get("id")
                if not qid:
                    continue
                try:
                    fresh = await client.fetch_properties(str(qid))
                except WikidataUnavailable as exc:
                    errors += 1
                    logger.warning(
                        "backfill: Wikidata fetch failed for %s (%s): %s",
                        entity.id,
                        qid,
                        exc,
                    )
                    continue

                current = entity.properties or {}
                merged = wp.merge_wikidata_blocks(current, fresh)
                if merged == current:
                    unchanged += 1
                else:
                    changed += 1
                    added, updated = _property_diff_counts(current, merged)
                    preview.add_row(
                        f"{entity.canonical_name[:26]} ({str(entity.id)[:6]})",
                        str(added),
                        str(updated),
                    )
                    if apply:
                        await repo.replace_properties(
                            session, entity.id, properties=merged
                        )
                        await session.commit()  # per-entity commit -> resumable

                # Courtesy pacing between Wikidata calls (skip after the last).
                if pause > 0 and index < len(grounded) - 1:
                    await asyncio.sleep(pause)

            console.print(preview)
            summary = (
                f"changed={changed} unchanged={unchanged} "
                f"errors={errors} total={len(grounded)}"
            )
            if apply:
                console.print(
                    Panel(
                        f"[bold]Applied.[/bold] {summary}",
                        title="[green]Backfill Complete[/green]",
                        border_style="green",
                    )
                )
            else:
                # Dry run makes no writes; roll back explicitly since the session scope auto-commits on exit.
                await session.rollback()
                console.print(
                    Panel(
                        f"[bold]Dry run — nothing written.[/bold] {summary}\n"
                        "Re-run with --apply to write.",
                        title="Dry Run",
                        border_style="yellow",
                    )
                )

    asyncio.run(_run())


@entity_app.command("backfill-wikipedia-images")
def backfill_wikipedia_images(
    apply: bool = typer.Option(
        False,
        "--apply",
        is_flag=True,
        help="Write changes. Without this, runs a read-only dry run (default).",
    ),
    allow_dev: bool = typer.Option(
        False,
        "--allow-dev",
        is_flag=True,
        help="Permit --apply against a dev database (otherwise refused).",
    ),
    entity_type: str | None = typer.Option(
        None,
        "--entity-type",
        help="Narrow to one entity type (e.g. 'person'). Default: all grounded-no-image types.",
    ),
    limit: int | None = typer.Option(
        None,
        "--limit",
        help="Process at most N candidate entities (batching / resumption).",
    ),
    pause: float = typer.Option(
        3.5,
        "--pause",
        help="Seconds to wait between entities (Wikimedia rate-limit courtesy).",
    ),
) -> None:
    """Fill portraits for grounded entities with no image from free Wikimedia Commons images (093).

    For each grounded entity that has no uploaded and no usable automated image, resolves its
    English Wikipedia page and, when that page's free lead image is confirmed hosted on Wikimedia
    Commons and not non-free, stores the bare Commons filename as a ``source:"wikipedia"`` image
    block the existing resolver serves unchanged. A non-free, local-upload, or unverifiable image
    stores NOTHING (the legal invariant, FR-002).

    Dry run (default) performs the lookups, prints the per-entity outcome table and writes nothing.
    ``--apply`` prints the effective database, requires confirmation, writes a pre-change JSON
    backup, then stores per entity (committing per entity — resumable). Idempotent: an entity that
    already has any image is not selected, so a re-run re-attempts only the still-imageless (FR-010).

    Assumes no concurrent enrichment write to ``named_entities.properties`` during an apply run:
    candidates are snapshotted once up front and each write full-replaces the bag (with every other
    block preserved from that snapshot), so a block written by another process mid-run would be
    overwritten with stale data. Run it when no reground/property-refresh is in flight.
    """

    async def _run() -> None:
        dsn = settings.effective_database_url
        redacted = _redact_dsn(dsn)
        is_dev = "chronovista_dev" in dsn or ":5434" in dsn

        if apply:
            if is_dev and not allow_dev:
                console.print(
                    Panel(
                        f"[red]Refusing --apply against a dev database:[/red] {redacted}\n"
                        "Pass --allow-dev to backfill a dev database intentionally.",
                        title="Blocked",
                        border_style="red",
                    )
                )
                raise typer.Exit(1)
            console.print(f"[bold]Target database:[/bold] {redacted}")
            if not typer.confirm(f"Apply the Wikipedia-image backfill to {redacted}?"):
                console.print("[yellow]Aborted.[/yellow]")
                raise typer.Exit(1)

        fallback = WikipediaImageFallback()
        repo = NamedEntityRepository()

        async with db_manager.session(echo=False) as session:
            candidates = list(
                await repo.list_grounded_without_image(
                    session, entity_type=entity_type, limit=limit
                )
            )

            if not candidates:
                console.print(
                    Panel(
                        "[yellow]No grounded entities without an image found.[/yellow]",
                        title="Nothing to Backfill",
                        border_style="yellow",
                    )
                )
                if not apply:
                    await session.rollback()
                return

            # Pre-change backup (apply only): id + prior properties for every entity in scope.
            if apply:
                backup_dir = Path("backups")
                backup_dir.mkdir(exist_ok=True)
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
                backup_path = backup_dir / f"wikipedia_image_backfill_{stamp}.json"
                backup_path.write_text(
                    json.dumps(
                        [
                            {"id": str(e.id), "properties": e.properties}
                            for e in candidates
                        ],
                        indent=2,
                    )
                )
                console.print(
                    f"[dim]Backup written: {backup_path} ({len(candidates)} rows)[/dim]"
                )

            console.print(
                f"[bold]Evaluating {len(candidates)} candidate(s) against Wikipedia[/bold]"
                + ("" if apply else " [dim](dry run — nothing will be written)[/dim]")
            )

            # Outcome -> style for the streamed per-entity line: green=stored, yellow=declined,
            # dim=proven absence (no page / no lead image), red=error.
            outcome_styles = {
                FallbackOutcome.STORED: "green",
                FallbackOutcome.DECLINED_NON_FREE: "yellow",
                FallbackOutcome.DECLINED_NOT_COMMONS: "yellow",
                FallbackOutcome.NO_PAGE: "dim",
                FallbackOutcome.NO_LEAD_IMAGE: "dim",
                FallbackOutcome.ERROR: "red",
            }

            counts: dict[FallbackOutcome, int] = dict.fromkeys(FallbackOutcome, 0)
            # A live progress bar with each entity's outcome streamed ABOVE it as it resolves, so a
            # long rate-limited sweep shows real-time progress instead of a silent wait until the
            # end. `escape()` guards every rendered value against an entity name / filename that
            # happens to contain Rich markup. The per-entity line is printed through
            # `progress.console` so it renders cleanly above the bar.
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                console=console,
                transient=True,
            ) as progress:
                task = progress.add_task("Starting…", total=len(candidates))
                for index, entity in enumerate(candidates):
                    label = escape(
                        f"{entity.canonical_name[:26]} ({str(entity.id)[:6]})"
                    )
                    progress.update(task, description=label)

                    qid = wp.wikidata_qid(entity.external_ids)
                    if not qid:
                        # The query guarantees a grounded QID; skip defensively if one slips through.
                        progress.advance(task)
                        continue

                    result = await fallback.evaluate(entity.id, str(qid))
                    # Tally the evaluated OUTCOME (so a dry run reports what it *would* store); this
                    # is not a confirmation of rows written.
                    counts[result.outcome] += 1
                    detail = escape(result.filename or result.detail or "")
                    style = outcome_styles.get(result.outcome, "white")
                    progress.console.print(
                        f"[{style}]{result.outcome.value:<20}[/{style}] {label}"
                        + (f"  [dim]{detail}[/dim]" if detail else "")
                    )

                    if (
                        result.outcome is FallbackOutcome.STORED
                        and result.filename
                        and apply
                    ):
                        set_at = datetime.now(UTC).isoformat()
                        merged = {
                            **(entity.properties or {}),
                            "image": wp.wikipedia_image_block(result.filename, set_at),
                        }
                        await repo.replace_properties(
                            session, entity.id, properties=merged
                        )
                        await session.commit()  # per-entity commit -> resumable

                    progress.advance(task)
                    # Courtesy pacing between Wikimedia calls (skip after the last).
                    if pause > 0 and index < len(candidates) - 1:
                        await asyncio.sleep(pause)

            stored = counts[FallbackOutcome.STORED]
            summary = (
                f"stored={stored} "
                f"declined_non_free={counts[FallbackOutcome.DECLINED_NON_FREE]} "
                f"declined_not_commons={counts[FallbackOutcome.DECLINED_NOT_COMMONS]} "
                f"no_page={counts[FallbackOutcome.NO_PAGE]} "
                f"no_lead_image={counts[FallbackOutcome.NO_LEAD_IMAGE]} "
                f"error={counts[FallbackOutcome.ERROR]} total={len(candidates)}"
            )
            if apply:
                console.print(
                    Panel(
                        f"[bold]Applied.[/bold] {summary}",
                        title="[green]Backfill Complete[/green]",
                        border_style="green",
                    )
                )
            else:
                # Dry run makes no writes; roll back explicitly (the session scope auto-commits on exit).
                await session.rollback()
                console.print(
                    Panel(
                        f"[bold]Dry run — nothing written.[/bold] {summary}\n"
                        "Re-run with --apply to write.",
                        title="Dry Run",
                        border_style="yellow",
                    )
                )

    asyncio.run(_run())


async def _recount_counters(
    session: AsyncSession, *, dry_run: bool
) -> tuple[int, int, int]:
    """Recompute all entity/alias counters; roll back on dry-run, commit on apply.

    Returns ``(entities_recomputed, entity_counters_changed, alias_counters_changed)``.

    The explicit ``rollback``/``commit`` is REQUIRED, not cosmetic: ``db_manager.session``
    commits on normal scope exit, so a dry-run that merely *avoids* calling ``commit`` would still
    have its pending UPDATEs auto-committed when the session scope closes — i.e. the "preview" would
    silently write. Rolling back makes dry-run truly side-effect-free regardless of the ambient
    session scope, and committing here makes apply explicit (the later scope commit is then a no-op).
    """
    mention_repo = EntityMentionRepository()
    entity_ids = [
        row[0] for row in (await session.execute(select(NamedEntityDB.id))).all()
    ]

    entity_cols = select(
        NamedEntityDB.id, NamedEntityDB.mention_count, NamedEntityDB.video_count
    )
    alias_cols = select(EntityAliasDB.id, EntityAliasDB.occurrence_count)

    before_e = {
        r.id: (r.mention_count, r.video_count)
        for r in await session.execute(entity_cols)
    }
    before_a = {r.id: r.occurrence_count for r in await session.execute(alias_cols)}

    # Recompute in-session; the same session sees its own writes when we re-select below.
    await mention_repo.update_entity_counters(session, entity_ids)
    await mention_repo.update_alias_counters(session, entity_ids)

    after_e = {
        r.id: (r.mention_count, r.video_count)
        for r in await session.execute(entity_cols)
    }
    after_a = {r.id: r.occurrence_count for r in await session.execute(alias_cols)}

    entities_changed = sum(1 for k, v in after_e.items() if before_e.get(k) != v)
    aliases_changed = sum(1 for k, v in after_a.items() if before_a.get(k) != v)

    if dry_run:
        await session.rollback()
    else:
        await session.commit()

    return len(entity_ids), entities_changed, aliases_changed


@entity_app.command("recount")
def recount(
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview the counter deltas without writing.",
    ),
) -> None:
    """Recompute stored entity/alias counters from mentions (accent-insensitive, Feature 069).

    A full, idempotent recompute of ``named_entities.mention_count`` / ``video_count`` and
    ``entity_aliases.occurrence_count`` using the folded visible-name rule, so accented mentions that
    were recorded but previously hidden are reflected without re-scanning. Run this ONCE after the
    ``unaccent`` migration is applied — take a database backup first. It is a separate operator step,
    deliberately NOT run inside the migration (which the container auto-applies on deploy).
    """

    async def _run() -> None:
        async with db_manager.session(echo=False) as session:
            recomputed, entities_changed, aliases_changed = await _recount_counters(
                session, dry_run=dry_run
            )

            summary = (
                f"[bold]Entities recomputed:[/bold] {recomputed}\n"
                f"[bold]Entity counters changed:[/bold] {entities_changed}\n"
                f"[bold]Alias counters changed:[/bold] {aliases_changed}"
            )

            if dry_run:
                console.print(
                    Panel(
                        summary,
                        title="[yellow]Recount (dry run — nothing written)[/yellow]",
                        border_style="yellow",
                    )
                )
            else:
                console.print(
                    Panel(
                        summary,
                        title="[green]Recount Complete[/green]",
                        border_style="green",
                    )
                )

    asyncio.run(_run())


@entity_app.command("repair-mentions")
def repair_mentions(
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Report what would be repaired without writing.",
    ),
    video_ids: list[str] | None = typer.Option(
        None,
        "--video-id",
        help="Repair only these videos (repeatable). Default: the whole library.",
    ),
) -> None:
    """Repair transcript mentions left stale or duplicated by corrections (#426).

    Before 0.132.0, corrections could leave mentions pointing at the wrong
    words, and a later scan could record the same spoken name twice. This
    moves each mention that no longer reads as its text to the occurrence it
    belongs to (or removes it when another mention already records that
    occurrence), keeps one mention per occurrence, then recomputes the
    affected counters and marks their proximity for recompute. Running it
    again changes nothing.

    It also reclassifies mentions of a name the speaker stumbled over
    ("Quade uh Marlowe"): each is recorded as found across a disfluency gap,
    with the form it matched, so it counts like a clean mention. A stumbled
    mention the matcher no longer finds is left as it is and reported.
    Run it while no scan or batch correction is running.

    Run it once after upgrading, with --dry-run first, and take a database
    backup before the real run. It is a separate operator step, deliberately
    not a migration (which the container applies on every deploy).
    """
    from chronovista.services.mention_repair_service import MentionRepairService

    async def _run() -> None:
        async with db_manager.session(echo=False) as session:
            report = await MentionRepairService().repair(
                session, video_ids=video_ids, dry_run=dry_run
            )
            # db_manager.session commits on exit: roll back explicitly so a dry run
            # can never write. A real run has committed as it went.
            if dry_run:
                await session.rollback()

        by_kind = " · ".join(
            f"{key.replace('_', ' ')} {report.gap_relabelled_by_kind[key]}"
            for key in (*(kind.value for kind in GapKind), "mixed")
            if report.gap_relabelled_by_kind.get(key, 0) > 0
        )
        kinds = f"   ({by_kind})" if by_kind else ""
        summary = (
            f"[bold]Transcripts examined:[/bold] {report.transcripts_examined}\n"
            f"[bold]Stale mentions moved to their words:[/bold] {report.stale_moved}\n"
            f"[bold]Stale mentions removed:[/bold] {report.stale_removed}\n"
            f"[bold]Duplicate mentions removed:[/bold] {report.duplicates_removed}\n"
            f"[bold]Stumbled mentions reclassified:[/bold] "
            f"{report.gap_relabelled}{kinds}\n"
            f"  [bold]…of them over a speech-recognition error form:[/bold] "
            f"{report.gap_relabelled_to_error_form}\n"
            f"[bold]Stumbled mentions of a kind that does not count:[/bold] "
            f"{report.gap_unadmitted_moved} moved to the clean name · "
            f"{report.gap_unadmitted_removed} removed\n"
            f"[bold]Stumbled mentions not found again (unchanged):[/bold] "
            f"{report.gap_not_reproduced}\n"
            f"[bold]Entities recounted:[/bold] {report.entities_changed}\n"
            f"[bold]Transcripts marked for proximity recompute:[/bold] "
            f"{report.scopes_invalidated}"
        )
        if dry_run:
            title, style = (
                "[yellow]Mention repair (dry run — nothing written)[/yellow]",
                "yellow",
            )
        else:
            title, style = "[green]Mention repair complete[/green]", "green"
        console.print(Panel(summary, title=title, border_style=style))

    asyncio.run(_run())


@entity_app.command("audit-mentions")
def audit_mentions(
    save: Path | None = typer.Option(
        None,
        "--save",
        help="Write a snapshot of what transcript mentions count now to this file.",
    ),
    compare_with: Path | None = typer.Option(
        None,
        "--compare",
        help="Compare what counts now with a snapshot saved earlier.",
    ),
) -> None:
    """Check that a change to mention data lost nothing that counted.

    Save a snapshot before a repair, a full rescan or a batch correction, and
    compare after it. The comparison lists the places where an entity stopped
    being counted, and the videos it stopped being linked to. Removing a
    duplicate loses nothing. Exits 1 when something was lost.

    Snapshots hold library ids: keep them out of the repository (backups/ is
    ignored by git). Reads only; writes nothing to the database.
    """
    from chronovista.services.mention_audit_service import (
        MentionAuditSnapshot,
        compare,
        take_snapshot,
    )

    if save is None and compare_with is None:
        console.print("[red]Give --save, --compare, or both.[/red]")
        raise typer.Exit(2)
    before = MentionAuditSnapshot.load(compare_with) if compare_with else None
    lost = False

    async def _run() -> None:
        nonlocal lost
        async with db_manager.session(echo=False) as session:
            now = await take_snapshot(session)
        if save is not None:
            now.save(save)
            console.print(
                f"Saved: {len(now.counted_segments)} counted (entity, segment) "
                f"pairs, {len(now.associations)} (entity, video) links."
            )
        if before is None:
            return
        result = compare(before, now)
        summary = (
            f"[bold]Counted (entity, segment) pairs lost:[/bold] "
            f"{len(result.counted_segments_lost)} "
            f"({len(result.entities_losing_counts)} entities)\n"
            f"[bold]Counted (entity, segment) pairs gained:[/bold] "
            f"{result.counted_segments_gained}\n"
            f"[bold](entity, video) links lost:[/bold] "
            f"{len(result.associations_lost)}\n"
            f"[bold](entity, video) links gained:[/bold] {result.associations_gained}"
        )
        if result.holds:
            title, style = "[green]Nothing that counted was lost[/green]", "green"
        else:
            title, style = "[red]Counted mentions were lost[/red]", "red"
        console.print(Panel(summary, title=title, border_style=style))
        for entity_id, segment_id in sorted(result.counted_segments_lost, key=str)[:20]:
            console.print(f"  entity {entity_id}  segment {segment_id}")
        lost = not result.holds

    asyncio.run(_run())
    if lost:
        raise typer.Exit(1)


def _merge_scan_results(
    transcript_result: ScanResult | None,
    metadata_result: ScanResult | None,
) -> ScanResult:
    """Merge two ScanResult objects from transcript and metadata scans.

    Sums all numeric fields and combines dry_run_matches lists.  If only
    one result is provided, it is returned directly.

    Parameters
    ----------
    transcript_result : ScanResult | None
        Result from the transcript scan, or ``None`` if transcript was not scanned.
    metadata_result : ScanResult | None
        Result from the metadata scan, or ``None`` if no metadata sources.

    Returns
    -------
    ScanResult
        Merged aggregate statistics.
    """
    if transcript_result is None and metadata_result is None:
        return ScanResult()
    if transcript_result is None:
        return metadata_result  # type: ignore[return-value]
    if metadata_result is None:
        return transcript_result

    # Combine dry_run_matches
    combined_matches: list[dict[str, Any]] | None = None
    if (
        transcript_result.dry_run_matches is not None
        or metadata_result.dry_run_matches is not None
    ):
        combined_matches = []
        if transcript_result.dry_run_matches:
            combined_matches.extend(transcript_result.dry_run_matches)
        if metadata_result.dry_run_matches:
            combined_matches.extend(metadata_result.dry_run_matches)

    # unique_entities and unique_videos: we take the max since we cannot easily
    # merge the underlying sets here; in practice the CLI display does not need
    # exact deduplication across the two result objects.
    return ScanResult(
        segments_scanned=transcript_result.segments_scanned
        + metadata_result.segments_scanned,
        mentions_found=transcript_result.mentions_found
        + metadata_result.mentions_found,
        mentions_skipped=transcript_result.mentions_skipped
        + metadata_result.mentions_skipped,
        unique_entities=max(
            transcript_result.unique_entities, metadata_result.unique_entities
        ),
        unique_videos=max(
            transcript_result.unique_videos, metadata_result.unique_videos
        ),
        duration_seconds=transcript_result.duration_seconds
        + metadata_result.duration_seconds,
        dry_run=transcript_result.dry_run or metadata_result.dry_run,
        failed_batches=transcript_result.failed_batches
        + metadata_result.failed_batches,
        dry_run_matches=combined_matches,
        skipped_longest_match=(
            transcript_result.skipped_longest_match
            + metadata_result.skipped_longest_match
        ),
        skipped_exclusion_pattern=(
            transcript_result.skipped_exclusion_pattern
            + metadata_result.skipped_exclusion_pattern
        ),
    )


@entity_app.command("scan")
def scan_entities(
    entity_type: Annotated[
        str | None,
        typer.Option("--entity-type", help="Filter by entity type"),
    ] = None,
    video_id: Annotated[
        list[str] | None,
        typer.Option("--video-id", help="Filter by video ID (repeatable)"),
    ] = None,
    language: Annotated[
        str | None,
        typer.Option("--language", help="Filter by language code"),
    ] = None,
    batch_size: Annotated[
        int,
        typer.Option("--batch-size", help="Segments per batch", min=100, max=5000),
    ] = 500,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview without writing"),
    ] = False,
    full: Annotated[
        bool,
        typer.Option("--full", help="Delete and rescan all"),
    ] = False,
    new_entities_only: Annotated[
        bool,
        typer.Option("--new-entities-only", help="Scan only new entities"),
    ] = False,
    limit: Annotated[
        int,
        typer.Option("--limit", help="Dry-run preview row limit"),
    ] = 50,
    audit: Annotated[
        bool,
        typer.Option(
            "--audit",
            help="Report user-correction mentions with unregistered text forms",
        ),
    ] = False,
    entity_id: Annotated[
        str | None,
        typer.Option("--entity-id", help="Scan for a single entity"),
    ] = None,
    sources: Annotated[
        str,
        typer.Option(
            "--sources",
            help=(
                "Comma-separated list of sources to scan. "
                "Valid values: transcript, title, description. "
                "Default: transcript."
            ),
        ),
    ] = "transcript",
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help="Continue a previously-interrupted scan of the same scope "
            "from where it left off (per source), instead of restarting.",
        ),
    ] = False,
) -> None:
    """Scan transcript segments for named entity mentions.

    A live scan commits incrementally (per batch), so Ctrl+C keeps the work
    already done and prints how to resume; re-run with --resume to continue.
    """

    # Validate mutual exclusivity: --audit and --full
    if audit and full:
        raise typer.BadParameter("--audit and --full are mutually exclusive")

    # Parse and validate --sources
    valid_sources = {"transcript", "title", "description"}
    parsed_sources: list[str] = [s.strip() for s in sources.split(",") if s.strip()]
    if not parsed_sources:
        parsed_sources = ["transcript"]
    invalid_sources = [s for s in parsed_sources if s not in valid_sources]
    if invalid_sources:
        valid_list = ", ".join(sorted(valid_sources))
        console.print(
            Panel(
                f"[red]Invalid source(s): {', '.join(invalid_sources)}.\n"
                f"Valid values: {valid_list}[/red]",
                title="Invalid --sources",
                border_style="red",
            )
        )
        raise typer.Exit(code=1)

    # Validate entity type if provided
    if entity_type is not None:
        try:
            EntityType(entity_type)
        except ValueError:
            valid_types = ", ".join(t.value for t in EntityType)
            console.print(
                Panel(
                    f"[red]Invalid entity type '{entity_type}'. "
                    f"Valid values: {valid_types}[/red]",
                    title="Invalid --entity-type",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1) from None

    # Validate --entity-id UUID format if provided
    parsed_entity_uuid: uuid.UUID | None = None
    if entity_id is not None:
        try:
            parsed_entity_uuid = uuid.UUID(entity_id)
        except ValueError:
            console.print(
                Panel(
                    f"[red]Invalid value: {entity_id!r}\n"
                    f"Expected UUID format, e.g. 550e8400-e29b-41d4-a716-446655440000[/red]",
                    title="Invalid --entity-id",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1) from None

    session_factory = db_manager.get_session_factory()
    service = EntityMentionScanService(session_factory=session_factory)

    async def _run() -> None:
        if audit:
            # Audit mode: report unregistered mention texts (read-only)
            audit_results = await service.audit_unregistered_mentions()

            if not audit_results:
                console.print("[green]No unregistered mention texts found.[/green]")
                return

            audit_table = Table(
                title="Unregistered Mention Texts",
                show_header=True,
                header_style="bold blue",
            )
            audit_table.add_column("Entity", style="cyan", width=28)
            audit_table.add_column("Mention Text", style="green", width=28)
            audit_table.add_column(
                "Segment Count", style="yellow", justify="right", width=14
            )
            audit_table.add_column("Suggestion", style="dim", width=60)

            entity_ids_seen: set[str] = set()
            for canonical_name, entity_id, mention_text, segment_count in audit_results:
                entity_ids_seen.add(str(entity_id))
                suggestion = (
                    f'chronovista entities add-alias "{canonical_name}" '
                    f'--alias "{mention_text}"'
                )
                audit_table.add_row(
                    canonical_name,
                    mention_text,
                    str(segment_count),
                    suggestion,
                )

            console.print(audit_table)
            console.print(
                f"\nFound {len(audit_results)} unregistered mention text(s) "
                f"across {len(entity_ids_seen)} entity(ies)."
            )
            return

        # Resolve --entity-id: validate existence and status, then set scan params
        effective_entity_type: str | None = entity_type
        effective_new_entities_only: bool = new_entities_only
        effective_entity_ids: list[uuid.UUID] | None = None

        if parsed_entity_uuid is not None:
            async with db_manager.session(echo=False) as session:
                db_entity = await session.get(NamedEntityDB, parsed_entity_uuid)
                if db_entity is None:
                    console.print(
                        Panel(
                            f"[red]No entity found with ID {parsed_entity_uuid}[/red]",
                            title="Entity not found",
                            border_style="red",
                        )
                    )
                    raise typer.Exit(code=1)
                if db_entity.status != "active":
                    console.print(
                        Panel(
                            f"[red]Entity is not active (status: {db_entity.status})[/red]",
                            title="Entity is not active",
                            border_style="red",
                        )
                    )
                    raise typer.Exit(code=1)
            effective_entity_type = None
            effective_new_entities_only = False
            effective_entity_ids = [parsed_entity_uuid]

        elif new_entities_only:
            # Resolve the zero-mention set ONCE and express it as explicit ids.
            #
            # `--sources transcript,title,description` dispatches two service
            # calls, and each would otherwise re-evaluate "has zero mentions"
            # against the database. The transcript scan runs first and writes,
            # so by the time the metadata scan loads its patterns those entities
            # are no longer new and get filtered out — 23 of 32 entities ended up
            # with transcript mentions only, missing titles and descriptions
            # entirely, which is the surface with 100% coverage rather than 2.4%.
            #
            # Pinning the set up front makes the scope identical for every phase
            # regardless of what earlier phases wrote.
            async with db_manager.session(echo=False) as session:
                mention_repo = EntityMentionRepository()
                effective_entity_ids = (
                    await mention_repo.get_entities_with_zero_mentions(
                        session, entity_type=entity_type
                    )
                )
            effective_new_entities_only = False
            if not effective_entity_ids:
                console.print("[yellow]No entities with zero mentions.[/yellow]")
                return

        # Determine which service calls to make based on parsed_sources
        transcript_sources = ["transcript"] if "transcript" in parsed_sources else []
        metadata_sources = [s for s in parsed_sources if s != "transcript"]
        has_metadata_sources = bool(metadata_sources)

        if dry_run:
            # Dry-run mode: show preview table
            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                progress.add_task("Scanning (dry run)...", total=None)

                transcript_result: ScanResult | None = None
                metadata_result: ScanResult | None = None

                if transcript_sources:
                    transcript_result = await service.scan(
                        entity_type=effective_entity_type,
                        video_ids=video_id,
                        language_code=language,
                        batch_size=batch_size,
                        dry_run=True,
                        full_rescan=full,
                        new_entities_only=effective_new_entities_only,
                        limit=limit,
                        entity_ids=effective_entity_ids,
                    )

                if metadata_sources:
                    metadata_result = await service.scan_metadata(
                        sources=metadata_sources,
                        entity_type=effective_entity_type,
                        video_ids=video_id,
                        language_code=language,
                        batch_size=batch_size,
                        dry_run=True,
                        full_rescan=full,
                        new_entities_only=effective_new_entities_only,
                        entity_ids=effective_entity_ids,
                        limit=limit,
                    )

            result = _merge_scan_results(transcript_result, metadata_result)

            if not result.dry_run_matches:
                console.print(
                    "[yellow]No entity mentions found matching the criteria.[/yellow]"
                )
                raise typer.Exit(code=0)

            preview_table = Table(
                title="Entity Mention Scan Preview (dry run)",
                show_header=True,
                header_style="bold blue",
            )
            preview_table.add_column("video_id", style="dim", width=14)
            preview_table.add_column("segment_id", style="dim", width=12)
            preview_table.add_column("start_time", style="dim", width=10)
            if has_metadata_sources:
                preview_table.add_column("source", style="blue", width=12)
            preview_table.add_column("entity_name", style="cyan", width=24)
            preview_table.add_column("entity_type", style="magenta", width=16)
            preview_table.add_column("matched_text", style="green", width=20)
            preview_table.add_column("context", style="white", width=40)

            for match in result.dry_run_matches:
                context_text = match.get("context", "") or ""
                if len(context_text) > 40:
                    context_text = context_text[:37] + "..."

                match_source: str = match.get("source", "transcript")
                is_metadata = match_source in ("title", "description")

                # For metadata mentions, segment_id and start_time display as em dash
                segment_id_str = (
                    "\u2014" if is_metadata else str(match.get("segment_id"))
                )
                start_time_val = match.get("start_time")
                start_time_str = (
                    "\u2014"
                    if is_metadata or start_time_val is None
                    else f"{start_time_val:.1f}"
                )

                row_values: list[str] = [
                    match["video_id"],
                    segment_id_str,
                    start_time_str,
                ]
                if has_metadata_sources:
                    row_values.append(match_source)
                row_values.extend(
                    [
                        match["entity_name"],
                        match["entity_type"],
                        match["matched_text"],
                        context_text,
                    ]
                )
                preview_table.add_row(*row_values)

            console.print(preview_table)

            # Summary line: say "N videos scanned" when metadata sources included
            if has_metadata_sources:
                scanned_label = f"{result.segments_scanned:,} videos scanned"
            else:
                scanned_label = f"{result.segments_scanned:,} segments scanned"

            dry_run_summary = (
                f"\nDry run complete: [bold]{result.mentions_found:,}[/bold] mentions "
                f"would be created across [bold]{result.unique_videos:,}[/bold] videos "
                f"for [bold]{result.unique_entities:,}[/bold] entities "
                f"({scanned_label}, "
                f"{result.duration_seconds:.1f}s)"
            )
            if result.skipped_longest_match > 0 or result.skipped_exclusion_pattern > 0:
                dry_run_summary += (
                    f"\nSkipped (exclusion patterns): {result.skipped_exclusion_pattern:,}"
                    f"  |  Skipped (longest-match-wins): {result.skipped_longest_match:,}"
                )
            console.print(dry_run_summary)
        else:
            # Live mode: incremental commits + Ctrl+C-safe resume (#291)
            import signal as _signal

            from chronovista.cli.scan_resume_state import (
                clear_scope_if_all_complete,
                compute_scope_key,
                is_source_completed,
                read_position,
                record_cursor,
            )

            scope_key = compute_scope_key(
                sources=parsed_sources,
                entity_type=effective_entity_type,
                entity_ids=(
                    [str(e) for e in effective_entity_ids]
                    if effective_entity_ids
                    else None
                ),
                video_ids=video_id,
                language=language,
                full=full,
            )
            expected_state_sources: list[str] = []
            if transcript_sources:
                expected_state_sources.append("transcript")
            if metadata_sources:
                expected_state_sources.append("metadata")

            stop_requested = {"v": False}
            current_pos = {"v": "start"}

            def _handle_sigint(signum: int, frame: object) -> None:
                stop_requested["v"] = True

            def _should_continue() -> bool:
                return not stop_requested["v"]

            previous_handler = _signal.signal(_signal.SIGINT, _handle_sigint)
            transcript_result_live: ScanResult | None = None
            metadata_result_live: ScanResult | None = None
            try:
                with Progress(
                    SpinnerColumn(),
                    TextColumn("[progress.description]{task.description}"),
                    BarColumn(),
                    TaskProgressColumn(),
                    console=console,
                ) as progress:
                    task = progress.add_task("Scanning...", total=None)

                    def _progress_callback(scanned: int, found: int) -> None:
                        progress.update(
                            task,
                            completed=scanned,
                            description=(
                                f"Scanning... ({found:,} mentions found; "
                                f"at {current_pos['v']})"
                            ),
                        )

                    # On resume, skip a phase that already finished for this
                    # scope (e.g. transcript done, metadata interrupted) rather
                    # than re-scanning it from scratch.
                    _skip_transcript = resume and is_source_completed(
                        scope_key, "transcript"
                    )
                    if transcript_sources and not _skip_transcript:
                        progress.update(task, description="Scanning segments...")
                        t_resume: int | None = None
                        if resume:
                            _saved = read_position(scope_key, "transcript")
                            if _saved is not None:
                                t_resume = int(_saved.cursor)

                        def _t_checkpoint(last_id: int) -> None:
                            current_pos["v"] = f"segment {last_id}"
                            record_cursor(scope_key, "transcript", str(last_id))

                        transcript_result_live = await service.scan(
                            entity_type=effective_entity_type,
                            video_ids=video_id,
                            language_code=language,
                            batch_size=batch_size,
                            dry_run=False,
                            full_rescan=full,
                            new_entities_only=effective_new_entities_only,
                            progress_callback=_progress_callback,
                            entity_ids=effective_entity_ids,
                            resume_from=t_resume,
                            should_continue=_should_continue,
                            checkpoint_callback=_t_checkpoint,
                        )
                        if transcript_result_live.completed:
                            record_cursor(
                                scope_key,
                                "transcript",
                                str(transcript_result_live.last_processed_id or 0),
                                completed=True,
                            )

                    # Skip the metadata phase if the transcript phase was interrupted.
                    _skip_metadata = resume and is_source_completed(
                        scope_key, "metadata"
                    )
                    if metadata_sources and not _skip_metadata and _should_continue():
                        progress.update(
                            task,
                            description=f"Scanning {', '.join(metadata_sources)}...",
                        )
                        m_resume: str | None = None
                        if resume:
                            _saved_m = read_position(scope_key, "metadata")
                            if _saved_m is not None:
                                m_resume = _saved_m.cursor

                        def _m_checkpoint(vid: str) -> None:
                            current_pos["v"] = f"video {vid}"
                            record_cursor(scope_key, "metadata", vid)

                        metadata_result_live = await service.scan_metadata(
                            sources=metadata_sources,
                            entity_type=effective_entity_type,
                            video_ids=video_id,
                            language_code=language,
                            batch_size=batch_size,
                            dry_run=False,
                            full_rescan=full,
                            new_entities_only=effective_new_entities_only,
                            entity_ids=effective_entity_ids,
                            progress_callback=_progress_callback,
                            resume_from_video_id=m_resume,
                            should_continue=_should_continue,
                            checkpoint_callback=_m_checkpoint,
                        )
                        if metadata_result_live.completed:
                            record_cursor(
                                scope_key,
                                "metadata",
                                metadata_result_live.last_processed_video_id or "",
                                completed=True,
                            )
            finally:
                _signal.signal(_signal.SIGINT, previous_handler)

            # Clear the scope's resume entry once every ran source completed.
            clear_scope_if_all_complete(scope_key, expected_state_sources)

            # Observability (FR-017): tell the operator whether the run finished
            # or was interrupted (and how to resume) — completed only if every
            # source phase that ran reported completion.
            _interrupted = stop_requested["v"] or any(
                r is not None and not r.completed
                for r in (transcript_result_live, metadata_result_live)
            )
            if _interrupted:
                console.print(
                    "[yellow]Scan interrupted — committed work was kept. "
                    "Re-run with [bold]--resume[/bold] to continue where it left "
                    "off.[/yellow]"
                )

            result = _merge_scan_results(transcript_result_live, metadata_result_live)

            # Summary label: "Segments scanned" vs "Videos scanned"
            if has_metadata_sources:
                scanned_key = "Videos scanned"
            else:
                scanned_key = "Segments scanned"

            # Summary panel
            summary_lines = [
                f"[bold]{scanned_key}:[/bold] {result.segments_scanned:,}",
                f"[bold]Mentions found:[/bold] {result.mentions_found:,}",
                f"[bold]Mentions skipped:[/bold] {result.mentions_skipped:,}",
                f"[bold]Skipped (exclusion patterns):[/bold] {result.skipped_exclusion_pattern:,}",
                f"[bold]Skipped (longest-match-wins):[/bold] {result.skipped_longest_match:,}",
                f"[bold]Unique entities:[/bold] {result.unique_entities:,}",
                f"[bold]Unique videos:[/bold] {result.unique_videos:,}",
                f"[bold]Duration:[/bold] {result.duration_seconds:.1f}s",
            ]
            if result.failed_batches > 0:
                summary_lines.append(
                    f"[bold red]Failed batches:[/bold red] {result.failed_batches:,}"
                )

            border = "green" if result.failed_batches == 0 else "yellow"
            title = (
                "[green]Scan Complete[/green]"
                if result.failed_batches == 0
                else "[yellow]Scan Complete (with failures)[/yellow]"
            )

            console.print(
                Panel(
                    "\n".join(summary_lines),
                    title=title,
                    border_style=border,
                )
            )

    asyncio.run(_run())


@entity_app.command("stats")
def entity_stats(
    entity_type: Annotated[
        str | None,
        typer.Option("--entity-type", help="Filter statistics by entity type."),
    ] = None,
    top: Annotated[
        int,
        typer.Option("--top", help="Number of top entities to display."),
    ] = 10,
) -> None:
    """Display aggregate entity mention statistics."""

    async def _run() -> None:
        # Validate entity type if provided
        if entity_type is not None:
            try:
                EntityType(entity_type)
            except ValueError:
                valid_types = ", ".join(t.value for t in EntityType)
                console.print(
                    Panel(
                        f"[red]Invalid entity type '{entity_type}'. "
                        f"Valid values: {valid_types}[/red]",
                        title="Invalid --entity-type",
                        border_style="red",
                    )
                )
                raise typer.Exit(code=1) from None

        repo = EntityMentionRepository()

        async with db_manager.session(echo=False) as session:
            stats = await repo.get_statistics(session, entity_type=entity_type)

            # Overview panel
            filter_note = (
                f"\n[bold]Filter:[/bold] entity_type = {entity_type}"
                if entity_type is not None
                else ""
            )
            overview = (
                f"[bold]Total mentions:[/bold] {stats['total_mentions']:,}\n"
                f"[bold]Entities with mentions:[/bold] "
                f"{stats['unique_entities_with_mentions']:,} / {stats['total_entities']:,}\n"
                f"[bold]Videos with mentions:[/bold] {stats['unique_videos_with_mentions']:,}\n"
                f"[bold]Coverage:[/bold] {stats['coverage_pct']:.1f}%"
                f"{filter_note}"
            )
            console.print(
                Panel(
                    overview,
                    title="Entity Mention Statistics",
                    border_style="blue",
                )
            )

            # Type breakdown table
            if stats["type_breakdown"]:
                type_table = Table(
                    title="By Entity Type",
                    show_header=True,
                    header_style="bold blue",
                )
                type_table.add_column("Type", style="magenta", width=20)
                type_table.add_column(
                    "Entities", style="green", justify="right", width=10
                )
                type_table.add_column(
                    "Mentions", style="cyan", justify="right", width=12
                )
                for tb in stats["type_breakdown"]:
                    type_table.add_row(
                        tb["entity_type"],
                        str(tb["entity_count"]),
                        f"{tb['mention_count']:,}",
                    )
                console.print(type_table)

            # Top entities table
            top_entities = stats["top_entities"][:top]
            if top_entities:
                top_table = Table(
                    title=f"Top {len(top_entities)} Entities by Video Count",
                    show_header=True,
                    header_style="bold blue",
                )
                top_table.add_column("Name", style="cyan", width=30)
                top_table.add_column("Type", style="magenta", width=16)
                top_table.add_column(
                    "Mentions", style="green", justify="right", width=10
                )
                top_table.add_column(
                    "Videos", style="yellow", justify="right", width=10
                )
                for ent in top_entities:
                    top_table.add_row(
                        ent["canonical_name"],
                        ent["entity_type"],
                        f"{ent['mention_count']:,}",
                        f"{ent['video_count']:,}",
                    )
                console.print(top_table)

            if not stats["type_breakdown"] and not top_entities:
                console.print(
                    Panel(
                        "[yellow]No entity mentions found. "
                        "Run 'entities scan' first.[/yellow]",
                        title="No Data",
                        border_style="yellow",
                    )
                )

    asyncio.run(_run())


@entity_app.command("load-enrichment")
def load_enrichment_command(
    ledger: Annotated[
        Path,
        typer.Option(
            "--ledger",
            help="Path to the entity-resolution ledger export (JSON).",
        ),
    ] = Path("data/entity-resolution/entities.json"),
    apply: Annotated[
        bool,
        typer.Option(
            "--apply",
            help="Write changes. Without this flag the command is a dry run.",
        ),
    ] = False,
) -> None:
    """Load knowledge-base enrichment from the ledger into the database (Feature 067).

    Dry run by default; pass ``--apply`` to write. Reports how many entities were written,
    which records were skipped because the entity is absent (FR-005b), and whether the export
    covers every active entity (FR-007/ST-006 — a stale partial snapshot fails coverage even
    when every write succeeds).

    Operational (S7): verify the effective database target before ``--apply`` — a
    development-mode flag can silently redirect writes to the dev database.
    """

    async def _run() -> None:
        if not ledger.exists():
            console.print(
                Panel(
                    f"[red]Ledger export not found:[/red] {ledger}",
                    title="Not Found",
                    border_style="red",
                )
            )
            raise typer.Exit(code=1)

        records = parse_ledger(ledger)

        async with db_manager.session(echo=False) as session:
            report = await load_enrichment(session, records, apply=apply)
            if apply:
                await session.commit()

        table = Table(title="Enrichment Load" + ("" if apply else " (dry run)"))
        table.add_column("Metric")
        table.add_column("Value", justify="right")
        table.add_row("Records parsed", str(report.total_records))
        table.add_row("Written" if apply else "Would write", str(report.written))
        table.add_row("Skipped (entity absent)", str(len(report.skipped_absent)))
        table.add_row("Active entities in DB", str(report.active_entity_count))
        table.add_row("Active entities covered", str(report.active_covered))
        table.add_row(
            "Active entities MISSING from export", str(len(report.missing_active))
        )
        console.print(table)

        if report.coverage_complete:
            console.print(
                "[green]Coverage complete: the export covers every active entity.[/green]"
            )
        else:
            console.print(
                Panel(
                    f"[yellow]Coverage INCOMPLETE:[/yellow] {len(report.missing_active)} active "
                    "entities are not in the export. This looks like a stale partial snapshot — "
                    "re-export the ledger before trusting this load (ST-006).",
                    title="Coverage Gap",
                    border_style="yellow",
                )
            )

    asyncio.run(_run())
