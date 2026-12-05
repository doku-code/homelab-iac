"""Test-only: a fake of Windmill's API without a socket (TASK-056 round f, the merge gate denies loopback).

scripts/plane-sync.py asks Windmill with urllib.request.urlopen, which goes through the opener that
urllib.request.install_opener sets. On the tests' PYTHONPATH (this directory, like the relay override beside it),
sitecustomize calls `install()`: when TEST_FAKE_WINDMILL names a JSON file, every urlopen is answered by `Handler`
from that file; when the variable is unset it does nothing (no production script or Make target sets it,
tests/plane-orchestration.py checks). In-process tests use `opener(path)` with install_opener themselves.

The file: {"schedule": [status, body], "queue": [status, body], "down": false}. Only https://windmill.doku-lab.net
is answered: `/api/w/homelab/schedules/get/...` from "schedule", `/api/w/homelab/jobs/queue/list` from "queue",
anything else 404; a status of 400 or more is an HTTPError (404: an absent schedule); "down" is a URLError (an
unreachable Windmill). Any other scheme, host or port is refused with a URLError, so nothing ever reaches the network.
Each request is appended to `<file>.log` as one JSON line [path with query, Authorization header].
"""
from __future__ import annotations

import email.message
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from pathlib import Path

HOST = "windmill.doku-lab.net"
SCHEDULES = "/api/w/homelab/schedules/get/"
QUEUE = "/api/w/homelab/jobs/queue/list"


class Handler(urllib.request.BaseHandler):
    handler_order = 50  # before the proxy and the real HTTP(S) handlers

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def https_open(self, request):
        parts = urllib.parse.urlsplit(request.full_url)
        if parts.hostname != HOST or parts.port not in (None, 443) or parts.username:
            raise urllib.error.URLError(f"the fake Windmill answers only https://{HOST} (asked {parts.scheme}://{parts.netloc})")
        state = json.loads(self.path.read_text())
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        with open(f"{self.path}.log", "a", encoding="utf-8") as log:
            log.write(json.dumps([target, request.get_header("Authorization")]) + "\n")
        if state.get("down"):
            raise urllib.error.URLError("the fake Windmill is down")
        if parts.path.startswith(SCHEDULES):
            status, body = state["schedule"]
        elif parts.path == QUEUE:
            status, body = state["queue"]
        else:
            status, body = 404, {"error": "not found"}
        data = json.dumps(body).encode()
        headers = email.message.Message()
        headers["Content-Type"] = "application/json"
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "fake", headers, io.BytesIO(data))
        response = urllib.response.addinfourl(io.BytesIO(data), headers, request.full_url, status)
        response.msg = "OK"
        return response

    def http_open(self, request):
        raise urllib.error.URLError(f"the fake Windmill answers only https://{HOST}")


def opener(path: str | Path) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(Handler(path))


def install() -> bool:
    """Install the fake for this process when TEST_FAKE_WINDMILL is set; otherwise do nothing."""
    path = os.environ.get("TEST_FAKE_WINDMILL")
    if not path:
        return False
    urllib.request.install_opener(opener(path))
    return True


class State:
    """The tests' side of the file: `schedule` (also `answer`), `queue`, `down`, `requests`; `env` for a subprocess."""

    def __init__(self, path: str | Path, schedule=(404, {"error": "not found"}), queue=(200, [])):
        self.path = Path(path)
        self.path.write_text(json.dumps({"schedule": list(schedule), "queue": list(queue), "down": False}))
        Path(f"{self.path}.log").write_text("")

    def _set(self, key, value):
        data = json.loads(self.path.read_text())
        data[key] = list(value) if isinstance(value, tuple) else value
        self.path.write_text(json.dumps(data))

    schedule = property(lambda self: tuple(json.loads(self.path.read_text())["schedule"]),
                        lambda self, value: self._set("schedule", value))
    answer = schedule
    queue = property(lambda self: tuple(json.loads(self.path.read_text())["queue"]),
                     lambda self, value: self._set("queue", value))
    down = property(lambda self: json.loads(self.path.read_text())["down"], lambda self, value: self._set("down", value))

    @property
    def requests(self) -> list[tuple[str, str | None]]:
        return [tuple(json.loads(line)) for line in Path(f"{self.path}.log").read_text().splitlines() if line]

    @property
    def env(self) -> dict[str, str]:
        return {"TEST_FAKE_WINDMILL": str(self.path)}
