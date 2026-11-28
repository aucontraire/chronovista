"""The effective-text rule, as a property (Feature 120 FR-016, constitution Principle V)."""

from __future__ import annotations

import ast
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.db.transcript_rules import segment_effective_text

_corrections = st.one_of(st.none(), st.just(""), st.just(" "), st.text())


class TestSegmentEffectiveText:
    @settings(deadline=None)
    @given(text=st.text(), corrected=_corrections, flag=st.booleans())
    def test_a_present_correction_wins_only_when_marked(
        self, text: str, corrected: str | None, flag: bool
    ) -> None:
        """Marked and present reads as the correction (even empty or blank); otherwise
        the original. Mutation: test ``if has_correction and corrected_text`` (truthiness)
        and the empty and blank cases go red."""
        result = segment_effective_text(text, corrected, flag)
        if flag and corrected is not None:
            assert result == corrected
        else:
            assert result == text


def test_the_rule_module_imports_nothing_from_chronovista() -> None:
    """``db/transcript_rules.py`` is a leaf, so models, db, repositories and services can
    all import it without a cycle (``db/models`` imports ``models.enums``, whose package
    imports ``models.transcript_segment``).

    Mutation: add ``from chronovista.models.enums import LanguageCode`` to the module
    and this goes red.
    """
    import chronovista.db.transcript_rules as module

    tree = ast.parse(Path(module.__file__).read_text())
    imported = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    ] + [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ]
    assert not [name for name in imported if name.split(".")[0] == "chronovista"]
