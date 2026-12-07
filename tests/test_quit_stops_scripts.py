"""Quitting or restarting palace while one of the folder's scripts runs
(`:sync`, `:scan`, or the scan palace runs itself when a work item changes)
stops the script and ends at once (work item 109). Run through the real
`App.run()`, in a process of its own: `run_test()` never waits for the
thread workers' executor, which is where palace hung."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest

DRIVER = r"""
import asyncio, json, os, sys, time
from pathlib import Path
import hill.app
from hill.app import PalaceApp

mode = sys.argv[1]
pidfile = Path(os.environ["PALACE_VAULT"]) / "pid"
reported = []
PalaceApp.report = lambda self, what: reported.append(what)
if mode == "scan":  # palace runs its own scan, as when a work item changed
    hill.app.rescan_sign = lambda root, state: ("changed",)
asked = {}

async def pilot(p):
    app = p.app
    await p.pause()
    if mode == "start":  # a palace started after one that quit or restarted
        asked["at"] = time.monotonic()
        app.exit()
        return
    if mode == "scan":
        notes = app.get_screen_notes()
        notes.run_worker(notes._rescan, thread=True, group="git", exit_on_error=False)
    else:
        app.run_script("sync")
    if mode == "garbled":
        runs = Path(os.environ["PALACE_VAULT"]) / "runs"
        while not runs.exists() or any(w.group == "sync" and not w.is_finished for w in app.workers):
            await asyncio.sleep(0.05)
        app.run_script("sync")
        for _ in range(60):
            if len(runs.read_text().splitlines()) == 2:
                break
            await asyncio.sleep(0.05)
        asked["at"] = time.monotonic()
        app.exit()
        return
    while not pidfile.exists():
        await asyncio.sleep(0.05)
    if mode == "twice":
        app.run_script("sync")
        await asyncio.sleep(0.3)
    asked["at"] = time.monotonic()
    if mode == "restart":
        app.restart(everything=True)
    elif mode == "restart-pending":
        app.pending = True
        app.restart()
    else:
        app.exit()

app = PalaceApp()
app.run(headless=True, auto_pilot=pilot)
print(json.dumps({"took": time.monotonic() - asked["at"], "code": app.return_code, "reported": reported}))
"""

QUIT = "sync stopped: palace quit, before it finished: some repos may not be pulled or pushed"
RESTARTED = "sync stopped: palace restarted, before it finished: some repos may not be pulled or pushed"
"""What palace says of a sync it stopped (work/174, Pierre's pick (b))."""

SCRIPT = "#!/bin/sh\necho ran >> \"$PALACE_VAULT/runs\"\nsleep 20 &\necho $! > \"$PALACE_VAULT/pid\"\nwait\n"


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def vault(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "projects" / "work").mkdir(parents=True)
    (vault / "Root.md").write_text("# Root\n")
    for name in ("sync", "scan"):
        (vault / name).write_text(SCRIPT)
        (vault / name).chmod(0o755)
    monkeypatch.setenv("PALACE_VAULT", str(vault))
    monkeypatch.setenv("MICRO_CONFIG_HOME", str(tmp_path / "micro"))
    monkeypatch.setenv("PALACE_CONFIG_HOME", str(tmp_path / "palace"))
    return vault


def run(vault, mode):
    (vault / "pid").unlink(missing_ok=True)  # a run's own, not the last run's
    try:
        done = subprocess.run([sys.executable, "-c", DRIVER, mode], capture_output=True, text=True, timeout=60)
    finally:
        pid = int((vault / "pid").read_text()) if (vault / "pid").exists() else None
        if pid is not None and alive(pid):
            os.kill(pid, signal.SIGKILL)
            pytest.fail(f"the script's child {pid} outlived palace")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("mode", ["quit", "scan"])
def test_quit_stops_a_running_script_at_once(vault, mode):
    result = run(vault, mode)
    assert result["took"] < 3
    assert result["reported"] == ([QUIT] if mode == "quit" else [])


@pytest.mark.parametrize("mode, code", [("restart", 76), ("restart-pending", 75)])
def test_restart_stops_a_running_sync_and_comes_back_with_its_code(vault, mode, code):
    result = run(vault, mode)
    assert result["took"] < 3
    assert result["code"] == code
    assert result["reported"] == [RESTARTED]


def test_after_restart_all_the_palace_that_starts_says_the_sync_stopped_once(vault):
    """`:restart all` ends hill-ops with palace, so the strip that heard of the
    stopped sync has gone: the palace that starts says it once (work/174). A
    plain restart keeps the strip, which said it already."""
    assert run(vault, "restart")["reported"] == [RESTARTED]
    assert run(vault, "start")["reported"] == [RESTARTED]
    assert run(vault, "start")["reported"] == []
    assert run(vault, "restart-pending")["reported"] == [RESTARTED]
    assert run(vault, "start")["reported"] == []


def test_a_second_sync_while_one_runs_starts_nothing(vault):
    started = time.monotonic()
    result = run(vault, "twice")
    assert result["took"] < 3 and time.monotonic() - started < 15
    assert result["reported"] == [QUIT]
    assert (vault / "runs").read_text() == "ran\n"


def test_a_sync_that_says_what_isnt_utf8_still_lets_the_next_one_run(vault):
    (vault / "sync").write_text("#!/bin/sh\necho ran >> \"$PALACE_VAULT/runs\"\nprintf '\\377'\n")
    run(vault, "garbled")
    assert (vault / "runs").read_text() == "ran\nran\n"
