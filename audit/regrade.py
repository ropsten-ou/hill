"""Re-grade the audit's findings ledger from one night's tally (work/086).

    python3 audit/regrade.py --tally audits/<day>/tally.json --day <day> audits/findings.jsonl

Prints the whole ledger in its own format, one row per line. An open row
(no `closed`, no `done`) takes every count from the tally: for each key in
its `counts`, the events, sessions and hours where the key's path points,
keeping a `since`; then `usage` is its first key's hours, `grade` its
`impact` times that, and `last` the day. Closed and done rows print as they
were. Nothing is typed in: a count comes from the tally or not at all
(the 2026-11-18 monitor stop, work/086's Notes).

It replaces `work/086/regrade.jq`, byte for byte (tests/test_audit_regrade.py
compares the two on a real night), so the nightly audit can run it
(audit/nightly.py writes `audits/<day>/regraded.jsonl`) and the judging run
needs no jq, which a runner run may not run.

A row it can't re-grade, a key no path names or a count the tally lacks,
prints as it was, and its error goes in the list `regrade()` returns; a
line that isn't JSON prints as it was, with an error too. The command
writes the errors to stderr and exits 1 when there is one."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

UNITS = ("events", "sessions", "hours")


class Literal(float):
    """A float read from JSON that keeps its text: jq prints a number it
    didn't compute as it was written (`1.0` stays `1.0`), a computed one in
    its shortest form. Arithmetic on it gives a plain float."""

    def __new__(cls, text: str):
        number = super().__new__(cls, text)
        number.text = text
        return number


def loads(text: str):
    """JSON, its floats kept as written."""
    return json.loads(text, parse_float=Literal)


class NoCount(Exception):
    """A key no path names, or a count the night's tally lacks."""


def path(key: str) -> tuple[str, str, str]:
    """Where a ledger key's counts are in the tally: (part, group, name),
    read as tally[part][unit][group][name]."""
    if key == "Notes":
        return ("since", "screen", "Notes")
    if key in ("Preview", "Claude's pane", "Overview"):
        return ("counts", "screen", key)
    if key.endswith(" by command"):
        return ("counts", "prompt", key)
    for prefix, group in (("prompt ", "prompt"), ("setting ", "setting"), ("cycled ", "cycled"),
                          ("command ", "command"), ("action ", "action"), ("signal ", "signal")):
        if key.startswith(prefix):
            return ("counts", group, key[len(prefix):])
    if key.startswith("pair "):
        return ("counts", "pair", " > ".join("palace " + part for part in key[len("pair "):].split(" > ")))
    if key.startswith("control "):
        return ("counts", "control", "palace " + key[len("control "):])
    raise NoCount(f"no path for {key}")


def get(tally: dict, key: str, unit: str):
    part, group, name = path(key)
    try:
        value = tally[part][unit][group][name]
    except (KeyError, TypeError):
        value = None
    if value is None or value is False:  # jq's `//`: a 0 is a count, a null isn't
        raise NoCount(f"no count {key} {unit}")
    return value


def regrade_row(row: dict, tally: dict, day: str) -> dict:
    """The row re-graded from the tally, or as it was when closed or done."""
    if row.get("closed") is not None or row.get("done") is not None:
        return row
    row = dict(row)
    counts = {}
    for key, old in row["counts"].items():
        new = {unit: get(tally, key, unit) for unit in UNITS}
        if isinstance(old, dict) and old.get("since"):
            new["since"] = old["since"]
        counts[key] = new
    row["counts"] = counts
    first = next(iter(counts.values()), {})
    row["usage"] = first.get("hours")
    if row["usage"] is None or row.get("impact") is None:
        raise NoCount("no impact or usage to grade")
    row["grade"] = row["impact"] * row["usage"]
    row["last"] = day
    return row


def _number(value: float | int) -> str:
    """A number as jq prints it: as written when read and not computed,
    else an integral float without its `.0`."""
    if isinstance(value, Literal):
        return value.text
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e17:
        return str(int(value))
    return json.dumps(value)


def ser(value) -> str:
    """One JSON line in the ledger's format (jq's `ser` in regrade.jq)."""
    if isinstance(value, dict):
        return "{" + ", ".join(json.dumps(k, ensure_ascii=False) + ": " + ser(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(ser(v) for v in value) + "]"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _number(value)
    return json.dumps(value, ensure_ascii=False)


def regrade(lines: list[str], tally: dict, day: str) -> tuple[list[str], list[str]]:
    """-> (the ledger's lines re-graded, the errors). Blank lines are
    skipped; a row with an error stays as it was."""
    out: list[str] = []
    errors: list[str] = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = loads(line)
        except json.JSONDecodeError:
            out.append(line)
            errors.append(f"line {number}: not JSON")
            continue
        try:
            out.append(ser(regrade_row(row, tally, day)))
        except NoCount as error:
            out.append(ser(row))
            errors.append(f"{row.get('id', f'line {number}')}: {error}")
    return out, errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tally", type=Path, required=True, help="the night's tally.json")
    parser.add_argument("--day", required=True, help="the night's day, YYYY-MM-DD, written as `last`")
    parser.add_argument("ledger", type=Path, help="audits/findings.jsonl")
    args = parser.parse_args(argv)
    out, errors = regrade(args.ledger.read_text().splitlines(), loads(args.tally.read_text()), args.day)
    sys.stdout.write("".join(line + "\n" for line in out))
    for error in errors:
        print(f"regrade: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
