#!/usr/bin/env python3
"""scripts/local_state.py (work package #362, inventory L1): the scripts' one atomic JSON write and one run lock.

Offline: files in the run's scratch directory, a second process holding a lock. tests/shared-clients.py stops a
private copy from reappearing in scripts/.
"""
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/fixtures"))
sys.path.insert(0, str(ROOT / "scripts"))
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends
import local_state  # noqa: E402

HOLD = ("import fcntl, sys, time\nf = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\nsys.stdin.read()\n")


def leftovers(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


def test_write(base: Path):
    record = base / "deep/er/state.json"
    local_state.write_json_atomic(record, {"b": 1, "a": [1, 2]})
    assert record.read_text() == '{\n "a": [\n  1,\n  2\n ],\n "b": 1\n}\n', "sorted, indent 1, a final newline"
    assert stat.S_IMODE(record.stat().st_mode) == 0o600, "private, as the temporary file was created"
    local_state.write_json_atomic(record, {"a": 1}, indent=2)
    assert json.loads(record.read_text()) == {"a": 1} and record.read_text().startswith('{\n  "a"')
    # an unserialisable value: nothing written, the old record whole, no temporary file
    try:
        local_state.write_json_atomic(record, {"x": object()})
        raise AssertionError("an unserialisable value is refused")
    except TypeError:
        pass
    assert json.loads(record.read_text()) == {"a": 1} and leftovers(record.parent) == []
    # a failure at the rename (a full disk, a read-only directory): raised, the temporary file removed
    with mock.patch.object(local_state.os, "replace", side_effect=OSError(28, "No space left on device")):
        try:
            local_state.write_json_atomic(record, {"a": 2})
            raise AssertionError("the OSError reaches the caller")
        except OSError as error:
            assert error.errno == 28
    assert json.loads(record.read_text()) == {"a": 1} and leftovers(record.parent) == []
    # fsync before the rename: the record on disk is never one whose content was not flushed
    calls = []
    real_fsync, real_replace = os.fsync, os.replace
    with mock.patch.object(local_state.os, "fsync", side_effect=lambda fd: calls.append("fsync") or real_fsync(fd)), \
            mock.patch.object(local_state.os, "replace", side_effect=lambda a, b: calls.append("replace") or real_replace(a, b)):
        local_state.write_json_atomic(record, {"a": 3})
    assert calls == ["fsync", "replace"], calls
    # two writers never share a temporary name
    names = []
    real_mkstemp = local_state.tempfile.mkstemp
    with mock.patch.object(local_state.tempfile, "mkstemp", side_effect=lambda **k: names.append(real_mkstemp(**k)) or names[-1]):
        local_state.write_json_atomic(record, {"a": 4})
        local_state.write_json_atomic(record, {"a": 5})
    assert names[0][1] != names[1][1] and Path(names[0][1]).name.startswith(".state.json.")


def test_lock(base: Path):
    path = base / "locks/run.lock"
    first, second = local_state.Lock(path), local_state.Lock(path)
    assert first.acquire() and path.exists(), "created with its directory"
    assert not second.acquire(), "a second open file description is refused at once (flock, not a convention)"
    waits, now = [], [0.0]

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds
    assert not second.acquire(5, poll=2, sleep=sleep, clock=lambda: now[0]) and waits == [2, 2, 2], waits
    assert second.handle is None, "a refused acquire keeps no file open"
    first.release()
    first.release()   # twice is harmless
    assert second.acquire()
    second.release()
    with local_state.exclusive(path) as held:
        assert held
        with local_state.exclusive(path) as again:
            assert again is False
    with local_state.exclusive(path) as held:
        assert held, "released when the block ends"
    private = local_state.Lock(base / "private/dir/x.lock", dir_mode=0o700)
    assert private.acquire()
    # The permission bits only: a set-group-ID bit inherited from the parent (the merge gate's run area) is not ours.
    assert stat.S_IMODE((base / "private/dir").stat().st_mode) & 0o777 == 0o700 & ~_umask()
    private.release()
    # another process holding the lock blocks this one; its exit frees it
    holder = subprocess.Popen([sys.executable, "-I", "-c", HOLD, str(path)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with local_state.exclusive(path, 0.3) as held:
            assert held is False, "another process's flock"
    finally:
        holder.stdin.close()
        holder.wait(timeout=30)
    with local_state.exclusive(path) as held:
        assert held


EXEC_HOLDER = r'''
import os, sys
sys.path.insert(0, sys.argv[2])
import local_state
lock = local_state.Lock(sys.argv[1])
assert lock.acquire()
if sys.argv[3] == "inherit":
    lock.inherit()
os.execv(sys.executable, [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(60)"])
'''


def test_inherit(base: Path):
    """#697: a lock made inheritable passes through an exec and ends with the program that replaced the process;
    without inherit() the exec releases it (Python's descriptors are not inheritable by default)."""
    path = base / "inherit" / "server.lock"
    try:
        local_state.Lock(path).inherit()
        raise AssertionError("inherit() of a lock not held")
    except RuntimeError:
        pass
    for mode, held_after_exec in (("inherit", True), ("plain", False)):
        child = subprocess.Popen([sys.executable, "-c", EXEC_HOLDER, str(path), str(ROOT / "scripts"), mode],
                                 stdout=subprocess.PIPE, text=True)
        try:
            assert child.stdout.readline() == "ready\n"
            other = local_state.Lock(path)
            got = other.acquire()
            assert got is not held_after_exec, (mode, got)
            if got:
                other.release()
        finally:
            child.kill()
            child.wait(timeout=30)
            child.stdout.close()
        after = local_state.Lock(path)
        assert after.acquire(), "the lock ends with the program that held it"
        after.release()


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def test_layout(base: Path):
    """scripts/local-layout.py: the guide's table is the layout; strays and old logs are named, nothing is changed."""
    spec = importlib.util.spec_from_file_location("local_layout", ROOT / "scripts/local-layout.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    allowed = tool.layout(tool.GUIDE.read_text())
    assert {"logs/", "work/", "inventory/", "recovery/", "secret-store"} <= allowed
    folder = base / "local"
    for name in ("logs/2026-10", "recovery", "logs-2"):
        (folder / name).mkdir(parents=True)
    for name in ("secret-store", "recovery.txt", "logs/2026-10/a.log", "logs/2026-10/b.log"):
        (folder / name).write_text("x")
    now = (folder / "logs/2026-10/b.log").stat().st_mtime
    os.utime(folder / "logs/2026-10/a.log", (now - 61 * 86400,) * 2)
    assert tool.misplaced(folder, allowed) == ["logs-2/", "recovery.txt"], "a name is matched whole, with its kind"
    assert tool.old_logs(folder, now) == ["logs/2026-10/a.log"]
    assert (folder / "logs/2026-10/a.log").exists() and (folder / "recovery.txt").exists()
    for path in re.findall(r'\.local/[a-z0-9-]+-inventory\.json', (ROOT / "Makefile").read_text()):
        raise AssertionError(f"{path}: inventories go to .local/inventory/")


def main():
    base = Path(scratch.install())
    test_write(base)
    test_lock(base)
    test_inherit(base)
    test_layout(base)
    print("PASS: local-state (atomic JSON write: sorted, private, fsynced, whole or not at all, no shared temporary "
          "name; the run lock: flock across file descriptions and processes, bounded wait, release, kept across an exec "
          "when inherited)")


if __name__ == "__main__":
    main()
