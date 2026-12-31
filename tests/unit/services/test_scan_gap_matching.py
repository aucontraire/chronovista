"""
Unit tests for disfluency-tolerant gap matching in the entity mention scan.

Feature 111 US3 (Deliverable B, R3, FR-010): a name interrupted by a BOUNDED gap
(a single filler token, a false-start prefix, a repeat of the preceding token, or
an enumerated multi-word filler phrase) is detected and a mention spanning the gap
is recorded -- additively, without altering any contiguous match and without
creating any stored name/alias/ASR form that contains the filler.

All data here is invented (placeholder names, garbles, fillers); no library
content is used.
"""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from hypothesis import example, given, settings, target
from hypothesis import strategies as st

from chronovista.models import enums
from chronovista.models.enums import DetectionMethod, GapKind
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    MatchProvenance,
    _build_entity_pattern,
    _EntityPattern,
    _filler_tokens_for_language,
    _find_gap_spans,
    _fold_diacritics,
    _match_provenance,
    _PatternMatcher,
)

# Module-level asyncio marker so async tests run under coverage (see CLAUDE.md).
pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _noop_cross_segment_pass() -> Any:
    """No-op the additive cross-segment pass; these tests drive _scan_batch only."""
    with patch(
        "chronovista.services.entity_mention_scan_service."
        "EntityMentionScanService._scan_cross_segment",
        new=AsyncMock(),
    ):
        yield


@pytest.fixture(autouse=True)
def _no_recorded_non_scan_mentions() -> Any:
    """#426: a full rescan looks up mentions that survive its delete; these tests'
    mocked sessions have none."""
    with patch(
        "chronovista.repositories.entity_mention_repository."
        "EntityMentionRepository.transcript_mention_spans",
        new=AsyncMock(return_value=[]),
    ):
        yield


@pytest.fixture
def admit_every_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    """Admit every stumble kind, as the Feature 111 matcher behaved before Feature 122."""
    monkeypatch.setattr(enums, "ADMITTED_GAP_KINDS", frozenset(GapKind))


@pytest.fixture
def admit_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """No stumble kind admitted, set explicitly so a release that admits one does not
    change what a test checks."""
    monkeypatch.setattr(enums, "ADMITTED_GAP_KINDS", frozenset())


def _make_pattern(
    canonical_name: str = "Ada Quorne",
    *,
    aliases: list[str] | None = None,
    asr_forms: list[str] | None = None,
) -> _EntityPattern:
    """Build a real _EntityPattern via the shared builder (invented names)."""
    names = [canonical_name, *(aliases or [])]
    return _build_entity_pattern(
        entity_id=uuid.uuid4(),
        canonical_name=canonical_name,
        entity_type="person",
        names=names,
        case_sensitive_names=set(),
        exclusion_patterns=[],
        asr_forms=asr_forms,
    )


def _make_segment_row(
    seg_id: int = 1,
    effective_text: str = "",
    language_code: str = "en",
) -> MagicMock:
    """Create a mock transcript segment row matching service column access."""
    row = MagicMock()
    row.id = seg_id
    row.video_id = "vid0000000A"
    row.language_code = language_code
    row.start_time = 0.0
    row.effective_text = effective_text
    return row


async def _run_scan_batch(
    pattern: _EntityPattern,
    text: str,
    *,
    language_code: str = "en",
) -> list[Any]:
    """Drive _scan_batch (dry_run + full_rescan: no DB access) and return mentions."""
    svc = EntityMentionScanService(session_factory=MagicMock())
    row = _make_segment_row(effective_text=text, language_code=language_code)
    mentions, _skipped, _preview, _lmw, _excl = await svc._scan_batch(
        AsyncMock(),
        batch_rows=[row],
        matcher=_PatternMatcher([pattern]),
        full_rescan=True,
        dry_run=True,
        limit=None,
        current_preview_count=0,
    )
    return mentions


# ---------------------------------------------------------------------------
# _find_gap_spans (pure matching rule)
# ---------------------------------------------------------------------------


class TestFindGapSpans:
    """Direct tests of the token-stream gap rule."""

    def test_single_filler_token_matches(self) -> None:
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(["ada", "uh", "quorne"], ("ada", "quorne"), en, 1)
        assert spans == [(0, 2, (GapKind.FILLER,))]

    def test_false_start_prefix_matches(self) -> None:
        # "varic smi smithe" -> gap token "smi" is a >=2-char prefix of "smithe".
        spans = _find_gap_spans(
            ["varic", "smi", "smithe"], ("varic", "smithe"), frozenset(), 1
        )
        assert spans == [(0, 2, (GapKind.FALSE_START,))]

    def test_repeat_of_preceding_token_matches(self) -> None:
        spans = _find_gap_spans(
            ["ada", "ada", "quorne"], ("ada", "quorne"), frozenset(), 1
        )
        assert spans == [(0, 2, (GapKind.REPEAT,))]

    def test_two_token_gap_not_matched(self) -> None:
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(["ada", "uh", "um", "quorne"], ("ada", "quorne"), en, 1)
        assert spans == []

    def test_contiguous_occurrence_not_emitted(self) -> None:
        # Purely contiguous -> owned by the regex, so the gap pass emits nothing.
        spans = _find_gap_spans(["ada", "quorne"], ("ada", "quorne"), frozenset(), 1)
        assert spans == []

    def test_single_char_prefix_does_not_qualify(self) -> None:
        # Prefix tolerance requires length >= 2; "s" is too short.
        spans = _find_gap_spans(
            ["varic", "s", "smithe"], ("varic", "smithe"), frozenset(), 1
        )
        assert spans == []

    def test_non_qualifying_token_not_matched(self) -> None:
        spans = _find_gap_spans(
            ["ada", "zzz", "quorne"], ("ada", "quorne"), frozenset(), 1
        )
        assert spans == []

    def test_multiword_filler_phrase_matches(self) -> None:
        es = _filler_tokens_for_language("es")
        # Spanish "o sea" is the only enumerated >1-token gap exception.
        spans = _find_gap_spans(["ada", "o", "sea", "quorne"], ("ada", "quorne"), es, 2)
        assert spans == [(0, 3, (GapKind.FILLER,))]


class TestGapKindClassification:
    """Feature 122 (research R2): each gap is classified by the first test that admits it."""

    def test_two_gaps_of_different_kinds_record_both_sorted(self) -> None:
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(
            ["ada", "uh", "bel", "bel", "quorne"], ("ada", "bel", "quorne"), en, 1
        )
        assert spans == [(0, 4, (GapKind.FILLER, GapKind.REPEAT))]

    def test_two_gaps_of_one_kind_record_it_once(self) -> None:
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(
            ["ada", "uh", "bel", "um", "quorne"], ("ada", "bel", "quorne"), en, 1
        )
        assert spans == [(0, 4, (GapKind.FILLER,))]

    def test_two_interruptions_in_one_gap_are_not_matched(self) -> None:
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(
            ["ada", "uh", "quo", "quorne"], ("ada", "quorne"), en, 1
        )
        assert spans == []

    def test_a_filler_that_is_also_a_prefix_is_a_filler(self) -> None:
        # "um" is a listed filler and a prefix of "umbrel": filler is tested first.
        en = _filler_tokens_for_language("en")
        spans = _find_gap_spans(["ada", "um", "umbrel"], ("ada", "umbrel"), en, 1)
        assert spans == [(0, 2, (GapKind.FILLER,))]

    def test_a_repeat_that_is_also_a_prefix_is_a_false_start(self) -> None:
        # "ad" repeats the previous name word and prefixes the next ("adam").
        spans = _find_gap_spans(["ad", "ad", "adam"], ("ad", "adam"), frozenset(), 1)
        assert spans == [(0, 2, (GapKind.FALSE_START,))]

    @settings(deadline=None, max_examples=60)
    @given(
        words=st.lists(
            st.text(alphabet="abcdefgh", min_size=2, max_size=6), min_size=2, max_size=4
        )
    )
    def test_a_contiguous_name_never_yields_a_stumble(self, words: list[str]) -> None:
        en = _filler_tokens_for_language("en")
        assert _find_gap_spans(list(words), tuple(words), en, 1) == []


# ---------------------------------------------------------------------------
# _filler_tokens_for_language
# ---------------------------------------------------------------------------


class TestFillerTokensForLanguage:
    def test_primary_subtag_resolved(self) -> None:
        assert _filler_tokens_for_language("en-US") == _filler_tokens_for_language("en")

    def test_unknown_language_is_empty(self) -> None:
        assert _filler_tokens_for_language("zz") == frozenset()

    def test_none_language_is_empty(self) -> None:
        assert _filler_tokens_for_language(None) == frozenset()

    def test_multiword_filler_stored_as_tuple(self) -> None:
        assert ("o", "sea") in _filler_tokens_for_language("es")


# ---------------------------------------------------------------------------
# End-to-end via _scan_batch (mention rows, span, transcript unchanged)
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("admit_every_kind")
class TestScanBatchGapMentions:
    async def test_filler_split_name_recorded_with_spanning_text(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        text = "we saw ada uh quorne speak"
        mentions = await _run_scan_batch(pattern, text)

        assert len(mentions) == 1
        m = mentions[0]
        # The span covers the filler: mention_text is the raw slice including "uh".
        assert m.mention_text == "ada uh quorne"
        assert text[m.match_start : m.match_end] == "ada uh quorne"
        # Transcript row is never mutated by the match.
        assert text == "we saw ada uh quorne speak"

    async def test_no_stored_form_contains_the_filler(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        await _run_scan_batch(pattern, "ada uh quorne")
        # The match-time tolerance never injects the filler into a stored form.
        assert "uh" not in pattern.alias_names
        assert all("uh" not in name.split() for name in pattern.alias_names)
        assert pattern.canonical_name == "Ada Quorne"
        assert all("uh" not in fold.split() for fold in pattern.asr_folds)

    async def test_false_start_prefix_recorded(self) -> None:
        pattern = _make_pattern("Varic Smithe")
        mentions = await _run_scan_batch(pattern, "then varic smi smithe arrived")
        assert len(mentions) == 1
        assert mentions[0].mention_text == "varic smi smithe"

    async def test_repeat_recorded(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        mentions = await _run_scan_batch(pattern, "ada ada quorne")
        assert len(mentions) == 1
        assert mentions[0].mention_text == "ada ada quorne"

    async def test_two_token_gap_not_recorded(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        mentions = await _run_scan_batch(pattern, "ada uh um quorne")
        assert mentions == []

    async def test_contiguous_match_unchanged(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        text = "here is ada quorne today"
        mentions = await _run_scan_batch(pattern, text)
        assert len(mentions) == 1
        m = mentions[0]
        assert m.mention_text == "ada quorne"
        assert text[m.match_start : m.match_end] == "ada quorne"

    async def test_contiguous_and_gap_prefers_longest(self) -> None:
        # "ada ada quorne": the gap span ("ada ada quorne") overlaps the
        # contiguous "ada quorne"; longest-match-wins keeps the longer span.
        pattern = _make_pattern("Ada Quorne")
        mentions = await _run_scan_batch(pattern, "ada ada quorne")
        assert len(mentions) == 1
        assert mentions[0].mention_text == "ada ada quorne"

    async def test_spanish_multiword_filler(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        mentions = await _run_scan_batch(
            pattern, "vimos a ada o sea quorne hoy", language_code="es"
        )
        assert len(mentions) == 1
        assert mentions[0].mention_text == "ada o sea quorne"


# ---------------------------------------------------------------------------
# Performance scoping
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("admit_every_kind")
class TestGapPassScoping:
    def test_empty_candidate_set_does_no_work(self) -> None:
        # No candidate patterns -> no gap matches, no iteration over entities.
        result, _shadows = EntityMentionScanService._collect_gap_matches(
            "ada uh quorne",
            list(range(len("ada uh quorne"))),
            "ada uh quorne",
            [],
            "en",
        )
        assert result == []

    def test_only_passed_patterns_are_scanned(self) -> None:
        # A pattern that is NOT a candidate (not passed in) yields no gap match,
        # proving the pass is scoped to the candidate list it receives.
        candidate = _make_pattern("Ada Quorne")
        non_candidate = _make_pattern("Varic Smithe")
        text = "ada uh quorne and varic smi smithe"
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        folded, offset_map = _fold_diacritics(text)
        result, _shadows = EntityMentionScanService._collect_gap_matches(
            folded, offset_map, text, [candidate], "en"
        )
        entity_ids = {r[0] for r in result}
        assert candidate.entity_id in entity_ids
        assert non_candidate.entity_id not in entity_ids


# ---------------------------------------------------------------------------
# Provenance of a match (Feature 122, research R3/R4)
# ---------------------------------------------------------------------------


def _pattern_with_alias_ids(
    canonical_name: str,
    aliases: dict[str, uuid.UUID],
    *,
    asr_forms: list[str] | None = None,
) -> _EntityPattern:
    """A pattern whose aliases carry ids, keyed by fold as the loader keys them."""
    return _build_entity_pattern(
        entity_id=uuid.uuid4(),
        canonical_name=canonical_name,
        entity_type="person",
        names=[canonical_name, *aliases],
        case_sensitive_names=set(),
        exclusion_patterns=[],
        alias_id_by_fold={
            name.casefold(): alias_id for name, alias_id in aliases.items()
        },
        asr_forms=asr_forms,
    )


class TestMatchProvenance:
    def test_a_contiguous_name_keeps_todays_provenance(self) -> None:
        alias_id = uuid.uuid4()
        pattern = _pattern_with_alias_ids("Ada Quorne", {"Ada Q Quorne": alias_id})
        provenance = _match_provenance(pattern, "Ada Q Quorne", "en")
        assert provenance == MatchProvenance(DetectionMethod.RULE_MATCH, alias_id, None)

    def test_a_stumble_over_an_alias_carries_that_alias(self) -> None:
        alias_id = uuid.uuid4()
        pattern = _pattern_with_alias_ids("Ada Quorne", {"Bel Quorne": alias_id})
        provenance = _match_provenance(pattern, "Bel uh Quorne", "en")
        assert provenance == MatchProvenance(
            DetectionMethod.RULE_MATCH, alias_id, [GapKind.FILLER]
        )

    def test_a_form_two_aliases_produce_links_to_neither(self) -> None:
        pattern = _pattern_with_alias_ids(
            "Ada Quorne", {"Bel Quorne": uuid.uuid4(), "Bel-Quorne": uuid.uuid4()}
        )
        provenance = _match_provenance(pattern, "Bel Bel Quorne", "en")
        assert provenance.alias_id is None
        assert provenance.gap_kinds == [GapKind.REPEAT]

    def test_a_stumble_over_an_error_form_is_an_asr_match(self) -> None:
        pattern = _make_pattern("Ada Quorne", asr_forms=["Adda Korn"])
        provenance = _match_provenance(pattern, "Adda uh Korn", "en")
        assert provenance == MatchProvenance(
            DetectionMethod.ASR_MATCH, None, [GapKind.FILLER]
        )

    def test_a_name_wins_over_an_error_form_with_the_same_words(self) -> None:
        # The error form differs from the name only in punctuation, so both
        # produce the same tokens; the name wins provenance, as for fluent text.
        pattern = _make_pattern("Ada Quorne", asr_forms=["Ada-Quorne"])
        provenance = _match_provenance(pattern, "Ada uh Quorne", "en")
        assert provenance.detection_method == DetectionMethod.RULE_MATCH

    @settings(deadline=None, max_examples=50)
    @given(
        aliases=st.permutations(["Ada-Quorne", "Ada  Quorne", "Ada Quorne"]),
        asr_forms=st.permutations(["Adda Quorne", "Ada Korn", "Ada Quorn"]),
    )
    def test_the_result_does_not_depend_on_build_order(
        self, aliases: list[str], asr_forms: list[str]
    ) -> None:
        """Names and error forms given in any order give one answer (research R3)."""
        pattern = _build_entity_pattern(
            entity_id=uuid.uuid4(),
            # The canonical name comes first in the build and sorts last, so an
            # order that followed the build would show.
            canonical_name="Bel Quorne",
            entity_type="person",
            names=["Bel Quorne", *aliases],
            case_sensitive_names=set(),
            exclusion_patterns=[],
            asr_forms=list(asr_forms),
        )
        assert _match_provenance(pattern, "Ada Ada Quorne", "en") == MatchProvenance(
            DetectionMethod.RULE_MATCH, None, [GapKind.REPEAT]
        )
        assert [f.tokens for f in pattern.gap_form_seqs][:2] == [
            ("ada", "quorne"),
            ("bel", "quorne"),
        ]

    def test_a_filler_needs_the_texts_language(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        # Spanish has no "uh"; without a filler reading the span is not a stumble.
        assert _match_provenance(pattern, "Ada uh Quorne", "es").gap_kinds is None


@pytest.mark.usefixtures("admit_nothing")
class TestAdmission:
    """Feature 122 (research R5): a stumble whose kinds are not admitted is not emitted."""

    async def test_a_non_admitted_filler_stumble_is_not_recorded(self) -> None:
        mentions = await _run_scan_batch(_make_pattern("Ada Quorne"), "ada uh quorne")
        assert mentions == []

    async def test_a_non_admitted_repeat_leaves_the_clean_name_inside(self) -> None:
        mentions = await _run_scan_batch(_make_pattern("Ada Quorne"), "ada ada quorne")
        assert [m.mention_text for m in mentions] == ["ada quorne"]
        assert mentions[0].gap_kinds is None

    async def test_an_admitted_kind_is_recorded_with_its_kinds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(enums, "ADMITTED_GAP_KINDS", frozenset({GapKind.REPEAT}))
        mentions = await _run_scan_batch(_make_pattern("Ada Quorne"), "ada ada quorne")
        assert [m.mention_text for m in mentions] == ["ada ada quorne"]
        assert mentions[0].gap_kinds == [GapKind.REPEAT]

    def test_admit_all_finds_a_non_admitted_stumble(self) -> None:
        pattern = _make_pattern("Ada Quorne")
        folded, offset_map = _fold_diacritics("ada uh quorne")
        found, _shadows = EntityMentionScanService._collect_gap_matches(
            folded, offset_map, "ada uh quorne", [pattern], "en", admit_all=True
        )
        assert [m[3] for m in found] == ["ada uh quorne"]


async def _run_scan_batch_patterns(
    patterns: list[_EntityPattern], text: str, *, language_code: str = "en"
) -> list[Any]:
    """Drive _scan_batch over several entities' patterns (dry run, no DB)."""
    svc = EntityMentionScanService(session_factory=MagicMock())
    row = _make_segment_row(effective_text=text, language_code=language_code)
    mentions, _skipped, _preview, _lmw, _excl = await svc._scan_batch(
        AsyncMock(),
        batch_rows=[row],
        matcher=_PatternMatcher(patterns),
        full_rescan=True,
        dry_run=True,
        limit=None,
        current_preview_count=0,
    )
    return mentions


@pytest.mark.usefixtures("admit_nothing")
class TestShadows:
    """Feature 122: a non-admitted stumble still arbitrates against other entities.

    Arbitration between entities is unchanged (spec, Edge Cases): before stumbles were
    admitted by kind, a stumble over one entity's name hid another entity's name
    inside it. Dropping the stumble must not hand that other entity a mention.
    """

    async def test_another_entitys_name_inside_a_non_admitted_stumble_stays_hidden(
        self,
    ) -> None:
        full = _make_pattern("Ada Quorne")
        surname = _make_pattern("Quorne")
        mentions = await _run_scan_batch_patterns(
            [full, surname], "so ada uh quorne said"
        )
        assert mentions == []

    async def test_the_entitys_own_clean_name_inside_still_wins(self) -> None:
        full = _make_pattern("Ada Quorne")
        surname = _make_pattern("Quorne")
        mentions = await _run_scan_batch_patterns(
            [full, surname], "so ada ada quorne said"
        )
        assert [(m.entity_id, m.mention_text) for m in mentions] == [
            (full.entity_id, "ada quorne")
        ]

    async def test_an_admitted_stumble_inside_a_non_admitted_one_is_found(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # "ada ada lin uh quorne": the whole span uses a repeat and a filler; the
        # inner "ada lin uh quorne" uses only the (admitted) filler.
        monkeypatch.setattr(enums, "ADMITTED_GAP_KINDS", frozenset({GapKind.FILLER}))
        mentions = await _run_scan_batch(
            _make_pattern("Ada Lin Quorne"), "ada ada lin uh quorne"
        )
        assert [(m.mention_text, m.gap_kinds) for m in mentions] == [
            ("ada lin uh quorne", [GapKind.FILLER])
        ]


class TestCaseSensitiveAliases:
    """Phase 7 review F3: the gap matcher works in casefolded tokens, so a
    case-sensitive alias gets no stumble tolerance (its case could not be checked)."""

    def _pattern(self) -> _EntityPattern:
        return _build_entity_pattern(
            entity_id=uuid.uuid4(),
            canonical_name="Zed Quorne",
            entity_type="organization",
            names=["Zed Quorne", "ZQ Inc"],
            case_sensitive_names={"ZQ Inc"},
            exclusion_patterns=[],
        )

    def test_a_case_sensitive_alias_has_no_gap_form(self) -> None:
        assert ("zq", "inc") not in {f.tokens for f in self._pattern().gap_form_seqs}
        assert ("zed", "quorne") in {f.tokens for f in self._pattern().gap_form_seqs}

    def test_a_stumble_in_the_wrong_case_is_not_found(self) -> None:
        folded, offset_map = _fold_diacritics("so zq zq inc said")
        found, shadows = EntityMentionScanService._collect_gap_matches(
            folded,
            offset_map,
            "so zq zq inc said",
            [self._pattern()],
            "en",
            admit_all=True,
        )
        assert (found, shadows) == ([], [])


class TestMatcherAndProvenanceAgree:
    """Diff review finding 1: the matcher decides whether to emit a stumble from the
    kinds it found; the writer stores the kinds `_match_provenance` re-derives. Both
    must be the same kinds, for every admitted set, or a row would be emitted as
    admitted and stored as not (or the reverse)."""

    @settings(deadline=None, max_examples=200)
    @example(stream=["so", "ada", "uh", "bel", "quorne"], admitted={GapKind.FILLER})
    @example(stream=["ada", "ada", "bel", "quorne"], admitted=set())
    @example(stream=["ada", "uh", "bel", "bel", "quorne"], admitted={GapKind.REPEAT})
    @example(stream=["bel", "quo", "quorne"], admitted={GapKind.FALSE_START})
    @given(
        stream=st.lists(
            st.sampled_from(
                ["ada", "ad", "bel", "be", "quorne", "quo", "uh", "um", "zed"]
            ),
            min_size=2,
            max_size=10,
        ),
        admitted=st.sets(st.sampled_from(list(GapKind))),
    )
    def test_emitted_stumbles_are_stored_with_admitted_kinds(
        self, stream: list[str], admitted: set[GapKind]
    ) -> None:
        pattern = _build_entity_pattern(
            entity_id=uuid.uuid4(),
            canonical_name="Ada Bel Quorne",
            entity_type="person",
            names=["Ada Bel Quorne", "Bel Quorne"],
            case_sensitive_names=set(),
            exclusion_patterns=[],
        )
        text = " ".join(stream)
        folded, offset_map = _fold_diacritics(text)

        def kinds_of(match: tuple[Any, ...]) -> list[GapKind] | None:
            return _match_provenance(pattern, match[3], "en").gap_kinds

        def allowed(kinds: list[GapKind] | None) -> bool:
            return kinds is not None and set(kinds) <= admitted

        every, _ = EntityMentionScanService._collect_gap_matches(
            folded, offset_map, text, [pattern], "en", admit_all=True
        )
        target(float(len(every)))  # steer generation toward streams with stumbles
        with patch.object(enums, "ADMITTED_GAP_KINDS", frozenset(admitted)):
            emitted, _shadows = EntityMentionScanService._collect_gap_matches(
                folded, offset_map, text, [pattern], "en"
            )

        assert all(allowed(kinds_of(m)) for m in emitted)
        emitted_spans = {(m[1], m[2]) for m in emitted}
        assert {(m[1], m[2]) for m in every if allowed(kinds_of(m))} <= emitted_spans
