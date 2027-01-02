"""One definition of what a segment reads as (register M4, Feature 120 FR-015, SC-005).

A segment reads as its correction when it is marked corrected and the correction is
not missing, and as its original text otherwise. The rule lives in
``db/transcript_rules.py`` (``segment_effective_text`` and its SQL twin
``effective_text_sql``). Before Feature 120 about twenty functions spelled it out
themselves, and they disagreed for an empty or missing correction.

The guards:

1. **No branch or fallback on the correction column outside the home.** A decision
   reads ``corrected_text`` (as an attribute, through ``getattr`` or by a string key)
   inside a conditional expression, an ``or`` fallback, a ``case``/``coalesce``/
   ``nullif`` call, or an ``if`` statement that tests it (or tests ``has_correction``
   and reads it in a branch); or it is raw SQL, possibly built from several string
   pieces, with ``CASE``/``COALESCE`` over ``corrected_text``. Docstrings are skipped,
   and only outermost shapes count. The allowlist pins each exception by its exact
   source, so changing one is a reviewed change.
2. **SC-005's site list.** Each function that decides what a segment reads as calls the
   home.
3. **Exact call counts per file** (constitution, single-source operations).

Not seen: a helper taking the fields as plain parameters (``corrected_text`` is also the
usual name for a correction's new text, so a bare name can't count as a read), a local
alias of the column, and code outside ``src/chronovista`` (``scripts/``). The site
list and the counts cover the existing sites. A fourth test checks that every call
passes the three fields in the rule's order, which mypy can't see (two are
``str | None``). Mutations are logged in
``specs/120-transcript-rules/baseline-notes.md``.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "chronovista"
HOME = "db/transcript_rules.py"
HOME_NAMES = frozenset(
    {"segment_effective_text", "effective_text_sql", "effective_text_ilike_sql"}
)
FIELD = "corrected_text"
RAW_SQL = re.compile(r"(?is)\b(case|coalesce)\b.*corrected_text")

#: ``(module, qualified function)``: the exact source of each allowed shape, and why.
ALLOWED: dict[tuple[str, str], list[str]] = {
    # Filters correction *records* whose two sides differ, not a segment's text.
    ("cli/correction_commands.py", "analyze_diffs._run"): [
        "c.correction_type != 'revert' and c.correction_type != 'revert_to_original' "
        "and (c.correction_type != 'revert_to_prior') "
        "and (c.original_text != c.corrected_text)",
    ],
    # Feature 125: the history repair links a legacy revert by where it landed, a
    # comparison of correction *records'* texts, not of what a segment reads as.
    ("services/transcript_correction_service.py", "_plan_history_repair"): [
        "if stack and by_id[stack[-1]].original_text == r.corrected_text:\n"
        "    links.append((r.id, stack.pop()))\n"
        "else:\n"
        "    marks.append(r.id)",
    ],
    # Feature 125: the revert (and its preview) hand the segment's stored columns to the T8 comparison
    # in the home (stored state against what the history derives); it does not
    # decide what the segment reads as.
    ("services/transcript_correction_service.py", "_agreeing_state"): [
        "if not segment_agrees_with_history(state, "
        "has_correction=segment.has_correction, "
        "corrected_text=segment.corrected_text, fold=normalize_segment_text):\n"
        "    return (history, None)",
    ],
    # Feature 125: the no-op rule compares a correction *record's* two sides (a revert
    # may leave them equal); it does not decide what a segment reads as.
    ("models/transcript_correction.py", "validate_corrected_text_differs"): [
        "if self.corrected_text == self.original_text and (not is_revert):\n"
        "    raise ValueError('corrected_text must differ from original_text; no-op "
        "corrections are not permitted')",
    ],
    # Compares a correction *pattern's* two sides (correction records), not a segment.
    ("services/cross_segment_discovery.py", "_discover_from_patterns"): [
        "entity_lower in p.original_text.lower() or entity_lower in "
        "p.corrected_text.lower()",
    ],
}

#: SC-005: the functions that decide what a segment reads as, all through the home.
#: The plan counted 32 decision sites; several sat in one function (11 of the batch
#: service's are in seven functions), which is why there are fewer functions.
SITES: frozenset[tuple[str, str]] = frozenset(
    {
        ("api/routers/search.py", "_display_text"),
        ("api/routers/transcript_corrections.py", "_segment_state"),
        ("api/routers/transcripts.py", "get_transcript_segments"),
        ("models/transcript_segment.py", "display_text"),
        ("repositories/entity_mention_repository.py", "_effective_segment_text"),
        ("repositories/transcript_correction_repository.py", "get_correction_patterns"),
        ("repositories/transcript_segment_repository.py", "find_by_text_pattern"),
        ("repositories/transcript_segment_repository.py", "count_whole_word_matches"),
        (
            "repositories/transcript_segment_repository.py",
            "find_candidate_video_ids_for_cross_segment",
        ),
        ("repositories/transcript_segment_repository.py", "_segment_text_matches"),
        ("repositories/transcript_segment_repository.py", "get_adjacent_segment_text"),
        ("repositories/transcript_segment_repository.py", "_full_texts"),
        ("repositories/transcript_segment_repository.py", "blank_corrected_segments"),
        ("services/batch_correction_service.py", "find_matching_segments"),
        ("services/batch_correction_service.py", "apply_to_segments"),
        ("services/batch_correction_service.py", "find_and_replace._compute_new_text"),
        ("services/batch_correction_service.py", "find_and_replace._apply_one"),
        ("services/batch_correction_service.py", "_batch_fetch_context_segments"),
        ("services/batch_correction_service.py", "_find_cross_segment_matches"),
        ("services/batch_correction_service.py", "_apply_cross_segment_corrections"),
        ("services/cross_segment_discovery.py", "_effective_text"),
        # No caller in src (the batched variant replaced it); kept, and on the rule.
        ("services/cross_segment_discovery.py", "_find_adjacent_pairs"),
        ("services/entity_mention_scan_service.py", "_fetch_segment_batch"),
        ("services/entity_mention_scan_service.py", "_find_segments_to_read"),
        ("services/phonetic_matcher.py", "match_entity"),
        ("services/transcript_correction_service.py", "apply_correction"),
        ("services/transcript_correction_service.py", "revert_correction"),
        ("services/transcript_text_index.py", "effective_text"),
    }
)

#: Calls to the home, per ``(module, name)``.
CALLS: dict[tuple[str, str], int] = {
    ("api/routers/search.py", "segment_effective_text"): 1,
    ("api/routers/transcript_corrections.py", "segment_effective_text"): 1,
    ("api/routers/transcripts.py", "segment_effective_text"): 1,
    ("models/transcript_segment.py", "segment_effective_text"): 1,
    ("repositories/entity_mention_repository.py", "effective_text_sql"): 1,
    ("repositories/transcript_correction_repository.py", "effective_text_sql"): 1,
    ("repositories/transcript_segment_repository.py", "effective_text_sql"): 6,
    ("repositories/transcript_segment_repository.py", "effective_text_ilike_sql"): 1,
    # +1 (Feature 125): the batch revert's dry run shows each segment's current text
    ("services/batch_correction_service.py", "segment_effective_text"): 12,
    ("services/cross_segment_discovery.py", "effective_text_sql"): 2,
    ("services/cross_segment_discovery.py", "segment_effective_text"): 1,
    ("services/entity_mention_scan_service.py", "effective_text_sql"): 2,
    ("services/phonetic_matcher.py", "segment_effective_text"): 1,
    # +3 (Feature 125): the history repair reads the segment's text now (the planner's
    # no-op repair records), and its reset reads the text before and after
    ("services/transcript_correction_service.py", "segment_effective_text"): 6,
    ("services/transcript_text_index.py", "segment_effective_text"): 1,
}


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _reads_correction(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if (
            isinstance(n, ast.Attribute)
            and n.attr == FIELD
            and isinstance(n.ctx, ast.Load)
        ):
            return True
        if (
            isinstance(n, ast.Call)
            and _call_name(n) == "get"
            and n.args
            and isinstance(n.args[0], ast.Constant)
            and n.args[0].value == FIELD
        ):
            return True
        if (
            isinstance(n, ast.Call)
            and _call_name(n) == "getattr"
            and len(n.args) > 1
            and isinstance(n.args[1], ast.Constant)
            and n.args[1].value == FIELD
        ):
            return True
        if (
            isinstance(n, ast.Subscript)
            and isinstance(n.slice, ast.Constant)
            and n.slice.value == FIELD
        ):
            return True
    return False


def _tests_the_flag(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Attribute) and n.attr == "has_correction"
        for n in ast.walk(node)
    )


def _string(node: ast.AST) -> str | None:
    """A string literal, f-string or ``+`` chain of them, as one string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _string(node.left), _string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _is_shape(node: ast.AST, docstrings: set[int]) -> bool:
    if isinstance(node, ast.IfExp):
        return _reads_correction(node)
    if isinstance(node, ast.If):
        branches = ast.Module(body=node.body + node.orelse, type_ignores=[])
        return _reads_correction(node.test) or (
            _tests_the_flag(node.test) and _reads_correction(branches)
        )
    if isinstance(node, ast.BoolOp):
        return _reads_correction(node)
    if isinstance(node, ast.Call) and _call_name(node) in {
        "case",
        "coalesce",
        "nullif",
    }:
        return _reads_correction(node)
    text = _string(node)
    return (
        text is not None and id(node) not in docstrings and bool(RAW_SQL.search(text))
    )


def _docstrings(tree: ast.Module) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ):
            body = node.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
            ):
                ids.add(id(body[0].value))
    return ids


def _shapes(tree: ast.Module) -> list[tuple[str, str]]:
    """Outermost decision shapes, as ``(qualified function, source)``."""
    docstrings = _docstrings(tree)
    found: list[tuple[str, str]] = []

    def visit(node: ast.AST, qualified: list[str]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            qualified = [*qualified, node.name]
        if _is_shape(node, docstrings):
            found.append((".".join(qualified) or "<module>", ast.unparse(node)))
            return
        for child in ast.iter_child_nodes(node):
            visit(child, qualified)

    visit(tree, [])
    return found


def _modules() -> list[tuple[str, ast.Module]]:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        module = str(path.relative_to(SRC))
        if module.startswith("docs/") or module == HOME:
            continue
        found.append((module, ast.parse(path.read_text())))
    return found


def _functions(tree: ast.Module) -> dict[str, list[ast.AST]]:
    by_name: dict[str, list[ast.AST]] = {}

    def visit(node: ast.AST, qualified: list[str]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            qualified = [*qualified, node.name]
            by_name.setdefault(".".join(qualified), []).append(node)
        for child in ast.iter_child_nodes(node):
            visit(child, qualified)

    visit(tree, [])
    return by_name


def test_no_effective_text_decision_outside_the_home() -> None:
    """Mutations: reintroduce a Python ternary, an SQL ``case``, a raw-SQL ``CASE``
    string, or change an allowed fallback to ``seg.corrected_text or seg.text``;
    each goes red."""
    found: dict[tuple[str, str], list[str]] = {}
    for module, tree in _modules():
        for function, source in _shapes(tree):
            found.setdefault((module, function), []).append(source)
    assert found == ALLOWED


@pytest.mark.parametrize(
    "source",
    [
        "x = seg.corrected_text if seg.has_correction else seg.text",
        "def f(seg):\n    if seg.has_correction:\n        return seg.corrected_text\n"
        "    return seg.text",
        "flagged = s.has_correction\nx = s.corrected_text if flagged else s.text",
        "x = seg.corrected_text if seg.corrected_text else seg.text",
        "x = func.coalesce(S.corrected_text, S.text)",
        "x = func.coalesce(func.nullif(S.corrected_text, ''), S.text)",
        "x = case((S.corrected_text.is_not(None), S.corrected_text), else_=S.text)",
        "x = getattr(seg, 'corrected_text') if seg.has_correction else seg.text",
        "x = row['corrected_text'] if row['has_correction'] else row['text']",
        "x = m['corrected_text'] or m['text']",
        "x = 'SELECT CASE WHEN has_correction ' + 'THEN corrected_text ELSE text END'",
        "x = f'CASE WHEN {a}.has_correction THEN {a}.corrected_text ELSE {a}.text END'",
        "x = seg.has_correction and seg.corrected_text",
        "x = row.get('corrected_text') or row['text']",
    ],
)
def test_the_detector_sees_each_shape(source: str) -> None:
    """The shapes a review found the first detector missed (Phase 7 review)."""
    assert _shapes(ast.parse(source))


def test_every_listed_site_calls_the_home() -> None:
    """SC-005. Mutation: inline the rule back into one listed function; it then
    neither calls the home nor passes the shape guard."""
    modules = dict(_modules())
    missing = []
    for module, function in sorted(SITES):
        matches = _functions(modules[module]).get(function, [])
        assert len(matches) == 1, (module, function, len(matches))
        if not any(
            (isinstance(n, ast.Call) and _call_name(n) in HOME_NAMES)
            or (isinstance(n, ast.Attribute) and n.attr == "effective_text")
            for n in ast.walk(matches[0])
        ):
            missing.append((module, function))
    assert not missing, missing


def test_the_home_is_called_an_exact_number_of_times_per_file() -> None:
    """Mutation: add one more call anywhere; the count for that file goes red."""
    calls: Counter[tuple[str, str]] = Counter()
    for path in sorted(SRC.rglob("*.py")):
        module = str(path.relative_to(SRC))
        if module.startswith("docs/"):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and _call_name(node) in HOME_NAMES:
                calls[(module, _call_name(node) or "")] += 1
    assert dict(calls) == CALLS


_ORDER = ("text", "corrected_text", "has_correction")


def _last_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call) and _call_name(node) in {"str", "bool"} and node.args:
        return _last_name(node.args[0])
    return None


def test_every_call_passes_the_fields_in_the_rules_order() -> None:
    """Mutation: swap ``text`` and ``corrected_text`` at one call site; both are
    strings to mypy, so only this goes red."""
    wrong = []
    for path in sorted(SRC.rglob("*.py")):
        module = str(path.relative_to(SRC))
        if module.startswith("docs/") or module == HOME:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and _call_name(node) in HOME_NAMES:
                names = tuple(_last_name(arg) for arg in node.args[:3])
                if names != _ORDER:
                    wrong.append((module, node.lineno, names))
    assert not wrong, wrong
