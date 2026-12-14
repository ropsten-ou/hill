"""palace's record of its own stalls (work/181): when its screen stopped
answering, for how long and in what, and how long each re-read of the vault
took, in a file of its own, `stalls.jsonl` in palace's state folder
(config.state_home).

A `Recorder`'s thread pings the screen's loop every PING seconds. An answer
later than STALL is a stall: it samples every thread's stack then, and again
every SAMPLE seconds while the stall lasts, and once the loop answers writes
a `stall` line: `ms`, how long the ping waited; `late_ms`, how late the
thread's own wake-ups were meanwhile (near `ms`, palace as a whole didn't
run: it was paused, or something held the interpreter, so the screen's stack
alone doesn't say why); and `samples`, each `{at_ms, screen, others}`, the
screen thread's frames and the other threads' by name, innermost first, as
`file:function:line` (stack). The screen's thread idle in its loop while the
ping waits says another thread kept it from running.

palace's `reload()` writes a `reload` line each time it re-reads the vault,
whoever asked: `why`, the function that called it; `ms` and `phases`, the ms
of each part; `notes`, how many it holds; and `changed`, `added` and
`removed`, the notes that differ from the read before (diff), so a later
read can tell what a store of parsed notes would save and how reloads bunch.

A reload line's `idle` is how many ms before it your last key, click or
wheel notch in palace was (null before the first), and an input palace got
to LATE or more after the terminal made it is a `late` line: `ms`, how long
it waited, and `kind` (key, click or wheel; never which). Together they say
whether a re-read, or anything else, makes your hands wait (work/181).

Every line has `time`, the wall clock, `event` and palace's `version`. A
line holds code's names only, never a note's title or a path of yours. A
write that fails is counted (`dropped`, on the `stop` line), never raised:
the record is not worth a crash. Past MAX_BYTES the file becomes
`stalls-old.jsonl`, in place of the one before, and a new one starts.

What it can't see: the preview is a program of its own (side.py), and
hill-ops's strip, tmux and a link to another machine are outside palace's
loop. A stall you feel that leaves no line here is one of those.
`audit/stalls.py` reads the file."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import Any

FILE = "stalls.jsonl"
OLD = "stalls-old.jsonl"

STALL = 0.3
"""Seconds the screen's loop may take to answer a ping before it counts as a
stall: about where a wheel notch or a click feels late."""

LATE = 0.1
"""Seconds a key, a click or a wheel notch may wait for palace before it is
written as a `late` line: under STALL, to see how long the short waits are
too."""

PING = 0.2
"""Seconds between pings. A stall that starts between two is read short by
up to this."""

SAMPLE = 0.5
"""Seconds between samples of the threads' stacks while a stall lasts."""

SAMPLES = 6
"""Samples kept of one stall, the first ones: 3 seconds of it."""

FRAMES = 8
"""Frames kept of one thread in a sample, innermost first."""

MAX_BYTES = 4 * 1024 * 1024
"""The file's size past which it is set aside as OLD and started again."""


def stack(frame: FrameType | None, frames: int = FRAMES) -> list[str]:
    """A thread's frames, innermost first, each `file:function:line` with the
    file's name without its folder or `.py` (a package's `__init__.py` as the
    package): code's names only."""
    found = []
    while frame is not None and len(found) < frames:
        code = frame.f_code
        file = Path(code.co_filename)
        name = file.parent.name if file.stem == "__init__" else file.stem  # a package's own file: its name
        found.append(f"{name}:{code.co_name}:{frame.f_lineno}")
        frame = frame.f_back
    return found


def diff(old: tuple | None, new: tuple | None) -> dict[str, int]:
    """How many notes differ between two of a vault's stamps (mdvault's
    `Vault.stamp()`: the notes as `(relpath, size, mtime)`, then the
    folders): `changed`, `added` and `removed`. A stamp that is None, or not
    one, is a vault with no notes."""
    def notes(stamp: tuple | None) -> dict:
        if not isinstance(stamp, tuple) or not stamp or not isinstance(stamp[0], tuple):
            return {}
        return {row[0]: row[1:] for row in stamp[0] if isinstance(row, tuple) and row}
    before, after = notes(old), notes(new)
    return {"changed": sum(1 for path, rest in after.items() if path in before and before[path] != rest),
            "added": sum(1 for path in after if path not in before),
            "removed": sum(1 for path in before if path not in after)}


class Recorder:
    """Writes palace's stalls and reloads to `path` (see the module).
    `write()` works from the start; `start()` begins the watch on a loop and
    `stop()` ends it. `stall`, `ping`, `sample` and `max_bytes` are STALL,
    PING, SAMPLE and MAX_BYTES unless given, as a test gives them."""

    def __init__(self, path: Path, version: str | None = None, stall: float = STALL, ping: float = PING,
                 sample: float = SAMPLE, max_bytes: int = MAX_BYTES) -> None:
        self.path = Path(path)
        self.version = version
        self.stall = stall
        self.ping = ping
        self.sample = sample
        self.max_bytes = max_bytes
        self.dropped = 0
        """Lines that couldn't be written."""
        self._lock = threading.RLock()  # stop() and a stall's write hold it, and write() inside them
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._screen: int | None = None

    @property
    def watching(self) -> bool:
        """Whether the watch's thread runs."""
        return self._thread is not None and self._thread.is_alive()

    def write(self, event: str, **words: Any) -> None:
        """Add a line: the wall time, `event`, palace's version and `words`.
        A line that can't be written is counted in `dropped`."""
        line = {"time": datetime.now().astimezone().isoformat(timespec="seconds"), "event": event,
                "version": self.version, **words}
        try:
            text = json.dumps(line, ensure_ascii=False) + "\n"
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if self.path.stat().st_size > self.max_bytes:
                        os.replace(self.path, self.path.with_name(OLD))
                except FileNotFoundError:
                    pass
                with open(self.path, "a", encoding="utf-8") as file:
                    file.write(text)
        except (OSError, TypeError, ValueError):
            self.dropped += 1

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Watch `loop`, from the thread it runs in (the screen's)."""
        if self.watching:
            return
        self._screen = threading.get_ident()
        self._stop.clear()
        self.write("start", pid=os.getpid(), stall_ms=round(self.stall * 1000), ping_ms=round(self.ping * 1000))
        self._thread = threading.Thread(target=self._watch, args=(loop,), name="stalls", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """End the watch and say how many lines were dropped. A stall still
        going is not written: palace is leaving."""
        if self._thread is None:
            return
        thread, self._thread = self._thread, None
        with self._lock:  # a stall being written ends first; one after it isn't written
            self._stop.set()
        if thread is not threading.current_thread():
            thread.join(timeout=2 * max(self.ping, self.sample))
        self.write("stop", dropped=self.dropped)

    def _sample(self, since: float) -> dict:
        frames = sys._current_frames()
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        own = threading.get_ident()
        return {"at_ms": round((time.monotonic() - since) * 1000),
                "screen": stack(frames.get(self._screen)),  # type: ignore[arg-type]
                "others": {names.get(ident) or str(ident): stack(frame) for ident, frame in frames.items()
                           if ident not in (self._screen, own)}}

    def _watch(self, loop: asyncio.AbstractEventLoop) -> None:
        while not self._stop.wait(self.ping):
            answered = threading.Event()
            sent = time.monotonic()
            try:
                loop.call_soon_threadsafe(answered.set)
            except RuntimeError:  # the loop has closed: palace is leaving
                return
            if answered.wait(self.stall):
                continue
            late = time.monotonic() - sent - self.stall  # how late this very wake-up came
            samples = [self._sample(sent)]
            while True:
                asked = time.monotonic()
                if answered.wait(self.sample):
                    break
                late = max(late, time.monotonic() - asked - self.sample)
                if self._stop.is_set() or loop.is_closed():
                    return
                if len(samples) < SAMPLES:
                    samples.append(self._sample(sent))
            with self._lock:
                if self._stop.is_set():  # kept past stop()'s join, as a loaded machine can (work/187)
                    return
                self.write("stall", ms=round((time.monotonic() - sent) * 1000), late_ms=max(0, round(late * 1000)),
                           samples=samples)
