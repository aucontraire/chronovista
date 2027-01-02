# System invariants

*Created 2026-11-25 · Last updated 2027-01-01*

This page lists what must stay true in chronovista, whatever a feature changes. Each entry says what the rule is, why
we know it matters, what enforces it, and how to check it on the data.

The register exists because, in a codebase this size, these rules were spread across tests, docstrings, local specs and
people's memory. Nobody could see them all at once. A feature could break one that an earlier feature relied on, and
every review checked only the rules its author thought of. A rule written only as prose is a reminder, and reminders
have already failed here. So every entry names its enforcement, or says plainly that it has none yet. Those entries are
the to-do list.

## How to use it

- **Specs and plans** name the invariants the feature touches, by ID, and say how the work will show each one still
  holds.
- **Pull requests** list the invariants they touch, add or change. A new rule and its guard land in the same PR.
- **Reviewers**, human or agent, get the entries for the area under review in their brief. Attack those entries, not
  only the ones the author chose.
- **Changes to production data** (repairs, backfills, rescans) are bracketed by the audit. Before:
  `chronovista audit-invariants --save backups/<name>.json`. After: `chronovista audit-invariants --compare
  backups/<name>.json`. The comparison fails on any violation that is new, even when a total fell. Saved runs hold
  library identifiers, so keep them in `backups/`.

**Adding an entry** needs a receipt: an incident, a measurement or a defect that shows the rule matters. A rule nobody
has broken and nobody depends on does not belong here yet. **Retire** an entry by marking it *Retired*, with the date
and reason; don't delete it.

### Statuses

- **Enforced:** a test fails if the rule is broken.
- **Partly enforced:** some paths are guarded and others are not; the entry says which.
- **Not yet enforced:** convention only.
- **Violated (measured <date>: <counts>):** broken on the data, and not yet fixed. It needs a fix and a guard.
- **Observation:** a measured fact with no receipt and no enforcement, kept so it is not rediscovered. It is not a rule
  and has no check.
- **Retired (<date>, <reason>):** no longer applies.

### Checks

An entry's **Check** line names its audit check, by ID, where one exists. `chronovista audit-invariants --list` shows
them all, and `--check <ID>` runs one; an entry ID (such as `T1`) runs every check for that entry. Entries about process
or code structure have no data check, and their Check line names their test or procedure instead.

## Transcript mentions

### M1: A stored mention reads as its text

Every positioned transcript mention reads as its `mention_text` at its offsets. Offsets index the segment's effective
text, which is the correction when the segment is corrected. A name split across segments is read across those segments
joined by one space.

- **Home:** `TranscriptTextIndex.mention_reads`. Nothing else compares a stored slice to `mention_text`.
- **Status:** Enforced in code: `tests/unit/architecture/test_mention_single_source_fitness.py` and
  `tests/integration/services/test_mention_correction_integrity.py`.
- **Check:** `M1-mention-reads`. It covers the mention repair's candidate transcripts only: segments with a correction,
  overlapping mentions of one entity, corrected middles of names split across segments, and (Feature 122) segments
  holding a scan-found mention that does not count. That last class includes rows kept deliberately, such as an
  alias's mentions after `remove-alias`, so they are examined on every run.
- **Receipt:** #426. On 2026-11-24, 428 production mentions were off their words, because corrections never moved
  existing offsets.

### M2: One row per occurrence

No two transcript mentions of one entity overlap in the transcript's assembled text.

- **Status:** Partly enforced.
  - The write paths (the correction writer, `scan --full` and the cross-segment pass) and the repair are tested in
    `tests/integration/services/test_mention_repair.py` and `test_mention_correction_integrity.py`.
  - The schema does not enforce it: `uq_entity_mentions_transcript` covers only an identical start, which is how the
    duplicates got in.
- **Check:** `M2-one-row-per-occurrence`, over the same candidate scope as M1.
- **Receipt:** #426. There were 324 surplus rows on 2026-11-24, most of them an alias recorded again inside a name split
  across two segments.

### M3: One answer to "where is this entity's name in this text"

Corrections, the repair and the scan all find names with one rule: diacritic folding, case-sensitive aliases, registered
ASR forms and longest-match-wins arbitration.

- **Home:** `EntityMentionScanService.detect_in_text`. Arbitration has its own single ranker.
- **Status:** Enforced: `test_mention_single_source_fitness.py` and `tests/unit/architecture/test_shadowing_invariant.py`.
  The scan skips entities that share no word with a text (`_PatternMatcher`); `tests/unit/services/test_scan_prefilter.py`
  checks that skipping them never changes the answer. A scan of few entities also reads only the segments the database
  picks (`_may_contain_sql`, derived from the match fold over all of Unicode);
  `tests/integration/services/test_scan_narrowing.py` checks that it finds what the matcher matches, and that the scan
  stores what a full read stores.
- **Check:** none on data; the guards above.
- **Receipt:** #426. Corrections used a plain case-insensitive search that disagreed with the scan, so a corrected name
  and a rescan produced different rows.

### M4: One definition of a segment's effective text

A segment reads as its correction when it is marked corrected and the correction is not missing, and as its original
text otherwise. An empty or blank correction is still the correction.

- **Home:** `db/transcript_rules.py`: `segment_effective_text` (Python) and `effective_text_sql` (SQL).
- **Status:** Enforced (Feature 120).
  - `tests/unit/architecture/test_effective_text_single_source_fitness.py` fails on any branch or fallback on the
    correction column outside the home. It also lists every function that decides what a segment reads as, and pins
    the home's call count per file.
  - `tests/unit/db/test_transcript_rules.py` holds the rule's property test.
  - `TestEffectiveTextEquivalence` in `tests/integration/services/test_transcript_rules.py` checks the Python and SQL
    forms agree on a real database.
- **Check:** none on data; the guards above.
- **Receipt:** the 2026-11-26 invariant sweep. There were about twenty copies, and they differed for a corrected
  segment whose correction was missing or empty: some fell back to the original text, some read it as empty. They
  agreed on the data then, because no corrected segment had a missing or empty correction (measured 2026-11-27).

### M9: A mention's row shape matches its method and its segments

- A manual mention has no segment, position or end segment.
- An alias link appears only on a rule-matched mention.
- A mention's video and language are those of its start and end segments.
- A stumble record (`gap_kinds`, Feature 122) appears only on a scan-found mention (`rule_match` or `asr_match`), is
  non-empty, holds only known kinds, and is sorted and distinct.

The rules come from the mention model's validator, which runs only when a mention is created through it. Raw updates
and bulk inserts bypass it, and the database has no matching constraints.

- **Status:** Partly enforced. The validator covers the create path; the audit covers the data. The stumble record's
  method, emptiness and known kinds are also database constraints (`chk_entity_mention_gap_kinds_*`); its order is
  checked by the model and the audit only.
- **Check:** `M9-mention-shape`.
- **Observation:** 1,172 historical manual mentions carry a confidence value, which the model now forbids (measured
  2026-11-27). Nothing reads it, so it is not checked.
- **Receipt:** the 2026-11-26 invariant sweep.

## Transcripts and corrections

### T1: A transcript's correction metadata agrees with its segments

- A transcript's "has corrections" flag is true exactly when one of its segments is corrected.
- Its correction count is the number of segments currently corrected ("active corrections", Feature 033 FR-014a).
  Correcting an already corrected segment adds a version, not a count.
- Since Feature 125 a revert is an undo (T8): it lowers the count only when it steps the segment back to its
  original, and a revert that lands on an earlier correction leaves it.

- **Home:** `TranscriptSegmentRepository.finalize_transcripts`, the only writer of the flag and the count. It
  recomputes both from the segments, by the check's own count.
- **Status:** Enforced (Feature 120). The drift measured on 2026-11-27 (80 flags, 346 counts) was repaired on
  production on 2026-11-27, and the check held on 2026-11-30.
  - `tests/unit/architecture/test_transcript_finalizer_fitness.py` pins the finalizer as the sole writer. It also
    checks that every batch commit point finalizes, after marking its scopes.
  - `tests/integration/services/test_transcript_rules.py` drives every correction path, including the region-coded
    matrix and concurrent corrections.
  - `chronovista corrections repair-metadata` repairs drift from before Feature 120, on any library that has not
    run it.
- **Check:** `T1-correction-flag` and `T1-correction-count`.
- **Receipt:** the 2026-11-26 invariant sweep.
  - Every flag mismatch was a transcript whose language code has a region (for example `es-MX`). The correction
    service looked the transcript up by the lowercased code, missed it, and skipped the update (T2).
  - The count incremented on every correction, but decremented only on a revert to the original.

### T2: Language codes are compared by one rule

A language code from outside a stored row (a user's, a request's, a command option's) matches a stored code
ignoring case and nothing else: `es-mx` finds `es-MX`, `es_MX` finds nothing. Below a lookup, a row's stored code is
compared exactly; the composite foreign keys make a segment's and a correction's code byte-equal to their
transcript's.

- **Home:** `db/transcript_rules.py`: `language_code_matches` (SQL) and `language_codes_equal` (Python).
- **Status:** Enforced: `tests/unit/architecture/test_language_code_comparison_fitness.py` forbids folding a language
  column outside the home, pins the home's call sites, and lists every surface that takes a language (command
  options, router parameters and request-body fields). Each entry names the region-coded test that drives it, in
  `tests/integration/services/test_transcript_rules.py`, or states why it needs none.
- **Check:** `T2-case-duplicate-codes`. A video with two codes that differ only in case would make a folded lookup
  ambiguous: the lookup raises rather than guess (the CLI names the conflict; elsewhere it is an error), and this
  check finds the case first. Lookups by a row's own stored key stay exact, so corrections are unaffected.
- **Receipt:** the 2026-11-26 invariant sweep. The transcript repository lowercased only the request, so every lookup
  of a region-coded transcript missed and the correction service silently skipped its metadata: 80 transcripts with a
  wrong correction flag.

### T3: Re-downloading a transcript keeps its corrections and its counts

- **Status:** Partly enforced.
  - Corrections are safe today only because a transcript with corrections cannot be replaced at all: the correction
    table's foreign key is `ON DELETE RESTRICT`.
  - Replacing a transcript deletes its mentions, which cascade, and recounts every entity that had one, in the same
    transaction (Feature 121). `TestRedownloadRecounts` drives it, and the counter guard pins `create_or_update` as
    the only path that rewrites segments.
  - The code meant to keep corrections across a re-download has no caller.
  - A region-coded transcript is found by its stored code on re-download, so it is updated in place rather than
    duplicated under a second spelling (Feature 120, T2).
- **Check:** none on data; C3 checks the counters.
- **Design owner:** #126 (Transcript Refresh). It must reconcile corrections onto re-timed segments, including in videos
  edited after they were corrected.
- **Receipt:** the 2026-11-26 invariant sweep.

### T7: A corrected transcript's stored full text equals its segments

For every transcript with a corrected segment, the stored full text is its segments' effective text, joined with one
space in segment order, by the rule the full-text rebuild uses.

- **Home:** `TranscriptSegmentRepository.finalize_transcripts`. It writes the text by the same builder the check uses,
  and only for a transcript that is corrected now or was until that call, so a never-corrected transcript keeps its
  download-time text.
- **Status:** Enforced (Feature 120). The drift measured on 2026-11-27 (133 transcripts) was repaired on production
  on 2026-11-27, and the check held on 2026-11-30.
  - Every correction path finalizes the text: single and batch, apply and revert, cross-segment, `rebuild-text` and
    the whitespace backfill. `TestFullTextEveryPath` and `TestBatchPathsKeepMetadata` cover them, and the finalizer
    guard above pins the writer.
  - `repair-metadata` repairs drift from before Feature 120, on any library that has not run it.
- **Check:** `T7-stored-full-text`.
- **Observation:** 392 uncorrected transcripts also differ from the rebuild rule (measured 2026-11-27). Their text was
  built at download by another rule, and some was later normalized. They are out of T7's scope.
- **Receipt:** the 2026-11-26 invariant sweep. The rebuild ran only after batch corrections, and selected
  transcripts by the stored flag, so the 80 transcripts behind T1's flag mismatch were never rebuilt.

### T8: A segment's correction state is what its history derives

A revert is an editor's undo (Feature 125): corrections push onto an undo stack and each revert removes the newest
correction still in effect, never a revert, recording which one it undid. For every segment with a correction history,
the segment is corrected exactly when a correction is in effect, and then its correction is the top one's text.

- **Home:** `correction_undo_state` in `db/transcript_rules.py`, and `segment_agrees_with_history` for the comparison.
  Every reader goes through them: the revert, the revert preview, the history's "undone" flags, batch revert, the
  history repair and this check.
- **Status:** Enforced (Feature 125).
  - `tests/unit/architecture/test_correction_undo_single_source_fitness.py` pins the rule's readers, keeps the stored
    link out of other code, and forbids deciding a revert by version number.
  - `tests/unit/db/test_transcript_rules.py` holds the rule's property test against a reference undo stack.
  - `tests/integration/services/test_revert_undo.py` drives every revert path, the mention removal and concurrent
    writers.
  - The revert refuses a segment whose stored state disagrees with its history, or whose history needs repair, with
    `CORRECTION_HISTORY_NEEDS_REPAIR` (409); `chronovista corrections repair-history` puts older history right.
- **Check:** `T8-history-derives-text`. It reports a segment whose stored state differs from what its history derives,
  and a segment whose history needs repair. Keys are segment ids.
- **Relied on by (Feature 126):** the transcript's step-through control lists edited segments with
  `edited_segment_sql` (`db/transcript_rules.py`): corrected, or with a correction row. Because T8 holds, that reads the
  stored flag and whether history exists, and never replays the stack; the browser splits corrected from reverted with
  the badge's own rule. A segment flagged corrected with no correction row is outside this check and the repair (both
  examine segments that have rows), so the selection includes it by its flag, agreeing with its badge.
- **Receipt:** #431. Before Feature 125 a revert undid the newest record whatever it was, so repeated reverts toggled
  between the last two texts and a segment could never return to its original. Production held 23 unlinked reverts
  and 4 segments with duplicate first corrections (measured 2026-12-17).

## Counting

"Counts" means one of two related rules. The association rule decides whether an entity is linked to a video. The
stored-counter rule decides `mention_count` and `video_count`. They differ only for manual mentions. Both live in
`repositories/entity_mention_repository.py`.

### C1: One rule per kind of count, shared by every surface

A mention that counts as an association on one page counts on all of them.

- **Home:** `_mention_qualifies_as_association` for associations, and `_mention_counts_toward_totals` for the stored
  counters. The latter's docstring explains why manual mentions differ. Both take a stumble through one shared gate,
  `_gap_ok`: it counts when its kinds are all admitted. Which kinds are admitted is read only through
  `gap_kinds_admitted` and `admitted_gap_kind_values` in `models/enums.py`, also by the scan's own counting decision
  (`TextMatch.counts`) and the matcher (Feature 122).
- **The name comparison** (`_folded`) reads text the way detection does: it drops the invisible characters and collapses
  the whitespace that `_fold_diacritics` does (both sets live in `utils/text.py`), then takes `lower(unaccent(...))`.
- **Status:** Enforced: `tests/unit/architecture/test_asr_provenance_contract.py`,
  `tests/integration/api/test_videos_entity_filter_seam.py`, and
  `test_mention_single_source_fitness.py` (`test_what_counts_has_one_home`, `test_admission_is_decided_in_one_place`,
  `test_both_counting_rules_take_a_stumble_by_the_same_gate`). `tests/integration/services/test_gap_mentions.py`
  checks that an admitted stumble shows on every surface and a revoked one on none, and that the scan's counting
  decision equals the database rule.
- **Check:** none on data; C3 checks the stored counters.
- **Receipt:** #262. Surfaces disagreed about whether an entity was in a video. #437: the comparison kept whitespace
  that detection collapsed, so 28 production matches of a name wrapped across a line break, or written with a
  non-breaking space, were stored but never counted (measured 2026-12-30). `TestWhitespaceFoldAgreesWithDetection` in
  `tests/integration/test_accent_insensitive_membership.py` compares the two folds for every whitespace and invisible
  character.

### C2: Clean-up never reduces what counts

When overlapping mentions of one entity are reduced to one (deduplication, repair, rebase), the one kept counts if any
of them did. Per entity and video, counted occurrences drop only when a row is proven stale or is a duplicate of another
counted row.

- **Status:** Enforced for an entity's own name inside its own stumble; one deliberate exception (Feature 122).
  - **The repair and the correction rebase** rank a counted row first. That is guarded by
    `tests/unit/repositories/test_mention_span.py`, and by the `TestWhatCountsIsKept` and `TestAuditMentions` classes in
    `tests/integration/services/test_mention_repair.py`.
  - **`scan --full`, the cross-segment pass and the title scan** keep every counted occurrence of an entity's own
    name: `test_full_scan_keeps_every_counted_occurrence` and
    `test_a_full_scan_over_other_writers_rows_keeps_what_counted` in `tests/integration/services/test_gap_mentions.py`
    check it with the audit and, per occurrence, with `mention_count`. A stumble counts when its kinds are admitted;
    one that is not admitted is not written, so the clean name inside it is found and counts.
  - **The deliberate exception: arbitration between entities.** C2 covers an entity's own counted occurrences, not
    which of two entities owns a stretch of words. Longest-match-wins gives it to the longer name, as before, so
    another entity's shorter name inside it does not count. That longer name can be a fluent name or a stumble,
    written or not.
  - **So a full scan can lower counts that a single-entity scan left.** A single-entity scan writes its entity's
    rows without removing another entity's overlapping row, so both can count until the next `scan --full`
    arbitrates between them. An exclusion pattern added after a row was written works the same way. On a
    production copy (2026-12-01), a full rescan removed 61 such counted (entity, segment) pairs: 57 by arbitration
    and 4 by exclusion, and none involving a stumble. Trace each loss the audit reports to one of these causes.
  - **Not covered:** `--sources description` (one row per distinct text), and the audit's own measure is per
    (entity, segment).
- **Before Feature 122:** two shipped rules conflicted. Longest-match-wins kept a disfluency-gap span over the clean
  name inside it, and the counting rules did not count gap spans (#405). How the field treats disfluent mentions:
  [Disfluency-tolerant matching](entity-name-matching.md#what-the-field-does-and-where-we-stand).
- **Check:** `chronovista entities audit-mentions --save <file>` before the change and `--compare <file>` after it. It
  measures what a known-good snapshot lost, which is the opposite of a violation check.
- **Receipt:** the #426 repair on production, 2026-11-24.
  - 28 occurrences across 21 entities stopped counting, and 6 entities lost a video from `video_count`.
  - Every row-level check passed. The owner found it by looking at an entity's per-video counts.
- **Held on production, 2026-12-02** (Feature 122, #405): `repair-mentions` counted 340 stumbles (218 repeat, 97
  filler, 25 false start). Against the snapshot taken before it, 0 counted occurrences and 0 links were lost, and
  467 counted (entity, segment) pairs and 110 (entity, video) links were gained. The dry run matched the real run,
  and a second run wrote nothing.

### C3: Stored entity counters equal a recount

Each entity's `mention_count` and `video_count` equal a recount of its mentions under the stored-counter rule.

Since Feature 125 a revert removes the mentions its undone correction created and recounts in the same block
(`_rebase_segment_mentions`); `batch_revert` is no longer a producer of its own.

- **Home:** `_entity_counter_recount`, shared by `update_entity_counters` (the writer) and the audit.
- **Status:** Enforced (Feature 121).
  - `tests/unit/architecture/test_counter_producer_fitness.py` holds the counter producer map: every path that writes
    a mention row or an entity's visible names, each a producer, a delegation, an exemption with its reason, or
    counter-only. It fails on an undeclared writer, on a proximity producer that neither recounts nor is exempt, and
    on a recount out of P1's order or after the commit that made its change durable.
  - Each producer has a behavioural test through its real entry point, in
    `tests/integration/services/test_counter_producers.py` or the test the map names.
  - The same guard makes every recount also refresh the aliases' `occurrence_count`, which the entity page shows, or
    declare why it cannot change. A full scan of named videos no longer recounts the library, so nothing repairs a
    missed one until the next library scan or `chronovista entities recount`.
  - Out of the guard's sight, by design: the entities a recount is given (the behavioural tests check them), and a
    commit made by leaving a context manager.
- **Check:** `C3-entity-counters`. It held on 2026-11-27.
- **Receipt:** #89, and the v0.122.0 counter fix. The 2026-11-26 invariant sweep found nine paths that changed counter
  inputs and recounted nothing: alias and name edits, classify, re-download, and two batch paths that recounted only
  after their commits.

## Tags

### G1: Tag aliases sit on live tags, with their tag's form

No alias belongs to a merged tag, and every alias of any other tag has that tag's normalized form. Deprecating a tag
keeps its aliases by design, and they keep its form.

- **Home:** the database. `fk_tag_aliases_tag_form` is a foreign key from `(canonical_tag_id, normalized_form)` to the
  tag's `(id, normalized_form)`. The rule's query form is `alias_form_differs()`, shared by the check, the repair and
  the key's violation count.
- **Status:** Enforced (Feature 121). The 7 aliases measured on 2026-11-27 were repaired on production on
  2026-11-29, the key is validated there, and the check held on 2026-11-30.
  - The migration adds the key `NOT VALID`, so it checks every new or changed alias at once.
    `chronovista tags repair-orphans` fixes the existing aliases and then validates the key.
  - A write the key refuses prints a fixed message, never the alias's text.
  - The alias-to-entity association ignores aliases on merged tags, because an undo can put aliases back on one.
- **Check:** `G1-alias-placement`.
- **Receipt:** #184 (13 orphaned aliases; two association paths disagreed), and #393.

### G2: A merged tag points to another tag and owns nothing

A merged tag has a target that exists and is not itself, keeps no entity link, and owns no aliases. No entity is linked
to more than one active tag.

- **Status:** Partly enforced: Pydantic validators on the create path only. It held on 2026-11-27.
- **Check:** `G2-merge-state`.
- **Receipt:** the Feature 064 merge rules; the 0.65.0 fix that made undoing a merge restore the entity link.

### G3: Active tag counters equal a recount

Each active tag's `alias_count` is its number of aliases. Its `video_count` is the number of distinct videos tagged with
one of its aliases' raw forms. A merged tag's counts are deliberately frozen.

- **Home:** `tag_alias_count_query` and `tag_video_count_query`, shared by every writer and the audit. They are
  guarded by `tests/unit/architecture/test_tag_recount_single_source_fitness.py`.
- **Status:** Enforced (Feature 121): `tags recount` writes 0s and leaves merged tags alone, and the orphan repair
  recounts the tags it moves aliases to. `tags recount` repairs drift from before Feature 121; its dry run equals its
  real run, and a second run changes nothing. The 7 tags measured on 2026-11-27 were repaired on production on
  2026-11-29, and the check held on 2026-11-30.
- **Check:** `G3-tag-counters`.
- **Receipt:** the 2026-11-26 invariant sweep. The orphan-alias repair (#185) moved aliases without recounting.

## Transcript proximity

### P1: Mark the scope stale before removing or re-pointing a mention

Any write that removes or re-points a transcript mention marks the transcript's proximity scope stale first, in the
same transaction. Every correction path takes locks in this order, so a writer that does not can deadlock with them.

- **Status:** Enforced: the producers are counted exactly in
  `tests/unit/architecture/test_proximity_single_source_fitness.py`, and the counter guard checks each producer's order
  (scopes, then counters, then transcripts, each before its commit). Feature 121 reordered the writers that had it
  wrong: the scan, re-download, the entity rename and its undo, and the undo of an alias delete; undo-classify now
  marks its scopes too.
- **Check:** none on data; that guard.
- **The global order** (Feature 120, amended by Feature 125): segment locks (key order), then scopes, then entity
  counters, then transcripts (the finalizer locks them in key order), then commit. Every writer of a segment's
  correction history locks its segments first (`lock_for_history`, FOR NO KEY UPDATE, in id order), and a transaction
  touching several (a batch chunk, a cross-segment pair) locks them all before its first write. The finalizer guard
  checks that every batch commit point marks its scopes before it finalizes, that apply and revert lock before
  anything else, and that every batch chunk locks its segments before its first write or scope.
- **Reverts remove what they undo** (Feature 125, FR-023): a revert, single or batch, removes the mentions its undone
  correction created, inside its own P1-ordered block (scopes, delete, recount). The two batch-revert cascades that
  did this before the revert are gone.
- **Receipt:** Feature 117 (proximity kept current). A review of the #426 repair found it writing in the opposite
  order. Feature 125: 4 production segments held duplicate first corrections, because the history lock was taken on
  history rows and an empty history locks nothing; and a batch chunk that took S1, a scope, then S2 deadlocked with a
  single correction on S2 (reproduced by `TestBatchChunkLocksItsSegmentsFirst`).

### P2: One rule for which mentions are evidence

The evidence panel and the proximity computation use the same mentions.

- **Home:** `positioned_transcript_mention_qualifies` (three call sites).
- **Status:** Enforced: `test_proximity_single_source_fitness.py`. The rule includes admitted stumbles (Feature 122),
  so the proximity rule version derives from the admitted kinds (`122.1+<kinds>`): a release that changes them marks
  every scope stale. The base was bumped to 122.1 when the name comparison changed (#437). On production on 2026-12-02 the API's worker recomputed all 3,384 scopes under
  `122.0+false_start,filler,repeat` by itself, in 8½ minutes.
- **Check:** none on data; that guard.
- **Receipt:** Feature 117.
- **Readers since Feature 123:** the graph layer's per-entity read and its "no transcript evidence" check both read
  mentions through `pair_qualifying_mentions`, so the call sites stay at three; the guard names every reader.

### P3: Proximity is keyed per segment pair

`uq_entity_pair_proximity_instance` is per segment pair, so duplicate mentions inside one segment do not change
proximity. A change to that key makes M2 matter for proximity too.

- **Status:** Enforced by the schema.
- **Check:** none on data; the unique constraint.
- **Receipt:** the first #426 write-up assumed duplicates inflated proximity. They do not.

### P4: The graph edge and the evidence panel agree about a pair

For any pair and window, the graph's transcript proximity edge and the evidence panel report the same qualifying
videos, the same video count and closest gap, and the same pending state. The graph reads every partner of an entity
at once and the panel reads one pair's passages, so they are two reads by necessity; this keeps them one behaviour.

- **Home:** the keep rule `_qualifying_anchors` in `repositories/entity_pair_proximity_repository.py`: a stored
  record counts while both of its anchor segments still hold a qualifying mention. The panel executes it
  (`pair_comentions`); the graph's `entity_partner_videos` joins it. "Updating" is decided by `_scope_health` for
  both (`pair_scope_health`, `entity_scope_health`). The graph's read scans the entity's records once and hands
  the scopes they touch to `entity_scope_health`, and a test checks that equals reading the scopes again.
- **Holds while P1 holds.** In a current scope the keep rule keeps every record, because every write that changes
  mentions, exclusions or visible names marks its scopes stale first (P1). So the graph counts current scopes from
  stored records and applies the keep rule only to records in scopes that are pending, failing or never computed
  (owner decision, Feature 123: re-checking every record took 5.3 s for the busiest entity). A write that skipped
  P1 would make proximity itself wrong, and the graph and panel could then differ for that scope.
- **Status:** Enforced: `TestGraphAgreesWithPanel` and `TestEntityHealthMatchesPairHealth` in
  `tests/integration/services/test_graph_proximity_layer.py`, on fixtures in exactly the states where the two reads
  could differ (an anchor mention removed, an exclusion added, a pending scope, two languages with different gaps,
  a dropped record that widens a gap, the explored entity's own mention removed, a gap on the window boundary,
  records whose transcript was never computed), built from both sides of the stored pair order, at every window;
  the companion list's agreement with the panel in `tests/integration/api/test_proximity_partners_api.py`. Mutation-verified. The keep rule's readers are pinned by
  `test_every_passage_panel_reader_goes_through_the_qualifying_helper`.
- **Check:** none on data. In the converged state the two reads agree by construction (measured 2026-12-02:
  0 of 2,008,433 records lacked their anchor mention, 0 scopes pending), so a data check over current scopes would
  always pass having tested nothing, and the audit has no "nothing examined" outcome to say so.
- **Receipt:** Feature 123 (milestone acceptance example 9). The per-entity read Feature 117 shipped counted stored
  records without the keep rule, so while a scope was pending the graph and the panel could disagree.
- **Explained in:** [The graph layer](transcript-proximity.md#the-graph-layer-transcript-partners-in-explore).

## Review verdicts

### V1: One verdict per pair, and the graph shows exactly that verdict

A pair of entities has at most one review verdict, in one home, and it is a value in the verdict set.
The verdict lives on the pair's relationship candidate, or in `pair_verdicts` when the pair is not a
candidate. Every reader gets it through one lookup, and the graph's reviewed layer is derived from that
lookup: each verdict gives the edge `GRAPH_EDGE_FOR_VERDICT` names, artifact gives none.

- **Home:** `RelationshipCandidateRepository._verdicts()`, read through `review_status_for` (the
  proximity filters), `all_verdicts` and `verdict_counts` (the graph loader). The verdict-to-edge
  mapping is `GRAPH_EDGE_FOR_VERDICT` in `models/relationship_candidate.py`.
- **Status:** Enforced (Feature 124).
  - `tests/unit/architecture/test_review_verdict_single_source_fitness.py` pins every reference to a
    pair's verdict, and keeps the second home and the lookup inside the repository.
  - `tests/unit/architecture/test_review_verdict_contract.py` fails when a verdict kind has no graph
    treatment.
  - `scripts/graph/load_reviewed.py` replaces the reviewed layer on every run, then compares the graph's
    edges per type with the record's verdicts per kind. On any difference it exits non-zero and leaves
    the graph unservable (Feature 113's serving state) until a reload passes.
  - Edge types are shared between layers, so readers and wipers select the reviewed layer by
    `layer='reviewed'`, never by type alone (#452, #453). Connect's relationship-verdict read
    filters on it, and the semantic loader's wipe deletes only its own `layer='wikidata'` edges.
    Both are pinned in `test_review_verdict_contract.py` and `test_graph_serving_state_bracket.py`.
  - A generation run moves a pair verdict onto the pair's new candidate in its own transaction
    (#450). `tests/integration/services/test_verdict_promotion.py` drives both generators, the
    duplicate and conflict cases, the dry run (D2) and a second run (D3).
  - `tests/integration/repositories/test_verdict_lookup.py` and
    `tests/integration/services/test_graph_proximity_layer.py` (`TestSecondHomeVerdict`) drive both homes
    through every reader.
- **Check:** `V1-one-verdict-per-pair`. It reports a `pair_verdicts` row whose pair has a candidate row,
  and a stored status outside the verdict set in either home. Keys are `<entity>__<entity>:<reason>`.
- **Kept by `candidates relationships generate` (#450):** regeneration can make a pair with a
  `pair_verdicts` row into a candidate. Both generators then call `promote_pair_verdicts` in the run's
  own transaction. An unreviewed candidate takes the verdict with its reviewer, date and provenance; a
  candidate already holding the same verdict makes the row a duplicate. Either way the `pair_verdicts`
  row is deleted, so V1 holds after the run, and the run's summary counts the moves. A candidate
  holding a different verdict is left alone and counted as left; V1 still reports it as
  `second-home-on-candidate`, and resolving it is the owner's choice. Feature 124 shipped this as
  "report, don't move"; until #450, a before-and-after audit around `generate` failed on these keys.
- **Known gap:** entities cannot be merged today, but a future entity merge must re-point or report
  verdicts in both homes, or a pair can end up with two.
- **Rule version:** V1's is 1. A change to the verdict set changes what V1 reports, so bump it then.
- **Receipt:** #446. Before Feature 124, verdicts came from one file through two scripts that translated
  it differently. The graph held 47 verdicts that the record did not, because their pairs were not
  candidates, and the record held artifact verdicts that the graph did not. The Feature 123 smoke test
  showed it on screen: a pair reviewed as a coincidence kept its reviewed edge in the graph while
  "Hide pairs I've reviewed" was on.

## Changing production data

### D1: Data repairs are operator commands, not migrations

The app container runs `alembic upgrade head` on every start, so a data change inside a migration would run on
production unannounced, with no dry run and no backup.

- **Status:** Not yet enforced (convention).
- **Check:** review: a migration with data changes needs a stated reason.

### D2: A dry run reports exactly what the real run does

- **Status:** Partly enforced. It is enforced for `repair-mentions`
  (`test_mention_repair.py::...::test_a_dry_run_report_equals_the_real_runs_field_by_field`), for `repair-metadata`
  (`TestRepairMetadata`, in one chunk and several), for the tag merge preview (`test_preview_equals_actual_merge`), and
  for `tags recount` and `tags repair-orphans` (`TestRecountRepair` and `TestRepairOrphans` in
  `tests/integration/services/test_tag_integrity.py`, Feature 121). For other bulk commands (scan, enrich, recover, seed, the whitespace
  backfill), tests show only that a dry run writes nothing.
- **Check:** each command's own test.
- **Receipt:** the #426 repair: its production dry run and real run agreed exactly. #293: a dry run projected 94,794
  where the real run did 90,294.

### D3: A second run changes nothing

- **Status:** Partly enforced: `repair-mentions` (`test_a_second_run_changes_nothing`, confirmed on production on
  2026-11-24), `repair-metadata` (`TestRepairMetadata`), the whitespace backfill, and
  `tags recount` and `tags repair-orphans` (Feature 121). Other bulk commands are not covered.
- **Check:** each command's own test.

### D4: Before production, compare what users see

A change to production data is validated on a production copy by comparing the numbers users see, not only the tool's
own measures: counted occurrences and associations per entity and video, and the stored counters. Take a backup first.

- **Status:** Partly enforced. `audit-invariants --save` and `--compare` make the comparison mechanical; running it
  around a change is still process.
- **Check:** the procedure in "How to use it".
- **Receipt:** C2. The tool's own measures (stale 0, duplicates 0, idempotent) all passed while counted occurrences
  fell.

## The public repository

### R1: No library content in committed artifacts

These never appear in code, tests, docs, commit messages, or issue, PR or release text:

- entity names;
- video titles;
- the owner's account identifiers;
- the library's video, channel and playlist IDs;
- Wikidata QIDs.

- **Status:** Partly enforced.
  - **What runs:** `scripts/utilities/check_private_terms.py` runs as a pre-commit and commit-msg hook. It checks added
    lines for library names, and for identifiers matched by salted hash. `make pre-push` runs it over every tracked file
    (`--tree`).
  - **Known gaps:**
    - an identifier split across lines, base64-encoded, or broken by an invisible character is not caught;
    - channel handles and titles are not listed;
    - QIDs are not covered;
    - the term list is local, so CI cannot run the check.
- **Check:** `python scripts/utilities/check_private_terms.py --tree`.
- **Receipt:** the owner's own account identifier was found in 9 tracked test files on 2026-11-26. It had been there
  since August, because the term list held names only. The 2026-11-27 triage took the tree to zero findings.
