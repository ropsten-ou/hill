# The notes screen

Three panes, each with its own key line at the bottom showing what can be
done there, like micro's key menu, and inside hill-ops a fourth, Claude on the
note. Inside hill-ops, the preview and Claude run in panes of their own beside
palace's, with hill-ops's strip under them, and palace, its list over its
calendar, keeps the window's height:

```
┌──────────┬──────────────┬───────────┐
│ Notes    │ Preview      │ Claude    │
│          │              │           │
│          ├──────────────┴───────────┤
│ Calendar │ hill-ops's strip         │
└──────────┴──────────────────────────┘
```

Their widths are hill-ops's settings (Layout → App width and Claude width,
which can also hide the Claude pane), or a drag of the border between
them; the preview takes the rest.

**On a phone: one pane at a time.** Below hill-ops's Layout → One pane
below (100 columns by default), hill-ops shows one pane at the window's
full width, the strip under it, and tabs at the start of the strip's line
to switch them by a tap (see One pane at a time in hill-ops's
[panes](https://github.com/ropsten-ou/hill-ops/blob/main/docs/panes.md)). palace names its tabs Notes,
Preview and Claude in its hello, and hill-ops tells it the mode
(`layout.mode`). One pane at a time (work item 127):

- the list takes the window: no calendar, and no preview of palace's own,
  since the preview has its tab; the settings stay as they were, and side
  by side shows both again;
- a line keeps to the list's width, so the list never scrolls sideways:
  the guides take 2 cells a level rather than 4, the marks at the right
  give way as ever until the title has 12 cells, and then the title is
  cut with …, so *086-usability-audit-ju…  1❓ due⏳* keeps its *due⏳*; a
  folder's counts drop their words, *○1 □2 ⏳1 ❓4*, the glyphs and their
  colours saying which;
- a tap on a note selects it and stays on Notes; Ret, or a tap on the
  note already selected, shows the Preview tab (`tab.select`); `e` opens
  micro in a tab of its own, which gives the tab back when it exits;
- the Claude tab carries the mark of the session in Claude's pane, so you
  see from Notes that Claude asks: *❓* while it asks, *\** while it
  answers, none while idle (`tab.mark`).

From the phone: Termius, by ssh over Tailscale to either machine's
tailnet name, with a key of the phone's own and `~/.local/bin/hill --new`
as the startup snippet, an instance of its own with its own layout. Not
mosh yet: taps don't reach palace over it. `:work` on an item, then
`/remote-control`: talking to Claude goes on in the Claude app over Remote
Control; the Claude tab is for starting an item's session and glancing at
it.


- **Notes** (left): the folder's notes, folders first, and every top-level
  folder, even one with no notes yet (dimmed, *no notes*). A work item
  is marked by how far it has got, in a rainbow (see [Work
  items](../README.md#work-items)), and each folder above says how many it holds of
  those still in progress (*□ 2 waiting*), even when closed. A project's
  `work/README.md` is its **desk**: it comes first in `work/`, labelled
  *desk*, and while replica's newest daily brief has rows for the project
  that you haven't seen, its line ends with how many, *3◇*, which goes
  once its preview has shown them (work/141). The list follows the vault: a
  note or folder added, changed or removed outside palace (by Claude, the
  shell, Finder, a sync or a pull) shows within two seconds, and the cursor,
  the scroll and the preview stay where they were. A folder that comes
  this way arrives closed, so one line moves and not a folder's worth
  (work/181). `e` opens the note in
  micro (where Alt-c talks to Claude), `n` new (in the folder
  under the cursor), `/` search titles, `w` only work items in progress
  (see [Work items](../README.md#work-items)), `z` zoom on the ticked projects, `t`
  tick one in or out (see [Zoom](zoom.md)), `,` settings, `q` quit, `r` rename
  (links to it aren't updated). Ret (Return) and a click do the same:
  select, and open or close a folder; they never open micro, so moving
  around the list doesn't. A folder's arrow (▶ ▼) and a project's box
  (☐ ☑) light up while the mouse is over them, so you see what a click
  there will hit. palace starts where you left it, even after a
  crash: on the same note or folder, in the map if you were, so the
  preview and Claude show that note again. Inside hill-ops, that's where its
  instance was left.
  micro runs in the note's git repository, or else in its project (the
  top-level folder it's in), so Claude's session is in that project and
  reads its `CLAUDE.md`, if it has one. Inside hill-ops, micro opens over the
  preview, beside palace, which stays in sight; once you quit micro, the
  preview is back, on the note, read again. One at a time: while micro is
  open, `e` on another note says so.
- **Calendar** (under the notes): notes by the day they last changed, as
  many weeks as fit, up to Calendar → Weeks shown. ← → move a week, ↑ ↓ a
  day, Ret or a click lists the notes last changed that day, Esc shows all
  notes again, `c` hides or shows it.
- **Preview** (right): the selected note, with its tags, what it links to
  and what links to it, each note by its title, or by its folder-relative
  path, `projects/hill/README`, where more than one note has that title, as
  the map shows their folder (work/161); a screen capture, a `.ans` file such as the test
  bed's `look` saves for a live check of the look (hill-ops work/053), as
  the screen it holds, in its colours, each row whole and the preview
  scrolling sideways to it. A capture is in the list as a note, by its
  file name, with no fields or links of its own, whatever its screen shows; for a done item to push, the commits that keep it
  so (see the [marks](marks.md)). A work item's status, in words and in
  its mark's colour, and its next step show under its title,
  *waiting · next  Write the plan.*, the status alone when there is no
  step (a done item), since the list says it only by a glyph
  (work/149, 162); with Preview → Frontmatter shown its pane says both, so
  the line goes. The step is a button: its words sit on a chip,
  underlined, lighter than the pane in a dark theme and darker in a
  light one, as
  everything a click acts on in palace and its panes does, and brighter
  under the mouse. A click on it starts Claude on the item, as `:work` does; not on a done or dropped item, or a mirror's,
  where palace offers no session. Under it, for an item not closed, what
  it hands a runner run, from the scan (`contract`, desk work/190):
  *contract trigger ✗  prompt ?  check ✓  stop ✗*, a ✓ dim.
  For an item the runner is meant to take, one with a `go:`, a `loop:`
  or `running`, a dim line follows for each part that isn't ✓ with why,
  in the scan's words, so "why doesn't the runner take this?" has its
  answer on the item (work items 132, 183); on any other item the note
  starts under the one line. The list marks none of it: nearly every item
  misses a part. After a click on an item's 🤍, its
  dead job shows above the note, with a *start again* button; an item's
  open timed Decides show there too, each with *rule: <option>*, which
  rules it (see the [marks](marks.md)). A desk's preview starts with replica's rows for its
  project, from replica's `desk.json` (on the Mac, the copy sync makes,
  `desk-<machine>.json`): *◇ desk 07:00*, then a line per row, its mark (◎
  could close, ⏸ stalled, ⏳ yours, ★ first, ⇡ a count your act fills, ✚ a
  candidate), its item and why, at most 12, then the desk log's last
  lines, dim. A click on a row selects its item. Showing them marks the
  brief read, with a `report-read` row (`how` desk) in `goes/`, as the
  Overview's reports do. `f` full width and back (inside hill-ops, the whole
  window), `p` hides or shows it, `e` opens it in micro. With Preview →
  Frontmatter on (off by default, kept per hill-ops instance), the note's
  frontmatter sits in a pane of its own between the title and the note,
  as written in the file, keys dim and `status:` in the item's colour, up
  to 10 lines before it scrolls, so an item's state and next step are in
  sight without opening it; its `next:` is then the step to click, and
  the title doesn't repeat it. A note without frontmatter shows no pane.
  `:frontmatter` (Space v f) flips it.
- **Claude** (inside hill-ops, on the right): Claude Code itself, on the note; see [Claude's pane](claude-pane.md).

The pane with the focus stands out: its background is lighter than the
others' (darker, in a light theme) and its key line is highlighted. The
focus follows the mouse: moving it over a pane gives that pane the focus,
without a click, from the list to the calendar or the preview, and across
the panes beside palace. It does so lazily. Where a key took the focus
away, such as Tab, or `e` opening micro, the mouse resting there doesn't take
it back with a nudge: it has to move a few cells first, so a hand brushing
the mouse or the trackpad while you type never sends your keys to palace,
where `q` quits. hill-ops's settings panel, under the preview and Claude,
follows the mouse the same way and is lighter while it has the focus, and
so does micro when it's open over them, though it can't see the mouse
move: hill-ops watches the mouse for it. micro shows the lighter background
with a colorscheme that leaves the background to the terminal, such as
simple. Claude's pane follows it too, with a session or without one:
Claude in its fullscreen mode watches the mouse, and while no session
runs, the pane's own screens (the offer, the *ended* line, a done item's,
a mirror's or the runner's message) ask for the mouse's clicks and drop
them, so that hill-ops watches the mouse for them, as for micro. A pane
busy drawing, such as the preview showing the note just selected, handles
the mouse's moves across it late, once the mouse may have gone on to
Claude's pane: those never take the focus back, since the preview, and
palace itself, busy after a selection, take it only for a move made after
the one that last took it, or after hill-ops's strip last moved it, as
each move was read from the terminal (hill-client's `take_focus`). The
preview writes each one it drops to `focus.log`, in palace's state
folder; hill-ops's event log traces every move of the focus and what made
it (its `focus` lines). A click, or palace moving the focus itself, such
as `:work`, doesn't count yet as a move a late one has to beat (work/125). The help, the command line and a question in hill-ops's strip keep
the focus until a click or Esc. Between micro's editor and its chat, which
are micro's own splits, a click still moves the focus, as it does into
your shell (`!`).

Text you select with the mouse, in the preview or in hill-ops's settings
panel, goes to the clipboard as you let go of the button, as in a terminal, with no
key to press; paste it anywhere. palace writes it for the terminal (OSC
52), which hill-ops's tmux passes on, so it works over ssh too; in iTerm2,
"Applications in terminal may access clipboard" must be on. The notes
list has no text to select: a drag there is a click.

Tab moves between panes too, from palace's own on to the preview's and
Claude's, and back. In the preview's pane, palace's keys work as in
palace's own, `Ctrl-q` too; in Claude's, what you type is Claude Code's, so
they're in hill-ops's strip.
Inside hill-ops, the keys for the whole app (`,` settings, `?` help, `:` command
line, `!` shell, Tab next pane, `q` quit, `Alt-c` Claude) leave the panes'
key lines for hill-ops's strip, where a click runs them.
hill-ops's Claude, in the strip, knows palace's open work items, and can file a
new one in `work/` for what palace doesn't do yet (written, not committed;
the list shows it at once, in pink): palace's profile names the folder.
`!` opens your shell in the folder (inside hill-ops, over the preview, as micro
does); palace picks up what changed when you leave it. Folders you close stay closed, also next time: a search or a day
opens them only while it needs to, but opening a note inside one, or coming
back to one from the map, opens it again. In the map, branches stay as you
left them while you edit.

palace's top line says how the git repository of the note or folder under
the cursor stands, such as "hill-ops: all pushed" or "palace: 1 change not
committed" (counting notes and documents, as palace's commits do), or "not
in git" outside any repository, as for `~/projects/Home.md`. It's looked
up off the screen's thread as the cursor moves, so moving never waits for
git. palace reads git without its optional locks, so that a commit made
meanwhile, by Claude or by you, never fails on palace's `index.lock`. A
repo stuck on sync an hour or more gets a chip there too, which a click can
merge and push ([stuck.md](stuck.md), work/169).

Under the top line, while work items wait on your go (*due⏳* or *go*), a
line sums them up: this machine's by kind, each other machine's, and
`:go all` when it would give one, such as *go: 3 here (2 ready, 1 due) ·
1 on server · :go all*, or *go: 5 on server* with none here; *:go all 2*
with projects ticked, as [Zoom](zoom.md) says. It counts
the same items as the Overview's group of your goes (see [Your
go](overview.md#your-go)), whose heading says the same, zoomed or not. A
click on it runs `:go all`, which asks first, with the count. It doesn't
open the Overview: a panel you reach with the mouse puts its focus on the
line to ask Claude, where Ret would do nothing. With nothing waiting on
your go, the line isn't there and the list keeps its row (work/119).

When you quit, palace commits changed notes and documents to git and pushes
its commits, if the folder is a git repository's top folder: a notes folder
kept in its own repository, say, but not `~/projects`, which isn't a
repository (its projects commit on their own, if they have one). Only these
go in palace's commit: Markdown and text, documents (PDF, Word,
OpenDocument, RTF, slides and sheets), diagrams (`.canvas`, `.excalidraw`,
`.drawio`, `.svg`, Mermaid, PlantUML) and schema files (`*.schema.json`,
`*.schema.yaml`). Code, data, images and anything staged by hand stay out.
Commits of your own are yours to push: while one is waiting, palace doesn't
push, since its commits would take yours along. Committing and pushing can
each be turned off in settings.

Inside hill-ops, palace also reports its errors to hill-ops's event log, for Claude
(see "The event log" in [hill-ops's README](https://github.com/ropsten-ou/hill-ops/blob/main/README.md)): a note it
can't create or rename, a setting it can't save, a program it can't start,
and a commit or push that failed. It reports them in its own words, such as
"push failed", never with a note's title, a path or git's message; it shows
you those itself. The sync runs once palace has left hill-ops's channel, so
palace says hello again to report it.

It tells the event log what its own keys, clicks and mouse wheel did too,
so the usability audit can count how each control is used: the name of
the action, such as `toggle_map` or `cursor_down`, whether a key, a click
or the wheel did it, and the part of palace it was in (List, Map,
Calendar, Preview), never on what: `/` is `search`, never what you type,
a click is `select_cursor`, never which note, a click on a folder's name
or Enter on it is `toggle_node`, as its arrow is, since that's what it
does, and the wheel over the list, the map or the preview is
`scroll_down` or `scroll_up`. In the list, a use also says what kind of
line it was on, never which, so the audit can tell what finding a note
costs (work/113): whether the list was zoomed and how many lines it had;
for a pick or a fold, whether the line was a project, a folder, a work
item or another note; for a work item, whether it was your turn and where
the Overview lists it (`top`, `quiet` below its rule, or `no`); for a
fold, whether it opened or closed. hill-ops keeps only those words, each
from its fixed set. hill-ops
writes a run of the same, such as ↓ held down or the wheel turned on, as
one line. A hint clicked, a command or the key
tree aren't told again, since hill-ops logs those itself.
[docs/actions.md](actions.md) says which action each of those names, each
command and each setting stands for, old names too, so a count survives a
rename.

palace's hello says its version, `git describe --always --dirty` of its
checkout (`e97ff94-dirty`), else the installed package's, which hill-ops
writes in the log's `hello`: the audit can tell a session that ran palace
from before a change from one that ran it after.
