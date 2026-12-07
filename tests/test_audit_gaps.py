"""audit/gaps.py (work/173): the gap between a scroll and the one that undoes
it, read from an event log of the test's own, never the real ones."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import gaps  # noqa: E402
import tally  # noqa: E402

UNTIL = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def t(second: int) -> str:
    return f"2026-12-01T10:{second // 60:02d}:{second % 60:02d}+01:00"


def used(second, action, times=1, ms=None, last_ms=None, part="List", by="wheel"):
    line = {"time": t(second), "event": "used", "app": "palace", "action": action, "by": by, "part": part,
            "times": times}
    if ms is not None:
        line |= {"ms": ms, "last_ms": last_ms if last_ms is not None else ms}
    return line


def write(folder: Path, name: str, lines: list) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    start = [{"time": t(0), "event": "start", "command": "palace"}]
    (folder / f"{name}.jsonl").write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n"
                                                  for x in start + lines))
    return folder


def fixture(tmp_path) -> Path:
    logs = tmp_path / "events"
    write(logs, "a", [
        used(10, "scroll_down", 35, 10_000, 13_400),
        used(14, "scroll_up", 2, 13_900, 13_950),           # 500 ms, 2 notches: an overshoot
        used(30, "scroll_down", 6, 30_000, 30_600),
        used(33, "scroll_up", 4, 33_100, 33_500),           # 2500 ms: a look back
        used(40, "scroll_down", 3, 40_000, 40_200),
        used(41, "scroll_up", 5, 40_700, 41_200),           # 500 ms but 5 notches: a look back
        "not json {",
        {"time": t(42), "event": "tip", "app": None},       # not a use: the pair still holds
        used(43, "scroll_down", 1, 41_300),                 # undoes the scroll_up: 100 ms, 1 notch
        used(50, "scroll_down", 1, 50_000, 50_000, part="Preview"),
        used(51, "scroll_up", 1, 50_800, 50_800, part="Preview"),   # Preview: 800 ms
        used(60, "cursor_down", 3, 60_000, 60_300, by="key"),
        used(61, "cursor_up", 1, 60_900, by="key"),         # the arrow keys: 600 ms
        used(70, "scroll_down", 1, 70_000),
        used(80, "scroll_up", 1, 80_000),                   # 10 s apart: no pair
        used(90, "scroll_down", 1, 90_000),
        used(91, "scroll_up", 1, 89_000),                   # a negative gap: skipped
        used(100, "scroll_down", 1, True),
        used(101, "scroll_up", 1, 101_000),                 # ms a bool: skipped
    ])
    write(logs, "b", [                                      # the old log: no ms
        used(10, "scroll_down", 9),
        used(12, "scroll_up", 3),
    ])
    return logs


def test_each_reversed_pair_has_its_gap_from_the_runs_last_notch_to_the_next_runs_first(tmp_path):
    found = gaps.pairs(fixture(tmp_path))
    assert [(p["group"], p["first"], p["second"], p["gap"], p.get("why")) for p in found] == [
        ("List", 35, 2, 500, None),
        ("List", 6, 4, 2500, None),
        ("List", 3, 5, 500, None),
        ("List", 5, 1, 100, None),
        ("Preview", 1, 1, 800, None),
        ("List arrow keys", 3, 1, 600, None),
        ("List", 1, 1, None, "negative"),
        ("List", 1, 1, None, "no ms"),
        ("List", 9, 3, None, "no ms"),
    ]


def test_the_pairs_are_tallys_reversed_signal_ones(tmp_path):
    logs = fixture(tmp_path)
    signal = tally.tally(logs, UNTIL, 30, {})["counts"]["events"]["signal"]
    reversed_ = sum(n for key, n in signal.items() if key.startswith("reversed "))
    assert len(gaps.pairs(logs)) == reversed_ == 9


def test_the_split_by_part_overshoot_within_a_second_by_two_notches_at_most(tmp_path):
    by_group = gaps.summary(gaps.pairs(fixture(tmp_path)))
    assert list(by_group) == ["List", "List arrow keys", "Preview"]
    lst = by_group["List"]
    assert (lst["pairs"], lst["skipped"]) == (4, {"negative": 1, "no ms": 2})
    assert (lst["overshoot"], lst["look_back"]) == (2, 2)
    assert lst["buckets"] == {"<= 0.5 s": 3, "<= 1 s": 0, "<= 2 s": 0, "<= 5 s": 1, "> 5 s": 0}
    assert lst["quantiles"]["p50"] == 500 and lst["quantiles"]["p90"] == 2500
    assert lst["actions"] == {"scroll_down>scroll_up": 3, "scroll_up>scroll_down": 1}
    assert (by_group["Preview"]["overshoot"], by_group["List arrow keys"]["overshoot"]) == (1, 1)
    text = gaps.report(by_group)
    assert "List: 4 pairs with a gap; skipped: 1 negative, 2 no ms" in text
    assert "first guess" in text and "overshoot 2, look back 2" in text


def test_count_prints_the_usable_pairs_of_one_part(tmp_path, capsys):
    logs = fixture(tmp_path)
    for part, n in (("List", 4), ("Preview", 1), ("List arrow keys", 1), ("Map", 0)):
        assert gaps.main(["--logs", str(logs), "--count", part]) == 0
        assert capsys.readouterr().out == f"{n}\n"


def test_no_logs_no_pairs(tmp_path, capsys):
    assert gaps.main(["--logs", str(tmp_path / "none")]) == 0
    assert capsys.readouterr().out == "no reversed pairs in the logs\n"
