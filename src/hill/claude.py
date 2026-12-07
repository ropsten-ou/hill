"""Claude on the note: the real Claude Code (`claude`), in the pane on the
right of palace's preview, inside hill-ops. Each work item (a project's
`work/NNN-*.md`) has a session of its own, and so does each project for its
other notes. hill-ops runs a program for each (`palace _claude KEY CWD STATE
COMMAND...`, see `pane_spec`), shows the selected note's, and keeps the
others running out of sight, by name (hill-ops's `panes`); `panes.end` stops
one, as palace does once its item is done or dropped, and pushed.

The program first says which session it carries on: the one the item names
(`session:`, as a runner run or an earlier one left it), or the project's
last. It starts `claude` once you press Ret, with what you typed as your
first question, so selecting a note starts nothing. Once `claude` ends,
killed or not, its last screen stays, with a line under it: how it ended
and the item's `next:`; a key offers the session again (`ended`). A new
session gets an id palace picks (`--session-id`), written to the item before `claude`
starts, for `claude --resume`. On an item done or dropped, and pushed, it
offers none (`--done`): palace would wrap it at once. Nor on a mirror's notes
(`--mirror HOST`), a project worked on another machine only: a session here
would leave `session:` lines that sync then drops (work item 042). Nor
while the runner runs the item on this machine (`runner_on`): the item
names the run's session, and a second `claude` on it would write the
run's transcript too; once the run ends, it's offered (work item 071). On
a session a crash cut off mid-turn (cut_mid_turn), its first question asks it
to check what the turn left (CUT_OFF, work item 084). A session whose
prompt cache has gone cold, and whose context is big, isn't resumed: it
starts a new session, on the item's file for a work item, which costs a
tenth as much (`cache`, work item 049); a project's gets its handoff
from the SessionStart hook (work item 147). `r` resumes it all the same,
and `n` starts a new session at an offer that would resume.

Claude Code's hooks tell palace how each session stands (`hook`): a file
for each, in hill-ops's folder for the session (`_state_dir`), says its tmux pane, its
session, and whether Claude is answering, asks you something, or is idle.
palace reads them for the list's marks, and `:work` types into the pane.
"""

from __future__ import annotations

import codecs
import hashlib
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import termios
import time
import tty
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from mdvault import parse, set_fields

from .config import state_home
from .restart import pane_command

COMMAND = "claude"
"""Claude Code, found on the PATH; $PALACE_CLAUDE_AGENT names another, such
as the tests' stand-in."""
ITEM = re.compile(r"/work/(\d+)-[^/]+(?<!-sample)\.md$")
"""A work item's note, by its path: it has a session of its own. A sample
(`work/001-x-sample.md`) has its project's, as a plain note does."""
WORK = "go"
"""What palace's `:work` asks Claude on a work item: the item says the
rest (palace's README, What a work item is)."""
RULE_TYPED = ("Rule the timed Decide (auto-pick at {instant}: {option}) in Before with its option, as mine, "
              "by click in palace: tick it `- [x] Decided {day}: {option} (Pierre: \"by click in palace\"; "
              "recommended: {option})`, its question kept, then carry on.")
"""What a click on a timed Decide in the preview types into the item's own
idle session (App.rule_decide, work/179): your ruling, as a question of
yours, never WORK nor one of MARKS; fixed words first, so an option that
starts `/` or `!` doesn't begin the line."""
SELECT_FILE = "PALACE_SELECT"
"""Set in Claude's environment, to a file: a note's path written there
selects the note in palace's list."""
MOD = Path(__file__).with_name("mod")
"""hill's mod, which each session palace starts loads (`claude
--plugin-dir`): the item above the prompt, a guard on `git add -A` /
`commit -a`, and `/select` (docs/claude-pane.md)."""
KEY = "PALACE_CLAUDE_KEY"
"""Set in Claude's environment: which session it is (talk_key), for the hooks."""
HOOKS = ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "Notification", "SessionEnd")
"""The Claude Code hooks palace listens to."""
PROMPT_SECONDS = 180
"""How long Claude Code lets the UserPromptSubmit hook run: a "go" typed
into a live session claims the item there (_typed_go), whose git runs up
to go.GIT_SECONDS per command (fetch, commit, push, a fetch again when
the push loses)."""
STATES = {"SessionStart": "idle", "UserPromptSubmit": "answering", "PostToolUse": "answering", "Stop": "idle"}
"""How a session stands after each hook; a Notification that asks you
something (ASKS) makes it "asks"."""
ASKS = ("permission_prompt", "elicitation_dialog")
"""The notifications in which Claude asks you something."""
TASK_ENDS = ("completed", "failed", "killed", "stopped")
"""The statuses of a task in a Stop's `background_tasks` that say it has
ended; any other, known or not, counts as live (hosts_work)."""
TASK_NOTIFICATION = "<task-notification>"
"""How the prompt of a turn that a background task's end started begins:
not a question of yours."""
WRITE_BACK = ("[palace: idle] Write this item back before your cache goes cold: progress and decisions "
              "into its Notes, the next step into next:, what it waits on; commit it, and stop.")
"""What palace types into an idle session on a `doing` item that hasn't
written it back (wants_write_back). Its first words mark it, so that the
hook doesn't take it for a question of yours."""
WRITE_BACK_MARK = "[palace: idle]"
PAUSE = ("[palace: pause] The desk is pausing, and palace parks this session: write this item back, "
         "progress and decisions into its Notes, the next step into next:, what it waits on; commit it, and stop.")
"""What `:pause` types into an idle session on a `doing` item that hasn't
written it back (needs_write_back)."""
PAUSE_CUT = ("[palace: pause] The desk is pausing, so your last turn was stopped before it ended. "
             "Check git status, note in this item's Notes what was left half done, write the item back "
             "(the next step into next:, what it waits on), commit it, and stop.")
"""What `:pause` types into a session it stopped while it answered, once
you said to (Palace → Pause asks after)."""
MARKS = (WRITE_BACK_MARK, "[palace: pause]")
"""The first words of what palace types into a session: the hook takes
those prompts for palace's, not for questions of yours."""
CUT_OFF = ("[palace: cut off] The last turn here was cut off before it ended (a crash, or hill-ops ended): "
           "check git status, and the work item if there is one, for what it left half done, then carry on.")
"""The first question of a session resumed after a crash cut its turn off
(cut_mid_turn), before what you type. Not one of MARKS: it starts a turn
of work, as a question of yours does."""
WRITE_BACK_AFTER = 20 * 60
"""How long a session is idle before palace asks for the write-back, in
seconds: well inside the cache's hour, which the turn renews."""
SMALL = 60_000
"""A cold session with fewer tokens in its context than this still
resumes: re-sending it costs about what a new start does."""
RESUME = "r"
"""Typed alone at a cold session's prompt: resume it all the same. At any
other offer it's dropped, never sent to Claude as a question."""
NEW = "n"
"""Typed alone at an offer that would resume: start a new session instead,
on the item's file for a work item (carry_on), the mirror of RESUME
(work/147). Where a new session starts anyway it's dropped, as RESUME is."""
RUNNER_JOB = re.compile(r"^(\w+):(systemd|pid):(\S*item-runner\S*)$")
"""A work item's `job:` while `~/projects/runner` runs it: its host, and the
unit it runs in or its pid file (the runner's job_name)."""


def command() -> list[str]:
    """Claude's command line: $PALACE_CLAUDE_AGENT, else claude."""
    return shlex.split(os.environ.get("PALACE_CLAUDE_AGENT") or COMMAND)


def talk_key(note: dict[str, Any]) -> str:
    """Which session a note has: a work item's own (its path), else its
    project's (its folder)."""
    path = str(note.get("path") or "")
    return path if ITEM.search(path) else str(note.get("cwd") or "")


def key_name(key: str) -> str:
    """A session's name: its item's project and number, or its project."""
    if m := ITEM.search(key):
        return f"{Path(key).parents[1].name} {m[1]}"
    return Path(key).name or key


def _agent_name(key: str) -> str:
    """The name `claude --name` gives a session, which other sessions'
    `ListAgents` show and `SendMessage` addresses: `<project>/<NNN>` for an
    item, `<project>/desk` for its other notes, whose session is the
    project's desk (work/141). A resume keeps it."""
    if m := ITEM.search(key):
        return f"{Path(key).parents[1].name}/{m[1]}"
    return f"{Path(key).name}/desk" if Path(key).name else key


def pane_name(key: str) -> str:
    """The name hill-ops knows a session's program by, and shows: an item's
    whole file name, since two items can share a number, and hill-ops stops
    a program for one of the same name with another command line (work
    item 078)."""
    if ITEM.search(key):
        return f"Claude on {Path(key).parents[1].name} {Path(key).stem}"
    return f"Claude on {key_name(key)}"


def pane_spec(key: str, cwd: str, done: bool = False, mirror: str | None = None) -> dict[str, Any]:
    """The program for a session's pane, as hill-ops runs it. Its environment is
    hill-ops's, not palace's, so palace's state folder and Claude's command go
    on its command line; `done` (`--done`) for an item done or dropped, and pushed,
    `mirror` (`--mirror HOST`) for a project worked on that machine only.
    Nothing that changes while its session runs goes there: hill-ops starts
    a program again when its command line changes, so it starts with
    pane_command(), which names no live checkout (work/148)."""
    flags = ["--done"] if done else ["--mirror", mirror] if mirror else []
    argv = [*pane_command(), "_claude", key, cwd, str(state_home()), *flags, *command()]
    return {"name": pane_name(key), "argv": argv, "cwd": cwd}


# -- sessions --

SESSION_LINE = re.compile(r"(?m)^session:.*$")


def item_session(path: str) -> str | None:
    """The session a work item names in its frontmatter (`session:`)."""
    try:
        text = Path(path).read_text()
    except OSError:
        return None
    if not text.startswith("---\n") or (end := text.find("\n---", 4)) < 0:
        return None
    m = SESSION_LINE.search(text[:end])
    value = m[0].partition(":")[2].strip().strip("'\"") if m else ""
    return value or None


def _live_sessions() -> dict[str, dict]:
    """The Claude sessions running on this machine, by id, whoever started
    them (desk work/206): Claude Code's `<pid>.json` in its
    sessions folder whose pid lives, each as {id, name, status}, status
    "idle" or "busy". A pid that lives but started after the file says
    (its `procStart`, where /proc tells) is another program's. A file that
    doesn't read is skipped."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    found: dict[str, dict] = {}
    for path in base.joinpath("sessions").glob("*.json"):
        entry = _read_json(path)
        session, pid = entry.get("sessionId"), entry.get("pid")
        if not isinstance(session, str) or not session or not isinstance(pid, int) or pid <= 0:
            continue
        try:
            os.kill(pid, 0)
        except PermissionError:
            pass  # someone else's: alive all the same
        except OSError:
            continue
        start = entry.get("procStart")
        try:
            if start is not None and Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19] != str(start):
                continue
        except (OSError, IndexError):
            pass  # no /proc (macOS): the pid alone
        found[session] = {"id": session, "name": str(entry.get("name") or ""), "status": str(entry.get("status") or ""),
                          "cwd": str(entry.get("cwd") or ""), "pid": pid}
    return found


def _held_by(key: str, own: set[str] | frozenset[str] = frozenset(),
             live: dict[str, dict] | None = None) -> dict | None:
    """The live session (_live_sessions) a work item's `session:` names,
    when it isn't one of `own` (palace's, or the one asking): a desk
    session, or one a terminal runs, which palace must neither resume nor
    give a go over; else None."""
    session = item_session(key) if ITEM.search(key) else None
    if session is None or session in own:
        return None
    return (_live_sessions() if live is None else live).get(session)


def _holder(held: dict) -> str:
    """How palace names a session that holds an item: `session d786e806
    (its name)`."""
    return f"session {held['id'][:8]}" + (f" ({held['name']})" if held.get("name") else "")


def _write_item_session(path: str, session: str) -> None:
    """Name `session` in a work item's frontmatter, for the next conversation
    on it and for `claude --resume`; nothing else in the file changes."""
    try:
        text = Path(path).read_text()
    except OSError:
        return
    if not text.startswith("---\n"):
        return
    _write_text(Path(path), set_fields(text, {"session": session}))


def _projects_file() -> Path:
    """Each project's last session, by its folder, for its notes that aren't
    work items. It outlives hill-ops, and every palace shares it, as they share
    the items' `session:`."""
    return state_home() / "claude" / "sessions.json"


def session_of(key: str) -> str | None:
    """The session `key` carries on: the item's `session:`, or the project's last."""
    if ITEM.search(key):
        return item_session(key)
    value = _read_json(_projects_file()).get(key)
    return value if isinstance(value, str) and value else None


def write_session(key: str, session: str) -> None:
    """Keep `session` as the one `key` carries on."""
    if ITEM.search(key):
        _write_item_session(key, session)
        return
    sessions = _read_json(_projects_file())
    sessions[key] = session
    _write_text(_projects_file(), json.dumps(sessions, indent=1))


def _desk_notes_file() -> Path:
    """The note each project's session was started on, by its folder, with
    that session, for its white STAR (desk_note)."""
    return state_home() / "claude" / "desk-notes.json"


def desk_note(key: str, session: str) -> str | None:
    """The note `session`, on the project `key`, was started on; None when
    palace didn't see it start, or it's another session's."""
    entry = _read_json(_desk_notes_file()).get(key)
    if isinstance(entry, dict) and entry.get("session") == session and isinstance(entry.get("note"), str):
        return entry["note"]
    return None


def keep_desk_note(key: str, session: str, note: str) -> None:
    """Keep `note` as the one `session`, on the project `key`, was started on.
    It stays as long as the session does: a new one (`n` at the offer, a
    cold start, /clear) takes the note selected when it starts."""
    notes = _read_json(_desk_notes_file())
    notes[key] = {"session": session, "note": note}
    _write_text(_desk_notes_file(), json.dumps(notes, indent=1))


def transcript(cwd: str, session: str) -> Path:
    """Where Claude Code keeps a session started in `cwd`: its project's
    folder is the path with each character but letters and digits as -."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return base / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{session}.jsonl"


def cache(path: Path) -> tuple[float, float, int]:
    """How a session's prompt cache stands, from its transcript's last
    reply: when it was last used, how long it lives (1 hour, or 5 minutes
    when the reply wrote only to the 5-minute cache, as in overage), and the
    tokens in the context then. A transcript with no reply gives its mtime,
    an hour and 0."""
    try:
        with path.open("rb") as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - 1_000_000))
            lines = f.read().decode(errors="replace").splitlines()
        stamp = path.stat().st_mtime
    except OSError:
        return 0.0, 3600.0, 0
    for line in reversed(lines):
        if '"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
            usage = entry["message"]["usage"]
            at = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        made = usage.get("cache_creation") or {}
        life = 300.0 if made.get("ephemeral_5m_input_tokens") and not made.get("ephemeral_1h_input_tokens") else 3600.0
        tokens = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        return at, life, tokens
    return stamp, 3600.0, 0


_colds: dict[Path, tuple[float, tuple[float, float]]] = {}
"""cold_at's last reading of each transcript, by its mtime."""


def cold_at(entry: dict) -> tuple[float, float] | None:
    """When the session whose state file is `entry` has its prompt cache go
    cold, and how long that cache lives: from its transcript's last reply
    (cache), read again only once the transcript changes; else an hour
    after its state began. None when neither is known."""
    session, cwd = entry.get("session"), entry.get("cwd") or entry.get("key")
    if session and cwd:
        path = transcript(str(cwd), str(session))
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        if mtime is not None:
            if (seen := _colds.get(path)) is None or seen[0] != mtime:
                at, life, tokens = cache(path)
                _colds[path] = seen = mtime, ((at + life, life) if tokens else (0.0, 0.0))
            if seen[1][1]:
                return seen[1]
    since = entry.get("since")
    return (float(since) + 3600.0, 3600.0) if isinstance(since, (int, float)) else None


def carry_on(key: str, cwd: str) -> str:
    """A new session's first question on a work item whose old session went
    cold: carry it on from its file, with its `next:`."""
    try:
        fields, _ = parse(Path(key).read_text())
    except (OSError, ValueError):
        fields = {}
    path = os.path.relpath(key, cwd)
    step = str(fields.get("next") or "").strip()
    return f"Carry on {path} from its file" + (f"; next: {step}" if step else ".")


def _runs_on(args: str, key: str) -> bool:
    """Whether a process's command line, as ps joins it, is the program
    hill-ops runs for `key`'s session (pane_spec): an interpreter, then `-m
    hill _claude KEY` and its folder. Not one that only mentions it, such as
    an editor on the item, a grep, or `bash -c` and `claude -p` with that
    line in their words, since programs_on's are offered to be stopped. An
    interpreter whose path holds a space isn't seen: a program missed only
    goes unsaid."""
    return re.match(rf"\S+ -m hill _claude {re.escape(key)} ", args) is not None


def _processes() -> list[tuple[int, int, int, str, str]]:
    """Each process on this machine: its pid, its parent's, its process
    group, its state (Z for one ended and not yet reaped) and its command
    line; none if ps fails."""
    try:
        out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=,ppid=,pgid=,stat=,args="],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(part.isdigit() for part in parts[:3]):
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3], parts[4]))
    return rows


def programs_on(keys: list[str]) -> dict[str, list[tuple[int, int]]]:
    """The programs, other than this one, that run on the sessions of
    `keys`, by key, as (pid, process group): one a `kill -9` of hill-ops
    left in its tmux server, out of reach, say, or another hill-ops's. A
    second `claude` on the session would write into it too."""
    found: dict[str, list[tuple[int, int]]] = {}
    for pid, _, group, state, args in _processes():
        if pid != os.getpid() and not state.startswith("Z"):
            for key in keys:
                if _runs_on(args, key):
                    found.setdefault(key, []).append((pid, group))
    return found


def _stop(programs: list[tuple[int, int]]) -> bool:
    """Stop `programs` (programs_on) and their `claude`: each one's process
    group (a tmux pane's) and what runs under it, never this program's own
    group. SIGTERM, then SIGKILL for what's left after a few seconds; True
    once all have gone."""
    rows = _processes()
    targets = {pid for pid, _ in programs}
    targets |= {pid for pid, _, group, _, _ in rows for _, own in programs if group == own != os.getpgrp()}
    while True:  # what runs under them, in a group of its own too
        more = {pid for pid, parent, _, _, _ in rows if parent in targets} - targets
        if not more:
            break
        targets |= more
    targets.discard(os.getpid())

    def left() -> set[int]:
        return {pid for pid, _, _, state, _ in _processes() if pid in targets and not state.startswith("Z")}

    for signum in (signal.SIGTERM, signal.SIGKILL):
        for pid in left():
            try:
                os.kill(pid, signum)
            except (ProcessLookupError, PermissionError):
                pass
        deadline = time.time() + 3
        while left() and time.time() < deadline:
            time.sleep(0.1)
        if not left():
            return True
    return False


def _old_ends(key: str, cwd: str, programs: list[tuple[int, int]], cut: bool) -> bool:
    """Say the session's old program still runs (programs_on) and start
    nothing beside it: `stop` and Ret stops it, and its `claude`; Ret alone
    looks again. True once it has gone, False for Ctrl-d."""
    print(f"\033[1mClaude on {key_name(key)}\033[0m  \033[2m{_home(cwd)}\033[0m\n")
    print(f"Its old program still runs (pid {programs[0][0]}), out of hill-ops's reach: a kill -9 of hill-ops")
    print("left it in its tmux server, say, or another hill-ops runs it. A second claude would write into")
    print("the same session, so it starts none beside it.")
    if cut:
        print("It was cut off mid-turn, so its claude may be answering still: stopping it ends that turn.")
    print("\033[2mstop and Ret stops it, and its claude; Ret looks again; Ctrl-d closes.\033[0m\n")
    try:
        while True:
            typed = _line().strip()
            if typed == "stop" and _stop(programs_on([key]).get(key, [])):
                print("Stopped it.\n")
                return True
            if not programs_on([key]).get(key):
                print("It has gone.\n")
                return True
            print("It still does." if typed != "stop" else "It didn't stop, nor its claude.")
    except (EOFError, KeyboardInterrupt):
        return False


def runner_on(key: str) -> str | None:
    """The session of the runner run on the work item `key`, "" if it names
    none, while one is alive on this machine: its `job:` names the runner's
    unit, active, or its pid file, whose pid lives. None otherwise, also for
    another machine's run, whose transcript isn't here to share."""
    if not ITEM.search(key):
        return None
    try:
        fields, _ = parse(Path(key).read_text())
    except (OSError, ValueError):
        return None
    m = RUNNER_JOB.match(str(fields.get("job") or "").strip())
    if not m or m[1] != _machine():
        return None
    if m[2] == "systemd":
        try:
            alive = subprocess.run(["systemctl", "--user", "is-active", "--quiet", m[3]]).returncode == 0
        except OSError:
            alive = False
    else:
        try:
            pid = int(Path(m[3]).expanduser().read_text().split()[0])
        except (OSError, ValueError, IndexError):
            pid = 0
        try:
            alive = pid > 0 and os.kill(pid, 0) is None
        except PermissionError:
            alive = True  # someone else's: alive all the same
        except OSError:
            alive = False
    return (item_session(key) or "") if alive else None


def _machine() -> str:
    """This machine, as `job:` names it: mac on macOS, else the host's short
    name, as scan's machine names both of yours."""
    return "mac" if sys.platform == "darwin" else socket.gethostname().split(".")[0]


# -- how each session stands --

def _state_dir() -> Path:
    """Where the sessions of this hill-ops stand: in hill-ops's folder for the
    session ($HILL_RUN), which ends with hill and its panes, so that two
    palaces, each in its own hill-ops, never take each other's sessions or
    selections; outside hill-ops, in palace's state folder."""
    if run := os.environ.get("HILL_RUN"):
        return Path(run) / "palace-claude"
    return state_home() / "claude"


def state_file(key: str) -> Path:
    """The file that says how `key`'s session stands."""
    return _state_dir() / f"{hashlib.sha1(key.encode()).hexdigest()[:16]}.json"


def select_file(key: str) -> Path:
    """$PALACE_SELECT for `key`'s session."""
    return state_file(key).with_suffix(".select")


def command_file(key: str) -> Path:
    """Where the band in `key`'s session writes a palace command line, a
    click on one of its marks (hill work/159). Not exported: the mod finds
    it beside $PALACE_SELECT, so Claude doesn't write one by mistake."""
    return state_file(key).with_suffix(".command")


ASKABLE = ("set-status", "select")
"""The commands palace runs from a band's command file (band_line), each on the
session's own item: what a click in the band does, and nothing else. `select`
selects the item (hill work/166)."""


def band_line(key: str) -> str | None:
    """The command line the band in `key`'s session wrote, once."""
    path = command_file(key)
    try:
        lines = path.read_text().strip().splitlines()
    except OSError:
        return None
    path.unlink(missing_ok=True)
    return lines[0].strip() if lines and lines[0].strip() else None


def read_states() -> dict[str, dict]:
    """How each session stands, by its key: its tmux `pane` and the `pid`
    running there, its `cwd`, its `session`, when the pane `launched`
    `claude` (until it ends) and when `claude` `started` on it (its hook),
    and its `state` ("answering",
    "asks", "idle", or None until `claude` starts), and `since`, when that
    state began (`at` is the last event's); `asked`, when you last asked
    it something, and `wrote_back`, when palace last asked for the
    write-back (WRITE_BACK)."""
    states = {}
    for path in sorted(_state_dir().glob("*.json")):
        entry = _read_json(path)
        if isinstance(entry.get("key"), str) and path == state_file(entry["key"]):
            states[entry["key"]] = entry
    return states


def state_of(key: str) -> dict:
    """How `key`'s session stands, as read_states gives each; {} for none."""
    return _read_json(state_file(key))


def shown() -> tuple[str, str] | None:
    """The session palace last showed in Claude's pane, and its folder, so
    that palace shows it again after a restart, which hill-ops kept running."""
    entry = _read_json(_state_dir() / "shown.json")
    key, cwd = entry.get("key"), entry.get("cwd")
    return (key, cwd) if isinstance(key, str) and isinstance(cwd, str) else None


def keep_shown(key: str | None, cwd: str | None) -> None:
    """Keep the session shown in Claude's pane, or none."""
    path = _state_dir() / "shown.json"
    if key is None or cwd is None:
        path.unlink(missing_ok=True)
    else:
        _write_text(path, json.dumps({"key": key, "cwd": cwd}))


def forget(key: str) -> None:
    """Forget how `key`'s session stood: it was stopped."""
    state_file(key).unlink(missing_ok=True)
    select_file(key).unlink(missing_ok=True)
    command_file(key).unlink(missing_ok=True)


def selected(key: str, cwd: str) -> str | None:
    """A note's path that `key`'s Claude wrote to $PALACE_SELECT, once:
    relative, it's from `cwd`, the project Claude runs in."""
    path = select_file(key)
    try:
        lines = path.read_text().strip().splitlines()
    except OSError:
        return None
    path.unlink(missing_ok=True)
    if not lines or not lines[0].strip():
        return None
    return str(Path(cwd) / Path(lines[0].strip()).expanduser())


def hook() -> None:
    """`palace _hook`, as Claude Code runs it for each of HOOKS, with the
    event on stdin: keep how the session stands in its file. Only in a
    session palace started ($PALACE_CLAUDE_KEY), and silent, since what a
    SessionStart hook prints goes to Claude."""
    key = os.environ.get(KEY)
    if not key:
        return
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(event, dict):
        return
    name = event.get("hook_event_name")
    if name == "SessionEnd":
        # The pane goes on, and offers the session again (run_pane); palace
        # takes a session whose state is None as one that isn't running, and
        # parks one you ended on an item with a next step (`ended`, why).
        if (entry := _read_json(state_file(key))):
            entry["state"] = None
            entry["ended"] = str(event.get("reason") or "other")
            entry.pop("launched", None)
            entry.pop("background", None)
            entry.pop("crons", None)
            _write_text(state_file(key), json.dumps(entry))
        return
    path = state_file(key)
    entry = _read_json(path) or {"key": key}
    entry["pane"] = os.environ.get("TMUX_PANE") or entry.get("pane")
    session = event.get("session_id")
    if isinstance(session, str) and session:
        if name == "SessionStart":
            entry["started"] = time.time()  # for the note a project's session starts on (desk_note)
            entry.pop("ended", None)
        entry["session"] = session
    state = STATES.get(str(name))
    if name == "Notification" and event.get("notification_type") in ASKS:
        state = "asks"
    if name == "UserPromptSubmit":
        prompt = event.get("prompt")
        if (go := _typed_go(key, prompt, session if isinstance(session, str) else None)) is not None:
            given, said = go
            if not given:
                print(json.dumps({"decision": "block", "reason": said}))  # Claude never sees the go
                return
            print(json.dumps({"systemMessage": said}))  # shown in the session; the go goes on to Claude (work/145)
        if isinstance(session, str) and session and session != session_of(key):
            # Named at its first question, not at its start (work/168): a session started and
            # left, or a /clear with nothing after it, keeps the item's last session.
            write_session(key, session)
        mine = isinstance(prompt, str) and prompt.startswith(MARKS)
        if not (isinstance(prompt, str) and prompt.lstrip().startswith(TASK_NOTIFICATION)):
            entry["wrote_back" if mine else "asked"] = time.time()
    if name == "Stop":
        _keep_hosted(entry, event)
    if state is not None and state != entry.get("state"):
        entry["since"] = time.time()  # when the state began, for the list's timer
    if state is not None:
        entry["state"] = state
    entry["at"] = time.time()
    _write_text(path, json.dumps(entry))


def _keep_hosted(entry: dict, event: dict) -> None:
    """Keep in a session's `entry` the work it hosts, as its Stop says:
    `background`, its live `background_tasks` (a shell, an Agent, a
    Workflow), and `crons`, its recurring `session_crons`. A Stop without
    them, from an older Claude Code, takes them out: unknown, not none."""
    tasks, crons = event.get("background_tasks"), event.get("session_crons")
    live = [task for task in tasks if isinstance(task, dict) and task.get("status") not in TASK_ENDS] \
        if isinstance(tasks, list) else []
    recurring = [cron for cron in crons if isinstance(cron, dict) and cron.get("recurring")] \
        if isinstance(crons, list) else []
    for field, kept in (("background", live), ("crons", recurring)):
        if kept:
            entry[field] = kept
        else:
            entry.pop(field, None)


def hosts_work(entry: dict) -> bool:
    """Whether a session, as read_states gives its `entry`, hosts work that
    dies with it, as its last Stop said: a live background task or a
    recurring cron. palace doesn't park such a session (docs/claude-pane.md)."""
    return entry.get("state") is not None and bool(entry.get("background") or entry.get("crons"))


def wants_write_back(entry: dict, committed: float | None, now: float | None = None) -> bool:
    """Whether a session on a `doing` item wants palace to ask for the
    write-back, as read_states gives its `entry`: idle WRITE_BACK_AFTER
    since your last question, not asked for one since, and its item not
    committed since (`committed`, the time of its last commit, or None)."""
    now = time.time() if now is None else now
    since = entry.get("since")
    if entry.get("state") != "idle" or not isinstance(since, (int, float)) or now - since < WRITE_BACK_AFTER:
        return False
    return needs_write_back(entry, committed)


def needs_write_back(entry: dict, committed: float | None) -> bool:
    """Whether a session's item has work in it not written back, as
    read_states gives its `entry`: you asked it something, palace hasn't
    asked for the write-back since, and its item wasn't committed since
    (`committed`, the time of its last commit, or None)."""
    asked, wrote_back = entry.get("asked"), entry.get("wrote_back")
    if not isinstance(asked, (int, float)):
        return False
    if isinstance(wrote_back, (int, float)) and wrote_back >= asked:
        return False
    return committed is None or committed < asked


def pause_step(entry: dict, doing: bool, committed: float | None, typed: float | None,
               hosted: bool = True) -> str:
    """What `:pause` does next with a session, as read_states gives its
    `entry`: "wait" while it answers or asks you something, or hosts work
    (hosts_work) unless you said to stop it (`hosted` False), or until the
    write-back palace typed into it at `typed` has ended; "write" when it's
    idle on a `doing` item (`doing`) that needs the write-back
    (needs_write_back); else "park"."""
    state, since = entry.get("state"), entry.get("since")
    if state != "idle" or hosted and hosts_work(entry):
        return "wait"
    if typed is not None:
        return "park" if isinstance(since, (int, float)) and since > typed else "wait"
    return "write" if doing and needs_write_back(entry, committed) else "park"


# -- the record --

def _record_file() -> Path | None:
    """The record of this hill-ops's sessions, in palace's state folder, so
    that it outlives hill-ops: one file for each of hill-ops's instances
    ($HILL_INSTANCE), so that two palaces never write each other's. None
    outside hill-ops, where there are no sessions."""
    instance = os.environ.get("HILL_INSTANCE")
    return state_home() / "claude" / "record" / f"{Path(instance).name}.json" if instance else None


def read_record() -> dict[str, dict]:
    """The record of this hill-ops's sessions, by key: those live when it
    was written, with their `session`, `cwd`, `state` and `since`, and
    those `:pause` parked, with `paused` (when), `written` (whether their
    item was written back, None for a project's) and `asking` (parked while
    it asked you something), and those a crash cut off, with `cut` (when
    palace found them), and the `state` they were last in and `since`, when
    that state began."""
    path = _record_file()
    record = _read_json(path) if path is not None else {}
    return {key: entry for key, entry in record.items() if isinstance(entry, dict)}


def cut_mid_turn(key: str) -> bool:
    """Whether the record says a crash cut `key`'s session off while it
    answered or asked you something. The session's program reads it as it
    starts, so its command line stays the same (pane_spec)."""
    entry = read_record().get(key, {})
    return bool(entry.get("cut")) and entry.get("state") in ("answering", "asks")


def write_record(record: dict[str, dict]) -> None:
    """Keep the record of this hill-ops's sessions (read_record)."""
    if (path := _record_file()) is not None:
        _write_text(path, json.dumps(record, indent=1))


def _hook_python() -> str:
    """The Python that runs the hooks: from a live checkout (work/143), the
    one `current` names, which pruning never takes, so a session's hooks
    outlive the checkout that started it; else palace's own."""
    from .restart import live_dir

    if (here := live_dir()) is not None:
        python = here.parent / "current" / "hill" / ".venv" / "bin" / "python"
        if python.is_file():
            return str(python)
    return sys.executable


def _settings() -> Path:
    """The settings palace gives Claude (`claude --settings`), over your
    own: its hooks, the fullscreen mode, in which Claude watches the
    mouse, so that hill-ops gives its pane the focus as the mouse rests there,
    and the auto theme, dark or light from its pane's background, which
    hill-ops sets from palace's theme and tmux reports as it changes."""
    hook_command = f"{shlex.quote(_hook_python())} -m hill _hook"
    settings = {"hooks": {name: [{"hooks": [{"type": "command", "command": hook_command,
                                             **({"timeout": PROMPT_SECONDS} if name == "UserPromptSubmit" else {})}]}]
                          for name in HOOKS},
                "tui": "fullscreen", "theme": "auto"}
    path = _state_dir() / "settings.json"
    _write_text(path, json.dumps(settings, indent=1))
    return path


# -- the program in the pane --

def run_pane(key: str, cwd: str, state: str, claude: list[str], done: bool = False, mirror: str | None = None) -> int:
    """`palace _claude KEY CWD STATE [--done | --mirror HOST] COMMAND...`, as
    hill-ops runs it: say which session it carries on, then, once you press
    Ret, run `claude` on it, with what you typed as your first question.
    Once `claude` ends, killed or not, its last screen stays, with a line
    under it (ended); a key clears it and the session is offered again.
    On an item done or dropped, and pushed (`done`) it starts nothing, since palace would
    wrap the session at once: it says how to carry the item on, until Ctrl-d.
    Nor on a mirror's notes (`mirror`, the machine its project is worked on):
    it says where to work on it instead. Nor while the runner is on the item
    (runner_on), checked before each offer and at its Ret: it says so until
    the run ends, then offers the session. On a session a crash cut off
    mid-turn (cut_mid_turn), the first start asks it to check what the turn
    left (CUT_OFF)."""
    os.environ["PALACE_STATE_HOME"] = state
    os.environ[KEY] = key
    os.environ[SELECT_FILE] = str(select_file(key))
    pane = os.environ.get("TMUX_PANE")
    entry = {"key": key, "cwd": cwd, "pane": pane, "pid": _pane_pid(pane), "state": None, "at": time.time()}
    _write_text(state_file(key), json.dumps(entry))  # palace knows its pane before Claude starts
    if done or mirror:
        print(f"\033[1mClaude on {key_name(key)}\033[0m  \033[2m{_home(cwd)}\033[0m\n")
        if done:
            print("It's done or dropped, and pushed, so palace wraps its session.")
            print("To carry it on, reopen it (status: doing); for something new, file an item.")
        else:
            print(f"Its project is worked on {mirror}: this copy is a mirror, kept in step by sync,")
            print(f"so palace starts no session here. To work on it, ssh {mirror}.")
        print("\033[2mCtrl-d closes.\033[0m\n")
        try:
            while True:
                _line()
        except (EOFError, KeyboardInterrupt):
            forget(key)
            return 0
    cut = cut_mid_turn(key)
    while True:
        if (run := runner_on(key)) is not None and not _runner_ends(key, cwd, run):
            forget(key)
            return 0
        if (old := programs_on([key]).get(key)) and not _old_ends(key, cwd, old, cut):
            forget(key)
            return 0
        if (held := _held_by(key)) is not None and not _held_ends(key, cwd, held):
            forget(key)
            return 0
        argv = _offer(key, cwd, claude, cut)
        if argv is None:
            forget(key)
            return 0
        if not argv:
            continue  # the runner started on it while the offer waited
        cut = False  # checked once; offered again, it carries on as any session
        entry = state_of(key) or {"key": key, "cwd": cwd, "pane": pane, "state": None}
        entry["launched"] = time.time()  # palace keeps it, before its hooks say how it stands
        for flag in ("--session-id", "--resume"):
            if flag in argv:  # palace's own session, known before its hooks and its item's session:
                entry["session"] = argv[argv.index(flag) + 1]
        _write_text(state_file(key), json.dumps(entry))
        try:
            status = _call(argv, cwd)
        except OSError as e:
            forget(key)
            print(f"Can't start {argv[0]}: {e.strerror}", file=sys.stderr)
            return 1
        if (entry := state_of(key)):
            entry["state"] = None  # its SessionEnd hook didn't run if it was killed
            entry.pop("launched", None)
            _write_text(state_file(key), json.dumps(entry))
        if not ended(key, status):
            forget(key)
            return 0


def _runner_ends(key: str, cwd: str, run: str) -> bool:
    """Say the runner is on the item and start nothing: its run has a
    session of its own, which a second `claude` would write into too. Ret
    looks again; True once the run has ended, False for Ctrl-d."""
    print(f"\033[1mClaude on {key_name(key)}\033[0m  \033[2m{_home(cwd)}\033[0m\n")
    print(f"The runner is on it{f', session {run[:8]}' if run else ''}: palace starts no session until it ends.")
    print("\033[2mRet looks again; Ctrl-d closes.\033[0m\n")
    try:
        while True:
            _line()
            if runner_on(key) is None:
                print()
                return True
            print("It still is.")
    except (EOFError, KeyboardInterrupt):
        return False


def _held_ends(key: str, cwd: str, held: dict) -> bool:
    """Say a session palace didn't open is live on the item (_held_by: a
    desk session, a terminal's) and start nothing: resuming it would put a
    second `claude` on its transcript, and a new one a second session on
    the item (desk work/206). Ret looks again; True once it has
    gone, False for Ctrl-d."""
    print(f"\033[1mClaude on {key_name(key)}\033[0m  \033[2m{_home(cwd)}\033[0m\n")
    print(f"{_held_said(held)}: palace starts no session beside it.")
    print("Carry it on there, or end it there and this pane offers it.")
    print("\033[2mRet looks again; Ctrl-d closes.\033[0m\n")
    try:
        while True:
            _line()
            if (held := _held_by(key)) is None:
                print()
                return True
            print(f"{_held_said(held, still=True)}.")
    except (EOFError, KeyboardInterrupt):
        return False


def _held_said(held: dict, still: bool = False) -> str:
    """What palace says of an item a live session holds (_held_by), the
    pane and every go alike: `Session d786e806 (its name) holds it, live
    on this machine (at work, in ~/projects/x, pid 123)`; at each Ret in
    the pane, `still holds it`, all of it again (Pierre, 2026-11-19: a bare
    "It still is." said too little)."""
    name = _holder(held)
    state = {"busy": "at work", "idle": "idle"}.get(held.get("status") or "", held.get("status") or "")
    detail = ", ".join(x for x in (state, f"in {_home(held['cwd'])}" if held.get("cwd") else "",
                                   f"pid {held['pid']}" if held.get("pid") else "") if x)
    return (f"{name[0].upper()}{name[1:]} {'still ' if still else ''}holds it, live on this machine"
            + (f" ({detail})" if detail else ""))


def _offer(key: str, cwd: str, claude: list[str], cut: bool = False) -> list[str] | None:
    """Say which session the pane carries on and wait for Ret: `claude`'s
    command line on it, with what you typed as the first question, after
    CUT_OFF when a crash `cut` its turn off, None for Ctrl-d, or [] to
    offer again: the runner started on the item meanwhile, or the item
    waits for your go and it wasn't given here (_go_given)."""
    session = session_of(key)
    resume = session is not None and transcript(cwd, session).exists()
    print(f"\033[1mClaude on {key_name(key)}\033[0m  \033[2m{_home(cwd)}\033[0m\n")
    cold = False
    if resume:
        assert session is not None
        at, life, tokens = cache(transcript(cwd, session))
        size = f"{round(tokens / 1000)}k tokens"
        if time.time() < at + life:
            print(f"It carries on session {session[:8]}, of {_when(at)}: its cache is warm until {_when(at + life)}.")
        elif tokens < SMALL:
            print(f"It carries on session {session[:8]}, of {_when(at)}: cold since {_when(at + life)}, {size}.")
        else:
            cold = True
            anew = "it starts a new session on the item's file" if ITEM.search(key) else "it starts a new session"
            print(f"Session {session[:8]} went cold at {_when(at + life)}, with {size}: {anew}.")
    else:
        print("It starts a new session.")
    if cut:
        print("Its last turn was cut off (a crash, or hill-ops ended): it first checks what the turn left.")
    if cold:
        print(f"\033[2mType a question and Ret, or Ret alone; {RESUME} and Ret resumes {session[:8]} instead; "
              "Ctrl-d closes.\033[0m\n")
    elif resume:
        print(f"\033[2mType a question and Ret, or Ret alone; {NEW} and Ret starts a new session instead; "
              "Ctrl-d closes.\033[0m\n")
    else:
        print("\033[2mType a question and Ret, or Ret alone; Ctrl-d closes.\033[0m\n")
    try:
        first = _line("✦ ").strip()
    except (EOFError, KeyboardInterrupt):
        return None
    if runner_on(key) is not None or _held_by(key) is not None:
        print()
        return []
    if not _go_given(key, first):
        print()
        return []
    again, anew = first == RESUME, first == NEW
    if again or anew:
        first = ""  # never Claude's: typed at the other offers too, out of habit
    if (cold and not again) or (anew and resume):
        resume = False
        if ITEM.search(key):  # a desk's handoff is the SessionStart hook's
            first = f"{carry_on(key, cwd)}\n\n{first}" if first else carry_on(key, cwd)
    if cut:
        first = f"{CUT_OFF}\n\n{first}" if first else CUT_OFF
    if not resume:
        session = str(uuid.uuid4())  # the item names it at its first question, from the hook (work/168)
    assert session is not None
    return [*claude, "--name", _agent_name(key), "--settings", str(_settings()), "--plugin-dir", str(MOD),
            *(["--resume", session] if resume else ["--session-id", session]), *([first] if first else [])]


def _awaits_go(path: Path) -> tuple[str, bool] | None:
    """Whether the work item at `path` waits on your go, as palace's
    go_awaits reads it: ready, running or waiting, and the scan says it's
    yours (its "due", which is *go* or *due⏳*); its status, and whether
    its go is this machine's (the scan's `where`), else None. The folder
    the scan's paths start from is the item's (_folder), not palace's: the
    pane runs in hill-ops's environment. An item the
    scan doesn't list waits on you if it reads ready with no `go:` and no
    `loop:`, so a missing scan claims rather than lets two machines start
    it. Read at Ret, so an item :go or :work just claimed reads doing."""
    try:
        meta = parse(path.read_text(errors="replace"))[0]
    except (OSError, ValueError):
        return None
    status = str(meta.get("status") or "")
    if status not in ("ready", "running", "waiting"):
        return None
    from .app import _work_scan, read_work_scan, read_work_turns  # palace's reading of the scan, only for an item
    state, root, file = _work_scan(), _folder(path), path.resolve()
    turn = read_work_turns(root, state).get(file)
    if turn is None and file not in read_work_scan(root, state):
        waits = status == "ready" and not meta.get("go") and "loop" not in meta
    else:
        waits = read_work_scan(root, state).get(file) == "due"
    return (status, _homed_here(turn)) if waits else None


def _open_item(path: Path) -> tuple[str, bool] | None:
    """Whether the work item at `path` reads open, with no `go:` and no
    `loop:`, which a typed "go" claims as one waiting on your go (work/134:
    one, open, was built on both machines): ("open",
    whether it's homed here), else None. Read at Ret, as _awaits_go."""
    try:
        meta = parse(path.read_text(errors="replace"))[0]
    except (OSError, ValueError):
        return None
    if meta.get("status") != "open" or meta.get("go") or "loop" in meta:
        return None
    from .app import _work_scan, read_work_turns
    return "open", _homed_here(read_work_turns(_folder(path), _work_scan()).get(path.resolve()))


def _homed_here(turn: dict | None) -> bool:
    """Whether an item's go is this machine's: the scan's `where` for it,
    and here where the scan names none."""
    from .go import this_host
    return not (turn or {}).get("where") or turn["where"] == this_host()


def _go_given(key: str, first: str) -> bool:
    """Whether the session may start, on what you typed first (work/123):
    on an item waiting on your go (_awaits_go), "go" alone claims it as
    palace's :go does (go.claim: fetched first, committed and pushed),
    and starts nothing where the other machine gave its go first or the
    claim can't be made; any other question starts it unclaimed, after a
    fetch that says when the other machine gave its go, and waits for Ret
    (Ctrl-d offers the session again). On an open item (_open_item), "go"
    claims it the same way, and a question starts it at once, as on any
    other item (work/134). Any other item: True."""
    if not ITEM.search(key):
        return True
    gone = first.strip().casefold() == WORK
    awaits = _awaits_go(Path(key)) or (_open_item(Path(key)) if gone else None)
    if awaits is None:
        return True
    from .go import session_waits, taken_there
    status, here = awaits
    path, waits = Path(key), session_waits(status)
    if not gone:
        print("It waits for your go, and this starts it unclaimed: checking origin first (Ctrl-C waits)…")
        with _uninterrupted(STILL_CHECKING):
            taken = taken_there(path, waits)
        if not taken:
            return True
        print("The other machine gave it its go: a session here may do its work twice.")
        print("\033[2mRet starts it all the same; Ctrl-d doesn't.\033[0m")
        try:
            _line()
        except (EOFError, KeyboardInterrupt):
            return False
        return True
    print(f"{'It is open' if status == 'open' else 'It waits for your go'}: claiming it (a fetch first; Ctrl-C waits)…")
    _keep(key, True)  # palace ends a pane not launched when the cursor moves on: not while it claims
    with _uninterrupted():
        given, said = _claim_go(key, status, here)
    if not given:
        _keep(key, False)
    if said:
        print(said)
    return given


def _claim_go(key: str, status: str, here: bool, own: frozenset[str] = frozenset()) -> tuple[bool, str]:
    """Claim the item at `key`, which read `status` waiting on your go and
    whether its go is this machine's (`here`), as palace's :go does
    (go.claim), with its row in goes/: whether its go is given, and what to
    say: why not, or that it's claimed, pushed or kept here (work/145).
    For the offer's go (_go_given) and one typed into a live session
    (_typed_go), whose
    session is `own`. Nothing is claimed while another live session holds
    the item (_held_by, desk work/206)."""
    if (held := _held_by(key, own)) is not None:
        return False, f"{_held_said(held)}: no go given, nor a second session started."
    from .go import claim, claim_message, record_go, session_waits, this_host
    path, host = Path(key), this_host()
    try:
        done = claim(path, {"status": "doing", "since": date.today()}, session_waits(status),
                     claim_message(path.stem, host, runner=False), homed_here=here)
    except Exception as e:  # the go not given: said, nothing started
        return False, f"Can't give it its go: {e}"
    if done.outcome == "taken":
        return False, "Not started: the other machine gave its go first; left alone."
    if done.outcome == "refused":
        return False, f"It's homed on the other machine and its go can't be pushed ({done.why}): not given."
    if done.outcome == "failed":
        return False, f"Can't give it its go: {done.why}"
    root = _folder(path)
    if (root / "scan").is_file():
        try:
            record_go(root, path.resolve().relative_to(root.resolve()).as_posix(), "single", host)
        except (OSError, ValueError):
            pass  # a go outside the folder: no row, as record_go skips one
    if done.outcome == "local":
        return True, f"Claimed here, not pushed ({done.why}): ./sync --pull pushes it."
    return True, "Claimed: doing, pushed."


def _typed_go(key: str, prompt: object, session: str | None = None) -> tuple[bool, str] | None:
    """Claim the item a live session is on when you type "go" alone into it,
    or the mod's next-step button sends it, as the offer's go does (work/135:
    a go is a go, whichever way it was given): whether its go is given and
    what to say (_claim_go), the session's one line on its claim (work/145)
    or why the prompt is blocked (the other machine gave it first, say);
    None where no go was typed or none is awaited. Any other prompt, and
    an item not waiting on your go (one :work claimed reads doing), cost
    no fetch: the prompt's text is read first, then the item's
    frontmatter. `session` is the one typed into:
    another live session that holds the item blocks the go (_claim_go)."""
    if not (isinstance(prompt, str) and prompt.strip().casefold() == WORK and ITEM.search(key)):
        return None
    awaits = _awaits_go(Path(key)) or _open_item(Path(key))
    if awaits is None:
        return None
    return _claim_go(key, *awaits, own=frozenset({session} if session else ()))


def _folder(path: Path) -> Path:
    """The folder a work item's project is in (`<folder>/<project>/work/
    <item>`), where ~/projects's scan and goes/ are."""
    parents = path.resolve().parents
    return parents[min(2, len(parents) - 1)]


def _keep(key: str, on: bool) -> None:
    """Mark the pane `launched` (on) or not, as run_pane does once Claude
    starts: palace keeps a launched pane when another note is selected."""
    if not (entry := state_of(key)):
        return
    if on:
        entry["launched"] = time.time()
    else:
        entry.pop("launched", None)
    _write_text(state_file(key), json.dumps(entry))


STILL_CLAIMING = "Still claiming: it can't be left half made"
STILL_CHECKING = "Still checking origin: it can't be cut short"


class _uninterrupted:
    """Ctrl-C and Ctrl-\\ answered with `said` while a go's git runs, which
    never gets them: go.py starts its git in a session of its own, outside
    the terminal's group, so a claim isn't cut off half made (work/172)."""

    def __init__(self, said: str = STILL_CLAIMING) -> None:
        self.said = said

    def __enter__(self) -> None:
        self.saved = {signum: signal.signal(signum, lambda *_: print(self.said, flush=True))
                      for signum in (signal.SIGINT, signal.SIGQUIT)}

    def __exit__(self, *exc: object) -> None:
        for signum, handler in self.saved.items():
            signal.signal(signum, handler)


def _call(argv: list[str], cwd: str) -> int:
    """Run `claude` in this pane and return how it ended, as
    subprocess.Popen's returncode: negative for a signal. Ctrl-C and
    Ctrl-\\ are for it: a handler, unlike SIG_IGN, isn't passed on to it.
    The terminal's settings come back as they were."""
    try:
        saved = termios.tcgetattr(0)
    except termios.error:
        saved = None
    handlers = {signum: signal.signal(signum, lambda *_: None) for signum in (signal.SIGINT, signal.SIGQUIT)}
    try:
        return subprocess.call(argv, cwd=cwd)
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)
        if saved is not None:
            termios.tcsetattr(0, termios.TCSANOW, saved)


RESET = ("\033[?25h\033[?1000l\033[?1002l\033[?1003l\033[?1006l\033[?1004l\033[?2004l"
         "\033[?1l\033>\033[<u\033[>4;0m\033[0m\033[r")
"""What a killed `claude` may have left on: the cursor hidden, the mouse,
the focus and pastes reported, the keys sent as a program asks; and colours
and a scroll region. The screen itself stays."""
CLEAR = "\033[?1049l\033[H\033[2J\033[3J"
"""Back to the main screen, if `claude` left its own up, and cleared."""
MOUSE_ON, MOUSE_OFF = "\033[?1000h\033[?1006h", "\033[?1000l\033[?1006l"
"""The mouse's clicks reported, as text, while the pane's own screens wait:
hill-ops's relay takes the focus as the mouse moves over a pane only while
its program uses the mouse. The screens drop the clicks."""
CLICK = re.compile(rb"\x1b\[<[\d;]*[Mm]")
"""A mouse report."""
ESCAPE = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|O.|.)?", re.S)
"""A key's escape sequence (an arrow's, say), or a mouse report."""
ESCAPE_CUT = re.compile(rb"\x1b\[[0-?]*[ -/]*$")
"""The start of one, cut off at the end of a read."""


def _line(prompt: str = "") -> str:
    """input(), on the pane's own screens: it asks for the mouse while it
    waits, and reads the keys itself, since a click's report would land in
    what you type. Ret ends the line, Backspace and Ctrl-u edit it; Ctrl-d
    on an empty line is EOFError and Ctrl-c KeyboardInterrupt, as for
    input(); other keys' sequences are dropped."""
    if not os.isatty(0):
        return input(prompt)
    saved = termios.tcgetattr(0)
    decode = codecs.getincrementaldecoder("utf-8")("replace").decode
    typed, cut = "", b""
    try:
        tty.setcbreak(0)  # key by key, not echoed; Ctrl-c still interrupts
        _out(prompt + MOUSE_ON)  # after it, so a key that comes once it shows is read as one
        while True:
            data = cut + os.read(0, 1024)
            if data == cut:
                raise EOFError
            cut = b""
            if found := ESCAPE_CUT.search(data):
                data, cut = data[:found.start()], data[found.start():]
            for char in decode(ESCAPE.sub(b"", data)):
                if char in "\r\n":
                    _out("\r\n")
                    return typed
                if char == "\x04" and not typed:
                    raise EOFError
                if char in "\x7f\b" and typed:
                    typed = typed[:-1]
                    _out("\b \b")
                elif char == "\x15":
                    _out("\b \b" * len(typed))
                    typed = ""
                elif char.isprintable():
                    typed += char
                    _out(char)
    finally:
        _out(MOUSE_OFF)
        termios.tcsetattr(0, termios.TCSANOW, saved)


def _out(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def how_ended(returncode: int) -> str:
    """How a program ended, from its returncode: "exit 0", "exit 1", or the
    signal that killed it, such as "killed (SIGKILL)"."""
    if returncode >= 0:
        return f"exit {returncode}"
    try:
        name = signal.Signals(-returncode).name
    except ValueError:
        name = f"signal {-returncode}"
    return f"killed ({name})"


def next_step(key: str) -> str:
    """The `next:` of `key`'s item, unless it's done or dropped: what a
    session ended there leaves to do. "" for none, and for a project's."""
    if not ITEM.search(key):
        return ""
    try:
        fields, _ = parse(Path(key).read_text())
    except (OSError, ValueError):
        return ""
    step = str(fields.get("next") or "").strip()
    return step if fields.get("status") not in ("done", "dropped") else ""


def ended(key: str, returncode: int) -> bool:
    """`claude` ended: under its last screen, say how, and the item's
    `next:` unless it's done, then wait for a key, and clear the screen.
    Whether a key came (else the terminal has gone)."""
    line = f"\033[7m Claude ended: {how_ended(returncode)} \033[0m"
    if step := next_step(key):
        line += f" next: {step}"
    sys.stdout.write(f"{RESET}\033[999;1H\r\n{line}  \033[2ma key carries on\033[0m")
    sys.stdout.flush()
    if not os.isatty(0):
        came = sys.stdin.readline() != ""
    else:
        termios.tcflush(0, termios.TCIFLUSH)  # what tmux sent before claude ended
        saved = termios.tcgetattr(0)
        try:
            tty.setraw(0)
            _out(MOUSE_ON)
            while (data := os.read(0, 64)) and not CLICK.sub(b"", data):
                pass  # a click is no key
            came = data != b""
        finally:
            _out(MOUSE_OFF)
            termios.tcsetattr(0, termios.TCSANOW, saved)
    sys.stdout.write(CLEAR)
    sys.stdout.flush()
    return came


def _pane_pid(pane: str | None) -> int:
    """The pid tmux gives `pane`, which palace checks to know the program
    still runs there: hill-ops's relay, which runs this program beside palace;
    this program's own outside tmux, or if tmux doesn't say."""
    if pane:
        try:
            done = subprocess.run(["tmux", "display", "-p", "-t", pane, "#{pane_pid}"],
                                  capture_output=True, text=True, timeout=2)
            if done.stdout.strip().isdigit():
                return int(done.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    return os.getpid()


def _home(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def _when(stamp: float) -> str:
    """When, as 16:03 today, else as Tue 30 Sep 16:03."""
    at = datetime.fromtimestamp(stamp)
    return f"{at:%H:%M} today" if at.date() == datetime.now().date() else f"{at:%a %d %b %H:%M}"


# -- files --

def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_text(path: Path, text: str) -> None:
    """Write a file whole, so a reader never sees half of it."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_name(f".{path.name}.{os.getpid()}")
        new.write_text(text)
        new.replace(path)
    except OSError:
        pass
