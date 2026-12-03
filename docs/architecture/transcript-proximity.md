# Transcript proximity

A record of **where two entities are discussed close together** in a transcript: the video, the
transcript language, the two passages, and how many seconds apart they are. It exists so a person
reviewing the knowledge graph can find, and then open, the moments where two entities come up together,
especially associations that the imported Wikidata/DBpedia relationships don't have.

Proximity **surfaces evidence; it does not infer relationships.** It never decides that two entities are
related, and it never writes to the relationship-candidate queue. A human reads the passages and gives
them meaning. The evidence panel reads it (since Feature 118: see
[Discussion passages](#discussion-passages-what-the-evidence-panel-shows) below), the connection
explorer's Explore view draws it as a graph layer (since Feature 123: see
[The graph layer](#the-graph-layer-transcript-partners-in-explore) below), and the candidate queue reads
it through its own threshold (see the end of this page).

## Why proximity, not plain co-occurrence

Two entities appearing somewhere in the same transcript says little: in a long conversation almost
everything co-occurs with everything. What carries information is **closeness in time**. Two entities
mentioned within a few seconds of each other are being discussed together; two mentioned twenty minutes
apart are probably not. Proximity therefore records each close co-mention with its gap, so a consumer
can ask "within 15 seconds?" as easily as "within two minutes?".

## What a record is

One row of `entity_pair_proximity` (see the [schema reference](../reference/schema.md), group
*Transcript Proximity*) is one **close co-mention**:

- the entity pair, stored in canonical order (`entity_a_id < entity_b_id`);
- the `video_id` and `language_code`;
- the two transcript segments (`segment_a_id`, `segment_b_id`), so the passages can be shown; and
- `gap_seconds`, the distance between the two segments' **start** times.

Records are kept for every co-mention up to **120 seconds** apart. Narrower windows are filters at read
time: a co-mention is *within* a window `w` when the two mentions are in the same video and the same
transcript language and `gap_seconds ≤ w` (inclusive). A mention that spans two segments is positioned
by the segment where it starts.

**There is no eligibility threshold.** A pair close together in a single video is measured. (An earlier
design measured only pairs sharing at least five videos, which left most rarely discussed entities with
no proximity at all, and those are often the associations worth finding.)

## Which mentions count: one rule, shared with the evidence panel

Proximity and the evidence panel must count **the same mentions**, or a reviewer would open passages
the numbers never counted, or count passages they can't open. Both use one rule,
`positioned_transcript_mention_qualifies`. A mention counts when it:

- comes from a transcript and is anchored to a segment (a manual video-level tag has no position);
- is not a `manual` assertion;
- is *real*: its text matches one of the entity's **visible names** (its canonical name or an alias),
  or it was recovered from a known speech-recognition error (`asr_match`), or it is a name the speaker
  stumbled over (*"Quade uh Marlowe"*) whose kinds of stumble are admitted ([how](entity-name-matching.md#disfluency-tolerant-matching)); and
- is not excluded: a manual "not about this" exclusion of the entity for that video removes it.

Each end of a pair is checked separately. A single-source guard (a test in
`tests/unit/architecture/`) fails if either surface stops using the shared rule.

## The language-scoping invariant

One video can carry several transcripts, one per language, and they transcribe the **same audio**,
so their timestamps are aligned. Pairing a mention in one language with a mention in another would
therefore **fabricate the strongest possible signal (a gap near zero) out of nothing**.

So the two mentions of a record must be in the **same transcript language**. This is a non-negotiable
correctness invariant held by a **mutation-verified guard**: removing the clause makes a multilingual
fixture produce cross-language records, and the guard test fails.

## Scopes and freshness

Proximity is computed per **scope**: one `(video, language)` transcript. The scope is the unit of work.
It is recomputed as a whole, and its records and its state change together in one transaction, so a
reader never sees a half-updated scope.

Each scope has a state in `proximity_scope_states`:

| State | Meaning |
|---|---|
| **not computed** | never computed yet |
| **current** | computed from the scope's latest transcript and mentions under the current rules (possibly with **zero** records, which is a real answer, not a missing one) |
| **stale** | the transcript, its mentions, or an entity's names changed since it was computed |

A scope is current when its `computed_revision` equals its `revision` and it was computed under the
current rules version. The version carries the admitted stumble kinds (for example `122.0+filler`), so a
release that admits or revokes a kind marks every scope stale without anyone bumping it by hand. **"Not computed" and "zero records" are different answers**, and consumers can
tell them apart.

### What makes a scope stale

Every change that could alter which mentions count, or where they are, marks the affected scopes
stale **in the same transaction as the change** (so a change that fails to commit marks nothing):

| Change | Scopes marked |
|---|---|
| Entity scan writes or removes transcript mentions | the scanned `(video, language)` |
| Batch correction that tags an entity; reverting one | the corrected `(video, language)` |
| Transcript download or re-download | the downloaded `(video, language)` |
| Whitespace normalization of a transcript | every language of the video |
| "Not about this?" exclusion, restore, or undoing either | every language of the video (exclusions have no language) |
| Alias added, renamed, or removed; canonical name changed; undoing a rename or alias removal; a tag linked to an existing entity | every scope the entity appears in |

A name or alias change matters even when no mention row changes. Removing an alias leaves its mentions
in place, but their text is no longer a visible name, so they stop counting; a stumble spoken as that
alias counts by its record rather than its text, so the removal turns it back into a plain row too. Deleting an entity, video,
or segment needs no hook: the database cascades remove the records with them.

The set of call sites is pinned by a guard test, so adding or removing an invalidation call fails the
build and forces a review. (A guard can only count calls that exist: a new code path that changes
mentions and forgets to call it is caught by review and by the per-producer behavioral tests, not by
the count.)

### The recompute worker

The API process runs a **background worker** that recomputes stale scopes automatically: typically
within seconds of a change when nothing else is pending. Stale scopes are processed oldest first, so a
large backlog (a first deploy's full build, or an entity rename touching thousands of scopes) delays
newer changes until it clears, and nothing is recomputed while the API is stopped. On a first deploy
the worker creates a state row for every transcript and builds them all, without pausing between
batches (measured at production scale: about six minutes). Its state is reported by `/health`
(`proximity_worker`: `running`, `stopped`, `crashed`, or `disabled`, plus `last_cycle_at`).

If a scope fails to compute, the failure is recorded and retried later, waiting 30 s, then 60 s, then
120 s, and so on, up to an hour. After three attempts it is reported as **failing**, but it keeps being
retried. One failing scope never holds up the others. Brief database contention (a lock or deadlock)
is retried immediately and is not counted as a failure.

## Reading it

The repository offers these reads for consumers (internal methods; the evidence panel and the graph
layer expose them through the API):

- **Scope states**: the state of each transcript scope of some videos.
- **Pair summaries**: for each pair, in one consistent read:
    - `videos_within_15/30/60/120`: how many **distinct videos** have a co-mention within each window;
    - `segment_pairs_within_15/30/60/120`: how many **segment pairs** do. This is mention density, not
      the number of separate discussions; a second transcript language of the same video adds to it,
      but not to the video count;
    - `min_gap_seconds`: the closest the two ever come; and
    - `complete`: `true` only if every scope that could contribute to the pair is current. Otherwise
      the numbers may still change.
- **Records for a pair**: each close co-mention within a window, closest first, with the video,
  language, and both segments, so the passages can be opened.
- **Partners of an entity** (Feature 123): for one entity, every partner with its closest gap per
  video, and the state of every scope the entity appears in. The graph layer reads it (below).

## Discussion passages: what the evidence panel shows

The connection explorer's evidence panel turns a pair's records into **discussion passages** a person can
read (`GET /api/v1/graph/connect/passages`, Feature 118). It is built from the records themselves, so
the videos it lists are, by construction, exactly the videos proximity reports for that pair and
window. Agreement is a property of the design, not a hope two implementations share. A production
sample of 55 pairs (the densest, single-video pairs, multi-language pairs and random pairs) at all four
windows agreed in every case.

### From records to passages

The reviewer picks a **window**: 15, 30, 60 or 120 seconds, default 30. Every record within it is a
co-mention, and each co-mention gets a time **interval**: from the earlier of the two mentions' starts
to the later of their ends. A name split across a segment boundary ends in its end segment. Only
mentions that pass the shared rule give an end. The same entity can carry a rejected mention in the
same segment, and that must never stretch a passage.

The **passage rule** (version `118.0`) then works in two steps:

1. **Chaining, within one video and language.** Co-mentions are taken in time order. A co-mention joins
   the current passage when its start is at most one window after the latest end of the passage so far;
   otherwise it starts a new passage. So dense back-and-forth within a stretch is **one** passage, and two
   discussions ten minutes apart are **two**. Chaining has a documented consequence: a sustained
   conversation whose co-mentions keep arriving within the window becomes one long passage. That is
   intended. A passage is a stretch of nearby co-mentions, **not** a topic boundary: the rule says
   nothing about what was said.
2. **Grouping across languages, within one video.** A video with transcripts in several languages has
   the same discussion once per language. Passages of different languages whose time ranges overlap
   (one starts before the other ends) form one **grouped discussion passage**, transitively. When one
   language splits a discussion where another does not, all three passages still land in one group.
   Ranges that merely touch do not group.

The grouped discussion passage is the unit the panel counts. A translation never adds to a count, and
no count depends on which page is open, which language leads, or the order the two entities are given in.

### What a passage shows

- Its time range and how many co-mentions it holds.
- The **closest** co-mention's segments, with both names highlighted, and the segment after each mention
  dimmed as reading context. At most six segments, however long the passage.
- A link that opens the video with the player at that moment.
- The passage's other co-mentions as timestamps only.
- A **"Several names in one segment"** marker when the closest co-mention sits in one segment naming
  three or more library entities (a credits line or a panel introduction). Proximity knows this already:
  every pair of qualifying entities in one segment has a zero-gap record there. The marker never removes
  or discounts a passage.

Which language variant shows first follows the reviewer's language preferences (fluent, then learning,
then priority; `es-MX` matches `es`), and falls back to the closest co-mention. Without an established
identity the panel still works, closest first.

### Videos spoken farther apart

A video where both entities are spoken (qualifying mentions in the **same** transcript language) but
never within the window is not a passage video. It is reported as a separate count ("plus 9 videos where
both are spoken farther apart"), and can be listed nearest-first with the closest moment, so a false match
far from the other entity can still be audited (`/graph/connect/passages/farther`).

### Honest state

The panel reports the freshness of every transcript a pair's evidence depends on (the same set
`complete` is judged by, above):

- **Updating**: some transcripts are pending (stale, never computed, or retrying with fewer than three
  failures). The counts are shown but may change, and the panel refreshes itself until none is pending.
- **Could not be computed**: some transcripts are **failing** exactly as `proximity status` reports them
  (failed three or more times under the current rule). They are listed by video and language, never
  described as updating; `chronovista proximity retry-failed` retries them.

When there is no passage at all, the panel says which of these it is, in this order: still computing;
not spoken together in any transcript (naming a tag, title or description basis when there is one); or
no passage within the chosen window.

### How it reads, and why that way

Each request reads in one read-only snapshot (`REPEATABLE READ`), because the worker replaces scopes
while the panel reads and a count must come from the same moment as its rows. The co-mentions come from
two set-based statements: the records in the window, then the qualifying mention ends for just the
segments those records reference. Chaining and grouping then run in Python
(`proximity_service.chain_passages` and `group_across_languages`, where the rule is documented).

A single statement joining the records to the qualifying mentions was tried first and measured on
production. Postgres estimates the visible-name match (`lower(unaccent(text)) = name`) at one row, plans
nested loops on that estimate, and re-evaluates the whole mention set per record: up to 39 seconds for a
dense pair. The two-statement read takes about one second for the densest pair in the library.

## The graph layer: transcript partners in Explore

The panel answers "where are these two discussed together?" for a pair you already have. The graph
layer (Feature 123) is the step before it: finding the pair. In the connection explorer's Explore
view, it draws an edge from each explored entity to every **transcript partner** that passes the
display settings, labelled with its number of **supporting videos**: the distinct videos in which the
pair has at least one co-mention within the window. How to use it is in
[Find transcript associations in Explore](../user-guide/connection-explorer.md#find-transcript-associations-in-explore).

### Why it replaced the same-video edge

Before this layer, Explore's only transcript edge was `CO_OCCURS_TRANSCRIPT`, "co-occurs in
transcripts". It was a different measurement, and showing both would have put two transcript edges
with two meanings on one pair.

- **It ignored time.** It linked two entities mentioned anywhere in two or more shared videos. A pair
  discussed together in one video never appeared, and a pair named twenty minutes apart in two long
  conversations did.
- **It ignored the evidence rule.** It counted every transcript mention row, where proximity counts
  only mentions that
  [pass the shared rule](#which-mentions-count-one-rule-shared-with-the-evidence-panel).
- **It was a snapshot.** It was computed at the last graph export, while the panel reads the live
  library. The two could disagree about the same pair, and nothing said which was right.
- **The cap dropped it first.** When an entity had more neighbours than the cap, co-occurrence went
  before imported relationships and categories, so the layer being explored was the one that
  disappeared for the busiest entities.

The difference is large. On one data state on 2026-12-02, the busiest entity had 1,597 partners by the
old edge and 1,313 by proximity at 30 s, with 1,211 in both. Every difference was attributed: 102
partners appear only in proximity because the old edge needed two shared videos, and 386 appear only in
the old edge because the two were never mentioned within 30 s. For an entity at the median partner
count, the old edge had 83 partners and proximity at 30 s had 13. No difference was left unexplained.

Connect mode, which finds paths between two entities, still uses the old edge, because the graph export
still produces it and proximity has no paths yet. It is labelled *"mentioned in the same videos"* there,
so it is not read as proximity.

### How the layer is assembled

Proximity lives in Postgres and the rest of Explore lives in the exported Neo4j graph, so the server
merges them in one request (`ConnectionService._with_proximity`). The proximity read runs in a
`REPEATABLE READ READ ONLY` snapshot, as the panel's does, so every count comes from one moment.

For each explored seed, `proximity_service.entity_partners` applies the settings in a fixed order:
partners at the window, then live entities only (merged and deprecated entities are never drawn), then
the supporting-video range, the relationship filter and the review toggle, then the order, then the
cap. The order is by supporting videos, highest first, with ties broken by closest gap, then
case-insensitive name, then entity id. It is labelled as video recurrence, never as relevance. The
companion endpoint, `GET /graph/proximity/partners`, pages through the same list with the same function,
so its first page is exactly what the graph draws.

**Separate quotas.** The partners are read first. Each seed then gets up to `proximity_limit` partners
(60 by default), and the graph's own layers keep their `limit` and order within the rest of the
ceiling. Room is reserved only for partners that exist. If the union would pass the ceiling, the
proximity quota shrinks first, down to a floor of at most `min(proximity_limit, limit)`. This keeps
both promises: imported context never crowds out the transcript layer, and transcript settings never
remove imported context. The layer's own matched and shown counts are reported per seed, because the
subgraph's `total_available` describes the whole graph.

**Expansions split their room.** Expanding a node is a request with its own `ceiling`: the room the graph
had left when the node was expanded, and never less than 60. With the layer on, the browser sends half
of that room as `limit` and half as `proximity_limit` (`expansionSplit` in `useNeighborhood.ts`). Without
the split, an expansion near the 250-node ceiling would get no transcript partners at all: its `ceiling`
and the default `limit` are both 60, so imported context keeps its whole limit, no room is left to
reserve, and the proximity floor falls to zero. The layer being explored would vanish exactly where the
graph is busiest, which is the failure the separate quotas exist to prevent. The price is that an
expansion with the layer on brings at most half its room in imported context.

**One edge per pair.** A pair is drawn as one undirected `PROXIMITY` edge, with its entities in
canonical order (smaller id first), whichever of them was explored and however many were. Its count
is the pair's, which is the same from either side.

**Partners missing from the export.** A partner that is in the graph reuses its node key, or it would be
drawn twice. One that is not gets the key `entity:<uuid>`, with its name and type from the library. The
export holds every grounded active entity plus every entity in a pair sharing two or more videos, so a
partner is missing for one of two reasons: it has no Wikidata grounding and was never in such a pair,
or it was created after the last export. On 2026-12-02, 83 of the 2,098 entities with proximity records
(4.0%) had no grounding, which bounds the first cause. A seed missing from the graph but live in the
library is served its partners alone, instead of the 404 Explore gives without the layer.

Proximity is read for the seeds only, not for nodes reached at radius 2. Expanding a node is its own
request, seeded on that node, as before.

### Why the graph and the panel agree

The graph reads every partner of an entity at once, and the panel reads one pair's passages, so they
are two reads by necessity. Invariant
[P4](invariants.md#p4-the-graph-edge-and-the-evidence-panel-agree-about-a-pair) keeps them one
behaviour: for any pair and window they report the same qualifying videos, video count, closest gap and
pending state.

The two reads can differ only where a stored record no longer counts: one of its anchor mentions was
excluded, corrected away or lost its visible name. One keep rule decides that,
`_qualifying_anchors`: a record counts while both of its anchor segments still hold a qualifying
mention. The panel executes it, and the graph's per-entity read joins it in SQL. "Updating" is decided
by one helper, `_scope_health`, for both.

The graph applies the keep rule only to records in scopes that are pending, failing or never computed.
In a current scope it keeps every record, because every write that changes mentions, exclusions or
visible names marks its scopes stale first (invariant P1). So P4 holds while P1 holds. This was the
owner's decision, for a measured reason: on 2026-12-02, re-checking every record for the busiest entity
(1,630 partners and 546,689 records at 120 s) took a median of 5,339 ms; counting current scopes from
stored records took 678 ms. A write that skipped P1 would make proximity itself wrong, and the two
views could then differ for that scope.

Feature 117's per-entity read counted stored records without the keep rule, so while a scope was
pending the graph and the panel could disagree. P4's guards are integration tests on fixtures in
exactly those states, at every window.

### The relationship filter has one definition

"No direct imported relationship" hides a partner when an imported relationship field on either entity
names the other. That definition already existed: the novelty check of the
[relationship-candidate queue](relationship-discovery.md) derives it in both directions, resolves
targets to library entities, and normalises direction. The filter reuses it
(`direct_relation_pairs`) rather than adding a second derivation. Both rest on one list of
relationship fields, `wikidata_properties.RELATIONS`, which the graph export also generates its
relationship types from.

The filter reads the library's imported fields, not the exported graph's edges. The reason is reuse,
not a preference for one store. One consequence: after an enrichment and before the next export, the
filter can hide a partner whose imported edge is not drawn yet. The control's help text says it reads
this library's data.

**Review verdicts come from the library's record**, the relationship-candidate review status. The
graph holds a copy of reviewed verdicts, derived from an older file, that disagrees with it; the layer
does not read that copy. Verdicts are split in one place, `models/relationship_candidate.py`:

- `KNOWN_RELATION_VERDICTS` (*associated with*, *covers*, *co-cast*) are real relationships, so the filter
  hides them as it hides an imported one.
- `BADGED_VERDICTS` (*coincidence*, *artifact*) stay visible with a badge, because they were judged on
  titles and descriptions only, and do not settle what the transcripts show.

A contract guard fails when the set of verdicts changes, so a new verdict forces a decision instead of
silently landing in neither group. Reviews exist only for candidate pairs, which share five or more
videos, so a one-video pair is never badged.

### Pending and empty states

Each explored seed gets a summary (`ProximityLayerSummary`) with one of five states, so an empty layer
always says why it is empty:

| State | Meaning |
|---|---|
| `not_computed` | none of the entity's transcripts is computed yet |
| `no_transcript` | the entity has no transcript mention that passes the shared rule |
| `no_partner_in_window` | computed, but no partner within the window |
| `no_match` | partners exist at the window (`at_window`), but none pass the settings |
| `partners` | partners are drawn |

The summary also carries `pending_transcripts` and `failed_transcripts`, counted in the panel's unit
(one per video and language). Each edge carries `updating`, which is true exactly when the panel would
report the pair pending or failed. "Not computed" is decided on pending transcripts only, as the panel
decides it, so an entity whose transcripts are all failing reports the failure instead of waiting.

The Explore view turns each summary into a notice. Its pending and failed sentences come from
`proximityCopy.ts`, the module the panel uses for its own, so the two say the same thing in the same unit. It shows
the empty states, the "showing N of M" line with its companion list, and the pending and failed counts.
An edge whose `updating` is true is drawn with a sparser dash and the label suffix " · updating", so it
reads without colour; by the definition above, that mark equals the panel's pending-or-failed state for
the pair.

While any summary reports pending transcripts, the view polls the neighbourhood every 3 seconds, the
panel's own interval, and stops when none is pending. Failures alone do not poll: a scope counted as
failing has failed three times and stays that way until `chronovista proximity retry-failed` is run, so
asking again every few seconds would only repeat the same answer. A pair opened in the panel that no longer matches
the layer's settings is said to be outside them, from a one-pair read (`/graph/proximity/pair`) that
goes through the panel's own query, so it cannot disagree with the panel; a pair that matches but is cut
by the cap is not. A partner added to the graph is kept current the same way: it shows the pair's live
count at the window, marked "outside current settings" when it no longer matches, and no count while
its read is loading, never the count it had when it was added.

### Known costs

- **All-pending windows.** After a rule-version release, a fresh install or a full rescan, every scope is
  pending, so every record goes through the keep rule. On 2026-12-02 the busiest entity's read took
  4,678 ms in that state (simulated), against 499 ms converged. The window is short: the worker
  recomputed all 3,384 scopes in 8½ minutes the same day. After a single correction, only that
  transcript's records take the slow path.
- **Two hub seeds.** Exploring two of the busiest entities at once took about 2.5 s in the 2026-12-02
  review, and toggling any layer reads proximity again.

## Operating it

The worker keeps proximity current on its own. These commands are for a bulk build, for catching up when
the API is not running, and for inspection:

```
chronovista proximity status           # counts by state, failing scopes, oldest stale scope
chronovista proximity rebuild          # bring every scope current; resumable
chronovista proximity rebuild --force  # recompute everything, e.g. after the rules change
chronovista proximity rebuild --dry-run --video-id <id>   # preview counts; writes nothing
chronovista proximity drain            # what the worker does, without the API running
chronovista proximity retry-failed     # retry failing scopes now
```

`rebuild` works in small batches and publishes each scope as it goes, so interrupting it loses at most
the scope in progress. Running it again resumes: current scopes are skipped. Only one rebuild runs at a
time. Exit codes are `0` when everything requested is current, `1` on an error or when another rebuild
is running, and `75` when work remains (not `2`, which is the command-line usage-error code). See [the CLI overview](../user-guide/cli-overview.md#transcript-proximity).

## Relationship to the candidate queue

The novel-relationship candidate queue ([Novel-relationship discovery](relationship-discovery.md))
reads proximity's per-pair video counts for its transcript channel, and applies **its own** threshold
(at least five shared videos). Measuring everything does not flood the queue: the threshold belongs
to the consumer, not to the measurement.
