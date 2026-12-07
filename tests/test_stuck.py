"""A repo stuck on sync and the click that fixes it (hill.stuck, work/169)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hill import stuck
from hill.stuck import Chip, chips, fix_argv, fixable, repo_path, said


def row(repo, note, ticks=None, host=None):
    r = {"repo": repo, "note": note}
    if ticks is not None:
        r["ticks"] = ticks
    if host is not None:
        r["host"] = host
    return r


def test_a_repo_gets_a_chip_from_four_ticks():
    assert chips([row("hill", "3 to pull", 3, "mac")]) == []
    assert chips([row("hill", "3 to pull", 4, "mac")]) == [Chip("hill", "mac", 4, ("3 to pull",), True)]


def test_a_repo_with_two_rows_gets_one_chip_with_both_notes():
    (chip,) = chips([row("hill", "merge failed: a clash", 6, "mac"), row("hill", "14 to pull", 6, "mac")])
    assert chip.notes == ("merge failed: a clash", "14 to pull") and chip.fixable


def test_a_peer_row_names_its_machine_once():
    (chip,) = chips([row("server: hill", "server: not pushed: 1 commit", 5, "server")])
    assert (chip.repo, chip.host, chip.notes) == ("hill", "server", ("not pushed: 1 commit",))
    assert chip.words("mac") == "⚠ server: hill stuck ×5"
    assert chip.words("server") == "⚠ hill stuck ×5"  # on its own machine, no name


def test_a_row_without_ticks_or_host_gives_no_chip():
    """A sync from before desk work/229 writes neither."""
    assert chips([row("hill", "3 to pull"), row("hill", "3 to pull", 9), row("hill", "3 to pull", host="mac")]) == []
    assert chips([row("hill", "3 to pull", "9", "mac"), row("hill", "3 to pull", True, "mac")]) == []


def test_a_host_ssh_would_read_as_an_option_gives_no_chip():
    assert chips([row("hill", "3 to pull", 9, "-oProxyCommand=x"), row("hill", "3 to pull", 9, "a b")]) == []


def test_chips_go_most_ticks_first_and_the_same_repo_on_each_machine_is_two():
    got = chips([row("hill", "3 to pull", 4, "mac"), row("server: hill", "server: 3 to pull", 8, "server"),
                 row("lantern", "not pushed: 2 commits", 6, "mac")])
    assert [(c.repo, c.host, c.ticks) for c in got] == [("hill", "server", 8), ("lantern", "mac", 6), ("hill", "mac", 4)]


@pytest.mark.parametrize("note, want", [
    ("not pushed: 1 commit, their session ended: push by hand", True),
    ("14 to pull", True),
    ("merge failed: README.md", True),
    ("fast-forward failed", True),
    ("push failed: rejected", True),
    ("push timed out", True),
    ("fetch failed", False),
    ("fetch timed out", False),
    ("clone failed", False),
    ("login dead on mac: headless Claude stops until /login", False),
    ("login ends in 2 days", False),
    ("runner/171-e628ce9f stays: origin changed work/README.md too", False),
    ("claude-repos failed, exit 1", False),
    ("memory lookup failed", False),
    ("unreachable (timed out)", False),
    ("sync last ran 2026-12-01T10:00Z", False),
    ("not pulled: a local change is in a file the pull changes", False),
    ("a note that says 14 to pull later", False),  # mention-only: matched at the start
])
def test_a_click_fixes_only_what_integrate_then_a_push_fix(note, want):
    assert fixable("hill", [note]) is want


def test_a_chip_a_click_fixes_comes_before_one_with_more_ticks_it_cant():
    """A narrow list shows one chip: a login or a runner's fold stuck for days mustn't hide it."""
    got = chips([row("claude", "login ends in 2 days", 40, "mac"), row("hill", "3 to pull", 4, "mac"),
                 row("lantern-x", "fetch failed", 9, "mac")])
    assert [c.repo for c in got] == ["hill", "claude", "lantern-x"]


def test_a_runner_run_on_an_item_of_the_repo_is_found_in_the_scan():
    alive = {"state": "alive", "name": "server:systemd:item-run-cafea8af.service"}
    scan = {"items": [{"path": "hill/work/180-x.md", "job": alive},
                      {"path": "garden/work/001-y.md", "job": {"state": "alive", "name": "server:systemd:watch.timer"}},
                      {"path": "orchard/work/002-z.md", "job": {**alive, "state": "dead"}}]}
    assert stuck.runner_busy("hill", scan) == "hill/work/180-x.md"
    assert stuck.runner_busy("garden", scan) is None  # a job, but not a runner run
    assert stuck.runner_busy("orchard", scan) is None  # a dead one
    assert stuck.runner_busy("hil", scan) is None  # mention-only: a longer name's prefix
    assert stuck.runner_busy("hill", {}) is None


def test_one_note_integrate_cant_fix_makes_the_chip_not_fixable():
    (chip,) = chips([row("hill", "14 to pull", 5, "mac"), row("hill", "fetch failed", 5, "mac")])
    assert not chip.fixable


def test_the_repos_path():
    assert repo_path("hill") == "~/projects/hill"
    assert repo_path("(this folder)") == "~/projects"
    assert repo_path("~/.claude/skills") == "~/.claude/skills"
    assert repo_path("Claude Cowork") == "~/projects/'Claude Cowork'"
    assert repo_path("x; rm -rf y") == "~/projects/'x; rm -rf y'"


def test_the_fix_runs_here_through_sh_and_elsewhere_through_ssh():
    chip = Chip("hill", "server", 5, ("14 to pull",), True)
    script = ("~/.pyenv/versions/3.13.7/bin/python3 ~/projects/integrate ~/projects/hill || exit 3; "
              "git -C ~/projects/hill push origin HEAD:main || exit 4")
    assert fix_argv(chip, "mac") == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "server", script]
    assert fix_argv(chip, "server") == ["sh", "-c", script]


def test_what_each_end_says():
    chip = Chip("hill", "server", 5, ("14 to pull",), True)
    assert said(chip, "mac", 0, "integrate: merged 3\nTo github.com:x/hill.git") == (
        "hill on server: merged and pushed; the chip goes at sync's next run", True)
    assert said(chip, "mac", 3, "integrate: refused: a local change in work/README.md, which origin changed") == (
        "hill on server: integrate refused, nothing touched: refused: a local change in work/README.md, "
        "which origin changed", False)
    assert said(chip, "mac", 4, "integrate: merged\n ! [rejected] main -> main (fetch first)") == (
        "hill on server: merged, but the push was refused: ! [rejected] main -> main (fetch first)", False)
    assert said(chip, "mac", 255, "ssh: connect to host server port 22: Operation timed out") == (
        "hill on server: server unreachable (ssh: connect to host server port 22: Operation timed out)", False)
    assert said(chip, "mac", 255, "") == ("hill on server: server unreachable (ssh exit 255)", False)
    here = Chip("hill", "mac", 5, ("14 to pull",), True)
    assert said(here, "mac", 255, "odd") == ("hill on mac: exit 255: odd", False)  # no ssh here
    assert said(chip, "mac", 127, "") == ("hill on server: exit 127", False)


INTEGRATE = Path.home() / "projects" / "integrate"


@pytest.mark.skipif(not (INTEGRATE.is_file() and (INTEGRATE.parent / "sync").is_file()),
                    reason="needs ~/projects's integrate and sync")
def test_the_fix_merges_a_diverged_clone_and_pushes_it(tmp_path, monkeypatch):
    """The real integrate, from a HOME of the test's own: a clone a commit
    apart from its bare origin holds origin's commit after the fix, and
    origin the clone's."""
    home = tmp_path / "h"
    (home / "projects").mkdir(parents=True)
    for name in ("integrate", "sync"):
        shutil.copy(INTEGRATE.parent / name, home / "projects" / name)
    python = home / ".pyenv" / "versions" / "3.13.7" / "bin"
    python.mkdir(parents=True)
    (python / "python3").symlink_to(sys.executable)
    env = {**os.environ, "HOME": str(home), "GIT_CONFIG_GLOBAL": str(home / ".gitconfig"),
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for key in [k for k in env if k.startswith(("XDG_", "SCAN_"))]:
        env.pop(key)
    git = lambda *args, cwd=None: subprocess.run(["git", *args], cwd=cwd, env=env, check=True,
                                                capture_output=True, text=True).stdout.strip()
    origin, clone, other = tmp_path / "o.git", home / "projects" / "repo", tmp_path / "other"
    git("init", "-q", "--bare", "-b", "main", str(origin))
    git("clone", "-q", str(origin), str(clone))
    (clone / "a.md").write_text("a\n")
    git("add", "a.md", cwd=clone)
    git("commit", "-q", "-m", "a", cwd=clone)
    git("push", "-q", "origin", "HEAD:main", cwd=clone)
    git("clone", "-q", str(origin), str(other))
    (other / "b.md").write_text("b\n")
    git("add", "b.md", cwd=other)
    git("commit", "-q", "-m", "b", cwd=other)
    git("push", "-q", "origin", "HEAD:main", cwd=other)
    (clone / "c.md").write_text("c\n")
    git("add", "c.md", cwd=clone)
    git("commit", "-q", "-m", "c", cwd=clone)
    chip = Chip("repo", "here", 5, ("1 to pull",), True)
    argv = fix_argv(chip, "here")
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60)
    words, went = said(chip, "here", done.returncode, done.stdout + done.stderr)
    assert went, (words, done.stdout, done.stderr)
    log = git("log", "--format=%s", "main", cwd=str(origin))
    assert {"a", "b", "c"} <= set(log.splitlines()), log
