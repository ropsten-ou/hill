"""The tally's signals (audit/tally.py, kind `signal`, work/156): the uses
that lead nowhere, counted from an event log of the test's own, and the
error kinds table that agrees with docs/usability-signals.md."""

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import tally  # noqa: E402

UNTIL = datetime(2026, 10, 26, 12, tzinfo=timezone.utc)


def write_log(folder: Path, name: str, events: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def t(second: int, hour: int = 10) -> str:
    return f"2026-10-20T{hour:02d}:{second // 60:02d}:{second % 60:02d}+01:00"


def signals(tmp_path, events, unit="events", splits=None, part="counts"):
    write_log(tmp_path / "events", "a", [{"time": t(0), "event": "start", "command": "palace"}] + events)
    result = tally.tally(tmp_path / "events", UNTIL, 30, splits or {})
    return result[part].get(unit, {}).get("signal", {}), result


def used(second, action, part="List", by="key", hour=10):
    return {"time": t(second, hour), "event": "used", "app": "palace", "action": action, "by": by, "part": part}


def test_a_question_counts_answered_or_cancelled_by_the_use_before_its_ask(tmp_path):
    counts, _ = signals(tmp_path, [
        used(1, "go_all", by="click"),
        used(2, "scroll_down", by="wheel"),  # a move: not the use before
        {"time": t(3), "event": "ask", "app": "palace"},
        {"time": t(5), "event": "answer", "app": "palace", "answered": False},
        {"time": t(9), "event": "command", "app": "palace", "name": "restart"},
        {"time": t(10), "event": "ask", "app": "palace"},
        {"time": t(12), "event": "answer", "app": "palace", "answered": True},
        used(20, "go_all", by="click"),
        {"time": t(21), "event": "ask", "app": "palace"},
        {"time": t(22), "event": "answer", "app": "palace", "answered": False},
    ])
    assert counts["question cancelled after palace List go_all"] == 2
    assert counts["question answered after palace :restart"] == 1
    assert "question answered after palace List go_all" not in counts


def test_a_question_with_no_use_before_it_counts_after_nothing(tmp_path):
    counts, _ = signals(tmp_path, [
        {"time": t(3), "event": "ask", "app": "palace"},
        {"time": t(5), "event": "answer", "app": "palace", "answered": False},
    ])
    assert counts == {"question cancelled after nothing": 1}


def test_a_cancelled_question_counts_under_the_screen_of_the_use_before_it(tmp_path):
    split = datetime(2026, 10, 20, 9, 0, 10, tzinfo=timezone.utc)  # 10:00:10 at +01:00
    since, _ = signals(tmp_path, [
        used(1, "go_all", by="click"),
        {"time": t(3), "event": "ask", "app": "palace"},
        {"time": t(5), "event": "answer", "app": "palace", "answered": False},
        used(20, "go_all", by="click"),
        {"time": t(21), "event": "ask", "app": "palace"},
        {"time": t(22), "event": "answer", "app": "palace", "answered": False},
    ], splits={"Notes": split}, part="since")
    assert since == {"question cancelled after palace List go_all": 1}


def test_a_use_undone_within_5_seconds_in_the_same_part_counts_as_reversed(tmp_path):
    counts, _ = signals(tmp_path, [
        used(1, "scroll_down", by="wheel"),
        used(2, "scroll_down", by="wheel"),
        used(4, "scroll_up", by="wheel"),         # reversed
        used(20, "scroll_down", by="wheel"),      # 16 s after: not
        used(21, "scroll_up", part="Preview", by="wheel"),  # another part: not
        used(30, "fold"),
        used(33, "unfold"),                        # reversed
    ])
    assert counts == {"reversed List scroll_down>scroll_up": 1, "reversed List fold>unfold": 1}


def test_a_tips_offer_counts_offered_and_left_unless_taken_before_the_next_tip_or_ask(tmp_path):
    tip = lambda s, **offer: {"time": t(s), "event": "tip", "app": "palace", "text": "a tip",  # noqa: E731
                              "setting": None, "command": None, "help": None, **offer}
    counts, _ = signals(tmp_path, [
        tip(1, help="List"),
        {"time": t(5), "event": "claude.take", "app": "palace", "by": "tip"},   # taken
        tip(10, command="zoom"),
        tip(20, setting={"key": ["notes", "zoom_style"]}),                      # the one before: left
        {"time": t(25), "event": "claude.ask", "app": "palace"},
        {"time": t(30), "event": "claude.take", "app": "palace", "by": "key"},  # takes the answer: this tip left
        tip(40),                                                                # no offer: neither
        tip(50, help="Map"),                                                    # the session ends: left
    ])
    assert counts == {"tip offered": 4, "tip left": 3}


def test_a_tip_left_at_the_end_counts_in_the_tips_hour(tmp_path):
    counts, _ = signals(tmp_path, [
        {"time": t(1, hour=9), "event": "tip", "app": "palace", "help": "List"},
        used(1, "zoom", hour=11),
    ], unit="hours")
    assert counts == {"tip offered": 1, "tip left": 1}


def test_an_error_counts_by_its_kind_never_its_text(tmp_path):
    counts, result = signals(tmp_path, [
        {"time": t(1), "event": "error", "app": "palace", "what": "Claude's pane didn't start"},
        {"time": t(2), "event": "error", "app": "palace", "what": "Claude's pane didn't start"},
        {"time": t(3), "event": "problem", "app": "palace", "text": "Claude on hill 105-cut-off has stopped"},
        {"time": t(4), "event": "problem", "app": None, "text": "something new at /Users/someone/notes/secret.md"},
        {"time": t(5), "event": "crash", "app": "palace", "error": "Traceback in the strip"},
    ])
    assert counts == {"error claude-pane-didnt-start": 2, "problem claude-stopped": 1,
                      "problem other": 1, "crash other": 1}
    assert "secret" not in json.dumps(result) and "105-cut-off" not in json.dumps(result)
    assert result["counts"]["events"]["screen"]["Problems and errors"] == 4  # a crash isn't one of its events


def test_an_error_kind_reads_the_messages_first_words_not_a_mention():
    kind = tally.error_kind
    assert kind("Claude's pane didn't start") == "claude-pane-didnt-start"
    assert kind("sync failed: exit 128") == "sync-failed"
    assert kind("Claude on project item has stopped") == "claude-stopped"
    # mentions: a kind's words inside a longer message, a path, a longer word
    assert kind("the strip said Claude's pane didn't start") == "other"
    assert kind("/Users/x/sync failed/notes.md") == "other"
    assert kind("sync failedness") == "other"
    assert kind("Claude on hill: the preview has stopped") == "other"
    assert kind("preview has stopped") == "preview-stopped"
    assert kind(None) == "other" and kind("") == "other"


def test_the_error_kinds_are_the_signals_docs():
    doc = (ROOT / "docs" / "usability-signals.md").read_text()
    table = doc.split("### Errors by kind")[1].split("\n\n")[2]
    rows = []
    for line in table.splitlines()[2:]:
        kind, starts = (cell.strip() for cell in line.split("|")[1:3])
        rows.append((kind.strip("`"), starts.strip("`")))
    assert rows == [(kind, words) for kind, words in tally.ERROR_WORDS]


def test_a_tally_with_signals_says_so_and_merge_names_one_without(tmp_path):
    _, one = signals(tmp_path, [])
    assert one["signals"] is True
    two = dict(one, hosts=["mac"])
    two.pop("signals")  # a machine whose checkout predates work/156
    assert tally.merge([one, two])["differ"] == ["signals"]
    assert tally.merge([one, dict(one, hosts=["mac"])])["differ"] == []


def test_a_finding_keyed_on_a_signal_grades_on_the_signals_own_count():
    import regrade

    counts = {unit: {"signal": {"question cancelled after palace List go_all": n}}
              for unit, n in (("events", 21), ("sessions", 14), ("hours", 15))}
    row = {"id": "f", "title": "from use", "from": "use", "impact": 2, "unit": "hours",
           "counts": {"signal question cancelled after palace List go_all": {}}, "closed": None, "done": None}
    out, errors = regrade.regrade([json.dumps(row)], {"counts": counts}, "2026-11-27")
    assert errors == []
    graded = json.loads(out[0])
    assert graded["counts"] == {"signal question cancelled after palace List go_all":
                                {"events": 21, "sessions": 14, "hours": 15}}
    assert graded["grade"] == 30 and graded["from"] == "use"
