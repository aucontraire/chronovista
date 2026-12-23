# Transcript Corrections

Guide to finding and fixing ASR (automatic speech recognition) errors in transcripts using `chronovista corrections`.

## Overview

ASR engines frequently misrecognize proper nouns, acronyms, and names — especially in multilingual content. The corrections CLI provides:

- **Find-replace** with substring or regex matching
- **Word boundary regex** (`\b`) for precise targeting
- **Cross-segment matching** for names split across two adjacent segments
- **Batch revert** to undo corrections
- **Dry-run mode** to preview all changes before applying

**Correct what was misheard, not how it was said.** A correction should make the transcript say what the speaker
said, so fix a misheard word and leave fillers, repeats and false starts in place. Since 0.136.0 a name the speaker
stumbled over (*"Quade uh Marlowe"*) counts as a mention of that entity in its own right, so deleting the *uh* to
make the name match would make the transcript less faithful for nothing. Correcting a misheard word inside a
stumble (*"Quade uh Marlo"* to *"Quade uh Marlowe"*) keeps the mention and records it as a stumble over the name.

---

## Quick Start

```bash
# Preview a simple substring replacement
chronovista corrections find-replace \
  --pattern 'rag' --replacement 'RAG' --dry-run

# Apply it (with confirmation prompt)
chronovista corrections find-replace \
  --pattern 'rag' --replacement 'RAG'

# Undo it
chronovista corrections batch-revert \
  --pattern 'RAG' --dry-run
```

---

## Find-Replace Modes

### Substring Mode (default)

Matches the pattern as a literal substring anywhere in the segment text. Case-sensitive by default.

```bash
# Exact substring match
chronovista corrections find-replace \
  --pattern 'rag' --replacement 'RAG' --dry-run

# Case-insensitive substring match
chronovista corrections find-replace \
  --pattern 'rag' --replacement 'RAG' \
  --case-insensitive --dry-run
```

**When to use**: Simple word or phrase replacements where you know the exact text.

**Special characters**: Characters with special meaning in SQL LIKE patterns (`_`, `%`, `\`) are automatically escaped and matched literally in substring mode. For example, searching for `[ __ ]` will match that exact string rather than treating `_` as a single-character wildcard.

**Watch out**: Substring mode matches inside longer words. `--pattern 'rag'` will also match "sto**rag**e". Use regex with `\b` word boundaries to avoid this (see below).

### Regex Mode (`--regex`)

Treats the pattern as a Python regular expression. Use this when you need word boundaries, wildcards, or flexible matching.

```bash
# Match "rag" as a whole word (not inside "storage")
chronovista corrections find-replace \
  --regex --pattern '\brag\w*' --replacement 'RAG' --dry-run
```

**Key regex features**:

| Syntax | Meaning | Example |
|--------|---------|---------|
| `\b` | Word boundary | `\brag\b` matches "rag" but not "storage" |
| `\w*` | Zero or more word characters | `\brag\w*` matches "rag", "rag's" |
| `\d+` | One or more digits | `\d+` matches "123" |
| `\s+` | One or more whitespace | `foo\s+bar` matches "foo  bar" |
| `(a\|b)` | Alternation | `(data base\|data-base)` matches either spelling |

**Word boundaries (`\b`)** are the most important regex feature for corrections. They ensure you match whole words without accidentally changing longer words that contain your pattern as a substring.

```bash
# WITHOUT \b — dangerous: matches "rag" inside "storage"
chronovista corrections find-replace \
  --regex --pattern 'rag' --replacement 'RAG' --dry-run

# WITH \b — safe: only matches "rag" at word boundaries
chronovista corrections find-replace \
  --regex --pattern '\brag\w*' --replacement 'RAG' --dry-run
```

**Malformed regex**: If your pattern has a syntax error (e.g., unclosed brackets), you get a clear error message instead of a crash:

```bash
chronovista corrections find-replace \
  --regex --pattern '[unclosed' --replacement 'test' --dry-run
# Output: Invalid regex pattern: unterminated character set at position 0
```

---

## Cross-Segment Matching (`--cross-segment`)

### The Problem

ASR engines split audio into segments based on timing, not meaning. A term like "vector database" may be split across two segments:

```
Segment 934 (39:46): "...so we stored the embeddings in a vector data"
Segment 935 (39:49): "base, which made retrieval much faster..."
```

Without `--cross-segment`, you can only match within a single segment. The pattern "data base" won't be found because it spans two segments.

### The Solution

The `--cross-segment` flag concatenates adjacent segments and matches patterns across the boundary:

```bash
chronovista corrections find-replace \
  --cross-segment \
  --pattern 'data base' \
  --replacement 'database' \
  --video-id VIDEO_ID --dry-run
```

**How it works**:

1. Fetches all segments in scope (filtered by `--video-id`, `--language`, `--channel`)
2. Groups segments by video and language
3. Pairs strictly consecutive segments (sequence N and N+1, same video, same language)
4. Concatenates each pair's text with a space separator
5. Matches the pattern against the combined text
6. When a match spans the boundary: replacement goes into segment N, matched fragment is removed from segment N+1

### Dry-Run Preview

Cross-segment matches are visually distinguished from single-segment matches:

```
┌──────────┬─────────┬────────┬──────┬────────────────┬───────────────┐
│ Video ID │ Segment │ Start  │ Type │ Current Text   │ Proposed Text │
├──────────┼─────────┼────────┼──────┼────────────────┼───────────────┤
│ JIMXfr.. │ 934     │ 39:46  │ ╶─┐  │ ...vector data │ ...vector    │
│ JIMXfr.. │ 935     │ 39:49  │ ╶─┘  │ base, which..  │ database,..  │
│ abc123.. │ 42      │ 01:23  │      │ rag said      │ RAG said     │
└──────────┴─────────┴────────┴──────┴────────────────┴───────────────┘

Dry run complete: 3 segments would be corrected across 2 videos (1 cross-segment pair).
```

- `╶─┐` marks the first segment in a pair
- `╶─┘` marks the second segment in a pair
- Empty Type cell = single-segment match

### Composing with Other Flags

`--cross-segment` works with all existing flags:

```bash
# Cross-segment + regex + word boundaries
chronovista corrections find-replace \
  --cross-segment --regex \
  --pattern '\bvector data\s+base\b' \
  --replacement 'Vector Database' \
  --video-id testvid0003 --dry-run

# Cross-segment + case-insensitive
chronovista corrections find-replace \
  --cross-segment --case-insensitive \
  --pattern 'data base' --replacement 'database' \
  --video-id testvid0002 --dry-run

# Cross-segment + language filter
chronovista corrections find-replace \
  --cross-segment --language es \
  --pattern 'data base' --replacement 'database' --dry-run
```

### Pairing Rules

Segments are only paired when ALL of these conditions are met:

- Same video
- Same language code
- Strictly consecutive sequence numbers (N and N+1 — no gaps)
- Neither segment has empty effective text

Segments that are **not** paired:

- Different languages (e.g., segment N is "en", segment N+1 is "es")
- Non-consecutive sequence numbers (e.g., segments 5 and 7 with no segment 6)

### Single-Segment Precedence

If a pattern matches entirely within a single segment, that match takes priority. The segment is corrected as a single-segment match and excluded from any cross-segment pair it would have been part of. This prevents double-matching.

### Unscoped Warning

Running `--cross-segment` without any filter (`--video-id`, `--language`, `--channel`) loads all segments into memory. For large libraries (>5,000 segments), you'll see a warning:

```
Warning: --cross-segment with no scope filter will load ~50,000 segments into memory.
For large libraries this may be slow. Use --video-id, --language, or --channel to
narrow the scope, or pass --yes to proceed.
Continue? [y/N]
```

Use `--yes` to bypass the warning, or add a scope filter.

---

## Reverting Corrections

### A revert is an undo

Since 0.140.0 a revert works like a text editor's **Undo**. Every correction you make goes on top of the segment's undo
stack; each revert takes the correction on top off again, and the segment reads what it read before that correction.
Revert once more and it steps back again, until it reads its original text and is no longer counted as corrected. A new
correction after reverting never brings back the ones you undid.

| You did | The segment reads |
|---------|-------------------|
| Correct `alpha` → `beta`, then → `gamma` | `gamma` |
| Revert | `beta` (the previous correction) |
| Revert | `alpha` (the original; no longer corrected) |
| Revert | nothing to revert |

Each revert records which correction it undid, and undoing a correction removes the entity mentions that correction
created. Before you confirm, the video page says where the revert lands: **"Revert to the previous correction?"** or
**"Revert to the original?"**, with the text the segment will read. In the segment's history, a revert reads **"Undid
v2"** (or "Undid an earlier correction" when that version is on another page), and every correction that has been undone
carries an **Undone** label.

A segment reverted all the way back reads its original text, so it no longer shows **Corrected**. It shows a grey
**Reverted** badge instead, which opens its history, so you can tell it apart from a segment that was never touched.

If a segment's history was written before 0.140.0 and needs repair, the revert is refused and the page tells you to run
[`chronovista corrections repair-history`](data-audit.md#repair-correction-history) once.

### Finding your corrections in a transcript

A long transcript can hold a handful of corrected segments among thousands. On the video page, the transcript toolbar
shows how many there are, below the search box, as soon as the transcript opens:

**Corrected (3)** · **Reverted (1)** · **Edited (4)**

- **Corrected**: a correction is in effect.
- **Reverted**: corrected, then reverted all the way back to the original (the grey **Reverted** badge).
- **Edited**: both together, in transcript order. It appears only when the transcript has both kinds.

Choose one and the transcript jumps to the first match at or after where you are reading, and highlights it; the full
transcript stays in place around it. **Next** and **Previous** step through the rest and wrap around at either end, and a
counter says where you are, for example **2 of 3**. Choose the same button again to stop.

- **Keyboard.** Tab reaches the buttons after the search box. Press Enter on the chosen button again to go to the next
  match, Shift+Enter for the previous one, and Escape to stop.
- **The video.** If the video is playing, it moves to the segment you step to and keeps playing; if it is paused, it moves
  there and stays paused. A video that has not started, or has ended, is not moved, and with **Follow playback** off a
  step only scrolls.
- **Search.** Stepping and text search are one at a time: choosing a button clears the search, and typing a search
  clears the button.
- **While you edit.** The counts follow your corrections and reverts as soon as they are saved, without a reload. The
  buttons are paused while a segment is open for editing or a revert is being confirmed.

If the counts cannot be loaded, the toolbar says **Edit counts unavailable** with a **Retry** button; it never shows a
count of 0 for a transcript it could not read.

### Basic Revert

`batch-revert` finds segments whose corrected text matches the pattern and steps each of them back one correction, as a
single revert would:

```bash
# Preview what would be reverted
chronovista corrections batch-revert \
  --pattern 'Database' --video-id testvid0002 --dry-run

# Apply the revert
chronovista corrections batch-revert \
  --pattern 'Database' --video-id testvid0002
```

**Important**: The pattern matches against the **corrected** text (what the segment says now), not the original text.

### Cross-Segment Partner Cascade

When you revert a correction that was part of a cross-segment pair, the partner segment is automatically reverted too. This is tracked via a `[cross-segment:partner=N]` marker in the correction audit record.

The dry run lists each segment with what it reads now, what it returns to, and what the real run will do to it;
partner segments are marked "(partner)". It then prints the same summary the real run prints, from the same counts:

```
┌─────────────┬────────────┬────────────┬──────────────┬──────────────┬────────────────────┐
│ video_id    │ segment_id │ start_time │ Now reads    │ Returns to   │ Outcome            │
├─────────────┼────────────┼────────────┼──────────────┼──────────────┼────────────────────┤
│ testvid0002 │ 934        │ 2386.0     │ ...Database  │ ...Data base │ revert             │
│ testvid0002 │ 935        │ 2389.0     │ base, which  │ which made   │ revert (partner)   │
└─────────────┴────────────┴────────────┴──────────────┴──────────────┴────────────────────┘
```

### Reverting a Batch by ID

`--batch-id` steps back the segments a batch corrected, but only where the batch's correction is still the one on top. A
segment you corrected again after the batch is left alone and counted separately, so a batch revert never undoes later
work:

```bash
chronovista corrections batch-revert --batch-id <batch-id> --dry-run
```

```
  Skipped — corrected again after the batch: 1
  Skipped — history needs repair (run `chronovista corrections repair-history`): 1
```

Each line appears only when its count is not zero. The confirmation before a real run states how many segments will
actually be reverted. Run the same command again and it changes nothing for segments it already stepped back.

### Reverting a Specific Segment

To revert only one segment without affecting others that match the same pattern, use a more specific pattern:

```bash
# Too broad — might revert multiple segments
chronovista corrections batch-revert \
  --pattern 'Database' --video-id testvid0002 --dry-run

# More specific — targets only the segment with this exact corrected text
chronovista corrections batch-revert \
  --pattern 'we stored it in the vector database' \
  --video-id testvid0002 --dry-run
```

Always use `--dry-run` first to verify which segments will be affected.

---

## Filtering

All correction commands support scope filters:

| Flag | Description | Example |
|------|-------------|---------|
| `--video-id` | Filter by video ID (repeatable) | `--video-id abc123 --video-id def456` |
| `--language` | Filter by language code | `--language es` |
| `--channel` | Filter by channel ID | `--channel UCxxxxxxxx` |

Filters are combinable and narrow the scope. Using filters is recommended for large libraries to improve performance and avoid unintended changes.

---

## Other Correction Commands

```bash
# View correction statistics
chronovista corrections stats

# Discover recurring correction patterns
chronovista corrections patterns

# Export corrections to CSV or JSON
chronovista corrections export --format json
chronovista corrections export --format csv --video-id VIDEO_ID

# Rebuild full transcript text from corrected segments
chronovista corrections rebuild-text --video-id VIDEO_ID --dry-run
```

---

## Common Workflows

### Fix a misspelled name across all videos

```bash
# 1. Preview with word boundaries to avoid false positives
chronovista corrections find-replace \
  --regex --pattern '\brag\b' --replacement 'RAG' --dry-run

# 2. Apply. The full transcript text is updated as part of the correction.
chronovista corrections find-replace \
  --regex --pattern '\brag\b' --replacement 'RAG'
```

### Fix an ASR-split name

```bash
# 1. Find the split in your transcript viewer
#    e.g., "...vector data" + "base, which..."

# 2. Preview the cross-segment fix
chronovista corrections find-replace \
  --cross-segment \
  --pattern 'Data Base' --replacement 'database' \
  --video-id testvid0003 --dry-run

# 3. Apply
chronovista corrections find-replace \
  --cross-segment \
  --pattern 'Data Base' --replacement 'database' \
  --video-id testvid0003

# 4. If wrong, revert (partner segment auto-reverted)
chronovista corrections batch-revert \
  --pattern 'Database' --video-id testvid0003
```

### Bulk fix a pattern across a language

```bash
# Fix all Spanish transcripts where ASR wrote "Data Base"
chronovista corrections find-replace \
  --cross-segment --case-insensitive \
  --pattern 'data base' --replacement 'database' \
  --language es --dry-run
```

---

## Web UI: Batch Find & Replace

The web frontend provides a visual batch correction interface at `/corrections/batch` that mirrors the CLI workflow with additional features.

### Search & Preview

1. Enter a pattern and replacement text
2. Toggle modes: **Regex**, **Case-insensitive**, **Cross-segment**
3. Optionally filter by language, channel, or specific video IDs
4. Click **Preview** to search — up to 100 matches are displayed

Each match card shows:

- **Video title** as a clickable link to the exact segment in the video detail page
- **Channel name** and **timestamp**
- **Before/after preview** with the matched text highlighted (strikethrough for removed, bold for added)
- **Context segments** (previous and next) always visible for verifying accuracy
- **Cross-segment indicator** (amber connector) for matches spanning adjacent segments
- **"Previously corrected" badge** for segments that already have an active correction

### Selection & Apply

- All matches are **selected by default** with individual checkboxes for deselection
- **Select all / Deselect all** controls in the header
- Cross-segment pairs are linked — toggling one automatically toggles its partner
- The **Apply** button shows a live count: "Apply to N selected"
- Clicking Apply shows an **inline confirmation strip** (not a modal) with pattern, replacement, count, and a reminder that corrections can be individually reverted from the video page
- Choose a **correction type** (spelling, proper_noun, word_boundary, etc.) and optional **note**
- **Auto-rebuild** is on by default — full transcript text is rebuilt after corrections are applied

### Result Summary

After applying, a persistent summary shows:

- **Applied / Skipped / Failed** counts with color coding
- **Deep links** to failed segments for individual review
- **Retry** button for failed segments
- Number of affected videos

### Correction Types

| Type | Description |
|------|-------------|
| `spelling` | Non-name orthographic errors (typos, misspellings) |
| `proper_noun` | Names of people, places, or organizations that ASR misrecognized |
| `context_correction` | Right sound, wrong word — ASR picked a valid word that doesn't fit |
| `word_boundary` | Run-together words or wrongly split compounds (e.g., 'alotof' → 'a lot of') |
| `formatting` | Punctuation, capitalization, or spacing corrections |
| `profanity_fix` | ASR garbled or censored profanity that needs restoration |
| `other` | Corrections that don't fit other categories |

---

### Entity Linking

When correcting ASR errors for entity names, you can optionally link the correction to a named entity. This creates entity mentions for every corrected segment, so you don't have to run a separate `entities scan` afterward.

#### How It Works

1. Type a replacement in the "Replace with" field (e.g., "RAG")
2. The **entity autocomplete** appears below, showing matching entities from your database
3. Select an entity to link — a **pill/badge** appears showing the entity name and type
4. Click the external link icon on the pill to view the entity detail page (opens in a new tab)
5. Click **×** on the pill to remove the entity link and revert to plain text replacement

#### Mismatch Warning

If the replacement text does not match the selected entity's canonical name or any of its registered aliases, an **amber warning** appears:

> ⚠️ "RAG" is not the canonical name or a registered alias for this entity.
> The entity link will still be recorded, but future scans may not match this form.
> To add it as an alias, click the 🔗 icon above to open the entity detail page. Or proceed as-is.

This warning is **non-blocking** — you can still apply the correction. But the unregistered text form won't be picked up by `entities scan` later.

To resolve the mismatch, open the entity detail page and add the replacement text as an alias (e.g., add "RAG" as a `name_variant` alias for "Retrieval Augmented Generation").

#### What Happens on Apply

- Entity mentions with `detection_method=user_correction` are created for each corrected segment
- Only the occurrences the correction changed are recorded; the same words elsewhere in the segment, which you did not correct, are left to a scan
- Each mention covers the entity's whole name where it occurs (its canonical name or an alias), so correcting only a misheard surname records the full name, as a scan would
- An occurrence that already has a mention of the same entity is not recorded again
- Mentions are created within the same transaction as the correction (wrapped in a savepoint — mention failure does not roll back the correction)
- A `correction_id` FK links mentions back to the correction that created them

Any correction, with or without an entity, also keeps the segment's existing mentions in place: an edit before a mention moves its stored position, and a mention whose own words the edit replaced is removed.

#### What Happens on Revert

- When you revert a correction (from the video page or a batch revert), the entity mentions that correction created are deleted
- The segment's other mentions move back with the restored text
- Mention counters are recalculated after deletion
- Mentions created by `entities scan` (`detection_method=rule_match`) are not affected by correction reverts

#### Entity Linking is Optional

The autocomplete is always optional. You can still type plain replacement text without selecting an entity. Entity linking only applies to the batch corrections page — the inline segment editor does not support it.

---

## Web UI: Batch History

View and manage past batch correction operations at `/corrections/batch/history`.

### Viewing Past Batches

The batch history page shows a paginated list of all batch operations, sorted by most recent first. Each entry displays:

- **Pattern and replacement** used in the batch
- **Correction count** (number of segments affected)
- **Actor** who submitted the batch (e.g., `user:batch`)
- **Timestamp** of when the batch was applied

Pagination controls at the bottom let you navigate through older batches.

### Reverting a Batch

Each batch entry has a **Revert** button that steps back the segments the batch corrected, where the batch's correction
is still the one on top (as `batch-revert --batch-id` does).

| Outcome | Behavior |
|---------|----------|
| Success | A status message shows the reverted and skipped counts, plus "Corrected again after the batch" and "History needs repair" when they are not zero |
| Already reverted (409) | An error message indicates the batch has already been fully reverted |
| Not found (404) | An error message indicates no corrections exist for that batch ID |

---

## Web UI: ASR Error Patterns Dashboard

The diff analysis page at `/corrections/diff-analysis` surfaces recurring ASR misrecognition patterns extracted from your past corrections.

### How It Works

The dashboard aggregates word-level diffs from all previously applied corrections and groups them by error token and canonical (corrected) form. Each row shows:

- **Error token** — the original ASR-produced text (e.g., "Data Base")
- **Canonical form** — the corrected text (e.g., "Database")
- **Frequency** — how many times this specific correction has been applied
- **Remaining matches** — how many un-corrected instances of the error token still exist in your transcripts
- **Entity association** — if the canonical form matches a named entity, the entity name is shown

### Sorting and Filtering

- Results are sorted by **remaining matches** descending, so actionable patterns appear first
- **Client-side filter**: type in the search box to filter rows by error token text (instant, no server request)
- **Server-side filter**: filter by entity name using the entity filter input (debounced — waits for you to stop typing before querying the server via the `entityName` query parameter)
- **"Show completed" toggle**: when off, patterns with zero remaining matches are hidden; when on, all patterns are shown (including fully corrected ones)

### Find & Replace Action

Each row has a **Find & Replace** button that navigates to the batch corrections page (`/corrections/batch`) and pre-fills the form with:

- The error token as the search pattern
- The canonical form as the replacement
- Regex mode enabled with `\b` word boundaries wrapping the pattern (e.g., `\bData Base\b`)

This lets you quickly apply a known correction pattern to all remaining instances.

---

## Web UI: Cross-Segment Candidates Panel

The Find & Replace page (`/corrections/batch`) includes a collapsible **Cross-Segment Candidates** panel that shows AI-suggested corrections for names split across adjacent transcript segments.

### How It Works

Candidates are discovered by analyzing your existing correction history. When the system finds a recurring correction pattern (e.g., "Data Base" corrected to "Database" at least 3 times), it scans for uncorrected segment pairs where that same error is split across a boundary.

Each candidate shows:

- **Segment pair text** — the text of both adjacent segments
- **Proposed correction** — the corrected form derived from the pattern
- **Source pattern** — the original error text that was matched
- **Confidence score** — how likely the match is correct (0.0 to 1.0)
- **Partially corrected flag** — whether one of the two segments already has a correction

### Using Candidates

- Click a candidate to **pre-fill the find-replace form** with the source pattern and proposed correction, with cross-segment mode enabled
- The panel **auto-collapses** when you click Preview to run a search, keeping the focus on your results
- Expand the panel again at any time to browse other candidates

---

## Phonetic ASR Variant Suggestions

The entity detail page includes a collapsible **Phonetic ASR Variants** section that helps you discover transcript text that may be a phonetic misrecognition of the entity's name.

### How It Works

The system scans transcript segments from videos where the entity is mentioned, extracts N-grams, and scores them against the entity's canonical name and aliases using phonetic similarity algorithms (Soundex, Metaphone). Results are lazy-loaded when you expand the section.

Each suggested variant shows:

- **Original text** — the N-gram from the transcript that looks like a phonetic match
- **Proposed correction** — the entity name (or alias) it likely represents
- **Confidence score** — a weighted score between 0.0 and 1.0
- **Evidence description** — a human-readable explanation of why the match was flagged
- **Video title** — the video where the variant was found

### Confidence Threshold

A slider lets you adjust the minimum confidence threshold (default 0.5). Lower values show more results with more false positives; higher values show fewer, more confident matches.

### Actions

Each variant has two action buttons:

- **Register as Alias** — adds the original text as a new alias on the entity, so future `entities scan` runs will detect it automatically
- **Find & Replace** — navigates to the batch corrections page with the original text as the search pattern and the proposed correction as the replacement, with regex mode and `\b` word boundaries enabled
