"""The one lock of every Plane writer on this host (TASK-056, docs/guides/plane.md "One writer at a time").

The reconciliation (scripts/plane-sync.py reconcile, run by Make), the orchestration events and their replay
(scripts/plane-task.py), promotion and the broker (plane_broker.run: `plane-task.py broker`, the systemd timer,
`make plane-board`) take the same lock file, so their compare-and-set writes never interleave locally. The lock
is `PLANE_SYNC_LOCK`, else `plane-sync.lock` beside the state directory (`PLANE_SYNC_DIR`, default
`.local/plane-sync`): `.local/plane-sync.lock`.

Windmill runs on another host and cannot see this file: **Windmill and the local writers are not serialised by a
lock**, only by the SDK's compare-and-set (an item changed between a run's read and its write is not written and is
reported as a conflict). The scheduled reconciliation is one run at a time by its own concurrency limit, and a local
apply runs only when Windmill confirms that schedule is disabled, or with PLANE_SYNC_LOCAL=1 (plane-sync.py's
schedule check); events and the broker do not check the schedule.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WAIT = 300


class Busy(RuntimeError):
    """Another Plane writer holds the lock."""


def state_dir() -> Path:
    return Path(os.environ.get("PLANE_SYNC_DIR") or ROOT / ".local/plane-sync")


def lock_path() -> Path:
    named = os.environ.get("PLANE_SYNC_LOCK")
    if named:
        path = Path(named)
        return path if path.is_absolute() else ROOT / path
    return state_dir().parent / "plane-sync.lock"


def wait_seconds() -> float:
    text = os.environ.get("PLANE_SYNC_LOCK_WAIT", "")
    return float(text) if text.isdigit() else DEFAULT_WAIT


@contextlib.contextmanager
def writer(wait: float | None = None):
    """Hold the lock; wait up to `wait` seconds (default PLANE_SYNC_LOCK_WAIT, else 300; 0: do not wait), then
    raise Busy."""
    wait = wait_seconds() if wait is None else wait
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy(f"another Plane writer holds {path}") from None
                time.sleep(0.2)
        yield path
