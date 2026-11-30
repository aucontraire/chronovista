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
# single-segment and split-name re-pointing, and the repair's relocation.
_EXPECTED_DETECTION_CALLS = {
    "services/batch_correction_service.py": 1,
    "services/mention_repair_service.py": 1,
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
