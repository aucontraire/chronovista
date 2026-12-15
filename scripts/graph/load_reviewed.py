#!/usr/bin/env python3
"""Load the human-reviewed relationship layer into Neo4j from the library (run AFTER load_neo4j.py).

The library is the one record of the owner's review verdicts (Feature 124, #446). A pair's
verdict lives on its relationship candidate or, for a pair that is not a candidate, in the
second verdict home; ``RelationshipCandidateRepository.all_verdicts()`` reads both by the one
lookup rule. This loader derives the graph's reviewed layer from that read and nothing else,
and never reads verdict storage itself.

  verdict -> edge (``GRAPH_EDGE_FOR_VERDICT`` in models/relationship_candidate.py)
    associated_with -> :ASSOCIATED_WITH
    co_cast         -> :CO_CAST
    covers          -> :COVERS                 (undirected; see DIRECTION below)
    coincidence     -> :REVIEWED_COINCIDENCE   (undirected; carries origin so Connect can
                                                origin-gate its suppression)
    artifact        -> no edge

Each edge carries layer='reviewed' and: verdict, confidence, source, origin, via, reason
(from the verdict's provenance), confirmedBy/confirmedAt (its reviewer and review date), and
sharedVideos/lift (the candidate's current evidence; null for a pair that is not a candidate).
confidence is ``confidence_for_origin(origin)``: medium for 'suggested-agreed', else high.

Every run replaces the layer: inside the serving-state bracket it deletes every reviewed edge
and every orphaned reviewedOnly node, then loads. It then checks parity: the graph's reviewed
edges per type must equal the library's verdicts per kind, mapped (artifact excluded). On a
mismatch it prints both counts per type, exits non-zero and leaves the bracket open, so the
graph stays unservable until a reload passes.

CAVEATS
  * DIRECTION: verdicts are stored per unordered pair (lower entity id first), so COVERS has no
    direction. It is written lower id -> higher id with directed=false.
  * SPARSE NODES: an endpoint the exported graph lacks is MERGEd (ON CREATE SET name,
    reviewedOnly=true) so no edge is lost, and the run reports how many it created.
  * ``load_neo4j.py --wipe`` clears the whole graph; re-run this loader after any full reload.

Postgres target: ``db_target`` (default: the production store; ``--database-url`` to point
elsewhere; a development database needs ``--allow-dev``). Neo4j target: ``neo4j_target``.
Usage:
  python load_reviewed.py --dry-run     # read the library, print the per-type counts; no Neo4j
  python load_reviewed.py               # replace the layer, then check parity
  python load_reviewed.py --high-only   # only confidence='high' edges (origin != 'suggested-agreed')
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Literal

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))  # neo4j_target and db_target live beside this script

import db_target  # noqa: E402  (production-target guard for the library read)
import neo4j_target  # noqa: E402  (shared Neo4j target resolver + remote-write guard)
from pydantic import BaseModel, ConfigDict  # noqa: E402

from chronovista.graph import serving_state  # noqa: E402  (bracket, Feature 113)
from chronovista.models.relationship_candidate import (  # noqa: E402
    GRAPH_EDGE_FOR_VERDICT,
    PairVerdictRow,
    VerdictCategory,
    confidence_for_origin,
)

# Interpolated into Cypher as relationship types, so only these fixed names, never input.
REL_TYPES: frozenset[str] = frozenset(
    edge for edge in GRAPH_EDGE_FOR_VERDICT.values() if edge is not None
)
# Stored per unordered pair with no recorded direction, so written directed=false.
_UNDIRECTED: frozenset[str] = frozenset(
    edge
    for verdict in ("covers", "coincidence")
    if (edge := GRAPH_EDGE_FOR_VERDICT[verdict]) is not None
)


class ReviewedEdge(BaseModel):
    """One reviewed edge's Cypher parameters (keys are the loader's short names)."""

    model_config = ConfigDict(frozen=True)

    a: str
    b: str
    na: str | None
    nb: str | None
    verdict: VerdictCategory
    confidence: Literal["high", "medium"]
    source: str | None
    origin: str | None
    cb: str | None
    ca: str | None
    via: str | None
    reason: str | None
    sv: int | None
    lift: float | None
    directed: bool


class EdgePlan(BaseModel):
    """The edges to write, by type, and the per-type count ``--high-only`` left out."""

    model_config = ConfigDict(frozen=True)

    edges: dict[str, list[ReviewedEdge]]
    skipped_medium: dict[str, int]


class ParityMismatch(BaseModel):
    """One edge type whose graph count differs from the library's."""

    model_config = ConfigDict(frozen=True)

    edge_type: str
    expected: int
    found: int


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def build_edge_rows(
    verdicts: Iterable[PairVerdictRow],
    *,
    high_only: bool,
    names: Mapping[uuid.UUID, str] | None = None,
) -> EdgePlan:
    """The reviewed edges for ``verdicts``, grouped by edge type. Artifact gives no edge.

    ``names`` supplies a node name for an endpoint the graph lacks; an absent name is null.
    """
    names = names or {}
    edges: dict[str, list[ReviewedEdge]] = {}
    skipped: Counter[str] = Counter()
    for v in verdicts:
        status = v.review_status
        edge_type = GRAPH_EDGE_FOR_VERDICT[status]
        if edge_type is None:
            continue
        origin = _text(v.provenance.get("origin"))
        confidence = confidence_for_origin(origin)
        if high_only and confidence != "high":
            skipped[edge_type] += 1
            continue
        edges.setdefault(edge_type, []).append(
            ReviewedEdge(
                a=str(v.entity_a_id),
                b=str(v.entity_b_id),
                na=names.get(v.entity_a_id),
                nb=names.get(v.entity_b_id),
                verdict=status,
                confidence=confidence,
                source=_text(v.provenance.get("source")),
                origin=origin,
                cb=v.reviewed_by,
                ca=v.reviewed_at.date().isoformat() if v.reviewed_at else None,
                via=_text(v.provenance.get("via")),
                reason=_text(v.provenance.get("reason")),
                sv=v.shared_video_count,
                lift=v.lift,
                directed=edge_type not in _UNDIRECTED,
            )
        )
    return EdgePlan(edges=edges, skipped_medium=dict(skipped))


def expected_edge_counts(
    counts: Mapping[VerdictCategory, int],
    *,
    skipped_medium: Mapping[str, int] | None = None,
) -> dict[str, int]:
    """The library's verdict counts mapped to edge types, less what ``--high-only`` skipped.

    Every edge type is a key. Artifact has no edge, so it is not counted.
    """
    expected = dict.fromkeys(sorted(REL_TYPES), 0)
    for verdict, n in counts.items():
        edge_type = GRAPH_EDGE_FOR_VERDICT[verdict]
        if edge_type is not None:
            expected[edge_type] += n
    for edge_type, n in (skipped_medium or {}).items():
        expected[edge_type] -= n
    return expected


def compare_parity(
    found: Mapping[str, int], expected: Mapping[str, int]
) -> list[ParityMismatch]:
    """Every edge type whose found count differs from the expected one; empty means parity.

    A type present on only one side counts as 0 on the other, so an edge of an unexpected type
    in the reviewed layer is a mismatch too.
    """
    return [
        ParityMismatch(
            edge_type=edge_type,
            expected=expected.get(edge_type, 0),
            found=found.get(edge_type, 0),
        )
        for edge_type in sorted(set(found) | set(expected))
        if found.get(edge_type, 0) != expected.get(edge_type, 0)
    ]


def parity_table(found: Mapping[str, int], expected: Mapping[str, int]) -> str:
    """Expected and found counts for every edge type, mismatches marked."""
    lines = [f"  {'type':<22}{'expected':>9}{'found':>8}"]
    for edge_type in sorted(set(found) | set(expected)):
        want, got = expected.get(edge_type, 0), found.get(edge_type, 0)
        mark = "" if want == got else "   <- differs"
        lines.append(f"  {edge_type:<22}{want:>9}{got:>8}{mark}")
    return "\n".join(lines)


class LibraryRead(BaseModel):
    """What the loader reads from the library, in one session."""

    model_config = ConfigDict(frozen=True)

    verdicts: list[PairVerdictRow]
    counts: dict[VerdictCategory, int]
    names: dict[uuid.UUID, str]
    not_live: int = 0


async def read_library(database_url: str, *, allow_dev: bool) -> LibraryRead:
    """Every verdict, the per-kind counts and the endpoints' names, read-only."""
    db_target.use(database_url, allow_dev=allow_dev)
    from chronovista.config.database import db_manager
    from chronovista.repositories.entity_pair_proximity_repository import (
        EntityPairProximityRepository,
    )
    from chronovista.repositories.named_entity_repository import NamedEntityRepository
    from chronovista.repositories.relationship_candidate_repository import (
        RelationshipCandidateRepository,
    )

    repo = RelationshipCandidateRepository()
    async with db_manager.session(read_only=True) as session:
        # One snapshot, so the rows and the per-kind counts come from the same state.
        await EntityPairProximityRepository.begin_read_snapshot(session)
        verdicts = await repo.all_verdicts(session)
        counts = await repo.verdict_counts(session)
        ids = {i for v in verdicts for i in (v.entity_a_id, v.entity_b_id)}
        entities = NamedEntityRepository()
        summaries = await entities.live_summaries(session, list(ids))
        names = {entity_id: name for entity_id, (name, _type) in summaries.items()}
        # A merged or deprecated endpoint keeps its stored name, so a node the graph lacks
        # is never created blank.
        not_live = ids - names.keys()
        for entity_id in not_live:
            entity = await entities.get(session, entity_id)
            if entity is not None:
                names[entity_id] = entity.canonical_name
    return LibraryRead(
        verdicts=verdicts, counts=counts, names=names, not_live=len(not_live)
    )


def _chunked(
    rows: Sequence[ReviewedEdge], size: int
) -> Iterable[Sequence[ReviewedEdge]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def load_group(session, rel: str, rows: Sequence[ReviewedEdge], batch_size: int) -> int:
    if (
        rel not in REL_TYPES
    ):  # pragma: no cover - build_edge_rows only yields mapped types
        raise ValueError(f"not a reviewed edge type: {rel}")
    cypher = (
        "UNWIND $rows AS r "
        "MERGE (a:Entity {entityId: r.a}) ON CREATE SET a.name = r.na, a.reviewedOnly = true "
        "MERGE (b:Entity {entityId: r.b}) ON CREATE SET b.name = r.nb, b.reviewedOnly = true "
        f"MERGE (a)-[e:{rel}]->(b) "
        "SET e.verdict=r.verdict, e.confidence=r.confidence, e.source=r.source, e.origin=r.origin, "
        "    e.confirmedBy=r.cb, e.confirmedAt=r.ca, e.via=r.via, e.reason=r.reason, "
        "    e.sharedVideos=r.sv, e.lift=r.lift, e.directed=r.directed, e.layer='reviewed'"
    )
    total = 0
    for batch in _chunked(rows, batch_size):
        session.run(cypher, rows=[r.model_dump() for r in batch]).consume()
        total += len(batch)
        print(f"  edges :{rel:<22} +{len(batch):>4}  (total {total})")
    return total


def _reviewed_only_count(session) -> int:
    record = session.run(
        "MATCH (n:Entity {reviewedOnly: true}) RETURN count(n) AS n"
    ).single()
    return int(record["n"]) if record else 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch-size", type=int, default=2000)
    ap.add_argument(
        "--wipe-reviewed",
        action="store_true",
        help="accepted so existing habits and scripts keep working; every run now "
        "replaces the reviewed layer",
    )
    ap.add_argument(
        "--high-only",
        action="store_true",
        help="load only confidence='high' edges (origin != 'suggested-agreed')",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="read the library and print the per-type counts; Neo4j is not touched",
    )
    neo4j_target.add_argument(ap)
    db_target.add_argument(ap)
    args = ap.parse_args(argv)

    # Declared, never inferred (Feature 113): the layer is skipped only when the deployment
    # declares it not expected. When expected, a library with no verdicts fails below.
    if os.environ.get("CHRONO_REVIEWED_EXPECTED", "1") == "0":
        print(
            "Reviewed layer declared NOT expected (CHRONO_REVIEWED_EXPECTED=0) — skipping."
        )
        return 0

    library = asyncio.run(read_library(args.database_url, allow_dev=args.allow_dev))
    if not any(library.counts.values()):
        sys.exit(
            "The reviewed layer is expected, but the library holds no verdicts. "
            "Import them first (chronovista candidates relationships import-verdicts), "
            "or set CHRONO_REVIEWED_EXPECTED=0 if this deployment has none."
        )

    plan = build_edge_rows(
        library.verdicts, high_only=args.high_only, names=library.names
    )
    expected = expected_edge_counts(library.counts, skipped_medium=plan.skipped_medium)
    skipped = sum(plan.skipped_medium.values())
    print(
        f"Library verdicts: {sum(library.counts.values())} "
        f"(artifact {library.counts['artifact']}, no edge)"
        + (f"; {skipped} medium-confidence left out by --high-only" if skipped else "")
    )

    planned = {edge_type: len(rows) for edge_type, rows in plan.edges.items()}
    if not any(planned.values()):
        sys.exit(
            "The reviewed layer is expected, but no verdict maps to an edge"
            + (" at high confidence" if args.high_only else "")
            + ". A declared layer with no edges would leave the graph unservable."
        )
    if compare_parity(planned, expected):
        print(
            "The library's verdict rows and its verdict counts disagree (a write landed "
            "between the two reads?). Nothing was loaded; run again.\n"
            + parity_table(planned, expected)
        )
        return 1

    if args.dry_run:
        print("\n[DRY RUN] Neo4j not touched. Reviewed edges a load would write:")
        for edge_type in sorted(REL_TYPES):
            rows = plan.edges.get(edge_type, [])
            cc = Counter(r.confidence for r in rows)
            no_evidence = sum(1 for r in rows if r.sv is None)
            print(
                f"  :{edge_type:<22}{len(rows):>5}  (high {cc['high']}, medium {cc['medium']}, "
                f"{no_evidence} without candidate evidence)"
            )
        endpoints = {
            e for rows in plan.edges.values() for r in rows for e in (r.a, r.b)
        }
        print(f"\n  distinct entities referenced: {len(endpoints)}")
        print(f"  of them merged or deprecated: {library.not_live}")
        return 0

    uri, user, pw, db_name = neo4j_target.resolve(allow_remote=args.allow_remote)

    from neo4j import GraphDatabase  # lazy: --dry-run needs no driver

    driver = GraphDatabase.driver(uri, auth=(user, pw))
    try:
        driver.verify_connectivity()
        with driver.session(database=db_name) as session:
            meta = session.run(
                "MATCH (m:Meta {id: $id}) RETURN m.bracketDepth AS depth",
                id=serving_state.META_ID,
            ).single()
            standalone = not (meta and meta["depth"])  # not inside reload_all.sh
            serving_state.enter(session)  # bracket this layer (Feature 113)
            session.run(
                "MATCH ()-[r]->() WHERE r.layer = 'reviewed' DELETE r"
            ).consume()
            session.run(
                "MATCH (n:Entity {reviewedOnly: true}) WHERE NOT (n)--() DELETE n"
            ).consume()
            session.run(
                "CREATE INDEX entity_id IF NOT EXISTS FOR (e:Entity) ON (e.entityId)"
            ).consume()
            reviewed_only_before = _reviewed_only_count(session)
            total = 0
            for rel, rows in sorted(plan.edges.items()):
                total += load_group(session, rel, rows, args.batch_size)
            created = _reviewed_only_count(session) - reviewed_only_before
            found = {
                row["t"]: int(row["n"])
                for row in session.run(
                    "MATCH ()-[r]->() WHERE r.layer = 'reviewed' "
                    "RETURN type(r) AS t, count(*) AS n"
                ).data()
            }
            mismatches = compare_parity(found, expected)
            if mismatches:
                print(
                    "\nParity check FAILED: the graph's reviewed edges differ from the "
                    "library's verdicts.\n" + parity_table(found, expected)
                )
                print(
                    "The graph stays marked not servable until a reload passes this check."
                )
                return 1
            # Close the bracket only once parity holds (Feature 113, FR-013).
            serving_state.leave(session)
            after = session.run(
                "MATCH (m:Meta {id: $id}) RETURN m.status AS status, "
                "m.bracketDepth AS depth",
                id=serving_state.META_ID,
            ).single()
        print(f"\nWrote {total} reviewed edges; parity holds.")
        print(parity_table(found, expected))
        print(f"  reviewedOnly nodes created: {created}")
        if standalone and (after is None or after["status"] != "complete"):
            depth = after["depth"] if after else None
            print(
                "\nThe graph is still marked not servable (bracket depth "
                f"{depth}): an earlier failed load left its bracket open. Once the other "
                "layers are known good, close it with: python serving_state_cli.py end"
            )
            return 1
        print("Done.")
    finally:
        driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
