# Help and the command line

Inside hill-ops, `?` opens palace's help in hill-ops's strip, on the part you were
in: what each key does, part by part, then palace's commands. `:` opens
hill-ops's panel on its line with `:` typed, as palace's command line; it lists
palace's commands as you type, Tab completes one (and a settings group
after `settings`), and Ret runs it. The same line, without the `:`, asks
the Claude in hill-ops's strip, which may answer with one of palace's
commands, which Ret runs. [The reference](reference.md#commands)
lists them, each with its arguments, its choices and its keys in the key
tree.

Five commands steer the work items, so that Claude in the strip can offer
them. An ITEM is a note's path in the folder (`palace/work/020-x.md`, `.md`
optional) or a work item as the Overview shows it, PROJECT NNN
(`palace 020`); without one, they act on the selected note, which must be
a work item. An ITEM written since palace last read the folder, such as
one hill-ops's strip has just filed, is found all the same: palace reads
the folder again, with that item selected. `:set-status` writes `status:`, and `since:` today when the
status changed, in the item's frontmatter, and leaves the rest of the file
as it was; the project's `work/README.md` list is still Claude's to keep. Where the folder
has `scan` (`~/projects`), each status set adds a row to its
`goes/<host>.jsonl`, `{at, kind: "status", item, status}`, so replica
credits the input to you by its item (work/129).
`:work` selects the item, shows its session in Claude's pane, types "go"
there, which starts Claude on it if it wasn't running, and moves the
focus there; when Claude is already answering there or asks you
something, it only shows the session. `:go` gives an item its go, on the runner's machine `go:` today for the
runner, else as `:work` does once the item is `doing`; `:go all`, all of this machine's (see
[Your go](overview.md#your-go)). `:sync` and `:scan`, where the folder has
those scripts, run them from its top, off the screen, and show what they said once done
(its first 12 lines); the marks and the Overview follow. One runs at a
time: asked again while it runs, palace says it's already running. Each
gets 300 seconds. Quitting or restarting palace while one runs stops it,
with what it started (SIGTERM, then SIGKILL 1.5 seconds later), so palace
ends at once rather than waiting for it; hill-ops's event log says
"sync stopped: palace quit, before it finished: some repos may not be
pulled or pushed" (or "restarted"), since `./sync --pull` goes repo by
repo. `:restart all` ends hill-ops's strip with palace, so the palace that
starts says it once more, where you see it (work/174). The scan palace runs on its
own when a work item changes stops the same way, silently.

Space opens the key tree in hill-ops's strip (see "The key tree" in
[hill-ops's README](https://github.com/ropsten-ou/hill-ops/blob/main/README.md)): the commands that have no key of
their own, each reached by a few letters, from a menu that shows the
letter for each entry, so reading it is pressing the keys you'll later
press without it. A letter goes down a group or runs its command,
Backspace goes up, Esc closes, a click on an entry is its letter, and the
command line's list and `?`'s Commands tab show each command's keys. The
status letters are the same under `t` and `f`: `o` open, `g` ready (go),
`d` doing, `w` waiting, `u` running, `f` done (finished), `h` dropped
(hole). Space works in the list and the map, where it no longer opens a
folder (Ret does), and its hint on the strip opens the tree too. The
reference gives each command's letters.

A command typed at `:`, or a click, where a key of palace's does the
same, gets a line at the bottom of palace that names the key, such as
"Also z: zoom on the ticked projects", which fades by itself. It shows
the 1st, 3rd and 10th time you take that action the long way, and never
again once you have taken its key twice. Palace → Hints, on by default,
turns them off. A command with an argument names none, since the key doesn't
take one, nor one with no key, such as `:work`, nor a bare `:search`,
which shows all notes again as Esc does. Which key does what a
command or a click does comes from [the actions table](actions.md),
where both stand in the same row; the counts, by that row's action, are
palace's to keep between runs, in `hints.json` in its state folder
(work/146).


The prompts for a new note's title and for a rename are asked on the
strip's line too (Ret answers, Esc cancels); outside hill-ops they're asked at
the bottom of palace, and `?` and `:` say they need hill-ops. Search stays at
the top of the list, where it filters as you type.

`Alt-c` opens the same panel in hill-ops's strip as `,`, on the part you were
in, but on the line to ask Claude under the settings (see "The panel" and
"Claude in the strip" in [hill-ops's README](https://github.com/ropsten-ou/hill-ops/blob/main/README.md)): ask how to do
something in palace, or for something done. Claude answers from palace's
keys, commands, help, settings and its README, from the Overview's lines
(the work items that want something, and those in progress, which it can
name in a command), and
from what you've done through the strip, never your notes themselves. Its answer shows above the tip line, which always has a
tip from Claude; a click on the tip, or `Alt-c` in the panel, gets
another. Ask it what's next, and it weighs the Overview's lines, names
an item, two at most, with why, and offers `:select` on it; zoomed, it
picks among the zoomed projects only, which the Overview tells it. The preview
shows the item, and `w` starts its session, where the work happens.
Starting from there keeps a session to one work item. An answer or a tip may offer a setting to change, a command to run (such
as `:work palace 020`) or a part of the help to open, which Ret takes. The panel stays open while you work in
palace, until Esc, and `,` or `Alt-c` takes you back to it. With Hill →
Claude's tips at `always`, Claude also offers a tip on its own once a session,
on the strip's line; at the default, `only when asked`, a tip comes only on
`Alt-c`, which shows it in the panel. In micro, `Alt-c` is still micro-claude's Claude,
about the file.
