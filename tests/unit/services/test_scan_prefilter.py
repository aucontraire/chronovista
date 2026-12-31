"""The scan's candidate pre-filter never changes what is found.

``_PatternMatcher.candidates`` skips the entities that share no word with a text, so their
regexes and stumble search never run on it. That is only a speed-up while the answer stays
the same, so these tests compare the real matchers with and without the skipping.
"""

from __future__ import annotations

import re
import sys
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.models.enums import MentionSource
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    _build_entity_pattern,
    _EntityPattern,
    _fold_diacritics,
    _PatternMatcher,
)


class _Unfiltered(_PatternMatcher):
    """The matcher as it was before the pre-filter: every pattern, every text."""

    def candidates(
        self, folded_text: str
    ) -> list[tuple[_EntityPattern, re.Pattern[str]]]:
        return self.compiled


def _pattern(
    *names: str, asr: tuple[str, ...] = (), case_sensitive: tuple[str, ...] = ()
) -> _EntityPattern:
    return _build_entity_pattern(
        entity_id=uuid.uuid4(),
        canonical_name=names[0],
        entity_type="person",
        names=list(names),
        case_sensitive_names=set(case_sensitive),
        exclusion_patterns=[],
        asr_forms=list(asr),
    )


def _service() -> EntityMentionScanService:
    return EntityMentionScanService(session_factory=MagicMock())


def _segment(matcher: _PatternMatcher, text: str) -> Any:
    return _service()._detect_matches(
        text,
        matcher,
        {p.entity_id: p for p, _ in matcher.compiled},
        SimpleNamespace(id=1, language_code="en"),
        True,
        None,
    )


def _metadata(matcher: _PatternMatcher, text: str) -> list[tuple[Any, ...]]:
    mentions, _ = _service()._match_text_for_video(
        video_id="dQw4w9WgXcQ",
        text=text,
        mention_source=MentionSource.DESCRIPTION,
        matcher=matcher,
        pattern_by_entity={p.entity_id: p for p, _ in matcher.compiled},
        dry_run=False,
    )
    return [
        (m.entity_id, m.match_start, m.match_end, m.mention_text, m.detection_method)
        for m in mentions
    ]


# Few words, so that generated names and texts collide often.
_WORDS = st.sampled_from(
    ["zeta", "Quux", "quúx", "QUUX", "wıdget", "Widget", "WİDGET", "acme's", "acme’s"]
    + ["straße", "STRASSE", "a_b", "x1", "o-ring", "--", "!", "uh", "ze"]
)
_NAME = st.lists(_WORDS, min_size=1, max_size=3).map(" ".join)
_TEXT = st.lists(
    st.tuples(_WORDS, st.sampled_from([" ", " ", "\n", "-", "", ", ", "\u200b"])),
    max_size=12,
).map(lambda parts: "".join(word + sep for word, sep in parts))


@st.composite
def _patterns(draw: st.DrawFn) -> list[_EntityPattern]:
    built = []
    for _ in range(draw(st.integers(1, 5))):
        names = draw(st.lists(_NAME, min_size=1, max_size=2, unique=True))
        built.append(
            _pattern(
                *names,
                asr=tuple(draw(st.lists(_NAME, max_size=1))),
                case_sensitive=tuple(names[:1]) if draw(st.booleans()) else (),
            )
        )
    return built


class TestSameAnswer:
    @settings(deadline=None, max_examples=400)
    @given(patterns=_patterns(), text=_TEXT)
    def test_segments_and_metadata_match_the_same_with_and_without_it(
        self, patterns: list[_EntityPattern], text: str
    ) -> None:
        fast, slow = _PatternMatcher(patterns), _Unfiltered(patterns)
        assert _segment(fast, text) == _segment(slow, text)
        assert _metadata(fast, text) == _metadata(slow, text)

    @pytest.mark.parametrize(
        ("pattern", "text"),
        [
            pytest.param(_pattern("Zeta Quux"), "saw ZETA QUUX", id="case"),
            pytest.param(_pattern("Zeta Quux"), "saw Zétà Quúx", id="accents"),
            pytest.param(_pattern("Zeta Quux"), "saw Zeta\nQuux", id="line-break"),
            pytest.param(_pattern("Zeta Quux"), "zeta qu quux", id="stumble"),
            pytest.param(_pattern("Widget"), "a wıdget here", id="dotless-i-in-text"),
            pytest.param(_pattern("Wıdget"), "a widget here", id="dotless-i-in-name"),
            pytest.param(_pattern("Zeta", "--"), "a--b", id="name-without-a-word"),
            pytest.param(
                _pattern("Zeta Quux", asr=("seta cooks",)),
                "saw seta cooks",
                id="speech-recognition-form",
            ),
            pytest.param(
                _pattern("Zeta", case_sensitive=("Zeta",)), "a Zeta", id="exact-case"
            ),
        ],
    )
    def test_every_kind_of_match_survives_among_unrelated_entities(
        self, pattern: _EntityPattern, text: str
    ) -> None:
        others = [_pattern("Unrelated Placeholder"), pattern, _pattern("Other Thing")]
        found, _, _ = _segment(_PatternMatcher(others), text)
        assert [m[0] for m in found] == [pattern.entity_id]
        assert [m[0] for m in _metadata(_PatternMatcher(others), text)] == [
            pattern.entity_id
        ]


def test_the_index_equates_every_letter_the_regex_does() -> None:
    """``re.IGNORECASE`` and the index's key agree on every letter the fold leaves.

    The pre-filter looks words up by key and the regex then compares letters itself. A
    pair the regex equates and the key keeps apart is a match the pre-filter would lose.
    """
    letters = {
        c
        for cp in range(sys.maxunicode + 1)
        if not 0xD800 <= cp <= 0xDFFF
        for c in _fold_diacritics(chr(cp))[0]
        if c.lower() != c or c.upper() != c or c.casefold() != c
    }
    everything = "\n".join(sorted(letters))
    differ = {
        (a, b)
        for a in letters
        for b in re.findall(re.escape(a), everything, re.IGNORECASE)
        if _PatternMatcher._key(a.casefold()) != _PatternMatcher._key(b.casefold())
    }
    assert differ == set()


class TestItActuallySkips:
    """A pre-filter that admits everything is correct and useless; only a clock would
    notice. These pin what makes it fast."""

    def test_only_entities_sharing_a_word_are_candidates_in_the_given_order(
        self,
    ) -> None:
        a, b, c = _pattern("Zeta Quux"), _pattern("Other Thing"), _pattern("Quux Acme")
        matcher = _PatternMatcher([c, b, a])
        assert [p for p, _ in matcher.candidates("a quux here")] == [c, a]
        assert matcher.candidates("nothing shared") == []

    async def test_candidates_are_chosen_per_segment_not_per_batch(self) -> None:
        """A wider text shares a word with far more entities, so choosing once per
        batch or transcript would lose the speed-up without changing a result."""
        texts = ["zeta quux one", "other thing two"]
        matcher = _PatternMatcher([_pattern("Zeta Quux"), _pattern("Other Thing")])
        rows = [
            SimpleNamespace(
                id=i, video_id="v", language_code="en", start_time=0.0, effective_text=t
            )
            for i, t in enumerate(texts)
        ]
        with patch.object(matcher, "candidates", wraps=matcher.candidates) as spy:
            await _service()._scan_batch(
                AsyncMock(),
                batch_rows=rows,
                matcher=matcher,
                full_rescan=False,
                dry_run=True,
                limit=0,
                current_preview_count=0,
                write_scope=set(),
            )
        assert [call.args[0] for call in spy.call_args_list] == texts
