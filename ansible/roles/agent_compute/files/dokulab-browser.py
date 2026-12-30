#!/usr/bin/python3 -I
"""dokulab-browser: the agents' browsers on agent-compute-01 (#1066, docs/guides/agent-compute.md "Browser").

Managed by homelab-iac (ansible/roles/agent_compute, tasks/browser.yml). Runs as the account that calls it; standard
library only. A small wrapper over the pinned Playwright MCP server and its Chromium (agent_compute's, by path):

  dokulab-browser mcp [--profile NAME] [--headed]   the browser server a Claude Code session starts (MCP on stdio)
  dokulab-browser signin NAME [--minutes N]          a person signs in to a profile: headed, VNC on loopback only
  dokulab-browser profile create NAME --origin URL…  a persistent profile of this account, for one project
  dokulab-browser profile list | remove NAME
  dokulab-browser status | clean

The same file installed as dokulab-browser-chromium is the launcher Playwright starts in place of Chromium (its
executablePath): it takes one of the account's slots and, for a profile, the profile's lock, then becomes that Chromium
(exec), so both are held exactly as long as the browser runs and the kernel lets go of them however it ends. A full
house or a busy profile is the error of that one browser call, in words the agent can act on.

Without --profile the browser is ephemeral (its profile in memory, as before #1066): for tests, and for any page an
agent does not trust. A profile is the account's own (~/.local/state/dokulab-browser/profiles/NAME, 0700), opened by
one browser at a time, and asks only for the origins declared when it was created (Playwright's allowedOrigins: a guard
against pointing a signed-in profile at the wrong page, not a security boundary; untrusted pages get the ephemeral
browser). dokulab-browser guides an agent; it does not confine one that has a shell: every session of one account can
read that account's profiles.

Memory, without any privilege: every process of a browser has oom_score_adj 800 (an account may raise its own; Chromium
lowers some, the run raises them again every two seconds), so the kernel ends a browser before the agent. A browser
whose processes hold more than watch_mib of memory of their own (resident, not shared) is ended by the run, in order,
and the next browser call says why: a watch, not a wall (a fast jump can pass it; the kernel's choice then applies). The
session's own scope must continue after such a kill: the launcher refuses unless it reads OOMPolicy=continue there. An
account with a user manager (the lead's) runs each browser in a user scope of dokulabbrowsers.slice instead, with its
own hard limit (systemd-run --user, no privilege). The run ends with its agent: it watches its parent (parent-death
signal and the parent's pid) and stops every process it started, Chromium's included, within a bounded time.
A Chromium that outlives its run anyway (hung, deaf to SIGTERM) is recognised by the record in the locks it holds
(its pid and start time, and its run's) and killed by the account's next start, clean or profile remove.
"""
from __future__ import annotations

import argparse
import ctypes
import fcntl
import json
import os
import pwd
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SYSTEM_CONFIG = "/etc/dokulab/browser.json"
CONFIG_PATH = os.environ.get("DOKULAB_BROWSER_CONFIG", SYSTEM_CONFIG)
LAUNCHER = "dokulab-browser-chromium"
NAME = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")
ORIGIN = re.compile(r"https?://(?:[a-z0-9-]+\.)*[a-z0-9-]+(?::(?:[0-9]{1,5}|\*))?")
EX_USAGE, EX_TEMPFAIL, EX_NOPERM, EX_CONFIG = 64, 75, 77, 78
CHROMIUM_LOCKS = ("SingletonLock", "SingletonSocket", "SingletonCookie")
PR_SET_PDEATHSIG, PR_SET_CHILD_SUBREAPER = 1, 36
OOM_SCORE_ADJ = 800
BINARIES = {"chromium": "chromium-*/chrome-linux64/chrome",
            "headless-shell": "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"}
# What reaches the MCP server and its Chromium of the caller's environment (the launcher reads the DOKULAB_ ones).
PASSED = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "XDG_RUNTIME_DIR", "DOKULAB_BROWSER_CONFIG", "DOKULAB_BROWSER_STATE")
# VNC's own password scheme reads 8 characters: the one-time password of a sign-in has exactly that many, from an
# alphabet without look-alikes. It guards a loopback port behind SSH for one connection and a few minutes.
VNC_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# The sign-in browser: Playwright's own launch through the launcher (the same Chromium as a profile's MCP server, so the
# profile's cookies stay readable by both), headed, sandbox on, until the person closes the window or the run ends it.
SIGNIN_JS = r"""
const { chromium } = require(process.env.DOKULAB_PLAYWRIGHT);
(async () => {
  const context = await chromium.launchPersistentContext(process.env.DOKULAB_PROFILE_DIR, {
    headless: false, executablePath: process.env.DOKULAB_LAUNCHER, chromiumSandbox: true, viewport: null });
  let closing = false;
  const close = async () => { if (!closing) { closing = true; await context.close().catch(() => {}); } process.exit(0); };
  context.on('close', () => process.exit(0));
  process.stdin.on('end', close);
  process.on('SIGTERM', close);
  process.stdin.resume();
  const page = context.pages()[0] || await context.newPage();
  await page.goto(process.env.DOKULAB_START_URL).catch(e => console.error('dokulab-browser: ' + e.message));
  console.log('dokulab-browser: browser ready');
})().catch(e => { console.error('dokulab-browser: ' + e.message); process.exit(1); });
"""


class Refused(Exception):
    def __init__(self, message: str, code: int = EX_USAGE):
        super().__init__(message)
        self.code = code


# --- configuration and the account's own state ----------------------------------------------------------------------

def load_config(path: str | None = None) -> dict:
    path = path or os.environ.get("DOKULAB_BROWSER_CONFIG", CONFIG_PATH)
    try:
        config = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"cannot read {path}: {error}", EX_CONFIG) from error
    for key in ("node", "mcp_cli", "playwright", "browsers", "wrapper", "launcher", "systemctl", "slice", "scope",
                "per_account", "watch_mib", "scratch", "idle_minutes", "xvfb", "xauth", "x11vnc", "screen",
                "signin_minutes", "vnc_ports", "ssh_target"):
        if key not in config:
            raise Refused(f"{path}: no {key}", EX_CONFIG)
    return config


def signin_accounts() -> list[str]:
    """The accounts a person's sign-in may run in, read from the system's configuration only: DOKULAB_BROWSER_CONFIG
    can name a file of the caller's own (the tests' and the live check's), which never widens this rule."""
    try:
        value = json.loads(Path(SYSTEM_CONFIG).read_text()).get("signin_accounts", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [name for name in value if isinstance(name, str)] if isinstance(value, list) else []


def account() -> pwd.struct_passwd:
    return pwd.getpwuid(os.getuid())


def private_dir(path: Path) -> Path:
    """A directory of this account only: created 0700, refused when it is a link, another's, or open to others."""
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Refused(f"{path} is not a private directory of {account().pw_name} (mode 0700, not a link)", EX_NOPERM)
    return path


def state_root() -> Path:
    # The tests' own directory (the account's own state either way).
    override = os.environ.get("DOKULAB_BROWSER_STATE")
    if override:
        return private_dir(Path(override))
    home = Path(account().pw_dir)
    for part in (home / ".local", home / ".local/state"):
        if not part.exists():
            os.mkdir(part, 0o700)
    return private_dir(home / ".local/state/dokulab-browser")


def profile_name(name: str) -> str:
    if not NAME.fullmatch(name or ""):
        raise Refused(f"profile name {name!r}: 2 to 32 of a-z, 0-9 and -, starting with a letter (the project's short name)")
    return name


def profiles_dir() -> Path:
    return private_dir(state_root() / "profiles")


def profile_path(name: str) -> Path:
    return profiles_dir() / profile_name(name)


def read_profile(name: str) -> dict:
    path = profile_path(name)
    if not path.exists():
        raise Refused(f"no profile {name} for {account().pw_name}: dokulab-browser profile create {name} --origin https://…")
    private_dir(path)
    try:
        declared = json.loads((path / "profile.json").read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"profile {name}: cannot read profile.json ({error}); dokulab-browser profile remove {name}", EX_CONFIG) from error
    origins = declared.get("origins")
    if not isinstance(origins, list) or not origins or not all(isinstance(o, str) and ORIGIN.fullmatch(o) for o in origins):
        raise Refused(f"profile {name}: profile.json declares no valid origins", EX_CONFIG)
    return {"name": name, "path": path, "chromium": path / "chromium", "origins": origins}


def create_profile(name: str, origins: list[str]) -> Path:
    """Built in a private folder beside it and renamed into place: a crash leaves a .new- folder (removed by `clean`),
    never a half-made profile under the name."""
    bad = [o for o in origins if not ORIGIN.fullmatch(o)]
    if not origins or bad:
        raise Refused(f"each --origin is scheme://host[:port], lower case, no path (refused: {bad or 'none given'})")
    path = profile_path(name)
    if os.path.lexists(path):
        raise Refused(f"profile {name} exists already (dokulab-browser profile remove {name} first)")
    new = Path(tempfile.mkdtemp(prefix=f".new-{name}-", dir=path.parent))
    try:
        # Chromium's "continue where you left off": it then keeps session cookies (most sign-ins) across restarts, which
        # it otherwise drops when the browser closes. Written once, before the first start; Chromium owns the file after.
        private_dir(new / "chromium")
        private_dir(new / "chromium" / "Default")
        preferences = os.open(new / "chromium" / "Default" / "Preferences", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(preferences, "w") as out:
            json.dump({"session": {"restore_on_startup": 1}}, out)
        fd = os.open(new / "profile.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as out:
            json.dump({"origins": list(dict.fromkeys(origins)), "created": int(time.time())}, out)
        if os.path.lexists(path):
            raise Refused(f"profile {name} exists already (dokulab-browser profile remove {name} first)")
        os.rename(new, path)
    except BaseException:
        if new.exists():
            remove_tree(new)
        raise
    return path


def remove_profile(name: str) -> None:
    """Any folder under the name (a readable profile or not), once no browser has it open."""
    path = profile_path(name)
    if not os.path.lexists(path):
        raise Refused(f"no profile {name} for {account().pw_name}")
    private_dir(path)
    end_orphan(path / "lock")
    with ProfileLock(path):
        remove_tree(path)


def lock_lines(proc: Path = Path("/proc")) -> list[str]:
    """The kernel's list of held locks. A sandbox that shows processes only (systemd's ProcSubset=pid, as the merge
    gate's) has no /proc/locks: there, the same lines from the open files of the processes this account can read."""
    try:
        return (proc / "locks").read_text().splitlines()
    except FileNotFoundError:
        pass
    lines = []
    for info in proc.glob("[0-9]*/fdinfo/*"):
        try:
            lines += [line.removeprefix("lock:") for line in info.read_text().splitlines() if line.startswith("lock:")]
        except OSError:  # another account's, or closed meanwhile
            continue
    return lines


def flock_holder(path: Path, proc: Path = Path("/proc")) -> int | None:
    """The process holding a flock on `path`, read from the kernel's list, never by taking the lock: a look never
    refuses someone else's start."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    want = (os.major(info.st_dev), os.minor(info.st_dev), info.st_ino)
    for line in lock_lines(proc):
        fields = line.split()
        if len(fields) < 6 or fields[1] != "FLOCK":  # "->" marks a waiter, not a holder
            continue
        try:
            major, minor, inode = fields[5].split(":")
            if (int(major, 16), int(minor, 16), int(inode)) == want:
                return int(fields[4])
        except ValueError:
            continue
    return None


def start_time(pid: int, proc: Path = Path("/proc")) -> int | None:
    """A process's start time (clock ticks since boot, /proc/<pid>/stat field 22): with the pid, its identity."""
    try:
        return int((proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def running(pid: int, started: int) -> bool:
    """That very process still runs: the pid and its start time, never the pid alone (pids are reused)."""
    return pid > 0 and start_time(pid) == started


def run_identity() -> tuple[int, int]:
    """The run this launcher belongs to (its pid file: pid and start time), or (0, 0) when started some other way."""
    run = os.environ.get("DOKULAB_BROWSER_RUN")
    try:
        pid, started = (int(word) for word in Path(run, "pid").read_text().split()) if run else (0, 0)
    except (OSError, ValueError):
        return 0, 0
    return (pid, started) if running(pid, started) else (0, 0)


def orphan(path: Path) -> int | None:
    """The holder of the lock `path` when it is a browser that outlived its run: the record the launcher wrote into
    the lock file names that holder (pid and start time) and a run that no longer runs. Anything else is not ours to
    end: a live run's browser, a record that does not match, a Chromium started without a run."""
    holder = flock_holder(path)
    if holder is None:
        return None
    try:
        pid, started, run, run_started = (int(word) for word in path.read_text().split())
    except (OSError, ValueError):
        return None
    if pid != holder or not running(pid, started) or run <= 0 or running(run, run_started):
        return None
    return pid


def end_orphan(path: Path) -> str | None:
    """A browser whose run is dead (its agent and wrapper killed while Chromium hung) holds its lock and slot for ever:
    asked to close (SIGTERM: its last cookies written), given five seconds to let go of the lock, then killed (SIGKILL,
    with its descendants) and waited for, two seconds more at most."""
    pid = orphan(path)
    if pid is None:
        return None
    signal_all([pid], signal.SIGTERM)
    deadline = time.monotonic() + 5
    while flock_holder(path) == pid and time.monotonic() < deadline:
        time.sleep(0.1)
    if flock_holder(path) != pid:
        return f"browser {pid} left by an ended run, closed"
    signal_all([pid, *descendants(pid)], signal.SIGKILL)
    deadline = time.monotonic() + 2
    while flock_holder(path) == pid and time.monotonic() < deadline:
        time.sleep(0.1)
    return f"browser {pid} left by an ended run, killed after 5 s"


def release_orphans(config: dict | None, profile: dict | None = None) -> list[str]:
    """Every slot of the account (with a configuration) and the profile's lock: the browsers that outlived their run."""
    paths = [slots_dir() / str(n) for n in range(int(config["per_account"]))] if config else []
    if profile:
        paths.append(profile["path"] / "lock")
    return [ended for ended in map(end_orphan, paths) if ended]


class ProfileLock:
    """One holder at a time: an exclusive flock on <dir>/<file>, never waited for. The kernel releases it when the
    holder ends, however it ends (the launcher's lock is Chromium's after exec)."""

    def __init__(self, path: Path, file: str = "lock"):
        self.file = path / file
        self.fd = -1

    def holder(self) -> str:
        pid = flock_holder(self.file)
        return "?" if pid is None else str(pid)

    def free(self) -> bool:
        return flock_holder(self.file) is None

    def __enter__(self):
        if self.fd >= 0:
            return self  # held already (take_slot returns its slot held): a second flock of this process would refuse
        self.fd = os.open(self.file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.fd)
            self.fd = -1
            raise Refused(f"profile {self.file.parent.name} is open in another browser (pid {self.holder()}): one at a "
                          "time; close that browser (browser_close) or wait for it to stop after its idle time", EX_TEMPFAIL) from None
        return self

    def __exit__(self, *exc):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def record(self, run: tuple[int, int]) -> None:
        """Who holds it, for the next start to recognise a browser whose run is dead (`orphan`): this process (Chromium
        after exec: the same pid and start time) and its run."""
        line = f"{os.getpid()} {start_time(os.getpid())} {run[0]} {run[1]}\n".encode()
        os.ftruncate(self.fd, 0)
        os.pwrite(self.fd, line, 0)


def take_profile(profile: dict, patience: float = 2.0) -> ProfileLock:
    """The profile's lock for the launcher: a server starting on the profile holds it for a moment (its singleton
    files), so a refusal waits up to `patience` seconds before it stands."""
    deadline = time.monotonic() + patience
    while True:
        try:
            return ProfileLock(profile["path"]).__enter__()
        except Refused:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def slots_dir() -> Path:
    return private_dir(state_root() / "slots")


def take_slot(config: dict) -> ProfileLock:
    """One of the account's per_account browser slots (state/slots/<n>, the same flock), or a refusal."""
    count = int(config["per_account"])
    for number in range(count):
        try:
            return ProfileLock(slots_dir(), str(number)).__enter__()
        except Refused:
            continue
    raise Refused(f"{account().pw_name} has {count} browsers running already (dokulab-browser status): close one "
                  "(browser_close) or wait for one to stop after its idle time, then call again", EX_TEMPFAIL)


def processes_of(uid: int, needle: str, proc: Path = Path("/proc")) -> list[int]:
    """This account's processes whose command line holds `needle` (a profile's Chromium directory)."""
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            words = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(needle.encode() in word for word in words):
            found.append(int(entry.name))
    return found


def clear_stale(profile: dict) -> list[str]:
    """Run while holding the profile's lock, so nothing else may use it: a browser left over by a holder that died
    (still naming this profile's directory) is killed, and Chromium's own singleton files are removed."""
    cleared = []
    for pid in processes_of(os.getuid(), f"--user-data-dir={profile['chromium']}"):
        try:
            os.kill(pid, signal.SIGKILL)
            cleared.append(f"process {pid}")
        except ProcessLookupError:
            pass
    return cleared + clear_singletons(profile)


def clear_singletons(profile: dict) -> list[str]:
    """Chromium's own singleton files of a profile (SingletonLock names a host and a pid, perhaps reused since). Only
    while the profile's lock is held: a running browser's are never removed."""
    cleared = []
    for name in CHROMIUM_LOCKS:
        path = profile["chromium"] / name
        if os.path.lexists(path):
            os.unlink(path)
            cleared.append(name)
    return cleared


# --- the session's scope ------------------------------------------------------------------------------------------

def own_unit(cgroup: str = "/proc/self/cgroup") -> tuple[str, bool] | None:
    """The systemd unit this process runs in, and whether a user manager owns it (below user@<uid>.service)."""
    try:
        path = next(line[3:].strip() for line in Path(cgroup).read_text().splitlines() if line.startswith("0::"))
    except (OSError, StopIteration):
        return None
    parts = [part for part in path.split("/") if part]
    if not parts or not parts[-1].endswith((".scope", ".service")):
        return None
    return parts[-1], any(part.startswith("user@") and part.endswith(".service") for part in parts[:-1])


def oom_policy(config: dict, unit: tuple[str, bool]) -> str:
    """The unit's OOMPolicy as systemctl reports it, or why it could not be read (never a policy word then)."""
    name, user = unit
    argv = [config["systemctl"], *(["--user"] if user else []), "show", "-p", "OOMPolicy", "--value", "--", name]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "unknown (systemctl did not answer within 10 s)"
    except OSError as error:
        return f"unknown (systemctl: {error.strerror})"
    if done.returncode != 0:
        return f"unknown (systemctl exited {done.returncode})"
    return done.stdout.strip() or "unknown (no answer)"


def check_scope(config: dict) -> None:
    """No browser unless the session's own unit goes on when the kernel ends that browser (#1066, the lead's comments
    4126 and 4163): it must say continue; stop, kill, an error, a timeout or no answer all refuse, and so does a process
    in no unit at all (nothing to ask). A browser's own user scope (dokulab-browser-*) stops alone, on purpose."""
    unit = own_unit(config.get("cgroup_file", "/proc/self/cgroup"))  # the tests' own
    if unit is None:
        raise Refused("this session runs in no systemd unit that can be asked for its OOMPolicy (/proc/self/cgroup): "
                      "no browser starts where a kill for memory could end the session", EX_TEMPFAIL)
    if unit[0].startswith("dokulab-browser-"):
        return
    policy = oom_policy(config, unit)
    if policy != "continue":
        raise Refused(f"the session's scope {unit[0]} has OOMPolicy={policy}: a browser ended by the kernel for memory "
                      "could stop every session in it, so no browser starts here until it says continue (the workers' "
                      "supervisor restarted by the lead, scripts/agent-worker.sh)", EX_TEMPFAIL)


# --- processes, the display --------------------------------------------------------------------------------------

def prctl(option: int, value: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), f"prctl {option}")


def oom_first() -> None:
    with open("/proc/self/oom_score_adj", "w") as handle:
        handle.write(str(OOM_SCORE_ADJ))


def child_setup() -> None:
    """In each child before it runs: it dies with this process, and the kernel picks it before the agent."""
    prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    oom_first()


def child(argv: list[str], **kwargs) -> subprocess.Popen:
    return subprocess.Popen(argv, preexec_fn=child_setup, **kwargs)


def parents(proc: Path = Path("/proc")) -> dict[int, int]:
    found = {}
    for entry in proc.iterdir():
        if entry.name.isdigit():
            try:
                found[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    return found


def descendants(root: int, proc: Path = Path("/proc"), tree: dict[int, int] | None = None) -> list[int]:
    """Every live descendant of `root` (by the parent pid in /proc/<pid>/stat). As the subreaper of its run, the
    wrapper's descendants stay its descendants when an intermediate process ends."""
    tree = parents(proc) if tree is None else tree
    found, frontier = set(), {root}
    while frontier:
        frontier = {pid for pid, parent in tree.items() if parent in frontier} - found
        found |= frontier
    return sorted(found)


def raise_scores(pids: list[int], proc: Path = Path("/proc")) -> int:
    """oom_score_adj to at least OOM_SCORE_ADJ for each process given (the account's own: raising needs no right)."""
    raised = 0
    for pid in pids:
        path = proc / str(pid) / "oom_score_adj"
        try:
            if int(path.read_text()) < OOM_SCORE_ADJ:
                path.write_text(str(OOM_SCORE_ADJ))
                raised += 1
        except (OSError, ValueError):
            continue
    return raised


def browser_roots(config: dict, pids: list[int], proc: Path = Path("/proc")) -> list[int]:
    """The main processes of the browsers among `pids`: one of the installed Chromium builds, not a child of Chromium
    (theirs carry --type=)."""
    real = {str(path) for path in binaries(config).values()}
    roots = []
    for pid in pids:
        try:
            words = (proc / str(pid) / "cmdline").read_bytes().decode(errors="replace").split("\0")
        except OSError:
            continue
        if words and words[0] in real and not any(word.startswith("--type=") for word in words):
            roots.append(pid)
    return roots


def own_memory(pids: list[int], proc: Path = Path("/proc")) -> int:
    """Bytes resident and not shared (statm: resident minus shared) plus swapped out (status: VmSwap), summed: what
    these processes hold themselves, in memory or in swap."""
    page = os.sysconf("SC_PAGE_SIZE")
    total = 0
    for pid in pids:
        try:
            fields = (proc / str(pid) / "statm").read_text().split()
            total += max(0, int(fields[1]) - int(fields[2])) * page
            swap = next((line.split()[1] for line in (proc / str(pid) / "status").read_text().splitlines()
                         if line.startswith("VmSwap:")), "0")
            total += int(swap) * 1024
        except (OSError, ValueError, IndexError):
            continue
    return total


def reap_orphans(children: set[int]) -> None:
    """Collect the exit status of descendants that were re-parented to this subreaper (never of its own children,
    whose Popen objects collect theirs)."""
    while True:
        try:
            info = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return
        if info is None or info.si_pid in children:
            return
        os.waitpid(info.si_pid, os.WNOHANG)


def signal_all(pids: list[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
            if sig == signal.SIGTERM:
                os.kill(pid, signal.SIGCONT)  # a stopped process acts on it too
        except (ProcessLookupError, PermissionError):
            pass


def start_display(config: dict, run: Path) -> tuple[subprocess.Popen, str, Path]:
    """Xvfb on the first free display from :90, with a cookie of its own (MIT-MAGIC-COOKIE-1 in the run's private
    directory, given to xauth on its standard input, never on a command line): no TCP listener, and no other account
    can draw on it or read it."""
    xauthority = run / "Xauthority"
    xauthority.touch(0o600)
    cookie = os.urandom(16).hex()
    sockets, locks = config.get("x_sockets", "/tmp/.X11-unix"), config.get("x_locks", "/tmp")  # the tests' own
    for number in range(90, 190):
        if os.path.exists(f"{sockets}/X{number}") or os.path.exists(f"{locks}/.X{number}-lock"):
            continue
        display = f":{number}"
        subprocess.run([config["xauth"], "-q", "-f", str(xauthority), "source", "-"], input=f"add {display} . {cookie}\n",
                       text=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        xvfb = child([config["xvfb"], display, "-screen", "0", config["screen"], "-nolisten", "tcp", "-auth", str(xauthority)],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            if xvfb.poll() is not None:
                break
            if os.path.exists(f"{sockets}/X{number}"):
                return xvfb, display, xauthority
            time.sleep(0.1)
        xvfb.kill()
        xvfb.wait()
    raise Refused("no free X display between :90 and :189", EX_TEMPFAIL)


def remove_tree(path: Path) -> None:
    """Remove a directory of this account's own, never following a link."""
    for root, dirs, files in os.walk(path, topdown=False, followlinks=False):
        for entry in files + dirs:
            full = os.path.join(root, entry)
            if os.path.islink(full) or not os.path.isdir(full):
                os.unlink(full)
            else:
                os.rmdir(full)
    os.rmdir(path)


def stale_runs(base: Path) -> list[Path]:
    """Remove the run directories of this account's runs that ended without their cleanup (killed with SIGKILL, the
    host stopped): those whose pid file names no live process. Nothing in them is kept: a configuration, an X cookie."""
    removed = []
    for path in base.glob("dokulab-browser-*"):
        try:
            if os.lstat(path).st_uid != os.getuid() or not path.is_dir() or path.is_symlink():
                continue
            words = (path / "pid").read_text().split()
            if len(words) == 2 and all(w.isdigit() for w in words) and running(int(words[0]), int(words[1])):
                continue
            if len(words) == 1 and words[0].isdigit() and Path(f"/proc/{words[0]}").exists():
                continue  # a run started before #1066's second round wrote its pid alone
        except FileNotFoundError:
            if time.time() - os.lstat(path).st_mtime < 3600:
                continue  # just created: its pid file comes next
        except OSError:
            continue
        remove_tree(path)
        removed.append(path)
    return removed


def scratch_base(config: dict) -> Path:
    user = account()
    return Path(config["scratch"]) / user.pw_name / f"claude-{user.pw_uid}"


def run_directories(config: dict) -> tuple[Path, Path]:
    """A private directory for this run (removed at its end) and where the server writes what an agent asked for
    (screenshots, downloads: kept): the account's scratch folder, as before; without it, fresh private folders, never
    a name another account could have prepared."""
    base = scratch_base(config)
    try:
        base.mkdir(parents=True, exist_ok=True)
        stale_runs(base)
        run = Path(tempfile.mkdtemp(prefix="dokulab-browser-", dir=base))
        output = base / "playwright-mcp"
        output.mkdir(mode=0o700, exist_ok=True)
        return run, output
    except OSError:
        return Path(tempfile.mkdtemp(prefix="dokulab-browser-")), Path(tempfile.mkdtemp(prefix="playwright-mcp."))


def binaries(config: dict) -> dict[str, Path]:
    """The installed Chromium and its headless shell (one build each, as agent_compute installs them)."""
    found = {}
    for key, pattern in BINARIES.items():
        matches = sorted(Path(config["browsers"]).glob(pattern))
        if len(matches) != 1:
            raise Refused(f"{config['browsers']}: {len(matches)} builds match {pattern}, expected one", EX_CONFIG)
        found[key] = matches[0]
    return found


def mcp_config(config: dict, profile: dict | None, headed: bool) -> dict:
    """The MCP server's configuration for one run: Chromium through the launcher. Ephemeral: the profile in memory. A
    profile: its directory and its origins."""
    launch = {"headless": not headed, "chromiumSandbox": True, "executablePath": config["launcher"]}
    browser = {"browserName": "chromium", "isolated": profile is None, "launchOptions": launch}
    result = {"browser": browser, "timeouts": {"idle": int(config["idle_minutes"]) * 60000}}
    if profile is not None:
        browser["userDataDir"] = str(profile["chromium"])
        result["network"] = {"allowedOrigins": list(profile["origins"])}
    return result


def binary_for(profile: dict | None, headed: bool) -> str:
    """Playwright's own choice, kept: the headless shell for an ephemeral headless browser, Chromium otherwise (a
    profile is read by the sign-in's headed Chromium too)."""
    return "headless-shell" if profile is None and not headed else "chromium"


def start_url(origins: list[str]) -> str:
    """Where the sign-in browser opens: the first declared origin without a wildcard port."""
    return next((origin + "/" for origin in origins if not origin.endswith(":*")), "about:blank")


def free_port(ports: list[int]) -> int:
    for port in range(int(ports[0]), int(ports[1]) + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise Refused(f"no free loopback port between {ports[0]} and {ports[1]}", EX_TEMPFAIL)


def base_env(config: dict, run: Path, binary: str) -> dict:
    env = {key: os.environ[key] for key in PASSED if key in os.environ}
    env.update(PLAYWRIGHT_BROWSERS_PATH=config["browsers"], DOKULAB_BROWSER_RUN=str(run), DOKULAB_BROWSER_BINARY=binary)
    return env


class Run:
    """What one run started, stopped in reverse order whatever ends it: its server ending, a signal, its agent gone."""

    def __init__(self, config: dict):
        self.config = config
        # The agent: its death sends SIGTERM (the handler unwinds into stop), and a changed parent pid (it died before
        # the parent-death signal was set, or the signal was lost) ends the watch.
        self.parent = os.getppid()
        prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
        prctl(PR_SET_CHILD_SUBREAPER, 1)
        self.dir, self.output = run_directories(config)
        (self.dir / "pid").write_text(f"{os.getpid()} {start_time(os.getpid())}\n")
        self.children: list[subprocess.Popen] = []
        self.display: list[subprocess.Popen] = []  # Xvfb: stopped last, after the browser it shows has closed
        self.ending: dict[int, float] = {}
        if os.getppid() != self.parent:
            raise SystemExit(128 + signal.SIGTERM)

    def start(self, argv: list[str], **kwargs) -> subprocess.Popen:
        process = child(argv, **kwargs)
        self.children.append(process)
        return process

    def limit_memory(self, tree: dict[int, int]) -> None:
        """Each browser of the run whose processes hold more than watch_mib of their own: ended in order (SIGTERM, then
        SIGKILL after five seconds), and the next browser call told why."""
        limit = int(self.config["watch_mib"]) * 1024 * 1024
        for root in browser_roots(self.config, descendants(os.getpid(), tree=tree)):
            if root in self.ending:
                if time.monotonic() > self.ending[root]:
                    signal_all([root, *descendants(root, tree=tree)], signal.SIGKILL)
                continue
            used = own_memory([root, *descendants(root, tree=tree)])
            if used > limit:
                message = (f"the browser was ended at {used // 1048576} MiB of its own memory (the limit is "
                           f"{self.config['watch_mib']} MiB): open fewer or lighter pages; the next call starts a new one")
                (self.dir / "ended").write_text(message + "\n")
                print(f"dokulab-browser: {message}", file=sys.stderr, flush=True)
                self.ending[root] = time.monotonic() + 5
                signal_all([root], signal.SIGTERM)

    def watch(self, process: subprocess.Popen, until: float | None = None) -> None:
        """While `process` runs (and until the deadline), every two seconds: the agent still there, every descendant's
        score raised again (Chromium lowers some, and each new tab's process starts at Chromium's 300), the browsers'
        memory, orphans collected."""
        while process.poll() is None and (until is None or time.monotonic() < until):
            if os.getppid() != self.parent:
                print("dokulab-browser: the agent ended; stopping its browser", file=sys.stderr, flush=True)
                raise SystemExit(128 + signal.SIGTERM)
            tree = parents()
            raise_scores(descendants(os.getpid(), tree=tree))
            self.limit_memory(tree)
            reap_orphans({c.pid for c in self.children + self.display})
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                pass

    def stop(self) -> None:
        """Bounded (about 18.5 seconds at most: 10 for the server, 5 for the browser, 3 for the display) and not
        interrupted by further signals: a second SIGTERM must not cut the
        browser's own close short (its last cookies), nor leave processes behind."""
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        signal_all([p.pid for p in reversed(self.children) if p.poll() is None], signal.SIGTERM)
        deadline = time.monotonic() + 10
        for process in reversed(self.children):
            try:
                process.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        # What is left (Chromium closing after its server ended, or one that hangs): this run's descendants only, the
        # display excepted, given five seconds to close (its cookies written), then killed.
        shown = {p.pid for p in self.display}

        def rest() -> list[int]:
            return [pid for pid in descendants(os.getpid()) if pid not in shown]
        signal_all(rest(), signal.SIGTERM)
        deadline = time.monotonic() + 5
        while rest() and time.monotonic() < deadline:
            reap_orphans(shown)
            time.sleep(0.2)
        signal_all(rest(), signal.SIGKILL)
        time.sleep(0.2)
        reap_orphans(shown)
        # Then the display, once nothing draws on it any more.
        signal_all([p.pid for p in self.display if p.poll() is None], signal.SIGTERM)
        for process in self.display:
            try:
                process.wait(3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        signal_all(descendants(os.getpid()), signal.SIGKILL)
        time.sleep(0.1)
        reap_orphans(set())
        remove_tree(self.dir)


def stop_on_signals() -> None:
    """SIGTERM, SIGINT, SIGHUP unwind through the callers' `finally`, which stop what the run started."""
    def handler(signum, frame):
        raise SystemExit(128 + signum)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, handler)


def run_mcp(config: dict, profile_arg: str | None, headed: bool) -> int:
    profile = read_profile(profile_arg) if profile_arg else None
    release_orphans(config, profile)
    if profile:
        # Playwright's server reads Chromium's SingletonLock before the launcher runs: one left by a dead browser (its
        # pid perhaps reused since) would refuse the profile. Removed while the profile's lock is free, nothing else:
        # a process left naming the profile is the launcher's to end (it holds the lock then; a launcher of another
        # session starting meanwhile waits a moment for it). When the lock is held, the browser call says so.
        try:
            with ProfileLock(profile["path"]):
                clear_singletons(profile)
        except Refused:
            pass
    stop_on_signals()
    run = Run(config)
    try:
        env = base_env(config, run.dir, binary_for(profile, headed))
        if headed:
            xvfb, display, xauthority = start_display(config, run.dir)
            run.display.append(xvfb)
            env.update(DISPLAY=display, XAUTHORITY=str(xauthority))
        settings = run.dir / "mcp.json"
        settings.write_text(json.dumps(mcp_config(config, profile, headed)))
        server = run.start([config["node"], config["mcp_cli"], "--config", str(settings), "--output-dir", str(run.output)], env=env)
        run.watch(server)
        return server.wait()
    finally:
        run.stop()


def run_signin(config: dict, name: str, minutes: int) -> int:
    allowed = signin_accounts()
    if account().pw_name not in allowed:
        raise Refused(f"no sign-in for {account().pw_name}: a person's or a service's sign-in lives only in the accounts "
                      f"{', '.join(allowed) or '(none)'} of {SYSTEM_CONFIG} (its sessions are not isolated from each other); "
                      "a worker's profile holds test accounts of applications under development, typed by the agent", EX_NOPERM)
    profile = read_profile(name)
    check_scope(config)
    release_orphans(config, profile)
    # A look first, so a busy profile or a full house is said before anything starts (the launcher decides).
    if not ProfileLock(profile["path"]).free():
        raise Refused(f"profile {name} is open in another browser (pid {ProfileLock(profile['path']).holder()}): close it "
                      "first (browser_close in that session, or end the session)", EX_TEMPFAIL)
    if all(not ProfileLock(slots_dir(), str(n)).free() for n in range(int(config["per_account"]))):
        raise Refused(f"{account().pw_name} has {config['per_account']} browsers running already (dokulab-browser status)", EX_TEMPFAIL)
    stop_on_signals()
    run = Run(config)
    try:
        xvfb, display, xauthority = start_display(config, run.dir)
        run.display.append(xvfb)
        env = base_env(config, run.dir, "chromium")
        env.update(DISPLAY=display, XAUTHORITY=str(xauthority), DOKULAB_PLAYWRIGHT=config["playwright"],
                   DOKULAB_LAUNCHER=config["launcher"], DOKULAB_PROFILE_DIR=str(profile["chromium"]),
                   DOKULAB_START_URL=start_url(profile["origins"]))
        script = run.dir / "signin.js"
        script.write_text(SIGNIN_JS)
        browser = run.start([config["node"], str(script)], env=env, stdin=subprocess.PIPE)
        password = "".join(secrets.choice(VNC_ALPHABET) for _ in range(8))
        secret = run.dir / "vnc-password"
        fd = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, (password + "\n").encode())
        os.close(fd)
        port = free_port(config["vnc_ports"])
        seconds = minutes * 60
        # One viewer, then x11vnc ends (-once); none within the time: it ends (-timeout). Loopback only, no
        # remote control, no commands, the password file read and removed at start (rm:).
        viewer = run.start([config["x11vnc"], "-display", display, "-auth", str(xauthority), "-localhost", "-noipv6",
                            "-rfbport", str(port), "-passwdfile", f"rm:{secret}", "-once", "-timeout", str(seconds),
                            "-norc", "-nolookup", "-noremote", "-nocmds", "-quiet", "-nossl", "-nobell"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"Sign-in to profile {name} of {account().pw_name}, open for {minutes} minutes or one viewer:\n"
              f"  1. on your computer: ssh -N -L 5901:127.0.0.1:{port} {config['ssh_target']}\n"
              f"  2. open vnc://127.0.0.1:5901 (any VNC viewer), password {password} (once)\n"
              f"  3. sign in, then close the viewer: the sign-in stays in the profile, the browser and VNC end",
              flush=True)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and browser.poll() is None and viewer.poll() is None:
            run.watch(viewer, until=min(deadline, time.monotonic() + 2))
        ended = ("the browser ended" if browser.poll() is not None else
                 "the viewer left" if viewer.poll() is not None else f"{minutes} minutes passed")
        if browser.poll() is None:
            browser.stdin.close()
            try:
                browser.wait(15)
            except subprocess.TimeoutExpired:
                pass
        print(f"dokulab-browser: sign-in to {name} ended: {ended}; the profile is kept", flush=True)
        return 0
    finally:
        run.stop()


# --- the launcher: Playwright's executablePath -----------------------------------------------------------------------

def profile_of(argv: list[str]) -> dict | None:
    """The account's profile whose Chromium directory Playwright passes (--user-data-dir), or None (an ephemeral
    browser's temporary directory)."""
    value = next((word.split("=", 1)[1] for word in argv if word.startswith("--user-data-dir=")), None)
    if value is None:
        return None
    path = Path(value).resolve()
    root = (state_root() / "profiles").resolve()
    if path.name == "chromium" and path.parent.parent == root:
        return read_profile(path.parent.name)
    return None


def run_launcher(argv: list[str]) -> int:
    """Become Chromium with Playwright's arguments, holding a slot (and the profile's lock) for as long as it runs."""
    config = load_config()
    check_scope(config)
    run = os.environ.get("DOKULAB_BROWSER_RUN")
    if run and os.path.isfile(os.path.join(run, "ended")):
        notice = Path(run, "ended")
        message = notice.read_text().strip()
        notice.unlink()
        raise Refused(message, EX_TEMPFAIL)
    held = []
    profile = profile_of(argv)
    release_orphans(config, profile)
    if profile:
        held.append(take_profile(profile))
        clear_stale(profile)
    held.append(take_slot(config))
    owner = run_identity()
    for lock in held:
        lock.record(owner)
    which = os.environ.get("DOKULAB_BROWSER_BINARY", "")
    real = binaries(config)[which if which in BINARIES else "chromium"]
    for lock in held:
        os.set_inheritable(lock.fd, True)
    # Chromium dies with its Playwright (SIGTERM: it closes, its cookies written) and is the kernel's first choice.
    prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    oom_first()
    os.execv(real, [str(real), *argv])
    return 1  # not reached


# --- commands -------------------------------------------------------------------------------------------------------

def words(args: argparse.Namespace) -> list[str]:
    if args.command == "mcp":
        return ["mcp"] + (["--profile", args.profile] if args.profile else []) + (["--headed"] if args.headed else [])
    return ["signin", args.name, "--minutes", str(args.minutes)]


def user_manager(environ: dict, uid: int, exists=os.path.exists) -> bool:
    """A user manager of this account to ask for a scope: its runtime directory's bus, and not inside one already."""
    runtime = environ.get("XDG_RUNTIME_DIR", "")
    return (runtime == f"/run/user/{uid}" and exists(f"{runtime}/bus")
            and environ.get("DOKULAB_BROWSER_IN_SCOPE") != "1" and environ.get("DOKULAB_BROWSER_NO_SCOPE") != "1")


def user_scope(config: dict, checked: list[str], suffix: str) -> list[str]:
    """The run in a user scope of the browsers' slice, with its own limits (systemd-run --user: no privilege). A kill
    at its MemoryMax ends this scope (OOMPolicy=stop): the browser and nothing else."""
    argv = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit=dokulab-browser-{suffix}",
            f"--slice={config['slice']}"]
    for key, value in config["scope"].items():
        argv += ["-p", f"{key}={value}"]
    return argv + ["-p", "OOMPolicy=stop", "--", "/usr/bin/python3", "-I", config["wrapper"], *checked]


def check_minutes(config: dict, minutes: int) -> int:
    limits = config["signin_minutes"]
    if not 1 <= minutes <= int(limits["max"]):
        raise Refused(f"--minutes is 1 to {limits['max']}")
    return minutes


def profile_names() -> list[str]:
    root = state_root() / "profiles"
    return sorted(p.name for p in root.iterdir() if NAME.fullmatch(p.name)) if root.is_dir() else []


def status(config: dict) -> int:
    user = account()
    names = profile_names()
    print(f"profiles of {user.pw_name}: {len(names)}")
    for name in names:
        try:
            profile = read_profile(name)
        except Refused as error:
            print(f"  {name}: unreadable ({error})")
            continue
        lock = ProfileLock(profile["path"])
        state = "free" if lock.free() else f"open (pid {lock.holder()}{left_note(lock.file)})"
        print(f"  {name}: {state}; origins {' '.join(profile['origins'])}")
    held = [ProfileLock(slots_dir(), str(n)) for n in range(int(config["per_account"]))]
    busy = [slot for slot in held if not slot.free()]
    print(f"browsers of {user.pw_name} running: {len(busy)} of {len(held)}"
          + "".join(f"\n  pid {slot.holder()}{left_note(slot.file)}" for slot in busy))
    return 0


def left_note(path: Path) -> str:
    return ", its run ended: dokulab-browser clean ends it" if orphan(path) else ""


def clean(config: dict) -> int:
    base = scratch_base(config)
    removed = stale_runs(base) if base.is_dir() else []
    print(f"run directories of ended runs removed: {len(removed)}")
    ended = release_orphans(config)
    print(f"browsers left by ended runs: {len(ended)}" + "".join(f"\n  {line}" for line in ended))
    root = state_root() / "profiles"
    for path in sorted(root.glob(".new-*")) if root.is_dir() else []:
        if not path.is_symlink() and path.is_dir() and time.time() - path.stat().st_mtime > 600:
            remove_tree(path)
            print(f"  {path.name}: an interrupted profile creation, removed")
    for name in profile_names():
        try:
            profile = read_profile(name)
            cleared = release_orphans(None, profile)
            with ProfileLock(profile["path"]):
                cleared += clear_stale(profile)
        except Refused as error:
            print(f"  {name}: {error}")
            continue
        print(f"  {name}: " + (", ".join(cleared) if cleared else "nothing stale"))
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="dokulab-browser", description=__doc__.split("\n\n")[0])
    commands = top.add_subparsers(dest="command", required=True)
    mcp = commands.add_parser("mcp")
    mcp.add_argument("--profile")
    mcp.add_argument("--headed", action="store_true")
    signin = commands.add_parser("signin")
    signin.add_argument("name")
    signin.add_argument("--minutes", type=int)
    profile = commands.add_parser("profile")
    actions = profile.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("name")
    create.add_argument("--origin", action="append", default=[])
    actions.add_parser("list")
    remove = actions.add_parser("remove")
    remove.add_argument("name")
    commands.add_parser("status")
    commands.add_parser("clean")
    return top


def main(argv: list[str] | None = None) -> int:
    if argv is None and os.path.basename(sys.argv[0]) == LAUNCHER:
        try:
            return run_launcher(sys.argv[1:])
        except Refused as error:
            print(f"dokulab-browser: {error}", file=sys.stderr)
            return error.code
    args = parser().parse_args(argv)
    try:
        if args.command == "profile":
            if args.action == "create":
                print(create_profile(profile_name(args.name), args.origin))
            elif args.action == "remove":
                remove_profile(profile_name(args.name))
            else:
                for name in profile_names():
                    print(name)
            return 0
        config = load_config()
        if args.command == "status":
            return status(config)
        if args.command == "clean":
            return clean(config)
        if args.command == "signin":
            args.minutes = check_minutes(config, args.minutes or int(config["signin_minutes"]["default"]))
            read_profile(profile_name(args.name))
        elif args.profile:
            read_profile(profile_name(args.profile))
        if user_manager(dict(os.environ), os.getuid()):
            os.environ["DOKULAB_BROWSER_IN_SCOPE"] = "1"
            argv = user_scope(config, words(args), os.urandom(4).hex())
            os.execvp(argv[0], argv)
        if args.command == "mcp":
            return run_mcp(config, args.profile, args.headed)
        return run_signin(config, args.name, args.minutes)
    except Refused as error:
        print(f"dokulab-browser: {error}", file=sys.stderr)
        return error.code


if __name__ == "__main__":
    sys.exit(main())
