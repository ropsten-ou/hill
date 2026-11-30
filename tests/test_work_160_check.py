"""work/160/check, the item's live check, on a git repo of the test's own: a night's audit judged by a
runner run while 086's Before still held an open Decide passes; the rest is not yet or a fail."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).parents[1] / "work" / "160" / "check"
# The public repo has no work/ (hill-ops's export drops it), so none of this runs there.
pytestmark = pytest.mark.skipif(not CHECK.exists(), reason="no work/ in the exported tree")
ITEM = "work/086-usability-audit-judging.md"
OPEN = "- [ ] Decide: accept 2026-11-27-01?\n"
TICKED = "- [x] Decided 2026-11-28: accept 2026-11-27-01 (Pierre: \"yes\"; recommended: accept)\n"


def git(root, *args, runner=False):
    who = "runner" if runner else "Pierre"
    env = {**os.environ, "GIT_AUTHOR_NAME": "Pierre", "GIT_AUTHOR_EMAIL": "p@p",
           "GIT_COMMITTER_NAME": who, "GIT_COMMITTER_EMAIL": "r@r" if runner else "p@p",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)


def item(root, before, notes=""):
    (root / ITEM).write_text(f"---\nstatus: running\n---\n# 086\n\n## Before\n{before}\n## Notes\n{notes}\n")


def repo(tmp_path, before=OPEN, notes=""):
    (tmp_path / "work").mkdir()
    (tmp_path / "audits").mkdir()
    git(tmp_path, "init", "-q", "-b", "main")
    item(tmp_path, before, notes)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "086 with its Before")
    return tmp_path


def audit(root, day, judged=True, runner=True, before_after=TICKED):
    """The night's audit, then (judged) the run's commit: report.md, and 086 written back."""
    (root / "audits" / day).mkdir()
    (root / "audits" / day / "audit.json").write_text("{}")
    git(root, "add", "-A")
    git(root, "commit", "-qm", f"audit {day}")
    if judged:
        (root / "audits" / day / "report.md").write_text("# Report\n")
        item(root, before_after)
        git(root, "add", "-A")
        git(root, "commit", "-qm", f"086: judged {day}", runner=runner)


def run(root):
    done = subprocess.run([sys.executable, str(CHECK)], capture_output=True, text=True, cwd=root,
                          env={**os.environ, "HILL_ROOT": str(root)})
    return done.returncode, done.stdout


def test_no_audit_from_since_is_not_yet(tmp_path):
    root = repo(tmp_path)
    audit(root, "2026-11-27")
    assert run(root)[0] == 2


def test_an_audit_not_yet_judged_is_not_yet(tmp_path):
    root = repo(tmp_path)
    audit(root, "2026-11-28", judged=False)
    assert run(root)[0] == 2


def test_a_run_with_an_open_decide_in_before_passes(tmp_path):
    root = repo(tmp_path)
    audit(root, "2026-11-28")
    code, out = run(root)
    assert code == 0, out
    assert "open Decides in 086's Before at the run: 1" in out


def test_a_run_after_pierre_answered_proves_nothing_and_waits_for_the_next_night(tmp_path):
    root = repo(tmp_path, before=TICKED)
    audit(root, "2026-11-28")
    code, out = run(root)
    assert code == 2, out
    item(root, OPEN)
    git(root, "commit", "-qam", "086: a new proposal's Decide")
    audit(root, "2026-11-29")
    code, out = run(root)
    assert code == 0, out
    assert "2026-11-29" in out


def test_a_report_written_by_hand_is_not_a_run(tmp_path):
    root = repo(tmp_path)
    audit(root, "2026-11-28", runner=False)
    assert run(root)[0] == 2


def test_a_decide_mentioned_outside_before_does_not_count(tmp_path):
    root = repo(tmp_path, before=TICKED, notes="- [ ] Decide: quoted in the Notes\n`- [ ] Decide:` in a span\n")
    audit(root, "2026-11-28")
    assert run(root)[0] == 2


def test_a_git_that_refuses_is_a_fail_with_its_reason_not_a_not_yet(tmp_path):
    (tmp_path / "audits" / "2026-11-28").mkdir(parents=True)  # no repo: git refuses
    (tmp_path / "audits" / "2026-11-28" / "report.md").write_text("# Report\n")
    code, out = run(tmp_path)
    assert code == 1, out
    assert "fail: git " in out


def test_a_night_left_unjudged_while_the_next_came_fails(tmp_path):
    root = repo(tmp_path)
    audit(root, "2026-11-28", judged=False)
    audit(root, "2026-11-29", judged=False)
    code, out = run(root)
    assert code == 1, out
    assert "2026-11-28" in out
