#!/usr/bin/env python3
"""The tests leave nothing in TMPDIR (TASK-112): /tmp on the workstation is a small memory-backed filesystem shared
by every session, and leftover test directories filled it on 2026-12-07.

Each run below gets a fresh, empty TMPDIR, which must be empty again afterwards:
  - tests/fixtures/scratch.py on its own, each run having made a mkdtemp, a NamedTemporaryFile(delete=False) and a
    child's `mktemp -d`: a run that succeeds; one that fails an assertion (and says how to keep the files); one
    stopped by SIGTERM (it dies of TERM at once, as a shell's 143); a forked process pool whose groups catch
    BaseException, as tests/postgresql-backup.py's do, with TERM sent to the process group (it stops at once instead
    of running the remaining groups); a bare os.fork() child that calls sys.exit (the directory stays for its
    parent); a second install() (the same directory); TEST_KEEP_TMP=1 (kept, and its path printed);
  - tests/plane-objects.py, a real test that left 22 directories per run before (about 5 s, offline, no tool beyond
    Python: the cheapest of the tests that leaked).
Only the TMPDIR passed is inspected, not the real /tmp: other processes of the same account (the lead's and the
workers' sessions, the merge gate's callers) create and remove entries there at any moment, so a count before and
after would fail without cause. A child that a test starts with an environment of its own gets TMPDIR passed on.
scripts/check-quality.py checks statically that every top-level test creating temporary files without a context
manager uses scratch.install() or removes them itself.

The processes a test starts end with it too (TASK-122): tests/fixtures/reaper.py, run below in a child that starts,
inside a scope of the run's directory, a shell whose grandchildren leave its session (setsid) and ignore TERM: one
with the test's environment, one with an empty environment (as a stub systemd unit's) whose working directory is the
run's. After the child's exit, on each path (it succeeds; it fails an assertion; reaper.run() times out; SIGTERM to
the child alone; SIGTERM to a process pool's parent while a forked worker holds a scope), no process of that run is
left: found by a variable of the case's own in the environment or by the working directory, never by name.
"""
import contextlib
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHILD = """import concurrent.futures, multiprocessing, os, subprocess, sys, tempfile, time
sys.path.append({fixtures!r})
import scratch
root = scratch.install("tempdirs-case")
assert scratch.install("again") == root, "a second install() returns the first directory"
tempfile.mkdtemp()
tempfile.NamedTemporaryFile(delete=False).write(b"x")
subprocess.run(["sh", "-c", 'mktemp -d >/dev/null'], check=True)  # a child inherits the run's TMPDIR
mode = sys.argv[1]


def group(number):
    try:  # as tests/postgresql-backup.py's run_group: a group's failure, even TERM, is a result
        time.sleep(60)
        return number, None
    except BaseException as error:
        return number, repr(error)


if mode == "fail":
    assert False, "a failed check"
if mode == "term":
    print("ready", flush=True)
    time.sleep(60)
if mode == "pool":
    with concurrent.futures.ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("fork")) as pool:
        futures = [pool.submit(group, n) for n in range(6)]
        time.sleep(0.5)  # both workers started
        print("ready", flush=True)
        print([f.result() for f in futures], flush=True)
if mode == "fork":
    child = os.fork()
    if child == 0:
        sys.exit(0)  # runs atexit in the child: it must not remove the parent's directory
    os.waitpid(child, 0)
    print("still there" if os.path.isdir(root) else "removed under the parent", flush=True)
"""


REAPER_CHILD = r"""import concurrent.futures, multiprocessing, os, subprocess, sys, time
sys.path.append({fixtures!r})
import reaper
reaper.install()
mode, run_dir, control_file = sys.argv[1], sys.argv[2], sys.argv[3]
# A control that must survive: it carries the run's mark plus "0" (the mark's boundary), in a session of its own.
control = subprocess.Popen(["sleep", "120"], env={{**os.environ, reaper.MARK: os.environ[reaper.MARK] + "0"}},
                           start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
open(control_file, "w").write(str(control.pid))
# Two grandchildren in sessions of their own that ignore TERM (their sleeps do not): one keeps the environment (and the
# mark), one has none and lives in the run's directory, as a stub unit's process does.
SPAWN = ("setsid sh -c 'trap \"\" TERM; while :; do sleep 1; done' >/dev/null 2>&1 & "
         "cd \"$1\" && setsid env -i /bin/sh -c 'trap \"\" TERM; while :; do sleep 1; done' >/dev/null 2>&1 & "
         "echo started; wait")


def start():
    proc = subprocess.Popen(["sh", "-c", SPAWN, "spawn", run_dir], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "started"
    time.sleep(0.3)  # both grandchildren running
    return proc


def worker(_):
    with reaper.scope(run_dir):
        start()
        print("ready", flush=True)
        time.sleep(60)


if mode == "timeout":  # run() ends what carries its mark at once; the scope the one without an environment
    with reaper.scope(run_dir):
        try:
            reaper.run(["sh", "-c", SPAWN, "spawn", run_dir], timeout=1, stdout=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            print("timed out", len(reaper.find(os.environ[reaper.MARK])), flush=True)
    sys.exit(0)
if mode == "forkexit":  # a bare fork that unwinds through the parent's scope must not end the parent's processes
    with reaper.scope(run_dir):
        start()
        kid = os.fork()
        if kid == 0:
            sys.exit(0)
        os.waitpid(kid, 0)
        print("marked after the fork's exit:", len(reaper.find(os.environ[reaper.MARK])), flush=True)
    sys.exit(0)
if mode == "pool":
    with concurrent.futures.ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("fork")) as pool:
        pool.submit(worker, 0).result()
with reaper.scope(run_dir):
    start()
    if mode == "fail":
        assert False, "a failed check"
    if mode == "term":
        print("ready", flush=True)
        time.sleep(60)
"""


def left_behind(case: str, run_dir: Path, controls=()) -> list[str]:
    """This account's processes with REAPER_CASE=<case> in their environment or their working directory in run_dir (the
    controls aside)."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in controls:
            continue
        try:
            environ = Path(f"/proc/{name}/environ").read_bytes().split(b"\0")
            cwd = os.readlink(f"/proc/{name}/cwd")
            args = Path(f"/proc/{name}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if f"REAPER_CASE={case}".encode() in environ or cwd == str(run_dir) or cwd.startswith(f"{run_dir}/"):
            found.append(f"{name} {args}")
    return found


def check_scope_refusals(base: Path) -> int:
    """A scope's directory decides which processes of the account end with it (TASK-122 review, major 1): one that is
    not a fresh directory strictly below the temporary root is refused when the Scope is made, before any process is
    scanned. Checked on Scope itself, so that a reaper without the check fails this test without signalling anything
    (a scope on "/" would end every process of the account)."""
    sys.path.append(str(ROOT / "tests/fixtures"))
    import reaper
    outside = base / "link-outside"
    outside.symlink_to(ROOT)
    holds_cwd = base / "holds-cwd"
    (holds_cwd / "inner").mkdir(parents=True)
    refused = {"empty": "", "relative": ".", "the root": "/", "the temporary root": tempfile.gettempdir(),
               "the repository": str(ROOT), "the home": str(Path.home()), "the working directory": os.getcwd(),
               "a link that resolves outside": str(outside), "a parent of the working directory": str(holds_cwd),
               "a temporary root's parent": str(Path(tempfile.gettempdir()).parent)}
    accepted = []
    cwd = os.getcwd()
    try:
        for name, root in refused.items():
            if name == "a parent of the working directory":
                os.chdir(holds_cwd / "inner")
            try:
                reaper.Scope("refusal-test", [root])
                accepted.append(name)
            except ValueError as error:
                assert "refusing" in str(error), error
            finally:
                os.chdir(cwd)
    finally:
        os.chdir(cwd)
    assert accepted == [], f"Scope accepted directories it must refuse: {accepted}"
    fine = base / "fresh"
    fine.mkdir()
    reaper.Scope("refusal-test", [fine])  # a fresh directory below the temporary root
    return len(refused)


def check_pid_identity(base: Path) -> None:
    """An adopted pid or a forked worker is the process with that number AND its start time (TASK-122 review, minor 5):
    once it ends, a new process that receives the number is another one and is never signalled."""
    import reaper
    sleeper = subprocess.Popen(["sleep", "120"], cwd=base)
    try:
        start = reaper._starttime(sleeper.pid)
        assert start is not None
        assert reaper.find(pids={(sleeper.pid, start)}) == [sleeper.pid], "the adopted process itself is found"
        assert reaper.find(pids={(sleeper.pid, start - 1)}) == [], "a process that reused the number is not"
        directory = base / "identity"
        directory.mkdir()
        adopted = reaper.Scope("identity-test", [directory])
        adopted.adopt(sleeper.pid)
        assert (sleeper.pid, start) in adopted.pids, adopted.pids
    finally:
        sleeper.kill()
        sleeper.wait()


def check_group_identity(base: Path) -> None:
    """An adopted process group is its number AND its leader's start time (TASK-122 review round 2, minor 3): once the
    group has emptied, a new leader that receives the number (a terminal the operator opens) is another group."""
    import reaper
    leader = subprocess.Popen(["sleep", "120"], cwd=base, start_new_session=True)
    try:
        start = reaper._starttime(leader.pid)
        assert reaper.find(groups={leader.pid: start}) == [leader.pid], "the adopted group itself is found"
        assert reaper.find(groups={leader.pid: start - 1}) == [], "a new group with the number is not"
        directory = base / "group-identity"
        directory.mkdir()
        adopted = reaper.Scope("group-identity-test", [directory])
        adopted.adopt(leader.pid)
        assert adopted.groups == {leader.pid: start}, adopted.groups
    finally:
        leader.kill()
        leader.wait()


def check_cgroup_bound(base: Path) -> None:
    """The directory, group and pid selectors match only a process in the control group the scope was opened in
    (TASK-122 review round 2, minor 5): a process of the account in another cgroup (another session, another unit) is
    never the run's, wherever it works. By unit: /proc/<pid>/cgroup is patched for the one process; nothing is moved."""
    import reaper
    from unittest import mock
    directory = base / "cgroup-bound"
    directory.mkdir()
    opened = reaper.Scope("cgroup-test", [directory])
    env = {k: v for k, v in os.environ.items() if k != "TEST_PROCESS_MARK"}
    other = subprocess.Popen(["sleep", "120"], cwd=directory, env=env, start_new_session=True)
    try:
        opened.adopt(other.pid)
        real = reaper._cgroup if hasattr(reaper, "_cgroup") else (lambda pid: None)
        elsewhere = lambda pid: "0::/elsewhere.scope\n" if int(pid) == other.pid else real(pid)  # noqa: E731
        with mock.patch.object(reaper, "_cgroup", elsewhere, create=True):
            assert reaper.alive(opened) == [], "a process in another cgroup matched by its pid or group"
            opened.reap()
            assert running(other.pid), "a process in another cgroup was ended by the scope's directory"
        assert reaper.alive(opened) == [other.pid], "the same process in the scope's cgroup is found"
    finally:
        other.kill()
        other.wait()


def check_signal_identity(base: Path) -> None:
    """A process is signalled only if it is still the one find() saw (its start time), through a pidfd where the kernel
    has one: a number reused between the scan and the signal is never hit (TASK-122 review round 2, nit)."""
    import reaper
    sleeper = subprocess.Popen(["sleep", "120"], cwd=base)
    try:
        start = reaper._starttime(sleeper.pid)
        assert reaper._signal(sleeper.pid, start - 1, signal.SIGTERM) is False and running(sleeper.pid), \
            "a process with another start time was signalled"
        assert reaper._signal(sleeper.pid, start, signal.SIGTERM) is True
        sleeper.wait(timeout=10)
    finally:
        if sleeper.poll() is None:
            sleeper.kill()
            sleeper.wait()


def check_empty_environment() -> None:
    """reaper.run(env={}) gives the child an empty environment (its mark aside), never the test's whole one: a test
    that proves a target fails without credentials passes exactly that (TASK-122 review, minor 7)."""
    probe = ("import sys; sys.path.append(sys.argv[1]); import reaper, subprocess; "
             "print(reaper.run(['/usr/bin/env'], env={}, capture_output=True, text=True).stdout, end='')")
    out = subprocess.run([sys.executable, "-c", probe, str(ROOT / "tests/fixtures")], capture_output=True, text=True,
                         timeout=60, env={**os.environ, "REAPER_ENV_PROBE": "must not reach the child"})
    names = sorted(line.split("=", 1)[0] for line in out.stdout.splitlines())
    assert out.returncode == 0 and names == ["TEST_PROCESS_MARK"], (out.returncode, names, out.stderr[-1000:])


def check_bounded_reap() -> float:
    """A process that outlives TERM and KILL (here: the signals are not sent) never holds the reaper past its bound,
    grace + KILL_WAIT, and is reported: an error in a test (a scope's end), one line on stderr otherwise (TASK-122
    review, minor 6 and nit). The owner's worst case on TERM must stay below merge-gate.sh's stop grace (10 s)."""
    import io
    import reaper
    from unittest import mock
    sleeper = subprocess.Popen(["sleep", "120"])
    try:
        with mock.patch.object(reaper, "_find", lambda *a, **k: [(sleeper.pid, reaper._starttime(sleeper.pid))]), \
                mock.patch.object(reaper, "_signal", lambda *a: True):
            started = time.monotonic()
            try:
                reaper.reap("bounded-test", grace=0.3, strict=True)
                raise AssertionError("a survivor was not reported")
            except RuntimeError as error:
                assert f"{sleeper.pid}" in str(error) and "still alive" in str(error), error
            seconds = time.monotonic() - started
            assert seconds < 0.3 + reaper.KILL_WAIT + 1.0, seconds
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                reaper.reap("bounded-test", grace=0.3)
            assert stderr.getvalue().count("\n") == 1 and "still alive" in stderr.getvalue(), stderr.getvalue()
        assert reaper.GRACE + reaper.KILL_WAIT + 2 * reaper.GRACE + reaper.KILL_WAIT < 10, "the owner's bound"
    finally:
        sleeper.kill()
        sleeper.wait()
    return seconds


def check_install_order(base: Path) -> None:
    """Both install orders end the run's processes and remove its directory on SIGTERM (each handler does its own work,
    then calls the one set before it). The documented order is scratch.install() first: reaper's handler is then the
    outer one, so the processes end before the files go, and a running child cannot recreate a file after the removal.
    Each run starts a child that keeps recreating a file in the run's directory (TASK-122 review rounds 1 and 2, nits)."""
    loop = 'while :; do mkdir -p "$0" && : > "$0/again"; sleep 0.05; done'
    for name, first, second in (("documented", "scratch.install('order')", "reaper.install()"),
                                ("reversed", "reaper.install()", "scratch.install('order')")):
        tmp = base / f"order-{name}"
        tmp.mkdir()
        pid_file = base / f"order-{name}.pid"
        script = ("import subprocess, sys, tempfile, time; sys.path.append(sys.argv[1]); import reaper, scratch; "
                  f"{first}; {second}; d = tempfile.mkdtemp(); "
                  f"p = subprocess.Popen(['sh', '-c', {loop!r}, d]); open(sys.argv[2], 'w').write(str(p.pid)); "
                  "print('ready', flush=True); time.sleep(60)")
        env = {k: v for k, v in os.environ.items() if k not in ("TEST_PROCESS_MARK", "TEST_KEEP_TMP")}
        child = subprocess.Popen([sys.executable, "-c", script, str(ROOT / "tests/fixtures"), str(pid_file)],
                                 env={**env, "TMPDIR": str(tmp)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, start_new_session=True)
        looper = None
        try:
            ready(child)
            looper = int(pid_file.read_text())
            child.send_signal(signal.SIGTERM)
            child.communicate(timeout=30)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            if looper and running(looper):
                os.kill(looper, signal.SIGKILL)
                raise AssertionError(f"{name} order: the run's child outlived SIGTERM")
        left = sorted(p.name for p in tmp.iterdir())
        assert child.returncode == -signal.SIGTERM, (name, child.returncode)
        # the reversed order removes the files first: the child may recreate one before it ends; only the documented
        # order guarantees an empty TMPDIR
        assert name == "reversed" or left == [], (name, left)
        shutil.rmtree(tmp)


def check_ignored_signal() -> None:
    """A run started with HUP ignored (nohup, a parent that ignores it) keeps ignoring it after reaper.install(): the
    handler is never put over SIG_IGN, as scratch.install() does (TASK-122 review round 2, minor 1)."""
    script = ("import sys, time; sys.path.append(sys.argv[1]); import reaper; reaper.install(); "
              "print('ready', flush=True); time.sleep(1.5); print('survived', flush=True)")
    env = {k: v for k, v in os.environ.items() if k != "TEST_PROCESS_MARK"}
    child = subprocess.Popen(["sh", "-c", "trap '' HUP; exec \"$0\" \"$@\"", sys.executable, "-c", script,
                              str(ROOT / "tests/fixtures")], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
    try:
        ready(child)
        child.send_signal(signal.SIGHUP)
        out, err = child.communicate(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert child.returncode == 0 and "survived" in out, (child.returncode, out, err[-1000:])


def check_swapped_root(base: Path) -> None:
    """A component of a scope's directory replaced by a symlink after the scope opened never steers the directory
    selector elsewhere: the scope uses the directory it checked, resolved once, and reports one that now resolves
    elsewhere (TASK-122 review round 2, minor 2)."""
    import io
    import reaper
    swap = base / "swap"
    (swap / "x" / "run").mkdir(parents=True)
    (swap / "elsewhere" / "run").mkdir(parents=True)
    opened = reaper.Scope("swap-test", [swap / "x" / "run"])
    env = {k: v for k, v in os.environ.items() if k != "TEST_PROCESS_MARK"}
    outside = subprocess.Popen(["sleep", "120"], cwd=swap / "elsewhere" / "run", env=env)
    try:
        (swap / "x").rename(swap / "x.old")
        (swap / "x").symlink_to(swap / "elsewhere")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            opened.reap()
        assert running(outside.pid), "a process outside the checked directory was ended through the swapped link"
        assert "resolves elsewhere" in stderr.getvalue(), stderr.getvalue()
    finally:
        outside.kill()
        outside.wait()


def running(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def reaper_case(base: Path, mode: str) -> tuple[int, str, str, list[str], list[str]]:
    """(exit status, stdout, stderr, processes left 1 s after the child's exit, controls that did not survive) of one
    run of REAPER_CHILD. The reaper must also spare (TASK-122 review, major 3): a process whose working directory is a
    sibling of the run's directory with a longer name (the "/" boundary), one in this test's own process group started
    before the child (a process the run did not start), one started before the child in the run's directory itself
    (major 2: older than the scope), and one the child starts with its mark plus "0"."""
    run_dir = base / f"reaper-{mode}"
    run_dir.mkdir()
    sibling = run_dir.with_name(run_dir.name + "0")
    sibling.mkdir()
    case = f"{os.getpid()}-{mode}"
    env = {**os.environ, "REAPER_CASE": case}
    env.pop("TEST_PROCESS_MARK", None)
    plain = {k: v for k, v in os.environ.items() if k != "TEST_PROCESS_MARK"}
    controls = {"sibling directory": subprocess.Popen(["sleep", "120"], cwd=sibling, env=plain),
                "own group, started before": subprocess.Popen(["sleep", "120"], cwd=base, env=plain),
                # a shell or editor someone opened in the run's directory before the run (major 2)
                "in the run's directory, started before": subprocess.Popen(["sleep", "120"], cwd=run_dir, env=plain)}
    control_file = base / f"reaper-{mode}.control"
    child = subprocess.Popen([sys.executable, str(base / "reaper_child.py"), mode, str(run_dir), str(control_file)],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    output = errors = ""
    pids = {name: proc.pid for name, proc in controls.items()}
    try:
        if mode in ("term", "pool"):
            ready(child)
            child.send_signal(signal.SIGTERM)  # the child alone, as a parent or a session stopping a test
        output, errors = child.communicate(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()
        time.sleep(1)
        if control_file.exists():
            pids["mark plus 0"] = int(control_file.read_text())
        dead = [name for name, pid in pids.items() if not running(pid)]
        left = left_behind(case, run_dir, set(pids.values()))
        for pid in [int(line.split()[0]) for line in left] + list(pids.values()):  # never leave one for the next run
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        for proc in controls.values():
            proc.wait()
    return child.returncode, output, errors, left, dead


def ready(child: subprocess.Popen) -> None:
    """The child's "ready" line, within 60 s (a child that hangs before it fails the test instead of hanging it)."""
    readable, _, _ = select.select([child.stdout], [], [], 60)
    line = child.stdout.readline() if readable else ""
    if line.strip() != "ready":
        child.kill()
        raise AssertionError(f"the child never said ready: {line!r} {child.communicate()[1][-2000:]}")


def run_case(base: Path, mode: str, keep: bool = False) -> tuple[int, str, list[str], float, str]:
    """(exit status, stderr, what is left in its TMPDIR, seconds from TERM to exit, stdout) of one run."""
    tmp = base / mode
    tmp.mkdir()
    environment = {**os.environ, "TMPDIR": str(tmp)}
    environment.pop("TEST_KEEP_TMP", None)
    if keep:
        environment["TEST_KEEP_TMP"] = "1"
    argv = [sys.executable, str(base / "child.py"), mode]
    seconds = 0.0
    if mode in ("term", "pool"):
        child = subprocess.Popen(argv, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 start_new_session=True)
        ready(child)
        started = time.monotonic()
        os.killpg(child.pid, signal.SIGTERM)  # as the merge gate stops a step (kill -TERM -- -pid)
        try:
            output, errors = child.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.communicate()
            raise AssertionError(f"{mode}: still running 20 s after TERM to its process group") from None
        seconds = time.monotonic() - started
        code = child.returncode
    else:
        result = subprocess.run(argv, env=environment, capture_output=True, text=True, timeout=60)
        code, errors, output = result.returncode, result.stderr, result.stdout
    return code, errors, sorted(p.name for p in tmp.iterdir()), seconds, output


def main():
    with tempfile.TemporaryDirectory(prefix="tempdirs-") as directory:
        base = Path(directory)
        (base / "child.py").write_text(CHILD.format(fixtures=str(ROOT / "tests/fixtures")))
        code, errors, left, _, _ = run_case(base, "ok")
        assert code == 0 and left == [], (code, errors, left)
        code, errors, left, _, _ = run_case(base, "fail")
        assert code == 1 and "a failed check" in errors and "TEST_KEEP_TMP=1 keeps them" in errors and left == [], (code, errors, left)
        # Killed by TERM: the status a shell reports as 143 (subprocess shows it as -15).
        code, errors, left, seconds, _ = run_case(base, "term")
        assert code == -signal.SIGTERM and left == [] and seconds < 10, (code, errors, left, seconds)
        code, errors, left, pool_seconds, output = run_case(base, "pool")
        assert code == -signal.SIGTERM and left == [] and pool_seconds < 10 and "[" not in output, \
            (code, errors, left, pool_seconds, output)
        code, errors, left, _, output = run_case(base, "fork")
        assert code == 0 and output.strip() == "still there" and left == [], (code, errors, left, output)
        code, errors, left, _, _ = run_case(base, "keep", keep=True)
        assert code == 0 and len(left) == 1, (code, errors, left)
        kept = base / "keep" / left[0]
        assert f"TEST_KEEP_TMP=1: the temporary files of tempdirs-case are kept in {kept}" in errors, errors
        assert len(list(kept.iterdir())) == 3, list(kept.iterdir())  # the directory, the file, the child's directory
        shutil.rmtree(kept)

        refusals = check_scope_refusals(base)
        check_pid_identity(base)
        check_group_identity(base)
        check_cgroup_bound(base)
        check_signal_identity(base)
        check_empty_environment()
        check_bounded_reap()
        check_install_order(base)
        check_ignored_signal()
        check_swapped_root(base)
        (base / "reaper_child.py").write_text(REAPER_CHILD.format(fixtures=str(ROOT / "tests/fixtures")))
        for mode, expected in (("ok", 0), ("fail", 1), ("timeout", 0), ("term", -signal.SIGTERM),
                               ("pool", -signal.SIGTERM), ("forkexit", 0)):
            code, output, errors, left, dead = reaper_case(base, mode)
            assert code == expected and left == [], (mode, code, left, output, errors[-2000:])
            assert dead == [], f"{mode}: the reaper ended processes it must spare: {dead}"
            assert mode != "timeout" or output.strip() == "timed out 0", output
            assert mode != "fail" or "a failed check" in errors, errors[-2000:]
            # minor 4: only the process that opened a scope ends it (the marked grandchild and its sleep still run)
            assert mode != "forkexit" or output.strip() not in ("", "marked after the fork's exit: 0"), output

        real = base / "plane-objects"
        real.mkdir()
        started = time.monotonic()
        result = subprocess.run([sys.executable, str(ROOT / "tests/plane-objects.py")], capture_output=True, text=True,
                                env={**os.environ, "TMPDIR": str(real)}, timeout=300)
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
        left = sorted(p.name for p in real.iterdir())
        assert left == [], f"tests/plane-objects.py left {left} in TMPDIR"
        seconds = time.monotonic() - started
    print("PASS: tests leave nothing in TMPDIR: scratch.install() removes the run's files after success, a failed "
          "assertion and SIGTERM; a forked pool stopped by TERM to its group exits at once "
          f"({pool_seconds:.1f} s) and leaves nothing; a bare fork's child never removes them; TEST_KEEP_TMP=1 keeps "
          f"them and says where; tests/plane-objects.py leaves nothing ({seconds:.1f} s); reaper.py leaves no "
          "process of a run (a grandchild in a new session that ignores TERM, with and without the test's "
          "environment) after success, a failed assertion, a timeout, SIGTERM and SIGTERM to a pool's parent, and "
          f"spares the controls; a scope refuses {refusals} kinds of directory")


if __name__ == "__main__":
    main()
