/**
 * Video data types for the Chronovista frontend.
 * These types match the backend API response schemas.
 */

/**
 * Summary of transcript availability for a video.
 */
export interface TranscriptSummary {
  /** Number of available transcripts */
  count: number;
  /** List of available language codes */
  languages: string[];
  /** Whether any transcript is manually created (not auto-generated) */
  has_manual: boolean;
  /** Whether any segment in the video has an active correction (Feature 035) */
  has_corrections: boolean;
}

/**
 * Summary of a topic associated with a video.
 * Provides minimal topic information for video list displays.
 */
export interface TopicSummary {
  /** YouTube topic ID (/m/xxx format) */
  topic_id: string;
  /** Human-readable topic name */
  name: string;
  /** Hierarchy path (e.g., "Arts > Music") - null for top-level */
  parent_path: string | null;
}

/**
 * Video item as returned by the list API endpoint.
 */
/**
 * One required entity's evidence within a qualifying video (Feature 062).
 */
export interface VideoEntityMatch {
  /** Named entity UUID. */
  entity_id: string;
  /** Entity type, carried so the badge renders without a second lookup. */
  entity_type: string;
  /** Canonical display name. */
  canonical_name: string;
  /** Qualifying mentions of this entity in this video. */
  mention_count: number;
  /**
   * Earliest transcript position in seconds, or null when the entity appears
   * only in the title or description — those have no segment and therefore
   * no time. Null must render as absent, never as 0:00.
   */
  first_timestamp: number | null;
}

export interface VideoListItem {
  /** 11-character YouTube video ID */
  video_id: string;
  /** Video title */
  title: string;
  /** Channel ID (may be null for deleted channels) */
  channel_id: string | null;
  /** Channel display name (may be null for deleted channels) */
  channel_title: string | null;
  /** ISO 8601 datetime string of upload date */
  upload_date: string;
  /** Video duration in seconds */
  duration: number;
  /** View count (may be null if not available) */
  view_count: number | null;
  /** Transcript availability summary */
  transcript_summary: TranscriptSummary;
  /** Video tags */
  tags: string[];
  /** YouTube category ID */
  category_id: string | null;
  /** Human-readable category name */
  category_name: string | null;
  /**
   * Per-required-entity evidence (Feature 062).
   *
   * Null when no entity filter of either kind is active, so pre-existing
   * callers see an unchanged shape. Present and EMPTY for an exclusion-only
   * filter, which IS an active filter. Otherwise one element per required
   * entity.
   */
  entity_matches?: VideoEntityMatch[] | null;
  /** Qualifying mentions summed across required entities; the relevance key. */
  total_mentions?: number | null;
  /** Associated topics with hierarchy */
  topics: TopicSummary[];
  /** Content availability status */
  availability_status: string;
  /** ISO 8601 datetime when video was recovered (null if not recovered) */
  recovered_at: string | null;
  /** Source of recovery data (e.g., "wayback_machine", null if not recovered) */
  recovery_source: string | null;
}

/**
 * Extended video information for the detail page.
 */
export interface VideoDetail {
  /** 11-character YouTube video ID */
  video_id: string;
  /** Video title */
  title: string;
  /** Full description text */
  description: string;
  /** YouTube channel ID (24 chars, may be null for deleted channels) */
  channel_id: string | null;
  /** Channel display name (may be null for deleted channels) */
  channel_title: string | null;
  /** ISO 8601 datetime string of upload date */
  upload_date: string;
  /** Video duration in seconds */
  duration: number;
  /** View count (may be null if hidden) */
  view_count: number | null;
  /** Like count (may be null if hidden) */
  like_count: number | null;
  /** Comment count (may be null if disabled) */
  comment_count: number | null;
  /** Video tags */
  tags: string[];
  /** YouTube category ID */
  category_id: string | null;
  /** Human-readable category name */
  category_name: string | null;
  /** Associated topics with hierarchy */
  topics: TopicSummary[];
  /** BCP-47 language code for default language */
  default_language: string | null;
  /** COPPA compliance flag */
  made_for_kids: boolean;
  /** Transcript availability summary */
  transcript_summary: TranscriptSummary;
  /** Content availability status */
  availability_status: string;
  /** Alternative URL for deleted/unavailable content */
  alternative_url: string | null;
  /** ISO 8601 datetime when video was recovered (null if not recovered) */
  recovered_at: string | null;
  /** Source of recovery data (e.g., "wayback_machine", null if not recovered) */
  recovery_source: string | null;
}

/**
 * Pagination metadata for list responses.
 */
export interface PaginationInfo {
  /** Total number of items available */
  total: number;
  /** Number of items per page */
  limit: number;
  /** Current offset in the result set */
  offset: number;
  /** Whether more items are available */
  has_more: boolean;
}

/**
 * Response from the videos list API endpoint.
 */
export interface VideoListResponse {
  /** Array of video items */
  data: VideoListItem[];
  /** Pagination metadata (null if pagination not supported) */
  pagination: PaginationInfo | null;
}

/**
 * Response from the video detail API endpoint.
 */
export interface VideoDetailResponse {
  /** Video detail data */
  data: VideoDetail;
}

/**
 * Error types for categorizing API failures.
 *
 * - "auth"    — HTTP 401 Unauthorized or 403 Forbidden (FR-001)
 * - "network" — fetch TypeError (no response from server)
 * - "timeout" — AbortError due to request timeout
 * - "server"  — HTTP 5xx or other non-auth 4xx responses
 * - "unknown" — unclassified errors
 */
export type ApiErrorType = "auth" | "network" | "timeout" | "server" | "unknown";

/**
 * Structured API error with type classification.
 */
export interface ApiError {
  type: ApiErrorType;
  message: string;
  status?: number | undefined;
  /**
   * Server-supplied explanation from the RFC 7807 problem-details body.
   *
   * The generic `message` above is keyed off the error TYPE and cannot name
   * what actually went wrong. When the API rejects a request for a reason the
   * user can act on — an entity id it does not recognise, a limit it exceeded
   * — that reason arrives here, so the UI can present a recoverable state
   * rather than a dead end (Feature 062, FR-016a).
   */
  detail?: string | undefined;
  /** Machine-readable `code` from the RFC 7807 body, when the API supplies one. */
  code?: string | undefined;
}
