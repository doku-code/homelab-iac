#!/usr/bin/env python3
"""Claude Code Remote Control servers under systemd, one per project (#697; docs/guides/claude-rc.md).

    claude_rc.py run <project>                    the unit's ExecStart: check, then exec `claude remote-control`
    claude_rc.py status [<project>]               read-only: each project's file, unit state, what a start would do
    claude_rc.py report <project> failed|cleared  the failure unit's push (homelab_remote_control_failed)
    claude_rc.py install-check <project> <file>   `make claude-rc-install`: the file is valid, the tmux path is not
                                                  enabled for its directory
    claude_rc.py lead-session-check <directory>   `make lead-session-install`: no enabled instance serves the directory

A project is a file `~/.config/claude-rc/<project>.env` (lines KEY=value, `#` comments, no quoting, no secret):
RC_DIRECTORY (absolute, an existing directory owned by the account and writable by no other account, neither
world-writable nor group-writable by a group with another member: a unit runs with every privilege of the account that
installs it, so it serves only that account's own directories), RC_SPAWN (same-dir, worktree, session),
RC_CAPACITY (1 to 4, the program's limit of executing agents; not passed in session mode), RC_PERMISSION_MODE
(acceptEdits, auto, default, dontAsk, plan: never bypassPermissions on a server nobody watches), RC_NAME (the
conversation's name in the app). Unknown or missing keys are refused.

`run` never starts a second lead in a directory:
- the tmux session `lead` exists in that directory (the tmux path, services/lead-session/), or its directory cannot be
  read: exit 3, not retried (the operator chose the tmux path; retrying changes nothing);
- a session of the account is running in the directory (a row of `claude agents --json --all`, read by
  openproject_dispatch.Sessions.lead() and compared by same_dir(), as scripts/lead-session.py does, whose process is
  alive; a row with a pid that cannot be read counts), or another instance's server holds the directory's lock: it
  waits, checking every WAIT_STEP seconds for up to WAIT_LIMIT, then exits 4, which systemd retries (#697 review: a
  background lead the dispatcher woke, or a conversation still ending, must not keep the lead down for good). A row
  without a pid has no process (REF-claude-code-2-1-335: only a session with a process carries one): the rows the
  previous server left after a crash or a reboot do not count.
Sessions that cannot be read: exit 1 (retried). An invalid file, or `claude` not on the login PATH: exit 2 (not
retried). Otherwise it takes the directory's lock (scripts/local_state.py, inherited across the exec, so the server holds it), removes
every ANTHROPIC_* variable and the cloud-provider switches (the account's claude.ai login only), enters the directory
and replaces itself with `claude remote-control --spawn S [--capacity N] --permission-mode M --name NAME`: no prompt,
no --continue, no --session-id. A conversation reconnects by Claude Code's own doing; this script never re-sends or
replays a turn.

Failure report: the unit's OnFailure= (claude-rc-failed@.service) runs `report <project> failed`, which pushes
homelab_remote_control_failed{project, instance}=1 through scripts/job_metrics.py; `run` pushes 0 before each exec
(best effort, JOB_METRICS_URL=off disables both). vmalert's RemoteControlServerFailed (services/observability/alerts.yml,
group automation) fires on 1.
"""
from __future__ import annotations

import argparse
import grp
import hashlib
import os
import pwd
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job_metrics  # noqa: E402 - VictoriaMetrics' address and the push
import local_state  # noqa: E402 - the directory's lock (one state module, #362)
import openproject_dispatch as dp  # noqa: E402 - the one reading of the account's sessions and of "same directory"

PROJECT = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._()-]{0,63}")
SPAWN = ("same-dir", "worktree", "session")
MODES = ("acceptEdits", "auto", "default", "dontAsk", "plan")
KEYS = ("RC_DIRECTORY", "RC_SPAWN", "RC_CAPACITY", "RC_PERMISSION_MODE", "RC_NAME")
TMUX_SESSION = "lead"
TIMEOUT = 30
CAPACITY_MAX = 4      # the program's limit of executing agents (CLAUDE.md, engineering orchestration)
WAIT_STEP = 30        # seconds between two checks while the directory is busy
WAIT_LIMIT = 1800     # then exit BUSY: systemd restarts with its backoff
# Removed from the server's environment besides ANTHROPIC_*: they would route the sessions past the account's login.
PROVIDER_SWITCHES = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
# systemctl's answers that mean "not running" / "not enabled"; anything else counts as running / enabled (fails closed).
NOT_ACTIVE = {"inactive", "failed"}
NOT_ENABLED = {"disabled", "not-found", "masked", "masked-runtime"}
CONFIG_ERROR, REFUSED, UNREADABLE, BUSY = 2, 3, 1, 4


class ProjectFileError(Exception):
    pass


def config_dir() -> Path:
    return Path.home() / ".config/claude-rc"


def unit(project: str) -> str:
    return f"claude-rc@{project}.service"


def shared_group(gid: int, uid: int) -> bool:
    """Whether group `gid` has a member other than the account `uid`: listed in it, or with it as primary group. An
    unknown group counts as shared (fails closed). The owner's private group (Ubuntu's umask 002 makes a checkout
    group-writable by it) is not shared."""
    try:
        members = set(grp.getgrgid(gid).gr_mem) | {p.pw_name for p in pwd.getpwall() if p.pw_gid == gid}
        owner = pwd.getpwuid(uid).pw_name
    except KeyError:
        return True
    return bool(members - {owner})


def parse(text: str) -> dict:
    """The project's settings from the file's text; ProjectFileError says what is wrong."""
    found = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in KEYS:
            raise ProjectFileError(f"line {number}: not one of {', '.join(KEYS)}")
        if key in found:
            raise ProjectFileError(f"line {number}: {key} given twice")
        found[key] = value
    missing = [k for k in KEYS if k not in found]
    if missing:
        raise ProjectFileError(f"missing {', '.join(missing)}")
    directory = Path(found["RC_DIRECTORY"])
    if not directory.is_absolute() or not directory.is_dir():
        raise ProjectFileError(f"RC_DIRECTORY {found['RC_DIRECTORY']!r} is not an absolute path of a directory")
    info = Path(os.path.realpath(directory)).stat()
    if info.st_uid != os.getuid():
        raise ProjectFileError(f"RC_DIRECTORY {found['RC_DIRECTORY']!r} belongs to uid {info.st_uid}, not to this account "
                               f"(uid {os.getuid()}): a unit runs with this account's privileges, for its own directories only")
    if info.st_mode & 0o002 or (info.st_mode & 0o020 and shared_group(info.st_gid, info.st_uid)):
        raise ProjectFileError(f"RC_DIRECTORY {found['RC_DIRECTORY']!r} is writable by other accounts (mode "
                               f"{info.st_mode & 0o7777:o}): what they put there (hooks, CLAUDE.md) would run with this "
                               "account's privileges")
    if found["RC_SPAWN"] not in SPAWN:
        raise ProjectFileError(f"RC_SPAWN is one of {', '.join(SPAWN)}")
    if not re.fullmatch(r"[1-9]", found["RC_CAPACITY"]) or int(found["RC_CAPACITY"]) > CAPACITY_MAX:
        raise ProjectFileError(f"RC_CAPACITY is a number from 1 to {CAPACITY_MAX}")
    if found["RC_PERMISSION_MODE"] not in MODES:
        raise ProjectFileError(f"RC_PERMISSION_MODE is one of {', '.join(MODES)}")
    if not NAME.fullmatch(found["RC_NAME"]):
        raise ProjectFileError("RC_NAME: letters, digits, spaces and ._()- , at most 64")
    return {"directory": Path(os.path.realpath(directory)), "spawn": found["RC_SPAWN"],
            "capacity": int(found["RC_CAPACITY"]), "mode": found["RC_PERMISSION_MODE"], "name": found["RC_NAME"]}


def load(project: str, path: Path | None = None) -> dict:
    if not PROJECT.fullmatch(project):
        raise ProjectFileError(f"project {project!r}: lowercase letters, digits and -, at most 32")
    path = path or config_dir() / f"{project}.env"
    try:
        return parse(path.read_text())
    except OSError as error:
        raise ProjectFileError(f"{path}: {error.strerror or error}") from None
    except ProjectFileError as error:
        raise ProjectFileError(f"{path}: {error}") from None


def argv(settings: dict) -> list[str]:
    command = ["claude", "remote-control", "--spawn", settings["spawn"]]
    if settings["spawn"] != "session":
        command += ["--capacity", str(settings["capacity"])]
    return command + ["--permission-mode", settings["mode"], "--name", settings["name"]]


def server_env(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not k.startswith("ANTHROPIC_") and k not in PROVIDER_SWITCHES}


def process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def running(row: dict, gone=process_gone) -> bool:
    """A row that counts as a session in the directory: its process is alive. No pid: no process (a session left by a
    crash or a reboot, whatever its state). A pid that cannot be read counts (fails closed)."""
    if row.get("pid") is None:
        return False
    if not dp.live(row):
        return True
    return not gone(row["pid"])


def tmux_in(directory: Path, run=subprocess.run) -> str | None:
    """Why the tmux path holds the directory, or None. tmux missing or no session `lead`: None."""
    try:
        has = run(["tmux", "has-session", "-t", f"={TMUX_SESSION}"], capture_output=True, timeout=TIMEOUT)
    except FileNotFoundError:
        return None
    if has.returncode != 0:
        return None
    shown = run(["tmux", "display-message", "-p", "-t", f"={TMUX_SESSION}", "#{session_path}"], capture_output=True,
                text=True, timeout=TIMEOUT)
    path = (shown.stdout or "").strip()
    if shown.returncode != 0 or not path:
        return f"the tmux session {TMUX_SESSION} exists and its directory cannot be read"
    if os.path.realpath(path) == str(directory):
        return f"the tmux session {TMUX_SESSION} runs in {directory} (the tmux path)"
    return None


def decide(settings: dict, sessions, run=subprocess.run, gone=process_gone) -> tuple[int, str] | None:
    """(exit code, why) when a start must not run now, or None: REFUSED for the tmux path, BUSY for a running session.
    RuntimeError when the sessions cannot be read."""
    directory = settings["directory"]
    held = tmux_in(directory, run)
    if held:
        return REFUSED, held
    mine = [r for r in sessions.lead() if dp.same_dir(r, directory) and running(r, gone)]
    if mine:
        kinds = ", ".join(sorted({f"{r.get('kind', 'unknown')} {dp.session_state(r)}" for r in mine}))
        return BUSY, f"a session of this account is running in {directory} ({kinds})"
    return None


def lock_path(directory: Path) -> Path:
    return config_dir() / "locks" / (hashlib.sha256(str(directory).encode()).hexdigest()[:16] + ".lock")


def take_lock(directory: Path) -> "local_state.Lock | None":
    """The directory's lock (scripts/local_state.py, not waiting), inheritable so that the server keeps it across the
    exec, or None when another instance's server holds it."""
    lock = local_state.Lock(lock_path(directory), dir_mode=0o700)
    if not lock.acquire():
        return None
    lock.inherit()
    return lock


def instance() -> str:
    return socket.gethostname().split(".")[0]


def push_state(project: str, failed: int, out=sys.stderr) -> bool:
    url = job_metrics.url_from("JOB_METRICS_URL")
    if url is None:
        return True
    text = f'homelab_remote_control_failed{{project="{project}",instance="{instance()}"}} {failed}\n'
    try:
        job_metrics.push(text, url, timeout=5.0)
        return True
    except OSError as error:
        print(f"claude-rc: push to {url} failed ({error})", file=out)
        return False


def systemctl(args: list[str], run=subprocess.run) -> str:
    """systemctl --user's one-word answer (is-active, is-enabled); RuntimeError when it cannot be asked."""
    try:
        result = run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"systemctl --user {args[0]}: {type(error).__name__}") from None
    answer = (result.stdout or "").strip().splitlines()
    if not answer:
        raise RuntimeError(f"systemctl --user {args[0]} {args[-1]}: no answer (exit {result.returncode})")
    return answer[0].strip()


def instances_for(directory: Path) -> list[str]:
    """The projects whose file names the directory (resolved); a file that cannot be read counts (fails closed)."""
    found = []
    for path in sorted(config_dir().glob("*.env")):
        project = path.name[:-4]
        try:
            settings = load(project, path)
        except ProjectFileError:
            found.append(project)
            continue
        if settings["directory"] == Path(os.path.realpath(directory)):
            found.append(project)
    return found


def active_for(directory: Path, run=subprocess.run) -> str | None:
    """Used by scripts/lead-session.py: why the tmux path must not start, or None. RuntimeError when systemctl cannot
    be asked."""
    for project in instances_for(directory):
        state = systemctl(["is-active", unit(project)], run)
        if state not in NOT_ACTIVE:
            return f"the Remote Control unit {unit(project)} serves {directory} ({state})"
    return None


def lead_session_dir() -> tuple[bool, Path | None]:
    """(the tmux path's unit is installed, its checkout or None when the unit does not say)."""
    path = Path.home() / ".config/systemd/user/lead-session.service"
    try:
        text = path.read_text()
    except FileNotFoundError:
        return False, None
    found = re.search(r"^WorkingDirectory=(.+)$", text, re.M)
    return True, Path(os.path.realpath(found.group(1).strip())) if found else None


def install_check(project: str, path: Path, run=subprocess.run) -> str | None:
    """Why the instance must not be installed, or None: another project's file names the same directory, or the tmux
    path is enabled for it (or for a directory its unit does not name: fails closed)."""
    settings = load(project, path)
    others = [p for p in instances_for(settings["directory"]) if p != project]
    if others:
        return (f"{', '.join(others)} already names {settings['directory']} (or cannot be read): one project per "
                "directory")
    installed, tmux_dir = lead_session_dir()
    if not installed or (tmux_dir is not None and tmux_dir != settings["directory"]):
        return None
    state = systemctl(["is-enabled", "lead-session.service"], run)
    if state not in NOT_ENABLED:
        return (f"lead-session.service (the tmux path) is {state} for {settings['directory']}: "
                "`systemctl --user disable lead-session.service` first")
    return None


def lead_session_check(directory: Path, run=subprocess.run) -> str | None:
    for project in instances_for(directory):
        state = systemctl(["is-enabled", unit(project)], run)
        if state not in NOT_ENABLED:
            return f"{unit(project)} is {state} for {directory}: `systemctl --user disable {unit(project)}` first"
    return None


def cmd_run(project, sessions, run, out, execvpe, gone=process_gone, sleep=time.sleep, clock=time.monotonic) -> int:
    try:
        settings = load(project)
    except ProjectFileError as error:
        print(f"claude-rc: {error}: not started", file=out)
        return CONFIG_ERROR
    deadline, said = clock() + WAIT_LIMIT, None
    while True:
        try:
            verdict = decide(settings, sessions, run, gone)
            lock = take_lock(settings["directory"]) if verdict is None else None
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            print(f"claude-rc: the sessions or the directory's lock could not be read ({error}): not started", file=out)
            return UNREADABLE
        if verdict is None:
            if lock is not None:
                break
            verdict = BUSY, f"another Remote Control server holds {settings['directory']} (its lock)"
        code, why = verdict
        if code == REFUSED:
            print(f"claude-rc: {why}: not started (one lead per directory; not retried)", file=out)
            return REFUSED
        if clock() >= deadline:
            # retried every WAIT_LIMIT or so, never reaching the start limit: reported here, so a lead kept out for
            # good raises RemoteControlServerFailed; the next start that runs pushes 0
            print(f"claude-rc: {why}: not started after {WAIT_LIMIT} s (systemd retries)", file=out)
            push_state(project, 1, out)
            return BUSY
        if why != said:
            print(f"claude-rc: {why}: waiting (checked every {WAIT_STEP} s, up to {WAIT_LIMIT} s)", file=out)
            out.flush()
            said = why
        sleep(WAIT_STEP)
    command = argv(settings)
    print(f"claude-rc: {project}: starting in {settings['directory']}: {' '.join(command[1:-1])} {settings['name']!r}",
          file=out)
    push_state(project, 0, out)
    out.flush()
    try:  # the lock passes to the server through the exec; released here only when there is no exec
        try:
            os.chdir(settings["directory"])
        except OSError as error:
            print(f"claude-rc: {settings['directory']}: {error.strerror}: not started", file=out)
            return CONFIG_ERROR
        try:
            execvpe(command[0], command, server_env())
        except FileNotFoundError:
            print("claude-rc: claude is not on the login shell's PATH: not started", file=out)
            return CONFIG_ERROR
        return UNREADABLE  # only reached with a stand-in execvpe
    finally:
        lock.release()


def cmd_status(projects, sessions, run, out) -> int:
    worst = 0
    for project in projects:
        try:
            settings = load(project)
        except ProjectFileError as error:
            print(f"{project}: invalid ({error})", file=out)
            worst = 1
            continue
        try:
            shown = run(["systemctl", "--user", "show", unit(project), "--property",
                         "ActiveState,SubState,UnitFileState,NRestarts,Result"], capture_output=True, text=True,
                        timeout=TIMEOUT)
            state = " ".join(shown.stdout.split()) if shown.returncode == 0 else f"systemctl exited {shown.returncode}"
        except (OSError, subprocess.SubprocessError) as error:
            state = f"systemctl not asked ({type(error).__name__})"
        try:
            found = decide(settings, sessions, run)
            verdict = ("a start would run" if not found else f"a start would be refused: {found[1]}" if found[0] == REFUSED
                       else f"a start would wait: {found[1]}")
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            verdict, worst = f"sessions not read ({error})", 1
        print(f"{project}: {settings['directory']} {' '.join(argv(settings)[2:-1])} {settings['name']!r}; {state}; "
              f"{verdict}", file=out)
    if not projects:
        print(f"claude-rc: no project in {config_dir()}", file=out)
    return worst


def main(argv_=None, sessions=None, run=subprocess.run, out=sys.stderr, execvpe=os.execvpe) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("run").add_argument("project")
    sub.add_parser("status").add_argument("project", nargs="?")
    report = sub.add_parser("report")
    report.add_argument("project")
    report.add_argument("state", choices=("failed", "cleared"))
    check = sub.add_parser("install-check")
    check.add_argument("project")
    check.add_argument("file", type=Path)
    sub.add_parser("lead-session-check").add_argument("directory", type=Path)
    args = ap.parse_args(argv_)
    if args.command == "run":
        return cmd_run(args.project, sessions or dp.Sessions(), run, out, execvpe)
    if args.command == "status":
        projects = [args.project] if args.project else sorted(p.name[:-4] for p in config_dir().glob("*.env"))
        return cmd_status(projects, sessions or dp.Sessions(), run, sys.stdout if out is sys.stderr else out)
    if args.command == "report":
        if not PROJECT.fullmatch(args.project):
            print(f"claude-rc: project {args.project!r} refused", file=out)
            return CONFIG_ERROR
        return 0 if push_state(args.project, 1 if args.state == "failed" else 0, out) else 1
    try:
        why = (install_check(args.project, args.file, run) if args.command == "install-check"
               else lead_session_check(args.directory, run))
    except ProjectFileError as error:
        print(f"claude-rc: {error}", file=out)
        return CONFIG_ERROR
    except RuntimeError as error:
        print(f"claude-rc: {error}: refused", file=out)
        return UNREADABLE
    if why:
        print(f"claude-rc: {why}", file=out)
        return REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main())
