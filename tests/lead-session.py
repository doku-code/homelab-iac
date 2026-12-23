#!/usr/bin/env python3
"""Offline: scripts/lead-session.py and services/lead-session/ (#642), the orchestrator's Remote Control session after a
reboot. No tmux, no claude, no systemd is started: the session list and the commands are stand-ins.

Checks: the unit text (a oneshot that runs the venv's script with the checkout, a login-shell-free ExecStart because the
script starts the login shell itself, KillMode=process so the tmux server outlives the starter, installed but not
enabled by the role), the substitutions of `make lead-session-install` (rendered into a temporary HOME with stand-in
`claude`, `tmux`, `systemctl` and `sudo`-free), its approval variable, the decision (a lead session of any kind in the
checkout, or the tmux session, starts nothing and says why; sessions that cannot be read start nothing and exit 1;
another directory's session is not a lead here), the tmux command (detached, session `lead`, in the checkout, a login
shell, `--continue` first, then a new session with same-dir, capacity 1 and the fixed name; never `--continue` with
`--spawn`), that "a lead exists" is the dispatcher's own definition (scripts/openproject_dispatch.py), not a copy,
and that an active Remote Control unit claude-rc@ for the checkout starts nothing (#697; tests/claude-rc.py has the rest).
Not covered: tmux and Remote Control themselves, systemd's handling of KillMode=process for a oneshot, `bash -lc` finding
the shared tools on the VM; the orchestrator checks those after the merge.
"""
from __future__ import annotations

import importlib.util
import io
import os
import re
import shlex
import shutil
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
os.environ["HOME"] = str(HOME)  # the Remote Control check reads ~/.config/claude-rc: never the account's own

spec = importlib.util.spec_from_file_location("lead_session", ROOT / "scripts/lead-session.py")
ls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ls)
import openproject_dispatch as dp  # noqa: E402

UNIT = ROOT / "services/lead-session/lead-session.service"
CHECKOUT = Path("/home/ubuntu/repos/homelab-iac")


class Fake:
    """Sessions.lead() rows, and a `run` that answers tmux has-session and records every command."""

    def __init__(self, rows, tmux_exists=False, tmux_new=0, error=None, rc_state="inactive"):
        self.rows, self.tmux_exists, self.tmux_new, self.error, self.calls = rows, tmux_exists, tmux_new, error, []
        self.rc_state = rc_state

    def lead(self):
        if self.error:
            raise RuntimeError(self.error)
        return self.rows

    def run(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        if argv[0] == "systemctl":
            if self.rc_state is None:
                return subprocess.CompletedProcess(argv, 1, "", "")
            return subprocess.CompletedProcess(argv, 0 if self.rc_state == "active" else 3, self.rc_state + "\n", "")
        code = (0 if self.tmux_exists else 1) if argv[1] == "has-session" else self.tmux_new
        return subprocess.CompletedProcess(argv, code, "", "")


def start(fake, command="start"):
    out = io.StringIO()
    code = ls.main([command, "--checkout", str(CHECKOUT)], sessions=fake, run=fake.run, out=out)
    return code, out.getvalue()


def new_sessions(fake):
    return [a for a, _ in fake.calls if a[1] == "new-session"]


def test_unit():
    text = UNIT.read_text()
    assert re.search(r"^Type=oneshot$", text, re.M) and re.search(r"^KillMode=process$", text, re.M), "the tmux server outlives the starter"
    assert "ExecStart=@REPOSITORY@/.venv/bin/python @REPOSITORY@/scripts/lead-session.py start --checkout @REPOSITORY@\n" in text
    assert "WorkingDirectory=@REPOSITORY@\n" in text and "Environment=PATH=@PATH@\n" in text
    assert "ExecStart=" in text and text.count("ExecStart=") == 1 and "ExecStop" not in text, "a stop never ends the lead"
    assert re.search(r"^WantedBy=default.target$", text, re.M), "enabling it is the operator's: `systemctl --user enable`"
    assert "Restart=" not in text, "a unit that restarts could start a second lead"
    assert not re.search(r"remote-control|--spawn", text.split("[Unit]")[1]), "the command lives in one place: the script"


def test_make_install():
    make = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^lead-session-install:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert 'test "$(LEAD_SESSION_APPROVED)" = yes' in recipe.splitlines()[1], "the approval check comes first"
    systemctl = [l for l in recipe.splitlines() if "systemctl" in l]
    assert systemctl == ["\t@systemctl --user daemon-reload", "\t@systemctl --user is-enabled lead-session.service || true"], "installed, not enabled or started"
    assert "systemctl --user start" not in recipe and "--now" not in recipe and "loginctl" not in recipe
    assert "claude remote-control" not in recipe, "make never starts a lead"
    # Run the recipe's own lines against stand-ins in a temporary HOME.
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
        home, bin_ = Path(tmp) / "home", Path(tmp) / "bin"
        bin_.mkdir(parents=True)
        log = Path(tmp) / "calls"
        for name in ("claude", "tmux"):
            (bin_ / name).write_text("#!/bin/sh\nexit 0\n")
        (bin_ / "systemctl").write_text(f'#!/bin/sh\necho "systemctl $*" >> {shlex.quote(str(log))}\nexit 0\n')
        for name in ("claude", "tmux", "systemctl"):
            (bin_ / name).chmod(0o755)
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(home)}
        refused = subprocess.run(["make", "-s", "lead-session-install"], cwd=ROOT, env=env, capture_output=True, text=True)
        assert refused.returncode != 0 and "LEAD_SESSION_APPROVED=yes" in refused.stderr and not home.exists(), refused
        ok = subprocess.run(["make", "-s", "lead-session-install", "LEAD_SESSION_APPROVED=yes"], cwd=ROOT, env=env,
                            capture_output=True, text=True)
        assert ok.returncode == 0, ok.stderr
        unit = (home / ".config/systemd/user/lead-session.service").read_text()
        assert "@" not in re.sub(r"^#.*$", "", unit, flags=re.M), "every placeholder is filled"
        assert f"WorkingDirectory={ROOT}\n" in unit and f"ExecStart={ROOT}/.venv/bin/python {ROOT}/scripts/lead-session.py start --checkout {ROOT}\n" in unit
        assert f"Environment=PATH={bin_}:/usr/local/bin:/usr/bin:/bin\n" in unit, "the directory of claude is on the unit's PATH"
        calls = log.read_text().splitlines()
        assert calls == ["systemctl --user daemon-reload", "systemctl --user is-enabled lead-session.service"], calls
    verify = shutil.which("systemd-analyze")
    if verify:
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            path = Path(tmp) / "lead-session.service"
            path.write_text(UNIT.read_text().replace("@REPOSITORY@", "/usr").replace("@PATH@", "/usr/bin"))
            found = subprocess.run([verify, "verify", str(path)], capture_output=True, text=True)
            relevant = [l for l in found.stderr.splitlines() if "lead-session" in l and "not executable" not in l and "Executable" not in l]
            assert not relevant, relevant


def test_nothing_started_when_a_lead_exists():
    for kind in ("interactive", "background", "something-new"):
        fake = Fake([{"kind": kind, "cwd": str(CHECKOUT), "status": "idle"}])
        code, out = start(fake)
        assert code == 0 and "nothing started" in out and kind in out and not new_sessions(fake), (kind, out)
    # A row without a directory counts as in the checkout (the dispatcher's fail-closed rule), a trailing slash hides nothing.
    for row in ({"kind": "interactive"}, {"kind": "interactive", "cwd": f"{CHECKOUT}/"}):
        fake = Fake([row])
        assert start(fake)[0] == 0 and not new_sessions(fake), row
    # status never starts anything, even with no lead.
    fake = Fake([])
    code, out = start(fake, "status")
    assert code == 0 and "starting tmux session lead" in out and not new_sessions(fake)


def test_tmux_session_blocks():
    fake = Fake([], tmux_exists=True)
    code, out = start(fake)
    assert code == 0 and "tmux session lead exists" in out and "nothing started" in out and not new_sessions(fake), out
    assert fake.calls[0][0] == ["tmux", "has-session", "-t", "=lead"], "an exact name, never a prefix match"


def test_unreadable_sessions_start_nothing():
    fake = Fake([], error="claude agents did not end within 120 s")
    code, out = start(fake)
    assert code == 1 and "could not be read" in out and not new_sessions(fake) and not fake.calls, out


def test_other_directory_is_not_a_lead_here():
    fake = Fake([{"kind": "interactive", "cwd": "/home/ubuntu/repos/another", "status": "busy"}])
    code, out = start(fake)
    assert code == 0 and len(new_sessions(fake)) == 1, out


def test_tmux_command():
    fake = Fake([])
    code, out = start(fake)
    assert code == 0 and "starting tmux session lead" in out, out
    (argv,) = new_sessions(fake)
    assert argv[:8] == ["tmux", "new-session", "-d", "-s", "lead", "-c", str(CHECKOUT), "bash"] and argv[8] == "-lc", argv
    command = argv[9]
    first, fresh = command.split(" || ")
    assert first == "claude remote-control --continue", "reattach first"
    assert shlex.split(fresh) == ["claude", "remote-control", "--spawn", "same-dir", "--capacity", "1", "--name", "Homelab - Orchestrator"]
    assert "--spawn" not in first and "--capacity" not in first, "--continue cannot be combined with them"
    failing = Fake([], tmux_new=1)
    code, out = start(failing)
    assert code == 1 and "tmux exited 1" in out, out


def test_remote_control_unit_blocks():
    """#697: an instance of claude-rc@ whose file names the checkout and is not inactive or failed starts nothing; its
    state cannot be read: nothing started, exit 1; an instance for another directory is not asked."""
    config = HOME / ".config/claude-rc"
    config.mkdir(parents=True, exist_ok=True)
    checkout = Path(tempfile.mkdtemp())
    other = Path(tempfile.mkdtemp())
    settings = "RC_SPAWN=same-dir\nRC_CAPACITY=1\nRC_PERMISSION_MODE=auto\nRC_NAME=Homelab - Orchestrator\n"
    (config / "homelab.env").write_text(f"RC_DIRECTORY={checkout}\n" + settings)
    (config / "elsewhere.env").write_text(f"RC_DIRECTORY={other}\n" + settings)
    try:
        for state, blocked in (("active", True), ("activating", True), ("deactivating", True), ("inactive", False), ("failed", False)):
            fake = Fake([], rc_state=state)
            out = io.StringIO()
            code = ls.main(["start", "--checkout", str(checkout)], sessions=fake, run=fake.run, out=out)
            assert code == 0 and bool(not new_sessions(fake)) is blocked, (state, out.getvalue())
            if blocked:
                assert "claude-rc@homelab.service serves" in out.getvalue() and "nothing started" in out.getvalue()
            asked = [a for a, _ in fake.calls if a[0] == "systemctl"]
            assert asked == [["systemctl", "--user", "is-active", "claude-rc@homelab.service"]], asked
        fake = Fake([], rc_state=None)
        out = io.StringIO()
        code = ls.main(["start", "--checkout", str(checkout)], sessions=fake, run=fake.run, out=out)
        assert code == 1 and not new_sessions(fake) and "could not be read" in out.getvalue(), out.getvalue()
    finally:
        shutil.rmtree(config)


def test_no_project_file():
    """#697 review: the boot path without any Remote Control project file (today's state on the host): active_for()
    finds no file, asks systemctl nothing, and the lead is started exactly as before #697."""
    config = HOME / ".config/claude-rc"
    checkout = Path(tempfile.mkdtemp())
    for present in (False, True):  # no directory at all, then an empty one
        shutil.rmtree(config, ignore_errors=True)
        if present:
            config.mkdir(parents=True)
        fake = Fake([], rc_state=None)  # systemctl would fail if it were asked
        out = io.StringIO()
        code = ls.main(["start", "--checkout", str(checkout)], sessions=fake, run=fake.run, out=out)
        assert code == 0 and new_sessions(fake), (present, out.getvalue())
        assert not [a for a, _ in fake.calls if a[0] == "systemctl"], fake.calls
    shutil.rmtree(config, ignore_errors=True)


def test_one_definition_of_a_lead():
    source = (ROOT / "scripts/lead-session.py").read_text()
    assert "dp.same_dir" in source and "sessions.lead()" in source and "def same_dir" not in source
    assert ls.dp.same_dir is dp.same_dir and ls.dp.Sessions is dp.Sessions
    assert 'cmd == "claude"' not in source and '"agents"' not in source, "the session list is read by openproject_dispatch"


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, fn in tests:
        fn()
    print(f"lead-session: {len(tests)} tests passed")


if __name__ == "__main__":
    main()
