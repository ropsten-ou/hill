"""Count how palace is used, from hill-ops's event logs, for the usability
audit's grades (work item 082, docs/usability-principles.md).

    python3 audit/tally.py [--logs DIR] [--transcripts DIR] [--days 30] [--until INSTANT] [--splits FILE | --findings FILE] > tally.json
    python3 audit/tally.py --merge mac.json box.json > tally.json

It reads every session's log in DIR (hill-ops's `$HILL_STATE_HOME/events`,
else `~/.local/state/hill/events`) and counts, over the last DAYS before
UNTIL, how often each screen of the principles doc's screen map was met,
and each setting, command and key (`used` by its way, `control` by its
part and action): counts only, never a note's title or path, which the
logs don't hold either. Two actions within
PAIR_GAP seconds count as a `pair`, and a setting changed again at once
as `cycled`, for the repeated actions a shortcut would save (work item
090). It counts what you typed to Claude, from Claude Code's transcripts
(`$CLAUDE_CONFIG_DIR/projects`, else `~/.claude/projects`), as `prompt`:
by the words in PROMPTS, every other prompt as `other`, never its text,
and a slash command by its name (COMMAND), never its arguments.
Each control, command and setting also counts under its action, as
docs/actions.md maps its name (kind `action`, work item 140), so a
renamed name, or a key and a command for one action, add up in one
count: an hour or a session met both ways counts once.
It counts the signals, uses that lead nowhere, as kind `signal`
(_Signals, docs/usability-signals.md, work/156): a question answered or
cancelled by the use before it, a use undone within REVERSE_GAP seconds,
a tip's offer left, an error by its kind (ERROR_WORDS), never its text.
It reads, never writes, the logs and transcripts. Each count is in
three units (UNITS): events, sessions and active hours; `unit` names the
one the grade reads (UNIT).

A screen palace changed for the audit counts twice, before and since:
SPLITS is a JSON object of a screen and the instant of its change;
--findings takes them from audits/findings.jsonl (an accepted finding's
item done), as the nightly audit does. `sessions_since` says how many
sessions have met it since, so a screen still settling is graded on its
count before.

The logs are kept on each machine; --merge adds up two tallies, such as
a laptop's and a home server's, names both hosts and keeps each one's
window in `spans`.

Run as a command, it also lists this machine's picks in the list over the
window (`picks`, audit/picks.py: the words palace logged on each, whether
it was a find, never a note's title or path), which --merge joins: the
Mac's tally carries its picks to the nightly's ledger (work/150). The
nightly's own tally, the one it commits, holds counts only."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import socket
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import picks as _picks

SCREENS = [
    "Notes", "Preview", "Claude's pane", "micro over the panes", "The panel: settings",
    "The panel: command line", "The panel: Claude", "Help", "Key tree", "Overview",
    "Problems and errors", "Layout (widths, borders)",
]
"""The screen map's rows, in its order, as docs/usability-principles.md
names them; tests/test_audit.py checks the two agree."""

PALACE = ("palace", "hill")
"""A session's `start` command when it ran palace, by either name."""

APPS = {"wrap": "hill"}
"""Old names of an app in the logs, and its name now: hill-ops was wrap
until 2026-10-06. Work item 085 turns this into a table of every name."""

PARTS = {"List": "Notes", "Map": "Notes", "Calendar": "Notes", "Preview": "Preview", "Claude": "Claude's pane"}
"""The section of palace's help a `used` was in, and its screen."""

UNITS = ("events", "sessions", "hours")
"""What a count counts: the times a screen or control was logged, the
sessions it was met in, or the active hours (an hour of one session) it
was met in. Every tally holds all three."""

UNIT = "hours"
"""The unit a grade's usage is read in. Events measure how often each
screen logs (the preview a `panes` on every move, the list once a
session), and sessions run for hours, so a screen met once in one counts
as much as the list; hours put every screen on one scale. Use keeps
shifting, so this is one choice of three, not the answer: the report
prints all three beside each grade, and changing it is this line and
the principles doc's."""

ACTIONS = Path(__file__).resolve().parent.parent / "docs" / "actions.md"
"""The table of every name palace can log and the action it stands for
(work items 085, 140); tests/test_actions.py checks it against palace."""


def _hints():
    """palace's hints module, by its path, for the table's parser: one
    parser for palace, the tally and the test (work/140, 146); it needs
    only the standard library, so the tally runs without palace's
    environment."""
    path = Path(__file__).resolve().parent.parent / "src" / "hill" / "hints.py"
    spec = importlib.util.spec_from_file_location("palace_hints", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


table = _hints().table

FORMAT = 2
"""The shape of a tally: 2 is `counts` and `since` by unit, then kind,
then key. A tally of another shape isn't merged."""

PROMPTS = {
    "go": "go", "keep going": "keep going", "continue": "keep going",
    "push": "push", "push it": "push", "commit and push": "push", "yes, push": "push",
    "yes, push both": "push", "yes, commit and push": "push",
    "commit": "commit", "pull": "pull",
    "wrap": "wrap", "wrap up": "wrap", "prepare to clear": "wrap",
    "file it": "file it", "yes, file it": "file it",
    "what's next": "what's next", "what's next here": "what's next",
    "do it": "do it", "do so": "do it", "start it": "do it", "plz do": "do it", "plz do it": "do it",
    "check": "check", "check it": "check",
}
"""What you type to Claude that the tally counts: a prompt, lower-cased,
its spaces folded and a last `.` `!` `?` taken off, and the action it
counts as. Any other prompt counts as `other`, never by its text. The
principles doc lists the same; tests/test_audit.py checks the two agree."""

BUTTON = re.compile(r"The \S+ plugin sent a message:\n(.*?)\n")
"""A prompt a mod's button submitted (work item 089's band), counted as
its action `by button`."""

COMMAND = re.compile(r"(?:<command-message>[^<]*</command-message>\s*)?<command-name>/([^<\s]+)</command-name>"
                     r"(?:\s*<command-message>[^<]*</command-message>)?(?:\s*<command-args>.*</command-args>)?\s*",
                     re.S)
"""A slash command, as Claude Code writes it: a skill's message before its
name, a built-in's after; its arguments last, never counted. The whole
prompt has to be one, so a prompt that quotes one is typed text."""

MOVES = {"cursor_up", "cursor_down", "scroll_up", "scroll_down", "select_cursor", "move",
         "page_up", "page_down", "scroll_home", "scroll_end"}
"""Keys that move in a screen rather than act: left out of `pair`."""

PAIR_GAP = 10
"""Seconds within which two actions count as a `pair`."""
TRACE = {"focus", "focus.take", "focus.select", "focus.hidden"}
"""hill-ops's trace of the focus (hill-ops's docs/event-log.md, work/125):
skipped, as it says where the focus went, not what you used."""

OPPOSITE = {"scroll_down": "scroll_up", "scroll_up": "scroll_down", "fold": "unfold", "unfold": "fold",
            "zoom_in": "zoom_out", "zoom_out": "zoom_in", "cursor_down": "cursor_up", "cursor_up": "cursor_down"}
"""A use and the one that undoes it: the second within REVERSE_GAP of the
first, in the same part, counts as `reversed` (work/156)."""

REVERSE_GAP = 5
"""Seconds within which a use undone counts as `reversed`."""

ERROR_WORDS = [
    ("claude-pane-didnt-start", "Claude's pane didn't start"),
    ("claude-agent-missing", "Claude needs claude-agent-acp"),
    ("claude-login", "Claude needs a login"),
    ("claude-refused", "Claude's agent turned the request down"),
    ("claude-stopped", "Claude on … has stopped"),
    ("preview-stopped", "preview has stopped"),
    ("select-missing", "Claude asked to select a note"),
    ("sync-failed", "sync failed"),
    ("sync-stopped", "sync stopped"),
    ("commit-failed", "commit failed"),
    ("not-an-item", ":… is for work items"),
]
"""Each kind of error and the words its message starts with, `…` one or
two words (a pane's or a command's name): docs/usability-signals.md's
table, which a test keeps the same. A message starting otherwise is
`other`, never its text, since a message can hold a path (work/156)."""

_ERRORS = [(kind, re.compile("^" + r"\S+(?: \S+)?".join(map(re.escape, words.split("…"))) + r"(?=$|\W)"))
           for kind, words in ERROR_WORDS]


def error_kind(message) -> str:
    """The kind of an error's message by the words it starts with (ERROR_WORDS),
    else `other`."""
    text = str(message or "")
    return next((kind for kind, pattern in _ERRORS if pattern.match(text)), "other")


class _Signals:
    """One session's signals: the uses that lead nowhere, which no other
    count reads (work/156, docs/usability-signals.md). `see(event)` gives
    the counters an event adds to, each with the moment it counts at, kind
    `signal`; `end()` those the session's end settles (a tip left)."""

    def __init__(self):
        self.before = ("nothing", "The panel: Claude")  # the last use that acts, and its screen
        self.asked = None  # the use before the open question
        self.last = None  # the last `used`: (action, part, moment)
        self.tip = None  # the moment of an offer not yet taken or left

    def _left(self) -> list:
        out = [(self.tip, ("signal", "tip left", "The panel: Claude", 1))] if self.tip else []
        self.tip = None
        return out

    def see(self, event: dict, moment: datetime, met: list) -> list:
        kind = event.get("event")
        out = []
        if (name := _action(event)) is not None:
            self.before = (name, met[0][2] if met else "The panel: Claude")
        elif kind in ("tree", "run"):
            self.before = (f"{kind} {event.get('name') or event.get('action')}", met[0][2] if met else "Key tree")
        if kind == "ask":
            self.asked = self.before
        elif kind == "answer":
            what, screen = self.asked or self.before
            how = "answered" if event.get("answered") else "cancelled"
            out.append((moment, ("signal", f"question {how} after {what}", screen, 1)))
            self.asked = None
        elif kind == "used":
            action, part = event.get("action"), event.get("part")
            if self.last and OPPOSITE.get(self.last[0]) == action and self.last[1] == part \
                    and (moment - self.last[2]).total_seconds() <= REVERSE_GAP:
                out.append((moment, ("signal", f"reversed {part} {self.last[0]}>{action}", PARTS.get(part, "Notes"), 1)))
            self.last = (action, part, moment)
        elif kind == "tip":
            out += self._left()
            if event.get("setting") or event.get("command") or event.get("help"):
                out.append((moment, ("signal", "tip offered", "The panel: Claude", 1)))
                self.tip = moment
        elif kind == "claude.ask":
            out += self._left()
        elif kind == "claude.take":
            self.tip = None
        elif kind in ("error", "problem", "crash"):
            message = event.get("what") or event.get("text") or event.get("error")
            out.append((moment, ("signal", f"{kind} {error_kind(message)}", "Problems and errors", 1)))
        return out

    def end(self) -> list:
        return self._left()


def _action_of(kind: str, key: str, rows: dict[str, tuple[str, str]]) -> str | None:
    """The action a counted key stands for, by its name in the table: a
    control's action without its app and part (`palace List zoom` is
    `zoom`), else without its arguments (`move(-3)`, `move`); palace's
    command with a colon (`:zoom`); a setting as it is counted. None for
    a name with no row, such as hill-ops's own commands."""
    if kind == "control":
        name = key.split(" ", 2)[-1]
        if name not in rows:
            name = name.split("(")[0]
    elif kind == "command":
        app, _, command = key.partition(" ")
        name = f":{command}" if app == "palace" else key
    elif kind == "setting":
        name = key
    else:
        return None
    return rows[name][0] if name in rows else None


def uses(event: dict) -> list[tuple[str, str, str, int]]:
    """What one event counts: (kind, key, screen, n) for each counter it
    adds to. A screen's own count is kind "screen"; a setting's,
    command's or key's comes under its screen too, for the split.

    A `used` (palace's own key, click or wheel turn, work item 085)
    counts twice under its screen, never in the screen's own count, as a
    setting or a command doesn't: as `used`, by its way (`by`), and as
    `control`, its part and action whatever the way, so a session or an
    hour that met it two ways counts once. The strip's keys (`,` `?` `:`
    Space, Alt-c) log both a `used` and the strip's own event
    (`settings.open`...); the screen counts the strip's, which also
    counts every other way in, and the `used` counts only as the key, so
    the two are never added up. The strip flushes its last `used` as it
    quits, after the host's `end`: it counts like any other."""
    kind = event.get("event")
    app = APPS.get(event.get("app"), event.get("app"))
    if kind == "start":
        return [("screen", "Notes", "Notes", 1)] if event.get("command") in PALACE else []
    if kind == "panes":
        return ([("screen", "Preview", "Preview", 1)] if event.get("view") else []) + \
               ([("screen", "Claude's pane", "Claude's pane", 1)] if event.get("claude") else [])
    if kind == "over":
        return [("screen", "micro over the panes", "micro over the panes", 1)]
    if kind == "settings.open":
        return [("screen", "The panel: settings", "The panel: settings", 1)]
    if kind == "settings.changed" and event.get("by") == "app":
        return []  # palace changed it itself, after the key or command that counts it (hill-ops work/057)
    if kind == "settings.changed":
        key = ".".join(str(part) for part in event.get("key") or [])
        if event.get("by") == "drag":
            return [("screen", "Layout (widths, borders)", "Layout (widths, borders)", 1),
                    ("setting", f"{app} {key}", "Layout (widths, borders)", 1)]
        return [("setting", f"{app} {key}", "The panel: settings", 1)]
    if kind == "command.open":
        return [("screen", "The panel: command line", "The panel: command line", 1)]
    if kind == "command":
        return [("command", f"{app} {event.get('name')}", "The panel: command line", 1)]
    if kind in ("claude.open", "claude.ask"):
        return [("screen", "The panel: Claude", "The panel: Claude", 1)]
    if kind == "help.open":
        return [("screen", "Help", "Help", 1)]
    if kind in ("tree.open", "tree"):
        return [("screen", "Key tree", "Key tree", 1)]
    if kind == "overview.pick":
        return [("screen", "Overview", "Overview", 1)]
    if kind in ("problem", "error"):
        return [("screen", "Problems and errors", "Problems and errors", 1)]
    if kind == "resize":
        return [("screen", "Layout (widths, borders)", "Layout (widths, borders)", 1)]
    if kind == "used":
        part = event.get("part")
        times = event.get("times") if isinstance(event.get("times"), int) else 1
        screen = PARTS.get(part, "Notes")
        return [("used", f"{app} {part} {event.get('action')} {event.get('by')}", screen, times),
                ("control", f"{app} {part} {event.get('action')}", screen, times)]
    return []


def _action(event: dict) -> str | None:
    """What a `pair` calls an event that acts: a key or click that isn't
    a move, a command, a setting changed."""
    kind = event.get("event")
    app = APPS.get(event.get("app"), event.get("app"))
    if kind == "used" and str(event.get("action")).split("(")[0] not in MOVES \
            and event.get("action") != "nothing" and event.get("outcome") != "noop":  # hill-ops work/057: they didn't act
        return f"{app} {event.get('part')} {event.get('action')}"
    if kind == "command":
        return f"{app} :{event.get('name')}"
    if kind == "settings.changed" and event.get("by") != "app":  # the key or command before it is the action
        return f"{app} " + ".".join(str(part) for part in event.get("key") or [])
    return None


def _folded(text: str) -> str:
    return " ".join(text.lower().replace("’", "'").split()).rstrip(".!?")


def _prompt(message, origin=None) -> str | None:
    """The action a prompt you typed counts as: its line in PROMPTS,
    `other`, a slash command `by command` (its name's line in PROMPTS,
    else the name), or None for what you didn't type (a tool's result, a
    hook's line, an interruption). A slash command a mod ran (`origin`'s
    kind `plugin`: a band button's, work item 095) counts `by button`."""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        if any(isinstance(part, dict) and part.get("type") == "tool_result" for part in content):
            return None
        texts = [part.get("text") for part in content if isinstance(part, dict) and part.get("type") == "text"]
        content = texts[0] if texts else None
    if not isinstance(content, str):
        return None
    if command := COMMAND.fullmatch(content):
        name = command.group(1).lower()
        by = "button" if isinstance(origin, dict) and origin.get("kind") == "plugin" else "command"
        return f"{PROMPTS.get(name, '/' + name)} by {by}"
    if content.startswith(("<", "[")):
        return None
    if button := BUTTON.match(content):
        return f"{PROMPTS.get(_folded(button.group(1)), 'other')} by button"
    return PROMPTS.get(_folded(content), "other")


def prompts(folder: Path, since_from: datetime, until: datetime, splits: dict[str, datetime],
            total: dict, since: dict) -> int:
    """Count what you typed to Claude, from Claude Code's transcripts in
    `folder` (a folder a project, a file a session), into `total` and
    `since` as kind `prompt`, under the screen Claude's pane; return how
    many sessions had a prompt in the window. A subagent's transcript, in
    a session's own folder, isn't read; a prompt a forked session copied
    counts once."""
    split = splits.get("Claude's pane")
    seen: set = set()
    files = 0
    for path in sorted(folder.glob("*/*.jsonl")):
        try:
            if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < since_from:
                continue
            lines = path.read_bytes().splitlines()
        except OSError:
            continue
        hours: dict[str, set] = {}
        hours_since: dict[str, set] = {}
        for line in lines:
            if b'"user"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "user" or \
                    entry.get("isMeta") or entry.get("isSidechain") or entry.get("isCompactSummary"):
                continue
            if (moment := _instant(entry.get("timestamp"))) is None or not since_from <= moment <= until:
                continue
            if uuid := entry.get("uuid"):
                if uuid in seen:
                    continue
                seen.add(uuid)
            if (key := _prompt(entry.get("message"), entry.get("origin"))) is None:
                continue
            hour = moment.strftime("%Y-%m-%dT%H")
            total["events"].setdefault("prompt", Counter())[key] += 1
            hours.setdefault(key, set()).add(hour)
            if split and moment >= split:
                since["events"].setdefault("prompt", Counter())[key] += 1
                hours_since.setdefault(key, set()).add(hour)
        for counts, seen_hours in ((total, hours), (since, hours_since)):
            for key, hrs in seen_hours.items():
                counts["sessions"].setdefault("prompt", Counter())[key] += 1
                counts["hours"].setdefault("prompt", Counter())[key] += len(hrs)
        files += bool(hours)
    return files


def _instant(text: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def tally(logs: Path, until: datetime, days: int, splits: dict[str, datetime],
          transcripts: Path | None = None, actions: str | None = None) -> dict:
    """Count the logs in `logs` over the `days` before `until`, and the
    prompts in Claude Code's `transcripts` when given; `actions` is the
    text of a table of actions, docs/actions.md's by default."""
    if actions is None:
        try:
            actions = ACTIONS.read_text()
        except OSError:
            actions = None  # no table: no `action` kind, and no `actions` mark for merge to see
    rows = table(actions) if actions is not None else {}
    since_from = until - timedelta(days=days)
    total: dict[str, dict[str, Counter]] = {unit: {} for unit in UNITS}
    since: dict[str, dict[str, Counter]] = {unit: {} for unit in UNITS}
    sessions_since: Counter = Counter()
    windows: Counter = Counter()
    sessions = files = 0
    first = last = None
    for path in sorted(logs.glob("*.jsonl")):
        counted = palace = cycling = False
        previous = None  # this session's last action, and when, for `pair`
        hours: dict[tuple[str, str], set] = {}  # this session's (kind, key): its hours, and since
        hours_since: dict[tuple[str, str], set] = {}
        signals = _Signals()

        def count(kind: str, key: str, screen: str, n: int, moment: datetime) -> None:
            after = screen in splits and moment >= splits[screen]
            if n:
                total["events"].setdefault(kind, Counter())[key] += n
                if after:
                    since["events"].setdefault(kind, Counter())[key] += n
            hour = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")
            hours.setdefault((kind, key), set()).add(hour)
            if after:
                hours_since.setdefault((kind, key), set()).add(hour)

        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or (moment := _instant(event.get("time"))) is None:
                continue
            if not since_from <= moment <= until:
                continue
            if event.get("event") in TRACE:
                continue  # hill-ops's trace of the focus (work/125): not a use
            counted = True
            first, last = min(first or moment, moment), max(last or moment, moment)
            if event.get("event") == "start":
                palace = event.get("command") in PALACE
                sessions += 1
                if event.get("cols") and event.get("rows"):
                    windows[f"{event['cols']}x{event['rows']}"] += 1
                for screen, at in splits.items():
                    if moment >= at:
                        sessions_since[screen] += 1
            met = uses(event)
            if palace and event.get("event") != "start":
                met.append(("screen", "Notes", "Notes", 0))  # the list is in view all the while palace runs
            if (name := _action(event)) is not None:
                if previous and (moment - previous[1]).total_seconds() <= PAIR_GAP:
                    if name != previous[0]:
                        met.append(("pair", f"{previous[0]} > {name}", met[0][2], 1))
                        cycling = False
                    elif event.get("event") == "settings.changed" and not cycling:
                        met.append(("cycled", name, met[0][2], 1))  # a setting stepped through its choices
                        cycling = True
                else:
                    cycling = False
                previous = (name, moment)
            met += [("action", action, screen, n) for kind, key, screen, n in list(met)
                    if (action := _action_of(kind, key, rows))]
            for kind, key, screen, n in met:
                count(kind, key, screen, n, moment)
            for at, (kind, key, screen, n) in signals.see(event, moment, met):
                count(kind, key, screen, n, at)
        for at, (kind, key, screen, n) in signals.end():
            count(kind, key, screen, n, at)
        for counts, seen in ((total, hours), (since, hours_since)):
            for (kind, key), hrs in seen.items():
                counts["sessions"].setdefault(kind, Counter())[key] += 1
                counts["hours"].setdefault(kind, Counter())[key] += len(hrs)
        files += counted
    read = prompts(transcripts, since_from, until, splits, total, since) if transcripts else 0
    return {
        "host": socket.gethostname().split(".")[0],
        "hosts": [socket.gethostname().split(".")[0]],
        "from": since_from.strftime("%Y-%m-%dT%H:%MZ"), "until": until.strftime("%Y-%m-%dT%H:%MZ"),
        "first": first.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ") if first else None,
        "last": last.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ") if last else None,
        "files": files, "sessions": sessions, "transcripts": read,
        "windows": dict(windows.most_common()),
        "format": FORMAT, "unit": UNIT, "actions": actions is not None, "signals": True,
        "counts": _sorted(total),
        "splits": {screen: at.strftime("%Y-%m-%dT%H:%MZ") for screen, at in splits.items()},
        "since": _sorted(since),
        "sessions_since": dict(sessions_since),
    }


def _sorted(by_unit: dict) -> dict:
    """Counts by unit, kind and key, each kind's keys most first; a unit
    with nothing counted is left out, as a kind is."""
    return {unit: {kind: dict(Counter(counter).most_common()) for kind, counter in sorted(kinds.items())}
            for unit, kinds in by_unit.items() if kinds}


def merge(tallies: list[dict]) -> dict:
    """Add up tallies from several machines. Their splits should be the
    same, and each counted by action (`actions`); where they aren't, the
    merge says so. Their windows are hours
    apart (a laptop's tally is from before it slept), so `from` and
    `until` are the first tally's and `spans` holds each host's."""
    out = {"hosts": [], "files": 0, "sessions": 0, "transcripts": 0, "windows": Counter(), "format": FORMAT, "unit": UNIT, "actions": True, "signals": True,
           "counts": {}, "since": {}, "sessions_since": Counter(), "picks": [], "checks": [],
           "from": None, "until": None, "spans": {}, "splits": None, "differ": []}
    for one in tallies:
        hosts = one.get("hosts") or [one.get("host")]
        out["hosts"] += hosts
        out["spans"].update(one.get("spans") or {hosts[0]: [one.get("from"), one.get("until")]})
        out["files"] += one.get("files", 0)
        out["sessions"] += one.get("sessions", 0)
        out["transcripts"] += one.get("transcripts", 0)
        out["windows"].update(one.get("windows", {}))
        out["sessions_since"].update(one.get("sessions_since", {}))
        out["picks"] += one.get("picks") or []
        out["checks"] += one.get("checks") or []  # audit/check.py's rows, a machine's each (work/157)
        for part in ("counts", "since"):
            for unit, kinds in one.get(part, {}).items():
                for kind, counter in kinds.items():
                    out[part].setdefault(unit, {}).setdefault(kind, Counter()).update(counter)
        for field in ("from", "until"):
            out[field] = out[field] or one.get(field)
        if not one.get("actions"):
            out["actions"] = False
            if len(tallies) > 1 and "actions" not in out["differ"]:
                out["differ"].append("actions")  # its action counts are the others' alone
        if not one.get("signals"):
            out["signals"] = False
            if len(tallies) > 1 and "signals" not in out["differ"]:
                out["differ"].append("signals")  # its signal counts are the others' alone
        if out["splits"] is None:
            out["splits"] = one.get("splits") or {}
        elif (one.get("splits") or {}) != out["splits"] and "splits" not in out["differ"]:
            out["differ"].append("splits")
    out["splits"] = out["splits"] or {}
    out["windows"] = dict(out["windows"].most_common())
    out["sessions_since"] = dict(out["sessions_since"])
    for part in ("counts", "since"):
        out[part] = _sorted(out[part])
    return out


def splits(findings: Path) -> dict[str, str]:
    """Each screen's latest accepted finding whose item is done, and when,
    from audits/findings.jsonl."""
    out: dict[str, str] = {}
    if not findings.is_file():
        return out
    for line in findings.read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("verdict") != "accepted" or row.get("screen") not in SCREENS:
            continue
        if (done := _instant(row.get("done"))) is None:
            continue
        if row["screen"] not in out or done > _instant(out[row["screen"]]):
            out[row["screen"]] = done.strftime("%Y-%m-%dT%H:%MZ")
    return out


def _transcripts() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


def _logs() -> Path:
    state = os.environ.get("HILL_STATE_HOME") or Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "hill"
    return Path(state) / "events"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--logs", type=Path, default=None, help="the folder of session logs")
    parser.add_argument("--transcripts", type=Path, default=None,
                        help="Claude Code's transcripts, for the prompts; $CLAUDE_CONFIG_DIR/projects by default")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--until", default=None, help="an ISO instant; now by default")
    cut = parser.add_mutually_exclusive_group()
    cut.add_argument("--splits", type=Path, default=None, help="a JSON file: {screen: instant of its change}")
    cut.add_argument("--findings", type=Path, default=None, help="audits/findings.jsonl, for the splits")
    parser.add_argument("--merge", nargs="+", type=Path, default=None, help="tallies to add up")
    args = parser.parse_args(argv)
    if args.merge:
        result = merge([json.loads(path.read_text()) for path in args.merge])
    else:
        until = _instant(args.until) if args.until else datetime.now(timezone.utc)
        if until is None:
            parser.error(f"--until isn't an instant: {args.until}")
        cuts = {}
        if args.splits:
            for screen, at in json.loads(args.splits.read_text()).items():
                if screen not in SCREENS or (moment := _instant(at)) is None:
                    parser.error(f"--splits: not a screen and an instant: {screen}: {at}")
                cuts[screen] = moment
        elif args.findings:
            cuts = {screen: _instant(at) for screen, at in splits(args.findings).items()}
        logs = args.logs or _logs()
        result = tally(logs, until, args.days, cuts, transcripts=args.transcripts or _transcripts())
        result["picks"] = _picks.rows(logs, result["host"], until - timedelta(days=args.days), until)
        if args.findings and (checks := args.findings.parent / "checks.jsonl").is_file():
            import check  # its rows for each open check, for the Mac's tally to carry them (work/157)
            result["checks"] = check.open_rows(checks, logs, result["host"])
    json.dump(result, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
