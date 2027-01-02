"""Which words a narrowed scan searches for, and which transcripts can hold a split name.

Both answers decide what is never read, so each is checked against the real matcher.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    _anchor_words,
    _build_entity_pattern,
    _EntityPattern,
    _fold_diacritics,
    _PatternMatcher,
    _SegmentsToRead,
    _SplitNameTest,
)


def _pattern(*names: str, asr: tuple[str, ...] = ()) -> _EntityPattern:
    return _build_entity_pattern(
        entity_id=uuid.uuid4(),
        canonical_name=names[0],
        entity_type="person",
        names=list(names),
        case_sensitive_names=set(),
        exclusion_patterns=[],
        asr_forms=list(asr),
    )


def _spans(pattern: _EntityPattern, text: str) -> list[tuple[int, int]]:
    """Every match of the pattern in ``text``, stumbled ones included."""
    service = EntityMentionScanService(session_factory=MagicMock())
    folded, offsets = _fold_diacritics(text)
    [(_, regex)] = _PatternMatcher([pattern]).compiled
    plain = [(m.start(), m.end()) for m in regex.finditer(folded)]
    gaps, shadows = service._collect_gap_matches(folded, offsets, text, [pattern], "en")
    return plain + [(m[1], m[2]) for m in gaps] + [(s[1], s[2]) for s in shadows]


class TestAnchorWords:
    def test_one_word_covers_every_form_that_contains_it(self) -> None:
        assert _anchor_words([_pattern("Alfa Bravo", "Bravo", "Mr Bravo")]) == {"bravo"}

    def test_the_longest_word_of_a_form_is_used(self) -> None:
        assert _anchor_words([_pattern("The Foxtrot Of Me")]) == {"foxtrot"}

    def test_a_registered_mishearing_is_covered(self) -> None:
        assert _anchor_words([_pattern("Alfa", asr=("golf hoteling",))]) == {
            "alfa",
            "hoteling",
        }

    def test_a_form_without_a_word_rules_narrowing_out(self) -> None:
        assert _anchor_words([_pattern("Alfa", "!!")]) is None

    def test_accents_and_case_are_folded(self) -> None:
        assert _anchor_words([_pattern("ÉTUDE")]) == {"etude"}


#: What a speaker can put between two words of the name, and what never belongs to it.
_STUMBLES = ["", "", "uh", "um", "o sea", "Al", "Brav", "Charl", "Alfa", "Bravo"]
_OTHER_WORDS = st.lists(st.sampled_from(["said", "there", "Alfa"]), max_size=2)


@st.composite
def _spoken_names(draw: st.DrawFn) -> list[str]:
    """Words holding a name, stumbled over or not, among other words."""
    name = draw(st.sampled_from(["Alfa Bravo Charlie", "Alfa Bravo"])).split()
    words = draw(_OTHER_WORDS)
    for position, word in enumerate(name):
        if position:
            words += draw(st.sampled_from(_STUMBLES)).split()
        words.append(word)
    return words + draw(_OTHER_WORDS)


class TestSplitNameTest:
    @given(
        words=_spoken_names(),
        cuts=st.sets(st.integers(min_value=1, max_value=9), min_size=1, max_size=4),
    )
    @settings(deadline=None, max_examples=600)
    def test_every_split_match_has_a_segment_that_passes(
        self, words: list[str], cuts: set[int]
    ) -> None:
        pattern = _pattern("Alfa Bravo Charlie", "Alfa Bravo", "Bravo")
        anchors = _anchor_words([pattern])
        assert anchors is not None
        edges = [0, *sorted(c for c in cuts if c < len(words)), len(words)]
        segments = [
            " ".join(words[a:b]) for a, b in zip(edges, edges[1:], strict=False)
        ]
        can_hold = _SplitNameTest([pattern], anchors).passes

        starts, position = [], 0
        for segment in segments:
            starts.append((position, position + len(segment)))
            position += len(segment) + 1
        for start, end in _spans(pattern, " ".join(segments)):
            touched = [
                segment
                for segment, (first, last) in zip(segments, starts, strict=True)
                if first < end and start < last
            ]
            if len(touched) > 1:
                assert any(can_hold(segment) for segment in touched), segments

    @pytest.mark.parametrize(
        ("segment", "expected"),
        [
            ("we saw Alfa", True),
            ("Bravo said hello", True),
            ("we saw Alfa um", True),
            ("we saw Bravo there", False),
            ("nothing here", False),
            ("", False),
        ],
    )
    def test_the_name_has_to_reach_an_edge(self, segment: str, expected: bool) -> None:
        pattern = _pattern("Alfa Bravo", "Alfa")
        can_hold = _SplitNameTest([pattern], {"alfa", "bravo"}).passes
        assert can_hold(segment) is expected

    def test_a_one_word_name_cannot_be_split(self) -> None:
        assert not _SplitNameTest([_pattern("Alfa")], {"alfa"}).passes("Alfa")

    @pytest.mark.parametrize(
        ("name", "mishearings", "segments"),
        [
            ("Alfa $", (), ["pay Alfa", "$5 now"]),
            ("Alf ++", (), ["we use Alf", "++x here"]),
            ("& Alfa", (), ["tom&", "Alfa said"]),
            ("Alfa ", (), ["so Alfa", "went home"]),
            # Folding this letter twice gives another word than folding it once.
            ("Zulu", ("\u0149ab k9",), ["so \u0149ab", "K9 there"]),
        ],
    )
    def test_an_unusual_form_can_be_split(
        self, name: str, mishearings: tuple[str, ...], segments: list[str]
    ) -> None:
        pattern = _pattern(name, asr=mishearings)
        anchors = _anchor_words([pattern])
        assert anchors is not None
        assert _spans(pattern, " ".join(segments)), "the matcher finds it"
        assert any(map(_SplitNameTest([pattern], anchors).passes, segments))

    def test_a_name_that_repeats_its_word_can_be_split(self) -> None:
        assert _SplitNameTest([_pattern("Alfa Alfa")], {"alfa"}).passes("so Alfa")

    def test_a_registered_mishearing_can_be_split(self) -> None:
        pattern = _pattern("Alfa", asr=("golf hoteling",))
        anchors = _anchor_words([pattern])
        assert anchors is not None
        assert _SplitNameTest([pattern], anchors).passes("hoteling said")


async def test_a_batch_of_deleted_segments_does_not_end_the_scan() -> None:
    """An empty batch means the end, so the reader has to step over it."""
    row = SimpleNamespace(id=5)
    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            MagicMock(all=MagicMock(return_value=[])),
            MagicMock(all=MagicMock(return_value=[row])),
        ]
    )
    service = EntityMentionScanService(session_factory=MagicMock())
    rows = await service._fetch_segment_batch(
        session,
        video_ids=None,
        language_code=None,
        batch_size=2,
        after_id=1,
        to_read=_SegmentsToRead([1, 2, 3, 4, 5], set(), 5, newest_id=5),
    )
    assert rows == [row]
    assert session.execute.await_count == 2


def test_exclusions_are_searched_once_however_many_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Searching the text again for each match made a busy entity's scan take minutes."""
    pattern = _pattern("Alfa")
    pattern.exclusion_patterns = ["Alfa Golf", "not Alfa"]
    text = "Alfa said. Alfa Golf. not Alfa. " * 50
    matches = [
        (pattern.entity_id, start, end, "Alfa", pattern)
        for start, end in _spans(pattern, text)
    ]
    assert len(matches) == 150
    folded: list[str] = []

    def counting(raw: str) -> tuple[str, list[int]]:
        folded.append(raw)
        return _fold_diacritics(raw)

    monkeypatch.setattr(
        "chronovista.services.entity_mention_scan_service._fold_diacritics", counting
    )
    kept, skipped = EntityMentionScanService._apply_exclusion_patterns(
        matches, text, {pattern.entity_id: pattern}, SimpleNamespace(id=1), False
    )

    assert (len(kept), skipped) == (50, 100)
    assert sorted(folded) == sorted([text, *pattern.exclusion_patterns])


_FOLDED_ALONE = ["é", "’", "\u00ad", "\u200b", "\u0301", "\u00a0", "ß", "ذ", "İ"]


@given(
    st.lists(
        st.sampled_from(["a", "B'", "!", "~", " ", "  ", "\n", "\x1c", "\x7f"])
        | st.sampled_from(_FOLDED_ALONE),
        max_size=14,
    ).map("".join)
)
@settings(deadline=None, max_examples=600)
def test_copying_plain_text_whole_folds_it_as_one_character_at_a_time(
    text: str,
) -> None:
    """The fold of a text is the folds of its characters, one space per space run."""
    expected: list[tuple[str, int]] = []
    in_space = False
    for index, char in enumerate(text):
        folded = _fold_diacritics(char)[0]
        if folded == " ":
            if not in_space:
                expected.append((" ", index))
            in_space = True
        elif folded or char == "\u0301":
            in_space = False
            expected.extend((letter, index) for letter in folded)

    folded_text, offsets = _fold_diacritics(text)
    assert list(zip(folded_text, offsets, strict=True)) == expected
