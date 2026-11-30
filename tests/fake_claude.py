"""A stand-in for `claude` in palace's tests: it writes what it was started
with to $FAKE_CLAUDE_LOG, as JSON (its arguments, its folder, palace's
variables in its environment, and how palace's file for its session
stood), then exits, or kills itself with $FAKE_CLAUDE_SIGNAL."""

import json
import os
import signal
import sys

from hill import claude

with open(os.environ["FAKE_CLAUDE_LOG"], "w") as log:
    json.dump({
        "argv": sys.argv[1:],
        "cwd": os.getcwd(),
        "env": {k: v for k, v in os.environ.items() if k in ("PALACE_CLAUDE_KEY", "PALACE_SELECT", "PALACE_STATE_HOME")},
        "state": claude.state_of(os.environ["PALACE_CLAUDE_KEY"]),
    }, log)
if name := os.environ.get("FAKE_CLAUDE_SIGNAL"):
    os.kill(os.getpid(), signal.Signals[name])
