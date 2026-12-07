#!/usr/bin/env python3
"""Tell a wheel overshoot from a look back (work/173): the gap between a
scroll and the one that undoes it, from hill-ops's event logs.

    python3 audit/gaps.py [--logs DIR]                # the gaps, by part
    python3 audit/gaps.py [--logs DIR] --count List   # usable pairs of one part, a number

It reads every session's log in DIR (hill-ops's `$HILL_STATE_HOME/events`,
else `~/.local/state/hill/events`, as audit/tally.py does) and finds each
reversed pair as tally's signal does (_Signals.see): a `used` whose action
undoes the session's last `used` (OPPOSITE), in the same part, its `time`
within REVERSE_GAP seconds of that one's. So the pairs are the signal's own,
the 707 of finding 2026-11-27-02 among them.

A pair's gap is from the first line's `last_ms`, its run's last notch, to the
second's `ms`, its run's first: hill-ops writes both on a `used` line since
hill-ops da0739b (work/173), as time.monotonic() in ms. A pair whose lines
lack them, the logs from before, or hold something else, or whose gap comes
out negative, is counted as skipped, never guessed from the whole seconds of
`time`. The sample is cut where tally cuts it: a pair is one when its runs'
first notches, in whole seconds, are within REVERSE_GAP, so a look back
longer than about that never shows here.

It prints, for each part (a scroll's part, `List` or `Preview`, and an arrow
key's, `List arrow keys`; a fold's or a zoom's, `List fold`), the pairs with
a gap and those skipped, the gap's quantiles and buckets (BUCKETS), the
notches (`times`) of each side, and the split: an overshoot is undone within
OVERSHOOT_MS by at most OVERSHOOT_NOTCHES notches, anything else a look back.
Those two bands are a first guess, to be judged against the distribution
printed above them, not a finding. `--count PART` prints only the number of
pairs with a gap in PART, for work/173/check. It reads the logs, never writes."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import tally

OVERSHOOT_MS = 1000
"""An undo within this many ms of the run it undoes may be an overshoot..."""
OVERSHOOT_NOTCHES = 2
"""...when it takes at most this many notches. Both a first guess (work/173)."""
BUCKETS = (500, 1000, 2000, 5000)
"""The gap's buckets, in ms: at most each, and past the last."""
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)


def group(part: str, action: str) -> str:
    """The part a pair counts in: a scroll's is its part (`List`), an arrow
    key's `<part> arrow keys`, a fold's or a zoom's `<part> fold`, `<part> zoom`."""
    family = action.split("_")[0]
    if family == "scroll":
        return part
    return f"{part} arrow keys" if family == "cursor" else f"{part} {family}"


def _ms(value) -> int | None:
    return value if type(value) is int else None


def pairs(logs: Path) -> list[dict]:
    """Every reversed pair in the logs in `logs`: `{group, first, second,
    gap}`, `first` and `second` their actions' notches (`times`), `gap` in
    ms or None (skipped), with `why` when it's None."""
    found = []
    for path in sorted(Path(logs).glob("*.jsonl")):
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        last = None  # the session's last `used`: (event, moment)
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("event") != "used":
                continue
            if (moment := tally._instant(event.get("time"))) is None:
                continue
            action, part = event.get("action"), event.get("part")
            if last and tally.OPPOSITE.get(last[0].get("action")) == action and last[0].get("part") == part \
                    and (moment - last[1]).total_seconds() <= tally.REVERSE_GAP:
                before = last[0]
                pair = {"group": group(str(part), str(action)), "action": f"{before.get('action')}>{action}",
                        "first": before.get("times"), "second": event.get("times"), "gap": None}
                end, start = _ms(before.get("last_ms")), _ms(event.get("ms"))
                if end is None or start is None:
                    pair["why"] = "no ms"
                elif start < end:
                    pair["why"] = "negative"
                else:
                    pair["gap"] = start - end
                found.append(pair)
            last = (event, moment)
    return found


def quantile(values: list[int], q: float) -> int:
    """The value at `q` of the sorted `values`, by nearest rank."""
    return values[min(len(values) - 1, max(0, round(q * (len(values) - 1))))]


def is_overshoot(pair: dict) -> bool:
    """Undone within OVERSHOOT_MS by at most OVERSHOOT_NOTCHES notches."""
    notches = pair["second"] if type(pair["second"]) is int else 1
    return pair["gap"] <= OVERSHOOT_MS and notches <= OVERSHOOT_NOTCHES


def summary(found: list[dict]) -> dict[str, dict]:
    """By group: `pairs` with a gap, `skipped` (by why), the gaps' `quantiles`
    and `buckets`, `notches` of each side, and `overshoot` and `look_back`."""
    out: dict[str, dict] = {}
    for name in sorted({p["group"] for p in found}):
        mine = [p for p in found if p["group"] == name]
        usable = [p for p in mine if p["gap"] is not None]
        gaps = sorted(p["gap"] for p in usable)
        buckets = Counter()
        for gap in gaps:
            buckets[next((f"<= {b / 1000:g} s" for b in BUCKETS if gap <= b), f"> {BUCKETS[-1] / 1000:g} s")] += 1
        over = sum(map(is_overshoot, usable))
        out[name] = {
            "pairs": len(usable),
            "skipped": dict(Counter(p["why"] for p in mine if p["gap"] is None)),
            "actions": dict(Counter(p["action"] for p in usable).most_common()),
            "quantiles": {f"p{round(q * 100)}": quantile(gaps, q) for q in QUANTILES} if gaps else {},
            "buckets": {key: buckets[key] for key in
                        [f"<= {b / 1000:g} s" for b in BUCKETS] + [f"> {BUCKETS[-1] / 1000:g} s"]},
            "notches": {side: dict(sorted(Counter(p[side] for p in usable).items(), key=lambda kv: str(kv[0])))
                        for side in ("first", "second")},
            "overshoot": over, "look_back": len(usable) - over,
        }
    return out


def report(by_group: dict[str, dict]) -> str:
    if not by_group:
        return "no reversed pairs in the logs\n"
    lines = [f"overshoot: undone within {OVERSHOOT_MS} ms by at most {OVERSHOOT_NOTCHES} notches "
             "(a first guess: judge it against the gaps)"]
    for name, s in by_group.items():
        skipped = ", ".join(f"{n} {why}" for why, n in s["skipped"].items()) or "none"
        lines.append(f"\n{name}: {s['pairs']} pairs with a gap; skipped: {skipped}")
        if not s["pairs"]:
            continue
        lines.append("  actions: " + ", ".join(f"{a} {n}" for a, n in s["actions"].items()))
        lines.append("  gap ms: " + ", ".join(f"{q} {v}" for q, v in s["quantiles"].items()))
        lines.append("  gap: " + ", ".join(f"{k} {n}" for k, n in s["buckets"].items()))
        for side in ("first", "second"):
            lines.append(f"  notches, {side}: " + ", ".join(f"{k}x {n}" for k, n in s["notches"][side].items()))
        lines.append(f"  overshoot {s['overshoot']}, look back {s['look_back']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--logs", type=Path, default=None, help="the folder of session logs")
    parser.add_argument("--count", metavar="PART", default=None,
                        help="print only the number of pairs with a gap in PART, such as List")
    args = parser.parse_args(argv)
    found = pairs(args.logs or tally._logs())
    if args.count is not None:
        print(sum(1 for p in found if p["group"] == args.count and p["gap"] is not None))
    else:
        sys.stdout.write(report(summary(found)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
