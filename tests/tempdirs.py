#!/usr/bin/env python3
"""The tests leave nothing in TMPDIR (TASK-112): /tmp on the workstation is a small memory-backed filesystem shared
by every session, and leftover test directories filled it on 2026-12-07.

Each run below gets a fresh, empty TMPDIR, which must be empty again afterwards:
  - tests/fixtures/scratch.py on its own: a run that succeeds, one that fails an assertion, one ended by SIGTERM,
    each having made a mkdtemp, a NamedTemporaryFile(delete=False) and a child's `mktemp -d`; and TEST_KEEP_TMP=1,
    which keeps the files and says where;
  - tests/plane-objects.py, a real test that left 22 directories per run before (about 5 s, offline, no tool beyond
    Python: the cheapest of the tests that leaked).
scripts/check-quality.py checks statically that every test creating temporary files without a context manager uses
scratch.install() or removes them itself.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHILD = """import os, subprocess, sys, tempfile, time
sys.path.append({fixtures!r})
import scratch
scratch.install("tempdirs-case")
tempfile.mkdtemp()
tempfile.NamedTemporaryFile(delete=False).write(b"x")
subprocess.run(["sh", "-c", 'mktemp -d >/dev/null'], check=True)  # a child inherits the run's TMPDIR
mode = sys.argv[1]
if mode == "fail":
    assert False, "a failed check"
if mode == "term":
    print("ready", flush=True)
    time.sleep(60)
"""


def run_case(base: Path, mode: str, keep: bool = False) -> tuple[int, str, list[str]]:
    tmp = base / mode
    tmp.mkdir()
    environment = {**os.environ, "TMPDIR": str(tmp)}
    environment.pop("TEST_KEEP_TMP", None)
    if keep:
        environment["TEST_KEEP_TMP"] = "1"
    script = base / "child.py"
    argv = [sys.executable, str(script), mode]
    if mode == "term":
        child = subprocess.Popen(argv, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert child.stdout.readline().strip() == "ready"
        child.send_signal(signal.SIGTERM)
        _, errors = child.communicate(timeout=30)
        code = child.returncode
    else:
        result = subprocess.run(argv, env=environment, capture_output=True, text=True, timeout=60)
        code, errors = result.returncode, result.stderr
    return code, errors, sorted(p.name for p in tmp.iterdir())


def main():
    with tempfile.TemporaryDirectory(prefix="tempdirs-") as directory:
        base = Path(directory)
        (base / "child.py").write_text(CHILD.format(fixtures=str(ROOT / "tests/fixtures")))
        code, errors, left = run_case(base, "ok")
        assert code == 0 and left == [], (code, errors, left)
        code, errors, left = run_case(base, "fail")
        assert code == 1 and "a failed check" in errors and "TEST_KEEP_TMP=1 keeps them" in errors and left == [], (code, errors, left)
        code, errors, left = run_case(base, "term")
        assert code == 128 + signal.SIGTERM and left == [], (code, errors, left)
        code, errors, left = run_case(base, "keep", keep=True)
        assert code == 0 and len(left) == 1 and f"TEST_KEEP_TMP=1: the temporary files are kept in {base / 'keep' / left[0]}" in errors, (code, errors, left)
        kept = base / "keep" / left[0]
        assert len(list(kept.iterdir())) == 3, list(kept.iterdir())  # the directory, the file, the child's directory

        real = base / "plane-objects"
        real.mkdir()
        started = time.monotonic()
        result = subprocess.run([sys.executable, str(ROOT / "tests/plane-objects.py")], capture_output=True, text=True,
                                env={**os.environ, "TMPDIR": str(real)}, timeout=300)
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
        left = sorted(p.name for p in real.iterdir())
        assert left == [], f"tests/plane-objects.py left {left} in TMPDIR"
        seconds = time.monotonic() - started
        shutil.rmtree(kept)
    print("PASS: tests leave nothing in TMPDIR: scratch.install() removes the run's files after success, a failed "
          "assertion and SIGTERM (TEST_KEEP_TMP=1 keeps them and says where); tests/plane-objects.py leaves nothing "
          f"({seconds:.1f} s)")


if __name__ == "__main__":
    main()
