# See how two entities connect

Ask how any two entities in your library are connected and get an **honest** answer — every
kind of link that exists between them, labelled for what it is, and a plain "no meaningful
connection" when there isn't one.

## Overview

`chronovista graph connect <a> <b>` answers one question: *how are these two entities
connected?* It searches a dev-scoped graph built from your library and the knowledge base, and
returns, strongest kind first:

- a **reviewed verdict**, if a human has judged the pair;
- an **asserted** chain — a composed path of stated knowledge-base facts (`A → … → B`);
- a **shared affiliation** — both relate to one knowledge-base node (`both → «X»`);
- a **shared category** — both sit under one Wikipedia category;
- **co-occurrence** — they appear together in your transcripts, titles/descriptions, or tags.

Everything is read-only. The command never changes a mention, an entity, or the graph.

There are two ways to ask the question, and they read **different graphs**:

- **The `chronovista graph connect` CLI** reads a **dev-scoped** Neo4j you stand up yourself (the
  steps below). It is not part of the production stack.
- **The web Connection Explorer** (at `/connections`, documented under
  [In the web UI](#in-the-web-ui)) is served by the production app against the **production** Neo4j
  that now ships in the main Docker stack. You do not stand that one up by hand — it comes up with
  the rest of the stack.

Both are read-only, and both answer the same question with the same honest states; they differ
only in which graph they read and how you reach them.

!!! warning "The CLI path is dev-scoped"
    The `chronovista graph connect` command reads a local Neo4j graph you stand up yourself (the
    [prerequisite](#prerequisite-stand-up-the-dev-graph) below), built from a read-only snapshot of
    your data. The web explorer is the production-served path and needs no manual graph — see
    [In the web UI](#in-the-web-ui).

## Prerequisite: stand up the dev graph

The explorer reads a Neo4j container, not your Postgres database. Start it and load it once:

```bash
# start the dev Neo4j (a profile on the dev compose stack)
docker compose -f docker-compose.dev.yml --profile graph up -d neo4j-dev

# load entities, the knowledge-base layer, categories, and reviewed verdicts
./scripts/graph/reload_all.sh
```

`reload_all.sh` reads your data read-only and writes only to the local graph. If the graph
isn't running when you query, the command tells you so and exits cleanly — it never hangs or
prints a stack trace.

Each loader reports the edges it wrote. If you run one loader on its own after adding entities,
it can print `(N rows skipped: endpoint not in graph; a full reload adds the missing nodes)`:
only the first step adds entities to the graph, so a later step has nowhere to attach their
edges. That is a warning, not a failure; a full `reload_all.sh` writes them.

## Run a query

Pass two entities, each an **exact name or an entity id**:

```bash
chronovista graph connect "Entity A" "Entity B"
```

A pair with a real knowledge-base tie reads like this (names are placeholders):

```
Entity A  ↔  Entity B
  asserted: Entity A —[FOUNDER]→ «Org X» ←[BOARD_MEMBER]— Entity B  (score 4.8)
  shared affiliation: both → «Award Y»  (AWARD_RECEIVED, score 13.9)
  shared category: via «A narrow shared category»  (score 47.8)
  listed by connection kind; a score ranks within its kind, not across
  co-occurrence (distinct channels, listed by type — not ranked):
  mentioned in the same videos (transcript): Entity A —[CO_OCCURS_TRANSCRIPT]→ Entity B
```

## Read the result honestly

A few deliberate choices make the output trustworthy rather than impressive:

- **Order is by kind, not strength.** A composed `asserted` chain is listed before a shared
  category, but the per-line **scores are within-kind only** — a chain's `score 4.8` and a
  category's `score 47.8` are on different scales and must not be compared. The explorer says
  so on its own line.
- **"Both → «X»" is not a chain.** When A and B both point at the same node, that's a *shared
  affiliation* (co-membership), rendered with "both → «X»" — never dressed up as a directed
  chain that would imply one is a member of the other.
- **A catch-all grouping is dropped, not shown.** If the only thing two entities share is a
  near-universal category ("both are living people"), it contributes nothing and is **not
  emitted** — you'll see a genuine weaker connection instead, or an honest none.
- **Absence is qualified.** When there's no knowledge-base path, the result says whether that
  looks like an *enrichment gap* (one endpoint has barely any KB edges) or a genuine
  non-relationship, and notes the hop bound it searched within:

```
Entity A  ↔  Entity B
  mentioned in the same videos (transcript): Entity A —[CO_OCCURS_TRANSCRIPT]→ Entity B
  no asserted KB path within 4 hops — KB coverage: «Entity A» 1, «Entity B» 40 edges
  ↳ «Entity A» is barely in the knowledge base — likely an enrichment gap, not a stated non-relationship
```

!!! note "Reviewed as coincidental"
    If a human reviewed the pair's co-occurrence as *coincidental*, those co-occurrence lines
    are suppressed and replaced by a "reviewed as coincidental" note — the human judgment wins
    over the raw signal, but never suppresses an asserted or category tie.

## Options

| Option | Effect |
|---|---|
| `--max-hops N` | Hop budget for the asserted chain search (default 4, minimum 1). |
| `--max-category-size N` | A tractability bound: ignore shared categories larger than `N` (default: no cut — broad categories already self-suppress). |
| `--json` | Emit the full result as JSON — a stable, self-describing shape (kinds, scores, `kb_degree`, `any_truncated`, `reviewed_verdict`) for scripting. |

!!! tip "Scripting"
    The `--json` output always carries the per-endpoint `kb_degree` and the `any_truncated`
    flag even when the human output summarises them, so a script can distinguish "searched and
    found nothing within the bound" from "one endpoint is under-enriched".

## When the graph is down

Every failure is a clean, non-zero exit with a clear message — never a traceback:

- graph not running / unreachable / timeout / auth → "Graph unavailable" + how to start it;
- a name that matches several entities → the candidate ids, so you can re-run by id;
- a well-formed id that isn't loaded → "not in the loaded graph" (it may be stale);
- a name that matches nothing → "no entity named …".

## In the web UI

The web Connection Explorer answers the same question in the browser, with an interactive graph and
an equivalent table. It lives at **`/connections`** and is served by the production app against the
production Neo4j in the Docker stack.

The graph is built from your database on demand. Build it once — and re-run whenever you want to
refresh it from newer data:

```bash
make graph-reload
```

The loader runs **inside the app container** (production Neo4j publishes no host ports), reads your
database read-only, and rebuilds all four layers. Until it has been built, the page honestly reports
*"not available yet"* and names this step — never a false *"no connection."*

### Open it and pick two entities

1. Go to **`/connections`** (for example `http://localhost:8765/connections`).
2. In **Entity A**, type at least two characters and pick an entity. The picker lists
   **graph-present entities first**; an entity that is in your library but *not in the current
   graph* is shown but **disabled** with a "not in current graph" note, so you are never led into a
   guaranteed dead end.
3. Pick **Entity B** the same way. The result loads as soon as both are chosen (and they differ).

!!! tip "Jump straight from an entity's 'Appears with' panel"
    Every row of the **Appears with** panel on an entity detail page has a **"How do these
    connect?"** action. It opens `/connections` with *both* endpoints already filled in — the page
    carries them in the address as `?a=<id>&b=<id>`, so the link is shareable and reproduces the
    same query.

### Read the graph

- The graph is an **interactive node-link view**: the two entities are the endpoints, with the
  connecting neighbourhood between them. Pan and zoom to explore; a **colour key** explains the
  encoding (and is also shown in full-screen).
- **Nodes are colour-coded by entity type** — person, organization, place, work, event, and so on —
  with the key naming every type currently on screen. Two structural node kinds read as muted
  neutrals, kept visually distinct from the typed colours: a **shared-category** node (a sand
  diamond, **sized by its specificity** — a narrow, meaningful category is drawn larger than a broad
  one) and a **reference value that is not an entity in your library** (a muted sage node with a
  dashed outline — the target of a fact such as *educated at* or *position held*). Entities whose
  type is uncategorised fall back to a neutral grey.
- **Nothing depends on colour alone.** Connection kind is shown by **line style** — a solid line is
  a knowledge-base relationship, a dotted line is a shared category, and a dashed curve is the
  **co-occurrence overlay**. Node **role** is shown by **shape**, every node carries a **text
  label**, and the equivalent table below conveys everything the graph does — so the colour coding
  is an extra channel for reading the graph, never the only one.
- When both entities are chosen, each gets a small card with a link to its **external record** (or a
  **"Look up on Wikidata"** fallback when it isn't enriched yet) and its internal **Entity page** —
  available while you explore, not only on a "no connection" result.
- **Co-occurrence is a separate overlay**, drawn as a distinct dashed curve between the endpoints —
  never folded into the knowledge-base path, and shown even when a knowledge-base path also exists.
- Below the graph is an **equivalent table** (source, relationship, target, kind) built from the
  same data as the graph, so the two can never disagree. The table is the **keyboard and
  screen-reader path**: a "Skip to table" link jumps to it, and it conveys every node and edge the
  graph shows. A very large result hides the graph (to stay readable) and shows the table alone —
  tighten the controls if that happens.

### Tune the search

Two controls bound the result:

| Control | Effect |
|---|---|
| **Reach (hops)** | How far the knowledge-base search looks between the two entities. Minimum **3** (a lower reach reliably returns nothing, so it is not offered); default **3**. |
| **Largest category size** | The specificity floor — shared categories broader than this are ignored. Default **500**. |

### The five honest states

The web explorer never conflates these outcomes — each reads as itself:

1. **Connected** — the graph and table render the connection. A **human-reviewed *relationship***
   verdict reads as **connected** even when no chain was inferred (a confirmed tie the knowledge
   base may not state yet), shown as a "Reviewed: confirmed relationship" note plus a direct edge.
2. **No knowledge-base connection** — a "no path" result that still shows **each endpoint's
   knowledge-base coverage** (its count of KB facts) and a **link to each endpoint's external
   record**, so you can act on the gap. An endpoint that is not yet enriched gets a **"Look up on
   Wikidata"** fallback link rather than a dead end.
3. **Graph unavailable** — the graph is **rebuilding** ("try again in a few minutes") or has
   **never been loaded / can't be reached** (names the next action). This is never shown as "no
   connection" or as an error.
4. **Not in the current graph** — a chosen entity is valid in your library but absent from the
   current graph (the graph may be **older than your library**). This is distinct from "no
   connection": pick a different entity, or rebuild the graph.
5. **Error** — a generic request failure with a Retry button.

A **"Graph as of &lt;date&gt;"** line shows when the served graph was last built, so you can judge
how current it is.

### The evidence panel

Below the graph and table, the panel shows **where the two entities are discussed together** in your
transcripts: the stretches of speech where both come up within a few seconds of each other. A count
("they share N videos") can't be checked by eye; a passage can. This is where you read what was said,
and where you catch a false match (a name collision, or a common word that is also an entity name).
The panel shows co-mention, never a relationship: you decide what a passage means.

**Choose how close is "close".** The **Mentioned within** selector offers 15, 30, 60 and 120
seconds (30 by default), measured between the starts of the two mentions. Everything follows it: which
videos are listed, how passages are merged, and every count. The choice is saved in the page address,
so a refresh or a shared link reopens the panel with the same window.

**Read the summary first.** For example: *"7 discussion passages across 4 videos, 3 channels; closest
mentions 6 s apart."* A **discussion passage** is a stretch of one video where the two keep being
mentioned within the window of each other. Two discussions ten minutes apart are two passages; rapid
back-and-forth is one. A long, sustained conversation can be a single long passage: that is how the
rule works, not a judgement that it was one topic. A video with transcripts in several languages counts
**once**, and so does each discussion: translations never inflate a count.

**Then read the passages.** Videos come closest-first. Under each video:

- Each passage shows its time range, how many co-mentions it holds, its own closest gap ("closest 9s
  apart"), and the text around its **closest** co-mention, with both names highlighted. The video's
  header line gives the closest gap over all its passages, which is how videos are ordered.
- The segment after each mention is shown dimmed, so a name split across two transcript lines reads
  whole, and it is highlighted on both lines. A "…" marks transcript text left out between the shown
  lines.
- **Open at m:ss** opens the video with the player at that moment and the transcript scrolled there.
- **Other moments in this passage** lists the passage's other co-mentions with both mentions' times,
  for example "0:12 → 0:25 · 13s apart". The link jumps to the earlier one. Several rows can share a
  start time when one mention pairs with several later ones; the second time tells them apart.
- **Also in N other transcripts** shows the same discussion in the video's other languages. The
  language shown first is your preferred one (set under Settings → Languages: fluent first, then
  learning); without a preference, it is the language with the closest co-mention.
- **Several names in one segment** marks a line that just lists names, such as credits or a panel
  introduction. It still counts; the marker helps you skim past it.
- A video with many passages shows the first three; **Show N more passages** reveals the rest in place.

**Videos where both are spoken farther apart.** When both entities are spoken in a video but never
within the window, that video is not a passage. The summary adds *"Plus N videos where both are spoken
farther apart"*; open it to list them nearest-first with the closest moment. This is the place to
audit a mention that sits far from the other entity. Widening the window moves the nearer ones into the
passages.

**When the numbers are not final.** Corrections, scans and new transcripts are measured in the
background, usually within seconds:

- **"Updating: N transcripts are being recomputed"**: the counts are shown but may change, and the
  panel refreshes itself until the work is done.
- **"N transcripts could not be computed; counts may be incomplete"**: open it to see which videos and
  languages. See [Troubleshooting](../troubleshooting.md#the-evidence-panel-says-could-not-be-computed).

**When there is no passage**, the panel says which case it is: *not computed yet* (it updates itself),
*not spoken together in any transcript* (naming the tag, title or description link when there is one),
or *no passage within* the chosen window (with the farther-apart videos, if any).

The panel reflects your **live** library, while the graph edges are a periodic snapshot. Just after
you exclude a false mention, the panel drops it before the edges do, until the next graph rebuild.
The exception is Explore's **Transcript proximity** layer, which reads the live library like the panel
and agrees with it.

To act on a false match you spot here, exclude it with the existing entity–video exclusion tooling;
the next graph rebuild then drops it from the edges too.

### Explore mode: the whole neighborhood

Connect answers "how are these two related?" with the single cleanest path. **Explore** answers a
different question — "what's *around* these entities?" — by drawing a bounded **neighborhood
subgraph**: the entities, their neighbors, and the edges among them, the way a Neo4j/AuraDB query
result looks, rather than one pruned thread.

- Switch with the **Connect / Explore** toggle. Your selected entities carry over, and the mode is
  in the URL (`?mode=explore`), so an Explore view is linkable.
- Explore seeds from the entities you've chosen (one or both) and shows the **union** of their
  neighborhoods. It loads up to 60 nodes at first — a legible starting view, not the whole graph.
- **Trust layers.** Every edge is labeled by how far it can be trusted, and each layer toggles on
  its own:
    - **Verified** — a knowledge-base fact (or a human-reviewed relationship). Solid, prominent.
    - **Category** — a shared Wikipedia category. Dashed, de-emphasized.
    - **Co-occurrence (titles, descriptions, tags, manual)** — the two appear together in video
      titles or descriptions, in tags, or by a manual link; **not** a stated relationship. Faint,
      dotted, a distinct colour — and **off by default**. Turn it on deliberately.
    - **Transcript proximity** — the two are mentioned close together in your transcripts. A
      dash-dot line, **off by default**. See
      [Find transcript associations in Explore](#find-transcript-associations-in-explore).
  The styling never relies on colour alone, so a co-occurrence hint can't be mistaken for a fact.
- **Grow outward.** Double-click a node — or use the **Expand** control in the table row (the
  keyboard path) — to add that entity's neighbors *in place*, without disturbing the layout you've
  arranged. The graph accumulates up to a ceiling (250 nodes); past that it tells you it's full and
  stops, rather than dropping what you're looking at.
- **Focus the view.** Busy neighborhoods pare down without losing your place: the colour **key
  doubles as a filter** — untick an entity type to hide its nodes (the two endpoints always stay) —
  and a **relationship-type list beside the table** (with **Show all / Hide all**) hides whole kinds
  of edge, such as every "in category" link at once. Both work in the maximized view too, and every
  filter applies to the graph and the equivalent table together, so the two never disagree.
- **Hover a node** to read its full name when the on-canvas label is truncated (the table always
  carries the full names for assistive tech).
- **"Showing N of M nodes"** tells you how much of the available neighborhood is on screen.
- **Maximize** gives a dense neighborhood room: the graph fills the window (Esc exits), with a
  pared-down toolbar; the node cap still applies, so it's more space, not an uncapped hairball.
- **Two entities are laid out apart.** With two entities chosen, the first is placed on the left and
  the second on the right, and their partners settle around them: the ones both share in the band
  between, each entity's own on its side. The layout starts from fixed positions, so the same graph
  looks the same on every load, even after a full page reload.
- **Your arrangement is remembered.** Move nodes or change the zoom, navigate away, and come back:
  the graph returns exactly as you left it — positions and zoom — instead of reshuffling into a fresh
  layout. Each spacing keeps its own arrangement (see below). (Nodes you expanded aren't restored
  across navigation yet.)

Explore is strictly read-only: it draws only relationships already in the graph, plus the
transcript proximity measurements below, and never infers a new one — that is a separate,
deliberately-not-built capability.

#### Spread out a crowded graph

Zooming a crowded graph makes everything bigger, names included, without separating anything. The
**Spacing** menu changes how far apart the layout places the nodes instead:

- **Compact** pulls the nodes closer together, for a graph with only a few partners.
- **Normal** is the default, and the layout as it has always been.
- **Roomy** spreads the nodes out, so overlapping names come apart and edges are easier to follow.
- **Spacious** spreads them further still.

A change spreads out or tightens the picture you are looking at, rather than drawing a new one:
nodes keep roughly where they were relative to each other, including any you dragged, and with two
entities the first stays on the left and the second on the right. When it settles, the view zooms to
fit the whole graph, so Spacious can look smaller on screen than Normal: the gain is the space between
nodes, which you see by zooming in. Nodes you expand afterwards are placed at the same spacing.
Compact on a busy graph can make nodes overlap; step back up if it does.

Each spacing remembers its own arrangement of a view. Choose Roomy, then Normal again, and the
Normal picture you had comes back, drags included.

Spacing applies to the **Force** layout only. In the shared view it sits after the **Layout** menu
and is hidden while **Band** is chosen, because Band's columns are fixed to fit the names. Connect
mode does not use it. The choice is kept in the page address (`spacing=roomy`; Normal leaves it
out), and, unlike the shared view and the layout, it stays when you choose a different entity.

### Find transcript associations in Explore

The transcript proximity layer shows which entities are discussed close together with the ones you
are exploring, including pairs the imported knowledge base does not link. It shows evidence, not a
relationship: an edge means "mentioned within this many seconds of each other, in this many
videos", and you decide what that means by reading the passages.

**Turn it on.** In Explore, tick **Transcript proximity** in the layer list. The graph draws an edge
from each explored entity (a chosen entity, or a node you expanded) to every partner that passes the
current settings. Each edge is labelled with its number of supporting videos, for example
*"3 videos"*. A partner discussed with Quade Marlowe in a single video is drawn like any other: there
is no minimum.

The layer's controls appear while it is on:

- **Graph window: mentioned within** — 15, 30, 60 or 120 seconds, 30 by default, measured between the
  starts of the two mentions. This is the same setting as the evidence panel's **Mentioned within**:
  change it in either place and both follow.
- **Supporting videos** — how many distinct videos a pair needs. Use a preset (**One video**,
  **1–2 videos**, **All**) or the two sliders, **Minimum videos** and **Maximum videos**. The sliders
  run from 1 to the largest count among the current partners; the maximum slider's last step is
  **Any**. When the sliders match no preset, no preset is selected. The default is 1 to Any. The value
  beside a slider follows it as you drag, but the graph changes only when you **release** it (or lift
  the arrow key), so one drag is one update rather than one per step.
- **No direct imported relationship** — hides the transcript edge to a partner when this library's
  imported relationships link the two entities directly, in either direction, or when you reviewed
  the pair as a real relationship (*associated with*, *covers*, *co-cast*). A shared category or a
  path through a third entity does not hide a pair; only a direct relationship does. The filter acts
  on the transcript layer only: a partner that another layer draws, such as the reviewed
  relationship itself, stays on the graph without its transcript edge. Its help text ends *"Checked
  against this library's data, not the outside sources"*: see the note below.
- **Hide transcript edges of pairs I've reviewed** — hides the transcript edge of every reviewed
  pair, whatever the verdict. It works with or without the filter above. Edges in other layers
  stay: a pair you reviewed as coincidence also appears in the co-occurrence layer as a dotted
  edge labelled *"reviewed: coincidence"* (drawn from your verdicts as they were at the last
  graph reload), and this toggle does not hide it.

A sentence under the controls says what the graph is showing, for example *"Pairs mentioned within
30 s of each other, in 1–2 videos, without a direct imported relationship."*

**Why "No direct imported relationship" matters.** Partners are ordered by number of supporting
videos, highest first, and the controls say so (*"Ordered by number of videos"*). That is video
recurrence, not relevance. Broad topics you already know, such as Harbor Policy, are mentioned
alongside almost everyone and so come first. The filter removes what the library already explains,
so the associations it lacks move up. Ties are broken by the closest gap, then by name, so the same
data and settings always give the same order.

**Reviewed pairs.** A pair you have a review verdict for carries a badge in its label, for example
*"3 videos · reviewed: coincidence"*, whatever the filter state. Pairs reviewed as *coincidence* or
*artifact* stay visible under the filter, with that badge, because those verdicts were judged on
titles and descriptions only, not on what the transcripts show.

Verdicts are not entered in the app. They were recorded in an earlier review outside it and imported
into the library once (`chronovista candidates relationships import-verdicts`). The library is their
one record: these filters, the badges, the graph's reviewed layer and Connect all read it, so a pair
gets the same verdict on every screen. Most reviewed pairs are relationship candidates; a few are not,
and their verdicts are kept alongside. The graph's reviewed layer is rebuilt from the library at each
graph reload, so a verdict reaches the graph's own edges at the next reload.

!!! note "The filter reads current library data"
    The filter checks the relationships imported into this library now, not the outside sources
    (Wikidata itself may know a link this library has not imported yet), and not the graph's last
    export. Just after an enrichment and before the next
    `make graph-reload`, it can hide a partner whose imported edge is not drawn yet.

**Partners not in the exported graph.** A partner is drawn even when it is not in the exported graph,
with its name and type from the library. That happens when it has no Wikidata grounding and was never
in a pair sharing two or more videos, or when it was created after the last export. Such a node has no
imported edges or categories to show. Expanding it, with the layer on, shows its own transcript
partners.

**How many are shown.** Each explored entity draws up to 60 transcript partners, in the order above.
The other layers keep their own limit, so imported relationships and categories never push the
transcript partners out, and transcript settings never remove imported context. Near the 250-node
ceiling the transcript quota shrinks first. When you **expand** a node with the layer on, the room left
for that expansion is shared evenly between its imported context and its transcript partners, so an
expansion late in a session, with the graph nearly full, still brings some transcript partners.

#### See every partner of a busy entity

When an entity has more matching partners than the graph draws, a line under the node count says so,
for example *"Transcript partners: showing 60 of 214 for Quade Marlowe"*. To work through the rest:

1. Select **See all** at the end of that line. The **Transcript partners of …** list opens above the
   graph.
2. Read it in the graph's order: most supporting videos first, ties by closest gap, then by name. Each
   row shows the partner and its type, its supporting videos, its closest gap (*"closest 9 s"*), any
   review verdict, and *Updating* when its count may still change. The list pages 25 at a time with
   **Previous** and **Next**; its first page starts where the graph does.
3. Choose an action on a row:
    - **In graph** (not a button) means the graph already draws this pair.
    - **Add to graph** draws the partner and its edge from the entity the list is for.
    - **Remove** appears instead once you have added the partner.
    - **Show evidence** opens the pair in the evidence panel (see below).
4. Select **Close list** when you are done. Changing a setting keeps the list open and reloads it
   from its first page.

Partners you add are listed under **Partners added to the graph**, each with the entity it was added
from, for example *"Ilsa Varga (added from Quade Marlowe)"*, and its own **Remove** button. An added
partner stays when you change the settings, and its edge shows its count under the new settings. When
the settings no longer match it, the row is marked **outside current settings** and the partner stays
drawn until you remove it. Added partners are dropped when you choose different entities, and they are
not kept in the page address.

#### Read why a pair qualified

**Click a transcript edge** to open its evidence. The evidence panel below the graph switches to that
pair, at the graph's window, and reports the same video count the edge shows (see
[why they agree](../architecture/transcript-proximity.md#why-the-graph-and-the-panel-agree)). The
explored graph does not change: your chosen entities, expansions, added partners and settings stay as
they were. Only transcript edges open evidence; clicking another kind of edge does nothing.

**From the keyboard**, use **Show evidence**: in the table's **Evidence** column, on every
transcript-proximity row, and on every row of the companion list. It does exactly what clicking the
edge does.

Above the panel, *"Showing evidence for a pair chosen from the graph."* says which pair you are
reading. When Entity A and Entity B are both chosen, **Show the selected pair instead** returns the
panel to them. Choosing a different Entity A or B also returns it, because a new pair of entities is a
new graph.

The pair you opened is kept in the page address as `ea` and `eb`, so a reload or a shared link reopens
the panel on it. Each pair you open is a new browser history entry: **Back** returns to the pair you
read before. Changes to the window, the video range and the filters replace the current entry
instead, so Back does not step through every adjustment.

If you then change a setting so that the pair no longer matches it, the panel stays on the pair and
says *"This pair is outside the current settings."* The passages are still shown. A pair that matches
but is left undrawn by the graph's limit gets no such notice.

#### When the layer has nothing to draw, or is still updating

The layer says why an explored entity has no transcript edges, so an empty graph is never mistaken for
"no partners". With several explored entities, each notice names its entity.

| Notice | What it means | What to do |
|---|---|---|
| *"Proximity not computed yet for Quade Marlowe; this updates automatically."* | None of the entity's transcripts has been measured yet. | Wait; the graph refreshes itself. |
| *"Quade Marlowe has no transcript mentions."* | No transcript mention of the entity counts as evidence. | Check its mentions, or explore another entity. |
| *"No partner mentioned within 30 s of Quade Marlowe."* | Its transcripts are measured, but nothing else is mentioned that close. | Widen the window. |
| *"12 partners within 30 s; none match these settings."* | Partners exist at the window, but the video range or the filters hide them all. | Loosen the range or turn a filter off. |
| *"Updating: 3 transcripts are being recomputed; counts may change."* | Some of the entity's transcripts are being measured again, after a correction, scan or new download. | Wait; counts are shown, and may change. |
| *"2 transcripts could not be computed; counts may be incomplete."* | Measuring failed for those transcripts. | See [Troubleshooting](../troubleshooting.md#the-evidence-panel-says-could-not-be-computed). |

While any explored entity has transcripts being recomputed, the graph refreshes itself every 3 seconds
and stops once none is left. Failed transcripts alone do not trigger a refresh, because waiting would
not fix them.

An edge whose count may still change is drawn with a **sparser dash** and *" · updating"* at the end of
its label, for example *"3 videos · updating"*. It is marked exactly when the evidence panel would
report that pair as updating or incomplete, so the two always agree about it.

**The page address keeps your settings.** The layer's on/off state (`px`), the window (`window`), the
range (`vmin`, `vmax`), both filters (`novel`, `hidereviewed`) and the evidence pair (`ea`, `eb`) are in
the address, so a reload or a shared link restores them. A value that cannot be used falls back to its
default. Turning the layer off keeps the other settings for next time. Expanded nodes and added partners
are not restored, as before.

!!! note "The old transcript edge is gone from Explore"
    Explore used to offer a co-occurrence edge named "co-occurs in transcripts", which linked two
    entities mentioned anywhere in two or more shared videos, as of the last graph export. Transcript
    proximity replaces it in Explore. The remaining co-occurrence layer covers titles, descriptions,
    tags and manual links only, and is labelled that way. Connect mode and the
    `chronovista graph connect` command still show the old edge, now labelled *"mentioned in the same
    videos"* so it is not mistaken for proximity.

### Finding what two entities have in common

With two busy entities, the full neighborhood is too dense to see how they connect. **Only partners
shared by both seeds** reduces it to the two of them and what they have in common.

1. Choose two entities and switch to **Explore**. Turn on the layers you want compared: verified
   relationships, shared categories, co-occurrence and transcript proximity all count.
2. Tick **Only partners shared by both seeds**. The graph redraws with the two entities and only
   the entities, categories and Wikidata items connected to **both**, each with its lines to each
   of them. A partner can be connected to one entity in one way and to the other in another: for
   example, an imported relationship to the first and transcript proximity to the second. To keep a
   busy comparison readable, each partner has one line to each entity, however many ways they are
   connected, and lines carry no text until you hover over or select a line or a partner. The line
   then names every connection it stands for; the table under the graph lists each one separately.
3. Read the count: *"14 partners shared by both"*, or *"Showing 60 of 214 partners shared by both"*
   when there are more than the graph draws. The partners are ordered by the weaker of their two
   transcript connections, so a partner strongly tied to both comes before one tied strongly to one
   and weakly to the other; partners with no transcript connection follow, verified relationships
   first, then shared categories (the more specific first), then co-occurrence.
4. Select **See all** to open the **Shared partners** list. It pages through every shared partner,
   25 at a time, in the same order, so none is hidden by the graph's size limit. Each row shows the
   partner, its type, and its connection to each entity side by side: for a transcript connection,
   its supporting videos and closest gap, any review verdict, and **Show evidence**; for a verified
   relationship, its name; for a shared category or co-occurrence, the layer. **Add to graph** draws
   a partner the graph left out, with its lines to both entities.
5. Untick the box to return to the full neighborhood with the same settings.

#### Lay the shared partners out in order

With the box ticked, a **Layout** menu appears below it, with two choices:

- **Force** (the default) places the partners by a force simulation, as the rest of Explore does.
  Every shared partner pulls on both entities in the same way, so on a busy pair they gather in a
  cluster between the two, and where a partner lands means nothing.
- **Band** puts the first entity on the left and the second on the right, and stands the shared
  partners in columns of up to 12 between them, in the order of the list: the first partner at the
  top of the first column, reading down each column and then to the right. Each name is shown under
  its node, shortened when it is long; hover for the full name. A partner keeps its place when more
  are added after it, so the strongest stay where you found them.

In Band, a partner you add from **See all** takes its place in the order after the ones the graph
drew, without moving them. A partner you add keeps the place it had in the list when you added it,
even if you change the settings afterwards. Other nodes go outside the band: one connected only to
the first entity goes beyond it on the left, one connected only to the second goes beyond it on the
right, and anything else (nodes added by expanding a partner, a partner the current settings no
longer connect to both) goes below. You can drag nodes in Band as in Force; the band is laid out
again in order when the partners it holds, or their order, change.

Switching between Force and Band keeps each arrangement, including nodes you dragged, as long as the
graph has not changed in between. The choice is kept in the page address (`layout=band`); choosing a
different entity returns to Force. With Force chosen, the **Spacing** menu appears after **Layout**
(see [Spread out a crowded graph](#spread-out-a-crowded-graph)); Band does not use it.

The view is kept in the page address, together with which layers are on, so a link reproduces it.
The transcript settings (window, video range, **No direct imported relationship**, **Hide transcript
edges of pairs I've reviewed**) apply to each entity's side separately: if a filter hides the
transcript pair on one side, that side's connection goes, and the partner stays shared only if it has
another visible connection to that entity. Categories with more members than the category size limit
are not compared, and verified relationships and categories are as of the last graph export.

If one of the entities is not in the exported graph, only transcript connections can be compared, and
the view says so. Expanding a node still works with the box ticked; the nodes it adds are marked
*added by expansion*, and a partner you add from a list that is not shared is marked *not shared by
both*.

## See also

- [How the connection explorer answers honestly](../architecture/connection-explorer.md) — the
  design: the tiers, the shape-split, log-specificity, the serving-state honesty contract, and why
  order is by kind.
- [The graph layer](../architecture/transcript-proximity.md#the-graph-layer-transcript-partners-in-explore)
  — why transcript proximity replaced the same-video edge in Explore, how the layer is assembled, and
  why the graph and the evidence panel agree (invariant
  [P4](../architecture/invariants.md#p4-the-graph-edge-and-the-evidence-panel-agree-about-a-pair)).
- [Your first connection query](../getting-started/first-connection.md) — a guided walkthrough.
- [Find what entities have in common](entity-intersection.md) — the **Appears with** panel the
  web explorer deep-links from.
