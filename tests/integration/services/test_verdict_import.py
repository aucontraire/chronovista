"""The verdict import on a real database (Feature 124, US1; invariants D2 and D3).

Each test writes a placeholder verdicts file to ``tmp_path``, seeds rows with the verdict
factories, commits them, and runs the import through a session scope bound to the test
engine, as the command runs it through ``db_manager.session``. Placeholder ids only (R1).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import chronovista.services.verdict_import_service as svc
from chronovista.db.models import PairVerdict as PairVerdictDB
from chronovista.db.models import RelationshipCandidate as RelationshipCandidateDB
from chronovista.repositories.relationship_candidate_repository import (
    RelationshipCandidateRepository,
)
from tests.factories.named_entity_orm_factory import create_named_entity_db
from tests.factories.relationship_verdict_factory import (
    canonical_pair,
    create_candidate_with_verdict_db,
    create_pair_verdict_db,
    file_provenance,
)

pytestmark = pytest.mark.asyncio

repo = RelationshipCandidateRepository()
_DAY = "2026-11-01"
_AT = datetime(2026, 11, 1, tzinfo=UTC)


def _scope(engine: AsyncEngine) -> svc.SessionScope:
    @asynccontextmanager
    async def scope(read_only: bool = False) -> AsyncIterator[AsyncSession]:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            if read_only:
                await session.execute(text("SET TRANSACTION READ ONLY"))
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise
            if read_only:
                await session.rollback()
            else:
                await session.commit()

    return scope


def _record(
    a: uuid.UUID, b: uuid.UUID, code: str = "R", **extra: Any
) -> dict[str, Any]:
    lo, hi = canonical_pair(a, b)
    return {
        "pair": f"{lo}__{hi}",
        "name_a": "placeholder a",
        "name_b": "placeholder b",
        "verdict": code,
        "source": "placeholder-review",
        "confirmed_by": "placeholder-reviewer",
        "confirmed_at": _DAY,
        **extra,
    }


def _write(path: Path, records: list[dict[str, Any]]) -> Path:
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


async def _entities(session: AsyncSession, n: int) -> list[uuid.UUID]:
    rows = [create_named_entity_db() for _ in range(n)]
    session.add_all(rows)
    await session.flush()
    return [r.id for r in rows]


async def _snapshot(engine: AsyncEngine) -> dict[str, list[tuple[Any, ...]]]:
    """Every verdict column of both homes, for "nothing changed" checks."""
    async with AsyncSession(engine) as s:
        rc = RelationshipCandidateDB
        pv = PairVerdictDB
        cand = await s.execute(
            select(
                rc.entity_a_id,
                rc.entity_b_id,
                rc.review_status,
                rc.reviewed_at,
                rc.provenance,
                rc.updated_at,
            ).order_by(rc.entity_a_id, rc.entity_b_id)
        )
        pair = await s.execute(
            select(
                pv.entity_a_id,
                pv.entity_b_id,
                pv.review_status,
                pv.reviewed_at,
                pv.provenance,
                pv.updated_at,
            ).order_by(pv.entity_a_id, pv.entity_b_id)
        )
        return {
            "candidates": [tuple(r) for r in cand],
            "pairs": [tuple(r) for r in pair],
        }


def _engine(session: AsyncSession) -> AsyncEngine:
    bind = session.bind
    assert isinstance(bind, AsyncEngine)
    return bind


@pytest.fixture
def no_settings_target(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(svc, "target_database", lambda: "test-host:0/test-db")
    yield


async def _mixed_library(
    session: AsyncSession, tmp_path: Path
) -> tuple[Path, dict[str, tuple[uuid.UUID, uuid.UUID]]]:
    """One of each case: unreviewed candidate, same-source candidate, file-set but
    different candidate, and a non-candidate pair."""
    e = await _entities(session, 8)
    unreviewed, same, stale, orphan = (
        (e[0], e[1]),
        (e[2], e[3]),
        (e[4], e[5]),
        (e[6], e[7]),
    )
    same_values = svc.planned_values(
        svc.VerdictFileRecord.model_validate(_record(*same, "T"))
    )
    session.add_all(
        [
            create_candidate_with_verdict_db(
                *unreviewed,
                review_status=None,
                review_taxonomy_version=None,
                reviewed_by=None,
                reviewed_at=None,
                provenance={"N": 1, "channel": "td"},
            ),
            create_candidate_with_verdict_db(
                *same,
                review_status=same_values.review_status,
                reviewed_by=same_values.reviewed_by,
                reviewed_at=same_values.reviewed_at,
                provenance={
                    **same_values.provenance,
                    "migrated_at": "2026-11-12T00:00:00+00:00",
                    "N": 7,
                },
            ),
            create_candidate_with_verdict_db(
                *stale,
                review_status="coincidence",
                provenance=file_provenance("C", origin="placeholder-old", N=9),
            ),
        ]
    )
    await session.commit()
    path = _write(
        tmp_path / "verdicts.jsonl",
        [
            _record(*unreviewed, "R", via="cast:placeholder-work"),
            _record(*same, "T"),
            _record(*stale, "R"),
            _record(
                *orphan,
                "T",
                origin="suggested-agreed",
                reason="r",
                resort="s",
                repaired="p",
                via="v",
            ),
        ],
    )
    pairs = {
        "unreviewed": canonical_pair(*unreviewed),
        "same": canonical_pair(*same),
        "stale": canonical_pair(*stale),
        "orphan": canonical_pair(*orphan),
    }
    return path, pairs


@pytest.mark.usefixtures("no_settings_target")
class TestDryRunAndIdempotence:
    async def test_dry_run_report_equals_the_real_runs_and_writes_nothing(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        path, _ = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        scope = _scope(engine)
        before = await _snapshot(engine)

        dry = await svc.import_verdicts(path, dry_run=True, session_scope=scope)
        assert await _snapshot(engine) == before

        real = await svc.import_verdicts(path, dry_run=False, session_scope=scope)
        assert real == dry
        assert real.candidates.model_dump() == {
            "written": 2,
            "unchanged": 1,
            "skipped": 0,
        }
        assert real.pair_verdicts.model_dump() == {
            "written": 1,
            "unchanged": 0,
            "skipped": 0,
        }
        assert real.written_by_verdict == {
            "co_cast": 1,
            "associated_with": 1,
            "covers": 1,
        }

    async def test_stored_rows_match_the_plan(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        path, pairs = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        await svc.import_verdicts(path, dry_run=False, session_scope=_scope(engine))
        async with AsyncSession(engine) as s:
            rows = {
                (r.entity_a_id, r.entity_b_id): r for r in await repo.all_verdicts(s)
            }
        assert rows[pairs["unreviewed"]].review_status == "co_cast"
        assert rows[pairs["same"]].review_status == "covers"
        assert rows[pairs["stale"]].review_status == "associated_with"
        # every verdict column of each written candidate equals the plan (not only the status)
        for name, code, extra in [
            ("unreviewed", "R", {"via": "cast:placeholder-work"}),
            ("stale", "R", {}),
        ]:
            planned = svc.planned_values(
                svc.VerdictFileRecord.model_validate(
                    _record(*pairs[name], code, **extra)
                )
            )
            row = rows[pairs[name]]
            assert (row.home, row.reviewed_by, row.reviewed_at) == (
                "candidate",
                planned.reviewed_by,
                planned.reviewed_at,
            )
            verdict_keys = {
                k: v
                for k, v in row.provenance.items()
                if k in svc.VERDICT_PROVENANCE_KEYS
            }
            assert verdict_keys == planned.provenance, name
            assert "imported_at" in row.provenance, name
        orphan = rows[pairs["orphan"]]
        assert (orphan.home, orphan.review_status, orphan.reviewed_at) == (
            "pair",
            "covers",
            _AT,
        )
        prov = dict(orphan.provenance)
        assert prov.pop("imported_at")
        assert prov == {
            "verdict_source": "verdicts.jsonl",
            "verdict_code": "T",
            "source": "placeholder-review",
            "confidence": "medium",
            "origin": "suggested-agreed",
            "reason": "r",
            "resort": "s",
            "repaired": "p",
            "via": "v",
            "direction": "unknown",
        }
        # a re-synced candidate keeps its generation keys and loses the stale verdict keys
        stale = rows[pairs["stale"]].provenance
        assert stale["N"] == 9 and "origin" not in stale and "imported_at" in stale

    async def test_a_second_run_changes_nothing(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        path, _ = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        scope = _scope(engine)
        await svc.import_verdicts(path, dry_run=False, session_scope=scope)
        after_first = await _snapshot(engine)

        second = await svc.import_verdicts(path, dry_run=False, session_scope=scope)
        assert second.candidates.model_dump() == {
            "written": 0,
            "unchanged": 3,
            "skipped": 0,
        }
        assert second.pair_verdicts.model_dump() == {
            "written": 0,
            "unchanged": 1,
            "skipped": 0,
        }
        assert second.written_by_verdict == {}
        assert (
            await _snapshot(engine) == after_first
        )  # updated_at, imported_at, migrated_at

    async def test_the_same_source_candidate_keeps_its_migration_stamp(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        path, pairs = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        await svc.import_verdicts(path, dry_run=False, session_scope=_scope(engine))
        async with AsyncSession(engine) as s:
            rows = {
                (r.entity_a_id, r.entity_b_id): r for r in await repo.all_verdicts(s)
            }
        same = rows[pairs["same"]].provenance
        assert same["migrated_at"] == "2026-11-12T00:00:00+00:00"
        assert "imported_at" not in same


@pytest.mark.usefixtures("no_settings_target")
class TestRefusals:
    async def test_a_conflicting_verdict_writes_nothing_in_either_home(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        x, p, q, r = await _entities(db_session, 4)
        db_session.add(
            create_candidate_with_verdict_db(
                x,
                p,
                review_status="coincidence",
                provenance={"verdict_source": "placeholder-other-tool"},
            )
        )
        await db_session.commit()
        path = _write(tmp_path / "v.jsonl", [_record(x, p, "R"), _record(q, r, "C")])
        engine = _engine(db_session)
        before = await _snapshot(engine)

        report = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(engine)
        )
        assert report.conflicts == 1
        assert report.candidates.skipped == 1
        assert await _snapshot(engine) == before

    async def test_a_missing_entity_is_skipped_and_counted(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        (x,) = await _entities(db_session, 1)
        await db_session.commit()
        path = _write(tmp_path / "v.jsonl", [_record(x, uuid.uuid4(), "R")])
        engine = _engine(db_session)
        report = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(engine)
        )
        assert (report.entity_missing, report.pair_verdicts.skipped) == (1, 1)
        assert (await _snapshot(engine))["pairs"] == []

    @pytest.mark.parametrize(
        ("broken", "message"),
        [
            ("not json", "line 2 is not a valid verdict record"),
            ("reversed", "line 2 has a pair not in canonical order"),
            ("bad-pair", "line 2 has a malformed pair"),
            ("bad-code", "line 2 has an unknown verdict code"),
            ("duplicate", "1 pair(s) are listed more than once"),
        ],
    )
    async def test_an_invalid_file_stops_before_writing(
        self, db_session: AsyncSession, tmp_path: Path, broken: str, message: str
    ) -> None:
        x, p, q = await _entities(db_session, 3)
        await db_session.commit()
        good = _record(x, p, "R")
        lo, hi = canonical_pair(x, q)
        second: Any = {
            "not json": "not json",
            "reversed": {**_record(x, q), "pair": f"{hi}__{lo}"},
            "bad-pair": {**_record(x, q), "pair": "not-a-pair"},
            "bad-code": _record(x, q, "Z"),
            "duplicate": good,
        }[broken]
        path = tmp_path / "v.jsonl"
        path.write_text(
            json.dumps(good)
            + "\n"
            + (second if isinstance(second, str) else json.dumps(second)),
            encoding="utf-8",
        )
        engine = _engine(db_session)
        before = await _snapshot(engine)
        with pytest.raises(svc.VerdictImportError) as caught:
            await svc.import_verdicts(path, dry_run=False, session_scope=_scope(engine))
        assert str(caught.value) == message
        assert str(x) not in str(caught.value) and str(p) not in str(caught.value)
        assert await _snapshot(engine) == before

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("confirmed_at", 1730419200),
            ("confirmed_at", "2026-13-01"),
            ("confirmed_by", "x" * 256),
            ("reason", "a\x00b"),
            ("reason", "\ud800"),
        ],
    )
    async def test_unstorable_values_stop_at_validation(
        self, db_session: AsyncSession, tmp_path: Path, field: str, value: Any
    ) -> None:
        x, p = await _entities(db_session, 2)
        await db_session.commit()
        path = _write(tmp_path / "v.jsonl", [{**_record(x, p, "C"), field: value}])
        with pytest.raises(svc.VerdictImportError) as caught:
            await svc.import_verdicts(
                path, dry_run=False, session_scope=_scope(_engine(db_session))
            )
        assert str(caught.value) == "line 1 is not a valid verdict record"

    async def test_a_bom_and_a_line_separator_inside_a_string_are_read(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        x, p = await _entities(db_session, 2)
        await db_session.commit()
        path = tmp_path / "v.jsonl"
        record = {**_record(x, p, "C"), "reason": "one\u2028two"}
        path.write_text(
            "\ufeff" + json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        report = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(_engine(db_session))
        )
        assert report.pair_verdicts.written == 1

    async def test_a_candidate_changed_between_plan_and_write_aborts_the_run(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        path, pairs = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        verdicts = svc.parse_verdicts(path)
        async with AsyncSession(engine, expire_on_commit=False) as s:
            import_plan = await svc.plan(s, verdicts, target="t")
            # another writer judges the planned-as-unreviewed candidate meanwhile
            lo, hi = pairs["unreviewed"]
            await s.execute(
                update(RelationshipCandidateDB)
                .where(
                    RelationshipCandidateDB.entity_a_id == lo,
                    RelationshipCandidateDB.entity_b_id == hi,
                )
                .values(review_status="artifact")
            )
            await s.commit()
        before = await _snapshot(engine)
        async with AsyncSession(engine) as s:
            with pytest.raises(svc.VerdictImportError, match="changed while importing"):
                await svc.apply(s, import_plan)
            await s.rollback()
        assert await _snapshot(engine) == before

    async def test_a_failure_mid_apply_leaves_both_homes_unchanged(
        self, db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path, _ = await _mixed_library(db_session, tmp_path)
        engine = _engine(db_session)
        before = await _snapshot(engine)

        async def _boom(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("injected")

        monkeypatch.setattr(svc._repo, "upsert_pair_verdict", _boom)
        with pytest.raises(RuntimeError, match="injected"):
            await svc.import_verdicts(path, dry_run=False, session_scope=_scope(engine))
        assert await _snapshot(engine) == before


@pytest.mark.usefixtures("no_settings_target")
class TestDownstreamReaders:
    async def test_the_lookup_sees_imported_verdicts_in_both_homes(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        x, p, q = await _entities(db_session, 3)
        db_session.add(
            create_candidate_with_verdict_db(
                x, p, review_status=None, review_taxonomy_version=None
            )
        )
        await db_session.commit()
        path = _write(tmp_path / "v.jsonl", [_record(x, p, "T"), _record(x, q, "C")])
        engine = _engine(db_session)
        await svc.import_verdicts(path, dry_run=False, session_scope=_scope(engine))
        async with AsyncSession(engine) as s:
            assert await repo.review_status_for(s, x, [p, q]) == {
                p: "covers",
                q: "coincidence",
            }
            homes = {
                (r.entity_a_id, r.entity_b_id): r.home
                for r in await repo.all_verdicts(s)
            }
        assert homes == {
            canonical_pair(x, p): "candidate",
            canonical_pair(x, q): "pair",
        }

    async def test_an_existing_second_home_verdict_from_the_file_is_unchanged(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        x, p = await _entities(db_session, 2)
        record = _record(x, p, "C")
        values = svc.planned_values(svc.VerdictFileRecord.model_validate(record))
        db_session.add(
            create_pair_verdict_db(
                x,
                p,
                review_status=values.review_status,
                reviewed_at=values.reviewed_at,
                reviewed_by=values.reviewed_by,
                provenance=values.provenance,
            )
        )
        await db_session.commit()
        path = _write(tmp_path / "v.jsonl", [record])
        report = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(_engine(db_session))
        )
        assert report.pair_verdicts.unchanged == 1


@pytest.mark.usefixtures("no_settings_target")
class TestSecondHomeRewrites:
    """The second home's write paths on a real database (``ON CONFLICT DO UPDATE``)."""

    async def _seed(
        self, session: AsyncSession, *, provenance: dict[str, Any]
    ) -> tuple[uuid.UUID, uuid.UUID]:
        x, p = await _entities(session, 2)
        session.add(
            create_pair_verdict_db(
                x,
                p,
                review_status="coincidence",
                reviewed_by="placeholder-earlier-reviewer",
                reviewed_at=None,
                provenance=provenance,
            )
        )
        await session.commit()
        return canonical_pair(x, p)

    async def _row(self, engine: AsyncEngine, pair: tuple[uuid.UUID, uuid.UUID]) -> Any:
        async with AsyncSession(engine) as s:
            return (
                await s.execute(
                    select(PairVerdictDB).where(
                        PairVerdictDB.entity_a_id == pair[0],
                        PairVerdictDB.entity_b_id == pair[1],
                    )
                )
            ).scalar_one()

    async def test_a_second_home_verdict_this_file_set_is_re_synced(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        """Mutation: drop a column from ``upsert_pair_verdict``'s update set; this goes red."""
        pair = await self._seed(db_session, provenance=file_provenance("C"))
        engine = _engine(db_session)
        before = await self._row(engine, pair)
        path = _write(tmp_path / "v.jsonl", [_record(*pair, "T", origin="reaudited-C")])

        report = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(engine)
        )

        assert report.pair_verdicts.written == 1 and report.conflicts == 0
        after = await self._row(engine, pair)
        planned = svc.planned_values(
            svc.VerdictFileRecord.model_validate(
                _record(*pair, "T", origin="reaudited-C")
            )
        )
        assert (after.review_status, after.reviewed_by, after.reviewed_at) == (
            "covers",
            planned.reviewed_by,
            planned.reviewed_at,
        )
        prov = dict(after.provenance)
        assert prov.pop("imported_at")
        assert prov == planned.provenance
        assert after.id == before.id and after.updated_at > before.updated_at

    async def test_a_second_home_verdict_another_source_set_is_refused(
        self, db_session: AsyncSession, tmp_path: Path
    ) -> None:
        pair = await self._seed(
            db_session, provenance={"verdict_source": "placeholder-other-tool"}
        )
        engine = _engine(db_session)
        path = _write(tmp_path / "v.jsonl", [_record(*pair, "T")])
        before = await _snapshot(engine)

        dry = await svc.import_verdicts(
            path, dry_run=True, session_scope=_scope(engine)
        )
        real = await svc.import_verdicts(
            path, dry_run=False, session_scope=_scope(engine)
        )

        assert real == dry  # D2 holds when the run is refused, too
        assert real.conflicts == 1 and real.pair_verdicts.skipped == 1
        assert await _snapshot(engine) == before


class TestDefaultSessionScope:
    """Without an injected scope the import uses ``db_manager.session(read_only=dry_run)``."""

    async def test_the_command_path_opens_a_read_only_session_for_a_dry_run(
        self,
        db_session: AsyncSession,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        no_settings_target: None,
    ) -> None:
        """Mutation: open the dry run with ``read_only=False``; this goes red."""
        x, p = await _entities(db_session, 2)
        await db_session.commit()
        engine = _engine(db_session)
        opened: list[bool] = []
        inner = _scope(engine)

        @asynccontextmanager
        async def session(read_only: bool = False) -> AsyncIterator[AsyncSession]:
            opened.append(read_only)
            async with inner(read_only=read_only) as s:
                yield s

        monkeypatch.setattr(svc.db_manager, "session", session)
        path = _write(tmp_path / "v.jsonl", [_record(x, p, "C")])
        before = await _snapshot(engine)

        await svc.import_verdicts(path, dry_run=True)
        assert await _snapshot(engine) == before
        await svc.import_verdicts(path, dry_run=False)

        assert opened == [True, False]
