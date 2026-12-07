"""A go asked of palace from outside its screen (work/186): a request is a
file in palace's state folder, `goes-asked/<id>.json`, and palace, which
reads the folder each second, gives it as `:go ITEM` would and writes how
it went beside it, `<id>.answer`. The file's format is the contract: a
caller writes it itself, or runs `palace go ITEM`, which writes one and
prints palace's answers.

A request is `{"item", "by", "at"}`: `item` the work item's path, absolute
or from palace's folder (`hill/work/186-x.md`); `by` who asks, a label
palace writes into the go's commit and its row in `goes/<host>.jsonl`
(`parker:<device>`, `session:<id>`), not a check (the request is the go,
Pierre 2026-12-04); `at` a UTC instant. Its id is its file's name, which
starts with the instant, so the oldest is taken first. Written to a hidden
temporary name and renamed in, so palace never reads half a request.

palace takes a request by renaming it to `<id>.taken`, so of two palaces on
one machine only one takes it. The answer, `{"id", "item", "state", "at"}`
and more, is rewritten as the go moves on: `taken` (in the go's queue),
then one of FINAL: `given` with `how` `runner` (`go:` written, the runner
takes it) or `session` (claimed `doing`, its session started; `key`, and
`session`, its id, once its hook names it); `refused` or `failed` with
`why`, palace's own words; `lapsed`, one not taken within LAPSE of its `at`.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import state_home

ASKED = "goes-asked"
"""The folder in palace's state folder that holds requests and answers."""

FINAL = ("given", "refused", "lapsed", "failed")
"""An answer's states after which it changes no more, but for `session`."""

LAPSE = 300
"""How long a request waits to be taken, from its `at`, in seconds: one
older is answered `lapsed` and not given (Pierre, 2026-12-04, work/186: a
go asked while no palace ran must not start a session hours later; 5 min
is made up, palace reading requests each second)."""

KEEP = 24 * 3600
"""How long a taken request and its answer stay in the folder, in seconds
(made up: a day, for a caller to read its answer and for you to look)."""

WAIT = 120.0
"""How long `palace go` waits for a final answer by default, in seconds:
a session's start takes up to GO_START (made up)."""


def asked_dir() -> Path:
    return state_home() / ASKED


def _write(path: Path, data: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data) + "\n")
    tmp.replace(path)


def _instant(at: datetime | None = None) -> str:
    return (at or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ask(item: str, by: str, at: datetime | None = None, folder: Path | None = None) -> str:
    """Write a request for `item`'s go, asked by `by`; its id."""
    folder = folder or asked_dir()
    folder.mkdir(parents=True, exist_ok=True)
    at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp = _instant(at)
    rid = f"{at.strftime('%Y%m%dT%H%M%S.%f')}Z-{secrets.token_hex(3)}"  # in order to the microsecond
    _write(folder / f"{rid}.json", {"item": item, "by": by, "at": stamp})
    return rid


def _well_formed(data: object) -> str | None:
    """Why a request can't be read, else None."""
    if not isinstance(data, dict):
        return "a request is a JSON object"
    for field in ("item", "by", "at"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            return f"a request needs `{field}`, a string"
    if "\n" in data["by"] or "\r" in data["by"]:
        return "`by` is one line: it goes into a commit's subject"
    if len(data["by"]) > 80:
        return "`by` is at most 80 characters"
    try:
        datetime.strptime(data["at"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return "`at` is a UTC instant, like 2026-12-04T14:27:00Z"
    return None


def take(folder: Path | None = None, now: float | None = None) -> list[dict]:
    """Take each request waiting, oldest first, by renaming it to `.taken`:
    `{"id", "item", "by", "at"}` each. One that can't be read is answered
    `refused`, with why, and one asked more than LAPSE ago `lapsed`; neither
    is given. Taken requests and answers older
    than KEEP go."""
    folder = folder or asked_dir()
    if not folder.is_dir():
        return []
    now = time.time() if now is None else now
    for old in [*folder.glob("*.taken"), *folder.glob("*.answer")]:
        try:
            if now - old.stat().st_mtime > KEEP:
                old.unlink()
        except OSError:
            pass
    found = []
    for path in sorted(folder.glob("*.json")):
        if path.name.startswith("."):
            continue
        rid, taken = path.stem, path.with_suffix(".taken")
        try:
            path.rename(taken)
        except OSError:  # another palace took it first
            continue
        try:
            data = json.loads(taken.read_text())
        except (OSError, ValueError):
            data = None
        if (why := _well_formed(data)) is not None:
            answer(rid, "refused", item=data.get("item") if isinstance(data, dict) else None,
                   why=f"not a request palace can read: {why}", folder=folder)
            continue
        asked_at = datetime.strptime(data["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        if now - asked_at > LAPSE:
            answer(rid, "lapsed", item=data["item"].strip(), folder=folder,
                   why=f"asked at {data['at']}, not taken within {LAPSE // 60} min: no palace was running to take it")
            continue
        found.append({"id": rid, "item": data["item"].strip(), "by": data["by"].strip(), "at": data["at"]})
    return found


def answer(rid: str, state: str, folder: Path | None = None, **fields) -> None:
    """Write request `rid`'s answer, `state` and `fields`, over the last."""
    folder = folder or asked_dir()
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder / f"{rid}.answer", {"id": rid, "state": state, "at": _instant(),
                                      **{k: v for k, v in fields.items() if v is not None}})


def taken_sessions(folder: Path | None = None) -> dict[str, str]:
    """The answers still `taken` with a session's `key`: {key: id}. A
    palace restarted alone takes them up, as its sessions run on."""
    folder = folder or asked_dir()
    found = {}
    for path in folder.glob("*.answer") if folder.is_dir() else ():
        got = read_answer(path.stem, folder)
        if got and got.get("state") == "taken" and isinstance(got.get("key"), str):
            found[got["key"]] = path.stem
    return found


def read_answer(rid: str, folder: Path | None = None) -> dict | None:
    try:
        data = json.loads(((folder or asked_dir()) / f"{rid}.answer").read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


USAGE = """\
usage: palace go ITEM [--by WHO] [--wait SECONDS]

Ask the palace running on this machine to give ITEM its go, as `:go ITEM`
would, and print its answers as JSON lines until the last: taken, then
given (how: runner or session), refused or failed, with why. ITEM is the
work item's path, absolute, from here, or from palace's folder. WHO is
who asks, written into the go's commit (default: cli). Exits 0 given,
1 refused, lapsed or failed, 2 when no last answer came within SECONDS
(default 120): palace isn't running, or the session is slow to start.
A session asks only on Pierre's word (~/projects/CLAUDE.md).
"""


def main(args: list[str]) -> int:
    """`palace go ITEM [--by WHO] [--wait SECONDS]`."""
    by, wait, rest = "cli", WAIT, []
    it = iter(args)
    try:
        for arg in it:
            if arg == "--by":
                by = next(it)
            elif arg == "--wait":
                wait = float(next(it))
            elif arg in ("-h", "--help"):
                print(USAGE, end="")
                return 0
            else:
                rest.append(arg)
    except (StopIteration, ValueError):
        rest = []
    if len(rest) != 1 or not by.strip():
        print(USAGE, end="", file=sys.stderr)
        return 2
    item = rest[0]
    here = Path(item).expanduser()
    if not here.is_absolute() and here.is_file():
        item = str(here.resolve())
    rid = ask(item, by)
    print(json.dumps({"id": rid, "state": "asked", "item": item}), flush=True)
    end, last = time.monotonic() + wait, None
    while time.monotonic() < end:
        got = read_answer(rid)
        if got is not None and got != last:
            last = got
            print(json.dumps(got), flush=True)
            if got.get("state") in FINAL:
                return 0 if got["state"] == "given" else 1
        time.sleep(0.25)
    return 2
