/**
 * API client functions for entity mention endpoints.
 *
 * Covers:
 * - GET /api/v1/videos/{video_id}/entities — video entity summary
 * - GET /api/v1/entities/{entity_id}/videos — entity-to-videos lookup
 */

import { apiFetch, API_BASE_URL } from "./config";
import type { PhoneticMatch } from "../types/corrections";

// ---------------------------------------------------------------------------
// Response types (match backend EntityMentions schemas)
// ---------------------------------------------------------------------------

/** Summary of a named entity's mentions within a single video. */
export interface VideoEntitySummary {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  mention_count: number;
  /** Timestamp of the first transcript mention; null for manual-only associations. */
  first_mention_time: number | null;
  /** Mention sources present for this entity, e.g. ["transcript", "manual"]. */
  sources: string[];
  /** Whether a manual association exists for this entity on this video. */
  has_manual: boolean;
}

/** Response envelope for GET /api/v1/videos/{video_id}/entities */
export interface VideoEntitiesResponse {
  data: VideoEntitySummary[];
}

/** Preview of a single mention occurrence in a transcript segment. */
export interface MentionPreview {
  segment_id: number;
  start_time: number;
  mention_text: string;
}

/** A single video result in the entity-to-videos lookup. */
export interface EntityVideoResult {
  video_id: string;
  video_title: string;
  channel_name: string;
  /** Number of transcript-derived mentions (excludes manual). */
  mention_count: number;
  mentions: MentionPreview[];
  /**
   * Detection method categories present for this video–entity association.
   *
   * Known values:
   * - `"transcript"` — entity was detected in a transcript segment via scan
   * - `"manual"` — user created a manual association via the UI
   * - `"tag"` — video is tagged with the entity's canonical tag (Feature 053)
   * - `"title"` — entity was detected in the video title (Feature 054)
   * - `"description"` — entity was detected in the video description (Feature 054)
   *
   * A single video may have multiple sources (e.g. `["transcript", "tag"]`).
   * Tag-only videos have `mention_count: 0`, `mentions: []`, and
   * `first_mention_time: null`.
   */
  sources: string[];
  /** Whether a manual association exists for this entity on this video. */
  has_manual: boolean;
  /** Earliest transcript mention timestamp; null for manual-only or tag-only videos. */
  first_mention_time: number | null;
  /** Video upload date (ISO 8601) for sort ordering. */
  upload_date: string | null;
  /**
   * Context snippet (~150 chars) surrounding the description match.
   * Only present when `"description"` is in `sources`; null otherwise.
   * The entity text within the snippet may be highlighted by the UI.
   * This field is optional for backward compatibility with pre-Feature-054 API responses.
   */
  description_context?: string | null;
}

/** Pagination metadata */
export interface EntityPaginationMeta {
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

/** Paginated response envelope for GET /api/v1/entities/{entity_id}/videos */
export interface EntityVideoResponse {
  data: EntityVideoResult[];
  pagination: EntityPaginationMeta;
}

// ---------------------------------------------------------------------------
// Entity list types (for GET /api/v1/entities)
// ---------------------------------------------------------------------------

/** Summary of a single alias for a named entity (genuine aliases only — asr_error excluded). */
export interface EntityAliasSummary {
  /** Alias identifier — needed to address a single alias for update. */
  id: string;
  alias_name: string;
  /** name_variant | abbreviation | nickname | translated_name | former_name */
  alias_type: string;
  occurrence_count: number;
  /**
   * When true this alias matches only its exact casing. False (the default)
   * matches any casing, which is how every alias has always behaved.
   */
  case_sensitive: boolean;
}

/** Per-source breakdown of an entity's distinct-video association count. */
export interface AssociationSourceBreakdown {
  manual: number;
  transcript: number;
  title: number;
  description: number;
  tag: number;
}

/** A single item in the entity list response. */
export interface EntityListItem {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  /**
   * Wikidata reference-block description, present only when `description` is empty — the UI
   * falls back to this (badged "from Wikidata") so list and detail show the same value.
   * Optional for backward compatibility with older responses (matches `enrichment`/`image`).
   */
  fallback_description?: string | null;
  status: string;
  mention_count: number;
  /** Combined distinct-video association total across all five sources. */
  video_count: number;
  by_source: AssociationSourceBreakdown;
}

/**
 * A single property's value bag within entity enrichment data.
 *
 * Heterogeneous by design — the only guaranteed key is `values`. Other keys
 * (e.g. `qids`, `source`, `literals`) may or may not be present depending on
 * the property, so callers must treat everything beyond `values` as unknown.
 */
export interface EntityPropertyValue {
  values?: string[];
  /** ISO timestamp the block was written; used as an image-URL cache-buster. */
  set_at?: string;
  [k: string]: unknown;
}

/** A single external identifier link for an enriched entity. */
export interface EntityIdentifier {
  source: string;
  id: string;
  url: string;
  verified: boolean;
}

/**
 * External knowledge-base enrichment data for a named entity (Feature 067,
 * US2). Absent (`undefined`) on payloads from before this field existed.
 */
export interface EntityEnrichment {
  grounded: boolean;
  properties: Record<string, EntityPropertyValue>;
  identifiers: EntityIdentifier[];
}

/** Full detail response for GET /api/v1/entities/{entity_id} */
export interface EntityDetail {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  /**
   * Wikidata reference-block description, present only when `description` is empty — the detail
   * header falls back to this (badged "from Wikidata"), the same value the list shows. Optional
   * for backward compatibility with older responses (matches `enrichment`/`image`).
   */
  fallback_description?: string | null;
  status: string;
  mention_count: number;
  /** Combined distinct-video association total across all five sources. */
  video_count: number;
  by_source: AssociationSourceBreakdown;
  aliases: EntityAliasSummary[];
  /** Text phrases that should NOT trigger mention detection for this entity. */
  exclusion_patterns: string[];
  /**
   * External knowledge-base enrichment (Feature 067, US2). Optional for
   * backward compatibility with pre-Feature-067 API responses — treat a
   * missing value the same as `grounded: false`.
   */
  enrichment?: EntityEnrichment;
  /** Manual/Wikidata portrait state (Feature 092). Optional for older responses. */
  image?: EntityImageState;
}

/** Image source/state for an entity (Feature 092). */
export interface EntityImageState {
  has_manual: boolean;
  has_wikidata: boolean;
  source: "manual" | "wikidata";
  /** Effective image timestamp; drives the `?v=` cache-buster. Null when no image. */
  version: string | null;
}

/** Paginated response envelope for GET /api/v1/entities */
export interface EntityListResponse {
  data: EntityListItem[];
  pagination: EntityPaginationMeta;
}

/** Query parameters for the entity list endpoint. */
export interface FetchEntitiesParams {
  /** Filter by entity type (e.g. "person", "organization", "place") */
  type?: string;
  /** Only include entities that have at least one mention */
  has_mentions?: boolean;
  /** Search term matched against canonical_name (and alias_name when search_aliases=true) */
  search?: string;
  /** Sort field: "name" or "mentions" */
  sort?: string;
  /** Max results per page */
  limit?: number;
  /** Offset for pagination */
  offset?: number;
  /**
   * Filter by entity status (active, merged, deprecated).
   * Defaults to "active" on the backend when omitted.
   */
  status?: string;
  /**
   * When true, also search entity_aliases.alias_name (ILIKE) in addition to
   * canonical_name. Requires the T022 backend extension (Feature 043).
   */
  search_aliases?: boolean;
  /**
   * Comma-separated alias types to exclude from alias search.
   * E.g. "asr_error" prevents ASR-error aliases from matching.
   * Only relevant when search_aliases=true.
   */
  exclude_alias_types?: string;
}

// ---------------------------------------------------------------------------
// Query parameter types
// ---------------------------------------------------------------------------

export interface FetchEntityVideosParams {
  /** Optional BCP-47 language code to filter mentions by language */
  language_code?: string;
  /**
   * Optional source filter. When one or more values are provided, only
   * videos whose sources list includes at least one of them are returned
   * (union). Omitted or empty returns all sources. Valid values: transcript,
   * title, description, tag, manual.
   */
  source?: string[];
  /** When true, also include unavailable/deleted videos (default: available only). */
  includeUnavailable?: boolean;
  /** Max results per page (1-100, default 20) */
  limit?: number;
  /** Offset for pagination (>=0) */
  offset?: number;
}

// ---------------------------------------------------------------------------
// Fetcher functions
// ---------------------------------------------------------------------------

/**
 * Fetches a paginated list of named entities with optional filters.
 *
 * @param params - Optional filter/sort/pagination parameters
 * @param signal - Optional AbortSignal for cancellation (FR-005)
 * @returns Paginated EntityListResponse
 */
export async function fetchEntities(
  params: FetchEntitiesParams = {},
  signal?: AbortSignal
): Promise<EntityListResponse> {
  const qs = new URLSearchParams();
  if (params.type) qs.set("type", params.type);
  if (params.has_mentions !== undefined)
    qs.set("has_mentions", String(params.has_mentions));
  if (params.search) qs.set("search", params.search);
  if (params.sort) qs.set("sort", params.sort);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  if (params.status !== undefined) qs.set("status", params.status);
  if (params.search_aliases !== undefined)
    qs.set("search_aliases", String(params.search_aliases));
  if (params.exclude_alias_types !== undefined)
    qs.set("exclude_alias_types", params.exclude_alias_types);
  const query = qs.toString();
  // FR-004/FR-005: externalSignal combines with the internal timeout guard.
  return apiFetch<EntityListResponse>(`/entities${query ? `?${query}` : ""}`, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
}

/**
 * Fetches the list of entities mentioned in a video, sorted by mention count
 * descending.
 *
 * @param videoId - YouTube video ID
 * @param languageCode - Optional BCP-47 language code filter
 * @param signal - Optional AbortSignal for cancellation (FR-005)
 * @returns VideoEntitiesResponse with entity summaries
 */
export async function fetchVideoEntities(
  videoId: string,
  languageCode?: string,
  signal?: AbortSignal
): Promise<VideoEntitiesResponse> {
  const params = new URLSearchParams();
  if (languageCode) {
    params.set("language_code", languageCode);
  }
  const qs = params.toString();
  const endpoint = `/videos/${videoId}/entities${qs ? `?${qs}` : ""}`;
  // FR-004/FR-005: externalSignal combines with the internal timeout guard.
  return apiFetch<VideoEntitiesResponse>(endpoint, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
}

// ---------------------------------------------------------------------------
// Alias creation types
// ---------------------------------------------------------------------------

/** Request body for POST /api/v1/entities/{entity_id}/aliases */
export interface CreateEntityAliasRequest {
  alias_name: string;
  alias_type: string;
}

/** Response envelope for POST /api/v1/entities/{entity_id}/aliases */
export interface CreateEntityAliasResponse {
  data: EntityAliasSummary;
}

// ---------------------------------------------------------------------------
// Alias creation fetcher
// ---------------------------------------------------------------------------

/**
 * Creates a new alias for a named entity.
 *
 * @param entityId - UUID of the named entity
 * @param aliasName - The alias text to register
 * @param aliasType - Alias category (default: "name_variant")
 * @returns The newly created EntityAliasSummary
 * @throws ApiError with status 404 if entity not found, 409 if alias already exists
 */
export async function createEntityAlias(
  entityId: string,
  aliasName: string,
  aliasType: string = "name_variant"
): Promise<EntityAliasSummary> {
  const body: CreateEntityAliasRequest = {
    alias_name: aliasName,
    alias_type: aliasType,
  };
  const res = await apiFetch<CreateEntityAliasResponse>(
    `/entities/${entityId}/aliases`,
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
  return res.data;
}

/**
 * Request body for PATCH /api/v1/entities/{entity_id}/aliases/{alias_id}.
 *
 * PATCH semantics — at least one field is required (an empty body is a 422).
 * Renaming (`alias_name`) or re-typing (`alias_type`) can be sent together
 * with `case_sensitive`, or on their own.
 */
export interface UpdateEntityAliasRequest {
  alias_name?: string;
  alias_type?: string;
  case_sensitive?: boolean;
}

/** Response envelope for PATCH /api/v1/entities/{entity_id}/aliases/{alias_id} */
export interface UpdateEntityAliasResponse {
  data: EntityAliasSummary;
}

/**
 * Updates an alias's name, type, and/or case-sensitivity.
 *
 * A change to `alias_name` or `case_sensitive` does not retroactively alter
 * existing mentions — matching rules are applied when a scan runs, so callers
 * must follow either of those with a full rescan of the entity for it to take
 * effect. A rename re-normalizes the alias, so it can collide with another of
 * the entity's own aliases (accents/case folded).
 *
 * @param entityId - UUID of the named entity that owns the alias
 * @param aliasId - UUID of the alias to update
 * @param body - Partial update — at least one of alias_name/alias_type/case_sensitive
 * @returns The updated EntityAliasSummary
 * @throws ApiError with status 404 if the entity or alias is not found, or if
 *   the alias does not belong to that entity; 409 if a rename collides with
 *   another of the entity's aliases; 422 if the body is empty
 */
export async function updateEntityAlias(
  entityId: string,
  aliasId: string,
  body: UpdateEntityAliasRequest
): Promise<EntityAliasSummary> {
  const res = await apiFetch<UpdateEntityAliasResponse>(
    `/entities/${entityId}/aliases/${aliasId}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    }
  );
  return res.data;
}

/**
 * The deleted alias, plus how many of the entity's auto-detected mentions
 * were retracted along with it, and the operation id needed to undo it.
 */
export interface DeletedEntityAlias extends EntityAliasSummary {
  /**
   * Count of auto-detected (`rule_match`) mentions of this alias that were
   * removed. Manually-added and correction-derived mentions are never
   * counted here — they're preserved even when their text matches.
   */
  removed_mention_count: number;
  /**
   * Identifies this delete for `undoAliasDeletion` (Feature #298). The
   * operation stays undoable until another mutation invalidates it (e.g. a
   * colliding alias created in the meantime), which the undo endpoint
   * enforces server-side (409).
   */
  operation_id: string;
}

/** Response envelope for DELETE /api/v1/entities/{entity_id}/aliases/{alias_id} */
export interface DeleteEntityAliasResponse {
  data: DeletedEntityAlias;
}

/**
 * Deletes an alias from a named entity.
 *
 * Also retracts the entity's auto-detected (`rule_match`) mentions of that
 * alias and recomputes its mention/video counts — this is an association-
 * level change, not just a list refresh. Mentions added manually, or that
 * came from a transcript correction, are preserved even if their text
 * matches. Reversible via `undoAliasDeletion(operation_id)`.
 *
 * @param entityId - UUID of the named entity that owns the alias
 * @param aliasId - UUID of the alias to delete
 * @returns The deleted EntityAliasSummary plus `removed_mention_count` and `operation_id`
 * @throws ApiError with status 404 if the entity or alias is not found, or if
 *   the alias does not belong to that entity
 */
export async function deleteEntityAlias(
  entityId: string,
  aliasId: string
): Promise<DeletedEntityAlias> {
  const res = await apiFetch<DeleteEntityAliasResponse>(
    `/entities/${entityId}/aliases/${aliasId}`,
    { method: "DELETE" }
  );
  return res.data;
}

/** Response envelope for POST /api/v1/entities/operations/{operation_id}/undo */
export interface UndoOperationResponse {
  data: EntityDetail;
}

/**
 * Reverses an undoable entity operation, e.g. an alias deletion — restores
 * the alias and its removed mentions and recomputes counts (Feature #298).
 *
 * @param operationId - The `operation_id` returned by the original mutation
 *   (e.g. `deleteEntityAlias`'s `DeletedEntityAlias.operation_id`)
 * @returns The restored EntityDetail, in the same shape as `fetchEntityDetail`
 * @throws ApiError with status 404 if the operation or entity is gone, 409 if
 *   already undone or if a colliding alias was created since (restore
 *   rejected — nothing changed)
 */
export async function undoAliasDeletion(
  operationId: string
): Promise<EntityDetail> {
  const res = await apiFetch<UndoOperationResponse>(
    `/entities/operations/${operationId}/undo`,
    { method: "POST" }
  );
  return res.data;
}

/**
 * Fetches entity detail including aliases (asr_error excluded by backend).
 *
 * @param entityId - UUID of the named entity
 * @returns EntityDetail with canonical name, type, description, and aliases
 */
export async function fetchEntityDetail(
  entityId: string
): Promise<EntityDetail> {
  const res = await apiFetch<{ data: EntityDetail }>(
    `/entities/${entityId}`
  );
  return res.data;
}

// ---------------------------------------------------------------------------
// Entity update types (for PATCH /api/v1/entities/{entity_id})
// ---------------------------------------------------------------------------

/**
 * Request body for PATCH /api/v1/entities/{entity_id} (Feature 057).
 * PATCH semantics — at least one field is required. `canonical_name` is
 * stored verbatim (no re-casing); an empty `description` clears it (distinct
 * from omitting the field, which leaves it unchanged).
 */
export interface UpdateEntityRequest {
  canonical_name?: string;
  description?: string;
  /** Corrects an entity filed under the wrong type (e.g. a place saved as a person). */
  entity_type?: string;
}

/**
 * Updates a named entity's display name, description, and/or type.
 *
 * Never modifies the tag(s) the entity is linked to. On a name change, the
 * backend recomputes the normalized identity and re-checks
 * `(canonical_name_normalized, entity_type)` uniqueness.
 *
 * @param entityId - UUID of the named entity
 * @param data - Fields to update (at least one of canonical_name/description/entity_type)
 * @returns The updated EntityDetail
 * @throws ApiError with status 400 (invalid/empty name), 404 (not found), or
 *   409 (the resulting name+type pair collides with an existing entity)
 */
export async function updateEntity(
  entityId: string,
  data: UpdateEntityRequest
): Promise<EntityDetail> {
  const res = await apiFetch<{ data: EntityDetail }>(`/entities/${entityId}`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
  return res.data;
}

// ---------------------------------------------------------------------------
// Entity re-grounding types (for POST /api/v1/entities/{entity_id}/grounding)
// Feature 073, US1 — post-creation Wikidata re-linking.
// ---------------------------------------------------------------------------

/**
 * Request body for POST /api/v1/entities/{entity_id}/grounding.
 *
 * US1 (re-link, implemented here): `approved_identifier` present — replaces
 * the entity's external identifier with the given Wikidata match, optionally
 * updating `description` alongside it.
 */
export interface GroundingRequest {
  approved_identifier?: ApprovedIdentifier | null;
  description?: string | null;
}

/**
 * Re-links (or refreshes) a named entity's external-knowledge-base grounding.
 *
 * @param entityId - UUID of the named entity
 * @param body - The new approved identifier and/or description
 * @returns The updated EntityDetail, in the same shape as `fetchEntityDetail`
 * @throws ApiError with status 404 if the entity is not found, 422 if the body is invalid
 */
export async function regroundEntity(
  entityId: string,
  body: GroundingRequest
): Promise<EntityDetail> {
  const res = await apiFetch<{ data: EntityDetail }>(
    `/entities/${entityId}/grounding`,
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
  return res.data;
}

/**
 * Fetches a paginated list of videos in which a given entity is mentioned,
 * including up to 5 mention previews per video.
 *
 * @param entityId - UUID of the named entity
 * @param params - Optional query parameters (language_code, limit, offset)
 * @param signal - Optional AbortSignal for cancellation (FR-005)
 * @returns Paginated EntityVideoResponse with mention previews
 */
export async function fetchEntityVideos(
  entityId: string,
  params: FetchEntityVideosParams = {},
  signal?: AbortSignal
): Promise<EntityVideoResponse> {
  const qs = new URLSearchParams();
  if (params.language_code) {
    qs.set("language_code", params.language_code);
  }
  for (const s of params.source ?? []) {
    qs.append("source", s);
  }
  if (params.includeUnavailable) {
    qs.set("include_unavailable", "true");
  }
  if (params.limit !== undefined) {
    qs.set("limit", String(params.limit));
  }
  if (params.offset !== undefined) {
    qs.set("offset", String(params.offset));
  }
  const query = qs.toString();
  const endpoint = `/entities/${entityId}/videos${query ? `?${query}` : ""}`;
  // FR-004/FR-005: externalSignal combines with the internal timeout guard.
  return apiFetch<EntityVideoResponse>(endpoint, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
}

// ---------------------------------------------------------------------------
// Exclusion pattern types
// ---------------------------------------------------------------------------

/** Request body for POST/DELETE /api/v1/entities/{entity_id}/exclusion-patterns */
export interface ExclusionPatternRequest {
  pattern: string;
}

/** Response envelope for POST/DELETE /api/v1/entities/{entity_id}/exclusion-patterns */
export interface ExclusionPatternResponse {
  data: string[];
}

// ---------------------------------------------------------------------------
// Exclusion pattern fetchers
// ---------------------------------------------------------------------------

/**
 * Adds an exclusion pattern to a named entity.
 *
 * Exclusion patterns are phrases that should NOT trigger entity mention
 * detection. For example, entity "Peru" might exclude "New Peru" so
 * references to "New Peru" don't get flagged as a "Peru" mention.
 *
 * @param entityId - UUID of the named entity
 * @param pattern - The phrase to exclude from mention detection
 * @returns Updated array of all exclusion patterns for the entity
 * @throws ApiError with status 404 if entity not found, 409 if pattern already exists
 */
export async function addExclusionPattern(
  entityId: string,
  pattern: string
): Promise<string[]> {
  const body: ExclusionPatternRequest = { pattern };
  const res = await apiFetch<ExclusionPatternResponse>(
    `/entities/${entityId}/exclusion-patterns`,
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
  return res.data;
}

/**
 * Removes an exclusion pattern from a named entity.
 *
 * @param entityId - UUID of the named entity
 * @param pattern - The phrase to remove from the exclusion list
 * @returns Updated array of all exclusion patterns for the entity
 * @throws ApiError with status 404 if entity or pattern not found
 */
export async function removeExclusionPattern(
  entityId: string,
  pattern: string
): Promise<string[]> {
  const body: ExclusionPatternRequest = { pattern };
  const res = await apiFetch<ExclusionPatternResponse>(
    `/entities/${entityId}/exclusion-patterns`,
    {
      method: "DELETE",
      body: JSON.stringify(body),
    }
  );
  return res.data;
}

/**
 * Fetches suspected phonetic ASR variants of a named entity's name.
 *
 * @param entityId - UUID of the named entity
 * @param threshold - Optional confidence threshold (0.0–1.0)
 * @param signal - Optional AbortSignal for cancellation (FR-005)
 * @returns Array of PhoneticMatch objects
 */
export async function fetchPhoneticMatches(
  entityId: string,
  threshold?: number,
  signal?: AbortSignal
): Promise<PhoneticMatch[]> {
  const searchParams = new URLSearchParams();
  if (threshold != null) searchParams.set("threshold", String(threshold));
  const qs = searchParams.toString();
  const url = `/entities/${entityId}/phonetic-matches${qs ? `?${qs}` : ""}`;
  const response = await apiFetch<{ data: PhoneticMatch[] }>(url, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
  return response.data;
}

// ---------------------------------------------------------------------------
// Entity search types (for GET /api/v1/entities/search)
// ---------------------------------------------------------------------------

/** Result from entity autocomplete search. */
export interface EntitySearchResult {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  status: string;
  matched_alias: string | null;
  is_linked: boolean | null;
  link_sources: string[] | null;
}

/** Response envelope for GET /api/v1/entities/search */
export interface EntitySearchResponse {
  data: EntitySearchResult[];
}

// ---------------------------------------------------------------------------
// Manual association types (for POST /api/v1/videos/{video_id}/entities/{entity_id}/manual)
// ---------------------------------------------------------------------------

/** Response for POST /api/v1/videos/{video_id}/entities/{entity_id}/manual */
export interface ManualAssociationResponse {
  id: string;
  entity_id: string;
  video_id: string;
  detection_method: string;
  mention_text: string;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Entity search fetcher
// ---------------------------------------------------------------------------

/**
 * Searches entities by name/alias for autocomplete.
 *
 * @param query - Search query (min 2 chars)
 * @param videoId - Optional video ID for is_linked context
 * @param limit - Max results (default 10, max 20)
 * @param signal - Optional AbortSignal
 * @returns Array of matching entities
 */
export async function searchEntities(
  query: string,
  videoId?: string,
  limit?: number,
  signal?: AbortSignal
): Promise<EntitySearchResult[]> {
  const params = new URLSearchParams();
  params.set("q", query);
  if (videoId) params.set("video_id", videoId);
  if (limit !== undefined) params.set("limit", String(limit));
  const qs = params.toString();
  const res = await apiFetch<EntitySearchResponse>(`/entities/search?${qs}`, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
  return res.data;
}

// ---------------------------------------------------------------------------
// Manual association fetcher
// ---------------------------------------------------------------------------

/**
 * Creates a manual entity-video association.
 *
 * @param videoId - YouTube video ID
 * @param entityId - Named entity UUID
 * @returns The created manual association
 */
export async function createManualAssociation(
  videoId: string,
  entityId: string
): Promise<ManualAssociationResponse> {
  return apiFetch<ManualAssociationResponse>(
    `/videos/${videoId}/entities/${entityId}/manual`,
    { method: "POST" }
  );
}

/**
 * Deletes a manual entity-video association.
 *
 * @param videoId - YouTube video ID
 * @param entityId - Named entity UUID
 */
export async function deleteManualAssociation(
  videoId: string,
  entityId: string
): Promise<void> {
  await apiFetch(`/videos/${videoId}/entities/${entityId}/manual`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Entity-video exclusions (Feature 091 — unlink a video from an entity)
// ---------------------------------------------------------------------------

/** A video the user has hidden from an entity. */
export interface EntityVideoExclusion {
  entity_id: string;
  video_id: string;
  excluded_by: string;
  excluded_at: string;
  reason: string | null;
}

/** Data payload of POST /entities/{entity_id}/excluded-videos. */
export interface CreateEntityVideoExclusionResult {
  exclusion: EntityVideoExclusion;
  already_excluded: boolean;
}

/** Response envelope for POST /entities/{entity_id}/excluded-videos. */
export interface CreateEntityVideoExclusionResponse {
  data: CreateEntityVideoExclusionResult;
}

/** Paginated response for GET /entities/{entity_id}/excluded-videos. */
export interface EntityVideoExclusionListResponse {
  data: EntityVideoExclusion[];
  pagination: EntityPaginationMeta;
}

/** Variables for {@link createEntityVideoExclusion}. */
export interface CreateEntityVideoExclusionVariables {
  videoId: string;
  reason?: string;
}

/** Query parameters for {@link fetchEntityVideoExclusions}. */
export interface FetchEntityVideoExclusionsParams {
  limit: number;
  offset: number;
}

/** Hides a video from an entity (idempotent on the server). */
export async function createEntityVideoExclusion(
  entityId: string,
  { videoId, reason }: CreateEntityVideoExclusionVariables
): Promise<CreateEntityVideoExclusionResponse> {
  const body: { video_id: string; reason?: string } = { video_id: videoId };
  if (reason !== undefined) body.reason = reason;
  return apiFetch<CreateEntityVideoExclusionResponse>(
    `/entities/${entityId}/excluded-videos`,
    { method: "POST", body: JSON.stringify(body) }
  );
}

/** Restores a hidden video to an entity (idempotent; 204). */
export async function deleteEntityVideoExclusion(
  entityId: string,
  videoId: string
): Promise<void> {
  await apiFetch(`/entities/${entityId}/excluded-videos/${videoId}`, {
    method: "DELETE",
  });
}

/** Lists the videos hidden from an entity. */
export async function fetchEntityVideoExclusions(
  entityId: string,
  { limit, offset }: FetchEntityVideoExclusionsParams,
  signal?: AbortSignal
): Promise<EntityVideoExclusionListResponse> {
  const qs = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  return apiFetch<EntityVideoExclusionListResponse>(
    `/entities/${entityId}/excluded-videos?${qs.toString()}`,
    signal ? { externalSignal: signal } : {}
  );
}

// ---------------------------------------------------------------------------
// Duplicate check types (for GET /api/v1/entities/check-duplicate)
// ---------------------------------------------------------------------------

/** Response from GET /api/v1/entities/check-duplicate */
export interface DuplicateCheckResult {
  is_duplicate: boolean;
  existing_entity: {
    entity_id: string;
    canonical_name: string;
    entity_type: string;
    description: string | null;
  } | null;
}

// ---------------------------------------------------------------------------
// Duplicate check fetcher
// ---------------------------------------------------------------------------

/**
 * Checks whether an entity with the given name and type already exists.
 *
 * @param name - Candidate canonical name to check
 * @param type - Entity type (e.g. "person", "organization", "place")
 * @param signal - Optional AbortSignal for cancellation
 * @returns DuplicateCheckResult indicating whether a duplicate exists
 */
export async function checkEntityDuplicate(
  name: string,
  type: string,
  signal?: AbortSignal
): Promise<DuplicateCheckResult> {
  const params = new URLSearchParams({ name, type });
  return apiFetch<DuplicateCheckResult>(
    `/entities/check-duplicate?${params.toString()}`,
    {
      ...(signal !== undefined ? { externalSignal: signal } : {}),
    }
  );
}

// ---------------------------------------------------------------------------
// Classify tag types (for POST /api/v1/entities/classify)
// ---------------------------------------------------------------------------

/** Response from POST /api/v1/entities/classify */
export interface ClassifyTagResponse {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  alias_count: number;
  entity_created: boolean;
  operation_id: string;
  /**
   * Whether the resulting entity carries an approved external identifier
   * (Feature 067, US3). Only meaningful when `entity_created` is true — an
   * `approved_identifier` sent alongside a link to an existing entity is not
   * applied.
   */
  grounded: boolean;
}

// ---------------------------------------------------------------------------
// Classify tag fetcher
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Entity tags (Feature 064)
// ---------------------------------------------------------------------------

/** Outcome of attaching a canonical tag to an entity. */
export interface AddEntityTagResult {
  /** Which path the server took. It decides, not the client. */
  operation: "link" | "merge";
  operation_id: string;
  /**
   * The tag that now represents the entity. For a merge this is the
   * pre-existing tag, not the one just supplied — the entity's tag always wins.
   */
  target_normalized_form: string;
  /**
   * The target's display form. The normalized form is lower-cased, and a
   * message built from it reads as a different tag than the one shown
   * immediately above it on the page.
   */
  target_canonical_form: string;
  /** The entity's video count after the operation. */
  entity_video_count: number;
}

/**
 * Attaches a canonical tag to an entity.
 *
 * The server chooses between linking and merging from the entity's current
 * state, so the request carries only the tag. Sending an `entity_type` is not
 * possible by design: a value disagreeing with the target would be a conflict,
 * and this page has no guarantee the two agree.
 *
 * @param entityId - The entity to attach to
 * @param normalizedForm - Normalized form of the canonical tag
 * @returns Which operation ran, the surviving tag, and the resulting video count
 * @throws ApiError 404 if the entity or the tag does not exist
 * @throws ApiError 409 if the tag belongs to another entity, is already merged,
 *   or the entity holds more than one linked tag
 * @throws ApiError 422 if the tag is already the entity's own
 */
export async function addEntityTag(
  entityId: string,
  normalizedForm: string
): Promise<AddEntityTagResult> {
  const body = await apiFetch<{ data: AddEntityTagResult }>(
    `/entities/${entityId}/tags`,
    {
      method: "POST",
      body: JSON.stringify({ normalized_form: normalizedForm }),
    }
  );
  return body.data;
}

/**
 * Classifies a canonical tag, either creating a new named entity or linking
 * the tag to one that already exists.
 *
 * The two modes are mutually exclusive in their optional fields: `description`
 * and `display_name` describe an entity being created, so the backend rejects
 * either alongside `link_entity_id` rather than silently discarding it
 * (issue #183).
 *
 * @param data.normalized_form - The canonical name / normalized tag text
 * @param data.entity_type - Entity type (e.g. "person", "organization",
 *   "place"). Required when creating; optional when linking, where the target
 *   entity's own type is used. Sending a type that disagrees with the target
 *   is a 409 rather than an override — the entity owns its type.
 * @param data.description - Optional human-readable description (create only)
 * @param data.display_name - Optional entity display name, stored verbatim
 *   (no re-casing). When omitted, the backend falls back to its existing
 *   auto-derived (title-cased) name (Feature 057, FR-008/FR-009/FR-010).
 *   The tag is still matched/linked by `normalized_form` regardless of this
 *   value's casing (FR-011). Create only.
 * @param data.link_entity_id - Attach the tag to this existing entity instead
 *   of creating one (issue #183).
 * @param approvedIdentifier - A Wikidata match the user has explicitly
 *   approved to ground the entity (Feature 067, US3). Applied by the backend
 *   only when this call creates a new entity — a no-op when linking to one
 *   that already exists. Omit for an ungrounded entity; grounding is always
 *   optional and never blocks classification.
 * @returns ClassifyTagResponse with entity_id, operation metadata, and `grounded`
 * @throws ApiError with status 409 if the tag is already classified, if
 *   `entity_type` disagrees with the link target, or if the target is inactive
 * @throws ApiError with status 404 if `link_entity_id` names no entity
 */
export async function classifyTag(
  data: {
    normalized_form: string;
    entity_type?: string;
    description?: string;
    display_name?: string;
    link_entity_id?: string;
  },
  approvedIdentifier?: ApprovedIdentifier
): Promise<ClassifyTagResponse> {
  return apiFetch<ClassifyTagResponse>("/entities/classify", {
    method: "POST",
    body: JSON.stringify({
      ...data,
      ...(approvedIdentifier ? { approved_identifier: approvedIdentifier } : {}),
    }),
  });
}

// ---------------------------------------------------------------------------
// Standalone entity creation types (for POST /api/v1/entities)
// ---------------------------------------------------------------------------

/**
 * An external knowledge-base identifier a user has explicitly approved to
 * ground a new entity (Feature 067, US3). Approval is always a deliberate
 * user action — never auto-applied from a search result.
 */
export interface ApprovedIdentifier {
  source: "wikidata";
  id: string;
}

/** Request body for POST /api/v1/entities */
export interface CreateEntityRequest {
  /** Canonical name for the new entity */
  name: string;
  /** Entity type (e.g. "person", "organization", "place") */
  entity_type: string;
  /** Optional human-readable description */
  description?: string;
  /** Optional initial alias names to register alongside the entity */
  aliases?: string[];
}

/** Response from POST /api/v1/entities */
export interface CreateEntityResponse {
  entity_id: string;
  canonical_name: string;
  entity_type: string;
  description: string | null;
  alias_count: number;
  /** Whether the created entity carries an approved external identifier (Feature 067, US3). */
  grounded: boolean;
}

// ---------------------------------------------------------------------------
// Standalone entity creation fetcher
// ---------------------------------------------------------------------------

/**
 * Creates a new standalone named entity.
 *
 * Unlike `classifyTag`, this endpoint creates an entity that is not linked to
 * any canonical tag — it is for entities that exist independently of the tag
 * taxonomy (e.g. people, places, organisations mentioned in transcripts).
 *
 * @param data - Entity creation payload (name, entity_type, optional description/aliases)
 * @param approvedIdentifier - A Wikidata match the user has explicitly approved
 *   to ground the entity (Feature 067, US3). Omit for an ungrounded entity —
 *   grounding is always optional and never blocks creation.
 * @returns CreateEntityResponse with the new entity_id, summary, and `grounded` flag
 * @throws ApiError with status 409 if an entity with the same name and type already exists
 */
export async function createEntity(
  data: CreateEntityRequest,
  approvedIdentifier?: ApprovedIdentifier
): Promise<CreateEntityResponse> {
  return apiFetch<CreateEntityResponse>("/entities", {
    method: "POST",
    body: JSON.stringify({
      ...data,
      ...(approvedIdentifier ? { approved_identifier: approvedIdentifier } : {}),
    }),
  });
}

// ---------------------------------------------------------------------------
// Wikidata candidate lookup types (for GET /api/v1/entities/wikidata-candidates)
// Feature 067, US3 — grounded entity creation.
// ---------------------------------------------------------------------------

/** A single Wikidata match candidate for a proposed entity name. */
export interface WikidataCandidate {
  qid: string;
  label: string;
  description: string | null;
  instance_of: string[];
  statement_count: number;
  sitelink_count: number;
  /** True when Wikidata holds only minimal data for this item. */
  is_stub: boolean;
  /**
   * Tri-state type corroboration (#271): `true` = Wikidata `instance_of`
   * corroborates the searched entity type; `false` = a corroboration set exists
   * but does not match (a genuine "type may differ"); `null` = no corroboration
   * set for this type, so it can't be auto-verified — render as neutral/absent,
   * never as "type may differ".
   */
  type_matches: boolean | null;
  /**
   * Entity type suggested from this candidate's own Wikidata `instance_of`
   * (Feature 098), or `null` when undeterminable. A default only — never forced.
   */
  suggested_entity_type: string | null;
}

/**
 * Payload of the Wikidata candidate lookup. `unavailable: true` means the
 * lookup itself failed or timed out (a soft failure) — distinct from
 * `candidates: []` with `unavailable: false`, which means the lookup
 * succeeded but found no match. Callers must message these two cases
 * differently; neither should block entity creation.
 */
export interface WikidataCandidatesData {
  /** Ranked shortlist for this page, already capped by the backend (≤ `limit`). */
  candidates: WikidataCandidate[];
  unavailable: boolean;
}

/** Response envelope for GET /api/v1/entities/wikidata-candidates */
export interface WikidataCandidatesResponse {
  data: WikidataCandidatesData;
}

/**
 * Payload of a single-QID Wikidata lookup. Mirrors the list endpoint's
 * `unavailable` semantics: `candidate: null, unavailable: false` means the
 * QID is malformed/unknown (a benign "no such item"); `unavailable: true`
 * means the lookup itself failed or timed out.
 */
export interface WikidataCandidateByQidData {
  candidate: WikidataCandidate | null;
  unavailable: boolean;
}

/** Response envelope for GET /api/v1/entities/wikidata-candidates/{qid} */
export interface WikidataCandidateByQidResponse {
  data: WikidataCandidateByQidData;
}

// ---------------------------------------------------------------------------
// Wikidata candidate lookup fetchers
// ---------------------------------------------------------------------------

/**
 * Looks up a page of ranked Wikidata candidates for a proposed entity name
 * and type, so a user can optionally ground a new entity to an external
 * identifier before creating it.
 *
 * @param name - Proposed canonical name to search for
 * @param entityType - Entity type (e.g. "person", "organization", "place")
 * @param limit - Max candidates to return per page (backend default 7)
 * @param signal - Optional AbortSignal for cancellation
 * @param offset - Page offset into the ranked results (for "Show more"); omitted from the
 *   request when 0, mirroring the backend's default
 * @returns Ranked candidates for this page and whether the lookup itself failed
 */
export async function fetchWikidataCandidates(
  name: string,
  entityType: string | undefined,
  limit = 7,
  signal?: AbortSignal,
  offset = 0
): Promise<WikidataCandidatesData> {
  const params = new URLSearchParams({
    name,
    limit: String(limit),
  });
  if (entityType !== undefined && entityType !== "") {
    params.set("entity_type", entityType);
  }
  if (offset > 0) {
    params.set("offset", String(offset));
  }
  const res = await apiFetch<WikidataCandidatesResponse>(
    `/entities/wikidata-candidates?${params.toString()}`,
    {
      ...(signal !== undefined ? { externalSignal: signal } : {}),
    }
  );
  return res.data;
}

/**
 * Resolves a single pasted Wikidata QID to a grounding candidate — the
 * manual fallback for a match that ranks below the paged shortlist.
 *
 * @param qid - Wikidata QID, e.g. "Q42"
 * @param entityType - Entity type (e.g. "person", "organization", "place")
 * @param signal - Optional AbortSignal for cancellation
 * @returns The resolved candidate (or null) and whether the lookup itself failed
 */
export async function fetchWikidataCandidateByQid(
  qid: string,
  entityType: string | undefined,
  signal?: AbortSignal
): Promise<WikidataCandidateByQidData> {
  const params = new URLSearchParams();
  if (entityType !== undefined && entityType !== "") {
    params.set("entity_type", entityType);
  }
  const res = await apiFetch<WikidataCandidateByQidResponse>(
    `/entities/wikidata-candidates/${encodeURIComponent(qid)}?${params.toString()}`,
    {
      ...(signal !== undefined ? { externalSignal: signal } : {}),
    }
  );
  return res.data;
}

// ---------------------------------------------------------------------------
// Entity scan types (for POST /api/v1/entities/{entity_id}/scan
//                    and POST /api/v1/videos/{video_id}/scan-entities)
// ---------------------------------------------------------------------------

/** Optional parameters shared by both entity-scan endpoints. */
export interface ScanRequest {
  /** BCP-47 language code to restrict scan to a single transcript language. */
  language_code?: string;
  /** Restrict scan to mentions of a specific entity type (e.g. "person"). */
  entity_type?: string;
  /** When true, report what would be found without persisting any mentions. */
  dry_run?: boolean;
  /** When true, re-scan segments that already have recorded mentions. */
  full_rescan?: boolean;
  /**
   * Scan source types to include. Valid values: "transcript", "title",
   * "description". Defaults to ["transcript"] when omitted.
   * "tag" is not a valid scan source (tag associations are query-time only).
   */
  sources?: string[];
}

/** Aggregate statistics returned by a completed entity scan. */
export interface ScanResultData {
  segments_scanned: number;
  mentions_found: number;
  mentions_skipped: number;
  unique_entities: number;
  unique_videos: number;
  duration_seconds: number;
  dry_run: boolean;
  /** Batches of text left unscanned; their mentions are as before the scan. */
  failed_batches: number;
}

/** Response envelope for entity scan endpoints. */
export interface ScanResultResponse {
  data: ScanResultData;
}

// ---------------------------------------------------------------------------
// Scan job types (for the async fire-and-poll scan flow)
//
// Scan endpoints now launch a background job (202) instead of blocking for
// the scan's full duration (which can exceed the client request timeout on
// large corpora). Callers poll the target's latest scan until it reaches a
// terminal status.
// ---------------------------------------------------------------------------

/** What a scan job targets. */
export type ScanJobKind = "entity" | "video";

/** Lifecycle status of an asynchronous scan job. */
export type ScanJobStatus = "running" | "succeeded" | "failed";

/**
 * State of an asynchronous entity-mention scan job, as returned both when a
 * scan is launched (202) and when its target's latest scan is looked up.
 *
 * Jobs are tracked in an in-memory registry on the backend — ephemeral, does
 * not survive a server restart.
 */
export interface ScanJob {
  job_id: string;
  kind: ScanJobKind;
  /** Entity UUID or video ID being scanned. */
  target_id: string;
  status: ScanJobStatus;
  /** Scan metrics, populated once the job has succeeded. */
  result: ScanResultData | null;
  /** Error message if the job failed. */
  error: string | null;
  started_at: string;
  /** When the job reached a terminal state, if it has. */
  finished_at: string | null;
}

/** Response envelope for scan-job launch (202) and status endpoints. */
export interface ScanJobResponse {
  data: ScanJob;
}

// ---------------------------------------------------------------------------
// Entity scan fetchers
// ---------------------------------------------------------------------------

/**
 * Launches an asynchronous transcript scan for a single named entity across
 * all videos.
 *
 * The backend runs the scan as a background job and returns immediately
 * (202) with the job's initial "running" state. Poll `getLatestEntityScan`
 * for progress and the final result.
 *
 * @param entityId - UUID of the named entity to scan for
 * @param options - Optional scan parameters (language filter, dry_run, full_rescan)
 * @returns The newly created ScanJob (status "running")
 * @throws ApiError with status 404 if the entity is not found, 409 if a scan
 *   is already in progress for this entity
 */
export async function scanEntity(
  entityId: string,
  options?: ScanRequest
): Promise<ScanJob> {
  const res = await apiFetch<ScanJobResponse>(`/entities/${entityId}/scan`, {
    method: "POST",
    body: JSON.stringify(options ?? {}),
  });
  return res.data;
}

/**
 * Launches an asynchronous entity scan across all known entities for a
 * single video's transcripts.
 *
 * The backend runs the scan as a background job and returns immediately
 * (202) with the job's initial "running" state. Poll `getLatestVideoScan`
 * for progress and the final result.
 *
 * @param videoId - YouTube video ID whose transcripts should be scanned
 * @param options - Optional scan parameters (language filter, dry_run, full_rescan)
 * @returns The newly created ScanJob (status "running")
 * @throws ApiError with status 404 if the video is not found, 409 if a scan
 *   is already in progress for this video
 */
export async function scanVideoEntities(
  videoId: string,
  options?: ScanRequest
): Promise<ScanJob> {
  const res = await apiFetch<ScanJobResponse>(
    `/videos/${videoId}/scan-entities`,
    {
      method: "POST",
      body: JSON.stringify(options ?? {}),
    }
  );
  return res.data;
}

async function getLatestScan(
  path: string,
  signal?: AbortSignal
): Promise<ScanJob | null> {
  const res = await apiFetch<{ data: ScanJob | null }>(path, {
    ...(signal !== undefined ? { externalSignal: signal } : {}),
  });
  return res.data;
}

/**
 * Fetches the most recently started scan of an entity, running or finished.
 * Null if the server knows of none (none run, or restarted since).
 */
export function getLatestEntityScan(
  entityId: string,
  signal?: AbortSignal
): Promise<ScanJob | null> {
  return getLatestScan(`/entities/${entityId}/scan`, signal);
}

/** The same for a video. */
export function getLatestVideoScan(
  videoId: string,
  signal?: AbortSignal
): Promise<ScanJob | null> {
  return getLatestScan(`/videos/${videoId}/scan-entities`, signal);
}

// ---------------------------------------------------------------------------
// Appears-with panel (Feature 062, US3)
// ---------------------------------------------------------------------------

/** An entity sharing videos with the subject entity. */
export interface CooccurringEntity {
  entity_id: string;
  entity_type: string;
  canonical_name: string;
  /**
   * Distinct videos in which both entities have a qualifying mention.
   *
   * Equals the videos list's `pagination.total` for the same pair under the
   * same evidence scope (FR-024b) — so the number shown here and the number
   * landed on after clicking are the same number.
   */
  shared_video_count: number;
}

/**
 * Fetch the entities co-occurring with a subject entity.
 *
 * @param entityId - UUID of the subject entity
 * @param limit - Maximum partners to return (server-bounded)
 * @param minEvidence - Evidence scope; must match the surrounding view's
 * @param signal - Abort signal, so a scope change discards an in-flight result
 */
export async function fetchCooccurringEntities(
  entityId: string,
  limit: number,
  minEvidence?: "transcript",
  signal?: AbortSignal
): Promise<CooccurringEntity[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (minEvidence) params.set("min_evidence", minEvidence);
  const res = await apiFetch<{ data: CooccurringEntity[] }>(
    `/entities/${entityId}/co-occurring?${params.toString()}`,
    signal ? { externalSignal: signal } : {}
  );
  return res.data;
}

/** An entity sharing one or more Wikipedia categories with the subject. */
export interface SharedCategoryNeighbour {
  entity_id: string;
  entity_type: string;
  canonical_name: string;
  /** Categories shared with the subject (id links to the category page). */
  shared_categories: { id: string; name: string }[];
  shared_category_count: number;
}

/**
 * Fetch entities sharing categories with a subject entity, in server order
 * (already ranked; callers must not re-sort).
 *
 * @param entityId - UUID of the subject entity
 * @param limit - Maximum neighbours to return (server-bounded)
 * @param offset - Pagination offset
 * @param signal - Abort signal
 */
export async function fetchSharedCategoryNeighbours(
  entityId: string,
  limit: number,
  offset: number = 0,
  signal?: AbortSignal
): Promise<SharedCategoryNeighbour[]> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const res = await apiFetch<{ data: SharedCategoryNeighbour[] }>(
    `/entities/${entityId}/shared-categories?${params.toString()}`,
    signal ? { externalSignal: signal } : {}
  );
  return res.data;
}

/** A Wikipedia category whose only active member is the subject entity. */
export interface DistinctiveCategory {
  id: string;
  name: string;
}

/**
 * Fetch the categories the subject entity is the sole active member of
 * (Feature 089) — the complement of shared categories.
 *
 * @param entityId - UUID of the subject entity
 * @param limit - Maximum categories to return (server max 200)
 * @param offset - Pagination offset
 * @param signal - Abort signal
 */
export async function fetchDistinctiveCategories(
  entityId: string,
  limit: number,
  offset: number = 0,
  signal?: AbortSignal
): Promise<DistinctiveCategory[]> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const res = await apiFetch<{ data: DistinctiveCategory[] }>(
    `/entities/${entityId}/distinctive-categories?${params.toString()}`,
    signal ? { externalSignal: signal } : {}
  );
  return res.data;
}

/** A Wikipedia category an entity belongs to, with its active member count. */
export interface EntityCategoryWithCount {
  id: string;
  name: string;
  member_count: number;
}

/**
 * Fetch every category the entity belongs to (Feature 090), ordered by
 * member count ascending (most specific first).
 *
 * @param entityId - UUID of the subject entity
 * @param limit - Maximum categories to return (server max 200)
 * @param offset - Pagination offset
 * @param signal - Abort signal
 */
export async function fetchEntityCategories(
  entityId: string,
  limit: number,
  offset: number = 0,
  signal?: AbortSignal
): Promise<EntityCategoryWithCount[]> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  const res = await apiFetch<{ data: EntityCategoryWithCount[] }>(
    `/entities/${entityId}/categories?${params.toString()}`,
    signal ? { externalSignal: signal } : {}
  );
  return res.data;
}

/** An entity that references the subject through a Wikidata relation. */
export interface ReferencedByEntity {
  entity_id: string;
  entity_type: string;
  canonical_name: string;
  /** Resolved instance_of labels of this entity (de-duplicated; [] if absent) — Feature 088 type filter. */
  instance_of: string[];
}

/** Referencing entities grouped by relationship (Feature 087). */
export interface ReferencedByGroup {
  key: string;
  /** Backend-supplied specific relationship label. */
  label: string;
  /** Backend-supplied Wikidata-attributed phrasing; must be shown with the group. */
  attribution: string;
  members: ReferencedByEntity[];
  /** Total referencing entities in the group (may exceed `members.length`). */
  member_count: number;
}

/**
 * Fetch the entities that reference a subject entity, grouped by relationship.
 * Not paginated; the backend returns all groups.
 *
 * @param entityId - UUID of the subject entity
 * @param signal - Abort signal
 */
export async function fetchReferencedBy(
  entityId: string,
  signal?: AbortSignal
): Promise<ReferencedByGroup[]> {
  const res = await apiFetch<{ data: ReferencedByGroup[] }>(
    `/entities/${entityId}/referenced-by`,
    signal ? { externalSignal: signal } : {}
  );
  return res.data;
}

/** A canonical tag folded into the entity's tag by a curator's merge. */
export interface MergedTagSummary {
  canonical_form: string;
  normalized_form: string;
  /**
   * Videos this tag held **when it was merged** — frozen, not live, and not
   * additive with the parent's count since the sets may overlap.
   */
  contributed_video_count: number;
  /** null means it cannot be un-merged from the interface. */
  operation_id: string | null;
  /** >1 means reversing that merge restores other tags too. */
  operation_source_count: number;
}

/** A canonical tag that represents the entity. */
export interface LinkedTagSummary {
  canonical_form: string;
  normalized_form: string;
  video_count: number;
  alias_count: number;
  merged_tags: MergedTagSummary[];
}

/** The tags representing an entity. */
export interface EntityTagsResult {
  /**
   * Normally exactly one. Empty means no tag is linked — itself the signal
   * that the entity's video count omits every tag-associated video.
   */
  linked_tags: LinkedTagSummary[];
  /** True when more than one tag is linked: a legacy state needing repair. */
  needs_attention: boolean;
}

/**
 * Fetches the tags representing an entity, each with what it has absorbed.
 *
 * @param entityId - The entity to inspect
 * @returns Linked tags and whether the entity needs attention
 * @throws ApiError 404 if the entity does not exist
 */
export async function fetchEntityTags(
  entityId: string
): Promise<EntityTagsResult> {
  const body = await apiFetch<{ data: EntityTagsResult }>(
    `/entities/${entityId}/tags`
  );
  return body.data;
}

/** Tags restored by reversing a merge. */
export interface UnMergeResult {
  restored: string[];
  operation_id: string;
}

/**
 * Reverses the merge that folded a tag into the entity's tag.
 *
 * Reverses the whole operation, so a merge that folded several tags restores
 * all of them — which is why `confirmMultiSource` exists. The server refuses
 * with 409 and names every tag that would return until it is set.
 *
 * @param entityId - The entity whose tag absorbed this one
 * @param normalizedForm - The merged tag to restore
 * @param confirmMultiSource - Acknowledge a multi-tag reversal
 * @throws ApiError 409 when confirmation is required, or already reversed
 * @throws ApiError 404 if no live merge for that tag exists on this entity
 */
export async function unMergeEntityTag(
  entityId: string,
  normalizedForm: string,
  confirmMultiSource = false
): Promise<UnMergeResult> {
  const body = await apiFetch<{ data: UnMergeResult }>(
    `/entities/${entityId}/tags/${encodeURIComponent(normalizedForm)}/un-merge`,
    {
      method: "POST",
      body: JSON.stringify({ confirm_multi_source: confirmMultiSource }),
    }
  );
  return body.data;
}

/**
 * Stops a tag representing an entity. The tag itself is untouched.
 *
 * @param entityId - The entity to detach from
 * @param normalizedForm - The linked tag
 * @throws ApiError 409 if tags are merged into it and must be un-merged first
 */
export async function unlinkEntityTag(
  entityId: string,
  normalizedForm: string
): Promise<{ unlinked: string }> {
  const body = await apiFetch<{ data: { unlinked: string } }>(
    `/entities/${entityId}/tags/${encodeURIComponent(normalizedForm)}`,
    { method: "DELETE" }
  );
  return body.data;
}

// ---------------------------------------------------------------------------
// Wikidata entity map (Feature 079, US3 — resolve relation QIDs to local
// entities so a relation property value, e.g. `spouse`, can link to that
// entity's own detail page when one already exists locally).
// ---------------------------------------------------------------------------

/** A local entity matched to a Wikidata QID via `/entities/wikidata-map`. */
export interface WikidataEntityMapEntry {
  entity_id: string;
  canonical_name: string;
}

/** Response envelope for GET /api/v1/entities/wikidata-map */
export interface WikidataEntityMapResponse {
  data: Record<string, WikidataEntityMapEntry>;
}

/**
 * Resolves a set of Wikidata QIDs to local named entities.
 *
 * Only matched QIDs are present as keys in the result — an unmatched QID is
 * simply absent, not present with a null/undefined value.
 *
 * @param qids - Wikidata QIDs to resolve, e.g. ["Q42", "Q123"]
 * @param signal - Optional AbortSignal for cancellation
 * @returns Map of QID -> matched local entity (unmatched QIDs omitted)
 */
export async function fetchWikidataEntityMap(
  qids: string[],
  signal?: AbortSignal
): Promise<Record<string, WikidataEntityMapEntry>> {
  const params = new URLSearchParams({ qids: qids.join("|") });
  const res = await apiFetch<WikidataEntityMapResponse>(
    `/entities/wikidata-map?${params.toString()}`,
    {
      ...(signal !== undefined ? { externalSignal: signal } : {}),
    }
  );
  return res.data;
}

// ---------------------------------------------------------------------------
// Entity portrait image (Feature 079, US3)
// ---------------------------------------------------------------------------

/**
 * Builds the same-origin proxy URL for an entity's portrait image, mirroring
 * the existing channel/video thumbnail proxy pattern (Feature 026). The
 * image is served directly from this URL — no separate fetch/blob handling
 * is needed, just use it as an `<img src>`.
 *
 * When `version` is given (the image property's `set_at` timestamp) it is
 * appended as a `?v=` cache-buster. This changes the URL only when the image
 * is (re-)enriched, so the backend's 7-day immutable cache still applies, while
 * a fresh enrichment — or an escape from a stale placeholder the browser cached
 * during an upstream rate-limit blip — forces the browser to re-request rather
 * than reuse a pinned response for the bare URL.
 *
 * @param entityId - UUID of the named entity
 * @param version - optional cache-buster (the entity's `image.version`)
 * @returns URL for GET /api/v1/images/entities/{entityId}
 */
export function entityImageUrl(entityId: string, version?: string): string {
  const base = `${API_BASE_URL}/images/entities/${entityId}`;
  return version ? `${base}?v=${encodeURIComponent(version)}` : base;
}

/** Uploads (or replaces) the entity's manual image (multipart, field `file`). */
export async function uploadEntityImage(
  entityId: string,
  file: File
): Promise<EntityImageState> {
  const body = new FormData();
  body.append("file", file);
  return apiFetch<EntityImageState>(`/entities/${entityId}/image`, {
    method: "POST",
    body,
  });
}

/** Switches which image source the entity portrait uses (Feature 092). */
export async function setEntityImageSource(
  entityId: string,
  source: EntityImageState["source"]
): Promise<EntityImageState> {
  return apiFetch<EntityImageState>(`/entities/${entityId}/image/source`, {
    method: "PATCH",
    body: JSON.stringify({ source }),
  });
}

/** Removes the entity's manual image, reverting to the Wikidata image (204). */
export async function removeEntityImage(entityId: string): Promise<void> {
  await apiFetch<void>(`/entities/${entityId}/image`, { method: "DELETE" });
}

// ---------------------------------------------------------------------------
// Social profile URL patterns (Feature 079, US3)
// ---------------------------------------------------------------------------

/**
 * Builds a profile URL from a social/web property key and its handle value,
 * per the fixed per-platform URL patterns Feature 079 defines.
 *
 * `mastodon_address` holds a `user@server` address rather than a bare handle;
 * a value missing the "@" separator is treated as malformed and returns
 * null rather than a broken URL.
 *
 * @param key - Property key, e.g. "x_username"
 * @param handle - The block's handle/value, e.g. "openai" or "user@mastodon.social"
 * @returns The profile URL, or null when the key is unknown or the value is malformed
 */
export function socialProfileUrl(key: string, handle: string): string | null {
  switch (key) {
    case "x_username":
      return `https://x.com/${handle}`;
    case "instagram_username":
      return `https://instagram.com/${handle}`;
    case "youtube_channel_id":
      return `https://www.youtube.com/channel/${handle}`;
    case "facebook_id":
      return `https://www.facebook.com/${handle}`;
    case "tiktok_username":
      return `https://www.tiktok.com/@${handle}`;
    case "mastodon_address": {
      const atIndex = handle.indexOf("@");
      if (atIndex <= 0 || atIndex === handle.length - 1) return null;
      const user = handle.slice(0, atIndex);
      const server = handle.slice(atIndex + 1);
      return `https://${server}/@${user}`;
    }
    case "official_website":
      return handle;
    default:
      return null;
  }
}
