"""Unit tests for the additive cross-segment detection pass (Feature 081, T010/T011).

Exercises ``EntityMentionScanService._scan_cross_segment`` directly with mocked
transcript fetches and a captured bulk-insert. ALL names are synthetic placeholders —
no library content (Constitution VI). Full-stack behavior is covered by the integration
test; these pin the span-detection contract.
"""

from __future__ import annotations

import re
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chronovista.models.enums import DetectionMethod
from chronovista.repositories.entity_mention_repository import (
    MentionSpan,
    ScanMentionChanges,
)
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    ScanResult,
    _build_entity_pattern,
    _EntityPattern,
)

pytestmark = pytest.mark.asyncio


def _pattern(name: str, *aliases: str) -> _EntityPattern:
    """A minimal entity pattern matching ``name`` (folded alias alternation)."""
    return _EntityPattern(
        entity_id=uuid.uuid4(),
        canonical_name=name,
        entity_type="person",
        pg_pattern="|".join(re.escape(n) for n in (name, *aliases)),
        alias_names=[name, *aliases],
    )


def _seg(seg_id: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=seg_id,
        text=text,
        corrected_text=None,
        has_correction=False,
        start_time=float(seg_id),
    )


def _stored(
    pat: _EntityPattern, segment_id: int, start: int, end: int, last: int | None = None
) -> MentionSpan:
    """A scan-written mention already in the database."""
    return MentionSpan(
        id=uuid.uuid4(),
        entity_id=pat.entity_id,
        video_id="testvideo01",
        language_code="en",
        segment_id=segment_id,
        end_segment_id=last,
        match_start=start,
        match_end=end,
        mention_text=pat.canonical_name,
        detection_method="rule_match",
        counts=True,
    )


async def _run(
    segments: list[SimpleNamespace],
    patterns: list[_EntityPattern],
    *,
    full_rescan: bool = False,
    dry_run: bool = False,
    changes: ScanMentionChanges | None = None,
    stored: list[MentionSpan] | None = None,
) -> tuple[list[Any], ScanResult, MagicMock]:
    svc = EntityMentionScanService(session_factory=MagicMock())
    repo = MagicMock()
    captured: list[Any] = []

    async def _bulk(_session: Any, mentions: list[Any]) -> int:
        captured.extend(mentions)
        return len(mentions)

    repo.bulk_create_with_conflict_skip = AsyncMock(side_effect=_bulk)
    repo.delete_mentions_by_ids = AsyncMock(return_value=0)
    repo.delete_in_segment_mentions_at = AsyncMock(return_value=0)

    async def _changes(_session: Any, **kwargs: Any) -> ScanMentionChanges:
        return changes or ScanMentionChanges([], set(), set(), kwargs["mentions"])

    repo.scan_mention_changes = AsyncMock(side_effect=_changes)
    repo.update_entity_counters = AsyncMock()
    repo.update_alias_counters = AsyncMock()
    repo.transcript_mention_spans = AsyncMock(return_value=stored or [])
    svc._mention_repo = repo

    session = AsyncMock()
    result = ScanResult(dry_run=dry_run)
    if dry_run:
        result.dry_run_matches = []
    with (
        patch.object(
            svc,
            "_fetch_transcripts_in_scope",
            AsyncMock(return_value=[("testvideo01", "en")]),
        ),
        patch.object(
            svc, "_fetch_transcript_segments", AsyncMock(return_value=segments)
        ),
    ):
        await svc._scan_cross_segment(
            session,
            patterns,
            video_ids=None,
            language_code=None,
            scoped_entity_ids=[p.entity_id for p in patterns],
            full_rescan=full_rescan,
            dry_run=dry_run,
            limit=None,
            result=result,
        )
    return captured, result, repo


class TestCrossSegmentDetection:
    async def test_two_segment_split_is_one_span(self) -> None:
        pat = _pattern("Alfa Bravo")
        captured, _result, _repo = await _run(
            [_seg(1, "the name is Alfa"), _seg(2, "Bravo speaking")], [pat]
        )
        assert len(captured) == 1
        m = captured[0]
        assert m.segment_id == 1
        assert m.end_segment_id == 2
        assert m.mention_text == "Alfa Bravo"
        assert m.detection_method == DetectionMethod.RULE_MATCH

    async def test_three_segment_split_anchors_first_and_last(self) -> None:
        pat = _pattern("Doc Alfa Bravo")
        captured, _result, _repo = await _run(
            [_seg(1, "start Doc"), _seg(2, "Alfa"), _seg(3, "Bravo end")], [pat]
        )
        assert len(captured) == 1
        assert (captured[0].segment_id, captured[0].end_segment_id) == (1, 3)

    async def test_single_segment_match_is_not_emitted(self) -> None:
        # The whole name sits inside segment 1 -> owned by the per-segment pass,
        # the cross-segment pass must discard it.
        pat = _pattern("Alfa Bravo")
        captured, _result, _repo = await _run(
            [_seg(1, "Alfa Bravo is here"), _seg(2, "unrelated words")], [pat]
        )
        assert captured == []

    async def test_spanning_match_suppresses_overlapping_in_segment_only(
        self,
    ) -> None:
        """Feature 111 US4 (FR-005/FR-006, T025): single longest-match-wins pool.

        A surviving spanning match ("Alfa Bravo", seg1/seg2) must delete the
        overlapping in-segment mention the per-segment pass wrote ("Bravo" in
        seg2) and leave the non-overlapping far occurrence ("Bravo" in seg3)
        untouched. The delete is asserted by its EXACT ``(segment_id, entity_id,
        match_start, match_end)`` target, so an over-suppressing or mis-targeted
        regression fails here at the unit level — the mutation sentinel.
        """
        short = _pattern("Bravo")
        long_ = _pattern("Alfa Bravo")
        captured, _result, repo = await _run(
            [
                _seg(1, "the name is Alfa"),
                _seg(2, "Bravo speaking"),
                _seg(3, "Bravo again"),
            ],
            [short, long_],
            stored=[_stored(short, 2, 0, 5), _stored(short, 3, 0, 5)],
        )

        # The spanning match is written.
        assert len(captured) == 1
        assert (captured[0].segment_id, captured[0].end_segment_id) == (1, 2)

        # Exactly the overlapping seg-2 "Bravo" is deleted; the far seg-3 one is not.
        repo.delete_in_segment_mentions_at.assert_awaited_once()
        targets = repo.delete_in_segment_mentions_at.await_args.kwargs["targets"]
        assert targets == [(2, short.entity_id, 0, 5)]

    async def test_non_overlapping_in_segment_is_not_suppressed(self) -> None:
        """Feature 111 US4 (T040 no-regression companion).

        With no spanning match in play (the long name never crosses a boundary),
        the compete delete must not fire at all — the single-pool change removes
        ONLY intentionally-suppressed overlaps, nothing else.
        """
        short = _pattern("Bravo")
        long_ = _pattern("Alfa Bravo")
        _captured, _result, repo = await _run(
            [_seg(1, "Bravo here"), _seg(2, "Bravo again")],
            [short, long_],
        )
        repo.delete_in_segment_mentions_at.assert_not_awaited()

    async def test_mangled_and_split_is_not_written(self) -> None:
        # Name mis-transcribed ("Alpha" not "Alfa") across the boundary: the regex
        # write-path won't match it; mangled-and-split stays in the suggestion domain.
        pat = _pattern("Alfa Bravo")
        captured, _result, _repo = await _run(
            [_seg(1, "intro Alpha"), _seg(2, "Bravo")], [pat]
        )
        assert captured == []

    async def test_spanning_asr_garble_keeps_asr_match_provenance(self) -> None:
        # A multiword ASR-error form landing across a segment boundary keeps its
        # asr_match provenance: spanning asr_match is a valid transcript writer
        # (SPANNING_DETECTION_METHODS), so the recovery stays revertible/auditable
        # (FR-014/SC-009) rather than masquerading as a clean rule_match. The entity
        # is a candidate because its real name token appears in seg1; the garble
        # "qux zap" then spans the seg2/seg3 boundary. (A naive asr_match span once
        # raised a pydantic ValidationError; the model now admits it.)
        pat = _build_entity_pattern(
            entity_id=uuid.uuid4(),
            canonical_name="Vorna Dale",
            entity_type="person",
            names=["Vorna Dale"],
            case_sensitive_names=set(),
            exclusion_patterns=[],
            asr_forms=["qux zap"],
        )
        captured, _result, _repo = await _run(
            [
                _seg(1, "vorna dale spoke"),
                _seg(2, "the word qux"),
                _seg(3, "zap ended"),
            ],
            [pat],
        )
        spanning = [m for m in captured if m.end_segment_id is not None]
        assert len(spanning) == 1
        assert spanning[0].mention_text.casefold() == "qux zap"
        assert spanning[0].detection_method == DetectionMethod.ASR_MATCH
        assert spanning[0].alias_id is None

    async def test_dry_run_writes_nothing_but_previews(self) -> None:
        pat = _pattern("Alfa Bravo")
        captured, result, repo = await _run(
            [_seg(1, "say Alfa"), _seg(2, "Bravo now")], [pat], dry_run=True
        )
        assert captured == []
        repo.bulk_create_with_conflict_skip.assert_not_called()
        assert result.dry_run_matches is not None
        assert len(result.dry_run_matches) == 1

    async def test_full_rescan_compares_spanning_mentions_only(self) -> None:
        pat = _pattern("Alfa Bravo")
        _captured, _result, repo = await _run(
            [_seg(1, "Alfa"), _seg(2, "Bravo")], [pat], full_rescan=True
        )
        kwargs = repo.scan_mention_changes.await_args.kwargs
        assert kwargs["spanning"] is True
        assert kwargs["segment_ids"] == [1, 2]

    async def test_full_rescan_recounts_the_entity_of_a_disappeared_span(self) -> None:
        # An entity whose span is no longer derived must still be recounted, or its
        # stored count goes stale (SC-007 convergence invariant).
        gone, row = uuid.uuid4(), uuid.uuid4()
        captured, _result, repo = await _run(
            [_seg(1, "intro Alfa"), _seg(2, "Bravo outro")],
            [_pattern("Alfa Bravo")],
            full_rescan=True,
            changes=ScanMentionChanges([row], {gone}, {("testvideo01", "en")}, []),
        )
        assert captured == []
        assert repo.delete_mentions_by_ids.await_args.args[1] == [row]
        assert repo.update_entity_counters.await_args.args[1] == [gone]

    @pytest.mark.parametrize("full_rescan", [True, False])
    async def test_an_unchanged_transcript_writes_and_recounts_nothing(
        self, full_rescan: bool
    ) -> None:
        """Recounting an entity reads all its mentions in the library, so doing it for
        transcripts where nothing changed was most of a full scan's time."""
        pat = _pattern("Alfa Bravo")
        captured, result, repo = await _run(
            [_seg(1, "Alfa"), _seg(2, "Bravo")],
            [pat],
            full_rescan=full_rescan,
            changes=ScanMentionChanges([], set(), set(), []),
            stored=[_stored(pat, 1, 0, 5, last=2)],
        )
        assert captured == []
        assert result.mentions_skipped == 1
        repo.update_entity_counters.assert_not_awaited()
        repo.update_alias_counters.assert_not_awaited()

    async def test_a_split_name_replaces_the_alias_stored_at_its_start(self) -> None:
        """ "Alfa" is stored where "Alfa | Bravo" now begins. It is removed, so its
        position does not count as taken and the full name is written."""
        pat = _pattern("Alfa Bravo", "Alfa")
        captured, _result, repo = await _run(
            [_seg(1, "Alfa"), _seg(2, "Bravo")], [pat], stored=[_stored(pat, 1, 0, 4)]
        )
        targets = repo.delete_in_segment_mentions_at.await_args.kwargs["targets"]
        assert targets == [(1, pat.entity_id, 0, 4)]
        assert [(m.segment_id, m.end_segment_id) for m in captured] == [(1, 2)]

    async def test_an_already_removed_overlap_is_not_removed_again(self) -> None:
        """The overlapped "Bravo" is gone since the last scan: nothing to delete."""
        short, long_ = _pattern("Bravo"), _pattern("Alfa Bravo")
        _captured, _result, repo = await _run(
            [_seg(1, "Alfa"), _seg(2, "Bravo")],
            [short, long_],
            stored=[_stored(long_, 1, 0, 5, last=2)],
        )
        repo.delete_in_segment_mentions_at.assert_not_awaited()
        repo.update_entity_counters.assert_not_awaited()

    async def test_single_segment_transcript_skipped(self) -> None:
        pat = _pattern("Alfa Bravo")
        captured, _result, _repo = await _run([_seg(1, "Alfa Bravo")], [pat])
        assert captured == []

    async def test_prefilter_prunes_absent_entity_without_running_its_regex(
        self,
    ) -> None:
        # Pruning proof: a "ghost" entity whose index tokens are ABSENT from the
        # transcript, but whose regex WOULD match the present span if it ran.
        # The candidate-token pre-filter indexes it by its name tokens
        # ("Zulu Xray"), which are not in the text, so its regex is never run and
        # it yields no match — even though `\b(alfa bravo)\b` would have hit.
        ghost = _EntityPattern(
            entity_id=uuid.uuid4(),
            canonical_name="Zulu Xray",  # indexed tokens: {zulu, xray} — absent
            entity_type="person",
            pg_pattern=re.escape("Alfa Bravo"),  # would match the present span
            alias_names=["Zulu Xray"],
        )
        present = _pattern("Alfa Bravo")  # indexed {alfa, bravo} — present
        captured, _result, _repo = await _run(
            [_seg(1, "the name is Alfa"), _seg(2, "Bravo speaking")],
            [ghost, present],
        )
        # Exactly one span, from the present entity — the ghost was pruned, not
        # merely non-matching (its regex would have matched the same span).
        assert len(captured) == 1
        assert captured[0].entity_id == present.entity_id

    async def test_mid_token_split_not_matched_space_separator(self) -> None:
        # The separator invariant: a name split MID-token ("Fox" | "trot") joins
        # as "fox trot", which the \b-anchored regex cannot match — so nothing is
        # detected (and the prefilter is consistent: "foxtrot" is not a present
        # token). This is WHY token-presence pruning is safe under the
        # single-space SEGMENT_SEPARATOR.
        pat = _pattern("Foxtrot")
        captured, _result, _repo = await _run(
            [_seg(1, "call sign Fox"), _seg(2, "trot over")], [pat]
        )
        assert captured == []
