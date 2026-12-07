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
"""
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
          f"them and says where; tests/plane-objects.py leaves nothing ({seconds:.1f} s)")


if __name__ == "__main__":
    main()
