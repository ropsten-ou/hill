#!/usr/bin/env python3
"""Read palace's record of its own stalls (work/181; src/hill/stalls.py
writes it and says what each line holds).

    python3 audit/stalls.py [--file FILE]                           # by version: reloads, stalls
    python3 audit/stalls.py [--file FILE] --count reload [--version SHA]   # a number, for a check

FILE is `stalls.jsonl` in palace's state folder ($PALACE_STATE_HOME, else
$XDG_STATE_HOME/palace, else ~/.local/state/palace); `stalls-old.jsonl`
beside it, the lines set aside when the file grew, is read first.

For each version of palace, in the order first seen, it prints the reloads:
how many, their ms (median, 9 in 10 under, longest), how many took over
OVER_MS, who called them, the median ms of each phase, how many notes
differed from the read before, and how reloads bunch (the seconds between
one and the next), and of the reloads nothing of yours asked for (OUTSIDE)
whose line says how long your hand had been still (`idle`), how many ran
within HAND_MS of your last key, click or wheel notch, by caller (a
`check_claude` one may follow your own click on a session). Then the inputs that
waited LATE_MS or more for palace (`late` lines): how many, how long, of
which kind, and how many within BESIDE seconds of a reload line. Then the
stalls, grouped by what the screen's thread was in at the first sample
(where()):

- `palace not running`: the watch's own wake-ups were late by most of the
  stall (LATE of it), so the process was paused or something held the
  interpreter; the stacks don't say why.
- `idle, <thread> in <frame>`: the screen's thread sat in its loop while the
  ping waited; the other threads in palace's code are named.
- `<file>:<function>`: palace's innermost frame of `app.py` on the screen's
  thread, else its innermost frame in palace's code, else the innermost
  frame: `app:reload` is the re-read itself, `app:build_tree` the redraw.

A line that isn't JSON, isn't an object, or is a `reload`, a `stall` or a
`late` without its ms (or a stall without samples) is skipped and counted, never
guessed. `--count EVENT` prints only how many lines of that event there are,
of versions starting with SHA when given. Reads only."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = "stalls.jsonl"
OLD = "stalls-old.jsonl"
OVER_MS = 300  # src/hill/stalls.py's STALL: a reload this long is felt
LATE = 0.8  # the share of a stall the watch itself was late for it to read "palace not running"
NEAR = 5  # seconds: a reload this soon after the one before is of the same burst
HAND_MS = 2000  # a reload this soon after a key, a click or a wheel notch ran under your hands
LATE_MS = 100  # src/hill/stalls.py's LATE: an input that waited this long is a `late` line
OUTSIDE = ("_changed_outside", "_git_changed", "check_claude")  # the reloads nothing of yours asked for
BESIDE = 1  # seconds: a late input this near a reload line waited for that reload
IDLE = {"select", "poll", "control", "_run_once", "run_forever"}  # the loop waiting, in selectors and asyncio


def default_file() -> Path:
    if env := os.environ.get("PALACE_STATE_HOME"):
        return Path(env) / FILE
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "palace" / FILE


def own_files() -> set[str]:
    """The names palace's code has in a frame (stalls.stack): its modules, and mdvault."""
    return {path.stem for path in (ROOT / "src" / "hill").glob("*.py")} - {"__init__"} | {"mdvault", "hill"}


def read(path: Path) -> tuple[list[dict], int]:
    """The lines of OLD and `path`, in order, and how many were skipped."""
    lines, skipped = [], 0
    for file in (path.with_name(OLD), path):
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in text.splitlines():
            if not raw.strip():
                continue
            try:
                line = json.loads(raw)
            except ValueError:
                skipped += 1
                continue
            if not isinstance(line, dict) or not isinstance(line.get("event"), str):
                skipped += 1
            elif line["event"] in ("reload", "stall", "late") and not _number(line.get("ms")):
                skipped += 1
            elif line["event"] == "stall" and not _samples(line):
                skipped += 1
            else:
                lines.append(line)
    return lines, skipped


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _samples(line: dict) -> list[dict]:
    samples = line.get("samples")
    if not isinstance(samples, list):
        return []
    return [s for s in samples if isinstance(s, dict) and isinstance(s.get("screen"), list)]


def _name(frame: object) -> str:
    """`file:function` of a frame, without its line."""
    return ":".join(str(frame).split(":")[:2])


def _file(frame: object) -> str:
    return str(frame).split(":")[0]


def _own(frames: list, own: set[str]) -> str | None:
    """palace's innermost frame of app.py among `frames`, else its innermost in palace's code."""
    for wanted in ({"app"}, own):
        for frame in frames:
            if _file(frame) in wanted:
                return _name(frame)
    return None


def where(line: dict, own: set[str]) -> str:
    """What a stall was in, from its first sample (see the module)."""
    late = line.get("late_ms")
    if _number(late) and late >= LATE * line["ms"]:
        return "palace not running"
    first = _samples(line)[0]
    screen = first["screen"]
    if not screen:
        return "unknown"
    if str(screen[0]).split(":")[1:2] and str(screen[0]).split(":")[1] in IDLE:
        others = first.get("others") if isinstance(first.get("others"), dict) else {}
        busy = sorted(f"{name} in {found}" for name, frames in others.items()
                      if isinstance(frames, list) and (found := _own(frames, own)))
        return "idle, " + ", ".join(busy) if busy else "idle"
    return _own(screen, own) or _name(screen[0])


def quantile(values: list[float], share: float) -> float:
    """The value `share` of them are at or under (nearest rank)."""
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(share * len(ordered) + 0.5) - 1))]


def _ms(values: list[float]) -> str:
    return (f"median {statistics.median(values):.0f} ms, 9 in 10 under {quantile(values, 0.9):.0f}, "
            f"longest {max(values):.0f}")


def _time(line: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(str(line.get("time")))
    except ValueError:
        return None


def report(lines: list[dict], skipped: int, path: Path) -> str:
    own = own_files()
    out = [f"{path}: {len(lines)} lines" + (f", skipped {skipped} lines" if skipped else "")]
    if not lines:
        out[0] = f"{path}: no lines" + (f", skipped {skipped} lines" if skipped else "")
    versions: dict[str, list[dict]] = {}
    for line in lines:
        versions.setdefault(str(line.get("version")), []).append(line)
    for version, rows in versions.items():
        times = [t for t in map(_time, rows) if t is not None]
        span = f"  ({min(times):%Y-%m-%d %H:%M} to {max(times):%Y-%m-%d %H:%M})" if times else ""
        out.append(f"version {version}{span}")
        reloads = [row for row in rows if row["event"] == "reload"]
        out.append(f"  reloads {len(reloads)}" + (f": {_ms([r['ms'] for r in reloads])}; over {OVER_MS} ms: "
                                                  f"{sum(1 for r in reloads if r['ms'] > OVER_MS)}" if reloads
                                                  else f"; over {OVER_MS} ms: 0"))
        if reloads:
            callers: dict[str, list[float]] = {}
            for row in reloads:
                callers.setdefault(str(row.get("why")), []).append(row["ms"])
            out.append("    who called: " + "; ".join(
                f"{why} {len(ms)} (median {statistics.median(ms):.0f} ms)"
                for why, ms in sorted(callers.items(), key=lambda item: -len(item[1]))))
            phases: dict[str, list[float]] = {}
            for row in reloads:
                for phase, ms in (row.get("phases") or {}).items() if isinstance(row.get("phases"), dict) else ():
                    if _number(ms):
                        phases.setdefault(phase, []).append(ms)
            if phases:
                out.append("    phases, median ms: " + "  ".join(
                    f"{phase} {statistics.median(ms):.0f}" for phase, ms in phases.items()))
            differ = [sum(row.get(key, 0) for key in ("changed", "added", "removed") if _number(row.get(key)))
                      for row in reloads]
            out.append(f"    notes that differed from the read before: median {statistics.median(differ):.0f}, "
                       f"most {max(differ)}; none: {sum(1 for n in differ if n == 0)}")
            at = [t for t in map(_time, reloads) if t is not None]
            gaps = [(b - a).total_seconds() for a, b in zip(at, at[1:])]
            if gaps:
                out.append(f"    seconds to the next reload: median {statistics.median(gaps):.0f}; "
                           f"within {NEAR} s of the one before: {sum(1 for gap in gaps if gap <= NEAR)}")
            say = [row for row in reloads if "idle" in row and row.get("why") in OUTSIDE]
            if say:
                under = [row for row in say if _number(row["idle"]) and row["idle"] < HAND_MS]
                who = Counter(str(row.get("why")) for row in under)
                out.append(f"    within {HAND_MS // 1000} s of your last key, click or notch: {len(under)} of {len(say)} "
                           "reloads from outside that say"
                           + (f" (median {statistics.median(row['ms'] for row in under):.0f} ms; "
                              + ", ".join(f"{why} {n}" for why, n in who.most_common()) + ")" if under else ""))
        late = [row for row in rows if row["event"] == "late"]
        if late:
            kinds = Counter(str(row.get("kind")) for row in late)
            at = [t for t in map(_time, reloads) if t is not None]
            beside = sum(1 for t in map(_time, late)
                         if t is not None and any(abs((t - r).total_seconds()) <= BESIDE for r in at))
            out.append(f"  inputs that waited {LATE_MS} ms or more: {len(late)}: {_ms([row['ms'] for row in late])}; "
                       + ", ".join(f"{kind} {kinds[kind]}" for kind in ("key", "click", "wheel") if kinds[kind])
                       + f"; within {BESIDE} s of a reload: {beside}")
        stalls = [row for row in rows if row["event"] == "stall"]
        out.append(f"  stalls {len(stalls)}" + (f": {_ms([s['ms'] for s in stalls])}" if stalls else ""))
        groups: dict[str, list[float]] = {}
        for row in stalls:
            groups.setdefault(where(row, own), []).append(row["ms"])
        for place, ms in sorted(groups.items(), key=lambda item: -sum(item[1])):
            out.append(f"    {len(ms)}  {place}  (median {statistics.median(ms):.0f} ms, longest {max(ms):.0f})")
        dropped = sum(row.get("dropped", 0) for row in rows if row["event"] == "stop" and _number(row.get("dropped")))
        if dropped:
            out.append(f"  lines palace couldn't write: {dropped}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=None)
    parser.add_argument("--count", metavar="EVENT")
    parser.add_argument("--version", metavar="SHA", default="")
    args = parser.parse_args(argv)
    path = args.file or default_file()
    lines, skipped = read(path)
    if args.count:
        print(sum(1 for line in lines if line["event"] == args.count
                  and str(line.get("version") or "").startswith(args.version)))
        return 0
    print(report(lines, skipped, path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
