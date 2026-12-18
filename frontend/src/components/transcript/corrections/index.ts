/**
 * Barrel export for correction sub-components (Feature 035).
 * Components are added as they are implemented in subsequent phases.
 */

// Phase 3: Segment badge
export { CorrectionBadge } from "./CorrectionBadge";

// Phase 5: Edit form
export { SegmentEditForm } from "./SegmentEditForm";

// Phase 6: Revert confirmation
export { RevertConfirmation, revertQuestion } from "./RevertConfirmation";
export type { RevertConfirmationView } from "./RevertConfirmation";

// Phase 7: History panel
export { CorrectionHistoryPanel } from "./CorrectionHistoryPanel";
