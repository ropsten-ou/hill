"""A go asked from outside palace's screen (work/186): the request file and
its answer, without palace."""

import json
import os
import time

import pytest

import hill
from hill import asked


def test_a_request_is_written_whole_and_taken_once(tmp_path):
    rid = asked.ask("hill/work/186-x.md", "parker:phone", folder=tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == [f"{rid}.json"]  # no temporary left
    data = json.loads((tmp_path / f"{rid}.json").read_text())
    assert data["item"] == "hill/work/186-x.md" and data["by"] == "parker:phone" and data["at"].endswith("Z")
    first = asked.take(tmp_path)
    assert first == [{"id": rid, "item": "hill/work/186-x.md", "by": "parker:phone", "at": data["at"]}]
    assert asked.take(tmp_path) == []  # a second palace finds it taken
    assert (tmp_path / f"{rid}.taken").exists()


def test_requests_are_taken_oldest_first(tmp_path):
    from datetime import datetime, timezone
    late = asked.ask("b", "x", at=datetime(2026, 12, 4, 14, 2, tzinfo=timezone.utc), folder=tmp_path)
    early = asked.ask("a", "x", at=datetime(2026, 12, 4, 14, 1, tzinfo=timezone.utc), folder=tmp_path)
    now = datetime(2026, 12, 4, 14, 3, tzinfo=timezone.utc).timestamp()
    assert [r["id"] for r in asked.take(tmp_path, now=now)] == [early, late]


@pytest.mark.parametrize("text, why", [
    ("not json", "a request is a JSON object"),
    ('["a list"]', "a request is a JSON object"),
    ('{"item": "a", "at": "2026-12-04T14:00:00Z"}', "`by`"),
    ('{"item": "", "by": "x", "at": "2026-12-04T14:00:00Z"}', "`item`"),
    ('{"item": "a", "by": "x", "at": "today"}', "UTC instant"),
    ('{"item": "a", "by": "x\\nSigned-off-by: y", "at": "2026-12-04T14:00:00Z"}', "one line"),
    ('{"item": "a", "by": "%s", "at": "2026-12-04T14:00:00Z"}' % ("x" * 81), "80 characters"),
])
def test_a_request_palace_cant_read_is_refused_not_given(tmp_path, text, why):
    (tmp_path / "20261204T140000Z-bad.json").write_text(text)
    assert asked.take(tmp_path) == []
    got = asked.read_answer("20261204T140000Z-bad", tmp_path)
    assert got["state"] == "refused" and why in got["why"]


def test_a_temporary_or_hidden_file_is_no_request(tmp_path):
    (tmp_path / ".x.json.1.tmp").write_text("{}")
    (tmp_path / ".hidden.json").write_text("{}")
    assert asked.take(tmp_path) == []
    assert not list(tmp_path.glob("*.answer"))


def test_old_taken_requests_and_answers_go(tmp_path):
    rid = asked.ask("a", "x", folder=tmp_path)
    asked.take(tmp_path)
    asked.answer(rid, "given", folder=tmp_path, how="runner")
    asked.take(tmp_path, now=time.time() + asked.KEEP - 60)
    assert {p.suffix for p in tmp_path.iterdir()} == {".taken", ".answer"}
    asked.take(tmp_path, now=time.time() + asked.KEEP + 60)
    assert list(tmp_path.iterdir()) == []


def test_an_answer_is_rewritten_as_the_go_moves_on(tmp_path):
    asked.answer("r1", "taken", folder=tmp_path, item="a")
    assert asked.read_answer("r1", tmp_path)["state"] == "taken"
    asked.answer("r1", "given", folder=tmp_path, item="a", how="session", key="/k", why=None)
    got = asked.read_answer("r1", tmp_path)
    assert (got["state"], got["how"], got["key"]) == ("given", "session", "/k") and "why" not in got


def test_palace_go_writes_a_request_and_prints_the_answers_until_the_last(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(asked, "asked_dir", lambda: tmp_path)
    states = iter([None, {"id": "r", "state": "taken"}, {"id": "r", "state": "taken"},
                   {"id": "r", "state": "given", "how": "runner"}])
    monkeypatch.setattr(asked, "read_answer", lambda rid: next(states))
    monkeypatch.setattr(asked.time, "sleep", lambda s: None)
    assert asked.main(["hill/work/186-x.md", "--by", "session:abc"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line["state"] for line in lines] == ["asked", "taken", "given"]
    request = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert request["by"] == "session:abc" and request["item"] == "hill/work/186-x.md"


@pytest.mark.parametrize("final, code", [("refused", 1), ("lapsed", 1), ("failed", 1)])
def test_palace_go_exits_one_on_a_go_not_given(tmp_path, monkeypatch, capsys, final, code):
    monkeypatch.setattr(asked, "asked_dir", lambda: tmp_path)
    monkeypatch.setattr(asked, "read_answer", lambda rid: {"id": rid, "state": final, "why": "no"})
    assert asked.main(["x"]) == code


def test_palace_go_exits_two_when_no_palace_answers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(asked, "asked_dir", lambda: tmp_path)
    assert asked.main(["x", "--wait", "0.3"]) == 2


def test_palace_go_names_a_file_from_here_by_its_whole_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(asked, "asked_dir", lambda: tmp_path / "asked")
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "001-x.md").write_text("---\nstatus: ready\n---\n")
    monkeypatch.chdir(tmp_path)
    asked.main(["work/001-x.md", "--wait", "0"])
    request = json.loads(next((tmp_path / "asked").glob("*.json")).read_text())
    assert request["item"] == str(tmp_path / "work" / "001-x.md")


def test_the_palace_command_takes_go_before_a_folder(monkeypatch):
    seen = []
    monkeypatch.setattr(asked, "main", lambda args: seen.append(args) or 0)
    monkeypatch.setattr(hill.sys, "argv", ["palace", "go", "hill/work/186-x.md", "--by", "me"])
    with pytest.raises(SystemExit) as done:
        hill.main()
    assert done.value.code == 0 and seen == [["hill/work/186-x.md", "--by", "me"]]


@pytest.mark.parametrize("args, code", [([], 2), (["a", "b"], 2), (["a", "--by"], 2), (["a", "--wait", "x"], 2)])
def test_palace_go_without_one_item_says_how(tmp_path, monkeypatch, capsys, args, code):
    monkeypatch.setattr(asked, "asked_dir", lambda: tmp_path)
    assert asked.main(args) == code
    assert "usage: palace go" in capsys.readouterr().err
    assert not list(tmp_path.glob("*.json"))


def test_a_request_not_taken_within_five_minutes_lapses_unacted(tmp_path):
    """Pierre, 2026-12-04 (work/186): a go asked while no palace ran is
    answered lapsed once LAPSE has passed since its `at`, and not given."""
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    old = asked.ask("a", "x", at=now - timedelta(seconds=asked.LAPSE + 1), folder=tmp_path)
    fresh = asked.ask("b", "x", at=now - timedelta(seconds=asked.LAPSE - 10), folder=tmp_path)
    assert [r["id"] for r in asked.take(tmp_path, now=now.timestamp())] == [fresh]
    got = asked.read_answer(old, tmp_path)
    assert got["state"] == "lapsed" and got["item"] == "a" and "5 min" in got["why"]
    assert asked.LAPSE == 300
