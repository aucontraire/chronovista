"""Transcript correction endpoints for submitting and managing corrections.

This module handles the REST API endpoints for transcript correction
operations, including submitting new corrections, reviewing pending
corrections, and applying or reverting corrections. Endpoints will
be added incrementally as Feature 034 tasks are implemented.
"""

from fastapi import APIRouter, Body, Depends, Path, Query
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.api.deps import (
    get_db,
    get_transcript_correction_repository,
    get_transcript_correction_service,
    get_transcript_segment_repository,
    get_video_repository,
    require_auth,
)
from chronovista.api.schemas.responses import ApiResponse, PaginationMeta
from chronovista.api.schemas.transcript_corrections import (
    CorrectionAuditRecord,
    CorrectionRevertResponse,
    CorrectionSubmitRequest,
    CorrectionSubmitResponse,
    RevertPreview,
    SegmentCorrectionState,
)
from chronovista.db.transcript_rules import segment_effective_text
from chronovista.exceptions import (
    APIValidationError,
    ConflictError,
    CorrectionHistoryNeedsRepairError,
    NotFoundError,
    SegmentTranscriptMismatchError,
    SegmentTranscriptMissingError,
)
from chronovista.models.correction_actors import ACTOR_USER_LOCAL
from chronovista.repositories.transcript_correction_repository import (
    TranscriptCorrectionRepository,
)
from chronovista.repositories.transcript_segment_repository import (
    TranscriptSegmentRepository,
)
from chronovista.repositories.video_repository import VideoRepository
from chronovista.services.transcript_correction_service import (
    TranscriptCorrectionService,
)

router = APIRouter(dependencies=[Depends(require_auth)])


def _map_correction_error(error: ValueError) -> APIValidationError:
    """Map a ValueError from the correction service to an APIValidationError.

    Parameters
    ----------
    error : ValueError
        The ValueError raised by the correction service.

    Returns
    -------
    APIValidationError
        An API validation error with the appropriate error code.
    """
    if isinstance(error, PydanticValidationError):
        # Its text repeats the input values (video, segment text): never send it.
        return APIValidationError(message="The correction could not be recorded")
    msg = str(error)
    exc = APIValidationError(message=msg)
    if "not found" in msg.lower() or "does not exist" in msg.lower():
        exc._error_code_value = "SEGMENT_NOT_FOUND"
    elif "identical" in msg.lower() or "no change" in msg.lower():
        exc._error_code_value = "NO_CHANGE_DETECTED"
    elif "no active correction" in msg.lower():
        exc._error_code_value = "NO_ACTIVE_CORRECTION"
    return exc


def _mismatch_error(error: SegmentTranscriptMismatchError) -> APIValidationError:
    """A request named a video or language the segment isn't in (Feature 120 FR-003a)."""
    exc = APIValidationError(message=str(error))
    exc._error_code_value = "SEGMENT_TRANSCRIPT_MISMATCH"
    return exc


def _needs_repair(error: CorrectionHistoryNeedsRepairError) -> ConflictError:
    """The segment's history predates Feature 125 and needs repair (409, FR-015a).

    The message names the repair command and carries no text or identifiers (FR-020).
    """
    exc = ConflictError(message=str(error))
    exc._error_code_value = "CORRECTION_HISTORY_NEEDS_REPAIR"
    return exc


def _transcript_not_found(error: SegmentTranscriptMissingError) -> NotFoundError:
    """The segment's transcript is missing: an integrity violation (FR-003)."""
    return NotFoundError(
        resource_type="Transcript", identifier=f"segment {error.segment_id}"
    )


async def _segment_state(
    segment_repo: TranscriptSegmentRepository,
    session: AsyncSession,
    segment_id: int,
) -> SegmentCorrectionState:
    """Build the current correction state for a segment after apply/revert.

    The segment is guaranteed to exist here — the caller has just applied or
    reverted a correction on it, which would have raised otherwise.
    """
    segment = await segment_repo.get(session, segment_id)
    assert segment is not None  # present after a successful apply/revert

    effective_text = segment_effective_text(
        segment.text, segment.corrected_text, segment.has_correction
    )
    return SegmentCorrectionState(
        has_correction=segment.has_correction,
        effective_text=effective_text,
    )


@router.post(
    "/videos/{video_id}/transcript/segments/{segment_id}/corrections",
    response_model=ApiResponse[CorrectionSubmitResponse],
    status_code=201,
    summary="Submit a transcript correction",
)
async def submit_correction(
    video_id: str = Path(..., description="YouTube video ID"),
    segment_id: int = Path(..., description="Transcript segment primary key"),
    language_code: str = Query(
        ...,
        description="BCP-47 language code, matched against the segment's ignoring case",
    ),
    body: CorrectionSubmitRequest = Body(...),
    service: TranscriptCorrectionService = Depends(get_transcript_correction_service),
    video_repo: VideoRepository = Depends(get_video_repository),
    segment_repo: TranscriptSegmentRepository = Depends(
        get_transcript_segment_repository
    ),
    session: AsyncSession = Depends(get_db),
) -> ApiResponse[CorrectionSubmitResponse]:
    """Submit a correction for a transcript segment.

    Creates an append-only audit record and updates the segment's corrected
    text. The segment's effective text becomes the ``corrected_text`` value
    from the request body.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    segment_id : int
        Primary key of the transcript segment to correct.
    language_code : str
        BCP-47 language code (required query parameter).
    body : CorrectionSubmitRequest
        Correction details including corrected text and type.
    service : TranscriptCorrectionService
        Correction service injected via the DI container.
    video_repo : VideoRepository
        Video repository injected via the DI container.
    segment_repo : TranscriptSegmentRepository
        Transcript segment repository injected via the DI container.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    ApiResponse[CorrectionSubmitResponse]
        The created audit record and resulting segment state.

    Raises
    ------
    NotFoundError
        If the video does not exist, or the segment's transcript can't be found (404).
    APIValidationError
        If the segment is not found, the corrected text is identical
        to the current effective text, or the correction type is invalid (422).
        If the segment doesn't belong to ``video_id`` / ``language_code``, with the
        code ``SEGMENT_TRANSCRIPT_MISMATCH`` (422); nothing is written.
    """
    if not await video_repo.exists(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    try:
        correction_db = await service.apply_correction(
            session,
            video_id=video_id,
            language_code=language_code,
            segment_id=segment_id,
            corrected_text=body.corrected_text,
            correction_type=body.correction_type,
            correction_note=body.correction_note,
            corrected_by_user_id=body.corrected_by_user_id or ACTOR_USER_LOCAL,
        )
    except SegmentTranscriptMismatchError as e:
        raise _mismatch_error(e) from e
    except SegmentTranscriptMissingError as e:
        raise _transcript_not_found(e) from e
    except ValueError as e:
        raise _map_correction_error(e) from e

    response_data = CorrectionSubmitResponse(
        correction=CorrectionAuditRecord.model_validate(correction_db),
        segment_state=await _segment_state(segment_repo, session, segment_id),
    )
    return ApiResponse[CorrectionSubmitResponse](data=response_data)


@router.post(
    "/videos/{video_id}/transcript/segments/{segment_id}/corrections/revert",
    response_model=ApiResponse[CorrectionRevertResponse],
    status_code=200,
    summary="Revert the latest transcript correction",
)
async def revert_correction(
    video_id: str = Path(..., description="YouTube video ID"),
    segment_id: int = Path(..., description="Transcript segment primary key"),
    language_code: str = Query(
        ...,
        description="BCP-47 language code, matched against the segment's ignoring case",
    ),
    service: TranscriptCorrectionService = Depends(get_transcript_correction_service),
    video_repo: VideoRepository = Depends(get_video_repository),
    segment_repo: TranscriptSegmentRepository = Depends(
        get_transcript_segment_repository
    ),
    session: AsyncSession = Depends(get_db),
) -> ApiResponse[CorrectionRevertResponse]:
    """Undo the newest correction still in effect on a transcript segment.

    A revert is an editor's undo (Feature 125): it records which correction it
    undid, and the segment reads the previous correction still in effect or, when
    none is left, its original text. Mentions the undone correction created go.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    segment_id : int
        Primary key of the transcript segment.
    language_code : str
        BCP-47 language code (required query parameter).
    service : TranscriptCorrectionService
        Correction service injected via the DI container.
    video_repo : VideoRepository
        Video repository injected via the DI container.
    segment_repo : TranscriptSegmentRepository
        Transcript segment repository injected via the DI container.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    ApiResponse[CorrectionRevertResponse]
        The revert audit record and resulting segment state.

    Raises
    ------
    NotFoundError
        If the video does not exist, or the segment's transcript can't be found (404).
    APIValidationError
        If no active correction exists to revert (422).
        If the segment doesn't belong to ``video_id`` / ``language_code``, with the
        code ``SEGMENT_TRANSCRIPT_MISMATCH`` (422); nothing is written.
    ConflictError
        If the segment's history needs ``chronovista corrections repair-history``,
        with the code ``CORRECTION_HISTORY_NEEDS_REPAIR`` (409); nothing is written.
    """
    if not await video_repo.exists(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    try:
        correction_db = await service.revert_correction(
            session,
            segment_id=segment_id,
            video_id=video_id,
            language_code=language_code,
        )
    except SegmentTranscriptMismatchError as e:
        raise _mismatch_error(e) from e
    except SegmentTranscriptMissingError as e:
        raise _transcript_not_found(e) from e
    except CorrectionHistoryNeedsRepairError as e:
        raise _needs_repair(e) from e
    except ValueError as e:
        raise _map_correction_error(e) from e

    response_data = CorrectionRevertResponse(
        correction=CorrectionAuditRecord.model_validate(correction_db),
        segment_state=await _segment_state(segment_repo, session, segment_id),
    )
    return ApiResponse[CorrectionRevertResponse](data=response_data)


@router.get(
    "/videos/{video_id}/transcript/segments/{segment_id}/corrections",
    response_model=ApiResponse[list[CorrectionAuditRecord]],
    status_code=200,
    summary="Get correction history for a segment",
)
async def get_correction_history(
    video_id: str = Path(..., description="YouTube video ID"),
    segment_id: int = Path(..., description="Transcript segment primary key"),
    language_code: str = Query(
        ...,
        description="BCP-47 language code, matched against the segment's ignoring case",
    ),
    limit: int = Query(default=50, ge=1, le=100, description="Items per page"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
    correction_repo: TranscriptCorrectionRepository = Depends(
        get_transcript_correction_repository
    ),
    service: TranscriptCorrectionService = Depends(get_transcript_correction_service),
    video_repo: VideoRepository = Depends(get_video_repository),
    session: AsyncSession = Depends(get_db),
) -> ApiResponse[list[CorrectionAuditRecord]]:
    """Get the correction history for a transcript segment.

    Returns an ordered list of all correction audit records for the
    specified segment, newest first. Returns an empty list if no
    corrections exist (no 404 for missing segments per FR-013).

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    segment_id : int
        Primary key of the transcript segment.
    language_code : str
        BCP-47 language code (required query parameter).
    limit : int
        Maximum number of items to return (1--100, default 50).
    offset : int
        Number of items to skip (default 0).
    correction_repo : TranscriptCorrectionRepository
        Transcript correction repository injected via the DI container.
    service : TranscriptCorrectionService
        Correction service, for the ``undone`` flags (Feature 125).
    video_repo : VideoRepository
        Video repository injected via the DI container.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    ApiResponse[list[CorrectionAuditRecord]]
        Paginated list of correction audit records with pagination metadata.

    Raises
    ------
    NotFoundError
        If the video does not exist (404).
    """
    if not await video_repo.exists(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)

    corrections = await correction_repo.get_by_segment(
        session,
        video_id=video_id,
        language_code=language_code,
        segment_id=segment_id,
        skip=offset,
        limit=limit,
    )
    total = await correction_repo.count_by_segment(
        session,
        video_id=video_id,
        language_code=language_code,
        segment_id=segment_id,
    )

    # Feature 125 (FR-009): "undone" is judged over the segment's whole history, so
    # an item reads the same on every page.
    undone = (
        await service.undone_corrections(session, segment_id=segment_id)
        if corrections
        else frozenset()
    )
    records = [
        CorrectionAuditRecord.model_validate(r).model_copy(
            update={"undone": r.id in undone}
        )
        for r in corrections
    ]

    return ApiResponse[list[CorrectionAuditRecord]](
        data=records,
        pagination=PaginationMeta(
            total=total,
            limit=limit,
            offset=offset,
            has_more=offset + limit < total,
        ),
    )


@router.get(
    "/videos/{video_id}/transcript/segments/{segment_id}/corrections/revert-preview",
    response_model=ApiResponse[RevertPreview],
    status_code=200,
    summary="Say where a revert of this segment would land",
)
async def preview_revert(
    video_id: str = Path(..., description="YouTube video ID"),
    segment_id: int = Path(..., description="Transcript segment primary key"),
    language_code: str = Query(
        ...,
        description="BCP-47 language code, matched against the segment's ignoring case",
    ),
    service: TranscriptCorrectionService = Depends(get_transcript_correction_service),
    video_repo: VideoRepository = Depends(get_video_repository),
    session: AsyncSession = Depends(get_db),
) -> ApiResponse[RevertPreview]:
    """Say where a revert would land: the previous correction, or the original.

    The same decision the revert makes (Feature 125, FR-008), read-only and without a
    lock, so the UI can say "Revert to the previous correction?" or "Revert to the
    original?" with the text the segment will read.

    Parameters
    ----------
    video_id : str
        YouTube video ID.
    segment_id : int
        Primary key of the transcript segment.
    language_code : str
        BCP-47 language code (required query parameter).
    service : TranscriptCorrectionService
        Correction service injected via the DI container.
    video_repo : VideoRepository
        Video repository injected via the DI container.
    session : AsyncSession
        Database session (injected).

    Returns
    -------
    ApiResponse[RevertPreview]
        The revert's target and the text the segment will read.

    Raises
    ------
    NotFoundError
        If the video does not exist, or the segment's transcript can't be found (404).
    APIValidationError
        With nothing in effect, ``NO_ACTIVE_CORRECTION`` (422); for a segment outside
        ``video_id`` / ``language_code``, ``SEGMENT_TRANSCRIPT_MISMATCH`` (422).
    ConflictError
        If the segment's history needs ``chronovista corrections repair-history``,
        ``CORRECTION_HISTORY_NEEDS_REPAIR`` (409).
    """
    if not await video_repo.exists(session, video_id):
        raise NotFoundError(resource_type="Video", identifier=video_id)
    try:
        target = await service.preview_revert(
            session,
            segment_id=segment_id,
            video_id=video_id,
            language_code=language_code,
        )
    except SegmentTranscriptMismatchError as e:
        raise _mismatch_error(e) from e
    except SegmentTranscriptMissingError as e:
        raise _transcript_not_found(e) from e
    except CorrectionHistoryNeedsRepairError as e:
        raise _needs_repair(e) from e
    except ValueError as e:
        raise _map_correction_error(e) from e
    return ApiResponse[RevertPreview](
        data=RevertPreview(target=target.kind, text=target.text)
    )
