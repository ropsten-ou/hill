"""Giving a work item its go (work/118): the claim written into the item,
checked against its repo's origin and pushed at once, so the other machine
doesn't give the same item a go too; and the row each go adds to the
folder's `goes/<host>.jsonl`, which ~/projects/scan reads to say when a
project's work has moved to the other machine.

The goes file holds more than goes: each replica report read in the
Overview adds a `report-read` row (work/126, record_read), with no `item`,
so readers that want goes filter on `kind` (scan keeps `single`).

A claim is the fields a go writes: `go: <today>` on the runner's machine, where the
runner takes the item, else `status: doing` and `since:` today, as its
session starts. Whichever, it takes the item out of the other side's
"your go" once that side reads it, which the push makes as soon as can be:
where the repo can't push its own commits (code of yours waiting, or
behind origin), the claim goes alone, built on origin's copy (work/120).
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from mdvault import parse, set_fields

GIT_SECONDS = 30
"""How long a git command of a claim may take (a fetch, a push) before
the claim takes it as failed."""
WORK_FILE = re.compile(r"(?:^|/)work/[^/]+\.md$")
"""A file a commit may touch for palace to push it with a claim: a work
item's, as ~/projects/sync pushes them."""


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_LOCK = threading.Lock()


def _repo_lock(top: Path) -> threading.Lock:
    """One lock per repo, so claims there (`:go all`'s, each in a thread
    of its own) take turns: each builds on the tip the last one pushed."""
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(str(top.resolve()), threading.Lock())


def this_host() -> str:
    """This machine's name as ~/projects's scripts write it: `mac` on macOS,
    else the host's short name (claude's `_machine`, work/087)."""
    return "mac" if sys.platform == "darwin" else socket.gethostname().split(".")[0]


@dataclass
class Claimed:
    """How a claim went. `outcome` is one of:
    - "pushed": written, committed and pushed, alone where the repo's own
      commits couldn't go along (built on origin's tip);
    - "local": written and committed, not pushed (`why`), on an item
      homed here; ~/projects/sync pushes it later;
    - "taken": origin's copy no longer waits on you, the other machine
      gave its go: nothing written, or the claim taken back;
    - "refused": it couldn't be pushed (`why`) and the item is homed on
      the other machine: nothing written;
    - "failed": it couldn't be written or committed (`why`)."""

    outcome: str
    why: str = ""


def _git(cwd: Path, *args: str, input: bytes | None = None, env: dict | None = None,
         text: bool = True) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=text, timeout=GIT_SECONDS,
                              input=input, stdin=None if input is not None else subprocess.DEVNULL,
                              start_new_session=True,  # out of the terminal's Ctrl-C: a claim never half made (work/172)
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ok(done: subprocess.CompletedProcess | None) -> bool:
    return done is not None and done.returncode == 0


def _origin_text(top: Path, rel: str, rev: str = "@{u}") -> str | None:
    """The item's text in its upstream's copy (or `rev`'s), None where it
    has none (not pushed yet)."""
    shown = _git(top, "show", f"{rev}:{rel}")
    return shown.stdout if _ok(shown) else None


def _meta(text: str) -> dict:
    """An item's frontmatter; {} where it won't parse."""
    try:
        return parse(text)[0]
    except ValueError:
        return {}


def _claimed_there(top: Path, rel: str, still_waits: Callable[[str], bool]) -> bool:
    """Whether origin's copy says the other machine claimed the item: origin
    has commits on it this repo lacks, and its copy no longer waits on you
    (`still_waits` of its text). A copy that is only older than this one (an
    item made ready in a commit not pushed yet) claims nothing, nor does a
    commit whose change this repo holds already (a claim of its own pushed
    alone)."""
    if not _newer_there(top, rel):
        return False
    text = _origin_text(top, rel)
    return text is not None and not still_waits(text)


def _newer_there(top: Path, rel: str) -> bool:
    """Whether origin has commits on the item this repo lacks, but for one
    whose change this repo holds already (a claim of its own pushed alone)."""
    newer = _git(top, "rev-list", "--count", "--cherry-pick", "--right-only", "HEAD...@{u}", "--", rel)
    return _ok(newer) and newer.stdout.strip() != "0"


UNREACHED = ("no upstream", "couldn't fetch")
"""Why a claim can't reach origin at all, alone or not."""


def _not_pushable(top: Path, fetched: bool) -> str:
    """Why this repo's HEAD, with a claim committed on it, couldn't be
    pushed, else ""."""
    if not fetched:
        return "couldn't fetch"
    behind = _git(top, "rev-list", "--count", "HEAD..@{u}")
    if not _ok(behind) or behind.stdout.strip() != "0":
        return "behind origin"
    files = _git(top, "log", "--format=", "--name-only", "@{u}..HEAD")
    if not _ok(files) or any(not WORK_FILE.search(f) for f in files.stdout.split()):
        return "commits of yours wait to be pushed there"
    return ""


def _same_item(top: Path, rel: str) -> bool:
    """Whether HEAD and origin hold the same copy of the item, so a claim
    pushed alone and the one committed here are the same change, which a
    rebase onto origin drops; where commits on either side changed it,
    they'd clash on its frontmatter instead."""
    ours, theirs = _git(top, "rev-parse", f"HEAD:{rel}"), _git(top, "rev-parse", f"@{{u}}:{rel}")
    return _ok(ours) and _ok(theirs) and ours.stdout.strip() == theirs.stdout.strip()


def _claim_commit(top: Path, rel: str, change: Callable[[str], str], base: str, message: str) -> str | None:
    """A commit on `base` that makes `change` to `base`'s copy of the item
    and changes nothing else, built in a temporary index so the work tree
    and this repo's index stay as they are: the commit's name, None where
    it couldn't be made."""
    entry = _git(top, "ls-tree", base, "--", rel)
    shown = _git(top, "cat-file", "blob", f"{base}:{rel}", text=False)
    gitdir = _git(top, "rev-parse", "--absolute-git-dir")
    if not (_ok(entry) and entry.stdout.strip() and _ok(shown) and _ok(gitdir)):
        return None
    claimed = change(shown.stdout.decode("utf-8", "surrogateescape"))
    blob = _git(top, "hash-object", "-w", "--stdin", input=claimed.encode("utf-8", "surrogateescape"), text=False)
    if not _ok(blob):
        return None
    index = Path(gitdir.stdout.strip()) / f"palace-claim.{os.getpid()}.{threading.get_ident()}.index"
    alone = {"GIT_INDEX_FILE": str(index)}
    cacheinfo = f"{entry.stdout.split()[0]},{blob.stdout.decode().strip()},{rel}"
    try:
        if not (_ok(_git(top, "read-tree", base, env=alone))
                and _ok(_git(top, "update-index", "--cacheinfo", cacheinfo, env=alone))):
            return None
        tree = _git(top, "write-tree", env=alone)
    finally:
        index.unlink(missing_ok=True)
    commit = _git(top, "commit-tree", tree.stdout.strip(), "-p", base, "-m", _stamped(top, message)) if _ok(tree) else None
    if not _ok(commit):
        return None
    _stamp(top, "note", commit.stdout.strip())
    return commit.stdout.strip()


def _stamp(top: Path, *args: str, input: str | None = None) -> subprocess.CompletedProcess | None:
    """session-stamp: a commit built with commit-tree skips git's
    hooks, so the claim asks for its Session-Id itself, `none` from palace, a session's id
    from ./claim in one. `SESSION_STAMP` names the script, else it is in Claude's config dir
    (`CLAUDE_CONFIG_DIR`, a test's own folder under tests/conftest.py); fails open."""
    script = os.environ.get("SESSION_STAMP") or os.path.join(
        os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "git-hooks", "session-stamp")
    try:
        return subprocess.run([script, *args], cwd=top, capture_output=True, text=True, timeout=GIT_SECONDS,
                              input=input, stdin=None if input is not None else subprocess.DEVNULL,
                              start_new_session=True)  # as _git's
    except (OSError, subprocess.TimeoutExpired):
        return None


def _stamped(top: Path, message: str) -> str:
    """`message` with its Session-Id trailer, or as it is in a public repo or where the stamp fails."""
    done = _stamp(top, "message", input=message)
    return done.stdout.rstrip("\n") if _ok(done) and done.stdout.strip() else message


def _commit_claim_here(top: Path, rel: str, change: Callable[[str], str], message: str) -> bool:
    """Commit the claim as it was pushed alone: HEAD's copy of the item
    with `change` made, nothing else, so a rebase onto origin later drops it
    as the same change; lines not committed in the file stay so."""
    head = _git(top, "rev-parse", "HEAD")
    ours = _claim_commit(top, rel, change, head.stdout.strip(), message) if _ok(head) else None
    if ours is None or not _ok(_git(top, "update-ref", "-m", f"commit: {message}", "HEAD", ours,
                                    head.stdout.strip())):
        return False
    _git(top, "reset", "-q", "HEAD", "--", rel)  # the index's copy as committed
    return True


def _push_alone(top: Path, rel: str, change: Callable[[str], str], tip: str, message: str) -> bool:
    """Push a claim on its own, built on origin's `tip`: whether origin
    took it. A push that isn't a fast-forward (origin moved on) is
    refused, never forced."""
    branch = _git(top, "symbolic-ref", "-q", "HEAD")
    up = _git(top, "for-each-ref", "--format=%(upstream:remotename) %(upstream:remoteref)",
              branch.stdout.strip()) if _ok(branch) else None
    if not _ok(up) or len(up.stdout.split()) != 2:
        return False
    remote, ref = up.stdout.split()
    commit = _claim_commit(top, rel, change, tip, message)
    return commit is not None and _ok(_git(top, "push", "-q", remote, f"{commit}:{ref}"))


def claim(path: Path, fields: dict, still_waits: Callable[[dict], bool], message: str,
          homed_here: bool = True) -> Claimed:
    """Write `fields` into the work item at `path` as a go's claim, commit
    the item alone and push it, unless origin's copy no longer waits on
    you (`still_waits` of its frontmatter is false) in commits this repo
    lacks: the other machine gave its go first. Where this repo can't push
    its HEAD (behind origin, or commits there that aren't work items',
    which a go never pushes along) but holds the same copy of the item as
    origin, the claim is pushed alone, built on origin's tip, and committed
    here as the same change. A push that loses
    the race checks origin again, and a claim made there takes this one
    back: the file as it was, the commit undone. A claim that can't reach
    origin (no upstream, offline) is kept, committed, on an item
    `homed_here`, else refused, or taken back once committed; so is one
    whose HEAD can't be pushed while the item differs from origin's copy
    (commits on either side changed it, which would clash with the claim
    on a rebase), or isn't there yet (work/120, Pierre)."""
    return _commit_item(path, lambda text: set_fields(text, fields), lambda text: still_waits(_meta(text)),
                        message, homed_here)


def _commit_item(path: Path, change: Callable[[str], str], still_waits: Callable[[str], bool], message: str,
                 homed_here: bool) -> Claimed:
    """claim()'s and rule()'s: make `change` to the item's text, commit it
    alone and push it, unless origin's copy, in commits this repo lacks, no
    longer waits on you (`still_waits` of its text)."""
    top_said = _git(path.parent, "rev-parse", "--show-toplevel")
    if not _ok(top_said):
        return Claimed("failed", "not in git")
    top = Path(top_said.stdout.strip())
    with _repo_lock(top):
        return _claim(top, path, change, still_waits, message, homed_here)


def _claim(top: Path, path: Path, change: Callable[[str], str], still_waits: Callable[[str], bool], message: str,
           homed_here: bool) -> Claimed:
    rel = path.resolve().relative_to(top.resolve()).as_posix()
    upstream = _ok(_git(top, "rev-parse", "--abbrev-ref", "@{u}"))
    fetched = upstream and _ok(_git(top, "fetch", "-q"))
    if fetched and _claimed_there(top, rel, still_waits):
        return Claimed("taken")
    why = "no upstream" if not upstream else _not_pushable(top, fetched)
    tip = None
    if why and why not in UNREACHED and _same_item(top, rel):
        said = _git(top, "rev-parse", "@{u}")
        text = _origin_text(top, rel, said.stdout.strip()) if _ok(said) else None
        if text is not None and still_waits(text):
            tip, why = said.stdout.strip(), ""
    if why and not homed_here:
        return Claimed("refused", why)
    try:
        before = path.read_text(errors="replace")
        new = path.with_name(f".{path.name}.{os.getpid()}")
        new.write_text(change(before))
        new.replace(path)
    except OSError as e:
        return Claimed("failed", e.strerror or str(e))
    if tip:
        committed = _commit_claim_here(top, rel, change, message)
    else:
        committed = _ok(_git(top, "commit", "-q", "-m", message, "--", rel))
    head = _git(top, "rev-parse", "HEAD")
    if not committed or not _ok(head):
        path.write_text(before)
        return Claimed("failed", "commit failed")
    ours = head.stdout.strip()
    if why:
        return Claimed("local", why)
    if _push_alone(top, rel, change, tip, message) if tip else _ok(_git(top, "push", "-q")):
        return Claimed("pushed")
    fetched = _ok(_git(top, "fetch", "-q"))
    taken = fetched and _claimed_there(top, rel, still_waits)
    if taken or not homed_here:
        _take_back(top, rel, path, before, ours)
        return Claimed("taken") if taken else Claimed("refused", "push failed")
    return Claimed("local", "push failed")


# ~/projects/scan's TIMED_RE and parse_instant(), word for word (its timed Decides): an
# open timed Decide is a line of Before that starts so, outside fences; a bare day is no deadline.
TIMED_RE = re.compile(r'^- \[ \] Decide: \(auto-pick at (\S+): (.+?)\)(?=\s|$)', re.M)
RULED_BY = "by click in palace"
"""Pierre's words in a ruling palace writes (rule_line)."""


def parse_instant(s: str) -> datetime | None:
    for fmt in ('%Y-%m-%dT%H:%MZ', '%Y-%m-%dT%H:%M:%SZ'):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def _before(text: str) -> tuple[int, int]:
    """Where an item's Before section's lines are in `text`: (start, end), or (0, 0) for none."""
    m = re.search(r'^## Before\n', text, re.M)
    if not m:
        return 0, 0
    end = re.search(r'^## ', text[m.end():], re.M)
    return m.end(), m.end() + end.start() if end else len(text)


def _unfenced(text: str, start: int, end: int):
    """(offset, line) for each line of text[start:end] outside ``` fences."""
    fenced, at = False, start
    for line in text[start:end].splitlines(keepends=True):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced:
            yield at, line.rstrip("\n")
        at += len(line)


def timed_decides(text: str) -> list[tuple[str, str, str]]:
    """An item's open timed Decides, as ./runner ticks them (work/179):
    (instant, option, the rest of its first line) for each line of Before,
    outside fences, that starts `- [ ] Decide: (auto-pick at <instant>:
    <option>)` with a well-formed instant. A line in Goal or Notes, in a
    code span, a fence or indented, a ticked one, an untimed or held one,
    or a bare day, is none."""
    found = []
    start, end = _before(text)
    for _, line in _unfenced(text, start, end):
        if (m := TIMED_RE.match(line)) and parse_instant(m[1]) is not None:
            found.append((m[1], m[2], line[m.end():].strip()))
    return found


def rule_line(text: str, instant: str, option: str, day) -> str:
    """Rule the open timed Decide (instant, option) in Before with its
    option, as yours: its line's prefix `- [ ] Decide: (auto-pick at
    <instant>: <option>)` becomes `- [x] Decided <day>: <option> (Pierre:
    "by click in palace"; recommended: <option>)`, the question after it
    and any line under it as they were, as ./runner's tick_auto_pick
    writes its own (work/179). Nothing changes where there's no such line."""
    start, end = _before(text)
    old = f"- [ ] Decide: (auto-pick at {instant}: {option})"
    for at, line in _unfenced(text, start, end):
        if line.startswith(old) and (m := TIMED_RE.match(line)) and (m[1], m[2]) == (instant, option):
            new = f'- [x] Decided {day}: {option} (Pierre: "{RULED_BY}"; recommended: {option})'
            return text[:at] + new + text[at + len(old):]
    return text


def rule(path: Path, instant: str, option: str, day, message: str, homed_here: bool = True) -> Claimed:
    """Rule the item's open timed Decide (instant, option) with its option
    (rule_line), commit the item alone and push it, as a go's claim goes
    (claim): `taken` where origin's copy, in commits this repo lacks, no
    longer holds it open (the runner ticked it at its instant, or it was
    ruled there). Status and since: stay as they were, as the runner's
    tick leaves them (work/179)."""
    return _commit_item(path, lambda text: rule_line(text, instant, option, day),
                        lambda text: (instant, option) in ((i, o) for i, o, _ in timed_decides(text)),
                        message, homed_here)


def claim_message(name: str, host: str, runner: bool) -> str:
    """The commit message of a go's claim on the item named `name` (its
    file's name without `.md`), given on `host`."""
    said = "go: today, for the runner" if runner else "doing, its session starts"
    return f"{name}: go from {host}'s palace ({said})"


def session_waits(status: str) -> Callable[[dict], bool]:
    """Whether a copy of an item read `status` still waits on your go, for
    a claim that turns it `doing` as its session starts (`still_waits`)."""
    return lambda meta: meta.get("status") == status and not meta.get("go")


def taken_there(path: Path, still_waits: Callable[[dict], bool]) -> bool:
    """Fetch the item's repo and say whether the other machine gave it its
    go: origin's copy no longer waits on you (_claimed_there). Writes
    nothing; False where origin can't be read (no upstream, offline), for a
    session that starts unclaimed and only warns (work/123)."""
    top_said = _git(path.parent, "rev-parse", "--show-toplevel")
    if not _ok(top_said):
        return False
    top = Path(top_said.stdout.strip())
    rel = path.resolve().relative_to(top.resolve()).as_posix()
    if not _ok(_git(top, "rev-parse", "--abbrev-ref", "@{u}")) or not _ok(_git(top, "fetch", "-q")):
        return False
    return _claimed_there(top, rel, lambda text: still_waits(_meta(text)))


def moved_on(path: Path) -> bool:
    """Fetch the item's repo and say whether origin has commits on it this
    repo lacks: it moved on on the other machine (done, or rewritten), so
    a session parked on it here isn't resumed (work/121). Writes nothing
    but the fetch's refs; False where origin can't be read (no upstream,
    offline), so a resume goes on as it would."""
    top_said = _git(path.parent, "rev-parse", "--show-toplevel")
    if not _ok(top_said):
        return False
    top = Path(top_said.stdout.strip())
    rel = path.resolve().relative_to(top.resolve()).as_posix()
    if not _ok(_git(top, "rev-parse", "--abbrev-ref", "@{u}")) or not _ok(_git(top, "fetch", "-q")):
        return False
    with _repo_lock(top):
        return _newer_there(top, rel)


def _take_back(top: Path, rel: str, path: Path, before: str, ours: str) -> None:
    """Undo the claim just committed: the commit, if it's still the last
    (else a commit that reverts it), and the file as it was before."""
    head = _git(top, "rev-parse", "HEAD")
    if _ok(head) and head.stdout.strip() == ours:
        _git(top, "reset", "-q", "--soft", "HEAD~1")
        _git(top, "reset", "-q", "--", rel)
    else:
        _git(top, "revert", "--no-edit", ours)
    path.write_text(before)


def record_go(root: Path, item: str, kind: str, host: str | None = None,
              at: datetime | None = None, by: str | None = None) -> None:
    """Add a row for a go given to `item` (its path from the folder `root`,
    `<project>/work/<file>`) to `root`/goes/<host>.jsonl: `{at, item,
    kind}`, `kind` single or all, and `by` for a go asked from outside
    palace's screen (work/186), who asked: still kind single, a go as
    any other to scan and replica, which read kind and item. Nothing for
    a path of any other shape, which ~/projects/scan would skip."""
    parts = item.split("/")
    if len(parts) != 3 or parts[1] != "work":
        return
    _append(root, {"item": item, "kind": kind, **({"by": by} if by else {})}, host, at)


def record_status(root: Path, item: str, status: str, host: str | None = None,
                  at: datetime | None = None) -> None:
    """Add a row for a status set from palace (`:set-status`, work/129) to
    `root`/goes/<host>.jsonl: `{at, kind: "status", item, status}`, `item`
    its path from `root`, so the input is credited to its item. Its kind
    keeps it out of the goes ~/projects/scan counts (single) and replica's
    go_rows (single, all). Nothing for a path that isn't
    `<project>/work/<file>`."""
    parts = item.split("/")
    if len(parts) != 3 or parts[1] != "work":
        return
    _append(root, {"kind": "status", "item": item, "status": status}, host, at)


def record_read(root: Path, report: str, how: str, host: str | None = None,
                at: datetime | None = None, rows: list[str] | None = None) -> None:
    """Add a row for a replica report read in the Overview (work/126) to
    `root`/goes/<host>.jsonl: `{at, kind: "report-read", report, how}`,
    `how` heading or row, and with `rows` the report's keys that were on
    screen (work/137), `[]` for one none of whose rows showed. Never an
    `item`: replica's go_rows takes a row with one for a go, and
    ~/projects/scan keeps only kind single."""
    fields = {"kind": "report-read", "report": report, "how": how}
    if rows is not None:
        fields["rows"] = list(rows)
    _append(root, fields, host, at)


def _append(root: Path, fields: dict, host: str | None, at: datetime | None) -> None:
    at = (at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    row = {"at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), **fields}
    goes = root / "goes"
    goes.mkdir(exist_ok=True)
    with (goes / f"{host or this_host()}.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
