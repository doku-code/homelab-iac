#!/usr/bin/python3 -I
"""dokulab-browser: the agents' browsers on agent-compute-01 (#1066, docs/guides/agent-compute.md "Browser").

Managed by homelab-iac (ansible/roles/agent_compute, tasks/browser.yml). Runs as the account that calls it; standard
library only. A small wrapper over the pinned Playwright MCP server and its Chromium (agent_compute's, by path):

  dokulab-browser mcp [--profile NAME] [--headed]   the browser server a Claude Code session starts (MCP on stdio)
  dokulab-browser signin NAME [--minutes N]          a person signs in to a profile: headed, VNC on loopback only
  dokulab-browser profile create NAME --origin URL…  a persistent profile of this account, for one project
  dokulab-browser profile list | remove NAME
  dokulab-browser status | clean

Without --profile the browser is ephemeral (its profile in memory, as before #1066): for tests, and for any page an
agent does not trust. A profile is the account's own (~/.local/state/dokulab-browser/profiles/NAME, 0700), opened by
one browser at a time (flock: the kernel lets go when its holder dies, so a crash never blocks the next start), and
asks only for the origins declared when it was created (Playwright's allowedOrigins: a guard against pointing a
signed-in profile at the wrong page, not a security boundary; untrusted pages get the ephemeral browser).

What the kernel ends first when memory runs out (#1066, without any privilege): every process of a browser run (the
server, Chromium and every process Chromium starts) has oom_score_adj raised to 800, an account's right; Chromium lowers
some of its own (the browser and its zygotes to 0), so the run raises them again every two seconds. The agent stays at
its own score, and its scope continues after such a kill (scripts/agent-worker.sh starts it with OOMPolicy=continue).
An account with a user manager (the lead's) runs each browser in a user scope of dokulabbrowsers.slice, with its own
hard memory limit (systemd-run --user, no privilege). A small number of browsers per account at once (slots, flock),
one per profile. The run is its descendants' subreaper: when it ends, however its server ended, it stops every process
it started, Chromium's included; its own children die with it (parent-death signal) when it is killed.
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

CONFIG_PATH = os.environ.get("DOKULAB_BROWSER_CONFIG", "/etc/dokulab/browser.json")
NAME = re.compile(r"[a-z][a-z0-9-]{0,30}[a-z0-9]")
ORIGIN = re.compile(r"https?://(?:[a-z0-9-]+\.)*[a-z0-9-]+(?::(?:[0-9]{1,5}|\*))?")
EX_USAGE, EX_TEMPFAIL, EX_NOPERM, EX_CONFIG = 64, 75, 77, 78
CHROMIUM_LOCKS = ("SingletonLock", "SingletonSocket", "SingletonCookie")
PR_SET_PDEATHSIG, PR_SET_CHILD_SUBREAPER = 1, 36
OOM_SCORE_ADJ = 800
# VNC's own password scheme reads 8 characters: the one-time password of a sign-in has exactly that many, from an
# alphabet without look-alikes. It guards a loopback port behind SSH for one connection and a few minutes.
VNC_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# The sign-in browser: Playwright's own launch (the same switches as the MCP server's, so the profile's cookies stay
# readable by both), headed, sandbox on, until the person closes the window or the wrapper closes its input.
SIGNIN_JS = r"""
const { chromium } = require(process.env.DOKULAB_PLAYWRIGHT);
(async () => {
  const context = await chromium.launchPersistentContext(process.env.DOKULAB_PROFILE_DIR, {
    headless: false, channel: 'chromium', chromiumSandbox: true, viewport: null });
  let closing = false;
  const close = async () => { if (!closing) { closing = true; await context.close().catch(() => {}); } process.exit(0); };
  context.on('close', () => process.exit(0));
  process.stdin.on('end', close);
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

def load_config(path: str = CONFIG_PATH) -> dict:
    try:
        config = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"cannot read {path}: {error}", EX_CONFIG) from error
    for key in ("node", "mcp_cli", "playwright", "browsers", "wrapper", "slice", "scope", "per_account", "scratch",
                "idle_minutes", "xvfb", "xauth", "x11vnc", "screen", "signin_minutes", "vnc_ports", "ssh_target"):
        if key not in config:
            raise Refused(f"{path}: no {key}", EX_CONFIG)
    return config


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


def profile_path(name: str) -> Path:
    return state_root() / "profiles" / profile_name(name)


def read_profile(name: str) -> dict:
    path = profile_path(name)
    if not path.exists():
        raise Refused(f"no profile {name} for {account().pw_name}: dokulab-browser profile create {name} --origin https://…")
    private_dir(path)
    try:
        declared = json.loads((path / "profile.json").read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"profile {name}: cannot read profile.json ({error})", EX_CONFIG) from error
    origins = declared.get("origins")
    if not isinstance(origins, list) or not origins or not all(isinstance(o, str) and ORIGIN.fullmatch(o) for o in origins):
        raise Refused(f"profile {name}: profile.json declares no valid origins", EX_CONFIG)
    return {"name": name, "path": path, "chromium": path / "chromium", "origins": origins}


def create_profile(name: str, origins: list[str]) -> Path:
    bad = [o for o in origins if not ORIGIN.fullmatch(o)]
    if not origins or bad:
        raise Refused(f"each --origin is scheme://host[:port], lower case, no path (refused: {bad or 'none given'})")
    private_dir(state_root() / "profiles")
    path = profile_path(name)
    if path.exists():
        raise Refused(f"profile {name} exists already (dokulab-browser profile remove {name} first)")
    private_dir(path)
    private_dir(path / "chromium")
    # Chromium's "continue where you left off": it then keeps session cookies (most sign-ins) across restarts, which
    # it otherwise drops when the browser closes. Written once, before the first start; Chromium owns the file after.
    private_dir(path / "chromium" / "Default")
    preferences = os.open(path / "chromium" / "Default" / "Preferences", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(preferences, "w") as out:
        json.dump({"session": {"restore_on_startup": 1}}, out)
    target = path / "profile.json"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump({"origins": list(dict.fromkeys(origins)), "created": int(time.time())}, out)
    return path


def remove_profile(name: str) -> None:
    profile = read_profile(name)
    with ProfileLock(profile["path"]):
        remove_tree(profile["path"])


class ProfileLock:
    """One browser at a time per profile: an exclusive flock on profile/lock, never waited for. The kernel releases it
    when the holder ends, however it ends; the holder's pid in the file only names it in the refusal."""

    def __init__(self, path: Path, file: str = "lock"):
        self.file = path / file
        self.fd = -1

    def holder(self) -> str:
        try:
            return self.file.read_text().split()[0]
        except (OSError, IndexError):
            return "?"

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
                          "time; it is free again when that one ends", EX_TEMPFAIL) from None
        os.ftruncate(self.fd, 0)
        os.write(self.fd, f"{os.getpid()} {int(time.time())}\n".encode())
        return self

    def __exit__(self, *exc):
        if self.fd >= 0:
            os.ftruncate(self.fd, 0)
            os.close(self.fd)
            self.fd = -1

    def free(self) -> bool:
        fd = os.open(self.file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return True
        except BlockingIOError:
            return False
        finally:
            os.close(fd)


def take_slot(config: dict) -> ProfileLock:
    """One of the account's per_account browser slots (state/slots/<n>, the same flock), or a refusal."""
    slots = private_dir(state_root() / "slots")
    count = int(config["per_account"])
    for number in range(count):
        try:
            return ProfileLock(slots, str(number)).__enter__()
        except Refused:
            continue
    raise Refused(f"{account().pw_name} has {count} browsers running already (dokulab-browser status): close one, or "
                  "wait for one to stop after its idle time", EX_TEMPFAIL)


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
    leftovers = processes_of(os.getuid(), f"--user-data-dir={profile['chromium']}")
    for pid in leftovers:
        try:
            os.kill(pid, signal.SIGKILL)
            cleared.append(f"process {pid}")
        except ProcessLookupError:
            pass
    for name in CHROMIUM_LOCKS:
        path = profile["chromium"] / name
        if os.path.lexists(path):
            os.unlink(path)
            cleared.append(name)
    return cleared


# --- processes, the display --------------------------------------------------------------------------------------

def prctl(option: int, value: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), f"prctl {option}")


def child_setup() -> None:
    """In each child before it runs: it dies with this process, and the kernel picks it before the agent."""
    prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    with open("/proc/self/oom_score_adj", "w") as handle:
        handle.write(str(OOM_SCORE_ADJ))


def child(argv: list[str], **kwargs) -> subprocess.Popen:
    return subprocess.Popen(argv, preexec_fn=child_setup, **kwargs)


def descendants(root: int, proc: Path = Path("/proc")) -> list[int]:
    """Every live descendant of `root` (by the parent pid in /proc/<pid>/stat). As the subreaper of its run, the
    wrapper's descendants stay its descendants when an intermediate process ends."""
    parents = {}
    for entry in proc.iterdir():
        if entry.name.isdigit():
            try:
                parents[int(entry.name)] = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
    found, frontier = set(), {root}
    while frontier:
        frontier = {pid for pid, parent in parents.items() if parent in frontier} - found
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


def start_display(config: dict, run: Path) -> tuple[subprocess.Popen, str, Path]:
    """Xvfb on the first free display from :90, with a cookie of its own (MIT-MAGIC-COOKIE-1 in the run's private
    directory): no TCP listener, and no other account can draw on it or read it."""
    xauthority = run / "Xauthority"
    xauthority.touch(0o600)
    cookie = os.urandom(16).hex()
    sockets, locks = config.get("x_sockets", "/tmp/.X11-unix"), config.get("x_locks", "/tmp")  # the tests' own
    for number in range(90, 190):
        if os.path.exists(f"{sockets}/X{number}") or os.path.exists(f"{locks}/.X{number}-lock"):
            continue
        display = f":{number}"
        subprocess.run([config["xauth"], "-q", "-f", str(xauthority), "add", display, ".", cookie], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
            pid = (path / "pid").read_text().strip()
            if pid.isdigit() and Path(f"/proc/{pid}").exists():
                continue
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


def mcp_config(config: dict, profile: dict | None, headed: bool) -> dict:
    """The MCP server's configuration for one run. Ephemeral: the profile in memory, Playwright's headless shell. A
    profile: its directory, the full Chromium (the sign-in's own build, so both read the same cookies), its origins."""
    launch = {"headless": not headed, "chromiumSandbox": True}
    browser = {"browserName": "chromium", "isolated": profile is None, "launchOptions": launch}
    result = {"browser": browser, "timeouts": {"idle": int(config["idle_minutes"]) * 60000}}
    if profile is not None:
        browser["userDataDir"] = str(profile["chromium"])
        launch["channel"] = "chromium"
        result["network"] = {"allowedOrigins": list(profile["origins"])}
    if headed:
        launch["channel"] = "chromium"
    return result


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


class Run:
    """What one scoped run started, stopped in reverse order whatever ends it."""

    def __init__(self, config: dict):
        self.config = config
        self.dir, self.output = run_directories(config)
        (self.dir / "pid").write_text(f"{os.getpid()}\n")
        self.children: list[subprocess.Popen] = []
        prctl(PR_SET_CHILD_SUBREAPER, 1)

    def start(self, argv: list[str], **kwargs) -> subprocess.Popen:
        process = child(argv, **kwargs)
        self.children.append(process)
        return process

    def watch(self, process: subprocess.Popen, until: float | None = None) -> None:
        """While `process` runs (and until the deadline): every two seconds, the scores of every descendant raised
        again (Chromium lowers some, and each new tab's process starts at Chromium's 300), orphans collected."""
        while process.poll() is None and (until is None or time.monotonic() < until):
            raise_scores(descendants(os.getpid()))
            reap_orphans({c.pid for c in self.children})
            try:
                process.wait(2)
            except subprocess.TimeoutExpired:
                pass

    def stop(self) -> None:
        for process in reversed(self.children):
            if process.poll() is None:
                process.terminate()
        deadline = time.monotonic() + 10
        for process in reversed(self.children):
            try:
                process.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        # What is left (Chromium's processes when the server ended without closing it): this run's descendants only.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            left = descendants(os.getpid())
            for pid in left:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
            if not left:
                break
            time.sleep(1)
            reap_orphans(set())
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
    lock = ProfileLock(profile["path"]).__enter__() if profile else None
    slot = take_slot(config)
    run = Run(config)
    stop_on_signals()
    try:
        if profile:
            for cleared in clear_stale(profile):
                print(f"dokulab-browser: cleared {cleared} of profile {profile['name']}", file=sys.stderr)
        env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "LANG") if key in os.environ}
        env["PLAYWRIGHT_BROWSERS_PATH"] = config["browsers"]
        if headed:
            xvfb, display, xauthority = start_display(config, run.dir)
            run.children.append(xvfb)
            env.update(DISPLAY=display, XAUTHORITY=str(xauthority))
        settings = run.dir / "mcp.json"
        settings.write_text(json.dumps(mcp_config(config, profile, headed)))
        server = run.start([config["node"], config["mcp_cli"], "--config", str(settings), "--output-dir", str(run.output)], env=env)
        run.watch(server)
        return server.wait()
    finally:
        run.stop()
        slot.__exit__()
        if lock:
            lock.__exit__()


def run_signin(config: dict, name: str, minutes: int) -> int:
    profile = read_profile(name)
    with ProfileLock(profile["path"]), take_slot(config):
        run = Run(config)
        stop_on_signals()
        try:
            clear_stale(profile)
            xvfb, display, xauthority = start_display(config, run.dir)
            run.children.append(xvfb)
            env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "LANG") if key in os.environ}
            env.update(PLAYWRIGHT_BROWSERS_PATH=config["browsers"], DISPLAY=display, XAUTHORITY=str(xauthority),
                       DOKULAB_PLAYWRIGHT=config["playwright"], DOKULAB_PROFILE_DIR=str(profile["chromium"]),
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


def status(config: dict) -> int:
    user = account()
    root = state_root() / "profiles"
    names = sorted(p.name for p in root.iterdir()) if root.is_dir() else []
    print(f"profiles of {user.pw_name}: {len(names)}")
    for name in names:
        try:
            profile = read_profile(name)
        except Refused as error:
            print(f"  {name}: unreadable ({error})")
            continue
        lock = ProfileLock(profile["path"])
        state = "free" if lock.free() else f"open (pid {lock.holder()})"
        print(f"  {name}: {state}; origins {' '.join(profile['origins'])}")
    slots = private_dir(state_root() / "slots")
    held = [ProfileLock(slots, str(n)) for n in range(int(config["per_account"]))]
    running = [slot.holder() for slot in held if not slot.free()]
    print(f"browsers of {user.pw_name} running: {len(running)} of {len(held)}" + "".join(f"\n  pid {pid}" for pid in running))
    return 0


def clean(config: dict) -> int:
    base = scratch_base(config)
    removed = stale_runs(base) if base.is_dir() else []
    print(f"run directories of ended runs removed: {len(removed)}")
    root = state_root() / "profiles"
    for path in sorted(root.iterdir()) if root.is_dir() else []:
        try:
            profile = read_profile(path.name)
            with ProfileLock(profile["path"]):
                cleared = clear_stale(profile)
        except Refused as error:
            print(f"  {path.name}: {error}")
            continue
        print(f"  {path.name}: " + (", ".join(cleared) if cleared else "nothing stale"))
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
    args = parser().parse_args(argv)
    try:
        if args.command == "profile":
            if args.action == "create":
                print(create_profile(profile_name(args.name), args.origin))
            elif args.action == "remove":
                remove_profile(profile_name(args.name))
            else:
                root = state_root() / "profiles"
                for path in sorted(root.iterdir()) if root.is_dir() else []:
                    print(path.name)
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
