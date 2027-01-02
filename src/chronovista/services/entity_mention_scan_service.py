"""
Entity mention scan service for detecting named entity occurrences in transcripts.

Scans transcript segments for mentions of named entities using PostgreSQL regex
matching with word-boundary support. Supports incremental and full-rescan modes,
batch processing, dry-run previews, and progress reporting.

Feature 038 -- Entity Mention Detection
"""

from __future__ import annotations

import asyncio
import bisect
import logging
import re
import sys
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from types import SimpleNamespace
from typing import Any, NamedTuple, cast

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    false,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chronovista.db.models import EntityAlias as EntityAliasDB
from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.db.models import Video as VideoDB
from chronovista.db.models import VideoTranscript as VideoTranscriptDB
from chronovista.db.transcript_rules import effective_text_sql, language_code_matches
from chronovista.models.entity_mention import EntityMentionCreate
from chronovista.models.enums import (
    SCAN_DETECTION_METHODS,
    DetectionMethod,
    GapKind,
    MentionSource,
    gap_kinds_admitted,
)
from chronovista.repositories.entity_asr_error_repository import (
    EntityAsrErrorRepository,
)
from chronovista.repositories.entity_mention_repository import (
    EntityMentionRepository,
    MentionSpan,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.services.cross_segment_discovery import (
    _STOPWORDS,
)
from chronovista.services.transcript_text_index import (
    SEGMENT_SEPARATOR,
    SegmentInput,
    TranscriptTextIndex,
)
from chronovista.utils.text import INVISIBLE_CPS

logger = logging.getLogger(__name__)

# Minimum alias length before a warning is emitted.
_MIN_ALIAS_LENGTH = 3

# Consecutive failed fetches at the same cursor before a scan gives up. Keyset
# pagination cannot skip a batch it never received, so the choice is retry or
# stop; this bounds the retry.
_MAX_FETCH_RETRIES = 3

# Above this many anchor words a scan reads every segment. The database search takes
# about half a second per word on 4.2M segments, and more names leave less to skip.
_MAX_ANCHOR_WORDS = 50

# Apostrophe look-alikes folded to "'" by the match fold: exactly the characters
# Postgres ``unaccent`` maps to "'", so detection and the ``lower(unaccent(...))``
# visible-name check agree (C1). Without it an alias typed with a keyboard
# apostrophe misses text written with a typographic one ("Acme’s").
_MATCH_APOSTROPHE_CPS = frozenset(
    {0x2018, 0x2019, 0x201B, 0x2032, 0x02B9, 0x02BB, 0x02BC, 0x02BD, 0x02C8, 0xFF07}
)

# Spanish high-frequency words for the ASR-form admission gate (FR-003). The gate
# excludes a multi-word ASR form only when EVERY token is a common word — i.e. the
# form carries no distinctive token to anchor it to a name. ``_STOPWORDS`` (imported
# above) is English-only, which left the gate INERT on this bilingual corpus: it
# rejected zero registered forms. These are the Spanish closed-class function words
# (determiners, prepositions, pronouns, conjunctions, copulas) plus ``fe`` ("faith")
# — the single open-class word needed, because an ASR mis-split of a nickname can
# produce an all-common two-word form ("faith of") that is ordinary Spanish prose
# and would otherwise be admitted and tag every occurrence as a person. This is a
# curated closed-class list, deliberately NOT a dictionary: the dictionary-wide noun
# extension was rejected because it excludes genuine recoveries (a first name beside
# an ordinary-word surname, e.g. a mis-hearing that happens to spell common words).
# Measured collateral of this exact set over the live corpus: exactly one form
# excluded, zero genuine recoveries lost. A per-form reviewer override (FR-011)
# remains the lever for forms the gate cannot catch (a distinctive first name beside
# an English preposition — all-common never fires, so only an override excludes it).
_ES_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "de",
        "del",
        "la",
        "el",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "lo",
        "al",
        "a",
        "en",
        "y",
        "o",
        "u",
        "que",
        "con",
        "por",
        "para",
        "su",
        "sus",
        "mi",
        "mis",
        "tu",
        "tus",
        "se",
        "le",
        "les",
        "me",
        "te",
        "nos",
        "es",
        "son",
        "era",
        "eran",
        "ser",
        "estar",
        "esta",
        "este",
        "esto",
        "esa",
        "ese",
        "eso",
        "como",
        "pero",
        "porque",
        "si",
        "no",
        "ya",
        "muy",
        "mas",
        "sin",
        "sobre",
        "entre",
        "cuando",
        "donde",
        "quien",
        "desde",
        "hasta",
        "hay",
        "todo",
        "toda",
        "todos",
        "todas",
        "otro",
        "otra",
        "cada",
        "ni",
        "e",
        "fe",
    }
)

# The gate's common-word set: English stopwords ∪ the Spanish high-frequency set.
# Single-sourced here; the admission gate (_asr_form_admissible) is its only reader.
_COMMON_WORDS: frozenset[str] = _STOPWORDS | _ES_COMMON_WORDS


# Word-run tokenizer for the cross-segment candidate pre-filter. Matches how the
# ``\b``-anchored entity regex delimits a token (a maximal run of word chars),
# so a transcript word carrying adjacent punctuation ("bravo,") still yields
# the bare token ("bravo") the regex would match — a plain whitespace split
# would not, and would wrongly prune the entity.
_TOKEN_RE = re.compile(r"\w+")

# Printable ASCII words one space apart: text the fold leaves as it is.
_UNFOLDED_RUN_RE = re.compile(r"[!-~]+(?: [!-~]+)*")


def _fold_diacritics(raw: str) -> tuple[str, list[int]]:
    """Fold a string for matching and map folded positions back to raw ones.

    The fold does three things, all so an alias written with normal spaces and
    no accents can match segment text that differs only in those respects:

    1. **Diacritics** — decomposes each character with canonical (NFD)
       normalization and drops non-spacing combining marks (Unicode category
       ``Mn``), so ``"Perú"`` folds to ``"Peru"``. Case is intentionally left
       untouched — callers keep handling case with ``re.IGNORECASE``.
       Compatibility decomposition (NFKD) is deliberately avoided so ``"½"`` or
       the ``"ﬁ"`` ligature are not expanded, which keeps the fold conservative.
    2. **Whitespace** — collapses every run of whitespace (newlines, tabs,
       non-breaking and other Unicode spaces) to a single regular space, so a
       multi-word alias matches a name a caption split across a line break or an
       ``nbsp`` (bug #293). A whitespace run maps to the raw index of its first
       character.
    3. **Invisibles** — drops zero-width characters and the soft hyphen
       (U+200B/U+200C/U+200D/U+FEFF/U+00AD), which are not whitespace but would
       otherwise break a contiguous match.
    4. **Apostrophes** — maps typographic apostrophe look-alikes (``’`` and the
       others in ``_MATCH_APOSTROPHE_CPS``) to ``'``, one character for one, so
       an alias written ``Acme's`` matches ``Acme’s``.

    The fold is not length-preserving: a pre-composed character may decompose,
    a combining mark or invisible disappears, and a whitespace run shrinks to
    one space. The returned offset map records, for every folded position, the
    index of the RAW character that produced it, so a match found in folded
    space can be sliced back out of the raw text with correct offsets.

    Parameters
    ----------
    raw : str
        The original (possibly accented / oddly-spaced) string.

    Returns
    -------
    tuple[str, list[int]]
        A ``(folded_text, offset_map)`` pair.  ``offset_map`` has the same
        length as ``folded_text``; ``offset_map[i]`` is the index in ``raw`` of
        the character that produced ``folded_text[i]``.  A folded match spanning
        ``[f_start, f_end)`` maps to raw ``[offset_map[f_start],
        offset_map[f_end - 1] + 1)``.
    """
    folded_chars: list[str] = []
    offset_map: list[int] = []
    prev_was_space = False
    next_index = 0
    while next_index < len(raw):
        # Whole transcripts are folded, so copy what does not change in one step.
        if run := _UNFOLDED_RUN_RE.match(raw, next_index):
            folded_chars.append(run.group())
            offset_map.extend(range(next_index, run.end()))
            next_index = run.end()
            prev_was_space = False
            continue
        raw_index, char = next_index, raw[next_index]
        next_index += 1
        if ord(char) in INVISIBLE_CPS:
            continue
        if char.isspace():
            if not prev_was_space:
                folded_chars.append(" ")
                offset_map.append(raw_index)
                prev_was_space = True
            continue
        prev_was_space = False
        if ord(char) in _MATCH_APOSTROPHE_CPS:
            folded_chars.append("'")
            offset_map.append(raw_index)
            continue
        for decomposed in unicodedata.normalize("NFD", char):
            if unicodedata.category(decomposed) == "Mn":
                continue
            folded_chars.append(decomposed)
            offset_map.append(raw_index)
    return "".join(folded_chars), offset_map


def _tokens(form: str) -> list[str]:
    """Return the fold+casefold word-run tokens of a name *form*.

    Folds the form with :func:`_fold_diacritics` (dropping accents, collapsing
    whitespace, stripping invisibles), casefolds it, and splits it into maximal
    word-char runs with :data:`_TOKEN_RE`. This mirrors how the ``\\b``-anchored
    entity regex delimits a token, so a form carrying adjacent punctuation
    (``"bravo,"``) yields the bare token (``"bravo"``) the regex would match; a
    plain whitespace split would not.

    Parameters
    ----------
    form : str
        A name form (canonical name or alias), possibly accented or punctuated.

    Returns
    -------
    list[str]
        The fold+casefold word-run tokens, in order; empty for a form with no
        word characters.
    """
    return _TOKEN_RE.findall(_fold_diacritics(form)[0].casefold())


def _match_form_tokens(
    raw_forms: Iterable[str], folded_forms: Iterable[str] = ()
) -> set[str]:
    """Every token that can anchor a match for one entity -- the SINGLE home.

    The one relation the scoped-scan widening
    (:meth:`EntityMentionScanService._shared_token_neighbour_ids`) widens by and the
    cross-segment / per-segment candidate pre-filters admit on. It is the union of
    (a) the tokens of every raw form (names, and raw admissible ASR strings on the
    neighbour path), folded + split via :func:`_tokens`, and (b) the tokens of every
    already-folded form, split via ``_TOKEN_RE`` -- a built pattern's
    :attr:`_EntityPattern.asr_folds` are diacritic-folded + casefolded, so they
    tokenise directly, exactly as :attr:`_EntityPattern.gap_form_seqs` reads them.
    (Folding is idempotent, so a raw ASR string folded via :func:`_tokens` yields the
    same tokens as its pre-folded ``asr_fold`` -- the two input slots are a
    convenience, not two tokenisers.)

    WHY every consumer must route through here: an entity's ``pg_pattern`` alternation
    is built from exactly these forms (names + admissible ASR folds; see
    :func:`_build_entity_pattern`). A gap/regex match needs ALL of a form's tokens
    present; the relation admits on ANY shared token; ``ALL => ANY`` makes the relation
    a sound superset of the matcher -- but only while every form that can match also
    contributes its tokens here. A consumer that reads names only silently drops
    ASR-only matches (Feature 111: the scoped-widening shadowing false positive and the
    cross-segment pre-filter false negative). Coverage, not provenance: the union is
    unconditional -- a fold that coincides with a real name is kept out of ``asr_folds``
    for provenance, but its tokens are already covered by the name.

    Parameters
    ----------
    raw_forms : Iterable[str]
        Forms folded + split here via :func:`_tokens`: an entity's names (canonical +
        aliases), and on the neighbour-widening path its raw admissible ASR strings.
    folded_forms : Iterable[str]
        Already fold+casefolded forms split directly via ``_TOKEN_RE`` -- a built
        pattern's :attr:`_EntityPattern.asr_folds`. Defaults to empty for callers that
        pass every form raw.

    Returns
    -------
    set[str]
        Every token that can anchor a match for the entity.
    """
    tokens: set[str] = set()
    for form in raw_forms:
        tokens.update(_tokens(form))
    for fold in folded_forms:
        tokens.update(_TOKEN_RE.findall(fold))
    return tokens


def _any_form_tokenless(
    raw_forms: Iterable[str], folded_forms: Iterable[str] = ()
) -> bool:
    """True if any match form (name OR ASR fold) has no word tokens.

    Total over the SAME form set as :func:`_match_form_tokens` (raw forms split via
    :func:`_tokens`, folded forms via ``_TOKEN_RE``), so the pre-filters' ``always_run``
    decision never rests on the caller having pre-filtered admission. A token-empty
    form -- a punctuation-only alias, or (should admission ever be bypassed) a
    token-empty ASR fold -- still forces the entity to always run: it can match
    ``\\b(...)\\b`` wedged between word characters yet carries no gating token.
    Admissible ASR folds always carry tokens (:func:`_asr_form_admissible` rejects a
    token-empty form), so in production -- admission applied at the single build site --
    only names trigger this; making the check total removes the reliance on that
    unenforced caller contract. The scope/neighbour widening does not need it (it only
    intersects token sets).
    """
    return any(not _tokens(form) for form in raw_forms) or any(
        not _TOKEN_RE.findall(fold) for fold in folded_forms
    )


# Per-language disfluency / filler phrases (Feature 111 US3, FR-010). At match
# time a single interrupting token between two adjacent tokens of an entity name
# is tolerated when it is one of these (compared fold+casefolded, the same space
# the matcher works in). Multi-word fillers (e.g. Spanish "o sea") are a closed,
# enumerated exception to the one-token rule and are stored as token tuples; the
# open-ended false-start / repeat tolerances stay strictly single-token. This is
# a MATCH-TIME tolerance ONLY: no filler is ever written into a stored name,
# alias, or ASR-error form -- it merely lets the matcher span an interruption.
_FILLER_PHRASES_BY_LANG: dict[str, tuple[str, ...]] = {
    "en": ("uh", "um", "er", "hmm", "uhh"),
    "es": ("este", "pues", "eh", "o sea"),
}

# Each filler phrase pre-tokenised with the same fold the matcher uses, so a
# membership test compares like with like. Single-word fillers become 1-tuples.
_FILLER_TOKENS_BY_LANG: dict[str, frozenset[tuple[str, ...]]] = {
    lang: frozenset(tuple(toks) for phrase in phrases if (toks := _tokens(phrase)))
    for lang, phrases in _FILLER_PHRASES_BY_LANG.items()
}


def _filler_tokens_for_language(
    language: str | None,
) -> frozenset[tuple[str, ...]]:
    """Return the filler token tuples for a transcript *language* code.

    The language code is matched on its primary subtag (``"en-US"`` -> ``"en"``),
    case-insensitively. An unknown or missing language yields an empty set, so the
    gap pass then applies only the language-independent false-start / repeat
    tolerances -- never a filler word from another language.

    Parameters
    ----------
    language : str | None
        A BCP-47-ish language code (e.g. ``"en"``, ``"es-MX"``) or ``None``.

    Returns
    -------
    frozenset[tuple[str, ...]]
        The fold+casefold token tuples of the language's filler phrases.
    """
    if not language:
        return frozenset()
    return _FILLER_TOKENS_BY_LANG.get(language.split("-")[0].lower(), frozenset())


def _find_gap_spans(
    seg_tokens: list[str],
    form_tokens: tuple[str, ...],
    filler_tokens: frozenset[tuple[str, ...]],
    max_filler_len: int,
) -> list[tuple[int, int, tuple[GapKind, ...]]]:
    """Find gap-tolerant occurrences of *form_tokens* in a token stream.

    Scans ``seg_tokens`` left to right for the ordered token sequence
    ``form_tokens``, allowing between each pair of adjacent name tokens AT MOST
    ONE interrupting token that qualifies as either (a) a member of a per-language
    filler set, (b) a fold-prefix of length >= 2 of the immediately following name
    token (a false start), or (c) a repeat of the immediately preceding name token.
    A closed set of enumerated multi-word filler phrases (``filler_tokens`` entries
    longer than one token) is the only case where more than one interrupting token
    is admitted. A gap of more than one token that is not such a phrase, or a
    non-qualifying token, aborts the match.

    Only matches that actually used at least one gap are returned: a purely
    contiguous occurrence is already produced by the ``\\b``-anchored entity regex,
    so re-emitting it here would duplicate it. Matches are leftmost and
    non-overlapping (the scan resumes past a match), mirroring ``finditer``.

    Parameters
    ----------
    seg_tokens : list[str]
        The segment's fold+casefold word-run tokens, in order.
    form_tokens : tuple[str, ...]
        The entity form's fold+casefold tokens; must have length >= 2.
    filler_tokens : frozenset[tuple[str, ...]]
        Admissible filler phrases as fold+casefold token tuples.
    max_filler_len : int
        The largest token count across ``filler_tokens`` (>= 1).

    Each gap is classified by the first test that admits it, in the order above:
    filler (a listed phrase included), false start, repeat (Feature 122,
    :class:`GapKind`).

    Returns
    -------
    list[tuple[int, int, tuple[GapKind, ...]]]
        ``(start_index, end_index, kinds)``: inclusive token indexes and the sorted,
        distinct stumble kinds the match used, one per gap-using match.
    """
    spans: list[tuple[int, int, tuple[GapKind, ...]]] = []
    n = len(seg_tokens)
    flen = len(form_tokens)
    i = 0
    while i < n:
        if seg_tokens[i] != form_tokens[0]:
            i += 1
            continue
        si = i + 1
        kinds: set[GapKind] = set()
        ok = True
        for fi in range(1, flen):
            following = form_tokens[fi]
            preceding = form_tokens[fi - 1]
            # Contiguous continuation is always preferred and never a gap.
            if si < n and seg_tokens[si] == following:
                si += 1
                continue
            # Single interrupting token: filler word, false-start prefix, or
            # a repeat of the preceding name token.
            if si + 1 < n and seg_tokens[si + 1] == following:
                interrupter = seg_tokens[si]
                kind: GapKind | None = None
                if (interrupter,) in filler_tokens:
                    kind = GapKind.FILLER
                elif len(interrupter) >= 2 and following.startswith(interrupter):
                    kind = GapKind.FALSE_START
                elif interrupter == preceding:
                    kind = GapKind.REPEAT
                if kind is not None:
                    si += 2
                    kinds.add(kind)
                    continue
            # Enumerated multi-word filler phrase (the only >1-token gap).
            matched_phrase = False
            for k in range(2, max_filler_len + 1):
                if (
                    si + k < n
                    and seg_tokens[si + k] == following
                    and tuple(seg_tokens[si : si + k]) in filler_tokens
                ):
                    si += k + 1
                    kinds.add(GapKind.FILLER)
                    matched_phrase = True
                    break
            if matched_phrase:
                continue
            ok = False
            break
        if ok and kinds:
            spans.append((i, si - 1, tuple(sorted(kinds, key=lambda k: k.value))))
            i = si
        else:
            i += 1
    return spans


def _asr_form_admissible(form: str) -> bool:
    """Return True if an ASR-error *form* may be admitted as a match pattern.

    Three conjunctive gates (Feature 111, FR-002/FR-002a/FR-003) decide whether a
    registered ASR-error form is safe to match on:

    - **multiword** (FR-002): a single-word form is never admissible. A form is
      multiword iff it contains whitespace, matching the ``entity_asr_errors``
      multiword-candidate filter, so a single-word form can never reach the
      match-pattern builder.
    - **no one-char token** (FR-002a): a form with a ``<= 1``-char token (a stray
      single-letter token) is junk and is excluded.
    - **not all-common** (FR-003): a form whose *every* token is a common word
      (:data:`_COMMON_WORDS`) carries no distinctive name token and is excluded; a
      form that keeps a distinctive token (a surname beside a particle like ``de``
      / ``al``) stays admissible.

    This is the sole admission decision. A per-form reviewer override
    (``usable_as_match_pattern``) is a future *conjunctive* restriction — it can
    only further exclude, never re-admit a gate-excluded form.

    Notes
    -----
    ``_COMMON_WORDS`` is the function-word set for the transcript languages —
    English stopwords plus the Spanish closed-class set (:data:`_ES_COMMON_WORDS`).
    English-only left this gate inert on the bilingual corpus (it rejected zero
    forms); the Spanish set is what makes it do any work, excluding an all-common
    two-word Spanish mis-split ("faith of") with measured zero collateral. The set is
    deliberately closed-class, NOT a dictionary: a dictionary-wide *noun* extension
    was rejected because it excludes genuine recoveries (a first name beside an
    ordinary-word surname). A form that keeps a distinctive token but still mis-fires
    (a distinctive first name beside an English preposition) is outside this gate's
    reach by design — the FR-011 ``usable_as_match_pattern`` override is the lever for
    those.

    Parameters
    ----------
    form : str
        The raw ASR-error form.

    Returns
    -------
    bool
        True iff the form passes all three gates.
    """
    if " " not in form.strip():
        return False
    tokens = _tokens(form)
    if not tokens:
        return False
    if any(len(token) <= 1 for token in tokens):
        return False
    # Admissible iff at least one token is distinctive (not a common word).
    return not all(token in _COMMON_WORDS for token in tokens)


@dataclass
class ScanResult:
    """Aggregate statistics returned after a scan completes.

    Parameters
    ----------
    segments_scanned : int
        Total number of transcript segments examined.
    mentions_found : int
        Number of new entity mention rows inserted (or previewed).
    mentions_skipped : int
        Number of mention matches that were already present (incremental mode).
    unique_entities : int
        Count of distinct entities found. A full rescan counts every entity whose name
        it found, whether or not anything was written. A normal scan of transcripts
        counts those with a new mention; of titles and descriptions, every match. A
        dry run leaves out names a correction already recorded: it reports what would
        be created.
    unique_videos : int
        Count of distinct videos those entities were found in.
    duration_seconds : float
        Wall-clock time spent on the scan.
    dry_run : bool
        Whether this was a dry-run (no writes).
    failed_batches : int
        Number of batches left unscanned: one that raised while being searched, or the
        fetch the scan gave up on. A fetch that worked on a retry lost nothing.
    dry_run_matches : list[dict] | None
        Preview match data when ``dry_run=True``, else ``None``.
    skipped_longest_match : int
        Number of matches suppressed by longest-match-wins disambiguation.
    skipped_exclusion_pattern : int
        Number of matches suppressed by exclusion pattern overlap.
    """

    segments_scanned: int = 0
    mentions_found: int = 0
    mentions_skipped: int = 0
    unique_entities: int = 0
    unique_videos: int = 0
    duration_seconds: float = 0.0
    dry_run: bool = False
    failed_batches: int = 0
    dry_run_matches: list[dict[str, Any]] | None = None
    skipped_longest_match: int = 0
    skipped_exclusion_pattern: int = 0
    # Resumability (#291): the last committed keyset position, and whether the
    # scan reached the end of its scope. `last_processed_id` is the transcript
    # segment id; `last_processed_video_id` is the metadata video id. A caller
    # (the CLI) persists these per batch to enable `--resume`.
    last_processed_id: int | None = None
    last_processed_video_id: str | None = None
    completed: bool = False
    # What the two counts count, kept so merged results count each id once.
    entity_ids: set[uuid.UUID] = field(default_factory=set)
    video_ids: set[str] = field(default_factory=set)

    def add_found(self, found: Iterable[tuple[uuid.UUID, str]]) -> None:
        """Count these ``(entity_id, video_id)`` pairs as found."""
        for entity_id, video_id in found:
            self.entity_ids.add(entity_id)
            self.video_ids.add(video_id)
        self.unique_entities = len(self.entity_ids)
        self.unique_videos = len(self.video_ids)


def merge_scan_results(results: Sequence[ScanResult]) -> ScanResult:
    """The transcript and metadata passes of one scan, as one result.

    Counts are summed, except the entities and videos: the passes find many of the same
    ones, so those are united. Shared by the API and the CLI.
    """
    previews = [r.dry_run_matches for r in results if r.dry_run_matches is not None]
    entity_ids = {i for r in results for i in r.entity_ids}
    video_ids = {i for r in results for i in r.video_ids}
    return ScanResult(
        segments_scanned=sum(r.segments_scanned for r in results),
        mentions_found=sum(r.mentions_found for r in results),
        mentions_skipped=sum(r.mentions_skipped for r in results),
        unique_entities=len(entity_ids),
        unique_videos=len(video_ids),
        duration_seconds=sum(r.duration_seconds for r in results),
        dry_run=any(r.dry_run for r in results),
        failed_batches=sum(r.failed_batches for r in results),
        dry_run_matches=[m for p in previews for m in p] if previews else None,
        skipped_longest_match=sum(r.skipped_longest_match for r in results),
        skipped_exclusion_pattern=sum(r.skipped_exclusion_pattern for r in results),
        entity_ids=entity_ids,
        video_ids=video_ids,
    )


class _GapForm(NamedTuple):
    """One token sequence the gap matcher scans for, with its provenance."""

    tokens: tuple[str, ...]
    is_asr: bool
    alias_id: uuid.UUID | None


class MatchProvenance(NamedTuple):
    """Which form a match is and how it was spoken (Feature 122, research R1/R4)."""

    detection_method: DetectionMethod
    alias_id: uuid.UUID | None
    gap_kinds: list[GapKind] | None


@dataclass
class _EntityPattern:
    """Pre-compiled pattern data for a single named entity."""

    entity_id: uuid.UUID
    canonical_name: str
    entity_type: str
    pg_pattern: str  # diacritic-folded, re.escaped alias alternation (no \b)
    alias_names: list[str]  # all raw names contributing to pattern
    # Provenance (#298): diacritic-folded alias name -> alias id, for folds that
    # map to exactly ONE alias. A matched span is attributed to an alias by
    # folding it and looking it up here; a fold shared by two aliases
    # (e.g. "pena"/"peña") is absent, so such spans record NULL — the matcher
    # can't tell them apart either, so we don't guess.
    alias_id_by_fold: dict[str, uuid.UUID] = field(default_factory=dict)
    # Provenance (#279/Feature 111): fold+casefold values that are ASR-sourced
    # (registered in ``entity_asr_errors``), keyed the same way as
    # ``alias_id_by_fold`` so a matched span's folded key tells the writer which
    # provenance to record. A fold that also maps to a real name (canonical or
    # alias) is NOT here — real names win provenance — so such a span keeps
    # ``rule_match`` and its alias id.
    asr_folds: frozenset[str] = frozenset()
    exclusion_patterns: list[str] = field(default_factory=list)
    # Names that opted into case-sensitive matching (#177). The gap matcher works in
    # casefolded tokens, so these get no stumble tolerance (Feature 122).
    case_sensitive_names: frozenset[str] = frozenset()
    # True when at least one alias opted into case-sensitive matching (#177).
    # The pattern then carries per-alternative `(?i:...)` scopes and MUST be
    # compiled without the global IGNORECASE flag, which would override them.
    has_case_sensitive_alias: bool = False

    @cached_property
    def gap_form_seqs(self) -> tuple[_GapForm, ...]:
        """Multi-token token sequences the disfluency-gap matcher scans for.

        A pure function of this entity's own names and ASR folds -- it reads
        nothing about any segment -- so it is computed once per pattern and
        cached here, hoisted out of ``_collect_gap_matches``'s per-segment loop
        (Feature 111 US3). Previously this set was rebuilt for every pattern on
        every scanned segment; because the value depends only on the pattern,
        that was ~segments x patterns reconstructions of ~patterns distinct
        results. Names fold+tokenise via ``_tokens``; ``asr_folds`` are already
        fold+casefold so they tokenise directly. Single-token forms are dropped:
        a one-token name has no interior boundary for a gap.

        Each sequence carries its provenance by the contiguous rules (Feature 122,
        research R3): a sequence a real name produces is never an ASR form, and it
        links to an alias only when exactly one alias produces it. The order is
        fixed (names first, then by tokens) because the first sequence that spans
        a stumble decides it, in :meth:`EntityMentionScanService._collect_gap_matches`
        and in :func:`_match_provenance` alike.
        """
        name_aliases: dict[tuple[str, ...], set[uuid.UUID | None]] = {}
        for name in (self.canonical_name, *self.alias_names):
            if name in self.case_sensitive_names:
                continue
            toks = tuple(_tokens(name))
            if len(toks) >= 2:
                fold_key = _fold_diacritics(name)[0].casefold()
                name_aliases.setdefault(toks, set()).add(
                    self.alias_id_by_fold.get(fold_key)
                )
        asr_seqs: set[tuple[str, ...]] = set()
        for fold in self.asr_folds:
            toks = tuple(_TOKEN_RE.findall(fold))
            if len(toks) >= 2 and toks not in name_aliases:
                asr_seqs.add(toks)
        names = [
            _GapForm(toks, False, next(iter(ids)) if len(ids) == 1 else None)
            for toks, ids in sorted(name_aliases.items())
        ]
        return (*names, *(_GapForm(toks, True, None) for toks in sorted(asr_seqs)))


def _compile_entity_regex(pattern: _EntityPattern) -> re.Pattern[str]:
    """Compile an entity's alias alternation with the right case behaviour.

    Transcript and metadata scanning compile the same pattern independently.
    Setting the flag in one and not the other would silently make an alias
    case-sensitive in transcripts but not in titles — a divergence no test
    asserting counts would notice — so both call this.

    The global ``IGNORECASE`` is dropped only when an alias opted in, because
    a global flag overrides the per-alternative ``(?i:...)`` scopes that carry
    the distinction.
    """
    flags = re.NOFLAG if pattern.has_case_sensitive_alias else re.IGNORECASE
    return re.compile(r"\b(" + pattern.pg_pattern + r")\b", flags)


class _PatternMatcher:
    """Entity patterns compiled once, with an index of which can match a given text.

    Running every entity's regex over every text dominated the scan: thousands of
    patterns per segment, of which a typical segment can contain about ten. A match
    needs every word token of the matched form to be in the text, so an entity that
    shares no token with the text cannot match. :meth:`candidates` skips exactly those,
    which leaves the matches unchanged.

    Build it once per run; ask for candidates once PER TEXT (segment, title,
    description). Asking once per batch or per transcript would stay correct and lose
    the speed-up, because a longer text shares a token with far more entities.
    """

    def __init__(self, patterns: Iterable[_EntityPattern]) -> None:
        self.compiled: list[tuple[_EntityPattern, re.Pattern[str]]] = []
        self._always_run: set[int] = set()
        self._positions_by_token: dict[str, list[int]] = {}
        for pattern in patterns:
            try:
                regex = _compile_entity_regex(pattern)
            except re.error:
                logger.warning(
                    "Failed to compile regex for entity %s (%s), skipping",
                    pattern.canonical_name,
                    pattern.entity_id,
                )
                continue
            position = len(self.compiled)
            self.compiled.append((pattern, regex))
            names = (pattern.canonical_name, *pattern.alias_names)
            # A form with no word tokens (a punctuation-only alias) can still match
            # between word characters, yet has no token to be found by.
            if _any_form_tokenless(names, pattern.asr_folds):
                self._always_run.add(position)
                continue
            for key in {
                self._key(t) for t in _match_form_tokens(names, pattern.asr_folds)
            }:
                self._positions_by_token.setdefault(key, []).append(position)

    @staticmethod
    def _key(casefolded: str) -> str:
        """Casefolded text with dotless ``ı`` read as ``i``, as ``re.IGNORECASE`` does.

        It is the one letter, after :func:`_fold_diacritics`, that the regex matches
        and ``casefold`` keeps apart.
        """
        return casefolded.replace("\u0131", "i")

    def candidates(
        self, folded_text: str
    ) -> list[tuple[_EntityPattern, re.Pattern[str]]]:
        """The patterns that can match ``folded_text``, in the order they were given.

        The order matters: matches are collected in it, and arbitration breaks ties by
        it. Positions are looked up, not filtered from the full list, which would cost
        most of the speed-up.
        """
        positions = set(self._always_run)
        for token in set(_TOKEN_RE.findall(self._key(folded_text.casefold()))):
            positions.update(self._positions_by_token.get(token, ()))
        return [self.compiled[i] for i in sorted(positions)]


def _words_of_each_form(pattern: _EntityPattern) -> list[tuple[str, set[str]]]:
    """Every form ``pattern`` matches, mishearings included, folded, with its words.

    Kept per form: what a scan can leave unread depends on which words belong to the
    same form.
    """
    forms = [
        (_fold_diacritics(name)[0], _match_form_tokens([name]))
        for name in (pattern.canonical_name, *pattern.alias_names)
    ]
    # Folded already. Folding "\u0149" twice gives another word than folding it once.
    forms.extend(
        (fold, _match_form_tokens((), [fold])) for fold in sorted(pattern.asr_folds)
    )
    return [
        (
            _PatternMatcher._key(form.casefold()),
            {_PatternMatcher._key(word) for word in words},
        )
        for form, words in forms
    ]


def _anchor_words(patterns: Iterable[_EntityPattern]) -> set[str] | None:
    """Words of which every match of ``patterns`` contains at least one.

    A match, stumbled or split across segments included, holds every word of the form
    it matched, so one word per form is enough; the longest is usually the rarest.

    Returns
    -------
    set[str] | None
        The words, keyed as :meth:`_PatternMatcher._key` does, or ``None`` when a form
        has no word to search for.
    """
    forms: list[set[str]] = []
    for pattern in patterns:
        forms.extend(words for _, words in _words_of_each_form(pattern))
    if not all(forms):
        return None
    anchors: set[str] = set()
    for words in sorted(forms, key=len):
        if not words & anchors:
            anchors.add(max(words, key=lambda word: (len(word), word)))
    return anchors


class _InverseFold(NamedTuple):
    """The match fold read backwards: what each folded character is written as."""

    written_as: dict[str, str]
    dropped: str
    expanding: dict[str, str]


@lru_cache(maxsize=1)
def _inverse_fold() -> _InverseFold:
    """Invert :func:`_fold_diacritics` + casefold over all of Unicode.

    Derived from the fold, never written by hand, so a change to the fold cannot leave
    the database search behind it.
    """
    written_as: dict[str, list[str]] = {}
    dropped: list[int] = []
    expanding: dict[str, str] = {}
    # From 1: Postgres text cannot hold NUL. Surrogates are not characters.
    for code in (*range(1, 0xD800), *range(0xE000, sys.maxunicode + 1)):
        char = chr(code)
        folded = _PatternMatcher._key(_fold_diacritics(char)[0].casefold())
        if not folded:
            dropped.append(code)
        elif len(folded) > 1:
            expanding[char] = folded
        elif folded != char:
            written_as.setdefault(folded, []).append(char)
    return _InverseFold(
        {folded: "".join(chars) for folded, chars in written_as.items()},
        _regex_ranges(dropped),
        expanding,
    )


def _regex_ranges(codes: Iterable[int]) -> str:
    """Character-class body for ``codes``, with consecutive ones written as ranges."""
    ranges: list[tuple[int, int]] = []
    for code in sorted(codes):
        if ranges and code == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], code)
        else:
            ranges.append((code, code))
    return "".join(
        chr(first) if first == last else f"{chr(first)}-{chr(last)}"
        for first, last in ranges
    )


def _may_contain_sql(
    effective_text: ColumnElement[str], anchors: set[str]
) -> ColumnElement[bool]:
    """SQL condition that holds for every text in which an anchor word can be matched.

    It may also hold for a text that has none of them (a word inside a longer one): the
    matcher decides, this only saves it from reading the rest. The anchors are expanded
    to every spelling the fold accepts; folding each stored text in SQL instead is far
    slower, and ``unaccent`` folds differently.
    """
    inverse = _inverse_fold()

    def spelled(anchor: str, between: str) -> str:
        return between.join(
            f"[{char}{inverse.written_as.get(char, '')}]" for char in anchor
        )

    words = sorted(anchors)
    plain = [spelled(word, "") for word in words]
    # A character such as "ß" folds to several letters, so it lines up with no single
    # one. Texts holding one that could be part of an anchor are always read.
    letters = set().union(*words)
    expanding = [
        ord(char) for char, folded in inverse.expanding.items() if letters & set(folded)
    ]
    if expanding:
        plain.append(f"[{_regex_ranges(expanding)}]")

    # Combining marks and invisible characters can sit inside a word. Allowing for them
    # is slow, so only the few texts that have any are searched that way.
    dropped = f"[{inverse.dropped}]"
    return case(
        (
            func.octet_length(effective_text) == func.char_length(effective_text),
            or_(
                false(),
                *(
                    func.lower(effective_text).contains(word, autoescape=True)
                    for word in words
                    if word.isascii()
                ),
            ),
        ),
        else_=or_(
            effective_text.regexp_match("|".join(plain)),
            and_(
                effective_text.regexp_match(dropped),
                effective_text.regexp_match(
                    "|".join(spelled(word, f"{dropped}*") for word in words)
                ),
            ),
        ),
    )


class _SplitNameTest:
    """Tells whether a name split across segments can have its anchor in a segment.

    Such a name runs on into the next segment or the previous one, so on that side
    nothing but words of the name, or of a stumble in it, lies between the anchor and the
    segment's edge. Only transcripts with a segment that passes need the split-name pass.
    """

    def __init__(self, patterns: Iterable[_EntityPattern], anchors: set[str]) -> None:
        words: set[str] = set()
        for pattern in patterns:
            for form, form_words in _words_of_each_form(pattern):
                # Only a bare word cannot be split: "C ++" has one word and can be.
                if form_words != {form}:
                    words.update(form_words)
        self._anchors = anchors & words
        # Every stumble _find_gap_spans admits: a repeat is a word of the name already.
        self._inside_name = (
            words
            | {word[:end] for word in words for end in range(2, len(word))}
            | {
                _PatternMatcher._key(token)
                for phrases in _FILLER_TOKENS_BY_LANG.values()
                for phrase in phrases
                for token in phrase
            }
        )

    def passes(self, effective_text: str) -> bool:
        tokens = [_PatternMatcher._key(token) for token in _tokens(effective_text)]
        anchored = [i for i, token in enumerate(tokens) if token in self._anchors]
        if not anchored:
            return False
        return self._inside_name.issuperset(
            tokens[: anchored[0]]
        ) or self._inside_name.issuperset(tokens[anchored[-1] + 1 :])


class _SegmentsToRead(NamedTuple):
    """The part of the library a scan of few entities has to read.

    ``transcripts`` are the ones the split-name pass has to read. Segments added after
    ``newest_id``, such as a transcript downloaded again during the scan, were not
    searched and are all read.
    """

    segment_ids: list[int]
    transcripts: set[tuple[str, str]]
    segments_in_scope: int
    newest_id: int


def _build_entity_pattern(
    *,
    entity_id: uuid.UUID,
    canonical_name: str,
    entity_type: str,
    names: list[str],
    case_sensitive_names: set[str],
    exclusion_patterns: list[str],
    alias_id_by_fold: dict[str, uuid.UUID] | None = None,
    asr_forms: list[str] | None = None,
) -> _EntityPattern:
    """Build an :class:`_EntityPattern` from a name set.

    The ONE place the match pattern is constructed, shared by DB loading
    (:meth:`EntityMentionScanService._load_entity_patterns`) and any caller that
    must match provisional names with the *exact same rule* (e.g. candidate
    discovery grounding a not-yet-created entity). Forking this logic would
    silently diverge the two matchers.

    Builds the diacritic-folded alternation ``alias1|alias2|...``: names are folded
    (accents stripped) so the pattern matches accented occurrences in folded text
    (alias "Cafe" matches "Café"); case is handled by ``re.IGNORECASE`` at compile
    time. Names that fold to empty (pure combining marks) are dropped. Case
    sensitivity is per ALIAS but the alternation is per ENTITY, and Python picks the
    first matching alternative — so the list is sorted longest-first and each
    case-sensitive alternative carries its own ``(?i:...)`` scope rather than
    splitting the group (which would break the length ordering). When nothing opts
    in, the pattern and the global ``IGNORECASE`` are built exactly as before.

    ``asr_forms`` (Feature 111 US1b) are registered ASR-error strings, already
    gated for admissibility by the caller. They are folded and added to the
    alternation exactly like names (always case-insensitive), so they match
    transcript text, and their fold+casefold values populate
    :attr:`_EntityPattern.asr_folds` for provenance. **Collision precedence:** a
    folded value that also belongs to a real name (canonical or any alias) is kept
    out of ``asr_folds`` — real names win provenance — so a garble that coincides
    with a real name still records ``rule_match`` and its alias id.
    """
    folded_pairs = [
        (folded, n in case_sensitive_names)
        for n, folded in ((n, _fold_diacritics(n)[0]) for n in names)
        if folded
    ]

    # ASR-error forms join the alternation as always-case-insensitive
    # alternatives; their fold+casefold values seed asr_folds (same keying as
    # alias_id_by_fold). The collision subtraction below ensures a fold shared
    # with a real name does not claim ASR provenance.
    asr_fold_values: set[str] = set()
    for form in asr_forms or []:
        folded = _fold_diacritics(form)[0]
        if folded:
            folded_pairs.append((folded, False))
            asr_fold_values.add(folded.casefold())

    name_folds = {
        folded.casefold()
        for folded in (_fold_diacritics(n)[0] for n in names)
        if folded
    }
    asr_folds = frozenset(asr_fold_values - name_folds)

    folded_pairs.sort(key=lambda p: len(p[0]), reverse=True)

    any_case_sensitive = any(cs for _, cs in folded_pairs)
    if any_case_sensitive:
        pg_pattern = "|".join(
            re.escape(f) if cs else f"(?i:{re.escape(f)})" for f, cs in folded_pairs
        )
    else:
        pg_pattern = "|".join(re.escape(f) for f, _ in folded_pairs)

    return _EntityPattern(
        entity_id=entity_id,
        canonical_name=canonical_name,
        entity_type=entity_type,
        pg_pattern=pg_pattern,
        alias_names=names,
        alias_id_by_fold=alias_id_by_fold or {},
        asr_folds=asr_folds,
        exclusion_patterns=exclusion_patterns,
        case_sensitive_names=frozenset(case_sensitive_names),
        has_case_sensitive_alias=any_case_sensitive,
    )


def _match_provenance(
    pattern: _EntityPattern, matched_text: str, language: str | None
) -> MatchProvenance:
    """The one home for a match's provenance (Feature 122, research R4).

    A contiguous match is one of the entity's forms whole: it is an ``asr_match`` when
    its fold is a registered ASR form, else a ``rule_match`` with the alias it folds to.
    A stumble is re-derived from its own tokens: the first of the pattern's gap forms
    (:attr:`_EntityPattern.gap_form_seqs`) that spans all of them decides its method,
    alias and kinds, so this agrees with what the matcher emitted.

    Parameters
    ----------
    pattern : _EntityPattern
        The matched entity's pattern.
    matched_text : str
        The matched span as written.
    language : str | None
        The text's language, selecting the filler words (``None`` for titles).

    Returns
    -------
    MatchProvenance
        The detection method, alias id and stumble kinds to store.
    """
    folded = _fold_diacritics(matched_text)[0]
    fold_key = folded.casefold()
    tokens = [token.casefold() for token in _TOKEN_RE.findall(folded)]
    # A stumble has at least two name words and an interruption; a form's own
    # tokens are a contiguous occurrence of that form.
    forms = pattern.gap_form_seqs
    if len(tokens) >= 3 and tuple(tokens) not in {form.tokens for form in forms}:
        fillers = _filler_tokens_for_language(language)
        max_filler_len = max((len(t) for t in fillers), default=1)
        for form in forms:
            spans = _find_gap_spans(tokens, form.tokens, fillers, max_filler_len)
            if spans and spans[0][:2] == (0, len(tokens) - 1):
                return MatchProvenance(
                    (
                        DetectionMethod.ASR_MATCH
                        if form.is_asr
                        else DetectionMethod.RULE_MATCH
                    ),
                    form.alias_id,
                    list(spans[0][2]),
                )
    is_asr = fold_key in pattern.asr_folds
    return MatchProvenance(
        DetectionMethod.ASR_MATCH if is_asr else DetectionMethod.RULE_MATCH,
        # Only a rule match links to an alias (an ASR form is not a name).
        None if is_asr else pattern.alias_id_by_fold.get(fold_key),
        None,
    )


class TextMatch(NamedTuple):
    """One entity name the scan's matching rule finds in a text (#426)."""

    entity_id: uuid.UUID
    match_start: int
    match_end: int
    mention_text: str
    detection_method: DetectionMethod
    alias_id: uuid.UUID | None
    counts: bool
    """Whether the stored row would count toward the entity's totals, by the
    stored-counter rule: one of the entity's names or ASR forms whole, or a stumble
    whose kinds are all admitted (Feature 122)."""
    gap_kinds: list[GapKind] | None = None


class EntityMentionScanService:
    """Service for scanning transcript segments for named entity mentions.

    Uses PostgreSQL ``~*`` (case-insensitive regex) with ``\\m`` / ``\\M``
    word-boundary markers for accurate detection.  Supports incremental
    scanning (skip segments already matched for a given entity) and full
    rescan (delete + re-detect).

    Parameters
    ----------
    session_factory : async_sessionmaker[AsyncSession] | None
        Factory for creating database sessions. Only :meth:`detect_in_text`, which
        runs on the caller's session, works without one.
    """

    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession] | None = None
    ) -> None:
        self._factory = session_factory
        # detect_in_text's loaded patterns, kept for this instance's life: one
        # repair run shares them, and a correction uses a fresh instance, so an
        # alias edit is never served stale patterns by a long-lived process.
        self._detection_patterns: dict[
            tuple[frozenset[uuid.UUID], bool],
            tuple[
                _PatternMatcher,
                list[_EntityPattern],
                set[uuid.UUID],
            ],
        ] = {}
        self._mention_repo = EntityMentionRepository()
        self._asr_error_repo = EntityAsrErrorRepository()
        # Feature 116: producer hook — every durable transcript-mention change marks
        # its (video, language) scope stale so proximity can be recomputed (T010).
        self._proximity_repo = EntityPairProximityRepository()

    @property
    def _session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._factory is None:
            raise RuntimeError(
                "EntityMentionScanService was built without a session factory; "
                "only detect_in_text is available"
            )
        return self._factory

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def detect_in_text(
        self,
        session: AsyncSession,
        *,
        text: str,
        language_code: str | None,
        entity_ids: Sequence[uuid.UUID],
        segment_id: int | None = None,
        arbitrate_with_neighbours: bool = True,
        admit_all: bool = False,
    ) -> list[TextMatch]:
        """Where the scan would find these entities in one segment's text (#426).

        The scan's own matching rule, applied to ``text`` without reading or
        writing mentions: diacritic folding, case-sensitive aliases, registered ASR
        forms, disfluency gaps, exclusion patterns, and longest-match-wins against
        the entities that share a name token with these (as a scoped scan does).
        Matches of those neighbouring entities are not returned.

        Parameters
        ----------
        session : AsyncSession
            The caller's session; nothing is committed.
        text : str
            The segment's effective text.
        language_code : str | None
            The segment's language (selects disfluency fillers).
        entity_ids : Sequence[uuid.UUID]
            The entities to look for. Inactive entities are ignored.
        segment_id : int | None, optional
            Used only in log messages.
        arbitrate_with_neighbours : bool, optional
            ``True`` (default) arbitrates against entities that share a name token,
            as a scan does. ``False`` finds these entities' names even where another
            entity's equally long name overlaps them: for a correction a person
            tagged with this entity, whose choice another name must not override.
        admit_all : bool, optional
            ``True`` finds stumbles of every kind, admitted or not, so a caller can
            classify existing rows (the mention repair, the precision review). Scan
            writers never pass it (Feature 122).

        Returns
        -------
        list[TextMatch]
            The surviving matches, in no particular order.
        """
        if not text or not entity_ids:
            return []
        key = (frozenset(entity_ids), arbitrate_with_neighbours)
        if key not in self._detection_patterns:
            self._detection_patterns[key] = await self._detection_patterns_for(
                session, list(entity_ids), arbitrate_with_neighbours
            )
        matcher, match_patterns, write_scope = self._detection_patterns[key]
        if not matcher.compiled:
            return []
        matches, _lmw, _ep = self._detect_matches(
            text,
            matcher,
            {p.entity_id: p for p in match_patterns},
            SimpleNamespace(id=segment_id, language_code=language_code),
            False,
            write_scope,
            admit_all=admit_all,
        )
        regex_of = {pattern.entity_id: regex for pattern, regex in matcher.compiled}
        result: list[TextMatch] = []
        for entity_id, start, end, matched_text, pattern in matches:
            provenance = _match_provenance(pattern, matched_text, language_code)
            result.append(
                TextMatch(
                    entity_id=entity_id,
                    match_start=start,
                    match_end=end,
                    mention_text=matched_text,
                    detection_method=provenance.detection_method,
                    alias_id=provenance.alias_id,
                    # The entity's own pattern matches a name or ASR form whole; a
                    # stumble counts when its kinds are admitted.
                    counts=(
                        gap_kinds_admitted(provenance.gap_kinds)
                        if provenance.gap_kinds is not None
                        else entity_id in regex_of
                        and regex_of[entity_id].fullmatch(
                            _fold_diacritics(matched_text)[0]
                        )
                        is not None
                    ),
                    gap_kinds=provenance.gap_kinds,
                )
            )
        return result

    async def scan(
        self,
        entity_type: str | None = None,
        video_ids: list[str] | None = None,
        language_code: str | None = None,
        batch_size: int = 500,
        dry_run: bool = False,
        full_rescan: bool = False,
        new_entities_only: bool = False,
        limit: int | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
        entity_ids: list[uuid.UUID] | None = None,
        resume_from: int | None = None,
        should_continue: Callable[[], bool] | None = None,
        checkpoint_callback: Callable[[int], None] | None = None,
    ) -> ScanResult:
        """Scan transcript segments for entity mentions.

        Parameters
        ----------
        entity_type : str | None
            Restrict scanning to entities of this type.
        video_ids : list[str] | None
            Restrict scanning to segments from these videos.
        language_code : str | None
            Restrict scanning to segments in this language.
        batch_size : int
            Number of segments fetched per batch (default 500).
        dry_run : bool
            If ``True``, collect preview data without writing.
        full_rescan : bool
            If ``True``, delete existing ``rule_match`` mentions in scope
            before scanning.
        new_entities_only : bool
            If ``True``, only scan entities that have zero existing mentions.
        limit : int | None
            Cap the number of dry-run preview rows collected.
        progress_callback : Callable[[int, int], None] | None
            Called after each batch with ``(segments_scanned, mentions_found)``.
        entity_ids : list[uuid.UUID] | None
            Restrict scanning to these specific entity IDs.  Applied as an
            AND filter together with ``entity_type`` when both are provided.

        Returns
        -------
        ScanResult
            Aggregate statistics about the scan.
        """
        t0 = time.monotonic()

        logger.info(
            "Scan starting: entity_ids=%s, video_ids=%s, dry_run=%s, "
            "entity_type=%s, full_rescan=%s, new_entities_only=%s",
            entity_ids,
            video_ids,
            dry_run,
            entity_type,
            full_rescan,
            new_entities_only,
        )

        async with self._session_factory() as session:
            # 1. Load entity patterns
            patterns = await self._load_entity_patterns(
                session,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

            if not patterns:
                logger.info("No active entities matched the filter criteria")
                return ScanResult(
                    dry_run=dry_run, duration_seconds=time.monotonic() - t0
                )

            scoped_entity_ids = [p.entity_id for p in patterns]

            # NOTE 020 §2/§5: the WRITE set is scoped_entity_ids, but when the
            # scan is scoped the MATCH set must be WIDER so cross-entity
            # longest-match-wins can arbitrate. Patterns compile
            # word-boundary-anchored, so two names can produce overlapping
            # matches iff they share a whole name token (shared-token, NOT
            # containment — see _shared_token_neighbour_ids). Load those
            # neighbours too, match with the union, then discard survivors
            # whose entity is not in the write scope (per-segment batch path
            # only; _scan_cross_segment keeps the narrow patterns — #279).
            write_scope = set(scoped_entity_ids)
            match_patterns = patterns
            if entity_ids is not None or entity_type is not None or new_entities_only:
                neighbour_ids = await self._shared_token_neighbour_ids(
                    session, patterns
                )
                extra_ids = [nid for nid in neighbour_ids if nid not in write_scope]
                if extra_ids:
                    neighbour_patterns = await self._load_entity_patterns(
                        session,
                        entity_type=None,
                        new_entities_only=False,
                        entity_ids=extra_ids,
                    )
                    match_patterns = patterns + neighbour_patterns
            matcher = _PatternMatcher(match_patterns)

            # 2. (#291) Under --full, the delete of existing transcript mentions
            #    is done PER BATCH (scoped to that batch's segment ids) and
            #    committed together with the batch's re-inserts — see the loop
            #    below — so an interrupt never leaves segments deleted-but-not-
            #    re-detected. No global upfront delete.

            # Few names: let the database find the segments that can hold one. A scan
            # of named videos reads little enough already.
            to_read: _SegmentsToRead | None = None
            anchors = _anchor_words(patterns) if video_ids is None else None
            if (
                anchors is not None
                and len(anchors) <= _MAX_ANCHOR_WORDS
                # A single letter is in nearly every segment.
                and all(len(anchor) > 1 for anchor in anchors)
            ):
                try:
                    to_read = await self._find_segments_to_read(
                        session,
                        patterns=patterns,
                        anchors=anchors,
                        language_code=language_code,
                        after_id=resume_from or 0,
                        stored_for=scoped_entity_ids if full_rescan else [],
                    )
                except DBAPIError:
                    # One long statement, so it can hit the statement timeout. It only
                    # saves time: without it the scan reads everything.
                    logger.warning(
                        "Could not search for the segments to read; reading all of them",
                        exc_info=True,
                    )
                    await session.rollback()

            # 3. Process segments in batches
            result = ScanResult(dry_run=dry_run)
            if dry_run:
                result.dry_run_matches = []

            last_id = resume_from or 0
            fetch_failures_at_cursor = 0
            stopped_early = False
            exhausted = False
            while True:
                try:
                    batch_rows = await self._fetch_segment_batch(
                        session,
                        video_ids=video_ids,
                        language_code=language_code,
                        batch_size=batch_size,
                        after_id=last_id,
                        to_read=to_read,
                    )
                except Exception:
                    # Under OFFSET pagination a failed fetch could be skipped by
                    # advancing the offset. A cursor has no such fixed stride:
                    # the ids to skip are exactly the ones the failed query did
                    # not return. Retrying is the only way forward, so bound it
                    # rather than spin.
                    logger.warning(
                        "Failed to fetch segment batch after id=%d",
                        last_id,
                        exc_info=True,
                    )
                    fetch_failures_at_cursor += 1
                    # Clear any aborted transaction before retrying the fetch.
                    await session.rollback()
                    if fetch_failures_at_cursor >= _MAX_FETCH_RETRIES:
                        result.failed_batches += 1
                        logger.error(
                            "Aborting scan: %d consecutive fetch failures after "
                            "id=%d. Scanned %d segments before stopping.",
                            fetch_failures_at_cursor,
                            last_id,
                            result.segments_scanned,
                        )
                        break
                    continue
                fetch_failures_at_cursor = 0

                if not batch_rows:
                    exhausted = True
                    if to_read is not None:
                        # The database searched the rest.
                        result.segments_scanned = to_read.segments_in_scope
                    break

                result.segments_scanned += len(batch_rows)
                if to_read is not None:
                    to_read.transcripts.update(
                        (row.video_id, row.language_code)
                        for row in batch_rows
                        if row.id > to_read.newest_id
                    )
                recorded: set[tuple[uuid.UUID, str]] = set()

                try:
                    (
                        batch_mentions,
                        batch_skipped,
                        batch_previews,
                        batch_lmw_skips,
                        batch_ep_skips,
                    ) = await self._scan_batch(
                        session,
                        batch_rows=batch_rows,
                        matcher=matcher,
                        full_rescan=full_rescan,
                        dry_run=dry_run,
                        limit=limit,
                        current_preview_count=(
                            len(result.dry_run_matches)
                            if result.dry_run_matches is not None
                            else 0
                        ),
                        # NOTE 020 §2: when the MATCH set was widened to
                        # shared-token neighbours, drop their matches inside the
                        # batch (after longest-match-wins arbitrates) so counters,
                        # dedup, and the preview cap all see only the write scope.
                        write_scope=(
                            write_scope if match_patterns is not patterns else None
                        ),
                        recorded=recorded,
                    )
                except Exception:
                    logger.warning(
                        "Failed to process segment batch after id=%d",
                        last_id,
                        exc_info=True,
                    )
                    result.failed_batches += 1
                    # Clear any aborted transaction from the failed batch so the
                    # next fetch/commit starts clean (prior committed batches are
                    # untouched by this rollback).
                    await session.rollback()
                    # (#291/FR-016) Isolate the bad batch: prior batches are
                    # already committed and are NOT rolled back. Advance past the
                    # poisoned rows and persist that position so a resume skips
                    # them instead of re-hitting the same failure forever.
                    last_id = batch_rows[-1].id
                    result.last_processed_id = last_id
                    if progress_callback:
                        progress_callback(
                            result.segments_scanned, result.mentions_found
                        )
                    if checkpoint_callback and not dry_run:
                        checkpoint_callback(last_id)
                    continue

                result.add_found((m.entity_id, m.video_id) for m in batch_mentions)
                if not dry_run:
                    result.add_found(recorded)

                if not dry_run:
                    # (#291) Per-batch, resumable-unit write: mark scopes, delete the
                    # stored rows --full no longer derives, insert the new ones, then
                    # recount every entity this batch changed, and COMMIT together.
                    # Unchanged rows are not rewritten, and their entities not recounted.
                    stale_ids: list[uuid.UUID] = []
                    batch_touched: set[uuid.UUID] = set()
                    batch_scopes: set[tuple[str, str]] = set()
                    if full_rescan:
                        changes = await self._mention_repo.scan_mention_changes(
                            session,
                            segment_ids=[r.id for r in batch_rows],
                            entity_ids=scoped_entity_ids,
                            spanning=False,
                            mentions=batch_mentions,
                        )
                        result.mentions_skipped += len(batch_mentions) - len(
                            changes.missing
                        )
                        stale_ids, batch_mentions = changes.stale_ids, changes.missing
                        batch_touched.update(changes.stale_entity_ids)
                        batch_scopes.update(changes.stale_scopes)
                    batch_touched.update(m.entity_id for m in batch_mentions)

                    # Feature 116 (T010): mark the (video, language) scopes this batch
                    # changes stale, committed with the batch so invalidation is as
                    # durable as the mention write.
                    # Marked first: lock order P1 (Feature 121 FR-008a).
                    batch_scopes.update(
                        (m.video_id, m.language_code)
                        for m in batch_mentions
                        if m.language_code is not None
                    )
                    for scope_video_id, scope_language in sorted(batch_scopes):
                        await self._proximity_repo.invalidate_proximity_scopes(
                            session,
                            video_id=scope_video_id,
                            language_code=scope_language,
                            reason="scan",
                        )

                    if stale_ids:
                        await self._mention_repo.delete_mentions_by_ids(
                            session, stale_ids
                        )

                    if batch_mentions:
                        inserted = (
                            await self._mention_repo.bulk_create_with_conflict_skip(
                                session, batch_mentions
                            )
                        )
                        result.mentions_found += inserted
                        result.mentions_skipped += len(batch_mentions) - inserted

                    if batch_touched:
                        await self._mention_repo.update_entity_counters(
                            session, list(batch_touched)
                        )
                        await self._mention_repo.update_alias_counters(
                            session, list(batch_touched)
                        )

                    # Commit this batch's work as one durable unit (#291).
                    await session.commit()
                else:
                    result.mentions_found += len(batch_mentions)
                    if result.dry_run_matches is not None and batch_previews:
                        result.dry_run_matches.extend(batch_previews)

                result.mentions_skipped += batch_skipped
                result.skipped_longest_match += batch_lmw_skips
                result.skipped_exclusion_pattern += batch_ep_skips

                last_id = batch_rows[-1].id
                result.last_processed_id = last_id

                if progress_callback:
                    progress_callback(result.segments_scanned, result.mentions_found)
                # Persist the resume position only AFTER the batch commit, so the
                # saved cursor is never ahead of durable data (#291 SEAM-1).
                if checkpoint_callback and not dry_run:
                    checkpoint_callback(last_id)

                # If dry-run and we have reached the limit, stop early
                if (
                    dry_run
                    and limit is not None
                    and result.dry_run_matches is not None
                    and len(result.dry_run_matches) >= limit
                ):
                    # Trim to limit
                    result.dry_run_matches = result.dry_run_matches[:limit]
                    break

                # Cooperative graceful stop (e.g. Ctrl+C via the CLI): the just-
                # committed batch is durable; stop before fetching more (#291).
                if should_continue is not None and not should_continue():
                    stopped_early = True
                    break

            # Feature 081 + 111 US4: per-transcript cross-segment pass. Detects names
            # split across segment boundaries and writes ONE spanning mention per
            # occurrence (segment_id=first, end_segment_id=last). It owns spanning
            # mentions end-to-end (its own per-transcript --full delete/reinsert).
            # FR-005/FR-006: spanning and in-segment matches now arbitrate in ONE
            # longest-match-wins pool, so a surviving spanning match SUPPRESSES any
            # in-segment mention it overlaps (that the per-segment pass wrote in its
            # own pool); non-overlapping in-segment mentions are left untouched. Runs
            # before the final --full recompute below so that covers both changes.
            await self._scan_cross_segment(
                session,
                patterns,
                video_ids=video_ids,
                language_code=language_code,
                scoped_entity_ids=scoped_entity_ids,
                full_rescan=full_rescan,
                dry_run=dry_run,
                limit=limit,
                result=result,
                transcripts=to_read.transcripts if to_read is not None else None,
            )

            # 4/5. (#291) Counter recompute and commit are now per batch (see the
            # loop). Under --full, each batch recomputes counters for the entities
            # it matched OR whose mentions it deleted, so an entity that loses all
            # its mentions is zeroed in the batch that deleted them — no separate
            # end-of-run pass is needed, and counters stay consistent with the
            # mentions committed so far. Record whether the scan reached the end
            # of its scope (vs stopped early by a cooperative interrupt or a
            # fetch-failure abort) so a caller can clear/keep its resume position.
            result.completed = exhausted and not stopped_early

            # Under --full, a COMPLETED run recomputes counters for ALL scoped
            # entities, unless it names videos: per-batch recompute only covers
            # entities a batch matched or whose mentions it deleted, so an entity that
            # lost every mention (or carried a stale count with no rows in any scanned
            # segment) would otherwise keep a wrong count. On an interrupted run this
            # is skipped and the eventual resume-to-completion performs it. (FR-008
            # holds during the run for entities the run actually touched.) A scan of
            # named videos changes only entities its batches already recounted, and
            # recounting the library took longer than scanning them.
            if (
                full_rescan
                and not dry_run
                and result.completed
                and scoped_entity_ids
                and video_ids is None
            ):
                await self._mention_repo.update_entity_counters(
                    session, scoped_entity_ids
                )
                await self._mention_repo.update_alias_counters(
                    session, scoped_entity_ids
                )
                await session.commit()

            result.duration_seconds = time.monotonic() - t0

            logger.info(
                "Scan complete: segments_scanned=%d, mentions_found=%d, "
                "mentions_skipped=%d, unique_entities=%d, unique_videos=%d, "
                "duration=%.2fs, dry_run=%s, failed_batches=%d, "
                "skipped_longest_match=%d, skipped_exclusion_pattern=%d",
                result.segments_scanned,
                result.mentions_found,
                result.mentions_skipped,
                result.unique_entities,
                result.unique_videos,
                result.duration_seconds,
                result.dry_run,
                result.failed_batches,
                result.skipped_longest_match,
                result.skipped_exclusion_pattern,
            )

            return result

    async def _fetch_transcripts_in_scope(
        self,
        session: AsyncSession,
        video_ids: list[str] | None,
        language_code: str | None,
    ) -> list[tuple[str, str]]:
        """List the ``(video_id, language_code)`` transcripts to cross-segment scan."""
        stmt: Select[tuple[str, str]] = select(
            VideoTranscriptDB.video_id, VideoTranscriptDB.language_code
        )
        if video_ids is not None:
            stmt = stmt.where(VideoTranscriptDB.video_id.in_(video_ids))
        if language_code is not None:
            stmt = stmt.where(
                language_code_matches(VideoTranscriptDB.language_code, language_code)
            )
        stmt = stmt.order_by(
            VideoTranscriptDB.video_id.asc(), VideoTranscriptDB.language_code.asc()
        )
        result = await session.execute(stmt)
        return [(r.video_id, r.language_code) for r in result.all()]

    async def _fetch_transcript_segments(
        self, session: AsyncSession, video_id: str, language_code: str
    ) -> list[Any]:
        """Fetch one transcript's segments ordered by ``sequence_number``.

        Returns raw ``text``/``corrected_text``/``has_correction`` so the shared
        ``TranscriptTextIndex`` applies the single effective-text rule; ordered by
        ``sequence_number`` so the assembled text matches playback order.
        """
        stmt: Select[tuple[Any, ...]] = (
            select(
                TranscriptSegmentDB.id,
                TranscriptSegmentDB.text,
                TranscriptSegmentDB.corrected_text,
                TranscriptSegmentDB.has_correction,
                TranscriptSegmentDB.start_time,
            )
            .where(
                TranscriptSegmentDB.video_id == video_id,
                TranscriptSegmentDB.language_code == language_code,
            )
            .order_by(TranscriptSegmentDB.sequence_number.asc())
        )
        result = await session.execute(stmt)
        return list(result.all())

    async def _scan_cross_segment(
        self,
        session: AsyncSession,
        patterns: list[_EntityPattern],
        *,
        video_ids: list[str] | None,
        language_code: str | None,
        scoped_entity_ids: list[uuid.UUID],
        full_rescan: bool,
        dry_run: bool,
        limit: int | None,
        result: ScanResult,
        transcripts: set[tuple[str, str]] | None = None,
    ) -> None:
        """Per-transcript pass detecting names split across segments (081 + 111 US4).

        Assembles each transcript's segments into one string via the shared
        ``TranscriptTextIndex``, runs the same entity patterns over it, and writes
        one spanning mention per boundary-crossing occurrence (anchor at the first
        segment, ``end_segment_id`` at the last). Single-segment survivors are not
        written here (the per-segment pass owns those).

        Feature 111 US4 (FR-005/FR-006): spanning and single-segment matches
        arbitrate in ONE longest-match-wins pool over the concatenated text, so a
        surviving spanning match out-competes every in-segment match it overlaps.
        Because the per-segment pass wrote those overlapping in-segment mentions in
        its own separate pool, this pass deletes exactly the suppressed in-segment
        rows (by their ``(segment_id, entity_id, match_start, match_end)``
        coordinates). A non-overlapping in-segment mention overlaps no spanning span
        and is always kept. Under ``full_rescan`` it also deletes and re-inserts
        spanning mentions per transcript (FR-012 scoping).

        ``transcripts``, when given, are the only ones that can hold a match; the
        others are not read.
        """
        matcher = _PatternMatcher(patterns)
        if not matcher.compiled:
            return
        pattern_by_entity = {p.entity_id: p for p in patterns}

        # Only entities sharing a token with the transcript are searched for
        # (:class:`_PatternMatcher`).
        #
        # LOAD-BEARING INVARIANT: ``TranscriptTextIndex.SEGMENT_SEPARATOR`` is a
        # single space. A name split at a token boundary across segments
        # ("Alfa" | "Bravo") joins to "alfa bravo" with both tokens whole,
        # so the present-token test keeps the entity. A name split MID-token
        # ("Fox" | "trot") joins to "fox trot", which the \b regex cannot match
        # anyway, so pruning it loses nothing. If SEGMENT_SEPARATOR is ever
        # changed to join WITHOUT a space (to catch mid-token breaks), a real
        # match could have an absent token and this pre-filter would wrongly
        # prune it — this code MUST be revisited if that constant changes.
        if SEGMENT_SEPARATOR != " ":  # pragma: no cover - guards the invariant
            raise RuntimeError(
                "cross-segment token pre-filter assumes a single-space segment "
                "separator; revisit it before changing SEGMENT_SEPARATOR"
            )
        for video_id, lang in await self._fetch_transcripts_in_scope(
            session, video_ids, language_code
        ):
            if transcripts is not None and (video_id, lang) not in transcripts:
                continue
            segs = await self._fetch_transcript_segments(session, video_id, lang)
            if len(segs) < 2:
                continue  # no boundary to span
            index = TranscriptTextIndex.from_segments(
                [
                    SegmentInput(
                        segment_id=s.id,
                        text=s.text,
                        corrected_text=s.corrected_text,
                        has_correction=s.has_correction,
                    )
                    for s in segs
                ]
            )
            folded_text, offset_map = _fold_diacritics(index.text)
            candidates = matcher.candidates(folded_text)
            raw_matches: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
            for pattern, py_regex in candidates:
                for match in py_regex.finditer(folded_text):
                    f_start, f_end = match.start(), match.end()
                    if f_end <= f_start:
                        continue
                    raw_start = offset_map[f_start]
                    raw_end = offset_map[f_end - 1] + 1
                    raw_matches.append(
                        (
                            pattern.entity_id,
                            raw_start,
                            raw_end,
                            index.text[raw_start:raw_end],
                            pattern,
                        )
                    )
            # Feature 111 US3 (FR-010): additively add disfluency-gap matches,
            # scoped to the same per-transcript candidate entities as the regex.
            gap_matches, shadows = self._collect_gap_matches(
                folded_text,
                offset_map,
                index.text,
                [p for p, _ in candidates],
                lang,
            )
            raw_matches.extend(gap_matches)
            if not raw_matches:
                # A transcript that matches NOTHING skips the per-transcript --full
                # delete below. A spanning mention only disappears here if its
                # transcript now matches no entity at all (rare); such a stale span
                # is cleared by the next rescan where the transcript matches. Running
                # a delete+recount on every empty transcript would not be worth the
                # per-transcript cost. (The common disappear case — the transcript
                # still matches something — IS handled, via delete_affected below.)
                continue

            log_row = SimpleNamespace(
                id=segs[0].id,
                video_id=video_id,
                language_code=lang,
                start_time=segs[0].start_time,
            )
            winning_shadows: list[tuple[uuid.UUID, int, int]] = []
            surviving, lmw_skips = self._apply_longest_match_wins(
                raw_matches, log_row, dry_run, shadows, winning_shadows
            )
            result.skipped_longest_match += lmw_skips
            final_matches, ep_skips = self._apply_exclusion_patterns(
                surviving, index.text, pattern_by_entity, log_row, dry_run
            )
            result.skipped_exclusion_pattern += ep_skips

            # #426: a boundary-crossing occurrence already recorded by a correction
            # (or any other non-scan method) is not recorded again. The insert's
            # conflict-skip keys on the start character, so it cannot tell.
            recorded: dict[uuid.UUID, list[tuple[int, int]]] = {}
            spanning_found = any(
                index.resolve_span(m_start, m_end).end_segment_id is not None
                for m_start, m_end in (
                    *((m[1], m[2]) for m in final_matches),
                    *((shadow[1], shadow[2]) for shadow in winning_shadows),
                )
            )
            spans_in_transcript = (
                await self._mention_repo.transcript_mention_spans(
                    session, transcript=(video_id, lang)
                )
                if spanning_found
                else []
            )
            # Stored single-segment scan rows, for the same-entity suppression below.
            stored_in_segment = [
                span
                for span in spans_in_transcript
                if span.detection_method in SCAN_DETECTION_METHODS
                and span.end_segment_id is None
            ]
            for span in spans_in_transcript:
                if span.detection_method in SCAN_DETECTION_METHODS:
                    continue
                # Only a mention that still reads as its text occupies its position.
                if not index.mention_reads(
                    segment_id=span.segment_id,
                    end_segment_id=span.end_segment_id,
                    match_start=span.match_start,
                    match_end=span.match_end,
                    mention_text=span.mention_text,
                ):
                    continue
                located = index.locate(
                    segment_id=span.segment_id,
                    end_segment_id=span.end_segment_id,
                    match_start=span.match_start,
                    match_end=span.match_end,
                )
                if located is not None:
                    recorded.setdefault(span.entity_id, []).append(located)
            if recorded:
                kept: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
                for candidate in final_matches:
                    entity_id, m_start, m_end = candidate[0], candidate[1], candidate[2]
                    if index.resolve_span(
                        m_start, m_end
                    ).end_segment_id is not None and any(
                        start < m_end and m_start < end
                        for start, end in recorded.get(entity_id, [])
                    ):
                        result.mentions_skipped += 1
                        if full_rescan and not dry_run:
                            result.add_found([(entity_id, video_id)])
                        continue
                    kept.append(candidate)
                final_matches = kept

            # Feature 111 US4 (FR-005/FR-006): single longest-match-wins pool per
            # transcript. ``_apply_longest_match_wins`` above arbitrated spanning
            # and single-segment matches TOGETHER over the concatenated text, so a
            # surviving spanning match has already out-competed every in-segment
            # match it overlaps. The per-segment pass wrote those overlapping
            # in-segment mentions in its OWN pool (it never saw the spanning span),
            # so they must now be deleted — but ONLY the ones that overlap a
            # surviving spanning match. A non-overlapping in-segment match (e.g. a
            # far, same-name occurrence) overlaps no spanning span and is kept.
            # A spanning stumble of a non-admitted kind (Feature 122) is not written,
            # but it still wins its place as before: it hides another entity's name
            # inside it, never its own entity's clean name (C2). Owner None: a match.
            spanning_spans: list[tuple[int, int, uuid.UUID | None]] = [
                (m_start, m_end, None)
                for _eid, m_start, m_end, _txt, _pat in final_matches
                if index.resolve_span(m_start, m_end).end_segment_id is not None
            ] + [
                (m_start, m_end, owner)
                for owner, m_start, m_end in winning_shadows
                if index.resolve_span(m_start, m_end).end_segment_id is not None
            ]
            suppression_targets: list[tuple[int, uuid.UUID, int, int]] = []
            if spanning_spans:
                for entity_id, m_start, m_end, _txt, _pat in raw_matches:
                    anchor = index.resolve_span(m_start, m_end)
                    if anchor.end_segment_id is not None:
                        continue  # a spanning match is not a per-segment-pass row
                    if any(
                        s_start < m_end and s_end > m_start and owner != entity_id
                        for s_start, s_end, owner in spanning_spans
                    ):
                        suppression_targets.append(
                            (
                                anchor.segment_id,
                                entity_id,
                                anchor.match_start,
                                anchor.match_end,
                            )
                        )
                # #426: one entity's regex finds its longest form in the joined text
                # and consumes the shorter one inside it, so an alias the per-segment
                # pass recorded within a split name ("Quux" in "Zeta | Quux") never
                # appears in raw_matches. Suppress the stored row by position.
                spanning_by_entity: dict[uuid.UUID, list[tuple[int, int]]] = {}
                for eid, m_start, m_end, _txt, _pat in final_matches:
                    if index.resolve_span(m_start, m_end).end_segment_id is not None:
                        spanning_by_entity.setdefault(eid, []).append((m_start, m_end))
                for span in stored_in_segment:
                    located = index.locate(
                        segment_id=span.segment_id,
                        end_segment_id=None,
                        match_start=span.match_start,
                        match_end=span.match_end,
                    )
                    if located is not None and any(
                        s_start < located[1] and located[0] < s_end
                        for s_start, s_end in spanning_by_entity.get(span.entity_id, [])
                    ):
                        target = (
                            span.segment_id,
                            span.entity_id,
                            span.match_start,
                            span.match_end,
                        )
                        if target not in suppression_targets:
                            suppression_targets.append(target)

                # Only rows that exist: a scan that finds them already gone changes
                # nothing, so it must not mark the transcript or recount anyone.
                stored_positions = {
                    (s.segment_id, s.entity_id, s.match_start, s.match_end)
                    for s in stored_in_segment
                }
                suppression_targets = [
                    t for t in suppression_targets if t in stored_positions
                ]

            mentions: list[EntityMentionCreate] = []
            for entity_id, m_start, m_end, matched_text, pat in final_matches:
                anchor = index.resolve_span(m_start, m_end)
                if anchor.end_segment_id is None:
                    continue  # single-segment; owned by the per-segment pass
                # A boundary-crossing ASR-error form keeps its asr_match provenance
                # (spanning asr_match is a valid transcript writer — see
                # SPANNING_DETECTION_METHODS), so recovered spanning mentions stay
                # revertible/auditable (FR-014/SC-009) instead of masquerading as
                # rule_match. The cross-segment --full delete covers asr_match too,
                # so the re-insert is idempotent.
                provenance = _match_provenance(pat, matched_text, lang)
                mentions.append(
                    EntityMentionCreate(
                        entity_id=entity_id,
                        segment_id=anchor.segment_id,
                        end_segment_id=anchor.end_segment_id,
                        video_id=video_id,
                        language_code=lang,
                        mention_text=matched_text,
                        detection_method=provenance.detection_method,
                        confidence=1.0,
                        match_start=anchor.match_start,
                        match_end=anchor.match_end,
                        mention_context=self._extract_context_snippet(
                            index.text, m_start, m_end
                        ),
                        alias_id=provenance.alias_id,
                        gap_kinds=provenance.gap_kinds,
                    )
                )
                if dry_run and result.dry_run_matches is not None:
                    if limit is None or len(result.dry_run_matches) < limit:
                        result.dry_run_matches.append(
                            {
                                "video_id": video_id,
                                "segment_id": anchor.segment_id,
                                "start_time": segs[0].start_time,
                                "entity_name": pat.canonical_name,
                                "entity_type": pat.entity_type,
                                "matched_text": matched_text,
                                "match_start": anchor.match_start,
                                "match_end": anchor.match_end,
                                "context": self._extract_context_snippet(
                                    index.text, m_start, m_end
                                ),
                            }
                        )

            if dry_run or full_rescan:
                result.add_found((m.entity_id, m.video_id) for m in mentions)
            if dry_run:
                result.mentions_found += len(mentions)
                continue
            stale_ids: list[uuid.UUID] = []
            touched: set[uuid.UUID] = set()
            derived = len(mentions)
            if full_rescan:
                changes = await self._mention_repo.scan_mention_changes(
                    session,
                    segment_ids=[s.id for s in segs],
                    entity_ids=scoped_entity_ids,
                    spanning=True,
                    mentions=mentions,
                )
                stale_ids, mentions = changes.stale_ids, changes.missing
                # An entity whose span disappeared is recounted even if nothing new was
                # detected for it (SC-007 convergence invariant).
                touched.update(changes.stale_entity_ids)
            else:
                # The insert would skip these on their start; dropping them here keeps
                # an unchanged transcript from being marked and recounted.
                starts = {
                    (s.entity_id, s.segment_id, s.match_start)
                    for s in spans_in_transcript
                }
                mentions = [
                    m
                    for m in mentions
                    if (m.entity_id, m.segment_id, m.match_start) not in starts
                    or (m.segment_id, m.entity_id, m.match_start)
                    in {t[:3] for t in suppression_targets}
                ]
                result.add_found((m.entity_id, m.video_id) for m in mentions)
            result.mentions_skipped += derived - len(mentions)
            if not mentions and not stale_ids and not suppression_targets:
                continue
            touched.update(m.entity_id for m in mentions)

            # Feature 116 (T010): a spanning-mention add/remove changes proximity too,
            # so mark this transcript's (video, language) stale when it mutates.
            # Marked first: lock order P1 (Feature 121 FR-008a).
            await self._proximity_repo.invalidate_proximity_scopes(
                session, video_id=video_id, language_code=lang, reason="scan"
            )
            if stale_ids:
                await self._mention_repo.delete_mentions_by_ids(session, stale_ids)
            if suppression_targets:
                # Single-pool compete (FR-005/FR-006): remove the in-segment
                # mentions the surviving spanning match out-competed. Their
                # entities' counters must be recomputed even when nothing new was
                # detected for them, so add them to ``touched``.
                await self._mention_repo.delete_in_segment_mentions_at(
                    session, targets=suppression_targets
                )
                touched.update(eid for _seg, eid, _s, _e in suppression_targets)
            if mentions:
                inserted = await self._mention_repo.bulk_create_with_conflict_skip(
                    session, mentions
                )
                result.mentions_found += inserted
                result.mentions_skipped += len(mentions) - inserted
            if touched:
                await self._mention_repo.update_entity_counters(session, list(touched))
                await self._mention_repo.update_alias_counters(session, list(touched))
            await session.commit()

    async def audit_unregistered_mentions(
        self,
    ) -> list[tuple[str, uuid.UUID, str, int]]:
        """Find user-correction mentions whose text is not registered as an alias.

        Queries all ``entity_mentions`` rows where
        ``detection_method = 'user_correction'`` for active entities, then
        LEFT JOINs against ``entity_aliases`` to find mention texts that do
        **not** match any alias (case-insensitive) and also differ from the
        entity's canonical name.

        Returns
        -------
        list[tuple[str, uuid.UUID, str, int]]
            List of ``(canonical_name, entity_id, mention_text, segment_count)``
            tuples, ordered by canonical name ascending then segment count
            descending.
        """
        async with self._session_factory() as session:
            stmt = (
                select(
                    EntityMentionDB.entity_id,
                    NamedEntityDB.canonical_name,
                    EntityMentionDB.mention_text,
                    func.count().label("segment_count"),
                )
                .join(
                    NamedEntityDB,
                    EntityMentionDB.entity_id == NamedEntityDB.id,
                )
                .outerjoin(
                    EntityAliasDB,
                    (EntityMentionDB.entity_id == EntityAliasDB.entity_id)
                    & (
                        func.lower(EntityMentionDB.mention_text)
                        == func.lower(EntityAliasDB.alias_name)
                    ),
                )
                .where(
                    EntityMentionDB.detection_method
                    == DetectionMethod.USER_CORRECTION.value,
                    NamedEntityDB.status == "active",
                    func.lower(EntityMentionDB.mention_text)
                    != func.lower(NamedEntityDB.canonical_name),
                    EntityAliasDB.id.is_(None),
                )
                .group_by(
                    EntityMentionDB.entity_id,
                    NamedEntityDB.canonical_name,
                    EntityMentionDB.mention_text,
                )
                .order_by(
                    NamedEntityDB.canonical_name.asc(),
                    text("segment_count DESC"),
                )
            )

            result = await session.execute(stmt)
            rows = result.all()

            return [
                (row.canonical_name, row.entity_id, row.mention_text, row.segment_count)
                for row in rows
            ]

    async def scan_metadata(
        self,
        sources: list[str],
        entity_type: str | None = None,
        video_ids: list[str] | None = None,
        language_code: str | None = None,
        batch_size: int = 500,
        dry_run: bool = False,
        full_rescan: bool = False,
        new_entities_only: bool = False,
        entity_ids: list[uuid.UUID] | None = None,
        limit: int | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
        resume_from_video_id: str | None = None,
        should_continue: Callable[[], bool] | None = None,
        checkpoint_callback: Callable[[str], None] | None = None,
    ) -> ScanResult:
        """Scan video titles and/or descriptions for entity mentions.

        Unlike :meth:`scan` which iterates over transcript segments, this
        method iterates over the ``videos`` table and matches entity
        patterns against the ``title`` and/or ``description`` columns.

        Parameters
        ----------
        sources : list[str]
            Which metadata fields to scan. Valid values: ``"title"``,
            ``"description"``.
        entity_type : str | None
            Restrict scanning to entities of this type.
        video_ids : list[str] | None
            Restrict scanning to these videos.
        language_code : str | None
            Unused for metadata scanning but accepted for interface
            consistency with :meth:`scan`.
        batch_size : int
            Number of video rows fetched per batch (default 500).
        dry_run : bool
            If ``True``, collect preview data without writing.
        full_rescan : bool
            If ``True``, delete existing mentions of the specified source
            types before re-scanning (per FR-010).
        entity_ids : list[uuid.UUID] | None
            Restrict scanning to these specific entity IDs.
        limit : int | None
            In dry-run mode, stop scanning once this many preview matches have
            been collected (mirrors :meth:`scan`). Ignored in live mode.
        progress_callback : Callable[[int, int], None] | None
            Called after each batch with ``(items_scanned, mentions_found)``.

        Returns
        -------
        ScanResult
            Aggregate statistics about the scan.
        """
        t0 = time.monotonic()

        logger.info(
            "Metadata scan starting: sources=%s, entity_ids=%s, video_ids=%s, "
            "dry_run=%s, entity_type=%s, full_rescan=%s",
            sources,
            entity_ids,
            video_ids,
            dry_run,
            entity_type,
            full_rescan,
        )

        async with self._session_factory() as session:
            # 1. Load entity patterns
            patterns = await self._load_entity_patterns(
                session,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

            if not patterns:
                logger.info("No active entities matched the filter criteria")
                return ScanResult(
                    dry_run=dry_run, duration_seconds=time.monotonic() - t0
                )

            scoped_entity_ids = [p.entity_id for p in patterns]

            # NOTE 020 §2/§5: the same write-set=match-set collapse scan() had.
            # The WRITE set stays scoped_entity_ids, but when the scan is scoped
            # the MATCH set must be WIDER so cross-entity longest-match-wins can
            # arbitrate. Patterns compile word-boundary-anchored, so two names
            # can produce overlapping matches iff they share a whole name token
            # (shared-token, NOT containment — see _shared_token_neighbour_ids).
            # Load those neighbours too, match with the union, then discard
            # survivors whose entity is not in the write scope (inside
            # _match_text_for_video, after longest-match-wins + exclusion).
            write_scope = set(scoped_entity_ids)
            match_patterns = patterns
            if entity_ids is not None or entity_type is not None or new_entities_only:
                neighbour_ids = await self._shared_token_neighbour_ids(
                    session, patterns
                )
                extra_ids = [nid for nid in neighbour_ids if nid not in write_scope]
                if extra_ids:
                    neighbour_patterns = await self._load_entity_patterns(
                        session,
                        entity_type=None,
                        new_entities_only=False,
                        entity_ids=extra_ids,
                    )
                    match_patterns = patterns + neighbour_patterns

            # 2. (#291) Under --full, the delete of existing metadata mentions is
            #    done PER BATCH (scoped to that batch's video ids) and committed
            #    together with the batch's re-inserts — see the loop below.

            # 3. Pre-compile Python regexes (over the possibly-widened MATCH set)
            matcher = _PatternMatcher(match_patterns)

            pattern_by_entity: dict[uuid.UUID, _EntityPattern] = {
                p.entity_id: p for p in match_patterns
            }

            # NOTE 020 §2: when the MATCH set was widened to shared-token
            # neighbours, drop their matches after longest-match-wins arbitrates
            # (inside _match_text_for_video) so counters, dedup, and the preview
            # cap all see only the write scope. ``None`` for an unscoped scan.
            batch_write_scope = write_scope if match_patterns is not patterns else None

            # 4. Process videos in batches
            result = ScanResult(dry_run=dry_run)
            if dry_run:
                result.dry_run_matches = []

            last_video_id = resume_from_video_id or ""
            fetch_failures_at_cursor = 0
            stopped_early = False
            exhausted = False
            while True:
                try:
                    batch_rows = await self._fetch_video_batch(
                        session,
                        video_ids=video_ids,
                        batch_size=batch_size,
                        after_video_id=last_video_id,
                    )
                except Exception:
                    logger.warning(
                        "Failed to fetch video batch after video_id=%r",
                        last_video_id,
                        exc_info=True,
                    )
                    fetch_failures_at_cursor += 1
                    await session.rollback()
                    if fetch_failures_at_cursor >= _MAX_FETCH_RETRIES:
                        result.failed_batches += 1
                        logger.error(
                            "Aborting metadata scan: %d consecutive fetch "
                            "failures after video_id=%r. Scanned %d videos "
                            "before stopping.",
                            fetch_failures_at_cursor,
                            last_video_id,
                            result.segments_scanned,
                        )
                        break
                    continue
                fetch_failures_at_cursor = 0

                if not batch_rows:
                    exhausted = True
                    break

                result.segments_scanned += len(batch_rows)

                try:
                    batch_mentions, batch_previews = self._scan_metadata_batch(
                        batch_rows=batch_rows,
                        matcher=matcher,
                        pattern_by_entity=pattern_by_entity,
                        sources=sources,
                        dry_run=dry_run,
                        write_scope=batch_write_scope,
                    )
                except Exception:
                    logger.warning(
                        "Failed to process video batch after video_id=%r",
                        last_video_id,
                        exc_info=True,
                    )
                    result.failed_batches += 1
                    await session.rollback()
                    last_video_id = batch_rows[-1].video_id
                    result.last_processed_video_id = last_video_id
                    if progress_callback:
                        progress_callback(
                            result.segments_scanned, result.mentions_found
                        )
                    if checkpoint_callback and not dry_run:
                        checkpoint_callback(last_video_id)
                    continue

                result.add_found((m.entity_id, m.video_id) for m in batch_mentions)

                if not dry_run:
                    # (#291) Per-batch, resumable-unit write mirroring scan():
                    # delete this batch's videos' metadata mentions (per source)
                    # and re-insert, recompute counters for matched-or-deleted
                    # entities, and COMMIT together.
                    batch_video_ids = [r.video_id for r in batch_rows]
                    batch_touched: set[uuid.UUID] = {
                        m.entity_id for m in batch_mentions
                    }
                    if full_rescan:
                        delete_affected = await self._mention_repo.entities_with_metadata_mentions_in_videos(
                            session,
                            video_ids=batch_video_ids,
                            sources=sources,
                            entity_ids=scoped_entity_ids,
                        )
                        batch_touched.update(delete_affected)
                        # Delete every scan-owned method (rule_match + asr_match),
                        # matching the write and counter sets so a recovered
                        # metadata mention is refreshed on --full rather than left
                        # stale (SCAN_DETECTION_METHODS).
                        for source in sources:
                            for method in SCAN_DETECTION_METHODS:
                                await self._mention_repo.delete_by_scope(
                                    session,
                                    entity_ids=scoped_entity_ids,
                                    video_ids=batch_video_ids,
                                    detection_method=method.value,
                                    mention_source=source,
                                )

                    if batch_mentions:
                        inserted = (
                            await self._mention_repo.bulk_create_with_conflict_skip(
                                session, batch_mentions
                            )
                        )
                        result.mentions_found += inserted
                        result.mentions_skipped += len(batch_mentions) - inserted

                    if batch_touched:
                        await self._mention_repo.update_entity_counters(
                            session, list(batch_touched)
                        )
                        await self._mention_repo.update_alias_counters(
                            session, list(batch_touched)
                        )

                    await session.commit()
                else:
                    result.mentions_found += len(batch_mentions)
                    if result.dry_run_matches is not None and batch_previews:
                        result.dry_run_matches.extend(batch_previews)

                last_video_id = batch_rows[-1].video_id
                result.last_processed_video_id = last_video_id

                if progress_callback:
                    progress_callback(result.segments_scanned, result.mentions_found)
                if checkpoint_callback and not dry_run:
                    checkpoint_callback(last_video_id)

                # If dry-run and we have reached the limit, stop early
                if (
                    dry_run
                    and limit is not None
                    and result.dry_run_matches is not None
                    and len(result.dry_run_matches) >= limit
                ):
                    # Trim to limit
                    result.dry_run_matches = result.dry_run_matches[:limit]
                    break

                if should_continue is not None and not should_continue():
                    stopped_early = True
                    break

            result.completed = exhausted and not stopped_early

            # Under --full, a COMPLETED metadata run recomputes counters for ALL
            # scoped entities unless it names videos (same rationale as scan()): zero
            # entities that lost every mention or carried a stale count.
            if (
                full_rescan
                and not dry_run
                and result.completed
                and scoped_entity_ids
                and video_ids is None
            ):
                await self._mention_repo.update_entity_counters(
                    session, scoped_entity_ids
                )
                await self._mention_repo.update_alias_counters(
                    session, scoped_entity_ids
                )
                await session.commit()

            result.duration_seconds = time.monotonic() - t0

            logger.info(
                "Metadata scan complete: items_scanned=%d, mentions_found=%d, "
                "mentions_skipped=%d, unique_entities=%d, unique_videos=%d, "
                "duration=%.2fs, dry_run=%s, failed_batches=%d",
                result.segments_scanned,
                result.mentions_found,
                result.mentions_skipped,
                result.unique_entities,
                result.unique_videos,
                result.duration_seconds,
                result.dry_run,
                result.failed_batches,
            )

            return result

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _fetch_video_batch(
        self,
        session: AsyncSession,
        video_ids: list[str] | None,
        batch_size: int,
        after_video_id: str,
    ) -> list[Any]:
        """Fetch a batch of video rows for metadata scanning.

        Keyset-paginated on ``video_id`` for the same reason as
        :meth:`_fetch_segment_batch` — see that method for the measurements.
        The videos table is far smaller than transcript_segments, so the win
        here is small today; it is fixed alongside because it is the identical
        defect and grows the same way.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str] | None
            Optional video ID filter.
        batch_size : int
            Maximum videos per batch.
        after_video_id : str
            Exclusive lower bound on video_id; pass ``""`` to start. Ordering
            and seeking use the same collation, so the comparison agrees with
            the ORDER BY and no row is visited twice or skipped.

        Returns
        -------
        list[Any]
            List of Row objects with video_id, title, description, channel_id.
        """
        stmt: Select[tuple[Any, ...]] = select(
            VideoDB.video_id,
            VideoDB.title,
            VideoDB.description,
            VideoDB.channel_id,
        )

        if video_ids is not None:
            stmt = stmt.where(VideoDB.video_id.in_(video_ids))

        stmt = stmt.where(VideoDB.video_id > after_video_id)
        stmt = stmt.order_by(VideoDB.video_id.asc())
        stmt = stmt.limit(batch_size)

        result = await session.execute(stmt)
        return list(result.all())

    def _scan_metadata_batch(
        self,
        batch_rows: list[Any],
        matcher: _PatternMatcher,
        pattern_by_entity: dict[uuid.UUID, _EntityPattern],
        sources: list[str],
        dry_run: bool,
        write_scope: set[uuid.UUID] | None = None,
    ) -> tuple[list[EntityMentionCreate], list[dict[str, Any]]]:
        """Scan a batch of video rows against entity patterns for title/description.

        Parameters
        ----------
        batch_rows : list[Any]
            Video rows from ``_fetch_video_batch``.
        matcher : _PatternMatcher
            The compiled entity patterns.
        pattern_by_entity : dict[uuid.UUID, _EntityPattern]
            Lookup from entity_id to pattern (for exclusion patterns).
        sources : list[str]
            Which metadata fields to scan (``"title"``, ``"description"``).
        dry_run : bool
            Whether this is a dry-run.
        write_scope : set[uuid.UUID] | None
            NOTE 020 §2. When the caller widened ``matcher`` to
            shared-token neighbours so cross-entity longest-match-wins could
            arbitrate, this is the set of entity ids the scan actually WRITES
            for; neighbour matches are dropped after arbitration/exclusion.
            ``None`` (an unscoped scan) matches and writes every pattern.

        Returns
        -------
        tuple[list[EntityMentionCreate], list[dict[str, Any]]]
            (new_mentions, preview_data)
        """
        new_mentions: list[EntityMentionCreate] = []
        preview_data: list[dict[str, Any]] = []

        for row in batch_rows:
            if "title" in sources and row.title:
                title_mentions, title_previews = self._match_text_for_video(
                    video_id=row.video_id,
                    text=row.title,
                    mention_source=MentionSource.TITLE,
                    matcher=matcher,
                    pattern_by_entity=pattern_by_entity,
                    dry_run=dry_run,
                    write_scope=write_scope,
                )
                new_mentions.extend(title_mentions)
                preview_data.extend(title_previews)

            if "description" in sources and row.description:
                desc_mentions, desc_previews = self._match_text_for_video(
                    video_id=row.video_id,
                    text=row.description,
                    mention_source=MentionSource.DESCRIPTION,
                    matcher=matcher,
                    pattern_by_entity=pattern_by_entity,
                    dry_run=dry_run,
                    write_scope=write_scope,
                )
                new_mentions.extend(desc_mentions)
                preview_data.extend(desc_previews)

        return new_mentions, preview_data

    def _match_text_for_video(
        self,
        video_id: str,
        text: str,
        mention_source: MentionSource,
        matcher: _PatternMatcher,
        pattern_by_entity: dict[uuid.UUID, _EntityPattern],
        dry_run: bool,
        write_scope: set[uuid.UUID] | None = None,
    ) -> tuple[list[EntityMentionCreate], list[dict[str, Any]]]:
        """Match entity patterns against a text field for a single video.

        Applies longest-match-wins and exclusion pattern filtering, then
        creates mention rows.  For title mentions, only the first match
        per entity is kept (deduplication by entity_id).

        Parameters
        ----------
        video_id : str
            YouTube video ID.
        text : str
            The text to scan (title or description).
        mention_source : MentionSource
            Source type for the created mentions.
        matcher : _PatternMatcher
            The compiled entity patterns.
        pattern_by_entity : dict[uuid.UUID, _EntityPattern]
            Lookup from entity_id to pattern (for exclusion patterns).
        dry_run : bool
            Whether this is a dry-run.
        write_scope : set[uuid.UUID] | None
            NOTE 020 §2. When ``matcher`` was widened to shared-token
            neighbours purely so longest-match-wins could arbitrate, this is
            the set of entity ids the scan actually WRITES for. Neighbour
            matches are dropped AFTER arbitration/exclusion but BEFORE dedup,
            mention building, and the preview — so they neither reach a mention
            row nor consume a dry-run preview slot. ``None`` writes every match.

        Returns
        -------
        tuple[list[EntityMentionCreate], list[dict[str, Any]]]
            (new_mentions, preview_data)
        """
        mentions: list[EntityMentionCreate] = []
        previews: list[dict[str, Any]] = []

        # Step 1: Collect all matches.  Matching runs against the diacritic-
        # folded text and each folded match is mapped back to RAW offsets so the
        # stored mention_text keeps its accents and offsets point into ``text``.
        folded_text, offset_map = _fold_diacritics(text)
        candidates = matcher.candidates(folded_text)
        raw_matches: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
        for pattern, py_regex in candidates:
            for match in py_regex.finditer(folded_text):
                f_start, f_end = match.start(), match.end()
                if f_end <= f_start:
                    continue
                raw_start = offset_map[f_start]
                raw_end = offset_map[f_end - 1] + 1
                raw_matches.append(
                    (
                        pattern.entity_id,
                        raw_start,
                        raw_end,
                        text[raw_start:raw_end],
                        pattern,
                    )
                )

        # Feature 111 US3 (FR-010): additively add disfluency-gap matches the
        # contiguous regex missed. Title/description carry no language, so only
        # the language-independent false-start / repeat tolerances apply here.
        gap_matches, shadows = self._collect_gap_matches(
            folded_text,
            offset_map,
            text,
            [p for p, _ in candidates],
            None,
        )
        raw_matches.extend(gap_matches)

        if not raw_matches:
            return mentions, previews

        # Step 2: Longest-match-wins disambiguation
        # Create a minimal row-like object for logging
        _row = type("_Row", (), {"id": video_id})()
        surviving_matches, _ = self._apply_longest_match_wins(
            raw_matches, _row, dry_run, shadows
        )

        # Step 3: Exclusion pattern filtering
        final_matches, _ = self._apply_exclusion_patterns(
            surviving_matches, text, pattern_by_entity, _row, dry_run
        )

        # NOTE 020 §2: the MATCH set may include shared-token neighbours loaded
        # only so longest-match-wins could arbitrate against them. Their matches
        # survived arbitration above but are OUT of the write scope — drop them
        # here, before dedup/mention/preview build, so they never reach a row or
        # consume the dry-run preview cap. A neighbour that WON arbitration
        # simply produces no row for this (scoped) scan, the correct outcome.
        if write_scope is not None:
            final_matches = [m for m in final_matches if m[0] in write_scope]

        if not final_matches:
            return mentions, previews

        # Step 4: Deduplicate — for title, one mention per entity per video
        seen_entities: set[uuid.UUID] = set()
        for entity_id, m_start, m_end, matched_text, pat in final_matches:
            if mention_source == MentionSource.TITLE:
                if entity_id in seen_entities:
                    continue
                seen_entities.add(entity_id)

            # Context is the evidence a reviewer judges a match by, so every
            # source stores it — not only description. `text` is the raw
            # (unfolded) source and m_start/m_end are already mapped back to
            # raw offsets above, so the snippet reads as it was written.
            context = self._extract_context_snippet(text, m_start, m_end)

            provenance = _match_provenance(pat, matched_text, None)
            mention = EntityMentionCreate(
                entity_id=entity_id,
                segment_id=None,
                video_id=video_id,
                language_code=None,
                mention_text=matched_text,
                detection_method=provenance.detection_method,
                confidence=1.0,
                match_start=m_start,
                match_end=m_end,
                mention_source=mention_source,
                mention_context=context,
                alias_id=provenance.alias_id,
                gap_kinds=provenance.gap_kinds,
            )
            mentions.append(mention)

            if dry_run:
                preview_context = context or (text[:120] if len(text) > 120 else text)
                previews.append(
                    {
                        "video_id": video_id,
                        "segment_id": None,
                        "start_time": None,
                        "entity_name": pat.canonical_name,
                        "entity_type": pat.entity_type,
                        "matched_text": matched_text,
                        "match_start": m_start,
                        "match_end": m_end,
                        "context": preview_context,
                        "source": mention_source.value,
                    }
                )

        return mentions, previews

    @staticmethod
    def _extract_context_snippet(
        text: str, match_start: int, match_end: int, window: int = 75
    ) -> str:
        """Extract a context snippet around a match position.

        Returns approximately ``window`` characters before and after the
        match, with ellipsis (``...``) added if the snippet is truncated
        at either end.

        Parameters
        ----------
        text : str
            The full text containing the match.
        match_start : int
            Start position of the match.
        match_end : int
            End position of the match.
        window : int
            Number of characters of context before and after the match
            (default 75).

        Returns
        -------
        str
            The context snippet with optional leading/trailing ellipsis.
        """
        snippet_start = max(0, match_start - window)
        snippet_end = min(len(text), match_end + window)

        snippet = text[snippet_start:snippet_end]

        if snippet_start > 0:
            snippet = "..." + snippet
        if snippet_end < len(text):
            snippet = snippet + "..."

        return snippet

    async def _shared_token_neighbour_ids(
        self,
        session: AsyncSession,
        scope_patterns: list[_EntityPattern],
    ) -> set[uuid.UUID]:
        """Active entities sharing a whole name-token with the scoped entities.

        NOTE 020 §5. Entity patterns compile word-boundary-anchored on both ends
        (``re.compile(r"\\b(" + pattern + r")\\b")``), so the overlap region of
        any two matches is one or more WHOLE tokens; two entities can therefore
        produce overlapping matches **iff their names share at least one token**.
        That makes shared-token — not containment — the exact relation the scoped
        MATCH set must be widened by so cross-entity longest-match-wins can
        arbitrate (§2). Containment is a strict special case: a containment-only
        widening would structurally miss the partial-overlap class (two names
        sharing only a middle token, neither containing the other).

        Tokens are computed with the SAME fold the matcher uses
        (``_tokens(form)``) over each
        entity's canonical name and its non-``asr_error`` aliases. Returns the ids
        of active entities OUTSIDE the scope whose tokens intersect the scope's
        tokens; the scope entities themselves are excluded.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        scope_patterns : list[_EntityPattern]
            The patterns for the write-scoped entities.

        Returns
        -------
        set[uuid.UUID]
            Ids of shared-token neighbour entities (excluding the scope).
        """
        scope_ids = {p.entity_id for p in scope_patterns}

        scope_tokens: set[str] = set()
        for pattern in scope_patterns:
            scope_tokens.update(
                _match_form_tokens(
                    (pattern.canonical_name, *pattern.alias_names), pattern.asr_folds
                )
            )
        if not scope_tokens:
            return set()

        # Load every active entity's canonical name, then its non-asr aliases —
        # the same two-query shape as _load_entity_patterns.
        entity_rows = (
            await session.execute(
                select(NamedEntityDB.id, NamedEntityDB.canonical_name).where(
                    NamedEntityDB.status == "active"
                )
            )
        ).all()
        forms_by_entity: dict[uuid.UUID, list[str]] = {}
        for entity_row in entity_rows:
            forms_by_entity.setdefault(entity_row.id, []).append(
                entity_row.canonical_name
            )

        active_ids = list(forms_by_entity.keys())
        if active_ids:
            alias_rows = (
                await session.execute(
                    select(EntityAliasDB.entity_id, EntityAliasDB.alias_name).where(
                        EntityAliasDB.entity_id.in_(active_ids),
                    )
                )
            ).all()
            for alias_row in alias_rows:
                forms_by_entity.setdefault(alias_row.entity_id, []).append(
                    alias_row.alias_name
                )

        # Feature 111 (Deliverable B): ASR-error forms join the match alternation, so a
        # neighbour can overlap the scope through a token only its GARBLE carries. The
        # relation must cover names + admissible ASR forms, or the scoped scan silently
        # shadows (NOTE 020). Load the raw forms and admit them with the one gate
        # (_asr_form_admissible -- the repo's multiword filter is only one of its three
        # arms); str-key the map for the uuid_utils/stdlib UUID boundary, as
        # _load_entity_patterns does.
        asr_by_str: dict[str, list[str]] = {}
        if active_ids:
            asr_by_entity = await self._asr_error_repo.get_multiword_forms_for_matching(
                session, active_ids
            )
            asr_by_str = {str(k): v for k, v in asr_by_entity.items()}

        neighbours: set[uuid.UUID] = set()
        for entity_id, forms in forms_by_entity.items():
            if entity_id in scope_ids:
                continue
            admissible_asr = [
                f for f in asr_by_str.get(str(entity_id), []) if _asr_form_admissible(f)
            ]
            tokens = _match_form_tokens([*forms, *admissible_asr])
            if tokens & scope_tokens:
                neighbours.add(entity_id)
        return neighbours

    async def _load_entity_patterns(
        self,
        session: AsyncSession,
        entity_type: str | None,
        new_entities_only: bool,
        entity_ids: list[uuid.UUID] | None = None,
    ) -> list[_EntityPattern]:
        """Load active entities and their aliases, build regex patterns.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        entity_type : str | None
            Optional entity type filter.
        new_entities_only : bool
            If True, only include entities with zero existing mentions.
        entity_ids : list[uuid.UUID] | None
            Optional list of specific entity IDs to restrict to.  Applied as
            an AND filter together with ``entity_type``.

        Returns
        -------
        list[_EntityPattern]
            List of entity pattern objects ready for matching.
        """
        # Determine which entity IDs to scan
        if new_entities_only:
            zero_mention_ids = await self._mention_repo.get_entities_with_zero_mentions(
                session, entity_type=entity_type
            )
            if not zero_mention_ids:
                return []
            entity_stmt = select(NamedEntityDB).where(
                NamedEntityDB.id.in_(zero_mention_ids)
            )
            if entity_ids is not None:
                entity_stmt = entity_stmt.where(NamedEntityDB.id.in_(entity_ids))
        else:
            entity_stmt = select(NamedEntityDB).where(NamedEntityDB.status == "active")
            if entity_type is not None:
                entity_stmt = entity_stmt.where(
                    NamedEntityDB.entity_type == entity_type
                )
            if entity_ids is not None:
                entity_stmt = entity_stmt.where(NamedEntityDB.id.in_(entity_ids))

        entity_result = await session.execute(entity_stmt)
        entities = list(entity_result.scalars().all())

        if not entities:
            return []

        # Load all aliases for these entities in a single query. ASR-error strings
        # are no longer in entity_aliases (Feature 110 relocated them to their own
        # store), so the name store holds only names and needs no per-reader filter.
        entity_id_list = [e.id for e in entities]
        alias_stmt = select(EntityAliasDB).where(
            EntityAliasDB.entity_id.in_(entity_id_list),
        )
        alias_result = await session.execute(alias_stmt)
        all_aliases = list(alias_result.scalars().all())

        # Load registered ASR-error forms for these entities (Feature 111 US1b).
        # Keyed by str to sidestep the uuid_utils/stdlib UUID equality boundary:
        # entity.id may be a uuid_utils value held in the identity map while the
        # query column round-trips as a stdlib UUID, and the two are unequal.
        asr_forms_by_entity = (
            await self._asr_error_repo.get_multiword_forms_for_matching(
                session, entity_id_list
            )
        )
        asr_forms_by_str = {str(k): v for k, v in asr_forms_by_entity.items()}

        # Group aliases by entity_id, carrying each alias's id (#298 provenance)
        # and case-sensitivity.
        alias_map: dict[uuid.UUID, list[tuple[uuid.UUID, str, bool]]] = {}
        for alias in all_aliases:
            alias_map.setdefault(alias.entity_id, []).append(
                (alias.id, alias.alias_name, bool(alias.case_sensitive))
            )

        patterns: list[_EntityPattern] = []
        for entity in entities:
            names: list[str] = []
            # Names matched only at their exact casing (#177). The canonical
            # name is never here — it is not an alias and has no flag to set.
            case_sensitive_names: set[str] = set()

            # Add canonical name
            names.append(entity.canonical_name)

            # Add aliases (may include canonical name again, dedup below)
            entity_aliases = alias_map.get(entity.id, [])
            for _alias_id, alias_name, alias_cs in entity_aliases:
                if alias_name not in names:
                    names.append(alias_name)
                if alias_cs:
                    case_sensitive_names.add(alias_name)

            # Provenance map (#298): folded alias name -> id, unambiguous folds
            # only. Spans whose fold maps to >1 alias are indistinguishable to
            # the matcher, so they are omitted and record NULL.
            # casefold on top of the diacritic fold: detection is
            # case-insensitive (re.IGNORECASE), so attribution must be too, or a
            # lowercase transcript match of a capitalized alias would record no
            # link. (Two aliases differing only in case can't coexist —
            # alias_name_normalized is already lowercased — so this adds no new
            # collision.)
            fold_to_ids: dict[str, list[uuid.UUID]] = {}
            for a_id, a_name, _cs in entity_aliases:
                folded_name = _fold_diacritics(a_name)[0].casefold()
                if folded_name:
                    fold_to_ids.setdefault(folded_name, []).append(a_id)
            alias_id_by_fold = {
                f: ids[0] for f, ids in fold_to_ids.items() if len(ids) == 1
            }

            # Warn about short aliases
            for name in names:
                if len(name) < _MIN_ALIAS_LENGTH:
                    logger.warning(
                        "Entity %s (%s) has alias shorter than %d chars: '%s'",
                        entity.canonical_name,
                        entity.id,
                        _MIN_ALIAS_LENGTH,
                        name,
                    )

            # Registered ASR-error forms for this entity, filtered through the
            # admissibility gate (Feature 111 US1b). Single-word forms are already
            # excluded by the multiword SQL filter; the gate re-checks and also
            # drops one-char-token and all-common forms — defence in depth.
            admissible_asr_forms = [
                form
                for form in asr_forms_by_str.get(str(entity.id), [])
                if _asr_form_admissible(form)
            ]

            # Build the folded alias alternation + the _EntityPattern via the single
            # shared builder (module-level `_build_entity_pattern`), so DB loading and
            # candidate-discovery grounding construct the match pattern identically.
            patterns.append(
                _build_entity_pattern(
                    entity_id=entity.id,
                    canonical_name=entity.canonical_name,
                    entity_type=entity.entity_type,
                    names=names,
                    case_sensitive_names=case_sensitive_names,
                    exclusion_patterns=list(entity.exclusion_patterns or []),
                    alias_id_by_fold=alias_id_by_fold,
                    asr_forms=admissible_asr_forms,
                )
            )

        logger.info(
            "Loaded %d entity patterns (%d total aliases)",
            len(patterns),
            sum(len(p.alias_names) for p in patterns),
        )
        return patterns

    async def _find_segments_to_read(
        self,
        session: AsyncSession,
        *,
        patterns: list[_EntityPattern],
        anchors: set[str],
        language_code: str | None,
        after_id: int,
        stored_for: list[uuid.UUID],
    ) -> _SegmentsToRead:
        """Find the segments that can hold a match of the scanned entities.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        patterns : list[_EntityPattern]
            The scanned entities.
        anchors : set[str]
            The words to search for (:func:`_anchor_words`).
        language_code : str | None
            Optional language filter.
        after_id : int
            Exclusive lower bound on segment id, where a resumed scan starts.
        stored_for : list[uuid.UUID]
            Entities whose stored scan mentions are re-derived. Their segments are read
            even when no name is left in them, or a stale mention would never go.

        Returns
        -------
        _SegmentsToRead
            The segments and transcripts to read, and the number of segments in scope.
        """
        in_scope: list[ColumnElement[bool]] = []
        if language_code is not None:
            in_scope.append(
                language_code_matches(TranscriptSegmentDB.language_code, language_code)
            )
        effective_text = effective_text_sql(
            TranscriptSegmentDB.text,
            TranscriptSegmentDB.corrected_text,
            TranscriptSegmentDB.has_correction,
        )
        # Built in a thread: it takes most of a second, once per process.
        await asyncio.to_thread(_inverse_fold)
        newest_id = await session.scalar(select(func.max(TranscriptSegmentDB.id))) or 0
        # A resumed scan still covers every transcript in the split-name pass, so the
        # segments before ``after_id`` are dropped below and not in the query.
        matching = (
            await session.execute(
                select(
                    TranscriptSegmentDB.id,
                    TranscriptSegmentDB.video_id,
                    TranscriptSegmentDB.language_code,
                    effective_text.label("effective_text"),
                ).where(_may_contain_sql(effective_text, anchors), *in_scope)
            )
        ).all()
        segment_ids = {row.id for row in matching}
        split_name_test = _SplitNameTest(patterns, anchors)
        transcripts: set[tuple[str, str]] = set()
        for position, row in enumerate(matching):
            # A short name can match hundreds of thousands: let other requests run.
            if position % 1000 == 0:
                await asyncio.sleep(0)
            if split_name_test.passes(row.effective_text):
                transcripts.add((row.video_id, row.language_code))
        if stored_for:
            stored = (
                await session.execute(
                    select(
                        EntityMentionDB.segment_id,
                        EntityMentionDB.end_segment_id,
                        TranscriptSegmentDB.video_id,
                        TranscriptSegmentDB.language_code,
                    )
                    .join(
                        TranscriptSegmentDB,
                        TranscriptSegmentDB.id == EntityMentionDB.segment_id,
                    )
                    .where(
                        EntityMentionDB.entity_id.in_(stored_for),
                        EntityMentionDB.detection_method.in_(
                            sorted(SCAN_DETECTION_METHODS)
                        ),
                        *in_scope,
                    )
                )
            ).all()
            segment_ids.update(row.segment_id for row in stored)
            transcripts.update(
                (row.video_id, row.language_code)
                for row in stored
                if row.end_segment_id is not None
            )
        total = await session.scalar(
            select(func.count())
            .select_from(TranscriptSegmentDB)
            .where(TranscriptSegmentDB.id > after_id, *in_scope)
        )
        return _SegmentsToRead(
            segment_ids=sorted(i for i in segment_ids if after_id < i <= newest_id),
            transcripts=transcripts,
            segments_in_scope=total or 0,
            newest_id=newest_id,
        )

    async def _fetch_segment_batch(
        self,
        session: AsyncSession,
        video_ids: list[str] | None,
        language_code: str | None,
        batch_size: int,
        after_id: int,
        to_read: _SegmentsToRead | None = None,
    ) -> list[Any]:
        """Fetch a batch of transcript segments with effective text.

        Paginates by primary key (``id > after_id``) rather than by ``OFFSET``.
        ``OFFSET n`` makes PostgreSQL walk and discard n rows to reach each
        window, so per-batch cost grows with depth and total scan cost grows
        with the *square* of the corpus.  Measured on a 1.9M-segment corpus,
        the same 500 rows took 11 ms at offset 0 and 531 ms at offset 1.8M.
        Seeking on the indexed key holds every batch at the offset-0 price.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        video_ids : list[str] | None
            Optional video ID filter.
        language_code : str | None
            Optional language filter.
        batch_size : int
            Maximum segments per batch.
        after_id : int
            Exclusive lower bound on segment id; pass 0 to start. Ids are a
            monotonic sequence, so ordering by id and seeking past the last id
            of the previous batch visits every row exactly once.
        to_read : _SegmentsToRead | None
            When given, read only its segments, then any added after the search.

        Returns
        -------
        list[Any]
            List of Row objects with id, video_id, language_code, start_time,
            effective_text.
        """
        stmt: Select[tuple[Any, ...]] = select(
            TranscriptSegmentDB.id,
            TranscriptSegmentDB.video_id,
            TranscriptSegmentDB.language_code,
            TranscriptSegmentDB.start_time,
            # M4: a segment corrected to empty reads as empty and matches nothing.
            effective_text_sql(
                TranscriptSegmentDB.text,
                TranscriptSegmentDB.corrected_text,
                TranscriptSegmentDB.has_correction,
            ).label("effective_text"),
        )

        if video_ids is not None:
            stmt = stmt.where(TranscriptSegmentDB.video_id.in_(video_ids))
        if language_code is not None:
            stmt = stmt.where(
                language_code_matches(TranscriptSegmentDB.language_code, language_code)
            )

        stmt = stmt.order_by(TranscriptSegmentDB.id.asc())
        if to_read is not None:
            # An empty batch ends the scan, so step over ids deleted since the search.
            start = bisect.bisect_right(to_read.segment_ids, after_id)
            for first in range(start, len(to_read.segment_ids), batch_size):
                ids = to_read.segment_ids[first : first + batch_size]
                result = await session.execute(
                    stmt.where(TranscriptSegmentDB.id.in_(ids))
                )
                if rows := list(result.all()):
                    return rows
            after_id = max(after_id, to_read.newest_id)

        stmt = stmt.where(TranscriptSegmentDB.id > after_id).limit(batch_size)
        result = await session.execute(stmt)
        return list(result.all())

    async def _scan_batch(
        self,
        session: AsyncSession,
        batch_rows: list[Any],
        matcher: _PatternMatcher,
        full_rescan: bool,
        dry_run: bool,
        limit: int | None,
        current_preview_count: int,
        write_scope: set[uuid.UUID] | None = None,
        recorded: set[tuple[uuid.UUID, str]] | None = None,
    ) -> tuple[list[EntityMentionCreate], int, list[dict[str, Any]], int, int]:
        """Scan a batch of segments against all entity patterns.

        For each segment, the patterns that can match are run via ``finditer()``
        to collect every occurrence.  Matches are then disambiguated with
        longest-match-wins and filtered through exclusion patterns before
        mention rows are created.

        Parameters
        ----------
        session : AsyncSession
            Database session.
        batch_rows : list[Any]
            Segment rows from ``_fetch_segment_batch``.
        matcher : _PatternMatcher
            The entity patterns to match against, compiled once per run.
        full_rescan : bool
            Whether this is a full rescan (skip dedup check).
        dry_run : bool
            Whether this is a dry-run.
        limit : int | None
            Dry-run preview limit.
        current_preview_count : int
            Number of preview rows already collected.
        write_scope : set[uuid.UUID] | None
            NOTE 020 §2. When the caller widened ``matcher`` to shared-token
            neighbours so cross-entity longest-match-wins could arbitrate, this
            is the set of entity ids the scan actually WRITES for. Neighbour
            matches are dropped AFTER arbitration/exclusion but BEFORE dedup,
            counter accounting, and mention/preview building — so they never
            inflate ``*_skips``, trigger a dedup query, or consume the preview
            cap. ``None`` (an unscoped scan) matches and writes every pattern.
        recorded : set[tuple[uuid.UUID, str]] | None
            Filled, under a full rescan, with the ``(entity_id, video_id)`` of each
            match left out because a correction already recorded it: found, not new.

        Returns
        -------
        tuple[list[EntityMentionCreate], int, list[dict], int, int]
            (new_mentions, skipped_count, preview_data,
             longest_match_skips, exclusion_pattern_skips)
        """
        new_mentions: list[EntityMentionCreate] = []
        skipped = 0
        preview_data: list[dict[str, Any]] = []
        longest_match_skips = 0
        exclusion_pattern_skips = 0

        # Build a lookup from entity_id to pattern (for exclusion patterns)
        pattern_by_entity: dict[uuid.UUID, _EntityPattern] = {
            p.entity_id: p for p, _ in matcher.compiled
        }

        # #426: a full rescan re-derives only its own methods; mentions written
        # by corrections (and any other non-scan method) survive its delete. A scan
        # match over the same occurrence would record it a second time.
        survivors: dict[tuple[int, uuid.UUID], list[MentionSpan]] = {}
        if full_rescan:
            text_of = {row.id: row.effective_text or "" for row in batch_rows}
            for span in await self._mention_repo.transcript_mention_spans(
                session,
                segment_ids=[row.id for row in batch_rows],
                exclude_methods=sorted(SCAN_DETECTION_METHODS),
            ):
                texts = (
                    [(span.segment_id, text_of.get(span.segment_id, ""))]
                    if span.end_segment_id is None
                    else await self._mention_repo.segment_texts(
                        session,
                        start_segment_id=span.segment_id,
                        end_segment_id=span.end_segment_id,
                    )
                )
                # A stale row must not hide the occurrence it no longer points at.
                if not TranscriptTextIndex.of(texts).mention_reads(
                    segment_id=span.segment_id,
                    end_segment_id=span.end_segment_id,
                    match_start=span.match_start,
                    match_end=span.match_end,
                    mention_text=span.mention_text,
                ):
                    continue
                for seg_id in (span.segment_id, span.end_segment_id):
                    if seg_id is not None:
                        survivors.setdefault((seg_id, span.entity_id), []).append(span)

        for row in batch_rows:
            effective_text = row.effective_text
            if not effective_text:
                continue

            final_matches, lmw_skips, ep_skips = self._detect_matches(
                effective_text,
                matcher,
                pattern_by_entity,
                row,
                dry_run,
                write_scope,
            )
            longest_match_skips += lmw_skips
            exclusion_pattern_skips += ep_skips

            if not final_matches:
                continue

            # ----------------------------------------------------------
            # Step 4: Incremental dedup check
            # ----------------------------------------------------------
            if not full_rescan:
                entity_ids_in_segment = list(
                    {entity_id for entity_id, _, _, _, _ in final_matches}
                )
                # A mention ending here (a name split from the previous segment)
                # counts too, or the scan would record its second half again (#426).
                existing_stmt = select(EntityMentionDB.entity_id).where(
                    or_(
                        EntityMentionDB.segment_id == row.id,
                        EntityMentionDB.end_segment_id == row.id,
                    ),
                    EntityMentionDB.entity_id.in_(entity_ids_in_segment),
                )
                existing_result = await session.execute(existing_stmt)
                existing_pairs = {(row.id, r.entity_id) for r in existing_result.all()}
            else:
                existing_pairs = set()
                unrecorded: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
                for candidate in final_matches:
                    entity_id, m_start, m_end = candidate[0], candidate[1], candidate[2]
                    if any(
                        start < m_end and m_start < end
                        for start, end in (
                            span.part_in(row.id, len(effective_text))
                            for span in survivors.get((row.id, entity_id), [])
                        )
                    ):
                        skipped += 1
                        if recorded is not None:
                            recorded.add((entity_id, row.video_id))
                        continue
                    unrecorded.append(candidate)
                final_matches = unrecorded

            # ----------------------------------------------------------
            # Step 5: Create mentions from surviving matches
            # ----------------------------------------------------------
            for entity_id, m_start, m_end, matched_text, pat in final_matches:
                if (row.id, entity_id) in existing_pairs:
                    skipped += 1
                    continue

                provenance = _match_provenance(pat, matched_text, row.language_code)
                mention = EntityMentionCreate(
                    entity_id=entity_id,
                    segment_id=row.id,
                    video_id=row.video_id,
                    language_code=row.language_code,
                    mention_text=matched_text,
                    detection_method=provenance.detection_method,
                    confidence=1.0,
                    match_start=m_start,
                    match_end=m_end,
                    # A transcript mention is recoverable via segment_id, but
                    # only by joining and re-slicing by offset. Storing the
                    # snippet is what makes a match reviewable in place — and
                    # transcript is the largest source by a wide margin.
                    mention_context=self._extract_context_snippet(
                        effective_text, m_start, m_end
                    ),
                    alias_id=provenance.alias_id,
                    gap_kinds=provenance.gap_kinds,
                )
                new_mentions.append(mention)

                if dry_run:
                    if (
                        limit is None
                        or (current_preview_count + len(preview_data)) < limit
                    ):
                        context = (
                            effective_text[:120]
                            if len(effective_text) > 120
                            else effective_text
                        )
                        preview_data.append(
                            {
                                "video_id": row.video_id,
                                "segment_id": row.id,
                                "start_time": row.start_time,
                                "entity_name": pat.canonical_name,
                                "entity_type": pat.entity_type,
                                "matched_text": matched_text,
                                "match_start": m_start,
                                "match_end": m_end,
                                "context": context,
                            }
                        )

                logger.debug(
                    "Match: entity=%s, segment_id=%d, video_id=%s, "
                    "text='%s', pos=%d-%d",
                    pat.canonical_name,
                    row.id,
                    row.video_id,
                    matched_text,
                    m_start,
                    m_end,
                )

        return (
            new_mentions,
            skipped,
            preview_data,
            longest_match_skips,
            exclusion_pattern_skips,
        )

    # ------------------------------------------------------------------
    # Disambiguation & filtering helpers
    # ------------------------------------------------------------------

    async def _detection_patterns_for(
        self,
        session: AsyncSession,
        entity_ids: list[uuid.UUID],
        arbitrate_with_neighbours: bool,
    ) -> tuple[
        _PatternMatcher,
        list[_EntityPattern],
        set[uuid.UUID],
    ]:
        """The compiled patterns :meth:`detect_in_text` matches with, and its scope."""
        patterns = await self._load_entity_patterns(
            session,
            entity_type=None,
            new_entities_only=False,
            entity_ids=entity_ids,
        )
        write_scope = {p.entity_id for p in patterns}
        match_patterns = patterns
        if patterns and arbitrate_with_neighbours:
            neighbour_ids = await self._shared_token_neighbour_ids(session, patterns)
            extra_ids = [nid for nid in neighbour_ids if nid not in write_scope]
            if extra_ids:
                match_patterns = patterns + await self._load_entity_patterns(
                    session,
                    entity_type=None,
                    new_entities_only=False,
                    entity_ids=extra_ids,
                )
        return _PatternMatcher(match_patterns), match_patterns, write_scope

    def _detect_matches(
        self,
        effective_text: str,
        matcher: _PatternMatcher,
        pattern_by_entity: dict[uuid.UUID, _EntityPattern],
        row: Any,
        dry_run: bool,
        write_scope: set[uuid.UUID] | None,
        *,
        admit_all: bool = False,
    ) -> tuple[list[tuple[uuid.UUID, int, int, str, _EntityPattern]], int, int]:
        """Detect entity names in one segment's text (the scan's matching rule).

        Collects every pattern match on the diacritic-folded text (mapped back to raw
        offsets), adds disfluency-gap matches, arbitrates longest-match-wins, applies
        exclusion patterns, and drops matches outside ``write_scope``. ``row`` is only
        used for its ``id`` and ``language_code``. Returns ``(matches,
        longest_match_skips, exclusion_pattern_skips)``.
        """
        # ----------------------------------------------------------
        # Step 1: Collect ALL (entity_id, start, end, text) via finditer.
        # Matching runs against the diacritic-folded text so accented
        # occurrences match accent-free aliases; each folded match is then
        # mapped back to RAW offsets so match_start/match_end/mention_text
        # reference the real (accented) segment text.
        # ----------------------------------------------------------
        folded_text, offset_map = _fold_diacritics(effective_text)
        candidates = matcher.candidates(folded_text)
        raw_matches: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
        for pattern, py_regex in candidates:
            for match in py_regex.finditer(folded_text):
                f_start, f_end = match.start(), match.end()
                if f_end <= f_start:
                    continue
                raw_start = offset_map[f_start]
                raw_end = offset_map[f_end - 1] + 1
                raw_matches.append(
                    (
                        pattern.entity_id,
                        raw_start,
                        raw_end,
                        effective_text[raw_start:raw_end],
                        pattern,
                    )
                )

        # Feature 111 US3 (FR-010): additively add disfluency-gap matches the
        # contiguous regex missed, scoped to the same candidate patterns.
        gap_matches, shadows = self._collect_gap_matches(
            folded_text,
            offset_map,
            effective_text,
            [p for p, _ in candidates],
            row.language_code,
            admit_all=admit_all,
        )
        raw_matches.extend(gap_matches)

        if not raw_matches:
            return [], 0, 0

        # ----------------------------------------------------------
        # Step 2: Longest-match-wins disambiguation
        # ----------------------------------------------------------
        surviving_matches, lmw_skips = self._apply_longest_match_wins(
            raw_matches, row, dry_run, shadows
        )

        # ----------------------------------------------------------
        # Step 3: Exclusion pattern filtering
        # ----------------------------------------------------------
        final_matches, ep_skips = self._apply_exclusion_patterns(
            surviving_matches, effective_text, pattern_by_entity, row, dry_run
        )

        # NOTE 020 §2: the MATCH set may include shared-token neighbours loaded
        # only so longest-match-wins could arbitrate against them. Their matches
        # survived arbitration above but are OUT of the write scope — drop them
        # here, before dedup/counters/previews, so they neither count as skips
        # nor consume the preview cap. A neighbour that WON arbitration simply
        # produces no row for this (scoped) scan, which is the correct outcome.
        if write_scope is not None:
            final_matches = [m for m in final_matches if m[0] in write_scope]
        return final_matches, lmw_skips, ep_skips

    @staticmethod
    def _collect_gap_matches(
        folded_text: str,
        offset_map: list[int],
        raw_text: str,
        patterns: list[_EntityPattern],
        language: str | None,
        *,
        admit_all: bool = False,
    ) -> tuple[
        list[tuple[uuid.UUID, int, int, str, _EntityPattern]],
        list[tuple[uuid.UUID, int, int]],
    ]:
        """Additively detect names interrupted by a bounded disfluency gap.

        Feature 111 US3 (FR-010). The ``\\b``-anchored entity regex matches only
        contiguous occurrences; this pass adds the spans it misses -- a name whose
        adjacent tokens are separated by a single interrupting token (a filler
        word, a false-start prefix of the following token, or a repeat of the
        preceding token), or by an enumerated multi-word filler phrase. It is
        purely additive: only matches that actually used a gap are emitted (see
        :func:`_find_gap_spans`), so a name that already matches contiguously is
        left entirely to the regex and this pass changes nothing for it.

        The scan runs over ``patterns`` ONLY -- the caller passes the segment's
        pre-filtered candidate set (the same scope the regex iterates), never the
        whole entity universe -- so the gap pass inherits the candidate pre-filter
        for free. The transcript is never modified: a gap span is sliced out of
        ``raw_text`` for its ``mention_text`` (so it reads as written, filler
        included), and no stored name/alias/ASR form ever gains the filler.

        Spans are found in fold space (token boundaries from :data:`_TOKEN_RE`
        over ``folded_text``) and mapped back to raw offsets via ``offset_map``,
        exactly as the regex match sites do, so the emitted ``(start, end)`` is a
        correct raw span covering the gap. Each tuple is shaped like a regex
        ``raw_matches`` entry so longest-match-wins arbitration dedupes and ranks
        it identically -- preferring the longer (gap-spanning or contiguous) match
        on overlap.

        Parameters
        ----------
        folded_text : str
            The diacritic-folded segment text (the matcher's working space).
        offset_map : list[int]
            Fold-position -> raw-index map from :func:`_fold_diacritics`.
        raw_text : str
            The original segment text, for slicing ``mention_text``.
        patterns : list[_EntityPattern]
            The segment's candidate entity patterns (already pre-filtered).
        language : str | None
            The segment's language code, selecting the filler set.
        admit_all : bool, optional
            ``True`` emits stumbles of every kind. By default a stumble is emitted
            only when its kinds are all admitted (Feature 122). A non-admitted one is
            returned as a shadow instead, and searched for a shorter stumble of the
            same form inside it, which may be admitted. The first gap form that spans
            a stumble decides its kinds, as in :func:`_match_provenance`.

        Returns
        -------
        tuple[list[tuple], list[tuple[uuid.UUID, int, int]]]
            The emitted gap-match tuples ``(entity_id, raw_start, raw_end,
            matched_text, pattern)``, deduplicated by ``(entity_id, raw_start,
            raw_end)``; and the shadows ``(entity_id, raw_start, raw_end)`` for
            :meth:`_apply_longest_match_wins`.
        """
        filler_tokens = _filler_tokens_for_language(language)
        max_filler_len = max((len(t) for t in filler_tokens), default=1)

        # Tokenise the folded text once, keeping each token's fold-space span.
        seg_tokens: list[str] = []
        tok_spans: list[tuple[int, int]] = []
        for match in _TOKEN_RE.finditer(folded_text):
            seg_tokens.append(match.group(0).casefold())
            tok_spans.append((match.start(), match.end()))
        if not seg_tokens:
            return [], []

        results: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
        shadows: list[tuple[uuid.UUID, int, int]] = []
        seen: set[tuple[uuid.UUID, int, int]] = set()
        for pattern in patterns:
            # ``gap_form_seqs`` is precomputed and cached per pattern (a pure
            # function of the entity's names/ASR folds) -- hoisted out of this
            # per-segment loop; see _EntityPattern.gap_form_seqs.
            for form in pattern.gap_form_seqs:
                # (token offset, tokens) windows to search; a non-admitted stumble
                # queues the tokens after its first, where a shorter one may start.
                windows = [(0, seg_tokens)]
                while windows:
                    offset, tokens = windows.pop()
                    for start_idx, end_idx, kinds in _find_gap_spans(
                        tokens, form.tokens, filler_tokens, max_filler_len
                    ):
                        start_idx, end_idx = start_idx + offset, end_idx + offset
                        f_start = tok_spans[start_idx][0]
                        f_end = tok_spans[end_idx][1]
                        raw_start = offset_map[f_start]
                        raw_end = offset_map[f_end - 1] + 1
                        key = (pattern.entity_id, raw_start, raw_end)
                        if key in seen:
                            continue
                        seen.add(key)
                        if not admit_all and not gap_kinds_admitted(kinds):
                            shadows.append(key)
                            windows.append(
                                (start_idx + 1, seg_tokens[start_idx + 1 : end_idx + 1])
                            )
                            continue
                        results.append(
                            (
                                pattern.entity_id,
                                raw_start,
                                raw_end,
                                raw_text[raw_start:raw_end],
                                pattern,
                            )
                        )
        return results, shadows

    @staticmethod
    def _apply_longest_match_wins(
        raw_matches: list[tuple[uuid.UUID, int, int, str, _EntityPattern]],
        row: Any,
        dry_run: bool,
        shadows: Sequence[tuple[uuid.UUID, int, int]] = (),
        winning_shadows: list[tuple[uuid.UUID, int, int]] | None = None,
    ) -> tuple[list[tuple[uuid.UUID, int, int, str, _EntityPattern]], int]:
        """Disambiguate overlapping matches using longest-match-wins.

        Parameters
        ----------
        raw_matches : list[tuple]
            All ``(entity_id, start, end, text, pattern)`` tuples for one segment.
        row : Any
            The segment row (used for logging).
        dry_run : bool
            Whether this is a dry-run.
        shadows : Sequence[tuple[uuid.UUID, int, int]], optional
            Stumbles of a non-admitted kind (Feature 122): ``(entity_id, start,
            end)``. A shadow takes part in arbitration as it did before stumbles
            were admitted by kind, so another entity's name inside it still loses,
            but it is never returned and never blocks its own entity's clean name
            inside it (C2).
        winning_shadows : list | None, optional
            When given, every shadow that won its place is appended to it, for a
            caller that must also suppress rows another pass already wrote there.

        Returns
        -------
        tuple[list[tuple], int]
            (surviving_matches, skip_count)
        """
        # Sort by length descending, then start ascending for stability
        # (match, is_shadow); a shadow's match carries no text or pattern.
        candidates: list[
            tuple[tuple[uuid.UUID, int, int, str, _EntityPattern | None], bool]
        ] = [(match, False) for match in raw_matches]
        candidates += [((e, start, end, "", None), True) for e, start, end in shadows]
        sorted_matches = sorted(
            candidates,
            key=lambda c: (-(c[0][2] - c[0][1]), c[0][1]),
        )

        # Store claimed intervals as (start, end, shadow owner) tuples for O(k)
        # overlap checks where k = number of claimed intervals, avoiding O(n) set
        # operations on character positions. The owner is None for a real match.
        claimed_intervals: list[tuple[int, int, uuid.UUID | None]] = []
        surviving: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
        skip_count = 0

        for (
            entity_id,
            m_start,
            m_end,
            matched_text,
            pattern,
        ), shadow in sorted_matches:
            # Check overlap against all claimed intervals
            overlaps = any(
                c_start < m_end and c_end > m_start and owner != entity_id
                for c_start, c_end, owner in claimed_intervals
            )
            if shadow:
                if not overlaps:
                    claimed_intervals.append((m_start, m_end, entity_id))
                    if winning_shadows is not None:
                        winning_shadows.append((entity_id, m_start, m_end))
                continue
            if overlaps:
                skip_count += 1
                if dry_run:
                    logger.info(
                        '[DRY RUN] Segment %d: "%s" → SKIPPED '
                        "(longest-match-wins: overlapping longer match preferred)",
                        row.id,
                        matched_text,
                    )
                else:
                    logger.debug(
                        'Segment %d: "%s" skipped (longest-match-wins)',
                        row.id,
                        matched_text,
                    )
                continue

            claimed_intervals.append((m_start, m_end, None))
            # Shadows never get here; a real match's pattern is carried through
            # unread, so a cast (not an assert: callers may pass any pattern).
            surviving.append(
                (entity_id, m_start, m_end, matched_text, cast(_EntityPattern, pattern))
            )

        return surviving, skip_count

    @staticmethod
    def _apply_exclusion_patterns(
        matches: list[tuple[uuid.UUID, int, int, str, _EntityPattern]],
        segment_text: str,
        pattern_by_entity: dict[uuid.UUID, _EntityPattern],
        row: Any,
        dry_run: bool,
    ) -> tuple[list[tuple[uuid.UUID, int, int, str, _EntityPattern]], int]:
        """Filter matches against entity exclusion patterns.

        For each surviving match, check if any of the entity's exclusion
        patterns overlap the match position in the segment text.  Exclusion
        matching is folded the same way as entity matching (accents stripped,
        case-insensitive) and exclusion offsets are mapped back to the RAW
        segment text, so overlap is compared in a single, consistent RAW offset
        space against the (already RAW) match offsets.

        Parameters
        ----------
        matches : list[tuple]
            Surviving matches after longest-match-wins.
        segment_text : str
            The full effective text of the segment.
        pattern_by_entity : dict
            Lookup from entity_id to ``_EntityPattern``.
        row : Any
            The segment row (used for logging).
        dry_run : bool
            Whether this is a dry-run.

        Returns
        -------
        tuple[list[tuple], int]
            (final_matches, skip_count)
        """
        final: list[tuple[uuid.UUID, int, int, str, _EntityPattern]] = []
        skip_count = 0

        folded: tuple[str, list[int]] | None = None
        spans_by_entity: dict[uuid.UUID, list[tuple[int, int, str]]] = {}

        for entity_id, m_start, m_end, matched_text, pattern in matches:
            # Found once per entity, not per match: a whole transcript can hold
            # hundreds of matches of one entity.
            spans = spans_by_entity.get(entity_id)
            if spans is None:
                spans = spans_by_entity[entity_id] = []
                ep = pattern_by_entity.get(entity_id)
                for excl_pattern_text in ep.exclusion_patterns if ep else []:
                    folded_excl = _fold_diacritics(excl_pattern_text)[0]
                    if not folded_excl:
                        continue
                    # Exclusions are found in folded space and mapped back to RAW
                    # offsets, to compare against the RAW match offsets.
                    if folded is None:
                        folded = _fold_diacritics(segment_text)
                    folded_text, offset_map = folded
                    spans.extend(
                        (
                            offset_map[found.start()],
                            offset_map[found.end() - 1] + 1,
                            excl_pattern_text,
                        )
                        for found in re.finditer(
                            re.escape(folded_excl), folded_text, re.IGNORECASE
                        )
                    )

            excluded_by = next(
                (text for start, end, text in spans if start < m_end and end > m_start),
                None,
            )
            if excluded_by is None:
                final.append((entity_id, m_start, m_end, matched_text, pattern))
                continue
            skip_count += 1
            if dry_run:
                logger.info(
                    '[DRY RUN] Segment %d: "%s" at %d-%d → SKIPPED '
                    '(exclusion pattern: "%s")',
                    row.id,
                    matched_text,
                    m_start,
                    m_end,
                    excluded_by,
                )
            else:
                logger.debug(
                    'Segment %d: "%s" at %d-%d suppressed by exclusion pattern "%s"',
                    row.id,
                    matched_text,
                    m_start,
                    m_end,
                    excluded_by,
                )

        return final, skip_count


__all__ = ["EntityMentionScanService", "ScanResult"]
