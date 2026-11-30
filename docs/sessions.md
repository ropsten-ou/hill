# Claude's sessions in the list

`*` before the dot says Claude runs on the item in Claude's pane, as its
hooks say, in bold, as the `=` and `!` that take its place: dim while idle, bright while Claude answers, orange while it
asks you something there. When its line is out of sight, hidden by a
search, `w`, `:status` or a closed folder, the `*` goes on the deepest
folder line in sight above it, in the space after the folder's arrow
(`▼*work/`), so a session never drops out of sight while its project
shows. Of several on one folder line, it shows the one that most needs
you: one that asks, then one at work, then the longest idle, with that
one's timer. Once an item shows violet
(done and pushed), or is dropped and pushed, and its session is idle,
palace wraps it, since the conversation on it is over: its `claude`
stops, and Claude's pane offers no session on it until you reopen it
(status: doing). One still to commit or push keeps its session.
When a session ends while the list's selection is on its item, because
you ended it (`/exit`, Ctrl-d, not `/clear`) or palace wrapped it,
palace selects the first work item in the Overview that wants you,
going down it in this order: a session waiting on you, the longest wait
first; an item that asks you something, whose job died, whose wait is
over, or that waits for your answer or your go; a session parked or cut
off; then an item doing, then open. It passes over what waits on
something else: a session at work, a job, a day, an item or an event.
So what's next is already selected, its preview showing and its session
a key away; with nothing that wants you, the selection stays. A session that ends while you're on another
note leaves the selection where it is.
In the same column, a dim `=` marks an item whose session `:pause`
or `:restart all` parked, or that you ended yourself (`/exit`, Ctrl-d) while the item
still has a `next:` to do, not done or dropped, and a dim `!` one whose
session a crash cut off, until a session runs on it again, or the item
is done or dropped and pushed (violet): its pane offers no session then,
so none would. The `=` of a
session you ended is there to bring you back to it; `/clear` starts
again at once and leaves none, and neither does a session on a project,
which has no `next:`.

A bold `&` in the same column says the item's `session:` is live on
this machine in a Claude palace didn't start: a desk session, one a
terminal runs, a runner run, another palace's (desk
work/206). It is read from Claude Code's sessions folder
(`~/.claude/sessions/<pid>.json`, a live pid), with how palace's own
sessions stand, each second: dim while that session is idle, bright
while it's busy. As in the shell, `&` is a job running apart from you;
it isn't `*`, which says the session is in Claude's pane, a key away,
where this one isn't. Palace's own `*` keeps its place; `&` takes the
place of a stale `=` or `!`, and goes on the folder line above when the
item's line is out of sight, as `*` does, under a `*` there. Such an
item gets no go and no second session: `:go`, `w`, a go from the
Overview, a "go" typed at the offer or into a session say *Session
d786e806 (its name) holds it, live on this machine (at work, in
~/projects/quantum-circuits, pid 4242): no go given*, before anything is
claimed, and `:go all` skips those items and says how many. Its Claude's
pane offers no session either, since resuming would put a second
`claude` on the same transcript: it says who holds it, and each Ret
looks again and says all of it again (*… still holds it …*), until the
session ends. Only this machine's sessions are seen; the other
machine's scan isn't read for them.

A session parks once its item hands off to something other than the
conversation: its `claude` stops, its `session:` stays, and selecting the
item again carries it on. That's when it's idle and the item's file is
committed (written back), and the item has turned `ready` or `running`
while the session ran: its next step is your `go:` or a job's end, not
the session's. On an item that waits on you (`waiting`), or one that
was already `ready` or `running` when you came to talk, the session
parks once idle for Palace → Park idle sessions after, 50 minutes by
default: the prompt cache's hour, less a margin, since an idle session
costs nothing until its cache has gone. A session on a project parks
after the same time. One parked while Claude's pane shows it is offered
there again, to carry it on.

A session on a `doing` item left idle 20 minutes after your last
question is asked to write the item back: palace types *[palace: idle]
Write this item back …* into it, and Claude puts where the work is into
the item's Notes and `next:` and commits it. That's once per question,
and not when the item was committed since your question, nor while the
session's pane has the focus, since you're there. The session's prompt
cache lasts an hour, so the write-back is a cheap turn on a warm cache,
and the next start, fresh from the item or by a runner, loses nothing;
it also renews the cache for another hour. The hook knows the turn by
its first words, so it isn't taken for a question of yours. Sessions on
a project have no item to write back, and are left alone.

`:pause` is for leaving the desk. It waits for each session to be idle,
and never stops one on its own: one on a `doing` item that hasn't
written it back since your last question is asked to, *[palace: pause]
The desk is pausing …*, whether its pane has the focus or not. Once
idle, or once that turn ends, committed or not, each session parks; one
on a project has no item to write back, and parks once idle.
When none is left, palace runs the folder's sync script with `--pull`,
which pushes the commits that touch only work items, then quits, which
quits hill-ops. palace's top line says how many it waits on, and how
many of those ask you something: answer them before you go. Once
Palace → Pause asks after has gone by (30 minutes by default) with
sessions still at work, it asks: Ret stops them, Esc waits as long
again. A stopped session gets Escape, then *[palace: pause] … your last
turn was stopped …*, to note what was left half done and write the item
back; one asking you something is parked as it is. A session idle but
hosting background work (a shell, an Agent, a Workflow or a recurring
cron, as its last Stop said; see [Claude's pane](claude-pane.md)) counts
as still at work, since parking it kills that work: Ret lets it go on
as idle, to write its item back if it needs to, then park. `:pause` again
stops pausing; the sessions parked stay parked.

`:pause this` (Space p) does the same for the selected note's session
alone, an item's or, for another note, its project's: the write-back,
the question after Palace → Pause asks after, then it parks, with its
`=`. palace stays up, and doesn't sync: the other sessions carry on.
`:pause this` on another session adds it; on one pausing, it stops
pausing it. A bare `:pause` meanwhile widens to all, and quits as ever.

palace keeps a record of each hill-ops instance's sessions in its state
folder (`claude/record/`, one file for each instance): those running,
rewritten as they change, and those `:pause` parked or you ended on an
item with a `next:` to do (`exited`, kept as a parked one). A quit clears the
running ones, since they end with hill-ops; a restart of palace alone
keeps them. `:restart all` ends them too, but parks them at once, with
no write-back (`restarted`): an idle one with a `=`, and one answering or
asking you something as it ran stays in the record as running, so that
the next start finds it cut off mid-turn, with its `!`. The next start in the same instance shows the parked ones
with a dim `=` where the `*` goes, in the list and first in the Overview,
the first parked first (a session on a project, in the Overview
only), but for those on an item `doing`, which join the Overview's
"your go" group, where `:go all` resumes them ([Overview](overview.md#your-go),
work/121); their help says when, and whether the item was left
uncommitted (until it's committed after the park, which the git poll
notices), or the session was parked while it asked you something
(`r` at its prompt resumes it, question and all). Selecting one carries
it on, as any session parked: by then its cache is cold, so a work
item's starts a new session from the item's file and its `next:`, and
a project's a new session of its own, when its context is big
(work/147). Its
line goes once a session runs there again, or its item is done or
dropped and pushed.

The record also tells a crash from a quit or a pause. When palace
starts and the record says sessions were running that have no pane any
more, something ended hill-ops without palace quitting: a crash, a
reboot, hill-ops killed, or its terminal closed. palace marks those
sessions with a dim `!`, as it marks the parked ones, and lists them first
in the Overview, before the parked ones; their help says whether each
was answering, asking you something or idle, and since when. A quit or
a pause takes the running ones out of the record first, so neither is
ever taken for a crash, and `:restart all` parks the idle ones; palace restarted alone finds its sessions
running still. palace offers these sessions and never restarts one on
its own: a crash that comes back would loop, and each start costs a
cold cache. Selecting one carries it on as any parked session, and
`:resume all` brings back those on work items once you say yes, one at
a time, as `:go all` starts its sessions, so a loop stops at the first
([Overview](overview.md#your-go), work/121). One cut
off while answering or asking you something may have left its turn half
done, so its pane says so, and its first question, before what you
type, is *[palace: cut off] The last turn here was cut off …: check git
status, and the work item if there is one, for what it left half done,
then carry on.* That's a turn of work, so the hook takes it as a
question of yours. One cut off while idle simply carries on. The pane's
program reads this from the record as it starts, so its command line
stays the same, since hill-ops starts a program again when that
changes. A `kill -9` of hill-ops alone leaves its tmux server, and the
sessions in it, running out of reach: palace takes them for cut off
too. So it looks, with `ps`, for the old program on each cut-off
session (`python -m hill _claude` on its note), as it finds them and
each minute after, and its `!` line's help says when one still runs. Nor
does a session's pane start `claude` while an old program runs on its
note, whatever its mark, since a second `claude` would write into the
same session: it says so and waits, Ret looks again, and `stop` and
Ret stops the old program, its tmux pane's process group and its
`claude` with it, then offers the session. A cut-off session
stays in the record, through quits, until a session runs there again,
or its item is done or dropped and pushed and no old program runs on it.

A white `*` says the same of a session on a project rather than a work
item, such as one on a project's README: it goes before the title of the note you
started it on (the one selected as `claude` starts), such as
`work/README.md`, and stays there while the session lasts, after
restarts too, as you move to the project's other notes. That session
is the project's desk (work/141). A session
palace didn't see start, or whose note has gone, has it on the
project's desk, `work/README.md`, else its README, or on its folder's
line when it has neither, in the
space after the folder's arrow (`▶*projects/`). Like a work item's,
when its line is out of sight it goes on the deepest folder line in
sight above it. It's dim
while idle, bright while Claude answers, orange while it
asks you something. White isn't a status's colour, so it can't be read
as one, and folders don't count it; in a light theme it's the text's
colour, since white wouldn't show.

While a session is idle or asks you something, a timer at the right
of the line with its mark (`*` or the white `*`), first of the marks there,
says for how long, in
the shortest form (*45s*, *12m*, *3h*, *2d*), in the mark's style, and
counts on; there's none while Claude answers. The hooks write when the
state began, so a session from before this has no timer until its
state next changes. In a narrow list, the timer is the first mark to
go before it would cut the title.

The timer also says whether the session is still cheap to answer. Its
prompt cache lives an hour after its last reply (5 minutes in overage,
as the reply's usage in its transcript says, else an hour after its
state began): the timer is as above while the cache is warm, orange in
its last quarter hour (*answer soon*: a reply then is still cheap), and
dim after a ❄ once it has gone cold (*❄ 2h*), since answering then sends
the whole conversation again, uncached.
The colours are a little darker in a light theme, so yellow stays
readable, and a mark keeps its colour on the line under the cursor. The help (`?`) has the table too, and the links map marks work
items as the list does.
