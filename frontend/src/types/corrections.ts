/**
 * Correction domain types for the inline correction UI (Feature 035).
 * These types match the backend API response schemas for correction functionality.
 */

export type CorrectionType =
  | "spelling"
  | "proper_noun"
  | "context_correction"
  | "word_boundary"
  | "formatting"
  | "profanity_fix"
  | "other";

export const CORRECTION_TYPE_LABELS: Record<CorrectionType, string> = {
  spelling: "Spelling",
  proper_noun: "Proper Noun",
  context_correction: "Context Correction",
  word_boundary: "Word Boundary",
  formatting: "Formatting",
  profanity_fix: "Profanity Restoration",
  other: "Other",
};

export const CORRECTION_TYPE_DESCRIPTIONS: Record<CorrectionType, string> = {
  spelling: "Non-name orthographic errors (typos, misspellings of common words)",
  proper_noun: "Names of people, places, or organizations that ASR misrecognized",
  context_correction: "Right sound, wrong word — ASR picked a valid word that doesn't fit the context",
  word_boundary: "Run-together words or wrongly split compounds (e.g., 'alotof' → 'a lot of')",
  formatting: "Punctuation, capitalization, or spacing corrections",
  profanity_fix: "ASR garbled or censored profanity that needs restoration",
  other: "Corrections that don't fit other categories",
};

export const DEFAULT_CORRECTION_TYPE: CorrectionType = "proper_noun";

export interface CorrectionSubmitRequest {
  corrected_text: string;
  correction_type: CorrectionType;
  correction_note: string | null;
  // corrected_by_user_id intentionally omitted — backend defaults to null.
  // See Non-Goals: "Correction author display" (no auth UI exists).
}

export interface CorrectionAuditRecord {
  id: string; // UUID
  video_id: string;
  language_code: string;
  segment_id: number | null;
  correction_type: CorrectionType | "revert";
  original_text: string;
  corrected_text: string;
  correction_note: string | null;
  corrected_by_user_id: string | null;
  corrected_at: string; // ISO 8601 datetime
  version_number: number;
  /** On a revert record: the id of the correction it undid; otherwise null (Feature 125). */
  reverts_correction_id: string | null;
  /**
   * True when this correction has been undone. Computed by the server over the
   * whole history, so it reads the same on every page. Always false on a revert record.
   */
  undone: boolean;
}

/**
 * `correction_note` of a history-repair record (a revert written by
 * `chronovista corrections repair-history`).
 * Mirrors backend REPAIR_NOTE in src/chronovista/models/enums.py — keep in sync.
 */
export const HISTORY_REPAIR_NOTE = "history-repair (#431)";

/**
 * The one decision of what state a segment is in (Feature 126, FR-001).
 *
 * - `"corrected"`: a correction is in effect now (`hasCorrection`).
 * - `"reverted"`: none is in effect but the segment has history (invariant T8:
 *   every correction was undone, so it reads its original text).
 * - `null`: never touched.
 *
 * `hasCorrection` wins over the count, so a segment can never be both.
 */
export function segmentCorrectionState(
  hasCorrection: boolean,
  correctionCount: number
): "corrected" | "reverted" | null {
  if (hasCorrection) return "corrected";
  return correctionCount > 0 ? "reverted" : null;
}

/** Where a revert would land (Feature 125, FR-008). */
export type RevertTargetKind = "previous_correction" | "original";

export interface RevertPreview {
  target: RevertTargetKind;
  /** What the segment will read after the revert */
  text: string;
}

export interface RevertPreviewResponse {
  data: RevertPreview;
}

export interface SegmentCorrectionState {
  has_correction: boolean;
  effective_text: string;
}

export interface CorrectionSubmitResponse {
  correction: CorrectionAuditRecord;
  segment_state: SegmentCorrectionState;
}

// Same shape as CorrectionSubmitResponse
export type CorrectionRevertResponse = CorrectionSubmitResponse;

/**
 * Named alias for the correction history endpoint response.
 * Structurally identical to ApiResponseEnvelope&lt;CorrectionAuditRecord[]&gt;.
 * Using a named type improves readability in hook signatures.
 */
export type CorrectionHistoryResponse = {
  data: CorrectionAuditRecord[];
  pagination: {
    total: number;
    offset: number;
    limit: number;
    has_more: boolean;
  };
};

// --- State Types ---

export type SegmentEditState =
  | { mode: "read" }
  | { mode: "editing"; segmentId: number }
  | { mode: "confirming-revert"; segmentId: number }
  | { mode: "history"; segmentId: number };

export interface SegmentEditFormState {
  text: string;
  correctionType: CorrectionType;
  correctionNote: string;
  validationError: string | null;
}

// --- Feature 046: Correction Intelligence Frontend ---

/** Past batch correction operation for the Batch History panel. */
export interface BatchSummary {
  batch_id: string;
  correction_count: number;
  corrected_by_user_id: string;
  pattern: string;
  replacement: string;
  batch_timestamp: string; // ISO 8601
}

/** Recurring ASR error identified by word-level diff analysis. */
export interface DiffErrorPattern {
  error_token: string;
  canonical_form: string;
  frequency: number;
  remaining_matches: number;
  remaining_matches_capped: boolean;
  entity_id: string | null;
  entity_name: string | null;
}

/** Adjacent segment pair with ASR error spanning the boundary. */
export interface CrossSegmentCandidate {
  segment_n_id: number;
  segment_n_text: string;
  segment_n1_id: number;
  segment_n1_text: string;
  proposed_correction: string;
  source_pattern: string;
  confidence: number;
  is_partially_corrected: boolean;
  video_id: string;
  discovery_source: "entity_alias" | "correction_pattern";
}

/** Suspected phonetic ASR variant of an entity name. */
export interface PhoneticMatch {
  original_text: string;
  proposed_correction: string;
  confidence: number;
  evidence_description: string;
  video_id: string;
  segment_id: number;
  video_title: string | null;
}
