"""Entity mention endpoints for video entity summaries and entity-to-videos lookups.

This module handles the REST API endpoints for querying entity mentions
across videos, including per-video entity summaries and reverse lookups
from entity to videos.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.api.deps import (
    get_canonical_tag_repository,
    get_channel_repository,
    get_db,
    get_entity_alias_repository,
    get_entity_category_repository,
    get_entity_curation_service,
    get_entity_mention_repository,
    get_entity_operation_log_repository,
    get_entity_video_exclusion_repository,
    get_named_entity_repository,
    get_tag_management_service,
    get_video_repository,
    require_auth,
    require_local_identity,
)
from chronovista.api.query_protection import (
    check_rate_limit,
    get_client_id,
    run_with_timeout,
)
from chronovista.api.routers.responses import (
    CONFLICT_RESPONSE,
    NOT_FOUND_RESPONSE,
    VALIDATION_ERROR_RESPONSE,
)
from chronovista.api.schemas.candidates import (
    TagFootprintMatch,
    TagFootprintResponse,
    TagLinkRequest,
    TagLinkResponse,
)
from chronovista.api.schemas.channel_ownership import (
    AddEntityChannelRequest,
    EntityChannelLink,
    EntityChannelsResponse,
)
from chronovista.api.schemas.entity_mentions import (
    AddEntityTagRequest,
    AddEntityTagResponse,
    AddEntityTagResult,
    ClassifyTagRequest,
    CooccurringEntitiesResponse,
    CooccurringEntity,
    CreateEntityAliasRequest,
    CreateEntityRequest,
    DistinctiveCategoriesResponse,
    DistinctiveCategory,
    DuplicateCheckResponse,
    EntityAliasSummary,
    EntityCategoriesResponse,
    EntityCategoryWithCount,
    EntitySearchResult,
    EntityTagsResponse,
    EntityTagsResult,
    EntityVideoExclusionCreateResponse,
    EntityVideoExclusionListResponse,
    EntityVideoResponse,
    EntityVideoResult,
    ExclusionPatternRequest,
    ExistingEntityInfo,
    GroundingRequest,
    LatestScanJobResponse,
    LinkedTagSummary,
    ManualAssociationResponse,
    MentionPreview,
    MergedTagSummary,
    PhoneticMatchResponse,
    ReferencedByEntity,
    ReferencedByGroup,
    ReferencedByResponse,
    ScanJobData,
    ScanJobResponse,
    ScanRequest,
    ScanResultData,
    SharedCategoryNeighbour,
    SharedCategoryNeighboursResponse,
    SharedCategoryRef,
    UnlinkResponse,
    UnlinkResult,
    UnMergeRequest,
    UnMergeResponse,
    UnMergeResult,
    UpdateEntityAliasRequest,
    UpdateEntityRequest,
    VideoEntitiesResponse,
    VideoEntitySummary,
)
from chronovista.api.schemas.responses import ApiResponse, PaginationMeta
from chronovista.config.database import db_manager
from chronovista.config.settings import settings
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.exceptions import (
    APIValidationError,
    BadRequestError,
    ConflictError,
    NotFoundError,
)
from chronovista.models.correction_actors import ACTOR_USER_LOCAL
from chronovista.models.entity_alias import EntityAliasCreate
from chronovista.models.entity_enrichment import (
    EntityEnrichment,
    EntityIdentifierView,
    ExternalIdentifier,
)
from chronovista.models.entity_image import (
    EntityImageState,
    ImageSource,
    SetImageSourceRequest,
)
from chronovista.models.entity_operation_log import (
    AssociationExclusionRollback,
    EntityOperationLogCreate,
)
from chronovista.models.entity_video_exclusion import EntityVideoExclusionCreate
from chronovista.models.enums import (
    DiscoveryMethod,
    EntityAliasType,
    EntityType,
    EvidenceScope,
    TagStatus,
)
from chronovista.models.named_entity import NamedEntityCreate
from chronovista.models.youtube_types import parse_channel_ref
from chronovista.repositories.canonical_tag_repository import CanonicalTagRepository
from chronovista.repositories.channel_ownership_assertion_repository import (
    ChannelOwnershipAssertionRepository,
)
from chronovista.repositories.channel_repository import ChannelRepository
from chronovista.repositories.entity_alias_repository import EntityAliasRepository
from chronovista.repositories.entity_category_repository import (
    EntityCategoryRepository,
)
from chronovista.repositories.entity_mention_repository import EntityMentionRepository
from chronovista.repositories.entity_operation_log_repository import (
    EntityOperationLogRepository,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.entity_video_exclusion_repository import (
    EntityVideoExclusionRepository,
)
from chronovista.repositories.named_entity_repository import (
    ManualImageMissingError,
    NamedEntityRepository,
)
from chronovista.repositories.video_repository import VideoRepository
from chronovista.services.category_coverage import title_from_dbpedia_iri
from chronovista.services.entity_creation import (
    build_grounding,
    create_and_ground_entity,
)
from chronovista.services.entity_curation_service import (
    EntityCurationService,
    EntityNameCollisionError,
    EntityNotFoundError,
    InvalidEntityEditError,
    OperationAlreadyUndoneError,
    OperationNotFoundError,
)
from chronovista.services.entity_enrichment_service import (
    EntityEnrichmentService,
    get_enrichment_service,
    schedule_enrichment,
)
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    ScanResult,
    merge_scan_results,
)
from chronovista.services.image_cache import ImageCacheConfig, ImageCacheService
from chronovista.services.image_validation import (
    MAX_IMAGE_BYTES,
    ImageValidationError,
    read_and_validate,
)
from chronovista.services.phonetic_matcher import PhoneticMatcher
from chronovista.services.relation_groups import (
    CURATED_INBOUND_FIELDS,
    INBOUND_FIELDS,
    RELATION_GROUPS,
)
from chronovista.services.tag_management import TagManagementService
from chronovista.services.tag_normalization import TagNormalizationService
from chronovista.services.wikidata_client import WikidataClient, WikidataUnavailable
from chronovista.services.wikidata_properties import wikidata_qid

router = APIRouter(dependencies=[Depends(require_auth)])

# Ceiling for the appears-with panel (FR-023a). The default of 12 fills a
# column without scrolling; this bound exists so "reveal more" cannot walk the
# list to an unbounded size on a hub entity with hundreds of partners.
MAX_COOCCURRING_LIMIT = 50

# The tag normalizer is the one remaining module-level singleton: a stateless,
# I/O-free service still used by create_entity / create_entity_alias / the
# duplicate check. Every repository/service that touches the database is now
# injected per-request via Depends (#256); the former repo/service singletons
# were removed once all endpoints were migrated.
_normalizer = TagNormalizationService()

logger = logging.getLogger(__name__)

# In-flight scan guard: tracks entity/video scans currently running
_scans_in_progress: set[str] = set()

# Registry of asynchronous scan jobs, keyed by job id. Ephemeral and in-memory:
# jobs do not survive a server restart (acceptable for a single-user tool — a
# lost scan is simply re-run). If durability is ever needed, back this with a
# jobs table.
_scan_jobs: dict[str, ScanJobData] = {}

# Shown to the user. The exception itself can hold SQL and library text, so it is
# only logged.
_SCAN_FAILED_MESSAGE = (
    "The scan stopped because of an error. Anything it already saved is kept. "
    "Please scan again."
)
# Strong references to running background scan tasks so the event loop does not
# garbage-collect them mid-run.
_scan_tasks: set[asyncio.Task[None]] = set()
# Cap on retained jobs to bound memory; oldest terminal jobs are pruned first.
_MAX_SCAN_JOBS = 100

# Rate limit for the duplicate check. This endpoint fires on every keystroke
# with no client-side debounce (useCheckDuplicate is keyed on the name input),
# which is what earns it a limiter — see chronovista.api.query_protection for
# the rule and why it is not applied router-wide.
RATE_LIMIT_DUPLICATE_CHECK = 50

# Storage for rate limit tracking
_duplicate_check_counts: dict[str, list[float]] = defaultdict(list)


# Image-cache service for the manual-portrait upload path (Feature 092). Constructed with the
# durable manual-image store and the evictable entities render cache so the upload route can both
# persist bytes (``save_manual_image``) and clear a stale Wikidata render (``invalidate_entity``).
# Mirrors the serving singleton in ``api/routers/images.py`` so both resolve the same directories.
_image_cache_service = ImageCacheService(
    config=ImageCacheConfig(
        cache_dir=settings.cache_dir,
        channels_dir=settings.cache_dir / "images" / "channels",
        videos_dir=settings.cache_dir / "images" / "videos",
        entities_dir=settings.cache_dir / "images" / "entities",
        manual_images_dir=settings.data_dir / "entity_images",
    )
)

# Read the upload in 1 MiB slices so an oversized file is rejected before it is fully buffered;
# ``read_and_validate`` enforces the real cap authoritatively as it consumes the chunks.
_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _has_wikidata_image(properties: dict[str, Any] | None) -> bool:
    """True iff the entity has a usable automated Wikidata/Commons image (Feature 092, FR-012).

    Mirrors the resolver's ``properties.image.values[0]`` extraction: a non-empty string filename
    at that path is the single source of truth for "an automated image exists".
    """
    if not isinstance(properties, dict):
        return False
    block = properties.get("image")
    if not isinstance(block, dict):
        return False
    values = block.get("values")
    return (
        isinstance(values, list)
        and bool(values)
        and isinstance(values[0], str)
        and bool(values[0])
    )


def _build_image_state(entity: NamedEntityDB) -> EntityImageState:
    """Assemble the entity's resolved image state from its row (Feature 092, FR-012).

    ``version`` is the effective image's timestamp and is the portrait ``?v=`` cache-buster: the
    manual upload time when the manual source is both preferred and present, otherwise the automated
    image's ``properties.image.set_at``, otherwise ``None`` (only a placeholder applies). Because an
    upload always stamps a fresh ``manual_image_uploaded_at``, ``version`` changes on every
    image-state change, which is what lets the frontend bust its cached portrait.
    """
    has_manual = entity.manual_image_ext is not None
    properties = entity.properties
    has_wikidata = _has_wikidata_image(properties)
    # The column is typed ``str`` but a DB CHECK pins it to exactly these two values; narrow it
    # to the ``ImageSource`` literal so the state model's strict typing holds.
    source: ImageSource = (
        "manual" if entity.image_source_preference == "manual" else "wikidata"
    )
    version: str | None = None
    if (
        source == "manual"
        and has_manual
        and entity.manual_image_uploaded_at is not None
    ):
        version = entity.manual_image_uploaded_at.isoformat()
    elif isinstance(properties, dict):
        block = properties.get("image")
        if isinstance(block, dict):
            set_at = block.get("set_at")
            if isinstance(set_at, str) and set_at:
                version = set_at
    return EntityImageState(
        has_manual=has_manual,
        has_wikidata=has_wikidata,
        source=source,
        version=version,
    )


def _wikidata_description_fallback(properties: dict[str, Any] | None) -> str | None:
    """First Wikidata reference-block description, for list display when an entity has no
    hand-set ``description`` column.

    Candidate-promoted / enrichment-only entities store the Wikidata description in
    ``properties.wikidata_description`` (a display-only reference block) rather than the
    ``description`` column, which stays empty until a human writes one. The detail page already
    falls back to this value (badged "from Wikidata"); this gives the list endpoint the same
    value so the two views agree instead of the list showing "No description available".
    """
    block = (properties or {}).get("wikidata_description")
    if isinstance(block, dict):
        values = block.get("values")
        if isinstance(values, list) and values and isinstance(values[0], str):
            return values[0] or None
    return None


@router.get(
    "/entities",
    status_code=200,
    summary="List named entities with filtering and sorting",
)
async def list_entities(
    type: str | None = Query(default=None, description="Filter by entity type"),
    has_mentions: bool | None = Query(
        default=None, description="Filter by mention presence"
    ),
    search: str | None = Query(
        default=None, description="Search by name (case- and accent-insensitive)"
    ),
    sort: str | None = Query(
        default=None, description="Sort field: name (default), mentions"
    ),
    limit: int = Query(default=50, ge=1, le=200, description="Items per page"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
    status: str | None = Query(
        default=None, description="Filter by entity status (active, merged, deprecated)"
    ),
    search_aliases: bool = Query(
        default=False,
        description=(
            "When true, also match entity_aliases.alias_name (case- and "
            "accent-insensitive) in addition to canonical_name. Only active "
            "entities are surfaced through the alias path."
        ),
    ),
    exclude_alias_types: str | None = Query(
        default=None,
        description=(
            "Comma-separated alias types to exclude from alias search when "
            "search_aliases=true. The legacy 'asr_error' value is accepted for "
            "backward compatibility but matches nothing (ASR-error strings are no "
            "longer stored as aliases)."
        ),
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """List named entities with optional filters, search, and sorting.

    Parameters
    ----------
    type : str | None
        Filter by entity_type value (person, organization, place, etc.).
    has_mentions : bool | None
        If True, only entities with mention_count > 0.
        If False, only entities with mention_count = 0.
    search : str | None
        Case- and accent-insensitive substring search on canonical_name (and
        alias_name when search_aliases=true).
    sort : str | None
        Sort order: "name" (alphabetical, default) or "mentions" (desc).
    limit : int
        Maximum results per page (1-200, default 50).
    offset : int
        Pagination offset.
    status : str | None
        Filter by entity status. When omitted, only "active" entities are
        returned (preserves backwards-compatible behaviour for callers that
        do not pass the parameter).
    search_aliases : bool
        When True, also match ``entity_aliases.alias_name`` (case- and
        accent-insensitive, via a non-correlated sub-select) in addition to
        ``canonical_name``. Excluded alias types (see exclude_alias_types) are
        filtered out before the match is attempted. Only active entities are
        surfaced through the alias path.
    exclude_alias_types : str | None
        Comma-separated list of alias_type values to exclude when
        search_aliases=True. The legacy ``asr_error`` value is still accepted but is
        now a no-op (ASR-error strings are no longer stored as aliases), so saved
        URLs and existing callers that pass it keep working unchanged.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Paginated list of entity objects with pagination metadata.
    """
    # Determine the effective status filter.
    # Default to "active" to preserve backwards-compatible behaviour.
    effective_status = status if status is not None else "active"

    # Parse the comma-separated alias-type exclusion list (request concern).
    excluded_types = (
        [t.strip() for t in exclude_alias_types.split(",") if t.strip()]
        if exclude_alias_types
        else None
    )

    entities, total = await entity_repo.list_filtered(
        session,
        status=effective_status,
        entity_type=type,
        has_mentions=has_mentions,
        search=search,
        search_aliases=search_aliases,
        exclude_alias_types=excluded_types,
        sort=sort,
        skip=offset,
        limit=limit,
    )

    # video_count is the combined association count (mentions ∪ tag ∪ manual),
    # computed once for the whole page by the shared resolver so the list and the
    # detail endpoint can never report different numbers for the same entity
    # (Feature 066, FR-001/FR-002). Previously this read the denormalised
    # mention-only column, which showed 0 for a tag-only entity that the detail
    # reported in full. Batched — one set of queries for the page, not per row.
    counts = await mention_repo.get_association_counts(
        session, [e.id for e in entities]
    )

    data = [
        {
            "entity_id": str(e.id),
            "canonical_name": e.canonical_name,
            "entity_type": e.entity_type,
            "description": e.description,
            # When the entity has no hand-set description, surface the Wikidata reference-block
            # description so the list matches what the detail page shows (badged "from Wikidata").
            "fallback_description": (
                _wikidata_description_fallback(e.properties)
                if not e.description
                else None
            ),
            "status": e.status,
            "mention_count": e.mention_count or 0,
            "video_count": counts[e.id].total,
            "by_source": counts[e.id].by_source.model_dump(),
        }
        for e in entities
    ]

    return {
        "data": data,
        "pagination": {
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": offset + limit < total,
        },
    }


@router.get(
    "/entities/search",
    status_code=200,
    summary="Search entities for autocomplete",
)
async def search_entities(
    q: str = Query(..., min_length=2, description="Search query (min 2 chars)"),
    video_id: str | None = Query(
        default=None, description="Video ID for is_linked check"
    ),
    limit: int = Query(default=10, ge=1, le=20, description="Max results"),
    session: AsyncSession = Depends(get_db),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """Search named entities by name or alias for autocomplete.

    Performs ILIKE prefix search on canonical_name and alias_name,
    deduplicates by entity_id, and optionally checks whether each
    entity is already linked to a given video.

    Parameters
    ----------
    q : str
        Search query (minimum 2 characters).
    video_id : str | None
        Optional video ID; when provided, each result includes
        ``is_linked`` and ``link_sources`` fields.
    limit : int
        Maximum number of results (1-20, default 10).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        List of entity search results wrapped in a ``data`` envelope.
    """
    results = await mention_repo.search_entities(
        session, query=q, video_id=video_id, limit=limit
    )
    return {"data": [EntitySearchResult(**r) for r in results]}


@router.get(
    "/videos/{video_id}/entities",
    response_model=VideoEntitiesResponse,
    status_code=200,
    summary="Get entity summary for a video",
)
async def get_video_entities(
    video_id: str = Path(..., description="YouTube video ID"),
    language_code: str | None = Query(
        default=None, description="BCP-47 language code filter"
    ),
    session: AsyncSession = Depends(get_db),
    video_repo: VideoRepository = Depends(get_video_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> VideoEntitiesResponse:
    """Get all named entities mentioned in a video with mention counts.

    Returns entities sorted by mention_count descending. Each entity
    includes the total number of distinct segments where it is mentioned
    and the timestamp of its first mention.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    language_code : str | None
        Optional BCP-47 language code to filter mentions by language.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    VideoEntitiesResponse
        List of entity summaries for the video.

    Raises
    ------
    NotFoundError
        If the video does not exist in the database (404).
    """
    # Check video existence
    if not await video_repo.exists_by_video_id(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    # Fetch entity associations from the shared resolver — entities linked
    # through ANY source (tag-only and manual included), matching the entity
    # detail's membership by construction (US2 / FR-005 / FR-006).
    summaries = await mention_repo.get_video_entity_associations(
        session, video_id=video_id, language_code=language_code
    )

    # Map dicts to response models
    data = [VideoEntitySummary(**s) for s in summaries]

    return VideoEntitiesResponse(data=data)


@router.get(
    "/entities/check-duplicate",
    response_model=DuplicateCheckResponse,
    status_code=200,
    summary="Check for duplicate entity by normalized name and type",
)
async def check_duplicate_entity(
    request: Request,
    name: str = Query(..., description="Entity name to check"),
    type: str = Query(
        ..., description="Entity type (person, organization, place, etc.)"
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> DuplicateCheckResponse | JSONResponse:
    """Check whether an entity with the same normalized name and type already exists.

    Normalizes the provided name using ``TagNormalizationService`` and queries
    the ``named_entities`` table for an active entity with the same normalized
    canonical name and entity type.

    Rate-limited to 50 requests per minute per client IP.

    Parameters
    ----------
    request : Request
        FastAPI request object (used for rate limiting).
    name : str
        Entity name to check for duplicates.
    type : str
        Entity type to filter by (person, organization, place, etc.).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    DuplicateCheckResponse
        Contains ``is_duplicate`` flag and optional ``existing_entity`` details.
    JSONResponse (429)
        If rate limit is exceeded.
    """
    # Rate limiting
    client_id = get_client_id(request)
    is_allowed, retry_after = check_rate_limit(
        client_id, _duplicate_check_counts, RATE_LIMIT_DUPLICATE_CHECK
    )
    if not is_allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": "Rate limit exceeded. Maximum 50 duplicate-check requests per minute.",
                "retry_after": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )

    # Normalize the input name
    normalized_name = _normalizer.normalize(name)
    if not normalized_name:
        return DuplicateCheckResponse(is_duplicate=False, existing_entity=None)

    # Query for an active entity with the same normalized name and type
    entity = await entity_repo.find_active_by_normalized_and_type(
        session, normalized_name, type
    )

    if entity is not None:
        return DuplicateCheckResponse(
            is_duplicate=True,
            existing_entity=ExistingEntityInfo(
                entity_id=str(entity.id),
                canonical_name=entity.canonical_name,
                entity_type=entity.entity_type,
                description=entity.description,
            ),
        )

    return DuplicateCheckResponse(is_duplicate=False, existing_entity=None)


@router.get(
    "/entities/wikidata-candidates",
    status_code=200,
    summary="Search Wikidata for entity-creation grounding candidates",
)
async def wikidata_candidates(
    name: str = Query(..., min_length=1, description="Name to search Wikidata for"),
    entity_type: str | None = Query(
        None,
        description=(
            "Entity type being assigned, for the type cross-check (corroboration badge). "
            "Optional (Feature 098): omit when grounding before a type is chosen — the "
            "suggested_entity_type is still returned, only the corroboration is then neutral."
        ),
    ),
    limit: int = Query(
        7, ge=1, le=20, description="Max candidates per page (default 7)"
    ),
    offset: int = Query(
        0,
        ge=0,
        le=200,
        description="Page offset into the ranked results (for 'Show more')",
    ),
) -> dict[str, Any]:
    """Return a ranked Wikidata shortlist for the create-time approval modal (US3).

    Registered BEFORE ``/entities/{entity_id}`` so the static path is not captured as an id.

    ``offset`` pages deeper into the same ranked results so a match for a common name that ranks
    below the first page is reachable (the modal's "Show more"). A page shorter than ``limit``
    means there are no further results.

    Degrades gracefully (Constitution VIII, FR-012/015): a reachable knowledge base with no
    match returns ``candidates: []`` with ``unavailable: false`` (a benign "no match"); a
    timeout / transport failure returns ``candidates: []`` with ``unavailable: true`` (a soft
    failure) — never a 5xx that would block the modal. The two states are distinct so the
    frontend can message them differently.
    """
    client = WikidataClient()
    try:
        candidates = await client.search_candidates(
            name, entity_type, limit=limit, offset=offset
        )
        unavailable = False
    except WikidataUnavailable:
        candidates = []
        unavailable = True

    return {
        "data": {
            "candidates": [c.model_dump() for c in candidates],
            "unavailable": unavailable,
        }
    }


@router.get(
    "/entities/wikidata-candidates/{qid}",
    status_code=200,
    summary="Resolve one Wikidata QID directly to a grounding candidate",
)
async def wikidata_candidate_by_qid(
    qid: str = Path(..., min_length=2, description="Wikidata QID, e.g. Q42"),
    entity_type: str | None = Query(
        None,
        description=(
            "Entity type being assigned, for the type cross-check (corroboration badge). "
            "Optional (Feature 098): omit when grounding before a type is chosen — the "
            "suggested_entity_type is still returned, only the corroboration is then neutral."
        ),
    ),
) -> dict[str, Any]:
    """Resolve a pasted Wikidata QID to a single candidate (the modal's paste-a-QID fallback).

    A sub-resource of the candidate list (``/entities/wikidata-candidates/{qid}``): for a common
    name whose wanted match ranks below the paged results, the user pastes the QID (e.g. ``Q42``)
    and grounds to it in one step. The three-segment path cannot be captured by
    ``/entities/{entity_id}`` (two segments) nor by any ``/entities/{entity_id}/<literal>`` route.

    Degrades like the search endpoint: a malformed or unknown QID returns ``candidate: null`` with
    ``unavailable: false`` (a benign "no such item"); a transport/rate-limit failure returns
    ``candidate: null`` with ``unavailable: true``. Never a 5xx.
    """
    client = WikidataClient()
    try:
        candidate = await client.resolve_candidate(qid, entity_type)
        unavailable = False
    except WikidataUnavailable:
        candidate = None
        unavailable = True

    return {
        "data": {
            "candidate": candidate.model_dump() if candidate else None,
            "unavailable": unavailable,
        }
    }


def _identifier_url(source: str, identifier: str) -> str:
    """Build a public knowledge-base link for an identifier (Feature 067, FR-010).

    Known sources: ``wikidata``, ``dbpedia``, and ``wikipedia`` (the last derived in
    :func:`_build_enrichment`). An unknown source falls through to the raw value.
    """
    if source == "wikidata":
        return f"https://www.wikidata.org/wiki/{identifier}"
    if source == "dbpedia":
        return (
            identifier
            if identifier.startswith("http")
            else f"http://dbpedia.org/resource/{identifier}"
        )
    if source == "wikipedia":
        return f"https://en.wikipedia.org/wiki/{identifier}"
    return identifier


def _build_enrichment(
    external_ids: dict[str, Any] | None, properties: dict[str, Any] | None
) -> EntityEnrichment:
    """Assemble the viewer-facing enrichment block from the stored columns (US2).

    Tolerates BOTH shapes of ``external_ids`` — the legacy bare string (e.g.
    ``{"wikidata": "Q42"}``) and the Feature-067 structured object (``{"wikidata":
    {"id": "Q42", "verified": true, "status": "confirmed"}}``) — so the coordinated shape
    change does not break the detail page during the transition (ST-003). A recorded negative
    (``id`` is null / ``status`` absent) yields no viewer-facing link, and the backend-only
    ``status`` / ``link_provenance`` are never surfaced (FR-010, US2 clarification).

    Non-dict inputs (e.g. a missing column or a test double) coerce to empty rather than
    crashing the endpoint — the block simply renders "not grounded".
    """
    if not isinstance(external_ids, dict):
        external_ids = {}
    if not isinstance(properties, dict):
        properties = {}
    identifiers: list[EntityIdentifierView] = []
    for source, value in external_ids.items():
        if isinstance(value, str):
            ident_id: str | None = value
            verified = False
        elif isinstance(value, dict):
            raw_id = value.get("id")
            ident_id = raw_id if isinstance(raw_id, str) else None
            verified = bool(value.get("verified", False))
        else:
            continue
        if not ident_id:
            continue  # absent/negative — not a link
        identifiers.append(
            EntityIdentifierView(
                source=source,
                id=ident_id,
                url=_identifier_url(source, ident_id),
                verified=verified,
            )
        )

    # Offer a Wikipedia article link alongside the Wikidata/DBpedia chips. A DBpedia
    # resource IRI already encodes the enwiki article title, so we derive the link with
    # no extra lookup — reusing `title_from_dbpedia_iri` (the tested inverse of the
    # resolver's `_resource_iri`, which URL-unquotes so the id reads cleanly). Derived
    # only when the pipeline has not already stored a canonical `wikipedia` identifier
    # (that value then wins), and only from a DBpedia id — a bare QID cannot yield a
    # title without a fetch. The English host is assumed because the resolver stores
    # only `http://dbpedia.org/resource/` IRIs. `verified` stays False: the link is
    # string-derived, so no human confirmed it (the badge means human-confirmed, FR-014).
    if not any(view.source == "wikipedia" for view in identifiers):
        dbpedia = next((view for view in identifiers if view.source == "dbpedia"), None)
        if dbpedia is not None:
            wiki_title = title_from_dbpedia_iri(dbpedia.id)
            if wiki_title:
                identifiers.append(
                    EntityIdentifierView(
                        source="wikipedia",
                        id=wiki_title,
                        url=_identifier_url("wikipedia", wiki_title),
                        verified=False,
                    )
                )

    props = properties or {}
    grounded = bool(props) or bool(identifiers)
    return EntityEnrichment(
        grounded=grounded, properties=props, identifiers=identifiers
    )


_QID_RE = re.compile(r"^Q[1-9]\d*$")


@router.get(
    "/entities/wikidata-map",
    status_code=200,
    summary="Resolve Wikidata QIDs to local entities",
)
async def wikidata_entity_map(
    qids: str = Query(
        ..., description="Pipe-separated Wikidata QIDs, e.g. Q42|Q123 (max 100)"
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> dict[str, Any]:
    """Map Wikidata QIDs to entities in the local library (Feature 079).

    Powers relation links on the entity detail page: a relation whose value-QID matches a local
    entity links to that entity, otherwise the frontend links out to Wikidata. Registered BEFORE
    ``/entities/{entity_id}`` so this static path is not captured as an entity id. Malformed items
    are ignored (never a 422); only matched QIDs appear in ``data``.
    """
    wanted = [
        q for q in (part.strip() for part in qids.split("|")) if _QID_RE.match(q)
    ][:100]
    resolved = await entity_repo.get_by_wikidata_qids(session, wanted) if wanted else {}
    return {
        "data": {
            qid: {"entity_id": str(entity_id), "canonical_name": name}
            for qid, (entity_id, name) in resolved.items()
        }
    }


@router.get(
    "/entities/{entity_id}",
    status_code=200,
    summary="Get entity detail",
)
async def get_entity_detail(
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
    # Declared after the injected deps so the existing internal callers
    # (update_entity / reground_entity / undo_entity_operation) that invoke this
    # endpoint positionally as (entity_id, session, ...) are unaffected; FastAPI
    # resolves query params by name, not position. They omit it → default False.
    include_unavailable: bool = Query(
        False,
        description=(
            "Include unavailable videos in the association count and per-source "
            "breakdown, mirroring the /videos list parameter. Default (False) "
            "counts available videos only, so the count equals the default video "
            "list total for this entity (#252/FR-004)."
        ),
    ),
) -> dict[str, Any]:
    """Get detail for a single named entity.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Entity detail wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist in the database (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get_with_aliases(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # entity.aliases holds only genuine names now — ASR-error strings live in the
    # dedicated entity_asr_errors store (Feature 110), never in entity_aliases — so
    # no display-time exclusion is needed.
    genuine_aliases = [
        EntityAliasSummary(
            id=a.id,
            alias_name=a.alias_name,
            alias_type=a.alias_type,
            occurrence_count=a.occurrence_count,
            case_sensitive=a.case_sensitive,
        )
        for a in entity.aliases
    ]
    # Sort by occurrence count descending, then alphabetically for stability
    genuine_aliases.sort(key=lambda a: (-a.occurrence_count, a.alias_name))

    # Combined association count + per-source breakdown from the shared resolver,
    # the same call the list endpoint makes, so the two agree by construction
    # (Feature 066, FR-001/FR-002/FR-004). Supersedes the single-purpose
    # get_combined_video_count.
    association = (
        await mention_repo.get_association_counts(
            session, [parsed_entity_id], include_unavailable=include_unavailable
        )
    )[parsed_entity_id]

    return {
        "data": {
            "entity_id": str(entity.id),
            "canonical_name": entity.canonical_name,
            "entity_type": entity.entity_type,
            "description": entity.description,
            # Same shared derivation as the list endpoint, so both views show the identical
            # Wikidata fallback (badged "from Wikidata") when there is no hand-set description —
            # one source of truth instead of the detail page re-deriving it in the frontend.
            "fallback_description": (
                _wikidata_description_fallback(entity.properties)
                if not entity.description
                else None
            ),
            "status": entity.status,
            "mention_count": entity.mention_count or 0,
            "video_count": association.total,
            "by_source": association.by_source.model_dump(),
            "aliases": [a.model_dump() for a in genuine_aliases],
            "exclusion_patterns": list(entity.exclusion_patterns or []),
            "enrichment": _build_enrichment(
                entity.external_ids, entity.properties
            ).model_dump(),
            # Feature 092 (FR-012): resolved image state so the UI can present the
            # manual/automated choice and bust its cached portrait. Additive — no
            # existing field changes.
            "image": _build_image_state(entity).model_dump(),
        }
    }


@router.get(
    "/entities/{entity_id}/co-occurring",
    response_model=CooccurringEntitiesResponse,
    status_code=200,
    summary="Entities that share videos with this entity",
)
async def get_cooccurring_entities(
    entity_id: str = Path(..., description="Named entity UUID"),
    limit: int = Query(
        default=12,
        ge=1,
        le=MAX_COOCCURRING_LIMIT,
        description=(
            "Maximum partners to return. Bounded rather than unbounded: a "
            "handful of entities co-occur with hundreds of others, and an "
            "unbounded list would be unusable and slow (FR-023a)."
        ),
    ),
    min_evidence: EvidenceScope = Query(
        EvidenceScope.ANY,
        description=(
            "Which mentions count as co-occurrence. Must match the scope of "
            "the surrounding view, or the count shown and the intersection it "
            "opens will disagree (FR-024a)."
        ),
    ),
    include_unavailable: bool = Query(
        False,
        description=(
            "Include unavailable videos when counting shared videos, mirroring "
            "the /videos list parameter. Default (False) counts available videos "
            "only, so the shared count equals the intersection total the panel "
            "links to (FR-024b/FR-011)."
        ),
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> CooccurringEntitiesResponse:
    """Get the entities most often appearing alongside this one.

    Powers the "appears with" panel on the entity detail page. Each partner's
    ``shared_video_count`` equals the total the videos list reports when
    filtered to that pair under the same evidence scope (FR-024b).

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    limit : int
        Maximum partners returned, bounded by ``MAX_COOCCURRING_LIMIT``
        (default 12).
    min_evidence : EvidenceScope
        Evidence scope to compute co-occurrence under.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    CooccurringEntitiesResponse
        Partners ordered by shared-video count descending, tiebroken by id.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # MAX_COOCCURRING_LIMIT bounds the result SIZE, not the query cost: the
    # scan is over the entity's whole co-occurrence set before the limit
    # applies. Measured at 923 ms on the most connected entity.
    partners = await run_with_timeout(
        mention_repo.get_cooccurring_entities(
            session,
            entity_id=parsed_entity_id,
            limit=limit,
            evidence_scope=min_evidence,
            include_unavailable=include_unavailable,
        ),
        operation="co-occurring entities",
        session=session,
    )

    # An entity with no co-occurrences returns an empty list, not an error
    # (FR-024): "nothing appears alongside this" is an answer, not a failure.
    return CooccurringEntitiesResponse(
        data=[CooccurringEntity(**partner) for partner in partners]
    )


# Feature 085: a shared category whose Wikipedia-wide size exceeds this is a library-generic
# mega-hub and is suppressed; specific categories are always surfaced (rank by specificity, do not
# filter them). Adjustable via the query param; this is the default ceiling.
DEFAULT_MAX_CATEGORY_SIZE = 20_000
MAX_SHARED_CATEGORY_LIMIT = 50

# Feature 089: the distinctive-categories surface paginates like its shared-category sibling.
# Prod distribution is median 6 / p99 42 (so the default page of 50 shows everything for ~99%
# of entities in one load), but the tail reaches ~218, so a hard ceiling bounds the rare case
# instead of dumping an unbounded list — mirroring the defensive caps the sibling surfaces adopt.
DEFAULT_DISTINCTIVE_CATEGORY_LIMIT = 50
MAX_DISTINCTIVE_CATEGORY_LIMIT = 200

# Feature 090: the "All categories" tab paginates like the distinctive/shared surfaces —
# default page of 50 covers virtually every entity in one load, hard ceiling 200 bounds the
# rare heavily-categorized entity instead of dumping an unbounded list.
DEFAULT_ENTITY_CATEGORIES_LIMIT = 50
MAX_ENTITY_CATEGORIES_LIMIT = 200


@router.get(
    "/entities/{entity_id}/shared-categories",
    response_model=SharedCategoryNeighboursResponse,
    status_code=200,
    summary="Entities that share a Wikipedia category with this entity",
)
async def get_shared_category_neighbours(
    entity_id: str = Path(..., description="Named entity UUID"),
    limit: int = Query(
        default=12,
        ge=1,
        le=MAX_SHARED_CATEGORY_LIMIT,
        description=(
            "Maximum neighbours to return. Bounded: a popular entity shares "
            "categories with hundreds of others, so an unbounded list would be "
            "slow and unusable (FR-008)."
        ),
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Pagination offset for incremental 'show more' loading (FR-008).",
    ),
    max_category_size: int = Query(
        default=DEFAULT_MAX_CATEGORY_SIZE,
        ge=1,
        description=(
            "Suppress a shared category whose Wikipedia-wide size exceeds this "
            "(mega-hub suppression, FR-004); unknown-size categories are kept."
        ),
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    category_repo: EntityCategoryRepository = Depends(get_entity_category_repository),
) -> SharedCategoryNeighboursResponse:
    """Neighbours that share a Wikipedia category with this entity (Feature 085).

    Powers the "shares categories with" panel on the entity detail page. This is a **topical
    grouping**, not an asserted relationship — the signal was measured only among co-occurring
    pairs. One row per neighbour, ranked by shared-category count then specificity; a neighbour
    whose only shared categories are mega-hubs is suppressed; only active neighbours; the entity
    never appears in its own list.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    limit, offset : int
        Pagination, bounded by ``MAX_SHARED_CATEGORY_LIMIT``.
    max_category_size : int
        Mega-hub suppression ceiling (FR-004).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    SharedCategoryNeighboursResponse
        Neighbours ordered by shared-category count descending, tiebroken by specificity.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    neighbours = await run_with_timeout(
        category_repo.shared_category_neighbours(
            session,
            parsed_entity_id,
            limit=limit,
            offset=offset,
            max_category_size=max_category_size,
        ),
        operation="shared-category neighbours",
        session=session,
    )

    # No qualifying neighbours is an answer, not an error: empty data, status 200.
    return SharedCategoryNeighboursResponse(
        data=[
            SharedCategoryNeighbour(
                entity_id=n.entity_id,
                entity_type=n.entity_type,
                canonical_name=n.canonical_name,
                shared_categories=[
                    SharedCategoryRef(id=c.id, name=c.name) for c in n.shared_categories
                ],
                shared_category_count=n.shared_category_count,
            )
            for n in neighbours
        ]
    )


@router.get(
    "/entities/{entity_id}/distinctive-categories",
    response_model=DistinctiveCategoriesResponse,
    status_code=200,
    summary="Categories this entity is the sole active member of",
)
async def get_distinctive_categories(
    entity_id: str = Path(..., description="Named entity UUID"),
    limit: int = Query(
        default=DEFAULT_DISTINCTIVE_CATEGORY_LIMIT,
        ge=1,
        le=MAX_DISTINCTIVE_CATEGORY_LIMIT,
        description=(
            "Maximum distinctive categories to return. Bounded: most entities have a "
            "handful, but the tail is real, so the surface paginates rather than "
            "dumping an unbounded list (mirrors /shared-categories)."
        ),
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Pagination offset for incremental 'show more' loading.",
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    category_repo: EntityCategoryRepository = Depends(get_entity_category_repository),
) -> DistinctiveCategoriesResponse:
    """Categories whose sole active member is this entity (Feature 089).

    Powers the "Distinctive — only this entity" sub-section of the entity page's
    Categories group — the categories that set this entity apart (it is the ONLY
    active member), the complement of the shared-categories surface (Feature 085).
    Read-only; paginated like its sibling (most entities have a handful, but the
    tail reaches the low hundreds, so the response is bounded).

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    limit, offset : int
        Pagination, bounded by ``MAX_DISTINCTIVE_CATEGORY_LIMIT``.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    DistinctiveCategoriesResponse
        Categories with exactly one active member (this entity), ordered by name.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    categories = await run_with_timeout(
        category_repo.distinctive_categories(
            session, parsed_entity_id, limit=limit, offset=offset
        ),
        operation="distinctive categories",
        session=session,
    )

    # No distinctive categories is an answer, not an error: empty data, status 200.
    return DistinctiveCategoriesResponse(
        data=[DistinctiveCategory(id=c.id, name=c.name) for c in categories]
    )


@router.get(
    "/entities/{entity_id}/categories",
    response_model=EntityCategoriesResponse,
    status_code=200,
    summary="All Wikipedia categories this entity belongs to, with member counts",
)
async def get_entity_categories(
    entity_id: str = Path(..., description="Named entity UUID"),
    limit: int = Query(
        default=DEFAULT_ENTITY_CATEGORIES_LIMIT,
        ge=1,
        le=MAX_ENTITY_CATEGORIES_LIMIT,
        description=(
            "Maximum categories to return. Bounded: most entities have a handful, but "
            "the tail is real, so the surface paginates rather than dumping an unbounded "
            "list (mirrors /distinctive-categories)."
        ),
    ),
    offset: int = Query(
        default=0,
        ge=0,
        description="Pagination offset for incremental 'show more' loading.",
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    category_repo: EntityCategoryRepository = Depends(get_entity_category_repository),
) -> EntityCategoriesResponse:
    """Every Wikipedia category this entity belongs to, with member counts (Feature 090).

    Powers the entity page's "All categories" tab — the complete, uncapped (but bounded)
    list of the entity's category memberships, the answer the capped "shares categories
    with" view structurally cannot give (a category whose co-members each share only it
    ranks past that view's cap and never appears). Each category carries its active member
    count (including the subject), so a sole-member category reads "1 member" — exactly the
    Distinctive case. Ordered most-specific-first (member count ascending). Read-only.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    limit, offset : int
        Pagination, bounded by ``MAX_ENTITY_CATEGORIES_LIMIT``.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    EntityCategoriesResponse
        The entity's categories with member counts, ordered by member count ascending.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    categories = await run_with_timeout(
        category_repo.categories_with_member_counts(
            session, parsed_entity_id, limit=limit, offset=offset
        ),
        operation="entity categories",
        session=session,
    )

    # No categories is an answer, not an error: empty data, status 200.
    return EntityCategoriesResponse(
        data=[
            EntityCategoryWithCount(id=c.id, name=c.name, member_count=c.member_count)
            for c in categories
        ]
    )


# Feature 087: a defensive per-group cap so a pathologically-referenced entity never dumps an
# unbounded list (FR-006). Real targets have a few dozen; this only bites a degenerate case.
MAX_REFERENCED_BY_PER_GROUP = 200


@router.get(
    "/entities/{entity_id}/referenced-by",
    response_model=ReferencedByResponse,
    status_code=200,
    summary="Active library entities whose relations point to this entity",
)
async def get_referenced_by(
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> ReferencedByResponse:
    """The reverse of an entity's stored relations (Feature 087).

    Lists the active library entities whose knowledge-base relations point TO this entity, grouped by
    relationship. Synonymous source fields are unioned into one group (so membership counts
    ``member_of`` AND ``part_of`` together — never an under-report), and each group is labelled with
    its specific relationship, attributed to Wikidata (never a generic "related to" — an inverted
    vague relation must read as a reported, sourced claim about a named individual, not our assertion).
    Read-only. An entity with no Wikidata identity (nothing can reference it by id) returns an empty
    list, as does an entity nothing references — both the clear empty state, never an error.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string form; a malformed value is a 404).

    Returns
    -------
    ReferencedByResponse
        One group per relationship that has at least one active referencing entity.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get_with_aliases(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    qid = wikidata_qid(entity.external_ids)
    if qid is None:
        return ReferencedByResponse(data=[])

    matches = await run_with_timeout(
        entity_repo.inbound_relations(session, qid, INBOUND_FIELDS),
        operation="referenced-by relations",
        session=session,
    )

    # Fold the raw per-entity field matches into display groups (the canonical grouping lives in
    # RELATION_GROUPS; the repository stayed grouping-agnostic). Matches are already name-ordered.
    data: list[ReferencedByGroup] = []
    for group in RELATION_GROUPS:
        group_fields = set(group.member_fields)
        members = [
            ReferencedByEntity(
                entity_id=m.entity_id,
                entity_type=m.entity_type,
                canonical_name=m.canonical_name,
                instance_of=m.instance_of,
            )
            for m in matches
            # Exclude the entity from its own "referenced by" (a self-referential relation or data
            # quirk would otherwise list it on its own page).
            if m.entity_id != parsed_entity_id
            and group_fields.intersection(m.matched_fields)
        ]
        if members:
            data.append(
                ReferencedByGroup(
                    key=group.key,
                    label=group.label,
                    attribution=group.attribution,
                    members=members[:MAX_REFERENCED_BY_PER_GROUP],
                    member_count=len(members),
                )
            )

    # Feature 105 (FR-024): fields with no curated RELATION_GROUP still surface, under a humanized
    # fallback label — so newly-captured edges (and educated_at) appear in the inverse view instead
    # of being silently dropped. One group per leftover field, name-ordered like the curated ones.
    leftover_fields = sorted(
        {f for m in matches for f in m.matched_fields} - CURATED_INBOUND_FIELDS
    )
    for field in leftover_fields:
        members = [
            ReferencedByEntity(
                entity_id=m.entity_id,
                entity_type=m.entity_type,
                canonical_name=m.canonical_name,
                instance_of=m.instance_of,
            )
            for m in matches
            if m.entity_id != parsed_entity_id and field in m.matched_fields
        ]
        if members:
            humanized = field.replace("_", " ")
            data.append(
                ReferencedByGroup(
                    key=f"inbound_{field}",
                    label=humanized.title(),
                    attribution=(
                        f"Listed by Wikidata as having a '{humanized}' relation to this entity"
                    ),
                    members=members[:MAX_REFERENCED_BY_PER_GROUP],
                    member_count=len(members),
                )
            )
    return ReferencedByResponse(data=data)


@router.get(
    "/entities/{entity_id}/channels",
    response_model=EntityChannelsResponse,
    status_code=200,
    summary="YouTube channels this entity operates (Wikidata-sourced)",
)
async def get_entity_channels(
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    channel_repo: ChannelRepository = Depends(get_channel_repository),
) -> EntityChannelsResponse:
    """The YouTube channels this entity operates (ownership promotion, read-path).

    Surfaces the imported ``youtube_channel_id`` identifier (Wikidata P2397) as a
    relation, read from ``named_entities.properties`` with no schema change (ADR-010
    promote-on-query). Each stored channel id is returned with its in-library status: a
    channel in the library carries its title and is linkable in-app; one not in the
    library is reported with ``in_library=False`` and no title (finding and ingesting
    such channels is channel *discovery*, a separate feature). An entity with no stored
    channel id — ungrounded, un-refreshed, or simply not a channel owner — returns an
    empty list, never an error; a missing entity is a 404.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string form; a malformed value is a 404).

    Returns
    -------
    EntityChannelsResponse
        One entry per stored channel id, in stored order, each flagged in-library or not.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    owned = await entity_repo.channels_operated_by(session, parsed_entity_id)
    titles = await channel_repo.titles_for_ids(session, [o.channel_id for o in owned])
    data = [
        EntityChannelLink(
            channel_id=o.channel_id,
            title=titles.get(o.channel_id),
            in_library=o.channel_id in titles,
            provenance=o.provenance,
        )
        for o in owned
    ]
    return EntityChannelsResponse(data=data)


@router.post(
    "/entities/{entity_id}/channels",
    status_code=201,
    response_model=EntityChannelLink,
    responses={
        **NOT_FOUND_RESPONSE,
        **CONFLICT_RESPONSE,
        **VALIDATION_ERROR_RESPONSE,
    },
    summary="Assert by hand that an entity operates a channel",
)
async def add_entity_channel(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: AddEntityChannelRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    channel_repo: ChannelRepository = Depends(get_channel_repository),
) -> EntityChannelLink:
    """Record a user-asserted "entity operates channel" link (Feature 109, entity side).

    The DECIDED-space complement to the imported Wikidata ``youtube_channel_id`` identifier:
    stored separately, never written into ``named_entities.properties`` and never pushed to
    Wikidata. ``channel_ref`` may be a raw ``UC…`` id or a ``youtube.com/channel/UC…`` URL
    (parsed and format-validated locally; ``@handle``/custom URLs are rejected). The channel
    need not be in the library — external and defunct channels are supported.

    Redundancy is refused, not duplicated (FR-011/FR-012): if the channel is already recorded
    for the entity via Wikidata, or already asserted, the add is a 409 with a clear reason.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (a malformed value is a 404).
    body : AddEntityChannelRequest
        ``channel_ref`` (raw id or /channel/ URL) and an optional ``note``.

    Returns
    -------
    EntityChannelLink
        The created link, ``provenance='manual'``, with in-library status resolved.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    APIValidationError
        If ``channel_ref`` is not a raw id or ``/channel/`` URL (422).
    ConflictError
        If the channel is already recorded via Wikidata or already asserted (409).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    try:
        channel_id = parse_channel_ref(body.channel_ref)
    except (ValueError, TypeError) as exc:
        raise APIValidationError(
            message="channel_ref must be a raw channel ID (UC…) or a "
            "youtube.com/channel/UC… URL",
            details={"channel_ref": body.channel_ref},
        ) from exc

    # Redundancy: the union read already distinguishes imported from manual (FR-011/FR-012).
    for link in await entity_repo.channels_operated_by(session, parsed_entity_id):
        if link.channel_id == channel_id:
            if link.provenance == "wikidata":
                raise ConflictError(
                    message="This channel is already recorded for the entity from "
                    "Wikidata; nothing to add.",
                    details={"entity_id": entity_id, "channel_id": channel_id},
                )
            raise ConflictError(
                message="This channel is already added for the entity.",
                details={"entity_id": entity_id, "channel_id": channel_id},
            )

    await ChannelOwnershipAssertionRepository().add(
        session,
        entity_id=parsed_entity_id,
        channel_id=channel_id,
        note=body.note,
    )
    await session.commit()

    titles = await channel_repo.titles_for_ids(session, [channel_id])
    return EntityChannelLink(
        channel_id=channel_id,
        title=titles.get(channel_id),
        in_library=channel_id in titles,
        provenance="manual",
    )


@router.delete(
    "/entities/{entity_id}/channels/{channel_id}",
    status_code=204,
    response_class=Response,
    responses={**NOT_FOUND_RESPONSE},
    summary="Remove a user-asserted channel from an entity",
)
async def remove_entity_channel(
    entity_id: str = Path(..., description="Named entity UUID"),
    channel_id: str = Path(..., description="YouTube channel ID"),
    session: AsyncSession = Depends(get_db),
) -> Response:
    """Remove a user-asserted ownership link (Feature 109, entity side).

    Manual links only — an imported Wikidata link has no row in the assertions store and is
    not removable here (it would return on the next reground); such a request is a 404, by
    design (FR-015). A malformed entity id is a 404.

    Raises
    ------
    NotFoundError
        If the entity id is malformed, or no manual assertion exists for (entity, channel).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc
    removed = await ChannelOwnershipAssertionRepository().delete(
        session, parsed_entity_id, channel_id
    )
    if not removed:
        raise NotFoundError(
            resource_type="ChannelOwnershipAssertion",
            identifier=f"{entity_id}/{channel_id}",
        )
    await session.commit()
    return Response(status_code=204)


# Provenance values the association filter accepts (FR-007) — the
# where-an-association-came-from axis. Detection method (rule_match, spacy_ner,
# ...) is deliberately NOT here: provenance and detection method are separate
# axes and detection method is not a user-facing filter dimension (FR-009).
_PROVENANCE_FILTER_VALUES = frozenset(
    {"manual", "transcript", "title", "description", "tag"}
)


def parse_provenance_filter(raw: list[str] | None) -> list[str] | None:
    """Normalise the multi-select provenance query param (Feature 066 US3).

    Accepts both the repeated (``?source=tag&source=title``) and the
    comma-separated (``?source=tag,title``) forms, so a single legacy
    ``?source=tag`` keeps working as "tag only" — the change is arity, not a
    break. Returns the deduplicated, sorted list of requested sources, or
    ``None`` when nothing is selected, which downstream reads as "all sources"
    (clarify A4).

    Parameters
    ----------
    raw : list[str] | None
        The raw ``source`` query values as parsed by FastAPI.

    Returns
    -------
    list[str] | None
        Sorted, deduplicated provenance values, or ``None`` for "all".

    Raises
    ------
    APIValidationError
        If any value is not a provenance source. Detection-method values are
        rejected here — provenance and detection method are separate axes
        (FR-009).
    """
    if not raw:
        return None
    values: list[str] = [
        token for item in raw for piece in item.split(",") if (token := piece.strip())
    ]
    if not values:
        return None
    invalid = sorted({v for v in values if v not in _PROVENANCE_FILTER_VALUES})
    if invalid:
        raise APIValidationError(
            message=(
                f"Invalid source value(s): {', '.join(invalid)}. "
                f"Must be one of: {', '.join(sorted(_PROVENANCE_FILTER_VALUES))}"
            ),
            details={"field": "source", "invalid_values": invalid},
        )
    return sorted(set(values))


@router.get(
    "/entities/{entity_id}/videos",
    response_model=EntityVideoResponse,
    status_code=200,
    summary="Get videos where an entity is mentioned",
)
async def get_entity_videos(
    entity_id: str = Path(..., description="Named entity UUID"),
    language_code: str | None = Query(
        default=None, description="BCP-47 language code filter"
    ),
    source: list[str] | None = Query(
        default=None,
        description=(
            "Filter videos by association provenance. Multi-select over "
            "{manual, transcript, title, description, tag}; repeatable "
            "(?source=tag&source=title) or comma-separated (?source=tag,title). "
            "Multiple values are unioned; a single value shows that source "
            "only; omitted returns all sources. Provenance only — not detection "
            "method."
        ),
    ),
    limit: int = Query(default=20, ge=1, le=100, description="Items per page"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
    include_unavailable: bool = Query(
        False,
        description=(
            "Include unavailable (e.g. deleted/recovered) videos. Default (False) "
            "lists available videos only, so the list and its total match the "
            "entity header count and the /videos list (#252/FR-011)."
        ),
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> EntityVideoResponse:
    """Get a paginated list of videos where a named entity is mentioned.

    Each video result includes the mention count and up to 5 mention
    previews showing segment ID, start time, and matched text.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    language_code : str | None
        Optional BCP-47 language code to filter mentions by language.
    source : list[str] | None
        Optional multi-select provenance filter over {manual, transcript,
        title, description, tag}; repeatable or comma-separated. Values are
        unioned; omitted returns all sources. Provenance, not detection method.
    limit : int
        Maximum number of results per page (1--100, default 20).
    offset : int
        Number of results to skip (default 0).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    EntityVideoResponse
        Paginated list of video results with mention previews.

    Raises
    ------
    NotFoundError
        If the entity does not exist in the database (404).
    """
    # Parse entity_id string to UUID
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    # Check entity existence
    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # Normalise the multi-select provenance filter (raises on invalid values,
    # including detection-method values, which are a separate axis — FR-009).
    source_filter = parse_provenance_filter(source)

    # Fetch paginated video list from repository
    # Merges mention-derived and tag-derived video sets, then filters by source
    # in Python after the query — cost scales with the entity's whole video
    # population, not with the requested page.
    results, total = await run_with_timeout(
        mention_repo.get_entity_video_list(
            session,
            entity_id=parsed_entity_id,
            language_code=language_code,
            source_filter=source_filter,
            limit=limit,
            offset=offset,
            include_unavailable=include_unavailable,
        ),
        operation="entity video list",
        session=session,
    )

    # Map dicts to response models
    data = [
        EntityVideoResult(
            video_id=r["video_id"],
            video_title=r["video_title"],
            channel_name=r["channel_name"],
            mention_count=r["mention_count"],
            mentions=[MentionPreview(**m) for m in r["mentions"]],
            sources=r["sources"],
            has_manual=r["has_manual"],
            first_mention_time=r["first_mention_time"],
            upload_date=r["upload_date"],
            description_context=r.get("description_context"),
        )
        for r in results
    ]

    return EntityVideoResponse(
        data=data,
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        ),
    )


@router.post(
    "/entities/{entity_id}/aliases",
    status_code=201,
    summary="Add an alias to a named entity",
)
async def create_entity_alias(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: CreateEntityAliasRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    alias_repo: EntityAliasRepository = Depends(get_entity_alias_repository),
) -> dict[str, Any]:
    """Create a new alias for a named entity.

    Normalizes the alias name, checks for duplicates, and persists the
    new alias. Returns the created alias in the standard response envelope.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    body : CreateEntityAliasRequest
        Request body with alias_name and optional alias_type.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Created alias wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    ConflictError
        If an alias with the same normalized name already exists on
        this entity (409).
    """
    # Parse entity_id
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    # Verify the entity exists
    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # Normalize alias name
    normalized_alias = _normalizer.normalize(body.alias_name)
    if normalized_alias is None:
        raise ConflictError(
            message="Alias name normalizes to an empty string",
            details={"alias_name": body.alias_name},
        )

    # Check for duplicate (same entity + same normalized name)
    existing_alias = await alias_repo.get_by_entity_and_normalized(
        session, parsed_entity_id, normalized_alias
    )
    if existing_alias is not None:
        raise ConflictError(
            message=(
                f"Already covered by the existing alias "
                f"'{existing_alias.alias_name}' — accents and case are ignored "
                f"when matching, so this variant is treated as the same."
            ),
            details={
                "entity_id": entity_id,
                "alias_name": body.alias_name,
                "existing_alias_name": existing_alias.alias_name,
                "normalized": normalized_alias,
            },
        )

    # Create alias
    alias_create = EntityAliasCreate(
        entity_id=parsed_entity_id,
        alias_name=body.alias_name,
        alias_name_normalized=normalized_alias,
        alias_type=EntityAliasType(body.alias_type),
        occurrence_count=0,
    )
    db_alias = await alias_repo.create(session, obj_in=alias_create)
    # Feature 117: a new alias is a new visible name for the entity's mentions.
    await EntityPairProximityRepository().invalidate_proximity_scopes(
        session, entity_id=parsed_entity_id, reason="alias"
    )
    await EntityMentionRepository().update_entity_counters(session, [parsed_entity_id])
    await EntityMentionRepository().update_alias_counters(session, [parsed_entity_id])
    await session.commit()
    await session.refresh(db_alias)

    return {
        "data": EntityAliasSummary(
            id=db_alias.id,
            alias_name=db_alias.alias_name,
            alias_type=db_alias.alias_type,
            occurrence_count=db_alias.occurrence_count,
            case_sensitive=db_alias.case_sensitive,
        ).model_dump()
    }


# ═══════════════════════════════════════════════════════════════════════════
# PATCH /entities/{entity_id}/aliases/{alias_id}
# ═══════════════════════════════════════════════════════════════════════════


@router.patch(
    "/entities/{entity_id}/aliases/{alias_id}",
    status_code=200,
    summary="Edit an alias's text, type, or matching behaviour",
)
async def update_entity_alias(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    alias_id: uuid.UUID = Path(..., description="Alias UUID"),
    body: UpdateEntityAliasRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    alias_repo: EntityAliasRepository = Depends(get_entity_alias_repository),
) -> dict[str, Any]:
    """Edit an alias's text, type, and/or case-sensitivity (#289).

    Any subset of the three fields may be updated. Renaming re-normalizes the
    alias and re-checks the entity's normalized-uniqueness, so a rename that
    collides with another of the entity's aliases is a 409.

    None of these edits retroactively alter existing mentions — mentions are
    keyed to the entity, not the alias, so an edit never orphans them, and
    matching-rule changes (text/case) take effect only when a scan next runs. A
    caller that wants the change reflected must follow with a full rescan; an
    incremental scan only adds, so it would never retract mentions the previous
    rule produced. A rename does change at once which existing mentions count toward
    the entity's stored mention and video counts, so those are recounted here.

    Parameters
    ----------
    entity_id : uuid.UUID
        Named entity that owns the alias.
    alias_id : uuid.UUID
        Alias to update.
    body : UpdateEntityAliasRequest
        New text, type, and/or matching behaviour (at least one field).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        The updated alias wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist, or the alias does not exist on it (404).
    ConflictError
        If a rename normalizes to empty, or collides with another of the
        entity's aliases (409).
    """
    if not await entity_repo.exists(session, entity_id):
        raise NotFoundError(resource_type="Entity", identifier=str(entity_id))

    alias = await alias_repo.get(session, alias_id)
    # The entity_id check is what makes the path meaningful: without it, an
    # alias could be updated through any entity's URL, and a 404 for a
    # mismatched pair would instead silently succeed.
    if alias is None or alias.entity_id != entity_id:
        raise NotFoundError(resource_type="Alias", identifier=str(alias_id))

    # Rename: re-normalize and re-check the entity's normalized-uniqueness so a
    # rename can't create a duplicate the create path forbids.
    if body.alias_name is not None:
        normalized = _normalizer.normalize(body.alias_name)
        if normalized is None:
            raise ConflictError(
                message="Alias name normalizes to an empty string",
                details={"alias_name": body.alias_name},
            )
        if normalized != alias.alias_name_normalized:
            clash = await alias_repo.get_by_entity_and_normalized(
                session, entity_id, normalized
            )
            if clash is not None and clash.id != alias_id:
                raise ConflictError(
                    message=(
                        f"Already covered by the existing alias "
                        f"'{clash.alias_name}' — accents and case are ignored "
                        f"when matching, so this variant is treated as the same."
                    ),
                    details={
                        "entity_id": str(entity_id),
                        "alias_name": body.alias_name,
                        "existing_alias_name": clash.alias_name,
                        "normalized": normalized,
                    },
                )
        alias.alias_name = body.alias_name
        alias.alias_name_normalized = normalized
        # Feature 117: a renamed alias changes the entity's visible names.
        await EntityPairProximityRepository().invalidate_proximity_scopes(
            session, entity_id=alias.entity_id, reason="alias"
        )
        # The rename is an unflushed attribute change; the recount must see it.
        await session.flush()
        await EntityMentionRepository().update_entity_counters(
            session, [alias.entity_id]
        )
        await EntityMentionRepository().update_alias_counters(
            session, [alias.entity_id]
        )

    if body.alias_type is not None:
        alias.alias_type = EntityAliasType(body.alias_type)

    if body.case_sensitive is not None:
        alias.case_sensitive = body.case_sensitive

    await session.commit()
    await session.refresh(alias)

    return {
        "data": EntityAliasSummary(
            id=alias.id,
            alias_name=alias.alias_name,
            alias_type=alias.alias_type,
            occurrence_count=alias.occurrence_count,
            case_sensitive=alias.case_sensitive,
        ).model_dump()
    }


@router.delete(
    "/entities/{entity_id}/aliases/{alias_id}",
    status_code=200,
    summary="Delete an alias from a named entity",
)
async def delete_entity_alias(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    alias_id: uuid.UUID = Path(..., description="Alias UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    alias_repo: EntityAliasRepository = Depends(get_entity_alias_repository),
    curation_service: EntityCurationService = Depends(get_entity_curation_service),
) -> dict[str, Any]:
    """Delete an alias and its auto-detected mentions — a reversible op (#298).

    Removing an alias also removes the entity's **auto-detected** (``rule_match``)
    mentions of it, preferring the recorded ``alias_id`` provenance link and
    falling back to the #289 case/accent fold for un-linked rows, so the
    associations don't linger with no rule behind them. Hand-made (``manual``)
    and correction-derived (``user_correction``) mentions are **preserved**;
    mentions of the entity's **canonical name** are also preserved (that name
    survives the alias deletion and still covers them, so deleting the canonical
    self-alias strips nothing). The entity's counters are recomputed. The
    deletion is recorded as a
    reversible ``alias_delete`` operation — the returned ``operation_id`` can be
    passed to ``POST /entities/operations/{operation_id}/undo`` to restore the
    alias and its removed mentions.

    Parameters
    ----------
    entity_id : uuid.UUID
        Named entity that owns the alias.
    alias_id : uuid.UUID
        Alias to delete.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        The deleted alias plus ``removed_mention_count`` and ``operation_id``,
        in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist, or the alias does not exist on it (404).
    """
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=str(entity_id))

    alias = await alias_repo.get(session, alias_id)
    # Ownership guard: the entity_id in the path must own the alias, or a
    # mismatched pair would delete through any entity's URL.
    if alias is None or alias.entity_id != entity_id:
        raise NotFoundError(resource_type="Alias", identifier=str(alias_id))

    summary = EntityAliasSummary(
        id=alias.id,
        alias_name=alias.alias_name,
        alias_type=alias.alias_type,
        occurrence_count=alias.occurrence_count,
        case_sensitive=alias.case_sensitive,
    ).model_dump()

    removed, operation_id = await curation_service.delete_alias(
        session, entity=entity, alias=alias, actor=ACTOR_USER_LOCAL
    )
    await session.commit()

    return {
        "data": {
            **summary,
            "removed_mention_count": removed,
            "operation_id": str(operation_id),
        }
    }


# ═══════════════════════════════════════════════════════════════════════════
# GET /entities/{entity_id}/phonetic-matches
# ═══════════════════════════════════════════════════════════════════════════


@router.get(
    "/entities/{entity_id}/phonetic-matches",
    response_model=ApiResponse[list[PhoneticMatchResponse]],
    status_code=200,
    summary="Find phonetic ASR variants for an entity",
)
async def get_phonetic_matches(
    entity_id: uuid.UUID,
    threshold: float = Query(default=0.5, ge=0.0, le=1.0),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
    video_repo: VideoRepository = Depends(get_video_repository),
) -> ApiResponse[list[PhoneticMatchResponse]]:
    """Find suspected phonetic ASR variants for a named entity.

    Uses ``PhoneticMatcher`` to scan transcript segments from videos
    associated with the entity and scores N-grams against the entity
    name and aliases.

    Parameters
    ----------
    entity_id : uuid.UUID
        Named entity UUID.
    threshold : float
        Minimum confidence score to include a match (0.0-1.0, default 0.5).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    ApiResponse[list[PhoneticMatchResponse]]
        List of phonetic matches with video title enrichment.

    Raises
    ------
    NotFoundError
        If the entity does not exist in the database (404).
    """
    # Verify entity exists
    if not await entity_repo.exists(session, entity_id):
        raise NotFoundError(resource_type="Entity", identifier=str(entity_id))

    # Run phonetic matcher
    matcher = PhoneticMatcher(entity_mention_repo=mention_repo)
    matches = await run_with_timeout(
        matcher.match_entity(
            entity_id=entity_id,
            session=session,
            threshold=threshold,
        ),
        operation="phonetic matches",
        session=session,
    )

    # Video title enrichment
    video_ids = list({m.video_id for m in matches})
    title_map = await video_repo.get_titles_by_ids(session, video_ids)

    results = [
        PhoneticMatchResponse(
            original_text=m.original_text,
            proposed_correction=m.proposed_correction,
            confidence=m.confidence,
            evidence_description=m.evidence_description,
            video_id=m.video_id,
            segment_id=m.segment_id,
            video_title=title_map.get(m.video_id),
        )
        for m in matches
    ]

    return ApiResponse[list[PhoneticMatchResponse]](data=results)


# ═══════════════════════════════════════════════════════════════════════════
# POST /entities/{entity_id}/exclusion-patterns
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities/{entity_id}/exclusion-patterns",
    status_code=201,
    summary="Add an exclusion pattern to a named entity",
)
async def add_exclusion_pattern(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: ExclusionPatternRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> dict[str, Any]:
    """Add an exclusion pattern to a named entity.

    Exclusion patterns are strings that, when found in a transcript segment,
    cause the entity mention scanner to skip that segment for this entity.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    body : ExclusionPatternRequest
        Request body with the pattern string.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Updated exclusion_patterns list wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404).
    ConflictError
        If the pattern already exists on this entity (409).
    """
    # Parse entity_id
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    # Look up entity (mutated below, so fetch the row, not just existence)
    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    trimmed = body.pattern.strip()
    if not trimmed:
        raise ConflictError(
            message="Pattern is empty after trimming whitespace",
            details={"pattern": body.pattern},
        )

    current_patterns: list[str] = list(entity.exclusion_patterns or [])

    # Check for duplicate
    if trimmed in current_patterns:
        raise ConflictError(
            message=f"Exclusion pattern '{trimmed}' already exists for this entity",
            details={
                "entity_id": entity_id,
                "pattern": trimmed,
            },
        )

    current_patterns.append(trimmed)
    entity.exclusion_patterns = current_patterns
    session.add(entity)
    await session.commit()
    await session.refresh(entity)

    return {
        "data": {
            "exclusion_patterns": list(entity.exclusion_patterns or []),
        }
    }


# ═══════════════════════════════════════════════════════════════════════════
# DELETE /entities/{entity_id}/exclusion-patterns
# ═══════════════════════════════════════════════════════════════════════════


@router.delete(
    "/entities/{entity_id}/exclusion-patterns",
    status_code=200,
    summary="Remove an exclusion pattern from a named entity",
)
async def remove_exclusion_pattern(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: ExclusionPatternRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> dict[str, Any]:
    """Remove an exclusion pattern from a named entity.

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    body : ExclusionPatternRequest
        Request body with the pattern string to remove.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Updated exclusion_patterns list wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        If the entity does not exist (404), or if the pattern is not
        found in the entity's exclusion_patterns list (404).
    """
    # Parse entity_id
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    # Look up entity (mutated below, so fetch the row, not just existence)
    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    trimmed = body.pattern.strip()
    current_patterns: list[str] = list(entity.exclusion_patterns or [])

    if trimmed not in current_patterns:
        raise NotFoundError(
            resource_type="ExclusionPattern",
            identifier=trimmed,
        )

    current_patterns.remove(trimmed)
    entity.exclusion_patterns = current_patterns
    session.add(entity)
    await session.commit()
    await session.refresh(entity)

    return {
        "data": {
            "exclusion_patterns": list(entity.exclusion_patterns or []),
        }
    }


# ═══════════════════════════════════════════════════════════════════════════
# POST /videos/{video_id}/entities/{entity_id}/manual
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/videos/{video_id}/entities/{entity_id}/manual",
    status_code=201,
    summary="Create manual entity-video association",
)
async def create_manual_association(
    video_id: str = Path(..., description="YouTube video ID"),
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """Create a manual association between a named entity and a video.

    Validates that both the video and entity exist, the entity is not
    deprecated, and no duplicate manual association exists.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    entity_id : str
        Named entity UUID (string representation).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Created mention wrapped in a ``data`` envelope with
        ManualAssociationResponse fields.

    Raises
    ------
    NotFoundError
        If the video or entity does not exist (404), or if entity_id
        is not a valid UUID.
    APIValidationError
        If the entity is deprecated (422).
    ConflictError
        If a manual association already exists (409).
    """
    # Parse entity_id to UUID
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    mention = await mention_repo.create_manual_association(
        session, video_id=video_id, entity_id=parsed_entity_id
    )
    await session.commit()
    await session.refresh(mention)

    return {
        "data": ManualAssociationResponse(
            id=str(mention.id),
            entity_id=str(mention.entity_id),
            video_id=mention.video_id,
            detection_method=mention.detection_method,
            mention_text=mention.mention_text,
            created_at=mention.created_at.isoformat(),
        ).model_dump()
    }


# ═══════════════════════════════════════════════════════════════════════════
# DELETE /videos/{video_id}/entities/{entity_id}/manual
# ═══════════════════════════════════════════════════════════════════════════


@router.delete(
    "/videos/{video_id}/entities/{entity_id}/manual",
    status_code=204,
    response_class=Response,
    summary="Remove manual entity-video association",
)
async def delete_manual_association(
    video_id: str = Path(..., description="YouTube video ID"),
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> Response:
    """Remove a manual association between a named entity and a video.

    Deletes the ``entity_mentions`` row with ``detection_method='manual'``
    for the given video and entity, and updates entity counters.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    entity_id : str
        Named entity UUID (string representation).
    session : AsyncSession
        Database session (injected).

    Raises
    ------
    NotFoundError
        If no manual association exists for this entity+video (404),
        or if entity_id is not a valid UUID.
    """
    # Parse entity_id to UUID
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    await mention_repo.delete_manual_association(
        session, video_id=video_id, entity_id=parsed_entity_id
    )
    await session.commit()
    return Response(status_code=204)


# ═══════════════════════════════════════════════════════════════════════════
# Entity↔video exclusions (manual association unlink, Feature 091)
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities/{entity_id}/excluded-videos",
    status_code=200,
    summary="Exclude (unlink) a video from an entity",
)
async def exclude_entity_video(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: EntityVideoExclusionCreate = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    video_repo: VideoRepository = Depends(get_video_repository),
    exclusion_repo: EntityVideoExclusionRepository = Depends(
        get_entity_video_exclusion_repository
    ),
    op_log_repo: EntityOperationLogRepository = Depends(
        get_entity_operation_log_repository
    ),
) -> dict[str, Any]:
    """Unlink a video from an entity by recording a per-(entity, video) exclusion (FR-001/002).

    The exclusion is subtracted everywhere the entity's associations are read, so
    the video drops from the list, the counts, and every other surface in lockstep
    (FR-003/004). Idempotent: re-excluding an already-excluded pair is a reported
    no-op (``already_excluded=True``), not an error (FR-006). Each new exclusion
    writes an ``association_exclude`` operation-log row with rollback data (FR-007).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    if not await video_repo.exists_by_video_id(session, body.video_id):
        raise NotFoundError(resource_type="Video", identifier=body.video_id)

    created = await exclusion_repo.add(
        session,
        entity_id=parsed_entity_id,
        video_id=body.video_id,
        excluded_by=ACTOR_USER_LOCAL,
        reason=body.reason,
    )
    if created:
        await op_log_repo.create(
            session,
            obj_in=EntityOperationLogCreate(
                entity_id=parsed_entity_id,
                operation_type="association_exclude",
                rollback_data=AssociationExclusionRollback(video_id=body.video_id),
                performed_by=ACTOR_USER_LOCAL,
            ),
        )
        # Feature 116 (T013): the proximity join subtracts F091 exclusions, and the
        # exclusion is keyed (entity, video) with NO language column, so a new
        # exclusion invalidates EVERY language of the video.
        await EntityPairProximityRepository().invalidate_proximity_scopes(
            session, video_id=body.video_id, reason="exclusion"
        )
    await session.commit()

    exclusion = await exclusion_repo.get(session, parsed_entity_id, body.video_id)
    if exclusion is None:  # pragma: no cover - just written/confirmed present
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    return {
        "data": EntityVideoExclusionCreateResponse(
            exclusion=exclusion,
            already_excluded=not created,
        ).model_dump(mode="json")
    }


@router.delete(
    "/entities/{entity_id}/excluded-videos/{video_id}",
    status_code=204,
    response_class=Response,
    summary="Restore (re-link) a video previously excluded from an entity",
)
async def restore_entity_video(
    entity_id: str = Path(..., description="Named entity UUID"),
    video_id: str = Path(..., description="YouTube video ID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    video_repo: VideoRepository = Depends(get_video_repository),
    exclusion_repo: EntityVideoExclusionRepository = Depends(
        get_entity_video_exclusion_repository
    ),
    op_log_repo: EntityOperationLogRepository = Depends(
        get_entity_operation_log_repository
    ),
) -> Response:
    """Undo an exclusion; the video reappears iff it still otherwise qualifies (FR-005).

    Idempotent: removing an absent exclusion still returns 204. Each actual removal
    writes an ``association_restore`` operation-log row (FR-007).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    if not await video_repo.exists_by_video_id(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    removed = await exclusion_repo.remove(session, parsed_entity_id, video_id)
    if removed:
        await op_log_repo.create(
            session,
            obj_in=EntityOperationLogCreate(
                entity_id=parsed_entity_id,
                operation_type="association_restore",
                rollback_data=AssociationExclusionRollback(video_id=video_id),
                performed_by=ACTOR_USER_LOCAL,
            ),
        )
        # Feature 116 (T013): removing the exclusion re-admits the (entity, video)
        # pair to the proximity join across every language of the video.
        await EntityPairProximityRepository().invalidate_proximity_scopes(
            session, video_id=video_id, reason="exclusion"
        )
    await session.commit()
    return Response(status_code=204)


@router.get(
    "/entities/{entity_id}/excluded-videos",
    status_code=200,
    summary="List videos hidden from (excluded from) an entity",
)
async def list_entity_excluded_videos(
    entity_id: str = Path(..., description="Named entity UUID"),
    limit: int = Query(default=50, ge=1, le=200, description="Items per page"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    exclusion_repo: EntityVideoExclusionRepository = Depends(
        get_entity_video_exclusion_repository
    ),
) -> EntityVideoExclusionListResponse:
    """The 'hidden from this entity' view: an entity's current exclusions, paginated (FR-009)."""
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if not await entity_repo.exists(session, parsed_entity_id):
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    data, total = await exclusion_repo.list_for_entity(
        session, parsed_entity_id, limit=limit, offset=offset
    )
    return EntityVideoExclusionListResponse(
        data=data,
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        ),
    )


# ═══════════════════════════════════════════════════════════════════════════
# POST /entities/{entity_id}/image — Upload a manual portrait (Feature 092, US1)
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities/{entity_id}/image",
    status_code=200,
    response_model=EntityImageState,
    summary="Upload (or replace) an entity's manual portrait",
)
async def upload_entity_image(
    entity_id: str = Path(..., description="Named entity UUID"),
    file: UploadFile = File(
        ..., description="Image file (JPEG / PNG / WebP, <= 10 MB)"
    ),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> EntityImageState:
    """Upload a manual portrait and make it the displayed image (FR-001/002/011).

    Validates the upload by its content signature (magic bytes), never the declared
    content-type or filename, and enforces a 10 MB cap while reading — a mislabeled or
    oversized file is rejected with ``422`` and nothing is stored. On success the bytes
    are written to the durable store, the three manual-image columns are set with
    ``image_source_preference = 'manual'``, and the cached Wikidata render is invalidated
    so the new portrait shows immediately. Mirrors the 091 exclusion route:
    existence-check-before-write (``404`` if the entity is missing).
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # Validate before storing anything: stream the upload in bounded slices and let
    # ``read_and_validate`` enforce the cap + signature authoritatively (FR-002).
    async def _chunks() -> list[bytes]:
        collected: list[bytes] = []
        size = 0
        while True:
            chunk = await file.read(_UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            collected.append(chunk)
            size += len(chunk)
            # Stop buffering past the cap; read_and_validate raises the real 422.
            if size > MAX_IMAGE_BYTES:
                break
        return collected

    try:
        data, ext = read_and_validate(await _chunks())
    except ImageValidationError as exc:
        raise APIValidationError(
            message=exc.message,
            details={"reason": exc.reason.value},
        ) from exc

    uploaded_at = datetime.now(UTC)
    # The file write is blocking (atomic temp-file → rename); keep it off the event loop.
    await asyncio.to_thread(
        _image_cache_service.save_manual_image, str(parsed_entity_id), ext, data
    )
    rows = await entity_repo.set_manual_image(
        session, parsed_entity_id, ext=ext, uploaded_at=uploaded_at
    )
    if rows == 0:
        # The entity was deleted between the existence check and this write (TOCTOU).
        # Roll back the no-op transaction, remove the orphaned file, and report 404 —
        # never return a false success for a row that was not updated.
        await session.rollback()
        _image_cache_service.delete_manual_image(str(parsed_entity_id))
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    await session.commit()
    _image_cache_service.invalidate_entity(str(parsed_entity_id))

    # Build the resulting state from the known post-write values: a core UPDATE does not
    # refresh the in-memory ORM row, and ``properties`` is untouched by an upload.
    return EntityImageState(
        has_manual=True,
        has_wikidata=_has_wikidata_image(entity.properties),
        source="manual",
        version=uploaded_at.isoformat(),
    )


# ═══════════════════════════════════════════════════════════════════════════
# PATCH /entities/{entity_id}/image/source — Switch the displayed source (US3)
# ═══════════════════════════════════════════════════════════════════════════


@router.patch(
    "/entities/{entity_id}/image/source",
    status_code=200,
    response_model=EntityImageState,
    summary="Switch which image source an entity's portrait displays",
)
async def set_entity_image_source(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: SetImageSourceRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> EntityImageState:
    """Switch which source the portrait displays, keeping the uploaded file (FR-007).

    Writes only ``image_source_preference`` — the uploaded file and the two manual
    columns are untouched, so a later switch back needs no re-upload. Requesting
    ``'manual'`` when the entity has no uploaded image is rejected with ``409`` and
    nothing changes. Mirrors the 091/US1 existence-check-before-write: ``404`` if the
    entity is missing. On success the cached Wikidata render is invalidated so the new
    precedence takes effect immediately, and the resolved state is returned.
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    try:
        rows = await entity_repo.set_image_source(
            session, parsed_entity_id, body.source
        )
    except ManualImageMissingError as exc:
        # 'manual' requested but no uploaded file exists: the preference is unchanged.
        await session.rollback()
        raise ConflictError(
            message="no uploaded image to switch to",
            details={"source": body.source},
        ) from exc
    if rows == 0:
        # The entity was deleted between the existence check and this write (TOCTOU),
        # reachable only for the 'wikidata' branch (the 'manual' branch raises above).
        await session.rollback()
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    await session.commit()
    _image_cache_service.invalidate_entity(str(parsed_entity_id))

    # Re-read the committed row so the returned state (and its ``version`` cache-buster)
    # reflects the new preference — a core UPDATE does not refresh the in-memory ORM row.
    refreshed = await entity_repo.get(session, parsed_entity_id)
    if refreshed is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    return _build_image_state(refreshed)


# ═══════════════════════════════════════════════════════════════════════════
# DELETE /entities/{entity_id}/image — Remove the manual portrait (US4)
# ═══════════════════════════════════════════════════════════════════════════


@router.delete(
    "/entities/{entity_id}/image",
    status_code=204,
    summary="Remove an entity's manual portrait and revert to the automated source",
)
async def delete_entity_image(
    entity_id: str = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> Response:
    """Remove the manual portrait and revert to the automated source (FR-008). Idempotent.

    Deletes the on-disk file, clears the two manual columns, resets
    ``image_source_preference`` to ``'wikidata'``, and invalidates the cached render so
    the portrait falls back to the automated image (or the placeholder). Succeeds with
    ``204`` whether or not a manual image existed — a second call is a no-op. Mirrors the
    091/US1 existence-check-before-write: ``404`` if the entity is missing.
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    entity = await entity_repo.get(session, parsed_entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)

    # Remove the durable file first (idempotent), then clear the columns. The file delete
    # is blocking, so keep it off the event loop. A missing file is a no-op (FR-014).
    await asyncio.to_thread(
        _image_cache_service.delete_manual_image, str(parsed_entity_id)
    )
    await entity_repo.clear_manual_image(session, parsed_entity_id)
    await session.commit()
    _image_cache_service.invalidate_entity(str(parsed_entity_id))
    return Response(status_code=204)


# ═══════════════════════════════════════════════════════════════════════════
# POST /entities/classify — Tag-Backed Entity Creation
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities/classify",
    status_code=201,
    summary="Classify a canonical tag as a named entity",
)
async def classify_tag(
    body: ClassifyTagRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    enrichment_service: EntityEnrichmentService = Depends(get_enrichment_service),
    tag_mgmt_service: TagManagementService = Depends(get_tag_management_service),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
) -> dict[str, Any]:
    """Classify an existing canonical tag to create or link a named entity.

    Delegates to ``TagManagementService.classify()`` which handles entity
    creation/linking and alias management. Maps service-layer ``ValueError``
    exceptions to appropriate HTTP status codes.

    Parameters
    ----------
    body : ClassifyTagRequest
        Request body with normalized_form and either entity_type (to create a
        new entity) or link_entity_id (to attach the tag to an existing one,
        inferring the type from it). Optional description and display_name
        apply to the creation case only.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Created/linked entity details with alias count and operation ID.

    Raises
    ------
    NotFoundError
        If the canonical tag is not found or inactive, or if link_entity_id
        names no entity (404).
    ConflictError
        If the tag is already classified as an entity, or link_entity_id
        names an entity that is not active (409).
    APIValidationError
        If the request is otherwise invalid (400).
    """
    # Resolve the link target first, when there is one. The service checks the
    # entity too, but reports both failures as ValueError("... not found") /
    # ("... not active"), and the mapping below would attribute either to the
    # CanonicalTag — a 404 naming the wrong resource. Resolving here also
    # supplies the entity_type when the caller omitted it.
    effective_entity_type = body.entity_type
    if body.link_entity_id is not None:
        target_entity = await entity_repo.get(session, body.link_entity_id)
        if target_entity is None:
            raise NotFoundError(
                resource_type="NamedEntity",
                identifier=str(body.link_entity_id),
            )
        if target_entity.status != "active":
            raise ConflictError(
                message=(
                    f"Entity '{target_entity.canonical_name}' is not active "
                    f"(status: {target_entity.status})."
                ),
                details={"entity_id": str(target_entity.id)},
            )
        if effective_entity_type is None:
            effective_entity_type = target_entity.entity_type
        elif effective_entity_type != target_entity.entity_type:
            # The service writes the caller's type onto the tag while pointing
            # it at this entity, leaving tag.entity_type contradicting the type
            # of the entity it links to. The target owns its own type; a
            # disagreement is a stale client, not an instruction.
            raise ConflictError(
                message=(
                    f"entity_type '{effective_entity_type}' does not match "
                    f"entity '{target_entity.canonical_name}', which is a "
                    f"'{target_entity.entity_type}'. Omit entity_type to use "
                    f"the entity's own type."
                ),
                details={
                    "requested_entity_type": effective_entity_type,
                    "entity_entity_type": target_entity.entity_type,
                    "entity_id": str(target_entity.id),
                },
            )

    try:
        entity_type_enum = EntityType(effective_entity_type)
    except ValueError as exc:
        raise BadRequestError(
            message=f"Invalid entity_type: {effective_entity_type}",
            details={"entity_type": effective_entity_type},
        ) from exc

    # Grounding (US3): a user-approved identifier is applied only when classify creates a NEW
    # entity from the tag (not when it links/matches an existing one). Same structured shape as
    # the standalone create path.
    grounding_external_ids: dict[str, Any] = {}
    if body.approved_identifier is not None:
        grounding_external_ids[body.approved_identifier.source] = ExternalIdentifier(
            id=body.approved_identifier.id,
            verified=True,
            status="verified",
        ).model_dump()

    try:
        result = await tag_mgmt_service.classify(
            session,
            body.normalized_form,
            entity_type_enum,
            description=body.description,
            auto_case=True,
            display_name=body.display_name,
            link_entity_id=body.link_entity_id,
            external_ids=grounding_external_ids,
            actor=ACTOR_USER_LOCAL,
        )
    except ValueError as exc:
        error_msg = str(exc)

        if "not found" in error_msg.lower() or "status" in error_msg.lower():
            raise NotFoundError(
                resource_type="CanonicalTag",
                identifier=body.normalized_form,
            ) from exc

        if "already classified" in error_msg.lower():
            # Look up the canonical tag to get existing entity details (any
            # status — the tag may be inactive, so status=None mirrors the
            # original unfiltered query).
            tag = await canonical_tag_repo.get_by_normalized_form(
                session, body.normalized_form, status=None
            )

            existing_entity_data: dict[str, Any] | None = None
            if tag is not None and tag.entity_id is not None:
                entity = await entity_repo.get(session, tag.entity_id)
                if entity is not None:
                    existing_entity_data = {
                        "entity_id": str(entity.id),
                        "canonical_name": entity.canonical_name,
                        "entity_type": entity.entity_type,
                        "description": entity.description,
                    }

            # The service's message ends "Use --force to override." — correct
            # for the CLI, meaningless over HTTP, where no such flag exists.
            # Clients surface `detail` directly to users, so rewrite it here
            # and name the entity holding the tag instead, which is the part
            # someone can act on.
            claimed_by = (
                existing_entity_data["canonical_name"] if existing_entity_data else None
            )
            conflict_message = (
                f"Tag '{body.normalized_form}' is already linked to " f"'{claimed_by}'."
                if claimed_by
                else (
                    f"Tag '{body.normalized_form}' is already classified and "
                    f"cannot be reassigned here."
                )
            )
            raise ConflictError(
                message=conflict_message,
                details=(
                    {"existing_entity": existing_entity_data}
                    if existing_entity_data
                    else None
                ),
            ) from exc

        # Other ValueError → 400 Bad Request
        raise BadRequestError(
            message=error_msg,
            details={"normalized_form": body.normalized_form},
        ) from exc

    # After successful classification, look up the canonical tag to get entity_id
    tag = await canonical_tag_repo.get_by_normalized_form(
        session, body.normalized_form, status=None
    )

    entity_id_str: str | None = None
    canonical_name = result.canonical_form
    description: str | None = body.description

    # The entity the tag now resolves to — the newly created one OR a linked existing one.
    resolved_entity_id: uuid.UUID | None = None
    if tag is not None and tag.entity_id is not None:
        entity = await entity_repo.get(session, tag.entity_id)
        if entity is not None:
            entity_id_str = str(entity.id)
            canonical_name = entity.canonical_name
            description = entity.description
            resolved_entity_id = entity.id

    await session.commit()

    # Fetch curated properties in the background ONLY when classify CREATED a new grounded entity
    # (FR-005). Linking/matching an existing entity never triggers a fetch (FR-009) — enforced by the
    # ``result.entity_created`` guard, so a linked (not created) entity never fires.
    if (
        body.approved_identifier is not None
        and result.entity_created
        and resolved_entity_id is not None
    ):
        schedule_enrichment(
            enrichment_service, resolved_entity_id, body.approved_identifier.id
        )

    return {
        "entity_id": entity_id_str,
        "canonical_name": canonical_name,
        "entity_type": result.entity_type,
        "description": description,
        "alias_count": result.entity_alias_count,
        "entity_created": result.entity_created,
        "grounded": bool(grounding_external_ids) and result.entity_created,
        "operation_id": str(result.operation_id),
    }


# ═══════════════════════════════════════════════════════════════════════════
# POST /entities — Standalone Entity Creation
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities",
    status_code=201,
    summary="Create a new named entity",
)
async def create_entity(
    body: CreateEntityRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    enrichment_service: EntityEnrichmentService = Depends(get_enrichment_service),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    alias_repo: EntityAliasRepository = Depends(get_entity_alias_repository),
) -> dict[str, Any]:
    """Create a standalone named entity with optional aliases.

    Normalizes the entity name, checks for duplicates by normalized name
    and type, creates the entity, and registers aliases (including the
    canonical name as the first alias).

    Parameters
    ----------
    body : CreateEntityRequest
        Request body with name, entity_type, optional description and aliases.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Created entity summary with entity_id, canonical_name, entity_type,
        description, and alias_count.

    Raises
    ------
    BadRequestError
        If entity_type is not a valid EntityType enum value (400).
    APIValidationError
        If the name normalizes to an empty string (422).
    ConflictError
        If an entity with the same normalized name and type already exists in
        ANY status — the unique constraint is global across statuses (409).
    """
    # 1. Convert entity_type string to enum
    try:
        entity_type_enum = EntityType(body.entity_type)
    except ValueError as exc:
        raise BadRequestError(
            message=f"Invalid entity_type: {body.entity_type}",
            details={"entity_type": body.entity_type},
        ) from exc

    # 2. Normalize the name
    normalized_name = _normalizer.normalize(body.name)
    if not normalized_name:
        raise APIValidationError(
            message="Entity name normalizes to an empty string",
            details={"name": body.name},
        )

    # 3. Store the provided name verbatim (only trim whitespace) — casing is a
    # human decision and must not be flattened (Feature 057, FR-012).
    canonical_name = body.name.strip()

    # 4. Build grounding if the user approved a knowledge-base match (US3, FR-014); otherwise the
    # entity is created ungrounded (grounding never blocks creation — FR-012). The structured
    # external_ids shape comes from the one sanctioned builder (Feature 101, FR-003). No DBpedia
    # call here; that IRI is filled by the back-fill (spec Non-Goals).
    external_ids: dict[str, Any] = {}
    if body.approved_identifier is not None:
        external_ids = build_grounding(
            body.approved_identifier.source,
            body.approved_identifier.id,
            verified=True,
            status="verified",
        )

    entity_create = NamedEntityCreate(
        canonical_name=canonical_name,
        canonical_name_normalized=normalized_name,
        entity_type=entity_type_enum,
        description=body.description,
        status=TagStatus.ACTIVE,
        discovery_method=DiscoveryMethod.USER_CREATED,
        confidence=1.0,
        external_ids=external_ids,
    )

    # 5. Persist through the shared creation core (Feature 101, FR-002): all-status duplicate
    # lookup, insert via the uniquely-named primitive, canonical NAME_VARIANT self-alias, and the
    # extra aliases deduped by normalized form. Manual POST's policy on a collision is reject-409
    # with the colliding entity's status — whatever its status (the all-status guard is now
    # structural, FR-007, so no path can reintroduce the active-only 500).
    async def _reject_conflict(existing: NamedEntityDB) -> NamedEntityDB | None:
        raise ConflictError(
            message=(
                f"An entity with normalized name '{normalized_name}' and type "
                f"'{entity_type_enum.value}' already exists (status: {existing.status})"
            ),
            details={
                "existing_entity": {
                    "entity_id": str(existing.id),
                    "canonical_name": existing.canonical_name,
                    "entity_type": existing.entity_type,
                    "description": existing.description,
                    "status": existing.status,
                }
            },
        )

    db_entity = await create_and_ground_entity(
        session,
        entity_create,
        extra_aliases=body.aliases,
        on_conflict=_reject_conflict,
        entity_repo=entity_repo,
        alias_repo=alias_repo,
    )
    # The reject policy always raises on a collision, so a return is always the new entity.
    assert db_entity is not None

    # 6. Commit, then reload with aliases so alias_count reflects what was persisted (the dedup
    # now lives in the core, FR-001).
    await session.commit()
    reloaded = await entity_repo.get_with_aliases(session, db_entity.id)
    assert reloaded is not None

    # 7. If grounded, fetch the entity's curated Wikidata properties in the background so a fresh
    # grounded entity is enriched moments later (Feature 068, FR-005). Detached — the create action
    # returns immediately (SC-003); a failed fetch leaves the entity grounded (FR-006).
    if body.approved_identifier is not None:
        schedule_enrichment(
            enrichment_service, reloaded.id, body.approved_identifier.id
        )

    return {
        "entity_id": str(reloaded.id),
        "canonical_name": reloaded.canonical_name,
        "entity_type": reloaded.entity_type,
        "description": reloaded.description,
        "alias_count": len(reloaded.aliases),
        "grounded": bool(external_ids),
    }


# ═══════════════════════════════════════════════════════════════════════════
# PATCH /entities/{entity_id} — Edit entity name / description (Feature 057)
# ═══════════════════════════════════════════════════════════════════════════


@router.patch(
    "/entities/{entity_id}",
    status_code=200,
    summary="Edit an entity's display name, description, and/or type",
)
async def update_entity(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: UpdateEntityRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    curation_service: EntityCurationService = Depends(get_entity_curation_service),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """Edit a named entity's display name, description, and/or type.

    Delegates to ``EntityCurationService.update_entity`` which validates,
    recomputes the normalized identity together with the name (INV-1),
    pre-checks same-type uniqueness, persists the change, and appends an
    audit/rollback log entry attributed to the web actor. The entity's tag(s)
    and aliases are never modified (FR-003, FR-015).

    Parameters
    ----------
    entity_id : str
        Named entity UUID (string representation).
    body : UpdateEntityRequest
        Optional ``canonical_name`` / ``description`` / ``entity_type``
        (at least one required).
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Updated entity detail wrapped in a ``data`` envelope.

    Raises
    ------
    BadRequestError
        Invalid input (empty / normalizes-to-empty name) — 400.
    NotFoundError
        The entity does not exist — 404.
    ConflictError
        The resulting ``(normalized name, entity type)`` pair collides with an
        existing entity — 409.
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    try:
        updated = await curation_service.update_entity(
            session,
            parsed_entity_id,
            canonical_name=body.canonical_name,
            description=body.description,
            entity_type=(
                body.entity_type.value if body.entity_type is not None else None
            ),
            actor=ACTOR_USER_LOCAL,
        )
    except EntityNotFoundError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc
    except InvalidEntityEditError as exc:
        raise BadRequestError(
            message=str(exc), details={"entity_id": entity_id}
        ) from exc
    except EntityNameCollisionError as exc:
        raise ConflictError(message=str(exc), details={"entity_id": entity_id}) from exc

    await session.commit()
    return await get_entity_detail(
        str(updated.id),
        session,
        entity_repo=entity_repo,
        mention_repo=mention_repo,
    )


@router.post(
    "/entities/{entity_id}/grounding",
    status_code=200,
    summary="Re-ground (re-link) or refresh an entity's Wikidata data",
)
async def reground_entity(
    entity_id: str = Path(..., description="Named entity UUID"),
    body: GroundingRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    curation_service: EntityCurationService = Depends(get_entity_curation_service),
    enrichment_service: EntityEnrichmentService = Depends(get_enrichment_service),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """Re-link or refresh an entity's Wikidata grounding (#292).

    With ``approved_identifier`` present this RE-LINKS (US1): sets the verified
    link, applies the confirmed description, clears the old facts (no stale-facts
    window, FR-012), and schedules the background fetch that re-fills facts and
    re-resolves the DBpedia link.

    With ``approved_identifier`` omitted this REFRESHES (US2): re-fetches facts
    for the entity's CURRENT link without changing the link or description; the
    current facts stay visible until the background fetch replaces them (FR-004,
    FR-007, FR-009). A refresh on an entity with no current link is a 400.

    Both paths write one grounding audit row and return the updated entity detail.
    """
    try:
        parsed_entity_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    if body.approved_identifier is None:
        # Refresh (US2): re-fetch facts for the entity's existing link.
        try:
            _, qid = await curation_service.refresh_grounding(
                session,
                parsed_entity_id,
                actor=ACTOR_USER_LOCAL,
            )
        except EntityNotFoundError as exc:
            raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc
        except InvalidEntityEditError as exc:
            raise BadRequestError(
                message=str(exc), details={"entity_id": entity_id}
            ) from exc
    else:
        # Re-link (US1): set/replace the verified link + confirmed description.
        qid = body.approved_identifier.id
        try:
            await curation_service.reground_entity(
                session,
                parsed_entity_id,
                qid=qid,
                description=body.description,
                source=body.approved_identifier.source,
                actor=ACTOR_USER_LOCAL,
            )
        except EntityNotFoundError as exc:
            raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc

    await session.commit()
    schedule_enrichment(enrichment_service, parsed_entity_id, qid)
    return await get_entity_detail(
        entity_id,
        session,
        entity_repo=entity_repo,
        mention_repo=mention_repo,
    )


@router.post(
    "/entities/operations/{operation_id}/undo",
    status_code=200,
    summary="Undo a previously logged entity edit",
)
async def undo_entity_operation(
    operation_id: uuid.UUID = Path(..., description="Entity operation ID to undo"),
    session: AsyncSession = Depends(get_db),
    curation_service: EntityCurationService = Depends(get_entity_curation_service),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
) -> dict[str, Any]:
    """Undo an entity name/description edit, restoring the previous values.

    Delegates to ``EntityCurationService.undo_operation`` (mirrors the tag
    ``operations/{id}/undo`` contract). Restores the ``before`` snapshot,
    re-checks uniqueness on a restored name, and marks the log entry rolled
    back. An already-rolled-back entry cannot be undone again.

    Parameters
    ----------
    operation_id : uuid.UUID
        The entity operation log entry to undo.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    dict
        Restored entity detail wrapped in a ``data`` envelope.

    Raises
    ------
    NotFoundError
        The operation (or its entity) does not exist — 404.
    ConflictError
        Already rolled back, or restoring would collide — 409.
    """
    try:
        restored = await curation_service.undo_operation(
            session,
            operation_id,
            actor=ACTOR_USER_LOCAL,
        )
    except OperationNotFoundError as exc:
        raise NotFoundError(
            resource_type="EntityOperation", identifier=str(operation_id)
        ) from exc
    except EntityNotFoundError as exc:
        raise NotFoundError(
            resource_type="Entity", identifier=str(exc.entity_id)
        ) from exc
    except InvalidEntityEditError as exc:
        raise BadRequestError(
            message=str(exc), details={"operation_id": str(operation_id)}
        ) from exc
    except (OperationAlreadyUndoneError, EntityNameCollisionError) as exc:
        raise ConflictError(
            message=str(exc), details={"operation_id": str(operation_id)}
        ) from exc

    await session.commit()
    return await get_entity_detail(
        str(restored.id),
        session,
        entity_repo=entity_repo,
        mention_repo=mention_repo,
    )


# ---------------------------------------------------------------------------
# Entity scan endpoint (Feature 038 API)
# ---------------------------------------------------------------------------

# Lazily-initialised scan service singleton (needs db_manager to be configured).
_scan_service: EntityMentionScanService | None = None


def _get_scan_service() -> EntityMentionScanService:
    """Return the module-level EntityMentionScanService singleton.

    Lazily initialised so that ``db_manager`` has been configured by the
    time the first request arrives.
    """
    global _scan_service
    if _scan_service is None:
        _scan_service = EntityMentionScanService(
            session_factory=db_manager.get_session_factory(),
        )
    return _scan_service


async def _dispatch_scan(
    *,
    service: EntityMentionScanService,
    sources: list[str],
    entity_ids: list[uuid.UUID] | None = None,
    video_ids: list[str] | None = None,
    entity_type: str | None = None,
    language_code: str | None = None,
    dry_run: bool = False,
    full_rescan: bool = False,
) -> ScanResult:
    """Dispatch scan calls based on the requested sources.

    If ``"transcript"`` is in *sources*, calls ``service.scan()``.
    If ``"title"`` or ``"description"`` is in *sources*, calls
    ``service.scan_metadata()`` with the metadata sources.
    When both are requested the two results are merged.

    Parameters
    ----------
    service : EntityMentionScanService
        Scan service singleton.
    sources : list[str]
        Validated list of source values.
    entity_ids : list[uuid.UUID] | None
        Restrict scanning to these entities.
    video_ids : list[str] | None
        Restrict scanning to these videos.
    entity_type : str | None
        Restrict scanning to entities of this type.
    language_code : str | None
        Restrict scanning to segments in this language.
    dry_run : bool
        Preview matches without writing to the database.
    full_rescan : bool
        Delete existing mentions in scope before scanning.

    Returns
    -------
    ScanResult
        Merged scan result from all dispatched calls.
    """
    results: list[ScanResult] = []

    if "transcript" in sources:
        transcript_result = await service.scan(
            entity_ids=entity_ids,
            video_ids=video_ids,
            entity_type=entity_type,
            language_code=language_code,
            dry_run=dry_run,
            full_rescan=full_rescan,
        )
        results.append(transcript_result)

    metadata_sources = [s for s in sources if s in ("title", "description")]
    if metadata_sources:
        metadata_result = await service.scan_metadata(
            sources=metadata_sources,
            entity_ids=entity_ids,
            video_ids=video_ids,
            entity_type=entity_type,
            language_code=language_code,
            dry_run=dry_run,
            full_rescan=full_rescan,
        )
        results.append(metadata_result)

    if not results:
        # Should not happen with validated sources, but defensive
        return ScanResult(dry_run=dry_run)

    if len(results) == 1:
        return results[0]

    return merge_scan_results(results)


def _scan_result_to_data(result: ScanResult) -> ScanResultData:
    """Convert a service-layer :class:`ScanResult` into API ``ScanResultData``."""
    return ScanResultData(
        segments_scanned=result.segments_scanned,
        mentions_found=result.mentions_found,
        mentions_skipped=result.mentions_skipped,
        unique_entities=result.unique_entities,
        unique_videos=result.unique_videos,
        duration_seconds=result.duration_seconds,
        dry_run=result.dry_run,
        failed_batches=result.failed_batches,
    )


def _prune_scan_jobs() -> None:
    """Bound the job registry by dropping the oldest terminal (finished) jobs.

    Running jobs are never pruned. Relies on ``dict`` insertion order so the
    oldest-registered finished jobs are removed first.
    """
    if len(_scan_jobs) <= _MAX_SCAN_JOBS:
        return
    for job_id in list(_scan_jobs.keys()):
        if len(_scan_jobs) <= _MAX_SCAN_JOBS:
            break
        if _scan_jobs[job_id].status != "running":
            del _scan_jobs[job_id]


def _latest_scan_job(
    kind: Literal["entity", "video"], target_id: str
) -> ScanJobData | None:
    """Return the most recently started scan job of a target, if any is retained.

    Relies on ``dict`` insertion order, like :func:`_prune_scan_jobs`.
    """
    return next(
        (
            job
            for job in reversed(_scan_jobs.values())
            if job.kind == kind and job.target_id == target_id
        ),
        None,
    )


async def _run_scan_job(
    job_id: str,
    guard_key: str,
    *,
    sources: list[str],
    entity_ids: list[uuid.UUID] | None = None,
    video_ids: list[str] | None = None,
    entity_type: str | None = None,
    language_code: str | None = None,
    dry_run: bool = False,
    full_rescan: bool = False,
) -> None:
    """Run a scan in the background and record the outcome on its job.

    Never raises: any failure is captured on the job's ``status``/``error`` so
    the polling client can observe it. Clears the in-flight guard when done.
    """
    job = _scan_jobs[job_id]
    try:
        service = _get_scan_service()
        result = await _dispatch_scan(
            service=service,
            sources=sources,
            entity_ids=entity_ids,
            video_ids=video_ids,
            entity_type=entity_type,
            language_code=language_code,
            dry_run=dry_run,
            full_rescan=full_rescan,
        )
        job.result = _scan_result_to_data(result)
        job.status = "succeeded"
    except Exception:  # noqa: BLE001 - surface any failure via the job
        logger.exception("Scan job %s failed", job_id)
        job.status = "failed"
        job.error = _SCAN_FAILED_MESSAGE
    finally:
        job.finished_at = datetime.now(UTC)
        _scans_in_progress.discard(guard_key)


def _launch_scan_job(
    *,
    kind: Literal["entity", "video"],
    target_id: str,
    guard_key: str,
    sources: list[str],
    entity_ids: list[uuid.UUID] | None = None,
    video_ids: list[str] | None = None,
    entity_type: str | None = None,
    language_code: str | None = None,
    dry_run: bool = False,
    full_rescan: bool = False,
) -> ScanJobData:
    """Register a scan job and start it as a background task.

    The caller must have validated inputs and added ``guard_key`` to
    ``_scans_in_progress``; the background task clears the guard on completion.
    Returns the freshly-created job for the ``202`` response body.
    """
    job_id = str(uuid.uuid4())
    job = ScanJobData(
        job_id=job_id,
        kind=kind,
        target_id=target_id,
        status="running",
        result=None,
        error=None,
        started_at=datetime.now(UTC),
        finished_at=None,
    )
    _scan_jobs[job_id] = job
    _prune_scan_jobs()

    task = asyncio.create_task(
        _run_scan_job(
            job_id,
            guard_key,
            sources=sources,
            entity_ids=entity_ids,
            video_ids=video_ids,
            entity_type=entity_type,
            language_code=language_code,
            dry_run=dry_run,
            full_rescan=full_rescan,
        )
    )
    _scan_tasks.add(task)
    task.add_done_callback(_scan_tasks.discard)
    return job


@router.post(
    "/entities/{entity_id}/scan",
    response_model=ScanJobResponse,
    status_code=202,
    summary="Start an entity mention scan for a specific entity",
)
async def scan_entity(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    request: ScanRequest = Body(default_factory=ScanRequest),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
) -> ScanJobResponse:
    """Launch an asynchronous entity mention scan for a single entity.

    Scanning transcript segments (and optionally titles/descriptions) can take
    minutes on a large corpus, so this endpoint validates the request, starts
    the scan as a background job, and returns ``202`` with a job id. Poll
    ``GET /scan-jobs/{job_id}`` for progress and the final result.

    Parameters
    ----------
    entity_id : uuid.UUID
        UUID of the named entity to scan.
    request : ScanRequest
        Optional scan configuration (sources, language_code, dry_run,
        full_rescan).
    session : AsyncSession
        Injected database session (used only for validation).

    Returns
    -------
    ScanJobResponse
        The created scan job (status ``"running"``) wrapped in ``data``.
    """
    # 1. Validate entity exists
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=str(entity_id))

    # 2. Validate entity is active
    if entity.status != "active":
        raise BadRequestError(
            message=f"Entity is not in an active state (status: {entity.status})"
        )

    # 3. Concurrency guard
    guard_key = f"scan:entity:{entity_id}"
    if guard_key in _scans_in_progress:
        raise ConflictError(message="A scan is already in progress for this entity")

    # 4. Launch the scan in the background and return the job (202).
    _scans_in_progress.add(guard_key)
    try:
        job = _launch_scan_job(
            kind="entity",
            target_id=str(entity_id),
            guard_key=guard_key,
            sources=request.sources or ["transcript"],
            entity_ids=[entity_id],
            entity_type=request.entity_type,
            language_code=request.language_code,
            dry_run=request.dry_run,
            full_rescan=request.full_rescan,
        )
    except Exception:
        # If we failed to even start the task, don't leak the guard.
        _scans_in_progress.discard(guard_key)
        raise
    return ScanJobResponse(data=job)


@router.get(
    "/entities/{entity_id}/scan",
    response_model=LatestScanJobResponse,
    summary="Get the latest scan job of an entity",
)
async def get_latest_entity_scan(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
) -> LatestScanJobResponse:
    """Return the entity's most recently started scan job, running or finished.

    Lets a page that no longer has the job id find its scan again. ``data`` is
    null when there is none, including for an unknown entity: jobs are held in
    memory, so "no scan" is a normal answer and not an error.
    """
    return LatestScanJobResponse(data=_latest_scan_job("entity", str(entity_id)))


# ═══════════════════════════════════════════════════════════════════════════
# POST /videos/{video_id}/scan-entities
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/videos/{video_id}/scan-entities",
    response_model=ScanJobResponse,
    status_code=202,
    summary="Start an entity mention scan for a single video",
)
async def scan_video_entities(
    video_id: str = Path(..., description="YouTube video ID"),
    request: ScanRequest = Body(default_factory=ScanRequest),
    session: AsyncSession = Depends(get_db),
    video_repo: VideoRepository = Depends(get_video_repository),
) -> ScanJobResponse:
    """Launch an asynchronous entity mention scan for a single video.

    Validates that the video exists, checks a concurrency guard to prevent
    duplicate scans, starts the scan as a background job, and returns ``202``
    with a job id. Poll ``GET /scan-jobs/{job_id}`` for progress and result.

    Parameters
    ----------
    video_id : str
        YouTube video ID (string path parameter).
    request : ScanRequest
        Optional scan parameters (sources, entity_type, language_code,
        dry_run, full_rescan).
    session : AsyncSession
        Database session (used only for validation).

    Returns
    -------
    ScanJobResponse
        The created scan job (status ``"running"``) wrapped in ``data``.

    Raises
    ------
    NotFoundError
        If the video does not exist (404).
    ConflictError
        If a scan is already in progress for this video (409).
    """
    # 1. Validate video exists
    if not await video_repo.exists_by_video_id(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    # 2. Concurrency guard
    guard_key = f"scan:video:{video_id}"
    if guard_key in _scans_in_progress:
        raise ConflictError(
            message="A scan is already in progress for this video",
        )

    # 3. Launch the scan in the background and return the job (202).
    _scans_in_progress.add(guard_key)
    try:
        job = _launch_scan_job(
            kind="video",
            target_id=video_id,
            guard_key=guard_key,
            sources=request.sources or ["transcript"],
            video_ids=[video_id],
            entity_type=request.entity_type,
            language_code=request.language_code,
            dry_run=request.dry_run,
            full_rescan=request.full_rescan,
        )
    except Exception:
        _scans_in_progress.discard(guard_key)
        raise
    return ScanJobResponse(data=job)


@router.get(
    "/videos/{video_id}/scan-entities",
    response_model=LatestScanJobResponse,
    summary="Get the latest entity scan job of a video",
)
async def get_latest_video_scan(
    video_id: str = Path(..., description="YouTube video ID"),
) -> LatestScanJobResponse:
    """Return the video's most recently started scan job, running or finished.

    ``data`` is null when there is none. See :func:`get_latest_entity_scan`.
    """
    return LatestScanJobResponse(data=_latest_scan_job("video", video_id))


@router.get(
    "/scan-jobs/{job_id}",
    response_model=ScanJobResponse,
    summary="Get the status and result of an entity scan job",
)
async def get_scan_job(
    job_id: str = Path(..., description="Scan job identifier"),
) -> ScanJobResponse:
    """Return the current state of an asynchronous scan job.

    While running, ``status`` is ``"running"`` and ``result`` is null. On
    completion it becomes ``"succeeded"`` (with ``result`` metrics) or
    ``"failed"`` (with ``error``). Jobs are in-memory and ephemeral, so an
    unknown id (including after a server restart) returns ``404``.
    """
    job = _scan_jobs.get(job_id)
    if job is None:
        raise NotFoundError(resource_type="Scan job", identifier=job_id)
    return ScanJobResponse(data=job)


# ═══════════════════════════════════════════════════════════════════════════
# POST /entities/{entity_id}/tags — Attach a canonical tag (Feature 064)
# ═══════════════════════════════════════════════════════════════════════════


@router.post(
    "/entities/{entity_id}/tags",
    status_code=201,
    summary="Attach a canonical tag to an entity",
    response_model=AddEntityTagResponse,
)
async def add_entity_tag(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    body: AddEntityTagRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
    tag_mgmt_service: TagManagementService = Depends(get_tag_management_service),
) -> AddEntityTagResponse:
    """Attach a canonical tag to an entity, linking or merging as appropriate.

    The server chooses the operation from the entity's current state so the
    rule cannot be overridden by a client (Feature 064, FR-001/FR-002/FR-003):

    - **no linked tag** — link this one by setting ``entity_id``
    - **one linked tag** — merge this one *into* it, that tag always surviving
      as the target irrespective of either tag's size
    - **several linked tags** — refuse. That is a legacy state the browser can
      no longer create (FR-011a) and it leaves no defined merge target, so
      choosing one would be a guess (FR-002a)

    Creates no entity alias on any path (FR-004): aliases are curated patterns
    for detecting a name in text, and a tag form follows uploader convention.

    Parameters
    ----------
    entity_id : uuid.UUID
        The entity to attach to.
    body : AddEntityTagRequest
        Carries only ``normalized_form``.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    AddEntityTagResponse
        Which operation ran, its id, the surviving tag, and the entity's
        resulting video count.

    Raises
    ------
    NotFoundError
        The entity or the tag does not exist (404).
    ConflictError
        The tag already belongs to an entity, is already merged, or the entity
        holds more than one linked tag (409).
    APIValidationError
        The tag is the entity's own linked tag (422).
    """
    # Resolve both records before calling the service. The service reports a
    # missing entity and a missing tag with the same ValueError("... not
    # found"), and the mapping below keys on that substring — so resolving here
    # is what keeps a 404 from naming the wrong resource.
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="NamedEntity", identifier=str(entity_id))

    # status=None deliberately: the default filters to active, which would turn
    # "this tag is merged" into "this tag does not exist" — a 404 for a row that
    # is present. The caller needs to know the difference, so the status is
    # checked below rather than hidden in the lookup.
    tag = await canonical_tag_repo.get_by_normalized_form(
        session, body.normalized_form, status=None
    )
    if tag is None:
        raise NotFoundError(
            resource_type="CanonicalTag", identifier=body.normalized_form
        )
    if tag.status != "active":
        raise ConflictError(
            message=(
                f"Tag '{body.normalized_form}' is {tag.status} and cannot be "
                f"attached. Only active tags can represent an entity."
            ),
            details={"status": tag.status},
        )

    linked = await canonical_tag_repo.get_linked_tags(session, entity_id)

    if len(linked) > 1:
        raise ConflictError(
            message=(
                f"'{entity.canonical_name}' has {len(linked)} linked tags. "
                f"Resolve which one represents it before attaching another — "
                f"with several there is no defined tag to merge into."
            ),
            details={
                "linked_normalized_forms": [t.normalized_form for t in linked],
            },
        )

    if any(t.id == tag.id for t in linked):
        raise APIValidationError(
            message=(
                f"'{body.normalized_form}' already represents "
                f"'{entity.canonical_name}'. A tag cannot be merged into itself."
            ),
        )

    if tag.entity_id is not None:
        other = await entity_repo.get(session, tag.entity_id)
        raise ConflictError(
            message=(
                f"Tag '{body.normalized_form}' already represents "
                f"'{other.canonical_name if other else tag.entity_id}'. "
                f"Unlink it there before attaching it here."
            ),
            details={"entity_id": str(tag.entity_id)},
        )

    operation: str
    target_form: str
    target_display: str

    if not linked:
        # FR-001: nothing to merge into, so this tag becomes the entity's.
        result = await tag_mgmt_service.classify(
            session,
            body.normalized_form,
            EntityType(entity.entity_type),
            link_entity_id=entity_id,
            actor=ACTOR_USER_LOCAL,
        )
        operation = "link"
        target_form = body.normalized_form
        target_display = tag.canonical_form
        operation_id = result.operation_id
    else:
        # FR-002/FR-003: the entity's tag is always the target.
        target = linked[0]
        merge_result = await tag_mgmt_service.merge(
            session,
            [body.normalized_form],
            target.normalized_form,
            reason=f"Attached to entity '{entity.canonical_name}'",
            actor=ACTOR_USER_LOCAL,
        )
        operation = "merge"
        target_form = target.normalized_form
        target_display = target.canonical_form
        operation_id = merge_result.operation_id

    await session.commit()

    refreshed = await canonical_tag_repo.get_linked_tags(session, entity_id)
    entity_video_count = refreshed[0].video_count if refreshed else 0

    return AddEntityTagResponse(
        data=AddEntityTagResult(
            operation=operation,  # type: ignore[arg-type]
            operation_id=str(operation_id),
            target_normalized_form=target_form,
            target_canonical_form=target_display,
            entity_video_count=entity_video_count,
        )
    )


@router.get(
    "/entities/{entity_id}/tags",
    summary="Tags representing an entity, and what they have absorbed",
    response_model=EntityTagsResponse,
)
async def get_entity_tags(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
) -> EntityTagsResponse:
    """Return the entity's linked tag(s), each with the tags merged into it.

    Without this the tag section is write-only: a curator cannot tell whether
    an entity already has a tag, which is the question that precedes every
    other action here (Feature 064, US3).

    An empty ``linked_tags`` is a meaningful answer, not an error — it is the
    signal that the entity's video count omits every tag-associated video
    (FR-011). More than one sets ``needs_attention``: legacy data reached that
    state, the browser can no longer create it, and the page renders it rather
    than raising (FR-011a).

    Parameters
    ----------
    entity_id : uuid.UUID
        The entity to inspect.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    EntityTagsResponse
        Linked tags with their absorbed tags, and whether attention is needed.

    Raises
    ------
    NotFoundError
        The entity does not exist (404).
    """
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="NamedEntity", identifier=str(entity_id))

    linked = await canonical_tag_repo.get_linked_tags(session, entity_id)

    summaries: list[LinkedTagSummary] = []
    for tag in linked:
        merged = await canonical_tag_repo.get_merged_into(session, tag.id)
        summaries.append(
            LinkedTagSummary(
                canonical_form=tag.canonical_form,
                normalized_form=tag.normalized_form,
                video_count=tag.video_count,
                alias_count=tag.alias_count,
                merged_tags=[
                    MergedTagSummary(
                        canonical_form=m.canonical_form,
                        normalized_form=m.normalized_form,
                        # Frozen at merge time. Not additive with the parent's
                        # count, since the video sets may overlap (FR-014).
                        contributed_video_count=m.video_count,
                        operation_id=str(op_id) if op_id is not None else None,
                        operation_source_count=source_count,
                    )
                    for m, op_id, source_count in merged
                ],
            )
        )

    return EntityTagsResponse(
        data=EntityTagsResult(
            linked_tags=summaries,
            needs_attention=len(summaries) > 1,
        )
    )


@router.post(
    "/entities/{entity_id}/tags/{normalized_form}/un-merge",
    summary="Restore a tag that was merged into the entity's tag",
    response_model=UnMergeResponse,
)
async def un_merge_entity_tag(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    normalized_form: str = Path(..., description="Normalized form of the merged tag"),
    body: UnMergeRequest = Body(default_factory=UnMergeRequest),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
    tag_mgmt_service: TagManagementService = Depends(get_tag_management_service),
) -> UnMergeResponse:
    """Reverse the merge that folded a tag into the entity's tag (FR-015).

    Reverses the whole operation rather than extracting one tag: undo restores
    the original row — status, ``merged_into_id``, its own raw forms and its
    entity link — whereas splitting would fabricate a different tag with a
    recomputed name and leave the original tombstone behind.

    Because the unit is the operation, a merge that folded several tags at once
    restores all of them. 465 of 489 merges took a single source, so this is
    rare; where it applies the caller must confirm, having been told **which**
    tags return, since a count alone cannot be judged (FR-016).

    Parameters
    ----------
    entity_id : uuid.UUID
        The entity whose tag absorbed this one.
    normalized_form : str
        The merged tag to restore.
    body : UnMergeRequest
        ``confirm_multi_source`` acknowledges a multi-tag reversal.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    UnMergeResponse
        The tags restored and the operation reversed.

    Raises
    ------
    NotFoundError
        The entity, the tag, or a live merge for it does not exist (404).
    ConflictError
        Confirmation is required, or the merge was already reversed (409).
    """
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="NamedEntity", identifier=str(entity_id))

    linked = await canonical_tag_repo.get_linked_tags(session, entity_id)
    if not linked:
        raise NotFoundError(
            resource_type="CanonicalTag",
            identifier=normalized_form,
            hint="This entity has no linked tag, so nothing is merged into one.",
        )

    # Only tags merged into *this entity's* tag may be reversed here. Reversing
    # an arbitrary merge would let one entity's page mutate another's group.
    candidates = [
        (tag, op_id, count)
        for parent in linked
        for tag, op_id, count in await canonical_tag_repo.get_merged_into(
            session, parent.id
        )
        if tag.normalized_form == normalized_form
    ]
    if not candidates:
        raise NotFoundError(
            resource_type="CanonicalTag",
            identifier=normalized_form,
            hint="No tag by that name is merged into this entity's tag.",
        )

    tag, operation_id, source_count = candidates[0]
    if operation_id is None:
        raise ConflictError(
            message=(
                f"'{tag.canonical_form}' is merged, but no reversible operation "
                f"is recorded for it. It must be un-merged with the CLI."
            ),
        )

    if source_count > 1 and not body.confirm_multi_source:
        siblings = await canonical_tag_repo.get_merged_into(session, linked[0].id)
        # Exclude the tag being un-merged: the sentence says "N *other* tags",
        # so listing it among them contradicts its own count.
        names = sorted(
            t.canonical_form
            for t, op, _ in siblings
            if op == operation_id and t.id != tag.id
        )
        raise ConflictError(
            message=(
                f"Un-merging '{tag.canonical_form}' also restores "
                f"{source_count - 1} other tag"
                f"{'' if source_count == 2 else 's'}, because they were merged "
                f"in one operation: {', '.join(names)}."
            ),
            details={"restored_tags": names, "confirm_field": "confirm_multi_source"},
        )

    try:
        await tag_mgmt_service.undo(session, operation_id)
    except ValueError as exc:
        # Preconditions are re-checked against current state, not the state at
        # merge time (FR-031) — the service refuses if the operation was
        # already reversed since this page loaded.
        raise ConflictError(message=str(exc)) from exc

    await session.commit()

    restored = await canonical_tag_repo.get_merged_into(session, linked[0].id)
    still_merged = {t.normalized_form for t, _, _ in restored}
    return UnMergeResponse(
        data=UnMergeResult(
            restored=[normalized_form] if normalized_form not in still_merged else [],
            operation_id=str(operation_id),
        )
    )


@router.delete(
    "/entities/{entity_id}/tags/{normalized_form}",
    summary="Stop a tag representing an entity",
    response_model=UnlinkResponse,
)
async def unlink_entity_tag(
    entity_id: uuid.UUID = Path(..., description="Named entity UUID"),
    normalized_form: str = Path(..., description="Normalized form of the linked tag"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
) -> UnlinkResponse:
    """Clear a tag's entity link, leaving the tag itself intact (FR-018).

    The tag is neither deleted nor deprecated — it returns to the searchable
    pool, so a tag attached to the wrong entity can be corrected rather than
    stranded (FR-019).

    Refused while anything is merged into it (FR-017): those tags' raw forms
    live on this one, so unlinking would take the whole group's videos away
    from the entity in a single click that names only one tag.

    Parameters
    ----------
    entity_id : uuid.UUID
        The entity to detach from.
    normalized_form : str
        The linked tag.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    UnlinkResponse
        The tag that no longer represents the entity.

    Raises
    ------
    NotFoundError
        The entity does not exist, or that tag does not represent it (404).
    ConflictError
        Tags are merged into it and must be un-merged first (409).
    """
    entity = await entity_repo.get(session, entity_id)
    if entity is None:
        raise NotFoundError(resource_type="NamedEntity", identifier=str(entity_id))

    linked = await canonical_tag_repo.get_linked_tags(session, entity_id)
    target = next((t for t in linked if t.normalized_form == normalized_form), None)
    if target is None:
        raise NotFoundError(
            resource_type="CanonicalTag",
            identifier=normalized_form,
            hint="That tag does not represent this entity.",
        )

    merged = await canonical_tag_repo.get_merged_into(session, target.id)
    if merged:
        raise ConflictError(
            message=(
                f"{len(merged)} tag{'' if len(merged) == 1 else 's'} "
                f"{'is' if len(merged) == 1 else 'are'} merged into "
                f"'{target.canonical_form}'. Un-merge "
                f"{'it' if len(merged) == 1 else 'them'} first — "
                f"{'its' if len(merged) == 1 else 'their'} raw forms live on "
                f"this tag, so unlinking would take "
                f"{'its' if len(merged) == 1 else 'their'} videos from this "
                f"entity too."
            ),
            details={
                "merged_normalized_forms": [t.normalized_form for t, _, _ in merged]
            },
        )

    target.entity_id = None
    session.add(target)
    await session.commit()

    return UnlinkResponse(data=UnlinkResult(unlinked=normalized_form))


@router.get(
    "/entities/{entity_id}/tag-footprint",
    response_model=TagFootprintResponse,
    summary="Canonical-tag footprint an entity can still claim (Feature 097)",
)
async def entity_tag_footprint(
    entity_id: str = Path(..., description="Entity UUID"),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    mention_repo: EntityMentionRepository = Depends(get_entity_mention_repository),
    tag_service: TagManagementService = Depends(get_tag_management_service),
) -> TagFootprintResponse:
    """Post-approval footprint (FR-050): how many videos a canonical-tag link would
    NEWLY associate with this entity, with its current association set (all arms)
    subtracted so the count never double-counts already-associated videos (SC-008).
    """
    try:
        parsed_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc
    entity = await entity_repo.get(session, parsed_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    associated = await mention_repo.get_associated_video_ids(session, parsed_id)
    matches = await tag_service.tag_footprint(
        session,
        normalized_form=entity.canonical_name_normalized,
        associated_video_ids=associated,
    )
    return TagFootprintResponse(
        matches=[
            TagFootprintMatch(
                normalized_form=m.normalized_form,
                would_newly_associate=m.would_newly_associate,
                owned_by_entity_id=m.owned_by_entity_id,
            )
            for m in matches
        ]
    )


@router.post(
    "/entities/{entity_id}/tag-link",
    response_model=TagLinkResponse,
    dependencies=[Depends(require_local_identity)],
    summary="Link an entity to a canonical tag, claiming its video footprint (F097)",
)
async def entity_tag_link(
    entity_id: str = Path(..., description="Entity UUID"),
    body: TagLinkRequest = Body(...),
    session: AsyncSession = Depends(get_db),
    entity_repo: NamedEntityRepository = Depends(get_named_entity_repository),
    canonical_tag_repo: CanonicalTagRepository = Depends(get_canonical_tag_repository),
    tag_service: TagManagementService = Depends(get_tag_management_service),
) -> TagLinkResponse:
    """Link the entity to a canonical tag via the existing ``classify`` op
    (FR-051/052). Linking is an explicit human action and claims an *unclaimed*
    tag; a tag already linked to a different entity is refused (409). Re-assigning
    a tag between entities is out of scope — the only re-classify primitive is
    destructive (it can delete the prior owner), so a safe move is a separate
    feature.
    """
    try:
        parsed_id = uuid.UUID(entity_id)
    except ValueError as exc:
        raise NotFoundError(resource_type="Entity", identifier=entity_id) from exc
    entity = await entity_repo.get(session, parsed_id)
    if entity is None:
        raise NotFoundError(resource_type="Entity", identifier=entity_id)
    try:
        entity_type_enum = EntityType(body.entity_type)
    except ValueError as exc:
        raise BadRequestError(
            message=f"Invalid entity_type: {body.entity_type}",
            details={"entity_type": body.entity_type},
        ) from exc

    prior = await canonical_tag_repo.get_by_normalized_form(
        session, body.normalized_form
    )
    # Re-assigning a tag already linked to a *different* entity is refused here:
    # the only primitive that re-classifies an owned tag (``classify(force=True)``)
    # deletes the prior owner entity when it was user-created — a destructive
    # cross-feature side effect. Moving a tag between entities is deferred to a
    # dedicated, safe operation (F097 claims only unclaimed tags).
    if (
        prior is not None
        and prior.entity_id is not None
        and prior.entity_id != parsed_id
    ):
        raise ConflictError(
            message=(
                "This canonical tag is already linked to another entity. "
                "Re-assigning a tag between entities is not supported here; "
                "unlink it in tag management first."
            ),
            details={
                "normalized_form": body.normalized_form,
                "owned_by_entity_id": str(prior.entity_id),
            },
        )
    try:
        await tag_service.classify(
            session,
            body.normalized_form,
            entity_type_enum,
            link_entity_id=parsed_id,
            actor=ACTOR_USER_LOCAL,
        )
    except ValueError as exc:
        raise BadRequestError(
            message=str(exc), details={"entity_id": entity_id}
        ) from exc
    await session.commit()
    return TagLinkResponse(
        normalized_form=body.normalized_form,
        linked_entity_id=parsed_id,
    )
