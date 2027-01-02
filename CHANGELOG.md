# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.144.12] - 2027-01-01

A scan that fails partway updates the page and explains itself.

### Fixed

- **After a failed scan, the page shows what the scan had already saved.** A scan saves one batch at
  a time, but the page refreshed its counts only after a scan that succeeded, so it could show the
  old ones for up to five minutes. The same goes for a scan lost to a server restart.
- **A failed scan no longer shows raw database text.** The page says that the scan stopped and asks
  you to scan again. The full error is in the server log.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.11] - 2027-01-01

Scanning one entity takes seconds instead of minutes.

### Changed

- **A scan of one or a few entities reads only the text that could hold their names.** It read every
  transcript segment in the library. On a library of 4.2 million segments, the transcript part of a
  one-entity scan went from about 210 seconds to about 4, and for the most-mentioned entity from
  560 to about 73. It finds the same mentions. A resumed scan, a language filter and a full rescan
  work as before.
- **Every scan spends less time preparing text and checking exclusion patterns.** Exclusion patterns
  were searched for again for each match, which was slow for an entity with many mentions in one
  video.
- **The "skipped" totals of a one-entity scan can be lower.** Names skipped for a longer name or an
  exclusion pattern were counted again when the scan looked for names split across segments, and
  fewer transcripts are now read for that.
- **While such a scan runs, its segment count covers only the text it reads.** It shows the whole
  library once the scan completes.
- **The entity and video pages say that a scan is "usually under a minute".** They said that it can
  take a few minutes.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.10] - 2027-01-01

A scan that missed some of your text says so.

### Fixed

- **The page no longer says "Scan complete" when part of the scan failed.** It now says that the
  scan is incomplete, with what was found so far, and asks you to scan again. What the scan did
  reach is saved as before. The API's scan result has a new field for this, `failed_batches`: the
  number of batches of text left unscanned.
- **A read that fails and then works on a retry no longer counts as a failure.** Nothing was missed,
  but the command line said "Scan Complete (with failures)".
- **The user guide no longer says that an interrupted scan changes nothing.** A scan saves one batch
  at a time, so it keeps what it finished.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.9] - 2026-12-31

You can leave a page while it scans, and its result is there when you come back.

### Added

- **An API lookup for the latest scan of one entity or video:** `GET /entities/{entity_id}/scan`
  and `GET /videos/{video_id}/scan-entities`. They return the newest scan job, running or finished,
  or `null` when there is none.

### Changed

- **A scan's result stays on screen until you dismiss it or leave the page.** It used to disappear
  after three seconds.

### Fixed

- **A page finds its scan again after you leave it or reload.** The button looked idle while the
  scan was still running, and the result never appeared. Now it shows "Scanning..." and then the
  result, or the error if the scan failed while you were away
  ([#483](https://github.com/aucontraire/chronovista/issues/483)).
- **The counts refresh when a scan ends, whichever page you are on.**
- **A scan is followed while its browser tab is in the background.**
- **Two scans at once each show their result on their own page.** Only the later one did.
- **The button no longer stays on "Scanning..." if the server restarts during a scan.** The page
  says that the scan stopped.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.8] - 2026-12-31

The Scan buttons say what they do, and their message says what the scan found.

### Changed

- **The buttons say "Scan", not "Rescan".** On a video page it is now "Scan for Entity Mentions",
  and on an entity page "Scan for Mentions", whether or not you have scanned before. What they do
  is unchanged.
- **The message after a scan says what was found, not how many mentions were written.** A video
  page shows "Scan complete. 43 entities found in this video." and an entity page "Scan complete.
  Found in 212 videos." The old "Rebuilt N mentions" had come to mean mostly new mentions, since a
  full rescan leaves the ones that are already right alone.

### Fixed

- **An entity page no longer says "No mentions found" when nothing had changed.** Since 0.144.6,
  scanning an entity whose mentions were all up to date could say so. The mentions were never
  affected.
- **Each entity and video is counted once.** One found both in the transcript and in the title or
  description was counted twice in the message and the API. The command line took the larger of
  the two counts, which was too low when they found different ones
  ([#481](https://github.com/aucontraire/chronovista/issues/481)).
- **Names found only across two segments are counted,** and so are names a correction had already
  recorded.
- **A scan's progress and message stay with the entity or video it was for.** Opening another entity
  while a scan ran showed "Scanning..." there, and then the first entity's result.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.7] - 2026-12-31

Scanning one video for entity names finishes sooner, and alias counts are right straight away.

### Changed

- **Scanning a single video no longer recounts every entity in the library.** A video page's Scan
  button ended by recounting all entities, once for the transcript and once for the title and
  description, although a scan of one video changes only the entities whose mentions in it changed,
  and those are already recounted as it goes. Full rescans of a single entity or the whole library
  still recount everything in their scope.
- **`transcript normalize-whitespace --apply` is faster for the same reason.** It rescans each
  video it changes.

### Fixed

- **An alias's occurrence count is updated when it changes, not at the next scan.** Adding or
  renaming an alias, linking or unlinking a video by hand, and classifying a tag as an existing
  entity updated the entity's counts but not the alias's. The entity page, and the warning shown
  before deleting an alias, could show an old number until a scan corrected it.

### Upgrade

No migration, and no rescan needed. Rebuild the app container. If you linked videos by hand or
edited aliases since your last full scan, run `chronovista entities recount` once to correct their
alias counts.

## [0.144.6] - 2026-12-30

A full transcript rescan is much faster, because it only writes what changed.

### Changed

- **`scan --full` leaves mentions that are already right alone.** It used to delete and re-insert
  every transcript mention, even when the new row was the same as the old one. That made every
  entity look changed, so each batch recounted all of its entities over every mention they have
  in the library, which took most of the scan's time. It now compares what it finds with what is
  stored, and deletes, inserts and recounts only what differs. On a large library (4.2 million
  segments, 2,607 entities) a full transcript rescan with little to change took 74 minutes, against
  an estimated 4 hours before. A rescan with much to change gains less.
- **Unchanged transcripts keep their proximity results.** A full rescan no longer makes the
  background worker recompute transcript neighbours for transcripts it did not change.
- **For transcripts, "Mentions found" under `--full` now means newly written mentions.** Ones
  that were already right are counted under "Mentions skipped", as in a normal scan.
- **A normal scan no longer recounts entities for names split across segments** that it had
  already recorded.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.5] - 2026-12-30

Scanning for entity names is much faster, and finds the same names.

### Changed

- **The entity scan no longer tries every name on every text.** It searched each transcript
  segment, title and description for every name in the library, though a typical segment shares
  a word with only about ten of them. It now looks up which names share a word with the text and
  searches for those only. On a library with 2,607 entities, matching a segment is about 47 times
  faster and matching a video's title and description about 12 times faster, with identical
  results. A whole scan gains less, because it also reads and writes the database.

### Fixed

- **A name split across two transcript segments was missed when it was written with the Turkish
  dotless ı** in one place and an ordinary i in the other. The rest of the scan already matched
  the two.

### Upgrade

No migration, and no rescan needed. Rebuild the app container.

## [0.144.4] - 2026-12-30

A name written across a line break, or with an unusual space, now counts.

### Fixed

- **Some names were found but never counted.** The scan finds a name even when its words are
  separated by a line break, a non-breaking space or a double space, or broken by an invisible
  character, because it tidies the text before matching. Whether a found mention counts is
  decided by comparing its text with the entity's names, and that comparison did not tidy the
  text. So such a mention was stored but added nothing to the entity's counts, its list of
  videos or its transcript neighbours
  ([#437](https://github.com/aucontraire/chronovista/issues/437)). The comparison now tidies
  both sides the way the scan does. Nothing that counted before stops counting.

### Upgrade

No migration. Rebuild the app container, then run `chronovista entities recount` so the stored
counts include these mentions. Transcript neighbours are recomputed automatically in the
background after the restart, which takes a few minutes.

## [0.144.3] - 2026-12-29

A correction that touches a very large number of segments no longer fails.

### Fixed

- **Locking a very long list of segments failed.** Before a correction is written, its segments
  are locked so that two writers can't change one segment at once. They were locked in a single
  database statement, and a statement can carry at most 32,767 values, so a correction over more
  segments than that would have failed with "the number of query arguments cannot exceed 32767"
  ([#460](https://github.com/aucontraire/chronovista/issues/460)). No current path sends that
  many (a batch correction locks at most a few hundred segments at a time), so nothing failed in
  practice. The segments are now locked in pieces, still in id order, so two writers still can't
  deadlock.

### Upgrade

No migration. Rebuild the app container.

## [0.144.2] - 2026-12-29

A large rescan no longer crashes at the default batch size.

### Fixed

- **The title and description scan crashed on a large library.** With the default `--batch-size
  500` it could stop with "the number of query arguments cannot exceed 32767"
  ([#473](https://github.com/aucontraire/chronovista/issues/473)). Mentions were saved in one
  database statement per batch, and a statement can carry only so many values. They are now saved
  in pieces that fit, still all-or-nothing per batch. This covers every path that saves mentions in
  bulk: the scans, the mention repair and batch corrections.

### Upgrade

No migration. Rebuild the app container. `--batch-size 100`, recommended in 0.144.1, is no longer
needed.

## [0.144.1] - 2026-12-28

A name written with a curly apostrophe is now found.

### Fixed

- **A name written with a curly apostrophe was not found.** Mention detection treated the
  typographic apostrophe (’), which phones and word processors insert, as different from the
  keyboard one ('). An alias such as "Acme's Widget Works" therefore missed a description, title or
  transcript that wrote "Acme’s Widget Works", and the video was not linked to the entity. The
  apostrophe look-alikes now match the keyboard apostrophe, the same characters the database
  already treats as one when it shows an entity's videos.

### Upgrade

No migration. Rebuild the app container. Detection changes only for new scans, so to pick up
names already missed, rescan titles and descriptions:
`chronovista entities scan --sources title,description --batch-size 100`.

- **Use `--batch-size 100`.** On a large library the default of 500 can crash with "the number of
  query arguments cannot exceed 32767" ([#473](https://github.com/aucontraire/chronovista/issues/473)).
  Nothing is lost when it does, and rerunning is safe: the scan only adds mentions.
- **The rescan can add more than this fix.** It also writes any title and description mentions an
  earlier scan never did, such as those in videos added since your last full scan, or those found by
  aliases added later. Each one matches under rules that were already in place.
- **`--dry-run` lists every match, including mentions you already have**, so its count is not the
  number of rows a real run will add.

## [0.144.0] - 2026-12-28

Give a crowded graph room, or pull a sparse one together.

### Added

- **A Spacing control for the Force layout in Explore** ([#469](https://github.com/aucontraire/chronovista/issues/469)).
  A **Spacing** menu offers **Compact**, **Normal** (the default, and the layout as before),
  **Roomy** and **Spacious**. A change spreads out or tightens the picture you are looking at,
  keeping its arrangement, and then fits it to the view. It is offered in every Explore view drawn
  with Force; in the shared view it sits after the Layout menu and is hidden while Band is chosen,
  which it does not change. Each spacing keeps its own arrangement of a view, so going back to a
  spacing brings back the picture you left, and Explore now remembers more arrangements while you
  switch views (16, up from 8). The choice is kept in the page address and stays when you change
  entities. See
  [Spread out a crowded graph](https://aucontraire.github.io/chronovista/user-guide/connection-explorer/#spread-out-a-crowded-graph).

### Fixed

- **An arrangement could be remembered under the wrong view.** If a layout finished just as you
  switched views in Explore, its picture could be saved under the view you were switching to, and
  come back there later. An arrangement is now always remembered under the view it was drawn for.

### Upgrade

No migration and no data change. Rebuild the app container.

## [0.143.0] - 2026-12-27

Read what two entities share in order, instead of as a cluster.

### Added

- **A Layout menu for the shared view, with a Band layout** ([#469](https://github.com/aucontraire/chronovista/issues/469)).
  With "Only partners shared by both seeds" ticked, a **Layout** menu offers **Force** (as before)
  and **Band**. Band puts the first entity on the left, the second on the right, and the shared
  partners in columns of up to 12 between them, in the list's order, reading down and then
  across, with every name shown. A partner keeps its place when more are added after it, and
  nodes that are not shared partners are placed outside the band. Each layout keeps its own
  arrangement when you switch, and the choice is kept in the page address. See
  [Lay the shared partners out in order](https://aucontraire.github.io/chronovista/user-guide/connection-explorer/#lay-the-shared-partners-out-in-order).

### Fixed

- **Switching views showed the previous view's arrangement.** In Explore with two entities,
  ticking or unticking "Only partners shared by both", or listing the entities the other way
  round, could redraw the previous view's positions instead of laying out the new one, and
  switching while a layout was still settling could save its half-finished positions. Each view
  now gets its own arrangement.

### Upgrade

No migration and no data change. Rebuild the app container.

## [0.142.0] - 2026-12-24

See what two entities have in common in the Connection Explorer, without the rest of their
neighbourhood in the way.

### Added

- **Only partners shared by both seeds** ([#443](https://github.com/aucontraire/chronovista/issues/443)).
  With two entities in Explore, a new checkbox reduces the graph to the two of them and the
  entities, categories and Wikidata items connected to both, on whichever layers are on. A
  partner can be linked to one entity in one way and to the other in another, for example by an
  imported relationship to one and by transcripts to the other. The count says how many there
  are ("Showing n of N" when there are more than the graph draws), and a list pages through all
  of them, so none is hidden by the graph's size limit. To stay readable, each partner has one
  line to each entity, and lines show their connections only when hovered or selected. Each entry
  in the list shows its connection to each
  entity side by side, and each transcript connection opens its passages. The setting, and which
  layers are on, are kept in the page address. See
  [Finding what two entities have in common](https://aucontraire.github.io/chronovista/user-guide/connection-explorer/#finding-what-two-entities-have-in-common).
- **`shared` on `GET /api/v1/graph/neighborhood`, and `GET /api/v1/graph/shared-partners`.** With
  `shared=true` and two seeds, the neighbourhood holds the two seeds and the first `limit`
  partners they share, with `shared` (counts) and `shared_first_page`; the new endpoint pages
  through every shared partner in the same order. Optional and additive: without `shared`, every
  neighbourhood response is unchanged.

### Changed

- **Two entities are laid out apart, the same way every time.** In Explore, the first entity is
  placed on the left and the second on the right, with the partners they share settling between
  them, instead of a random layout that often put two busy entities close together. The same
  graph looks the same on every load, so a view can be shown again exactly. One-entity and
  Connect layouts are unchanged.

### Fixed

- **Screen readers hear the new count when you change what Explore shows.** Turning a layer on
  or off, or ticking or unticking "Only partners shared by both", now announces the new count
  once it has loaded, for example "Showing 60 of 154 nodes". Before, turning a layer on or off
  announced nothing, and the shared count could go unannounced.

### Upgrade

No migration and no data change. Rebuild the app container.

## [0.141.0] - 2026-12-19

Find the segments you corrected or reverted in a transcript, without scrolling through it.

### Added

- **Step through corrected and reverted segments** ([#463](https://github.com/aucontraire/chronovista/issues/463)).
  The transcript toolbar shows **Corrected (N)**, **Reverted (N)** and, when there are both, **Edited (N)**, as soon as
  the transcript opens. Choose one to jump to the first match at or after where you are reading; **Next** and
  **Previous** step through the rest in transcript order, with the full transcript in place around each one. The video
  follows a step if it is playing (and keeps playing) or paused (and stays paused); it is never started. The counts
  follow your corrections and reverts without a reload. Keyboard (Enter, Shift+Enter, Escape) and screen-reader
  announcements are covered. See
  [Finding your corrections in a transcript](https://aucontraire.github.io/chronovista/user-guide/corrections/#finding-your-corrections-in-a-transcript).
- **`edited_only` on `GET /api/v1/videos/{id}/transcript/segments`.** When `true`, lists only segments that are
  corrected or have correction history. Optional and additive: without it every response is unchanged.

### Fixed

- **The transcript panel no longer re-renders in a loop.** The list of loaded segments was rebuilt on every render and
  handed back to the panel, which re-rendered the page again, continuously, while a transcript was open. It is now
  rebuilt only when the segments change.
- **Links to a segment in the first minutes of a video now land on it.** A link into a transcript (from search, or any
  `?seg=` link) whose segment was in the first page of the transcript left the panel at the top. The jump ran before
  the transcript list had attached to its scroll area, and the list then scrolled back to the top. The jump now waits
  until the list is ready, and is made by the list itself, so it also lands centred rather than a few rows too high.
- **The transcript panel no longer scrolls itself or the page.** Its parts did not fit its height, so a jump to a
  segment also scrolled the panel, hiding the language and view tabs, and could scroll the page. The panel's parts now
  fit by construction, the segment list is the only thing that scrolls, and every jump scrolls only that list.

### Upgrade

No migration and no data change. Rebuild the app container.

## [0.140.0] - 2026-12-18

A revert now works like a text editor's Undo: each one steps back one correction, until the
segment reads its original text again.

### Changed

- **Each revert steps back one correction** ([#431](https://github.com/aucontraire/chronovista/issues/431)).
  A revert used to undo the newest record whatever it was, so after one revert the next one
  undid that revert, and repeated reverts toggled between two texts; a segment corrected more
  than once could never return to its original. Now every correction goes on a segment's undo
  stack and each revert takes the one on top off: the segment reads the previous correction, or
  its original text and is no longer counted as corrected. A new correction never brings back
  one you undid. Each revert records which correction it undid, and undoing a correction removes
  the entity mentions that correction created, on every path.
- **The revert confirmation says where it lands.** It reads "Revert to the previous
  correction?" or "Revert to the original?" with the text the segment will read. The history
  marks every undone correction "Undone" and reads each revert as "Undid v2". A new endpoint,
  `GET …/corrections/revert-preview`, answers the question; history items gain
  `reverts_correction_id` and `undone`. All API changes are additive.
- **Batch revert follows the same rule.** By pattern, each segment steps back once per run. By
  batch ID, a segment is stepped back only while the batch's correction is the one on top; a
  segment corrected again after the batch is left alone. The summary, the dry run and the batch
  history page count both cases separately ("corrected again after the batch", "history needs
  repair"), and the dry run lists what each segment returns to. The confirmation states how
  many segments will actually be reverted.
- **Writers of one segment's history no longer race.** Two first corrections applied at the
  same moment could both be stored as version 1. Every writer now locks the segment first, and
  a batch locks all of a chunk's segments before its first write, which also removes a deadlock
  between a batch and a single correction.
- **A segment's history stays reachable after a revert.** The page counted a revert as removing
  a record, so undoing a segment back to its original hid its history button until a reload.
  A revert adds a record, and the count now says so. A segment reverted back to its original
  shows a grey **Reverted** badge, which opens its history, where "Corrected" used to disappear
  and leave it looking untouched.

### Added

- **`chronovista corrections repair-history [--dry-run]`.** Reverts written before 0.140.0 do not
  record what they undid, so a revert on such a segment is refused (409) until this runs once.
  It links older reverts, resolves duplicate first corrections, keeps a revert that undid a
  revert as a repair record, resets any segment whose state differs from its repaired history,
  then validates the database rule that every revert says what it undid. Counts only; the dry
  run reports what the real run does, and a second run changes nothing. See
  [Repair correction history](https://aucontraire.github.io/chronovista/user-guide/data-audit/#repair-correction-history).
- **Audit check `T8-history-derives-text`** (`audit-invariants --check T8`): a segment's
  correction state is what its history derives.
- **`corrections export`** gains `reverts_correction_id` and `undone` columns.

### Upgrade

The release adds a column and a constraint (no data change). After upgrading, save an audit,
back up, then run `chronovista corrections repair-history --dry-run` and
`chronovista corrections repair-history`.

## [0.139.1] - 2026-12-16

### Fixed

- **The graph loaders count the edges they wrote, not the rows they sent**
  ([#455](https://github.com/aucontraire/chronovista/issues/455)). `load_neo4j.py` (co-occurrence),
  `load_semantic.py` and `load_categories.py` match both endpoints of a row before writing its
  edge, so a row whose entity is not in the graph writes nothing. That happens after a partial
  reload, when an entity was added since the last full one. Their "Wrote" line still counted such
  rows. Each loader now counts what each batch wrote and prints how many rows were skipped,
  pointing to a full reload. It is a warning, not an error.

## [0.139.0] - 2026-12-16

A pair you reviewed before it became a relationship candidate now keeps its verdict where the
candidates page can see it.

### Changed

- **`candidates relationships generate` moves a pair's verdict onto its new candidate**
  ([#450](https://github.com/aucontraire/chronovista/issues/450)). A verdict on a pair that is not a
  candidate is kept in the pair-verdict record. When a run, on either channel, made that pair a
  candidate, the verdict stayed behind: it still counted everywhere else, but the candidates page
  showed the pair unreviewed and the V1 audit reported it. The run now moves the verdict onto the
  candidate, with its reviewer, date and provenance, in the same transaction, and removes a
  pair-verdict row that only repeats the candidate's own verdict. A candidate holding a different
  verdict is left unchanged and reported. The run's summary counts verdicts moved, duplicates
  removed and pairs left; `--dry-run` reports the same counts and writes nothing.

## [0.138.1] - 2026-12-15

Two fixes to how the graph tells its layers apart. Edge types are shared between layers, so only an
edge's layer says who wrote it.

### Fixed

- **Connect counts only your reviewed edges as verdicts**
  ([#452](https://github.com/aucontraire/chronovista/issues/452)). It read any
  `ASSOCIATED_WITH`, `COVERS` or `CO_CAST` edge between two entities as a reviewed relationship,
  whichever layer wrote it. Only the reviewed loader writes those types today, so nothing showed
  wrong yet; an edge of the same type from another source would have.
- **`scripts/graph/load_semantic.py --wipe-semantic` deletes only the semantic layer**
  ([#453](https://github.com/aucontraire/chronovista/issues/453)). It deleted every edge that was
  not co-occurrence, which took the reviewed and category layers with it; run on its own, it left
  the graph without them until the next full reload. Its closing count of semantic edges had the
  same fault and now counts only the semantic layer. `reload_all.sh` was not affected.

## [0.138.0] - 2026-12-14

Your review verdicts now have one record, the library, and every screen reads it. Before, the
graph took its reviewed edges straight from the review file while the transcript filters read the
library, and the two copies disagreed: 47 verdicts existed only in the graph, and a pair reviewed
as a coincidence could keep its reviewed edge while "Hide pairs I've reviewed" was on
([#446](https://github.com/aucontraire/chronovista/issues/446)).

### Added

- **`chronovista candidates relationships import-verdicts --file <file> [--dry-run]`**, a one-time
  import of review verdicts into the library. A pair that is a relationship candidate gets its
  verdict on the candidate; any other pair is kept in a new pair-verdict record. It validates the
  whole file first and writes in one transaction; its dry run reports exactly what the real run
  writes, and a second run changes nothing. It exits 1 on an invalid file and 2 when a candidate
  already holds a different verdict from another source, writing nothing in either case. See
  [Find novel relationships](https://aucontraire.github.io/chronovista/user-guide/relationship-candidates/).
- **Audit check `V1-one-verdict-per-pair`** (`chronovista audit-invariants --check V1`). It
  reports a pair whose verdict is stored in both places, and any stored verdict outside the
  verdict set. A new register entry, V1, states the rule and how it is enforced.

### Changed

- **The graph's reviewed layer is derived from the library.** `scripts/graph/load_reviewed.py`
  reads the verdicts through the same lookup as the transcript filters, replaces the whole layer
  on every run, and then checks that the graph's reviewed edges match the library's verdicts per
  type. A mismatch fails the reload and leaves the graph marked not servable until a reload passes.
  Edge type names are unchanged. Edges now carry the candidate's current evidence (shared videos,
  lift) rather than an October snapshot, and none for a pair that is not a candidate. The
  `verdict` property holds the verdict's name instead of a one-letter code; nothing in the app reads
  it. `--wipe-reviewed` is still accepted but no longer needed.
- **The transcript filters see every verdict**, including those on pairs that are not candidates.

### Fixed

- **A pair gets the same review verdict on every screen**
  ([#446](https://github.com/aucontraire/chronovista/issues/446)): Explore's transcript filters and
  badges, its verified layer, and Connect now read one record.
- **The "Hide transcript edges of pairs I've reviewed" help text** no longer says reviews exist only
  for pairs sharing five or more videos; imported verdicts also cover pairs below that bar.

## [0.137.1] - 2026-12-12

### Fixed

- **Enrich Metadata is offered again whenever an available video still needs enriching.** The
  onboarding page compared enriched videos against available ones, but its enriched count also
  included videos that were enriched before they went unavailable. Each of those offset one new
  video still waiting, so after a new export the step could show as done with videos left
  un-enriched. The enriched count now covers available videos only, so the step's number can
  be lower than before.
- **Search highlighting marks the whole word when one search word starts another** (#425). With a
  query such as `learn learning`, the highlight could stop at "learn" and leave "ing" plain,
  depending on the order of the words. The longest matching word now wins.

## [0.137.0] - 2026-12-02

The Explore view can now show which entities are discussed close together in your transcripts,
including pairs that share a single video, and open the passages behind any of them. This
transcript proximity layer replaces the old "co-occurs in transcripts" edge in Explore. The
old edge counted two shared videos with no notion of time, as of the last graph export, so a
pair discussed together in one video never appeared, and the graph could disagree with the
evidence panel about the same pair. See
[See how two entities connect](https://aucontraire.github.io/chronovista/user-guide/connection-explorer/).

### Added

- **A transcript proximity layer in Explore.** Each explored entity is linked to the entities
  mentioned within a chosen window of it (15, 30, 60 or 120 seconds) in at least one video,
  read live from the library. Each edge says how many videos support it, and partners are
  ordered by that count, never by "relevance". Partners missing from the exported graph are
  drawn too, from library data.
- **Controls for the layer**: the window (one setting, shared with the evidence panel), a
  supporting-video range with presets (One video, 1–2 videos, All), and a sentence that says
  what is shown. Every setting is kept in the page address.
- **"No direct imported relationship"** hides the transcript edge to partners already linked
  by a relationship imported into this library, in either direction, or reviewed as a real
  relationship. Pairs reviewed as coincidence or artifact stay visible with a badge, because
  those verdicts were judged on titles and descriptions only. **"Hide transcript edges of pairs
  I've reviewed"** hides the transcript edge of every reviewed pair. Both act on the transcript
  layer only; a partner another layer draws stays on the graph.
- **A companion list** pages through every matching partner in the graph's order, when an
  entity has more than the graph shows. A partner can be added to the graph from it, and the
  graph says how many it shows of how many match.
- **Opening a pair's evidence from the graph**: click a transcript edge, or use "Show
  evidence" in the table or the companion list, and the evidence panel opens for that pair at
  the graph's window without changing what is explored.
- **`GET /api/v1/graph/proximity/partners`** and **`GET /api/v1/graph/proximity/pair`**
  (one pair under the layer's settings, read as the evidence panel reads it), both needing
  only the library database, and new parameters on
  `GET /api/v1/graph/neighborhood` (`edge_types=proximity`, `window`, `min_videos`,
  `max_videos`, `exclude_related`, `hide_reviewed`, `proximity_limit`).

### Changed

- **The graph and the evidence panel now report the same videos, counts and pending state for
  a pair** (new invariant P4). While a transcript is being recomputed, both say so, and the
  graph refreshes itself until it is done; nothing pending is shown as zero.
- **The remaining co-occurrence layer in Explore** is labelled "Co-occurrence (titles,
  descriptions, tags, manual)". Connect mode still uses the old transcript edge for paths,
  now labelled "mentioned in the same videos", in the app and the CLI.
- **One shared segmented control** replaces three copies of the same markup
  ([#423](https://github.com/aucontraire/chronovista/issues/423)).
- **The relationship-candidate check and the graph filter share one definition** of a direct
  imported relationship. Two entities sharing a Wikidata id now resolve in a fixed order;
  the owner's library had none (measured 2026-12-02), so no candidate changed there.

## [0.136.0] - 2026-12-01

A name the speaker stumbled over (*"Quade uh Marlowe"*, *"Quade Quade Marlowe"*,
*"Quade Mar Marlowe"*) can now count as a mention of that entity, on every page and in
every count, and it keeps which name or misheard form it was. This release counts all
three kinds of stumble (repeat, filler and false start), each reviewed for precision first. A full rescan no longer loses a count where a speaker repeated a
name ([#405](https://github.com/aucontraire/chronovista/issues/405)).

### Added

- **Each mention records how it was spoken.** A stumble keeps its words as spoken, the
  name or registered misheard form it matched, the alias it was spoken as, and the kinds of
  stumble it used (repeat, filler, false start). An upgrade adds one empty column; it
  changes no data.
- **`chronovista entities repair-mentions` reclassifies stumbles stored by earlier
  versions.** Each one found again as a stumble of a kind that counts is relabelled in place;
  one of a kind that does not count gives way to the clean name inside it, or goes when there
  is none; one not found again is left alone and reported. The summary has a line for each,
  and a dry run reports exactly what the real run does. See
  [Check your data](https://aucontraire.github.io/chronovista/user-guide/data-audit/#reclassify-stumbled-over-names).

### Changed

- **Which kinds of stumble count is decided in a release**, after a precision review, and
  applies everywhere at once: the scan records only stumbles of those kinds, and every count
  and page reads the same list. A stumble of a kind that does not count is not recorded, so
  the clean name inside it is found and counts instead. A different entity whose name sits
  inside a stumble still gains nothing from it, as before.
- **Undoing misheard-form recoveries also removes stumbles over misheard forms**, and
  deleting an alias removes the stumbles spoken as it. Undoing that deletion restores them
  as stumbles and recounts the alias. `entities remove-alias`, which keeps an alias's
  mentions, makes its stumbles stop counting as its other mentions do.
- **Proximity is recomputed for every transcript** after upgrading, because which mentions
  count as evidence changed; it runs in the background.
- **Alias counts** include the stumbles spoken as that alias.

### Fixed

- **A full rescan no longer turns a counted name into an uncounted one** where a speaker
  repeated it.
- **A stumble over a registered misheard form now records that form**, so undoing
  misheard-form recoveries reaches it.
- **The stumble matcher no longer tolerates stumbles of a case-sensitive alias**, whose case
  it cannot check.
- **Undoing an alias deletion recounts the alias** instead of restoring its old count.
- **A plain `pytest` no longer runs the Docker tests**, which rebuild and restart the
  production stack; run them with `pytest -m docker`.

## [0.135.0] - 2026-11-29

An entity's mention and video counts now stay correct whatever changes them. Tag counts
are recounted by the same rule the audit checks, and the database keeps each tag alias in
step with its tag. Two existing commands repair the tag drift that earlier versions left
behind.

### Added

- **A database check that an alias carries its tag's normalized form.** It is added
  unchecked on upgrade, so existing mismatches don't stop the app from starting.
  `chronovista tags repair-orphans` turns it on once nothing breaks it. After that, a write
  that would break it is refused with a fixed message pointing to
  `audit-invariants --check G1`, and nothing is written.

### Changed

- **Entity counts change at once** when an alias is added, renamed or removed (API and
  CLI), when an entity is renamed or the rename is undone, when a tag is linked to an
  entity or the link is undone, and when a transcript is downloaded again. Before, they
  waited for the next scan.
  Re-downloading a transcript that names the library's most-mentioned entities takes up to
  about a second longer, because those entities are recounted in full
  ([#433](https://github.com/aucontraire/chronovista/issues/433)).
- **Batch corrections and batch reverts count each chunk before it commits,** so a run that
  stops part-way leaves the counts right for what it committed.
- **`chronovista tags repair-orphans`** now also gives every alias of an active or deprecated
  tag its tag's form, recounts the tags it moves aliases to, and then turns on the check
  above. It reports the form fixes as a count only, and exits 1 when the check can't be
  turned on. `tags undo` of such a repair restores the moved aliases and leaves the form
  fixes in place, saying how many. See
  [Repair tag aliases and counts](https://aucontraire.github.io/chronovista/user-guide/data-audit/#repair-tag-aliases-and-counts).
- **`chronovista tags recount`** recounts active tags only, with the same queries the `G3`
  check uses, so its dry run reports exactly what it writes. It writes a 0 for a tag with no
  aliases or no videos, leaves merged tags' counts as they were, and says "All counts are
  correct." when there is nothing to write.
- **The alias-to-entity association ignores aliases on merged tags.**

### Fixed

- **`tags classify --force` and undoing a classify** no longer fail with a database error
  when the entity being replaced has mentions.
- **Undoing a merge or split whose original tag no longer exists** fails cleanly: "Undo
  Failed" in the CLI, 404 from the API. Before, it was a database error.
- **Database errors from a tag write no longer print the alias's text.**
- **The generated schema page** shows a foreign key over two columns once, under
  Constraints. Before, it listed it as two separate single-column keys.

## [0.134.0] - 2026-11-27

A transcript's correction flag, correction count and full text now always agree with its
segments, whichever way it was corrected. Region-coded transcripts such as `es-MX` are found
and updated by every path. Every part of the app reads a corrected segment by one rule. A new
command repairs the drift that earlier versions left behind.

### Added

- **`chronovista corrections repair-metadata [--dry-run]`** recomputes the correction flag,
  count and full text of every transcript the `T1` and `T7` audit checks report, from its
  segments, and touches nothing else.
  - **Dry run:** it reports exactly what the real run then writes, field by field, and a
    second run changes nothing.
  - **Output:** counts only, never video IDs.
  - **Commits:** it works in chunks. If it stops on an error, it says how many transcripts
    it had already written, and running it again finishes the rest.

  Run it once after upgrading, bracketed by `audit-invariants --save` and `--compare`. See
  [Repair transcript metadata](https://aucontraire.github.io/chronovista/user-guide/data-audit/#repair-transcript-metadata).
- **A new audit check, `T2-case-duplicate-codes`,** finds videos with two language codes
  that differ only in case. A lookup that ignores case would be ambiguous there.

### Changed

- **Every correction keeps the transcript's metadata current.** This covers single and
  batch, apply and revert, cross-segment, `rebuild-text` and the whitespace backfill.
  - The correction count is the number of segments corrected now. Correcting a segment
    twice no longer adds to it.
  - The full text is rebuilt in the same transaction, so running `rebuild-text` after a
    correction is no longer needed.
  - A transcript you never corrected keeps the text it was downloaded with.
- **Language codes are compared ignoring case and nothing else** when they come from you:
  `es-mx` finds `es-MX`, and `es_MX` finds nothing. This applies to the
  `corrections find-replace` and `batch-revert` `--language` option, the batch API's
  `language`, the transcript lookups (`transcript segment`, `context`, `range`), the
  correction endpoints and language preferences. Before, a region-coded transcript was
  missed, and its correction flag, count and text were silently skipped.
- **Re-downloading a region-coded transcript** updates it in place, under its stored code.
- **The correction endpoints**
  (`POST /api/v1/videos/{video_id}/transcript/segments/{segment_id}/corrections` and
  `.../corrections/revert`):
  - a segment that doesn't belong to the given video and language is refused with **422**
    and the new error code `SEGMENT_TRANSCRIPT_MISMATCH`, and nothing is written. Revert
    checks this too; it used to ignore both parameters;
  - a segment whose transcript can't be found is refused with **404**, and nothing is
    written;
  - the correction record stores the segment's language code, not the request's spelling.
- **`POST /api/v1/corrections/batch/apply`:** `auto_rebuild` is deprecated and ignored,
  because the full text is always rebuilt. `rebuild_triggered` now means "the full text of
  at least one transcript changed".
- **`rebuild-text`** selects transcripts by their segments, not by the stored flag. So it
  also rebuilds transcripts whose flag was wrong, and one whose last correction was just
  reverted. Segments are joined in sequence order. Its options and output are unchanged.
- **Search** (`GET /api/v1/search/segments` and its language facet) reads each segment's
  effective text. A word that a correction removed is no longer found, the corrected word
  is, and the context lines around a result follow the same rule.
- **One rule for what a corrected segment reads as.** A segment reads as its correction
  when it is corrected and the correction isn't missing; an empty correction counts. About
  twenty places spelled this out separately and disagreed in those two rare cases. The
  library had neither case when measured. A guard test now keeps the rule in one place.
- **The entity scan** no longer skips a segment corrected to empty. Rescanning it finds no
  mention there, so a full rescan removes a stale one.

### Fixed

- **#420:** a single-segment revert no longer leaves behind the mention an entity-aware
  batch correction created. This was fixed by #426 in 0.132.0; 0.134.0 adds the test that
  guards it.

## [0.133.0] - 2026-11-27

chronovista can now check its own data. A new read-only command, `chronovista
audit-invariants`, verifies the rules the application depends on, the ones written down
in the new [system invariants](https://aucontraire.github.io/chronovista/architecture/invariants/)
register, and is the before-and-after gate for any bulk change to data. The privacy hook
now also catches the library's identifiers, not only its names, and checks the whole
tree before every push.

### Added

- **`chronovista audit-invariants`** runs ten read-only checks and reports each as holding,
  broken in N places, or unable to run. The checks cover:
  - transcript correction metadata, and the stored full text of corrected transcripts;
  - tag alias placement, merge state and tag counters;
  - entity counters;
  - mention row shape;
  - stale and duplicate mentions, from the mention repair's own analysis.

  Each check uses the same rule as the code it watches, so the two cannot disagree. The
  database itself refuses writes for the whole run, and every check reads one snapshot.
  - `--save` records a baseline.
  - `--compare` fails on any violation that is new, even when a total fell.
  - `--check` runs one check, or every check of a register entry.
  - `--list` shows the rules without running them.

  Exit codes: 0 clean, 1 broken (or something new), 75 a check could not run, 2 a usage
  error. See [Check your data before and after a change](https://aucontraire.github.io/chronovista/user-guide/data-audit/).
- **The system invariants register** (`docs/architecture/invariants.md`) lists every rule
  the project depends on. For each it gives the status, what enforces it, the evidence that
  it matters, and its audit check. A test keeps the register and the checks in step.
- **`check_private_terms.py --tree`** scans every tracked file. `make pre-push` now runs it
  first, as a local-only step, because CI has no term list.

### Changed

- **The privacy hook also catches identifiers.**
  - **What it covers:** the owner's account identifiers, and every video, channel and
    playlist ID in the library, matched by salted hash, so the term list does not hold them
    in plain text. It also covers the prefix the owner's playlists share.
  - **Glued IDs:** an ID inside a longer token (a filename, a percent-encoded link) is
    caught too.
  - **Reports:** findings name the kind of identifier, never its value.
- **Acronyms match only in capitals.** A short all-capitals name no longer fires on the
  ordinary word it spells in lower case. That alone cleared most of the hook's false
  findings on ordinary prose.
- **Read-only sessions.** `db_manager.session(read_only=True)` opens a session the database
  keeps read-only, always rolls back, and resets its settings before the connection is
  reused.

### Fixed

- **The privacy hook no longer skips added lines that begin with `++`** (a diff shows them
  like a file header), and no longer crashes on non-UTF-8 text.
- **A malformed term list is reported** instead of silently losing coverage: a missing or
  duplicated salt, an unknown class, or a byte-order mark.
- **The owner's own identifiers, and other library identifiers and names, are removed** from
  tracked tests, fixtures and docs. They are replaced with neutral placeholders, or, for a
  few widely used public example IDs and generic names, exempted with a stated reason. The
  whole-tree scan now reports no findings.

## [0.132.0] - 2026-11-24

Entity mentions in transcripts now stay on the words they record through corrections and
rescans, and one spoken name is recorded once. Before, a corrected segment could keep
mentions pointing at the wrong words, and a later full rescan recorded the same name a
second time; 325 surplus mentions across 85 entities were found in one library. A new
command repairs rows written by earlier versions.

### Added

- **`chronovista entities repair-mentions`** repairs mentions written before this release.
  Each mention that no longer reads as its text moves to the occurrence it belongs to, or is
  removed when another mention already records that occurrence. Of overlapping mentions of
  one entity it keeps one (one that counts, then the longer name, then a correction over a
  scan match). It then
  recomputes the affected counters and marks their proximity for recompute. It works one
  transcript at a time and commits every 50, marking each transcript's proximity stale before
  writing to it (the order corrections use), so it can run while the app is in use and an
  interrupted run is finished by running it again. `--dry-run` reports exactly what a real
  run would do, without writing; `--video-id` limits it. Running it twice changes nothing.
  Run it once after upgrading, after a backup; it is deliberately not a migration.
- **`chronovista entities audit-mentions`** checks that a change to mention data lost nothing
  that counted. `--save` records every place a counted mention covers and every entity-to-video
  link; `--compare` lists what a later state lost, and exits 1 if anything was. Use it around a
  repair, a `scan --full` or a batch correction.

### Fixed

- **The mention repair no longer trades a counted mention for an uncounted one**.
  Of two overlapping mentions of one entity it kept the longer, so a disfluency-gap match (a
  name with a repeat or filler in it, which does not count) replaced the clean name inside it.
  It now keeps a mention that counts first, then the longer one. Gap matches themselves still
  do not count (#405).

- **Corrections keep mentions on their words** (#426). When a correction or a revert changes a
  segment's text, every mention in that segment moves with it:
  - an edit elsewhere in the segment moves its position;
  - an edit of a scanned mention's own words re-points it to what they became, when the scan
    would find the same entity there, so fixing a misheard name keeps its mention, now
    reading as the name (for a name split across segments, when it still runs across the
    same segments);
  - a mention is removed when its entity is no longer said there, when a correction's own
    words are rewritten (including reverting that correction), or when a name is glued into a
    longer word.

  A name split across segments is checked across all of them joined, so its halves must
  still meet as the name, including after an edit of a middle segment of a three-segment
  name. A mention that was already wrong is left for the repair command rather than
  silently deleted.
- **An entity-tagged correction records the occurrences it corrected, as whole names.** It
  records the entity's full name where it occurs (by the scan's own matching rule), not just
  the corrected fragment, and no longer tags untouched occurrences of the replacement
  elsewhere in the segment. A correction whose garbled half sits only in the second of two
  segments now records the split name. Offsets are no longer shifted by characters whose
  lowercase is longer (such as a dotted capital I).
- **One occurrence is recorded once.** Neither the correction writer nor `scan --full` records
  an occurrence an existing, correctly placed mention of the same entity covers; before, only
  rows starting on the same character were caught. The scanner also no longer records a
  name split across two segments together with its own alias inside it, and a plain scan no
  longer records again the second half of a name split from the previous segment.

Duplicates inflated stored mention counts, alias counters and per-video mention counts, and
stale positions highlighted the wrong words. Transcript proximity was never affected, because
its records are per segment pair.

## [0.131.0] - 2026-11-24

### Removed

- **`GET /api/v1/graph/connect/evidence`** (Feature 114), superseded in 0.130.0 by
  `/graph/connect/passages`, is retired and now answers 404. Its response models (`ConnectionEvidence`,
  `EvidenceItem`, `EvidenceVariant`, `Passage`) are removed. Nothing in the application called it; a
  script that did should switch to `/graph/connect/passages`. The evidence panel is unchanged.

## [0.130.0] - 2026-11-23

The connection explorer's evidence panel now shows **discussion passages** built from the transcript
proximity measurement, instead of one strongest moment per video. Because the panel reads the
measurement's own records, the videos it lists are exactly the videos proximity reports for the pair
and the chosen window. A production sample of 55 pairs at all four windows agreed in every case. This
is the second slice of transcript association discovery; the graph's proximity layer comes next. As
before, the panel shows where two entities are discussed together. It never says they are related.

### Added

- **Discussion passages.** Within one video and language, co-mentions are merged by chaining: a
  co-mention joins the passage when it starts within the window of the passage's latest end. Two
  discussions ten minutes apart are two passages, and dense back-and-forth is one. A sustained
  conversation can be one long passage; that is documented, and a passage is not a topic boundary.
- Each passage shows its time range, its number of co-mentions, its own closest gap ("closest 9s
  apart"; the video's header gives the minimum over all its passages), the closest co-mention's text with
  both names highlighted, and the segment after each mention as dimmed context, so a name split
  across segments reads whole. Names are highlighted from their stored positions, so a name split
  across two segments is highlighted in both; if a later correction has made the stored positions
  stale, the panel falls back to finding the name in the text. Where the shown segments are not
  next to each other in the transcript, a "…" marks the omitted text (each passage segment now
  carries its `sequence_number`). It also has a link that opens the
  video at that moment, the other co-mention moments with both mentions' times ("0:12 → 0:25 · 13s
  apart", the first 50), and a **"Several names in one segment"** marker on
  credits-style lines. Nothing is filtered.
- **A window selector**: mentions within 15, 30, 60 or 120 seconds, default 30. The choice is kept in
  the page address (`window=`), so refreshing or sharing a link keeps it. A missing or unsupported
  value opens at 30 without an error.
- **Languages are variants, not extra evidence.** Passages from different transcript languages of one
  video that overlap in time are one grouped passage and count once. Your language preferences decide
  which language is shown first (fluent, then learning; `es-MX` matches `es`). Without preferences,
  the closest co-mention is shown first. Changing a preference updates an open panel.
- **A plain summary**, for example "7 discussion passages across 4 videos, 3 channels; closest
  mentions 6 s apart". Videos where both entities are spoken but never within the window are a
  separate count, which you can open as a list, nearest first, to audit a far-away false match.
- **Honest state.** While transcripts are being recomputed the panel says "Updating", keeps the counts,
  and refreshes itself. Transcripts that failed to compute are listed as "could not be computed"
  (never as updating). With no passage, it says whether the evidence is still being computed, the two
  are not spoken together in any transcript (naming a tag, title or description link if there is
  one), or there is no passage within the window. A failed load offers Retry.
- **`GET /api/v1/graph/connect/passages`** and **`GET /api/v1/graph/connect/passages/farther`**, the
  read-only endpoints behind the panel. Each request reads from one snapshot.

### Changed

- **Video links start the player at their time.** A deep link with `t=`, from the evidence panel,
  search results or an entity page, now starts the embedded player there. Before, it only scrolled the
  transcript.
- The evidence panel has accessible names that match the visible link text, a heading per video, and
  context and name-list markers that do not rely on colour alone.

### Deprecated

- `GET /api/v1/graph/connect/evidence` is superseded by `/graph/connect/passages`. It is kept
  unchanged for compatibility, and the panel no longer uses it.

No migration: this release only reads existing tables.

## [0.129.0] - 2026-11-22

Transcript proximity is redirected from the candidate queue to discovery: it now measures every close
co-mention, counts exactly the mentions the evidence panel shows, and keeps itself current
automatically. This is the first slice of transcript association discovery; the evidence panel and
graph slices that display it come next. The one screen it already reaches is the relationship-candidate
queue: its transcript channel now reads records built with the stricter shared rule, so after
upgrading, run `chronovista candidates generate` only once `chronovista proximity status` shows every
scope current, or the queue reads a mix of old and new records.

### Changed

- **Proximity measures every pair, with no eligibility threshold.** A pair close together in a
  single video is now recorded; previously only pairs sharing at least five videos were measured,
  which left most rarely discussed entities with no proximity at all. The candidate queue keeps its
  own five-video threshold, so it is not flooded.
- **Proximity and the evidence panel count the same mentions.** Both use one shared rule: a
  positioned transcript mention, not a manual assertion, whose text is one of the entity's visible
  names (or a recovered speech-recognition error), minus manual exclusions. Each end of a pair is
  checked separately. A guard test fails if either surface stops using the shared rule.
- **Proximity is computed per `(video, language)` scope, and recomputed automatically.** Every change
  that affects which mentions count (scans, entity-tagging corrections and their reverts, transcript
  downloads, whitespace normalization, exclusions and their undo, alias and name changes) marks the
  affected scopes stale in the same transaction. A background worker in the API process recomputes
  them, typically within seconds when nothing else is pending (a large backlog, such as the first
  deploy's full build, takes longer, and nothing is recomputed while the API is stopped). Each scope's records and its
  "current" state change together, so a reader never sees a half-updated scope.
- **`chronovista proximity rebuild`** is now resumable and crash-safe. It works in small batches,
  re-running continues where it stopped, and only one runs at a time. It supports `--force`,
  `--video-id`, `--entity-id`, and a non-writing `--dry-run`. `rebuild` and `drain` exit `0` when
  everything requested is current, `1` on an error or when another rebuild is running, and `75` when
  work remains (`2` stays Click's usage-error code); their output says why and what to do.
- **Behavior changes to existing `proximity` commands** (shipped unreleased in 0.128.0):
  plain `rebuild` now skips scopes that are already current (the old full recompute is
  `rebuild --force`); an unscoped `rebuild --dry-run` now samples 20 scopes instead of covering the
  corpus; `rebuild` and `drain` output is reworded and can now exit `75`; `drain` no longer records a
  run row, now creates missing scope rows first (as the worker does), and its `--limit` defaults to
  10,000 scopes (re-run to continue).

### Added

- **`chronovista proximity status`** shows how many scopes are current, stale, or never computed, the
  failing scopes with their last error, the oldest stale scope, and whether a rebuild is running.
- **`chronovista proximity retry-failed`** makes failing scopes retry now. Failures are otherwise
  retried automatically, waiting 30 s, then 60 s, and so on up to an hour, and never hold up other
  scopes.
- **Pair summaries (internal read methods, not yet exposed on any route or command)**: per pair, the
  distinct videos with a co-mention within 15, 30, 60, and 120 seconds, the segment-pair counts
  (labeled as mention density, not separate discussions), the closest gap, and a `complete` flag that
  is true only when every scope that could affect the pair is current. Also the scope states, and the
  traceable records for a pair within a window. The evidence panel and graph slices will consume them.
- **`/health` reports the proximity worker** in a new, optional `proximity_worker` object (`state`,
  `last_cycle_at`). Existing fields are unchanged.
- Four settings: `PROXIMITY_WORKER_ENABLED`, `PROXIMITY_WORKER_INTERVAL_S`,
  `PROXIMITY_WORKER_BATCH`, and `PROXIMITY_WORKER_RECONCILE_EVERY`.

### Removed

- The stored per-pair proximity rollup table. Its numbers are now derived when read, so they can never
  drift from the records.

### Migration

- One migration renames the dirty-scope queue to `proximity_scope_states` (which keeps a row per
  scope, with its revision, rules version, and retry bookkeeping), drops the rollup table, adds an
  index on `entity_pair_proximity.entity_b_id`, and widens the run statuses with `incomplete` and
  `abandoned`. It applies automatically when the container restarts. Its downgrade is tested.

## [0.128.0] - 2026-11-22

### Added

- **Transcript proximity co-occurrence primitive** (backend infrastructure). A new first-class,
  language-scoped store of how *close in time* two entities are discussed within a transcript:
  instance-level rows (a segment pair + their gap in seconds), a per-pair rollup (close-co-mention
  counts within 15/30/60s, the minimum gap, and shared-video breadth), and a `(video, language)`
  dirty-scope queue that keeps the aggregate fresh as mentions change — entity scans, batch
  corrections, alias edits, transcript downloads, and "Not about this?" exclusions each enqueue a
  scoped recompute. Built and maintained via `chronovista proximity rebuild` / `drain`.
  Language-scoping is a mutation-verified invariant: a video's parallel-language transcripts can
  never fabricate a near-zero gap. This is the substrate for a forthcoming transcript-based
  relationship-candidate channel (and the semantic relation-extraction work); it changes no
  user-facing queue yet.
- **Connection-graph focus / filter controls (Explore mode).** The Explore graph gains controls to
  tame busy neighborhoods: toggle nodes by **entity type** from the colour legend (the two
  endpoints are always kept), toggle edges by **relationship type** from a list beside the table
  with **Show all / Hide all** (also available in the full-screen toolbar, sharing one filter
  state), and **hover a node** to read its full, untruncated name. Filters flow through one shared
  model, so the graph and the accessible table always show the same filtered set.
- **Relationship-candidate review view.** The `/relationship-candidates` page now surfaces each
  pair's human verdict and is filterable: toggle **reviewed / not reviewed / all**, filter by
  **verdict category** (associated-with / co-cast / covers / coincidence / artifact), sort by column,
  and read the verdict key plus the lift and corroboration definitions in a single "i" glossary. The
  list endpoint exposes the verdict additively (`review_status`, `reviewed_at`) behind new `review`,
  `verdict`, and `sort_by` / `sort_dir` query params; the defaults reproduce the prior behaviour.

### Fixed

- **Shared-category edge arrow direction.** A shared-category ("in category") connection in Connect
  drew its second leg's arrow backwards (`category → B` instead of `B → category`); the chain now
  carries the correct stored direction on both legs, fixing the arrow in both the web graph and the
  CLI.
- **Explore graph layout on return.** Navigating away from the Connections page and back no longer
  reshuffles — or collapses into a line — the Explore graph: a no-op re-render can no longer
  interrupt an in-flight layout, and the node positions and zoom are remembered and restored, so the
  graph comes back exactly as it was left. (Expanded nodes are not yet restored across navigation.)

## [0.127.0] - 2026-11-20

### Added

- **Connection-graph Explore mode (Feature 115).** The connection explorer gains a second mode
  beside Connect: an interactive, bounded **neighborhood subgraph** around one or two entities —
  nodes and edges across every relationship kind, rendered like a Neo4j/AuraDB query result,
  instead of the single pruned path Connect shows. Edges are grouped into trust layers — verified
  knowledge-base facts, category memberships, and co-occurrence hints — each visually distinct and
  independently toggleable (co-occurrence off by default); when the node cap binds, co-occurrence
  is dropped before verified facts. Double-click a node (or a keyboard control in the table)
  expands its neighbors in place, accumulating up to a bounded ceiling without losing the arranged
  layout. A new "Connections" entry in the primary navigation and a "see connections" link on each
  entity page make the explorer directly reachable, and an in-app maximized view gives dense
  neighborhoods room. Backed by a new read-only `GET /api/v1/graph/neighborhood` endpoint.
  Read-only throughout; renders only relationships already in the graph.
- **Connection explorer visual and UX polish (Feature 115).** Explore-mode nodes are **colour-coded
  by entity type** with a colour-vision-safe categorical palette and an on-screen legend, with muted
  neutral treatments distinguishing shared-category nodes and not-in-your-library reference nodes;
  the selection halo was thinned for legibility; the picked entities keep their names across a page
  refresh; the transcript-evidence panel stays available in Explore mode; and the per-entity
  external-record / entity-page links are shown whenever both entities are selected.

## [0.126.0] - 2026-11-19

### Added

- **Transcript-evidence panel (Feature 114).** The connection explorer now shows, below the graph
  and edge table, the transcript passages where two entities co-occur — the falsifiable evidence
  behind the `CO_OCCURS_*` edges. There is one row per **video** (the grain at which a false mention
  is excluded), closest-first, streamed in by infinite scroll — a dense pair is never collapsed away.
  Each row shows the video's strongest co-mention: the passage(s) around the closest mention pair
  (one window when they are near each other, one per mention when far apart), with the matched surface
  forms highlighted, the segment separation, and a timestamped in-app deep-link. When a video's pair
  also co-occurs in other transcript languages, an expander reveals them, so a surface form that
  differs by language (a different match, a different false-positive risk) stays visible. The header
  reports "spoken together in N videos (M transcripts)". Evidence is framed as co-mention — never a
  factual relationship — and the pair is always drawn from a single transcript language, so it can
  never be fabricated across two languages.
- **Read-only evidence API (`GET /api/v1/graph/connect/evidence`).** A SQL-backed companion to the
  Neo4j graph router that gates on the same exclusion-clean association layer, so the panel and the
  co-occurrence edges agree on which mentions count. Returns one video-grain item per co-occurring
  video (`representative` + other-language variants), paged over videos. RFC-7807 problems: 422 for
  equal ids, 404 for an entity id absent from the database.

### Fixed

- **Co-occurrence graph export honors manual exclusions (Feature 091).** The exported
  `CO_OCCURS_{TRANSCRIPT,TITLEDESC,MANUAL}` edges now subtract `entity_video_exclusions`, so
  excluding a false mention removes it from the graph instead of the edge counting that video
  indefinitely. (The tag channel already honored exclusions; the three mention channels did not.)

## [0.125.0] - 2026-11-18

### Added

- **Connection explorer frontend (Feature 113).** A `/connections` page brings the Feature-112
  graph connection explorer to the web UI: pick two entities and see how — and whether — they
  connect, as an interactive Cytoscape.js neighbourhood graph plus a role-queryable accessibility
  table built from the same pure transform. Edges are styled by connecting kind and category
  bridges are sized by server-computed specificity (never recomputed in the browser);
  co-occurrence renders as a separate overlay, not folded into the shortest-path edges. The picker
  lists graph-present entities first (a membership probe), and each `CooccurringPanel` row deep-links
  into the explorer with both endpoints pre-filled.
- **Read-only graph API (`/api/v1/graph/*`).** `GET /graph/health` (serving state), `POST
  /graph/entities` (graph membership for the picker), and `GET /graph/connect` (the neighbourhood),
  all over `Neo4jGraphRepository`. RFC-7807 problems: 503 when the graph is not servable, 404 for a
  valid id absent from the current graph (distinct from "no connection"), 422 for `a == b` or a
  reach below the floor of 3. The connection result reads as *connected* even with zero inferred
  chains when a human-reviewed relationship verdict exists.
- **Graph serving-state contract.** A label-isolated `:Meta` node records each build's status and
  *declared* layers; a re-entrant bracket spans all destructive loaders, and the API serves a graph
  only when the build is `complete` **and** every declared layer is present — so a mid-rebuild or
  partially-wiped graph is reported "not available," never mistaken for a real "no connection"
  result. The reviewed layer is declared-optional (absent-by-declaration ≠ accidentally missing).
- **Neo4j in the production stack.** The compose stack runs Neo4j with no published host ports
  (bolt internal only); the loader write-guard allows the one internal host without opening up to
  arbitrary remote targets (Aura stays remote). The graph loader (`scripts/graph/`) ships in the
  app image so the graph can be built from inside the container (`docker compose exec app …
  reload_all.sh`) — the only load path, since Neo4j has no host ports. Only the loader *code* is
  copied; the generated exports (which carry library data) stay out and are rebuilt at load time.

## [0.124.0] - 2026-11-17

### Added

- **Connection explorer (Feature 112, dev-scoped graph).** `chronovista graph connect <a> <b>`
  answers "how are two entities connected?" over the dev-scoped Neo4j graph: the human-reviewed
  verdict where one exists, plus one labeled chain per connecting kind — asserted (a directed KB
  chain, scored by its weakest intermediate hub), shared affiliation (a shared KB referent),
  shared category (log-specificity ranked), and the four co-occurrence channels. Co-membership
  renders as "both → «X»", never a fabricated directed chain; a broad-grouping-only overlap
  self-suppresses (SC-002); a reviewed coincidence suppresses only its own co-occurrence
  channels, scoped and origin-gated, never an asserted/category tie; and a missing KB path is
  qualified by per-endpoint KB coverage and the hop bound rather than asserted as absolute
  absence. Read-only, lazy-connecting, and graceful when the graph is unavailable. Backed by a
  `Neo4jGraphRepository` + `ConnectionService`, with a `layer='wikidata'` loader stamp, no-write
  / no-`LIMIT`-as-filter Cypher guards, and a skipif-gated integration suite.

## [0.123.0] - 2026-11-16

### Added

- **Reviewer override for ASR-error match patterns (Feature 111 / FR-011).** A confirmed
  ASR-error form can now be suppressed from matching by a human reviewer via the new
  `entity_asr_errors.usable_as_match_pattern` flag, while remaining available to the
  corrections-discovery flow — so a reviewed zero-signal garble stops producing false
  matches without being forgotten (a wrong flag costs matching, never discovery). A
  companion `suppression_reason` column records *why* a form is suppressed (a permanent
  `zero_signal` versus a provisional, reversible reason), so a later decision to
  un-suppress can tell the two apart. The two ASR-error readers are renamed to carry the
  gate in their names — a gated match reader that applies the flag and an ungated
  corrections-discovery reader — with a mutation-verified fitness guard asserting the
  ungated reader has exactly one consumer, so no scan-side read can silently bypass the
  suppression.

### Fixed

- **ASR-form admission gate now covers transcript-language function words.** The "every
  token is a common word" admission gate was English-only, leaving it inert on a
  bilingual corpus (it excluded zero forms); it now also includes the Spanish
  closed-class function-word set, so an all-common two-word mis-split is correctly
  excluded. Measured collateral over the live corpus: one form excluded, zero genuine
  recoveries lost.

### Performance

- **Faster disfluency matching.** The bounded-gap matcher hoists its per-form token
  sequences out of the per-segment loop, removing redundant recomputation on every
  segment scanned.

### Migration

- Two additive, reversible Alembic migrations add `entity_asr_errors.usable_as_match_pattern`
  (NOT NULL DEFAULT TRUE) and `suppression_reason` (nullable `VARCHAR(32)`, value-only
  CHECK); neither rewrites existing data, so both are behaviour-preserving on upgrade and
  cleanly downgradable.

### Internal

- **Guards for the single longest-match-wins pool ([#279](https://github.com/aucontraire/chronovista/issues/279)).**
  Mutation-verified tests pin the shadowing invariant — the longer span always wins,
  within- and cross-segment arbitration are one pool, and no scan route re-implements the
  length-descending ranker — alongside a no-regression baseline over a fixture corpus.
- **Revertibility guard for ASR recovery.** A real-database test verifies that
  `DELETE WHERE detection_method = 'asr_match'` restores the exact pre-backfill mention
  set, so the recovered-mention backfill stays cleanly revertible as a group.

### Documentation

- **Diátaxis docs for the FR-011 reviewer override.** The name-matching explanation
  now covers suppressing a reviewed false ASR-match form (the
  `usable_as_match_pattern` capability flag and `suppression_reason` policy column,
  the gated/ungated reader split, and prospective clearing), and the entity-curation
  how-to adds it to the "choose the right tool" menu for `asr_match`-specific false
  positives.

## [0.122.0] - 2026-11-13

### Added

- **ASR-error recovery in the scan matcher (Feature 111, Deliverable B).** Confirmed
  ASR-error forms (from `entity_asr_errors`) now join an entity's match pattern as a
  gated, provenance-tagged source, recovering mentions a clean name match would miss.
  Admission is defence-in-depth: a form must be multi-word, carry no one-character
  token, and not be all common words, enforced both in SQL at load time and again in
  the matcher. A recovered mention is written with `detection_method = 'asr_match'`
  and no alias link, so recoveries are separately auditable for precision and
  revertible as a group (`DELETE WHERE detection_method = 'asr_match'`). A new Alembic
  migration widens the `entity_mentions` detection-method CHECK to admit the value.
- **Recovered mentions count as real associations across every surface.** A recovered
  mention's text is a garble that does not match the entity's name, so the
  visible-name membership rule would have hidden it from the entity's video list,
  counts, panels, and previews — visible only in the raw table. A single shared
  qualification rule now admits a mention when its text matches a visible name OR its
  method is name-exempt (`manual`/`asr_match`), applied uniformly across all
  association surfaces so a recovery counts on all of them or none. Qualification
  ("is it real?") is separated from display ("is its text a name?"): these surfaces
  still show the entity's canonical name, with the garble available as detail; a
  transcript preview shows the real snippet. Guarded by an exact-count fitness test
  that fails if a surface is added without the shared predicate.
- **Disfluency-tolerant matching.** A bounded gap matcher admits a name split by a
  short filler or false start (per-language filler lists, e.g. English *uh/um*,
  Spanish *este/pues*), scoped to the same candidate entities the regex considered and
  never widening a match past its bound.
- **Single longest-match-wins pool across segment boundaries ([#279](https://github.com/aucontraire/chronovista/issues/279)).**
  A boundary-spanning match and the per-segment matches now arbitrate together, so a
  spanning match suppresses exactly the shorter in-segment matches it overlaps and
  leaves non-overlapping occurrences untouched.

### Changed

- **Boundary-crossing ASR recoveries keep `asr_match` provenance.** A cross-segment
  span is admitted from any transcript-writer detection method
  (`rule_match`, `user_correction`, `asr_match`), so a recovered spanning mention is no
  longer forced to masquerade as a clean `rule_match` — keeping it revertible and out
  of the regression baseline. (A naive asr_match span previously raised a validation
  error and aborted the scan.)
- **`--full` rescans refresh recovered mentions.** Every `--full` delete (per-batch,
  spanning, metadata, the US4 compete delete) and the counter-recompute helpers now
  cover `asr_match` as well as `rule_match`, via a single shared `SCAN_DETECTION_METHODS`
  home, so a recovered row whose match moved or whose ASR form was unregistered is
  cleared on the next `--full` instead of surviving as a stale/duplicate row (the
  re-insert is `ON CONFLICT DO NOTHING`, so it would otherwise persist silently).
  `user_correction` stays excluded so a rescan never clobbers human corrections.
- **Correction-time entity resolution disambiguates instead of guessing.** When a
  user's transcript correction maps a garble to an entity, the resolver links by exact
  adjacent-token context, then by the entities already known in the video, and skips
  (recording a count) when genuinely ambiguous — rather than picking an entity
  arbitrarily.

### Internal

- The detection-method categories now have single committed homes in `enums.py`
  (`SCAN_DETECTION_METHODS`, `ALIAS_LINKABLE_DETECTION_METHODS`,
  `NAME_EXEMPT_DETECTION_METHODS`, `SPANNING_DETECTION_METHODS`), each pinned by a
  mutation-verified guard, replacing per-module `rule_match` literals that encoded
  several distinct concepts. Removed an inert `ArbitrationContext` seam (speculative
  architecture; reintroduce with the scoring pass that reads it).

### Documentation

- New explanation page, *Name matching & ASR recovery*, covering the unified pattern,
  gated admission, the detection-method sets and their homes, longest-match-wins
  arbitration, spanning mentions, the `--full` refresh contract, and the
  qualification-vs-display split; plus new glossary terms and the regenerated schema
  reference.

## [0.121.0] - 2026-11-12

### Added

- **ASR-error strings now live in their own table (`entity_asr_errors`), out of `entity_aliases`.**
  The confirmed ASR mis-transcriptions that feed the transcript-corrections discovery flow were mixed
  among genuine names in `entity_aliases`, where roughly half of every name-loading read had to
  re-assert "…and not the `asr_error` ones" to avoid matching a garble as a name. They now live in a
  dedicated store that **structurally cannot be used as a name-match pattern** — `'asr_error'` is
  dropped from the `entity_aliases` type CHECK, so the two roles are un-mixable. A reversible Alembic
  migration copies every row faithfully (id-preserving, no re-derivation) and includes a pre-DELETE
  guard that aborts rather than orphan any mention→alias link (`ON DELETE SET NULL`). The
  corrections-discovery reader and the registration hook are repointed to the new store.
  (Name-matching refactor spike, Deliverable A.)

### Changed

- **Removed ten now-redundant `asr_error` read-exclusions** across the entity-mention repository, the
  scan service, and the entity API — the name store can no longer contain the type, so the guard is
  enforced by the schema instead of being re-asserted by every reader. Name-matching behavior is
  unchanged. The entity search's `exclude_alias_types` parameter stays accepted as a
  backward-compatible no-op, so saved URLs and existing callers keep working.
- **CI: the integration-test job now fails fast on a hung test instead of burning the whole job budget.**
  Added `pytest-timeout` (dev dependency) and a per-test ceiling (`--timeout=120 --timeout-method=thread`)
  to the integration run in CI and in `make pre-push`. A future stall under shared-Postgres lock
  contention now fails within the timeout with a thread traceback naming the stuck test, rather than
  hanging silently until the 20-minute job cancellation masks which test seized (and skips the downstream
  Coverage Gate). The thread method is required because the suite is `asyncio-mode=auto`; the ceiling is
  well above the slowest real integration test, so healthy runs are unaffected. Unit tests are not
  touched — they run `-m "not db"` and cannot hit the contention.
  ([#398](https://github.com/aucontraire/chronovista/issues/398))

## [0.120.2] - 2026-11-12

### Fixed

- **Scoped title/description scans no longer shadow either** — completing the fix for the originally
  reported case, which was a *description* mention. v0.120.1 fixed scoped *transcript* scans (`scan`);
  the title/description entry point (`scan_metadata`) had the identical write-set-from-match-set collapse
  and is fixed the same way: when a scan is scoped, the match set widens to shared-token neighbours so
  cross-entity longest-match-wins arbitrates exactly as an unscoped scan would, while the write set stays
  scoped — out-of-scope neighbour matches are dropped after arbitration but before deduplication,
  skip-counting and dry-run previews, so rows, stats and previews all stay correct. Unscoped scans are
  unchanged. ([#280](https://github.com/aucontraire/chronovista/issues/280))

## [0.120.1] - 2026-11-11

### Fixed

- **Scoped entity-mention scans no longer shadow a longer name with a shorter one.** A scan scoped to
  specific entities (`--entity-id`, `--new-entities-only`, or an entity-type filter) derived the set it
  *wrote for* from the set it *matched with*, so a single-entity scan loaded only that entity's pattern
  and cross-entity longest-match-wins had no competing span to arbitrate against — writing a mention for
  a shorter name where a longer name on another entity should win. The match set is now widened to
  shared-token neighbours when the scan is scoped (word-boundary-anchored patterns can overlap only when
  their names share a whole token), so arbitration matches an unscoped scan, while the write set stays
  scoped; out-of-scope neighbour matches are dropped after arbitration but before skip-counting,
  deduplication and dry-run previews, so reported stats and previews stay accurate. Unscoped scans are
  unchanged. ([#280](https://github.com/aucontraire/chronovista/issues/280))

## [0.120.0] - 2026-11-10

### Added

- **Manual channel-ownership assertions.** Ownership links can now be added by hand, for the
  cases the Wikidata import misses — an owner with no knowledge-base entry, one whose channel
  isn't recorded there, or one who operates several channels when only one is listed. Hand-added
  links live in a dedicated decided-space table (`channel_ownership_assertions`, with **no** FK
  to `channels` so external and defunct channels are supported), physically separate from the
  imported `youtube_channel_id` property — never written back to Wikidata and never represented
  as imported. The read path now returns the **union** of imported and user-asserted links, each
  tagged with its provenance and deduped by channel (an imported link wins), and a fitness guard
  keeps the raw imported property read in exactly one place so no consumer can silently see only
  the imported subset. New endpoints: `POST`/`DELETE /entities/{id}/channels` and
  `POST`/`DELETE /channels/{id}/operators`. The entity and channel detail pages gain provenance
  badges, an add/assign control (raw `UC…` id or `/channel/` URL, parsed locally — no API call),
  and a remove control on hand-added links only. Redundant adds are refused with a clear reason;
  imported links are not removable.

### Documentation

- **[See which channels an entity operates](https://github.com/aucontraire/chronovista/blob/master/docs/user-guide/channel-ownership.md)** — rewritten for the add / assign / remove workflow and the imported-vs-you-added provenance distinction.
- The [knowledge-model](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/knowledge-model.md) spine table's channel-ownership row gains a *decided* (manual) arm.

## [0.119.0] - 2026-11-10

### Added

- **Channel ownership — the "operates" relation.** The imported Wikidata
  `youtube_channel_id` identifier is surfaced as a queryable "entity operates channel"
  relation across the stack: read-path repository methods, `GET /channels/{id}/operators`
  and `GET /entities/{id}/channels`, and "Operated by" / "Operates" panels on the channel
  and entity detail pages. In-library channels link; external ones are flagged, not hidden.
  No schema change (ADR-010 promote-on-query). (#395)
- **Channel cast — the `channel_principals` table.** A channel-level record of who fronts a
  channel (host, co-host, recurring contributor), assembled from the three provenance
  spaces: an imported ownership seed, an observed credited-but-not-spoken detector signal,
  and a terminal human verdict. Provenance lives in independent per-space slots; `decision`
  is a versioned category (cast / recurring_guest / credited_subject / stuffing); tenure
  columns distinguish current from former cast. A channel-level fact only — never
  materialised into per-video mentions. Includes the migration, repository, and a
  dry-run-by-default loader that seeds the table from a reviewed verdict corpus.

### Fixed

- **Tag-merge tombstone resolution in the backfill lookup** — the canonical-tag lookup now
  follows `merged_into_id` to the surviving tag. (#393)

### Documentation

- **[Channel cast](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/channel-cast.md)** — the channel-principal model: ownership vs cast, the three-spaces assembly, the rule that a channel-level fact never becomes a per-video mention, the versioned verdict category, and cast tenure (current vs former).
- **[See which channels an entity operates](https://github.com/aucontraire/chronovista/blob/master/docs/user-guide/channel-ownership.md)** — the "Operates" and "Operated by" panels and their REST endpoints.
- The [knowledge-model](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/knowledge-model.md) spine table gains channel-ownership and channel-cast rows.

## [0.118.0] - 2026-11-09

### Added

- **Inbound-holder novelty arm for the relationship-candidate queue.** A fourth novelty-filter
  arm excludes candidate pairs that are 2-hop-derivable through a third entity which names both
  endpoints via a person-targeted field (e.g. two actors of one film, through the work's
  `cast_member`) — the three existing arms read only the pair's own properties and miss these.
  On regeneration this removes ~67 of the ~3,760 stored candidates, concentrated at the very top
  (49 of the top 100). Cross-field over a type-coherent person-targeted field set; filter only,
  no schema, migration, or API change. Takes effect after the next regeneration.
- **`professional_partner` (Wikidata P1327, "partner in business or sport") added to the capture
  registry and the entity-relations backfill.** Known business/sport partners are now recognized
  by the direct-edge arm instead of surfacing as novel candidates. (#391)

### Documentation
- **[The knowledge model](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/knowledge-model.md)** — the three provenance spaces (imported assertions, corpus observations, human decisions), the rule that the typed skeleton and the observed layer are never unioned, and the SKOS-not-OWL framing that explains why subclass closure is deliberately left uncomputed. The page a spec author should read before building anything that writes to the entity layer.
- **[Novel-relationship discovery](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/relationship-discovery.md)** — what the candidate queue measures (the gap between those two layers), why it is read-only, the three kinds of novelty that each need a different answer, and the rule that a future approval must never write a corpus-derived finding into the imported graph's own representation.
- Entity-knowledge-layer and novel-relationship glossary entries supporting both pages.

## [0.117.0] - 2026-11-08

### Added

- **"See the videos" link on each novel-relationship candidate.** Every candidate row now
  links to the videos where the two entities appear together
  (`/videos?entity_id=A&entity_id=B`), reusing the existing entity-intersection view, so a
  reviewer can jump straight from a candidate to its evidence. (#385)

### Changed

- **The novel-relationship candidate queue is scoped to its top-500 head.** Measurement
  showed the queue's genuine-relationship value is concentrated in the head while the long
  tail is overwhelmingly topical co-occurrence, so `GET /api/v1/relationship-candidates`
  (and every consumer — the shared repository read is the single funnel) now returns only
  the top 500 ranked candidates. Within the head, rows are ordered by lift, then
  corroboration (shared non-hub referents), then a regeneration-stable tiebreak. The
  response adds `total_before_scoping` and `head_cutoff` so the scoping is visible
  ("top 500 of N"), and the frontend page shows it. All rows remain stored — the tail is
  retained, not deleted, and stays reachable to the CLI/measurement path — so the cutoff is
  a tunable read parameter. No schema change, no migration.

### Fixed

- **The corroboration-exclude mechanism in the novel-relationship generator is now live and
  guarded.** The exclusion list was declared in Wikidata-property-number space but subtracted
  from a set of field names, so it silently excluded nothing — and would have stayed a no-op
  even after an excluded property was captured. It is now declared in field-name space, with
  validation that raises on an unknown field and a mutation-verified contract guard proving the
  mechanism is reachable. No behaviour change today (the excluded properties are not captured).
  (#386)

## [0.116.0] - 2026-11-07

### Added

- **Novel-relationship candidate queue (read-only MVP).** A measurement surface that
  surfaces pairs of existing library entities which co-occur strongly on the
  title+description channel (lift ≥ 5 and support ≥ 5) but have no typed Wikidata tie,
  ranked by lift. New operator command `chronovista candidates relationships generate
  [--dry-run]` populates it; new read-only endpoint `GET /api/v1/relationship-candidates`
  (lift-ranked, paginated) and a read-only frontend page render it. Each row asserts only
  "candidate" — no verdict is written or exposed. Additive migration adds two tables
  (`relationship_candidates`, `relationship_candidate_generation_runs`); no change to
  existing tables. The novelty filter excludes direct Wikidata edges, shared
  co-membership, and shared attribute referents (country / place of birth /
  headquarters); ranking applies no support floor by design.

## [0.115.0] - 2026-11-06

### Added
- **Class relationships are navigable in both directions on the entity page.** A parent class now lists its subclasses in the "Referenced by" panel — previously that link was one-way, visible only from the child's page, so a class could not be walked down to its subtypes. The forward relations display also now gives the `subclass of` and `has part` edges the same sourced Wikidata attribution every other relationship carries (they previously rendered with a bare auto-generated heading and no attribution). Together these make class-level entities (concepts, technical terms) navigable top-down, the basis for fanning out from a hub to its members in the knowledge graph.

## [0.114.0] - 2026-11-05

### Added
- **Transcript grounding for candidate salience.** Candidate suggestions are ranked by how much evidence of a not-yet-library entity exists in your library; that evidence now includes video **transcripts**, not just titles and descriptions. A candidate discussed only in spoken content previously scored zero and was filed under "no match" — now it surfaces for review, with its transcript hit count recorded in the `salience_transcript` column (populated on regeneration). Transcripts are read as *effective text* (a segment's correction when it has one, else the raw text) through the same single rule the mention scanner uses, so grounding stays calibrated to what the detector would match; all transcripts count (no quality gate — over-surfacing is the right error for a discovery signal); and only the user's non-excluded languages are searched. The in-memory grounding index remains the matcher (streaming is deferred on a measured memory trigger).

### Changed
- **The zero-salience triage label names every source searched, and is derived from the backend.** With transcripts in the corpus, "No title/description match" became false. The label now reads "No title, description, or transcript match" and is built from a single authoritative backend source list (exposed as an additive `corpus_sources` field on the candidate summary API) rather than hand-written copy, so it cannot silently drift from the actual corpus again. A mutation-verified contract guard ties the source list to the per-source columns the grounder populates.

## [0.113.3] - 2026-11-05

### Added
- **Per-source candidate salience.** Candidate grounding now records distinct-video hits per corpus source — `salience_title`, `salience_description`, and `salience_transcript` (nullable; NULL = not measured per-source, populated by regeneration) — alongside the pooled `salience` total, and exposes them as additive fields on the candidate API. This is the storage foundation (ADR 015 D1) for later weighting of transcript vs title/description evidence; a schema migration adds the three columns.

### Changed
- **Grounding folds title and description separately.** The index previously concatenated title+description, which let a name match across the title→description seam (a false match). Scoring each source separately removes those concatenation artifacts; pooled salience is unchanged except for ~1 affected pending candidate (measured).

## [0.113.2] - 2026-11-05

### Fixed
- **Candidate triage no longer claims "No library presence" for unmatched candidates.** The `grounds_nowhere` bucket (salience 0) was labelled "No library presence" and defined as "Does not appear in your library at all" — a false statement, since salience counts matches only in video titles and descriptions and never reads transcripts. It is now labelled "No title/description match" and states that transcripts are unchecked, so a zero score is a weak signal rather than proof of absence. Display copy only; the `grounds_nowhere` API value is unchanged.

## [0.113.1] - 2026-11-04

### Fixed
- **Candidate salience now matches a candidate's aliases, not just its label.** Grounding scored a discovered candidate by matching only its Wikidata label against the title+description corpus, while the scanner matches a library entity's full canonical-name + alias set through the same shared detector. Candidates whose corpus mentions use a short form or acronym therefore grounded nowhere and were mis-triaged in the review queue (measured 3.8% vs 17.5% salience>0 on an institution sample). Generation now fetches aliases (batched, pre-fetched outside the generate session) and scores the full name set; the corpus token pre-filter became a union over name alternatives so an alias whose tokens the label lacks is never starved. Provenance records whether each candidate's salience used aliases, found none, or fell back because the fetch was unavailable. A mutation-verified fitness guard pins the behaviour.

## [0.113.0] - 2026-11-04

### Added
- **Explicit candidate seed allowlist.** Candidate generation now seeds from an explicit `SEED_ALLOWLIST` instead of an opt-out denylist, with two permanent mutation-verified fitness guards (baseline-containment and subset) so the governing set cannot silently drift. 26 new high-signal relations (the concept/ideology vein, event edges, work credits, small org edges) now seed review candidates; the expensive person/place-institution relations are captured but held capture-only.
- **`candidates list --relation <field>`** — filter the pending queue by originating relation, returning the complete set for that relation regardless of score or triage, so a newly-seeded low-scoring set is reviewable (it would otherwise bury in `grounds_nowhere`).
- **Wikidata property-capture expansion.** 68 new discovery-edge relations added to the capture registry across person/org/place/work/concept/event. Capturing is free (it only stops discarding a claim already fetched) and adds no review candidates on its own; backfilled additively onto existing entities.
- **`scripts/utilities/price_property_candidates.py`** and **`scripts/utilities/gen_relation_fields.py`** — property-candidate pricing and the generator for the committed frontend relation-membership JSON.

### Fixed
- **Item-valued entity properties now render as links.** On entity pages, item-valued attributes (occupation, country, ideologies, …) previously rendered as static text, ignoring the stored QIDs. They now linkify to the internal entity or to Wikidata, driven by a committed relation-membership JSON derived from the property registry.
- **The "Referenced by" inverse view now reflects captured relations.** It previously searched only a hand-maintained field list, so newly-captured edges (and `educated_at`) were invisible in it; its search set is now derived from the captured relations with a humanized-label fallback.

### Changed
- **Graph export node-attribute projection is derived** from the attribute property-groups rather than a hand-maintained list, with consistency guards that fail the export on registry drift. Relation edges continue to derive from the full capture set, so captured-but-not-seeded relations still appear in the graph.

## [0.112.0] - 2026-11-03

### Changed
- **Candidate generation no longer seeds from categorically-untypeable relations.** `award_received` and `position_held` are still mined as relation *facts*, but they no longer seed review-queue candidates: their targets (awards, offices) have no entity type and never will under the OntoNotes contract, so seeding them produced ~3,000 unfilable `other` candidates (a 0.03% approval rate). A regression test pins the exclusion. `part_of` is deliberately retained — its event targets now classify via P31 (v0.110.0).

### Added
- **`scripts/utilities/sweep_untypeable_candidates.py`** — clears the pending unfilable candidates already in the queue (there is no self-cleaning path), marking them `rejected` with a `policy:untypeable-relation` marker in `reviewed_by` so a bulk policy action stays distinguishable from a human verdict. Dry-run by default; `--apply` requires `--confirm-target`; writes a reversible id capture.

## [0.111.0] - 2026-11-03

### Added
- **`chronovista entities ground` command.** Grounds an *existing* entity to a Wikidata QID and enriches it (properties/P31, Wikipedia image, DBpedia id, Wikipedia categories), reusing the on-approval enrichment seam. Fills the gap between `entities create` (which makes an ungrounded entity) and candidate approval (which only grounds candidates generated from graph neighbours) — neither could link a known entity to a QID you name. Resolves the entity by UUID or by canonical name + `--type`; the Wikidata link is written through the single `build_grounding` constructor; enrichment is best-effort and never rolls back the grounding.

## [0.110.0] - 2026-11-03

### Changed
- **Event classification widened to real conflict/war/disaster classes.** The `event` type now recognizes the carried-level Wikidata classes that named happenings actually hold — wars (including civil, proxy, world, and total war and wars of aggression), armed/political/international/ethnic conflicts, military operations, offensives, invasions and raids, massacres and other mass-atrocity classes, terrorist attacks and hijackings, revolutions, hurricanes, and general political events — chosen by an offline ancestry walk and reviewed by hand. Interval classes (e.g. historical periods) and recurring-event classes (holidays, festivals) are deliberately excluded. The change re-types no existing entities (every matching stored entity was already an `event`); it makes future candidates and the corroboration badge classify these correctly. `event` remains outside corroboration coverage, so the change cannot surface a false "type may differ".

## [0.109.0] - 2026-11-02

### Added
- **New `law` entity type.** The named-entity taxonomy gains `law` — an OntoNotes peer for named legal instruments (statutes, acts of legislation, treaties). A `law` can be created, classified, filtered, and displayed (with its own badge) everywhere the existing types are, and legal-instrument entities previously misfiled as `work` are reclassified to `law` through the existing offline, reversible backfill. The classifier recognizes a narrow, reviewed set of legal-instrument classes; broad `document`/`agreement` classes and court decisions deliberately stay at their current type. `law` outranks `work` in classification precedence, so a treaty or statute is never left as a creative work. Added via the single-source entity-type vocabulary plus one schema migration — no duplicate lists.

## [0.108.0] - 2026-11-02

### Added
- **New `product` entity type.** The named-entity taxonomy gains `product` — an OntoNotes/schema.org peer of person/organization/place/event/work — covering software, apps, online/streaming/user-generated-content platforms, social-networking services, chatbots, and large language models. A product can be created, classified, filtered, and displayed (with its own badge) everywhere the existing entity types are, and entities that were misfiled as `organization` or `work` are reclassified to `product` through the existing offline, reviewable, reversible backfill. The classifier recognizes a reviewed, narrowly-drawn set of product classification classes; generic `website`/`news website` classes deliberately remain `organization`. Adding the type edits only the single-source entity-type vocabulary plus one schema migration (the single-source invariant, verified by an extended fitness guard); two pre-existing hand-maintained type lists were folded into that single source so the invariant now holds in fact.

## [0.107.2] - 2026-11-01

### Fixed
- **`chronovista enrich run` (and other commands) no longer print a spurious `GeneratorExit` traceback after succeeding.** Commands drove their work with `async for session in db_manager.get_session(...): … return`, and leaving that loop early threw `GeneratorExit` at the suspended yield, deferring the connection's cleanup to interpreter shutdown where it logged a stack trace — cosmetic (exit code 0, work done) but alarming to read. Every call site now uses the context-manager form `async with db_manager.session(...)`, where an early `return`/`break`/`raise` is ordinary control flow and the commit/rollback is deterministic. The old `get_session` generator is removed so the footgun cannot recur, and an architecture fitness test keeps it from being reintroduced. No change to what any command does or persists (verified, including a real-database test that a `--dry-run` recount still persists nothing).

### Fixed
- **On-approval category enrichment no longer holds a database session open across its Wikimedia network calls.** The entity-category step ran its article resolve, category fetch, and size fetch while holding the write session; because enrichment runs as a detached background task that can be cancelled at any `await`, a cancellation mid-fetch could leave an `idle in transaction` connection and deadlock later schema operations on the entity tables. The step now does all of its network session-less and persists in a short write session (pre-fetching category sizes so the write holds no network) — matching the pattern the image-fallback and foreign-category-crosswalk steps already followed. No behavior change to what gets stored; a regression test asserts no session is held while the network runs.

## [0.107.0] - 2026-11-01

### Fixed
- **Entity enrichment now retries a transient knowledge-source failure instead of silently losing the result.** DBpedia's SPARQL endpoint is unreliable, and the enrichment that runs on entity approval is a one-shot background task with no scheduled retry pass — so a momentary timeout or connection reset during those few seconds previously left the entity with no DBpedia link (or no Wikidata properties) until someone manually re-grounded it. All knowledge-source fetches now share one bounded retry/backoff policy (a `Retry-After` header is honored but capped, otherwise bounded exponential backoff, up to three attempts total), covering rate limits, server errors, **and** timeouts/connection resets — which is DBpedia's typical failure mode.
- **An upstream error returned with an HTTP 200 body is no longer mistaken for "nothing found."** Wikidata and MediaWiki report some failures (rate-limited, maxlag, bad params) as an HTTP 200 carrying an error object; this was detected on only one code path. It is now treated as a transient failure everywhere — most visibly, entity candidate search and resolve report "temporarily unavailable" instead of a misleading empty result when the upstream errors.

### Internal
- **The Wikidata/DBpedia/MediaWiki fetch layer is consolidated behind one shared transport (Feature 102, Phase B1).** The five async knowledge-source services — the Wikidata client, the DBpedia resolver, the entity-category fetch, the category-size fetch, and the page-image fallback — now compose a single `services.wikimedia_transport.WikimediaTransport` instead of each re-rolling the outbound-HTTP scaffolding that had drifted into two silent-wrong-result bugs. The transport owns the outbound identity (one `User-Agent` template with a per-service label), the per-request client lifecycle (plus a `run_sync` entry for future synchronous callers), the unified rate-limit/backoff policy, the unreachable-vs-empty result contract, request chunking, and MediaWiki `clcontinue` continuation (with the normalized/redirect hop re-attribution that prevents false-zero category results). Each service keeps only its endpoint, parameters, and response parsing; none performs its own HTTP scaffolding. Exceeding the continuation bound now raises an explicit incomplete signal rather than silently truncating a listing.
- **Three architecture fitness tests enforce the single entry point.** They fail CI if a `User-Agent` is assembled outside the shared template (the load-bearing exact-count guard), if MediaWiki `clcontinue` handling appears outside the shared continuation helper, or if a Wikimedia host/endpoint literal appears outside the fetch layer — each mutation-verified. This promotes the single-source invariant to the automated tier (Constitution v1.3.0), built on the Feature 101 pilot.
- **Corrected docstrings that promised a non-existent "next batch run"** would backfill a failed enrichment — no such scheduled sweeper exists, so the transport's retry is the only retry that path gets. The operator backfill now reports "unreachable" counts separately from "genuinely absent" and exits non-zero when a run is dominated by unreachable fetches, so a whole-run outage is no longer indistinguishable from real absences. No schema change, no migration, no new dependency, no API or CLI contract change.

## [0.106.0] - 2026-10-31

### Fixed
- **The CLI `entities create` command now stores the name exactly as typed.** It previously title-cased the name — flattening intentional mixed-case — which contradicted the verbatim-casing rule every other creation path follows. The name is now stored verbatim (whitespace-trimmed only), matching the web, approval, and classification paths.
- **The CLI `entities create` command now de-duplicates `--alias` values, matching the web path.** A `--alias` equal to the entity's own name, or a repeated `--alias`, previously collided with the alias uniqueness constraint and failed the command with an unhandled database error. Duplicates (by normalized form) are now dropped — the same de-duplication `POST /entities` has always performed — so the command succeeds. (An alias that normalizes to an empty string is still skipped; this now happens silently rather than with a per-alias console notice.)
- **The offline entity-resolution loader now writes grounding identifiers in the structured shape every reader expects.** It stored a bare identifier string under the `wikidata` key instead of the `{id, verified, status}` record that every `external_ids` reader assumes, so a reader could fail on a loader-created entity. The loader now produces the same structured shape as every other path.

### Internal
- **Entity creation is consolidated behind one shared core (Feature 101).** All five creation paths — the manual `POST /entities` endpoint, tag→entity classification, candidate approval, the CLI `entities create` command, and the offline resolution loader — now persist through a single `services.entity_creation.create_and_ground_entity` orchestrator that owns the all-status duplicate lookup, the insert via the uniquely-named `NamedEntityRepository.insert_new_entity`, the canonical `NAME_VARIANT` self-alias, and extra-alias de-duplication. Each caller keeps only its own policy: the conflict reaction (reject / supersede / link / skip), the type source, the description source, and the enrichment mode. The core performs no transaction control and no network I/O. Grounding identifiers are built by one `build_grounding` helper, and the two byte-identical `_schedule_enrichment` router helpers are unified into one `schedule_enrichment` in the enrichment service.
- **Architecture fitness tests enforce the single-entry-point invariant.** Three exact-count guards in `tests/unit/architecture/test_entity_creation_fitness.py` fail CI if an entity is inserted outside the core, a grounding dict is hand-built outside `build_grounding`, or a second enrichment-trigger helper is defined — promoting the invariant from review discipline to an automated check (the Constitution v1.3.0 "Single-Source Operations and Fitness Guards" rule). The collision-across-all-statuses fix (0.105.3) becomes structural: the all-status lookup lives in the core, so no new path can re-introduce an active-only check. No schema change, no new dependency, no API or CLI contract change.

## [0.105.3] - 2026-10-30

### Fixed
- **Creating an entity whose name matches a merged or deprecated entity no longer returns a 500.** The manual create endpoint checked for a duplicate only among *active* entities, but the uniqueness rule spans all statuses — so a name colliding with a soft-deleted, merged, or deprecated entity slipped past the check and failed at the database with an unhandled error. It now detects the collision across all statuses and returns a clean 409 that names the existing entity and its status.

## [0.105.2] - 2026-10-30

### Fixed
- **The entities list now shows the Wikidata description for entities that have no hand-written one.** An entity promoted from a candidate (or otherwise enriched) keeps its Wikidata description in a display-only reference block rather than in its own description field, so the list view showed "No description available" even though the detail view displayed it. The list now falls back to the same Wikidata description the detail page uses, badged "from Wikidata", so the two views agree.

### Internal
- Both `GET /entities` and `GET /entities/{id}` gain a nullable `fallback_description` field (the first `properties.wikidata_description` value, populated only when the `description` column is empty) from one shared backend helper — additive and backward-compatible. The entity list card and the detail header both render `description`, else `fallback_description` with the muted "from Wikidata" attribution badge, else "No description available." The detail page now consumes this backend field instead of re-deriving the fallback from the enrichment block in the frontend, so list and detail share a single source of truth (no divergent derivation). No schema change, no new dependency.

## [0.105.1] - 2026-10-30

### Fixed
- **Organizations are no longer mistyped as "other" when approved.** An entity whose Wikidata classification was a kind of organization the type table did not yet recognize (for example a military alliance, an international organization, a think tank, a research institute, a public university, or an online platform) was demoted at approval to the catch-all "other" type — worse than the plain-language guess it replaced, which already had it as an organization. Approval (and candidate generation) now treat the catch-all as "could not classify" and keep the more specific type instead of overwriting it, and those organization classes are recognized outright. A one-time, reversible re-type corrects the entities already affected.

### Internal
- Approval re-verification (`reverify_type`) and candidate generation now share one definition of "positive P31 evidence" by routing through `wikidata_taxonomy.suggest_entity_type`, which yields no suggestion for the catch-all OTHER — the Direction-A rule `backfill_candidate_types` already applied, so the three paths can no longer disagree (the disagreement *was* the bug: approval overwrote a specific stored type with OTHER while its siblings kept it). The organization classification set gains the classes that were falling through. Candidate `provenance` now records `type_source` (`"p31"` vs `"relation_heuristic"`) so a heuristic fallback is never silently indistinguishable from an authoritative classification. No schema change, no new dependency. Covered by taxonomy unit tests for the newly mapped classes and integration tests for the approval OTHER-guard, the mapping end to end, and generation's `type_source` on each path.

## [0.105.0] - 2026-10-29

### Added
- **Entities that only have a non-English Wikipedia article now get English categories too.** Some grounded entities have no English Wikipedia article but do have one in another language (Spanish, French, Hebrew, Arabic, …), so they showed no categories and dropped out of the shared-category similarity signal. The system now reads each such entity's foreign-language article categories and maps each one to its English equivalent (through the category's own Wikidata item), attaching the English categories it finds and skipping the ones with no English counterpart. This happens automatically whenever an entity is grounded, approved, or refreshed — so the entity-detail **Refresh** button recovers these entities — and a one-time backfill applies the same recovery to entities that already exist.

### Internal
- A single per-entity cross-walk primitive (`services/category_coverage.resolve_and_crosswalk_entity`) resolves a foreign-only entity's articles from its Wikidata sitelinks, fetches each foreign article's non-hidden categories (the category fetch is now language-parameterized, default English, so existing callers are unchanged), and cross-walks each category to English via its Wikidata item's `enwiki` sitelink — taking the **union** across all of the entity's languages, de-duplicated, and dropping only the categories with no English equivalent (the entity is still categorized with whatever cross-walks). Two thin callers consume it: the on-approval/refresh enrichment seam (`EntityEnrichmentService._store_categories`, which runs the cross-walk and its size fetch with no DB session held, then a short write — and skips any entity that already carries a DBpedia IRI, i.e. has an English article), and a dry-run-first, `--confirm-target`-gated, reversible bulk backfill (`scripts/utilities/backfill_foreign_categories.py`). Cross-walked categories are stored under the existing `wikipedia` source, indistinguishable from native ones, so they feed the shared-category similarity signal identically. No schema change, no new third-party dependency. Covered by unit tests (language parameter, pageprops lookup, union/dedup/drop, hyphenated-language host derivation end-to-end) and real-database integration tests (enrichment on approval + refresh, best-effort failure, the DBpedia-guard, backfill dry-run/apply/idempotency/reverse, and a downstream shared-category-bridge check).

## [0.104.1] - 2026-10-29

### Fixed
- **Entities whose Wikipedia article is reached through a redirect no longer show zero categories.** When an entity's derived article title was itself a redirect (a less-common spelling, or an older name that points at the canonical article), the category fetch read the redirect stub — which carries no categories of its own — and recorded the entity as "processed, zero categories", never retrying it. The fetch now follows redirects to the real article, so these entities pick up their true Wikipedia categories, which feed the shared-category similarity signal and the entity category panels. Re-running the category backfill recovers the affected entities (a reviewed audit of the grounded, DBpedia-linked, zero-category entities found almost all of them recoverable this way, with no genuine loss).

### Internal
- `EntityCategoryFetchService` (`services/entity_category_fetch.py`) now sends `redirects=1` on the `prop=categories` query and folds MediaWiki's `normalized`/`redirects` hop chain back onto each caller's original input title, so a resolved article's categories stay keyed by the title the caller asked for (without the remap the resolved page fails the title lookup and the entity is left processed-zero forever). No schema change, no new third-party dependency. Covered by a unit test that drives the full normalized→redirect chain and a request-parameter assertion.

## [0.104.0] - 2026-10-29

### Changed
- **Entity types are corrected from their own Wikidata classification.** A grounded entity whose stored type disagreed with what its Wikidata entry says it is — for example a company or a country that had been stored as a *person* — is re-typed to the correct kind, so it appears under the right type everywhere it matters (the type filter, the knowledge graph, and the person-only data-quality passes). The correction is reversible, runs read-only by default, writes only with an explicit confirmation of the target database, and is applied as a **reviewed subset**: the clearly-correct cases are corrected while genuine dual-type entities (a venue that is also a business, a movement that is also an organization) are held at their human-set type pending a dedicated pass.
- **The type filter and the create-entity suggestion recognize many more kinds of entity.** Common cases that previously fell through to "undeterminable" — U.S. states, government agencies and departments, universities, newspapers, television series, political ideologies and movements — are now classified and suggested correctly. The share of grounded entities with no confident type dropped from about 10% to under 5%.

### Internal
- Extended the shared Wikidata type classifier (`services/wikidata_taxonomy.py`) with ~25 high-frequency `instance_of` (P31) classes grouped by entity type under the existing precedence; only universal Wikidata class identifiers (public ontology) enter the mapping. A real-data validation proved **zero regressions** (no entity that already classified to a determinate type changes), and the extension is covered by a unit guard that re-asserts it. The corroboration view now **tracks** the classification table for its three types (person/place/organization) rather than being frozen, so the create-modal's suggested type and its "type may differ" badge can never disagree (monotonically #271-safe — it only turns a stale false "may differ" into a correct match); it still adds no new corroborating type. A new offline, dry-run-first backfill (`scripts/utilities/backfill_entity_types.py`, mirroring the established backfill tooling) re-types the mismatches the extension surfaces: it reads each entity's already-stored P31 (no knowledge-base calls), overrides the stored type only on positive determinate evidence (an undeterminable classification keeps the stored type), writes `entity_type` only (plus the automatic `updated_at`), is `--confirm-target`-gated, records only the rows it actually changed as a reversible capture, and supports an operator `--only <ids>` subset so a reviewed selection can be applied (the dry run is the review). No schema change, no new third-party dependency. Covered by unit tests (new-class mapping, precedence, zero-regression, corroboration tracking) and real-database integration tests (dry-run, gated apply with an all-columns FR-013 check, downstream type-filter consumer, stale-plan skip, merged-row exclusion, idempotency). The sibling candidate-type backfill (`backfill_candidate_types.py`) was also made Direction-A-consistent: it now keeps a pending candidate's stored type when its P31 classifies to the catch-all, instead of flooding the review queue with `other`.

## [0.103.0] - 2026-10-28

### Changed
- **Candidate entity types now come from Wikidata, not from the relationship that surfaced them.** Previously a candidate's type was guessed from the relationship it was reached through (so, for example, a country reached via a "founder" relationship was mislabeled a person). Candidates are now typed from their own Wikidata classification, so the type shown in the review queue — and the review **type filter** — are accurate, and approving a candidate creates a correctly-typed entity (the name+type duplicate check uses the true type too). A one-time backfill utility re-types the existing pending queue. When the knowledge base can't be reached or has nothing to say, typing falls back to the previous relationship heuristic, so generation never fails.

### Added
- **The create-entity modal suggests a type from Wikidata.** You can now ground a new entity to a Wikidata match *before* choosing its type, and the modal pre-selects the type that match suggests — you can always override it, and when Wikidata offers no confident type the selector is simply left for you to choose. The existing "type may differ" corroboration badge now draws on the same shared classification, so the suggestion and the badge always agree.

### Internal
- A single shared Wikidata type classifier (`services/wikidata_taxonomy.py`) is now the one source of truth mapping a Wikidata entity's `instance_of` (P31) to the project's entity types, with a fixed multi-type precedence and an honest catch-all. It replaces duplicated/divergent copies (the create-time corroboration table and a verbatim copy in the entity-resolution sweep tooling; a shallow category-discovery bucketer is deliberately left for later). The classifier feeds candidate typing at generation (a batched `instance_of` fetch performed **outside** the generation DB transaction so the session is never held across the network batch), a dry-run-first backfill of the pending queue, approval-time re-verification (pending candidates only; overrides the stored type only with positive P31 evidence, else keeps it), and the create-modal suggestion. The candidate search/resolve endpoints relax `entity_type` from required to optional (so grounding can precede type selection) and return an additive `suggested_entity_type`. No schema change, no new third-party dependency. Covered by unit tests (classifier mapping/precedence/determinism, corroboration-vs-classification decoupling) and HTTP-boundary + real-database integration tests (generation typing with heuristic fallback, the review filter, backfill dry-run/apply, approval re-verification, the resolve suggestion), plus frontend component tests for the grounding-before-type flow.

## [0.102.0] - 2026-10-28

### Added
- **Review candidate entities in the browser.** The seed-and-grow suggestion queue now has a full review surface on a new **Candidates** page — no command line needed. Generate suggestions with a click (the run happens in the background behind a progress bar), triage the queue with filters and sort plus a live summary, open a candidate to inspect its signals, provenance (which of your entities and relationships produced it, each linked), and a *View on Wikidata* link, then approve (which creates a grounded entity) or reject — each action tells you its true outcome and keeps your other views in sync. When you approve an entity whose name matches one of your tags, the entity page shows how many *additional* videos linking that tag would associate and lets you claim them in one click.
- **Evidence-based tag linking.** A matching tag is always surfaced (even when it adds no new videos, so you can still formally claim it); its name links to that tag's videos in a new tab so you can spot-check for a same-name-different-thing mismatch before linking; an opt-in "link this tag when I approve" checkbox (off by default, offered only for a single unclaimed match) links it as part of approving; and an info note states plainly that linking connects every video with that tag to the entity. The Candidates and entity detail pages also explain their terms (corroboration, salience, triage buckets, …) behind a small info control, "Candidates" sits under an **Entities** group in the sidebar, and an entity with no curated description falls back to its Wikidata one-line description (labeled as such).

### Internal
- Authenticated write endpoints wrap the existing review service: `POST /api/v1/candidates/{id}/approve` and `/reject` (approval schedules enrichment as a detached task so the request is never held across its network calls), `POST /api/v1/candidates/generation` + `GET /api/v1/candidates/generation/status` (a background sweep with a persisted `candidate_generation_runs` record — one new additive migration — driving a determinate percentage; a partial unique index enforces one run at a time and a heartbeat detects a stale run), and tag-footprint read + link endpoints that reuse the existing classify operation. New React review/detail pages, generation polling + progress, filters/summary, and the tag-footprint panel reuse existing frontend patterns. Tag ownership *re-assignment* is intentionally out of scope (the only re-classify primitive is destructive). No new third-party dependency. Covered by real-database API integration tests (approve/reject seam and FR-052 negative guarantee, generation lifecycle/concurrency/stale-reap/re-run-preserves-verdicts, tag-link no-double-count and refused re-assignment) and frontend component tests.

## [0.101.0] - 2026-10-27

### Added
- **Grow your entity graph from the entities you already have.** A new seed-and-grow candidate queue suggests entities worth adding by following your grounded entities' relationships to related things, then checking which of those actually appear in your own video titles and descriptions. Run `chronovista candidates generate` to build a ranked, triaged queue; review it with `chronovista candidates list` (filter by triage, type, token count, or possible-duplicate; sort by score, corroboration, or presence) and `candidates show`; then `candidates approve` to create a grounded entity or `candidates reject` to dismiss it. `candidates summary` shows progress. Nothing is ever created automatically — every entity comes from an explicit approval, and single-word names always require review. Re-running is safe: it refreshes still-pending suggestions and never disturbs ones you have approved or rejected, and it never suggests a rejected one again. The pending queue is also exposed read-only at `GET /api/v1/candidates`, `/candidates/{id}`, and `/candidates/summary` for a dashboard or script.

### Internal
- New `candidate_suggestions` table (one additive Alembic migration; channel-agnostic `source_channel` discriminator + JSONB provenance, unique per `(source_channel, wikidata_qid)`), its Pydantic Base/Create/Update/Full set, an async repository (race-safe `INSERT … ON CONFLICT DO UPDATE … WHERE pending` upsert and a compare-and-set verdict), a generation/scoring/review service, a Typer `candidates` command group, and a read-only FastAPI router. Generation is offline (reads stored relationship properties only); grounding reuses the shared entity-detection pattern builder verbatim (not a re-implementation) so a discovered name matches what the scanner would find; scoring is specificity-weighted presence (presence ÷ name commonness, with a corroboration boost) and ranks only. Approval reuses the existing entity creation + enrichment path; duplicates (identity already grounded, or a name+type collision) supersede rather than duplicate. No new third-party dependency. Covered by unit + property tests (scorer/triage/type-hint, a grounding-seam equality test) and real-database integration tests (upsert state machine, the cross-feature approve→read-back mutation, connectivity increase, raced/collision/failure paths, re-generation durability, and the read-only API).

## [0.100.0] - 2026-10-25

### Added
- **Richer entity facts from the knowledge base.** Grounding a person, organization, or creative work now captures a broader, evidence-chosen set of facts and shows the new relationships on the entity page. For people: awards received, notable works, and event participation. For organizations: parent and child organizations, owner, chairperson, chief executive, and affiliation. For creative works: creator, production company, and original broadcaster. The new relationships also appear under "Referenced by" on the other entity's page where that entity is tracked (for example, the owner of an organization sees it listed). Alongside these, new descriptive attributes surface as plain-text facts: religion/worldview, residence, and ethnic group for people; legal form, industry, political ideology/alignment, and the office held by the organization's head.

### Internal
- The curated field set was chosen by mining a local archive of every grounded entity's raw knowledge-base record, ranked by how often our own entities carry each property. Capture is additive-only — new keys in the existing properties store; no schema change, no migration, no new dependency, and no backfill of already-grounded entities (they gain the facts on re-grounding or refresh). New fields enter the kind-grouped capture registry only, so the derived capture lists and the graph export's relationship edges follow automatically. Two deliberate decisions, both evidence-backed and pinned by tests: `owner_of` is not captured (the owner side is shown via the inverse of `owned_by`, since the forward property is 99% dangling subsidiary links), and head-of-organization position is an attribute, not a relationship (its value is an office title, not an entity). Covered by backend and frontend unit tests, a real-seam capture integration test (parametrized across entity types, including a write-scoping assertion that grounding one entity leaves others untouched), and a referenced-by integration test.

## [0.99.0] - 2026-10-25

### Changed
- **Automatic Wikipedia portraits now fill in on grounding.** When you ground a new entity, re-link one to a different knowledge-base match, or press Refresh, the app now automatically pulls a freely-licensed Wikimedia Commons image from the entity's English Wikipedia page when the knowledge base has no usable image — no manual backfill needed. A real knowledge-base image always takes precedence, only free Commons images are ever stored, and re-grounding an entity now re-derives its Wikipedia image instead of losing it.

### Internal
- The Wikipedia free-Commons image fallback is now a best-effort step inside the shared on-grounding enrichment, reusing the existing licensing gate and image-block writer verbatim. It is detached and non-blocking: a Wikimedia failure is logged and never fails or delays the grounding. A manually-uploaded image does not suppress it (the automated slot is still filled so the manual/automated toggle has an image to switch to). No schema change, no migration, no new dependency, no API/CLI/frontend change.

## [0.98.0] - 2026-10-24

### Added
- **Automatic portraits from Wikipedia.** A new backfill fills an entity's portrait from the free image on its English Wikipedia page when the usual automated source has none — closing the gap for entities that previously showed only a placeholder. Only freely-licensed images hosted on Wikimedia Commons are ever stored; a non-free image, a fair-use image uploaded locally to Wikipedia, or an image whose licensing cannot be confirmed is always declined and nothing is stored. The backfill is a read-only dry run by default and writes only when explicitly applied, with the usual database-target safeguards (dev-database refusal, target confirmation) and a pre-change backup.

### Changed
- The entity portrait's source toggle now labels the automated option **"Automated image"** rather than "Wikidata image", since an automated portrait may now come from either Wikipedia or the structured-data source.

### Internal
- New `entities backfill-wikipedia-images` CLI command (dry-run-first, per-entity resumable, with a per-entity outcome summary that counts proven absences separately from failures). A Wikipedia-sourced image is stored in the existing automated-image block tagged `source:"wikipedia"`, served by the existing image resolver with no change, preserved across a property refetch, and overridden by a later real structured-data image. No schema change, no migration, no new dependency. The free/Commons license gate (all accept/decline paths), the source-tagged write boundary, the refetch-preservation/override contract, and the per-entity outcome counting are covered by unit and real-database integration tests.

## [0.97.0] - 2026-10-24

### Added
- **Manual entity portraits.** On an entity's detail page you can now upload your own image for an entity — useful when no good automated picture exists (no source entry, a source entry with no usable image, or a picture that is only available non-freely). The uploaded image takes precedence over the automated one and is never overwritten by enrichment; you can switch between your image and the automated image at any time without re-uploading, and replace or remove your image. Images are stored locally on your machine, never committed to version control, and are personal to you.

### Changed
- The entity detail response gains an additive `image` state object (whether a manual and/or automated image exists, the chosen display source, and a cache-buster version). No existing field changed, so existing consumers are unaffected.

### Internal
- New dedicated columns on `named_entities` (`manual_image_ext`, `manual_image_uploaded_at`, `image_source_preference`) via an additive migration, stored **outside** the enrichment property bag so a property refetch or re-grounding cannot overwrite or drop a manual image — proven by a real-database preservation test.
- New upload / switch-source / remove endpoints; magic-byte (content-signature) upload validation (JPEG / PNG / WebP, ≤ 10 MB); the manual image is served by the existing entity-image proxy ahead of the automated source.
- Added `python-multipart` as a declared dependency (required by the multipart file-upload endpoint) and regenerated `poetry.lock`.

## [0.96.0] - 2026-10-23

### Added
- **Manual association unlink.** On an entity's detail page you can now remove a video that is wrongly connected to the entity — including connections that arise only from a name/tag match with no stored record. The removed video disappears from the entity's video list and its count together (and from every other surface that reports the entity's associations), and it can be restored at any time from a new "Hidden from this entity" section. Excluding one video for an entity never affects that video's association to any other entity.

### Changed
- **Entity detail page remove control.** The entity detail page's earlier manual-association unlink control is replaced by the new "Not about this?" exclude control, which also removes name/tag-only connections (that the earlier control could not) and is reversible. The earlier manual-unlink remains available on the video detail panel for the single-mention case, so no capability is lost.
- The generic operation-undo endpoint now returns a 4xx error for operation types it cannot reverse, instead of a 500.

### Internal
- New `entity_video_exclusions` table (a per-(entity, video) negative association) with an additive migration; a second additive migration extends the entity operation-log `operation_type` CHECK with `association_exclude` / `association_restore`.
- The exclusion is subtracted inside every association reader (the shared arms-union anti-join helper plus the id-set readers), so the videos filter, association counts, co-occurrence, intersection, and the entity-detail list/panel all honour it without drift — proven by a real-DB parity test across those surfaces.
- Exclude/restore are recorded in the entity operation history with rollback data and are reversible through both the dedicated restore endpoint and the generic operation-undo.

## [0.95.0] - 2026-10-23

### Changed
- **The entity page's Categories section is now a tabbed control.** The two stacked category panels ("shares categories with" and "distinctive") are gathered into one accessible, keyboard-operable tabbed control, alongside two new views — so the four ways of looking at an entity's Wikipedia categories live in one place rather than a growing stack. Only the active view loads, so opening the page runs just the default view's query.

### Added
- **"All categories" view.** A direct, complete list of every Wikipedia category an entity belongs to — ordered most-specific-first, each showing its member count and linking to its category page. This closes a real gap: the "shares categories with" view ranks neighbour entities and is capped, so a category whose co-members each share only it with the entity could be omitted even though the entity is genuinely a member; "All categories" shows every membership unconditionally.
- **"Category members" view.** Choose one of the entity's categories and see its other members in context, without leaving the entity page.
- **Wikipedia article link in the entity's External identifiers.** Alongside the Wikidata and DBpedia chips, the entity page now offers a direct link to the subject's English Wikipedia article. It is derived from the DBpedia identifier the entity already carries (a DBpedia resource is the Wikipedia article title), so it needs no extra lookup and appears automatically wherever a DBpedia link is present.

### Internal
- New read-only endpoint returning an entity's categories with active member counts, ordered most-specific-first: a single grouped join — the distinctive-categories query generalized by dropping its sole-member filter — active-only and including the subject, so a sole-member category reads as one member (exactly the distinctive case). Paginated (default 50, ceiling 200). No schema change, no migration.
- A new accessible tab-panel container (ARIA tablist, lazy-mounting the active panel); the two existing category panels are reused unchanged as tab panels, guarded by a zero-regression test that asserts both remain reachable after the reorganization.

### Fixed
- **Recently-created entities now get their Wikipedia categories and DBpedia link.** The DBpedia resolver's User-Agent carried no contact, so Wikimedia's API returned 403 to the article-title lookup it falls back on for entities DBpedia doesn't already know (recent or niche subjects) — silently leaving them with no categories and no DBpedia identifier. The User-Agent now includes a contact URL, so the fallback succeeds and re-enriching such an entity populates both. (Established entities were unaffected, as their DBpedia lookup never reached the blocked call.)

## [0.94.0] - 2026-10-23

### Changed
- **The entity detail page is reorganized into collapsible groups.** Its roughly ten stacked sections are now gathered into five named, independently-collapsible groups — Knowledge base, Mention matching, Categories, Appears with, and Videos — so a given kind of information is easy to find without scrolling past everything else. Knowledge base sits directly beneath the entity's name and portrait as an at-a-glance dossier and gathers both directions of the entity's asserted relations (its outgoing Wikidata statements and the "Referenced by" inverse); the controls that decide what gets attributed to the entity (aliases, phonetic variants, exclusion patterns, tags) are consolidated under Mention matching; co-occurrence stands on its own under Appears with as the transcript-derived signal it is. Every section that was on the page before is still present and reachable, and all editing stays inline exactly as it was. The mention-matching controls start collapsed; the content-bearing groups start open. The layout is desktop-first.

### Added
- **"Distinctive — only this entity" categories.** The Categories group now shows, beside the existing "shares categories with" surface, the Wikipedia categories this entity is the *sole* member of — what sets it apart rather than what it has in common. Each links to its category page, and the sub-section is simply absent when the entity has no distinctive categories.

### Internal
- New read-only endpoint returning an entity's sole-active-member categories: a single grouped self-join with `HAVING count(*) = 1`, active-only on both the subject and the counted members (so an inactive subject is never mis-reported as distinctive), stably ordered, and paginated like its shared-category sibling (default page of 50, hard ceiling of 200) rather than returning an unbounded tail. No schema change, no migration.
- A new reusable accordion-group component — keyboard-operable, with screen-reader expand/collapse semantics — groups the existing section components unchanged; this is information architecture only, with no section internals or styling altered. A zero-regression guard test enumerates every pre-existing section and asserts each stays reachable within exactly one group after the reorganization.

## [0.93.0] - 2026-10-23

### Added
- **Creative-work credits on the entity page, both directions.** The app now captures the creative-work credit family — cast member, director, producer, screenwriter, composer — so a work's page lists its credited people (forward), and a person's "Referenced by" section lists the works that credit them (inverse), each navigable. The inverse labels are directionally correct (a work is "Directed by this entity" / "Has this entity in its cast" relative to the viewed person), reusing the Feature 087 reverse-relations machinery — no new panel.
- **Type filter on "Referenced by".** The reverse-relations panel can now be narrowed by the type of the referencing entity (its knowledge-base `instance_of`), so a prolific person's page can be filtered to just their films or series. The filter offers only the types actually present (no empty options), matches an entity that has several types if any matches, and is omitted when there is nothing to filter. Filtering is client-side over the already-loaded, bounded list.

### Internal
- Five creative-work credit properties added to the curated capture set (reaching both enrichment writers via the single source), with matching inverse groups in the shared relation-grouping definition and forward groups in the frontend mirror; the inverse reverse-relations query is unchanged (it spans whatever fields the grouping names). No schema change, no migration — the reverse query stays well inside its latency budget with the added fields.
- The reverse-relations response now carries each referencing entity's resolved `instance_of` labels (additive, backward-compatible on every response variant); the type filter consumes them client-side with no new endpoint or query parameter.
- The existing dry-run-default, target-confirmed, additive-merge, idempotent, reversible relations backfill was extended to populate the credit fields on already-grounded entities (its idempotency now compares statement content order-insensitively so a source re-ordering does not re-write); plus a read-only, advisory per-type field-prevalence measurement script.

## [0.92.0] - 2026-10-22

### Added
- **"Referenced by" on the entity detail page.** A new read-only panel shows the inverse of an entity's outgoing relations: the other library entities whose stored Wikidata relations point *at* the one you're viewing, grouped by relationship — members, employees, entities it founded, entities that name it as a significant person, and family ties. Each referencing entity links to its own page. Because the relationship is inverted, the groupings and labels are inverse-specific: an entity recorded as a relative of the viewed one is captioned by its own role toward the viewer (a descendant is shown as a descendant, never relabelled with the forward term), so the panel never asserts a backwards claim. Synonymous relations are unioned into a single group (membership covers both "member of" and "is part of"), so a highly-referenced entity reports its full count instead of a partial one. Attribute-like fields (country, place of birth or death) are excluded, because their inverse is a hub list rather than a relationship.

### Internal
- New additive, read-only endpoint returning an entity's inbound relations — grouped, source-attributed, active entities only, bounded per group. One statement over the existing `named_entities.properties` JSONB via array containment; no schema change, no migration. Measured at ~84 ms on the highest-inbound-degree entity in production, well inside budget, so no index was added.
- `founder` (Wikidata P112) is now captured in the curated property set, reaching both the batch and on-approval enrichment writers through their single shared source.
- A one-off, dry-run-by-default backfill merges `founder` and `significant_person` onto already-grounded entities: additive (never a full-replace that would wipe sibling blocks), idempotent (a re-fetch whose only difference is a fresh provenance timestamp writes nothing), target-confirmed before any write, and with a reversible before/after capture that is renamed into place only once the commit succeeds.
- The forward outgoing-relations display now unions synonymous relations the same way the inverse surface does. The two grouping definitions are kept separate — forward and inverse labels and family groupings genuinely differ — with a parity test pinning the invariants they must share (the synonym union and the field exclusions).

## [0.91.0] - 2026-10-22

### Added
- **Category detail page.** Clicking a category chip in the "Shares categories with" panel now opens a page listing the active library entities assigned to that Wikipedia category, each linking to its own detail page. This is the inverse of the shared-category panel: that answers "which categories does this entity share?", this answers "which entities are in this category?". Because category membership is an editorial fact (an entity is or is not assigned to a category), the page states it plainly ("Entities in this category") rather than hedging it as a signal. The page shows the category's name and active-member count, flags a broad/generic grouping, loads members a page at a time (so even a large category stays responsive), and shows distinct empty / not-found / recoverable-error states.
- The category detail page links out to the category's page on Wikipedia, so a viewer can see the full Wikipedia listing and follow it for further research.

### Internal
- Two new additive, read-only endpoints under a new `/wikipedia-categories` resource (the bare `/categories` path belongs to the YouTube video-category router): category meta (identity, breadth flag, active-member count) and the paginated member list. Members are returned in a stable total order (case-insensitive name, then id) so paging never skips or repeats, active entities only, bounded by an explicit page-size maximum. No schema change, no migration — reads the existing Feature 083/084 tables.
- The shared-category response now carries each shared category as an id+name object instead of a bare name — a breaking element-shape change to the just-shipped response, safe only because its sole consumer, the shared-category panel, moves in lockstep in this same change — so the chips can link to the new page by id; the aggregate query builds the id/name pairs from two identically, totally ordered aggregates.
- A category's "broad" flag reuses the same Wikipedia-wide size ceiling the shared-category surface uses to suppress hubs, kept as a separate, independently tunable constant.
- Frontend: a category-detail fetcher pair, its query hooks (one for meta, one infinite-scroll for members), and the page, mirroring the existing list-page pattern; the shared-category chips became links and the panel row was restructured so chip links are not nested inside the row link.

## [0.90.0] - 2026-10-22

### Added
- **"Shares categories with" on the entity detail page.** A new read-only panel lists the other library entities that sit under the same Wikipedia categories as the one you're viewing — surfacing, in the app, the shared-category bridge that Features 083/084 built and populated but kept backend-only. Neighbours are ranked by how many categories they share (then by how specific those categories are), over-broad "hub" categories are suppressed so coincidental groupings don't drown the meaningful ones, and each neighbour links to its own page. It is framed as a topical grouping, not an asserted relationship.

### Internal
- New additive, read-only endpoint returning an entity's shared-category neighbours — one row per neighbour, aggregated, ranked, hub-suppressed, active-only, and paginated by a single grouped query in the repository layer (the existing per-category bridge query is unchanged). No schema change, no migration.
- The ordering carries a final stable tiebreak so pagination cannot skip or repeat a neighbour when counts and specificity tie.
- Frontend: a shared-category fetcher, its query hook, and the panel, mirroring the existing "appears with" surface; wording is topical throughout and the panel degrades to a non-blocking, recoverable state on failure.

## [0.89.0] - 2026-10-21

### Internal
- **Entity category coverage expansion (backend only).** A dry-run-by-default, target-confirming backfill brings grounded entities from roughly one-fifth to ~95% category coverage by fetching each entity's categories from the live Wikipedia API (`prop=categories`, maintenance/hidden categories excluded) and recording them in Feature 083's tables — so the shared-category bridge now reaches the whole library instead of the small subset that previously had categories. No CLI/API/UI surface.
- **New entities are categorized automatically.** The on-approval enrichment seam gained a best-effort, add-only category step that reuses the *same* fetch/store pipeline as the backfill (never a parallel path). A fetch failure leaves the entity grounded with its other enrichment intact.
- **One uniform category namespace.** The categories previously loaded from a secondary source are re-fetched and replaced with the live-Wikipedia namespace (delete-then-add), so every entity's categories are drawn from one source and the bridge compares like with like. The rewrite is measured (an aggregate added/removed/unchanged diff is reported) and fully reversible (the backfill's gitignored capture records each affected entity's before/after, including the removed rows). A replace whose fetch comes back empty is skipped — an entity's categories are never deleted down to nothing.
- On-approval enrichment now runs its secondary best-effort steps (the knowledge-base identifier link and the new category fetch) only after the primary properties write succeeds; a failed or absent primary write defers all enrichment to the next backfill, keeping the "no further work on a failed fetch" behavior.
- Reuses Feature 083's tables, repositories, and global-size service unchanged — **no schema migration**.

## [0.88.0] - 2026-10-21

### Added
- **Normalized storage for entity categories.** Two new tables — `wikipedia_categories` (one row per distinct category, carrying its Wikipedia-wide `global_size`) and `entity_categories` (the entity↔category assignment) — make "which entities share a category" answerable by an indexed self-join instead of a per-entity JSONB scan. Categories were previously reachable only inside each entity's `properties` bag.

### Internal
- A shared-category **bridge** query (async repository) returns an entity's category co-members, optionally capped by category specificity (`global_size`); a category of unknown size is excluded under a cap, and an entity never appears in its own bridge. Exposed as a repository method only — no CLI/API/UI surface yet.
- A tracked, name-free service fetches a category's global member count from the live Wikipedia API (`categoryinfo`), with a Wikimedia contact User-Agent and graceful degradation (an unreachable category is left with a NULL size to fill later).
- A dry-run-by-default, target-confirming backfill migrates the existing categories out of `properties->'category'` into the tables **non-destructively** — the JSONB block is left untouched, so existing readers are unaffected — and writes a reversible capture of exactly what it inserts.
- Amends ADR-010 D3 (JSONB enrichment persistence) with a now-named failing consumer: the category pair-bridge self-join, which a JSONB inverted index cannot serve.

## [0.87.0] - 2026-10-18

### Added
- **Typed entity relationships are now navigable in the enrichment panel.** An entity's stored Wikidata relationships — employer, educated at, country, member of, political party, place of birth, position held, and subclass of — now render as links: an in-app link to the related entity's page when that entity is in your library, or an outbound Wikidata link when it is not. (A handful of relations such as family ties were already linked; this extends the set to the item-valued relations that were previously shown as plain text.)

### Internal
- Entity relation links resolve only to **active** entities: a relationship whose target has been merged, deleted, or marked inactive now falls back to an outbound Wikidata link rather than an in-app link to a hidden page. No effect on current data — it makes that behavior a property of the code rather than of the data.
- `make pre-push` now runs `alembic check` (model/migration drift) against a throwaway database migrated to head, reproducing that CI step locally so drift is caught before it reaches CI.

## [0.86.0] - 2026-10-17

### Added
- **Entity mention detection now finds names that span transcript segment boundaries.** The scanner previously matched only within a single segment, so a name broken across a segment break — the common case for auto-generated transcripts — went undetected. Detection now assembles each transcript's segments in order and resolves a boundary-crossing match to a single spanning mention, anchored at the first segment and counted once, including names split across three segments. A new nullable `end_segment_id` column on `entity_mentions` records the span's end; every existing single-segment mention is unchanged (`end_segment_id` is NULL).
- **Boundary-spanning transcript corrections.** A correction whose replacement has two or more tokens now distributes whole tokens across the segment pair (a single-token replacement keeps the absorb-into-one-segment behavior), and the corrected occurrence is recorded as one `user_correction` spanning mention through the same span-resolution primitive the detector uses.

### Changed
- **`POST /api/v1/batch-corrections/apply` with `cross_segment=true` now applies boundary-spanning corrections.** Previously that combination was a silent no-op for a name split across a segment break; it now distributes the corrected name across the pair, scoped to the segments the caller selected (an unselected neighbouring pair is never touched). This applies whether or not an `entity_id` is given — the spanning mention is recorded only when an entity is provided. Single-segment corrections are unchanged.

### Internal
- Detection and corrections share one span-resolution primitive, so both anchor spans identically and a single occurrence counts exactly once on every surface (denormalized counters, per-video summaries, the association arms) — never double-counted across the two segments it touches.
- Candidate-token pre-filter for the cross-segment scan: entities are indexed by the word tokens of their name forms, and each transcript runs only the patterns of entities sharing at least one token with its text, cutting a full-corpus scan from roughly 53 minutes to about 13 with byte-identical output. The single-space segment separator is load-bearing for the pre-filter's safety and is guarded at runtime.

## [0.85.1] - 2026-10-04

### Fixed
- **The co-occurrence panel count and the video it's ranked by now agree (#262).** The `/videos` relevance sort key ranks by visible-name mention volume, but the per-video count shown in the list counted *every* mention row (including ASR-noise forms that don't match the entity's visible names), so a video could be ranked lower than the number it displayed. The displayed count now applies the same visible-name/manual rule as the sort key.
- **Overview aggregates no longer count playlists the rest of the app hides (#235).** The Overview dashboard's "saved & forgotten" figure, its playlist inventory, and the saved-&-forgotten video filter ignored `deleted_flag` while the playlist list hides it, so a video saved only in a deleted playlist could be counted and deleted playlists inflated the inventory. All now exclude deleted playlists, via one shared predicate. (The reclassify CLI also no longer offers deleted playlists as promotion candidates.)
- **The "Type may differ" badge in Wikidata grounding no longer over-fires (#271).** Candidates whose entity type has no corroboration set (event, work, concept, technical term, other) always showed "Type may differ", conflating "we can't auto-verify the type" with "you may have picked the wrong category". Type corroboration is now tri-state: a match shows "Type match", a real mismatch shows "Type may differ", and an unverifiable type shows no badge at all.

### Internal
- Consolidated the entity↔video "visible-name" mention rule and the "playlist is visible" predicate each to a single shared definition, so a new surface can't silently diverge again (the class of bug behind #262/#235).

## [0.85.0] - 2026-10-03

### Fixed
- **The "appears with" co-occurrence panel now agrees with the video list it opens (#321).** The panel computed co-occurrence from mentions only — no tags, and not the visible-name rule — so for a pair that shares videos through a tag it showed a smaller number than the two-entity video list it links to, and tag-only pairs could be missing entirely. The panel now derives "associated" from the one shared definition the counts and the `/videos` intersection already use (mention ∪ canonical-tag ∪ alias-tag), under the same evidence scope and availability, so a partner's shared-video count equals the intersection total for that pair at every scope.
- **Entity association counts no longer exceed the video list behind them (#252).** The entity-list and detail-header video count ignored availability while the video list hides unavailable videos by default, so the count could read higher than the list it describes. The count, and its per-source breakdown, is now computed over the same available-only population as the default list. The entity detail page's own embedded video list is now available-only by default too, so the header count and the list on the same page agree.

### Added
- **Availability is a request dimension of the entity association endpoints.** `GET /api/v1/entities/{id}` (detail count), `GET /api/v1/entities/{id}/co-occurring`, and `GET /api/v1/entities/{id}/videos` accept `include_unavailable` (default `false`, mirroring the `/videos` list), so a caller can get counts, co-occurrence, and the entity video list over the unavailable-inclusive population and the numbers stay in step across views. The entity list keeps the default available-only count.
- **"Include unavailable videos" toggle on the entity detail page.** The entity's video list defaults to available-only (matching the header count); a toggle reveals deleted/unavailable videos when you want them.

### Internal
- Unified the entity↔video association rule behind a single definition. The co-occurrence panel was the last surface reading mentions raw; it now composes from the shared association arms via a new video-set-anchored association primitive (with an inverted alias-tag resolver, so the unbounded partner side reuses the same rule). No schema change, no new dependency.

## [0.84.4] - 2026-09-14

### Changed
- **Entity detail page: the portrait moved into the page header.** It now sits to the left of the name, description, and actions (larger, ~160–192px), and clicking it opens the full-resolution image in a new tab. When an entity has no portrait, a neutral placeholder holds the space. The image is no longer shown in the enrichment section (it was the same picture twice); a dedicated provenance view can be added later alongside a custom-image upload feature.

## [0.84.3] - 2026-09-13

### Fixed
- **Entities with very large Commons portraits now show an image instead of a placeholder.** A minority of Wikimedia Commons originals are enormous archival scans (measured up to ~47 MB) that exceed the image proxy's 5 MB cap and rendered as a permanent placeholder. The entity image path now asks Commons' imageinfo API for the original's size plus a downscaled URL in one metadata call, and fetches a high-resolution 1920px-wide downscale (~1–2 MB) only when the original is over the cap — portraits already under 5 MB (about 89% of the library) are still fetched at full quality, and the oversized original is never downloaded. The same sizing applies to `cache warm --type entities`.

## [0.84.2] - 2026-09-13

### Fixed
- **Wikidata grounding and the property backfill no longer get rate-limited.** The Wikidata metadata client sent a User-Agent without a contact URL, which Wikimedia's policy caps at ~10 requests/minute (429s) versus ~200/minute for a compliant one (ADR-010) — this is what throttled the `backfill-wikidata-properties` run and can stall create-time grounding. The client now sends a policy-compliant User-Agent that includes the project's contact URL. Completes the same fix applied to the image proxy in 0.84.1.

## [0.84.1] - 2026-09-13

### Fixed
- **Entity portraits now load reliably.** Wikimedia's User-Agent policy throttles (HTTP 429) requests whose User-Agent lacks a contact URL/email, which was silently blocking the entity image proxy from fetching portraits from Wikimedia Commons. The image fetch now sends a policy-compliant User-Agent that includes the project's contact URL, so portraits (and the `cache warm --type entities` pre-download) fetch successfully instead of being rate-limited.

## [0.84.0] - 2026-09-11

### Added
- **Grounded entities now capture a much richer set of Wikidata facts, shown on the entity detail page.** When an entity is grounded to a Wikidata item (at create/approval time, and via the backfill below), it now captures — in addition to the fields already collected — a portrait image, the name in the subject's native language, a birth name, key item-valued relations (spouse, father, mother, child, sibling, place of death, field of work, part of, unmarried partner, significant person), and social-media presence as a list of platform→handle identifiers (X/Twitter, Instagram, YouTube, Facebook, TikTok, Mastodon, official website — no follower counts). It also captures the item's one-line Wikidata description and its aliases as **display-only reference blocks**, which are kept entirely separate from — and never overwrite — the entity's own curated description or alias list. All of this rides in the existing `named_entities.properties` JSONB column with **no schema migration**.
- **The entity detail page renders the new fields**: the portrait (served same-origin through the image cache proxy), native/birth names, the relation set (each relation links to the matching local entity when one exists, otherwise out to Wikidata), social handles as profile links, and the Wikidata description/aliases as clearly-labeled, copyable, display-only blocks. Absent fields render nothing.
- **New `chronovista entities backfill-wikidata-properties` CLI** to apply the expanded field set to the already-grounded library. Defaults to a read-only dry run; `--apply` prints the target database, requires confirmation, writes a pre-change backup, refuses a dev database unless `--allow-dev`, paces its Wikidata requests, and is idempotent/resumable. A refresh **fully replaces the Wikidata-sourced blocks while preserving blocks from other sources** (e.g. DBpedia).
- **New read endpoints**: `GET /api/v1/entities/wikidata-map` (resolve Wikidata QIDs to local entities, for relation linking) and `GET /api/v1/images/entities/{entity_id}` (proxy an entity's Wikidata portrait, same-origin). The image proxy's SSRF allowlist now includes Wikimedia Commons.

## [0.83.0] - 2026-09-11

### Added
- **The create-entity Wikidata grounding picker can now reach a match that ranks below the first page.** The candidate search endpoint (`GET /entities/wikidata-candidates`) gained an `offset` query param (`0..200`) that pages deeper into the same ranked results — powering a "Show more" control that appends the next page. A new sibling endpoint, `GET /entities/wikidata-candidates/{qid}`, resolves a pasted Wikidata QID (or its `wikidata.org` link) directly to a candidate (the picker's paste-a-QID fallback), degrading exactly like the search endpoint: a malformed or unknown QID returns `candidate: null` with `unavailable: false`; a lookup failure returns `candidate: null` with `unavailable: true`; never a 5xx.

### Changed
- **The Wikidata candidate search now returns up to 7 matches per page by default (was 5), and accepts `limit` up to 20 (was 10).** `limit` is a maximum, so a caller that omits it simply receives more rows than before; the response shape is unchanged. The only in-repo caller is the create-entity picker.

## [0.82.2] - 2026-09-10

### Changed
- **Disambiguated the three same-named `OutputFormat` enums and documented two intentional name-collisions (#255 — closes the `debt-before-heavy-features` milestone).** Three independent CLI/service enums that happened to share the name `OutputFormat` (with *different* member sets) are renamed to `LanguageOutputFormat`, `PlaylistOutputFormat`, and `SegmentOutputFormat`; they were never mergeable (merging would let a command advertise a format it cannot emit). The remaining same-name cases are kept as-is with a documented rationale rather than changed: `TranscriptSegment` deliberately names three layers (domain model / ORM / API schema) and is disambiguated at import via the repo-wide `as …DB` convention, so renaming one layer would be inconsistent and renaming all is out of scope; and `AvailabilityStatus` keeps its full value set (only `available`/`unavailable` are populated today, the rest reserved for the deleted-content / recovery features). No behavior change and no API/CLI contract change — the `--format` option values are unchanged.

## [0.82.1] - 2026-09-08

### Fixed
- **A YouTube IP block during transcript download is now reported as a clear 503 instead of a misleading 404.** When YouTube blocks the caller's IP, the transcript fetch fails — but the failure was being disguised as "no transcript available" and surfaced as `404 No transcript is available for this video in any language`, which is actively misleading for a video that plainly has transcripts. Two gaps caused it: (1) `get_transcript()` classified the block by fuzzy keyword and, because the block message contains the word "transcript", let it fall through to a `TranscriptNotFoundError`; (2) the batch download only raised a service-unavailable error after **two consecutive** detected blocks, so a single block that emptied the result set (the other languages simply absent) slipped through as 404. Now a block raises `TranscriptServiceUnavailableError` at the source, and the batch path raises it whenever **any** block is detected and no transcript was retrieved — so the endpoint returns 503 with "YouTube is temporarily blocking requests from this IP address. Please try again later." Detection logic and the successful-download path are unchanged.
- **The transcript download no longer 500s when two requested languages resolve to the same stored language code (#306).** With a base + region preference pair (e.g. `de` and `de-DE`), the region-qualified track matching can resolve both to one stored `language_code`. The endpoint then tried to persist the same `video_transcripts` primary key twice in one request; the second insert hit the key, and because the error was swallowed without a rollback, the session was poisoned and the whole request failed with a 500 (nothing saved). The download now de-duplicates by the resolved language code within a request (skipping the second), isolates each language's write in a savepoint so a stray integrity error can't poison the session, and handles the integrity error explicitly. YouTube retrieval and the successful path are unchanged.

## [0.82.0] - 2026-09-08

### Changed
- **The entity-mention scan is now interruptible and resumable (#291).**
  - **The problem.** A scan over a large library ran as one long-lived database transaction that committed only at the very end. Pressing `Ctrl+C` — or any mid-run failure — rolled back the entire run, so hours of detection work were lost and had to be redone from scratch. A `--full` re-scan additionally deleted all of a scope's existing mentions up front, so an interruption could leave the library with fewer mentions than it started with.
  - **The fix.** The scan now commits **per batch** and reports a durable cursor after each commit. Stopping is safe (every committed batch is kept, clean exit, no traceback) and resuming is cheap: re-running the same command with `--resume` continues from the last committed position, repeating at most one batch. Resume state is keyed to the scan's scope (sources, entity/type/video filters, language, and whether `--full` was set) and tracked per source, so a combined transcript + title/description scan resumes each source independently and a completed phase is skipped rather than re-run. A detection-phase failure on one batch is logged, counted, and skipped (its cursor advanced so a resume won't re-hit it) instead of aborting the whole run.
  - **`--full` safety.** A full re-scan now deletes and re-derives its mentions one batch at a time, committed together, so no segment is ever left with its old mentions removed and the new ones not yet written — even under interrupt. Manually added mentions are never touched. Per-entity mention counts are recomputed as the scan progresses and reconciled across the full scope when a `--full` run completes.
  - **Scope notes.** No schema change, no migration, no new dependency — resume state is a small CLI-local file. The `scan_metadata()` (title/description) path has the same guarantees as the transcript path, and the whitespace-normalization backfill (#293), which drives a per-video full re-scan, is unchanged in outcome. See the operator guide *"Interrupt and resume a scan"*.

## [0.81.1] - 2026-09-07

### Fixed
- **`transcript normalize-whitespace` dry run no longer overstates the mentions it will regenerate (#293 follow-up).** The dry run projected *all* `rule_match` mentions on each affected video (transcript + title + description), but `--apply` only re-scans and regenerates **transcript-source** mentions — title/description mentions are managed separately and are left untouched. So the dry run's "Mentions regenerated" figure read a few thousand higher than the apply actually reported (in one prod run, 94,794 projected vs 90,294 applied — the ~4,500 gap was entirely untouched title/description mentions, not lost data). The dry-run projection now filters to `mention_source='transcript'`, so the two figures agree. Projection-only change; no effect on what `--apply` writes.

## [0.81.0] - 2026-09-07

### Fixed
- **Whitespace in caption text no longer hides matches in correction find/replace and the entity scan (#293).**
  - **The problem.** Caption files often wrap a cue across two display lines with a line break, or use a non-breaking space (U+00A0), a zero-width character (U+200B/U+200C/U+200D/U+FEFF), or a soft hyphen (U+00AD) where a normal space belongs. Text matching was literal, so a phrase or a multi-word entity name split by one of these was silently missed — a batch correction found nothing to replace, and the entity-mention scan skipped the mention. Because a literal scan cannot report what it fails to match, those losses were invisible. Across the corpus this affects tens of thousands of segments (dominated by line breaks, then non-breaking spaces).
  - **The fix.** A single shared, content-preserving normalizer collapses every whitespace run (newlines, tabs, non-breaking and other Unicode spaces) to one regular space, strips zero-width characters and soft hyphens, and applies Unicode NFC — never altering letters, accents, emoji, currency, or non-Latin scripts. Segment text is normalized where it is derived at **ingest** (the untouched original is retained in the transcript's raw data, so this is lossless), and both match paths also fold whitespace so a split phrase or name is found. The batch-correction search pattern is normalized too (so a pattern pasted with a line break matches), while regex patterns are left untouched.
  - **Recovering existing transcripts.** A new operator-run CLI command, `chronovista transcript normalize-whitespace` (dry-run by default; `--apply` to write; `--video-id` / `--limit` to stage), normalizes the affected videos' stored segment text **in place** (preserving segment identifiers, so corrections and mentions stay linked) and **re-scans** each changed video so its auto-detected mentions are regenerated with correct character offsets. Hand-made and correction-derived mentions are preserved; transcript corrections and the raw caption data are never touched. It commits per video (resumable) and is idempotent (a second run changes nothing). It is intentionally **not** an Alembic migration, so this heavy rewrite never fires unattended on a container restart.
  - **Scope notes.** The display-only full-transcript projection (`video_transcripts.transcript_text`) is left as-is: it is not a match/search surface, and its inter-cue newlines are meaningful structure. Two transient windows exist between deploying the code and running the backfill — a correction over still-dirty stored text won't find a split phrase yet, and a newly-recovered mention is briefly under-counted until the re-scan — both self-heal once the backfill runs, so run it promptly after deploying. No schema change, no migration, no new dependency.

## [0.80.0] - 2026-09-07

### Added
- **Mark and guard the canonical ("Primary") alias on the entity detail page (#301, follow-up to #298).** When an entity is created its canonical name is also stored as an ordinary name-variant alias (the "self-alias"), with nothing distinguishing it from user-added aliases.
  - **Primary badge**: the entity detail alias list now marks the alias that is the entity's own name with a **Primary** badge. Detection is derived at display time — the alias whose case/accent-folded name equals the entity's folded canonical name — so it needs no schema, backend, or API change. If a rename has left the self-alias stale (folding to none of the current canonical name), no alias is marked.
  - **Reinforced delete confirmation**: deleting the Primary alias now shows a distinct, stronger single-step confirmation that states the alias is the entity's own name and that its mentions stay (they also match the canonical name, so #298's guard keeps them). Deletion remains allowed and undoable; ordinary aliases keep their existing confirmation unchanged.

## [0.79.0] - 2026-09-06

### Added
- **Alias→mention provenance and undoable alias deletion (#298, follow-up to #289).**
  - **Undoable delete**: deleting an entity alias is now reversible. The deletion is recorded as an `alias_delete` operation capturing the removed alias and its removed mentions; an **Undo** affordance on the entity detail page (and the existing `POST /entities/operations/{id}/undo` route) restores both and recomputes counts. Undo is idempotent, rejects with a conflict (no partial restore) if a colliding alias was created since, and skips a mention whose transcript segment has since been deleted.
  - **Recorded provenance**: `entity_mentions` gains a nullable `alias_id` (FK → `entity_aliases`, `ON DELETE SET NULL`). The scan records which alias produced each auto-detected mention (attributing by the same case/accent fold detection uses; a span that folds to two aliases records NULL). Deleting an alias now prefers this recorded link — so it targets exactly that alias's mentions even after a rename — and falls back to the folded match for un-linked rows. Mentions whose text folds to the entity's **canonical name** are never removed (the name survives the deletion and still covers them), so deleting the canonical self-alias strips nothing.
  - **Backfill**: `chronovista entities backfill-alias-links` (dry-run by default, `--apply` to write) populates the link for historical auto-detected mentions where the fold is unambiguous; it never touches manual or correction-derived mentions and is idempotent.

## [0.78.0] - 2026-09-06

### Added
- **Delete and edit for entity aliases (#289).** Previously an alias could only be created — removing a mistaken one meant raw SQL, and "editing" meant delete + re-create. Now:
  - **API**: `DELETE /api/v1/entities/{entity_id}/aliases/{alias_id}` removes an alias, and the existing `PATCH` is extended to edit `alias_name` and `alias_type` (not just `case_sensitive`). A rename is re-normalized and re-checked against the entity's other aliases (409 on a normalized-duplicate collision); an empty PATCH body is a 422.
  - **CLI**: `chronovista entities remove-alias` (by alias text or `--alias-id`) and `chronovista entities edit-alias` (`--new-name`, `--new-type`, `--case-sensitive`/`--no-case-sensitive`).
  - **Frontend**: each alias row on the entity detail page gains an inline **Edit** control (name + type) and a **Delete** confirmation that surfaces how many mentions the alias has matched.
  - Deleting an alias also removes its **auto-detected** (`rule_match`) mentions, so the associations don't linger with no rule behind them; mentions added by hand or derived from transcript corrections are preserved, and the entity's mention/video counts are recomputed. (A recorded alias→mention provenance link and an undoable delete are tracked in #298.)

## [0.77.0] - 2026-09-05

### Added
- **Post-creation Wikidata re-grounding and refresh for entities (#292).** An entity's knowledge-base link is no longer fixed at creation time. The entity detail page's Enrichment section gains two actions over a new `POST /api/v1/entities/{id}/grounding` endpoint: **Change link** re-links the entity to a chosen Wikidata match (reusing the create-time candidate picker, with an editable pre-filled description), and **Refresh** re-fetches facts for the entity's current link. A re-link clears the old facts and DBpedia link in the same write so the previous subject's facts are never shown against the new link (no stale-facts window); a refresh leaves the current facts visible until the background fetch replaces them. Both actions run the fact fetch in the background — so a knowledge-base outage never fails the operation (the link and description still commit) — never change the entity's name, aliases, mentions, or tag associations, and write a distinct audit row (`reground` or `refetch`) capturing the before/after link, description, and actor.

## [0.76.4] - 2026-09-05

### Fixed
- **`entities scan --dry-run --limit` now bounds the title/description scan too (#290).** The `--limit` dry-run preview cap was honored only by the transcript path; the metadata path (`scan_metadata`, used for `--sources title,description`) had no `limit` parameter and no early-exit, so a dry-run scanned every video's title/description in full. `scan_metadata` now accepts `limit` and stops once that many preview matches are collected (mirroring the transcript scan), and the CLI passes `--limit` through to it. A parity test now guards `limit` (with the other shared filters) against drifting between the two scan methods again.

## [0.76.3] - 2026-09-05

### Changed
- **Disambiguated the duplicated `RecoveryResult` (part of #255).** Two different concepts shared the name: a takeout batch summary (`videos_recovered`, `videos_still_missing`) and a single-attempt recovery outcome (`video_id`, `success`). The takeout batch-summary type is renamed to `TakeoutRecoveryResult` (matching `TakeoutRecoveryService`); the `services/recovery` `RecoveryResult` is unchanged. Pure rename, no behavior change.

## [0.76.2] - 2026-09-03

### Changed
- **Consolidated the duplicated `LockAcquisitionError` (#205).** The enrichment service defined its own `LockAcquisitionError` that shadowed the one in `exceptions.py`. The two are now a single `ChronovistaError`-based class (its `lock_holder_pid` argument renamed to `pid`), so `except` clauses catch the same type regardless of which module they imported it from.

### Removed
- **Dead transcript-search code (part of #255).** Removed a dead duplicate `TranscriptSearchFilters` model — an unused second definition in `models/transcript_source.py` that no code imported — and the orphaned `VideoTranscriptRepository.search_transcripts()` method it paired with (no production callers; it built an unbounded, unpaginated result set). The live `TranscriptSearchFilters` in `models/video_transcript.py` is unchanged and still exported. The remaining #255 items (a same-named-but-divergent `RecoveryResult`, three distinct local `OutputFormat` enums, and split frontend test directories) are re-scoped on the issue — they are renames/moves, not duplicate removal.

## [0.76.1] - 2026-09-03

### Security
- **Hardening pass (#253).** Single-user localhost app, so live exploitability was low, but each was a real weakness:
  - **Image proxy** now fetches only from YouTube image CDNs (host allowlist) and no longer follows redirects, closing a server-side request forgery (SSRF) vector where a redirect or a poisoned stored thumbnail URL could steer the fetch to an arbitrary host.
  - **Rate-limiter / client identity** no longer trusts the client-supplied `X-Forwarded-For` header by default (new `trust_forwarded_headers` setting, off unless the app runs behind a trusted proxy), so a client can no longer forge its rate-limit bucket. The four duplicate client-IP helpers were consolidated into one.
  - Removed the unused `secret_key` setting (which carried an insecure default).
  - Removed inline database credentials from `alembic.ini` / `alembic-dev.ini` (the runtime URL already comes from the app config).
- OAuth token **encryption at rest** was split to #286 (the token file already uses owner-only `0o600` permissions).

## [0.76.0] - 2026-09-02

### Added
- **Entity search on the `/entities` page is now accent-insensitive and alias-inclusive.** A name searched with or without accents returns the same entities in both directions (e.g. `Renée` and `Renee`), and typing an entity's alias now surfaces that entity — while transcript-error (`asr_error`) aliases stay excluded so garbled auto-caption text can't surface an entity. Matching reuses the existing `lower(unaccent(...))` fold already used for accent-insensitive entity membership, so search and membership agree on what counts as the same name. Read-only: no schema change, no migration, and no change to the response shape. (Accent-insensitivity for transcript search, and a "matched via alias" indicator, are tracked as follow-ups.)

## [0.75.0] - 2026-08-31

### Changed
- **Internal: completed the #256 migration of the remaining API routers off inline SQL onto the repository layer and FastAPI dependency injection.** The `channels`, `playlists`, `entity_mentions`, `videos`, `topics`, `transcripts`, and `tags` routers — together with the previously deferred category- and channel-videos listings — no longer construct `select(...)` queries inline or hold module-level repository/service singletons; each endpoint's data access now lives in a repository method and is provided through `Depends`. There is **no user-facing or API change** — request parameters, response shapes, and status codes are byte-for-byte identical, and every migrated endpoint was checked for behavioral parity against real data (totals, ordering, and fields) before being committed. The videos list query was consolidated into a single reusable `VideoRepository.list_videos_filtered`, which the category- and channel-videos listings now share instead of re-implementing.
- **Category video pagination is now deterministic.** `GET /categories/{category_id}/videos` gained a stable `video_id` tiebreak (matching the channel- and main-videos listings), so pages no longer shift among videos that share an upload date. Result membership and totals are unchanged.

### Fixed
- **Listing a knowledge-graph topic's videos now respects `include_unavailable`.** `GET /topics/{topic_id}/videos` for slash-containing topic IDs (e.g. `/m/...`) is served through the catch-all detail route, which forwarded the request internally without passing `include_unavailable` — so the flag's `False` default arrived as an unresolved sentinel and the availability filter was silently skipped, returning unavailable videos regardless of the flag. The flag is now forwarded explicitly, so slash-containing topics behave the same as plain-tag topics and honor the query parameter.

## [0.74.5] - 2026-08-30

### Changed
- **Internal: migrated six API routers off inline SQL onto the repository layer and FastAPI dependency injection (#256).** The `sidebar`, `categories`, `settings`, `transcript-corrections`, `canonical-tags`, and `batch-corrections` routers no longer construct `select(...)` queries inline or hold module-level repository/service singletons; each endpoint's data access now lives in a repository method and is provided through `Depends`. There is **no user-facing or API change** — the public contract is byte-for-byte identical (verified by diffing the generated OpenAPI schema across all 83 endpoints), and each migration was checked for behavioral parity against real data. As part of the sidebar/categories work, a correlated-subquery category-count aggregate was rewritten as an indexed `LEFT JOIN` (measured ~3–13× faster on production data) and the category list gained a deterministic pagination tiebreak so pages stay stable when video counts tie.

## [0.74.4] - 2026-08-25

### Fixed
- **Transcript download no longer silently fails for videos that publish only region-qualified caption tracks.** The preference-aware download matched a video's available tracks against the user's language preferences by exact code, so a video offering only regional variants (e.g. `en-US`, `es-MX`) returned nothing for users whose preferences are bare codes (`en`, `es`) — a deterministic failure that surfaced as "no transcript." Downloads now fall back to base-language matching (a bare `en` request resolves an `en-US` track, preferring a manually-created one), and the transcript is stored under its real code.
- **Corrected several mislabeled language display names** — `es-MX` (Mexico), `es-ES` (Spain), `ru-RU` (Russia), `hi-IN` and `en-IN` (India) — which previously showed the wrong country.

### Changed
- **Language display names now come from a single source of truth.** The code-to-name mapping, previously copy-pasted across the CLI, the settings API, the transcript API, and the frontend, is consolidated into one backend module and one frontend module (the settings and CLI paths no longer duplicate it, removing an API-to-CLI import dependency). Regional variant names are standardized on their fuller forms (e.g. "English (United States)").

## [0.74.3] - 2026-08-23

### Fixed
- **Onboarding no longer falsely reports "new data available" after a restart, file sync, or Finder access.** The "Load Data Export" step decided whether a new import was available by comparing the Takeout export folder's modification time against the last load — so a crash/restart, Finder access, cloud-sync client, or bind-mount remount that only bumped the folder's mtime (without changing its contents) re-flagged already-loaded data as new, re-enabling the Start button on a library that was fully caught up. Detection now compares a content signature of the export — a manifest of every file's path and size, recorded at load time — so a pure mtime bump is ignored while a genuinely new export (a new dated folder, or added/edited files) is still detected. Dotfiles and dot-directories are excluded at every level, so macOS Finder churn anywhere in the tree does not trip it. The previous mtime check remains only as a fallback for projects loaded before this fix, until their next load records a signature. (#270)

## [0.74.2] - 2026-08-21

### Fixed
- **Entity pages with thousands of videos now load instead of timing out.** The entity video list built mention previews and description context for the entity's *entire* video population before paginating — an extra query per video — so a single 20-item page for a high-volume entity ran roughly one query per video (~10,000 for the largest) and blew past the query timeout, which the page then rendered as "No videos found." It now paginates first and enriches only the videos on the requested page. Measured on production, the largest entity's first page dropped from a ~20 s timeout to ~0.75 s; the result list, sort order, and source filtering are unchanged. (#269)

## [0.74.1] - 2026-08-21

### Changed
- **Filtering videos by channel no longer scans the whole library.** Added a plain index on `videos.channel_id`. Only partial (`channel_id IS NULL`) indexes existed before, so any `channel_id = …` lookup sequentially scanned every video — which slowed the channel videos list, the channel entity panel, and the channel-scoped video filter. Measured on production (~55,800 videos), the largest channel's lookup drops from a full sequential scan to a bitmap index scan (buffers read fall roughly 6,300 → 1,100). Additive, reversible, no data change. (#264)

## [0.74.0] - 2026-08-20

### Added
- **Channel pages now show the named entities that characterize the channel, ranked by distinctiveness.** A new "Entities" panel on each channel detail page lists the entities appearing across that channel's videos, ordered by how concentrated each one is on this channel (its share of that entity's appearances everywhere) rather than by raw frequency — so the list reflects what *this* channel is about instead of surfacing the same corpus-wide entities on every channel. Entities appearing in only one of the channel's videos are grouped separately under "Also appears", and large channels show the top 10 with a "Show all N" control.
- **Pin entities to filter a channel's videos.** Pinning one or more entities from the panel narrows the channel's video list to the videos associated with **all** pinned entities (AND). The filter lives in the URL, so it is shareable, reload-safe, and works with browser back/forward. The panel's per-entity count and the filtered result agree by construction — both use the same association definition (mentions plus tag associations), so a video associated with an entity only through a tag appears in both. Entity-dense channels (a few hundred entities) take a few seconds to compute the ranking; typical channels are fast. (Feature 070, #171)

## [0.73.0] - 2026-08-20

### Fixed
- **Filtering videos by an entity now returns every video associated with that entity, matching the counts shown elsewhere.** The `/videos` entity filter qualified videos on transcript/title/manual *mentions* only, so a video associated with an entity solely through a **tag** was dropped from the filtered list even though it was counted in the entity's totals and shown on the entity's video panel. The filter — both the required (`entity_id`, AND) and excluded (`exclude_entity_id`, OR) sides — now uses the same association definition as the counts (mentions plus canonical-tag and alias-tag associations), so the list and the counts agree by construction. Measured on production, this surfaces roughly 13,900 videos across 434 entities that were previously hidden from the filter, and removes none. Tag associations are included only at the default evidence scope; strict `min_evidence=transcript` behaviour is unchanged (measured 0 affected videos). (#260)

## [0.72.3] - 2026-08-19

### Fixed
- **Searching within a transcript now scrolls precisely to each match.** Pressing next/prev between search hits positioned the view using a fixed per-row height estimate, so with variable-height (multi-line) rows the target drifted further off the further down the transcript you searched — later matches were scrolled past the virtualized render window, so they were skipped and lost their active (orange) highlight. Navigation now scrolls using the list's real measured row offsets, centering each match reliably anywhere in the transcript and keeping its highlight visible. (Frontend 0.35.4.)

## [0.72.2] - 2026-08-19

### Fixed
- **Deep-linking to a transcript segment no longer shows a timestamp discontinuity.** Jumping to a specific segment (from a batch find-&-replace result or the transcript search page) previously loaded the start of the transcript *plus* a separate window around the target, leaving an unfetched gap — so scrolling up from the target jumped across several minutes of missing segments. The transcript now loads one contiguous window centered on the target and pages in **both** directions (earlier segments on scroll-up, later on scroll-down), so the surrounding context is continuous.

## [0.72.1] - 2026-08-19

### Changed
- **The ASR Error Patterns page now shows a "Remaining" column.** Each row now displays how many segments still contain the error token as a whole word (the actionable count), alongside the existing "Frequency" (how many times that correction was historically applied). Previously only Frequency was shown — and it does not decrease as you fix instances, so it read as "still N to do" when it wasn't. A capped count renders as e.g. `1,000+`.

## [0.72.0] - 2026-08-18

### Fixed
- **Entities named with accents now surface every mention of them, not just accent-exact ones.** Entity-mention detection already matches names accent-insensitively, but the queries that decide which entities appear on a video's entities panel and in an entity's video list re-checked the mention text case-insensitively yet **accent-sensitively** — so a mention written with a diacritic the saved name lacks (or vice versa) was recorded but hidden from both views, and the stored counts under-reported it. Membership and the counter recompute now fold accents the same way detection does (via the Postgres `unaccent` extension, applied per entity so it can never create a cross-entity association), so already-recorded accented mentions appear without re-scanning.

### Added
- **`chronovista entities recount`** — an operator maintenance command that recomputes the stored entity mention/video counts and alias occurrence counts from existing mentions using the accent-insensitive rule. Full and idempotent, with `--dry-run` to preview the deltas before applying. Run once after upgrading (take a database backup first); it is intentionally not run inside the migration.

### Migration
- New migration enables the `unaccent` PostgreSQL extension (a trusted extension, creatable by the database owner). Schema-only — no table or column changes, no data rewrite; the one-time counter reconciliation is the separate `entities recount` step above.

## [0.71.1] - 2026-08-18

### Fixed
- **ASR Error Patterns no longer over-counts "remaining" matches.** The diff-analysis page tallied a pattern's remaining occurrences with a substring match, so a token was counted inside longer words it merely begins (e.g. `ACME` inside `ACMES`). This over-reported the count and kept fully-corrected patterns showing as actionable while Find & Replace — which matches whole words — found nothing; a token that is a prefix of its own correction could never reach zero, since each correction re-creates the substring. The remaining count now matches **whole words** (word boundaries), consistent with what Find & Replace will actually change. The trigram-index prefilter and the result ceiling are preserved, and matching stays case-sensitive (a case-insensitive option is intentionally deferred, as it would sweep in false positives for common-word tokens).

## [0.71.0] - 2026-08-17

### Added
- **Grounding an entity now also fetches its DBpedia link, not just Wikidata.** When you ground an entity against Wikidata at creation, the background enrichment now also resolves the entity's DBpedia identifier (by QID, via `owl:sameAs` with an English-Wikipedia-sitelink fallback) and adds it to the entity — closing the gap where app-grounded entities had Wikidata properties but no DBpedia link, while batch-imported ones had both. The DBpedia step is best-effort and independent: its public endpoint is unreliable, so a DBpedia failure never affects the Wikidata properties that already landed, and an entity with no English Wikipedia article correctly gets no DBpedia link. The verified Wikidata identifier is preserved (the write merges into the identifier set rather than replacing it).

## [0.70.1] - 2026-08-17

### Fixed
- **Scan results now appear without a manual refresh.** When an entity-mention scan finishes, it now refreshes *both* sides of any association it changed — the video's entities panel and the affected entities' video lists — instead of only the side the scan was launched from. Newly detected associations were always correct in the database; they just stayed stale in the UI until a page reload, depending on which view you were on. (Frontend 0.35.1.)

## [0.70.0] - 2026-08-17

### Added
- **A newly grounded entity is enriched immediately.** When you ground an entity against a public knowledge base as you create it — standalone or by promoting a tag — its property set (occupation, country, dates, and so on) is now fetched in the background and appears on the entity detail page moments later, without a reload. Previously a freshly grounded entity showed only its identifier and an empty properties panel until the next batch resolution run; it now looks as complete as a pipeline-imported one. Creation itself is never delayed by the fetch, and if the knowledge base is unreachable the entity simply stays grounded with its identifier (no error surfaced) while the batch pipeline fills the properties on its next run.

### Technical
- **The on-approval fetch writes the same shape the batch load produces.** The curated field mapping and value-label resolution were ported into tracked application code (they previously lived only in an uncommitted resolution script that is absent from a fresh install), so the on-approval write and a later batch load agree by construction — a load neither conflicts with nor reshapes the app-written properties. The fetch runs off the request path as a background task and writes only the property bag, never the verified identifier or the human-edited display fields. It applies at create time only; refreshing already-existing entities remains the batch pipeline's job.

## [0.69.0] - 2026-08-16

### Added
- **An entity's knowledge-base grounding now lives in the database and is visible in the app.** The resolution process links entities to public knowledge bases (Wikidata, DBpedia) and captures a rich property set, but that enrichment previously lived only in an uncommitted working file — invisible in the product, absent from a fresh install. It is now landed into the database as the authoritative store and surfaced in an **Enrichment** section on the entity detail page: the grounded properties (occupation, country, and so on) with their provenance, and the external identifiers as links, with a **verified** indicator on any identifier a human confirmed. An ungrounded entity reads cleanly as "not grounded" rather than as an error or an empty block.
- **Ground an entity against Wikidata when you create it.** Creating an entity — whether standalone or by promoting a tag — searches Wikidata as you fill in the name and type, and offers a ranked shortlist for you to approve. Each candidate shows the signals needed to reject a look-alike: description, a type-match check, statement and reference-page counts, and a stub warning for machine-generated items. Approving one grounds the new entity with a verified identifier; grounding is always optional and never blocks creation, and approving a candidate offers to prefill an empty description from the match. Grounding depends only on the name and type, not on whether a tag happens to exist.
- **A load command for the captured enrichment.** `chronovista entities load-enrichment` mirrors the resolution export into the database — idempotent, refresh-safe (a value removed upstream does not survive), and write-scoped so it never touches human-authored display fields. It reports whether the export covers every active entity, so a stale partial snapshot is flagged rather than reported as a silent success.

### Migration
- **One additive column, reversible.** `named_entities` gains a `properties` JSONB column (default empty) for the enrichment bag; existing rows need no backfill and the load populates it afterward. The sibling identifier field widens from a bare string to a structured object (identifier plus verified/negative-result/link provenance) in place — no schema migration, a coordinated change applied by the same load.

### Technical
- **In-app grounding is identifier-only.** Creating and grounding an entity stores its verified identifier; the full property set is populated by the batch resolution pipeline, not fetched on creation.

## [0.68.0] - 2026-08-15

### Added
- **One definition of "which videos is this entity associated with", shared by every view.** An entity is linked to a video through several sources — spoken mention, title, description, YouTube tag, or a hand-made assertion — and each panel used to compute that set with its own query, so the numbers disagreed across views. A single resolver now derives the association set once, and the entity list, the entity detail, the video's entities panel, and the provenance filter all consume it. The vocabulary follows: the linked set is an entity's **associations** (the umbrella over mentions, tags, and manual links); a **mention** is the narrower text-anchored kind. The headline shows the count broken down inline by all five sources.
- **A provenance value for hand-made associations.** A manually asserted link — an entity whose name is in no transcript, title, description, or tag, but who is the subject of the video — is now stored with an honest `manual` provenance instead of being mislabelled a transcript mention.

### Changed
- **The entity list's video count now means the same thing as the detail page's.** The list read a denormalised, mention-only column while the detail computed the combined total, so a freshly promoted tag read as 0 in the list and full on the detail — as if the promotion had failed. Both now report the same combined association count. (Consumers see the same field name with corrected semantics; the value is generally higher than before.)
- **The video's entities panel shows the full association set.** It was mentions-only, so an entity linked to a video purely through a tag or a manual assertion was visible on the entity side and invisible on the video side. Both sides now agree by construction. Membership is the strict association set, so a stray non-visible-name mention that the entity detail already excluded no longer appears here either.
- **The source filter is a multi-select over provenance, not a single dropdown mixing axes.** It offers `{manual, transcript, title, description, tag}`; selecting several unions them, selecting one isolates it (so "tag only" and "manual only" audit views are possible), selecting none shows all. Detection method is no longer conflated into it — that is a separate axis and not a user-facing filter.
- **A name repeated in a video's description counts once.** On a single video's per-source breakdown, description occurrences flatten to presence while transcript occurrences still reflect true frequency, so metadata boilerplate no longer reads as strong signal. The distinct-video count is unaffected.

### Fixed
- **Provenance is derived from where the mention was found, never from how it was detected.** The video-list source labelling mapped every rule-matched mention to `transcript`, so a title- or description-only association was reported as a transcript one and leaked into a `source=transcript` filter (measured on one entity: 483 videos returned where 23 were transcript-sourced). The filter now agrees with the per-source breakdown for every source.
- **Manual evidence is retained under the transcript scope of entity intersection.** Reclassifying manual mentions to `manual` would have dropped them from the intersection's `min_evidence=transcript` view, which deliberately keeps the highest-trust evidence; that scope now matches `transcript` and `manual` both.

### Performance
- **The entity-list count is computed in the database, not by materialising rows in Python.** The resolver aggregates distinct-video counts with `COUNT(DISTINCT ... ) GROUP BY` over a union of the association paths, so a heavy entity's thousands of association rows stay in PostgreSQL instead of crossing into Python. The Python-normalised tag-alias path is injected as two array binds via `unnest` (one bind per array) rather than a row-per-pair `VALUES` list, which for a heavy page would exceed the driver's 32,767 bind-parameter ceiling. Measured on production: default entity page 467ms → 71ms, mentions-sorted first page 1,098ms → 517ms.

### Migration
- **One additive change with a data step, reversible.** `entity_mentions.mention_source` gains `manual` as a permitted value, and the existing hand-made rows (`detection_method = 'manual'` with no transcript anchor) are reclassified from the false `transcript` label to `manual`. The constraint is widened before the values are written and narrowed after they are reverted, so the up and down migrations are each valid at every step. The reclassification changes only the label: association counts and video-panel membership are identical before and after.

## [0.67.0] - 2026-08-13

### Added
- **Metadata for deleted videos can now be recovered from a third-party index.** `chronovista recover filmot` fills the title, owning channel and duration of videos YouTube no longer serves, from an index that retains records for removed videos. It is a sibling of `recover video` rather than an option on it: the two sources answer different questions and fail differently, and composing them behind one invocation would make the command the de-facto abstraction before there is a third source to generalise from. Requests are limited to one per second — the archive publishes no rate limits and returns no rate-limit headers, so the restraint is ours to keep.
- **The recovery is fill-only by construction, not by convention.** A third-party archive is weaker evidence than what the platform or your own export said, so it may fill a gap and may never contest a value. Each field's gate is re-asserted in the `UPDATE`'s own `WHERE` clause, not only when the candidate was read, so a writer that fills a field between selection and write is not overwritten — otherwise fill-only would be true by timing rather than by construction. Publication dates are never written: the value is not a parameter of the merge function at all, so no future edit can begin writing it by accident. No channel records are created; a channel the archive names but the library does not hold is reported, because creating a row to satisfy a foreign key is how placeholder data gets laundered into looking real.
- **"The archive had no record" and "we failed to ask" are counted and reported separately** throughout the run, including when it ends early. One is terminal for a video; the other means nothing was learned about it and it should be retried. Conflating them is the defect that hid 288 playlists, and the run summary keeps them apart on screen as well as in the data.
- **`chronovista playlist restore-hidden`** brings back playlists that a faulty enrichment pass marked as deleted, listing what it would restore before it does it.

### Fixed
- **A failed API fetch is no longer read as deletion.** Playlist enrichment inferred "this playlist no longer exists" from its absence in a batch response, so a request that never completed — a timeout, a transport error, a quota refusal — was indistinguishable from an authoritative "not found". A single bad pass hid the entire playlist library. The fetch layer now tracks which identifiers it genuinely could not resolve, and only identifiers the API actually answered about are eligible to be marked deleted.
- **Deletion now requires two consecutive confirmations and an owner check.** A playlist absent from one cycle records the observation; only a second cycle that also finds it absent marks it deleted. Ownership is verified before hiding anything, so a response scoped to the wrong account cannot mass-delete a library. A guard additionally refuses any single pass that would hide more than half of at least ten playlists — a proportion that no legitimate run produces.
- **Every provenance writer now goes through the repository.** The append-only tables shipped in 0.66.0 and nothing wrote to them: `record_video` and `record_channel` had zero callers while four sites went on assigning the packed column directly, so the join table was a snapshot frozen at its migration and drifting on every recovery and sync pass. The repository's own docstring claimed nothing else wrote that column, which was aspiration stated as fact.
- **A source's recorded field list accumulates instead of being replaced.** A source that filled one field on an early pass and a different field on a later pass was recorded as having written only the later one. The path is ordinary rather than rare — a run fills a title while the owning channel is still unknown, the channel is synced later, and a second run fills the channel — and it reached 23 rows before it was noticed. Note that rows predating the column being populated hold no field list at all; the fix makes future contributions accumulate but cannot reconstruct what was never recorded.
- **The image cache no longer fails on a directory that disappears mid-scan.** Before Python 3.13, `pathlib`'s `glob`/`rglob` raise `FileNotFoundError` when an entry vanishes between enumeration and the follow-up `stat`. On Docker's overlay2 that race fires readily against a cache of roughly 16,000 thumbnails across ~1,439 sharded directories, failing on a different random directory each run — the signature of a race rather than a corrupt tree. One helper now serves every scan, and guards the `stat` as well as the walk.

### Performance
- **The ASR Error Patterns page no longer appears to hang.** `GET /api/v1/corrections/batch/diff-analysis` took ~15s. Two loops counted remaining matches with `LIKE` against a `CASE` expression, and a trigram index cannot be used when `LIKE` targets one, so every iteration was a parallel sequential scan of the whole segment corpus. Both now filter the raw columns first as an index-eligible candidate super-set and keep the `CASE` predicate as an exact re-check. Measured on 1,964,881 segments: 15.9s → 2.7–3.8s, byte-identical response.
- **Remaining-match counts are no longer computed for callers that never read them.** One `COUNT` per correction pair cost 4.68s for 106 pairs against 0.13s for the grouping query preceding it, and 101 of the 106 came back zero. Two of the three callers discarded the result; they now opt out. The CLI, which displays the number, keeps it. This is not round-trip overhead — across 106 sequential awaits that was 1ms of a 4.68s loop — the queries were doing real work.
- **Per-token counting is bounded.** A short error token yields few trigrams, so the index returns a large candidate set the recheck mostly discards: for a 3-character token, 99,210 candidates to reach 3,333 rows, 96.6% discarded, with the heap block reads dominating. The same query ranged from 0.47s to 3.58s depending on what happened to be cached, and accounted for 30–65% of the request.
- **Four table walks seek by key instead of counting past rows.** `OFFSET n` makes PostgreSQL walk and discard *n* rows to reach each window, so a full walk costs O(rows²). The same defect was fixed in the entity mention scan previously; these four loops were left out of that change to keep it scoped.

### Migration
- **Two schema changes, both additive.** An index on `user_videos.video_id`, and `playlists.unavailability_first_detected` to support two-cycle deletion confirmation. The index matters more than it looks: the primary key is `(user_id, video_id)`, so a predicate on `video_id` alone cannot use it, and the playlist detail page batch-loads its watched flags with exactly that predicate — scanning the whole table to resolve at most 100 ids. Collapsing watch history to a single canonical identity sharpened this, because `user_id` now has cardinality 1 and the leading column discriminates nothing. Measured in development (988k rows): 253ms sequential scan → 2.8ms index scan.

### Technical
- **The playlist enrichment tests were rewritten.** The previous suite asserted against mocks configured by the tests themselves and passed regardless of what the enrichment code did, including while it was hiding the entire playlist library.

## [0.66.0] - 2026-08-10

### Added
- **Recovery provenance is now recorded additively.** When a video or channel is deleted, its metadata can still be reconstructed from archives — but more than one source contributes, and no single one is sufficient: a description comes only from the web archive, a duration only from the third-party index, and a title from any of them. Provenance was a single column that each pass overwrote, so whichever ran last claimed the whole row. Two new append-only tables, `video_recovery_sources` and `channel_recovery_sources`, hold one row per (target, source), so a later pass adds to the record instead of replacing it.
- **`source` and `source_detail` are separate columns.** The previous convention packed both into one string (`source:snapshot_timestamp`), which is why overwriting the source destroyed the archive capture timestamps along with the attribution. The model refuses a `source` containing `:` outright rather than storing a value that would look fine and be unqueryable.
- **`fields_written`** records which columns a pass actually wrote. Best-effort and explicitly a hint: a pass that does not populate it still records that it touched the row, which is more than the previous model could express.
- **[Where recovered metadata came from](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/recovery-provenance.md)** — why this is stored additively, what the denormalised column is for, and the three questions this deliberately does not answer.

### Changed
- **`videos.recovery_source` and `recovered_at` are now derived.** They are retained, and the API exposes them unchanged, so the video detail endpoint still needs no join per row. They now hold a projection of the join table — the most recent contributor — recomputed from it rather than from whatever the caller passed. This is deliberately a second copy of a fact, which is the pattern that caused the original problem; the mitigation is that exactly one code path writes them. That projection still rebuilds the packed `source:detail` form for existing readers, and the column can be dropped once none depend on it.

### Fixed
- **Restored the attribution of 92 rows** that a bulk import had relabelled. No video data had been lost — the titles and descriptions written by the earlier pass were intact — but the record of where they came from, including the archive capture timestamps, was gone. The repair adds the original source *alongside* the importer's rather than replacing it, so both facts are true; under the previous single-column model that restore was not possible to do correctly, since writing the old value back would have erased the fact that the importer also contributed.

## [0.65.1] - 2026-08-07

### Fixed
- **`entities scan --new-entities-only` now scopes every source, not just transcripts.** Two defects compounded. (1) `scan_metadata()` took no `new_entities_only` parameter and passed a hardcoded `False` to `_load_entity_patterns`, while `scan()` honoured it — so `--sources transcript,title,description` scoped the transcript half to zero-mention entities and silently ran the metadata half across every active entity. Measured: a dry run reported **139,845 mentions across 369 entities** where 27 were expected, and 277s instead of 31s. (2) With that fixed, the zero-mention set was still re-evaluated *per phase*: the transcript scan runs first and writes, so by the time the metadata scan loaded its patterns those entities no longer had zero mentions and were filtered out — **23 of 32 newly created entities ended up with transcript mentions only**, missing titles and descriptions entirely, which is the surface with 100% coverage rather than 2.4% and the one ASR does not mangle. The CLI now resolves the set once, before any phase runs, and passes it to both calls as explicit `entity_ids`. Backend-only; no schema change, no migration.
- The two scan entry points maintain parallel filter parameters by hand and had drifted by exactly this one. A signature test now pins them together so the next drift fails in CI rather than in production.

## [0.65.0] - 2026-08-07

### Added
- **An entity's tags can be managed from its page.** An entity only counts tag-associated videos if a canonical tag points at it, and nothing in the browser could create that link — an entity built before its tags acquired videos stayed under-counted, with no control to fix it. The entity page gains a **Tags** section that shows which tag represents the entity, what that tag has absorbed, and lets you attach, un-merge and unlink. The server chooses between linking and merging from the entity's current state rather than taking the choice from the caller: with no tag the chosen one is linked, with one it is merged into it, and with several the request is refused because there is no defined target to merge into. Search excludes any tag already representing an entity, so a tag belonging to somewhere else is never offered and the entity's own tag cannot be merged into itself.
- **`GET /api/v1/entities/{id}/tags`** returns the linked tag(s) with the tags merged into each, the operation that would reverse each merge, and whether the entity holds more than one link. A merged tag's video count is reported as what it contributed at merge time, not as a live figure — a merged tag owns no videos, so a live count would read zero and imply it brought nothing.
- **`POST /api/v1/entities/{id}/tags`**, **`POST .../tags/{form}/un-merge`** and **`DELETE .../tags/{form}`** implement the three operations. Un-merge reverses the whole merge operation, so one that folded several tags restores all of them; it is refused until confirmed, and the refusal names every tag that would return, because a count alone cannot be judged.
- **`exclude_linked` on `GET /api/v1/canonical-tags`**, defaulting to false so every existing caller is byte-identical.
- **`make pre-push`** reproduces all four CI jobs locally in CI's order and stops at the first failure. It mirrors the workflow rather than composing the existing targets, because `quality` also runs isort (which CI does not) and `test-unit` selected a marker no test carried.
- **Query timeouts on the three expensive entity reads** (co-occurring, entity videos, phonetic matches), raising `QueryTimeoutError` so a 504 flows through the RFC 7807 handler like every other error rather than as a bespoke response shape.

### Changed
- **Attaching a tag to an existing entity no longer creates an entity alias.** This applies to `POST /api/v1/entities/classify` with `link_entity_id` and to `chronovista tags classify --link-entity`. Entity aliases are curated patterns for detecting a name in transcripts and titles; a tag's form follows uploader convention and is frequently nothing anyone says aloud. The previous behaviour wrote one alias per link, producing zero-occurrence entries that polluted the detection ruleset for entities the caller only meant to point a tag at. Promoting a tag to a **new** entity still creates its self-alias — an entity's own name is a legitimate pattern.
  Aliases created by the old behaviour are left alone. They are identifiable from `tag_operation_logs.rollback_data.created_entity_alias_ids` on classify operations and removable with `chronovista tags undo <operation_id>`; an operation that deleted aliases it never created would be indistinguishable from the defect itself.
- **Merging a tag now clears its `entity_id`.** A merged tag owns no aliases and cannot reach a video, so it must not continue to claim an entity. Exactly one canonical tag may now carry a given `entity_id`, readable without a status filter.

### Fixed
- **Undoing a merge restores the source's entity link.** Paired with the change above: clearing `entity_id` on merge without restoring it on undo would not move the link, it would destroy it — on the path taken when something has already gone wrong. The rollback data already recorded the previous value; undo now reads it.
- **`make test-unit` ran no tests at all.** It selected `-m "unit"`, a marker `pytest.ini` does not declare and no test carries, so it deselected all 8,167 and exited 0 — reporting success while running nothing. `make test-integration` had the same shape of defect, running 153 of 1,308 tests: it printed a plausible pass while skipping 88% of the suite. Both now select by directory, which is what their documentation always claimed.
- **Repaired tag aliases stranded on merged canonical tags**, where a merge left rows pointing at a tag that holds no `entity_id`, so the two entity-association paths disagreed by exactly those videos.
- **A missing entity no longer produces a 404 naming the canonical tag.** The service reports a missing entity and a missing tag with the same `ValueError("... not found")`, and the router's error mapping keys on that substring; both records are now resolved before the service is called.
- **Error messages no longer contain command-line vocabulary.** Clients render the problem-details `detail` verbatim, so a service message ending "Use `--force` to override" reached the browser as advice about a flag no HTTP client has.
- **The server-side query ceiling now sits below the client's.** Both were 10 seconds, so they raced and the client generally won — its budget covers the whole round trip while the server's covers the query alone — making the structured 504 effectively unreachable from a browser.
- **A cancelled query no longer leaves its session unusable.** `asyncio.wait_for` cancels mid-flight, leaving the transaction failed, so the next statement raised `PendingRollbackError` instead of the timeout the caller expected.

### Documentation
- **[Make an entity count the videos its tags are on](https://github.com/aucontraire/chronovista/blob/master/docs/user-guide/entity-tags.md)** — the tag workflow end to end, including how to undo each step.
- **[Tags and aliases are not the same thing](https://github.com/aucontraire/chronovista/blob/master/docs/architecture/tags-and-aliases.md)** — why these are two relationships rather than one, and what follows from that. This distinction is the root of every defect listed above.

## [0.64.0] - 2026-08-06

### Added
- **An entity's type can be corrected from the detail page.** Choosing the wrong type when creating an entity is easy, and there was no way to fix it: `PATCH /api/v1/entities/{id}` and `EntityCurationService.update_entity` handled name and description only, so the only remedy was a direct database `UPDATE` — which skips both the audit log and the collision pre-check. The edit form gains a Type select, driven from the shared `ENTITY_TYPE_LABELS` map so its options cannot drift from the types the database accepts. Type changes are recorded in `entity_operation_logs` with before/after, so a mis-click is undoable like any other entity edit.

### Fixed
- **The uniqueness pre-check now evaluates the pair it actually constrains.** `uq_named_entity_canonical` is on `(canonical_name_normalized, entity_type)`, but the check ran against the entity's *existing* type. For a retype that always passed — the entity is excluded from its own query — and the duplicate then failed at flush time as an `IntegrityError` (HTTP 500) instead of a clean 409. Both values are now resolved before one check. The undo path carried the same latent defect, restoring a name while checking it against the current type, and is fixed the same way.
- **The edit request accepts a JSON string for `entity_type`.** The request model is strict, and Pydantic strict mode will not coerce `"place"` into the enum — it requires an enum instance, which no HTTP client can send. Every retype returned 422, surfaced in the UI as a generic "Failed to save changes." Service-level tests passed throughout because they call the service directly with a plain string and never exercise the schema; endpoint tests that PATCH real JSON now cover the gap.
- The 409 message no longer blames the name alone: a collision can now originate from a type change.

## [0.63.0] - 2026-08-05

Entity curation. Everything here serves one workflow: seeing why a mention matched, deciding it was wrong, and rebuilding without it.

### Added
- **Per-alias case-sensitive matching (#177).** An alias that is also an ordinary English word matches every occurrence of that word, and exclusion patterns cannot close the set — the word appears in arbitrary constructions. A **Match case** switch on each alias row restricts that one alias to its exact capitalisation.
  - **Per-alias, and deliberately not a rule.** Measured on real data, one entity's lowercase occurrences were almost entirely the common noun, while another's were mostly the person — automatic transcription had simply failed to capitalise a proper noun. The two want *opposite* settings and nothing in the schema predicts which, so a heuristic like "case-sensitive when the alias is a dictionary word" would get the second one backwards. Only a human reading the mention contexts can decide, which is why #176 is a prerequisite rather than a convenience.
  - **Defaults to off**, exactly how every alias has always matched. No backfill, and no existing alias changes meaning on upgrade.
  - **Toggling rebuilds mentions**, because matching rules are applied when a scan runs. Without that the switch would appear to do nothing.
  - New `PATCH /api/v1/entities/{entity_id}/aliases/{alias_id}`. Alias responses gain `id` and `case_sensitive`.

### Fixed
- **Transcript and title mentions had no stored context (#176).** `mention_context` was populated for description mentions only — **114,397 mentions on a real corpus, 67% of all rule-matched mentions**, with no record of why they matched. Judging one meant re-fetching the segment or video and re-slicing by offset, which blocked curation generally and blocked it hardest where it was needed most. The snippet comes from the *corrected* transcript where a correction exists, and preserves accents: it reads as written, so `"Perú"` is never quoted back as `"Peru"`. Existing rows stay `NULL` until an `entities scan --full` backfills them.
- **The entity scan button added mentions instead of rebuilding them (#179).** An incremental scan only ever adds, so removing an alias or adding an exclusion pattern left the matches it should have retracted in place — and the scan then reported success while the wrong mentions survived. It now always rebuilds, which is also free: transcript segments are not indexed by entity, so an incremental scan walks all of them anyway. Renamed **Rescan Mentions**, with a line stating that hand-curated mentions are kept — true, since the delete is scoped to machine-detected matches.
- **The browser drew a second dropdown over every combobox (#175).** Four components declared the ARIA combobox pattern without `autoComplete="off"`, so the browser's form-history dropdown stacked on top of the component's own suggestion list — two competing lists over one input, with the native one replaying previously typed values on a surface the app cannot style or clear.

## [0.62.0] - 2026-08-04

### Added
- **Entity intersection — find the videos where several entities all appear (Feature 062).** Entity filtering was single-entity only, so the library could tell you everything mentioning one person but not what two people had in **common** — the entry point to most relationship-oriented questions it can answer.
  - **Set filter on the videos list.** "Mentions all of" accepts several entities and returns only the videos where every one of them has a qualifying mention. An AND across entities, so adding one always narrows. Sets of three and four are ordinary rather than exceptional: 7,062 videos in a real library carry three or more distinct entities. Each result row shows, per entity, its mention count and the timestamp of its **first** mention — and shows nothing rather than a misleading `0:00` when an entity appears only in a title or description and therefore has no position in time.
  - **Exclusion.** An OR across excluded entities, in deliberate contrast to the required set's AND: a video mentioning any of them is removed regardless of how many required entities it matches. Works with an empty required set, which answers a different question — "everything that isn't about this". An entity present in both sets is rejected with an explanation rather than silently returning nothing.
  - **Evidence scope (`min_evidence`).** A "transcript only" toggle requiring the entity was actually *said*, not merely listed in metadata. Expressed over mention **source** only, never detection method: the two are orthogonal, and every manually added or user-corrected mention is transcript-sourced, so restricting to transcript retains all of them rather than discarding the highest-trust evidence in the system. The scope applies symmetrically to exclusion — measured against production, excluding the most-mentioned entity removes 8,496 videos under the default scope and 870 under transcript-only, so applying it to one side and not the other would mean a single request in which the same video both does and does not mention an entity.
  - **"Appears with" panel.** On each entity's detail page, the entities sharing the most videos with it. Activating one opens that exact pairing on the videos list. **The count shown equals the total landed on** — both derive from the same qualification rule *and* the same video population, which is what makes the promise hold. Loads independently of the page, since it is the slowest query in the feature and computing it synchronously would penalise precisely the well-connected entities people open most.
  - **Relevance ordering.** Ranks by combined mention volume, tiebroken by video id so pagination cannot duplicate or drop a row. Auto-selected only when an entity filter is active *and* no sort was chosen; an explicit choice always wins.
  - **Shareable addresses.** Required entities, exclusions and the evidence scope all live in the URL, so a filtered view survives refresh, back-navigation and copy-paste. Entity names are re-fetched from the ids on load, so a bookmarked link shows names rather than UUIDs.

### Changed
- **Entity type colours are now uniform across every surface.** One pill shape with two contents: the Entities page and entity detail header put the *type* in it (the legend that teaches the convention), and every other surface puts the entity's *name* in the same colour. The video-page mention chips previously rendered **every** entity in indigo regardless of type, directly contradicting the convention the Entities page teaches — a place, an organization and a person looked identical. The palette now has one definition point, consumed by four call sites; two components and one page previously carried private copies, one of which was missing two types and mis-cased a third.
- `sort_by` on `GET /api/v1/videos` now carries a distinct unset state so "caller sent nothing" is distinguishable from "caller explicitly chose upload_date". Behaviour for existing callers is unchanged; the OpenAPI default moves from `"upload_date"` to a nullable schema.
- `ApiError` now carries the server's RFC 7807 `detail`, so a rejected filter can name the value it rejected instead of showing a generic message.

### Fixed
- Entity filter changes did not refresh the videos list — the request URL was correct but the TanStack Query key omitted the entity parameters, so a cached unfiltered result was served until a hard reload. The filter-panel count had the same shape of bug from a separate call that omitted several filters entirely.
- The "appears with" panel linked to `/?entity_id=…`, and the root is an index route whose redirect carries no query string, so every parameter was dropped on landing.

## [0.61.0] - 2026-08-03

### Added
- **Watched vs. saved, in-context and in aggregate (Feature 061).** "Watched" and "saved in a playlist" are independent facts, and the UI could not tell them apart. Watched-status derives **solely** from `user_videos.watched_at` and is never inferred from playlist membership — YouTube does not remove watched videos from Watch Later, so a playlist legitimately holds a mix.
  - **Per-playlist stats and filtering.** Each playlist detail page gains a `total / watched / unwatched` header and an All / Watched / Unwatched filter. The header describes the whole playlist and deliberately does **not** move with the filter, while the result count does — two quantities that are asserted separately, because conflating them is the easy bug. The filter lives in the address as `?watched_status=`, so a filtered view is shareable and the dashboard can deep-link into it. Each row carries its own watched state, batch-loaded per page.
  - **New Overview Dashboard** at `/overview`, headlined by **Saved & Forgotten** — videos saved to a curated playlist and never watched (609 on the author's library) — plus Watch Later depth, a playlist inventory by type, and library-wide rollups. One request serves every figure, so the numbers cannot disagree with each other.
  - **New `GET /api/v1/overview`**; `GET /api/v1/playlists/{id}/videos` gains `watched_status` and a `stats` object with `watched: bool` per item; `GET /api/v1/videos` gains `saved_unwatched`.
  - Read-only throughout: no migration, no schema change, no write path, no CLI change.

### Fixed
- **The History playlist is not "trivially all-watched".** It holds 2,997 videos of which 116 have no watch record — the Takeout playlist export and the watch-history import are separate sources and need not agree. A non-empty Unwatched view for History is correct output, not a bug to be "fixed" by inferring watched-status from membership.

### Performance
- **Query shape, not indexes, is what matters here** — a third instance of the same lesson in this repo. Measured against production (89,465 memberships, 51,271 watch rows), each pair returning *identical numbers*, so value-only tests cannot tell them apart:
  - playlist header: correlated `EXISTS` **25,676 ms** → non-correlated `IN` **69 ms**
  - dashboard: `LEFT JOIN LATERAL` per membership row **50,893 ms** → CTE form **131 ms**
- Under a watched filter the per-page watched lookup is skipped entirely: the page's rows already satisfy the `WHERE` clause, so re-querying would ask the database to rediscover what it just proved.
- The dashboard CTEs are deliberately **not** `MATERIALIZED`. Each is referenced once, so PostgreSQL inlines and plans across the boundary; forcing materialisation measured *slower* (~134 ms vs ~85 ms). The win over the LATERAL form came from removing the per-row correlation, not from an optimisation fence.
- Measured: `/overview` **98 ms** (budget 2 s); playlist page **50–99 ms** across all three filter values (budget 1 s).

### Accessibility
- The filter is a keyboard-operable tablist with arrow/Home/End and an exposed selected value; result-count changes are announced through a live region; watched state is carried by **text**, never colour alone; every dashboard figure is bound to its label via `dl`/`dt`/`dd`; system lists are marked with the words "System list" rather than styling.

### Internal
- Saved & Forgotten has exactly **one** derivation, consumed by both the dashboard and the videos-list filter, so the two cannot drift — an equality test guards it as a backstop rather than doing the job of the mechanism. "Curated" is tested **positively** as `playlist_type = 'regular'`, so `liked` and `favorites` — types the upstream enum defines but this feature never names — are excluded automatically; `is_system` is likewise derived as "not regular" rather than from a hardcoded pair. The playlist inventory is produced by `GROUP BY` over whatever exists, which makes a newly-introduced playlist type visible instead of silently absent.
- `StatGrid` extracted from Settings' database-statistics grid on its third call site.
- Filed during this work: **#160** (`make quality` cannot pass and diverges from CI), **#161** (`user_videos` lacks an index on `video_id`).

## [0.60.0] - 2026-08-02

### Fixed
- **Watch history is no longer split across duplicate user identities (Feature 060, fixes #153).** The same person's data was stored under three independent conventions — the real YouTube channel id, a `takeout_user` placeholder, and `default_user` for language preferences — because identity was *derived at each write from ambient auth state* rather than resolved once and persisted. A Takeout load before OAuth wrote `takeout_user`; a later load after OAuth wrote the channel id; two parallel histories resulted. Every downstream reader of watch history had to union across identities and hope they agreed.
  - **A prior fix (PR #98) did not work and is removed here.** Its enrichment-time migration was a *skip-on-conflict* `UPDATE … WHERE video_id NOT IN (SELECT … canonical)`, not a merge. Because the placeholder was a strict subset of the real identity, every row hit the skip condition, so it migrated **zero** rows and left the placeholder behind — silently (wrapped in `try/except` → warning) with no invariant test to catch it. It ran on every enrichment for months while appearing fixed. That dead block is deleted.
  - **New `chronovista identity` CLI** — `status`, `repair [--dry-run]`, `reset [--dry-run]`. The repair is a general **merge-then-delete** (per shared video: latest `watched_at` via `GREATEST`, logical-OR of `liked`/`saved_to_playlist`, greatest `rewatch_count`; overlapping placeholder rows deleted only after their values are merged in; the remainder re-keyed). It never assumes the placeholder is a clean subset, runs in a single transaction, is idempotent, and refuses rather than guessing on an unrecognized identity configuration (e.g. two real channel ids).
  - **Safety.** Before deleting, the repair writes a JSON pre-image of **both sides** of the merge to persistent storage — the placeholder rows *and* the survivor rows it overwrites in place, since a survivor `watched_at` that loses to a newer placeholder timestamp exists nowhere else afterward. The file is written `.provisional.json` and renamed `.committed.json` only after commit, so an aborted run can't be mistaken for a completed one. Integrity invariants (distinct watched videos, distinct liked videos, sum of per-video max rewatch count) are compared before and after **inside** the transaction and any change aborts and rolls back. `--dry-run` executes the same code path in a transaction that is rolled back instead of committed, so preview and apply cannot diverge.
  - **A canonical-identity resolver** resolves the local identity once, persists it in a new `app_identities` singleton row, and is read by every writer — so a second identity can never be minted. Once persisted the identity is final and is never promoted or re-derived. Loading is never gated on authentication: a fully offline Takeout-only user persists a documented local constant, which `identity reset` can later fold into a real channel. Language preferences are re-keyed off `default_user` in the same transaction, with a primary-key collision refused rather than guessed.
  - **API** endpoints that write user-scoped data now resolve the identity via a dependency that returns **409 `IDENTITY_NOT_ESTABLISHED`** when none exists — a read request can never mint an identity as a side effect.
  - **Guards against recurrence.** A cross-table integration test asserts every identity-bearing table uses the single canonical identity (not a per-table "≤ 1 distinct" check, which would pass while two tables used *different* single identities — the exact pre-fix state). A structural test fails the build if any identity literal is reintroduced outside the resolver. Both would have caught #153 at introduction and PR #98's no-op.
  - New Alembic migration `060_add_app_identities` (purely additive). CI's integration job now runs `alembic upgrade head`. No frontend changes, no new dependencies.

## [0.59.0] - 2026-08-02

### Added
- **Playlist type classification from Takeout (Feature 058).** Playlists imported from Google Takeout are now classified into their real `playlist_type` (`watch_later`, `history`, `liked`, `favorites`) instead of every playlist defaulting to `regular`. A single shared classifier keys off the canonical YouTube system-playlist id (`WL`/`HL`/`LL…`) when present, else a case-insensitive English name match ("Watch later", "History", "Liked videos", "Favorites"), else `regular`.
  - **Import** sets `playlist_type` at creation time (new playlists only; the seeder's update path is a no-op for existing rows).
  - **New CLI** `chronovista playlist reclassify [--dry-run]` backfills already-imported playlists. Promote-only (never downgrades a non-`regular` playlist), idempotent, interruption-safe, with per-type reporting.
  - **API** `GET /api/v1/playlists` now includes `playlist_type` on each list item (detail already exposed it) and accepts an optional single-value `?playlist_type=` filter (invalid value → 422).
  - Backend-only; **no schema migration** (the `playlists.playlist_type` column already existed), no new dependencies, no frontend changes. Watched-status derivation is unaffected. Prerequisite for the planned Overview Dashboard "saved but never watched" insight.

## [0.58.2] - 2026-07-27

### Fixed
- **Onboarding "Load data export" no longer stays enabled after a completed load.** The Start button is gated by a "new data available" signal computed as `export_mtime > last_loaded_at`. Two bugs kept it stuck on: (1) `export_mtime` was the newest mtime of *every* entry in the takeout dir — including a macOS `.DS_Store` that Finder re-touches, which sat newer than the last load and permanently signalled fresh data; hidden/dotfiles are now excluded from both export detection and the mtime scan. (2) `last_loaded_at` was inferred from `MAX(video.created_at)`, which never advances when a load imports a Takeout whose videos already exist (an idempotent re-import) — so the signal could never clear. A successful `load_data` run now records an explicit completion marker in the writable data dir, and `last_loaded_at` is the most recent of that marker and the newest video row. Backend-only; no schema change, no migration.

### Changed
- **Onboarding data-export card now points at the `takeout` folder, not the container path.** The card previously showed `Expected path: /data/takeout` — the path *inside* the Docker container — which was confusing since users drop their Google Takeout export into the root-level `takeout/` folder that compose bind-mounts there. The copy now leads with the `takeout` folder ("Place your Google Takeout export in the `takeout` folder…"), and the raw resolved path is demoted to a small muted `app path:` debug line. Frontend copy only.

### Fixed
- **Cross-segment candidate suggestions load again (batch corrections page).** The `GET /corrections/batch/cross-segment/candidates` endpoint had grown to ~20s and tripped the frontend's 10s request timeout, so the "Suggested Cross-Segment Candidates" panel showed "Failed to load…". Two causes: (1) the adjacency query filtered on a `CASE(has_correction, corrected_text, text)` expression, which is opaque to the existing `pg_trgm` GIN indexes and forced a full parallel seq-scan of the ~1.5M-row segment self-join — it now filters the raw `text`/`corrected_text` columns (a super-set candidate filter; the existing effective-text re-check preserves exact correctness), so the trigram indexes engage; (2) very short boundary splits (1-2 char fragments like `M`/`lo`) had almost no index selectivity and dominated cost — such splits are now skipped unless at least one side is a 4+ char anchor and neither side is a single character, which also removes low-quality noise candidates. End-to-end discovery dropped from ~20s to ~3s. No schema change (the trigram indexes already exist from migration `056`).

### Added
- MkDocs documentation setup with Material theme
- Comprehensive user guide and API reference
- **Entity display-name control (Feature 057).** Edit a named entity's display name and description from the entity detail page, and choose the display name when promoting a tag to an entity — decoupled from the source tag (whose casing no longer flattens the entity name via `str.title()`). The tag→entity link still matches on the normalized (case-insensitive) form, so a differently-cased name never breaks it. Edits are recorded in a new `entity_operation_logs` table with rollback data and are undoable (`POST /api/v1/entities/operations/{id}/undo`), mirroring the tag operation-log pattern; web/API operations are now attributed to `user:local` instead of a hardcoded `cli`. New `PATCH /api/v1/entities/{id}`; `POST /api/v1/entities/classify` gains an optional `display_name`.

### Fixed
- **Recover from stale lazy-loaded chunks after a redeploy.** Route pages are code-split with `React.lazy`; when the app is rebuilt, chunk filenames get new content hashes and old chunks 404, so a browser tab still on the previous build fails with "Failed to fetch dynamically imported module". The app now handles Vite's `vite:preloadError` by reloading once (guarded against loops), and the server serves `index.html` with `Cache-Control: no-cache` so the reload fetches HTML referencing the current hashes.
- **Entity mention scans no longer report a false "Scan failed."** The entity and video scan endpoints (`POST /entities/{id}/scan`, `POST /videos/{id}/scan-entities`) now run asynchronously — they return `202` with a `job_id`, and the frontend polls `GET /api/v1/scan-jobs/{job_id}` for progress and result. Previously the scan blocked for minutes and tripped the client timeout (reporting failure) even though the backend completed and committed the mentions.
- **Entity mention scanning now catches accented spellings.** The scan matched aliases accent-sensitively (case-insensitive only), so an alias like `Peru` never matched `Perú` in transcripts, titles, or descriptions — even though accented and unaccented spellings normalize to the same alias. Scanning now folds diacritics on both the alias patterns and the scanned text (offset-safe, so transcript seek positions and stored mention text stay correct) and matches exclusion patterns consistently. The duplicate-alias message now explains that accents and case are ignored. Re-run `entities scan --full` to pick up previously-missed accented mentions.

## [0.57.0] - 2026-07-20

### Added
- **Feature 056: Tag Merge UI with Contains-Match Search**
  - **Frontend tag merge (US2)**: New `/tags/merge` page reached via a "Tags" collapsible sidebar nav group. Search for and select source tags, designate a target, preview the exact impact, and execute a merge without leaving the browser — surfacing the existing `TagManagementService` CLI capability in the web UI
  - **Contains-match search (US1)**: `GET /api/v1/canonical-tags` gains a `match_mode` parameter (`prefix` default, `contains`) so searching "Ada Lovelace" finds "Professor Ada Lovelace". Contains results are relevance-tiered (exact → prefix → mid-string); the video filter keeps its prefix/limit-10 behavior unchanged
  - **Merge preview (US2)**: Read-only `POST /api/v1/canonical-tags/merge/preview` computes exact post-merge counts via `COUNT(DISTINCT video_id)` over the source+target union — videos tagged with more than one selected tag are counted once (no client-side summing that would overstate impact)
  - **Configurable result limit (US3)**: Merge search surfaces up to 50 results while the video filter stays at 10
  - **Session-scoped undo (US4)**: The post-merge banner offers undo via `POST /api/v1/canonical-tags/operations/{id}/undo`; a copyable operation ID enables `chronovista tags undo <id>` later
  - Three new REST endpoints delegate to the existing `TagManagementService`; new `get_tag_management_service()` DI provider

### Changed
- `useCanonicalTags` frontend hook accepts optional `matchMode`/`limit`, defaulting to `prefix`/10 so the existing video filter request is byte-for-byte unchanged

### Technical
- Backend version: 0.56.0 → 0.57.0
- Frontend version: 0.25.0 → 0.26.0
- **Migration 056**: adds the `pg_trgm` extension + 3 GIN trigram indexes (`canonical_tags.canonical_form`, `canonical_tags.normalized_form`, `tag_aliases.raw_form`)
- Contains search uses a `UNION` of trigram-indexed id lookups (~5ms) instead of an OR-based scan (~130ms on production-scale data of ~150K canonical tags / ~170K aliases)
- Cross-feature data-contract integration test (merge → re-query every downstream consumer) and SQL-SET-columns mock per the Cross-Feature Data Contract Verification principle
- Backend 92–95% coverage on changed modules; 108 new frontend tests

## [0.56.0] - 2026-04-01

### Added
- **Feature 055: Incremental Tag Normalization** (Issue #124)
  - **Incremental CLI Mode (US1)**: `chronovista tags normalize --incremental` processes only tags in `video_tags` that have no corresponding `tag_aliases` entry, skipping the full 500K+ tag corpus; resolves new tags in seconds instead of minutes
  - **Dry-Run Preview (US1)**: `--incremental --dry-run` displays a Rich Panel summary (total unresolved, new canonical, reused canonical, skipped) and Rich Table (Raw Form, Normalized Form, Action) without writing to the database
  - **Automatic Normalization After Enrichment (US2)**: `enrich run` automatically normalizes new tags after enrichment completes; runs silently unless errors occur; errors logged at WARNING level without failing enrichment
  - **Skip Normalize Flag (US2)**: `enrich run --skip-normalize` bypasses automatic post-enrichment normalization
  - **Onboarding Pipeline Integration (US3)**: `_factory_normalize_tags()` uses `run_incremental_backfill()` instead of `run_backfill()`; "Normalize Tags" step shows AVAILABLE when unresolved tags exist even if canonical tags are present; progress reported via onboarding UI
  - **Unresolved Tag Detection**: `VideoTagRepository.get_unresolved_tags_with_counts()` uses LEFT JOIN anti-pattern to find tags with no `tag_aliases` entry
  - New aliases use `creation_method='auto_normalize'` for traceability (distinct from `'backfill'` and `'manual'`)
  - Both `video_count` and `alias_count` updated on affected canonical tags after incremental inserts

### Fixed
- Entity Mentions Panel on video detail page now displays "Technical Terms" section header instead of raw `technical_term` snake_case string

### Changed
- Backward compatible: `chronovista tags normalize` (without `--incremental`) continues to run the full backfill as before

### Technical
- Backend version: 0.55.0 → 0.56.0
- Frontend version: 0.24.0 → 0.25.0
- No database migration — reuses existing `canonical_tags`, `tag_aliases`, `video_tags` tables
- ~60 new backend tests across 3 test files
- 421 unresolved tags resolved in production validation
- Closes #124

## [0.55.0] - 2026-03-29

### Added
- **Feature 054: Multi-Source Entity Mention Detection** (Issue #73, Increment 1)
  - **Title-Based Entity Detection (US1)**: `entities scan --sources title` scans all video titles for entity name/alias matches; creates `entity_mentions` rows with `mention_source='title'`; applies existing exclusion patterns; 20K+ title mentions found across 15K+ videos in production scan (11s)
  - **Description-Based Entity Detection (US2)**: `entities scan --sources description` scans video descriptions; creates mentions with `mention_source='description'` and ~150 char context snippet stored in `mention_context` column; NULL descriptions safely skipped; 66K+ description mentions found across 21K+ videos (without boilerplate detection — US6 deferred)
  - **Source-Aware Scan CLI (US3)**: `--sources` flag accepts comma-separated values (`transcript`, `title`, `description`); defaults to `transcript` for backward compatibility; `tag` rejected with validation error; composes with `--entity-id`, `--video-id`, `--language`, `--dry-run`, `--full`; `--full` deletes only mentions of specified source types
  - **API `sources` Parameter (US3b)**: `POST /entities/{entity_id}/scan` and `POST /videos/{video_id}/scan-entities` accept optional `sources` query parameter; defaults to `["transcript"]`; invalid values return 422 with RFC 7807 error; frontend scan buttons pass `["transcript", "title", "description"]` for multi-source scanning
  - **Per-Video Combined Source Badges (US4)**: TITLE badge (amber `bg-amber-100`), DESC badge (slate `bg-slate-200`) alongside existing TRANSCRIPT (indigo), TAG (teal), MANUAL (green); badge order follows quality hierarchy: TITLE → TRANSCRIPT → TAG → DESC → MANUAL; description context snippet displayed as italic text with entity name highlighted via `<mark>`
  - **Source Filter Dropdown (US5)**: Filter dropdown on entity detail page with options: All sources, Title, Transcript, Tag, Description, Manual; persists in URL query parameter `?source=title`; composes with language filter; empty state shows "No videos found for this source type" with "Try All sources" link

### Changed
- Alembic migration 054: adds `mention_source` (VARCHAR(20), NOT NULL, default 'transcript') and `mention_context` (TEXT, nullable) columns to `entity_mentions`; adds partial unique indexes for title and description mentions; adds CHECK constraint for valid source values
- `MentionSource` enum added to `src/chronovista/models/enums.py`
- `EntityMentionScanService.scan_metadata()` new async method for title/description scanning
- `EntityMentionRepository.delete_by_scope()` extended with `mention_source` filter for source-scoped `--full` deletion
- `EntityMentionRepository.get_entity_video_list()` extended with `source_filter` parameter and source mapping for title/description
- Dry-run output includes `source` column for metadata scans; summary reports "videos scanned" instead of "segments scanned"

### Technical
- Backend version: 0.54.0 → 0.55.0
- Frontend version: 0.23.0 → 0.24.0
- Alembic migration 054
- ~60 new backend tests, ~33 new frontend tests
- US6 (description boilerplate detection) deferred to follow-up increment
- Closes #73 (Increment 1)

## [0.54.0] - 2026-03-28

### Added
- **Feature 053: Entity Detail — Tag-Based Video Associations** (Issue #85)
  - **Canonical Tag Video Association (US1)**: Entity detail page shows videos tagged with the entity's canonical tag alongside transcript mentions; entities created via classify now surface all tagged videos without requiring a transcript scan; the join path `canonical_tags → tag_aliases → video_tags` is queried at request time with no schema migration
  - **Alias-Matched Tag Video Association (US2)**: Videos tagged with terms matching entity aliases appear on the entity detail page; adding alias "AI" to entity "Artificial Intelligence" immediately surfaces all videos tagged "AI"; uses `TagNormalizationService.normalize()` for case-insensitive matching via exact equality on `tag_aliases.normalized_form`; ASR error aliases excluded from tag matching to prevent false positives
  - **Source Distinction (US3)**: Teal "TAG" badge (`bg-teal-100 text-teal-700`) distinguishes tag-sourced videos from transcript mentions (indigo) and manual links (green); tag-only videos link to `/videos/{id}` without timestamp params; mixed-source videos show both badges
  - **Combined Video Count (US4+US5)**: Entity detail header shows deduplicated count across all sources (transcript + canonical tag + alias tag); entity list page continues using stored counts for performance
  - **Three-source deduplication**: Videos appearing in multiple sources (transcript mention + canonical tag + alias match) appear once with merged `sources: ["transcript", "tag"]`; transcript-mention data preserved when present
  - **Sort order**: Transcript-mention videos appear before tag-only videos; within each group, sorted by mention count DESC then upload date DESC

### Fixed
- ASR error aliases ("Retreival", "Augmentid", "edith") excluded from tag matching to prevent false positives — e.g., "edith" as an ASR alias for Edith Clarke was matching 15 Edsger Dijkstra videos via tags

### Technical
- Backend version: 0.53.1 → 0.54.0
- Frontend version: 0.22.0 → 0.23.0
- 50 new tests (36 backend, 14 frontend)
- No database migration (FR-011) — all tag associations computed via query-time JOINs
- New repository methods: `_get_tag_associated_video_ids()`, `_get_alias_matched_tag_video_ids()`, `get_combined_video_count()`
- `sources` vocabulary extended with `"tag"` value (additive, backward compatible)
- Closes #85

## [0.53.1] - 2026-03-28

### Added
- **CI/CD Pipeline** (PR #111): GitHub Actions workflow with 4 jobs — backend unit tests, mypy --strict + ruff lint, frontend tests + TypeScript check, integration tests with PostgreSQL service container
- **HTTP Security Headers** (PR #113): Middleware adding X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy, and Content-Security-Policy to all responses
- **GIN Trigram Indexes** (PR #117): pg_trgm extension with GIN indexes on `transcript_segments.text` and `corrected_text` for 10-100x faster ILIKE search queries
- **Database statement_timeout** (PR #116): 60-second query timeout via PostgreSQL server_settings prevents runaway queries

### Changed
- **Search N+1 Elimination** (PR #114): Replaced per-result prev/next segment queries with LAG/LEAD window functions in a CTE — search endpoint reduced from 41 to 3 database queries for 20 results (93% reduction)
- **Route-Level Code Splitting** (PR #115): All 14 page components wrapped in React.lazy() for on-demand loading — initial bundle size reduced by 40-60%
- **COUNT Query Parallelization** (PR #116): Settings app-info (6 queries) and onboarding status (9 queries) now use asyncio.gather() instead of sequential awaits
- **Conditional OAUTHLIB_INSECURE_TRANSPORT** (PR #116): Only set for localhost redirect URIs, not unconditionally

### Fixed
- **Ruff Lint Cleanup** (PR #112): Fixed 2,504 lint violations across 175 files including 2 SQLAlchemy bugs (`not ColumnDB.field` → `~ColumnDB.field` — queries were returning wrong results)
- **CSP YouTube Fix** (PR #115): Added YouTube domains to Content-Security-Policy script-src and frame-src for IFrame API compatibility
- Selenium and webdriver-manager moved from optional to required dependencies
- Removed 4 unused type:ignore comments in oauth_service.py
- CLI test ANSI escape code handling for CI environments

### Technical
- Backend version: 0.53.0 → 0.53.1
- Alembic migration 052: GIN trigram indexes
- mypy --strict enabled in CI
- ruff lint check added to CI
- 35+ new tests across PRs #111-#117

## [0.53.0] - 2026-03-24

### Added
- **Feature 052: Targeted Entity & Video-Level Mention Scanning**
  - **Entity-Specific Scan (US1)**: "Scan for Mentions" button on entity detail page triggers `POST /api/v1/entities/{entity_id}/scan` scanning all transcript segments for that entity's canonical name and aliases; returns scan result metrics (segments scanned, mentions found/skipped, unique entities/videos, duration); validates entity exists (404) and is active (400 — only `active` status is scannable, not `merged` or `deprecated`); in-memory concurrency guard prevents duplicate scans (409); success message "Found N new mentions across M videos" with 3-second auto-dismiss; zero-result message "No new mentions found"; error message persists until retry; button disabled with `aria-busy="true"` and tooltip "A scan is already running" during scan
  - **Video-Specific Scan (US2)**: "Scan for Entity Mentions" button inside `EntityMentionsPanel` on video detail page triggers `POST /api/v1/videos/{video_id}/scan-entities` scanning that video's transcripts against all active entity patterns; button hidden when video has no transcripts; success message "Found N entities with M mentions"; singular labels when counts are 1; concurrency guard with key `scan:video:{video_id}`; video with no transcripts returns 200 with zero counts (not an error)
  - **CLI `--entity-id` Flag (US3)**: `entities scan --entity-id <uuid>` scans all transcripts for a single entity's patterns; UUID format validation with red Rich Panel on invalid input; entity existence and active status validation; `--entity-id` takes precedence over `--entity-type` (silently ignored) and `--new-entities-only` (ignored); combines with `--video-id` to scan one video for one entity; composes with `--language`, `--dry-run`, `--full` filters
  - **Scan API Schemas**: `ScanRequest` Pydantic model with `language_code`, `entity_type` (validated against `EntityType` enum), `dry_run`, `full_rescan`; `ScanResultResponse` envelope wrapping `ScanResultData` with 7 metric fields
  - **Service `entity_ids` Parameter**: `EntityMentionScanService.scan()` accepts optional `entity_ids: list[UUID]` to restrict pattern building to specific entities; applies as AND filter with `entity_type` at service level; precedence logic handled at CLI/API layer
  - **Structured Logging**: Scan start log includes `entity_ids`, `video_ids`, `dry_run`, `entity_type`, `full_rescan`, `new_entities_only` scope fields (FR-022)

### Fixed
- Frontend scan timeout: `scanEntity` and `scanVideoEntities` API functions now use 5-minute timeout (300,000ms) instead of default 10-second `API_TIMEOUT` — prevents false "Scan failed" errors on large corpora (1M+ segments take ~140 seconds)
- `NotFoundError` constructor calls in scan endpoints used incorrect `message=` keyword — changed to `resource_type=`/`identifier=` per actual class signature
- Existing test mocks missing `useScanEntity` and `useScanVideoEntities` stubs — added to 14 frontend test files to prevent hook-not-found errors
- Service test spy functions missing `entity_ids` parameter — added `entity_ids: Any = None` to 2 spy functions in `test_entity_mention_scan_service.py`

### Changed
- "Scan for Entity Mentions" button moved from floating position between Classification and Entity Mentions sections into the `EntityMentionsPanel` component at the bottom, separated by a border divider
- Docker `frontend-builder` stage bumped from `node:20-alpine` to `node:22-alpine` (Node 22 LTS) — eliminates `EBADENGINE` warning from orval requiring Node >=22.18.0; Node 20 EOL is April 2026

### Technical
- 2 new API endpoints (entity scan, video scan), 1 new CLI flag (`--entity-id`), 3 new Pydantic schemas
- 2 new frontend API client functions, 2 new TanStack Query mutation hooks (`useScanEntity`, `useScanVideoEntities`)
- `EntityMentionsPanel` gains `hasTranscript` prop and scan button with full WCAG accessibility
- 253 new tests: 139 backend (37 schema, 20 API integration, 14 CLI, 7 service, 61 existing-pass verification), 114 frontend (25 API client, 21 hooks, 36 EntityDetailPage, 32 VideoDetailPage/EntityMentionsPanel)
- 7,500+ total backend tests, 3,594 total frontend tests
- Frontend version: 0.21.0 → 0.22.0
- TypeScript strict mode (0 errors), mypy strict compliance (0 errors)
- No new dependencies, no database migrations
- WCAG 2.1 AA: `aria-busy`, `aria-live="polite"`, `role="status"`, `role="alert"`, `sr-only` spinner text, tooltip on disabled state

## [0.52.0] - 2026-03-23

### Added
- **Feature 051: Entity Creation Form (ADR-006 Increment E)**
  - **Tag-Backed Entity Creation (US1)**: "Create Entity" button on entities page opens modal form with ARIA `dialog` role and focus trap; name field with autocomplete searching canonical tags by prefix (debounced, 2-char minimum); autocomplete results show canonical form, video count, and alias count; selecting a tag pre-fills name and shows "Creating from tag" chip; entity type selector with all 8 entity-producing types (person, organization, place, event, work, technical_term, concept, other) with tooltips; optional description field; submit calls `POST /api/v1/entities/classify` using TagManagementService.classify(); on success modal closes and entity list refreshes
  - **Standalone Entity Creation (US2)**: When no matching tag exists, user proceeds with typed name as freeform entry; form indicates "Creating standalone entity (not linked to a tag)"; repeatable alias field (add/remove, max 20) with `aria-live="polite"` mode transition announcements; submit calls `POST /api/v1/entities` with auto-title-casing and normalization; on success modal closes and entity list refreshes
  - **Duplicate Detection (US3)**: Real-time debounced check via `GET /api/v1/entities/check-duplicate` with normalized name and entity type; warning block with `aria-live="assertive"` showing existing entity's name, type, and description; Link to existing entity detail page; submission blocked when duplicate exists; warning clears when name or type changes
  - **Entity Creation API**: `POST /api/v1/entities/classify` wraps TagManagementService.classify() with 404/409/400 error mapping; `GET /api/v1/entities/check-duplicate` with in-memory rate limiting (50 req/min); `POST /api/v1/entities` for standalone creation with alias deduplication
  - **EntityType Enum Expansion**: Added `concept` and `other` entity types across full stack (Pydantic enums, DB check constraints, frontend constants, entity type tabs)

### Fixed
- Tag normalization idempotency bug: `normalize('´#')` returned `'#'` but `normalize('#')` returned `None`; added second `lstrip('#')` pass after diacritic removal to ensure `normalize(normalize(x)) == normalize(x)` for all inputs
- `EntitiesPage.test.tsx` missing mock stubs for `useClassifyTag`, `useCreateEntity`, `useCheckDuplicate`, `useCreateManualAssociation`, `useDeleteManualAssociation` — caused 93 test failures when running full suite (CreateEntityModal hooks called outside QueryClientProvider)
- `EntitiesPage.test.tsx` entity type tab count assertion updated from 7 to 9 tabs (added Technical Term and Concept)

### Technical
- 3 new API endpoints (classify entity from tag, check duplicate, create standalone entity)
- 1 new frontend component (`CreateEntityModal`), 3 new TanStack Query hooks (`useClassifyTag`, `useCreateEntity`, `useCheckDuplicate`), 1 new constants module (`entityTypes.ts`)
- 158 new tests: 49 backend unit, 70 frontend component, 10 backend integration, 29 frontend hook tests
- 7,403 total backend tests, 3,519 total frontend tests
- Frontend version: 0.20.0 → 0.21.0
- TypeScript strict mode (0 errors), mypy strict compliance (0 errors)
- No new dependencies, no database migrations
- WCAG 2.1 AA: ARIA dialog, combobox, focus trap, keyboard navigation (Escape/Tab/Arrow), aria-live announcements

## [0.51.0] - 2026-03-22

### Added
- **Feature 050: Manual Video-Level Entity Mentions (ADR-006 Increment D)**
  - **Manual Entity-Video Association (US1)**: `EntityMentionsPanel` on video detail page with entity search autocomplete against existing `named_entities`; selecting an entity creates an `entity_mentions` row with `detection_method='manual'` and `segment_id=NULL`; duplicate prevention (409); already-linked entities shown as disabled with "Already linked" label; search driven by `useEntitySearch` hook with 300ms debounce and 2-char minimum
  - **Multi-Source Entity Video List (US2)**: Entity detail page shows videos from ALL sources (transcript, manual, user_correction) with source badges (`[TRANSCRIPT ×N]`, `[MANUAL]`); deduplication via `_SOURCE_CATEGORY_MAP` mapping detection methods to display categories; `has_manual` flag and `sources` array on `VideoEntitySummary` response; entity header stats reflect combined video count across all sources
  - **Remove Manual Association (US3)**: Unlink button with confirmation dialog on manually-linked entities; `DELETE /api/v1/videos/{video_id}/entities/{entity_id}/manual` returns 204 No Content; optimistic cache update with rollback on error; only manual associations can be removed (transcript-derived mentions cannot be deleted from UI)
  - **Entity Search API**: `GET /api/v1/entities/search?q=...&video_id=...` returns entity matches with `is_linked` and `link_sources` fields indicating existing associations for the given video
  - **Manual Association API**: `POST /api/v1/videos/{video_id}/entities/{entity_id}/manual` creates manual entity-video association; `DELETE /api/v1/videos/{video_id}/entities/{entity_id}/manual` removes it

### Fixed
- `apiFetch` calling `response.json()` on 204 No Content responses — added status check to return `undefined` for bodyless responses (204/205)
- `_TRANSCRIPT_METHODS` missing `"user_correction"` — entity mention counts excluded correction-derived mentions, showing 0 in entity detail view
- `_SOURCE_CATEGORY_MAP` mapping `user_correction` to its own category instead of `"transcript"` — frontend showed separate badge instead of combining with transcript count
- `union_all` in `visible_names` subquery causing JOIN fan-out when canonical name also existed as a `name_variant` alias — changed to `union` to deduplicate, fixing doubled mention counts
- Entity search autocomplete disabling all linked entities — changed to only disable manually-linked entities (`link_sources.includes("manual")`), allowing transcript-linked entities to receive manual associations
- `useDeleteManualAssociation` using `useEffect(isSuccess)` for cleanup — replaced with per-call `onSuccess` callback for reliable state reset

### Technical
- 3 new API endpoints (entity search, create manual association, delete manual association)
- 1 new frontend component (`EntityMentionsPanel`), 2 new hooks (`useEntityMentions`, `useDeleteManualAssociation`), 1 new API client module
- New Alembic migration 050 for `entity_mentions` schema updates (nullable `segment_id`, nullable `language_code` for manual mentions)
- 43 new frontend tests (apiFetch 204 handling, delete API client, optimistic update hook)
- 7,301+ total backend tests, 3,377+ total frontend tests
- Frontend version: 0.19.0 → 0.20.0
- TypeScript strict mode (0 errors), mypy strict compliance (0 errors)
- No new dependencies

## [0.50.0] - 2026-03-21

### Added
- **Feature 049: Settings & Preferences Page**
  - **Language Preferences UI (US1)**: Settings page at `/settings` with full language preference management; preferences grouped by type (Fluent, Learning, Curious, Exclude) with color-coded pills showing display name and code; add preference via searchable language combobox with preference type selector; remove individual preferences; reset all with confirmation `alertdialog`; learning goal input conditionally shown for "learning" type; empty state explaining each preference type's effect on transcript downloading; `DuplicateLanguageError` validation (FR-009); `aria-live` region for preference change announcements; `useLanguagePreferences` hook with PUT replace-all semantics and priority renumbering
  - **Preference-Aware Transcript Download (US2)**: Frontend transcript download now respects configured language preferences; backend `download_transcript()` consults `PreferenceAwareTranscriptFilter` to determine which languages to download (fluent → learning → curious, skipping excluded); `?language` query parameter continues to work as override; error message lists attempted languages when no transcripts available; `model_validate()` conversion from ORM to Pydantic domain models
  - **Cache Status & Management (US3)**: "Cache" section on Settings page showing cached image count and total disk space; "Clear Cache" button with confirmation `alertdialog`; Escape key dismisses dialog; loading skeleton, error state with retry, empty cache state ("No cached images"); `useCacheStatus` hook with purge mutation and query invalidation
  - **Application Info (US4)**: "About" section with backend version, frontend version, database statistics (videos, channels, playlists, transcripts, corrections, canonical tags) in `dl/dt/dd` markup; last sync timestamps for 5 data types with "Never synced" fallback; `useAppInfo` hook with 30s staleTime
  - **Settings API Endpoints**: `GET /api/v1/settings/supported-languages` (all BCP-47 codes with display names, no auth required); `GET /api/v1/settings/cache-status` (image count, disk size); `DELETE /api/v1/settings/cache` (purge all cached images); `GET /api/v1/settings/app-info` (version, DB stats, sync timestamps)
  - **Sidebar Navigation**: Settings entry added below separator alongside Setup; `NavSeparator` component with `kind: "separator"` entry type; content navigation (Videos, Transcripts, Channels, Playlists, Entities, Search) above separator, configuration items (Setup, Settings) below

### Changed
- Sidebar restructured: Setup moved below separator to group with Settings (content above, config below)
- Transcript language display on video cards changed from plain text to indigo pills (`bg-indigo-50 text-indigo-700`) with up to 5 visible and `+N` overflow; "N transcripts" count text removed

### Fixed
- `download_transcript()` type mismatch: SQLAlchemy ORM models passed where Pydantic domain models expected by `PreferenceAwareTranscriptFilter` — added `model_validate()` conversion
- Stale `# type: ignore[return-value]` on `ProblemJSONResponse` in settings router

### Technical
- 4 new backend endpoints, 3 new frontend hooks, 4 new frontend components, 1 new page
- 150 new tests (38 backend + 112 frontend across 7 test files)
- 3,277 total frontend tests, 6,000+ total backend tests
- Frontend version: 0.18.0 → 0.19.0
- TypeScript strict mode (0 errors), mypy strict compliance (0 errors)
- No new dependencies, no database migrations
- GitHub issue #102 created for sync timestamp persistence

## [0.49.0] - 2026-03-20

### Added
- **Feature 048: Video Embed with Transcript Download and Interactive Playback Sync**
  - **Transcript Download (US1)**: `POST /api/v1/videos/{video_id}/transcript/download` endpoint with 11-char video_id regex validation, in-flight download guard per video_id (429), call to TranscriptService, returns transcript metadata; `useTranscriptDownload` TanStack Query mutation hook with 30s AbortController timeout and 3-key cache invalidation on success; "Download Transcript" button on video detail page (visible when no transcript exists, disabled with tooltip when unauthenticated, loading/error/retry states per FR-004)
  - **Embedded YouTube Player (US2)**: `useYouTubePlayer` hook with dynamic IFrame API script injection, 10s script load timeout, rAF-based 250ms getCurrentTime() polling, binary search active segment matching, `youtube-nocookie.com` privacy-enhanced mode; `VideoEmbed` component with pre-render availability check, runtime error fallback to static thumbnail, watch history disclosure note; two-column grid layout on >=1024px (stacked below) with sticky player
  - **Click-to-Seek and Active Segment Highlighting (US3)**: Click transcript segment to seek video and auto-play; active segment highlighting with `border-l-4 border-blue-500 bg-blue-50` and 150ms transition; 4-tier highlight precedence (deep-link yellow > correction amber > active blue > default); auto-scroll with "Follow playback" toggle (default ON); 1000ms debounced aria-live announcements; keyboard-accessible segments (Enter/Space to seek)
  - YouTube IFrame API TypeScript type declarations (`youtube.d.ts`)

### Fixed
- Edit/revert/history buttons on transcript segments triggering unintended video seek — added `e.stopPropagation()` to prevent click bubbling to row-level seekTo handler
- Deep link test asserting non-highlighted segments should not have `tabindex` — updated to expect `tabindex="0"` (added for keyboard-accessible click-to-seek)

### Technical
- 1 new backend endpoint, 3 new frontend hooks, 2 new frontend components, 1 new type declaration file
- 303 new tests (86 backend: 58 unit + 28 integration; 217 frontend across 6 test files)
- 3,156 total frontend tests, 6,000+ total backend tests
- Frontend version: 0.17.0 → 0.18.0
- TypeScript strict mode (0 errors), mypy strict compliance (0 errors)
- No new dependencies, no database migrations
- `waitForContainer` rAF polling to handle delayed container ref attachment in lifted hook pattern

## [0.48.0] - 2026-03-19

### Added
- **Feature 047: Docker Containerization & Data Onboarding UI** (GitHub #97, #98)
  - **Containerized Stack (US1)**: Single `docker compose up` starts PostgreSQL 15 + FastAPI backend serving both API (`/api/v1/*`) and React static build (`/*`) on port 8765; multi-stage Dockerfile (Poetry export → pip install → slim runtime, ~505MB); Alembic migrations auto-run on startup via entrypoint script with `pg_isready` health check; OAuth token persists via `./data/` bind mount; NLP dependencies excluded by default (`--build-arg INCLUDE_NLP=true` to include)
  - **Data Onboarding Page (US2)**: New `/onboarding` route with step-based pipeline wizard; `GET /api/v1/onboarding/status` returns pipeline state (4 steps: Seed Reference Data → Load Data Export → Enrich Metadata → Normalize Tags), record counts, auth status, and export detection; `POST /api/v1/tasks` triggers background operations with in-memory TaskManager (mutual exclusion per operation type); `GET /api/v1/tasks/{task_id}` for polling; step cards show status, metrics, progress bar, and error/retry UI
  - **Returning User Detection (US3)**: `new_data_available` compares takeout directory mtime against most recent video `created_at`; completed steps show green checkmarks with result metrics; pipeline state derived from DB counts (survives container restart)
  - **Multi-Directory Takeout Processing**: Load Data processes all `YouTube and YouTube Music*` directories (dated + undated) in takeout path, capturing full watch history across Google Takeout behavior changes; includes `TakeoutRecoveryService` for deleted/private video metadata recovery
  - **Maximum Enrichment Pipeline**: Enrich Metadata runs 4 sub-steps: `enrich_videos(priority="all", include_deleted=True)`, `enrich_playlists()`, sync liked videos, `enrich_channels()`; non-fatal error handling per sub-step
  - **Migration guide**: `docs/guides/migrating-to-docker.md` for users transitioning from native setup
  - **`enriched_videos` count**: Separate metric tracking videos enriched via YouTube API (`WHERE view_count IS NOT NULL`), distinct from total video count

### Changed
- `OperationType` enum extended with `SEED_REFERENCE`, `LOAD_DATA`, `ENRICH_METADATA`, `NORMALIZE_TAGS`
- `PipelineStepStatus` enum added with `NOT_STARTED`, `AVAILABLE`, `RUNNING`, `COMPLETED`, `BLOCKED`
- `TaskStatus` enum added with `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`
- `OnboardingCounts` schema includes `enriched_videos` field
- Removed "Sync Transcripts" from pipeline (YouTube IP-blocks bulk transcript download; transcripts fetched per-video from detail page)

### Technical
- New files: `onboarding_service.py`, `task_manager.py`, `onboarding.py` (router + schemas), `tasks.py` (router + schemas), `entrypoint.sh`, `Dockerfile`, `docker-compose.yml`
- SPA routing: FastAPI serves `index.html` for all non-API, non-static routes
- Frontend: TanStack Query polling with 2-second `refetchInterval` during active tasks
- Docker image ~505MB without NLP dependencies
- mypy strict compliance (0 errors across src/ and tests/)

## [0.47.0] - 2026-03-18

### Added
- **Feature 046: Correction Intelligence Frontend**
  - **Batch History Page (US1)**: New `/corrections/batch/history` route with paginated list of past batch operations showing pattern, replacement, correction count, actor, and timestamp; "Revert" button with confirmation dialog calling `DELETE /api/v1/corrections/batch/{batch_id}`; pagination with offset/limit and `has_more` flag; TanStack Query cache invalidation on successful revert; user-friendly error messages for 404 (batch not found) and 409 (already reverted); empty state when no batches exist; `useBatchHistory` hook with infinite scroll (GitHub #92)
  - **Cross-Segment Discovery UI (US2)**: `GET /api/v1/corrections/cross-segment/candidates` endpoint wrapping existing `CrossSegmentDiscovery.discover()` service; "Suggested Cross-Segment Candidates" collapsible panel on `/corrections/batch` page with ranked candidate cards showing both segment texts, proposed correction, source pattern, confidence score, and partial-correction badge; clicking a candidate pre-fills the find-replace form and auto-collapses the panel; loading skeleton, error state, empty state; `useCrossSegmentCandidates` hook (GitHub #91)
  - **Word-Level Diff Analysis Dashboard (US3)**: `GET /api/v1/corrections/diff-analysis` endpoint wrapping existing `DiffAnalysisService`; ASR Error Patterns page at `/corrections/diff-analysis` with sortable table (frequency column), client-side error token filter, server-side entity name filter (debounced 300ms), "Show completed" toggle; entity column linked to entity detail page; "Find & Replace" action navigates to batch corrections page with `\b` word-boundary regex pattern pre-filled and regex mode enabled; completed rows show disabled "Completed" badge; `useDiffAnalysis` hook (GitHub #93)
  - **Phonetic ASR Variant Suggestions (US4)**: `GET /api/v1/entities/{entity_id}/phonetic-matches` endpoint wrapping existing `PhoneticMatcher` service; "Suspected ASR Variants" lazy-loaded collapsible section on entity detail page; results table showing original text, proposed correction, confidence score, evidence type, video title, and segment link; "Register as Alias" button (calls existing alias creation API) and "Find & Replace" button (navigates to batch corrections with regex pattern pre-filled); confidence threshold slider (default 0.5); `usePhoneticMatches` hook (GitHub #94)
  - **Sidebar Navigation Restructure**: Collapsible "Transcripts" nav group in sidebar containing Search, Find & Replace, Batch History, ASR Error Patterns, and Language Preferences; `NavGroup` component with expand/collapse animation and `aria-expanded` accessibility; sidebar icons for new routes (`ChartBarIcon`, `ClockIcon`, `TranscriptsIcon`)

### Fixed
- **Entity Mention Scan False Positives**: `_load_entity_patterns()` now excludes `asr_error` aliases from scan patterns — previously included ASR error alias text (e.g., "Lovelach") in regex patterns, creating 917 false `rule_match` mentions across 24 entities
- **Entity Video List Count Inconsistency**: `get_entity_video_list()` now applies visible-names filter (canonical name + non-ASR-error aliases) so video count and mention count are consistent in the entity detail page header — previously showed impossible stats like "2 mentions, 3 videos"
- **Cross-Segment Stopword False Positives**: Added stopword filtering to `CrossSegmentDiscovery` — common English function word splits like "be out" (from "Alan Turing") no longer generate spurious cross-segment candidates
- **ASR Alias Quality Gates**: `is_valid_asr_alias()` gate in `asr_alias_registry.py` rejects aliases shorter than 4 characters or consisting entirely of common English function words; applied to both full-string and sub-token alias registration; deleted "be out" alias and 51 associated false entity mentions for Alan Turing
- **DiffAnalysis Filter Alignment**: Fixed vertical misalignment between "Filter by error token" and "Filter by entity name" inputs on ASR Error Patterns page

### Technical
- 3 new API endpoints: cross-segment candidates, diff analysis, phonetic matches
- 6 new React pages/components: `BatchHistoryPage`, `DiffAnalysisPage`, `CrossSegmentPanel`, `NavGroup`, phonetic matches section on `EntityDetailPage`
- 5 new TanStack Query hooks: `useBatchHistory`, `useCrossSegmentCandidates`, `useDiffAnalysis`, `usePhoneticMatches`, `useBatchApply` (enhanced)
- 8 new backend tests for ASR alias exclusion and entity video list filtering
- 7 new tests for cross-segment stopword filtering
- 15 new tests for ASR alias quality gates
- Frontend version: 0.15.0 → 0.16.0
- mypy strict compliance (0 errors)
- TypeScript strict mode (0 errors)
- No new dependencies, no new database migrations

## [0.46.0] - 2026-03-15

### Added
- **Feature 045: Correction Intelligence Pipeline**
  - **Batch Correction Provenance (US1)**: Nullable `batch_id` (UUIDv7) column on `transcript_corrections` table with index; `BatchCorrectionService` assigns a single batch ID per find-replace invocation; `batch-revert` CLI subcommand reverts all corrections sharing a batch ID with effective text recalculation and entity mention counter updates; `GET /api/v1/corrections/batches` lists all batch metadata; `DELETE /api/v1/corrections/batch/{batch_id}` reverts a batch via API; corrections export (CSV/JSON) includes `batch_id` column (GitHub #81)
  - **Historical Batch Backfill (US2)**: `scripts/utilities/backfill_batch_ids.py` retroactively assigns `batch_id` values to existing corrections using sliding-window heuristic (same actor, original/corrected text, timestamps within configurable window); supports `--dry-run` and `--window` flags; idempotent — re-running makes no changes; Rich progress bar and summary table output (GitHub #81)
  - **Word-Level Diff Analysis (US3)**: `word_level_diff()` function compares original and corrected text token-by-token via `difflib.SequenceMatcher`; `corrections analyze-diffs` CLI command reports error tokens, canonical forms, frequency, and associated entities across all corrections; minimal-token ASR alias registration alongside full-string aliases when corrections match entities (GitHub #80)
  - **ASR Error Boundary Detection (US4)**: `PhoneticMatcher` service using Double Metaphone and Soundex algorithms to identify single-word corruptions, truncations, and multi-word corruptions with spaces; confidence scoring based on phonetic distance with configurable threshold; corroborating evidence requirements to distinguish ASR errors from legitimate similar-sounding names; `corrections detect-boundaries` CLI command (GitHub #77)
  - **Cross-Segment Candidate Discovery (US5)**: `CrossSegmentDiscovery` service mines recurring correction patterns to find ASR errors split across adjacent transcript segments; generates word-boundary split hypotheses and searches for prefix-at-end/suffix-at-start pairs; confidence-ranked output; `corrections suggest-cross-segment` CLI command with `--min-corrections` threshold (GitHub #78)
  - **Fuzzy Utils Refactor (FR-025)**: Replaced hand-rolled fuzzy matching in `fuzzy.py` with `python-Levenshtein` for performance; existing consumers (canonical tag autocomplete) unaffected

### Changed
- `corrections export` CSV/JSON output now includes `batch_id` column

### Technical
- New Alembic migration: `045_add_batch_id_to_corrections`
- New files: `phonetic_matcher.py`, `cross_segment_discovery.py`, `word_level_diff.py`, `backfill_batch_ids.py`, `batch_corrections_router.py`, `batch_correction_schemas.py`
- New dependencies: `fuzzywuzzy`, `python-Levenshtein`, `jellyfish`, `metaphone`
- 200+ new tests across unit and integration suites
- GitHub issue #91 created for wiring cross-segment discovery into the frontend

## [0.45.0] - 2026-03-14

### Added
- **Feature 044: Data Accuracy & Search Reliability**
  - `entities scan --audit` flag — reports user-correction mentions with unregistered text forms in a Rich table with registration suggestions
  - `_escape_like_pattern()` shared helper for ILIKE wildcard escaping in `transcript_segment_repository.py`
  - NULL byte (`\x00`) rejection in search endpoints with 400 Bad Request response
  - 79 new tests across unit and integration suites

### Fixed
- Special character search (GitHub #84): `_`, `%`, `\` in search queries now match literally instead of acting as SQL ILIKE wildcards
- Phrase matching (GitHub #84): multi-word queries like `[ __ ]` treated as contiguous phrases, not split into independent terms
- Batch find-replace literal mode: same ILIKE escaping applied via `find_by_text_pattern()`
- Entity mention count accuracy (GitHub #89): `mention_count` and `video_count` now exclude mentions matching ASR-error aliases, aligning with visible alias occurrence counts
- `has_mentions` filter now correctly excludes entities with only ASR-error-matched mentions

### Technical
- No new dependencies, no schema changes, no migrations
- Files modified: `search.py`, `transcript_segment_repository.py`, `entity_mention_repository.py`, `entity_mention_scan_service.py`, `entity_commands.py`
- `update_entity_counters()` rewritten with `union_all` JOIN against visible names (canonical + non-ASR-error aliases)

## [0.44.0] - 2026-03-13

### Added
- **Feature 043: Entity-Aware Corrections (ADR-006 Increment C)**
  - Entity autocomplete on batch corrections page (`/corrections/batch`): debounced search against entity names and aliases via `GET /api/v1/entities?search=...&search_aliases=true&exclude_alias_types=asr_error`
  - Selected entity pill/badge with canonical name, entity type badge, dismiss button, and external link to entity detail page (opens in new tab)
  - Mismatch warning (amber, non-blocking) when replacement text does not match the selected entity's canonical name or any registered alias — warns that future scans may not match the text form, suggests adding an alias via the entity detail page
  - Alias-aware mismatch check: `useEntityDetail` hook fetches entity detail (including aliases, `asr_error` filtered by backend) so registered aliases like "RAG" for "Retrieval Augmented Generation" correctly suppress the warning
  - Entity summary row in ApplyControls showing linked entity before apply, with compact mismatch indicator
  - Alias display on entity detail page: genuine aliases (not `asr_error`) shown in a dedicated section with color-coded type badges (name_variant, abbreviation, nickname, translated_name, former_name)
  - Alias creation form on entity detail page: text input + alias type dropdown + "Add" button with TanStack Query cache invalidation and 3-second auto-clearing success message
  - `POST /api/v1/entities/{entity_id}/aliases` endpoint: validates entity exists, normalizes alias name, rejects duplicates (409), creates alias with `EntityAliasRepository`; `CreateEntityAliasRequest` schema with `alias_name` (1-500 chars) and `alias_type` (Literal excluding `asr_error`)
  - `fetchEntityDetail()` and `createEntityAlias()` API client functions
  - `useEntityDetail` TanStack Query hook with 5-minute stale time for alias-aware mismatch checking
  - `EntityDetail` and `CreateEntityAliasRequest`/`CreateEntityAliasResponse` TypeScript interfaces
  - GitHub issue #87: `entities scan --audit` flag for detecting drift between `user_correction` mentions and registered aliases

### Fixed
- Transcript segment edit form transparency bug: virtual list items with `position: absolute` caused neighboring rows to paint on top of the edit form; fixed with `zIndex: 10` on active segment row
- False positive mismatch warning for registered aliases (e.g., "RAG" incorrectly triggering warning despite being a registered abbreviation alias)
- `DuplicateTableError` for `ix_entity_mentions_correction_id`: removed duplicate `Index()` from `__table_args__` (column `index=True` already creates it)
- 3 mypy errors in `test_batch_correction_service.py`: replaced lambda `append() or value` tricks with proper async helpers; removed unused `type: ignore` comment
- 6 test failures after Feature 043 model changes: updated member count, expected keys, and mock attributes for `EntityMention` and entity detail response schema

### Technical
- 29 new backend tests for alias creation endpoint, 33 new frontend tests for AddAliasForm component
- Frontend version: 0.14.0 → 0.15.0
- 2,524 frontend tests passing (0 failures)
- TypeScript strict mode (0 errors)
- mypy strict compliance (0 errors)
- No new dependencies, no new database migrations

## [0.43.1] - 2026-03-12

### Fixed
- **Feature 042: Frontend Polish & Video Detail UX**
  - Channel search now eagerly loads all pages before filtering — previously only searched the first 25 channels, causing "No channels match" on fast typing
  - "Searching all channels..." banner with `aria-live="polite"` while pages load during search
  - Transcript virtualization threshold lowered from 500 to 50 segments — fixes scroll reset at ~25 minute mark when switching from standard to virtualized list mid-scroll
  - Transcript segment search now eagerly loads all pages — previously showed "0 of 0" because search only ran against loaded segments
  - Scroll-to-match moved from TranscriptPanel to TranscriptSegments using `containerRef.scrollTop` calculation — fixes scroll failing silently for off-screen virtualized segments where DOM refs are null
  - Added `prevActiveSegmentIndexRef` guard to prevent scroll yanking back to active match during eager-fetch page loads
  - Suppressed `PaginationStatus` during active channel search to avoid confusing "Showing 25 of 800" while filtering

### Technical
- Eager-fetch pattern: `useEffect` calling `fetchNextPage()` when search is active and `hasNextPage && !isFetchingNextPage` — TanStack Query cascades naturally until all pages load
- Applied to both `ChannelsPage` and `TranscriptSegments` for consistent search-over-paginated-data behavior
- Frontend version: 0.13.0 → 0.14.0
- 2,491 frontend tests passing (0 failures)
- TypeScript strict mode (0 errors)
- No new dependencies, no backend changes

## [0.43.0] - 2026-03-11

### Added
- **Feature 041: Batch Correction UI (ADR-005 Increment 7)**
  - Full-featured web UI for batch find-and-replace transcript corrections at `/corrections/batch`
  - Search & preview: pattern/replacement input with regex, case-insensitive, and cross-segment toggles; language, channel, and video ID filters; up to 100 match cards with before/after highlighting
  - Match cards: video title deep link to exact segment, channel name, timestamp, context segments (always visible), amber boundary connector for cross-segment pairs, "previously corrected" badge
  - Selection: all matches selected by default, individual checkboxes, select all/deselect all, pair-based selection (toggling a cross-segment match auto-toggles its partner)
  - Apply workflow: inline confirmation strip (not modal) with correction type dropdown, optional note, auto-rebuild toggle (default on); controls locked during apply with spinner
  - Result summary: applied/skipped/failed counts with color coding, deep links to failed segments, "Retry N failed" button, affected video count
  - 5 React components: `PatternInput`, `MatchList`, `MatchCard`, `ApplyControls`, `ResultSummary`
  - 3 TanStack Query mutation hooks: `useBatchPreview`, `useBatchApply`, `useBatchRebuild`
  - State machine via `useReducer`: idle → previewing → applying → complete
  - Focus management: first match card focused after preview, result summary focused after apply
  - WCAG 2.1 AA: `role="switch"` toggles, `aria-live` selection announcements, strikethrough+bold diff (not color-only), 44×44px touch targets
  - `BatchCorrectionsIcon` sidebar navigation icon
  - 3 REST API endpoints: `POST /api/v1/corrections/batch/{preview,apply,rebuild-text}` with Pydantic V2 request/response schemas
  - `ACTOR_USER_BATCH` ("user:batch") actor constant for web UI batch corrections audit trail (distinct from CLI's "cli:batch")
- **Correction Type Taxonomy Redesign (Migration 039)**
  - Replaced `asr_error` enum value with domain-specific types: `proper_noun`, `word_boundary`, `other`
  - Full enum: `spelling`, `proper_noun`, `context_correction`, `word_boundary`, `formatting`, `profanity_fix`, `other`, `revert`
  - Alembic migration 039 uses column-swap strategy (safe for PostgreSQL enum limitations)
  - Migration maps existing `asr_error` rows to `other` (safe neutral default for all users)
  - Post-migration reclassification script: `scripts/utilities/reclassify_asr_corrections.py` with `--audit` (preview), `--apply` (auto-classify), and `--batch-id` (manual batch review) modes; uses capitalization heuristic to detect proper noun corrections
  - Updated frontend `CORRECTION_TYPE_DESCRIPTIONS` and `SegmentEditForm` dropdown

### Changed
- `BatchCorrectionService.apply_to_segments()` accepts `corrected_by_user_id` parameter instead of hardcoding actor (enables web vs CLI actor distinction)
- `find_and_replace()` CLI path continues to use `ACTOR_CLI_BATCH` constant

### Fixed
- Web frontend batch corrections incorrectly attributed to "cli:batch" — now correctly uses "user:batch"
- `correction_note` field added to `BatchApplyRequest` schema for user-provided correction notes

### Technical
- 5 new frontend components, 3 hooks, 1 types file, 1 page component
- 7 Pydantic V2 API schemas for batch correction endpoints
- Frontend version: 0.12.0 → 0.13.0
- mypy strict compliance (0 errors)
- TypeScript strict mode (0 errors)
- No new dependencies
- Alembic migration 039 for CorrectionType enum redesign

## [0.42.0] - 2026-03-10

### Added
- **Feature 040: Correction Pattern Matching Robustness (#76, #71)**
  - `--cross-segment` flag on `corrections find-replace` — matches patterns spanning two adjacent transcript segments (e.g., ASR splitting "Vector Database" across segment boundaries as "vector data" + "Bound")
  - Cross-segment dry-run preview with box-drawing pair markers (`╶─┐`/`╶─┘`) and pair count in summary
  - Cross-segment correction application: replacement placed in segment A, consumed fragment removed from segment B, leading whitespace normalized on segment B
  - Cross-segment partner cascade revert: reverting one segment of a cross-segment pair automatically reverts its partner via `[cross-segment:partner=N]` audit marker
  - Single-segment precedence: patterns matching entirely within one segment are corrected first, excluding those segments from cross-segment pairing
  - Conflict detection: overlapping cross-segment pairs resolved by lower sequence number, later pair skipped with warning
  - Python-to-PostgreSQL regex translation: `\b`→`\y`, `\B`→`\Y` state machine in `translate_python_regex_to_posix()` so users write Python regex syntax and it works consistently in both DB queries and Python-side replacement
  - Unscoped `--cross-segment` warning when no `--video-id`/`--language`/`--channel` filter is provided and segment count exceeds 5,000
  - Empty segment warning after cross-segment corrections that may leave segment B with empty text
  - `--cross-segment` composes with `--regex`, `--case-insensitive`, `--language`, `--video-id`, `--channel` filters
  - `find_segments_in_scope()` repository method for fetching segments with scope filters
  - `SegmentPair` and `CrossSegmentMatch` Pydantic V2 models
  - User guide documentation: `docs/user-guide/corrections.md` covering all correction workflows

### Fixed
- ASR alias hook `UniqueViolationError` crashing batch corrections — duplicate check now uses `alias_name_normalized` (matching the unique constraint) instead of `alias_name`, and INSERT wrapped in savepoint to prevent session poisoning
- `batch_revert` return type annotation updated for 5-element tuples (added `bool` partner cascade flag)

### Changed
- **Refactored** ASR alias registration into shared `asr_alias_registry.py` module — `register_asr_alias()` and `resolve_entity_id_from_text()` replace duplicated logic in `TranscriptCorrectionService` and `BatchCorrectionService` (DRY)

### Technical
- 27 new tests for `asr_alias_registry` shared utility (8 resolve + 19 register)
- Integration tests for cross-segment matching, revert, partner cascade, conflict detection
- CLI unit tests for dry-run display formatting (pair markers, summary counts)
- mypy strict compliance (0 errors)
- No new dependencies, no database migrations

## [0.41.1] - 2026-03-08

### Added
- `entities add-alias` CLI command — add one or more aliases to an existing named entity without recreating it (Feature 039)

## [0.41.0] - 2026-03-08

### Added

#### Feature 038: Entity Mention Detection (ADR-006 Increment B)

Scans transcript segments for mentions of known entities using PostgreSQL word-boundary regex matching. Creates an `entity_mentions` junction table linking entities to the specific segments and videos where they appear. Includes an ASR alias auto-registration hook on `find-replace` that captures actual misspelling forms from regex patterns for expanded mention coverage.

**3 New CLI Commands (`chronovista entities`):**

| Command | Description |
|---------|-------------|
| `entities scan` | Scan transcript segments for entity name/alias mentions with dry-run, batch processing, and progress feedback |
| `entities stats` | Display aggregate entity mention statistics with type breakdown and top entities |
| `entities list` (enhanced) | New `--has-mentions`, `--no-mentions` filters and `--sort mentions` option with "Mentions" column |

**Entity Mention Scanning (`entities scan`):**
- Loads all active entities + aliases, builds escaped regex patterns with `\b` word boundaries
- Scans transcript segments in configurable batches (100–5000, default 500)
- Uses effective text (corrected_text if has_correction=True, otherwise text)
- `--dry-run` previews matches in a Rich table (video_id, segment_id, start_time, entity_name, matched_text, context)
- `--full` deletes existing `rule_match` mentions before rescanning (respects filter scope)
- `--new-entities-only` scans only entities with zero existing mentions
- `--entity-type`, `--video-id` (repeatable), `--language` filters
- ON CONFLICT (entity_id, segment_id, mention_text) DO NOTHING for deduplication
- Updates `named_entities.mention_count` and `video_count` via aggregate queries after scan
- Progress bar with spinner in live mode; summary panel with segments scanned, mentions found, unique entities, unique videos, duration

**Entity Stats (`entities stats`):**
- Overview panel: total mentions, unique entities with mentions, unique videos, coverage %
- Type breakdown table: mentions per entity type
- Top entities table: top N entities by video count (default: 10)
- `--entity-type` and `--top` filters

**ASR Alias Auto-Registration Hook (in `corrections find-replace`):**
- When a `find-replace` correction matches an entity name, the original misspelling form is auto-registered as an `asr_error` alias
- Regex mode extracts each distinct matched form via `re.findall()` and registers separately with per-form occurrence counts
- Captures effective text BEFORE `apply_correction()` mutates the ORM object (prevents timing bug where corrected text no longer matches the pattern)
- Enables the closed-loop pipeline: corrections → rebuild-text → entity scan → expanded mention coverage

**New Source Files (5):**

| File | Description |
|------|-------------|
| `models/entity_mention.py` | `EntityMentionBase`, `EntityMentionCreate`, `EntityMention` Pydantic V2 models |
| `repositories/entity_mention_repository.py` | Repository with bulk insert (ON CONFLICT DO NOTHING), scoped delete, counter updates, video/entity summary queries |
| `services/entity_mention_scan_service.py` | Scanning orchestration with batch processing, pattern construction, incremental/full rescan modes |
| `api/schemas/entity_mentions.py` | API response schemas: `VideoEntitySummary`, `MentionPreview`, `EntityVideoResult`, `EntityVideoResponse` |
| `db/migrations/versions/038_add_entity_mentions_table.py` | Alembic migration: `entity_mentions` table with UUIDv7 PK, FKs, unique + CHECK constraints, 5 indexes |

**New Enum:**

| Enum | Values | Purpose |
|------|--------|---------|
| `DetectionMethod` | `rule_match`, `spacy_ner`, `llm_extraction`, `manual` | Discriminator for how a mention was detected (extensible for future NLP/LLM methods) |

### Known Limitations

#### Bulk Correction Edge Cases

When using `chronovista corrections find-replace`, be aware of the following limitations:

- **Cross-segment matches**: If a misspelling spans two adjacent transcript segments (e.g., a misspelled "intergalactic" split across the boundary — "inter" ending segment #152 and "galactic" beginning segment #153), `find-replace` will not match it because each segment is searched independently. You must correct such cases manually via the inline web UI on each segment, or wait for cross-segment pattern matching support (GitHub issue #71).
- **Regex greediness**: Broad regex patterns (e.g., `Johnsm\w*`) may match unintended text in other contexts. Always use `--dry-run` first to review all matches before applying.
- **Partial word matches in substring mode**: Without `--regex`, the default substring mode uses SQL `LIKE '%pattern%'`, which can match inside larger words. For example, `--pattern "art"` would match "art", "start", "party", etc. Use `--regex` with word boundaries (`\bart\b`) for precise matching.
- **Order of operations matters**: After running `find-replace`, always run `rebuild-text` before `entities scan` to ensure the full transcript text reflects corrections. The scan reads segment-level effective text (not `transcript_text`), but `rebuild-text` keeps the full-text search index and API responses in sync.
- **Idempotency after revert**: If you `batch-revert` a correction and then re-run the same `find-replace`, it will re-apply. This is by design (idempotency applies to consecutive runs, not revert-then-reapply cycles).

### Technical
- 200 new tests (81 model + 54 repository + 46 service + 19 integration)
- mypy strict compliance (0 errors)
- No new dependencies (uses existing SQLAlchemy, Pydantic V2, uuid_utils)
- New Alembic migration for `entity_mentions` table (fully reversible)
- Frontend version: 0.11.0 → 0.12.0

## [0.40.0] - 2026-03-06

### Added

#### Feature 037: Entity Classify Improvements (#69)

Standalone named entity management CLI and improvements to the `classify` command. Adds 3 new `chronovista entities` commands for creating, listing, and backfilling entity descriptions independently of canonical tags. Enhances `classify` with `--description` flag and auto-title-case for entity-producing types. CLI only — no frontend changes, no new API endpoints, no database migrations.

**3 New CLI Commands (`chronovista entities`):**

| Command | Description |
|---------|-------------|
| `entities create <name> --type <type>` | Create a standalone named entity with aliases, description, auto-title-case, and duplicate detection |
| `entities list` | Browse named entities in a Rich table with type, search, and limit filters |
| `entities backfill-descriptions` | Copy classify `--reason` text into entity descriptions for entities with NULL descriptions |

**Entity Create (Issue #69):**
- Takes a canonical name and `--type` (person, organization, place, event, work, technical_term)
- Normalizes the name via `TagNormalizationService.normalize()` for duplicate detection
- Auto-title-cases the canonical name for entity-producing types
- `--description` option for a human-readable entity description
- `--alias` option (repeatable) to add additional name variants as `entity_aliases` rows
- Creates canonical name as an alias (same pattern as `classify`)
- Validates against `_ENTITY_PRODUCING_TYPES` — rejects topic/descriptor (tag-only types)
- Duplicate detection: same normalized name + entity type → error

**Entity List:**
- Rich table with columns: ID (truncated), Name, Type, Description (truncated), Aliases count, Created date
- `--type` filter restricts to a specific entity type
- `--search` / `-q` case-insensitive canonical name search
- `--limit` / `-l` caps results (default: 50)
- Footer shows "Showing N of M total entities"

**Backfill Descriptions:**
- Queries `tag_operation_logs` for classify operations (operation_type='create') with a reason
- Joins against `named_entities` where description IS NULL
- `--dry-run` shows a preview table (Entity ID, Name, Reason) without writing
- Normal mode updates entities and commits

**Classify Improvements (Issues #60, #62):**
- `--description` flag populates `named_entities.description` directly during classification (falls back to `--reason` when `--description` is not provided)
- Auto-title-case: `canonical_form` is automatically title-cased for entity-producing types (person, organization, place, event, work, technical_term); `--no-auto-case` flag opts out
- Auto-title-case prevents future lowercase person entity names caused by YouTube creators never capitalizing a tag

**New Source File (1):**

| File | Description |
|------|-------------|
| `cli/entity_commands.py` | 3 Typer commands registered as `entities` sub-app: create, list, backfill-descriptions |

**Modified Files (3):**
- `cli/main.py` — Registered `entity_app` as `entities` sub-app
- `cli/tag_commands.py` — Added `--description` and `--no-auto-case` flags to `classify` command
- `services/tag_management.py` — Added `description` and `auto_case` parameters to `classify()` method

### Fixed
- 4 lowercase person entity names (Grace Hopper, Katherine Johnson, Barbara Liskov, Radia Perlman) corrected via one-time `INITCAP()` update across `canonical_tags`, `named_entities`, and `entity_aliases` tables — root cause: no YouTube creator ever title-cased those tags, so canonical form election selected lowercase

### Technical
- 42 new tests: 29 integration (entity CLI), 6 integration (tag management CLI), 7 unit (tag management service)
- mypy strict compliance (0 errors)
- No new dependencies, no database migrations (uses Feature 028a tables)

## [0.39.0] - 2026-03-05

### Added

#### Feature 036: Batch Correction Tools (ADR-005 Increment 6)

CLI batch tools for finding, replacing, reverting, exporting, and analyzing transcript corrections at scale. Enables pattern-based bulk correction of recurring ASR errors across the entire transcript library with transaction safety, dry-run preview, and full audit trail. CLI only — no frontend changes, no new API endpoints, no database migrations.

**6 New CLI Commands (`chronovista corrections`):**

| Command | Description |
|---------|-------------|
| `corrections find-replace --pattern X --replacement Y` | Batch find-and-replace across all transcript segments with dry-run, confirmation prompt, regex/case-insensitive modes, and filter options |
| `corrections rebuild-text` | Regenerate `video_transcripts.transcript_text` from corrected segments (space-separated, matching original assembly) |
| `corrections export --format csv\|json` | Export correction audit records to CSV or JSON with date/video/type filters and stdout support |
| `corrections stats` | Aggregate correction statistics with type breakdown and top corrected videos |
| `corrections patterns` | Discover recurring correction patterns with copy-paste suggested commands |
| `corrections batch-revert --pattern X` | Batch revert corrections matching a pattern with dry-run and confirmation |

**Batch Find-Replace (US-1, US-2, US-8):**
- Database-side pattern matching using SQL `LIKE`/`ILIKE`/`~`/`~*` on effective text (`CASE WHEN has_correction THEN corrected_text ELSE text END`) — no full table load into Python (NFR-2)
- `--regex` flag for Python regular expression patterns; `--case-insensitive` / `-i` for case-insensitive matching
- `--language`, `--channel`, `--video-id` (repeatable) filter options
- `--correction-type` (default: `asr_error`) and `--correction-note` for audit trail metadata
- `--dry-run` preview with Rich table: video_id, segment_id, start_time, current text (context-window truncated to 80 chars with match bold-highlighted), proposed text (end-truncated to 80 chars)
- `--limit` option caps dry-run preview rows (default: 50)
- Confirmation prompt showing pattern, replacement, correction type, active filters, and scope ("This will correct N segments across M videos. Proceed? [y/N]")
- `--yes` / `-y` flag skips confirmation for scripting
- Rich summary table: segments scanned, matches found, corrections applied, skipped (no-op), failed, unique videos
- Rich progress bar updating per transaction batch (NFR-3)

**Transaction Safety (NFR-1):**
- Configurable transaction batches via `--batch-size` (default: 100 segments per commit)
- Per-batch commit/rollback: failed batches are rolled back independently; previously committed batches remain applied
- Summary reports both successful and failed batch counts

**Rebuild Corrected Full Text (US-3):**
- Scans `video_transcripts` where `has_corrections = True`, concatenates segment effective texts ordered by `start_time`, separated by spaces (matching original transcript assembly format)
- `--video-id` and `--language` filter options
- `--dry-run` preview showing video_id, language_code, current text length, and new text length
- Rich progress bar (one tick per transcript rebuilt)
- Skips transcripts with no corrected segments (no unnecessary writes)

**Export Corrections (US-4, US-5):**
- `--format csv` writes CSV with columns: id, video_id, language_code, segment_id, correction_type, original_text, corrected_text, correction_note, corrected_by_user_id, corrected_at, version_number
- `--format json` writes JSON array with 2-space indentation (or `--compact` for no indentation)
- `--output` writes to file; omitted writes to stdout (pipe-friendly)
- `--video-id`, `--correction-type`, `--since`, `--until` (ISO 8601) date filters
- `--since` inclusive (`>=`), `--until` inclusive (`<=`, date-only interpreted as end-of-day)
- Summary line to stderr: "Exported N correction records"

**Correction Statistics (US-6):**
- Rich panel with: total corrections (excluding reverts), total reverts, unique segments, unique videos
- Breakdown by `correction_type` table (type and count columns) with separate "Reverts" row
- Top N most-corrected videos table (video_id, title, correction count) via `--top` option (default: 10)
- `--language` filter option
- Aggregate SQL queries (max 3 round-trips) — no full record load into memory

**Correction Patterns Discovery (US-7):**
- Groups `transcript_corrections` by (original_text, corrected_text) pairs, excluding reverts
- Rich table: original_text, corrected_text, occurrences, remaining_matches (segments still containing the error)
- Sorted by `remaining_matches` descending (highest-impact patterns first)
- Each row includes suggested command: `corrections find-replace --pattern "<original>" --replacement "<corrected>"`
- `--min-occurrences` (default: 2), `--limit` (default: 25), `--show-completed` flag
- Patterns with `remaining_matches = 0` hidden by default

**Batch Revert (US-9):**
- Finds segments whose `corrected_text` matches pattern, reverts each via `TranscriptCorrectionService.revert_correction`
- Same filter and safety options as find-replace: `--video-id`, `--language`, `--regex`, `--case-insensitive`, `--dry-run`, `--yes`, `--batch-size`
- Each revert creates proper audit record with `correction_type = 'revert'`
- Summary: total reverted, total skipped, total errors

**Actor String Convention (FR-030, FR-031):**
- `correction_actors.py` module with constants: `ACTOR_USER_LOCAL` ("user:local"), `ACTOR_CLI_BATCH` ("cli:batch"), `ACTOR_CLI_INTERACTIVE` ("cli:interactive")
- `auto_actor(engine)` helper for engine-based actor selection
- API endpoint defaults `corrected_by_user_id` to `ACTOR_USER_LOCAL` when client omits the field (previously NULL)
- CLI batch commands use `ACTOR_CLI_BATCH` for all audit records

**New Source Files (4):**

| File | Description |
|------|-------------|
| `models/correction_actors.py` | Actor string constants and `auto_actor()` helper |
| `models/batch_correction_models.py` | 6 Pydantic V2 frozen models: BatchCorrectionResult, CorrectionExportRecord, CorrectionPattern, CorrectionStats, TypeCount, VideoCount |
| `services/batch_correction_service.py` | BatchCorrectionService with find_and_replace, rebuild_text, export_corrections, get_statistics, get_patterns, batch_revert, and shared _process_in_batches helper |
| `cli/correction_commands.py` | 6 Typer commands registered as `corrections` sub-app |

**Modified Files (4):**
- `cli/main.py` — Registered `correction_app` as `corrections` sub-app
- `repositories/transcript_segment_repository.py` — Added `find_by_text_pattern()` and `count_filtered()` with database-side pattern matching
- `repositories/transcript_correction_repository.py` — Added `get_all_filtered()`, `get_stats()`, and `get_correction_patterns()` aggregate query methods
- `api/routers/transcript_corrections.py` — Default `corrected_by_user_id` to `ACTOR_USER_LOCAL` when omitted

### Fixed
- `corrected_by_user_id` defaulting to NULL in correction submission API when client omits the field — now defaults to `"user:local"` via `ACTOR_USER_LOCAL` constant
- Pre-existing channel video test failures (`StopAsyncIteration`) caused by Feature 035's corrections batch query adding a 4th `db.execute()` call that existing mock sessions didn't account for — added missing mock result to `_create_channel_videos_mock_session`

### Technical
- 277 new tests: 7 unit (actors), 46 unit (models), 33 unit (segment repo), 47 unit (correction repo), 84 unit (service), 60 unit (CLI), 13 integration (batch workflow + cross-feature contracts), 2 API (actor default)
- 6,026 total tests passing with 0 regressions
- Coverage: 90%+ on all new source files
- mypy strict compliance (0 errors on all new and modified files)
- No new dependencies, no database migrations (uses existing tables from Features 033-035)
- All commands registered on `corrections` Typer sub-app following existing CLI conventions (NFR-6)
- Structured INFO logging at start/completion of every batch operation with duration (NFR-4)
- Idempotency verified: running find-replace twice with same pattern reports "0 corrections applied" on second run (NFR-5)
- Database-side filtering via SQL LIKE/ILIKE/~ operators — no full table load into Python memory (NFR-2)
- Rich progress bars on all batch operations updating per transaction batch (NFR-3)

## [0.38.0] - 2026-03-03

### Added

#### Feature 035: Frontend Inline Correction UI (ADR-005 Increment 5)

Full inline correction workflow in the transcript panel — edit segment text, choose correction type, submit, revert, and view correction history — all without leaving the page. Consumes the REST API from Feature 034. Frontend and backend query changes only — no new API endpoints, no database migrations.

**Segment-Level Correction Badge (US-1):**
- "Corrected" badge (`bg-amber-100 text-amber-800 border-amber-200`) on segments where `has_correction === true`
- Tooltip shows "Corrected {count} times" and formatted `corrected_at` timestamp when `correction_count > 1`
- `aria-label="Corrected segment"` — text label always present (WCAG 1.4.1)
- Badge renders in both StandardSegmentList and VirtualizedSegmentList paths

**Video-Level Correction Indicator (US-2):**
- `has_corrections` field on `TranscriptSummary` interface (backend: EXISTS subquery on `transcript_segments.has_correction`)
- "Corrections" badge on `VideoCard` in transcript info row alongside "Manual CC" / "Auto CC"
- "This transcript has corrections" indicator in `TranscriptPanel` header on `VideoDetailPage`
- Absent `has_corrections` treated as `false` via nullish coalescing

**Inline Edit Mode (US-3, US-4):**
- Edit button visible on hover/focus-within with `aria-label="Edit segment {id}"`
- `<textarea>` pre-filled with effective text; auto-focused on mount (WCAG 2.4.3)
- `<select>` for correction type: spelling, asr_error, context_correction, profanity_fix, formatting (default: asr_error)
- Save and Cancel buttons with 44×44px touch targets (WCAG 2.5.8)
- Client-side validation: empty text ("Correction text cannot be empty.") and no-change ("Correction is identical to the current text.") with `role="alert"` and `aria-invalid="true"`
- Validation on Save click only; errors clear on next keystroke
- Single-edit-at-a-time: entering edit on a second segment cancels the first
- API errors displayed inline with `aria-describedby` linking to textarea

**Revert Workflow (US-5):**
- Revert button appears when `has_correction === true` with `aria-label="Revert correction for segment {id}"`
- Inline confirmation row: "Revert to previous version?" with Confirm/Cancel buttons
- Confirm button auto-focused on mount (WCAG 2.4.3, 3.3.4)
- `aria-busy="true"` on Confirm button during pending mutation; Cancel always enabled
- On 422 `NO_ACTIVE_CORRECTION`, inline `role="alert"` error shown for 4 seconds
- Focus returns to Edit button after successful revert (Revert button may no longer exist)

**Correction History Panel (US-6):**
- History button appears when `correction_count > 0` with `aria-label="View correction history for segment {id}"`
- Inline bordered card below segment row with `role="region"` and `aria-label="Correction history"`
- Each `CorrectionAuditRecord` displays: correction type (title-cased), formatted date, original text, corrected text, version number, and correction note
- "Load more" pagination when `has_more === true`
- Empty state: "No corrections recorded for this segment."
- Loading skeleton with 3 pulsing placeholder rows
- Escape key dismisses panel; focus returns to History button

**Keyboard Accessibility (US-7):**
- Edit, Revert, History buttons reachable via Tab
- Edit mode tab order: textarea → correction type → Save → Cancel
- Escape cancels edit/revert/history with correct focus restoration
- All interactive elements have `focus-visible:ring-2 focus-visible:ring-blue-500`
- `event.stopPropagation()` on edit form keydown prevents parent scroll handler interception

**Screen Reader Announcements (US-8):**
- Dedicated `aria-live="polite" aria-atomic="true" className="sr-only"` region
- Announcements for: edit mode entered, correction saved, edit cancelled, revert confirmation shown, revert completed, history panel opened, API errors
- Error announcements use `aria-live="assertive"`
- All SVG icons carry `aria-hidden="true"`

**TanStack Query Cache Patching (US-9, US-10):**
- `useCorrectSegment` hook: optimistic patch on mutate (text, has_correction, corrected_at, correction_count), rollback on error, authoritative overwrite on success
- `useRevertSegment` hook: server-confirmed state only (no optimistic updates)
- `useSegmentCorrectionHistory` hook: `staleTime: 0`, `enabled: isHistoryOpen`
- Cache patched via `queryClient.setQueryData` on infinite query pages — no `invalidateQueries` on success
- `aria-busy="true"` on segment row during pending mutation

**UI Polish:**
- Segment row `hover:bg-slate-50` for visual identification on wide screens
- Tooltips on action buttons: "Edit segment", "Revert to previous version", "View correction history"

**New Frontend Files (14):**

| File | Description |
|------|-------------|
| `types/corrections.ts` | CorrectionType, CorrectionAuditRecord, CorrectionSubmitResponse, CorrectionRevertResponse, SegmentEditState discriminated union |
| `hooks/useCorrectSegment.ts` | Submit mutation with optimistic updates and rollback |
| `hooks/useRevertSegment.ts` | Revert mutation with server-confirmed state |
| `hooks/useSegmentCorrectionHistory.ts` | Correction history query hook |
| `components/transcript/corrections/CorrectionBadge.tsx` | "Corrected" badge with tooltip |
| `components/transcript/corrections/SegmentEditForm.tsx` | Inline edit form with validation |
| `components/transcript/corrections/RevertConfirmation.tsx` | Inline revert confirmation row |
| `components/transcript/corrections/CorrectionHistoryPanel.tsx` | Correction history panel with pagination |
| `components/transcript/corrections/index.ts` | Barrel export |
| `components/transcript/corrections/__tests__/CorrectionBadge.test.tsx` | Badge tests |
| `components/transcript/corrections/__tests__/SegmentEditForm.test.tsx` | Edit form tests |
| `components/transcript/corrections/__tests__/RevertConfirmation.test.tsx` | Revert confirmation tests |
| `components/transcript/corrections/__tests__/CorrectionHistoryPanel.test.tsx` | History panel tests |
| `components/transcript/__tests__/TranscriptSegments.corrections.test.tsx` | Integration tests |

**Modified Files (8):**
- `types/transcript.ts` — Added `has_correction`, `corrected_at`, `correction_count` to `TranscriptSegment`
- `types/video.ts` — Added `has_corrections` to `TranscriptSummary`
- `hooks/useTranscriptSegments.ts` — Exported `segmentsQueryKey` for cache patching
- `components/transcript/TranscriptSegments.tsx` — EditModeProps, SegmentEditState, aria-live region, single-edit-at-a-time, hover highlight, button tooltips
- `components/transcript/TranscriptPanel.tsx` — "This transcript has corrections" indicator
- `components/video/VideoCard.tsx` — "Corrections" badge in transcript info row
- `src/chronovista/api/schemas/videos.py` — `has_corrections` computed field on `TranscriptSummary`
- `src/chronovista/api/routers/videos.py` — EXISTS subquery for `has_corrections` aggregation

### Technical
- 263 new tests: 252 frontend (CorrectionBadge 23, SegmentEditForm 52, RevertConfirmation 16, CorrectionHistoryPanel 29, TranscriptSegments integration 40, hook tests 92) + 11 backend (TranscriptSummary corrections)
- 2,320 total frontend tests passing (98 files), 5,700+ total backend tests passing
- Coverage: 90%+ on all new components and hooks
- mypy strict compliance (0 errors on all modified backend files)
- TypeScript strict mode (0 errors)
- WCAG 2.1 Level AA compliance: keyboard operability (2.1.1), focus order (2.4.3), focus visible (2.4.7), touch targets (2.5.8), color independence (1.4.1), status messages (4.1.3), error prevention (3.3.4)
- Frontend version: 0.10.0 → 0.11.0
- No new npm dependencies, no new Python dependencies
- No database migrations (uses existing tables from Features 033/034)
- SegmentEditState discriminated union prevents impossible UI states (read | editing | confirming-revert | history)
- Optimistic updates with rollback on submit; server-confirmed state on revert

## [0.37.0] - 2026-03-03

### Added

#### Feature 034: Correction Submission API (ADR-005 Increment 4)

REST API endpoints for submitting, reverting, and viewing transcript corrections with full audit trail. Enriches existing segment responses with correction metadata. Backend only — no frontend changes, no CLI commands, no database migrations.

**3 New API Endpoints (`/api/v1/videos/{video_id}/transcript/segments/{segment_id}/corrections`):**

| Endpoint | Method | Status | Description |
|----------|--------|--------|-------------|
| `.../corrections` | POST | 201 | Submit a correction to a transcript segment |
| `.../corrections/revert` | POST | 200 | Revert the latest correction on a segment |
| `.../corrections` | GET | 200 | Paginated correction history for a segment |

**Submit Correction (US-1):**
- Accepts `corrected_text` (required, min 1 char after whitespace stripping), `correction_type` (required, one of 5 non-revert `CorrectionType` values), `correction_note` (optional), `corrected_by_user_id` (optional)
- `language_code` as required query parameter (matches existing transcript endpoint pattern)
- Field validator rejects `correction_type=revert` (use dedicated revert endpoint instead)
- Delegates to `TranscriptCorrectionService.apply_correction()` from Feature 033
- Returns 201 with audit record (id, version_number, original_text, corrected_text, corrected_at) and segment state (has_correction, effective_text)
- Error codes: `SEGMENT_NOT_FOUND` (422), `NO_CHANGE_DETECTED` (422), `INVALID_CORRECTION_TYPE` (422), `NOT_FOUND` (404 for video)

**Revert Correction (US-2):**
- No request body — always reverts the latest correction
- Delegates to `TranscriptCorrectionService.revert_correction()` from Feature 033
- Returns 200 with revert audit record and restored segment state
- Error codes: `SEGMENT_NOT_FOUND` (422), `NO_ACTIVE_CORRECTION` (422), `NOT_FOUND` (404 for video)

**Correction History (US-3):**
- Paginated via `limit` (default 50, max 100) and `offset` query parameters
- Results ordered by `version_number DESC` (newest first)
- Returns empty list for segments with no corrections (not 404)
- Returns `ApiResponse[list[CorrectionAuditRecord]]` with `PaginationMeta`

**Segment Response Enrichment (US-4):**
- 3 new fields on existing `GET .../transcript/segments` response: `has_correction` (bool), `corrected_at` (datetime | null), `correction_count` (int)
- Derived via single aggregation query on `transcript_corrections` table (no N+1)
- `text` field continues to return effective text (corrected if available, original otherwise)

**Pydantic V2 Schemas (5 models):**
- `CorrectionSubmitRequest` — request body with `str_strip_whitespace=True`, `min_length=1`, revert rejection validator
- `CorrectionAuditRecord` — audit record with `from_attributes=True` for ORM mapping
- `SegmentCorrectionState` — post-mutation segment state (has_correction, effective_text)
- `CorrectionSubmitResponse` — wraps audit record + segment state
- `CorrectionRevertResponse` — type alias for `CorrectionSubmitResponse`

### Technical
- 57 new tests: 33 unit (schemas), 24 integration (API endpoints — 9 submit, 6 revert, 6 history, 3 segment enrichment)
- 5,689 total tests passing with 0 regressions
- Coverage: 100% on correction router, 100% on correction schemas
- mypy strict compliance (0 errors on all new and modified files)
- No new dependencies, no database migrations (uses tables from Feature 033)
- All error responses use RFC 7807 problem details format (Feature 013)
- `pytestmark = pytest.mark.asyncio` in all async test files
- `ASGITransport` + `AsyncClient` for API integration tests (no server required)

## [0.36.0] - 2026-03-02

### Added

#### Feature 033: Transcript Corrections Audit Table (ADR-005 Increment 3)

Append-only audit table and service layer for recording, applying, reverting, and protecting transcript corrections. All mutations use the flush-only transaction pattern — the caller owns the transaction lifecycle. Backend only — no new API endpoints, no frontend changes, no CLI commands.

**Database Migration:**
- New `transcript_corrections` table with columns: id (UUIDv7 PK), video_id, language_code, segment_id (nullable FK), correction_type, original_text, corrected_text, correction_note (nullable), corrected_by_user_id (nullable), corrected_at (server_default now()), version_number
- Composite FK to `video_transcripts(video_id, language_code)` with RESTRICT on delete
- Optional FK to `transcript_segments(id)` with RESTRICT on delete
- CHECK constraint: `version_number >= 1`
- Indexes: `idx_transcript_corrections_lookup (video_id, language_code, corrected_at)` and `idx_transcript_corrections_segment (segment_id, corrected_at)`
- 3 new columns on `video_transcripts`: `has_corrections` (BOOLEAN, default false), `last_corrected_at` (TIMESTAMP), `correction_count` (INTEGER, default 0)
- Fully reversible: downgrade drops table and removes columns

**CorrectionType Enum (6 values):**
- `spelling`, `profanity_fix`, `context_correction`, `formatting`, `asr_error`, `revert`

**TranscriptCorrectionRepository (append-only, FR-018):**
- `update()` and `delete()` raise `NotImplementedError` — immutable audit trail
- `get_by_segment()` — corrections for a segment ordered by `version_number DESC`
- `get_by_video()` — paginated corrections for a transcript with total count
- `count_by_video()` — total corrections for a (video_id, language_code) pair
- `get_latest_version()` — highest version_number with `FOR UPDATE` row lock (NFR-005)
- `get()` and `exists()` by UUID primary key

**TranscriptCorrectionService:**
- `apply_correction()` — atomically creates audit record, updates segment `corrected_text` and `has_correction`, updates transcript metadata (`has_corrections`, `correction_count`, `last_corrected_at`); version chain: `original_text` is the current effective text, not the original raw text (FR-008a); raises `ValueError` for non-existent segment or identical text (no-op prevention)
- `revert_correction()` — reverts to previous state: revert-to-original (V_N==1: clears `corrected_text`, `has_correction=False`, decrements `correction_count`, recomputes `has_corrections` via EXISTS scan) or revert-to-prior (V_N>1: restores to `V_N.original_text`, keeps `has_correction=True`); records revert as new audit entry with `correction_type='revert'`
- All mutations use `session.flush()` only — never calls `session.commit()` or `session.rollback()` (FR-007a)
- Structured INFO logging for all operations (NFR-006)

**Re-Download Protection (US5):**
- Transcript sync checks `has_correction` before overwriting segment text
- Corrected segments: raw `text` column updated, `corrected_text` preserved, warning logged about divergence
- `--force-overwrite` flag bypasses protection and recomputes transcript metadata
- Uncorrected segments update normally

**Pydantic V2 Domain Models:**
- `TranscriptCorrectionBase`, `TranscriptCorrectionCreate`, `TranscriptCorrectionRead`
- `ConfigDict(strict=True, from_attributes=True)` pattern

**Cross-Feature Contract Verification:**
- `display_text` property returns `corrected_text` after `apply_correction` and original `text` after revert-to-original
- Search router ILIKE queries cover `corrected_text` column for corrected segments
- SRT export uses `display_text` for corrected segment output
- Transcripts API inline ternary returns correct effective text
- Transcript metadata columns (`has_corrections`, `correction_count`, `last_corrected_at`) verified in API responses

### Technical
- 139 new tests: 34 unit (models), 44 unit (repository), 31 unit (service), 9 unit (transcript service US5), 21 integration (full DB flows + cross-feature contracts)
- Hypothesis property-based tests for CorrectionType exhaustiveness, text field edge cases, version chain integrity
- 5,632 total tests passing with 0 regressions
- Coverage: 97-100% on all new source files (transcript_correction.py, transcript_correction_repository.py, transcript_correction_service.py, migration)
- mypy strict compliance (0 errors on all new and modified files)
- No new dependencies (uses existing SQLAlchemy, Alembic, Pydantic V2, uuid_utils)
- Test factory: `TranscriptCorrectionFactory` with UUIDv7 PK generation via `uuid.UUID(bytes=uuid7().bytes)`

## [0.35.0] - 2026-02-27

### Added

#### Feature 032: Canonical Tag Frontend Integration (ADR-003 Phase 3 Frontend)

Integrates the canonical tag API (Feature 030) into the React frontend. Replaces raw tag autocomplete, filter pills, and video detail tag display with canonical-tag-aware components showing aggregated video counts, variation counts, and top aliases. Frontend only — no backend changes, no new API endpoints, no database migrations.

**Canonical Tag Autocomplete (`TagAutocomplete`):**
- Two-line dropdown options: canonical_form with video_count right-aligned, "N variations" in smaller text below
- Calls `GET /api/v1/canonical-tags?q={search}&limit=10` via new `useCanonicalTags` hook (replaces `useTags`)
- "Did you mean:" fuzzy suggestions when prefix search returns zero results and query >= 2 characters
- Rate limit 429 handling: "Too many requests. Please wait." with input disabled for `Retry-After` duration
- Selection uses `normalized_form` as filter value, generating `?canonical_tag=<normalized_form>` URL parameters
- Full ARIA combobox pattern preserved with enhanced screen reader announcements ("Peru, 910 videos, 8 variations")

**Consolidated Filter Pills (`FilterPills`, `VideoFilters`):**
- Single pill per canonical tag with variation count badge (e.g., "Peru · 8 vars")
- New `canonical_tag` filter type with teal color scheme (`filterColors.canonical_tag`)
- `?canonical_tag=<normalized_form>` URL parameters replace `?tag=<raw_tag>` for all new filter selections
- Canonical tag display names resolved via `useCanonicalTags` hook with TanStack Query caching
- "Active Filters (N)" count reflects canonical tags, not raw aliases
- `handleClearAll` clears `canonical_tag` parameters alongside existing filter types

**Video List Filtering (`useVideos`, `HomePage`):**
- `useVideos` hook sends `canonical_tag=<normalized_form>` parameters to backend (Feature 030 endpoint)
- `canonicalTags` option added to `UseVideosOptions` interface
- TanStack Query cache key includes `canonicalTags` for proper invalidation
- `HomePage` reads `searchParams.getAll('canonical_tag')` and passes to `useVideos`

**Video Detail Tag Grouping (`ClassificationSection`):**
- Raw tags grouped by canonical form using batch `useQueries` resolution against `GET /api/v1/canonical-tags?q={tag}&limit=1`
- Each canonical group shows `canonical_form` badge with teal color scheme
- Top aliases displayed below each badge ("Also: PERU, peru, perú, #peru") via `useCanonicalTagDetail` hook
- Alias line hidden when `alias_count=1` or when only alias is the canonical form itself (R7 rule)
- Unresolved/orphaned tags displayed in separate "Unresolved Tags" subsection with slate italic styling
- Skeleton loading placeholders during resolution (up to 10)
- Clicking any canonical tag badge navigates to `/videos?canonical_tag=<normalized_form>`

**New Hooks:**
- `useCanonicalTags(search, options)` — debounced canonical tag search with suggestions support
- `useCanonicalTagDetail(normalizedForm)` — fetch canonical tag detail with top aliases

**New Types (`types/canonical-tags.ts`):**
- `CanonicalTagListItem`, `CanonicalTagSuggestion`, `CanonicalTagListResponse`
- `TagAliasItem`, `CanonicalTagDetailResponse`
- `SelectedCanonicalTag` — display/value pair for selected tags

**Design Tokens (`styles/tokens.ts`):**
- `filterColors.canonical_tag` — teal color scheme (`#F0FDFA` bg, `#134E4A` text, `#99F6E4` border)

### Migration Notes

**URL Parameter Change — Backward Compatible:**
- The frontend now generates `?canonical_tag=<normalized_form>` URLs instead of `?tag=<raw_tag>` for all tag-related navigation and filtering
- **Old bookmarks still work**: URLs with `?tag=Peru` continue to function — the backend `GET /api/v1/videos?tag=Peru` endpoint is unchanged, and the frontend reads both `tag` and `canonical_tag` URL parameters
- Legacy `?tag=` pills display without variation count badges, visually distinguishable from canonical tag pills
- The frontend no longer generates `?tag=` URLs; all new tag links use `?canonical_tag=`

**Prerequisites:**
- Feature 028a (Tag Normalization Schema), Feature 029 (Tag Normalization Backfill), and Feature 030 (Canonical Tag API) must be deployed before canonical tag features function
- Without the backfill pipeline (`chronovista tags normalize`), the canonical tag endpoints return empty results and the autocomplete will show no suggestions
- Raw tag filtering via `?tag=` continues to work regardless of whether the backfill has been run

### Technical
- 212 new frontend tests across 6 test files (2,177 total frontend tests, 88 test files)
- Coverage: useCanonicalTags 100%, useCanonicalTagDetail 95%, ClassificationSection 98%, FilterPills 98%, TagAutocomplete 84%, HomePage 100%
- Frontend version: 0.9.0 → 0.10.0
- No new npm dependencies
- No backend changes, no database migrations
- TanStack Query cache config preserved: staleTime 5min, gcTime 10min, retry 3 with exponential backoff
- WCAG 2.1 Level AA compliance maintained (44px touch targets, ARIA combobox, screen reader announcements)

## [0.34.0] - 2026-02-27

### Added

#### Feature 031: Tag Management CLI (ADR-003 Phase 4)

CLI commands for manual curation of the canonical tag system. Enables merging spelling variants the normalization pipeline missed, splitting incorrectly merged tags, renaming display forms, classifying tags as named entities, reviewing diacritic collisions, deprecating junk tags, and undoing any operation. All mutations are logged to `tag_operation_logs` with full `rollback_data` JSONB for undo capability. Backend/CLI only — no frontend changes, no new API endpoints, no database migrations.

**7 New CLI Commands (`chronovista tags`):**

| Command | Description |
|---------|-------------|
| `tags merge <sources...> --into <target>` | Merge one or more canonical tags into a target, reassigning all aliases |
| `tags split <normalized_form> --aliases "raw1,raw2,..."` | Split specific aliases into a new canonical tag |
| `tags rename <normalized_form> --to "New Form"` | Change canonical display form without affecting normalized form |
| `tags classify <normalized_form> --type <entity_type>` | Assign entity type (person, organization, place, event, work, technical_term, topic, descriptor) |
| `tags classify --top N` | Display top N unclassified canonical tags by video count |
| `tags deprecate <normalized_form>` | Soft-delete a canonical tag (excluded from search/browse, data preserved) |
| `tags collisions` | Interactive review of Tier 1 diacritic collision candidates with split/keep/next actions |
| `tags undo <operation_id>` | Reverse any tag management operation using self-contained rollback data |

**Tag Management Service (`TagManagementService`):**
- Orchestrates all 7 operations with atomic transactions (all-or-nothing semantics per NFR-004)
- Self-contained rollback data: each operation stores complete previous state in `tag_operation_logs.rollback_data` JSONB — undo requires no additional table reads
- Type-specific undo handlers: `_undo_merge()`, `_undo_split()`, `_undo_rename()`, `_undo_classify()`, `_undo_deprecate()`
- Lazy count recalculation via `SELECT COUNT` with JOIN after every mutation
- Multi-source merge: `tags merge peruu peruvia --into peru` in a single atomic operation with one log entry
- Entity classification with upsert semantics (FR-019): handles multiple tag aliases normalizing to the same form (e.g., an accented name and its unaccented spelling collapsing to one canonical) by accumulating `occurrence_count` instead of failing on unique constraint
- Entity-producing types (person, organization, place, event, work, technical_term) create `named_entities` + `entity_aliases` records; tag-only types (topic, descriptor) set `entity_type` only
- Collision detection compares casefolded forms within canonical tag groups to find false diacritic merges
- All commands support `--reason "text"` flag stored in `tag_operation_logs.reason`

**Result Dataclasses:**
- `MergeResult`, `SplitResult`, `RenameResult`, `ClassifyResult`, `DeprecateResult`, `UndoResult`, `CollisionGroup`
- Rich console output with formatted panels and tables for all operations

**Repository (`TagOperationLogRepository`):**
- `get()`, `exists()`, `get_recent(limit=20)`, `get_by_operation_id()` for audit trail access
- Inherits CRUD from `BaseSQLAlchemyRepository` with UUIDv7 primary keys

**Pydantic V2 Models (`TagOperationLog` family):**
- `TagOperationLogBase`, `TagOperationLogCreate`, `TagOperationLogUpdate`, `TagOperationLog`
- JSONB-stored UUID lists use `list[str]` to prevent Pydantic V2 coercion issues with `json.dumps()`
- Validated `operation_type` constrained to {merge, split, rename, delete, create}

### Fixed
- UUID JSON serialization error in `tag_operation_logs` JSONB columns: changed `source_canonical_ids` and `affected_alias_ids` from `list[uuid.UUID]` to `list[str]` in `TagOperationLogCreate` to prevent Pydantic V2 from coercing strings back to UUID objects that `json.dumps()` cannot serialize
- Entity alias unique constraint violation during `tags classify` when multiple tag aliases normalize to the same form (e.g., "Renee Dubois" and "Renée Dubois"): implemented upsert semantics with `occurrence_count` accumulation for both in-batch duplicates and pre-existing DB records

### Technical
- 181 new tests: 73 unit (service), 35 unit (repository), 73 integration (CLI commands)
- All commands registered on existing `tag_app` Typer group — no new CLI entry points
- Uses existing repositories: `CanonicalTagRepository`, `TagAliasRepository`, `NamedEntityRepository`, `EntityAliasRepository`
- `performed_by` field set to `'cli'` for all CLI-initiated operations
- `video_tags` table never modified (Safety Guarantee #1 from ADR-003)
- 5,493 total tests passing with 0 regressions
- mypy strict compliance (0 errors across 415 source files)
- No new dependencies, no database migrations

## [0.33.0] - 2026-02-23

### Added

#### Feature 030: Canonical Tag API (ADR-003 Phase 3)

Read-only REST API exposing 124,686 canonical tags from the tag normalization system. Provides browse, detail, and video-by-tag endpoints with prefix search, fuzzy suggestions, per-client rate limiting, and integration into the unified video filter system. Backend only — no frontend or CLI changes.

**API Endpoints (`/api/v1/canonical-tags`):**
- `GET /canonical-tags` — Browse all canonical tags sorted by `video_count DESC` with pagination (`limit`, `offset`)
- `GET /canonical-tags?q={prefix}` — Prefix search on `canonical_form` and `normalized_form` via `ILIKE '{q}%'`
- `GET /canonical-tags/{normalized_form}` — Full detail: display form, alias/video counts, top aliases (configurable via `alias_limit`, default 5), timestamps
- `GET /canonical-tags/{normalized_form}/videos` — Paginated videos via 3-table JOIN: `canonical_tags → tag_aliases (canonical_tag_id) → video_tags (raw_form = tag) → videos (video_id)`, ordered by `upload_date DESC`
- `GET /videos?canonical_tag={normalized_form}` — Filter existing video list by canonical tag with AND semantics across multiple values (e.g., `?canonical_tag=python&canonical_tag=tutorial`)

**Fuzzy Suggestions (Levenshtein distance ≤ 2):**
- When `q` parameter is provided and prefix search yields zero results, computes fuzzy suggestions from top 5,000 active canonical tags (by `video_count`)
- Uses `chronovista.utils.fuzzy.find_similar()` with `max_distance=2`, `limit=10`
- Returns structured `CanonicalTagSuggestion` objects with `canonical_form` and `normalized_form`
- Fallback is best-effort: catches all exceptions and returns `null` suggestions on failure

**Rate Limiting (per-client IP, autocomplete only):**
- 50 requests per minute sliding window, applied only when `q` parameter is present
- Client identification via `X-Forwarded-For` header (proxied) or `request.client.host` (direct)
- In-memory `defaultdict(list)` storage with timestamp cleanup per request
- 429 response with `Retry-After` header and `retry_after` body field

**Repository (`CanonicalTagRepository`):**
- `search()` — Prefix ILIKE on `canonical_form`/`normalized_form` with `status` filter, `video_count DESC` sort, pagination, total count
- `get_by_normalized_form()` — Single lookup by unique normalized form with status filter
- `get_top_aliases()` — Top aliases for a canonical tag ordered by `occurrence_count DESC`
- `get_videos_by_normalized_form()` — 3-table JOIN path with `selectinload(channel)`, `selectinload(transcripts)`, `selectinload(category)`, `include_unavailable` toggle, pagination, distinct count
- `build_canonical_tag_video_subqueries()` — Builds per-tag subqueries for AND-intersection filtering; returns `None` on unrecognized tag (short-circuit for FR-012 empty result)

**Pydantic V2 Schemas (6 models):**
- `CanonicalTagListItem` — Summary with `canonical_form`, `normalized_form`, `alias_count`, `video_count`
- `CanonicalTagDetail` — Full detail extending list item with `top_aliases`, `created_at`, `updated_at`
- `TagAliasItem` — Individual alias with `raw_form`, `occurrence_count`
- `CanonicalTagSuggestion` — Fuzzy match result with `canonical_form`, `normalized_form`
- `CanonicalTagListResponse` — Wraps `data`, `pagination`, optional `suggestions`
- `CanonicalTagDetailResponse` — Wraps single `data` item
- All models use `ConfigDict(strict=True, from_attributes=True)`

**Unified Filter Integration:**
- `CANONICAL_TAG` added to `FilterType` enum in `api/schemas/filters.py`
- Max 10 canonical tag values per request, counting toward `MAX_TOTAL_FILTERS=15`
- `build_canonical_tag_video_subqueries()` generates SQL-level AND intersection subqueries
- Unrecognized canonical tags return empty result (FR-012 short-circuit) with WARNING log

**NFR Compliance:**
- NFR-001: List endpoint 0.174s (requirement: < 2s)
- NFR-002: Videos-by-tag endpoint 0.091s (requirement: < 3s)
- NFR-005: WARNING for unrecognized filters, INFO for query timing, DEBUG for fuzzy pool details
- NFR-006: 10-second `asyncio.wait_for()` timeout on video queries with 504 Gateway Timeout response and `Retry-After: 5` header

**Route Registration:**
- Router mounted at `/api/v1/` in `api/main.py` with `tags=["Canonical Tags"]`
- Videos endpoint defined before detail endpoint to prevent `{normalized_form}` capturing `"videos"` path segment

### Fixed
- Missing `selectinload(VideoDB.category)` in `CanonicalTagRepository.get_videos_by_normalized_form()` — caused `MissingGreenlet` error when router accessed `video.category.name` outside async context

### Technical
- 96 new tests: 21 unit (repository), 25 integration (router), 8 integration (filter), 4 regression (backward compatibility SC-005), 7 fuzzy/rate-limit, 24 tag endpoint, 7 additional
- All test IDs generated via `YouTubeIdFactory.create_channel_id()` / `create_video_id()` — zero hand-crafted YouTube IDs
- Quickstart validation passed all 12 checks against live production data (124,686 canonical tags, 141,163 aliases)
- mypy strict compliance (0 errors on all new and modified files)
- No new dependencies (uses existing FastAPI, SQLAlchemy, Pydantic V2, uuid_utils)
- No database migrations (reads existing tables from Feature 028a/029)
- 5,351 total tests passing with 0 regressions

## [0.32.0] - 2026-02-23

### Added

#### Feature 029: Tag Normalization Backfill Pipeline (ADR-003 Phase 2)

Bulk backfill pipeline that processes all 141,163 distinct tags from the `video_tags` table through the 9-step Unicode normalization pipeline (from Phase 1) to populate `canonical_tags` (124,686 rows) and `tag_aliases` (141,163 rows). Includes pre-backfill analysis with collision detection, post-backfill count recalculation, and three new CLI commands.

**Backfill Pipeline (`TagBackfillService`):**
- `_normalize_and_group()` processes all distinct tags through `TagNormalizationService.normalize()`, groups by normalized form, selects canonical forms via `select_canonical_form()`
- SQLAlchemy Core `INSERT ... ON CONFLICT DO NOTHING` for bulk inserts (first use in codebase — justified by 140K+ rows)
- Pre-generated UUIDv7 primary keys via `uuid_utils.uuid7()` for batch efficiency
- Two-pass `video_count` computation: insert `canonical_tags` with `video_count=0`, then single SQL `UPDATE ... FROM (subquery JOIN tag_aliases JOIN video_tags)`
- Per-batch transaction commits (1,000 records/batch) — interruption loses at most one batch
- Idempotent re-run: `ON CONFLICT DO NOTHING` on UNIQUE constraints; safe to re-execute after partial completion

**Analysis & Collision Detection:**
- `run_analysis()` provides read-only pre-backfill preview with top canonical tags, collision candidates, and skip list
- Collision detection compares casefolded-only forms within normalized groups; flags merges where forms differ by Tier 1 diacritics (e.g., Perú/Peru → peru)
- `KNOWN_FALSE_MERGE_PATTERNS` (`frozenset[str]`, 5 entries: café, résumé, cliché, naïve, rapé) — display-only labels in analysis output, not stored in DB, does not prevent merges
- Table and JSON output formats (`--format table|json`)

**Count Recalculation:**
- `run_recount()` recalculates `alias_count` and `video_count` on all canonical tags from source-of-truth tables
- `--dry-run` mode previews count deltas without writing

**CLI Commands (`chronovista tags`):**
- `tags normalize` — Run backfill with `--batch-size` option (default 1,000) and Rich progress bar
- `tags analyze` — Pre-backfill analysis with `--format` (table/json) and `--dry-run` (no-op, always read-only)
- `tags recount` — Recalculate counts with `--dry-run` for preview

**Repository Enhancement:**
- `get_distinct_tags_with_counts()` on `VideoTagRepository` — `SELECT tag, COUNT(*) FROM video_tags GROUP BY tag`

### Fixed
- Tag normalization idempotency bug: `normalize("##")` produced `"#"` but `normalize("#")` produced `None`; changed single leading `#` strip (`text[1:]`) to `text.lstrip("#")` to strip all leading hash characters

### Technical
- 145 new tests: 37 unit (service), 12 integration (full pipeline against DB), 17 CLI (command interface), 79 existing tests updated
- Hypothesis property-based tests for normalization idempotency (500 examples)
- 5,255 total tests passing with 0 regressions
- mypy strict compliance (0 errors on all new and modified files)
- No new dependencies (uses existing SQLAlchemy Core, uuid_utils, Rich, Typer)

## [0.31.0] - 2026-02-22

### Added

#### Feature 028a: Tag Normalization Schema & Core Service (ADR-003 Phase 1)

Foundational storage layer and normalization algorithm for tag grouping. Creates the schema, enums, normalization service, and all supporting infrastructure. Tables are empty after this phase — no data moves until Phase 2 (028b backfill).

**Database Migration:**
- 5 new tables created in FK dependency order: `named_entities`, `entity_aliases`, `canonical_tags`, `tag_aliases`, `tag_operation_logs`
- 15 indexes including partial indexes for soft-delete optimization
- All CHECK constraints, UNIQUE constraints, and cascade rules per ADR-003
- UUIDv7 primary keys generated application-side via `uuid_utils.uuid7` (PG 15 lacks native support)

**Normalization Pipeline (`TagNormalizationService`):**
- 9-step `normalize()` pipeline: strip whitespace, strip single leading `#`, replace NBSP/tabs, collapse spaces, strip zero-width chars, NFKD decompose, strip Tier 1 marks, NFC recompose, casefold
- `selective_strip_diacritics()` standalone utility — strips only 8 universally safe combining marks (Tier 1) while preserving structurally distinct marks (tilde, cedilla, ogonek, horn, etc.)
- `select_canonical_form()` — title case preference via `str.istitle()`, frequency tiebreaker, alphabetical `min()` deterministic tiebreaker

**Enums (6 new `str, Enum` types):**
- `EntityType` (8 values), `EntityAliasType` (6), `TagStatus` (3), `CreationMethod` (4), `DiscoveryMethod` (5), `TagOperationType` (5)

**Pydantic Models:**
- Base/Create/Update/Full hierarchy for `CanonicalTag`, `TagAlias`, `NamedEntity`, `EntityAlias`
- State invariant validators: merged status requires `merged_into_id` (FR-027), no self-merge (FR-028)

**Repositories:**
- `CanonicalTagRepository`, `TagAliasRepository`, `NamedEntityRepository`, `EntityAliasRepository`
- Inherit from `BaseSQLAlchemyRepository` with ORM model aliasing to avoid Pydantic naming conflicts

### Technical
- 189 new tests (186 passed, 3 skipped for index verification): 71 normalization service tests, 28 schema integration tests, 66 Pydantic model validation tests, 24 repository unit tests
- Hypothesis property-based tests (500 examples each) for idempotency and Tier 1 absence invariants
- 98% test coverage across all new modules
- 5,183 total tests passing with 0 regressions
- mypy strict compliance (0 errors on all 9 new source files)
- New dependency: `uuid_utils` v0.14.1

## [0.30.0] - 2026-02-19

### Added

#### Feature 027: Unified Filter & Sort System

Consistent sorting and filtering controls across all 5 list pages with shared reusable components, replacing ad-hoc implementations.

**Backend:**
- Shared `SortOrder` enum extracted to `api/schemas/sorting.py` for reuse across all routers
- `sort_by`, `sort_order`, `liked_only` params on `GET /videos`
- `sort_by`, `sort_order`, `liked_only`, `has_transcript`, `unavailable_only` params on `GET /playlists/{id}/videos`
- `sort_by`, `sort_order`, `is_subscribed` params on `GET /channels`; `is_subscribed` added to `ChannelListItem` schema
- `sort_by`, `sort_order`, `liked_only` params on `GET /channels/{id}/videos`
- Deterministic secondary sort by primary key on all 5 sorted endpoints for pagination consistency

**Frontend:**
- `SortDropdown<TField>` generic typed component (native `<select>`, WCAG 2.5.8 compliant)
- `FilterToggle` component (native checkbox with URL param sync, 44×44px hit area)
- `useUrlParam` and `useUrlParamBoolean` hooks for URL state management with snake_case param keys
- `FilterPills` extended with boolean pill support (Liked, Has transcripts)
- Channels page subscription filter tabs (All/Subscribed/Not Subscribed)
- ARIA live region announcements (`role="status"`, `aria-live="polite"`) on all 5 pages
- Scroll-to-top and pagination reset on filter/sort changes
- Focus management — triggering control retains focus after state changes

### Removed
- `PlaylistSortDropdown.tsx` replaced by generic `SortDropdown`

## [0.29.0] - 2026-02-19

### Added

#### Feature 026: Local Image Cache Proxy

Backend image proxy that locally caches YouTube channel avatars and video thumbnails to eliminate 429 rate-limit errors from YouTube CDN. Includes CLI commands for cache management and frontend integration replacing all direct YouTube CDN image URLs.

**Image Cache Service:**
- `ImageCacheService` with async fetch, cache, and serve logic
- Filesystem-based storage under `cache/images/channels/` and `cache/images/videos/{prefix}/`
- Two-character prefix sharding for video thumbnails (e.g., `dQ/dQw4w9WgXcQ_mqdefault.jpg`)
- Atomic writes via temp file + rename to prevent serving partial downloads
- Zero-byte `.missing` marker files for 404/410 caching (transient errors serve placeholder without marker)
- Magic-byte content type detection (JPEG, PNG, WebP) decoupled from `.jpg` file extension
- `asyncio.Semaphore(5)` for concurrent YouTube fetch limiting
- Dual timeouts: 2.0s (on-demand proxy), 10.0s (CLI warming)
- Lightweight validation: reject < 1 KB or non-image Content-Type; 5 MB max download size
- SVG placeholder fallbacks (240x240 silhouette for channels, 320x180 play icon for videos)
- `ImageQuality` enum: `default` (120x90), `mqdefault` (320x180), `hqdefault` (480x360), `sddefault` (640x480), `maxresdefault` (1280x720)

**Image Proxy API Endpoints:**
- `GET /api/v1/images/channels/{channel_id}` — Serve cached channel avatar
- `GET /api/v1/images/videos/{video_id}?quality=mqdefault` — Serve cached video thumbnail
- `X-Cache` response header: `HIT`, `MISS`, or `PLACEHOLDER`
- Cache-Control: `public, max-age=604800, immutable` (7d) for cached images; `public, max-age=3600` (1h) for placeholders
- Public endpoints (no auth) — `<img>` tags cannot send auth headers
- Input validation via existing `ChannelId`/`VideoId` types

**CLI Commands (`chronovista cache`):**
- `cache warm` — Pre-warm cache with Rich Progress, `--type`, `--quality`, `--limit`, `--delay`, `--dry-run`
- `cache status` — Rich table with cache counts, sizes, and dates
- `cache purge` — Selective purge with `--type`, `--force`, unavailable content warning
- Exit codes: 0 (success), 1 (partial/errors), 2 (invalid args), 130 (interrupted)

**Enrichment Invalidation Hook:**
- Lazy singleton `ImageCacheService` in enrichment service
- Automatic cache invalidation when channel `thumbnail_url` changes during enrichment
- NULL-safe: only invalidates on non-NULL → different non-NULL URL change

**Frontend:**
- All YouTube CDN image URLs replaced with backend proxy URLs via `API_BASE_URL`
- `ChannelCard.tsx`: Channel avatar via `/images/channels/{channel_id}`
- `ChannelDetailPage.tsx`: Channel avatar via proxy
- `VideoCard.tsx`: Video thumbnail via `/images/videos/{video_id}?quality=mqdefault` (16:9, lazy-loaded)
- `VideoDetailPage.tsx`: Video thumbnail via `/images/videos/{video_id}?quality=sddefault` (640x480, eager-loaded)
- `PlaylistVideoCard.tsx`: Video thumbnail via `/images/videos/{video_id}?quality=mqdefault`
- Client-side SVG placeholder fallback on `onError` (defense in depth)

### Fixed
- Wayback page parser failing to extract `channel_id` from pre-2020 YouTube archive pages that use `data-channel-external-id` attributes or `<a>` anchor tags instead of structured data meta tags. Added two fallback extraction strategies:
  1. `data-channel-external-id` attribute on subscribe buttons
  2. `/channel/UCxxx` URLs in `<a>` anchor tags (including Wayback-prefixed URLs)

### Technical
- 108 new backend tests (45 service + 22 router + 31 CLI + 10 integration)
- 94 new frontend tests across 4 component test files
- 96 page parser tests (4 new for channel_id fallback extraction)
- Zero new third-party dependencies
- mypy strict compliance (0 errors)
- TypeScript strict mode (0 errors)

## [0.28.0] - 2026-02-18

### Added

#### Feature 025: Recovery API & Channel Archive Recovery

Expose video and channel recovery via REST API endpoints, add channel metadata recovery from the Wayback Machine, and provide a full frontend recovery UX with progress tracking, cancellation, and navigation guards.

**Recovery API Endpoints:**
- `POST /api/v1/videos/{video_id}/recover` with `start_year`/`end_year` query params and structured `VideoRecoveryResponse`
- `POST /api/v1/channels/{channel_id}/recover` with `ChannelRecoveryResponse`
- `recovered_at` and `recovery_source` fields added to video and channel detail responses
- Idempotency guard: skips Wayback Machine if entity was recovered within last 5 minutes
- Recovery dependency injection via `get_recovery_deps()` with shared rate limiter (40 req/s)

**Channel Recovery:**
- `extract_channel_metadata()` page parser method with JSON extraction from `ytInitialData` and HTML meta tag fallback
- `recover_channel()` orchestrator with two-tier overwrite policy (all fields mutable, NULL protection)
- CDX client `fetch_channel_snapshots()` with separate cache namespace
- Auto-channel recovery during video recovery when recovered `channel_id` references an unavailable channel

**Page Parser Enhancements:**
- Truncated description replacement: `#eow-description` HTML now overrides short JSON `shortDescription` ending in "..."
- Like count extraction restructured with 5-pattern system ordered by specificity:
  1. Button content span (`yt-uix-button-content`)
  2. Locale-agnostic number from like button `aria-label`
  3. Modern `yt-formatted-string` with "N likes"
  4. "along with N other people" English pattern
  5. Broad `aria-label` scan (last resort)
- International locale support for like counts (German `2.510` → 2510, etc.)

**Frontend:**
- "Recover from Web Archive" button on video and channel detail pages
- "Re-recover from Web Archive" label when previously recovered
- Year filter UI with collapsible "Advanced Options" section and validation
- Zustand v5 recovery store with `persist` middleware for session-level state
- Elapsed time counter during recovery ("Recovering... 1m 23s elapsed")
- Cancel button with `AbortController` integration
- `beforeunload` warning during active recovery
- AppShell recovery indicator banner with entity link and elapsed time
- Toast notifications for recovery completion (green) and failure (red) with 8s auto-dismiss
- localStorage hydration with backend polling for orphaned sessions
- SPA navigation guard (`useBlocker` modal) on video and channel detail pages
- Transcript panel conditionally rendered based on transcript availability
- React Router v7 `startTransition` future flag opt-in

**CLI:**
- Channel recovery statistics in batch summary for `chronovista recover`

### Fixed
- Recovery timeout mismatch: frontend `apiFetch` now accepts per-call timeout override (660s for recovery vs 10s default)
- `sessions.get is not a function` error on localStorage hydration (added `merge` callback for Map deserialization)
- 404 errors for `/transcript/languages` on deleted videos (gated on `transcript_summary.count > 0`)
- Transcript languages endpoint now passes `include_unavailable=true` for deleted video support
- Truncated descriptions from Wayback JSON no longer prevent full `#eow-description` recovery
- Like count extraction failing on non-English locale pages (German, etc.)

### Technical
- 1,739 passing frontend tests across 71 files
- 4,500+ passing backend tests
- 246 recovery-specific backend tests
- Zustand v5 (~3KB gzipped) for app-level recovery state
- mypy strict compliance (0 errors)
- TypeScript strict mode (0 errors)

## [0.27.0] - 2026-02-15

### Added

#### Feature 024: Wayback Video Recovery

Recover metadata for deleted/unavailable YouTube videos using the Internet Archive's Wayback Machine. Coordinates CDX API queries, archived page parsing, and database updates to restore titles, descriptions, tags, channels, and other metadata from archived snapshots.

**CDX API Client:**
- Async CDX API client with file-based caching (24h TTL) and retry logic
- Exponential backoff for HTTP 503 and connection errors (ConnectTimeout, ReadTimeout, ConnectError)
- Fixed 60s pause for HTTP 429 rate limit responses
- `--start-year` / `--end-year` flags for temporal anchor filtering
- Positive CDX limit (oldest-first) when `--start-year` is specified for efficient anchor-based search
- Separate cache keys per year filter configuration

**Page Parser:**
- Extract metadata from archived YouTube pages via `ytInitialPlayerResponse` and `ytInitialData` JSON
- Brace-counting JSON extraction for nested objects (replaces fragile regex)
- HTML meta tag fallback via BeautifulSoup for pages without embedded JSON
- Retry with exponential backoff (2s, 5s, 10s) for transient Wayback Machine connection failures
- Removal notice detection to skip unavailable-content archive pages

**Recovery Orchestrator:**
- Three-tier overwrite policy: immutable fields (channel_id, category_id) fill-if-NULL only; mutable fields overwrite when snapshot is newer; NULL protection never blanks existing values
- Stub channel creation for recovered channel_ids not present in the database (FK constraint protection)
- Channel recovery candidate identification for unavailable channels
- Snapshot iteration with configurable limit (max 20) and 600s timeout
- Dry-run mode for preview without database changes

**CLI Command (`chronovista recover video`):**
- `--video-id` for single-video recovery with progress spinner
- `--all` for batch recovery with configurable `--limit` and `--delay`
- `--dry-run` for preview mode
- `--start-year` / `--end-year` for temporal anchor filtering
- Rich table output for single results and batch summary reports
- Dependency checks for beautifulsoup4 (required) and selenium (optional)

**Frontend:**
- Recovered video titles displayed instead of generic "Unavailable Video" text
- Dimming and strikethrough only applied when no recovered data exists
- Unavailable videos visible by default in video list, channel, and playlist views
- `include_unavailable` parameter added to channel and playlist video hooks

### Fixed
- Foreign key violation when recovered `channel_id` references a channel not in the database
- Page parser regex now matches bare `ytInitialPlayerResponse = {...}` without `var` prefix
- CDX client retries on connection-level errors (ConnectTimeout, ReadTimeout, ConnectError)

## [0.26.0] - 2026-02-13

### Added

#### Feature 023: Deleted Content Visibility

Replace the boolean `deleted_flag` on videos with a rich `availability_status` enum, add availability tracking to channels, and surface unavailable content with informational banners instead of hiding it.

**Database Migration:**
- New `availability_status` column on videos (VARCHAR(20), default `'available'`) replacing `deleted_flag`
- New `availability_status` column on channels with recovery tracking columns
- Three-step atomic migration: add columns → backfill from `deleted_flag` → drop `deleted_flag`
- Fully reversible via `alembic downgrade`
- Btree indexes on `videos.availability_status` and `channels.availability_status`
- Playlist `deleted_flag` intentionally unchanged (R8 scope decision)

**Availability Status Enum (7 values):**
- `available`, `unavailable`, `private`, `deleted`, `terminated`, `copyright`, `tos_violation`

**Multi-Cycle Unavailability Detection:**
- Videos not found during `enrich run` get `pending_confirmation` on first cycle, confirmed `unavailable` on second
- Channels not found during `enrich channels` follow the same two-cycle confirmation pattern
- Automatic restoration when previously unavailable content reappears in API responses
- Recovery metadata tracking: `recovered_at`, `recovery_source`

**API Changes:**
- Video and channel detail endpoints now return unavailable records with `availability_status` (instead of 404)
- `include_unavailable` query parameter added to 14 list/search endpoints across 8 routers
- `availability_status` field added to all video/channel list item and search result schemas
- New `PATCH /api/v1/videos/{video_id}/alternative-url` endpoint for setting alternative URLs on unavailable videos

**Frontend:**
- `UnavailabilityBanner` component with status-specific messages, icons, and colors for 6 video + 6 channel statuses
- `AvailabilityBadge` component for status indicators in list views
- Alternative URL input form on unavailable video detail pages
- "Include unavailable content" toggle on Videos page and Search page
- Muted styling (opacity + strikethrough) for unavailable items in lists
- WCAG 2.1 AA accessibility: `role="status"`, `aria-live="polite"`, keyboard-operable toggles, visible focus indicators

### Fixed
- Playlist video list 500 error: removed `.value` call on string `availability_status` from DB
- Search results incorrectly showing all videos as "Unavailable": added missing `availability_status` field to search schemas and queries
- Channel enrichment not detecting deleted channels: `get_channel_details` now returns empty list for batch lookups instead of raising exception that short-circuited per-channel detection

### Technical
- 4,447 passing backend tests
- 1,300+ passing frontend tests
- 273 `deleted_flag` references replaced across 44 files
- mypy strict compliance (0 errors)
- TypeScript strict mode (0 errors)

## [0.25.0] - 2026-02-12

### Added

#### Feature 022: Search-to-Transcript Deep Link Navigation

Click a search result to navigate directly to the matched transcript segment on the video detail page, with scroll-to-segment, highlight, and URL-based deep linking.

**Deep Link URL Parameters:**
- `lang` parameter for auto-selecting transcript language
- `seg` parameter for targeting a specific segment by database ID
- `t` parameter as timestamp fallback when segment ID unavailable
- `useDeepLinkParams` hook for extraction, validation, and cleanup

**Scroll-to-Segment Navigation:**
- Automatic scroll to target segment with `scrollIntoView` centering
- Timestamp-based nearest-segment fallback when segment ID not in loaded data
- Backend `start_time` filter for precise single-API-call seeking into long transcripts
- Virtualization-aware pre-scroll for transcripts with 500+ segments

**Visual Feedback:**
- 3-second yellow highlight with fade-out animation on target segment
- Reduced motion support (instant highlight without transition)
- Screen reader announcement on navigation completion
- Programmatic focus management for highlighted segment

**Search Result Integration:**
- Deep link URLs generated in `SearchResult` component with `lang`, `seg`, `t` params
- Auto-expand transcript panel on deep link arrival
- Language fallback notice when requested language unavailable
- URL cleanup via `history.replaceState` after navigation completes

### Fixed
- Transcript panel scroll-to-top on URL cleanup (replaced `setSearchParams` with `history.replaceState` to bypass `ScrollRestoration`)
- Deep link navigation accuracy for long transcripts (replaced offset estimation with backend `start_time` filter)

## [0.24.0] - 2026-02-11

### Added

#### Feature 021: Multi-Section Search

Search across video titles and descriptions alongside transcript segments, with stacked sectioned layout, parallel independent loading, and toggle checkboxes.

**Title & Description Search:**
- New `/search/titles` and `/search/descriptions` backend endpoints with ILIKE pattern matching
- Snippet generation (~200 chars centered around first match, word-boundary trimmed)
- `useSearchTitles` and `useSearchDescriptions` TanStack Query hooks
- `VideoSearchResult` component for title/description result cards with highlighted matches
- `SearchSection` reusable wrapper with header count display, loading spinner, and inline error with retry

**Search Type Toggles:**
- Functional checkboxes for Transcripts, Video Titles, and Descriptions
- At-least-one enforcement (last remaining checkbox becomes disabled)
- URL state persistence via `types=` parameter (comma-separated)
- Per-type ARIA announcement: "Found 3 title, 12 description, and 847 transcript matches"

**UI Polish:**
- Removed "Coming Soon" placeholders for Tags, Topics, Channels (handled by Videos page faceted filters)
- Updated search placeholder and hero text for multi-section context
- Result counts displayed on all three filter checkboxes
- Consistent `bg-slate-50` background matching other pages

### Changed
- Search page background aligned with AppShell (`bg-slate-50` instead of `bg-gray-50`)
- Section headings use `text-slate-900 font-bold` for consistent contrast
- Removed `dark:` color variants from search components to match app-wide light theme

### Fixed
- Generator return type in `tests/unit/utils/test_fuzzy.py` (mypy strict compliance)

## [0.23.0] - 2026-02-10

### Added

#### Feature 020: Video Classification Filters

Filter and browse videos by tags, topics, and categories with accessible UI components and fuzzy search suggestions.

**Tag Autocomplete (T029, T049b):**
- ARIA combobox pattern with role="combobox", aria-expanded, aria-autocomplete="list"
- Debounced search (300ms) using useTags hook
- Maximum tag limit validation (10 tags)
- Keyboard navigation (Arrow Up/Down, Enter, Escape, Tab, Home/End)
- Filter pills with remove buttons
- **Fuzzy "Did you mean?" suggestions** when no exact matches found
- Levenshtein distance algorithm for typo correction (max distance: 2)
- Backend returns up to 10 suggestions; frontend shows first 3 unselected

**Topic Combobox:**
- Hierarchical topic selection with parent/child relationships
- ARIA combobox with listbox pattern

**Category Dropdown:**
- YouTube's 32 predefined categories
- Simple select dropdown with ARIA attributes

**Backend Enhancements:**
- Rate limiting for tag autocomplete (50 req/min)
- Fuzzy suggestion query with length-based filtering for performance
- Database index on video_tags(tag) for fast autocomplete
- New `suggestions` field in TagListResponse schema

**New Utility Module:**
- `src/chronovista/utils/fuzzy.py` with `levenshtein_distance()` and `find_similar()`
- Modularized from language_commands.py for reuse across codebase

**Testing:**
- 24 unit tests for fuzzy matching utilities
- Frontend component tests with accessibility validation
- Error handling and retry button tests

### Technical
- 927 passing frontend tests
- mypy strict compliance (0 errors)
- WCAG 2.1 AA accessibility compliance

## [0.22.0] - 2026-02-09

### Added

#### Feature 019: Playlist Navigation & Discovery

Browse and navigate playlists with filtering, sorting, and video-to-playlist discovery.

**Playlist Browsing (User Story 1 - P1):**
- Paginated grid of playlists at `/playlists` route
- Filter tabs: All, YouTube-Linked, Local
- Sort dropdown: Title (A-Z/Z-A), Date Added (Newest/Oldest), Video Count (Most/Least)
- Infinite scroll with 25 playlists per page
- Loading skeleton, empty state, and error state with retry
- Privacy badge (Public/Private/Unlisted) and type badge (YouTube/Local)

**Playlist Details (User Story 2 - P2):**
- Playlist detail page at `/playlists/:playlistId`
- Header with title, description, video count, privacy, published date
- Description truncation with "Show more/less" toggle
- Ordered video list with position badges (#1, #2, etc.)
- Deleted video indicators (opacity + strikethrough)
- "View on YouTube" link for linked playlists
- Back navigation and 404 handling

**Video-to-Playlist Navigation (User Story 3 - P3):**
- "In Playlists" section on video detail page
- Clickable playlist chips linking to playlist details
- Conditional rendering (hidden when video is in no playlists)

**Backend:**
- `GET /videos/{video_id}/playlists` endpoint
- Sort parameters (`sort_by`, `sort_order`) added to playlist list endpoint

**Testing:**
- 140+ new tests for playlist components, hooks, and pages
- Fixed TypeScript errors in existing test files

## [0.21.0] - 2026-02-08

### Added

#### Feature 018: Transcript Search Page

Full-text search across all transcript segments with language filtering and infinite scroll.

**Search Features:**

- **Search Input**: Debounced text input (300ms) with 2-character minimum
- **Multi-Word Queries**: Implicit AND matching for multiple search terms
- **Infinite Scroll**: Load more results automatically as user scrolls
- **Result Highlighting**: Query terms highlighted in search results
- **Context Display**: Shows text before and after matching segments

**Language Filter:**

- **Available Languages Dropdown**: Shows all languages in full result set (not just loaded results)
- **Regional Variant Support**: Preserves BCP-47 regional codes (e.g., "en-US", "es-MX") for dialect context
- **Case-Insensitive Matching**: Language filter works regardless of case variations
- **Human-Readable Names**: Displays "English (US)" instead of raw "en-US" codes

**URL State Sync:**

- **Shareable URLs**: Query and language filter synced to URL parameters (`?q=search&language=en`)
- **Browser History**: Back/forward navigation restores search state
- **Bookmarkable**: Direct links to specific searches work correctly

**Accessibility (WCAG 2.1 AA):**

- Skip link to search results
- ARIA live region for search status announcements
- `aria-busy` on results region during loading
- Semantic landmark structure (header, main, complementary)
- Keyboard navigation support

**New Components:**

| Component | Path | Purpose |
|-----------|------|---------|
| `SearchPage` | `pages/SearchPage.tsx` | Main search container |
| `SearchInput` | `components/SearchInput.tsx` | Debounced search input |
| `SearchResultList` | `components/SearchResultList.tsx` | Infinite scroll results |
| `SearchResultCard` | `components/SearchResultCard.tsx` | Individual result display |
| `SearchFilters` | `components/SearchFilters.tsx` | Language filter panel |
| `SearchEmptyState` | `components/SearchEmptyState.tsx` | Initial/no-results states |
| `SearchErrorState` | `components/SearchErrorState.tsx` | Error display with retry |
| `SearchResultSkeleton` | `components/SearchResultSkeleton.tsx` | Loading skeleton |

**New Hook:**

| Hook | Purpose |
|------|---------|
| `useSearchSegments` | Infinite scroll search with TanStack Query |

**Backend Enhancements:**

- Added `available_languages` field to search API response
- Case-insensitive language filtering with `func.lower()`
- Optimized language extraction query for accurate dropdown population

### Fixed

- **Transcript Language Switching**: Video detail page now correctly switches between transcript languages
  - Backend: Added case-insensitive matching for BCP-47 language codes (RFC 5646 compliant)
  - Frontend: Fixed query parameter name mismatch (`language_code` → `language`)
- **Language Filter Dropdown**: Now shows only languages that actually exist in search results
- **Filter Panel Visibility**: Language filter panel remains visible even with 0 results

### Changed

- **Page Titles**: Browser tabs now show descriptive titles for easier navigation
  - `/videos` → "Videos - ChronoVista"
  - `/search` → "Search - ChronoVista"
  - `/channels` → "Channels - ChronoVista"

### Technical

- 706 passing frontend tests
- 4,302 passing backend tests
- mypy strict compliance (0 errors)
- TanStack Query v5 with `useInfiniteQuery` for search pagination

## [0.20.0] - 2026-02-06

### Added

#### Feature 017: Channel Navigation & Discovery

Frontend feature enabling users to browse channels, view channel details with subscription status and videos, and navigate from video detail to channel pages.

**User Story 1: Browse All Channels (MVP)**

- Channels list page at `/channels` route
- Channel cards displaying thumbnail, name, and video count (in database)
- Infinite scroll pagination with Intersection Observer
- Loading skeletons during data fetch
- Empty state when no channels exist
- Channels sorted by video count (descending, from API)

**User Story 2: View Channel Details**

- Channel detail page at `/channels/:channelId` route
- Channel header with thumbnail, name, description
- Metadata display: subscriber count, video count (from YouTube), country
- Subscription status badge ("Subscribed" / "Not Subscribed")
- Videos section with infinite scroll
- Graceful handling of missing metadata (placeholders, fallback text)
- 404 page for non-existent channels with navigation options

**User Story 3: Navigate from Video to Channel**

- Channel name in video detail is now a clickable link
- Hover state indicating clickability
- "Unknown Channel" fallback for null channels

**New Components:**

| Component | Path | Purpose |
|-----------|------|---------|
| `ChannelCard` | `components/ChannelCard.tsx` | Channel card for list display |
| `VideoGrid` | `components/VideoGrid.tsx` | Reusable video grid (extracted from VideoList) |
| `ChannelDetailPage` | `pages/ChannelDetailPage.tsx` | Channel detail view |

**New Hooks:**

| Hook | Purpose |
|------|---------|
| `useChannels` | Channels list with infinite scroll |
| `useChannelDetail` | Single channel fetch with 404 handling |
| `useChannelVideos` | Channel videos with infinite scroll |

**Infrastructure:**

- **TanStack Query**: Retry configuration (3 attempts, exponential backoff for 5xx/network errors)
- **Scroll Restoration**: Preserves position on back navigation via React Router
- **Reduced Motion**: CSS support for `prefers-reduced-motion` preference
- **WCAG 2.1 AA**: Contrast-compliant color tokens for subscription status
- **Browser Support**: Browserslist config for Chrome/Firefox/Edge 100+, Safari 15.4+

**Accessibility (WCAG 2.1 AA):**

- Keyboard navigation for all interactive elements
- ARIA labels on channel cards and navigation elements
- Focus management on page navigation
- Visible focus indicators
- Screen reader announcements for loading states

**Edge Cases Handled:**

- EC-001: Missing thumbnail → placeholder image
- EC-002: Missing description → "No description available"
- EC-003: Channel with 0 videos → empty state message
- EC-004: Missing metadata → hide unavailable fields
- EC-005: Non-existent channel → 404 page with navigation
- EC-006: Long channel names → truncation with ellipsis
- EC-007: Infinite scroll timeout → inline error with retry
- EC-008: Partial page load → independent retry for videos section

**Technical Details:**

- React Router v6 dynamic routes
- TanStack Query v5 with `useInfiniteQuery`
- Tailwind CSS 4.x with custom color tokens
- TypeScript strict mode (0 errors)
- 393 passing tests

## [0.19.0] - 2026-02-06

### Added

#### Feature 016: Video Detail Page with Transcript Display

A dedicated video detail page with comprehensive metadata display and multi-language transcript support.

**Video Detail Features:**

- **Browser Tab Title**: Shows "Channel Name - Video Title" for easy tab identification
- **Absolute Date Display**: Upload dates shown as "Jan 15, 2024" instead of relative "1 week ago"
- **Full Language Codes**: Transcript language selector shows full BCP-47 codes (e.g., "EN-gb" vs "EN") to distinguish variants
- **Video Metadata**: Title, channel, upload date, duration, view count, like count, description, tags
- **Watch on YouTube**: External link button with proper `target="_blank"` and `rel="noopener noreferrer"`
- **Back Navigation**: Consistent "Back to Videos" links

**Transcript Panel Features:**

- **Collapsible Panel**: Expand/collapse with CSS-only 200ms animation
- **Language Selector**: WAI-ARIA tabs pattern with keyboard navigation (Arrow keys, Home/End)
- **Quality Indicators**: Checkmark (✓) badge for manual/CC transcripts
- **View Mode Toggle**: Switch between Segments and Full Text views
- **Infinite Scroll**: Virtualized segments with 50 initial + 25 subsequent batch loading
- **Debounced Language Switch**: 150ms debounce with request cancellation

**Accessibility (WCAG 2.1 AA):**

- `prefers-reduced-motion` support for expand/collapse animation
- `aria-expanded`, `aria-controls` on toggle button
- `role="tablist"` and `role="tab"` for language selector
- `aria-live="polite"` announcements for language changes
- Visible focus indicators on all interactive elements

**New Components:**

| Component | Path | Purpose |
|-----------|------|---------|
| `VideoDetailPage` | `pages/VideoDetailPage.tsx` | Main detail page |
| `TranscriptPanel` | `components/transcript/TranscriptPanel.tsx` | Collapsible transcript container |
| `LanguageSelector` | `components/transcript/LanguageSelector.tsx` | Language tab selector |
| `ViewModeToggle` | `components/transcript/ViewModeToggle.tsx` | Segments/Full Text toggle |
| `TranscriptSegments` | `components/transcript/TranscriptSegments.tsx` | Virtualized segment list |
| `TranscriptFullText` | `components/transcript/TranscriptFullText.tsx` | Continuous prose view |

**New Hooks:**

| Hook | Purpose |
|------|---------|
| `useVideoDetail` | Fetch video metadata |
| `useTranscriptLanguages` | Fetch available transcript languages |
| `useTranscript` | Fetch full transcript text |
| `useTranscriptSegments` | Infinite scroll for transcript segments |
| `usePrefersReducedMotion` | Detect reduced motion preference |

**New Route:**

- `/videos/:videoId` - Video detail page with transcript panel

**Technical Details:**

- React Router v6 dynamic route with `useParams`
- TanStack Query v5 with `useInfiniteQuery` for segments
- `@tanstack/react-virtual` v3.10+ for windowed virtualization
- Design tokens extracted to `frontend/src/styles/tokens.ts`
- 255 passing tests (24 new tests for this feature)

## [0.18.0] - 2026-02-06

### Added

#### Feature 015: Navigation Shell & Application Layout

A persistent navigation shell with sidebar, header, and client-side routing for the React frontend.

**Navigation Features:**

- **Persistent Sidebar**: Left navigation bar visible on all pages with icons for Videos, Search, and Channels
- **Active State Highlighting**: Current page indicated with `bg-slate-800`, white text, and 3px blue left border
- **Client-Side Routing**: React Router v6 with `createBrowserRouter` for instant page transitions
- **Browser History Support**: Back/forward buttons work correctly; page refresh preserves route
- **Bookmarkable URLs**: Direct URL access to `/videos`, `/search`, `/channels`
- **404 Page**: Invalid routes show "Page Not Found" with link back to Videos
- **Root Redirect**: `/` redirects to `/videos`

**Responsive Design:**

| Breakpoint | Sidebar Width | Display |
|------------|---------------|---------|
| ≥1024px | 240px | Icons + labels |
| <1024px | 64px | Icons only + tooltips on hover |

**Accessibility (WCAG 2.1 AA):**

- `<nav aria-label="Main navigation">` landmark
- `aria-current="page"` on active nav item
- `aria-hidden="true"` on decorative icons
- 44×44px minimum touch targets
- Keyboard navigation (Tab/Shift+Tab)
- Visible focus ring (`ring-2 ring-blue-500`)

**Error Handling:**

- Error boundary wraps page content
- Fallback UI with error message, "Try Again" button, and link to `/videos`
- Navigation shell remains functional during page errors

**New Components:**

| Component | Path | Purpose |
|-----------|------|---------|
| `AppShell` | `components/layout/AppShell.tsx` | CSS Grid layout wrapper |
| `Sidebar` | `components/layout/Sidebar.tsx` | Navigation sidebar |
| `Header` | `components/layout/Header.tsx` | App header with "Chronovista" title |
| `NavItem` | `components/layout/NavItem.tsx` | Navigation link with active state |
| `ErrorBoundary` | `components/ErrorBoundary.tsx` | Error boundary with fallback UI |
| `VideoIcon` | `components/icons/VideoIcon.tsx` | SVG icon component |
| `SearchIcon` | `components/icons/SearchIcon.tsx` | SVG icon component |
| `ChannelIcon` | `components/icons/ChannelIcon.tsx` | SVG icon component |

**New Pages:**

| Page | Route | Status |
|------|-------|--------|
| Search | `/search` | Placeholder ("Coming Soon") |
| Channels | `/channels` | Placeholder ("Coming Soon") |
| NotFound | `/*` | 404 error page |

**Visual Design:**

- Sidebar: `bg-slate-900`
- Active nav: `bg-slate-800`, `text-white`, `border-l-[3px] border-blue-500`
- Inactive nav: `text-slate-400`, hover: `bg-slate-800/50`
- Header: `bg-white`, 64px height, `border-b border-slate-200`
- Content area: `bg-slate-50`

**Technical Details:**

- React Router v6.22.0 with `createBrowserRouter` API
- CSS Grid layout: `grid-cols-[auto_1fr]`
- `RouterProvider` wraps `QueryClientProvider`
- Route configuration in `frontend/src/router/index.tsx`
- Existing video list functionality preserved at `/videos`

## [0.17.0] - 2026-02-05

### Added

#### Feature 014: Frontend Foundation with Vite + React

A modern React-based web frontend for browsing your video library, built with clean separation patterns for future extraction.

**Tech Stack:**

| Technology | Version | Purpose |
|------------|---------|---------|
| Vite | 6.x | Build tool and dev server |
| React | 19.x | UI framework |
| TypeScript | 5.x | Type-safe JavaScript (strict mode) |
| Tailwind CSS | 4.x | Utility-first styling |
| TanStack Query | 5.x | Async state management |
| Orval | 7.x | OpenAPI to TypeScript client generation |

**New Makefile Targets:**

```bash
make dev            # Start both backend (8765) and frontend (8766)
make dev-backend    # Backend only
make dev-frontend   # Frontend only
make generate-api   # Regenerate TypeScript client from OpenAPI
```

**Key Features:**

- **Video List View**: Browse videos with infinite scroll pagination (25 items/page)
- **Auto-Generated Types**: TypeScript types from FastAPI's OpenAPI spec via Orval
- **State Components**: Loading skeletons, contextual error messages, empty state guidance
- **CORS Support**: Backend accepts requests from frontend dev server
- **Extractable Architecture**: `git subtree split -P frontend` produces standalone repo

**Frontend Structure:**

```
frontend/
├── src/
│   ├── api/          # API configuration
│   ├── components/   # VideoCard, LoadingState, ErrorState, EmptyState
│   ├── hooks/        # useVideos with infinite scroll
│   ├── pages/        # HomePage
│   └── types/        # TypeScript interfaces
├── vite.config.ts    # Vite + Tailwind v4 plugin
└── orval.config.ts   # API client generation
```

**Environment Variables:**

| Variable | Default | Description |
|----------|---------|-------------|
| `CHRONOVISTA_API_PORT` | 8765 | Backend API port |
| `CHRONOVISTA_FRONTEND_PORT` | 8766 | Frontend dev server port |
| `VITE_API_BASE_URL` | `http://localhost:8765/api/v1` | API base URL for frontend |

**Prerequisites:**

- Node.js 22.x LTS or 20.x LTS (22.x recommended for Orval compatibility)
- npm 10.x or higher

**Quick Start:**

```bash
cd frontend && npm install
make dev              # Starts both servers
open http://localhost:8766
```

See [`frontend/README.md`](https://github.com/aucontraire/chronovista/blob/master/frontend/README.md) for detailed documentation.

## [0.16.0] - 2026-02-05

### Added

#### Feature 013: RFC 7807 API Response Standardization

**BREAKING CHANGE**: All API error responses now use the RFC 7807 Problem Details format.

This feature standardizes error responses across all API endpoints, providing a consistent, machine-readable format that enables better error handling and debugging.

**Key Changes:**

| Aspect | Before | After |
|--------|--------|-------|
| Content-Type | `application/json` | `application/problem+json` |
| Response Structure | Custom nested format | RFC 7807 flat structure |
| Request Correlation | None | `X-Request-ID` header |

**New Error Response Format:**

```json
{
  "type": "https://api.chronovista.com/errors/NOT_FOUND",
  "title": "Resource Not Found",
  "status": 404,
  "detail": "Video 'xyz' not found",
  "instance": "/api/v1/videos/xyz",
  "code": "NOT_FOUND",
  "request_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

**Request ID Correlation:**

- Every response includes an `X-Request-ID` header
- Clients can provide their own correlation ID (echoed in response)
- Server generates UUID v4 if no client ID provided
- Request ID included in both headers and error response body

**Supported Error Codes:**

- `NOT_FOUND` (404)
- `BAD_REQUEST` (400)
- `VALIDATION_ERROR` (422) - includes field-level `errors` array
- `NOT_AUTHENTICATED` (401)
- `NOT_AUTHORIZED` (403)
- `CONFLICT` (409)
- `RATE_LIMITED` (429) - includes `Retry-After` header
- `INTERNAL_ERROR` (500)
- `DATABASE_ERROR` (500)
- `EXTERNAL_SERVICE_ERROR` (502)
- `SERVICE_UNAVAILABLE` (503)

**Migration Required:**

Clients must update error parsing logic. See [Migration Guide](https://github.com/aucontraire/chronovista/blob/master/docs/api/rfc7807-migration.md) for before/after examples and client integration snippets.

**Documentation:**

- [API Error Responses](https://github.com/aucontraire/chronovista/blob/master/docs/api/error-responses.md) - Complete RFC 7807 reference
- [Migration Guide](https://github.com/aucontraire/chronovista/blob/master/docs/api/rfc7807-migration.md) - Client migration guide

## [0.15.0] - 2026-02-05

### Added

#### Feature 012: Content Classification APIs

REST API endpoints for browsing YouTube categories and video tags, completing the "classification trifecta" alongside Topics (Feature 011).

**6 New API Endpoints:**

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/v1/categories` | GET | List categories sorted by video count |
| `/api/v1/categories/{category_id}` | GET | Get category details |
| `/api/v1/categories/{category_id}/videos` | GET | List videos in category |
| `/api/v1/tags` | GET | List tags sorted by video count |
| `/api/v1/tags/{tag}` | GET | Get tag details |
| `/api/v1/tags/{tag}/videos` | GET | List videos with tag |

**Key Features:**

- **Categories**: YouTube's 32 predefined content categories (Music, Gaming, Education, etc.)
- **Tags**: 139,763 unique creator-defined keywords
- **Sorting**: Categories and tags sorted by video_count descending
- **Pagination**: Standard limit (1-100) and offset parameters
- **URL Encoding**: Tags with special characters supported (spaces, hashtags)
- **Consistent Errors**: 404 for invalid IDs, 422 for validation errors

**Example Usage:**

```bash
# List top categories
curl http://localhost:8000/api/v1/categories

# Get videos in Music category
curl http://localhost:8000/api/v1/categories/10/videos

# List popular tags
curl http://localhost:8000/api/v1/tags

# Get videos with a specific tag (URL-encoded space)
curl "http://localhost:8000/api/v1/tags/hip%20hop/videos"
```

**Technical Details:**

- 33 new integration tests (13 category + 20 tag tests)
- Pydantic V2 response schemas with strict validation
- mypy strict compliance (0 errors)
- Video listings exclude deleted videos and sort by upload_date descending

## [0.14.0] - 2026-02-04

### Added
- REST API endpoints for channels: list, detail, videos-by-channel (`/api/v1/channels`)
- REST API endpoints for playlists: list, detail, videos-by-playlist (`/api/v1/playlists`)
- REST API endpoints for topics: list, detail, videos-by-topic (`/api/v1/topics`)
- Standardized error handling with ErrorCode enum and centralized exception handlers
- Support for topic IDs with slashes (e.g., `/m/098wr`) using path converter

### Changed
- Retrofitted existing F010 endpoints (videos, transcripts, search, preferences, sync) to use typed exceptions
- All 20 API endpoints now return consistent ErrorResponse format

### Fixed
- Topic IDs containing slashes now work correctly in URL paths
- Removed orphaned YouTube category IDs from topic_categories table (they bedithg in video_categories)

## [0.13.0] - 2026-02-03

### Added

#### Feature 010: FastAPI REST API Foundation

A complete RESTful API server for programmatic access to chronovista data.

**New CLI Command: `api start`**

Start the REST API server:

```bash
chronovista api start                # Start on default port 8000
chronovista api start --port 8765    # Custom port
chronovista api start --reload       # Development mode
```

**11 API Endpoints:**

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/v1/health` | GET | Health check (no auth required) |
| `/api/v1/videos` | GET | List videos with pagination and filtering |
| `/api/v1/videos/{video_id}` | GET | Get video details |
| `/api/v1/videos/{video_id}/transcript/languages` | GET | List available transcript languages |
| `/api/v1/videos/{video_id}/transcript` | GET | Get full transcript |
| `/api/v1/videos/{video_id}/transcript/segments` | GET | Get transcript segments (paginated) |
| `/api/v1/search/segments` | GET | Full-text search across transcripts |
| `/api/v1/preferences/languages` | GET | Get language preferences |
| `/api/v1/preferences/languages` | PUT | Update language preferences |
| `/api/v1/sync/{operation}` | POST | Trigger sync operation |
| `/api/v1/sync/status` | GET | Get sync status |

**Key Features:**

- **Shared Authentication**: API uses CLI's OAuth tokens - authenticate once with `chronovista auth login`
- **Interactive Documentation**: Swagger UI at `/docs`, ReDoc at `/redoc`
- **OpenAPI Specification**: Available at `/openapi.json`
- **Full-text Search**: Search across all transcripts with before/after context
- **Pagination**: All list endpoints support `limit` and `offset` parameters
- **CORS Support**: Configurable for frontend development

**Technical Details:**

- FastAPI with async SQLAlchemy integration
- Pydantic V2 response schemas with strict validation
- Token-based auth via CLI OAuth cache
- Comprehensive error handling with standard error schema
- 207 integration tests for API endpoints

## [0.11.0] - 2026-01-29

### Added

#### Feature 008: Transcript Segment Table

Added a dedicated `transcript_segments` table for precise timestamp-based transcript queries and navigation.

**Database Changes:**

- **New Table**: `transcript_segments` with columns:
  - `id` (BIGINT, primary key)
  - `video_id` (VARCHAR(20), FK to video_transcripts)
  - `language_code` (VARCHAR(20), FK to video_transcripts)
  - `text` (TEXT): Segment text content
  - `start_time` (FLOAT): Segment start time in seconds
  - `duration` (FLOAT): Segment duration in seconds
  - `end_time` (FLOAT): Computed end time for range queries
  - `sequence_number` (INTEGER): Order within transcript
  - `has_correction` (BOOLEAN): Indicates manual corrections
- **Performance Indexes**:
  - Composite index on `(video_id, language_code, start_time)` for timestamp lookups
  - Index on `end_time` for range queries
- **Backfill Migration**: Automatically populates segments from existing `raw_transcript_data`

**New CLI Commands: Timestamp-Based Queries**

Query transcript segments by timestamp to find what was said at specific moments:

```bash
# Get segment at specific timestamp
chronovista transcript segment VIDEO_ID 5:00
chronovista transcript segment VIDEO_ID 5:00 --format json

# Get context around timestamp (default: 30s window)
chronovista transcript context VIDEO_ID 5:00
chronovista transcript context VIDEO_ID 5:00 --window 60

# Get segments in time range
chronovista transcript range VIDEO_ID 1:00 5:00
chronovista transcript range VIDEO_ID 0:00 10:00 --format srt
```

**Technical Details:**

- Segments auto-created when syncing transcripts via `sync transcripts` command
- Repository-level integration: `VideoTranscriptRepository.create_or_update()` automatically creates segments from `raw_transcript_data`
- Idempotent segment creation: existing segments deleted before inserting new ones
- Supports flexible timestamp formats: `MM:SS`, `HH:MM:SS`, `MM:SS.ms`, or raw seconds

#### Feature 007: Transcript Timestamp Preservation

Persist raw transcript data with timestamps to enable future timestamp-based navigation features.

**Database Changes:**

- **5 New Columns** on `video_transcripts` table:
  - `raw_transcript_data` (JSONB): Complete API response with timestamps and segments
  - `has_timestamps` (BOOLEAN, default true): Quick filter for timestamp availability
  - `segment_count` (INTEGER): Number of transcript segments
  - `total_duration` (FLOAT): Total transcript duration in seconds
  - `source` (VARCHAR(50)): Transcript source identifier (youtube_transcript_api, manual_upload, etc.)
- **4 Performance Indexes**:
  - Partial index on `has_timestamps` for fast filtering
  - B-tree indexes on `segment_count`, `total_duration`, `source`

**New CLI Command: `sync transcripts`**

Download and store transcripts for videos in your database:

```bash
# Sync transcripts for all videos without transcripts
chronovista sync transcripts

# Sync specific video(s)
chronovista sync transcripts --video-id VIDEO_ID
chronovista sync transcripts --video-id ID1 --video-id ID2

# Preview without downloading
chronovista sync transcripts --dry-run

# Limit number of videos processed
chronovista sync transcripts --limit 50

# Specify language preference (fallback to available)
chronovista sync transcripts --language es --language en

# Force re-download existing transcripts
chronovista sync transcripts --force
```

**Technical Details:**

- Transcripts stored with full timestamp data for each segment
- Automatic language fallback when preferred language unavailable
- Integration with youtube-transcript-api v1.2.2+
- Feature 007 data populated via `VideoTranscriptRepository.create_or_update()`

#### Feature 006: Dependency Injection Container

Introduced a centralized Dependency Injection (DI) Container for managing service and repository lifecycles across the application.

**Key Changes:**

- **DI Container** (`src/chronovista/container.py`): Centralized management of service and repository instances
- **Factory Methods**: 10 repository types with transient instance creation:
  - `CategoryRepository`, `ChannelRepository`, `PlaylistMembershipRepository`
  - `PlaylistRepository`, `SubscriptionRepository`, `TagRepository`
  - `TopicRepository`, `TranscriptRepository`, `VideoRepository`, `VideoTagRepository`
- **Singleton Services**: `YouTubeService` and `TranscriptService` via `@cached_property` for efficient reuse
- **Wired Factory Methods**: Automatic dependency injection for:
  - `EnrichmentService` (with YouTubeService dependency)
  - `TopicSeeder` (with TopicRepository dependency)
  - `CategorySeeder` (with CategoryRepository dependency)
- **Request Scoping**: Support for future API layer with `RequestContext`, `request_scope()`, and `request_context` context variable
- **Test Isolation**: Container reset functionality via `reset()` method for clean test state
- **Comprehensive Tests**: 34 unit tests covering all container functionality
- **Test Fixtures**: Mock injection support with `mock_youtube_service` and `container_reset` fixtures

#### Feature 005: Playlist ID Consolidation

Consolidated playlist identification into a single `playlist_id` field that serves as the canonical identifier for all playlists.

**Key Changes:**

- **Single Source of Truth**: `playlist_id` now supports all playlist types:
  - YouTube IDs (PL prefix, 30-50 chars) e.g., `PLabcdefghijSyntheticPlaylistTail0`
  - Internal IDs (int_ prefix, 36 chars) e.g., `int_5d41402abc4b2a76b9719d911017c592`
  - System playlists (LL, WL, HL) for Liked, Watch Later, History
- **Simplified Architecture**: Removed redundant columns:
  - `youtube_id` - consolidated into `playlist_id`
  - `link_status` - now derived from `playlist_id` prefix
  - `unresolvable_reason` - feature removed
- **ID-Based Import**: Playlists from Google Takeout are now imported by unique YouTube ID (not deduplicated by title)
- **Enhanced Takeout Parsing**: Now extracts additional metadata from `playlists.csv`:
  - `Playlist Create Timestamp` → `published_at`
  - `Playlist Visibility` → `privacy_status`

**Playlist Commands:**

- `chronovista playlist list`: Show all playlists with link status (derived from ID prefix)
- `chronovista playlist list --linked`: Show only YouTube-linked playlists (PL/LL/WL/HL prefix)
- `chronovista playlist list --unlinked`: Show only internal playlists (int_ prefix)
- `chronovista playlist show <playlist_id>`: Show detailed playlist information

**Technical Details:**

- Link status determined by `playlist_id` prefix (PL/LL/WL/HL = linked, int_ = unlinked)
- Database migration expands `playlist_id` from VARCHAR(36) to VARCHAR(50)
- All playlists imported with unique IDs - no title-based deduplication

### Changed

- Refactored `enrich.py` CLI commands to use container pattern for service instantiation
- Refactored `sync_commands.py` to use container (removed module-level instantiation anti-pattern)
- Refactored `seed.py` CLI commands to use container pattern for seeder instantiation
- Updated `repositories/__init__.py` to export `PlaylistMembershipRepository`
- Refactored CLI commands to use sync command framework with SyncResult and transformers
- Added ABC interfaces for service layer

### Removed

- Module-level repository instantiation from `sync_commands.py`
- Direct 8-dependency manual wiring in CLI commands (replaced with container pattern)

### Fixed

- Removed unused imports in CLI commands (ChannelEnrichmentError, ErrorCategory, display_error_panel, etc.)
- Fixed import sorting with isort

## [0.10.0] - 2026-01-27

### Added
- **Feature 007: Transcript Timestamp Preservation**
  - 5 new columns on `video_transcripts` table:
    - `raw_transcript_data` (JSONB): Complete API response with timestamps
    - `has_timestamps` (BOOLEAN): Quick filter for timestamp availability
    - `segment_count` (INTEGER): Number of transcript segments
    - `total_duration` (FLOAT): Total transcript duration in seconds
    - `source` (VARCHAR): Transcript source identifier
  - 4 performance indexes for metadata queries
- **New CLI Command: `sync transcripts`**
  - Download transcripts for videos in your database
  - Options: `--video-id`, `--language`, `--limit`, `--force`, `--dry-run`
  - Automatic language fallback when preferred language unavailable
  - Full timestamp data preserved in JSONB format

### Technical
- Repository `create_or_update` method for idempotent transcript storage
- Performance-tested for 10,000+ transcripts (<2.5s query response)

## [0.8.0] - 2026-01-21

### Added
- Playlist ID Consolidation: `playlist_id` is now the single source of truth
  - YouTube IDs (PL prefix, 30-50 chars)
  - Internal IDs (int_ prefix, 36 chars)
  - System playlists (LL, WL, HL)
- Enhanced Takeout parsing extracts additional metadata from playlists.csv
- ID-based playlist import (no title-based deduplication)
- ABC interfaces for service layer
- Sync command framework with SyncResult and transformers

### Changed
- Refactored CLI commands to use sync command framework
- Link status now derived from `playlist_id` prefix

### Removed
- `youtube_id` column (consolidated into `playlist_id`)
- `link_status` column (now derived from prefix)
- `unresolvable_reason` column (feature removed)
- `PlaylistLinkStatus` enum

## [0.7.0] - 2026-01-16

### Added
- Channel data integrity improvements
- Type-safe repository operations
- Comprehensive channel enrichment

## [0.6.0] - 2026-01-07

### Added
- Google Takeout database seeding
- Playlist membership seeding with position tracking
- Video recovery from historical takeouts

## [0.5.0] - 2025-12-15

### Added
- Topic analytics with 17 specialized commands
- Graph visualization export (DOT/JSON)
- Interactive CLI components

## [0.1.0] - 2025-10-01

### Added
- Initial release
- CLI interface with Typer
- YouTube Data API integration
- Google Takeout import and processing
- Multi-language transcript support
- PostgreSQL database with async SQLAlchemy
- Comprehensive test suite (90%+ coverage)
- Pydantic V2 models with strict validation
- Rate-limited API client with retry logic

### Technical
- Layered architecture (CLI, Service, Repository, Database)
- Async-first design
- mypy strict mode compliance
- Factory-based test data generation
- Docker-based development database

