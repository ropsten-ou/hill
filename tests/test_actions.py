"""docs/actions.md maps every name palace can put in hill-ops's event log to
the action it stands for, so the usability audit counts by action and a
rename doesn't split a count (work/085)."""

import ast
import inspect
import sys
import tomllib
from pathlib import Path

from textual import actions
from textual.binding import Binding

import hill.app
import hill.calendar
import hill.side
from hill.app import APP_KEYS, COMMANDS
from hill.side import CLICK_ONLY, action_name

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "audit"))

from tally import ACTIONS as TABLE, table  # noqa: E402  one parser for the test and the tally (work/140)

MODULES = (hill.app, hill.calendar, hill.side)


def _logged(action: str) -> str:
    """A binding's action as the log has it: palace's preview keys,
    `key('edit')`, are told by their argument."""
    _, name, params = actions.parse(action)
    if name == "key" and len(params) == 1 and isinstance(params[0], str):
        return params[0]
    return action_name(action)


def _used_names(source: str) -> set[str]:
    """The names palace sends by hand: every string in the first argument
    of a call to `used(...)` (`"tick" if ticks else "toggle_node"`)."""
    def strings(node: ast.expr) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return strings(node.body) | strings(node.orelse)
        return set()  # a name worked out at run time, such as a key's action, is declared elsewhere

    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and node.args:
            func = node.func
            if (isinstance(func, ast.Name) and func.id == "used") or (
                    isinstance(func, ast.Attribute) and func.attr == "used"):
                names |= strings(node.args[0])
    return names


def declared() -> set[str]:
    """Every name palace declares that can reach the log: its keys' and
    clicks' actions (`used`), its commands (`:name`) and its settings
    (`palace notes.sort`)."""
    names = set()
    for module in MODULES:
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if not cls.__module__.startswith("hill"):
                continue
            for klass in cls.__mro__:
                for binding in klass.__dict__.get("BINDINGS", ()):
                    names.add(_logged(binding.action if isinstance(binding, Binding) else binding[1]))
                if klass.__module__.startswith("hill"):
                    names |= {attr[len("action_"):] for attr in klass.__dict__ if attr.startswith("action_")}
        names |= _used_names(inspect.getsource(module))
    names |= set(CLICK_ONLY)
    names |= {_logged(action) for _, _, action in APP_KEYS}
    names |= {f":{command[0]}" for command in COMMANDS}
    profile = tomllib.loads((ROOT / "src" / "hill" / "hill.toml").read_text())
    names |= {f"palace {'.'.join(s['key'])}" for g in profile["groups"] for s in g.get("settings", ())}
    return names


def _check(names: set[str], rows: dict[str, tuple[str, str]]) -> list[str]:
    problems = [f"{n}: no line in docs/actions.md" for n in sorted(names)
                if n not in rows or rows[n][1].startswith("retired")]
    for name, (_, mark) in sorted(rows.items()):
        theirs = " " in name and not name.startswith("palace ")  # hill-ops's settings (hill, wrap)
        if not mark and not theirs and name not in names:
            problems.append(f"{name}: palace no longer has it; mark it (retired <day>)")
    return problems


def test_every_name_palace_declares_maps_to_an_action():
    assert _check(declared(), table(TABLE.read_text())) == []


def test_a_name_added_without_a_line_or_dropped_without_retiring_fails():
    rows = table("| Action | Names |\n|---|---|\n| zoom the list | `zoom`, `:zoom`, `toggle_map` (retired 2026-11-01) |\n"
                 "| scroll | `grab` (Textual) |\n| panel height | `hill panel_height` |\n")
    assert _check({"zoom", ":zoom", "toggle_map", "new_thing"}, rows) == [
        "new_thing: no line in docs/actions.md", "toggle_map: no line in docs/actions.md"]
    assert _check({"zoom"}, rows) == [":zoom: palace no longer has it; mark it (retired <day>)"]


def test_the_names_the_logs_hold_are_in_the_table():
    """The names both machines' logs held on 2026-11-18, as audit/tally.py
    counted them, old ones too: each has its line."""
    seen = {"clear_filter", "move(-7)", "move(7)", "pick", "toggle_calendar", "command", "cursor_down",
            "cursor_up", "delete_left", "edit", "focus_next", "focus_previous", "go_all", "go_overview",
            "map_here", "map_home", "new_note", "open_session", "quit", "rename", "restart_pending",
            "scroll_down", "scroll_up", "search", "select_cursor", "settings", "submit", "tick", "toggle_map",
            "toggle_node", "tree", "work", "zoom", "read_replica_report", "claude", "grab", "link", "work_next",
            ":frontmatter", ":go", ":pause", ":restart", ":select", ":status", ":sync", ":work", ":zoom", ":quit",
            "hill claude_model", "hill layout.app", "hill layout.claude", "hill layout.panel_claude",
            "hill panel_height", "palace notes.hide_done", "palace notes.preview", "palace notes.sort",
            "palace theme", "wrap panel_height"}
    assert sorted(seen - set(table(TABLE.read_text()))) == []
