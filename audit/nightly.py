"""The usability audit's nightly run (work item 082): when palace or
hill-ops changed since the last audit, render palace's screens, diff them
with the last audit's, count how it was used, and add a line to the audit
log, which wakes the judging step.

    python3 audit/nightly.py [--date DAY] [--force] [--project PATH]

It runs nightly from `deploy/<machine>/palace-audit.timer`. In order:

- First, every night, a change or none: the picks in the list since the
  night before, this machine's and those in the Mac's tally, are added to
  `picks.jsonl` beside the audit log (audit/picks.py), keyed so that none
  counts twice; work/113 waits on a count of its finds (work/150).
- The last audit is the audit log's last line before today; its commits
  of hill and hill-ops are where "since" starts, and its screens are in
  `audits/<its day>/screens/`. With none, tonight is the first: it
  renders a baseline and has no diff.
- A change is a commit in either repository that touches something other
  than `work/` and `audits/`: a work item written back, or a report
  committed, is not a change to palace. With none, it stops there.
- `load-guard.py --busy` must pass (busy cores under 6); it asks again
  every few minutes, and gives up after an hour, with no log line.
- It renders into `audits/<day>/screens/` (gitignored), and diffs each
  text screen with the last audit's into `audits/<day>/screens.diff`.
  When `audit/render.py` changed, the sample or the sizes may have too,
  so a diff would show the renderer's change, not palace's: that night
  is a new baseline, without a diff, and `audit.json` says so.
- `audits/<day>/changes.md` holds the commits since the last audit, and
  the diff of hill's README, DESIGN.md and docs/, which say what changed
  for the user.
- It counts this machine's event logs and the prompts in its Claude
  Code transcripts, by a list of words (audit/tally.py), split at each
  screen's last accepted finding's item done (`audits/findings.jsonl`:
  `screen`, `verdict` "accepted" and `done`, an instant), and adds the
  Mac's tally when one is in the state folder from the last two days.
  The Mac's sync puts it there, tallied with the same findings
  (`tally.py --findings`), so the two split alike.
- Then it re-grades `audits/findings.jsonl` from that tally into
  `audits/<day>/regraded.jsonl` (audit/regrade.py): every open finding's
  counts, usage and grade, read from the tally. The judging run (work/086)
  writes the ledger from it, and needs no program of its own to run. A row
  it can't re-grade stays as it was, its error in `audit.json`'s
  `regrade`, `{rows, errors}` (null with no ledger, or another project's
  audit), and `picks`, what the first step added and the ledger's picks
  and finds after it.
- Last, `audits/<day>/audit.json`, and its line in the audit log,
  `~/.local/state/palace-audit/log.jsonl`; `line` in both is its number
  there.

Another project's audit: `--project PATH` reads
`PATH/audit/audit.json`, `{name, watch, renderer, docs, render, log}`:
a change is a commit touching a path in `watch` (not everything but
work/ and audits/, as palace's), the renderer's paths make a baseline
night, `docs` are what `changes.md` diffs, `render` runs in the project's
folder with the screens' folder last, and the log is
`~/.local/state/<log>/log.jsonl`. It writes `PATH/audits/<day>/`, with no
tally: the project's usage isn't in hill-ops's logs. Its log lines and
`audit.json` hold `project` and `heads` (`{name: commit}`, `-` as `_`), not
`hill` and `hill_ops`.

It never fetches or pulls (projects-sync.timer does), never commits, and
reads hill and hill-ops (or the project) at their HEAD. Exit 0 when it audited or there
was nothing to audit, 1 when it couldn't."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import check  # noqa: E402
import picks  # noqa: E402
import regrade  # noqa: E402
import tally  # noqa: E402

HILL = Path(__file__).resolve().parents[1]
HILL_OPS = HILL.parent / "hill-ops"

NOT_PALACE = ("work", "audits")
"""Folders whose commits don't change palace: its work items, and the
audit's own reports."""

RENDERER = "audit/render.py"
"""The renderer and its sample: when it changes, the screens can't be
compared with the last audit's."""

DOCS = ("README.md", "DESIGN.md", "docs")
"""What hill's commits say changed for the user."""

MAC_FRESH = timedelta(days=2)


def _state() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "palace-audit"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def changes(repo: Path, base: str | None, watch: list[str] | None = None) -> list[str]:
    """The commits since `base` that change more than work items and
    reports (or, given `watch`, that touch one of its paths), one line
    each, newest first; none when `base` is None (a first audit has
    nothing to compare)."""
    if base is None:
        return []
    paths = list(watch) if watch else [".", *(f":(exclude){folder}" for folder in NOT_PALACE)]
    return _git(repo, "log", "--format=%h %ad %s", "--date=short", f"{base}..HEAD", "--", *paths).splitlines()


def audited(log: Path, keys: tuple[str, ...] = ("hill", "hill_ops")) -> list[dict]:
    """The audit log's lines. The log, not audits/<day>/audit.json, is
    where the last audit is read from: a runner reset can take a
    committed audit.json out of the tree, never the log or the screens,
    which git doesn't hold."""
    if not log.is_file():
        return []
    rows = []
    for line in log.read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("date") and all(_head(row, key) for key in keys):
            rows.append(row)
    return rows


def _head(row: dict, key: str) -> str | None:
    """A log line's commit of one repository: palace's lines hold `hill`
    and `hill_ops`, a project's `heads`."""
    return row.get(key) or (row.get("heads") or {}).get(key)


def last_audit(log: Path, audits: Path, today: str,
               keys: tuple[str, ...] = ("hill", "hill_ops")) -> tuple[Path, dict] | None:
    """The newest audit before today: its folder and its log line."""
    before = [row for row in audited(log, keys) if row["date"] < today]
    return (audits / before[-1]["date"], before[-1]) if before else None


def screen_diff(before: Path, after: Path) -> tuple[str, list[str]]:
    """A unified diff of the text screens, and the names of those that
    differ, came or went."""
    out, differ = [], []
    names = sorted({p.name for p in before.glob("*.txt")} | {p.name for p in after.glob("*.txt")})
    for name in names:
        a = (before / name).read_text() if (before / name).is_file() else ""
        b = (after / name).read_text() if (after / name).is_file() else ""
        if a != b:
            differ.append(name)
            out += difflib.unified_diff(a.splitlines(True), b.splitlines(True), f"before/{name}", f"after/{name}")
    return "".join(out), differ



def mac_tally(path: Path, now: datetime) -> tuple[dict | None, str]:
    """The Mac's tally if it is there, of this tally's shape (the Mac's
    hill a commit ahead or behind may not be) and from the last two days,
    by the `until` written in it, and why not otherwise."""
    if not path.is_file():
        return None, f"none at {path}"
    try:
        one = json.loads(path.read_text())
    except ValueError:
        return None, f"unreadable: {path}"
    until = tally._instant(one.get("until")) if isinstance(one, dict) else None
    if until is None:
        return None, f"no until in {path}"
    if one.get("format") != tally.FORMAT:
        return None, f"format {one.get('format')}, not {tally.FORMAT}: {path}"
    if now - until > MAC_FRESH:
        return None, f"stale: until {one['until']}"
    return one, f"until {one['until']}"


def wait_for_cores(guard: list[str], tries: int, pause: float) -> bool:
    for attempt in range(tries):
        if subprocess.run(guard).returncode == 0:
            return True
        if attempt + 1 < tries:
            time.sleep(pause)
    return False


def docs_diff(repo: Path, base: str, docs: tuple[str, ...] | list[str] = DOCS) -> str:
    return _git(repo, "diff", f"{base}..HEAD", "--", *docs)


def regrade_ledger(ledger: Path, folder: Path, day: str) -> dict | None:
    """Re-grade the findings ledger from tonight's `tally.json` into
    `regraded.jsonl` beside it (audit/regrade.py), so the judging run reads
    the counts rather than running a program (work/086). -> {rows, errors},
    or None with no ledger."""
    if not ledger.is_file():
        return None
    out, errors = regrade.regrade(ledger.read_text().splitlines(),
                                  regrade.loads((folder / "tally.json").read_text()), day)
    (folder / "regraded.jsonl").write_text("".join(line + "\n" for line in out))
    return {"rows": len(out), "errors": errors}


def target(args: argparse.Namespace) -> dict:
    """What tonight audits: palace (hill and hill-ops, hill's renderer,
    the tally) by default, or the project `--project` names, from its
    audit/audit.json."""
    if args.project is None:
        return {"name": "palace", "repos": {"hill": args.hill, "hill_ops": args.hill_ops}, "home": args.hill,
                "watch": None, "renderer": [RENDERER], "docs": list(DOCS), "render": args.render, "tally": True}
    config = json.loads((args.project / "audit" / "audit.json").read_text())
    name = config["name"]
    return {"name": name, "repos": {name.replace("-", "_"): args.project}, "home": args.project,
            "watch": config["watch"], "renderer": config["renderer"], "docs": config["docs"],
            "render": config["render"], "tally": False, "log": config["log"]}


def run(args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    today = args.date or date.today().isoformat()
    aim = target(args)
    repos, home, keys = aim["repos"], aim["home"], tuple(aim["repos"])
    audits = home / "audits"
    folder = audits / today
    if aim["tally"]:
        # Before every gate: the ledger 113 counts on grows on a night with
        # nothing to audit too (work/150).
        mac, mac_said = mac_tally(args.mac_tally, now)
        added = picks.record(args.log.parent / "picks.jsonl",
                             picks.rows(args.logs, tally.socket.gethostname().split(".")[0], now - timedelta(days=30), now)
                             + ((mac or {}).get("picks") or []))
        print(f"picks: {added['added']} new; {added['finds']} finds of {added['picks']} picks in "
              f"{args.log.parent / 'picks.jsonl'}")
        # And each open check's rows, kept before the logs drop them (work/157).
        try:
            lines = check.loads((audits / "checks.jsonl").read_text())
        except OSError:
            lines = []
        judged = check.night(lines, args.log.parent / "checks", args.logs, tally.socket.gethostname().split(".")[0],
                             (mac or {}).get("checks") or [], now,
                             holds=check.Holds({"hill": repos["hill"], "hill-ops": repos["hill_ops"]}))
        for one in judged:
            print(f"check {one['id']}: {one['said']}")
    if any(row["date"] == today for row in audited(args.log, keys)) and not args.force:
        print(f"audited already today: {args.log}")
        return 0
    heads = {key: head(repo) for key, repo in repos.items()}
    last = last_audit(args.log, audits, today, keys)
    base = {key: _head(last[1], key) for key in keys} if last else {}
    since = {key: changes(repo, base.get(key), aim["watch"]) for key, repo in repos.items()}
    if last and not any(since.values()):
        print(f"nothing changed since {last[0].name} ("
              + ", ".join(f"{key.replace('_', '-')} {heads[key][:7]}" for key in keys) + ")")
        return 0
    if not wait_for_cores(args.load_guard, args.tries, args.pause):
        print(f"machine busy after {args.tries} tries; no audit tonight", file=sys.stderr)
        return 1
    first = keys[0]
    renderer_changed = bool(last) and bool(_git(home, "diff", "--name-only", f"{base[first]}..HEAD", "--",
                                                *aim["renderer"]).strip())
    screens = folder / "screens"
    done = subprocess.run([*aim["render"], str(screens)], cwd=home)
    if done.returncode != 0 or not (screens / "screens.json").is_file():
        print(f"render failed ({done.returncode}); no audit tonight", file=sys.stderr)
        return 1
    differ: list[str] = []
    if last and not renderer_changed:
        text, differ = screen_diff(last[0] / "screens", screens)
        (folder / "screens.diff").write_text(text)
    # generated: true keeps it out of the 20 KB budget for documents
    # (~/.claude/hooks/doc-size.py): a night's docs diff can run long (work/107).
    lines = ["---", "generated: true", "---", f"# Changes since {last[0].name if last else 'the start'}", ""]
    for key in keys:
        lines += [f"## {key.replace('_', '-')}", ""] + [f"- {line}" for line in since[key]] + ([] if since[key] else ["None."]) + [""]
    if last:
        lines += [f"## {first.replace('_', '-')}'s " + ", ".join(aim["docs"]), "", "```diff",
                  docs_diff(home, base[first], aim["docs"]).rstrip(), "```", ""]
    (folder / "changes.md").write_text("\n".join(lines))
    if aim["tally"]:
        cut = tally.splits(audits / "findings.jsonl")
        here = tally.tally(args.logs, now, 30, {screen: tally._instant(at) for screen, at in cut.items()},
                           transcripts=tally._transcripts())
        counts = tally.merge([here, mac]) if mac else here
        counts.pop("picks", None)  # the rows are the ledger's; tally.json is committed every night
        counts.pop("checks", None)  # kept in the state's checks/, judged into checks.json
        (folder / "checks.json").write_text(json.dumps(judged, indent=1, ensure_ascii=False) + "\n")
        (folder / "tally.json").write_text(json.dumps(counts, indent=1, ensure_ascii=False) + "\n")
        counted = here["hosts"] + (mac["hosts"] if mac else [])
        regraded = regrade_ledger(audits / "findings.jsonl", folder, today)
    else:
        cut, counted, mac_said, regraded, added = {}, [], f"no tally for {aim['name']}", None, None
    record = {"date": today, "at": now.strftime("%Y-%m-%dT%H:%MZ")}
    record.update(heads if aim["tally"] else {"project": aim["name"], "heads": heads})
    record.update({
        "since": last[0].name if last else None, "first": last is None,
        "commits": {key: len(commits) for key, commits in since.items()},
        "renderer_changed": renderer_changed,
        "differ": differ, "diff": bool(last) and not renderer_changed,
        "splits": cut, "tally": counted, "mac": mac_said, "regrade": regraded,
    })
    if added is not None:
        record["picks"] = added
        record["checks"] = [{"id": one["id"], "before": (one["before"] or {}).get("days", 0),
                             "after": (one["after"] or {}).get("days", 0), "verdict": one["verdict"]} for one in judged]
    # Its line's number in the log: the judging item raises its `gte` past
    # it, from the project, which is all a runner run can read.
    record["line"] = (len(args.log.read_text().splitlines()) if args.log.is_file() else 0) + 1
    (folder / "audit.json").write_text(json.dumps(record, indent=1) + "\n")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("a") as log:
        log.write(json.dumps(record) + "\n")
    print(f"audited {aim['name']} {today}: {len(differ)} screens differ"
          + (" (renderer changed: a new baseline)" if renderer_changed else "")
          + (" (first audit: a baseline)" if not last else "")
          + (f"; Mac's tally: {mac_said}" if aim["tally"] else ""))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", default=None, help="the audit's day, YYYY-MM-DD; today by default")
    parser.add_argument("--force", action="store_true", help="audit again on a day audited already")
    parser.add_argument("--hill", type=Path, default=HILL)
    parser.add_argument("--hill-ops", type=Path, default=HILL_OPS)
    parser.add_argument("--project", type=Path, default=None,
                        help="audit this project instead of palace, from its audit/audit.json")
    parser.add_argument("--logs", type=Path, default=None, help="hill-ops's event logs")
    parser.add_argument("--log", type=Path, default=None, help="the audit log; ~/.local/state/palace-audit/log.jsonl")
    parser.add_argument("--mac-tally", type=Path, default=None, help="the Mac's tally; tally-mac.json beside the log")
    parser.add_argument("--render", nargs="+", default=["uv", "run", "--group", "audit", "python", RENDERER],
                        help="the render command, given the screens' folder last")
    parser.add_argument("--load-guard", nargs="+", default=[str(Path.home() / ".claude/hooks/load-guard.py"), "--busy"])
    parser.add_argument("--tries", type=int, default=13)
    parser.add_argument("--pause", type=float, default=300)
    args = parser.parse_args(argv)
    args.logs = args.logs or tally._logs()
    if args.project is not None:
        args.project = args.project.resolve()
        args.log = args.log or _state().parent / target(args)["log"] / "log.jsonl"
    args.log = args.log or _state() / "log.jsonl"
    args.mac_tally = args.mac_tally or args.log.parent / "tally-mac.json"
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
