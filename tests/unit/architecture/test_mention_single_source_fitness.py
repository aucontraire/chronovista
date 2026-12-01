"""Single-source fitness guards for keeping stored mentions on their words (#426).

Two rules each had several hand-rolled copies, and the copies disagreed:

* **"Does a stored mention still read as its text?"** Four forms in about ten places
  (per-segment slice, per-half prefix/suffix, joined text, inline located slice). A
  split name whose halves no longer joined passed one form and failed another, so a
  writer could decline to record an occurrence that the repair then removed. The rule
  now lives in ``TranscriptTextIndex.mention_reads`` and nothing else compares a
  stored slice to ``mention_text``.
* **"Where is this entity's name in this text?"** Corrections used a plain
  case-insensitive search while the scan folds diacritics, honours case-sensitive
  aliases and registered ASR forms, and arbitrates longest-match-wins. They now ask
  the scan, through ``EntityMentionScanService.detect_in_text``.

Exact counts (Constitution: Single-Source Operations and Fitness Guards): a new caller,
or a removed one, changes a number here and must be a reviewed edit. Files are read
from disk, so untracked new modules are counted too.

Mutation-verified (2026-11-24, counting rule 2026-11-25): adding a hand-rolled ``.casefold() ==
mention_text.casefold()`` comparison to the repair turns
``test_only_the_predicate_compares_a_slice_to_mention_text`` red; deleting the
``mention_reads`` call from ``TextEdit.rebase`` turns the call-site test red; adding a
second ``detect_in_text`` call to the batch writer turns the detection test red.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import chronovista

_SRC = Path(chronovista.__file__).parent


def _count(needle: str, *, exclude: str | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _SRC.rglob("*.py"):
        if "docs" in path.relative_to(_SRC).parts:
            continue
        source = path.read_text(encoding="utf-8")
        n = source.count(needle) - (source.count(exclude) if exclude else 0)
        if n:
            counts[path.relative_to(_SRC).as_posix()] = n
    return counts


# Every reader of stored offsets: the correction rebase (single segment, the old and
# new joined texts of a split name), the batch writer's occupied check, the scanner's
# full-rescan survivors and cross-segment recorded checks, TextEdit.rebase, and the
# repair's classification.
_EXPECTED_READS = {
    "services/batch_correction_service.py": 1,
    "services/entity_mention_scan_service.py": 2,
    "services/mention_offset_rebase.py": 1,
    "services/mention_repair_service.py": 1,
    "services/transcript_correction_service.py": 3,
}


def test_stored_mentions_are_read_through_the_one_predicate() -> None:
    assert _count(".mention_reads(") == _EXPECTED_READS, (
        "TranscriptTextIndex.mention_reads call sites changed. A new reader of stored "
        "mention offsets must use it (and be added here); a reader that stopped using "
        "it can disagree with the others about which rows are stale (#426)."
    )
    assert sum(_EXPECTED_READS.values()) == 8


def test_only_the_predicate_compares_a_slice_to_mention_text() -> None:
    """A hand-rolled "slice equals mention_text" check is the parallel mechanism
    #426 removed; only the predicate itself may make that comparison."""
    assert _count("mention_text.casefold()") == {"services/transcript_text_index.py": 1}


# Corrections locating a name: the batch writer's widening helper, the rebase's
# single-segment and split-name re-pointing, and the repair's relocation. The repair's
# stumbled-row step (Feature 122) adds two: finding each row again with every kind
# admitted, and finding the clean name inside a stumble as the scan would.
_EXPECTED_DETECTION_CALLS = {
    "services/batch_correction_service.py": 1,
    "services/mention_repair_service.py": 3,
    "services/transcript_correction_service.py": 2,
}


def test_corrections_find_names_by_the_scans_rule() -> None:
    assert (
        _count("detect_in_text(", exclude="def detect_in_text(")
        == _EXPECTED_DETECTION_CALLS
    ), (
        "detect_in_text call sites changed. Code that must find where an entity's "
        "name is in a text uses the scan's matching rule through it; a private "
        "matcher drifts from the scan (accents, case-sensitive aliases, ASR forms)."
    )


# What counts toward an entity's stored totals: the counter recompute,
# the span column the survivor rule ranks by, and the audit's snapshot. Before this rule had a home the
# recompute held the only copy inline, and the survivor rule ranked by length alone.
_EXPECTED_COUNTING_RULE_CALLS = {"repositories/entity_mention_repository.py": 3}


def test_what_counts_has_one_home() -> None:
    assert (
        _count(
            "_mention_counts_toward_totals(",
            exclude="def _mention_counts_toward_totals(",
        )
        == _EXPECTED_COUNTING_RULE_CALLS
    ), (
        "_mention_counts_toward_totals call sites changed. Code that decides whether "
        "a mention counts toward mention_count / video_count uses it; a private copy "
        "can keep an uncounted row over a counted one."
    )


def test_no_private_copy_of_the_counting_method_arm() -> None:
    """The stored-counter rule's method arm, written out by hand, is the copy its
    extraction removed from ``update_entity_counters``."""
    assert _count('detection_method == "asr_match"') == {
        "repositories/entity_mention_repository.py": 1
    }


# Which tag aliases the alias arm of association may read (C1; Feature 121, FR-013):
# never one on a merged tag. Every function in src/ that joins video tags to tag
# aliases by raw form is listed: the alias arms must call ``alias_on_live_tag()``
# (its docstring says why); every other such join states why it needn't. A new join
# fails this test until it is classified, wherever it lives.
_USES_PREDICATE = "uses alias_on_live_tag()"
_CANONICAL_ARM = "canonical arm: associates through canonical_tags.entity_id; a merged tag has none (G2)"
_TAG_CENTRIC = "tag-centric: a tag's own aliases or videos, no entity association"
_ALIAS_TAG_JOINS = {
    (
        "repositories/canonical_tag_repository.py",
        "get_name_matched_video_ids",
    ): _USES_PREDICATE,
    ("repositories/entity_mention_repository.py", "_alias_tag_pairs"): _USES_PREDICATE,
    (
        "repositories/entity_mention_repository.py",
        "_alias_tag_pairs_in_videos",
    ): _USES_PREDICATE,
    (
        "repositories/entity_mention_repository.py",
        "get_channel_entity_rankings",
    ): _USES_PREDICATE,
    (
        "repositories/entity_mention_repository.py",
        "_video_tag_entity_ids",
    ): _USES_PREDICATE,
    (
        "repositories/entity_mention_repository.py",
        "_get_alias_matched_tag_video_ids",
    ): _USES_PREDICATE,
    (
        "repositories/entity_mention_repository.py",
        "_canonical_tag_assoc_stmt",
    ): _CANONICAL_ARM,
    (
        "repositories/entity_mention_repository.py",
        "get_entity_video_ids",
    ): _CANONICAL_ARM,
    (
        "repositories/entity_mention_repository.py",
        "_get_tag_associated_video_ids",
    ): _CANONICAL_ARM,
    ("repositories/canonical_tag_repository.py", "tag_video_count_query"): _TAG_CENTRIC,
    (
        "repositories/canonical_tag_repository.py",
        "get_videos_by_normalized_form",
    ): _TAG_CENTRIC,
    (
        "repositories/canonical_tag_repository.py",
        "get_video_ids_by_normalized_form",
    ): _TAG_CENTRIC,
    (
        "repositories/canonical_tag_repository.py",
        "build_canonical_tag_video_subqueries",
    ): _TAG_CENTRIC,
    (
        "repositories/video_tag_repository.py",
        "get_unresolved_tags_with_counts",
    ): _TAG_CENTRIC,
    ("services/onboarding_service.py", "_count_unresolved_tags"): _TAG_CENTRIC,
}


def _functions_joining_video_tags_to_tag_aliases() -> dict[tuple[str, str], str]:
    """Each function whose body names a tag alias's raw form and a video tag."""
    found: dict[tuple[str, str], str] = {}
    for path in _SRC.rglob("*.py"):
        if "docs" in path.relative_to(_SRC).parts:
            continue
        source = path.read_text(encoding="utf-8")
        if "raw_form" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            body = ast.get_source_segment(source, node) or ""
            if re.search(r"TagAlias\w*\.raw_form", body) and "VideoTag" in body:
                found[(path.relative_to(_SRC).as_posix(), node.name)] = body
    return found


def test_every_alias_tag_join_is_classified() -> None:
    found = _functions_joining_video_tags_to_tag_aliases()
    assert set(found) == set(_ALIAS_TAG_JOINS), (
        "The functions joining video tags to tag aliases changed. An alias arm of "
        "entity association must call alias_on_live_tag(); any other join states why "
        f"it needn't. Unclassified: {sorted(set(found) - set(_ALIAS_TAG_JOINS))}; "
        f"gone: {sorted(set(_ALIAS_TAG_JOINS) - set(found))}"
    )


def test_the_alias_arms_read_only_live_tags_aliases() -> None:
    """Mutation-verified (Feature 121): removing ``.where(alias_on_live_tag())`` from
    one arm turns this red."""
    found = _functions_joining_video_tags_to_tag_aliases()
    missing = [
        key
        for key, reason in _ALIAS_TAG_JOINS.items()
        if reason == _USES_PREDICATE and "alias_on_live_tag()" not in found.get(key, "")
    ]
    assert missing == [], f"alias arms without alias_on_live_tag(): {missing}"


def _innermost_functions_containing(path: Path, needle: str) -> list[str]:
    """The innermost function around each occurrence of ``needle`` in ``path``."""
    source = path.read_text(encoding="utf-8")
    functions = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    ]
    lines = source.splitlines()
    found: list[str] = []
    for number, line in enumerate(lines, start=1):
        for _ in range(line.count(needle)):
            around = [
                f for f in functions if f.lineno <= number <= (f.end_lineno or f.lineno)
            ]
            found.append(
                min(around, key=lambda f: (f.end_lineno or 0) - f.lineno).name
                if around
                else "<module>"
            )
    return sorted(found)


def test_a_matchs_provenance_has_one_home() -> None:
    """Which form matched, its alias and how it was spoken are decided in one place.

    Feature 122 (research R4): the four scan writers (``detect_in_text``, the
    cross-segment pass, the title/description scan, the batch scan) each copied the
    fold-key rule, so a stumble's provenance was wrong in all four. They now call
    ``_match_provenance``; the per-form table it reads (``gap_form_seqs``) is the only
    other place that maps a form to its alias.

    Mutation: inline ``fold_key in pat.asr_folds`` back into one writer, or add a fifth
    caller, and this test goes red.
    """
    scan = _SRC / "services" / "entity_mention_scan_service.py"
    assert _count("_match_provenance(", exclude="def _match_provenance(") == {
        "services/entity_mention_scan_service.py": 4
    }
    assert _innermost_functions_containing(scan, "_match_provenance(") == [
        "_match_provenance",
        "_match_text_for_video",
        "_scan_batch",
        "_scan_cross_segment",
        "detect_in_text",
    ]
    assert _count("in pattern.asr_folds") == {
        "services/entity_mention_scan_service.py": 1
    }
    assert _innermost_functions_containing(scan, "in pattern.asr_folds") == [
        "_match_provenance"
    ]
    assert _count("in pat.asr_folds") == {}
    assert _innermost_functions_containing(scan, "alias_id_by_fold.get(") == [
        "_match_provenance",
        "gap_form_seqs",
    ]
    assert _count("alias_id_by_fold.get(") == {
        "services/entity_mention_scan_service.py": 2
    }
    # Each writer stores how the name was spoken; dropping it records a stumble as
    # fluent, the defect this feature fixes.
    assert _count("gap_kinds=provenance.gap_kinds") == {
        "services/entity_mention_scan_service.py": 4
    }


def _innermost_functions_using(name: str) -> list[tuple[str, str]]:
    """``(file, innermost function)`` of every read of ``name`` in code (not text).

    A read is a loaded ``Name`` or an ``Attribute`` with that name; docstrings and
    comments do not count. ``docs/`` is skipped, as :func:`_count` does.
    """
    found: list[tuple[str, str]] = []
    for path in sorted(_SRC.rglob("*.py")):
        if "docs" in path.relative_to(_SRC).parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        ]
        for node in ast.walk(tree):
            is_read = (
                isinstance(node, ast.Name)
                and node.id == name
                and isinstance(node.ctx, ast.Load)
            ) or (isinstance(node, ast.Attribute) and node.attr == name)
            if not is_read:
                continue
            around = [
                f
                for f in functions
                if f.lineno <= node.lineno <= (f.end_lineno or f.lineno)
            ]
            innermost = (
                min(around, key=lambda f: (f.end_lineno or 0) - f.lineno).name
                if around
                else "<module>"
            )
            found.append((path.relative_to(_SRC).as_posix(), innermost))
    return sorted(found)


def test_admission_is_decided_in_one_place() -> None:
    """Which stumble kinds count is read through two named functions (Feature 122).

    ``ADMITTED_GAP_KINDS`` must apply at detection AND at counting alike: applied at
    counting alone, a revoked repeat would keep displacing the clean name inside it
    (C2). Reading it only through ``gap_kinds_admitted`` (Python) and
    ``admitted_gap_kind_values`` (the SQL bind) lets this test list every decision:

    - ``_collect_gap_matches``: the matcher emits only admitted stumbles;
    - ``detect_in_text``: ``TextMatch.counts``, the scan's counting decision;
    - ``MentionRepairService._plan_stumbles``: the repair relabels or moves a row;
    - ``_gap_ok``: both SQL counting rules;
    - ``proximity_service`` (module level): the measurement-rule version, so changing
      the admitted kinds marks every proximity scope stale.

    Mutation: read the constant anywhere else, or decide admission in a new place,
    and this test goes red.
    """
    assert _innermost_functions_using("ADMITTED_GAP_KINDS") == [
        ("models/enums.py", "admitted_gap_kind_values"),
        ("models/enums.py", "gap_kinds_admitted"),
    ]
    assert [
        caller
        for caller in _innermost_functions_using("gap_kinds_admitted")
        if caller[0] != "models/enums.py"
    ] == [
        ("services/entity_mention_scan_service.py", "_collect_gap_matches"),
        ("services/entity_mention_scan_service.py", "detect_in_text"),
        ("services/mention_repair_service.py", "_plan_stumbles"),
    ]
    assert _innermost_functions_using("admitted_gap_kind_values") == [
        ("repositories/entity_mention_repository.py", "_gap_ok"),
        ("services/proximity_service.py", "<module>"),
    ]


def test_both_counting_rules_take_a_stumble_by_the_same_gate() -> None:
    """The association rule and the stored-counter rule share the stumble arm (C1).

    Structural only: it pins that both rules call the shared gate and carry the arm.
    Whether they combine them correctly is behaviour, held by
    ``tests/integration/services/test_gap_mentions.py::TestEverySurfaceCounts``.

    Mutation: delete ``_gap_ok(mention)`` or ``mention.gap_kinds.is_not(None)`` from
    either rule and this test goes red.
    """
    repo = _SRC / "repositories" / "entity_mention_repository.py"
    assert _innermost_functions_containing(repo, "_gap_ok(mention)") == [
        "_mention_counts_toward_totals",
        "_mention_qualifies_as_association",
    ]
    assert _innermost_functions_containing(repo, "mention.gap_kinds.is_not(None)") == [
        "_mention_counts_toward_totals",
        "_mention_qualifies_as_association",
    ]


def test_the_proximity_rule_version_carries_the_admitted_kinds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changing which stumble kinds count changes what is evidence, so it must change
    the version every stored proximity scope was computed under (register P2)."""
    import importlib

    from chronovista.models import enums
    from chronovista.models.enums import GapKind
    from chronovista.services import proximity_service

    try:
        monkeypatch.setattr(enums, "ADMITTED_GAP_KINDS", frozenset())
        assert importlib.reload(proximity_service).MEASUREMENT_RULE_VERSION == "122.0"
        monkeypatch.setattr(
            enums, "ADMITTED_GAP_KINDS", frozenset({GapKind.REPEAT, GapKind.FILLER})
        )
        assert (
            importlib.reload(proximity_service).MEASUREMENT_RULE_VERSION
            == "122.0+filler,repeat"
        )
    finally:
        monkeypatch.undo()
        importlib.reload(proximity_service)
