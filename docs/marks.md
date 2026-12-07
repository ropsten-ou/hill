# Marks

A project's work items are
marked in the list by how far they've got, in rainbow order, from soon
ready to all done. The first four are the item's `status:`; for an item
with `status: done`, palace looks at its file in git, every few seconds,
so the mark moves on as you commit and push. It runs git only once
something changed that git would see: a note, or the repository's git
folder or refs, which a commit, an add, a push or a fetch rewrites; idle,
it runs no git at all.

Only work items get marks: a numbered note in a `work/` folder
(`work/012-x.md`). Another note's `status:` belongs to another schema,
such as the maturity of a pattern in atlas, so palace leaves it
unmarked and out of `:status`, and also ignores its `since:` and
`Decide:` lines.

A line of the list has two columns before its title: the `*` of a Claude
session on it ([sessions](sessions.md)), then the item's status glyph, in its status's
colour (no word: the glyph and its colour say it, and the help has the
table); a blank for each that isn't there, and a space, so titles line
up and the line starts as the Overview's do (`*□ title`). At the right, packed
against the pane's border, go its other marks, each number or date
just left of its symbol: a session's timer, then *N❓*, then the
hourglass, last, so that hourglasses line up at the border:

```
*□ A session parks when its item hands off       12m 2❓ 049⌛
 □ The zoom sticks across restarts                         due⏳
*◐ Hide done items after a day                              3m
 ◌ Sample work items look like samples                      1❓
```

A mark that isn't there takes no room. In a narrow list the marks give
way before the title is cut: the timer first, then *N❓*, then the
hourglass's number, date or *due*, then the hourglass. They never make the
list scroll sideways.

| Mark | Colour | The item |
|---|---|---|
| ○ open | pink | is soon ready: filed, still without a plan |
| ▶ ready | red | waits for your go: the plan is at the end of its Notes |
| □ waiting | orange | waits on you (❓, a decision in its Before), another item, a day or an event (⌛ says which) |
| ◐ running | yellow | waits for something to finish, such as a job or a sync |
| ✚ to commit | green | is done, and its file has changes not committed |
| ↑ to push | blue | is done and committed, not pushed: a commit to its file waits to be pushed, its own or a later one, such as another item's (← says whose) |
| ✓ done | violet | is done, committed and pushed (or not in git, or with no remote) |
| 🕳️ dropped | the text's | was dropped: it isn't on the way to done |
| ◌ sample | grey | is a sample, made up to show the pattern (below) |

Each status's glyph is a shape of its own, and says what it waits on:
empty while there's no plan, a play button for your go, a box for
something else, half way while running, then the steps to done. No two
share an outline, so a status reads without its colour too, in a light
theme or a narrow font (work/162). Folders count the first six, work in
progress, by name (*□ 2 waiting*). `doing` has no mark.

In a light theme each colour is a darker shade of its hue, reading at
4.5:1 on the darkest background palace draws words on there, a chip, so
on the list and the preview too. On the list's cursor line, which is
dark blue while the list has the focus, a mark takes its dark theme's
shade instead (work/170).

A sample is an item whose file name ends in `-sample`
(`work/001-raised-beds-sample.md`): one made up to show the pattern.
Its glyph is a grey `◌`, with *sample* at the right (*sample 1❓*, grey too),
and it counts nowhere: not in a folder's line,
`w`, `:status`, the Overview or Hide done items. Claude's pane works on
it as on a plain note, in its project's session, so palace writes no
`session:` into it.

At the right border, *due⏳* says it's your turn, *due* in bold red,
the colour of ready, so it shows: its wait is over, or something else
wants you, a loop whose timer stopped, a hold the runner keeps on it. The
scan's `turn` says whose it is and why (the table in work item 114);
the Overview's
help gives that reason. A click on *due⏳* selects the item, says why and
takes the focus to Claude's pane at its offer, so you type the go; it
types nothing there, not even Ret, since Ret at a cold offer starts Claude
on the item, and the last session on an item may be an unattended run's.
*run⏳* (the runner, at its next pass), *check⏳* (`./checks`, at the next
sync) and *loop⏳* (its loop, at the next firing of its timer) are dim:
the turn is a machine's, so nothing's yours, folders don't count them,
and a closed session doesn't hand the selection to them. With a session
live on the item, `*` alone says whose turn it is, and none of these show.
A live session palace didn't start, its `&` (docs/sessions.md), leaves
them showing: palace can't see that session's turn.
A `ready` item waiting for your go says *go*, in the same bold red and
with no hourglass, since nothing is over; a click on it does what a
click on *due⏳* does. It stays beside `*` while the session is idle, which
is waiting for you too, and goes only while Claude answers or asks. A
loop's or the runner's `ready` doesn't say it. A
`go:` for a later day shows that day (*11-20⌛*). 🤍 says that
the job it waits on died (its `job:`, after a crash or a reboot), as
the folder's `scan` script last found (see [the Overview](overview.md)), as a timer runs it.
A click on the list's 🤍 selects the item and shows why in the preview,
above the note: the job's name and state, *start again*, and for a
systemd job, under the button, its journal's last 20 lines, with those of the service a timer triggers
(where why it failed is written), read on its host, over ssh when that's
the other machine. *start again* clears its failed state and
starts it, never enables it (a unit not enabled says it stops again at
the next boot), then has the scan read it: on another host, that host's
scan runs with the start and `:sync` brings it here, so the 🤍 goes
once that `:sync` is done, not at the next timed one. A pid job (palace doesn't know its command) and a
Kaggle job (one that died wants a fresh version, never a retry) show
what the scan said, the Kaggle one with its kernel's page, and no
button. The view goes when you move off the item (work item 122).
A line has one hourglass, the most pressing: 🤍, whoever's turn it reads, else ⏳, else ⌛. palace reads the scan's state file,
`~/.local/state/work-scan.json`, every few seconds; it doesn't check the
waits itself. It runs the scan again first, once per change, when a work
item's file, or a pid file a `job:` names on this machine, changed since
the scan last ran, or a job's pid it saw alive is gone, so a mark follows
an edited item or a restarted job within seconds rather than at the next
sync. Folders count them too (*⏳ 1 due*, *🤍 1 dead*), and
`:status due` or `:status dead` shows only those.

While an item's wait isn't over, ⌛ says what it waits on, whatever its
status, from the same scan, just left of it: a day (*10-20⌛*; an instant in
local time, *10-20 23:39⌛*), another item, by its number in the same
project (*049⌛*) or *…* in another, a count and its target (*1/50⌛*, a
loop's runs written one line each, say; it turns *due⏳* at the target),
or just ⌛ for an event or a count whose target is 1, which only says
something has to happen once. With several, at most three show, then *+N*;
under `any:`, the soonest day, else the first, so a count goes first. A
wait on an event in an item with decisions for you is taken as their
answer, so ❓ alone shows it. Folders don't count ⌛, since a wait isn't
pressing, and `:status after` shows only the items with one.

A done item can turn blue again when another item's session edits its
file and commits. ← at the right then says which item made those commits, by its
number (*← 008*, in blue), or *…* in another project; with several, at
most two show, then *+N*. A commit's maker is the work item whose file is
in it (a session writes its own item back) and whose number its subject
names (*work/008 waiting: …*, *Work item 064 …*); with none named, every
item in it. While one of the commits is the item's own, no ← shows: that
blue is no surprise. The preview's heading names the commits, newest
first: *to push  008 · 339e4dd work/008 waiting: …*, the item, the SHA and
the subject, at most three, then *+N more*. A push clears both.

*N❓* at the right, left of the hourglass, says N decisions wait on you: the unticked `- [ ] Decide:`
lines in the item's Before section ([What a work item is](../README.md#what-a-work-item-is)) (*2❓*, in orange). A ticked `- [x] Decided …` line no
longer counts. Folders add them up (*❓ 3 decide*), and `:status decide`
shows only the items with some.

Where the scan's `turn` has an `act`, an open Decide set the turn,
and the mark says what it wants of you (work
item 130). *decide 2❓*, in the bold red of *due⏳* and in its place, says
the item's Decides wait for your answer; a click opens its session, as
on *due⏳*, to answer them there, and it is no go: `:go` leaves it out.
*veto 15:45⌛*, in orange, says its Decides are timed: at that time
(*11-20 15:45* when it isn't today) the runner picks the option the
Decide's timer names, unless you rule it or hold it first; till then the turn is
nobody's, so it only may be yours: the same click opens its session and
says the scan's why, not "your turn", and a closed session doesn't hand
the selection to it. To rule it now with that option, click *rule:
<option>* above the note in its preview (work item 179): palace asks,
*Rule 012-x's timed Decide now with “keep it”? Ret yes, Esc no*, and on
yes ticks the line as the runner would, but as yours: `- [x] Decided
<day>: <option> (Pierre: "by click in palace"; recommended: <option>)`,
its question kept, status and `since:` as they were. It commits the item
alone and pushes it, as a go's claim goes, and leaves it if the other
machine ticked or ruled it first. With the item's own session live in
Claude's pane, the ruling is typed there instead, idle only; a session
palace didn't start (`&`) holds it, and nothing is written. A ruled
`run next: as written` is the go, as its auto-pick is (scan's
timed_go). An untimed Decide has no *rule:*, its option being prose, nor
has a loop item, whose driver runs only on its own tick.
*pick⏳*, dim, says a timed Decide's time has come and the runner's next
pass ticks it. An item in a project whose `work/README.md` reads `Mode:
maintenance since <day>` says *parked*, dim (desk work/184): it waits on
nobody. Timed or parked, its Decides aren't yours to answer now, so no
❓ counts them, in the line, the folder or the Overview. The count still
comes from the note, not the scan, so a Decide ticked in palace leaves
the count at once. Folders count a veto too (*⌛ 1 veto*), and `:status
veto` and `:status parked` show those.

`w` shows only work items in progress, those with one of the first six
marks, and `w` again or Esc shows all notes; `:status STATUS` shows those
with one status or mark, such as `:status ready` or `:status dropped`.

Done items can leave the list after a while
(settings: List → Hide done items): never, at once, after a day, after a
week or after a month. After a day means until tomorrow: an item done
today stays in sight, and goes at midnight. Only items all done
(violet) or dropped go; one still to commit or push stays. How long an
item has been done counts from its `since:`, the day its status last
changed (`since: 2026-10-05`, under `status:`, which the work item rules
say to write), else from the last commit to its file, else from its last
change. A search, a day or `:status done` shows hidden items again.
While it hides any, the list's top line says how many, dim, after the
notes count: *palace · ~/projects · 18 notes · 6 done hidden*. A click
on the words, or `:status hidden`, shows just them, as any filter does
(Esc shows all notes again), so you needn't change the setting to find
what went (work/165).
An item that goes takes its attachments folder, `work/NNN/`, with it,
so the folder leaves the list too (where two items share the number,
once both go); nothing moves on disk, and a search or a day shows the
folder's notes again. A folder with no item of its number stays
(work item 124).
