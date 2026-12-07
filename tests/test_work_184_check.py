"""work/184/check, the item's live check, on transcripts of the test's own (HOME is a temporary
folder): a press of the band's *what's next* with consent passes, one without fails, and what
only mentions a press (typed words, another chip, a quoted line) is not yet."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path(__file__).parents[1] / "work" / "184" / "check"
# The public repo has no work/ (hill-ops's export drops it), so none of this runs there.
pytestmark = pytest.mark.skipif(not CHECK.exists(), reason="no work/ in the exported tree")
HEAD = "The hill plugin sent a message:"
TAIL = "\n\nThis is how Claude Code surfaces a prompt a plugin submits between turns."
AT = "2099-01-01T10:00:00.000Z"  # after the check's SINCE, whatever it is set to


def press(text="what's next", consent=True, at=AT, name="hill"):
    e = {"type": "user", "timestamp": at, "origin": {"kind": "plugin", "name": name},
         "message": {"role": "user", "content": f"{HEAD}\n{text}{TAIL}"}}
    if consent:
        e["consent"] = {"isHonoured": True}
    return e


def typed(text="what's next"):
    return {"type": "user", "timestamp": AT, "message": {"role": "user", "content": text}}


def run(tmp_path, *lines):
    d = tmp_path / ".claude" / "projects" / "-p-projects-hill"
    d.mkdir(parents=True)
    (d / "s.jsonl").write_text("".join(json.dumps(e) + "\n" for e in lines) + "not json\n")
    r = subprocess.run([sys.executable, str(CHECK)], capture_output=True, text=True,
                       env={**os.environ, "HOME": str(tmp_path)})
    return r.returncode, r.stdout


def test_a_press_with_consent_passes(tmp_path):
    code, out = run(tmp_path, press())
    assert code == 0 and out.startswith("pass: 1 press"), out


def test_a_press_without_consent_fails(tmp_path):
    code, out = run(tmp_path, press(), press(consent=False))
    assert code == 1 and "1 of 2" in out, out


def test_no_transcript_is_not_yet(tmp_path):
    (tmp_path / ".claude" / "projects").mkdir(parents=True)
    r = subprocess.run([sys.executable, str(CHECK)], capture_output=True, text=True,
                       env={**os.environ, "HOME": str(tmp_path)})
    assert r.returncode == 2 and r.stdout.startswith("not yet"), r.stdout


@pytest.mark.parametrize("line", [
    typed(),                                                   # typed, as before the chip
    typed(f"{HEAD}\nwhat's next"),                             # typed or pasted: no plugin origin
    press(text="go"),                                          # another chip's press
    press(text="commit and push"),
    press(text="what's next here"),                            # a longer prompt: not the chip's words
    press(name="other"),                                       # another plugin's
    press(at="2000-01-01T10:00:00.000Z"),                      # before SINCE
    {"type": "assistant", "timestamp": AT, "origin": {"kind": "plugin", "name": "hill"},
     "message": {"role": "assistant", "content": f"{HEAD}\nwhat's next"}},   # a reply quoting one
    {"type": "user", "timestamp": AT, "origin": {"kind": "plugin", "name": "hill"},
     "message": {"role": "user", "content": f"the transcript says: {HEAD}\nwhat's next"}},  # not at its head
], ids=["typed", "typed-with-the-head", "go", "commit-and-push", "longer", "other-plugin", "before-since",
        "assistant-quote", "mid-text"])
def test_a_mention_is_not_a_press(tmp_path, line):
    code, out = run(tmp_path, line)
    assert code == 2 and out.startswith("not yet"), out
