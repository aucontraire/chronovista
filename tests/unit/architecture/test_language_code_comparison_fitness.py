"""One rule for comparing a language code from outside with a stored one (register T2).

A transcript is stored with its language code as given (``es-MX``). A code from a user,
a request or a command option matches it ignoring case and nothing else, through
``language_code_matches`` (SQL) or ``language_codes_equal`` (Python), both in
``db/transcript_rules.py``. Below a lookup, stored codes compare exactly: the composite
foreign keys make a segment's and a correction's code byte-equal to their transcript's.

Before Feature 120 the transcript repository lowercased only the request
(``language_code == code.lower()``), so every lookup of a region-coded transcript
missed and 80 production transcripts lost their correction flag.

Three guards, all mutation-verified (``specs/120-transcript-rules/baseline-notes.md``):

1. No comparison lowercases a language column outside the home.
2. ``language_code_matches(`` is called exactly as often as recorded, per file.
3. Every ``--language`` option and every ``language`` / ``language_code`` router
   parameter is in :data:`COVERED_SURFACES`, the surfaces the region-coded tests drive.
   An exact comparison against a user's code looks the same as a correct one against a
   stored code, so no shape check can catch it; listing the surfaces can. Each entry
   names the region-coded test that drives it, or states why it needs none (the code
   is canonicalized, or reaches a lookup already folded). Request-body fields count.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src" / "chronovista"
HOME = "db/transcript_rules.py"

#: Case-folding of a language column outside the home, each a different rule or the
#: same rule in a shape the home can't take. ``(module, function): reason``.
ALLOWED_FOLDS: dict[tuple[str, str], str] = {
    ("repositories/video_transcript_repository.py", "case_duplicate_codes"): (
        "the T2 audit check groups stored codes by their folded form to find case "
        "duplicates: it folds one column, it compares nothing"
    ),
    ("api/routers/transcripts.py", "download_transcript"): (
        "the 409 check folds a set of stored codes for membership: the same rule, "
        "in a shape ``language_codes_equal`` can't take"
    ),
    ("services/transcript_service.py", "get_transcripts_for_languages"): (
        "keys YouTube's own transcript listing by folded code, not stored rows"
    ),
}

#: Exact ``language_code_matches(`` calls per file (definitions excluded).
MATCHES_CALLS: dict[str, int] = {
    "repositories/video_transcript_repository.py": 5,
    "repositories/transcript_segment_repository.py": 7,
    "repositories/transcript_correction_repository.py": 3,
    "repositories/user_language_preference_repository.py": 3,
    "repositories/entity_mention_repository.py": 5,
    "services/entity_mention_scan_service.py": 2,
}

#: Every surface that takes a language from outside, with the test that drives it with a
#: differently cased region code (or the reason it needs none).
COVERED_SURFACES: dict[tuple[str, str], str] = {
    (
        "cli/transcript_commands.py",
        "segment_command",
    ): "TestTranscriptCommandsFindRegionCodes",
    (
        "cli/transcript_commands.py",
        "context_command",
    ): "TestTranscriptCommandsFindRegionCodes",
    (
        "cli/transcript_commands.py",
        "range_command",
    ): "TestTranscriptCommandsFindRegionCodes",
    ("cli/correction_commands.py", "find_replace"): "TestLibraryWideLanguageFilters",
    ("cli/correction_commands.py", "batch_revert"): "TestLibraryWideLanguageFilters",
    ("cli/correction_commands.py", "rebuild_text"): "TestLibraryWideLanguageFilters",
    ("cli/correction_commands.py", "stats"): "TestOtherLanguageFilters",
    ("cli/entity_commands.py", "scan_entities"): "TestLibraryWideLanguageFilters",
    ("cli/sync_commands.py", "transcripts"): (
        "downloads: the code is canonicalized by resolve_language_code and compared "
        "through the folded get (TestRegionCodedRedownload)"
    ),
    ("api/routers/transcript_corrections.py", "submit_correction"): (
        "TestCorrectionEndpointsLanguage"
    ),
    ("api/routers/transcript_corrections.py", "revert_correction"): (
        "TestCorrectionEndpointsLanguage"
    ),
    ("api/routers/transcript_corrections.py", "preview_revert"): (
        "TestCorrectionEndpointsLanguage"
    ),
    ("api/routers/transcript_corrections.py", "get_correction_history"): (
        "TestOtherLanguageFilters"
    ),
    ("api/routers/transcripts.py", "get_transcript"): "get_display_transcript (folded)",
    (
        "api/routers/transcripts.py",
        "get_transcript_segments",
    ): "list_segments_page (folded)",
    (
        "api/routers/transcripts.py",
        "download_transcript",
    ): "ALLOWED_FOLDS: the 409 check",
    ("api/routers/transcripts.py", "_download_single_language"): (
        "downloads, as for sync transcripts"
    ),
    ("api/routers/search.py", "search_segments"): "search_segments (folded)",
    (
        "api/routers/entity_mentions.py",
        "get_video_entities",
    ): "TestOtherLanguageFilters",
    ("api/routers/entity_mentions.py", "get_entity_videos"): "TestOtherLanguageFilters",
    ("api/routers/entity_mentions.py", "_dispatch_scan"): "the scan, as scan_entities",
    (
        "api/routers/entity_mentions.py",
        "_launch_scan_job",
    ): "the scan, as scan_entities",
    ("api/routers/entity_mentions.py", "_run_scan_job"): "the scan, as scan_entities",
    ("api/schemas/batch_corrections.py", "BatchPreviewRequest.language"): (
        "preview reaches find_by_text_pattern: TestLibraryWideLanguageFilters"
    ),
    ("api/schemas/entity_mentions.py", "ScanRequest.language_code"): (
        "the scan: TestLibraryWideLanguageFilters"
    ),
    ("api/schemas/sync.py", "TranscriptSyncRequest.languages"): (
        "downloads, as for sync transcripts"
    ),
}


def _modules() -> list[tuple[str, ast.Module]]:
    return [
        (str(path.relative_to(SRC)), ast.parse(path.read_text()))
        for path in sorted(SRC.rglob("*.py"))
        if "docs" not in path.relative_to(SRC).parts
    ]


def _functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]


def _is_language_column(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "language_code"


def _lowers_a_language_column(node: ast.AST) -> bool:
    """``x.language_code.lower()``, ``func.lower(x.language_code)``, ``.ilike`` …, and
    ``x.language_code.in_([c.lower() for c in codes])``."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    if node.func.attr in _FOLDS:
        return _is_language_column(node.func.value) or any(
            _is_language_column(arg) for arg in node.args
        )
    return (
        node.func.attr == "in_"
        and _is_language_column(node.func.value)
        and any(_lowers_anything(n) for arg in node.args for n in ast.walk(arg))
    )


#: A fold of a language column in raw SQL: ``lower(language_code)``,
#: ``lower(t.language_code)``, ``language_code ILIKE``.
_RAW_FOLD = re.compile(
    r"(?is)\b(lower|upper)\s*\(\s*[\w.{}]*language_code\b|\blanguage_code\s+ilike\b"
)


def _string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(v.value) if isinstance(v, ast.Constant) else "{}" for v in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _string(node.left), _string(node.right)
        if left is None and right is None:
            return None
        # A non-string piece (a table alias in a variable) reads as a placeholder.
        return (left if left is not None else "{}") + (
            right if right is not None else "{}"
        )
    return None


#: Case-folding calls: any of these on a language column, or compared with one, is a
#: second copy of the rule.
_FOLDS = frozenset({"lower", "upper", "casefold", "ilike", "collate"})


def _lowers_anything(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _FOLDS
    )


def _fold_sites() -> set[tuple[str, str]]:
    """Functions that fold a language column, or compare one against a lowered value."""
    sites: set[tuple[str, str]] = set()
    for module, tree in _modules():
        if module == HOME:
            continue
        for function in _functions(tree):
            for node in ast.walk(function):
                one_sided = isinstance(node, ast.Compare) and (
                    any(
                        _is_language_column(side)
                        for side in [node.left, *node.comparators]
                    )
                    and any(
                        _lowers_anything(side)
                        for side in [node.left, *node.comparators]
                    )
                )
                text = _string(node)
                raw = text is not None and bool(_RAW_FOLD.search(text))
                if one_sided or raw or _lowers_a_language_column(node):
                    sites.add((module, function.name))
    return sites


def test_no_language_column_is_folded_outside_the_home() -> None:
    """Mutation: reintroduce ``VideoTranscriptDB.language_code == code.lower()`` in
    ``VideoTranscriptRepository.get``, and this goes red naming it."""
    unexpected = _fold_sites() - set(ALLOWED_FOLDS)
    assert not unexpected, (
        "Compare language codes with db/transcript_rules.py's "
        f"language_code_matches / language_codes_equal, not inline: {sorted(unexpected)}"
    )


def test_every_allowed_fold_still_exists() -> None:
    """An allowlist entry that no longer folds is stale and must go."""
    stale = set(ALLOWED_FOLDS) - _fold_sites()
    assert not stale, f"remove from ALLOWED_FOLDS: {sorted(stale)}"


def test_language_code_matches_call_counts_are_exact() -> None:
    """Mutation: add one extra ``language_code_matches(`` call anywhere, and this goes
    red. A new caller is a reviewable edit here."""
    counts: Counter[str] = Counter()
    for module, tree in _modules():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "language_code_matches"
            ):
                counts[module] += 1
    assert dict(counts) == MATCHES_CALLS


def _surfaces() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for module, tree in _modules():
        for function in _functions(tree):
            options = any(
                isinstance(node, ast.Call)
                and any(
                    isinstance(arg, ast.Constant) and arg.value == "--language"
                    for arg in node.args
                )
                for node in ast.walk(function)
            )
            params = module.startswith("api/routers/") and any(
                arg.arg in ("language", "language_code")
                for arg in [*function.args.args, *function.args.kwonlyargs]
            )
            if options or params:
                found.add((module, function.name))
    return found


def _request_models() -> set[str]:
    """Names of the models the routers take as parameters (request bodies)."""
    names: set[str] = set()
    for module, tree in _modules():
        if module.startswith("api/routers/"):
            for function in _functions(tree):
                for arg in [*function.args.args, *function.args.kwonlyargs]:
                    if arg.annotation is not None:
                        names |= {
                            n.id
                            for n in ast.walk(arg.annotation)
                            if isinstance(n, ast.Name)
                        }
    return names


def _body_fields() -> set[tuple[str, str]]:
    """Request-body fields that carry a language: ``(schema module, Model.field)``."""
    requests = _request_models()
    found: set[tuple[str, str]] = set()
    for module, tree in _modules():
        if not module.startswith("api/schemas/"):
            continue
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name in requests:
                for stmt in cls.body:
                    if (
                        isinstance(stmt, ast.AnnAssign)
                        and isinstance(stmt.target, ast.Name)
                        and stmt.target.id in ("language", "language_code", "languages")
                    ):
                        found.add((module, f"{cls.name}.{stmt.target.id}"))
    return found


def test_every_language_surface_is_covered() -> None:
    """Mutation: add a command with a ``--language`` option; it isn't listed, so this
    goes red until a region-coded test drives it and it is added here."""
    assert _surfaces() | _body_fields() == set(COVERED_SURFACES)


def test_every_named_covering_test_exists() -> None:
    """An entry that names a test class must name one that exists, so a rename or a
    deletion can't leave a surface claimed but untested."""
    tests_root = SRC.parents[1] / "tests"
    source = "\n".join(p.read_text() for p in tests_root.rglob("test_*.py"))
    named = {
        word
        for reason in COVERED_SURFACES.values()
        for word in reason.replace(",", " ").replace("(", " ").replace(")", " ").split()
        if word.startswith("Test")
    }
    missing = {name for name in named if f"class {name}" not in source}
    assert (
        not missing
    ), f"COVERED_SURFACES names test classes that don't exist: {missing}"


def test_the_detector_sees_each_fold() -> None:
    """The shapes a review found the first detector missed (Phase 9 review)."""
    for source in (
        "def f(T, codes):\n    return T.language_code.in_([c.lower() for c in codes])",
        "def f():\n    return text('select 1 where lower(language_code) = :c')",
        "def f(a):\n    return 'WHERE lower(' + a + '.language_code) = :c'",
        "def f():\n    return 'WHERE t.language_code ILIKE :c'",
    ):
        tree = ast.parse(source)
        (function,) = _functions(tree)
        assert any(
            _lowers_a_language_column(n) or bool(_RAW_FOLD.search(_string(n) or ""))
            for n in ast.walk(function)
        ), source
