"""
Novel-relationship candidate generator (Feature 107).

Computes pairs of existing library entities that co-occur strongly on the
title+description channel (lift >= 5 AND support >= 5) with no typed Wikidata tie,
and persists them as a read-only, lift-ranked queue. The heavy logic
(:func:`compute_candidates`) is a pure function over already-loaded rows, so the
measured contracts can be unit-tested and mutation-verified without a database.

Measured contracts carried here (see specs/107 research + notes 016/018):
- **No support floor** beyond ``support >= 5``: the minimum-support/high-lift cell
  is the highest-precision cell (variance, not bias). Never add a floor here.
- **Four-arm novelty filter**, all required: direct edge over the full ``RELATIONS``
  set (derived, never a hand list), shared co-membership (5 tie fields, hub-capped),
  shared attribute referent ``{country, place_of_birth, headquarters}`` (hub-capped,
  load-bearing: removes ~24% false person-place novelty), and the inbound-holder arm
  -- a third entity (work/org/event) naming both endpoints via a person-targeted field,
  so the pair is 2-hop-derivable through it (e.g. two actors of one film). The first
  three read the pair's own props; the fourth reads a third entity's.
- **Channel = title+description only**; never union channels.
"""

from __future__ import annotations

import itertools
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

from chronovista.config.database import db_manager
from chronovista.models.relationship_candidate import (
    CandidateSignal,
    RelationshipCandidateCreate,
    RelationshipCandidateSignalCreate,
)
from chronovista.repositories.entity_pair_proximity_repository import (
    EntityPairProximityRepository,
)
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)
from chronovista.services.verdict_import_service import (
    PromotionReport,
    promote_pair_verdicts,
)
from chronovista.services.wikidata_properties import RELATIONS

# Bump when the novelty filter or the lift metric changes, so a row's provenance
# records which generator produced it (a lift is uninterpretable without this).
GENERATOR_VERSION = "109.0"

CHANNEL = "title_description"
CHANNEL_SOURCES: tuple[str, ...] = ("title", "description")

# Feature 116: the transcript channel. A transcript candidate has NO lift — it ranks by
# SUPPORT (shared-video count, the same unit the title/description channel's support holds, so
# cross-signal calibration is definable; cdwa review 2026-11-21). close30 is display-time
# evidence (FR-022a), never the ranking key.
TRANSCRIPT_CHANNEL = "transcript"

# Novelty-filter field sets. The direct-edge arm uses the full RELATIONS set
# (single source — never enumerate). Co-membership uses the 5 measured tie fields;
# the attribute arm uses these three (includes headquarters, the org analogue of
# place_of_birth — matching the calibrated filter).
_RELATION_FIELDS: frozenset[str] = frozenset(RELATIONS.values())
TIE_FIELDS: tuple[str, ...] = (
    "educated_at",
    "employer",
    "member_of",
    "political_party",
    "position_held",
)
ATTR_FIELDS: tuple[str, ...] = ("country", "place_of_birth", "headquarters")
HUB_CAP = 20

# Inbound-holder arm (the 4th novelty arm). The other three read the PAIR's own props; this
# reads a THIRD entity's: a holder (work/org/event/document) that NAMES both endpoints via a
# person-targeted field, so the pair is 2-hop-derivable through it (e.g. two actors of one
# film) and not genuinely novel. Restricted to person-targeted fields so cross-field unioning
# stays type-coherent; person->org fields (employer/educated_at, the TIE_FIELDS) are excluded
# -- their inbound projection is a separate org<->org claim, not person co-participation.
_INBOUND_HELD_FIELDS: frozenset[str] = frozenset(
    {
        "cast_member",
        "director",
        "producer",
        "screenwriter",
        "composer",
        "executive_producer",
        "director_of_photography",
        "film_editor",
        "film_crew_member",
        "creator",
        "author",
        "narrator",
        "presenter",
        "founder",
        "significant_person",
        "participant",
        "perpetrator",
        "signatory",
    }
)
# A SEPARATE cap from HUB_CAP, deliberately. HUB_CAP bounds EVIDENCE (a shared referent
# dilutes as its group grows); this bounds DERIVABILITY, which does NOT dilute -- a 2-hop
# path through a 30-person cast is as real as one through a pair. Set generous so real
# co-casts are removed; it exists only to bound pathological fan-out if credits are ever
# backfilled. Reusing HUB_CAP (=20) would silently start KEEPING big-cast co-stars.
_INBOUND_HUB_CAP = 200

SUPPORT_MIN = 5
LIFT_MIN = 5.0

# Corroboration counts shared NON-HUB referents over the captured item-valued fields.
# The universe is ``_RELATION_FIELDS | ATTR_FIELDS`` = 106 of the 118 distinct captured
# field names. The 12 omitted (instance_of, occupation, political_ideology,
# political_alignment, religion_or_worldview, languages, ethnic_group, sex_or_gender,
# legal_form, industry, head_position, residence) are NODE ATTRIBUTES: a shared value is
# co-classification, not a relation. They are dropped by this universe's construction,
# NOT by HUB_CAP -- a specific class can have <= HUB_CAP holders yet still be relationally
# meaningless, so the cap bounds hubs but does not decide semantics (field-level omission
# is a separate, non-derivable mechanism). ``| ATTR_FIELDS`` is load-bearing: country and
# headquarters are not in ``RELATIONS.values()`` (only place_of_birth is in both).
_CORROBORATION_UNIVERSE: frozenset[str] = _RELATION_FIELDS | frozenset(ATTR_FIELDS)

# Fields excluded from corroboration, declared in FIELD-NAME space (the space the set
# actually lives in) so the exclusion operates with no P-number->name translation that
# could drop a value silently. Ships EMPTY: the issue-10 live-probe negatives P5008 ("on
# focus list") and P1343 ("described by source") are NOT captured (absent from RELATIONS
# and WANTED), so they were never excludable and need no mechanism -- recorded here as a
# note, not a dead constant. Because it ships empty, the validation below never fires on
# day one and this looks identical to a dead mechanism; the two-mutation contract guard
# (single-source ``employer`` + multi-source ``country``) is the ONLY artifact proving the
# mechanism is live, so it lands in the same change as this code (Constitution v1.4.0).
CORROBORATION_EXCLUDE_FIELDS: frozenset[str] = frozenset()


def _compute_corroboration_fields(exclude: frozenset[str]) -> frozenset[str]:
    """Corroboration field set = universe minus ``exclude`` (field names).

    Raises ``ValueError`` on an unknown field rather than silently skipping it: a
    non-resolving exclusion is a configuration error, never a no-op.
    """
    unknown = exclude - _CORROBORATION_UNIVERSE
    if unknown:
        raise ValueError(f"unknown corroboration-exclude field(s): {sorted(unknown)}")
    return _CORROBORATION_UNIVERSE - exclude


_CORROBORATION_FIELDS: frozenset[str] = _compute_corroboration_fields(
    CORROBORATION_EXCLUDE_FIELDS
)


def _qids(properties: dict[str, Any], field: str) -> list[str]:
    """QID targets stored for ``field`` on an entity's ``properties`` JSONB, or []."""
    slot = properties.get(field)
    if not isinstance(slot, dict):
        return []
    qids = slot.get("qids")
    return [q for q in qids if isinstance(q, str)] if isinstance(qids, list) else []


def _shared_referent_pairs(
    properties_by_entity: dict[uuid.UUID, dict[str, Any]], fields: tuple[str, ...]
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Canonically-ordered pairs that share a hub-capped referent on any of ``fields``."""
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for field in fields:
        by_ref: dict[str, set[uuid.UUID]] = defaultdict(set)
        for eid, props in properties_by_entity.items():
            for qid in _qids(props, field):
                by_ref[qid].add(eid)
        for members in by_ref.values():
            if 2 <= len(members) <= HUB_CAP:
                for a, b in itertools.combinations(sorted(members), 2):
                    pairs.add((a, b))
    return pairs


def _coheld_pairs(
    properties_by_entity: dict[uuid.UUID, dict[str, Any]],
    entity_of_qid: dict[str, uuid.UUID],
    fields: frozenset[str],
    cap: int,
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Inbound-holder arm: pairs both named by a THIRD entity via any of ``fields``.

    Mirror of :func:`_shared_referent_pairs` (which groups by the referent a pair points
    OUT to); here a holder points IN to both endpoints. Cross-field: a holder's targets are
    unioned across all ``fields`` before pairing, so director<->actor on one film is caught,
    not only actor<->actor -- the holder is the shared work, one claim however each endpoint
    is credited. ``cap`` bounds pathological fan-out (see ``_INBOUND_HUB_CAP``).
    """
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for holder, props in properties_by_entity.items():
        targets: set[uuid.UUID] = set()
        for field in fields:
            targets |= {
                entity_of_qid[q] for q in _qids(props, field) if q in entity_of_qid
            }
        targets.discard(holder)
        if 2 <= len(targets) <= cap:
            for a, b in itertools.combinations(sorted(targets), 2):
                pairs.add((a, b))
    return pairs


class _NoveltyIndex(NamedTuple):
    """The channel-agnostic novelty filter, built once per generation from entity props.

    Novelty is a fact about the *pair's typed ties*, not the channel it co-occurs on, so
    both the title/description and transcript channels share this index (Feature 116). It
    holds the four novelty arms, the typed-eligible set, and the hub-capped corroboration
    referents — everything a per-pair decision needs that is NOT channel co-occurrence.
    """

    properties_by_entity: dict[uuid.UUID, dict[str, Any]]
    entity_of_qid: dict[str, uuid.UUID]
    direct_edges: set[tuple[uuid.UUID, uuid.UUID]]
    shared_tie: set[tuple[uuid.UUID, uuid.UUID]]
    shared_attr: set[tuple[uuid.UUID, uuid.UUID]]
    coheld: set[tuple[uuid.UUID, uuid.UUID]]
    eligible: set[uuid.UUID]
    corroboration_capped: dict[str, set[str]]

    def is_novel(self, a: uuid.UUID, b: uuid.UUID) -> bool:
        """True if the canonically-ordered pair survives all four novelty arms."""
        key = (a, b)
        return not (
            key in self.direct_edges
            or key in self.shared_tie
            or key in self.shared_attr
            or key in self.coheld
        )


def qid_to_entity(
    entity_rows: list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]],
) -> dict[str, uuid.UUID]:
    """``QID -> entity_id`` from ``(entity_id, external_ids, properties)`` rows.

    Rows are taken in entity-id order, so a QID two entities share resolves to the largest id
    holding it. A map built over a few entities agrees with the full-library one only if it
    also reads every entity holding a QID it resolves (:func:`referenced_qids`, Feature 123).
    """
    entity_of_qid: dict[str, uuid.UUID] = {}
    for eid, ext, _props in sorted(entity_rows, key=lambda row: row[0]):
        wd = ext.get("wikidata") if isinstance(ext, dict) else None
        qid = wd.get("id") if isinstance(wd, dict) else None
        if isinstance(qid, str) and qid:
            entity_of_qid[qid] = eid
    return entity_of_qid


def referenced_qids(
    entity_rows: list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]],
) -> set[str]:
    """The rows' own QIDs and every QID their relation fields name.

    A restricted build (Feature 123) must also read every entity holding one of these QIDs, so
    :func:`qid_to_entity` resolves each to the same entity as the full-library build would,
    even when two entities share a QID.
    """
    qids: set[str] = set()
    for _eid, ext, props in entity_rows:
        wd = ext.get("wikidata") if isinstance(ext, dict) else None
        own = wd.get("id") if isinstance(wd, dict) else None
        if isinstance(own, str) and own:
            qids.add(own)
        for field in _RELATION_FIELDS:
            qids.update(_qids(props or {}, field))
    return qids


def direct_relation_pairs(
    properties_by_entity: Mapping[uuid.UUID, dict[str, Any]],
    entity_of_qid: Mapping[str, uuid.UUID],
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Canonical pairs with a direct imported relationship, either direction: THE definition.

    An imported relation field (``RELATIONS``, the home the graph export derives its edges from)
    on one entity naming another library entity's QID. Shared by the candidates' novelty check
    and the graph proximity layer's "No direct imported relationship" filter (Feature 123,
    FR-012), so the two cannot disagree. A pair needs only its two entities' rows.
    """
    pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for eid, props in properties_by_entity.items():
        for field in _RELATION_FIELDS:
            for qid in _qids(props, field):
                target = entity_of_qid.get(qid)
                if target is not None and target != eid:
                    pairs.add((eid, target) if eid < target else (target, eid))
    return pairs


def _build_novelty_index(
    entity_rows: list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]],
) -> _NoveltyIndex:
    """Build the shared novelty filter from ``(entity_id, external_ids, properties)`` rows."""
    properties_by_entity: dict[uuid.UUID, dict[str, Any]] = {
        eid: (props or {}) for eid, _ext, props in entity_rows
    }
    entity_of_qid = qid_to_entity(entity_rows)
    direct_edges = direct_relation_pairs(properties_by_entity, entity_of_qid)
    shared_tie = _shared_referent_pairs(properties_by_entity, TIE_FIELDS)
    shared_attr = _shared_referent_pairs(properties_by_entity, ATTR_FIELDS)
    # 4th arm: a third entity (work/org/event) names both endpoints (inbound-holder).
    coheld = _coheld_pairs(
        properties_by_entity, entity_of_qid, _INBOUND_HELD_FIELDS, _INBOUND_HUB_CAP
    )
    # Hub-capped referents for corroboration (so a shared hub, e.g. the same big
    # country, is not counted as evidence the pair is related).
    corroboration_capped = _capped_referents(
        properties_by_entity, tuple(sorted(_CORROBORATION_FIELDS))
    )

    # Typed-eligible = has >=1 tie/attribute property populated.
    eligible: set[uuid.UUID] = set()
    for eid, props in properties_by_entity.items():
        if any(_qids(props, f) for f in TIE_FIELDS + ATTR_FIELDS):
            eligible.add(eid)

    return _NoveltyIndex(
        properties_by_entity=properties_by_entity,
        entity_of_qid=entity_of_qid,
        direct_edges=direct_edges,
        shared_tie=shared_tie,
        shared_attr=shared_attr,
        coheld=coheld,
        eligible=eligible,
        corroboration_capped=corroboration_capped,
    )


def compute_candidates(
    *,
    mention_rows: list[tuple[uuid.UUID, str]],
    entity_rows: list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]],
    run_id: uuid.UUID,
) -> tuple[list[RelationshipCandidateCreate], int]:
    """Pure core: compute novel-relationship candidates from loaded rows.

    Parameters
    ----------
    mention_rows
        ``(entity_id, video_id)`` for every title/description mention.
    entity_rows
        ``(entity_id, external_ids, properties)`` for every library entity.
    run_id
        The generation-run id, recorded in each candidate's provenance.

    Returns
    -------
    (candidates, channel_video_universe)
        The qualifying novel pairs (canonically ordered, ranked later by lift) and
        ``N`` = the number of videos with >=1 channel mention.
    """
    idx = _build_novelty_index(entity_rows)

    # Co-occurrence over the channel.
    videos_to_entities: dict[str, set[uuid.UUID]] = defaultdict(set)
    for eid, video_id in mention_rows:
        videos_to_entities[video_id].add(eid)
    channel_video_universe = len(videos_to_entities)
    entity_video_count: Counter[uuid.UUID] = Counter()
    for entities in videos_to_entities.values():
        for eid in entities:
            entity_video_count[eid] += 1
    shared: Counter[tuple[uuid.UUID, uuid.UUID]] = Counter()
    for entities in videos_to_entities.values():
        if len(entities) < 2:
            continue
        for a, b in itertools.combinations(sorted(entities), 2):
            shared[(a, b)] += 1

    candidates: list[RelationshipCandidateCreate] = []
    for (a, b), support in shared.items():
        if support < SUPPORT_MIN:
            continue
        if not idx.is_novel(a, b):
            continue
        count_a = entity_video_count[a]
        count_b = entity_video_count[b]
        expected = (
            (count_a * count_b) / channel_video_universe
            if channel_video_universe
            else 0.0
        )
        lift = support / expected if expected else 0.0
        if lift < LIFT_MIN:
            continue

        detail = _corroboration_detail(
            idx.properties_by_entity.get(a, {}),
            idx.properties_by_entity.get(b, {}),
            idx.corroboration_capped,
        )
        candidates.append(
            RelationshipCandidateCreate(
                entity_a_id=a,
                entity_b_id=b,
                channel=CHANNEL,
                shared_video_count=support,
                lift=lift,
                entity_a_video_count=count_a,
                entity_b_video_count=count_b,
                channel_video_universe=channel_video_universe,
                both_typed_eligible=(a in idx.eligible and b in idx.eligible),
                kb_corroboration_count=len(detail),
                kb_corroboration_detail={"fields": detail},
                provenance={
                    "channel": CHANNEL,
                    "N": channel_video_universe,
                    "corpus_size": len(entity_rows),
                    "generator_version": GENERATOR_VERSION,
                    "generated_run_id": str(run_id),
                },
            )
        )
    return candidates, channel_video_universe


class _TranscriptCandidate(NamedTuple):
    """A net-new transcript candidate: the parent to upsert plus the one child-only datum
    (``min_gap_seconds``) the caller needs to build the per-signal child once the parent id
    is known. Everything else the child needs (support, counts, eligibility, corroboration)
    equals the parent's, so it is not duplicated here."""

    parent: RelationshipCandidateCreate
    min_gap_seconds: float


def compute_transcript_candidates(
    *,
    rollup_rows: list[tuple[uuid.UUID, uuid.UUID, int, float]],
    entity_rows: list[tuple[uuid.UUID, dict[str, Any], dict[str, Any]]],
    transcript_video_counts: dict[uuid.UUID, int],
    transcript_universe: int,
    existing_pairs: set[tuple[uuid.UUID, uuid.UUID]],
    run_id: uuid.UUID,
) -> tuple[list[_TranscriptCandidate], list[_TranscriptCandidate], int]:
    """Pure core: transcript-channel candidates from the proximity rollup (Feature 116).

    Reuses the shared novelty filter (:func:`_build_novelty_index`). Unlike the
    title/description channel there is NO lift: a transcript pair ranks by SUPPORT
    (``shared_videos``, FR-019) — the same unit the other channel's support holds, so
    cross-signal calibration stays definable (cdwa 2026-11-21). close30 is NOT used here; it
    is display-time evidence (FR-022a).

    Splits the rollup into two outputs (dual-signal merge, T026b):

    - ``net_new`` — a pair with NO existing parent that passes the novelty filter: the caller
      upserts a transcript parent AND attaches its transcript child.
    - ``existing_children`` — a pair ALREADY present as a parent (any channel, any review state)
      that co-occurs in transcripts: the caller attaches a transcript child to the EXISTING
      parent and MUST NOT touch the parent (its verdict/metrics/channel stand). Novelty is NOT
      re-checked — the pair is already a candidate, so its presence is the ticket; re-filtering
      on drifted KB properties is a reconciliation concern, not this merge's job.

    The novelty filter therefore gates only net-new pairs; a net-new pair it rejects is counted
    in the returned ``dropped`` total (observable, not silently swallowed). Both outputs carry
    the full transcript-signal payload (support, transcript-scoped denominators, hub-capped
    corroboration, provenance); for ``existing_children`` only the pair identity and those child
    fields are used, never the payload's ``channel``. Returns ``(net_new, existing_children,
    dropped)``.
    """
    idx = _build_novelty_index(entity_rows)
    net_new: list[_TranscriptCandidate] = []
    existing_children: list[_TranscriptCandidate] = []
    dropped = 0
    for a, b, shared_videos, min_gap in rollup_rows:
        if shared_videos < SUPPORT_MIN:
            continue
        is_existing = (a, b) in existing_pairs
        if not is_existing and not idx.is_novel(a, b):
            dropped += 1  # net-new pair rejected by the novelty filter (observable)
            continue
        detail = _corroboration_detail(
            idx.properties_by_entity.get(a, {}),
            idx.properties_by_entity.get(b, {}),
            idx.corroboration_capped,
        )
        payload = RelationshipCandidateCreate(
            entity_a_id=a,
            entity_b_id=b,
            channel=TRANSCRIPT_CHANNEL,
            shared_video_count=shared_videos,
            lift=None,  # transcript ranks by support, not lift
            entity_a_video_count=transcript_video_counts.get(a, 0),
            entity_b_video_count=transcript_video_counts.get(b, 0),
            channel_video_universe=transcript_universe,
            both_typed_eligible=(a in idx.eligible and b in idx.eligible),
            kb_corroboration_count=len(detail),
            kb_corroboration_detail={"fields": detail},
            provenance={
                "channel": TRANSCRIPT_CHANNEL,
                "N": transcript_universe,
                "corpus_size": len(entity_rows),
                "generator_version": GENERATOR_VERSION,
                "generated_run_id": str(run_id),
            },
        )
        tc = _TranscriptCandidate(parent=payload, min_gap_seconds=min_gap)
        (existing_children if is_existing else net_new).append(tc)
    return net_new, existing_children, dropped


def _capped_referents(
    properties_by_entity: dict[uuid.UUID, dict[str, Any]], fields: tuple[str, ...]
) -> dict[str, set[str]]:
    """Per field, the referent QIDs shared by a hub-capped (2..HUB_CAP) set of entities.

    A referent shared by more than ``HUB_CAP`` entities (e.g. a large country) is a
    hub, not a specific signal, so it is excluded — the same cap the novelty filter
    applies. This is what keeps corroboration from counting "both from the same big
    country" as evidence the two entities are related.
    """
    capped: dict[str, set[str]] = {}
    for field in fields:
        by_ref: dict[str, set[uuid.UUID]] = defaultdict(set)
        for eid, props in properties_by_entity.items():
            for qid in _qids(props, field):
                by_ref[qid].add(eid)
        capped[field] = {
            q for q, members in by_ref.items() if 2 <= len(members) <= HUB_CAP
        }
    return capped


def _corroboration_detail(
    props_a: dict[str, Any], props_b: dict[str, Any], capped: dict[str, set[str]]
) -> list[str]:
    """Captured fields on which both entities share a NON-HUB referent QID.

    Hub-capped via ``capped`` (built by :func:`_capped_referents`) so a shared hub
    attribute — e.g. the same large country — does NOT register as corroboration: it
    is too generic to indicate the pair is related, which is exactly why the novelty
    filter rejects it too. Without this cap the badge fired on ~hub attributes
    (mostly shared country) for most of the head.
    """
    detail: list[str] = []
    for field in _CORROBORATION_FIELDS:
        shared = set(_qids(props_a, field)) & set(_qids(props_b, field))
        if shared & capped.get(field, set()):
            detail.append(field)
    return sorted(detail)


def _promotion_summary(promotion: PromotionReport) -> dict[str, int]:
    return {
        "verdicts_moved": promotion.moved,
        "verdicts_duplicates_removed": promotion.duplicates_removed,
        "verdicts_left": len(promotion.left),
    }


async def generate_relationship_candidates(*, dry_run: bool = False) -> dict[str, int]:
    """Run a generation: compute, upsert, reconcile stale, record the run.

    Captures ``run_started_at`` BEFORE any upsert so delete-if-absent only removes
    pairs not re-emitted this run. ``dry_run`` rolls back (writes nothing) — the
    session autocommits on scope exit, so dry-run must not commit.
    """
    repo = RelationshipCandidateRepository()
    # Capture BEFORE any upsert so delete-if-absent only removes pairs not
    # re-emitted this run (a pair upserted this run is stamped later than this).
    run_started_at = datetime.now(UTC)
    summary: dict[str, int] = {"written": 0, "removed": 0, "channel_video_universe": 0}

    async with db_manager.session() as session:
        run = await repo.start_run(
            session, channel=CHANNEL, generator_version=GENERATOR_VERSION
        )
        if run is None:
            raise RuntimeError(
                "a relationship-candidate generation is already running for this channel"
            )
        mention_rows = await repo.fetch_cooccurrence_inputs(
            session, sources=CHANNEL_SOURCES
        )
        entity_rows = await repo.fetch_entity_property_rows(session)
        candidates, universe = compute_candidates(
            mention_rows=mention_rows, entity_rows=entity_rows, run_id=run.id
        )
        written = await repo.upsert_many(session, candidates=candidates)
        # Feature 116: maintain the Option-C invariant — every parent carries a per-signal
        # child. Migration A backfilled `title_description` children for parents existing then;
        # the generator MUST keep minting them, or newly-generated parents are childless and
        # vanish under the child-join read (T032) — on the queue the verdicts live on.
        pair_ids = await repo.ids_for_pairs(
            session, pairs=[(c.entity_a_id, c.entity_b_id) for c in candidates]
        )
        td_children = [
            RelationshipCandidateSignalCreate(
                candidate_id=pair_ids[(c.entity_a_id, c.entity_b_id)],
                signal=CandidateSignal.TITLE_DESCRIPTION,
                support=c.shared_video_count,
                lift=c.lift,
                min_gap_seconds=None,
                entity_a_video_count=c.entity_a_video_count,
                entity_b_video_count=c.entity_b_video_count,
                signal_universe=c.channel_video_universe,
                both_typed_eligible=c.both_typed_eligible,
                kb_corroboration_count=c.kb_corroboration_count,
                kb_corroboration_detail=c.kb_corroboration_detail,
                provenance=c.provenance,
            )
            for c in candidates
            if (c.entity_a_id, c.entity_b_id) in pair_ids
        ]
        children_written = await repo.upsert_signals(session, signals=td_children)
        # Empty-run guard: delete-if-absent on an empty/degraded read (no mentions,
        # or zero qualifying candidates) would wipe every unverdicted row. Only
        # reconcile after a genuinely non-empty generation. (Deleting a stale parent
        # cascades to its children via the FK ON DELETE CASCADE.)
        removed = 0
        if mention_rows and candidates:
            removed = await repo.delete_stale(session, run_started_at=run_started_at)
        # #450: a pair this run made a candidate takes its pair verdict, in this transaction.
        promotion = await promote_pair_verdicts(session)
        await repo.finish_run(
            session,
            run_id=run.id,
            status="completed",
            channel_video_universe=universe,
            corpus_size=len(entity_rows),
            candidates_written=written,
            candidates_removed=removed,
        )
        summary = {
            "written": written,
            "children": children_written,
            "removed": removed,
            "channel_video_universe": universe,
            "corpus_size": len(entity_rows),
            **_promotion_summary(promotion),
        }
        # dry_run rolls back EVERYTHING — the run row included — so a trial leaves no
        # trace and no lingering 'running' lock. (On a real exception the session's
        # rollback does the same, so a failed run never leaves a stuck lock.)
        if dry_run:
            await session.rollback()

    return summary


async def generate_transcript_candidates(*, dry_run: bool = False) -> dict[str, int]:
    """Run a TRANSCRIPT-channel generation (Feature 116): compute, then upsert net-new
    parents and attach a transcript child to BOTH net-new and existing parents; record the run.

    **Additive, and verdict-preserving by construction (T026b).** Net-new pairs become
    transcript parents. A pair already present as a parent (any channel, any review state) that
    co-occurs in transcripts is merged as a DUAL signal: a transcript child is attached to the
    existing parent via ``upsert_signals`` (child table only), and the parent is NEVER upserted
    here — so its verdict, metrics and channel stand. This is why reviewed rows pick up transcript
    evidence (free calibration labels) with no risk to the verdict. No delete-if-absent
    reconciliation — ``delete_stale`` is not channel-scoped and would wipe unreviewed
    title/description rows; reconciling stale transcript candidates is deferred. ``dry_run``
    rolls back (writes nothing).
    """
    cand_repo = RelationshipCandidateRepository()
    prox_repo = EntityPairProximityRepository()
    summary: dict[str, int] = {"written": 0, "children": 0, "merged": 0, "dropped": 0}

    async with db_manager.session() as session:
        run = await cand_repo.start_run(
            session, channel=TRANSCRIPT_CHANNEL, generator_version=GENERATOR_VERSION
        )
        if run is None:
            raise RuntimeError(
                "a relationship-candidate generation is already running for this channel"
            )
        rollup_rows = await prox_repo.read_rollup(
            session, min_shared_videos=SUPPORT_MIN
        )
        entity_rows = await cand_repo.fetch_entity_property_rows(session)
        counts, universe = await cand_repo.transcript_entity_video_counts(session)
        existing = await cand_repo.existing_pair_keys(session)
        net_new, existing_children, dropped = compute_transcript_candidates(
            rollup_rows=rollup_rows,
            entity_rows=entity_rows,
            transcript_video_counts=counts,
            transcript_universe=universe,
            existing_pairs=existing,
            run_id=run.id,
        )

        # Net-new pairs become transcript parents. Existing parents are NEVER upserted here —
        # the dual-signal merge attaches their transcript child through upsert_signals (child
        # table only) below, so the parent row (verdict/metrics/channel) is untouched (T026b).
        parents = [tc.parent for tc in net_new]
        written = await cand_repo.upsert_many(session, candidates=parents)

        # Attach a transcript child to BOTH populations: net-new parents (just inserted) and
        # existing parents (already present). ids_for_pairs resolves each; upsert_signals is
        # ON CONFLICT (candidate_id, signal), so a re-run updates the child idempotently.
        merge_src = net_new + existing_children
        pair_ids = await cand_repo.ids_for_pairs(
            session,
            pairs=[(tc.parent.entity_a_id, tc.parent.entity_b_id) for tc in merge_src],
        )
        children: list[RelationshipCandidateSignalCreate] = []
        for tc in merge_src:
            cid = pair_ids.get((tc.parent.entity_a_id, tc.parent.entity_b_id))
            if cid is None:
                continue  # defensive; every pair here is, or was just made, a parent
            children.append(
                RelationshipCandidateSignalCreate(
                    candidate_id=cid,
                    signal=CandidateSignal.TRANSCRIPT,
                    support=tc.parent.shared_video_count,
                    lift=None,
                    min_gap_seconds=tc.min_gap_seconds,
                    entity_a_video_count=tc.parent.entity_a_video_count,
                    entity_b_video_count=tc.parent.entity_b_video_count,
                    signal_universe=tc.parent.channel_video_universe,
                    both_typed_eligible=tc.parent.both_typed_eligible,
                    kb_corroboration_count=tc.parent.kb_corroboration_count,
                    kb_corroboration_detail=tc.parent.kb_corroboration_detail,
                    provenance=tc.parent.provenance,
                )
            )
        children_written = await cand_repo.upsert_signals(session, signals=children)
        # #450: a pair this run made a candidate takes its pair verdict, in this transaction.
        promotion = await promote_pair_verdicts(session)

        await cand_repo.finish_run(
            session,
            run_id=run.id,
            status="completed",
            channel_video_universe=universe,
            corpus_size=len(entity_rows),
            candidates_written=written,
            candidates_removed=0,  # additive run — nothing is deleted
        )
        summary = {
            "written": written,  # net-new transcript parents
            "children": children_written,  # transcript children (net-new + merged)
            "merged": len(
                existing_children
            ),  # existing parents given a transcript child
            "dropped": dropped,  # net-new pairs rejected by the novelty filter
            "channel_video_universe": universe,
            "corpus_size": len(entity_rows),
            **_promotion_summary(promotion),
        }
        if dry_run:
            await session.rollback()

    return summary
