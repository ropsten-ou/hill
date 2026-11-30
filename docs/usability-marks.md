# Marks and what a click on them does

A part of [the usability principles](usability-principles.md), moved
here word for word on 2026-11-26 to keep that file under hill's split
line (work item 156); the audit asks D4 of
[its questions](usability-questions.md) of every row.

Each mark palace draws, where it shows (the list, hill-ops's Overview,
Claude's band in Claude's pane), what you'd expect a click on it to do,
what a click does now, and the steps it takes now to do what you'd
expect (work item 101). In the list and the Overview no mark has a
click of its own yet: a click selects its line (`_on_click`,
`overview_picked`); in the band the status sets the status (work item
159), and the other marks do nothing.

| Mark | Where | A click would | A click does now | Steps now |
|---|---|---|---|---|
| `○ ▶ □ ◐ ✚ ↑ ✓` status | list, Overview | set its status | selects the line | 3: Space `t`, a letter |
| `○ ▶ □ ◐ ✚ ↑ ✓` status (a dot until work/162's patch to the band) | band | set its status | shows the statuses as chips; a click on one sets it (work/159) | 2 |
| `◌` sample | list | select it: a sample has no status to set | selects the line | 1 |
| `🕳️` dropped | list | reopen it | selects the line | 3: Space `t`, a letter |
| `*` | list, Overview | show its session | selects; Claude's pane shows the session | 1 |
| `*` orange | list, Overview | take you to Claude's question | selects; the pane shows the question, the focus stays where it was | 2: select, then the mouse or a click to the pane |
| `*` white | list, Overview | show the session on the project | selects the note it started on; the pane shows it | 1 |
| `=` | list, Overview | carry the parked session on | selects; the pane carries it on | 1 |
| `!` | list, Overview | carry the cut-off session on | selects; the pane carries it on, asking it to check a turn cut mid-way | 1 |
| `&` | list, Overview | show who holds the item | selects; the pane names the live session palace didn't start and offers none | 1 |
| `N❓` | list, Overview | show the decisions waiting | selects; the preview shows the item, Before under its Goal | 1 |
| `N❓` | band | show the decisions waiting | selects; the preview shows the item, Before under its Goal; Claude's pane stays on the session (work/166) | 1 |
| `049⌛`, `10-20⌛`, `1/50⌛` | list, Overview | go to the item it waits on; for a day or a count, say what it is | selects this item; the Overview's help says what it waits on | an item: 2, `:select PROJECT 049`; in another project (`…⌛`) its name from the preview's Before first |
| `due⏳` | list, Overview | open its session, say why, and leave the go to you | selects, says why, and takes the focus to Claude's pane at its offer; types nothing (work/114). In the Overview, a pick of its line shows the session and says why, the focus staying in the panel (work/163); its help says why | 1, then your go |
| `go` | list, Overview | as `due⏳` | as `due⏳` (work/115) | 1, then your go |
| `run⏳` | list, Overview | say the runner takes it | selects; the Overview's help says why | 1 |
| `check⏳` | list, Overview | say `./checks` reads it | selects; the Overview's help says why | 1 |
| `loop⏳` | list, Overview | say its loop takes it | selects; the Overview's help says why | 1 |
| `🤍` | list, Overview | say why the job died, and start it again | in the list, selects; the preview shows the job's state and its journal's last lines from its host, with *start again* (work/122). In the Overview, selects only | list: 1 for why, 2 to start it; Overview: out of palace, the job's host, `journalctl` |
| `← 008` | list | go to 008, whose commits keep this one blue | selects; the preview names the commits | 2: `:select PROJECT 008` |
| `⚠` | list (a folder), Overview (sync) | say why the sync failed, and pull again | the list opens or closes the folder; the Overview selects the repo's note | 3: Space `s` `s`; why, out of palace (`./sync`) |

A step is a key, a click or a command line: `:` and the line count as
2 (`:select hill 008`), Space and its letters as one each. The table is
written from the code, and changed in the same commit as what a click
on a mark does (`_on_click`, `overview_picked`, the band in
`src/hill/mod/hooks/register.tsx`); a test checks that every mark in
the help's "Work items" legend has a row, and that the legend has every
mark palace draws.

The report lists every row under "Marks", after "Accelerators": the
mark, where, what a click would do, what it does now and the steps,
with its counts in the three units and its grade, quoting the rendered
line where the night's screens show the mark ("from the table" where
they don't). Each row is a D4 finding ([the question](usability-questions.md)) graded as the others, impact
times its screen's count (Notes for the list, Overview, Claude's pane
for the band):

- **3** nothing in palace does it, and the state wants acting on (🤍,
  ⚠'s why).
- **2** a trip: a command typed, the key tree, or a pane to go to
  (due⏳, `← 008`, `049⌛`).
- **1** a select does it already, and a click on the mark would only be
  a clearer target (`=`, `!`, `*`).
- A row where nothing is expected beyond a select gets no finding.

How often each mark is on screen isn't logged, so a rare mark (🤍)
grades as if it were always there; the report says so beside the
section. The top row with a missing action goes into
`audits/findings.jsonl` as its D4 finding, with what to click, where,
and what it would do, so the proposals rank it with the rest. On a
night whose changes touch `_on_click`, `overview_picked` or the band,
the report checks the table's "does now" against `changes.md` and says
which rows are stale.

What a click on a mark costs to build, for a proposal's steps: in the
list, a meta on the mark's segment and a branch in `_on_click`, with a
`used(...)` so the tally counts it; in the Overview, `overview.pick`
saying which part of the line was picked, a message change, so hill-ops
and micro-claude change too; in the band, a `Button` in `register.tsx`.
