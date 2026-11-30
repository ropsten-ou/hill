# Design

Why palace is built the way it is. What it does is in the
[README](README.md), and what each part offers in its own README:
[mdvault](packages/mdvault/README.md), and, in hill-ops,
[keyline](https://github.com/ropsten-ou/hill-ops/blob/main/packages/keyline/README.md) and
[settings-panel](https://github.com/ropsten-ou/hill-ops/blob/main/packages/settings-panel/README.md).

The idea: work with Claude from micro, an editor with nano's simplicity,
and put that editor in a place for zooming out to see how notes and
documents connect, a mind palace of sorts.

## Principles

- **The folder is the source of truth.** Notes are plain Markdown files, and
  palace keeps no index or database beside them, so Obsidian, micro or any
  other editor can work on the same notes.
- **A real editor, with Claude in it.** Notes open in micro, where the
  micro-claude plugin talks to Claude. Inside hill-ops, micro runs beside
  palace, over the preview; on its own, palace hands micro the terminal. It
  picks up what changed when micro exits, rather than having an editor of
  its own.
- **Claude works where the note lives.** micro runs in the note's
  repository, or else in its project folder, so Claude's session is in that
  project and reads its `CLAUDE.md`.
- **Keys where they act.** Each pane has its own key line, like micro's key
  menu, showing what can be done there; the pane in focus is lighter and
  its line highlighted. Keys for the whole app go to hill-ops's strip.
- **Settings like a game's options, not a spreadsheet.** Every setting steps
  through a fixed list of values, so there's nothing to type and nothing to
  get wrong. They live in hill-ops's strip, which grows under palace, opens on
  the part you were in, and applies a change as soon as it sensibly can.
- **Programs own their settings.** hill-ops writes straight into each program's
  own config file (micro's `settings.json`), so the program stays the owner
  of its settings and there's no copy to keep in step; palace only
  describes its own, in `src/hill/hill.toml`.
- **Never lose what's there.** A new or renamed note never overwrites
  another; a settings file that can't be read is never written, and
  settings files are replaced in one step, through symlinks.
- **Commit notes, nothing else.** palace's own commits hold only notes and
  documents, and it makes them only in a folder that is a repository's top
  folder, so they never sweep up code or work in progress. It pushes only
  its own commits, and leaves yours to you.
- **Small parts, each usable on its own.** mdvault, keyline and
  settings-panel know nothing about palace; palace puts them together.
- **Tests never touch real notes or configs.** They point palace at
  temporary folders (`PALACE_VAULT`, `PALACE_CONFIG_HOME`,
  `MICRO_CONFIG_HOME`). clin's test suite, which didn't, once overwrote the
  real clin config.
- **The docs change with the code.** The READMEs say what palace does and
  change in the same commit as the code; this file says why.
- **Always in progress, steered by use.** palace has no finished state
  to rush toward. It changes a step at a time, as how it's actually used
  shows what to change next, so what it does gets measured: what each
  screen and key is used for is recorded, without the notes' content,
  and the usability audit weighs its findings by that use
  ([docs/usability-principles.md](docs/usability-principles.md)).

## Decisions

Oldest first; new ones go at the end. Each commit has the details.
The older ones are in files of their own, word for word, so this one
stays readable whole (work/107):

- [2026-09-29 to 2026-10-04](docs/design/decisions-2026-09-29-to-10-04.md)
- [2026-10-05 to 2026-10-06](docs/design/decisions-2026-10-05-to-10-06.md)
- [2026-10-07 to 2026-10-09](docs/design/decisions-2026-10-07-to-10-09.md)
- [2026-10-10 to 2026-10-24](docs/design/decisions-2026-10-10-to-10-24.md)
- [2026-10-26 to 2026-10-28](docs/design/decisions-2026-10-26-to-10-28.md)
- [2026-11-04 to 2026-11-07](docs/design/decisions-2026-11-04-to-11-07.md)
- [2026-11-09 to 2026-11-11](docs/design/decisions-2026-11-09-to-11-11.md)
- [2026-11-14 to 2026-11-19](docs/design/decisions-2026-11-14-to-11-19.md)
- [2026-11-20 to 2026-11-23](docs/design/decisions-2026-11-20-to-11-23.md)

**2026-11-24 · A commit is refused while the export check is red.** The
weekly publish refused palace six times for a private name or a broken
link that a commit had let in days before, three times over a red
`tests/test_export.py` read as a failure main already had. So hill's
pre-commit, `deploy/export-gate`, runs the export's check on the tree
the commit would make, from the index rather than the working tree,
which sessions share. It refuses while that tree is red, not only when
the commit makes it so: a red tree that got in heals at the next commit
instead of at the publish, and a ratchet would leave it red until
someone read the suite. A commit of `work/`, `audits/` or `deploy/`
alone goes in unchecked, so items are written while it's red. The gate
fails open, since a commit is undone in a second and the publish keeps
its own check; `EXPORT_GATE=off` commits anyway (work/151). The same day the gate
moved to hill-ops, beside the check it runs (`export/pre-commit`, hill-ops
work/055), so hill-ops's commits pass it too and one copy takes its fixes:
`deploy/export-gate` is a head that runs it with hill's exceptions,
`deploy/export_known.py`, and passes with a line where it isn't there.

**2026-11-24 · A tick names the projects you are on, for more than the
zoom.** Pierre works with the list unzoomed and folds projects to
focus, so the ticks were what said which projects he was on, and a
ticked project differed from the next by one glyph. With some ticked,
the others' names go dim, but not their marks: a colour in the list
says something waits on you, and that must show in a project set aside
too, so dimming whole projects or colouring the ticked ones (every
colour already means a status) were ruled out. `:go all` takes only the
ticked projects, by the same rule as the look, so what stands out is
what it acts on; with none ticked, both are as before rather than
`:go all` doing nothing for who never ticks. The go line keeps its
totals whole and says what `:go all` would take, so nothing waiting
hides behind a tick (work/152).

**2026-11-25 · A button is underlined as well as on its chip.** The
chip, `$foreground 12%`, stood off the pane at 1.25 to 1.4:1, under the
3:1 a mark that carries meaning should reach, so the nightly audit
found a button that hardly showed (its finding 2026-10-28-01). Of the
three ways to 3:1, the underline is one token in `LINK_CSS` and in the
words' colour stands off the pane at 10:1 or more in every theme. A
share of `$foreground` reached 3:1 in all three themes only at 52%,
where the words flip colour and the chips turn into grey blocks, far
from the light chip asked for; an edge either side of the words would
be code at each click, which `LINK_CSS` exists to avoid. So the 091
look keeps its chip and gets back the underline it had dropped: a
button now carries a prose link's mark too, and the chip is what tells
them apart (work/153).

**2026-11-25 · A screen capture is a note, previewed as the screen.**
What only Pierre's eyes judge in a live check comes as a capture the
test bed saves (hill-ops work/053), and he judges it where he reads
items: palace lists `.ans` files beside the notes and the preview shows
one as the screen it holds, from its ANSI colours. ANSI text, not an
SVG: Textual's screenshot sees palace's own app, not the strip, the
side panes and Claude's pane, which are the look. mdvault loads a
non-Markdown file plain, since a picture of palace shows frontmatter
and links that aren't the capture's own.

**2026-11-25 · palace restarts onto new code by itself once you've been
away.** The restart was the last hand in a scripted live check (hill-ops
work/053; Pierre, 2026-11-20: straight to automatic, with a notice and a
veto by any key, 0 off). Idle is no key or click from any terminal
attached (tmux's client_activity), no session at work and nothing over
the side panes. Only from a live checkout, since from the tree a save
would set it off. Tried or kept once per pair of commits, remembered in
a file, since palace-loop may bring back the same checkout and a retry
each idle stretch would loop. The notice is the top line and a ↻ on
palace's tab, so it shows while one pane shows at a time too. A change
to hill-ops's own code still needs `:restart all`, which parks sessions:
that half waits on reading what parking does.

**2026-11-26 · `:restart all` takes the newest checkout, and a hill-ops
change restarts it all once idle with no session running.** Since palace
runs live checkouts (work/143), `:restart all` started hill-ops again on
the checkout it began on, so a change to hill-ops never came up, and a
new hill-ops that failed at start left nothing to fall back on (hill-ops
work/053; Pierre, 2026-11-26: "go with (a)"). The `palace` command now
runs hill-ops under palace-loop's rule, one rule for both: the newest
checkout, else the one that ran. For hill-ops that is the hill-ops that
ran before the restart, not `current`: `current` is proven by palace
running, and a pair can hold a palace that runs and a hill-ops that
doesn't, so one record for both would let either half's fallback name
the other's broken checkout. Only a restart falls back, since a first
start that ends at once may be a `--resume` list you left. palace
hears which checkout hill-ops runs, so it sees a change to hill-ops's
own code after its own restarts, and restarts it all by itself only
while no Claude session runs (Pierre, 2026-11-20, auto-picked
2026-11-26): an idle session may have a background task that would die
with it, and a parked one has none.

**2026-11-26 · More than one finding is proposed a night: one per
split, and the top one from use.** One at a time was there so each
change is judged against the palace it lands in. In a month it gave no
such judgment ("too small to read as one" each time), findings came
faster than one at a time shipped them (47 in 32 nights, 40 never
proposed), and the 4 that began from a count of use ranked 15th to 39th
behind findings graded on a whole screen's hours (hill work/155). Now
the hold is per split: while an accepted finding's item is open, its
split proposes nothing; every other split proposes its top open
finding, and the top open finding from use is proposed whatever its
rank (hill work/156; Pierre, 2026-11-26: "go with (a)", then "a, go").
The split is the screen for now, since the counts split per screen
already. Notes holds 26 of the 41 open findings, so Notes stays at one
at a time until the split can be the count a change names (work/157):
the rule is worded on the split so that change needs no rewording. A
signal ranks on its own count among the signals, not against screens'
hours, which it would never reach.

**2026-11-26 · A shipped change is checked by a script, keyed by its
change.** In a month the reports reached no verdict on a change
(hill work/155). Now a change names the count it should move and which
way, in its own line of `audits/checks.jsonl`, and `audit/check.py`
compares that count per hour of palace use over the 14 days of use
nearest the change on each side, a session placed by the version it
ran (`hello` and `start` carry them), not by the day. A line per
change, not a field of a finding: the first changes to check came from
no finding, and an accepted finding's row moves its screen's split
(Pierre, 2026-11-26: "go with (a)"). A machine-day is the unit, since
picks cluster by it, and the smallest change the days before could
show is said before the after exists, so "no change it could show" is
a reading, not a shrug. The nightly keeps the rows, since the logs go
after 30 days.

**2026-11-27 · The band asks palace through one command file.** A click
on the band's status sets the item's status (hill work/159), and the mod
can write files but not call palace. It writes one palace command line
to a file beside `$PALACE_SELECT`, and palace runs it only if the
command is on `claude.ASKABLE` (`set-status` for now), on the session's
own item. One channel and one writer: the status goes through
`set_status`, so `since:` and the goes row that credits your input come
with it, where the mod editing the item would be a second writer that
skips them; and the next band mark that acts is a line on the list, not
a file and reader of its own (Pierre, 2026-11-27: "go with a"). The
path isn't exported, so Claude doesn't write it by mistake for a click.

**2026-11-29 · An Overview pick shows the session and keeps the focus.**
A pick of a your-turn line in the Overview (*due⏳*, *go*, *decide 2❓*,
*veto 15:45⌛*) took the focus to Claude's pane, as a click on the mark
does (2026-11-09). A Ret that picks, pressed twice, then landed at the
cold offer, where Ret alone starts Claude on the item unclaimed: a
session you didn't ask for, on an item whose last session may be an
unattended run's (the usability audit's finding 2026-11-10-02; hill
work/163). Now a pick shows the session and says why, and the focus
stays in hill-ops's panel, so a second Ret only picks the line again; a
click on the mark in the list still takes the focus there. A pick only
selects, which is what a pick does everywhere else in the Overview,
rather than the offer ignoring a Ret just after a pick, a timing rule
in a second place (Pierre, 2026-11-29: "A for 162 and 163 too").
