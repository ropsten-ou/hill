"""The public tree's check, run on the working tree (work item 087).

hill-ops's `export/export.py` refuses to publish palace when a private
name or a broken link is left; the weekly publish runs it once a week, so
a regression showed up days after the commit that made it, four times.
This runs the same build and check on the working tree, tracked files and
new ones not ignored, at every test run. It leaves out the lock's paths
(`pyproject.toml`, `uv.lock`), which the export fixes by locking again
from PyPI, over the network. The pre-commit gate (work/151) runs the same check on
the tree each commit makes, with these exceptions, `deploy/export_known.py`'s
`known`. Skipped where hill-ops isn't beside palace."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXPORT = ROOT.parent / "hill-ops" / "export" / "export.py"


def _export():
    spec = importlib.util.spec_from_file_location("hill_ops_export", EXPORT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not EXPORT.is_file(), reason="hill-ops's export isn't beside palace")
def test_the_public_tree_passes_the_export_check(tmp_path, monkeypatch):
    export = _export()
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "-co", "--exclude-standard"],
                           check=True, capture_output=True, text=True).stdout.split("\0")
    snapshot = tmp_path / "hill"
    for name in filter(None, files):
        src = ROOT / name
        if src.is_file():  # what leaves out what, build says, as the publish's does
            (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, snapshot / name, follow_symlinks=False)
    git = ["git", "-C", str(snapshot), "-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    subprocess.run(["git", "init", "-q", str(snapshot)], check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-q", "--no-verify", "-m", "snapshot"], check=True)
    monkeypatch.setattr(export, "from_pypi", lambda out: None)
    tree = tmp_path / "public"
    tree.mkdir()
    export.build(snapshot, tree)
    gate = importlib.util.spec_from_file_location("export_known", ROOT / "deploy" / "export_known.py")
    known = importlib.util.module_from_spec(gate)
    gate.loader.exec_module(known)  # the pre-commit gate's exceptions, one list (work/151)
    problems = [p for p in export.check(tree) if not known.known(p)]
    assert problems == []
