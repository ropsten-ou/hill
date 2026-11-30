"""The usability audit's tally (audit/tally.py): what it counts from an
event log of the test's own, and that its screens are the principles
doc's."""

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


def at(day: int, hour: int = 10) -> str:
    return f"2026-10-{day:02d}T{hour:02d}:00:00+01:00"


def test_the_screens_are_the_principles_docs_screen_map():
    doc = (ROOT / "docs" / "usability-principles.md").read_text()
    table = doc.split("### Screens and their events")[1].split("\n\n")[2]
    rows = [line.split("|")[1].strip() for line in table.splitlines()[2:]]
    assert rows == tally.SCREENS


def test_the_tally_counts_screens_settings_commands_and_keys(tmp_path):
    logs = tmp_path / "events"
    write_log(logs, "a", [
        {"time": at(20), "event": "start", "command": "palace", "cols": 254, "rows": 60},
        {"time": at(20), "event": "panes", "app": "palace", "view": "preview", "claude": "Claude"},
        {"time": at(20), "event": "panes", "app": "palace", "view": "preview", "claude": None},
        {"time": at(20), "event": "settings.open", "app": "palace", "group": "list"},
        {"time": at(20), "event": "settings.changed", "app": "palace", "group": "list", "key": ["notes", "hide_done"], "value": "now"},
        {"time": at(20), "event": "settings.changed", "app": "wrap", "group": "layout", "key": ["panel_height"], "value": 9, "by": "drag"},
        {"time": at(20), "event": "settings.changed", "app": "hill", "group": "layout", "key": ["panel_height"], "value": 8, "by": "drag"},
        {"time": at(20), "event": "command", "app": "palace", "name": "restart"},
        {"time": at(20), "event": "used", "app": "palace", "action": "cursor_down", "by": "key", "part": "List", "times": 7},
        {"time": at(20), "event": "used", "app": "palace", "action": "scroll_down", "by": "key", "part": "Preview", "times": 2},
        {"time": at(20), "event": "used", "app": "palace", "action": "settings", "by": "key", "part": "List", "times": 1},
        {"time": at(20), "event": "start", "command": "micro"},
    ])
    result = tally.tally(logs, UNTIL, 30, {})
    events = result["counts"]["events"]
    screens = events["screen"]
    assert screens["Notes"] == 1  # micro's session isn't palace's
    assert screens["Preview"] == 2 and screens["Claude's pane"] == 1
    assert screens["The panel: settings"] == 1  # the strip's own event, not its `used` as well
    assert screens["Layout (widths, borders)"] == 2
    assert events["setting"] == {"hill panel_height": 2, "palace notes.hide_done": 1}  # wrap is hill
    assert events["command"] == {"palace restart": 1}
    assert events["used"]["palace List cursor_down key"] == 7  # a run's times, not one
    assert result["sessions"] == 2 and result["windows"] == {"254x60": 1}


def test_each_screen_is_counted_in_events_sessions_and_hours(tmp_path):
    # The preview logs a `panes` on every move, the list once a session:
    # counted as events the two can't be compared, as hours they can.
    logs = tmp_path / "events"
    write_log(logs, "a", [{"time": at(20, 10), "event": "start", "command": "palace"}]
              + [{"time": f"2026-10-20T10:{m:02d}:00+01:00", "event": "panes", "app": "palace", "view": "p"} for m in range(30)]
              + [{"time": at(20, 11), "event": "settings.open", "app": "palace"},
                 {"time": at(20, 13), "event": "used", "app": "palace", "action": "cursor_down", "by": "key", "part": "List"}])
    write_log(logs, "b", [{"time": at(21, 9), "event": "start", "command": "palace"},
                          {"time": at(21, 9), "event": "panes", "app": "palace", "view": "p"}])
    result = tally.tally(logs, UNTIL, 30, {})
    assert result["unit"] == tally.UNIT == "hours" and result["format"] == tally.FORMAT
    count = {unit: result["counts"][unit]["screen"] for unit in tally.UNITS}
    assert count["events"]["Preview"] == 31 and count["events"]["Notes"] == 2
    assert count["sessions"]["Preview"] == 2 and count["sessions"]["Notes"] == 2
    # Notes: every hour a palace session logged anything (10, 11, 13; 9)
    assert count["hours"]["Preview"] == 2 and count["hours"]["Notes"] == 4
    assert count["hours"]["The panel: settings"] == 1
    assert result["counts"]["hours"]["used"] == {"palace List cursor_down key": 1}


def test_a_control_counts_its_ways_together_under_its_screen(tmp_path):
    # A control of palace's own (work item 085) is its part and action,
    # whatever way it came (key, click, wheel): `control` adds the ways
    # up, an hour or a session once, where adding `used`'s would count
    # them twice. A `used` the strip writes after `end` (it flushes as it
    # quits) counts as well; a strip key adds nothing to a screen.
    logs = tmp_path / "events"
    write_log(logs, "a", [
        {"time": at(20, 10), "event": "start", "command": "palace"},
        {"time": at(20, 10), "event": "used", "app": "palace", "action": "select_cursor", "by": "click", "part": "List", "times": 3},
        {"time": at(20, 10), "event": "used", "app": "palace", "action": "select_cursor", "by": "key", "part": "List", "times": 2},
        {"time": at(20, 11), "event": "used", "app": "palace", "action": "scroll_down", "by": "wheel", "part": "Preview", "times": 4},
        {"time": at(20, 11), "event": "used", "app": "palace", "action": "settings", "by": "key", "part": "List"},
        {"time": at(20, 11), "event": "settings.open", "app": "palace", "group": "list"},
        {"time": at(20, 12), "event": "end", "app": "palace"},
        {"time": at(20, 12), "event": "used", "app": "palace", "action": "quit", "by": "key", "part": "List"},
    ])
    write_log(logs, "b", [
        {"time": at(21, 9), "event": "start", "command": "palace"},
        {"time": at(21, 9), "event": "used", "app": "palace", "action": "select_cursor", "by": "click", "part": "List"},
    ])
    result = tally.tally(logs, UNTIL, 30, {"Notes": datetime(2026, 10, 21, tzinfo=timezone.utc)})
    count = {unit: result["counts"][unit]["control"] for unit in tally.UNITS}
    assert count["events"]["palace List select_cursor"] == 6
    assert count["sessions"]["palace List select_cursor"] == 2  # both ways in a, once
    assert count["hours"]["palace List select_cursor"] == 2  # 10 in a, 9 in b
    assert result["counts"]["hours"]["used"]["palace List select_cursor click"] == 2
    assert count["events"]["palace Preview scroll_down"] == 4
    assert count["events"]["palace List quit"] == 1  # after `end`, still counted
    assert count["events"]["palace List settings"] == 1
    assert result["counts"]["events"]["screen"]["The panel: settings"] == 1  # its open, not the key too
    assert result["counts"]["events"]["screen"]["Notes"] == 2  # a session's start, as before
    assert result["since"]["events"]["control"] == {"palace List select_cursor": 1}  # split with Notes


def test_a_control_a_command_and_a_setting_count_under_their_action_too(tmp_path):
    # docs/actions.md maps each name to its action (work/140): a retired
    # name adds into its action, a key and its command met in one hour
    # count that hour once, and a name with no row (hill-ops's own
    # command, a command logged with no name) counts no action.
    logs = tmp_path / "events"
    write_log(logs, "a", [
        {"time": at(20, 10), "event": "start", "command": "palace"},
        {"time": at(20, 10), "event": "used", "app": "palace", "action": "go_all", "by": "click", "part": "List"},
        {"time": at(20, 10), "event": "used", "app": "palace", "action": "go_overview", "by": "click", "part": "List"},
        {"time": at(20, 11), "event": "used", "app": "palace", "action": "zoom", "by": "key", "part": "List"},
        {"time": at(20, 11), "event": "command", "app": "palace", "name": "zoom"},
        {"time": at(20, 11), "event": "settings.changed", "app": "palace", "key": ["notes", "hide_done"]},
        {"time": at(20, 11), "event": "settings.changed", "app": "wrap", "key": ["panel_height"]},
        {"time": at(20, 11), "event": "used", "app": "palace", "action": "move(-3)", "by": "key", "part": "Calendar"},
        {"time": at(20, 12), "event": "command", "app": "hill", "name": "close"},
        {"time": at(20, 12), "event": "command", "app": "palace", "name": None},
    ])
    write_log(logs, "b", [
        {"time": at(21, 9), "event": "start", "command": "palace"},
        {"time": at(21, 9), "event": "used", "app": "palace", "action": "go_overview", "by": "click", "part": "List"},
    ])
    result = tally.tally(logs, UNTIL, 30, {})
    count = {unit: result["counts"][unit]["action"] for unit in tally.UNITS}
    assert count["events"] == {"give the go to all here": 3, "zoom on the ticked projects": 2, "hide done items": 1,
                               "the panel's height": 1, "move the calendar's day": 1}
    assert count["sessions"]["give the go to all here"] == 2
    assert count["hours"]["give the go to all here"] == 2  # 10 in a, 9 in b
    assert count["hours"]["zoom on the ticked projects"] == 1  # the key and :zoom in one hour
    assert result["counts"]["events"]["control"]["palace List go_overview"] == 2  # the names keep their counts
    assert result["counts"]["events"]["command"]["hill close"] == 1


def test_the_tally_reads_the_table_it_is_given(tmp_path):
    logs = tmp_path / "events"
    write_log(logs, "a", [{"time": at(20), "event": "start", "command": "palace"},
                          {"time": at(20), "event": "used", "app": "palace", "action": "zoom", "by": "key", "part": "List"},
                          {"time": at(20), "event": "used", "app": "palace", "action": "tick", "by": "key", "part": "List"}])
    table = "| Action | Names |\n|---|---|\n| zoom | `zoom`, `zoom_old` (retired 2026-11-01) |\n"
    result = tally.tally(logs, UNTIL, 30, {}, actions=table)
    assert result["counts"]["events"]["action"] == {"zoom": 1}


def test_the_tables_parser_reads_marks_and_refuses_a_name_in_two_rows():
    rows = tally.table("| Action | Names |\n|---|---|\n| zoom | `zoom`, `:zoom`, `toggle_map` (retired 2026-11-01) |\n"
                       "| scroll | `grab` (Textual) |\n")
    assert rows == {"zoom": ("zoom", ""), ":zoom": ("zoom", ""), "toggle_map": ("zoom", "retired 2026-11-01"),
                    "grab": ("scroll", "Textual")}
    try:
        tally.table("| a | `x` |\n| b | `x` |\n")
    except ValueError as error:
        assert "x is in two rows" in str(error)
    else:
        raise AssertionError("a name in two rows passed")


def test_the_tally_counts_only_the_days_asked_for(tmp_path):
    logs = tmp_path / "events"
    write_log(logs, "old", [{"time": "2026-09-01T10:00:00+01:00", "event": "start", "command": "palace"}])
    write_log(logs, "new", [{"time": at(25), "event": "start", "command": "palace"},
                            {"time": "2026-10-27T10:00:00+01:00", "event": "help.open", "app": "palace"}])
    result = tally.tally(logs, UNTIL, 30, {})
    assert result["counts"] == {unit: {"screen": {"Notes": 1}} for unit in tally.UNITS}
    assert result["files"] == 1


def test_a_screen_changed_for_the_audit_counts_before_and_since(tmp_path):
    logs = tmp_path / "events"
    events = []
    for day in (10, 12, 22, 24):
        events += [{"time": at(day), "event": "start", "command": "palace"},
                   {"time": at(day), "event": "settings.open", "app": "palace", "group": "list"},
                   {"time": at(day), "event": "help.open", "app": "palace", "section": "List"}]
    write_log(logs, "a", events)
    split = datetime(2026, 10, 20, tzinfo=timezone.utc)
    result = tally.tally(logs, UNTIL, 30, {"The panel: settings": split})
    assert result["counts"]["events"]["screen"]["The panel: settings"] == 4
    assert result["since"]["events"] == {"screen": {"The panel: settings": 2}}  # help isn't split
    assert result["since"]["hours"] == {"screen": {"The panel: settings": 2}}
    assert result["sessions_since"] == {"The panel: settings": 2}


def test_the_trace_of_the_focus_counts_for_nothing(tmp_path):
    # hill-ops logs each move of the focus since work/125: not a use, and
    # an hour with nothing else in it isn't an hour palace was used.
    logs = tmp_path / "events"
    trace = [{"time": at(20, 14), "event": e, "app": None, "pane": "%3", "ms": 1}
             for e in ("focus", "focus.take", "focus.select", "focus.hidden")]
    write_log(logs, "a", [{"time": at(20, 10), "event": "start", "command": "palace"}, *trace])
    result = tally.tally(logs, UNTIL, 30, {})
    assert result["counts"]["hours"]["screen"]["Notes"] == 1  # 10 only, not 14
    assert result["last"] == "2026-10-20T09:00Z"


def test_lines_that_arent_events_are_skipped(tmp_path):
    logs = tmp_path / "events"
    logs.mkdir()
    (logs / "a.jsonl").write_text('not json\n[1]\n{"event": "start", "command": "palace"}\n'
                                  f'{{"time": "{at(20)}", "event": "start", "command": "palace"}}\n')
    assert tally.tally(logs, UNTIL, 30, {})["sessions"] == 1


def test_tallies_from_two_machines_add_up(tmp_path):
    mac, server = tmp_path / "mac", tmp_path / "server"
    write_log(mac, "a", [{"time": at(20), "event": "start", "command": "palace"},
                         {"time": at(20), "event": "used", "app": "palace", "action": "zoom", "by": "key", "part": "List", "times": 1}])
    write_log(server, "b", [{"time": at(21), "event": "start", "command": "hill"},
                            {"time": at(21), "event": "used", "app": "palace", "action": "zoom", "by": "key", "part": "List", "times": 3}])
    one, two = tally.tally(mac, UNTIL, 30, {}), tally.tally(server, UNTIL, 30, {})
    one["hosts"], two["hosts"] = ["mac"], ["server"]
    one["transcripts"], two["transcripts"] = 3, 4
    both = tally.merge([one, two])
    assert both["hosts"] == ["mac", "server"] and both["sessions"] == 2 and both["transcripts"] == 7
    assert both["counts"]["events"]["used"] == {"palace List zoom key": 4}
    assert both["counts"]["hours"]["used"] == {"palace List zoom key": 2}
    assert both["counts"]["hours"]["screen"] == {"Notes": 2}
    assert both["unit"] == "hours" and both["differ"] == []
    assert both["counts"]["events"]["action"] == {"zoom on the ticked projects": 4}
    one.pop("actions")  # a machine whose checkout predates work/140
    assert tally.merge([one, two])["differ"] == ["actions"]


def test_machines_tallied_hours_apart_dont_differ_but_each_span_is_kept(tmp_path):
    # The laptop's tally is from its last sync before it slept, the
    # server's from 02:00: their windows are hours apart every night.
    one = tally.tally(tmp_path, UNTIL, 30, {})
    two = tally.tally(tmp_path, datetime(2026, 10, 27, 1, tzinfo=timezone.utc), 30, {})
    one["hosts"], two["hosts"] = ["server"], ["mac"]
    both = tally.merge([one, two])
    assert both["differ"] == [] and both["until"] == "2026-10-26T12:00Z"
    assert both["spans"] == {"server": ["2026-09-26T12:00Z", "2026-10-26T12:00Z"],
                             "mac": ["2026-09-27T01:00Z", "2026-10-27T01:00Z"]}
    two["splits"] = {"Notes": "2026-10-22T10:00Z"}
    assert tally.merge([one, two])["differ"] == ["splits"]


def test_splits_are_accepted_findings_whose_item_is_done(tmp_path):
    findings = tmp_path / "findings.jsonl"
    findings.write_text("\n".join(json.dumps(row) for row in [
        {"screen": "Notes", "verdict": "accepted", "done": "2026-10-20T10:00Z"},
        {"screen": "Notes", "verdict": "accepted", "done": "2026-10-22T10:00Z"},
        {"screen": "Help", "verdict": "accepted"},  # its item isn't done
        {"screen": "Preview", "verdict": "rejected", "done": "2026-10-22T10:00Z"},
        {"screen": "Nowhere", "verdict": "accepted", "done": "2026-10-22T10:00Z"},
    ]) + "\nnot json\n")
    assert tally.splits(findings) == {"Notes": "2026-10-22T10:00Z"}
    assert tally.splits(tmp_path / "none.jsonl") == {}


def test_the_tally_takes_its_splits_from_the_findings(tmp_path, capsys):
    # The laptop's sync tallies with the same findings as the server's
    # nightly run, so the two split alike and merge.
    findings = tmp_path / "findings.jsonl"
    findings.write_text(json.dumps({"screen": "Notes", "verdict": "accepted", "done": "2026-10-22T10:00Z"}) + "\n")
    assert tally.main(["--logs", str(tmp_path / "events"), "--until", "2026-10-26T12:00Z",
                       "--findings", str(findings)]) == 0
    assert json.loads(capsys.readouterr().out)["splits"] == {"Notes": "2026-10-22T10:00Z"}


def write_transcript(folder: Path, name: str, lines: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))


def typed(text, day=20, hour=10, uuid=None, **more) -> dict:
    return {"type": "user", "timestamp": f"2026-10-{day:02d}T{hour:02d}:00:00.000Z",
            "uuid": uuid or f"{text}-{day}-{hour}", "message": {"role": "user", "content": text}, **more}


def test_the_prompts_list_is_the_principles_docs():
    doc = (ROOT / "docs" / "usability-principles.md").read_text()
    table = doc.split("### What you type to Claude")[1].split("\n\n")[2]
    rows = {}
    for line in table.splitlines()[2:]:
        action, words = (cell.strip() for cell in line.split("|")[1:3])
        rows.update({word: action for word in re.findall(r"`([^`]+)`", words)})
    assert rows == tally.PROMPTS


GLYPH = re.compile(r"[^\w\s().,/:'…\-]")
"""A mark's symbols, without the words and numbers around it (`049⌛`,
`N❓`, `● open`), a variation selector left off (🕳️ is 🕳)."""


def glyphs(text: str) -> set[str]:
    return set(GLYPH.findall(text.replace("️", "")))


def legend() -> set[str]:
    import hill.app

    return {glyph for group, entries in hill.app.HELP if group == "Work items" for key, _ in entries
            for glyph in glyphs(key)}


def test_every_mark_palace_draws_is_in_the_helps_legend():
    import hill.app as app

    drawn = glyphs("".join([app.STAR, app.PAUSED, app.CUT, app.APART, app.DROPPED, app.WAITS, app.DECIDE, app.PUSHED_BY,
                            *app.SCAN_MARKS.values(), *app.GLYPHS.values(), app.SAMPLE_GLYPH]))
    assert sorted(drawn - legend()) == []


def table_marks(doc: str) -> set[str]:
    """The glyphs of the marks table's first column, its rows' marks."""
    table = next(block for block in doc.split("# Marks and what a click on them does")[1].split("\n\n")
                 if block.startswith("| Mark |"))
    return {glyph for line in table.splitlines()[2:]
            for mark in re.findall(r"`([^`]+)`", line.split("|")[1]) for glyph in glyphs(mark)}


def test_a_click_in_claudes_band_counts_under_claudes_pane():
    # hill work/159: a status chip in the band logs palace's `used` in part Claude.
    event = {"event": "used", "app": "palace", "action": "set_status", "by": "click", "part": "Claude"}
    assert tally.uses(event) == [("used", "palace Claude set_status click", "Claude's pane", 1),
                                 ("control", "palace Claude set_status", "Claude's pane", 1)]


def test_the_marks_docs_table_has_every_mark_of_the_legend():
    # What a click on each mark does is checked by the audit (D4); that
    # needs a row for each, so a new mark can't ship without one.
    marks = table_marks((ROOT / "docs" / "usability-marks.md").read_text())
    assert sorted(legend() - marks) == [] and sorted(marks - legend()) == []


def test_a_mark_named_in_another_rows_cells_has_no_row_of_its_own():
    doc = (ROOT / "docs" / "usability-marks.md").read_text()
    lines = [line for line in doc.splitlines() if not line.startswith("| `=`")]
    lines = [line.replace("| 1 |", "| 1, as `=` |") if line.startswith("| `!`") else line for line in lines]
    assert "=" in "\n".join(lines).split("# Marks and what")[1]
    assert "=" not in table_marks("\n".join(lines))


def test_prompts_count_by_the_words_on_the_list_and_never_keep_other_text(tmp_path):
    claude = tmp_path / "projects"
    write_transcript(claude / "-a", "s1", [
        typed("go"),
        typed("Push."),
        typed("commit and  push", hour=11),
        typed("fix the Pause and resume note", hour=11),
        typed("push", isSidechain=True),
        typed("push", isMeta=True),
        typed("[Request interrupted by user]"),
        typed("The hill plugin sent a message:\ngo\n\nThis is how Claude Code tells you"),
        {"type": "user", "timestamp": "2026-10-20T10:00:00.000Z", "uuid": "t",
         "message": {"content": [{"type": "tool_result", "content": "push"}]}},
        {"type": "user", "timestamp": "2026-10-20T10:00:00.000Z", "uuid": "l",
         "message": {"content": [{"type": "text", "text": "wrap"}]}},
        typed("push", timestamp="2026-09-01T10:00:00.000Z"),  # before the 30 days
        {"type": "assistant", "timestamp": "2026-10-20T10:00:00.000Z", "message": {"content": "push"}},
    ])
    write_transcript(claude / "-a", "s2", [typed("go", uuid="go-20-10"),  # a fork's copy of s1's
                                           typed("go", day=21)])
    write_transcript(claude / "-a" / "s1" / "subagents", "x", [typed("push", day=21)])
    result = tally.tally(tmp_path / "events", UNTIL, 30, {}, transcripts=claude)
    assert result["counts"]["events"]["prompt"] == {"push": 2, "go": 2, "wrap": 1, "other": 1, "go by button": 1}
    assert result["counts"]["sessions"]["prompt"]["go"] == 2
    assert result["counts"]["hours"]["prompt"]["push"] == 2
    assert result["transcripts"] == 2
    assert "Pause" not in json.dumps(result)


def test_a_slash_command_counts_by_its_name_never_its_arguments_nor_a_mention(tmp_path):
    claude = tmp_path / "projects"
    write_transcript(claude / "-a", "s1", [
        typed("<command-message>wrap</command-message>\n<command-name>/wrap</command-name>"),  # a skill
        typed("<command-message>wrap</command-message>\n<command-name>/wrap</command-name>\n"
              "<command-args>and /exit, the Pause note</command-args>", hour=11),
        typed("Base directory for this skill: /x/skills/wrap\n\n/wrap", isMeta=True),
        typed("<command-name>/exit</command-name>\n            <command-message>exit</command-message>\n"
              "            <command-args></command-args>", hour=12),  # a built-in
        typed("<command-name>/Model</command-name>\n<command-message>model</command-message>\n"
              "<command-args></command-args>", hour=13),
        # mentions, not commands: typed text, so `other` or nothing
        typed("did <command-name>/exit</command-name> work?"),
        typed("<command-name>/exit</command-name> and a sentence after it", hour=14),
        typed("/wrap", hour=15),
        typed("/wrapper, then /exit"),
    ])
    prompt = tally.tally(tmp_path / "events", UNTIL, 30, {}, transcripts=claude)["counts"]["events"]["prompt"]
    assert prompt == {"wrap by command": 2, "/exit by command": 1, "/model by command": 1, "other": 3}
    assert "Pause" not in json.dumps(prompt)


def test_a_slash_command_a_mod_ran_counts_by_button(tmp_path):
    # A band button's $.command.run writes the typed line, with the plugin
    # as its origin (work item 095's probe, CC 2.1.312).
    claude = tmp_path / "projects"
    line = "<command-message>wrap</command-message>\n<command-name>/wrap</command-name>"
    write_transcript(claude / "-a", "s1", [
        typed(line, origin={"kind": "plugin", "name": "hill"}, turnOrigin="system"),
        typed(line, hour=11, origin={"kind": "composer"}),
        typed(line, hour=12),
        typed("/wrap", hour=13, origin={"kind": "plugin", "name": "hill"}),  # no command line: typed text
        typed(line, hour=14, origin="plugin"),  # not the shape: as typed
    ])
    prompt = tally.tally(tmp_path / "events", UNTIL, 30, {}, transcripts=claude)["counts"]["events"]["prompt"]
    assert prompt == {"wrap by button": 1, "wrap by command": 3, "other": 1}


def test_prompts_are_counted_only_when_asked(tmp_path):
    claude = tmp_path / "projects"
    write_transcript(claude / "-a", "s1", [typed("push")])
    assert tally.tally(tmp_path / "events", UNTIL, 30, {})["counts"] == {}


def test_actions_close_together_count_as_pairs_and_a_setting_stepped_through_as_cycled(tmp_path):
    logs = tmp_path / "events"
    t = lambda s: f"2026-10-20T10:00:{s:02d}+01:00"  # noqa: E731
    write_log(logs, "a", [
        {"time": t(0), "event": "start", "command": "palace"},
        {"time": t(1), "event": "used", "app": "palace", "action": "zoom", "by": "key", "part": "List"},
        {"time": t(2), "event": "panes", "app": "palace", "view": "p"},  # not an action: no break
        {"time": t(4), "event": "command", "app": "palace", "name": "restart"},
        {"time": t(30), "event": "used", "app": "palace", "action": "toggle_map", "by": "key", "part": "List"},  # 26 s after
        {"time": t(31), "event": "used", "app": "palace", "action": "cursor_down", "by": "key", "part": "Map", "times": 4},
        {"time": t(32), "event": "used", "app": "palace", "action": "select_cursor", "by": "click", "part": "Map"},
        {"time": t(33), "event": "used", "app": "palace", "action": "move(-7)", "by": "key", "part": "Calendar"},
        {"time": t(40), "event": "settings.changed", "app": "palace", "key": ["notes", "hide_done"], "value": "now"},
        {"time": t(42), "event": "settings.changed", "app": "palace", "key": ["notes", "hide_done"], "value": "day"},
        {"time": t(44), "event": "settings.changed", "app": "palace", "key": ["notes", "hide_done"], "value": "week"},
        {"time": t(46), "event": "command", "app": "palace", "name": "pause"},
    ])
    events = tally.tally(logs, UNTIL, 30, {})["counts"]["events"]
    assert events["pair"] == {"palace List zoom > palace :restart": 1,
                              "palace List toggle_map > palace notes.hide_done": 1,
                              "palace notes.hide_done > palace :pause": 1}
    assert events["cycled"] == {"palace notes.hide_done": 1}


def test_the_tally_holds_no_note_and_writes_nothing(tmp_path):
    logs = tmp_path / "events"
    write_log(logs, "a", [{"time": at(20), "event": "start", "command": "palace"},
                          {"time": at(20), "event": "ask", "app": "palace", "answered": True}])
    before = sorted((p.name, p.stat().st_mtime_ns) for p in logs.iterdir())
    text = json.dumps(tally.tally(logs, UNTIL, 30, {}))
    assert sorted((p.name, p.stat().st_mtime_ns) for p in logs.iterdir()) == before
    assert not re.search(r"/|\.md", text.replace("Notes", ""))


RENDER_LIST = """
import sys, time_machine
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import render
root = Path(sys.argv[2]).resolve()
render.isolate(root)
render.build_sample(root)
with time_machine.travel(render.NOW, tick=False):
    render.render_one(root, "list", render.LIST, [], "inside", "Notes", root, "textual-dark")
"""


def test_the_sample_has_a_parked_and_a_cut_off_session_on_the_list(tmp_path):
    import subprocess
    import pytest
    pytest.importorskip("time_machine")  # the audit group's (uv run --group audit)
    # In a process of its own: render.isolate rewrites the environment.
    subprocess.run([sys.executable, "-c", RENDER_LIST, str(ROOT / "audit"), str(tmp_path)], check=True,
                   timeout=120)
    lines = (tmp_path / "list.textual-dark.txt").read_text().splitlines()
    line = lambda name: next(line for line in lines if name in line)
    mark = lambda name: line(name).split("── ", 1)[1][0]  # the session mark's column, first after the guide
    assert (mark("002-compost-bays"), mark("002-tool-wall")) == ("!", "=")


def test_the_cli_tally_carries_this_machines_picks_and_merge_joins_them(tmp_path, capsys):
    # work/150: the Mac's tally-mac.json carries its picks to the server's nightly.
    write_log(tmp_path / "events", "a", [
        {"time": at(25), "event": "used", "app": "palace", "action": "scroll_down", "by": "wheel", "part": "List"},
        {"time": at(25), "event": "used", "app": "palace", "action": "select_cursor", "by": "click", "part": "List",
         "line": "item", "turn": "yours", "overview": "top", "zoomed": "no"}])
    assert tally.main(["--logs", str(tmp_path / "events"), "--until", "2026-10-26T12:00Z"]) == 0
    one = json.loads(capsys.readouterr().out)
    assert [(p["log"], p["find"]) for p in one["picks"]] == [("a.jsonl", True)]
    assert "picks" not in tally.tally(tmp_path / "events", UNTIL, 30, {})  # the nightly's own: counts only
    two = {**one, "hosts": ["server"], "picks": [{**one["picks"][0], "host": "server"}]}
    assert len(tally.merge([one, two])["picks"]) == 2
    assert tally.merge([tally.tally(tmp_path / "events", UNTIL, 30, {})])["picks"] == []


def test_a_setting_the_app_changed_itself_and_a_use_that_did_nothing_count_once_and_never_act(tmp_path):
    # hill-ops work/057: `:calendar` logs its `command` and then the setting it changed,
    # `by: app`, which the command already counts; a click that hit nothing and a use
    # that warned instead of acting are uses, counted, but not actions a pair is made of.
    logs = tmp_path / "events"
    t = lambda s: f"2026-10-20T10:00:{s:02d}+01:00"  # noqa: E731
    write_log(logs, "a", [
        {"time": t(0), "event": "start", "command": "palace"},
        {"time": t(1), "event": "command", "app": "palace", "name": "calendar"},
        {"time": t(1), "event": "settings.changed", "app": "palace", "group": "calendar",
         "key": ["notes", "calendar"], "value": False, "by": "app"},
        {"time": t(2), "event": "used", "app": "palace", "action": "nothing", "by": "click", "part": "List", "on": "blank"},
        {"time": t(3), "event": "used", "app": "palace", "action": "tick", "by": "key", "part": "List", "outcome": "noop"},
        {"time": t(4), "event": "command", "app": "palace", "name": "pause"},
    ])
    events = tally.tally(logs, UNTIL, 30, {})["counts"]["events"]
    assert "setting" not in events or events["setting"] == {}
    assert events["used"]["palace List nothing click"] == 1 and events["used"]["palace List tick key"] == 1
    assert events["pair"] == {"palace :calendar > palace :pause": 1}
    assert events["action"]["hide or show the calendar"] == 1  # the command, not the setting it changed as well
