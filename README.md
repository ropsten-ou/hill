# palace

A notes screen for a Markdown vault, with micro for editing and Claude in
micro. It runs above the strip of [hill-ops](https://github.com/ropsten-ou/hill-ops/blob/main/README.md), which holds its
settings, with its preview and Claude on the note in panes of their own
beside it; micro opens there too.

![palace in hill-ops, on the starter folder: the notes, a work item in the preview, Claude's pane and the strip](docs/screenshot.svg)

## Getting started

On PyPI palace is `hill`, and so is the command you type.

### What it needs

- [uv](https://docs.astral.sh/uv/), which installs palace and the Python
  it runs on (3.11 or later).
- [tmux](https://github.com/tmux/tmux), which hill-ops, the strip, runs
  palace in.
- [micro](https://micro-editor.github.io), the editor `e` opens a note in.
- [Claude Code](https://claude.com/claude-code), signed in, for Claude's
  pane beside the preview.
- For Claude in micro and in the strip:
  [`claude-agent-acp`](https://www.npmjs.com/package/@agentclientprotocol/claude-agent-acp),
  from npm, and the micro plugin
  [micro-claude](https://github.com/ropsten-ou/micro-claude/blob/main/README.md).

On macOS, with Homebrew:

```bash
brew install uv tmux micro
npm install -g @agentclientprotocol/claude-agent-acp
git clone https://github.com/ropsten-ou/micro-claude ~/.config/micro/plug/claude
```

On Debian or Ubuntu, `sudo apt install tmux micro`, and uv from its
[installer](https://docs.astral.sh/uv/getting-started/installation/);
the other two lines are the same. palace runs without micro or Claude
Code; only what uses them doesn't (`e` says micro isn't installed).

### Quickstart

1. Install what it needs, above.
2. `uv tool install hill`, which brings hill-ops, the strip, along.
3. `hill` in a terminal. The first time, it asks which folder of notes
   to show: Ret alone makes `~/notes`, a few notes to try it on (or
   takes `~/projects`, if you have one).
4. Look around: select the garden's work item, and the preview shows
   it, with Claude's pane beside it; `e` opens it in micro, `,` opens
   the settings in the strip, `?` the help, `q` quits.
5. For a folder of your own, `hill FOLDER` shows it this time; to keep
   it, set `folder` in `~/.config/palace/settings.json`, or take
   `folder` out to be asked again.

What follows says how palace works: each part of the screen, work items,
the settings, and how to work on palace itself. Every key, command and
setting, with its choices and default, is in [the
reference](docs/reference.md), generated from what palace declares.

## Running palace

```bash
uv tool install hill   # palace, with hill-ops under it
ln -s ~/projects/hill/bin/shim ~/.local/bin/hill         # or from this folder
ln -s ~/projects/hill/bin/shim ~/.local/bin/palace
ln -s ~/projects/hill/bin/shim ~/.local/bin/palace-loop
hill              # the notes screen, for the folder chosen on the first start
hill FOLDER       # ... or for another folder, this time
```

On PyPI palace is `hill`, and so is its command; `palace` is a second name
for the same command. It brings along `hill-ops`, the strip it runs above
([hill-ops](https://github.com/ropsten-ou/hill-ops/blob/main/README.md)), and `hill-mdvault`, its vault package. The
imports are `hill`, `hill_ops` and `mdvault`; its folder and repo are `hill` too.

`bin/shim` runs the command its link is named after from palace's own
`.venv`, after `uv sync` has brought `.venv` in line with `uv.lock`, so a
changed dependency is installed at the next start. A `uv tool install` copy
doesn't update, and broke palace when wrap-client became hill-client. It
finds uv on PATH, else in `~/.local/bin` or `/opt/homebrew/bin`, so the sync
runs also where PATH lacks them: over non-interactive ssh, in a tmux server
started from it, under systemd.

palace starts itself inside hill-ops, from its own environment, when it runs
in a terminal, so the settings are in the strip under it; `PALACE_NO_HILL=1`
keeps it on its own.

Each palace in hill-ops keeps a layout of its own in hill-ops's instance (see
[Instances](https://github.com/ropsten-ou/hill-ops/blob/main/README.md#instances)): its place, whether the
calendar and the preview are shown, and hill-ops's widths. So two running at
once don't move each other's. `hill` takes up the last instance
that isn't running, `hill --resume` picks one from a list, labelled with
the last three projects you selected notes in, and `hill --new` starts a
new one, from the last layout of any. The ticks are the machine's, not
the instance's: every palace on it shows the same ([zoom](docs/zoom.md)).

palace shows the Markdown files in a folder. The first time it starts in
a terminal it asks which, and keeps the answer as `folder` in its
settings.json (`~/.config/palace`): change it there, or take it out to
be asked again. Ret alone takes `~/projects` where there is one, else
`~/notes`, which it makes, if it isn't there, from the starter folder
(`src/hill/starter`): a home note, a note of keys, and a made-up
project with a README and a sample work item. A folder given to `hill`,
or `$PALACE_VAULT`, is shown instead, and then palace doesn't ask.
Started outside a terminal before it has asked, it shows `~/projects`,
else the current folder, without keeping it. It skips hidden folders and
dependency or build folders such as `node_modules` and `target`.

## The notes screen

The three panes, the focus, the keys and what palace commits are in
[docs/notes-screen.md](docs/notes-screen.md); Claude's pane, Claude Code
on the note, in [docs/claude-pane.md](docs/claude-pane.md).

## Work items

Work goes in work items, one conversation with Claude each, so the next
conversation starts from the file rather than from the chat. palace
marks them, counts them and gives each its own Claude session; what an
item is, below, is the pattern it reads. palace doesn't make Claude
keep to it: put that in your `CLAUDE.md` (the folder's, or
`~/.claude/CLAUDE.md`); it's written so it can be copied there.

### What a work item is

A project's items are Markdown files in its `work/` folder, numbered:
`work/012-panel-hover-focus.md`. `work/README.md` lists the open ones,
a line each, and the project's README links to it. An item starts with
frontmatter, then a title and four sections:

```markdown
---
status: waiting
since: 2026-10-07
created: 2026-10-05
next: "once decided: the map in the dark theme"
---
# The map follows the theme

## Goal
What it's for, and what it changes.

## Before
- [ ] Decide: the dark theme's colours, or a map theme of its own?
  Recommendation: the theme's, one thing less to set.
- [x] [garden 004](../../garden/work/004-themes.md) done: the themes.

## Notes
- 2026-10-06: what was done and decided, dated.
- Waits on your answer to the decision in Before.

## Done when
What shows it's done.
```

- `status:` is open, ready, doing, waiting, running, done or dropped.
  Three wait on something, and say what at the end of their Notes:
  `ready` waits for your go (the plan is there), `waiting` for your
  answer (the question is in Before), `running` for something to
  finish, such as a job. `open` is filed but has no plan yet.
- `since:` is the day the status last changed: change it with the
  status, as `:set-status` does. `created:` is the day it was filed.
- `next:` is the next step, one line; the Overview shows it. Quote it
  when it holds `: `, which YAML reads as a key.
- `session:` is the last Claude session on the item, for `claude
  --resume`; Claude's pane writes it and carries it on.
- Before holds what has to happen before the work can go on, one
  checkbox each. A decision for you is `- [ ] Decide: <question>`, with
  enough context to answer it without the Notes, and a recommendation;
  once you answer, it's ticked with the answer: `- [x] Decided
  2026-10-07: <answer>`. An item with an open decision is `waiting`.
  Another item it needs is a link to it, ticked once that's done.
- `after:` and `job:` say what a waiting, ready or running item waits
  on, and the job a reboot can kill, for a scan script, where the folder
  has one ([the Overview](docs/overview.md)). palace doesn't read them itself.

A conversation works on one item. It reads the item first, and before
it ends writes it back: progress and decisions into Notes, the next
step into `next:`, the status and `since:`, and what it waits on at the
end of the Notes; then it commits. Something new that comes up is filed
as a new item. A finished item gets `status: done` and a line saying
what came of it and its commits, and leaves `work/README.md`. Items are
notes, in git with their project.

### Marks

How the list marks work items, by status (a glyph of its own, in its
colour), wait and decision, and its
filters: [docs/marks.md](docs/marks.md). The `*` of Claude's sessions,
parking, `:pause`, the record, a crash's `!` and the `&` of a session
palace didn't start:
[docs/sessions.md](docs/sessions.md). The Overview in hill-ops's panel,
its named groups, and what the sync and scan scripts tell it:
[docs/overview.md](docs/overview.md); replica's wake reports and digest
there: [docs/replica.md](docs/replica.md). A go asked from outside the
screen, by a file palace reads or `palace go`: [docs/goes-asked.md](docs/goes-asked.md). The state
files a script outside palace reads, to change with their reader: [docs/state-files.md](docs/state-files.md). A repo stuck on sync an hour or
more, as a chip in palace's top line that a click merges and pushes:
[docs/stuck.md](docs/stuck.md).

## Zoom

Zooming in on some projects: [docs/zoom.md](docs/zoom.md).

## Help and the command line

`?`, `:`, the key tree, and the hints that name a key for a command or a click: [docs/help.md](docs/help.md).

## The links map

`m` turns the notes list into a map of how notes connect, through
`[[wikilinks]]` and ordinary Markdown links to other notes (a link to a
folder counts as a link to its README), starting from the home note (one
titled Root, Home, Index or Start here, the one nearest the top of the
folder first, or else the note with the most links) and opened one level further: Root → Projects → each project. →
opens a note's links, ← closes them or goes up; Ret and a click open or
close them too, and `e` edits the note. `g` redraws the map from the
selected note, with who links to it at the top; `h` goes back home; `m`
returns to the list, on the same note.

A note that links back to one already on the path shows as `↺`, so cycles
stay finite. A link to a note that doesn't exist yet shows as *no note yet*,
and `e` creates it. From the home note, notes nothing links to are
gathered at the end, ready to be linked in. The map can also start at the
selected note (settings: List → Map starts at).

## Settings

palace's settings are in [hill-ops](https://github.com/ropsten-ou/hill-ops/blob/main/README.md)'s strip, under palace.
`,` grows the strip into its panel, open on the group for the part you
were in: List (the list and the map), Calendar, Preview, Sync or Palace
(the theme, and when idle Claude sessions park), with Claude's tip and a line to ask Claude under them (see
`Alt-c` in [the notes screen](docs/notes-screen.md)). micro's Editor and Claude groups are there too, and hill-ops's
own: Layout (the widths of palace and the panes beside it, and the panel's
height) and Hill (the panel's tabs, its event log and Claude's tips). A
change applies right away: palace's at once, micro's at once while it runs
inside hill-ops, or else when it opens. In the preview's pane, `,` opens the
Preview group; for the Claude pane, the panel opens on Layout. In micro, Alt-, opens the same
settings, on Editor, or on Claude from the chat. palace describes its
settings for hill-ops in `src/hill/hill.toml`; each is in [the
reference](docs/reference.md#settings), with its choices and default.

Outside hill-ops, `,` runs `hill-ops settings` on its own, filling the terminal,
and palace applies what changed when it closes.

## Parts

palace is built from small packages, each usable on its own:

| Package | What it is |
|---|---|
| `mdvault` (on PyPI `hill-mdvault`) | Reads and changes an Obsidian-style vault: frontmatter, `[[links]]`, backlinks, activity |
| `keyline` | A one-line, clickable key hint strip for Textual apps |
| `settings-panel` | The game-style settings panel, with JSON and TOML stores |

mdvault is in `packages/`. keyline and settings-panel live in
[hill-ops](https://github.com/ropsten-ou/hill-ops/blob/main/README.md), which must be checked out next to this folder.

Notes stay plain Markdown, so Obsidian or any editor can open them too.

## Developing

```bash
uv run pytest     # palace and all packages
```

`PALACE_VAULT`, `PALACE_CONFIG_HOME` and `MICRO_CONFIG_HOME` point palace at
other folders; the tests use them so they never touch real notes or configs.
`PALACE_CLAUDE_AGENT` runs another command than `claude` in Claude's pane,
such as the tests' stand-in, `tests/fake_claude.py`; the tests never run
the real one.
hill-ops is a dependency: palace runs inside it, the tests read palace's
profile the way it does, and `tests/test_in_hill.py` runs palace inside hill-ops for real, in a
pseudo-terminal (it needs tmux).

### Restarting after a change

`:restart pending`, `:restart` and `:restart all`:
[docs/restarting.md](docs/restarting.md).

### The docs

This README, its parts in `docs/`, and the packages' own say what palace
does, and change in the same commit as the code. [docs/reference.md](docs/reference.md) lists every
key, command and setting; it's generated, by `uv run python -m
hill.reference > docs/reference.md`, from the profile and from what palace
gives hill-ops in hello (`hill.reference`), so it's regenerated in the
commit that changes them. `tests/test_reference.py` fails when it's out
of date or something in it is undocumented (a setting with no help, a
command that doesn't say what it does). `tests/test_docs.py` fails when a
bound key isn't in palace's help, a "Group → Setting" the README or a part of it names
doesn't exist, or a package's README misses part of its API: a name it
exports, or an option or method of one of its classes. Both check names
only. Why palace is built
this way is in [DESIGN.md](DESIGN.md).

The usability principles and the nightly audit that asks them of each
day's changes: [docs/audit.md](docs/audit.md).

palace records when its screen stopped answering for 300 ms or more, and
how long each re-read of the folder took, in a file of its own that
`audit/stalls.py` reads: [docs/stalls.md](docs/stalls.md).

Work in progress is in [work items](work/README.md), one file each.
