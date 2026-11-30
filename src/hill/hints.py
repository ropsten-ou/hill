"""Hints: when you take one of palace's actions the long way, by a command
typed at `:` or a click, where a key does the same, palace names the key
("Also z: zoom on the ticked projects"), a few times, then stops (work/146).

Which actions have a shorter way comes from docs/actions.md, the table of
every name palace can log by action: a command and a key in one row do the
same. The table is read here for the usability audit too (audit/tally.py),
so this module needs nothing but the standard library."""

from __future__ import annotations

import functools
import json
import re
from pathlib import Path

ACTIONS = Path(__file__).parents[2] / "docs" / "actions.md"
"""The table, there when palace runs from its folder, as README is
(config.README); without it palace names no shorter way."""

ROW = re.compile(r"^\| (?P<action>[^|]+?) \| (?P<names>.+?) \|$")
NAME = re.compile(r"`(?P<name>[^`]+)`(?P<mark> \((?:retired|Textual)[^)]*\))?")

SHOWN_AT = (1, 3, 10)
"""The long uses of an action whose hint shows: never a 4th time."""
SHORT_ENOUGH = 2
"""Once the key was taken this often for an action, its hint never shows."""


def table(text: str) -> dict[str, tuple[str, str]]:
    """docs/actions.md's names, each with its action and its mark
    (`retired <day>`, `Textual`, or empty). A name in two rows is an
    error: it would count under two actions."""
    rows: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        if (row := ROW.match(line)) and not set(row["action"]) <= set("-") and row["action"] != "Action":
            for name in NAME.finditer(row["names"]):
                if name["name"] in rows:
                    raise ValueError(f"{name['name']} is in two rows")
                rows[name["name"]] = (row["action"], (name["mark"] or "").strip(" ()"))
    return rows


@functools.cache
def rows() -> dict[str, tuple[str, str]]:
    """The table palace runs with, read once; empty where it's missing or
    can't be read."""
    try:
        return table(ACTIONS.read_text())
    except (OSError, ValueError):
        return {}


def shorter_way(name: str, by: str, rows: dict[str, tuple[str, str]], keys: dict[str, str]) -> tuple[str, str] | None:
    """The key that does what `name` did, and the action, as
    `("z", "zoom on the ticked projects")`, for a command (`name` the line
    typed, without its colon) or a click (`name` the action it logs);
    None for a key, a command with an argument (the key doesn't take it),
    or an action no key of `keys` (an action's name to its key) does.
    A retired or Textual name is never the key's."""
    if by == "command":
        if " " in name.strip():
            return None
        name = f":{name.strip()}"
    elif by != "click":
        return None
    if name not in rows or rows[name][1]:
        return None
    action = rows[name][0]
    return (key, action) if (key := key_for(action, rows, keys)) is not None else None


def key_for(action: str, rows: dict[str, tuple[str, str]], keys: dict[str, str]) -> str | None:
    """The key of an action of the table: the first of its row's names, not
    retired or Textual's, that a key of `keys` runs. A key is logged by
    whichever name it runs (`full` from the preview, `full_preview` from
    the list), so any of them is the key."""
    return next((keys[name] for name, (its, mark) in rows.items() if its == action and not mark and name in keys), None)


class Hints:
    """How often each action was taken the long way, how often its hint
    showed and how often its key was taken, by the table's action, in a
    JSON file palace keeps between runs. A file that can't be read counts
    as none yet, and one that can't be written loses only the counts."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            counts = json.loads(path.read_text())
        except (OSError, ValueError):
            counts = {}
        self.counts: dict[str, dict[str, int]] = counts if isinstance(counts, dict) else {}

    def _of(self, action: str) -> dict[str, int]:
        counts = self.counts.get(action)
        if not isinstance(counts, dict):
            counts = self.counts[action] = {}
        for word in ("long", "shown", "short"):
            if not isinstance(counts.get(word), int):
                counts[word] = 0
        return counts

    def long(self, action: str) -> bool:
        """Count a long use of `action`; True when its hint shows now."""
        counts = self._of(action)
        counts["long"] += 1
        show = (counts["long"] in SHOWN_AT and counts["shown"] < len(SHOWN_AT)
                and counts["short"] < SHORT_ENOUGH)
        counts["shown"] += show
        self._save()
        return show

    def short(self, action: str) -> None:
        """Count the key taken for `action`."""
        counts = self._of(action)
        if counts["short"] < SHORT_ENOUGH:  # past it, nothing changes: no write on every key
            counts["short"] += 1
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.counts, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass
