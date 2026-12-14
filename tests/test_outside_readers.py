"""The readers of palace's state files outside hill, run on files palace wrote (work/190).

work/188 moved the ticks from each instance's palace-session.json to the machine's ticks.json
and parker's `cards`, which reads both for the phone's filter and its push, kept reading the
session: its zoom read as on nothing for two days (parker work/033). So here palace's own
writers write a state folder and the outside reader reads it: a move or a change of shape
fails in hill's run, with the reader to change named. docs/state-files.md lists the files.

The reader is `~/projects/parker/cards`, beside this repo ($PARKER_CARDS names another); where
it isn't (a clone alone, CI), the case is skipped.
"""

import importlib.machinery
import importlib.util
import os
from pathlib import Path

import pytest

from hill import app

CARDS = Path(os.environ.get("PARKER_CARDS") or Path(__file__).resolve().parents[2] / "parker" / "cards")

pytestmark = pytest.mark.skipif(not CARDS.is_file(), reason="parker's cards isn't beside this repo")


def load_cards(monkeypatch, instances: Path, tmp_path: Path):
    """parker's `cards` as a module, its seams on the folders palace wrote: the instances' folder
    and palace's ticks file; its own state under tmp_path, so nothing of parker's is touched."""
    monkeypatch.setenv("CARDS_PALACE", str(instances))
    monkeypatch.setenv("CARDS_TICKS", str(app._ticks_file()))
    monkeypatch.setenv("CARDS_STATE", str(tmp_path / "parker-state"))
    monkeypatch.setenv("PARKER_ROOT", str(tmp_path / "projects"))
    loader = importlib.machinery.SourceFileLoader("parker_cards_for_hill", str(CARDS))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def test_parkers_cards_reads_the_ticks_and_the_zoom_palace_wrote(monkeypatch, tmp_path):
    instance = tmp_path / "instances" / "20261210-000000-0000"
    instance.mkdir(parents=True)
    monkeypatch.setenv(app.INSTANCE, str(instance))
    assert app._write_ticks([["q"], ["p", "pp"]]) is not None
    app._write_session({"recent": ["q"], "zoom_on": True, "open": []})
    cards = load_cards(monkeypatch, instance.parent, tmp_path)
    assert (cards.ticks(), cards.zoom()) == (["p", "pp", "q"], ["p", "pp", "q"]), (
        "parker's cards no longer reads what palace writes: change its ticks() and zoom() "
        "(parker/cards) with the writer, and docs/state-files.md"
    )
    app._write_session({"recent": ["q"], "zoom_on": False, "open": []})
    assert (cards.ticks(), cards.zoom()) == (["p", "pp", "q"], None)


NAMES = ["a-b-c", "a-x-c", "atlas", "atlas-overlay", "atlasx", "hill", "hill-ops", "solo", "zinc-desk", "zinc-mcp"]


def test_parkers_cards_ticks_as_palace_does(monkeypatch, tmp_path):
    """The phone's Tick writes palace's ticks itself (parker work/035), by its own copies of
    one_project and tick_groups: they give what palace's give, and palace reads what it wrote."""
    instance = tmp_path / "instances" / "20261212-000000-0000"
    instance.mkdir(parents=True)
    monkeypatch.setenv(app.INSTANCE, str(instance))
    cards = load_cards(monkeypatch, instance.parent, tmp_path)
    why = ("parker's cards no longer ticks as palace does: change its one_project(), tick_groups() "
           "and set_tick() (parker/cards) with palace's, and docs/state-files.md")
    for a in NAMES:
        for b in NAMES:
            assert cards.one_project(a, b) == app.one_project(a, b), why
    for ticks in ([], [["hill"]], [["hill", "hill-ops"], ["solo"]], [["zinc-mcp"], ["atlas-overlay"]]):
        for project in NAMES:
            assert cards.tick_groups(ticks, project, NAMES) == app.tick_groups(ticks, project, NAMES), why
    for name in NAMES:
        (tmp_path / "projects" / name).mkdir(parents=True)
    assert app._write_ticks([["solo"]]) is not None
    _, stamp = app._read_ticks()
    assert cards.set_tick({"id": "pierre"}, "hill", True) == {"ok": True, "ticks": ["hill", "hill-ops", "solo"]}, why
    ticks, after = app._read_ticks()
    assert ticks == app.tick_groups([["solo"]], "hill", NAMES), why
    assert after != stamp, "a running palace sees the phone's tick by the file's stamp"
    assert cards.set_tick({"id": "pierre"}, "hill-ops", False)["ticks"] == ["solo"], why
    assert app._read_ticks()[0] == [["solo"]], why
