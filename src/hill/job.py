"""What palace shows of a work item's dead job, and how it starts it
again (work item 122).

A job is named as ~/projects/scan names it in an item's `job:`:
`<host>:systemd:<unit>`, `<host>:pid:<file>` or `kaggle:<slug>`, host
a machine's name (HOST). Only a systemd job has lines to show and a way to
start: palace reads them on the job's host, itself when that's this
machine, else over ssh as ~/projects/sync reads the other machine. A pid job's
command isn't known, and a Kaggle job that died wants a fresh version,
never a retry, so those two show what the scan said and nothing more.

The command runs through `run`, which tests replace: nothing here
reaches a shell for a name that doesn't parse."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime

LINES = 20
"""The journal's lines shown, the last ones."""
SECONDS = 30
"""How long a read waits for the job's host; a start (and the host's scan
after it) gets four times that."""
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
UNIT = re.compile(r"[A-Za-z0-9@._:][A-Za-z0-9@._:-]*\Z")
"""What a unit's name may hold here: systemd's own characters, but `\\`,
and not a `-` first, which systemctl would read as an option."""
HOST = r"[A-Za-z0-9][A-Za-z0-9-]*"
"""A machine's name, as scan writes one: ssh takes it as its argument,
so it never starts with `-`, and holds nothing a shell would read."""
NAME = re.compile(rf"({HOST}):(systemd|pid):(.+)\Z")
MARK = "--- journal ---"
"""Between the unit's state and its journal, in what the host says."""
SCAN = "~/projects/scan >/dev/null 2>&1"
"""The job host's scan, after a start, so the 🤍 goes at once."""
KAGGLE = "https://www.kaggle.com/code/"


@dataclass(frozen=True)
class Job:
    """A job, as parse() reads its name: its host (None for Kaggle's), its
    kind (`systemd`, `pid` or `kaggle`) and what it names (the unit, the
    pid file, the slug)."""

    host: str | None
    kind: str
    target: str


def parse(name: object) -> Job | None:
    """The job a scan's `job.name` names; None for one that doesn't parse,
    and for a systemd unit with a character a shell would read."""
    if not isinstance(name, str):
        return None
    if name.startswith("kaggle:"):
        slug = name[len("kaggle:"):]
        return Job(None, "kaggle", slug) if slug else None
    if (m := NAME.match(name)) is None:
        return None
    host, kind, target = m.groups()
    if kind == "systemd" and not UNIT.match(target):
        return None
    return Job(host, kind, target)


def on_host(job: Job, here: str, script: str) -> list[str]:
    """The argv that runs `script` on the job's host: here, through sh;
    elsewhere, through ssh, whose login shell reads it."""
    return ["sh", "-c", script] if job.host == here else [*SSH, str(job.host), script]


def _triggers(unit: str) -> str:
    """Shell that puts `-u UNIT` and one `-u` per unit UNIT triggers (a
    timer's service, where why it failed is written) in "$@"."""
    return (f"set -- -u {unit}; for t in $(systemctl --user show -p Triggers --value {unit}); "
            'do set -- "$@" -u "$t"; done')


def why_argv(job: Job, here: str) -> list[str] | None:
    """The command that reads a systemd job's state and its journal's last
    LINES, with those of what it triggers; None for another kind."""
    if job.kind != "systemd":
        return None
    unit = shlex.quote(job.target)
    script = (f"systemctl --user show -p ActiveState,Result,UnitFileState,Triggers {unit}; echo '{MARK}'; "
              f"{_triggers(unit)}; journalctl --user -n {LINES} --no-pager -o short-iso \"$@\"")
    return on_host(job, here, script)


def start_argv(job: Job, here: str) -> list[str] | None:
    """The command that starts a systemd job again, its failed state (and
    that of what it triggers) cleared first, then says its state; on
    another host, that host's scan runs after a good start. Start, never
    enable: a unit that isn't enabled stops again at the next boot, and
    enabling is a change to make where the unit is written."""
    if job.kind != "systemd":
        return None
    unit = shlex.quote(job.target)
    script = (f"for t in {unit} $(systemctl --user show -p Triggers --value {unit}); "
              'do systemctl --user reset-failed "$t" 2>/dev/null; done; '
              f"systemctl --user start {unit} && "
              f"systemctl --user show -p ActiveState,Result,UnitFileState {unit}")
    if job.host != here:
        script += f" && {{ {SCAN}; true; }}"
    return on_host(job, here, script)


def run(argv: list[str], seconds: float, stop: threading.Event | None = None) -> tuple[int, str]:
    """Run `argv`: its exit status and what it said, output and errors
    together. It runs in a session of its own, without palace's terminal
    for its input, so that a prompt of ssh's can't take palace's keys, and
    past `seconds`, or once `stop` is set (palace quits or restarts), the
    whole group is stopped, as palace's scripts are (work item 109)."""
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=True)
    except OSError as e:
        return 127, e.strerror or str(e)
    deadline = time.monotonic() + seconds
    while True:
        try:
            said, _ = proc.communicate(timeout=0.2)
            return proc.returncode, said.strip()
        except subprocess.TimeoutExpired:
            pass
        if (stop is not None and stop.is_set()) or time.monotonic() > deadline:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                    proc.communicate(timeout=1.0)
                    break
                except (ProcessLookupError, PermissionError):
                    break
                except subprocess.TimeoutExpired:
                    continue
            return 124, "stopped" if stop is not None and stop.is_set() else f"no answer in {seconds:.0f}s"


def state_line(said: str) -> str:
    """The unit's state, from systemctl's `KEY=value` lines: *inactive,
    result failed*, and *disabled: it stops again at the next boot* for one
    not enabled."""
    p = dict(line.split("=", 1) for line in said.splitlines() if "=" in line)
    line = f"{p.get('ActiveState', '?')}, result {p.get('Result', '?')}"
    if (enabled := p.get("UnitFileState")) and enabled not in ("enabled", "static"):
        line += f" · {enabled}: it stops again at the next boot"
    return line


JOURNAL = re.compile(r"\d{4}-(\d\d-\d\d)T(\d\d:\d\d:\d\d)[+-]\d\d:?\d\d \S+ (.*)")


def _short(line: str) -> str:
    """A journal line without its year, zone and host: *11-11 00:35:46
    watch.sh[123]: ...*."""
    m = JOURNAL.fullmatch(line)
    return f"{m[1]} {m[2]} {m[3]}" if m else line


def read(job: Job, here: str, stop: threading.Event | None = None) -> dict:
    """What the job's host says of it: `state` (state_line) and the
    journal's `lines`, or the `error` the command gave."""
    argv = why_argv(job, here)
    if argv is None:
        return {"lines": []}
    code, said = run(argv, SECONDS, stop)
    state, mark, journal = said.partition(MARK)
    if not mark:
        return {"lines": [], "error": said.splitlines()[-1] if said else f"exit {code}"}
    return {"state": state_line(state), "lines": [_short(line) for line in journal.strip().splitlines()]}


def start(job: Job, here: str, stop: threading.Event | None = None) -> dict:
    """Start the job again on its host: `started` and its new `state`, or
    the `error` the command gave."""
    argv = start_argv(job, here)
    if argv is None:
        return {"error": "palace can't start this kind of job"}
    code, said = run(argv, SECONDS * 4, stop)
    if code:
        return {"error": said.splitlines()[-1] if said else f"exit {code}"}
    return {"started": datetime.now().strftime("%H:%M"), "state": state_line(said)}


def view(scanned: dict, here: str) -> dict:
    """What the preview shows of a job before its host is asked, from the
    scan's `job` (`name`, `detail`): its name, the scan's detail, whether
    there are lines to read and a way to start it (`reads`), and for a
    Kaggle job its kernel's page."""
    name = str(scanned.get("name") or "")
    shown = {"name": name, "detail": str(scanned.get("detail") or ""), "lines": [], "reads": False}
    job = parse(name)
    if job is None:
        shown["error"] = "palace doesn't read this job's name" if name else "the scan names no job"
    elif job.kind == "kaggle":
        shown["lines"] = [KAGGLE + job.target]
    elif job.kind == "systemd" and shown["detail"] != "no such unit":
        shown |= {"reads": True, "host": job.host, "said": f"reading {'here' if job.host == here else job.host}…"}
    return shown
