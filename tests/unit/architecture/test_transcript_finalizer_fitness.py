"""One writer for a transcript's derived metadata, at every commit point (T1, T7).

A transcript's ``has_corrections``, ``correction_count`` and ``transcript_text`` are
derived from its segments. Before Feature 120 each correction path adjusted them in
place (``+1`` on every apply, ``-1`` only on a revert to the original), and the full
text was rebuilt on some paths only: 80 flags, 346 counts and 133 texts drifted.

Now ``TranscriptSegmentRepository.finalize_transcripts`` recomputes them from the
segments, and these guards keep it that way:

1. **The sole writer.** Only the finalizer assigns those attributes (the download path
   builds its row from the downloaded fields, not by assignment).
2. **Every batch commit point finalizes, in the one lock order** (FR-006b). In each
   function of ``batch_correction_service.py`` that commits, the proximity scopes are
   marked stale, then ``finalize_transcripts(`` runs, then ``commit(``. A correction
   call with ``finalize=False`` is only made where such a commit point follows.

Out of the guard's sight, by design: the per-item scope marking inside
``apply_correction`` / ``revert_correction`` (the mention rebase). The #420 tests and
the two-session test in ``tests/integration/services/test_transcript_rules.py`` cover
it on a real database. Mutations are logged in
``specs/120-transcript-rules/baseline-notes.md``.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src" / "chronovista"
DERIVED = frozenset({"has_corrections", "correction_count", "transcript_text"})
BATCH = "services/batch_correction_service.py"

#: Assignments to a derived attribute, per ``(module, function)``.
WRITERS: dict[tuple[str, str], int] = {
    ("repositories/transcript_segment_repository.py", "finalize_transcripts"): 3,
}

#: The functions in ``batch_correction_service.py`` that call ``commit(``, and their
#: exact ``finalize_transcripts(`` calls.
COMMIT_POINTS: dict[str, int] = {
    "apply_to_segments": 1,
    "_apply_cross_segment_corrections": 1,
    "_process_in_batches": 1,
    # Writes no segments; one call per chunk keeps its locks in key order (US5).
    "repair_metadata": 1,
}


def _tree(module: str) -> ast.Module:
    return ast.parse((SRC / module).read_text())


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def _call_name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return ""


def _calls(node: ast.AST, name: str) -> list[ast.Call]:
    """Calls to ``name(`` or ``x.name(``, in source order."""
    found = [
        call
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
        and (
            (isinstance(call.func, ast.Name) and call.func.id == name)
            or (isinstance(call.func, ast.Attribute) and call.func.attr == name)
        )
    ]
    return sorted(found, key=lambda call: (call.lineno, call.col_offset))


def test_only_the_finalizer_writes_derived_metadata() -> None:
    """Attribute assignment, a Core ``.values(<field>=...)`` and ``setattr`` with a
    field's name all count as writes. Mutations: add ``transcript.correction_count += 1``
    back in ``apply_correction``, or ``update(VideoTranscriptDB).values(
    correction_count=0)`` anywhere; each appears as a new writer and this goes red."""
    writers: Counter[tuple[str, str]] = Counter()
    for path in sorted(SRC.rglob("*.py")):
        module = str(path.relative_to(SRC))
        if "docs" in path.relative_to(SRC).parts:
            continue
        for function in _functions(ast.parse(path.read_text())):
            for node in ast.walk(function):
                targets: list[ast.expr] = []
                if isinstance(node, ast.Assign):
                    targets = list(node.targets)
                elif isinstance(node, ast.AugAssign | ast.AnnAssign):
                    targets = [node.target]
                for target in targets:
                    for attr in ast.walk(target):
                        if (
                            isinstance(attr, ast.Attribute)
                            and attr.attr in DERIVED
                            and isinstance(attr.ctx, ast.Store)
                        ):
                            writers[(module, function.name)] += 1
                if isinstance(node, ast.Call):
                    name = _call_name(node)
                    written = sum(k.arg in DERIVED for k in node.keywords)
                    if name == "values" and written:
                        writers[(module, function.name)] += written
                    elif (
                        name == "setattr"
                        and len(node.args) > 1
                        and isinstance(node.args[1], ast.Constant)
                        and node.args[1].value in DERIVED
                    ):
                        writers[(module, function.name)] += 1
    assert dict(writers) == WRITERS


#: Calls that write segments without finalizing (``finalize=False``), plus the per-item
#: callback the chunk loop runs.
_WRITES = ("apply_correction", "revert_correction", "process_fn")
#: Helpers that commit on their own: nothing may be pending when one is called.
_SELF_COMMITTING = ("_apply_cross_segment_corrections",)


def _events(function: ast.AST) -> list[tuple[int, int, str]]:
    """The function's writes, scope marks, finalizes, commits and self-committing
    helper calls, in source order. Nested functions are not entered: a callback's
    writes are the loop's ``process_fn`` call."""
    nested = {
        id(n) for f in _functions(function) if f is not function for n in ast.walk(f)
    }
    kinds = {
        "invalidate_proximity_scopes": "S",
        "finalize_transcripts": "F",
        "commit": "C",
        **dict.fromkeys(_WRITES, "W"),
        **dict.fromkeys(_SELF_COMMITTING, "H"),
    }
    events = []
    for call in ast.walk(function):
        if not isinstance(call, ast.Call) or id(call) in nested:
            continue
        name = (
            call.func.id
            if isinstance(call.func, ast.Name)
            else call.func.attr if isinstance(call.func, ast.Attribute) else ""
        )
        if name in kinds:
            events.append((call.lineno, call.col_offset, kinds[name]))
    return sorted(events)


def _violations(name: str, events: list[tuple[int, int, str]]) -> list[str]:
    found: list[str] = []
    pending = False  # writes since the last finalize
    finalized_at: int | None = None
    for line, _col, kind in events:
        if kind == "W":
            pending, finalized_at = True, None
        elif kind == "S" and finalized_at is not None:
            found.append(f"{name}:{line}: scopes marked after the transcripts")
        elif kind == "F":
            pending, finalized_at = False, line
        elif kind == "H" and pending:
            found.append(f"{name}:{line}: a self-committing helper over pending writes")
        elif kind == "C":
            if pending:
                found.append(f"{name}:{line}: commit over unfinalized writes")
            finalized_at = None
    return found


def test_every_batch_commit_point_finalizes_after_its_scopes() -> None:
    """Every ``commit(`` in a committing function of the batch service is preceded,
    since the previous commit, by a ``finalize_transcripts(`` after the last write,
    with no scope marked between that finalize and the commit; and no self-committing
    helper is called over writes not yet finalized.

    Mutations: delete a chunk's finalize; move a scope mark after it; or call the
    cross-segment helper before ``apply_to_segments``' Step 3a. Each goes red.
    """
    committing = {f.name: f for f in _functions(_tree(BATCH)) if _calls(f, "commit")}
    assert set(committing) == set(COMMIT_POINTS)
    problems: list[str] = []
    for name, function in committing.items():
        assert (
            len(_calls(function, "finalize_transcripts")) == COMMIT_POINTS[name]
        ), name
        problems += _violations(name, _events(function))
    assert not problems, problems


def test_finalize_false_is_only_used_where_a_commit_point_finalizes() -> None:
    """Each ``finalize=False`` call is judged by the innermost function containing it:
    that function finalizes itself, or it is a callback its enclosing function hands
    to ``_process_in_batches`` (which finalizes the chunk). Mutation: add
    ``finalize=False`` to a call in a function that never finalizes; this goes red."""
    tree = _tree(BATCH)
    functions = _functions(tree)
    handed: set[int] = set()
    for function in functions:
        for loop_call in _calls(function, "_process_in_batches"):
            names = {a.id for a in loop_call.args if isinstance(a, ast.Name)}
            handed |= {
                id(f)
                for f in _functions(function)
                if f is not function and f.name in names
            }

    def innermost(call: ast.Call) -> ast.FunctionDef | ast.AsyncFunctionDef:
        containing = [f for f in functions if any(n is call for n in ast.walk(f))]
        return min(containing, key=lambda f: len(list(ast.walk(f))))

    deferring = [
        call
        for name in ("apply_correction", "revert_correction")
        for call in _calls(tree, name)
        if any(
            k.arg == "finalize"
            and isinstance(k.value, ast.Constant)
            and k.value.value is False
            for k in call.keywords
        )
    ]
    assert deferring, "the batch paths defer finalizing to their commit points"
    for call in deferring:
        function = innermost(call)
        own_finalize = bool(_calls(function, "finalize_transcripts"))
        assert (
            own_finalize or id(function) in handed
        ), f"{function.name}:{call.lineno}: finalize=False with no commit point"


def test_finalize_false_appears_only_in_the_batch_service() -> None:
    """A caller that defers finalizing must own a commit point that finalizes; only the
    batch service's are checked above. Mutation: pass ``finalize=False`` from a router
    or CLI command; this goes red."""
    outside = []
    for path in sorted(SRC.rglob("*.py")):
        module = str(path.relative_to(SRC))
        if module.startswith("docs/") or module == BATCH:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and any(
                k.arg == "finalize"
                and isinstance(k.value, ast.Constant)
                and k.value.value is False
                for k in node.keywords
            ):
                outside.append((module, node.lineno))
    assert not outside, outside


CORRECTION = "services/transcript_correction_service.py"


def _first_awaited_call(function: ast.AST) -> str:
    for node in ast.walk(function):
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            func = node.value.func
            return (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
    return ""


def test_history_writers_lock_the_segment_before_anything_else() -> None:
    """Feature 125 (FR-007, P1 amended): ``apply_correction`` and ``revert_correction``
    lock the segment before any read or write, so two writers of one history run in
    turn and segments come before scopes. Mutation: move ``lock_for_history`` below
    the segment read (or delete it); this goes red."""
    functions = {f.name: f for f in _functions(_tree(CORRECTION))}
    for name in ("apply_correction", "revert_correction"):
        assert _first_awaited_call(functions[name]) == "lock_for_history", name


def test_every_batch_chunk_locks_its_segments_before_scopes_and_writes() -> None:
    """Feature 125 (FR-007): every chunk loop passes ``lock_segment`` and locks before
    its first item; every other batch function that writes a history or marks a scope
    locks first. A chunk that took S1, then a scope, then S2 deadlocked with a single
    correction on S2 (T019). Mutation: drop ``lock_segment=`` from a loop call, or the
    up-front lock in ``apply_to_segments``; this goes red."""
    tree = _tree(BATCH)
    loop_calls = _calls(tree, "_process_in_batches")
    assert loop_calls
    assert all(any(k.arg == "lock_segment" for k in c.keywords) for c in loop_calls)

    # Callbacks handed to the loop run inside a chunk that already locked them.
    handed = {a.id for c in loop_calls for a in c.args if isinstance(a, ast.Name)}
    problems = []
    for function in _functions(tree):
        if function.name in handed:
            continue
        events = [e for e in _events(function) if e[2] in ("S", "W")]
        if not events:
            continue
        locks = [c.lineno for c in _calls(function, "lock_for_history")]
        if not locks or min(locks) > events[0][0]:
            problems.append(f"{function.name}:{events[0][0]}")
    assert not problems, problems
