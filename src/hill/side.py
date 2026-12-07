"""The pane palace runs beside it inside hill-ops and talks to: the preview, in
the middle, a program of its own (`palace _preview SOCKET`), which hill-ops
runs in a pane of its own, beside palace's. Claude's pane, on the right,
is the real Claude Code, which palace doesn't talk to this way (see
claude.py).

The focus follows the mouse across it and palace, lazily (hill-client's
Hover), and the pane with the focus has a lighter background (FOCUSED).

It talks to palace over a local socket that palace opens: palace tells
it the note selected and its theme, and it tells palace when it has
the focus and the keys pressed there that are palace's to act on, such as
e to edit the note or `,` for the settings. Messages are JSON-RPC
notifications, one per line, as on hill-ops's channel:

| From | Message | Meaning |
|---|---|---|
| pane | `hello {role, pane}` | I'm the preview, in this tmux pane |
| pane | `focus {}` | I have the focus |
| pane | `key {action}` | This key, palace's to act on, was pressed in me |
| pane | `error {what}` | This went wrong, for hill-ops's event log, in palace's words |
| pane | `pending {}` | My code changed: I have a restart pending |
| pane | `restart {}` | Run `:restart`: its words in my top line were clicked |
| palace | `note {...}` | The note selected (see `note_info`), or none: `{}` |
| palace | `theme {name}` | palace's theme |
| palace | `restart {}` | Restart, if you have a restart pending, once you're idle |
| palace | `restarting {}` | palace restarts: wait for it to come back, don't end |
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.style import Style
from rich.text import Text
from textual import actions, events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widget import Widget
from textual.widgets import Markdown, Static

from keyline import Key, Keyline
from hill_client import Hover, connect, copy, line

from .config import state_home
from .restart import CHECK_SECONDS, RESTART, CodeWatch, again

ROLES = ("preview",)
"""The panes palace runs beside it and talks to, in their order, left to right."""
PUSH_LINES = 3
"""The commits a done item's heading names while they keep it "to push";
past them, +N more."""
PUSH_WIDTH = 72
"""Where a commit's line in the heading is cut (SHA and subject), so that
a long subject takes one line."""
SHOWN_AFTER = 0.05
"""Seconds a selected note must stay selected for the preview to show it, so
holding ↓ doesn't render every note on the way."""
FOCUSED = "background: $surface; background-tint: $foreground 5%;"
"""The background of the pane with the focus: lighter than the others' (in a
light theme, darker), as Textual's own focused lists are."""
LINK_CSS = (
    "* { link-background: $foreground 12%; link-style: underline; link-color: $text;"
    " link-background-hover: $accent 60%; link-color-hover: $text; link-style-hover: underline; }\n"
    "Markdown * { link-background: $link-background; link-style: $link-style; link-color: $link-color;"
    " link-background-hover: $link-background-hover; link-color-hover: $link-color-hover;"
    " link-style-hover: $link-style-hover; }\n"
)
"""Words a click acts on sit on a chip, lighter than the pane in a dark
theme (darker in a light one), underlined, brighter under the mouse: one
look for a button, wherever palace and its panes draw one (work 091). The
chip alone stands off the pane at under 1.4:1; the underline, in the
words' colour, at 10:1 or more, so a button shows in every theme (work
153). A link in a note's text stays a link, underlined, with no chip. An app's CSS, not a
DEFAULT_CSS: there, Widget's own link styles would win."""


def _has_focus() -> bool:
    """Whether the tmux pane this runs in has the focus, as far as tmux
    says: it's the active pane of the window shown. tmux tells a pane when
    it gains or loses the focus, but not whether it has it to begin with.
    True outside tmux."""
    pane = os.environ.get("TMUX_PANE")
    if not pane or not os.environ.get("TMUX"):
        return True
    try:
        done = subprocess.run(["tmux", "display", "-p", "-t", pane, "#{pane_active}#{window_active}"],
                              capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return True
    state = done.stdout.strip()
    return state == "11" or not state  # not known: as Textual starts


CLICK_ONLY = ("work_next", "job_start", "desk_pick", "decide_pick")
"""The actions only a click runs, as no key binds them: hill-ops's event log
hears them as clicks, from whichever pane drew them."""


HIT_NOTHING = ("blank", "header", "text", "border", "mark")
"""What a click that hit nothing can be on, the action `nothing` with `on`,
as hill-ops's event log takes it (hill-ops work/057): a side pane's word
passes through palace only if it's one of these."""


def action_name(action: str | tuple) -> str:
    """An action as hill-ops's event log takes it (`used`): its name, and its
    arguments only when all are numbers (`move(-7)`); never a note's title."""
    _, name, params = actions.parse(action) if isinstance(action, str) else action
    if params and all(type(p) is int for p in params):
        return f"{name}({', '.join(map(str, params))})"
    return name


def copy_selection(app: App) -> None:
    """Text selected with the mouse goes to the clipboard as the button is
    let go, as in a terminal, with no key to press. Textual writes it for
    the terminal (OSC 52), which hill-ops's tmux passes on (set-clipboard),
    and hill-ops's tmux copies it with its copy-command, such as xclip, for
    a terminal that ignores OSC 52 (hill-client's copy)."""
    text = app.screen.get_selected_text()
    if text:
        app.copy_to_clipboard(text)
        copy(text)


def _click(action: str | None) -> Style:
    """The style of words a click on runs `action`; none for no action."""
    return Style(meta={"@click": action}) if action else Style()


def heading(note: dict, after: Text | None = None, work: str | None = None) -> Text:
    """A note's heading in the preview: its title, folder (when its title
    alone doesn't say which note it is) and when it changed, with `after`
    on the same line, then a work item's status in words and its next
    step (the status alone with no step), in the status's mark colour,
    unless the frontmatter's pane shows them (work/149), then the commits that keep a done item
    "to push" (at most PUSH_LINES, the items that made them first), its
    tags and what it links to and from. A click on the next step runs
    `work`, an action of the pane that draws it, which starts Claude on
    the item (`:work`). `note` is as `note_info` gives it."""
    text = Text(str(note.get("title") or ""), style="bold")
    text.append(str(note.get("where") or ""), style="dim")
    text.append(f"  {note.get('modified') or ''}", style="dim")
    if after is not None:
        text.append_text(after)
    status = str(note.get("status") or "")
    if not note.get("frontmatter"):
        style = str(note.get("status_style") or "") or "dim"
        said = f"{status} · " if status else ""
        if step := str(note.get("next") or ""):
            if len(said + step) > PUSH_WIDTH:
                step = step[:max(PUSH_WIDTH - len(said), 1) - 1] + "…"
            text.append(f"\n{said}next ", style=style)
            text.append(f" {step} ", style=_click(work))
        elif status:
            text.append(f"\n{status}", style=style)
    text.append_text(contract_text(note.get("contract"), bool(note.get("contract_why"))))
    commits = note.get("to_push") or []
    style = str(note.get("to_push_style") or "")
    for i, commit in enumerate(commits[:PUSH_LINES]):
        by = f"{commit.get('by')} · " if commit.get("by") else ""
        line = f"{commit.get('sha')} {commit.get('subject')}"
        if len(line) > PUSH_WIDTH:
            line = line[:PUSH_WIDTH - 1] + "…"
        text.append("\n" + ("to push  " if i == 0 else " " * 9), style=style)
        text.append(by, style=style)
        text.append(line, style="dim")
    if len(commits) > PUSH_LINES:
        text.append(f"\n{' ' * 9}+{len(commits) - PUSH_LINES} more", style="dim")
    if note.get("tags"):
        text.append("\n" + " ".join(f"#{t}" for t in note["tags"]), style="dim")
    if note.get("links_to"):
        text.append("\nlinks to " + ", ".join(note["links_to"]), style="dim")
    if note.get("linked_from"):
        text.append("\nlinked from " + ", ".join(note["linked_from"]), style="dim")
    return text


def _clip(line: str) -> str:
    return line if len(line) <= PUSH_WIDTH else line[:PUSH_WIDTH - 1] + "…"


CONTRACT_PARTS = ("trigger", "prompt", "check", "stop")
"""The parts of a work item's loop contract, in the scan's order
(desk work/190)."""


def contract_text(contract: dict | None, why: bool = False) -> Text:
    """What a work item hands a runner run, as the scan says
    (`contract`, work/132): a line of its parts with their marks, ✓ ✗ or ?,
    a ✓ dim, then, with `why` (an item the runner is meant to take,
    work/183), a dim line for each part that isn't ✓, saying why in the
    scan's words. Empty for no contract."""
    text = Text()
    if not isinstance(contract, dict):
        return text
    parts = [(name, contract[name]) for name in CONTRACT_PARTS if isinstance(contract.get(name), dict)]
    text.append("\n")
    text.append("contract ", style="dim")
    for i, (name, part) in enumerate(parts):
        mark = str(part.get("mark") or "?")
        text.append("  " if i else "")
        text.append(f"{name} {mark}", style="dim" if mark == "✓" else "")
    for name, part in parts if why else []:
        if str(part.get("mark") or "?") != "✓":
            text.append("\n" + _clip(f"{' ' * 9}{name:<8} {part.get('why') or ''}"), style="dim")
    return text


def job_text(job: dict | None, start: str | None = None) -> Text:
    """A dead job, at the top of the preview's scroll, above the note, as
    `note_info`'s `job` gives it (see job.view, work/122): 🤍, its name and
    its state (the host's, else the scan's detail), what palace is doing
    about it (`said`), an error, *start again*, whose click runs `start`,
    once the host's lines are in, then the journal's last lines, dim,
    below the button so that the most lines never push it out of sight.
    Empty for no job."""
    text = Text()
    if not isinstance(job, dict):
        return text
    text.append("🤍 ")
    text.append(str(job.get("name") or ""), style="bold")
    text.append(f"  {job.get('state') or job.get('detail') or ''}")
    if job.get("said"):
        text.append(f"\n{job['said']}", style="italic")
    if job.get("error"):
        text.append("\n" + _clip(str(job["error"])), style="red")
    if job.get("can_start") and start:
        text.append("\n")
        text.append(" start again ", style=_click(start))  # a chip, as every click in palace (LINK_CSS)
    for line in job.get("lines") or []:
        text.append("\n" + _clip(str(line)), style="dim")
    return text


DESK_MARKS = {"first": "★", "close": "◎", "stalled": "⏸", "pierre": "⏳", "speedup": "⇡", "candidate": "✚"}
"""The marks of replica's desk rows (its desk.json `kind`s, replica 027),
as the Overview's digest marks close, stalled and pierre; any other kind
gets a dot."""
DESK_SHOWN = 12
"""The most desk rows the preview shows; the rest are counted."""


def desk_text(desk: dict | None, pick: Callable[[int], str] | None = None) -> Text:
    """replica's rows for a project, at the top of its desk's preview
    (work/141), as `note_info`'s `desk` gives them: a heading with when
    replica wrote them, a line per row (its mark, its item, its why, clipped),
    at most DESK_SHOWN, then the desk log's last lines, dim. A click on a
    row runs `pick(n)`, `n` its place. Empty for no rows and no log."""
    text = Text()
    if not isinstance(desk, dict) or not (desk.get("rows") or desk.get("log")):
        return text
    text.append(f"◇ desk {desk.get('when') or ''}".rstrip(), style="bold")
    rows = desk.get("rows") or []
    for n, row in enumerate(rows[:DESK_SHOWN]):
        line = _clip(f"{DESK_MARKS.get(str(row.get('kind')), '·')} {row.get('name') or ''} {row.get('why') or ''}")
        text.append("\n")
        text.append(line, style=_click(pick(n) if pick else None))
    if len(rows) > DESK_SHOWN:
        text.append(f"\n  +{len(rows) - DESK_SHOWN} more", style="dim")
    for entry in desk.get("log") or []:
        text.append("\n" + _clip(f"  {entry.get('kind') or ''} {entry.get('text') or ''}"), style="dim")
    return text


def decide_text(decides: list | None, pick: Callable[[int], str] | None = None) -> Text:
    """An item's open timed Decides, above the note in its preview
    (work/179), as `note_info`'s `decide` gives them: a line each, *rule:
    <option>* on a chip, whose click runs `pick(n)`, `n` its place, then
    when the timer picks it and the question, clipped. Empty for none."""
    text = Text()
    for n, decide in enumerate(decides or []):
        if n:
            text.append("\n")
        chip = f" rule: {decide.get('option') or ''} "
        text.append(chip, style=_click(pick(n) if pick else None))
        rest = f" auto-picks {decide.get('instant') or ''}: {decide.get('question') or ''}"
        text.append(_clip(chip + rest)[len(chip):], style="dim")
    return text


JOB_CSS = "#preview-job, #preview-desk, #preview-decide { height: auto; margin-bottom: 1; }\n"
"""The dead job's view, above the note in the preview's scroll."""


FRONTMATTER_LINES = 10
"""The most lines the frontmatter's pane takes in the preview; past them, it
scrolls."""
SCREEN_CSS = "#preview-screen { width: auto; }\n#preview-scroll.-screen { overflow-x: auto; }\n"
"""A screen capture keeps each row whole on its line: the preview scrolls sideways for it."""


def show_body(root, note: dict) -> None:
    """A note's body in the preview under `root`: Markdown, or, for a
    screen capture (`screen`: a `.ans` file, hill-ops work/053), the screen
    it holds, in its colours, each row whole on its line."""
    screen, body = bool(note.get("screen")), str(note.get("body") or "")
    root.query_one("#preview-screen", Static).update(Text.from_ansi(body, no_wrap=True) if screen else "")
    root.query_one("#preview-screen").set_class(not screen, "-hidden")
    root.query_one("#preview", Markdown).set_class(screen, "-hidden")
    root.query_one("#preview", Markdown).update("" if screen else body)
    root.query_one("#preview-scroll").set_class(screen, "-screen")


FRONTMATTER_CSS = (
    "#preview-frontmatter { height: auto; max-height: %d; padding: 0 1; border-bottom: solid $panel; }\n"
    % FRONTMATTER_LINES
)


def frontmatter(note: dict, work: str | None = None) -> Text:
    """A note's frontmatter, as its pane in the preview shows it: its lines
    as written, the keys dim, `status:`'s value in the item's mark colour,
    and a click on a work item's `next:` runs `work`, as on the heading's.
    `note` is as `note_info` gives it; empty when it sends no frontmatter
    (Preview → Frontmatter hidden, or a note without any)."""
    text = Text()
    style = str(note.get("status_style") or "")
    click = _click(work if note.get("next") else None)
    for i, raw in enumerate(str(note.get("frontmatter") or "").splitlines()):
        if i:
            text.append("\n")
        key, colon, value = raw.partition(":")
        if colon and key and not key[0].isspace() and not key.startswith(("-", "#")):
            text.append(key + colon, style="dim")
            text.append(value + (" " if click and key == "next" else ""),
                        style=style if key == "status" else click if key == "next" else "")
        else:
            text.append(raw)
    return text


class Sides:
    """palace's end: a local socket at `path` that the side panes join.
    `on_message(role, method, params)` hears what they say and
    `on_change()` when one joins or leaves. What palace last said of each
    kind (the note, the theme) goes to a pane as it joins."""

    def __init__(
        self, path: Path, on_message: Callable[[str, str, dict], None], on_change: Callable[[], None],
    ) -> None:
        self.path = path
        self.on_message = on_message
        self.on_change = on_change
        self.server: asyncio.Server | None = None
        self.joined: dict[str, tuple[asyncio.StreamWriter, str]] = {}
        """The panes that have joined: their writer and tmux pane, by role."""
        self.said: dict[str, bytes] = {}

    async def start(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        self.server = await asyncio.start_unix_server(self._serve, path=str(self.path))
        os.chmod(self.path, 0o600)

    async def stop(self) -> None:
        for writer, _ in self.joined.values():
            writer.close()
        if self.server is not None:
            self.server.close()
        self.path.unlink(missing_ok=True)

    def pane(self, role: str) -> str | None:
        """The tmux pane of the side pane in `role`, if it has joined."""
        joined = self.joined.get(role)
        return joined[1] if joined else None

    def send(self, method: str, **params: Any) -> None:
        """Tell every side pane something, without waiting."""
        message = line(method, **params)
        self.said[method] = message
        for writer, _ in self.joined.values():
            if not writer.is_closing():
                writer.write(message)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        role = None
        try:
            while raw := await reader.readline():
                try:
                    message = json.loads(raw)
                    method, params = message["method"], message.get("params") or {}
                except (ValueError, KeyError, TypeError):
                    continue
                if method == "hello" and params.get("role") in ROLES:
                    role = params["role"]
                    self.joined[role] = (writer, str(params.get("pane") or ""))
                    for said in self.said.values():
                        writer.write(said)
                    self.on_change()
                elif role is not None:
                    self.on_message(role, method, params)
        except (OSError, ValueError):
            pass  # dropped, or a line too long
        finally:
            if role is not None and self.joined.get(role, (None,))[0] is writer:
                del self.joined[role]
                self.on_change()
            writer.close()


REJOIN_WAIT = 30.0
"""Seconds a side pane waits for palace to come back once it restarts."""
LINE_LIMIT = 2**26
"""The longest line a side pane reads from palace, in bytes: a note is sent
whole, and asyncio's default, 64 KiB, is less than some notes (work item
067)."""
PENDING = "bold #da77f2"
"""How a pane's top line says a restart is pending."""


def restart_hint(action: str) -> Text:
    """*:restart pending*, as a pane's top line says it: the command that
    restarts, and a click on the words runs `action`, which does what
    `:restart` does."""
    return Text(" :restart pending ", style=Style.parse(PENDING) + Style(meta={"@click": action}))


SIDE_CSS = f"Screen:focus-within {{ {FOCUSED} }}\n" + LINK_CSS
"""A side pane is lighter while it has the focus, and what a click acts on
sits on a chip (LINK_CSS)."""


class ChipClicks:
    """For an App: a chip's action (a style's @click, such as *:restart
    pending* or a link) runs from Textual's _broker_event, and
    `chip_clicked` is True while it does, so the action is logged as a
    click, not a key (hill-ops work/057: palace said key for 145 of 153
    clicks on *:restart pending*). Textual's method is private: palace's and
    the preview's chip tests fail if it goes."""

    chip_clicked = False

    async def _broker_event(self, event_name: str, event: events.Event, default_namespace: Any) -> bool:
        self.chip_clicked = event_name == "click"
        try:
            return await super()._broker_event(event_name, event, default_namespace)  # type: ignore[misc]
        finally:
            self.chip_clicked = False


class SideApp(ChipClicks, App):
    """A side pane's end: a Textual app that joins palace's socket, says
    which pane it is, takes what palace says, and passes palace's keys on
    to it. It ends when palace has gone. The focus follows the mouse into
    it (hill-client's Hover); while it has the focus, its background is lighter (SIDE_CSS)
    and its key line highlighted."""

    ROLE = ""
    BINDINGS = [
        Binding("comma", "key('settings')", show=False),
        Binding("question_mark", "key('help')", show=False),
        Binding("colon", "key('command')", show=False),
        Binding("exclamation_mark", "key('shell')", show=False),
        Binding("q", "key('quit')", show=False),
        Binding("alt+c", "key('claude')", show=False),
        Binding("tab", "key('next_pane')", show=False, priority=True),
        Binding("ctrl+q", "key('quit')", show=False, priority=True),
        Binding("ctrl+r", "restart_now", show=False, priority=True),
    ]
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, socket: str) -> None:
        super().__init__()
        self.socket = socket
        self.writer: asyncio.StreamWriter | None = None
        self.hover = Hover()
        self.mouse_made = 0.0
        """When the mouse's last move was read from the terminal
        (time.monotonic()): when it was made, near enough."""
        self.focus_back: Widget | None = None
        """Where the focus goes once the pane has it (put_focus)."""
        self.code: CodeWatch | None = None
        self.pending = False
        """A change to the pane's code, or another reason, leaves it a
        restart pending (restart_reason)."""
        self.pending_why = ""
        """Why, for other than its code."""
        self.restarting = False
        """`:restart` asked for it: it restarts once it's idle."""
        self.rejoin = False
        """palace is restarting: wait for it, rather than end."""

    async def on_mount(self) -> None:
        self.run_worker(self.join(), exit_on_error=False)
        # Once its own on_mount has put the focus where it starts.
        self.call_after_refresh(self.check_focus)
        self.code = CodeWatch()
        self.set_interval(CHECK_SECONDS, self.check_code)

    # -- restarting --

    def check_code(self) -> None:
        """Mark a restart pending once the pane needs one (restart_reason)."""
        if self.pending or (reason := self.restart_reason()) is None:
            return
        self.pending = True
        self.pending_why = reason
        self.tell("pending")
        self.show_pending()

    def restart_reason(self) -> str | None:
        """Why the pane needs a restart, in a few words: "" for a change to
        its code, which needs none; None while it needs none."""
        return "" if self.code is not None and self.code.changed() else None

    def show_pending(self) -> None:
        """Show that a restart is pending, and what for, if it waits."""

    def pending_text(self) -> Text:
        """What the pane's top line says of its restart, if one is pending:
        why, unless it's the pane's code, and what it waits for."""
        if not self.pending:
            return Text()
        waits = self.waits_for() if self.restarting else None
        if waits:
            return Text(f"  restart once {waits}", style=PENDING)
        text = Text(" ").append_text(restart_hint("app.restart_all_pending"))
        return text.append(f": {self.pending_why}", style=PENDING) if self.pending_why else text

    def action_restart_all_pending(self) -> None:
        """A click on *:restart pending*: ask palace to run `:restart`."""
        self.tell("restart")

    def waits_for(self) -> str | None:
        """What a restart waits for, such as an answer under way, or None
        when the pane is idle."""
        return None

    def action_restart_now(self) -> None:
        """Ctrl-r: restart this pane, with a restart pending, once it's idle."""
        if not self.pending:
            self.notify("No restart pending in this pane")
            return
        self.restarting = True
        self.restart_when_idle()

    def restart_when_idle(self) -> None:
        """Restart, if `:restart` asked for it, once the pane is idle."""
        if not self.restarting:
            return
        if self.waits_for() is None:
            self.keep_for_restart()
            self.exit(return_code=RESTART)
        else:
            self.show_pending()

    def keep_for_restart(self) -> None:
        """Keep what the pane wants back once it has restarted, in its
        environment, which the restarted pane gets."""

    def check_focus(self) -> None:
        """A side pane starts out of sight, without the focus, and tmux
        doesn't say so until it has had it."""
        if not _has_focus():
            self.app_focus = False

    def watch_app_focus(self, focus: bool) -> None:
        self.query(Keyline).set_class(focus, "-active")
        if focus and self.focus_back is not None:
            self.focus_back.focus()
            self.focus_back = None

    def put_focus(self, widget: Widget) -> None:
        """Focus `widget`, now if the pane has the focus, or else once it
        gets it: a widget focused meanwhile would show the pane as having
        the focus while your keys go elsewhere."""
        if self.app_focus:
            widget.focus()
        else:
            self.focus_back = widget

    async def on_event(self, event: events.Event) -> None:
        # A move read from the terminal: what the pane hands on is a copy,
        # stamped as it's made, once the pane gets to it (hill work/081).
        if isinstance(event, events.MouseMove) and not event.is_forwarded:
            self.mouse_made = event.time
        # The wheel scrolls without an action, so it's told here, for hill-ops's event log.
        if isinstance(event, (events.MouseScrollDown, events.MouseScrollUp)) and not event.is_forwarded:
            down = isinstance(event, events.MouseScrollDown)
            self.tell("used", action="scroll_down" if down else "scroll_up", by="wheel")
        await super().on_event(event)

    def on_mouse_move(self, event: events.MouseMove) -> None:
        """The focus follows the mouse into the pane, lazily (hill-client's
        Hover); not for a move handled once the mouse has gone on to another
        pane, as when drawing a note kept the pane busy while the mouse
        crossed it (hill work/081). Each of those goes in focus.log."""
        if not self.hover.moved(event.screen_offset, self, self.app_focus):
            return
        if self.hover.take_focus(self.mouse_made):
            self.app_focus = True  # tmux says so too, a moment later
        elif self.hover.beaten:
            self._late_move(event)

    def _late_move(self, event: events.MouseMove) -> None:
        """A line in palace's focus.log for a move handled late: when, its age
        as it was handled, where, and the note shown."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]
        note = (getattr(self, "shown", None) or {}).get("path", "")
        try:
            state_home().mkdir(parents=True, exist_ok=True)
            with open(state_home() / "focus.log", "a") as log:
                log.write(f"{now}Z late move: handled {time.monotonic() - self.mouse_made:.3f}s after it was made, "
                          f"at {tuple(event.screen_offset)}, {self.ROLE} showing {note}\n")
        except OSError:
            pass

    def on_app_blur(self, _event: events.AppBlur) -> None:
        self.hover.left(self)

    async def join(self) -> None:
        """Join palace, say which pane this is, and take what palace says
        until it has gone; join it again if it said it restarts."""
        wait = 5.0
        while True:
            try:
                reader, self.writer = await connect(self.socket, wait=wait, limit=LINE_LIMIT)
            except OSError:
                break
            self.rejoin = False
            self.tell("hello", role=self.ROLE, pane=os.environ.get("TMUX_PANE"))
            if self.pending:
                self.tell("pending")
            try:
                while True:
                    try:
                        raw = await reader.readline()
                    except ValueError:
                        # A line past LINE_LIMIT, dropped: what's left of it
                        # comes as lines that aren't JSON, skipped below.
                        self.tell("error", what=f"the {self.ROLE} was sent a message too long to read")
                        continue
                    if not raw:
                        break
                    try:
                        message = json.loads(raw)
                        method, params = message["method"], message.get("params") or {}
                    except (ValueError, KeyError, TypeError):
                        continue
                    self.received(method, params)
            except OSError:
                pass
            if not self.rejoin:
                break
            wait = REJOIN_WAIT
        self.exit()  # palace has gone

    def tell(self, method: str, **params: Any) -> None:
        """Tell palace something, without waiting."""
        if self.writer is not None and not self.writer.is_closing():
            self.writer.write(line(method, **params))

    def received(self, method: str, params: dict) -> None:
        """What palace said: its theme, and restarts, here; the rest is the
        pane's own."""
        if method == "theme" and params.get("name") in self.available_themes:
            self.theme = params["name"]
        elif method == "restart" and self.pending:
            self.restarting = True
            self.restart_when_idle()
        elif method == "restarting":
            self.rejoin = True

    def action_key(self, action: str) -> None:
        """A key that's palace's to act on: e to edit, `,` for the settings."""
        self.tell("key", action=action)

    async def run_action(self, action: Any, default_namespace: Any = None, namespaces: Any = None) -> bool:
        """Run a key's action, and tell palace its name, for hill-ops's event
        log; not palace's own keys (`key`), which palace tells of itself."""
        done = await super().run_action(action, default_namespace, namespaces)
        if done and (name := action_name(action)) != "key":
            self.tell("used", action=name, by="click" if self.chip_clicked else "key")
        return done

    def on_app_focus(self, _event: events.AppFocus) -> None:
        self.tell("focus")

    def on_click(self, event: events.Click) -> None:
        """A click on the preview's text that nothing took (a link's or a
        chip's stops it before here): a click that hit nothing, for
        hill-ops's event log (hill-ops work/057)."""
        if any(node.id == "preview-scroll" for node in getattr(event.widget, "ancestors_with_self", ())):
            self.tell("used", action="nothing", by="click", on="text")

    def on_text_selected(self, _event: events.TextSelected) -> None:
        copy_selection(self)


WORK_NEXT = "app.key('work_next')"
"""What a click on a work item's next step runs here: palace starts Claude
on it (`work_next`)."""
JOB_START = "app.key('job_start')"
"""What a click on a dead job's *start again* runs here: palace starts it
on its host (`job_start`, work/122)."""


def desk_pick(n: int) -> str:
    """What a click on a desk's row `n` runs here: palace selects its item
    (`desk_pick:<n>`, work/141)."""
    return f"app.key('desk_pick:{n}')"


def decide_pick(n: int) -> str:
    """What a click on the item's timed Decide `n` runs here: palace asks,
    then rules it with its option (`decide_pick:<n>`, work/179)."""
    return f"app.key('decide_pick:{n}')"
PREVIEW_KEYS = [
    Key("↑↓", "scroll"),
    Key("e", "edit", "key('edit')"),
    Key("f", "full", "key('full')"),
    Key("p", "hide", "key('toggle_preview')"),
]


class PreviewApp(SideApp):
    """The preview, in a pane of its own beside palace: the selected note,
    with its tags, what it links to and what links to it, and its
    frontmatter in a pane above it when palace sends it."""

    ROLE = "preview"
    CSS = SIDE_CSS + FRONTMATTER_CSS + JOB_CSS + SCREEN_CSS + """
    #preview-title { height: auto; padding: 0 1; background: $boost; }
    #preview-scroll { height: 1fr; padding: 0 1; }
    #preview { margin: 0; }
    .-hidden { display: none; }
    """
    BINDINGS = [
        *SideApp.BINDINGS,
        Binding("e", "key('edit')", show=False),
        Binding("f", "key('full')", show=False),
        Binding("p", "key('toggle_preview')", show=False),
    ]

    def __init__(self, socket: str) -> None:
        super().__init__(socket)
        self.showing: Any = None
        self.shown: dict = {}
        """The note shown."""

    def compose(self) -> ComposeResult:
        yield Static(id="preview-title")
        with VerticalScroll(id="preview-frontmatter", classes="-hidden"):
            yield Static(id="preview-meta")
        with VerticalScroll(id="preview-scroll"):
            yield Static(id="preview-decide", classes="-hidden")
            yield Static(id="preview-desk", classes="-hidden")
            yield Static(id="preview-job", classes="-hidden")
            yield Markdown(id="preview")
            yield Static(id="preview-screen", classes="-hidden")
        yield Keyline(*PREVIEW_KEYS, id="preview-keys", classes="-active")

    def on_mount(self) -> None:
        # Textual runs SideApp's on_mount too, which joins palace.
        self.query_one("#preview-scroll").focus()

    def received(self, method: str, params: dict) -> None:
        super().received(method, params)
        if method == "note":
            if self.showing is not None:
                self.showing.stop()
            self.showing = self.set_timer(SHOWN_AFTER, lambda: self.show(params))

    def show(self, note: dict) -> None:
        self.showing = None
        self.shown = note
        self.show_pending()
        meta = frontmatter(note, WORK_NEXT)
        self.query_one("#preview-meta", Static).update(meta)
        self.query_one("#preview-frontmatter").set_class(not meta, "-hidden")
        job = note.get("job")
        self.query_one("#preview-job", Static).update(job_text(job, JOB_START))
        self.query_one("#preview-job").set_class(not job, "-hidden")
        decide = decide_text(note.get("decide"), decide_pick)
        self.query_one("#preview-decide", Static).update(decide)
        self.query_one("#preview-decide").set_class(not decide, "-hidden")
        desk = desk_text(note.get("desk"), desk_pick)
        self.query_one("#preview-desk", Static).update(desk)
        self.query_one("#preview-desk").set_class(not desk, "-hidden")
        show_body(self, note)
        self.query_one("#preview-scroll", VerticalScroll).scroll_home(animate=False)

    def show_pending(self) -> None:
        """The note's heading, and a restart pending after it."""
        pending = self.pending_text()
        title = heading(self.shown, pending, WORK_NEXT) if self.shown else pending
        self.query_one("#preview-title", Static).update(title)


def main(role: str, socket: str) -> None:
    """Run the side pane in `role`, joining palace at `socket`."""
    apps: dict[str, type[SideApp]] = {"preview": PreviewApp}
    app = apps[role](socket)
    app.run()
    if app.return_code == RESTART:
        again(RESTART)
