"""The effective-text rule, as a property (Feature 120 FR-016, constitution Principle V)."""

from __future__ import annotations

import ast
import uuid as _uuid
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.db.transcript_rules import (
    RevertTargetKind,
    UndoRecord,
    correction_undo_state,
    edited_segment_sql,
    segment_agrees_with_history,
    segment_effective_text,
)
from chronovista.utils.text import normalize_segment_text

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


# ---------------------------------------------------------------------------
# Feature 125 (#431): the undo rule — a revert is an editor's undo
# ---------------------------------------------------------------------------

_ORIGINAL = "alpha"


def _id(n: int) -> _uuid.UUID:
    """Placeholder ids that sort in creation order, as UUIDv7 does."""
    return _uuid.UUID(int=n)


def _correction(
    n: int, version: int, before: str, after: str, *, segment_id: int = 1
) -> UndoRecord:
    return UndoRecord(
        id=_id(n),
        segment_id=segment_id,
        version_number=version,
        is_revert=False,
        is_repair=False,
        reverts_correction_id=None,
        original_text=before,
        corrected_text=after,
    )


def _revert(
    n: int,
    version: int,
    undoes: _uuid.UUID | None,
    before: str,
    after: str,
    *,
    repair: bool = False,
    segment_id: int = 1,
) -> UndoRecord:
    return UndoRecord(
        id=_id(n),
        segment_id=segment_id,
        version_number=version,
        is_revert=True,
        is_repair=repair,
        reverts_correction_id=undoes,
        original_text=before,
        corrected_text=after,
    )


class _Editor:
    """The reference model: an editor's undo stack, writing records as Feature 125 does."""

    def __init__(self) -> None:
        self.records: list[UndoRecord] = []
        self.stack: list[UndoRecord] = []

    @property
    def text(self) -> str:
        return self.stack[-1].corrected_text if self.stack else _ORIGINAL

    def correct(self, new_text: str) -> None:
        n = len(self.records) + 1
        record = _correction(n, n, self.text, new_text)
        self.records.append(record)
        self.stack.append(record)

    def revert(self) -> bool:
        if not self.stack:
            return False
        top = self.stack.pop()
        n = len(self.records) + 1
        self.records.append(_revert(n, n, top.id, top.corrected_text, self.text))
        return True


_ops = st.lists(
    # "alpha" is the original: a correction back to it is a real edit too.
    st.one_of(
        st.just(None), st.sampled_from(["alpha", "beta", "gamma", "delta", "epsilon"])
    ),
    max_size=25,
)


class TestCorrectionUndoState:
    @settings(deadline=None)
    @given(ops=_ops, data=st.data())
    def test_the_rule_matches_an_editors_undo_stack(
        self, ops: list[str | None], data: st.DataObject
    ) -> None:
        """SC-001: for any interleaving of corrections (a text) and reverts (None), the
        state equals a reference undo stack, whatever order the records arrive in.

        Mutation: make ``top`` the newest record of any kind, or let a revert undo a
        revert, and this goes red.
        """
        editor = _Editor()
        for op in ops:
            if op is None:
                editor.revert()
            elif op != editor.text:
                editor.correct(op)
        shuffled = data.draw(st.permutations(editor.records))

        state = correction_undo_state(shuffled, original_text=_ORIGINAL)

        assert state.in_effect == [r.id for r in editor.stack]
        assert state.top == (editor.stack[-1].id if editor.stack else None)
        assert state.expected_corrected is bool(editor.stack)
        assert state.expected_text == (
            editor.stack[-1].corrected_text if editor.stack else None
        )
        assert not state.needs_history_repair
        if editor.stack:
            assert state.revert_target is not None
            editor.revert()
            assert state.revert_target.text == editor.text
            assert state.revert_target.kind is (
                RevertTargetKind.PREVIOUS_CORRECTION
                if editor.stack
                else RevertTargetKind.ORIGINAL
            )
        else:
            assert state.revert_target is None

    def test_n_reverts_after_n_corrections_reach_the_original(self) -> None:
        """US1-3: the segment returns to its original and is no longer corrected."""
        editor = _Editor()
        for text in ("beta", "gamma", "delta"):
            editor.correct(text)
        for _ in range(3):
            target = correction_undo_state(
                editor.records, original_text=_ORIGINAL
            ).revert_target
            assert target is not None
            editor.revert()
            assert target.text == editor.text
        state = correction_undo_state(editor.records, original_text=_ORIGINAL)
        assert state.top is None
        assert state.expected_corrected is False
        assert state.expected_text is None
        assert state.revert_target is None

    def test_a_new_correction_does_not_resurrect_an_undone_one(self) -> None:
        """FR-003: correct beta, gamma; undo gamma; correct delta; undo delta → beta,
        and undo again → original. gamma never returns."""
        editor = _Editor()
        editor.correct("beta")
        editor.correct("gamma")
        editor.revert()
        editor.correct("delta")
        editor.revert()
        state = correction_undo_state(editor.records, original_text=_ORIGINAL)
        assert state.expected_text == "beta"
        assert _id(2) in state.undone
        editor.revert()
        assert (
            correction_undo_state(
                editor.records, original_text=_ORIGINAL
            ).expected_corrected
            is False
        )

    def test_equal_versions_are_ordered_by_id(self) -> None:
        """Rule 1a: records sharing a version are ordered by id (creation order)."""
        older = _correction(1, 1, _ORIGINAL, "beta")
        newer = _correction(2, 1, _ORIGINAL, "gamma")
        assert (
            correction_undo_state([newer, older], original_text=_ORIGINAL).top
            == newer.id
        )

    def test_racing_first_corrections_with_different_texts_need_repair(self) -> None:
        """Two first corrections written before the segment lock, with different
        texts: the second does not start from what the first produced, so a revert
        could not land on text the segment ever read as."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _correction(2, 1, _ORIGINAL, "gamma"),
        ]
        assert correction_undo_state(
            records, original_text=_ORIGINAL
        ).needs_history_repair

    def test_a_raw_text_rewritten_after_the_first_correction_is_not_repair(
        self,
    ) -> None:
        """The whitespace backfill (#293) rewrote raw text in place, so the first
        correction can start from an older spelling of it (141 production segments,
        2026-12-18). That history is clean; a revert to the original lands on the raw
        text the segment has now. Mutation: check the first link against the
        original and this goes red."""
        records = [_correction(1, 1, "alpha\nbeta", "gamma")]
        state = correction_undo_state(records, original_text="alpha beta")
        assert not state.needs_history_repair
        assert state.revert_target is not None
        assert state.revert_target.kind is RevertTargetKind.ORIGINAL
        assert state.revert_target.text == "alpha beta"

    def test_version_order_wins_over_id_order(self) -> None:
        """Records are ordered by version first; ids only break ties."""
        records = [
            _correction(9, 1, _ORIGINAL, "beta"),
            _correction(1, 2, "beta", "gamma"),
        ]
        state = correction_undo_state(records, original_text=_ORIGINAL)
        assert state.top == _id(1)
        assert not state.needs_history_repair

    def test_a_correction_back_to_the_original_text_chains(self) -> None:
        """beta, then back to alpha by hand, then beta again: a real chain, not a
        duplicate, although two records read alpha → beta."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _correction(2, 2, "beta", _ORIGINAL),
            _correction(3, 3, _ORIGINAL, "beta"),
        ]
        state = correction_undo_state(records, original_text=_ORIGINAL)
        assert not state.needs_history_repair
        assert state.revert_target is not None
        assert state.revert_target.text == _ORIGINAL
        assert state.revert_target.kind is RevertTargetKind.PREVIOUS_CORRECTION

    def test_exact_duplicates_need_repair(self) -> None:
        """Rule 1b: two first corrections with the same texts (the 4 production
        segments written before the segment lock)."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _correction(2, 1, _ORIGINAL, "beta"),
        ]
        assert correction_undo_state(
            records, original_text=_ORIGINAL
        ).needs_history_repair

    def test_a_linked_repair_revert_resolves_a_duplicate(self) -> None:
        """The repair undoes the extra copy; one step stays in effect, text unchanged."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _correction(2, 1, _ORIGINAL, "beta"),
            _revert(3, 2, _id(2), "beta", "beta", repair=True),
        ]
        state = correction_undo_state(records, original_text=_ORIGINAL)
        assert not state.needs_history_repair
        assert state.in_effect == [_id(1)]
        assert state.expected_text == "beta"
        assert state.revert_target is not None
        assert state.revert_target.kind is RevertTargetKind.ORIGINAL

    def test_an_unlinked_legacy_revert_needs_repair(self) -> None:
        """FR-015a: a revert from before Feature 125 has no link; the rule refuses to
        guess what it undid."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _revert(2, 2, None, "beta", _ORIGINAL),
        ]
        assert correction_undo_state(
            records, original_text=_ORIGINAL
        ).needs_history_repair

    def test_an_unlinked_repair_record_is_stack_neutral(self) -> None:
        """The record documenting a reset changes nothing on the stack."""
        records = [
            _correction(1, 1, _ORIGINAL, "beta"),
            _revert(2, 2, None, "gamma", "beta", repair=True),
        ]
        state = correction_undo_state(records, original_text=_ORIGINAL)
        assert not state.needs_history_repair
        assert state.in_effect == [_id(1)]
        assert state.expected_text == "beta"

    @pytest.mark.parametrize(
        "bad_link",
        ["a_revert", "another_segment", "missing", "a_later_record", "twice"],
    )
    def test_a_link_the_rule_cannot_follow_is_reported(self, bad_link: str) -> None:
        """Rule 2: a link to a revert, to another segment's record, to nothing, to a
        record after the revert, or a second undo of one correction is reported as
        needing repair, never followed."""
        records = [_correction(1, 1, _ORIGINAL, "beta")]
        if bad_link == "a_revert":
            records += [
                _revert(2, 2, _id(1), "beta", _ORIGINAL),
                _revert(3, 3, _id(2), _ORIGINAL, "beta"),
            ]
        elif bad_link == "another_segment":
            records += [
                _correction(2, 1, _ORIGINAL, "gamma", segment_id=2),
                _revert(3, 2, _id(2), "beta", _ORIGINAL),
            ]
        elif bad_link == "missing":
            records += [_revert(2, 2, _id(99), "beta", _ORIGINAL)]
        elif bad_link == "a_later_record":
            records += [
                _revert(2, 2, _id(3), "beta", _ORIGINAL),
                _correction(3, 3, _ORIGINAL, "gamma"),
            ]
        else:
            records += [
                _revert(2, 2, _id(1), "beta", _ORIGINAL),
                _revert(3, 3, _id(1), "beta", _ORIGINAL),
            ]
        assert correction_undo_state(
            records, original_text=_ORIGINAL
        ).needs_history_repair

    def test_an_empty_history_has_nothing_in_effect(self) -> None:
        state = correction_undo_state([], original_text=_ORIGINAL)
        assert state.top is None
        assert state.revert_target is None
        assert not state.needs_history_repair


class TestSegmentAgreesWithHistory:
    """T8's comparison, shared by the revert's refusal and the audit check."""

    def _state(self) -> object:
        return correction_undo_state(
            [_correction(1, 1, _ORIGINAL, "beta")], original_text=_ORIGINAL
        )

    @pytest.mark.parametrize(
        ("has_correction", "corrected_text", "agrees"),
        [
            (True, "beta", True),
            (False, None, False),  # stored uncorrected, history says beta
            (True, "gamma", False),  # stored text is not the top correction's
        ],
    )
    def test_stored_state_against_history(
        self, has_correction: bool, corrected_text: str | None, agrees: bool
    ) -> None:
        assert (
            segment_agrees_with_history(
                self._state(),  # type: ignore[arg-type]
                has_correction=has_correction,
                corrected_text=corrected_text,
                fold=normalize_segment_text,
            )
            is agrees
        )

    def test_a_history_needing_repair_never_agrees(self) -> None:
        state = correction_undo_state(
            [
                _correction(1, 1, _ORIGINAL, "beta"),
                _correction(2, 1, _ORIGINAL, "beta"),
            ],
            original_text=_ORIGINAL,
        )
        assert not segment_agrees_with_history(
            state,
            has_correction=True,
            corrected_text="beta",
            fold=normalize_segment_text,
        )

    def test_whitespace_drift_is_agreement(self) -> None:
        """The #293 backfill normalized stored corrections but not their records:
        compared through the stored-text fold they agree (19 production segments).
        Mutation: drop the fold and this goes red."""
        state = correction_undo_state(
            [_correction(1, 1, _ORIGINAL, "beta\ngamma")], original_text=_ORIGINAL
        )
        assert segment_agrees_with_history(
            state,
            has_correction=True,
            corrected_text="beta gamma",
            fold=normalize_segment_text,
        )


class TestEditedSegmentSql:
    """Feature 126 FR-001: edited = corrected or with history."""

    def test_selects_the_flag_or_the_history(self) -> None:
        """Both halves appear, joined by OR. Mutation: return ``has_history`` alone and
        the flag disappears from the SQL (and the drifted-row integration test fails).
        """
        from sqlalchemy import Boolean, Column, MetaData, Table, exists, select
        from sqlalchemy.dialects import postgresql

        metadata = MetaData()
        segments = Table(
            "segments", metadata, Column("id"), Column("has_correction", Boolean)
        )
        history = Table("history", metadata, Column("segment_id"))
        predicate = edited_segment_sql(
            segments.c.has_correction,
            exists().where(history.c.segment_id == segments.c.id),
        )
        sql = str(
            select(segments.c.id).where(predicate).compile(dialect=postgresql.dialect())
        )
        assert "segments.has_correction IS true OR (EXISTS" in sql
        assert "history.segment_id = segments.id" in sql
