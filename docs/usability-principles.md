# Usability principles

What palace's usability audit checks its screens against (work item
082). On a night after palace or
hill-ops changed, the audit renders palace's screens, reads the README
diff and the new DESIGN.md decisions, and asks each question of
[usability-questions.md](usability-questions.md) of what changed. Each finding names the principle, the screen, the rendered
line and a concrete change, and gets a grade. The report proposes the
top finding of each screen with no accepted change still open, and the
top finding that began from use ([Findings across
nights](#findings-across-nights)); Pierre accepts each, and an item is
filed, or rejects it.

The questions are worded for a terminal app: a screen is a grid of
characters, colour is a terminal's, and keys come before the mouse.

## Grading

A finding's grade is its impact times its usage.

- **Impact**, one of three:
  - **3** blocks or misleads: a wrong state shown, an action lost, a
    way out missing.
  - **2** costs effort each time it's met: a trip through the panel, a
    mark to puzzle out, a key to recall.
  - **1** cosmetic: alignment, wording, a colour that's only off.
- **Usage** is how often the finding's screen, or its control, was met
  in the last 30 days of hill-ops's event logs, from the map below: the
  count for a setting, a command or a control of palace's own (a key, a
  click, a wheel turn) when the finding is about one, else its
  screen's.

Usage is counted in three units, each night, all three in `tally.json`
(`counts`, by unit, kind and key):

- **events**, the times it was logged. These measure how often each
  screen logs as much as how much it's used: the preview logs a `panes`
  on every move in the list, the list itself one `start` a session.
- **sessions** it was met in. Sessions run for hours, so a panel
  opened once in a session counts as much as the list in view all of it.
- **hours**, the active hours it was met in: an hour of one session
  with one of its events. Notes counts every hour a session running
  palace logged anything, since the list is in view all the while.

The grade reads `unit` in `tally.json`, hours for now, set by `UNIT` in
`audit/tally.py`: every screen on one scale, which a chatty event
can't inflate, and still apart between what's always in view and what's
opened now and then. Use keeps shifting and so may the best unit; none
is right for good. So the report prints all three beside each grade,
where a ranking that hangs on the unit shows, and changing the unit is
`UNIT` and this paragraph.

The report prints the impact, the counts and the grade beside each
finding, so the ranking can be checked by reading it. Usage is counted
afresh each night, never carried, by `audit/tally.py`, which reads each
machine's logs and writes counts only; `--merge` adds up two machines'.

### Screens and their events

Each screen's count, from the events in hill-ops's README, under "The
event log", in each unit: its events, the sessions and the hours they
fell in (Notes: every hour of a session running palace). The first column is the name `audit/render.py` gives each
screen it renders, in its `screens.json` (`usage`):

| Screen | Counted from |
|---|---|
| Notes | `start` of a session running palace: every session meets the list, its calendar and its marks; a control, `used` with its `part` List, Map or Calendar and its `action` |
| Preview | `panes` with a `view`; a control, `used` with its `part` Preview and its `action` |
| Claude's pane | `panes` with a `claude` |
| micro over the panes | `over` |
| The panel: settings | `settings.open`; a setting, `settings.changed` with its `key` |
| The panel: command line | `command.open`; a command, `command` with its `name` |
| The panel: Claude | `claude.open`, `claude.ask` |
| Help | `help.open` |
| Key tree | `tree.open`, `tree` |
| Overview | `overview.pick` |
| Problems and errors | `problem`, `error` |
| Layout (widths, borders) | `resize`, `settings.changed` with `by: drag` |

The screens are rendered at the sizes of palace's panes in the windows
the logs hold most (to 2026-10-26, both machines): 254×60 or ×62 in 35
sessions, 308×60 in 20, 199×62 in 14. At Layout → App width 30% that
makes palace's pane 76×60, 92×60 and 60×62; the preview's, measured in
a 308×60 window, is 107×39. They're counted again when the audit is
changed, not each night, since a new size makes every screen new.

palace's own actions, a key, a click on a line or a mark, a wheel turn,
are logged as `used`, with the part of its help they were in and the
action's code name, never a note's title or path (work item 085). Each
counts under its screen, not in the screen's own count, as a setting or
a command does: as `used` by its way (`by`: key, click, wheel) and as
`control`, its part and action whatever the way, so an hour that met
it by key and by click counts once. A key that opens the panel (`,`
`?` `:` Space, Alt-c) counts as its control, and the panel's open
(`settings.open`...) counts the panel's screen: the two are never added
up. The strip writes its last `used` as it quits, after the session's
`end`, and it counts like any other. The logs are kept on
each machine; the counts add up those the audit can read, and the report
says which. A laptop's tally comes over from its last sync before it
slept, hours before the audit, tallied with the same findings so it
splits alike; `spans` in `tally.json` gives each machine's 30 days.

### What you type to Claude

hill-ops's log never holds what you type, so prompts to Claude's pane
aren't in it. The tally reads them from Claude Code's own transcripts
(`~/.claude/projects`, a file a session, on each machine) and counts
each by the action it says, from the table below: lower-cased, its
spaces folded and a last `.` `!` `?` taken off. Every other prompt counts
as `other`, never by its text, so neither `tally.json`, the report nor
git ever holds a prompt's wording (work item 090). A prompt a mod's
button sent, such as the band's `next:` (work item 089), counts as its
action `by button`. A slash command counts by its name, `by command`:
`/wrap` as `wrap by command`, a name not in the table as itself
(`/exit by command`), never its arguments, since a command's name isn't
your wording (work item 096). A prompt that quotes one is typed text.
A slash command a mod's button ran (its transcript line's `origin` is a
plugin's), such as the band's *wrap*, counts `by button` (work item 095).
Each machine's sessions count, not palace's alone, since Claude's band
shows in every palace session.

| Counts as | Typed |
|---|---|
| go | `go` |
| keep going | `keep going`, `continue` |
| push | `push`, `push it`, `commit and push`, `yes, push`, `yes, push both`, `yes, commit and push` |
| commit | `commit` |
| pull | `pull` |
| wrap | `wrap`, `wrap up`, `prepare to clear` |
| file it | `file it`, `yes, file it` |
| what's next | `what's next`, `what's next here` |
| do it | `do it`, `do so`, `start it`, `plz do`, `plz do it` |
| check | `check`, `check it` |

A wording seen often in `other` is added here by hand, in the same
commit as `PROMPTS` in `audit/tally.py`; a test checks the two agree.

### Repeated actions

Two actions in one session within 10 seconds of each other count as a
`pair` (`A > B`): a key or click that isn't a move (the arrows, the
wheel, a click on a line, the calendar's arrows) nor did nothing (a
click that hit nothing, a use that warned instead of acting), a command,
a setting changed in the panel (one palace changes itself counts as the
key or command that changed it; hill-ops work/057). A setting changed again at once counts once as `cycled`: a
setting stepped through its choices, looking for one. With the prompts,
these are the candidates for a shortcut (N7): an action done often
with no fast way to do it is an N7 finding, graded as the others, and
the report lists every candidate under "Accelerators".

### Marks and what a click on them does

Each mark palace draws, what a click on it would do, what it does now
and the steps it takes now, with how the report grades each row as a D4
finding: [usability-marks.md](usability-marks.md) (work item 101).

### When palace changes

A change can leave the logs counting something that's gone: a setting,
command or key renamed or removed, a control moved (a setting given a
key, so its `settings.changed` dries up while the need stays), or an
event that fires more or less often than before. Counts over 30 days
then mix the palace before the change with the one after it. This
happened once already: hill-ops was wrap until 2026-10-06, and the
panel's height is logged under both names.

The findings themselves come from the screens, rendered from the palace
of the night, so a change can't make one up; it can only rank it wrong.
So:

- **Actions, not names.** Usage is counted by action, such as "hide
  done items", whichever control did it, through
  [a table](actions.md) from each name the logs hold (old ones too) to
  its action, which a test keeps whole (work item 085). The tally counts
  each control, command and setting under its name and, as `action`,
  under the table's action, so a renamed name and a key and a command
  for one action add up, an hour that met both counted once; a name
  with no row (hill-ops's own commands) counts no action (work item
  140).
- **Split at the change.** A screen changed for an accepted finding is
  counted twice, before the change and since, from when its item was
  done, and the report prints both. Not at every commit that touches a
  screen's code: palace's list, map and calendar are all in one file,
  `src/hill/app.py`, which changes most days. `hello` events carry
  palace's version (`git describe`, since 2026-11-18), so a session
  started before the change, which still runs the old code, can count
  as before.
- **Settle first.** Until a screen has had about 10 sessions since it
  changed, its grade uses the count from before, marked as such.
- **Check the change.** A shipped change names the count it should
  move and which way, and `audit/check.py` gives the verdict: that
  count per hour of palace use over a fixed number of days of use
  before the change and after it, each session placed on its side by
  the version it ran. With one user and a handful of sessions a day,
  it says first, from the days before, the smallest change it could
  show, and after, "no change it could show" when the difference is
  within the spread (work/157).

A check is a line of `audits/checks.jsonl`, keyed by its change: the
item and the fix's commit in each repo, the count, the way, and
`finding` naming a row of `findings.jsonl` when one began it; the
ledger of findings gets nothing new (Pierre, 2026-11-26, work/157).
Each night keeps every open check's days, both machines', in the
audit's state, so the days before outlive the 30 days of logs, and a
night with changes writes their judgments into `checks.json`; the
judging run copies a verdict into its line, which is then judged no
more.

## Findings across nights

`audits/findings.jsonl` holds each finding once, with when it was first
seen, its screen, principle and impact, its latest counts and grade,
where it came from, and Pierre's verdict: accepted (and the item filed),
rejected, or later. One JSON object a line; the nightly run reads
`screen` (a row of the screen map), `verdict` (`accepted`) and `done`
(the instant the accepted finding's item was done) to split each
screen's counts at its latest change. `"from": "use"` marks a finding
that began from a count of use, a [signal](usability-signals.md) or an
accelerator; a finding with no `from` came from reviewing the
screens.

A finding's split is the count a change for it is judged by: its
screen, for now ("Split at the change"), since the counts split per
screen already.

- The report puts its proposals first, then the rest ranked, those seen
  before marked.
- While an accepted finding's item is open, its split proposes nothing
  new. Every other split proposes its top open finding, so findings on
  different screens move at once, each change still judged against the
  palace it lands in.
- The top open finding from use is proposed too, whatever its rank
  among the rest, when its split has no accepted item open: a count of
  use is small next to a screen's hours, so ranking alone would never
  reach it. It may be its split's top one already, and is then proposed
  once.
- The first audit after an accepted finding's item is done renders the
  new palace, grades every open finding again, and closes those the
  change made moot.
- A principle whose findings keep being rejected is reworded or taken
  out of this file.
