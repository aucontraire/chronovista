"""Single-source fitness guard for the undo rule (Feature 125, #431, register T8).

A revert is an editor's undo. Which corrections are in effect, and what the next
revert undoes and returns to, is decided by one rule, ``correction_undo_state`` in
``db/transcript_rules.py``. Its readers are the single revert, the revert preview, the
history API's "undone" flags, batch revert, the history repair and the T8 audit check.
A reader that decided for itself (for instance by comparing version numbers, as the
pre-125 revert did with ``version_number == 1``) could disagree with the others, and
#431 was exactly that: the revert's own reading of the history toggled where the user
expected an undo.

Counts are exact, per file, and pinned as each reader lands: a new reader, a lost one
or a hand-rolled copy changes a count and fails here. Each count says why it is what
it is. The behavioural proof is the property test in ``tests/unit/db/test_transcript_rules.py``
and ``tests/integration/services/test_revert_undo.py``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import chronovista

_SRC = Path(chronovista.__file__).parent
_RULE = "correction_undo_state"
_LINK = "reverts_correction_id"
_MARKER = "history-repair (#431)"

#: Callers of the rule, outside its home (where it is defined).
_EXPECTED_RULE_CALLS: dict[str, int] = {
    # T8-history-derives-text (history_state_violations) and the export's "undone"
    # column (undone_correction_ids): each judges a segment by the rule itself
    "repositories/transcript_correction_repository.py": 2,
    # _undo_state (the revert, its preview, the history's "undone" flags, batch
    # revert's revert_outcome); the repair's candidate survey; and its planner, which
    # judges the repaired history it would write
    "services/transcript_correction_service.py": 3,
}

#: Reads of the stored link (``<x>.reverts_correction_id``). The rule reads it, the
#: repository's row conversion hands it to the rule, and the create model validates it.
#: Writers pass it by keyword, which is not a read.
_EXPECTED_LINK_READS: dict[str, int] = {
    "db/transcript_rules.py": 1,  # correction_undo_state
    "models/transcript_correction.py": 2,  # TranscriptCorrectionCreate.validate_revert_link
    # undo_record; link_revert / mark_revert_as_repair, whose WHERE only touches a
    # revert that has no link yet (the repair writes links; it must not overwrite
    # one); and unlinked_revert_count, what the repair waits on before VALIDATE
    "repositories/transcript_correction_repository.py": 4,
    # corrections export writes the link as a column (FR-022); display, not a decision
    "services/batch_correction_service.py": 1,
    # the history repair, the one writer of links on legacy rows: its candidate survey
    # finds unlinked reverts, and its planner replays the history to link them and
    # skips copies an existing link already undid (a second run, D3)
    "services/transcript_correction_service.py": 6,
}

#: Comparisons on ``version_number`` in services, repositories, API and CLI code
#: (Python or SQLAlchemy expressions). The pre-125 revert decided "back to the
#: original" by ``version_number == 1``; T020 removed it. Nothing may decide what a
#: revert undoes by version.
_EXPECTED_VERSION_COMPARISONS: dict[str, int] = {}

#: The link named as a string (``getattr``, ``row._mapping[...]``, ``model_dump()``
#: keys, raw SQL): a way to read it that the attribute count above cannot see.
_EXPECTED_LINK_STRINGS: dict[str, int] = {
    # The schema itself: the FK's column list, the partial index's column and
    # predicate, and the check constraint's text. Definitions, not reads.
    "db/models.py": 4,
    "services/batch_correction_service.py": 1,  # the export's CSV header (FR-022)
    # the repair's planner simulates the linked history (model_copy update key)
    "services/transcript_correction_service.py": 1,
}


def _modules() -> list[tuple[str, ast.Module]]:
    return [
        (path.relative_to(_SRC).as_posix(), ast.parse(path.read_text(encoding="utf-8")))
        for path in sorted(_SRC.rglob("*.py"))
        if "docs" not in path.relative_to(_SRC).parts
    ]


def _count(predicate: object) -> dict[str, int]:
    counts: dict[str, int] = {}
    for rel, tree in _modules():
        n = sum(1 for node in ast.walk(tree) if predicate(node))  # type: ignore[operator]
        if n:
            counts[rel] = n
    return counts


def _is_rule_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    return name == _RULE


def _is_link_read(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == _LINK
        and isinstance(node.ctx, ast.Load)
    )


def _is_version_comparison(node: ast.AST) -> bool:
    if not isinstance(node, ast.Compare):
        return False
    sides = [node.left, *node.comparators]
    return any(
        isinstance(side, ast.Attribute) and side.attr == "version_number"
        for side in sides
    )


def test_the_undo_rule_has_exactly_its_readers() -> None:
    calls = {
        rel: n
        for rel, n in _count(_is_rule_call).items()
        if rel != "db/transcript_rules.py"
    }
    assert calls == _EXPECTED_RULE_CALLS, (
        "correction_undo_state call sites changed. Every reader of 'which correction "
        "is in effect' goes through the one rule; pin a new reader here with its reason, "
        "or route the new code through the rule instead of deciding for itself."
    )


def test_the_rule_is_never_imported_under_another_name() -> None:
    """An alias would hide its calls from the count above."""
    aliased = [
        rel
        for rel, tree in _modules()
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == _RULE and alias.asname not in (None, _RULE)
    ]
    assert aliased == []


def test_the_rule_is_defined_once() -> None:
    defined = [
        rel
        for rel, tree in _modules()
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name == _RULE
    ]
    assert defined == ["db/transcript_rules.py"]


def test_the_stored_link_is_read_only_where_pinned() -> None:
    reads = {
        rel: n
        for rel, n in _count(_is_link_read).items()
        if not rel.startswith("db/migrations/")
    }
    assert reads == _EXPECTED_LINK_READS, (
        "reverts_correction_id is read somewhere new. Code that follows the link "
        "itself is a second copy of the undo rule; read the state from "
        "correction_undo_state instead, or pin a reader that only displays the link."
    )


def test_nothing_decides_a_revert_by_version_number() -> None:
    comparisons = {
        rel: n
        for rel, n in _count(_is_version_comparison).items()
        if rel.startswith(("services/", "repositories/", "api/", "cli/"))
    }
    assert comparisons == _EXPECTED_VERSION_COMPARISONS, (
        "A version_number comparison appeared or disappeared in services/api/cli. "
        "What a revert undoes is decided by correction_undo_state, never by version."
    )


def test_the_link_is_not_read_by_name() -> None:
    def names_the_link(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and _LINK in node.value
        )

    named = {
        rel: n
        for rel, n in _count(names_the_link).items()
        if not rel.startswith("db/migrations/")
    }
    assert named == _EXPECTED_LINK_STRINGS, (
        "reverts_correction_id is named in a string (getattr, a row mapping, raw "
        "SQL). Read the undo state from correction_undo_state instead."
    )


def test_the_repair_marker_is_spelled_once_in_application_code() -> None:
    spelled = sorted(
        rel
        for rel, tree in _modules()
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and _MARKER in node.value
    )
    application = [rel for rel in spelled if not rel.startswith("db/migrations/")]
    migrations = [rel for rel in spelled if rel.startswith("db/migrations/")]
    assert application == [
        "models/enums.py"
    ], "The repair marker is spelled outside models/enums.py; import REPAIR_NOTE."
    assert len(migrations) == 1, "Only the Feature 125 migration repeats the literal."
