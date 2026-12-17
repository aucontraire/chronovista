"""Write a batch of edges and count what landed, for the graph loaders (#455).

Every edge loader (``load_neo4j``, ``load_semantic``, ``load_categories``) matches both
endpoints and then MERGEs. A row whose endpoint is not in the graph matches nothing and
writes nothing: after a partial reload, an entity added since the last full reload has no
``:Entity`` node yet (only ``load_neo4j`` adds them). The loaders used to count the rows they
sent, so their "Wrote" line overstated the edges by the rows dropped.

``write_edges`` appends ``RETURN count(*)`` to the batch query, which counts the rows that
found both endpoints. It is one edge per row because every endpoint is matched on a unique key
(``entityId``, ``Category.name``, ``WikidataItem.qid``), except an ``:Entity`` matched by
``qid``, which is indexed but not unique; two entities sharing a QID would count twice.
A dropped row is a warning, not an error: it is expected after a partial reload.
"""

from __future__ import annotations

from typing import Any


def write_edges(session: Any, cypher: str, rows: list[dict[str, Any]]) -> int:
    """Run one batch and return how many of its rows wrote an edge."""
    record = session.run(f"{cypher} RETURN count(*) AS written", rows=rows).single()
    return int(record["written"])


def report_skipped(sent: int, written: int) -> None:
    """Print how many rows were sent but wrote nothing, when any were."""
    if sent > written:
        print(
            f"  ({sent - written} rows skipped: endpoint not in graph; "
            "a full reload adds the missing nodes)"
        )
