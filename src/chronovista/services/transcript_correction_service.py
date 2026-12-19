"""
Transcript correction service for applying and auditing corrections.

Orchestrates the apply_correction workflow: validates the segment, creates
an append-only audit record, updates the segment's corrected text, and
updates transcript-level correction metadata.  All mutations use
``session.flush()`` only — the caller owns the transaction lifecycle
(same flush-only pattern as ``TagManagementService``).

Feature 033 — Transcript Corrections Audit
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import TranscriptCorrection as TranscriptCorrectionDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.transcript_rules import (
    CorrectionUndoState,
    RevertTarget,
    RevertTargetKind,
    UndoRecord,
    correction_undo_state,
    language_codes_equal,
    segment_agrees_with_history,
    segment_effective_text,
)
from chronovista.exceptions import (
    CorrectionHistoryNeedsRepairError,
    SegmentTranscriptMismatchError,
    SegmentTranscriptMissingError,
)
from chronovista.models.enums import (
    REPAIR_NOTE,
    SCAN_DETECTION_METHODS,
    BatchRevertOutcome,
    CorrectionType,
)
from chronovista.models.transcript_correction import (
    HistoryRepairReport,
    TranscriptCorrectionCreate,
)
from chronovista.repositories.entity_mention_repository import (
    EntityMentionRepository,
    MentionMove,
    MentionRelabel,
    MentionSpan,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.transcript_correction_repository import (
    ID_CHUNK,
    TranscriptCorrectionRepository,
)
from chronovista.repositories.transcript_segment_repository import (
    TranscriptSegmentRepository,
)
from chronovista.repositories.video_transcript_repository import (
    VideoTranscriptRepository,
)
from chronovista.services.mention_offset_rebase import TextEdit, word_bounded
from chronovista.services.transcript_text_index import TranscriptTextIndex
from chronovista.utils.text import normalize_segment_text

if TYPE_CHECKING:
    from chronovista.services.entity_mention_scan_service import (
        EntityMentionScanService,
        TextMatch,
    )

logger = logging.getLogger(__name__)


class TranscriptCorrectionService:
    """
    Service for applying transcript corrections with full audit trail.

    All operations follow the flush-only pattern: ``session.flush()`` is
    called after each mutation step, but ``session.commit()`` and
    ``session.rollback()`` are never called.  The caller is responsible
    for managing the transaction lifecycle.

    Parameters
    ----------
    correction_repo : TranscriptCorrectionRepository
        Repository for transcript correction audit records.
    segment_repo : TranscriptSegmentRepository
        Repository for transcript segment lookups.
    transcript_repo : VideoTranscriptRepository
        Repository for transcript metadata updates.
    """

    def __init__(
        self,
        correction_repo: TranscriptCorrectionRepository,
        segment_repo: TranscriptSegmentRepository,
        transcript_repo: VideoTranscriptRepository,
    ) -> None:
        self._correction_repo = correction_repo
        self._segment_repo = segment_repo
        self._transcript_repo = transcript_repo

    async def apply_correction(
        self,
        session: AsyncSession,
        *,
        video_id: str,
        language_code: str,
        segment_id: int,
        corrected_text: str,
        correction_type: CorrectionType,
        correction_note: str | None = None,
        corrected_by_user_id: str | None = None,
        batch_id: uuid.UUID | None = None,
        finalize: bool = True,
    ) -> TranscriptCorrectionDB:
        """
        Apply a correction to a transcript segment.

        Creates an append-only audit record, updates the segment's corrected
        text, and updates transcript-level correction metadata.  All mutations
        are flushed within the caller's transaction.

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        video_id : str
            YouTube video ID.
        language_code : str
            BCP-47 language code.
        segment_id : int
            Primary key of the transcript segment to correct.
        corrected_text : str
            The new corrected text for the segment.
        correction_type : CorrectionType
            Category of the correction.
        correction_note : str | None, optional
            Human-readable explanation for the correction.
        corrected_by_user_id : str | None, optional
            Identifier of the user who made the correction.
        batch_id : uuid.UUID or None, optional
            UUIDv7 batch identifier for provenance tracking.
        finalize : bool, optional
            Recompute the transcript's flag, count and full text now (default). A
            batch passes ``False`` and finalizes once per chunk, after marking its
            proximity scopes stale and before committing (Feature 120 FR-006b).

        Returns
        -------
        TranscriptCorrectionDB
            The created transcript correction audit record.

        Raises
        ------
        ValueError
            If the segment does not exist.
        ValueError
            If ``corrected_text`` is identical to the segment's current
            effective text (no-op prevention).
        SegmentTranscriptMismatchError
            If the segment is not in ``video_id`` / ``language_code`` (Feature 120
            FR-003a). The language is compared ignoring case.
        SegmentTranscriptMissingError
            If the segment's transcript is missing (FR-003).

        Notes
        -----
        Every check runs before the first write. The correction record, the mention
        rebase and the metadata use the segment's **stored** language, not the
        request's spelling (register T2).

        The segment row is locked first, before anything is read, so two writers of
        one segment's history run one after the other (Feature 125, FR-007).
        """
        # Step 1: Lock the segment, then read it as committed — raise if not found
        await self._segment_repo.lock_for_history(session, [segment_id])
        segment = await self._segment_repo.get(session, segment_id)
        if segment is None:
            raise ValueError(f"Transcript segment with id={segment_id} not found")
        await self._checked_transcript(
            session, segment, video_id=video_id, language_code=language_code
        )
        language_code = segment.language_code

        # Step 2: Determine effective text
        effective_text = segment_effective_text(
            segment.text, segment.corrected_text, segment.has_correction
        )

        # Step 3: No-op prevention
        if corrected_text == effective_text:
            raise ValueError(
                "corrected_text is identical to the segment's current "
                "effective text — no-op corrections are not permitted"
            )

        # Step 4: Get latest version (the segment lock already serializes writers)
        latest_version = await self._correction_repo.get_latest_version(
            session, video_id, language_code, segment_id
        )
        new_version = latest_version + 1

        # Step 5: Create audit record
        create_model = TranscriptCorrectionCreate(
            video_id=video_id,
            language_code=language_code,
            segment_id=segment_id,
            correction_type=correction_type,
            original_text=effective_text,
            corrected_text=corrected_text,
            correction_note=correction_note,
            corrected_by_user_id=corrected_by_user_id,
            version_number=new_version,
            batch_id=batch_id,
        )

        # Step 6: Persist audit record via repo (this flushes internally)
        correction_record = await self._correction_repo.create(
            session, obj_in=create_model
        )

        # Step 7: Update segment, and move its mentions with the text (#426)
        segment.corrected_text = corrected_text
        segment.has_correction = True
        await session.flush()
        await self._rebase_segment_mentions(
            session,
            segment_id=segment_id,
            video_id=video_id,
            language_code=language_code,
            old_text=effective_text,
            new_text=corrected_text,
        )

        # Step 8-9: Recompute the transcript's metadata from its segments (T1, T7)
        if finalize:
            await self._segment_repo.finalize_transcripts(
                session,
                [(segment.video_id, segment.language_code)],
                corrected_at=datetime.now(tz=UTC),
            )

        # Step 10: Emit structured INFO log (NFR-006)
        logger.info(
            "Correction applied: video_id=%s, language_code=%s, "
            "segment_id=%s, correction_type=%s, version_number=%d, "
            "corrected_by_user_id=%s",
            video_id,
            language_code,
            segment_id,
            (
                correction_type.value
                if isinstance(correction_type, CorrectionType)
                else correction_type
            ),
            new_version,
            corrected_by_user_id,
        )

        # Step 10.5: B-lite hook — auto-record ASR error alias if correction matches entity
        await self._record_asr_alias_if_entity_match(
            session,
            original_text=effective_text,
            corrected_text=corrected_text,
            video_id=video_id,
        )

        # Step 11: Return created record
        return correction_record

    async def revert_correction(
        self,
        session: AsyncSession,
        *,
        segment_id: int,
        video_id: str | None = None,
        language_code: str | None = None,
        finalize: bool = True,
    ) -> TranscriptCorrectionDB:
        """
        Undo the newest correction still in effect on a segment (Feature 125, #431).

        A revert is an editor's undo: it removes the top of the segment's undo stack
        (never a revert) and records which correction it undid. The segment then
        reads the text under that correction: the previous correction still in
        effect, or its original text, in which case it is no longer corrected.
        ``correction_undo_state`` decides all of this from the segment's history.

        Mentions the undone correction created are removed, and the segment's other
        mentions are re-placed on its new text, in one block in P1 order (FR-023).
        The transcript's flag, count and full text are then recomputed from its
        segments unless ``finalize`` is False (T1, T7).

        Parameters
        ----------
        session : AsyncSession
            Database session (caller manages transaction).
        segment_id : int
            Primary key of the transcript segment to revert.
        video_id : str | None, optional
            The video the caller names (the API path). When given, the segment must
            belong to it (Feature 120 FR-003a).
        language_code : str | None, optional
            The language the caller names, compared ignoring case. When given, the
            segment must be in it.
        finalize : bool, optional
            As for :meth:`apply_correction`.

        Returns
        -------
        TranscriptCorrectionDB
            The created revert audit record, linked to the correction it undid.

        Raises
        ------
        ValueError
            If the segment does not exist or has no correction in effect.
        SegmentTranscriptMismatchError
            If a given ``video_id`` / ``language_code`` is not the segment's.
        SegmentTranscriptMissingError
            If the segment's transcript is missing (FR-003).
        CorrectionHistoryNeedsRepairError
            If the history holds a revert from before Feature 125 or unresolved
            duplicate records (FR-015a), or the segment's stored state is not what
            its history derives (T8).

        Notes
        -----
        Every refusal comes before the first write. The segment row is locked before
        its history is read, so concurrent reverts undo successive steps (FR-007).
        """
        await self._segment_repo.lock_for_history(session, [segment_id])
        segment = await self._segment_repo.get(session, segment_id)
        if segment is None:
            raise ValueError(f"Transcript segment with id={segment_id} not found")
        # FR-003a first: a caller naming another transcript learns nothing about
        # this segment's state.
        await self._checked_transcript(
            session,
            segment,
            video_id=segment.video_id if video_id is None else video_id,
            language_code=(
                segment.language_code if language_code is None else language_code
            ),
        )

        history, top, target = await self._decide_revert(session, segment)

        text_before_revert = segment_effective_text(
            segment.text, segment.corrected_text, segment.has_correction
        )
        revert_version = max(r.version_number for r in history) + 1
        revert_record = await self._correction_repo.create(
            session,
            obj_in=TranscriptCorrectionCreate(
                video_id=segment.video_id,
                language_code=segment.language_code,
                segment_id=segment_id,
                correction_type=CorrectionType.REVERT,
                original_text=text_before_revert,
                corrected_text=target.text,
                version_number=revert_version,
                reverts_correction_id=top,
            ),
        )

        to_original = target.kind is RevertTargetKind.ORIGINAL
        await self._write_segment_state(
            session,
            segment,
            corrected_text=None if to_original else target.text,
            has_correction=not to_original,
            old_text=text_before_revert,
            undone_correction_ids=[top],
            finalize=finalize,
        )

        logger.info(
            "Correction reverted: segment_id=%s, video_id=%s, language_code=%s, "
            "revert_version_number=%d, revert_target=%s",
            segment_id,
            segment.video_id,
            segment.language_code,
            revert_version,
            target.kind.value,
        )
        return revert_record

    async def preview_revert(
        self,
        session: AsyncSession,
        *,
        segment_id: int,
        video_id: str,
        language_code: str,
    ) -> RevertTarget:
        """Say where a revert of this segment would land, without writing or locking.

        The same decision as :meth:`revert_correction` (Feature 125, FR-008), read
        without a lock: a preview must never block a writer, so a write that lands
        between the preview and the revert can make them differ, and the revert's
        response says what actually happened.

        Raises
        ------
        ValueError
            If the segment does not exist or has no correction in effect.
        SegmentTranscriptMismatchError
            If ``video_id`` / ``language_code`` is not the segment's.
        SegmentTranscriptMissingError
            If the segment's transcript is missing.
        CorrectionHistoryNeedsRepairError
            As for :meth:`revert_correction`.
        """
        segment = await self._segment_repo.get(session, segment_id)
        if segment is None:
            raise ValueError(f"Transcript segment with id={segment_id} not found")
        await self._checked_transcript(
            session, segment, video_id=video_id, language_code=language_code
        )
        _history, _top, target = await self._decide_revert(session, segment)
        return target

    async def revert_outcome(
        self,
        session: AsyncSession,
        segment: TranscriptSegmentDB,
        *,
        batch_correction_ids: frozenset[uuid.UUID] | None,
    ) -> tuple[BatchRevertOutcome, str | None]:
        """What reverting this segment as part of a batch would do, and the text it
        would read after (Feature 125, FR-012, FR-013).

        Batch revert decides every segment with this, in its dry run (no lock) and in
        its real run (under the chunk's segment lock), so the two report the same
        (D2). ``batch_correction_ids`` is the batch's corrections when reverting by
        batch ID, None when reverting by pattern.

        Returns
        -------
        tuple[BatchRevertOutcome, str | None]
            ``needs_repair`` when the history needs repair or the stored state
            disagrees with it; ``skipped`` when nothing is in effect, or (by ID) the
            batch's correction is already undone; ``corrected_again`` (by ID) when a
            batch correction is still in effect under a later one; otherwise
            ``revert``, with the text the segment will read.
        """
        _history, state = await self._agreeing_state(session, segment)
        if state is None:
            return BatchRevertOutcome.NEEDS_REPAIR, None
        if state.top is None or state.revert_target is None:
            return BatchRevertOutcome.SKIPPED, None
        if batch_correction_ids is None or state.top in batch_correction_ids:
            return BatchRevertOutcome.REVERT, state.revert_target.text
        if batch_correction_ids.intersection(state.in_effect):
            return BatchRevertOutcome.CORRECTED_AGAIN, None
        return BatchRevertOutcome.SKIPPED, None

    async def top_correction(
        self, session: AsyncSession, segment: TranscriptSegmentDB
    ) -> TranscriptCorrectionDB | None:
        """The correction on top of the segment's undo stack: what the next revert
        undoes. None when nothing is in effect or the history needs repair.

        Batch revert reads a cross-segment pair's partner marker from this record,
        not from the newest record, which after an undo may be a revert (Feature 125).
        """
        _history, state = await self._agreeing_state(session, segment)
        if state is None or state.top is None:
            return None
        return await self._correction_repo.get(session, state.top)

    async def undone_corrections(
        self, session: AsyncSession, *, segment_id: int
    ) -> frozenset[uuid.UUID]:
        """The segment's corrections that a revert has undone, from its whole history.

        The history API marks these "undone" on every page alike (FR-009). Read
        without a lock. Empty when the segment does not exist.
        """
        segment = await self._segment_repo.get(session, segment_id)
        if segment is None:
            return frozenset()
        _history, state = await self._undo_state(session, segment)
        return state.undone

    async def _undo_state(
        self, session: AsyncSession, segment: TranscriptSegmentDB
    ) -> tuple[list[UndoRecord], CorrectionUndoState]:
        """The segment's history and the undo state the one rule derives from it."""
        history = await self._correction_repo.get_undo_history(
            session, segment.video_id, segment.language_code, segment.id
        )
        return history, correction_undo_state(history, original_text=segment.text)

    async def _agreeing_state(
        self, session: AsyncSession, segment: TranscriptSegmentDB
    ) -> tuple[list[UndoRecord], CorrectionUndoState | None]:
        """The segment's history and undo state, or None for the state when no revert
        may follow it: the history needs repair, or the stored state disagrees with
        what the history derives (T8), so a revert would land where no preview says.
        """
        history, state = await self._undo_state(session, segment)
        if not segment_agrees_with_history(
            state,
            has_correction=segment.has_correction,
            corrected_text=segment.corrected_text,
            fold=normalize_segment_text,
        ):
            return history, None
        return history, state

    async def _decide_revert(
        self,
        session: AsyncSession,
        segment: TranscriptSegmentDB,
    ) -> tuple[list[UndoRecord], uuid.UUID, RevertTarget]:
        """Where a revert lands, or why it is refused: shared by the revert and its
        preview, so they cannot disagree about the same history."""
        history, state = await self._agreeing_state(session, segment)
        if state is None:
            raise CorrectionHistoryNeedsRepairError(segment.id)
        top, target = state.top, state.revert_target
        if top is None or target is None:
            raise ValueError(
                f"Transcript segment with id={segment.id} has no active "
                f"correction to revert"
            )
        return history, top, target

    async def _write_segment_state(
        self,
        session: AsyncSession,
        segment: TranscriptSegmentDB,
        *,
        corrected_text: str | None,
        has_correction: bool,
        old_text: str,
        undone_correction_ids: Sequence[uuid.UUID],
        finalize: bool,
    ) -> None:
        """Set a segment's correction state and keep everything derived from it right.

        The writes after a revert's decision, shared by :meth:`revert_correction` and
        the history repair's reset (Feature 125), so there is one copy: set the
        segment, then one mention block in P1 order (scopes stale, the undone
        corrections' mentions removed, the rest re-placed on the new text, counters
        recounted), then finalize the transcript (T1, T7). The caller holds the
        segment's lock. The new text is read through the M4 home.
        """
        segment.corrected_text = corrected_text
        segment.has_correction = has_correction
        await session.flush()
        await self._rebase_segment_mentions(
            session,
            segment_id=segment.id,
            video_id=segment.video_id,
            language_code=segment.language_code,
            old_text=old_text,
            new_text=segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            ),
            undone_correction_ids=undone_correction_ids,
        )
        if finalize:
            await self._segment_repo.finalize_transcripts(
                session,
                [(segment.video_id, segment.language_code)],
                corrected_at=datetime.now(tz=UTC),
            )

    async def repair_history(
        self,
        session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]],
        *,
        dry_run: bool,
    ) -> HistoryRepairReport:
        """Put correction history written before Feature 125 in line with the undo
        rule (FR-015, research R6), one segment per transaction.

        Per segment needing it: duplicate copies of one step are resolved first
        (mentions re-pointed to the copy kept, each other copy undone by a linked
        repair revert that changes no text), then each older revert is linked to the
        step it undid, then a segment whose stored state differs from what the
        repaired history derives, or whose undone corrections still own mentions, is
        set through ``_write_segment_state`` (P1 order, recount, finalize), with an
        unlinked repair record when its state changed. A record a later writer
        superseded (a lost update) is undone like a duplicate copy, with no visible
        change. A segment whose history still cannot be followed is left as it is
        and counted unlinkable. A failing segment is rolled back alone and the run
        goes on. The check constraint is validated when nothing failed and no revert
        is left without a link or the repair note.

        The dry run plans every segment by the same rule, reading without locks
        (``session_factory`` should give read-only sessions), and writes nothing.

        Parameters
        ----------
        session_factory : Callable[[], AbstractAsyncContextManager[AsyncSession]]
            Opens a session; the survey uses one, each repaired segment its own.
        dry_run : bool
            Report only.

        Returns
        -------
        HistoryRepairReport
            Counts only (R1).
        """
        mention_repo = EntityMentionRepository()
        async with session_factory() as session:
            candidates = await self._repair_candidates(session, mention_repo)
            constraint_valid = (
                await self._correction_repo.revert_link_constraint_is_valid(session)
            )
            unlinked_before = await self._correction_repo.unlinked_revert_count(session)

        counts = {
            "reverts_linked": 0,
            "reverts_marked": 0,
            "duplicate_segments_resolved": 0,
            "segments_reset": 0,
            "mentions_removed": 0,
            "unlinkable_reverts": 0,
            "failed_segments": 0,
        }
        for segment_id in candidates:
            try:
                async with session_factory() as session:
                    done = await self._repair_segment(
                        session, mention_repo, segment_id, dry_run=dry_run
                    )
                    if not dry_run:
                        await session.commit()
            except Exception:
                logger.exception("History repair failed for one segment; rolled back")
                counts["failed_segments"] += 1
                continue
            for key, value in done.items():
                counts[key] += value

        # The check refuses only a revert with neither a link nor the repair note, so
        # it can be validated once none is left, even if a segment the repair could
        # not follow remains (it is reported as unlinkable; T8 keeps reporting it).
        if dry_run:
            unlinked_after = (
                unlinked_before - counts["reverts_linked"] - counts["reverts_marked"]
            )
        else:
            async with session_factory() as session:
                unlinked_after = await self._correction_repo.unlinked_revert_count(
                    session
                )
        constraint: Literal[
            "validated", "would validate", "already valid", "not validated"
        ]
        if constraint_valid:
            constraint = "already valid"
        elif counts["failed_segments"] or unlinked_after:
            constraint = "not validated"
        elif dry_run:
            constraint = "would validate"
        else:
            async with session_factory() as session:
                await self._correction_repo.validate_revert_link_constraint(session)
                await session.commit()
            constraint = "validated"
        return HistoryRepairReport(
            segments_needing_repair=len(candidates), constraint=constraint, **counts
        )

    async def _repair_candidates(
        self, session: AsyncSession, mention_repo: EntityMentionRepository
    ) -> list[int]:
        """Segments whose history the repair must look at: an unlinked revert that is
        not a repair record, a history the rule will not follow, a stored state that
        disagrees with it, or undone corrections that still own mentions."""
        histories = await self._correction_repo.segment_histories(session, None)
        undone_by_segment: dict[int, frozenset[uuid.UUID]] = {}
        candidates: set[int] = set()
        for segment_id, (text, has_correction, corrected, history) in histories.items():
            state = correction_undo_state(history, original_text=text)
            if any(
                r.is_revert and r.reverts_correction_id is None and not r.is_repair
                for r in history
            ) or not segment_agrees_with_history(
                state,
                has_correction=has_correction,
                corrected_text=corrected,
                fold=normalize_segment_text,
            ):
                candidates.add(segment_id)
            elif state.undone:
                undone_by_segment[segment_id] = state.undone
        undone_ids = sorted(
            {i for ids in undone_by_segment.values() for i in ids}, key=str
        )
        owning: set[uuid.UUID] = set()
        for start in range(0, len(undone_ids), ID_CHUNK):
            owning |= await mention_repo.correction_ids_with_mentions(
                session, undone_ids[start : start + ID_CHUNK]
            )
        candidates |= {s for s, ids in undone_by_segment.items() if ids & owning}
        return sorted(candidates)

    async def _repair_segment(
        self,
        session: AsyncSession,
        mention_repo: EntityMentionRepository,
        segment_id: int,
        *,
        dry_run: bool,
    ) -> dict[str, int]:
        """Plan, and unless ``dry_run`` apply, the repair of one segment. Returns its
        counts. The caller commits."""
        if not dry_run:
            await self._segment_repo.lock_for_history(session, [segment_id])
        segment = await self._segment_repo.get(session, segment_id)
        if segment is None:
            return {}
        history = await self._correction_repo.get_undo_history(
            session, segment.video_id, segment.language_code, segment_id
        )
        owners = await mention_repo.correction_ids_with_mentions(
            session, [r.id for r in history if not r.is_revert]
        )
        current = segment_effective_text(
            segment.text, segment.corrected_text, segment.has_correction
        )
        plan = _plan_history_repair(
            history, original_text=segment.text, current_text=current, owners=owners
        )
        if plan.state is None:
            return {"unlinkable_reverts": plan.unlinkable}
        state = plan.state
        agrees = segment_agrees_with_history(
            state,
            has_correction=segment.has_correction,
            corrected_text=segment.corrected_text,
            fold=normalize_segment_text,
        )
        # Mentions of a record the repair undoes in place of another move to that
        # other record; only an undone correction's own remaining mentions go.
        undone_owning = sorted(state.undone & owners - set(plan.keep_for), key=str)
        mentions = await mention_repo.count_by_correction_ids(session, undone_owning)
        reset = not agrees or bool(undone_owning)
        done = {
            "reverts_linked": len(plan.links),
            "reverts_marked": len(plan.marks),
            "duplicate_segments_resolved": 1 if plan.keep_for else 0,
            "segments_reset": 1 if reset else 0,
            "mentions_removed": mentions,
        }
        if dry_run:
            return done

        for revert_id, correction_id in plan.links:
            if not await self._correction_repo.link_revert(
                session, revert_id=revert_id, correction_id=correction_id
            ):
                raise RuntimeError("a revert to link was linked meanwhile")
        for revert_id in plan.marks:
            if not await self._correction_repo.mark_revert_as_repair(
                session, revert_id=revert_id
            ):
                raise RuntimeError("a revert to keep as a repair record has a note")
        version = max(r.version_number for r in history)
        for extra, keeper in sorted(plan.keep_for.items(), key=lambda kv: str(kv[0])):
            await mention_repo.repoint_correction_ids(session, [extra], keeper)
            version += 1
            await self._correction_repo.create(
                session,
                obj_in=TranscriptCorrectionCreate(
                    video_id=segment.video_id,
                    language_code=segment.language_code,
                    segment_id=segment_id,
                    correction_type=CorrectionType.REVERT,
                    original_text=current,
                    corrected_text=current,
                    correction_note=REPAIR_NOTE,
                    version_number=version,
                    reverts_correction_id=extra,
                ),
            )
        if reset:
            before = segment_effective_text(
                segment.text, segment.corrected_text, segment.has_correction
            )
            await self._write_segment_state(
                session,
                segment,
                corrected_text=(
                    state.expected_text if state.expected_corrected else None
                ),
                has_correction=state.expected_corrected,
                old_text=before,
                undone_correction_ids=undone_owning,
                finalize=True,
            )
            if not agrees:
                await self._correction_repo.create(
                    session,
                    obj_in=TranscriptCorrectionCreate(
                        video_id=segment.video_id,
                        language_code=segment.language_code,
                        segment_id=segment_id,
                        correction_type=CorrectionType.REVERT,
                        original_text=before,
                        corrected_text=segment_effective_text(
                            segment.text, segment.corrected_text, segment.has_correction
                        ),
                        correction_note=REPAIR_NOTE,
                        version_number=version + 1,
                    ),
                )
        return done

    async def _checked_transcript(
        self,
        session: AsyncSession,
        segment: TranscriptSegmentDB,
        *,
        video_id: str,
        language_code: str,
    ) -> None:
        """Check the caller named the segment's transcript, and that it exists (FR-003a).

        Runs before any write. The transcript is looked up by the segment's stored
        key, exactly (:meth:`VideoTranscriptRepository.get_by_stored_key`), which the composite foreign
        key guarantees exists; a miss is an integrity violation, raised rather than
        skipped (FR-003). The folding lookup is for codes from outside, and would
        raise on two case-variant transcripts even though the segment's is
        unambiguous.
        """
        if segment.video_id != video_id or not language_codes_equal(
            segment.language_code, language_code
        ):
            raise SegmentTranscriptMismatchError(segment.id)
        # The segment's own key, compared exactly: no case folding below a lookup (T2).
        transcript = await self._transcript_repo.get_by_stored_key(
            session, (segment.video_id, segment.language_code)
        )
        if transcript is None:
            raise SegmentTranscriptMissingError(segment.id)

    async def _rebase_segment_mentions(
        self,
        session: AsyncSession,
        *,
        segment_id: int,
        video_id: str,
        language_code: str,
        old_text: str,
        new_text: str,
        undone_correction_ids: Sequence[uuid.UUID] = (),
    ) -> None:
        """Keep the segment's mentions on their own words through an edit (#426).

        For every transcript mention starting, ending or running through the segment
        that reads correctly before the edit (:meth:`TranscriptTextIndex.mention_reads`):

        - an edit elsewhere moves its offsets;
        - an edit of a scan-owned row's own words re-points it to what those words
          became, when the scan's matching rule
          (:meth:`EntityMentionScanService.detect_in_text`) finds the same entity
          there: fixing a misheard name keeps its mention, now reading as the name. A
          split name is re-pointed only to an occurrence that still runs across the
          same segments;
        - otherwise it is removed: the entity is no longer said there, a correction
          row's asserted words are gone, or the name was glued to a longer word.

        A mention already wrong before the edit is left as it is (a repair is a
        deliberate step), except that it gives way when a correct mention of the same
        entity lands on its start. Two correct mentions of one entity on one start are
        one occurrence; the one kept is decided by :meth:`MentionSpan.survivor_rank`,
        the rule the repair uses too.

        Removing or re-pointing a mention can change which mentions qualify, so the
        scope is invalidated before any delete (the lock order every correction path
        uses) and the entity's counters are recomputed. Moving one cannot: proximity
        records key on segments and their start times, never on character offsets.

        A revert passes the corrections it undid (Feature 125, FR-023): the mentions
        they created are removed first, whatever words they sit on, so none of them
        takes part in the rebase (one could otherwise win a tie and take a correct
        mention of the same occurrence with it). They are counted in the one recount.
        """
        if old_text == new_text and not undone_correction_ids:
            return
        mention_repo = EntityMentionRepository()
        undone_entities: set[uuid.UUID] = set()
        if undone_correction_ids:
            undone = list(undone_correction_ids)
            undone_entities = set(
                await mention_repo.get_entity_ids_by_correction_ids(session, undone)
            )
            for (
                scope_video,
                scope_language,
            ) in await mention_repo.positioned_scopes_by_correction_ids(
                session, undone
            ):
                await EntityPairProximityRepository().invalidate_proximity_scopes(
                    session,
                    video_id=scope_video,
                    language_code=scope_language,
                    reason="correction",
                )
            await mention_repo.delete_by_correction_ids(session, undone)
        spans = (
            []
            if old_text == new_text
            else await mention_repo.transcript_mention_spans(
                session, segment_ids=[segment_id]
            )
            + await mention_repo.spans_crossing_segment(session, segment_id=segment_id)
        )
        if not spans and not undone_correction_ids:
            return
        edit = TextEdit(old_text, new_text)
        old_index = TranscriptTextIndex.of([(segment_id, old_text)])

        stale: set[uuid.UUID] = set()
        final: dict[uuid.UUID, tuple[int, int]] = {}
        rewritten: dict[uuid.UUID, tuple[int, int]] = {}
        removed: dict[uuid.UUID, MentionSpan] = {}
        relabels: list[MentionRelabel] = []
        for span in spans:
            if span.end_segment_id is not None:
                outcome, offsets, match = await self._rebase_spanning(
                    mention_repo,
                    session,
                    span=span,
                    segment_id=segment_id,
                    language_code=language_code,
                    old_text=old_text,
                    edit=edit,
                )
                if outcome == "stale":
                    stale.add(span.id)
                elif offsets is None:
                    removed[span.id] = span
                else:
                    final[span.id] = offsets
                    if match is not None:
                        relabels.append(_relabel(span.id, match))
                continue
            if not old_index.mention_reads(
                segment_id=segment_id,
                end_segment_id=None,
                match_start=span.match_start,
                match_end=span.match_end,
                mention_text=span.mention_text,
            ):
                stale.add(span.id)
                continue
            moved = edit.rebase(
                match_start=span.match_start,
                match_end=span.match_end,
                mention_text=span.mention_text,
            )
            if moved is not None:
                final[span.id] = moved
                continue
            # Only a scan-owned row is re-pointed: the scan would re-derive it from the
            # new words. A correction row asserted these exact words; once an edit
            # rewrites them (including reverting its own correction) it goes.
            region = (
                edit.map_region(span.match_start, span.match_end)
                if span.detection_method in SCAN_DETECTION_METHODS
                else None
            )
            if region is None:
                removed[span.id] = span
            else:
                rewritten[span.id] = region

        if rewritten:
            by_id = {span.id: span for span in spans}
            matches = await _detector().detect_in_text(
                session,
                text=new_text,
                language_code=language_code,
                entity_ids=sorted({by_id[i].entity_id for i in rewritten}, key=str),
                segment_id=segment_id,
            )
            for mention_id, region in rewritten.items():
                found = _repointed(matches, by_id[mention_id].entity_id, region)
                if found is None:
                    removed[mention_id] = by_id[mention_id]
                    continue
                final[mention_id] = (found.match_start, found.match_end)
                relabels.append(_relabel(mention_id, found))

        # One mention per (entity, segment, start): a correct mention wins over a
        # stale one on the same start; between correct ones the survivor rank decides.
        holder: dict[tuple[uuid.UUID, int, int], MentionSpan] = {}
        for span in sorted(spans, key=lambda s: s.survivor_rank()):
            if span.id in removed:
                continue
            start = final[span.id][0] if span.id in final else span.match_start
            key = (span.entity_id, span.segment_id, start)
            other = holder.get(key)
            if other is None:
                holder[key] = span
            elif other.id in stale and span.id not in stale:
                removed[other.id] = other
                holder[key] = span
            else:
                removed[span.id] = span
        relabels = [r for r in relabels if r.id not in removed]
        moves = [
            MentionMove(
                id=span.id,
                match_start=final[span.id][0],
                match_end=final[span.id][1],
                start_changed=final[span.id][0] != span.match_start,
            )
            for span in spans
            if span.id in final
            and span.id not in removed
            and final[span.id] != (span.match_start, span.match_end)
        ]

        entity_of = {span.id: span.entity_id for span in spans}
        changed = {span.entity_id for span in removed.values()} | {
            entity_of[r.id] for r in relabels
        }
        if changed:
            await EntityPairProximityRepository().invalidate_proximity_scopes(
                session,
                video_id=video_id,
                language_code=language_code,
                reason="correction",
            )
        # Delete before moving: a moved mention may land on the start a removed one
        # still holds, and the unique index on (entity, segment, start) would reject it.
        if removed:
            await mention_repo.delete_mentions_by_ids(session, list(removed))
        await mention_repo.move_mention_offsets(session, moves)
        await mention_repo.relabel_mentions(session, relabels)
        if changed or undone_entities:
            entity_ids = sorted(changed | undone_entities, key=str)
            await mention_repo.update_entity_counters(session, entity_ids)
            await mention_repo.update_alias_counters(session, entity_ids)
        await session.flush()

    @staticmethod
    async def _rebase_spanning(
        mention_repo: EntityMentionRepository,
        session: AsyncSession,
        *,
        span: MentionSpan,
        segment_id: int,
        language_code: str,
        old_text: str,
        edit: TextEdit,
    ) -> tuple[Literal["stale", "kept"], tuple[int, int] | None, TextMatch | None]:
        """A cross-segment mention through an edit of one of its segments (#426).

        Read across all its segments joined, as the scan assembles them. Returns
        ``("stale", None, None)`` when it did not read before the edit either (left
        for a deliberate repair); ``("kept", offsets, match)`` with its new offsets,
        and the detected match when a scan-owned row was re-pointed; or
        ``("kept", None, None)`` when it is to be removed. The edited segment's new
        text is already flushed.
        """
        assert span.end_segment_id is not None
        texts = await mention_repo.segment_texts(
            session,
            start_segment_id=span.segment_id,
            end_segment_id=span.end_segment_id,
        )
        new_index = TranscriptTextIndex.of(texts)
        old_index = TranscriptTextIndex.of(
            [(sid, old_text if sid == segment_id else text) for sid, text in texts]
        )
        if not old_index.mention_reads(
            segment_id=span.segment_id,
            end_segment_id=span.end_segment_id,
            match_start=span.match_start,
            match_end=span.match_end,
            mention_text=span.mention_text,
        ):
            return "stale", None, None
        start, end = span.match_start, span.match_end
        mapped_start = edit.map_start(start) if span.segment_id == segment_id else start
        mapped_end = edit.map_end(end) if span.end_segment_id == segment_id else end
        if mapped_start is not None and mapped_end is not None:
            reads = new_index.mention_reads(
                segment_id=span.segment_id,
                end_segment_id=span.end_segment_id,
                match_start=mapped_start,
                match_end=mapped_end,
                mention_text=span.mention_text,
            )
            old_at = old_index.locate(
                segment_id=span.segment_id,
                end_segment_id=span.end_segment_id,
                match_start=start,
                match_end=end,
            )
            new_at = new_index.locate(
                segment_id=span.segment_id,
                end_segment_id=span.end_segment_id,
                match_start=mapped_start,
                match_end=mapped_end,
            )
            glued = (
                old_at is not None
                and new_at is not None
                and word_bounded(old_index.text, *old_at)
                and not word_bounded(new_index.text, *new_at)
            )
            if reads and not glued:
                return "kept", (mapped_start, mapped_end), None
        if span.detection_method not in SCAN_DETECTION_METHODS:
            return "kept", None, None
        # A scan-owned split name whose words were rewritten: re-point it to what the
        # scan finds there, if the entity still runs across the same segments.
        matches = await _detector().detect_in_text(
            session,
            text=new_index.text,
            language_code=language_code,
            entity_ids=[span.entity_id],
            segment_id=span.segment_id,
        )
        anchored = []
        for match in matches:
            anchor = new_index.resolve_span(match.match_start, match.match_end)
            if (anchor.segment_id, anchor.end_segment_id) == (
                span.segment_id,
                span.end_segment_id,
            ):
                anchored.append((match, anchor.match_start, anchor.match_end))
        if not anchored:
            return "kept", None, None
        match, local_start, local_end = max(
            anchored, key=lambda m: m[0].match_end - m[0].match_start
        )
        return "kept", (local_start, local_end), match

    async def _record_asr_alias_if_entity_match(
        self,
        session: AsyncSession,
        *,
        original_text: str,
        corrected_text: str,
        video_id: str | None = None,
    ) -> None:
        """Best-effort hook: auto-record ASR error alias when correction matches an entity.

        Delegates to :func:`~chronovista.services.asr_alias_registry.register_asr_alias`.
        The *video_id* lets the registry disambiguate a shared name against the
        entities already known in that video (Feature 111 FR-008).
        """
        from chronovista.services.asr_alias_registry import register_asr_alias

        await register_asr_alias(
            session,
            original_text=original_text,
            corrected_text=corrected_text,
            occurrence_count=1,
            commit=False,
            log_prefix="B-lite",
            video_id=video_id,
        )


def _detector() -> EntityMentionScanService:
    """The scan's matching rule, on the caller's session (imported here: the scan
    service imports cross-segment discovery, which imports this module's callers)."""
    from chronovista.services.entity_mention_scan_service import (
        EntityMentionScanService,
    )

    return EntityMentionScanService()


def _repointed(
    matches: list[TextMatch], entity_id: uuid.UUID, region: tuple[int, int]
) -> TextMatch | None:
    """The longest detected occurrence of the entity overlapping ``region``."""
    lo, hi = region
    found = [
        m
        for m in matches
        if m.entity_id == entity_id
        and m.match_start < max(hi, lo + 1)
        and lo < m.match_end
    ]
    if not found:
        return None
    return max(found, key=lambda m: m.match_end - m.match_start)


def _relabel(mention_id: uuid.UUID, match: TextMatch) -> MentionRelabel:
    return MentionRelabel(
        id=mention_id,
        mention_text=match.mention_text,
        detection_method=match.detection_method.value,
        alias_id=match.alias_id,
        gap_kinds=match.gap_kinds,
    )


class _RepairPlan(BaseModel):
    """What the history repair does to one segment (Feature 125, research R6)."""

    model_config = ConfigDict(frozen=True)

    links: tuple[tuple[uuid.UUID, uuid.UUID], ...]
    """(legacy revert, the correction it undid)."""
    marks: tuple[uuid.UUID, ...]
    """Legacy reverts that undid a revert (the old toggle): kept as repair records."""
    keep_for: dict[uuid.UUID, uuid.UUID]
    """A record undone by a linked repair revert -> the record that took its place
    (a duplicate copy -> the copy kept; a superseded record -> its successor)."""
    unlinkable: int
    state: CorrectionUndoState | None
    """The state the repaired history derives; None when it still needs repair."""


def _plan_history_repair(
    history: Sequence[UndoRecord],
    *,
    original_text: str,
    current_text: str,
    owners: set[uuid.UUID],
) -> _RepairPlan:
    """Plan the repair of one segment's history, without writing anything.

    1. Duplicates first: identical copies of one step (same version and texts) are
       one step. The copy kept is one that created mentions (``owners``), else the
       oldest; each other copy will be undone by a linked repair revert. A copy some
       revert already undid is not planned again (a second run, D3).
    2. Then replay the history (a duplicate group counting once) and link each revert
       written before Feature 125 to the step on top when it landed where undoing
       that step lands (its after text is the top's before text). A revert that
       landed anywhere else undid a revert (the old toggle, #431), which the undo
       model cannot express: it is kept, marked as a repair record, and the stack
       ignores it.
    3. Then superseded records: where a correction in effect did not build on the one
       below it (two writers raced and the later one started from older text, a lost
       update), the one below is undone by a linked repair revert. What the segment
       reads does not change: the later writer's text is what it shows.
    4. The resulting state is what the undo rule derives from the repaired history;
       a history it still will not follow is unlinkable.

    Repair reverts change no text: their before and after are ``current_text``, what
    the segment reads now.
    """
    ordered = sorted(history, key=lambda r: (r.version_number, r.id))
    by_id = {r.id: r for r in ordered}
    linked_targets = {
        r.reverts_correction_id for r in ordered if r.reverts_correction_id is not None
    }
    groups: dict[tuple[int, str, str], list[UndoRecord]] = {}
    for r in ordered:
        if not r.is_revert and r.id not in linked_targets:
            key = (r.version_number, r.original_text, r.corrected_text)
            groups.setdefault(key, []).append(r)
    keep_for: dict[uuid.UUID, uuid.UUID] = {}
    for copies in groups.values():
        if len(copies) > 1:
            keeper = next((c for c in copies if c.id in owners), copies[0])
            keep_for.update({c.id: keeper.id for c in copies if c is not keeper})

    links: list[tuple[uuid.UUID, uuid.UUID]] = []
    marks: list[uuid.UUID] = []
    stack: list[uuid.UUID] = []
    for r in ordered:
        if not r.is_revert:
            if r.id not in keep_for:
                stack.append(r.id)
        elif r.reverts_correction_id is not None:
            if r.reverts_correction_id in stack:
                stack.remove(r.reverts_correction_id)
        elif not r.is_repair:
            if stack and by_id[stack[-1]].original_text == r.corrected_text:
                links.append((r.id, stack.pop()))
            else:
                marks.append(r.id)

    linked = dict(links)
    marked = set(marks)
    base = [
        (
            r.model_copy(update={"reverts_correction_id": linked[r.id]})
            if r.id in linked
            else r.model_copy(update={"is_repair": True}) if r.id in marked else r
        )
        for r in ordered
    ]
    next_version = max((r.version_number for r in ordered), default=0) + 1

    def simulate() -> CorrectionUndoState:
        repairs = [
            UndoRecord(
                id=uuid.uuid4(),
                segment_id=by_id[undone].segment_id,
                version_number=next_version + n,
                is_revert=True,
                is_repair=True,
                reverts_correction_id=undone,
                original_text=current_text,
                corrected_text=current_text,
            )
            for n, undone in enumerate(sorted(keep_for, key=str))
        ]
        return correction_undo_state([*base, *repairs], original_text=original_text)

    state = simulate()
    for _ in range(len(ordered)):
        if not state.needs_history_repair:
            break
        breaks = [
            (below, above)
            for below, above in zip(state.in_effect, state.in_effect[1:], strict=False)
            if by_id[above].original_text != by_id[below].corrected_text
        ]
        if not breaks:
            break
        below, above = breaks[0]
        keep_for[below] = above
        state = simulate()
    return _RepairPlan(
        links=tuple(links),
        marks=tuple(marks),
        keep_for=keep_for,
        unlinkable=1 if state.needs_history_repair else 0,
        state=None if state.needs_history_repair else state,
    )


__all__ = ["TranscriptCorrectionService"]
