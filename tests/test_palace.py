import asyncio
import importlib.metadata
import inspect
import json
import threading
import time
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from rich.cells import cell_len
from rich.style import Style
from textual import events
from textual.geometry import Size
from textual.worker import WorkerCancelled

import hill
import hill.app
import hill.asked
import hill.job
import hill.stuck
import hill.sync
import hill_client
from keyline import Keyline
from mdvault import Note
from hill import claude
from hill.app import APP_KEYS, COMMANDS, HELP, TICKED, UNTICKED, NotesScreen, NotesTree, PalaceApp, read_sync
from hill.config import PROFILE, README
from hill.restart import LOOP, RESTART, RESTART_ALL, CodeWatch, own_files
from hill.side import FOCUSED, heading
from hill.sync import Commit, done_states, git_stamp, git_state, last_commits, sync_vault, to_push


RUN_PROGRAM = PalaceApp.run_program
"""The real one, which the tests otherwise replace (env)."""


@pytest.fixture
def env(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "projects").mkdir(parents=True)
    (vault / "Root.md").write_text("---\ntitle: Root\n---\nStart here.\n\n[[Projects]]\n")
    (vault / "Projects.md").write_text("# Local projects\n\n[[garden]]\n")
    (vault / "projects" / "garden.md").write_text("---\ntags: [project]\n---\n# garden\n\nListed in [[Projects]].\n")
    micro = tmp_path / "micro"
    micro.mkdir()
    monkeypatch.setenv("PALACE_VAULT", str(vault))
    monkeypatch.setenv("MICRO_CONFIG_HOME", str(micro))
    monkeypatch.setenv("PALACE_CONFIG_HOME", str(tmp_path / "palace"))
    # Never start real programs from the tests.
    launched, cwds = [], []

    def record(self, argv, cwd=None, then=None):
        launched.append(argv)
        cwds.append(cwd)
        if then is not None:
            then()  # the program has exited

    monkeypatch.setattr(PalaceApp, "run_program", record)
    return SimpleNamespace(root=tmp_path, launched=launched, cwds=cwds)


class FakeStrip:
    """Stands in for hill-ops's channel: records palace's hello and what it
    sends, and holds palace's handlers so a test can talk back."""

    def __init__(self):
        self.hello = None
        self.sent = []
        self.handlers = {}

    def from_env(self, app, profile, keys, commands=(), help=(), docs=None, tree=(), version=None, tabs=None):
        self.hello = (app, profile, keys)
        self.commands, self.help, self.docs, self.tree, self.version = commands, help, docs, tree, version
        self.tabs = tabs
        return self

    def asked(self):
        return [params for method, params in self.sent if method == "ask"]

    def on(self, method, handler):
        self.handlers[method] = handler

    def on_hello(self, handler):
        self.handlers["hello"] = handler  # a test calls it as the client would, at each hello

    def send(self, method, **params):
        self.sent.append((method, params))

    async def run(self):
        pass  # the real one stays connected; drive() waits for palace's workers


@pytest.fixture
def scripts(env):
    """The folder has ~/projects's sync and scan scripts, which do nothing."""
    for name in ("sync", "scan"):
        script = env.root / "vault" / name
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)


@pytest.fixture
def strip(monkeypatch):
    """palace running inside hill-ops."""
    fake = FakeStrip()
    monkeypatch.setattr(hill.app, "Client", fake)
    return fake


def drive(*keys, size=(110, 36), typing=(), place=False):
    """Run palace, pressing keys; a callable among them is called with the
    app instead, or with the app and the pilot if it takes both (and
    awaited, if it's async). Each run starts on the first note, unless
    `place`: then where the run before left it."""
    if not place:
        (hill.app.state_home() / hill.app.PLACE).unlink(missing_ok=True)
    result = {}

    async def go():
        app = PalaceApp()
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            for key in keys:
                if callable(key):
                    done = key(app, pilot) if len(inspect.signature(key).parameters) == 2 else key(app)
                    if inspect.isawaitable(done):
                        await done
                elif key.startswith("type:"):
                    await pilot.press(*key[5:])
                else:
                    await pilot.press(key)
                await pilot.pause()
            await _workers_done(app)
            await pilot.pause()
            notes = app.get_screen_notes()
            tree = notes.query_one(NotesTree)
            result["titles"] = [
                str(node.label).split("  ")[0]
                for node in _walk(tree.root)
                if isinstance(node.data, Note)
            ]
            result["current"] = notes.current.title if notes.current else None
            result["header"] = str(notes.query_one("#header").render())
            result["preview_title"] = str(notes.query_one("#preview-title").render())
            result["preview"] = notes.query_one("#preview").source
            result["calendar_hidden"] = notes.query_one("#calendar-pane").has_class("-hidden")
            result["preview_hidden"] = notes.query_one("#preview-pane").has_class("-hidden")
            result["active_keys"] = [k.id for k in notes.query(Keyline) if k.has_class("-active")]
            result["list_keys"] = [k.label for k in notes.query_one("#list-keys", Keyline).keys]
            result["running"] = app.is_running
            result["return_code"] = app.return_code
            result["visible"] = [(d, label) for d, label in _visible(tree.root)]
            result["dots"] = _dots(tree)
            result["in_map"] = notes.in_map
            if notes.in_map:
                result["map"] = [(d, label) for d, label in _visible(notes.query_one("#map").root)]

    asyncio.run(go())
    return result


async def _workers_done(app):
    """Wait for palace's workers. One a newer exclusive one cancelled, such
    as a git poll on a short interval, is done too; one that failed fails."""
    for result in await asyncio.gather(*(worker.wait() for worker in app.workers), return_exceptions=True):
        if isinstance(result, BaseException) and not isinstance(result, WorkerCancelled):
            raise result


def sessions(states, **entry):
    """Claude's sessions as their hooks leave them, each `{key: state}`, then
    read as palace does every second."""
    def act(app):
        for key, state in states.items():
            claude._write_text(claude.state_file(key), json.dumps({"key": key, "state": state, "pane": "%9"} | entry))
        app.check_claude()
    return act


def _line(node):
    """A line as the list draws it, but with two spaces before its marks
    rather than the room up to the border: its * and dot, its label, its
    marks."""
    screen = node.tree.screen
    marks = screen.line_marks(node)[0].plain
    return screen.line_left(node).plain + str(node.label) + (f"  {marks}" if marks else "")


def _dots(tree):
    """Each note's mark in the list, by its title, as the mark whose colour
    it has, *grey* for a sample's, else the mark itself (a dropped item's
    hole); the notes without one are left out. A coloured mark must be its
    status's glyph (GLYPHS, work/162), a sample's SAMPLE_GLYPH, else "?"."""
    from hill.app import GLYPHS, SAMPLE_GLYPH
    screen = tree.screen
    by_style = {style: mark for mark, style in screen.mark_styles().items()} | {"dim": "grey"}
    glyphs = GLYPHS | {"grey": SAMPLE_GLYPH}
    dots = {}
    for node in _walk(tree.root):
        left = screen.line_left(node)[1:-1]
        if left.plain.strip():
            mark = by_style.get(str(left.spans[0].style)) if left.spans else None
            dots[str(node.label)] = (mark if left.plain == glyphs[mark] else "?") if mark else left.plain
    return dots


def _visible(node, depth=0):
    yield depth, _line(node)
    if node.is_expanded:
        for child in node.children:
            yield from _visible(child, depth + 1)


def _walk(node):
    for child in node.children:
        yield child
        yield from _walk(child)


def test_lists_notes_with_folders_and_tags(env):
    result = drive()
    assert result["titles"] == ["garden", "Projects", "Root"]  # folders first
    assert "3 notes" in result["header"] and "not in git" in result["header"]


def test_work_items_are_marked_by_status_and_their_folders(env):
    vault = env.root / "vault"
    (vault / "projects" / "work").mkdir()
    for name, status in [("001-ask", "waiting"), ("002-done", "done"), ("003-go", "ready"),
                         ("004-job", "running"), ("005-plain", "open"), ("006-more", "waiting"),
                         ("007-gone", "dropped")]:
        (vault / "projects" / "work" / f"{name}.md").write_text(f"---\nstatus: {status}\n---\n")
    result = drive()
    visible = result["visible"]
    counts = "  ○ 1 open  ▶ 1 ready  □ 2 waiting  ◐ 1 running"  # not done or dropped ones
    assert (1, "☐ projects/" + counts) in visible
    assert (2, "work/" + counts) in visible
    # The status's glyph before the title, in its colour; no word for it (work/162).
    for line in [" □ 001-ask", " ✓ 002-done", " ▶ 003-go", " ◐ 004-job", " ○ 005-plain", " \U0001F573️ 007-gone"]:
        assert (3, line) in visible
    assert result["dots"] == {"001-ask": "waiting", "002-done": "done", "003-go": "ready", "004-job": "running",
                              "005-plain": "open", "006-more": "waiting", "007-gone": "\U0001F573️"}
    # A closed folder still says what it holds.
    visible = drive("up", "enter")["visible"]
    assert (2, "work/" + counts) in visible
    assert not any("001-ask" in label for _, label in visible)


def test_only_work_items_get_marks(env, strip):
    vault = env.root / "vault"
    (vault / "projects" / "work").mkdir()
    (vault / "projects" / "work" / "001-ask.md").write_text("---\nstatus: waiting\n---\n")
    (vault / "projects" / "work" / "notes.md").write_text("---\nstatus: open\n---\n")
    decide = "## Before\n- [ ] Decide: this?\n"
    (vault / "projects" / "pattern.md").write_text(f"---\nstatus: open\n---\n{decide}")
    result = drive()
    visible = result["visible"]
    assert (2, "   pattern") in visible  # blank columns: titles line up with a work item's
    assert (3, "   notes") in visible
    assert (3, " □ 001-ask") in visible
    assert result["dots"] == {"001-ask": "waiting"}
    assert drive(command("status open"))["titles"] == []


def test_a_sample_shows_grey_and_counts_nowhere(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "001-ask.md").write_text("---\nstatus: waiting\n---\n")
    (work / "002-beds-sample.md").write_text("---\nstatus: waiting\n---\n## Before\n- [ ] Decide: this?\n")
    (work / "003-old-sample.md").write_text("---\nstatus: done\n---\n")
    result = drive()
    visible = result["visible"]
    assert (2, "work/  □ 1 waiting") in visible
    assert (3, " ◌ 002-beds-sample  sample 1❓") in visible
    assert (3, " ◌ 003-old-sample  sample") in visible
    assert result["dots"] == {"001-ask": "waiting", "002-beds-sample": "grey", "003-old-sample": "grey"}
    assert drive(command("status waiting"))["titles"] == ["001-ask"]
    assert drive(command("status decide"))["titles"] == []
    from hill import app, claude
    assert claude.talk_key({"path": str(work / "002-beds-sample.md"), "cwd": str(work.parent)}) == str(work.parent)
    assert not app.WORK_ITEM.search("projects/work/002-beds-sample.md")


def test_the_scan_marks_due_items_and_dead_jobs(env, strip, work_scan, scripts):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    for name, status in [("001-ask", "waiting"), ("002-go", "ready"), ("003-job", "running"), ("004-later", "waiting")]:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n---\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [
        {"path": "projects/work/001-ask.md", "due": True},
        {"path": "projects/work/003-job.md", "due": True, "job": {"state": "dead", "detail": "pid 7 gone"}},
        {"path": "projects/work/004-later.md", "due": False},
        {"path": "elsewhere/work/001-x.md", "due": True},  # not in this vault
    ]}))
    visible = drive()["visible"]
    counts = "  ▶ 1 ready  □ 2 waiting  ◐ 1 running  ⏳ 1 due  🤍 1 dead"
    assert (2, "work/" + counts) in visible
    for line in [" □ 001-ask  due⏳", " ▶ 002-go", " ◐ 003-job  🤍", " □ 004-later"]:
        assert (3, line) in visible
    assert drive(command("status dead"))["titles"] == ["003-job"]
    assert drive(command("status due"))["titles"] == ["001-ask"]


def test_palace_scans_again_when_an_item_changes(env, strip, work_scan):
    vault = env.root / "vault"
    work = vault / "projects" / "work"
    work.mkdir()
    item = work / "003-job.md"
    item.write_text("---\nstatus: running\njob: mac:pid:gone\n---\n")
    # The scan as ~/projects has it, in short: the item's job is dead while
    # its file says so; and how many times it ran.
    script = vault / "scan"
    script.write_text(f"#!{sys.executable}\n" + inspect.cleandoc(f"""
        import json, time
        from pathlib import Path
        dead = "gone" in Path({str(item)!r}).read_text()
        job = {{"state": "dead" if dead else "alive"}}
        scanned = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        Path({str(work_scan)!r}).write_text(json.dumps({{"scanned": scanned, "host": "mac",
            "items": [{{"path": "projects/work/003-job.md", "job": job}}]}}))
        with open("ran", "a") as f:
            f.write("ran\\n")
        """) + "\n")
    script.chmod(0o755)
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"scanned": "2026-01-01T00:00:00Z", "host": "mac", "items": [
        {"path": "projects/work/003-job.md", "job": {"state": "alive"}}]}))
    seen = []

    async def poll(app):
        notes = app.get_screen_notes()
        for change in [None, None, "---\nstatus: running\njob: mac:pid:back\n---\n"]:
            if change:
                item.write_text(change)
            notes.poll_git()
            await _workers_done(app)
            await asyncio.sleep(0.05)
            seen.append((notes.scan.get(item.resolve()), (vault / "ran").read_text().count("ran")))

    drive(poll)
    # The item is newer than the last scan: palace scans, and marks it 🤍;
    # once, until it changes again; then the mark goes.
    assert seen == [("dead", 1), ("dead", 1), (None, 2)]


def test_a_job_that_dies_or_restarts_scans_again(tmp_path):
    root = tmp_path / "projects"
    (root / "x" / "work").mkdir(parents=True)
    (root / "x" / "work" / "001-a.md").write_text("---\nstatus: running\n---\n")
    pidfile = tmp_path / "job.pid"
    pidfile.write_text(f"{os.getpid()}\n")
    past = time.time() - 60
    os.utime(root / "x" / "work" / "001-a.md", (past, past))
    os.utime(pidfile, (past, past))
    scanned = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def state(pid, job=f"mac:pid:{pidfile}", host="mac"):
        return {"scanned": scanned, "host": host, "items": [
            {"path": "x/work/001-a.md", "job": {"state": "alive", "detail": f"pid {pid}", "name": job}}]}

    assert hill.app.rescan_sign(root, state(os.getpid())) is None
    assert hill.app.rescan_sign(root, {"items": []}) is None  # no scan to compare with
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    assert hill.app.rescan_sign(root, state(dead.pid))[1] == (dead.pid,)
    assert hill.app.rescan_sign(root, state(dead.pid, host="build-box")) is None  # not this host's job
    pidfile.write_text(f"{os.getpid()}\n")  # restarted: its pid file is new
    assert hill.app.rescan_sign(root, state(os.getpid())) is not None
    assert hill.app.rescan_sign(root, state(os.getpid(), job="mac:systemd:x.timer")) is None


def _waits_vault(env, work_scan):
    """Items that wait on a day, an item here and in another project, an
    event, a count, several items, and an event with a decision; a loop's
    count of 50 or its failure, and a file that has to say something once;
    and a scan that says so, one item as a scan before atoms said their
    kind, one count as a scan before counts said their n and gte."""
    vault = env.root / "vault"
    work, other = vault / "projects" / "work", vault / "beta" / "work"
    work.mkdir(parents=True)
    other.mkdir(parents=True)
    (other / "005-export.md").write_text("---\nstatus: open\n---\n")
    items = {"001-day": "waiting", "002-item": "waiting", "003-elsewhere": "waiting", "004-event": "waiting",
             "005-count": "running", "006-many": "waiting", "007-ask": "waiting", "008-old-scan": "waiting",
             "009-busy": "doing", "010-loop": "waiting", "011-once": "waiting", "012-old-count": "waiting",
             "049-first": "doing"}
    for name, status in items.items():
        before = "## Before\n- [ ] Decide: this?\n" if name == "007-ask" else ""
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nsince: 2026-10-01\nnext: step\n---\n{before}")

    def item(path, pattern="^status: done"):
        return {"echo": f"{Path(path).name} 0/1", "state": "ripening", "kind": "fileMatches",
                "path": str(path), "pattern": pattern}

    def day(at):
        return {"echo": f"gate {at}", "state": "ripening", "kind": "date", "at": at}

    def event(text):
        return {"echo": f"manual: {text}", "state": "manual", "kind": "manual", "text": text}

    def count(echo, n, gte, pattern):
        return {"echo": echo, "state": "ripening", "kind": "fileMatches", "path": "~/suite.out",
                "pattern": pattern, "n": n, "gte": gte}

    many = [item(work / f"{n:03}-x.md", "^status: (done|dropped)") for n in (61, 62, 63, 64)]
    after = {
        "001-day": [day("2026-10-20"), {"echo": "open since 2026-10-01", "state": "ripe", "kind": "date", "at": "2026-10-01"}],
        "002-item": [item(work / "049-first.md")],
        "003-elsewhere": [item(other / "005-export.md")],
        "004-event": [event("a Timeshift restore on build-box")],
        "005-count": [{"echo": "ledger.jsonl 1/2", "state": "ripening", "kind": "fileLines", "path": "~/l.jsonl",
                       "n": 1, "gte": 2}],
        "006-many": many,
        "007-ask": [event("Pierre's answer to the decision in Before")],
        "008-old-scan": [{"echo": "gate 2026-10-19", "state": "ripening"}],
        "010-loop": [count("suite50.out 7/50", 7, 50, r"^run \d+ "), count("suite50.out 0/1", 0, 1, "FAILED")],
        "011-once": [count("suite.out 0/1", 0, 1, "passed")],
        "012-old-count": [{"echo": "ledger.jsonl 1/2", "state": "ripening", "kind": "fileLines", "path": "~/l.jsonl"}],
    }
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [
        {"path": f"projects/work/{name}.md", "due": False,
         "after": {"state": "not yet", "mode": "any" if name == "010-loop" else "all", "atoms": atoms}}
        for name, atoms in after.items()]}))
    return work


def test_the_list_shows_what_an_item_waits_on(env, strip, work_scan, scripts):
    _waits_vault(env, work_scan)
    visible = drive()["visible"]
    for line in [" □ 001-day  10-20⌛", " □ 002-item  049⌛", " □ 003-elsewhere  …⌛",
                 " □ 004-event  ⌛", " ◐ 005-count  1/2⌛", " □ 006-many  061 062 063 +1⌛",
                 " □ 007-ask  1❓", " □ 008-old-scan  10-19⌛", " □ 010-loop  7/50⌛", " □ 011-once  ⌛",
                 " □ 012-old-count  ⌛", "   049-first"]:
        assert (3, line) in visible, line
    # Folders don't count them: a wait isn't pressing.
    assert (2, "work/  □ 10 waiting  ◐ 1 running  ❓ 1 decide") in visible
    assert drive(command("status after"))["titles"] == [
        "001-day", "002-item", "003-elsewhere", "004-event", "005-count", "006-many", "008-old-scan",
        "010-loop", "011-once", "012-old-count"]


def test_the_overview_words_a_wait_and_puts_it_below_the_rule(env, strip, work_scan, scripts):
    work = _waits_vault(env, work_scan)
    (work / "002-item.md").write_text("---\nstatus: waiting\nsince: 2026-10-01\n---\n")  # no next:
    seen = {}

    def look(app):
        seen["overview"] = [p for m, p in strip.sent if m == "overview"][-1]

    drive(look)
    lines = seen["overview"]["lines"]
    plain = [line if line.get("separator") else "".join(span[0] for span in line["text"]) for line in lines]
    assert plain == [
        {"separator": True, "label": "items"},  # each group named above it (work/131)
        " □ projects 007 007-ask ❓1",  # a decision for you: pressing
        " ◐ projects 005 005-count ⌛1/2",
        {"separator": True, "label": "later"},
        "   projects 009 009-busy",
        "   projects 049 049-first",
        " ○ beta 005 005-export",  # open
        " □ projects 008 008-old-scan ⌛10-19",  # soonest day first
        " □ projects 001 001-day ⌛10-20",
        " □ projects 002 002-item ⌛049",
        " □ projects 003 003-elsewhere ⌛…",
        " □ projects 004 004-event ⌛",
        " □ projects 006 006-many ⌛061 062 063 +1",
        " □ projects 010 010-loop ⌛7/50",  # under any:, the first atom
        " □ projects 011 011-once ⌛",  # a target of 1: nothing to count
        " □ projects 012 012-old-count ⌛",  # a scan that didn't say n and gte
    ]
    help = {line["id"].rpartition("/")[2]: _help_of(line) for line in lines if not line.get("separator")}
    assert help["007-ask.md"] == "Waits for your answer.\nNext: step"
    assert help["005-count.md"] == "Waits for something to finish.\nWaits for ledger.jsonl 1/2.\nNext: step"
    assert help["001-day.md"] == "Waits until 2026-10-20.\nNext: step"
    assert help["002-item.md"] == "Waits on 049."
    assert help["003-elsewhere.md"] == "Waits on beta 005.\nNext: step"
    assert help["004-event.md"] == "Waits for a Timeshift restore on build-box.\nNext: step"
    assert help["006-many.md"] == "Waits on 061, on 062, on 063, on 064.\nNext: step"
    assert help["010-loop.md"] == "Waits for suite50.out 7/50.\nNext: step"
    # Bold for what to read first (work/185): the standing, then the label Next:, the rest plain.
    spans = {line["id"].rpartition("/")[2]: line["help"] for line in lines if not line.get("separator")}
    assert spans["005-count.md"] == [["Waits for something to finish.", "bold"], ["\n", ""],
                                     ["Waits for ledger.jsonl 1/2.", ""], ["\n", ""], ["Next: ", "bold"], ["step", ""]]
    assert spans["002-item.md"] == [["Waits on 049.", "bold"]]


def test_a_line_packs_its_marks_against_the_border_and_gives_them_up_when_narrow(env, strip, work_scan, scripts):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    decide = "## Before\n- [ ] Decide: this?\n- [ ] Decide: that?\n"
    for name, status in [("001-parks", "waiting"), ("002-due", "waiting"), ("003-dead", "running"),
                         ("004-asks", "waiting"), ("049-first", "doing")]:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n---\n" + (decide if name == "001-parks" else ""))
    waits = {"state": "not yet", "mode": "all", "atoms": [
        {"echo": "049-first.md 0/1", "state": "ripening", "kind": "fileMatches",
         "path": str(work / "049-first.md"), "pattern": "^status: done"}]}
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [
        {"path": "projects/work/001-parks.md", "due": False, "after": waits},
        {"path": "projects/work/002-due.md", "due": True},
        {"path": "projects/work/003-dead.md", "due": True, "job": {"state": "dead"}}]}))
    seen = {}

    def look(name):
        def act(app):
            notes = app.get_screen_notes()
            tree = notes.query_one("#notes", NotesTree)
            nodes = {str(node.label): node for node in _walk(tree.root)
                     if isinstance(node.data, Note) and "/work/" in node.data.relpath}
            seen[name] = {label: tree.render_label(node, Style(), Style()).plain for label, node in nodes.items()}
            seen[name, "widths"] = {label: tree.get_label_width(node) for label, node in nodes.items()}
            seen[name, "rooms"] = [notes.line_marks(nodes["001-parks"], room)[0].plain for room in (13, 12, 8, 4, 1)]
            seen[name, "due"] = [notes.line_marks(nodes["002-due"], room)[0] for room in (5, 4)]
        return act

    since = time.time() - 12 * 60 - 5
    talk = sessions({str(work / "001-parks.md"): "idle", str(work / "004-asks.md"): "asks"}, since=since)
    drive(talk, look("wide"))
    drive(talk, look("narrow"), size=(60, 36))
    wide = seen["wide"]
    # The timer, then N❓, then the hourglass, each number left of its symbol,
    # packed and ending at the pane's border; an absent mark takes no room.
    assert wide["001-parks"].startswith("*□ 001-parks  ") and wide["001-parks"].endswith(" 12m 2❓ 049⌛")
    assert wide["002-due"].startswith(" □ 002-due  ") and wide["002-due"].endswith(" due⏳")
    assert wide["003-dead"].endswith(" 🤍")
    assert wide["004-asks"].startswith("*□ 004-asks  ") and wide["004-asks"].endswith(" 12m")
    assert wide["049-first"].rstrip() == "   049-first"
    ends = {cell_len(line) for label, line in wide.items() if label != "049-first"}
    assert len(ends) == 1  # all at the border
    # Narrow: they give way before the title is cut, the timer first, the
    # hourglass's own mark last; and never count in the list's width.
    narrow = seen["narrow"]
    assert cell_len(narrow["001-parks"]) < cell_len(wide["001-parks"])
    assert narrow["001-parks"].startswith("*□ 001-parks  ")
    assert seen["narrow", "widths"] == seen["wide", "widths"] == {
        "001-parks": 12, "002-due": 10, "003-dead": 11, "004-asks": 11, "049-first": 12}
    assert seen["wide", "rooms"] == ["12m 2❓ 049⌛", "2❓ 049⌛", "049⌛", "⌛", ""]
    # A due item says so, in the ready red so it shows, and the word gives
    # way before the hourglass.
    due, narrowed = seen["wide", "due"]
    assert due.plain == "due⏳" and "bold" in str(due.spans[0].style)
    assert narrowed.plain == "⏳"


def test_open_decisions_show_after_the_mark(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    before = "## Before\n- [ ] Decide: this?\n- [x] Decided 2026-10-05: that (Pierre)\n- [ ] Decide: or so?\n"
    (work / "001-ask.md").write_text(f"---\nstatus: waiting\n---\n{before}")
    (work / "002-one.md").write_text("---\nstatus: waiting\n---\n## Before\n- [ ] Decide: one?\n")
    (work / "003-none.md").write_text("---\nstatus: ready\n---\n## Before\n- [x] Decided 2026-10-05: yes\n")
    visible = drive()["visible"]
    assert (2, "work/  ▶ 1 ready  □ 2 waiting  ❓ 3 decide") in visible
    for line in [" □ 001-ask  2❓", " □ 002-one  1❓", " ▶ 003-none"]:
        assert (3, line) in visible
    assert drive(command("status decide"))["titles"] == ["001-ask", "002-one"]


def test_the_overview_lists_what_waits_on_you_and_a_pick_selects_it(env, strip, work_scan, scripts):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    items = [("001-ask", "waiting"), ("002-go", "ready"), ("003-job", "running"), ("004-busy", "doing"),
             ("005-later", "open"), ("006-talks", "doing")]
    for name, status in items:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nnext: the next step\n---\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"scanned": "2026-10-05T16:43:00Z", "host": "mac", "items": [
        {"path": "projects/work/003-job.md", "due": True, "job": {"state": "dead"}},
        {"path": "projects/work/001-ask.md", "due": True},
    ]}))
    seen = {}

    def pick(app):
        seen["overview"] = [p for m, p in strip.sent if m == "overview"][-1]
        strip.handlers["overview.pick"]({"id": "projects/work/002-go.md"})

    result = drive(sessions({str(work / "004-busy.md"): "idle", str(work / "006-talks.md"): "asks"}), pick)
    overview = seen["overview"]
    plain = [line if line.get("separator") else "".join(span[0] for span in line["text"])
             for line in overview["lines"]]
    assert plain == [
        {"separator": True, "label": "sessions"},  # each group named above it (work/131)
        "*  projects 006 006-talks asks",  # the sessions first
        "*  projects 004 004-busy",  # doing has no mark; its session puts it here
        {"separator": True, "label": "your go"},
        "go: 1 here (1 due)",  # your go's group (work/118), its heading (work/119): no where, so no :go all
        " □ projects 001 001-ask due⏳",
        {"separator": True, "label": "items"},
        " ◐ projects 003 003-job 🤍",
        " ▶ projects 002 002-go",
        {"separator": True, "label": "later"},
        " ○ projects 005 005-later",  # open, below the rule
    ]
    assert [line.get("id") for line in overview["lines"]][:6] == [
        None, "projects/work/006-talks.md", "projects/work/004-busy.md", None, ":go all", "projects/work/001-ask.md"]
    assert _help_of(overview["lines"][5]) == "Your turn.\nNext: the next step"
    assert overview["title"] == "Overview" and overview["verb"] == "select"
    assert "last scan" in overview["where"] and overview["where"].endswith(" on mac")
    assert result["current"] == "002-go"
    # It's sent again only when it changed.
    assert len([m for m, _ in strip.sent if m == "overview"]) == 2  # before the sessions, and after


def test_palace_sends_its_overview_again_after_saying_hello_again(env, strip, work_scan, scripts):
    # hill-ops starts a fresh peer at each hello, with no overview, so palace
    # sends the same one again, unchanged (work/128).
    _waits_vault(env, work_scan)
    seen = {}

    def reconnect(app):
        seen["before"] = [p for m, p in strip.sent if m == "overview"]
        strip.sent.clear()
        strip.handlers["hello"]()

    drive(reconnect)
    assert seen["before"]
    assert [p for m, p in strip.sent if m == "overview"][:1] == seen["before"][-1:]


def test_the_list_and_the_overviews_cursor_keep_their_own_places(env, strip, work_scan, scripts):
    """Only a pick crosses (work/142): a move in the list tells hill-ops
    nothing, palace takes no cursor moves, and a pick selects as before."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    for name in ("001-one", "002-two", "003-three"):
        (work / f"{name}.md").write_text("---\nstatus: waiting\n---\n")
    seen = {}

    def pick(app):
        seen["moved"] = app.get_screen_notes().current.title
        strip.handlers["overview.pick"]({"id": "projects/work/003-three.md"})

    result = drive("down", pick)
    assert seen["moved"] == "002-two"
    assert [m for m, _ in strip.sent if m == "overview.select"] == []
    assert "overview.cursor" not in strip.handlers
    assert result["current"] == "003-three"


def test_the_overview_zooms_like_the_list_and_shows_sessions_on_projects(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma"):
        (vault / project / "work").mkdir(parents=True)
        (vault / project / "README.md").write_text(f"# {project}\n")
        (vault / project / "work" / "001-wait.md").write_text("---\nstatus: waiting\n---\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    seen = []

    def look(app):
        overview = [p for m, p in strip.sent if m == "overview"][-1]
        seen.append((overview["where"], [line if line.get("separator") else "".join(span[0] for span in line["text"])
                                         for line in overview["lines"]], [line.get("id") for line in overview["lines"]]))

    # A session on beta that has idled for 12 minutes, and one on gamma
    # that has asked for 5.
    now = time.time()
    idles = sessions({str(vault / "beta"): "idle"}, since=now - 12 * 60 - 5)
    asks = sessions({str(vault / "gamma"): "asks"}, since=now - 5 * 60 - 5)

    def talk(app):
        idles(app)
        asks(app)

    for style in ("only", "top"):
        settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": style}}))
        drive(talk, look, lambda app: app.select_item("beta/README.md"), "z", look, "z", look)
    unzoomed, only, back, _, top, _ = seen
    # The sessions come first, the longest wait first, zoomed or not, and
    # whichever project they're on.
    active = [{"separator": True, "label": "sessions"}, "*  beta 12m", "*  gamma asks 5m",
              {"separator": True, "label": "items"}]
    assert unzoomed[1] == active + [" □ alpha 001 001-wait", " □ beta 001 001-wait", " □ gamma 001 001-wait"]
    assert unzoomed[2][1:3] == ["beta/README.md", "gamma/README.md"]
    # gamma, with a session, joins the zoom on beta.
    assert only[1] == active + [" □ beta 001 001-wait", " □ gamma 001 001-wait"] and "zoomed on 2" in only[0]
    assert back == unzoomed
    assert top[1] == active + [" □ beta 001 001-wait", " □ gamma 001 001-wait",
                               {"separator": True, "label": "other projects"}, " □ alpha 001 001-wait"]
    assert "zoomed" not in top[0]
    # The session ends, and its line goes.
    result = []
    drive(talk, lambda app: claude.state_file(str(vault / "gamma")).unlink(), lambda app: app.check_claude(),
          lambda app: result.append([p for m, p in strip.sent if m == "overview"][-1]))
    assert not any("gamma asks" in "".join(span[0] for span in line.get("text", [])) for line in result[0]["lines"])


def test_the_overview_shows_doing_then_open_items_below_a_rule_oldest_first(env, strip, monkeypatch):
    vault = env.root / "vault"
    items = {"alpha": [("001-new", "open", "2026-10-09"), ("002-old", "open", "2026-10-01"),
                       ("003-wait", "waiting", "2026-10-02"), ("004-busy", "doing", "2026-10-08")],
             "beta": [("001-other", "open", "2026-09-01"), ("002-busy", "doing", "2026-10-09")]}
    for project, notes in items.items():
        (vault / project / "work").mkdir(parents=True)
        (vault / project / "README.md").write_text(f"# {project}\n")
        for name, status, since in notes:
            (vault / project / "work" / f"{name}.md").write_text(f"---\nstatus: {status}\nsince: {since}\n---\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    seen = []

    def look(app):
        overview = [p for m, p in strip.sent if m == "overview"][-1]
        seen.append([line if line.get("separator") else "".join(span[0] for span in line["text"])
                     for line in overview["lines"]])
        seen.append(overview.get("focus"))

    drive(look, command("tick alpha"), "z", look)
    unzoomed, unfocused, zoomed, focus = seen
    # The strip's Claude hears the zoom, to pick what's next among those projects.
    assert unfocused is None and focus == "zoomed on alpha"
    assert unzoomed == [{"separator": True, "label": "items"}, " □ alpha 003 003-wait", {"separator": True, "label": "later"},
                        "   alpha 004 004-busy", "   beta 002 002-busy",
                        " ○ beta 001 001-other", " ○ alpha 002 002-old", " ○ alpha 001 001-new"]
    # Zoomed, only the ticked projects' items in progress.
    assert zoomed == [{"separator": True, "label": "items"}, " □ alpha 003 003-wait", {"separator": True, "label": "later"},
                      "   alpha 004 004-busy", " ○ alpha 002 002-old", " ○ alpha 001 001-new"]


def test_the_overview_shows_what_sync_could_not_do_first(env, strip, work_scan, scripts):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (env.root / "vault" / "projects" / "README.md").write_text("# projects\n")
    (work / "001-ask.md").write_text("---\nstatus: waiting\n---\n")
    work_scan.parent.mkdir()
    (work_scan.parent / "projects-sync.json").write_text(json.dumps({
        "synced": "2026-10-05T16:43Z", "host": "mac", "pull": True,
        "notes": [{"repo": "projects", "note": "2 uncommitted"}],
        "stuck": [{"repo": "projects", "note": "not pulled: a local change is in a file the pull changes"},
                  {"repo": "~/.claude/skills", "note": "fetch failed"}],
    }))
    seen = {}

    def pick(app):
        seen["overview"] = [p for m, p in strip.sent if m == "overview"][-1]
        strip.handlers["overview.pick"]({"id": _items(seen["overview"]["lines"])[0]["id"]})

    result = drive(pick)
    lines = seen["overview"]["lines"]
    plain = [_plain(line) for line in lines]
    assert plain[:3] == [
        {"separator": True, "label": "sync"},  # its group named above it (work/131)
        " ⚠ projects not pulled: a local change is in a file the pull changes",
        " ⚠ ~/.claude/skills fetch failed",
    ]
    assert plain[3].startswith(" ⚠ sync last ran 2026-10-05 ") and plain[3].endswith(" on mac")
    assert plain[4:] == [{"separator": True, "label": "items"}, " □ projects 001 001-ask"]
    assert lines[1]["id"] == "projects/README.md" and "sync couldn't do this" in _help_of(lines[1])
    assert _help_of(lines[1]).split("\n")[1] == "Once it's fixed, the timer pulls it within 15 minutes, or :sync now."
    assert "\nHas it stopped?" in _help_of(lines[3])
    assert result["current"] == "README"


def test_the_overview_says_a_peer_rows_host_once(env, strip, work_scan, scripts):
    """On the Mac, sync names the server in a copied row's repo and in its note ("server: replica",
    "server: 4 to pull"): the line says it once. A note that names
    another host, or a host its repo doesn't, is shown whole."""
    (env.root / "vault" / "projects" / "README.md").write_text("# projects\n")
    work_scan.parent.mkdir()
    (work_scan.parent / "projects-sync.json").write_text(json.dumps({
        "synced": "2026-10-05T16:43Z", "host": "mac", "pull": True, "notes": [],
        "stuck": [{"repo": "server: replica", "note": "server: 4 to pull"},
                  {"repo": "server: hill", "note": "server: not pulled: server: a local change"},
                  {"repo": "server", "note": "unreachable (server: timed out)"},
                  {"repo": "projects", "note": "server: 2 to pull"},
                  {"repo": "server: lantern-4", "note": "mac: 1 to pull"}],
    }))
    seen = {}

    def look(app):
        seen["overview"] = [p for m, p in strip.sent if m == "overview"][-1]

    drive(look)
    assert [_plain(line) for line in seen["overview"]["lines"]][1:6] == [
        " ⚠ server: replica 4 to pull",
        " ⚠ server: hill not pulled: server: a local change",
        " ⚠ server unreachable (server: timed out)",
        " ⚠ projects server: 2 to pull",
        " ⚠ server: lantern-4 mac: 1 to pull",
    ]


def test_a_repo_sync_could_not_pull_is_marked_on_its_folder(env, strip, work_scan, scripts):
    (env.root / "vault" / "projects" / "README.md").write_text("# projects\n")
    state = work_scan.parent / "projects-sync.json"
    work_scan.parent.mkdir()
    state.write_text(json.dumps({"synced": "2026-10-05T16:43Z", "host": "mac", "stuck": [
        {"repo": "projects", "note": "not pulled: a local change is in a file the pull changes"},
        {"repo": "projects", "note": "3 to pull"},
        {"repo": "~/.claude/skills", "note": "fetch failed"},
    ]}))
    assert (1, "☐ projects/  ⚠ not pulled, 3 to pull") in drive()["visible"]
    # Once sync pulls it, the mark goes.
    state.write_text(json.dumps({"synced": "2026-10-05T16:58Z", "host": "mac", "stuck": []}))
    assert (1, "☐ projects/") in drive()["visible"]


def test_sync_is_late_after_an_hour(work_scan):
    work_scan.parent.mkdir()
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": "2026-10-05T16:43Z", "host": "mac", "stuck": []}))
    then = datetime(2026, 10, 5, 17, 30, tzinfo=timezone.utc)
    assert read_sync(then)["stuck"] == [] and read_sync(then)["late"] is None
    assert read_sync(then + timedelta(hours=1))["late"].endswith(" on mac")
    (work_scan.parent / "projects-sync.json").unlink()
    assert read_sync() == {}


def _stuck_sync(work_scan, rows):
    """projects-sync.json with these stuck rows, as sync writes them since desk work/229."""
    work_scan.parent.mkdir(exist_ok=True)
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "host": "mac", "pull": True,
         "stuck": rows}))


STUCK_ROWS = [{"repo": "server: hill", "note": "server: 14 to pull", "ticks": 6, "since": "2026-12-01T09:15Z",
               "host": "server"},
              {"repo": "lantern", "note": "fetch failed", "ticks": 5, "since": "2026-12-01T09:30Z", "host": "mac"},
              {"repo": "atelier", "note": "3 to pull", "ticks": 3, "since": "2026-12-01T10:00Z", "host": "mac"}]


def test_read_sync_gives_a_chip_per_repo_stuck_four_ticks_or_more(work_scan):
    _stuck_sync(work_scan, STUCK_ROWS)
    chips = read_sync()["chips"]
    assert [(c.repo, c.host, c.ticks, c.fixable) for c in chips] == [("hill", "server", 6, True),
                                                                       ("lantern", "mac", 5, False)]
    assert len(read_sync()["stuck"]) == 3  # the Overview still lists every row


def _chip_click(words):
    async def click(app, pilot):
        header = app.get_screen_notes().query_one("#header")
        at = str(header.render()).index(words)
        await pilot.click(header, offset=(1 + at + 3, 0))
    return click


def test_the_top_line_shows_a_stuck_repos_chip(env, strip, work_scan, scripts, monkeypatch):
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    _stuck_sync(work_scan, STUCK_ROWS)
    header = drive(size=(300, 36))["header"]
    assert header.startswith("⚠ server: hill stuck ×6 · ⚠ lantern stuck ×5 · palace · "), header
    assert "atelier stuck" not in header


def test_past_two_chips_the_top_line_says_how_many_more(env, strip, work_scan, scripts, monkeypatch):
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    rows = [{"repo": f"r{n}", "note": "3 to pull", "ticks": 9 - n, "host": "mac"} for n in range(4)]
    _stuck_sync(work_scan, rows)
    header = drive(size=(300, 36))["header"]
    assert header.startswith("⚠ r0 stuck ×9 · ⚠ r1 stuck ×8 · +2 more · palace · "), header


def test_a_click_on_a_stuck_chip_asks_then_merges_and_pushes_on_its_machine(env, strip, work_scan, scripts,
                                                                            monkeypatch):
    _stuck_sync(work_scan, STUCK_ROWS)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    ran, told = [], []
    monkeypatch.setattr(hill.app.jobs, "run", lambda argv, seconds, stop=None: ran.append(argv) or (0, "To x"))
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(_chip_click("server: hill stuck"), _answer(strip, None), _settle, size=(300, 36))
    assert strip.asked()[-1]["question"] == ("Merge origin into hill on server and push? "
                                             "(integrate, then git push) Ret yes, Esc no")
    assert ran == []  # Esc: nothing
    drive(_chip_click("server: hill stuck"), _answer(strip, "yes"), _settle, size=(300, 36))
    assert ran == [hill.stuck.fix_argv(hill.stuck.Chip("hill", "server", 6, ("14 to pull",), True), "mac")]
    assert told[-1] == "hill on server: merged and pushed; the chip goes at sync's next run"
    assert ("sync_fix(0)", "click", "List") in used(strip)


def test_a_fix_that_fails_says_why_and_tells_hills_log(env, strip, work_scan, scripts, monkeypatch):
    _stuck_sync(work_scan, STUCK_ROWS)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    told = []
    monkeypatch.setattr(hill.app.jobs, "run", lambda argv, seconds, stop=None: (3, "integrate: refused: a clash"))
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(_chip_click("server: hill stuck"), _answer(strip, "yes"), _settle, size=(300, 36))
    assert told[-1] == "hill on server: integrate refused, nothing touched: refused: a clash"
    assert ("error", {"what": "sync fix: integrate refused"}) in strip.sent


def test_at_palaces_usual_width_the_first_chip_is_whole(env, strip, work_scan, scripts, monkeypatch):
    """The bed's list is about 30 columns: the chip comes first, so it isn't cut (work/169)."""
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    _stuck_sync(work_scan, STUCK_ROWS)
    assert "⚠ server: hill stuck ×6" in drive()["header"]


def test_once_pushed_the_chip_says_so_and_a_click_asks_nothing_until_sync_drops_it(env, strip, work_scan, scripts,
                                                                                   monkeypatch):
    _stuck_sync(work_scan, STUCK_ROWS)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    ran = []
    monkeypatch.setattr(hill.app.jobs, "run", lambda argv, seconds, stop=None: ran.append(argv) or (0, ""))

    async def check(app, pilot):
        header = str(app.get_screen_notes().query_one("#header").render())
        assert header.startswith("✓ hill pushed · "), header
        asked = len(strip.asked())
        app.action_sync_fix(0)
        assert len(strip.asked()) == asked and len(ran) == 1
        # sync's next run drops the row: the chip goes, and so does the pushed mark.
        _stuck_sync(work_scan, STUCK_ROWS[1:])
        notes = app.get_screen_notes()
        notes.sync = read_sync()
        notes.update_header()
        assert str(notes.query_one("#header").render()).startswith("⚠ lantern stuck ×5 · "), header
        assert app.sync_fixed == set()

    drive(_chip_click("server: hill stuck"), _answer(strip, "yes"), _settle, check, size=(300, 36))


def test_while_a_runner_run_is_on_the_repo_a_click_waits(env, strip, work_scan, scripts, monkeypatch):
    _stuck_sync(work_scan, STUCK_ROWS)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    monkeypatch.setattr(hill.app, "_work_scan", lambda: {"items": [
        {"path": "hill/work/180-x.md", "job": {"state": "alive", "name": "server:systemd:item-run-cafea8af.service"}}]})
    told, asked = [], len(strip.asked())
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(_chip_click("server: hill stuck"), _settle, size=(300, 36))
    assert len(strip.asked()) == asked
    assert told[-1] == ("hill on server: a runner run is on hill/work/180-x.md now, and a push meanwhile sets it "
                        "aside; click again once it ends")


def test_a_click_on_a_chip_integrate_cant_fix_says_its_note(env, strip, work_scan, scripts, monkeypatch):
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    _stuck_sync(work_scan, STUCK_ROWS)
    ran, told = [], []
    monkeypatch.setattr(hill.app.jobs, "run", lambda argv, seconds, stop=None: ran.append(argv) or (0, ""))
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    asked = len(strip.asked())
    drive(_chip_click("lantern stuck"), _settle, size=(300, 36))
    assert ran == [] and len(strip.asked()) == asked
    assert told[-1] == "lantern on mac: fetch failed: a click can't fix this (integrate and a push can't); the Overview has it"


def test_w_shows_only_work_in_progress(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    for name, status in [("001-ask", "waiting"), ("002-done", "done"), ("003-go", "ready"), ("004-gone", "dropped")]:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n---\n")
    result = drive("w")
    assert result["titles"] == ["001-ask", "003-go"]
    assert "work in progress" in result["header"] and "all notes" in result["list_keys"]
    assert len(drive("w", "w")["titles"]) == 7 and len(drive("w", "escape")["titles"]) == 7
    assert drive(command("status dropped"))["titles"] == ["004-gone"]
    assert drive(command("status ready"))["titles"] == ["003-go"]
    assert len(drive(command("status nonsense"))["titles"]) == 7  # all notes, as before


def test_done_items_hide_after_a_while(env):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    today, old = date.today(), date.today() - timedelta(days=10)
    yesterday = today - timedelta(days=1)
    for name, status, since in [("001-old", "done", old), ("002-new", "done", today),
                                ("003-gone", "dropped", old), ("004-open", "open", old),
                                ("005-undated", "done", None), ("006-yesterday", "done", yesterday)]:
        dated = f"since: {since}\n" if since else ""
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n{dated}---\n")
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()
    shown = {}
    for hide in ["never", "now", "day", "week", "month"]:
        prefs.write_text(json.dumps({"notes": {"hide_done": hide}}))
        shown[hide] = [t for t in drive()["titles"] if t[0] == "0"]
    assert shown == {
        "never": ["001-old", "002-new", "003-gone", "004-open", "005-undated", "006-yesterday"],
        "now": ["004-open"],
        "day": ["002-new", "004-open", "005-undated"],  # until tomorrow, not for 24 hours
        "week": ["002-new", "004-open", "005-undated", "006-yesterday"],  # not in git: its last change counts
        "month": ["001-old", "002-new", "003-gone", "004-open", "005-undated", "006-yesterday"],
    }
    # A search shows them again.
    prefs.write_text(json.dumps({"notes": {"hide_done": "now"}}))
    assert drive("slash", "type:old")["titles"] == ["001-old"]


def test_the_top_line_counts_the_done_items_hidden_and_a_click_shows_them(env, strip):
    """While List → Hide done items hides anything, the top line says how
    many, done and dropped alike, and a click on the words shows just them
    (work/165, finding 2026-11-13-02: the setting was cycled in 8 of its 9
    sessions, as if looking for what went); `:status hidden` too."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    old = date.today() - timedelta(days=10)
    for name, status in [("001-old", "done"), ("002-gone", "dropped"), ("003-open", "open")]:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nsince: {old}\n---\n")
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()

    async def click(app, pilot):
        header = app.get_screen_notes().query_one("#header")
        at = str(header.render()).index("2 done hidden")
        await pilot.click(header, offset=(1 + at + 3, 0))  # its left padding, then into the words

    prefs.write_text(json.dumps({"notes": {"hide_done": "never"}}))
    assert "done hidden" not in drive()["header"]
    prefs.write_text(json.dumps({"notes": {"hide_done": "now"}}))
    result = drive()
    assert " notes ·  2 done hidden  · " in result["header"], result["header"]
    assert "001-old" not in result["titles"]
    # A filter shows them anyway, so the part goes.
    assert "done hidden" not in drive("slash", "type:old")["header"]
    for show in (click, command("status hidden")):
        result = drive(show, size=(300, 36))  # the test's folder makes a long top line
        assert [t for t in result["titles"] if t[0] == "0"] == ["001-old", "002-gone"], result["titles"]
        assert "hidden done items" in result["header"] and "done hidden" not in result["header"]
    assert ("show_hidden", "click", "List") in used(strip)
    # With nothing hidden, the filter says so.
    prefs.write_text(json.dumps({"notes": {"hide_done": "never"}}))
    assert drive(command("status hidden"))["titles"] == []


def test_a_hidden_done_item_takes_its_folder_with_it(env, strip):
    """An item's attachments folder (work/NNN/) leaves the list with the
    item Hide done items hides; one whose item shows, one with no item of
    its number and one whose number another shown item shares stay."""
    work = env.root / "vault" / "projects" / "work"
    old = date.today() - timedelta(days=10)
    for name, status in [("001-old", "done"), ("002-open", "open"), ("003-dup-a", "done"), ("003-dup-b", "open")]:
        (work / name[:3]).mkdir(parents=True, exist_ok=True)
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nsince: {old}\n---\n")
    for folder, note in [("001", "census"), ("002", "log"), ("003", "check"), ("004", "orphan")]:
        (work / folder).mkdir(exist_ok=True)
        (work / folder / f"{note}.md").write_text(f"# {note}\n")
    (work / "001" / "deeper").mkdir()
    (work / "001" / "deeper" / "rows.md").write_text("# rows\n")
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()
    seen = {}

    def look(name):
        def act(app):
            tree = app.get_screen_notes().query_one(NotesTree)
            seen[name] = {str(node.label).split("  ")[0] for node in _walk(tree.root)}
        return act

    prefs.write_text(json.dumps({"notes": {"hide_done": "never"}}))
    drive(look("never"))
    prefs.write_text(json.dumps({"notes": {"hide_done": "now"}}))
    drive(look("now"))
    assert {"001-old", "census", "rows", "log", "check", "orphan"} <= seen["never"]
    assert not {"001-old", "census", "rows", "003-dup-a"} & seen["now"]
    assert {"002-open", "log", "003-dup-b", "check", "orphan"} <= seen["now"]
    assert "001/" in seen["never"] and "001/" not in seen["now"]
    assert {"002/", "003/", "004/"} <= seen["now"]
    # A search shows the folder's notes again; `:status done` the item
    # only, since the folder's notes have no status.
    assert drive("slash", "type:census")["titles"] == ["census"]
    drive(command("status done"), look("status"))
    assert "001-old" in seen["status"] and not {"census", "001/"} & seen["status"], seen["status"]


def test_the_map_marks_work_items(env):
    projects = env.root / "vault" / "projects"
    (projects / "garden.md").unlink()
    (projects / "work").mkdir()
    (projects / "work" / "001-garden.md").write_text(
        "---\ntitle: garden\nstatus: waiting\n---\n# garden\n\nListed in [[Projects]].\n")
    labels = [label for _, label in drive("m")["map"]]
    assert any(label.startswith(" □ garden") for label in labels)
    assert drive("g")["map"][0][1].startswith(" □ garden")  # from the first note, garden


async def _outside(app):
    """Give palace's poll time to notice a change made outside it."""
    await asyncio.sleep(0.3)


def test_each_reload_is_a_line_in_palaces_record_of_its_stalls(env, monkeypatch, state_home):
    """work/181: who asked for the re-read, how long each part took and how
    many notes differed from the read before; the watch runs with palace and
    stops with it."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"
    seen = {}

    def add(app):
        seen["watching"] = app.stalls.watching
        (vault / "ideas").mkdir()
        (vault / "ideas" / "New.md").write_text("new")
        (vault / "Projects.md").unlink()

    drive(add, _outside)
    record = state_home / "stalls.jsonl"
    found = [json.loads(line) for line in record.read_text().splitlines()]
    assert seen["watching"] and found[0]["event"] == "start" and found[-1]["event"] == "stop"
    assert not any(thread.name == "stalls" for thread in threading.enumerate())
    reloads = [line for line in found if line["event"] == "reload"]
    first, outside = reloads[0], [line for line in reloads if line["why"] == "_changed_outside"]
    assert first["quiet"] is False and first["added"] == first["notes"] > 0  # the first read: every note is new
    # One line, or two when the poll read the folder between the write and the unlink.
    assert outside and all(line["quiet"] is True for line in outside)
    assert [sum(line[key] for line in outside) for key in ("added", "removed", "changed")] == [1, 1, 0]
    line = outside[-1]
    assert list(line["phases"]) == ["stamp", "notes", "graph", "tree", "map", "rest"]
    assert sum(line["phases"].values()) <= line["ms"] + 6 and line["notes"] == first["notes"]
    assert all(line["version"] == found[0]["version"] and line["time"] for line in found)
    assert "vault" not in record.read_text() and "New" not in record.read_text()  # code's names only


def test_list_follows_changes_made_outside_palace(env, monkeypatch):
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"

    def add(app):
        (vault / "ideas").mkdir()
        (vault / "ideas" / "New.md").write_text("new")
        (vault / "Projects.md").unlink()

    # The cursor stays on garden, though New is now the first note.
    result = drive(add, _outside)
    assert result["titles"] == ["New", "garden", "Root"]
    assert (1, "☐ ideas/") in result["visible"]
    assert result["current"] == "garden"

    def status(app):
        (vault / "projects" / "work").mkdir()
        (vault / "projects" / "work" / "001-go.md").write_text("---\nstatus: waiting\n---\n")

    # The cursor stays on a folder, and a status shows when it's set.
    result = drive("up", status, _outside)
    assert (1, "☐ projects/  □ 1 waiting") in result["visible"]
    assert result["current"] is None  # on projects/

    def touch(app):
        (vault / "Other.md").write_text("other")

    # In the map, it stays open.
    result = drive("m", touch, _outside)
    assert result["in_map"] and "Other" in result["titles"]


def test_a_folder_that_comes_from_outside_arrives_closed(env, monkeypatch):
    """work/181 (Pierre, 2026-12-02): a change made outside moves one line
    of the list, not a folder's worth; a folder the list already had stays
    as it was."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"

    def add(app):
        (vault / "ideas" / "deep").mkdir(parents=True)
        (vault / "ideas" / "New.md").write_text("new")
        (vault / "ideas" / "deep" / "Deeper.md").write_text("deeper")
        (vault / "projects" / "More.md").write_text("more")

    result = drive(add, _outside)
    labels = [label.strip() for _depth, label in result["visible"]]
    assert "☐ ideas/" in labels  # its line is there
    assert not any(label.startswith(("New", "Deeper", "deep/")) for label in labels)  # closed
    assert any(label.startswith("More") for label in labels)  # projects/ was open and stays open
    assert sorted(result["titles"]) == ["Deeper", "More", "New", "Projects", "Root", "garden"]  # all in the list
    assert result["current"] == "garden"


def test_a_folder_that_went_and_came_back_stays_as_it_was(env, monkeypatch):
    """work/181: git takes a folder's only note away and writes it again;
    the folder is not new for that, so it doesn't close under the cursor."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"
    only = vault / "projects" / "deep" / "Only.md"
    only.parent.mkdir()
    only.write_text("the folder's only note")

    def gone(app):
        only.unlink()

    def back(app):
        only.write_text("the folder's only note")

    def lines(result):
        return [label.strip() for _depth, label in result["visible"]]

    assert "Only" in lines(drive())  # open at the start, as every folder is
    assert "Only" not in lines(drive(gone, _outside))
    only.write_text("the folder's only note")
    assert "Only" in lines(drive(gone, _outside, back, _outside))  # back, and open as it was


def test_the_record_says_how_long_you_had_been_still_at_a_reload_and_which_inputs_waited(env, monkeypatch, state_home):
    """work/181, the before of holding changes back while you move: each
    reload line says how long before it your last key, click or wheel notch
    was (`idle`), and an input palace got to late is a line of its own
    (`late`), so the record says whether your hands wait, for how long and
    beside what."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"

    def add(name):
        return lambda app: (vault / name).write_text("new")

    async def late_key(app):  # a key the terminal made 400 ms before palace got to it
        key = events.Key("down", None)
        key.time -= 0.4
        await app.on_event(key)

    drive(add("One.md"), _outside, "down", add("Two.md"), _outside, late_key)
    found = [json.loads(line) for line in (state_home / "stalls.jsonl").read_text().splitlines()]
    outside = [line for line in found if line["event"] == "reload" and line["why"] == "_changed_outside"]
    assert outside[0]["idle"] is None  # no hand yet
    assert 0 <= outside[-1]["idle"] < 2000  # the key just before
    late = [line for line in found if line["event"] == "late"]
    assert [line["kind"] for line in late] == ["key"] and 400 <= late[0]["ms"] < 1000  # not the key pressed in time
    assert set(late[0]) == {"time", "event", "version", "ms", "kind"}  # which key is nobody's business


def test_a_click_and_a_wheel_notch_from_the_terminal_move_when_your_hand_last_was(env):
    """Keys are about 3% of palace's use: the hand is mostly the wheel and a
    click, which reach palace as the terminal's own events."""
    seen = []

    def look(app):
        seen.append(app.hand_at)

    def from_terminal(kind, button=0):  # as the driver hands an event to the app (the pilot's go to the screen)
        async def act(app, pilot):
            app.post_message(kind(widget=None, x=2, y=2, delta_x=0, delta_y=0, button=button, shift=False, meta=False,
                                  ctrl=False))
            await pilot.pause()
        return act

    move = from_terminal(events.MouseMove)
    click = from_terminal(events.MouseDown, button=1)
    notch = from_terminal(events.MouseScrollDown)

    drive(look, move, look, click, look, notch, look)
    assert seen[0] is None and seen[1] is None  # a move of the mouse is no hand
    assert seen[1] is None and seen[2] is not None and seen[3] > seen[2]


def test_a_key_a_click_and_a_wheel_notch_are_your_hand_a_move_of_the_mouse_is_not():
    mouse = dict(widget=None, x=1, y=1, delta_x=0, delta_y=0, button=1, shift=False, meta=False, ctrl=False)
    assert hill.app.hand(events.Key("j", "j")) == "key"
    assert hill.app.hand(events.MouseDown(**mouse)) == "click"
    assert hill.app.hand(events.MouseScrollDown(**mouse)) == hill.app.hand(events.MouseScrollUp(**mouse)) == "wheel"
    assert hill.app.hand(events.MouseMove(**mouse)) is None and hill.app.hand(events.MouseUp(**mouse)) is None
    assert hill.app.hand(events.Resize(Size(80, 24), Size(80, 24))) is None


def test_an_outside_change_reads_only_the_note_that_changed(env, monkeypatch):
    """work/181: each reload re-read every note, 4 seconds of a stopped
    screen at 3,500 notes; mdvault now keeps the notes it read."""
    import mdvault
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"
    parsed, real = [], mdvault.parse
    monkeypatch.setattr(mdvault, "parse", lambda text: parsed.append(text) or real(text))
    root = (vault / "Root.md").read_text()

    def settle(app):
        app.vault._fresh_ns = 0  # the fixture's notes were written just now: count them as settled
        app.screen.reload(quiet=True)
        parsed.clear()

    def change(app):
        (vault / "Other.md").write_text("other, from outside")

    result = drive(settle, change, _outside)
    assert "Other" in result["titles"]
    assert "other, from outside" in parsed and root not in parsed


def test_an_outside_change_follows_no_notes_links_again(env, strip, monkeypatch):
    """work/181, the after: with a session on a project, each reload
    followed every note's links again, several times over (the list's
    marks, the session's line in the Overview, the notes in sight): 15,000
    lookups a reload at 3,500 notes, a stat per folder on the way each.
    Where a path leads is kept while the vault's shape stays."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"
    (vault / "projects" / "README.md").write_text("Where they are.\n")
    followed, realpath = [], os.path.realpath

    def counting(path, **options):
        followed.append(str(path))
        return realpath(path, **options)

    def settle(app):
        app.vault._fresh_ns = 0  # the fixture's notes were written just now: count them as settled
        app.screen.reload(quiet=True)
        monkeypatch.setattr(os.path, "realpath", counting)

    def save(app):  # as an editor or git saves: a new file, under the note's name
        (vault / "Root.md.saving").write_text("Start here, again.\n")
        os.replace(vault / "Root.md.saving", vault / "Root.md")

    seen = {}

    def look(app):
        seen["notes"] = sorted({Path(path).name for path in followed if path.endswith(".md")})

    result = drive(sessions({str(vault / "projects"): "idle"}, session="s1", started=time.time()), settle, save, _outside,
                   look)
    assert "Root" in result["titles"]
    assert seen["notes"] == []


def test_a_note_that_is_a_link_is_followed_again_once_it_points_elsewhere(env, monkeypatch):
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    vault = env.root / "vault"
    (vault / "Linked.md").symlink_to(vault / "Root.md")
    seen = []

    def look(app):
        seen.append(app.screen.real(vault / "Linked.md"))

    def elsewhere(app):
        (vault / "Linked.md").unlink()
        (vault / "Linked.md").symlink_to(vault / "Projects.md")

    drive(look, elsewhere, _outside, look)
    assert seen == [(vault / "Root.md").resolve(), (vault / "Projects.md").resolve()]


def test_preview_shows_body_and_backlinks(env):
    result = drive("down", "down")  # garden -> Projects -> Root
    assert result["current"] == "Root"
    assert result["preview"].startswith("Start here.")
    assert "---" not in result["preview"]
    assert "linked from" not in result["preview_title"]
    projects = drive("down")
    assert "linked from garden, Root" in projects["preview_title"]


def test_preview_names_a_shared_title_by_its_folder(env):
    """A title more than one note shares, a README in each project, shows as
    its folder-relative path in the preview's `links to` and `linked from`;
    a unique title stays as it is (work/161, finding 2026-10-26-02)."""
    vault = env.root / "vault"
    for name in ("apple", "pear"):
        (vault / "projects" / name).mkdir()
        (vault / "projects" / name / "README.md").write_text(f"# {name}\n\nSee [[garden]].\n")
    (vault / "projects" / "garden.md").write_text(
        "# garden\n\nListed in [[Projects]], read [apple](apple/README.md).\n")

    def on(relpath):
        return lambda app: app.get_screen_notes().select_path(str(vault / relpath))

    title = drive(on("projects/garden.md"))["preview_title"]
    assert "links to Projects, projects/apple/README" in title, title
    linked = title.partition("linked from ")[2].split(", ")
    assert sorted(linked) == ["Projects", "projects/apple/README", "projects/pear/README"], title
    # Unique titles stay short, on both lines.
    title = drive(on("Projects.md"))["preview_title"]
    assert "links to garden" in title and "linked from garden, Root" in title, title


def test_preview_shows_the_frontmatter_in_a_pane_with_the_setting_on(env, strip, monkeypatch):
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    (env.root / "vault" / "Root.md").write_text("---\ntitle: Root\nstatus: waiting\n---\nStart here.\n")
    seen = []

    def pane(app):
        notes = app.get_screen_notes()
        hidden = notes.query_one("#preview-frontmatter").has_class("-hidden")
        meta = notes.query_one("#preview-meta").render()
        seen.append((notes.current.title, hidden, str(meta), app.sides.said.get("note")))

    def flip(app):
        app.run_command({"line": "frontmatter"})

    drive("down", "down", pane, flip, pane, "up", pane, flip, "down", pane)
    (root_off, root_on, projects_on, root_off_again) = seen
    assert root_off[:3] == ("Root", True, "")  # off, the preview is as before
    assert root_on[:3] == ("Root", False, "title: Root\nstatus: waiting")
    assert json.loads(root_on[3])["params"]["frontmatter"] == "title: Root\nstatus: waiting"
    assert projects_on[:2] == ("Projects", True)  # no frontmatter, no pane
    assert root_off_again[:2] == ("Root", True)
    assert json.loads((instance / "palace.json").read_text())["notes"]["frontmatter"] is False  # kept per instance


def test_the_frontmatter_pane_dims_the_keys_and_colours_the_status():
    from hill.side import frontmatter

    text = frontmatter({"frontmatter": "status: ready\nnext: \"go\"\n  - a list", "status_style": "bold red"})
    assert text.plain == "status: ready\nnext: \"go\"\n  - a list"
    styles = {text.plain[s.start:s.end]: str(s.style) for s in text.spans}
    assert styles["status:"] == "dim" and styles[" ready"] == "bold red" and styles["next:"] == "dim"
    assert not frontmatter({}) and not frontmatter({"frontmatter": ""})


def _clicks(text):
    """What each span of `text` with a click runs, by the words it covers."""
    return {text.plain[s.start:s.end]: s.style.meta["@click"] for s in text.spans
            if not isinstance(s.style, str) and "@click" in s.style.meta}


def test_a_work_items_next_step_is_a_click_in_the_previews_heading():
    from hill.side import frontmatter

    note = {"title": "Plan it", "next": "Write the plan."}
    text = heading(note, work="app.work_next")
    assert text.plain.startswith("Plan it") and "\nnext  Write the plan." in text.plain
    assert _clicks(text) == {" Write the plan. ": "app.work_next"}  # a space either side, inside the chip
    # No action to run: the step shows, and a click does nothing.
    assert "\nnext  Write the plan." in heading(note).plain and _clicks(heading(note)) == {}
    # No next step (a done item, a note), no line.
    assert "next" not in heading({"title": "Done"}, work="app.work_next").plain
    # With the frontmatter's pane shown, its next: is the click, and the heading doesn't repeat it.
    shown = {**note, "frontmatter": "status: open\nnext: Write the plan."}
    assert "next" not in heading(shown, work="app.work_next").plain
    assert _clicks(frontmatter(shown, work="app.work_next")) == {" Write the plan. ": "app.work_next"}
    assert _clicks(frontmatter(shown)) == {}
    assert _clicks(frontmatter({"frontmatter": "next: go"}, work="app.work_next")) == {}  # not an item's


def test_the_previews_heading_says_the_items_status_in_words():
    # The status comes first on the next step's line, in its mark's colour (work/149).
    note = {"title": "Plan it", "status": "waiting", "status_style": "bold red", "next": "Write the plan."}
    text = heading(note, work="app.work_next")
    assert "\nwaiting · next  Write the plan. " in text.plain
    styles = {text.plain[s.start:s.end]: str(s.style) for s in text.spans}
    assert styles["\nwaiting · next "] == "bold red"
    assert _clicks(text) == {" Write the plan. ": "app.work_next"}  # the step's words only
    # No mark (doing): the word still shows, dim.
    doing = heading({**note, "status": "doing", "status_style": ""}).plain
    assert "\ndoing · next  Write the plan." in doing
    # No next step (done, dropped): the status alone on the line under the title.
    done = heading({"title": "Done", "status": "done", "status_style": "blue"}, work="app.work_next")
    assert done.plain == "Done  \ndone" and _clicks(done) == {}
    assert {done.plain[s.start:s.end]: str(s.style) for s in done.spans}["\ndone"] == "blue"
    # Not a work item: no status, no line. The frontmatter's pane shown says it already.
    assert heading({"title": "A note"}).plain == "A note  "
    shown = {**note, "frontmatter": "status: waiting\nnext: Write the plan."}
    assert "waiting" not in heading(shown).plain and "next" not in heading(shown).plain
    assert "waiting" not in heading({"title": "Done", "status": "done", "frontmatter": "status: done"}).plain
    # A long step is cut so the whole line keeps its width, the status counted.
    long = heading({**note, "next": "x" * 200}).plain.split("\n")[1]
    assert len(long) == len(heading({"title": "t", "next": "x" * 200}).plain.split("\n")[1]) and long.endswith("… ")


def test_note_info_gives_a_work_items_status(env):
    work = env.root / "vault" / "work"
    work.mkdir()
    (work / "001-wait.md").write_text("---\nstatus: waiting\nnext: Wait.\n---\n# Wait\n")
    (work / "002-done.md").write_text("---\nstatus: done\n---\n# Done\n")
    (env.root / "vault" / "plain.md").write_text("---\nstatus: draft\n---\n# Plain\n")
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        seen.update({n.relpath: notes.note_info(n).get("status") for n in notes.notes})

    drive(look)
    assert seen["work/001-wait.md"] == "waiting" and seen["work/002-done.md"] == "done"
    assert not seen["plain.md"]  # not a work item


CONTRACT = {  # as ~/projects/scan writes it (desk work/190)
    "trigger": {"mark": "✗", "why": "waiting: no wait the scan can read"},
    "prompt": {"mark": "?", "why": "no reach: what next: needs is in its prose"},
    "check": {"mark": "✓", "why": "work/045/check, not run yet"},
    "stop": {"mark": "✗", "why": "no check: a run judges Done when itself; cap 5 runs"},
    "missing": ["trigger", "prompt", "stop"],
}


def test_the_previews_heading_shows_what_the_item_hands_a_run():
    # Under the next step: the four parts with their marks, then, for an
    # item the runner is meant to take (contract_why), why for each part
    # that isn't ✓, in the scan's words (work/132, 183).
    bare = heading({"title": "Plan it", "next": "Write the plan.", "contract": CONTRACT}).plain
    assert bare.endswith("\nnext  Write the plan. \ncontract trigger ✗  prompt ?  check ✓  stop ✗")
    assert "waiting: no wait" not in bare
    text = heading({"title": "Plan it", "next": "Write the plan.", "contract": CONTRACT, "contract_why": True})
    assert "\nnext  Write the plan. \ncontract trigger ✗  prompt ?  check ✓  stop ✗\n" \
           "         trigger  waiting: no wait the scan can read\n" \
           "         prompt   no reach: what next: needs is in its prose\n" \
           "         stop     no check: a run judges Done when itself; cap 5 runs" in text.plain
    styles = {text.plain[s.start:s.end]: str(s.style) for s in text.spans}
    assert styles["check ✓"] == "dim" and "trigger ✗" not in styles and styles["contract "] == "dim"
    # All four ✓: the marks, and no why.
    whole = {k: {"mark": "✓", "why": "fine"} for k in ("trigger", "prompt", "check", "stop")} | {"missing": []}
    shown = heading({"title": "Run it", "contract": whole}).plain
    assert shown.endswith("\ncontract trigger ✓  prompt ✓  check ✓  stop ✓") and "fine" not in shown
    # No contract (a note, a done item, a scan from before work/190): no line.
    assert "contract" not in heading({"title": "Done"}).plain
    # A part the scan leaves out, or a why too long for the line, still makes a line.
    odd = heading({"title": "Odd", "contract": {"trigger": {"mark": "✗", "why": "x" * 200}, "missing": ["trigger"]},
                   "contract_why": True})
    assert "\ncontract trigger ✗\n         trigger  " in odd.plain and odd.plain.endswith("…")


def test_palace_sends_the_scans_contract_of_an_open_item_to_the_preview(env, strip, work_scan, scripts):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "001-open.md").write_text("---\nstatus: waiting\nnext: Wait.\n---\n")
    (work / "002-closed.md").write_text("---\nstatus: done\n---\n")
    # Items the runner is meant to take (work/183): a go:, a loop:, running.
    (work / "003-go.md").write_text("---\nstatus: ready\ngo: 2026-12-04\nnext: Go.\n---\n")
    (work / "004-loop.md").write_text("---\nstatus: waiting\nloop: daily\nnext: Loop.\n---\n")
    (work / "005-running.md").write_text("---\nstatus: running\nnext: Run.\n---\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [
        {"path": f"projects/work/{name}.md", "contract": CONTRACT}  # 002: a scan from before it closed
        for name in ("001-open", "002-closed", "003-go", "004-loop", "005-running")
    ]}))
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        info = {n.relpath: notes.note_info(n) for n in notes.notes}
        seen["open"] = info["projects/work/001-open.md"].get("contract")
        seen["closed"] = info["projects/work/002-closed.md"].get("contract")
        seen["heading"] = heading(info["projects/work/001-open.md"]).plain
        seen["why"] = {name: info[f"projects/work/{name}.md"].get("contract_why")
                       for name in ("001-open", "003-go", "004-loop", "005-running")}
        seen["running"] = heading(info["projects/work/005-running.md"]).plain

    drive(look)
    assert seen["open"] == CONTRACT and seen["closed"] is None
    assert seen["heading"].endswith("\ncontract trigger ✗  prompt ?  check ✓  stop ✗")
    assert seen["why"] == {"001-open": None, "003-go": True, "004-loop": True, "005-running": True}
    assert "\ncontract trigger ✗  prompt ?  check ✓  stop ✗\n         trigger  waiting" in seen["running"]


def test_words_a_click_acts_on_sit_on_a_chip_in_palace(env, strip):
    seen = {}

    def look(app):
        header = app.get_screen_notes().query_one("#header")
        seen["cells"] = [(s.text, s.style) for s in header.render_line(0) if s.text.strip()]

    drive(changed_code, look, size=(300, 36))  # the test's folder makes a long top line
    click = next(style for text, style in seen["cells"] if ":restart pending" in text)
    plain = next(style for text, style in seen["cells"] if text.startswith("palace"))
    assert click.bgcolor is not None and click.bgcolor != plain.bgcolor and click.underline, seen["cells"]
    assert _contrast(click.color, plain.bgcolor) >= 3, seen["cells"]  # the underline stands off the pane (work/153)


def _contrast(a, b) -> float:
    """WCAG's contrast ratio of two Rich colours."""
    def lum(color):
        ch = [v / 255 for v in color.triplet]
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    low, high = sorted((lum(a), lum(b)))
    return (high + 0.05) / (low + 0.05)


def test_the_chip_is_lighter_in_a_dark_theme_and_a_notes_links_stay_links():
    from rich.text import Text
    from textual.app import App
    from textual.widgets import Markdown, Static

    from hill.side import PreviewApp

    async def chip(css, theme):
        class Pane(App):
            CSS = css

            def compose(self):
                yield Static(Text("go ").append(" run it ", style=Style(meta={"@click": "app.bell"})), id="pane")
                yield Markdown("see [garden](garden.md)", id="note")

        app = Pane()
        async with app.run_test(size=(30, 6)) as pilot:
            app.theme = theme
            await pilot.pause()
            cells = {s.text: s.style for s in app.query_one("#pane").render_line(0) if s.text.strip()}
            paragraph = app.query_one("#note").children[0]
            link = next(s.style for s in paragraph.render_line(0) if "garden" in s.text)
            return cells, link

    # The apps' own CSS: in a DEFAULT_CSS, Widget's link styles would win, as palace's top line showed.
    # Each also with the pane focused, which tints it (FOCUSED).
    for css in (PreviewApp.CSS, PalaceApp.CSS, PalaceApp.CSS + f"Screen {{ {FOCUSED} }}"):
        for theme in ("textual-dark", "rose-pine", "textual-light"):
            cells, link = asyncio.run(chip(css, theme))
            click = next(style for text, style in cells.items() if "run it" in text)
            plain = next(style for text, style in cells.items() if "go" in text and "run" not in text)
            # The chip: a background of its own, lighter in a dark theme and darker in a light one.
            assert click.bgcolor is not None and click.bgcolor != plain.bgcolor, (css, theme)
            lighter = sum(click.bgcolor.triplet) > sum(plain.bgcolor.triplet)
            assert lighter == (theme != "textual-light"), (theme, click.bgcolor, plain.bgcolor)
            # Its mark, the underline in the words' colour, stands off the pane at 3:1, and
            # the words read on the chip at 4.5:1 (work/153).
            assert click.underline, (css, theme)
            assert _contrast(click.color, plain.bgcolor) >= 3, (theme, click.color, plain.bgcolor)
            assert _contrast(click.color, click.bgcolor) >= 4.5, (theme, click.color, click.bgcolor)
            assert link.underline, (css, theme, link)  # a link in a note's text stays a link


def test_a_click_on_the_next_step_starts_claude_on_the_item(env, strip, monkeypatch):
    work = env.root / "vault" / "work"
    work.mkdir()
    (work / "001-open.md").write_text("---\nstatus: open\nnext: Write the plan.\n---\n# Open\n")
    (work / "002-done.md").write_text("---\nstatus: done\nnext: Nothing left.\n---\n# Done\n")
    started = []
    monkeypatch.setattr(PalaceApp, "work", lambda self, spec: started.append(spec))
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        info = {n.relpath: notes.note_info(n) for n in notes.notes}
        seen.update({path: i.get("next") for path, i in info.items()})

    async def click(app, pilot):
        app.run_command({"line": "select work/001-open.md"})
        await pilot.pause()
        title = app.get_screen_notes().query_one("#preview-title")
        line = title.render().plain.split("\n").index("open · next  Write the plan. ")
        await pilot.click("#preview-title", offset=(1 + len("open · next  ") + 2, line))
        await pilot.pause()

    drive(look, click, lambda app: app.side_said("preview", "key", {"action": "work_next"}))
    assert seen["work/001-open.md"] == "Write the plan."
    assert not seen["work/002-done.md"] and not seen["Root.md"]
    assert started == ["", ""]  # :work on the item selected, from palace's preview and the side pane
    assert used(strip)[-2:] == [("work_next", "click", "Preview"), ("work_next", "click", "Preview")]
    # A mirror's item offers no session, so no next step to click.
    monkeypatch.setattr(hill.app, "read_mirrors", lambda: {work: "server"})
    drive(look)
    assert not seen["work/001-open.md"]


def test_search_filters_titles_and_esc_clears(env):
    result = drive("slash", "type:ro", "enter")
    assert result["titles"] == ["Projects", "Root"]
    assert result["list_keys"][0] == "all notes"
    assert drive("slash", "type:ro", "enter", "escape")["titles"] == ["garden", "Projects", "Root"]


def test_calendar_day_filters_notes(env):
    # Tab to the calendar, Enter picks today, when all three notes changed.
    result = drive("tab", "enter")
    assert result["titles"] == ["garden", "Projects", "Root"]
    assert "changed on" in result["header"]
    assert result["active_keys"] == ["calendar-keys"]
    result = drive("tab", "left", "enter")  # a week ago: nothing
    assert result["titles"] == []


def test_ret_and_a_click_open_folders_and_never_edit(env):
    # Ret on a note does nothing; on projects/ it closes it, and (closed
    # next time, so on Projects, under it) opens it again.
    result = drive("enter", "up", "enter")
    assert env.launched == []
    assert (1, "☐ projects/") in result["visible"] and not any("garden" in l for _, l in result["visible"])
    assert any("garden" in label for _, label in drive("up", "enter")["visible"])

    async def click(app, pilot, line):
        await pilot.click("#notes", offset=(4, line))
        await pilot.pause()

    # A click on a note selects it; one on projects/, the first line, closes it.
    result = drive(lambda app, pilot: click(app, pilot, 2), lambda app, pilot: click(app, pilot, 0))
    assert env.launched == []
    assert result["current"] is None and not any("garden" in l for _, l in result["visible"])
    # In the map, Ret opens and closes a note's links, and doesn't edit.
    closed = drive("m", "up", "enter")["map"]
    opened = drive("m", "up", "enter", "enter")["map"]
    assert env.launched == [] and len(opened) > len(closed)


def test_the_list_marks_live_sessions_and_wraps_a_pushed_items(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    doing, done, asks = work / "001-doing.md", work / "002-done.md", work / "003-asks.md"
    doing.write_text("---\nstatus: doing\n---\n")
    done.write_text("---\nstatus: done\n---\n")  # not in git: done and pushed, as far as palace can tell
    asks.write_text("---\nstatus: doing\n---\n")
    dropped = work / "004-dropped.md"
    dropped.write_text("---\nstatus: dropped\n---\n")  # pushed too, as far as palace can tell
    visible = drive(sessions({str(doing): "answering", str(done): "idle", str(asks): "asks",
                              str(dropped): "idle"}))["visible"]
    # The * before the dot's column.
    assert (3, "*  001-doing") in visible and (3, "*  003-asks") in visible
    # The idle ones, done or dropped, and pushed, are wrapped: their
    # programs stop, and their marks go. In no order: sessions come in their
    # state files' order, a hash of the key, here of the test's own folder.
    ended = [name for m, p in strip.sent if m == "panes.end" for name in p["names"]]
    assert sorted(ended) == ["Claude on projects 002-done", "Claude on projects 004-dropped"]
    assert (3, " ✓ 002-done") in visible and not claude.state_file(str(done)).exists()
    assert not claude.state_file(str(dropped)).exists()


def test_a_dropped_items_session_is_wrapped_once_pushed(env, strip):
    vault = repo_with_remote(env)
    work = vault / "projects" / "work"
    work.mkdir()
    item = work / "001-dropped.md"
    item.write_text("---\nstatus: dropped\n---\n")
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", "dropped")
    # Committed, not pushed: the session stays, as on an item done.
    drive(sessions({str(item): "idle"}))
    assert [p for m, p in strip.sent if m == "panes.end"] == [] and claude.state_file(str(item)).exists()
    git(vault, "push", "-q")
    drive(sessions({str(item): "idle"}))
    assert [p for m, p in strip.sent if m == "panes.end"] == [{"names": ["Claude on projects 001-dropped"]}]


def test_a_session_parks_once_its_item_hands_off(env, strip):
    vault = repo_with_remote(env)
    work = vault / "projects" / "work"
    work.mkdir()
    items = {name: work / f"{n:03}-{name}.md" for n, name in enumerate(
        ["handed", "came-ready", "waiting", "waiting-new", "unwritten", "doing"], 1)}
    for name, path in items.items():
        path.write_text("---\nstatus: doing\n---\n" if name in ("handed", "doing")
                        else "---\nstatus: ready\n---\n" if name == "came-ready" else "---\nstatus: waiting\n---\n")
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", "items")
    items["unwritten"].write_text("---\nstatus: waiting\n---\nmore\n")  # not committed
    old, new = time.time() - 51 * 60, time.time() - 10 * 60
    idle = lambda *names, since: sessions({str(items[n]): "idle" for n in names}, since=since)

    def hand_off(app):
        items["handed"].write_text("---\nstatus: ready\n---\n")  # the session writes it back, and commits
        git(vault, "commit", "-q", "-m", "handed off", "--", str(items["handed"]))
        app.claude = (str(items["handed"]), str(vault / "projects"))  # its note is the first, so shown
        app.get_screen_notes().reload(quiet=True)
        app.get_screen_notes().wrap_done()

    # The next reading of the sessions doesn't end it again (it once did,
    # now and then, when it came before the end of the run).
    drive(idle("handed", "came-ready", "doing", "waiting-new", since=new),
          idle("waiting", "unwritten", since=old), hand_off, lambda app: app.check_claude())
    ended = [name for m, p in strip.sent if m == "panes.end" for name in p["names"]]
    # It turned ready while the session ran, and is committed: parked at once.
    # Waiting, idle 51 minutes and committed: parked. The rest stay: one
    # started on an item already ready (you came to talk), one waiting but
    # idle 10 minutes, one not written back, one doing.
    assert sorted(ended) == ["Claude on projects 001-handed", "Claude on projects 003-waiting"]
    assert not claude.state_file(str(items["handed"])).exists()
    assert claude.state_file(str(items["came-ready"])).exists()


def test_a_session_hosting_background_work_isnt_parked(env, strip):
    vault = repo_with_remote(env)
    work = vault / "projects" / "work"
    work.mkdir()
    ready, done = work / "001-ready.md", work / "002-done.md"
    ready.write_text("---\nstatus: doing\n---\n")
    done.write_text("---\nstatus: doing\n---\n")
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", "items")
    old = time.time() - 600 * 60
    agent = [{"id": "a1", "type": "subagent", "status": "running"}]

    def hand_off(app):
        ready.write_text("---\nstatus: ready\n---\n")  # the session hands off, and commits, while its agent runs
        done.write_text("---\nstatus: done\n---\n")
        git(vault, "add", "-A")
        git(vault, "commit", "-q", "-m", "handed off")
        git(vault, "push", "-q")
        app.get_screen_notes().reload(quiet=True)
        app.get_screen_notes().wrap_done()

    # Handed off, finished, idle long: none parks while its work runs. The
    # project's session, idle long, stays too.
    projects = str(vault / "projects")
    drive(sessions({str(ready): "idle", str(done): "idle"}, background=agent, since=old),
          sessions({projects: "idle"}, crons=[{"id": "c1", "recurring": True}], since=old), hand_off,
          lambda app: app.check_claude())
    assert [p for m, p in strip.sent if m == "panes.end"] == []
    # Once a Stop says it's over, they park.
    drive(sessions({str(ready): "idle", str(done): "idle", projects: "idle"}, since=old))
    ended = sorted(name for m, p in strip.sent if m == "panes.end" for name in p["names"])
    assert ended == ["Claude on projects", "Claude on projects 001-ready", "Claude on projects 002-done"]


def test_a_session_on_a_project_parks_after_its_setting(env, strip):
    projects = env.root / "vault" / "projects"
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()
    ended = {}
    for after, since in [(50, 51), (50, 10), (0, 600)]:
        prefs.write_text(json.dumps({"claude": {"park_after": after}}))
        strip.sent.clear()
        drive(sessions({str(projects): "idle"}, since=time.time() - since * 60))
        ended[after, since] = [p for m, p in strip.sent if m == "panes.end"]
        claude.forget(str(projects))
    assert ended == {(50, 51): [{"names": ["Claude on projects"]}], (50, 10): [], (0, 600): []}


def test_a_session_parked_while_shown_is_offered_again(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    item = work / "001-waits.md"
    item.write_text("---\nstatus: waiting\n---\n")  # not in git: written back, as far as palace can tell
    key, cwd = str(item), str(work.parent)
    seen = []

    def shown(app):
        app.claude = (key, cwd)

    drive(shown, sessions({key: "idle"}, since=time.time() - 51 * 60), lambda app: seen.append(app.claude))
    assert seen == [(key, cwd)]  # Claude's pane shows its program again, to carry it on
    assert [m for m, _ in strip.sent if m in ("panes.end", "panes")][-2:] == ["panes.end", "panes"]


def test_a_session_on_a_project_marks_its_readme_else_its_folder_with_a_timer(env, strip):
    projects = env.root / "vault" / "projects"
    (projects / "README.md").write_text("Where they are.\n")
    key = str(projects)
    seen = {}

    def look(name):
        def act(app):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            seen[name] = {str(node.label).split("  ")[0]: tree.render_label(node, Style(), Style()).plain
                          for node in _walk(tree.root)}
        return act

    def close_projects(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        next(node for node in _walk(tree.root) if str(node.label).startswith("☐ projects/")).collapse()

    drive(sessions({key: "idle"}, since=time.time() - 125), look("idle"),
          sessions({key: "answering"}), look("answering"), close_projects, look("closed"))
    # Idle: the README has the white * before its title, and its line the
    # timer at its right edge.
    readme = seen["idle"]["README"]
    assert readme.startswith("*  README  ") and readme.endswith(" 2m")
    assert "*" not in seen["idle"]["☐ projects/"]  # open, with its README: the README has it
    # Answering: no timer.
    assert seen["answering"]["README"].rstrip() == "*  README"
    # Closed, the folder shows it after its arrow, so it stays in sight.
    assert seen["closed"]["☐ projects/"].startswith("▶*☐ projects/")
    # With no README, the folder line has it, open too; it goes with the session.
    (projects / "README.md").unlink()
    def open_projects(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        next(node for node in _walk(tree.root) if str(node.label).startswith("☐ projects/")).expand()

    # Whole minutes with room to spare, as the README's 2m: palace starts
    # after `since` is taken, over a second later on a slow runner (056).
    drive(open_projects, sessions({key: "asks"}, since=time.time() - 65), look("asks"))
    folder = seen["asks"]["☐ projects/"]
    assert folder.startswith("▼*☐ projects/  ") and folder.endswith(" 1m")
    claude.forget(key)
    drive(lambda app: app.check_claude(), look("gone"))
    assert "*" not in seen["gone"]["☐ projects/"]


def test_a_projects_work_readme_is_its_desk_first_in_its_items(env):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "README.md").write_text("# projects work\n")
    (work / "001-b.md").write_text("---\nstatus: open\n---\n# b\n")
    (work / "002-a.md").write_text("---\nstatus: open\n---\n# a\n")
    os.utime(work / "README.md", (1_000_000_000, 1_000_000_000))  # the oldest note, for Sort modified
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()
    for sort in ("title", "modified"):
        prefs.write_text(json.dumps({"notes": {"sort": sort}}))
        visible = drive()["visible"]
        at = visible.index((2, "work/  ○ 2 open"))
        assert visible[at + 1] == (3, "   desk"), sort  # first, labelled desk (its title is README)
        assert [label for _, label in visible[at + 2:at + 4]] in ([" ○ 001-b", " ○ 002-a"], [" ○ 002-a", " ○ 001-b"]), sort
    # Not every README: the project's own stays as it is.
    (env.root / "vault" / "projects" / "README.md").write_text("# projects\n")
    assert (2, "   README") in drive()["visible"]


def test_a_session_on_a_project_marks_its_desk_before_its_readme(env, strip):
    projects = env.root / "vault" / "projects"
    (projects / "README.md").write_text("# projects\n")
    (projects / "work").mkdir()
    (projects / "work" / "README.md").write_text("# projects work\n")
    seen = {}

    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        seen.update({str(node.label).split("  ")[0]: tree.render_label(node, Style(), Style()).plain
                     for node in _walk(tree.root)})

    drive(sessions({str(projects): "answering"}), look)
    assert seen["desk"].startswith("*") and not seen["README"].startswith("*")


def test_a_session_on_a_project_marks_the_note_it_was_started_on(env, strip):
    projects = env.root / "vault" / "projects"
    (projects / "README.md").write_text("Where they are.\n")
    (projects / "work").mkdir()
    (projects / "work" / "README.md").write_text("# Work items\n")
    key = str(projects)
    seen, picks = {}, []

    def select(relpath):
        return lambda app: app.get_screen_notes().select_path(str(env.root / "vault" / relpath))

    def look(name):
        def act(app):
            notes = app.get_screen_notes()
            tree = notes.query_one("#notes", NotesTree)
            seen[name] = {getattr(node.data, "relpath", None) or f"{node.data.path}/":
                          tree.render_label(node, Style(), Style()).plain for node in _walk(tree.root)}
            picks.append(notes.project_line("live", key, notes.mark_styles())["id"])
        return act

    def close_work(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        next(node for node in _walk(tree.root) if str(node.label).startswith("work/")).collapse()

    drive(select("projects/work/README.md"), sessions({key: "idle"}, session="s1", started=time.time()),
          look("started"), select("projects/README.md"), sessions({key: "idle"}, session="s1", started=time.time()),
          look("moved"), close_work, look("closed"))
    # Started from work/README.md: its * is there, and stays there as you move on.
    for name in ("started", "moved"):
        assert "*" in seen[name]["projects/work/README.md"] and "*" not in seen[name]["projects/README.md"]
    # work/ closed: its line has it, so it stays in sight.
    assert "*" in seen["closed"]["projects/work/"] and "*" not in seen["closed"]["projects/"]
    assert picks == ["projects/work/README.md"] * 3  # the Overview's line selects it too
    # A session palace didn't see start, as from before: the project's desk (work/141).
    claude.forget(key)
    seen.clear()
    drive(sessions({key: "idle"}, session="s2"), look("unseen"))
    assert "*" in seen["unseen"]["projects/work/README.md"] and "*" not in seen["unseen"]["projects/README.md"]
    # No desk: the README.
    claude.forget(key)
    (projects / "work" / "README.md").unlink()
    drive(sessions({key: "idle"}, session="s1"), look("gone"))
    assert "*" in seen["gone"]["projects/README.md"]


def test_a_sessions_mark_goes_to_the_nearest_line_in_sight_when_its_own_is_hidden(env, strip):
    projects = env.root / "vault" / "projects"
    (projects / "README.md").write_text("Where they are.\n")
    work = projects / "work"
    work.mkdir()
    alpha, beta = work / "001-alpha.md", work / "002-beta.md"
    alpha.write_text("---\nstatus: doing\n---\n# alpha\n")
    beta.write_text("---\nstatus: ready\n---\n# beta\n")
    seen = {}

    def look(name):
        def act(app):
            notes = app.get_screen_notes()
            tree = notes.query_one("#notes", NotesTree)
            lines = {}
            for node in _walk(tree.root):
                text = tree.render_label(node, Style(), Style())
                where = getattr(node.data, "relpath", None) or f"{getattr(node.data, 'path', '')}/"
                star = text.plain.find("*")
                lines[where] = (text.plain, str(text.get_style_at_offset(app.console, star)) if star >= 0 else None)
            seen[name] = lines
            seen["asks"] = notes.mark_styles()["waiting"]
        return act

    def close_work(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        next(node for node in _walk(tree.root) if str(node.label).startswith("work/")).collapse()

    def star(name, where):
        return "*" in seen[name][where][0]

    talk = sessions({str(alpha): "idle"})
    drive(talk, "slash", "type:beta", look("search"))
    drive(talk, command("status ready"), look("status"))
    drive(talk, close_work, look("closed"))
    # alpha hidden by a search or :status: work/ has its *, beta and projects/ don't.
    for name in ("search", "status"):
        assert "projects/work/001-alpha.md" not in seen[name]
        assert star(name, "projects/work/") and not star(name, "projects/work/002-beta.md")
        assert not star(name, "projects/")
    # work/ closed: the same, as for a project's session.
    assert star("closed", "projects/work/") and not star("closed", "projects/")
    # Several under one line: the one that asks, in its colour.
    drive(sessions({str(alpha): "answering", str(beta): "asks"}), close_work, look("both"))
    assert star("both", "projects/work/") and seen["both"]["projects/work/"][1] == str(Style.parse(seen["asks"]))
    # A session on the project, on its README: a search that hides the
    # README puts it on projects/, the nearest folder in sight.
    claude.forget(str(alpha))
    claude.forget(str(beta))
    drive(sessions({str(projects): "idle"}, session="s1"), "slash", "type:beta", look("project"))
    assert star("project", "projects/") and not star("project", "projects/work/")


def test_the_cursor_leaves_a_marks_colour_alone(env):
    projects = env.root / "vault" / "projects"
    (projects / "garden.md").unlink()
    (projects / "work").mkdir()
    (projects / "work" / "001-garden.md").write_text("---\ntitle: garden\nstatus: waiting\n---\n# garden\n")
    seen = {}

    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        node = tree.cursor_node  # garden, the first note
        cursor = Style(color="#000001", bgcolor="#000002")
        text = tree.render_label(node, Style(), cursor)
        title, mark = text.plain.index("garden"), text.plain.index("□")
        seen["title"] = text.get_style_at_offset(app.console, title)
        seen["mark"] = text.get_style_at_offset(app.console, mark)

    drive(look)
    assert seen["title"].color.name == "#000001" and seen["title"].bgcolor.name == "#000002"
    assert seen["mark"].color.name != "#000001" and seen["mark"].bgcolor.name == "#000002"


def test_palace_starts_where_it_was_left(env):
    # On Root, then a restart: still on Root, with its preview.
    drive("down", "down")
    result = drive(place=True)
    assert result["current"] == "Root" and result["preview"].startswith("Start here.")
    # On projects/, a folder.
    drive("up", "up", "up", place=True)
    assert drive(place=True)["current"] is None  # on projects/, not garden
    # In the map, on Projects.
    drive("m", "down", place=True)
    result = drive(place=True)
    assert result["in_map"] and result["current"] == "Projects"
    # Back in the list, on Projects; gone since: the first note.
    assert drive("m", place=True)["current"] == "Projects"
    (env.root / "vault" / "Projects.md").unlink()
    result = drive(place=True)
    assert not result["in_map"] and result["current"] == "garden"


def test_each_of_hills_instances_keeps_its_own_place_and_view(env, monkeypatch):
    one, two = env.root / "one", env.root / "two"
    one.mkdir()
    two.mkdir()

    def hide_calendar(app):
        app.prefs.set(("notes", "calendar"), False, True)

    monkeypatch.setenv("HILL_INSTANCE", str(one))
    drive("down", "down", hide_calendar)  # Root
    monkeypatch.setenv("HILL_INSTANCE", str(two))
    drive("up", "up", "up", place=True)  # a new instance starts where the last one was: Root, then up to projects/
    assert drive(place=True)["current"] is None
    monkeypatch.setenv("HILL_INSTANCE", str(one))
    assert drive(place=True)["current"] == "Root"  # each where it was left
    assert json.loads((one / "palace.json").read_text()) == {"notes": {"calendar": False, "frontmatter": False, "preview": True}}
    assert json.loads((two / "palace.json").read_text())["notes"]["calendar"] is False  # taken from the last change, once
    # Each is labelled by the projects it was last in.
    assert json.loads((two / "label.json").read_text()) == ["projects"]


def test_palace_labels_its_instance_by_its_last_projects(tmp_path):
    root = tmp_path
    for name in ("a", "b"):
        (root / name).mkdir()
    assert hill.app.project_of("a/work/001.md", root) == "a"
    assert hill.app.project_of("b", root) == "b"  # the folder itself
    assert hill.app.project_of("Home.md", root) is None
    assert hill.app.project_of(None, root) is None


def test_projects_that_count_as_one():
    names = ["lantern-3", "kite-2026", "kite-2026-tails", "atlas", "atlas-overlay",
             "fern-4", "zinc-desk", "zinc-mcp", "quill-mcp"]
    one = hill.app.one_project
    assert one("zinc-mcp", "zinc-desk") and one("atlas", "atlas-overlay")
    assert one("kite-2026", "kite-2026-tails")
    for alone in ("lantern-3", "fern-4", "quill-mcp"):
        assert [n for n in names if one(n, alone)] == [alone]
    recent = ["zinc-desk", "atlas-overlay", "zinc-mcp", "gone", "fern-4", "quill-mcp"]
    assert hill.app.zoom_groups(recent, names, 3) == [
        ["zinc-desk", "zinc-mcp"], ["atlas-overlay", "atlas"], ["fern-4"]]


def test_z_zooms_on_the_last_projects_in_either_style(env, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "zinc-desk", "zinc-mcp"):
        (vault / project).mkdir()
        (vault / project / f"{project}.md").write_text(f"# {project}\n")
    # This hill-ops instance worked on zinc-mcp, then alpha, then beta;
    # zoomed on 2: the two zinc projects take one.
    run = env.root / "run"
    run.mkdir()
    monkeypatch.setenv("HILL_RUN", str(run))
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 2}}))
    recent = ["zinc-mcp", "alpha", "beta"]

    def top_level(result):
        return [label.lstrip().split("  ")[0].removeprefix(UNTICKED + " ").removeprefix(TICKED + " ")
                for depth, label in result["visible"] if depth == 1]

    def start(select="Root.md"):
        hill.app.state_home().mkdir(parents=True, exist_ok=True)
        for path in hill.app._place_files():
            path.write_text(json.dumps({"select": select, "map": None}))
        (instance / "palace-session.json").write_text(json.dumps({"recent": recent}))

    everything = ["alpha/", "beta/", "projects/", "zinc-desk/", "zinc-mcp/", "Projects", "Root"]
    # Starting on Root, no project counts as worked on, not even the first
    # line, where the cursor is before it moves to Root.
    start()
    drive(place=True)
    assert json.loads((instance / "palace-session.json").read_text())["recent"] == recent
    start()
    result = drive("z", place=True)
    assert top_level(result) == ["alpha/", "zinc-desk/", "zinc-mcp/", "Projects", "Root"]
    assert "zoomed on 2" in result["header"] and result["current"] == "Root"
    assert top_level(drive(place=True)) == top_level(result)  # still zoomed next time
    result = drive("z", place=True)
    assert top_level(result) == everything and "zoomed" not in result["header"]
    assert result["current"] == "Root"
    # A search looks in the whole folder.
    start()
    assert "beta" in drive("z", "slash", "type:beta", place=True)["titles"]
    # At the top: those, most recent first, a line, then the rest.
    settings.write_text(json.dumps({"notes": {"zoom_on": 2, "zoom_style": "top"}}))
    start()
    result = drive("z", place=True)
    assert top_level(result) == ["alpha/", "zinc-desk/", "zinc-mcp/", hill.app.ZOOM_SEPARATOR,
                                 "beta/", "projects/", "Projects", "Root"]
    assert "zoomed" not in result["header"]
    assert top_level(drive("z", place=True)) == everything
    # A new hill-ops instance starts where the last one was, with the
    # machine's ticks (work/188), but has worked on nothing yet: with
    # nothing ticked, z zooms on nothing, not even where it starts, until a
    # note is selected in a project and z, off then on, ticks it.
    other = env.root / "other-instance"
    other.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(other))
    monkeypatch.setenv("HILL_RUN", str(env.root / "other-run"))
    # The other instance's projects stay in its own folder.
    (hill.app.state_home() / hill.app.PLACE).write_text(json.dumps({"select": "beta/beta.md", "map": None}))
    result = drive("z", place=True)
    assert top_level(result)[:4] == ["alpha/", "zinc-desk/", "zinc-mcp/", hill.app.ZOOM_SEPARATOR]
    (hill.app.state_home() / hill.app.TICKS_FILE).write_text("[]")
    assert top_level(drive("z", "z", place=True)) == everything
    result = drive(lambda app: app.select_item("alpha/alpha.md"), "z", "z", place=True)
    assert top_level(result) == ["alpha/", hill.app.ZOOM_SEPARATOR, "beta/", "projects/", "zinc-desk/",
                                 "zinc-mcp/", "Projects", "Root"]
    assert json.loads((other / "palace-session.json").read_text())["recent"] == ["alpha"]


def test_the_zoom_line_goes_across_the_whole_list(env, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta"):
        (vault / project).mkdir()
        (vault / project / f"{project}.md").write_text(f"# {project}\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = {}

    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        node = next(node for node in _walk(tree.root) if str(node.label) == hill.app.ZOOM_SEPARATOR)
        line = tree.render_label(node, Style(), Style()).plain
        seen[app.size.width] = (line, tree.scrollable_content_region.width - tree._guide_width(node),
                                tree.get_label_width(node))

    async def widen(app, pilot):
        await pilot.resize_terminal(140, 30)

    # One run, so that the list is redrawn when it gets wider.
    drive(lambda app: app.select_item("alpha/alpha.md"), "z", look, widen, look, size=(80, 30))
    (narrow, room, label), (wide, room2, label2) = seen.values()
    assert set(narrow) == set(wide) == {"─"} and len(narrow) == room and len(wide) == room2 > room
    # It takes no more room than its label, so the list never scrolls sideways for it.
    assert label == label2 == len(hill.app.ZOOM_SEPARATOR)


def test_the_zoom_lasts_as_long_as_the_instance(env, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma"):
        (vault / project).mkdir()
        (vault / project / f"{project}.md").write_text(f"# {project}\n")
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1}}))

    def top_level(result):
        return [label.lstrip().split("  ")[0].removeprefix(UNTICKED + " ").removeprefix(TICKED + " ")
                for depth, label in result["visible"] if depth == 1]

    def hill(instance, run):
        """A hill-ops on `instance`, started again in a new session folder."""
        (env.root / instance).mkdir(exist_ok=True)
        (env.root / run).mkdir(exist_ok=True)
        monkeypatch.setenv("HILL_INSTANCE", str(env.root / instance))
        monkeypatch.setenv("HILL_RUN", str(env.root / run))

    hill("instance", "run-1")
    result = drive(lambda app: app.select_item("beta/beta.md"), "z", place=True)
    assert "zoomed on 1" in result["header"]
    # hill-ops ends (a quit, :restart all, a reboot) and is resumed: its
    # session folder is new, its instance the same, and so is the zoom.
    hill("instance", "run-2")
    result = drive(place=True)
    assert "zoomed on 1" in result["header"] and top_level(result) == ["beta/", "Projects", "Root"]
    # Zoomed on nothing, once beta is ticked out, it stays so.
    result = drive(lambda app: app.select_item("beta/beta.md"), "t", place=True)
    assert "zoomed on 0" in result["header"] and top_level(result) == ["Projects", "Root"]
    hill("instance", "run-2b")
    result = drive(place=True)
    assert "zoomed on 0" in result["header"] and top_level(result) == ["Projects", "Root"]
    assert "zoomed" not in drive("z", place=True)["header"]
    # Another instance never sees it.
    hill("other", "run-3")
    assert "zoomed" not in drive(place=True)["header"]
    # A hill-ops that kept it in its session folder, before 2026-10-08,
    # keeps it too, until the instance has its own; its ticks are the
    # machine's since 2026-12-07 (work/188), none here.
    (env.root / "run-4").mkdir()
    (env.root / "run-4" / "palace-session.json").write_text(json.dumps({"recent": ["gamma"], "zoom": [["gamma"]]}))
    hill("old", "run-4")
    result = drive(place=True)
    assert "zoomed on 0" in result["header"]


def test_t_and_a_click_tick_projects_in_and_out_of_the_zoom(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma", "zinc-desk", "zinc-mcp"):
        (vault / project / "work").mkdir(parents=True)
        (vault / project / "README.md").write_text(f"# {project}\n")
        (vault / project / "work" / "001-wait.md").write_text("---\nstatus: waiting\n---\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = []

    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        top = [str(node.label).split("  ")[0] for node in tree.root.children]
        overview = [p for m, p in strip.sent if m == "overview"][-1]
        lines = [line if line.get("separator") else "".join(span[0] for span in line["text"]).split()[1]
                 for line in overview["lines"]]
        seen.append((top, lines))

    async def click_box(app, pilot, project):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        node = next(node for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                    and node.data.path == project)
        await pilot.click("#notes", offset=(2, node.line))  # "▼ ☐ zinc-mcp/": the box
        await pilot.pause()

    def select(path):
        return lambda app: app.select_item(path)

    sep = hill.app.ZOOM_SEPARATOR
    drive(select("alpha/README.md"), "z", look, select("gamma/README.md"), "t", look,
          lambda app, pilot: click_box(app, pilot, "zinc-mcp"), look, select("alpha/README.md"), "t", look,
          place=True)
    zoomed, ticked, clicked, unticked = seen
    # z ticks the last project worked on, alpha, as nothing was ticked.
    assert zoomed[0] == [f"{TICKED} alpha/", sep, f"{UNTICKED} beta/", f"{UNTICKED} gamma/",
                         f"{UNTICKED} projects/", f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", "Projects", "Root"]
    assert zoomed[1] == [{"separator": True, "label": "items"}, "alpha", {"separator": True, "label": "other projects"}, "beta", "gamma", "zinc-desk", "zinc-mcp"]
    # t ticks gamma in, below alpha; a click on zinc-mcp's box ticks it with zinc-desk.
    assert ticked[0][:3] == [f"{TICKED} alpha/", f"{TICKED} gamma/", sep]
    assert clicked[0][:5] == [f"{TICKED} alpha/", f"{TICKED} gamma/", f"{TICKED} zinc-desk/",
                              f"{TICKED} zinc-mcp/", sep]
    assert clicked[1] == [{"separator": True, "label": "items"}, "alpha", "gamma", "zinc-desk", "zinc-mcp", {"separator": True, "label": "other projects"}, "beta"]
    # t on alpha ticks it out: it goes below the line, in the list and the Overview.
    assert unticked[0][:4] == [f"{TICKED} gamma/", f"{TICKED} zinc-desk/", f"{TICKED} zinc-mcp/", sep]
    assert unticked[0][4] == f"{UNTICKED} alpha/" and unticked[1][4:6] == [{"separator": True, "label": "other projects"}, "alpha"]
    # The ticks are the machine's (work/188), and moving never ticks.
    assert json.loads((hill.app.state_home() / hill.app.TICKS_FILE).read_text()) == [["gamma"], ["zinc-mcp", "zinc-desk"]]
    assert "ticks" not in json.loads((instance / "palace-session.json").read_text())
    # Zoomed on only the ticked: ticking one out hides it at once; the last
    # one out leaves the zoom on, empty, until z shows the whole list; z
    # again ticks the last project.
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "only"}}))
    seen.clear()
    drive(look, select("gamma/README.md"), "t", look, select("zinc-desk/README.md"), "t", look, "z", look,
          "z", look, place=True)
    only, one_out, all_out, off, again = seen
    assert only[0] == [f"{TICKED} gamma/", f"{TICKED} zinc-desk/", f"{TICKED} zinc-mcp/", "Projects", "Root"]
    assert one_out[0] == [f"{TICKED} zinc-desk/", f"{TICKED} zinc-mcp/", "Projects", "Root"]
    assert one_out[1] == [{"separator": True, "label": "items"}, "zinc-desk", "zinc-mcp"]
    assert all_out == (["Projects", "Root"], [])
    assert off[0] == [f"{UNTICKED} alpha/", f"{UNTICKED} beta/", f"{UNTICKED} gamma/", f"{UNTICKED} projects/",
                      f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", "Projects", "Root"]
    assert again[0] == [f"{TICKED} zinc-desk/", f"{TICKED} zinc-mcp/", "Projects", "Root"]


def _machine_ticks(env, monkeypatch, instance_ticks=None):
    """alpha, beta and gamma to tick, in a hill-ops instance whose session
    holds `instance_ticks`, as before work/188; the machine's ticks file."""
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma"):
        (vault / project).mkdir()
        (vault / project / f"{project}.md").write_text(f"# {project}\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    if instance_ticks is not None:
        (instance / "palace-session.json").write_text(json.dumps({"recent": [], "ticks": instance_ticks}))
    return hill.app.state_home() / "ticks.json"


def _ticked(seen):
    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        seen.append([node.data.path for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                     and str(node.label).startswith(TICKED)])
    return look


def test_the_first_start_without_the_machines_ticks_takes_its_instances(env, monkeypatch):
    """work/188: ticks were kept in each hill-ops instance until 2026-12-07;
    the first palace to start without the machine's file writes its
    instance's ticks there at once, and later ones read the file, not theirs."""
    ticks = _machine_ticks(env, monkeypatch, [["beta"]])
    seen = []
    drive(_ticked(seen))
    assert seen == [["beta"]] and json.loads(ticks.read_text()) == [["beta"]]
    (env.root / "instance" / "palace-session.json").write_text(json.dumps({"ticks": [["gamma"]]}))
    drive(_ticked(seen))
    assert seen[1] == ["beta"]


def test_a_start_in_an_instance_with_no_ticks_leaves_the_seed_to_one_with_some(env, monkeypatch):
    """work/188: a palace started in an empty instance, while the running
    one is on older code, writes no empty set over the ticks that one's
    instance will seed at its restart."""
    ticks = _machine_ticks(env, monkeypatch)
    seen = []
    drive(_ticked(seen))
    assert not ticks.exists()
    (env.root / "instance" / "palace-session.json").write_text(json.dumps({"ticks": [["beta"]]}))
    drive(_ticked(seen))
    assert seen == [[], ["beta"]] and json.loads(ticks.read_text()) == [["beta"]]


def test_a_tick_goes_on_the_ticks_another_palace_wrote_since(env, monkeypatch):
    """work/188: a palace beside this one ticked beta after this one read
    the ticks, before its poll: t on gamma keeps beta."""
    ticks = _machine_ticks(env, monkeypatch, [["alpha"]])
    beside = lambda app: ticks.write_text(json.dumps([["alpha"], ["beta"]]))
    drive(beside, lambda app: app.select_item("gamma/gamma.md"), "t")
    assert json.loads(ticks.read_text()) == [["alpha"], ["beta"], ["gamma"]]


def test_the_poll_shows_what_a_palace_beside_ticked(env, monkeypatch):
    ticks = _machine_ticks(env, monkeypatch, [["alpha"]])
    seen = []

    async def beside(app, pilot):
        ticks.write_text(json.dumps([["alpha"], ["gamma"]]))
        app.get_screen_notes().poll()
        await app.workers.wait_for_complete()
        await pilot.pause()

    drive(_ticked(seen), beside, _ticked(seen))
    assert seen == [["alpha"], ["alpha", "gamma"]]


def test_a_session_brings_its_project_into_the_zoom_while_it_runs(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma", "zinc-desk", "zinc-mcp"):
        (vault / project / "work").mkdir(parents=True)
        (vault / project / "README.md").write_text(f"# {project}\n")
        (vault / project / "work" / "001-wait.md").write_text("---\nstatus: waiting\n---\n")
    instance = env.root / "instance"
    instance.mkdir()
    monkeypatch.setenv("HILL_INSTANCE", str(instance))
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    seen = []

    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        top = [str(node.label).split("  ")[0] for node in tree.root.children]
        overview = [p for m, p in strip.sent if m == "overview"][-1]
        lines = [line if line.get("separator") else "".join(span[0] for span in line["text"]).split()[1]
                 for line in overview["lines"]]
        seen.append((top, lines, overview.get("focus")))

    def end(key):
        def act(app):
            claude.state_file(key).unlink()
            app.check_claude()
        return act

    gamma = str(vault / "gamma" / "work" / "001-wait.md")  # on a work item
    zinc = str(vault / "zinc-mcp")  # on a project, which counts as one with zinc-desk
    sep = hill.app.ZOOM_SEPARATOR
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    drive(lambda app: app.select_item("alpha/README.md"), "z", sessions({gamma: "idle", zinc: "asks"}), look,
          end(gamma), look, place=True)
    both, ended = seen
    # Their projects join the zoom, their boxes empty, all by name as in the list.
    assert both[0][:5] == [f"{TICKED} alpha/", f"{UNTICKED} gamma/", f"{UNTICKED} zinc-desk/",
                           f"{UNTICKED} zinc-mcp/", sep]
    assert both[2] == "zoomed on alpha, gamma, zinc-desk, zinc-mcp"
    # Its session ended (or parked), gamma leaves the zoom.
    assert ended[0][:4] == [f"{TICKED} alpha/", f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", sep]
    assert ended[0][5] == f"{UNTICKED} gamma/"
    # Zoomed on only them: ticking alpha out leaves the session's projects.
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "only"}}))
    seen.clear()
    drive(sessions({zinc: "idle"}), look, lambda app: app.select_item("alpha/README.md"), "t", look, place=True)
    ticked, unticked = seen
    assert ticked[0] == [f"{TICKED} alpha/", f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", "Projects", "Root"]
    assert unticked[0] == [f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", "Projects", "Root"]
    assert unticked[1][:2] == [{"separator": True, "label": "sessions"}, "zinc-mcp"] and unticked[2] == "zoomed on zinc-desk, zinc-mcp"
    # The session's project is never kept as a tick.
    assert json.loads((hill.app.state_home() / hill.app.TICKS_FILE).read_text()) == []
    # A session at work on an item dropped, which List → Hide done items
    # hides, still brings its project in.
    (vault / "gamma" / "work" / "001-wait.md").write_text("---\nstatus: dropped\n---\n")
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top", "hide_done": "now"}}))
    seen.clear()
    # zinc-mcp's session runs still: said again, since a palace starting
    # forgets the sessions whose program isn't in their pane (no pid here).
    drive(sessions({gamma: "answering", zinc: "idle"}), look, place=True)
    assert seen[0][0][:4] == [f"{UNTICKED} gamma/", f"{UNTICKED} zinc-desk/", f"{UNTICKED} zinc-mcp/", sep]
    assert seen[0][2] == "zoomed on gamma, zinc-desk, zinc-mcp"


def test_ticking_a_project_in_opens_it_and_ticking_it_out_closes_it(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "zinc-desk", "zinc-mcp"):
        (vault / project).mkdir()
        (vault / project / "README.md").write_text(f"# {project}\n")
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instance"))
    (env.root / "instance").mkdir()
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = []

    def look(app):
        """Each project's folder: whether it's ticked, and open."""
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        seen.append({node.data.path: (TICKED in str(node.label), node.is_expanded)
                     for node in tree.root.children
                     if isinstance(node.data, hill.app.Folder) and node.data.path in ("alpha", "beta", "zinc-desk", "zinc-mcp")})

    def click(project, x):
        async def at(app, pilot):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            node = next(node for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                        and node.data.path == project)
            await pilot.click("#notes", offset=(x, node.line))  # "▼ ☐ alpha/": the arrow at 0, the box at 2
            await pilot.pause()
        return at

    def arrow(project):
        return click(project, 0)

    def box(project):
        return click(project, 2)

    def cursor(app):
        item = app.get_screen_notes().current_item
        seen.append(item.path if isinstance(item, hill.app.Folder) else item.relpath)

    drive(arrow("alpha"), look, box("alpha"), look, arrow("alpha"), look, box("alpha"), look,
          arrow("beta"), command("tick beta"), look, lambda app: app.select_item("beta/README.md"), "t", look, cursor,
          arrow("zinc-mcp"), arrow("zinc-desk"), box("zinc-mcp"), look, command("tick zinc-desk"), look,
          box("alpha"), look, arrow("alpha"), box("beta"), look, place=True)
    (closed, ticked_in, arrow_closed, ticked_out, beta_in, beta_out, beta_cursor, zinc_in, zinc_out,
     alpha_again, other_in) = seen
    # A click on the arrow closes the folder and leaves the box alone.
    assert closed["alpha"] == (False, False)
    # A click on the box ticks it in and opens it; the arrow closes it again, still ticked.
    assert ticked_in["alpha"] == (True, True) and arrow_closed["alpha"] == (True, False)
    # Ticked out, it stays closed.
    assert ticked_out["alpha"] == (False, False)
    # :tick PROJECT opens a closed folder; t on a note in it ticks it out and
    # closes it, the cursor on its folder rather than the note opening it again.
    assert beta_in["beta"] == (True, True) and beta_out["beta"] == (False, False)
    assert beta_cursor == "beta"
    # Projects that count as one tick together, but only the one ticked
    # opens; they close together.
    assert zinc_in["zinc-mcp"] == (True, True) and zinc_in["zinc-desk"] == (True, False)
    assert zinc_out["zinc-mcp"] == zinc_out["zinc-desk"] == (False, False)
    # A tick in opens a folder that's closed, as palace keeps it after a restart.
    assert alpha_again["alpha"] == (True, True)
    # Ticking another in leaves a ticked folder closed by its arrow closed.
    assert other_in["alpha"] == (True, False) and other_in["beta"] == (True, True)
    seen.clear()
    drive(look, place=True)
    assert seen[0] == {"alpha": (True, False), "beta": (True, True),
                       "zinc-desk": (False, False), "zinc-mcp": (False, False)}


def test_unzooming_folds_the_projects_and_zooming_opens_them_as_left(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "beta", "gamma"):
        (vault / project).mkdir()
        (vault / project / "README.md").write_text(f"# {project}\n")
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instance"))
    (env.root / "instance").mkdir()
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = []

    def look(app):
        """Which projects are open, and where the cursor is."""
        notes = app.get_screen_notes()
        tree = notes.query_one("#notes", NotesTree)
        item = notes.current_item
        seen.append(({node.data.path for node in tree.root.children
                      if isinstance(node.data, hill.app.Folder) and node.is_expanded
                      and node.data.path in ("alpha", "beta", "gamma")},
                     item.path if isinstance(item, hill.app.Folder) else item.relpath))

    def fold(project):
        def close(app):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            next(node for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                 and node.data.path == project).collapse()
        return close

    # Every project open; alpha and beta ticked (and so open), zoomed, on a
    # note in alpha.
    drive(command("tick alpha"), command("tick beta"), "z",
          lambda app: app.select_item("alpha/README.md"), look, "z", look,
          fold("alpha"), "z", look, place=True)
    zoomed, whole, again = seen
    assert zoomed[0] == {"alpha", "beta", "gamma"}
    # Unzoomed: every project folds but the one the cursor is in, and the
    # cursor stays on its note.
    assert whole == ({"alpha"}, "alpha/README.md")
    # Zoomed again: the projects open in the zoom open again, alpha though
    # folded by hand in the whole list; gamma, outside the zoom, stays folded.
    assert again[0] == {"alpha", "beta"}
    # Unzoomed on a project's folder: that one stays open too, and what was
    # open in the zoom lasts as long as the instance.
    seen.clear()
    def on(project):
        def move(app):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            tree.move_cursor(next(node for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                                  and node.data.path == project))
        return move

    drive(on("beta"), look, "z", look, place=True)
    on_folder, whole = seen
    assert on_folder[1] == "beta"
    assert whole == ({"beta"}, "beta")
    seen.clear()
    drive(fold("beta"), "z", look, place=True)
    assert seen[0][0] == {"alpha", "beta"}


def test_a_project_leaving_the_zoom_with_its_last_session_folds(env, strip, monkeypatch):
    vault = env.root / "vault"
    for project in ("alpha", "gamma", "delta"):
        (vault / project / "work").mkdir(parents=True)
        (vault / project / "README.md").write_text(f"# {project}\n")
        (vault / project / "work" / "001-wait.md").write_text("---\nstatus: waiting\n---\n")
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instance"))
    (env.root / "instance").mkdir()
    monkeypatch.setenv("HILL_RUN", str(env.root / "run"))
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = []

    def look(app):
        """Which projects are open, and where the cursor is."""
        notes = app.get_screen_notes()
        tree = notes.query_one("#notes", NotesTree)
        item = notes.current_item
        seen.append(({node.data.path for node in tree.root.children
                      if isinstance(node.data, hill.app.Folder) and node.is_expanded
                      and node.data.path in ("alpha", "gamma", "delta")},
                     item.path if isinstance(item, hill.app.Folder) else item.relpath))

    def end(key):
        def act(app):
            claude.state_file(key).unlink()
            app.check_claude()
        return act

    gamma = str(vault / "gamma" / "work" / "001-wait.md")
    delta = str(vault / "delta" / "work" / "001-wait.md")
    # alpha ticked, gamma and delta in the zoom by their sessions, all open.
    drive(command("tick alpha"), "z", sessions({gamma: "idle", delta: "idle"}),
          lambda app: app.select_item("alpha/README.md"), look, end(gamma), look,
          lambda app: app.select_item("delta/README.md"), end(delta), look, place=True)
    both, gamma_ended, delta_ended = seen
    assert both[0] == {"alpha", "gamma", "delta"}
    # gamma's last session ended: it leaves the zoom folded; the cursor stays.
    assert gamma_ended == ({"alpha", "delta"}, "alpha/README.md")
    # On a note in delta when its session ends: delta folds, the cursor on
    # its folder rather than the note opening it again.
    assert delta_ended == ({"alpha"}, "delta")


def test_the_arrow_or_box_under_the_mouse_is_highlighted(env):
    vault = env.root / "vault"
    for project in ("alpha", "beta"):
        (vault / project).mkdir()
        (vault / project / "README.md").write_text(f"# {project}\n")
    settings = env.root / "palace" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"notes": {"zoom_on": 1, "zoom_style": "top"}}))
    seen = []

    def at(project, x):
        async def hover(app, pilot):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            node = next(node for node in tree.root.children if isinstance(node.data, hill.app.Folder)
                        and node.data.path == project)
            await pilot.hover("#notes", offset=(x, node.line))  # "▶ ☐ alpha/": the arrow at 0, the box at 2
            await pilot.pause()
            marked = {}
            for other in tree.root.children:
                if isinstance(other.data, hill.app.Folder):
                    strip = tree.render_line(other.line - tree.scroll_offset.y)
                    marked[other.data.path] = "".join(seg.text for seg in strip if seg.style and seg.style.reverse)
            seen.append(marked)
        return hover

    drive(at("alpha", 0), at("alpha", 2), at("alpha", 6), at("beta", 2), at("beta", 0))
    arrow, box, title, other_box, other_arrow = seen
    assert arrow["alpha"] in ("▶", "▼") and not arrow["beta"]
    assert box["alpha"] == UNTICKED and not box["beta"]
    assert not title["alpha"] and not title["beta"]
    assert other_box == {**other_box, "alpha": "", "beta": UNTICKED}
    assert other_arrow["beta"] in ("▶", "▼") and not other_arrow["alpha"]


def test_text_selected_in_the_preview_goes_to_the_clipboard(env):
    copied = []

    async def select(app, pilot):
        await pilot.mouse_down("#preview", offset=(0, 0))
        await pilot.hover("#preview", offset=(9, 0))
        await pilot.mouse_up("#preview", offset=(9, 0))
        await pilot.pause()
        copied.append(app._clipboard)

    drive("down", "down", select)  # Root: "Start here."
    assert copied[0].startswith("Start h") and "Start here.".startswith(copied[0])


def test_e_opens_the_note_in_micro(env):
    drive("down", "down", "e")
    assert env.launched == [["micro", str(env.root / "vault" / "Root.md")]]


def test_new_note_is_created_and_opened(env):
    result = drive("down", "n", "type:Ideas", "enter")  # from a note at the top level
    assert (env.root / "vault" / "Ideas.md").exists()
    assert result["current"] == "Ideas"
    assert env.launched[-1] == ["micro", str(env.root / "vault" / "Ideas.md")]


def test_rename_renames_the_file(env):
    keys = ["down", "down", "r"] + ["backspace"] * 4 + ["type:Home", "enter"]
    result = drive(*keys)
    assert (env.root / "vault" / "Home.md").exists() and not (env.root / "vault" / "Root.md").exists()
    assert result["current"] == "Home"


def test_toggles_hide_panes_and_are_remembered(env):
    result = drive("c", "p")
    assert result["calendar_hidden"] and result["preview_hidden"]
    prefs = json.loads((env.root / "palace" / "settings.json").read_text())
    assert prefs == {"notes": {"calendar": False, "preview": False}}
    assert drive()["calendar_hidden"]


def test_inside_hill_palace_says_hello_with_its_version(env, strip):
    drive()
    checkout = Path(hill.app.__file__).resolve().parents[2]
    described = subprocess.run(["git", "-C", str(checkout), "describe", "--always", "--dirty"],
                               capture_output=True, text=True).stdout.strip()
    assert described and strip.version == described


def test_palace_off_a_checkout_says_its_packages_version(tmp_path):
    assert hill.app._version(tmp_path) == importlib.metadata.version("hill")


def test_inside_hill_palace_says_hello_with_its_profile_and_app_keys(env, strip, scripts):
    result = drive()
    assert strip.hello == ("palace", str(PROFILE), APP_KEYS)
    assert (strip.commands, strip.help) == (COMMANDS, HELP)
    # Keys for the whole app are in hill-ops's strip, not under the panes.
    assert result["list_keys"] == ["edit", "new", "search", "map", "in progress", "zoom", "rename", "tick"]


def test_outside_hill_the_pane_key_lines_keep_every_key(env):
    assert drive()["list_keys"] == ["edit", "new", "search", "map", "settings", "quit", "in progress", "zoom", "rename", "tick",
                                    "next pane"]


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr  # git says why
    return done


def test_sync_commits_changes(env):
    vault = env.root / "vault"
    git(vault, "init", "-q")
    git(vault, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "start")
    assert "3 changes not committed" in git_state(vault)
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=vault)
    assert sync_vault(vault) == "palace: committed 3 changes"
    assert "no remote" in git_state(vault)
    assert sync_vault(vault) == ""


def test_map_starts_at_the_home_note(env):
    result = drive("m")
    assert result["current"] == "garden"  # keeps the list's note
    assert result["in_map"]
    assert result["map"] == [(0, "   Root"), (1, "   Projects  1 link"), (2, "   garden  1 link")]
    assert "map from Root" in result["header"]
    assert result["list_keys"][:3] == ["edit", "open/close", "map from here"]


def test_the_home_note_nearest_the_top_wins(env):
    vault = env.root / "vault"
    (vault / "Root.md").rename(vault / "Home.md")
    (vault / "Home.md").write_text("---\ntitle: Home\n---\n[[Projects]]\n")
    (vault / "projects" / "Root.md").write_text("---\ntitle: Root\n---\nAn old vault's home.\n")
    result = drive("m")
    assert result["map"][0] == (0, "   Home")


def test_map_marks_cycles(env):
    # garden links back to Projects, which is already on the path.
    result = drive("m", "right")  # on garden, which links back to Projects
    assert (3, "↺ Projects") in result["map"]


def test_missing_link_can_be_created(env):
    root = env.root / "vault" / "Root.md"
    root.write_text(root.read_text() + "Later: [[Someday]]\n")
    # The map opens on garden; the missing note is the line below.
    result = drive("m", "down")
    assert result["map"][-1] == (1, "Someday  no note yet")
    assert result["list_keys"][0] == "create note"
    drive("m", "down", "e")
    assert (env.root / "vault" / "Someday.md").exists()
    assert env.launched[-1] == ["micro", str(env.root / "vault" / "Someday.md")]


def test_map_from_here_shows_who_links_to_it(env):
    # The map opens on the list's note (garden); up is Projects.
    result = drive("m", "up", "g")
    assert result["map"][0] == (0, "   Projects")
    assert result["map"][1] == (1, "↖ linked from 2 notes")
    assert "map from Projects" in result["header"]


def test_notes_nothing_links_to_are_listed(env):
    (env.root / "vault" / "Loose.md").write_text("on its own")
    assert drive("m")["map"][-1] == (1, "not linked from anywhere (1)")


def test_preview_lists_links(env):
    assert "links to Projects" in drive("down", "down")["preview_title"]  # Root


def test_back_to_the_list_keeps_the_note(env):
    result = drive("m", "up", "m")
    assert not result["in_map"] and result["current"] == "Projects"


def test_micro_runs_in_the_notes_repository(env):
    project = env.root / "vault" / "projects"
    git(project, "init", "-q")
    drive("e")  # the first note, garden, is in projects/
    assert env.cwds[-1] == project
    drive("down", "down", "e")  # Root, at the top: the vault itself
    assert env.cwds[-1] == env.root / "vault"


def test_header_shows_the_git_state_of_the_notes_repository(env):
    project = env.root / "vault" / "projects"
    git(project, "init", "-q")
    assert "projects: 1 change not committed" in drive()["header"]  # garden, in projects/
    header = drive("down", "down")["header"]  # Root, at the top: no repository
    assert "not in git" in header and "projects:" not in header


def test_no_sync_for_a_folder_inside_a_repository(env):
    repo = env.root / "vault"
    git(repo, "init", "-q")
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo)
    assert sync_vault(repo / "projects") == ""
    assert "3 changes not committed" in git_state(repo)


def test_sync_commits_only_notes_and_documents(env):
    vault = env.root / "vault"
    git(vault, "init", "-q")
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=vault)
    (vault / "tool.py").write_text("print('code')")
    (vault / "photo.png").write_bytes(b"png")
    (vault / "map.canvas").write_text("{}")
    (vault / "api.schema.json").write_text("{}")
    (vault / "staged.py").write_text("x = 1")
    git(vault, "add", "staged.py")  # staged by hand: stays out of palace's commit
    assert "5 changes not committed" in git_state(vault)  # 3 notes, canvas, schema
    assert sync_vault(vault) == "palace: committed 5 changes"
    committed = subprocess.run(["git", "show", "--name-only", "--format="], cwd=vault, capture_output=True, text=True).stdout.split()
    assert sorted(committed) == ["Projects.md", "Root.md", "api.schema.json", "map.canvas", "projects/garden.md"]
    status = subprocess.run(["git", "status", "--porcelain"], cwd=vault, capture_output=True, text=True).stdout
    assert "A  staged.py" in status and "?? tool.py" in status and "?? photo.png" in status


def repo_with_remote(env):
    """The vault as a repository whose branch tracks a remote."""
    vault = env.root / "vault"
    git(vault, "init", "-q")
    git(vault, "config", "user.name", "t")
    git(vault, "config", "user.email", "t@t")
    git(vault, "commit", "-q", "--allow-empty", "-m", "start")
    git(env.root, "init", "-q", "--bare", "remote.git")
    git(vault, "remote", "add", "origin", str(env.root / "remote.git"))
    git(vault, "push", "-q", "-u", "origin", "HEAD")
    return vault


def test_a_done_item_shows_how_far_it_has_got_in_git(env, monkeypatch):
    vault = repo_with_remote(env)
    item = vault / "work" / "001-thing.md"
    item.parent.mkdir()
    item.write_text("---\nstatus: done\n---\n")
    outside = env.root / "elsewhere.md"
    outside.write_text("---\nstatus: done\n---\n")
    seen = [done_states([item, outside])]
    git(vault, "add", "work")
    git(vault, "commit", "-q", "-m", "item")
    seen.append(done_states([item])[item])
    git(vault, "push", "-q")
    seen.append(done_states([item])[item])
    assert seen == [{item: "to commit", outside: "done"}, "to push", "done"]
    # The day of its last commit, for when it has no since:.
    assert last_commits([item, outside]) == {item: date.today()}
    # The list marks it, and counts it in its folder while it wants a push.
    item.write_text("---\nstatus: done\n---\nmore\n")
    git(vault, "commit", "-q", "-am", "more")
    result = drive()
    assert (1, "☐ work/  ↑ 1 to push") in result["visible"] and result["dots"]["001-thing"] == "to push"
    # A push changes no note: palace's look at git shows it.
    monkeypatch.setattr(hill.app, "GIT_POLL_SECONDS", 0.05)
    result = drive(lambda app: git(vault, "push", "-q"), _outside)
    assert (1, "☐ work/") in result["visible"] and result["dots"]["001-thing"] == "done"


def test_a_done_item_says_whose_commits_keep_it_to_push(env):
    vault = repo_with_remote(env)
    work = vault / "work"
    work.mkdir()
    first, second = work / "001-first.md", work / "002-second.md"
    first.write_text("---\nstatus: done\n---\n")
    second.write_text("---\nstatus: doing\n---\n")
    git(vault, "add", "work")
    git(vault, "commit", "-q", "-m", "items")
    git(vault, "push", "-q")
    # 002's session writes itself back and edits 001 in the same commit.
    first.write_text("---\nstatus: done\n---\nNamed by 002.\n")
    second.write_text("---\nstatus: doing\n---\nMore.\n")
    git(vault, "commit", "-q", "-am", "Work item 002: notes 001 too")
    sha = git(vault, "rev-parse", "--short", "HEAD").stdout.strip()
    made = Commit(sha, "Work item 002: notes 001 too", (vault.resolve() / "work" / "002-second.md",))
    assert to_push([first, second]) == {first: [made], second: [made._replace(by=())]}
    assert done_states([first]) == {first: "to push"}
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        info = notes.note_info(next(n for n in notes.notes if n.path == first))
        seen["to_push"] = info["to_push"]
        seen["heading"] = str(heading(info))

    result = drive(look)
    assert (2, " ↑ 001-first  ← 002") in result["visible"] and result["dots"]["001-first"] == "to push"
    assert seen["to_push"] == [{"sha": sha, "subject": "Work item 002: notes 001 too", "by": "002"}]
    assert f"\nto push  002 · {sha} Work item 002: notes 001 too" in seen["heading"]
    # A commit of its own: no ←, since that blue is no surprise; the
    # heading names both, newest first, at most PUSH_LINES.
    for i in range(3):
        first.write_text(f"---\nstatus: done\n---\nNamed by 002.\nMine {i}.\n")
        git(vault, "commit", "-q", "-am", f"Work item 001: line {i}")
    result = drive(look)
    assert (2, " ↑ 001-first") in result["visible"] and result["dots"]["001-first"] == "to push"
    assert [c["by"] for c in seen["to_push"]] == ["", "", "", "002"]
    assert seen["heading"].count(" Work item 001: line ") == 3
    assert "Work item 002" not in seen["heading"] and seen["heading"].endswith("+1 more")
    # Once pushed, nothing to name.
    git(vault, "push", "-q")
    assert drive(look)["dots"]["001-first"] == "done" and seen["to_push"] == []
    assert "to push" not in seen["heading"]


def test_git_stamp_changes_when_git_would_see_a_change(env, monkeypatch):
    vault = repo_with_remote(env)
    assert git_stamp(env.root) is None  # not a repository
    assert git_stamp(vault) is None  # changed too recently to vouch for
    monkeypatch.setattr(hill.sync, "_FRESH_NS", 0)
    stamp = git_stamp(vault)
    (vault / "Root.md").write_text("Changed.\n")  # the vault's stamp sees that
    done_states([vault / "Root.md"]), last_commits([vault / "Root.md"])  # palace's own look at git
    assert git_stamp(vault) == stamp
    for change in (lambda: git(vault, "add", "Root.md"),
                   lambda: git(vault, "commit", "-q", "-m", "edit"),
                   lambda: git(vault, "push", "-q"),
                   lambda: git(vault, "switch", "-q", "-c", "runner/x")):
        change()
        assert git_stamp(vault) != stamp
        stamp = git_stamp(vault)


def test_palace_looks_at_git_again_only_once_something_changed(env, monkeypatch):
    vault = repo_with_remote(env)
    item = vault / "work" / "001-thing.md"
    item.parent.mkdir()
    item.write_text("---\nstatus: done\n---\n")
    git(vault, "add", "work")
    git(vault, "commit", "-q", "-m", "item")
    monkeypatch.setattr(hill.sync, "_FRESH_NS", 0)
    looks = []
    real = hill.app.last_commits
    monkeypatch.setattr(hill.app, "last_commits", lambda *args: looks.append(1) or real(*args))
    seen = []

    async def poll(app):
        notes = app.get_screen_notes()
        for _ in range(3):
            notes.poll_git()
            await _workers_done(app)
        seen.append((len(looks), notes.done_states[item]))
        git(vault, "push", "-q")  # changes no note
        notes.poll_git()
        await _workers_done(app)
        seen.append((len(looks), notes.done_states[item]))

    drive(poll)
    # Once as it starts, once on the first look, then not until the push.
    assert seen == [(2, "to push"), (3, "done")]


def test_sync_pushes_palace_commits(env):
    vault = repo_with_remote(env)
    assert sync_vault(vault) == "palace: committed 3 changes · pushed"
    assert "all pushed" in git_state(vault)


def test_sync_leaves_your_own_commits_to_you(env):
    vault = repo_with_remote(env)
    (vault / "tool.py").write_text("print('code')")
    git(vault, "add", "tool.py")
    git(vault, "commit", "-q", "-m", "Add a tool")
    # Pushing palace's commit would take yours along.
    assert sync_vault(vault) == "palace: committed 3 changes · not pushed, with 1 commit of your own waiting"
    assert "2 commits not pushed" in git_state(vault)
    # Once you've pushed yours, palace pushes its own again.
    git(vault, "push", "-q")
    (vault / "Root.md").write_text("Changed.\n")
    assert sync_vault(vault) == "palace: committed 1 change · pushed"


def test_sync_without_commits_of_its_own_pushes_nothing(env):
    vault = repo_with_remote(env)
    git(vault, "add", "Root.md")
    git(vault, "commit", "-q", "-m", "Edit Root by hand")
    assert sync_vault(vault, commit=False) == ""
    assert "1 commit not pushed" in git_state(vault)


def test_a_failed_push_is_reported_without_gits_message(env):
    vault = repo_with_remote(env)
    shutil.rmtree(env.root / "remote.git")  # the remote has gone
    failed = []
    report = sync_vault(vault, failed=failed.append)
    assert report.startswith("palace: committed 3 changes · push failed: ")  # git's message is for you
    assert failed == ["push failed"]  # hill-ops's log gets palace's words


def test_after_quitting_palace_says_hello_again_to_report_the_sync(monkeypatch):
    folder = Path(tempfile.mkdtemp(prefix="pw", dir="/tmp"))  # socket paths must be short
    received = []

    async def go():
        async def serve(reader, writer):
            while raw := await reader.readline():
                received.append(json.loads(raw))

        server = await asyncio.start_unix_server(serve, path=str(folder / "c.sock"))
        monkeypatch.setenv("HILL_SOCKET", str(folder / "c.sock"))
        await asyncio.to_thread(hill._report_to_hill, ["push failed"])
        await asyncio.sleep(0.1)
        server.close()

    try:
        asyncio.run(go())
        monkeypatch.setenv("HILL_SOCKET", str(folder / "gone.sock"))
        hill._report_to_hill(["push failed"])  # hill-ops has gone: nothing happens
    finally:
        shutil.rmtree(folder)
    assert [(m["method"], m["params"]) for m in received] == [("hello", {"app": "palace"}), ("error", {"what": "push failed"})]


def test_markdown_links_count_in_the_map(env):
    root = env.root / "vault" / "Root.md"
    root.write_text(root.read_text() + "See [garden](projects/garden.md) and [plans](plans/next.md).\n")
    result = drive("down", "down")  # Root
    assert "links to Projects, garden, plans/next.md (no note yet)" in result["preview_title"]
    # Root → Projects → garden, then garden (linked directly) → Projects, then the
    # missing note. The map opens on the first garden, three lines above it.
    result = drive("m", "down", "down", "down")
    assert result["map"][-1] == (1, "plans/next.md  no note yet")
    assert result["list_keys"][0] == "create note"
    drive("m", "down", "down", "down", "e")
    assert (env.root / "vault" / "plans" / "next.md").exists()


def test_closed_folders_stay_closed(env):
    # Close projects/ (the cursor starts on garden, inside it), then edit Root.
    result = drive("up", "enter", "down", "down", "e")
    assert env.launched[-1][1].endswith("Root.md")
    assert (1, "☐ projects/") in result["visible"]
    assert not any("garden" in label for _, label in result["visible"])
    prefs = json.loads((env.root / "palace" / "settings.json").read_text())
    assert prefs["notes"]["collapsed"] == ["projects"]
    # Remembered next time, and opened again while a search needs it.
    assert not any("garden" in label for _, label in drive()["visible"])
    assert any("garden" in label for _, label in drive("slash", "type:ga", "enter")["visible"])


def test_map_branches_stay_as_left_while_editing(env):
    # Close Projects' branch, then edit Root: it stays closed.
    result = drive("m", "up", "left", "up", "e")
    assert env.launched[-1][1].endswith("Root.md")
    assert result["map"] == [(0, "   Root"), (1, "   Projects  1 link")]
    # Open garden's branch, then edit garden: it stays open.
    result = drive("m", "right", "e")
    assert env.launched[-1][1].endswith("garden.md")
    assert (3, "↺ Projects") in result["map"]


def test_settings_open_in_hills_strip_where_the_focus_is(env, strip):
    drive("comma")
    drive("tab", "comma")
    drive("tab", "tab", "comma")
    drive("m", "comma")  # the map is in the list's place
    groups = [params["group"] for method, params in strip.sent if method == "settings.open"]
    assert groups == ["list", "calendar", "preview", "list"]


def test_a_setting_changed_in_hill_applies_at_once(env, strip):
    def change(app):  # what hill-ops does: write the file, then tell palace
        prefs = env.root / "palace" / "settings.json"
        prefs.parent.mkdir(exist_ok=True)
        prefs.write_text(json.dumps({"notes": {"calendar": False}}))
        strip.handlers["settings.changed"]({"group": "calendar", "key": ["notes", "calendar"], "value": False})

    assert not drive()["calendar_hidden"]
    assert drive(change)["calendar_hidden"]


def test_a_click_in_hills_strip_runs_only_palaces_own_keys(env, strip):
    result = drive(
        lambda app: strip.handlers["run"]({"action": "app.settings"}),
        lambda app: strip.handlers["run"]({"action": "app.exit"}),  # not one of palace's hints
    )
    assert ("settings.open", {"group": "list"}) in strip.sent
    assert result["running"]
    assert used(strip) == []  # hill-ops logs a hint itself, as `run`


def used(strip):
    """The `used` palace sent. Each part must be a section of palace's help:
    hill-ops's log drops any other (hill-ops used_words), as it dropped
    read_replica_report's part Overview on server, 2026-11-15 (work/126)."""
    sent = [(p["action"], p["by"], p["part"]) for m, p in strip.sent if m == "used"]
    sections = [section for section, _ in hill.app.HELP]
    assert [part for _, _, part in sent if part not in sections] == []
    return sent


def test_palaces_own_keys_and_clicks_go_in_hills_log_by_name(env, strip):
    async def click(app, pilot):
        await pilot.click("#notes", offset=(4, 2))
        await pilot.pause()

    async def arrow(app, pilot):
        await pilot.click("#notes", offset=(0, 0))  # "▼ ☐ projects/": the arrow
        await pilot.pause()

    drive("down", "down", "m", "down", "m", "slash", "type:secret", "escape", click, arrow)
    assert used(strip)[:6] == [
        ("cursor_down", "key", "List"), ("cursor_down", "key", "List"),
        ("toggle_map", "key", "List"),  # the part the key was pressed in, not the one it opened
        ("cursor_down", "key", "Map"), ("toggle_map", "key", "Map"),
        ("search", "key", "List"),
    ]
    assert used(strip)[-3:] == [
        ("clear_filter", "key", "List"), ("select_cursor", "click", "List"), ("toggle_node", "click", "List"),
    ]
    assert "secret" not in json.dumps([p for m, p in strip.sent if m == "used"])  # what you type never


def test_a_use_that_warned_instead_of_acting_says_noop_in_hills_log(env, strip):
    # hill-ops work/057: Textual says an action ran whenever its method exists, so t with
    # no project under the cursor logged `tick` like one that worked.
    seen = []
    drive(lambda app: app.select_item("Root.md"), "t", lambda app: seen.extend(n.message for n in app.app._notifications),
          "down")
    assert any("No project" in message for message in seen)
    ticks = [p for m, p in strip.sent if m == "used" and p["action"] == "tick"]
    assert [(p["by"], p.get("outcome")) for p in ticks] == [("key", "noop")]
    moved = [p for m, p in strip.sent if m == "used" and p["action"] == "cursor_down"]
    assert moved and "outcome" not in moved[0]  # one that acted says nothing: most can't tell


def test_a_click_that_hit_nothing_goes_in_hills_log_by_what_it_was_on(env, strip):
    # hill-ops work/057: Pierre clicks for half his uses, and a click off any line, on the
    # top line or on the calendar's margin logged nothing: the action `nothing`, with
    # `on`, the kind of thing under it, never which.
    async def clicks(app, pilot):
        await pilot.click("#notes", offset=(4, 15))  # below the vault's few lines
        await pilot.click("#header", offset=(1, 0))
        await pilot.click("ActivityCalendar", offset=(0, 0))  # the weekdays' margin
        await pilot.pause()

    drive(clicks)
    nothing = [(p["part"], p.get("on")) for m, p in strip.sent if m == "used" and p["action"] == "nothing"]
    assert nothing == [("List", "blank"), ("List", "header"), ("Calendar", "blank")]
    assert all(p["by"] == "click" for m, p in strip.sent if m == "used" and p["action"] == "nothing")


def test_a_select_on_a_folder_goes_in_hills_log_as_the_toggle_it_is(env, strip):
    """Tree's auto_expand folds or opens a folder on a select, whether by a
    click on its name or Enter, so the log is told what happened: not a pick."""
    expanded = []

    def folder(app):
        expanded.append(app.screen.query_one("#notes").root.children[0].is_expanded)

    async def name(app, pilot):
        await pilot.click("#notes", offset=(6, 0))  # "▼ ☐ projects/": its name
        await pilot.pause()

    drive(folder, name, folder, "enter", folder)
    assert expanded == [True, False, True]  # both really folded or opened it
    assert used(strip) == [("toggle_node", "click", "List"), ("toggle_node", "key", "List")]


def test_a_use_in_the_list_says_what_kind_of_line_it_was_on_never_which(env, strip, work_scan, scripts):
    """work/113: to see which fix the finds call for, a pick or a fold says
    what kind of line it was on, whose turn an item was and where the
    Overview lists it, which way a fold went, and every use in the list
    whether it was zoomed and how long the list was."""
    scanned_items(env, work_scan, TURN_ROWS[0], TURN_ROWS[7])  # 001 your turn, 008 doing, nobody's

    def to(relpath):
        def move(app):
            tree = app.screen.query_one("#notes")
            nodes, found = [tree.root], None
            while nodes and found is None:
                node = nodes.pop()
                data = node.data
                if (data.path if isinstance(data, hill.app.Folder) else getattr(data, "relpath", None)) == relpath:
                    found = node
                nodes.extend(node.children)
            tree.move_cursor(found)
        return move

    def wheel(app):
        app.screen.query_one("#notes").on_mouse_scroll_down(None)

    async def arrow(app, pilot):
        await pilot.click("#notes", offset=(0, 0))  # "▶ ☐ projects/": its arrow, read before it opens
        await pilot.pause()

    drive(to("projects/work/001-yours.md"), "enter", to("projects/work/008-nobody.md"), "enter",
          to("projects/work"), "enter", "enter", to("projects"), "enter", arrow, wheel)
    sent = [p for m, p in strip.sent if m == "used" and p["part"] == "List" and p["action"] != "cursor_down"]
    lines = {p.pop("lines") for p in sent}
    assert all(type(n) is int and n > 0 for n in lines)
    assert sent == [
        {"action": "select_cursor", "by": "key", "part": "List", "line": "item", "turn": "yours", "overview": "top", "zoomed": "no"},
        {"action": "select_cursor", "by": "key", "part": "List", "line": "item", "turn": "other", "overview": "quiet", "zoomed": "no"},
        {"action": "toggle_node", "by": "key", "part": "List", "line": "folder", "fold": "close", "zoomed": "no"},
        {"action": "toggle_node", "by": "key", "part": "List", "line": "folder", "fold": "open", "zoomed": "no"},
        {"action": "toggle_node", "by": "key", "part": "List", "line": "project", "fold": "close", "zoomed": "no"},
        {"action": "toggle_node", "by": "click", "part": "List", "line": "project", "fold": "open", "zoomed": "no"},
        {"action": "scroll_down", "by": "wheel", "part": "List", "zoomed": "no"},
    ]


def test_a_select_on_a_maps_line_is_a_select_though_it_folds(env, strip):
    """A map line with links folds on a select too, but it's no folder: the pick stays a pick."""
    drive("m", "up", "enter")
    assert used(strip)[-1] == ("select_cursor", "key", "Map")


def test_a_command_from_hills_strip_is_not_a_use(env, strip):
    drive(lambda app: strip.handlers["command"]({"line": "zoom"}))
    assert used(strip) == []  # hill-ops logs it itself, as `command`


def test_the_previews_keys_go_in_hills_log_as_the_previews(env, strip):
    drive(lambda app: app.side_said("preview", "used", {"action": "scroll_down"}),
          lambda app: app.side_said("preview", "used", {"action": "scroll_up", "by": "wheel"}),
          lambda app: app.side_said("preview", "key", {"action": "full"}))
    assert used(strip) == [("scroll_down", "key", "Preview"), ("scroll_up", "wheel", "Preview"), ("full", "key", "Preview")]


def test_a_click_on_the_previews_text_goes_in_hills_log_with_what_it_was_on(env, strip):
    # hill-ops work/057: the side pane's words pass through, from their fixed sets only.
    drive(lambda app: app.side_said("preview", "used", {"action": "nothing", "by": "click", "on": "text"}),
          lambda app: app.side_said("preview", "used", {"action": "nothing", "by": "click", "on": "Secret plans"}))
    sent = [p for m, p in strip.sent if m == "used"]
    assert sent == [{"action": "nothing", "by": "click", "part": "Preview", "on": "text"},
                    {"action": "nothing", "by": "click", "part": "Preview"}]


def test_the_wheel_over_the_list_and_the_map_goes_in_hills_log(env, strip):
    def wheel(kind, where="#notes"):
        async def turn(app, pilot):
            await pilot._post_mouse_events([kind], where, offset=(4, 2))
            await pilot.pause()
        return turn

    drive(wheel(events.MouseScrollDown), wheel(events.MouseScrollUp), "m", wheel(events.MouseScrollDown, "#map"))
    assert used(strip) == [
        ("scroll_down", "wheel", "List"), ("scroll_up", "wheel", "List"), ("toggle_map", "key", "List"),
        ("scroll_down", "wheel", "Map"),
    ]


def test_a_click_in_the_list_is_the_lists_though_the_preview_had_the_focus(env, strip):
    async def click(app, pilot):
        await pilot.click("#notes", offset=(4, 2))
        await pilot.pause()

    # The preview's pane had the focus; palace hears it has it back only after the click.
    drive(lambda app: app.side_said("preview", "focus", {}), click)
    assert used(strip) == [("select_cursor", "click", "List")]


def test_outside_hill_settings_run_on_their_own(env):
    drive("tab", "comma")
    assert env.launched[-1] == [sys.executable, "-m", "hill_ops", "settings", "calendar"]


def test_projects_without_notes_are_listed(env):
    (env.root / "vault" / "papers").mkdir()
    visible = drive()["visible"]
    assert (1, "☐ papers/  no notes") in visible
    # n on it writes the project's first note there.
    keys = ["up"] * 5 + ["n", "type:Reading list", "enter"]  # papers/ is the first folder
    drive(*keys)
    assert (env.root / "vault" / "papers" / "Reading list.md").exists()


def test_micro_runs_in_the_project_folder_without_a_repository(env):
    drive("e")  # garden, in projects/, which isn't a repository here
    assert env.cwds[-1] == env.root / "vault" / "projects"


@pytest.fixture
def terminal(monkeypatch):
    """palace in a terminal, outside hill-ops, with hill-ops installed: records the
    runs of hill-ops that would start palace inside it, each ending with the
    next of `terminal.statuses`."""
    runs, envs = [], []
    statuses = [0]
    monkeypatch.delenv("HILL_SOCKET", raising=False)
    monkeypatch.delenv("PALACE_NO_HILL", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(hill, "_hill_installed", lambda: True)

    def call(argv, env):
        runs.append(argv)
        envs.append(env)
        # The palace inside says which instance hill-ops runs in, as it starts.
        inside = {hill.AGAIN: env[hill.AGAIN], "HILL_SOCKET": "/x.sock", "HILL_INSTANCE": f"/i/{len(runs)}-x"}
        with mock.patch.dict(os.environ, inside):
            hill.into_hill([])
        return statuses.pop(0)

    monkeypatch.setattr(subprocess, "call", call)
    return SimpleNamespace(runs=runs, envs=envs, statuses=statuses)


def test_palace_starts_itself_inside_hill_and_again_to_restart_it_all(terminal):
    terminal.statuses[:] = [RESTART_ALL, 3]
    with pytest.raises(SystemExit) as ended:
        hill.into_hill(["~/notes"])
    run = ["--", str(Path(sys.executable).with_name("palace")), "_loop", "~/notes"]
    # Started again, it's in the same instance.
    assert terminal.runs == [[*hill.HILL_OPS, *run], [*hill.HILL_OPS, "--as", "1-x", *run]] and ended.value.code == 3


def test_palace_passes_which_instance_on_to_hill(terminal):
    with pytest.raises(SystemExit):
        hill.into_hill([], "resume")
    assert terminal.runs[0][:5] == [*hill.HILL_OPS, "--resume", "--"]


def from_checkouts(monkeypatch, tmp_path):
    """palace started from a live checkout (/live/a), with a newer one made
    (/live/b) and `current` naming /live/c; returns the checkouts proven."""
    first = tmp_path / "live" / "a" / "hill" / ".venv" / "bin" / "python"
    first.parent.mkdir(parents=True)
    first.touch()
    monkeypatch.setattr(sys, "executable", str(first))
    monkeypatch.setattr(hill.restart, "live_python", lambda: "/live/b/hill/.venv/bin/python")
    monkeypatch.setattr(hill.restart, "proven_python", lambda: "/live/c/hill/.venv/bin/python")
    monkeypatch.setattr(hill.restart, "live_dir", lambda python=None: Path(python).parents[3] if python else None)
    proved = []
    monkeypatch.setattr(hill.restart, "prove", proved.append)
    return first, proved


def test_restart_all_starts_hill_ops_on_the_newest_checkout(terminal, monkeypatch, tmp_path):
    """hill-ops work/053: `:restart all` brings up hill-ops's new code, the
    newest checkout's, and tells palace which checkout hill-ops runs."""
    from_checkouts(monkeypatch, tmp_path)
    terminal.statuses[:] = [RESTART_ALL, 0]
    with pytest.raises(SystemExit):
        hill.into_hill([])
    new = "/live/b/hill/.venv/bin/python"
    assert terminal.runs[1][:3] == [new, "-m", "hill_ops"]
    assert terminal.runs[1][-2:] == [str(Path(new).with_name("palace")), "_loop"]
    assert terminal.envs[1][hill.restart.OPS] == "/live/b"


def test_a_hill_ops_that_fails_at_start_runs_the_last_checkout_that_ran(terminal, monkeypatch, tmp_path):
    """hill-ops work/053: a new hill-ops that fails within START_SECONDS
    after `:restart all` gives way to the one that ran before it, and
    palace-loop, inside it, says why. `current` is palace's record, proven
    by palace running: hill-ops never writes it, so neither half's fallback
    can name the other's broken checkout."""
    first, proved = from_checkouts(monkeypatch, tmp_path)
    terminal.statuses[:] = [RESTART_ALL, 1, RESTART_ALL, 0]
    with pytest.raises(SystemExit) as ended:
        hill.into_hill([])
    assert [run[0] for run in terminal.runs] == [str(first), "/live/b/hill/.venv/bin/python", str(first),
                                                 "/live/b/hill/.venv/bin/python"]
    assert terminal.envs[2][hill.restart.OPS] == str(first.parents[3])
    told = terminal.envs[2][hill.restart.FELL_BACK]
    assert "hill-ops on b failed to start (status 1): back on a" in told
    assert hill.restart.FELL_BACK not in terminal.envs[1] and ended.value.code == 0
    assert proved == []


def test_a_hill_ops_that_ends_at_once_on_its_first_run_is_not_run_again(terminal, monkeypatch, tmp_path):
    """A first run that ends at once with a failure may be you: a `--resume`
    list left with no pick ends 1, as a crash does. Only a restart falls back."""
    first, proved = from_checkouts(monkeypatch, tmp_path)
    terminal.statuses[:] = [1]
    with pytest.raises(SystemExit) as ended:
        hill.into_hill([], "resume")
    assert len(terminal.runs) == 1 and ended.value.code == 1 and proved == []


def test_palace_loop_says_why_its_hill_ops_fell_back(monkeypatch):
    reported, envs = [], []
    monkeypatch.setenv(hill.restart.FELL_BACK, "hill-ops on b failed to start (status 1): back on a")
    monkeypatch.setattr(hill.restart, "report", lambda what, wait=0.0: reported.append((what, wait)))
    monkeypatch.setattr(hill.restart.signal, "signal", lambda *_: None)  # not pytest's Ctrl-C
    monkeypatch.setattr(subprocess, "call", lambda argv, env: (envs.append(env), 0)[1])
    with pytest.raises(SystemExit):
        hill.restart.loop([])
    # It waits for the strip, which serves the channel and may not be up yet.
    assert [what for what, _ in reported] == ["hill-ops on b failed to start (status 1): back on a"]
    assert reported[0][1] > 0
    assert hill.restart.FELL_BACK not in envs[0]  # told once, not again on each restart


def test_palace_loop_runs_palace_again_to_restart_it(monkeypatch):
    runs, statuses = [], [RESTART, RESTART, 0]

    def call(argv, env):
        runs.append((argv, env[LOOP]))
        return statuses.pop(0)

    monkeypatch.setattr(subprocess, "call", call)
    monkeypatch.setattr(hill.restart.signal, "signal", lambda *_: None)  # not pytest's Ctrl-C
    with pytest.raises(SystemExit) as ended:
        hill.restart.loop(["~/notes"])
    run = ([sys.executable, "-m", "hill", "~/notes"], str(os.getpid()))
    assert runs == [run] * 3 and ended.value.code == 0


def test_a_pane_watches_its_own_code(tmp_path):
    files = own_files()
    assert Path(hill.app.__file__).resolve() in files
    assert Path(json.__file__).resolve() not in files  # the standard library
    assert not any("site-packages" in path.parts for path in files)  # installed packages
    code = tmp_path / "code.py"
    code.write_text("one")
    watch = CodeWatch()
    watch.files = {code: code.stat().st_mtime}
    assert not watch.changed()
    os.utime(code, (0, 0))
    assert watch.changed()


def changed_code(app):
    """palace's code changed, as its look every few seconds would find."""
    app.code.files = {Path("/nonexistent/palace.py"): 0.0}
    app.check_code()


def test_restart_restarts_palace_once_micro_closes(env, strip):
    result = drive(changed_code)
    assert "restart pending" in result["header"] and result["running"]
    # Opening micro, which would hold the restart back, asks first; Esc goes on.
    answer = lambda value: lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})
    result = drive(changed_code, "e", answer(None))
    assert strip.asked()[-1]["question"] == "palace has a restart pending: Ret restarts it first, Esc goes on"
    assert env.launched[-1][0] == "micro" and result["running"]
    # Ret restarts first.
    result = drive(changed_code, "e", answer("restart"))
    assert not result["running"] and result["return_code"] == RESTART
    # While micro is open, the restart waits for it.
    micro_open = lambda app: setattr(app, "over", lambda: None)
    result = drive(changed_code, micro_open, command("restart"))
    assert "restart once micro or the shell closes" in result["header"] and result["running"]
    result = drive(changed_code, micro_open, command("restart"), lambda app: app.client.handlers["over.done"]({}))
    assert not result["running"] and result["return_code"] == RESTART


def test_a_click_on_restart_pending_in_the_top_line_restarts(env, strip):
    async def click(app, pilot):
        header = app.get_screen_notes().query_one("#header")
        at = str(header.render()).index(":restart pending")
        await pilot.click(header, offset=(1 + at + 3, 0))  # its left padding, then into the words

    result = drive(changed_code)
    assert "·  :restart pending  ·" in result["header"]
    result = drive(changed_code, click, size=(300, 36))  # the test's folder makes a long top line
    assert not result["running"] and result["return_code"] == RESTART
    # A click on a chip is a click in hill-ops's log, not a key (hill-ops work/057;
    # known-issues used-by-mislabelled: 145 of 153 restart_pending runs said key).
    assert ("restart_pending", "click", "List") in used(strip)


def test_restart_with_nothing_pending_does_nothing_but_all_restarts_everything(env, strip):
    assert drive(command("restart"))["running"]
    result = drive(command("restart all"))
    assert not result["running"] and result["return_code"] == RESTART_ALL


@pytest.mark.parametrize("why", ["inside hill-ops", "opted out", "no terminal", "no hill-ops"])
def test_palace_stays_on_its_own_when(terminal, monkeypatch, why):
    if why == "inside hill-ops":
        monkeypatch.setenv("HILL_SOCKET", "/tmp/x.sock")
    elif why == "opted out":
        monkeypatch.setenv("PALACE_NO_HILL", "1")
    elif why == "no terminal":
        monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    else:
        monkeypatch.setattr(hill, "_hill_installed", lambda: False)
    hill.into_hill([])
    assert terminal.runs == []


def test_help_opens_in_the_strip_on_the_part_with_focus(env, strip):
    drive("question_mark")
    drive("tab", "question_mark")
    drive("tab", "tab", "question_mark")
    drive("m", "question_mark")
    sections = [params["section"] for method, params in strip.sent if method == "help.open"]
    assert sections == ["List", "Calendar", "Preview", "Map"]


def test_colon_opens_the_command_line(env, strip):
    drive("colon")
    assert ("command.open", {}) in strip.sent


def test_space_opens_the_key_tree_in_the_list_and_the_map(env, strip):
    drive("space")
    drive("m", "space")
    assert [method for method, _ in strip.sent if method == "tree.open"] == ["tree.open", "tree.open"]
    assert strip.tree == [branch for branch in hill.app.TREE if branch[0] != "s"]  # no sync or scan here
    assert ("Space", "keys", "hill.tree") in strip.hello[2]


def test_alt_c_opens_the_panel_on_claude_where_the_focus_is(env, strip):
    drive("alt+c")
    drive("tab", "tab", "alt+c")
    assert [params for method, params in strip.sent if method == "claude.open"] == [{"group": "list"}, {"group": "preview"}]
    assert ("Alt-c", "Claude", "hill.claude") in strip.hello[2]  # a click on the strip goes to hill-ops itself
    assert strip.docs == str(README) and "## The links map" in README.read_text()


def command(line):
    """What hill-ops sends when `line` is entered on its command line."""
    return lambda app: app.client.handlers["command"]({"line": line})


def test_a_toggle_tells_hills_log_the_setting_it_changed(env, strip):
    # hill-ops work/057 (hill known-issues toggles-skip-settings-changed): palace's own
    # toggles write their setting without the panel, so hill-ops heard nothing of it.
    drive(command("calendar"), command("preview"), command("frontmatter"), "enter")
    sent = [p for m, p in strip.sent if m == "setting"]
    assert sent == [
        {"group": "calendar", "key": ["notes", "calendar"], "value": False},
        {"group": "preview", "key": ["notes", "preview"], "value": False},
        {"group": "preview", "key": ["notes", "frontmatter"], "value": True},
    ]  # and a folder opened or closed, a pref but no setting, says nothing


def test_commands_from_the_strip_run_in_palace(env, strip):
    result = drive(command("search ro"))
    assert result["titles"] == ["Projects", "Root"]
    drive(command("new Ideas"))
    assert (env.root / "vault" / "projects" / "Ideas.md").exists()  # the folder under the cursor
    assert env.launched[-1][1].endswith("Ideas.md")
    drive(command("settings calendar"))
    assert ("settings.open", {"group": "calendar"}) in strip.sent
    assert drive(command("no-such-command"))["running"]
    assert not drive(command("quit"))["running"]


def work_items(env, *items):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    for name, status in items:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}  # kept\nsince: 2026-10-01\ncreated: 2026-10-01\n---\n# {name}\n")
    return work


def errors(strip):
    return [p["what"] for m, p in strip.sent if m == "error"]


def test_commands_select_an_item_and_set_its_status(env, strip):
    work = work_items(env, ("001-ask", "waiting"), ("002-go", "ready"))
    today = date.today().isoformat()
    result = drive(command("select projects 2"))
    assert result["current"] == "002-go"
    assert drive(command("select projects/work/001-ask"))["current"] == "001-ask"
    # The item named, or the one selected; since: changes with the status.
    result = drive(command("select projects 002"), command("set-status doing projects 001"), command("set-status DONE"))
    assert result["current"] == "002-go"
    assert (work / "001-ask.md").read_text() == f"---\nstatus: doing\nsince: {today}\ncreated: 2026-10-01\n---\n# 001-ask\n"
    assert (work / "002-go.md").read_text().startswith(f"---\nstatus: done\nsince: {today}\n")
    (work / "002-go.md").write_text("---\nstatus: done\nsince: 2026-10-01\n---\n")
    drive(command("set-status done projects/work/002-go.md"))  # the same status: since: stays
    assert (work / "002-go.md").read_text() == "---\nstatus: done\nsince: 2026-10-01\n---\n"
    # Not a work item, no such item, no such status: nothing changes.
    root = (env.root / "vault" / "Root.md").read_text()
    drive(command("select Root"), command("set-status done"), command("select projects 9"), command("set-status later"))
    assert (env.root / "vault" / "Root.md").read_text() == root
    assert errors(strip) == [":set-status is for work items", ":select found no note"]


def test_a_status_set_adds_its_row_to_goes_where_the_folder_has_scan(env, strip, scripts, monkeypatch):
    # hill work/129: each :set-status that writes the item is Pierre's input, with its item.
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    work = work_items(env, ("001-ask", "waiting"), ("002-go", "ready"))
    drive(command("set-status doing projects 001"), command("select projects 002"), command("set-status dropped"))
    drive(command("select Root"), command("set-status done"))  # not a work item: no row
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(r["kind"], r["item"], r["status"]) for r in rows] == [
        ("status", "projects/work/001-ask.md", "doing"), ("status", "projects/work/002-go.md", "dropped")]
    assert all(set(r) == {"at", "kind", "item", "status"} for r in rows)


def test_a_status_set_writes_no_row_without_scan_or_when_the_write_fails(env, strip, monkeypatch):
    work = work_items(env, ("001-ask", "waiting"))
    drive(command("set-status doing projects 001"))  # no scan in the folder: not ~/projects
    assert not (env.root / "vault" / "goes").exists()
    for name in ("sync", "scan"):
        (env.root / "vault" / name).write_text("#!/bin/sh\n")
        (env.root / "vault" / name).chmod(0o755)
    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(hill.app.Vault, "update", refuse)
    drive(command("set-status done projects 001"))
    assert not (env.root / "vault" / "goes").exists()


def test_the_bands_command_file_sets_its_own_items_status(env, strip, scripts, monkeypatch):
    # hill work/159: a click on a status in Claude's band writes `set-status S` to
    # the session's command file; palace runs it on that session's item, as :set-status.
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    work = work_items(env, ("001-ask", "waiting"), ("002-go", "ready"))
    one, two = str(work / "001-ask.md"), str(work / "002-go.md")
    today = date.today().isoformat()

    def band(key, line):
        def act(app):
            claude.command_file(key).write_text(line)
            app.check_claude()
        return act

    drive(sessions({one: "idle", two: "idle"}), band(one, "set-status doing\n"), rest,
          band(two, f"set-status dropped {one}\n"), rest)  # an ITEM named is not the session's: ignored
    assert (work / "001-ask.md").read_text().startswith(f"---\nstatus: doing\nsince: {today}\n")
    assert (work / "002-go.md").read_text().startswith(f"---\nstatus: dropped\nsince: {today}\n")
    assert not claude.command_file(one).exists() and not claude.command_file(two).exists()  # read once
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(r["item"], r["status"]) for r in rows] == [
        ("projects/work/001-ask.md", "doing"), ("projects/work/002-go.md", "dropped")]
    # Each is a click in Claude's pane in hill-ops's log, for 157's check; no hint, no key does it from there.
    assert [p for m, p in strip.sent if m == "used" and p["action"] == "set_status"] == [
        {"action": "set_status", "by": "click", "part": "Claude"}] * 2


def test_the_bands_command_file_runs_nothing_else(env, strip):
    work = work_items(env, ("001-ask", "waiting"))
    one, desk = str(work / "001-ask.md"), str(env.root / "vault" / "projects")
    before = (work / "001-ask.md").read_text()

    def band(key, line):
        def act(app):
            claude.command_file(key).write_text(line)
            app.check_claude()
        return act

    drive(sessions({one: "idle", desk: "idle"}), band(one, "new Secret plans\n"), rest,
          band(one, "set-status later\n"), rest, band(desk, "set-status done\n"), rest, band(one, "\n"), rest)
    assert (work / "001-ask.md").read_text() == before
    assert not (env.root / "vault" / "projects" / "Secret plans.md").exists()
    assert not [p for m, p in strip.sent if m == "used" and p["action"] == "set_status"]
    assert errors(strip) == ["Claude's band asked for something palace doesn't take from it",
                             "Claude's band asked for a status palace doesn't have",
                             "Claude's band asked for a status on no work item"]


def test_the_bands_command_file_selects_its_own_item(env, strip):
    # hill work/166: a click on the ❓N in Claude's band writes `select`; palace selects
    # that session's item, the preview follows, and Claude's pane stays where it is.
    work = work_items(env, ("001-ask", "waiting"), ("002-go", "ready"))
    one, two, desk = str(work / "001-ask.md"), str(work / "002-go.md"), str(env.root / "vault" / "projects")

    def band(key, line):
        def act(app):
            claude.command_file(key).write_text(line)
            app.check_claude()
        return act

    result = drive(command("select projects 2"), rest, sessions({one: "idle", two: "idle"}), rest,
                   band(one, f"select {two}\n"), rest)  # words after it are ignored
    assert result["current"] == "001-ask" and result["preview_title"].startswith("001-ask")
    assert [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]][-1] == "Claude on projects 002-go"
    assert not claude.command_file(one).exists()  # read once
    # A click in Claude's pane in hill-ops's log, for 157's check.
    assert [p for m, p in strip.sent if m == "used" and p["action"] == "select"] == [
        {"action": "select", "by": "click", "part": "Claude"}]
    # A desk session has no item: it says so, and the cursor stays.
    strip.sent.clear()
    result = drive(sessions({desk: "idle"}), band(desk, "select\n"), rest)
    assert result["current"] == "001-ask"
    assert not [p for m, p in strip.sent if m == "used" and p["action"] == "select"]
    assert errors(strip) == ["Claude's band asked to select its item, but its session is on no work item"]


def test_a_command_finds_an_item_written_since_the_vault_was_read(env, strip):
    # hill-ops's strip files an item and sends :work for it at once, before palace's poll has read it.
    work = work_items(env, ("001-ask", "waiting"))
    written = lambda app: (work / "002-new.md").write_text("---\nstatus: open\n---\n# 002-new\n")
    assert drive(written, command("select projects 2"))["current"] == "002-new"
    assert errors(strip) == []


def test_work_starts_the_items_session_in_claudes_pane(env, strip, monkeypatch):
    work_items(env, ("001-ask", "waiting"), ("002-go", "ready"), ("003-busy", "doing"))
    work, projects = env.root / "vault" / "projects" / "work", str(env.root / "vault" / "projects")
    tmux = []
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    started = lambda app: claude._write_text(claude.state_file(str(work / "001-ask.md")), json.dumps(
        {"key": str(work / "001-ask.md"), "pane": "%9", "state": None}))  # its program says where it runs
    result = drive(started, command("work projects 1"), command("select Root"), command("work"))
    assert result["current"] == "Root"
    spec = [p["claude"] for m, p in strip.sent if m == "panes" and p["claude"]][0]
    assert spec["name"] == "Claude on projects 001-ask" and spec["cwd"] == projects
    assert spec["argv"][3:6] == ["_claude", str(work / "001-ask.md"), projects]
    assert tmux == [("send-keys", "-t", "%9", "-l", "go"), ("send-keys", "-t", "%9", "Enter"), ("select-pane", "-t", "%9")]
    assert errors(strip) == [":work is for work items"]
    # One Claude is busy on only shows.
    tmux.clear()
    drive(sessions({str(work / "003-busy.md"): "answering"}, pane="%7"), command("work projects 3"))
    assert [args for args in tmux if args[0] != "display"] == [("select-pane", "-t", "%7")]


def test_an_idle_session_on_a_doing_item_is_asked_to_write_it_back_once(env, strip, monkeypatch):
    work = work_items(env, ("001-doing", "doing"), ("002-waits", "waiting"), ("003-shown", "doing"))
    tmux, focused = [], {"%3"}
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or (
        "11" if args[0] == "display" and args[3] in focused else ""))
    now = time.time()
    idle = {"asked": now - 1800, "since": now - claude.WRITE_BACK_AFTER - 1}

    def idle_sessions(app):
        for name, pane in [("001-doing", "%1"), ("002-waits", "%2"), ("003-shown", "%3")]:
            key = str(work / f"{name}.md")
            claude._write_text(claude.state_file(key), json.dumps({"key": key, "state": "idle", "pane": pane} | idle))
        app.check_claude()

    sent = lambda: [args[2] for args in tmux if args[:4] == ("send-keys", "-t", args[2], "-l")]
    # Only the doing item's, not the waiting one's, nor the one whose pane has the focus;
    # once, however often palace looks.
    drive(idle_sessions, lambda app: app.check_claude(), lambda app: app.check_claude())
    assert sent() == ["%1"]
    assert ("send-keys", "-t", "%1", "-l", claude.WRITE_BACK) in tmux and ("send-keys", "-t", "%1", "Enter") in tmux
    # Not yet idle long enough: nothing.
    tmux.clear()
    idle["since"] = now - 60
    drive(idle_sessions)
    assert sent() == []
    # Committed since your question: written back already.
    vault = env.root / "vault"
    git(vault, "init", "-q")
    git(vault, "add", "projects/work/001-doing.md")
    git(vault, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "write back")
    idle["since"] = now - claude.WRITE_BACK_AFTER - 1
    drive(idle_sessions)
    assert sent() == []


def pause_env(env, monkeypatch, *items):
    """Work items for :pause, palace in a hill-ops instance of its own, and
    what it types into tmux and the scripts it runs, recorded."""
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instances" / "one"))
    work = work_items(env, *items)
    tmux, scripts = [], []
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "run_script",
                        lambda self, name, *args, then=None: scripts.append((name, *args)))
    now = time.time()

    def state(name, state, pane, **fields):
        key = str(work / f"{name}.md")
        claude._write_text(claude.state_file(key), json.dumps(
            {"key": key, "state": state, "pane": pane, "session": f"s-{name}", "cwd": str(work.parent),
             "asked": now - 600, "since": now - 300} | fields))

    typed = lambda: [(args[2], args[4]) for args in tmux if args[:2] == ("send-keys", "-t") and args[3] == "-l"]
    return SimpleNamespace(work=work, tmux=tmux, scripts=scripts, state=state, typed=typed)


def test_pause_writes_back_parks_syncs_and_the_next_start_shows_them(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-doing", "doing"), ("002-waits", "waiting"), ("003-busy", "running"))
    key = lambda name: str(p.work / f"{name}.md")
    seen = {}

    def start(app):
        p.state("001-doing", "idle", "%1")
        p.state("002-waits", "idle", "%2")
        p.state("003-busy", "answering", "%3")
        app.check_claude()
        app.run_command({"line": "pause"})
        seen["started"] = p.typed(), sorted(app.sessions), app.pause_text().plain, list(p.scripts)

    def turns_end(app):
        later = time.time() + 1
        p.state("001-doing", "idle", "%1", since=later, wrote_back=later - 0.5)
        p.state("003-busy", "idle", "%3", since=later)
        app.check_claude()
        seen["ended"] = sorted(app.sessions), list(p.scripts), app.pausing

    drive(start, turns_end)
    # The doing item, idle, is asked to write itself back; the waiting one
    # parks at once; the one answering is waited for, and the top line says so.
    typed, live, said, scripts = seen["started"]
    assert typed == [("%1", claude.PAUSE)] and ("send-keys", "-t", "%1", "Enter") in p.tmux
    assert live == [key("001-doing"), key("003-busy")] and scripts == []
    assert said == "pausing: waiting on 2 sessions · :pause stops pausing"
    # Its turn over, and the other idle: both park, and palace syncs, then quits.
    assert seen["ended"] == ([], [("sync", "--pull")], None)
    ended = [name for m, params in strip.sent if m == "panes.end" for name in params["names"]]
    assert sorted(ended) == [f"Claude on projects {name}" for name in ("001-doing", "002-waits", "003-busy")]
    record = claude.read_record()
    assert sorted(record) == [key("001-doing"), key("002-waits"), key("003-busy")]
    assert record[key("001-doing")]["written"] is False  # not committed after its write-back (not in git here)
    assert record[key("002-waits")]["written"] is True and record[key("002-waits")]["session"] == "s-002-waits"
    # The next start shows them first in the Overview, the first parked first.
    strip.sent.clear()
    visible = drive(lambda app: app.get_screen_notes().reload(quiet=True))["visible"]
    # The list marks them = in the *'s column, dim.
    assert {label.split()[-1] for _, label in visible if label.startswith(hill.app.PAUSED)} == {
        "001-doing", "002-waits", "003-busy"}
    groups = _groups([params for m, params in strip.sent if m == "overview"][-1]["lines"])
    ids = [line["id"] for line in groups["sessions"]]
    assert ids == ["projects/work/002-waits.md", "projects/work/003-busy.md"]  # the first parked first
    # The doing one is :go all's to resume (work/121): under your go's heading.
    assert [line["id"] for line in groups["your go"]] == [":go all", "projects/work/001-doing.md"]
    lines = groups["sessions"] + groups["your go"][1:]
    assert all(line["text"][0] == [hill.app.PAUSED, "bold dim"] for line in lines) and len(lines) == 3
    doing = _help_of(groups["your go"][1])
    assert doing.startswith("Its session is parked.\nSelecting it carries it on.\nParked by :pause ")
    assert "\nIts item wasn't committed after it, so look at it first." in doing  # a row of its own
    assert "wasn't committed after it" in doing
    # A session running there again takes its place.
    drive(lambda app: p.state("001-doing", "idle", "%1") or app.check_claude())
    assert claude.read_record()[key("001-doing")].get("paused") is None
    assert claude.read_record()[key("002-waits")]["paused"]


def test_pause_asks_after_its_setting_and_stops_the_sessions_you_say_to(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-busy", "doing"), ("002-asks", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir()
    prefs.write_text(json.dumps({"claude": {"pause_asks_after": 10}}))
    monkeypatch.setattr(hill.app, "PAUSE_STOP_WAIT", 0.0)
    seen = {}

    def start(app):
        p.state("001-busy", "answering", "%1")
        p.state("002-asks", "asks", "%2")
        app.run_command({"line": "pause"})
        seen["at once"] = list(strip.asked())
        app.pausing["window"] -= 10 * 60  # ten minutes on
        app.check_claude()
        app.check_claude()
        seen["asked"] = list(strip.asked())

    def answer(value):
        def act(app):
            app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})
            app.check_claude()
        return act

    def turn_ends(app):
        p.state("001-busy", "idle", "%1", since=time.time() + 1)
        app.check_claude()
        seen["ended"] = sorted(app.sessions), list(p.scripts)

    drive(start, answer(None), lambda app: seen.update(waited=(p.typed(), app.pausing["window"])),
          lambda app: app.pausing.update(window=app.pausing["window"] - 10 * 60) or app.check_claude(),
          answer("stop"), turn_ends)
    # Not at once; after ten minutes, once.
    assert seen["at once"] == []
    assert [q["question"] for q in seen["asked"]] == [
        "2 sessions still at work after 10 minutes: Ret stops them, noting it in their items; Esc waits 10 more"]
    # Esc waits as long again, touching nothing.
    assert seen["waited"][0] == [] and seen["waited"][1] > time.time() - 60
    # Ret: the one answering is stopped (Escape), then asked to write back;
    # the one asking you something is parked as it is.
    assert ("send-keys", "-t", "%1", "Escape") in p.tmux and ("%1", claude.PAUSE_CUT) in p.typed()
    assert not any(args[2] == "%2" for args in p.tmux if args[0] == "send-keys")
    record = claude.read_record()
    assert record[key("002-asks")]["asking"] is True and record[key("002-asks")]["written"] is False
    assert seen["ended"] == ([], [("sync", "--pull")])


def test_pause_again_stops_pausing(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-busy", "doing"))
    seen = []

    def act(app):
        p.state("001-busy", "answering", "%1")
        app.run_command({"line": "pause"})
        seen.append(app.pausing is not None)
        app.run_command({"line": "pause"})
        seen.append(app.pausing)
        p.state("001-busy", "idle", "%1", since=time.time() + 1)
        app.check_claude()

    drive(act)
    assert seen == [True, None] and p.scripts == [] and claude.read_record()[str(p.work / "001-busy.md")]["state"] == "idle"


def test_pause_this_parks_the_selected_session_alone_and_palace_stays_up(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-this", "doing"), ("002-other", "doing"), ("003-none", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    seen = {}

    def start(app):
        p.state("001-this", "idle", "%1")
        p.state("002-other", "idle", "%2")
        app.check_claude()
        app.run_command({"line": "pause this"})
        seen["started"] = p.typed(), app.pause_text().plain

    def turn_ends(app):
        later = time.time() + 1
        p.state("001-this", "idle", "%1", since=later, wrote_back=later - 0.5)
        app.check_claude()
        seen["ended"] = sorted(app.sessions), list(p.scripts), app.pausing, app.return_code

    def no_session(app):
        app.run_command({"line": "pause this"})
        seen["none"] = app.pausing

    notified = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **_: notified.append(message))
    drive(command("select projects 1"), start, turn_ends, command("select projects 3"), no_session)
    # Only the selected item's session is asked for the write-back.
    assert seen["started"] == ([("%1", claude.PAUSE)], "pausing projects 001 · :pause this stops pausing it")
    # Its turn over, it parks; the other runs on, and palace neither syncs nor quits.
    assert seen["ended"] == ([key("002-other")], [], None, None)
    assert [name for m, params in strip.sent if m == "panes.end" for name in params["names"]] == [
        "Claude on projects 001-this"]
    record = claude.read_record()
    assert record[key("001-this")]["paused"] and record[key("002-other")].get("paused") is None
    assert seen["none"] is None and notified[-1] == "projects 003 has no session to pause"
    assert "Paused projects 001: its session is parked" in notified


def test_pause_this_again_stops_and_a_bare_pause_widens_to_all(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-busy", "doing"), ("002-busy", "doing"))
    seen = []

    def act(app):
        p.state("001-busy", "answering", "%1")
        p.state("002-busy", "answering", "%2")
        app.check_claude()
        app.run_command({"line": "pause this"})
        seen.append(sorted(app.pausing["only"]))
        app.run_command({"line": "pause this"})
        seen.append(app.pausing)
        app.run_command({"line": "pause this"})
        app.run_command({"line": "pause"})
        seen.append(app.pausing["only"])
        seen.append(app.pause_text().plain)

    drive(command("select projects 1"), act)
    assert seen == [[str(p.work / "001-busy.md")], None, None, "pausing: waiting on 2 sessions · :pause stops pausing"]


def test_a_session_you_end_on_an_item_with_a_next_step_is_parked(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-exits", "doing"), ("002-done", "done"), ("003-clears", "doing"),
                  ("004-no-next", "doing"), ("005-waits", "waiting"))
    key = lambda name: str(p.work / f"{name}.md")
    for name in ("001-exits", "002-done", "003-clears", "005-waits"):
        path = p.work / f"{name}.md"
        path.write_text(path.read_text().replace("---\n# ", "next: carry on\n---\n# ", 1))
    project = str(p.work.parent)
    names = ("001-exits", "002-done", "003-clears", "004-no-next", "005-waits")
    seen = {}

    def run(app):
        for i, name in enumerate(names):
            p.state(name, "idle", f"%{i}")
        claude._write_text(claude.state_file(project), json.dumps(
            {"key": project, "state": "idle", "pane": "%9", "session": "s-p", "cwd": project}))
        app.check_claude()

    def end(app):
        for i, name in enumerate(names):
            p.state(name, None, f"%{i}", ended="clear" if name == "003-clears" else "prompt_input_exit")
        claude._write_text(claude.state_file(project), json.dumps(
            {"key": project, "state": None, "pane": "%9", "session": "s-p", "cwd": project, "ended": "other"}))
        app.check_claude()
        app.check_claude()  # looked at again: still once
        seen["paused"] = sorted(app.paused)

    visible = drive(run, end, lambda app: app.get_screen_notes().reload(quiet=True))["visible"]
    # Only the items with a next step, not done: not /clear, nor a project's.
    assert seen["paused"] == [key("001-exits"), key("005-waits")]
    assert {label.split()[-1] for _, label in visible if label.startswith(hill.app.PAUSED)} == {
        "001-exits", "005-waits"}
    record = claude.read_record()
    assert record[key("001-exits")]["exited"] is True and record[key("001-exits")]["session"] == "s-001-exits"
    assert record[key("001-exits")]["written"] is False  # asked after its last commit (none here)
    lines = _items([params for m, params in strip.sent if m == "overview"][-1]["lines"])
    help = next(_help_of(line) for line in lines if line["id"] == "projects/work/001-exits.md")
    assert help.startswith("Its session is parked.\nSelecting it carries it on.\nYou ended it ")
    assert "wasn't committed after it" in help and help.endswith("Next: carry on")
    # Run again, it takes its place; ended again, it's parked again.
    def again(app):
        p.state("001-exits", "idle", "%0")
        app.check_claude()
        seen["again"] = claude.read_record()[key("001-exits")].get("paused")
        p.state("001-exits", None, "%0", ended="prompt_input_exit")
        app.check_claude()

    drive(again)
    assert seen["again"] is None and claude.read_record()[key("001-exits")]["exited"] is True


def test_closing_a_session_selects_the_overviews_longest_wait(env, strip, monkeypatch):
    # work/110: the item at the Overview's top, the session that has waited
    # on you longest, is selected once the session you were on ends.
    p = pause_env(env, monkeypatch, ("001-closes", "doing"), ("002-waits-long", "doing"),
                  ("003-waits-less", "doing"), ("004-works", "doing"), ("005-go", "ready"))
    key = lambda name: str(p.work / f"{name}.md")
    now, seen = time.time(), {}

    def run(app):
        p.state("001-closes", "idle", "%1", since=now - 2000)  # waited longest, but it's the one closed
        p.state("002-waits-long", "idle", "%2", since=now - 900)
        p.state("003-waits-less", "asks", "%3", since=now - 100)
        p.state("004-works", "answering", "%4", since=now - 5000)  # at work: waits on nobody
        app.check_claude()
        app.get_screen_notes().select_path(key("001-closes"))

    def close(name, ended):
        def act(app):
            p.state(name, None, "%1", ended=ended)
            app.check_claude()
            seen[name, ended] = app.get_screen_notes().current.title
            if ended == "clear":  # its SessionStart follows at once
                p.state(name, "idle", "%1", since=now - 2000)
                app.check_claude()
        return act

    def elsewhere(app):
        app.get_screen_notes().select_path(key("005-go"))

    drive(run, close("001-closes", "clear"), close("001-closes", "prompt_input_exit"),
          elsewhere, close("003-waits-less", "other"))
    assert seen["001-closes", "clear"] == "001-closes"  # /clear goes on: no close
    assert seen["001-closes", "prompt_input_exit"] == "002-waits-long"
    assert seen["003-waits-less", "other"] == "005-go"  # not the one you were on: left where you are


@pytest.mark.parametrize("items, due, parked, picked", [
    ((("002-open", "open"), ("003-go", "ready"), ("004-go-too", "ready")), {}, (), "003-go"),
    ((("002-go", "ready"), ("003-due", "waiting"), ("004-open", "open")), {"003-due": True}, (), "003-due"),
    ((("002-open", "open"), ("003-doing", "doing"), ("004-runs", "running")), {}, (), "003-doing"),
    ((("002-parked", "doing"), ("003-go", "ready")), {}, ("002-parked",), "003-go"),
    ((("002-parked", "doing"), ("003-open", "open")), {}, ("002-parked",), "002-parked"),
    ((("002-runs", "running"), ("003-later", "waiting")), {"003-later": False}, (), "001-closes"),
])
def test_closing_a_session_with_none_waiting_selects_the_next_that_wants_you(
        env, strip, monkeypatch, work_scan, scripts, items, due, parked, picked):
    # work/110 (Pierre, 2026-11-07): after the idle sessions, the Overview's
    # lines in its order, "due items etc", ready, then a parked session,
    # doing and open; not what waits on something else (a job, a day, an
    # event); with none, the selection stays.
    p = pause_env(env, monkeypatch, ("001-closes", "doing"), *items)
    work_scan.parent.mkdir()
    later = {"state": "not yet", "mode": "all",  # one not due waits on a day
             "atoms": [{"echo": "gate 2099-01-01", "state": "ripening", "kind": "date", "at": "2099-01-01"}]}
    work_scan.write_text(json.dumps({"items": [{"path": f"projects/work/{name}.md", "due": is_due}
                                               | ({} if is_due else {"after": later}) for name, is_due in due.items()]}))
    claude.write_record({str(p.work / f"{name}.md"): {"session": "s", "cwd": str(p.work.parent), "paused": 1.0,
                                                      "written": True} for name in parked})
    seen = {}

    def run(app):
        p.state("001-closes", "idle", "%1")
        app.check_claude()
        app.get_screen_notes().select_path(str(p.work / "001-closes.md"))
        p.state("001-closes", None, "%1", ended="prompt_input_exit")
        app.check_claude()
        seen["current"] = app.get_screen_notes().current.title

    drive(run)
    assert seen["current"] == picked


def test_palace_wrapping_the_selected_items_session_selects_the_overviews_top(env, strip):
    # work/110: palace's wrap of an item done and pushed is a close too.
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    done, ready = work / "001-done.md", work / "002-go.md"
    done.write_text("---\nstatus: done\n---\n# 001-done\n")  # not in git: done and pushed, as far as palace can tell
    ready.write_text("---\nstatus: ready\n---\n# 002-go\n")
    seen = {}

    def run(app):
        app.get_screen_notes().select_path(str(done))
        sessions({str(done): "idle"})(app)
        seen["ended"] = [name for m, p in strip.sent if m == "panes.end" for name in p["names"]]
        seen["current"] = app.get_screen_notes().current.title

    drive(run)
    assert seen == {"ended": ["Claude on projects 001-done"], "current": "002-go"}


def test_a_quit_clears_the_running_sessions_from_the_record_and_a_restart_keeps_them(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-runs", "doing"), ("002-parked", "waiting"))
    runs, parked = str(p.work / "001-runs.md"), str(p.work / "002-parked.md")
    claude.write_record({parked: {"session": "s", "cwd": str(p.work.parent), "paused": 1.0, "written": True}})
    def quit(code):
        def act(app):
            p.state("001-runs", "idle", "%1")
            app.check_claude()
            app.exit(return_code=code)
        return act

    for code in (hill.app.RESTART, 0):
        drive(quit(code))
        assert sorted(claude.read_record()) == ([runs, parked] if code == hill.app.RESTART else [parked]), code


def parked_in_git(env, monkeypatch, *items):
    """Work items in a repository that tracks a remote, committed and
    pushed, for pause_env."""
    vault = repo_with_remote(env)
    p = pause_env(env, monkeypatch, *items)
    git(vault, "add", "-A")
    git(vault, "commit", "-q", "-m", "items")
    git(vault, "push", "-q")
    monkeypatch.setattr(hill.sync, "_FRESH_NS", 0)
    p.vault = vault
    return p


def test_a_parked_session_goes_once_its_item_is_done_and_pushed(env, strip, monkeypatch):
    # pc-toy 001 (work item 106): ended while doing, then made done and
    # pushed; palace offers no session there, so its = stayed for good.
    p = parked_in_git(env, monkeypatch, ("001-finished", "done"), ("002-to-push", "done"), ("003-to-commit", "done"),
                      ("004-none-next", "doing"), ("005-dropped", "dropped"), ("006-cut-runs", "done"),
                      ("007-cut-gone", "done"))
    key = lambda name: str(p.work / f"{name}.md")
    none_next = p.work / "004-none-next.md"
    none_next.write_text(none_next.read_text().replace("---\n# ", 'next: "None. A follow-up is a new item."\n---\n# ', 1))
    git(p.vault, "commit", "-q", "-am", "004's next")
    git(p.vault, "push", "-q")
    (p.work / "002-to-push.md").write_text((p.work / "002-to-push.md").read_text() + "more\n")
    git(p.vault, "commit", "-q", "-am", "002, not pushed")
    (p.work / "003-to-commit.md").write_text((p.work / "003-to-commit.md").read_text() + "more\n")
    parked = {"cwd": str(p.work.parent), "paused": time.time() - 3600, "written": True, "exited": True}
    cut = {"cwd": str(p.work.parent), "cut": time.time() - 3600, "state": "idle", "since": time.time() - 4000}
    claude.write_record({key(name): {"session": f"s-{name}"} | (cut if "cut" in name else parked) for name in (
        "001-finished", "002-to-push", "003-to-commit", "004-none-next", "005-dropped", "006-cut-runs", "007-cut-gone")})
    monkeypatch.setattr(hill.app, "programs_on", lambda keys: {k: [(4242, "claude")] for k in keys if "cut-runs" in k})
    seen = {}

    def look(app):
        app.check_claude()
        notes = app.get_screen_notes()
        notes.reload(quiet=True)
        seen["states"] = {path.name: state for path, state in notes.done_states.items()}
        seen["paused"] = sorted(Path(k).stem for k in app.paused)
        seen["record"] = sorted(Path(k).stem for k in claude.read_record())

    visible = drive(look)["visible"]
    assert seen["states"] == {"001-finished.md": "done", "002-to-push.md": "to push", "003-to-commit.md": "to commit",
                              "005-dropped.md": "done", "006-cut-runs.md": "done", "007-cut-gone.md": "done"}
    # Done or dropped and pushed: gone. Still to push or commit, doing with
    # a next: of None, or cut off with its old program still running: kept.
    kept = ["002-to-push", "003-to-commit", "004-none-next", "006-cut-runs"]
    assert seen["paused"] == kept and seen["record"] == kept
    marked = {label.split()[-1] for _, label in visible if label.startswith((hill.app.PAUSED, hill.app.CUT))}
    assert marked == set(kept)
    lines = [params for m, params in strip.sent if m == "overview"][-1]["lines"]
    ids = {line["id"].rsplit("/", 1)[-1].removesuffix(".md") for line in lines if "id" in line}
    assert not {"001-finished", "005-dropped", "007-cut-gone"} & ids and set(kept) <= ids


def test_a_parked_sessions_item_committed_since_says_so(env, strip, monkeypatch):
    # pc-toy 001's help said its item wasn't committed after the session
    # ended, which it had been, 14 minutes later (work item 106).
    p = parked_in_git(env, monkeypatch, ("001-written-since", "doing"), ("002-not-since", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    claude.write_record({
        key("001-written-since"): {"session": "s1", "cwd": str(p.work.parent), "paused": time.time() - 3600,
                                   "written": False, "exited": True},
        key("002-not-since"): {"session": "s2", "cwd": str(p.work.parent), "paused": time.time() + 60,
                               "written": False, "exited": True}})
    seen = {}

    async def poll(app):
        notes = app.get_screen_notes()
        notes.poll_git()
        await _workers_done(app)
        app.check_claude()
        lines = notes.overview()["lines"]
        seen["help"] = {line["id"].rsplit("/", 1)[-1]: _help_of(line) for line in lines if "id" in line}
        seen["record"] = {Path(k).stem: entry.get("written") for k, entry in claude.read_record().items()}

    drive(poll)
    assert "wasn't committed after it" not in seen["help"]["001-written-since.md"]
    assert "wasn't committed after it" in seen["help"]["002-not-since.md"]
    assert seen["record"] == {"001-written-since": True, "002-not-since": False}


def test_restart_all_parks_the_idle_sessions_and_the_busy_ones_come_back_cut_off(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-idle", "doing"), ("002-busy", "doing"), ("003-parked", "waiting"))
    key = lambda name: str(p.work / f"{name}.md")
    claude.write_record({key("003-parked"): {"session": "s", "cwd": str(p.work.parent), "paused": 1.0, "written": True}})

    def restart_all(app):
        p.state("001-idle", "idle", "%1")
        p.state("002-busy", "idle", "%2")
        app.check_claude()
        p.state("002-busy", "answering", "%2")  # a turn begun since palace last looked
        app.exit(return_code=hill.app.RESTART_ALL)

    drive(restart_all)
    record = claude.read_record()
    assert sorted(record) == [key("001-idle"), key("002-busy"), key("003-parked")]
    # The idle one is parked at once, without a write-back; the one answering
    # stays as it ran, so that the next start finds it cut off mid-turn.
    idle, busy = record[key("001-idle")], record[key("002-busy")]
    assert idle["paused"] and idle["restarted"] is True and idle["session"] == "s-001-idle"
    assert idle["written"] is False  # asked after its last commit (none here)
    assert busy.get("paused") is None and busy["state"] == "answering"
    # hill-ops comes back with none of them running.
    for name in ("001-idle", "002-busy"):
        claude.state_file(key(name)).unlink()
    strip.sent.clear()
    drive(lambda app: app.check_claude())
    lines = _items([params for m, params in strip.sent if m == "overview"][-1]["lines"])
    marks = {line["id"]: (line["text"][0], _help_of(line)) for line in lines}
    mark, help = marks["projects/work/001-idle.md"]
    assert mark == [hill.app.PAUSED, "bold dim"]
    assert help.startswith("Its session is parked.\nSelecting it carries it on.\nParked by :restart all ")
    assert "wasn't committed after it" in help
    mark, help = marks["projects/work/002-busy.md"]
    assert mark == [hill.app.CUT, "bold dim"] and "checks what its turn left" in help
    assert marks["projects/work/003-parked.md"][0] == [hill.app.PAUSED, "bold dim"]


async def rest(app, pilot):
    """Stay on the note selected long enough for Claude's pane to follow."""
    await pilot.pause(hill.app.CLAUDE_AFTER + 0.2)


def test_the_next_start_after_a_crash_shows_the_sessions_it_cut_off(env, strip, monkeypatch):
    p = pause_env(env, monkeypatch, ("001-busy", "doing"), ("002-idle", "doing"), ("003-parked", "waiting"),
                  ("004-runs", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    now = time.time()
    running = lambda name, state: {"session": f"s-{name}", "cwd": str(p.work.parent), "state": state, "since": now - 60}
    # The record as a hill-ops that crashed left it: three sessions running,
    # one :pause parked. 004 runs still (palace alone restarted): not cut off.
    claude.write_record({key("001-busy"): running("001-busy", "answering"), key("002-idle"): running("002-idle", "idle"),
                         key("003-parked"): {"session": "s", "cwd": str(p.work.parent), "paused": 1.0, "written": True},
                         key("004-runs"): running("004-runs", "idle")})
    p.state("004-runs", "idle", "%4")
    monkeypatch.setattr(hill.app.PalaceApp, "claude_runs", lambda self, entry: entry.get("pane") == "%4")
    seen = {}

    def start(app):
        app.check_claude()
        seen["cut"] = {k: bool(entry.get("cut")) for k, entry in app.paused.items()}

    drive(start, command("select projects 1"), rest, command("select projects 2"), rest)
    assert seen["cut"] == {key("001-busy"): True, key("002-idle"): True, key("003-parked"): False}
    record = claude.read_record()
    assert record[key("001-busy")]["cut"] and record[key("001-busy")]["state"] == "answering"
    assert record[key("004-runs")].get("cut") is None
    # The Overview shows them first, cut off before parked, each with its !.
    lines = _items([params for m, params in strip.sent if m == "overview"][-1]["lines"])
    ids = [line["id"] for line in lines]
    assert ids[:4] == ["projects/work/004-runs.md", "projects/work/001-busy.md", "projects/work/002-idle.md",
                       "projects/work/003-parked.md"]
    assert lines[1]["text"][0] == [hill.app.CUT, "bold dim"] and lines[3]["text"][0] == [hill.app.PAUSED, "bold dim"]
    busy, idle = _help_of(lines[1]), _help_of(lines[2])
    assert busy.startswith("A crash or hill-ops's end cut its session off.\nSelecting it carries it on.\nCut off answering")
    assert "checks what its turn left" in busy and "checks what" not in idle
    # Once a session runs there again, it takes its place, and its pane's
    # command line stays as it was: hill-ops would start a changed one again,
    # killing the session. A quit keeps the others to carry on, and the
    # start after that finds no new ones.
    strip.sent.clear()

    def runs_again(app):
        p.state("001-busy", "idle", "%1")
        app.check_claude()

    drive(command("select projects 1"), rest, runs_again, command("select projects 2"), rest,
          command("select projects 1"), rest, lambda app: app.exit(return_code=0))
    argvs = {tuple(params["claude"]["argv"]) for m, params in strip.sent
             if m == "panes" and params["claude"] and params["claude"]["name"] == "Claude on projects 001-busy"}
    assert len(argvs) == 1
    assert sorted(k for k, entry in claude.read_record().items() if entry.get("cut")) == [key("002-idle")]
    drive(lambda app: app.check_claude())
    assert sorted(k for k, entry in claude.read_record().items() if entry.get("cut")) == [key("002-idle")]


def test_claudes_pane_follows_the_note_selected(env, strip):
    work = work_items(env, ("001-ask", "waiting"), ("002-go", "ready"))
    one, two = str(work / "001-ask.md"), str(work / "002-go.md")
    drive(command("select projects 1"), rest, command("select projects 2"), rest, command("select projects 1"), rest)
    shown = [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]]
    assert shown[-3:] == ["Claude on projects 001-ask", "Claude on projects 002-go", "Claude on projects 001-ask"]
    # Claude never started on them, so there was nothing to keep out of sight.
    ended = [p["names"] for m, p in strip.sent if m == "panes.end"]
    assert ["Claude on projects 001-ask"] in ended and ["Claude on projects 002-go"] in ended
    # Once Claude has started on one, it keeps running out of sight.
    strip.sent.clear()
    started = sessions({one: "idle"})
    drive(command("select projects 1"), rest, started, command("select projects 2"), rest)
    assert ["Claude on projects 001-ask"] not in [p["names"] for m, p in strip.sent if m == "panes.end"]
    # Nor is one ended in the second or two after Ret, before Claude's hooks
    # say how it stands: its pane says it launched Claude.
    strip.sent.clear()
    claude.forget(one)
    launched = lambda app: claude._write_text(claude.state_file(one), json.dumps(
        {"key": one, "state": None, "pane": "%9", "launched": time.time()}))
    drive(command("select projects 1"), rest, launched, command("select projects 2"), rest)
    assert ["Claude on projects 001-ask"] not in [p["names"] for m, p in strip.sent if m == "panes.end"]
    # Holding ↓ doesn't start a program for every note on the way.
    strip.sent.clear()
    drive(command("select projects 1"), command("select projects 2"), command("select Root"), rest)
    assert [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]] == ["Claude on vault"]
    assert claude.shown() == (str(env.root / "vault"), str(env.root / "vault"))
    assert two not in claude.read_states()


def test_claudes_pane_stays_when_the_list_loses_the_note_selected(env, strip, monkeypatch):
    """The selected item hides (dropped, List → Hide done items: now) in a
    reload palace didn't ask for: the cursor goes to the first note, and
    Claude's pane stays where you may be typing; your next selection moves
    it again (work/125, seen 2026-11-20 10:10:10)."""
    monkeypatch.setattr(hill.app, "POLL_SECONDS", 0.05)
    work = work_items(env, ("001-first", "waiting"), ("002-typing", "waiting"))
    prefs = env.root / "palace" / "settings.json"
    prefs.parent.mkdir(exist_ok=True)
    prefs.write_text(json.dumps({"notes": {"hide_done": "now"}}))
    drop = lambda app: (work / "002-typing.md").write_text(f"---\nstatus: dropped\nsince: {date.today()}\n---\n")
    drive(command("select projects 2"), rest, drop, _outside, rest)
    shown = [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]]
    assert shown[-1] == "Claude on projects 002-typing", shown
    assert claude.shown()[0] == str(work / "002-typing.md")
    strip.sent.clear()
    drive(command("select projects 1"), rest)
    assert [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]][-1:] == ["Claude on projects 001-first"]


def test_claudes_pane_offers_no_session_on_an_item_done_and_pushed(env, strip):
    # Not in git: done, or dropped, and pushed.
    work_items(env, ("001-ask", "waiting"), ("002-shipped", "done"), ("003-dropped", "dropped"))
    drive(command("select projects 1"), rest, command("select projects 2"), rest, command("select projects 3"), rest)
    specs = {p["claude"]["name"]: p["claude"]["argv"] for m, p in strip.sent if m == "panes" and p["claude"]}
    assert "--done" not in specs["Claude on projects 001-ask"]
    assert specs["Claude on projects 002-shipped"][7] == "--done"  # palace would wrap it at once
    assert specs["Claude on projects 003-dropped"][7] == "--done"


def test_claudes_pane_offers_no_session_on_a_mirrors_notes(env, strip, work_scan):
    work_items(env, ("001-ask", "waiting"))
    project = env.root / "vault" / "projects"
    work_scan.parent.mkdir(exist_ok=True)
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": "2026-10-05T16:43Z", "mirrors": {str(project): "build-box"}}))
    drive(command("select projects 1"), rest, command("select Root"), rest)
    specs = {p["claude"]["name"]: p["claude"]["argv"] for m, p in strip.sent if m == "panes" and p["claude"]}
    assert specs["Claude on projects 001-ask"][7:9] == ["--mirror", "build-box"]  # a session would write session:
    assert "--mirror" not in specs["Claude on vault"]


def test_once_claude_ends_its_session_is_offered_again(env, strip):
    work = work_items(env, ("001-ask", "waiting"))
    one = str(work / "001-ask.md")
    ended = lambda app: (claude.forget(one), app.check_claude())  # as its SessionEnd hook does
    drive(command("select projects 1"), rest, sessions({one: "idle"}), ended)
    panes = [(m, p) for m, p in strip.sent if m.startswith("panes")]
    assert [m for m, _ in panes][-2:] == ["panes.end", "panes"]
    assert panes[-1][1]["claude"]["name"] == "Claude on projects 001-ask"
    # One closed before Claude started (Ctrl-d) leaves the place empty.
    strip.sent.clear()
    drive(command("select projects 1"), rest, sessions({one: None}), ended)
    assert [m for m, p in strip.sent if m == "panes.end"] == [] and claude.shown() is None


def test_claudes_pane_shows_the_same_session_after_a_restart(env, strip, monkeypatch):
    work = work_items(env, ("001-ask", "waiting"))
    one, projects = str(work / "001-ask.md"), str(env.root / "vault" / "projects")
    claude._write_text(claude.state_file(one), json.dumps({"key": one, "pane": "%9", "pid": 7, "state": "idle"}))
    claude.keep_shown(one, projects)
    monkeypatch.setattr(PalaceApp, "claude_runs", lambda self, entry: True)  # hill-ops kept it running
    drive()
    first = next(p for m, p in strip.sent if m == "panes")
    assert first["claude"]["name"] == "Claude on projects 001-ask"
    # Its program gone, such as with hill-ops, it's forgotten.
    strip.sent.clear()
    monkeypatch.setattr(PalaceApp, "claude_runs", lambda self, entry: False)
    drive()
    assert next(p for m, p in strip.sent if m == "panes")["claude"] is None
    assert not claude.state_file(one).exists()


def test_without_sync_and_scan_scripts_palace_offers_nothing_of_theirs(env, strip, work_scan):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "001-ask.md").write_text("---\nstatus: waiting\n---\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"scanned": "2026-10-05T16:43:00Z", "items": [
        {"path": "projects/work/001-ask.md", "due": True}]}))
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": "2026-10-05T16:43Z", "stuck": [{"repo": "projects", "note": "fetch failed"}]}))
    result = drive()
    assert {name for name, *_ in strip.commands} == {name for name, *_ in COMMANDS} - {"sync", "scan"}
    assert not {"due⏳", "🤍", "⚠"} & {key for _, keys in strip.help for key, _ in keys}
    assert "s" not in [key for key, *_ in strip.tree]
    assert (1, "☐ projects/  □ 1 waiting") in result["visible"]
    assert (3, " □ 001-ask") in result["visible"]
    overview = [p for m, p in strip.sent if m == "overview"][-1]
    assert overview["where"] == "Work items that want something, then those in progress"
    assert ["".join(span[0] for span in line["text"]) for line in _items(overview["lines"])] == [" □ projects 001 001-ask"]


def test_sync_and_scan_run_the_folders_scripts(env, strip, work_scan):
    vault = env.root / "vault"
    drive(command("sync"))
    assert errors(strip) == ["no sync script in the folder"]
    script = vault / "scan"
    script.write_text("#!/bin/sh\necho \"work items: 0 due\" \"$@\" > ran\n")
    script.chmod(0o755)
    drive(command("scan"))
    assert (vault / "ran").read_text() == "work items: 0 due\n"
    (vault / "sync").write_text("#!/bin/sh\necho pulled \"$@\"; exit 1\n")
    (vault / "sync").chmod(0o755)
    drive(command("sync"))
    assert errors(strip)[1:] == ["sync failed"]


def test_claude_selects_a_note_through_palace_select(env, strip):
    vault = env.root / "vault"
    projects = str(vault / "projects")

    def select(path):
        def act(app):
            claude._write_text(claude.state_file(projects), json.dumps({"key": projects, "cwd": projects, "pane": "%9"}))
            claude.select_file(projects).write_text(f"{path}\n")  # as Claude writes $PALACE_SELECT
            app.check_claude()
        return act

    result = drive("m", select(vault / "Root.md"))
    assert result["current"] == "Root" and not result["in_map"]
    assert result["preview_title"].startswith("Root")
    assert drive(select("../Projects.md"))["current"] == "Projects"  # relative: from Claude's project
    # One the list hides, or one palace doesn't have, says so, and the cursor stays.
    result = drive("slash", "type:ga", "enter", select(vault / "Root.md"), select(vault / "nowhere.md"),
                   select("/etc/passwd"))
    assert result["current"] == "garden"
    assert [p["what"] for m, p in strip.sent if m == "error"] == [
        "Claude asked to select a note the list hides",
        "Claude asked to select a note palace doesn't have",
        "Claude asked to select a note palace doesn't have",
    ]


def test_a_note_claude_selects_leaves_claudes_pane_on_the_session_that_asked(env, strip):
    work = work_items(env, ("001-ask", "doing"), ("002-go", "ready"))
    one, two = str(work / "001-ask.md"), str(work / "002-go.md")

    def moves_on(app):  # 001's Claude writes 002 back and selects it
        claude.select_file(one).write_text(f"{two}\n")
        app.check_claude()

    result = drive(command("select projects 1"), rest, sessions({one: "idle"}), moves_on, rest,
                   sessions({one: "answering"}), rest)  # a reload on it doesn't follow either
    assert result["current"] == "002-go" and result["preview_title"].startswith("002-go")
    assert [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]][-1] == "Claude on projects 001-ask"
    assert claude.shown()[0] == one
    # Selected by hand, after another, it follows again.
    strip.sent.clear()
    drive(command("select projects 1"), rest, command("select projects 2"), rest)
    assert [p["claude"]["name"] for m, p in strip.sent if m == "panes" and p["claude"]][-1] == "Claude on projects 002-go"


def test_errors_go_to_hills_log_in_palaces_words(env, strip):
    projects = env.root / "vault" / "projects"
    projects.chmod(0o555)  # new notes can't be written there
    try:
        drive(command("new Secret plans"))
    finally:
        projects.chmod(0o755)
    assert [params for method, params in strip.sent if method == "error"] == [
        {"what": "can't create a note: Permission denied"},  # not the title
    ]


def test_prompts_are_asked_on_the_strip(env, strip):
    drive("n", lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": "Ideas"}))
    assert strip.asked()[-1] == {"id": 1, "question": "New note title (in projects/)", "value": ""}
    assert (env.root / "vault" / "projects" / "Ideas.md").exists()
    drive("down", "down", "down", "r", lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": None}))
    assert strip.asked()[-1]["question"] == "Rename “Root” to" and strip.asked()[-1]["value"] == "Root"
    assert (env.root / "vault" / "Root.md").exists()  # cancelled: not renamed


def test_inside_hill_micro_runs_over_the_side_panes_and_palace_stays(env, strip, monkeypatch):
    monkeypatch.setattr(PalaceApp, "run_program", RUN_PROGRAM)
    monkeypatch.setattr(hill.app.shutil, "which", lambda name: f"/bin/{name}")
    (env.root / "vault" / "projects" / "garden.md").write_text("# garden\n\nEdited.\n")

    def exited(app):  # what hill-ops says once micro has exited
        assert app.over is not None
        strip.handlers["over.done"]({"status": 0})

    result = drive("e", "e", exited)  # the second e while micro runs: one at a time
    overs = [params for method, params in strip.sent if method == "over"]
    assert overs == [{"name": "micro", "argv": ["/bin/micro", str(env.root / "vault" / "projects" / "garden.md")],
                      "cwd": str(env.root / "vault" / "projects")}]
    assert result["current"] == "garden" and "Edited." in result["preview"]  # read again, on the same note


def hover(where, x, y):
    """A move of the mouse to column x, row y of the widget at `where`."""
    async def move(app, pilot):
        await pilot.hover(where, offset=(x, y))
    return move


def parts(seen):
    """Records which part has the focus, which parts are lit (the lighter
    background) and which key lines are highlighted."""
    def look(app):
        notes = app.get_screen_notes()
        lit = [pane.id for pane in notes.query(".pane") if pane.background_colors[1].hex == "#272727"]
        keys = [line.id for line in notes.query(Keyline) if line.has_class("-active")]
        seen.append((notes.focused_pane.id if notes.focused_pane else None, lit, keys))
    return look


def test_the_focus_follows_the_mouse_from_part_to_part_lazily(env):
    seen = []
    drive(
        parts(seen),
        hover("#calendar", 5, 3), parts(seen),  # into the calendar
        "shift+tab", hover("#calendar", 6, 3), parts(seen),  # a key back to the list; a nudge leaves it there
        hover("#calendar", 9, 5), parts(seen),  # a move takes it to the calendar again
        hover("#notes", 5, 2), parts(seen),
    )
    list_, calendar = ("list-pane", ["list-pane"], ["list-keys"]), ("calendar-pane", ["calendar-pane"], ["calendar-keys"])
    assert seen == [list_, calendar, list_, calendar, list_]


def test_inside_hill_the_mouse_takes_the_focus_from_the_panes_beside_palace(env, strip, monkeypatch):
    hill_says = [False, True]
    monkeypatch.setattr(hill_client, "_take", lambda pane, when, at=None: (hill_says.pop(0), False))
    monkeypatch.setattr(hill_client.Hover, "RETRY", 0)
    seen = []
    drive(
        lambda app: app.post_message(events.AppBlur()), parts(seen),  # the focus went to Claude's pane, say
        hover("#calendar", 3, 2), hover("#calendar", 8, 5), parts(seen),  # hill-ops says no: its strip has the focus
        hover("#calendar", 12, 6), parts(seen),
    )
    assert seen == [(None, [], []), (None, [], []), ("calendar-pane", ["calendar-pane"], ["calendar-keys"])]
    assert hill_says == []


def test_a_move_palace_handles_late_asks_with_its_own_time(env, strip, monkeypatch):
    # work/125: palace busy after a selection handled a move 0.2 s late and
    # asked as if it were new, taking the focus back from the preview.
    asked, seen = [], {}
    monkeypatch.setattr(hill_client, "_take", lambda pane, when, at=None: asked.append(when) or (False, True))

    async def late_move(app, pilot):
        # A move read from the terminal 5 s ago, handled only now: Textual
        # hands the screen a copy, stamped as it's handled.
        region = app.get_screen_notes().query_one("#calendar").region
        x, y = region.x + 9, region.y + 5
        late = events.MouseMove(None, x, y, 0, 0, 0, False, False, False, screen_x=x, screen_y=y)
        late.time -= 5.0
        seen["made"] = late.time
        app.post_message(late)
        await pilot.pause()

    drive(lambda app: app.post_message(events.AppBlur()), hover("#calendar", 3, 2), late_move)
    assert len(asked) == 1 and abs(asked[0] - seen["made"]) < 0.01  # the move's own time, not now


def test_the_timer_shows_when_a_sessions_cache_goes_cold(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    ages = {"001-warm": 10, "002-soon": 50, "003-cold": 120, "004-fresh": 5}
    for name in ages:
        (work / f"{name}.md").write_text(f"---\nstatus: open\n---\n# {name}\n")
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        seen["timers"] = {name: notes.timer(str(work / f"{name}.md"), "t") for name in ages}
        seen["waiting"] = notes.mark_styles()["waiting"]
        overview = [p for m, p in strip.sent if m == "overview"][-1]
        seen["overview"] = [[span for span in line["text"]] for line in _items(overview["lines"])]

    drive(*(sessions({str(work / f"{name}.md"): "idle"}, since=time.time() - minutes * 60)
            for name, minutes in ages.items()), look)
    timers, waiting = seen["timers"], seen["waiting"]
    # Warm, as before; orange in the last quarter hour; dim after ❄ once cold.
    assert timers["001-warm"] == ("t", "dim") and timers["004-fresh"] == ("t", "dim")
    assert timers["002-soon"] == ("t", waiting)
    assert timers["003-cold"] == ("❄ t", "dim")
    # The Overview shows the timers, and the sessions that have waited longest first, cold or not.
    lines = ["".join(span[0] for span in line) for line in seen["overview"]]
    assert lines == ["*○ projects 003 003-cold ❄ 2h", "*○ projects 002 002-soon 50m",
                     "*○ projects 001 001-warm 10m", "*○ projects 004 004-fresh 5m"]
    assert seen["overview"][1][-1][1] == waiting


def test_the_session_marks_are_bold_ascii_letters_in_the_list_and_the_overview(env, strip, monkeypatch):
    # work/116 (Pierre, 2026-11-10): a one-cell symbol (✦, ⏸, ↯) came from
    # a fallback font squeezed into its cell, small beside the emoji; ASCII
    # grows with the font as the letters do: * a session, = parked, ! cut off.
    p = pause_env(env, monkeypatch, ("001-cut", "doing"), ("002-parked", "waiting"), ("003-runs", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    claude.write_record({key("001-cut"): {"session": "s", "cwd": str(p.work.parent), "state": "answering",
                                          "since": time.time() - 60},
                         key("002-parked"): {"session": "s", "cwd": str(p.work.parent), "paused": 1.0, "written": True},
                         key("003-runs"): {"session": "s", "cwd": str(p.work.parent), "state": "idle",
                                           "since": time.time() - 60}})
    p.state("003-runs", "idle", "%3")
    monkeypatch.setattr(hill.app.PalaceApp, "claude_runs", lambda self, entry: entry.get("pane") == "%3")
    seen = {}

    def look(app):
        app.check_claude()
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        for node in _walk(tree.root):
            if (name := Path(getattr(node.data, "relpath", "")).stem) in ("001-cut", "002-parked", "003-runs"):
                text = tree.render_label(node, Style(), Style())
                seen[name] = (text.plain[0], text.get_style_at_offset(app.console, 0).bold)

    drive(look)
    assert seen == {"001-cut": ("!", True), "002-parked": ("=", True), "003-runs": ("*", True)}
    lines = {line["id"]: line["text"][0] for line in _items([params for m, params in strip.sent if m == "overview"][-1]["lines"])}
    assert lines["projects/work/001-cut.md"] == ["!", "bold dim"]
    assert lines["projects/work/002-parked.md"] == ["=", "bold dim"]
    assert lines["projects/work/003-runs.md"] == ["*", "bold dim"]


def test_a_cut_off_session_whose_old_program_still_runs_says_so(env, strip, monkeypatch, tmp_path):
    # A kill -9 of hill-ops left its tmux server running, and in it the
    # program on 001's session (here waiting at its offer, with a state
    # folder of its own, so palace doesn't list it): palace takes it for
    # cut off, and its help says the old program runs (work item 105).
    p = pause_env(env, monkeypatch, ("001-busy", "doing"), ("002-idle", "doing"))
    key = lambda name: str(p.work / f"{name}.md")
    running = lambda name, state: {"session": f"s-{name}", "cwd": str(p.work.parent), "state": state, "since": 1.0}
    claude.write_record({key("001-busy"): running("001-busy", "answering"), key("002-idle"): running("002-idle", "idle")})
    old = subprocess.Popen([sys.executable, "-m", "hill", "_claude", key("001-busy"), str(p.work.parent),
                            str(tmp_path / "old-state"), "true"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                           start_new_session=True)
    try:
        drive(lambda app: app.check_claude(), command("select projects 1"), rest)
    finally:
        old.kill()
        old.wait()
    lines = {line["id"]: line for line in _items([params for m, params in strip.sent if m == "overview"][-1]["lines"])}
    busy, idle = _help_of(lines["projects/work/001-busy.md"]), _help_of(lines["projects/work/002-idle.md"])
    assert f"\nIts old program still runs (pid {old.pid}), out of hill-ops's reach: selecting it offers to stop" in busy
    assert "still runs" not in idle


# Whose turn an item is, from the scan's `turn` (work/114).

def scanned_items(env, work_scan, *rows):
    """Work items in projects/work, each (name, status, frontmatter lines,
    what the scan says of it), and the scan's file."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    for name, status, front, _ in rows:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n{front}next: the next step\n---\n")
    work_scan.parent.mkdir(exist_ok=True)
    work_scan.write_text(json.dumps({"items": [{"path": f"projects/work/{name}.md"} | said for name, _, _, said in rows]}))
    return work


def turn(who, why, **more):
    return {"due": more.pop("due", True), "turn": {"who": who, "why": why}} | more


TURN_ROWS = [
    ("001-yours", "waiting", "", turn("pierre", "loop.jsonl 1/1")),
    ("002-runner", "running", "", turn("runner", "running, due, at its next pass")),
    ("003-checks", "running", "check: work/003/check\n", turn("checks", "check work/003/check: not run yet")),
    ("004-loop", "ready", "loop: 004\n", turn("loop", "the loop takes it, next firing of qc", due=False)),
    ("005-go", "ready", "", turn("pierre", "ready: waits for your go", due=False)),
    ("006-disarmed", "ready", "loop: 006\n", turn("pierre", "qc disarmed (inactive)", due=False, driver={"state": "finished"})),
    ("007-held", "ready", "go: 2026-01-01\n", turn("pierre", "held: 3 runs, no commit", due=False)),
    ("008-nobody", "doing", "", turn("nobody", "doing, nothing due", due=False)),
    ("009-old-scan", "waiting", "", {"due": True}),
    ("010-died", "running", "", turn("runner", "running, due, at its next pass", job={"state": "dead", "detail": "pid 7 gone"})),
    ("011-later", "ready", "go: 2030-11-20\n", turn("nobody", "go 2030-11-20")),
    ("012-held-fable", "running", "model: fable\n", turn("pierre", "model fable: no Fable runs, the runner holds it")),
]


def test_the_mark_says_whose_turn_it_is(env, strip, work_scan, scripts):
    scanned_items(env, work_scan, *TURN_ROWS)
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        tree = notes.query_one(NotesTree)
        seen["spans"] = {n.data.relpath.split("/")[-1][:-3]: notes.line_marks(n)[0]
                         for n in _walk(tree.root) if isinstance(n.data, Note) and "/work/" in n.data.relpath}

    visible = drive(look)["visible"]
    for line in [" □ 001-yours  due⏳", " ◐ 002-runner  run⏳", " ◐ 003-checks  check⏳", " ▶ 004-loop  loop⏳",
                 " ▶ 006-disarmed  due⏳", " ▶ 007-held  due⏳", "   008-nobody", " □ 009-old-scan  due⏳",
                 " ◐ 010-died  🤍", " ▶ 011-later  11-20⌛", " ◐ 012-held-fable  due⏳"]:
        assert (3, line) in visible
    # Ready for your go says *go* (work/115), with no hourglass: nothing is over.
    assert (3, " ▶ 005-go  go") in visible
    spans = seen["spans"]
    assert "bold" in str(spans["001-yours"].spans[0].style)
    assert "bold" in str(spans["005-go"].spans[0].style)
    for name in ("002-runner", "003-checks", "004-loop"):
        assert str(spans[name].spans[0].style) == "dim", name
    # Pierre's count; a machine's isn't pressing, so a folder doesn't say it.
    assert (2, "work/  ▶ 5 ready  □ 2 waiting  ◐ 4 running  ⏳ 5 due  🤍 1 dead") in visible
    assert drive(command("status due"))["titles"] == [
        "001-yours", "006-disarmed", "007-held", "009-old-scan", "012-held-fable"]
    assert drive(command("status go"))["titles"] == ["005-go"]


def test_go_stays_beside_an_idle_session_and_goes_while_claude_works(env, strip, work_scan, scripts, monkeypatch):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] in ("001", "005")])
    key = str(work / "005-go.md")

    def lines(visible):
        return [line.rstrip() for _, line in visible if "005-go" in line]

    # Idle, the session is waiting on you too; *due⏳* keeps * alone (work/114).
    idle = sessions({key: "idle", str(work / "001-yours.md"): "idle"})
    visible = drive(idle)["visible"]
    assert lines(visible)[0].endswith("  go") and "*" in lines(visible)[0]
    assert not [line for _, line in visible if "due" in line and "001-yours" in line]
    said = overview_said(strip)
    assert said["005-go"][0].endswith("005-go go")
    for state in ("answering", "asks"):
        assert not lines(drive(sessions({key: state}))["visible"])[0].endswith("  go"), state

    tmux, told = [], []
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    async def click(app, pilot):
        await click_mark(app, pilot, "005-go")

    drive(idle, click)
    assert ("select-pane", "-t", "%9") in tmux and not [args for args in tmux if args[0] == "send-keys"]
    assert told == ["Your turn. ready: waits for your go"]


def test_the_overview_says_go_and_a_pick_of_it_shows_its_session_and_keeps_the_focus(env, strip, work_scan, scripts,
                                                                                       monkeypatch):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] in ("004", "005")])
    tmux, told, seen = [], [], {}
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    def pick(app):
        strip.handlers["overview.pick"]({"id": "projects/work/005-go.md"})
        seen["claude"] = app.claude

    drive(pane_on(work, "005-go"), pick)
    said = overview_said(strip)
    assert said["005-go"][0].endswith("005-go go")
    assert said["005-go"][1].startswith("Waits for your go.\nNext: the next step")
    assert said["004-loop"][0].endswith("004-loop loop⏳")  # a loop's `ready` is the machine's
    assert seen["claude"][0] == str(work / "005-go.md")  # its session is shown at once
    # The focus stays where it was, so a second Ret lands nowhere that starts Claude (work/163).
    assert not [args for args in tmux if args[0] in ("send-keys", "select-pane")]
    assert told == ["Your turn. ready: waits for your go"]


def test_a_click_on_go_opens_the_session_and_sends_no_go(env, strip, work_scan, scripts, monkeypatch):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] == "005"])
    tmux, told, seen = [], [], {}
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    async def click(app, pilot):
        await click_mark(app, pilot, "005-go")
        seen["current"] = app.get_screen_notes().current.title
        seen["claude"] = app.claude

    drive(pane_on(work, "005-go"), click)
    assert seen["current"] == "005-go" and seen["claude"][0] == str(work / "005-go.md")
    assert ("select-pane", "-t", "%9") in tmux
    assert not [args for args in tmux if args[0] == "send-keys"]  # the go is Pierre's to type
    assert told == ["Your turn. ready: waits for your go"]
    assert ("open_session", "click", "List") in used(strip)


def test_a_live_session_takes_the_place_of_the_turns_mark(env, strip, work_scan, scripts):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] in ("001", "002", "010")])
    live = sessions({str(work / f"{name}.md"): "idle" for name in ("001-yours", "002-runner", "010-died")})
    visible = drive(live)["visible"]
    assert not [line for _, line in visible if "due" in line or "run⏳" in line]
    assert any("010-died" in line and "🤍" in line for _, line in visible)  # always Pierre's


def overview_said(strip):
    overview = [p for m, p in strip.sent if m == "overview"][-1]
    return {line["id"].split("/")[-1][:-3]: ("".join(span[0] for span in line["text"]), _help_of(line))
            for line in overview["lines"] if not line.get("separator") and line.get("id")}


def test_the_overview_says_why_it_is_your_turn_and_whose_it_is_otherwise(env, strip, work_scan, scripts):
    rows = [r for r in TURN_ROWS if r[0][:3] in ("001", "002", "003", "004", "006", "011")]
    rows.append(("013-mac", "running", "", {"due": True, "turn": {
        "who": "runner", "why": "running, due, at its next pass", "from": "server", "scanned": "2026-11-09T15:15:43Z"}}))
    scanned_items(env, work_scan, *rows)
    drive()
    said = overview_said(strip)
    assert said["001-yours"][0].endswith("001-yours due⏳")
    assert said["001-yours"][1].startswith("Your turn.\nloop.jsonl 1/1.\nNext: the next step")
    assert said["006-disarmed"][1].startswith("Your turn.\nqc disarmed (inactive).\nNext:")
    assert said["002-runner"][0].endswith("002-runner run⏳")
    assert said["002-runner"][1].startswith("A machine takes it next.\nrunning, due, at its next pass.\nNext:")
    assert said["003-checks"][0].endswith("003-checks check⏳")
    assert said["004-loop"][0].endswith("004-loop loop⏳")
    assert said["004-loop"][1].startswith("A machine takes it next.\nthe loop takes it, next firing of qc.\nNext:")
    assert "server" in said["013-mac"][1]
    # A go set for a later day waits on that day, below the rule.
    assert said["011-later"][0].endswith("011-later ⌛11-20")
    assert said["011-later"][1].startswith("Waits until 2030-11-20")


def test_closing_a_session_passes_over_a_machines_turn(env, strip, monkeypatch, work_scan, scripts):
    p = pause_env(env, monkeypatch, ("001-closes", "doing"), ("002-loop", "ready"), ("003-runner", "running"), ("004-mine", "waiting"))
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [
        {"path": "projects/work/002-loop.md"} | turn("loop", "the loop takes it", due=False),
        {"path": "projects/work/003-runner.md"} | turn("runner", "running, due"),
        {"path": "projects/work/004-mine.md"} | turn("pierre", "open since then")]}))
    seen = {}

    def run(app):
        p.state("001-closes", "idle", "%1")
        app.check_claude()
        app.get_screen_notes().select_path(str(p.work / "001-closes.md"))
        p.state("001-closes", None, "%1", ended="prompt_input_exit")
        app.check_claude()
        seen["current"] = app.get_screen_notes().current.title

    drive(run)
    assert seen["current"] == "004-mine"


def pane_on(work, name, pane="%9"):
    """The program in Claude's pane says where it runs, before Claude starts."""
    key = str(work / f"{name}.md")
    return lambda app: claude._write_text(claude.state_file(key), json.dumps({"key": key, "pane": pane, "state": None}))


async def click_mark(app, pilot, name, word="open_session"):
    """A click on the line's part whose style carries `word` in its meta."""
    tree = app.get_screen_notes().query_one(NotesTree)
    node = next(n for n in _walk(tree.root) if isinstance(n.data, Note) and n.data.relpath.endswith(f"{name}.md"))
    x, found = 0, None
    for segment in tree.render_line(node.line - round(tree.scroll_offset.y)):
        if segment.style is not None and word in segment.style.meta:
            found = x
            break
        x += segment.cell_length
    assert found is not None, "no such part on the line"
    await pilot.click("#notes", offset=(found, node.line - round(tree.scroll_offset.y)))
    await pilot.pause()


def test_a_click_on_due_opens_the_session_says_why_and_sends_no_go(env, strip, work_scan, scripts, monkeypatch):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] in ("001", "002")])
    tmux, told, seen = [], [], {}
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    async def click(app, pilot):
        await click_mark(app, pilot, "001-yours")
        seen["current"] = app.get_screen_notes().current.title
        seen["claude"] = app.claude

    drive(pane_on(work, "001-yours"), click)
    assert seen["current"] == "001-yours" and seen["claude"][0] == str(work / "001-yours.md")
    assert ("select-pane", "-t", "%9") in tmux
    assert not [args for args in tmux if args[0] == "send-keys"]  # the go is Pierre's to type (Before)
    assert told == ["Your turn. loop.jsonl 1/1"]
    assert ("open_session", "click", "List") in used(strip)
    # A machine's mark isn't a way in: no click on it opens anything.
    tmux.clear()

    def no_part(app, pilot):
        async def go():
            with pytest.raises(AssertionError, match="no such part"):
                await click_mark(app, pilot, "002-runner")
        return go()

    drive(no_part)
    assert not [args for args in tmux if args[0] in ("send-keys", "select-pane")]


def test_a_pick_of_a_due_line_in_the_overview_shows_its_session_and_keeps_the_focus(env, strip, work_scan, scripts,
                                                                                     monkeypatch):
    work = scanned_items(env, work_scan, *[r for r in TURN_ROWS if r[0][:3] in ("001", "002")])
    tmux, told, seen = [], [], {}
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    def pick(app):
        strip.handlers["overview.pick"]({"id": "projects/work/001-yours.md"})
        seen["claude"] = app.claude

    drive(pane_on(work, "001-yours"), pick)
    assert seen["claude"][0] == str(work / "001-yours.md")
    assert not [args for args in tmux if args[0] in ("send-keys", "select-pane")]  # work/163
    assert told == ["Your turn. loop.jsonl 1/1"]
    tmux.clear()
    drive(pane_on(work, "002-runner"), lambda app: strip.handlers["overview.pick"]({"id": "projects/work/002-runner.md"}))
    assert not [args for args in tmux if args[0] in ("send-keys", "select-pane")]  # only selects, as before


def _go_vault(env, work_scan, monkeypatch, host, runner="server"):
    """Items waiting on your go (work/118), homed on the Mac or server, and
    a claim that records what it would write rather than touch git. The
    scan names `runner` as the runner's machine (work/087), none for None."""
    monkeypatch.setattr(hill.app, "this_host", lambda: host)
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    items = {"001-mac-go": ("ready", "mac"), "002-server-go": ("ready", "server"),
             "003-mac-due": ("running", "mac"), "004-unparsed": ("ready", None)}
    for name, (status, _) in items.items():
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nnext: the step\n---\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"scanned": "2026-11-11T10:00:00Z", "host": host,
                                     **({"runner_host": runner} if runner else {}), "items": [
        {"path": f"projects/work/{name}.md", "due": True,
         "turn": {"who": "pierre", "why": "ready: waits for your go" if status == "ready" else "due",
                  **({"where": where} if where else {})}}
        for name, (status, where) in items.items()]}))
    claims = []

    def fake_claim(path, fields, still_waits, message, homed_here=True):
        claims.append((Path(path).name, fields, homed_here, still_waits({"status": "ready"})))
        return hill.go.Claimed("pushed")

    monkeypatch.setattr(hill.app, "claim", fake_claim)
    return work, claims


def _items(lines):
    """An Overview's lines less the separators that name its groups (work/131)."""
    return [line for line in lines if not line.get("separator")]


def _plain(line):
    return line if line.get("separator") else "".join(span[0] for span in line["text"])


def _help_of(line):
    """A line's help as plain text, its parts a line break apart: palace sends it as spans (work/185)."""
    help = line["help"]
    return help if isinstance(help, str) else "".join(span[0] for span in help)


async def _settle(app, pilot):
    await app.workers.wait_for_complete()
    await pilot.pause()


def test_the_overview_groups_your_goes_this_machines_first(env, strip, work_scan, scripts, monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "mac")
    drive()
    overview = [p for m, p in strip.sent if m == "overview"][-1]
    lines = overview["lines"]
    assert [_plain(line) for line in lines] == [
        {"separator": True, "label": "your go"},  # its group named above it (work/131)
        "go: 3 here (2 ready, 1 due) · 1 on server · :go all",  # the group's heading (work/119)
        " ◐ projects 003 003-mac-due due⏳",  # due before go, as OVERVIEW orders them
        " ▶ projects 001 001-mac-go go",
        " ▶ projects 004 004-unparsed go",  # no where: shown as this machine's, not hidden
        " ▶ projects 002 002-server-go go on server",
    ]
    assert all(style == "dim" for _, style in lines[5]["text"])
    assert _help_of(lines[5]).startswith("Homed on server.\n")
    assert any(style != "dim" for _, style in lines[3]["text"])  # this machine's: as ever


def _go_line(seen):
    """Read the list's go line (work/119) into `seen`: its text, and
    whether it takes a row."""
    def look(app):
        line = app.get_screen_notes().query_one("#go-line")
        seen["go-line"] = (str(line.render()), line.display)
    return look


def test_a_line_under_the_top_line_sums_up_your_goes_as_the_overviews_heading(env, strip, work_scan, scripts,
                                                                              monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "mac")
    seen = {}
    drive(_go_line(seen))
    said = "go: 3 here (2 ready, 1 due) · 1 on server · :go all"
    assert seen["go-line"] == (said, True)
    heading = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[0]
    assert heading["id"] == ":go all" and _plain(heading) == said
    assert ":go all" in _help_of(heading)
    # In parts, a row each (work/185): what the lines are, then what a pick does.
    assert _help_of(heading).split("\n") == [
        "The items waiting on your go, here and on the other machine, and the sessions parked here on items doing.",
        "Picking this line runs :go all, which asks first."]
    assert heading["help"][-1] == ["Picking this line runs :go all, which asks first.", "bold"]  # what a pick does


def test_the_go_line_counts_an_item_whose_idle_session_waits_on_your_go(env, strip, work_scan, scripts, monkeypatch):
    work, _ = _go_vault(env, work_scan, monkeypatch, "mac")
    seen = {}
    drive(sessions({str(work / "001-mac-go.md"): "idle"}), _go_line(seen))
    assert seen["go-line"][0] == "go: 3 here (2 ready, 1 due) · 1 on server · :go all"  # its line is a session's now
    drive(sessions({str(work / "001-mac-go.md"): "answering"}), _go_line(seen))
    assert seen["go-line"][0] == "go: 2 here (1 ready, 1 due) · 1 on server · :go all"  # Claude's on it: not yours


def test_the_go_line_names_go_all_only_when_it_would_give_one(env, strip, work_scan, scripts, monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "pc")  # only the unparsed one, with no where, shows as here
    seen = {}
    drive(_go_line(seen))
    assert seen["go-line"] == ("go: 1 here (1 ready) · 2 on mac · 1 on server", True)


def test_with_nothing_waiting_on_your_go_the_line_takes_no_row(env, strip, work_scan, scripts):
    seen = {}
    drive(_go_line(seen))
    assert seen["go-line"][1] is False
    assert all(line.get("id") != ":go all" for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"])


def test_the_headings_pick_asks_go_all_and_selects_nothing(env, strip, work_scan, scripts, monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "mac")
    told = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    start = drive()["current"]
    result = drive(lambda app: strip.handlers["overview.pick"]({"id": ":go all"}))
    assert strip.asked()[-1]["question"] == "Give the go to 2 items on mac? Ret yes, Esc no"
    assert result["current"] == start  # where the run started: the heading is no note
    assert told == [] and not [p for m, p in strip.sent if m == "error"]  # nor said to be one


def test_a_click_on_the_go_line_asks_go_all(env, strip, work_scan, scripts, monkeypatch):
    """Not the Overview: a panel you reach by the mouse gives its focus to
    the line to ask Claude, where Ret asks nothing (hill-ops's
    focus_returned), so the click asks the question, which takes the focus."""
    _go_vault(env, work_scan, monkeypatch, "mac")

    async def click(app, pilot):
        strip.sent.clear()
        await pilot.click("#go-line", offset=(3, 0))

    drive(click)
    assert strip.asked()[-1]["question"] == "Give the go to 2 items on mac? Ret yes, Esc no"
    assert not [m for m, _ in strip.sent if m in ("overview.select", "settings.open")]
    assert ("used", {"action": "go_all", "by": "click", "part": "List"}) in strip.sent


def test_the_headings_help_names_go_all_only_when_it_would_give_one(env, strip, work_scan, scripts, monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "pc")
    drive()
    heading = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[0]
    assert heading["id"] == ":go all" and ":go all" not in _help_of(heading)


def _pane(monkeypatch):
    """Claude's pane beside palace, recording the sessions a go starts
    rather than start them. The sessions a test fakes (app.sessions) stay
    through check_claude's tick, which reads none from the hooks' files here:
    a tick between two steps undid them on a slow run (work/177)."""
    starts = []
    monkeypatch.setattr(PalaceApp, "show_claude", lambda self, key, cwd: None)
    monkeypatch.setattr(PalaceApp, "work_in", lambda self, key, tries, go=True: starts.append(Path(key).name))
    check, read = PalaceApp.check_claude, hill.app.read_states

    def keep_faked(self):
        faked = dict(self.sessions)
        with monkeypatch.context() as m:  # what the hooks would have written for them
            m.setattr(hill.app, "read_states", lambda: {**read(), **{key: {"state": state, "cwd": key}
                                                                     for key, state in faked.items()}})
            check(self)

    monkeypatch.setattr(PalaceApp, "check_claude", keep_faked)
    with_pane = lambda app: setattr(app, "sides", app.sides or object())
    return starts, with_pane


def _answering(*names):
    """The go's sessions on these items answer now; go_next looks again."""
    def act(app):
        app.sessions = {key: "answering" for key in app.go_started if Path(key).name in names}
        app.go_next()
    return act


def test_go_all_asks_then_claims_and_starts_this_machines_items_one_at_a_time(env, strip, work_scan, scripts,
                                                                              monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    answer = lambda value: lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})
    drive(with_pane, command("go all"), answer(None), _settle)
    assert strip.asked()[-1]["question"] == "Give the go to 2 items on mac? Ret yes, Esc no"
    assert claims == [] and starts == []  # Esc: nothing
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, (list(claims), list(starts)))
    drive(with_pane, command("go all"), answer("yes"), _settle, snap("first"),
          _answering("001-mac-go.md"), _settle, snap("second"))
    today = date.today()
    # In the list's order, each claimed when its session's turn comes, the next once the last answers.
    assert seen["first"] == ([("001-mac-go.md", {"status": "doing", "since": today}, True, True)],
                             ["001-mac-go.md"])
    assert seen["second"][0][1] == ("003-mac-due.md", {"status": "doing", "since": today}, True, False)
    assert seen["second"][1] == ["001-mac-go.md", "003-mac-due.md"]
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(r["item"], r["kind"]) for r in rows] == [("projects/work/001-mac-go.md", "all"),
                                                      ("projects/work/003-mac-due.md", "all")]


def test_a_go_on_server_writes_go_for_the_runner_and_any_item_can_have_one(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "server")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("go projects 001"), _settle, command("go projects 003"), _settle,
          command("go projects 002"), _settle)
    today = date.today()
    assert claims == [("001-mac-go.md", {"go": today}, False, True),  # homed on the Mac: refused if unpushable
                      ("003-mac-due.md", {"status": "doing", "since": today}, False, False),  # due: its session here
                      ("002-server-go.md", {"go": today}, True, True)]
    assert starts == ["003-mac-due.md"]
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "server.jsonl").read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["single"] * 3


@pytest.mark.parametrize("runner", ["mac", None])
def test_a_go_off_the_runners_machine_starts_a_session(env, strip, work_scan, scripts, monkeypatch, runner):
    """The runner's machine is the scan's `runner_host` (work/087): a ready
    item's go writes `go:` only there; elsewhere, and where the scan names
    none, it turns `doing` and its session starts here."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "server", runner=runner)
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("go projects 002"), _settle)
    assert claims == [("002-server-go.md", {"status": "doing", "since": date.today()}, True, True)]
    assert starts == ["002-server-go.md"]


def test_go_refuses_an_item_that_doesnt_wait_on_you(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    (work / "005-doing.md").write_text("---\nstatus: doing\n---\n")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("go projects 005"), _settle)
    assert claims == [] and starts == []


def _go_with(overview):
    """What hill-ops sends for `:go`, or Space g g, while the Overview's
    cursor was last moved to `overview` (hill-ops's `command {line,
    overview}`, work/164)."""
    return lambda app: app.client.handlers["command"]({"line": "go", "overview": overview})


def test_go_asks_while_the_overviews_cursor_is_on_another_item(env, strip, work_scan, scripts, monkeypatch):
    """`:go` with no ITEM, while the Overview's cursor is on another work
    item than the list's, asks, naming both (work/164): a go claims and
    pushes, so it goes to the item you meant or to none. Esc gives nothing,
    yes gives the list's item its go."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    answer = lambda value: lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})
    drive(with_pane, command("select projects 001"), _go_with("projects/work/003-mac-due.md"), answer(None), _settle)
    assert strip.asked()[-1]["question"] == \
        "Give the go to 001-mac-go, the list's? The Overview is on 003-mac-due. Ret yes, Esc no"
    assert claims == [] and starts == []
    drive(with_pane, command("select projects 001"), _go_with("projects/work/003-mac-due.md"), answer("yes"), _settle)
    assert [c[0] for c in claims] == ["001-mac-go.md"] and starts == ["001-mac-go.md"]


@pytest.mark.parametrize("line, overview", [
    ("go", "projects/work/001-mac-go.md"),  # the same item
    ("go", ""),  # the cursor never moved
    ("go", "projects/README.md"),  # not a work item
    ("go", ":go all"),  # the heading of your goes
    ("go projects 001", "projects/work/003-mac-due.md"),  # :go ITEM names what it acts on
])
def test_go_asks_nothing_unless_the_overview_is_on_another_item(env, strip, work_scan, scripts, monkeypatch,
                                                                line, overview):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    (work.parent / "README.md").write_text("# projects\n")
    starts, with_pane = _pane(monkeypatch)
    sent = lambda app: app.client.handlers["command"]({"line": line, "overview": overview})
    drive(with_pane, command("select projects 001"), sent, _settle)
    assert strip.asked() == []
    assert [c[0] for c in claims] == ["001-mac-go.md"] and starts == ["001-mac-go.md"]


def test_a_go_whose_session_cant_start_claims_nothing(env, strip, work_scan, scripts, monkeypatch):
    """Without Claude's pane, on a mirror's item, or on one the list hides
    when its turn comes, the go is said and nothing is written."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    drive(lambda app: setattr(app, "sides", None), command("go projects 001"), _settle)  # no pane
    assert claims == []
    monkeypatch.setattr(hill.app, "read_mirrors", lambda: {work.parent: "server"})
    drive(with_pane, command("go projects 001"), _settle)
    assert claims == []
    monkeypatch.setattr(hill.app, "read_mirrors", lambda: {})
    drive(with_pane, command("status running"), command("go projects 003"), _settle)  # shown: claimed
    drive(with_pane, command("status running"), command("go all"),
          lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": "yes"}), _settle)
    # 003 again (no longer doing here: the fake claim writes nothing), then 001, hidden by the filter: unclaimed.
    assert [name for name, *_ in claims] == ["003-mac-due.md", "003-mac-due.md"]


def test_the_goes_sessions_start_one_at_a_time_and_at_most_goes_at_once(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    for name in ("005-e", "006-f"):
        (work / f"{name}.md").write_text("---\nstatus: ready\n---\n")
    state = json.loads(work_scan.read_text())
    state["items"] += [{"path": f"projects/work/{name}.md", "turn": {"who": "pierre", "why": "go", "where": "mac"}}
                       for name in ("005-e", "006-f")]
    work_scan.write_text(json.dumps(state))
    starts, with_pane = _pane(monkeypatch)
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, list(starts))

    def answer_first_two(app):
        app.sessions = {key: "answering" for key in app.go_started}
        app.go_next()

    def first_idles(app):
        first = next(key for key in app.go_started if Path(key).name == starts[0])
        app.sessions = {key: "idle" if key == first else "answering" for key in app.go_started}
        app.go_next()

    drive(with_pane, command("go projects 005"), command("go projects 006"), command("go projects 001"), _settle,
          snap("first"), answer_first_two, _settle, snap("second"),
          answer_first_two, _settle, snap("capped"),
          lambda app: app.check_claude(),  # its 1 s tick, which a slow run let in here (work/177)
          first_idles, _settle, snap("third"))
    assert seen["first"] == ["005-e.md"]  # the next waits for it to answer
    assert seen["second"] == ["005-e.md", "006-f.md"]
    assert seen["capped"] == seen["second"]  # two answer: Palace → Goes at once (2)
    assert seen["third"] == ["005-e.md", "006-f.md", "001-mac-go.md"]


def _parked_vault(env, work_scan, monkeypatch, host):
    """_go_vault, with sessions palace parked on this machine (work/121):
    three `:go all` resumes (010 written back, 011 not, 015 whose item moved
    on at origin), and those it leaves alone: 012 parked asking you, 013
    waiting on a Decide, a session on the project, and 014, cut off, which
    `:resume all` brings back. The freshness check is faked: 015's moved."""
    work, claims = _go_vault(env, work_scan, monkeypatch, host)
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instances" / "one"))  # whose record keeps them
    items = {"010-parked": "doing", "011-unwritten": "doing", "012-asking": "doing", "013-decide": "waiting",
             "014-cut": "doing", "015-moved": "doing"}
    for name, status in items.items():
        decide = "\n## Before\n- [ ] Decide: which way?\n" if name == "013-decide" else ""
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\nnext: the step\n---\n# {name}\n{decide}")
    parked = lambda **more: {"cwd": str(work.parent), "paused": time.time() - 600, "written": True, **more}
    claude.write_record({
        str(work / "010-parked.md"): {"session": "s10"} | parked(),
        str(work / "011-unwritten.md"): {"session": "s11"} | parked(written=False),
        str(work / "012-asking.md"): {"session": "s12"} | parked(asking=True, written=False),
        str(work / "013-decide.md"): {"session": "s13"} | parked(),
        str(work.parent): {"session": "s-project"} | parked(written=None),
        str(work / "014-cut.md"): {"session": "s14", "cwd": str(work.parent), "cut": time.time() - 600,
                                   "state": "answering", "since": time.time() - 900},
        str(work / "015-moved.md"): {"session": "s15"} | parked(),
    })
    checked = []

    def fake_moved_on(path):
        checked.append(Path(path).name)
        return Path(path).name == "015-moved.md"

    monkeypatch.setattr(hill.app, "moved_on", fake_moved_on)
    return work, claims, checked


def _groups(lines):
    """An Overview's lines by the group each is under (work/131)."""
    groups, label = {}, None
    for line in lines:
        if line.get("separator"):
            label = line["label"]
        else:
            groups.setdefault(label, []).append(line)
    return groups


def _answer(strip, value):
    """The answer to the strip's last question."""
    return lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})


def _idle_all(app):
    """The go's sessions have all answered and finished their turn; go_next looks again."""
    for state in ("answering", "idle"):
        app.sessions = {key: state for key in app.go_started}
        app.go_next()


def test_the_parked_sessions_go_all_resumes_join_your_go(env, strip, work_scan, scripts, monkeypatch):
    _parked_vault(env, work_scan, monkeypatch, "pc")
    seen = {}
    drive(_go_line(seen))
    said = "go: 1 here (1 ready) · 2 on mac · 1 on server · 3 parked · :go all"
    assert seen["go-line"] == (said, True)
    groups = _groups([p for m, p in strip.sent if m == "overview"][-1]["lines"])
    assert _plain(groups["your go"][0]) == said
    go_ids = [line.get("id", "").rsplit("/", 1)[-1] for line in groups["your go"]]
    assert go_ids[-3:] == ["010-parked.md", "011-unwritten.md", "015-moved.md"]  # after the goes
    assert all(_plain(line).startswith(hill.app.PAUSED) for line in groups["your go"][-3:])  # their dim =
    assert "wasn't committed after it" in _help_of(groups["your go"][-2])  # 011, flagged as before
    session_ids = {line.get("id", "").rsplit("/", 1)[-1] for line in groups["sessions"]}
    assert {"012-asking.md", "013-decide.md", "014-cut.md"} <= session_ids  # still in the parked tier
    assert not {"010-parked.md", "011-unwritten.md", "015-moved.md"} & session_ids


def test_the_go_line_shows_with_only_parked_sessions_to_resume(env, strip, work_scan, scripts, monkeypatch):
    work, _, _ = _parked_vault(env, work_scan, monkeypatch, "pc")
    work_scan.write_text(json.dumps({"scanned": "2026-11-11T10:00:00Z", "host": "pc", "items": []}))
    seen = {}
    drive(_go_line(seen))
    assert seen["go-line"] == ("go: 3 parked · :go all", True)


def test_go_all_counts_the_goes_and_the_parked_apart(env, strip, work_scan, scripts, monkeypatch):
    _parked_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("go all"))
    assert strip.asked()[-1]["question"] == "Give the go to 2 items and resume 3 parked on mac? Ret yes, Esc no"
    drive(with_pane, command("go all"), _answer(strip, None), _settle)
    assert starts == []


def test_go_all_resumes_the_parked_one_at_a_time_and_skips_one_moved_on(env, strip, work_scan, scripts, monkeypatch):
    work, claims, checked = _parked_vault(env, work_scan, monkeypatch, "pc")
    told = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    starts, with_pane = _pane(monkeypatch)
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, list(starts))
    drive(with_pane, command("go all"), _answer(strip, "yes"), _settle, snap("first"),
          _answering("010-parked.md"), _settle, snap("second"), _idle_all, _settle, snap("third"))
    assert strip.asked()[-1]["question"] == "Resume 3 parked on pc? Ret yes, Esc no"
    assert seen["first"] == ["010-parked.md"]  # one at a time, as the go's
    assert seen["second"] == ["010-parked.md", "011-unwritten.md"]
    assert seen["third"] == seen["second"]  # 015 moved on at origin: said, nothing started
    assert checked == ["010-parked.md", "011-unwritten.md", "015-moved.md"]
    assert claims == []  # a resume claims nothing: its item is doing already
    assert any("015-moved" in message and "moved on" in message for message in told)
    assert not (env.root / "vault" / "goes").exists()  # nor is it a go's row


def test_resume_all_brings_back_the_cut_off_sessions(env, strip, work_scan, scripts, monkeypatch):
    work, claims, checked = _parked_vault(env, work_scan, monkeypatch, "pc")
    (work / "016-cut.md").write_text("---\nstatus: doing\nnext: the step\n---\n# 016-cut\n")
    record = claude.read_record()
    record[str(work / "016-cut.md")] = {"session": "s16", "cwd": str(work.parent), "cut": time.time() - 600,
                                        "state": "idle", "since": time.time() - 900}
    claude.write_record(record)
    starts, with_pane = _pane(monkeypatch)
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, list(starts))
    drive(with_pane, command("resume all"), _answer(strip, "yes"), _settle, snap("first"),
          _answering("014-cut.md"), _settle, snap("second"))
    assert strip.asked()[-1]["question"] == "Resume 2 sessions cut off on pc? Ret yes, Esc no"
    assert seen["first"] == ["014-cut.md"]
    assert seen["second"] == ["014-cut.md", "016-cut.md"]
    assert claims == []


def test_resume_all_with_none_cut_off_says_so(env, strip, work_scan, scripts, monkeypatch):
    _go_vault(env, work_scan, monkeypatch, "pc")
    told = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(command("resume all"))
    assert told == ["No session on pc was cut off by a crash"]
    assert not strip.asked()


def test_go_skips_an_item_the_scan_cant_read_or_that_is_finished(env, strip, work_scan, scripts, monkeypatch):
    """The scan makes an item it can't parse your turn, with no where (hill
    116's `next: Nothing: done.`): a go would claim a done item doing."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    (work / "007-broken.md").write_text("---\nstatus: done\nnext: Nothing: done.\n---\n")
    (work / "008-done.md").write_text("---\nstatus: done\n---\n")
    state = json.loads(work_scan.read_text())
    state["items"] += [{"path": "projects/work/007-broken.md", "turn": {"who": "pierre", "why": "won't parse"}},
                       {"path": "projects/work/008-done.md", "turn": {"who": "pierre", "why": "due"}}]
    work_scan.write_text(json.dumps(state))
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("go projects 007"), _settle, command("go projects 008"), _settle)
    assert claims == [] and starts == []
    overview = [p for m, p in strip.sent if m == "overview"][-1]
    group = [_plain(line) for line in overview["lines"][:5]]
    assert not any("007" in line or "008" in line for line in group if isinstance(line, str))


# :work is a go too (work/123): on an item waiting on your go it claims it
# as :go does, `doing` on either machine, and types "go" only once claimed.

@pytest.mark.parametrize("host, name", [("mac", "001-mac-go"), ("server", "002-server-go"), ("mac", "003-mac-due")])
def test_work_on_an_item_waiting_on_your_go_claims_it_doing_then_starts(env, strip, work_scan, scripts, monkeypatch,
                                                                        host, name):
    work, claims = _go_vault(env, work_scan, monkeypatch, host)
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command(f"work projects {name[:3]}"), _settle)
    # doing on server too: go: would hand to the runner an item whose session starts here.
    assert [(c[0], c[1]) for c in claims] == [(f"{name}.md", {"status": "doing", "since": date.today()})]
    assert starts == [f"{name}.md"]
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / f"{host}.jsonl").read_text().splitlines()]
    assert [(r["item"], r["kind"]) for r in rows] == [(f"projects/work/{name}.md", "single")]


def test_work_on_an_item_the_other_machine_gave_its_go_starts_nothing(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    monkeypatch.setattr(hill.app, "claim", lambda *a, **k: claims.append(a) or hill.go.Claimed("taken"))
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("work projects 001"), _settle)
    assert len(claims) == 1 and starts == []
    assert not (env.root / "vault" / "goes" / "mac.jsonl").exists()


def test_work_twice_while_its_go_is_claimed_claims_once(env, strip, work_scan, scripts, monkeypatch):
    """`w` twice, or two clicks on the next step, before the claim is done."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    fake, held = hill.app.claim, threading.Event()
    monkeypatch.setattr(hill.app, "claim", lambda *a, **k: held.wait(10) and fake(*a, **k))
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("work projects 001"), command("work projects 001"), lambda app: held.set(), _settle)
    assert len(claims) == 1 and starts == ["001-mac-go.md"]


# While a go's claim is in flight, the list's top line says so (work/154),
# as :pause does: a fetch, a commit and a push take 5-11 s on most goes.

def _header(app):
    return str(app.get_screen_notes().query_one("#header").render())


@pytest.mark.parametrize("outcome", ["pushed", "taken", "refused", "local", "failed"])
def test_the_top_line_says_a_go_is_claiming_until_its_claim_lands(env, strip, work_scan, scripts, monkeypatch, outcome):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    held = threading.Event()

    def slow_claim(*a, **k):
        held.wait(10)
        if outcome == "failed":
            raise OSError("no network")
        claims.append(a)
        return hill.go.Claimed(outcome, "why")

    monkeypatch.setattr(hill.app, "claim", slow_claim)
    starts, with_pane = _pane(monkeypatch)
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, _header(app))
    result = drive(with_pane, command("work projects 001"), snap("during"), lambda app: held.set(), _settle)
    assert "claiming projects 001…" in seen["during"]
    assert "claiming" not in result["header"]


def test_the_top_line_says_a_resume_is_checking_at_origin(env, strip, work_scan, scripts, monkeypatch):
    work, claims, checked = _parked_vault(env, work_scan, monkeypatch, "pc")
    held = threading.Event()
    monkeypatch.setattr(hill.app, "moved_on", lambda path: held.wait(10) and False)
    starts, with_pane = _pane(monkeypatch)
    seen = {}
    snap = lambda name: lambda app: seen.__setitem__(name, _header(app))
    result = drive(with_pane, command("go all"), _answer(strip, "yes"), snap("during"), lambda app: held.set(),
                   _settle)
    assert "checking projects 010 at origin…" in seen["during"]
    assert "checking" not in result["header"]


def test_work_on_an_item_not_waiting_on_your_go_claims_nothing(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    (work / "005-doing.md").write_text("---\nstatus: doing\nnext: the step\n---\n")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("work projects 005"), _settle)
    assert claims == [] and starts == ["005-doing.md"]


DEAD_ROWS = [
    ("001-yours", "waiting", "", turn("pierre", "loop.jsonl 1/1")),
    ("020-timer", "running", "job: server:systemd:w.timer\n", turn("runner", "running, due", job={
        "state": "dead", "detail": "inactive, result failed", "name": "server:systemd:w.timer"})),
    ("021-pid", "running", "job: mac:pid:~/x.pid\n", turn("runner", "running, due", job={
        "state": "dead", "detail": "pid 7 gone", "name": "mac:pid:~/x.pid"})),
]
JOURNAL = ("ActiveState=inactive\nResult=failed\nUnitFileState=enabled\nTriggers=w.service\n--- journal ---\n"
           "2026-11-11T00:35:46+01:00 server w.sh[12]: boom\n")


def dead_jobs(env, work_scan, monkeypatch, answers):
    """Items whose jobs died, on the Mac, and a stand-in for job.run that
    records each command and answers from `answers` in turn."""
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    ran, scripts_run = [], []
    monkeypatch.setattr(hill.job, "run", lambda argv, seconds, stop=None: ran.append(argv) or answers.pop(0))
    monkeypatch.setattr(hill.app.PalaceApp, "run_script", lambda self, name, *args, then=None: scripts_run.append((name, *args)))
    return scanned_items(env, work_scan, *DEAD_ROWS), ran, scripts_run


def test_a_click_on_a_dead_jobs_mark_shows_its_hosts_lines_and_start_again(env, strip, work_scan, scripts, monkeypatch):
    work, ran, _ = dead_jobs(env, work_scan, monkeypatch, [(0, JOURNAL)])
    seen = {}

    async def click(app, pilot):
        await click_mark(app, pilot, "020-timer", "job_why")
        await _workers_done(app)
        await pilot.pause()
        notes = app.get_screen_notes()
        seen["current"] = notes.current.title
        seen["job"] = notes.note_info(notes.current).get("job")
        seen["title"] = str(notes.query_one("#preview-job").render())

    drive(click)
    assert seen["current"] == "020-timer"
    assert ran == [hill.job.why_argv(hill.job.parse("server:systemd:w.timer"), "mac")]
    assert ran[0][:-1] == [*hill.job.SSH, "server"]
    assert seen["job"]["lines"] == ["11-11 00:35:46 w.sh[12]: boom"] and seen["job"]["can_start"]
    assert seen["job"]["state"] == "inactive, result failed"
    assert "boom" in seen["title"] and "start again" in seen["title"]
    assert ("job_why", "click", "List") in used(strip)


def test_a_dead_pid_job_shows_the_scans_detail_and_runs_nothing(env, strip, work_scan, scripts, monkeypatch):
    work, ran, _ = dead_jobs(env, work_scan, monkeypatch, [])
    seen = {}

    async def click(app, pilot):
        await click_mark(app, pilot, "021-pid", "job_why")
        notes = app.get_screen_notes()
        seen["job"] = notes.note_info(notes.current).get("job")
        seen["title"] = str(notes.query_one("#preview-job").render())

    drive(click)
    assert ran == []
    assert seen["job"]["detail"] == "pid 7 gone" and not seen["job"].get("can_start")
    assert "pid 7 gone" in seen["title"] and "start again" not in seen["title"]


def test_moving_away_drops_the_job_and_a_late_answer_is_dropped_too(env, strip, work_scan, scripts, monkeypatch):
    work, ran, _ = dead_jobs(env, work_scan, monkeypatch, [(0, JOURNAL)])
    seen = {}

    async def click(app, pilot):
        await click_mark(app, pilot, "020-timer", "job_why")
        await _workers_done(app)
        notes = app.get_screen_notes()
        notes.select_path(str(work / "001-yours.md"))
        await pilot.pause()
        seen["shown"] = notes.job_shown
        notes._job_said(str(work / "020-timer.md"), {"lines": ["late"]})
        seen["late"] = notes.job_shown
        notes.select_path(str(work / "020-timer.md"))
        await pilot.pause()
        seen["back"] = notes.note_info(notes.current).get("job")

    drive(click)
    assert seen["shown"] is None and seen["late"] is None and seen["back"] is None
    assert len(ran) == 1  # coming back by the arrow asks nothing


def test_start_again_starts_the_job_on_its_host_then_has_the_scan_read(env, strip, work_scan, scripts, monkeypatch):
    work, ran, scripts_run = dead_jobs(env, work_scan, monkeypatch, [
        (0, JOURNAL), (0, "ActiveState=active\nResult=success\nUnitFileState=enabled"), (0, JOURNAL)])
    seen = {}

    async def click(app, pilot):
        await click_mark(app, pilot, "020-timer", "job_why")
        await _workers_done(app)
        app.side_said("preview", "key", {"action": "job_start"})
        await _workers_done(app)
        await pilot.pause()
        notes = app.get_screen_notes()
        seen["job"] = notes.note_info(notes.current)["job"]

    drive(click)
    timer = hill.job.parse("server:systemd:w.timer")
    assert ran == [hill.job.why_argv(timer, "mac"), hill.job.start_argv(timer, "mac"), hill.job.why_argv(timer, "mac")]
    assert seen["job"]["state"] == "active, result success" and not seen["job"]["can_start"]
    assert seen["job"]["said"].startswith("started ")
    assert scripts_run == [("sync", "--pull")]  # brings server's scan here, whose ran with the start
    assert ("job_start", "click", "Preview") in used(strip)


def test_a_start_that_fails_says_why_and_offers_start_again(env, strip, work_scan, scripts, monkeypatch):
    work, ran, scripts_run = dead_jobs(env, work_scan, monkeypatch, [
        (0, JOURNAL), (1, "Failed to start w.timer: Unit w.timer has a bad unit file setting.")])
    seen = {}

    async def click(app, pilot):
        await click_mark(app, pilot, "020-timer", "job_why")
        await _workers_done(app)
        app.action_job_start()
        await _workers_done(app)
        await pilot.pause()
        notes = app.get_screen_notes()
        seen["job"] = notes.note_info(notes.current)["job"]

    drive(click)
    assert len(ran) == 2 and scripts_run == []
    assert seen["job"]["error"].startswith("didn't start: Failed to start w.timer") and seen["job"]["can_start"]
    assert ("error", {"what": "a dead job didn't start again"}) in [(m, p) for m, p in strip.sent if m == "error"]


# replica's wake reports in the Overview (work/126)

def _report(id, **rows):
    return {"id": id, "at": f"{id[2:6]}-{id[6:8]}-{id[8:10]}T{id[11:13]}:{id[13:15]}:{id[15:17]}Z", **rows}


def _replica(env, work_scan, state_home, *reports, read="r-20261114T090000Z", bad=False):
    """A vault with three items, replica's reports file holding `reports`
    (and a bad line, if `bad`) and palace's read state at `read`, if any."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir(exist_ok=True)
    for name in ("001-ask", "002-ready", "003-done"):
        (work / f"{name}.md").write_text("---\nstatus: waiting\n---\n")
    folder = work_scan.parent / "replica"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(report) for report in reports]
    if bad:
        lines.insert(1, "{not json")
    (folder / "reports.jsonl").write_text("".join(f"{line}\n" for line in lines))
    if read is not None:
        state_home.mkdir(parents=True, exist_ok=True)
        (state_home / "replica.json").write_text(json.dumps({"read": read}))
    return work


def _replica_lines(strip):
    lines = [p for m, p in strip.sent if m == "overview"][-1]["lines"]
    return [(line["id"], "".join(span[0] for span in line["text"])) for line in lines
            if not line.get("separator") and (line["id"] == ":replica" or line["id"].startswith("replica:"))]


OLD = _report("r-20261114T100000Z",
              items=[{"path": "projects/work/001-ask.md", "who": "pierre", "why": "reports.jsonl 1/1"}],
              left=[{"path": "projects/work/003-done.md", "who": "runner", "why": "left"}],
              answered=[{"path": "projects/work/002-ready.md", "line": "answered Decide"}],
              decides=[{"path": "projects/work/002-ready.md", "line": "Decide: which way?"}])
NEW = _report("r-20261114T110000Z",
              items=[{"path": "projects/work/001-ask.md", "who": "pierre", "why": "reports.jsonl 2/1"}],
              done=[{"path": "projects/work/003-done.md"}],
              dead=[{"path": "projects/work/002-ready.md", "detail": "w.service failed"}],
              stuck=[{"repo": "garden", "note": "fetch failed"}])


def test_replicas_reports_are_its_own_else_the_copy_sync_made(work_scan):
    """replica's reports.jsonl, on its machine; elsewhere the copy sync
    makes, reports-<machine>.jsonl, whatever the machine's name (work/087)."""
    folder = work_scan.parent / "replica"
    folder.mkdir(parents=True)
    (folder / "reports-server.jsonl").write_text(json.dumps({"id": "copy"}) + "\n")
    assert [r["id"] for r in hill.app.read_replica()] == ["copy"]
    (folder / "reports.jsonl").write_text(json.dumps({"id": "own"}) + "\n")
    assert [r["id"] for r in hill.app.read_replica()] == ["own"]


def test_without_replicas_reports_the_overview_has_no_replica_group(env, strip, work_scan, state_home, scripts):
    drive()
    assert _replica_lines(strip) == []
    assert not (state_home / "replica.json").exists()


def test_the_first_run_marks_every_report_read_and_shows_none(env, strip, work_scan, state_home, scripts):
    _replica(env, work_scan, state_home, OLD, NEW, read=None)
    drive()
    assert _replica_lines(strip) == []
    assert json.loads((state_home / "replica.json").read_text()) == {"read": NEW["id"]}


def test_unread_reports_merge_newest_first_with_the_newest_why(env, strip, work_scan, state_home, scripts):
    _replica(env, work_scan, state_home, OLD, NEW, bad=True)
    drive()
    lines = _replica_lines(strip)
    heading, rows = lines[0], lines[1:]
    assert heading[0] == ":replica"
    assert heading[1].endswith(": 1 your turn · 1 Decide · 1 done · 1 🤍 · 1 ⚠ · 2 unread")
    assert [text for _, text in rows] == [
        " □ projects 001 reports.jsonl 2/1",
        " 🤍 projects 002 w.service failed",
        " ✓ projects 003 done",
        " ⚠ garden fetch failed",
        " ❓ projects 002 Decide: which way?",
    ]  # nothing left or answered: that's what you just did
    assert [id for id, _ in rows] == [f"replica:{n}" for n in range(5)]


def _turn_rows(env, work_scan, state_home):
    """hill work/189: 001 is your turn, 002 ready for your go, 003 nobody's
    now, and 009 an item palace can't read, each a report's `items` row and
    a digest's `pierre` row."""
    rows = [("001-ask", "its wait is over"), ("002-ready", "waits for your go"), ("003-done", "nobody's now")]
    paths = [f"projects/work/{name}.md" for name, _ in rows] + ["garden/work/009-elsewhere.md"]
    whys = [why for _, why in rows] + ["not in this vault"]
    report = _report("r-20261114T110000Z", items=[{"path": path, "who": "pierre", "why": why}
                                                   for path, why in zip(paths, whys)])
    digest = _digest("r-20261114T120000Z-d", [{"list": "pierre", "path": path, "why": why}
                                              for path, why in zip(paths, whys)])
    work = _replica(env, work_scan, state_home, report, digest)
    (work / "002-ready.md").write_text("---\nstatus: ready\n---\n")
    work_scan.write_text(json.dumps({"items": [
        {"path": "projects/work/001-ask.md", "due": True, "turn": {"who": "pierre", "why": "due"}},
        {"path": "projects/work/002-ready.md", "due": True, "turn": {"who": "pierre", "why": "ready: waits for your go"}},
        {"path": "projects/work/003-done.md", "due": False, "turn": {"who": "nobody", "why": "waits"}}]}))


TURN_ROWS_SHOWN = [" □ projects 001 its wait is over due⏳", " ▶ projects 002 waits for your go go",
                   " □ projects 003 nobody's now", "   garden 009 not in this vault"]


def _overview_spans(strip, id):
    lines = [p for m, p in strip.sent if m == "overview"][-1]["lines"]
    return next(line["text"] for line in lines if line.get("id") == id)


def test_a_replica_row_of_your_turn_marks_it_as_the_list_does(env, strip, work_scan, state_home, scripts):
    """hill work/189: a report's your-turn row leads with the item's glyph, as
    the Overview's item lines do, and ends with the mark the list draws for
    it now, due⏳ or go in the list's style, or none once it's nobody's turn;
    an item palace can't read gets neither."""
    _turn_rows(env, work_scan, state_home)
    drive()
    assert [text for _, text in _replica_lines(strip)[1:]] == TURN_ROWS_SHOWN
    item = next(line["text"] for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
                if not line.get("separator") and line["id"].endswith("001-ask.md"))
    due = next(span for span in item if span[0] == " due")
    assert [" due", due[1]] in [list(span) for span in _overview_spans(strip, "replica:0")]


def test_a_digests_pierre_row_marks_your_turn_as_the_list_does(env, strip, work_scan, state_home, scripts):
    """hill work/189: the digest's `pierre` rows, likewise."""
    _turn_rows(env, work_scan, state_home)
    drive()
    assert [text for _, text in _digest_lines(strip)[1:]] == TURN_ROWS_SHOWN[:3]  # DIGEST_SHARE of the list


def test_a_stuck_repo_the_syncs_lines_show_is_left_out(env, strip, work_scan, state_home, scripts):
    _replica(env, work_scan, state_home, NEW)
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "stuck": [{"repo": "garden", "note": "fetch failed"}]}))
    drive()
    assert all("⚠ garden" not in text for _, text in _replica_lines(strip))


def test_the_group_shows_at_most_eight_lines(env, strip, work_scan, state_home, scripts):
    many = _report("r-20261114T110000Z", stuck=[{"repo": f"r{n}", "note": "fetch failed"} for n in range(11)])
    _replica(env, work_scan, state_home, many)
    drive()
    assert len(_replica_lines(strip)) == 1 + 8
    heading = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[0]
    assert heading["id"] == ":replica" and "… 3 more" in _help_of(heading)
    # In parts (work/185): what the lines are, what a pick does, then how many more.
    parts = _help_of(heading).split("\n")
    assert parts[0].startswith("replica's wake reports since you last read one: ") and parts[0].endswith("stuck repos.")
    assert parts[1:] == ["Picking this line marks them read; picking one below selects its item and dims it.", "… 3 more."]
    row = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[1]
    assert _help_of(row).split("\n") == [
        "From replica's report r-20261114T110000Z: r0.",
        "Picking this line selects it; the heading marks the reports read.", "fetch failed"]
    assert ["r0", "bold"] in row["help"]  # the row's item, bold (work/185)


def test_picking_the_heading_marks_the_reports_read(env, strip, work_scan, state_home, scripts, monkeypatch):
    _replica(env, work_scan, state_home, OLD, NEW)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(lambda app: strip.handlers["overview.pick"]({"id": ":replica"}))
    assert _replica_lines(strip) == []
    # The old mark stays the digests' (work/131).
    assert json.loads((state_home / "replica.json").read_text()) == {"read": NEW["id"], "digest": "r-20261114T090000Z"}
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["kind"], row["report"], row["how"]) for row in rows] == [
        ("report-read", OLD["id"], "heading"), ("report-read", NEW["id"], "heading")]
    assert all("item" not in row and row["at"].endswith("Z") for row in rows)
    # Each names the rows of its own that were on screen (work/137).
    assert [row["rows"] for row in rows] == [
        ["decides:projects/work/002-ready.md:Decide: which way?"],
        ["items:projects/work/001-ask.md", "dead:projects/work/002-ready.md", "done:projects/work/003-done.md",
         "stuck:garden"]]
    assert ("read_replica_report", "click", "Overview") in used(strip)
    # The next start shows none of them again.
    strip.sent.clear()
    drive()
    assert _replica_lines(strip) == []


def _dim(strip, id):
    """Whether the Overview's line `id` is drawn all dim (work/171)."""
    line = next(line for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"] if line.get("id") == id)
    return all(span[1] == "dim" for span in line["text"])


def test_picking_a_row_selects_its_item_and_dims_it_and_the_group_stays(env, strip, work_scan, state_home, scripts,
                                                                        monkeypatch):
    """work/171: a row's pick only selects; the group stays up with the row
    dim, and only the heading reads it. The read row is written as before:
    replica's harvest reads it as the rows shown (its `rows`)."""
    _replica(env, work_scan, state_home, NEW)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    result = drive(lambda app: strip.handlers["overview.pick"]({"id": "replica:2"}))
    assert result["current"] == "003-done"
    assert [id for id, _ in _replica_lines(strip)] == [":replica"] + [f"replica:{n}" for n in range(4)]
    assert _dim(strip, "replica:2") and not _dim(strip, "replica:1")
    assert json.loads((state_home / "replica.json").read_text()) == {"read": "r-20261114T090000Z"}
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert rows == [{"at": rows[0]["at"], "kind": "report-read", "report": NEW["id"], "how": "row",
                     "rows": ["items:projects/work/001-ask.md", "dead:projects/work/002-ready.md",
                              "done:projects/work/003-done.md", "stuck:garden"]}]
    assert ("pick_replica_row", "click", "Overview") in used(strip)
    assert ("read_replica_report", "click", "Overview") not in used(strip)


def test_a_read_over_a_backlog_names_only_the_rows_drawn(env, strip, work_scan, state_home, scripts, monkeypatch):
    """work/137: past REPLICA_SHOWN, a read row names only what was drawn:
    a report merged out (its item named by a newer one, its Decide past
    the 8) keeps its row with none, and a stuck repo the sync's lines show
    is no row of the group's."""
    newer = _report("r-20261114T110000Z", items=[{"path": "projects/work/001-ask.md", "why": "newer"}],
                    stuck=[{"repo": f"r{n}", "note": "fetch failed"} for n in range(9)])
    _replica(env, work_scan, state_home, OLD, newer)
    (work_scan.parent / "projects-sync.json").write_text(json.dumps(
        {"synced": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
         "stuck": [{"repo": "r0", "note": "fetch failed"}]}))
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(lambda app: strip.handlers["overview.pick"]({"id": ":replica"}))
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["report"], row["rows"]) for row in rows] == [
        (OLD["id"], []),
        (newer["id"], ["items:projects/work/001-ask.md"] + [f"stuck:r{n}" for n in range(1, 8)])]
    assert _replica_lines(strip) == []


def test_a_reports_text_naming_the_ids_is_no_id(env, strip, work_scan, state_home, scripts):
    """Mention-only: a why or Decide line holding the group's ids is text;
    the lines' ids come from their place."""
    mention = _report("r-20261114T110000Z",
                      items=[{"path": "projects/work/001-ask.md", "why": ":replica replica:0"}],
                      decides=[{"path": "projects/work/002-ready.md", "line": "Decide: is replica:1 a :replica?"}])
    _replica(env, work_scan, state_home, mention)
    drive()
    lines = _replica_lines(strip)
    assert lines[1:] == [
        ("replica:0", " □ projects 001 :replica replica:0"),
        ("replica:1", " ❓ projects 002 Decide: is replica:1 a :replica?"),
    ]
    assert lines[0][0] == ":replica"


# replica's digest in the Overview, its own group under the reports (work/131)

def _digest(id, lines, **more):
    return _report(id, kind="digest", scan=f"{id[2:6]}-{id[6:8]}-{id[8:10]}T{id[11:13]}:{id[13:15]}:00Z",
                   lines=[{"id": f"{id}:{n}", **line} for n, line in enumerate(lines)], **more)


def _row(list, item, why, **more):
    return {"list": list, "path": f"projects/work/{item}.md", "where": "mac", "why": why, **more}


OLD_DIGEST = _digest("r-20261114T100000Z-d", [_row("pierre", "001-ask", "an old digest's line")])
DIGEST = _digest("r-20261114T110000Z-d", [
    _row("pierre", "002-ready", "an open Decide"),
    _row("close", "003-done", "Live check: read it", sub="read"),
    _row("handoff", "001-ask", "prompt ? no reach", missing=["prompt?"]),
    _row("stalled", "001-ask", "no wait the scan can read"),
    _row("close", "001-ask", "Live check (manual): try it", sub="hands"),
    _row("diminishing", "002-ready", "3 rounds changed nothing"),
], shapes=[["prompt?", 4], ["trigger✗ prompt?", 2]])


def _digest_lines(strip):
    lines = [p for m, p in strip.sent if m == "overview"][-1]["lines"]
    return [(line["id"], "".join(span[0] for span in line["text"])) for line in lines
            if not line.get("separator") and (line["id"] == ":replica-digest" or line["id"].startswith("digest:"))]


def _labels(strip):
    return [line.get("label") for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
            if line.get("separator")]


def test_the_newest_unread_digest_is_its_own_group_under_the_reports(env, strip, work_scan, state_home, scripts):
    _replica(env, work_scan, state_home, OLD_DIGEST, NEW, DIGEST)
    drive()
    assert _labels(strip)[:2] == ["replica", "replica digest"]
    heading = _replica_lines(strip)[0]
    assert heading[1].endswith(" · 1 unread")  # the change report only: a digest is no unread report
    digest = _digest_lines(strip)
    assert digest[0][0] == ":replica-digest"
    assert digest[0][1].endswith(": close 2 · stalled 1 · diminishing 1 · pierre 1 · handoff 1")
    assert digest[1:] == [
        ("digest:0", " ◎ projects 001 Live check (manual): try it"),  # close: by hand first, then to read
        ("digest:1", " ◎ projects 003 Live check: read it"),
        ("digest:2", " ⏸ projects 001 no wait the scan can read"),
        ("digest:3", " ↘ projects 002 3 rounds changed nothing"),
        ("digest:4", " □ projects 002 an open Decide"),
    ]  # handoff is counted, never a row: its items are in another list already
    help = [p for m, p in strip.sent if m == "overview"][-1]["lines"]
    help = next(_help_of(line) for line in help if line.get("id") == ":replica-digest")
    assert "prompt? 4" in help and "trigger✗ prompt? 2" in help


def test_a_digest_carries_next_rows_when_it_has_them(env, strip, work_scan, state_home, scripts):
    nexts = dict(DIGEST, next=[{"path": "projects/work/002-ready.md", "why": "the next step"}])
    _replica(env, work_scan, state_home, nexts)
    drive()
    assert _digest_lines(strip)[-1] == ("digest:5", " → projects 002 the next step")
    assert _replica_lines(strip) == []  # no change report unread: no reports group


def test_picking_the_digest_marks_only_it_read(env, strip, work_scan, state_home, scripts, monkeypatch):
    _replica(env, work_scan, state_home, NEW, DIGEST)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(lambda app: strip.handlers["overview.pick"]({"id": ":replica-digest"}))
    assert _digest_lines(strip) == []
    assert _replica_lines(strip)[0][0] == ":replica"  # the change report stays unread
    assert json.loads((state_home / "replica.json").read_text()) == {"read": "r-20261114T090000Z", "digest": DIGEST["id"]}
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["kind"], row["report"], row["how"]) for row in rows] == [("report-read", DIGEST["id"], "heading")]
    assert rows[0]["rows"] == [f"{DIGEST['id']}:{n}" for n in (4, 1, 3, 5, 0)]  # drawn order; handoff never drawn
    assert ("read_replica_report", "click", "Overview") in used(strip)
    strip.sent.clear()
    drive()
    assert _digest_lines(strip) == [] and _replica_lines(strip)[0][0] == ":replica"


def test_picking_a_digest_row_selects_its_item_and_the_digest_stays(env, strip, work_scan, state_home, scripts,
                                                                     monkeypatch):
    _replica(env, work_scan, state_home, DIGEST)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    result = drive(lambda app: strip.handlers["overview.pick"]({"id": "digest:1"}))
    assert result["current"] == "003-done"
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["report"], row["how"]) for row in rows] == [(DIGEST["id"], "row")]
    assert _digest_lines(strip)[0][0] == ":replica-digest" and _dim(strip, "digest:1")
    assert "digest" not in json.loads((state_home / "replica.json").read_text())


def test_reading_the_reports_leaves_the_digest_unread(env, strip, work_scan, state_home, scripts, monkeypatch):
    _replica(env, work_scan, state_home, NEW, DIGEST)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(lambda app: strip.handlers["overview.pick"]({"id": ":replica"}))
    assert _replica_lines(strip) == [] and _digest_lines(strip)[0][0] == ":replica-digest"
    # The digest, newer than the old mark, keeps it as its own.
    assert json.loads((state_home / "replica.json").read_text()) == {"read": NEW["id"], "digest": "r-20261114T090000Z"}
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [row["report"] for row in rows] == [NEW["id"]]


def test_the_digest_draws_three_of_each_list(env, strip, work_scan, state_home, scripts, monkeypatch):
    """work/139: each list gets DIGEST_SHARE rows, in DIGEST_LISTS order, so
    every list reaches the screen (r-20261117T171155Z-d drew 8 close lines
    and nothing else); within close, by hand before to read."""
    lines = ([_row("pierre", "001-ask", f"pierre {n}") for n in range(33)]
             + [_row("close", "003-done", f"read {n}", sub="read") for n in range(4)]
             + [_row("diminishing", "002-ready", f"dim {n}") for n in range(16)]
             + [_row("close", "001-ask", f"hands {n}", sub="hands") for n in range(9)]
             + [_row("stalled", "001-ask", f"stalled {n}") for n in range(12)]
             + [_row("handoff", "001-ask", "prompt ? no reach") for n in range(8)])
    many = _digest("r-20261114T110000Z-d", lines,
                   next=[{"path": "projects/work/002-ready.md", "why": f"step {n}"} for n in range(10)])
    _replica(env, work_scan, state_home, many)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive()
    digest = _digest_lines(strip)
    assert digest[0][1].endswith(": close 13 · stalled 12 · diminishing 16 · pierre 33 · handoff 8 · next 10")
    assert [text for _, text in digest[1:]] == (
        [f" ◎ projects 001 hands {n}" for n in range(3)] + [f" ⏸ projects 001 stalled {n}" for n in range(3)]
        + [f" ↘ projects 002 dim {n}" for n in range(3)] + [f" □ projects 001 pierre {n}" for n in range(3)]
        + [f" → projects 002 step {n}" for n in range(8)])  # the → share stays 8
    assert [id for id, _ in digest[1:]] == [f"digest:{n}" for n in range(20)]
    heading = next(line for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
                   if line.get("id") == ":replica-digest")
    assert "… 64 more." in _help_of(heading)  # 74 list lines and 10 next, 20 drawn; handoff never a row
    # In parts (work/185): the pick's words come second, before the long run on handoff's counts.
    parts = _help_of(heading).split("\n")
    assert parts[0].startswith("replica's digest, the standing view: ") and parts[0].endswith("and what's your turn.")
    assert parts[1] == "Picking this line marks it read; picking one below selects its item and dims it."
    assert parts[2].startswith("handoff counts the items ") and parts[-1] == "… 64 more."
    row = next(line for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"] if line.get("id") == "digest:0")
    assert _help_of(row).split("\n")[1] == "Picking this line selects it; the heading marks the digest read."
    assert _help_of(row).split("\n")[0].startswith("From replica's digest ") and _help_of(row).split("\n")[0].endswith(".")
    drive(lambda app: strip.handlers["overview.pick"]({"id": ":replica-digest"}))
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    # ids by place: pierre 0-32, read 33-36, diminishing 37-52, hands 53-61, stalled 62-73
    assert rows[0]["rows"] == [f"{many['id']}:{n}" for n in
                               [53, 54, 55, 62, 63, 64, 37, 38, 39, 0, 1, 2]] + ["next:projects"]


def test_a_short_list_leaves_its_share_unused(env, strip, work_scan, state_home, scripts):
    """work/139: a list shorter than its share draws what it has; the group
    never pads one list with another's lines."""
    few = _digest("r-20261114T110000Z-d", [_row("stalled", "001-ask", "the one stalled")]
                  + [_row("pierre", "002-ready", f"pierre {n}") for n in range(11)])
    _replica(env, work_scan, state_home, few)
    drive()
    assert [text for _, text in _digest_lines(strip)[1:]] == (
        [" ⏸ projects 001 the one stalled"] + [f" □ projects 002 pierre {n}" for n in range(3)])
    heading = next(line for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
                   if line.get("id") == ":replica-digest")
    assert "… 8 more." in _help_of(heading)


def test_next_rows_have_their_own_share_past_the_lists(env, strip, work_scan, state_home, scripts):
    # work/136: server's digest had 78 list lines, so next rows sorted last never showed.
    many = _digest("r-20261114T110000Z-d", [_row("pierre", "001-ask", f"line {n}") for n in range(11)],
                   next=[{"path": "projects/work/002-ready.md", "why": f"step {n}"} for n in range(10)])
    _replica(env, work_scan, state_home, many)
    drive()
    lines = _digest_lines(strip)
    assert len(lines) == 1 + 3 + 8
    assert [text for _, text in lines[1:4]] == [f" □ projects 001 line {n}" for n in range(3)]
    assert [text for _, text in lines[4:]] == [f" → projects 002 step {n}" for n in range(8)]
    assert [id for id, _ in lines[1:]] == [f"digest:{n}" for n in range(11)]
    assert lines[0][1].endswith(": pierre 11 · next 10")
    heading = next(line for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
                   if line.get("id") == ":replica-digest")
    assert "… 10 more" in _help_of(heading)


def test_a_digest_read_names_its_drawn_lines_and_next_projects(env, strip, work_scan, state_home, scripts, monkeypatch):
    """work/137: a digest's read row names the line ids drawn (3 of 11
    here, work/139) and `next:<project>` for each project its drawn next
    rows name."""
    many = _digest("r-20261114T110000Z-d", [_row("pierre", "001-ask", f"line {n}") for n in range(11)],
                   next=[{"path": f"p{n % 2}/work/002-ready.md", "why": f"step {n}"} for n in range(10)])
    _replica(env, work_scan, state_home, many)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(lambda app: strip.handlers["overview.pick"]({"id": "digest:3"}))
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["report"], row["how"], row["rows"]) for row in rows] == [
        (many["id"], "row", [f"{many['id']}:{n}" for n in range(3)] + ["next:p0", "next:p1"])]


# A digest's `reset` rows, first in its group (work/158, replica 036)

RESETS = [
    {"kind": "plan", "reset": "fable", "phase": "due", "at": "2026-11-27T06:00:00Z", "pct": 92,
     "reading": "2026-11-27T08:46:37Z", "h": -3, "behind": None, "giveback": 41},
    {"kind": "plan", "reset": "fable", "phase": "before", "at": "2026-11-30T06:00:00Z", "pct": 55.4,
     "reading": "2026-11-27T08:46:37Z", "h": 40.2, "behind": True, "giveback": None},
    {"kind": "held", "reset": "weekly", "n": 1, "expires": "2026-12-10T22:00:00Z", "days": 13, "pct": 36,
     "reading": "2026-11-27T08:46:37Z"},
]


def _digest_help(strip, id):
    return next(_help_of(line) for line in [p for m, p in strip.sent if m == "overview"][-1]["lines"]
                if line.get("id") == id)


def test_a_digests_reset_rows_come_first_under_its_heading(env, strip, work_scan, state_home, scripts):
    """work/158: PRESS while due, a plan's pace while before, a held reset
    near its expiry; the words after replica wake's reset_md(), whole in
    the help (the digest r-20261126T105242Z-d carried the held row)."""
    _replica(env, work_scan, state_home, dict(DIGEST, reset=RESETS))
    drive()
    digest = _digest_lines(strip)
    assert digest[0][1].endswith(": PRESS · close 2 · stalled 1 · diminishing 1 · pierre 1 · handoff 1")
    assert digest[1:4] == [
        ("digest:reset:0", " ⚡ reset PRESS the fable reset now: Fable 92% · planned 2026-11-27T06:00Z"),
        ("digest:reset:1", " ↻ reset fable planned 2026-11-30T06:00Z, in 40 h: Fable 55%, BEHIND"),
        ("digest:reset:2", " ↻ reset weekly (1 held) expires 2026-12-10, in 13 d: unused, it is lost · pool 36%"),
    ]
    assert digest[4] == ("digest:0", " ◎ projects 001 Live check (manual): try it")  # the lists' ids stay
    assert ("PRESS the fable reset now (claude.ai/settings/usage, Limit resets): Fable 92% used at the reading "
            "of 2026-11-27T08:46:37Z, it gives back ~41 points of the week; planned for 2026-11-27T06:00Z; "
            "then `budget.py log-reset fable`.") in _digest_help(strip, "digest:reset:0")
    assert _digest_help(strip, "digest:reset:0").startswith("PRESS the fable reset now")  # the how first
    assert _digest_help(strip, "digest:reset:0").split("\n")[1:] == [  # then, on a row of its own (work/185)
        "From replica's digest r-20261114T110000Z-d; picking this line dims it, and the heading marks the digest read."]
    assert "BEHIND: Fable is the pick until it catches up" in _digest_help(strip, "digest:reset:1")
    assert ("the weekly reset (1 held) expires 2026-12-10T22:00:00Z, in 13 d: unused, it is lost. Press it on "
            "claude.ai/settings/usage") in _digest_help(strip, "digest:reset:2")


def test_a_bad_reset_row_is_skipped(env, strip, work_scan, state_home, scripts):
    """Not a list, not a row, a kind or field missing: no row, no error; no
    due row, no PRESS."""
    _replica(env, work_scan, state_home, dict(DIGEST, reset="weekly"))
    drive()
    assert [id for id, _ in _digest_lines(strip) if id.startswith("digest:reset:")] == []
    strip.sent.clear()
    bad = [3, {"kind": "plan", "reset": "fable"}, {"kind": "held", "reset": "weekly", "n": "one"},
           {"kind": "soon", "reset": "fable"}, dict(RESETS[2], pct=None)]
    _replica(env, work_scan, state_home, dict(DIGEST, reset=bad))
    drive()
    digest = _digest_lines(strip)
    assert "PRESS" not in digest[0][1]
    assert [row for row in digest if row[0].startswith("digest:reset:")] == [
        ("digest:reset:0", " ↻ reset weekly (1 held) expires 2026-12-10, in 13 d: unused, it is lost")]
    strip.sent.clear()  # wake's reset_md() prints n and days with %d, which takes a float too
    _replica(env, work_scan, state_home, dict(DIGEST, reset=[dict(RESETS[2], n=1.0, days=13.6)]))
    drive()
    assert [text for id, text in _digest_lines(strip) if id.startswith("digest:reset:")] == [
        " ↻ reset weekly (1 held) expires 2026-12-10, in 13 d: unused, it is lost · pool 36%"]


def test_picking_a_reset_row_selects_nothing_and_the_digest_stays(env, strip, work_scan, state_home, scripts,
                                                                   monkeypatch):
    """A reset row has no item; its read row names only the lines drawn,
    never a reset row (replica 036: harvest would count it as not acted).
    The digest stays up, the row dim, so PRESS doesn't go on one pick (work/171)."""
    _replica(env, work_scan, state_home, dict(DIGEST, reset=RESETS))
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    before = drive()["current"]
    result = drive(lambda app: strip.handlers["overview.pick"]({"id": "digest:reset:0"}))
    assert result["current"] == before
    assert "digest" not in json.loads((state_home / "replica.json").read_text())
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(row["report"], row["how"], row["rows"]) for row in rows] == [
        (DIGEST["id"], "row", [f"{DIGEST['id']}:{n}" for n in (4, 1, 3, 5, 0)])]
    assert _digest_lines(strip)[0][0] == ":replica-digest" and _dim(strip, "digest:reset:0")


def test_replica_brings_back_the_last_reports_read_with_every_row(env, strip, work_scan, state_home, scripts,
                                                                  monkeypatch):
    """`:replica` shows the last change report and digest read, every row
    (no cut at 8), headed *read*; its heading's pick puts them away and reads
    nothing again (work/171)."""
    many = _report("r-20261114T110000Z", stuck=[{"repo": f"r{n}", "note": "fetch failed"} for n in range(11)])
    _replica(env, work_scan, state_home, many, DIGEST)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    seen = {}

    async def back(app, pilot):
        strip.handlers["overview.pick"]({"id": ":replica"})
        strip.handlers["overview.pick"]({"id": ":replica-digest"})
        await _workers_done(app)  # the read marks are written off the screen
        await pilot.pause()
        seen["gone"] = (_replica_lines(strip), _digest_lines(strip))
        strip.handlers["command"]({"line": "replica"})
        await _workers_done(app)
        await pilot.pause()
        seen["back"] = (_replica_lines(strip), _digest_lines(strip))
        reads = (env.root / "vault" / "goes" / "mac.jsonl").read_text()
        strip.handlers["overview.pick"]({"id": ":replica"})
        strip.handlers["overview.pick"]({"id": ":replica-digest"})
        await pilot.pause()
        seen["away"] = (_replica_lines(strip), _digest_lines(strip))
        seen["reads again"] = (env.root / "vault" / "goes" / "mac.jsonl").read_text() != reads

    drive(back)
    assert seen["gone"] == ([], [])
    lines, digest = seen["back"]
    assert len(lines) == 1 + 11 and lines[0][0] == ":replica" and ", read: " in lines[0][1]
    assert digest[0][0] == ":replica-digest" and ", read: " in digest[0][1]
    assert seen["away"] == ([], []) and not seen["reads again"]


def test_reading_a_newer_report_drops_what_replica_brought_back(env, strip, work_scan, state_home, scripts,
                                                               monkeypatch):
    """work/171: a newer report read while :replica's group is up leaves no
    stale brought-back group to come back once the new one goes."""
    _replica(env, work_scan, state_home, OLD, read=OLD["id"])
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    seen = {}

    async def back(app, pilot):
        strip.handlers["command"]({"line": "replica"})
        await pilot.pause()
        seen["back"] = _replica_lines(strip)[0][1]
        folder = work_scan.parent / "replica"
        (folder / "reports.jsonl").write_text(json.dumps(OLD) + "\n" + json.dumps(NEW) + "\n")
        notes = app.get_screen_notes()
        notes.replica = [NEW]  # as the next reload reads it: NEW unread
        notes.read_replica_reports("heading")
        await _workers_done(app)
        await pilot.pause()
        seen["after"] = _replica_lines(strip)

    drive(back)
    assert ", read:" in seen["back"]
    assert seen["after"] == []


# What the scan's `turn.act` and `turn.parked` say an item wants of you (work/130).

VETO_AT = "2030-11-20T14:45Z"
DECIDES = "\n## Before\n- [ ] Decide: one?\n- [ ] Decide: two?\n"


def act(who, why, act=None, **more):
    said = turn(who, why, due=False)
    said["turn"] |= ({"act": act} if act else {}) | more
    return said


ACT_ROWS = [
    ("020-decide", "waiting", "", act("pierre", "an open Decide in Before waits for your answer (untimed or held)", "decide")),
    ("021-veto", "doing", "", act("nobody", f"auto-picks drop it at {VETO_AT}; rule otherwise or hold it before then",
                                  "veto", at=VETO_AT, option="drop it")),
    ("022-pick", "doing", "", act("runner", "a timed Decide is due: the runner's pass ticks it", "pick")),
    ("023-parked", "waiting", "", act("nobody", "parked: maintenance since 2026-11-16 (was: an open Decide)",
                                      parked="2026-11-16")),
    ("024-no-act", "waiting", "", turn("pierre", "loop.jsonl 1/1")),
    ("025-died", "waiting", "", act("pierre", "an open Decide", "decide") | {"job": {"state": "dead", "detail": "pid 7 gone"}}),
]


def act_items(env, work_scan, rows=ACT_ROWS):
    work = scanned_items(env, work_scan, *rows)
    for name, _, _, _ in rows:
        with (work / f"{name}.md").open("a") as f:
            f.write(DECIDES)
    return work


def test_each_act_has_a_mark_of_its_own_and_the_turn_hides_a_decide_not_yours(env, strip, work_scan, scripts):
    act_items(env, work_scan)
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        tree = notes.query_one(NotesTree)
        seen["spans"] = {n.data.relpath.split("/")[-1][:-3]: notes.line_marks(n)[0]
                         for n in _walk(tree.root) if isinstance(n.data, Note) and "/work/" in n.data.relpath}

    visible = drive(look)["visible"]
    veto = hill.app._wait_day(VETO_AT, short=True)
    for line in [" □ 020-decide  decide 2❓", f"   021-veto  veto {veto}⌛", "   022-pick  pick⏳",
                 " □ 023-parked  parked", " □ 024-no-act  2❓ due⏳", " □ 025-died  2❓ 🤍"]:
        assert (3, line) in visible, line
    spans = seen["spans"]
    assert "bold" in str(spans["020-decide"].spans[0].style)
    assert "open_session" in spans["020-decide"].spans[0].style.meta
    assert "open_session" in spans["021-veto"].spans[0].style.meta
    for name in ("022-pick", "023-parked"):
        assert "dim" in str(spans[name].spans[0].style), name
    # The folder counts the decisions yours to answer, and the veto; nothing parked or picked.
    assert (2, "work/  □ 4 waiting  ⏳ 1 due  🤍 1 dead  ⌛ 1 veto  ❓ 6 decide") in visible
    assert drive(command("status decide"))["titles"] == ["020-decide", "024-no-act", "025-died"]
    assert drive(command("status due"))["titles"] == ["024-no-act"]
    assert drive(command("status veto"))["titles"] == ["021-veto"]
    assert drive(command("status parked"))["titles"] == ["023-parked"]


def test_a_live_session_keeps_the_count_and_a_tick_clears_it_at_once(env, strip, work_scan, scripts):
    work = act_items(env, work_scan, [r for r in ACT_ROWS if r[0][:3] == "020"])
    key = str(work / "020-decide.md")
    visible = drive(sessions({key: "idle"}))["visible"]
    assert [line.rstrip() for _, line in visible if "020-decide" in line][0].endswith("  2❓")
    # Ticked in the note, before the scan has run again: the count is the note's.
    (work / "020-decide.md").write_text((work / "020-decide.md").read_text().replace("- [ ] Decide: one?", "- [x] Decided"))
    visible = drive()["visible"]
    assert (3, " □ 020-decide  decide 1❓") in visible


def test_the_overview_says_decide_and_veto_and_leaves_parked_out(env, strip, work_scan, scripts):
    act_items(env, work_scan)
    drive()
    said = overview_said(strip)
    assert said["020-decide"][0].endswith("020-decide decide 2❓")
    assert said["020-decide"][1].startswith("Waits for your answer.\nan open Decide in Before waits for your answer")
    assert "veto" in said["021-veto"][0] and "❓" not in said["021-veto"][0]
    assert said["021-veto"][1].startswith("Yours to rule or hold before its instant, else picked for you.\nauto-picks drop it")
    assert said["022-pick"][0].endswith("022-pick pick⏳")
    assert said["022-pick"][1].startswith("A machine takes it next.")
    assert "023-parked" not in said
    assert said["024-no-act"][0].endswith("024-no-act due⏳ ❓2")


def test_a_decide_is_no_go(env, strip, work_scan, scripts):
    act_items(env, work_scan, [r for r in ACT_ROWS if r[0][:3] in ("020", "024")])
    seen = {}
    drive(lambda app: seen.update(go=[n.title for n in app.get_screen_notes().notes if app.get_screen_notes().go_awaits(n)]))
    assert seen["go"] == ["024-no-act"]


def test_a_veto_today_says_its_time_and_a_click_says_why_not_your_turn(env, strip, work_scan, scripts, monkeypatch):
    at = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%MZ")
    why = f"auto-picks drop it at {at}; rule otherwise or hold it before then"
    work = act_items(env, work_scan, [("021-veto", "doing", "", act("nobody", why, "veto", at=at, option="drop it"))])
    shown = datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    tmux, told = [], []
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))

    async def click(app, pilot):
        await click_mark(app, pilot, "021-veto")

    visible = drive(pane_on(work, "021-veto"), click)["visible"]
    if shown > datetime.now().strftime("%H:%M"):  # not past midnight
        assert (3, f"   021-veto  veto {shown}⌛") in visible
    assert told == [why] and ("select-pane", "-t", "%9") in tmux


def test_a_parked_item_with_a_session_is_live_not_waiting_for_your_answer(env, strip, work_scan, scripts):
    work = act_items(env, work_scan, [r for r in ACT_ROWS if r[0][:3] == "023"])
    drive(sessions({str(work / "023-parked.md"): "answering"}))
    said = overview_said(strip)
    assert said["023-parked"][1].startswith("Claude has a session on it")


# A session palace didn't open, live on an item (desk work/206):
# its & in the session column, and no go given over it.

HELD = "deskheld-session"


def _live(session=HELD, name="quantum-circuits-bf", status="idle"):
    """Claude Code's file for a session running on this machine (this
    test's own pid), under the test's CLAUDE_CONFIG_DIR."""
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{os.getpid()}.json").write_text(json.dumps({"pid": os.getpid(), "sessionId": session,
                                                            "status": status, "name": name, "cwd": "/x"}))


def test_a_live_session_palace_didnt_open_marks_its_item_with_an_ampersand(env, strip):
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    held, other = work / "001-held.md", work / "002-other.md"
    held.write_text(f"---\nstatus: doing\nsession: {HELD}\n---\n# held\n")
    other.write_text("---\nstatus: doing\nsession: not-live\n---\n# other\n")
    seen = {}

    def look(name):
        def act(app):
            app.check_claude()
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            lines = {}
            for node in _walk(tree.root):
                text = tree.render_label(node, Style(), Style())
                where = getattr(node.data, "relpath", None) or f"{getattr(node.data, 'path', '')}/"
                lines[where] = (text.plain, str(text.get_style_at_offset(app.console, 0)))
            seen[name] = lines
        return act

    def close_work(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        next(node for node in _walk(tree.root) if str(node.label).startswith("work/")).collapse()

    _live(status="idle")
    drive(look("idle"))
    _live(status="busy")
    drive(look("busy"))
    line, style = seen["idle"]["projects/work/001-held.md"]
    assert line.startswith("&") and "dim" in style
    line, style = seen["busy"]["projects/work/001-held.md"]
    assert line.startswith("&") and "dim" not in style
    assert not seen["idle"]["projects/work/002-other.md"][0].startswith("&")  # its session isn't live
    # Out of sight, under work/ closed: on the folder's line, as a * is.
    drive(close_work, look("closed"))
    assert "&" in seen["closed"]["projects/work/"][0]
    # Over a stale = (parked), the live session's & shows.
    drive(lambda app: app.paused.__setitem__(str(held), {}), look("parked"))
    assert seen["parked"]["projects/work/001-held.md"][0].startswith("&")
    # Palace's own session on it keeps its *.
    drive(sessions({str(held): "idle"}, session=HELD), look("own"))
    assert seen["own"]["projects/work/001-held.md"][0].startswith("*")


def test_a_go_refuses_an_item_a_live_session_holds_and_go_all_skips_it(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    (work / "001-mac-go.md").write_text(f"---\nstatus: ready\nsession: {HELD}\nnext: the step\n---\n")
    _live()
    starts, with_pane = _pane(monkeypatch)
    notified = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **_: notified.append(message))
    drive(with_pane, command("go projects 001"), _settle)
    assert claims == [] and starts == []
    assert any("session deskheld (quantum-circuits-bf) holds it" in said for said in notified)
    notified.clear()
    drive(with_pane, command("go all"),
          lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": "yes"}), _settle)
    assert [name for name, *_ in claims] == ["003-mac-due.md"] and starts == ["003-mac-due.md"]
    assert any("skipped 1" in said for said in notified)


# -- one pane at a time, as on a phone (work/127) --


def one_pane(tab="app"):
    """hill-ops says it shows one pane at a time (its `layout.mode`)."""
    return lambda app: app.client.handlers["layout.mode"]({"mode": "one", "tab": tab})


def columns(app):
    app.client.handlers["layout.mode"]({"mode": "columns", "tab": None})


def test_palace_names_its_tabs_in_its_hello(env, strip):
    drive()
    assert strip.tabs == {"app": "Notes", "view": "Preview", "claude": "Claude"}


def test_one_pane_at_a_time_the_list_takes_the_window(env, strip):
    # No calendar and no preview of palace's own: the preview has its tab.
    # The settings stay as they were, and side by side again shows both.
    seen = {}

    def look(name):
        def act(app):
            notes = app.get_screen_notes()
            seen[name] = notes.query_one("#list-pane").region.height
        return act

    one = drive(one_pane(), look("one"), size=(45, 20))
    assert one["calendar_hidden"] and one["preview_hidden"]
    assert seen["one"] >= 17  # all but the top line and the list's keys
    back = drive(one_pane(), columns, size=(45, 20))
    assert not back["calendar_hidden"] and not back["preview_hidden"]
    assert not (env.root / "palace" / "settings.json").exists()  # no setting changed


def test_one_pane_at_a_time_a_line_keeps_to_the_width(env, strip, work_scan, scripts):
    # At a phone's 45 columns: a long title gives way to the line's marks,
    # cut with …, and a folder's counts drop their words; nothing passes the
    # border, so the list never scrolls sideways.
    work = env.root / "vault" / "projects" / "hill" / "work"
    work.mkdir(parents=True)
    for name, status in [("086-usability-audit-judging", "waiting"), ("108-list-loses-keys", "waiting"),
                         ("130-audit-report-under-budget", "doing"), ("140-x", "open")]:
        (work / f"{name}.md").write_text(f"---\nstatus: {status}\n---\n## Before\n- [ ] Decide: this?\n")
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"items": [{"path": "projects/hill/work/086-usability-audit-judging.md",
                                                "due": True}]}))
    seen = {}

    def look(name):
        def act(app):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            seen[name, "width"] = tree.scrollable_content_region.width
            seen[name, "virtual"] = tree.virtual_size.width
            seen[name] = {str(n.label).split("  ")[0]: tree.render_label(n, Style(), Style()).plain
                          for n in _walk(tree.root)}
        return act

    drive(look("columns"), size=(45, 20))
    drive(one_pane(), look("one"), size=(45, 20))
    one, width = seen["one"], seen["one", "width"]
    assert width >= 40  # the list has the window's width
    guides = {label: line for label, line in one.items()}
    assert all(cell_len(line) <= width for line in guides.values()), guides
    assert seen["one", "virtual"] <= width + 2  # no sideways scroll (the cursor's margin aside)
    due = next(line for label, line in one.items() if "086" in label)
    assert due.rstrip().endswith("due⏳") and "…" in due  # the title cut, the mark kept
    assert "086-usability-audit" in due  # the guides narrow to 2 cells a level, for the titles
    short = next(line for label, line in one.items() if "130" in label)
    assert "130-audit-report-under-budget" in short or short.rstrip().endswith("1❓")
    folder = next(line for label, line in one.items() if label.startswith("▼ work/") or label == "work/")
    assert "waiting" not in folder and "□2" in folder and "⏳1" in folder, folder
    # Side by side, nothing changes: the words stay, the title is never cut.
    wide = seen["columns"]
    assert "2 waiting" in next(line for label, line in wide.items() if "work/" in label)
    assert "…" not in next(line for label, line in wide.items() if "086" in label)


def test_the_claude_tab_carries_the_sessions_mark(env, strip):
    # Claude's question shows from the Notes tab: ❓ while the session in
    # Claude's pane asks, * while it answers, nothing while idle; sent once
    # per change, and again at a hello, which starts a fresh peer with none.
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "001-ask.md").write_text("---\nstatus: doing\n---\n")
    key = str(work / "001-ask.md")

    def shown(app):
        app.claude = (key, str(work))

    def marks():
        return [params["mark"] for method, params in strip.sent if method == "tab.mark" and params["tab"] == "claude"]

    hello = lambda app: strip.handlers["hello"]()
    drive(shown, sessions({key: "asks"}), sessions({key: "asks"}), sessions({key: "answering"}),
          sessions({key: "idle"}), hello, sessions({key: "asks"}), hello)
    assert marks() == ["❓", "*", "", "❓", "❓"]


def test_one_pane_at_a_time_ret_on_the_selected_note_shows_the_preview(env, strip):
    # A first Ret or tap selects, on the Notes tab; Ret again on it shows
    # the Preview tab. Side by side, Ret never asks for a tab.
    def tabs():
        return [params["tab"] for method, params in strip.sent if method == "tab.select"]

    async def tap(app, pilot):
        tree = app.get_screen_notes().query_one(NotesTree)
        node = next(n for n in _walk(tree.root) if isinstance(n.data, Note) and n.data.title == "Root")
        await pilot.click("#notes", offset=(8, node.line - round(tree.scroll_offset.y)))

    drive(one_pane(), tap, size=(45, 20))
    assert tabs() == []  # the tap moved to Root: it selects, and stays on Notes
    drive(one_pane(), "enter", size=(45, 20))
    assert tabs() == ["view"]
    strip.sent.clear()
    drive("enter", size=(45, 20))
    assert tabs() == []


# replica's desk rows on a project's desk (work/141)

DESK_JSON = {
    "at": "2026-11-20T06:00:00Z", "brief": "r-20261120T060000Z-b", "digest": "r-20261120T055900Z",
    "projects": {
        "projects": {"rows": [{"kind": "close", "path": "projects/work/001-a.md", "why": "(read) Live check: read it"},
                              {"kind": "pierre", "path": "projects/work/002-b.md", "why": "a Decide waits"},
                              {"kind": "candidate", "path": "projects/work/candidates.md", "why": "x" * 300}],
                     "log": [{"at": "2026-11-19T14:51:28Z", "kind": "judgment", "text": "do: give your go on 002",
                              "items": ["projects/work/002-b.md"]}]},
        "other": {"rows": [{"kind": "close", "path": "other/work/009-z.md", "why": "elsewhere"}]},
    },
}


def _desk(env, desk=DESK_JSON, name="desk.json"):
    """A vault whose project has a desk and two items, and replica's desk.json."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir(exist_ok=True)
    (work / "README.md").write_text("# projects work\n")
    for name_ in ("001-a", "002-b"):
        (work / f"{name_}.md").write_text("---\nstatus: open\n---\n")
    folder = Path(os.environ["XDG_STATE_HOME"]) / "replica"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(desk if isinstance(desk, str) else json.dumps(desk))
    return work


def _desk_seen(env, relpath):
    seen = {}

    async def look(app, pilot):
        notes = app.get_screen_notes()
        notes.select_path(str(env.root / "vault" / relpath))
        await pilot.pause(0.3)
        seen["info"] = notes.note_info(notes.current)
        seen["shown"] = str(notes.query_one("#preview-desk").render())
        seen["hidden"] = notes.query_one("#preview-desk").has_class("-hidden")

    drive(look)
    return seen


def test_a_desks_preview_shows_replicas_rows_for_its_project(env, strip):
    _desk(env)
    seen = _desk_seen(env, "projects/work/README.md")
    desk = seen["info"]["desk"]
    assert [row["name"] for row in desk["rows"]] == ["001", "002", "candidates.md"]
    assert [row["kind"] for row in desk["rows"]] == ["close", "pierre", "candidate"]
    assert desk["log"][0]["text"] == "do: give your go on 002"
    shown = seen["shown"]
    assert not seen["hidden"] and shown.startswith("◇ desk ")
    assert "◎ 001 (read) Live check: read it" in shown and "⏳ 002 a Decide waits" in shown
    assert "elsewhere" not in shown  # another project's rows stay on its own desk
    assert "judgment do: give your go on 002" in shown
    assert max(len(line) for line in shown.splitlines()) <= hill.side.PUSH_WIDTH  # a long why is clipped


def test_no_desk_rows_for_an_item_another_project_or_a_bad_file(env, strip):
    _desk(env)
    seen = _desk_seen(env, "projects/work/001-a.md")
    assert "desk" not in seen["info"] and seen["hidden"]
    _desk(env, desk={"projects": {}})
    seen = _desk_seen(env, "projects/work/README.md")
    assert "desk" not in seen["info"] and seen["hidden"]
    _desk(env, desk="{not json")
    assert "desk" not in _desk_seen(env, "projects/work/README.md")["info"]


def test_the_macs_copy_of_the_desk_serves_as_well(env, strip):
    _desk(env, name="desk-server.json")
    assert [row["name"] for row in _desk_seen(env, "projects/work/README.md")["info"]["desk"]["rows"]][:1] == ["001"]


def test_a_click_on_a_desk_row_selects_its_item(env, strip):
    _desk(env)
    seen = {}

    def click(app):
        notes = app.get_screen_notes()
        notes.select_path(str(env.root / "vault" / "projects/work/README.md"))
        app.side_key("preview", "desk_pick:1")
        seen["current"] = notes.current.relpath

    drive(click)
    assert seen["current"] == "projects/work/002-b.md"
    assert ("desk_pick", "click", "Preview") in used(strip)


def test_a_desk_is_marked_while_its_brief_is_unread_and_its_preview_reads_it(env, strip, scripts):
    _desk(env)
    (env.root / "vault" / "a").mkdir()
    (env.root / "vault" / "a" / "first.md").write_text("# first\n")  # palace starts here, not on the desk
    lines = {}

    def look(name):
        def act(app):
            tree = app.get_screen_notes().query_one("#notes", NotesTree)
            lines[name] = next(_line(node) for node in _walk(tree.root)
                               if isinstance(node.data, Note) and node.data.relpath == "projects/work/README.md")
        return act

    async def open_desk(app, pilot):
        app.get_screen_notes().select_path(str(env.root / "vault" / "projects/work/README.md"))
        await pilot.pause(0.3)

    drive(look("unread"), open_desk, look("read"))
    assert lines["unread"].rstrip().endswith("3◇")  # its 3 rows, until its preview shows them
    assert "◇" not in lines["read"]
    drive(look("again"))
    assert "◇" not in lines["again"]  # read stays read
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / f"{hill.go.this_host()}.jsonl").read_text().splitlines()]
    assert [(row["kind"], row["report"], row["how"]) for row in rows] == [("report-read", DESK_JSON["brief"], "desk")]
    assert rows[0]["rows"] == ["close:projects/work/001-a.md", "pierre:projects/work/002-b.md",
                               "candidate:projects/work/candidates.md"]
    # A new brief marks it again.
    _desk(env, desk=DESK_JSON | {"brief": "r-20261121T060000Z-b"})
    drive(look("new"))
    assert lines["new"].rstrip().endswith("3◇")


def _told(monkeypatch):
    """What palace's toasts said, with their severity."""
    told = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify",
                        lambda self, message, **kw: told.append((message, kw.get("severity", "information"))))
    return told


def _typed(line):
    return lambda app: app.run_command({"line": line})


ZOOM_HINT = ("Also z: zoom on the ticked projects", "information")


def test_a_command_with_a_key_names_it_three_times_at_most(env, monkeypatch):
    told = _told(monkeypatch)
    drive(*[_typed("zoom")] * 10)
    assert [t for t in told if t[0].startswith("Also")] == [ZOOM_HINT] * 3  # the 1st, 3rd and 10th


def test_the_key_taken_twice_ends_the_hint(env, monkeypatch):
    told = _told(monkeypatch)
    drive("z", "z", _typed("zoom"), _typed("zoom"), _typed("zoom"))
    assert ZOOM_HINT not in told


def test_the_hint_counts_survive_a_restart(env, monkeypatch):
    told = _told(monkeypatch)
    drive(_typed("zoom"))
    assert told.count(ZOOM_HINT) == 1
    drive(_typed("zoom"))
    assert told.count(ZOOM_HINT) == 1  # the 2nd long use, in a new palace
    drive(_typed("zoom"))
    assert told.count(ZOOM_HINT) == 2  # the 3rd


def test_a_click_with_a_key_names_it(env, monkeypatch):
    told = _told(monkeypatch)
    drive(lambda app: app.used("tick", "click", "List"))
    assert ("Also t: tick a project into the zoom", "information") in told


def test_hints_off_names_none(env, monkeypatch):
    told = _told(monkeypatch)
    (env.root / "palace").mkdir(exist_ok=True)
    (env.root / "palace" / "settings.json").write_text(json.dumps({"hints": False}))
    drive(_typed("zoom"), lambda app: app.used("tick", "click", "List"))
    assert not [t for t in told if t[0].startswith("Also")]


def test_a_key_logged_by_another_name_of_its_row_counts_as_the_key(env, monkeypatch):
    """`f` in the preview is logged as `full`, its binding in the list as `full_preview`: both are the key."""
    told = _told(monkeypatch)
    drive(lambda app: app.used("full", "key", "Preview"), lambda app: app.used("full", "key", "Preview"),
          _typed("full"))
    assert not [t for t in told if t[0].startswith("Also")]


def _ticks_vault(env, work_scan, monkeypatch, host="mac"):
    """Projects to tick (work/152): alpha and beta with an item each that
    waits on your go, homed here, zinc-desk and zinc-mcp, which count as
    one, and gamma, with no notes."""
    monkeypatch.setattr(hill.app, "this_host", lambda: host)
    vault = env.root / "vault"
    rows = []
    for project, name in (("alpha", "001-a-go"), ("beta", "002-b-go"), ("zinc-mcp", "003-z-go")):
        work = vault / project / "work"
        work.mkdir(parents=True)
        (work / f"{name}.md").write_text("---\nstatus: ready\nnext: the step\n---\n")
        rows.append({"path": f"{project}/work/{name}.md", "due": True,
                     "turn": {"who": "pierre", "why": "ready: waits for your go", "where": host}})
    (vault / "zinc-desk").mkdir()
    (vault / "zinc-desk" / "README.md").write_text("# zinc desk\n")
    (vault / "gamma").mkdir()
    work_scan.parent.mkdir()
    work_scan.write_text(json.dumps({"scanned": "2026-11-11T10:00:00Z", "host": host, "items": rows}))
    return vault


def _tick(*projects):
    def act(app):
        for project in projects:
            app.get_screen_notes().action_tick(project)
    return act


def _name_styles(seen, name):
    """Read each top-level project's name style and its marks' styles into
    `seen[name]`: {project: (name style, [mark styles])}."""
    def look(app):
        tree = app.get_screen_notes().query_one("#notes", NotesTree)
        styles = {}
        for node in tree.root.children:
            if not isinstance(node.data, hill.app.Folder):
                continue
            label, project = node.label, node.data.path
            start = label.plain.index(project + "/")
            spans = sorted(label.spans, key=lambda span: span.start)
            named = next(str(span.style) for span in spans if span.start == start)
            marks = [str(span.style) for span in spans if span.start > start
                     and set(hill.app.GLYPHS.values()) & set(label.plain[span.start:span.end])]
            styles[project] = (named, marks)
        seen[name] = styles
    return look


def test_with_a_project_ticked_the_others_names_go_dim_and_keep_their_marks(env, strip, work_scan, scripts,
                                                                            monkeypatch):
    _ticks_vault(env, work_scan, monkeypatch)
    seen = {}
    drive(_name_styles(seen, "none"), _tick("alpha"), _name_styles(seen, "alpha"),
          _tick("zinc-mcp"), _name_styles(seen, "group"))
    none, alpha, group = seen["none"], seen["alpha"], seen["group"]
    # None ticked: every project with notes reads bold, as before; gamma, empty, dim.
    assert {p: s for p, (s, _) in none.items()} == {"alpha": "bold", "beta": "bold", "gamma": "dim",
                                                    "projects": "bold", "zinc-desk": "bold", "zinc-mcp": "bold"}
    # alpha ticked: the others' names go dim; their marks keep their colours.
    assert {p: s for p, (s, _) in alpha.items()} == {"alpha": "bold", "beta": "dim", "gamma": "dim",
                                                     "projects": "dim", "zinc-desk": "dim", "zinc-mcp": "dim"}
    assert alpha["beta"][1] == none["beta"][1] and alpha["beta"][1] and "dim" not in alpha["beta"][1][0]
    # zinc-mcp ticked: zinc-desk, which counts as one with it, stands out too.
    assert {p for p, (s, _) in group.items() if s == "bold"} == {"alpha", "zinc-desk", "zinc-mcp"}


def test_a_tick_left_on_a_project_gone_sets_nothing_aside(env, strip, work_scan, scripts, monkeypatch):
    """The ticks are kept with the hill-ops instance: one on a project
    archived since counts as none."""
    _ticks_vault(env, work_scan, monkeypatch)
    seen = {}
    gone = lambda app: setattr(app.get_screen_notes(), "ticks", [["archived"]]) or app.get_screen_notes().rebuild()
    drive(gone, _name_styles(seen, "gone"), _go_line(seen))
    assert seen["gone"]["beta"][0] == "bold"
    assert seen["go-line"][0] == "go: 3 here (3 ready) · :go all"


def test_go_all_takes_only_the_ticked_projects_and_says_what_it_left(env, strip, work_scan, scripts, monkeypatch):
    _ticks_vault(env, work_scan, monkeypatch)
    seen = {}
    drive(_tick("alpha"), _go_line(seen), command("go all"))
    # The totals stay whole; :go all carries what it would take.
    assert seen["go-line"] == ("go: 3 here (3 ready) · :go all 1", True)
    assert strip.asked()[-1]["question"] == \
        "Give the go to 1 item in the ticked projects on mac? (2 more in the others) Ret yes, Esc no"
    heading = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[0]
    assert heading["id"] == ":go all" and "ticked" in _help_of(heading)


def test_go_all_gives_only_the_ticked_projects_items(env, strip, work_scan, scripts, monkeypatch):
    _ticks_vault(env, work_scan, monkeypatch)
    starts, with_pane = _pane(monkeypatch)
    claims = []
    monkeypatch.setattr(hill.app, "claim", lambda path, fields, still, message, homed_here=True:
                        claims.append(Path(path).name) or hill.go.Claimed("pushed"))
    drive(with_pane, _tick("zinc-mcp"), command("go all"), _answer(strip, "yes"), _settle)
    assert starts == ["003-z-go.md"] and claims == ["003-z-go.md"]


def test_go_all_with_nothing_in_the_ticked_projects_says_where_they_wait(env, strip, work_scan, scripts, monkeypatch):
    _ticks_vault(env, work_scan, monkeypatch)
    told, seen = [], {}
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(_tick("gamma"), _go_line(seen), command("go all"))
    assert seen["go-line"] == ("go: 3 here (3 ready)", True)  # :go all would take none
    assert told[-1] == "Nothing in the ticked projects waits on your go on mac, nor is a session parked there; " \
                       "3 in the others (untick them all, or :go one)"
    assert not strip.asked()
    heading = _items([p for m, p in strip.sent if m == "overview"][-1]["lines"])[0]
    assert "ticked" in _help_of(heading) and "Picking this line" not in _help_of(heading)


def test_a_project_in_the_zoom_for_its_session_unticked_takes_no_go(env, strip, work_scan, scripts, monkeypatch):
    vault = _ticks_vault(env, work_scan, monkeypatch)
    seen = {}
    drive(sessions({str(vault / "beta"): "idle"}), _tick("alpha"), _name_styles(seen, "look"), command("go all"))
    assert seen["look"]["beta"][0] == "dim"
    assert strip.asked()[-1]["question"].startswith("Give the go to 1 item in the ticked projects on mac?")


def test_go_all_resumes_only_the_ticked_projects_parked_sessions(env, strip, work_scan, scripts, monkeypatch):
    """N on :go all and "more in the others" count goes and resumes both."""
    vault = _ticks_vault(env, work_scan, monkeypatch)
    monkeypatch.setenv("HILL_INSTANCE", str(env.root / "instances" / "one"))
    parked = {}
    for project, name in (("alpha", "010-a-parked"), ("beta", "011-b-parked"), ("beta", "012-b-parked")):
        path = vault / project / "work" / f"{name}.md"
        path.write_text(f"---\nstatus: doing\nnext: the step\n---\n# {name}\n")
        parked[str(path)] = {"session": name, "cwd": str(path.parent.parent), "paused": time.time() - 600,
                             "written": True}
    claude.write_record(parked)
    monkeypatch.setattr(hill.app, "moved_on", lambda path: False)
    seen = {}
    drive(_tick("alpha"), _go_line(seen), command("go all"))
    assert seen["go-line"] == ("go: 3 here (3 ready) · 3 parked · :go all 2", True)
    assert strip.asked()[-1]["question"] == ("Give the go to 1 item and resume 1 parked in the ticked projects "
                                             "on mac? (4 more in the others) Ret yes, Esc no")


def test_go_all_with_a_project_ticked_and_nothing_waiting_anywhere_says_so_as_before(env, strip, work_scan, scripts,
                                                                                      monkeypatch):
    _ticks_vault(env, work_scan, monkeypatch)
    work_scan.write_text(json.dumps({"scanned": "2026-11-11T10:00:00Z", "host": "mac", "items": []}))
    told = []
    monkeypatch.setattr(hill.app.PalaceApp, "notify", lambda self, message, **kw: told.append(message))
    drive(_tick("alpha"), command("go all"))
    assert told[-1] == "No item homed on mac waits on your go, nor is a session parked on one doing"


CAPTURE = ("\x1b[1m\x1b[38;2;224;224;224mgarden/\x1b[0m  ---  status: doing  [[Elsewhere]] "
           + "x" * 150 + "\x1b[0m\n  second row\n")
"""A screen capture (hill-ops work/053, bed.look), its first row wider than palace's preview."""


def test_a_screen_capture_is_listed_and_previewed_as_the_screen_it_holds(env, strip):
    """hill-ops work/053, part 3: a `.ans` file is a note in the list,
    loaded with no fields or links, and the preview shows it as the screen
    it holds: its colours, each row whole on its line, not as Markdown."""
    from rich.text import Text
    capture = env.root / "vault" / "projects" / "work" / "053" / "look-start.ans"
    capture.parent.mkdir(parents=True)
    capture.write_text(CAPTURE)
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        screen = notes.query_one("#preview-screen")
        seen.update(note=notes.current.relpath, info=notes.note_info(notes.current),
                    screen_hidden=screen.has_class("-hidden"),
                    markdown_hidden=notes.query_one("#preview").has_class("-hidden"),
                    shown=screen.visual, width=screen.size.width, pane=notes.query_one("#preview-scroll").size.width,
                    scrolls=notes.query_one("#preview-scroll").show_horizontal_scrollbar)

    result = drive(lambda app: app.get_screen_notes().select_path(str(capture)), look)
    assert "look-start" in result["titles"]
    assert seen["note"] == "projects/work/053/look-start.ans"
    assert seen["info"]["screen"] is True and seen["info"]["status"] == "" and seen["info"]["links_to"] == []
    assert (seen["screen_hidden"], seen["markdown_hidden"]) == (False, True)
    shown = seen["shown"]
    assert shown.plain == Text.from_ansi(CAPTURE).plain and shown.spans  # its colours
    assert seen["width"] >= max(map(len, Text.from_ansi(CAPTURE).plain.split("\n"))) > seen["pane"]  # rows whole
    assert seen["scrolls"]  # and the preview scrolls sideways to them, with its bar


def away(minutes=11, heads=("h1", "o1"), live=True):
    """A restart pending from a live checkout (hill work/143), at these
    commits of hill and hill-ops, the newest activity in the window this
    many minutes ago (hill-ops work/053)."""
    def act(app):
        app.code.live = Path("/live") if live else None
        app.code.heads = lambda: heads
        app.pending = True
        at = time.time() - minutes * 60
        app.last_activity = lambda: at
    return act


def test_palace_restarts_onto_new_code_once_idle_after_a_notice(env, strip, monkeypatch):
    """hill-ops work/053, part 4: a restart pending, no key or click for
    Palace → Restart when idle after (10 minutes), palace says so on its top
    line and on its tab, then restarts, and tells the event log `by idle`."""
    monkeypatch.setattr(hill.app, "IDLE_NOTICE", 0)
    monkeypatch.setattr(hill.app, "CHECK_SECONDS", 3600)  # only the test checks, between its steps
    seen = {}
    look = lambda app: seen.setdefault("header", str(app.get_screen_notes().query_one("#header").render()))
    result = drive(away(), lambda app: app.check_idle_restart(), look, lambda app: app.check_idle_restart())
    assert "restarting onto new code" in seen["header"] and "any key keeps it" in seen["header"]
    assert ("tab.mark", {"tab": "app", "mark": "↻"}) in strip.sent
    assert not result["running"] and result["return_code"] == RESTART
    assert ("used", {"action": "restart", "by": "idle", "part": "List"}) in strip.sent
    assert json.loads((hill.app.state_home() / hill.app.IDLE_HELD).read_text()) == {"held": ["h1", "o1"], "did": "restarted"}


def test_activity_in_the_notice_keeps_palace_until_new_code(env, strip, monkeypatch):
    monkeypatch.setattr(hill.app, "IDLE_NOTICE", 0)
    monkeypatch.setattr(hill.app, "CHECK_SECONDS", 3600)  # only the test checks, between its steps
    check = lambda app: app.check_idle_restart()
    # A key in the window during the notice: no restart, and none again on the same commits.
    result = drive(away(), check, away(minutes=0), check, away(), check, check)
    assert result["running"] and "restarting onto" not in result["header"] and "restart pending" in result["header"]
    assert ("used", {"action": "restart_kept", "by": "idle", "part": "List"}) in strip.sent
    assert ("tab.mark", {"tab": "app", "mark": ""}) in strip.sent
    # The veto outlives palace: a new palace on the same commits waits too; new commits restart it.
    assert drive(away(), check, check)["running"]
    result = drive(away(heads=("h2", "o1")), check, check)
    assert not result["running"] and result["return_code"] == RESTART


def test_no_restart_when_idle_while_a_session_works_from_the_tree_or_set_to_never(env, strip, monkeypatch):
    monkeypatch.setattr(hill.app, "IDLE_NOTICE", 0)
    monkeypatch.setattr(hill.app, "CHECK_SECONDS", 3600)  # only the test checks, between its steps
    check = lambda app: app.check_idle_restart()
    working = lambda app: setattr(app, "sessions", {"/x": "answering"})
    assert drive(away(), working, check, check)["running"]
    assert drive(away(minutes=5), check, check)["running"]  # not yet 10 minutes
    assert drive(away(live=False), check, check)["running"]  # from the tree an uncommitted edit would restart it
    settings = Path(os.environ["PALACE_CONFIG_HOME"]) / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"restart": {"idle_after": 0}}))
    assert drive(away(minutes=600), check, check)["running"]


def hill_ops_changed(app):
    """A commit to hill-ops's own code since the hill-ops that runs
    started (hill-ops work/053), and no restart of palace's pending."""
    app.code.ops_changed = lambda: True
    app.pending = False


def test_a_change_to_hill_ops_restarts_it_all_once_idle_with_no_session_running(env, strip, monkeypatch):
    """hill-ops work/053: hill-ops's own code changed and no Claude session
    runs in palace (all parked, or none): the idle restart is `:restart all`,
    tried once per pair, apart from palace's own on the same pair."""
    monkeypatch.setattr(hill.app, "IDLE_NOTICE", 0)
    monkeypatch.setattr(hill.app, "CHECK_SECONDS", 3600)  # only the test checks, between its steps
    check = lambda app: app.check_idle_restart()
    nobody = lambda app: setattr(app, "sessions", {})
    result = drive(away(), hill_ops_changed, nobody, check, check)
    assert not result["running"] and result["return_code"] == RESTART_ALL
    assert json.loads((hill.app.state_home() / hill.app.IDLE_HELD).read_text()) == {"held": ["h1", "o1", "all"], "did": "restarted"}
    # Back on the same commits (a new hill-ops that fell back): no loop.
    assert drive(away(), hill_ops_changed, nobody, check, check)["running"]


def test_a_change_to_hill_ops_waits_while_a_session_runs(env, strip, monkeypatch):
    """An idle session's background task would die with hill-ops: with one
    running, only palace restarts, onto its own pending code; hill-ops waits."""
    monkeypatch.setattr(hill.app, "IDLE_NOTICE", 0)
    monkeypatch.setattr(hill.app, "CHECK_SECONDS", 3600)  # only the test checks, between its steps
    check = lambda app: app.check_idle_restart()
    idle = lambda app: setattr(app, "sessions", {"/x": "idle"})
    assert drive(away(), hill_ops_changed, idle, check, check)["running"]
    palace_too = lambda app: setattr(app, "pending", True)
    result = drive(away(), hill_ops_changed, palace_too, idle, check, check)
    assert not result["running"] and result["return_code"] == RESTART


@pytest.mark.parametrize("case, said", [
    ("none", "Claude's pane didn't start: its program never ran; select the item again, "
             "or :restart all if it keeps happening"),
    ("no pane", "Claude's pane didn't start: its program has no tmux pane; :restart all"),
    ("hello", "Claude's pane didn't start: hill-ops's strip reconnected meanwhile; select the item again"),
])
def test_a_pane_that_didnt_start_says_why_and_what_to_do(env, strip, case, said):
    """work_in gives up once the session's program hasn't said which pane it
    runs in; the error names why, from what its entry holds and whether the
    strip said hello meanwhile, and what to do (work/175). Its first words stay
    the kind's, so the audit counts it as before."""
    key = str(env.root / "vault" / "projects" / "garden.md")

    async def wait(app, pilot):
        await pilot.pause()
        if case == "no pane":  # after mount, which forgets an entry whose program has gone
            hill.claude._write_text(hill.claude.state_file(key), json.dumps({"key": key, "cwd": "/", "state": None}))
        if case == "hello":
            app.work_in(key, 1)  # one try left, after WORK_WAIT
            app.said_hello()
            await pilot.pause(hill.app.WORK_WAIT * 3)
        else:
            app.work_in(key, 0)
        await pilot.pause()

    drive(wait)
    assert [p["what"] for m, p in strip.sent if m == "error"] == [said]


def test_textual_lights_status_shades_read_on_every_background_they_are_drawn_on():
    """work/170: in textual-light each status's shade reads at 4.5:1 on the
    backgrounds its words are drawn on (the preview, the list, a focused pane,
    a chip), and at 3:1 on the list's blurred cursor; on the focused cursor
    line, dark blue, the mark takes its dark shade, at 3:1 there. Read from
    Textual's own theme, not written down."""
    from rich.color import Color as RichColor
    from textual.color import Color
    from textual.theme import BUILTIN_THEMES
    v = BUILTIN_THEMES["textual-light"].to_color_system().generate()
    surface, panel, fg = (Color.parse(v[key]) for key in ("surface", "panel", "foreground"))
    blurred = Color.parse(v["block-cursor-blurred-background"])
    words = {"background": Color.parse(v["background"]), "surface": surface, "panel": panel,
             "focused pane": surface.blend(fg, 0.05), "chip": surface.blend(fg, 0.12)}
    rich = lambda color: RichColor.parse(color.hex if isinstance(color, Color) else color)
    low = [(status, where, round(_contrast(rich(light), rich(bg)), 2))
           for status, (dark, light) in hill.app.MARKS.items() for where, bg in words.items()
           if _contrast(rich(light), rich(bg)) < 4.5]
    low += [(status, "blurred cursor", round(_contrast(rich(light), rich(panel.blend(blurred.with_alpha(1), blurred.a))), 2))
            for status, (dark, light) in hill.app.MARKS.items()
            if _contrast(rich(light), rich(panel.blend(blurred.with_alpha(1), blurred.a))) < 3]
    low += [(status, "focused cursor", round(_contrast(rich(dark), rich(v["block-cursor-background"])), 2))
            for status, (dark, light) in hill.app.MARKS.items()
            if _contrast(rich(dark), rich(v["block-cursor-background"])) < 3]
    assert low == []


def test_on_the_focused_cursor_line_a_mark_takes_its_dark_shade_in_a_light_theme(env, strip):
    """work/170, as Pierre ruled: the list's cursor line is dark blue while the
    list has the focus, so there a mark takes its dark-theme shade; elsewhere,
    and on the cursor of a list without the focus, its light one."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir()
    (work / "001-wait.md").write_text("---\nstatus: waiting\n---\n# wait\n")
    (work / "002-other.md").write_text("---\nstatus: waiting\n---\n# other\n")
    dark, light = hill.app.MARKS["waiting"]
    glyph = hill.app.GLYPHS["waiting"]
    seen = {}

    def colour(app, tree, node):
        text = tree.render_label(node, Style(), Style())
        style = text.get_style_at_offset(app.console, text.plain.index(glyph))
        return style.color.triplet.hex if style.color else None

    async def look(app, pilot):
        app.theme = "textual-light"
        notes = app.get_screen_notes()
        notes.select_path(str(work / "001-wait.md"))
        await pilot.pause()
        tree = notes.query_one("#notes", NotesTree)
        tree.focus()
        await pilot.pause()
        other = next(node for node in _walk(tree.root) if getattr(node.data, "relpath", "").endswith("002-other.md"))
        seen["cursor"], seen["other"] = colour(app, tree, tree.cursor_node), colour(app, tree, other)
        app.set_focus(None)
        await pilot.pause()
        seen["blurred"] = colour(app, tree, tree.cursor_node)

    drive(look)
    assert seen == {"cursor": dark, "other": light, "blurred": light}


def test_replica_marks_written_from_two_threads_at_once_both_land(state_home):
    """work/171: the two groups' heading picks write replica.json from worker
    threads; written at once, each mark lands and the file stays whole."""
    state_home.mkdir(parents=True, exist_ok=True)
    (state_home / "replica.json").write_text(json.dumps({"read": "r-0", "digest": "r-0-d"}))
    for n in range(30):
        threads = [threading.Thread(target=hill.app._write_replica_read, kwargs={"read": f"r-{n}"}),
                   threading.Thread(target=hill.app._write_replica_read, kwargs={"digest": f"r-{n}-d"})]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert json.loads((state_home / "replica.json").read_text()) == {"read": f"r-{n}", "digest": f"r-{n}-d"}, n


# -- a click rules a timed Decide (work/179) --

TIMED_DECIDE = "- [ ] Decide: (auto-pick at 2026-12-02T03:09Z: keep it) Keep the old path?"


def _decide_vault(env, monkeypatch, *extra, status="waiting", meta=""):
    """An item with an untimed Decide, a timed one and a mention of one in
    its Notes, and `rule` recorded rather than run on git."""
    work = env.root / "vault" / "projects" / "work"
    work.mkdir(exist_ok=True)
    (work / "001-decide.md").write_text(
        f"---\nstatus: {status}\nsince: 2026-11-30\n{meta}---\n# 001-decide\n\n## Goal\nx\n\n## Before\n"
        f"- [ ] Decide: which way?\n{TIMED_DECIDE}\n" + "".join(line + "\n" for line in extra)
        + f"\n## Notes\n- the form: `{TIMED_DECIDE}`\n\n## Done when\n- y\n")
    ruled = []

    def fake_rule(path, instant, option, day, message, homed_here=True):
        ruled.append((Path(path).name, instant, option, day, message, homed_here))
        return hill.go.Claimed("pushed")

    monkeypatch.setattr(hill.app, "rule", fake_rule)
    return work, ruled


def _decide_seen(env, *acts):
    seen = {}

    def look(app):
        notes = app.get_screen_notes()
        notes.select_path(str(env.root / "vault" / "projects/work/001-decide.md"))
        seen["info"] = notes.note_info(notes.current)
        seen["shown"] = str(notes.query_one("#preview-decide").render())
        seen["hidden"] = notes.query_one("#preview-decide").has_class("-hidden")

    drive(look, *acts)
    return seen


def test_a_timed_decide_shows_in_the_preview_with_a_click_that_rules_it(env, strip, monkeypatch):
    _decide_vault(env, monkeypatch)
    seen = _decide_seen(env)
    assert seen["info"]["decide"] == [{"instant": "2026-12-02T03:09Z", "option": "keep it",
                                       "question": "Keep the old path?"}]  # the untimed one, and Notes', aren't
    assert not seen["hidden"] and "rule: keep it" in seen["shown"] and "Keep the old path?" in seen["shown"]


@pytest.mark.parametrize("status, meta", [("done", ""), ("dropped", ""), ("ready", "loop: x\n")])
def test_no_click_rules_a_closed_or_loop_items_timed_decide(env, strip, monkeypatch, status, meta):
    """A loop item's asks are its driver's, which fires its run only on its
    own tick (179's Decide)."""
    _decide_vault(env, monkeypatch, status=status, meta=meta)
    seen = _decide_seen(env)
    assert "decide" not in seen["info"] and seen["hidden"]


def _rule_click(env):
    def act(app):
        app.get_screen_notes().select_path(str(env.root / "vault" / "projects/work/001-decide.md"))
        app.side_key("preview", "decide_pick:0")
    return act


def _answer(strip, value):
    return lambda app: app.client.handlers["answer"]({"id": strip.asked()[-1]["id"], "value": value})


def test_a_click_on_a_timed_decide_asks_then_rules_it_with_its_option(env, strip, monkeypatch):
    work, ruled = _decide_vault(env, monkeypatch)
    monkeypatch.setattr(hill.app, "this_host", lambda: "mac")
    drive(_rule_click(env), _answer(strip, None), _settle)
    assert strip.asked()[-1]["question"] == "Rule 001-decide's timed Decide now with “keep it”? Ret yes, Esc no"
    assert ruled == []  # Esc: nothing
    drive(_rule_click(env), _answer(strip, "yes"), _settle)
    assert ruled == [("001-decide.md", "2026-12-02T03:09Z", "keep it", date.today(),
                      "001-decide: Decided keep it, by click in mac's palace (work/179)", True)]
    assert ("decide_pick", "click", "Preview") in used(strip)


def test_a_timed_decide_ruled_meanwhile_is_said_and_left(env, strip, monkeypatch):
    work, ruled = _decide_vault(env, monkeypatch)
    ticked = lambda app: (work / "001-decide.md").write_text(
        (work / "001-decide.md").read_text().replace(TIMED_DECIDE, "- [x] Auto-picked 2026-12-02T03:09Z: keep it "
                                                                   "(no answer in 12 h). Keep the old path?", 1))
    drive(_rule_click(env), ticked, _answer(strip, "yes"), _settle)
    assert ruled == []


def test_with_a_live_session_on_the_item_the_ruling_is_typed_there(env, strip, monkeypatch):
    work, ruled = _decide_vault(env, monkeypatch)
    tmux = []
    monkeypatch.setattr(hill.app.PalaceApp, "tmux", lambda self, *args: tmux.append(args) or "")
    key = str(work / "001-decide.md")
    drive(sessions({key: "idle"}, pane="%7"), _rule_click(env), _answer(strip, "yes"), _settle)
    typed = [args for args in tmux if args[:4] == ("send-keys", "-t", "%7", "-l")]
    assert ruled == [] and len(typed) == 1
    words = typed[0][4]
    assert words.startswith("Rule the timed Decide (auto-pick at 2026-12-02T03:09Z: keep it) in Before")
    assert f'- [x] Decided {date.today()}: keep it (Pierre: "by click in palace"; recommended: keep it)' in words
    assert ("send-keys", "-t", "%7", "Enter") in tmux
    # Busy, or asking you something: nothing typed, nothing written.
    for state in ("answering", "asks"):
        tmux.clear()
        drive(sessions({key: state}, pane="%7"), _rule_click(env), _answer(strip, "yes"), _settle)
        assert ruled == [] and not [args for args in tmux if args[0] == "send-keys"]


def test_a_session_palace_didnt_start_holds_the_item_and_nothing_is_ruled(env, strip, monkeypatch):
    work, ruled = _decide_vault(env, monkeypatch)
    monkeypatch.setattr(hill.app.PalaceApp, "held_by", lambda self, note: {"id": "d786e806-1", "status": "idle"})
    drive(_rule_click(env), _answer(strip, "yes"), _settle)
    assert ruled == []


# -- a go asked from outside palace's screen (work/186) --

def _ask(item, by="parker:phone", ids=None):
    """Write a request for `item`'s go into palace's state folder, as a
    caller outside palace does, and let palace read it (its 1 s tick)."""
    async def act(app, pilot):
        await app.workers.wait_for_complete()  # the list's first read of the scan and git (git_read)
        await pilot.pause()
        rid = hill.asked.ask(item, by)
        if ids is not None:
            ids.append(rid)
        app.check_claude()
    return act


def _answers():
    """Each request's last answer, by the item it named."""
    folder = hill.asked.asked_dir()
    return {(got := json.loads(p.read_text())).get("item"): got for p in folder.glob("*.answer")} \
        if folder.is_dir() else {}


def test_a_go_asked_from_outside_starts_its_session_as_go_item_does_and_asks_nothing(env, strip, work_scan, scripts,
                                                                                    monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    messages = []
    fake = hill.app.claim
    monkeypatch.setattr(hill.app, "claim", lambda path, fields, still_waits, message, homed_here=True:
                        messages.append(message) or fake(path, fields, still_waits, message, homed_here))
    starts, with_pane = _pane(monkeypatch)
    overview = lambda app: app.client.handlers["command"]({"line": "select projects 003",
                                                            "overview": "projects/work/003-mac-due.md"})
    key = str(work / "001-mac-go.md")
    seen = []
    drive(with_pane, overview, _ask("projects/work/001-mac-go.md"), _settle,
          lambda app: seen.append(dict(_answers()["projects/work/001-mac-go.md"])),
          lambda app: app.take_requests({key: {"state": "idle", "cwd": key, "session": "abc-123",
                                               "at": time.time() + 1}}))
    assert (seen[0]["state"], seen[0]["how"], seen[0]["key"]) == ("taken", "session", key)  # a pane, no session yet
    assert strip.asked() == []  # no question, though the Overview is on another item: nobody may be at the screen
    assert claims == [("001-mac-go.md", {"status": "doing", "since": date.today()}, True, True)]
    assert starts == ["001-mac-go.md"]
    assert messages == ["001-mac-go: go asked by parker:phone from mac's palace (doing, its session starts)"]
    got = _answers()["projects/work/001-mac-go.md"]
    assert (got["state"], got["how"], got["key"], got["session"]) == ("given", "session", key, "abc-123")
    rows = [json.loads(line) for line in (env.root / "vault" / "goes" / "mac.jsonl").read_text().splitlines()]
    assert [(r["item"], r["kind"], r.get("by")) for r in rows] == [("projects/work/001-mac-go.md", "single",
                                                                     "parker:phone")]


def test_a_go_asked_on_the_runners_machine_writes_go_for_the_runner_and_says_so(env, strip, work_scan, scripts,
                                                                                monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "server")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, _ask(str(env.root / "vault" / "projects" / "work" / "002-server-go.md")), _settle)
    assert claims == [("002-server-go.md", {"go": date.today()}, True, True)] and starts == []
    got = _answers()[str(env.root / "vault" / "projects" / "work" / "002-server-go.md")]
    assert (got["state"], got["how"]) == ("given", "runner") and "key" not in got


def test_a_go_asked_names_the_session_once_its_hook_does(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    key = str(work / "001-mac-go.md")
    hook_names_it = lambda app: app.take_requests({key: {"state": "answering", "cwd": key, "session": "abc-123",
                                                         "at": time.time() + 1}})
    seen = []
    drive(with_pane, _ask("projects/work/001-mac-go.md"), _settle,
          lambda app: app.take_requests({key: {"state": "answering", "cwd": key}}),  # not named yet
          lambda app: seen.append(dict(_answers()["projects/work/001-mac-go.md"])), hook_names_it)
    assert seen[0]["state"] == "taken" and "session" not in seen[0]
    got = _answers()["projects/work/001-mac-go.md"]
    assert (got["state"], got["how"], got["session"]) == ("given", "session", "abc-123")


def _refusals(env, work, monkeypatch, strip):
    return {
        "doing": (lambda: (work / "005-doing.md").write_text("---\nstatus: doing\n---\n"),
                  "projects/work/005-doing.md", "doesn't wait on your go"),
        "missing": (lambda: None, "projects/work/099-none.md", "palace's folder has no such item"),
        "mirror": (lambda: monkeypatch.setattr(hill.app, "read_mirrors", lambda: {work.parent: "server"}),
                   "projects/work/001-mac-go.md", "is a mirror's"),
        "held": (lambda: monkeypatch.setattr(PalaceApp, "held_by", lambda self, note: {"id": "s1234567-desk", "pid": 1}),
                 "projects/work/001-mac-go.md", "no go given"),
        "taken": (lambda: monkeypatch.setattr(hill.app, "claim", lambda *a, **k: hill.go.Claimed("taken")),
                  "projects/work/001-mac-go.md", "the other machine gave its go first"),
        "unpushable": (lambda: monkeypatch.setattr(hill.app, "claim",
                                                   lambda *a, **k: hill.go.Claimed("refused", "behind origin")),
                       "projects/work/001-mac-go.md", "can't be pushed (behind origin)"),
    }


@pytest.mark.parametrize("case", ["doing", "missing", "mirror", "held", "taken", "unpushable"])
def test_a_go_asked_that_palace_wont_give_is_answered_refused_with_why(env, strip, work_scan, scripts, monkeypatch,
                                                                       case):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    setup, item, why = _refusals(env, work, monkeypatch, strip)[case]
    setup()
    drive(with_pane, _ask(item), _settle)
    got = _answers()[item]
    assert got["state"] == "refused" and why in got["why"], got
    assert starts == []


def test_a_go_asked_without_claudes_pane_is_refused(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    _pane(monkeypatch)
    drive(lambda app: setattr(app, "sides", None), _ask("projects/work/001-mac-go.md"), _settle)
    got = _answers()["projects/work/001-mac-go.md"]
    assert got["state"] == "refused" and "needs Claude's pane" in got["why"] and claims == []


def test_a_go_asked_on_an_item_the_list_hides_is_refused_as_g_g_is(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, command("status running"), _ask("projects/work/001-mac-go.md"), _settle)
    got = _answers()["projects/work/001-mac-go.md"]
    assert got["state"] == "refused" and "the list hides it" in got["why"] and claims == []


def test_a_go_asked_whose_claim_fails_is_answered_failed(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(hill.app, "claim", broken)
    drive(with_pane, _ask("projects/work/001-mac-go.md"), _settle)
    got = _answers()["projects/work/001-mac-go.md"]
    assert got["state"] == "failed" and "disk full" in got["why"]


def test_a_go_asked_still_queued_when_palace_quits_is_refused(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    drive(with_pane, _ask("projects/work/001-mac-go.md"), _ask("projects/work/003-mac-due.md"), _settle)
    assert starts == ["001-mac-go.md"]  # the second waits for the first to answer
    answers = _answers()
    first = answers["projects/work/001-mac-go.md"]
    assert first["state"] == "failed" and "palace quit before 001-mac-go's session said it started" in first["why"]
    got = answers["projects/work/003-mac-due.md"]
    assert got["state"] == "refused" and "palace quit" in got["why"]


def test_a_go_asked_twice_for_one_item_gives_one_go(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    ids = []

    async def twice_in_one_tick(app, pilot):  # a double tap: both wait when palace reads the folder
        await app.workers.wait_for_complete()
        await pilot.pause()
        ids.extend(hill.asked.ask("projects/work/003-mac-due.md", "parker:phone") for _ in range(2))
        app.check_claude()

    drive(with_pane, twice_in_one_tick, _settle)
    assert [c[0] for c in claims] == ["003-mac-due.md"] and starts == ["003-mac-due.md"]
    first, second = (hill.asked.read_answer(rid) for rid in ids)
    assert first["how"] == "session"
    assert second["state"] == "refused" and "already" in second["why"]


def test_a_go_asked_whose_session_never_names_itself_is_answered_failed(env, strip, work_scan, scripts, monkeypatch):
    """A pane can open and end with no session in it (known-issues
    go-pane-ended-before-start): the answer stays taken until the session's
    first hook names it, and says failed once ASKED_START passes."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    seen = []
    later = lambda app: app.asked_started.update({k: (rid, 0.0) for k, (rid, _) in app.asked_started.items()})
    drive(with_pane, _ask("projects/work/001-mac-go.md"), _settle,
          lambda app: app.take_requests({}), lambda app: seen.append(dict(_answers()["projects/work/001-mac-go.md"])),
          later, lambda app: app.take_requests({}))
    assert seen[0]["state"] == "taken"
    got = _answers()["projects/work/001-mac-go.md"]
    assert got["state"] == "failed" and "didn't start within 60 s" in got["why"] and got["key"] == str(work / "001-mac-go.md")


def test_a_go_asked_isnt_given_by_the_session_an_items_last_one_left_behind(env, strip, work_scan, scripts,
                                                                           monkeypatch):
    """The hook keeps an ended session's id in its state (SessionEnd sets
    state None): an item with history holds one before its new pane opens.
    Only a live state written since the start names the new session."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    key = str(work / "001-mac-go.md")
    old = {key: {"state": None, "ended": "other", "cwd": key, "session": "old-one", "at": 1.0}}
    stale_live = {key: {"state": "idle", "cwd": key, "session": "old-one", "at": 1.0}}
    seen = []
    drive(with_pane, _ask("projects/work/001-mac-go.md"), _settle,
          lambda app: app.take_requests(old), lambda app: app.take_requests(stale_live),
          lambda app: seen.append(_answers()["projects/work/001-mac-go.md"]["state"]))
    assert seen == ["taken"]


def test_a_request_waits_in_the_folder_until_the_list_has_read_the_scan(env, strip, work_scan, scripts, monkeypatch):
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    starts, with_pane = _pane(monkeypatch)
    seen = []

    def unread(app):
        app.get_screen_notes().git_read = False

    def look(app):
        seen.append(sorted(p.suffix for p in hill.asked.asked_dir().iterdir()))

    def read(app):
        app.get_screen_notes().git_read = True
        app.check_claude()

    drive(with_pane, unread, _ask("projects/work/001-mac-go.md"), look, read, _settle)
    assert seen == [[".json"]]  # left where it was, unanswered
    assert [c[0] for c in claims] == ["001-mac-go.md"]


def test_a_session_a_go_asked_started_is_answered_by_the_palace_after_a_restart(env, strip, work_scan, scripts,
                                                                               monkeypatch):
    """palace restarted alone, its sessions run on: the next palace takes up
    the answers still taken with a session's key, and names the session."""
    work, claims = _go_vault(env, work_scan, monkeypatch, "mac")
    _pane(monkeypatch)
    key = str(work / "001-mac-go.md")
    hill.asked.answer("r-restart", "taken", item="projects/work/001-mac-go.md", how="session", key=key)
    drive(lambda app: app.take_requests({key: {"state": "answering", "cwd": key, "session": "s-9",
                                                "at": time.time() + 1}}))
    got = hill.asked.read_answer("r-restart")
    assert (got["state"], got["session"]) == ("given", "s-9")
