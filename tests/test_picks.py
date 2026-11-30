"""audit/picks.py: the picks in palace's list, which were finds, and the
ledger a count atom reads (work/113, 150), on event logs of the test's own."""

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import picks  # noqa: E402
import upkeep  # noqa: E402

START = datetime(2026, 11, 21, 10, 0, tzinfo=timezone(timedelta(hours=1)))
WORDS = {"line": "item", "turn": "yours", "overview": "top", "zoomed": "no"}


def t(seconds):
    return (START + timedelta(seconds=seconds)).isoformat(timespec="microseconds")


def used(at, action, part="List", by="click", **more):
    return {"time": t(at), "event": "used", "app": "palace", "action": action, "by": by, "part": part, **more}


def pick(at, **more):
    return used(at, "select_cursor", **{**WORDS, **more})


def found(events):
    return [(e["time"], f) for e, f in picks.picks([{**e, "at": upkeep._instant(e["time"])} for e in events])]


def test_a_pick_right_after_the_wheel_or_folds_is_a_find():
    events = [used(0, "scroll_down", by="wheel"), used(4, "toggle_node"), pick(9),  # a find
              pick(12),  # nothing before it
              used(20, "scroll_down", by="wheel"), pick(60),  # too long after
              used(70, "toggle_node"), used(72, "cursor_down", by="key"), pick(73),  # another use between
              used(80, "scroll_down", by="wheel", part="Preview"), pick(82)]  # not the list
    assert [f for _, f in found(events)] == [True, False, False, False, False]


def test_upkeep_counts_its_finds_by_the_same_rule():
    events = [used(0, "scroll_down", by="wheel"), pick(3, times=2), used(5, "toggle_node"), pick(7), pick(9)]
    counted = upkeep.count([{**e, "at": upkeep._instant(e["time"])} for e in events])
    assert sum(n for (_, column), n in counted.items() if column == "find") == 3  # with its times, as before


def test_rows_are_the_picks_with_the_words_and_nothing_else(tmp_path):
    (tmp_path / "s.jsonl").write_text("\n".join([
        json.dumps(used(0, "scroll_down", by="wheel")), json.dumps(pick(2, times=2)),
        json.dumps(used(4, "select_cursor")),  # from before the words: left out
        json.dumps({"time": t(5), "event": "tip", "app": "palace", "text": "select_cursor after scroll_down"}),
        'not json "select_cursor"',
        json.dumps(pick(8, line="note", turn=None, overview=None, title="never kept")),
    ]) + "\n")
    rows = picks.rows(tmp_path, "server", START - timedelta(days=1), START + timedelta(days=1))
    assert rows == [
        {"host": "server", "log": "s.jsonl", "seq": 2, "time": t(2), "line": "item", "turn": "yours", "overview": "top",
         "zoomed": "no", "times": 2, "find": True},
        {"host": "server", "log": "s.jsonl", "seq": 6, "time": t(8), "line": "note", "turn": None, "overview": None,
         "zoomed": "no", "times": 1, "find": False},
    ]
    assert picks.rows(tmp_path, "server", START + timedelta(hours=1), START + timedelta(days=1)) == []


def test_the_ledger_adds_each_pick_once_and_the_atoms_pattern_counts_its_finds(tmp_path):
    a = {"host": "server", "log": "s.jsonl", "seq": 2, "time": t(2), "line": "item", "turn": "yours", "overview": "top",
         "zoomed": "no", "times": 1, "find": True}
    b = {**a, "seq": 3, "time": t(3), "find": False}
    mac = {**a, "host": "laptop"}  # the same instant on the other machine is another pick
    ledger = tmp_path / "picks.jsonl"
    assert picks.record(ledger, [a, b]) == {"added": 2, "picks": 2, "finds": 1}
    assert picks.record(ledger, [a, b, mac, "junk", {"host": "x"}]) == {"added": 1, "picks": 3, "finds": 2}
    lines = ledger.read_text().splitlines()
    # 113's after: counts `fileMatches {pattern: '"find": true'}`: the exact pattern, on the lines written.
    assert sum(bool(re.search(picks.FOUND, line)) for line in lines) == 2
    assert picks.FOUND == '"find": true'
    ledger.write_text(ledger.read_text() + "half a line\n")  # a line that isn't a row is kept, never a crash
    assert picks.record(ledger, [a]) == {"added": 0, "picks": 3, "finds": 2}


def test_two_picks_in_one_second_are_two_rows_in_the_ledger(tmp_path):
    # hill-ops logs `time` to the second: a double pick shares it, so the key
    # is the line's place in its log, which only grows (work/150: the
    # first ledger held 178 of 180 picks).
    same = (START + timedelta(seconds=5)).isoformat(timespec="seconds")
    (tmp_path / "s.jsonl").write_text("".join(json.dumps({**pick(0), "time": same}) + "\n" for _ in range(2)))
    rows = picks.rows(tmp_path, "server", START - timedelta(days=1), START + timedelta(days=1))
    assert [row["seq"] for row in rows] == [1, 2]
    ledger = tmp_path / "picks.jsonl"
    assert picks.record(ledger, rows)["picks"] == 2
    assert picks.record(ledger, rows)["added"] == 0
