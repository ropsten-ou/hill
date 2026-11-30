"""work/156/check, the item's live check: not yet, fail and pass on a repo of the test's own."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).parents[1] / "work" / "156" / "check"
# The public repo has no work/ (hill-ops's export drops it), so none of this runs there.
pytestmark = pytest.mark.skipif(not CHECK.exists(), reason="no work/ in the exported tree")
SIGNALS = {"question cancelled after palace List go_all": 3, "reversed List scroll_down>scroll_up": 9, "tip offered": 2}


def repo(tmp_path, *, day="2026-11-27", signals=True, report=None, use=True, decides=2):
    audits = tmp_path / "audits"
    (audits / day).mkdir(parents=True)
    (audits / day / "tally.json").write_text(json.dumps({"signals": signals, "counts": {"events": {"signal": SIGNALS}}}))
    if report is not None:
        (audits / day / "report.md").write_text(report)
    row = {"id": "2026-10-28-04", **({"from": "use"} if use else {})}
    (audits / "findings.jsonl").write_text(json.dumps(row) + "\n")
    (tmp_path / "work").mkdir()
    before = "".join(f"- [ ] Decide: accept 2026-11-0{n}-01?\n" for n in range(decides))
    (tmp_path / "work" / "086-usability-audit-judging.md").write_text(f"# 086\n\n## Before\n{before}\n## Notes\n- [ ] Decide: not in Before\n")
    return tmp_path


def run(root):
    done = subprocess.run([sys.executable, str(CHECK)], capture_output=True, text=True,
                          env={**os.environ, "HILL_ROOT": str(root)})
    return done.returncode, done.stdout


def test_no_audit_since_is_not_yet(tmp_path):
    root = repo(tmp_path, day="2026-11-26", report="## Signals\n")
    assert run(root)[0] == 2


def test_an_audit_not_yet_judged_is_not_yet(tmp_path):
    assert run(repo(tmp_path))[0] == 2


def test_a_tally_without_signals_fails_at_once(tmp_path):
    assert run(repo(tmp_path, signals=False))[0] == 1


def test_a_judged_audit_with_signals_from_use_and_two_decides_passes(tmp_path):
    code, out = run(repo(tmp_path, report="# Report\n## Proposals\n## Signals\n"))
    assert code == 0, out


def test_one_decide_or_no_signals_section_or_no_from_use_fails(tmp_path):
    report = "# Report\n## Signals\n"
    assert run(repo(tmp_path / "a", report=report, decides=1))[0] == 1
    assert run(repo(tmp_path / "b", report="# Report\n## Proposals\n"))[0] == 1
    assert run(repo(tmp_path / "c", report=report, use=False))[0] == 1
