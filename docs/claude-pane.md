# Claude's pane

**Claude** (inside hill-ops, on the right): Claude Code itself, the
`claude` command, on the note. Each work item has a session of its own,
and each project one for its other notes; the pane shows the note's,
once the note has stayed selected a moment, and the others keep running
out of sight, so you can work on several items at once. A note that
leaves the list on its own (an item done or dropped under List → Hide
done items, say) moves the cursor, but not Claude's pane: the session
you may be typing in stays until you select another note (work/125). It first says
which session it carries on: the one the item's `session:` names, if
Claude Code has it (a run on another machine, say), else the project's
last; or that it starts a new one. Type a question and Ret, or Ret
alone, and it becomes `claude` on that session, in the note's project,
as in micro, with your Claude Code settings and the project's
`CLAUDE.md`: all of Claude Code, its slash commands, plan mode,
permission modes and status line included, with its own keys. A
session's id is written to the item's `session:`, for `claude --resume`,
at its first question (after `/clear` too), not when it starts: a
session started and left without a question leaves the item naming the
last session that asked something (work/168). Each session is named
after its project and item (`claude --name garden/056`), or, for the
project's session, which is its desk, `garden/desk` (work/141; a session
resumed keeps the name it started with), so another session's
`ListAgents` shows which session holds which item and `SendMessage`
reaches the right one.

A session is resumed while its prompt cache is warm: an hour after its
last reply (5 minutes when the account is in overage). Once it's cold,
resuming re-sends the whole conversation uncached, so the pane starts a
new session instead, and says so: *Session 38f55602 went cold at 14:02
today, with 280k tokens: it starts a new session on the item's file*. A
work item's new session is first asked to carry the item on from its
file, with its `next:` (and what you typed after it); a project's
session, its desk, starts on what you typed alone, since the
SessionStart hook hands it the project's work items (work/147). `r` and
Ret resumes the old one all the same. A cold session under 60k tokens
still resumes: re-sending it costs about what a new start does.

`n` and Ret, at an offer that would resume, starts a new session
instead, as a cold one would: for a session that is warm but whose
context has gone stale, and the offer's dim line says so. `r` and `n`
alone are never questions for Claude: at an offer that already goes
their way, each is the same as Ret. Until you press Ret,
nothing runs but palace's small program, so moving around the list
starts no Claude; one you leave without pressing Ret is closed, and
`Ctrl-d` closes it too. Once you press Ret, it's kept, also in the
second or two before Claude's hooks say it has started.

On an item waiting on your go (*go* or *due⏳* in the list, read at
Ret), "go" typed at the offer is a go, as `:go`'s ([Your
go](overview.md#your-go)): *It waits for your go: claiming it (a fetch
first; Ctrl-C waits)…*, the item turns `doing` and is pushed, then Claude
starts. While it claims, the pane is kept, as once Claude starts, if you
select another note, and Ctrl-C waits, so a claim is never left half
made: a Ctrl-C meanwhile says *Still claiming: it can't be left half
made*, and the claim's git, started outside the terminal's Ctrl-C, goes
on (work/172). The check of origin before an unclaimed start waits the
same way.
Where the other machine gave its go first, it says *Not started: the
other machine gave its go first; left alone* and offers the session
again; so it does when the claim can't be made. Any other question, or
Ret alone, starts the session unclaimed, after a fetch: where the other
machine gave its go, it says so and waits for Ret (`Ctrl-d` offers the
session again). Only "go" alone counts, in any case: *let's go* or *go
on* is a question. An item `:go` or `:work` has claimed already reads
`doing`, so the "go" they type claims nothing twice (work/123).
On an `open` item, with no `go:` and no `loop:`, "go" claims it the same
way (*It is open: claiming it…*), since a go is often given in words
before an item is made ready (one was built on both machines that
way); a question on it starts at once, with no fetch, as planning
an open item is its session's work (work/134).

`:work`, a go's start and a click on *due⏳* or *go* take the focus to
the session's pane once its program says which pane it runs in. Past 5
seconds with no word, palace says why and what to do (work/175): *Claude's
pane didn't start: hill-ops's strip reconnected meanwhile; select the item
again*, as the pane may never have been asked for; *its program never
ran; select the item again, or :restart all if it keeps happening*, as
the program writes its entry first; or *its program has no tmux pane;
:restart all*.

A go typed into a session already running is a go too, by hand or by
the mod's next-step button, which sends "go": palace's
`UserPromptSubmit` hook claims the item the same way before Claude
answers, so the reply waits for the fetch and push (the hook has up to
180 s), and says how it went in one line above the reply: *Claimed:
doing, pushed.*, or, where the claim is committed but couldn't be pushed
(offline, say), *Claimed here, not pushed (<why>): ./sync --pull pushes
it.*, since until then the other machine reads the item as still waiting
(work/145). The offer's go says the same once it has claimed. Where the
other machine gave its go first, or the claim can't
be made, the hook blocks the prompt: Claude never sees the go, and the
session shows why (*Not started: the other machine gave its go first;
left alone*). Only "go" alone on an item waiting on your go, or an open
one, is claimed; any other prompt costs no fetch (work/135).

While micro is open, micro-claude's chat takes the pane's place.

Once Claude ends, by `/exit`, a crash, or killed, its last screen stays,
with a line under it that says how it ended and the item's `next:`,
unless the item is done: *Claude ended: killed (SIGKILL) next: write
the docs*. A key clears it and the pane offers the session again;
selecting another note closes it, and selecting this one again offers
the session. So an answer cut off mid-way, and why, stay in sight. After
`/exit`, Claude has left its own screen, so what stays is palace's.
When you end a session yourself (`/exit`, Ctrl-d), palace selects the
item the Overview puts first, if there's one ([sessions](sessions.md)), so
the pane moves on to that item and this screen goes with it.

Claude Code's hooks tell palace how each session stands: answering,
asking you something, or idle, and since when (the list's `*` and
white `*`, and their timer, see [Work items](../README.md#work-items)). palace gives them to Claude with `claude
--settings`, over your own settings, and they only act in the sessions
palace started. palace keeps what they say, a file for each session
with its tmux pane, in hill's folder for the session (`$HILL_RUN`),
which ends with hill-ops and its panes: so two palaces, each in its own
hill-ops, never take each other's sessions, nor a note's path written to
`$PALACE_SELECT`. Each project's last session outlives hill-ops, and every
palace shares it, in `~/.local/state/palace/claude/sessions.json`
(`$PALACE_STATE_HOME`, else `$XDG_STATE_HOME/palace`); Claude Code keeps
the conversations themselves. The same settings run Claude in its
fullscreen mode, whatever your own say: in it Claude watches the mouse,
so the mouse resting over its pane gives it the focus, as over palace's
own panes; and in Claude Code's auto theme, which is dark or light as
its pane's background is, so that it changes with palace's theme: hill-ops
gives Claude's pane palace's background, and Claude follows it about
2 seconds later.
Once an item is done or dropped, and pushed, its idle session is wrapped: its
`claude` stops, and the pane offers no session on it, since palace
would wrap it at once; it says to reopen the item (status: doing) to
carry it on, or to file a new one, and `Ctrl-d` closes it. A session
whose item hands off, or left idle long enough, parks the same way,
and selecting it carries it on (see [Work items](../README.md#work-items)).
None of these ends a session that still hosts work, which would die
with it: a `run_in_background` shell, an async Agent or a Workflow
that Claude Code's Stop hook lists as live, or a recurring cron. It
parks after a later Stop says that work is over. A Stop that lists no
tasks at all, from an older Claude Code, parks as before; a task that
ends without waking a turn keeps its session until its next turn or
`/exit`. `:pause` waits on such a session like one still answering, so
its question ("N still at work") lets you stop it: Ret has it write its
item back, and parks it. A turn that a task's end starts
(`<task-notification>`) isn't taken for a question of yours. Nor
does the pane offer a session on the notes of a mirror, a project this
machine keeps only to read while it's worked on another (`sync` lists
them in its state file, see [Marks](marks.md)): one would leave `session:`
lines in its items, which sync then drops; the pane says where the
project is worked on (*ssh* and the machine's name). Nor while
`~/projects/runner` runs the item on this machine (its `job:` names
the runner's unit, active, or its pid file, whose pid lives): the item
names the run's session, and a second `claude` on it would write the
run's transcript too. The pane says the runner is on it, with the
run's session; Ret looks again, and once the run has ended it offers
the session as usual. It looks again at the offer's Ret too, in case
the run started while the offer waited. The
sessions keep running while palace restarts, since hill-ops runs them, and
the pane shows the same one after; they end with hill-ops.

Each session palace starts loads hill's mod (`claude --plugin-dir`,
`src/hill/mod`): above the prompt it shows the item on one line, its
status after its glyph, both in its mark's colour (the list's glyphs,
[marks](marks.md), and `●` for doing, which has none there; hill
work/162), a button while Claude is idle (a click
shows the seven statuses as chips under it, each in its mark's colour,
and a click on one sets it, as Space `t` does; a click on the status
again puts them away), its open decisions (❓), a button in a session
palace started, Claude working or not: a click selects the item in
palace's list, so the preview shows them under its Goal, and Claude's
pane stays on the session (hill work/166); and its `next:`
step on the line under it, a button while Claude is idle, its words on
a chip in Claude Code's `subtle` grey, as palace's buttons are: a click on
it says *go*, as `:work` does; under it, while Claude is idle, a line
of buttons: with something to commit in the item's repo (`git status`,
read each 20 s and after each turn), *to commit:* and a *commit and
push* button, which says that, and a *wrap* button, which runs `/wrap`
as if you typed it; with nothing to commit but commits to push, *to
push:* and *wrap*; then, always, a *what's next* button, which says
that (hill work/184); and last a *clear* button, which runs
`/clear` as if you typed it; after a wrap these two are the row, and
that's when a `/clear` most often comes (the audit counts a press `by button`, hill work/167). A
press on the next step, on *commit and push* or on *what's next* passes Claude Code its
`consent`, the button's words, so the turn reads as yours, as it is
(hill work/178); or
that a desk session is on no work item, with a *what's next* button
on the line under it while Claude is idle, the desk band's only one
(hill work/184); it refuses `git add -A`, `.`
or `-u` and `git commit -a`, saying to stage by path, since they sweep
up changes that aren't the session's, such as a `session:` line; and
it adds `/select`. A broken mod loses only these, and its guard lets
Bash through; the rest of the pane doesn't need it. While Claude
Code's hooks worker restarts, a Bash call can be refused, since Claude
Code refuses what a hook can block but can't be asked about.

Claude can select a note in the list, such as the work item it moves
on to: with the mod's select tool, or `/select work/014-x.md` typed at
its prompt (relative to the note's project, or absolute), and the
preview follows. Both write the note's path to the file
`$PALACE_SELECT` names in Claude's environment, which works without
the mod too (`echo work/014-x.md > "$PALACE_SELECT"`). Claude's pane stays on the session that asked, so
nothing it does goes out of sight: the item's own session comes up when
you select the item yourself, after another note, or with `:work`. One
the list hides, by a filter or List → Hide done items, or one palace
doesn't have, isn't selected: palace says so.

A click in the band can ask palace to do something, as a status chip
does: the mod writes one palace command line to the session's command file, beside
`$PALACE_SELECT` with `.command` in place of `.select`, and palace reads
it each second as it reads `$PALACE_SELECT`. It runs only two, each on
the session's own item: `set-status STATUS`, as `:set-status` does,
`since:` and the row that counts it as your input included (hill
work/159); and `select`, which selects the item, the preview following
and Claude's pane staying where it is, as for a note in `$PALACE_SELECT`
(hill work/166). An item the line names, or words after `select`, are
ignored, and anything else, or either for a desk session, runs nothing
and says so. One that runs is logged as a click in Claude's pane
(`used`, `set_status` or `select`), which the audit counts under that
screen. The file's path isn't
in Claude's environment, so Claude doesn't write one by mistake.
