"""palace runs committed code, never a session's half-done edit (work/143).

The shim runs hill's commands from a live checkout of the last commits of
hill and hill-ops (bin/live), so an uncommitted edit in hill's tree never
reaches the running palace, its preview or Claude's hooks; palace-loop
falls back to the last checkout that ran when a new one fails at start.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hill import restart

HILL = Path(__file__).resolve().parents[1]
OPS = HILL.parent / "hill-ops"
CODE = ["bin/shim", "bin/live", "src/hill/__init__.py", "src/hill/restart.py", "src/hill/claude.py"]
"""The code under test, copied from this tree into the clone and committed
there, so the tests run it before it is committed here."""


def git(*args, cwd):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture
def projects(tmp_path):
    """hill and hill-ops cloned side by side under a temp folder, this
    tree's CODE committed in the hill clone."""
    if not OPS.is_dir():
        pytest.skip("hill-ops isn't checked out beside hill")
    top = tmp_path / "projects"
    top.mkdir()
    for repo in (HILL, OPS):
        subprocess.run(["git", "clone", "-q", "--shared", str(repo), str(top / repo.name)], check=True)
    for rel in CODE:
        if (HILL / rel).exists():
            shutil.copy2(HILL / rel, top / "hill" / rel)
    git("add", "-A", cwd=top / "hill")
    git("commit", "-q", "--allow-empty", "-m", "the code under test", cwd=top / "hill")
    return top


def run_palace(top: Path, home: Path, *args: str, through: list[str] | None = None) -> subprocess.CompletedProcess:
    """`palace ARGS` through the clone's shim, as ~/.local/bin links it,
    with HOME a temp folder and uv's own cache and Python; `through`,
    another command line in the link's place."""
    bindir = home / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    link = bindir / "palace"
    if not link.exists():
        link.symlink_to(top / "hill" / "bin" / "shim")
    uv = shutil.which("uv")
    env = {
        "PATH": f"{bindir}:{Path(uv).parent if uv else ''}:/usr/bin:/bin",
        "HOME": str(home),
        "UV_CACHE_DIR": subprocess.run([uv, "cache", "dir"], capture_output=True, text=True).stdout.strip(),
        "UV_PYTHON": os.path.realpath(sys.executable),
        "UV_OFFLINE": "1",
        "PALACE_NO_HILL": "1",
    }
    return subprocess.run([*(through or [str(link)]), *args], env=env, capture_output=True, text=True, timeout=300)


def test_a_half_done_edit_in_hills_tree_never_reaches_palace(projects, tmp_path):
    init = projects / "hill" / "src" / "hill" / "__init__.py"
    init.write_text(init.read_text() + '\nraise RuntimeError("a half-done edit")\n')
    done = run_palace(projects, tmp_path / "home", "--help")
    assert done.returncode == 0, done.stderr
    assert "usage: hill" in done.stdout
    live = tmp_path / "home" / ".local" / "share" / "hill" / "live"
    (checkout,) = [d for d in live.iterdir() if d.name != "current"]
    assert "half-done" not in (checkout / "hill" / "src" / "hill" / "__init__.py").read_text()


def test_the_next_commit_gets_a_checkout_of_its_own_and_the_running_one_stays(projects, tmp_path):
    home = tmp_path / "home"
    assert run_palace(projects, home, "--help").returncode == 0
    live = home / ".local" / "share" / "hill" / "live"
    first = {d.name for d in live.iterdir()}
    (projects / "hill" / "NEW.md").write_text("a commit\n")
    git("add", "NEW.md", cwd=projects / "hill")
    git("commit", "-q", "-m", "next", cwd=projects / "hill")
    assert run_palace(projects, home, "--help").returncode == 0
    second = {d.name for d in live.iterdir()}
    assert first < second
    (new,) = second - first
    assert (live / new / "hill" / "NEW.md").is_file()


def test_pruning_keeps_a_checkout_a_process_runs_from_and_says_nothing(projects, tmp_path):
    """Past the newest three, a checkout goes unless a process runs from
    it; and bin/live, which a pane's start now runs (work/148), leaves
    nothing on stderr for that pane to show."""
    home = tmp_path / "home"
    assert run_palace(projects, home, "--help").returncode == 0
    live = home / ".local" / "share" / "hill" / "live"
    (first,) = [d for d in live.iterdir() if d.name != "current"]
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", f"{first}/hill/x"])
    try:
        for n in range(4):
            (projects / "hill" / f"NEW{n}.md").write_text("a commit\n")
            git("add", f"NEW{n}.md", cwd=projects / "hill")
            git("commit", "-q", "-m", f"next {n}", cwd=projects / "hill")
            done = run_palace(projects, home, "--help")
            assert done.returncode == 0 and done.stderr == "", done.stderr
    finally:
        running.kill()
        running.wait()
    kept = {d.name for d in live.iterdir() if d.name != "current"}
    assert first.name in kept and len(kept) == 4, kept


def test_palace_runs_the_working_tree_with_palace_live_tree(projects, tmp_path, monkeypatch):
    init = projects / "hill" / "src" / "hill" / "__init__.py"
    init.write_text(init.read_text() + '\nraise RuntimeError("a half-done edit")\n')
    monkeypatch.setenv("PALACE_LIVE", "tree")
    home = tmp_path / "home"
    bindir = home / "bin"
    bindir.mkdir(parents=True)
    (bindir / "palace").symlink_to(projects / "hill" / "bin" / "shim")
    uv = shutil.which("uv")
    env = {"PATH": f"{Path(uv).parent}:/usr/bin:/bin", "HOME": str(home), "PALACE_LIVE": "tree",
           "UV_CACHE_DIR": subprocess.run([uv, "cache", "dir"], capture_output=True, text=True).stdout.strip(),
           "UV_PYTHON": os.path.realpath(sys.executable), "UV_OFFLINE": "1", "PALACE_NO_HILL": "1"}
    done = subprocess.run([str(bindir / "palace"), "--help"], env=env, capture_output=True, text=True, timeout=300)
    assert "a half-done edit" in done.stderr


# -- palace-loop falls back to the checkout that ran --

def test_the_loop_runs_the_last_good_checkout_when_a_new_one_fails_at_start(monkeypatch):
    pythons = iter(["/live/b/python", "/live/b/python"])
    ran: list[str] = []
    statuses = iter([1, 0])
    reported: list[str] = []
    proved: list[str] = []
    monkeypatch.setattr(restart, "live_python", lambda: next(pythons))
    monkeypatch.setattr(restart, "proven_python", lambda: "/live/a/python")
    monkeypatch.setattr(restart, "prove", proved.append)
    monkeypatch.setattr(restart, "report", reported.append)
    monkeypatch.setattr(restart.subprocess, "call", lambda argv, env: (ran.append(argv[0]), next(statuses))[1])
    with pytest.raises(SystemExit) as end:
        restart.loop([])
    assert end.value.code == 0
    assert ran == ["/live/b/python", "/live/a/python"]
    assert proved == ["/live/a/python"]
    assert len(reported) == 1 and "failed to start (status 1): back on" in reported[0]


def test_a_checkout_that_runs_is_proven(monkeypatch):
    statuses = iter([restart.RESTART, 0])
    proved: list[str] = []
    monkeypatch.setattr(restart, "live_python", lambda: "/live/b/python")
    monkeypatch.setattr(restart, "proven_python", lambda: "/live/a/python")
    monkeypatch.setattr(restart, "prove", proved.append)
    monkeypatch.setattr(restart, "report", lambda what: pytest.fail(what))
    monkeypatch.setattr(restart.subprocess, "call", lambda argv, env: next(statuses))
    with pytest.raises(SystemExit):
        restart.loop([])
    assert proved == ["/live/b/python", "/live/b/python"]


# -- a restart is pending once a commit lands, not on a save --

def test_from_a_live_checkout_a_commit_makes_a_restart_pending_and_a_save_does_not(projects, tmp_path):
    tree, ops = projects / "hill", projects / "hill-ops"
    heads = [subprocess.run(["git", "-C", str(r), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
             for r in (tree, ops)]
    checkout = tmp_path / "live" / "x"
    checkout.mkdir(parents=True)
    (checkout / "commits").write_text(" ".join(heads) + "\n")
    watch = restart.CodeWatch(live=checkout, tree=tree)
    assert not watch.changed()
    (tree / "src" / "hill" / "app.py").write_text("# a save\n")
    assert not watch.changed()
    git("commit", "-q", "-am", "a commit", cwd=tree)
    assert watch.changed()


def watch_at_head(projects: Path, tmp_path: Path) -> restart.CodeWatch:
    """A pane's watch, as from a live checkout of both clones' HEADs."""
    tree, ops = projects / "hill", projects / "hill-ops"
    heads = [subprocess.run(["git", "-C", str(r), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
             for r in (tree, ops)]
    checkout = tmp_path / "live" / "x"
    checkout.mkdir(parents=True)
    (checkout / "commits").write_text(" ".join(heads) + "\n")
    watch = restart.CodeWatch(live=checkout, tree=tree)
    assert not watch.changed()
    return watch


def commit_file(repo: Path, rel: str) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text("a change\n")
    git("add", rel, cwd=repo)
    git("commit", "-q", "-m", f"a commit to {rel}", cwd=repo)


def test_commits_to_work_items_and_tests_leave_no_restart_pending(projects, tmp_path):
    """work/148: a claim, a write-back or a bed scenario is nothing a pane
    runs, in hill or in hill-ops; the commit after them that is, counts."""
    watch = watch_at_head(projects, tmp_path)
    for repo, rel in (("hill", "work/900-an-item.md"), ("hill", "tests/test_new.py"),
                      ("hill-ops", "work/candidates.md"), ("hill-ops", "tests/test_bed_new.py")):
        commit_file(projects / repo, rel)
        assert not watch.changed(), f"{repo}/{rel}"
    commit_file(projects / "hill-ops", "src/hill_ops/new.py")
    assert watch.changed()


@pytest.mark.parametrize("rel", ["README.md", "docs/actions.md", "src/hill/new.py", "bin/live", "uv.lock",
                                 # work and tests in a name or further down: not the two folders
                                 "docs/work/x.md", "workshop/x.md", "src/hill/tests/x.py", "tests.md", "work.py"])
def test_a_commit_outside_work_and_tests_makes_a_restart_pending(projects, tmp_path, rel):
    watch = watch_at_head(projects, tmp_path)
    commit_file(projects / "hill", rel)
    assert watch.changed()


def test_a_commit_git_cannot_compare_makes_a_restart_pending(projects, tmp_path):
    """The chip fails open: a running commit the repo no longer knows."""
    watch = watch_at_head(projects, tmp_path)
    watch.commits[0] = "0" * 40
    commit_file(projects / "hill", "work/900-an-item.md")
    assert watch.changed()


# -- a pane's command is the same across restarts (work/148) --

def test_a_session_panes_command_is_the_same_from_one_live_checkout_and_the_next(tmp_path, monkeypatch):
    """hill-ops starts a program again when its command line changes, so
    it names no checkout: the tree's shim, which runs the newest."""
    from hill import claude

    live, tree = tmp_path / "live", tmp_path / "tree"
    monkeypatch.setenv(restart.TREE, str(tree))
    specs = []
    for name in ("aaaaaaaa-bbbbbbbb", "cccccccc-dddddddd"):
        python = live / name / "hill" / ".venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.write_text("")
        (live / name / "ready").write_text("")
        monkeypatch.setattr(sys, "executable", str(python))
        specs.append(claude.pane_spec(str(tmp_path / "garden" / "work" / "001-beds.md"), str(tmp_path / "garden")))
        assert restart.pane_command() == [str(tree / "bin" / "shim"), "palace"]
    assert specs[0] == specs[1]
    assert specs[0]["argv"][:3] == [str(tree / "bin" / "shim"), "palace", "_claude"]


def test_a_panes_command_is_this_python_when_palace_runs_the_tree(monkeypatch):
    monkeypatch.delenv(restart.TREE, raising=False)
    assert restart.pane_command() == [sys.executable, "-m", "hill"]


def test_the_shim_run_by_its_own_name_runs_the_command_named_first(projects, tmp_path):
    """`shim palace ARGS`, as a pane's command has it, is `palace ARGS`."""
    done = run_palace(projects, tmp_path / "home", "--help", through=[str(projects / "hill" / "bin" / "shim"), "palace"])
    assert done.returncode == 0, done.stderr
    assert "usage: hill" in done.stdout


# -- Claude's hooks outlive the checkout that started a session --

def test_claudes_hooks_run_through_current_from_a_live_checkout(tmp_path, monkeypatch):
    from hill import claude

    live = tmp_path / "live"
    for name in ("aaaaaaaa-bbbbbbbb", "cccccccc-dddddddd"):
        (live / name / "hill" / ".venv" / "bin").mkdir(parents=True)
        (live / name / "hill" / ".venv" / "bin" / "python").write_text("")
        (live / name / "ready").write_text("")
    (live / "current").symlink_to(live / "cccccccc-dddddddd")
    monkeypatch.setenv(restart.TREE, str(tmp_path / "tree"))
    monkeypatch.setattr(claude.sys, "executable", str(live / "aaaaaaaa-bbbbbbbb" / "hill" / ".venv" / "bin" / "python"))
    settings = json.loads(claude._settings().read_text())
    command = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert command.startswith(str(live / "current" / "hill" / ".venv" / "bin" / "python"))


def test_heads_names_the_commits_a_restart_now_would_run(projects, tmp_path):
    """hill-ops work/053: an idle restart is tried or kept once per pair."""
    watch = watch_at_head(projects, tmp_path)
    before = watch.heads()
    assert before == [
        subprocess.run(["git", "-C", str(r), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        for r in (projects / "hill", projects / "hill-ops")]
    git("commit", "-q", "--allow-empty", "-m", "another", cwd=projects / "hill-ops")
    assert watch.heads()[0] == before[0] and watch.heads()[1] != before[1]


def test_ops_changed_compares_hill_ops_head_with_the_hill_ops_that_runs(projects, tmp_path):
    """hill-ops work/053: a palace restarted onto a newer pair still runs in
    the hill-ops it started in, which `OPS`, the checkout it runs from, names."""
    tree, ops = projects / "hill", projects / "hill-ops"
    heads = [subprocess.run(["git", "-C", str(r), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
             for r in (tree, ops)]
    running = tmp_path / "live" / "old"
    running.mkdir(parents=True)
    (running / "commits").write_text(" ".join(heads) + "\n")
    watch = restart.CodeWatch(live=running, tree=tree, ops=running)
    assert not watch.ops_changed()
    commit_file(ops, "work/001-x.md")  # a work item: nothing hill-ops runs
    assert not watch.ops_changed()
    commit_file(ops, "src/hill_ops/strip.py")
    assert watch.ops_changed()
    assert not restart.CodeWatch(live=running, tree=tree).ops_changed()  # not told which: never
