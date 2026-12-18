"""feat(corrections): a revert records the correction it undid (Feature 125)

Adds ``transcript_corrections.reverts_correction_id``, a nullable foreign key to
``transcript_corrections.id`` (``ON DELETE RESTRICT``), a partial unique index so
a correction is undone at most once, and the check constraint
``chk_transcript_corrections_revert_link``: only a revert row carries the link,
and a revert row carries it unless it is a history-repair row.

The check constraint is created NOT VALID. It is enforced for every new or
changed row from the moment it exists, but existing rows are not checked. The
app container runs ``alembic upgrade head`` on every start, and production
holds revert rows written before this column existed, which have no link, so a
validated constraint would fail that start. Those rows are linked by
``chronovista corrections repair-history``, and validating the constraint
(``ALTER TABLE ... VALIDATE CONSTRAINT``) is that command's last step. NOT
VALID is invisible to Alembic autogenerate, so ``alembic check`` reports no
drift.

This migration changes no data (invariants register D1: data repairs are
operator commands, not migrations). The history-repair note literal below is
repeated here on purpose: migrations do not import application code.

Downgrade: drops the check constraint, the index, the foreign key, then the
column.

Revision ID: a3f6c1d82e75
Revises: 0788f59d87b0
Create Date: 2026-12-17

"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "a3f6c1d82e75"
down_revision = "0788f59d87b0"
branch_labels = None
depends_on = None

_TABLE = "transcript_corrections"
_COLUMN = "reverts_correction_id"
_FK = "fk_transcript_corrections_reverts_correction"
_INDEX = "uq_transcript_corrections_reverts_correction"
_CHECK = "chk_transcript_corrections_revert_link"
_CHECK_SQL = (
    "(correction_type <> 'revert' AND reverts_correction_id IS NULL) OR "
    "(correction_type = 'revert' AND "
    "(reverts_correction_id IS NOT NULL OR "
    "correction_note IS NOT DISTINCT FROM 'history-repair (#431)'))"
)
# IS NOT DISTINCT FROM, not ``=``: a revert with no link and no note would make ``=``
# NULL, and Postgres passes a check whose result is NULL.


def upgrade() -> None:
    # The container runs this on every start; cap lock waits so a long
    # transaction on the table fails the start instead of queueing every query.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        _TABLE,
        sa.Column(_COLUMN, postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        _FK,
        _TABLE,
        _TABLE,
        [_COLUMN],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        _INDEX,
        _TABLE,
        [_COLUMN],
        unique=True,
        postgresql_where=sa.text(f"{_COLUMN} IS NOT NULL"),
    )
    op.create_check_constraint(
        _CHECK, _TABLE, sa.text(_CHECK_SQL), postgresql_not_valid=True
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_constraint(_FK, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, _COLUMN)
