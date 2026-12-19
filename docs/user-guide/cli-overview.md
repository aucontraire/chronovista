# CLI Workflows

Common command-line workflows for chronovista, with the most-used command
groups and end-to-end recipes. For the complete, auto-generated list of every
command and option, see the [CLI reference](../reference/cli.md).

## Command Structure

```
chronovista [OPTIONS] COMMAND [ARGS]...
```

## Global Options

| Option | Description |
|--------|-------------|
| `--version` | Show version and exit |
| `--help` | Show help and exit |
| `--verbose` | Enable verbose output |

## Command Groups

chronovista organizes its commands into these groups: `auth`, `sync`, `topics`,
`categories`, `tags`, `playlist`, `enrich`, `takeout`, `languages`, `transcript`,
`recover`, `entities`, `corrections`, `identity`, `seed`, `cache`, `proximity`,
and `api`.

The complete, always-current list of every command, argument, and option is
generated from the Typer application — see the
**[CLI reference](../reference/cli.md)**, or run `chronovista <group> --help`.
The workflows below show how these commands fit together for common tasks.

## Common Workflows

### Basic Workflow

```bash
# 1. Authenticate
chronovista auth login

# 2. Sync topics first
chronovista sync topics

# 3. Full sync
chronovista sync all

# 4. Explore your data
chronovista topics popular
chronovista topics chart --metric combined
```

### Takeout Analysis

```bash
# Preview Takeout data
chronovista takeout peek playlists --path /path/to/takeout

# Seed database
chronovista takeout seed /path/to/takeout --progress

# Analyze patterns
chronovista takeout analyze --path /path/to/takeout
```

### Topic Deep Dive

```bash
# Find popular topics
chronovista topics popular --limit 5

# Explore relationships
chronovista topics similar 10 --min-similarity 0.3
chronovista topics tree 10 --max-depth 3

# Export for visualization
chronovista topics graph --format json --output topics.json
```

### Category Exploration

```bash
# List all categories with video counts
chronovista categories list

# Show only assignable categories
chronovista categories list --assignable-only

# View category details (by name or ID)
chronovista categories show Comedy
chronovista categories show 23

# Browse videos in a category
chronovista categories videos Music --limit 50
```

### Tag Exploration

```bash
# List most popular tags
chronovista tags list --limit 20

# View tag details (note: use --tag for tags starting with -)
chronovista tags show --tag "music"
chronovista tags show --tag "-ALFIE"

# Find videos with specific tag
chronovista tags videos --tag "gaming" --limit 30

# Search for tags matching a pattern
chronovista tags search --pattern "python"

# View tag statistics
chronovista tags stats

# View all tags for a specific video
chronovista tags by-video --id "dQw4w9WgXcQ"
chronovista tags by-video --id "-testvid004"  # Video ID starting with -
```

### Tag Normalization

```bash
# Preview normalization analysis (read-only)
chronovista tags analyze
chronovista tags analyze --format json > analysis.json

# Full backfill (populates canonical_tags and tag_aliases)
chronovista tags normalize
chronovista tags normalize --batch-size 500

# Incremental: process only new/unresolved tags
chronovista tags normalize --incremental
chronovista tags normalize --incremental --dry-run

# Recalculate counts after manual changes
chronovista tags recount
chronovista tags recount --dry-run  # Preview count deltas
```

### Deleted Video Recovery

```bash
# Recover a specific deleted video
chronovista recover video --video-id dQw4w9WgXcQ

# Recover all unavailable videos (batch mode)
chronovista recover video --all --limit 50

# Preview recovery without making changes
chronovista recover video --all --dry-run

# Focus search on a specific era (faster for older videos)
chronovista recover video --video-id VIDEO_ID --start-year 2018

# Batch recovery with custom rate limiting
chronovista recover video --all --limit 20 --delay 2.0
```

### REST API Workflow

```bash
# 1. Authenticate (same as CLI)
chronovista auth login

# 2. Start API server
chronovista api start --port 8765

# 3. Access via HTTP
curl http://localhost:8765/api/v1/health
curl http://localhost:8765/api/v1/videos?limit=10

# 4. View interactive docs
open http://localhost:8765/docs
```

### Entity Management

```bash
# Create a standalone entity with aliases
chronovista entities create "Ada Lovelace" --type person --description "Mathematician and computing pioneer" --alias "Lovelace"

# List all person entities
chronovista entities list --type person

# Search entities by name
chronovista entities list --search "lovelace"

# Backfill descriptions from classify --reason text
chronovista entities backfill-descriptions --dry-run
chronovista entities backfill-descriptions

# Classify a tag as an entity (creates entity + aliases from tag)
chronovista tags classify "jane rivera" --type person --description "Journalist, Example Wire" --reason "Example Wire correspondent"
```

### Entity Mention Scanning (v0.41.0+)

Scan your transcript library to discover where known entities are mentioned, building a searchable cross-reference between entities and the specific video segments where they appear.

```bash
# Preview entity mentions without writing (dry-run)
chronovista entities scan --dry-run --limit 100

# Run a full scan across all transcripts
chronovista entities scan

# Scan only person entities in a specific video
chronovista entities scan --entity-type person --video-id VIDEO_ID

# Full rescan (re-derives rule_match mentions, one batch at a time)
chronovista entities scan --full

# Resume an interrupted scan from where it stopped (same flags + --resume)
chronovista entities scan --resume

# Scan only entities with zero existing mentions
chronovista entities scan --new-entities-only

# Audit: report user-correction mentions with unregistered text forms
chronovista entities scan --audit

# Custom batch size for large libraries
chronovista entities scan --batch-size 1000

# Scan all transcripts for a single entity by ID
chronovista entities scan --entity-id 019d1d2a-719b-7552-97d1-ea9aa08d3b47

# Dry-run preview for a single entity
chronovista entities scan --entity-id 019d1d2a-719b-7552-97d1-ea9aa08d3b47 --dry-run

# Single entity with language filter
chronovista entities scan --entity-id 019d1d2a-719b-7552-97d1-ea9aa08d3b47 --language en

# Full rescan for a single entity (deletes only that entity's rule_match mentions)
chronovista entities scan --entity-id 019d1d2a-719b-7552-97d1-ea9aa08d3b47 --full

# Scan one video for one specific entity (combined filter)
chronovista entities scan --entity-id 019d1d2a-719b-7552-97d1-ea9aa08d3b47 --video-id dQw4w9WgXcQ

# View entity mention statistics
chronovista entities stats --top 20

# List entities filtered by mention status
chronovista entities list --has-mentions --sort mentions
chronovista entities list --no-mentions
```

**Recommended workflow after bulk corrections:**

```bash
# 1. Apply corrections (e.g., fix ASR errors for an entity name)
chronovista corrections find-replace --pattern 'Ada Love\w+' --replacement 'Ada Lovelace' --regex

# 2. Rescan for entity mentions (corrections create new aliases automatically)
chronovista entities scan --full
```

Since 0.134.0, every correction keeps the transcript's full text, its "has corrections"
flag and its correction count up to date, so there is no rebuild step.

**Repairing mentions written before 0.132.0:** earlier versions could leave a corrected
segment's mentions pointing at the wrong words, and record one spoken name twice. Run
this once after upgrading. Preview it first, and back up the database before the real
run:

```bash
chronovista entities repair-mentions --dry-run
chronovista entities repair-mentions
```

It moves each mention to the words it belongs to, removes mentions that duplicate one
occurrence, then recomputes the affected counters and marks their proximity for
recompute. It works one transcript at a time and commits as it goes, so the app can stay
in use (a single correction made there is safe), but don't run it alongside a scan or a
batch correction. If it is interrupted, run it again to finish. Running it again after it
completes changes nothing.

**Reclassifying stumbled-over names (0.136.0):** versions before 0.136.0 stored a name the
speaker stumbled over (*"Quade uh Marlowe"*, *"Quade Quade Marlowe"*) as its spoken words,
which never counted. The same command reclassifies those rows: each one found again as a
stumble whose kinds are admitted is relabelled in place and counts; one of a kind that is
not admitted gives way to the clean name inside it, or goes when there is none; one not
found again is left alone and reported. Its summary has a line for each:

```text
Stumbled mentions reclassified: 3   (repeat 2 · filler 1)
  …of them over a speech-recognition error form: 1
Stumbled mentions of a kind that does not count: 1 moved to the clean name · 0 removed
Stumbled mentions not found again (unchanged): 1
```

Which kinds count is decided in a release, after a precision review. When a release
changes them, run `repair-mentions` (after a revocation) or `scan --full` (after an
admission), as the release notes say.

**Repairing transcript metadata written before 0.134.0:** earlier versions could leave a
transcript's "has corrections" flag, its correction count or its full text disagreeing
with its segments. Region-coded transcripts such as `es-MX` were the worst affected. Run
this once after upgrading, with a backup and a saved audit first
(see [Check your data](data-audit.md#repair-transcript-metadata)):

```bash
chronovista corrections repair-metadata --dry-run
chronovista corrections repair-metadata
```

It prints counts only, commits in chunks, and a second run changes nothing.

**Repairing correction history written before 0.140.0:** since 0.140.0 a revert is an
undo and records the correction it undid. Older reverts don't, and a few segments hold
duplicate records, so a revert on those segments is refused until you run this once
after upgrading, with a backup and a saved audit first
(see [Check your data](data-audit.md#repair-correction-history)):

```bash
chronovista corrections repair-history --dry-run
chronovista corrections repair-history
```

It prints counts only, works one segment at a time, and a second run changes nothing.

**Checking that the library's data obeys its rules:** `chronovista audit-invariants`
runs read-only checks, one per rule in the [system invariants](../architecture/invariants.md)
register, and reports each as holding, broken in N places, or unable to run. Save a run
before a bulk change and compare after it; the comparison fails on anything new:

```bash
chronovista audit-invariants --save backups/audit-before.json
# ... the change ...
chronovista audit-invariants --compare backups/audit-before.json
```

| Option | Meaning |
|---|---|
| `--check ID` | Run one check, or every check of a register entry (repeatable) |
| `--list` | List the checks and their rules; runs nothing |
| `--save PATH` | Save this run as a baseline (refused inside the repository without `--force`) |
| `--compare PATH` | Compare with a saved baseline; fail on anything new |
| `--sample N` | New keys to show per check when comparing (default 5) |
| `--show-keys` | Also show keys built from video IDs |

Exit codes and how to read the result: see
[Check your data before and after a change](data-audit.md#read-the-result).

**Checking that a change to mention data lost nothing that counted:** a repair, a
`scan --full` or a batch correction can pass its own checks and still leave an entity
uncounted where it was counted before. Take a snapshot before the change and compare
after it:

```bash
chronovista entities audit-mentions --save backups/mentions-before.json
# ... the repair, rescan or correction ...
chronovista entities audit-mentions --compare backups/mentions-before.json
```

The comparison reports the places where an entity stopped being counted, and the videos
it stopped being linked to. Removing a duplicate loses nothing. The command exits with
status 1 when something was lost, so a script can stop on it.

Treat the list as places to look at, not as a verdict. Places are compared per segment,
so two cases show as lost although nothing that should count was:
- a name split across two segments, where one occurrence had also been recorded from the
  next segment and the repair kept that record;
- a mention whose words a correction removed. Snapshots hold library ids,
so keep them out of version control; `backups/` is ignored. Since 0.136.0 a `scan --full`
keeps every counted occurrence of an entity's own name, stumbles included. One deliberate
exception remains: a stumble over one entity's name still hides a different entity whose
name sits inside it, so that other entity can lose a count there.

**Scan Options:**

| Flag | Description |
|------|-------------|
| `--dry-run` | Preview mentions without writing |
| `--full` | Re-derive `rule_match` mentions. Deletes and re-inserts one batch at a time (committed together), so no segment is ever left with its old mentions removed and the new ones not yet written — even under interrupt. Manually added mentions are untouched, and an occurrence a correction already recorded is not recorded again. |
| `--resume` | Continue an interrupted scan from its last committed position (repeats at most one batch). Repeat the original flags — the saved position is keyed to the scan's scope. A no-op with `--dry-run`. |
| `--audit` | Report user-correction mentions with unregistered text forms. Displays a Rich table showing entities with mention texts that don't match any registered alias or canonical name, along with suggested CLI commands to register them. Read-only operation. Mutually exclusive with `--full`. |
| `--new-entities-only` | Scan only entities with zero existing mentions |
| `--entity-id` | Scan for a single entity by UUID. Takes precedence over `--entity-type` and `--new-entities-only` |
| `--entity-type` | Filter by entity type (e.g., `person`) |
| `--video-id` | Filter by video ID |
| `--batch-size` | Custom batch size for large libraries |
| `--limit` | Limit number of segments to scan |

The scan commits per batch, so it is safe to stop with `Ctrl+C` — committed work
is kept and you can continue with `--resume`. See
[Interrupt and resume a scan](scan-resume.md).

**Limitations:**

- Entity scanning uses word-boundary regex matching — partial word matches inside larger words are excluded (e.g., "Aaron" won't match "Aaronson")
- Short aliases (<3 characters) are skipped with a warning to avoid excessive false positives
- Cross-segment matches (a name split across two adjacent segments) are not detected; these must be corrected manually
- The scan processes segments independently; it does not yet scan video titles or descriptions (see issue #73)

### Batch Transcript Corrections

```bash
# 1. Discover patterns in existing corrections
chronovista corrections patterns --min-occurrences 2

# 2. Preview a batch correction
chronovista corrections find-replace --pattern "Loveless" --replacement "Lovelace" --dry-run

# 3. Apply the correction
chronovista corrections find-replace --pattern "Loveless" --replacement "Lovelace"

# 4. Rebuild full transcript text
chronovista corrections rebuild-text

# 5. Check correction statistics
chronovista corrections stats

# 6. Export corrections for backup
chronovista corrections export --format json --output corrections-backup.json

# 7. If a correction was wrong, batch revert it
chronovista corrections batch-revert --pattern "Lovelace" --dry-run
```

### Identity Repair (v0.60.0+)

Your watch history and language preferences are stored under a single canonical
user identity, resolved once and reused by every writer. Older databases can
contain more than one identity — a Takeout import performed before authenticating
wrote a placeholder, and a later import after authenticating wrote your real
channel ID, splitting the history in two. `identity repair` merges them.

```bash
# Check whether more than one identity is present
chronovista identity status

# Preview the merge — runs the real code path, then rolls back
chronovista identity repair --dry-run

# Apply it
chronovista identity repair

# If you first loaded data offline and have since authenticated,
# fold the offline identity into your real channel
chronovista identity reset --dry-run
```

The merge keeps the strongest value per field (latest watch, likes and playlist
saves OR'd together, highest rewatch count), runs in a single transaction, and
verifies integrity totals before and after — aborting and rolling back if anything
would be lost. It writes a JSON pre-image of every row it changes under
`data/backups/` first, and it is idempotent, so re-running it is safe.

### Transcript Proximity

Proximity records where two entities are mentioned close together in a
transcript (see [Transcript proximity](../architecture/transcript-proximity.md)).
The API keeps it current by itself: a background worker recomputes whatever a
change made stale, typically within seconds when nothing else is pending. You need these commands only for a
first full build without the API, for catching up while the API is stopped, and
for checking on it.

```bash
# How current is it? Counts by state, failing scopes, the oldest stale scope,
# and whether a rebuild is running
chronovista proximity status

# Preview what one video's transcripts would produce; writes nothing
chronovista proximity rebuild --dry-run --video-id <video_id>

# Bring every scope current (resumable: re-run it after an interruption)
chronovista proximity rebuild

# Only the scopes one entity appears in
chronovista proximity rebuild --entity-id <entity_uuid>

# Recompute everything, for example after the proximity rules change
chronovista proximity rebuild --force

# Do what the API's worker does, while the API is not running (it also creates
# state rows for transcripts that have none yet)
chronovista proximity drain

# Retry scopes that keep failing now, instead of waiting out their backoff
chronovista proximity retry-failed
```

A **scope** is one video's transcript in one language. It is *current* when
computed from its latest transcript and mentions, and *stale* when they have
changed since. Only one `rebuild` runs at a time.

`rebuild` and `drain` use their own exit codes, so scripts can tell "done" from
"not done yet":

| Code | Meaning |
|------|---------|
| 0 | Every requested scope is current |
| 1 | An error, or another `rebuild` is already running |
| 75 | Work remains: some scopes are failing, waiting to retry, or busy elsewhere. The output says which, and what to do |

`2` still means *invalid arguments* for these commands, as everywhere else, so a
script can safely re-run while the exit code is `75`.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | General error |
| 2 | Invalid arguments |
| 3 | Authentication required |
| 4 | API error |
| 5 | Database error |

## See Also

- [Authentication](authentication.md)
- [Data Synchronization](data-sync.md)
- [Topic Analytics](topic-analytics.md)
- [Google Takeout](google-takeout.md)
- [Data Population](data-population.md) - Recommended data population order (including recovery)
- [REST API](rest-api.md)
