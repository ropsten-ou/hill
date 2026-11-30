"""Render palace's screens for the usability audit (work item 082).

    uv run --group audit python audit/render.py OUT
    uv run --group audit python audit/render.py --check

Each screen is palace driven as the tests drive it, on a sample folder
this script builds (three projects, each a git repository with an
origin, with work items in every status), the clock stopped at NOW and
the time zone UTC, so the screens come out the same on every run and
machine, and a change between two nights is a change in palace. Each
screen is saved as text, which the audit diffs, and as SVG, for the
colours; OUT/screens.json lists them with their sizes and themes and the
commits of hill and hill-ops they were rendered from.

palace runs as it runs inside hill-ops (a stand-in for the strip, so it
shows only its list), at the sizes of its pane in the windows the event
logs hold most, and the preview in its own pane. hill-ops's strip,
panel, help and Overview are not rendered yet.

Nothing here reads or writes your notes, configs or state: every folder
palace reads is under a temporary one, and `HILL_*` and `TMUX` are taken
out of the environment first, so palace never joins the hill-ops this
runs in. --check renders twice and fails if the two differ."""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

NOW = datetime(2026, 3, 20, 9, 30, tzinfo=timezone.utc)
"""Where the clock stops: a Friday morning, after the sample's last commit."""

HERE = Path(__file__).resolve().parent
HILL = HERE.parent
HILL_OPS = HILL.parent / "hill-ops"

# Sizes of palace's panes inside hill-ops, at Layout → App width 30% and
# Claude width 35%. The windows are the event logs' most common (start
# and resize, both machines, to 2026-10-26): 254×60 or ×62 in 35
# sessions, 308×60 in 20, 199×62 in 14. palace keeps the window's
# height; the preview has the height above the strip. Measured with
# tmux list-panes in a 308×60 window, 2026-10-26: palace 92×60, the
# preview and Claude 107×39 each, one column of border between panes.
LIST = (76, 60)
"""palace's pane in a 254×60 window."""
LIST_WIDE = (92, 60)
"""In a 308×60 window."""
LIST_SMALL = (60, 62)
"""In a 199×62 window, the smallest in common use."""
PREVIEW = (107, 39)
"""The preview's pane in a 308×60 window, as measured."""

THEMES = ["textual-dark", "rose-pine", "textual-light"]
"""palace's default, the one in use on 2026-10-26, and a light one."""

SCREENS = [
    # (name, size, keys, how, usage): how palace runs: "inside" hill-ops,
    # which shows the preview in a pane of its own, or "preview" of the
    # note named, in that pane; usage is the screen's row in the screen
    # map of docs/usability-principles.md, whose events count its use.
    ("list", LIST, [], "inside", "Notes"),
    ("list-wide", LIST_WIDE, [], "inside", "Notes"),
    ("list-small", LIST_SMALL, [], "inside", "Notes"),
    ("list-work", LIST, ["w"], "inside", "Notes"),
    ("list-zoom", LIST, ["z"], "inside", "Notes"),
    ("list-search", LIST, ["slash", *"bed"], "inside", "Notes"),
    ("map", LIST, ["m"], "inside", "Notes"),
    ("preview-waiting", PREVIEW, [], "preview:garden/work/001-raised-beds.md", "Preview"),
    ("preview-to-push", PREVIEW, [], "preview:kitchen/work/003-lights.md", "Preview"),
]
"""Each screen palace shows, and the keys that bring it up from the first
note. Not palace on its own, outside hill-ops: no session in the logs
ran it so."""


def isolate(root: Path) -> None:
    """Point everything palace reads and keeps at folders under `root`, as
    tests/conftest.py does, and leave hill-ops and Claude out."""
    for name in list(os.environ):
        if name.startswith(("HILL_", "PALACE_")) or name in ("TMUX", "TMUX_PANE"):
            del os.environ[name]
    os.environ.update({
        "HOME": str(root),  # so the header says ~/projects, as yours does
        "PALACE_VAULT": str(root / "projects"),
        "PALACE_CONFIG_HOME": str(root / "config" / "palace"),
        "PALACE_STATE_HOME": str(root / "state" / "palace"),
        "MICRO_CONFIG_HOME": str(root / "config" / "micro"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "CLAUDE_CONFIG_DIR": str(root / "claude"),
        "PALACE_CLAUDE_AGENT": "no-claude-in-audit",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "TZ": "UTC",
    })
    import time
    time.tzset()


# The sample: (project, [(file, status, title, days before NOW, git state)]).
# Git state is where a done item has got: "pushed", "committed" (not
# pushed) or "changed" (not committed); other items are committed and pushed.
ITEMS = {
    "garden": [
        ("001-raised-beds.md", "waiting", "The raised beds", 6, None),
        ("002-compost-bays.md", "doing", "Three compost bays", 1, None),
        ("003-water-butt.md", "done", "A water butt on the shed", 12, "pushed"),
        ("004-seed-order.md", "ready", "The spring seed order", 2, None),
        ("005-fence-panels.md", "open", "New fence panels", 0, None),
    ],
    "kitchen": [
        ("001-shelves.md", "done", "Open shelves by the window", 20, "pushed"),
        ("002-tiles.md", "running", "Tiles drying behind the sink", 0, None),
        ("003-lights.md", "done", "Lights under the cupboards", 1, "committed"),
        ("004-bin-drawer.md", "dropped", "A pull-out bin drawer", 30, None),
    ],
    "workshop": [
        ("001-bench.md", "done", "The workbench", 3, "changed"),
        ("002-tool-wall.md", "waiting", "A wall for the tools", 4, None),
    ],
}

DECIDE = {
    "garden/001-raised-beds.md": "Larch or cedar for the frames? Recommendation: larch.",
    "workshop/002-tool-wall.md": "Pegboard or French cleats? Recommendation: cleats.",
}
AFTER = {
    "kitchen/002-tiles.md": "after:\n  date: 2026-03-21\n",
    "workshop/002-tool-wall.md": "after:\n  manual: the bench done first\n",
}
SESSIONS = {
    # A crash cut this one off mid-answer (!), and :pause parked this one
    # with its item written back (=): the record as palace keeps it
    # (claude.read_record), so each starts with its mark in the session mark's place.
    "garden/002-compost-bays.md": {"cut": 3600, "state": "answering", "since": 3700},
    "workshop/002-tool-wall.md": {"paused": 7200, "written": True},
}
"""Sessions in hill-ops's record, by item: their times are seconds before NOW."""


def git(repo: Path, *args: str, when: datetime) -> None:
    stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    env = os.environ | {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp,
                        "GIT_AUTHOR_NAME": "Sample", "GIT_AUTHOR_EMAIL": "sample@example.org",
                        "GIT_COMMITTER_NAME": "Sample", "GIT_COMMITTER_EMAIL": "sample@example.org"}
    subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True)


def item(name: str, status: str, title: str, day: str, key: str) -> str:
    before = f"\n## Before\n- [ ] Decide: {DECIDE[key]}\n" if key in DECIDE else ""
    return (f"---\nstatus: {status}\nsince: {day}\ncreated: 2026-02-02\n{AFTER.get(key, '')}"
            f"next: The next step for {title.lower()}.\n---\n# {title}\n\n## Goal\n{title}, done well.\n"
            f"{before}\n## Notes\n- {day}: what was found.\n\n## Done when\n- It's there.\n")


def build_sample(root: Path) -> None:
    """~/projects in miniature: a home note and three projects, each its
    own repository with a bare origin beside it, every file's time fixed."""
    from datetime import timedelta
    projects = root / "projects"
    projects.mkdir(parents=True)
    (projects / "Home.md").write_text("# Home\n\n- [garden](garden/README.md)\n- [kitchen](kitchen/README.md)\n"
                                      "- [workshop](workshop/README.md)\n")
    (projects / "ideas").mkdir()  # a top-level folder with no notes yet
    start = NOW - timedelta(days=40)
    for project, items in ITEMS.items():
        repo = projects / project
        (repo / "work").mkdir(parents=True)
        origin = root / "origins" / f"{project}.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        git(repo.parent, "init", "-q", "-b", "main", project, when=start)
        git(repo, "remote", "add", "origin", str(origin), when=start)
        (repo / "README.md").write_text(f"# {project}\n\nA made-up project for palace's audit.\n\n"
                                        "[Work items](work/README.md)\n")
        (repo / "work" / "README.md").write_text("# Work items\n\n" + "".join(
            f"- [{name[:3]}]({name}) {status}: {title}\n" for name, status, title, _, _ in items
            if status not in ("done", "dropped")))
        git(repo, "add", "-A", when=start)
        git(repo, "commit", "-q", "-m", "Start", when=start)
        late = []  # after the push: (file, text, when to commit it, or None to leave it changed)
        for name, status, title, ago, state in sorted(items, key=lambda i: -i[3]):
            when = NOW - timedelta(days=ago, hours=1)
            path = repo / "work" / name
            text = item(name, status, title, f"{when:%Y-%m-%d}", f"{project}/{name}")
            if state == "committed":
                late.append((path, text, when))
                continue
            if state == "changed":  # committed as doing, then marked done without a commit
                late.append((path, text, None))
                text = item(name, "doing", title, f"{when:%Y-%m-%d}", f"{project}/{name}")
            path.write_text(text)
            git(repo, "add", "-A", when=when)
            git(repo, "commit", "-q", "-m", title, when=when)
        git(repo, "push", "-q", "-u", "origin", "main", when=NOW)
        for path, text, when in late:
            path.write_text(text)
            if when is not None:
                git(repo, "add", "-A", when=when)
                git(repo, "commit", "-q", "-m", path.stem, when=when)
    for name in ("sync", "scan"):  # as ~/projects has them; they do nothing here
        (projects / name).write_text("#!/bin/sh\n")
        (projects / name).chmod(0o755)
    (root / "state").mkdir(exist_ok=True)
    stamp = (NOW - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (root / "state" / "projects-sync.json").write_text(json.dumps({"synced": stamp, "host": "sample", "stuck": []}))
    (root / "state" / "work-scan.json").write_text(json.dumps({"scanned": stamp, "host": "sample", "items": [
        {"path": "garden/work/001-raised-beds.md", "due": True},
        {"path": "kitchen/work/002-tiles.md", "due": True, "job": {"state": "dead", "detail": "pid 7 gone"}},
        {"path": "workshop/work/002-tool-wall.md", "due": False},
    ]}))
    stamp = (NOW - timedelta(days=1)).timestamp()
    for path in root.rglob("*"):
        if ".git" not in path.parts and not path.name.endswith(".git"):
            os.utime(path, (stamp, stamp), follow_symlinks=False)


def instance(root: Path, stem: str) -> None:
    """A hill-ops instance of each screen's own, so that nothing palace keeps
    in one (where it was, the zoom) carries to the next, holding the record
    of its sessions (SESSIONS)."""
    import hill.claude
    folder = root / "instances" / stem
    folder.mkdir(parents=True)
    os.environ["HILL_INSTANCE"] = str(folder)
    now = NOW.timestamp()
    hill.claude.write_record({
        str(root / "projects" / key.replace("/", "/work/", 1)):
            {"session": f"sample-{n}", "cwd": str(root / "projects" / key.partition("/")[0])}
            | {field: now - ago if field in ("cut", "paused", "since") else ago for field, ago in entry.items()}
        for n, (key, entry) in enumerate(SESSIONS.items())})


def configure(root: Path, theme: str, preview: bool) -> None:
    """palace's settings: the defaults, but for the theme, and the preview
    off inside hill-ops, where it is a pane of its own."""
    folder = Path(os.environ["PALACE_CONFIG_HOME"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "settings.json").write_text(json.dumps(
        {"folder": str(root / "projects"), "theme": theme, "notes": {"preview": preview}}))


class Strip:
    """Stands in for hill-ops's strip, as the tests' FakeStrip does: palace
    says hello to it, so it lays itself out as it does inside hill-ops."""

    def from_env(self, *args, **kwargs):
        return self

    def on(self, method, handler):
        pass

    def on_hello(self, handler):
        pass

    def send(self, method, **params):
        pass

    async def run(self):
        pass


async def _settle(app, pilot) -> None:
    from textual.worker import WorkerCancelled
    for _ in range(3):
        await pilot.pause()
        for result in await asyncio.gather(*(w.wait() for w in app.workers), return_exceptions=True):
            if isinstance(result, BaseException) and not isinstance(result, WorkerCancelled):
                raise result
    await pilot.pause()


def render_one(root: Path, name: str, size: tuple[int, int], keys: list[str], how: str, usage: str,
               out: Path, theme: str) -> dict:
    import hill.app
    from hill.app import PalaceApp
    hill.app.Client = Strip()
    configure(root, theme, preview=False)
    (hill.app.state_home() / hill.app.PLACE).unlink(missing_ok=True)
    stem = f"{name}.{theme}"
    instance(root, stem)
    note = how.partition(":")[2]
    seen = {}

    async def go():
        app = PalaceApp()
        async with app.run_test(size=size) as pilot:
            await _settle(app, pilot)
            for key in keys:
                await pilot.press(key)
                await _settle(app, pilot)
            if note:
                notes = app.get_screen_notes()
                path = root / "projects" / note
                seen["info"] = notes.note_info(next(n for n in app.vault.notes() if n.path == path))
            else:
                _save(app, out, stem, name)

    asyncio.run(go())
    if note:
        asyncio.run(_preview(seen["info"], size, theme, out, stem, name))
    return {"screen": name, "usage": usage, "theme": theme, "size": list(size), "keys": keys, "how": how,
            "text": f"{stem}.txt", "svg": f"{stem}.svg"}


async def _preview(info: dict, size: tuple[int, int], theme: str, out: Path, stem: str, name: str) -> None:
    """The preview's pane, joined to a Sides of our own as it joins
    palace's, shown the note as palace would show it."""
    from hill.side import PreviewApp, Sides
    folder = Path(tempfile.mkdtemp(prefix="pp", dir="/tmp"))  # socket paths must be short
    sides = Sides(folder / "s.sock", lambda *said: None, lambda: None)
    await sides.start()
    try:
        app = PreviewApp(str(folder / "s.sock"))
        async with app.run_test(size=size) as pilot:
            await _until(lambda: sides.joined)
            sides.send("theme", name=theme)
            sides.send("note", **info)
            await _until(lambda: app.query_one("#preview").source)
            await _until(lambda: app.theme == theme)
            for _ in range(3):  # not _settle: its worker reads the socket till the end
                await pilot.pause()
            _save(app, out, stem, name)
    finally:
        await sides.stop()
        shutil.rmtree(folder)


async def _until(condition) -> None:
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise TimeoutError("the preview didn't show the note")


def _save(app, out: Path, stem: str, name: str) -> None:
    (out / f"{stem}.txt").write_text(_text(app))
    (out / f"{stem}.svg").write_text(app.export_screenshot(title=f"palace {name}"))


def _text(app) -> str:
    """The screen as plain text, line by line, trailing spaces kept off."""
    from rich.console import Console
    width, height = app.size
    console = Console(width=width, height=height, record=True, file=open(os.devnull, "w"),
                      legacy_windows=False, color_system=None, force_terminal=True)
    console.print(app.screen._compositor.render_update(full=True))
    return "\n".join(line.rstrip() for line in console.export_text(styles=False).splitlines()) + "\n"


def revision(repo: Path) -> str:
    done = subprocess.run(["git", "-C", str(repo), "describe", "--always", "--dirty"], capture_output=True, text=True)
    return done.stdout.strip() or "unknown"


def render(out: Path) -> dict:
    """Render every screen in every theme into `out`, in a sample of its own."""
    import time_machine
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"now": NOW.strftime("%Y-%m-%dT%H:%MZ"), "hill": revision(HILL), "hill_ops": revision(HILL_OPS),
                "screens": []}
    for theme in THEMES:
        with tempfile.TemporaryDirectory(prefix="pa") as folder:
            root = Path(folder).resolve()
            isolate(root)
            build_sample(root)
            with time_machine.travel(NOW, tick=False):
                for name, size, keys, how, usage in SCREENS:
                    manifest["screens"].append(render_one(root, name, size, keys, how, usage, out, theme))
    (out / "screens.json").write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def check() -> int:
    """Render twice and compare: any difference is noise the audit would
    read as a change."""
    with tempfile.TemporaryDirectory(prefix="pc") as folder:
        first, second = Path(folder) / "a", Path(folder) / "b"
        render(first)
        render(second)
        differ = []
        for path in sorted(first.iterdir()):
            a, b = path.read_text(), (second / path.name).read_text()
            if a != b:
                differ.append(path.name)
                if path.suffix == ".txt":
                    sys.stdout.writelines(difflib.unified_diff(a.splitlines(True), b.splitlines(True),
                                                               f"a/{path.name}", f"b/{path.name}"))
        count = len(list(first.iterdir()))
        print(f"{count - len(differ)} of {count} files the same" + (f"; differ: {', '.join(differ)}" if differ else ""))
        return 1 if differ else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out", nargs="?", type=Path, help="the folder to render into")
    parser.add_argument("--check", action="store_true", help="render twice and fail if the two differ")
    args = parser.parse_args()
    if args.check:
        return check()
    if args.out is None:
        parser.error("give OUT, or --check")
    manifest = render(args.out)
    print(f"{len(manifest['screens'])} screens in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
