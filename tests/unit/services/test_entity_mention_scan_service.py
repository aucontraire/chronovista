"""
Unit tests for EntityMentionScanService.

Tests service-layer logic using mocked repository, session, and session factory
dependencies. No real database connection is required.

All tests cover:
- Pattern construction with re.escape()
- Entity status filtering (active only)
- Segment processing (empty text skips, short alias warnings)
- Filter parameters (entity_type, video_ids, language_code)
- Batch processing mechanics
- ON CONFLICT skip handling via bulk_create_with_conflict_skip
- Counter updates (skipped in dry-run, applied in live mode)
- Full rescan (delete_by_scope before scan)
- New entities only (zero-mention filter)
- ScanResult field population
- Failed batch handling (counted, scan continues)
- ASR-error alias filtering delegation to repository (Feature 044 T010)

Feature 038 -- Entity Mention Detection (T015)
Feature 044 -- Data Accuracy & Search Reliability (T010)
"""

from __future__ import annotations

import re
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chronovista.repositories.entity_mention_repository import ScanMentionChanges
from chronovista.services.entity_mention_scan_service import _PatternMatcher

# CRITICAL: Module-level asyncio marker ensures async tests run properly
# with coverage tools, avoiding silent test-skipping (see CLAUDE.md).


@pytest.fixture(autouse=True)
def _noop_cross_segment_pass() -> Any:
    """Feature 081: these tests exercise the per-segment scan path in isolation.

    The additive cross-segment pass is covered by its own tests, so no-op it here
    so the mock session isn't asked to satisfy its per-transcript queries.
    """
    with patch(
        "chronovista.services.entity_mention_scan_service."
        "EntityMentionScanService._scan_cross_segment",
        new=AsyncMock(),
    ):
        yield


@pytest.fixture(autouse=True)
def _read_every_segment() -> Any:
    """These tests feed the batches themselves, so the database picks no segments."""
    with patch(
        "chronovista.services.entity_mention_scan_service._MAX_ANCHOR_WORDS", -1
    ):
        yield


@pytest.fixture(autouse=True)
def _no_recorded_non_scan_mentions() -> Any:
    """#426: a full rescan looks up mentions that survive its delete; these tests'
    mocked sessions have none."""
    with patch(
        "chronovista.repositories.entity_mention_repository."
        "EntityMentionRepository.transcript_mention_spans",
        new=AsyncMock(return_value=[]),
    ):
        yield


# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------


def _make_uuid() -> uuid.UUID:
    """Return a fresh UUID4 for test data."""
    return uuid.uuid4()


def _make_entity_row(
    entity_id: uuid.UUID | None = None,
    canonical_name: str = "Aaron",
    entity_type: str = "person",
    status: str = "active",
) -> MagicMock:
    """Create a mock ORM NamedEntity row."""
    row = MagicMock()
    row.id = entity_id or _make_uuid()
    row.canonical_name = canonical_name
    row.entity_type = entity_type
    row.status = status
    return row


def _make_alias_row(
    entity_id: uuid.UUID, alias_name: str, case_sensitive: bool = False
) -> MagicMock:
    """Create a mock ORM EntityAlias row.

    ``case_sensitive`` must be set explicitly: an unset MagicMock attribute is
    truthy, which would quietly make every alias in every test case-sensitive
    and change what the compiled pattern means.
    """
    row = MagicMock()
    row.id = _make_uuid()  # real UUID: the scan records alias provenance (#298)
    row.entity_id = entity_id
    row.alias_name = alias_name
    row.case_sensitive = case_sensitive
    return row


def _make_segment_row(
    seg_id: int = 1,
    video_id: str = "dQw4w9WgXcQ",
    language_code: str = "en",
    start_time: float = 0.0,
    effective_text: str = "Aaron is here today",
) -> MagicMock:
    """Create a mock transcript segment row matching service column access."""
    row = MagicMock()
    row.id = seg_id
    row.video_id = video_id
    row.language_code = language_code
    row.start_time = start_time
    row.effective_text = effective_text
    return row


def _build_service(session_factory: Any) -> Any:
    """Import and construct EntityMentionScanService."""
    from chronovista.services.entity_mention_scan_service import (
        EntityMentionScanService,
    )

    return EntityMentionScanService(session_factory=session_factory)


def _make_session_context_manager(session: AsyncMock) -> MagicMock:
    """Async context manager wrapping the given session."""
    cm = MagicMock()
    cm.__aenter__ = AsyncMock(return_value=session)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


def _make_session_factory(session: AsyncMock) -> MagicMock:
    """Session factory callable that returns the async context manager."""
    factory = MagicMock()
    factory.return_value = _make_session_context_manager(session)
    return factory


def _scalars_execute(values: list[Any]) -> MagicMock:
    """Build a mock execute() result where .scalars().all() returns values."""
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = values
    result_mock = MagicMock()
    result_mock.scalars.return_value = scalars_mock
    result_mock.all.return_value = values  # for .all() direct access
    return result_mock


def _raw_execute(rows: list[Any]) -> MagicMock:
    """Build a mock execute() result where .all() returns rows."""
    result_mock = MagicMock()
    result_mock.all.return_value = rows
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = rows
    result_mock.scalars.return_value = scalars_mock
    return result_mock


# ---------------------------------------------------------------------------
# TestConstructor
# ---------------------------------------------------------------------------


class TestConstructor:
    """Verify that the service stores dependencies correctly."""

    def test_stores_session_factory(self) -> None:
        """Constructor must store the session_factory dependency."""
        from chronovista.repositories.entity_mention_repository import (
            EntityMentionRepository,
        )
        from chronovista.services.entity_mention_scan_service import (
            EntityMentionScanService,
        )

        factory = MagicMock()
        svc = EntityMentionScanService(session_factory=factory)

        assert svc._session_factory is factory
        assert isinstance(svc._mention_repo, EntityMentionRepository)


# ---------------------------------------------------------------------------
# TestPatternConstruction
# ---------------------------------------------------------------------------


class TestPatternConstruction:
    """Verify that re.escape() is applied to entity names and aliases."""

    async def _call_load_patterns(
        self,
        entity_row: MagicMock,
        alias_rows: list[MagicMock],
    ) -> list[Any]:
        """Helper: call _load_entity_patterns directly with mocked session."""
        session = AsyncMock()

        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute(alias_rows)

        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())
        result: list[Any] = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=False
        )
        return result

    async def test_special_chars_are_escaped_cpp(self) -> None:
        """'C++' must produce re.escape('C++') == 'C\\+\\+' in pg_pattern."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="C++")
        patterns = await self._call_load_patterns(entity_row, [])

        assert len(patterns) == 1
        assert re.escape("C++") in patterns[0].pg_pattern

    async def test_special_chars_are_escaped_att(self) -> None:
        """'AT&T' must produce re.escape('AT&T') == 'AT\\&T' in pg_pattern."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="AT&T")
        patterns = await self._call_load_patterns(entity_row, [])

        assert len(patterns) == 1
        assert re.escape("AT&T") in patterns[0].pg_pattern

    async def test_alias_special_chars_are_escaped(self) -> None:
        """Alias names with special chars must also be escaped in pg_pattern."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Python")
        alias_row = _make_alias_row(entity_id=entity_id, alias_name="Python (lang.)")
        patterns = await self._call_load_patterns(entity_row, [alias_row])

        assert len(patterns) == 1
        assert re.escape("Python (lang.)") in patterns[0].pg_pattern

    async def test_canonical_name_included_without_alias(self) -> None:
        """Even with zero aliases, the canonical name appears in alias_names."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Google")
        patterns = await self._call_load_patterns(entity_row, [])

        assert len(patterns) == 1
        assert "Google" in patterns[0].alias_names
        assert re.escape("Google") in patterns[0].pg_pattern

    async def test_multiple_aliases_joined_in_pattern(self) -> None:
        """Multiple alias names are joined with '|' in the pg_pattern."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(
            entity_id=entity_id, canonical_name="Edsger Dijkstra"
        )
        alias1 = _make_alias_row(entity_id=entity_id, alias_name="Dijkstra")
        alias2 = _make_alias_row(entity_id=entity_id, alias_name="Tesla CEO")
        patterns = await self._call_load_patterns(entity_row, [alias1, alias2])

        assert len(patterns) == 1
        pg = patterns[0].pg_pattern
        assert re.escape("Edsger Dijkstra") in pg
        assert re.escape("Dijkstra") in pg
        assert re.escape("Tesla CEO") in pg
        # Joined with "|"
        assert "|" in pg

    async def test_duplicate_alias_not_doubled(self) -> None:
        """If an alias name equals the canonical name, it must appear only once."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Google")
        alias_row = _make_alias_row(entity_id=entity_id, alias_name="Google")
        patterns = await self._call_load_patterns(entity_row, [alias_row])

        assert len(patterns) == 1
        assert patterns[0].alias_names.count("Google") == 1

    # ------------------------------------------------------------------
    # Bug fix: asr_error aliases must be excluded from scan patterns
    # ------------------------------------------------------------------

    async def test_alias_query_no_longer_excludes_asr_error_type_in_sql(self) -> None:
        """The alias query must NOT carry an asr_error exclusion filter (Feature 110).

        Feature 038/044 added ``alias_type != 'asr_error'`` to keep ASR-error forms
        out of scan patterns. Feature 110 relocated those forms to their own store,
        so the name store (``entity_aliases``) can no longer hold one — the guard
        moved into the schema and the per-reader filter is removed. This test
        inspects the compiled SQL of the alias query and confirms the exclusion is
        gone (and would fail if a stale filter were reintroduced).
        """
        from sqlalchemy.dialects import postgresql as pg_dialect

        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Bonaparte")

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())
        await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=False
        )

        # Three execute() calls now: entities, aliases, then the ASR-error
        # multi-word form load (Feature 111 US1b). The alias query is the second.
        assert session.execute.call_count == 3, (
            "Expected three execute() calls: entities, aliases, "
            "and the ASR-error form load"
        )
        alias_stmt = session.execute.call_args_list[1].args[0]
        sql_str = str(
            alias_stmt.compile(
                dialect=pg_dialect.dialect(),  # type: ignore[no-untyped-call]
                compile_kwargs={"literal_binds": True},
            )
        )

        assert "asr_error" not in sql_str, (
            "The alias query must no longer carry an 'asr_error' exclusion "
            f"(Feature 110 moved those forms out of the name store); got: {sql_str[:600]}"
        )

    async def test_non_asr_error_aliases_are_included_as_scan_patterns(self) -> None:
        """Aliases with types other than asr_error must appear in scan patterns.

        The fix must only exclude asr_error aliases; name_variant, abbreviation,
        nickname, translated_name, and former_name aliases must still be returned
        by the alias query and contribute to pg_pattern.
        """
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Napoleon")
        # Simulate DB returning non-ASR-error aliases (after SQL filter is applied)
        name_variant_alias = _make_alias_row(entity_id=entity_id, alias_name="Nap")
        abbreviation_alias = _make_alias_row(entity_id=entity_id, alias_name="NB")

        patterns = await self._call_load_patterns(
            entity_row, [name_variant_alias, abbreviation_alias]
        )

        assert len(patterns) == 1
        pat = patterns[0]
        # Both non-ASR-error aliases must appear in the pattern
        assert (
            "Nap" in pat.alias_names
        ), "name_variant alias 'Nap' must be in alias_names"
        assert "NB" in pat.alias_names, "abbreviation alias 'NB' must be in alias_names"
        assert re.escape("Nap") in pat.pg_pattern
        assert re.escape("NB") in pat.pg_pattern

    async def test_asr_error_alias_not_present_in_pattern_names(self) -> None:
        """When the DB returns only non-ASR-error aliases, no ASR noise forms appear.

        This models the post-fix behaviour: the alias query WHERE clause filters
        out asr_error rows at the database level.  If the DB correctly excludes
        them, the resulting alias_names list must not contain ASR noise forms.

        The test simulates the DB having applied the filter already (returning
        only non-asr_error aliases) and confirms the service builds patterns
        from those aliases only.
        """
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Bonanza")
        # Simulates DB returning zero aliases after WHERE alias_type != 'asr_error'
        # filters out the only alias ("Lovelach") which was an asr_error alias
        patterns = await self._call_load_patterns(entity_row, [])

        assert len(patterns) == 1
        pat = patterns[0]
        # Only the canonical name must appear — no ASR noise forms
        assert pat.alias_names == [
            "Bonanza"
        ], f"Expected only canonical name in alias_names; got: {pat.alias_names}"
        # The ASR-error form "Lovelach" must not appear in pg_pattern
        assert "Lovelach" not in pat.pg_pattern


# ---------------------------------------------------------------------------
# TestEntityStatusFiltering
# ---------------------------------------------------------------------------


class TestEntityStatusFiltering:
    """Verify that only 'active' entities are loaded for scanning."""

    async def test_no_patterns_when_no_entities_returned(self) -> None:
        """When entity query returns empty list, scan returns immediately with zero counts."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        from chronovista.services.entity_mention_scan_service import ScanResult

        result = await svc.scan()

        assert isinstance(result, ScanResult)
        assert result.segments_scanned == 0
        assert result.mentions_found == 0
        assert result.unique_entities == 0

    async def test_entity_type_filter_forwarded_to_load(self) -> None:
        """The entity_type parameter must be forwarded to _load_entity_patterns."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        # Entities query returns empty → scan exits early
        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        captured_args: list[Any] = []

        original_load = svc._load_entity_patterns

        async def spy_load(
            s: Any, entity_type: Any, new_entities_only: Any, entity_ids: Any = None
        ) -> Any:
            captured_args.append(
                {
                    "entity_type": entity_type,
                    "new_entities_only": new_entities_only,
                    "entity_ids": entity_ids,
                }
            )
            return await original_load(
                s,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

        with patch.object(svc, "_load_entity_patterns", side_effect=spy_load):
            await svc.scan(entity_type="person")

        assert captured_args[0]["entity_type"] == "person"


# ---------------------------------------------------------------------------
# TestEmptyTextSkip
# ---------------------------------------------------------------------------


class TestEmptyTextSkip:
    """Verify that segments with empty effective_text are skipped."""

    async def test_segment_with_empty_string_produces_no_mention(self) -> None:
        """Segment with effective_text='' must not generate a mention."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Aaron",
            entity_type="person",
            pg_pattern=re.escape("Aaron"),
            alias_names=["Aaron"],
        )

        empty_seg = _make_segment_row(seg_id=1, effective_text="")
        non_empty_seg = _make_segment_row(seg_id=2, effective_text="Aaron was here")

        session = AsyncMock()
        existing_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=existing_result)

        svc = _build_service(MagicMock())

        mentions, skipped, _, _, _ = await svc._scan_batch(
            session,
            batch_rows=[empty_seg, non_empty_seg],
            matcher=_PatternMatcher([pattern]),
            full_rescan=False,
            dry_run=False,
            limit=None,
            current_preview_count=0,
        )

        assert len(mentions) == 1
        assert mentions[0].segment_id == 2

    async def test_segment_with_none_text_produces_no_mention(self) -> None:
        """Segment with effective_text=None must not generate a mention."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Google",
            entity_type="organization",
            pg_pattern=re.escape("Google"),
            alias_names=["Google"],
        )

        none_seg = _make_segment_row(seg_id=10, effective_text="")
        none_seg.effective_text = None

        session = AsyncMock()
        existing_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=existing_result)

        svc = _build_service(MagicMock())

        mentions, _, _, _, _ = await svc._scan_batch(
            session,
            batch_rows=[none_seg],
            matcher=_PatternMatcher([pattern]),
            full_rescan=False,
            dry_run=False,
            limit=None,
            current_preview_count=0,
        )

        assert mentions == []


# ---------------------------------------------------------------------------
# TestZeroAliasHandling
# ---------------------------------------------------------------------------


class TestZeroAliasHandling:
    """Verify that entities with no aliases scan using canonical_name only."""

    async def test_entity_no_aliases_canonical_name_used_for_matching(self) -> None:
        """Zero aliases: segment matching uses canonical name pattern."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Tesla",
            entity_type="organization",
            pg_pattern=re.escape("Tesla"),
            alias_names=["Tesla"],  # only canonical
        )

        seg = _make_segment_row(effective_text="Tesla just announced a new car")

        session = AsyncMock()
        existing_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=existing_result)

        svc = _build_service(MagicMock())

        mentions, _, _, _, _ = await svc._scan_batch(
            session,
            batch_rows=[seg],
            matcher=_PatternMatcher([pattern]),
            full_rescan=False,
            dry_run=False,
            limit=None,
            current_preview_count=0,
        )

        assert len(mentions) == 1
        assert mentions[0].mention_text.lower() == "tesla"

    async def test_entity_no_aliases_has_exactly_one_alias_name(self) -> None:
        """Pattern with zero aliases has exactly one alias_name entry (canonical)."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="SpaceX",
            entity_type="organization",
            pg_pattern=re.escape("SpaceX"),
            alias_names=["SpaceX"],
        )

        assert len(pattern.alias_names) == 1
        assert pattern.alias_names[0] == "SpaceX"


# ---------------------------------------------------------------------------
# TestShortAliasWarning
# ---------------------------------------------------------------------------


class TestShortAliasWarning:
    """Verify that aliases shorter than 3 characters trigger a WARNING log."""

    async def test_short_alias_triggers_warning(self, caplog: Any) -> None:
        """An alias of length 2 must emit a WARNING log."""
        import logging

        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Apple Inc")
        short_alias = _make_alias_row(entity_id=entity_id, alias_name="AI")  # 2 chars

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([short_alias])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())

        with caplog.at_level(
            logging.WARNING, logger="chronovista.services.entity_mention_scan_service"
        ):
            await svc._load_entity_patterns(
                session, entity_type=None, new_entities_only=False
            )

        warning_messages = [
            r.message for r in caplog.records if r.levelno == logging.WARNING
        ]
        assert any(
            "AI" in msg for msg in warning_messages
        ), f"Expected WARNING about 'AI', got: {warning_messages}"

    async def test_single_char_alias_triggers_warning(self, caplog: Any) -> None:
        """An alias of length 1 must also emit a WARNING log."""
        import logging

        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="X Corp")
        short_alias = _make_alias_row(entity_id=entity_id, alias_name="X")  # 1 char

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([short_alias])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())

        with caplog.at_level(
            logging.WARNING, logger="chronovista.services.entity_mention_scan_service"
        ):
            await svc._load_entity_patterns(
                session, entity_type=None, new_entities_only=False
            )

        warning_messages = [
            r.message for r in caplog.records if r.levelno == logging.WARNING
        ]
        assert any("X" in msg for msg in warning_messages)

    async def test_alias_of_length_3_no_warning(self, caplog: Any) -> None:
        """An alias of exactly 3 characters must NOT emit a WARNING."""
        import logging

        entity_id = _make_uuid()
        entity_row = _make_entity_row(
            entity_id=entity_id, canonical_name="International Business Machines"
        )
        ok_alias = _make_alias_row(entity_id=entity_id, alias_name="IBM")  # 3 chars

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([ok_alias])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())

        with caplog.at_level(
            logging.WARNING, logger="chronovista.services.entity_mention_scan_service"
        ):
            await svc._load_entity_patterns(
                session, entity_type=None, new_entities_only=False
            )

        warning_messages = [
            r.message for r in caplog.records if r.levelno == logging.WARNING
        ]
        assert not any("IBM" in msg for msg in warning_messages)


# ---------------------------------------------------------------------------
# TestFilterParameters
# ---------------------------------------------------------------------------


class TestFilterParameters:
    """Verify that entity_type, video_ids, and language_code filters are forwarded."""

    async def test_video_ids_filter_applied_to_fetch(self) -> None:
        """When video_ids is supplied, _fetch_segment_batch must receive it."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id)

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        captured: list[dict[str, Any]] = []

        async def capture_fetch(
            _session: Any,
            video_ids: list[str] | None,
            language_code: str | None,
            batch_size: int,
            after_id: int,
            to_read: object | None,
        ) -> list[Any]:
            captured.append({"video_ids": video_ids, "language_code": language_code})
            return []  # End loop

        with patch.object(svc, "_fetch_segment_batch", side_effect=capture_fetch):
            await svc.scan(video_ids=["abc123defgh"])

        assert captured
        assert captured[0]["video_ids"] == ["abc123defgh"]

    async def test_language_code_filter_applied_to_fetch(self) -> None:
        """When language_code is supplied, _fetch_segment_batch must receive it."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id)

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        captured: list[dict[str, Any]] = []

        async def capture_fetch(
            _session: Any,
            video_ids: list[str] | None,
            language_code: str | None,
            batch_size: int,
            after_id: int,
            to_read: object | None,
        ) -> list[Any]:
            captured.append({"language_code": language_code})
            return []

        with patch.object(svc, "_fetch_segment_batch", side_effect=capture_fetch):
            await svc.scan(language_code="es")

        assert captured
        assert captured[0]["language_code"] == "es"

    async def test_entity_type_forwarded_to_load_patterns(self) -> None:
        """entity_type must be passed to _load_entity_patterns."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        captured: list[dict[str, Any]] = []

        async def spy_load(
            s: Any, entity_type: Any, new_entities_only: Any, entity_ids: Any = None
        ) -> list[Any]:
            captured.append({"entity_type": entity_type})
            return []

        with patch.object(svc, "_load_entity_patterns", side_effect=spy_load):
            await svc.scan(entity_type="organization")

        assert captured[0]["entity_type"] == "organization"


# ---------------------------------------------------------------------------
# TestBatchProcessing
# ---------------------------------------------------------------------------


class TestBatchProcessing:
    """Verify that segments are processed in batch_size chunks."""

    async def test_segments_scanned_accumulates_across_batches(self) -> None:
        """segments_scanned increases by the batch length each iteration."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Foo",
            entity_type="person",
            pg_pattern=re.escape("Foo"),
            alias_names=["Foo"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        batch1 = [
            _make_segment_row(seg_id=i, effective_text="no match here")
            for i in range(3)
        ]
        batch2 = [
            _make_segment_row(seg_id=i + 10, effective_text="no match here")
            for i in range(2)
        ]
        batches = [batch1, batch2, []]
        batch_idx = 0

        async def fetch_batches(
            _session: Any,
            video_ids: Any,
            language_code: Any,
            batch_size: int,
            after_id: int,
            to_read: object | None,
        ) -> list[Any]:
            nonlocal batch_idx
            result = batches[batch_idx] if batch_idx < len(batches) else []
            batch_idx += 1
            return result

        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", side_effect=fetch_batches),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            result = await svc.scan()

        assert result.segments_scanned == 5  # 3 + 2

    async def test_scan_exits_when_batch_empty(self) -> None:
        """Scan must stop when _fetch_segment_batch returns an empty list."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Bar",
            entity_type="person",
            pg_pattern=re.escape("Bar"),
            alias_names=["Bar"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        fetch_calls = 0

        async def one_batch_then_empty(*args: Any, **kwargs: Any) -> list[Any]:
            nonlocal fetch_calls
            fetch_calls += 1
            if fetch_calls == 1:
                return [_make_segment_row()]
            return []

        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", side_effect=one_batch_then_empty),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan()

        assert fetch_calls == 2  # one with data, one empty to stop


# ---------------------------------------------------------------------------
# TestBulkCreateConflictSkip
# ---------------------------------------------------------------------------


class TestBulkCreateConflictSkip:
    """Verify mentions_skipped calculation from bulk_create_with_conflict_skip."""

    async def test_skipped_count_is_batch_minus_inserted(self) -> None:
        """mentions_skipped = len(batch_mentions) - inserted_count."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Aaron",
            entity_type="person",
            pg_pattern=re.escape("Aaron"),
            alias_names=["Aaron"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        # _scan_batch returns 3 EntityMentionCreate objects
        mention_creates = [
            EntityMentionCreate(
                entity_id=entity_id,
                segment_id=i,
                video_id="dQw4w9WgXcQ",
                language_code="en",
                mention_text="Aaron",
                detection_method=DetectionMethod.RULE_MATCH,
                confidence=1.0,
            )
            for i in range(1, 4)
        ]

        # Repository says only 2 were inserted (1 duplicate skipped)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=2)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(
                svc, "_scan_batch", return_value=(mention_creates, 0, [], 0, 0)
            ),
        ):
            result = await svc.scan()

        assert result.mentions_found == 2
        assert result.mentions_skipped == 1  # 3 found - 2 inserted

    async def test_bulk_create_called_with_mention_list(self) -> None:
        """bulk_create_with_conflict_skip must be called with the mention list."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Babel",
            entity_type="work",
            pg_pattern=re.escape("Babel"),
            alias_names=["Babel"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mention = EntityMentionCreate(
            entity_id=entity_id,
            segment_id=5,
            video_id="dQw4w9WgXcQ",
            language_code="en",
            mention_text="Babel",
            detection_method=DetectionMethod.RULE_MATCH,
            confidence=1.0,
        )
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=1)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([mention], 0, [], 0, 0)),
        ):
            await svc.scan()
        svc._mention_repo.bulk_create_with_conflict_skip.assert_called_once()
        call_args = (
            svc._mention_repo.bulk_create_with_conflict_skip.call_args
        )  # Second positional argument is the mentions list
        assert mention in call_args[0][1]

    async def test_bulk_create_not_called_when_no_mentions(self) -> None:
        """When _scan_batch returns zero mentions, bulk_create must not be called."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Nobody",
            entity_type="person",
            pg_pattern=re.escape("Nobody"),
            alias_names=["Nobody"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan()
        svc._mention_repo.bulk_create_with_conflict_skip.assert_not_called()


# ---------------------------------------------------------------------------
# TestCounterUpdate
# ---------------------------------------------------------------------------


class TestCounterUpdate:
    """Verify that update_entity_counters and update_alias_counters are called only in live mode."""

    async def test_update_entity_counters_called_in_live_mode(self) -> None:
        """In live mode with matches, update_entity_counters must be called."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="OpenAI",
            entity_type="organization",
            pg_pattern=re.escape("OpenAI"),
            alias_names=["OpenAI"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mention = EntityMentionCreate(
            entity_id=entity_id,
            segment_id=1,
            video_id="dQw4w9WgXcQ",
            language_code="en",
            mention_text="OpenAI",
            detection_method=DetectionMethod.RULE_MATCH,
            confidence=1.0,
        )
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=1)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([mention], 0, [], 0, 0)),
        ):
            await svc.scan(dry_run=False)
        svc._mention_repo.update_entity_counters.assert_called_once()
        call_args = svc._mention_repo.update_entity_counters.call_args
        assert entity_id in call_args[0][1]
        svc._mention_repo.update_alias_counters.assert_called_once()
        alias_call_args = svc._mention_repo.update_alias_counters.call_args
        assert entity_id in alias_call_args[0][1]

    async def test_update_entity_counters_not_called_in_dry_run(self) -> None:
        """In dry-run mode, update_entity_counters must NOT be called."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="DeepMind",
            entity_type="organization",
            pg_pattern=re.escape("DeepMind"),
            alias_names=["DeepMind"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mention = EntityMentionCreate(
            entity_id=entity_id,
            segment_id=1,
            video_id="dQw4w9WgXcQ",
            language_code="en",
            mention_text="DeepMind",
            detection_method=DetectionMethod.RULE_MATCH,
            confidence=1.0,
        )
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([mention], 0, [], 0, 0)),
        ):
            await svc.scan(dry_run=True)
        svc._mention_repo.update_entity_counters.assert_not_called()
        svc._mention_repo.update_alias_counters.assert_not_called()

    async def test_update_entity_counters_not_called_when_no_matches(self) -> None:
        """When no entities produced mentions, update_entity_counters must not be called."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Phantom",
            entity_type="person",
            pg_pattern=re.escape("Phantom"),
            alias_names=["Phantom"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan(dry_run=False)
        svc._mention_repo.update_entity_counters.assert_not_called()
        svc._mention_repo.update_alias_counters.assert_not_called()

    # ------------------------------------------------------------------
    # T010 — US2: Verify delegation of ASR filtering to repository
    # ------------------------------------------------------------------

    async def test_update_entity_counters_receives_all_matched_entity_ids(
        self,
    ) -> None:
        """The service passes ALL matched entity IDs to update_entity_counters.

        The ASR-error alias filtering is entirely the repository's
        responsibility (Feature 044 T008).  The scan service must pass every
        entity that produced at least one mention row — including those whose
        mentions may later be filtered out by the repository.  This test
        verifies that the service does not pre-filter entity IDs before
        delegating to the repository.
        """
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id_a = _make_uuid()
        entity_id_b = _make_uuid()

        fake_patterns = [
            _EntityPattern(
                entity_id=entity_id_a,
                canonical_name="VisibleEntity",
                entity_type="organization",
                pg_pattern=re.escape("VisibleEntity"),
                alias_names=["VisibleEntity"],
            ),
            _EntityPattern(
                entity_id=entity_id_b,
                canonical_name="ASROnlyEntity",
                entity_type="organization",
                pg_pattern=re.escape("asronlyform"),
                alias_names=["asronlyform"],
            ),
        ]

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        # Two mentions: one for each entity
        mentions = [
            EntityMentionCreate(
                entity_id=entity_id_a,
                segment_id=1,
                video_id="dQw4w9WgXcQ",
                language_code="en",
                mention_text="VisibleEntity",
                detection_method=DetectionMethod.RULE_MATCH,
                confidence=1.0,
            ),
            EntityMentionCreate(
                entity_id=entity_id_b,
                segment_id=2,
                video_id="dQw4w9WgXcQ",
                language_code="en",
                mention_text="asronlyform",
                detection_method=DetectionMethod.RULE_MATCH,
                confidence=1.0,
            ),
        ]

        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=2)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=fake_patterns),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=(mentions, 0, [], 0, 0)),
        ):
            await svc.scan(dry_run=False)

        svc._mention_repo.update_entity_counters.assert_called_once()
        passed_entity_ids = svc._mention_repo.update_entity_counters.call_args[0][1]

        # Both entities (including the ASR-only one) must be passed to the
        # repository so the repository can apply its own ASR filtering.
        assert (
            entity_id_a in passed_entity_ids
        ), "entity_id_a (visible name) must be in the update_entity_counters call"
        assert entity_id_b in passed_entity_ids, (
            "entity_id_b (ASR-alias-only) must also be passed to update_entity_counters "
            "so the repository can zero it out if it has no visible-name mentions"
        )

    async def test_update_entity_counters_not_called_when_zero_inserts(
        self,
    ) -> None:
        """When bulk_create_with_conflict_skip returns 0, counters are not updated.

        If no new mention rows were actually inserted (all were conflicts),
        the scan service must not call update_entity_counters, because the
        matched_entity_ids set will be empty (no new matches contributed).

        This preserves existing behaviour for the no-new-matches path.
        """
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="NoNewMatch",
            entity_type="person",
            pg_pattern=re.escape("NoNewMatch"),
            alias_names=["NoNewMatch"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            # _scan_batch returns empty list → matched_entity_ids stays empty
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan(dry_run=False)

        svc._mention_repo.update_entity_counters.assert_not_called()
        svc._mention_repo.update_alias_counters.assert_not_called()


# ---------------------------------------------------------------------------
# TestDryRunMode
# ---------------------------------------------------------------------------


class TestDryRunMode:
    """Verify that dry-run mode does not write to the database."""

    async def test_dry_run_no_bulk_insert(self) -> None:
        """In dry-run mode, bulk_create_with_conflict_skip must NOT be called."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Anthropic",
            entity_type="organization",
            pg_pattern=re.escape("Anthropic"),
            alias_names=["Anthropic"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mention = EntityMentionCreate(
            entity_id=entity_id,
            segment_id=1,
            video_id="dQw4w9WgXcQ",
            language_code="en",
            mention_text="Anthropic",
            detection_method=DetectionMethod.RULE_MATCH,
            confidence=1.0,
        )
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([mention], 0, [], 0, 0)),
        ):
            result = await svc.scan(dry_run=True)
        svc._mention_repo.bulk_create_with_conflict_skip.assert_not_called()
        assert result.dry_run is True
        assert result.dry_run_matches is not None

    async def test_dry_run_result_flag_set_when_no_entities(self) -> None:
        """dry_run=True must be reflected in result even when no entities match.

        When patterns is empty, scan returns early. dry_run is True but
        dry_run_matches is None (the early-return path skips initialization).
        """
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        result = await svc.scan(dry_run=True)

        assert result.dry_run is True
        # Early-return path: dry_run_matches is None (not initialized)
        assert result.dry_run_matches is None

    async def test_live_mode_dry_run_matches_is_none(self) -> None:
        """In live mode, dry_run_matches must be None."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        result = await svc.scan(dry_run=False)

        assert result.dry_run is False
        assert result.dry_run_matches is None

    async def test_dry_run_populates_preview_data(self) -> None:
        """dry_run_matches must contain preview dicts when matches exist."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Halcyon",
            entity_type="organization",
            pg_pattern=re.escape("Halcyon"),
            alias_names=["Halcyon"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mention = EntityMentionCreate(
            entity_id=entity_id,
            segment_id=1,
            video_id="dQw4w9WgXcQ",
            language_code="en",
            mention_text="Halcyon",
            detection_method=DetectionMethod.RULE_MATCH,
            confidence=1.0,
        )
        preview = {
            "entity_name": "Halcyon",
            "video_id": "dQw4w9WgXcQ",
            "context": "...",
        }

        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(
                svc, "_scan_batch", return_value=([mention], 0, [preview], 0, 0)
            ),
        ):
            result = await svc.scan(dry_run=True)

        assert result.dry_run_matches is not None
        assert len(result.dry_run_matches) == 1
        assert result.dry_run_matches[0]["entity_name"] == "Halcyon"


# ---------------------------------------------------------------------------
# TestFullRescan
# ---------------------------------------------------------------------------


class TestFullRescan:
    """Verify the per-batch, segment-scoped delete under full_rescan (#291)."""

    async def test_full_rescan_deletes_per_batch_by_segment_ids(self) -> None:
        """Full rescan deletes each batch's transcript mentions scoped to that
        batch's segment ids (not a single upfront delete_by_scope)."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Acme",
            entity_type="organization",
            pg_pattern=re.escape("Acme"),
            alias_names=["Acme"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()
        session.rollback = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.delete_by_scope = AsyncMock(return_value=0)
        stale_id = _make_uuid()
        svc._mention_repo.scan_mention_changes = AsyncMock(
            return_value=ScanMentionChanges([stale_id], {entity_id}, set(), [])
        )
        svc._mention_repo.delete_mentions_by_ids = AsyncMock(return_value=1)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()

        seg = MagicMock()
        seg.id = 101
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", AsyncMock(side_effect=[[seg], []])
            ),
            patch.object(svc, "_scan_batch", AsyncMock(return_value=([], 0, [], 0, 0))),
        ):
            await svc.scan(full_rescan=True, dry_run=False)

        # New per-batch delete is used; the old upfront delete_by_scope is not.
        svc._mention_repo.delete_by_scope.assert_not_called()
        assert svc._mention_repo.delete_mentions_by_ids.call_args.args[1] == [stale_id]
        kw = svc._mention_repo.scan_mention_changes.call_args.kwargs
        assert kw["spanning"] is False
        assert kw["segment_ids"] == [101]
        assert entity_id in kw["entity_ids"]
        # The delete-affected entity is recomputed even though it matched nothing.
        svc._mention_repo.update_entity_counters.assert_called()
        assert entity_id in svc._mention_repo.update_entity_counters.call_args.args[1]

    async def test_delete_by_scope_not_called_without_full_rescan(self) -> None:
        """Without full_rescan=True, delete_by_scope must NOT be called."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Meta",
            entity_type="organization",
            pg_pattern=re.escape("Meta"),
            alias_names=["Meta"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.delete_by_scope = AsyncMock(return_value=0)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", return_value=[]),
        ):
            await svc.scan(full_rescan=False)
        svc._mention_repo.delete_by_scope.assert_not_called()

    async def test_delete_by_scope_not_called_in_dry_run_full(self) -> None:
        """Full rescan in dry-run mode must NOT call delete_by_scope."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Nvidia",
            entity_type="organization",
            pg_pattern=re.escape("Nvidia"),
            alias_names=["Nvidia"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.delete_by_scope = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", return_value=[]),
        ):
            await svc.scan(full_rescan=True, dry_run=True)
        svc._mention_repo.delete_by_scope.assert_not_called()


# ---------------------------------------------------------------------------
# TestNewEntitiesOnly
# ---------------------------------------------------------------------------


class TestNewEntitiesOnly:
    """Verify that new_entities_only restricts scanning to zero-mention entities."""

    async def test_get_entities_with_zero_mentions_called(self) -> None:
        """With new_entities_only=True, get_entities_with_zero_mentions must be called."""
        session = AsyncMock()

        svc = _build_service(MagicMock())
        svc._mention_repo.get_entities_with_zero_mentions = AsyncMock(return_value=[])
        result = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=True
        )
        svc._mention_repo.get_entities_with_zero_mentions.assert_called_once_with(
            session, entity_type=None
        )
        assert result == []

    async def test_no_zero_mention_entities_returns_empty(self) -> None:
        """When get_entities_with_zero_mentions returns [], result is empty list."""
        session = AsyncMock()

        svc = _build_service(MagicMock())
        svc._mention_repo.get_entities_with_zero_mentions = AsyncMock(return_value=[])
        result = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=True
        )

        assert result == []

    async def test_entity_type_forwarded_to_zero_mention_query(self) -> None:
        """entity_type must be forwarded to get_entities_with_zero_mentions."""
        session = AsyncMock()

        svc = _build_service(MagicMock())
        svc._mention_repo.get_entities_with_zero_mentions = AsyncMock(return_value=[])
        await svc._load_entity_patterns(
            session, entity_type="person", new_entities_only=True
        )
        svc._mention_repo.get_entities_with_zero_mentions.assert_called_once_with(
            session, entity_type="person"
        )


# ---------------------------------------------------------------------------
# TestScanResult
# ---------------------------------------------------------------------------


class TestScanResult:
    """Verify ScanResult field population."""

    def test_scan_result_defaults(self) -> None:
        """ScanResult must have zero-value defaults for all numeric fields."""
        from chronovista.services.entity_mention_scan_service import ScanResult

        result = ScanResult()
        assert result.segments_scanned == 0
        assert result.mentions_found == 0
        assert result.mentions_skipped == 0
        assert result.unique_entities == 0
        assert result.unique_videos == 0
        assert result.duration_seconds == 0.0
        assert result.dry_run is False
        assert result.failed_batches == 0
        assert result.dry_run_matches is None

    async def test_scan_result_unique_fields_populated(self) -> None:
        """unique_entities and unique_videos must reflect distinct IDs matched."""
        from chronovista.models.entity_mention import EntityMentionCreate
        from chronovista.models.enums import DetectionMethod
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id_1 = _make_uuid()
        entity_id_2 = _make_uuid()

        fake_patterns = [
            _EntityPattern(
                entity_id=entity_id_1,
                canonical_name="Entity1",
                entity_type="person",
                pg_pattern=re.escape("Entity1"),
                alias_names=["Entity1"],
            ),
            _EntityPattern(
                entity_id=entity_id_2,
                canonical_name="Entity2",
                entity_type="person",
                pg_pattern=re.escape("Entity2"),
                alias_names=["Entity2"],
            ),
        ]

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        mentions = [
            EntityMentionCreate(
                entity_id=entity_id_1,
                segment_id=1,
                video_id="dQw4w9WgXcQ",
                language_code="en",
                mention_text="Entity1",
                detection_method=DetectionMethod.RULE_MATCH,
                confidence=1.0,
            ),
            EntityMentionCreate(
                entity_id=entity_id_2,
                segment_id=2,
                video_id="9bZkp7q19f0",
                language_code="en",
                mention_text="Entity2",
                detection_method=DetectionMethod.RULE_MATCH,
                confidence=1.0,
            ),
        ]

        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=2)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=fake_patterns),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=(mentions, 0, [], 0, 0)),
        ):
            result = await svc.scan()

        assert result.unique_entities == 2
        assert result.unique_videos == 2

    async def test_scan_result_duration_non_negative(self) -> None:
        """duration_seconds must be >= 0.0 after any scan."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        result = await svc.scan()

        assert result.duration_seconds >= 0.0

    async def test_scan_result_failed_batches_starts_at_zero(self) -> None:
        """ScanResult.failed_batches must start at zero with no errors."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        result = await svc.scan()

        assert result.failed_batches == 0


# ---------------------------------------------------------------------------
# TestFailedBatchHandling
# ---------------------------------------------------------------------------


class TestFailedBatchHandling:
    """Verify that batch failures are caught, counted, and the scan continues."""

    @pytest.mark.parametrize("method", ["scan", "scan_metadata"])
    @pytest.mark.parametrize(
        ("fetch_errors", "failed_batches", "completed"),
        [(2, 0, True), (3, 1, False)],
        ids=["retry-works", "gives-up"],
    )
    async def test_only_an_abandoned_fetch_is_a_failed_batch(
        self, method: str, fetch_errors: int, failed_batches: int, completed: bool
    ) -> None:
        """A fetch that works on a retry left nothing unscanned."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Waymo",
            entity_type="organization",
            pg_pattern=re.escape("Waymo"),
            alias_names=["Waymo"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        fetch_calls = 0

        async def failing_then_empty(*args: Any, **kwargs: Any) -> list[Any]:
            nonlocal fetch_calls
            fetch_calls += 1
            if fetch_calls <= fetch_errors:
                raise RuntimeError("DB connection timeout")
            return []  # Ends the loop

        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", side_effect=failing_then_empty),
            patch.object(svc, "_fetch_video_batch", side_effect=failing_then_empty),
            patch.object(svc, "_scan_cross_segment"),
        ):
            result = await (
                svc.scan() if method == "scan" else svc.scan_metadata(sources=["title"])
            )

        assert (result.failed_batches, result.completed) == (failed_batches, completed)

    async def test_failed_scan_batch_increments_failed_batches(self) -> None:
        """A _scan_batch exception must increment failed_batches and continue."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Rivian",
            entity_type="organization",
            pg_pattern=re.escape("Rivian"),
            alias_names=["Rivian"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        scan_calls = 0

        async def first_scan_fails(*args: Any, **kwargs: Any) -> Any:
            nonlocal scan_calls
            scan_calls += 1
            if scan_calls == 1:
                raise ValueError("Regex compilation error")
            return [], 0, []

        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", side_effect=first_scan_fails),
        ):
            result = await svc.scan()

        assert result.failed_batches == 1

    async def test_scan_continues_to_next_batch_after_failure(self) -> None:
        """Scan must process subsequent batches after a batch scan failure."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Lucid",
            entity_type="organization",
            pg_pattern=re.escape("Lucid"),
            alias_names=["Lucid"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        fetch_call = 0

        async def two_batches_then_empty(*args: Any, **kwargs: Any) -> list[Any]:
            nonlocal fetch_call
            fetch_call += 1
            if fetch_call == 1:
                return [_make_segment_row(seg_id=1)]
            if fetch_call == 2:
                return [_make_segment_row(seg_id=2)]
            return []

        scan_call = 0

        async def first_fails(*args: Any, **kwargs: Any) -> Any:
            nonlocal scan_call
            scan_call += 1
            if scan_call == 1:
                raise RuntimeError("first batch error")
            return [], 0, [], 0, 0

        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=two_batches_then_empty
            ),
            patch.object(svc, "_scan_batch", side_effect=first_fails),
        ):
            result = await svc.scan()

        assert result.failed_batches == 1
        # Second batch is scanned successfully (segments_scanned counts only successfully fetched)
        assert result.segments_scanned >= 1


# ---------------------------------------------------------------------------
# TestProgressCallback
# ---------------------------------------------------------------------------


class TestProgressCallback:
    """Verify progress_callback is invoked after each batch."""

    async def test_progress_callback_called_per_batch(self) -> None:
        """progress_callback must be called with (segments_scanned, mentions_found)."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Zoom",
            entity_type="organization",
            pg_pattern=re.escape("Zoom"),
            alias_names=["Zoom"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        callback_calls: list[tuple[int, int]] = []

        def callback(scanned: int, found: int) -> None:
            callback_calls.append((scanned, found))

        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", side_effect=[[_make_segment_row()], []]
            ),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan(progress_callback=callback)

        assert len(callback_calls) >= 1
        scanned, found = callback_calls[0]
        assert scanned > 0

    async def test_progress_callback_not_called_when_no_segments(self) -> None:
        """If no segments are fetched, progress_callback must not be called."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Nobody",
            entity_type="person",
            pg_pattern=re.escape("Nobody"),
            alias_names=["Nobody"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        callback_calls: list[tuple[int, int]] = []

        def callback(scanned: int, found: int) -> None:
            callback_calls.append((scanned, found))

        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", return_value=[]),
        ):
            await svc.scan(progress_callback=callback)

        assert len(callback_calls) == 0


# ---------------------------------------------------------------------------
# TestAuditUnregisteredMentions  (T014 — Feature 044, US3)
# ---------------------------------------------------------------------------


def _make_audit_row(
    canonical_name: str,
    entity_id: uuid.UUID,
    mention_text: str,
    segment_count: int,
) -> MagicMock:
    """Create a mock SQLAlchemy Row for audit_unregistered_mentions results.

    The service accesses attributes by name (``row.canonical_name``, etc.),
    so a MagicMock with those attributes set directly is sufficient.
    """
    row = MagicMock()
    row.canonical_name = canonical_name
    row.entity_id = entity_id
    row.mention_text = mention_text
    row.segment_count = segment_count
    return row


class TestAuditUnregisteredMentions:
    """Unit tests for EntityMentionScanService.audit_unregistered_mentions().

    The method opens its own session via ``_session_factory``, executes a
    single compound SELECT, and returns a list of 4-tuples.  These tests mock
    the session and ``session.execute`` to inject canned query results without
    touching the database.

    Covered scenarios
    -----------------
    (a) Returns unmatched mention texts.
    (b) Excludes matches against canonical name (case-insensitive) — the
        query WHERE clause filters them out; simulated by returning no rows
        for those cases.
    (c) Excludes matches against registered aliases (case-insensitive) —
        same mechanism as (b).
    (d) Skips non-active entities — the WHERE clause filters ``status !=
        'active'``; simulated by the query returning nothing for those rows.
    (e) Returns empty list when all mentions match an alias or canonical name.
    (f) Groups by entity and mention_text with correct segment counts.
    """

    # ------------------------------------------------------------------
    # (a) Returns unmatched mention texts
    # ------------------------------------------------------------------

    async def test_returns_unmatched_mention_texts(self) -> None:
        """audit_unregistered_mentions returns rows that have no alias match.

        When the query finds a mention whose text does not match any alias
        or canonical name, the tuple ``(canonical_name, entity_id,
        mention_text, segment_count)`` must appear in the result.
        """
        entity_id = _make_uuid()
        raw_row = _make_audit_row(
            canonical_name="Ada Lovelace",
            entity_id=entity_id,
            mention_text="lovelace",
            segment_count=3,
        )

        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = [raw_row]
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert len(results) == 1
        canonical, eid, text, count = results[0]
        assert canonical == "Ada Lovelace"
        assert eid == entity_id
        assert text == "lovelace"
        assert count == 3

    # ------------------------------------------------------------------
    # (b) Excludes matches against canonical name (case-insensitive)
    # ------------------------------------------------------------------

    async def test_excludes_canonical_name_matches(self) -> None:
        """When mention_text equals canonical_name (any case), no row is returned.

        The SQL WHERE clause ``func.lower(mention_text) !=
        func.lower(canonical_name)`` filters these out before rows reach
        Python.  We simulate this by the mock returning an empty result set,
        matching the real database behavior.
        """
        session = AsyncMock()
        query_result = MagicMock()
        # The query itself excludes canonical-name matches — simulate empty result
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert results == []

    # ------------------------------------------------------------------
    # (c) Excludes matches against registered aliases (case-insensitive)
    # ------------------------------------------------------------------

    async def test_excludes_registered_alias_matches(self) -> None:
        """When mention_text matches an alias (any case), no row is returned.

        The SQL LEFT JOIN on ``EntityAliasDB`` and WHERE
        ``EntityAliasDB.id.is_(None)`` ensures rows with a matching alias
        are filtered out.  Simulated by returning an empty result.
        """
        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert results == []

    # ------------------------------------------------------------------
    # (d) Skips non-active entities
    # ------------------------------------------------------------------

    async def test_skips_non_active_entities(self) -> None:
        """Mentions for inactive entities must not appear in audit results.

        The SQL WHERE clause ``NamedEntityDB.status == 'active'`` removes
        inactive entities before grouping.  Simulated by the mock returning
        an empty result when only inactive entity rows exist.
        """
        session = AsyncMock()
        query_result = MagicMock()
        # Non-active entity's row is filtered by the WHERE clause → empty
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert results == []

    # ------------------------------------------------------------------
    # (e) Returns empty list when all mentions match
    # ------------------------------------------------------------------

    async def test_returns_empty_when_all_mentions_match(self) -> None:
        """When every user-correction mention matches an alias or canonical name,
        the result list must be empty.
        """
        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert results == []
        assert isinstance(results, list)

    # ------------------------------------------------------------------
    # (f) Groups by entity and mention_text with correct segment counts
    # ------------------------------------------------------------------

    async def test_groups_by_entity_and_mention_text_with_segment_count(self) -> None:
        """Multiple unregistered texts for the same entity each appear as
        separate tuples with their own segment_count.
        """
        entity_id_a = _make_uuid()
        entity_id_b = _make_uuid()

        row1 = _make_audit_row("Ada Lovelace", entity_id_a, "lovelace", 5)
        row2 = _make_audit_row("Ada Lovelace", entity_id_a, "ada", 2)
        row3 = _make_audit_row("Alan Turing", entity_id_b, "turing", 8)

        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = [row1, row2, row3]
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert len(results) == 3

        # Verify tuples for Ada Lovelace rows
        ada_rows = [r for r in results if r[0] == "Ada Lovelace"]
        assert len(ada_rows) == 2
        ada_texts = {r[2] for r in ada_rows}
        assert "lovelace" in ada_texts
        assert "ada" in ada_texts

        # Verify segment counts are preserved as returned by the query
        lovelace_row = next(r for r in ada_rows if r[2] == "lovelace")
        assert lovelace_row[3] == 5

        # Verify Alan Turing row
        turing_rows = [r for r in results if r[0] == "Alan Turing"]
        assert len(turing_rows) == 1
        assert turing_rows[0][1] == entity_id_b
        assert turing_rows[0][3] == 8

    async def test_result_tuple_fields_in_correct_order(self) -> None:
        """Each result tuple must be (canonical_name, entity_id, mention_text,
        segment_count) in that field order.
        """
        entity_id = _make_uuid()
        raw_row = _make_audit_row(
            canonical_name="Marie Curie",
            entity_id=entity_id,
            mention_text="curie",
            segment_count=11,
        )

        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = [raw_row]
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert len(results) == 1
        # Positional field verification
        assert results[0][0] == "Marie Curie"  # canonical_name
        assert results[0][1] == entity_id  # entity_id
        assert results[0][2] == "curie"  # mention_text
        assert results[0][3] == 11  # segment_count

    async def test_execute_called_exactly_once(self) -> None:
        """The method must issue exactly one database query per invocation."""
        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        await svc.audit_unregistered_mentions()

        session.execute.assert_called_once()

    async def test_returns_multiple_entities_in_any_order(self) -> None:
        """Multiple distinct entities each appear with their mention text and
        segment_count; ordering is determined by SQL ORDER BY.
        """
        eid1 = _make_uuid()
        eid2 = _make_uuid()

        row1 = _make_audit_row("Bertrand Russell", eid1, "russell", 4)
        row2 = _make_audit_row("Bertrand Russell", eid1, "b. russell", 1)
        row3 = _make_audit_row("Ludwig Wittgenstein", eid2, "wittgenstein", 7)

        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = [row1, row2, row3]
        session.execute = AsyncMock(return_value=query_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        results = await svc.audit_unregistered_mentions()

        assert len(results) == 3
        entity_names = {r[0] for r in results}
        assert "Bertrand Russell" in entity_names
        assert "Ludwig Wittgenstein" in entity_names

    async def test_session_context_manager_entered_and_exited(self) -> None:
        """The method must open and close the session via __aenter__/__aexit__."""
        session = AsyncMock()
        query_result = MagicMock()
        query_result.all.return_value = []
        session.execute = AsyncMock(return_value=query_result)

        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=session)
        cm.__aexit__ = AsyncMock(return_value=False)

        factory = MagicMock(return_value=cm)
        svc = _build_service(factory)

        await svc.audit_unregistered_mentions()

        cm.__aenter__.assert_called_once()
        cm.__aexit__.assert_called_once()


# ---------------------------------------------------------------------------
# TestEntityIdsFilter — Feature 052
# ---------------------------------------------------------------------------


class TestEntityIdsFilter:
    """Verify entity_ids parameter filters entities in _load_entity_patterns()
    and interacts correctly with entity_type (AND semantics).

    Feature 052 — Targeted Entity & Video-Level Mention Scanning.
    """

    # ------------------------------------------------------------------
    # _load_entity_patterns with entity_ids
    # ------------------------------------------------------------------

    async def test_entity_ids_passed_to_load_entity_patterns(self) -> None:
        """scan(entity_ids=[...]) must forward entity_ids to _load_entity_patterns."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        target_id = _make_uuid()
        captured_args: list[dict[str, Any]] = []

        original_load = svc._load_entity_patterns

        async def spy_load(
            s: Any,
            entity_type: Any,
            new_entities_only: Any,
            entity_ids: Any = None,
        ) -> Any:
            captured_args.append(
                {
                    "entity_type": entity_type,
                    "new_entities_only": new_entities_only,
                    "entity_ids": entity_ids,
                }
            )
            return await original_load(
                s,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

        with patch.object(svc, "_load_entity_patterns", side_effect=spy_load):
            await svc.scan(entity_ids=[target_id])

        assert len(captured_args) == 1
        assert captured_args[0]["entity_ids"] == [target_id]

    async def test_entity_ids_none_loads_all_entities(self) -> None:
        """scan() without entity_ids must pass entity_ids=None to the loader."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        captured_args: list[dict[str, Any]] = []

        original_load = svc._load_entity_patterns

        async def spy_load(
            s: Any,
            entity_type: Any,
            new_entities_only: Any,
            entity_ids: Any = None,
        ) -> Any:
            captured_args.append({"entity_ids": entity_ids})
            return await original_load(
                s,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

        with patch.object(svc, "_load_entity_patterns", side_effect=spy_load):
            await svc.scan()

        assert captured_args[0]["entity_ids"] is None

    async def test_entity_ids_combined_with_entity_type_passed_together(self) -> None:
        """When both entity_ids and entity_type are given, both are forwarded."""
        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        target_id = _make_uuid()
        captured_args: list[dict[str, Any]] = []

        original_load = svc._load_entity_patterns

        async def spy_load(
            s: Any,
            entity_type: Any,
            new_entities_only: Any,
            entity_ids: Any = None,
        ) -> Any:
            captured_args.append({"entity_type": entity_type, "entity_ids": entity_ids})
            return await original_load(
                s,
                entity_type=entity_type,
                new_entities_only=new_entities_only,
                entity_ids=entity_ids,
            )

        with patch.object(svc, "_load_entity_patterns", side_effect=spy_load):
            await svc.scan(entity_type="person", entity_ids=[target_id])

        assert captured_args[0]["entity_type"] == "person"
        assert captured_args[0]["entity_ids"] == [target_id]

    # ------------------------------------------------------------------
    # _load_entity_patterns SQL filtering with entity_ids
    # ------------------------------------------------------------------

    async def test_load_patterns_with_entity_ids_filters_by_id(self) -> None:
        """When entity_ids is provided, only entities with matching IDs are returned.

        The method should add an ``id IN (...)`` WHERE clause so that only the
        requested entities appear in the pattern list.
        """
        from sqlalchemy.dialects import postgresql as pg_dialect

        entity_id = _make_uuid()
        entity_row = _make_entity_row(entity_id=entity_id, canonical_name="Alice")

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())
        await svc._load_entity_patterns(
            session,
            entity_type=None,
            new_entities_only=False,
            entity_ids=[entity_id],
        )

        # The SQL emitted for the entity query must contain the ID filter
        entity_stmt = session.execute.call_args_list[0].args[0]
        sql_str = str(
            entity_stmt.compile(
                dialect=pg_dialect.dialect(),  # type: ignore[no-untyped-call]
                compile_kwargs={"literal_binds": True},
            )
        )
        # The UUID should appear in the IN clause
        assert (
            str(entity_id) in sql_str
        ), f"Expected entity_id {entity_id} in SQL; got: {sql_str[:600]}"

    async def test_load_patterns_with_entity_ids_and_entity_type_filters_both(
        self,
    ) -> None:
        """With both entity_ids and entity_type, both filters appear in SQL.

        The WHERE clause must contain both the entity_type equality check and
        an id IN (...) filter.
        """
        from sqlalchemy.dialects import postgresql as pg_dialect

        entity_id = _make_uuid()
        entity_row = _make_entity_row(
            entity_id=entity_id,
            canonical_name="Bob",
            entity_type="organization",
        )

        session = AsyncMock()
        entity_result = _scalars_execute([entity_row])
        alias_result = _scalars_execute([])
        session.execute = AsyncMock(
            side_effect=[entity_result, alias_result, _raw_execute([])]
        )

        svc = _build_service(MagicMock())
        await svc._load_entity_patterns(
            session,
            entity_type="organization",
            new_entities_only=False,
            entity_ids=[entity_id],
        )

        entity_stmt = session.execute.call_args_list[0].args[0]
        sql_str = str(
            entity_stmt.compile(
                dialect=pg_dialect.dialect(),  # type: ignore[no-untyped-call]
                compile_kwargs={"literal_binds": True},
            )
        )
        assert (
            "organization" in sql_str
        ), f"Expected 'organization' in SQL; got: {sql_str[:600]}"
        assert (
            str(entity_id) in sql_str
        ), f"Expected entity_id {entity_id} in SQL; got: {sql_str[:600]}"

    async def test_entity_ids_empty_list_returns_no_patterns(self) -> None:
        """An empty entity_ids list must result in no patterns (no matching entities)."""
        session = AsyncMock()
        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        svc = _build_service(MagicMock())
        patterns = await svc._load_entity_patterns(
            session,
            entity_type=None,
            new_entities_only=False,
            entity_ids=[],
        )

        # An empty IN clause produces zero results; the result list must be empty
        assert patterns == []

    # ------------------------------------------------------------------
    # Logging at scan start includes entity_ids scope
    # ------------------------------------------------------------------

    async def test_scan_start_log_includes_entity_ids(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The structured log emitted at scan start must record the entity_ids value."""
        import logging

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        entity_result = _scalars_execute([])
        session.execute = AsyncMock(return_value=entity_result)

        factory = _make_session_factory(session)
        svc = _build_service(factory)

        target_id = _make_uuid()

        with caplog.at_level(
            logging.INFO,
            logger="chronovista.services.entity_mention_scan_service",
        ):
            await svc.scan(entity_ids=[target_id])

        # The INFO log at scan start must reference entity_ids
        log_messages = " ".join(r.getMessage() for r in caplog.records)
        assert (
            "entity_ids" in log_messages.lower()
        ), f"Expected 'entity_ids' in scan start log; log output: {log_messages[:400]}"


# ---------------------------------------------------------------------------
# TestAliasRegexOrdering
# ---------------------------------------------------------------------------


class TestAliasRegexOrdering:
    """Verify aliases are sorted longest-first in regex alternation.

    Bug fix: Python regex alternation uses first-match-wins. If a shorter
    alias appears before a longer one in the pattern (e.g., "Renée Dubois"
    before "Renée Dubois Laurent"), the regex matches the shorter alias
    and never tries the longer one, causing incorrect mention attribution.
    """

    async def test_longer_alias_appears_before_shorter_in_pattern(self) -> None:
        """Pattern alternation must list longer aliases first."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        entity_row = _make_entity_row(
            entity_id=entity_id, canonical_name="Renee Dubois"
        )
        short_alias = _make_alias_row(entity_id=entity_id, alias_name="Renee Dubois")
        long_alias = _make_alias_row(
            entity_id=entity_id, alias_name="Renee Dubois Laurént"
        )

        session = AsyncMock()
        session.execute = AsyncMock(
            side_effect=[
                _scalars_execute([entity_row]),
                _raw_execute([short_alias, long_alias]),
                _raw_execute([]),
            ]
        )
        factory = _make_session_factory(session)
        svc = _build_service(factory)

        patterns: list[_EntityPattern] = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=False
        )

        assert len(patterns) == 1
        pg = patterns[0].pg_pattern
        parts = pg.split("|")
        # The escaped longer alias must appear before the shorter one
        long_escaped = re.escape("Renee Dubois Laurent")
        short_escaped = re.escape("Renee Dubois")
        long_idx = next(i for i, p in enumerate(parts) if p == long_escaped)
        short_idx = next(i for i, p in enumerate(parts) if p == short_escaped)
        assert (
            long_idx < short_idx
        ), f"Longer alias must appear before shorter in alternation: {parts}"

    async def test_longer_alias_matched_over_shorter_in_text(self) -> None:
        """When text contains the longer form, regex must match it fully."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Renee Dubois",
            entity_type="person",
            pg_pattern="|".join(
                sorted(
                    [
                        re.escape("Renee Dubois Laurent"),
                        re.escape("Renee Dubois"),
                    ],
                    key=len,
                    reverse=True,
                )
            ),
            alias_names=["Renee Dubois Laurént", "Renee Dubois"],
        )

        segment = _make_segment_row(
            effective_text="Gracias don Renee Dubois Laurént, gracias a todos"
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.delete_by_scope = AsyncMock(return_value=0)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()

        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", side_effect=[[segment], []]),
        ):
            # Use full_rescan=True to skip dedup check (no session.execute needed)
            result = await svc.scan(dry_run=True, full_rescan=True)

        # The dry-run preview should contain the longer alias match
        assert result.dry_run_matches is not None
        assert len(result.dry_run_matches) == 1
        assert result.dry_run_matches[0]["matched_text"] == "Renee Dubois Laurént"


# ---------------------------------------------------------------------------
# TestFullRescanSourceScoping
# ---------------------------------------------------------------------------


class TestFullRescanSourceScoping:
    """Verify that --full transcript scan only deletes transcript mentions.

    Bug fix: The transcript scan's --full mode previously called
    delete_by_scope without a mention_source filter, which deleted
    title and description mentions. It should only delete
    mention_source='transcript' mentions.
    """

    async def test_full_rescan_uses_transcript_scoped_delete_only(self) -> None:
        """Full rescan must use the transcript-scoped per-batch delete (which by
        construction only removes mention_source='transcript'), never the broad
        delete_by_scope — so title/description mentions are never wiped."""
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        entity_id = _make_uuid()
        fake_pattern = _EntityPattern(
            entity_id=entity_id,
            canonical_name="Acme",
            entity_type="organization",
            pg_pattern=re.escape("Acme"),
            alias_names=["Acme"],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()
        session.rollback = AsyncMock()

        factory = _make_session_factory(session)
        svc = _build_service(factory)
        svc._mention_repo.delete_by_scope = AsyncMock(return_value=0)
        stale_id = _make_uuid()
        svc._mention_repo.scan_mention_changes = AsyncMock(
            return_value=ScanMentionChanges([stale_id], {entity_id}, set(), [])
        )
        svc._mention_repo.delete_mentions_by_ids = AsyncMock(return_value=1)
        svc._mention_repo.bulk_create_with_conflict_skip = AsyncMock(return_value=0)
        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()

        seg = MagicMock()
        seg.id = 7
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(
                svc, "_fetch_segment_batch", AsyncMock(side_effect=[[seg], []])
            ),
            patch.object(svc, "_scan_batch", AsyncMock(return_value=([], 0, [], 0, 0))),
        ):
            await svc.scan(full_rescan=True, dry_run=False)

        svc._mention_repo.delete_mentions_by_ids.assert_called_once()
        svc._mention_repo.delete_by_scope.assert_not_called()


# ---------------------------------------------------------------------------
# TestDiacriticFolding
# ---------------------------------------------------------------------------


def _make_pattern(
    canonical_name: str,
    names: list[str],
    entity_id: uuid.UUID | None = None,
    exclusion_patterns: list[str] | None = None,
) -> Any:
    """Build an _EntityPattern with a diacritic-folded, escaped alternation.

    Mirrors the folding done by ``_load_entity_patterns`` so ``_scan_batch`` and
    ``_match_text_for_video`` can be exercised directly.
    """
    from chronovista.services.entity_mention_scan_service import (
        _EntityPattern,
        _fold_diacritics,
    )

    folded_names = [f for f in (_fold_diacritics(n)[0] for n in names) if f]
    escaped = sorted([re.escape(n) for n in folded_names], key=len, reverse=True)
    return _EntityPattern(
        entity_id=entity_id or _make_uuid(),
        canonical_name=canonical_name,
        entity_type="place",
        pg_pattern="|".join(escaped),
        alias_names=names,
        exclusion_patterns=exclusion_patterns or [],
    )


async def _run_scan_batch(pattern: Any, effective_text: str) -> list[Any]:
    """Call ``_scan_batch`` for one segment with a mocked (empty dedup) session."""
    seg = _make_segment_row(seg_id=1, effective_text=effective_text)

    session = AsyncMock()
    session.execute = AsyncMock(return_value=_scalars_execute([]))

    svc = _build_service(MagicMock())
    mentions, _, _, _, ep_skips = await svc._scan_batch(
        session,
        batch_rows=[seg],
        matcher=_PatternMatcher([pattern]),
        full_rescan=False,
        dry_run=False,
        limit=None,
        current_preview_count=0,
    )
    return mentions


class TestDiacriticFoldingHelper:
    """Unit tests for the ``_fold_diacritics`` helper."""

    def test_folds_accents_and_preserves_length_for_precomposed(self) -> None:
        """Precomposed accented chars fold in place, one raw char per folded char."""
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        folded, offset_map = _fold_diacritics("Perú")
        assert folded == "Peru"
        # Precomposed 'ú' (U+00FA) → single folded 'u' at the same index.
        assert offset_map == [0, 1, 2, 3]

    def test_does_not_expand_ligatures_or_fractions_nfd_not_nfkd(self) -> None:
        """NFD (not NFKD) leaves the 'ﬁ' ligature and '½' unchanged (no expansion)."""
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        folded, offset_map = _fold_diacritics("ﬁ½")
        assert folded == "ﬁ½"
        assert offset_map == [0, 1]

    def test_dropped_combining_mark_shrinks_and_maps_offsets(self) -> None:
        """A decomposed 'é' (e + U+0301) folds to 'e', shrinking the string.

        The combining mark is dropped, so the folded string is shorter than the
        raw string, and every folded position after the mark maps back to a
        larger raw index.
        """
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        raw = "cafe\u0301bar"  # decomposed accent (e + U+0301), then 'bar'
        folded, offset_map = _fold_diacritics(raw)
        assert folded == "cafebar"
        assert len(folded) == len(raw) - 1
        # 'b' is folded index 4 but raw index 5 (the U+0301 at raw index 4 dropped)
        assert folded[4] == "b"
        assert offset_map[4] == 5
        assert raw[offset_map[4]] == "b"

    def test_does_not_casefold(self) -> None:
        """Case is preserved by the fold (case is handled by re.IGNORECASE)."""
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        folded, _ = _fold_diacritics("PERÚ")
        assert folded == "PERU"


class TestDiacriticFoldingScanBatch:
    """Transcript-path (``_scan_batch``) diacritic-insensitive matching."""

    async def test_accented_occurrence_matched_with_ascii_alias(self) -> None:
        """Alias 'Peru' matches 'Perú' and stores the accented mention_text."""
        raw = "una revolución de color aquí en Perú."
        pattern = _make_pattern("Peru", ["Peru"])

        mentions = await _run_scan_batch(pattern, raw)

        assert len(mentions) == 1
        m = mentions[0]
        assert m.mention_text == "Perú"
        assert raw[m.match_start : m.match_end] == "Perú"
        # Offsets point exactly at "Perú" in the raw text.
        assert raw.index("Perú") == m.match_start
        assert m.match_end == m.match_start + len("Perú")

    async def test_uppercase_accented_occurrence_matched(self) -> None:
        """'PERÚ' matches the ASCII alias 'Peru' (case + accent insensitive)."""
        raw = "VISITA PERÚ HOY"
        pattern = _make_pattern("Peru", ["Peru"])

        mentions = await _run_scan_batch(pattern, raw)

        assert len(mentions) == 1
        assert mentions[0].mention_text == "PERÚ"

    async def test_plain_ascii_occurrence_still_matched(self) -> None:
        """Plain ASCII 'Peru' still matches (no regression)."""
        raw = "welcome to Peru today"
        pattern = _make_pattern("Peru", ["Peru"])

        mentions = await _run_scan_batch(pattern, raw)

        assert len(mentions) == 1
        assert mentions[0].mention_text == "Peru"

    async def test_offset_safety_length_changing_char_before_match(self) -> None:
        """A decomposed 'é' before the match must not corrupt match offsets.

        The word 'café' is written with a *decomposed* accent (e + U+0301). When
        folded, that combining mark is dropped, so every character after it — the
        entire "Perú" match — sits at a folded index one less than its raw
        index.  Without the offset map, the mention would be sliced from the
        wrong position.  This asserts the raw offsets (and mention_text) are
        correct AND that they genuinely differ from the naive folded offsets.
        """
        raw = "cafe\u0301 Per\u00fa aqui"  # decomposed accent precedes match
        pattern = _make_pattern("Peru", ["Peru"])

        # Sanity: this input really is length-changing under the fold.
        from chronovista.services.entity_mention_scan_service import _fold_diacritics

        folded, _ = _fold_diacritics(raw)
        assert len(folded) == len(raw) - 1
        naive_folded_start = folded.index("Peru")
        raw_start = raw.index("Perú")
        assert naive_folded_start != raw_start, (
            "Test is not exercising the length-changing case: folded and raw "
            "offsets coincide"
        )

        mentions = await _run_scan_batch(pattern, raw)

        assert len(mentions) == 1
        m = mentions[0]
        assert m.match_start == raw_start
        assert raw[m.match_start : m.match_end] == "Perú"
        assert m.mention_text == "Perú"

    async def test_exclusion_pattern_suppresses_accented_match(self) -> None:
        """An accent-free exclusion pattern suppresses an accented match."""
        raw = "New Perú is a US state"
        # Exclusion "New Peru" (accent-free) overlaps the "Perú" match once
        # both are folded, so the match must be suppressed.
        pattern = _make_pattern("Peru", ["Peru"], exclusion_patterns=["New Peru"])

        mentions = await _run_scan_batch(pattern, raw)

        assert mentions == []

    async def test_longest_match_wins_with_overlapping_accented_alias(self) -> None:
        """Longest-match-wins prefers the longer accented alias over a shorter one."""
        entity_id = _make_uuid()
        # One entity has both "Peru" and "Peru City" (accent-free aliases).
        pattern = _make_pattern("Peru City", ["Peru City", "Peru"], entity_id=entity_id)
        raw = "flying into Perú City tomorrow"

        mentions = await _run_scan_batch(pattern, raw)

        # Only the longest match survives, and it is the accented raw substring.
        assert len(mentions) == 1
        assert mentions[0].mention_text == "Perú City"
        assert raw[mentions[0].match_start : mentions[0].match_end] == "Perú City"


class TestDiacriticFoldingLoadPatterns:
    """Pattern construction folds accents off alias names."""

    async def test_accented_canonical_name_folded_in_pattern(self) -> None:
        """An accented canonical name is folded before entering pg_pattern."""
        entity_id = _make_uuid()
        entity_row = _make_entity_row(
            entity_id=entity_id, canonical_name="Perú", entity_type="place"
        )

        session = AsyncMock()
        session.execute = AsyncMock(
            side_effect=[
                _scalars_execute([entity_row]),
                _scalars_execute([]),
                _raw_execute([]),
            ]
        )
        svc = _build_service(MagicMock())
        patterns = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=False
        )

        assert len(patterns) == 1
        # Folded form is present; the accented form is not in the regex.
        assert "Peru" in patterns[0].pg_pattern
        assert "Perú" not in patterns[0].pg_pattern
        # The raw name is preserved in alias_names for reporting.
        assert patterns[0].alias_names == ["Perú"]


class TestDiacriticFoldingMetadata:
    """Metadata-path (``_match_text_for_video``) diacritic-insensitive matching."""

    def _matcher_for(self, pattern: Any) -> tuple[_PatternMatcher, dict[Any, Any]]:
        return _PatternMatcher([pattern]), {pattern.entity_id: pattern}

    def test_accented_title_matched_by_metadata_scan(self) -> None:
        """A title containing 'Perú' is matched by the ASCII alias 'Peru'."""
        from chronovista.models.enums import MentionSource

        pattern = _make_pattern("Peru", ["Peru"])
        matcher, by_entity = self._matcher_for(pattern)

        svc = _build_service(MagicMock())
        title = "A road trip through Perú"
        mentions, _ = svc._match_text_for_video(
            video_id="dQw4w9WgXcQ",
            text=title,
            mention_source=MentionSource.TITLE,
            matcher=matcher,
            pattern_by_entity=by_entity,
            dry_run=False,
        )

        assert len(mentions) == 1
        m = mentions[0]
        assert m.mention_text == "Perú"
        assert title[m.match_start : m.match_end] == "Perú"
        assert m.mention_source == MentionSource.TITLE

    def test_metadata_offset_safety_with_length_changing_char(self) -> None:
        """Metadata path also maps offsets back correctly through a dropped mark."""
        from chronovista.models.enums import MentionSource

        pattern = _make_pattern("Peru", ["Peru"])
        matcher, by_entity = self._matcher_for(pattern)

        svc = _build_service(MagicMock())
        desc = "cafe\u0301 in Per\u00fa downtown"
        mentions, _ = svc._match_text_for_video(
            video_id="dQw4w9WgXcQ",
            text=desc,
            mention_source=MentionSource.DESCRIPTION,
            matcher=matcher,
            pattern_by_entity=by_entity,
            dry_run=False,
        )

        assert len(mentions) == 1
        m = mentions[0]
        assert desc[m.match_start : m.match_end] == "Perú"
        assert m.mention_text == "Perú"

    def test_curly_apostrophe_description_matched_by_ascii_alias(self) -> None:
        """A description writing "Acme’s Widget Works" (U+2019) is matched by the
        alias "Acme's Widget Works", and the mention keeps the raw curly text."""
        from chronovista.models.enums import MentionSource

        pattern = _make_pattern(
            "Widget Works of Acme", ["Widget Works of Acme", "Acme's Widget Works"]
        )
        matcher, by_entity = self._matcher_for(pattern)

        svc = _build_service(MagicMock())
        curly = "Acme\u2019s Widget Works"
        desc = f"A statement from {curly} has been issued."
        mentions, _ = svc._match_text_for_video(
            video_id="dQw4w9WgXcQ",
            text=desc,
            mention_source=MentionSource.DESCRIPTION,
            matcher=matcher,
            pattern_by_entity=by_entity,
            dry_run=False,
        )

        assert len(mentions) == 1
        m = mentions[0]
        assert m.mention_text == curly
        assert desc[m.match_start : m.match_end] == curly


class TestTranscriptMentionContext:
    """Transcript mentions carry a context snippet (#176).

    Context is the evidence a reviewer judges a match by. Transcript is the
    largest source in a real corpus, and it stored NULL for every row — so the
    mentions most in need of review were the ones that could not be reviewed.

    A transcript mention is recoverable through ``segment_id``, but only by
    joining and re-slicing by offset. These tests pin that the snippet is
    stored in place.
    """

    @staticmethod
    def _pattern(name: str) -> object:
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        return _EntityPattern(
            entity_id=_make_uuid(),
            canonical_name=name,
            entity_type="person",
            pg_pattern=re.escape(name),
            alias_names=[name],
        )

    async def _scan_one(self, text: str, name: str) -> list:
        pattern = self._pattern(name)
        seg = _make_segment_row(effective_text=text)

        session = AsyncMock()
        session.execute = AsyncMock(return_value=_scalars_execute([]))

        svc = _build_service(MagicMock())
        mentions, _, _, _, _ = await svc._scan_batch(
            session,
            batch_rows=[seg],
            matcher=_PatternMatcher([pattern]),
            full_rescan=False,
            dry_run=False,
            limit=None,
            current_preview_count=0,
        )
        return mentions

    async def test_transcript_mention_stores_context(self) -> None:
        mentions = await self._scan_one(
            "Earlier today Tesla announced a new car in Berlin", "Tesla"
        )

        assert len(mentions) == 1
        assert mentions[0].mention_context is not None
        assert "Tesla" in mentions[0].mention_context

    async def test_context_includes_surrounding_text_not_just_the_match(self) -> None:
        # The whole point: the snippet must show what was said AROUND the
        # match, or it adds nothing over mention_text.
        mentions = await self._scan_one(
            "Earlier today Tesla announced a new car in Berlin", "Tesla"
        )

        context = mentions[0].mention_context
        assert context is not None
        assert "Earlier today" in context
        assert "announced a new car" in context

    async def test_context_is_bounded(self) -> None:
        # ~75 chars either side plus the match, so a long segment does not
        # store the entire transcript on every row.
        long_text = ("filler word " * 60) + "Tesla" + (" trailing word" * 60)
        mentions = await self._scan_one(long_text, "Tesla")

        context = mentions[0].mention_context
        assert context is not None
        assert len(context) < 200
        assert len(context) < len(long_text)

    async def test_context_preserves_accents_from_the_raw_text(self) -> None:
        # Matching folds diacritics, but the stored snippet must read as it
        # was written — folded text would show "Peru" where "Perú" was
        # said, which is a different claim about the source.
        mentions = await self._scan_one(
            "Hoy en Perú se discutió el acuerdo comercial", "Peru"
        )

        assert len(mentions) == 1
        context = mentions[0].mention_context
        assert context is not None
        assert "Perú" in context
        assert "discutió" in context


class TestKeysetPagination:
    """The scan pages by primary key, never by OFFSET.

    OFFSET pagination made a full scan cost grow with the square of the
    corpus: PostgreSQL walks and discards n rows to reach each window, so the
    same 500 rows cost 11 ms at offset 0 and 531 ms at offset 1.8M on a
    1.9M-segment corpus.  A single-entity scan reads every segment (the entity
    filter narrows the patterns, not the rows), so this hit every scan.

    These tests pin the two properties that make the seek correct, because a
    test double that merely accepts ``after_id`` and returns canned batches
    would keep passing if the cursor never advanced at all.
    """

    async def test_cursor_advances_to_last_id_of_previous_batch(self) -> None:
        """Each fetch must resume strictly after the last id already seen.

        This is the property that makes the seek both complete and duplicate
        free.  If the cursor stalled, the same batch would be re-fetched
        forever; if it overshot, rows would be skipped silently.
        """
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        fake_pattern = _EntityPattern(
            entity_id=_make_uuid(),
            canonical_name="Bar",
            entity_type="person",
            pg_pattern="Bar",
            alias_names=["Bar"],
            exclusion_patterns=[],
        )

        session = AsyncMock()
        session.flush = AsyncMock()
        session.commit = AsyncMock()
        svc = _build_service(_make_session_factory(session))

        batches = [
            [_make_segment_row(seg_id=i) for i in (3, 7, 11)],
            [_make_segment_row(seg_id=i) for i in (12, 40)],
            [],
        ]
        seen_after_ids: list[int] = []
        batch_idx = 0

        async def fetch_batches(
            _session: Any,
            video_ids: Any,
            language_code: Any,
            batch_size: int,
            after_id: int,
            to_read: object | None,
        ) -> list[Any]:
            nonlocal batch_idx
            seen_after_ids.append(after_id)
            result = batches[batch_idx] if batch_idx < len(batches) else []
            batch_idx += 1
            return result

        svc._mention_repo.update_entity_counters = AsyncMock()
        svc._mention_repo.update_alias_counters = AsyncMock()
        with (
            patch.object(svc, "_load_entity_patterns", return_value=[fake_pattern]),
            patch.object(svc, "_fetch_segment_batch", side_effect=fetch_batches),
            patch.object(svc, "_scan_batch", return_value=([], 0, [], 0, 0)),
        ):
            await svc.scan()

        # Starts at 0, then resumes from the highest id of each prior batch.
        assert seen_after_ids == [0, 11, 40]

    async def test_fetch_query_seeks_by_id_and_uses_no_offset(self) -> None:
        """The emitted SQL must carry the keyset predicate and no OFFSET.

        Asserting on the statement rather than the result is what catches a
        regression to ``.offset(...)``: both forms return the same rows for
        the first page, so a row-level assertion cannot tell them apart.
        """
        captured: dict[str, Any] = {}

        async def capture_execute(stmt: Any) -> Any:
            captured["stmt"] = stmt
            mock_result = MagicMock()
            mock_result.all.return_value = []
            return mock_result

        session = AsyncMock()
        session.execute = capture_execute
        svc = _build_service(_make_session_factory(session))

        await svc._fetch_segment_batch(
            session,
            video_ids=None,
            language_code=None,
            batch_size=10,
            after_id=4242,
        )

        sql = str(captured["stmt"]).upper()
        assert "OFFSET" not in sql
        assert "TRANSCRIPT_SEGMENTS.ID >" in sql
        assert "ORDER BY TRANSCRIPT_SEGMENTS.ID ASC" in sql

    async def test_metadata_fetch_query_seeks_by_video_id_and_uses_no_offset(
        self,
    ) -> None:
        """The title/description scan pages the same way, on video_id."""
        captured: dict[str, Any] = {}

        async def capture_execute(stmt: Any) -> Any:
            captured["stmt"] = stmt
            mock_result = MagicMock()
            mock_result.all.return_value = []
            return mock_result

        session = AsyncMock()
        session.execute = capture_execute
        svc = _build_service(_make_session_factory(session))

        await svc._fetch_video_batch(
            session,
            video_ids=None,
            batch_size=10,
            after_video_id="abc123",
        )

        sql = str(captured["stmt"]).upper()
        assert "OFFSET" not in sql
        assert "VIDEOS.VIDEO_ID >" in sql
        assert "ORDER BY VIDEOS.VIDEO_ID ASC" in sql


class TestScanUsesCorrectedTranscriptText:
    """The scan reads corrected transcript text where a correction exists.

    This governs both what gets matched and — since #176 — what is stored as
    ``mention_context``. A snippet taken from the original text while offsets
    were computed against the corrected text would be silently garbled, and
    only on corrected segments.

    The unit tests above fake ``effective_text`` directly, so the CASE
    expression that produces it is invisible to them. This asserts the emitted
    SQL, which is the only layer where that decision is actually made.
    """

    async def test_query_selects_corrected_text_when_a_correction_exists(self) -> None:
        captured: dict[str, object] = {}

        async def _capture(stmt: object) -> object:
            captured["stmt"] = stmt
            result = MagicMock()
            result.all.return_value = []
            return result

        session = AsyncMock()
        session.execute = _capture

        svc = _build_service(MagicMock())
        await svc._fetch_segment_batch(
            session,
            video_ids=None,
            language_code=None,
            batch_size=10,
            after_id=0,
        )

        sql = str(captured["stmt"])
        assert "has_correction" in sql
        assert "corrected_text" in sql
        # Corrected text must be preferred, with the original as the fallback
        # branch — not the other way around.
        assert "THEN transcript_segments.corrected_text" in sql
        assert "ELSE transcript_segments.text" in sql

    async def test_query_reads_an_empty_correction_by_the_one_rule(self) -> None:
        # Feature 120 (M4, FR-016): the scan reads each segment by the shared rule. A
        # segment corrected to empty reads as empty and yields no mention (a mention
        # there would not read as its text, M1), so it is no longer filtered out; a
        # missing correction reads as the original text.
        captured: dict[str, object] = {}

        async def _capture(stmt: object) -> object:
            captured["stmt"] = stmt
            result = MagicMock()
            result.all.return_value = []
            return result

        session = AsyncMock()
        session.execute = _capture

        svc = _build_service(MagicMock())
        await svc._fetch_segment_batch(
            session,
            video_ids=None,
            language_code=None,
            batch_size=10,
            after_id=0,
        )

        sql = str(captured["stmt"])
        assert "transcript_segments.corrected_text IS NOT NULL" in sql
        assert "corrected_text = ''" not in sql
        assert "NOT (" not in sql


class TestPerAliasCaseSensitivity:
    """Per-alias case sensitivity (#177).

    An alias that is also an ordinary word matches every occurrence of that
    word. Case is sometimes the discriminator and sometimes not — measured on
    real data, one entity's lowercase hits were almost all the common noun
    while another's were mostly the person, with automatic transcription simply
    failing to capitalise. So this is a per-alias opt-in, never a default and
    never inferred.

    The hard part is that case sensitivity is per ALIAS while the compiled
    alternation is per ENTITY. These tests pin the mixed case, which is the one
    that a naive two-group implementation gets wrong.
    """

    @staticmethod
    def _pattern(names_and_flags: list[tuple[str, bool]]) -> Any:
        from chronovista.services.entity_mention_scan_service import _EntityPattern

        folded = sorted(names_and_flags, key=lambda p: len(p[0]), reverse=True)
        any_cs = any(cs for _, cs in folded)
        if any_cs:
            pg = "|".join(
                re.escape(n) if cs else f"(?i:{re.escape(n)})" for n, cs in folded
            )
        else:
            pg = "|".join(re.escape(n) for n, _ in folded)
        return _EntityPattern(
            entity_id=_make_uuid(),
            canonical_name=folded[0][0],
            entity_type="person",
            pg_pattern=pg,
            alias_names=[n for n, _ in folded],
            has_case_sensitive_alias=any_cs,
        )

    def _matches(self, names_and_flags: list[tuple[str, bool]], text: str) -> list[str]:
        from chronovista.services.entity_mention_scan_service import (
            _compile_entity_regex,
        )

        rx = _compile_entity_regex(self._pattern(names_and_flags))
        return [m.group(1) for m in rx.finditer(text)]

    def test_default_stays_case_insensitive(self) -> None:
        # Every alias today. This path must be byte-for-byte the old behaviour.
        found = self._matches([("Tesla", False)], "TESLA and tesla and Tesla all count")
        assert found == ["TESLA", "tesla", "Tesla"]

    def test_case_sensitive_alias_matches_only_its_own_casing(self) -> None:
        found = self._matches(
            [("River", True)],
            "River said so, but our river is shared, and RIVER shouted",
        )
        assert found == ["River"]

    def test_mixed_aliases_each_keep_their_own_rule(self) -> None:
        # The case a two-group implementation breaks: one entity, one
        # alternation, two different rules inside it.
        found = self._matches(
            [("Peter Naur", False), ("River", True)],
            "peter naur aka River; our river is elsewhere",
        )
        assert "peter naur" in found  # insensitive alias still folds case
        assert "River" in found  # sensitive alias matched exactly
        assert "river" not in found  # and the common noun did not

    def test_longest_first_ordering_survives_mixed_flags(self) -> None:
        # Python alternation is first-match-wins, so the length ordering is
        # load-bearing. Grouping by case would reorder it and let a short alias
        # claim text belonging to a longer one.
        found = self._matches(
            [("Ada", True), ("Ada Lovelace", False)],
            "Ada Lovelace wrote the notes",
        )
        assert found == ["Ada Lovelace"]

    def test_a_global_flag_would_defeat_the_scoped_ones(self) -> None:
        # Guards the specific mistake the helper exists to prevent: compiling
        # the mixed pattern with re.IGNORECASE makes every alias insensitive
        # again, silently.
        pattern = self._pattern([("Peter Naur", False), ("River", True)])
        wrong = re.compile(r"\b(" + pattern.pg_pattern + r")\b", re.IGNORECASE)
        assert wrong.search("our river is shared") is not None

        from chronovista.services.entity_mention_scan_service import (
            _compile_entity_regex,
        )

        assert _compile_entity_regex(pattern).search("our river is shared") is None

    def test_case_sensitive_alias_still_matches_across_accents(self) -> None:
        # Folding strips accents but preserves case, so the two features
        # compose: an exact-cased alias still matches an accented occurrence.
        from chronovista.services.entity_mention_scan_service import (
            _fold_diacritics,
        )

        folded_text = _fold_diacritics("Hoy en Perú se discutio")[0]
        found = self._matches([("Peru", True)], folded_text)
        assert found == ["Peru"]

        assert self._matches([("Peru", True)], _fold_diacritics("perú")[0]) == []


class TestCaseSensitivityReachesTheCompiledPattern:
    """The flag survives the trip from alias row to compiled regex (#177).

    The tests above exercise `_compile_entity_regex` against a hand-built
    pattern. That leaves the real assembly in `_load_entity_patterns`
    unverified — the step that reads `alias.case_sensitive` off the row and
    decides how to escape each alternative. A break there produces patterns
    that compile and match, just under the wrong rule.
    """

    async def _load(self, entity_row: MagicMock, alias_rows: list[MagicMock]) -> Any:
        session = AsyncMock()
        session.execute = AsyncMock(
            side_effect=[
                _scalars_execute([entity_row]),
                _scalars_execute(alias_rows),
                _raw_execute([]),
            ]
        )
        svc = _build_service(MagicMock())
        patterns: list[Any] = await svc._load_entity_patterns(
            session, entity_type=None, new_entities_only=False
        )
        return patterns[0]

    async def test_all_insensitive_produces_the_original_pattern_shape(self) -> None:
        # No opt-in anywhere means the pattern must not gain scoped flags, so
        # the overwhelmingly common path is unchanged rather than merely
        # equivalent.
        entity_id = _make_uuid()
        pattern = await self._load(
            _make_entity_row(entity_id=entity_id, canonical_name="Tesla"),
            [_make_alias_row(entity_id=entity_id, alias_name="Tesla Motors")],
        )

        assert pattern.has_case_sensitive_alias is False
        assert "(?i:" not in pattern.pg_pattern

    async def test_opted_in_alias_becomes_case_sensitive_end_to_end(self) -> None:
        from chronovista.services.entity_mention_scan_service import (
            _compile_entity_regex,
        )

        entity_id = _make_uuid()
        pattern = await self._load(
            _make_entity_row(entity_id=entity_id, canonical_name="Peter Naur"),
            [
                _make_alias_row(
                    entity_id=entity_id, alias_name="River", case_sensitive=True
                )
            ],
        )

        assert pattern.has_case_sensitive_alias is True
        rx = _compile_entity_regex(pattern)
        assert rx.search("River said so") is not None
        assert rx.search("our river is shared") is None
        # The canonical name has no flag of its own and stays insensitive.
        assert rx.search("peter naur was there") is not None

    async def test_one_opted_in_alias_does_not_bind_the_others(self) -> None:
        from chronovista.services.entity_mention_scan_service import (
            _compile_entity_regex,
        )

        entity_id = _make_uuid()
        pattern = await self._load(
            _make_entity_row(entity_id=entity_id, canonical_name="Marcus Reed"),
            [
                _make_alias_row(
                    entity_id=entity_id, alias_name="Sidetone", case_sensitive=True
                ),
                _make_alias_row(
                    entity_id=entity_id, alias_name="K Reed", case_sensitive=False
                ),
            ],
        )

        rx = _compile_entity_regex(pattern)
        assert rx.search("Sidetone performed") is not None
        assert rx.search("I sidetone agree") is None
        # The sibling alias keeps its own rule rather than inheriting.
        assert rx.search("k reed performed") is not None


class TestBuildEntityPatternSharedBuilder:
    """`_build_entity_pattern` is the single pattern builder shared by DB loading
    (`_load_entity_patterns`) and candidate-discovery grounding (seed-and-grow).
    These pin its behaviour so the extraction stays byte-identical to the former
    inline logic — a divergence would silently invalidate any caller that grounds
    provisional names against the real detector rule."""

    def test_case_sensitive_mixed_pattern(self) -> None:
        from chronovista.services.entity_mention_scan_service import (
            _build_entity_pattern,
            _compile_entity_regex,
            _fold_diacritics,
        )

        eid = uuid.uuid4()
        p = _build_entity_pattern(
            entity_id=eid,
            canonical_name="Peña Nieto",
            entity_type="person",
            names=["Peña Nieto", "EPN"],
            case_sensitive_names={"EPN"},
            exclusion_patterns=["an exclusion"],
        )
        # structural fields carry through unchanged
        assert p.entity_id == eid
        assert p.canonical_name == "Peña Nieto"
        assert p.entity_type == "person"
        assert p.alias_names == ["Peña Nieto", "EPN"]
        assert p.exclusion_patterns == ["an exclusion"]
        assert p.alias_id_by_fold == {}  # default when not supplied (transient caller)
        assert p.has_case_sensitive_alias is True
        # diacritics folded, case preserved, longest-first, cs alias left un-scoped
        assert p.pg_pattern == r"(?i:Pena\ Nieto)|EPN"
        # functional: accented occurrence matches; the cs alias is case-exact
        rx = _compile_entity_regex(p)
        assert rx.search(_fold_diacritics("met Peña Nieto today")[0]) is not None
        assert rx.search("EPN") is not None
        assert rx.search("epn") is None

    def test_default_path_ignorecase_longest_first(self) -> None:
        from chronovista.services.entity_mention_scan_service import (
            _build_entity_pattern,
            _compile_entity_regex,
        )

        p = _build_entity_pattern(
            entity_id=uuid.uuid4(),
            canonical_name="Acme",
            entity_type="organization",
            names=["Acme", "Acme Corporation"],
            case_sensitive_names=set(),
            exclusion_patterns=[],
        )
        assert p.has_case_sensitive_alias is False
        # longest-first ordering preserved in the alternation
        assert p.pg_pattern == r"Acme\ Corporation|Acme"
        rx = _compile_entity_regex(p)
        assert (
            rx.search("acme corporation") is not None
        )  # default path is case-insensitive

    def test_empty_fold_names_dropped(self) -> None:
        from chronovista.services.entity_mention_scan_service import (
            _build_entity_pattern,
        )

        # a pure combining-mark name folds to empty and is dropped from the alternation
        p = _build_entity_pattern(
            entity_id=uuid.uuid4(),
            canonical_name="Foo",
            entity_type="concept",
            names=["Foo", "́"],
            case_sensitive_names=set(),
            exclusion_patterns=[],
        )
        assert p.pg_pattern == "Foo"
        assert p.has_case_sensitive_alias is False
