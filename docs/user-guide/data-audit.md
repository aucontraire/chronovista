# Check your data before and after a change

`chronovista audit-invariants` checks that your library's data obeys the rules chronovista depends on, and tells you,
for each rule, whether it holds or how many rows break it. Use it as a gate around anything that changes data in bulk:
a repair, a full rescan, a batch correction, a backfill.

The audit only reads. The database itself refuses writes for the whole run, and every check sees the same moment of
your data, even while the app is in use. You can run it against your real library at any time.

Each check verifies one rule in the [system invariants](../architecture/invariants.md) register. That page explains
what each rule means and why it exists.

## See what your library looks like now

```bash
chronovista audit-invariants
```

```text
Invariant audit — 10 checks, 2026-11-27 16:20 UTC

  VIOLATED  T1-correction-flag           80           (0.6s)
  holds     C3-entity-counters                        (1.2s)
  ...

5 hold · 5 violated · 0 error
```

A full run takes a couple of minutes on a large library. Most of that is `M1-mention-reads`, which reuses the mention
repair's own analysis. To run only some checks, name them, or name a register entry to run all of its checks:

```bash
chronovista audit-invariants --check G1-alias-placement
chronovista audit-invariants --check T1        # both T1 checks
chronovista audit-invariants --list            # every check and its rule; runs nothing
```

## Gate a change: save, change, compare

A total on its own can hide harm. A repair that fixes 10 rows and breaks 3 others shows a smaller total, which looks
like progress. Compare against a saved run instead, which names exactly what is new:

```bash
# 1. Before the change
chronovista audit-invariants --save backups/audit-before.json

# 2. The change, for example
chronovista entities repair-mentions

# 3. After it
chronovista audit-invariants --compare backups/audit-before.json
```

The comparison reports, for each check, how many violations were resolved and how many are new:

```text
  T1-correction-flag     resolved 80   new 0
  G1-alias-placement     resolved 0    new 2   e.g. 0193…, 0193…
```

It **fails when anything is new**, even if that check's total went down. Violations that were already there before
the change don't fail it, so a known problem doesn't block unrelated work.

**Keep saved runs out of the repository.** They hold the keys of the rows that break each rule, and some keys are video
IDs from your library. `backups/` is ignored by git. The command refuses to save into a tracked folder unless you pass
`--force`.

## Repair transcript metadata

Each transcript stores three facts derived from its segments: whether it has corrections, how many, and its full text.
Before 0.134.0 some correction paths left them out of date, which the `T1` and `T7` checks report. Repair them once,
bracketed by the audit:

```bash
# 1. Back up the database first, then save a run
chronovista audit-invariants --save backups/audit-before-repair.json

# 2. See what would change: counts only, nothing written
chronovista corrections repair-metadata --dry-run

# 3. Repair
chronovista corrections repair-metadata

# 4. Confirm: T1 and T7 resolved, nothing new
chronovista audit-invariants --compare backups/audit-before-repair.json

# 5. Optional: a second run reports nothing to repair
chronovista corrections repair-metadata
```

The dry run reports exactly what the real run then writes, field by field. The repair touches only those three
fields, and only where they disagree with the segments. A transcript you never corrected keeps the text it was
downloaded with. The repair commits in chunks; if it stops on an error, it says how many transcripts it had already
written, and running it again finishes the rest.

**What the correction count means.** It is the number of segments corrected *now*, not the number of edits. Correcting
a segment twice adds a version to its history but leaves the count the same, and reverting a segment to its original
text lowers it by one.

## Repair correction history

Since 0.140.0 a revert is an editor's undo, and each revert records which correction it undid (see
[A revert is an undo](corrections.md#a-revert-is-an-undo)). Reverts written by earlier versions carry no such record,
and two corrections applied to one segment at the same moment could both be stored as its first version. The `T8`
check reports those segments, and a revert on them is refused until this repair has run. Run it once, bracketed by the
audit:

```bash
# 1. Back up the database first, then save a run (with the release you are upgrading from)
chronovista audit-invariants --save backups/audit-before-history.json

# 2. See what would change: counts only, nothing written
chronovista corrections repair-history --dry-run

# 3. Repair
chronovista corrections repair-history

# 4. Confirm: T8 holds, nothing new
chronovista audit-invariants --compare backups/audit-before-history.json

# 5. Optional: a second run reports nothing to repair
chronovista corrections repair-history
```

For each segment that needs it, the repair:

- **resolves duplicate records** first: one copy stays, and each extra copy gets a repair record that undoes it without
  changing the text (the entity mentions it created move to the copy that stays);
- **links each older revert** to the correction it undid, judged by where the revert left the text;
- **keeps a revert that undid a revert** (an old bug made repeated reverts toggle between two texts) as a repair record,
  since a correction can be undone only once;
- **resets** a segment whose stored text or flag differs from what its repaired history says, through the same write
  path a revert uses, and adds a repair record saying so.

Each segment is its own transaction: one that fails is rolled back and counted, and the rest go on. A segment whose
history the repair cannot follow is left as it is and reported as unlinkable. Only when no segment failed and none was
unlinkable does the repair validate the database rule that every revert says what it undid; until then the last line
says why not. The dry run reports exactly what the real run then does.

## Reclassify stumbled-over names

Before 0.136.0 a name the speaker stumbled over (*"Quade uh Marlowe"*) was stored as its spoken words and never
counted. `entities repair-mentions` reclassifies those rows. Which kinds of stumble count (repeat, filler, false start)
is decided by the release you are running, after a precision review; it changes no setting of yours. Bracket the run
with both audits, because it raises counts and the mention audit is the one that would show a count falling:

```bash
# 1. Back up the database first, then save both audits
chronovista audit-invariants --save backups/audit-before-stumbles.json
chronovista entities audit-mentions --save backups/mentions-before-stumbles.json

# 2. See what would change: counts only, nothing written
chronovista entities repair-mentions --dry-run

# 3. Reclassify, then run it again: the second run writes nothing
chronovista entities repair-mentions
chronovista entities repair-mentions

# 4. Confirm: nothing new broken, and nothing that counted stopped counting
chronovista audit-invariants --compare backups/audit-before-stumbles.json
chronovista entities audit-mentions --compare backups/mentions-before-stumbles.json
```

Read the dry run's stumbled-mention lines before the real run. "Reclassified" rows start counting; rows of a kind
that does not count give way to the clean name inside them or go; rows "not found again" are left as they were and
are worth a look, since the matcher no longer recognises them as a stumble (an alias renamed since, for example). Run
it while no scan or batch correction is running. If the mention audit reports anything lost, restore the backup.

## Repair tag aliases and counts

The `G1` check reports tag aliases that sit on a merged tag, or whose normalized form differs from their tag's. The
`G3` check reports tags whose stored alias or video count differs from a recount. Before 0.135.0 the orphan repair
moved aliases without recounting, and some paths left an alias's form behind its tag's. Repair both once, aliases
first, because re-pointing an alias changes its new tag's counts:

```bash
# 1. Back up the database first, then save a run
chronovista audit-invariants --save backups/audit-before-tags.json

# 2. Aliases (G1): see what would change, then repair
chronovista tags repair-orphans --dry-run
chronovista tags repair-orphans

# 3. Counts (G3): see what would change, then repair
chronovista tags recount --dry-run
chronovista tags recount

# 4. Confirm: G1 and G3 resolved, nothing new
chronovista audit-invariants --compare backups/audit-before-tags.json
```

**What `repair-orphans` does.** It re-points each alias on a merged tag to the tag that merge points to, and lists
them. It gives every alias of an active or deprecated tag its tag's form, and reports those as a count only. Then it
turns on the database check that keeps aliases and their tag's form in step:

- **"Constraint validated."** The database now refuses an alias whose form differs from its tag's. A merge or split
  that would create one is refused with a message naming the `G1` check, and nothing is written.
- **"Constraint not validated: N aliases still violate it."** Some aliases could not be fixed; the command exits 1.
  Run `chronovista audit-invariants --check G1` to see them.
- **"Constraint validation failed."** The repairs are committed and the check is left off; the command exits 1. Run it
  again.

A dry run says whether the check would be validated, and writes nothing. `chronovista tags undo <operation-id>`
restores the re-pointed aliases. It leaves the form fixes in place, because undoing them would recreate a mismatch the
database now refuses, and says how many it left.

**What `recount` does.** It recounts every active tag with the same queries the `G3` check uses, so the dry run
reports exactly what the real run writes. A tag with no aliases or no videos is written as 0. Merged tags keep their
counts as they were when they were merged, and deprecated tags are left as they are. A second run prints "All counts
are correct."

Entity counts need no repair: from 0.135.0 they are recounted whenever their mentions or names change.

## Read the result

| Exit status | Meaning |
|---|---|
| 0 | Every check holds; with `--compare`, nothing is new |
| 1 | A rule is broken; with `--compare`, something is new |
| 75 | A check could not run, or (with `--compare`) a check could not be compared and is broken now |
| 2 | The command was used wrongly: an unknown check, an unreadable baseline, or a missing folder |

**A check that could not run** shows `ERROR` with the database's reason, such as a statement that ran past the time
limit. It never shows as `holds`: a check that didn't run must never look clean. The other checks still run.

**"Not compared"** means the check can't be compared with the saved run. The reason is shown:
- it is new since then;
- it errored in one of the two runs;
- its rule has changed since the run was saved (rule changed: v1 → v2).

Save a fresh baseline before the next change.

**Keys** in the comparison are internal row IDs. Keys built from video IDs (the transcript checks) are hidden unless you
pass `--show-keys`, so the output is safe to paste. With `--show-keys`, don't paste it anywhere public.

## Where the checks come from

Each check uses the rule the application itself uses. For example, the entity counters are compared with a recount by
the exact function that writes them, and the stored transcript text by the rule that rebuilds it. A check therefore
can't disagree with the code it watches. The [register](../architecture/invariants.md) names each rule's home.
