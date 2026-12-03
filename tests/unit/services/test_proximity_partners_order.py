"""The proximity layer's order of partners (Feature 123, FR-017, FR-018).

Video recurrence first, then the fixed tie-break: closest gap, case-insensitive name, entity id.
The order is shared by the graph and the companion list, so page 1 of the list is the graph's
partners; a permutation of the input must never change it. Names are placeholders (R1).
"""

from __future__ import annotations

import uuid

from hypothesis import given, settings
from hypothesis import strategies as st

from chronovista.models.connection_evidence import ProximityPartner
from chronovista.services.proximity_service import order_partners


def _partner(
    name: str, videos: int, gap: float, entity_id: uuid.UUID | None = None
) -> ProximityPartner:
    entity_id = entity_id or uuid.uuid4()
    return ProximityPartner(
        entity_id=entity_id,
        name=name,
        entity_type="person",
        node_key=f"entity:{entity_id}",
        video_count=videos,
        closest_gap_seconds=gap,
    )


def test_more_videos_come_first() -> None:
    ordered = order_partners(
        [_partner("Ilsa Varga", 1, 0.5), _partner("Lin Ashby", 3, 20.0)]
    )
    assert [p.name for p in ordered] == ["Lin Ashby", "Ilsa Varga"]


def test_ties_break_by_closest_gap_then_name_ignoring_case_then_id() -> None:
    low, high = sorted([uuid.uuid4(), uuid.uuid4()])
    ordered = order_partners(
        [
            _partner("oren pike", 2, 9.0, high),
            _partner("Oren Pike", 2, 9.0, low),
            _partner("Quade Marlowe", 2, 9.0),
            _partner("Harbor Policy", 2, 4.0),
        ]
    )
    assert [(p.name, p.entity_id) for p in ordered][:3] == [
        ("Harbor Policy", ordered[0].entity_id),
        ("Oren Pike", low),
        ("oren pike", high),
    ]
    assert ordered[3].name == "Quade Marlowe"


@settings(deadline=None)
@given(
    st.lists(
        st.tuples(
            st.integers(min_value=1, max_value=4),
            st.sampled_from([0.0, 2.5, 30.0]),
            st.sampled_from(["Ilsa Varga", "ilsa varga", "Lin Ashby"]),
        ),
        min_size=1,
        max_size=8,
    ),
    st.randoms(),
)
def test_any_permutation_of_the_input_gives_the_same_order(
    rows: list[tuple[int, float, str]], rng: object
) -> None:
    partners = [_partner(name, videos, gap) for videos, gap, name in rows]
    shuffled = list(partners)
    rng.shuffle(shuffled)  # type: ignore[attr-defined]
    assert order_partners(shuffled) == order_partners(partners)
