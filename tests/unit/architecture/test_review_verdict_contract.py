"""Contract guard: every review verdict is either a known relationship or a badged one (Feature 123).

The graph proximity layer's "No direct imported relationship" filter hides pairs whose verdict is
a known relationship and keeps coincidence and artifact pairs visible with a badge (FR-013,
FR-014). That partition has to cover the verdict set exactly: a new verdict that lands in neither
group would silently show (or hide) pairs nobody decided about. The two copies of the verdicts
already disagree once (the exported graph splits them differently), which is what earned this
guard (FR-015a).

Mutation-verify (before merge): add a verdict to ``VerdictCategory``, put one verdict in both
groups, or delete the contract sentence from the module docstring → this guard goes red.
"""

from __future__ import annotations

from typing import get_args

from chronovista.models import relationship_candidate
from chronovista.models.relationship_candidate import (
    BADGED_VERDICTS,
    KNOWN_RELATION_VERDICTS,
    VerdictCategory,
)


def test_the_verdict_set_is_the_one_the_filter_was_decided_for() -> None:
    assert set(get_args(VerdictCategory)) == {
        "associated_with",
        "co_cast",
        "covers",
        "coincidence",
        "artifact",
    }, "The verdict set changed: decide in models/relationship_candidate.py whether the "
    "graph filter hides the new verdict or badges it, then update this guard."


def test_every_verdict_is_hidden_or_badged_and_never_both() -> None:
    assert set(get_args(VerdictCategory)) == KNOWN_RELATION_VERDICTS | BADGED_VERDICTS
    assert not KNOWN_RELATION_VERDICTS & BADGED_VERDICTS


def test_the_partition_is_stated_where_the_verdicts_are_defined() -> None:
    doc = relationship_candidate.__doc__ or ""
    assert "KNOWN_RELATION_VERDICTS" in doc and "BADGED_VERDICTS" in doc
