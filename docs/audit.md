# The usability principles and the nightly audit

[docs/usability-principles.md](usability-principles.md), with its
[questions](usability-questions.md), lists the
usability principles palace's screens are checked against, each a
question with its source, and how a finding is graded: its impact times
how often its screen or control is used, from hill-ops's event logs. A
nightly audit asks them of each day's changes (its judging step is being
built). On the machine that runs it, `palace-audit.timer` (in `deploy/`,
which the public tree leaves out with `audits/`) runs
`python3 audit/nightly.py` at 02:00: when a commit in hill or hill-ops
since the last audit touches more than `work/` and `audits/`, it renders
the screens into `audits/<day>/screens/`, diffs them with the last
audit's into `screens.diff` (none on a first night, or when the renderer
changed), lists the commits and the docs' diff in `changes.md`, writes
the usage tally to `tally.json`, re-grades the open findings of
`audits/findings.jsonl` from that tally into `regraded.jsonl` (`python3
audit/regrade.py`: every count read from the tally, never typed in, so
the judging run copies them rather than running a program; a test checks
the copy), and adds a line to
`~/.local/state/palace-audit/log.jsonl`. Without such a commit it stops.
Every night, a commit or none, it first adds the picks in the list that
are new since the night before, both machines', to `picks.jsonl` beside
that log (`audit/picks.py`): one line per pick with the words palace
logged on it and whether it was a find (a pick right after the wheel or
folds), never a note's title or path, so a count atom can wait on finds
(`"find": true` lines) and the count goes on after the item that asked
for it (work/150).
It never commits, fetches or pulls. `--project PATH` audits another project instead,
from its `audit/audit.json`: the paths whose commits count as a change, its renderer
(which writes the same `screens.json` and text screens), the docs `changes.md` diffs,
the render command and its own log; into `PATH/audits/<day>/`, with no tally. Its screens come from
`uv run --group audit python audit/render.py OUT`, which drives palace
as the tests do, on a sample folder of its own with the clock stopped,
and a session record with one session parked (`=`) and one cut off (`!`),
and saves each screen as text and SVG, in three themes; `--check`
renders twice and fails if the two differ. Its usage counts come from
`python3 audit/tally.py`, which reads hill-ops's event logs, never
writes them, and prints counts per screen, setting, command and key
(each of palace's own by its way, `used`, and by its part and action, `control`;
each control, command and setting also under its action in [actions.md](actions.md), `action`;
a setting palace changed itself, `by: app`, counts only as the key or command that changed it)
over the last 30 days, with actions that come in pairs and settings
stepped through their choices, the signals, uses that lead nowhere
([usability-signals.md](usability-signals.md)), and what you typed to Claude, read
from Claude Code's transcripts and counted by a list of words in the
principles doc (any other prompt as `other`, never its text), in three units (events, sessions and active
hours, the grade's unit named in `unit`), split where `--findings`
(audits/findings.jsonl) has an accepted finding's item done; `python3
audit/upkeep.py` reads the same logs for the actions a day spent keeping
the list usable (folds, ticks, zooms, going back), and `--cut` compares
before and after a change; `--merge` of tally.py
adds up the tallies of
two machines, with each one's 30 days in `spans`, and joins their
`picks`, which tally.py lists when run as a command. The Mac's comes from
its sync, which puts it beside the audit log on the machine that audits;
its picks reach `picks.jsonl` that way. Every night too, `audit/check.py` keeps each open
check of `audits/checks.jsonl` (a shipped change, the count it should
move and which way) as rows of a machine-day a side, this machine's and
the Mac's (its tally carries them as `checks`, beside `picks`), in
`checks/` beside the audit log, where they outlive the logs; a night
with changes writes their judgments to `audits/<day>/checks.json` and a
line of each into the log's `checks` (work/157).
`audit/gaps.py` reads the same logs for a use undone at once (tally's
`reversed`): the gap from the first run's last notch to the undoing
run's first, from hill-ops's `ms` and `last_ms`, and each run's notches,
by part, to tell a wheel overshoot from a look back (work/173).
A part of the principles, [usability-marks.md](usability-marks.md), has a table of every mark palace draws, with
what you'd expect a click on it to do, what a click does now and how
many steps it takes, which the audit grades whether or not anyone
clicks the mark; a test checks that the table has every mark in the
help's "Work items" legend, and that the legend has every mark palace
draws.
