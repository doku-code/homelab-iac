#!/usr/bin/env python3
"""Offline: Remote Control servers under systemd (#697): scripts/claude_rc.py, services/claude-rc/ and
`make claude-rc-install`. No claude, no tmux and no systemd unit is started: the session list, tmux, systemctl and the
exec are stand-ins; HOME is a temporary directory throughout.

Checks:
- the project file: the repository's homelab.env and the example parse; every malformed key or value is refused
  (bypassPermissions included);
- the command: `claude remote-control` with the file's spawn mode, capacity (not in session mode), permission mode and
  name, and nothing that sends or replays a turn (no prompt, --continue, --session-id, -p); entered in the directory,
  without any ANTHROPIC_* variable or cloud-provider switch;
- one lead per directory: a running session of the account in the directory (any kind, a trailing slash or a link
  hides nothing) or the tmux session `lead` in it refuses (exit 3, no restart); a finished session, a dead server's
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
        self.calls, self.execs = [], []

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


def run_project(fake, project="homelab", gone=lambda pid: False):
    out = io.StringIO()
    here = os.getcwd()
    try:
        code = rc.cmd_run(project, fake, fake.run, out, fake.execvpe, gone)
    finally:
        os.chdir(here)
    return code, out.getvalue()


def test_project_file():
    homelab = (SERVICE / "homelab.env").read_text().replace("@REPOSITORY@", str(ROOT))
    settings = rc.parse(homelab)
    assert settings == {"directory": ROOT.resolve(), "spawn": "same-dir", "capacity": 1, "mode": "auto",
                        "name": "Homelab - Orchestrator"}, settings
    example = (SERVICE / "example.env.example").read_text()
    with tempfile.TemporaryDirectory() as tmp:
        assert rc.parse(re.sub(r"^RC_DIRECTORY=.*$", f"RC_DIRECTORY={tmp}", example, flags=re.M))["spawn"] == "worktree"
    bad = [({**GOOD, "RC_EXTRA": "x"}, "not one of"), ({k: v for k, v in GOOD.items() if k != "RC_NAME"}, "missing RC_NAME"),
           ({**GOOD, "RC_DIRECTORY": "relative/dir"}, "RC_DIRECTORY"), ({**GOOD, "RC_DIRECTORY": "/nonexistent/x"}, "RC_DIRECTORY"),
           ({**GOOD, "RC_SPAWN": "fork"}, "RC_SPAWN"), ({**GOOD, "RC_CAPACITY": "0"}, "RC_CAPACITY"),
           ({**GOOD, "RC_CAPACITY": "33"}, "RC_CAPACITY"), ({**GOOD, "RC_CAPACITY": "two"}, "RC_CAPACITY"),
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
    assert file == "claude" and argv == ["claude", "remote-control", "--spawn", "same-dir", "--capacity", "1",
                                         "--permission-mode", "auto", "--name", "Homelab - Orchestrator"], argv
    assert cwd == str(PROJECT_DIR.resolve()), cwd
    assert not any(k.startswith("ANTHROPIC_") for k in env) and "CLAUDE_CODE_USE_BEDROCK" not in env and env["PATH"] == os.environ["PATH"]
    assert not {"--continue", "-c", "--session-id", "-p", "--print", "--resume"} & set(argv), "nothing re-sends or replays a turn"
    assert PUSHED == [(f'homelab_remote_control_failed{{project="homelab",instance="{rc.instance()}"}} 0\n',
                       os.environ["JOB_METRICS_URL"])], PUSHED
    session = rc.argv({**rc.load("homelab"), "spawn": "session"})
    assert session == ["claude", "remote-control", "--spawn", "session", "--permission-mode", "auto", "--name",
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
    refusing = [{"kind": "interactive", "cwd": here, "pid": 41, "status": "idle"},
                {"kind": "background", "cwd": here + "/", "pid": 42, "state": "working"},
                {"kind": "something-new", "cwd": str(link), "pid": 43},
                {"kind": "interactive", "cwd": here, "state": "a-new-state"},
                {"kind": "interactive"}]
    for row in refusing:
        fake = Fake([row])
        code, out = run_project(fake)
        assert code == rc.REFUSED and "one lead per directory" in out and not fake.execs, (row, out)
    allowed = [{"kind": "background", "cwd": here, "state": "done"}, {"kind": "background", "cwd": here, "state": "stopped"},
               {"kind": "interactive", "cwd": here, "pid": 99},  # the server this unit ran before a crash: its process is gone
               {"kind": "interactive", "cwd": "/home/ubuntu/repos/another", "pid": 44},
               {"kind": "interactive", "cwd": here + "/.claude/worktrees/x", "pid": 45}]
    for row in allowed:
        fake = Fake([row])
        code, out = run_project(fake, gone=lambda pid: pid == 99)
        assert code != rc.REFUSED and len(fake.execs) == 1, (row, out)
    assert rc.process_gone(os.getpid()) is False and rc.running({"pid": os.getpid()}) is True
    # The tmux path in this directory, or a tmux session `lead` whose directory cannot be read: refused.
    for fake in (Fake(tmux=here), Fake(tmux=str(link)), Fake(tmux=here, tmux_display=1)):
        code, out = run_project(fake)
        assert code == rc.REFUSED and "tmux session lead" in out and not fake.execs, out
    fake = Fake(tmux=here)
    run_project(fake)
    assert fake.calls[0] == ["tmux", "has-session", "-t", "=lead"], "an exact name, never a prefix"
    for fake in (Fake(tmux="/home/ubuntu/repos/another"), Fake(no_tmux=True)):
        assert run_project(fake)[0] != rc.REFUSED and len(fake.execs) == 1
    fake = Fake(error="claude agents did not end within 120 s")
    code, out = run_project(fake)
    assert code == rc.UNREADABLE and "could not be read" in out and not fake.execs and not fake.calls, out
    write_project("broken", {**GOOD, "RC_SPAWN": "fork"})
    fake = Fake()
    code, out = run_project(fake, "broken")
    assert code == rc.CONFIG_ERROR and "RC_SPAWN" in out and not fake.execs and not fake.calls, out
    assert run_project(Fake(), "absent")[0] == rc.CONFIG_ERROR
    # The one reading of sessions and directories is the dispatcher's.
    source = (ROOT / "scripts/claude_rc.py").read_text()
    assert "dp.same_dir" in source and "sessions.lead()" in source and "def same_dir" not in source and '"agents"' not in source
    assert rc.dp.same_dir is dp.same_dir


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
    assert directive("Restart") == ["on-failure"] and directive("RestartSec") == ["10"]
    assert directive("RestartSteps") == ["4"] and directive("RestartMaxDelaySec") == ["160"], "stepped backoff"
    assert directive("RestartMode") == ["direct"], "OnFailure= once, when systemd gives up"
    assert directive("StartLimitIntervalSec") == ["600"] and directive("StartLimitBurst") == ["5"]
    assert directive("RestartPreventExitStatus") == [f"{rc.CONFIG_ERROR} {rc.REFUSED}"], "an invalid file or a refusal is not retried"
    assert directive("OnFailure") == ["claude-rc-failed@%i.service"] and directive("KillMode") == ["control-group"]
    assert directive("Type") == ["exec"] and directive("StandardInput") == ["null"] and directive("WantedBy") == ["default.target"]
    assert "lead-session.service" in directive("After")[0].split() and not directive("Requires") and "lead-session" not in " ".join(directive("Wants"))
    assert set(directive("UnsetEnvironment")[0].split()) >= {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"}
    (start,) = directive("ExecStart")
    assert start == "/bin/bash -lc 'exec \"$$@\"' claude-rc @REPOSITORY@/.venv/bin/python @REPOSITORY@/scripts/claude_rc.py run %i", start
    assert "remote-control" not in body and "--continue" not in body, "the command lives in one place: the script"
    assert not directive("EnvironmentFile") and not directive("Environment"), "the project's file is read by the script only"
    failed = unit_text("claude-rc-failed@.service").split("[Unit]", 1)[1]
    assert re.findall(r"^ExecStart=(.*)$", failed, re.M) == ["@REPOSITORY@/.venv/bin/python @REPOSITORY@/scripts/claude_rc.py report %i failed"]
    assert "[Install]" not in failed and "Type=oneshot" in failed, "started by OnFailure= only"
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


def make(args, env):
    return subprocess.run(["make", "-s", "-C", str(ROOT), *args], env=env, capture_output=True, text=True)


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
        # systemctl: records; is-enabled answers "enabled" for the units listed in STUB_ENABLED.
        (stubs / "systemctl").write_text(
            '#!/usr/bin/env bash\necho "systemctl $*" >> "$STUB_LOG"\n'
            'if [ "$2" = is-enabled ]; then case " $STUB_ENABLED " in *" $3 "*) echo enabled; exit 0;; esac; echo disabled; exit 1; fi\n'
            'if [ "$2" = is-active ]; then echo inactive; exit 3; fi\nexit 0\n')
        for name in ("claude", "tmux"):
            (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        for name in ("systemctl", "claude", "tmux"):
            (stubs / name).chmod(0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MAKE", "GNUMAKE")) and not k.endswith("_APPROVED")}
        env.update(HOME=str(home), PATH=f"{stubs}:{os.environ['PATH']}", STUB_LOG=str(log), STUB_ENABLED="")
        os.umask(0o002)
        refused = make(["claude-rc-install", "PROJECT=homelab"], env)
        assert refused.returncode != 0 and "CLAUDE_RC_APPROVED=yes" in refused.stderr and not home.exists(), refused
        for name in ("Homelab", "../x", ""):
            bad = make(["claude-rc-install", f"PROJECT={name}", "CLAUDE_RC_APPROVED=yes"], env)
            assert bad.returncode != 0 and "PROJECT=<project>" in bad.stderr and not home.exists(), (name, bad)
        ok = make(["claude-rc-install", "PROJECT=homelab", "CLAUDE_RC_APPROVED=yes"], env)
        assert ok.returncode == 0, ok.stderr
        config, units = home / ".config/claude-rc", home / ".config/systemd/user"
        env_file = config / "homelab.env"
        assert f"RC_DIRECTORY={ROOT}\n" in env_file.read_text() and stat.S_IMODE(env_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(config.stat().st_mode) == 0o700
        for name in ("claude-rc@.service", "claude-rc-failed@.service"):
            written = (units / name).read_text()
            assert written == unit_text(name).replace("@REPOSITORY@", str(ROOT)) and "@" + "REPOSITORY@" not in written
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
        (config / "example-project.env").write_text(own.replace("RC_SPAWN=worktree", "RC_SPAWN=fork"))
        broken = make(["claude-rc-install", "PROJECT=example-project", "CLAUDE_RC_APPROVED=yes"], env)
        assert broken.returncode != 0 and "RC_SPAWN" in broken.stderr and not list(config.glob("*.new")), broken
        (config / "example-project.env").unlink()
        # The tmux path enabled for the checkout: refused, nothing rewritten; and the other way round.
        (units / "lead-session.service").write_text(f"[Service]\nWorkingDirectory={ROOT}\n")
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
        shutil.rmtree(PROJECT_DIR, ignore_errors=True)
    print(f"claude-rc: {len(tests)} tests passed")


if __name__ == "__main__":
    main()
