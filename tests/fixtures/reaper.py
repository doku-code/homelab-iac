"""Every process a test starts ends with the test (TASK-122), as tests/fixtures/scratch.py does for its files.

On 2026-12-07, 25 processes of interrupted tests/merge-gate.py runs were still alive two hours later: the integration
killed on purpose (check_integration_killed) leaves a stub unit and its output pipeline, which only the next
integration ends; when a run failed or stopped in between, nothing did, outside a systemd unit. A signal or a timeout
reaches the direct child only (`subprocess.run(timeout=)`, `timeout(1)`), and a child that starts its own session
leaves every process group the test knows.

`reaper.install()` at the top of a test marks the run: the variable TEST_PROCESS_MARK (inherited by every child that
gets the test's environment) and, per `scope()`, the scope's directories. When a scope ends (success, a failed
assertion, a timeout) and when the process that installed it exits or is stopped by SIGTERM or SIGHUP, every process
of the same account that carries the mark, or whose working directory or one of whose open files lies below a
directory of the scope, or that is in a process group the scope adopted, gets TERM, then KILL after `GRACE` seconds,
and is waited for. The directory is what finds a child that a test started with an environment of its own (a stub
systemd unit's fixed environment, a grandchild in a new session); the mark finds one that left the directory.

- `run(argv, timeout=..., **kw)`: subprocess.run in a session of its own; on timeout the whole run (its group and
  whatever carries its own mark) is ended before TimeoutExpired is raised, which is what `timeout=` alone never does.
- `popen(argv, **kw)`: subprocess.Popen in a session of its own, its group adopted by the current scope.
- What a session of its own costs: a signal to the test's process group (merge-gate.sh stopping a step with
  `kill -TERM -- -pgid`, then KILL after its 10 s grace; `timeout(1)`; Ctrl-C) no longer reaches these children. They
  end through the test's own handler (bounded: see finish() in install()) or, in the gate, the unit's control group;
  a test killed with SIGKILL leaves them.
- install() must run before the first child is started (reaper.run and reaper.popen call it if it has not), and
  before the run can be stopped: a TERM that arrives earlier finds no handler. Call scratch.install() first, then
  reaper.install() (reaper.run and reaper.popen call it on first use, which is after): the handler set last runs
  first, so the processes end before the files are removed. The other order also ends both, but a child still running
  can recreate a file after the removal (tests/tempdirs.py check_install_order runs both).
- `scope(*directories)`: a context manager; a case that leaves a process alive on purpose (an integration killed
  without its cleanup) adopts it (`adopt(pid)`: its process group, or the pid alone) and the scope takes it at the end.
- SIGKILL of the test itself leaves its processes: nothing runs then. The mark (and the run's directory, if it still
  exists) still identifies them for a person or scripts/lead-cleanup.sh.
"""
from __future__ import annotations

import atexit
import contextlib
import itertools
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MARK = "TEST_PROCESS_MARK"
GRACE = 2.0  # TERM, then KILL after this
KILL_WAIT = 1.0  # after the first KILL, how long reap() goes on before it reports what is left
_run: str | None = None
_owner: int | None = None
_counter = itertools.count(1)
_scopes: list["Scope"] = []


def _mine(pid: int) -> bool:
    try:
        return os.stat(f"/proc/{pid}").st_uid == os.getuid()
    except OSError:
        return False


def _environ_mark(pid: int) -> str | None:
    try:
        data = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    for entry in data.split(b"\0"):
        if entry.startswith(MARK.encode() + b"="):
            return entry[len(MARK) + 1:].decode(errors="replace")
    return None


def _stat(pid: int) -> list[str]:
    """/proc/<pid>/stat's fields from the state on (field 3 at index 0), split after the LAST ")": the command name in
    parentheses before it may itself contain spaces and parentheses."""
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()


def _starttime(pid: int) -> int | None:
    """Field 22: when the process started, in clock ticks since boot."""
    try:
        return int(_stat(pid)[19])
    except (OSError, ValueError, IndexError):
        return None


def now() -> int:
    """This moment on the scale of field 22 (CLOCK_BOOTTIME in clock ticks; no /proc/uptime, hidden under
    ProcSubset=pid). A process that started in the same tick just before counts as started after: at most one tick."""
    return int(time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK"))


def _cgroup(pid) -> str | None:
    """/proc/<pid>/cgroup ("self" for this process), None when unreadable. Readable under ProcSubset=pid."""
    try:
        return Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return None


def _paths(pid: int):
    """The working directory and the open files of a process (a removed one keeps its path, with " (deleted)")."""
    with contextlib.suppress(OSError):
        yield os.readlink(f"/proc/{pid}/cwd")
    with contextlib.suppress(OSError):
        for fd in os.listdir(f"/proc/{pid}/fd"):
            with contextlib.suppress(OSError):
                yield os.readlink(f"/proc/{pid}/fd/{fd}")


def _below(path: str, roots: list[str]) -> bool:
    return any(path == root or path.startswith(root + "/") or path == root + " (deleted)" for root in roots)


def find(mark: str | None = None, roots=(), groups=(), pids=(), since: int | None = None,
         cgroup: str | None = None) -> list[int]:
    """The processes of this account, this one and its ancestors aside, that carry MARK in the environment they were
    started with (equal to `mark` or below it: "<mark>.<n>"), that are in one of `groups` ({pgid: the leader's start
    time when the group was adopted}: a group whose number now belongs to a leader with another start time is a new
    group, never the adopted one; with the leader gone, the number cannot have been reused while a member is left),
    that are one of `pids` ({pid: start time}: a number reused by a later process is not the same process), or that
    have their
    working directory or an open file below `roots`. A process forked without exec (a pool worker) shows the
    environment of the program it forked from: it is found by its pid or group, not by the mark.
    With `since` (now() when the scope opened), the pid, group and directory selectors match only a process that
    started at or after it (TASK-122 review, major 2): a shell, an editor or another session that was already in the
    directory or the group is never the run's. The mark needs no such filter: it is made of this run's pid and random
    bytes when install() runs, so only a process started by the run after that can carry it.
    With `cgroup` (/proc/self/cgroup when the scope opened), the same three selectors match only a process in that
    control group (TASK-122 review round 2, minor 5): a process keeps its cgroup when it is reparented or starts a
    session, so every process the run started is there, and one of another session or unit never is. A process whose
    cgroup cannot be read does not match. The mark is not bound: a marked process the run moved elsewhere is still its."""
    return [pid for pid, _ in _find(mark, roots, groups, pids, since, cgroup)]


def _find(mark, roots, groups, pids, since, cgroup) -> list[tuple[int, int]]:
    """find(), with the start time read for each process before it was matched."""
    # `roots` are compared as given, never resolved again here: a Scope's are the real paths checked_root() returned,
    # and a symlink put in their place later must not steer the selector elsewhere (TASK-122 review round 2, minor 2).
    roots = [str(r) for r in roots]
    groups, pids = dict(groups), dict(pids)
    groups = {pgid: start for pgid, start in groups.items() if _starttime(pgid) in (None, start)}
    skip, pid = {1}, os.getpid()  # pid 1: in a PID namespace (PrivatePIDs=) the unit's own first process, same uid
    while pid > 1:  # never this process or its parents (a pool worker's parent carries the run's mark)
        skip.add(pid)
        try:
            pid = int(_stat(pid)[1])
        except (OSError, ValueError, IndexError):
            break
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in skip or not _mine(int(name)):
            continue
        pid = int(name)
        start = _starttime(pid)  # read first: what is signalled later must still have it (_signal)
        if start is None:
            continue
        recent = (since is None or start >= since) and (cgroup is None or _cgroup(pid) == cgroup)
        if pid in pids and start == pids[pid] and recent and not _zombie(pid):
            found.append((pid, start))
            continue
        value = _environ_mark(pid) if mark else None
        if mark and value is not None and (value == mark or value.startswith(mark + ".")):
            found.append((pid, start))
            continue
        with contextlib.suppress(OSError):
            if groups and recent and os.getpgid(pid) in groups:
                found.append((pid, start))
                continue
        if roots and recent and any(_below(p, roots) for p in _paths(pid)):
            found.append((pid, start))
    return found


def _signal(pid: int, start: int | None, number: int) -> bool:
    """Signals the process only if it is still the one that was found (the same start time). With a pidfd (Linux 5.3,
    Python 3.9) the check and the signal address one process: a number reused after the check is never hit; without
    one, os.kill after the check leaves only that instant. False when it was not signalled."""
    try:
        handle = os.pidfd_open(pid)
    except (AttributeError, OSError):
        handle = None
    try:
        if _starttime(pid) != start:
            return False
        try:
            if handle is not None:
                signal.pidfd_send_signal(handle, number)
            else:
                os.kill(pid, number)
        except OSError:
            return False
        return True
    finally:
        if handle is not None:
            os.close(handle)


def reap(mark: str | None = None, roots=(), groups=(), pids=(), grace: float = GRACE, since: int | None = None,
         strict: bool = False, cgroup: str | None = None) -> list[int]:
    """TERM to every process find() names, KILL after `grace` seconds to those still there, repeated until none is
    found (a process may start another while it is being stopped), for at most grace + KILL_WAIT seconds (scans
    aside). Returns the pids signalled. A process still there at the end is reported: RuntimeError when `strict` (a
    scope's end in a test), else one line on stderr (at exit, in a signal handler)."""
    signalled: list[int] = []
    started = time.monotonic()
    deadline, end = started + grace, started + grace + KILL_WAIT
    found: list[int] = []
    while True:
        seen = [(pid, start) for pid, start in _find(mark, roots, groups, pids, since, cgroup) if not _zombie(pid)]
        found = [pid for pid, _ in seen]
        if not found or time.monotonic() >= end:
            break
        late = time.monotonic() >= deadline
        for pid, start in seen:
            # TERM once (a second TERM would restart a stopping test's own handler), KILL after the grace period.
            if late or pid not in signalled:
                _signal(pid, start, signal.SIGKILL if late else signal.SIGTERM)
            if pid not in signalled:
                signalled.append(pid)
        _settle(found, max(0.0, min(0.2 if not late else 1.0, end - time.monotonic())))
    if found:
        message = (f"reaper: {len(found)} process(es) still alive after TERM and KILL "
                   f"({time.monotonic() - started:.1f} s): {' '.join(map(str, found))}")
        if strict:
            raise RuntimeError(message)
        print(message, file=sys.stderr)
    return signalled


def _settle(pids, seconds):
    """Waits up to `seconds` for them to end. A zombie counts as ended: its parent collects it (for a child of this
    process, the Popen that started it: collecting it here would take its exit status away)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if all(_zombie(pid) for pid in pids):
            return
        time.sleep(0.05)


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return True


REPOSITORY = Path(__file__).resolve().parents[2]


def _contains(outer: str, inner: str) -> bool:
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def checked_root(root) -> str:
    """A scope's directory, resolved, or ValueError before anything is scanned (TASK-122 review, major 1). Every process
    of the account with its working directory or an open file below it ends with the scope, so it must be a directory
    strictly below the temporary root (a test's own mkdtemp or TemporaryDirectory), and must not be, or contain, the
    home, the working directory or the repository: a scope on any of those would end the operator's tofu apply, editors
    and other sessions."""
    given = str(root)
    if not given or not os.path.isabs(given):
        raise ValueError(f"reaper: refusing the scope directory {given!r}: not an absolute path")
    real = os.path.realpath(given)
    temporary = os.path.realpath(tempfile.gettempdir())
    if not real.startswith(temporary.rstrip("/") + "/"):
        raise ValueError(f"reaper: refusing the scope directory {given!r} ({real}): not strictly below the temporary "
                         f"root {temporary}")
    for name, path in (("the home", Path.home()), ("the working directory", os.getcwd()), ("the repository", REPOSITORY)):
        if _contains(real, os.path.realpath(path)):
            raise ValueError(f"reaper: refusing the scope directory {given!r} ({real}): it is or contains {name}")
    if not os.path.isdir(real):
        raise ValueError(f"reaper: refusing the scope directory {given!r}: not a directory")
    return real


class Scope:
    def __init__(self, mark: str, roots):
        self.mark, self.roots, self.groups, self.pids = mark, [checked_root(r) for r in roots], {}, set()
        self.since = now()  # what was there before the scope opened is never its
        self.cgroup = _cgroup("self")  # nor what runs in another control group (None, unreadable: no bound)
        # Only the process that opened it ends it (TASK-122 review, minor 4): a process forked inside the scope inherits
        # it, and its exit or its signal handler must not end the parent's processes.
        self.owner = os.getpid()

    def adopt(self, pid: int) -> None:
        """A process left alive on purpose: its process group when that is not this process's own, and the pid,
        found again (with the mark and the directories) when the scope ends."""
        start = _starttime(pid)
        if start is not None:
            self.pids.add((pid, start))
        with contextlib.suppress(OSError):
            pgid = os.getpgid(pid)
            if pgid != os.getpgid(0):
                self.groups[pgid] = _starttime(pgid)  # None: its leader already gone (matched only while it stays so)

    def reap(self, strict: bool = False) -> list[int]:
        if os.getpid() != self.owner:
            return []
        # A directory that no longer resolves to itself (a component swapped for a symlink) is not used: what is below
        # it now is not what was checked. Reported as a survivor is: an error at a passing scope's end, else stderr.
        moved = [root for root in self.roots if os.path.realpath(root) != root]
        roots = [root for root in self.roots if root not in moved]
        try:
            return reap(self.mark, roots, self.groups, self.pids, since=self.since, strict=strict, cgroup=self.cgroup)
        finally:
            if moved:
                message = f"reaper: the scope directory {' '.join(moved)} now resolves elsewhere: not used"
                if strict:
                    raise RuntimeError(message)
                print(message, file=sys.stderr)


def _children() -> set[tuple[int, int]]:
    """The children this process forked without exec (a process pool's workers: the same command line as this one).
    A child that runs another program is found by its mark or not at all: the owner never ends a process only
    because it started it."""
    me, found = os.getpid(), set()
    try:  # in a signal handler: an error here must not escape with TERM and HUP left ignored
        own = Path("/proc/self/cmdline").read_bytes()
    except OSError:
        return found
    for name in os.listdir("/proc"):
        with contextlib.suppress(OSError, ValueError, IndexError):
            if name.isdigit() and int(Path(f"/proc/{name}/stat").read_text().rsplit(")", 1)[1].split()[1]) == me \
                    and Path(f"/proc/{name}/cmdline").read_bytes() == own:
                found.add((int(name), int(_stat(int(name))[19])))
    return found


def install() -> str:
    """The run's mark (made on the first call). The process that calls it ends every marked process when it exits
    or is stopped by SIGTERM or SIGHUP, then dies of that signal (a handler set before, as scratch.install()'s, runs
    after this one)."""
    global _run, _owner
    if _run is not None:
        return _run
    # os.urandom, not secrets: tests/secrets.py shadows the standard module in every test that runs from tests/.
    _run, _owner = f"{os.getpid()}-{os.urandom(4).hex()}", os.getpid()
    os.environ[MARK] = _run

    def finish(children=False):
        if os.getpid() != _owner:
            return
        for open_scope in reversed(_scopes):
            open_scope.reap()
        # Stopped by a signal: also the forked workers (a process pool), which carry no mark of their own; each ends
        # its own open scopes in this handler, which it inherited, and dies; KILL after 2 * GRACE if one does not.
        # Worst case on TERM: GRACE + KILL_WAIT per scope open in this process (none in a pool's owner, one at most in
        # tests/merge-gate.py's serial run), then 2 * GRACE + KILL_WAIT: 3 + 5 = 8 s, below the 10 s that
        # merge-gate.sh's step stop (MERGE_GATE_STOP_GRACE) waits before KILL (tests/tempdirs.py checks the sum).
        reap(_run, pids=_children() if children else (), grace=2 * GRACE if children else GRACE)

    atexit.register(finish)
    for number in (signal.SIGTERM, signal.SIGHUP):
        previous = signal.getsignal(number)
        if previous == signal.SIG_IGN:  # a run started to ignore it (nohup) keeps ignoring it, as scratch.install()
            continue

        def stopped(signum, frame, previous=previous):
            # once: a repeated TERM, or a HUP after a TERM, does not restart (or nest) the cleanup
            for other in (signal.SIGTERM, signal.SIGHUP):
                signal.signal(other, signal.SIG_IGN)
            if os.getpid() == _owner:
                finish(children=True)
            else:  # a forked worker: its own open scopes, then as the owner would have
                for open_scope in reversed(_scopes):
                    open_scope.reap()
            if callable(previous):
                previous(signum, frame)
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)

        signal.signal(number, stopped)
    return _run


@contextlib.contextmanager
def scope(*directories):
    """A mark of its own below the run's ("<run>.<n>", set in os.environ for its duration, so every child started
    inside inherits it) and the directories given: everything found by either, or adopted, is ended when it closes."""
    base = install()
    previous = os.environ.get(MARK)
    current = Scope(f"{base}.{os.getpid()}-{next(_counter)}", directories)
    os.environ[MARK] = current.mark
    _scopes.append(current)
    try:
        yield current
    finally:
        try:
            current.reap(strict=sys.exc_info()[0] is None)  # a survivor fails a passing test; never masks an error
        finally:
            _scopes.remove(current)
            if previous is None:
                os.environ.pop(MARK, None)
            else:
                os.environ[MARK] = previous


def current() -> Scope:
    """The innermost scope this process opened (a check's, to ask what is left of what it adopted)."""
    mine = [s for s in _scopes if s.owner == os.getpid()]
    if not mine:
        raise RuntimeError("reaper: no scope open in this process")
    return mine[-1]


def alive(scope: Scope) -> list[int]:
    """What is left of the scope's adopted groups and pids (started after it opened; zombies aside)."""
    return [pid for pid in find(groups=scope.groups, pids=scope.pids, since=scope.since, cgroup=scope.cgroup)
            if not _zombie(pid)]


def _child_env(kwargs) -> tuple[dict, str]:
    base = os.environ.get(MARK) or install()
    mark = f"{base}.c{os.getpid()}-{next(_counter)}"
    given = kwargs.pop("env", None)
    env = dict(os.environ if given is None else given)  # env={} stays empty (TASK-122 review, minor 7)
    env[MARK] = mark
    return env, mark


def popen(argv, **kwargs) -> subprocess.Popen:
    """subprocess.Popen in a session of its own, adopted by the innermost open scope."""
    env, _ = _child_env(kwargs)
    proc = subprocess.Popen(argv, env=env, start_new_session=True, **kwargs)
    if _scopes:
        _scopes[-1].adopt(proc.pid)
    return proc


def run(argv, *, timeout: float | None = None, check: bool = False, input=None, capture_output: bool = False,
        **kwargs) -> subprocess.CompletedProcess:
    """subprocess.run in a session of its own. On a timeout, an exception or a signal while it waits, the child's whole
    group and everything that carries its mark are ended (TERM, then KILL) before the error propagates."""
    env, mark = _child_env(kwargs)
    if capture_output:
        kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    if input is not None:
        kwargs["stdin"] = subprocess.PIPE
    since, cgroup = now(), _cgroup("self")
    proc = subprocess.Popen(argv, env=env, start_new_session=True, **kwargs)
    group = {proc.pid: _starttime(proc.pid)}  # its own session: the child leads the group
    try:
        stdout, stderr = proc.communicate(input, timeout=timeout)
    except BaseException:
        reap(mark, groups=group, since=since, cgroup=cgroup)
        with contextlib.suppress(Exception):
            proc.communicate(timeout=GRACE)
        raise
    finally:
        if proc.poll() is not None:
            reap(mark, groups=group, grace=0.5, since=since, cgroup=cgroup)  # what the child left in its group or session on success too
    result = subprocess.CompletedProcess(proc.args, proc.returncode, stdout, stderr)
    if check:
        result.check_returncode()
    return result
