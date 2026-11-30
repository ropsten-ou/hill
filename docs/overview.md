# The Overview

Each group of the Overview is named in the line across the panel above
it, `── replica ──────`: *sessions*, *sync*, *replica*, *replica digest*,
*your go*, *items*, *other projects* (zoomed, with List → Zoom style
top) and *later*, top to bottom, each only when it has a line (work
item 131).

Inside hill-ops, palace sends hill-ops an Overview of the work items that want
something, then those in progress, the first tab of hill-ops's panel, where the panel opens unless
it's opened on a group of settings (`,`): one line per item, with its
`*` and status glyph before it as in the list (a blank for each that isn't
there, so glyphs line up), then its project, number and title, and its
other marks. The items and projects with a Claude session come first,
whichever projects are zoomed: those waiting on you (idle or asking),
the longest wait first, then those Claude is working on. A line across
the panel ends them. Then the rest, most pressing first: its job died
(🤍), it's your turn (*due⏳*, picking the line shows its session and
says why, as a click on the mark does, but the focus stays in the panel,
so a second Ret only picks the line again; a click on the mark in the
list takes the focus to Claude's pane; its help says why), it waits for
your answer (*decide 2❓*, picking the line shows its session too), for
your go (*go*, the same), its timed Decides are yours to veto before they're
picked for you (*veto 15:45⌛*, the same), or on a job, then a machine
takes it next (*run⏳*, *check⏳*, *loop⏳*, *pick⏳*, its help saying why).
A parked item (in a project in maintenance) isn't listed, unless a
session is live on it. Claude's sessions on a project, rather than a work item,
have a line each: `*  palace`, white, with how long it has been idle in
minutes (`*  palace 12m`), or in orange, `*  palace asks 12m`; picking
one selects the note its `*` is on. A work item's session has its timer
too (`*□ … 12m`), and both look as in the list: orange once the cache
goes cold soon, *❄* once cold. Below them, past a line across the panel, come the
items in progress, those doing, then those open, the oldest `since:`
first: what you might pick up next. Last come the items waiting with no
decision for you, on a day, an item, a count or an event (⌛), the soonest day
first. A waiting item with a decision (❓) stays with the pressing ones,
waiting for your answer. Zoomed, only the zoomed projects'
show there, whatever the Zoom style. The line
under the list says why the selected item is there, what it waits on
(*Waits until 2026-10-20*, *Waits on beta 005*, *Waits for a Timeshift
restore*), and its `next:`, or else when the scan last ran, and where. The
list and the Overview keep their own cursors (work/142): moving in the
list leaves the Overview's cursor where it is, and moving the Overview's
(↑↓, or a click on another line) leaves the list, the preview and Claude's
pane be. Ret, or a click on the selected line, picks it: palace selects
its item in the list, the preview and Claude's pane following, and says
so when the list hides it (a filter, or the zoom); the panel stays open.
hill-ops redraws the Overview in place as it changes, and holds its lines
still while you use it ([the strip](https://github.com/ropsten-ou/hill-ops/blob/main/docs/strip.md)). The Overview follows the notes, the scan and the sessions as they
change, and its timers once a minute. Zoomed (see [Zoom](zoom.md)), it
follows the list. palace sends it only when it changes, and again, unchanged,
each time it says hello to hill-ops anew (the strip restarted, or the socket
dropped), since hill-ops then starts with no Overview (work/128).

Above the work items, the Overview shows what the folder's `sync` couldn't
do on this machine, from the state file it writes when it fetches or
pulls, `~/.local/state/projects-sync.json`: a line per repo it couldn't
fetch or pull (*⚠ lantern-3 not pulled: a local change is in a file the
pull changes*), and *⚠ sync last ran 14:30 on mac* once that is over an
hour ago, as when its timer has stopped. On the Mac, sync adds the rows
the server's sync left, the host before the repo: *⚠ server: lantern-3 4 to
pull* (sync writes the host in the note too, which the line leaves out).
Picking a repo's line selects
the project's README. The project's folder in the list says it too,
after its counts, in orange: *lantern-3/  ⚠ not pulled*, the note up to
its colon. `~/.claude`'s repos have no folder in the list, and a late
sync marks nothing there: those show in the Overview only. Fixing it is
yours; the timer's next run, or `:sync`, clears the line and the mark.

The same file lists the projects this machine keeps as mirrors, each
with the machine it's worked on (`"mirrors"`), and Claude's pane offers
no session on their notes. Without the file, or from a sync too old to
write them, there are none.

The scan and the sync are scripts of your own at the folder's top,
`scan` and `sync` (`~/projects` has them, where palace was first used).
palace reads the scan's paths from that
folder. A folder without them gets nothing of theirs: no ⏳, ⌛, 🤍 or ⚠, no
Overview lines from them, and no `:scan` or `:sync` in the command line,
the key tree or the help. palace offers what a folder has when it starts.

## replica's reports

Right after the sync's lines come replica's wake reports you haven't
read, where the folder has `scan`, whichever projects are zoomed: a
report is about the whole folder. palace reads them from
`~/.local/state/replica/reports.jsonl`, or on another machine from the copy
sync makes, `reports-<machine>.jsonl`, as it reads the scan's file. A heading
sums them up, *◆ replica 20:57: 2 your turn · 1 Decide · 1 done · 1 🤍 ·
3 unread*, with the newest report's time. Under it, a line for each
item that became your turn, with its why (*⏳ hill 126 reports.jsonl
24/1*), each dead job (🤍), item done (✓), stuck repo (⚠) and new
Decide (❓, its line cut short, the whole of it in the line's help),
across the unread reports, the newest first; an item named twice shows
its newest why. What a report says you just did (items left, Decides
answered) doesn't show, and nor does a stuck repo the sync's own lines
show already. At most 8 lines; the heading's help counts the rest.

Picking the heading marks every unread report read, and the group goes;
so does picking one of its lines, which also selects its item as any
pick does. The cursor alone marks nothing: palace never hears that the
panel is open, only what you pick. Each report read adds a row to the
folder's `goes/<host>.jsonl`, `{at, kind: "report-read", report, how}`,
`how` `heading` or `row`, and `rows`, that report's lines the group had
on screen (work item 137): `<kind>:<path>`, a Decide's
`decides:<path>:<line>`, and `[]` for a report merged out of the 8. It
never has an `item`, so nothing reads it as a go; each pick also tells
hill-ops's event log `read_replica_report`. The
last report read is kept per machine, in palace's `replica.json`. On
the first run, with none kept, every report so far counts as read, so
the backlog never shows.

## replica's digest

Under the reports, in a group of its own, comes replica's newest digest,
while you haven't read it: the standing view replica rewrites when its
set of lines changes, of what could close, what's stalled and what's
yours (work item 131). A heading sums it up, *◇ digest 10:06: close 11 ·
stalled 12 · diminishing 11 · pierre 36 · handoff 7*; its help names the
commonest loop-contract shapes the handoff items lack. Under it, a line
per item: could close (◎, a live check by hand before one to read),
stalled (⏸), diminishing (↘), your turn (⏳), each with replica's why,
and, when the digest carries a `next` field, the first item per project
(→), counted at the heading's end (*· next 12*). The handoff items are
counted, not listed: each is in another list already. At most 3 lines
from each list, so every list reaches the screen (work item 139), and a
list shorter than that leaves the rest unused; then at most 8 → lines
in a share of their own, so a long digest never hides them (work item
136); the heading's help counts the rest. Only the newest digest shows, since each re-lists the whole set.

First under the heading come the digest's limit resets, from its
`reset` field (work item 158, replica 036), each a line of its own: ⚡
*PRESS the fable reset now* while a planned Fable press is due, and the
heading then starts *PRESS ·*; ↻ the planned press and its pace while it
is ahead; ↻ a held reset under 21 days from its expiry, *unused, it is
lost*. A line's help has replica's words whole, how to press or plan it
too. They show while the digest is unread, as the rest of its group
(decided 2026-11-27): the status line and the SessionStart brief hold
PRESS until it's pressed. A reset line has no item, so picking it marks
the digest read and selects nothing, and the `report-read` row never
names it.

Picking the heading or a line marks the digest read, as for the reports
(a `report-read` row, `heading` or `row`, whose `rows` are the line ids
drawn and `next:<project>` for each → line, and `read_replica_report`),
and a line selects its item. Reading the digest leaves the reports
unread and the other way round: `replica.json` keeps the last digest
read as `digest`, beside `read`, which stands for both until a digest
is read.

## Your go

Right after the sync's lines and replica's, above a line across the panel, come the
items waiting on your go, *due⏳* or *go*, whichever projects are zoomed,
under a heading that sums them up, as the list's line under its top line
does: *go: 3 here (2 ready, 1 due) · 1 on server · 2 parked · :go all*,
`:go all` only when it would give one or resume one (*parked*: below), *:go all 2* with
projects ticked: what it takes, in those ([Zoom](zoom.md)). It counts the items whose session puts them
among the first lines too, so it can stand alone. Picking the heading runs
`:go all`, which asks first: a click on it once the cursor is there, or
Ret while the lines have the focus (↑ from the line to ask Claude)
(work/119). The
items come this machine's first, then the other machine's, dim, with *on server* or
*on mac* after their marks and *Homed on server.* before their help. An
item's machine is the scan's `turn.where`, its `host:`, else its
project's Home in `~/projects/CLAUDE.md`'s table; an item the scan couldn't read has none, and shows as this
machine's rather than hide, while palace reads it as ready, running or
waiting: a done item the scan couldn't parse gets no go.

`:go` gives the selected item its go, or `:go ITEM` an item named as
`:work` names one, any item that waits on your go, the other machine's
too; the Overview's cursor doesn't move the list, so pick a line there
first (Ret) for `:go` to act on it. While the cursor was last moved to
another work item than the selected one, `:go` (and Space `g g`) asks
first, naming both (*Give the go to 003-water-butt, the list's? The
Overview is on 001-raised-beds. Ret yes, Esc no*), since a go claims and
pushes (work/164); hill-ops's command carries the cursor's line. `:go all` gives it to every one of this machine's (the ticked projects' when some are), after a
question with the count (*Give the go to 4 items on mac? Ret yes, Esc
no*), and resumes the parked sessions below. Space `g` has both (`g g`,
`g a`), and `g r` for `:resume all`. What a go does is decided where
you give it:

- on the runner's machine, the one the scan names (`runner_host` in its
  file), a `ready` item gets `go:` today, and the runner takes it at its
  next pass;
- on any other machine, any item, and on the runner's machine a due one
  the runner holds, turns
  `doing`, with `since:` today, and its session starts in Claude's pane
  with "go" typed, as `:work` does. The sessions start one at a time,
  each once the last is answering, and at most Palace → Goes at once (2)
  answer together; the rest wait in order, each started when one of them
  finishes its turn (idle, asking, or ended). Each is claimed only when
  its turn to start comes, so no item is left `doing` without a session:
  a go without Claude's pane, or on a mirror's item (worked on the other
  machine), is said and not given, and so is one the list hides when its
  turn comes (a filter, the zoom). The queue is palace's alone: quitting
  drops it, with nothing claimed.

Either is a claim written into the item, so the other machine's palace
doesn't give it a go too. palace fetches the item's repo first, and
leaves alone an item that origin's commits, ones this repo lacks, have
taken out of your go (*the other machine gave its go first*); a copy
that is only older, as before a `ready` here was pushed, claims nothing; otherwise it writes the claim,
commits the item alone, and pushes it. A push that loses that race
looks again, and takes its claim back (the file as it was, the commit
undone) when the other machine's came first. Where the repo can't push
its own commits, behind origin or with commits there that aren't work
items' (a go never pushes yours along), but holds the same copy of the
item as origin, the claim goes alone: built on origin's tip, pushed on
its own, and committed here as the same change, which a rebase onto
origin later drops, lines of the item not committed staying so. Claims
in one repo take turns, each built on the tip the last one pushed. A
claim that can't reach origin, with no upstream or offline, is kept and
committed on an item homed here, with a warning (`./sync --pull`
pushes it later), and refused on one homed on the other machine; so is
one whose item differs from origin's copy (changed in commits on either
side, which would clash with the claim on a rebase) or isn't there yet.

While a claim whose session starts here is in flight, a few seconds
for the fetch, the commit and the push, the list's top line says so in
the pause's colour, *claiming hill 154…*, kept short to fit a narrow
list, and a parked session's resume, while it looks at origin first, says
*checking hill 154 at origin…* (work/154). The line goes once the claim
lands, however it went; then the list selects the item and the focus
moves to its Claude pane, even off a note you picked meanwhile. A
second `w` on the item meanwhile does nothing more. A runner's claim
starts nothing here and says nothing.

The sessions palace parked on this machine (`=`: `:pause`, `:restart
all`, or ended with a `next:` to do) whose item is `doing` come back
with the goes (work/121): their lines move from the first lines to
this group, after the items, keeping their dim `=`, and the heading
counts them apart (*2 parked*). `:go all` resumes them after the goes,
and its question says so: *Give the go to 2 items and resume 3 parked
on mac? Ret yes, Esc no*, or *Resume 3 parked on mac?* with no go to
give. A resume claims nothing, its item is `doing` already, and adds
no row to `goes/`. It starts as a go's session does, in the same
queue, one at a time and under Palace → Goes at once, with "go" typed
at the pane's offer; by then the cache is cold, so a work item's
starts afresh from its file and `next:`. Before each starts, palace
fetches the item's repo and reads, writing nothing, whether origin
has commits on the item this repo lacks: the item moved on on the other
machine (done, or rewritten), so it's said and nothing starts. Where
origin can't be read, the resume goes on. Left as they were, among
the first lines: a session parked while it asked you something
(resuming only puts the question back), one on an item waiting on
your answer, and one on a project, which has no `next:` to carry on.
One whose item wasn't committed after it resumes too, its help still
saying so: the session sees to it.

`:resume all` (Space `g r`) brings back the sessions a crash or
hill-ops's end cut off on work items (`!`), after a question with the
count first (*Resume 2 sessions cut off on mac? Ret yes, Esc no*), in
the same queue, one at a time, so a crash that comes back stops at the
first. Each keeps its first question, *[palace: cut off] … check git*
([sessions](sessions.md)). One whose old program still runs is left
out: selecting it offers to stop it first.

A go is a go, whichever way it's given (work/123): `:work` on an item
waiting on your go claims it as above, `doing` on either machine (never
`go:` for the runner, since its session starts here), and types "go"
only once claimed; "go" typed at Claude's pane's offer claims it too
([Claude's pane](claude-pane.md)), and so does "go" typed on an `open`
item (work/134), and "go" typed into a session already running, or sent
by the mod's next-step button (work/135). None starts anything where
the other machine gave its go first: in a running session, the prompt is
blocked.

Each go given adds a row to the folder's `goes/<host>.jsonl`, `{at,
item, kind}`, `kind` `single` or `all`, where the folder has `scan`:
it's how the scan says a project's work has moved to the other machine
(a `home` line), counting single goes only. The file holds replica's
report reads too (`report-read`, above) and `:set-status`'s rows
(`status`, with the item: [help](help.md), work/129), so whatever reads it
for goes goes by `kind`.
