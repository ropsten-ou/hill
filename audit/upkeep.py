#!/usr/bin/env python3
"""How many actions a day go to keeping palace's list usable rather than to
the work (work/113). `python3 audit/upkeep.py [--cut INSTANT]`.

Reads hill-ops's event logs and writes nothing. A column is one of:

  pick    a select in the list or the map: a note, the work itself
  fold    a folder opened or closed, by its arrow, a click on its name or Enter
  tick    a project's box ticked or unticked
  zoom    the zoom turned on or off
  back    a pick that lands on the session palace moved off on its own
  scroll  a turn of the wheel over the list, as one gesture however long
  moved   palace moved Claude's pane with no use of yours just before: its
          action, not yours, so never upkeep
  find    a pick that came right after the wheel or folds in the list, with
          no other use between and no gap over FIND seconds: finding the
          note (most often a work item, 2026-11-19) rather than knowing where
          it was (audit/picks.py's rule, which the nightly's ledger of picks
          shares); its scrolls and folds are already in their columns

`upkeep` adds the columns in UPKEEP; `per100` is that per hundred picks, since
the raw counts follow how much of a day went on palace. `scroll` is left out of
it: it is finding your place or ordinary reading, and the log can't say which.

Until palace told a select on a folder apart (work/113), a click on a folder's
name or Enter on it reached the log as a `select_cursor`: on those days `fold`
is a floor and `pick` too high.

It reads each line's own fields, so a name in a tip, a command or a line that
isn't JSON counts for nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from picks import FIND, LIST, SCROLLS, picks
from tally import _instant, _logs

COLUMNS = ("pick", "fold", "tick", "zoom", "back", "scroll", "moved", "find")
UPKEEP = ("fold", "tick", "zoom", "back")
"""The columns that are the chore. Which actions count is a judgement: here, so
that it can be read and changed."""

ACTIONS = {"toggle_node": "fold", "tick": "tick", "zoom": "zoom"}
ACTS = {"used", "overview.pick", "command", "hello"}
"""What palace logs when you, not palace, did something."""

FOLLOWS = 2.0
"""Seconds within which a `panes` line is the doing of the use before it."""
BACK = 300.0
"""Seconds within which a pick of the session palace left counts as going back."""
GESTURE = 3.0
"""Seconds between wheel lines of one gesture."""


def read(path: Path) -> list[dict]:
    """A session's events, each with `at`, its instant; what isn't one is left out."""
    events = []
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and (at := _instant(event.get("time"))) is not None:
            events.append({**event, "at": at})
    return events


def count(events: list[dict]) -> Counter:
    """(day, column) -> how many, for one session's events in the log's order.
    A session with no `used` line counts for nothing: from before palace told
    its uses (2026-10-26), every pick would read as palace moving on its own."""
    counts: Counter = Counter()
    if not any(event.get("event") == "used" for event in events):
        return counts
    shown = None  # the session Claude's pane is on
    left: list[tuple[datetime, str]] = []  # the sessions palace moved off on its own
    acted = scrolled = None  # when you last did something, and turned the wheel
    finds = {id(event) for event, found in picks(events) if found}  # audit/picks.py's rule
    for i, event in enumerate(events):
        if event.get("app") != "palace":
            continue
        kind, at, day = event.get("event"), event["at"], event["time"][:10]
        if kind == "panes":
            if (claude := event.get("claude")) != shown:
                if shown is not None and (acted is None or (at - acted).total_seconds() > FOLLOWS):
                    counts[day, "moved"] += 1
                    left.append((at, shown))
                shown = claude
        if kind in ACTS:
            acted = at
        if kind != "used" or event.get("part") not in LIST:
            continue
        action, times = event.get("action"), event.get("times", 1)
        if id(event) in finds:
            counts[day, "find"] += times
        if action in SCROLLS:
            if scrolled is None or (at - scrolled).total_seconds() > GESTURE:
                counts[day, "scroll"] += 1
            scrolled = at
            continue
        scrolled = None
        if action in ACTIONS:
            counts[day, ACTIONS[action]] += times
        elif action == "select_cursor":
            counts[day, "pick"] += times
            landed = next((later.get("claude") for later in events[i + 1:i + 4]
                           if later.get("event") == "panes" and later.get("app") == "palace"
                           and (later["at"] - at).total_seconds() <= FOLLOWS), None)
            if landed is not None and any(p == landed and 0 <= (at - t).total_seconds() <= BACK for t, p in left):
                counts[day, "back"] += 1
                left = [(t, p) for t, p in left if p != landed]
    return counts


def _upkeep(counts: dict) -> float:
    """Rounded, since a mean row's cells are floats whose sum can run to 17 digits."""
    return round(sum(counts.get(column, 0) for column in UPKEEP), 1)


def _row(name: str, counts: dict) -> str:
    picks = counts.get("pick", 0)
    per100 = f"{100 * _upkeep(counts) / picks:.0f}" if picks else "-"
    cells = [str(counts.get(column, 0)).rjust(7) for column in COLUMNS]
    return f"{name:<12}" + "".join(cells) + str(_upkeep(counts)).rjust(8) + per100.rjust(8)


def report(logs: Path, cut: datetime | None = None) -> str:
    """The table, by day; with `cut`, what came before the first palace hello at
    or after it against what came from that hello on, per day of use."""
    sessions = [events for path in sorted(logs.glob("*.jsonl")) if (events := read(path))]
    days: dict[str, Counter] = {}
    for events in sessions:
        for (day, column), n in count(events).items():
            days.setdefault(day, Counter())[column] += n
    head = f"{'day':<12}" + "".join(column.rjust(7) for column in COLUMNS) + "upkeep".rjust(8) + "per100".rjust(8)
    out = [head] + [_row(day, days[day]) for day in sorted(days)]
    total: Counter = sum(days.values(), Counter())
    out.append(_row("total", total))
    if cut is not None:
        hellos = sorted(e["at"] for events in sessions for e in events
                        if e.get("event") == "hello" and e.get("app") == "palace" and e["at"] >= cut)
        out += _compare(sessions, hellos[0]) if hellos else [f"no palace hello since {cut.isoformat()}"]
    return "\n".join(out)


def _compare(sessions: list[list[dict]], start: datetime) -> list[str]:
    """Each side's daily means, with the days of use they come from. The cut
    is palace's own hello, as `:restart` restarts palace inside a session of
    hill-ops: a session can have a side of each, counted apart."""
    sides: dict[str, dict[str, Counter]] = {"before": {}, "after": {}}
    for events in sessions:
        parts = {"before": [e for e in events if e["at"] < start], "after": [e for e in events if e["at"] >= start]}
        for name, part in parts.items():
            for (day, column), n in count(part).items():
                sides[name].setdefault(day, Counter())[column] += n
    out = [f"cut: the first palace hello at or after it, {start.isoformat()}; a mean per day of use:"]
    for name, side in sides.items():
        total: Counter = sum(side.values(), Counter())
        mean = {column: round(total[column] / len(side), 1) for column in COLUMNS} if side else {}
        out.append(_row(f"{name} ({len(side)}d)", mean))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--logs", type=Path, default=None, help="the folder of session logs")
    parser.add_argument("--cut", default=None, help="an ISO instant: compare before and after it")
    args = parser.parse_args(argv)
    cut = None
    if args.cut is not None and (cut := _instant(args.cut)) is None:
        parser.error(f"--cut isn't an instant: {args.cut}")
    print(report(args.logs or _logs(), cut))
    return 0


if __name__ == "__main__":
    sys.exit(main())
