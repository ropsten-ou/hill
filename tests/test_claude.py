"""Claude's pane on its own: the program hill-ops runs for each session, which
becomes `claude` once you press Ret (here a stand-in, fake_claude.py), and
the hooks that say how each session stands."""

import io
import json
import os
import pty
import select
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import hill.go
from hill import claude
from hill.go import this_host
from hill.config import state_home

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture
def item(tmp_path):
    work = tmp_path / "vault" / "projects" / "work"
    work.mkdir(parents=True)
    path = work / "001-ask.md"
    path.write_text("---\nstatus: doing  # kept\nsince: 2026-10-06\n---\n# Ask\n")
    return path


def pane(key, cwd, typed, tmp_path, done=False, mirror=None, kill=None):
    """Run a session's program as hill-ops would, typing `typed`; what it showed,
    and what the stand-in for claude was started with, if it was. `kill`
    names the signal it kills itself with, else it exits."""
    log = tmp_path / "claude.json"
    log.unlink(missing_ok=True)
    env = {**os.environ, "FAKE_CLAUDE_LOG": str(log), "TMUX_PANE": "%5", **({"FAKE_CLAUDE_SIGNAL": kill} if kill else {})}
    argv = [sys.executable, "-m", "hill", "_claude", str(key), str(cwd), str(state_home()),
            *(["--done"] if done else []), *(["--mirror", mirror] if mirror else []), sys.executable, str(FAKE)]
    done = subprocess.run(argv, input=typed, capture_output=True, text=True, env=env, timeout=30)
    return done.stdout, json.loads(log.read_text()) if log.exists() else None


def test_a_sessions_program_waits_for_ret_then_becomes_claude_on_a_new_session(item, tmp_path):
    cwd = item.parents[1]
    before = item.read_text()
    shown, started = pane(item, cwd, "what now\n", tmp_path)
    assert "Claude on projects 001" in shown and "It starts a new session." in shown
    session = started["argv"][7]
    assert len(session) == 36  # an id palace picked
    # The item names it only once the session asks something, from its hook (work/168): a
    # session started and left changes nothing, and keeps the item's last session.
    assert item.read_text() == before and claude.item_session(str(item)) is None
    assert started["state"]["session"] == session  # palace knows its own session before any hook
    settings = str(state_home() / "claude" / "settings.json")
    # Named for other sessions' ListAgents and SendMessage: project and item.
    assert started["argv"] == ["--name", "projects/001", "--settings", settings, "--plugin-dir", str(claude.MOD),
                               "--session-id", session, "what now"]
    assert started["cwd"] == str(cwd)
    assert started["env"] == {"PALACE_CLAUDE_KEY": str(item), "PALACE_SELECT": str(claude.select_file(str(item))),
                              "PALACE_STATE_HOME": str(state_home())}
    given = json.loads(Path(settings).read_text())
    assert given["tui"] == "fullscreen"  # Claude watches the mouse, so hill-ops gives its pane the focus
    assert given["theme"] == "auto"  # dark or light from its pane's background, which follows palace's theme
    hooks = given["hooks"]
    assert sorted(hooks) == sorted(claude.HOOKS)
    assert hooks["Stop"][0]["hooks"][0]["command"].endswith("-m hill _hook")
    # palace knows its pane before Claude starts.
    assert started["state"]["pane"] == "%5" and started["state"]["state"] is None


def test_once_claude_ends_its_last_screen_stays_with_how_and_the_next_step(item, tmp_path):
    item.write_text(item.read_text().replace("since:", "next: write the docs\nsince:"))
    # Killed, its screen stays, with a line under it, until a key; then the
    # session is offered again, in the same pane.
    shown, started = pane(item, item.parents[1], "\n\n", tmp_path, kill="SIGKILL")
    assert started is not None
    line = shown.split("It starts a new session.")[1]
    assert "Claude ended: killed (SIGKILL)" in line and "next: write the docs" in line
    assert "\033[?1049l" in line  # the key clears it
    assert "Claude on projects 001" in shown.split(claude.CLEAR)[1]  # offered again
    # One that exits says its status; an item done has no next step to give.
    item.write_text(item.read_text().replace("status: doing", "status: done"))
    shown, _ = pane(item, item.parents[1], "\n", tmp_path)
    assert "Claude ended: exit 0" in shown and "next:" not in shown
    assert not claude.state_file(str(item)).exists()  # the terminal gone, the pane closed


def test_the_panes_own_screens_ask_for_the_mouse_so_hill_ops_follows_it(item, tmp_path):
    # hill-ops's relay takes the focus as the mouse moves over a pane only while
    # its program uses the mouse: the offer and the ended line ask for it, and
    # drop the clicks they get.
    from hill_ops.relay import Filter

    log = tmp_path / "claude.json"
    env = {**os.environ, "FAKE_CLAUDE_LOG": str(log), "TMUX_PANE": "%5"}
    argv = [sys.executable, "-m", "hill", "_claude", str(item), str(item.parents[1]), str(state_home()),
            sys.executable, str(FAKE)]
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(argv[0], argv, env)
    relay, shown = Filter(), bytearray()

    def until(text, wait=20.0, since=0):
        end = time.monotonic() + wait
        while text not in shown[since:] and time.monotonic() < end:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                relay.wrote(data)
                shown.extend(data)
        return text in shown[since:]

    click = b"\x1b[<0;10;5M\x1b[<0;10;5m"
    waited = (0, 0)
    try:
        assert until("✦ ".encode()) and relay.asking  # the offer
        os.write(fd, b"what" + click + b" now\r")
        assert until(b"a key carries on")
        assert json.loads(log.read_text())["argv"][-1] == "what now"  # the click isn't in it
        assert until(b"\x1b[?1000h", since=shown.rindex(b"a key carries on")) and relay.asking  # the ended line
        start = len(shown)
        os.write(fd, click)
        assert not until(claude.CLEAR.encode(), 0.5, start)  # a click is no key
        os.write(fd, b"x")
        assert until(claude.CLEAR.encode(), since=start) and until("✦ ".encode(), since=start)  # offered again
        os.write(fd, b"\x04")  # Ctrl-d closes
        end = time.monotonic() + 10
        while (waited := os.waitpid(pid, os.WNOHANG)) == (0, 0) and time.monotonic() < end:
            until(b"\0", 0.1)  # drain what it writes meanwhile
        assert waited[0] == pid and waited[1] == 0
    finally:
        if waited[0] != pid:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
        os.close(fd)


def test_how_a_program_ended():
    assert claude.how_ended(0) == "exit 0" and claude.how_ended(2) == "exit 2"
    assert claude.how_ended(-9) == "killed (SIGKILL)" and claude.how_ended(-15) == "killed (SIGTERM)"


def test_it_carries_on_the_session_the_item_names_if_claude_has_it(item, tmp_path):
    cwd = item.parents[1]
    item.write_text(item.read_text().replace("since:", "session: s1\nsince:"))
    shown, started = pane(item, cwd, "\n", tmp_path)
    assert "It starts a new session." in shown  # Claude Code doesn't have s1
    assert started["argv"][6] == "--session-id" and started["argv"][7] != "s1"
    assert claude.item_session(str(item)) == "s1"  # until the new session asks something (work/168)
    transcript = claude.transcript(str(cwd), "s1")
    assert transcript.parent.name == str(cwd).replace("/", "-").replace("_", "-").replace(".", "-")
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    shown, started = pane(item, cwd, "\n", tmp_path)
    assert "It carries on session s1" in shown
    assert started["argv"][6:] == ["--resume", "s1"]  # Ret alone: no first question
    assert claude.item_session(str(item)) == "s1"


def reply(transcript, ago, tokens, life="1h"):
    """A transcript whose last reply was `ago` seconds back, with `tokens` in
    its context, written to the cache of `life`."""
    from datetime import datetime, timezone
    at = datetime.fromtimestamp(time.time() - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    made = {"ephemeral_1h_input_tokens": 100 if life == "1h" else 0, "ephemeral_5m_input_tokens": 100 if life == "5m" else 0}
    usage = {"input_tokens": 2, "cache_creation_input_tokens": 100, "cache_read_input_tokens": tokens - 102,
             "cache_creation": made}
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(json.dumps({"type": "user", "timestamp": at}) + "\n"
                          + json.dumps({"type": "assistant", "timestamp": at, "message": {"usage": usage}}) + "\n"
                          + json.dumps({"type": "last-prompt"}) + "\n")


@pytest.mark.parametrize("ago, tokens, life, resumes", [
    (30 * 60, 280_000, "1h", True),    # warm
    (90 * 60, 280_000, "1h", False),   # cold and big: a new session on the item
    (90 * 60, 40_000, "1h", True),     # cold but small
    (10 * 60, 280_000, "5m", False),   # in overage the cache lives 5 minutes
])
def test_a_cold_session_starts_anew_on_the_items_file(item, tmp_path, ago, tokens, life, resumes):
    cwd = item.parents[1]
    item.write_text(item.read_text().replace("since:", "session: s1\nnext: 'write the tests'\nsince:"))
    reply(claude.transcript(str(cwd), "s1"), ago, tokens, life)
    assert claude.cache(claude.transcript(str(cwd), "s1"))[1:] == (300.0 if life == "5m" else 3600.0, tokens)
    shown, started = pane(item, cwd, "and the docs\n", tmp_path)
    if resumes:
        assert "It carries on session s1" in shown and ("warm until" in shown or "cold since" in shown)
        assert started["argv"][6:] == ["--resume", "s1", "and the docs"]
        return
    assert "Session s1 went cold at" in shown and "280k tokens" in shown and "new session on the item" in shown
    session = started["argv"][7]
    assert session != "s1" and claude.item_session(str(item)) == "s1"
    assert started["argv"][6:] == ["--session-id", session, "Carry on work/001-ask.md from its file; "
                                   "next: write the tests\n\nand the docs"]
    # r resumes it all the same.
    _, started = pane(item, cwd, "r\n", tmp_path)
    assert started["argv"][6:] == ["--resume", "s1"]


@pytest.mark.parametrize("ago", [30 * 60, None])  # warm; no session yet
def test_r_alone_is_never_sent_to_claude(item, tmp_path, ago):
    # Typed out of habit from a cold session's offer, it once reached Claude
    # as the first question on a warm one.
    cwd = item.parents[1]
    if ago is not None:
        item.write_text(item.read_text().replace("since:", "session: s1\nsince:"))
        reply(claude.transcript(str(cwd), "s1"), ago, 280_000)
    _, started = pane(item, cwd, "r\n", tmp_path)
    assert claude.RESUME not in started["argv"]
    if ago is not None:
        assert started["argv"][6:] == ["--resume", "s1"]


@pytest.mark.parametrize("state", ["answering", "asks", "idle"])
def test_a_session_cut_off_mid_turn_first_checks_what_the_turn_left(item, tmp_path, monkeypatch, state):
    cwd = item.parents[1]
    item.write_text(item.read_text().replace("since:", "session: s1\nnext: 'write the tests'\nsince:"))
    reply(claude.transcript(str(cwd), "s1"), 30 * 60, 280_000)
    # The program reads the record of its hill-ops's instance, as palace
    # wrote it on finding the session cut off; its command line is as ever.
    monkeypatch.setenv("HILL_INSTANCE", str(tmp_path / "instances" / "one"))
    claude.write_record({str(item): {"session": "s1", "cwd": str(cwd), "cut": 1.0, "state": state, "since": 1.0}})
    shown, started = pane(item, cwd, "and the docs\n", tmp_path)
    if state == "idle":  # its turn had ended: it carries on as any session
        assert "cut off" not in shown and started["argv"][6:] == ["--resume", "s1", "and the docs"]
        return
    assert "Its last turn was cut off" in shown
    assert started["argv"][6:] == ["--resume", "s1", f"{claude.CUT_OFF}\n\nand the docs"]
    # Ret alone: the check alone. Not one of palace's own prompts to the hook:
    # it's a turn of work, as your question is.
    _, started = pane(item, cwd, "\n", tmp_path)
    assert started["argv"][6:] == ["--resume", "s1", claude.CUT_OFF]
    assert not claude.CUT_OFF.startswith(claude.MARKS)
    # Gone cold, it starts anew on the item's file, and checks all the same.
    reply(claude.transcript(str(cwd), "s1"), 90 * 60, 280_000)
    _, started = pane(item, cwd, "\n", tmp_path)
    assert started["argv"][8] == f"{claude.CUT_OFF}\n\nCarry on work/001-ask.md from its file; next: write the tests"
    # Once a session runs there again, palace takes it out of the record.
    claude.write_record({})
    _, started = pane(item, cwd, "\n", tmp_path)
    assert claude.CUT_OFF not in started["argv"][-1]


def test_the_pane_says_it_launched_claude_before_the_hooks_do(item, tmp_path):
    # Until Claude's SessionStart hook runs, its state is None, as on a pane
    # that never started it: palace would end it if you moved on then.
    _, started = pane(item, item.parents[1], "\n", tmp_path)
    assert started["state"]["state"] is None and started["state"]["launched"]


def test_a_projects_small_cold_session_still_resumes(tmp_path):
    cwd = tmp_path / "vault" / "garden"
    cwd.mkdir(parents=True)
    claude.write_session(str(cwd), "s1")
    reply(claude.transcript(str(cwd), "s1"), 3 * 3600, 40_000)
    shown, started = pane(cwd, cwd, "\n", tmp_path)
    assert "cold since" in shown and started["argv"][6:] == ["--resume", "s1"]
    assert started["argv"][:2] == ["--name", "garden/desk"]  # a project's session: its desk (work/141)


def test_a_projects_big_cold_session_starts_anew(tmp_path):
    # Its handoff is the SessionStart hook's, generated from the items, as
    # an item's is its file (work/147).
    cwd = tmp_path / "vault" / "garden"
    cwd.mkdir(parents=True)
    claude.write_session(str(cwd), "s1")
    reply(claude.transcript(str(cwd), "s1"), 3 * 3600, 280_000)
    shown, started = pane(cwd, cwd, "and the docs\n", tmp_path)
    assert "Session s1 went cold at" in shown and "it starts a new session." in shown
    assert "item's file" not in shown and f"{claude.RESUME} and Ret resumes s1 instead" in shown
    session = started["argv"][7]
    assert session != "s1" and claude.session_of(str(cwd)) == "s1"  # nothing asked yet (work/168)
    assert started["argv"][6:] == ["--session-id", session, "and the docs"]  # no carry_on: no file
    _, started = pane(cwd, cwd, "\n", tmp_path)
    assert started["argv"][6] == "--session-id" and started["argv"][7] not in ("s1", session)
    assert started["argv"][8:] == []  # Ret alone: no question
    # r resumes it all the same.
    claude.write_session(str(cwd), "s1")
    _, started = pane(cwd, cwd, "r\n", tmp_path)
    assert started["argv"][6:] == ["--resume", "s1"]


def test_n_starts_a_new_session_at_a_warm_items_offer(item, tmp_path):
    cwd = item.parents[1]
    item.write_text(item.read_text().replace("since:", "session: s1\nnext: 'write the tests'\nsince:"))
    reply(claude.transcript(str(cwd), "s1"), 30 * 60, 280_000)
    shown, started = pane(item, cwd, "n\n", tmp_path)
    assert f"{claude.NEW} and Ret starts a new session instead" in shown
    session = started["argv"][7]
    assert session != "s1" and claude.item_session(str(item)) == "s1"
    assert started["argv"][6:] == ["--session-id", session, "Carry on work/001-ask.md from its file; "
                                   "next: write the tests"]


def test_n_starts_a_new_session_at_a_warm_desks_offer(tmp_path):
    cwd = tmp_path / "vault" / "garden"
    cwd.mkdir(parents=True)
    claude.write_session(str(cwd), "s1")
    reply(claude.transcript(str(cwd), "s1"), 30 * 60, 280_000)
    shown, started = pane(cwd, cwd, "n\n", tmp_path)
    assert f"{claude.NEW} and Ret starts a new session instead" in shown
    session = started["argv"][7]
    assert session != "s1" and claude.session_of(str(cwd)) == "s1"  # nothing asked yet (work/168)
    assert started["argv"][6:] == ["--session-id", session]  # n is never Claude's


@pytest.mark.parametrize("ago", [90 * 60, None])  # cold and big; no session yet
def test_n_where_a_new_session_starts_anyway_is_ret(item, tmp_path, ago):
    cwd = item.parents[1]
    if ago is not None:
        item.write_text(item.read_text().replace("since:", "session: s1\nsince:"))
        reply(claude.transcript(str(cwd), "s1"), ago, 280_000)
    shown, started = pane(item, cwd, "n\n", tmp_path)
    assert claude.NEW not in started["argv"] and started["argv"][6] == "--session-id"
    assert "starts a new session instead" not in shown
    if ago is not None:
        assert started["argv"][8] == "Carry on work/001-ask.md from its file."


def test_a_projects_notes_share_its_session(tmp_path, monkeypatch, capsys):
    cwd = tmp_path / "vault" / "garden"
    cwd.mkdir(parents=True)
    _, started = pane(cwd, cwd, "hello\n", tmp_path)
    session = started["argv"][7]
    monkeypatch.setenv(claude.KEY, str(cwd))  # its first question, as Claude Code's hook gives it (work/168)
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id=session, prompt="hello")
    assert claude.session_of(str(cwd)) == session  # kept in palace's state folder
    assert json.loads((state_home() / "claude" / "sessions.json").read_text()) == {str(cwd): session}


def test_a_projects_session_keeps_the_note_it_was_started_on(tmp_path):
    key = str(tmp_path / "vault" / "garden")
    assert claude.desk_note(key, "s1") is None
    claude.keep_desk_note(key, "s1", f"{key}/work/README.md")
    assert claude.desk_note(key, "s1") == f"{key}/work/README.md"
    assert claude.desk_note(key, "s2") is None  # another session, such as after n at the offer, has its own


def test_ctrl_d_closes_the_pane_before_claude_starts(item, tmp_path):
    shown, started = pane(item, item.parents[1], "", tmp_path)
    assert started is None and claude.item_session(str(item)) is None
    assert not claude.state_file(str(item)).exists()


def hook(monkeypatch, capsys, event, **fields):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"hook_event_name": event, **fields})))
    claude.hook()
    assert capsys.readouterr().out == ""  # what a SessionStart hook prints goes to Claude


def test_the_hooks_say_how_the_session_stands(item, monkeypatch, capsys):
    key = str(item)
    hook(monkeypatch, capsys, "SessionStart", session_id="s1", source="startup")
    assert not claude.state_file(key).exists()  # not a session palace started
    monkeypatch.setenv(claude.KEY, key)
    monkeypatch.setenv("TMUX_PANE", "%5")
    states = []
    for event, fields in [("SessionStart", {"source": "startup"}), ("UserPromptSubmit", {}),
                          ("Notification", {"notification_type": "permission_prompt"}),
                          ("Notification", {"notification_type": "idle_prompt"}), ("PostToolUse", {}), ("Stop", {})]:
        hook(monkeypatch, capsys, event, session_id="s1", **fields)
        states.append(claude.read_states()[key]["state"])
    assert states == ["idle", "answering", "asks", "asks", "answering", "idle"]
    assert claude.read_states()[key]["pane"] == "%5"
    # `since` says when the state began, for the list's timer: an event that
    # leaves it as it was, such as a second Stop, keeps it.
    since = claude.read_states()[key]["since"]
    hook(monkeypatch, capsys, "Stop", session_id="s1")
    assert claude.read_states()[key]["since"] == since
    assert claude.item_session(key) == "s1"  # a session it didn't name, such as after /clear, is written there
    assert claude.read_states()[key]["started"] <= since  # when claude started, from SessionStart only
    # Once it ends, the pane goes on and offers the session again: it no
    # longer runs.
    hook(monkeypatch, capsys, "SessionEnd", session_id="s1")
    assert claude.read_states()[key]["state"] is None and claude.read_states()[key]["pane"] == "%5"


def test_the_items_session_is_written_at_its_first_question_not_at_its_start(item, monkeypatch, capsys):
    """work/168: a session that starts and asks nothing, a pane opened and left or a /clear
    with nothing after it, leaves the item's `session:` naming the last session that did."""
    key = str(item)
    item.write_text(item.read_text().replace("since:", "session: s0\nsince:"))
    monkeypatch.setenv(claude.KEY, key)
    before = item.read_text()
    hook(monkeypatch, capsys, "SessionStart", session_id="s1", source="startup")
    hook(monkeypatch, capsys, "Stop", session_id="s1")
    assert item.read_text() == before  # started, asked nothing
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt="what now")
    assert claude.item_session(key) == "s1"
    hook(monkeypatch, capsys, "SessionStart", session_id="s2", source="clear")
    assert claude.item_session(key) == "s1"  # a /clear's new id waits for its first question too
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s2", prompt="and now")
    assert claude.item_session(key) == "s2"
    # A project's session, its desk, the same: the project's last is one that asked.
    cwd = str(item.parents[1])
    monkeypatch.setenv(claude.KEY, cwd)
    hook(monkeypatch, capsys, "SessionStart", session_id="d1", source="startup")
    assert claude.session_of(cwd) is None
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="d1", prompt="hello")
    assert claude.session_of(cwd) == "d1"


def test_the_hook_keeps_why_the_session_ended_until_it_starts_again(item, monkeypatch, capsys):
    key = str(item)
    monkeypatch.setenv(claude.KEY, key)
    hook(monkeypatch, capsys, "SessionStart", session_id="s1", source="startup")
    assert "ended" not in claude.read_states()[key]
    hook(monkeypatch, capsys, "SessionEnd", session_id="s1", reason="prompt_input_exit")
    assert claude.read_states()[key]["ended"] == "prompt_input_exit"
    hook(monkeypatch, capsys, "SessionStart", session_id="s1", source="resume")
    assert "ended" not in claude.read_states()[key]
    # Without a reason, it ended all the same.
    hook(monkeypatch, capsys, "SessionEnd", session_id="s1")
    assert claude.read_states()[key]["ended"] == "other"


def test_an_items_next_step_is_read_unless_its_done_or_dropped(item):
    for status, step in [("doing", "write the plan"), ("waiting", "write the plan"), ("done", ""), ("dropped", "")]:
        item.write_text(f"---\nstatus: {status}  # kept\nnext: write the plan\n---\n# Ask\n")
        assert claude.next_step(str(item)) == step, status
    item.write_text("---\nstatus: doing\n---\n# Ask\n")
    assert claude.next_step(str(item)) == ""
    assert claude.next_step(str(item.parents[1])) == ""  # a project's: no item


def test_the_hook_tells_your_questions_from_palaces_write_back(item, monkeypatch, capsys):
    key = str(item)
    monkeypatch.setenv(claude.KEY, key)
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt="go")
    asked = claude.read_states()[key]["asked"]
    assert "wrote_back" not in claude.read_states()[key]
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt=claude.WRITE_BACK)
    entry = claude.read_states()[key]
    assert entry["asked"] == asked and entry["wrote_back"] >= asked


SHELL = {"id": "bo2b9qp7s", "type": "shell", "status": "running", "description": "Sleep", "command": "sleep 25"}
AGENT = {"id": "a797b750eecdd09be", "type": "subagent", "status": "running", "agent_type": "general-purpose"}
CRON = {"id": "c1", "schedule": "*/5 * * * *", "recurring": True, "prompt": "look"}


def test_the_stop_hook_keeps_the_work_the_session_hosts(item, monkeypatch, capsys):
    key = str(item)
    monkeypatch.setenv(claude.KEY, key)
    stop = lambda **fields: (hook(monkeypatch, capsys, "Stop", session_id="s1", **fields), claude.read_states()[key])[1]
    entry = stop(background_tasks=[SHELL, AGENT, SHELL | {"id": "x", "status": "completed"}],
                 session_crons=[CRON, CRON | {"id": "c2", "recurring": False}])
    assert entry["background"] == [SHELL, AGENT]  # those ended aren't live
    assert entry["crons"] == [CRON]  # a one-shot cron isn't kept
    assert claude.hosts_work(entry)
    # An unknown status counts as live: the cautious error.
    assert claude.hosts_work(stop(background_tasks=[AGENT | {"status": "pending"}], session_crons=[]))
    for status in ("completed", "failed", "killed", "stopped"):
        assert not claude.hosts_work(stop(background_tasks=[AGENT | {"status": status}], session_crons=[])), status
    assert not claude.hosts_work(stop(background_tasks=[], session_crons=[]))
    # A Stop without the keys, from an older Claude Code, knows nothing: today's behaviour.
    stop(background_tasks=[SHELL], session_crons=[CRON])
    entry = stop()
    assert "background" not in entry and "crons" not in entry and not claude.hosts_work(entry)
    # Other events leave it as it was; SessionEnd takes it out.
    entry = stop(background_tasks=[SHELL])
    hook(monkeypatch, capsys, "PostToolUse", session_id="s1")
    assert claude.hosts_work(claude.read_states()[key])
    hook(monkeypatch, capsys, "SessionEnd", session_id="s1")
    assert not claude.hosts_work(claude.read_states()[key])


def test_a_task_notification_isnt_your_question(item, monkeypatch, capsys):
    key = str(item)
    monkeypatch.setenv(claude.KEY, key)
    note = "<task-notification>\n<task-id>bvl9xqb5q</task-id>\n<status>completed</status>\n</task-notification>"
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt=note)
    entry = claude.read_states()[key]
    assert "asked" not in entry and "wrote_back" not in entry
    assert entry["state"] == "answering"  # its turn runs all the same


def test_a_session_wants_the_write_back_once_idle_a_while_after_your_question():
    now = 100_000.0
    idle = {"state": "idle", "asked": now - 1800, "since": now - claude.WRITE_BACK_AFTER}
    assert claude.wants_write_back(idle, None, now)
    assert claude.wants_write_back(idle, now - 3600, now)  # committed before the question
    assert not claude.wants_write_back(idle, now - 1700, now)  # committed since: written back
    assert not claude.wants_write_back(idle | {"wrote_back": now - 1000}, None, now)  # asked for once
    assert claude.wants_write_back(idle | {"wrote_back": now - 2000}, None, now)  # for an earlier question
    assert not claude.wants_write_back(idle | {"since": now - 60}, None, now)  # not idle long enough
    assert not claude.wants_write_back(idle | {"state": "asks"}, None, now)  # waits on you
    assert not claude.wants_write_back({"state": "idle", "since": now - 3600}, None, now)  # you asked nothing


def test_the_hook_takes_pauses_write_back_for_palaces_but_not_a_mention_of_it(item, monkeypatch, capsys):
    key = str(item)
    monkeypatch.setenv(claude.KEY, key)
    for prompt in (claude.PAUSE, claude.PAUSE_CUT):
        hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt="go")
        asked = claude.read_states()[key]["asked"]
        hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt=prompt)
        entry = claude.read_states()[key]
        assert entry["asked"] == asked and entry["wrote_back"] >= asked
    # A question of yours that names the mark, anywhere but at its start, is yours.
    for prompt in ("what does [palace: pause] do?", " [palace: pause] typed by hand", "[palace: pauses] when?"):
        hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt=prompt)
        entry = claude.read_states()[key]
        assert entry["asked"] > entry["wrote_back"], prompt


def test_pause_waits_writes_back_then_parks():
    now = 100_000.0
    idle = {"state": "idle", "asked": now - 600, "since": now - 300}
    assert claude.pause_step(idle, True, None, None) == "write"  # doing, not written back
    assert claude.pause_step(idle, True, now - 60, None) == "park"  # committed since your question
    assert claude.pause_step(idle | {"wrote_back": now - 400}, True, None, None) == "park"  # written back already
    assert claude.pause_step(idle, False, None, None) == "park"  # not doing: nothing to write
    assert claude.pause_step({"state": "idle", "since": now}, True, None, None) == "park"  # you asked nothing
    assert claude.pause_step(idle | {"state": "answering"}, True, None, None) == "wait"
    assert claude.pause_step(idle | {"state": "asks"}, False, None, None) == "wait"
    # Once palace typed the write-back, it waits for the turn to end, committed or not.
    assert claude.pause_step(idle, True, None, now - 10) == "wait"  # not taken up yet
    assert claude.pause_step(idle | {"state": "answering", "since": now - 5}, True, None, now - 10) == "wait"
    assert claude.pause_step(idle | {"since": now - 1}, True, None, now - 10) == "park"


def test_pause_waits_on_the_work_a_session_hosts():
    now = 100_000.0
    idle = {"state": "idle", "since": now - 300}
    for hosted in ({"background": [SHELL]}, {"crons": [CRON]}):
        assert claude.pause_step(idle | hosted, False, None, None) == "wait"
        assert claude.pause_step(idle | hosted, True, None, now - 10 ** 3) == "wait"  # written back, still hosting
        # Once you say to stop them, it goes on as one that hosts nothing.
        assert claude.pause_step(idle | hosted, False, None, None, hosted=False) == "park"


def test_the_record_is_kept_for_each_of_hills_instances(monkeypatch, tmp_path):
    claude.write_record({"k": {"paused": 1.0}})
    assert claude.read_record() == {}  # outside hill-ops: no sessions, no record
    monkeypatch.setenv("HILL_INSTANCE", str(tmp_path / "instances" / "one"))
    claude.write_record({"k": {"paused": 1.0}, "bad": "x"})
    assert claude.read_record() == {"k": {"paused": 1.0}}
    monkeypatch.setenv("HILL_INSTANCE", str(tmp_path / "instances" / "two"))
    assert claude.read_record() == {}


def test_two_hills_never_see_each_others_sessions(item, tmp_path, monkeypatch, capsys):
    key, cwd = str(item), str(item.parents[1])
    monkeypatch.setenv(claude.KEY, key)
    monkeypatch.setenv("HILL_RUN", str(tmp_path / "hill-1"))
    hook(monkeypatch, capsys, "SessionStart", session_id="s1", source="startup")
    hook(monkeypatch, capsys, "UserPromptSubmit", session_id="s1", prompt="hello")
    claude.keep_shown(key, cwd)
    claude.select_file(key).write_text("README.md\n")
    claude.write_session(cwd, "p1")  # a project's last session outlives hill-ops
    assert list(claude.read_states()) == [key] and claude.shown() == (key, cwd)
    monkeypatch.setenv("HILL_RUN", str(tmp_path / "hill-2"))
    assert claude.read_states() == {} and claude.shown() is None
    assert claude.selected(key, cwd) is None  # the other palace's selection stays its own
    assert claude.session_of(cwd) == "p1" and claude.item_session(key) == "s1"
    monkeypatch.setenv("HILL_RUN", str(tmp_path / "hill-1"))
    assert claude.selected(key, cwd) == str(Path(cwd) / "README.md")


def test_the_bands_command_file_is_read_once_and_forgotten_with_its_session(item):
    # hill work/159: the mod writes it beside $PALACE_SELECT; palace takes its first line once.
    key = str(item)
    assert claude.command_file(key) == claude.select_file(key).with_suffix(".command")
    assert claude.band_line(key) is None
    claude.command_file(key).parent.mkdir(parents=True, exist_ok=True)
    claude.command_file(key).write_text("set-status doing\nmore\n")
    assert claude.band_line(key) == "set-status doing" and claude.band_line(key) is None
    claude.command_file(key).write_text("  \n")
    assert claude.band_line(key) is None and not claude.command_file(key).exists()
    claude.command_file(key).write_text("set-status done\n")
    claude.forget(key)
    assert not claude.command_file(key).exists()


def test_on_an_item_done_and_pushed_it_says_how_to_carry_it_on_and_starts_nothing(item, tmp_path):
    cwd = item.parents[1]
    shown, started = pane(item, cwd, "it doesn't work\n\n", tmp_path, done=True)
    assert "It's done or dropped, and pushed" in shown and "reopen it (status: doing)" in shown
    assert "Type a question" not in shown
    assert started is None and claude.item_session(str(item)) is None
    assert claude.read_states() == {}  # Ctrl-d: forgotten, as before Claude starts


def test_on_a_mirrors_note_it_says_where_the_project_is_worked_on_and_starts_nothing(item, tmp_path):
    cwd = item.parents[1]
    shown, started = pane(item, cwd, "what now\n\n", tmp_path, mirror="build-box")
    assert "worked on build-box" in shown and "ssh build-box" in shown
    assert "Type a question" not in shown
    assert started is None and claude.item_session(str(item)) is None  # the mirror stays clean
    assert claude.read_states() == {}


RUN = "a9692fc1-runner-run"
HERE = "mac" if sys.platform == "darwin" else socket.gethostname().split(".")[0]  # as job: names it


@pytest.fixture
def systemctl(tmp_path, monkeypatch):
    """A stand-in for systemctl on the PATH: active for the first `n` calls,
    each call's arguments logged."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "systemctl.log"
    script = bin_ / "systemctl"
    script.write_text(f'#!/bin/sh\necho "$*" >> {log}\nn=$(wc -l < {log})\n[ "$n" -le "$SYSTEMCTL_ACTIVE" ]\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("SYSTEMCTL_ACTIVE", "0")
    return log


def ran(item, job, session=RUN):
    item.write_text(item.read_text().replace("since:", f"job: {job}\nsession: {session}\nsince:"))


def test_while_the_runner_is_on_an_item_it_says_so_and_starts_nothing(item, tmp_path, monkeypatch):
    # The runner's own pid file, under a temp HOME, holding a live pid.
    monkeypatch.setenv("HOME", str(tmp_path))
    pids = tmp_path / ".local" / "state"
    pids.mkdir(parents=True)
    (pids / "item-runner.pid").write_text(f"{os.getpid()}\n")
    ran(item, f"{HERE}:pid:~/.local/state/item-runner.pid")
    shown, started = pane(item, item.parents[1], "what now\n\n", tmp_path)
    assert f"The runner is on it, session {RUN[:8]}" in shown and "It still is." in shown
    assert "Type a question" not in shown
    assert started is None and claude.item_session(str(item)) == RUN  # the run's session stays its own
    assert claude.read_states() == {}


def test_once_the_run_ends_the_pane_offers_the_session(item, tmp_path, monkeypatch, systemctl):
    ran(item, f"{HERE}:systemd:item-runner.service")
    monkeypatch.setenv("SYSTEMCTL_ACTIVE", "2")  # at the start and the first Ret
    shown, started = pane(item, item.parents[1], "\n\nwhat now\n", tmp_path)
    assert "The runner is on it" in shown and shown.count("It still is.") == 1
    assert "Type a question" in shown.split("It still is.")[1]
    assert started is not None and started["argv"][-1] == "what now"
    assert "--user is-active --quiet item-runner.service" in systemctl.read_text()


def test_the_offer_looks_again_at_its_ret(item, tmp_path, monkeypatch):
    # The runner starts while the offer waits: Ret starts nothing.
    ran(item, f"{HERE}:systemd:item-runner.service")
    monkeypatch.setattr(claude, "runner_on", lambda key: RUN)
    monkeypatch.setattr("builtins.input", lambda *a: "what now")
    assert claude._offer(str(item), str(item.parents[1]), ["claude"]) == []
    assert claude.item_session(str(item)) == RUN  # nothing written


def test_runner_on_takes_only_a_live_runner_run_on_this_machine(item, tmp_path, monkeypatch, systemctl):
    monkeypatch.setenv("HOME", str(tmp_path))
    here = HERE
    other = "build-box" if here == "mac" else "mac"
    key = str(item)
    text = item.read_text()
    pidfile = tmp_path / "item-runner.pid"
    pidfile.write_text(f"{os.getpid()}\n")

    def on(job, session=RUN):
        item.write_text(text)
        ran(item, job, session)
        return claude.runner_on(key)

    assert on(f"{here}:pid:{pidfile}") == RUN
    assert on(f"{here}:pid:{pidfile}", session="") == ""  # alive, naming no session
    gone = subprocess.Popen(["true"])
    gone.wait()
    pidfile.write_text(f"{gone.pid}\n")
    assert on(f"{here}:pid:{pidfile}") is None  # a job: left behind by a run that died
    pidfile.unlink()
    assert on(f"{here}:pid:{pidfile}") is None
    monkeypatch.setenv("SYSTEMCTL_ACTIVE", "1")
    assert on(f"{here}:systemd:item-runner.service") == RUN
    assert on(f"{here}:systemd:item-runner.service") is None  # inactive now
    # Another machine's run, or another job, keeps its session.
    monkeypatch.setenv("SYSTEMCTL_ACTIVE", "99")
    assert on(f"{other}:systemd:item-runner.service") is None
    assert on(f"{here}:systemd:cognate-watch.timer") is None
    assert on("kaggle:pierreb4/arc-probe") is None
    assert len(systemctl.read_text().splitlines()) == 2  # asked of the runner's unit here only
    assert claude.runner_on(str(item.parents[1])) is None  # a project's notes have no job:


def test_names_and_keys():
    item = {"path": "/v/palace/work/024-real-claude.md", "cwd": "/v/palace"}
    note = {"path": "/v/palace/README.md", "cwd": "/v/palace"}
    assert claude.talk_key(item) == "/v/palace/work/024-real-claude.md" and claude.talk_key(note) == "/v/palace"
    assert claude.pane_name(claude.talk_key(item)) == "Claude on palace 024-real-claude"
    assert claude.pane_name(claude.talk_key(note)) == "Claude on palace"
    # Two items can share a number (made on both machines); hill-ops knows a
    # program by its name, and stops the one running for one of the same name
    # with another command line, so each item's name is its own (work item 078).
    twin = {"path": "/v/palace/work/024-other-item.md", "cwd": "/v/palace"}
    assert claude.pane_name(claude.talk_key(twin)) != claude.pane_name(claude.talk_key(item))
    spec = claude.pane_spec("/v/palace", "/v/palace")
    assert spec["name"] == "Claude on palace" and spec["cwd"] == "/v/palace"
    assert spec["argv"][3:] == ["_claude", "/v/palace", "/v/palace", str(state_home()), "no-claude-in-tests"]
    assert claude.pane_spec("/v/palace", "/v/palace", done=True)["argv"][7:] == ["--done", "no-claude-in-tests"]
    assert claude.pane_spec("/v/palace", "/v/palace", mirror="build-box")["argv"][7:] == [
        "--mirror", "build-box", "no-claude-in-tests"]

def test_cold_at_reads_the_last_reply_else_when_the_state_began(tmp_path):
    cwd = tmp_path / "vault" / "garden"
    entry = {"session": "s1", "cwd": str(cwd), "since": time.time() - 120}
    # No transcript: an hour after the state began.
    assert claude.cold_at(entry) == (entry["since"] + 3600, 3600)
    assert claude.cold_at({"session": "s1", "cwd": str(cwd)}) is None
    # The last reply, and its cache's life: 5 minutes in overage.
    reply(claude.transcript(str(cwd), "s1"), 60, 50_000, "5m")
    at, life = claude.cold_at(entry)
    assert life == 300 and abs(at - (time.time() - 60 + 300)) < 2
    # Read again once the transcript changes.
    time.sleep(0.01)
    reply(claude.transcript(str(cwd), "s1"), 60, 50_000, "1h")
    assert claude.cold_at(entry)[1] == 3600


# -- a session's old program, out of hill-ops's reach (work item 105) --

def test_only_a_sessions_own_program_counts_as_running_on_it():
    key, other = "/v/my notes/work/001-ask.md", "/v/my notes/work/001-ask.md.bak"
    program = f"/v/.venv/bin/python3 -m hill _claude {key} /v/my notes /s claude"
    assert claude._runs_on(program, key)
    # Mentions of it are not it, nor a program on another key: stopping one
    # would stop your editor, a grep, or another session.
    for args in (f"grep -r _claude {key} /v", f"micro {key}", f"tail -f {key}",
                 f"bash -c python -m hill _claude {key} /v/my notes /s claude",
                 f"claude -p python -m hill _claude {key} /v/my notes /s claude",
                 f"/v/.venv/bin/python3 -m hill _claude {other} /v/my notes /s claude",
                 f"/v/.venv/bin/python3 -m hill _claude {key}"):
        assert not claude._runs_on(args, key), args


def _children(pid):
    rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout.split()
    return [int(rows[i]) for i in range(0, len(rows), 2) if int(rows[i + 1]) == pid]


@pytest.fixture
def old_program(item, tmp_path):
    """A session's program that a `kill -9` of hill-ops left running out of
    reach: `palace _claude` on the item, in a process group of its own, as a
    tmux pane's, with its `claude` (a stand-in that sleeps) started under
    it. Its state folder is its own, so palace's doesn't list it."""
    argv = [sys.executable, "-m", "hill", "_claude", str(item), str(item.parents[1]), str(tmp_path / "old-state"),
            sys.executable, "-c", "import time; time.sleep(60)"]
    old = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           start_new_session=True)
    old.stdin.write(b"\n")
    old.stdin.flush()
    deadline = time.time() + 15
    while not _children(old.pid) and time.time() < deadline:
        time.sleep(0.1)
    assert _children(old.pid), "its claude never started"
    yield old
    try:
        os.killpg(old.pid, 9)
    except ProcessLookupError:
        pass
    old.wait()


def test_a_session_whose_old_program_still_runs_starts_nothing_until_it_is_stopped(item, tmp_path, old_program):
    cwd = item.parents[1]
    claude_pid = _children(old_program.pid)[0]
    # Ret looks again, and starts no second claude on the session.
    shown, started = pane(item, cwd, "what now\n\n", tmp_path)
    assert started is None, "a second claude started on the session"
    assert f"Its old program still runs (pid {old_program.pid})" in shown and "It still does." in shown
    assert "Type a question" not in shown
    assert old_program.poll() is None
    assert claude.programs_on([str(item), str(cwd)]) == {str(item): [(old_program.pid, old_program.pid)]}
    # stop stops it, its claude too, then the session is offered.
    shown, started = pane(item, cwd, "stop\nwhat now\n", tmp_path)
    assert "Stopped it." in shown and "Type a question" in shown.split("Stopped it.")[1]
    assert started is not None and started["argv"][-1] == "what now"
    assert old_program.wait(timeout=5) is not None
    with pytest.raises(ProcessLookupError):
        os.kill(claude_pid, 0)


# A go typed at the offer claims the item as :go does (work/123): it
# fetches, and leaves alone an item the other machine gave its go. Real
# clones under the test's folder, never the real repos.

READY = "---\nstatus: ready\nsince: 2026-11-01\nnext: the step\n---\n# An item\n"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


@pytest.fixture
def clones(tmp_path, monkeypatch):
    """An origin and two clones of a project, the Mac's and this machine's
    (in the vault palace shows), one ready item pushed, and a scan that
    says it waits for your go, homed here."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    (tmp_path / "gitconfig").write_text("[user]\n\tname = T\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    other = tmp_path / "other" / "projects"
    other.parent.mkdir()
    git(tmp_path, "clone", "-q", str(origin), str(other))
    (other / "work").mkdir()
    (other / "work" / "001-a.md").write_text(READY)
    git(other, "add", ".")
    git(other, "commit", "-q", "-m", "item")
    git(other, "push", "-q", "-u", "origin", "main")
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "scan").write_text("#!/bin/sh\n")  # ~/projects's: a go adds its row to goes/
    here = vault / "projects"
    git(tmp_path, "clone", "-q", str(origin), str(here))
    monkeypatch.setenv("PALACE_VAULT", str(tmp_path / "elsewhere"))  # the folder is the item's, not palace's
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    (tmp_path / "xdg-state").mkdir()
    (tmp_path / "xdg-state" / "work-scan.json").write_text(json.dumps({"items": [
        {"path": "projects/work/001-a.md", "due": False,
         "turn": {"who": "pierre", "why": "ready: waits for your go", "where": this_host()}}]}))
    return other / "work" / "001-a.md", here / "work" / "001-a.md", origin


def test_go_at_the_offer_claims_the_item_and_pushes_it_before_claude_starts(clones, tmp_path):
    other, item, origin = clones
    shown, started = pane(item, item.parents[1], "go\n", tmp_path)
    assert "claiming it" in shown
    assert started is not None and started["argv"][-1] == "go"
    assert "status: doing" in item.read_text()
    assert "status: doing" in git(origin, "show", "main:work/001-a.md")
    rows = [json.loads(line) for line in (tmp_path / "vault" / "goes" / f"{this_host()}.jsonl").read_text().splitlines()]
    assert [(r["item"], r["kind"]) for r in rows] == [("projects/work/001-a.md", "single")]


def test_the_claims_line_says_ctrl_c_waits(clones, tmp_path):
    """The claim ignores Ctrl-C so it is never left half made, and its line
    says so before you press anything (work/172)."""
    other, item, origin = clones
    shown, started = pane(item, item.parents[1], "go\n", tmp_path)
    assert "claiming it (a fetch first; Ctrl-C waits)…" in shown


STILL_CODE = """
from pathlib import Path
from hill import go
from hill.claude import _uninterrupted
with _uninterrupted():
    done = go._git(Path("."), "status")
print("git", done.returncode)
"""


def test_a_ctrl_c_while_claiming_says_so_and_its_git_finishes(tmp_path):
    """A Ctrl-C reaches the whole foreground group: the claim says it is
    still claiming, and its git, in a session of its own, never gets it, so
    the claim lands (work/172)."""
    bin = tmp_path / "bin"
    bin.mkdir()
    started, landed = tmp_path / "started", tmp_path / "landed"
    (bin / "git").write_text(f"#!/bin/sh\ntouch {started}\nsleep 1\ntouch {landed}\n")
    (bin / "git").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin}{os.pathsep}{os.environ['PATH']}"}
    child = subprocess.Popen([sys.executable, "-c", STILL_CODE], cwd=tmp_path, env=env, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    deadline = time.monotonic() + 10
    while not started.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    os.killpg(child.pid, signal.SIGINT)  # what the terminal's Ctrl-C does
    out, err = child.communicate(timeout=10)
    assert "Still claiming: it can't be left half made" in out, err
    assert landed.exists(), "git was cut off"
    assert child.returncode == 0 and "git 0" in out, err


def test_go_at_the_offer_on_an_item_the_other_machine_gave_its_go_starts_nothing(clones, tmp_path):
    other, item, origin = clones
    from hill.go import claim
    from datetime import date
    assert claim(other, {"status": "doing", "since": date.today()},
                 lambda meta: meta.get("status") == "ready", "go from the other machine").outcome == "pushed"
    before, log = item.read_text(), git(item.parents[1], "log", "--oneline")
    shown, started = pane(item, item.parents[1], "Go\n", tmp_path)
    assert "the other machine gave its go first" in shown
    assert started is None
    assert item.read_text() == before and git(item.parents[1], "log", "--oneline") == log


@pytest.mark.parametrize("typed", ["let's go", "go on", "ago", ""])
def test_a_question_that_isnt_a_go_claims_nothing(clones, tmp_path, typed):
    other, item, origin = clones
    log = git(item.parents[1], "log", "--oneline")
    shown, started = pane(item, item.parents[1], f"{typed}\n", tmp_path)
    assert started is not None and started["argv"][-1] == (typed or started["argv"][-1])
    # Only its new session's id is written (write_session), and nothing committed.
    assert "status: ready" in item.read_text() and git(item.parents[1], "log", "--oneline") == log


def test_another_question_on_an_item_the_other_machine_gave_its_go_warns_first(clones, tmp_path):
    other, item, origin = clones
    from hill.go import claim
    from datetime import date
    claim(other, {"status": "doing", "since": date.today()}, lambda meta: meta.get("status") == "ready", "go there")
    shown, started = pane(item, item.parents[1], "what now\n", tmp_path)  # then Ctrl-d at the warning
    assert "The other machine gave it its go" in shown and started is None
    shown, started = pane(item, item.parents[1], "what now\n\n", tmp_path)  # Ret: started all the same, unclaimed
    assert started is not None and started["argv"][-1] == "what now"
    assert "status: ready" in item.read_text()


def test_go_at_the_offer_on_an_item_already_doing_claims_nothing(clones, tmp_path):
    """As after :work or :go, which claim it before they type go."""
    other, item, origin = clones
    item.write_text(READY.replace("status: ready", "status: doing"))
    git(item.parents[1], "commit", "-q", "-am", "doing")
    log = git(item.parents[1], "log", "--oneline")
    shown, started = pane(item, item.parents[1], "go\n", tmp_path)
    assert "claiming" not in shown
    assert started is not None and started["argv"][-1] == "go"
    assert git(item.parents[1], "log", "--oneline") == log


def test_go_at_the_offer_on_an_open_item_claims_it_so_the_other_machine_reads_taken(clones, tmp_path):
    """work/134: an item in another project was open, its go given in words, and a
    session on each machine built it. A typed go claims an open item as a
    ready one: the first machine's is pushed, the second's reads taken."""
    other, item, origin = clones
    other.write_text(READY.replace("status: ready", "status: open"))
    git(other.parents[1], "commit", "-q", "-am", "open")
    git(other.parents[1], "push", "-q")
    git(item.parents[1], "pull", "-q")
    shown, started = pane(other, other.parents[1], "go\n", tmp_path)
    assert "claiming it" in shown
    assert started is not None and started["argv"][-1] == "go"
    assert "status: doing" in git(origin, "show", "main:work/001-a.md")
    before, log = item.read_text(), git(item.parents[1], "log", "--oneline")
    shown, started = pane(item, item.parents[1], "go\n", tmp_path)
    assert "the other machine gave its go first" in shown
    assert started is None
    assert item.read_text() == before and git(item.parents[1], "log", "--oneline") == log


def test_a_question_on_an_open_item_claims_nothing_and_fetches_nothing(clones, tmp_path):
    """An open item is worked on by questions (its plan, say): only "go"
    claims it, and a question starts at once, with no fetch or warning."""
    other, item, origin = clones
    item.write_text(READY.replace("status: ready", "status: open"))
    git(item.parents[1], "commit", "-q", "-am", "open")
    log = git(item.parents[1], "log", "--oneline")
    shown, started = pane(item, item.parents[1], "what now\n", tmp_path)
    assert "checking origin" not in shown
    assert started is not None and started["argv"][-1] == "what now"
    assert "status: open" in item.read_text() and git(item.parents[1], "log", "--oneline") == log


def test_the_pane_is_kept_while_its_go_is_claimed(clones, monkeypatch):
    """A claim takes seconds in git between Ret and Claude: palace must not
    end the pane meanwhile (show_claude ends one not launched), or the
    item is left doing with no session. Nothing started: no longer kept."""
    other, item, origin = clones
    key = str(item)
    claude._write_text(claude.state_file(key), json.dumps({"key": key, "cwd": str(item.parents[1]), "state": None}))
    seen = []

    def fake_claim(path, fields, still_waits, message, homed_here=True):
        seen.append(claude.state_of(key).get("launched"))
        return hill.go.Claimed("taken")

    monkeypatch.setattr(hill.go, "claim", fake_claim)
    assert claude._go_given(key, "go") is False
    assert seen and seen[0]
    assert "launched" not in claude.state_of(key)


def typed(monkeypatch, capsys, key, prompt):
    """Feed a live session's UserPromptSubmit of `prompt` to the hook, as
    Claude Code does for what you type or the mod's next-step button
    sends: what the hook printed, as JSON, else None."""
    monkeypatch.setenv(claude.KEY, key)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": prompt})))
    claude.hook()
    out = capsys.readouterr().out
    return json.loads(out) if out.strip() else None


@pytest.mark.parametrize("prompt", ["go", " Go\n"])
def test_go_typed_into_a_live_session_claims_the_item_before_claude_answers(clones, tmp_path, monkeypatch, capsys,
                                                                            prompt):
    """work/135: a go is a go, whichever way it was given: typed into a
    live session, by hand or by the mod's next-step button, it claims the
    item as :go and the offer do (fetched first, committed and pushed)."""
    other, item, origin = clones
    assert typed(monkeypatch, capsys, str(item), prompt) == {"systemMessage": "Claimed: doing, pushed."}  # let through
    assert "status: doing" in item.read_text()
    assert "status: doing" in git(origin, "show", "main:work/001-a.md")
    assert claude.read_states()[str(item)]["state"] == "answering"
    rows = [json.loads(line) for line in (tmp_path / "vault" / "goes" / f"{this_host()}.jsonl").read_text().splitlines()]
    assert [(r["item"], r["kind"]) for r in rows] == [("projects/work/001-a.md", "single")]


def test_go_typed_into_a_live_session_on_an_item_the_other_machine_gave_its_go_is_blocked(clones, monkeypatch,
                                                                                         capsys):
    """The Decide (auto-picked: block): Claude never sees the go, and the
    reason shows in the session, as the offer starts nothing."""
    other, item, origin = clones
    from hill.go import claim
    from datetime import date
    claim(other, {"status": "doing", "since": date.today()}, lambda meta: meta.get("status") == "ready", "go there")
    before, log = item.read_text(), git(item.parents[1], "log", "--oneline")
    said = typed(monkeypatch, capsys, str(item), "go")
    assert said is not None and said["decision"] == "block"
    assert "the other machine gave its go first" in said["reason"]
    assert item.read_text() == before and git(item.parents[1], "log", "--oneline") == log
    assert claude.read_states().get(str(item), {}).get("state") != "answering"  # Claude answers nothing


def test_go_typed_into_a_live_session_on_an_open_item_claims_it(clones, monkeypatch, capsys):
    """As the offer's go on an open item (work/134)."""
    other, item, origin = clones
    item.write_text(READY.replace("status: ready", "status: open"))
    git(item.parents[1], "commit", "-q", "-am", "open")
    git(item.parents[1], "push", "-q")
    assert typed(monkeypatch, capsys, str(item), "go") == {"systemMessage": "Claimed: doing, pushed."}
    assert "status: doing" in git(origin, "show", "main:work/001-a.md")


def test_go_typed_into_a_live_session_that_cant_push_its_claim_says_so(clones, monkeypatch, capsys):
    """work/145: a claim kept here, committed and not pushed, is the case
    where the other machine may start a second session on the item: the
    go says so, and that ./sync --pull pushes it, and lets the prompt
    through."""
    other, item, origin = clones
    origin.rename(origin.with_name("gone.git"))  # offline, as far as git can tell
    said = typed(monkeypatch, capsys, str(item), "go")
    assert said is not None and "decision" not in said
    assert said["systemMessage"].startswith("Claimed here, not pushed (")
    assert said["systemMessage"].endswith("): ./sync --pull pushes it.")
    assert "status: doing" in git(item.parents[1], "show", "HEAD:work/001-a.md")
    assert claude.read_states()[str(item)]["state"] == "answering"


@pytest.mark.parametrize("prompt, status", [("let's go", "ready"), ("go on", "ready"), ("go", "doing")])
def test_only_go_alone_on_an_item_waiting_on_it_claims_anything(clones, monkeypatch, capsys, prompt, status):
    """Any other prompt, and a go on an item :work already claimed (it
    reads doing), claims nothing and fetches nothing: the hook reads the
    prompt's text first, then the item's frontmatter."""
    other, item, origin = clones
    if status != "ready":
        item.write_text(READY.replace("status: ready", f"status: {status}"))
        git(item.parents[1], "commit", "-q", "-am", status)
    item.write_text(item.read_text().replace("---\n# ", "session: s1\n---\n# ", 1))  # the session's own, at its first question
    before, log = item.read_text(), git(item.parents[1], "log", "--oneline")
    monkeypatch.setattr(hill.go, "_git", lambda *a, **k: pytest.fail("git ran"))
    assert typed(monkeypatch, capsys, str(item), prompt) is None
    assert item.read_text() == before and git(item.parents[1], "log", "--oneline") == log
    assert claude.read_states()[str(item)]["state"] == "answering"


def test_the_prompt_hook_has_time_for_a_claim():
    """A claim runs git up to GIT_SECONDS per command (fetch, commit, push,
    and a fetch again when the push loses), before Claude answers."""
    settings = json.loads(claude._settings().read_text())
    timeout = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["timeout"]
    assert timeout >= 4 * hill.go.GIT_SECONDS


# A session palace didn't open (a desk session, a terminal's) that is live
# on the item (desk work/206): its `session:` is live in Claude
# Code's sessions folder, so palace neither resumes it nor gives it a go.

HELD = "deskheld-session"


def live(session=HELD, name="quantum-circuits-bf", status="busy", pid=None, cwd="/x"):
    """Claude Code's file for a session running on this machine, under the
    test's CLAUDE_CONFIG_DIR: this test's own pid, which lives, by default."""
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    pid = os.getpid() if pid is None else pid
    (folder / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": session, "cwd": cwd,
                                                    "status": status, "name": name}))


def dead_pid():
    proc = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
    return int(proc.stdout)


def test_live_sessions_are_those_whose_pid_lives(tmp_path):
    live()
    live(session="gone", pid=dead_pid())
    (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "sessions" / "junk.json").write_text("{not json")
    found = claude._live_sessions()
    assert set(found) == {HELD} and found[HELD]["name"] == "quantum-circuits-bf" and found[HELD]["status"] == "busy"


def test_held_by_names_a_live_session_on_the_item_that_isnt_ours(item):
    key = str(item)
    claude._write_item_session(key, HELD)
    assert claude._held_by(key) is None  # not live
    live()
    assert claude._held_by(key)["id"] == HELD
    assert claude._held_by(key, own={HELD}) is None  # palace's own
    assert claude._holder(claude._held_by(key)) == "session deskheld (quantum-circuits-bf)"
    live(name="")
    assert claude._holder(claude._held_by(key)) == "session deskheld"


def test_the_pane_never_resumes_a_session_live_in_another_process(item, tmp_path):
    key = str(item)
    claude._write_item_session(key, HELD)
    t = claude.transcript(str(item.parents[1]), HELD)
    t.parent.mkdir(parents=True)
    t.write_text("")
    live()
    shown, started = pane(item, item.parents[1], "what now\n\n", tmp_path)
    assert "Session deskheld (quantum-circuits-bf) holds it, live on this machine" in shown
    assert "Type a question" not in shown
    assert started is None and claude.item_session(key) == HELD


def test_each_ret_at_a_held_item_says_again_who_holds_it_and_how(item, tmp_path):
    """Pierre, 2026-11-19: the refusal said "it is" without much detail. Each
    Ret restates the holder, where it runs, its pid and whether it's at work."""
    claude._write_item_session(str(item), HELD)
    live(cwd="/home/someone/projects/quantum-circuits")
    shown, started = pane(item, item.parents[1], "\n\n", tmp_path)
    assert "It still is." not in shown
    assert shown.count("Session deskheld (quantum-circuits-bf) still holds it, live on this machine") == 2
    assert "at work, in /home/someone/projects/quantum-circuits, pid %d" % os.getpid() in shown
    assert started is None


def test_the_offer_looks_for_a_live_holder_again_at_its_ret(item, monkeypatch):
    claude._write_item_session(str(item), HELD)
    monkeypatch.setattr("builtins.input", lambda *a: (live(), "what now")[1])  # it starts while the offer waits
    assert claude._offer(str(item), str(item.parents[1]), ["claude"]) == []
    assert claude.item_session(str(item)) == HELD  # nothing written


def test_go_typed_into_a_session_on_an_item_another_live_session_holds_is_blocked(clones, monkeypatch, capsys):
    other, item, origin = clones
    claude._write_item_session(str(item), HELD)
    live()
    before = item.read_text()
    monkeypatch.setattr(hill.go, "claim", lambda *a, **k: pytest.fail("claimed"))
    said = typed(monkeypatch, capsys, str(item), "go")
    assert said is not None and said["decision"] == "block"
    assert "Session deskheld (quantum-circuits-bf) holds it, live on this machine" in said["reason"]
    assert item.read_text() == before


def test_agent_names_an_item_by_number_and_a_project_as_its_desk():
    assert claude._agent_name("/home/p/projects/hill/work/141-desk-anchor.md") == "hill/141"
    assert claude._agent_name("/home/p/projects/hill") == "hill/desk"  # work/141
    assert claude.key_name("/home/p/projects/hill") == "hill"  # what palace shows stays the project
