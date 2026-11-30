"""The nightly audit's reports stay readable whole (work item 130): every
`audits/<day>/report.md` is at most 20,000 bytes, the estate's document
budget (~/.claude/hooks/doc-size.py), so a later session's Read returns it
whole. 086's run calls this test before it commits a report:

    ~/projects/runner-test tests/test_audit_reports.py

Only a file named `report.md` right in a day's folder counts: the night's
`changes.md` is generated and says so, and a copy beside the report is not
the report.

It also checks the ledger against the night's re-grade (work/086): the
counts of each open finding in `audits/findings.jsonl` are, key for key,
those of `regraded.jsonl` in the newest day with a report, which the
nightly audit wrote from the tally (audit/regrade.py). The run copies them;
a count typed or changed on the way fails here."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]

BUDGET = 20_000

FROZEN = {
    "2026-11-10", "2026-11-12", "2026-11-13", "2026-11-15", "2026-11-17",
}
"""Reports over the budget before work/130 bounded the report's sections
(2026-11-20): dated records no session writes again, exempted by path in
the auditing machine's ~/.claude/doc-size.conf rather than split. Never add to it."""


def over(audits: Path, frozen: set[str] = frozenset()) -> list[str]:
    """Each `<day>/report.md` under `audits` over the budget, with its
    bytes, but for the days in `frozen`."""
    return [
        f"{p.relative_to(audits)} {p.stat().st_size} bytes"
        for p in sorted(audits.glob("*/report.md"))
        if p.parent.name not in frozen and p.stat().st_size > BUDGET
    ]


def test_every_report_fits_the_budget():
    assert over(ROOT / "audits", FROZEN) == []


def test_a_report_over_the_budget_fails(tmp_path):
    (tmp_path / "2026-12-01").mkdir()
    (tmp_path / "2026-12-01" / "report.md").write_text("x" * (BUDGET + 1))
    assert over(tmp_path) == ["2026-12-01/report.md 20001 bytes"]


def test_a_report_at_the_budget_passes(tmp_path):
    (tmp_path / "2026-12-01").mkdir()
    (tmp_path / "2026-12-01" / "report.md").write_text("x" * BUDGET)
    assert over(tmp_path) == []


def test_other_files_never_count(tmp_path):
    day = tmp_path / "2026-12-01"
    (day / "screens").mkdir(parents=True)
    big = "x" * (BUDGET + 1)
    (day / "changes.md").write_text(big)
    (day / "report.md.bak").write_text(big)
    (day / "old-report.md").write_text(big)
    (day / "screens" / "report.md").write_text(big)
    (tmp_path / "report.md").write_text(big)
    assert over(tmp_path) == []


def test_a_frozen_day_is_only_that_day(tmp_path):
    for name in ("2026-11-10", "2026-11-10b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "report.md").write_text("x" * (BUDGET + 1))
    assert over(tmp_path, FROZEN) == ["2026-11-10b/report.md 20001 bytes"]


def miscopied(audits: Path) -> list[str]:
    """Each count in the ledger that isn't the newest judged night's
    re-grade: `<id> <key>: ledger <counts> != regraded <counts>`. A finding
    closed or done since, a key added since (a widened finding) and a night
    without regraded.jsonl (before work/086's change) don't count."""
    nights = [p.parent for p in sorted(audits.glob("*/report.md")) if (p.parent / "regraded.jsonl").is_file()]
    if not nights or not (audits / "findings.jsonl").is_file():
        return []
    def rows(path: Path) -> dict:
        return {row["id"]: row for row in map(json.loads, filter(str.strip, path.read_text().splitlines()))}
    ledger, regraded = rows(audits / "findings.jsonl"), rows(nights[-1] / "regraded.jsonl")
    wrong = []
    for id, row in ledger.items():
        if row.get("closed") is not None or row.get("done") is not None or id not in regraded:
            continue
        for key, counts in regraded[id]["counts"].items():
            if row["counts"].get(key) != counts:
                wrong.append(f"{id} {key}: ledger {row['counts'].get(key)} != regraded {counts}")
    return wrong


def test_the_ledger_carries_the_nights_regrade():
    assert miscopied(ROOT / "audits") == []


def _night(audits: Path, regraded: list[dict], ledger: list[dict]) -> None:
    (audits / "2026-12-01").mkdir(parents=True)
    (audits / "2026-12-01" / "report.md").write_text("report")
    (audits / "2026-12-01" / "regraded.jsonl").write_text("".join(json.dumps(r) + "\n" for r in regraded))
    (audits / "findings.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ledger))


ROW = {"id": "a", "counts": {"Preview": {"events": 90, "sessions": 3, "hours": 4}}, "closed": None, "done": None}


def test_a_count_changed_on_the_way_fails(tmp_path):
    typed = dict(ROW, counts={"Preview": {"events": 91, "sessions": 3, "hours": 4}})
    _night(tmp_path, [ROW], [typed])
    assert miscopied(tmp_path) == [
        "a Preview: ledger {'events': 91, 'sessions': 3, 'hours': 4} != regraded {'events': 90, 'sessions': 3, 'hours': 4}"]


def test_a_widened_closed_or_new_finding_passes(tmp_path):
    widened = dict(ROW, counts=dict(ROW["counts"], **{"prompt go": {}}))
    closed = dict(ROW, id="b", counts={"Preview": {"events": 1, "sessions": 1, "hours": 1}}, closed="2026-12-01")
    new = dict(ROW, id="c", counts={"Overview": {}})
    _night(tmp_path, [ROW, dict(ROW, id="b")], [widened, closed, new])
    assert miscopied(tmp_path) == []
