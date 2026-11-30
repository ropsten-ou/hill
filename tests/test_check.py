"""audit/check.py: a shipped change checked by the version each session ran
(work/157), on event logs and git repos of the test's own."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import check  # noqa: E402
import tally  # noqa: E402

COUNT = ["control", "palace List restart_pending"]
FIX_AT = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


def git(repo, *args, at=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    if at:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = at.isoformat()
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def repo(path):
    """A repo of three commits: old, the fix (at FIX_AT), new. -> {name: sha}"""
    path.mkdir()
    git(path, "init", "-q")
    shas = {}
    for name, at in (("old", FIX_AT - timedelta(days=2)), ("fix", FIX_AT), ("new", FIX_AT + timedelta(days=1))):
        (path / "f").write_text(name)
        git(path, "add", "f")
        git(path, "commit", "-q", "-m", name, at=at)
        shas[name] = git(path, "rev-parse", "--short", "HEAD")
    return shas


@pytest.fixture
def repos(tmp_path):
    hill, ops = repo(tmp_path / "hill"), repo(tmp_path / "hill-ops")
    return {"hill": tmp_path / "hill", "hill-ops": tmp_path / "hill-ops"}, hill, ops


def at(day, hour=10, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=timezone.utc).isoformat()


def start(when, version=None):
    return {"time": when, "event": "start", "app": None, "command": "palace", **({"version": version} if version else {})}


def hello(when, version=None):
    return {"time": when, "event": "hello", "app": "palace", **({"version": version} if version else {})}


def chip(when):
    return {"time": when, "event": "used", "app": "palace", "action": "restart_pending", "by": "key", "part": "List", "times": 1}


def write(logs, name, events, extra=()):
    logs.mkdir(exist_ok=True)
    (logs / f"{name}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events) + "".join(extra))


def a_check(fix, **more):
    return {"id": "chip", "item": "hill-ops work/053", "fix": fix, "count": COUNT, "way": "down",
            "per": "hours", "n": 14, "ceiling": "2027-01-15", "finding": None, "verdict": None, **more}


def sides(rows):
    return {(r["day"], r["side"]): (r["count"], r["hours"]) for r in rows}


def test_a_session_is_placed_by_the_version_it_ran(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(24), ops["old"]), hello(at(24, 10, 1), hill["old"]), chip(at(24, 10, 5)), chip(at(24, 11))])
    write(logs, "b", [start(at(26), ops["new"]), hello(at(26, 10, 1), hill["new"]), chip(at(26, 10, 5))])
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-24", "before"): (2, 2), ("2026-11-26", "after"): (1, 1)}


def test_a_restart_inside_a_session_moves_its_side(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(26), ops["new"]), hello(at(26, 10, 1), hill["old"]), chip(at(26, 10, 5)),
                      hello(at(26, 14), hill["new"]), chip(at(26, 14, 5))])
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-26", "before"): (1, 1), ("2026-11-26", "after"): (1, 1)}


def test_a_dirty_or_described_version_is_read_as_its_commit(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(26)), hello(at(26, 10, 1), hill["new"] + "-dirty"), chip(at(26, 10, 5))])
    write(logs, "b", [start(at(27)), hello(at(27, 10, 1), f"v1.0-3-g{hill['old']}"), chip(at(27, 10, 5))])
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-26", "after"): (1, 1), ("2026-11-27", "before"): (1, 1)}


def test_no_version_is_before_only_when_it_started_before_the_fix(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(20)), hello(at(20, 10, 1)), chip(at(20, 10, 5))])
    write(logs, "b", [start(at(26)), hello(at(26, 10, 1)), chip(at(26, 10, 5))])  # can't tell: left out
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-20", "before"): (1, 1), ("2026-11-26", None): (1, 1)}


def test_a_commit_the_repo_doesnt_know_is_left_out(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(26)), hello(at(26, 10, 1), "abcdef1"), chip(at(26, 10, 5))])
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-26", None): (1, 1)}


def test_a_fix_in_two_repos_is_after_only_when_both_hold_it(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(26), ops["old"]), hello(at(26, 10, 1), hill["new"]), chip(at(26, 10, 5))])
    write(logs, "b", [start(at(27), ops["new"]), hello(at(27, 10, 1), hill["new"]), chip(at(27, 10, 5))])
    write(logs, "c", [start(at(23), ops["old"]), hello(at(23, 10, 1), hill["old"]), chip(at(23, 10, 5))])
    fix = {"hill": hill["fix"], "hill-ops": ops["fix"]}
    rows = check.rows(logs, "mac", a_check(fix), check.Holds(paths))
    assert sides(rows) == {("2026-11-26", None): (1, 1), ("2026-11-27", "after"): (1, 1),
                           ("2026-11-23", "before"): (1, 1)}


def test_a_mention_counts_nothing_and_moves_no_side(tmp_path, repos):
    """The count is read from an event's own fields through tally.uses(), and a
    version only from a start's or a palace hello's: the name or a commit in a
    tip, a command, another app's hello or a line that isn't JSON is none."""
    paths, hill, ops = repos
    logs = tmp_path / "events"
    events = [start(at(24), ops["old"]), hello(at(24, 10, 1), hill["old"]),
              {"time": at(24, 10, 2), "event": "claude.tip", "app": "palace", "text": "click restart_pending"},
              {"time": at(24, 10, 3), "event": "command", "app": "palace", "name": "restart_pending"},
              {"time": at(24, 10, 4), "event": "used", "app": "palace", "action": "restart_now", "by": "key",
               "part": "List", "note": "restart_pending", "version": hill["new"]},
              {"time": at(24, 10, 6), "event": "hello", "app": "micro", "version": hill["new"]},
              chip(at(24, 10, 7))]
    write(logs, "a", events, extra=[f'not json restart_pending {hill["new"]}\n'])
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-24", "before"): (1, 1)}


def test_a_session_that_isnt_palace_counts_nothing(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [{"time": at(24), "event": "start", "command": "micro"}, chip(at(24, 10, 5))])
    assert check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths)) == []


def unit(day, side, count, hours, host="mac"):
    return {"host": host, "day": f"2026-11-{day:02d}" if isinstance(day, int) else day, "side": side,
            "count": count, "hours": hours}


def days(side, counts, first=1, hours=4):
    return [unit((datetime(2026, 11, 1) + timedelta(days=first - 1 + i)).strftime("%Y-%m-%d"), side, c, hours)
            for i, c in enumerate(counts)]


def test_a_drop_past_the_spread_is_a_move_as_expected():
    before = days("before", [8, 10, 9, 11, 10, 9, 8, 10, 12, 9, 10, 11, 9, 10])
    after = days("after", [1, 0, 2, 1, 0, 1, 1, 0, 2, 1, 0, 1, 1, 0], first=20)
    judged = check.judge(a_check({"hill": "x"}), before + after, datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert judged["verdict"] == "moved as expected"
    assert judged["before"]["days"] == judged["after"]["days"] == 14
    assert judged["price"]["rate"] > 0


def test_a_rise_against_the_way_is_said_so():
    before = days("before", [1, 0, 2, 1, 0, 1, 1, 0, 2, 1, 0, 1, 1, 0])
    after = days("after", [8, 10, 9, 11, 10, 9, 8, 10, 12, 9, 10, 11, 9, 10], first=20)
    judged = check.judge(a_check({"hill": "x"}), before + after, datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert judged["verdict"] == "moved the other way"


def test_a_change_within_the_spread_is_none_it_could_show():
    before = days("before", [0, 9, 1, 12, 0, 3, 10, 0, 2, 11, 0, 8, 1, 9])
    after = days("after", [8, 0, 10, 1, 0, 11, 2, 0, 9, 0, 3, 7, 0, 6], first=20)
    judged = check.judge(a_check({"hill": "x"}), before + after, datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert judged["verdict"] == "no change it could show"
    assert "smallest" in judged["said"]


def test_the_nearest_n_days_a_side_are_taken_and_a_short_after_waits():
    before = days("before", [5] * 20)
    after = days("after", [1] * 5, first=25)
    judged = check.judge(a_check({"hill": "x"}), before + after, datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert judged["before"]["days"] == 14 and judged["before"]["first"] == "2026-11-07"
    assert judged["verdict"] is None and "5 of 14" in judged["said"]
    assert judged["price"] is not None  # priced from the before alone


def test_at_the_ceiling_it_judges_what_there_is_and_says_so():
    before = days("before", [8, 10, 9, 11, 10, 9, 8, 10, 12, 9, 10, 11, 9, 10])
    after = days("after", [1, 0, 2, 1, 0], first=20)
    judged = check.judge(a_check({"hill": "x"}, ceiling="2026-12-01"), before + after,
                         datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert judged["verdict"] == "moved as expected" and "ceiling" in judged["said"]


def test_two_hosts_on_a_day_are_two_units():
    rows = [unit(1, "before", 2, 2, "mac"), unit(1, "before", 3, 1, "box")]
    judged = check.judge(a_check({"hill": "x"}), rows, datetime(2026, 11, 2, tzinfo=timezone.utc))
    assert judged["before"]["days"] == 2 and judged["before"]["count"] == 5


def test_kept_rows_outlive_the_logs_and_a_fuller_reading_replaces_one(tmp_path):
    state = tmp_path / "state"
    check.keep(state, "chip", [unit(1, "before", 2, 2), unit(2, "before", 1, 1)])
    kept = check.keep(state, "chip", [unit(2, "before", 3, 2), unit(3, "after", 0, 1)])  # day 1 aged out
    assert sides(kept) == {("2026-11-01", "before"): (2, 2), ("2026-11-02", "before"): (3, 2),
                           ("2026-11-03", "after"): (0, 1)}
    kept = check.keep(state, "chip", [unit(2, "before", 1, 1)])  # a day half aged out: kept as it was
    assert sides(kept)[("2026-11-02", "before")] == (3, 2)


def test_tally_carries_this_machines_rows_and_merge_joins_them(tmp_path, repos, monkeypatch):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(24), ops["old"]), hello(at(24, 10, 1), hill["old"]), chip(at(24, 10, 5))])
    audits = tmp_path / "audits"
    audits.mkdir()
    (audits / "findings.jsonl").write_text("")
    (audits / "checks.jsonl").write_text(json.dumps(a_check({"hill": hill["fix"]})) + "\n")
    monkeypatch.setattr(check, "REPOS", paths)
    out = tmp_path / "out.json"
    import contextlib
    with out.open("w") as f, contextlib.redirect_stdout(f):
        tally.main(["--logs", str(logs), "--transcripts", str(tmp_path / "none"), "--until", at(30),
                    "--findings", str(audits / "findings.jsonl")])
    one = json.loads(out.read_text())
    assert [(r["check"], r["day"], r["side"], r["count"]) for r in one["checks"]] == [("chip", "2026-11-24", "before", 1)]
    merged = tally.merge([one, {**one, "host": "box", "hosts": ["box"]}])
    assert len(merged["checks"]) == 2


def test_a_checked_line_is_judged_no_more(tmp_path, repos):
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(24), ops["old"]), hello(at(24, 10, 1), hill["old"]), chip(at(24, 10, 5))])
    lines = [a_check({"hill": hill["fix"]}, verdict="moved as expected")]
    assert check.night(lines, tmp_path / "state", logs, "mac", [], datetime(2026, 11, 30, tzinfo=timezone.utc),
                       holds=check.Holds(paths)) == []


def test_an_hour_counts_only_with_a_use_of_yours_never_the_idle_restarts(tmp_path, repos):
    """The idle restart acts while you're away: its `used` by idle, its hello and
    the panes it draws would add hours to the after side alone, and lower its rate
    with no fewer clicks."""
    paths, hill, ops = repos
    logs = tmp_path / "events"
    write(logs, "a", [start(at(26), ops["new"]), hello(at(26, 10, 1), hill["new"]), chip(at(26, 10, 5)),
                      {"time": at(26, 13), "event": "used", "app": "palace", "action": "restart", "by": "idle", "part": "List"},
                      hello(at(26, 13, 1), hill["new"]),
                      {"time": at(26, 14), "event": "panes", "app": "palace", "view": True}])
    write(logs, "b", [start(at(27), ops["new"]), hello(at(27, 10, 1), hill["new"]),
                      {"time": at(27, 11), "event": "panes", "app": "palace", "view": True}])  # no use: no day
    rows = check.rows(logs, "mac", a_check({"hill": hill["fix"]}), check.Holds(paths))
    assert sides(rows) == {("2026-11-26", "after"): (1, 1)}
