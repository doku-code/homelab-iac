"""TrueNAS for this repository's scripts: one session and one job wait (#362, inventory T1).

- `connect(fail)`: the WebSocket session of services/observability/truenas-exporter.py (the client lives with the
  exporter, which must stay a single file). TRUENAS_API_KEY is checked before the exporter is loaded; without it
  `fail(message)` is called (the caller's own `die`, its prefix and exit code). The certificate TrueNAS was installed
  with is not verified unless TRUENAS_VERIFY says otherwise.
- `wait(session, job, what, minutes, fail=None)`: polls core.get_jobs every 5 seconds until the job ends; a job that
  did not succeed, or one still running after `minutes`, is `fail(message)`, or JobFailed (a RuntimeError) without
  `fail`. The message names `what`, the state and at most 400 characters of TrueNAS's error, never the session.
"""
from __future__ import annotations

import importlib.util
import os
import time
from pathlib import Path
from typing import Callable, NoReturn

ROOT = Path(__file__).resolve().parents[1]
EXPORTER = ROOT / "services/observability/truenas-exporter.py"
MISSING_KEY = "set TRUENAS_API_KEY in the environment (scripts/secrets.py run /truenas -- …)"
POLL = 5   # seconds between two reads of a job
ENDED = ("SUCCESS", "FAILED", "ABORTED")


class JobFailed(RuntimeError):
    pass


def connect(fail: Callable[[str], NoReturn]):
    os.environ.setdefault("TRUENAS_VERIFY", "false")  # the certificate TrueNAS was installed with
    if not os.environ.get("TRUENAS_API_KEY"):
        fail(MISSING_KEY)
        raise SystemExit(1)   # a `fail` that returned: never connect without the key
    spec = importlib.util.spec_from_file_location("truenas_exporter", EXPORTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.connect()


def wait(session, job, what: str, minutes: int, fail: Callable[[str], NoReturn] | None = None, *,
         sleep: Callable[[float], None] = time.sleep) -> None:
    def failed(message):
        if fail is not None:
            fail(message)
        raise JobFailed(message)

    for _ in range(minutes * 60 // POLL):
        (state,) = session.call("core.get_jobs", [["id", "=", job]])
        if state["state"] in ENDED:
            if state["state"] != "SUCCESS":
                failed(f"{what}: {state['state']}: {(state.get('error') or '')[:400]}")
            return
        sleep(POLL)
    failed(f"{what}: still running after {minutes} minutes")
