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
- [2026-11-24 to 2026-11-25](docs/design/decisions-2026-11-24-to-11-25.md)
- [2026-11-26 to 2026-11-27](docs/design/decisions-2026-11-26-to-11-27.md)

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

**2026-11-30 · An item names a session once it asks something.** palace
wrote an item's `session:` when a session started: before Claude ran for a
launch, and at SessionStart after `/clear`. A session started and left
then replaced the item's pointer and stayed an uncommitted change: one
item named an empty session (no turn, 90 s) for ten days over its real
last one, so `claude --resume` would have opened nothing (hill
work/168). Now the first question writes it, from the
UserPromptSubmit hook, which Claude Code also fires for a question given on
its command line (the offer's, the cold handoff). palace knows its own
session from the launch's state file instead, so the item's line is left
to say one thing: the last session that worked on it. Cleaning up the
leftovers such a line made belongs to the folder's sync, not to palace.

**2026-12-01 · The light palette is held to contrast; the glyphs carry the
status.** textual-light's status colours read at 1.6 to 3.5:1 on its grey
panes, so the preview's *next* label and the list's dots were hard to read
(hill work/170, two audit findings). Each light shade is now its hue
darkened to 4.5:1 on the darkest background words are drawn on, a chip,
and a test reads those backgrounds from Textual's theme, so a theme change
fails it rather than drifting. Darker, red, orange and yellow come close;
since work/162 the glyph's shape says the status, so closeness costs a
glance at most. The list's cursor line is dark blue while the list has the
focus, where any dark shade vanishes, so there a mark takes its dark
theme's shade (Pierre's ruling).

**2026-12-01 · A click rules a timed Decide; an untimed one stays typed.**
86% of rulings go as recommended, and a timed Decide names its option in
its timer, `(auto-pick at <instant>: <option>)`, a fixed place a script
reads already (./runner ticks it). So a click on *rule: <option>* in the
preview rules it now, after a question as `:go` asks, written as the
runner writes its tick but as Pierre's, `Decided <day>: <option>
(Pierre: "by click in palace"; recommended: <option>)`, committed alone
and pushed through the go's claim path, or typed into the item's own idle
session, since one item has one live session. An untimed Decide's option
is prose, which palace doesn't parse into an action, as a next step's
isn't (2026-10-27); a loop item's asks stay its driver's. The go a ruled
`run next: as written` gives is scan's to read, not palace's, so a
ruling typed in a session or written by hand gets it too (Pierre's (c),
hill work/179).

**2026-12-01 · A stuck repo's chip merges and pushes on a click.** A repo
stuck on sync showed only as an Overview line, missed while it grew (Pierre,
2026-11-30), and a session merged and pushed by hand five times that day.
palace's top line is always on screen and its use is clicks, so a repo
stuck 4 runs (an hour of sync's timer) gets a chip there, and a click and a
yes run integrate then the push on the machine named (hill work/169). The
yes is the word for the push, a public repo's too. Only the notes integrate
and a push fix get the click: a fetch that failed, a login or a runner's
fold need something else, so their chip says the note. palace reads one
file on each machine, which holds both machines' rows (desk
work/229), so there is one reader and one rule for when a row is stale.

**2026-12-02 · palace records its own stalls.** The list stopped answering
for seconds at a time on the home machine, and the only measure was a
headless timing of one function (work/181). So palace keeps its own record:
a thread pings the screen's loop and writes what every thread was in when
the answer is late, and each re-read of the folder writes how long its
parts took and how many notes differed. A fix is then judged against the
record before it and after it, and a stall with a cause nobody thought of
names itself. The record is a file of palace's own, not hill-ops's event
log: an error there is a signal the nightly audit judges, and a stall's
line holds function names, which mean nothing to the strip. Always on, no
setting: a record that has to be switched on isn't there when it's needed.

**2026-12-02 · A re-read keeps what didn't change.** The record of stalls
(above) showed every reload of the list a stop of 4 seconds on the home
machine, 3.6 of them reading and parsing all 3,500 notes again, about one
reload in two with no note changed at all (git or the scan said something
new, a session turned busy or idle), and one every 9 seconds at the median
(work/181). The reload stays one function with one path: mdvault keeps
each note it read and reads again only those whose size or time changed,
so every caller gets it without a rule of its own for when a re-read is
needed. Where a kept note's links point is looked up again when a folder
changes, since a link to a folder is a link to its README. The Overview's
lines take an item's `next:` from the note as read with the list rather
than reading 80 files again, and a path's links are followed once until
the vault next changes. A folder that comes from outside arrives closed
(Pierre, 2026-12-02): one line moves, not a folder's worth.

**2026-12-02 · What a path leads to holds while the vault's shape does.**
The first after of work/181 still read 356 ms a reload at the median on
the home machine, where 300 is felt: a note saved through a temporary
file and a rename moves its folder's time, which mdvault took for a
change of layout and looked every kept link up again, and palace followed
every note's path again, links and all, after any note's change, and
again for each session's line and the notes in sight. mdvault's shape now
moves only when a name or a link in a folder does, and palace keeps where
each path leads while it stays (`real()`), one rule for every caller.

**2026-12-03 · The contract's why where a run is meant.** The preview
put a dim line under the contract for each part not ✓, so the note
started up to four lines lower on 117 of 118 open items, for lines that
tell items apart little (the usability audit's 2026-11-21-02, accepted
by Pierre for work/183). The why answers "why doesn't the runner take
this?", a question only an item the runner is meant to take raises: one
with a `go:`, a `loop:` or `running`. Those keep the lines; every other
item keeps the one contract line. Not a click to open them: a state the
preview keeps per item is a second path for one line's worth.

**2026-12-03 · A line's help in parts, by line break.** With the help on
the top row of Claude's side (work/182) there are rows to spare, and the
help was still one run: an item's `Next:` started mid-row, and what a
pick does came after a long sentence, where a cut took it. palace now
writes a line break between the parts and puts the short ones first; the
panel gives each a row beside Claude and runs them on under the lines,
in its three rows (work/185, Pierre: "now that we have more space, we
could improve the message layout"). Not a field per part in the
`overview` message (`next`, `pick`): the panel would then know what
palace's lines mean, and each new kind of line would change both.
Pierre found that "a bit flat", so the help is sent as spans, as a
line's text already is, with bold for what to read first. Not Rich
markup in the string: a `[` in a `next:` would read as a tag.

**2026-12-04 · A go asked from outside the screen.** The go was palace's
keys and "go" typed into a session palace started; a desk session asked
for one typed `:go` into the strip through hill-ops's tmux socket, and
the phone had no way at all (work/186, parker 009's ruling). palace now
takes a request, a file in its state folder, and gives it as `:go ITEM`,
on the same checks, asking nothing, and answers in a file beside it how
it went. This widens two earlier lines: the band's command file runs two
commands on its own session's item and isn't exported (work/159, 166),
and the go is yours (work/114). Here any process of your account may
write a request for any item, and the request is the go: its `by` is a
label palace writes into the commit, not a check (Pierre, 2026-12-04,
by click in palace, recommended). A secret the caller holds was
weighed and left: processes of the account can already push and type
into the strip, so it would be a second thing to keep for no line held.
Not a confirm on the screen: nobody is there when the phone asks. Not
the strip's keystrokes: they land in a screen Pierre may be using, need
the socket, the strip's state and pane ids, and answer nothing a caller
can read.

**2026-12-07 · The ticks are the machine's.** Each hill-ops instance kept
its own ticks, with its zoom, as 2026-10-07 had it: "another hill's
work, or yesterday's, mustn't come in". That was about `z` zooming on
the projects selected in a session; ticks came 2026-10-10, and since
work/152 they name the projects you are on, for `:go all` and the dim
names too. On 12-07 two palaces had run at once in two instances, a
logout ended both in the same second, and the restart resumed the one
with fewer ticks: 18e9's 17 were never shown again (work/188). So the
ticks are one set for the machine, in palace's state folder, read and
written by every palace on it; a tick goes on the file as it is then,
and the poll follows a palace beside it. `recent`, `zoom_on` and the
projects open in the zoom stay in the instance, which narrows the
10-07 ruling to them. Not a new instance seeded from the last one's
ticks: 12-07's was a resume, not a new one, and it would keep the
instance path and add a rule (Pierre, 2026-12-07, "go with 188 as
decided", recommended). Not shared between machines.

**2026-12-07 · A your-turn row is drawn from the item.** replica's
change reports and its digest name items as your turn, and the Overview
drew each with a ⏳ of its own, in waiting's colour. The list's ⏳ also
ends run⏳, check⏳ and loop⏳, which aren't yours, and on 12-07 about one
such row in four named an item the list no longer marked as yours: 7 of
23 in the last 20 reports, 4 of the digest's 19 (finding 2026-11-15-02,
work/189). So the row starts as the Overview's item lines do, with its
session's ★ and its status's glyph, and ends with the mark the list draws
for it now: one helper (`turn_text`) draws both. The report says which
items to show; the mark is never its word. Not a fixed *due⏳*: a second
copy of the list's style, wrong on those rows (Pierre, 2026-12-07, "go
with live", recommended). It reads nothing of replica's files, so the
mark stays when parker writes the reports (replica 046, stage 8).

**2026-12-12 · The phone ticks by writing the file, not by asking.** A
go asked from the phone is a request palace takes (12-04), since a go
starts a session and wants a palace to give it. A tick is only the
machine's `ticks.json`, which the phone's filter and its push read with
no palace running, so a request would lapse then and the tap do nothing.
parker's cards writes the file itself, on the ticks as it holds them, as
a second palace would, and a running palace shows it within a poll. The
cost is a second copy of which projects tick together (`one_project`,
`tick_groups`); `tests/test_outside_readers.py` holds the two equal. Not
a `palace tick` command for the phone to run: the shim builds a checkout
on each new commit of hill or hill-ops, and a tap can't wait on that
(Pierre, 2026-12-12: "a tick/untick (or similar) button the same way
that we have show/hide", parker work/035).
