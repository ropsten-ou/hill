# State files other projects read

Most of what palace keeps between runs is its own. A few files are read or
written by a script outside this repo, which goes on reading the old place
or shape when one moves: work/188 moved the ticks out of
`palace-session.json` and parker's `cards` read its zoom as on nothing for
two days, the phone's push silent with it (parker work/033; work/190).

So these files are a contract. Before moving one, renaming a key in it or
changing its shape, change its reader in the same go, and this list. The
same holds for the rule a writer outside copies: which projects tick
together (`one_project`, `tick_groups`).

| File | Where | What an outside script uses | Who | Held by |
|---|---|---|---|---|
| `ticks.json` | palace's state folder (`$PALACE_STATE_HOME`, else `$XDG_STATE_HOME/palace`, else `~/.local/state/palace`) | reads the whole file: a list of groups, each a list of project names ([zoom](zoom.md)); writes it whole, renamed in, with its own copies of `one_project` and `tick_groups` (parker work/035) | parker `cards`, `ticks()`: the phone's filter *Ticked in palace*, its sheet, and the push through `zoom()`; `set_tick()`: the phone's Tick and Untick | `tests/test_outside_readers.py` |
| `palace-session.json` | each hill-ops instance's folder (`~/.local/state/hill/instances/<id>/`); the newest one is read | reads `zoom_on` | parker `cards`, `palace_session()`, `zoom()` | `tests/test_outside_readers.py` |
| `goes-asked/<id>.json` | palace's state folder | writes a request, reads palace's answer ([goes-asked](goes-asked.md)) | parker `cards`, `go()`; a desk session through `palace go` | `tests/test_asked.py` here, `tests/test_cards_go.py` in parker |

`tests/test_outside_readers.py` has palace's own writers write a state
folder and runs parker's reader on it, where `~/projects/parker/cards` is
beside this repo (it is skipped in a clone alone): a move that the reader
doesn't follow fails in hill's run, and its message names what to change.
A new reader outside hill gets a row here and a case there.
