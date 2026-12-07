"""One temporary directory per test run, removed when the run ends (TASK-112).

`scratch.install("name")` at the top of a test creates `$TMPDIR/name-XXXXXX` and points the process at it:
`tempfile.tempdir` (every mkdtemp, mkstemp, NamedTemporaryFile and TemporaryDirectory of the test and of the scripts
it imports) and the `TMPDIR` its children inherit. The directory is removed when the process ends: success, a failed
assertion, Ctrl-C, SIGTERM or SIGHUP (turned into an exit so the removal runs). Only SIGKILL leaves it. A test that
fails says how to keep it: TEST_KEEP_TMP=1 keeps the directory and prints its path.

The workstation's /tmp is a memory-backed filesystem shared by the lead, the merge gate's callers and every worker;
on 2026-12-07 leftover test directories filled it.
"""
from __future__ import annotations

import atexit
import os
import shutil
import signal
import sys
import tempfile

KEEP = "TEST_KEEP_TMP"


def install(name: str) -> str:
    root = tempfile.mkdtemp(prefix=f"{name}-")
    tempfile.tempdir = root
    os.environ["TMPDIR"] = root
    keep = os.environ.get(KEEP) == "1"

    def finish():
        if keep:
            print(f"{KEEP}=1: the temporary files are kept in {root}", file=sys.stderr)
        else:
            shutil.rmtree(root, ignore_errors=True)

    atexit.register(finish)
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) == signal.SIG_DFL:
            signal.signal(number, lambda received, frame: sys.exit(128 + received))
    previous = sys.excepthook

    def failed(kind, value, traceback):
        previous(kind, value, traceback)
        if not keep and kind is not KeyboardInterrupt:
            print(f"(the run's temporary files are removed; {KEEP}=1 keeps them)", file=sys.stderr)

    sys.excepthook = failed
    return root
