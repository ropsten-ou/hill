# Signals: uses that lead nowhere

A part of [the usability principles](usability-principles.md) (work
item 156). The audit's findings mostly come from reviewing the screens.
Signals are the other way in: a use in hill-ops's event logs that ended
nowhere, counted on its own, so a finding can begin from use.

## What the tally counts

`audit/tally.py` counts each signal as kind `signal` in `tally.json`, in
the three units, under a screen so a screen's split cuts it as it cuts
the rest. `"signals": true` marks a tally that counts them; `--merge`
names a machine's tally without them in `differ`. Counts only, never a
note's title, a tip's text or an error's message.

| Signal | Key | Counted when | Screen |
|---|---|---|---|
| A question answered or cancelled | `question cancelled after <use>`, `question answered after <use>` | an `answer`, by the last use that acts before its `ask`: a key or click that isn't a move, a command, a setting changed (named as in `pair`), `tree` or `run`; `nothing` when there was none | the use's screen; The panel: Claude after `nothing` |
| A use undone at once | `reversed <part> <use>><undo>` | a `used` that undoes the session's last `used` (`OPPOSITE` in tally.py: the wheel's and the arrows' two ways, fold and unfold, zoom in and out), in the same part, within 5 seconds (`REVERSE_GAP`) | the part's |
| A tip's offer left | `tip offered`, `tip left` | a `tip` with a setting, a command or help to offer; it is left when the next tip, a question to Claude (`claude.ask`) or the session's end comes before a `claude.take` | The panel: Claude |
| An error by its kind | `<event> <kind>` | an `error`, `problem` or `crash`, by the table below | Problems and errors |

A tip left counts in the hour it was offered. A `crash` counts only
here: the screen's own count has `problem` and `error`.

### Errors by kind

An error's kind is read from the words its message starts with, `…`
standing for one or two words (a pane's or a command's name). A message
that starts otherwise is `other`, and never kept, since a message can
hold a path. A message seen often in `other` gets a row here, in the
same commit as `ERROR_WORDS` in `audit/tally.py`; a test checks the two
agree.

| Kind | Starts with |
|---|---|
| `claude-pane-didnt-start` | `Claude's pane didn't start` |
| `claude-agent-missing` | `Claude needs claude-agent-acp` |
| `claude-login` | `Claude needs a login` |
| `claude-refused` | `Claude's agent turned the request down` |
| `claude-stopped` | `Claude on … has stopped` |
| `preview-stopped` | `preview has stopped` |
| `select-missing` | `Claude asked to select a note` |
| `sync-failed` | `sync failed` |
| `sync-stopped` | `sync stopped` |
| `commit-failed` | `commit failed` |
| `not-an-item` | `:… is for work items` |

## What the report does with them

The report has a "Signals" section after "Accelerators": every signal
met in 3 sessions or more, ranked by its count in the grade's unit, with
its three units, and, among them, a command palace doesn't have
(`command palace None`). A signal's own count is small next to a
screen's hours, so it would never rank near the top of the findings, and
it isn't meant to: it ranks among the signals.

The top signal with no finding yet becomes a finding with
`"from": "use"`, graded as the others, impact times its own count (key
`signal <key>`). A finding with no `from` came from reviewing the
screens. The top open finding from use is proposed whatever its rank
among the rest, as [Findings across
nights](usability-principles.md#findings-across-nights) says.
