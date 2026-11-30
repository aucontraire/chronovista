"""feat(tags): an alias's normalized form must match its tag's (Feature 121)

Adds a unique constraint on ``canonical_tags (id, normalized_form)`` and a
composite foreign key ``tag_aliases (canonical_tag_id, normalized_form)`` ->
``canonical_tags (id, normalized_form)`` with ``ON DELETE CASCADE``. Together
they make the database refuse an alias whose normalized form differs from its
tag's. The existing single-column foreign key on ``canonical_tag_id`` stays.

The composite foreign key is created NOT VALID. It is enforced for every new or
changed row from the moment it exists, but existing rows are not checked. The
app container runs ``alembic upgrade head`` on every start, and production
holds alias rows whose form differs from their tag's, so a validated key would
fail that start. Validation (``ALTER TABLE ... VALIDATE CONSTRAINT``) is the
last step of ``chronovista tags repair-orphans``, after it has repaired those
rows. NOT VALID is invisible to Alembic autogenerate, so ``alembic check``
reports no drift.

This migration changes no data (invariants register D1: data repairs are
operator commands, not migrations).

Downgrade: drops the foreign key, then the unique constraint it depends on.

Revision ID: d7b3f1a9e254
Revises: c6a2e8d4f193
Create Date: 2026-11-29

"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision = "d7b3f1a9e254"
down_revision = "c6a2e8d4f193"
branch_labels = None
depends_on = None

_UNIQUE = "uq_canonical_tags_id_normalized_form"
_FK = "fk_tag_aliases_tag_form"


def upgrade() -> None:
    # The container runs this on every start and ADD CONSTRAINT ... UNIQUE takes ACCESS
    # EXCLUSIVE on canonical_tags: uncapped, a long transaction there would hang the start
    # and queue every query on the table behind it. Capped, the start fails and restarts.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_unique_constraint(_UNIQUE, "canonical_tags", ["id", "normalized_form"])
    op.create_foreign_key(
        _FK,
        "tag_aliases",
        "canonical_tags",
        ["canonical_tag_id", "normalized_form"],
        ["id", "normalized_form"],
        ondelete="CASCADE",
        postgresql_not_valid=True,
    )


def downgrade() -> None:
    # Dropping the unique constraint takes ACCESS EXCLUSIVE on canonical_tags too: cap the
    # wait so a long transaction there fails the downgrade instead of queueing every query.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(_FK, "tag_aliases", type_="foreignkey")
    op.drop_constraint(_UNIQUE, "canonical_tags", type_="unique")
