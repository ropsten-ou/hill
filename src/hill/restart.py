"""Restarting palace's panes after a change to their code, each on its own
where it can, so the rest keeps running.

Each pane palace runs (palace's list, the preview) is a process of its
own and watches its own code (CodeWatch): the files of the modules it has
loaded that you may change, palace's and the packages installed editable,
not the standard library or installed packages. A pane whose code changed
has a restart pending, until `:restart` restarts it once it's idle.
Claude's pane is Claude Code, which restarts as you quit and resume it.

Inside hill-ops, palace runs under palace-loop (`loop`), which runs it again
when it exits with RESTART, so hill-ops, its strip and the side panes stay; a
side pane restarts itself in its own pane. RESTART_ALL ends the loop, and
hill-ops with it, for the `palace` command to start hill-ops again: for a change
to hill-ops's own code, which only that picks up. From a live checkout the
`palace` command starts it on the newest checkout, under the same rule as
palace-loop (run_proven), falling back to the hill-ops that ran before it,
and tells palace which checkout hill-ops runs (OPS), so palace can tell when
hill-ops's own code changed (hill-ops work/053). `current` stays palace's
record, proven only by palace running.

palace runs committed code (work/143): the shim starts it from a live
checkout of hill's and hill-ops's last commits (bin/live), never from
hill's working tree, so a session's half-done edit never reaches it. A
restart is pending there once a commit in either repo changes something
outside its `work/` and `tests/`, which no pane runs (work/148), and each
restart takes the newest checkout; palace-loop goes back to the last one
that ran (`current`) when a new one fails at start. A pane's command
names no checkout (pane_command), so hill-ops keeps a session's pane
across a restart. With PALACE_LIVE=tree the shim runs the tree, and all
this is as before.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

RESTART = 75
"""palace's exit status to be run again by palace-loop."""
RESTART_ALL = 76
"""palace's exit status to have hill-ops, and everything in it, started again."""
LOOP = "PALACE_LOOP"
"""Set while palace runs under palace-loop, to the loop's process id."""
CHECK_SECONDS = 2.0
"""How often a pane looks whether its code changed."""
OPS = "PALACE_HILL_OPS"
"""Set by the `palace` command to the live checkout hill-ops runs from, for
palace to tell when hill-ops's own code changed (CodeWatch.ops_changed)."""
FELL_BACK = "PALACE_FELL_BACK"
"""Set by the `palace` command, for the hill-ops it started in place of a new
one that failed at start, to why: palace-loop tells hill-ops's event log."""
TREE = "PALACE_TREE"
"""Set by the shim to hill's working tree when palace runs from a live checkout."""
START_SECONDS = 10.0
"""A palace that fails sooner than this after starting failed at start:
palace-loop runs the last checkout that ran instead."""


UNWATCHED = ("work", "tests")
"""The folders at the top of hill and hill-ops that no pane runs: a commit
that changes nothing else leaves no restart pending."""


def live_dir(python: str | None = None) -> Path | None:
    """The live checkout that `python` (this process's, by default) runs
    from: <checkout>/hill/.venv/bin/python, with bin/live's `ready` in it."""
    if not os.environ.get(TREE):
        return None
    parents = Path(python or sys.executable).parents
    if len(parents) < 4 or not (parents[3] / "ready").is_file():
        return None
    return parents[3]


def live_python() -> str:
    """The Python of the newest live checkout, which bin/live makes if it
    must: the running checkout's bin/live, on $PALACE_TREE's commits. Not
    from a live checkout, or bin/live failing, this process's Python."""
    if (here := live_dir()) is None:
        return sys.executable
    try:
        done = subprocess.run([str(here / "hill" / "bin" / "live")], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        return sys.executable
    folder = Path(done.stdout.strip())
    python = folder / "hill" / ".venv" / "bin" / "python"
    return str(python) if done.returncode == 0 and python.is_file() else sys.executable


def pane_command() -> list[str]:
    """How a pane of palace's starts, before its own arguments (`_claude`,
    `_preview`): from a live checkout, hill's shim as `palace`, which runs
    the newest checkout; else this process's Python. hill-ops starts a
    program again when its command line changes, so this names no
    checkout: a session's pane stays across a restart (work/148)."""
    if live_dir() is not None:
        return [str(Path(os.environ[TREE]) / "bin" / "shim"), "palace"]
    return [sys.executable, "-m", "hill"]


def _current() -> Path | None:
    """`current`, beside the live checkouts, when this process runs from one."""
    return here.parent / "current" if (here := live_dir()) is not None else None


def proven_python() -> str | None:
    """The Python of the last checkout palace ran from (`current`)."""
    if (link := _current()) is None:
        return None
    python = link.resolve() / "hill" / ".venv" / "bin" / "python"
    return str(python) if python.is_file() else None


def prove(python: str) -> None:
    """`python`'s checkout ran: `current` names it from now on."""
    if (link := _current()) is None or (folder := live_dir(python)) is None:
        return
    temp = link.with_name(f".current.{os.getpid()}")
    try:
        temp.unlink(missing_ok=True)
        temp.symlink_to(folder)
        os.replace(temp, link)
    except OSError:
        pass


def report(what: str, wait: float = 0.0) -> None:
    """Tell hill-ops's event log, from palace-loop, what went wrong; `wait`
    seconds for its strip, which serves the channel, as hill-ops starts."""
    from . import _report_to_hill

    _report_to_hill([what], wait)


def _commit(python: str) -> str:
    """A checkout's folder name, its commits' short names, for a report."""
    return folder.name if (folder := live_dir(python)) is not None else python


def own_files() -> dict[Path, float]:
    """The source files of the modules loaded in this process that are code
    you may change, with their modification times: not the standard
    library's, nor an installed package's (in site-packages)."""
    installed = {Path(p).resolve() for p in (sys.base_prefix, sys.prefix, sys.exec_prefix)}
    files: dict[Path, float] = {}
    for module in list(sys.modules.values()):
        name = getattr(module, "__file__", None)
        if not name or not name.endswith(".py"):
            continue
        path = Path(name).resolve()
        if "site-packages" in path.parts or any(path.is_relative_to(p) for p in installed):
            continue
        try:
            files[path] = path.stat().st_mtime
        except OSError:
            pass
    return files


class CodeWatch:
    """A pane's code as it started, to tell when it changed: from a live
    checkout (`live`), hill's and hill-ops's commits, against those of
    `tree` and the hill-ops beside it, less what no pane runs (UNWATCHED);
    otherwise the files it loaded (own_files)."""

    def __init__(self, live: Path | None = None, tree: Path | None = None, ops: Path | None = None) -> None:
        self.live = live if live is not None else live_dir()
        self.files = {} if self.live is not None else own_files()
        tree = tree or (Path(os.environ[TREE]) if os.environ.get(TREE) else None)
        self.repos = [tree, tree.parent / "hill-ops"] if self.live is not None and tree is not None else []
        try:
            self.commits = (self.live / "commits").read_text().split() if self.live is not None else []
        except OSError:
            self.commits = []
        self.logs: list[float | None] = []
        ops = ops if ops is not None else (Path(os.environ[OPS]) if os.environ.get(OPS) else None)
        try:
            self.ops_commit = (ops / "commits").read_text().split()[1] if ops is not None else ""
        except (OSError, IndexError):
            self.ops_commit = ""
        self.ops_log: float | None = None
        self.ops_seen = False

    def _log_times(self) -> list[float | None]:
        """When each repo's HEAD last moved, from its reflog's time: cheap to
        look at every CHECK_SECONDS, unlike running git."""
        times: list[float | None] = []
        for repo in self.repos:
            try:
                times.append((repo / ".git" / "logs" / "HEAD").stat().st_mtime)
            except OSError:
                times.append(None)
        return times

    def _differs(self, repo: Path, commit: str) -> bool:
        """Whether `repo`'s HEAD differs from `commit`, the one this pane
        runs, in something a pane runs: anything outside UNWATCHED. A
        comparison git can't make counts as a difference, so the chip
        shows rather than a change goes unseen."""
        try:
            done = subprocess.run(["git", "-C", str(repo), "diff", "--quiet", commit, "HEAD", "--", ".",
                                   *(f":(exclude){folder}" for folder in UNWATCHED)], capture_output=True)
        except OSError:
            return True
        return done.returncode != 0

    def heads(self) -> list[str]:
        """hill's and hill-ops's HEAD commits, from a live checkout: the pair
        a restart now would run (an idle restart is tried, or kept, once per
        pair; hill-ops work/053). "" for one git can't read."""
        found = []
        for repo in self.repos:
            try:
                found.append(subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                            capture_output=True, text=True).stdout.strip())
            except OSError:
                found.append("")
        return found

    def ops_changed(self) -> bool:
        """Whether hill-ops's HEAD differs from the commit of the hill-ops
        this pane runs in (OPS's checkout), outside UNWATCHED: a change
        only `:restart all` picks up, since a palace restarted onto a newer
        pair still runs in the hill-ops it started in (hill-ops work/053).
        False when not told which checkout that is."""
        if self.live is None or not self.ops_commit or len(self.repos) < 2:
            return False
        try:
            moved: float | None = (self.repos[1] / ".git" / "logs" / "HEAD").stat().st_mtime
        except OSError:
            moved = None
        if moved is None or moved != self.ops_log:
            self.ops_log, self.ops_seen = moved, self._differs(self.repos[1], self.ops_commit)
        return self.ops_seen

    def changed(self) -> bool:
        """Whether one of the files changed or went since the pane started;
        from a live checkout, whether either repo's HEAD differs from the
        commit the pane runs outside its work items and tests."""
        if self.live is not None:
            if (times := self._log_times()) == self.logs:
                return False
            if len(self.commits) != len(self.repos) or any(
                    self._differs(repo, commit) for repo, commit in zip(self.repos, self.commits)):
                return True
            self.logs = times
            return False
        for path, mtime in self.files.items():
            try:
                if path.stat().st_mtime != mtime:
                    return True
            except OSError:
                return True
        return False


def again(status: int) -> None:
    """After palace or a side pane exited to restart: under palace-loop,
    exit for it to run palace again; otherwise run the same command again,
    in this process."""
    if os.environ.get(LOOP) and status in (RESTART, RESTART_ALL):
        sys.exit(status)
    python = live_python()
    os.execv(python, [python, *sys.orig_argv[1:]])


def run_proven(what: str, python: str, run, proven: str | None, record: bool = True) -> int:
    """Run `what` from the checkout of `python` by `run(python, why)`, why
    None: one that failed within START_SECONDS, with a status other than 0,
    RESTART or RESTART_ALL, gives way to `proven`'s, run with `why` saying
    so. With `record`, a checkout that ran is proven (`current`). palace-loop's
    rule for palace; the `palace` command's for hill-ops, whose `proven` is
    the hill-ops that ran before and which records nothing (hill-ops work/053)."""
    started = time.monotonic()
    status = run(python, None)
    if status in (0, RESTART, RESTART_ALL) or time.monotonic() - started >= START_SECONDS:
        if record:
            prove(python)
    elif proven is not None and proven != python:
        status = run(proven, f"{what} on {_commit(python)} failed to start (status {status}): back on {_commit(proven)}")
        if record and status in (0, RESTART, RESTART_ALL):
            prove(proven)
    return status


def loop(args: list[str] | None = None) -> None:
    """`palace-loop [FOLDER]` (or `palace _loop [FOLDER]`, as hill-ops runs it):
    run palace, and again each time it exits with RESTART; any other status
    ends the loop with that status. Ctrl-C is palace's, not the loop's.

    From a live checkout each run takes the newest (live_python); one that
    ran past START_SECONDS, or restarted or quit, is proven (`current`).
    One that failed sooner is reported to hill-ops and the proven one runs
    in its place. A hill-ops that the `palace` command started in place of
    a new one (FELL_BACK) is said first, once."""
    for signum in (signal.SIGINT, signal.SIGQUIT):
        signal.signal(signum, lambda *_: None)
    env = {**os.environ, LOOP: str(os.getpid())}
    if told := env.pop(FELL_BACK, None):
        report(told, wait=5.0)
    rest = ["-m", "hill", *(sys.argv[1:] if args is None else args)]

    def run(python: str, why: str | None) -> int:
        if why:
            report(why)
        return subprocess.call([python, *rest], env=env)

    while True:
        status = run_proven("palace", live_python(), run, proven_python())
        if status != RESTART:
            sys.exit(status)
