# Fix an entity that matches the wrong things

Entity detection is rule-based: a name and its aliases are matched against
transcripts, titles and descriptions. When an alias collides with ordinary
language, that produces mentions the entity never earned.

This guide covers the loop for fixing it — **see the evidence, decide, rebuild**
— and, importantly, when *not* to reach for each tool.

## Recognising the problem

The signal is a mention count that looks too high for how often the subject
actually comes up, especially for an entity whose short name is also a word:
*Hope*, *Faith*, *Grace*, *Will*, *Summer*, *Justice*, *River*.

Open the entity's detail page and look at the videos it claims. If titles appear
that have nothing to do with the subject, the alias is over-matching.

## Step 1 — read the evidence

Every machine-detected mention stores a **context snippet**: roughly 150
characters of the surrounding text. That snippet is the whole basis for the
decision, because the matched text alone cannot distinguish a name from a word —
both are the same string.

```sql
SELECT mention_text, mention_source, mention_context
FROM entity_mentions
WHERE entity_id = '<entity-uuid>'
  AND detection_method = 'rule_match'
ORDER BY random() LIMIT 20;
```

Sample rather than skim, and sample from **transcripts specifically** — they are
usually the largest source, and they behave differently from titles.

!!! note "Contexts are stored from the corrected transcript"
    Where a segment has a correction, the snippet comes from the corrected text,
    so what you read is what the app displays. Accents are preserved as written.

## Step 2 — choose the right tool

Four tools, and picking the wrong one costs you real mentions.

### Exclusion patterns — for a handful of known phrases

Good when the false positives cluster into a few recognisable collocations —
a place name that contains the entity name, a fixed idiom.

Bad when the alias is simply an ordinary word. You cannot enumerate every
construction English will put it in, and a pattern list that is *nearly*
complete still leaks.

### Match case — for an alias where capitalisation separates the two senses

The **Match case** switch on an alias row restricts that one alias to its exact
capitalisation. It applies to that alias only; the entity's other aliases and its
canonical name are unaffected.

**Check the evidence before using it.** Whether case is a reliable discriminator
differs per entity, and it is not predictable from the alias text:

| What the contexts show | Right call |
|---|---|
| lowercase occurrences are nearly all the ordinary word | **Match case** removes a lot of noise cheaply |
| lowercase occurrences are mostly the subject, just uncapitalised | **Leave it off** — you would discard real mentions |

The second case is common and easy to miss. Automatic transcription drops
capitalisation from proper nouns often enough that in a real library, one entity
had 36 lowercase occurrences of which only 3 were genuinely the ordinary word —
turning on Match case there would have lost far more than it saved.

### Removing or editing the alias — when it earns nothing

If nearly every match is wrong and the subject is reliably named some other way,
**delete** the alias. Each alias row on the entity detail page has a **Delete**
control that confirms first and shows how many mentions the alias has matched —
check that count, because if the short form is how people actually refer to the
subject, removing it discards most of your coverage. From the CLI:

```bash
chronovista entities remove-alias "<entity name>" --alias "<alias text>"
# ...or by id:
chronovista entities remove-alias "<entity name>" --alias-id <alias-uuid>
```

Deleting an alias **in the app** also removes its **auto-detected** mentions, so
the associations don't linger as a phantom after the rule that created them is
gone. Mentions you added **by hand** and those derived from your **transcript
corrections** are kept — those are deliberate, not alias output. The delete
confirmation shows how many auto-detected associations will be removed.

The CLI's `remove-alias` is lighter: it **keeps** the alias's mentions, and they
stop counting because their text is no longer one of the entity's names. A
mention of a name the speaker stumbled over (*"Bel uh Quorne"*) is treated the
same way: its text was never a name, so the CLI turns it back into a plain row
that no longer counts, and the app's delete removes it with the rest.

!!! note "The **Primary** alias is the entity's own name"
    One alias row usually carries a **Primary** badge — it is the alias equal to
    the entity's own (canonical) name, kept so the name is matched like any other
    alias. You can still delete it, and the delete is undoable, but its
    confirmation is distinct and stronger, because removing the entity's own name
    is almost always unintended. Deleting it does **not** discard mentions: they
    also match the canonical name, so they stay — the delete just removes the
    redundant alias row. That includes mentions where the speaker stumbled over
    the name. The badge is shown for whichever alias matches the
    *current* canonical name, so after a rename the (now stale) old self-alias is
    no longer marked.

**Changed your mind? Undo it.** An alias deletion is reversible: right after a
delete, an **Undo** appears on the entity page, restoring the alias and exactly
the mentions the deletion removed (the entity's counts return with them, and the
alias's own count is recomputed). The
deletion is recorded as an operation, so the undo is precise; it is refused only
if you have since re-created an alias with the same name — resolve that and it
succeeds. Under the hood the undo is the standard operation-undo endpoint,
`POST /api/v1/entities/operations/{operation_id}/undo`, given the id the delete
returned.

Removal is precise because each auto-detected mention records the alias that
produced it — so a delete targets exactly that alias's mentions, even after the
alias has been renamed. Mentions detected before that link was recorded fall
back to matching by folded text; a one-time backfill populates the link for
historical mentions where it is unambiguous:

```bash
chronovista entities backfill-alias-links            # dry-run: reports counts
chronovista entities backfill-alias-links --apply    # write the links
```

If the alias is only mistyped or mis-categorised, **edit** it instead of deleting
and re-adding. The alias row has an edit control for its text and type, and the
CLI mirrors it:

```bash
chronovista entities edit-alias "<entity name>" --alias "<current text>" \
  --new-name "<corrected text>" --new-type nickname
```

A rename is re-normalized and re-checked against the entity's other aliases, so
it cannot create a duplicate.

### Suppress a recovered ASR-match form — when the noise is a garble, not a name

Some false positives do not come from a name or alias at all, but from a
**recovered ASR-error form** — a garble the scan was told stands for the entity
(see [Name Matching, ASR Recovery & Arbitration](../architecture/entity-name-matching.md)).
If the evidence from Step 1 shows the offending mentions carry
`detection_method = 'asr_match'`, and the garble is a common phrase or a collision
with something else, the right lever is that form's `usable_as_match_pattern` flag:
setting it to `false` suppresses the form from matching while keeping it available
to corrections discovery, so you lose the false recoveries without discarding the
form itself. A `suppression_reason` records whether the verdict is permanent
(`zero_signal`) or provisional (`mostly_false_redundant`).

Reach for this only when the noise is specifically an `asr_match` recovery — an
exclusion pattern or match-case switch is the wrong tool there, and removing a
real name or alias would cost clean matches. This is a reviewer/data-layer control
today; there is no CLI or UI switch for it yet. Like the other tools, it is
**prospective** — the existing false mentions clear on the next rebuild/rescan
(Step 3), not immediately.

## Step 3 — rebuild

**Changing a rule does not change existing mentions.** Matching is applied when a
scan runs, and an incremental scan only *adds* — it never retracts what an
earlier rule matched. So any subtractive change needs a full rebuild.

Press **Scan for Mentions** on the entity detail page. It always rebuilds rather
than adding, so there is no mode to choose. Toggling **Match case** triggers it
for you.

From the CLI, for one entity:

```bash
chronovista entities scan --full --entity-id <entity-uuid> \
  --sources transcript,title,description
```

!!! tip "Your own work is safe"
    A rebuild deletes and regenerates **machine-detected** mentions only.
    Mentions you added by hand, and those derived from your transcript
    corrections, are untouched. The rebuild saves one batch of text at a time,
    so a scan that stops partway keeps what it finished and leaves the rest as
    it was. Scan again to complete it.

A scan of one entity usually takes seconds: the database first finds the text
that could hold one of its names, and only that is read. An entity mentioned tens
of thousands of times can take a minute or more.

You can leave the page while it runs. The scan runs on the server, and the page
picks it up again when you come back or reload. Its result stays until you
dismiss it or leave, and is shown once. Restarting the server stops a running
scan, so press the button again after a restart.

**Scan incomplete** means some text could not be scanned. What the scan did
reach is saved, and mentions in the rest are as they were before, so scan again.
If it keeps happening, the server log says which batch failed and why.

If the page says that the scan **stopped because of an error**, it did not reach
the end. What it had saved is kept and the page shows the new counts, so scan
again. The server log has the full error.

## Step 4 — confirm

Re-read the contexts from Step 1. The false positives should be gone and the
genuine mentions still present — the second half matters as much as the first,
since a rule that removes everything is not an improvement.

## What this doesn't solve

**A name that is genuinely ambiguous in the same casing** — two different people
with the same name, or a word used as both a name and a noun with identical
capitalisation. Neither exclusion patterns nor case sensitivity separates those,
because the text really is identical. Those need manual review of individual
mentions.

## The opposite problem

This page is about an entity matching **too much**. If yours matches too
*little* — a video count stuck far below what you expect, or an empty "Appears
with" panel — the cause is usually a missing tag rather than a missing alias, and
no amount of alias work will fix it. See
[Make an entity count the videos its tags are on](entity-tags.md).

The two are genuinely different relationships:
[Tags and aliases are not the same thing](../architecture/tags-and-aliases.md).

## See also

- [Make an entity count the videos its tags are on](entity-tags.md) — when the problem is missing associations, not over-matching
- [Find entity intersections](entity-intersection.md) — querying entities once they are accurate
- [Correct transcripts](corrections.md) — fixing a misheard name so its mentions are found at all
- [Run the REST API](rest-api.md) — doing any of this programmatically
