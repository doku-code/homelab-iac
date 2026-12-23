"""The read-only Proxmox VE API client of this repository's scripts (TASK-109, audit A1-05).

GET only: there is no method that sends anything else. TLS is verified against the system store or `cafile`; a caller
that needs another policy passes its own `context`. The token (`user@realm!name=secret`) goes into the Authorization
header only, never into a message or a repr, and as an unredirected header (#823): urllib never sends it again
after a redirect, to another origin or the same one (the rule of scripts/http_json.py for an Authorization header,
#362); the redirected request goes out without it. HTTP errors propagate as urllib.error.HTTPError, so each caller
keeps its own handling (a refused path recorded, a failure raised).

Users: scripts/netbox-sync.py, disposable-vm.py, pve-discover.py, pbs-proxmox.py, media-audit.py,
ci-runner-pool-preflight.py. tests/collection-adoption.py fails when a new `PVEAPIToken=` client appears elsewhere.
"""
from __future__ import annotations

import json
import ssl
import urllib.parse
import urllib.request
from typing import Any


class ProxmoxReader:
    """GET requests against `<endpoint>/api2/json`; returns the answer's `data`."""

    def __init__(self, endpoint: str, token: str, cafile: str | None = None, *, context: ssl.SSLContext | None = None,
                 timeout: float = 20.0):
        self.base = endpoint.rstrip("/") + "/api2/json"
        self._token = f"PVEAPIToken={token}"
        self.context = context or ssl.create_default_context(cafile=cafile)
        self.timeout = timeout

    def __repr__(self) -> str:
        return f"ProxmoxReader({self.base!r})"

    def url(self, api_path: str, /, **params: Any) -> str:
        return self.base + api_path + (("?" + urllib.parse.urlencode(params)) if params else "")

    def get(self, api_path: str, /, **params: Any) -> Any:
        """`params` become the query string; positional-only `api_path`, so a query parameter may be named `path`."""
        request = urllib.request.Request(self.url(api_path, **params), headers={"Accept": "application/json"},
                                         method="GET")
        request.add_unredirected_header("Authorization", self._token)
        with urllib.request.urlopen(request, context=self.context, timeout=self.timeout) as response:  # noqa: S310
            return json.load(response)["data"]
