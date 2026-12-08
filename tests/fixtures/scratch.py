"""One temporary directory per test run, removed when the run ends (TASK-112).

`scratch.install()` at the top of a test creates `$TMPDIR/s.XXXXXXXX` and points the process at it:
`tempfile.tempdir` (every mkdtemp, mkstemp, NamedTemporaryFile and TemporaryDirectory of the test and of the scripts it
imports) and the `TMPDIR` its children inherit. A child started with an environment of its own gets TMPDIR only if the
test passes it on. tests/tempdirs.py shows what follows:

- the process that called install() removes the directory when it exits (success, a failed assertion, Ctrl-C) and when
  SIGTERM or SIGHUP stops it; for a signal it then dies of that same signal at once, as without this module (a shell
  sees 143 for TERM);
- any other process (a forked pool worker, a bare os.fork() child) never removes it, and a signal stops it at once with
  the default action: a pool whose groups catch BaseException does not run on after TERM;
- SIGKILL leaves the directory; TEST_KEEP_TMP=1 keeps it and prints its path, and a failed assertion says so.

The prefix is short on purpose: the merge gate budgets its TMPDIR's length because terraform and tofu plugin sockets
under it must stay below the socket path limit (tests/merge-gate.py); s.XXXXXXXX adds 11 bytes.
The workstation's /tmp is a memory-backed filesystem shared by every session; leftover test directories filled it on
2026-12-07.
"""
from __future__ import annotations

import atexit
import os
import shutil
import signal
import sys
import tempfile

KEEP = "TEST_KEEP_TMP"
_root: str | None = None


def install(name: str = "") -> str:
    """The run's directory (created on the first call; a second call returns the same one). NAME only labels the
    TEST_KEEP_TMP message."""
    global _root
    if _root is not None:
        return _root
    root = _root = tempfile.mkdtemp(prefix="s.")
    owner = os.getpid()
    tempfile.tempdir = root
    os.environ["TMPDIR"] = root
    keep = os.environ.get(KEEP) == "1"

    def finish():
        if os.getpid() != owner:
            return
        if keep:
            print(f"{KEEP}=1: the temporary files{' of ' + name if name else ''} are kept in {root}", file=sys.stderr)
        else:
            shutil.rmtree(root, ignore_errors=True)

    def stopped(number, frame, chained=None):
        if os.getpid() == owner:
            finish()
        if callable(chained):  # a handler set before this one (tests/fixtures/reaper.py's): its work, then it dies
            chained(number, frame)
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)

    atexit.register(finish)
    # Installed over the default or over another Python handler (reaper.install() before this: the order of the two
    # does not matter, TASK-122); never over an ignored signal.
    for number in (signal.SIGTERM, signal.SIGHUP):
        before = signal.getsignal(number)
        if before == signal.SIG_DFL or callable(before):
            signal.signal(number, lambda n, f, chained=before: stopped(n, f, chained))
    previous = sys.excepthook

    def failed(kind, value, traceback):
        previous(kind, value, traceback)
        if os.getpid() == owner and not keep and kind is not KeyboardInterrupt:
            print(f"(the run's temporary files are removed; {KEEP}=1 keeps them)", file=sys.stderr)

    sys.excepthook = failed
    return root
