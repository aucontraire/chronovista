# Find novel relationships

The **novel-relationship candidate queue** surfaces pairs of entities that appear
together across your videos but have **no recorded Wikidata relationship** between
them — candidate relationships your knowledge graph does not yet know about. It is a
read-only measurement surface: a row proposes a *candidate*, nothing more.

## Generate the queue

Generation is an operator command (the only writer — the browser and API are
read-only):

```bash
# Preview: compute and report counts, write nothing
chronovista candidates relationships generate --dry-run

# Populate (or refresh) the queue
chronovista candidates relationships generate
```

Re-running is safe and idempotent: a still-qualifying pair is updated in place
(keeping its identity), new pairs are added, and pairs that no longer qualify are
removed. Only one generation runs at a time per channel.

A pair you reviewed before it was a candidate keeps its verdict when a run makes it one: the run
moves the verdict onto the new candidate, with its reviewer and date, and reports how many it
moved. If the candidate somehow already holds a different verdict, the run changes neither and
reports the pair as left; `chronovista audit-invariants --check V1` lists those pairs.

## View the queue

- **Browser:** open the **Relationships** page (under the Entities group). Rows are
  ranked strongest-first; each links to both entities, with its evidence.
- **API:** `GET /api/v1/relationship-candidates` (ranked, paginated). Query
  params: `limit`, `offset`, `eligible_only`, `min_support` (never below 5).

### The queue shows its top 500 (the "head")

The queue is **scoped to its top 500 rows** — its *head*. Measurement found that genuine
relationships concentrate at the top of the ranked list while the long tail is mostly topical
co-occurrence, so every consumer (page, API, counts) shows only the head. The rest is still
stored — nothing is deleted — just not shown; the cutoff is a tunable read parameter.

So you see the strongest 500 candidates, honestly labelled: the response reports `total` (how
many are in the head), `total_before_scoping` (how many qualified in all), and `head_cutoff`
(500), and the page shows "top 500 of N". Within the head, rows are ordered by **lift**, then by
**corroboration** (so equally-strong pairs with more shared structural support rank higher), then
by a stable tiebreak so the ordering never flickers.

## Read a candidate

Each row shows:

- the **two entities** (each a link to its detail page);
- **shared videos** — how many of your videos mention both;
- **lift** — the size-normalised association strength the queue ranks by (strongest
  first); a high lift on a small shared count is the strongest signal, not an
  artifact;
- a **corroboration** indicator — how many captured properties the pair shares;
- a **measured-precision** badge when both entities have a typed profile (a trust
  signal, not a filter — all qualifying pairs are listed).

## What qualifies as a candidate

A pair qualifies when it co-occurs on the **title + description** channel with
**lift ≥ 5** and **at least 5 shared videos**, and has **no typed Wikidata tie** (no
direct edge, no shared membership, no shared country / place of birth / headquarters).
The ranking applies no further support floor by design.

## What it is for

The queue is a measurement instrument: look at the top of the ranked list and judge
whether these are real relationships worth capturing. The page asserts nothing and
writes no verdicts — it exists to inform whether a full confirm/reject workflow is
worth building.

## Import review verdicts (one-time)

Verdicts from a review done outside the app are brought into the library with one
command. It is a one-time import: after it, the library is the only record of your
verdicts, and the graph's reviewed layer is rebuilt from it at each graph reload.

```bash
# Preview: read the file and the library, report what would be written, write nothing
chronovista candidates relationships import-verdicts --file verdicts.jsonl --dry-run

# Import
chronovista candidates relationships import-verdicts --file verdicts.jsonl
```

The file is JSON Lines, one verdict per line, keyed by the two entity ids; names in it
are ignored. A pair that is a candidate gets its verdict on the candidate row; any other
pair is kept in a separate pair-verdict record, and every reader looks in both. The
command prints its target database first, then per-record counts of verdicts written,
unchanged and skipped (a pair whose entity no longer exists is skipped).

- The whole file is validated before anything is written, and the write is one
  transaction, so a failure leaves nothing changed.
- The dry run's report equals the real run's.
- Running it again changes nothing.

| Exit code | Meaning |
|---|---|
| 0 | Success, including nothing to do |
| 1 | The file is unreadable or malformed, a pair is out of order or listed twice, or the database refused a write |
| 2 | A candidate already holds a different verdict from another source; nothing is written |

Afterwards, `chronovista audit-invariants --check V1` confirms each pair's verdict has
one home.
