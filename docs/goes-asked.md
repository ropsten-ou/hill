# A go asked from outside the screen

A go can be asked of the palace running on a machine without its keys:
by a file in palace's state folder, which palace reads each second
(work/186). parker's `cards` writes one when Pierre taps Go on the phone
(parker work/010), and a desk session writes one, on Pierre's word, with
`palace go`. palace gives it as `:go ITEM` gives a go
([the Overview](overview.md#your-go)), and writes how it went in a file
beside it.

## The request

A request is a JSON file in `goes-asked/`, in palace's state folder
(`$PALACE_STATE_HOME`, else `~/.local/state/palace`):

```json
{"item": "hill/work/186-go-from-outside-palace.md", "by": "parker:phone", "at": "2026-12-04T14:27:00Z"}
```

- `item`: the work item's path, absolute or from palace's folder
  (`~/projects`).
- `by`: who asks, one line of at most 80 characters: `parker:<device>`,
  `session:<id>`. palace writes it
  into the go's commit (*186-x: go asked by parker:phone from server's
  palace (doing, its session starts)*) and into its row in
  `goes/<host>.jsonl`, which stays `kind: single`, a go like any other to
  `./scan` and replica. It is a label, not a check: the request is the go
  (Pierre, 2026-12-04). A session writes one only on Pierre's word, as
  `~/projects/CLAUDE.md` says, and `cards` only for a device parker's
  `people/` says is his.
- `at`: when it was asked, a UTC instant.

Its file name is its id. Write it under a hidden name and rename it in
(`.x.tmp` to `<id>.json`), so palace never reads half of it; an id that
starts with the instant, `20261204T142700.123456Z-a1b2c3`, puts requests
in order, and palace takes the oldest first. `palace go` does all that.

## What palace does with it

Once its list is up, with the scan's marks read, palace renames the file
to `<id>.taken`, so of two palaces on one machine only one takes it, and gives the go as `:go ITEM` would, on the
same checks, with one difference: it asks nothing, not even the question
`:go` asks while the Overview's cursor is on another item, since nobody
may be at the screen. A single item only, never `all`.

- On the runner's machine, a `ready` item gets `go:` today, and the
  runner takes it at its next pass.
- Elsewhere, and for a due item, it joins the go's queue, is claimed
  `doing` when its turn comes, and its session starts in Claude's pane,
  one at a time under Palace → Goes at once.

## The answer

palace writes `<id>.answer` beside it, rewritten as the go moves on:

```json
{"id": "20261204T142700.123456Z-a1b2c3", "state": "given", "at": "2026-12-04T14:27:03Z",
 "item": "hill/work/186-go-from-outside-palace.md", "how": "session", "key": "~/projects/hill/work/186-go-from-outside-palace.md",
 "session": "<the session's id>"}
```

`state` is `taken` while it waits in the queue, and still `taken`, with
`how: session` and `key` (the session's in palace), once its pane opens:
a pane can open and end with nothing in it (hill's known issue
go-pane-ended-before-start). Then one of:

- `given`, with `how`: `runner` (`go:` written), or `session` once the
  session's first hook since its start names it, live, with `session`,
  its id (an ended session's id stays in its state, and isn't taken). Remote Control's
  link to it is `bridgeSessionId` in `~/.claude/sessions/<pid>.json`, the
  file whose `sessionId` is that id. A go committed but not pushed is
  given, with `why` saying so.
- `refused`, with `why` in palace's words: the item isn't in palace's
  folder, doesn't wait on your go, or already has a go on its way; a live
  session holds it; it is a mirror's; no Claude pane; the list hides it
  (a filter, the zoom, List → Hide done items: as for `g g`); the other
  machine gave its go first; it is homed there and its go can't be
  pushed; Claude's pane went, or palace quit, before its turn. A file
  palace can't read as a request is refused too.
- `lapsed`, with `why`: not taken within 5 minutes of its `at`.
- `failed`, with `why`: the claim couldn't be written; or the item is
  claimed but its session didn't start, or didn't name itself within 60 s
  of its pane, or palace quit first (`:work` starts it).

palace says each in its notices too. Taken requests and their answers go
after a day.

A request not taken within 5 minutes of its `at` lapses: palace answers
`lapsed` and gives nothing, so a go asked while no palace ran never starts
a session hours later (Pierre, 2026-12-04, work/186). A caller that sees
no answer within its own wait says palace didn't answer. A palace restarted alone (its sessions run on)
takes up the answers still `taken` with a session's `key` and names
their sessions as their hooks write; quitting, or restarting it all, ends
the sessions, and their answers say failed.

## `palace go`

```
palace go ITEM [--by WHO] [--wait SECONDS]
```

writes a request and prints its answers as JSON lines until the last.
ITEM is a path, absolute, from here or from palace's folder; WHO
defaults to `cli`. It exits 0 when the go is given, 1 when it is refused,
lapsed or failed, and 2 when no last answer came within SECONDS (120):
palace isn't running (the request lapses 5 minutes after it was asked),
or the session is slow to start.
