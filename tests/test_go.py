"""The go's claim and its row (work/118): never against the real repos,
only clones made in the test's own folder."""

import json
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from mdvault import parse
from hill.go import claim, moved_on, record_go, record_read, record_status, rule, rule_line, timed_decides

READY = "---\nstatus: ready\nsince: 2026-11-01\nnext: the step\n---\n# An item\n"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def waits(meta):
    return meta.get("status") == "ready" and not meta.get("go")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    """An origin and two clones of it, the Mac's and server's, with one
    ready item pushed."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    (tmp_path / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    mac = tmp_path / "mac"
    git(tmp_path, "clone", "-q", str(origin), str(mac))
    (mac / "work").mkdir()
    (mac / "work" / "001-a.md").write_text(READY)
    git(mac, "add", ".")
    git(mac, "commit", "-q", "-m", "item")
    git(mac, "push", "-q", "-u", "origin", "main")
    server = tmp_path / "server"
    git(tmp_path, "clone", "-q", str(origin), str(server))
    return mac, server, origin


def item(repo):
    return repo / "work" / "001-a.md"


def test_a_claim_is_written_committed_and_pushed(repos):
    mac, server, origin = repos
    done = claim(item(server), {"go": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "pushed"
    assert parse(item(server).read_text())[0]["go"] == date(2026, 11, 11)
    shown = git(origin, "show", "main:work/001-a.md")
    assert "go: 2026-11-11" in shown


def test_an_item_the_other_machine_gave_its_go_is_left_alone(repos):
    mac, server, origin = repos
    assert claim(item(server), {"go": date(2026, 11, 11)}, waits, "go").outcome == "pushed"
    # The Mac hasn't pulled: its copy still reads ready, without go.
    before = item(mac).read_text()
    done = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "taken"
    assert item(mac).read_text() == before
    assert git(mac, "log", "--oneline").count("\n") == 1


def test_a_lost_push_race_takes_the_claim_back(repos, monkeypatch):
    """Both fetch before either pushes: the second push fails, origin now
    says the item is claimed, so the second claim is undone, its file as it
    was, uncommitted lines kept."""
    mac, server, origin = repos
    item(mac).write_text(READY.replace("next: the step\n", "next: the step\nsession: abc\n"))
    before = item(mac).read_text()
    import hill.go
    real = hill.go._git

    def racing(cwd, *args, **kw):
        if args[:1] == ("push",) and Path(cwd) == mac:
            assert claim(item(server), {"go": date(2026, 11, 11)}, waits, "go").outcome == "pushed"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(hill.go, "_git", racing)
    done = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "taken"
    assert item(mac).read_text() == before
    assert git(mac, "log", "--oneline").count("\n") == 1
    assert git(mac, "status", "--porcelain") == " M work/001-a.md\n"


def code_commit(repo, name="code.py"):
    (repo / name).write_text("x = 1\n")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"code of yours: {name}")


def rebases_clean(repo):
    """Whether the repo's own commits replay onto origin's without a
    clash, as a push by hand would (`git pull --rebase --autostash`;
    ~/projects/sync sets a file's lines not committed aside the same way)."""
    done = subprocess.run(["git", "rebase", "-q", "--autostash", "@{u}"], cwd=repo, capture_output=True, text=True)
    if done.returncode:
        subprocess.run(["git", "rebase", "--abort"], cwd=repo, capture_output=True)
    return done.returncode == 0


def test_a_claim_with_code_commits_waiting_is_pushed_alone(repos):
    """work/120: server's claim on substack 007 stayed local behind 012's
    commits, and the Mac gave the same go. Now the claim goes alone, built
    on origin's tip, and the code stays here."""
    mac, server, origin = repos
    code_commit(server)
    item(server).write_text(READY.replace("next: the step\n", "next: the step\nsession: abc\n"))
    done = claim(item(server), {"go": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "pushed"
    shown = git(origin, "show", "main:work/001-a.md")
    assert "go: 2026-11-11" in shown and "session:" not in shown  # origin's copy, with the claim only
    assert "code of yours" not in git(origin, "log", "--oneline")  # never pushed along
    assert "go: 2026-11-11" in git(server, "show", "HEAD:work/001-a.md")  # committed here too
    assert claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go").outcome == "taken"
    assert git(server, "cherry", "HEAD", "@{u}").startswith("- ")  # origin's claim: already here
    assert rebases_clean(server)
    assert git(server, "log", "--format=%s", "@{u}..HEAD") == "code of yours: code.py\n"  # the claim folds away
    assert git(server, "cherry", "HEAD", "@{u}") == ""  # after the rebase: nothing of origin's missing
    assert "session: abc" in item(server).read_text()  # still there, still not committed
    assert git(server, "status", "--porcelain") == " M work/001-a.md\n"


def test_a_claim_behind_origin_is_pushed_alone(repos):
    mac, server, origin = repos
    code_commit(mac, "other.py")
    git(mac, "push", "-q")
    done = claim(item(server), {"go": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "pushed"
    assert "go: 2026-11-11" in git(origin, "show", "main:work/001-a.md")
    assert "other.py" in git(origin, "show", "--name-only", "main~1")  # on top of what was there
    assert rebases_clean(server)


def test_a_lost_race_on_a_claim_pushed_alone_takes_it_back(repos, monkeypatch):
    mac, server, origin = repos
    code_commit(mac)
    before = item(mac).read_text()
    import hill.go
    real = hill.go._git

    def racing(cwd, *args, **kw):
        if args[:1] == ("push",) and Path(cwd) == mac:
            assert claim(item(server), {"go": date(2026, 11, 11)}, waits, "go").outcome == "pushed"
        return real(cwd, *args, **kw)

    monkeypatch.setattr(hill.go, "_git", racing)
    done = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "taken"
    assert item(mac).read_text() == before
    assert git(mac, "log", "--format=%s", "-1") == "code of yours: code.py\n"


def test_a_claim_that_cant_reach_origin_is_kept_here_and_refused_for_the_other_machine(repos):
    mac, server, origin = repos
    origin.rename(origin.with_name("gone.git"))  # offline, as far as git can tell
    before = item(mac).read_text()
    refused = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go", homed_here=False)
    assert refused.outcome == "refused" and "fetch" in refused.why
    assert item(mac).read_text() == before
    kept = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go")
    assert kept.outcome == "local" and "fetch" in kept.why
    assert "status: doing" in git(mac, "show", "HEAD:work/001-a.md")


def test_a_claim_without_upstream_is_local(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    (tmp_path / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n")
    repo = tmp_path / "solo"
    (repo / "work").mkdir(parents=True)
    git(repo, "init", "-q")
    item(repo).write_text(READY)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "item")
    assert claim(item(repo), {"go": date(2026, 11, 11)}, waits, "go").outcome == "local"
    assert claim(item(repo), {"go": date(2026, 11, 11)}, waits, "go", homed_here=False).why == "no upstream"


def test_a_go_adds_a_row_the_scan_reads(tmp_path):
    at = datetime(2026, 11, 11, 12, 30, tzinfo=timezone.utc)
    record_go(tmp_path, "hill/work/118-x.md", "single", host="mac", at=at)
    record_go(tmp_path, "hill/work/119-y.md", "all", host="mac", at=at)
    record_go(tmp_path, "work/118-x.md", "single", host="mac", at=at)  # names no project: no row
    rows = [json.loads(line) for line in (tmp_path / "goes" / "mac.jsonl").read_text().splitlines()]
    assert rows == [{"at": "2026-11-11T12:30:00Z", "item": "hill/work/118-x.md", "kind": "single"},
                    {"at": "2026-11-11T12:30:00Z", "item": "hill/work/119-y.md", "kind": "all"}]


def test_a_status_set_adds_a_row_with_its_item_that_no_go_count_takes(tmp_path):
    # hill work/129: Pierre's :set-status, credited to him by its item; kind status, so
    # neither ./scan (single) nor replica's go_rows (single, all) reads it as a go.
    at = datetime(2026, 11, 19, 14, 0, tzinfo=timezone.utc)
    record_status(tmp_path, "hill/work/129-x.md", "done", host="mac", at=at)
    record_status(tmp_path, "work/129-x.md", "done", host="mac", at=at)  # names no project: no row
    record_status(tmp_path, "hill/notes/129-x.md", "done", host="mac", at=at)  # not a work item: no row
    rows = [json.loads(line) for line in (tmp_path / "goes" / "mac.jsonl").read_text().splitlines()]
    assert rows == [{"at": "2026-11-19T14:00:00Z", "kind": "status", "item": "hill/work/129-x.md", "status": "done"}]


def test_an_item_made_ready_in_a_commit_not_pushed_is_claimed_here(repos):
    """Origin's copy still reads open, from before the item was made ready
    here in a commit waiting with code of yours: that's older, not the
    other machine's go."""
    mac, server, origin = repos
    item(mac).write_text(READY.replace("status: ready", "status: open"))
    git(mac, "commit", "-q", "-am", "open")
    git(mac, "push", "-q")
    item(mac).write_text(READY)
    (mac / "code.py").write_text("x = 1\n")
    git(mac, "add", ".")
    git(mac, "commit", "-q", "-m", "ready, and code of yours")
    done = claim(item(mac), {"status": "doing", "since": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "local" and "commits of yours" in done.why
    assert "status: doing" in git(mac, "show", "HEAD:work/001-a.md")


@pytest.mark.parametrize("fields", [{"go": date(2026, 11, 11)}, {"status": "doing", "since": date(2026, 11, 11)}])
@pytest.mark.parametrize("edit", [
    lambda text: text.replace("next: the step\n", "next: the next step\nsession: abc\n"),  # a write-back
    lambda text: text + "\n## Notes\n- a line of the session\n",
], ids=["frontmatter", "notes"])
def test_an_item_changed_in_commits_waiting_is_claimed_here(repos, fields, edit):
    """The item changed in a commit waiting with code: a claim pushed alone
    would be a different change from the one here, and a write-back's
    frontmatter clashes with it on a rebase (seen, red, 2026-11-11). So it
    stays here, as 118 had it (Pierre, work/120)."""
    mac, server, origin = repos
    item(server).write_text(edit(READY))
    (server / "code.py").write_text("x = 1\n")
    git(server, "add", ".")
    git(server, "commit", "-q", "-m", "write-back, and code of yours")
    done = claim(item(server), fields, waits, "go")
    assert done.outcome == "local" and "commits of yours" in done.why
    assert git(origin, "show", "main:work/001-a.md") == READY


def test_two_claims_at_once_in_one_repo_both_go(repos, monkeypatch):
    """`:go all` claims each item from a thread of its own: in one repo
    they take turns, so neither builds on a tip the other just moved, nor
    on the other's index."""
    mac, server, origin = repos
    (mac / "work" / "002-b.md").write_text(READY.replace("# An item", "# Another"))
    git(mac, "add", ".")
    git(mac, "commit", "-q", "-m", "item b")
    git(mac, "push", "-q")
    git(server, "pull", "-q")
    code_commit(server)
    import threading
    import hill.go
    real = hill.go._git
    second, results = [], {}

    def other():
        results["b"] = claim(server / "work" / "002-b.md", {"go": date(2026, 11, 11)}, waits, "go b").outcome

    def racing(cwd, *args, **kw):
        if args[:1] == ("write-tree",) and not second:
            second.append(threading.Thread(target=other))
            second[0].start()
            second[0].join(timeout=2)  # blocked behind this claim, with the lock
        return real(cwd, *args, **kw)

    monkeypatch.setattr(hill.go, "_git", racing)
    results["a"] = claim(item(server), {"go": date(2026, 11, 11)}, waits, "go a").outcome
    second[0].join()
    assert results == {"a": "pushed", "b": "pushed"}
    assert "go: 2026-11-11" in git(origin, "show", "main:work/001-a.md")
    assert "go: 2026-11-11" in git(origin, "show", "main:work/002-b.md")


def test_a_second_go_here_reads_its_own_claim_as_its_own(repos):
    """After a claim pushed alone, origin holds a commit on the item this
    repo lacks; it's this repo's own change, not the other machine's go."""
    mac, server, origin = repos
    code_commit(server)
    assert claim(item(server), {"go": date(2026, 11, 11)}, waits, "go").outcome == "pushed"
    item(server).write_text(READY)  # made ready again here, say by its session
    git(server, "commit", "-q", "-am", "ready again")
    assert claim(item(server), {"go": date(2026, 11, 12)}, waits, "go").outcome != "taken"


def test_a_report_read_adds_a_row_with_no_item(tmp_path):
    """replica's report reads (work/126) share the goes file: their kind
    is report-read, and they never carry `item`, which replica's go_rows
    would read as a go (replica 010)."""
    at = datetime(2026, 11, 14, 9, 5, tzinfo=timezone.utc)
    record_go(tmp_path, "hill/work/118-x.md", "single", host="mac", at=at)
    record_read(tmp_path, "r-20261114T090000Z", "heading", host="mac", at=at)
    rows = [json.loads(line) for line in (tmp_path / "goes" / "mac.jsonl").read_text().splitlines()]
    assert rows[1] == {"at": "2026-11-14T09:05:00Z", "kind": "report-read", "report": "r-20261114T090000Z",
                       "how": "heading"}
    assert [row for row in rows if row.get("kind") == "single"] == rows[:1]  # as scan's read_goes keeps


def test_a_report_read_names_the_rows_shown_when_given(tmp_path):
    """work/137: a read row carries `rows`, the report's keys palace had on
    screen, an empty list for a report none of whose rows showed; without
    them the row keeps its old shape, so older readers are unchanged."""
    at = datetime(2026, 11, 17, 9, 5, tzinfo=timezone.utc)
    record_read(tmp_path, "r-1", "heading", host="mac", at=at, rows=["items:hill/work/137-x.md"])
    record_read(tmp_path, "r-0", "heading", host="mac", at=at, rows=[])
    record_read(tmp_path, "r-2", "row", host="mac", at=at)
    rows = [json.loads(line) for line in (tmp_path / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [row.get("rows") for row in rows] == [["items:hill/work/137-x.md"], [], None]
    assert "rows" not in rows[2]


def test_an_item_moved_on_at_origin_is_said_and_nothing_written(repos):
    """A parked session's freshness check (work/121): origin has commits on
    the item this repo lacks (done or rewritten on the other machine).
    Read only: the work tree and HEAD stay as they are."""
    mac, server, origin = repos
    assert moved_on(item(mac)) is False  # the same copy as origin's
    item(mac).write_text(READY.replace("status: ready", "status: doing"))
    git(mac, "commit", "-q", "-am", "doing, here")
    assert moved_on(item(mac)) is False  # only newer here: nothing moved on there
    git(server, "pull", "-q")
    item(server).write_text(READY.replace("status: ready", "status: done"))
    git(server, "commit", "-q", "-am", "done there")
    git(server, "push", "-q")
    git(mac, "reset", "-q", "--hard", "HEAD~1")
    head, text = git(mac, "rev-parse", "HEAD"), item(mac).read_text()
    assert moved_on(item(mac)) is True
    assert git(mac, "rev-parse", "HEAD") == head and item(mac).read_text() == text


def test_moved_on_is_false_where_origin_cant_be_read(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    (tmp_path / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n")
    repo = tmp_path / "alone"
    git(tmp_path, "init", "-q", str(repo))
    (repo / "work").mkdir()
    (repo / "work" / "001-a.md").write_text(READY)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "item")
    assert moved_on(repo / "work" / "001-a.md") is False


def stamp_script(tmp_path, body):
    script = tmp_path / "session-stamp"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(0o755)
    return script


def test_a_claim_pushed_alone_carries_the_session_stamp(repos, tmp_path, monkeypatch):
    """A claim built with commit-tree skips git's
    hooks, so it asks session-stamp for its message, and for a note (a public repo)."""
    mac, server, origin = repos
    calls = tmp_path / "calls"
    monkeypatch.setenv("SESSION_STAMP", str(stamp_script(tmp_path, f"""echo "$1" >> {calls}
case "$1" in message) cat; printf '\\n\\nSession-Id: stamped\\n' ;; esac
""")))
    code_commit(server)
    done = claim(item(server), {"go": date(2026, 11, 11)}, waits, "go")
    assert done.outcome == "pushed"
    trailer = "%(trailers:key=Session-Id,valueonly)"
    assert git(origin, "log", "-1", f"--format=%s|{trailer}", "main").strip() == "go|stamped"
    assert git(server, "log", "-1", f"--format=%s|{trailer}", "HEAD").strip() == "go|stamped"
    assert "note" in calls.read_text().split()


def test_a_claim_with_no_session_stamp_goes_as_before(repos, tmp_path, monkeypatch):
    mac, server, origin = repos
    monkeypatch.setenv("SESSION_STAMP", str(tmp_path / "missing"))
    code_commit(server)
    assert claim(item(server), {"go": date(2026, 11, 11)}, waits, "go").outcome == "pushed"
    assert git(origin, "log", "-1", "--format=%B", "main").strip() == "go"


# -- ruling a timed Decide by click (work/179) --

TIMED = "- [ ] Decide: (auto-pick at 2026-12-02T03:09Z: keep it) Keep the old path?"
RULED = '- [x] Decided 2026-12-01: keep it (Pierre: "by click in palace"; recommended: keep it) Keep the old path?'


def with_before(*lines, notes="- a note.", goal="x"):
    return (READY + f"\n## Goal\n{goal}\n\n## Before\n" + "".join(line + "\n" for line in lines)
            + f"\n## Notes\n{notes}\n\n## Done when\n- y\n")


@pytest.mark.parametrize("text, want", [
    (with_before(TIMED), [("2026-12-02T03:09Z", "keep it", "Keep the old path?")]),
    (with_before(TIMED.replace("03:09Z", "03:09:30Z")), [("2026-12-02T03:09:30Z", "keep it", "Keep the old path?")]),
    (with_before("- [ ] Decide: (auto-pick at 2026-12-02T03:09Z: a (b) c) Which?"),
     [("2026-12-02T03:09Z", "a (b", "c) Which?")]),  # scan's TIMED_RE, word for word: the option ends at `) `
    # mention-only: none of these is an open timed Decide in Before
    (with_before(goal=TIMED), []),
    (with_before(notes=TIMED), []),
    (with_before(f"- the form is `{TIMED}`"), []),
    (with_before("```", TIMED, "```"), []),
    (with_before("  " + TIMED), []),
    (with_before(RULED), []),
    (with_before(TIMED.replace("- [ ]", "- [x]")), []),
    (with_before("- [ ] Decide: keep the old path?"), []),  # untimed
    (with_before("- [ ] Decide: (auto-pick at 2026-12-02: keep it) Keep?"), []),  # a bare day is no deadline
    (with_before("- [ ] Decide: (held: not yet) Keep?"), []),
    (READY + TIMED + "\n", []),  # no Before
])
def test_timed_decides_are_read_from_before_alone(text, want):
    assert timed_decides(text) == want


def test_a_ruling_ticks_the_line_as_the_runner_does_but_as_yours():
    text = with_before("- [ ] Decide: an untimed one?", TIMED, "  its question goes on here.", notes=f"`{TIMED}`")
    ruled = rule_line(text, "2026-12-02T03:09Z", "keep it", date(2026, 12, 1))
    assert ruled == text.replace(TIMED + "\n", RULED + "\n", 1)
    assert f"`{TIMED}`" in ruled  # the mention in Notes stays
    assert rule_line(ruled, "2026-12-02T03:09Z", "keep it", date(2026, 12, 1)) == ruled  # ruled already: nothing
    assert rule_line(text, "2026-12-02T03:09Z", "drop it", date(2026, 12, 1)) == text  # another option: nothing


def ruled_repos(repos):
    mac, server, origin = repos
    item(mac).write_text(with_before(TIMED))
    git(mac, "commit", "-q", "-am", "a timed Decide")
    git(mac, "push", "-q")
    git(server, "pull", "-q")
    return mac, server, origin


def test_a_ruling_is_written_committed_and_pushed_alone(repos):
    mac, server, origin = ruled_repos(repos)
    done = rule(item(server), "2026-12-02T03:09Z", "keep it", date(2026, 12, 1), "ruled", homed_here=True)
    assert done.outcome == "pushed"
    shown = git(origin, "show", "main:work/001-a.md")
    assert RULED in shown and TIMED not in shown
    assert parse(shown)[0]["status"] == "ready"  # status and since: as they were, as the runner's tick leaves them
    assert git(origin, "show", "--name-only", "--format=", "main").split() == ["work/001-a.md"]


def test_a_ruling_the_runner_ticked_first_is_left_alone(repos):
    """The runner on the other machine ticked it at its instant, or a ruling there came
    first: origin's copy no longer holds the open line."""
    mac, server, origin = ruled_repos(repos)
    item(mac).write_text(with_before("- [x] Auto-picked 2026-12-02T03:09Z: keep it (no answer in 12 h). Keep?"))
    git(mac, "commit", "-q", "-am", "auto-picked")
    git(mac, "push", "-q")
    done = rule(item(server), "2026-12-02T03:09Z", "keep it", date(2026, 12, 1), "ruled", homed_here=True)
    assert done.outcome == "taken"
    assert TIMED in item(server).read_text()


def test_a_ruling_with_code_commits_waiting_is_pushed_alone(repos):
    mac, server, origin = ruled_repos(repos)
    code_commit(server)
    done = rule(item(server), "2026-12-02T03:09Z", "keep it", date(2026, 12, 1), "ruled", homed_here=True)
    assert done.outcome == "pushed"
    assert RULED in git(origin, "show", "main:work/001-a.md")
    assert "code.py" not in git(origin, "ls-tree", "--name-only", "main")
    assert RULED in item(server).read_text()
