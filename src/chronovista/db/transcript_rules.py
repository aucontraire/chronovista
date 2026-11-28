"""The rules for reading transcript rows, each defined once (registers M4 and T2).

**Effective text (M4).**
A segment reads as its correction when it is marked corrected and the correction is
not missing; otherwise it reads as its original text. An empty or blank correction is
still the correction: the cross-segment path writes ``" "`` when it moves all of a
segment's words into its neighbour, and falling back to the original would duplicate
those words (Feature 120 FR-016).

**Language codes (T2).** A code from outside matches a stored code ignoring case and
nothing else; below a lookup, a row's stored code is compared exactly.

Each rule has a Python form and an SQL form here, so the ORM model, the repositories
and the services can all import them without a cycle: this module imports nothing
from ``chronovista`` (the repositories import each other in a ring, so the language
rule cannot live in one).
"""

from __future__ import annotations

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
