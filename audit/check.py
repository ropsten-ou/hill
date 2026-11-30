#!/usr/bin/env python3
"""A shipped change checked by a script (work/157): the count it should move,
which way, per hour of palace use, over a fixed number of days of use before
it and after it, each session placed on its side by the version it ran.

    python3 audit/check.py [--checks audits/checks.jsonl] [--logs DIR] [--state DIR]
    python3 audit/check.py --rows      # this machine's rows, as tally.py carries them

`audits/checks.jsonl` holds a check a line, keyed by its change, a finding's
or not (Pierre, 2026-11-26, work/157's Decide):

    {"id", "item", "fix": {"hill": sha, "hill-ops": sha}, "count": [kind, key],
     "way": "down"|"up", "per": "hours", "n": 14, "ceiling": day, "finding": id|null,
     "verdict": null}

`count` is a (kind, key) of audit/tally.py's uses(), read from an event's own
fields, so a name in a tip, a command's words or a line that isn't JSON counts
for nothing. Name a control rather than an action where the action mixes ways
(the idle restart's `restart` by `idle` is its own row of docs/actions.md).

A session is placed by the versions it ran: palace's from its `hello` (a
`:restart` says hello again, so a session can hold a side of each), hill-ops's
from its `start`. A version holds the fix when `git merge-base --is-ancestor`
says so, the test `hill-ops running` makes; `-dirty` is read as its commit and
`<tag>-<n>-g<sha>` as its sha. With no version (every session before
2026-11-18), a session is before when it started before the fix's commit, else
left out; a fix in two repos is after only when both hold theirs, and a session
that holds one is left out. Left-out events are a row of side null, counted.

A unit is a machine-day of a side, `{check, host, day, side, count, hours}`,
`hours` the active hours of palace that day on that side, an hour that holds a
use of yours (YOURS; a `used` by `idle` is not): picks cluster by
machine-day (work/155/power.py), so the spread is the units'. A side is the
`n` days nearest the change. Its rate is count per hour, its standard error
the ratio estimate over the units; the smallest change `n` days a side can
show is POWER x sqrt(2) x the before's error (80% power, 5% two-sided), said
from the before alone, before the after exists. The verdict, once the after
has `n` days, or at the ceiling on what there is (said so): moved as expected
or moved the other way when the difference is past Z errors, else no change it
could show, with the smallest it could.

The event logs go after 30 days, so the nightly keeps each check's rows, both
machines', in `<state>/<id>.json` (keep()): a day stays once its logs are
gone, and a reading with fewer hours (a day half aged out) never replaces one
with more. The Mac's rows reach the machine that audits in its tally (`checks`, beside
`picks`). A line with a verdict, which the judging run copies in, is judged no
more. Reads the logs and repos, writes only the state."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tally  # noqa: E402

HILL = Path(__file__).resolve().parents[1]
REPOS = {"hill": HILL, "hill-ops": HILL.parent / "hill-ops"}
"""Each repo a fix can be in, and where its checkout is on this machine."""

N = 14
"""Days of use a side, when a check doesn't say."""

MIN_UNITS = 4
"""Fewer days than this on a side give no spread to judge by."""

POWER = 2.8
"""Standard errors of a difference that 80% power at 5% two-sided needs."""

Z = 1.96
"""Standard errors past which a difference is read as a move."""

SIDES = ("before", "after")

YOURS = {"used", "command", "command.open", "settings.open", "settings.changed", "help.open", "tree.open",
         "tree", "claude.open", "claude.ask", "overview.pick", "over"}
"""The events that are a use of yours: an hour of palace counts only with one,
and never a `used` by `idle`, so the idle restart, which acts while you're
away, adds no hours to the side after it."""


def loads(text: str) -> list[dict]:
    """The checks of a checks.jsonl, its lines that aren't a check left out."""
    out = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("id") and isinstance(row.get("fix"), dict) \
                and isinstance(row.get("count"), list) and len(row["count"]) == 2:
            out.append(row)
    return out


def _commit(version) -> str | None:
    """The commit a logged version names: `-dirty` its commit, `<tag>-<n>-g<sha>` its sha."""
    if not isinstance(version, str) or not version.strip():
        return None
    version = version.strip().removesuffix("-dirty")
    if found := re.search(r"-g([0-9a-f]{7,40})$", version):
        return found.group(1)
    return version


class Holds:
    """Whether a commit holds a fix, and when the fix was committed, by git in
    each repo's checkout; None where git can't say (a commit it doesn't know)."""

    def __init__(self, repos: dict[str, Path]):
        self.repos = repos
        self._held: dict[tuple, bool | None] = {}
        self._when: dict[tuple, datetime | None] = {}

    def _git(self, repo: str, *args: str) -> subprocess.CompletedProcess | None:
        path = self.repos.get(repo)
        if path is None or not Path(path).is_dir():
            return None
        try:
            return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def __call__(self, repo: str, fix: str, commit: str) -> bool | None:
        key = (repo, fix, commit)
        if key not in self._held:
            done = self._git(repo, "merge-base", "--is-ancestor", fix, commit)
            self._held[key] = None if done is None else {0: True, 1: False}.get(done.returncode)
        return self._held[key]

    def when(self, repo: str, fix: str) -> datetime | None:
        key = (repo, fix)
        if key not in self._when:
            done = self._git(repo, "show", "-s", "--format=%cI", fix)
            self._when[key] = tally._instant(done.stdout.strip()) if done and not done.returncode else None
        return self._when[key]


def side(versions: dict[str, str | None], started: datetime, fix: dict[str, str], holds: Holds) -> str | None:
    """`before`, `after`, or None where the versions can't place it."""
    marks = []
    for repo, sha in fix.items():
        commit = _commit(versions.get(repo))
        if commit is None:
            when = holds.when(repo, sha)
            marks.append(False if when is not None and started < when else None)
        else:
            marks.append(holds(repo, sha, commit))
    if None in marks or not marks:
        return None
    if all(marks):
        return "after"
    return "before" if not any(marks) else None


def rows(logs: Path, host: str, check: dict, holds: Holds) -> list[dict]:
    """This machine's units for one check, from the event logs in `logs`."""
    want = tuple(check["count"])
    units: dict[tuple, dict] = {}
    for path in sorted(Path(logs).glob("*.jsonl")):
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        palace, versions, started, waiting = False, {}, None, []

        def place(event: dict, moment: datetime) -> None:
            where = side(versions, started, check["fix"], holds)
            day = str(event["time"])[:10]
            unit = units.setdefault((day, where), {"check": check["id"], "host": host, "day": day, "side": where,
                                                   "count": 0, "hours": set()})
            if event.get("event") in YOURS and event.get("by") != "idle":
                unit["hours"].add(moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H"))
            unit["count"] += sum(n for kind, key, _, n in tally.uses(event) if (kind, key) == want)

        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or (moment := tally._instant(event.get("time"))) is None:
                continue
            if event.get("event") in tally.TRACE:
                continue
            if event.get("event") == "start":
                for held in waiting:
                    place(*held)  # a palace that never said hello: placed without its version
                palace = event.get("command") in tally.PALACE
                versions, started, waiting = {"hill-ops": event.get("version")}, moment, []
            elif event.get("event") == "hello" and event.get("app") == "palace" and palace:
                versions["hill"], started = event.get("version"), moment
                for held in waiting:
                    place(*held)  # the start's events ran the palace this hello names
                waiting = []
            if not palace or started is None:
                continue
            if "hill" not in versions:
                waiting.append((event, moment))  # palace hasn't said hello yet
                continue
            place(event, moment)
        for held in waiting:
            place(*held)
    return [{**unit, "hours": len(unit["hours"])} for _, unit in sorted(units.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))
            if unit["hours"]]  # a day with no use of yours is no day of use


def keep(state: Path, check_id: str, new: list[dict]) -> list[dict]:
    """Add `new` rows to the check's kept ones in `state` and return them all:
    a row per host, day and side, a reading with more hours replacing one with
    fewer, so a day outlives its logs and a half aged-out one stays whole."""
    path = Path(state) / f"{check_id}.json"
    try:
        kept = json.loads(path.read_text())
    except (OSError, ValueError):
        kept = []
    rows_by = {(r.get("host"), r.get("day"), r.get("side")): r for r in kept if isinstance(r, dict)}
    for row in new:
        key = (row.get("host"), row.get("day"), row.get("side"))
        if key not in rows_by or row.get("hours", 0) >= rows_by[key].get("hours", 0):
            rows_by[key] = {**row, "check": check_id}
    out = sorted(rows_by.values(), key=lambda r: (str(r.get("day")), str(r.get("host")), str(r.get("side"))))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".tmp").write_text(json.dumps(out, indent=1) + "\n")
    os.replace(path.with_suffix(".tmp"), path)
    return out


def _rate(units: list[dict]) -> dict | None:
    if not units:
        return None
    count, hours, k = sum(u["count"] for u in units), sum(u["hours"] for u in units), len(units)
    rate = count / hours if hours else 0.0
    se = None
    if k >= MIN_UNITS and hours:
        mean = hours / k
        variance = sum((u["count"] - rate * u["hours"]) ** 2 for u in units) / (k - 1) / (k * mean ** 2)
        se = variance ** 0.5
    return {"days": k, "first": units[0]["day"], "last": units[-1]["day"], "count": count, "hours": hours,
            "rate": round(rate, 3), "se": None if se is None else round(se, 3), "_se": se, "_rate": rate}


def judge(check: dict, units: list[dict], now: datetime) -> dict:
    """The check's sides, its price and its verdict from its kept rows."""
    n = int(check.get("n") or N)
    order = lambda u: (str(u["day"]), str(u["host"]))  # noqa: E731
    before = sorted((u for u in units if u.get("side") == "before"), key=order)[-n:]
    after = sorted((u for u in units if u.get("side") == "after"), key=order)[:n]
    left = sum(u.get("count", 0) for u in units if u.get("side") not in SIDES)
    b, a = _rate(before), _rate(after)
    price = None
    if b and b["_se"] is not None:
        smallest = POWER * 2 ** 0.5 * b["_se"]
        price = {"rate": round(smallest, 3), "percent": round(100 * smallest / b["_rate"]) if b["_rate"] else None}
    ceiling = tally._instant(check.get("ceiling")) if check.get("ceiling") else None
    late = ceiling is not None and now >= ceiling
    verdict, said = None, []
    if b:
        said.append(f"before {b['days']} days ({b['first']}..{b['last']}), {b['rate']} an hour of use")
    if a:
        said.append(f"after {a['days']} days ({a['first']}..{a['last']}), {a['rate']}")
    ready = a is not None and (a["days"] >= n or late) and b is not None \
        and b["_se"] is not None and a["_se"] is not None
    if not ready:
        said.append(f"waiting: {a['days'] if a else 0} of {n} days after" + ("" if b and b["days"] >= n
                                                                            else f", {b['days'] if b else 0} of {n} before"))
    else:
        diff = a["_rate"] - b["_rate"]
        se = (a["_se"] ** 2 + b["_se"] ** 2) ** 0.5
        moved = abs(diff) > Z * se if se else diff != 0
        expected = diff < 0 if check.get("way", "down") == "down" else diff > 0
        verdict = ("moved as expected" if expected else "moved the other way") if moved else "no change it could show"
        said.append(f"{verdict}: {diff:+.3f} an hour (±{se:.3f})")
        if not moved and price:
            said.append(f"the smallest it could show: {price['rate']}" + (f" ({price['percent']}%)" if price["percent"] is not None else ""))
        if a["days"] < n:
            said.append(f"at the ceiling, {check.get('ceiling')}, on {a['days']} of {n} days after")
    if price and not ready:
        said.append(f"the smallest change {n} days a side could show: {price['rate']}"
                    + (f" ({price['percent']}%)" if price["percent"] is not None else ""))
    if left:
        said.append(f"{left} counted left out (a version that can't be placed)")
    strip = lambda r: None if r is None else {k: v for k, v in r.items() if not k.startswith("_")}  # noqa: E731
    return {"id": check["id"], "count": check["count"], "way": check.get("way", "down"), "n": n,
            "before": strip(b), "after": strip(a), "left": left, "price": price, "verdict": verdict,
            "said": "; ".join(said)}


def night(checks: list[dict], state: Path, logs: Path, host: str, theirs: list[dict], now: datetime,
          holds: Holds | None = None) -> list[dict]:
    """Each open check judged from this machine's rows and `theirs` (the Mac's
    tally's `checks`), all kept in `state` first. A line with a verdict is done."""
    holds = holds or Holds(REPOS)
    out = []
    for check in checks:
        if check.get("verdict"):
            continue
        here = rows(logs, host, check, holds)
        there = [r for r in theirs if isinstance(r, dict) and r.get("check") == check["id"]]
        out.append(judge(check, keep(state, check["id"], here + there), now))
    return out


def open_rows(checks: Path, logs: Path, host: str) -> list[dict]:
    """This machine's rows for every open check in `checks`, for tally.py to carry."""
    try:
        lines = loads(checks.read_text())
    except OSError:
        return []
    holds = Holds(REPOS)
    return [row for check in lines if not check.get("verdict") for row in rows(logs, host, check, holds)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--checks", type=Path, default=HILL / "audits" / "checks.jsonl")
    parser.add_argument("--logs", type=Path, default=None, help="the folder of session logs")
    parser.add_argument("--state", type=Path, default=None,
                        help="kept rows to judge with this machine's (read, never written here)")
    parser.add_argument("--rows", action="store_true", help="print this machine's rows and stop")
    args = parser.parse_args(argv)
    logs = args.logs or tally._logs()
    host = tally.socket.gethostname().split(".")[0]
    here = open_rows(args.checks, logs, host)
    if args.rows:
        json.dump(here, sys.stdout, indent=1)
        sys.stdout.write("\n")
        return 0
    now = datetime.now(timezone.utc)
    try:
        lines = loads(args.checks.read_text())
    except OSError:
        lines = []
    for check in lines:
        if check.get("verdict"):
            print(f"{check['id']}: {check['verdict']} (in the line)")
            continue
        mine = [r for r in here if r["check"] == check["id"]]
        kept = []
        if args.state:
            try:
                kept = json.loads((args.state / f"{check['id']}.json").read_text())
            except (OSError, ValueError):
                kept = []
        merged = {(r.get("host"), r.get("day"), r.get("side")): r for r in kept}
        for row in mine:
            key = (row["host"], row["day"], row["side"])
            if key not in merged or row["hours"] >= merged[key].get("hours", 0):
                merged[key] = row
        print(f"{check['id']}: {judge(check, list(merged.values()), now)['said']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
