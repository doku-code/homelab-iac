#!/usr/bin/env python3
"""Offline: Remote Control servers under systemd (#697): scripts/claude_rc.py, services/claude-rc/ and
`make claude-rc-install`. No claude, no tmux and no systemd unit is started: the session list, tmux, systemctl and the
exec are stand-ins; HOME is a temporary directory throughout.

Checks:
- the project file: the repository's homelab.env and the example parse; every malformed key or value is refused
  (bypassPermissions included);
- the command: `claude remote-control` with the file's spawn mode, capacity (not in session mode), permission mode and
  name, and nothing that sends or replays a turn (no prompt, --continue, -p); entered in the directory, without any
  ANTHROPIC_* variable or cloud-provider switch;
- the recovery (#1065): the recorded conversation comes back by its own way (a server's session, a terminal), three
  times at most, then a new one with the old record kept; an outage, a sign-out and quick restarts of a conversation that
  works do not count; another session in the checkout never becomes the record, `adopt` does; the readiness says
  process, sign-in and connection apart, for enabled units only;
- one lead per directory: a running session of the account in the directory (any kind, a trailing slash or a link
  hides nothing) is waited for; a finished session, a dead server's
  row, another directory or another directory's tmux session does not; unreadable sessions exit 1; an invalid file or
  claude missing exit 2;
- the failure report: the series and labels pushed, 1 on failure, 0 before each exec;
- the other direction (scripts/lead-session.py's check, in tests/lead-session.py) and both install refusals;
- the unit: restart with stepped backoff, a burst limit, direct restarts so OnFailure= runs once, exit 2 and 3 not
  retried, the whole control group stopped, ANTHROPIC_* unset, a login shell, ordered after lead-session.service;
  `systemd-analyze verify` on the rendered units where systemd-analyze exists;
- `make claude-rc-install`: approval, project name, files and modes, installed not enabled, refusals.
Not covered: Claude Code and systemd themselves (the validation runbook in docs/guides/claude-rc.md, on the VM).
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.append(str(ROOT / "tests/fixtures"))
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends

scratch.install(Path(__file__).stem)
HOME = Path(tempfile.mkdtemp(prefix="home."))
os.environ["HOME"] = str(HOME)  # never the account's own ~/.config
os.environ["JOB_METRICS_URL"] = "http://127.0.0.1:9/api/v1/import/prometheus"

import claude_rc as rc  # noqa: E402
import openproject_dispatch as dp  # noqa: E402

SERVICE = ROOT / "services/claude-rc"
PROJECT_DIR = Path(tempfile.mkdtemp(prefix="project."))
GOOD = {"RC_DIRECTORY": str(PROJECT_DIR), "RC_SPAWN": "same-dir", "RC_CAPACITY": "1", "RC_PERMISSION_MODE": "auto",
        "RC_NAME": "Homelab - Orchestrator"}
PUSHED = []
rc.job_metrics.push = lambda text, url, timeout=10.0: PUSHED.append((text, url))


def text_of(values):
    return "".join(f"{k}={v}\n" for k, v in values.items())


def write_project(name, values=None, directory=None):
    path = HOME / ".config/claude-rc" / f"{name}.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text_of(values or {**GOOD, "RC_DIRECTORY": str(directory or PROJECT_DIR)}))
    return path


def clear_projects():
    shutil.rmtree(HOME / ".config/claude-rc", ignore_errors=True)


class Fake:
    """Sessions.lead() rows; a `run` answering tmux and systemctl; an execvpe that records."""

    def __init__(self, rows=(), tmux=None, tmux_display=0, systemctl=None, error=None, no_tmux=False):
        self.rows, self.tmux, self.tmux_display, self.error, self.no_tmux = list(rows), tmux, tmux_display, error, no_tmux
        self.systemctl = systemctl or {}
        self.calls, self.execs, self.sleeps, self.on_sleep, self.live = [], [], [], None, None

    def lead(self):
        if self.error:
            raise RuntimeError(self.error)
        return self.rows

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[0] == "tmux":
            if self.no_tmux:
                raise FileNotFoundError("tmux")
            if argv[1] == "has-session":
                return subprocess.CompletedProcess(argv, 0 if self.tmux else 1, b"", b"")
            return subprocess.CompletedProcess(argv, self.tmux_display, f"{self.tmux}\n" if self.tmux else "", "")
        if argv[0] == "systemctl":
            answer = self.systemctl.get((argv[2], argv[-1]))
            if argv[2] == "show":
                return subprocess.CompletedProcess(argv, 0, "ActiveState=inactive\nNRestarts=0\n", "")
            default = "inactive" if argv[2] == "is-active" else "disabled"
            return subprocess.CompletedProcess(argv, 0 if answer in ("active", "enabled") else 3, f"{answer or default}\n", "")
        raise AssertionError(f"unexpected command {argv}")

    def execvpe(self, file, argv, env):
        self.execs.append((file, argv, env, os.getcwd()))


def run_project(fake, project="homelab", gone=lambda pid: False, online=lambda: True, account=lambda run: True):
    """cmd_run with a clock that the stand-in sleep advances: no real wait; fake.on_sleep runs after each sleep."""
    out = io.StringIO()
    here = os.getcwd()
    now = [0.0]

    def sleep(seconds):
        fake.sleeps.append(seconds)
        now[0] += seconds
        if fake.on_sleep:
            fake.on_sleep()
    try:
        code = rc.cmd_run(project, fake, fake.run, out, fake.execvpe, gone, sleep=sleep, clock=lambda: now[0],
                          live=lambda *a, **k: fake.live, online=online, account=account)
    finally:
        os.chdir(here)
    return code, out.getvalue()


def test_project_file():
    homelab = (SERVICE / "homelab.env").read_text().replace("@REPOSITORY@", str(PROJECT_DIR))
    settings = rc.parse(homelab)
    assert settings == {"directory": PROJECT_DIR.resolve(), "spawn": "same-dir", "capacity": 1, "mode": "auto",
                        "name": "Homelab - Orchestrator", "memory": None, "cpus": None}, settings
    # #697 review 2 N3: a directory other accounts may write into is refused: world-writable, or group-writable by a
    # group with another member; group-writable by the owner's own private group (umask 002) is accepted.
    with tempfile.TemporaryDirectory() as tmp:
        values = {**GOOD, "RC_DIRECTORY": tmp}
        os.chmod(tmp, 0o777)
        try:
            rc.parse(text_of(values))
            raise AssertionError("a world-writable directory accepted")
        except rc.ProjectFileError as error:
            assert "writable by other accounts (mode 777)" in str(error), error
        os.chmod(tmp, 0o770)
        saved = rc.shared_group
        try:
            rc.shared_group = lambda gid, uid: False
            assert rc.parse(text_of(values))["directory"] == Path(tmp).resolve(), "the owner's private group"
            rc.shared_group = lambda gid, uid: True
            try:
                rc.parse(text_of(values))
                raise AssertionError("a directory writable by a shared group accepted")
            except rc.ProjectFileError as error:
                assert "writable by other accounts (mode 770)" in str(error), error
        finally:
            rc.shared_group = saved
        os.chmod(tmp, 0o700)
    assert rc.shared_group(0, os.getuid()) if os.getuid() else True, "root's group has another member than this account"
    assert rc.shared_group(2 ** 31 - 7, os.getuid()) is True, "an unknown group counts as shared"
    example = (SERVICE / "example.env.example").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        assert rc.parse(re.sub(r"^RC_DIRECTORY=.*$", f"RC_DIRECTORY={tmp}", example, flags=re.M)) == {
            "directory": Path(tmp).resolve(), "spawn": "same-dir", "capacity": 1, "mode": "auto", "name": "RC validation",
        "memory": None, "cpus": None}
        # #697 review MAJOR 2: a directory of another account, directly or through a link, is refused. Another account:
        # root's /usr, or, when this test runs as root (the CI container, #798), a directory handed to nobody.
        if os.getuid() == 0:
            foreign = Path(tmp) / "nobodys"
            foreign.mkdir(mode=0o700)
            os.chown(foreign, 65534, 65534)
        else:
            foreign = Path("/usr")
        owner = foreign.stat().st_uid
        assert owner != os.getuid(), (foreign, owner)
        link = Path(tmp) / "elsewhere"
        link.symlink_to(foreign)
        for directory in (str(foreign), str(link)):
            try:
                rc.parse(text_of({**GOOD, "RC_DIRECTORY": directory}))
                raise AssertionError(f"accepted another account's {directory}")
            except rc.ProjectFileError as error:
                assert f"belongs to uid {owner}," in str(error) and "own directories only" in str(error), error
    assert "RC_DIRECTORY=/home/ubuntu/repos/homelab-iac-rc-validation\n" in example, "the example is the validation instance"
    assert "every privilege of the account" in example and "one directory has one project" in example
    bad = [({**GOOD, "RC_EXTRA": "x"}, "not one of"), ({k: v for k, v in GOOD.items() if k != "RC_NAME"}, "missing RC_NAME"),
           ({**GOOD, "RC_DIRECTORY": "relative/dir"}, "RC_DIRECTORY"), ({**GOOD, "RC_DIRECTORY": "/nonexistent/x"}, "RC_DIRECTORY"),
           ({**GOOD, "RC_SPAWN": "fork"}, "RC_SPAWN"), ({**GOOD, "RC_CAPACITY": "0"}, "RC_CAPACITY"),
           ({**GOOD, "RC_CAPACITY": "33"}, "RC_CAPACITY"), ({**GOOD, "RC_CAPACITY": "two"}, "RC_CAPACITY"),
           ({**GOOD, "RC_CAPACITY": "5"}, "from 1 to 4"), ({**GOOD, "RC_CAPACITY": "10"}, "from 1 to 4"),
           ({**GOOD, "RC_PERMISSION_MODE": "bypassPermissions"}, "RC_PERMISSION_MODE"),
           ({**GOOD, "RC_NAME": "a\"; rm -rf ~"}, "RC_NAME"), ({**GOOD, "RC_NAME": ""}, "RC_NAME")]
    for values, expected in bad:
        try:
            rc.parse(text_of(values))
        except rc.ProjectFileError as error:
            assert expected in str(error), (values, error)
        else:
            raise AssertionError(f"accepted: {values}")
    try:
        rc.parse(text_of(GOOD) + "RC_SPAWN=worktree\n")
        raise AssertionError("a key twice")
    except rc.ProjectFileError as error:
        assert "twice" in str(error)
    for name in ("Homelab", "../x", "a" * 33, ""):
        try:
            rc.load(name)
            raise AssertionError(name)
        except rc.ProjectFileError as error:
            assert "project" in str(error), error
    assert rc.parse("# comment\n\n" + text_of(GOOD))["capacity"] == 1
    assert rc.CAPACITY_MAX == 4 and rc.parse(text_of({**GOOD, "RC_CAPACITY": "4"}))["capacity"] == 4


def test_command_and_environment():
    clear_projects()
    write_project("homelab")
    fake = Fake()
    PUSHED.clear()
    os.environ.update(ANTHROPIC_API_KEY="k", ANTHROPIC_BASE_URL="u", ANTHROPIC_SOMETHING_NEW="x", CLAUDE_CODE_USE_BEDROCK="1")
    try:
        code, out = run_project(fake)
    finally:
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_SOMETHING_NEW", "CLAUDE_CODE_USE_BEDROCK"):
            os.environ.pop(k)
    assert "starting in" in out, out
    ((file, argv, env, cwd),) = fake.execs
    assert file == rc.claude_binary() and argv == [file, "remote-control", "--spawn", "same-dir", "--capacity", "1",
                                         "--permission-mode", "auto", "--name", "Homelab - Orchestrator"], argv
    assert cwd == str(PROJECT_DIR.resolve()), cwd
    assert not any(k.startswith("ANTHROPIC_") for k in env) and "CLAUDE_CODE_USE_BEDROCK" not in env and env["PATH"] == os.environ["PATH"]
    assert not {"--continue", "-c", "--session-id", "-p", "--print", "--resume"} & set(argv), "nothing re-sends or replays a turn"
    assert PUSHED == [(f'homelab_remote_control_failed{{project="homelab",instance="{rc.instance()}"}} 0\n',
                       os.environ["JOB_METRICS_URL"])], PUSHED
    session = rc.argv({**rc.load("homelab"), "spawn": "session"})
    assert session == [rc.claude_binary(), "remote-control", "--spawn", "session", "--permission-mode", "auto", "--name",
                       "Homelab - Orchestrator"], "no capacity in session mode"
    # claude not on the login shell's PATH: exit 2, not retried
    def missing(*_):
        raise FileNotFoundError("claude")
    fake.execvpe = missing
    assert run_project(fake)[0] == rc.CONFIG_ERROR


def test_one_lead_per_directory():
    clear_projects()
    write_project("homelab")
    here = str(PROJECT_DIR)
    link = Path(tempfile.mkdtemp()) / "link"
    link.symlink_to(PROJECT_DIR)
    # A session with a process in the directory: the start waits (no exec), then exits BUSY, which systemd retries,
    # and reports the project as failed. A pid that cannot be read counts (fails closed).
    busy = [{"kind": "interactive", "cwd": here, "pid": 41, "status": "idle"},
            {"kind": "background", "cwd": here + "/", "pid": 42, "state": "working"},  # the dispatcher's lead
            {"kind": "something-new", "cwd": str(link), "pid": 43},
            {"kind": "interactive", "cwd": here, "pid": "unreadable"},
            {"kind": "interactive", "pid": 46}]  # no directory: counts for every one
    for row in busy:
        fake = Fake([row])
        PUSHED.clear()
        code, out = run_project(fake)
        assert code == rc.BUSY and not fake.execs, (row, out)
        assert sum(fake.sleeps) == rc.WAIT_LIMIT and set(fake.sleeps) == {rc.WAIT_STEP}, fake.sleeps
        assert out.count(": waiting (checked every") == 1 and f"not started after {rc.WAIT_LIMIT} s (systemd retries)" in out, out
        assert [t for t, _ in PUSHED] == [f'homelab_remote_control_failed{{project="homelab",instance="{rc.instance()}"}} 1\n'], PUSHED
    assert rc.BUSY not in (rc.CONFIG_ERROR, rc.REFUSED, rc.UNREADABLE, 0)
    # The session ends while the launcher waits: it starts at the next check.
    fake = Fake([busy[1]])
    fake.on_sleep = lambda: fake.rows.clear()
    code, out = run_project(fake)
    assert len(fake.execs) == 1 and fake.sleeps == [rc.WAIT_STEP] and "waiting" in out and "starting in" in out, out
    # No pid: no process, whatever the state (REF-claude-code-2-1-335): the rows a crash or a reboot left behind, the
    # previous server's included. A pid whose process is gone, another directory, a worktree: not this directory's.
    allowed = [{"kind": "background", "cwd": here, "state": "done"}, {"kind": "background", "cwd": here, "state": "stopped"},
               {"kind": "interactive", "cwd": here, "state": "working"}, {"kind": "background", "cwd": here, "state": "blocked"},
               {"kind": "interactive", "cwd": here, "state": "a-new-state"}, {"kind": "interactive"},
               {"kind": "interactive", "cwd": here, "pid": 99},  # the server this unit ran before a crash: its process is gone
               {"kind": "interactive", "cwd": "/home/ubuntu/repos/another", "pid": 44},
               {"kind": "interactive", "cwd": here + "/.claude/worktrees/x", "pid": 45}]
    for row in allowed:
        fake = Fake([row])
        code, out = run_project(fake, gone=lambda pid: pid == 99)
        assert code == rc.UNREADABLE and len(fake.execs) == 1 and not fake.sleeps, (row, out)  # UNREADABLE: the stand-in exec returned
    assert rc.process_gone(os.getpid()) is False and rc.running({"pid": os.getpid()}) is True
    assert rc.running({"state": "working"}) is False and rc.running({"pid": "x"}) is True
    # Another instance's server holds the directory's lock (taken before the exec, kept by the server): wait, then
    # BUSY; released, the start runs. The lock is released when no exec happens, so the runs above did not keep it.
    held = rc.take_lock(PROJECT_DIR.resolve())
    assert held is not None, "no run above kept the lock"
    assert os.get_inheritable(held.handle.fileno()), "kept across the exec: the server holds it"
    try:
        fake = Fake()
        code, out = run_project(fake)
        assert code == rc.BUSY and "holds" in out and "(its lock)" in out and not fake.execs, out
        fake = Fake()
        fake.on_sleep = held.release
        code, out = run_project(fake)
        assert len(fake.execs) == 1 and fake.sleeps == [rc.WAIT_STEP], out
    finally:
        held.release()
    # #697 review 2: the one state module (tests/shared-clients.py one_state_module): the lock is local_state's.
    source = (ROOT / "scripts/claude_rc.py").read_text()
    assert "local_state.Lock(" in source and not re.search(r"fcntl\.flock\(|os\.replace\(|tempfile\.mkstemp\(", source)
    lock = rc.lock_path(PROJECT_DIR.resolve())
    assert lock.parent == HOME / ".config/claude-rc/locks" and lock.parent.stat().st_mode & 0o777 == 0o700
    # tmux is not asked: what counts is a running conversation, and a terminal without one holds nothing (#1065)
    fake = Fake(tmux=here)
    assert run_project(fake)[0] != rc.BUSY and len(fake.execs) == 1 and not [c for c in fake.calls if c[0] == "tmux"]
    fake = Fake(error="claude agents did not end within 120 s")
    code, out = run_project(fake)
    assert code == rc.UNREADABLE and "could not be read" in out and not fake.execs, out
    write_project("broken", {**GOOD, "RC_SPAWN": "fork"})
    fake = Fake()
    code, out = run_project(fake, "broken")
    assert code == rc.CONFIG_ERROR and "RC_SPAWN" in out and not fake.execs and not fake.calls, out
    assert run_project(Fake(), "absent")[0] == rc.CONFIG_ERROR
    # The one reading of sessions and directories is the dispatcher's.
    source = (ROOT / "scripts/claude_rc.py").read_text()
    assert "dp.same_dir" in source and "sessions.lead()" in source and "def same_dir" not in source and '"agents"' not in source
    assert rc.dp.same_dir is dp.same_dir


def session_file(home, pid, **values):
    path = home / ".claude/sessions" / f"{pid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": pid, "cwd": str(PROJECT_DIR), "kind": "interactive", "startedAt": 1, "status": "idle", **values}))
    return path


ONE, TWO = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
SERVED = ["/x/claude", "--print", "--sdk-url", "https://api.anthropic.com/v1/code/sessions/cse_01SERVED0000001"]


def test_live_conversation():
    home, here = Path(tempfile.mkdtemp()), PROJECT_DIR.resolve()
    lines = {11: ["claude", "--resume"], 12: SERVED, 13: ["vim"], 14: ["claude"], 15: ["claude"]}
    look = lambda **kw: rc.live_conversation(here, home, gone=lambda p: p == 14, cmdline=lines.get, **kw)  # noqa: E731
    assert look() is None
    session_file(home, 13, sessionId=ONE)                       # a reused pid: not Claude Code
    session_file(home, 14, sessionId=ONE)                       # its process is gone
    session_file(home, 15, sessionId=ONE, cwd="/elsewhere")     # another directory
    (home / ".claude/sessions/16.json").write_text("{")         # half written
    session_file(home, 15, sessionId=ONE, kind="sdk")
    assert look() is None
    session_file(home, 11, sessionId=ONE, bridgeSessionId="session_01BYHAND00000001", startedAt=5)
    assert look() == {"pid": 11, "status": "idle", "via": "terminal", "session": "session_01BYHAND00000001", "conversation": ONE}
    session_file(home, 12, sessionId=TWO, startedAt=9)
    assert look()["conversation"] == ONE, "a second, later session does not take the place"
    assert look(prefer=TWO) == {"pid": 12, "status": "idle", "via": "server", "session": "session_01SERVED0000001", "conversation": TWO}
    for bad in (None, {}, {"via": "server", "session": "session_x; rm"}, {"via": "terminal", "conversation": "--help"}, {"via": "x"}):
        assert rc.valid(bad) is None, bad


SERVER = {"via": "server", "session": "session_01SERVED0000001", "conversation": TWO}
HAND = {"via": "terminal", "session": "session_01BYHAND00000001", "conversation": ONE}


def started(**kw):
    """The command of the next start, and what it said."""
    fake = Fake()
    out = run_project(fake, **kw)[1]
    return (fake.execs[0][1] if fake.execs else None), out, fake


def test_recovery():
    clear_projects()
    write_project("homelab")
    rc.write_state("homelab", {"record": SERVER})
    for n in range(rc.RECOVERY_TRIES):
        argv, out, _ = started()
        assert argv[1:] == ["remote-control", "--session-id", SERVER["session"], "--permission-mode", "auto", "--name",
                            "Homelab - Orchestrator"] and "the recorded conversation (server)" in out, (argv, out)
    # the server's session does not come back: the same conversation in a terminal; that neither: a new one, the old kept
    for n in range(rc.RECOVERY_TRIES):
        argv, out, fake = started()
        assert argv[:2] == ["bash", "-c"] and argv[2].startswith("set -o pipefail; umask 077; script -qefc "), argv
        assert f"--resume {TWO} --remote-control " in argv[2] and "| tail -c 8000 > " in argv[2], "never in the journal"
    env = fake.execs[0][2]
    assert all(env[k] == v for k, v in rc.NO_QUESTION.items()) and env["TERM"], "nobody is there to answer a question"
    folder = HOME / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(PROJECT_DIR.resolve()))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "bridge-pointer.json").write_text(json.dumps({"sessionId": SERVER["session"]}))
    for n in range(2):  # and the pointer, which still names the old one, does not bring it back
        argv, out, _ = started()
        assert "--spawn" in argv and "a new conversation" in out, (argv, out)
    state = rc.read_state("homelab")
    assert [r["conversation"] for r in state["lost"]] == [TWO] and "record" not in state and state["lost_at"] > 0
    # no state yet: the server's own pointer; a pointer or a state file that is not understood: a new conversation
    clear_projects()
    write_project("homelab")
    (folder / "bridge-pointer.json").write_text(json.dumps({"sessionId": "session_01POINTER000001"}))
    assert started()[0][2:4] == ["--session-id", "session_01POINTER000001"]
    (folder / "bridge-pointer.json").write_text(json.dumps({"sessionId": "--dangerous"}))
    rc.state_path("homelab").write_text("[")
    assert "--spawn" in started()[0]
    (folder / "bridge-pointer.json").unlink()


def test_terminal_command():
    """The real shell line with a stand-in claude: its exit code comes through, its last screen is kept, private."""
    if not shutil.which("script"):
        print("claude-rc: script not found: the terminal command SKIPPED")
        return
    with tempfile.TemporaryDirectory() as tmp:
        claude, last = Path(tmp) / "claude", Path(tmp) / "last screen"
        claude.write_text('#!/bin/sh\n[ -t 0 ] && [ -t 1 ] && echo "terminal: $*"\nexit 7\n')
        claude.chmod(0o755)
        saved, rc.claude_binary = rc.claude_binary, lambda: str(claude)
        try:
            command = rc.argv({**rc.parse(text_of(GOOD)), "name": "A (b) c"}, HAND, last)
        finally:
            rc.claude_binary = saved
        ended = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        assert ended.returncode == 7 and ended.stdout == "", ended
        assert f"terminal: --resume {ONE} --remote-control A (b) c --permission-mode auto" in last.read_text()
        assert last.stat().st_mode & 0o077 == 0


def test_outages_do_not_count():
    clear_projects()
    write_project("homelab")
    rc.write_state("homelab", {"record": HAND})
    for kw, why in (({"online": lambda: False}, "does not answer"), ({"account": lambda run: False}, "signed out")):
        for n in range(rc.RECOVERY_TRIES + 2):
            argv, out, fake = started(**kw)
            assert argv is None and why in out and sum(fake.sleeps) == rc.WAIT_LIMIT, out
    assert rc.read_state("homelab") == {"record": HAND}, "nothing counted, nothing set aside"
    answers = iter([False, False, True])  # the network comes back while the start waits
    argv, _, fake = started(online=lambda: next(answers))
    assert ONE in argv[2] and len(fake.sleeps) == 2
    # a conversation that works again is not one that failed to come back, however often it is restarted
    for n in range(rc.RECOVERY_TRIES * 2):
        assert ONE in started()[0][2]
        rc.cmd_check(["homelab"], answer(OK, LINE), io.StringIO(), live=lambda d, prefer=None: {"pid": 21, "status": "idle", **HAND})
    assert "lost" not in rc.read_state("homelab")
    # held by a conversation that Remote Control reaches: waited for, not reported as failed
    fake = Fake([{"kind": "interactive", "cwd": str(PROJECT_DIR), "pid": 41}])
    fake.live = {"pid": 41, **HAND}
    PUSHED.clear()
    assert run_project(fake)[0] == rc.BUSY and not PUSHED


OK, LINE = '{"loggedIn": true, "authMethod": "claude.ai"}', 'x users:(("claude",pid=21,fd=1))'


def answer(auth, sockets, enabled="enabled"):
    def run(argv, **kw):
        text = auth if "auth" in argv else enabled + "\n" if argv[0] == "systemctl" else sockets
        return subprocess.CompletedProcess(argv, 0, text, "")
    return run


def test_check():
    clear_projects()
    write_project("homelab")
    found = {"pid": 21, "status": "idle", **HAND}
    cases = [(found, OK, LINE, "111", 0), (None, OK, LINE, "010", 1), (found, '{"loggedIn": false}', LINE, "101", 1),
             (found, '{"loggedIn": true, "authMethod": "api_key"}', LINE, "101", 1), (found, "not json", LINE, "101", 1),
             (found, OK, 'users:(("claude",pid=210,fd=1))', "110", 1)]
    for live, auth, sockets, bits, code in cases:
        PUSHED.clear()
        assert rc.cmd_check(["homelab"], answer(auth, sockets), io.StringIO(), live=lambda d, prefer=None: live) == code, bits
        ((text, _),) = PUSHED
        assert "".join(re.findall(r'homelab_remote_control_ready\{[^}]*\} ([01])', text)) == bits, (bits, text)
        assert re.search(r"conversation_lost\{[^}]*\} 0\n", text)
        assert ("homelab_remote_control_failed" in text) == (code == 0), "a usable conversation ends an old failure"
    assert rc.read_state("homelab")["record"] == HAND
    # not enabled (stopped on purpose, or only installed): nothing is said about it
    PUSHED.clear()
    assert rc.cmd_check(["homelab"], answer(OK, LINE, "disabled"), io.StringIO(), live=lambda d, prefer=None: None) == 0
    assert [x for x, _ in PUSHED] == [f'homelab_remote_control_enabled{{project="homelab",instance="{rc.instance()}"}} 0\n']
    # another conversation, or one without Remote Control (it may wait at a question): not ready
    for live in ({"pid": 21, "status": "idle", **SERVER}, {**found, "session": None}):
        PUSHED.clear()
        assert rc.cmd_check(["homelab"], answer(OK, LINE), io.StringIO(), live=lambda d, prefer=None: live) == 1
        assert 'check="connected"} 0' in PUSHED[0][0] and "control_failed" not in PUSHED[0][0]
    rc.write_state("homelab", {"lost": ["x"], "lost_at": __import__("time").time() - 60})
    rc.cmd_check(["homelab"], answer(OK, LINE), io.StringIO(), live=lambda d, prefer=None: found)
    assert re.search(r"conversation_lost\{[^}]*\} 1\n", PUSHED[-1][0])


def test_record_is_not_taken_over():
    clear_projects()
    write_project("homelab")
    rc.write_state("homelab", {"record": SERVER})
    other = {"pid": 21, "status": "idle", **HAND}
    out = io.StringIO()
    rc.cmd_check(["homelab"], answer(OK, LINE), out, live=lambda d, prefer=None: other)
    assert rc.read_state("homelab")["record"] == SERVER and "not the recorded conversation" in out.getvalue()
    # the same conversation, now by hand: its way back changes
    same = {"pid": 21, "status": "idle", **SERVER, "via": "terminal"}
    rc.cmd_check(["homelab"], answer(OK, LINE), io.StringIO(), live=lambda d, prefer=None: same)
    assert rc.read_state("homelab")["record"] == {**SERVER, "via": "terminal"}
    # /clear: a new id in the same Remote Control session is the same conversation, and the new id is what comes back
    cleared = {"pid": 21, "status": "idle", **SERVER, "conversation": ONE}
    rc.cmd_check(["homelab"], answer(OK, LINE), io.StringIO(), live=lambda d, prefer=None: cleared)
    assert rc.read_state("homelab")["record"] == {**SERVER, "conversation": ONE}
    rc.write_state("homelab", {"record": SERVER})
    # the operator says so: the other one is the record, the former is kept; and back again, out of `lost`
    assert rc.cmd_adopt("homelab", io.StringIO(), live=lambda d: other) == 0
    state = rc.read_state("homelab")
    assert state["record"] == HAND and [x["conversation"] for x in state["lost"]] == [TWO]
    rc.cmd_adopt("homelab", io.StringIO(), live=lambda d: {"pid": 21, **SERVER})
    state = rc.read_state("homelab")
    assert state["record"] == SERVER and [x["conversation"] for x in state["lost"]] == [ONE] and state["lost_at"] == 0
    assert SERVER["session"] in started()[0]
    assert rc.cmd_adopt("homelab", io.StringIO(), live=lambda d: None) == rc.UNREADABLE


def test_limits():
    clear_projects()
    write_project("homelab", {**GOOD, "RC_MEMORY_MAX": "5200M", "RC_CPUS": "0-4"})
    assert rc.limits(rc.load("homelab")).splitlines()[1:] == ["[Service]", "MemoryMax=5200M", "MemorySwapMax=2G", "CPUAffinity=0-4"]
    write_project("homelab")
    assert rc.limits(rc.load("homelab")).splitlines()[1:] == ["[Service]"]
    for key, value in (("RC_MEMORY_MAX", "lots"), ("RC_MEMORY_MAX", "0G"), ("RC_CPUS", "0-4; x")):
        try:
            rc.parse(text_of({**GOOD, key: value}))
        except rc.ProjectFileError:
            continue
        raise AssertionError((key, value))


def test_report():
    PUSHED.clear()
    out = io.StringIO()
    assert rc.main(["report", "homelab", "failed"], out=out) == 0
    assert rc.main(["report", "homelab", "cleared"], out=out) == 0
    assert [t for t, _ in PUSHED] == [f'homelab_remote_control_failed{{project="homelab",instance="{rc.instance()}"}} {v}\n' for v in (1, 0)]
    assert rc.main(["report", 'x"}evil', "failed"], out=out) == rc.CONFIG_ERROR and len(PUSHED) == 2
    os.environ["JOB_METRICS_URL"], saved = "off", os.environ["JOB_METRICS_URL"]
    try:
        assert rc.main(["report", "homelab", "failed"], out=out) == 0 and len(PUSHED) == 2, "off disables the push"
    finally:
        os.environ["JOB_METRICS_URL"] = saved


def test_mutual_exclusion_checks():
    clear_projects()
    other = Path(tempfile.mkdtemp())
    write_project("homelab")
    write_project("elsewhere", directory=other)
    # lead-session's start check: only an instance for its directory, and only when it is not inactive or failed.
    for state, blocks in (("active", True), ("activating", True), ("reloading", True), ("inactive", False), ("failed", False)):
        fake = Fake(systemctl={("is-active", "claude-rc@homelab.service"): state})
        why = rc.active_for(PROJECT_DIR, fake.run)
        assert bool(why) is blocks and ["systemctl", "--user", "is-active", "claude-rc@elsewhere.service"] not in fake.calls, (state, why)
    assert rc.active_for(Path(tempfile.mkdtemp()), Fake().run) is None
    # The dispatcher's wake asks the same question (#697 review MAJOR 1); systemctl that cannot be asked counts.
    fake = Fake(systemctl={("is-active", "claude-rc@homelab.service"): "active"})
    assert "claude-rc@homelab.service" in dp.Sessions(run=fake.run).remote_control(PROJECT_DIR)
    fake = Fake()
    assert dp.Sessions(run=fake.run).remote_control(Path(tempfile.mkdtemp())) is None and not fake.calls
    silent = dp.Sessions(run=lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
    assert "could not be asked" in silent.remote_control(PROJECT_DIR)
    try:
        rc.active_for(PROJECT_DIR, lambda *a, **k: subprocess.CompletedProcess(a, 1, "", ""))
        raise AssertionError("no answer must not count as inactive")
    except RuntimeError:
        pass
    # An invalid file counts for every directory (fails closed).
    write_project("broken", {**GOOD, "RC_CAPACITY": "x"})
    fake = Fake(systemctl={("is-active", "claude-rc@broken.service"): "active"})
    assert rc.active_for(Path(tempfile.mkdtemp()), fake.run), "an unreadable file is not proof of another directory"
    (HOME / ".config/claude-rc/broken.env").unlink()
    # lead-session-install: refused while an instance for the checkout is enabled.
    out = io.StringIO()
    fake = Fake(systemctl={("is-enabled", "claude-rc@homelab.service"): "enabled"})
    assert rc.main(["lead-session-check", str(PROJECT_DIR)], run=fake.run, out=out) == rc.REFUSED and "disable" in out.getvalue()
    assert rc.main(["lead-session-check", str(other)], run=Fake().run, out=io.StringIO()) == 0
    # claude-rc-install: refused while lead-session.service is enabled for the same directory.
    units = HOME / ".config/systemd/user"
    units.mkdir(parents=True, exist_ok=True)
    (units / "lead-session.service").write_text(f"[Service]\nWorkingDirectory={PROJECT_DIR}\n")
    path = HOME / ".config/claude-rc/homelab.env"
    enabled = Fake(systemctl={("is-enabled", "lead-session.service"): "enabled"})
    assert rc.main(["install-check", "homelab", str(path)], run=enabled.run, out=io.StringIO()) == rc.REFUSED
    assert rc.main(["install-check", "homelab", str(path)], run=Fake().run, out=io.StringIO()) == 0, "disabled: allowed"
    assert rc.main(["install-check", "elsewhere", str(HOME / ".config/claude-rc/elsewhere.env")], run=enabled.run,
                   out=io.StringIO()) == 0, "another directory"
    (units / "lead-session.service").write_text("[Service]\n")
    assert rc.main(["install-check", "elsewhere", str(HOME / ".config/claude-rc/elsewhere.env")], run=enabled.run,
                   out=io.StringIO()) == rc.REFUSED, "a unit that does not name its directory counts for every one"
    (units / "lead-session.service").unlink()
    assert rc.main(["install-check", "homelab", str(path)], run=enabled.run, out=io.StringIO()) == 0, "not installed"
    # #697 review MINOR 3: a second project naming the same directory (through a link too) is refused, both ways
    link = Path(tempfile.mkdtemp()) / "same"
    link.symlink_to(PROJECT_DIR)
    twin = write_project("twin", directory=link)
    for project, file, other_name in (("twin", twin, "homelab"), ("homelab", path, "twin")):
        out = io.StringIO()
        assert rc.main(["install-check", project, str(file)], run=Fake().run, out=out) == rc.REFUSED, project
        assert f"{other_name} already names" in out.getvalue() and "one project per directory" in out.getvalue(), out.getvalue()
    twin.unlink()
    bad = write_project("bad", {**GOOD, "RC_SPAWN": "x"})
    assert rc.main(["install-check", "bad", str(bad)], run=Fake().run, out=io.StringIO()) == rc.CONFIG_ERROR
    # status only reads
    out = io.StringIO()
    fake = Fake()
    assert rc.main(["status"], sessions=fake, run=fake.run, out=out) == 1, "the invalid file is reported"
    assert "homelab:" in out.getvalue() and "a start would run" in out.getvalue() and "bad: invalid" in out.getvalue()
    assert all(c[0] == "tmux" or c[2] == "show" for c in fake.calls) and not fake.execs, fake.calls


def unit_text(name="claude-rc@.service"):
    return (SERVICE / name).read_text()


def test_units():
    text = unit_text()
    body = text.split("[Unit]", 1)[1]
    directive = lambda key: re.findall(rf"^{key}=(.*)$", body, re.M)  # noqa: E731
    assert directive("Restart") == ["always"] and directive("RestartSec") == ["10"]
    assert directive("RestartSteps") == ["4"] and directive("RestartMaxDelaySec") == ["160"], "stepped backoff"
    assert directive("RestartMode") == ["direct"], "OnFailure= once, when systemd gives up"
    assert directive("StartLimitIntervalSec") == ["600"] and directive("StartLimitBurst") == ["5"]
    assert directive("RestartPreventExitStatus") == [str(rc.CONFIG_ERROR)], "an invalid file is not retried"
    assert directive("OOMPolicy") == ["continue"], "#1065: a command killed for its memory does not end the conversation"
    assert 2 * rc.RECOVERY_TRIES < int(directive("StartLimitBurst")[0]), "a new conversation comes before systemd gives up"
    assert directive("OnFailure") == ["claude-rc-failed@%i.service"] and directive("KillMode") == ["control-group"]
    assert directive("TimeoutStopSec") == ["10min"], "#697 review MINOR 1: a command stopping on SIGTERM gets minutes"
    assert directive("Type") == ["exec"] and directive("StandardInput") == ["null"] and directive("WantedBy") == ["default.target"]
    assert not directive("After") and not directive("Requires") and directive("Wants") == ["claude-rc-check.timer"]
    assert directive("Slice") == ["claude-rc.slice"] and "MemoryMax=80%" in unit_text("claude-rc.slice")
    check, timer = unit_text("claude-rc-check.service"), unit_text("claude-rc-check.timer")
    assert "claude_rc.py check\n" in check and "SuccessExitStatus=1" in check and "[Install]" not in check
    assert "OnUnitActiveSec=1min" in timer and "WantedBy=timers.target" in timer
    assert set(directive("UnsetEnvironment")[0].split()) >= {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"}
    (start,) = directive("ExecStart")
    assert start == "/bin/bash -lc 'exec \"$$@\"' claude-rc @REPOSITORY@/.venv/bin/python @REPOSITORY@/scripts/claude_rc.py run %i", start
    assert "remote-control" not in body and "--continue" not in body, "the command lives in one place: the script"
    assert not directive("EnvironmentFile") and not directive("Environment"), "the project's file is read by the script only"
    failed = unit_text("claude-rc-failed@.service").split("[Unit]", 1)[1]
    assert re.findall(r"^ExecStart=(.*)$", failed, re.M) == ["@REPOSITORY@/.venv/bin/python @REPOSITORY@/scripts/claude_rc.py report %i failed"]
    assert "[Install]" not in failed and "Type=oneshot" in failed, "started by OnFailure= only"
    # review 2 N1: each attempt pushes only while the server is still failed: a late retry never follows its recovery
    assert re.findall(r"^ExecCondition=(.*)$", failed, re.M) == ["/usr/bin/systemctl --user is-failed --quiet claude-rc@%i.service"]
    # #697 review MINOR 4: a push that fails is retried every minute, without a start limit, until it lands
    assert re.findall(r"^Restart=(.*)$", failed, re.M) == ["on-failure"] and re.findall(r"^RestartSec=(.*)$", failed, re.M) == ["60"]
    assert re.findall(r"^StartLimitIntervalSec=(.*)$", failed, re.M) == ["0"]
    assert rc.main(["report", "homelab", "failed"], out=io.StringIO()) == 0
    saved = rc.job_metrics.push
    rc.job_metrics.push = lambda *a, **k: (_ for _ in ()).throw(OSError("unreachable"))
    try:
        assert rc.main(["report", "homelab", "failed"], out=io.StringIO()) == 1, "a failed push exits 1: retried"
    finally:
        rc.job_metrics.push = saved
    for path in SERVICE.iterdir():
        assert "trame" not in path.read_text().lower(), f"{path.name}: no other project's name in an installed file"
    assert "trame" not in (ROOT / "scripts/claude_rc.py").read_text().lower()
    verify = shutil.which("systemd-analyze")
    if not verify:
        print("claude-rc: systemd-analyze not found: verify SKIPPED")
        return
    with tempfile.TemporaryDirectory() as tmp:
        for name, instance in (("claude-rc@.service", "claude-rc@homelab.service"), ("claude-rc-failed@.service", "claude-rc-failed@homelab.service")):
            (Path(tmp) / instance).write_text(unit_text(name).replace("@REPOSITORY@", "/usr"))
        found = subprocess.run([verify, "--user", "verify", "claude-rc@homelab.service"], cwd=tmp, capture_output=True, text=True)
        mode = "--user"
        if found.returncode != 0 and "Failed to initialize manager" in found.stderr:  # no user manager here (CI, sudo -u)
            found = subprocess.run([verify, "verify", "./claude-rc@homelab.service"], cwd=tmp, capture_output=True, text=True)
            mode = "system"
        relevant = [l for l in (found.stdout + found.stderr).splitlines() if "claude-rc" in l and "not executable" not in l]
        assert not relevant, relevant
        print(f"claude-rc: systemd-analyze verify ({mode} mode) found nothing in the rendered units")


TREE = Path(tempfile.mkdtemp(prefix="tree.")) / "homelab-iac"


def private_tree():
    """What the install targets read, copied into a directory of this account at mode 0700: the checkout's own mode
    (a group-writable clone) must not decide the test (N3 refuses such a directory)."""
    shutil.rmtree(TREE, ignore_errors=True)
    for part in ("scripts", "services/claude-rc", "services/lead-session"):
        shutil.copytree(ROOT / part, TREE / part, ignore=shutil.ignore_patterns("__pycache__"))
    (TREE / "services/windmill").mkdir(parents=True)
    shutil.copy2(ROOT / "services/windmill/targets.mk", TREE / "services/windmill/targets.mk")
    shutil.copy2(ROOT / "Makefile", TREE / "Makefile")
    (TREE / ".venv").symlink_to(ROOT / ".venv")
    for directory in (TREE.parent, TREE):
        os.chmod(directory, 0o700)


def make(args, env):
    return subprocess.run(["make", "-s", "-C", str(TREE), *args], env=env, capture_output=True, text=True)


def test_make_install():
    make_text = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^claude-rc-install:.*?(?=^\S)", make_text, re.M | re.S).group(0)
    assert 'test "$(CLAUDE_RC_APPROVED)" = yes' in recipe.splitlines()[1], "the approval check comes first"
    assert "--now" not in recipe and "systemctl --user enable" not in recipe and "systemctl --user start" not in recipe
    assert "loginctl" not in recipe and "remote-control" not in recipe
    lead = re.search(r"^lead-session-install:.*?(?=^\S)", make_text, re.M | re.S).group(0)
    assert 'scripts/claude_rc.py lead-session-check "$(CURDIR)"' in lead and lead.index("lead-session-check") < lead.index("sed "), \
        "lead-session-install checks before it writes"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        home, stubs, log = tmp / "home", tmp / "stubs", tmp / "calls"
        stubs.mkdir()
        private_tree()
        # systemctl: records; is-enabled answers "enabled" for the units listed in STUB_ENABLED.
        (stubs / "systemctl").write_text(
            '#!/usr/bin/env bash\necho "systemctl $*" >> "$STUB_LOG"\n'
            'if [ "$2" = is-enabled ]; then case " $STUB_ENABLED " in *" $3 "*) echo enabled; exit 0;; esac; echo disabled; exit 1; fi\n'
            'if [ "$2" = is-active ]; then echo inactive; exit 3; fi\nexit 0\n')
        for name in ("claude", "tmux"):
            (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        # git rev-parse: the main checkout unless STUB_WORKTREE is set (a worktree's git dir differs from the common one);
        # STUB_NOGIT: not a git checkout (rev-parse fails and prints nothing)
        (stubs / "git").write_text(
            '#!/usr/bin/env bash\n[ -n "$STUB_NOGIT" ] && exit 128\ncase "$*" in\n'
            '*--git-common-dir*) echo /checkout/.git;;\n'
            '*--git-dir*) if [ -n "$STUB_WORKTREE" ]; then echo /checkout/.git/worktrees/x; else echo /checkout/.git; fi;;\n'
            '*) exit 1;;\nesac\n')
        for name in ("systemctl", "claude", "tmux", "git"):
            (stubs / name).chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MAKE", "GNUMAKE")) and not k.endswith("_APPROVED")}
        env.update(HOME=str(home), PATH=f"{stubs}:{os.environ['PATH']}", STUB_LOG=str(log), STUB_ENABLED="", STUB_WORKTREE="", STUB_NOGIT="")
        os.umask(0o002)
        refused = make(["claude-rc-install", "PROJECT=homelab"], env)
        assert refused.returncode != 0 and "CLAUDE_RC_APPROVED=yes" in refused.stderr and not home.exists(), refused
        for name in ("Homelab", "../x", ""):
            bad = make(["claude-rc-install", f"PROJECT={name}", "CLAUDE_RC_APPROVED=yes"], env)
            assert bad.returncode != 0 and "PROJECT=<project>" in bad.stderr and not home.exists(), (name, bad)
        # #697 review MINOR 2: from a worktree, refused before anything is written
        worktree = make(["claude-rc-install", "PROJECT=homelab", "CLAUDE_RC_APPROVED=yes"], {**env, "STUB_WORKTREE": "1"})
        assert worktree.returncode != 0 and "main checkout" in worktree.stderr and not home.exists(), worktree
        # review 2 N4: outside git (an exported copy), refused as well
        copy = make(["claude-rc-install", "PROJECT=homelab", "CLAUDE_RC_APPROVED=yes"], {**env, "STUB_NOGIT": "1"})
        assert copy.returncode != 0 and "outside git" in copy.stderr and not home.exists(), copy
        assert "--git-common-dir" in recipe and recipe.index("--git-common-dir") < recipe.index("install -d"), "checked first"
        ok = make(["claude-rc-install", "PROJECT=homelab", "CLAUDE_RC_APPROVED=yes"], env)
        assert ok.returncode == 0, ok.stderr
        config, units = home / ".config/claude-rc", home / ".config/systemd/user"
        env_file = config / "homelab.env"
        assert f"RC_DIRECTORY={TREE}\n" in env_file.read_text() and stat.S_IMODE(env_file.stat().st_mode) == 0o600
        assert config.stat().st_mode & 0o777 == 0o700, "access bits only: a setgid bit inherited from the temporary directory is not access"
        assert (units / "claude-rc@homelab.service.d/limits.conf").read_text().splitlines()[1] == "[Service]"
        for name in ("claude-rc@.service", "claude-rc-failed@.service", "claude-rc-check.service", "claude-rc-check.timer", "claude-rc.slice"):
            written = (units / name).read_text()
            assert written == unit_text(name).replace("@REPOSITORY@", str(TREE)) and "@" + "REPOSITORY@" not in written
            assert stat.S_IMODE((units / name).stat().st_mode) == 0o644, name
        assert not list(config.glob("*.new")) and not list(units.glob("*.new"))
        assert log.read_text().splitlines() == ["systemctl --user daemon-reload", "systemctl --user is-enabled claude-rc@homelab.service"]
        assert "trusted once" in ok.stdout
        # Another project: its file must be there first (from the example); then it is checked and kept.
        log.unlink()
        missing = make(["claude-rc-install", "PROJECT=example-project", "CLAUDE_RC_APPROVED=yes"], env)
        assert missing.returncode != 0 and "example.env.example" in missing.stderr and not (config / "example-project.env").exists()
        own = re.sub(r"^RC_DIRECTORY=.*$", f"RC_DIRECTORY={tmp}", (SERVICE / "example.env.example").read_text(), flags=re.M)
        (config / "example-project.env").write_text(own)
        assert make(["claude-rc-install", "PROJECT=example-project", "CLAUDE_RC_APPROVED=yes"], env).returncode == 0
        assert (config / "example-project.env").read_text() == own
        # the same directory as homelab: refused, the file left as it was
        same = re.sub(r"^RC_DIRECTORY=.*$", f"RC_DIRECTORY={TREE}", own, flags=re.M)
        (config / "example-project.env").write_text(same)
        twin = make(["claude-rc-install", "PROJECT=example-project", "CLAUDE_RC_APPROVED=yes"], env)
        assert twin.returncode != 0 and "homelab already names" in twin.stderr and not list(config.glob("*.new")), twin
        assert (config / "example-project.env").read_text() == same
        (config / "example-project.env").write_text(own.replace("RC_SPAWN=same-dir", "RC_SPAWN=fork"))
        broken = make(["claude-rc-install", "PROJECT=example-project", "CLAUDE_RC_APPROVED=yes"], env)
        assert broken.returncode != 0 and "RC_SPAWN" in broken.stderr and not list(config.glob("*.new")), broken
        (config / "example-project.env").unlink()
        # The tmux path enabled for the checkout: refused, nothing rewritten; and the other way round.
        (units / "lead-session.service").write_text(f"[Service]\nWorkingDirectory={TREE}\n")
        before = env_file.read_text()
        blocked = make(["claude-rc-install", "PROJECT=homelab", "CLAUDE_RC_APPROVED=yes"], {**env, "STUB_ENABLED": "lead-session.service"})
        assert blocked.returncode != 0 and "lead-session.service" in blocked.stderr and env_file.read_text() == before, blocked
        (units / "lead-session.service").unlink()
        lead_blocked = make(["lead-session-install", "LEAD_SESSION_APPROVED=yes"], {**env, "STUB_ENABLED": "claude-rc@homelab.service"})
        assert lead_blocked.returncode != 0 and "claude-rc@homelab.service" in lead_blocked.stderr, lead_blocked
        assert not (units / "lead-session.service").exists(), "nothing written"
        assert make(["lead-session-install", "LEAD_SESSION_APPROVED=yes"], env).returncode == 0, "disabled: allowed"


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    try:
        for _, fn in tests:
            fn()
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
        shutil.rmtree(TREE.parent, ignore_errors=True)
        shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    print(f"claude-rc: {len(tests)} tests passed")


if __name__ == "__main__":
    main()
