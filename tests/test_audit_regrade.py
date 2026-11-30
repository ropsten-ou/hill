"""The re-grade of the audit's findings ledger from a night's tally
(audit/regrade.py, work/086): every count read from the tally, never typed
in, byte for byte what work/086/regrade.jq printed, and run by the nightly
audit so the judging run needs no jq."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "audit"))

import regrade  # noqa: E402

JQ = ROOT / "work" / "086" / "regrade.jq"

TALLY = {
    "since": {"events": {"screen": {"Notes": 40}}, "sessions": {"screen": {"Notes": 4}},
              "hours": {"screen": {"Notes": 7.5}}},
    "counts": {
        "events": {"screen": {"Preview": 900}, "control": {"palace List go_all": 25}, "prompt": {"go": 480}},
        "sessions": {"screen": {"Preview": 12}, "control": {"palace List go_all": 3}, "prompt": {"go": 30}},
        "hours": {"screen": {"Preview": 46.25}, "control": {"palace List go_all": 2}, "prompt": {"go": 9}},
    },
}

LEDGER = [
    {"id": "a", "title": "open on a screen, its old counts", "impact": 2, "unit": "hours",
     "counts": {"Preview": {"events": 1, "sessions": 1, "hours": 1}}, "usage": 1, "grade": 2,
     "last": "2026-11-01", "verdict": None, "closed": None, "done": None},
    {"id": "b", "title": "open, split: Notes since", "impact": 1, "unit": "hours",
     "counts": {"Notes": {"events": 0, "sessions": 0, "hours": 0, "since": "2026-11-02T10:00Z"}},
     "usage": 0, "grade": 0, "last": "2026-11-02", "closed": None, "done": None},
    {"id": "c", "title": "new tonight, empty counts", "impact": 3, "unit": "hours",
     "counts": {"control List go_all": {}, "prompt go": {}}, "closed": None, "done": None},
    {"id": "d", "title": "closed: left as it was", "impact": 2, "unit": "hours",
     "counts": {"Preview": {"events": 5, "sessions": 1, "hours": 0.5}}, "usage": 0.5, "grade": 1.0,
     "last": "2026-10-30", "closed": "2026-11-03", "done": None},
]

EXPECTED = [
    '{"id": "a", "title": "open on a screen, its old counts", "impact": 2, "unit": "hours", '
    '"counts": {"Preview": {"events": 900, "sessions": 12, "hours": 46.25}}, "usage": 46.25, "grade": 92.5, '
    '"last": "2026-11-20", "verdict": null, "closed": null, "done": null}',
    '{"id": "b", "title": "open, split: Notes since", "impact": 1, "unit": "hours", '
    '"counts": {"Notes": {"events": 40, "sessions": 4, "hours": 7.5, "since": "2026-11-02T10:00Z"}}, '
    '"usage": 7.5, "grade": 7.5, "last": "2026-11-20", "closed": null, "done": null}',
    '{"id": "c", "title": "new tonight, empty counts", "impact": 3, "unit": "hours", '
    '"counts": {"control List go_all": {"events": 25, "sessions": 3, "hours": 2}, '
    '"prompt go": {"events": 480, "sessions": 30, "hours": 9}}, "closed": null, "done": null, '
    '"usage": 2, "grade": 6, "last": "2026-11-20"}',
    '{"id": "d", "title": "closed: left as it was", "impact": 2, "unit": "hours", '
    '"counts": {"Preview": {"events": 5, "sessions": 1, "hours": 0.5}}, "usage": 0.5, "grade": 1.0, '
    '"last": "2026-10-30", "closed": "2026-11-03", "done": null}',
]


def lines(rows):
    return [json.dumps(row, ensure_ascii=False) for row in rows]


def test_open_rows_take_every_count_from_the_tally_and_closed_ones_stay():
    out, errors = regrade.regrade(lines(LEDGER), TALLY, "2026-11-20")
    assert errors == []
    assert out == EXPECTED


def test_an_action_key_reads_the_tallys_count_by_action():
    # work/140: the tally counts each control, command and setting under
    # docs/actions.md's action too, kind `action`; a finding keyed
    # `action <text>` grades on it, a renamed name and a key and its
    # command added up.
    tally = {"counts": {unit: {"action": {"give the go to all here": n}}
                        for unit, n in (("events", 52), ("sessions", 15), ("hours", 26))}}
    row = {"id": "f", "title": "by action", "impact": 2, "unit": "hours",
           "counts": {"action give the go to all here": {}}, "closed": None, "done": None}
    out, errors = regrade.regrade(lines([row]), tally, "2026-11-20")
    assert errors == []
    assert json.loads(out[0])["counts"] == {"action give the go to all here": {"events": 52, "sessions": 15, "hours": 26}}
    assert json.loads(out[0])["grade"] == 52


def test_a_key_the_tally_lacks_leaves_its_row_as_it_was_and_says_so():
    row = dict(LEDGER[0], counts={"Overview": {"events": 1, "sessions": 1, "hours": 1}})
    nameless = dict(LEDGER[0], id="e", counts={"a word no path names": {}})
    out, errors = regrade.regrade(lines([row, nameless, LEDGER[1]]), TALLY, "2026-11-20")
    assert out[:2] == lines([row, nameless])
    assert out[2] == EXPECTED[1]
    assert errors == ["a: no count Overview events", "e: no path for a word no path names"]


def test_a_blank_line_is_skipped_and_a_broken_one_kept_with_an_error():
    out, errors = regrade.regrade(["", "{not json", lines(LEDGER[:1])[0]], TALLY, "2026-11-20")
    assert out == ["{not json", EXPECTED[0]]
    assert errors == ["line 2: not JSON"]


@pytest.mark.skipif(shutil.which("jq") is None, reason="no jq to compare with")
# The public repo has no work/ or audits/, nor these commits (hill-ops's export).
@pytest.mark.skipif(not JQ.exists(), reason="no work/ in the exported tree")
@pytest.mark.parametrize("ledger_at", ["805786d", "1f7e5ab"])
def test_it_prints_byte_for_byte_what_the_jq_program_did(tmp_path, ledger_at):
    """On a real night: the ledger as two commits left it, re-graded from
    2026-11-19's tally, by the jq program and by this."""
    ledger = tmp_path / "findings.jsonl"
    ledger.write_text(subprocess.run(["git", "-C", str(ROOT), "show", f"{ledger_at}:audits/findings.jsonl"],
                                     check=True, capture_output=True, text=True).stdout)
    tally_path = ROOT / "audits" / "2026-11-19" / "tally.json"
    jq = subprocess.run(["jq", "-r", "--slurpfile", "tt", str(tally_path), "--arg", "day", "2026-11-19",
                         "-f", str(JQ), str(ledger)], check=True, capture_output=True, text=True).stdout
    out, errors = regrade.regrade(ledger.read_text().splitlines(), regrade.loads(tally_path.read_text()), "2026-11-19")
    assert errors == []
    assert "\n".join(out) + "\n" == jq


def test_the_command_writes_the_ledger_and_exits_1_on_an_error(tmp_path, capsys):
    ledger, tally = tmp_path / "findings.jsonl", tmp_path / "tally.json"
    ledger.write_text("\n".join(lines(LEDGER)) + "\n")
    tally.write_text(json.dumps(TALLY))
    assert regrade.main(["--tally", str(tally), "--day", "2026-11-20", str(ledger)]) == 0
    assert capsys.readouterr().out == "\n".join(EXPECTED) + "\n"
    ledger.write_text(json.dumps(dict(LEDGER[0], counts={"Overview": {}})) + "\n")
    assert regrade.main(["--tally", str(tally), "--day", "2026-11-20", str(ledger)]) == 1
    assert "a: no count Overview events" in capsys.readouterr().err
