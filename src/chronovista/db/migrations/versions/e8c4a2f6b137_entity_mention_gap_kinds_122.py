"""feat(entity-mentions): record how a stumbled name was spoken (Feature 122)

Adds ``entity_mentions.gap_kinds``, a nullable ``varchar(12)[]``. It records
which kinds of stumble (``repeat``, ``filler``, ``false_start``) sit inside a
mention that matched across a disfluency gap, independent of which form of the
name matched. ``NULL`` means a fluent occurrence. Two CHECK constraints guard
the column:

* ``chk_entity_mention_gap_kinds_valid``: when set, the array is non-empty and
  holds only the three known kinds.
* ``chk_entity_mention_gap_kinds_scan_only``: only scan-produced mentions
  (``rule_match`` or ``asr_match``) may carry it.

Both constraints are created VALID, which is cheap and safe because every
existing row is ``NULL``. No index is added.

This migration changes no data: no backfill and no default (invariants
register D1: data repairs are operator commands, not migrations). Adding a
nullable column without a default is a catalog-only change, but it takes a
brief ACCESS EXCLUSIVE lock on ``entity_mentions`` (~569K rows) while the
column and the two constraint checks are applied.

Downgrade: refuses to run if any row has ``gap_kinds`` set, because dropping
the column would silently discard that data. Clear or export those rows first.
Otherwise it drops both constraints and the column.

Revision ID: e8c4a2f6b137
Revises: d7b3f1a9e254
Create Date: 2026-11-30

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "e8c4a2f6b137"
down_revision = "d7b3f1a9e254"
branch_labels = None
depends_on = None

_TABLE = "entity_mentions"
_COLUMN = "gap_kinds"
_VALID_CONSTRAINT = "chk_entity_mention_gap_kinds_valid"
_SCAN_ONLY_CONSTRAINT = "chk_entity_mention_gap_kinds_scan_only"
_VALID_CHECK = (
    "gap_kinds IS NULL OR (cardinality(gap_kinds) >= 1 AND gap_kinds "
    "<@ ARRAY['repeat', 'filler', 'false_start']::varchar[])"
)
_SCAN_ONLY_CHECK = (
    "gap_kinds IS NULL OR detection_method IN ('rule_match', 'asr_match')"
)


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(_COLUMN, postgresql.ARRAY(sa.String(length=12)), nullable=True),
    )
    op.create_check_constraint(_VALID_CONSTRAINT, _TABLE, _VALID_CHECK)
    op.create_check_constraint(_SCAN_ONLY_CONSTRAINT, _TABLE, _SCAN_ONLY_CHECK)


def downgrade() -> None:
    bind = op.get_bind()
    populated = bind.execute(
        sa.text("SELECT count(*) FROM entity_mentions WHERE gap_kinds IS NOT NULL")
    ).scalar_one()
    if populated:
        raise RuntimeError(
            f"Refusing to downgrade: {populated} entity_mentions row(s) have "
            "gap_kinds set, and dropping the column would discard them. Clear "
            "or export those values first (UPDATE entity_mentions SET "
            "gap_kinds = NULL WHERE gap_kinds IS NOT NULL), then retry."
        )
    op.drop_constraint(_SCAN_ONLY_CONSTRAINT, _TABLE, type_="check")
    op.drop_constraint(_VALID_CONSTRAINT, _TABLE, type_="check")
    op.drop_column(_TABLE, _COLUMN)
