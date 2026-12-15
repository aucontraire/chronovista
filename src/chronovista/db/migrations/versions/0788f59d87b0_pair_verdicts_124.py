"""feat(relationships): pair_verdicts table for non-candidate pair verdicts (Feature 124)

Creates ``pair_verdicts``, the second home of review verdicts. Relationship
candidates require ``shared_video_count >= 5`` (``chk_relationship_shared_min``),
so an entity pair below that threshold can never have a candidate row. 47
verdicts exist on such pairs, and this table is where they will be held.
One row per canonically ordered entity pair (``entity_a_id < entity_b_id``).

``review_status`` deliberately has no CHECK constraint: its value set lives
application-side, the same policy as ``relationship_candidates.review_status``.

This migration carries no data: no backfill, no inserts, no updates (invariants
register D1: data changes are operator commands, not migrations, because the app
container runs ``alembic upgrade head`` on every start). Creating the foreign
keys takes a brief SHARE ROW EXCLUSIVE lock on ``named_entities``: reads go on,
writes wait for it, and it waits behind any open write transaction there. The
table is empty, so there is no validation scan.

``idx_pair_verdicts_entity_a`` overlaps the unique constraint's index (same
leading column); it is kept to match ``relationship_candidates``, whose
entity_a index sits beside ``uq_relationship_pair`` the same way.

Revision ID: 0788f59d87b0
Revises: e8c4a2f6b137
Create Date: 2026-12-14

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0788f59d87b0"
down_revision = "e8c4a2f6b137"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pair_verdicts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "entity_a_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("named_entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_b_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("named_entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # No CHECK on review_status: the allowed values are enforced
        # application-side, as for relationship_candidates.review_status.
        sa.Column("review_status", sa.String(30), nullable=False),
        sa.Column("review_taxonomy_version", sa.String(30), nullable=True),
        sa.Column("reviewed_by", sa.String(255), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "provenance",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("entity_a_id", "entity_b_id", name="uq_pair_verdict_pair"),
        sa.CheckConstraint(
            "entity_a_id <> entity_b_id", name="chk_pair_verdict_no_self_pair"
        ),
        sa.CheckConstraint(
            "entity_a_id < entity_b_id", name="chk_pair_verdict_canonical_order"
        ),
    )
    op.create_index("idx_pair_verdicts_entity_a", "pair_verdicts", ["entity_a_id"])
    op.create_index("idx_pair_verdicts_entity_b", "pair_verdicts", ["entity_b_id"])


def downgrade() -> None:
    """Drop the indexes and the ``pair_verdicts`` table, but only while it is empty.

    Once verdicts are imported, the table is their only home, so dropping it would
    lose them. Like ``e8c4a2f6b137``, the downgrade refuses then; export the rows
    (or restore the pre-rollout backup, FR-019) and empty the table first.
    """
    populated = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM pair_verdicts"))
        .scalar_one()
    )
    if populated:
        raise RuntimeError(
            f"Refusing to downgrade: pair_verdicts holds {populated} verdict(s), "
            "which have no other home. Export them first, then empty the table "
            "and retry."
        )
    op.drop_index("idx_pair_verdicts_entity_b", table_name="pair_verdicts")
    op.drop_index("idx_pair_verdicts_entity_a", table_name="pair_verdicts")
    op.drop_table("pair_verdicts")
