#!/usr/bin/env python3
"""Claude Code Remote Control servers under systemd, one per project (#697; docs/guides/claude-rc.md).

    claude_rc.py run <project>                    the unit's ExecStart: check, then exec `claude remote-control`
    claude_rc.py status [<project>]               read-only: each project's file, unit state, what a start would do
    claude_rc.py check [<project>]                record each project's conversation, push its readiness (the timer)
    claude_rc.py adopt <project>                  the conversation running in the checkout is the one to bring back
    claude_rc.py limits <project>                 the unit's resource limits as a drop-in (`make claude-rc-install`)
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
conversation's name in the app). Optional: RC_MEMORY_MAX (such as 5200M) and RC_CPUS (such as 0-4: test runners start
one worker per CPU they see). Unknown or missing keys are refused.

`run` never starts a second lead in a directory:
- the tmux session `lead` exists in that directory (started by hand), or its directory cannot be read: waited for, like
  a running session;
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
and brings back the directory's conversation (#1065), once the account is signed in and Claude's service answers (until
then it waits: an outage is not a conversation that failed to come back):
1. `server`: a conversation that a Remote Control server held: `claude remote-control --session-id <its session>`;
2. `terminal`: a conversation started by hand (`claude`, then /remote-control), which a server cannot take ("has no
   environment"), or a server's that did not come back: `claude --resume <conversation> --remote-control NAME` in a
   terminal of its own (`script`), in this unit. The link stays the same. Not `claude --bg`: its helper process revives
   sessions by itself, outside the unit's limits, and a second resume makes a copy;
3. no record, or RECOVERY_TRIES starts of the same one within RECOVERY_WINDOW seconds that never got connected: a new
   conversation (`--spawn S [--capacity N]`). The old record is kept in the state file and
   homelab_remote_control_conversation_lost is 1.
This script becomes that command (exec). No prompt is ever sent, no turn replayed. What to bring back is recorded by
`check`, every minute, from Claude Code's own files (~/.claude/sessions/<pid>.json); before the first check, from the
server's pointer (bridge-pointer.json). A record is replaced only by the same conversation (its way back may change) or
by `adopt`, never by another session that happens to run in the checkout.

`check` (claude-rc-check.timer) also answers "is it usable?", which a running process does not: for each project
homelab_remote_control_ready{check="process"|"signed_in"|"connected"} (a live conversation in the directory, however it
was started; the account signed in with claude.ai; an open TLS connection of that process), for the projects whose unit
is enabled. It starts, stops and restarts nothing.

Failure report: the unit's OnFailure= (claude-rc-failed@.service) runs `report <project> failed`, which pushes
homelab_remote_control_failed{project, instance}=1 through scripts/job_metrics.py; `run` pushes 0 before each exec
(best effort, JOB_METRICS_URL=off disables both). vmalert's RemoteControlServerFailed (services/observability/alerts.yml,
group automation) fires on 1.
"""
from __future__ import annotations

import argparse
import grp
import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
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
OPTIONAL = {"RC_MEMORY_MAX": re.compile(r"[1-9][0-9]{0,5}[MG]"), "RC_CPUS": re.compile(r"[0-9]{1,3}(-[0-9]{1,3})?")}
SWAP_MAX = "2G"       # beside RC_MEMORY_MAX
SESSION = re.compile(r"session_[A-Za-z0-9]{10,64}")
CONVERSATION = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
RECOVERY_TRIES, RECOVERY_WINDOW = 2, 600   # per way: two by server, two in a terminal, and the new one is the unit's fifth start
SERVICE = ("api.anthropic.com", 443)
# Claude Code asks "resume from a summary or in full?" for an old, large conversation (2.1.358: older and larger than
# these); nobody is at this terminal to answer. Out of reach: always in full.
NO_QUESTION = {"CLAUDE_CODE_RESUME_THRESHOLD_MINUTES": "5256000", "CLAUDE_CODE_RESUME_TOKEN_THRESHOLD": "2000000000"}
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
        if not sep or key not in KEYS and key not in OPTIONAL:
            raise ProjectFileError(f"line {number}: not one of {', '.join((*KEYS, *OPTIONAL))}")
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
    for key, shape in OPTIONAL.items():
        if key in found and not shape.fullmatch(found[key]):
            raise ProjectFileError(f"{key} {found[key]!r}: not understood")
    return {"directory": Path(os.path.realpath(directory)), "spawn": found["RC_SPAWN"],
            "capacity": int(found["RC_CAPACITY"]), "mode": found["RC_PERMISSION_MODE"], "name": found["RC_NAME"],
            "memory": found.get("RC_MEMORY_MAX"), "cpus": found.get("RC_CPUS")}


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


def claude_binary() -> str:
    """The installed program itself, not mise's shim: a shim resolves "latest" again at each call."""
    direct = Path.home() / ".local/share/mise/installs/claude/latest/claude"
    return str(direct) if os.access(direct, os.X_OK) else shutil.which("claude") or "claude"


def argv(settings: dict, record: dict | None = None) -> list[str]:
    """The command that brings `record` back, or that starts a new conversation (None)."""
    same = ["--permission-mode", settings["mode"]]
    if record and record["via"] == "terminal":
        inner = [claude_binary(), "--resume", record["conversation"], "--remote-control", settings["name"], *same]
        # script gives the terminal and ends with the command's own code (-e); what it shows goes nowhere
        return ["script", "-qefc", "stty rows 50 cols 160; exec " + shlex.join(inner), "/dev/null"]
    if record:
        return [claude_binary(), "remote-control", "--session-id", record["session"], *same, "--name", settings["name"]]
    command = [claude_binary(), "remote-control", "--spawn", settings["spawn"]]
    if settings["spawn"] != "session":
        command += ["--capacity", str(settings["capacity"])]
    return command + [*same, "--name", settings["name"]]


def limits(settings: dict) -> str:
    """The instance's drop-in. The unit's OOMPolicy=continue keeps the conversation when a command of it is killed."""
    lines = ["# Written by `make claude-rc-install` from the project's file", "[Service]"]
    if settings["memory"]:
        lines += [f"MemoryMax={settings['memory']}", f"MemorySwapMax={SWAP_MAX}"]
    if settings["cpus"]:
        lines.append(f"CPUAffinity={settings['cpus']}")
    return "\n".join(lines) + "\n"


def state_path(project: str) -> Path:
    return config_dir() / "state" / f"{project}.json"


def read_state(project: str) -> dict:
    try:
        state = json.loads(state_path(project).read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def write_state(project: str, state: dict) -> None:
    state_path(project).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    local_state.write_json_atomic(state_path(project), state)


def valid(record) -> dict | None:
    """A record with exactly what its way back needs, or None: its values become arguments of a command."""
    if not isinstance(record, dict):
        return None
    session, conversation = str(record.get("session") or ""), str(record.get("conversation") or "")
    if record.get("via") == "server" and SESSION.fullmatch(session):
        return {"via": "server", "session": session, "conversation": conversation if CONVERSATION.fullmatch(conversation) else None}
    if record.get("via") == "terminal" and CONVERSATION.fullmatch(conversation):
        return {"via": "terminal", "session": session if SESSION.fullmatch(session) else None, "conversation": conversation}
    return None


def process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def command_line(pid: int) -> list[str]:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")
    except OSError:
        return []


def live_conversation(directory: Path, home: Path | None = None, gone=process_gone, cmdline=command_line,
                      prefer: str | None = None) -> dict | None:
    """The running conversation of the directory, from Claude Code's session files: {pid, status, via, session,
    conversation}. Several: the one with id `prefer`, else the one started first (a short second `claude` in the same
    checkout does not take the project's place)."""
    found = []
    for path in (home or Path.home()).glob(".claude/sessions/*.json"):
        try:
            row = json.loads(path.read_text())
            pid, started = int(row["pid"]), int(row.get("startedAt") or 0)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if row.get("kind") not in ("interactive", "bg") or path.stem != str(pid) or os.path.realpath(row.get("cwd") or "/") != str(directory) or gone(pid):
            continue
        words = cmdline(pid)
        if not any("claude" in w for w in words[:2]):
            continue  # the pid belongs to another program now
        served = re.search(r"/sessions/cse_([A-Za-z0-9]+)", " ".join(words))
        session = f"session_{served.group(1)}" if served else row.get("bridgeSessionId")
        found.append((started, {"pid": pid, "status": row.get("status"), "via": "server" if served else "terminal",
                                "session": session, "conversation": row.get("sessionId")}))
    return min(found, key=lambda f: (f[1]["conversation"] != prefer, f[0]))[1] if found else None


def pointer(directory: Path, home: Path | None = None) -> dict | None:
    """What a Remote Control server last recorded for the directory."""
    path = (home or Path.home()) / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(directory)) / "bridge-pointer.json"
    try:
        return valid({"via": "server", "session": json.loads(path.read_text()).get("sessionId")})
    except (OSError, ValueError, AttributeError):
        return None


def reachable(address=SERVICE, connect=socket.create_connection) -> bool:
    try:
        connect(address, timeout=10).close()
        return True
    except OSError:
        return False


def change_state(project: str, change) -> dict:
    """Read, change and write the state as one step: `check` and a start may meet."""
    path = state_path(project)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with local_state.exclusive(path.with_suffix(".lock"), wait=10.0) as held:
        if not held:
            raise RuntimeError(f"{path}: held by another run")
        state = read_state(project)
        before = json.dumps(state, sort_keys=True)
        change(state)
        if json.dumps(state, sort_keys=True) != before:
            write_state(project, state)
        return state


def choose(project: str, settings: dict, now=time.time) -> tuple[dict | None, str]:
    """(the record to bring back or None for a new conversation, why). Counts the start; `check` forgets the count once
    the conversation is connected. A server's session that does not come back is tried in a terminal, then set aside."""
    chosen = []

    def change(state):
        record = valid(state.get("record")) or pointer(settings["directory"])
        if record is None:
            return chosen.extend([None, "no conversation is recorded"])
        starts = [t for t in state.get("starts", []) if now() - t < RECOVERY_WINDOW]
        why = f"the recorded conversation ({record['via']})"
        if len(starts) >= RECOVERY_TRIES and record["via"] == "server" and record["conversation"]:
            record, starts, why = {**record, "via": "terminal"}, [], "the server's session did not come back: in a terminal"
        elif len(starts) >= RECOVERY_TRIES:
            state["lost"] = [*state.get("lost", []), record][-20:]
            state.update(lost_at=now(), starts=[])
            state.pop("record", None)
            state["fresh"] = True  # the pointer still names the old one
            return chosen.extend([None, f"{record['conversation'] or record['session']} did not come back"])
        if state.get("fresh") and "record" not in state:
            return chosen.extend([None, "the new conversation did not start yet"])
        state["record"], state["starts"] = record, [*starts, now()]
        return chosen.extend([record, why])
    change_state(project, change)
    return chosen[0], chosen[1]


def server_env(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if not k.startswith("ANTHROPIC_") and k not in PROVIDER_SWITCHES}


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
    """(exit code, why) when a start must not run now, or None: BUSY for a running session or the tmux session `lead`.
    RuntimeError when the sessions cannot be read."""
    directory = settings["directory"]
    held = tmux_in(directory, run)
    if held:
        return BUSY, held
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
    return push(f'homelab_remote_control_failed{{project="{project}",instance="{instance()}"}} {failed}\n', out)


def push(text: str, out=sys.stderr) -> bool:
    url = job_metrics.url_from("JOB_METRICS_URL")
    if url is None:
        return True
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


def signed_in(run=subprocess.run) -> bool:
    try:
        shown = run([claude_binary(), "auth", "status"], capture_output=True, text=True, timeout=TIMEOUT, env=server_env())
        answer = json.loads(shown.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return answer.get("loggedIn") is True and answer.get("authMethod") == "claude.ai"


def connected(pid: int, run=subprocess.run) -> bool:
    """An established TLS connection of the conversation's process (ss shows an account its own processes)."""
    try:
        shown = run(["ss", "-Htnp", "state", "established", "dport = :443"], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return False
    return re.search(rf"\bpid={pid}\b", shown.stdout or "") is not None


def enabled(project: str, run=subprocess.run) -> bool:
    try:
        return systemctl(["is-enabled", unit(project)], run) not in NOT_ENABLED
    except RuntimeError:
        return True  # not known: said rather than hidden


def same_conversation(record: dict, seen: dict) -> bool:
    """By the conversation's id, or by its Remote Control session: /clear gives a new id within the same session."""
    return (seen["session"] is not None and seen["session"] == record["session"]) or (
        seen["conversation"] is not None and seen["conversation"] == record["conversation"])


def note(state: dict, found: dict | None, ready: bool) -> str | None:
    """What a check changes in the state for the conversation that runs now; the text says when another one runs."""
    seen, record = valid(found), valid(state.get("record"))
    if seen is None:
        return None
    if record and not same_conversation(record, seen):
        return f"not the recorded conversation ({(record['conversation'] or record['session'])[:16]}): `adopt` makes it so"
    if record is None or seen["session"] or not record["session"]:
        state["record"] = seen
        state.pop("fresh", None)
    if ready:
        state["starts"] = []
    return None


def cmd_check(projects, run, out, live=live_conversation) -> int:
    account, worst = signed_in(run), 0
    for project in projects:
        try:
            settings = load(project)
        except ProjectFileError as error:
            print(f"{project}: invalid ({error})", file=out)
            worst = 1
            continue
        labels = f'project="{project}",instance="{instance()}"'
        if settings["spawn"] == "worktree" or not enabled(project, run):
            push(f"homelab_remote_control_enabled{{{labels}}} 0\n", out)
            print(f"{project}: {'worktree mode' if settings['spawn'] == 'worktree' else 'its unit is not enabled'}: not checked", file=out)
            continue
        found = live(settings["directory"], prefer=(read_state(project).get("record") or {}).get("conversation"))
        # connected: the recorded conversation, with a Remote Control session, and an open connection. Another `claude` in
        # the checkout, or one that waits at a question, is not the project's conversation answering.
        seen, record = valid(found), valid(read_state(project).get("record"))
        ours = bool(seen and seen["session"]) and (record is None or same_conversation(record, seen))
        ready = {"process": bool(found), "signed_in": account, "connected": ours and connected(found["pid"], run)}
        said = []
        try:
            state = change_state(project, lambda state: said.append(note(state, found, all(ready.values()))))
        except (RuntimeError, OSError) as error:
            print(f"{project}: {error}", file=out)
            state, worst = read_state(project), 1
        lost = int(time.time() - state.get("lost_at", 0) < 86400)  # said for a day; the record stays in the file
        push("".join(f'homelab_remote_control_ready{{{labels},check="{k}"}} {int(v)}\n' for k, v in ready.items())
             + f"homelab_remote_control_enabled{{{labels}}} 1\n"
             + f"homelab_remote_control_conversation_lost{{{labels}}} {lost}\n"
             + (f"homelab_remote_control_failed{{{labels}}} 0\n" if all(ready.values()) else ""), out)
        print(f"{project}: " + ", ".join(f"{k} {'yes' if v else 'NO'}" for k, v in ready.items())
              + (f"; {found['via']} conversation {str(found['conversation'])[:8]}, {found['status'] or 'status unknown'}" if found else "")
              + (f"; {said[0]}" if said and said[0] else ""), file=out)
        worst = worst or int(not all(ready.values()))
    return worst


def cmd_adopt(project, out, live=live_conversation) -> int:
    """The operator's word that the conversation running in the checkout is the project's."""
    settings = load(project)
    found = valid(live(settings["directory"]))
    if found is None:
        print(f"{project}: no conversation runs in {settings['directory']}", file=out)
        return UNREADABLE

    def change(state):
        old = valid(state.get("record"))
        if old and old["conversation"] != found["conversation"]:
            state["lost"] = [*state.get("lost", []), old][-20:]
        state["lost"] = [r for r in state.get("lost", []) if not isinstance(r, dict) or r.get("conversation") != found["conversation"]]
        state.update(record=found, starts=[], lost_at=0)
        state.pop("fresh", None)
    change_state(project, change)
    print(f"{project}: conversation {found['conversation'][:8]} is recorded ({found['via']})", file=out)
    return 0


def cmd_run(project, sessions, run, out, execvpe, gone=process_gone, sleep=time.sleep, clock=time.monotonic,
            live=live_conversation, online=lambda: reachable(), account=signed_in) -> int:
    try:
        settings = load(project)
    except ProjectFileError as error:
        print(f"claude-rc: {error}: not started", file=out)
        return CONFIG_ERROR
    deadline, said = clock() + WAIT_LIMIT, None
    while True:
        try:
            verdict = decide(settings, sessions, run, gone)
            if verdict is None and not online():
                verdict = BUSY, "Claude's service does not answer (network?)"
            elif verdict is None and not account(run):
                verdict = BUSY, "the account is signed out (claude auth login)"
            lock = take_lock(settings["directory"]) if verdict is None else None
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            print(f"claude-rc: the sessions or the directory's lock could not be read ({error}): not started", file=out)
            return UNREADABLE
        if verdict is None:
            if lock is not None:
                break
            verdict = BUSY, f"another Remote Control server holds {settings['directory']} (its lock)"
        code, why = verdict
        if clock() >= deadline:
            # retried every WAIT_LIMIT or so, never reaching the start limit: reported here, so a lead kept out for
            # good raises RemoteControlServerFailed; the next start that runs pushes 0. Not while a conversation that
            # Remote Control reaches holds the directory (started by hand): nothing is missing then.
            print(f"claude-rc: {why}: not started after {WAIT_LIMIT} s (systemd retries)", file=out)
            if not (live(settings["directory"]) or {}).get("session"):
                push_state(project, 1, out)
            return BUSY
        if why != said:
            print(f"claude-rc: {why}: waiting (checked every {WAIT_STEP} s, up to {WAIT_LIMIT} s)", file=out)
            out.flush()
            said = why
        sleep(WAIT_STEP)
    try:
        record, why = choose(project, settings)
    except (RuntimeError, OSError) as error:
        print(f"claude-rc: {error}: not started", file=out)
        lock.release()
        return UNREADABLE
    command = argv(settings, record)
    print(f"claude-rc: {project}: starting in {settings['directory']}: {why if record else f'a new conversation: {why}'}: "
          f"{' '.join(command[1:])}", file=out)
    push_state(project, 0, out)
    out.flush()
    try:  # the lock passes to the server through the exec; released here only when there is no exec
        try:
            os.chdir(settings["directory"])
        except OSError as error:
            print(f"claude-rc: {settings['directory']}: {error.strerror}: not started", file=out)
            return CONFIG_ERROR
        try:
            execvpe(command[0], command, {**server_env(), **NO_QUESTION, "TERM": "xterm-256color", "SHELL": "/bin/bash"})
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
    sub.add_parser("check").add_argument("project", nargs="?")
    sub.add_parser("limits").add_argument("project")
    sub.add_parser("adopt").add_argument("project")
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
    if args.command in ("status", "check"):
        projects = [args.project] if args.project else sorted(p.name[:-4] for p in config_dir().glob("*.env"))
        shown = sys.stdout if out is sys.stderr else out
        return cmd_check(projects, run, shown) if args.command == "check" else cmd_status(projects, sessions or dp.Sessions(), run, shown)
    if args.command in ("limits", "adopt"):
        try:
            if args.command == "adopt":
                return cmd_adopt(args.project, sys.stdout if out is sys.stderr else out)
            print(limits(load(args.project)), end="")
        except ProjectFileError as error:
            print(f"claude-rc: {error}", file=out)
            return CONFIG_ERROR
        except RuntimeError as error:
            print(f"claude-rc: {error}", file=out)
            return UNREADABLE
        return 0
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
