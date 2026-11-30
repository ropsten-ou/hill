"""The usability audit's nightly run (audit/nightly.py), on two git
repositories of the test's own and a stand-in for the renderer: what
counts as a change, what it writes, and when it stops."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import nightly  # noqa: E402

RENDER = """\
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
out.mkdir(parents=True)
(out / "list.txt").write_text(Path("src/screen.txt").read_text())
(out / "screens.json").write_text(json.dumps({"screens": ["list"]}))
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def commit(repo: Path, path: str, text: str) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    git(repo, "add", path)
    git(repo, "commit", "-qm", f"change {path}")


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    for name, value in (("NAME", "Test"), ("EMAIL", "test@example.org")):
        monkeypatch.setenv(f"GIT_AUTHOR_{name}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{name}", value)
    hill, hill_ops = tmp_path / "hill", tmp_path / "hill-ops"
    for repo in (hill, hill_ops):
        repo.mkdir()
        git(repo, "init", "-q")
    commit(hill, "src/screen.txt", "a list\n")
    commit(hill, "README.md", "palace\n")
    commit(hill, "audit/render.py", "# the renderer\n")
    commit(hill_ops, "src/strip.py", "strip\n")
    (tmp_path / "render.py").write_text(RENDER)
    (tmp_path / "events").mkdir()
    return tmp_path


def audit(world: Path, day: str, busy: bool = False) -> int:
    return nightly.main([
        "--date", day, "--hill", str(world / "hill"), "--hill-ops", str(world / "hill-ops"),
        "--logs", str(world / "events"), "--log", str(world / "state" / "log.jsonl"),
        "--render", sys.executable, str(world / "render.py"),
        "--load-guard", "false" if busy else "true", "--tries", "2", "--pause", "0"])


def log(world: Path) -> list[dict]:
    path = world / "state" / "log.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_the_first_night_renders_a_baseline_without_a_diff(world):
    assert audit(world, "2026-10-26") == 0
    folder = world / "hill" / "audits" / "2026-10-26"
    assert (folder / "screens" / "list.txt").read_text() == "a list\n"
    assert not (folder / "screens.diff").exists()
    [line] = log(world)
    assert line["first"] and not line["diff"] and line["date"] == "2026-10-26"
    assert json.loads((folder / "audit.json").read_text()) == line


def test_a_night_without_changes_renders_nothing(world):
    audit(world, "2026-10-26")
    assert audit(world, "2026-10-27") == 0
    assert not (world / "hill" / "audits" / "2026-10-27").exists()
    assert len(log(world)) == 1


def test_work_items_and_reports_are_not_changes_to_palace(world):
    audit(world, "2026-10-26")
    commit(world / "hill", "work/082-usability-audit.md", "written back\n")
    commit(world / "hill", "audits/2026-10-26/report.md", "a report\n")
    commit(world / "hill-ops", "work/001-x.md", "an item\n")
    assert audit(world, "2026-10-27") == 0
    assert len(log(world)) == 1


def test_a_file_named_like_those_folders_elsewhere_is_a_change(world):
    audit(world, "2026-10-26")
    commit(world / "hill", "src/work/audits.py", "code\n")
    assert audit(world, "2026-10-27") == 0
    assert log(world)[-1]["commits"] == {"hill": 1, "hill_ops": 0}


def test_a_change_is_rendered_and_diffed_with_the_last_audit(world):
    audit(world, "2026-10-26")
    commit(world / "hill", "src/screen.txt", "a list, wider\n")
    commit(world / "hill", "README.md", "palace, wider\n")
    commit(world / "hill-ops", "src/strip.py", "strip 2\n")
    assert audit(world, "2026-10-27") == 0
    folder = world / "hill" / "audits" / "2026-10-27"
    diff = (folder / "screens.diff").read_text()
    assert "-a list\n" in diff and "+a list, wider\n" in diff
    changes = (folder / "changes.md").read_text()
    # Generated, so outside the 20 KB budget for documents (doc-size.py; work/107).
    assert changes.startswith("---\ngenerated: true\n---\n")
    assert "change src/screen.txt" in changes and "change src/strip.py" in changes
    assert "+palace, wider" in changes
    line = log(world)[-1]
    assert line["diff"] and line["differ"] == ["list.txt"] and line["since"] == "2026-10-26"
    assert line["commits"] == {"hill": 2, "hill_ops": 1}
    assert [line["line"] for line in log(world)] == [1, 2]


def test_the_last_audit_survives_its_committed_files_taken_out(world):
    # The runner sets a run's commits aside with `git reset --keep`, which
    # takes a committed audit.json out of the tree; the log and the
    # gitignored screens stay.
    audit(world, "2026-10-26")
    (world / "hill" / "audits" / "2026-10-26" / "audit.json").unlink()
    assert audit(world, "2026-10-27") == 0
    assert not (world / "hill" / "audits" / "2026-10-27").exists()
    commit(world / "hill", "src/screen.txt", "changed\n")
    assert audit(world, "2026-10-28") == 0
    line = log(world)[-1]
    assert line["since"] == "2026-10-26" and line["differ"] == ["list.txt"]


def test_a_changed_renderer_makes_a_new_baseline(world):
    audit(world, "2026-10-26")
    commit(world / "hill", "audit/render.py", "# a new sample\n")
    assert audit(world, "2026-10-27") == 0
    assert not (world / "hill" / "audits" / "2026-10-27" / "screens.diff").exists()
    line = log(world)[-1]
    assert line["renderer_changed"] and not line["diff"]


def test_a_busy_machine_gets_no_audit_and_no_log_line(world):
    assert audit(world, "2026-10-26", busy=True) == 1
    assert not (world / "hill" / "audits").exists() and log(world) == []


def test_a_day_is_audited_once(world):
    audit(world, "2026-10-26")
    commit(world / "hill", "src/screen.txt", "changed\n")
    assert audit(world, "2026-10-26") == 0
    assert len(log(world)) == 1


OPEN = {"id": "o", "impact": 2, "unit": "hours", "counts": {"Preview": {"events": 1, "sessions": 1, "hours": 1}},
        "usage": 1, "grade": 2, "last": "2026-10-25", "closed": None, "done": None}
SHUT = {"id": "s", "impact": 1, "unit": "hours", "counts": {"Preview": {"events": 2, "sessions": 1, "hours": 0.5}},
        "usage": 0.5, "grade": 0.5, "last": "2026-10-20", "closed": "2026-10-21", "done": None}


def ledger(world: Path, *rows: dict) -> None:
    (world / "hill" / "audits").mkdir(parents=True, exist_ok=True)
    (world / "hill" / "audits" / "findings.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_the_night_regrades_the_ledger_from_its_tally(world, monkeypatch):
    # The judging run reads regraded.jsonl and needs no jq (work/086).
    real = nightly.tally.tally

    def counted(*args, **kwargs):
        night = real(*args, **kwargs)
        night["counts"] = {unit: {"screen": {"Preview": n}} for unit, n in (("events", 90), ("sessions", 3), ("hours", 4))}
        return night
    monkeypatch.setattr(nightly.tally, "tally", counted)
    ledger(world, OPEN, SHUT)
    assert audit(world, "2026-10-26") == 0
    folder = world / "hill" / "audits" / "2026-10-26"
    rows = [json.loads(line) for line in (folder / "regraded.jsonl").read_text().splitlines()]
    assert rows[0]["counts"] == {"Preview": {"events": 90, "sessions": 3, "hours": 4}}
    assert (rows[0]["grade"], rows[0]["last"]) == (8, "2026-10-26")
    assert rows[1] == SHUT
    assert log(world)[-1]["regrade"] == {"rows": 2, "errors": []}
    assert json.loads((folder / "audit.json").read_text())["regrade"] == {"rows": 2, "errors": []}


def test_a_row_the_tally_cant_regrade_stays_and_the_night_says_why(world):
    ledger(world, OPEN, SHUT)
    assert audit(world, "2026-10-26") == 0
    folder = world / "hill" / "audits" / "2026-10-26"
    assert [json.loads(line) for line in (folder / "regraded.jsonl").read_text().splitlines()] == [OPEN, SHUT]
    assert log(world)[-1]["regrade"] == {"rows": 2, "errors": ["o: no count Preview events"]}


def test_a_night_without_a_ledger_regrades_nothing(world):
    assert audit(world, "2026-10-26") == 0
    assert not (world / "hill" / "audits" / "2026-10-26" / "regraded.jsonl").exists()
    assert log(world)[-1]["regrade"] is None


def test_the_macs_tally_counts_only_when_fresh(tmp_path):
    from datetime import datetime, timezone
    now = datetime(2026, 10, 27, 2, tzinfo=timezone.utc)
    path = tmp_path / "tally-mac.json"
    assert nightly.mac_tally(path, now)[0] is None
    fmt = nightly.tally.FORMAT
    path.write_text(json.dumps({"until": "2026-10-26T18:00Z", "hosts": ["mbp"], "format": fmt}))
    assert nightly.mac_tally(path, now)[0]["hosts"] == ["mbp"]
    path.write_text(json.dumps({"until": "2026-10-20T18:00Z", "hosts": ["mbp"], "format": fmt}))
    one, said = nightly.mac_tally(path, now)
    assert one is None and said.startswith("stale")
    # A tally from a Mac a commit behind or ahead: left out, not merged into a crash.
    path.write_text(json.dumps({"until": "2026-10-26T18:00Z", "hosts": ["mbp"], "counts": {"screen": {"Notes": 1}}}))
    one, said = nightly.mac_tally(path, now)
    assert one is None and said.startswith("format")


def test_every_night_adds_its_picks_to_the_ledger_once_changed_or_not(world):
    # work/150: 113 waits on a count of finds, so it grows on a quiet night
    # too, and a night read twice adds nothing twice.
    rows = [{"time": "2026-10-26T01:00:00.000001+01:00", "event": "used", "app": "palace", "action": "toggle_node",
             "by": "click", "part": "List"},
            {"time": "2026-10-26T01:00:05.000002+01:00", "event": "used", "app": "palace", "action": "select_cursor",
             "by": "click", "part": "List", "line": "item", "turn": "yours", "overview": "top", "zoomed": "no"}]
    (world / "events" / "s.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)  # the nightly reads the logs and the Mac's tally against the clock
    rows[0]["time"] = (now - timedelta(hours=2)).isoformat()
    rows[1]["time"] = (now - timedelta(hours=2) + timedelta(seconds=5)).isoformat()
    (world / "events" / "s.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    mac = {"until": now.strftime("%Y-%m-%dT%H:%MZ"), "hosts": ["mbp"], "format": nightly.tally.FORMAT,
           "picks": [{"host": "mbp", "log": "m.jsonl", "seq": 1, "time": "2026-10-26T09:00:00.1+01:00", "line": "note",
                      "turn": None, "overview": None, "zoomed": "no", "times": 1, "find": False}]}
    (world / "state").mkdir()
    (world / "state" / "tally-mac.json").write_text(json.dumps(mac))
    ledger = world / "state" / "picks.jsonl"
    audit(world, "2026-10-26")
    assert [(r["host"], r["find"]) for r in map(json.loads, ledger.read_text().splitlines())] == [
        (nightly.tally.socket.gethostname().split(".")[0], True), ("mbp", False)]
    assert log(world)[-1]["picks"] == {"added": 2, "picks": 2, "finds": 1}
    assert "picks" not in json.loads((world / "hill" / "audits" / "2026-10-26" / "tally.json").read_text())
    assert audit(world, "2026-10-27") == 0  # nothing changed: no audit, the ledger still read
    assert len(ledger.read_text().splitlines()) == 2



def test_every_night_keeps_each_checks_rows_both_machines_and_judges_them(world):
    # work/157: a check's before outlives the 30 days of logs, so its rows
    # are kept on a quiet night too, the Mac's from its tally beside them.
    from datetime import datetime, timedelta, timezone
    hill = world / "hill"
    old = subprocess.run(["git", "-C", str(hill), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    commit(hill, "src/fix.py", "the fix\n")
    fix = subprocess.run(["git", "-C", str(hill), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    line = {"id": "chip", "item": "hill-ops work/053", "fix": {"hill": fix}, "count": ["control", "palace List restart_pending"],
            "way": "down", "per": "hours", "n": 14, "ceiling": "2027-01-15", "finding": None, "verdict": None}
    commit(hill, "audits/checks.jsonl", json.dumps(line) + "\n")
    now = datetime.now(timezone.utc)
    when = lambda h, m=0: (now - timedelta(hours=h) + timedelta(minutes=m)).isoformat()  # noqa: E731
    chip = {"event": "used", "app": "palace", "action": "restart_pending", "by": "key", "part": "List", "times": 1}
    rows = [{"time": when(5), "event": "start", "command": "palace"},
            {"time": when(5, 1), "event": "hello", "app": "palace", "version": old},
            {"time": when(5, 2), **chip},
            {"time": when(3), "event": "hello", "app": "palace", "version": fix},
            {"time": when(3, 2), "event": "used", "app": "palace", "action": "cursor_down", "by": "key", "part": "List"}]
    (world / "events" / "s.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    mac = {"until": now.strftime("%Y-%m-%dT%H:%MZ"), "hosts": ["mbp"], "format": nightly.tally.FORMAT, "picks": [],
           "checks": [{"check": "chip", "host": "mbp", "day": "2026-11-20", "side": "before", "count": 3, "hours": 2}]}
    (world / "state").mkdir()
    (world / "state" / "tally-mac.json").write_text(json.dumps(mac))
    day = now.date().isoformat()
    audit(world, day)
    kept = json.loads((world / "state" / "checks" / "chip.json").read_text())
    here = nightly.tally.socket.gethostname().split(".")[0]
    assert sorted((r["host"], r["side"], r["count"]) for r in kept) == sorted(
        [("mbp", "before", 3), (here, "before", 1), (here, "after", 0)])
    judged = json.loads((hill / "audits" / day / "checks.json").read_text())
    assert [j["id"] for j in judged] == ["chip"] and "waiting" in judged[0]["said"]
    assert log(world)[-1]["checks"] == [{"id": "chip", "before": 2, "after": 1, "verdict": None}]
    assert "checks" not in json.loads((hill / "audits" / day / "tally.json").read_text())
    (world / "state" / "tally-mac.json").write_text(json.dumps({**mac, "checks": [
        {"check": "chip", "host": "mbp", "day": "2026-11-21", "side": "before", "count": 1, "hours": 1}]}))
    assert audit(world, day) == 0  # audited already today: the rows are still kept
    assert len(json.loads((world / "state" / "checks" / "chip.json").read_text())) == 4

# Another project's audit: `--project` reads the
# project's audit/audit.json, renders with its command in its folder, and
# writes its audits/ and its own log, with no tally.

PROJECT_RENDER = """\
import json, sys
from pathlib import Path
out = Path(sys.argv[1])
out.mkdir(parents=True)
(out / "page.txt").write_text(Path("app/page.html").read_text())
(out / "screens.json").write_text(json.dumps({"screens": [{"name": "page", "usage": "Planner"}]}))
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    for name, value in (("NAME", "Test"), ("EMAIL", "test@example.org")):
        monkeypatch.setenv(f"GIT_AUTHOR_{name}", value)
        monkeypatch.setenv(f"GIT_COMMITTER_{name}", value)
    repo = tmp_path / "web-site"
    repo.mkdir()
    git(repo, "init", "-q")
    commit(repo, "app/page.html", "a page\n")
    commit(repo, "README.md", "the planner\n")
    commit(repo, "audit/render.py", PROJECT_RENDER)
    commit(repo, "audit/audit.json", json.dumps({
        "name": "web-site", "watch": ["app", "README.md", "audit/render.py"],
        "renderer": ["audit/render.py"], "docs": ["README.md"],
        "render": [sys.executable, "audit/render.py"], "log": "site-audit"}))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return repo


def audit_project(repo: Path, day: str, busy: bool = False) -> int:
    return nightly.main(["--date", day, "--project", str(repo),
                         "--load-guard", "false" if busy else "true", "--tries", "2", "--pause", "0"])


def project_log(repo: Path) -> list[dict]:
    path = repo.parent / "state" / "site-audit" / "log.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_project_audits_into_its_own_folder_and_log_without_a_tally(project):
    assert audit_project(project, "2026-11-19") == 0
    folder = project / "audits" / "2026-11-19"
    assert (folder / "screens" / "page.txt").read_text() == "a page\n"
    assert not (folder / "tally.json").exists()
    [line] = project_log(project)
    assert line["project"] == "web-site" and line["first"] and line["heads"]["web_site"]
    assert line["tally"] == [] and json.loads((folder / "audit.json").read_text()) == line
    assert not (project.parent / "state" / "palace-audit").exists()


def test_a_project_counts_only_its_watched_paths_as_changes(project):
    audit_project(project, "2026-11-19")
    commit(project, "data/items.yaml", "an item\n")
    commit(project, "work/001-x.md", "written back\n")
    assert audit_project(project, "2026-11-20") == 0
    assert len(project_log(project)) == 1
    commit(project, "app/page.html", "a page, wider\n")
    commit(project, "README.md", "the planner, wider\n")
    assert audit_project(project, "2026-11-21") == 0
    line = project_log(project)[-1]
    assert line["commits"] == {"web_site": 2} and line["differ"] == ["page.txt"] and line["diff"]
    folder = project / "audits" / "2026-11-21"
    assert "+a page, wider" in (folder / "screens.diff").read_text()
    changes = (folder / "changes.md").read_text()
    assert "## web-site" in changes and "+the planner, wider" in changes and "items.yaml" not in changes


def test_a_projects_changed_renderer_makes_a_new_baseline(project):
    audit_project(project, "2026-11-19")
    commit(project, "audit/render.py", PROJECT_RENDER + "# a new sample\n")
    assert audit_project(project, "2026-11-20") == 0
    line = project_log(project)[-1]
    assert line["renderer_changed"] and not line["diff"]
