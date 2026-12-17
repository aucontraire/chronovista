"""Single-source guard: "the verdict for a pair" has one home (Feature 124, #446; invariant V1).

Verdicts live in two places: a candidate row's ``review_status``, and ``pair_verdicts`` for a
pair that is not a candidate. Only ``RelationshipCandidateRepository._verdicts()`` decides a
pair's verdict, by reading both with the candidate taking precedence. The proximity filters
and the graph loader reach it only through ``review_status_for``, ``all_verdicts`` and
``verdict_counts``. Before Feature 124 the graph read a file and the filters read the
candidates, and the two copies disagreed on 47 pairs.

The guard counts, by syntax tree, in ``src/chronovista`` (migrations excluded) and
``scripts/graph``:

- references to the ``PairVerdict`` ORM class and to ``_verdicts``, allowed only in the
  repository;
- calls to the three public reads, pinned per file;
- ``.review_status`` attribute references and ``review_status=`` keywords, pinned per file. A name can't tell the relationship
  candidates' column from the entity-candidate queue's column of the same name
  (``candidate_suggestions``, Feature 096), so every file is listed with a classification
  instead. A new reference fails until it is added here and classified.

A reader (``_READERS``) may read ``review_status`` only off the lookup's own output, a
``PairVerdictRow``; that is the ``result_field`` classification, pinned like the rest. A reader
imports neither verdict-storage ORM class and names neither table.

Re-armed by Feature 124's Phase 4: the graph loader became a reader of the record, so it is
pinned as ``result_field`` (1) with its two public reads, and the readers check compares each
reader's references with its pin instead of with 0, and also bans the ORM imports.

Known limit: the pins are counts, so removing one reference and adding another in the same
file passes. Reviewing a change to a pinned file is what catches that.

Mutations, each verified red then reverted: a second lookup (``select(...review_status)`` on
the candidate model) in ``proximity_service``; ``PairVerdict`` imported by a service; an extra
``row.review_status`` in an exempt router; a new caller of ``all_verdicts``; a second
``.review_status`` read in the graph loader; the loader importing ``RelationshipCandidate``;
a ``text("SELECT ... FROM pair_verdicts")`` in a service.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Literal

_ROOT = Path(__file__).resolve().parents[3]
_REPO = "src/chronovista/repositories/relationship_candidate_repository.py"
_IMPORT = "src/chronovista/services/verdict_import_service.py"

Kind = Literal["decides", "row_field", "result_field", "namesake"]

# file -> (count of ``.review_status`` attribute references, classification, reason)
_REVIEW_STATUS_REFS: dict[str, tuple[int, Kind, str]] = {
    _REPO: (
        31,
        "decides",
        "the home: _verdicts(), review_status_for, verdict_counts, list filters, "
        "regeneration's verdict guards, the import's planning reads and two writes, "
        "audit V1's query (verdict_record_violations), and the read of pair verdicts "
        "whose pair became a candidate (pair_verdicts_on_candidates, #450)",
    ),
    _IMPORT: (
        7,
        "decides",
        "the one-time import compares a stored verdict with the file's to write, "
        "leave unchanged or refuse (D3, FR-005a), and promote_pair_verdicts (#450) moves "
        "a pair verdict only onto an unreviewed candidate; both write through the "
        "repository",
    ),
    "scripts/graph/load_reviewed.py": (
        1,
        "result_field",
        "maps each PairVerdictRow from all_verdicts() to its graph edge",
    ),
    "src/chronovista/api/routers/relationship_candidates.py": (
        2,
        "row_field",
        "the candidates page shows a candidate row's own field",
    ),
    "src/chronovista/api/routers/candidates.py": (
        2,
        "namesake",
        "candidate_suggestions.review_status (entity candidates), a different table",
    ),
    "src/chronovista/cli/candidate_commands.py": (
        1,
        "namesake",
        "candidate_suggestions.review_status, a different table",
    ),
    "src/chronovista/models/candidate_suggestion.py": (
        1,
        "namesake",
        "candidate_suggestions.review_status, a different table",
    ),
    "src/chronovista/repositories/candidate_suggestion_repository.py": (
        8,
        "namesake",
        "candidate_suggestions.review_status, a different table",
    ),
    "src/chronovista/services/candidate_suggestion_service.py": (
        6,
        "namesake",
        "candidate_suggestions.review_status, a different table",
    ),
}

# file -> {public read: call count}
_PUBLIC_READ_CALLS: dict[str, dict[str, int]] = {
    "src/chronovista/services/proximity_service.py": {"review_status_for": 2},
    "scripts/graph/load_reviewed.py": {"all_verdicts": 1, "verdict_counts": 1},
}

_PUBLIC_READS = ("review_status_for", "all_verdicts", "verdict_counts")
_READERS = (
    "src/chronovista/services/proximity_service.py",
    "scripts/graph/load_reviewed.py",
)


def _files() -> list[Path]:
    src = [
        p
        for p in (_ROOT / "src/chronovista").rglob("*.py")
        if "migrations" not in p.parts
    ]
    return sorted([*src, *(_ROOT / "scripts/graph").glob("*.py")])


def _rel(path: Path) -> str:
    return path.relative_to(_ROOT).as_posix()


def _tree(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _attrs(tree: ast.AST, name: str) -> int:
    return sum(
        1 for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == name
    )


def _review_status_refs(tree: ast.AST) -> int:
    """``.review_status`` attribute reads plus ``review_status=`` keyword uses (writes, filters)."""
    keywords = sum(
        1
        for n in ast.walk(tree)
        if isinstance(n, ast.keyword) and n.arg == "review_status"
    )
    return _attrs(tree, "review_status") + keywords


def _pair_verdict_refs(tree: ast.AST) -> int:
    """Imports of, and names bound to, the ``PairVerdict`` ORM class."""
    count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):  # absolute or relative, from any module
            count += sum(1 for a in node.names if a.name == "PairVerdict")
        elif isinstance(node, ast.Attribute) and node.attr == "PairVerdict":
            count += 1
    return count


def test_review_status_references_are_pinned_and_classified() -> None:
    found = {_rel(p): n for p in _files() if (n := _review_status_refs(_tree(p)))}
    expected = {f: n for f, (n, _, _) in _REVIEW_STATUS_REFS.items()}
    assert found == expected, (
        "A .review_status reference was added or removed. If the file decides a pair's "
        "verdict, it must go through RelationshipCandidateRepository._verdicts() instead; if "
        "it shows a row's own field or reads another table's column, add it to "
        "_REVIEW_STATUS_REFS with its classification and reason."
    )


def test_only_the_repository_decides_a_pairs_verdict() -> None:
    deciders = [
        f for f, (_, kind, _) in _REVIEW_STATUS_REFS.items() if kind == "decides"
    ]
    assert deciders == [_REPO, _IMPORT]


def test_the_second_home_and_the_rule_are_reached_only_through_the_repository() -> None:
    offenders: dict[str, tuple[int, int]] = {}
    for p in _files():
        if _rel(p) in (_REPO, "src/chronovista/db/models.py"):
            continue
        tree = _tree(p)
        refs = (_pair_verdict_refs(tree), _attrs(tree, "_verdicts"))
        if any(refs):
            offenders[_rel(p)] = refs
    assert offenders == {}, (
        "PairVerdict and _verdicts() belong to RelationshipCandidateRepository; read "
        "verdicts through review_status_for, all_verdicts or verdict_counts."
    )
    repo = _tree(_ROOT / _REPO)
    assert _pair_verdict_refs(repo) >= 1 and _attrs(repo, "_verdicts") >= 1


def test_public_reads_have_the_pinned_callers() -> None:
    found: dict[str, dict[str, int]] = {}
    for p in _files():
        if _rel(p) == _REPO:
            continue
        tree = _tree(p)
        calls = {r: n for r in _PUBLIC_READS if (n := _attrs(tree, r))}
        if calls:
            found[_rel(p)] = calls
    assert found == _PUBLIC_READ_CALLS


_STORAGE_CLASSES = frozenset({"RelationshipCandidate", "PairVerdict"})


def _orm_imports(tree: ast.AST) -> set[str]:
    """Verdict-storage ORM classes imported from ``chronovista.db.models``."""
    return {
        a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module == "chronovista.db.models"
        for a in n.names
        if a.name in _STORAGE_CLASSES
    }


def test_readers_touch_no_verdict_storage_directly() -> None:
    for rel in _READERS:
        path = _ROOT / rel
        assert path.exists(), rel
        tree = _tree(path)
        source = path.read_text(encoding="utf-8")
        pinned, kind, _ = _REVIEW_STATUS_REFS.get(rel, (0, "result_field", ""))
        assert kind == "result_field", rel
        assert _review_status_refs(tree) == pinned, rel
        assert _pair_verdict_refs(tree) == 0, rel
        assert _orm_imports(tree) == set(), rel
        assert "relationship_candidates" not in source, rel
        assert "pair_verdicts" not in source, rel


# Raw SQL that reads or writes a verdict table: what the attribute counts above cannot see.
_RAW_VERDICT_SQL = re.compile(
    r"\b(from|join|update|into)\s+(pair_verdicts|relationship_candidates)\b", re.I
)


def test_no_raw_sql_touches_the_verdict_tables() -> None:
    """Every read and write of both homes goes through the ORM in the repository.

    String constants are scanned, so a ``text()`` query is caught wherever it is written.
    Migrations are exempt; ``docs`` trees hold local measurement scripts, not app code.
    """
    found: dict[str, list[int]] = {}
    for p in _files():
        if "docs" in p.parts:
            continue
        for node in ast.walk(_tree(p)):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _RAW_VERDICT_SQL.search(node.value)
            ):
                found.setdefault(_rel(p), []).append(node.lineno)
    assert found == {}, (
        "Raw SQL on relationship_candidates or pair_verdicts bypasses the one lookup; "
        "use RelationshipCandidateRepository."
    )
