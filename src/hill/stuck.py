"""A repo stuck on sync, from ~/projects/sync's state file, and the click that
fixes it (work/169).

sync counts the --pull runs in a row a repo has stayed stuck and writes the
count in each of its rows (`ticks`, with `since` and the `host` whose sync
counted it; desk work/229). Each machine's file holds the other
machine's rows too, as `<host>: <repo>`. A repo stuck STUCK_TICKS ticks or more
gets a chip in palace's top line; for the notes that `integrate` then a push
fix, a click and a yes run them on the machine named, here or over ssh.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass

from . import job as jobs

STUCK_TICKS = 4
"""The ticks in a row (sync's timer runs every 15 minutes) from which a stuck
repo shows a chip: an hour, past what a sync clears by itself (work/169)."""

FIX_SECONDS = 120
"""How long the fix may take, integrate's fetch and merge and the push, over
ssh too, before it's stopped."""

FIXABLE = re.compile(r"^(not pushed|\d+ to pull|merge failed|fast-forward failed|push failed|push timed out)")
"""The notes `integrate` then a push are the fix for. Not a fetch or clone
that failed (the network), a login, a `runner/` fold the runner holds
(integrate doesn't merge runner branches) or the memory and claude-repos
notes."""

INTERPRETER = "~/.pyenv/versions/3.13.7/bin/python3"
"""integrate's interpreter, named: a non-interactive ssh has
neither pyenv nor ~/.local/bin on the other machine's PATH (~/projects/CLAUDE.md)."""


@dataclass(frozen=True)
class Chip:
    """A repo stuck on one machine: its name as sync writes it, without the
    host's prefix; the machine; the ticks; its notes; and whether a click
    can fix it."""

    repo: str
    host: str
    ticks: int
    notes: tuple[str, ...]
    fixable: bool

    def words(self, here: str) -> str:
        """What the top line says of it, short to fit a narrow list: the
        other machine's name first, as the Overview names its rows."""
        where = "" if self.host == here else f"{self.host}: "
        return f"⚠ {where}{self.repo} stuck ×{self.ticks}"


def chips(rows: list, threshold: int = STUCK_TICKS) -> list[Chip]:
    """The chips of sync's `stuck` rows: one per repo and machine whose rows
    say `ticks` of `threshold` or more and name their `host`, those a click
    fixes first, then most ticks first. A row from a sync before work/229,
    without them, gives none."""
    found: dict[tuple[str, str], dict] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticks, host = row.get("ticks"), row.get("host")
        if type(ticks) is not int or ticks < threshold or not isinstance(host, str) \
                or not re.fullmatch(jobs.HOST, host):  # ssh takes it: a name, never an option
            continue
        repo, note = str(row.get("repo") or ""), str(row.get("note") or "")
        repo = repo.removeprefix(f"{host}: ")
        note = note.removeprefix(f"{host}: ")
        if not repo:
            continue
        seen = found.setdefault((repo, host), {"ticks": ticks, "notes": []})
        seen["ticks"] = max(seen["ticks"], ticks)
        seen["notes"].append(note)
    out = [Chip(repo, host, seen["ticks"], tuple(seen["notes"]),
                fixable(repo, seen["notes"])) for (repo, host), seen in found.items()]
    # The ones a click fixes first: a narrow list shows one chip, and a login or a runner's fold
    # can stay stuck for days in front of one it could fix.
    return sorted(out, key=lambda chip: (not chip.fixable, -chip.ticks, chip.repo, chip.host))


def fixable(repo: str, notes: list[str] | tuple[str, ...]) -> bool:
    """True when every note is one `integrate` then a push fix (FIXABLE). The
    rows sync writes for a machine (unreachable, its sync late) or a login
    never are."""
    return bool(repo) and bool(notes) and all(FIXABLE.match(note) for note in notes)


def repo_path(repo: str) -> str:
    """The repo's checkout as a shell word for its machine: `(this folder)`
    is ~/projects, a name starting `~/` is itself, any other ~/projects/<repo>."""
    if repo == "(this folder)":
        return "~/projects"
    if repo.startswith("~/"):
        return "~/" + shlex.quote(repo[2:])
    return "~/projects/" + shlex.quote(repo)


def runner_busy(repo: str, scan: dict) -> str | None:
    """The item of `repo` a runner run is on now, from the scan's rows (a
    live `item-run-` job); None with none. A push to its repo meanwhile sets
    the run aside, so the click waits for it (work/169)."""
    prefix = "projects/" if repo == "(this folder)" else f"{repo}/"
    for item in scan.get("items") or []:
        job = item.get("job") if isinstance(item, dict) and isinstance(item.get("job"), dict) else {}
        path = str(item.get("path") or "") if isinstance(item, dict) else ""
        if job.get("state") == "alive" and ":item-run-" in str(job.get("name") or "") and path.startswith(prefix):
            return path
    return None


REFUSED, PUSH_REFUSED = 3, 4
"""The fix's own exits: integrate refused (its 1 or 2), and the push refused
after integrate went. ssh's own failures are 255; any other is the shell's."""


def fix_argv(chip: Chip, here: str) -> list[str]:
    """The command that runs integrate then the push on the chip's machine:
    `sh -c` here, ssh elsewhere (job.on_host). It exits REFUSED when
    integrate refuses and PUSH_REFUSED when the push does."""
    path = repo_path(chip.repo)
    script = (f"{INTERPRETER} ~/projects/integrate {path} || exit {REFUSED}; "
              f"git -C {path} push origin HEAD:main || exit {PUSH_REFUSED}")
    return jobs.on_host(jobs.Job(chip.host, "fix", chip.repo), here, script)


def said(chip: Chip, here: str, code: int, output: str) -> tuple[str, bool]:
    """What palace says of a fix's end, and whether it went: the push done;
    integrate refused (its last line; integrate touches nothing then); merged
    but the push refused (git's last line; the merge is kept, a merge has
    nothing to undo); the other machine unreachable (ssh's 255); else the
    exit and the last line."""
    where = f"{chip.repo} on {chip.host}"
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    last = lines[-1] if lines else ""
    if code == 0:
        return f"{where}: merged and pushed; the chip goes at sync's next run", True
    if code == REFUSED:
        return f"{where}: integrate refused, nothing touched: {last.removeprefix('integrate: ') or 'no reason given'}", False
    if code == PUSH_REFUSED:
        return f"{where}: merged, but the push was refused: {last or 'no reason given'}", False
    if code == 255 and chip.host != here:
        return f"{where}: {chip.host} unreachable ({last or 'ssh exit 255'})", False
    return (f"{where}: exit {code}: {last}" if last else f"{where}: exit {code}"), False
