"""palace's record of its own stalls (work/181): hill.stalls, and the script
that reads its file, audit/stalls.py."""

import asyncio
import importlib.util
import json
import threading
import time
from pathlib import Path

from hill import stalls

AUDIT = Path(__file__).resolve().parents[1] / "audit" / "stalls.py"


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _blocker(seconds):
    time.sleep(seconds)  # the loop's own thread, asleep: nothing else of the loop runs


def watched(tmp_path, body, **options):
    """Run `body`, a coroutine function, on a loop a Recorder watches."""
    path = tmp_path / "state" / stalls.FILE
    recorder = stalls.Recorder(path, "abc1234", **options)

    async def go():
        recorder.start(asyncio.get_running_loop())
        await asyncio.sleep(0.05)
        await body()
        await asyncio.sleep(0.05)
        recorder.stop()

    asyncio.run(go())
    return recorder, lines(path)


def test_a_blocked_loop_leaves_a_stall_line_that_says_how_long_and_in_what(tmp_path):
    async def body():
        _blocker(0.5)

    recorder, found = watched(tmp_path, body, stall=0.05, ping=0.01, sample=0.1)
    # The longest: a loaded machine may add a short stall of its own at this threshold.
    stall = max((line for line in found if line["event"] == "stall"), key=lambda line: line["ms"])
    assert stall["ms"] >= 350
    assert stall["version"] == "abc1234" and stall["time"]
    first = stall["samples"][0]
    assert first["screen"][0].startswith("test_stalls:_blocker:")  # innermost first
    assert any(frame.startswith("test_stalls:body:") for frame in first["screen"])
    assert len(stall["samples"]) >= 3 and stall["samples"][-1]["at_ms"] > first["at_ms"]  # sampled through it
    assert stall["late_ms"] < stall["ms"]  # the watch itself woke: the loop was blocked, not the process
    assert [line["event"] for line in found][0] == "start" and found[-1] == {**found[-1], "event": "stop", "dropped": 0}
    assert not recorder.watching


def test_a_stall_still_going_at_stop_is_never_written_after_the_stop_line(tmp_path, monkeypatch):
    # work/187: a watch kept past stop()'s join (a loaded runner) used to write the stall it was
    # in once the loop, closing, answered its ping: after `stop`. A sample slowed past the join
    # stands for that runner.
    path = tmp_path / "state" / stalls.FILE
    recorder = stalls.Recorder(path, "abc1234", stall=0.05, ping=0.01, sample=0.1)
    sample = stalls.Recorder._sample
    monkeypatch.setattr(stalls.Recorder, "_sample", lambda self, since: (time.sleep(0.6), sample(self, since))[1])
    watch = []

    async def go():
        recorder.start(asyncio.get_running_loop())
        watch.append(recorder._thread)
        await asyncio.sleep(0.05)
        _blocker(0.2)  # a stall the watch is sampling when stop() comes, in the same turn of the loop
        recorder.stop()

    asyncio.run(go())
    watch[0].join(timeout=5)
    assert not watch[0].is_alive()
    events = [line["event"] for line in lines(path)]
    assert events[0] == "start" and events[-1] == "stop", events


def test_a_loop_that_answers_leaves_no_stall_line(tmp_path):
    # The threshold is far above anything a loaded machine adds, so this can't flake red.
    async def body():
        for _ in range(20):
            _blocker(0.005)  # short of a stall, many times
            await asyncio.sleep(0.01)

    _recorder, found = watched(tmp_path, body, stall=5.0, ping=0.01)
    assert [line["event"] for line in found] == ["start", "stop"]


def test_another_threads_frames_are_in_the_sample_under_its_name(tmp_path):
    release = threading.Event()
    worker = threading.Thread(target=release.wait, name="git-poll", daemon=True)
    worker.start()

    async def body():
        _blocker(0.3)

    try:
        _recorder, found = watched(tmp_path, body, stall=0.05, ping=0.01, sample=0.1)
    finally:
        release.set()
    stall = max((line for line in found if line["event"] == "stall"), key=lambda line: line["ms"])
    others = stall["samples"][0]["others"]
    assert "git-poll" in others and others["git-poll"][0].startswith("threading:wait:")
    assert "stalls" not in others  # not the watch's own thread


def test_a_line_that_cant_be_written_is_counted_never_raised(tmp_path):
    (tmp_path / "state").write_text("a file where the folder should be")
    recorder = stalls.Recorder(tmp_path / "state" / stalls.FILE)
    recorder.write("reload", ms=3)
    recorder.write("reload", ms=object())  # not JSON
    assert recorder.dropped == 2


def test_the_file_is_set_aside_past_its_size_and_started_again(tmp_path):
    path = tmp_path / stalls.FILE
    recorder = stalls.Recorder(path, max_bytes=200)
    for n in range(8):
        recorder.write("reload", ms=n)
    old = lines(path.with_name(stalls.OLD))
    assert old and lines(path) and path.stat().st_size <= 400
    assert [line["ms"] for line in old + lines(path)][-1] == 7  # the newest lines are kept


def test_stop_ends_the_watch_and_a_second_start_watches_again(tmp_path):
    recorder = stalls.Recorder(tmp_path / stalls.FILE, stall=5.0, ping=0.01)

    async def go():
        loop = asyncio.get_running_loop()
        recorder.start(loop)
        recorder.start(loop)  # once
        assert recorder.watching
        recorder.stop()
        assert not recorder.watching
        recorder.start(loop)
        assert recorder.watching
        recorder.stop()

    asyncio.run(go())
    assert [line["event"] for line in lines(tmp_path / stalls.FILE)] == ["start", "stop", "start", "stop"]
    assert not any(thread.name == "stalls" for thread in threading.enumerate())


def test_a_loop_that_closes_under_the_watch_ends_it(tmp_path):
    recorder = stalls.Recorder(tmp_path / stalls.FILE, stall=5.0, ping=0.01)

    async def go():
        recorder.start(asyncio.get_running_loop())

    asyncio.run(go())  # no stop(): a way out that skipped it
    deadline = time.monotonic() + 2
    while recorder.watching and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not recorder.watching


def test_diff_counts_the_notes_changed_added_and_removed_between_two_stamps():
    old = ((("a.md", 3, 10), ("b.md", 5, 10), ("c.md", 1, 10)), ("work",))
    new = ((("a.md", 3, 10), ("b.md", 6, 11), ("d.md", 1, 12), ("e.md", 1, 12)), ("work",))
    assert stalls.diff(old, new) == {"changed": 1, "added": 2, "removed": 1}
    assert stalls.diff(old, old) == {"changed": 0, "added": 0, "removed": 0}
    assert stalls.diff(None, new) == {"changed": 0, "added": 4, "removed": 0}  # the first read
    assert stalls.diff(new, None) == {"changed": 0, "added": 0, "removed": 4}  # the folder went
    assert stalls.diff("not a stamp", ()) == {"changed": 0, "added": 0, "removed": 0}


def test_stack_gives_code_names_innermost_first_and_no_folder():
    def inner():
        import sys
        return stalls.stack(sys._getframe(), frames=2)

    found = inner()
    assert len(found) == 2
    assert found[0].startswith("test_stalls:inner:") and found[1].startswith("test_stalls:test_stack_gives")
    assert "/" not in "".join(found)
    assert stalls.stack(None) == []


# audit/stalls.py, the reader

def reader():
    spec = importlib.util.spec_from_file_location("audit_stalls", AUDIT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reload_line(version, ms, why="_changed_outside", notes_ms=None, changed=1, **more):
    return {"time": "2026-12-02T12:00:00+01:00", "event": "reload", "version": version, "why": why, "quiet": True,
            "ms": ms, "phases": {"stamp": 20, "notes": ms - 40 if notes_ms is None else notes_ms, "graph": 5,
                                 "tree": 10, "map": 0, "rest": 5},
            "notes": 3500, "changed": changed, "added": 0, "removed": 0, **more}


def stall_line(version, ms, screen, late_ms=0, others=None):
    return {"time": "2026-12-02T12:00:01+01:00", "event": "stall", "version": version, "ms": ms, "late_ms": late_ms,
            "samples": [{"at_ms": 300, "screen": screen, "others": others or {}}]}


def write_lines(path, rows):
    path.write_text("".join(row if isinstance(row, str) else json.dumps(row) + "\n" for row in rows))


def test_the_reader_says_by_version_how_long_reloads_took_and_what_the_stalls_were_in(tmp_path, capsys):
    path = tmp_path / stalls.FILE
    in_reload = ["mdvault:_load:201", "mdvault:notes:370", "app:reload:2160", "app:_changed_outside:1943",
                 "base_events:_run_once:2050"]
    idle = ["selectors:select:452", "base_events:_run_once:2012", "base_events:run_forever:683"]
    write_lines(path, [
        {"time": "2026-12-02T11:00:00+01:00", "event": "start", "version": "aaa1111", "pid": 1, "stall_ms": 300},
        *[reload_line("aaa1111", ms) for ms in (3800, 3900, 4100, 3700)],
        reload_line("aaa1111", 4000, why="check_claude"),
        stall_line("aaa1111", 3900, in_reload),
        stall_line("aaa1111", 4100, in_reload),
        stall_line("aaa1111", 900, idle, others={"git-poll": ["scanner:check_token:116", "app:_poll_git:1960"]}),
        stall_line("aaa1111", 5000, idle, late_ms=4800),
        "not json at all\n",
        '{"event": "stall", "version": "aaa1111"}\n',  # a stall with no ms, no samples
        '["a", "list"]\n',
        *[reload_line("bbb2222", ms) for ms in (30, 25, 40)],
    ])
    module = reader()
    assert module.main(["--file", str(path)]) == 0
    said = capsys.readouterr().out
    before, after = said.split("version bbb2222")
    assert "version aaa1111" in before
    assert "reloads 5" in before and "over 300 ms: 5" in before
    assert "_changed_outside" in before and "check_claude" in before
    assert "stalls 4" in before
    assert "app:reload" in before and "2 " in before  # two stalls in reload, by palace's innermost frame
    assert "idle, git-poll in app:_poll_git" in before  # the screen's thread idle: the other thread named
    assert "palace not running" in before  # late_ms near ms
    assert "reloads 3" in after and "over 300 ms: 0" in after and "stalls 0" in after
    assert "skipped 3 lines" in said  # not JSON, not an object, a stall with no ms: counted, never guessed


def test_the_reader_says_how_many_reloads_ran_under_your_hands_and_which_inputs_waited(tmp_path, capsys):
    path = tmp_path / stalls.FILE
    under = [dict(reload_line("ccc3333", ms, why=why), idle=idle) for ms, why, idle in (
        (200, "_changed_outside", 150), (320, "_git_changed", 1900), (180, "_changed_outside", 60000),
        (190, "check_claude", None), (40, "action_toggle", 0))]
    late = [json.dumps({"time": at, "event": "late", "version": "ccc3333", "ms": ms, "kind": kind}) + "\n"
            for at, ms, kind in (("2026-12-02T12:00:00+01:00", 350, "wheel"), ("2026-12-02T11:30:00+01:00", 120, "key"),
                                 ("2026-12-02T11:30:02+01:00", 140, "click"))]
    write_lines(path, [*under, *late, reload_line("ccc3333", 150), '{"event": "late", "version": "ccc3333"}\n'])
    module = reader()
    assert module.main(["--file", str(path)]) == 0
    said = capsys.readouterr().out
    # Of the reloads that say (5; the sixth is from before the field), those from outside: 4; 2 of them within 2 s.
    assert "within 2 s of your last key, click or notch: 2 of 4 reloads from outside that say (median 260 ms; _changed_outside 1, _git_changed 1)" in said
    assert "inputs that waited 100 ms or more: 3: median 140 ms" in said and "longest 350" in said
    assert "key 1, click 1, wheel 1" in said
    assert "within 1 s of a reload: 1" in said  # reload_line's time is 12:00:00
    assert "skipped 1 lines" in said  # a late line with no ms


def test_the_reader_counts_reloads_for_a_check_and_reads_the_old_file_too(tmp_path, capsys):
    path = tmp_path / stalls.FILE
    write_lines(path.with_name(stalls.OLD), [reload_line("aaa1111", 3800), reload_line("bbb2222", 30)])
    write_lines(path, [reload_line("bbb2222", 20), reload_line("bbb2222", 500), stall_line("bbb2222", 400, [])])
    module = reader()
    assert module.main(["--file", str(path), "--count", "reload"]) == 0
    assert capsys.readouterr().out.strip() == "4"
    assert module.main(["--file", str(path), "--count", "reload", "--version", "bbb2222"]) == 0
    assert capsys.readouterr().out.strip() == "3"
    assert module.main(["--file", str(path), "--count", "stall", "--version", "bbb2222"]) == 0
    assert capsys.readouterr().out.strip() == "1"


def test_the_reader_with_no_file_says_so_and_counts_none(tmp_path, capsys):
    module = reader()
    assert module.main(["--file", str(tmp_path / "none.jsonl")]) == 0
    assert "no lines" in capsys.readouterr().out
    assert module.main(["--file", str(tmp_path / "none.jsonl"), "--count", "reload"]) == 0
    assert capsys.readouterr().out.strip() == "0"
