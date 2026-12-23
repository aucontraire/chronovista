"""The rules for reading transcript rows, each defined once (registers M4 and T2).

**Effective text (M4).**
A segment reads as its correction when it is marked corrected and the correction is
not missing; otherwise it reads as its original text. An empty or blank correction is
still the correction: the cross-segment path writes ``" "`` when it moves all of a
segment's words into its neighbour, and falling back to the original would duplicate
those words (Feature 120 FR-016).

**Language codes (T2).** A code from outside matches a stored code ignoring case and
nothing else; below a lookup, a row's stored code is compared exactly.

**Edited (Feature 126).** A segment is edited when it is corrected or has correction
history, which is when its row shows a Corrected or Reverted badge. :func:`edited_segment_sql`
selects them for the transcript's step-through control.

**Undo (T8, Feature 125).** A revert is an editor's undo: it removes the newest
correction still in effect, never a revert. :func:`correction_undo_state` decides
which corrections are in effect and what the next revert returns to, for every reader.

Each rule has a Python form and an SQL form here, so the ORM model, the repositories
and the services can all import them without a cycle: this module imports nothing
from ``chronovista`` (the repositories import each other in a ring, so the language
rule cannot live in one).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import SQLColumnExpression, and_, case, func, not_, or_
from sqlalchemy.sql.elements import ColumnElement


def segment_effective_text(
    text: str, corrected_text: str | None, has_correction: bool
) -> str:
    """Return the text a segment reads as.

    Parameters
    ----------
    text : str
        The segment's original text.
    corrected_text : str | None
        The segment's correction, if any.
    has_correction : bool
        Whether the segment is marked corrected.

    Returns
    -------
    str
        ``corrected_text`` when the segment is corrected and the correction is not
        missing (an empty or blank correction counts), otherwise ``text``.
    """
    if has_correction and corrected_text is not None:
        return corrected_text
    return text


def effective_text_sql(
    text: SQLColumnExpression[str],
    corrected_text: SQLColumnExpression[str | None],
    has_correction: SQLColumnExpression[bool],
) -> ColumnElement[str]:
    """Return the SQL twin of :func:`segment_effective_text`.

    Parameters
    ----------
    text : SQLColumnExpression[str]
        The original-text column (ORM attribute, aliased or Core column).
    corrected_text : SQLColumnExpression[str | None]
        The correction column.
    has_correction : SQLColumnExpression[bool]
        The corrected-flag column.

    Returns
    -------
    ColumnElement[str]
        ``CASE WHEN has_correction AND corrected_text IS NOT NULL THEN corrected_text
        ELSE text END``.
    """
    return case(
        (and_(has_correction.is_(True), corrected_text.is_not(None)), corrected_text),
        else_=text,
    )


def effective_text_ilike_sql(
    text: SQLColumnExpression[str],
    corrected_text: SQLColumnExpression[str | None],
    has_correction: SQLColumnExpression[bool],
    pattern: str,
) -> ColumnElement[bool]:
    """Return ``effective_text_sql(...) ILIKE pattern``, in a form the planner can use.

    Equal to the ``CASE`` form, but written as one plain ``ILIKE`` per side of the rule.
    The planner then uses each column's trigram index and estimates the match count from
    it. The ``CASE`` form's estimate was a few rows where there were tens of thousands,
    which made a search results page about ten times slower (measured on a production
    copy, Feature 120).

    Parameters
    ----------
    text, corrected_text, has_correction : SQLColumnExpression
        The segment's columns, as for :func:`effective_text_sql`.
    pattern : str
        An ``ILIKE`` pattern, already escaped.

    Returns
    -------
    ColumnElement[bool]
        Whether the segment's effective text matches ``pattern``.
    """
    corrected = and_(has_correction.is_(True), corrected_text.is_not(None))
    return or_(
        and_(not_(corrected), text.ilike(pattern)),
        and_(corrected, corrected_text.ilike(pattern)),
    )


def edited_segment_sql(
    has_correction: SQLColumnExpression[bool],
    has_history: ColumnElement[bool],
) -> ColumnElement[bool]:
    """Select segments that are corrected or have correction history (Feature 126).

    A segment is *edited* when a correction is in effect or it has at least one
    correction record: exactly the segments whose row shows a Corrected or Reverted
    badge. The browser splits them into corrected and reverted with the badge's own
    rule; this predicate only decides membership.

    While T8 holds, a corrected segment always has history, so the history test alone
    would select the same rows. The flag is included so that any segment flagged
    corrected without a correction row is still selected, agreeing with its badge, which
    reads the flag. Such a row is outside T8's check and the history repair, which both
    examine segments that have correction rows.

    Parameters
    ----------
    has_correction : SQLColumnExpression[bool]
        The segment's corrected-flag column.
    has_history : ColumnElement[bool]
        The caller's ``EXISTS`` over the segment's correction rows. It is passed in
        because this module imports nothing from ``chronovista``.

    Returns
    -------
    ColumnElement[bool]
        ``has_correction IS true OR has_history``.
    """
    return or_(has_correction.is_(True), has_history)


def language_code_matches(
    column: SQLColumnExpression[str] | SQLColumnExpression[str | None], code: str
) -> ColumnElement[bool]:
    """Compare a stored language code with one that came from outside (register T2).

    Both sides are lowercased and nothing else is normalized, so ``es-mx`` finds a
    transcript stored as ``es-MX`` while ``es_MX`` finds nothing (Feature 120 FR-001).
    Use it wherever a code from a user, a request or a command option selects rows.
    Below a lookup, a row's stored code is compared exactly: the composite foreign keys
    make a segment's and a correction's code byte-equal to their transcript's.

    Parameters
    ----------
    column : SQLColumnExpression[str] | SQLColumnExpression[str | None]
        The stored ``language_code`` column (nullable on mentions: a manual mention
        has none, and ``lower(NULL)`` matches nothing).
    code : str
        The code from outside.

    Returns
    -------
    ColumnElement[bool]
        ``lower(column) = lower(code)``.
    """
    return func.lower(column) == code.lower()


def language_codes_equal(stored: str, given: str) -> bool:
    """The Python twin of :func:`language_code_matches`, for codes already in hand.

    It has one caller today (the correction service's segment check). It still lives
    here because the T2 guard forbids folding a language code anywhere else.

    Parameters
    ----------
    stored : str
        A stored ``language_code``.
    given : str
        A code from outside (a request or command option).

    Returns
    -------
    bool
        Whether they are equal ignoring case, and nothing else.
    """
    return stored.lower() == given.lower()


class UndoRecord(BaseModel):
    """One correction record, as the undo rule reads it.

    ``is_revert`` and ``is_repair`` are decided by the caller that builds the record
    (the correction repository), because this module imports nothing from
    ``chronovista``: ``is_revert`` is ``correction_type == CorrectionType.REVERT`` and
    ``is_repair`` is ``correction_note == REPAIR_NOTE``.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID
    segment_id: int | None
    version_number: int
    is_revert: bool
    is_repair: bool
    reverts_correction_id: UUID | None
    original_text: str
    corrected_text: str


class RevertTargetKind(str, Enum):
    """What a revert returns a segment to."""

    PREVIOUS_CORRECTION = "previous_correction"
    """Another correction stays in effect below the one undone."""

    ORIGINAL = "original"
    """Nothing stays in effect: the segment reads its original text, uncorrected."""


class RevertTarget(BaseModel):
    """Where the next revert lands, and the text the segment reads after it."""

    model_config = ConfigDict(frozen=True)

    kind: RevertTargetKind
    text: str


class CorrectionUndoState(BaseModel):
    """A segment's undo state, derived from its correction history. Nothing stored.

    Attributes
    ----------
    in_effect : list[UUID]
        Non-revert records that no revert undid, oldest first.
    top : UUID | None
        The newest record in effect: what the next revert undoes.
    undone : frozenset[UUID]
        Corrections a revert undid.
    revert_target : RevertTarget | None
        Where the next revert lands; ``None`` when nothing is in effect.
    expected_corrected : bool
        Whether the segment should be marked corrected.
    expected_text : str | None
        The corrected text the segment should hold; ``None`` when uncorrected.
    needs_history_repair : bool
        The history holds something this rule will not guess about: a revert with no
        link that is not a repair record, a link it cannot follow, or corrections in
        effect that do not chain (each starting from the text the one below produced,
        the first from the original). Writers refuse; the other fields are not trusted.
    """

    model_config = ConfigDict(frozen=True)

    in_effect: list[UUID]
    top: UUID | None
    undone: frozenset[UUID]
    revert_target: RevertTarget | None
    expected_corrected: bool
    expected_text: str | None
    needs_history_repair: bool


def correction_undo_state(
    records: Iterable[UndoRecord], *, original_text: str
) -> CorrectionUndoState:
    """Return a segment's undo state from its correction records.

    The contract: corrections push onto an undo stack and reverts pop it. Each revert
    stores the correction it undid, so the corrections in effect are the non-revert
    records no revert links to, and the top of the stack is the newest of them.
    Records are ordered by version, then id (UUIDv7, creation order), whatever order
    they arrive in.

    A revert returns the segment to ``top.original_text``. That is exactly the text
    under the top: a correction records the effective text when it is applied, and it
    can become the top again only after everything above it was undone (a revert only
    removes the top), so the text under it has not changed since. When nothing else is
    in effect, that text is the segment's original and the segment ends uncorrected.

    The rule checks that claim rather than assume it: the corrections in effect, oldest
    first, must read as one chain of edits, each starting from the text the one below
    it produced. A history that breaks the chain (two first corrections that raced,
    with the same or different texts) needs repair: following it would land a revert
    on text the segment never read as.

    The first link is deliberately not checked against the original. A segment's raw
    text can change after a correction was recorded (the whitespace backfill, #293,
    rewrote it in place), so on production 141 of 18,023 segments with a history
    have a first correction that starts from an older spelling of the raw text
    (measured 2026-12-18). Checking it would refuse reverts on clean histories. What
    it would catch, a revert that undid a record below the top, no writer can
    produce: a revert links the top under the segment lock, and so does the repair.
    For the same reason a revert to the original lands on ``original_text``, the
    segment's raw text now, not on the oldest record's before text.

    A repair record (written by ``corrections repair-history``) is a revert too. A
    linked one undoes its target like any revert; an unlinked one documents a reset
    and leaves the stack as it is.

    Parameters
    ----------
    records : Iterable[UndoRecord]
        Every correction record of one segment.
    original_text : str
        The segment's raw text now (``transcript_segments.text``): what it reads as
        when nothing is in effect.

    Returns
    -------
    CorrectionUndoState
        The derived state. When ``needs_history_repair`` is true, writers refuse.
    """
    ordered = sorted(records, key=lambda r: (r.version_number, r.id))
    position = {r.id: i for i, r in enumerate(ordered)}
    by_id = {r.id: r for r in ordered}
    undone: set[UUID] = set()
    needs_repair = False

    for index, record in enumerate(ordered):
        if not record.is_revert:
            continue
        link = record.reverts_correction_id
        if link is None:
            needs_repair = needs_repair or not record.is_repair
            continue
        target = by_id.get(link)
        if (
            target is None
            or target.is_revert
            or target.segment_id != record.segment_id
            or position[link] > index
            or link in undone
        ):
            needs_repair = True
            continue
        undone.add(link)

    corrections = [r for r in ordered if not r.is_revert]
    in_effect = [r for r in corrections if r.id not in undone]

    for below, above in zip(in_effect, in_effect[1:], strict=False):
        if above.original_text != below.corrected_text:
            needs_repair = True

    top = in_effect[-1] if in_effect else None
    revert_target: RevertTarget | None = None
    if top is not None and len(in_effect) > 1:
        revert_target = RevertTarget(
            kind=RevertTargetKind.PREVIOUS_CORRECTION, text=top.original_text
        )
    elif top is not None:
        revert_target = RevertTarget(kind=RevertTargetKind.ORIGINAL, text=original_text)
    return CorrectionUndoState(
        in_effect=[r.id for r in in_effect],
        top=top.id if top is not None else None,
        undone=frozenset(undone),
        revert_target=revert_target,
        expected_corrected=top is not None,
        expected_text=top.corrected_text if top is not None else None,
        needs_history_repair=needs_repair,
    )


def segment_agrees_with_history(
    state: CorrectionUndoState,
    *,
    has_correction: bool,
    corrected_text: str | None,
    fold: Callable[[str], str],
) -> bool:
    """Whether a segment's stored state is what its history derives (T8).

    Used by the revert, which refuses when they disagree (a revert would otherwise
    land somewhere other than its preview says), by the history repair and by the T8
    audit check.

    Texts are compared through ``fold``, the stored-text normalization
    (``utils.text.normalize_segment_text``; this module imports nothing from
    ``chronovista``). The whitespace backfill (#293) normalized stored corrections in
    place but not the correction records, so on production 19 segments' stored text
    differs from their top record only in whitespace (measured 2026-12-18): that is
    agreement, not drift.

    Parameters
    ----------
    state : CorrectionUndoState
        The state derived from the segment's history.
    has_correction : bool
        The segment's stored flag.
    corrected_text : str | None
        The segment's stored correction.
    fold : Callable[[str], str]
        The stored-text normalization both sides are compared through.

    Returns
    -------
    bool
        False when the history needs repair, the flag differs, or a corrected
        segment's text differs from the top correction's.
    """
    if state.needs_history_repair or has_correction != state.expected_corrected:
        return False
    if not has_correction:
        return True
    if corrected_text is None or state.expected_text is None:
        return corrected_text == state.expected_text
    return fold(corrected_text) == fold(state.expected_text)
