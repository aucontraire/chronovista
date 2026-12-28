# Glossary

Project-specific terminology used throughout chronovista documentation and code.

## Data Concepts

**Enrichment**
:   The process of fetching additional metadata for existing database records using the YouTube Data API. For example, a video seeded from Google Takeout only has basic info; enrichment adds statistics, tags, topic categories, and other metadata.

**Seeding**
:   Importing initial data from a Google Takeout export into the database. Seeded records contain historical information but lack the real-time metadata that API enrichment provides.

**Sync / Synchronization**
:   Fetching current data from the YouTube Data API and updating the local database. Syncs are incremental by default, only fetching new or updated records.

**Takeout**
:   A Google service ([takeout.google.com](https://takeout.google.com/)) that lets you export your data from Google products. chronovista imports YouTube and YouTube Music data from Takeout exports.

## YouTube Concepts

**Topic Category**
:   YouTube's hierarchical content classification system (e.g., Music, Gaming, Education). Videos can be associated with one or more topic categories. chronovista syncs the full topic taxonomy via `chronovista sync topics`.

**Video Category**
:   A simpler YouTube classification (e.g., "Film & Animation", "Music", "Pets & Animals") assigned by the uploader. Different from topic categories, which are assigned by YouTube's algorithms.

**Linked Playlist / Unlinked Playlist**
:   A **linked playlist** is one that exists in your YouTube account and can be synced via the API. An **unlinked playlist** was imported from Takeout but may no longer exist on YouTube (deleted or made private).

## Transcript Concepts

**Transcript Segment**
:   A single timed text entry in a video transcript, with a start time, duration, and text content. Segments are typically 2-10 seconds long.

**Language Preference**
:   A user-configured preference for transcript languages, with four tiers:
    - **Fluent**: Languages you speak natively (highest priority for transcript download)
    - **Learning**: Languages you're studying (second priority)
    - **Curious**: Languages you're interested in (downloaded when available)
    - **Exclude**: Languages you never want downloaded

**CC (Closed Captions)**
:   Manually created or professionally transcribed captions. Higher quality than auto-generated transcripts.

**Auto-generated Transcript**
:   Transcripts created by YouTube's speech recognition. Available for most videos but may contain errors.

**Transcript Proximity**
:   A record that two entities are mentioned close together in one transcript: the video, the language, both passages, and the gap in seconds (up to 120 s). It surfaces evidence for a person to review; it does not decide that the entities are related. See [Transcript proximity](architecture/transcript-proximity.md).

**Discussion Passage**
:   In the evidence panel, a stretch of one transcript language where two entities are mentioned within the chosen window of each other, merged by chaining: a co-mention joins the passage when it starts within the window of the passage's latest end. A sustained conversation can be one long passage; a passage is not a topic boundary. See [Discussion passages](architecture/transcript-proximity.md#discussion-passages-what-the-evidence-panel-shows).

**Grouped Discussion Passage**
:   Discussion passages from different transcript languages of one video whose time ranges overlap, grouped transitively. The unit the evidence panel counts, so a translation never adds to a count; each language's passage remains inspectable as a variant.

**Proximity Window**
:   How close is "close": 15, 30, 60 or 120 seconds between the starts of the two mentions (inclusive). One setting shared by the evidence panel and the transcript proximity layer, kept in the page address.

**Transcript Proximity Layer**
:   The connection explorer's Explore layer that draws an edge from each explored entity to every entity mentioned within the **proximity window** of it in your transcripts, labelled with its **supporting videos**. It reads the live library and agrees with the evidence panel for the same pair and window (invariant [P4](architecture/invariants.md#p4-the-graph-edge-and-the-evidence-panel-agree-about-a-pair)). It replaced the "co-occurs in transcripts" edge in Explore. See [Find transcript associations in Explore](user-guide/connection-explorer.md#find-transcript-associations-in-explore) and [The graph layer](architecture/transcript-proximity.md#the-graph-layer-transcript-partners-in-explore).

**Supporting Videos**
:   For a pair of entities and a window, the number of distinct videos in which they have at least one co-mention within that window. A video counts once, whatever its languages. The transcript proximity layer labels and orders its edges by it, highest first; it measures how often a pair recurs, not how relevant it is.

**Shared Partner**
:   An entity, category or Wikidata item connected to both of two chosen entities, on the visible layers of the connection explorer's Explore mode. The two connections can be of different kinds (an imported relationship to one, transcript proximity to the other). **Only partners shared by both seeds** draws just these. See [Finding what two entities have in common](user-guide/connection-explorer.md#finding-what-two-entities-have-in-common).

**Spacing**
:   How far apart Explore's **Force** layout places nodes: Compact, Normal (the default), Roomy or Spacious. A change spreads out or tightens the picture on screen rather than drawing a new one, and each spacing remembers its own arrangement of a view. It does not apply to the **Band** layout or to Connect mode. Kept in the page address as `spacing=`. See [Spread out a crowded graph](user-guide/connection-explorer.md#spread-out-a-crowded-graph).

**Farther Apart (videos)**
:   Videos where both entities are spoken in the same transcript language but never within the chosen window. Reported as a separate count and list in the evidence panel, never in its totals.

**Proximity Scope**
:   One video's transcript in one language: the unit proximity is computed in. A scope is **current** when computed from its latest transcript and mentions, **stale** when they changed since, and **not computed** before its first computation. A current scope with zero records is a real answer, distinct from not computed.

## Recovery Concepts

**Wayback Machine**
:   The Internet Archive's web archive ([web.archive.org](https://web.archive.org/)). chronovista queries archived YouTube video pages to recover metadata for deleted or unavailable videos.

**CDX API**
:   The Wayback Machine's index API (`web.archive.org/cdx/search/cdx`). Returns a list of archived snapshots for a given URL, filtered by status code, MIME type, and date range. chronovista uses this to discover which YouTube video pages have been archived.

**Snapshot**
:   A single archived copy of a web page stored by the Wayback Machine, identified by a 14-digit timestamp (e.g., `20220106075526`). Each snapshot may contain different metadata depending on when it was captured.

**Availability Status**
:   A video or channel's current accessibility state. Values: `available` (normal), `deleted`, `private`, `unavailable` (generic), `region_restricted`. Replaces the legacy `deleted_flag` boolean with richer status tracking.

**Recovery**
:   The process of extracting metadata from a Wayback Machine snapshot of a deleted YouTube page and updating the local database. **Video recovery** pulls title, description, tags, thumbnail, channel info, like/view counts, and upload date using a three-tier overwrite policy. **Channel recovery** pulls title, description, subscriber count, video count, thumbnail, and country using a two-tier overwrite policy. Recovery is available via CLI (`chronovista recover video`), REST API (`POST /api/v1/videos/{id}/recover` and `POST /api/v1/channels/{id}/recover`), and the frontend's "Recover from Web Archive" button.

**Recovery Source**
:   The origin of recovered metadata, recorded in the `recovery_source` field. Typically `wayback_machine` for data extracted from Internet Archive snapshots.

**Overwrite Policy (Three-Tier, Videos)**
:   The strategy for merging recovered video metadata with existing database records. **Immutable fields** (e.g., `channel_id`, `category_id`) are only written if the current value is NULL. **Mutable fields** (e.g., `title`, `description`, `view_count`) overwrite existing values if the recovered data is newer. **NULL protection** ensures existing non-NULL values are never blanked by NULL recovered values.

**Overwrite Policy (Two-Tier, Channels)**
:   The strategy for merging recovered channel metadata. All fields are **mutable** (overwrite-if-newer), with **NULL protection** to prevent blanking existing values. There are no immutable fields for channel recovery.

**Idempotency Guard**
:   A mechanism that caches recovery results for 5 minutes. If the same video or channel is recovered again within this window, the cached result is returned immediately without re-querying the Wayback Machine. Prevents redundant network calls and duplicate processing.

**Stub Channel**
:   A minimal channel record created automatically during video recovery when the recovered `channel_id` doesn't exist in the database. Satisfies foreign key constraints and is marked with `availability_status = unavailable`. Stub channels are eligible for subsequent channel recovery to fill in their metadata.

## Tag Normalization Concepts

**Tag Normalization**
:   The process of grouping raw video tags into canonical forms using Unicode normalization, diacritic stripping, and case folding. For example, "Café", "cafe", and "CAFE" all normalize to the same canonical tag. Implemented as a 9-step pipeline in `TagNormalizationService`.

**Canonical Tag**
:   The preferred display form for a group of normalized tags. Selected by preference: title case (`str.istitle()`), then highest frequency, then alphabetical tiebreaker. Stored in the `canonical_tags` table with UUIDv7 primary keys.

**Tag Alias**
:   A raw tag form from `video_tags` linked to its canonical tag. Every distinct raw tag becomes exactly one alias. Stored in the `tag_aliases` table. The `video_tags` table itself is never modified — aliases provide the mapping.

**Collision Candidate**
:   A group of tags that were merged by diacritic stripping where the casefolded forms differ (e.g., "Café" casefolds to "café" while "Cafe" casefolds to "cafe"). Flagged in `tags analyze` output for manual review. Not an error — most collisions are correct merges.

**Tier 1 Diacritics**
:   Eight combining marks that are universally safe to strip during normalization: acute, grave, circumflex, diaeresis, macron, breve, dot above, and ring above. Stripping these merges common accent variants (e.g., café/cafe) without changing letter identity.

## Tag Management Concepts

**Tag Management**
:   Manual curation of the canonical tag system via CLI commands. Includes merging spelling variants, splitting incorrectly merged tags, renaming display forms, classifying tags as named entities, reviewing diacritic collisions, and deprecating junk tags. All operations are logged with full rollback data for undo capability.

**Tag Operation Log**
:   An audit trail record in the `tag_operation_logs` table. Each tag management operation (merge, split, rename, classify, deprecate) creates a log entry with `operation_type`, `reason`, `performed_by`, and `rollback_data` JSONB containing the complete previous state needed to reverse the operation.

**Rollback Data**
:   A self-contained JSON snapshot stored in `tag_operation_logs.rollback_data` that captures everything needed to undo an operation without reading other tables. For example, a merge operation's rollback data includes the source canonical IDs, alias reassignments, and previous counts.

**Entity Classification**
:   Assigning an `entity_type` to a canonical tag (e.g., person, organization, place). Entity-producing types (person, organization, place, event, work, product, law, technical_term) create a `named_entities` record and copy tag aliases as `entity_aliases`. Tag-only types (topic, descriptor) set `entity_type` on the canonical tag without creating entity records.

**Deprecated Tag**
:   A canonical tag with `status = 'deprecated'`. Excluded from search and browse results but all data (aliases, video links) is preserved. Deprecation is reversible via `tags undo`.

**Diacritic Collision**
:   A canonical tag group where raw forms differ by accents that were stripped during Tier 1 normalization. For example, "café" and "cafe" both normalize to "cafe" and get merged. The `tags collisions` command identifies these for manual review — most are correct merges, but some may need splitting.

## Entity Curation Concepts

**Association**
:   An entity's link to a video, through any of five **provenance sources**: `manual`, `transcript`, `title`, `description`, or `tag`. This is the umbrella term. An entity's association `video_count` is the number of *distinct* videos linked through any source, and the entity list, the entity detail, and a video's entity panel all report that same number — one shared resolver computes it, and the headline breaks it down per source. See **Mention** for the narrower, text-anchored kind.

**Mention**
:   The text-anchored kind of association: a place where the entity's name (or an alias) actually appears in a video's `transcript`, `title`, or `description`. Every mention is an association, but the reverse is not true — a **tag** association (from a YouTube tag) and a **manual** association (hand-asserted, e.g. the subject is shown in the thumbnail but named nowhere) are associations that are *not* mentions.

**Provenance source**
:   Where an association came from, recorded per row. The five values are `manual`, `transcript`, `title`, `description`, and `tag`. The three text-anchored values are mentions; `tag` and `manual` are not. Distinct from **detection method** (`rule_match`, `spacy_ner`, …), which describes *how* a text mention was found and is never itself a source to filter on.

**Alias**
:   An alternative surface form for an entity — nickname, abbreviation, translation, former name. Matched alongside the canonical name when scanning. Aliases are what make detection work and also what makes it over-match.

**Detection method**
:   *How* a text mention was found, recorded per row and orthogonal to **provenance source**. `rule_match` is a canonical-name or alias match (fluent, or a **stumble** over one); `asr_match` is a recovery from a confirmed ASR-error form; `user_correction` comes from a user's transcript correction; `spacy_ner` and `llm_extraction` are model pipelines; `manual` is hand-asserted and not text-anchored. All values except `manual` are *transcript-derived* and counted as transcript appearances.

**ASR-error form**
:   A garbled transcription a human has confirmed stands for an entity (stored in `entity_asr_errors`) — e.g. an auto-caption rendering of a spoken name that no clean alias would match. Admitting these recovers mentions, but each is gated (must be multi-word, carry no one-character token, and not be all common words) because a garble is low-signal. A matched ASR-error form produces an `asr_match` mention with no alias link.

**Stumble (disfluency gap)**
:   A name the speaker interrupted: a **repeat** (*Quade Quade Marlowe*), a **filler** (*Quade uh Marlowe*), or a **false start** (*Quade Mar Marlowe*). The scan finds it across the interruption and stores the words as spoken, with the kinds of stumble it used in `gap_kinds` beside the form it matched (`detection_method`, `alias_id`). A stumble counts when every kind it used is **admitted**: the admitted kinds are decided by a precision review and change only with a release. A stumble of a kind that is not admitted is not recorded, so the clean name inside it is found instead.

**Longest-match-wins arbitration**
:   The rule that resolves overlapping matches at a position in favour of the longest one, so a shorter name (*Marlowe*) loses to a longer name that contains it (*Quade Marlowe*). Per-segment and cross-segment (boundary-spanning) matches compete in a single pool, so a spanning match suppresses exactly the in-segment matches it overlaps and no others.

**Spanning mention**
:   A mention whose name is split across a segment boundary, anchored on its first segment with `end_segment_id` set on its last. Only transcript-writer detection methods (`rule_match`, `user_correction`, `asr_match`) may produce one.

**Mention context**
:   The ~150 characters of surrounding text stored with each machine-detected mention. It is the only basis for judging whether a match was correct, because the matched text alone cannot distinguish a name from an identical ordinary word. Taken from the *corrected* transcript where a correction exists, with accents preserved as written.

**Case-sensitive alias**
:   An alias restricted to its exact capitalisation, set per alias and defaulting to off. Useful where casing separates a name from the ordinary word it collides with — but only where the stored contexts show that it does. Automatic transcription drops capitalisation from proper nouns often enough that lowercase occurrences are frequently the name rather than the word, in which case enabling it discards real mentions.

**Exclusion pattern**
:   A phrase that suppresses a match when it overlaps one. Suited to a handful of known collocations; unsuited to an alias that is simply an ordinary word, since the constructions it appears in cannot be enumerated.

**Full rescan**
:   Deleting and regenerating an entity's machine-detected mentions. Required after any *subtractive* rule change, because an incremental scan only adds and never retracts what an earlier rule matched. Mentions added or corrected by hand are never touched.

## Entity Intersection Concepts

**Intersection**
:   The set of videos in which *every* requested entity has at least one qualifying mention. An AND across entities — adding one always narrows the result. Distinct from the single-entity filter, which asks about one entity at a time.

**Required entity**
:   An entity that must be present for a video to appear in the result. Qualification and all counts are per distinct video and per distinct entity, so duplicate mention rows cannot make a video qualify for an entity it never mentions.

**Excluded entity**
:   An entity whose presence disqualifies a video, regardless of the required set. An OR across the excluded set, in deliberate contrast to the AND of the required one. Works with an empty required set, which answers "everything that isn't about this".

**Evidence scope**
:   The constraint on which associations count toward an intersection. Expressed over provenance **source**, never detection method — the two are orthogonal. The `transcript` scope is *spoken-or-vouched*: it counts transcript mentions **and** manual associations (which are stored with their own `manual` source, not a false `transcript` one), together with any mention derived from a user's transcript correction. Restricting to transcript therefore retains the highest-trust evidence rather than discarding it. Exposed as `min_evidence`, named for the graded confidence threshold it may later become.

**Qualifying mention**
:   A mention satisfying the active evidence scope. One definition applied to both sides of a filter: under a restricted scope, a video whose only mention of an excluded entity falls outside that scope is not disqualified.

**Relevance ordering**
:   Ranking by combined mention volume across the requested entities, tiebroken by video id so the order is total and pagination cannot duplicate or drop a row. Auto-selected when an entity filter is active and no sort was chosen; an explicit choice is never overridden. Favours longer videos, which is accepted as the honest reading of "most about these entities".

**Co-occurrence**
:   The count of distinct videos two entities share, powering the "appears with" panel. Computed over the same video population the videos list shows, so the count displayed equals the total of the intersection it opens.

## Entity Knowledge Layer Concepts

**Provenance space**
:   Which of three kinds a fact in the entity layer is, which determines its lifecycle. An **imported assertion** is a claim about the world fetched from an external knowledge base; it is refreshed by re-fetching and is meaningless without its source identifier and fetch time. A **corpus observation** is a claim about *this* collection, computed from its videos; it is refreshed by regenerating and is meaningless without the **generator version** that produced it. A **human decision** is a claim about what the owner accepts; it is terminal — no automated pass overwrites it, and "declined" is stored distinctly from "not yet checked" so a half-finished run is never mistaken for a finished one. Naming the space a feature writes to is the first design question, because an unnamed space defaults to whichever representation was convenient. See [The knowledge model](architecture/knowledge-model.md).

**Typed skeleton**
:   The imported graph: typed relationships between entities, fetched by identifier from an external knowledge base, each carrying its source and fetch time. Used for navigation between entities. Distinct from — and never merged with — the **observed layer**.

**Observed layer**
:   What this corpus says about which entities belong together: which appear in the same videos, how often, and how surprising the overlap is. Derived, re-computable, and scoped to this collection. It is never unioned with the **typed skeleton** into a single "related to" relation, because merging them makes "the knowledge base asserts this connection" indistinguishable from "these two names happened to appear in the same videos". Every surface that shows relationships names its channel instead.

**Grounding**
:   Linking a local entity to an external knowledge-base item **by identifier**, never by name, and recording the source and time. Grounding is what makes the typed skeleton possible: an entity that is not grounded has no imported relationships to traverse. A wrong identifier does not fail loudly — it propagates silently into every surface that reads properties — which is why a hand-set identifier is marked as a **human decision** and skipped by later automated passes.

**Subclass closure**
:   The transitive expansion of `subclass_of` chains ("if A is a subclass of B and B of C, then A is a subclass of C"). chronovista captures `subclass_of` and **deliberately does not close it**. This is a decision, not a missing feature: real hierarchies mix generic, partitive and instantial relations, and chaining them produces nonsense. Leaving the hierarchy non-transitive is the correct position for a retrieval vocabulary.

**Hub**
:   An entity or attribute value that is shared by so many others that its presence carries almost no information — a large place, a widely-held nationality, a very general class. Two independent consequences: a hub's *inbound* list is a firehose rather than a relationship, so some inverse surfaces suppress specific hub-prone fields by name; and a shared hub value does not disprove novelty when comparing two entities. Suppression always names fields, never degrees, because a count threshold is a property of today's data rather than of the relationship.

**Facet**
:   A classification axis orthogonal to what kind of thing an entity is. `EntityType` derives from a named-entity annotation tagset, whose job is to let a detector and a human annotator agree on what a *mention* refers to — flat and closed on purpose. Classifying entities by subject domain is a different axis, and it belongs in the existing subtype column as a scheme membership (one row), not as a new `EntityType` value (one CHECK-constraint migration per subject area).

**Salience**
:   How prominently a discovered candidate appears in the corpus, counted per source (title, description, transcript) rather than pooled, so the sources can be re-weighted later without a rescan. The per-source counts are distinct-video counts, so the parts can exceed the pooled total. A null count means *not measured for that source*; a zero means *measured and found nothing* — collapsing the two would turn an unmeasured source into a false absence claim.

## Novel-Relationship Discovery Concepts

**Novel-relationship candidate**
:   A pair of entities the corpus connects but the imported knowledge graph does not — a subtraction of the **typed skeleton** from the **observed layer**. Neither half is interesting alone: frequent co-occurrence without the second half is just two popular entities, and a missing edge without the first half describes most of the graph. Candidates are read-only proposals; nothing in the API or the browser approves one. See [Novel-relationship discovery](architecture/relationship-discovery.md).

**Support**
:   The number of distinct videos a candidate pair shares. A raw count whose meaning does not drift as the corpus grows, which is why thresholds are expressed over support rather than over a derived score. Support is a *floor* for qualification, never a ranking key: ranking by it would rank by entity size.

**Lift**
:   A pair's observed overlap divided by the overlap expected if the two entities were independent. Symmetric, needs no per-subject threshold, and orders a page identically to directional specificity — which is why it, and not a raw shared count, ranks the queue. Its ceiling falls as support rises, so sorting by lift alone pulls minimum-support pairs toward the top; that makes the head of the queue *more mixed* than the middle, not systematically wrong, and the remedy is a secondary sort rather than a support filter.

**Knowledge-base corroboration**
:   A count of other things in the imported graph that also link a candidate pair. Evidence, not ground truth: it raises confidence without establishing a relationship. Crucially, its *absence* is not evidence against a pair — measured against an independent credit-based signal, the two agree on only a small fraction of the pairs either supports, so neither can be read as the other's negation.

**Structural novelty**
:   A candidate that is novel only because of how the upstream knowledge base models the relationship, not because the relationship is unknown. The canonical case: two people credited on the same work have no direct edge between them, because credit relations run from person to work — by design, not omission. Such a pair is structurally novel and substantively known, and it indicates a **traversal** gap (a short path nobody queries) rather than a knowledge gap. Approving one would store a fact the upstream model deliberately declines to assert, which is why a verdict is a versioned category rather than an approve/reject boolean.

**Queue head**
:   The highest-ranked slice of the candidate queue, the only part any consumer reads. Head membership is **global**: the top-ranked rows of the whole qualifying population (everything meeting the support floor). Narrowing filters such as support or eligibility select *within* that fixed head and never promote a lower-ranked row into it — otherwise a filter documented as narrowing rows would be deciding head membership. Support thins with rank and goes flat below a measured boundary, so reviewing past that boundary buys nothing. The cutoff is applied after ordering in the single shared read path — not as a default page size, which any caller could ask past — and the rows below it are **retained in storage**, because every recalibration of the cutoff so far has been a measurement of the tail.

**Verdict (review verdict)**
:   The owner's judgement of a pair: *associated with*, *co-cast*, *covers*, *coincidence* or *artifact*. A versioned category rather than a yes/no, because a pair can be real without being a fact worth asserting (see **structural novelty**). The library is the one record of verdicts; the graph's reviewed layer is derived from it at each reload, and artifact has no graph edge.

**Pair verdict**
:   A verdict on a pair that is not a relationship candidate, kept in its own record because the candidate queue only holds pairs that pass its thresholds. Every reader looks up a pair's verdict in both places by one rule, and a candidate's verdict takes precedence.

**Generator version**
:   The version of the generation logic that produced a derived row, stored on the row. A lift value or a novelty verdict is uninterpretable without it: both the metric and the filter evolve, so two rows from different generators are not comparable. Bumping it before a regeneration is what makes the pre-change and post-change populations distinguishable afterwards.

## Transcript Correction Concepts

**Transcript Correction**
:   A user-submitted edit to a transcript segment's text. Each correction records the original text, corrected text, correction type, and version number in an append-only audit trail (`transcript_corrections` table). Corrections are applied via the inline edit UI in the transcript panel or the REST API.

**Correction Type**
:   A classification for why a segment was corrected. Values: `spelling` (typos/misspellings of common words), `proper_noun` (misrecognized names of people, places, or organizations), `context_correction` (right sound, wrong word), `word_boundary` (run-together or wrongly split words), `formatting` (punctuation, capitalization, spacing), `profanity_fix` (garbled or censored profanity), `other`, and `revert`. The `revert` type is reserved for the system and cannot be submitted manually.

**SegmentEditState**
:   A TypeScript discriminated union representing the four mutually exclusive UI states of a transcript segment: `read` (default), `editing` (inline edit form open), `confirming-revert` (revert confirmation visible), `history` (correction history panel expanded). Enforces single-edit-at-a-time — only one segment can be in a non-read state.

**Optimistic Update**
:   A UI pattern where the correction's effect is applied to the TanStack Query cache immediately when the user clicks Save, before the server responds. If the server rejects the change, the cache is rolled back to the snapshot taken before the mutation. Revert operations do not use optimistic updates — they wait for server confirmation.

**Effective Text**
:   The text currently displayed for a transcript segment. If the segment has an active correction, this is the corrected text; otherwise, it is the original auto-generated text. The `text` field in API responses always returns the effective text.

**Batch Correction**
:   A correction applied to multiple transcript segments in a single CLI invocation using `chronovista corrections find-replace`. Contrast with the inline web UI which edits one segment at a time.

**Correction Pattern**
:   A recurring (original_text, corrected_text) pair discovered by `chronovista corrections patterns`. Patterns with remaining matches indicate segments still containing the error that could be batch-corrected.

**Transaction Batch**
:   A configurable group of segments (default: 100) processed in a single database transaction during batch operations. If a batch fails, only that batch is rolled back — previously committed batches are preserved.

**Actor String**
:   A prefix:detail identifier recording who performed a correction. Values: `"user:local"` (web UI), `"cli:batch"` (batch CLI commands), `"cli:interactive"` (interactive CLI). Stored in `corrected_by_user_id`.

## Technical Concepts

**Development Mode**
:   When `DEVELOPMENT_MODE=true` in `.env`, chronovista uses the development database (`DATABASE_DEV_URL`, typically port 5434) instead of the production database (`DATABASE_URL`, typically port 5432).

**API Key vs OAuth Credentials**
:   An **API key** authenticates the application for public data access. **OAuth credentials** (Client ID + Client Secret) authenticate a specific user for access to their personal data (watch history, playlists, subscriptions).

**Orval**
:   A code generation tool that reads an OpenAPI specification (JSON) and generates TypeScript types and React Query hooks. Used to keep the frontend's API client in sync with the backend.

**Deep Link**
:   A URL that navigates directly to a specific location within the app, such as a particular timestamp in a video transcript (e.g., `/videos/abc123?t=90&lang=en`).

## Architecture Concepts

**Repository Pattern**
:   A data access abstraction that provides CRUD operations for domain entities. Each entity type (Video, Channel, Transcript) has its own repository class.

**Composite Key**
:   A primary key made up of multiple columns. Used for join tables like `video_tags` (video_id + tag) and `transcript_segments` (video_id + language_code + start_time).

**Integration Test Tiers**
:   chronovista's integration tests are organized in dependency tiers:
    - **Tier 1**: Independent entities (Channel, TopicCategory)
    - **Tier 2**: Channel-dependent (ChannelKeyword, Playlist)
    - **Tier 3**: Video core (Video, VideoStatistics)
    - **Tier 4**: Video-dependent (VideoTranscript, VideoTag)
