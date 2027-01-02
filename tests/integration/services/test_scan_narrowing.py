"""A scan of a few entities reads only part of the library and finds the same mentions.

The database picks the segments that can hold one of the names. That is only a speed-up
while it never leaves out a segment the matcher would match, nor one whose stored
mention is stale, so these tests compare it with the matcher and with a full read.
"""

from __future__ import annotations

import string
import sys
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import String, cast, column, delete, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from chronovista.db.models import EntityMention as EntityMentionDB
from chronovista.db.models import NamedEntity as NamedEntityDB
from chronovista.db.models import TranscriptSegment as TranscriptSegmentDB
from chronovista.services import entity_mention_scan_service as scan_module
from chronovista.services.entity_mention_scan_service import (
    EntityMentionScanService,
    _anchor_words,
    _build_entity_pattern,
    _EntityPattern,
    _fold_diacritics,
    _may_contain_sql,
    _PatternMatcher,
)
from tests.factories.mention_world import (
    add_alias,
    add_asr_form,
    make_entity,
    mark_corrected,
    new_video_id,
    session_factory,
    set_text,
)
from tests.factories.proximity_seed import seed_segment, seed_video

pytestmark = pytest.mark.asyncio


def _pattern(*names: str) -> _EntityPattern:
    return _build_entity_pattern(
        entity_id=uuid.uuid4(),
        canonical_name=names[0],
        entity_type="person",
        names=list(names),
        case_sensitive_names=set(),
        exclusion_patterns=[],
    )


def _matched_by(pattern: _EntityPattern) -> Callable[[str], bool]:
    [(_, regex)] = _PatternMatcher([pattern]).compiled
    return lambda text: regex.search(_fold_diacritics(text)[0]) is not None


async def _found_by_database(
    session: AsyncSession, pattern: _EntityPattern, texts: list[str]
) -> set[str]:
    anchors = _anchor_words([pattern])
    assert anchors is not None
    rows = (
        func.unnest(cast(texts, ARRAY(String)))
        .table_valued(column("value", String), name="texts")
        .render_derived()
    )
    found = await session.execute(
        select(rows.c.value).where(_may_contain_sql(rows.c.value, anchors))
    )
    return set(found.scalars())


def _every_character() -> list[str]:
    return [
        chr(code) for code in (*range(1, 0xD800), *range(0xE000, sys.maxunicode + 1))
    ]


class TestTheDatabaseFindsWhatTheMatcherMatches:
    async def test_every_spelling_of_every_letter(
        self, db_session: AsyncSession
    ) -> None:
        """Every character the matcher reads as a letter, wherever it is in Unicode."""
        # One text per character. Searching all letters at once keeps this fast.
        letters = string.ascii_lowercase + string.digits + "ñøßжλ"
        pattern = _pattern(*(f"qz{letter}zq" for letter in letters))
        matched = _matched_by(pattern)
        texts = [f"a qz{char}zq b" for char in _every_character()]
        expected = {text for text in texts if matched(text)}
        assert len(expected) > 500

        found = await _found_by_database(db_session, pattern, sorted(expected))
        assert expected - found == set()

    async def test_every_character_that_disappears_inside_a_word(
        self, db_session: AsyncSession
    ) -> None:
        pattern = _pattern("Quuxel")
        matched = _matched_by(pattern)
        texts = [f"so Quu{char}{char}xel said" for char in _every_character()]
        expected = {text for text in texts if matched(text)}
        assert len(expected) > 1000

        found = await _found_by_database(db_session, pattern, sorted(expected))
        assert expected - found == set()

    async def test_letters_that_fold_to_several(self, db_session: AsyncSession) -> None:
        for name, text in (("Strasse", "die Straße hier"), ("Straße", "STRASSE")):
            pattern = _pattern(name)
            found = await _found_by_database(db_session, pattern, [text, "nothing"])
            assert found == {text}

    async def test_most_texts_are_left_out(self, db_session: AsyncSession) -> None:
        texts = ["so Quuxel said", "another Étude", "plain words", "ذلك أيضًا"]
        found = await _found_by_database(db_session, _pattern("Quuxel"), texts)
        assert found == {"so Quuxel said"}

    async def test_an_underscore_or_percent_is_not_a_wildcard(
        self, db_session: AsyncSession
    ) -> None:
        found = await _found_by_database(
            db_session, _pattern("ab_cd"), ["abxcd", "so ab_cd"]
        )
        assert found == {"so ab_cd"}


#: One transcript per entry, each a list of its segments' texts.
_TRANSCRIPTS: list[list[str]] = [
    ["we met Zeta Quux there", "nothing here", "then ZETA  QUUX again and Quux"],
    ["it was Zéta\u00a0Quúx", "soft Qu\u00adux and Zeta\nQuux"],
    ["today Zeta", "Quux arrived", "unrelated words"],
    ["and then Zeta uh", "Quux left", "Zeta", "Ze", "Quux"],
    ["she said Zeta", "was late", "the Quux arrived"],
    ["Zeta Quux Nine spoke", "about Zeta Zeta Quux"],
    ["Zetaquux is no match", "nor is Quuxes"],
    ["words", "more words"],
]


class TestANarrowedScanEqualsAFullRead:
    async def _seed(
        self, session: AsyncSession
    ) -> tuple[uuid.UUID, list[list[int]], str]:
        entity = await make_entity(session, "Zeta Quux")
        await add_alias(session, entity, "Quux")
        await make_entity(session, "Zeta Quux Nine")
        segments: list[list[int]] = []
        video = ""
        for texts in _TRANSCRIPTS:
            video = new_video_id()
            await seed_video(session, video)
            ids = [
                await seed_segment(session, video, "en", 5.0 * i, i)
                for i in range(len(texts))
            ]
            for segment_id, text in zip(ids, texts, strict=True):
                await set_text(session, segment_id, text)
            segments.append(ids)
        # A correction that brings the name in, and one that takes it out.
        await mark_corrected(session, segments[7][0], "now Quux is here")
        await mark_corrected(session, segments[0][0], "we met nobody there")
        return entity, segments, video

    async def _scan(
        self,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        *entities: uuid.UUID,
        narrowed: bool,
        **options: Any,
    ) -> tuple[Any, list[int]]:
        service = EntityMentionScanService(session_factory=session_factory(session))
        read: list[int] = []
        fetch = service._fetch_segment_batch

        async def recording(*args: Any, **kwargs: Any) -> list[Any]:
            rows = await fetch(*args, **kwargs)
            read.extend(row.id for row in rows)
            return rows

        monkeypatch.setattr(service, "_fetch_segment_batch", recording)
        with monkeypatch.context() as patched:
            if not narrowed:
                patched.setattr(scan_module, "_MAX_ANCHOR_WORDS", -1)
            result = await service.scan(
                entity_ids=list(entities), batch_size=2, **options
            )
        return result, read

    async def _stored(
        self, session: AsyncSession, entity: uuid.UUID
    ) -> tuple[list[tuple[Any, ...]], tuple[int, int]]:
        rows = await session.execute(
            select(
                EntityMentionDB.segment_id,
                EntityMentionDB.match_start,
                EntityMentionDB.match_end,
                EntityMentionDB.end_segment_id,
                EntityMentionDB.mention_text,
                EntityMentionDB.detection_method,
                EntityMentionDB.gap_kinds,
                EntityMentionDB.alias_id,
            )
            .where(EntityMentionDB.entity_id == entity)
            .order_by(EntityMentionDB.segment_id, EntityMentionDB.match_start)
        )
        counts = await session.execute(
            select(NamedEntityDB.mention_count, NamedEntityDB.video_count).where(
                NamedEntityDB.id == entity
            )
        )
        return [tuple(row) for row in rows], tuple(counts.one())

    @pytest.mark.parametrize("full", [False, True], ids=["add-only", "full"])
    async def test_the_same_rows_counts_and_totals(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, full: bool
    ) -> None:
        entity, segments, _video = await self._seed(db_session)
        outcomes = []
        for narrowed in (False, True):
            before = await db_session.begin_nested()
            monkeypatch.setattr(db_session, "commit", db_session.flush)
            result, read = await self._scan(
                db_session, monkeypatch, entity, narrowed=narrowed, full_rescan=full
            )
            outcomes.append(
                (
                    await self._stored(db_session, entity),
                    result.segments_scanned,
                    result.mentions_found,
                    result.unique_entities,
                    result.unique_videos,
                    result.completed,
                )
            )
            await before.rollback()
            db_session.expire_all()
        everything, narrowed_outcome = outcomes
        assert narrowed_outcome == everything
        rows = everything[0][0]
        assert any(row[3] is not None for row in rows), "no split name was covered"
        assert any(row[6] for row in rows), "no stumble was covered"
        # The last scan was the narrowed one: it left the unrelated segments unread.
        assert segments[0][1] not in read
        assert segments[7][1] not in read

    async def test_a_full_scan_removes_mentions_of_a_name_that_is_gone(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both an ordinary one and a split one, in text the search no longer finds."""
        entity, segments, _video = await self._seed(db_session)
        await self._scan(db_session, monkeypatch, entity, narrowed=True)
        first, second = segments[2][0], segments[2][1]
        plain = segments[1][0]
        before = {row[0] for row in (await self._stored(db_session, entity))[0]}
        assert {first, plain} <= before
        await set_text(db_session, plain, "all gone")
        await set_text(db_session, first, "today nobody")
        await set_text(db_session, second, "arrived with Zeta Quux today")

        await self._scan(
            db_session, monkeypatch, entity, narrowed=True, full_rescan=True
        )

        rows, _counts = await self._stored(db_session, entity)
        assert not {first, plain} & {row[0] for row in rows}
        assert second in {row[0] for row in rows}

    async def test_a_resumed_scan_reads_on_from_where_it_stopped(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entity, segments, _video = await self._seed(db_session)
        stop = segments[1][0]
        result, read = await self._scan(
            db_session, monkeypatch, entity, narrowed=True, resume_from=stop
        )
        assert read and min(read) > stop
        assert result.segments_scanned == sum(
            segment > stop for ids in segments for segment in ids
        )

    async def test_a_language_filter_still_applies(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        entity, _segments, _video = await self._seed(db_session)
        video = new_video_id()
        await seed_video(db_session, video, languages=("es-MX",))
        spanish = await seed_segment(db_session, video, "es-MX", 0.0, 0)
        await set_text(db_session, spanish, "hola Zeta Quux")

        result, read = await self._scan(
            db_session, monkeypatch, entity, narrowed=True, language_code="es-mx"
        )

        assert read == [spanish]
        assert result.segments_scanned == 1

    @pytest.mark.parametrize("full", [False, True], ids=["add-only", "full"])
    async def test_several_entities_at_once(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, full: bool
    ) -> None:
        """Each one's names are searched, and each one's stale mentions are read."""
        first, segments, _video = await self._seed(db_session)
        second = await make_entity(db_session, "Yotam Vrill")
        await add_asr_form(db_session, second, "yodel frill")
        entities = [first, second]
        video = new_video_id()
        await seed_video(db_session, video)
        texts = [
            "Yotam Vrill came",
            "so yodel frill said",
            "here is Yotam",
            "Vrill again",
            "then yodel",
            "frill left",
            "nothing",
            "more nothing",
        ]
        ids = []
        for i, text in enumerate(texts):
            ids.append(await seed_segment(db_session, video, "en", 5.0 * i, i))
            await set_text(db_session, ids[i], text)
        other_video = new_video_id()
        await seed_video(db_session, other_video)
        split = [
            await seed_segment(db_session, other_video, "en", 5.0 * i, i)
            for i in range(2)
        ]
        # Stored by a full read, then made stale: a plain and a misheard mention, and a
        # split one. New mentions appear where there were none.
        await self._scan(db_session, monkeypatch, *entities, narrowed=False)
        stored = [await self._stored(db_session, entity) for entity in entities]
        assert {row[5] for row in stored[1][0]} == {"rule_match", "asr_match"}
        assert sum(row[3] is not None for row in stored[1][0]) == 2
        for segment_id in (ids[0], ids[1], ids[3], segments[1][0]):
            await set_text(db_session, segment_id, "all gone")
        await set_text(db_session, ids[6], "now Yotam Vrill and yodel frill")
        await set_text(db_session, split[0], "we met Yotam")
        await set_text(db_session, split[1], "Vrill today")

        outcomes = []
        for narrowed in (False, True):
            before = await db_session.begin_nested()
            monkeypatch.setattr(db_session, "commit", db_session.flush)
            result, read = await self._scan(
                db_session, monkeypatch, *entities, narrowed=narrowed, full_rescan=full
            )
            outcomes.append(
                (
                    [await self._stored(db_session, entity) for entity in entities],
                    result.mentions_found,
                    result.unique_entities,
                )
            )
            await before.rollback()
            db_session.expire_all()
        everything, narrowed_outcome = outcomes
        assert narrowed_outcome == everything
        assert ids[7] not in read
        rows = narrowed_outcome[0][1][0]
        assert (split[0], split[1]) in {(row[0], row[3]) for row in rows}
        kept = {row[0] for row in rows}
        assert ids[6] in kept
        assert ({ids[0], ids[1], ids[2]} & kept == set()) is full

    async def test_a_resumed_scan_still_finds_earlier_split_names(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The split-name pass runs last, so an interrupted scan never got to it."""
        entity, segments, _video = await self._seed(db_session)
        await self._scan(
            db_session, monkeypatch, entity, narrowed=True, resume_from=segments[5][0]
        )
        rows, _counts = await self._stored(db_session, entity)
        assert (segments[2][0], segments[2][1]) in {(row[0], row[3]) for row in rows}

    async def test_a_failed_search_reads_everything(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The search is one long statement, so it can hit the statement timeout."""
        entity, segments, _video = await self._seed(db_session)
        await db_session.commit()

        async def failing(_self: Any, session: AsyncSession, **_kwargs: Any) -> None:
            # A real error, because it also aborts the transaction.
            await session.execute(text("SELECT 1 / 0"))

        monkeypatch.setattr(EntityMentionScanService, "_find_segments_to_read", failing)
        result, read = await self._scan(db_session, monkeypatch, entity, narrowed=True)

        assert result.completed
        assert result.failed_batches == 0
        assert read == sorted(segment for ids in segments for segment in ids)
        rows, _counts = await self._stored(db_session, entity)
        assert (segments[2][0], segments[2][1]) in {(row[0], row[3]) for row in rows}

    async def test_a_transcript_replaced_during_the_scan_is_read(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Downloading one again gives its segments new ids the search never saw."""
        entity, segments, video = await self._seed(db_session)
        added: list[int] = []
        find = EntityMentionScanService._find_segments_to_read

        async def replaced_after(
            self: Any, session: AsyncSession, **kwargs: Any
        ) -> Any:
            found = await find(self, session, **kwargs)
            await session.execute(
                delete(TranscriptSegmentDB).where(
                    TranscriptSegmentDB.id.in_(segments[-1])
                )
            )
            for i, text in enumerate(["Zeta Quux is back", "with Zeta", "Quux too"]):
                added.append(await seed_segment(session, video, "en", 5.0 * i, i))
                await set_text(session, added[i], text)
            return found

        monkeypatch.setattr(
            EntityMentionScanService, "_find_segments_to_read", replaced_after
        )
        await self._scan(db_session, monkeypatch, entity, narrowed=True)

        rows, _counts = await self._stored(db_session, entity)
        found = {(row[0], row[3]) for row in rows}
        assert {(added[0], None), (added[1], added[2])} <= found

    async def test_a_single_letter_is_not_searched_for(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It is in nearly every segment, so searching would only cost memory."""
        _entity, segments, _video = await self._seed(db_session)
        initials = await make_entity(db_session, "Q.Z.")
        _result, read = await self._scan(
            db_session, monkeypatch, initials, narrowed=True
        )
        assert read == sorted(segment for ids in segments for segment in ids)
