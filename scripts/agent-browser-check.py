#!/usr/bin/env python3
"""Proof of the agents' headless browser on agent-compute-01 (docs/guides/agent-compute.md "Browser").

Run as the account under test, on that host: `python3 scripts/agent-browser-check.py [--sessions 2]`.
It starts the browser server exactly as Claude Code does (the registered command, MCP over stdin and stdout), opens a
page it serves itself on 127.0.0.1, and checks: the server initializes and lists its tools; Chromium starts with its
sandbox (no --no-sandbox on any process); navigation, a screenshot, the page's console error and its network request
are seen; a cookie set in one session is absent from the next (sessions share nothing); no browser process listens on
a TCP port; and no process of a session is left when it ends. Standard library only; it changes nothing on the host
beyond its own temporary folder. Exit status 0 only when every check passed.
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time

COMMAND = os.environ.get("AGENT_BROWSER_COMMAND", "/usr/local/bin/dokulab-playwright-mcp")
PAGE = b"""<!doctype html><title>dokulab browser check</title><h1 id=h>ready</h1>
<script>console.error('dokulab-check-error'); fetch('/data.json').then(r => r.json()).then(d => {
document.getElementById('h').textContent = 'cookie=' + (document.cookie || 'none') + ' data=' + d.ok;
document.cookie = 'seen=yes; path=/'; });</script>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body, kind = (b'{"ok": true}', "application/json") if self.path == "/data.json" else (PAGE, "text/html")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Session:
    def __init__(self, cwd: str):
        self.proc = subprocess.Popen([COMMAND], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd=cwd, start_new_session=True)
        self.n = 0
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "agent-browser-check", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, message: dict):
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method: str, params: dict) -> dict:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError(f"the server closed its output during {method}")
            reply = json.loads(line)
            if reply.get("id") == self.n:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply["result"]

    def tool(self, name: str, arguments: dict | None = None) -> str:
        result = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise RuntimeError(f"{name}: {text[:300]}")
        return text

    def processes(self) -> list[tuple[int, str, dict]]:
        """Every live process of this session: the server and all its descendants (pid, command line, status fields)."""
        parents, info = {}, {}
        for entry in pathlib.Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                status = dict(line.split(":\t", 1) for line in (entry / "status").read_text().splitlines() if ":\t" in line)
                command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            parents[int(entry.name)] = int(status.get("PPid", "0"))
            info[int(entry.name)] = (command, status)
        found, wanted = [], {self.proc.pid}
        while True:
            more = {p for p, parent in parents.items() if parent in wanted} - wanted
            if not more:
                break
            wanted |= more
        for pid in sorted(wanted):
            if pid in info:
                found.append((pid, *info[pid]))
        return found

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=int, default=2, help="sessions open at the same time (default 2)")
    args = parser.parse_args()
    results: list[tuple[bool, str]] = []

    def check(ok: bool, what: str):
        results.append((bool(ok), what))
        print(f"{'ok  ' if ok else 'FAIL'} {what}", flush=True)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    with tempfile.TemporaryDirectory(prefix="agent-browser-check-") as work:
        sessions = [Session(work) for _ in range(args.sessions)]
        check(True, f"{len(sessions)} browser server(s) initialized through {COMMAND}")
        tools = {t["name"] for t in sessions[0].call("tools/list", {})["tools"]}
        needed = {"browser_navigate", "browser_snapshot", "browser_take_screenshot", "browser_console_messages",
                  "browser_network_requests"}
        check(needed <= tools, f"tools listed ({len(tools)}), with navigation, snapshot, screenshot, console and network")
        check(not any("chrome" in c for s in sessions for _, c, _ in s.processes()), "no browser runs before the first browser call")
        pids = set()
        for i, s in enumerate(sessions):
            first = s.tool("browser_navigate", {"url": url})
            time.sleep(1.5)
            page = s.tool("browser_snapshot")
            check("cookie=none" in page and "data=true" in page, f"session {i + 1}: page opened, its request answered, no cookie from another session")
            if i == 0:
                again = s.tool("browser_navigate", {"url": url})
                time.sleep(1.5)
                check("cookie=seen=yes" in s.tool("browser_snapshot"), "session 1: its own cookie is kept within the session")
                del again
            shot = pathlib.Path(work) / f"shot-{i}.png"
            s.tool("browser_take_screenshot", {"filename": str(shot)})
            check(shot.is_file() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and shot.stat().st_size > 1000,
                  f"session {i + 1}: screenshot written ({shot.stat().st_size if shot.is_file() else 0} bytes, PNG)")
            check("dokulab-check-error" in s.tool("browser_console_messages"), f"session {i + 1}: the page's console error is reported")
            check("data.json" in s.tool("browser_network_requests"), f"session {i + 1}: the page's network request is listed")
            del first
            procs = s.processes()
            browser = [(p, c, st) for p, c, st in procs if "/chrome" in c]
            check(bool(browser), f"session {i + 1}: its own browser runs ({len(browser)} processes)")
            check(not any("--no-sandbox" in c or "--disable-setuid-sandbox" in c for _, c, _ in browser), f"session {i + 1}: Chromium is started without --no-sandbox")
            # The sandbox seen from outside: a renderer lives in a nested PID namespace (two ids in NSpid) under a
            # seccomp filter (Seccomp 2).
            renderers = [st for _, c, st in browser if "--type=renderer" in c]
            check(bool(renderers) and all(len(st.get("NSpid", "").split()) >= 2 and st.get("Seccomp") == "2" for st in renderers),
                  f"session {i + 1}: the renderer runs sandboxed (own PID namespace, seccomp filter)")
            check(not any("--remote-debugging-port" in c for _, c, _ in browser), f"session {i + 1}: no debugging port (the browser is driven over a pipe)")
            pids.update(p for p, _, _ in procs)
        listening = subprocess.run(["ss", "-Hltnp"], capture_output=True, text=True).stdout
        mine = [line for line in listening.splitlines() if any(f"pid={p}," in line for p in pids)]
        check(not mine, "no process of a session listens on a TCP port")
        rss = 0
        for p in pids:
            try:
                rss += int(next(l for l in pathlib.Path(f"/proc/{p}/status").read_text().splitlines() if l.startswith("VmRSS")).split()[1])
            except (OSError, StopIteration):
                pass
        print(f"info resident memory of {len(sessions)} session(s) with one page each: {rss // 1024} MiB (shared pages counted per process)")
        for s in sessions:
            s.close()
        time.sleep(2)
        left = [p for p in pids if pathlib.Path(f"/proc/{p}").exists()]
        check(not left, f"no process is left after the sessions ended ({len(pids)} had run)")
    server.shutdown()
    failed = [w for ok, w in results if not ok]
    print(f"{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
