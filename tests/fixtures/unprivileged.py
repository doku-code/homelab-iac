"""Run a test as nobody when it was started as root (#798).

validate.yml runs every test as root in its CI container; the merge gate and the workstation run them as an ordinary
account. A test whose cases rest on file permissions (a directory it makes read-only so a write fails, a script that
refuses root) passes as an account and fails as root, which file modes do not bind. `drop()` at the start of such a
test makes it run as nobody (uid and gid 65534, no supplementary groups) when it is root, so every case runs as it does
everywhere else and nothing is skipped; as any other account it does nothing.

What it does as root, in this order:
- chowns to nobody the paths it is handed (the run's scratch directory, tests/fixtures/scratch.py, created as root
  when the test imported it), so the test can write there and remove it when it ends;
- creates a home directory for nobody (below the scratch directory when there is one; removed when the run ends);
- drops the groups, the gid and the uid, in that order, for good, then makes the process dumpable again (the uid change
  cleared the flag);
- sets HOME, USER and LOGNAME (getpass.getuser() reads them) and turns off bytecode writing: the checkout stays root's,
  read only.

tests/merge-gate.py drops root the same way with its own copy (it also lets git read the root-owned checkout).
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile

NOBODY = 65534


def drop(handed=()) -> bool:
    """Become nobody if this process is root; True when it was. HANDED: paths to give to nobody first."""
    if os.geteuid() != 0:
        return False
    home = tempfile.mkdtemp(prefix="home.")
    for path in (*handed, home):
        os.chown(path, NOBODY, NOBODY)
    os.setgroups([])
    os.setgid(NOBODY)
    os.setuid(NOBODY)
    # getgroups may list the effective gid itself (POSIX leaves it open); any other group was not dropped.
    assert (os.getuid(), os.geteuid(), os.getgid(), os.getegid()) == (NOBODY,) * 4 and set(os.getgroups()) <= {NOBODY}, \
        "root was not dropped"
    # The uid change cleared the process's dumpable flag: its /proc/<pid> links would be unreadable even to nobody, as
    # no process started as nobody is (a process scan such as lead-worktrees.sh's then fails closed on it, #831).
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.prctl(4, 1, 0, 0, 0) == 0 and libc.prctl(3, 0, 0, 0, 0) == 1, "dumpable again (PR_SET_DUMPABLE)"
    atexit.register(shutil.rmtree, home, True)  # nobody's now, so nobody can remove it
    os.environ.update(HOME=home, USER="nobody", LOGNAME="nobody", PYTHONDONTWRITEBYTECODE="1")
    sys.dont_write_bytecode = True
    return True
