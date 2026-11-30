"""Feature 121 migration (``d7b3f1a9e254``): the tag-alias form key, NOT VALID.

The shared integration database is built by ``create_all`` and carries no
``alembic_version``, so, as ``test_proximity_redirect_migration.py`` does, these tests
run the real Alembic CLI against a throwaway database on the same server (never the
production port), migrated to the parent revision, and drop it afterwards.

What production needs from this migration: the container upgrades on every start, and
production holds aliases whose form differs from their tag's. The upgrade must succeed
over them, leave the key unvalidated, and change no row.

Name-free placeholders only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PARENT_REVISION = "c6a2e8d4f193"
_REVISION = "d7b3f1a9e254"
_PROD_PORT = 5435


def _server_url() -> Any:
    raw = os.getenv(
        "DATABASE_INTEGRATION_URL",
        os.getenv(
            "CHRONOVISTA_INTEGRATION_DB_URL",
            "postgresql+asyncpg://dev_user:dev_password@localhost:5434/"
            "chronovista_integration_test",
        ),
    )
    url = make_url(raw).set(drivername="postgresql")
    assert url.port != _PROD_PORT, "refusing to run migration tests on the prod port"
    return url


def _alembic(url: str, *args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_REPO_ROOT,
        env={**os.environ, "DATABASE_URL": url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def scratch() -> Iterator[tuple[str, Engine]]:
    """A scratch database at the parent revision, holding one mismatched alias."""
    server = _server_url()
    name = f"chronovista_mig121_{uuid.uuid4().hex[:10]}"
    admin = create_engine(server.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = server.set(database=name).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        _alembic(url, "upgrade", _PARENT_REVISION)
        tag = uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO canonical_tags (id, canonical_form, normalized_form) "
                    "VALUES (:id, 'Echo Kwux', 'echo kwux')"
                ),
                {"id": tag},
            )
            conn.execute(
                text(
                    "INSERT INTO tag_aliases (id, raw_form, normalized_form, "
                    "canonical_tag_id) VALUES (:id, 'Echo Kwux', 'echo kwux old', :tag)"
                ),
                {"id": uuid.uuid4(), "tag": tag},
            )
        yield url, engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _constraints(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint WHERE conname IN "
                "('fk_tag_aliases_tag_form', 'uq_canonical_tags_id_normalized_form')"
            )
        )
        return {row.conname: row.convalidated for row in rows}


def _alias_forms(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(text("SELECT normalized_form FROM tag_aliases")).scalars()
        )


class TestTagAliasFormKeyMigration:
    def test_upgrade_over_a_mismatched_alias_leaves_the_key_unvalidated(
        self, scratch: tuple[str, Engine]
    ) -> None:
        """Mutation: drop ``postgresql_not_valid=True`` from the migration (the upgrade
        fails on the mismatched row)."""
        url, engine = scratch

        _alembic(url, "upgrade", _REVISION)

        assert _constraints(engine) == {
            "fk_tag_aliases_tag_form": False,
            "uq_canonical_tags_id_normalized_form": True,
        }
        assert _alias_forms(engine) == ["echo kwux old"], "the migration changes no row"

    def test_downgrade_then_upgrade_round_trips(
        self, scratch: tuple[str, Engine]
    ) -> None:
        url, engine = scratch
        _alembic(url, "upgrade", _REVISION)

        _alembic(url, "downgrade", _PARENT_REVISION)
        assert _constraints(engine) == {}

        _alembic(url, "upgrade", _REVISION)
        assert _constraints(engine) == {
            "fk_tag_aliases_tag_form": False,
            "uq_canonical_tags_id_normalized_form": True,
        }

    def test_the_unvalidated_key_refuses_a_new_mismatched_alias(
        self, scratch: tuple[str, Engine]
    ) -> None:
        """Mutation: drop the ``create_foreign_key`` call from the migration's upgrade
        (nothing refuses the new row, so this goes red)."""
        url, engine = scratch
        _alembic(url, "upgrade", _REVISION)

        with pytest.raises(IntegrityError):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO tag_aliases (id, raw_form, normalized_form, "
                        "canonical_tag_id) SELECT :id, 'Echo Kwux Two', 'echo kwux new', "
                        "id FROM canonical_tags"
                    ),
                    {"id": uuid.uuid4()},
                )

        assert _alias_forms(engine) == ["echo kwux old"], "the old row is untouched"
