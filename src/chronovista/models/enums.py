"""
Enums for chronovista models.

Defines enumeration types used across the application for consistent
type safety and validation.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum


class LanguagePreferenceType(str, Enum):
    """Language preference types for user content consumption."""

    FLUENT = "fluent"
    LEARNING = "learning"
    CURIOUS = "curious"
    EXCLUDE = "exclude"


class TranscriptType(str, Enum):
    """Types of video transcripts available."""

    AUTO = "auto"
    MANUAL = "manual"
    TRANSLATED = "translated"


class DownloadReason(str, Enum):
    """Reasons for transcript download."""

    USER_REQUEST = "user_request"
    AUTO_PREFERRED = "auto_preferred"
    LEARNING_LANGUAGE = "learning_language"
    API_ENRICHMENT = "api_enrichment"
    SCHEMA_VALIDATION = "schema_validation"


class TrackKind(str, Enum):
    """Types of caption tracks."""

    STANDARD = "standard"
    ASR = "asr"  # Automatic Speech Recognition
    FORCED = "forced"


class PrivacyStatus(str, Enum):
    """Playlist privacy settings."""

    PRIVATE = "private"
    PUBLIC = "public"
    UNLISTED = "unlisted"


class AvailabilityStatus(str, Enum):
    """Content availability status.

    NOTE (#255): of these seven values, only ``AVAILABLE`` and ``UNAVAILABLE``
    are written in practice. ``PRIVATE``/``DELETED``/``TERMINATED``/``COPYRIGHT``/
    ``TOS_VIOLATION`` are reserved for the deleted-content / recovery features
    (023/024/065) and are intentionally kept (not collapsed) so those reasons
    can be distinguished as recovery provenance improves.
    """

    AVAILABLE = "available"
    PRIVATE = "private"
    DELETED = "deleted"
    TERMINATED = "terminated"
    COPYRIGHT = "copyright"
    TOS_VIOLATION = "tos_violation"
    UNAVAILABLE = "unavailable"


class TopicType(str, Enum):
    """Topic classification types."""

    YOUTUBE = "youtube"
    CUSTOM = "custom"


class PlaylistType(str, Enum):
    """Types of YouTube playlists.

    Distinguishes between regular user-created playlists and special
    system playlists with unique API behavior.
    """

    REGULAR = "regular"
    LIKED = "liked"  # Liked Videos playlist (LL prefix)
    WATCH_LATER = "watch_later"  # Watch Later playlist (WL prefix)
    HISTORY = "history"  # Watch History playlist (HL prefix)
    FAVORITES = "favorites"  # Legacy Favorites playlist


class WatchedStatus(str, Enum):
    """Watched-status filter for playlist video listings (Feature 061).

    Watched-status derives solely from ``user_videos.watched_at`` and is never
    inferred from playlist membership.
    """

    ALL = "all"
    WATCHED = "watched"
    UNWATCHED = "unwatched"


# Known English system-playlist names (normalized, case-insensitive) → type.
# Name matching is English-only by design (accepted limitation, Feature 058).
_SYSTEM_PLAYLIST_NAMES: dict[str, PlaylistType] = {
    "watch later": PlaylistType.WATCH_LATER,
    "history": PlaylistType.HISTORY,
    "liked videos": PlaylistType.LIKED,
    "favorites": PlaylistType.FAVORITES,
}


def classify_playlist_type(youtube_id: str | None, name: str) -> PlaylistType:
    """Classify a playlist into its :class:`PlaylistType`.

    Single source of truth used by both Takeout seeding and the reclassify
    CLI. Precedence: (1) a canonical YouTube system-playlist identifier when
    present, (2) a case-insensitive, whitespace-trimmed match of the English
    system-playlist name, (3) otherwise ``REGULAR``. Total function — it
    never raises.

    Parameters
    ----------
    youtube_id : str | None
        The playlist's YouTube identifier, if known. Canonical system ids are
        ``WL`` (Watch Later), ``HL`` (History), and ``LL`` + channel suffix
        (Liked videos). Ordinary playlists use ``PL…`` and fall through to the
        name check.
    name : str
        The playlist's display name / title.

    Returns
    -------
    PlaylistType
        The classified type; ``PlaylistType.REGULAR`` when nothing matches.
    """
    if youtube_id:
        if youtube_id == "WL":
            return PlaylistType.WATCH_LATER
        if youtube_id == "HL":
            return PlaylistType.HISTORY
        if youtube_id.startswith("LL"):
            return PlaylistType.LIKED
    if name:
        return _SYSTEM_PLAYLIST_NAMES.get(name.strip().casefold(), PlaylistType.REGULAR)
    return PlaylistType.REGULAR


class ImageQuality(str, Enum):
    """YouTube thumbnail image quality levels.

    Maps to standard YouTube thumbnail URL suffixes for different
    resolution variants.
    """

    DEFAULT = "default"
    MEDIUM = "mqdefault"
    HIGH = "hqdefault"
    STANDARD = "sddefault"
    MAX = "maxresdefault"


class LanguageCode(str, Enum):
    """BCP-47 language codes for international content.

    Covers the most common language codes used by YouTube and other
    international platforms. Follows BCP-47 standard for language tags.
    """

    # Major English variants
    ENGLISH = "en"
    ENGLISH_US = "en-US"
    ENGLISH_GB = "en-GB"
    ENGLISH_AU = "en-AU"
    ENGLISH_CA = "en-CA"

    # Spanish variants
    SPANISH = "es"
    SPANISH_ES = "es-ES"
    SPANISH_MX = "es-MX"
    SPANISH_AR = "es-AR"
    SPANISH_CO = "es-CO"
    SPANISH_419 = "es-419"  # Latin American Spanish

    # French variants
    FRENCH = "fr"
    FRENCH_FR = "fr-FR"
    FRENCH_CA = "fr-CA"

    # German variants
    GERMAN = "de"
    GERMAN_DE = "de-DE"
    GERMAN_AT = "de-AT"
    GERMAN_CH = "de-CH"

    # Italian
    ITALIAN = "it"
    ITALIAN_IT = "it-IT"

    # Portuguese variants
    PORTUGUESE = "pt"
    PORTUGUESE_PT = "pt-PT"
    PORTUGUESE_BR = "pt-BR"

    # Chinese variants
    CHINESE_SIMPLIFIED = "zh-CN"
    CHINESE_TRADITIONAL = "zh-TW"
    CHINESE_HK = "zh-HK"

    # Japanese
    JAPANESE = "ja"
    JAPANESE_JP = "ja-JP"

    # Korean
    KOREAN = "ko"
    KOREAN_KR = "ko-KR"

    # Russian
    RUSSIAN = "ru"
    RUSSIAN_RU = "ru-RU"

    # Arabic
    ARABIC = "ar"
    ARABIC_SA = "ar-SA"
    ARABIC_EG = "ar-EG"

    # Hindi
    HINDI = "hi"
    HINDI_IN = "hi-IN"

    # Other major languages
    DUTCH = "nl"
    DUTCH_NL = "nl-NL"
    SWEDISH = "sv"
    NORWEGIAN = "no"
    DANISH = "da"
    FINNISH = "fi"
    POLISH = "pl"
    CZECH = "cs"
    HUNGARIAN = "hu"
    ROMANIAN = "ro"
    GREEK = "el"
    HEBREW = "he"
    TURKISH = "tr"
    UKRAINIAN = "uk"
    THAI = "th"
    VIETNAMESE = "vi"
    INDONESIAN = "id"
    MALAY = "ms"
    TAGALOG = "tl"

    # Additional common YouTube language codes
    BENGALI = "bn"
    GUJARATI = "gu"
    KANNADA = "kn"
    MALAYALAM = "ml"
    MARATHI = "mr"
    PUNJABI = "pa"
    TAMIL = "ta"
    TELUGU = "te"
    URDU = "ur"

    @classmethod
    def get_base_language(cls, language_code: str) -> str:
        """Extract base language from BCP-47 code.

        Args:
            language_code: BCP-47 language code (e.g., 'en-US', 'zh-CN')

        Returns:
            Base language code (e.g., 'en', 'zh')
        """
        return language_code.split("-")[0] if "-" in language_code else language_code

    @classmethod
    def get_common_variants(cls, base_language: str) -> list[str]:
        """Get common variants for a base language.

        Args:
            base_language: Base language code (e.g., 'en', 'es')

        Returns:
            List of common variants for that language
        """
        variants_map = {
            "en": ["en", "en-US", "en-GB", "en-AU", "en-CA"],
            "es": ["es", "es-ES", "es-MX", "es-AR", "es-CO"],
            "fr": ["fr", "fr-FR", "fr-CA"],
            "de": ["de", "de-DE", "de-AT", "de-CH"],
            "pt": ["pt", "pt-PT", "pt-BR"],
            "zh": ["zh-CN", "zh-TW", "zh-HK"],
            "ar": ["ar", "ar-SA", "ar-EG"],
        }
        return variants_map.get(base_language, [base_language])


class EntityType(str, Enum):
    """Named-entity types — the project's single governing vocabulary.

    Entities are recognized from transcripts, titles, descriptions and manual
    creation (not only tags). The vocabulary **tracks OntoNotes** as its single
    governing standard: a type's *existence* is decided against OntoNotes, its
    *anchor set* (``wikidata_taxonomy.INSTANCE_OF_BY_TYPE``) is grown from the
    corpus, and its *timing* is decided by cost. Choosing OntoNotes is
    load-bearing, not stylistic — the NER output already emits OntoNotes labels,
    so a future NER producer needs no translation layer.

    Deviations from straight OntoNotes adoption (recorded so they are not
    mistakenly "fixed" later):

    - ``place`` merges OntoNotes GPE / LOC / FAC into one type.
    - NORP and LANGUAGE are deliberately absent (not earned by the corpus).
    - ``concept``, ``technical_term``, ``topic``, ``descriptor`` and ``other``
      are local additions with no OntoNotes peer (``topic``/``descriptor`` are
      tag-only).
    - ``product`` deviates in *scope*: it covers online/digital **services**
      (social-networking / streaming / online services, platforms, chatbots,
      LLMs), which OntoNotes PRODUCT explicitly *excludes* ("objects, vehicles,
      foods, etc. — not services"). Physical-object products (cars, foods,
      devices) are **deliberately out of scope** (decided 2026-11-02): this is a
      narrowed, digital-only ``product``, not an incomplete one — do not add
      physical-object anchor classes.
    """

    PERSON = "person"
    ORGANIZATION = "organization"
    PLACE = "place"
    EVENT = "event"
    WORK = "work"
    PRODUCT = "product"
    LAW = "law"
    TECHNICAL_TERM = "technical_term"
    TOPIC = "topic"
    DESCRIPTOR = "descriptor"
    CONCEPT = "concept"
    OTHER = "other"


# ---------------------------------------------------------------------------
# Canonical entity-type value lists (single source of truth).
#
# These back every place the entity-type vocabulary is spelled out: the API/CLI
# entity-producing validators, the CLI ``--type`` help/error text, and the three
# ``CheckConstraint`` strings in ``db/models.py`` (via ``entity_type_in_clause``).
# Do NOT re-inline these values anywhere else — a fitness guard enforces one home.
#
# The order is fixed to match the historical CHECK-constraint SQL so generated
# constraints stay byte-identical (Alembic autogenerate must propose no change);
# it is deliberately NOT the ``EntityType`` declaration order. ``topic`` and
# ``descriptor`` are tag-only types (valid on canonical_tags, never on standalone
# entities), so they are excluded from the entity-producing list.
# ---------------------------------------------------------------------------
ENTITY_PRODUCING_TYPES: tuple[str, ...] = (
    "person",
    "organization",
    "place",
    "event",
    "work",
    "product",
    "law",
    "technical_term",
    "concept",
    "other",
)
TAG_ONLY_ENTITY_TYPES: tuple[str, ...] = ("topic", "descriptor")
ENTITY_TAG_TYPES: tuple[str, ...] = ENTITY_PRODUCING_TYPES + TAG_ONLY_ENTITY_TYPES


def entity_type_in_clause(column: str, *, include_tag_only: bool) -> str:
    """Render a byte-stable ``<column> IN ('a', 'b', ...)`` CHECK-constraint fragment.

    Parameters
    ----------
    column : str
        The column the constraint targets (e.g. ``"entity_type"`` or ``"type_hint"``).
    include_tag_only : bool
        When ``True`` the tag-only types (``topic``/``descriptor``) are included —
        used by the ``canonical_tags`` constraint; entity/candidate constraints omit them.

    Returns
    -------
    str
        SQL of the form ``<column> IN ('person', 'organization', ...)`` with the
        values in their canonical (history-matching) order.
    """
    values = ENTITY_TAG_TYPES if include_tag_only else ENTITY_PRODUCING_TYPES
    rendered = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({rendered})"


class EntityAliasType(str, Enum):
    """Types of alias relationships between entity names."""

    NAME_VARIANT = "name_variant"
    ABBREVIATION = "abbreviation"
    NICKNAME = "nickname"
    ASR_ERROR = "asr_error"
    TRANSLATED_NAME = "translated_name"
    FORMER_NAME = "former_name"


class TagStatus(str, Enum):
    """Lifecycle status of a canonical tag."""

    ACTIVE = "active"
    MERGED = "merged"
    DEPRECATED = "deprecated"


class CreationMethod(str, Enum):
    """Methods by which a canonical tag was created."""

    AUTO_NORMALIZE = "auto_normalize"
    MANUAL_MERGE = "manual_merge"
    BACKFILL = "backfill"
    API_CREATE = "api_create"


class DiscoveryMethod(str, Enum):
    """Methods by which a tag was originally discovered."""

    MANUAL = "manual"
    SPACY_NER = "spacy_ner"
    TAG_BOOTSTRAP = "tag_bootstrap"
    LLM_EXTRACTION = "llm_extraction"
    USER_CREATED = "user_created"


class SourceChannel(str, Enum):
    """Discovery channel that produced a candidate suggestion (Feature 096).

    Only ``RELATION`` is implemented; ``TAG_SEED`` (cold-start from normalized
    tags) and ``CATEGORY`` (shared-category) are reserved for future producers
    that write into the same candidate store.
    """

    RELATION = "relation"
    TAG_SEED = "tag_seed"
    CATEGORY = "category"


class TriageCategory(str, Enum):
    """Advisory triage bucket for a candidate suggestion (Feature 096).

    Advisory only: used to pre-sort the review and never to auto-approve or
    auto-reject (FR-005).
    """

    WORTH_REVIEW = "worth_review"
    LIKELY_ELIMINABLE = "likely_eliminable"
    GROUNDS_NOWHERE = "grounds_nowhere"


class ReviewStatus(str, Enum):
    """Review lifecycle state of a candidate suggestion (Feature 096).

    ``SUPERSEDED`` means the candidate's identity became a library entity by
    other means; it is terminal and never re-offered (FR-011b).
    """

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class GenerationRunStatus(str, Enum):
    """Lifecycle state of a candidate generation run (Feature 097).

    A run is ``RUNNING`` while the background sweep executes, then terminal:
    ``COMPLETED`` on success (with result counts) or ``FAILED`` on error — a
    run whose heartbeat goes stale is also surfaced as ``FAILED`` (FR-025).
    """

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TagOperationType(str, Enum):
    """Types of operations recorded in the tag operation log."""

    MERGE = "merge"
    SPLIT = "split"
    RENAME = "rename"
    DELETE = "delete"
    CREATE = "create"
    # Completes a merge that left aliases behind on the deprecated source.
    # Distinct from MERGE so the audit trail says what actually happened —
    # these repairs correct earlier damage rather than expressing a decision.
    REPAIR = "repair"


class CorrectionType(str, Enum):
    """Types of corrections that can be applied to a transcript.

    Each value represents a category of transcription error being fixed.
    """

    SPELLING = "spelling"
    """Non-name orthographic errors (typos, misspellings of common words)."""

    PROPER_NOUN = "proper_noun"
    """Names of people, places, or organizations that ASR misrecognized."""

    CONTEXT_CORRECTION = "context_correction"
    """Right sound, wrong word — ASR picked a valid word that doesn't fit the context."""

    WORD_BOUNDARY = "word_boundary"
    """Run-together words or wrongly split compounds (e.g., 'alotof' → 'a lot of')."""

    FORMATTING = "formatting"
    """Punctuation, capitalization, or spacing corrections."""

    PROFANITY_FIX = "profanity_fix"
    """ASR garbled or censored profanity that needs restoration."""

    OTHER = "other"
    """Corrections that don't fit other categories."""

    REVERT = "revert"
    """System-only: marks a revert of a previous correction."""


class BatchRevertOutcome(str, Enum):
    """What reverting a batch does to one segment (Feature 125, data-model.md)."""

    REVERT = "revert"
    """The segment steps back one correction."""

    CORRECTED_AGAIN = "corrected_again"
    """A later correction sits on top of the batch's; the segment is left unchanged."""

    NEEDS_REPAIR = "needs_repair"
    """The segment's history needs ``corrections repair-history``; left unchanged."""

    SKIPPED = "skipped"
    """Nothing to revert (no correction in effect, or already undone)."""


#: ``correction_note`` of a record written by ``corrections repair-history`` (Feature 125).
#: Only such a revert may lack ``reverts_correction_id``, and only such a record may leave
#: the text unchanged. ``chk_transcript_corrections_revert_link`` repeats the literal,
#: because migrations do not import application code.
REPAIR_NOTE = "history-repair (#431)"


class DetectionMethod(str, Enum):
    """Methods by which an entity mention was detected in transcript text."""

    RULE_MATCH = "rule_match"
    SPACY_NER = "spacy_ner"
    LLM_EXTRACTION = "llm_extraction"
    MANUAL = "manual"
    USER_CORRECTION = "user_correction"
    ASR_MATCH = "asr_match"


# Two detection-method categories that MUST NOT be conflated. They overlap on
# ``rule_match`` but answer different questions, and widening one to the other
# breaks an invariant — so each has one committed home, pinned by a guard in
# ``tests/unit/architecture/test_asr_provenance_contract.py``.
#
# SCAN-OWNED: the methods the rule-based scan writes and re-derives — a clean
# name/alias match (``rule_match``) and an ASR-error-form recovery (``asr_match``,
# Feature 111). Every ``--full`` delete, the counter-recompute helpers, and the
# whitespace re-scan candidate selection operate on exactly this set, so a
# recovered mention is deleted/counted/refreshed like a rule match. ``asr_match``
# MUST be present or recovered rows accumulate as stale duplicates on rescan (the
# re-insert is ON CONFLICT DO NOTHING, failing silently).
SCAN_DETECTION_METHODS: frozenset[DetectionMethod] = frozenset(
    {DetectionMethod.RULE_MATCH, DetectionMethod.ASR_MATCH}
)

# ALIAS-LINKABLE: the methods that may carry an ``alias_id``. Only ``rule_match``
# — an ASR-error form is not a name, so it links to no alias, and the
# EntityMention validator forbids ``alias_id`` on any other method. The alias
# backfill-linking and alias-coverage-deletion queries scope to this set. It
# deliberately EXCLUDES ``asr_match``: widening it (e.g. a careless "consistency"
# sweep of every ``rule_match`` literal) would try to alias-link rows the model
# rejects.
ALIAS_LINKABLE_DETECTION_METHODS: frozenset[DetectionMethod] = frozenset(
    {DetectionMethod.RULE_MATCH}
)

# NAME-EXEMPT: detection methods whose rows qualify as a real entity->video
# association WITHOUT their text folding to one of the entity's visible names.
# ``manual`` is hand-asserted (no text anchor at all); ``asr_match`` is a recovered
# ASR-error form whose text is a garble by construction (the collision-subtraction
# guarantees it never folds to a name) but whose provenance vouches for it (gated,
# theft-reviewed, precision-audited). Every other method's rows qualify only by a
# visible-name match. This is the method arm of the ONE shared qualification
# predicate every association surface reads, so a recovered mention counts on all
# surfaces or none (#262). Qualification ("is this mention real?") is separate from
# display ("is its text a name?"): these rows still DISPLAY their entity's
# canonical name, with the stored garble available as detail.
NAME_EXEMPT_DETECTION_METHODS: frozenset[DetectionMethod] = frozenset(
    {DetectionMethod.MANUAL, DetectionMethod.ASR_MATCH}
)


class GapKind(str, Enum):
    """How a speaker stumbled inside a name the disfluency-gap matcher found (Feature 122).

    A stumbled mention records two independent facts. ``detection_method`` says which
    form matched (one of the entity's names, or a registered ASR-error form); its
    ``gap_kinds`` say how it was spoken. A fluent mention has no kinds.

    The matcher allows one interruption between each pair of adjacent name words and
    classifies it by the first test that admits it, in this order:

    1. ``FILLER``: a listed filler word or phrase for the transcript's language.
    2. ``FALSE_START``: a prefix (two or more characters) of the next name word.
    3. ``REPEAT``: a repeat of the previous name word.

    A name of three or more words can carry gaps of different kinds, and its mention
    records every kind it used.

    A kind counts only when it is in ``ADMITTED_GAP_KINDS``, applied at detection and at
    counting alike. Detection does not emit a stumble with a non-admitted kind, so the
    clean name inside it is found instead (C2); the counting rules do not count a stored
    one. The set is decided by a precision review and changes only with a release.
    Revoking a kind is a release, then ``entities repair-mentions`` (transcripts: it
    moves each row of that kind back to its clean name), then a title and description
    ``scan --full``. Admitting one later is a release, then a ``scan --full`` before any
    incremental scan, which would otherwise record the stumble beside the clean name
    already stored.
    """

    REPEAT = "repeat"
    FILLER = "filler"
    FALSE_START = "false_start"


# Read only through the two functions below, so tests can set it and a guard can
# count every place that decides admission. Decided by the Feature 122 precision
# review (2026-12-01): filler 97/97, false start 25/25 (every row reviewed), repeat
# 49/50 (a seeded sample), each at or above the 98% bar.
ADMITTED_GAP_KINDS: frozenset[GapKind] = frozenset(
    {GapKind.FILLER, GapKind.FALSE_START, GapKind.REPEAT}
)


def gap_kinds_admitted(kinds: Iterable[GapKind | str]) -> bool:
    """Whether every stumble kind in ``kinds`` is admitted (see :class:`GapKind`)."""
    admitted = {kind.value for kind in ADMITTED_GAP_KINDS}
    return all(GapKind(kind).value in admitted for kind in kinds)


def admitted_gap_kind_values() -> list[str]:
    """The admitted stumble kinds as stored values, for the SQL counting rules."""
    return sorted(kind.value for kind in ADMITTED_GAP_KINDS)


class MentionSource(str, Enum):
    """Provenance of an entity association.

    ``TRANSCRIPT``/``TITLE``/``DESCRIPTION`` are the text-anchored mention
    locations. ``MANUAL`` is a hand-asserted association with no text anchor
    (e.g. a face in the thumbnail); it is stored honestly as ``manual`` rather
    than masquerading as a ``transcript`` mention (Feature 066 US4). ``tag``
    associations are labelled at read time by the resolver and never stored
    here.
    """

    TRANSCRIPT = "transcript"
    TITLE = "title"
    DESCRIPTION = "description"
    MANUAL = "manual"


class EvidenceScope(str, Enum):
    """Which mentions qualify toward an entity intersection.

    Expressed over mention **source** only, never detection method (FR-020d).
    ``TRANSCRIPT`` scope means spoken-or-vouched evidence: it retains both
    ``transcript`` mentions and ``manual`` assertions (the highest-trust
    evidence), excluding only title/description bloat. Manual assertions carried
    a false ``transcript`` source until Feature 066 US4 gave them an honest
    ``manual`` one; the intersection query includes both values explicitly (see
    ``_TRANSCRIPT_SCOPE_SOURCES``) so the reclassification does not shed them.

    Named for what it will become, but a graded confidence model MUST arrive as
    a separate parameter rather than as new members here. A confidence
    threshold and a mention source are two dimensions; admitting both into one
    enum is precisely the defect recorded in GitHub #172, where
    ``?source=`` accepts three mention sources, one detection method, and one
    relation that is not a mention at all. The name is stable so saved
    addresses survive (FR-020); the vocabulary stays one-dimensional (FR-020d).
    """

    ANY = "any"
    TRANSCRIPT = "transcript"


class TaskStatus(str, Enum):
    """Status of a background task."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PipelineStepStatus(str, Enum):
    """Status of a pipeline step in the onboarding flow."""

    NOT_STARTED = "not_started"
    AVAILABLE = "available"
    RUNNING = "running"
    COMPLETED = "completed"
    BLOCKED = "blocked"


class OperationType(str, Enum):
    """Types of pipeline operations that can be triggered."""

    SEED_REFERENCE = "seed_reference"
    LOAD_DATA = "load_data"
    ENRICH_METADATA = "enrich_metadata"
    SYNC_TRANSCRIPTS = "sync_transcripts"
    NORMALIZE_TAGS = "normalize_tags"
