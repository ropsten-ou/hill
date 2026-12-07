"""palace's side pane on its own: the preview, joined to a socket of the
test's own, as palace's would be."""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

import pytest
from textual import events

import hill_client
from keyline import Keyline
from hill.restart import RESTART
from hill.side import PreviewApp, Sides, action_name


@pytest.fixture
def socket():
    folder = Path(tempfile.mkdtemp(prefix="ps", dir="/tmp"))  # socket paths must be short
    yield folder / "s.sock"
    shutil.rmtree(folder)


async def until(condition, what="condition"):
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def run_side(app_class, socket, script, size=(60, 24)):
    """Run a side pane joined to a Sides of the test's own; `script(app,
    pilot, sides, said)` drives it, `said` holding what the pane told palace."""
    async def go():
        said = []
        sides = Sides(socket, lambda role, method, params: said.append((role, method, params)), lambda: None)
        await sides.start()
        app = app_class(str(socket))
        try:
            async with app.run_test(size=size) as pilot:
                await until(lambda: sides.joined, "the pane joined")
                return await script(app, pilot, sides, said)
        finally:
            await sides.stop()

    return asyncio.run(go())


NOTE = {"title": "garden", "where": "", "modified": "01 Oct 2026 10:00", "tags": ["project"], "links_to": ["Projects"],
        "linked_from": [], "body": "# garden\n\nListed in [[Projects]].\n", "path": "/v/projects/garden.md", "cwd": "/v/projects"}


def test_the_preview_shows_the_note_palace_selects_and_passes_its_keys_back(socket):
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE)
        await until(lambda: "Listed in" in app.query_one("#preview").source, "the note")
        title = str(app.query_one("#preview-title").render())
        await pilot.press("e", "f", "p", "comma", "tab")
        await until(lambda: len([s for s in said if s[1] == "key"]) == 5, "the keys")
        return title, [p["action"] for _, method, p in said if method == "key"], sides.pane("preview")

    title, keys, pane = run_side(PreviewApp, socket, script)
    assert title.startswith("garden") and "#project" in title and "links to Projects" in title
    assert keys == ["edit", "full", "toggle_preview", "settings", "next_pane"]


def test_the_previews_own_keys_are_told_to_palace_by_name_for_hills_log(socket):
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE | {"body": "# garden\n\n" + "line\n\n" * 60})
        await until(lambda: "line" in app.query_one("#preview").source, "the note")
        scroll = app.query_one("#preview-scroll")
        await until(lambda: scroll.max_scroll_y > 2, "the note laid out")  # a scroll that can't isn't a use
        scroll.focus()
        await pilot.press("down", "down", "e")
        await until(lambda: len([s for s in said if s[1] in ("key", "used")]) >= 3, "the keys")
        return [p["action"] for _, method, p in said if method == "used"]

    # e goes to palace as a key, which palace tells hill-ops of itself.
    assert run_side(PreviewApp, socket, script) == ["scroll_down", "scroll_down"]


def test_a_click_on_a_link_in_the_preview_is_told_to_palace_as_a_click(socket):
    # hill-ops work/057: a chip or link's action (a style's @click) said nothing of
    # how it came, and palace logged it as a key.
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE | {"body": "[beds](beds.md) and more words\n"})
        await until(lambda: "beds" in app.query_one("#preview").source, "the note")
        await pilot.pause()
        await pilot.click(app.query_one("#preview MarkdownParagraph"), offset=(1, 0))
        await until(lambda: any(m == "used" for _, m, _ in said), "the click told")
        return [(p["action"], p.get("by")) for _, m, p in said if m == "used"]

    assert run_side(PreviewApp, socket, script) == [("link", "click")]


def test_a_click_on_the_previews_text_off_any_link_is_told_to_palace_as_hitting_nothing(socket):
    # hill-ops work/057: a click that hit nothing, with the kind of thing under it.
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE | {"body": "Some words with no link at all, and more words\n"})
        await until(lambda: "Some words" in app.query_one("#preview").source, "the note")
        await pilot.pause()
        await pilot.click(app.query_one("#preview MarkdownParagraph"), offset=(3, 0))
        await until(lambda: any(m == "used" for _, m, _ in said), "the click told")
        return [p for _, m, p in said if m == "used"]

    assert run_side(PreviewApp, socket, script) == [{"action": "nothing", "by": "click", "on": "text"}]


def test_the_previews_wheel_is_told_to_palace_for_hills_log(socket):
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE | {"body": "# garden\n\n" + "line\n\n" * 60})
        await until(lambda: "line" in app.query_one("#preview").source, "the note")
        for kind in (events.MouseScrollDown, events.MouseScrollUp):  # as the terminal's driver posts them
            app.post_message(kind(None, 4, 4, 0, 0, 0, False, False, False, screen_x=4, screen_y=4))
        await until(lambda: len([s for s in said if s[1] == "used"]) >= 2, "the wheel")
        return [(p["action"], p["by"]) for _, method, p in said if method == "used"]

    assert run_side(PreviewApp, socket, script) == [("scroll_down", "wheel"), ("scroll_up", "wheel")]


def test_an_action_is_told_by_its_name_and_numbers_only():
    assert action_name("toggle_map") == "toggle_map"
    assert action_name("app.settings") == "settings"
    assert action_name("move(-7)") == "move(-7)"
    assert action_name("key('edit')") == "key"
    assert action_name("rename('Secret plans')") == "rename"
    assert action_name(("app", "move", (1, True))) == "move"


def test_the_preview_shows_a_note_longer_than_asyncios_line_limit(socket, monkeypatch):
    # A note's line is far past 64 KiB, asyncio's default (work item 067);
    # one past the pane's own limit is skipped, and it goes on reading.
    monkeypatch.setattr("hill.side.LINE_LIMIT", 2**18)
    long = NOTE | {"body": "# garden\n\n" + "Listed in [[Projects]].\n\n" * 8000}
    longer = NOTE | {"body": "x" * (2**18 + 2**16)}  # what follows the cut is under the limit

    async def script(app, pilot, sides, said):
        sides.send("note", **long)
        await until(lambda: app.query_one("#preview").source.count("Listed in") == 8000, "the long note")
        sides.send("note", **longer)
        await until(lambda: any(method == "error" for _, method, _ in said), "the error")
        sides.send("note", **NOTE)
        await until(lambda: app.query_one("#preview").source == NOTE["body"], "the next note")
        return [p["what"] for _, method, p in said if method == "error"], app.is_running

    assert run_side(PreviewApp, socket, script) == (["the preview was sent a message too long to read"], True)


def background(app):
    return app.screen.background_colors[1].hex


def test_a_side_pane_takes_the_focus_as_the_mouse_moves_over_it_and_shows_it(socket, monkeypatch):
    hill_says = []
    monkeypatch.setattr(hill_client, "_take", lambda pane, when, at=None: (hill_says.pop(0), False))
    monkeypatch.setattr(hill_client.Hover, "RETRY", 0)

    async def script(app, pilot, sides, said):
        line = app.query_one(Keyline)
        seen = [(background(app), line.has_class("-active"))]
        app.post_message(events.AppBlur())  # the focus went to another pane
        await pilot.pause()
        seen.append((background(app), line.has_class("-active")))
        hill_says.extend([False, True])
        await pilot.hover("#preview-scroll", offset=(5, 5))  # rests here: the focus left from under it
        await pilot.hover("#preview-scroll", offset=(5, 9))  # hill-ops says no: its strip has the focus
        seen.append(app.app_focus)
        await pilot.hover("#preview-scroll", offset=(5, 12))
        await pilot.pause()
        seen.append((background(app), line.has_class("-active"), app.focused.id))
        return seen

    seen = run_side(PreviewApp, socket, script)
    assert seen == [("#272727", True), ("#121212", False), False, ("#272727", True, "preview-scroll")]


def test_a_move_handled_late_never_takes_the_focus_and_is_logged(socket, monkeypatch):
    asked = []
    # hill-ops says no: a move made later took the focus elsewhere.
    monkeypatch.setattr(hill_client, "_take", lambda pane, when, at=None: asked.append(when) or (False, True))

    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE)
        await until(lambda: app.shown is not None, "the note")
        app.post_message(events.AppBlur())
        await pilot.pause()
        await pilot.hover("#preview-scroll", offset=(5, 5))  # rests here: the focus left from under it
        # A move read from the terminal 5 s ago, handled only now: Textual
        # hands on a copy of it, stamped as it's made.
        late = events.MouseMove(None, 5, 12, 0, 0, 0, False, False, False, screen_x=5, screen_y=12)
        late.time -= 5.0
        app.post_message(late)
        await pilot.pause()
        return app.app_focus, late.time

    focused, made = run_side(PreviewApp, socket, script)
    assert focused is False
    assert len(asked) == 1 and abs(asked[0] - made) < 0.01  # the move's own time, not now
    log = (Path(os.environ["PALACE_STATE_HOME"]) / "focus.log").read_text()
    assert "late move" in log and NOTE["path"] in log


def test_a_side_pane_puts_the_focus_only_where_it_has_it(socket):
    async def script(app, pilot, sides, said):
        app.post_message(events.AppBlur())
        await pilot.pause()
        app.put_focus(app.query_one("#preview-scroll"))  # such as Claude asking before a tool
        await pilot.pause()
        seen = [app.focused, background(app)]
        app.post_message(events.AppFocus())
        await pilot.pause()
        return [*seen, app.focused.id, background(app)]

    assert run_side(PreviewApp, socket, script) == [None, "#121212", "preview-scroll", "#272727"]


async def drag(pilot, selector, start, end):
    """Select with the mouse in `selector`, from one offset to another."""
    await pilot.mouse_down(selector, offset=start)
    await pilot.hover(selector, offset=end)
    await pilot.mouse_up(selector, offset=end)
    await pilot.pause()


def test_text_selected_with_the_mouse_goes_to_the_clipboard(socket):
    async def preview(app, pilot, sides, said):
        sides.send("note", **NOTE)
        await until(lambda: "Listed in" in app.query_one("#preview").source, "the note")
        await drag(pilot, "#preview", (0, 0), (30, 6))
        return app._clipboard

    assert "Listed in" in run_side(PreviewApp, socket, preview)


def changed_code(app):
    """The pane's code changed, as its look every few seconds would find."""
    app.code.files = {Path("/nonexistent/side.py"): 0.0}
    app.check_code()


def test_a_side_pane_with_a_restart_pending_says_so_and_restarts_when_palace_asks(socket):
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE)
        await until(lambda: "Listed in" in app.query_one("#preview").source, "the note")
        changed_code(app)
        title = str(app.query_one("#preview-title").render())
        sides.send("restart")
        await until(lambda: app.return_code is not None, "the pane restarting")
        return title, [method for _, method, _ in said], app.return_code

    title, said, status = run_side(PreviewApp, socket, script)
    assert title.splitlines()[0] == "garden  01 Oct 2026 10:00  :restart pending "
    assert "pending" in said and status == RESTART


def test_a_click_on_restart_pending_asks_palace_to_restart(socket):
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE)
        await until(lambda: "Listed in" in app.query_one("#preview").source, "the note")
        changed_code(app)
        title = app.query_one("#preview-title")
        at = str(title.render()).index(":restart pending")
        await pilot.click(title, offset=(1 + at + 3, 0))  # its left padding, then into the words
        await until(lambda: any(method == "restart" for _, method, _ in said), "the pane asking palace")
        return app.is_running

    assert run_side(PreviewApp, socket, script)  # palace restarts it, as for :restart


def test_a_side_pane_waits_for_palace_to_come_back_once_it_restarts(socket):
    async def script(app, pilot, sides, said):
        sides.send("restarting")
        await until(lambda: app.rejoin, "palace saying it restarts")
        await sides.stop()
        back = Sides(socket, lambda role, method, params: said.append((role, method, params)), lambda: None)
        await back.start()
        try:
            await until(lambda: back.joined, "the pane joined again")
            return app.is_running
        finally:
            await back.stop()

    assert run_side(PreviewApp, socket, script)




JOB = {"name": "server:systemd:w.timer", "detail": "inactive, result failed", "state": "inactive, result failed",
       "lines": [f"11-11 00:35:{i:02d} w.sh[12]: line {i}" for i in range(20)], "can_start": True}


def test_a_dead_jobs_start_again_sits_above_its_lines_and_a_click_tells_palace(socket):
    """work/122: the view tops the preview's scroll, *start again* above
    the journal's 20 lines, so a short pane still shows it; its click is
    palace's `job_start`."""
    async def script(app, pilot, sides, said):
        sides.send("note", **NOTE, job=JOB)
        await until(lambda: "line 19" in str(app.query_one("#preview-job").render()), "the job")
        view = app.query_one("#preview-job")
        rows = str(view.render()).splitlines()
        at = next(i for i, row in enumerate(rows) if "start again" in row)
        await pilot.click(view, offset=(rows[at].index("start again") + 2, at))
        await until(lambda: any(m == "key" for _, m, _ in said), "the click told")
        shown = (rows, not view.has_class("-hidden"))
        sides.send("note", **NOTE)
        await until(lambda: app.query_one("#preview-job").has_class("-hidden"), "the job gone with the note's")
        return shown, [p for _, m, p in said if m == "key"]

    (rows, shown), keys = run_side(PreviewApp, socket, script, size=(60, 16))
    assert shown and rows[0].startswith("🤍 server:systemd:w.timer")
    assert [i for i, row in enumerate(rows) if "start again" in row] == [1]
    assert rows[-1].endswith("line 19")
    assert keys == [{"action": "job_start"}]


def test_desk_text_draws_each_kinds_mark_and_a_click_per_row():
    from hill.side import desk_text
    assert desk_text(None).plain == "" and desk_text({"rows": [], "log": []}).plain == ""
    rows = [{"kind": kind, "name": f"{n:03}", "why": kind} for n, kind in
            enumerate(["first", "close", "stalled", "pierre", "speedup", "candidate", "odd"])]
    text = desk_text({"when": "07:00", "rows": rows, "log": []}, lambda n: f"app.desk_pick({n})")
    lines = text.plain.splitlines()
    assert lines[0] == "◇ desk 07:00"
    assert [line.split()[0] for line in lines[1:]] == ["★", "◎", "⏸", "⏳", "⇡", "✚", "·"]
    clicks = {span.style.meta.get("@click") for span in text.spans if hasattr(span.style, "meta") and span.style.meta}
    assert clicks == {f"app.desk_pick({n})" for n in range(7)}
    many = desk_text({"when": "", "rows": rows * 3, "log": []})
    assert many.plain.splitlines()[-1].strip() == f"+{21 - 12} more"


def test_decide_text_draws_a_rule_chip_per_timed_decide_and_its_click():
    """work/179: *rule: <option>* on a chip, its click `pick(n)`, then when
    it's picked and the question, clipped to the pane."""
    from hill.side import PUSH_WIDTH, decide_text, decide_pick
    assert decide_text(None).plain == "" and decide_text([]).plain == ""
    decides = [{"instant": "2026-12-02T03:09Z", "option": "keep it", "question": "Keep the old path?"},
               {"instant": "2026-12-03T00:00Z", "option": "drop", "question": "x " * 80}]
    text = decide_text(decides, decide_pick)
    lines = text.plain.splitlines()
    assert lines[0] == " rule: keep it  auto-picks 2026-12-02T03:09Z: Keep the old path?"
    assert lines[1].startswith(" rule: drop ") and len(lines[1]) <= PUSH_WIDTH
    clicks = [(text.plain[span.start:span.end], span.style.meta.get("@click"))
              for span in text.spans if hasattr(span.style, "meta") and span.style.meta]
    assert clicks == [(" rule: keep it ", "app.key('decide_pick:0')"), (" rule: drop ", "app.key('decide_pick:1')")]


def test_the_preview_pane_shows_a_screen_capture_as_the_screen_it_holds(socket):
    """hill-ops work/053, part 3: a note palace sends with `screen` shows
    as the screen its body holds, in its colours, not as Markdown."""
    from rich.text import Text
    body = "\x1b[1mgarden/\x1b[0m  [[Elsewhere]]\n  second row\n"

    async def script(app, pilot, sides, said):
        sides.send("note", title="look-start", body=body, screen=True)
        await until(lambda: not app.query_one("#preview-screen").has_class("-hidden"), "the screen")
        screen = app.query_one("#preview-screen")
        shown = screen.visual
        hidden = app.query_one("#preview").has_class("-hidden")
        sides.send("note", **NOTE)
        await until(lambda: "Listed in" in app.query_one("#preview").source, "the note")
        return shown, hidden, app.query_one("#preview-screen").has_class("-hidden"), app.query_one("#preview").has_class("-hidden")

    shown, hidden, screen_after, markdown_after = run_side(PreviewApp, socket, script)
    assert shown.plain == Text.from_ansi(body).plain and shown.spans
    assert hidden and screen_after and not markdown_after
