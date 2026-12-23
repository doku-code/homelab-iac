"""Local state files and run locks of this repository's scripts (work package #362, inventory L1).

- `write_json_atomic(path, data)`: the JSON record goes to a private temporary file beside it (mkstemp: mode 0600, a
  name no other run shares), is flushed and fsynced, then renamed over the record. A crash, a full disk or an
  unserialisable value leaves the old record whole; the temporary file is removed and the error raised.
- `Lock(path)`: an exclusive flock on a lock file. `acquire(wait)` tries at once and then every `poll` seconds until
  `wait` seconds have passed; it returns whether this run holds the lock. `exclusive(path, wait)` is the same as a
  context manager that yields that answer. The lock is the kernel's: it ends with the process, and another process
  holding it blocks it, whatever its language. `inherit()` makes a held lock's descriptor inheritable, so a process
  that then execs another program hands the lock to it (#697: the Remote Control server keeps its directory's lock).

The callers keep their own refusals, messages and exit codes: this module returns or raises OSError only.
Standard library only.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterator


def write_json_atomic(path, data: Any, *, indent: int = 1) -> None:
    """`data` as sorted JSON with a final newline, written whole or not at all (see the module's docstring)."""
    path = Path(path)
    text = json.dumps(data, indent=indent, sort_keys=True) + "\n"   # an unserialisable value fails before any write
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


class Lock:
    """An exclusive flock on `path` (created if missing; its directory too, with `dir_mode`)."""

    def __init__(self, path, *, dir_mode: int | None = None):
        self.path, self.dir_mode, self.handle = Path(path), dir_mode, None

    def acquire(self, wait: float = 0.0, *, poll: float = 0.1, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic) -> bool:
        if self.dir_mode is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=self.dir_mode)
        handle = open(self.path, "a", encoding="utf-8")
        deadline = clock() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.handle = handle
                return True
            except BlockingIOError:
                if clock() >= deadline:
                    handle.close()
                    return False
                sleep(poll)
            except BaseException:
                handle.close()
                raise

    def inherit(self) -> int:
        """The held lock's descriptor, made inheritable: an exec keeps it, and with it the lock, until the new program
        and every child that inherited it have ended. RuntimeError when this run does not hold the lock."""
        if self.handle is None:
            raise RuntimeError(f"{self.path}: the lock is not held")
        os.set_inheritable(self.handle.fileno(), True)
        return self.handle.fileno()

    def release(self) -> None:
        if self.handle is not None:
            try:
                fcntl.flock(self.handle, fcntl.LOCK_UN)
            finally:
                self.handle.close()
                self.handle = None


@contextlib.contextmanager
def exclusive(path, wait: float = 0.0, **kwargs) -> Iterator[bool]:
    """Yields True while this run holds the lock on `path`, False when another run held it for `wait` seconds."""
    lock = Lock(path)
    held = lock.acquire(wait, **kwargs)
    try:
        yield held
    finally:
        if held:
            lock.release()
