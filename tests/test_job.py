"""What palace reads of a dead job and how it starts it again (work/122):
the names it reads, the commands it builds, and what it makes of their
answers, through a stand-in for `run`, so nothing here reaches ssh or
systemctl."""

import pytest

from hill import job


@pytest.mark.parametrize("name, parsed", [
    ("server:systemd:watch.timer", job.Job("server", "systemd", "watch.timer")),
    ("mac:systemd:a@b_c-d.service", job.Job("mac", "systemd", "a@b_c-d.service")),
    ("mac:pid:~/run/x.pid", job.Job("mac", "pid", "~/run/x.pid")),
    ("kaggle:pierreb/kernel", job.Job(None, "kaggle", "pierreb/kernel")),
    ("build-box2:pid:/run/x.pid", job.Job("build-box2", "pid", "/run/x.pid")),  # any machine's name
])
def test_a_jobs_name_reads_as_its_host_kind_and_target(name, parsed):
    assert job.parse(name) == parsed


@pytest.mark.parametrize("name", [
    "server:systemd:x; rm -rf ~", "server:systemd:a b", "server:systemd:$(id)", "server:systemd:`id`",
    "server:systemd:", "server:systemd:a\\x2d", "server:systemd:-H", "server:systemd:--all", "kaggle:", "server:cron:x",
    # the host reaches ssh as its argument: a name, never an option or what a shell reads
    "-oProxyCommand=id:systemd:x", "-x:systemd:x", "a b:systemd:x", "$(id):systemd:x", ":systemd:x", "a;b:systemd:x", "", None, 3,
])
def test_a_name_a_shell_would_read_or_that_isnt_a_job_parses_to_nothing(name):
    assert job.parse(name) is None


def test_a_systemd_jobs_commands_run_here_through_sh_and_elsewhere_through_ssh():
    timer = job.parse("server:systemd:watch.timer")
    here, there = job.why_argv(timer, "server"), job.why_argv(timer, "mac")
    assert here[:2] == ["sh", "-c"]
    assert there[:-1] == [*job.SSH, "server"] and there[-1] == here[2]
    assert "BatchMode=yes" in there
    script = here[2]
    assert "systemctl --user show -p ActiveState,Result,UnitFileState,Triggers watch.timer" in script
    assert f"journalctl --user -n {job.LINES}" in script and "Triggers --value watch.timer" in script
    start_here, start_there = job.start_argv(timer, "server")[2], job.start_argv(timer, "mac")[-1]
    assert "systemctl --user start watch.timer" in start_here and "reset-failed" in start_here
    assert "enable" not in start_here  # start, never enable
    assert job.SCAN not in start_here and job.SCAN in start_there  # the host's scan, where it isn't this one


@pytest.mark.parametrize("name", ["mac:pid:~/x.pid", "kaggle:pierreb/k"])
def test_a_pid_or_kaggle_job_has_no_command(name, monkeypatch):
    ran = []
    monkeypatch.setattr(job, "run", lambda argv, seconds, stop=None: ran.append(argv) or (0, ""))
    parsed = job.parse(name)
    assert job.why_argv(parsed, "mac") is None and job.start_argv(parsed, "mac") is None
    assert job.read(parsed, "mac") == {"lines": []}
    assert "error" in job.start(parsed, "mac")
    assert ran == []


SAID = """ActiveState=inactive
Result=success
UnitFileState=disabled
Triggers=watch.service
--- journal ---
2026-11-11T00:35:28+01:00 server systemd[1422]: Starting watch.service - Watcher...
2026-11-11T00:35:46+01:00 server watch.sh[3792368]: Traceback (most recent call last):
-- Boot 26990720d5f74fe986cbaece2fc5c5a2 --"""


def test_the_hosts_answer_reads_as_a_state_and_short_journal_lines(monkeypatch):
    monkeypatch.setattr(job, "run", lambda argv, seconds, stop=None: (0, SAID))
    said = job.read(job.parse("server:systemd:watch.timer"), "mac")
    assert said == {"state": "inactive, result success · disabled: it stops again at the next boot", "lines": [
        "11-11 00:35:28 systemd[1422]: Starting watch.service - Watcher...",
        "11-11 00:35:46 watch.sh[3792368]: Traceback (most recent call last):",
        "-- Boot 26990720d5f74fe986cbaece2fc5c5a2 --"]}


def test_a_host_that_doesnt_answer_says_why(monkeypatch):
    monkeypatch.setattr(job, "run", lambda argv, seconds, stop=None: (255, "ssh: connect to host server port 22: Operation timed out"))
    said = job.read(job.parse("server:systemd:watch.timer"), "mac")
    assert said == {"lines": [], "error": "ssh: connect to host server port 22: Operation timed out"}
    assert job.start(job.parse("server:systemd:watch.timer"), "mac") == {
        "error": "ssh: connect to host server port 22: Operation timed out"}


def test_a_good_start_says_when_and_the_new_state(monkeypatch):
    monkeypatch.setattr(job, "run", lambda argv, seconds, stop=None: (0, "ActiveState=active\nResult=success\nUnitFileState=enabled"))
    started = job.start(job.parse("server:systemd:watch.timer"), "mac")
    assert started["state"] == "active, result success" and len(started["started"]) == 5


def test_the_view_before_the_host_answers():
    assert job.view({"name": "server:systemd:w.timer", "detail": "inactive, result failed"}, "mac") == {
        "name": "server:systemd:w.timer", "detail": "inactive, result failed", "lines": [], "reads": True,
        "host": "server", "said": "reading server…"}
    assert job.view({"name": "mac:systemd:w.timer", "detail": "failed"}, "mac")["said"] == "reading here…"
    for name, detail in [("server:systemd:w.timer", "no such unit"), ("mac:pid:~/x.pid", "pid 7 gone")]:
        shown = job.view({"name": name, "detail": detail}, "mac")
        assert not shown["reads"] and shown["detail"] == detail and "said" not in shown
    kaggle = job.view({"name": "kaggle:pierreb/k", "detail": "error"}, "mac")
    assert kaggle["lines"] == ["https://www.kaggle.com/code/pierreb/k"] and not kaggle["reads"]
    assert job.view({"name": "server:systemd:x; rm -rf ~"}, "mac")["error"] == "palace doesn't read this job's name"
    assert job.view({}, "mac")["error"] == "the scan names no job"


def test_a_command_gets_no_terminal_input_and_stops_when_palace_does():
    """A prompt can't take palace's keys: stdin is closed, so `cat` ends at
    once. And a host that hangs is stopped as palace quits."""
    import threading
    import time
    assert job.run(["sh", "-c", "cat; echo done"], 5) == (0, "done")
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    began = time.monotonic()
    assert job.run(["sleep", "30"], 60, stop) == (124, "stopped")
    assert time.monotonic() - began < 5
    assert job.run(["sleep", "30"], 0.3)[0] == 124
