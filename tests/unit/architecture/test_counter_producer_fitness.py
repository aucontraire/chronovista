"""Every proximity producer recounts its entities, after its scopes (C3, P1).

An entity's stored ``mention_count`` / ``video_count`` follow from its mentions and its
visible names. Before Feature 121, nine paths changed those inputs and recounted
nothing, so the stored counters drifted until the next scan. Every path that changes a
positioned mention or a visible name already marks proximity scopes stale (the
producer map in ``test_proximity_single_source_fitness.py``), so that map is the
starting point: each function that calls ``invalidate_proximity_scopes(`` must also
call ``update_entity_counters(`` (a counter producer), hand the recount to a declared
helper (a delegation), or be exempt with a reason (FR-002). A function that recounts
without marking scopes is a counter-only producer.

Inside a producer the order is the global one (P1, FR-008a): the scopes, then the
recount, both before the commit that makes the change durable (FR-008). The order is
checked per *unit*: the calls between two commits, where a self-committing helper or
the batch chunk loop counts as a commit.

The behavioural proof, one test per producer through its real entry point, is
``tests/integration/services/test_counter_producers.py`` and the tests named in the
fixture comments below. Mutations are logged in
``specs/121-derived-data-producers/baseline-notes.md``.
"""

from __future__ import annotations

import ast
from collections import Counter
from functools import cache
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "chronovista"
MARK = "invalidate_proximity_scopes"
RECOUNT = "update_entity_counters"
FINALIZE = "finalize_transcripts"
#: The low-level writes of mention rows. A unit that makes one recounts after it, and
#: a delete comes after the unit's scope mark (P1: removing a mention marks first).
MENTION_WRITES = frozenset(
    {
        "bulk_create_with_conflict_skip",
        "delete_mentions_by_ids",
        "delete_by_correction_ids",
        "delete_in_segment_mentions_at",
        "delete_by_scope",
        "move_mention_offsets",
        "relabel_mentions",
        "restore_mentions",
        # Not listed (Feature 125): ``repoint_correction_ids`` moves a mention's
        # created-by link between duplicate copies of one correction (the history
        # repair). Its text, positions and what counts are unchanged, so no counter
        # input moves; the repair's resets recount through _write_segment_state.
        "unstamp_alias_stumbles",
        "_create_entity_mentions_for_segment",
        "_create_cross_segment_entity_mention",
    }
)
#: Helpers that write mentions for the producer calling them (which recounts).
WRITE_HELPERS: frozenset[tuple[str, str]] = frozenset(
    {
        (
            "services/batch_correction_service.py",
            "BatchCorrectionService._create_entity_mentions_for_segment",
        ),
        (
            "services/batch_correction_service.py",
            "BatchCorrectionService._create_cross_segment_entity_mention",
        ),
    }
)

#: Proximity producers that recount themselves: ``(module, qualified name)``. Behavioural
#: test in ``test_counter_producers.py`` unless the comment names another.
COUNTER_PRODUCERS: frozenset[tuple[str, str]] = frozenset(
    {
        # TestVisibleNameProducers
        ("api/routers/entity_mentions.py", "create_entity_alias"),
        ("api/routers/entity_mentions.py", "update_entity_alias"),
        ("cli/entity_commands.py", "add_alias._run"),
        ("cli/entity_commands.py", "remove_alias._run"),
        ("cli/entity_commands.py", "edit_alias._run"),
        ("services/entity_curation_service.py", "EntityCurationService.update_entity"),
        ("services/entity_curation_service.py", "EntityCurationService.undo_operation"),
        ("services/entity_curation_service.py", "EntityCurationService.delete_alias"),
        (
            "services/entity_curation_service.py",
            "EntityCurationService._undo_alias_delete",
        ),
        ("services/tag_management.py", "TagManagementService.classify"),
        # TestEntityDeleteWithMentions and test_classify_link_and_its_undo
        ("services/tag_management.py", "TagManagementService._undo_classify"),
        # TestRedownloadRecounts
        (
            "repositories/video_transcript_repository.py",
            "VideoTranscriptRepository.create_or_update",
        ),
        # TestBatchRecountsBeforeCommit; Step 3a: TestScanAndCorrectionRecounts
        (
            "services/batch_correction_service.py",
            "BatchCorrectionService.apply_to_segments",
        ),
        (
            "services/batch_correction_service.py",
            "BatchCorrectionService._apply_cross_segment_corrections",
        ),
        # (Feature 125: batch_revert is no longer a producer. Its pre-revert mention
        # cascades are gone; each revert removes its undone correction's mentions in
        # _rebase_segment_mentions, below.)
        # The correction rebase (#426): test_mention_correction_integrity.py
        # (test_empty_the_segment)
        (
            "services/transcript_correction_service.py",
            "TranscriptCorrectionService._rebase_segment_mentions",
        ),
        # The scan (#291, SC-007): test_entity_mention_scan_integration.py
        # (test_mention_count_updated_after_scan); its span pass:
        # TestScanAndCorrectionRecounts
        ("services/entity_mention_scan_service.py", "EntityMentionScanService.scan"),
        (
            "services/entity_mention_scan_service.py",
            "EntityMentionScanService._scan_cross_segment",
        ),
    }
)

#: Producers whose recount is in a helper they call: ``producer -> helper``.
DELEGATIONS: dict[tuple[str, str], str] = {
    # test_mention_repair.py (TestWhatCountsIsKept)
    ("services/mention_repair_service.py", "MentionRepairService.repair"): (
        "MentionRepairService._commit"
    ),
}

#: Proximity producers that write no counter input (FR-002), with the reviewed reason.
EXEMPTIONS: dict[tuple[str, str], str] = {
    ("api/routers/entity_mentions.py", "exclude_entity_video"): (
        "writes an exclusion row; the stored-counter rule ignores exclusions"
    ),
    ("api/routers/entity_mentions.py", "restore_entity_video"): (
        "deletes an exclusion row; the stored-counter rule ignores exclusions"
    ),
    (
        "services/entity_curation_service.py",
        "EntityCurationService._undo_association_exclusion",
    ): "restores an exclusion row; the stored-counter rule ignores exclusions",
    ("services/proximity_service.py", "_invalidate_requested"): (
        "the operator rebuild marks the scopes it was asked to; it writes no mention "
        "or name"
    ),
    (
        "services/transcript_whitespace_service.py",
        "TranscriptWhitespaceBackfillService._process_video",
    ): (
        "rewrites segment text, which is not a counter input; its follow-up rescan "
        "recounts in its own transaction"
    ),
}

#: Recount without marking scopes: their mentions are not proximity evidence (manual
#: and metadata mentions), or they write no mention (the operator recount, and a
#: delegation's helper).
COUNTER_ONLY: frozenset[tuple[str, str]] = frozenset(
    {
        (
            "repositories/entity_mention_repository.py",
            "EntityMentionRepository.create_manual_association",
        ),
        (
            "repositories/entity_mention_repository.py",
            "EntityMentionRepository.delete_manual_association",
        ),
        (
            "services/entity_mention_scan_service.py",
            "EntityMentionScanService.scan_metadata",
        ),
        ("cli/entity_commands.py", "_recount_counters"),
        ("services/mention_repair_service.py", "MentionRepairService._commit"),
    }
)

#: Writers that would delete mentions by cascade and recount nothing, audited as having
#: no caller (research R2). A caller makes them producers.
UNREACHABLE: frozenset[str] = frozenset(
    {
        "delete_video_transcripts",
        "delete_transcript_by_language",
        "delete_segments_for_transcript",
    }
)

#: Exact ``update_entity_counters(`` calls per file (a tripwire, as the proximity map).
RECOUNTS_PER_FILE: dict[str, int] = {
    "api/routers/entity_mentions.py": 2,
    "cli/entity_commands.py": 4,
    "repositories/entity_mention_repository.py": 2,
    "repositories/video_transcript_repository.py": 1,
    # apply_to_segments, the cross-segment chunk (Feature 125: batch_revert's two
    # cascade recounts are gone; each revert recounts in its own rebase)
    "services/batch_correction_service.py": 2,
    "services/entity_curation_service.py": 4,
    "services/entity_mention_scan_service.py": 5,
    "services/mention_repair_service.py": 1,
    "services/tag_management.py": 2,
    "services/transcript_correction_service.py": 1,
}


#: Recount an entity but not its aliases' ``occurrence_count``: none of these changes a
#: mention's text or link, or a remaining alias's name.
ALIAS_COUNTS_UNCHANGED: frozenset[tuple[str, str]] = frozenset(
    {
        # The alias goes, with its own mentions or none; its siblings' are kept.
        ("cli/entity_commands.py", "remove_alias._run"),
        ("services/entity_curation_service.py", "EntityCurationService.delete_alias"),
        ("services/tag_management.py", "TagManagementService._undo_classify"),
        # The canonical name changes, not an alias.
        ("services/entity_curation_service.py", "EntityCurationService.update_entity"),
        ("services/entity_curation_service.py", "EntityCurationService.undo_operation"),
    }
)


def _name(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):
        return call.func.id
    return ""


def _functions(tree: ast.AST) -> dict[str, ast.AST]:
    """Every function by qualified name (``Class.method``, ``outer.inner``)."""
    found: dict[str, ast.AST] = {}

    def visit(node: ast.AST, qualified: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = [*qualified, child.name]
                if not isinstance(child, ast.ClassDef):
                    found[".".join(inner)] = child
                visit(child, inner)
            else:
                visit(child, qualified)

    visit(tree, [])
    return found


def _own_calls(function: ast.AST) -> list[tuple[int, int, str]]:
    """The function's calls in source order, not entering nested functions."""
    nested = {
        id(n)
        for f in ast.walk(function)
        if f is not function and isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)
        for n in ast.walk(f)
    }
    return sorted(
        (c.lineno, c.col_offset, _name(c))
        for c in ast.walk(function)
        if isinstance(c, ast.Call) and id(c) not in nested
    )


@cache
def _modules() -> dict[str, dict[str, ast.AST]]:
    return {
        str(path.relative_to(SRC)): _functions(ast.parse(path.read_text()))
        for path in sorted(SRC.rglob("*.py"))
        if "docs" not in path.relative_to(SRC).parts
    }


def _calling(name: str) -> set[tuple[str, str]]:
    return {
        (module, qualified)
        for module, functions in _modules().items()
        for qualified, function in functions.items()
        if any(call == name for _l, _c, call in _own_calls(function))
    }


@cache
def _commits(module: str) -> frozenset[str]:
    """``commit`` and the module's own functions that commit (a helper committing per
    transcript or chunk, the batch chunk loop): each ends a unit."""
    return frozenset(
        {"commit"}
        | {
            qualified.rsplit(".", 1)[-1]
            for qualified, function in _modules()[module].items()
            if any(name == "commit" for _l, _c, name in _own_calls(function))
        }
    )


def order_problems(
    calls: list[tuple[int, int, str]], recount: str, commits: frozenset[str]
) -> list[str]:
    """Per unit (the calls up to a commit): the scopes, then the mention writes, then
    the recount, then the transcripts' metadata (P1), all before the commit.

    ``recount`` is the call that does it: the recount itself, or a delegation's helper
    (which may itself commit, closing the unit after it).
    """
    problems: list[str] = []
    unit: list[tuple[int, str]] = []
    for line, _col, name in [*calls, (10**9, 0, "commit")]:
        if name in (MARK, recount, FINALIZE) or name in MENTION_WRITES:
            unit.append((line, name))
        if name not in commits:
            continue
        marks = [ln for ln, n in unit if n == MARK]
        recounts = [ln for ln, n in unit if n == recount]
        writes = [(ln, n) for ln, n in unit if n in MENTION_WRITES]
        finalized = [ln for ln, n in unit if n == FINALIZE]
        if marks and not any(ln > marks[0] for ln in recounts):
            problems.append(f"{marks[0]}: scopes marked, no recount before the commit")
        problems += [
            f"{ln}: recounted before the scopes"
            for ln in recounts
            if marks and ln < marks[0]
        ]
        if writes and not any(ln > writes[-1][0] for ln in recounts):
            problems.append(f"{writes[-1][0]}: a mention write after the last recount")
        problems += [
            f"{ln}: {n} before the scopes"
            for ln, n in writes
            if n.startswith("delete") and (not marks or ln < marks[0])
        ]
        problems += [
            f"{ln}: recounted after the transcripts"
            for ln in recounts
            if finalized and ln > finalized[0]
        ]
        unit = []
    return problems


def test_every_proximity_producer_recounts_or_is_exempt() -> None:
    """FR-003. Mutation: add an ``invalidate_proximity_scopes`` call to a new function
    that recounts nothing; this goes red, naming it."""
    producers = _calling(MARK)
    declared = COUNTER_PRODUCERS | set(DELEGATIONS) | set(EXEMPTIONS)
    assert producers == declared, {
        "undeclared": sorted(producers - declared),
        "gone": sorted(declared - producers),
    }


def test_every_recount_is_declared() -> None:
    """Mutation: remove one producer's recount; it leaves this set, named."""
    recounting = _calling(RECOUNT)
    assert recounting == COUNTER_PRODUCERS | COUNTER_ONLY, {
        "undeclared": sorted(recounting - COUNTER_PRODUCERS - COUNTER_ONLY),
        "missing": sorted((COUNTER_PRODUCERS | COUNTER_ONLY) - recounting),
    }


def test_every_recount_covers_the_alias_counts_or_is_exempt() -> None:
    """The entity page shows each alias's ``occurrence_count``, and only a recount sets
    it. Mutation: remove one ``update_alias_counters`` call; this names its function."""
    missing = _calling(RECOUNT) - _calling("update_alias_counters")
    assert missing == ALIAS_COUNTS_UNCHANGED, {
        "undeclared": sorted(missing - ALIAS_COUNTS_UNCHANGED),
        "gone": sorted(ALIAS_COUNTS_UNCHANGED - missing),
    }


def test_every_exemption_has_a_reason() -> None:
    """Mutation: add an exemption with an empty reason; this goes red."""
    assert all(len(reason.split()) >= 5 for reason in EXEMPTIONS.values())
    assert not set(EXEMPTIONS) & (COUNTER_PRODUCERS | set(DELEGATIONS))


def test_each_delegation_calls_a_helper_that_recounts() -> None:
    modules = _modules()
    for (module, producer), helper in DELEGATIONS.items():
        calls = {name for _l, _c, name in _own_calls(modules[module][producer])}
        assert helper.rsplit(".", 1)[-1] in calls, (producer, helper)
        assert (module, helper) in COUNTER_ONLY, helper


def test_producers_mark_their_scopes_before_they_recount_and_commit() -> None:
    """FR-008, FR-008a. Mutations: swap one producer's scope mark and recount; move a
    recount after its commit, or above its mention delete; each goes red, naming the
    function and line."""
    modules = _modules()
    problems: list[str] = []
    for module, qualified in sorted(COUNTER_PRODUCERS):
        calls = _own_calls(modules[module][qualified])
        problems += [
            f"{qualified}:{p}" for p in order_problems(calls, RECOUNT, _commits(module))
        ]
    for (module, qualified), helper in sorted(DELEGATIONS.items()):
        calls = _own_calls(modules[module][qualified])
        step = helper.rsplit(".", 1)[-1]
        problems += [
            f"{qualified}:{p}" for p in order_problems(calls, step, _commits(module))
        ]
    assert not problems, problems


@pytest.mark.parametrize(
    ("source", "problems"),
    [
        ("mark()\ndelete_mentions_by_ids()\nrecount()\ncommit()", 0),
        ("recount()\nmark()\ncommit()", 2),
        ("mark()\ncommit()\nrecount()", 1),
        ("mark()\n_process_in_batches()\nrecount()", 1),
        ("mark()\nrecount()\ncommit()\nrecount()\ncommit()", 0),
        ("mark()\nrecount()\ndelete_mentions_by_ids()\ncommit()", 1),
        ("delete_mentions_by_ids()\nmark()\nrecount()\ncommit()", 1),
        ("bulk_create_with_conflict_skip()\ncommit()", 1),
        ("mark()\nfinalize_transcripts()\nrecount()\ncommit()", 1),
        ("mark()\nrecount()\nfinalize_transcripts()\ncommit()", 0),
    ],
)
def test_the_order_check_sees_each_shape(source: str, problems: int) -> None:
    """The detector itself: a recount before the scopes, after the transcripts, after
    the commit, or before a mention write, and a delete before the scopes, are found; a recount of a later
    unit with no scopes (the scan's end-of-run ``--full`` recount) is not a problem."""
    renamed = source.replace("mark(", f"{MARK}(").replace("recount(", f"{RECOUNT}(")
    commits = frozenset({"commit", "_process_in_batches"})
    found = order_problems(_own_calls(ast.parse(renamed)), RECOUNT, commits)
    assert len(found) == problems, found


def test_the_unreachable_writers_have_no_caller() -> None:
    """Mutation: call one of them from anywhere; it becomes a producer to declare."""
    callers = {
        (module, qualified, name)
        for module, functions in _modules().items()
        for qualified, function in functions.items()
        for _l, _c, name in _own_calls(function)
        if name in UNREACHABLE
    }
    assert not callers, sorted(callers)


def test_the_recount_is_called_an_exact_number_of_times_per_file() -> None:
    counts: Counter[str] = Counter()
    for path in sorted(SRC.rglob("*.py")):
        if "docs" in path.relative_to(SRC).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and _name(node) == RECOUNT:
                counts[str(path.relative_to(SRC))] += 1
    assert dict(counts) == RECOUNTS_PER_FILE


def test_every_mention_writer_is_declared() -> None:
    """Discovery from the writes, not only the scope marks: a new function that writes
    mention rows, marks nothing and recounts nothing is named here."""
    writers = {
        (module, qualified)
        for module, functions in _modules().items()
        for qualified, function in functions.items()
        if any(name in MENTION_WRITES for _l, _c, name in _own_calls(function))
    }
    declared = COUNTER_PRODUCERS | COUNTER_ONLY | set(DELEGATIONS) | WRITE_HELPERS
    assert writers <= declared, sorted(writers - declared)
    helper_names = {qualified.rsplit(".", 1)[-1] for _m, qualified in WRITE_HELPERS}
    for module, functions in _modules().items():
        for qualified, function in functions.items():
            called = {name for _l, _c, name in _own_calls(function)} & helper_names
            if called:
                assert (module, qualified) in COUNTER_PRODUCERS, (qualified, called)


def test_no_qualified_name_is_defined_twice_where_it_matters() -> None:
    """``_functions`` keeps the last definition of a name, so a second one would hide
    the first from every check above."""
    watched = {MARK, RECOUNT, *MENTION_WRITES}
    for path in sorted(SRC.rglob("*.py")):
        if "docs" in path.relative_to(SRC).parts:
            continue
        tree = ast.parse(path.read_text())
        names: Counter[str] = Counter()

        def visit(node: ast.AST, qualified: list[str]) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(
                    child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
                ):
                    inner = [*qualified, child.name]
                    if not isinstance(child, ast.ClassDef) and any(
                        n in watched for _l, _c, n in _own_calls(child)
                    ):
                        names[".".join(inner)] += 1
                    visit(child, inner)
                else:
                    visit(child, qualified)

        visit(tree, [])
        assert all(n == 1 for n in names.values()), (path.name, names)


def test_segments_are_rewritten_only_through_create_or_update() -> None:
    """FR-007: the sync command and both download routes re-download through
    ``create_or_update``, whose recount ``TestRedownloadRecounts`` drives; nothing else
    rewrites a transcript's segments. Mutation: call ``_create_segments_from_raw_data``
    from anywhere else; this goes red."""
    assert _calling("_create_segments_from_raw_data") == {
        (
            "repositories/video_transcript_repository.py",
            "VideoTranscriptRepository.create_or_update",
        )
    }
