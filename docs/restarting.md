# Restarting after a change

palace's panes are programs of their own: palace's list and the preview.
Each watches its own code, the files of the modules it has loaded that
you may change (palace's, mdvault and hill-ops's packages, not installed
ones), and once one changes, its top line says *:restart pending*, which
names the command that restarts it, on a chip, and a click on those words runs it.
`:restart` restarts just those panes, each once it's idle, and the others
keep running: palace's once micro or the shell closes, which its top line
then says. palace keeps its place, as after any restart. Inside hill-ops,
palace runs under `palace-loop`, which starts it again, so hill-ops, its strip
and the side panes stay, and they join palace again as it comes back; a
side pane restarts itself in its own pane. In the preview's pane, `Ctrl-r`
restarts just that pane. `:restart all` restarts hill-ops and everything in
it, which a change to hill-ops's own code needs, in the same instance; Claude's
sessions end with it, and come back parked, with their `=` (`!` for one cut
off mid-turn), so that selecting the item carries each on. palace commits and pushes only when you quit, not when it restarts.

Claude's pane is Claude Code's own, and restarts as Claude Code does: quit
it (`/exit`) and press a key, which offers the session again, or use its
own `/mcp` and `/plugin`, which reload in place.

New work in a pane with a restart pending, which would hold the restart
back, asks first: opening micro or the shell from palace (Ret restarts
first, Esc goes on).

palace also restarts by itself once you've been away (hill-ops work/053),
so a fix reaches it without your hands: with a restart pending from its
live checkout (below), no session at work, nothing open over the side
panes, and no key or click in the window, from any terminal attached, for
Palace → Restart when idle after (10 minutes; `never` turns it off), its
top line says *restarting onto new code in 60 s: any key keeps it*, and
its tab, while one pane shows at a time, has a ↻. Then it restarts as
`:restart` does. A key or click in those 60 seconds keeps it, until the
next commit. It tries, or is kept, once per pair of hill's and hill-ops's
commits, a pair it remembers across restarts, so a restart that comes
back on the same commits doesn't try again. From hill's tree
(`PALACE_LIVE=tree`) it never restarts by itself, since there a save
would. hill-ops's event log has each, as a use `by idle`: `restart`, or
`restart_kept`. A change to hill-ops's own code restarts it all, as
`:restart all`, the same way, but only while no Claude session runs in
palace (all parked, or none), since an idle session may have a
background task that would die with it; while one runs, palace restarts
onto its own new code alone and hill-ops waits. It tries that once per
pair too, apart from palace's own restart.

## palace runs committed code

The `hill`, `palace` and `palace-loop` commands don't run hill's working
tree: they run a live checkout of the last commits of hill and hill-ops,
which `bin/live` makes under `~/.local/share/hill/live/`, one folder per
pair of commits, with its own `.venv` (work/143). A session's half-done,
uncommitted edit in hill's tree never reaches the running palace, its
preview or the hooks of Claude's sessions; a commit does. So *:restart
pending* comes once a commit lands in hill or hill-ops, not on a save,
and only for a commit that changes something outside the two repos'
`work/` and `tests/` folders, which no pane runs: a work item claimed or
written back raises nothing (work/148). Each `:restart` takes the newest
checkout, made in a few seconds the first time. A palace that fails within 10 seconds of starting on a new
checkout is said in hill-ops's event log (*palace on … failed to start*),
and palace-loop runs the last checkout that ran in its place, which
`current` names there. `:restart all` starts hill-ops on the newest
checkout under the same rule: one that fails within 10 seconds gives way
to the hill-ops that ran before it, and palace-loop, inside it, says so
in hill-ops's event log (*hill-ops on … failed to start*). Not on the
first start, which may end at once by your hand (a `--resume` list left
with no pick). `current` stays palace's: only palace running proves a
checkout, so a hill-ops that fails never moves palace's fallback, nor
the other way round. palace hears which checkout
hill-ops runs from, so it tells a change to hill-ops's own code apart
from its own (hill-ops work/053). Claude's hooks run through `current` too, so they
outlive the checkout that started their session. The newest three
checkouts stay, with `current`'s and any a pane still runs from.

A restart leaves Claude's sessions running, each on the checkout it
started from: hill-ops starts a pane again when its command line
changes, so a pane's command names no checkout. It is hill's own
`bin/shim palace …`, which runs the newest checkout when the pane
starts. A session started before a restart keeps its pane, its turn and
its code until it ends (work/148).

`PALACE_LIVE=tree` runs the working tree, as before: to watch an
uncommitted change live. The tests run the tree too.
