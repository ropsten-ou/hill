"""hill's pre-commit, `deploy/export-gate` (work/151): a head that runs
hill-ops's gate, `export/pre-commit` (hill-ops work/055), with hill's own
exceptions, `deploy/export_known.py`. The gate's rules, and its tests, are
hill-ops's; these show the head reaches it, passes hill's exceptions, and
degrades open where it isn't there.

Each test commits in a repo of its own under tmp_path, with the head
copied in, a hill-ops beside it and its own hooks path, never hill's index
or the global hooks. The private name is built at run time, so this file
passes the check it tests. Skipped where hill-ops isn't beside palace."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HILL_OPS = ROOT.parent / "hill-ops"
EXPORT = HILL_OPS / "export" / "export.py"
PRIVATE = "sim" + "one"  # the home machine, one of the names the check refuses

pytestmark = pytest.mark.skipif(not EXPORT.is_file(), reason="hill-ops's export isn't beside palace")


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "EXPORT_GATE"}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    env.update(extra or {})
    return env


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=test",
                           "-c", "user.email=test@example.invalid", *args],
                          capture_output=True, text=True, env=_env(env))


def write(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)


@pytest.fixture
def repo(tmp_path) -> Path:
    """A hill-like repo whose tree passes the check, with the head as its
    pre-commit and a copy of hill-ops's export/ beside it."""
    repo = tmp_path / "hill"
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_env())
    for name in ("export-gate", "export_known.py"):
        if (ROOT / "deploy" / name).is_file():  # the tests ran red without it
            write(repo, f"deploy/{name}", "")
            shutil.copy2(ROOT / "deploy" / name, repo / "deploy" / name)
    shutil.copytree(HILL_OPS / "export", tmp_path / "hill-ops" / "export",
                    ignore=shutil.ignore_patterns("__pycache__"))
    hooks = repo / ".git" / "hooks"
    (hooks / "pre-commit").symlink_to("../../deploy/export-gate")
    git(repo, "config", "core.hooksPath", str(hooks))
    write(repo, "README.md", "# hill\n\nThe notes screen.\n")
    write(repo, "src/hill/app.py", "print('hello')\n")
    write(repo, "public/work/README.md", "# Work\n\n- [001](001-a-sample.md)\n")
    write(repo, "public/work/001-a-sample.md", "# A sample\n")
    git(repo, "add", "-A")
    done = git(repo, "commit", "-q", "-m", "start")
    assert done.returncode == 0, done.stderr
    return repo


def test_the_head_runs_hill_ops_gate_with_hills_exceptions(repo, tmp_path):
    """A stand-in gate that refuses everything: the head runs it, and names
    hill's known file."""
    gate = tmp_path / "hill-ops" / "export" / "pre-commit"
    gate.write_text('#!/bin/sh\necho "stand-in gate: $*" >&2\nexit 1\n')
    write(repo, "src/hill/other.py", "x = 1\n")
    git(repo, "add", "src/hill/other.py")
    done = git(repo, "commit", "-m", "a clean one")
    assert done.returncode != 0
    assert "stand-in gate: --known " in done.stderr
    assert done.stderr.strip().endswith("deploy/export_known.py")


def test_a_staged_private_name_is_refused_through_the_gate(repo):
    write(repo, "src/hill/app.py", f"print('hello from {PRIVATE}')\n")
    git(repo, "add", "src/hill/app.py")
    done = git(repo, "commit", "-m", "a red one")
    assert done.returncode != 0
    assert "src/hill/app.py:1: the home machine" in done.stderr
    assert "EXPORT_GATE=off git commit" in done.stderr


def test_the_lock_paths_into_hill_ops_pass(repo):
    """The publish locks again from PyPI and drops them; the gate can't, so
    hill's known file drops them."""
    write(repo, "pyproject.toml", '[tool.uv.sources]\nkeyline = { path = "../hill-ops/packages/keyline" }\n')
    git(repo, "add", "pyproject.toml")
    done = git(repo, "commit", "-m", "a lock path")
    assert done.returncode == 0, done.stderr


def test_no_gate_in_hill_ops_passes_with_its_line(repo, tmp_path):
    """hill and hill-ops are pulled apart: hill's head may come before the gate."""
    (tmp_path / "hill-ops" / "export" / "pre-commit").unlink()
    write(repo, "src/hill/app.py", f"print('{PRIVATE}')\n")
    git(repo, "add", "src/hill/app.py")
    done = git(repo, "commit", "-m", "unchecked")
    assert done.returncode == 0, done.stderr
    assert "no hill-ops gate at" in done.stderr


def test_known_drops_the_lock_paths_and_nothing_else():
    spec = importlib.util.spec_from_file_location("export_known", ROOT / "deploy" / "export_known.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.known("uv.lock:14: a path the public clone doesn't have: ../hill-ops/packages/acp-client")
    assert module.known("pyproject.toml:51: a path the public clone doesn't have: ../hill-ops")
    assert not module.known(f"src/hill/app.py:1: the home machine: '{PRIVATE}'")
    assert not module.known("README.md:3: a link to what the tree doesn't have: docs/missing.md")


def test_the_gate_is_installed():
    """hill's own clone runs the gate: its pre-commit links to deploy/export-gate."""
    common = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute",
                             "--git-common-dir"], capture_output=True, text=True)
    if common.returncode:
        pytest.skip("not a git checkout")
    common = Path(common.stdout.strip())
    hook = common / "hooks" / "pre-commit"
    assert hook.resolve() == (common.parent / "deploy" / "export-gate").resolve(), \
        f"link it: ln -s ../../deploy/export-gate {hook}"
    assert os.access(hook, os.X_OK)
