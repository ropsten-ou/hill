"""palace: a notes screen for a Markdown vault.

The notes list, the activity calendar and the preview each have their own
key line at the bottom, micro-style, showing what can be done there. Notes
open in micro. Inside hill-ops, the settings are in hill-ops's strip, and the
preview runs in a pane of its own beside palace (see side.py), where micro
runs too, over it.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import re
import shutil
import signal
import importlib.metadata
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple

from rich.style import Style
from rich.text import Span, Text
from textual import events, on
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.keys import format_key
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Input, Markdown, Static, Tree
from textual.widgets.tree import TreeNode

from keyline import Key, Keyline
from mdvault import MARKDOWN, LinkGraph, Note, Vault, parse
from settings_panel import JsonStore, OverlayStore, StoreError
from hill_client import Client, Hover

from .calendar import ActivityCalendar
from .claude import (ASKABLE, PAUSE, PAUSE_CUT, RULE_TYPED, WORK, WRITE_BACK, _held_by, _held_said, _live_sessions, cold_at, desk_note,
                     forget, item_session, keep_desk_note, keep_shown, session_of, hosts_work, key_name, next_step, pane_name, pane_spec, pause_step, programs_on, read_record, read_states, selected, shown, band_line,
                     state_of, talk_key, wants_write_back, write_record)
from . import hints
from . import job as jobs
from . import stalls
from . import stuck
from .stuck import chips as stuck_chips
from .go import Claimed, claim, moved_on, record_go, record_read, record_status, rule, this_host, timed_decides
from .asked import answer as answer_asked, read_answer, take as take_asked, taken_sessions
from .config import PROFILE, README, palace_config_path, state_home, vault_path
from .restart import CHECK_SECONDS, LOOP, RESTART, RESTART_ALL, CodeWatch, pane_command
from .side import (CLICK_ONLY, FOCUSED, HIT_NOTHING, ChipClicks, FRONTMATTER_CSS, LINK_CSS, PENDING, ROLES, Sides, action_name, copy_selection, frontmatter,
                   decide_text, desk_text, heading, job_text, restart_hint, SCREEN_CSS, show_body)
from .sync import Commit, done_states, git_stamp, git_state, last_commit_at, last_commit_times, last_commits, repo_root, to_push

# Most useful first: hints that don't fit the pane are dropped from the end.
LIST_KEYS = [
    Key("e", "edit", "edit"),
    Key("n", "new", "new_note"),
    Key("/", "search", "search"),
    Key("m", "map", "toggle_map"),
    Key(",", "settings", "app.settings"),
    Key("q", "quit", "app.quit"),
    Key("w", "in progress", "work"),
    Key("z", "zoom", "zoom"),
    Key("r", "rename", "rename"),
    Key("t", "tick", "tick"),
    Key("Tab", "next pane", "app.focus_next"),
]
MAP_KEYS = [
    Key("e", "edit", "edit"),
    Key("Ret→←", "open/close"),
    Key("g", "map from here", "map_here"),
    Key("h", "home", "map_home"),
    Key("m", "list", "toggle_map"),
    Key(",", "settings", "app.settings"),
    Key("q", "quit", "app.quit"),
]
# On a link to a note that doesn't exist yet, e creates it.
MISSING_KEYS = [Key("e", "create note", "edit"), *MAP_KEYS[1:]]
HOME_TITLES = ("root", "home", "index", "start here")
CALENDAR_KEYS = [
    Key("←→↑↓", "day"),
    Key("Ret", "notes that day", "pick_day"),
    Key("c", "hide", "toggle_calendar"),
    Key("Tab", "next pane", "app.focus_next"),
]
PREVIEW_KEYS = [
    Key("↑↓", "scroll"),
    Key("e", "edit", "edit"),
    Key("f", "full", "full_preview"),
    Key("p", "hide", "toggle_preview"),
    Key("Tab", "next pane", "app.focus_next"),
]
CLEAR_FILTER = Key("Esc", "all notes", "clear_filter")
# Keys for the whole app. Inside hill-ops they show in its strip, not under the
# panes, and a click there runs them here.
APP_KEYS = [
    (",", "settings", "app.settings"),
    ("?", "help", "app.help"),
    (":", "command", "app.command"),
    ("!", "shell", "app.shell"),
    ("Tab", "next pane", "app.focus_next"),
    ("q", "quit", "app.quit"),
    ("Alt-c", "Claude", "hill.claude"),  # hill-ops acts on a click itself
    # Last, as it works in the list and the map only: a narrow strip drops it first.
    ("Space", "keys", "hill.tree"),  # hill-ops opens the key tree on a click itself
]
APP_ACTIONS = {action for _, _, action in APP_KEYS}
SCRIPTS = ("sync", "scan")
"""The scripts of ~/projects that palace runs and reads, where the folder
has them: `:sync` and `:scan`, the Overview's lines from them, and the
list's ⏳, ⌛, 🤍 and ⚠. A folder without them is offered none of that."""
SCRIPT_SECONDS = 300
GO_START = 300
"""How long a session a go started has to start answering before go_next
stops waiting on it."""
ASKED_START = 60
"""How long the session a go asked from outside started has for its first
hook to name it, in seconds, before its answer says it failed (work/186;
made up: a session names itself within seconds of its pane's start)."""
"""How long `:sync` or `:scan` may run before palace gives up on it."""
STOP_GRACE = 1.5
"""How long a script palace stops has, after SIGTERM, before SIGKILL
(_run_stoppable): git removes its lock files on the first, not the second."""
SCRIPT_LINES = 12
SCRIPT_NOTICE = 20
"""How many of its lines, and for how many seconds, palace shows of what
`:sync` or `:scan` said."""
ITEM_STATUSES = ("open", "ready", "doing", "waiting", "running", "done", "dropped")
"""The statuses a work item can have (the README's What a work item is)."""
FINISHED = ("done", "dropped")
"""The statuses of an item whose conversation is over: once it's pushed,
palace wraps its session (NotesScreen.finished)."""
# For hill-ops's command line: name, arguments, what it does, and the choices for
# its argument where there's a fixed list.
COMMANDS = [
    ("new", "[TITLE]", "write a new note, in the folder under the cursor"),
    ("rename", "[TITLE]", "rename the selected note (links to it aren't updated)"),
    ("edit", "", "open the selected note in micro"),
    ("search", "[TEXT]", "show only notes whose titles contain TEXT; no TEXT shows all"),
    ("status", "[STATUS]", "show only work items in progress, or with STATUS (a status or a mark; hidden: the done items the list hides)",
     ["open", "ready", "waiting", "running", "doing", "done", "dropped", "due", "go", "dead", "after", "decide",
      "veto", "parked", "hidden"]),
    ("select", "ITEM", "select a note: its path in the folder, or a work item as PROJECT NNN"),
    ("set-status", "STATUS [ITEM]", "set the selected work item's status, or ITEM's, with since: today",
     list(ITEM_STATUSES)),
    ("work", "[ITEM]", "the selected work item's session in Claude's pane, or ITEM's: Claude starts on it"),
    ("replica", "", "show again the last replica report and digest read, every row, in the Overview"),
    ("go", "[ITEM|all]", "give the selected work item its go, or ITEM's, when it's your turn (due or go); all: "
     "every one homed on this machine, and the sessions parked here on items doing, in the ticked projects when "
     "some are, once you say yes. On the runner's "
     "machine a ready item gets go: today and the runner takes it; else it turns doing and its session starts here",
     ["all"]),
    ("resume", "all", "bring back the sessions a crash or hill-ops's end cut off (!), once you say yes, one at a time "
     "as :go all starts its sessions; each first checks what its turn left", ["all"]),
    ("sync", "", "run the folder's sync script with --pull: what's out of step, pulled, and the work items scanned"),
    ("scan", "", "run the folder's scan script: which waits are over, which jobs died"),
    ("map", "", "the links map, or back to the list"),
    ("home", "", "the map from the home note"),
    ("here", "", "the map from the selected note"),
    ("zoom", "", "only the ticked projects and those with a session, or them at the top (List → Zoom style), "
     "and back; with none ticked, the last ones worked on"),
    ("tick", "[PROJECT]", "tick the project under the cursor, or PROJECT, into the zoom, or out of it"),
    ("calendar", "", "hide or show the calendar"),
    ("preview", "", "hide or show the preview"),
    ("frontmatter", "", "hide or show the note's frontmatter above it in the preview (Preview → Frontmatter)"),
    ("full", "", "the preview at full width, and back"),
    ("settings", "[GROUP]", "the settings, on GROUP", ["list", "calendar", "preview", "sync", "palace"]),
    ("shell", "", "your shell, in the folder"),
    ("restart", "[all]", "restart the panes whose code changed, each once it's idle; all: hill-ops and everything in it",
     ["all"]),
    ("pause", "[this]", "wait for Claude's sessions, have each write its item back, park them and quit; "
     "the next start shows them to carry on. Again: stop pausing. this: the selected note's session alone, "
     "and palace stays up", ["this"]),
    ("quit", "", "quit palace; changed notes are committed and pushed"),
]
# For hill-ops's key tree, opened with Space: each command that has no key of
# its own, by letters. The status letters are the same under t and f.
_STATUS_KEYS = (("o", "open"), ("g", "ready"), ("d", "doing"), ("w", "waiting"), ("u", "running"),
                ("f", "done"), ("h", "dropped"))
TREE = [
    ("t", "set status", [(key, status, f"set-status {status}") for key, status in _STATUS_KEYS]),
    ("f", "show only", [
        ("p", "in progress", "status"),
        *[(key, status, f"status {status}") for key, status in _STATUS_KEYS],
        ("e", "due", "status due"),
        ("j", "dead", "status dead"),
        ("q", "decide", "status decide"),
    ]),
    ("w", "work on it", "work"),
    ("g", "give the go", [("g", "this item", "go"), ("a", "all here", "go all"), ("r", "resume cut off", "resume all")]),
    ("p", "pause its session", "pause this"),
    ("v", "view", [("z", "zoom", "zoom"), ("f", "frontmatter", "frontmatter"), ("r", "replica read", "replica")]),
    ("s", "sync, scan", [("s", "sync", "sync"), ("c", "scan", "scan")]),
    ("r", "restart", [("r", "changed panes", "restart"), ("a", "all", "restart all")]),
]
# For hill-ops's help: what each key does, part by part.
HELP = [
    ("List", [
        ("e", "open the note in micro, where Alt-c talks to Claude"),
        ("Ret", "open or close the folder"),
        ("n", "a new note, in the folder under the cursor"),
        ("r", "rename the note (links to it aren't updated)"),
        ("/", "search titles; Esc shows all notes again"),
        ("w", "only work items in progress, and back; Esc shows all notes again"),
        ("z", "zoom on the ticked projects and those with a session; with none ticked, tick the last ones "
              "worked on (List → Zoom on) first; z again shows the whole list"),
        ("t", "tick the project under the cursor into the zoom, or out of it, with those that count as one"),
        ("m", "the links map"),
        ("g", "the map from the selected note"),
        ("h", "the map from the home note"),
        ("click", "select, and open or close a folder, as Ret does; on a project's box, tick it (t)"),
    ]),
    ("Map", [
        ("Ret", "open or close a note's links"),
        ("→ ←", "open or close a note's links, or go up"),
        ("e", "open the note, or create one that doesn't exist yet"),
        ("click", "select, and open or close its links, as Ret does"),
        ("g", "the map from here, with who links to it at the top"),
        ("h", "back to the home note"),
        ("m", "back to the list, on the same note"),
    ]),
    ("Work items", [
        ("○ open", "pink, empty: soon ready, still without a plan"),
        ("▶ ready", "red: waits for your go"),
        ("□ waiting", "orange: waits on you, another item, a day or an event (⌛ says which)"),
        ("◐ running", "yellow, half way: waits for something to finish"),
        ("✚ to commit", "green: done, not committed"),
        ("↑ to push", "blue: committed, not pushed"),
        ("✓ done", "violet: all done"),
        ("◌ sample", "grey, with sample at the right: a sample, work/NNN-name-sample.md, made up to show the pattern; counted nowhere"),
        ("🕳️ title", "dropped: not on the way to done, so no colour of the rainbow"),
        ("*□ title", "before the title: the * of a session on it, then its status's glyph, in its colour"),
        ("*", "bold, Claude's pane has a session on it; orange: Claude asks you something there; on a folder: on a line inside it that's hidden or closed"),
        ("* (white)", "on the note a session on the project was started on, else its README, else its folder: Claude's pane has a session on the project"),
        ("=", "bold, in the *'s place: its session is parked (:pause, :restart all, or it ended with a next: to do); selecting it carries it on; it goes once its item is done or dropped and pushed"),
        ("!", "bold, in the *'s place: a crash or hill-ops's end cut its session off; selecting it carries it on; it goes once its item is done or dropped and pushed"),
        ("&", "bold, in the *'s place: the item's session: is live on this machine in a Claude palace didn't start (a desk session, a terminal's); dim while idle; a go is refused and its pane offers no session; on a folder: on a line inside it that's hidden or closed"),
        ("12m 2❓ 049⌛", "at the right border, each number left of its symbol, the hourglass last:"),
        ("12m", "how long that session has been idle, or asking"),
        ("N❓", "N decisions wait on you, in its Before section; none while ./scan says they're timed or parked"),
        ("⌛", "what it waits on, not over yet: a day (10-20⌛), an item (049⌛, …⌛ in another project), a count and its target (1/50⌛), or an event (⌛) (./scan)"),
        ("due⏳", "your turn: its wait is over, or something stopped that wants you; a click opens its session, and says why (./scan)"),
        ("go", "ready, and waiting for your go; a click opens its session, and says why; :go gives the go (./scan)"),
        ("decide N❓", "your turn: N open Decides in Before wait for your answer, in the ready red; a click opens its session (./scan)"),
        ("veto 15:45⌛", "its timed Decide is picked for you at that time, unless you rule or hold it first; a click opens its session, and *rule:* in its preview rules it now (./scan)"),
        ("pick⏳", "dim: a timed Decide is due, the runner's next pass ticks it, nothing for you (./scan)"),
        ("parked", "dim: its project is in maintenance, so it waits on nobody, its Decides included (./scan)"),
        ("run⏳", "dim: the runner takes it at its next pass, nothing for you (./scan)"),
        ("check⏳", "dim: ./checks reads it at the next sync, nothing for you (./scan)"),
        ("loop⏳", "dim: its loop takes it at the next firing of its timer, nothing for you (./scan)"),
        ("🤍", "the job it waits on died (./scan); a click shows why, from its host, and start again"),
        ("← 008", "a done item kept blue by the commits of another, none of them its own; the preview names the commits"),
        ("⚠", "on a project's folder: the folder's sync couldn't fetch or pull its repo"),
    ]),
    ("Calendar", [
        ("← →", "a week back or on"),
        ("↑ ↓", "a day back or on"),
        ("Ret or click", "the notes last changed that day"),
        ("Esc", "all notes again"),
        ("c", "hide or show the calendar"),
    ]),
    ("Preview", [
        ("↑ ↓", "scroll"),
        ("e", "open the note in micro"),
        ("f", "full width, and back; in its own pane beside palace, the whole window"),
        ("p", "hide or show the preview"),
        ("Ctrl-r", "in its pane beside palace, with a restart pending: restart it"),
    ]),
    ("Claude", [
        ("Ret", "start Claude Code on the note's session, with what you typed as your first question; "
                "from then on, Claude Code's own keys"),
        ("Ctrl-d", "before Claude starts: close the pane"),
    ]),
    ("Overview", [
        ("Ret or click", "in hill-ops's Overview: select the line's item; one that's your turn shows its session "
                         "and says why, the focus staying in the panel"),
        ("◆ replica", "replica's unread wake reports: picking it marks them read; a line under it selects its item and dims"),
    ]),
    ("palace", [
        (",", "the settings, on the part you're in, with Claude's tip under them"),
        ("?", "this help"),
        (":", "the command line"),
        ("Space", "the key tree, in hill-ops's strip: a letter for each command with no key of its own, "
                  "such as Space t d to set the item doing; the command line shows each one's keys"),
        ("!", "your shell, in the folder"),
        ("Tab", "the next pane, on to the preview's beside palace, and back"),
        (":restart pending", "in a pane's top line, with a restart pending: click it to run :restart"),
        ("⚠ stuck", "in palace's top line, a repo stuck on sync an hour or more: click it to merge origin in "
                    "and push, on its machine, once you say yes"),
        ("mouse", "move it over a pane to give that pane the focus, which makes it lighter; "
                  "a nudge doesn't take the focus back from where a key moved it"),
        ("q or Ctrl-q", "quit; changed notes are committed and pushed"),
        ("Alt-c", "ask Claude, on the line under the settings in hill-ops's strip, or back to it"),
    ]),
]


def _move_to(tree: Tree, node: TreeNode) -> None:
    """Move a tree's cursor to `node`. move_cursor goes by the node's line,
    which is -1 until the tree has laid out lines it was given since: then
    the cursor would land on the first line. Reading its last line lays
    them out."""
    if tree.last_line >= 0:
        tree.move_cursor(node)


def _shown_leaf(node: TreeNode, note: Note) -> TreeNode | None:
    """The list's leaf for `note` under `node`, if it shows: not inside a
    closed folder."""
    for child in node.children:
        if isinstance(child.data, Note) and child.data.relpath == note.relpath:
            return child
        if child.children and child.is_expanded and (found := _shown_leaf(child, note)) is not None:
            return found
    return None


def _pane(widget: Widget | None) -> Widget | None:
    """The part of the notes screen `widget` is in: the pane around it."""
    if widget is None:
        return None
    return next((node for node in widget.ancestors_with_self if node.has_class("pane")), None)


def _frontmatter(text: str, body: str) -> str:
    """A note's frontmatter as written, without its `---` lines, from its
    text and its body (parse's); "" for a note without any."""
    head = text[: len(text) - len(body)]
    return "\n".join(head.splitlines()[1:-1]).strip("\n") if head else ""


def _home_relative(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


PLACE = "place.json"
"""Where palace was, in state_home(), to start there again: the note or
folder under the cursor ("select"), and the map's root ("map") if it was
in the map. Inside hill-ops, palace-place.json in hill-ops's instance
($HILL_INSTANCE) is where this instance was, and PLACE where any was
last, for a new instance to start from."""
INSTANCE = "HILL_INSTANCE"
LABEL_PROJECTS = 3
"""How many projects label palace's instance in hill-ops's list (label.json):
the last ones selected in."""
RECENT_PROJECTS = 10
"""How many of the projects selected in this hill-ops instance palace keeps, for
`z` to tick (settings: List → Zoom on)."""
TICKED, UNTICKED = "☑", "☐"
TABS = {"app": "Notes", "view": "Preview", "claude": "Claude"}
"""What palace calls its tabs while hill-ops shows one pane at a time,
said in its hello: the list, the preview's pane and Claude's (work/127)."""
GUIDES, ONE_PANE_GUIDES = 4, 2
"""The list's guides, in cells a level: Textual's Tree's default, and
while one pane shows at a time its narrowest, for the titles (work/127)."""
TITLE_KEEPS = 12
"""While one pane shows at a time, how many cells of a line's title the
marks at its right leave it before they give way; past it the title is
cut with … (NotesTree.render_label, work/127)."""
"""The box on a project's line in the list: whether it's in the zoom."""


def _instance() -> Path | None:
    """hill-ops's instance folder, inside hill-ops."""
    return Path(env) if (env := os.environ.get(INSTANCE)) else None


def _place_files() -> list[Path]:
    """Where palace keeps its place, its instance's first."""
    instance = _instance()
    return ([instance / "palace-place.json"] if instance else []) + [state_home() / PLACE]


def _read_place() -> dict:
    for path in _place_files():
        try:
            place = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(place, dict):
            return place
    return {}


def instance_prefs(path: Path) -> JsonStore | OverlayStore:
    """palace's settings in `path`, with those its profile marks `instance`
    kept in hill-ops's instance (palace.json in it), as hill-ops keeps them."""
    store = JsonStore(path)
    if (instance := _instance()) is None:
        return store
    import tomllib

    profile = tomllib.loads(PROFILE.read_text())
    own = {
        tuple(s["key"]): s["default"]
        for g in profile.get("groups", []) for s in g.get("settings", []) if s.get("instance") is True
    }
    return OverlayStore(store, instance / f"{profile['app']}.json", own) if own else store


@functools.cache
def _setting_groups() -> dict[tuple[str, ...], str]:
    """Which group of palace's profile holds each setting, by its key."""
    import tomllib

    profile = tomllib.loads(PROFILE.read_text())
    return {tuple(s["key"]): g["id"] for g in profile.get("groups", []) for s in g.get("settings", [])}


def project_of(relpath: str | None, root: Path) -> str | None:
    """The top-level folder `relpath` is in, or is: its project, in
    ~/projects."""
    parts = Path(relpath).parts if relpath else ()
    if not parts or (len(parts) == 1 and not (root / parts[0]).is_dir()):
        return None
    return parts[0]


def one_project(a: str, b: str) -> bool:
    """Whether two projects count as one, by their names: the same but for
    their last `-part` (zinc-mcp, zinc-desk), or one is the other
    plus `-something` (atlas, atlas-overlay). parker's cards has a copy, with
    tick_groups', for the phone's Tick: tests/test_outside_readers.py holds
    them equal."""
    if a == b or a.startswith(b + "-") or b.startswith(a + "-"):
        return True
    return "-" in a and "-" in b and a.rpartition("-")[0] == b.rpartition("-")[0]


def zoom_groups(recent: list[str], projects: list[str], count: int) -> list[list[str]]:
    """What `z` zooms on: the first `count` of the `recent` projects still
    in `projects`, most recent first, each with the projects that count as
    one with it (one_project), which take no place of their own."""
    groups: list[list[str]] = []
    for project in recent:
        if len(groups) >= count:
            break
        if project not in projects or any(project in group for group in groups):
            continue
        groups.append([project, *(p for p in projects if p != project and one_project(p, project)
                                  and not any(p in group for group in groups))])
    return groups


def tick_groups(ticks: list[list[str]], project: str, projects: list[str]) -> list[list[str]]:
    """The ticks once `project` is ticked or unticked: its group goes, or
    comes in last, with the projects that count as one with it
    (one_project) and aren't ticked yet."""
    if any(project in group for group in ticks):
        return [group for group in ticks if project not in group]
    return [*ticks, [project, *(p for p in projects if p != project and one_project(p, project)
                                and not any(p in group for group in ticks))]]


def _groups(value: object) -> list[list[str]] | None:
    """`value` if it's a list of groups of projects, as the session keeps them."""
    if isinstance(value, list) and all(isinstance(g, list) and all(isinstance(p, str) for p in g) for g in value):
        return value
    return None


def _read_label() -> list[str]:
    if (instance := _instance()) is None:
        return []
    try:
        label = json.loads((instance / "label.json").read_text())
    except (OSError, ValueError):
        return []
    return [p for p in label if isinstance(p, str)] if isinstance(label, list) else []


SESSION_FILE = "palace-session.json"  # `zoom_on` is read outside hill: docs/state-files.md (work/190)


def _session_file() -> Path | None:
    """Where palace keeps what it did in this hill-ops instance: in its
    folder ($HILL_INSTANCE), which lasts as long as the instance, so the
    projects selected in it, whether `z` zoomed and the projects open in the
    zoom survive palace, hill-ops and the Mac restarting, and another
    instance never sees them. In hill-ops's folder for the session
    ($HILL_RUN) without an instance. The ticks aren't kept here but in
    TICKS_FILE, one set for the machine (work/188); a `ticks` left here
    from before 2026-12-07 only seeds that file, once."""
    if (instance := _instance()) is not None:
        return instance / SESSION_FILE
    return Path(run) / SESSION_FILE if (run := os.environ.get("HILL_RUN")) else None


def _read_session() -> dict:
    paths = [path] if (path := _session_file()) else []
    # Kept in hill-ops's folder for the session until 2026-10-08: read it
    # if the instance has none yet, so a hill running then keeps its zoom.
    if _instance() is not None and (run := os.environ.get("HILL_RUN")):
        paths.append(Path(run) / SESSION_FILE)
    for path in paths:
        try:
            session = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(session, dict):
            return session
    return {}


def _write_session(session: dict) -> None:
    if (path := _session_file()) is None:
        return
    try:
        new = path.with_name(f".{path.name}.{os.getpid()}")
        new.write_text(json.dumps(session))
        new.replace(path)
    except OSError:
        pass  # z zooms on what this palace saw, as outside hill-ops


TICKS_FILE = "ticks.json"
"""The projects ticked into the zoom, by group, in palace's state folder:
one set for the machine, which every palace on it reads and writes, so two
palaces at once, or one resumed on an older hill-ops instance, show the
same ticks (work/188). Read outside hill, and since parker work/035 written
there too (parker's cards: the phone's filter and its Tick): a move or a
change of shape goes with its reader and writer, docs/state-files.md
(work/190)."""


def _ticks_file() -> Path:
    return state_home() / TICKS_FILE


def _read_ticks() -> tuple[list[list[str]] | None, tuple | None]:
    """The ticks TICKS_FILE holds, None without the file (or one that
    isn't a list of groups), and its stamp, which changes with every write:
    a write replaces the file, so the stamp has its inode."""
    try:
        with _ticks_file().open() as f:
            stat = os.fstat(f.fileno())
            text = f.read()
    except OSError:
        return None, None
    try:
        ticks = _groups(json.loads(text))
    except ValueError:
        ticks = None
    return ticks, (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def _ticks_stamp() -> tuple | None:
    try:
        stat = _ticks_file().stat()
    except OSError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _write_ticks(ticks: list[list[str]]) -> tuple | None:
    """Write the ticks to TICKS_FILE, whole, by rename; its new stamp, or
    None if it couldn't be written (then the ticks last as long as this
    palace)."""
    path = _ticks_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_name(f".{path.name}.{os.getpid()}")
        new.write_text(json.dumps(ticks))
        new.replace(path)
    except OSError:
        return None
    return _ticks_stamp()


def _write_label(projects: list[str]) -> None:
    """Label hill-ops's instance with the projects, this session's first, then
    those it was labelled with before, for its list (hill-ops --resume)."""
    if (instance := _instance()) is None or not projects:
        return
    projects = [*projects, *(p for p in _read_label() if p not in projects)][:LABEL_PROJECTS]
    try:
        new = instance / f".label.json.{os.getpid()}"
        new.write_text(json.dumps(projects))
        new.replace(instance / "label.json")
    except OSError:
        pass


def scripts(root: Path) -> set[str]:
    """Which of SCRIPTS the folder has, where they can run."""
    return {name for name in SCRIPTS if os.access(root / name, os.X_OK)}


def offered(root: Path | None = None) -> tuple[list, list, list]:
    """COMMANDS, HELP and TREE for hill-ops, without what needs a script the
    folder doesn't have (SCRIPTS); all of them without a folder, as the
    reference gives them (hill.reference)."""
    missing = set() if root is None else set(SCRIPTS) - scripts(root)
    needs = {"due⏳": "scan", "go": "scan", "run⏳": "scan", "check⏳": "scan", "loop⏳": "scan", "⌛": "scan", "🤍": "scan", "⚠": "sync"}
    commands = [c for c in COMMANDS if c[0] not in missing]
    help = [(part, [(key, text) for key, text in keys if needs.get(key) not in missing]) for part, keys in HELP]
    tree = []
    for key, name, under in TREE:
        if isinstance(under, list):
            under = [entry for entry in under if entry[2] not in missing]
            if not under:
                continue
        tree.append((key, name, under))
    return commands, help, tree


def _work_scan() -> dict:
    """The state file ~/projects/scan writes ($XDG_STATE_HOME/work-scan.json,
    else ~/.local/state's), or {} without a scan."""
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    try:
        state = json.loads((folder / "work-scan.json").read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def runner_host(state: dict | None = None) -> str | None:
    """The machine ~/projects/runner runs on, as the scan names it
    (`runner_host`, work/087); None without one, where every go starts a
    session."""
    host = (_work_scan() if state is None else state).get("runner_host")
    return host if isinstance(host, str) and host else None


def read_work_scan(root: Path, state: dict | None = None) -> dict[Path, str]:
    """What ~/projects/scan last said of work items, by its file: "dead" for
    one whose job died, whoever's turn it reads (work/114); else, from its
    `turn`, "due" for one that's yours, the word
    of TURN_WORDS for a machine's, nothing for nobody's; but its `act` where
    an open Decide sets the turn, "decide",
    "veto" or "pick", and "parked" for one parked by its project's
    maintenance mode (desk work/184), say so instead (work/130). A scan
    without `turn`, a machine's not pulled yet, says "due" of one whose
    wait is over, as before. Its paths are from the folder it scans, `root`, where
    the script is. Nothing without a scan. `state` is the scan's file, when
    it has been read already."""
    state = _work_scan() if state is None else state
    marks: dict[Path, str] = {}
    for item in state.get("items") or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        job = item.get("job") if isinstance(item.get("job"), dict) else {}
        turn = item.get("turn") if isinstance(item.get("turn"), dict) else None
        if job.get("state") == "dead":
            mark = "dead"
        elif turn is None:  # a scan without `turn`
            mark = "due" if item.get("due") is True else None
        elif turn.get("parked"):
            mark = "parked"
        elif turn.get("act") in ACTS:
            mark = turn["act"]
        else:
            mark = TURN_WORDS.get(turn.get("who")) or ("due" if turn.get("who") == "pierre" else None)
        if mark:
            marks[(root / item["path"]).resolve()] = mark
    return marks


def read_work_turns(root: Path, state: dict | None = None) -> dict[Path, dict]:
    """The scan's `turn` of each work item (who, why, and from which
    machine's scan), by its file (`root` as in read_work_scan)."""
    state = _work_scan() if state is None else state
    return {(root / item["path"]).resolve(): item["turn"] for item in state.get("items") or []
            if isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("turn"), dict)}


def read_work_contracts(root: Path, state: dict | None = None) -> dict[Path, dict]:
    """The scan's `contract` of each work item not closed, what it hands a
    runner run (trigger, prompt, check, stop, each `{mark, why}`, and
    `missing`; desk work/190), by its file (`root` as in
    read_work_scan), for the preview's heading (work/132)."""
    state = _work_scan() if state is None else state
    return {(root / item["path"]).resolve(): item["contract"] for item in state.get("items") or []
            if isinstance(item, dict) and isinstance(item.get("path"), str)
            and isinstance(item.get("contract"), dict)}


def _run_stoppable(argv: list[str], cwd: Path, stop: threading.Event,
                  seconds: float = SCRIPT_SECONDS) -> tuple[str, bool] | None:
    """Run one of the folder's scripts off the screen's thread: what it said
    (its output and errors together) and whether it failed; None once `stop`
    is set, when palace quits or restarts (work item 109). The script runs
    in a session of its own, without palace's terminal for its input, so
    that palace can stop it with its children (git, ssh), which hold its
    output, and a prompt of theirs can't take palace's keys. Stopped, or
    past `seconds`, the whole group gets SIGTERM, then SIGKILL."""
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    except OSError as e:
        return str(e), True
    deadline = time.monotonic() + seconds
    while True:
        try:
            said, _ = proc.communicate(timeout=0.2)
            return said.strip(), proc.returncode != 0
        except subprocess.TimeoutExpired:
            pass
        if stop.is_set():
            _stop_group(proc)
            return None
        if time.monotonic() > deadline:
            _stop_group(proc)
            return f"{Path(argv[0]).name} timed out after {seconds:g} seconds", True


def _stop_group(proc: subprocess.Popen) -> None:
    """Stop a script _run_stoppable started, and its children: SIGTERM, up to
    STOP_GRACE, then SIGKILL. A child that left the group and keeps the
    output open is left to it, the pipe closed."""
    for sig, wait in ((signal.SIGTERM, STOP_GRACE), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.communicate(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            pass
    if proc.stdout is not None:
        proc.stdout.close()
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        pass
    return True


def rescan_sign(root: Path, state: dict) -> tuple | None:
    """Whether ~/projects/scan, in `root`, should run again before its file,
    `state`, is read (work item 066): a work item's file, or a pid file
    named by a job on the scan's host, changed since it last ran, or a job's
    pid it saw alive is gone. Then what changed, so that one change runs it
    once; None when nothing did, or without a scan to compare with."""
    try:
        scanned = datetime.fromisoformat(str(state.get("scanned")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    files = [*root.glob("*/work/*.md")]
    gone = []
    for item in state.get("items") or []:
        job = item.get("job") if isinstance(item, dict) and isinstance(item.get("job"), dict) else {}
        found = re.fullmatch(rf"{re.escape(str(state.get('host')))}:pid:(.+)", str(job.get("name") or ""))
        if not found:
            continue
        files.append(Path(os.path.expanduser(found[1])))
        pid = re.fullmatch(r"pid (\d+)", str(job.get("detail") or ""))
        if job.get("state") == "alive" and pid and not _pid_alive(int(pid[1])):
            gone.append(int(pid[1]))
    newest = 0.0
    for file in files:
        try:
            newest = max(newest, file.stat().st_mtime)
        except OSError:
            pass
    if newest < scanned and not gone:
        return None
    return newest, tuple(gone)


Wait = tuple[str, Any]
"""One thing a work item waits on (read_work_waits): ("day", "2026-10-20"),
or an instant as written; ("item", the other item's file); ("event", what
happens), for a manual wait; ("count", a _Count), for any other.
An item's wait is a fileMatches on its `^status: ` line (done, or done or
dropped)."""


class _Count(NamedTuple):
    """A count a work item waits on: the scan's echo, and its count and
    target when the scan says them (a scan from before hill work/075 doesn't)."""
    echo: str
    n: int | None = None
    gte: int | None = None

    def said(self) -> str | None:
        """*1/50*, for the ⌛; None for a target of 1, which says only that
        something has to happen once, or one the scan didn't say."""
        return f"{self.n}/{self.gte}" if self.n is not None and self.gte is not None and self.gte > 1 else None


def _atom_wait(atom: dict) -> Wait | None:
    """What one of the scan's atoms says an item waits on, or None when it
    holds nothing up: ripe, or unreadable (the scan reports those). A scan
    from before atoms said their kind gives a day by its echo."""
    state, echo = atom.get("state"), str(atom.get("echo") or "")
    if state not in ("ripening", "manual"):
        return None
    kind = atom.get("kind")
    if kind == "date" or kind is None and re.fullmatch(r"gate \S+", echo):
        return "day", str(atom.get("at") or echo.removeprefix("gate "))
    if state == "manual":
        return "event", str(atom.get("text") or echo.removeprefix("manual: "))
    if kind == "fileMatches" and str(atom.get("pattern", "")).startswith("^status: "):
        path = Path(os.path.expanduser(str(atom.get("path") or "")))
        if WORK_ITEM.search(path.as_posix()):
            return "item", path.resolve()
    n, gte = atom.get("n"), atom.get("gte")
    return "count", _Count(echo, *((n, gte) if isinstance(n, int) and isinstance(gte, int) else ()))


def read_work_waits(root: Path, state: dict | None = None) -> dict[Path, tuple[Wait, ...]]:
    """What each work item whose `after:` isn't over yet waits on, as
    ~/projects/scan last said, by its file (`root` as in read_work_scan):
    for `all:`, each atom that holds it up; for `any:`, the soonest day,
    else the first."""
    state = _work_scan() if state is None else state
    waits: dict[Path, tuple[Wait, ...]] = {}
    for item in state.get("items") or []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or item.get("due") is True:
            continue
        after = item.get("after") if isinstance(item.get("after"), dict) else {}
        found = [w for a in after.get("atoms") or [] if isinstance(a, dict) and (w := _atom_wait(a))]
        if found and after.get("mode") == "any":
            days = sorted(str(value) for kind, value in found if kind == "day")
            found = [("day", days[0])] if days else found[:1]
        if found:
            waits[(root / item["path"]).resolve()] = tuple(found)
    return waits


def _wait_day(at: str, short: bool = False) -> str:
    """A day or instant a work item waits until, as palace shows it: the
    day, an instant in local time; `short`, without the year (10-20)."""
    try:
        when = datetime.fromisoformat(at.replace("Z", "+00:00"))
    except ValueError:
        return at
    if "T" not in at:
        return f"{when:%m-%d}" if short else at
    when = when.astimezone()
    return f"{when:%m-%d %H:%M}" if short else f"{when:%Y-%m-%d %H:%M}"


SYNC_LATE = timedelta(hours=1)
STUCK_SHOWN = 2
"""The stuck repos the top line names, most ticks first; past them, how many more (work/169)."""
"""How old ~/projects/sync's state file gets before the Overview warns:
its timer runs every 15 minutes, so a few missed runs."""


def _version(checkout: Path = Path(__file__).resolve().parents[2]) -> str | None:
    """palace's version for its hello, which hill-ops's event log keeps, so
    the usability audit can split a count where palace changed (work/085):
    `git describe --always --dirty` of its checkout, else the installed
    package's version."""
    try:
        done = subprocess.run(["git", "-C", str(checkout), "describe", "--always", "--dirty"],
                              capture_output=True, text=True, timeout=5)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        return importlib.metadata.version("hill")
    except importlib.metadata.PackageNotFoundError:
        return None


def read_sync(now: datetime | None = None) -> dict:
    """What ~/projects/sync's last --fetch or --pull run couldn't do, from
    the state file it writes ($XDG_STATE_HOME/projects-sync.json, else
    ~/.local/state's): "stuck", (repo, note) for each repo it couldn't
    fetch or pull; "chips", a stuck.Chip for each repo stuck STUCK_TICKS
    ticks or more on either machine (work/169); and "late", when it ran
    and where, once that's longer ago than SYNC_LATE. Nothing without a
    file."""
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    try:
        state = json.loads((folder / "projects-sync.json").read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(state, dict):
        return {}
    stuck = [(str(row.get("repo")), str(row.get("note"))) for row in state.get("stuck") or [] if isinstance(row, dict)]
    chips = stuck_chips(state.get("stuck") if isinstance(state.get("stuck"), list) else [])
    host = f" on {state['host']}" if isinstance(state.get("host"), str) else ""
    try:
        synced = datetime.fromisoformat(str(state.get("synced")).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return {"stuck": stuck, "chips": chips, "late": f"never{host}"}
    late = None
    if (now or datetime.now().astimezone()) - synced > SYNC_LATE:
        day = "" if synced.date() == date.today() else f"{synced:%Y-%m-%d} "
        late = f"{day}{synced:%H:%M}{host}"
    return {"stuck": stuck, "chips": chips, "late": late, "when": f"{synced:%H:%M}{host}"}


def read_mirrors() -> dict[Path, str]:
    """The projects this machine keeps as mirrors, worked on another machine
    only, from ~/projects/sync's state file (its "mirrors": each folder and
    the machine it's worked on). Nothing without a file, or from a sync too
    old to write them."""
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    try:
        state = json.loads((folder / "projects-sync.json").read_text())
    except (OSError, ValueError):
        return {}
    mirrors = state.get("mirrors") if isinstance(state, dict) else None
    if not isinstance(mirrors, dict):
        return {}
    return {Path(path): host for path, host in mirrors.items() if isinstance(host, str) and host}


REPLICA = ":replica"
"""The id of the Overview's heading of replica's unread wake reports
(work/126): no note's, as GO_ALL. Its rows are REPLICA_ROW and their
place, never text from a report."""
REPLICA_ROW = "replica:"
REPLICA_SHOWN = 8
"""How many rows the replica group shows; the rest are counted in its
heading's help."""
REPLICA_FILES = ("reports.jsonl", "reports-*.jsonl")
"""replica's reports, in $XDG_STATE_HOME/replica (else ~/.local/state's):
its own on its machine, else the copy sync makes on another,
`reports-<machine>.jsonl`, whichever is there first (work/087)."""
REPLICA_KINDS = ("items", "dead", "done", "stuck", "decides")
"""A report's rows the group shows, in this order within a report; `left`
and `answered` are what you just did, so it leaves them out, as wake does."""
DIGEST = ":replica-digest"
"""The id of the heading of replica's newest unread digest (work/131), the
standing view of what could close, what's stalled and what's yours: no
note's, as REPLICA. Its rows are DIGEST_ROW and their place."""
DIGEST_ROW = "digest:"
DIGEST_LISTS = {"close": " ◎ ", "stalled": " ⏸ ", "diminishing": " ↘ ", "pierre": "", "next": " → "}
"""A digest's lists the group shows as rows, in this order, with their
marks; `next` from the report's own `next` field (replica 025). `pierre`,
your turn, has none of its own: its rows start and end as the list draws
the item (NotesScreen.turn_row, work/189). `handoff` is counted in the
heading only: its items are in another list already."""
DIGEST_RESET = f"{DIGEST_ROW}reset:"
"""The ids of a digest's reset rows (work/158), first in its group, by
place: a held limit reset to press or plan, from the digest's `reset`
field (replica 036), no item's."""
DIGEST_SHARE = 3
"""How many rows each of a digest's lists draws, `next` aside, which draws
REPLICA_SHOWN (work/139): every list reaches the screen, and a short list's
spare share stays unused."""
OVERVIEW_GROUPS = ("sessions", "sync", "replica", "replica digest", "your go", "items", "other projects", "later")
"""The Overview's groups, top to bottom, each named in the separator above
it (work/131): `other projects` only zoomed with List → Zoom style top."""
DECIDE_CUT = 72
"""How much of a Decide line its row shows; the whole line is in its help."""


DESK_FILES = ("desk.json", "desk-*.json")
"""replica's desk queue (replica 027), beside its reports: its own on its
machine, else the copy sync makes on another, `desk-<machine>.json`,
whichever is there first (work/141)."""


DESK_MARK = "◇"
"""After the count of a desk's rows, at the right of its line, while its
brief is unread (work/141)."""
_desks: dict[Path, tuple[int, dict]] = {}


def read_desk() -> dict:
    """replica's desk.json (DESK_FILES): `{at, brief, projects: {<p>: {rows,
    log}}}`. Nothing for no file, or one that isn't a JSON object. Read
    again only when the file changes, as the list asks at every draw."""
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "replica"
    for path in (found for pattern in DESK_FILES for found in sorted(folder.glob(pattern))):
        try:
            stamp = path.stat().st_mtime_ns
            if (cached := _desks.get(path)) is not None and cached[0] == stamp:
                return cached[1]
            desk = json.loads(path.read_text())
        except (OSError, ValueError):
            return {}
        desk = desk if isinstance(desk, dict) else {}
        _desks[path] = (stamp, desk)
        return desk
    return {}


def read_replica() -> list[dict]:
    """replica's wake reports (REPLICA_FILES), oldest first: each a row
    with an `id`. Bad lines are skipped; nothing without a file."""
    folder = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "replica"
    for path in (found for pattern in REPLICA_FILES for found in sorted(folder.glob(pattern))):
        try:
            text = path.read_text()
        except OSError:
            continue
        reports = []
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                reports.append(row)
        return reports
    return []


def _replica_state() -> Path:
    return state_home() / "replica.json"


def _is_digest(report: dict) -> bool:
    return report.get("kind") == "digest"


def _read_replica_state() -> dict:
    try:
        state = json.loads(_replica_state().read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def unread_replica(reports: list[dict]) -> list[dict]:
    """The change reports after the last one read, then the newest digest
    after the last digest read (palace's replica.json, one per machine:
    `read`, and `digest`, which `read` stands for until a digest is read,
    work/131). On the first run, with no state, every report so far counts
    as read, so the backlog never replays."""
    if not reports:
        return []
    state = _read_replica_state()
    read = state.get("read")
    if not isinstance(read, str):
        _write_replica_read(read=max(report["id"] for report in reports))
        return []
    seen = state.get("digest") if isinstance(state.get("digest"), str) else read
    digests = [report for report in reports if _is_digest(report) and report["id"] > seen]
    return [report for report in reports if not _is_digest(report) and report["id"] > read] + digests[-1:]


_REPLICA_WRITE = threading.Lock()
"""One write of replica.json at a time: the heading picks of both groups
write from worker threads, and two at once lost a mark or left the file
half written (work/171)."""


def _write_replica_read(**marks: str) -> None:
    """Write palace's replica.json with `marks` (read, digest) over what it
    holds; a `read` written where no `digest` is yet keeps the old `read` as
    the digest's, so reading the reports never reads a digest."""
    path = _replica_state()
    with _REPLICA_WRITE:
        state = _read_replica_state()
        if "read" in marks and isinstance(state.get("read"), str) and "digest" not in state:
            state["digest"] = state["read"]
        state.update(marks)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
            new.write_text(json.dumps(state))
            new.replace(path)
        except OSError:
            pass  # shown again next time


def mark_replica_read(reports: list[dict], how: str, root: Path,
                      shown: dict[str, list[str]] | None = None, mark: bool = True) -> None:
    """Mark `reports` read: palace's state takes the newest change report
    as `read` and the newest digest as `digest`, and each adds its row to
    the folder's goes/<host>.jsonl (record_read), `how` heading or row,
    with `shown`, by report id, the keys of its rows the Overview drew
    (work/137): none for a report none of whose rows showed. Without
    `mark`, only the rows: a row's pick leaves the group unread (work/171),
    and replica's harvest reads a row as what was shown, not as a read."""
    if not reports:
        return
    marks = {}
    for key, kind in (("read", False), ("digest", True)):
        if ids := [report["id"] for report in reports if _is_digest(report) == kind]:
            marks[key] = max(ids)
    if mark:
        _write_replica_read(**marks)
    for report in reports:
        try:
            record_read(root, report["id"], how, this_host(),
                        rows=None if shown is None else shown.get(report["id"], []))
        except OSError:
            pass


def _reset_row(row) -> tuple[bool, str, str] | None:
    """A digest's `reset` row (replica wake's docstring, Reset) as (due,
    its row's words, its help's), the help in the words of wake's
    reset_md(); None for a row that isn't one, skipped (work/158)."""
    if not isinstance(row, dict) or not isinstance(reset := row.get("reset"), str):
        return None
    num = lambda key: value if isinstance(value := row.get(key), (int, float)) and not isinstance(value, bool) else None
    pct, reading = num("pct"), row.get("reading") if isinstance(row.get("reading"), str) else "?"
    if row.get("kind") == "plan" and row.get("phase") in ("before", "due") and isinstance(row.get("at"), str):
        at = row["at"][:16] + "Z"
        if row["phase"] == "due":
            back = f", it gives back ~{num('giveback'):.0f} points of the week" if num("giveback") is not None else ""
            return (True, f"PRESS the {reset} reset now: Fable {pct or 0:.0f}% · planned {at}",
                    f"PRESS the {reset} reset now (claude.ai/settings/usage, Limit resets): Fable {pct or 0:.0f}% "
                    f"used at the reading of {reading}{back}; planned for {at}; then `budget.py log-reset {reset}`.")
        behind = row.get("behind")
        pace = ("pace unknown" if not isinstance(behind, bool) else "BEHIND" if behind else "on pace")
        verdict = ("pace unknown (no measured burn)" if not isinstance(behind, bool) else
                   "BEHIND: Fable is the pick until it catches up" if behind else "on pace")
        h = num("h") or 0
        return (False, f"{reset} planned {at}, in {h:.0f} h: Fable {pct or 0:.0f}%, {pace}",
                f"the {reset} reset is planned for {at}, in {h:.0f} h: Fable {pct or 0:.0f}% at the reading of "
                f"{reading}, {verdict}.")
    n, days, expires = num("n"), num("days"), row.get("expires")  # whole, as reset_md()'s %d
    if row.get("kind") != "held" or n is None or days is None or not isinstance(expires, str):
        return None
    n, days = int(n), int(days)
    how = ("plan its press with `budget.py plan-reset fable`" if reset == "fable" else
           f"press it on claude.ai/settings/usage, Limit resets, then `budget.py log-reset {reset}`; when is "
           "your call (plan-reset takes fable only)")
    pool = f" The all-models pool: {pct:.0f}% at the reading of {reading}." if pct is not None else ""
    return (False, f"{reset} ({n} held) expires {expires[:10]}, in {days} d: unused, it is lost"
                   + (f" · pool {pct:.0f}%" if pct is not None else ""),
            f"the {reset} reset ({n} held) expires {expires}, in {days} d: unused, it is lost. "
            f"{how[0].upper() + how[1:]}.{pool}")


def _replica_when(report: dict) -> str:
    """When a report was written, as HH:MM here: its `at`, else its id's
    r-YYYYMMDDTHHMMSSZ."""
    for value, pattern in ((report.get("at"), None), (report.get("id"), "r-%Y%m%dT%H%M%SZ")):
        try:
            when = datetime.strptime(value, pattern).replace(tzinfo=timezone.utc) if pattern else \
                datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        return f"{when.astimezone():%H:%M}"
    return ""


def _replica_entry(entry: Any) -> tuple[str, str] | None:
    """A report row's path (or repo) and its words: its why, Decide line,
    detail or note, whichever it has."""
    if isinstance(entry, str):
        return entry, ""
    if not isinstance(entry, dict):
        return None
    path = next((entry[key] for key in ("path", "repo", "item") if isinstance(entry.get(key), str)), None)
    if path is None:
        return None
    words = next((entry[key] for key in ("why", "line", "detail", "note", "text") if isinstance(entry.get(key), str)), "")
    return path, words


def _replica_name(path: str) -> str:
    """A work item's path as the Overview names it, `hill 126`; any other
    path as it is."""
    if (match := re.match(r"^(.+)/work/(\d+)[^/]*\.md$", path)):
        return f"{match.group(1)} {match.group(2)}"
    return path


def _overview_where(scan: bool) -> str:
    """What the Overview's lines are, and, where the folder has a scan
    script, when ~/projects/scan last looked which are due, and where."""
    where = "Work items that want something, then those in progress"
    if not scan:
        return where
    state = _work_scan()
    try:
        scanned = datetime.fromisoformat(str(state.get("scanned")).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return f"{where}; no scan yet"
    day = "" if scanned.date() == date.today() else f"{scanned:%Y-%m-%d} "
    host = f" on {state['host']}" if isinstance(state.get("host"), str) else ""
    return f"{where}; last scan {day}{scanned:%H:%M}{host}"


def _write_place(place: dict) -> None:
    for path in _place_files():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = path.with_name(f".{path.name}.{os.getpid()}")
            new.write_text(json.dumps(place))
            new.replace(path)
        except OSError:
            pass  # palace starts on the first note next time, as before


# How often palace looks whether the vault changed outside it: each look
# stats every folder and note, about 2.5 ms on ~/projects (work item 060).
POLL_SECONDS = 2.0

# How often palace looks how far done work items have got in git: a commit
# or a push changes no note, so the vault's stamp doesn't see it.
GIT_POLL_SECONDS = 3.0

# How often palace reads how Claude's sessions stand (claude.read_states),
# and how long a note must stay selected for Claude's pane to follow it, so
# holding ↓ doesn't start a program for every note on the way.
CLAUDE_SECONDS = 1.0
DESK_NOTE_WITHIN = 60.0
"""How soon after `claude` starts on a project palace takes the note
selected as the one it was started on: a palace started later doesn't
take whatever note is selected then."""
PARK_AFTER = 50
"""Palace → Park idle sessions after's default, in minutes: the prompt
cache's hour, less a margin, so that a session parks once its cache
can't help any more."""
STAR = "*"
"""The mark of a session in Claude's pane, before the dot in the list and
the Overview, and after a folder's arrow: bold, as PAUSED and CUT are.
ASCII, one cell, so it grows with the font as the letters do: a one-cell
symbol such as ✦ or ⏸ came from a fallback font squeezed into its cell,
smaller than the two-cell emoji beside it (work/116)."""
PAUSED = "="
"""The mark, in STAR's column of the list and the Overview, of a work
item whose session `:pause` parked; the Overview gives it a session on a
project too."""
CUT = "!"
"""PAUSED's like for a session a crash cut off (PalaceApp.keep_record)."""
APART = "&"
"""The mark, in STAR's column, of a work item whose `session:` is live on
this machine in a program palace didn't start (a desk session, a
terminal's; desk work/206): as the shell's &, a job running
apart from you. Not STAR, which says the session is in Claude's pane, a
key away. Bold, dim while that session is idle, bright while busy; under
STAR, over PAUSED and CUT."""
PAUSE_ASKS_AFTER = 30
"""Palace → Pause asks after's default, in minutes."""
PAUSE_STOP_WAIT = 2.0
"""How long `:pause` gives a session it stopped (Escape) to drop its
turn, in seconds, before it types PAUSE_CUT."""
CLAUDE_AFTER = 0.3
# How long `:work` waits for a session's program to say which pane it runs
# in, as tries of so many seconds.
WORK_TRIES = 25
WORK_WAIT = 0.2

# A work item's mark in the list and its colour, in a dark theme and a light
# one: a rainbow, from soon ready to all done. The first four are its
# `status:`; a done item's comes from git (done_states). Folders count those
# in FOLDER_MARKS, still in progress. Each light shade is its hue darkened
# until it reads at 4.5:1 on textual-light's darkest background for words, a
# chip (#C1C1C1), so on the list and the preview too (work/170); the glyphs
# carry the status where two shades come close (work/162).
MARKS = {
    "open": ("#f783ac", "#961e48"),  # pink: soon ready, still without a plan
    "ready": ("#ff6b6b", "#9d1818"),  # red: waits for your go
    "waiting": ("#ffa94d", "#893507"),  # orange: waits on you, an item, a day or an event
    "running": ("#ffd43b", "#754400"),  # yellow: waits for something to finish
    "to commit": ("#69db7c", "#1b5b27"),  # green: done, not committed
    "to push": ("#4dabf7", "#12518c"),  # blue: committed, not pushed
    "done": ("#b197fc", "#4e1ce2"),  # violet: all done
}
_LIGHT_TO_DARK = {light.lower(): dark for dark, light in MARKS.values()}
"""Each mark's light shade to its dark one, for the focused list's cursor
line in a light theme, which is dark blue (_dark_marks)."""


def _dark_marks(text: Text) -> None:
    """On the cursor line of a focused list in a light theme, dark blue
    ($block-cursor-background), each mark's light shade gives way to its dark
    one, which reads there (work/170, Pierre's ruling)."""
    spans = []
    for span in text.spans:
        style = span.style
        if isinstance(style, str):
            style = " ".join(_LIGHT_TO_DARK.get(word.lower(), word) for word in style.split())
        elif (isinstance(style, Style) and style.color is not None and style.color.triplet is not None
              and (dark := _LIGHT_TO_DARK.get(style.color.triplet.hex.lower())) is not None):
            style = style + Style(color=dark)
        spans.append(Span(span.start, span.end, style))
    text.spans = spans
GLYPHS = {
    "open": "○",  # empty: no plan yet
    "ready": "▶",  # waits for your go
    "waiting": "□",  # waits on you, an item, a day or an event
    "running": "◐",  # half way: waits for something to finish
    "to commit": "✚",
    "to push": "↑",
    "done": "✓",
}
"""Each mark's glyph, drawn in its colour wherever palace shows a status:
the shape says what it waits on, so a status reads without its colour too,
and no two share an outline (work/162). One cell wide, text not emoji.
Waiting isn't ◇, which is the digest's line and DESK_MARK."""
SAMPLE_GLYPH = "◌"
"""A sample's mark, grey (_is_sample)."""
FOLDER_MARKS = ("open", "ready", "waiting", "running", "to commit", "to push")
# What `:status` can show, besides the marks: statuses without one.
SCAN_MARKS = {"due": "⏳", "dead": "🤍"}
"""What ~/projects/scan says of a work item that wants you, after its status
mark: it's your turn, or the job it waits on died (which is your turn too,
so only the skull shows)."""
TURN_WORDS = {"runner": "run", "checks": "check", "loop": "loop"}
"""The word of a dim *run⏳*, for an item whose turn (read_work_scan) is a
machine's, by who: it wants nothing of you, so a folder doesn't count it,
`:status` has no such status, and a closed session doesn't hand on to it."""
MACHINE_GLASS = "⏳"
ACTS = ("decide", "veto", "pick")
"""What the scan's `turn.act` says an item wants,
each its own mark (work/130): *decide N❓*, an open Decide yours to
answer; *veto 15:45⌛*, timed Decides picked for you at that instant
unless you rule or hold one first, nobody's turn till then; *pick⏳*, dim,
one due, which the runner's pass ticks."""
HIDE_DECIDES = ("veto", "pick", "parked")
"""The scan's marks under which an item's Decide lines aren't yours to
answer now, so no ❓ counts them (decisions_of): timed (veto, pick), or
parked by the project's maintenance mode."""
GO_ALL = ":go all"
"""The id of the Overview's heading of the items waiting on your go
(go_summary, work/119): no note's, so a pick runs `:go all` and its
cursor selects nothing."""
WAITS = "⌛"
"""After a work item's status mark, while the scan says its `after:` isn't
over: what it waits on (read_work_waits), at most WAITS_SHOWN of them, a
day as 10-20, an item as its number (… in another project), a count as
1/50 (nothing when its target is 1), nothing for an event."""
WAITS_SHOWN = 3
PUSHED_BY = "← "
"""After a done item's "to push", when no commit that keeps it blue is its
own: the items whose commits they are (push_by), at most PUSHED_BY_SHOWN,
each as its number (… in another project)."""
PUSHED_BY_SHOWN = 2
DROPPED = "\U0001F573️"
"""A dropped work item's mark, a hole, in the text's own colour: it isn't
on the way to done, so it has no place in the rainbow."""
DECIDE = "❓"
"""After a work item's status mark: how many decisions wait on you, its
unticked `- [ ] Decide:` lines in Before (`:status decide` shows those)."""
SESSION = ("#ffffff", "")
"""The mark of a session on a project, rather than a work item: a white STAR,
in a dark theme, the text's own colour in a light one, where white
wouldn't show. White isn't a status's colour, so it can't be read as one."""
SOON_COLD = 15 * 60
"""How long before a session's prompt cache goes cold its timer turns
orange (*answer soon*), or a quarter of the cache's life when that's
shorter, as the 5 minutes of overage."""
COLD = "❄"
"""Before the timer of a session whose prompt cache has gone cold: answering
it costs the whole conversation again, uncached."""
STATUSES = (*MARKS, "doing", "dropped", *SCAN_MARKS, "go", "after", "decide", "veto", "parked", "hidden")
"""What `:status` shows: a mark or a status, or `hidden`, the done items
List → Hide done items hides (work/165)."""
WORK_ITEM = re.compile(r"(?:^|/)work/(\d+)-[^/]+(?<!-sample)\.md$")
DESK = re.compile(r"^([^/]+)/work/README\.md$")
"""A project's work/README.md, its desk (work/141): first in its work/
folder, labelled desk, the note its session's STAR goes on unless it started on
another, and its preview shows replica's rows for the project."""


def _is_desk(note: Note) -> bool:
    return bool(DESK.match(note.relpath))
"""A work item's path in the vault: <project>/work/NNN-name.md, but for a
sample (SAMPLE)."""
SAMPLE = re.compile(r"(?:^|/)work/\d+-[^/]+-sample\.md$")
"""A sample work item's path, <project>/work/NNN-name-sample.md: one made
up to show the pattern, which palace shows grey, after *sample*, counts
nowhere and gives no session of its own."""


def _since_text(seconds: float) -> str:
    """How long, in the shortest form: 45s, 12m, 3h, 2d."""
    seconds = max(0, int(seconds))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def _minutes_text(seconds: float) -> str:
    """How long, as _since_text has it, but in whole minutes, at least 1m:
    the Overview's timers, which change once a minute."""
    return _since_text(max(60, seconds - seconds % 60))


def _session_key(what: Note | str) -> str:
    """The key of the session on an Overview line's work item (its path)
    or project (the key itself)."""
    return str(what.path) if isinstance(what, Note) else what


def _parked(entry: dict) -> bool:
    """Whether an entry of the record is a session to carry on, one :pause
    parked or a crash cut off, rather than one running."""
    return bool(entry.get("paused") or entry.get("cut"))


def _cache_look(cold: tuple[float, float] | None, now: float) -> str:
    """How a session's prompt cache stands, from claude.cold_at's (when it
    goes cold, its life): "warm", "soon" (within SOON_COLD of going cold)
    or "cold"; "warm" when it isn't known."""
    if cold is None:
        return "warm"
    left = cold[0] - now
    return "cold" if left <= 0 else "soon" if left <= min(SOON_COLD, cold[1] / 4) else "warm"


def _work_notes(notes: list[Note]) -> list[Note]:
    """The notes, with a status, its `since:` and decisions kept only on
    work items (WORK_ITEM) and samples (SAMPLE): another note's `status:`
    is another schema's field, such as atlas's maturity of a pattern, not
    work."""
    return [note if WORK_ITEM.search(note.relpath) or SAMPLE.search(note.relpath)
            else replace(note, status="", since=None, decisions=0) for note in notes]


def _is_sample(note: Note) -> bool:
    return bool(SAMPLE.search(note.relpath))


_ITEM_NUMBER = re.compile(r"^(?P<work>(?:.*/)?work)/(?P<number>\d+)-[^/]*\.md$")
_ITEM_FOLDER = re.compile(r"^(?P<folder>(?:.*?/)?work/\d+)/")  # the outermost work/NNN/


def _without_hidden_folders(shown: list[Note], before: list[Note]) -> list[Note]:
    """`shown` less the notes in an item's attachments folder, `work/NNN/`
    or below it, once Hide done items hid every item `work/NNN-*.md` of
    `before` (two can share a number): the folder goes with its item. A
    folder with no item of its number stays."""
    def numbers(notes: list[Note]) -> set[str]:
        return {f"{m['work']}/{m['number']}" for n in notes if (m := _ITEM_NUMBER.match(n.relpath))}
    gone = numbers(before) - numbers(shown)
    if not gone:
        return shown
    return [n for n in shown if not ((m := _ITEM_FOLDER.match(n.relpath)) and m["folder"] in gone)]
OVERVIEW = {
    "asks": "Claude asks you something in its session",
    "dead": "the job it waits on died",
    "due": "your turn",
    "waiting": "waits for your answer",
    "ready": "waits for your go",
    "veto": "yours to rule or hold before its instant, else picked for you",
    "running": "waits for something to finish",
    "machine": "a machine takes it next",
    "live": "Claude has a session on it",
    "cut": "a crash or hill-ops's end cut its session off: selecting it carries it on",
    "paused": "its session is parked: selecting it carries it on",
    "doing": "in progress",
    "open": "open, without a plan yet",
    "after": "waits on something not over yet",
}
"""Why a work item is in the Overview, in hill-ops's panel, most pressing first."""


def _help(*parts) -> list[list[str]]:
    """An Overview line's help as `[text, style]` spans, as its text is sent:
    its parts a line break apart, each a row beside Claude (work/185). A part
    is a string, plain, or a list of spans; an empty one is left out."""
    spans: list[list[str]] = []
    for part in parts:
        part = [[part, ""]] if isinstance(part, str) else [list(span) for span in part]
        if not any(span[0] for span in part):
            continue
        if spans:
            spans.append(["\n", ""])
        spans += part
    return spans


def _bold(text: str) -> list[list[str]]:
    """A part of a help in bold: what to read first (work/185)."""
    return [[text, "bold"]]


def _standing(standing: str, words: str | None) -> list:
    """The parts of an item's or a session's standing: its first sentence in
    bold, what follows a colon in it on a row of its own, then each of
    `words`' sentences and `;` clauses on a row (work/185)."""
    lead, _, rest = standing.partition(": ")
    rows = [_bold(lead.rstrip(".") + ".")] + ([rest[0].upper() + rest[1:].rstrip(".") + "."] if rest else [])
    for n, clause in enumerate(str(words or "").split("; ")):
        for sentence in clause.split(". "):
            if sentence := sentence.strip().rstrip("."):
                rows.append((sentence[0].upper() + sentence[1:] if n else sentence) + ".")
    return rows
QUIET = ("doing", "open", "after")
"""The reasons that want nothing yet: their lines go below a rule, after
the pressing ones, what you might pick up next, then what waits on a day,
an item or an event (a `waiting` item with no decision for you)."""
TOP_TIERS = (("session",), ("asks", "dead", "due", "waiting", "ready"), ("cut", "paused"), ("doing", "open"))
"""The Overview's lines that want you, in the order a closed session hands
the selection on (NotesScreen.select_top): a session waiting on you, an
item that asks something of you, a session to carry on, then one to pick
up; `running`, `machine`, `live` (at work) and `after` wait on something
else."""
# How many days an item stays in the list once all done or dropped
# (settings: List → Hide done items); None keeps it.
HIDE_DONE = {"never": None, "now": 0, "day": 1, "week": 7, "month": 30}
ZOOM_SEPARATOR = "────────"
"""The line between the zoomed projects and the rest (List → Zoom style: at
the top). The list draws it across its whole width (NotesTree.render_label);
this is its label."""


class NotesTree(Tree[Note | None]):
    """The notes list. Ret and a click do the same: select, and open or
    close a folder; `e` edits, so moving around never opens micro. Space
    is the key tree's, not Tree's other way to open a folder."""

    BINDINGS = [Binding("space", "app.tree", show=False)]
    COMPONENT_CLASSES = {"notes-tree--mark-hover"}
    DEFAULT_CSS = """
    NotesTree > .notes-tree--mark-hover { text-style: reverse; }
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.timed: set[TreeNode] = set()
        """The nodes that show a session's timer, redrawn every second."""
        self.click_from: TreeNode | None = None
        """The cursor's node before the last click on a line, until the
        select it makes is handled (NotesScreen.note_selected)."""
        self.mark_hover: tuple[TreeNode, str] | None = None
        """The folder's arrow ("toggle") or project's box ("tick") under the
        mouse, drawn highlighted so it's easier to aim at."""

    def on_mouse_move(self, event: events.MouseMove) -> None:
        meta = event.style.meta
        node = self._get_node(meta.get("line", -1))
        mark = "toggle" if meta.get("toggle") else "tick" if "tick" in meta else None
        self._hover_mark((node, mark) if node is not None and mark else None)

    def on_leave(self, event: events.Leave) -> None:
        self._hover_mark(None)

    def _hover_mark(self, hover: tuple[TreeNode, str] | None) -> None:
        if hover == self.mark_hover:
            return
        for node in {pair[0] for pair in (self.mark_hover, hover) if pair}:
            if self._tree_nodes.get(node.id) is node:
                node.refresh()
        self.mark_hover = hover

    def render_label(self, node: TreeNode, base_style: Style, style: Style) -> Text:
        """As Tree draws it, but the cursor's style goes under the label's
        own colours rather than over them, so a work item's mark keeps its
        colour on the line under the cursor; in a light theme, where that
        line is dark blue while the list has the focus, its dark shade
        (_dark_marks). Before a note's title go two
        columns, its session's STAR and its dot (NotesScreen.line_left); a
        folder's STAR takes the space after its arrow. At the right, ending at
        the border, go the line's marks, packed, those that don't fit after
        the title left out (NotesScreen.line_marks). The zoom's separator is
        a rule across the list's whole width, in the text's own colour, so
        it reads as a line and not as a gap."""
        if node.data is None and str(node.label) == ZOOM_SEPARATOR:
            width = self.scrollable_content_region.width - self._guide_width(node)
            text = Text(ZOOM_SEPARATOR[0] * max(width, len(ZOOM_SEPARATOR)))
            text.stylize_before(style)
            return text
        text = self._label(node, base_style)
        marks = getattr(self.screen, "line_marks", None)
        width = self.scrollable_content_region.width - self._guide_width(node)
        if self._one_pane():
            # The marks keep TITLE_KEEPS cells of the title, then the title
            # gives way, cut with … (work/127).
            right = marks(node, width - min(text.cell_len, TITLE_KEEPS) - 2)[0] if marks is not None else Text()
            fits = width - (right.cell_len + 2 if right else 0)
            if text.cell_len > fits:
                text.truncate(max(fits, 1), overflow="ellipsis")
        if marks is not None:
            room = width - text.cell_len - 2
            right, timed = marks(node, room)
            if right:
                text.append(" " * (room + 2 - right.cell_len))
                text.append_text(right)
            if timed:
                self.timed.add(node)
        if node is self.cursor_node and self.has_focus and not self.app.current_theme.dark:
            _dark_marks(text)  # on the dark-blue cursor line (work/170)
        text.stylize_before(style)
        if self.mark_hover and self.mark_hover[0] is node:
            self._highlight_mark(text, self.mark_hover[1])
        return text

    def _highlight_mark(self, text: Text, mark: str) -> None:
        """Highlights the first character of the span that carries `mark` in
        its meta: the arrow, or the box, without the space after it."""
        for span in text.spans:
            if isinstance(span.style, Style) and mark in span.style.meta:
                text.stylize(self.get_component_rich_style("notes-tree--mark-hover"), span.start, span.start + 1)
                return

    def _label(self, node: TreeNode, base_style: Style) -> Text:
        text = super().render_label(node, base_style, Style())
        left = getattr(self.screen, "line_left", None)
        if left is None:
            return text
        if (star := self.screen.folder_star(node)) is not None:
            # In the space after the folder's arrow, as a note's STAR before its dot.
            return text[:1] + star + text[2:] if text.plain[1:2] == " " else star + " " + text
        return left(node) + text

    def _on_click(self, event: events.Click) -> None:
        """A click on a project's box ticks it (NotesScreen.action_tick), one
        on *due⏳* or *go* opens the item's session (PalaceApp.open_session),
        and one on 🤍 selects the item and shows why its job died
        (NotesScreen.ask_job, work/122), and do nothing else; anywhere
        else, as Tree does. Either way, hill-ops's event log hears of it, by
        what it did, never on what: a tick, an open, a job asked or a toggle
        from here, a select from PalaceApp.run_action, as a click."""
        meta = event.style.meta
        project = meta.get("tick")
        tick = getattr(self.screen, "action_tick", None)
        ticks = isinstance(project, str) and tick is not None
        item = meta.get("open_session")
        opens = isinstance(item, str) and hasattr(self.app, "open_session")
        dead = meta.get("job_why")
        ask_job = getattr(self.screen, "ask_job", None)
        asks = isinstance(dead, str) and ask_job is not None
        part = "Map" if isinstance(self, MapTree) else "List"  # the focus may still be another pane's
        self.click_from = self.cursor_node if "line" in meta else None  # for note_selected (work/127)
        if (used := getattr(self.app, "used", None)) is not None:
            if ticks or opens or asks or meta.get("toggle"):
                # The name as a literal, which tests/test_actions.py reads; the words
                # differ only for a fold (its way), so a mark's click stands for all three.
                used("tick" if ticks else "open_session" if opens else "job_why" if asks else "toggle_node",
                     "click", part,
                     **self._use_words("open_session" if ticks or opens or asks else "toggle_node", meta.get("line")))
            elif "line" in meta:
                self.app.clicked = part  # Tree's own _on_click runs select_cursor next
            else:  # below the lines: a click that hit nothing (hill-ops work/057)
                used("nothing", "click", part, on="blank")
        if ticks or opens or asks:
            event.prevent_default()
            event.stop()
            if ticks:
                tick(project)
            elif opens:
                self.app.open_session(item)
            else:
                ask_job(dead)

    def on_mouse_scroll_down(self, _event: events.MouseScrollDown) -> None:
        self._wheel("scroll_down")

    def on_mouse_scroll_up(self, _event: events.MouseScrollUp) -> None:
        self._wheel("scroll_up")

    def _wheel(self, action: str) -> None:
        """The wheel scrolls without an action, so hill-ops's event log hears
        of it from here."""
        if (used := getattr(self.app, "used", None)) is not None:
            used(action, "wheel", "Map" if isinstance(self, MapTree) else "List", **self._use_words(action))

    def _use_words(self, action: str, line: Any = None) -> dict[str, Any]:
        """The list's words for a use (NotesScreen.use_words) on the line
        clicked, before the click acts on it; none in the map."""
        words = getattr(self.screen, "use_words", None)
        if isinstance(self, MapTree) or words is None:
            return {}
        return words(action, self.get_node_at_line(line) if isinstance(line, int) else None)

    def get_label_width(self, node: TreeNode) -> int:
        """The label's width with its left columns but without the marks at
        the right, which only take the room left, so that they never make
        the list scroll sideways; the zoom's separator counts as its label,
        for the same reason."""
        width = self._label(node, Style()).cell_len
        if self._one_pane():  # cut at the border (render_label)
            width = min(width, max(self.scrollable_content_region.width - self._guide_width(node), 1))
        return width

    def _one_pane(self) -> bool:
        """Whether hill-ops shows one pane at a time (PalaceApp.layout_mode):
        then a line keeps to the list's width. Never in the map."""
        return getattr(self.app, "one_pane", False) and not isinstance(self, MapTree)

    def _guide_width(self, node: TreeNode) -> int:
        depth = 0
        while node.parent is not None:
            depth, node = depth + 1, node.parent
        return max(0, depth - (0 if self.show_root else 1)) * self.guide_depth

    def tick(self) -> None:
        """Redraw the lines with a timer, so it counts on."""
        for node in list(self.timed):
            if self._tree_nodes.get(node.id) is node and node._line >= 0:
                node.refresh()
            else:
                self.timed.discard(node)


@dataclass(frozen=True)
class Folder:
    """A folder in the notes list."""

    path: str


@dataclass
class MapItem:
    """What a node in the links map stands for."""

    kind: str
    """"note", "cycle" (a note already on the path), "missing" (a link to a
    note that doesn't exist yet) or "group" (a heading)."""
    note: Note | None = None
    target: str = ""
    path: tuple[str, ...] = ()
    """Notes from the map's root down to this one, to spot cycles."""
    file: str = ""
    """For a missing note linked by path, where to create it."""
    filled: bool = False


class MapTree(NotesTree):
    """The links map: → opens a note's links, ← closes them or goes up."""

    BINDINGS = [
        Binding("right", "open_links", show=False),
        Binding("left", "close_links", show=False),
    ]

    def action_open_links(self) -> None:
        node = self.cursor_node
        if node is None or not node.allow_expand:
            return
        if not node.is_expanded:
            node.expand()
        elif node.children:
            self.move_cursor(node.children[0])

    def action_close_links(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.is_expanded and node.children:
            node.collapse()
        elif node.parent is not None:
            self.move_cursor(node.parent)


class Prompt(ModalScreen[str | None]):
    """One line of input at the bottom of the screen."""

    DEFAULT_CSS = """
    Prompt { background: transparent; }
    Prompt #box { dock: bottom; height: auto; background: $surface; border-top: solid $accent; }
    Prompt #question { padding: 0 1; }
    Prompt #answer, Prompt #answer:focus { border: none; height: 1; padding: 0 1; }
    """
    BINDINGS = [Binding("escape", "cancel", priority=True)]

    def __init__(self, question: str, value: str = "") -> None:
        super().__init__()
        self.question = question
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.question, id="question")
            yield Input(self.value, id="answer")
            yield Keyline(Key("Ret", "ok"), Key("Esc", "cancel", "cancel"), classes="-active")

    @on(Input.Submitted)
    def submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class GoLine(Static):
    """The list's line under its top line that sums up the items waiting
    on your go (NotesScreen.go_summary, work/119): a click runs `:go all`
    (PalaceApp.go_line_clicked)."""

    def _on_click(self, event: events.Click) -> None:
        event.stop()
        if (go := getattr(self.app, "go_line_clicked", None)) is not None:
            go()


class NotesScreen(Screen):
    """The notes list (or the links map) over the calendar, and the
    preview. The part with the focus has a lighter background and its key
    line highlighted; the focus follows the mouse, lazily (hill-client's
    Hover)."""

    DEFAULT_CSS = """
    #header, #go-line { height: 1; background: $panel; color: $text-muted; padding: 0 1; text-wrap: nowrap; text-overflow: ellipsis; }
    #left { width: 1fr; }
    #list-pane { height: 1fr; }
    #calendar-pane { height: auto; border-top: solid $panel; }
    #preview-pane { width: 45%; border-left: solid $panel; }
    #search { display: none; height: 1; border: none; padding: 0 1; background: $boost; }
    #search.-shown { display: block; }
    #notes, #map { height: 1fr; background: transparent; }
    #search:focus, #notes:focus, #map:focus { background-tint: transparent; }
    #preview-title { height: auto; padding: 0 1; background: $boost; }
    #preview-scroll { height: 1fr; padding: 0 1; }
    #preview { margin: 0; }
    #preview-job, #preview-desk, #preview-decide { height: auto; margin-bottom: 1; }
    .-hidden { display: none; }
    """ + FRONTMATTER_CSS + SCREEN_CSS + f".pane:focus-within {{ {FOCUSED} }}\n"

    BINDINGS = [
        Binding("n", "new_note", "New"),
        Binding("r", "rename", "Rename"),
        Binding("e", "edit", "Edit"),
        Binding("slash", "search", "Search"),
        Binding("escape", "clear_filter", show=False),
        Binding("c", "toggle_calendar", show=False),
        Binding("p", "toggle_preview", show=False),
        Binding("f", "full_preview", show=False),
        Binding("m", "toggle_map", show=False),
        Binding("w", "work", show=False),
        Binding("z", "zoom", show=False),
        Binding("t", "tick", show=False),
        Binding("g", "map_here", show=False),
        Binding("h", "map_home", show=False),
        Binding("exclamation_mark", "app.shell", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.notes: list[Note] = []
        self._desk: tuple[tuple, dict[str, Path | None]] = ((), {})
        self._carried: tuple[tuple, dict[str, str]] = ((), {})
        self._sight: tuple[tuple, tuple[set[str], set[Path]]] = ((), (set(), set()))
        self._held: tuple[tuple, dict[Path, dict]] = ((), {})
        self._carried_apart: tuple[tuple, dict[str, dict]] = ((), {})
        self._item_sessions: dict[Path, tuple[datetime, str | None]] = {}
        """Each work item's `session:`, by its path, with the note's
        `modified` it was read at, so a tick reads only the items that changed."""
        self.place: dict = {}
        """Where palace is, as last written to PLACE."""
        self.started_as: dict[str, str | None] = {}
        """Each live session's item's mark when palace first saw it run:
        one that turns ready or running since has handed off (park_reason)."""
        self.done_states: dict[Path, str] = {}
        """How far each done or dropped work item has got in git (done_states)."""
        self.push_commits: dict[Path, list[Commit]] = {}
        """The commits not pushed yet to each done or dropped work item (to_push)."""
        self.scan: dict[Path, str] = {}
        self.turns: dict[Path, dict] = {}
        self.git_read = False
        """Whether the scan's marks and git's states have been read once
        (on mount): a go asked from outside waits for them (work/186)."""
        """What ~/projects/scan says of work items (read_work_scan)."""
        self.contracts: dict[Path, dict] = {}
        """The scan's loop contract of each item (read_work_contracts, work/132)."""
        self.waits: dict[Path, tuple[Wait, ...]] = {}
        """What the scan says each work item waits on (read_work_waits)."""
        self.sync: dict = {}
        """What ~/projects/sync couldn't do (read_sync), for the Overview."""
        self.replica: list[dict] = []
        """replica's wake reports not read yet (unread_replica), oldest first."""
        self.replica_items: dict[str, str] = {}
        """The item of each row the Overview's replica group shows, by the
        row's id (replica_lines)."""
        self.replica_shown: dict[str, list[str]] = {}
        """The keys of the rows the Overview's replica groups drew, by
        report id (_shown), for the report-read rows (work/137)."""
        self.replica_keys: dict[str, tuple[str, str]] = {}
        """Each replica row's (report id, key) by the row's id, the key as
        _shown has it, a reset row's `reset:<n>` (work/171)."""
        self.replica_picked: set[tuple[str, str]] = set()
        """The (report id, key) of each replica row picked, drawn dim
        (work/171); kept until palace restarts."""
        self.replica_back: list[dict] = []
        """The last change report and digest read, which `:replica` brought
        back, drawn where no unread one of their kind is (work/171)."""
        self.job_shown: tuple[str, dict] | None = None
        self.desk_shown: tuple[str, list[dict]] = ("", [])
        self.decide_shown: tuple[str, list[dict]] = ("", [])
        """The item whose timed Decides the preview shows, and them (work/179)."""
        """The item whose 🤍 was clicked and what the preview shows of its
        job (job.view, then its host's answer), while it stays selected
        (ask_job, work/122)."""
        self.commit_days: dict[Path, date] = {}
        """The day of the last commit to each done or dropped item without a
        `since:` (last_commits), while Hide done items waits a while."""
        self.work_filter: str | None = None
        """Which work items the list shows: "progress" for those in
        progress, a status or a mark, "hidden" (work/165), or None for all notes."""
        self.hidden_done = 0
        """How many work items List → Hide done items hides from the whole
        list, for the top line (work/165); counted as the list is built."""
        self.git_roots: dict[Path, Path | None] = {}
        self.git_sign: tuple | None = None
        """What the vault and its repositories looked like when poll_git
        last ran git; while they look the same, it doesn't run it again."""
        self.rescanned: tuple | None = None
        """The change (rescan_sign) poll_git last ran the scan for."""
        self.scanning = threading.Lock()
        self.placed = False
        """Whether palace has moved to where it starts: until then, the
        cursor on the list's first line isn't where you are."""
        self.start: str | None = None
        self.moved = False
        """Where palace started, and whether it has moved since: the start
        isn't a project worked on in this session."""
        self.session: dict = {}
        """What this hill-ops instance worked on, as last written (_write_session)."""
        self.recent_projects: list[str] = []
        """The projects selected in this hill-ops instance, newest first
        (RECENT_PROJECTS); the first ones label hill-ops's instance."""
        self.ticks: list[list[str]] = []
        """The projects ticked into the zoom, by group (tick_groups), in the
        order they were ticked, as TICKS_FILE held them last, one set for
        the machine (work/188)."""
        self.ticks_stamp: tuple | None = None
        """TICKS_FILE's stamp when palace last read or wrote it, for the
        poll to follow a palace beside this one."""
        self.zoom_on = False
        """Whether `z` zoomed the list, kept with the ticks; only `z` changes
        it, so a zoom with nothing ticked stays on."""
        self.vault_stamp: tuple | None = None
        self._real: dict[Path, Path] = {}
        self._real_shape: int | None = None
        """Paths with their links followed (real), since the vault last changed."""
        self.seen_folders: set[str] | None = None
        """Every folder the list has held since palace started, None before
        the first read: one that comes later arrives closed (reload). One
        that went and came back is not new: git takes a file away and
        writes it again, and a read can miss a folder once."""
        self.graph = LinkGraph([])
        self.projects: list[str] = []
        """The vault's top-level folders, shown even without notes."""
        self.title_counts: Counter[str] = Counter()
        self.search_text = ""
        self.day: date | None = None
        self.map_root: Note | None = None
        """The note the links map starts from; None while showing the list."""
        self.collapsed: set[str] = set()
        """Folders closed in the list (kept in palace's settings)."""
        self.zoom_open: list[str] = []
        """The projects open in the zoom when `z` last turned it off, which
        `z` opens again (kept in hill-ops's instance, with the ticks)."""
        self.map_open: set[tuple] = set()
        self.map_closed: set[tuple] = set()
        """Map branches opened or closed by hand, by their path from the root."""
        self.git_line = ""
        """The header's git state, of the repository under the cursor."""
        self._git_asked: Path | None = None
        self.hover = Hover()
        """Where the mouse is, for the focus that follows it."""
        self.focused_pane: Widget | None = None
        """The part with the focus: the list's pane, the calendar's or the
        preview's; None while palace doesn't have the focus."""
        self.pane_focus: dict[str, Widget] = {}
        """What had the focus last in each part, by its pane's id, for the
        mouse to give it back."""

    @property
    def vault(self) -> Vault:
        return self.app.vault

    def on_click(self, event: events.Click) -> None:
        """A click on the top line that no chip on it took (a chip's stops
        it before here): a click that hit nothing, for hill-ops's event log
        (hill-ops work/057)."""
        if getattr(event.widget, "id", None) == "header" and (used := getattr(self.app, "used", None)) is not None:
            used("nothing", "click", "List", on="header")

    def compose(self) -> ComposeResult:
        yield Static(id="header")
        yield GoLine(id="go-line")
        with Horizontal():
            with Vertical(id="left"):
                with Vertical(id="list-pane", classes="pane"):
                    yield Input(placeholder="search titles", id="search")
                    yield NotesTree("notes", id="notes")
                    yield MapTree("map", id="map", classes="-hidden")
                    yield Keyline(*self.pane_keys(LIST_KEYS), id="list-keys")
                with Vertical(id="calendar-pane", classes="pane"):
                    yield ActivityCalendar(id="calendar")
                    yield Keyline(*self.pane_keys(CALENDAR_KEYS), id="calendar-keys")
            with Vertical(id="preview-pane", classes="pane"):
                yield Static(id="preview-title")
                with VerticalScroll(id="preview-frontmatter", classes="-hidden"):
                    yield Static(id="preview-meta")
                with VerticalScroll(id="preview-scroll"):
                    yield Static(id="preview-decide", classes="-hidden")
                    yield Static(id="preview-desk", classes="-hidden")
                    yield Static(id="preview-job", classes="-hidden")
                    yield Markdown(id="preview")
                    yield Static(id="preview-screen", classes="-hidden")
                yield Keyline(*self.pane_keys(PREVIEW_KEYS), id="preview-keys")

    def on_mount(self) -> None:
        tree = self.query_one("#notes", NotesTree)
        tree.show_root = False
        self.collapsed = set(self.pref(("notes", "collapsed"), []))
        self.apply_settings()
        # Start where palace was when it last stopped.
        place = _read_place()
        self.place = place
        select = place.get("select") if isinstance(place.get("select"), str) else None
        self.start = select
        # What this hill-ops instance worked on, and whether z zoomed on it.
        session = _read_session()
        self.session = session
        recent = session.get("recent")
        self.recent_projects = [p for p in recent if isinstance(p, str)] if isinstance(recent, list) else []
        # Until 2026-10-10 the session kept only the zoom, which was the ticks,
        # and until 2026-10-28 whether it was on was whether it kept a zoom.
        zoom = _groups(session.get("zoom"))
        kept = _groups(session.get("ticks")) or zoom or []
        on = session.get("zoom_on")
        self.zoom_on = on if isinstance(on, bool) else bool(zoom) and bool(kept)
        # The ticks are the machine's; the first palace to start without
        # them seeds them with its instance's, kept there until 2026-12-07.
        # An instance with none writes nothing: the file waits for one that
        # has some, or for the first tick.
        ticks, self.ticks_stamp = _read_ticks()
        if ticks is None:
            ticks, self.ticks_stamp = kept, _write_ticks(kept) if kept else None
        self.ticks = ticks
        opened = session.get("open")
        self.zoom_open = [p for p in opened if isinstance(p, str)] if isinstance(opened, list) else []
        if self.vault.root.is_dir():
            notes = _work_notes(self.vault.notes())
            done = [note.path for note in notes if note.status in FINISHED]
            self.push_commits = to_push(done, self.git_roots)
            self.done_states = done_states(done, self.git_roots, self.push_commits)
            self.commit_days = last_commits(self.undated(notes), self.git_roots)
        self.scan, self.turns, self.waits, self.sync, self.replica, self.contracts = self.read_scripts()
        self.git_read = True
        self.reload(select=select)
        tree.focus()
        root = next((n for n in self.notes if n.relpath == place.get("map")), None)
        if root is not None:
            self.show_map(root, select)
            self.update_header()
        # Follow notes and folders changed outside palace: by Claude, the
        # shell, Finder, a sync or a pull.
        self.set_interval(POLL_SECONDS, self.poll)
        self.set_interval(GIT_POLL_SECONDS, self.poll_git)
        # The marks' colours are for a dark theme or a light one.
        self.app.theme_changed_signal.subscribe(self, lambda _: self.reload())

    def poll(self) -> None:
        """Look, off the screen's thread, whether the vault changed since it
        was last read; if so, read it again, quietly."""
        self.run_worker(self._poll, thread=True, group="poll", exclusive=True, exit_on_error=False)

    def _poll(self) -> None:
        stamp = self.vault.stamp() if self.vault.root.is_dir() else None
        if stamp != self.vault_stamp:
            self.app.call_from_thread(self._changed_outside, stamp)
        if _ticks_stamp() not in (self.ticks_stamp, None):
            ticks, ticks_stamp = _read_ticks()
            if ticks is not None:
                self.app.call_from_thread(self._ticked_outside, ticks, ticks_stamp)

    def _ticked_outside(self, ticks: list[list[str]], stamp: tuple | None) -> None:
        """Another palace on this machine ticked or unticked: show its ticks."""
        if stamp == self.ticks_stamp:  # read meanwhile
            return
        self.ticks_stamp = stamp
        if ticks != self.ticks:
            self.ticks = ticks
            self.rebuild()

    def change_ticks(self, change: Callable[[list[list[str]]], list[list[str]]]) -> list[list[str]]:
        """Apply `change` to the ticks as TICKS_FILE holds them now, which
        another palace may have changed since this one read them, and write
        them back (work/188); the ticks it changed."""
        ticks, _ = _read_ticks()
        before = self.ticks if ticks is None else ticks
        self.ticks = change(before)
        if self.ticks != before or ticks is None:
            self.ticks_stamp = _write_ticks(self.ticks)
        return before

    def _changed_outside(self, stamp: tuple | None) -> None:
        if stamp == self.vault_stamp:  # read meanwhile
            return
        self.reload(quiet=True)
        self.wrap_done()  # an item may have handed off, such as turned ready

    def poll_git(self) -> None:
        """Look, off the screen's thread, how far done or dropped work items
        have got in git, when those without a `since:` were last committed,
        and what the scan says of them; if that changed, show it. Also
        whether the items of sessions parked without their item written
        back have been committed since (unwritten)."""
        paths = [note.path for note in self.notes if note.status in FINISHED]
        undated = self.undated(self.notes)
        unwritten = self.unwritten()
        self.run_worker(lambda: self._poll_git(paths, undated, unwritten), thread=True, group="git", exclusive=True,
                        exit_on_error=False)

    def _poll_git(self, paths: list[Path], undated: list[Path], unwritten: dict[Path, float]) -> None:
        sign = self._git_sign(paths, [*undated, *unwritten])
        written: list[str] = []
        if sign is None or sign != self.git_sign:
            pushes = to_push(paths, self.git_roots)
            states = done_states(paths, self.git_roots, pushes)
            days = last_commits(undated, self.git_roots)
            written = [str(path) for path, at in last_commit_times(list(unwritten), self.git_roots).items()
                       if at > unwritten[path]]
            self.git_sign = sign
        else:  # nothing changed that git would see (work item 060)
            states, pushes, days = self.done_states, self.push_commits, self.commit_days
        if written:
            self.app.call_from_thread(self.written_back, written)
        self._rescan()
        if self.app.stopping.is_set():  # palace is exiting: nothing more to show
            return
        scan, turns, waits, sync, replica, contracts = self.read_scripts()
        if (states != self.done_states or pushes != self.push_commits or days != self.commit_days
                or scan != self.scan or turns != self.turns or waits != self.waits or sync != self.sync
                or replica != self.replica or contracts != self.contracts):
            self.app.call_from_thread(self._git_changed, states, pushes, days, scan, turns, waits, sync, replica,
                                      contracts)

    def _git_sign(self, paths: list[Path], undated: list[Path]) -> tuple | None:
        """The vault's stamp, the items asked about and their repositories'
        git stamps; None while a repository isn't known yet or its stamp
        can't vouch for it."""
        folders = {path.parent for path in [*paths, *undated]}
        if not folders <= self.git_roots.keys():
            return None
        stamps = []
        for root in sorted({self.git_roots[f] for f in folders} - {None}):
            if (stamp := git_stamp(root)) is None:
                return None
            stamps.append(stamp)
        return self.vault_stamp, tuple(paths), tuple(undated), tuple(stamps)

    def _rescan(self) -> None:
        """Run the folder's scan again, here off the screen's thread, when a
        work item or its job changed since it last ran (rescan_sign), so its
        marks follow at once rather than at the next sync. Once per change,
        and one scan at a time; what it says is in its file."""
        root = self.vault.root
        if "scan" not in scripts(root):
            return
        sign = rescan_sign(root, _work_scan())
        if sign is None or sign == self.rescanned or not self.scanning.acquire(blocking=False):
            return
        try:
            self.rescanned = sign
            _run_stoppable([str(root / "scan")], root, self.app.stopping)  # stopped as palace exits
        finally:
            self.scanning.release()

    def read_scripts(self) -> tuple[dict[Path, str], dict[Path, dict], dict[Path, tuple[Wait, ...]], dict, list[dict],
                                    dict[Path, dict]]:
        """What the scan and the sync say (read_work_scan, read_work_turns,
        read_work_waits, read_sync), from those of SCRIPTS the folder has;
        nothing from one it doesn't. Where it has `scan`, replica's unread
        reports too (unread_replica), and last each item's loop contract
        (read_work_contracts)."""
        have = scripts(self.vault.root)
        state = _work_scan() if "scan" in have else {}
        return (read_work_scan(self.vault.root, state), read_work_turns(self.vault.root, state),
                read_work_waits(self.vault.root, state), read_sync() if "sync" in have else {},
                unread_replica(read_replica()) if "scan" in have else [], read_work_contracts(self.vault.root, state))

    def _git_changed(self, states: dict[Path, str], pushes: dict[Path, list[Commit]], days: dict[Path, date],
                     scan: dict[Path, str], turns: dict[Path, dict], waits: dict[Path, tuple[Wait, ...]],
                     sync: dict, replica: list[dict], contracts: dict[Path, dict]) -> None:
        self.replica = replica
        self.done_states = states
        shown = self.current
        changed = shown is not None and (pushes.get(shown.path) != self.push_commits.get(shown.path)
                                         or contracts.get(shown.path.resolve()) != self.contracts.get(shown.path.resolve()))
        self.contracts = contracts
        self.push_commits = pushes
        self.commit_days = days
        self.scan = scan
        self.turns = turns
        self.waits = waits
        self.sync = sync
        self.reload(quiet=True)
        # The preview's heading names the commits to push and the contract (note_info).
        if changed and self.current is not None and self.current.path == shown.path:
            self.show_preview(self.current)
        self.wrap_done()

    def unwritten(self) -> dict[Path, float]:
        """The items of the sessions parked while their item wasn't written
        back (`written` False), with when they were parked: a commit since
        means it has been (written_back)."""
        return {Path(key): entry["paused"] for key, entry in self.app.paused.items()
                if entry.get("written") is False and isinstance(entry.get("paused"), (int, float))}

    def written_back(self, keys: list[str]) -> None:
        """The items of these parked sessions were committed after they
        were parked: their help no longer says to look at them first."""
        for key in keys:
            if (entry := self.app.paused.get(key)) is not None:
                self.app.paused[key] = entry | {"written": True}
        self.reload(quiet=True)

    def unpark_finished(self) -> None:
        """Take the sessions parked on an item finished (done or dropped,
        and pushed) out of those to carry on: palace offers no session
        there (claude_done), so none would run there again to take their
        place (work item 106). One a crash cut off stays while its old
        program may still run, as its help is where palace says so: until
        look_cut has looked, and while it runs. keep_record writes the
        record without them."""
        notes = {str(note.path): note for note in self.notes}
        for key, entry in list(self.app.paused.items()):
            if (note := notes.get(key)) is None or not self.finished(note):
                continue
            if entry.get("cut") and (not self.app.cut_looked or key in self.app.cut_running):
                continue
            del self.app.paused[key]

    def undated(self, notes: list[Note]) -> list[Path]:
        """Done or dropped items without a `since:`, while Hide done items
        waits a while: their last commit says since when."""
        if not HIDE_DONE.get(self.pref(("notes", "hide_done"), "never")):
            return []
        return [note.path for note in notes if note.status in ("done", "dropped") and note.since is None]

    # -- settings --

    def pref(self, key: tuple[str, ...], default: Any) -> Any:
        return self.app.pref(key, default)

    def apply_settings(self) -> None:
        one = getattr(self.app, "one_pane", False)  # one pane at a time: the list alone (work/127)
        self.query_one("#calendar-pane").set_class(one or not self.pref(("notes", "calendar"), True), "-hidden")
        # Inside hill-ops, the preview is a pane of its own, once it has joined;
        # one pane at a time, it has its tab.
        shown = self.pref(("notes", "preview"), True) and self.app.side_pane("preview") is None and not one
        self.query_one("#preview-pane").set_class(not shown, "-hidden")
        self.query_one(ActivityCalendar).set_weeks(self.pref(("notes", "weeks"), 16))

    def focused_part(self) -> str | None:
        """Which part of the screen has focus: "list" (the list or the map),
        "calendar" or "preview", the preview's pane beside palace included;
        settings open on its group."""
        if self.app.focus_role in (*ROLES, "claude"):
            return self.app.focus_role
        parts = {"list-pane": "list", "calendar-pane": "calendar", "preview-pane": "preview"}
        for node in self.focused.ancestors_with_self if self.focused else ():
            if node.id in parts:
                return parts[node.id]
        return None

    def set_pref(self, key: tuple[str, ...], value: Any, default: Any) -> None:
        try:
            self.app.prefs.set(key, value, default)
        except (StoreError, OSError) as e:
            self.notify(f"Not saved: {e}", severity="error")
            self.app.report("a setting wasn't saved")
            return
        # One of the profile's settings, changed here and not in hill-ops's panel:
        # tell hill-ops's event log (`setting`, hill-ops work/057).
        if (group := _setting_groups().get(key)) is not None and getattr(self.app, "client", None) is not None:
            self.app.client.send("setting", group=group, key=list(key), value=value)

    # -- the vault --

    @property
    def in_map(self) -> bool:
        return self.map_root is not None

    def active_tree(self) -> NotesTree:
        return self.query_one("#map" if self.in_map else "#notes", NotesTree)

    @property
    def current_item(self) -> Any:
        node = self.active_tree().cursor_node
        return node.data if node is not None else None

    @property
    def current(self) -> Note | None:
        item = self.current_item
        if isinstance(item, MapItem):
            return item.note if item.kind in ("note", "cycle") else None
        return item if isinstance(item, Note) else None

    def reload(self, select: str | None = None, quiet: bool = False) -> None:
        """Re-read the vault and redraw everything, keeping the selection.
        A quiet reload, for changes made outside palace, also keeps the
        cursor's folder or map branch and the scroll, and leaves the
        preview alone unless its note changed."""
        before = self.current
        if select is None and before is not None:
            select = before.relpath
        keep = None
        if quiet:
            item = self.current_item
            if select is None and isinstance(item, Folder):
                select = item.path
            if isinstance(item, MapItem):
                keep = self.map_key(item)
        # Each part is timed for palace's record of its reloads (stalls.py, work/181).
        why, marks, was = sys._getframe(1).f_code.co_name, [time.perf_counter()], self.vault_stamp
        idle = None if self.app.hand_at is None else round((time.monotonic() - self.app.hand_at) * 1000)
        self.vault_stamp = self.vault.stamp() if self.vault.root.is_dir() else None
        marks.append(time.perf_counter())
        self.notes = _work_notes(self.vault.notes()) if self.vault.root.is_dir() else []
        marks.append(time.perf_counter())
        self.projects = self.vault.folders()
        # A folder that comes into the list after the first read arrives closed, so a change
        # made outside moves one line, not a folder's worth (Pierre, 2026-12-02, work/181);
        # the one the cursor's note is in opens as ever (reveal).
        folders = set(self.projects)
        for note in self.notes:
            folder = note.folder
            while folder and folder not in folders:
                folders.add(folder)
                folder = folder.rpartition("/")[0]
        if self.seen_folders is not None and (came := folders - self.seen_folders - self.collapsed):
            self.collapsed |= came
            self.save_collapsed()
        self.seen_folders = folders | (self.seen_folders or set())
        self.graph = self.vault.graph(self.notes)
        self.title_counts = Counter(n.title.casefold() for n in self.notes)
        self.query_one(ActivityCalendar).set_counts(self.vault.activity(self.notes))
        marks.append(time.perf_counter())
        # Show the preview again unless a quiet reload left its note as it was.
        preview = not quiet or before != next((n for n in self.notes if n.relpath == select), None)
        self.build_tree(select, preview=preview)
        marks.append(time.perf_counter())
        if self.map_root is not None:
            root = next((n for n in self.notes if n.relpath == self.map_root.relpath), None)
            self.build_map(root or self.home_note(), select, keep=keep, preview=preview)
        marks.append(time.perf_counter())
        self.update_header()
        self._check_git()
        if self.app.client is not None:
            self.app.send_overview(self.overview())
        marks.append(time.perf_counter())
        phases = {name: round((after - at) * 1000) for name, at, after in
                  zip(("stamp", "notes", "graph", "tree", "map", "rest"), marks, marks[1:])}
        self.app.stalls.write("reload", why=why, quiet=quiet, ms=round((marks[-1] - marks[0]) * 1000), phases=phases,
                              notes=len(self.notes), **stalls.diff(was, self.vault_stamp), idle=idle)

    @property
    def filtering(self) -> bool:
        """Whether the list shows only some notes: a search, a day or work
        items."""
        return bool(self.search_text) or self.day is not None or self.work_filter is not None

    @property
    def zoom(self) -> list[list[str]] | None:
        """The projects `z` zoomed the list on, by group: the ticks, then
        each project with a session in Claude's pane that isn't ticked, by
        name, while the session runs; perhaps none. None for the whole
        list."""
        if not self.zoom_on:
            return None
        groups = list(self.ticks)
        for project in self._session_projects():
            if not any(project in group for group in groups):
                groups = tick_groups(groups, project, self.projects)
        return groups

    def zoom_projects(self) -> set[str]:
        """The projects in the zoom (`zoom`), none while it's off."""
        return {project for group in self.zoom or [] for project in group}

    def fold_left(self, before: set[str]) -> None:
        """Fold the projects that were in the zoom, `before`, and have left
        it as their last session ended or parked, as unzooming folds them
        (work/112). On a note in one, the cursor goes to its folder, as
        selecting the note would open it again."""
        left = (before - self.zoom_projects()) & set(self.projects)
        if not left - self.collapsed:
            return
        self.collapsed |= left
        self.save_collapsed()
        item = self.current_item
        here = project_of(item.path if isinstance(item, Folder) else
                          self.current.relpath if self.current else None, self.vault.root)
        self.rebuild(here if here in left else None)

    def _session_projects(self) -> list[str]:
        """The projects with a session in Claude's pane, on a work item in
        one or on its folder, by name; one on ~/projects itself has none."""
        root = self.vault.root.resolve()
        found = set()
        for key in self.app.sessions:
            try:
                relpath = Path(key).resolve().relative_to(root).as_posix()
            except ValueError:
                continue
            if (project := project_of(relpath, self.vault.root)) in self.projects:
                found.add(project)
        return sorted(found, key=str.casefold)

    @property
    def zoomed(self) -> set[str] | None:
        """The projects the list zooms on (`z`); None for the whole list,
        and while filtering, which looks in the whole folder."""
        if self.zoom is None or self.filtering:
            return None
        return {project for group in self.zoom for project in group}

    @property
    def zoom_style(self) -> str:
        """What zooming does (settings: List → Zoom style): "only" shows
        just the zoomed projects, "top" puts them above the rest."""
        return self.pref(("notes", "zoom_style"), "only")

    def long_done(self, note: Note, days: int) -> bool:
        """Whether a work item has been all done or dropped for `days` days
        or more (settings: List → Hide done items), counted from its
        `since:`, else its last commit, else its last change."""
        if _is_sample(note) or self.mark(note) != "done" and note.status != "dropped":
            return False
        since = note.since or self.commit_days.get(note.path) or note.modified.date()
        return (date.today() - since).days >= days

    def visible_notes(self) -> list[Note]:
        notes = self.notes
        days = HIDE_DONE.get(self.pref(("notes", "hide_done"), "never"))
        hidden = set() if days is None else {n.path for n in notes if self.long_done(n, days)}
        self.hidden_done = len(hidden)
        if self.search_text:
            needle = self.search_text.casefold()
            notes = [n for n in notes if needle in n.title.casefold()]
        if self.day is not None:
            notes = [n for n in notes if n.modified.date() == self.day]
        if self.work_filter == "progress":
            notes = [n for n in notes if self.mark(n) in FOLDER_MARKS]
        elif self.work_filter == "hidden":
            notes = [n for n in notes if n.path in hidden]
        elif self.work_filter is not None:
            notes = [n for n in notes if not _is_sample(n)
                     and self.work_filter in (self.mark(n), n.status, self.scan_mark(n),
                                              "after" if self.waits_of(n) else None,
                                              "decide" if self.decisions_of(n) else None)]
        if hidden and not self.filtering:
            notes = _without_hidden_folders([n for n in notes if n.path not in hidden], notes)
        zoomed = self.zoomed
        if zoomed is not None and self.zoom_style == "only":
            notes = [n for n in notes if not n.folder or n.folder.split("/")[0] in zoomed]
        if self.pref(("notes", "sort"), "title") == "modified":
            notes = sorted(notes, key=lambda n: n.modified, reverse=True)
        return notes

    def build_tree(self, select: str | None = None, preview: bool = True) -> None:
        """Folders first at each level, like a file browser, then notes.
        Folders closed by hand stay closed, except while filtering, when
        all open so the matches show."""
        tree = self.query_one("#notes", NotesTree)
        scroll = tree.scroll_y
        tree.clear()
        notes = self.visible_notes()
        filtering = self.filtering
        if select and not self.in_map:
            self.reveal(select)
        by_folder: dict[str, list[Note]] = {}
        folders: set[str] = set()
        for note in notes:
            by_folder.setdefault(note.folder, []).append(note)
            folder = note.folder
            while folder:
                folders.add(folder)
                folder = folder.rpartition("/")[0]
        if not filtering:
            # Every project, even one without notes yet (n writes its first).
            folders.update(self.projects)
        # Zoomed (z), only the projects zoomed on, or those first, by name
        # as the rest are, then a separator and the rest.
        zoomed = self.zoomed
        top: list[str] = []
        if zoomed is not None and self.zoom_style == "only":
            folders = {f for f in folders if f.split("/")[0] in zoomed}
        elif zoomed is not None:
            top = sorted((p for group in self.zoom or [] for p in group if p in folders), key=str.casefold)
        target = None
        # Work items marked by how far they've got, and how many each folder
        # holds of those still in progress, so a closed folder shows it.
        marks = self.mark_styles()
        held: dict[str, Counter[str]] = {}
        for note in notes:
            for mark in (self.mark(note), self.scan_mark(note)):
                if mark in FOLDER_MARKS or mark in SCAN_MARKS or mark == "veto":
                    folder = note.folder
                    while folder:
                        held.setdefault(folder, Counter())[mark] += 1
                        folder = folder.rpartition("/")[0]
            folder = note.folder
            while (decides := self.decisions_of(note)) and folder and not _is_sample(note):
                held.setdefault(folder, Counter())["decide"] += decides
                folder = folder.rpartition("/")[0]
        # A project's repo ~/projects/sync couldn't fetch or pull, said
        # short: its note up to the colon ("not pulled", "fetch failed").
        stuck: dict[str, list[str]] = {}
        for repo, why in self.sync.get("stuck", []) if self.sync else []:
            stuck.setdefault(repo, []).append(why.partition(":")[0])

        # One pane at a time, a folder's counts drop their words (□2 for
        # *□ 2 waiting*): the glyph and its colour say which (work/127, 162).
        short = getattr(self.app, "one_pane", False)
        chosen = self.ticked()

        # Each folder's folders, and the folders with a note somewhere in them, found once:
        # asked of every folder in turn, they made the redraw grow with the square of the list.
        inside: dict[str, list[str]] = {}
        for f in folders:
            inside.setdefault(f.rpartition("/")[0], []).append(f)
        holding: set[str] = set()
        for f in by_folder:
            while f and f not in holding:
                holding.add(f)
                f = f.rpartition("/")[0]

        def add(node: TreeNode, folder: str) -> None:
            nonlocal target
            subs = sorted(inside.get(folder, ()), key=str.casefold)
            if not folder and top:
                rest = [f for f in subs if f not in top]
                subs = [*top, ZOOM_SEPARATOR, *rest] if rest or by_folder.get("") else top
            for sub in subs:
                if sub == ZOOM_SEPARATOR:
                    node.add_leaf(Text(ZOOM_SEPARATOR), data=None)
                    continue
                empty = sub not in holding
                label = Text()
                if not folder:
                    # A project's box: ticked in the zoom or not; a click ticks it.
                    # With some ticked, the others' names go dim: set aside,
                    # their marks in colour still (work/152).
                    ticked = sub in chosen
                    label.append(f"{TICKED if ticked else UNTICKED} ",
                                 style=Style(bold=ticked, dim=not ticked, meta={"tick": sub}))
                aside = not folder and bool(chosen) and sub not in chosen
                label.append(sub.rpartition("/")[2] + "/", style="dim" if empty or aside else "bold")
                if empty:
                    label.append("  no notes", style="dim italic")
                gap = "  "
                for status in FOLDER_MARKS:
                    if count := held.get(sub, Counter())[status]:
                        label.append(f"{gap}{GLYPHS[status]}{count}" if short else f"  {GLYPHS[status]} {count} {status}", style=marks[status])
                        gap = " " if short else gap
                for scanned, sign in SCAN_MARKS.items():
                    if count := held.get(sub, Counter())[scanned]:
                        label.append(f"{gap}{sign}{count}" if short else f"  {sign} {count} {scanned}", style="bold")
                        gap = " " if short else gap
                if count := held.get(sub, Counter())["veto"]:
                    label.append(f"{gap}{WAITS}{count}" if short else f"  {WAITS} {count} veto",
                                 style=marks["waiting"])
                    gap = " " if short else gap
                if count := held.get(sub, Counter())["decide"]:
                    label.append(f"{gap}{DECIDE}{count}" if short else f"  {DECIDE} {count} decide",
                                 style=marks["waiting"])
                if sub in stuck:
                    label.append(f"  ⚠ {', '.join(stuck[sub])}", style=marks["waiting"])
                shown = filtering or sub not in self.collapsed
                branch = node.add(label, data=Folder(sub), expand=shown and not empty, allow_expand=not empty)
                if sub == select:
                    target = branch
                add(branch, sub)
            for note in sorted(by_folder.get(folder, []), key=lambda note: not _is_desk(note)):
                # A project's work/README.md first, as its desk (work/141).
                label = Text("desk", style="bold") if _is_desk(note) else Text(note.title)
                if note.tags:
                    label.append("  " + " ".join(f"#{t}" for t in note.tags), style="dim")
                leaf = node.add_leaf(label, data=note)
                if note.relpath == select:
                    target = leaf

        add(tree.root, "")
        if not notes and (filtering or not self.projects):
            tree.root.add_leaf(Text(self.empty_message(), style="dim"), data=None)
        tree.root.expand()
        # A note asked for that the list no longer shows (Hide done items, a
        # filter): the cursor goes elsewhere on its own, so Claude's pane stays.
        lost = bool(select) and target is None and any(n.relpath == select for n in self.notes)
        self.call_after_refresh(self._move_cursor, target, None if preview else scroll, lost)
        self.update_keys()

    def mark_styles(self) -> dict[str, str]:
        """Each mark's style, in the colour for a dark theme or a light one."""
        dark = self.app.current_theme.dark
        return {mark: f"bold {colours[0] if dark else colours[1]}" for mark, colours in MARKS.items()}

    def mark(self, note: Note) -> str | None:
        """A work item's mark (MARKS): its status, or for one done, how far
        it has got in git; one just done counts as not committed yet. A
        sample has none."""
        if _is_sample(note):
            return None
        if note.status == "done":
            return self.done_states.get(note.path, "to commit")
        return note.status if note.status in MARKS else None

    def real(self, path: Path) -> Path:
        """`path` with its links followed, as the scan names an item, looked
        up once per path while the vault's shape stays (mdvault's
        `Vault.shape`: no name or link in it moved, so a link can't point
        elsewhere). A redraw asked it of every note several times, a stat
        per folder on the way each time, and a reload after any note's
        change asked it all again (work/181)."""
        if self._real_shape != self.vault.shape:
            self._real, self._real_shape = {}, self.vault.shape
        found = self._real.get(path)
        if found is None:
            found = self._real[path] = path.resolve()
        return found

    def scan_mark(self, note: Note) -> str | None:
        """What the scan says of the item (read_work_scan), once what only
        palace knows is taken in: with a session live on it, the turn is
        that session's, so STAR says it and this is None, but for a dead job.
        A `ready` item waiting for your go (_awaits_go) is "go", not "due":
        nothing is over, it just waits for you (work/115); an idle session
        on it waits for you too, so "go" stays, and goes only while Claude
        answers or asks."""
        if not self.scan or (scanned := self.scan.get(self.real(note.path))) is None:
            return None
        session = self.app.sessions.get(str(note.path))
        if scanned == "due" and self._awaits_go(note):
            return "go" if session in (None, "", "idle") else None
        return None if scanned != "dead" and session else scanned

    def decisions_of(self, note: Note) -> int:
        """How many decisions wait on you, for ❓: the note's own unticked
        Decide lines, so a tick in palace clears one at once, but none
        while the scan says they aren't yours to answer now (HIDE_DECIDES:
        timed, or parked), live session or not (work/130)."""
        if not note.decisions:
            return 0
        scanned = self.scan.get(self.real(note.path)) if self.scan else None
        return 0 if scanned in HIDE_DECIDES else note.decisions

    def veto_at(self, note: Note) -> str:
        """The instant a vetoable item's timed Decide is picked for you, the
        scan's `turn.at`, as palace shows an instant (15:45 today, else
        11-20 15:45); empty where the scan gives none."""
        turn = self.turns.get(self.real(note.path)) or {}
        if not (at := str(turn.get("at") or "")):
            return ""
        shown = _wait_day(at, short=True)
        today = f"{datetime.now():%m-%d} "
        return shown.removeprefix(today)

    def _meta(self, note: Note) -> dict:
        """The item's frontmatter, read now; {} if it can't be."""
        try:
            return note.read()[0]
        except OSError:
            return {}

    def _awaits_go(self, note: Note) -> bool:
        """Whether the scan's `ready`, yours, is the row that waits for your
        go: neither `go:` given, nor `loop:` (a loop's stopped driver or a
        hold the runner keeps is yours, and *due⏳*). Read only for what the
        scan has made yours, so a line costs a file only for those. A scan
        without `turn` says nothing of this."""
        turn = self.turns.get(self.real(note.path))
        if note.status != "ready" or not turn or turn.get("who") != "pierre":
            return False
        meta = self._meta(note)
        return not meta.get("go") and "loop" not in meta

    def go_day(self, note: Note) -> str | None:
        """The day of a `ready` item's `go:`, while it hasn't come: the scan
        says nobody's turn; else None."""
        turn = self.turns.get(self.real(note.path))
        if note.status != "ready" or not turn or turn.get("who") != "nobody":
            return None
        go = self._meta(note).get("go")
        return str(go) if go else None

    def turn_words(self, note: Note) -> str | None:
        """Why it's this turn, in the scan's words, and whose scan said so
        when another machine's did, for the Overview's help; else None."""
        turn = self.turns.get(self.real(note.path))
        if not turn or not (why := str(turn.get("why") or "")):
            return None
        return f"{why} ({turn['from']}'s scan)" if turn.get("from") else why

    def where_of(self, note: Note) -> str | None:
        """The machine a work item's go is taken on, the scan's `turn.where`
        (its `host:`, else its project's Home);
        None where the scan gives none, an item that didn't parse."""
        turn = self.turns.get(self.real(note.path))
        where = turn.get("where") if turn else None
        return str(where) if where else None

    def goes_here(self, note: Note) -> bool:
        """Whether a work item's go is this machine's: its `where`, or none
        known, which shows it as this machine's rather than hide it."""
        return (where := self.where_of(note)) is None or where == this_host()

    def go_awaits(self, note: Note) -> bool:
        """Whether the item waits on your go, given with :go (work/118): its
        *due⏳* or *go* shows, and palace reads it as ready, running or
        waiting itself. The scan makes an item it can't parse your turn
        (hill 116's unquoted `next: Nothing: done.`), and a go would claim
        a done item doing."""
        return bool(WORK_ITEM.search(note.relpath)) and note.status in ("ready", "running", "waiting") \
            and self.scan_mark(note) in ("due", "go")

    def ticked(self) -> set[str]:
        """The projects ticked, by group, that the vault still has: a tick
        left on one archived since counts for nothing (work/152)."""
        return {p for group in self.ticks for p in group} & set(self.projects)

    def in_ticked(self, note: Note) -> bool:
        """Whether `:go all` takes the note (work/152): its project is
        ticked, or none is."""
        chosen = self.ticked()
        return not chosen or project_of(note.relpath, self.vault.root) in chosen

    def go_summary(self) -> list[tuple[str, str]] | None:
        """The items waiting on your go (go_awaits) summed up in a line, as
        spans of `(text, style)`, for the list's line under its top line and
        the Overview's heading of their group (work/119): this machine's
        (goes_here) by kind, *ready* for *go* and *due* for *due⏳*, then each
        other machine's, then the parked sessions `:go all` resumes
        (resume_items, work/121), and `:go all` when it would give one
        (go_items) or resume one:
        *go: 3 here (2 ready, 1 due) · 1 on server · 2 parked · :go all*.
        Every such item counts, those whose session puts them among the
        Overview's first too; the zoom narrows nothing. With some projects
        ticked, the totals stay whole and `:go all` carries how many of
        them it takes, those in the ticked projects (work/152): *:go all 2*.
        None with none waiting and none parked."""
        here, there = Counter(), Counter()
        parked = len(self.resume_items(everywhere=True))
        takes = len(self.go_items()) + len(self.resume_items())
        for note in self.notes:
            if not self.go_awaits(note):
                continue
            if self.goes_here(note):
                here["ready" if self.scan_mark(note) == "go" else "due"] += 1
            else:
                there[self.where_of(note)] += 1
        if not here and not there and not parked:
            return None
        parts = []
        if here:
            kinds = ", ".join(f"{here[kind]} {kind}" for kind in ("ready", "due") if here[kind])
            parts.append(f"{here.total()} here ({kinds})")
        parts += [f"{count} on {where}" for where, count in sorted(there.items())]
        if parked:
            parts.append(f"{parked} parked")
        if takes:
            parts.append(f"{GO_ALL} {takes}" if self.ticked() else GO_ALL)
        return [("go", self.mark_styles()["ready"]), (": " + " · ".join(parts), "")]

    def go_items(self, everywhere: bool = False) -> list[Note]:
        """The items `:go all` gives the go to: those waiting on your go
        whose `where` is this machine, in the list's order, in the ticked
        projects (in_ticked) unless `everywhere`."""
        return [note for note in self.notes if self.go_awaits(note) and self.where_of(note) == this_host()
                and (everywhere or self.in_ticked(note))]

    def resume_awaits(self, note: Note) -> bool:
        """Whether `:go all` resumes the item's session (work/121): palace
        parked it on this machine (`=`: :pause, :restart all, or ended with
        a `next:` to do), none runs there now, and the item is `doing`, so
        it's the session's to carry on, written back or not. Not one parked
        asking you (resuming puts the question back in front of you), nor
        an item waiting on your answer, nor a session on a project."""
        entry = self.app.paused.get(str(note.path))
        return entry is not None and not entry.get("cut") and not entry.get("asking") \
            and bool(WORK_ITEM.search(note.relpath)) and note.status == "doing" \
            and not self.app.sessions.get(str(note.path))

    def resume_items(self, everywhere: bool = False) -> list[Note]:
        """The items whose parked session `:go all` resumes, in the list's
        order, in the ticked projects (in_ticked) unless `everywhere`."""
        return [note for note in self.notes if self.resume_awaits(note) and (everywhere or self.in_ticked(note))]

    def cut_awaits(self, note: Note) -> bool:
        """Whether `:resume all` brings the item's session back: a crash or
        hill-ops's end cut it off (`!`), none runs there now, and its old
        program doesn't run either (selecting that one offers to stop it
        first)."""
        key = str(note.path)
        entry = self.app.paused.get(key)
        return entry is not None and bool(entry.get("cut")) and bool(WORK_ITEM.search(note.relpath)) \
            and not self.app.sessions.get(key) and key not in self.app.cut_running

    def cut_items(self) -> list[Note]:
        """The items whose cut-off session `:resume all` brings back, in the list's order."""
        return [note for note in self.notes if self.cut_awaits(note)]

    def waits_of(self, note: Note) -> tuple[Wait, ...]:
        """What the scan says a work item waits on (read_work_waits), but
        for an event while it has decisions for you: that's taken as
        their answer, which ❓ already shows."""
        if _is_sample(note):
            return ()
        waits = self.waits.get(self.real(note.path), ()) if self.waits else ()
        if day := self.go_day(note):
            waits = (("day", day), *waits)
        return tuple(w for w in waits if w[0] != "event") if self.decisions_of(note) else waits

    def _wait_item(self, note: Note, other: Path) -> tuple[str, str]:
        """Another item `note` waits on: its number if in the same project,
        else …, for the mark; with its project, else, for the Overview."""
        number = WORK_ITEM.search(other.as_posix()).group(1)
        if other.parent.parent == self.real(note.path).parent.parent:
            return number, number
        try:
            project = other.parent.parent.relative_to(self.vault.root.resolve()).as_posix()
        except ValueError:
            project = other.parent.parent.name
        return "…", f"{project} {number}"

    def wait_mark(self, note: Note) -> str | None:
        """The Overview's ⌛ (WAITS) for what a work item waits on, else None."""
        said = self.wait_said(note)
        return None if said is None else WAITS + said

    def wait_said(self, note: Note) -> str | None:
        """What a work item waits on, for its ⌛ (WAITS): *049*, *10-20*,
        *1/50*, *061 062 063 +1*, empty for an event; None when it waits on
        nothing."""
        if not (waits := self.waits_of(note)):
            return None
        shown: list[str] = []
        for kind, value in waits:
            said = _wait_day(value, short=True) if kind == "day" else \
                self._wait_item(note, value)[0] if kind == "item" else \
                value.said() if kind == "count" else None
            if said is not None and said not in shown:
                shown.append(said)
        more = len(shown) - WAITS_SHOWN
        if more > 0:
            shown = [*shown[:WAITS_SHOWN], f"+{more}"]
        return " ".join(shown)

    def push_by(self, note: Note) -> list[str]:
        """The work items whose commits, not pushed yet, keep a done item
        "to push" when none is its own, as _wait_item names them for the
        list: 008, or … in another project; none otherwise."""
        commits = self.push_commits.get(note.path, []) if self.mark(note) == "to push" else []
        if not commits or any(not commit.by for commit in commits):
            return []
        shown: list[str] = []
        for commit in commits:
            for other in commit.by:
                if (said := self._wait_item(note, other)[0]) not in shown:
                    shown.append(said)
        return shown

    def push_mark(self, note: Note) -> str | None:
        """The list's ← (PUSHED_BY) after "to push", for the items whose
        commits keep a done item blue (push_by), else None."""
        if not (shown := self.push_by(note)):
            return None
        more = len(shown) - PUSHED_BY_SHOWN
        if more > 0:
            shown = [*shown[:PUSHED_BY_SHOWN], f"+{more}"]
        return PUSHED_BY + " ".join(shown)

    def push_lines(self, note: Note) -> list[dict[str, str]]:
        """The commits not pushed yet that keep a done item "to push", for
        the preview's heading: each one's SHA, subject and the items that
        made it, but this one (008, or beta 008 in another project)."""
        if self.mark(note) != "to push":
            return []
        return [{"sha": commit.sha, "subject": commit.subject,
                 "by": ", ".join(self._wait_item(note, other)[1] for other in commit.by)}
                for commit in self.push_commits.get(note.path, [])]

    def wait_words(self, note: Note) -> str | None:
        """What a work item waits on, for the Overview's help: *Waits until
        2026-10-20, on 049, for a Timeshift restore*."""
        if not (waits := self.waits_of(note)):
            return None
        words = [f"until {_wait_day(value)}" if kind == "day"
                 else f"on {self._wait_item(note, value)[1]}" if kind == "item"
                 else f"for {value.echo}" if kind == "count"
                 else f"for {value}" for kind, value in waits]
        return "Waits " + ", ".join(words)

    def wait_order(self, note: Note) -> tuple[int, str]:
        """Where an item that waits goes in the Overview, below the rule:
        the soonest day first, then those without one."""
        days = sorted(str(value) for kind, value in self.waits_of(note) if kind == "day")
        return (0, days[0]) if days else (1, "")

    @staticmethod
    def _line_note(node: TreeNode) -> Note | None:
        """The note a line of the list or the map is for, if any."""
        if isinstance(node.data, MapItem):
            return node.data.note if node.data.kind == "note" else None
        return node.data if isinstance(node.data, Note) else None

    def line_left(self, node: TreeNode) -> Text:
        """The two columns before a note's title, and a space, so that
        titles line up and read as the Overview's do (STAR□ title): STAR
        while Claude's pane has a session on it (session_star), then a work
        item's status glyph in its colour (GLYPHS; SAMPLE_GLYPH grey for a sample, DROPPED
        for one dropped); a blank for each that isn't there. Nothing for a
        line that isn't a note's."""
        if (note := self._line_note(node)) is None:
            return Text()
        key = self._session_key(note)
        text = Text()
        if key is not None:
            text.append_text(self.session_star(key))  # its style stays its own
        elif (held := self.held_items().get(note.path)) is not None:
            text.append_text(self.apart_mark(held))
        else:
            text.append(self.app.parked_mark(str(note.path)) or " ", style="bold dim")
        if _is_sample(note):
            text.append(SAMPLE_GLYPH, style="dim")
        elif mark := self.mark(note):
            text.append(GLYPHS[mark], style=self.mark_styles()[mark])
        else:
            text.append(DROPPED if note.status == "dropped" else " ")
        text.append(" ")
        return text

    def line_marks(self, node: TreeNode, room: int | None = None) -> tuple[Text, bool]:
        """The marks at the right of a line, packed, one space apart, and
        whether a session's timer is among them. Left to right: *sample* or
        a done item's *← 049* (push_mark), the timer of the session whose STAR
        the line shows (line_session), *N❓* for the decisions that wait on
        you, and the hourglass, last so that hourglasses line up at the
        border: 🤍 when the scan says its job died, *due⏳* when it's your
        turn (due in the ready red, so it shows, and a click opens its
        session), *go* when it waits for your go (the same, no hourglass:
        nothing is over), *decide N❓* for an open Decide yours to answer,
        in the place of *N❓* (the same click), *veto 15:45⌛* for timed
        Decides picked for you at that instant (the same click), *run⏳*,
        *pick⏳* and the like, dim, when it's a machine's, *parked*, dim,
        else what it waits on and ⌛ (*049⌛*, wait_said) (work/130). When they take
        more than `room` cells, they give way in that order, the
        hourglass's own mark last."""
        note = self._line_note(node)
        styles = self.mark_styles()
        marks: list[tuple[int, Text, bool]] = []  # rank (the lowest gives way first), mark, glued to the next
        if note is not None:
            if _is_sample(note):
                marks.append((0, Text("sample", style="dim"), False))
            elif push := self.push_mark(note):
                marks.append((0, Text(push, style=styles[self.mark(note)]), False))
        clock = self.line_session(node)
        if clock is not None:
            marks.append((1, clock, False))
        if note is not None and (unread := self.desk_unread(note)):  # work/141
            marks.append((4, Text(f"{unread}{DESK_MARK}", style=styles["waiting"]), False))
        if note is not None:
            scanned = self.scan_mark(note)
            decides = self.decisions_of(note)
            if decides and scanned != "decide":
                marks.append((2, Text(f"{decides}{DECIDE}",
                                      style="dim" if _is_sample(note) else styles["waiting"]), False))
            if scanned == "decide":  # a tick since the scan leaves none: nothing to say
                if decides:
                    opens = Style(meta={"open_session": str(note.path)})
                    marks.append((3, Text("decide", style=Style.parse(styles["ready"]) + opens), False))
                    marks.append((4, Text(f"{decides}{DECIDE}", style=Style.parse(styles["ready"]) + opens), False))
            elif scanned == "veto":
                opens = Style(meta={"open_session": str(note.path)})
                marks.append((3, Text("veto", style=Style.parse(styles["waiting"]) + opens), False))
                marks.append((4, Text(f"{self.veto_at(note)}{WAITS}", style=Style.parse(styles["waiting"]) + opens),
                              False))
            elif scanned == "parked":
                marks.append((4, Text("parked", style="dim italic"), False))
            elif scanned:
                if scanned == "due":
                    opens = Style(meta={"open_session": str(note.path)})
                    marks.append((3, Text("due", style=Style.parse(styles["ready"]) + opens), True))
                    marks.append((4, Text(SCAN_MARKS[scanned], style=opens), False))
                elif scanned == "go":
                    opens = Style(meta={"open_session": str(note.path)})
                    marks.append((4, Text("go", style=Style.parse(styles["ready"]) + opens), False))
                elif scanned in SCAN_MARKS:  # 🤍: a click shows why its job died (work/122)
                    marks.append((4, Text(SCAN_MARKS[scanned], style=Style(meta={"job_why": str(note.path)})), False))
                else:  # a machine's: run, check, loop, pick
                    marks.append((3, Text(scanned, style="dim"), True))
                    marks.append((4, Text(MACHINE_GLASS, style="dim"), False))
            elif (said := self.wait_said(note)) is not None:
                if said:
                    marks.append((3, Text(said), True))
                marks.append((4, Text(WAITS), False))

        def width() -> int:
            return sum(mark.cell_len + (not glued) for _, mark, glued in marks) - 1

        while marks and room is not None and width() > room:
            marks.remove(min(marks, key=lambda m: m[0]))
        text = Text()
        for i, (_, mark, glued) in enumerate(marks):
            text.append_text(mark)
            if not glued and i < len(marks) - 1:
                text.append(" ")
        return text, any(mark is clock for _, mark, _ in marks)

    def desk_targets(self) -> dict[str, Path | None]:
        """Where each session on a project has its white STAR: the note it was
        started on (App.desk_notes), else the project's README; None for
        neither, as when that note has gone, and the folder's line has it."""
        sign = (id(self.notes), self.vault_stamp, tuple(self.app.project_sessions.items()),
                tuple(self.app.desk_notes.items()))
        if self._desk[0] != sign:
            paths = {self.real(n.path) for n in self.notes if not WORK_ITEM.search(n.relpath)}
            readmes = {p.parent: p for p in paths if p.name.casefold() == "readme.md"}
            targets: dict[str, Path | None] = {}
            for folder, key in self.app.project_sessions.items():
                note, desk = self.app.desk_notes.get(key), folder / "work" / "README.md"
                targets[key] = note if note in paths else desk if desk in paths else readmes.get(folder)
            self._desk = sign, targets
        return self._desk[1]

    def desk_session(self, note: Note) -> str | None:
        """The session on a project whose white STAR `note` has, if any."""
        if WORK_ITEM.search(note.relpath):
            return None
        path = self.real(note.path)
        return next((key for key, target in self.desk_targets().items() if target == path), None)

    def carried(self) -> dict[str, str]:
        """The session whose STAR each folder's line has, by the folder's path:
        one on a project with no note to show it on, on the project's line,
        and one whose own line is out of sight, hidden by a filter or under
        a closed folder, on the deepest folder line in sight above it, so
        that it stays in sight. Of several, the one that most needs you:
        one that asks, then one at work, then the longest idle."""
        tree = self.query_one("#notes", NotesTree)
        targets = self.desk_targets()
        sign = (id(tree.root), tree._updates, tuple(self.app.sessions.items()),
                tuple(self.app.session_since.items()), tuple(targets.items()))
        if self._carried[0] != sign:
            root = self.vault.root.resolve()
            folders, notes = self._in_sight()
            starts: dict[str, str] = {}
            for key in self.app.sessions:
                if key in targets or WORK_ITEM.search(key):
                    own = targets.get(key) if key in targets else Path(key).resolve()
                else:
                    continue
                if own in notes:
                    continue
                try:  # its note's folder, or with none, the project's own line
                    folder = (own.parent if own is not None else Path(key).resolve()).relative_to(root).as_posix()
                except ValueError:
                    continue
                while folder not in ("", ".") and folder not in folders:
                    folder = folder.rpartition("/")[0]
                if folder in folders:
                    starts[key] = folder
            need = lambda key: ({"asks": 0, "answering": 1}.get(self.app.sessions[key], 2),
                                self.app.session_since.get(key, float("inf")))
            lines: dict[str, str] = {}
            for key in sorted(starts, key=need):
                lines.setdefault(starts[key], key)
            self._carried = sign, lines
        return self._carried[1]

    def _in_sight(self) -> tuple[set[str], set[Path]]:
        """The folders and the notes whose lines are in sight in the list:
        under no closed folder, and not hidden by a filter."""
        tree = self.query_one("#notes", NotesTree)
        sign = (id(tree.root), tree._updates)
        if self._sight[0] != sign:
            folders: set[str] = set()
            notes: set[Path] = set()
            stack = [tree.root]
            while stack:
                for child in (node := stack.pop()).children:
                    if isinstance(child.data, Folder):
                        folders.add(child.data.path)
                    elif isinstance(child.data, Note):
                        notes.add(self.real(child.data.path))
                    if child.is_expanded:
                        stack.append(child)
            self._sight = sign, (folders, notes)
        return self._sight[1]

    def _item_session(self, note: Note) -> str | None:
        """A work item's `session:`, read again only once its note changed."""
        seen = self._item_sessions.get(note.path)
        if seen is None or seen[0] != note.modified:
            seen = note.modified, item_session(str(note.path))
            self._item_sessions[note.path] = seen
        return seen[1]

    def held_items(self) -> dict[Path, dict]:
        """The work items whose `session:` is live on this machine in a
        program palace didn't start (PalaceApp.live_apart), by path, each
        with that session ({id, name, status}): their APART. Each item's
        `session:` is read once, and again once its note changes."""
        live = self.app.live_apart
        if not live:
            return {}
        sign = (id(self.notes), tuple(sorted((sid, info["status"]) for sid, info in live.items())))
        if self._held[0] != sign:
            held = {}
            for note in self.notes:
                if WORK_ITEM.search(note.relpath) and (session := self._item_session(note)) in live:
                    held[note.path] = live[session]
            self._held = sign, held
        return self._held[1]

    def apart_mark(self, held: dict) -> Text:
        """APART for a session palace didn't start, held by `held`: bold,
        dim while it's idle, bright while busy."""
        return Text(APART, style="bold" if held.get("status") == "busy" else "bold dim")

    def carried_apart(self) -> dict[str, dict]:
        """The APART each folder's line has, by the folder's path, as
        carried does a STAR: one whose item's line is out of sight goes on
        the deepest folder line in sight above it; of several, a busy one."""
        held = self.held_items()
        if not held:
            return {}
        tree = self.query_one("#notes", NotesTree)
        sign = (id(tree.root), tree._updates, tuple(sorted((str(p), info["status"]) for p, info in held.items())))
        if self._carried_apart[0] != sign:
            root = self.vault.root.resolve()
            folders, notes = self._in_sight()
            lines: dict[str, dict] = {}
            for path, info in held.items():
                own = path.resolve()
                if own in notes:
                    continue
                try:
                    folder = own.parent.relative_to(root).as_posix()
                except ValueError:
                    continue
                while folder not in ("", ".") and folder not in folders:
                    folder = folder.rpartition("/")[0]
                if folder in folders and (folder not in lines or info.get("status") == "busy"):
                    lines[folder] = info
            self._carried_apart = sign, lines
        return self._carried_apart[1]

    def _session_key(self, note: Note) -> str | None:
        """The session whose STAR `note`'s line shows: a work item's own, or a
        project's (desk_session)."""
        if WORK_ITEM.search(note.relpath):
            return str(note.path) if str(note.path) in self.app.sessions else None
        return self.desk_session(note)

    def session_star(self, key: str) -> Text:
        """A session's STAR, one column, bold: dim while idle, bright while
        Claude answers, in waiting's colour while it asks; white (SESSION)
        for a session on a project rather than a work item."""
        state = self.app.sessions.get(key)
        if state == "asks":
            return Text(STAR, style=f"bold {self.mark_styles()['waiting']}")
        colour = "" if key not in self.app.project_sessions.values() else \
            SESSION[0] if self.app.current_theme.dark else SESSION[1]
        return Text(STAR, style=f"bold{'' if state == 'answering' else ' dim'} {colour}".strip())

    def _line_key(self, node: TreeNode) -> str | None:
        """The session whose STAR a line of the list or the map shows. A
        project's session marks the note it was started on, else its
        README, else its folder line; a work item's, its own line. One
        whose line is out of sight has it on the deepest folder line in
        sight above it (carried)."""
        if (note := self._line_note(node)) is not None:
            return self._session_key(note)
        if isinstance(node.data, Folder) and self.app.sessions:
            return self.carried().get(node.data.path)
        return None

    def folder_star(self, node: TreeNode) -> Text | None:
        """A folder line's STAR (_line_key), else its APART (carried_apart),
        else None."""
        if not isinstance(node.data, Folder):
            return None
        if (key := self._line_key(node)) is not None:
            return self.session_star(key)
        if (held := self.carried_apart().get(node.data.path)) is not None:
            return self.apart_mark(held)
        return None

    def line_session(self, node: TreeNode) -> Text | None:
        """The timer of the session whose STAR a line shows, while it's idle or
        asks; else None."""
        if (key := self._line_key(node)) is None:
            return None
        since = self.app.session_since.get(key)
        if since is None or self.app.sessions.get(key) not in ("idle", "asks"):
            return None
        text, style = self.timer(key, _since_text(time.time() - since))
        return Text(text, style=style)

    def timer(self, key: str, shown: str) -> tuple[str, str]:
        """Session `key`'s timer, `shown`, and its style, by how its prompt
        cache stands (_cache_look): in the mark's style while warm, in
        orange once it goes cold soon (*answer soon*), dim after ❄ once
        cold, since answering then costs the whole conversation again."""
        styles = self.mark_styles()
        look = _cache_look(self.app.session_cold.get(key), time.time())
        if look == "cold":
            return f"{COLD} {shown}", "dim"
        if look == "soon":
            return shown, styles["waiting"]
        return shown, styles["waiting"] if self.app.sessions.get(key) == "asks" else "dim"

    def overview_reason(self, note: Note) -> str | None:
        """Why a work item is in the Overview (a key of OVERVIEW): Claude
        asks something in its session, its job died, it's your turn, a
        machine's, it waits on you or on a job, it has a live session, or
        it's doing or open, or waits on a day, an item or an event (`after`:
        `waiting` with a wait not over and no decision for you, or `ready`
        with its `go:` day to come); else None. The scan's act says which
        (work/130): *decide* waits for your answer, *veto* is yours to rule
        before its instant, *pick* a machine's, and a parked item isn't
        listed but for a live session."""
        if not WORK_ITEM.search(note.relpath):
            return None
        session = self.app.sessions.get(str(note.path))
        if session == "asks":
            return "asks"
        if not session and (entry := self.app.paused.get(str(note.path))) is not None:
            return "cut" if entry.get("cut") else "paused"
        if self.scan and self.scan.get(self.real(note.path)) == "parked":  # nobody's: in maintenance (work/130)
            return "live" if session else None
        if (scanned := self.scan_mark(note)) == "go":
            return "ready"
        if scanned == "decide":
            return "waiting" if self.decisions_of(note) else None
        if scanned == "veto":
            return "veto"
        if scanned:
            return "machine" if scanned not in SCAN_MARKS else scanned
        if (note.status == "waiting" and not self.decisions_of(note) and self.waits_of(note)) or self.go_day(note):
            return "live" if session else "after"
        if note.status in ("waiting", "ready", "running"):
            return note.status
        if session:
            return "live"
        return note.status if note.status in QUIET else None

    def overview(self) -> dict:
        """palace's overview for hill-ops's panel: a line per work item that
        wants something (OVERVIEW), and per session on a project, the most
        pressing first, with its marks as in the list; its help says why
        it's there and its `next:`. The lines with a session come first,
        on any project, zoomed or not, the longest wait first (wait_since),
        then a separator. Zoomed (`z`), the rest shows only the zoomed
        projects' lines, or puts them first above a separator (List → Zoom
        style); the sync's lines come before them either way, then replica's
        unread reports (replica_lines, id REPLICA), then the items
        waiting on your go (go_awaits), zoomed or not, under their heading
        (go_summary, id GO_ALL), this machine's first, the other's dim
        (go_line), then the parked sessions `:go all` resumes, with their
        dim `=` (resume_awaits, work/121), above a separator. Below a separator
        come the items doing, then open (QUIET), oldest `since:` first,
        then those that wait on a day, an item or an event, soonest day
        first; zoomed, only the zoomed projects', and its focus, for the strip's
        Claude, names them, so it picks what's next among them."""
        styles = self.mark_styles()
        order = list(OVERVIEW)
        listed, quiet = [], []
        for note in self.notes:
            if (reason := self.overview_reason(note)) is not None:
                (quiet if reason in QUIET else listed).append((reason, note.relpath, note.relpath.split("/")[0], note))
        for folder, key in self.app.project_sessions.items():
            try:
                project = folder.relative_to(self.vault.root.resolve()).as_posix()
            except ValueError:
                continue
            project = "" if project == "." else project
            reason = "asks" if self.app.sessions.get(key) == "asks" else "live"
            listed.append((reason, f"{project}/", project.split("/")[0], key))
        for key, entry in self.app.paused.items():
            if WORK_ITEM.search(key) or key in self.app.sessions or not Path(key).is_dir():
                continue
            try:
                project = Path(key).resolve().relative_to(self.vault.root.resolve()).as_posix()
            except ValueError:
                continue
            project = "" if project == "." else project
            listed.append(("cut" if entry.get("cut") else "paused", f"{project}/", project.split("/")[0], key))
        listed.sort(key=lambda entry: (order.index(entry[0]), entry[1]))
        # The parked sessions :go all resumes join your go (work/121), after its items.
        resumes = [entry for entry in listed if isinstance(entry[3], Note) and self.resume_awaits(entry[3])]
        listed = [entry for entry in listed if entry not in resumes]
        # The sessions come first, zoomed or not, the longest wait first,
        # then those a crash cut off, then those :pause parked, the first
        # parked first.
        active = sorted((entry for entry in listed if self.app.sessions.get(_session_key(entry[3]))),
                        key=lambda entry: self.wait_since(entry[3]))
        parked = lambda entry: self.app.paused[_session_key(entry[3])]
        active += sorted((entry for entry in listed if entry[0] in ("cut", "paused")),
                         key=lambda entry: (order.index(entry[0]), parked(entry).get("paused") or 0))
        listed = [entry for entry in listed if entry not in active]
        # Those waiting on your go (work/118), this machine's first, then
        # the other's, dim; zoomed or not.
        go = sorted((entry for entry in listed if isinstance(entry[3], Note) and self.go_awaits(entry[3])),
                    key=lambda entry: (not self.goes_here(entry[3]), order.index(entry[0]), entry[1]))
        listed = [entry for entry in listed if entry not in go]
        lines = []
        for reason, _, _, what in listed:
            lines.append(self.overview_line(reason, what, styles) if isinstance(what, Note)
                         else self.project_line(reason, what, styles))
        where = _overview_where("scan" in scripts(self.vault.root))
        quiet.sort(key=lambda entry: (order.index(entry[0]), self.wait_order(entry[3]) if entry[0] == "after"
                                      else (0, str(entry[3].since or date.max)), entry[1]))
        if self.zoom is not None:
            zoomed = {project for group in self.zoom for project in group}
            quiet = [entry for entry in quiet if entry[2] in zoomed]
            mine = [line for line, entry in zip(lines, listed) if entry[2] in zoomed]
            rest = [line for line, entry in zip(lines, listed) if entry[2] not in zoomed]
            if self.zoom_style == "only":
                rest = []
                head, _, tail = where.partition("; ")
                where = f"{head}; zoomed on {len(self.zoom)}" + (f"; {tail}" if tail else "")
        else:
            mine, rest = lines, []
        go_lines = [self.go_line(reason, note, styles) for reason, _, _, note in go + resumes]
        if (summary := self.go_summary()) is not None:
            gives = GO_ALL in summary[-1][0]
            scope = " in the ticked projects" if self.ticked() else ""
            go_lines.insert(0, {"id": GO_ALL, "text": [list(span) for span in summary],
                                "help": _help("The items waiting on your go, here and on the other machine, and the "
                                              "sessions parked here on items doing.",
                                              _bold(f"Picking this line runs :go all, which asks first and takes only "
                                                    f"those{scope}.") if gives and scope else
                                              _bold("Picking this line runs :go all, which asks first.") if gives else
                                              f"None in the ticked projects is homed on {this_host()} or parked "
                                              f"there, so a go is given one at a time." if scope else
                                              f"None is homed on {this_host()}, so a go is given one at a time.")})
        self.replica_items, self.replica_shown, self.replica_keys = {}, {}, {}
        groups = {
            "sessions": [self.overview_line(reason, what, styles) if isinstance(what, Note)
                         else self.project_line(reason, what, styles) for reason, _, _, what in active],
            "sync": self.sync_lines(styles), "replica": self.replica_lines(styles),
            "replica digest": self.digest_lines(styles), "your go": go_lines, "items": mine, "other projects": rest,
            "later": [self.overview_line(r, note, styles) for r, _, _, note in quiet],
        }
        lines = [line for label in OVERVIEW_GROUPS if groups[label]
                 for line in [{"separator": True, "label": label}, *groups[label]]]
        overview = {"title": "Overview", "where": where, "verb": "select", "lines": lines,
                    "empty": "No work item waits on you, is running, in progress or has a session, nor has a project one."}
        if self.zoom is not None:
            overview["focus"] = "zoomed on " + (", ".join(sorted((project for group in self.zoom for project in group),
                                                                 key=str.casefold)) or "nothing")
        return overview

    def wait_since(self, what: Note | str) -> tuple[int, float]:
        """Where a session's line goes among the Overview's first: those
        waiting on you (idle or asking) first, the longest wait first, then
        those at work (answering)."""
        key = _session_key(what)
        since = self.app.session_since.get(key)
        waiting = self.app.sessions.get(key) in ("idle", "asks")
        return (0 if waiting else 1), (since if since is not None else float("inf"))

    def item_lead(self, note: Note, styles: dict[str, str], reason: str = "") -> list[list[str]]:
        """The start of the Overview's line for a work item, three cells:
        STAR for its session (else APART for a hold, else its parked mark,
        else a blank), then its status's glyph in its colour, or a blank."""
        mark = self.mark(note)
        session = self.app.sessions.get(str(note.path))
        held = self.held_items().get(note.path)
        star = [STAR, f"bold {styles['waiting']}" if session == "asks" else "bold" if session == "answering"
                else "bold dim"] if session else \
            [APART, str(self.apart_mark(held).style)] if held is not None else \
            [parked, "bold dim" if reason in ("cut", "paused") else "bold"] \
            if (parked := self.app.parked_mark(str(note.path))) else [" ", ""]
        return [star, [f"{GLYPHS[mark]} " if mark else "  ", styles[mark] if mark else ""]]

    def turn_text(self, note: Note, styles: dict[str, str]) -> list[list[str]]:
        """Whose turn the scan says the item is, as the list marks it, each
        part with its leading space: *due⏳* or *go* in ready's style when
        it's yours, *decide N❓*, *veto 15:45⌛*, *parked*, 🤍, a machine's
        *run⏳* dim, or nothing (scan_mark). The Overview's item lines and
        replica's your-turn rows (work/189) draw it, so the two can't
        disagree."""
        scanned = self.scan_mark(note)
        if scanned == "due":
            return [[" due", styles["ready"]], [SCAN_MARKS[scanned], ""]]
        if scanned == "go":
            return [[" go", styles["ready"]]]
        if scanned == "decide":
            decides = self.decisions_of(note)
            return [[f" decide {decides}{DECIDE}", styles["ready"]]] if decides else []
        if scanned == "veto":
            return [[f" veto {self.veto_at(note)}{WAITS}", styles["waiting"]]]
        if scanned == "parked":
            return [[" parked", "dim italic"]]
        if scanned in SCAN_MARKS:
            return [[f" {SCAN_MARKS[scanned]}", ""]]
        if scanned:
            return [[f" {scanned}", "dim"], [MACHINE_GLASS, "dim"]]
        return []

    def turn_row(self, note: Note | None, picked: bool, styles: dict[str, str]) -> tuple[list, list]:
        """A replica row's start and end for an item it names as your turn
        (work/189): item_lead and turn_text of the item, so the row says
        what the list says of it now, whatever replica's report said; all
        dim once picked. For an item palace can't read, a blank lead and
        no mark."""
        if note is None:
            return [["   ", ""]], []
        lead, end = self.item_lead(note, styles), self.turn_text(note, styles)
        if picked:
            lead, end = [[text, "dim"] for text, _ in lead], [[text, "dim"] for text, _ in end]
        return lead, end

    def overview_line(self, reason: str, note: Note, styles: dict[str, str]) -> dict:
        """The Overview's line for a work item: as in the list, STAR for its
        session, then its status's glyph (a blank for each that isn't there), then its
        project, number and title, and its marks."""
        project, _, _ = note.relpath.partition("/work/")
        number = WORK_ITEM.search(note.relpath).group(1)
        session = self.app.sessions.get(str(note.path))
        text = [*self.item_lead(note, styles, reason), [f"{project} {number} ", "dim"], [note.title, ""]]
        decides = self.decisions_of(note)
        scanned = self.scan_mark(note)
        text += self.turn_text(note, styles)
        if waits := self.wait_mark(note):
            text.append([f" {waits}", ""])
        if decides and scanned != "decide":
            text.append([f" {DECIDE}{decides}", styles["waiting"]])
        if session == "asks":
            text.append([" asks", styles["waiting"]])
        if session in ("idle", "asks") and (since := self.app.session_since.get(str(note.path))) is not None:
            shown, style = self.timer(str(note.path), _minutes_text(time.time() - since))
            text.append([f" {shown}", style])
        next_step = str(note.meta.get("next") or "")  # as read with the list, not again (work/181)
        words = self.paused_words(str(note.path)) if reason in ("cut", "paused") else \
            self.turn_words(note) if reason in ("due", "machine", "veto") or scanned == "decide" else \
            self.wait_words(note)
        standing = words if reason == "after" and words else OVERVIEW[reason][0].upper() + OVERVIEW[reason][1:]
        rows = _standing(standing, None if reason == "after" else words)
        # In parts, a row each beside Claude, bold for what to read first (work/185).
        help = _help(*rows, [["Next: ", "bold"], [next_step, ""]] if next_step else "")
        return {"id": note.relpath, "text": text, "help": help}

    def go_line(self, reason: str, note: Note, styles: dict[str, str]) -> dict:
        """The Overview's line for an item waiting on your go: as any, but
        dim, with *on server* or *on mac*, when its go is the other
        machine's (where_of); `:go` still gives it."""
        line = self.overview_line(reason, note, styles)
        if not self.goes_here(note):
            where = self.where_of(note)
            line["text"] = [[text, "dim"] for text, _ in line["text"]] + [[f" on {where}", "dim"]]
            line["help"] = _help(f"Homed on {where}.", line["help"])
        return line

    def project_line(self, reason: str, key: str, styles: dict[str, str]) -> dict:
        """The Overview's line for a session on a project: STAR  palace,
        the STAR in its column and a blank in the dot's, white, or orange with
        *asks*, and how long it has been idle or
        asked, in minutes, so that it's sent again only once a minute. A
        pick selects the note it was started on, else the project's
        README, else the home note (desk_targets)."""
        root = self.vault.root.resolve()
        folder = Path(key).resolve()
        project = "" if folder == root else folder.relative_to(root).as_posix()
        state = self.app.sessions.get(key)
        white = SESSION[0] if self.app.current_theme.dark else SESSION[1]
        colour = f"bold {styles['waiting']}" if state == "asks" else \
            f"bold{'' if state == 'answering' else ' dim'} {white}".strip()
        text = [[STAR, colour] if state else [self.app.parked_mark(key), "bold dim"] if reason in ("cut", "paused")
                else [" ", ""], ["  ", ""], [project or folder.name, ""]]
        if state == "asks":
            text.append([" asks", styles["waiting"]])
        if state in ("idle", "asks") and (since := self.app.session_since.get(key)) is not None:
            shown, style = self.timer(key, _minutes_text(time.time() - since))
            text.append([f" {shown}", style])
        target = self.desk_targets().get(key)
        readme = next((n.relpath for n in self.notes if self.real(n.path) == target), None) if target else None
        home = self.home_note()
        help = _help(*_standing(
            "Claude asks you something in its session on the project" if state == "asks"
            else "Its session on the project is parked: selecting it carries it on" if reason == "paused"
            else "A crash or hill-ops's end cut its session on the project off: selecting it carries it on"
            if reason == "cut" else "Claude has a session on the project",
            self.paused_words(key) if reason in ("paused", "cut") and state != "asks" else None))
        return {"id": readme or (home.relpath if home else ""), "text": text, "help": help}

    def paused_words(self, key: str) -> str:
        """When :pause parked `key`'s session, or you ended it (park_ended),
        and what it left undone, for its Overview line's help; for one a
        crash cut off, what it was doing and since when."""
        entry = self.app.paused.get(key, {})
        if entry.get("cut"):
            state, since = entry.get("state"), entry.get("since")
            doing = {"answering": "answering", "asks": "asking you something"}.get(str(state), "idle")
            words = f"Cut off {doing}" + (f", from {time.strftime('%a %d %b %H:%M', time.localtime(since))}"
                                          if isinstance(since, (int, float)) else "")
            if (pid := self.app.cut_running.get(key)) is not None:
                words += (f"; its old program still runs (pid {pid}), out of hill-ops's reach: "
                          "selecting it offers to stop it first")
            elif state in ("answering", "asks"):
                words += "; Ret at its prompt resumes it, and it first checks what its turn left"
            return words
        at = entry.get("paused")
        words = ("You ended it" if entry.get("exited") else "Parked by :restart all" if entry.get("restarted")
                 else "Parked by :pause")
        words += f" {time.strftime('%a %d %b %H:%M', time.localtime(at))}" if isinstance(at, (int, float)) else ""
        if entry.get("asking"):
            words += "; it was asking you something: r at its prompt resumes the session, question and all"
        elif entry.get("written") is False:
            words += "; its item wasn't committed after it, so look at it first"
        return words

    def sync_lines(self, styles: dict[str, str]) -> list[dict]:
        """The Overview's first lines, from ~/projects/sync (read_sync): one
        per repo it couldn't fetch or pull, then one when it hasn't run for
        a while. A pick selects the project's README, else the home note."""
        home = self.home_note()
        relpaths = {n.relpath for n in self.notes}

        def note_of(repo: str) -> str:
            readme = f"{repo}/README.md"
            return readme if readme in relpaths else home.relpath if home else ""

        lines = []
        for repo, note in self.sync.get("stuck", []):
            # A row sync copied from the other machine names its host in the repo and in the
            # note ("server: lantern", "server: 4 to pull"): said once.
            host, peer, _ = repo.partition(": ")
            note = note.removeprefix(f"{host}: ") if peer else note
            lines.append({"id": note_of(repo), "text": [[" ⚠ ", styles["waiting"]], [f"{repo} ", "dim"], [note, ""]],
                          "help": _help(_bold(f"sync couldn't do this, at {self.sync.get('when', 'its last run')}."),
                                        "Once it's fixed, the timer pulls it within 15 minutes, or :sync now.")})
        if late := self.sync.get("late"):
            lines.append({"id": note_of(""), "text": [[" ⚠ ", styles["waiting"]], ["sync ", "dim"], [f"last ran {late}", ""]],
                          "help": _help(_bold("Whatever runs sync --pull, such as a timer, hasn't for over an hour."),
                                        "Has it stopped? Its log says why.")})
        return lines

    def replica_lines(self, styles: dict[str, str]) -> list[dict]:
        """The Overview's group of replica's unread wake reports (work/126):
        a heading (id REPLICA) summing them up, then a row per item, Decide,
        done item, dead job or stuck repo (REPLICA_KINDS) across them, the
        newest report first, an item named twice with its newest words; at
        most REPLICA_SHOWN rows. A stuck repo the sync's lines show is left
        out. Each row's id is REPLICA_ROW and its place, and replica_items
        maps it to its item. A row picked is dim (work/171). With no unread
        report, the last one read, if `:replica` brought it back, with every
        row (replica_back)."""
        reports = [report for report in self.replica if not _is_digest(report)]
        back = not reports
        if back:
            reports = [report for report in self.replica_back if not _is_digest(report)]
        if not reports:
            return []
        stuck = {repo for repo, _ in self.sync.get("stuck", [])} if self.sync else set()
        rows, seen = [], set()
        for report in reversed(reports):
            for kind in REPLICA_KINDS:
                entries = report.get(kind)
                for entry in entries if isinstance(entries, list) else []:
                    if (found := _replica_entry(entry)) is None or (kind, found[0]) in seen:
                        continue
                    if kind == "stuck" and found[0] in stuck:
                        continue
                    seen.add((kind, found[0]))
                    rows.append((kind, *found, report["id"]))
        counts = Counter(kind for kind, *_ in rows)
        words = {"items": "your turn", "decides": "Decide", "done": "done", "dead": "🤍", "stuck": "⚠"}
        summary = [f"{counts[kind]} {words[kind]}" + ("s" if kind == "decides" and counts[kind] > 1 else "")
                   for kind in ("items", "decides", "done", "dead", "stuck") if counts[kind]]
        if not back:
            summary.append(f"{len(reports)} unread")
        cut = len(rows) if back else REPLICA_SHOWN
        more = len(rows) - cut
        lines = [{"id": REPLICA, "text": [[f" ◆ replica {_replica_when(reports[-1])}{', read' if back else ''}: ", "bold"],
                                          [" · ".join(summary), ""]],
                  "help": _help("The last replica report read, brought back by :replica with every row." if back else
                                "replica's wake reports since you last read one: what became your turn, new Decides, "
                                "items done, dead jobs and stuck repos.",
                                _bold("Picking this line puts it away." if back else
                                      "Picking this line marks them read; picking one below selects its item and dims it."),
                                f"… {more} more." if more > 0 else "")}]
        marks = {"decides": (" ❓ ", styles.get("ready", "")),  # items: turn_row (work/189)
                 "done": (" ✓ ", styles.get("done", "")), "dead": (" 🤍 ", ""), "stuck": (" ⚠ ", styles.get("waiting", ""))}
        notes = {note.relpath: note for note in self.notes}
        for n, (kind, path, text, id) in enumerate(rows[:cut]):
            shown = text if kind != "decides" or len(text) <= DECIDE_CUT else text[:DECIDE_CUT - 1] + "…"
            if kind == "done" and not shown:
                shown = "done"
            line_id = f"{REPLICA_ROW}{n}"
            if path in notes:
                self.replica_items[line_id] = path
            key = f"{kind}:{path}" + (f":{text}" if kind == "decides" else "")
            if not back:
                self._shown(id, key)
            self.replica_keys[line_id] = (id, key)
            picked = (id, key) in self.replica_picked
            lead, end = self.turn_row(notes.get(path), picked, styles) if kind == "items" else \
                ([[marks[kind][0], "dim" if picked else marks[kind][1]]], [])
            lines.append({"id": line_id, "text": [*lead, [f"{_replica_name(path)} ", "dim"],
                                                  [shown, "dim" if picked else ""], *end],
                          "help": _help([[f"From replica's report {id}: ", ""], [path, "bold"], [".", ""]],
                                        "Picking this line selects it; the heading marks the reports read.", text)})
        return lines

    def digest_lines(self, styles: dict[str, str]) -> list[dict]:
        """The Overview's group of replica's newest unread digest (work/131):
        a heading (id DIGEST) with each list's count, *PRESS* first while a
        reset is due, then a row per row of the digest's `reset` (work/158,
        DIGEST_RESET, _reset_row), then a row per line of
        DIGEST_LISTS, at most DIGEST_SHARE of each list (work/139), close
        by hand before close to read, then the `next` rows in a share of
        their own, at most REPLICA_SHOWN, so a long digest never hides them
        (work/136).
        Each row's id is DIGEST_ROW and its place, and replica_items maps it
        to its item. A row picked is dim (work/171). With no unread digest,
        the last one read, if `:replica` brought it back, with every row."""
        digest = next((report for report in reversed(self.replica) if _is_digest(report)), None)
        back = digest is None
        if back:
            digest = next((report for report in reversed(self.replica_back) if _is_digest(report)), None)
        if digest is None:
            return []
        entries = [entry for entry in digest.get("lines") or [] if isinstance(entry, dict)]
        entries += [dict(entry, list="next") for entry in digest.get("next") or [] if isinstance(entry, dict)]
        counts = Counter(entry.get("list") for entry in entries if entry.get("list") != "next")
        order = list(DIGEST_LISTS)
        rows = sorted((entry for entry in entries if entry.get("list") in DIGEST_LISTS),
                      key=lambda entry: (order.index(entry["list"]), entry.get("sub") != "hands"))
        named = [list for list in order if list != "next"] + ["handoff"]
        nexts = [entry for entry in rows if entry["list"] == "next"]
        parts = [f"{list} {counts[list]}" for list in named if counts[list]]
        parts += [f"{list} {n}" for list, n in counts.items() if list not in named and isinstance(list, str)]
        resets = [found for row in (digest.get("reset") if isinstance(digest.get("reset"), list) else [])
                  if (found := _reset_row(row)) is not None]
        summary = " · ".join((["PRESS"] if any(due for due, *_ in resets) else [])
                             + parts + ([f"next {len(nexts)}"] if nexts else []))
        shapes = [f"{shape} {n}" for shape, n in (digest.get("shapes") or [])[:3]
                  if isinstance(shape, str) and isinstance(n, int)]
        share, nexts_cut = (len(rows), len(nexts)) if back else (DIGEST_SHARE, REPLICA_SHOWN)
        shown = [entry for list in order if list != "next"
                 for entry in [entry for entry in rows if entry["list"] == list][:share]] + nexts[:nexts_cut]
        more = len(rows) - len(shown)
        lines = [{"id": DIGEST, "text": [[f" ◇ digest {_replica_when(digest)}{', read' if back else ''}: ", "bold"],
                                         [summary or "nothing", ""]],
                  "help": _help("The last digest read, brought back by :replica with every row." if back else
                                "replica's digest, the standing view: what could close (a live check to read or do), "
                                "what's stalled or diminishing, and what's your turn.",
                                _bold("Picking this line puts it away." if back else
                                      "Picking this line marks it read; picking one below selects its item and dims it."),
                                "" if back else
                                "handoff counts the items one or two loop-contract parts short, all in another list too"
                                + (f" (the most: {', '.join(shapes)})" if shapes else "") + ".",
                                f"… {more} more." if more > 0 else "")}]
        for n, (due, text, help) in enumerate(resets):  # no item, never _shown (replica 036)
            self.replica_keys[f"{DIGEST_RESET}{n}"] = (digest["id"], f"reset:{n}")
            picked = (digest["id"], f"reset:{n}") in self.replica_picked
            lines.append({"id": f"{DIGEST_RESET}{n}",
                          "text": [[" ⚡ " if due else " ↻ ", "dim" if picked else styles.get("ready" if due else "waiting", "")],
                                   ["reset ", "dim"], [text, "dim" if picked else ""]],
                          "help": _help(help, f"From replica's digest {digest['id']}; picking this line dims it, "
                                        "and the heading marks the digest read.")})  # the how first (replica 036)
        notes = {note.relpath: note for note in self.notes}
        style = {"close": styles.get("done", "")}
        for n, entry in enumerate(shown):
            if (found := _replica_entry(entry)) is None:
                continue
            path, text = found
            line_id = f"{DIGEST_ROW}{n}"
            if path in notes:
                self.replica_items[line_id] = path
            key = (f"next:{path.split('/')[0]}" if entry["list"] == "next" else
                   entry["id"] if isinstance(entry.get("id"), str) else f"{digest['id']}:{entry['list']}:{path}")
            if not back:
                self._shown(digest["id"], key)
            self.replica_keys[line_id] = (digest["id"], key)
            picked = (digest["id"], key) in self.replica_picked
            lead, end = self.turn_row(notes.get(path), picked, styles) if entry["list"] == "pierre" else \
                ([[DIGEST_LISTS[entry["list"]], "dim" if picked else style.get(entry["list"], "")]], [])
            lines.append({"id": line_id, "text": [*lead, [f"{_replica_name(path)} ", "dim"],
                                                  [text, "dim" if picked else ""], *end],
                          "help": _help([[f"From replica's digest {digest['id']}, {entry['list']}: ", ""], [path, "bold"],
                                         [".", ""]], "Picking this line selects it; the heading marks the digest read.",
                                        text)})
        return lines

    def _shown(self, report: str, key: str) -> None:
        """Note that the Overview drew `report`'s row `key` (work/137): a
        change report's `<kind>:<path>` (a Decide's `decides:<path>:<line>`),
        a digest's line id or `next:<project>`, each once."""
        keys = self.replica_shown.setdefault(report, [])
        if key not in keys:
            keys.append(key)

    def read_replica_reports(self, how: str, digest: bool = False) -> None:
        """Mark the unread change reports read, or with `digest` the digest
        (mark_replica_read), `how` heading or row, and that Overview group
        goes; the other stays unread."""
        reports = [report for report in self.replica if _is_digest(report) == digest]
        self.replica = [report for report in self.replica if _is_digest(report) != digest]
        # What :replica brought back is older than this read: it would come back once it went (work/171).
        self.replica_back = [report for report in self.replica_back if _is_digest(report) != digest]
        if not reports:
            return
        root, shown = self.vault.root, dict(self.replica_shown)
        self.run_worker(lambda: mark_replica_read(reports, how, root, shown), thread=True, group="replica",
                        exit_on_error=False)
        self.reload(quiet=True)

    def pick_replica_row(self, id: str, digest: bool) -> None:
        """A replica row picked (work/171): drawn dim, and its group stays
        unread, only its heading reads it. Its read rows are written as
        before, `how` row, for replica's harvest, which reads them as the
        rows shown (mark_replica_read without mark); none for a group
        `:replica` brought back."""
        if (key := self.replica_keys.get(id)) is not None:
            self.replica_picked.add(key)
        if not self.replica_backed(digest):
            reports = [report for report in self.replica if _is_digest(report) == digest]
            root, shown = self.vault.root, dict(self.replica_shown)
            self.run_worker(lambda: mark_replica_read(reports, "row", root, shown, mark=False), thread=True,
                            group="replica", exit_on_error=False)
        self.reload(quiet=True)

    def replica_backed(self, digest: bool) -> bool:
        """Whether the digest's group, or the reports', shows what `:replica`
        brought back (replica_back) rather than an unread one."""
        return (not any(_is_digest(report) == digest for report in self.replica)
                and any(_is_digest(report) == digest for report in self.replica_back))

    def put_replica_away(self, digest: bool) -> None:
        """The heading of a group `:replica` brought back picked: it goes,
        and nothing is read again."""
        self.replica_back = [report for report in self.replica_back if _is_digest(report) != digest]
        self.reload(quiet=True)

    def bring_back_replica(self) -> None:
        """`:replica` (work/171): the last change report and digest read,
        by palace's replica.json, shown again with every row where no unread
        one of their kind is, so what a pick took away can be read again."""
        state = _read_replica_state()
        read = state.get("read") if isinstance(state.get("read"), str) else None
        seen = state.get("digest") if isinstance(state.get("digest"), str) else read
        reports = read_replica()
        back = [report for report in reports if read and not _is_digest(report) and report["id"] <= read][-1:]
        back += [report for report in reports if seen and _is_digest(report) and report["id"] <= seen][-1:]
        self.replica_back = back
        if not back:
            self.app.notify("No replica report read yet")
        self.reload(quiet=True)

    def wrap_done(self) -> None:
        """Wrap or park the idle sessions whose conversation has handed off,
        as the README's Claude's pane has it (park_reason): its program
        stops, and selecting the item again carries the session on. A
        session parked while shown is offered again in Claude's pane. Those
        parked on an item finished since go (unpark_finished)."""
        self.unpark_finished()
        sessions = self.app.sessions
        self.started_as = {key: self.started_as[key] if key in self.started_as else self.mark_of(key) for key in sessions}
        for key, state in list(sessions.items()):
            if state != "idle" or (reason := self.park_reason(key)) is None:
                continue
            shown = self.app.claude
            self.app.end_claude(key)
            if reason in FINISHED:
                self.select_top(key)
            elif shown is not None and shown[0] == key:
                self.app.show_claude(*shown)

    def select_top(self, closed: str) -> None:
        """Once the session on `closed` has ended, by you (/exit, Ctrl-d,
        not /clear) or palace's wrap of its item, and the list's selection
        is on that item, select the first work item in the Overview that
        wants you (TOP_TIERS, each in the Overview's order): a session
        waiting on you, the longest wait first; then one that asks, whose
        job died, whose wait is over, that waits for your answer or your
        go; then a session parked or cut off; then one doing, then open.
        What waits on something else (a session at work, a job, a day, an
        item or an event) is passed over, as are the closed one and an item
        the list hides; with none left, the selection stays (work/110)."""
        if self.current is None or str(self.current.path) != closed:
            return
        notes = {note.relpath: note for note in self.notes}
        tiers: list[tuple[int, Note]] = []
        for line in self.overview()["lines"]:
            note = notes.get(str(line.get("id") or ""))
            if note is None or not WORK_ITEM.search(note.relpath) or str(note.path) == closed:
                continue
            session = self.app.sessions.get(str(note.path))
            reason = "session" if session in ("idle", "asks") else None if session else self.overview_reason(note)
            tier = next((i for i, reasons in enumerate(TOP_TIERS) if reason in reasons), None)
            if tier is not None:
                tiers.append((tier, note))
        for _, note in sorted(tiers, key=lambda entry: entry[0]):
            if self.select_path(str(note.path), quiet=True):
                return

    def mark_of(self, key: str) -> str | None:
        """The mark of the item a session's key names, if palace lists it."""
        note = next((n for n in self.notes if str(n.path) == key), None)
        return self.mark(note) if note is not None else None

    def park_reason(self, key: str) -> str | None:
        """Why the idle session `key` parks now, else None: its status for
        an item done or dropped, and pushed (finished), or for one that
        turned ready or running while the session ran (it handed off),
        once its file is written back (committed); and, once idle for Palace → Park idle
        sessions after, its status for one waiting, ready or running
        (written back too), or "project" for a session on a project. None
        while it hosts work that dies with it (claude.hosts_work)."""
        if hosts_work(self.app.claude_states.get(key) or {}):
            return None
        note = next((n for n in self.notes if str(n.path) == key), None)
        if note is not None:
            if self.finished(note):
                return note.status
            mark = self.mark(note)
            if mark not in ("ready", "running", "waiting"):
                return None
            handed_off = mark != "waiting" and self.started_as.get(key) != mark
            if not handed_off and not self.idle_long(key):
                return None
            return mark if done_states([note.path], self.git_roots).get(note.path) != "to commit" else None
        if WORK_ITEM.search(key) or not Path(key).is_dir():
            return None  # an item palace doesn't list, such as one hidden by a search
        return "project" if self.idle_long(key) else None

    def finished(self, note: Note) -> bool:
        """Whether a work item is done or dropped, committed and pushed (a
        done one shows violet), so the conversation on it is over."""
        return note.status in FINISHED and self.done_states.get(note.path) == "done"

    def idle_long(self, key: str) -> bool:
        """Whether session `key` has been idle for Palace → Park idle
        sessions after (never, at 0)."""
        minutes = self.pref(("claude", "park_after"), PARK_AFTER)
        since = self.app.session_since.get(key)
        return bool(minutes) and since is not None and time.time() - since >= minutes * 60

    def find_item(self, spec: str) -> Note | None:
        """The note `spec` names on the command line: its path in the
        vault, with or without .md, or a work item as PROJECT NNN, such as
        "palace 020", as the Overview shows it. When none is found and the
        vault changed since it was read, as when hill-ops's strip names an
        item it has just filed, the vault is read again with that note
        selected, since a reload keeping the old selection would move the
        cursor back after the command selects it."""
        note = self._find_item(spec.strip(), self.notes)
        if note is None and self.vault.root.is_dir() and self.vault.stamp() != self.vault_stamp:
            if (fresh := self._find_item(spec.strip(), _work_notes(self.vault.notes()))) is not None:
                self.reload(select=fresh.relpath, quiet=True)
                note = self._find_item(spec.strip(), self.notes)
        return note

    def _find_item(self, spec: str, notes: list[Note]) -> Note | None:
        if m := re.fullmatch(r"(\S+)\s+(\d+)", spec):
            return next((n for n in notes if n.relpath.startswith(f"{m[1]}/work/")
                         and (number := WORK_ITEM.search(n.relpath)) and int(number[1]) == int(m[2])), None)
        try:
            relpath = Path(spec).expanduser().resolve().relative_to(self.vault.root.resolve()).as_posix()
        except ValueError:
            relpath = spec
        return next((n for n in notes if n.relpath in (relpath, f"{relpath}.md")), None)

    def command_item(self, spec: str, command: str) -> Note | None:
        """The work item a command acts on: the one `spec` names, else the
        one selected; None, having said why, for anything else."""
        note = self.find_item(spec) if spec else self.current
        if note is None:
            self.notify(f":{command} found no note “{spec}”" if spec else f":{command} needs a work item selected",
                        severity="warning")
            self.app.report(f":{command} found no note" if spec else f":{command} needs a work item selected")
        elif not WORK_ITEM.search(note.relpath):
            self.notify(f":{command} is for work items, and {note.title} isn't one", severity="warning")
            self.app.report(f":{command} is for work items")
            return None
        return note

    def set_status(self, arg: str) -> None:
        """`:set-status STATUS [ITEM]`: the item's status, and its `since:`
        today if the status changed. Once written, it adds its row to the
        folder's goes/<host>.jsonl where the folder has `scan` (record_status,
        work/129): Pierre's input, credited by its item."""
        status, _, spec = arg.partition(" ")
        status = status.casefold()
        if status not in ITEM_STATUSES:
            self.notify(f":set-status takes one of {', '.join(ITEM_STATUSES)}", severity="warning")
            return
        if (note := self.command_item(spec.strip(), "set-status")) is None:
            return
        fields: dict[str, Any] = {"status": status}
        if note.status != status:
            fields["since"] = date.today()
        try:
            self.vault.update(note, fields)
        except OSError as e:
            self.notify(f"Can't change {note.title}: {e.strerror}", severity="error")
            self.app.report(f"can't change a work item's status: {e.strerror}")
            return
        root = self.vault.root
        if "scan" in scripts(root):
            record_status(root, note.relpath, status, this_host())
        self.notify(f"{note.title}: {status}")
        self.reload()

    def band_asked(self, key: str, line: str) -> None:
        """Run the command line a click in the band of `key`'s session wrote
        (claude.band_line, hill work/159): `set-status STATUS` sets that
        session's own item's status, as :set-status does; an ITEM the line
        names is ignored. `select` selects that item, and the preview
        follows, but Claude's pane stays where it is, as for a note Claude
        names in $PALACE_SELECT (work/166); words after it are ignored.
        Anything not on claude.ASKABLE, or for a desk session (a folder),
        says so and runs nothing. One that runs is a click in Claude's pane
        in hill-ops's log (`used`, part Claude), so audit/check.py can count
        it (work/157); set_status, with an underscore, as the log takes no
        hyphen."""
        command, _, arg = line.partition(" ")
        if command not in ASKABLE:
            self.notify(f"Claude's band asked for “{command}”, which palace doesn't take from it", severity="warning")
            self.app.report("Claude's band asked for something palace doesn't take from it")
            return
        if command == "select":
            if not WORK_ITEM.search(key):
                self.notify("Claude's band asked to select its item, but its session is on no work item",
                            severity="warning")
                self.app.report("Claude's band asked to select its item, but its session is on no work item")
                return
            self.app.used("select", "click", "Claude")
            self.select_path(key, asked="Claude's band asked", follow=False)
            return
        status = (arg.split() or [""])[0].casefold()
        if status not in ITEM_STATUSES:
            self.notify(f"Claude's band asked for a status palace doesn't have: “{status}”", severity="warning")
            self.app.report("Claude's band asked for a status palace doesn't have")
            return
        if not WORK_ITEM.search(key):
            self.notify("Claude's band asked for a status, but its session is on no work item", severity="warning")
            self.app.report("Claude's band asked for a status on no work item")
            return
        self.app.used("set_status", "click", "Claude")
        self.set_status(f"{status} {key}")

    def select_path(self, path: str, asked: str = "Claude asked", follow: bool = True, quiet: bool = False) -> bool:
        """Select the note at `path` in the list, as Claude asks through
        $PALACE_SELECT, or a pick in the Overview: the preview follows it,
        and Claude's pane too unless not to `follow`. One the list hides,
        outside the vault or not a note, says so instead, `asked` saying who
        asked, unless `quiet`, and gives False. A note the list shows
        already, its folders open, is selected without rebuilding the list."""
        try:
            relpath = Path(path).resolve().relative_to(self.vault.root.resolve()).as_posix()
        except ValueError:
            relpath = None
        note = next((n for n in self.notes if n.relpath == relpath), None)
        if note is None:
            if not quiet:
                self.notify(f"{asked} to select a note palace doesn't have: {path}", severity="warning")
                self.app.report(f"{asked} to select a note palace doesn't have")
            return False
        # Leaving the map rebuilds the list, so the note is selected in that.
        mapped = self.in_map
        if mapped:
            self.action_toggle_map()
        if note not in self.visible_notes():
            if not quiet:
                self.notify(f"{asked} to select {note.title}, which the list hides now "
                            "(a filter, the zoom, or List → Hide done items)", severity="warning")
                self.app.report(f"{asked} to select a note the list hides")
            return False
        if not follow:
            self.app.claude_held = str(note.path)
        tree = self.query_one("#notes", NotesTree)
        if not mapped and (leaf := _shown_leaf(tree.root, note)) is not None and tree.last_line >= 0:
            _move_to(tree, leaf)
        else:
            self.build_tree(note.relpath)
        return True

    def reveal(self, relpath: str) -> None:
        """Open the folders around a note that's being selected."""
        folder, opened = relpath.rpartition("/")[0], False
        while folder:
            if folder in self.collapsed:
                self.collapsed.discard(folder)
                opened = True
            folder = folder.rpartition("/")[0]
        if opened:
            self.save_collapsed()

    def save_collapsed(self) -> None:
        self.set_pref(("notes", "collapsed"), sorted(self.collapsed), [])

    def _move_cursor(self, node: TreeNode | None, scroll: float | None = None, lost: bool = False) -> None:
        """Move the list's cursor to `node`, else the first note, and show
        it; or, given the list's `scroll` from before it was rebuilt, scroll
        back there and leave the preview alone, if `node` is there. `lost`:
        the note selected left the list, so the first note is held
        (claude_held) and Claude's pane stays on the session you may be
        typing in (work/125)."""
        tree = self.query_one("#notes", NotesTree)
        self.placed = True
        if scroll is not None and node is not None:
            tree.scroll_to(y=scroll, animate=False, immediate=True)
            _move_to(tree, node)
            return
        if node is None:
            node = self._first_note(tree.root) or next(iter(tree.root.children), None)
        if lost and node is not None and isinstance(node.data, Note):
            self.app.claude_held = str(node.data.path)
        if node is not None:
            _move_to(tree, node)
        self.show_preview(self.current)
        self.keep_place()

    def _first_note(self, node: TreeNode) -> TreeNode | None:
        """The first note on screen: none inside closed folders."""
        for child in node.children:
            if isinstance(child.data, Note):
                return child
            if isinstance(child.data, Folder) and child.is_expanded:
                found = self._first_note(child)
                if found is not None:
                    return found
        return None

    def empty_message(self) -> str:
        if self.day is not None:
            return f"No notes changed on {self.day:%a %d %b}"
        if self.search_text:
            return f"No titles contain “{self.search_text}”"
        if self.work_filter == "progress":
            return "No work items in progress"
        if self.work_filter == "hidden":
            return "No done items hidden (settings: List → Hide done items)"
        if self.work_filter is not None:
            return f"No work items {self.work_filter}"
        return "No notes yet: press n to write one"

    def update_header(self) -> None:
        count = len(self.notes)
        parts = [f"palace · {_home_relative(self.vault.root)}", f"{count} note{'s' * (count != 1)}"]
        if self.git_line:
            parts.append(self.git_line)
        if self.day is not None:
            parts.append(f"changed on {self.day:%a %d %b}")
        if self.search_text:
            parts.append(f"titles with “{self.search_text}”")
        if self.work_filter == "progress":
            parts.append("work in progress")
        elif self.work_filter == "hidden":
            parts.append("hidden done items")
        elif self.work_filter is not None:
            parts.append(f"work items {self.work_filter}")
        if self.zoom is not None and self.zoomed is not None and self.zoom_style == "only":
            parts.append(f"zoomed on {len(self.zoom)}")
        if self.map_root is not None:
            parts.append(f"map from {self.map_root.title}{self.where(self.map_root).rstrip('/')}")
        # A repo stuck on sync comes first, then a restart pending, where the line is never cut
        # off; a click on its chip merges and pushes it, on its machine (work/169).
        header = Text(no_wrap=True, overflow="ellipsis")
        chips = self.sync.get("chips") or []
        self.app.sync_fixed &= {(chip.repo, chip.host) for chip in chips}  # a row sync dropped: its chip goes
        for n, chip in enumerate(chips[:STUCK_SHOWN]):
            pushed = (chip.repo, chip.host) in self.app.sync_fixed
            style = Style(dim=True) if pushed else Style.parse(PENDING)
            header.append(f"{self.app.sync_fix_words(chip)}", style=style + Style(meta={"@click": f"app.sync_fix({n})"}))
            header.append(" · ")
        if len(chips) > STUCK_SHOWN:
            header.append(f"+{len(chips) - STUCK_SHOWN} more", style=Style(dim=True))
            header.append(" · ")
        header.append(parts[0])
        if restart := self.app.restart_text():
            header.append(" · ")
            header.append_text(restart)
        if pausing := self.app.pause_text():
            header.append(" · ")
            header.append_text(pausing)
        if claiming := self.app.claim_text():
            header.append(" · ")
            header.append_text(claiming)
        header.append(" · " + parts[1])
        if self.hidden_done and not self.filtering:
            # A chip: a click shows them (work/165).
            header.append(" · ")
            header.append(f" {self.hidden_done} done hidden ", style=Style(dim=True, meta={"@click": "screen.show_hidden"}))
        if parts[2:]:
            header.append(" · " + " · ".join(parts[2:]))
        self.query_one("#header", Static).update(header)
        go = self.query_one("#go-line", GoLine)
        if (summary := self.go_summary()) is not None:
            go.update(Text.assemble(*((text, Style.parse(style) if style else "") for text, style in summary),
                                    no_wrap=True, overflow="ellipsis"))
        go.display = summary is not None

    def pane_keys(self, keys: list[Key]) -> list[Key]:
        """The keys for a pane's key line: inside hill-ops, without those for the
        whole app, which hill-ops's strip shows."""
        if self.app.client is None:
            return keys
        return [key for key in keys if key.action not in APP_ACTIONS]

    def update_keys(self) -> None:
        filtered = self.filtering
        if self.in_map:
            item = self.current_item
            missing = isinstance(item, MapItem) and item.kind == "missing"
            list_keys = MISSING_KEYS if missing else MAP_KEYS
        else:
            list_keys = [*([CLEAR_FILTER] if filtered else []), *LIST_KEYS]
        self.query_one("#list-keys", Keyline).set_keys(*self.pane_keys(list_keys))
        self.query_one("#calendar-keys", Keyline).set_keys(
            *self.pane_keys([*([CLEAR_FILTER] if self.day is not None else []), *CALENDAR_KEYS])
        )

    # -- the links map --

    def home_note(self) -> Note | None:
        """The vault's home note: one titled Root, Home, Index or Start here,
        the one nearest the top of the vault first (a project's own Root.md
        never beats ~/projects/Home.md), else the note with the most links."""
        homes = [n for n in self.notes if n.title.casefold() in HOME_TITLES]
        if homes:
            return min(homes, key=lambda n: (n.relpath.count("/"), HOME_TITLES.index(n.title.casefold())))
        return max(self.notes, key=lambda n: len(self.graph.links_from(n)), default=None)

    def where(self, note: Note) -> str:
        """The note's folder, when its title alone doesn't say which note it is
        (a README in each project, say)."""
        if self.title_counts[note.title.casefold()] > 1 and note.folder:
            return f"  {note.folder}/"
        return ""

    def named(self, note: Note) -> str:
        """The note as the preview names it: its title, or, when its title
        alone doesn't say which note it is (where's rule), its
        folder-relative path, `projects/hill/README` (work/161)."""
        if self.where(note):
            return f"{note.folder}/{note.title}"
        return note.title

    def map_label(self, note: Note) -> Text:
        label = Text(note.title)
        label.append(self.where(note), style="dim")
        count = len(self.graph.links_from(note))
        if count:
            label.append(f"  {count} link{'s' * (count != 1)}", style="dim")
        return label

    def show_map(self, root: Note | None, select: str | None = None) -> None:
        self.query_one("#notes").add_class("-hidden")
        self.query_one("#search").remove_class("-shown")
        tree = self.query_one("#map", MapTree)
        tree.remove_class("-hidden")
        self.build_map(root, select)
        tree.focus()

    def build_map(self, root: Note | None, select: str | None = None,
                  keep: tuple | None = None, preview: bool = True) -> None:
        """The map from `root`: its links, one level further opened, with
        who links to it at the top (and, from the home note, the notes
        nothing links to at the end)."""
        tree = self.query_one("#map", MapTree)
        scroll = tree.scroll_y
        tree.clear()
        self.map_root = root
        if root is None:
            tree.root.set_label(Text("No notes yet: press n to write one", style="dim"))
            tree.root.data = MapItem("group")
            self.update_keys()
            return
        label = Text.assemble((root.title, "bold"), (self.where(root), "dim"))
        tree.root.set_label(label)
        tree.root.data = MapItem("note", root, path=(root.relpath,))
        linked_from = self.graph.links_to(root)
        if linked_from:
            count = len(linked_from)
            self._add_group(tree.root, "from", f"↖ linked from {count} note{'s' * (count != 1)}", linked_from, root)
        self.fill(tree.root, open_children=True)
        if root is self.home_note():
            unlinked = self.graph.unlinked(exclude=root)
            if unlinked:
                self._add_group(tree.root, "unlinked", f"not linked from anywhere ({len(unlinked)})", unlinked, root)
        tree.root.expand()
        target = self._find_key(tree.root, keep) if keep else None
        if target is None and select:
            target = self._find(tree.root, select)
        self.call_after_refresh(self._move_map_cursor, target, None if preview else scroll)
        self.update_keys()

    def map_key(self, item: MapItem) -> tuple:
        """What identifies a map branch across rebuilds: its path from the root."""
        return ("group", item.target, *item.path) if item.kind == "group" else item.path

    def _add_group(self, parent: TreeNode, name: str, label: str, notes: list[Note], root: Note) -> None:
        item = MapItem("group", target=name, path=(root.relpath,))
        group = parent.add(Text(label, style="dim"), data=item, expand=self.map_key(item) in self.map_open)
        for note in notes:
            self._add_note(group, note, (root.relpath,))

    def _add_note(self, parent: TreeNode, note: Note, path: tuple[str, ...], open_by_default: bool = False) -> None:
        """A note under `parent`: open if opened by hand before, or by default
        (the root's own links) unless closed by hand."""
        if note.relpath in path:
            parent.add_leaf(Text("↺ " + note.title + self.where(note), style="dim"), data=MapItem("cycle", note, path=path))
            return
        item = MapItem("note", note, path=(*path, note.relpath))
        has_links = bool(self.graph.links_from(note))
        key = self.map_key(item)
        shown = has_links and key not in self.map_closed and (open_by_default or key in self.map_open)
        node = parent.add(self.map_label(note), data=item, allow_expand=has_links, expand=shown)
        if shown:
            self.fill(node)

    def fill(self, node: TreeNode, open_children: bool = False) -> None:
        """Add a note's links under it, the first time it's opened."""
        item = node.data
        if not isinstance(item, MapItem) or item.kind != "note" or item.filled or item.note is None:
            return
        item.filled = True
        for link in self.graph.links_from(item.note):
            if link.note is None:
                label = Text.assemble((link.target, "italic"), ("  no note yet", "dim"))
                node.add_leaf(label, data=MapItem("missing", target=link.target, path=item.path, file=link.path or ""))
            else:
                self._add_note(node, link.note, item.path, open_children)

    def _find(self, node: TreeNode, relpath: str) -> TreeNode | None:
        """The first visible node for a note: none inside closed branches."""
        item = node.data
        if isinstance(item, MapItem) and item.note is not None and item.note.relpath == relpath:
            return node
        if node.is_expanded:
            for child in node.children:
                found = self._find(child, relpath)
                if found is not None:
                    return found
        return None

    def _find_key(self, node: TreeNode, key: tuple) -> TreeNode | None:
        """The visible map node at a branch (`map_key`), if it's still there."""
        if isinstance(node.data, MapItem) and self.map_key(node.data) == key:
            return node
        if node.is_expanded:
            for child in node.children:
                found = self._find_key(child, key)
                if found is not None:
                    return found
        return None

    def _move_map_cursor(self, node: TreeNode | None, scroll: float | None = None) -> None:
        """As _move_cursor, for the map."""
        tree = self.query_one("#map", MapTree)
        self.placed = True
        if scroll is not None and node is not None:
            tree.scroll_to(y=scroll, animate=False, immediate=True)
            _move_to(tree, node)
        else:
            _move_to(tree, node if node is not None else tree.root)
            self.show_preview(self.current)
        self.update_keys()
        self.keep_place()

    def create_missing(self, item: MapItem) -> None:
        """Create the note a link points to (at the linked path, for a
        Markdown link), then open it."""
        folder, _, name = item.file.rpartition("/")
        title = Path(name).stem if item.file else item.target
        try:
            note = self.vault.create(title, folder)
        except OSError as e:
            self.notify(f"Can't create the note: {e.strerror}", severity="error")
            self.app.report(f"can't create a note: {e.strerror}")
            return
        self.reload(select=note.relpath)
        self.app.call_after_refresh(self.open_note, note)

    # -- preview --

    def note_info(self, note: Note | None) -> dict[str, Any]:
        """What the preview shows of a note, as the preview's pane hears
        it: its title, folder (when the title alone doesn't say which note
        it is), when it changed, tags, links each way and body; for a done
        item "to push", the commits that keep it so (push_lines), in that
        mark's colour; its frontmatter as written, with Preview →
        Frontmatter shown (_frontmatter), and `status:`'s mark colour; a work
        item's status (status_of) and next step, for a click to act on
        (next_step); its path and
        the folder micro runs in for it, for Claude on the note; and, once
        its 🤍 was clicked, its dead job (`job`, ask_job); for a project's
        desk, replica's rows for the project (`desk`, desk_info); an item's
        open timed Decides, each a click that rules it (`decide`,
        decide_info, work/179). Nothing for no note."""
        if note is None:
            return {}
        meta, fields = "", {}
        screen = note.path.suffix not in MARKDOWN  # a screen capture, `.ans` (hill-ops work/053)
        try:
            text = note.path.read_text(errors="replace")
        except OSError as e:
            body = f"*Can't read this note: {e.strerror}*"
        else:
            fields, body = ({}, text) if screen else parse(text)
            if not screen and self.pref(("notes", "frontmatter"), False):
                meta = _frontmatter(text, body)
        mark = self.mark(note)
        return {
            "screen": screen,
            "frontmatter": meta, "status_style": self.mark_styles().get(mark, "") if mark else "",
            "next": self.next_step(note, fields), "status": self.status_of(note, fields),
            "title": note.title, "where": self.where(note), "modified": f"{note.modified:%d %b %Y %H:%M}",
            "tags": list(note.tags),
            "links_to": [self.named(l.note) if l.note else f"{l.target} (no note yet)" for l in self.graph.links_from(note)],
            "linked_from": [self.named(n) for n in self.graph.links_to(note)],
            "to_push": self.push_lines(note), "to_push_style": self.mark_styles()["to push"],
            "body": body, "path": str(note.path), "cwd": str(self.work_dir(note)),
        } | ({"contract": contract} if (contract := self.contract_of(note, fields)) else {}) \
          | ({"contract_why": True} if contract and self.meant_to_run(fields) else {}) \
          | ({"job": self.job_shown[1]} if self.job_shown and self.job_shown[0] == str(note.path) else {}) \
          | ({"desk": desk} if (desk := self.desk_info(note)) else {}) \
          | ({"decide": decide} if not screen and (decide := self.decide_info(note, fields, body)) else {})

    def decide_info(self, note: Note, fields: dict, text: str) -> list[dict]:
        """A work item's open timed Decides in Before (go.timed_decides),
        each {instant, option, question}, for a click that rules it with its
        option (decide_pick, work/179): none for a note that isn't an item,
        a sample, an item done or dropped, a mirror's, where palace commits
        nothing, or a loop item, whose driver fires its run only on its own
        tick (179's Decide). Untimed ones keep *decide N❓*'s click."""
        if not WORK_ITEM.search(note.relpath) or _is_sample(note) or "loop" in fields \
                or fields.get("status") in ("done", "dropped") or self.app.claude_mirror(str(note.path)):
            return []
        decides = [{"instant": instant, "option": option, "question": question}
                   for instant, option, question in timed_decides(text)]
        self.decide_shown = (note.relpath, decides)
        return decides

    def decide_pick(self, n: int) -> None:
        """A click on the item's timed Decide `n` in the preview (work/179):
        ask, as :go does, then rule it with its option (App.rule_decide)."""
        relpath, decides = self.decide_shown
        if self.current is None or self.current.relpath != relpath or not 0 <= n < len(decides):
            return
        note, decide = self.current, decides[n]

        def answered(value: str | None) -> None:
            if value is not None and value.strip().casefold() not in ("", "n", "no"):
                self.app.rule_decide(note, decide["instant"], decide["option"])

        self.app.ask(f"Rule {note.title}'s timed Decide now with “{decide['option']}”? Ret yes, Esc no",
                     "yes", answered)

    def contract_of(self, note: Note, fields: dict) -> dict | None:
        """What an open work item hands a runner run, the scan's `contract`
        (read_work_contracts, work/132); None for a note, an item done or
        dropped since the scan, or one the scan gives none."""
        if not WORK_ITEM.search(note.relpath) or fields.get("status") in ("done", "dropped"):
            return None
        return self.contracts.get(self.real(note.path))

    @staticmethod
    def meant_to_run(fields: dict) -> bool:
        """Whether the runner is meant to take an item: a `go:`, a `loop:`,
        or `running` (work/183). Only then does the preview say why each
        part of its contract that isn't ✓ falls short; on nearly every
        other item those lines tell it apart from no other."""
        return bool(fields.get("go")) or "loop" in fields or fields.get("status") == "running"


    def desk_info(self, note: Note) -> dict[str, Any] | None:
        """replica's rows for a desk's project (work/141), from its desk.json
        (read_desk): `when` it wrote them, its `rows` (kind, path, why and
        `name`, an item's number in its own project, else as the Overview
        names it) and the desk log's last lines (`log`). None for a note
        that isn't a desk, or a project with neither."""
        if not (match := DESK.match(note.relpath)):
            return None
        entry = (read_desk().get("projects") or {}).get(match[1])
        if not isinstance(entry, dict):
            return None
        rows = [{"kind": str(row.get("kind") or ""), "path": path, "why": str(row.get("why") or ""),
                 "name": number[1] if (number := re.match(rf"^{re.escape(match[1])}/work/(\d+)-", path))
                 else _replica_name(path).removeprefix(f"{match[1]}/work/")}
                for row in entry.get("rows") or [] if isinstance(row, dict) and isinstance(path := row.get("path"), str)]
        log = [{"kind": str(row.get("kind") or ""), "text": str(row.get("text") or "")}
               for row in entry.get("log") or [] if isinstance(row, dict)]
        if not rows and not log:
            return None
        self.desk_shown = (note.relpath, rows)
        return {"when": _replica_when(read_desk()), "rows": rows, "log": log}

    def desk_unread(self, note: Note) -> int:
        """How many rows a desk's project has in replica's desk.json while
        its brief is unread here (palace's replica.json `desks`, by project);
        0 once its preview has shown them (read_desk_brief), for no brief, or
        for a note that isn't a desk."""
        if not (match := DESK.match(note.relpath)):
            return 0
        desk = read_desk()
        entry = (desk.get("projects") or {}).get(match[1])
        rows = entry.get("rows") if isinstance(entry, dict) else None
        brief = desk.get("brief")
        if not isinstance(brief, str) or not isinstance(rows, list) or not rows:
            return 0
        read = _read_replica_state().get("desks")
        return 0 if isinstance(read, dict) and read.get(match[1]) == brief else len(rows)

    def read_desk_brief(self, note: Note, rows: list[dict]) -> None:
        """The desk's preview showed its rows: its brief counts as read in
        palace's replica.json, and the folder's goes/<host>.jsonl, where it
        has `scan`, takes a report-read row, `how` desk, its rows' keys
        `<kind>:<path>` (record_read, as hill 137's), so replica sees it."""
        if not (match := DESK.match(note.relpath)) or not self.desk_unread(note):
            return
        brief = read_desk()["brief"]
        desks = _read_replica_state().get("desks")
        _write_replica_read(desks={**(desks if isinstance(desks, dict) else {}), match[1]: brief})
        if "scan" in scripts(self.vault.root):
            try:
                record_read(self.vault.root, brief, "desk", this_host(), rows=[f"{r['kind']}:{r['path']}" for r in rows])
            except OSError:
                pass
        self.query_one("#notes", NotesTree).refresh()

    def desk_pick(self, n: int) -> None:
        """A click on the desk's row `n` (work/141): select its item, or
        the note its path names."""
        relpath, rows = self.desk_shown
        if self.current is None or self.current.relpath != relpath or not 0 <= n < len(rows):
            return
        self.select_path(str(self.vault.root / rows[n]["path"]), asked="A click on a desk row")

    def status_of(self, note: Note, fields: dict) -> str:
        """A work item's `status:`, which the preview says in words before
        its next step (work/149); none for a note that isn't an item, or a
        sample."""
        if not WORK_ITEM.search(note.relpath) or _is_sample(note):
            return ""
        return str(fields.get("status") or "").strip()

    def next_step(self, note: Note, fields: dict) -> str:
        """A work item's `next:`, which a click in the preview acts on with
        `:work`: none for a note that isn't an item, an item done or dropped,
        or one of a mirror, where palace offers no session (work item 042)."""
        if not WORK_ITEM.search(note.relpath) or fields.get("status") in ("done", "dropped"):
            return ""
        if self.app.claude_mirror(str(note.path)):
            return ""
        return str(fields.get("next") or "").strip()

    def show_preview(self, note: Note | None) -> None:
        info = self.note_info(note)
        self.app.tell_sides("note", **info)
        self.app.follow_note(info)
        self.query_one("#preview-title", Static).update(heading(info, work="app.work_next") if info else "")
        meta = frontmatter(info, "app.work_next")
        self.query_one("#preview-meta", Static).update(meta)
        self.query_one("#preview-frontmatter").set_class(not meta, "-hidden")
        self.query_one("#preview-job", Static).update(job_text(info.get("job"), "app.job_start"))
        self.query_one("#preview-job").set_class(not info.get("job"), "-hidden")
        decide = decide_text(info.get("decide"), lambda n: f"app.decide_pick({n})")
        self.query_one("#preview-decide", Static).update(decide)
        self.query_one("#preview-decide").set_class(not decide, "-hidden")
        desk = desk_text(info.get("desk"), lambda n: f"app.desk_pick({n})")
        self.query_one("#preview-desk", Static).update(desk)
        self.query_one("#preview-desk").set_class(not desk, "-hidden")
        if note is not None and info.get("desk"):
            self.read_desk_brief(note, info["desk"]["rows"])
        show_body(self, info)
        self.query_one("#preview-scroll", VerticalScroll).scroll_home(animate=False)
        self._check_git()

    def ask_job(self, path: str) -> None:
        """A click on an item's 🤍 (work/122): select the item, and show in
        the preview what the scan said of its dead job (job.view); for a
        systemd job, then its state and its journal's last lines from its
        host, read off the screen's thread, and *start again* under them
        (job_start). It stays while the item is selected."""
        target = Path(path).resolve()
        scanned = next((item.get("job") for item in _work_scan().get("items") or []
                        if isinstance(item, dict) and isinstance(item.get("path"), str)
                        and (self.vault.root / item["path"]).resolve() == target), None)
        here = this_host()
        shown = jobs.view(scanned if isinstance(scanned, dict) else {}, here)
        self.job_shown = (path, shown)
        self.select_path(path, asked="A click on 🤍")
        self._show_job(path)
        if shown["reads"] and (job := jobs.parse(shown["name"])) is not None:
            self.run_worker(lambda: self._job_read(path, job, here), thread=True, exclusive=True, group="job",
                            exit_on_error=False)

    def _job_read(self, path: str, job: jobs.Job, here: str) -> None:
        said = jobs.read(job, here, self.app.stopping)
        if not self.app.stopping.is_set():  # palace is exiting: nothing more to show
            self.app.call_from_thread(self._job_said, path, said)

    def _job_said(self, path: str, said: dict) -> None:
        """The host's answer about the job shown: a slower one, for an item
        no longer selected, comes too late. Lines read without an error
        offer *start again*."""
        if self.job_shown is None or self.job_shown[0] != path:
            return
        shown = self.job_shown[1] | {"said": None, "error": None} | said
        if "lines" in said and "error" not in said and "can_start" not in said:
            shown["can_start"] = True
        self.job_shown = (path, shown)
        self._show_job(path)

    def _show_job(self, path: str) -> None:
        if self.current is not None and str(self.current.path) == path:
            self.show_preview(self.current)

    def job_start(self) -> None:
        """A click on *start again* under a dead job: start it on its host
        (job.start), off the screen's thread, then read its lines again;
        after a good start, the scan that makes 🤍 go runs (_job_started)."""
        if self.job_shown is None or not self.job_shown[1].get("can_start"):
            return
        path, shown = self.job_shown
        if (job := jobs.parse(shown.get("name"))) is None:
            return
        here = this_host()
        self._job_said(path, {"said": "starting…", "can_start": False})

        def run() -> None:
            started = jobs.start(job, here, self.app.stopping)
            read = jobs.read(job, here, self.app.stopping) if "error" not in started else {}
            if not self.app.stopping.is_set():  # palace is exiting: nothing more to show
                self.app.call_from_thread(self._job_started, path, job, here, started, read)

        self.run_worker(run, thread=True, exclusive=True, group="job", exit_on_error=False)

    def _job_started(self, path: str, job: jobs.Job, here: str, started: dict, read: dict) -> None:
        """A start's answer: what failed, with *start again* back; or the
        job's new state and lines. The 🤍 comes from the job host's scan, so
        after a good start palace has it read: `:sync`, which brings
        another host's scan here (that host's ran with the start), or `:scan`
        on this one."""
        if "error" in started:
            self.app.report("a dead job didn't start again")
            self._job_said(path, {"error": f"didn't start: {started['error']}", "can_start": True})
            return
        self._job_said(path, read | {"state": started["state"], "can_start": False,
                                     "said": f"started {started['started']}; the 🤍 goes once the scan reads it"})
        if job.host == here:
            self.app.run_script("scan")
        else:
            self.app.run_script("sync", "--pull")

    def _check_git(self) -> None:
        """Look up, off the screen's thread, how the repository of the note
        or folder under the cursor stands against git, for the header."""
        item = self.current_item
        note = self.current
        if note is not None:
            folder = note.path.parent
        elif isinstance(item, Folder):
            folder = self.vault.root / item.path
        else:
            folder = self.vault.root
        self._git_asked = folder
        self.run_worker(lambda: self._git_checked(folder), thread=True, exclusive=True, group="git", exit_on_error=False)

    def _git_checked(self, folder: Path) -> None:
        root = self.vault.root.resolve()
        repo = repo_root(folder)
        state = git_state(repo or folder)
        if repo is not None and root in repo.resolve().parents:
            state = f"{repo.name}: {state}"
        self.app.call_from_thread(self._show_git, folder, state)

    def _show_git(self, folder: Path, state: str) -> None:
        # A slower answer, for where the cursor was before, comes too late.
        if folder == self._git_asked and state != self.git_line:
            self.git_line = state
            self.update_header()

    # -- events --

    @on(Tree.NodeHighlighted, "#notes")
    def note_highlighted(self, event: Tree.NodeHighlighted) -> None:
        data = event.node.data
        if self.job_shown and not (isinstance(data, Note) and str(data.path) == self.job_shown[0]):
            self.job_shown = None  # a move away drops the job: no ssh per arrow key
        self.show_preview(data if isinstance(data, Note) else None)
        self.keep_place()

    @on(Tree.NodeSelected, "#notes")
    def note_selected(self, event: Tree.NodeSelected) -> None:
        """One pane at a time, Ret on a note, or a tap on the one already
        selected, shows hill-ops's Preview tab; a tap that moves to a note
        stays on the list (work/127)."""
        tree = event.node.tree
        moved = getattr(tree, "click_from", None) not in (None, event.node)
        if isinstance(tree, NotesTree):
            tree.click_from = None
        if self.app.one_pane and isinstance(event.node.data, Note) and not moved and self.app.client is not None:
            self.app.client.send("tab.select", tab="view")

    @on(Tree.NodeHighlighted, "#map")
    def map_highlighted(self) -> None:
        self.show_preview(self.current)
        self.update_keys()
        self.keep_place()

    def keep_place(self) -> None:
        """Write where palace is (PLACE), when it moved, so that it starts
        there again, even after a crash."""
        if not self.placed:
            return
        item = self.current_item
        select = item.path if isinstance(item, Folder) else self.current.relpath if self.current else None
        # Where palace starts isn't work of this session, until you move.
        self.moved = self.moved or select != self.start
        project = project_of(select, self.vault.root) if self.moved else None
        if project is not None and self.recent_projects[:1] != [project]:
            self.recent_projects = [project, *(p for p in self.recent_projects if p != project)][:RECENT_PROJECTS]
            _write_label(self.recent_projects[:LABEL_PROJECTS])
        place = {"select": select, "map": self.map_root.relpath if self.map_root else None}
        if place != self.place:
            self.place = place
            _write_place(place)
        self.keep_session()

    def keep_session(self) -> None:
        """Write what this hill-ops instance worked on and its zoom, when
        they changed (_write_session); the ticks are written by change_ticks."""
        session = {"recent": self.recent_projects, "zoom_on": self.zoom_on, "open": self.zoom_open}
        if session != self.session:
            self.session = session
            _write_session(session)

    @on(Tree.NodeExpanded, "#map")
    def map_expanded(self, event: Tree.NodeExpanded) -> None:
        self.fill(event.node)
        if isinstance(event.node.data, MapItem):
            key = self.map_key(event.node.data)
            self.map_open.add(key)
            self.map_closed.discard(key)

    @on(Tree.NodeCollapsed, "#map")
    def map_collapsed(self, event: Tree.NodeCollapsed) -> None:
        if isinstance(event.node.data, MapItem):
            key = self.map_key(event.node.data)
            self.map_closed.add(key)
            self.map_open.discard(key)

    @on(Tree.NodeExpanded, "#notes")
    def folder_opened(self, event: Tree.NodeExpanded) -> None:
        folder = event.node.data
        if isinstance(folder, Folder) and folder.path in self.collapsed:
            self.collapsed.discard(folder.path)
            self.save_collapsed()

    @on(Tree.NodeCollapsed, "#notes")
    def folder_closed(self, event: Tree.NodeCollapsed) -> None:
        folder = event.node.data
        if isinstance(folder, Folder) and folder.path not in self.collapsed:
            self.collapsed.add(folder.path)
            self.save_collapsed()

    @on(ActivityCalendar.DayPicked)
    def day_picked(self, event: ActivityCalendar.DayPicked) -> None:
        self.day = event.day
        self.build_tree()
        self.update_header()

    @on(Input.Changed, "#search")
    def search_changed(self, event: Input.Changed) -> None:
        self.search_text = event.value.strip()
        self.build_tree()
        self.update_header()

    @on(Input.Submitted, "#search")
    def search_submitted(self) -> None:
        self.query_one("#notes", NotesTree).focus()

    def on_descendant_focus(self, _event: events.DescendantFocus) -> None:
        self.show_focus()

    def on_descendant_blur(self, _event: events.DescendantBlur) -> None:
        self.show_focus()

    def show_focus(self) -> None:
        """Highlight the key line of the part that has the focus (CSS makes
        its background lighter); none while palace doesn't have it, since
        Textual then takes the focus from its widgets. Where the focus left
        from under the mouse, the mouse rests (hill-client's Hover)."""
        pane = _pane(self.focused)
        if pane is not self.focused_pane:
            if self.focused_pane is not None:
                self.hover.left(self.focused_pane)
            self.focused_pane = pane
        if pane is not None and self.focused is not None:
            self.pane_focus[str(pane.id)] = self.focused
        for line in self.query(Keyline):
            line.set_class(pane is not None and line.parent is pane, "-active")

    def on_mouse_move(self, event: events.MouseMove) -> None:
        """The focus follows the mouse, lazily (hill-client's Hover): into the part
        it moves over, and, inside hill-ops, into palace's pane from the panes
        beside it, unless hill-ops's strip has the focus, nor for a move made
        before the focus went elsewhere and handled late, while palace was
        busy (`mouse_made`, work/125)."""
        pane = _pane(event.widget)
        if not self.hover.moved(event.screen_offset, pane, pane is not None and pane.has_focus_within):
            return
        if not self.app.app_focus and (self.app.client is None or not self.hover.take_focus(self.app.mouse_made)):
            return
        self.focus_pane(pane)

    def focus_pane(self, pane: Widget) -> None:
        """Give a part the focus: to what had it last there, if it can still
        take it, else to its tree, calendar or preview."""
        widget = self.pane_focus.get(str(pane.id))
        if widget is None or not widget.is_attached or not widget.display or not widget.focusable:
            widget = {"list-pane": self.active_tree(), "calendar-pane": self.query_one(ActivityCalendar),
                      "preview-pane": self.query_one("#preview-scroll")}[str(pane.id)]
        self.set_focus(widget, scroll_visible=False)

    # -- actions --

    def action_edit(self) -> None:
        item = self.current_item
        if isinstance(item, MapItem) and item.kind == "missing":
            self.create_missing(item)
            return
        if isinstance(item, MapItem) and item.kind == "group":
            self.active_tree().cursor_node.toggle()
            return
        if self.current is not None:
            self.open_note(self.current)

    def open_note(self, note: Note) -> None:
        """Edit `note` in micro, then show what changed, including settings
        changed from micro (Alt-,). Inside hill-ops, micro runs over the panes
        beside palace, which stays as it is meanwhile."""

        def edited() -> None:
            self.app.apply_prefs()
            self.apply_settings()
            self.reload(select=note.relpath)

        self.app.start_work(["micro", str(note.path)], cwd=self.work_dir(note), then=edited)

    def work_dir(self, note: Note) -> Path:
        """Where micro, and so Claude's session, runs for `note`: the git
        repository the note is in, when that's inside the vault (a project
        in ~/projects, say); else its project, the top-level folder it's in;
        else the vault itself."""
        root = self.vault.root.resolve()
        repo = repo_root(note.path.parent)
        if repo is not None and (repo.resolve() == root or root in repo.resolve().parents):
            return repo
        if "/" in note.relpath:
            return self.vault.root / note.relpath.split("/")[0]
        return self.vault.root

    def action_new_note(self, title: str | None = None) -> None:
        """A new note, in the folder under the cursor, named `title`, or
        whatever the answer to "New note title" is."""
        item = self.current_item
        folder = item.path if isinstance(item, Folder) else self.current.folder if self.current is not None else ""

        def create(title: str | None) -> None:
            if not title:
                return
            try:
                note = self.vault.create(title, folder)
            except OSError as e:
                self.notify(f"Can't create the note: {e.strerror}", severity="error")
                self.app.report(f"can't create a note: {e.strerror}")
                return
            self.clear_filters()
            self.reload(select=note.relpath)
            self.app.call_after_refresh(self.open_note, note)

        if title:
            create(title)
        else:
            self.app.ask("New note title" + (f" (in {folder}/)" if folder else ""), "", create)

    def action_rename(self, title: str | None = None) -> None:
        """Rename the selected note to `title`, or to whatever the answer is."""
        note = self.current
        if note is None:
            return

        def rename(title: str | None) -> None:
            if not title or title == note.title:
                return
            try:
                renamed = self.vault.rename(note, title)
            except OSError as e:
                self.notify(f"Can't rename: {e.strerror}", severity="error")
                self.app.report(f"can't rename a note: {e.strerror}")
                return
            self.reload(select=renamed.relpath)

        if title:
            rename(title)
        else:
            self.app.ask(f"Rename “{note.title}” to", note.title, rename)

    def search_for(self, text: str) -> None:
        """Show only notes whose titles contain `text`; all of them for none."""
        if self.in_map:
            self.action_toggle_map()
        search = self.query_one("#search", Input)
        search.value = text
        search.set_class(bool(text), "-shown")
        self.search_text = text.strip()
        self.build_tree()
        self.update_header()
        self.query_one("#notes", NotesTree).focus()

    def use_words(self, action: str, node: TreeNode | None = None) -> dict[str, Any]:
        """What hill-ops's event log may hear of a use in the list besides its
        name (work/113, hill-ops USED_CONTEXT): whether the list was zoomed
        and how many lines it had; for a pick or a fold, what kind of line
        it was on (`node`, else the cursor's), never which; for a work item,
        whether it was your turn and where the Overview lists it (`top`,
        `quiet` below its rule, or `no`); for a fold, which way it goes,
        read before it does."""
        tree = self.query_one("#notes", NotesTree)
        words: dict[str, Any] = {"zoomed": "no" if self.zoomed is None else "yes", "lines": tree.last_line + 1}
        if action not in ("select_cursor", "toggle_node", "tick", "open_session", "job_why"):
            return words
        node = tree.get_node_at_line(tree.cursor_line) if node is None else node
        data = node.data if node is not None else None
        if isinstance(data, Folder):
            words["line"] = "folder" if "/" in data.path else "project"
            if action == "toggle_node":
                words["fold"] = "close" if node.is_expanded else "open"
        elif data is not None and hasattr(data, "relpath"):
            if WORK_ITEM.search(data.relpath):
                words["line"] = "item"
                turn = self.turns.get(data.path.resolve()) or {}
                words["turn"] = "yours" if turn.get("who") == "pierre" else "other"
                reason = self.overview_reason(data)
                words["overview"] = "no" if reason is None else "quiet" if reason in QUIET else "top"
            else:
                words["line"] = "note"
        return words

    def help_section(self) -> str:
        """The help section for the part with focus: List, Map, Calendar,
        Preview or Claude."""
        part = self.focused_part() or "list"
        return "Map" if part == "list" and self.in_map else part.capitalize()

    def settings_group(self) -> str | None:
        """The settings group for the part with focus: its own, or, for the
        Claude pane, which has none, hill-ops's Layout, where its width is."""
        part = self.focused_part()
        return "layout" if part == "claude" else part

    def action_search(self) -> None:
        if self.in_map:
            self.action_toggle_map()
        search = self.query_one("#search", Input)
        search.add_class("-shown")
        search.focus()

    def show_work(self, which: str | None = "progress") -> None:
        """Show only work items in progress, or those with a status or mark
        (STATUSES), or all notes again for None."""
        if which is not None and which != "progress" and which not in STATUSES:
            self.notify(f"No status “{which}”: {', '.join(STATUSES)}", severity="error")
            return
        if self.in_map:
            self.action_toggle_map()
        self.work_filter = which
        self.build_tree()
        self.update_header()
        self.query_one("#notes", NotesTree).focus()

    def action_show_hidden(self) -> None:
        """A click on *N done hidden* in the top line: the done items List →
        Hide done items hides, as `:status hidden` shows them (work/165)."""
        self.show_work("hidden")

    def action_work(self) -> None:
        """Work items in progress, and back to all notes."""
        self.show_work(None if self.work_filter == "progress" else "progress")

    def action_zoom(self) -> None:
        """Zoom the list on the ticked projects and those with a session,
        and back to the whole list, on the same note; only this switches
        the zoom. With none ticked, tick the last projects selected in
        first (List → Zoom on). Back on the whole list, every project folds
        but the one the cursor is in, and those open in the zoom open again
        the next time it's on."""
        if self.in_map:
            self.action_toggle_map()
        zoom = self.zoom
        if zoom is None:
            count = self.pref(("notes", "zoom_on"), 3)
            self.change_ticks(lambda ticks: ticks or zoom_groups(self.recent_projects, self.projects, count))
            if not self.ticks and not self._session_projects():
                self.notify("Zoomed on nothing yet: tick a project (t), or start a session on one")
            self.zoom_on = True
            collapsed = self.collapsed - (self.zoom_projects() & set(self.zoom_open))
        else:
            zoomed = {p for group in zoom for p in group}
            self.zoom_open = sorted(p for p in zoomed if p in self.projects and p not in self.collapsed)
            self.zoom_on = False
            item = self.current_item
            here = project_of(item.path if isinstance(item, Folder) else
                              self.current.relpath if self.current else None, self.vault.root)
            collapsed = self.collapsed | (set(self.projects) - {here})
        if collapsed != self.collapsed:
            self.collapsed = collapsed
            self.save_collapsed()
        self.keep_session()
        self.rebuild()
        self.query_one("#notes", NotesTree).focus()

    def action_tick(self, project: str | None = None) -> None:
        """Tick the project under the cursor, or `project`, into the zoom,
        or out of it; the list and the Overview follow. Unticking the last
        one leaves the zoom on, on the projects with a session or none. A
        project ticked in opens its folder, but not those that count as one
        with it; one ticked out closes it, with them."""
        item = self.current_item
        relpath = item.path if isinstance(item, Folder) else self.current.relpath if self.current else None
        if project is None:
            project = project_of(relpath, self.vault.root)
        if project is None or project not in self.projects:
            self.notify(f"No project “{project}” to tick" if project else "No project under the cursor to tick",
                        severity="warning")
            return
        before = {p for group in self.change_ticks(lambda ticks: tick_groups(ticks, project, self.projects))
                  for p in group}
        after = {p for group in self.ticks for p in group}
        collapsed = (self.collapsed - ({project} & after - before)) | (before - after)
        if collapsed != self.collapsed:
            self.collapsed = collapsed
            self.save_collapsed()
        self.keep_session()
        # On a note in a folder that closed, the cursor goes to the folder,
        # as selecting the note would open it again.
        here = project_of(relpath, self.vault.root)
        self.rebuild(here if here in before - after else None)

    def rezoom(self) -> None:
        """Tick the last projects selected in again, as many as List → Zoom
        on says now, in place of those ticked."""
        count = self.pref(("notes", "zoom_on"), 3)
        self.change_ticks(lambda ticks: ticks and zoom_groups(self.recent_projects, self.projects, count))
        self.rebuild()

    def rebuild(self, select: str | None = None) -> None:
        """Draw the list again, on the same note or folder, or on `select`."""
        item = self.current_item
        self.build_tree(select or (item.path if isinstance(item, Folder) else
                                   self.current.relpath if self.current else None))
        self.update_header()
        if self.app.client is not None:
            self.app.send_overview(self.overview())

    def clear_filters(self) -> None:
        self.search_text = ""
        self.day = None
        self.work_filter = None
        search = self.query_one("#search", Input)
        search.value = ""
        search.remove_class("-shown")
        self.query_one(ActivityCalendar).picked = None

    def action_clear_filter(self) -> None:
        if self.filtering or self.query_one("#search").has_class("-shown"):
            self.clear_filters()
            self.build_tree()
            self.update_header()
            self.query_one("#notes", NotesTree).focus()

    def action_toggle_map(self) -> None:
        note = self.current
        if self.in_map:
            self.map_root = None
            self.query_one("#map").add_class("-hidden")
            self.query_one("#notes").remove_class("-hidden")
            self.build_tree(note.relpath if note else None)
            self.query_one("#notes", NotesTree).focus()
            self.update_header()
            return
        self.clear_filters()
        start = note if note is not None and self.pref(("notes", "map_start"), "home") == "current" else self.home_note()
        self.show_map(start, note.relpath if note else None)
        self.update_header()

    def action_map_here(self) -> None:
        if self.current is not None:
            self.show_map(self.current, self.current.relpath)
            self.update_header()

    def action_map_home(self) -> None:
        self.show_map(self.home_note(), self.current.relpath if self.current else None)
        self.update_header()

    def action_pick_day(self) -> None:
        self.query_one(ActivityCalendar).action_pick()

    def action_toggle_calendar(self) -> None:
        shown = not self.pref(("notes", "calendar"), True)
        self.set_pref(("notes", "calendar"), shown, True)
        self.apply_settings()

    def action_toggle_preview(self) -> None:
        shown = not self.pref(("notes", "preview"), True)
        self.set_pref(("notes", "preview"), shown, True)
        self.apply_settings()
        self.app.send_panes()

    def action_toggle_frontmatter(self) -> None:
        shown = not self.pref(("notes", "frontmatter"), False)
        self.set_pref(("notes", "frontmatter"), shown, False)
        self.show_preview(self.current)

    def action_full_preview(self) -> None:
        """The preview at full width, and back; inside hill-ops, its pane takes
        the whole window, and back."""
        if (pane := self.app.side_pane("preview")) is not None:
            self.app.tmux("select-pane", "-t", pane, ";", "resize-pane", "-Z", "-t", pane)
            return
        left = self.query_one("#left")
        full = not left.has_class("-hidden")
        left.set_class(full, "-hidden")
        preview = self.query_one("#preview-pane")
        preview.styles.width = "1fr" if full else "45%"
        if full:
            preview.remove_class("-hidden")
            self.query_one("#preview-scroll").focus()
        else:
            self.apply_settings()
            self.active_tree().focus()


HINTS = "hints.json"
"""The hints' counts, in palace's state folder (PalaceApp._teach)."""
SYNC_STOPPED = ", before it finished: some repos may not be pulled or pushed"
"""What a sync stopped by quitting or restarting may have left (work/174):
`./sync --pull` goes repo by repo, so one cut off has done some and not
others."""
STOPPED = "stopped.json"
"""What a palace ended by `:restart all` stopped, in palace's state folder,
for the palace that starts to say once (PalaceApp.say_stopped)."""
IDLE_HELD = "restart-idle.json"
"""The pair of commits an idle restart was last tried or kept on, in
palace's state folder, so a restart that comes back on them doesn't loop
(PalaceApp.check_idle_restart)."""
IDLE_NOTICE = 60.0
"""How long palace says it will restart when idle before it does, in seconds."""
RESTART_IDLE_AFTER = 10
"""Palace → Restart when idle after's default, in minutes."""


@functools.cache
def key_labels() -> dict[str, str]:
    """Each action a key of palace's runs, by its name, and the key as the
    strip and the help show it: `{"zoom": "z", "settings": ","}`."""
    labels = {action_name(action): label for label, _, action in APP_KEYS}
    for binding in (*NotesScreen.BINDINGS, *PalaceApp.BINDINGS):
        labels.setdefault(action_name(binding.action), format_key(binding.key))
    for key in PREVIEW_KEYS:
        if key.action:
            labels.setdefault(action_name(key.action), key.key)
    return labels


BARE_ELSEWHERE = ("search",)
"""Commands whose bare line isn't their row's key: `:search` with no text
shows all notes again, Esc's, not `/`'s (shorter_way)."""


def shorter_way(name: str, by: str) -> tuple[str, str] | None:
    """The key that does what a command line or a click did, and its
    action, from docs/actions.md (hints.shorter_way)."""
    if by == "command" and name.strip() in BARE_ELSEWHERE:
        return None
    return hints.shorter_way(name, by, hints.rows(), key_labels())


def side_socket() -> Path:
    """Where palace's side panes join it: in hill-ops's folder for the session,
    or else a private folder of palace's own."""
    # Under palace-loop, the loop's: the same after palace restarts, so the
    # side panes join it again and hill-ops leaves them as they are.
    pid = os.environ.get(LOOP) or str(os.getpid())
    if run := os.environ.get("HILL_RUN"):
        return Path(run) / f"palace-{pid}.sock"
    return Path(tempfile.gettempdir()) / f"palace-{os.getuid()}" / f"{pid}.sock"


def hand(event: events.Event) -> str | None:
    """What of your hand an event is, for palace's record of its stalls: a
    "key", a "click" (the button going down) or a "wheel" notch; None for
    the rest, a move of the mouse among them, which asks nothing of the
    list."""
    if isinstance(event, events.Key):
        return "key"
    if isinstance(event, events.MouseDown):
        return "click"
    if isinstance(event, (events.MouseScrollDown, events.MouseScrollUp)):
        return "wheel"
    return None


def _vault_relpath(root: Path, path: str) -> str | None:
    """`path` from the vault's `root`, as a note's relpath, else None."""
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


class PalaceApp(ChipClicks, App):
    """The notes screen. Its settings are in hill-ops's strip, under it."""

    CSS = LINK_CSS

    BINDINGS = [
        Binding("comma", "settings", "Settings"),
        Binding("question_mark", "help", "Help"),
        Binding("colon", "command", "Command"),
        Binding("space", "tree", "Keys", show=False),
        Binding("q", "quit", "Quit"),
        Binding("alt+c", "claude", "Claude"),
    ]

    async def on_event(self, event: events.Event) -> None:
        # A move read from the terminal; what a screen gets is a copy,
        # stamped as it's made, once palace gets to it (work/125).
        if isinstance(event, events.MouseMove) and not event.is_forwarded:
            self.mouse_made = event.time
        elif (kind := hand(event)) is not None and not event.is_forwarded:
            # Your hand: when it last moved, for the record of reloads, and how long this
            # input waited for palace, when that is long enough to feel (work/181).
            self.hand_at = now = time.monotonic()
            if now - event.time >= stalls.LATE:
                self.stalls.write("late", ms=round((now - event.time) * 1000), kind=kind)
        await super().on_event(event)

    def __init__(self, folder: Path | None = None) -> None:
        super().__init__()
        self.hand_at: float | None = None
        """When palace last got a key, a click or a wheel notch of yours
        (hand), by time.monotonic(); None before the first."""
        self.mouse_made: float | None = None
        """When the last mouse move read from the terminal was made, by
        time.monotonic(): the copy a screen gets is stamped once palace
        gets to it (work/125, as the preview since work/081)."""
        self.prefs = instance_prefs(palace_config_path())
        self.vault = Vault(folder or vault_path(), suffixes=(".md", ".ans"))
        docs = str(README) if README.is_file() else None
        commands, help, tree = offered(self.vault.root)
        version = _version()
        self.client = Client.from_env("palace", str(PROFILE), APP_KEYS, commands, help, docs, tree, version,
                                      tabs=TABS)
        """The channel to hill-ops's strip; None outside hill-ops."""
        self.stalls = stalls.Recorder(state_home() / stalls.FILE, version)
        """palace's record of its own stalls and reloads (stalls.py, work/181)."""
        self.one_pane = False
        """Whether hill-ops shows one pane at a time, as on a phone (its
        `layout.mode`, work/127): no calendar and no preview of palace's own,
        and the list's lines keep to its width."""
        self.tab_mark = ""
        """The mark last put on hill-ops's Claude tab (send_tab_mark); a
        fresh peer starts with none."""
        self.questions: dict[int, Callable[[str | None], None]] = {}
        self.hints: hints.Hints | None = None
        """How often each action was taken the long way (_teach), read at its first."""
        self.go_queue: list[tuple[str, str]] = []
        """The items given a go whose sessions wait to start, with the go's
        kind; each is claimed when its turn comes (go_next)."""
        self.go_claiming: str | None = None
        self.sync_fixing: tuple[str, str] | None = None  # a stuck repo's fix in flight (work/169)
        self.sync_fixed: set[tuple[str, str]] = set()  # pushed, until sync's next run drops its row
        """The item go_next is claiming now, before its session starts."""
        self.go_wait: str | None = None
        """What go_claiming waits on, `claiming` or `checking`, for the top line (claim_text, work/154)."""
        self.go_started: dict[str, list] = {}
        """The sessions a go started, by key: [when, seen answering yet]."""
        self.asked: dict[str, tuple[str, str]] = {}
        """The gos asked from outside the screen (work/186, asked.py) still
        on their way, by item path: (the request's id, who asked)."""
        self.asked_started: dict[str, tuple[str, float]] | None = None
        """The sessions a go asked from outside started, by key: the
        request's id and when, until its hook names the session, or
        ASKED_START passes (take_requests)."""
        """What to do with the answer to each question asked on the strip."""
        self.sides: Sides | None = None
        """The panes palace runs beside it inside hill-ops, and talks to."""
        self.focus_role = "palace"
        """Which of palace's panes had the focus last: "palace", or a side
        pane's role ("preview")."""
        self.clicked: str | None = None
        """The part a click was in, List or Map, when the next action is the
        click's, for hill-ops's event log."""
        self.warned = False
        """A warning or an error was shown while run_action ran an action:
        it couldn't act, for hill-ops's event log (`outcome: noop`)."""
        self.over: Callable[[], None] | None = None
        """What to do once the program hill-ops runs over the side panes, such
        as micro, has exited; None while none runs."""
        self.code: CodeWatch | None = None
        self.pending = False
        """A change to palace's code leaves it a restart pending."""
        self.sides_pending: set[str] = set()
        """The side panes that said they have a restart pending."""
        self.idle_at: float | None = None
        """When palace restarts, idle, once its notice is up (check_idle_restart)."""
        self.idle_seen = 0.0
        """The window's last activity when the notice went up: a newer one keeps palace."""
        self.sessions: dict[str, str] = {}
        """Each session in Claude's pane that runs Claude, by its key (a
        work item's path, else a project's folder): "idle", "answering" or
        "asks", as its hooks say (claude.read_states)."""
        self.session_since: dict[str, float] = {}
        """When each session's state began, for the list's timer."""
        self.session_cold: dict[str, tuple[float, float]] = {}
        """When each session's prompt cache goes cold, and its life
        (claude.cold_at), for the timer's look."""
        self.project_sessions: dict[Path, str] = {}
        """The sessions on a project rather than a work item, by its folder."""
        self.desk_notes: dict[str, Path] = {}
        """The note each session on a project was started on, by its key,
        for its white STAR (claude.desk_note)."""
        self.claude: tuple[str, str] | None = None
        """The session Claude's pane shows, and its folder (claude.talk_key)."""
        self.claude_timer: Timer | None = None
        """Until Claude's pane follows the note selected (CLAUDE_AFTER)."""
        self.claude_held: str | None = None
        """The path of the note Claude selected through $PALACE_SELECT:
        Claude's pane doesn't follow it, and stays on the session that
        asked, until another note is selected (follow_note)."""
        self.claude_states: dict[str, dict] = {}
        self.live_apart: dict[str, dict] = {}
        """The Claude sessions live on this machine that aren't palace's own
        (own_sessions), by id, as claude._live_sessions gives them: read
        with how palace's stand, each CLAUDE_SECONDS (check_claude)."""
        """How each session stood when palace last read them (check_claude)."""
        self.write_backs: dict[str, float] = {}
        """Each session's last question (its `asked`) that palace has seen
        to, by its key: asked for the write-back, or found it committed."""
        self.overview_sent: dict | None = None
        self.hello_at: float | None = None  # the strip's last hello (said_hello), monotonic
        """The overview hill-ops last heard, for its panel's first tab."""
        self.overview_minute = 0
        """The minute the Overview was last made for its timers (check_claude)."""
        self.restarting: int | None = None
        """RESTART or RESTART_ALL once `:restart` asked for it: palace
        exits so, once it's idle."""
        self.stopping = threading.Event()
        """Set as palace exits: the scripts running off the screen stop
        (_run_stoppable), so that palace ends at once (work item 109)."""
        self.scripts_running: dict[str, list[Callable[[], None]]] = {}
        """The scripts `:sync` or `:scan` runs now, by name, each with what
        to do once it's done (run_script)."""
        record = read_record()
        self.paused: dict[str, dict] = {key: entry for key, entry in record.items() if _parked(entry)}
        """The sessions to carry on, by key, until a session runs there
        again (claude.read_record): those `:pause` parked, and those a crash
        cut off (`cut`, keep_record)."""
        self.cut_off: dict[str, dict] | None = {key: entry for key, entry in record.items() if not _parked(entry)}
        """The sessions the record says were running, until palace first
        reads how they stand (keep_record): a crash cut off those that no
        longer do. Read now, before keep_record writes the record anew."""
        self.cut_running: dict[str, int] = {}
        """The sessions a crash cut off whose old program still runs, by key,
        with its pid (claude.programs_on): out of hill-ops's reach after a
        `kill -9` of it, say. Looked for as palace finds them, then each
        minute while there are any (look_cut)."""
        self.cut_looked = False
        """Whether look_cut has looked yet, so that cut_running can be
        trusted (unpark_finished)."""
        self.record_kept: dict[str, dict] | None = None
        """The record of the sessions as palace last wrote it (keep_record)."""
        self.pausing: dict | None = None
        """While `:pause` runs: when it started or last asked (`window`),
        when it typed the write-back into each session (`typed`), when it
        stopped each (`stopped`), and whether its question is open
        (`asking`)."""
        self.pause_said = ""
        """What palace's top line last said of the pause (pause_text)."""

    def get_default_screen(self) -> Screen:
        return NotesScreen()

    def on_text_selected(self, _event: events.TextSelected) -> None:
        copy_selection(self)

    async def on_mount(self) -> None:
        self.apply_prefs()
        self.say_stopped()
        self.stalls.start(asyncio.get_running_loop())
        self.code = CodeWatch()
        self.set_interval(CHECK_SECONDS, self.check_code)
        self.set_interval(CHECK_SECONDS, self.check_idle_restart)
        if self.client is not None:
            self.client.on("settings.changed", self.settings_changed)
            self.client.on("run", self.run_from_strip)
            self.client.on("command", self.run_command)
            self.client.on("answer", self.answered)
            self.client.on("over.done", self.over_done)
            self.client.on("overview.pick", self.overview_picked)
            self.client.on("layout.mode", self.layout_mode)
            self.client.on_hello(self.said_hello)
            self.run_worker(self.client.run(), exit_on_error=False)
            self.sides = Sides(side_socket(), self.side_said, self.sides_changed)
            try:
                await self.sides.start()
            except OSError:
                self.sides = None
                return
            self.tell_sides("theme", name=self.theme)
            for key, entry in read_states().items():
                if not self.claude_runs(entry):
                    forget(key)  # its program has gone, such as with hill-ops
            if (last := shown()) is not None and last[0] in read_states():
                self.claude = last  # hill-ops kept it running: show it again
            self.send_panes()
            self.check_claude()
            self.set_interval(CLAUDE_SECONDS, self.check_claude)

    def exit(self, result: Any = None, return_code: int = 0, message: Any = None) -> None:
        """Exit as Textual does, and stop the scripts running off the screen
        meanwhile: `App.run()` waits for their threads (work item 109). Each
        one stopped is said to hill-ops's event log, the one place it can be
        read once palace has gone, a sync's with what it may have left
        undone (SYNC_STOPPED)."""
        super().exit(result, return_code, message)
        if not self.stopping.is_set():
            why = "restarted" if return_code in (RESTART, RESTART_ALL) else "quit"
            said = [f"{name} stopped: palace {why}" + (SYNC_STOPPED if name == "sync" else "")
                    for name in self.scripts_running]
            for what in said:
                self.report(what)
            if said and return_code == RESTART_ALL:  # the strip goes too: the next palace says it
                try:
                    state_home().mkdir(parents=True, exist_ok=True)
                    (state_home() / STOPPED).write_text(json.dumps(said))
                except OSError:
                    pass
        self.stopping.set()

    def say_stopped(self) -> None:
        """Say once what the palace before stopped as it ended with
        `:restart all` (exit), whose strip went with it (work/174); a plain
        restart keeps the strip, which said it already."""
        try:
            said = json.loads((state_home() / STOPPED).read_text())
            (state_home() / STOPPED).unlink()
        except (OSError, ValueError):
            return
        for what in said if isinstance(said, list) else []:
            if isinstance(what, str):
                self.notify(what, severity="warning")
                self.report(what)

    async def on_unmount(self) -> None:
        self.stopping.set()  # also on a way out that doesn't go through exit()
        for path in list(self.asked):  # gos asked from outside still queued: the queue lives in palace only
            self.asked_ended(path, "refused", why="palace quit before its turn came: not given")
        quit = self.return_code != RESTART  # the sessions end; a restart of palace alone keeps them running
        for key, (rid, _) in (self.asked_started or {}).items() if quit else ():  # started, never named
            got = read_answer(rid) or {}
            answer_asked(rid, "failed", **{k: v for k, v in got.items() if k not in ("id", "at", "state", "why")},
                         why=f"palace quit before {Path(key).stem}'s session said it started")
        self.stalls.stop()
        if self.return_code in (0, RESTART_ALL) and self.record_kept is not None:
            # Quit, the sessions end with hill-ops: the record keeps only those
            # :pause parked. A restart of palace alone keeps them running.
            write_record(self.paused | (self.park_restarted() if self.return_code == RESTART_ALL else {}))
        if self.sides is not None:
            await self.sides.stop()

    def apply_prefs(self) -> None:
        """Apply palace's app-wide settings, e.g. after they were changed from
        micro while palace waited."""
        theme = self.pref(("theme",), None)
        if theme in self.available_themes and theme != self.theme:
            self.theme = theme
            self.tell_sides("theme", name=theme)

    # -- the panes beside palace, inside hill-ops --

    def send_panes(self) -> None:
        """Ask hill-ops for the panes beside palace: the preview, unless the
        Preview setting hides it, and Claude's pane on the session shown.
        hill-ops keeps the others running out of sight."""
        if self.client is None or self.sides is None:
            return
        view = self.side_spec("preview") if self.pref(("notes", "preview"), True) else None
        claude = None
        if self.claude is not None:
            key = self.claude[0]
            claude = pane_spec(*self.claude, done=self.claude_done(key), mirror=self.claude_mirror(key))
        self.client.send("panes", view=view, claude=claude)

    def parked_mark(self, key: str) -> str:
        """CUT for a session a crash cut off, PAUSED for one :pause parked,
        else nothing."""
        entry = self.paused.get(key)
        return "" if entry is None else CUT if entry.get("cut") else PAUSED

    def claude_mirror(self, key: str) -> str | None:
        """The machine `key`'s project is worked on, when this one keeps it
        as a mirror (read_mirrors), so that its pane offers no session: one
        would leave `session:` lines in its items (work item 042)."""
        path = Path(key)
        return next((host for folder, host in read_mirrors().items() if path == folder or folder in path.parents), None)

    def claude_done(self, key: str) -> bool:
        """Whether `key`'s item is done or dropped, and pushed (finished),
        so that its pane offers no session: palace would wrap it at once
        (wrap_done)."""
        if (notes := self.get_screen_notes()) is None:
            return False
        note = next((n for n in notes.notes if str(n.path) == key), None)
        return note is not None and notes.finished(note)

    def side_spec(self, role: str) -> dict[str, Any]:
        """The program for a side pane, as hill-ops runs it."""
        assert self.sides is not None
        argv = [*pane_command(), f"_{role}", str(self.sides.path)]
        return {"name": role, "argv": argv, "cwd": str(self.vault.root)}

    # -- Claude's pane (claude.py) --

    def follow_note(self, info: dict[str, Any]) -> None:
        """A note was selected (as note_info gives it): once it stays
        selected a moment, Claude's pane shows its session; not for the
        note Claude selected (claude_held), so that the session that asked
        stays in sight."""
        if self.client is None or self.sides is None or not info:
            return
        if self.claude_timer is not None:
            self.claude_timer.stop()
        if info.get("path") == self.claude_held:
            return
        self.claude_held = None
        key, cwd = talk_key(info), str(info.get("cwd") or "")
        if key and cwd and (key, cwd) != self.claude:
            self.claude_timer = self.set_timer(CLAUDE_AFTER, lambda: self.show_claude(key, cwd))

    def show_claude(self, key: str, cwd: str) -> None:
        """Show `key`'s session in Claude's pane, which runs in `cwd`. The one
        shown before keeps running out of sight, unless Claude never
        started there: then there's nothing to keep. One whose pane has
        launched Claude counts as started, before its hooks say so."""
        self.claude_timer = None
        before = self.claude
        if before == (key, cwd):
            return
        self.claude = (key, cwd)
        keep_shown(key, cwd)
        self.send_panes()
        self.send_tab_mark()
        if before is not None and before[0] != key:
            entry = state_of(before[0])
            if entry.get("state") is None and not entry.get("launched"):
                self.end_claude(before[0])

    def end_claude(self, key: str) -> None:
        """Stop `key`'s session's program in Claude's pane, shown or not."""
        if self.client is None:
            return
        self.client.send("panes.end", names=[pane_name(key)])
        forget(key)
        self.claude_states.pop(key, None)  # so that check_claude doesn't take it as ended on its own
        if self.claude is not None and self.claude[0] == key:
            self.claude = None
            keep_shown(None, None)
        if self.sessions.pop(key, None) is not None and (notes := self.get_screen_notes()) is not None:
            notes.reload(quiet=True)
        self.send_tab_mark()

    def claude_runs(self, entry: dict) -> bool:
        """Whether a session's program still runs in the pane it said."""
        pane = entry.get("pane")
        return bool(pane) and self.tmux("display", "-p", "-t", str(pane), "#{pane_pid}") == str(entry.get("pid"))

    def own_sessions(self) -> set[str]:
        """The ids of palace's own sessions, those its Claude's pane runs:
        each one whose state file says it runs or was launched, by the id
        the pane launched or its hooks gave (not its item's `session:`, which
        names a session only once it asks something, work/168). Not one that
        ended: resumed in a terminal, it's another program's."""
        own: set[str] = set()
        for entry in self.claude_states.values():
            if (entry.get("state") or entry.get("launched")) and isinstance(entry.get("session"), str):
                own.add(entry["session"])
        return own

    def held_by(self, note: Note) -> dict | None:
        """The live session not palace's own that holds a work item, read
        now, not from the list's marks (claude._held_by), else None."""
        return _held_by(str(note.path), self.own_sessions())

    def check_claude(self) -> None:
        """Read how Claude's sessions stand, for the list's marks: palace
        wraps or parks those idle whose conversation has handed off
        (NotesScreen.wrap_done), also each minute. A note's path that
        Claude wrote to $PALACE_SELECT selects it, and the preview follows,
        but Claude's pane stays on the session that asked."""
        states, before = read_states(), self.claude_states
        self.claude_states = states
        notes = self.get_screen_notes()
        mounted = notes is not None and notes.is_mounted
        held = notes.held_items() if mounted else {}
        own = self.own_sessions()
        self.live_apart = {sid: info for sid, info in _live_sessions().items() if sid not in own}
        if mounted and notes.held_items() != held:
            notes.reload(quiet=True)  # an & came, went, or turned busy or idle
        for key, entry in states.items():
            if (path := selected(key, str(entry.get("cwd") or key))) is not None and notes is not None:
                notes.select_path(path, follow=False)
            if (line := band_line(key)) is not None and notes is not None:
                notes.band_asked(key, line)
        if self.claude is not None and self.claude[0] in before and self.claude[0] not in states:
            # The program shown has gone while Claude ran on it: it's offered
            # again, to carry the session on; else (Ctrl-d) the place stays empty.
            # Once Claude ends, the program itself offers it again (claude.run_pane).
            if before[self.claude[0]].get("state") is not None and self.client is not None:
                self.client.send("panes.end", names=[pane_name(self.claude[0])])  # in case hill-ops hasn't seen it end
                self.send_panes()
            else:
                self.claude = None
                keep_shown(None, None)
        sessions = {key: str(entry["state"]) for key, entry in states.items() if entry.get("state")}
        self.session_since = {key: float(entry["since"]) for key, entry in states.items()
                              if key in sessions and isinstance(entry.get("since"), (int, float))}
        self.session_cold = {key: cold for key, entry in states.items()
                             if key in sessions and (cold := cold_at(entry)) is not None}
        if notes is not None and notes.is_mounted:
            for tree in notes.query(NotesTree):
                tree.tick()
            if (minute := int(time.time() // 60)) != self.overview_minute:
                self.overview_minute = minute
                if self.sessions and self.client is not None:
                    self.send_overview(notes.overview())  # its timers
                self.look_cut()  # first, for wrap_done's unpark_finished
                notes.wrap_done()  # those idle long enough to park
        desk_notes = self.read_desk_notes(states, notes)
        if sessions != self.sessions or desk_notes != self.desk_notes:
            # Those you ended yourself (/exit, Ctrl-d), not with /clear: the
            # Overview's top is selected in their place (select_top).
            closed = [key for key in self.sessions if key not in sessions
                      and (states.get(key) or {}).get("ended") not in (None, "clear")]
            zoomed = notes.zoom_projects() if notes is not None and notes.is_mounted else set()
            self.sessions = sessions
            self.project_sessions = {Path(key).resolve(): key for key in sessions if not WORK_ITEM.search(key)}
            self.desk_notes = desk_notes
            if notes is not None and notes.is_mounted:
                notes.reload(quiet=True)
                notes.wrap_done()
                for key in closed:
                    notes.select_top(key)
                notes.fold_left(zoomed)
        pausing, only = self.pausing is not None, self.pausing["only"] if self.pausing is not None else None
        if notes is not None and pausing:
            self.pause_tick(states, notes)
        if notes is not None and (not pausing or only is not None):
            # The sessions :pause this isn't pausing carry on as ever.
            self.write_back({key: entry for key, entry in states.items() if only is None or key not in only}, notes)
        if notes is not None:
            self.park_ended(states, notes)
        self.keep_record(states)
        self.send_tab_mark()
        self.take_requests(states)
        self.go_next()

    def take_requests(self, states: dict[str, dict]) -> None:
        """Give the gos asked from outside the screen (work/186, asked.py),
        each as `:go ITEM` would, without a question, since nobody may be at
        the screen. A session a go asked started is given in its answer
        only once its first hook names it, with its id, so a caller can
        reach it (parker 010): a pane can open and end with no session in
        it (known-issues go-pane-ended-before-start); none by ASKED_START,
        the answer says it failed."""
        now = time.time()
        if self.asked_started is None:  # those a palace restarted alone left, their sessions running on
            self.asked_started = {key: (rid, now) for key, rid in taken_sessions().items()}
        for key, (rid, since) in list(self.asked_started.items()):
            got = read_answer(rid) or {}
            kept = {k: v for k, v in got.items() if k not in ("id", "at", "state", "why")}
            entry = states.get(key) or {}
            # Live, and written since its start: SessionEnd keeps the last session's id.
            if entry.get("state") and float(entry.get("at") or 0) >= since and (session := entry.get("session")):
                answer_asked(rid, "given", **kept, session=session)
            elif now - since > ASKED_START:
                answer_asked(rid, "failed", **kept, why=f"{Path(key).stem} is doing, but its session didn't "
                             f"start within {ASKED_START} s: :work starts it")
            else:
                continue
            del self.asked_started[key]
        notes = self.get_screen_notes()
        if notes is None or not notes.is_mounted or not notes.git_read:
            return  # a request waits in the folder until the list can judge it
        for request in take_asked():
            self.go_asked(request)

    def go_asked(self, request: dict) -> None:
        """Give one go asked from outside: an item palace's folder has, that
        waits on your go (go_awaits), and isn't already on its way; else
        say why in its answer. Then as `:go ITEM` (give_go): each way it can
        end writes the answer (go_said)."""
        rid, item, by = request["id"], request["item"], request["by"]
        notes = self.get_screen_notes()
        if notes is None:
            answer_asked(rid, "refused", item=item, why="palace's list isn't up")
            return
        path = Path(item).expanduser()
        path = path if path.is_absolute() else self.vault.root / path
        try:
            relpath = path.resolve().relative_to(self.vault.root.resolve()).as_posix()
        except ValueError:
            relpath = None
        note = next((n for n in notes.notes if n.relpath == relpath), None)
        if note is None or not WORK_ITEM.search(note.relpath):
            answer_asked(rid, "refused", item=item, why=f"palace's folder has no such item: {item}")
        elif not notes.go_awaits(note):
            answer_asked(rid, "refused", item=item,
                         why=f"{note.title} doesn't wait on your go (no due or go mark)")
        elif str(note.path) in self.asked or str(note.path) == self.go_claiming:
            answer_asked(rid, "refused", item=item, why=f"{note.title}: a go is already on its way to it")
        else:
            self.notify(f"A go asked by {by}: {note.title}")
            self.asked[str(note.path)] = (rid, by)
            answer_asked(rid, "taken", item=item)
            self.give_go([note], "single")
            return
        self.notify(f"A go asked by {by} wasn't given: {read_answer(rid)['why']}", severity="warning")

    def go_said(self, path: str, words: str, state: str = "refused", severity: str = "warning", **fields) -> None:
        """Say how a go went, as ever, and, for one asked from outside, write
        it in its answer: `state` with `words` as why."""
        if words:
            self.notify(words, severity=severity)
        self.asked_ended(path, state, why=words or None, **fields)

    def asked_ended(self, path: str, state: str, **fields) -> None:
        """Write the last answer of the go asked for `path`, if one was."""
        if (asked := self.asked.pop(path, None)) is not None:
            item = Path(path).resolve()
            try:
                item = item.relative_to(self.vault.root.resolve())
            except ValueError:
                pass
            answer_asked(asked[0], state, item=self._asked_item(asked[0], item.as_posix()), **fields)

    def _asked_item(self, rid: str, fallback: str) -> str:
        """The item as its request named it, from its answer so far."""
        got = read_answer(rid)
        return got.get("item", fallback) if got else fallback

    def park_ended(self, states: dict[str, dict], notes: NotesScreen) -> None:
        """Park the sessions you ended yourself (/exit, Ctrl-d), not with
        /clear, on an item that has a next step (claude.next_step): the
        record keeps them, `exited`, as :pause would, so that the PAUSED brings
        you back to them. A session running there again takes its place."""
        for key, entry in states.items():
            if entry.get("state") or entry.get("ended") in (None, "clear") or key in self.paused:
                continue
            if key in self.sessions or not next_step(key):
                continue
            note = next((n for n in notes.notes if str(n.path) == key), None)
            doing = note is not None and note.status == "doing"
            self.paused[key] = self.parked_entry(key, entry, doing, last_commit_at(Path(key)) if doing else None)
            self.paused[key]["exited"] = True

    def park_restarted(self) -> dict[str, dict]:
        """The record's entries for the sessions running as `:restart all`
        ends them with hill-ops, at once, without a write-back: an idle one
        parked (`restarted`), so that its PAUSED brings you back to it; one
        answering or asking you something as it ran, so that the next start
        finds it cut off mid-turn (keep_record), and its first question
        checks what the turn left. The Notes screen has gone by then, so an
        item's status is read from its file, and how each session stands
        from its state file, fresh: a turn begun since the last poll is cut
        off too."""
        record, states = {}, read_states()
        for key in self.sessions:
            entry = states.get(key) or self.claude_states.get(key, {})
            if entry.get("state") in ("answering", "asks"):
                record[key] = {field: entry.get(field) for field in ("session", "cwd", "state", "since")}
                continue
            try:
                doing = WORK_ITEM.search(key) is not None and parse(Path(key).read_text())[0].get("status") == "doing"
            except (OSError, ValueError):
                doing = False
            record[key] = self.parked_entry(key, entry, doing, last_commit_at(Path(key)) if doing else None)
            record[key]["restarted"] = True
        return record

    def keep_record(self, states: dict[str, dict]) -> None:
        """Write the record of this hill-ops's sessions, when it changed: those
        running, and those to carry on (paused). A session running again on
        a key there takes its place. The first time, those the record said
        were running and that have no pane now (`states`, hill-ops's folder
        for its run, which a new hill-ops starts empty) were cut off by a
        crash, a reboot, or hill-ops killed: a quit or :pause would have
        taken them out of the record. palace alone restarted finds its
        sessions running still."""
        found = False
        if self.cut_off is not None:
            now = time.time()
            for key, entry in self.cut_off.items():
                if key not in states and key not in self.paused:
                    self.paused[key] = {"session": entry.get("session"), "cwd": entry.get("cwd") or key, "cut": now,
                                        "state": entry.get("state"), "since": entry.get("since")}
                    found = True
            self.cut_off = None
            if found:
                self.look_cut(reload=False)
        for key in self.sessions:
            self.paused.pop(key, None)
        record = {key: {field: states.get(key, {}).get(field) for field in ("session", "cwd", "state", "since")}
                  for key in self.sessions}
        record |= {key: entry for key, entry in self.paused.items() if key not in record}
        if record != self.record_kept:
            changed = found or self.record_kept is not None and set(self.paused) != {
                key for key, entry in self.record_kept.items() if _parked(entry)}
            self.record_kept = record
            write_record(record)
            if changed and (notes := self.get_screen_notes()) is not None and notes.is_mounted:
                notes.reload(quiet=True)  # the Overview's paused lines

    def look_cut(self, reload: bool = True) -> None:
        """Look for the old programs of the sessions a crash cut off, which
        their help names (cut_running): one `ps`, and none while there are
        no such sessions. The list's lines are made again when it changed."""
        cut = [key for key, entry in self.paused.items() if entry.get("cut")]
        running = {key: found[0][0] for key, found in programs_on(cut).items()} if cut else {}
        self.cut_looked = True
        if running != self.cut_running:
            self.cut_running = running
            if reload and (notes := self.get_screen_notes()) is not None and notes.is_mounted:
                notes.reload(quiet=True)

    # -- :pause --

    def pause(self, arg: str = "") -> None:
        """`:pause`: wait for each of Claude's sessions to be idle, have each
        on a `doing` item that needs it write the item back (PAUSE), park
        them, then sync and quit; the next start shows them in the
        Overview, to carry on. While it waits, `:pause` again stops it, and
        widens a `:pause this` to all. `:pause this`: the same for the
        selected note's session alone (`only`), and palace stays up; again
        on it, it stops pausing it."""
        notes = self.get_screen_notes()
        if arg not in ("", "this"):
            self.notify(f":pause takes this or nothing, not {arg}", severity="warning")
            return
        if self.client is None or self.sides is None:
            self.notify(":pause needs Claude's sessions beside palace, inside hill-ops", severity="warning")
            return
        if arg == "this":
            if notes is None or notes.current is None:
                return
            key = talk_key(notes.note_info(notes.current))
            if key not in self.sessions:
                self.notify(f"{key_name(key)} has no session to pause", severity="warning")
                return
            if self.pausing is None:
                self.pausing = {"window": time.time(), "typed": {}, "stopped": {}, "released": set(), "asking": False,
                                "only": {key}}
            elif self.pausing["only"] is None:
                self.notify(":pause is pausing every session already")
            elif key in self.pausing["only"]:
                self.pausing["only"].discard(key)
                self.notify(f"Stopped pausing {key_name(key)}: it carries on")
                if not self.pausing["only"]:
                    self.pausing = None
            else:
                self.pausing["only"].add(key)
            if self.pausing is not None:
                self.check_claude()
        elif self.pausing is not None and self.pausing["only"] is not None:
            self.pausing["only"] = None
            self.notify("Pausing every session now, then quitting")
            self.check_claude()
        elif self.pausing is not None:
            self.pausing = None
            self.notify("Stopped pausing: the sessions parked stay parked, the others carry on")
        else:
            self.pausing = {"window": time.time(), "typed": {}, "stopped": {}, "released": set(), "asking": False,
                            "only": None}
            self.check_claude()
        if notes is not None and notes.is_mounted:
            notes.update_header()

    def pause_tick(self, states: dict[str, dict], notes: NotesScreen) -> None:
        """One step of `:pause`, each time palace reads the sessions: what
        each does next (claude.pause_step), the question once Palace → Pause
        asks after has gone by, and the quit once none is left."""
        pausing = self.pausing
        assert pausing is not None
        now = time.time()
        waiting = []
        only = pausing["only"]
        for key, entry in list(states.items()):  # parking one takes it out (end_claude)
            if not entry.get("state") or key not in self.sessions or only is not None and key not in only:
                continue
            note = next((n for n in notes.notes if str(n.path) == key), None)
            doing = note is not None and note.status == "doing"
            committed = last_commit_at(Path(key)) if doing else None
            typed, stopped = pausing["typed"].get(key), pausing["stopped"].get(key)
            if stopped is not None and typed is None and entry.get("state") == "answering":
                # Its turn was stopped, and no hook says so: give it a moment, then the write-back.
                if now - stopped >= PAUSE_STOP_WAIT:
                    pausing["typed"][key] = now
                    self.type_into(entry, PAUSE_CUT)
                waiting.append(key)
                continue
            step = pause_step(entry, doing, committed, typed, hosted=key not in pausing["released"])
            if step == "write":
                pausing["typed"][key] = now
                self.type_into(entry, PAUSE)
                waiting.append(key)
            elif step == "wait":
                waiting.append(key)
            else:
                self.park(key, entry, doing, committed)
        said = self.pause_text().plain
        if said != self.pause_said:
            self.pause_said = said
            notes.update_header()
        if not waiting and only is not None:
            self.pausing = None
            names = ", ".join(sorted(key_name(key) for key in only))
            self.notify(f"Paused {names}: {'its session is' if len(only) == 1 else 'their sessions are'} parked")
            notes.update_header()
            return
        if not waiting:
            self.pausing = None
            parked = sum(not entry.get("cut") for entry in self.paused.values())
            self.notify(f"Paused: {parked} session{'s' if parked != 1 else ''} parked; syncing, then quitting")
            self.run_script("sync", "--pull", then=self.exit)
            return
        minutes = self.pref(("claude", "pause_asks_after"), PAUSE_ASKS_AFTER)
        if minutes and not pausing["asking"] and now - pausing["window"] >= minutes * 60:
            pausing["asking"] = True
            count = f"{len(waiting)} session{'s' if len(waiting) != 1 else ''}"
            self.ask(f"{count} still at work after {minutes} minutes: Ret stops them, noting it in their items; "
                     f"Esc waits {minutes} more", "stop", lambda answer: self.pause_answered(answer, waiting))

    def pause_answered(self, answer: str | None, keys: list[str]) -> None:
        """The answer to `:pause`'s question: stop the sessions still at work
        (Escape), each to write its item back after (PAUSE_CUT); one
        asking you something, or stopped once already, is parked as it is.
        No answer waits as long again."""
        pausing = self.pausing
        if pausing is None:
            return
        pausing["asking"], pausing["window"] = False, time.time()
        if not answer:
            return
        notes = self.get_screen_notes()
        states = read_states()
        for key in keys:
            entry = states.get(key)
            if entry is None or key not in self.sessions:
                continue
            note = next((n for n in notes.notes if str(n.path) == key), None) if notes is not None else None
            doing = note is not None and note.status == "doing"
            if entry.get("state") == "asks" or key in pausing["stopped"]:
                self.park(key, entry, doing, last_commit_at(Path(key)) if doing else None, cut=True)
            elif entry.get("state") == "idle" and hosts_work(entry):
                pausing["released"].add(key)  # what it hosts dies as it parks, after its write-back
            elif entry.get("state") == "answering" and (pane := entry.get("pane")):
                pausing["stopped"][key] = time.time()
                pausing["typed"].pop(key, None)
                self.tmux("send-keys", "-t", str(pane), "Escape")

    def park(self, key: str, entry: dict, doing: bool, committed: float | None, cut: bool = False) -> None:
        """Park `key`'s session for `:pause`: its program stops, and the record
        keeps it, with whether its item was written back (committed since
        your last question; None for a session on a project, which has no
        item), and whether it was `cut` off asking you something."""
        self.paused[key] = self.parked_entry(key, entry, doing, committed, cut)
        self.end_claude(key)

    def parked_entry(self, key: str, entry: dict, doing: bool, committed: float | None, cut: bool = False) -> dict:
        """The record's entry for `key`'s session, parked now (park)."""
        asked = entry.get("asked")
        unwritten = doing and isinstance(asked, (int, float)) and (committed is None or committed < asked)
        written = not (unwritten or cut) if WORK_ITEM.search(key) else None  # a project's: palace can't tell
        parked = {"session": entry.get("session"), "cwd": entry.get("cwd") or key, "paused": time.time(),
                  "written": written}
        if cut and entry.get("state") == "asks":
            parked["asking"] = True
        return parked

    def type_into(self, entry: dict, text: str) -> None:
        """Type `text` into a session's pane, and Ret."""
        if pane := entry.get("pane"):
            self.tmux("send-keys", "-t", str(pane), "-l", text)
            self.tmux("send-keys", "-t", str(pane), "Enter")

    def pause_text(self) -> Text:
        """What palace's top line says while `:pause` waits."""
        if self.pausing is None:
            return Text()
        if (only := self.pausing["only"]) is not None:
            names = ", ".join(sorted(key_name(key) for key in only))
            return Text(f"pausing {names} · :pause this stops pausing it", style=PENDING)
        states = {key: state for key, state in self.sessions.items()}
        asks = sum(state == "asks" for state in states.values())
        words = f"pausing: waiting on {len(states)} session{'s' if len(states) != 1 else ''}"
        words += f", {asks} asking you something" if asks else ""
        return Text(words + " · :pause stops pausing", style=PENDING)

    def read_desk_notes(self, states: dict[str, dict], notes: NotesScreen | None) -> dict[str, Path]:
        """The note each session on a project was started on (claude.desk_note).
        palace takes the note selected as `claude` starts there, within
        DESK_NOTE_WITHIN, when it's in the project and isn't a work item;
        the session keeps it while it lasts, after restarts too. One whose
        start palace didn't see has none, and its README has its STAR."""
        found: dict[str, Path] = {}
        for key, entry in states.items():
            session = entry.get("session")
            if WORK_ITEM.search(key) or not isinstance(session, str) or not session:
                continue
            note = desk_note(key, session)
            started = entry.get("started")
            current = notes.current if notes is not None and notes.is_mounted else None
            if note is None and isinstance(started, (int, float)) and time.time() - started < DESK_NOTE_WITHIN \
                    and current is not None and not WORK_ITEM.search(current.relpath) \
                    and Path(key).resolve() in current.path.resolve().parents:
                note = str(current.path)
                keep_desk_note(key, session, note)
            if note is not None:
                found[key] = Path(note).resolve()
        return found

    def write_back(self, states: dict[str, dict], notes: NotesScreen) -> None:
        """Ask each session on a `doing` item, idle a while since your last
        question, to write the item back (WRITE_BACK, typed in), once per
        question, unless the item was committed since or its pane has the
        focus: you're there, and may be typing. The item's file then holds
        where the work is before the session's cache goes cold."""
        for key, entry in states.items():
            asked = entry.get("asked")
            if not isinstance(asked, (int, float)) or self.write_backs.get(key) == asked:
                continue
            if not wants_write_back(entry, None):
                continue
            note = next((n for n in notes.notes if str(n.path) == key), None)
            if note is None or note.status != "doing" or not (pane := entry.get("pane")):
                continue
            if self.tmux("display", "-p", "-t", str(pane), "#{pane_active}#{window_active}") == "11":
                continue  # the pane in sight has the focus: looked at again next time
            self.write_backs[key] = asked
            if wants_write_back(entry, last_commit_at(Path(key))):
                self.tmux("send-keys", "-t", str(pane), "-l", WRITE_BACK)
                self.tmux("send-keys", "-t", str(pane), "Enter")

    def claude_pane(self) -> str | None:
        """The tmux pane of the session Claude's pane shows, once it has started."""
        return state_of(self.claude[0]).get("pane") if self.claude is not None else None

    # -- restarting (restart.py) --

    def check_code(self) -> None:
        """Mark a restart pending once palace's code has changed."""
        if not self.pending and self.code is not None and self.code.changed():
            self.pending = True
            if (notes := self.get_screen_notes()) is not None:
                notes.update_header()

    def last_activity(self) -> float | None:
        """When a key or click last reached the window, from any client
        attached (the Mac's, the phone's): tmux's newest client_activity; 0
        with none attached; None when tmux can't be asked."""
        try:
            listed = subprocess.run(["tmux", "list-clients", "-F", "#{client_activity}"],
                                    capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        if listed.returncode != 0:
            return None
        return max((int(t) for t in listed.stdout.split() if t.isdigit()), default=0)

    def check_idle_restart(self) -> None:
        """Restart onto new code once you've been away (hill-ops work/053):
        with a restart pending from a live checkout (from the tree, an
        uncommitted edit would restart it), no session at work, nothing over
        the side panes and no key or click in the window for Palace → Restart
        when idle after, palace says so on its top line and its tab for
        IDLE_NOTICE seconds, then restarts as `:restart` does. A key or click
        meanwhile keeps it until new commits. Tried or kept once per pair of
        commits (IDLE_HELD), which outlives the restart, so one that comes back
        on the same commits doesn't loop. The event log hears both, `by idle`.
        A change to hill-ops's own code restarts it all, as `:restart all`,
        only while no Claude session runs in palace (all parked, or none),
        since an idle session's background task would die with it; it's tried
        once per pair apart from palace's own restart."""
        minutes = self.pref(("restart", "idle_after"), RESTART_IDLE_AFTER)
        live = self.code is not None and self.code.live is not None
        everything = bool(minutes and live and not self.sessions and self.code.ops_changed())
        ready = bool(minutes and (self.pending or everything) and self.restarting is None and self.over is None
                     and live and not any(state in ("answering", "asks") for state in self.sessions.values()))
        heads = [*self.code.heads(), *(["all"] if everything else [])] if ready and self.code is not None else None
        activity = self.last_activity() if heads is not None and heads != self._idle_held() else None
        if activity is None:
            self._idle_notice(None)
        elif self.idle_at is None:
            if time.time() - activity >= minutes * 60:
                self.idle_seen = activity
                self._idle_notice(time.time() + IDLE_NOTICE)
        elif activity > self.idle_seen:
            self._idle_hold(heads, "kept")
            self.used("restart_kept", "idle", "List")
            self._idle_notice(None)
        elif time.time() >= self.idle_at:
            self._idle_hold(heads, "restarted")
            self.used("restart", "idle", "List")
            self.restart(everything=heads is not None and heads[-1:] == ["all"])
        else:
            self._idle_notice(self.idle_at)  # the count goes down

    def _idle_held(self) -> list[str] | None:
        try:
            held = json.loads((state_home() / IDLE_HELD).read_text()).get("held")
        except (OSError, ValueError, AttributeError):
            return None
        return held if isinstance(held, list) else None

    def _idle_hold(self, heads: list[str] | None, did: str) -> None:
        """Remember the pair, and whether palace `restarted` onto it or was
        `kept` (hill-ops's work/053/check reads it)."""
        try:
            state_home().mkdir(parents=True, exist_ok=True)
            (state_home() / IDLE_HELD).write_text(json.dumps({"held": heads, "did": did}))
        except OSError:
            pass

    def _idle_notice(self, at: float | None) -> None:
        """Put up, move on or take down the idle restart's notice: the top
        line, and a mark on palace's tab, in sight while one pane shows at a
        time and the top line may not be."""
        was, self.idle_at = self.idle_at, at
        if (was is None) != (at is None) and self.client is not None:
            self.client.send("tab.mark", tab="app", mark="↻" if at is not None else "")
        if (was is not None or at is not None) and (notes := self.get_screen_notes()) is not None:
            notes.update_header()

    def restart(self, everything: bool = False) -> None:
        """`:restart`: restart the panes with a restart pending, each once
        it's idle, palace's own through palace-loop; or, for `everything`,
        hill-ops and all in it."""
        if everything:
            self.restarting = RESTART_ALL
        elif not self.pending and not self.sides_pending:
            self.notify("No restart pending: :restart all restarts everything")
            return
        else:
            self.tell_sides("restart")
            if self.pending:
                self.restarting = RESTART
        self.restart_when_idle()

    def restart_when_idle(self) -> None:
        """Restart, if `:restart` asked for it, once nothing runs over the
        side panes (micro, the shell); the side panes wait for palace to
        come back."""
        if self.restarting is None:
            return
        if self.over is None:
            if self.restarting == RESTART:
                self.tell_sides("restarting")
            self.exit(return_code=self.restarting)
        elif (notes := self.get_screen_notes()) is not None:
            notes.update_header()

    def claim_text(self) -> Text:
        """What palace's top line says while a go's claim is in flight, or a
        resume's check at origin (go_claiming, work/154): the fetch, commit
        and push take seconds, and the list moves to the item once they're
        done."""
        if self.go_claiming is None or self.go_wait is None:
            return Text()
        name = key_name(self.go_claiming)
        if self.go_wait == "checking":
            return Text(f"checking {name} at origin…", style=PENDING)
        return Text(f"claiming {name}…", style=PENDING)

    def sync_fix_words(self, chip: stuck.Chip) -> str:
        """What a stuck repo's chip says: its ticks, or, while its fix runs,
        that it's merging (work/169)."""
        if self.sync_fixing == (chip.repo, chip.host):
            return f"merging {chip.repo}…"
        if (chip.repo, chip.host) in self.sync_fixed:
            return f"✓ {chip.repo} pushed"
        return chip.words(this_host())

    def action_sync_fix(self, n: int) -> None:
        """A click on a stuck repo's chip in the top line (work/169): for a
        note integrate then a push fix, ask, then run them on its machine
        (sync_fix); for any other, say its note, which a click can't fix."""
        notes = self.get_screen_notes()
        chips = (notes.sync.get("chips") or []) if notes is not None else []
        if not 0 <= n < len(chips) or self.sync_fixing is not None:
            return
        chip = chips[n]
        where = f"{chip.repo} on {chip.host}"
        if (chip.repo, chip.host) in self.sync_fixed:
            self.notify(f"{where}: pushed; the chip goes at sync's next run")
            return
        if (busy := stuck.runner_busy(chip.repo, _work_scan())) is not None:
            self.notify(f"{where}: a runner run is on {busy} now, and a push meanwhile sets it aside; "
                        "click again once it ends", severity="warning")
            return
        if not chip.fixable:
            self.notify(f"{where}: {'; '.join(chip.notes)}: a click can't fix this (integrate and a push can't); "
                        "the Overview has it", severity="warning")
            return

        def answered(value: str | None) -> None:
            if value is not None and value.strip().casefold() not in ("", "n", "no"):
                self.sync_fix(chip)

        self.ask(f"Merge origin into {where} and push? (integrate, then git push) Ret yes, Esc no", "yes", answered)

    def sync_fix(self, chip: stuck.Chip) -> None:
        """Run integrate then the push on the chip's machine (stuck.fix_argv),
        off the screen's thread, the chip saying it's merging meanwhile; then
        say how it went (stuck.said). The yes is Pierre's word for the push."""
        here = this_host()
        argv = stuck.fix_argv(chip, here)
        self.sync_fixing = (chip.repo, chip.host)
        self._sync_fix_shown()

        def run() -> None:
            code, output = jobs.run(argv, stuck.FIX_SECONDS, self.stopping)
            if not self.stopping.is_set():
                self.call_from_thread(self._sync_fixed, chip, here, code, output)

        self.run_worker(run, thread=True, group="sync_fix", exit_on_error=False)

    def _sync_fixed(self, chip: stuck.Chip, here: str, code: int, output: str) -> None:
        words, went = stuck.said(chip, here, code, output)
        self.sync_fixing = None
        if went:
            self.sync_fixed.add((chip.repo, chip.host))
            self._sync_fix_shown()
            self.notify(words)
            return
        self._sync_fix_shown()
        self.notify(words, severity="error")
        kind = {stuck.REFUSED: "integrate refused", stuck.PUSH_REFUSED: "push refused"}.get(code)
        self.report(f"sync fix: {kind or ('unreachable' if code == 255 else f'exit {code}')}")

    def _sync_fix_shown(self) -> None:
        if (notes := self.get_screen_notes()) is not None:
            notes.update_header()

    def _go_wait_said(self, path: str | None, wait: str | None) -> None:
        """Set what go_claiming waits on and say it in the list's top line."""
        self.go_claiming, self.go_wait = path, wait
        if (notes := self.get_screen_notes()) is not None:
            notes.update_header()

    def restart_text(self) -> Text:
        """What palace's top line says of its restart, if one is pending."""
        if self.restarting is not None and self.over is not None:
            return Text("restart once micro or the shell closes", style=PENDING)
        if self.idle_at is not None and self.restarting is None:
            left = max(0, round(self.idle_at - time.time()))
            return Text(f"restarting onto new code in {left} s: any key keeps it", style=PENDING)
        return restart_hint("app.restart_pending") if self.pending else Text()

    def action_restart_pending(self) -> None:
        """A click on *:restart pending* in a top line: `:restart`."""
        self.restart()

    def side_pane(self, role: str) -> str | None:
        """The tmux pane of the side pane in `role`, once it has joined."""
        return self.sides.pane(role) if self.sides is not None else None

    def tell_sides(self, method: str, **params: Any) -> None:
        if self.sides is not None:
            self.sides.send(method, **params)

    def sides_changed(self) -> None:
        """A side pane joined or left: palace's own preview hides or shows,
        and the side panes hear the note selected."""
        if self.sides is not None:
            self.sides_pending &= set(self.sides.joined)  # one restarted says so again
        if (notes := self.get_screen_notes()) is not None and notes.is_mounted:
            notes.apply_settings()
            notes.show_preview(notes.current)

    def side_said(self, role: str, method: str, params: dict) -> None:
        if method == "focus":
            self.focus_role = role
        elif method == "key":
            self.side_key(role, str(params.get("action") or ""))
        elif method == "used":
            on = {"on": params["on"]} if params.get("on") in HIT_NOTHING else {}
            self.used(str(params.get("action") or ""), str(params.get("by") or "key"), role.capitalize(), **on)
        elif method == "error":
            self.report(str(params.get("what") or ""))
        elif method == "pending":
            self.sides_pending.add(role)
        elif method == "restart":
            self.restart()

    def side_key(self, role: str, action: str) -> None:
        """A key pressed in a side pane that's palace's to act on."""
        notes = self.get_screen_notes()
        if notes is None:
            return
        self.focus_role = role
        actions = {
            "edit": notes.action_edit,
            "full": notes.action_full_preview,
            "toggle_preview": notes.action_toggle_preview,
            "settings": self.action_settings,
            "help": self.action_help,
            "command": self.action_command,
            "claude": self.action_claude,
            "shell": self.action_shell,
            "quit": self.exit,
            "next_pane": self.action_focus_next,
            "work_next": self.action_work_next,
            "job_start": self.action_job_start,
        }
        if (pick := action.removeprefix("desk_pick:")) != action and pick.isdigit():  # work/141
            self.used("desk_pick", "click", role.capitalize())
            notes.desk_pick(int(pick))
        elif (pick := action.removeprefix("decide_pick:")) != action and pick.isdigit():  # work/179
            self.used("decide_pick", "click", role.capitalize())
            notes.decide_pick(int(pick))
        elif action in actions:
            self.used(action, "click" if action in CLICK_ONLY else "key", role.capitalize())
            actions[action]()

    def on_app_focus(self, _event: events.AppFocus) -> None:
        self.focus_role = "palace"

    def action_focus_next(self) -> None:
        """Tab: the next part of palace, then the next pane beside it, and
        round again."""
        chain = self.screen.focus_chain
        last = not chain or self.focused is chain[-1]
        if self.focus_role != "palace" or (self.sides is not None and self.sides.joined and last):
            self.next_pane(self.focus_role)
        else:
            super().action_focus_next()

    def next_pane(self, after: str) -> None:
        """Give the focus to the next of palace's panes after `after`, of
        those in the window; back in palace's own, to the list."""
        order = ["palace", *ROLES, "claude"]
        shown = set(self.tmux("list-panes", "-F", "#{pane_id}").split())
        start = order.index(after) if after in order else 0
        for role in order[start + 1:] + order[:start + 1]:
            pane = (os.environ.get("TMUX_PANE") if role == "palace" else self.claude_pane() if role == "claude"
                    else self.side_pane(role))
            if pane and pane in shown:
                if role == "palace" and (notes := self.get_screen_notes()) is not None:
                    notes.active_tree().focus()
                self.focus_role = role
                self.tmux("select-pane", "-t", pane)
                return

    def tmux(self, *args: str) -> str:
        """A tmux command on hill-ops's tmux, the one palace runs in."""
        try:
            return subprocess.run(["tmux", *args], capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""

    def send_overview(self, overview: dict) -> None:
        """Send hill-ops the overview for its panel, if it changed."""
        if self.client is not None and overview != self.overview_sent:
            self.overview_sent = overview
            self.client.send("overview", **overview)

    def said_hello(self) -> None:
        """hill-client said hello again, to a fresh peer that has no overview
        (after the strip restarted or the socket dropped): send the last one
        again, unchanged (work/128). When is kept for pane_didnt_start."""
        self.hello_at = time.monotonic()
        if self.client is not None and self.overview_sent is not None:
            self.client.send("overview", **self.overview_sent)
        self.tab_mark = ""  # the fresh peer has none
        self.send_tab_mark()

    def layout_mode(self, params: dict) -> None:
        """hill-ops shows the panes side by side (`columns`) or one at a
        time (`one`, below Layout → One pane below): one at a time, the list
        takes the window, without the calendar or a preview of palace's own,
        and its lines keep to its width (work/127). The settings stay as
        they are."""
        one = params.get("mode") == "one"
        if one == self.one_pane:
            return
        self.one_pane = one
        if (notes := self.get_screen_notes()) is not None and notes.is_mounted:
            for tree in notes.query(NotesTree):
                if not isinstance(tree, MapTree):
                    tree.guide_depth = ONE_PANE_GUIDES if one else GUIDES
            notes.apply_settings()
            notes.reload(quiet=True)

    def send_tab_mark(self) -> None:
        """Put the mark of the session in Claude's pane on hill-ops's Claude
        tab, so a question shows from the Notes tab: DECIDE while it asks,
        STAR while Claude answers, none while idle or with no session
        (work/127). Sent only when it changes."""
        state = self.sessions.get(self.claude[0]) if self.claude is not None else None
        mark = DECIDE if state == "asks" else STAR if state == "answering" else ""
        if self.client is None or mark == self.tab_mark:
            return
        self.tab_mark = mark
        self.client.send("tab.mark", tab="claude", mark=mark)

    def overview_picked(self, params: dict) -> None:
        """A line of the Overview was picked in hill-ops's panel: select its
        item, and the preview and Claude follow it; one that's your turn
        shows its session and says why, as a click on its *due⏳* or *go*
        does, but keeps the focus where it was (work/163): a pick only
        selects, so a second Ret lands nowhere that starts Claude."""
        if (notes := self.get_screen_notes()) is None:
            return
        id = str(params.get("id") or "")
        if id == GO_ALL:
            self.go("all")
            return
        if id in (REPLICA, DIGEST) or id.startswith((REPLICA_ROW, DIGEST_ROW)):  # replica's reports (work/126)
            digest, heading = id == DIGEST or id.startswith(DIGEST_ROW), id in (REPLICA, DIGEST)
            if heading and notes.replica_backed(digest):  # what :replica brought back goes (work/171)
                self.used("put_replica_away", "click", "Overview")
                notes.put_replica_away(digest)
                return
            # and the digest (work/131): only a heading reads; a row selects and dims (work/171)
            self.used("read_replica_report" if heading else "pick_replica_row", "click", "Overview")
            item = notes.replica_items.get(id)
            if item is not None:  # selected first, so the group's going keeps it
                self.overview_picked({"id": item})
            if heading:
                notes.read_replica_reports("heading", digest=digest)
            else:
                notes.pick_replica_row(id, digest)
            return
        path = str(self.vault.root / id)
        note = next((n for n in notes.notes if n.relpath == id), None)
        if note is not None and notes.scan_mark(note) in ("due", "go", "decide", "veto"):
            self.open_session(path, focus=False)
        else:
            notes.select_path(path, asked="The Overview asked")

    def go_line_clicked(self) -> None:
        """A click on the list's line of your goes (GoLine, work/119):
        `:go all`, its question on the strip's line. Not the Overview: a
        panel reached by the mouse gives its focus to the line to ask
        Claude, where Ret asks nothing (hill-ops's focus_returned)."""
        self.used("go_all", "click", "List")
        self.go("all")

    def over_done(self, _params: dict) -> None:
        """The program hill-ops ran over the side panes has exited."""
        then, self.over = self.over, None
        if then is not None:
            then()
        self.restart_when_idle()

    def pref(self, key: tuple[str, ...], default: Any) -> Any:
        try:
            value = self.prefs.get(key)
        except StoreError:
            return default
        return default if value is None else value

    def settings_changed(self, params: dict) -> None:
        """hill-ops changed one of palace's settings: apply it (settings are read
        fresh from the file)."""
        self.apply_prefs()
        screen = self.get_screen_notes()
        if screen is not None:
            screen.apply_settings()
            if params.get("key") in (["notes", "sort"], ["notes", "hide_done"]):
                screen.build_tree()
            elif params.get("key") == ["notes", "zoom_on"]:
                screen.rezoom()
            elif params.get("key") == ["notes", "zoom_style"]:
                screen.rebuild()
            elif params.get("key") == ["notes", "frontmatter"]:
                screen.show_preview(screen.current)
        if params.get("key") == ["notes", "preview"]:
            self.send_panes()

    async def run_from_strip(self, params: dict) -> None:
        """A hint in hill-ops's strip was clicked: run it, if it's one of ours."""
        if (action := params.get("action")) in APP_ACTIONS:
            await super().run_action(action)  # hill-ops logs it as `run`, so not as a use

    async def run_action(self, action: Any, default_namespace: Any = None, namespaces: Any = None) -> bool:
        """Run an action, and tell hill-ops's event log its name (`used`), in
        the part of palace where the key was pressed. Every key bound in palace
        comes here, and a click on a line of the list or the map, in the part
        clicked (`clicked`); a hint, a command or the key tree doesn't
        (run_from_strip, run_command), since hill-ops logs those itself."""
        notes = self.get_screen_notes()
        part = notes.help_section() if notes is not None and notes.is_mounted else "palace"
        by, part, self.clicked = ("click", self.clicked, None) if self.clicked else ("key", part, None)
        if self.chip_clicked:  # ChipClicks
            by = "click"
        if action_name(action) in CLICK_ONLY:
            by, part = "click", "Preview"  # the next step's, the one CLICK_ONLY has, is the preview's
        told = self._told(action_name(action), notes, part)  # before it runs, while the cursor's line is the one acted on
        words = notes.use_words(told) if part == "List" and notes is not None and notes.is_mounted else {}
        warned, self.warned = self.warned, False  # an action run by another keeps that one's
        try:
            done = await super().run_action(action, default_namespace, namespaces)
        finally:
            if self.warned:
                words["outcome"] = "noop"  # palace's actions that can't act say why, as a warning
            self.warned = warned or self.warned
        if done:
            self.used(told, by, part, **words)
        return done

    def notify(self, message: str, *, severity: str = "information", **kwargs: Any) -> None:  # type: ignore[override]
        """Textual's notify; a warning or an error marks the action running,
        if any, as one that didn't act (run_action, hill-ops work/057)."""
        if severity in ("warning", "error"):
            self.warned = True
        super().notify(message, severity=severity, **kwargs)  # type: ignore[arg-type]

    def _told(self, name: str, notes: Any, part: str) -> str:
        """The name the event log gets for an action: its own, but for a
        select on a folder of the list, which Tree's auto_expand opens or
        closes and so is the `toggle_node` it did (work/113). A map's line
        folds too, but picking it is what it's for."""
        if name == "select_cursor" and part == "List" and notes is not None and notes.is_mounted:
            tree = notes.query_one("#notes", NotesTree)
            node = tree.get_node_at_line(tree.cursor_line)
            if node is not None and isinstance(node.data, Folder):
                return "toggle_node"
        return name

    def used(self, action: str, by: str, part: str, **words: Any) -> None:
        """Tell hill-ops's event log what a key or click of palace's did: the
        action's name, never what it acted on (hill-ops checks that too), and
        in the list, what kind of line it was on (NotesScreen.use_words).
        palace acting on its own (`by idle`) teaches no key."""
        if by != "idle":
            self._teach(action, by)
        if self.client is not None:
            self.client.send("used", action=action, by=by, part=part, **words)

    def _teach(self, name: str, by: str) -> None:
        """Name the key for an action taken the long way, a command or a
        click, at its 1st, 3rd and 10th time, and never once the key was
        taken twice for it (hints, work/146); count the key when it is
        taken. Palace → Hints off, none."""
        rows = hints.rows()  # the setting is read from its file, so only once there's something to count
        if by == "key":
            if ((row := rows.get(name)) is not None and hints.key_for(row[0], rows, key_labels()) is not None
                    and self.pref(("hints",), True)):
                self._hint_counts().short(row[0])
        elif ((way := shorter_way(name, by)) is not None and self.pref(("hints",), True)
                and self._hint_counts().long(way[1])):
            self.notify(f"Also {way[0]}: {way[1]}")

    def _hint_counts(self) -> hints.Hints:
        if self.hints is None:
            self.hints = hints.Hints(state_home() / HINTS)
        return self.hints

    def ask(self, question: str, value: str, then: Callable[[str | None], None]) -> None:
        """Ask on hill-ops's strip, or, outside hill-ops, at the bottom of palace;
        `then` gets the answer, or None."""
        if self.client is None:
            self.push_screen(Prompt(question, value), then)
            return
        asked = len(self.questions) + 1
        while asked in self.questions:
            asked += 1
        self.questions[asked] = then
        self.client.send("ask", id=asked, question=question, value=value)

    def answered(self, params: dict) -> None:
        then = self.questions.pop(params.get("id"), None)
        if then is not None:
            then(params.get("value") or None)

    def report(self, what: str) -> None:
        """Tell hill-ops's event log what went wrong, in palace's words, never
        with a note's title or a path; palace shows the error itself."""
        if self.client is not None:
            self.client.send("error", what=what)

    def run_command(self, params: dict) -> None:
        """Run a line from hill-ops's command line: one of COMMANDS."""
        name, _, arg = str(params.get("line") or "").strip().partition(" ")
        arg = arg.strip()
        screen = self.get_screen_notes()
        if screen is None:
            return
        actions = {
            "new": lambda: screen.action_new_note(arg or None),
            "rename": lambda: screen.action_rename(arg or None),
            "edit": screen.action_edit,
            "search": lambda: screen.search_for(arg),
            "status": lambda: screen.show_work(arg.casefold() or "progress"),
            "select": lambda: self.select_item(arg),
            "set-status": lambda: screen.set_status(arg),
            "work": lambda: self.work(arg),
            "go": lambda: self.go(arg, str(params.get("overview") or "")),
            "resume": lambda: self.resume(arg),
            "sync": lambda: self.run_script("sync", "--pull"),
            "scan": lambda: self.run_script("scan"),
            "replica": screen.bring_back_replica,
            "map": screen.action_toggle_map,
            "home": screen.action_map_home,
            "here": screen.action_map_here,
            "zoom": screen.action_zoom,
            "tick": lambda: screen.action_tick(arg.strip().rstrip("/") or None),
            "calendar": screen.action_toggle_calendar,
            "preview": screen.action_toggle_preview,
            "frontmatter": screen.action_toggle_frontmatter,
            "full": screen.action_full_preview,
            "settings": lambda: self.action_settings(arg or None),
            "restart": lambda: self.restart(everything=arg == "all"),
            "pause": lambda: self.pause(arg),
            "shell": self.action_shell,
            "quit": self.exit,
        }
        if name in actions:
            actions[name]()
            self._teach(f"{name} {arg}".strip(), "command")
        else:
            self.notify(f"palace has no command “{name}”; : lists them, ? explains them", severity="error")

    def select_item(self, spec: str) -> bool:
        """`:select ITEM`: select the note it names (find_item)."""
        notes = self.get_screen_notes()
        if notes is None:
            return False
        note = notes.find_item(spec) if spec.strip() else None
        if note is None:
            self.notify(f":select found no note “{spec}”", severity="warning")
            self.report(":select found no note")
            return False
        return notes.select_path(str(note.path), asked=":select asked")

    def action_desk_pick(self, n: int) -> None:
        """A click on a desk's row in palace's own preview: select its item
        (NotesScreen.desk_pick, work/141)."""
        if (notes := self.get_screen_notes()) is not None:
            self.used("desk_pick", "click", "Preview")
            notes.desk_pick(n)

    def action_decide_pick(self, n: int) -> None:
        """A click on an item's timed Decide in palace's own preview: ask,
        then rule it (NotesScreen.decide_pick, work/179)."""
        if (notes := self.get_screen_notes()) is not None:
            self.used("decide_pick", "click", "Preview")
            notes.decide_pick(n)

    def rule_decide(self, note: Note, instant: str, option: str) -> None:
        """Rule the item's open timed Decide (instant, option) with its
        option, once you said yes (work/179). Its file is read again first:
        one ticked or ruled meanwhile is said and left. A live session on the
        item that palace didn't start (`&`) holds it: said, nothing written.
        palace's own session on it, idle, gets the ruling typed in
        (RULE_TYPED), to write as its own work; busy or asking you
        something, nothing is typed. With no session, the line is ticked as
        ./runner ticks one, but as yours (go.rule), the item committed alone
        and pushed, off the screen's thread; status and since: stay."""
        try:
            text = note.path.read_text(errors="replace")
        except OSError as e:
            self.notify(f"Can't read {note.title}: {e.strerror}", severity="error")
            return
        if (instant, option) not in ((i, o) for i, o, _ in timed_decides(text)):
            self.notify(f"{note.title}: that timed Decide isn't open any more (ticked or ruled meanwhile); "
                        "nothing written", severity="warning")
            return
        if (held := self.held_by(note)) is not None:
            self.notify(f"{note.title}: {_held_said(held)[0].lower()}{_held_said(held)[1:]}: rule it there",
                        severity="warning")
            return
        today, key = date.today(), str(note.path)
        if (state := self.sessions.get(key)) is not None:
            if state != "idle":
                self.notify(f"{note.title}: its session is {'busy' if state == 'answering' else 'asking you something'}"
                            "; rule it there once it's done", severity="warning")
                return
            self.type_into(state_of(key), RULE_TYPED.format(instant=instant, option=option, day=today))
            self.notify(f"{note.title}: the ruling, {option}, typed into its session")
            return
        host, root, relpath, title = this_host(), self.vault.root, note.relpath, note.title
        notes = self.get_screen_notes()
        here = notes.goes_here(note) if notes is not None else True
        message = f"{relpath.split('/')[-1][:-3]}: Decided {option}, by click in {host}'s palace (work/179)"

        def run() -> None:
            try:
                done = rule(note.path, instant, option, today, message, homed_here=here)
            except Exception as e:  # said, not lost in the worker
                done = Claimed("failed", str(e))
            self.call_from_thread(self._ruled, title, option, done)

        self.run_worker(run, thread=True, group="rule", exit_on_error=False)

    def _ruled(self, title: str, option: str, done: Claimed) -> None:
        """Say how a ruling by click went, by the item's title."""
        if done.outcome == "taken":
            self.notify(f"{title}: its timed Decide was ticked or ruled on the other machine first; left alone",
                        severity="warning")
        elif done.outcome == "refused":
            self.notify(f"{title} is homed on the other machine and the ruling can't be pushed ({done.why}): "
                        "not written", severity="warning")
        elif done.outcome == "failed":
            self.notify(f"Can't rule {title}'s timed Decide: {done.why}", severity="error")
            self.report("a ruling by click couldn't be written")
        elif done.outcome == "local":
            self.notify(f"{title}: Decided {option}, committed, not pushed ({done.why}); ./sync --pull pushes it",
                        severity="warning")
        else:
            self.notify(f"{title}: Decided {option}")
        if (notes := self.get_screen_notes()) is not None:
            notes.reload(quiet=True)

    def action_job_start(self) -> None:
        """A click on *start again* under a dead job, in the preview
        (NotesScreen.job_start, work/122)."""
        if (notes := self.get_screen_notes()) is not None:
            notes.job_start()

    def action_work_next(self) -> None:
        """A click on the selected item's next step, in the preview: `:work`."""
        self.work("")

    def work(self, spec: str) -> None:
        """`:work [ITEM]`: select the item, if named, show its session in
        Claude's pane, and have Claude start on it ("go", typed there) and
        take the focus; one Claude is already busy on, answering or asking
        you something, only shows. On an item waiting on your go (go_awaits)
        it's a go, as :go's (work/123): claimed `doing` first, on either
        machine (claim_go), and "go" typed once claimed; nothing starts
        where the other machine gave its go first."""
        notes = self.get_screen_notes()
        if notes is None or (note := notes.command_item(spec.strip(), "work")) is None:
            return
        if spec.strip() and not self.select_item(spec):
            return
        if self.client is None or self.sides is None:
            self.notify(":work needs Claude's pane beside palace, inside hill-ops", severity="warning")
            return
        if self.go_claiming == str(note.path):  # `w` twice, or two clicks, before the claim is done
            return
        if notes.go_awaits(note) and self.claude_mirror(str(note.path)) is None:
            self.claim_go(note, "single", runner=False)  # _go_done starts its session (start_go)
            return
        info = notes.note_info(note)
        key = talk_key(info)
        self.show_claude(key, str(info["cwd"]))
        self.work_in(key, WORK_TRIES)

    def go(self, spec: str, overview: str = "") -> None:
        """`:go [ITEM|all]` (work/118): give the selected item its go, or
        ITEM's, when it waits on yours (*due⏳* or *go*), whichever machine's
        it is; `all`: every one homed on this machine, and the sessions
        parked here on items doing (resume_items, work/121), once you say
        yes; the goes first, then the resumes, one at a time (go_next).
        With some projects ticked, only theirs, and the question says how
        many it leaves in the others (work/152). `overview` is the line
        hill-ops's Overview cursor was last moved to: while it is another
        work item than the selected one, `:go` asks first, naming both
        (work/164); `:go ITEM` and `:go all` name what they act on."""
        notes = self.get_screen_notes()
        if notes is None:
            return
        if spec.strip().casefold() == "all":
            items, parked = notes.go_items(), notes.resume_items()
            ticked = bool(notes.ticked())
            others = len(notes.go_items(everywhere=True)) + len(notes.resume_items(everywhere=True)) \
                - len(items) - len(parked)
            if not items and not parked and ticked and others:
                self.notify(f"Nothing in the ticked projects waits on your go on {this_host()}, nor is a session "
                            f"parked there; {others} in the others (untick them all, or :go one)")
                return
            if not items and not parked:
                self.notify(f"No item homed on {this_host()} waits on your go, nor is a session parked on one doing")
                return
            count = len(items)

            def answered(value: str | None) -> None:
                if value is not None and value.strip().casefold() not in ("", "n", "no"):
                    self.give_go(items, "all")
                    self.queue_resumes(parked, "resume")  # behind the goes

            said = [f"give the go to {count} item{'s' * (count != 1)}"] if items else []
            said += [f"resume {len(parked)} parked"] if parked else []
            question = " and ".join(said) + (" in the ticked projects" if ticked else "")
            left = f" ({others} more in the others)" if ticked and others else ""
            self.ask(f"{question[0].upper()}{question[1:]} on {this_host()}?{left} Ret yes, Esc no", "yes", answered)
            return
        if (note := notes.command_item(spec.strip(), "go")) is None:
            return
        if not notes.go_awaits(note):
            self.notify(f"{note.title} doesn't wait on your go (:go is for an item whose turn is yours, due or go)",
                        severity="warning")
            return
        other = next((n for n in notes.notes if n.relpath == overview), None) if overview and not spec.strip() else None
        if other is not None and other.relpath != note.relpath and WORK_ITEM.search(other.relpath):
            def answered(value: str | None) -> None:
                if value is not None and value.strip().casefold() not in ("", "n", "no"):
                    self.give_go([note], "single")

            self.ask(f"Give the go to {note.title}, the list's? The Overview is on {other.title}. Ret yes, Esc no",
                     "yes", answered)
            return
        self.give_go([note], "single")

    def give_go(self, items: list[Note], kind: str) -> None:
        """Give each item its go (`kind` single or all). On the runner's
        machine, the scan's `runner_host` (work/087), a `ready`
        item waiting on your go is claimed at once with `go:` today, for the
        runner (claim_go). Any other turns `doing` as its session starts
        here, so it joins the queue (go_next) and is claimed only when its
        turn to start comes, once nothing stands in the way: a claim is
        never left on an item whose session didn't start. An item of a
        mirror, where palace offers no session, or a go without Claude's
        pane, is said and not given."""
        notes = self.get_screen_notes()
        if notes is None:
            return
        runs_here = this_host() == runner_host()
        if kind == "all":  # the items a live session holds are skipped, and counted
            held = [note for note in items if self.held_by(note) is not None]
            if held:
                self.notify(f"Go all skipped {len(held)} item{'s' * (len(held) != 1)} a live session holds "
                            f"on {this_host()}: {', '.join(n.title for n in held)}", severity="warning")
                items = [note for note in items if note not in held]
        for note in items:
            if runs_here and notes._awaits_go(note):
                self.claim_go(note, kind, runner=True)
            elif (mirror := self.claude_mirror(str(note.path))) is not None:
                self.go_said(str(note.path), f"{note.title} is a mirror's, worked on {mirror}: give its go there")
            elif self.client is None or self.sides is None:
                self.go_said(str(note.path),
                             f":go needs Claude's pane beside palace, inside hill-ops, to start {note.title}")
            elif str(note.path) not in (path for path, _ in self.go_queue):
                self.go_queue.append((str(note.path), kind))
        self.go_next()

    def resume(self, spec: str) -> None:
        """`:resume all` (work/121): bring back the sessions a crash or
        hill-ops's end cut off on work items (cut_items, `!`), once you say
        yes, one at a time under Palace → Goes at once (go_next), as `:go
        all` starts its sessions: palace never does it on its own, since a
        crash that comes back would loop, and one at a time stops a loop at
        the first. Each keeps its first question, CUT_OFF: check git."""
        notes = self.get_screen_notes()
        if notes is None:
            return
        if spec.strip().casefold() != "all":
            self.notify(":resume takes all: the sessions a crash cut off; selecting one carries it on alone",
                        severity="warning")
            return
        items = notes.cut_items()
        if not items:
            self.notify(f"No session on {this_host()} was cut off by a crash")
            return
        count = len(items)

        def answered(value: str | None) -> None:
            if value is not None and value.strip().casefold() not in ("", "n", "no"):
                self.queue_resumes(items, "cut")

        self.ask(f"Resume {count} session{'s' * (count != 1)} cut off on {this_host()}? Ret yes, Esc no",
                 "yes", answered)

    def queue_resumes(self, items: list[Note], kind: str) -> None:
        """Queue the parked sessions of `items` to resume (`kind` resume for
        `:go all`'s, cut for `:resume all`'s) behind the goes (go_next):
        nothing to claim, their items are doing already. A mirror's, or
        without Claude's pane, is said and left."""
        for note in items:
            if (mirror := self.claude_mirror(str(note.path))) is not None:
                self.notify(f"{note.title} is a mirror's, worked on {mirror}: not resumed", severity="warning")
            elif self.client is None or self.sides is None:
                self.notify(f"Resuming {note.title} needs Claude's pane beside palace, inside hill-ops",
                            severity="warning")
            elif str(note.path) not in (path for path, _ in self.go_queue):
                self.go_queue.append((str(note.path), kind))
        self.go_next()

    def check_resume(self, note: Note, kind: str) -> None:
        """Before a parked session resumes, see off the screen whether its
        item moved on at origin (go.moved_on, read only): done or rewritten
        on the other machine, so it's said and nothing starts (_resume_checked)."""
        path, title = str(note.path), note.title
        self._go_wait_said(path, "checking")

        def run() -> None:
            try:
                moved = moved_on(note.path)
            except Exception:  # still done: or go_next would wait on it for good
                moved = False
            self.call_from_thread(self._resume_checked, path, title, moved)

        self.run_worker(run, thread=True, group="go", exit_on_error=False)

    def _resume_checked(self, path: str, title: str, moved: bool) -> None:
        self._go_wait_said(None, None)
        notes = self.get_screen_notes()
        if moved:
            self.notify(f"{title} moved on at origin (done or rewritten on the other machine): not resumed; "
                        "./sync --pull brings it here", severity="warning")
        elif notes is not None:
            self.start_go(notes, path, title)
        self.go_next()

    def claim_go(self, note: Note, kind: str, runner: bool) -> None:
        """Claim the item off the screen (go.claim): `go:` today for the
        runner, else `doing` with `since:` today, its session started once
        claimed; a claim on an item homed on the other machine is refused
        where it can't be pushed. Each go given adds its row to the folder's
        goes/<host>.jsonl, where the folder has `scan`."""
        notes = self.get_screen_notes()
        if notes is None:
            self.asked_ended(str(note.path), "failed", why="palace's list went before the claim")
            return
        if (held := self.held_by(note)) is not None:  # before claim(): a desk session is on it (desk work/206)
            self.go_said(str(note.path), f"{note.title}: {_held_said(held)[0].lower()}{_held_said(held)[1:]}: "
                         "no go given, nor a second session started")
            self.go_next()
            return
        host, today, root = this_host(), date.today(), self.vault.root
        path, relpath, title, status = note.path, note.relpath, note.title, note.status
        fields = {"go": today} if runner else {"status": "doing", "since": today}
        here = notes.goes_here(note)
        waits = lambda meta: meta.get("status") == status and not meta.get("go")
        said = "go: today, for the runner" if runner else "doing, its session starts"
        by = asked[1] if (asked := self.asked.get(str(path))) is not None else None
        message = f"{relpath.split('/')[-1][:-3]}: go {f'asked by {by} ' if by else ''}from {host}'s palace ({said})"
        if not runner:
            self._go_wait_said(str(path), "claiming")

        def run() -> None:
            try:
                done = claim(path, fields, waits, message, homed_here=here)
                if done.outcome in ("pushed", "local") and "scan" in scripts(root):
                    record_go(root, relpath, kind, host, by=by)
            except Exception as e:  # still done: or go_next would wait on it for good
                done = Claimed("failed", str(e))
            self.call_from_thread(self._go_done, str(path), title, runner, done)

        self.run_worker(run, thread=True, group="go", exit_on_error=False)

    def _go_done(self, path: str, title: str, runner: bool, done: Claimed) -> None:
        """Say how a go's claim went, by the item's title, and start the
        session of one claimed `doing`."""
        if not runner:
            self._go_wait_said(None, None)
        if done.outcome == "taken":
            self.go_said(path, f"{title}: the other machine gave its go first; left alone")
        elif done.outcome == "refused":
            self.go_said(path, f"{title} is homed on the other machine and its go can't be pushed ({done.why}): "
                         "not given")
        elif done.outcome == "failed":
            self.go_said(path, f"Can't give {title} its go: {done.why}", "failed", "error")
            self.report("a go couldn't be written")
        else:
            unpushed = f"{title}: its go is committed, not pushed ({done.why}); ./sync --pull pushes it" \
                if done.outcome == "local" else None
            if unpushed:
                self.notify(unpushed, severity="warning")
            if runner:
                self.notify(f"Go: the runner takes {title} at its next pass")
                self.asked_ended(path, "given", how="runner", why=unpushed)
        notes = self.get_screen_notes()
        starts = not runner and done.outcome in ("pushed", "local")
        if notes is not None:
            # On the item whose session starts: a rebuild that kept the old selection
            # highlighted it after start_go's, and its follow_note showed that note's
            # pane again, ending the new one (known-issues go-pane-ended-before-start).
            notes.reload(quiet=True, select=_vault_relpath(self.vault.root, path) if starts else None)
        if starts and notes is not None:
            self.start_go(notes, path, title)
        elif starts:
            self.asked_ended(path, "failed", why=f"{title} is doing, but palace's list went before its session started")
        self.go_next()

    def start_go(self, notes: NotesScreen, path: str, title: str) -> None:
        """Start the session of an item a go has claimed `doing`, as `:work`
        does, and count it among the go's sessions (go_next)."""
        note = next((n for n in notes.notes if str(n.path) == path), None)
        if note is None or not notes.select_path(path, asked="A go asked"):
            self.go_said(path, f"{title} is doing, but its session didn't start: :work starts it", "failed")
            return
        info = notes.note_info(note)
        key = talk_key(info)
        if (asked := self.asked.pop(path, None)) is not None:  # given once its hook names it (take_requests)
            self.asked_started = self.asked_started or {}
            self.asked_started[key] = (asked[0], time.time())
            answer_asked(asked[0], "taken", item=self._asked_item(asked[0], path), how="session", key=key)
        self.go_started[key] = [time.time(), False]
        self.show_claude(key, str(info["cwd"]))
        self.work_in(key, WORK_TRIES)

    def go_next(self) -> None:
        """Claim and start the next item the go's queue holds, one at a time
        (each once the last has started answering), and at most Palace →
        Goes at once of the go's sessions answering together; one that has
        turned idle, asks, or ended has finished its turn, and one that
        hasn't started within GO_START no longer counts. An item the list
        hides when its turn comes is said and dropped, unclaimed, and so is
        the queue when Claude's pane has gone; it lives in palace only, so
        quitting drops it too, with nothing claimed."""
        now = time.time()
        for key, seen in list(self.go_started.items()):
            state = self.sessions.get(key)
            if state == "answering":
                seen[1] = True
            elif seen[1] or now - seen[0] > GO_START:
                del self.go_started[key]
        if not self.go_queue or self.go_claiming is not None or any(not seen[1] for seen in self.go_started.values()):
            return
        if len(self.go_started) >= int(self.pref(("claude", "goes_at_once"), 2)):
            return
        notes = self.get_screen_notes()
        if notes is None:
            return
        if self.client is None or self.sides is None:
            self.notify(f"Claude's pane has gone: {len(self.go_queue)} go(s) not given", severity="warning")
            for path, _ in self.go_queue:
                self.asked_ended(path, "refused", why="Claude's pane has gone: not given")
            self.go_queue.clear()
            return
        while self.go_queue:
            path, kind = self.go_queue.pop(0)
            note = next((n for n in notes.notes if str(n.path) == path), None)
            resumes = kind in ("resume", "cut")
            awaits = notes.resume_awaits if kind == "resume" else notes.cut_awaits if kind == "cut" \
                else notes.go_awaits
            if note is None or not awaits(note):
                self.go_said(path, f"{note.title if note else Path(path).name} "
                             f"{'is no longer parked: not resumed' if resumes else 'no longer waits on your go: not given'}",
                             severity="information")
                continue
            if note not in notes.visible_notes():
                self.go_said(path, f"{note.title}: the list hides it (a filter, the zoom, or List → Hide done items), "
                             f"so {'its session isn' if resumes else 'its go isn'}'t {'resumed' if resumes else 'given'}")
                continue
            if resumes:
                self.check_resume(note, kind)
            else:
                self.claim_go(note, kind, runner=False)
            return

    def open_session(self, path: str, focus: bool = True) -> None:
        """A click on *due⏳*, *go*, *decide N❓* or *veto 15:45⌛*, or a pick of
        its Overview line: select the item, show its session at once and
        say why it's your turn (for a veto, the scan's why alone: nobody's
        turn yet); with `focus`, a click's, take the focus to Claude's pane.
        An Overview pick leaves the focus where it was (work/163), so a
        second Ret doesn't land at the cold offer. It types nothing there,
        not even Ret: Ret alone at a cold offer starts Claude on the item,
        unclaimed, and the go is yours (work/114, Before), since `session:`
        may be an unattended run's."""
        notes = self.get_screen_notes()
        if notes is None or not notes.select_path(path, asked="The click asked") or (note := notes.current) is None:
            return
        words = notes.turn_words(note)
        if notes.scan_mark(note) == "veto":  # nobody's turn yet: yours only if you rule it (work/130)
            self.notify(words or "Yours to veto")
        else:
            self.notify(f"Your turn. {words}" if words else "Your turn")
        if self.client is None or self.sides is None:
            return
        info = notes.note_info(note)
        key = talk_key(info)
        self.show_claude(key, str(info["cwd"]))
        if focus:
            self.work_in(key, WORK_TRIES, go=False)

    def work_in(self, key: str, tries: int, go: bool = True, since: float | None = None) -> None:
        """Take the focus to `key`'s pane, once its program has said which
        pane it runs in, trying again `tries` times; and, with `go`, type
        WORK there first. Given up, it says why (pane_didnt_start)."""
        since = time.monotonic() if since is None else since
        entry = state_of(key)
        if not (pane := entry.get("pane")):
            if tries > 0:
                self.set_timer(WORK_WAIT, lambda: self.work_in(key, tries - 1, go, since))
            else:
                said = self.pane_didnt_start(entry, since)
                self.notify(said, severity="warning")
                self.report(said)
            return
        if go and entry.get("state") not in ("answering", "asks"):
            self.tmux("send-keys", "-t", str(pane), "-l", WORK)
            self.tmux("send-keys", "-t", str(pane), "Enter")
        self.focus_role = "claude"
        self.tmux("select-pane", "-t", str(pane))

    def pane_didnt_start(self, entry: dict, since: float) -> str:
        """Why a session's program never said which pane it runs in, and what
        to do (work/175): hill-ops's strip said hello again meanwhile, so the
        pane may never have been asked for; its program never ran, as it
        writes its entry first; or it runs outside tmux's panes. The words
        start as the audit's kind does (claude-pane-didnt-start)."""
        if self.hello_at is not None and self.hello_at >= since:
            why = "hill-ops's strip reconnected meanwhile; select the item again"
        elif not entry:
            why = "its program never ran; select the item again, or :restart all if it keeps happening"
        else:
            why = "its program has no tmux pane; :restart all"
        return f"Claude's pane didn't start: {why}"

    def run_script(self, name: str, *args: str, then: Callable[[], None] | None = None) -> None:
        """`:sync` or `:scan`: run ~/projects' script of that name, in the
        vault, off the screen; what it says shows once it's done, and the
        notes and the scan's marks are read again; then `then()`, also when
        there's no script."""
        script = self.vault.root / name
        if not os.access(script, os.X_OK):
            self.notify(f"There's no {name} script in {self.vault.root}", severity="warning")
            self.report(f"no {name} script in the folder")
            if then is not None:
                then()
            return
        if name in self.scripts_running:  # then() waits for the one running
            self.notify(f"{name} is already running")
            if then is not None:
                self.scripts_running[name].append(then)
            return
        self.scripts_running[name] = [then] if then is not None else []
        self.notify(f"Running {name}…")

        def run() -> None:
            try:
                done = _run_stoppable([str(script), *args], self.vault.root, self.stopping)
            except Exception as e:  # still done: or the next :sync would find it running for good
                done = str(e), True
            if done is not None:  # None: palace quits or restarts, and exit() said so
                self.call_from_thread(self._script_done, name, *done)

        self.run_worker(run, thread=True, group=name, exit_on_error=False)

    def _script_done(self, name: str, said: str, failed: bool) -> None:
        thens = self.scripts_running.pop(name, [])
        lines = said.splitlines()
        shown = "\n".join(lines[:SCRIPT_LINES] + (["…"] if len(lines) > SCRIPT_LINES else []))
        self.notify(shown or f"{name}: done", title=name, severity="error" if failed else "information",
                    timeout=SCRIPT_NOTICE)
        if failed:
            self.report(f"{name} failed")
        if (notes := self.get_screen_notes()) is not None:
            notes.reload(quiet=True)
        for then in thens:
            then()

    def get_screen_notes(self) -> NotesScreen | None:
        return next((s for s in self.screen_stack if isinstance(s, NotesScreen)), None)

    def action_settings(self, group: str | None = None) -> None:
        """Open the settings on `group`, or else the part that has focus: in
        hill-ops's strip, or outside hill-ops, as `hill-ops settings` on its own."""
        notes = self.get_screen_notes()
        if group is None and notes is not None:
            group = notes.settings_group()
        if self.client is not None:
            self.client.send("settings.open", group=group)
            return
        self.run_program([sys.executable, "-m", "hill_ops", "settings", *([group] if group else [])])
        self.apply_prefs()
        if notes is not None:
            notes.apply_settings()
            notes.build_tree()

    def action_help(self) -> None:
        """palace's help in hill-ops's strip, on the part that has focus."""
        notes = self.get_screen_notes()
        if self.client is None or notes is None:
            self.notify("palace's help is in hill-ops's strip, when palace runs inside hill-ops")
            return
        self.client.send("help.open", section=notes.help_section())

    def action_command(self) -> None:
        """hill-ops's command line, with palace's commands."""
        if self.client is None:
            self.notify("The command line is in hill-ops's strip, when palace runs inside hill-ops")
            return
        self.client.send("command.open")

    def action_tree(self) -> None:
        """hill-ops's key tree, with palace's commands that have no key of their own."""
        if self.client is None:
            self.notify("The key tree is in hill-ops's strip, when palace runs inside hill-ops")
            return
        self.client.send("tree.open")

    def action_claude(self) -> None:
        """hill-ops's panel, on the line to ask Claude about palace, with the
        settings of the part that has focus above it."""
        if self.client is None:
            self.notify("Claude is in hill-ops's strip, when palace runs inside hill-ops")
            return
        notes = self.get_screen_notes()
        self.client.send("claude.open", group=notes.settings_group() if notes is not None else None)

    def action_shell(self) -> None:
        def back() -> None:
            self.apply_prefs()
            screen = self.get_screen_notes()
            if screen is not None:
                screen.apply_settings()
                screen.reload()

        self.start_work([os.environ.get("SHELL") or "/bin/sh"], then=back)

    def start_work(self, argv: list[str], cwd: Path | None = None, then: Callable[[], None] | None = None) -> None:
        """Run micro or the shell, as run_program does; with a restart
        pending, which they would hold back, ask first: Ret restarts
        instead, Esc goes on."""
        if not self.pending or self.restarting is not None:
            self.run_program(argv, cwd, then)
            return

        def answered(answer: str | None) -> None:
            if answer:
                self.restart()
            else:
                self.run_program(argv, cwd, then)

        self.ask("palace has a restart pending: Ret restarts it first, Esc goes on", "restart", answered)

    def run_program(self, argv: list[str], cwd: Path | None = None, then: Callable[[], None] | None = None) -> None:
        """Run a program in `cwd`, or else in the vault, then `then()` once
        it has exited. Inside hill-ops, it runs over the panes beside palace,
        which stays as it is meanwhile, one at a time; outside, it gets the
        terminal until it exits."""
        exe = shutil.which(argv[0])
        if exe is None:
            self.notify(f"{argv[0]} isn't installed", severity="error")
            self.report(f"{Path(argv[0]).name} isn't installed")
            return
        if self.client is not None:
            if self.over is not None:
                self.notify("micro or your shell is open beside palace: quit it first", severity="warning")
                return
            self.over = then or (lambda: None)
            self.client.send("over", name=Path(exe).name, argv=[exe, *argv[1:]], cwd=str(cwd or self.vault.root))
            return
        try:
            with self.suspend():
                subprocess.run([exe, *argv[1:]], cwd=cwd or self.vault.root)
        except SuspendNotSupported:
            self.notify("Can't open other programs from here", severity="error")
            self.report("can't open other programs from here")
            return
        if then is not None:
            then()

