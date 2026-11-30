"""Single-source fitness guard for the tag-counter rule (register G3).

A canonical tag's ``alias_count`` is its number of aliases, and its ``video_count`` is
the distinct videos whose tag is one of its aliases' raw forms. The rule is built once,
by ``tag_alias_count_query`` and ``tag_video_count_query`` in
``repositories/canonical_tag_repository.py``, and every place that computes or writes
those counts uses them (Feature 121, FR-016): the invariant audit's G3 check; the
operator recount and the backfills, through ``tag_backfill._write_active_tag_count``;
and merge, split, the undos and the merge preview, through
``TagManagementService._recalculate_counts`` and ``_count_over_tag_ids``. So the check
and every writer cannot disagree.

Exact counts (Constitution: Single-Source Operations and Fitness Guards): a new caller,
or a removed one, changes a number here and must be a reviewed edit. The needles end at
the opening parenthesis because callers pass ``tag_ids`` or ``grouped``. Two more tests
pin how the stored counts are written: the only two Core UPDATE statements on
``canonical_tags``, and no ORM attribute write, raw SQL or ``CanonicalTagUpdate``; so a
new inline recount fails even though it calls no builder. (Creating a tag still sets
initial counts, such as the backfill's insert, which the builders then overwrite.)

Mutation-verified (2026-11-27): a second ``tag_alias_count_query()`` call in
``tag_backfill.py`` turns ``test_the_alias_count_builder_has_exactly_its_callers`` red.
Mutation-verified (2026-11-29, Feature 121): an inline ``update(CanonicalTagDB)``
alias-count write in ``tag_backfill.py`` turns
``test_only_two_statements_write_the_stored_tag_counts`` red; a ``tag.alias_count = 0``
turns ``test_no_other_form_writes_the_stored_tag_counts`` red.
"""

from __future__ import annotations

from pathlib import Path

import chronovista

_SRC = Path(chronovista.__file__).parent


def _calls(needle: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in _SRC.rglob("*.py"):
        if "docs" in path.relative_to(_SRC).parts:
            continue
        source = path.read_text(encoding="utf-8")
        n = source.count(needle) - source.count(f"def {needle}")
        if n:
            counts[path.relative_to(_SRC).as_posix()] = n
    return counts


def test_the_alias_count_builder_has_exactly_its_callers() -> None:
    assert _calls("tag_alias_count_query(") == {
        "repositories/canonical_tag_repository.py": 1,
        "services/tag_backfill.py": 2,
        "services/tag_management.py": 1,
    }


def test_the_video_count_builder_has_exactly_its_callers() -> None:
    assert _calls("tag_video_count_query(") == {
        "repositories/canonical_tag_repository.py": 1,
        "services/tag_backfill.py": 2,
        "services/tag_management.py": 1,
    }


def test_only_two_statements_write_the_stored_tag_counts() -> None:
    """``_write_active_tag_count`` (every active tag) and ``_recalculate_counts`` (one
    tag) are the only Core UPDATE statements on ``canonical_tags``; both count by the
    builders."""
    assert _calls("update(CanonicalTagDB)") == {
        "services/tag_backfill.py": 1,
        "services/tag_management.py": 1,
    }


def test_no_other_form_writes_the_stored_tag_counts() -> None:
    """The forms the statement count above can't see: an ORM attribute write (only
    canonical tags have ``alias_count``), raw SQL, and ``CanonicalTagUpdate``, through
    which the base repository's ``update()`` would write caller-supplied counts."""
    assert _calls(".alias_count = ") == {}
    assert _calls("UPDATE canonical_tags") == {}
    assert _calls("CanonicalTagUpdate(") == {"models/canonical_tag.py": 1}


def test_the_alias_form_rule_has_one_home() -> None:
    """``alias_form_differs`` (register G1) is the one comparison of an alias's form
    with its tag's: the G1 audit, the key's violation count and the repair's form
    fixes. The dry run's "would validate" is the count minus the fixes, so the two
    must not drift apart (D2, Feature 121).

    Mutation-verified (2026-11-29): an inline
    ``TagAliasDB.normalized_form != CanonicalTagDB.normalized_form`` in
    ``tag_management.py`` turns this red.
    """
    assert _calls("alias_form_differs(") == {
        "repositories/canonical_tag_repository.py": 2,
        "services/tag_management.py": 1,
    }
    assert _calls("TagAliasDB.normalized_form != CanonicalTagDB.normalized_form") == {
        "repositories/canonical_tag_repository.py": 1,
    }
