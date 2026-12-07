# palace's record of its own stalls

palace writes down when its screen stopped answering, and how long each
re-read of the folder took, so a slow list is read from a record rather
than from memory (work/181). The file is `stalls.jsonl` in palace's state
folder (`~/.local/state/palace`, or `$PALACE_STATE_HOME`), one JSON line
an event, on each machine. Nothing in palace reads it, and there is no
setting: it is always on.

## What it writes

- **`stall`**: the screen's loop took 300 ms or more to answer, about
  where a wheel notch or a click feels late. A thread of its own asks the
  loop every 200 ms; while an answer is late it notes what every thread is
  in, again every half second, and writes the line once the loop answers.
  `ms` is how long the loop took. `samples` holds what the screen's thread
  was in, and the other threads by name, innermost first, as
  `file:function:line`. `late_ms` is how late the watching thread's own
  wake-ups were meanwhile: near `ms`, palace as a whole wasn't running (it
  was paused, or something held the interpreter), and the stacks don't say
  why.
- **`reload`**: palace re-read the folder and redrew the list, whoever
  asked: a change made outside palace, git or the scan saying something
  new, a session of Claude's turning busy or idle, a theme. `why` is the
  function that asked, `ms` the whole and `phases` its parts (`stamp`,
  `notes`, `graph`, `tree`, `map`, `rest`), `notes` how many notes there
  are, and `changed`, `added` and `removed` how many differ from the read
  before. `idle` is how many ms before it your last key, click or wheel
  notch in palace was, so the record says which reloads ran under your
  hands.
- **`late`**: a key, a click or a wheel notch waited 100 ms or more
  before palace got to it. `ms` is how long, `kind` which of the three,
  never which key. It is the wait before palace gets to your input,
  whatever made it wait, a reload or not; the redraw that follows isn't
  in it.
- **`start`** and **`stop`**: palace started and left; `stop` says how
  many lines couldn't be written (`dropped`).

Every line has the wall time and palace's version. A line holds names
from palace's code only, never a note's title or a path. A line that
can't be written is counted, never an error on screen. Past 4 MB the file
becomes `stalls-old.jsonl`, in place of the one before, and a new one
starts.

## Reading it

    python3 audit/stalls.py

prints, for each version of palace: the reloads (how many, how long, how
many over 300 ms, who asked, the median of each part, how many notes
differed, how they bunch, and how many of those nothing of yours asked for
ran within 2 s of your last key, click or notch), then the inputs that
waited (how many, how long, how many beside a reload), then the stalls, grouped by what the screen's
thread was in: `app:reload` is the re-read itself, `idle, <thread> in
<function>` a stall while the screen's thread waited and another one
worked, `palace not running` one where the watch itself was late.
`--count reload --version <sha>` prints a number, for a check. A line it
can't read is skipped and counted.

## What it can't see

The preview is a program of its own, and hill-ops's strip, tmux and a
link to another machine are outside palace's loop. A stall you feel that
leaves no line here is one of those.
