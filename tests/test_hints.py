"""palace names a shorter way to an action you take the long way, a few
times, then stops (work/146): which actions have one, from
docs/actions.md and palace's keys, and the counts that fade it."""

import json

import pytest

from hill import hints
from hill.app import COMMANDS, shorter_way

ROWS = hints.table(
    "| Action | Names |\n|---|---|\n"
    "| zoom the list | `zoom`, `:zoom`, `old_zoom` (retired 2026-11-01) |\n"
    "| scroll the view | `grab` (Textual), `:scroll` |\n"
)


def test_a_command_or_a_click_names_the_key_of_its_row():
    keys = {"zoom": "z", "old_zoom": "o", "grab": "g"}
    assert hints.shorter_way("zoom", "command", ROWS, keys) == ("z", "zoom the list")
    assert hints.shorter_way(":zoom", "click", ROWS, {}) is None  # a click is told by its key action
    assert hints.shorter_way("zoom", "click", ROWS, keys) == ("z", "zoom the list")
    assert hints.shorter_way("zoom", "key", ROWS, keys) is None  # the short way already
    assert hints.shorter_way("zoom now", "command", ROWS, keys) is None  # with an argument, not the key's action
    assert hints.shorter_way("scroll", "command", ROWS, keys) is None  # a Textual name is no key of palace's
    assert hints.shorter_way("nothing", "command", ROWS, keys) is None  # in no row


def test_a_retired_name_is_never_offered():
    assert hints.shorter_way("zoom", "command", ROWS, {"old_zoom": "o"}) is None


COMMAND_KEYS = {
    "new": "n", "rename": "r", "edit": "e", "search": None, "status": "w", "select": None, "set-status": None,
    "work": None, "replica": None, "go": None, "resume": None, "sync": None, "scan": None, "map": "m", "home": "h", "here": "g",
    "zoom": "z", "tick": "t", "calendar": "c", "preview": "p", "frontmatter": None, "full": "f", "settings": ",",
    "shell": "!", "restart": None, "pause": None, "quit": "q",
}
"""Each of palace's commands, typed bare, and the key that does the same: bare `:search` shows all
notes again, which is Esc's, not `/`'s."""


def test_each_command_names_its_key_or_none():
    assert set(COMMAND_KEYS) == {command[0] for command in COMMANDS}  # a new command gets its line here
    got = {name: (way or (None,))[0] for name, way in ((name, shorter_way(name, "command")) for name in COMMAND_KEYS)}
    assert got == COMMAND_KEYS


@pytest.mark.parametrize("line", ["tick garden", "status done", "search x", "settings list", "work hill 146",
                                  "restart all", "go all"])
def test_a_command_with_an_argument_names_none(line):
    assert shorter_way(line, "command") is None


@pytest.mark.parametrize("name,key", [
    ("tick", "t"),  # a project's box
    ("edit", "e"),  # the preview's hint
    ("open_session", None), ("toggle_node", None), ("select_cursor", None), ("job_why", None),
    ("desk_pick", None), ("decide_pick", None), ("work_next", None), ("job_start", None), ("go_all", None),
    ("read_replica_report", None), ("go_overview", None),
])
def test_a_click_names_its_key_or_none(name, key):
    way = shorter_way(name, "click")
    assert (way[0] if way else None) == key


def test_a_key_names_none():
    assert shorter_way("zoom", "key") is None


def test_the_hint_shows_at_the_1st_3rd_and_10th_long_use(tmp_path):
    counts = hints.Hints(tmp_path / "hints.json")
    shown = [n for n in range(1, 21) if counts.long("zoom")]
    assert shown == [1, 3, 10]


def test_the_key_used_twice_ends_the_hints(tmp_path):
    counts = hints.Hints(tmp_path / "hints.json")
    assert counts.long("zoom")
    counts.short("zoom")
    assert counts.long("zoom") is False and counts.long("zoom") is True  # once isn't enough
    counts.short("zoom")
    assert not any(counts.long("zoom") for _ in range(20))


def test_the_counts_survive_a_restart_and_are_by_action(tmp_path):
    path = tmp_path / "hints.json"
    hints.Hints(path).long("zoom")
    again = hints.Hints(path)
    assert again.long("zoom") is False and again.long("zoom") is True  # the 2nd, then the 3rd
    assert again.long("search") is True  # another action counts apart
    assert json.loads(path.read_text())["zoom"] == {"long": 3, "shown": 2, "short": 0}


def test_a_broken_or_unwritable_file_never_fails(tmp_path):
    path = tmp_path / "hints.json"
    path.write_text("{not json")
    assert hints.Hints(path).long("zoom") is True  # read as none yet
    path.write_text('["a list"]')
    assert hints.Hints(path).long("zoom") is True
    blocked = tmp_path / "file"
    blocked.write_text("")
    counts = hints.Hints(blocked / "hints.json")  # its folder is a file: nothing can be written
    assert counts.long("zoom") is True and counts.long("zoom") is False


def test_no_table_names_none(monkeypatch, tmp_path):
    monkeypatch.setattr(hints, "ACTIONS", tmp_path / "missing.md")
    hints.rows.cache_clear()
    try:
        assert hints.rows() == {}
    finally:
        hints.rows.cache_clear()
