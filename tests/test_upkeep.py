"""audit/upkeep.py: the actions a day spent keeping the list usable, counted
from an event log of the test's own (work/113)."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import upkeep  # noqa: E402

START = datetime(2026, 11, 1, 10, 0, tzinfo=timezone(timedelta(hours=1)))


def t(seconds):
    return (START + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def used(at, action, part="List", by="click", **more):
    return {"time": t(at), "event": "used", "app": "palace", "action": action, "by": by, "part": part, **more}


def panes(at, claude):
    return {"time": t(at), "event": "panes", "app": "palace", "view": "p", "claude": claude}


def log(folder, name, events, extra=()):
    path = folder / name
    path.write_text("\n".join([json.dumps(e) for e in events] + list(extra)) + "\n")
    return folder


def counts(events):
    return {column: n for (_day, column), n in upkeep.count([{**e, "at": upkeep._instant(e["time"])} for e in events]).items()}


def test_it_counts_folds_ticks_and_zooms_with_their_times():
    assert counts([used(0, "toggle_node", times=3), used(5, "tick"), used(6, "zoom", by="key"),
                   used(7, "toggle_node", part="Map"), used(8, "select_cursor", times=2)]) == \
        {"fold": 4, "tick": 1, "zoom": 1, "pick": 2, "find": 2}  # the Map's fold, then the pick: a find


def test_a_run_of_the_wheel_is_one_gesture():
    # Twelve lines' worth of wheel in one turn, the direction changing, then another turn later.
    assert counts([used(0, "scroll_down", by="wheel", times=12), used(1, "scroll_up", by="wheel"),
                   used(2, "scroll_down", by="wheel"), used(9, "scroll_down", by="wheel", times=3)]) == {"scroll": 2}


def test_something_else_between_two_wheel_turns_makes_them_two():
    assert counts([used(0, "scroll_down", by="wheel"), used(1, "toggle_node"), used(2, "scroll_down", by="wheel")]) == \
        {"scroll": 2, "fold": 1}


def test_the_preview_is_not_the_list():
    assert counts([used(0, "scroll_down", part="Preview", by="wheel"), used(1, "zoom", part="Preview", by="key")]) == {}


def test_a_mention_counts_for_nothing(tmp_path):
    """The name in a tip, a command or a line that isn't JSON; a use from another app."""
    logs = log(tmp_path, "a.jsonl", [
        {"time": t(0), "event": "tip", "app": "palace", "text": "toggle_node, tick and zoom fold the list"},
        {"time": t(1), "event": "command", "app": "palace", "command": "zoom"},
        {"time": t(2), "event": "used", "app": "hill", "action": "toggle_node", "by": "key", "part": "List"},
    ], extra=['{"event": "used", "action": "toggle_node", "part": "List"  not json', 'toggle_node'])
    total = upkeep.report(logs).splitlines()[-1].split()
    assert total == ["total", "0", "0", "0", "0", "0", "0", "0", "0", "0", "-"]


def test_going_back_is_a_pick_of_the_session_palace_moved_off():
    events = [panes(0, "A"), panes(60, "B"),  # no use before it: palace moved
              used(100, "select_cursor"), panes(100, "A")]
    assert counts(events) == {"moved": 1, "pick": 1, "back": 1}


def test_moving_off_by_your_own_pick_then_back_is_not_going_back():
    assert counts([panes(0, "A"), used(60, "select_cursor"), panes(60, "B"),
                   used(100, "select_cursor"), panes(100, "A")]) == {"pick": 2}


def test_a_pick_long_after_palace_moved_is_not_going_back():
    assert counts([panes(0, "A"), panes(60, "B"), used(60 + upkeep.BACK + 1, "select_cursor"),
                   panes(60 + upkeep.BACK + 1, "A")]) == {"moved": 1, "pick": 1}


def test_a_session_from_before_palace_told_its_uses_counts_for_nothing():
    """With no `used` line at all, every pick looks like palace moving on its own."""
    assert counts([panes(0, "A"), panes(60, "B"), panes(120, "C")]) == {}


def test_a_fold_is_only_a_fold_whatever_the_pane_does():
    """A folder never moves Claude's pane (follow_note: nothing for no note), so
    a move just after a fold is the pane catching up on an earlier pick."""
    assert counts([panes(0, "A"), used(60, "toggle_node"), panes(60, "B")]) == {"fold": 1}


def test_a_fold_is_never_going_back():
    assert counts([panes(0, "A"), panes(60, "B"), used(100, "toggle_node"), panes(100, "A")]) == {"moved": 1, "fold": 1}


def test_per100_is_upkeep_per_hundred_picks(tmp_path):
    logs = log(tmp_path, "a.jsonl", [used(0, "select_cursor", times=4), used(1, "toggle_node")])
    assert upkeep.report(logs).splitlines()[1].split() == ["2026-11-01", "4", "1", "0", "0", "0", "0", "0", "0", "1", "25"]


def hello(at):
    return {"time": t(at), "event": "hello", "app": "palace"}


def bye(at):
    return {"time": t(at), "event": "bye", "app": "palace"}


def test_the_cut_is_the_first_hello_at_or_after_it(tmp_path):
    log(tmp_path, "a.jsonl", [hello(0), used(1, "toggle_node", times=4), used(2, "select_cursor")])
    log(tmp_path, "b.jsonl", [hello(1000), used(1001, "toggle_node")])
    out = upkeep.report(tmp_path, upkeep._instant(t(500))).splitlines()
    assert out[-3].startswith(f"cut: the first palace hello at or after it, {t(1000)}")
    assert out[-2].split()[:2] + out[-2].split()[3:4] == ["before", "(1d)", "4.0"]
    assert out[-1].split()[:2] + out[-1].split()[3:4] == ["after", "(1d)", "1.0"]


def test_a_restart_of_palace_alone_cuts_inside_its_session(tmp_path):
    """`:restart` logs bye and hello in the same hill-ops session, with no `start`."""
    log(tmp_path, "a.jsonl", [hello(0), used(1, "toggle_node", times=4), bye(500), hello(501), used(502, "toggle_node")])
    out = upkeep.report(tmp_path, upkeep._instant(t(501))).splitlines()
    assert out[-2].split()[:2] + out[-2].split()[3:4] == ["before", "(1d)", "4.0"]
    assert out[-1].split()[:2] + out[-1].split()[3:4] == ["after", "(1d)", "1.0"]


def test_no_hello_since_the_cut_says_so(tmp_path):
    log(tmp_path, "a.jsonl", [hello(0), used(1, "toggle_node")])
    assert upkeep.report(tmp_path, upkeep._instant(t(500))).splitlines()[-1].startswith("no palace hello since")


def test_a_pick_right_after_scrolls_or_folds_is_a_find():
    # work/113: finding a work item, the wheel and folds just before a pick (no gap over FIND).
    assert counts([used(0, "scroll_down", by="wheel"), used(4, "toggle_node"), used(6, "scroll_down", by="wheel"),
                   used(9, "select_cursor")])["find"] == 1
    assert "find" not in counts([used(0, "select_cursor")])  # a pick with nothing before it
    assert "find" not in counts([used(0, "scroll_down", by="wheel"), used(40, "select_cursor")])  # too long after
    assert "find" not in counts([used(0, "toggle_node"), used(2, "cursor_down", by="key"), used(3, "select_cursor")])
    assert "find" not in counts([used(0, "scroll_down", by="wheel", part="Preview"), used(2, "select_cursor")])


def test_a_mean_row_rounds_its_upkeep_cell(tmp_path):
    # work/113, 2026-11-24: means of 0.1 folds and 0.2 ticks summed to 0.30000000000000004,
    # which ran into per100 ("10.66.3999999999999995").
    day = 86400
    events = [hello(0), used(1, "toggle_node"), used(2, "tick"), used(3, "tick")]
    events += [used(n * day + 4, "select_cursor") for n in range(10)]
    log(tmp_path, "a.jsonl", events)
    log(tmp_path, "b.jsonl", [hello(20 * day), used(20 * day + 1, "select_cursor")])
    before = upkeep.report(tmp_path, upkeep._instant(t(15 * day))).splitlines()[-2].split()
    assert before[:2] == ["before", "(10d)"] and len(before) == 12
    assert before[-2:] == ["0.3", "30"]
