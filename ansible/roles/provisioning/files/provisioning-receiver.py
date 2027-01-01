#!/usr/bin/env python3
"""Keeps the hardware observations sent by machines in discovery (#1107). Standard library, loopback, behind nginx.

Anyone on the LAN can send one: nothing is trusted or acted on here. Only the size, the JSON form and the schema's name
are checked; the controller checks the rest (proxmox-install-check-observation) and a person decides. At most KEEP files:
when full, new ones are refused and none is ever replaced. Each has a name of its own, never one the sender chose."""
import hashlib
import http.server
import json
import sys
import time
from pathlib import Path

SCHEMA = "doku.hardware-observation/1"
LIMIT = 1 << 20
KEEP = 200


def store(directory, body, now):
    """(HTTP status, text): the observation kept under its time and digest, or why not."""
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return 400, "not JSON"
    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        return 400, f"not a {SCHEMA}"
    digest = hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]
    kept = [p.name for p in directory.glob("*.json")]
    if any(name.endswith(f"-{digest}.json") for name in kept):
        return 200, digest
    if len(kept) >= KEEP:
        return 507, "full: a person removes the handled ones on the provisioning server"
    partial = directory / f".{digest}"
    partial.write_bytes(body)
    partial.rename(directory / f"{time.strftime('%Y%m%dT%H%M%SZ', now)}-{digest}.json")
    return 201, digest


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 20

    def do_POST(self):
        size = self.headers.get("Content-Length", "")
        if not size.isascii() or not size.isdigit() or not 0 < int(size) <= LIMIT:
            code, text = 413, "a Content-Length of at most 1 MiB"
        else:
            code, text = store(Path(self.server.directory), self.rfile.read(int(size)), time.gmtime())
        answer = (text + "\n").encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


def main(port, directory):
    server = http.server.HTTPServer(("127.0.0.1", int(port)), Handler)
    server.directory = directory
    server.serve_forever()


if __name__ == "__main__":
    main(*sys.argv[1:3])
