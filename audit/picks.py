"""The picks in palace's list, which of them were finds, and the ledger of
them that a count atom reads (work/113, 150).

A find is a pick that came right after the wheel or folds in the list, with
no other use between and no gap over FIND seconds: finding the note (most
often a work item, 2026-11-19) rather than knowing where it was. The rule is
here once: audit/upkeep.py's `find` column, audit/tally.py's `picks` and the
nightly's ledger all read it.

A row is a pick that carries the words palace logs on each use since
2026-11-20 (`line`, `turn`, `overview`, `zoomed`), with the machine, the
session log, the line's number in it (`seq`) and its `time`, never a note's
title or path. The ledger, `picks.jsonl` beside the audit log, gets each
night's new rows (audit/nightly.py), keyed by host, log and seq, so a window
read again adds nothing twice; it is only ever appended to. Not by time:
hill-ops logs it to the second, and a double pick shares one. Its `"find": true` lines
(FOUND) are the finds, so `fileMatches {pattern: '"find": true'}` counts
them and `fileLines` the picks.

It imports neither tally.py nor upkeep.py, which both import it."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

LIST = {"List", "Map"}
SCROLLS = {"scroll_up", "scroll_down"}
FIND = 30.0
"""Seconds between the uses of one search: the wheel and folds, then a pick."""
WORDS = ("line", "turn", "overview", "zoomed")
"""What palace says of each use since 2026-11-20; a pick without `zoomed` is
from before them, and has no row."""
FOUND = '"find": true'
"""A find's line in the ledger, as json.dumps writes it: the pattern a count
atom on the ledger matches (tests/test_picks.py writes and matches it)."""


def picks(events: Iterable[dict]) -> Iterator[tuple[dict, bool]]:
    """Each pick in the list of one session's events (each with `at`, its
    instant, in the log's order), and whether it was a find."""
    searched = None  # when the wheel last turned or a folder was folded, in this search
    for event in events:
        if event.get("app") != "palace" or event.get("event") != "used" or event.get("part") not in LIST:
            continue
        action, at = event.get("action"), event["at"]
        if searched is not None and (at - searched).total_seconds() > FIND:
            searched = None
        if action in SCROLLS or action == "toggle_node":
            searched = at
        elif action == "select_cursor":
            yield event, searched is not None
            searched = None
        else:
            searched = None


def _instant(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def rows(logs: Path, host: str, since: datetime, until: datetime) -> list[dict]:
    """The rows of the picks with the words in the session logs in `logs`
    between `since` and `until`, each log in its order."""
    out = []
    for path in sorted(logs.glob("*.jsonl")):
        events = []
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for seq, line in enumerate(lines, 1):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and (at := _instant(event.get("time"))) is not None and since <= at <= until:
                events.append({**event, "at": at, "seq": seq})
        for event, found in picks(events):
            if "zoomed" in event:
                out.append({"host": host, "log": path.name, "seq": event["seq"], "time": event["time"],
                            **{word: event.get(word) for word in WORDS},
                            "times": event.get("times", 1), "find": found})
    return out


def _key(row) -> tuple | None:
    if (isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("host", "log"))
            and type(row.get("seq")) is int):
        return row["host"], row["log"], row["seq"]
    return None


def record(ledger: Path, new: Iterable) -> dict:
    """Append to `ledger` the rows of `new` it doesn't hold yet. A line of the
    ledger that isn't a row is kept and counts for nothing; so is a row of
    `new` without host, log and seq. -> {added, picks, finds}, picks and
    finds the ledger's own after it."""
    held, found = set(), 0
    if ledger.is_file():
        for line in ledger.read_text(errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (key := _key(row)) is not None and key not in held:
                held.add(key)
                found += row.get("find") is True
    lines = []
    for row in new:
        if (key := _key(row)) is None or key in held:
            continue
        held.add(key)
        found += row.get("find") is True
        lines.append(json.dumps(row, ensure_ascii=False) + "\n")
    if lines:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a") as out:
            out.writelines(lines)
    return {"added": len(lines), "picks": len(held), "finds": found}
