#!/usr/bin/env python3
"""Proof of the agents' browsers on agent-compute-01 (docs/guides/agent-compute.md "Browser", #635, #1066).

Run as the account under test, on that host: `python3 scripts/agent-browser-check.py [--sessions 2]`.
It starts the browser server exactly as Claude Code does (the registered command, MCP over stdin and stdout), and
dokulab-browser's other modes, against pages it serves itself on 127.0.0.1, and checks:
- the session's group (the probe of #1066's review): this process's unit, its OOMPolicy, MemoryHigh, MemoryMax and
  Delegate as systemd reports them, and each browser's group beside it (the same group as the session is reported, a
  fact, not a failure). Without a user manager the check passes only when the unit says OOMPolicy=continue; while it
  says stop, the browser must be refused with that reason, and nothing else is run;
- ephemeral (the registered command): the server initializes and lists its tools; Chromium starts with its sandbox (no
  --no-sandbox on any process, the renderer in its own PID namespace under seccomp); navigation, a screenshot, a click,
  a download, an upload, the page's console error and its network request; a cookie set in one session is absent from
  the next (sessions share nothing); every process of the browser at oom_score_adj 800 or more (the kernel ends it
  before the agent); no debugging port, no process listening on a TCP port; nothing left when a session ends;
- the account's slots follow the browsers, not the servers: with per_account+1 servers open, the last browser call is
  refused in words while the others' browsers run, and allowed once one of them is closed (browser_close);
- the memory watch: with a copy of the configuration at watch_mib 256, a page that grows to 768 MiB (bounded) has its
  browser ended by the run, the next call says why, the one after works;
- a persistent profile (`dokulab-browser mcp --profile`, a profile created for the check and removed after): a session
  cookie kept across a restart, another origin blocked, a second browser on the profile refused as an error of that
  call, the lock free after the run is killed with SIGKILL, nothing left;
- headed (`--headed`): Xvfb started for the run and ended with it, a screenshot of the headed page;
- a person's sign-in (`dokulab-browser signin`), in an account the configuration lists (signin_accounts, the lead's):
  x11vnc on 127.0.0.1 only, asking for a password (VNC authentication, never none), the instructions printed, the
  browser in its own user scope where a user manager answers, everything ended when the run is stopped; in any other
  account, the sign-in refused;
- with `--oom`, and then only that: a page that grows without bound until the kernel ends it, inside this process's own
  group, which must have a small memory limit of its own (refused otherwise: never against the host's memory); the
  watch is set out of the way (a copy of the configuration) and the browser kept in that group (no user scope), so the
  kernel acts, the group goes on (its unit still active) and this process, the agent's stand-in, with it. As the lead:
  `systemd-run --user --scope -p MemoryMax=1500M -p MemorySwapMax=0 -p OOMPolicy=continue -- python3 scripts/agent-browser-check.py --oom`.
Where the account has a user manager (the lead's), it also checks that each browser runs in a user scope of
dokulabbrowsers.slice with its MemoryMax. The configuration is the one dokulab-browser reads (DOKULAB_BROWSER_CONFIG,
default /etc/dokulab/browser.json). Standard library only; it changes nothing on the host beyond its own temporary
folder and the profile it creates and removes. Exit status 0 only when every check passed.
"""
from __future__ import annotations

import argparse
import contextlib
import http.server
import json
import os
import pathlib
import pwd
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

COMMAND = os.environ.get("AGENT_BROWSER_COMMAND", "/usr/local/bin/dokulab-playwright-mcp")
WRAPPER = os.environ.get("AGENT_BROWSER_WRAPPER", "/usr/local/bin/dokulab-browser")
CONFIG = os.environ.get("DOKULAB_BROWSER_CONFIG", "/etc/dokulab/browser.json")
PAGE = b"""<!doctype html><title>dokulab browser check</title><h1 id=h>ready</h1>
<button id=b onclick="document.getElementById('h').textContent = 'clicked'">press</button>
<a id=d href="/file.txt" download>file</a>
<input id=f type=file onchange="document.getElementById('u').textContent = this.files[0].name"><p id=u>none</p>
<script>console.error('dokulab-check-error'); fetch('/data.json').then(r => r.json()).then(d => {
document.getElementById('h').textContent = 'cookie=' + (document.cookie || 'none') + ' data=' + d.ok;
document.cookie = 'seen=yes; path=/'; });</script>"""
# Grows by 64 MiB every 100 ms, up to ?mib= (without it: without bound, for --oom inside a small group only).
HOG = b"""<!doctype html><title>grows</title><h1 id=h>0</h1><script>const kept = [];
const cap = Number(new URLSearchParams(location.search).get('mib')) || Infinity; const grow = setInterval(() => {
if (kept.length * 64 >= cap) { clearInterval(grow); return; }
const b = new Uint8Array(64 * 1024 * 1024); b.fill(1); kept.push(b); document.getElementById('h').textContent = kept.length;
}, 100);</script>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        extra = {}
        if self.path == "/data.json":
            body, kind = b'{"ok": true}', "application/json"
        elif self.path == "/file.txt":
            body, kind = b"dokulab download\n", "text/plain"
            extra["Content-Disposition"] = 'attachment; filename="dokulab-check-file.txt"'
        elif self.path.split("?")[0] == "/hog":
            body, kind = HOG, "text/html"
        elif self.path in ("/set", "/who"):
            body, kind = f"<h1>cookie={self.headers.get('Cookie') or 'none'}</h1>".encode(), "text/html"
            if self.path == "/set":
                extra["Set-Cookie"] = "sid=abc; Path=/; HttpOnly"  # a session cookie: no expiry
        else:
            body, kind = PAGE, "text/html"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for key, value in extra.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def tree(root: int) -> list[tuple[int, str, dict]]:
    """`root` and all its descendants (pid, command line, status fields)."""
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
    wanted = {root}
    while True:
        more = {p for p, parent in parents.items() if parent in wanted} - wanted
        if not more:
            break
        wanted |= more
    return [(pid, *info[pid]) for pid in sorted(wanted) if pid in info]


class Session:
    def __init__(self, argv: list[str], cwd: str, initialize: bool = True, env: dict | None = None):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=cwd, start_new_session=True, env={**os.environ, **(env or {})})
        self.n = 0
        self.info: dict = {}
        if initialize:
            self.info = self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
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
                raise RuntimeError(f"the server closed its output during {method}: {self.proc.stderr.read().decode()[-300:]}")
            reply = json.loads(line)
            if reply.get("id") == self.n:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply["result"]

    def try_tool(self, name: str, arguments: dict | None = None) -> tuple[bool, str]:
        result = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        return not result.get("isError"), text

    def tool(self, name: str, arguments: dict | None = None) -> str:
        ok, text = self.try_tool(name, arguments)
        if not ok:
            raise RuntimeError(f"{name}: {text[:300]}")
        return text

    def text(self, url: str | None = None) -> str:
        if url:
            self.tool("browser_navigate", {"url": url})
        return self.tool("browser_evaluate", {"function": "() => document.body.innerText"})

    def processes(self) -> list[tuple[int, str, dict]]:
        return tree(self.proc.pid)

    def close(self) -> int:
        self.proc.stdin.close()
        try:
            return self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return self.proc.wait()


def low_scores(procs: list[tuple[int, str, dict]]) -> dict[int, int]:
    """The browser's processes (Chromium's and the server's: not the wrapper) below oom_score_adj 800."""
    low = {}
    for pid, command, _ in procs:
        if "/chrome" not in command and "cli.js" not in command:
            continue
        try:
            score = int(pathlib.Path(f"/proc/{pid}/oom_score_adj").read_text())
        except OSError:
            continue
        if score < 800:
            low[pid] = score
    return low


def user_manager() -> bool:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    return runtime == f"/run/user/{os.getuid()}" and os.path.exists(f"{runtime}/bus")


def cgroup_of(pid: int) -> str:
    for line in pathlib.Path(f"/proc/{pid}/cgroup").read_text().splitlines():
        if line.startswith("0::"):
            return line[3:]
    return ""


def group_oom_kills(group: str) -> int:
    """The kernel's OOM kills inside `group` and below (memory.events)."""
    try:
        for line in pathlib.Path(f"/sys/fs/cgroup{group}/memory.events").read_text().splitlines():
            if line.startswith("oom_kill "):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def load_config() -> dict:
    try:
        return json.loads(pathlib.Path(CONFIG).read_text())
    except (OSError, ValueError):
        return {}


def unit_of(group: str) -> tuple[str, bool] | None:
    parts = [part for part in group.split("/") if part]
    if not parts or not parts[-1].endswith((".scope", ".service")):
        return None
    return parts[-1], any(part.startswith("user@") and part.endswith(".service") for part in parts[:-1])


def unit_properties(config: dict, unit: tuple[str, bool], *names: str) -> dict:
    argv = [config.get("systemctl", "systemctl"), *(["--user"] if unit[1] else []), "show", "--", unit[0]]
    for name in names:
        argv[-2:-2] = ["-p", name]
    out = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def with_config(work: str, config: dict, **changes) -> dict:
    """A copy of dokulab-browser's configuration with some values changed, for one server (its environment)."""
    path = pathlib.Path(work) / f"browser-{os.urandom(3).hex()}.json"
    path.write_text(json.dumps({**config, **changes}))
    return {"DOKULAB_BROWSER_CONFIG": str(path)}


def roots(procs: list[tuple[int, str, dict]]) -> list[int]:
    """The browsers' main processes (Chromium without --type=)."""
    return [p for p, c, _ in procs if ("/chrome " in c + " " or "/chrome-headless-shell" in c) and "--type=" not in c]


class Done(Exception):
    """Nothing more to run (the scope says stop, or --oom ran)."""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=int, default=2, help="ephemeral sessions open at the same time (default 2)")
    parser.add_argument("--skip-profile", action="store_true", help="no persistent profile (and no sign-in)")
    parser.add_argument("--skip-headed", action="store_true")
    parser.add_argument("--skip-signin", action="store_true")
    parser.add_argument("--oom", action="store_true", help="only a page that grows until the kernel ends it, in a small group (see the docstring)")
    args = parser.parse_args()
    results: list[tuple[bool, str]] = []

    def check(ok: bool, what: str):
        results.append((bool(ok), what))
        print(f"{'ok  ' if ok else 'FAIL'} {what}", flush=True)

    servers = [http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    origin, other = (f"http://127.0.0.1:{s.server_address[1]}" for s in servers)
    url = origin + "/"
    scoped = user_manager()
    print(f"info {'a user manager answers: each browser in a user scope of dokulabbrowsers.slice' if scoped else 'no user manager: each browser in the caller scope'}")
    started = time.time()
    with contextlib.suppress(Done), tempfile.TemporaryDirectory(prefix="agent-browser-check-") as work:
        upload = pathlib.Path(work) / "dokulab-upload.txt"
        upload.write_text("upload\n")
        config = load_config()
        # ── The session's group: the probe ───────────────────────────────────────────────────────────────────────
        session_group = cgroup_of(os.getpid())
        unit = unit_of(session_group)
        props = unit_properties(config, unit, "OOMPolicy", "MemoryHigh", "MemoryMax", "Delegate") if unit else {}
        print(f"info this session's group: {session_group} ({', '.join(f'{k}={v}' for k, v in props.items()) or 'no unit'})")
        if not scoped:
            policy = props.get("OOMPolicy", "")
            check(policy == "continue", f"scope: the session's unit goes on when the kernel ends a process in it (OOMPolicy={policy or 'unknown'})")
            if policy == "stop":
                probe = Session([COMMAND], work)
                ok, said = probe.try_tool("browser_navigate", {"url": url})
                probe.close()
                check(not ok and "OOMPolicy=stop" in said, "scope: while it says stop, a browser is refused with that reason")
                print("info nothing else runs here until the scope says continue (the lead restarts the workers' supervisor)")
                raise Done

        # ── --oom: the kernel ends a browser, not the agent ───────────────────────────────────────────────────────
        if args.oom:
            try:
                limit = pathlib.Path(f"/sys/fs/cgroup{session_group}/memory.max").read_text().strip()
            except OSError:
                limit = ""
            small = limit.isdigit() and int(limit) <= 3 << 30
            check(small, f"oom: this process's group has a small memory limit of its own (memory.max {limit or 'unreadable'}; at most 3 GiB)")
            if small:
                before = group_oom_kills(session_group)
                # The watch out of the way and no user scope: the kernel acts, inside this group.
                hog = Session([WRAPPER, "mcp"], work, env={**with_config(work, config, watch_mib=1 << 20), "DOKULAB_BROWSER_NO_SCOPE": "1"})
                ended = ""
                try:
                    hog.try_tool("browser_navigate", {"url": origin + "/hog"})
                    deadline = time.monotonic() + 180
                    while time.monotonic() < deadline and group_oom_kills(session_group) == before:
                        time.sleep(1)
                    time.sleep(2)
                    ended = "its server still answers" if hog.proc.poll() is None else f"its server ended ({hog.proc.returncode})"
                finally:
                    hog_pids = {p for p, _, _ in hog.processes()}
                    hog.close()
                kills = group_oom_kills(session_group) - before
                check(kills > 0, f"oom: the kernel ended a process of the browser in this group ({kills} kill(s); {ended})")
                state = unit_properties(config, unit, "ActiveState").get("ActiveState", "") if unit else ""
                check(state == "active", f"oom: the group's unit goes on (ActiveState={state or 'unknown'}), this process with it")
                time.sleep(2)
                check(not [p for p in hog_pids if pathlib.Path(f"/proc/{p}").exists()], "oom: nothing of that browser left")
            raise Done

        # ── Ephemeral, the registered command ─────────────────────────────────────────────────────────────────────
        sessions = [Session([COMMAND], work) for _ in range(args.sessions)]
        check(len(sessions) == args.sessions and all(s.info.get("serverInfo") and s.proc.poll() is None for s in sessions),
              f"{len(sessions)} browser server(s) initialized through {COMMAND} ({sessions[0].info.get('serverInfo', {}).get('name', '?')})")
        tools = {t["name"] for t in sessions[0].call("tools/list", {})["tools"]}
        needed = {"browser_navigate", "browser_snapshot", "browser_take_screenshot", "browser_console_messages",
                  "browser_network_requests", "browser_click", "browser_file_upload", "browser_evaluate"}
        check(needed <= tools, f"tools listed ({len(tools)}), with navigation, click, upload, screenshot, console and network")
        check(not any("/chrome" in c for s in sessions for _, c, _ in s.processes()), "no browser runs before the first browser call")
        pids = set()
        for i, s in enumerate(sessions):
            s.tool("browser_navigate", {"url": url})
            time.sleep(1.5)
            page = s.text()
            check("cookie=none" in page and "data=true" in page, f"session {i + 1}: page opened, its request answered, no cookie from another session")
            if i == 0:
                check("cookie=seen=yes" in s.text(url) or (time.sleep(1.5) or "cookie=seen=yes" in s.text()),
                      "session 1: its own cookie is kept within the session")
                s.tool("browser_click", {"element": "press button", "target": "#b"})
                check("clicked" in s.text(), "session 1: a click changes the page")
                ok, said = s.try_tool("browser_click", {"element": "download link", "target": "#d"})
                time.sleep(2)
                downloads = [p for p in pathlib.Path(f"/srv/agents/scratch/{os.environ.get('USER', '')}").rglob("dokulab-check-file*")
                             if p.stat().st_mtime >= started] if pathlib.Path("/srv/agents/scratch").is_dir() else []
                check(ok and (downloads or "dokulab-check-file" in said), f"session 1: a download is saved ({len(downloads)} file(s) in the scratch folder)")
                s.tool("browser_navigate", {"url": url})
                s.try_tool("browser_click", {"element": "file input", "target": "#f"})
                ok, said = s.try_tool("browser_file_upload", {"paths": [str(upload)]})
                time.sleep(1)
                check(ok and "dokulab-upload.txt" in s.text(), "session 1: a file is uploaded through the page's file input")
            shot = pathlib.Path(work) / f"shot-{i}.png"
            s.tool("browser_take_screenshot", {"filename": str(shot)})
            check(shot.is_file() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and shot.stat().st_size > 1000,
                  f"session {i + 1}: screenshot written ({shot.stat().st_size if shot.is_file() else 0} bytes, PNG)")
            check("dokulab-check-error" in s.tool("browser_console_messages"), f"session {i + 1}: the page's console error is reported")
            check("data.json" in s.tool("browser_network_requests"), f"session {i + 1}: the page's network request is listed")
            time.sleep(3)  # the run raises the scores every two seconds
            procs = s.processes()
            browser = [(p, c, st) for p, c, st in procs if "/chrome" in c]
            check(bool(browser), f"session {i + 1}: its own browser runs ({len(browser)} processes)")
            check(not any("--no-sandbox" in c or "--disable-setuid-sandbox" in c for _, c, _ in browser), f"session {i + 1}: Chromium is started without --no-sandbox")
            renderers = [st for _, c, st in browser if "--type=renderer" in c]
            check(bool(renderers) and all(len(st.get("NSpid", "").split()) >= 2 and st.get("Seccomp") == "2" for st in renderers),
                  f"session {i + 1}: the renderer runs sandboxed (own PID namespace, seccomp filter)")
            check(not any("--remote-debugging-port" in c for _, c, _ in browser), f"session {i + 1}: no debugging port (the browser is driven over a pipe)")
            low = low_scores(procs)
            check(not low, f"session {i + 1}: every browser process at oom_score_adj 800 or more (below: {low or 'none'})")
            group = cgroup_of(browser[0][0]) if browser else ""
            print(f"info session {i + 1}: the browser's group {group} ({'the same as the session' if group == session_group else 'its own'})")
            if scoped:
                limit = pathlib.Path(f"/sys/fs/cgroup{group}/memory.max")
                check("/dokulabbrowsers.slice/dokulab-browser-" in group and limit.exists() and limit.read_text().strip() != "max",
                      f"session {i + 1}: in a user scope of dokulabbrowsers.slice with a MemoryMax ({group})")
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

        # ── The account's slots follow the browsers, not the servers ─────────────────────────────────────────────
        per = int(config.get("per_account", 3))
        crowd = [Session([COMMAND], work) for _ in range(per + 1)]
        try:
            for s in crowd[:per]:
                s.tool("browser_navigate", {"url": url})
            ok, said = crowd[per].try_tool("browser_navigate", {"url": url})
            check(not ok and f"has {per} browsers running already" in said,
                  f"slots: with {per + 1} servers open, the browser past the account's {per} is refused in words")
            crowd[0].tool("browser_close")
            time.sleep(1)
            ok, said = crowd[per].try_tool("browser_navigate", {"url": url})
            check(ok, f"slots: allowed once another browser is closed, its server still open{'' if ok else ' (' + said[:160] + ')'}")
        except RuntimeError as error:
            check(False, f"slots: {error}")
        finally:
            for s in crowd:
                s.close()

        # ── The memory watch ──────────────────────────────────────────────────────────────────────────────────────
        watched = Session([WRAPPER, "mcp"], work, env=with_config(work, config, watch_mib=256))
        try:
            watched.try_tool("browser_navigate", {"url": origin + "/hog?mib=768"})
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and roots(watched.processes()):
                time.sleep(1)
            check(not roots(watched.processes()), "watch: the browser past 256 MiB of its own memory ended by the run (the page grew to 768 MiB)")
            ok, said = watched.try_tool("browser_navigate", {"url": url})
            check(not ok and "the browser was ended at" in said, f"watch: the next call says why ({' '.join(said.split())[:200]!r})")
            ok, said = watched.try_tool("browser_navigate", {"url": url})
            check(ok, f"watch: the call after that starts a new browser{'' if ok else ' (' + said[:160] + ')'}")
        except RuntimeError as error:
            check(False, f"watch: {error}")
        finally:
            watched.close()

        # ── A persistent profile ──────────────────────────────────────────────────────────────────────────────────
        name = f"check-{os.urandom(3).hex()}"
        if not args.skip_profile:
            made = subprocess.run([WRAPPER, "profile", "create", name, "--origin", origin], capture_output=True, text=True)
            check(made.returncode == 0, f"profile {name} created for {origin} ({made.stderr.strip() or made.stdout.strip()})")
            profile = [WRAPPER, "mcp", "--profile", name]
            try:
                first = Session(profile, work)
                first.tool("browser_navigate", {"url": origin + "/set"})
                check("cookie=sid=abc" in first.text(origin + "/who"), "profile: the page's session cookie set")
                second = Session(profile, work)
                ok, said = second.try_tool("browser_navigate", {"url": origin + "/who"})
                second.close()
                check(not ok and ("Browser is already in use" in said or "open in another browser" in said),
                      "profile: a second browser on it is refused as an error of that call")
                first_pids = {p for p, _, _ in first.processes()}
                first.close()
                again = Session(profile, work)
                check("cookie=sid=abc" in again.text(origin + "/who"), "profile: the session cookie kept across a restart")
                ok, said = again.try_tool("browser_navigate", {"url": other + "/"})
                check(not ok and "ERR_BLOCKED_BY_CLIENT" in said, "profile: another origin is blocked")
                again_pids = {p for p, _, _ in again.processes()}
                again.proc.kill()
                again.proc.wait()
                time.sleep(3)
                last = Session(profile, work)
                check("cookie=sid=abc" in last.text(origin + "/who"), "profile: free again after its run was killed (SIGKILL), sign-in kept")
                last_pids = {p for p, _, _ in last.processes()}
                last.close()
                time.sleep(2)
                left = [p for p in first_pids | again_pids | last_pids if pathlib.Path(f"/proc/{p}").exists()]
                check(not left, f"profile: nothing left after its runs, the killed one included ({left or 'none'})")
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                check(False, f"profile: {error}")

        # ── Headed ────────────────────────────────────────────────────────────────────────────────────────────────
        if not args.skip_headed:
            try:
                headed = Session([WRAPPER, "mcp", "--headed"], work)
                headed.tool("browser_navigate", {"url": url})
                shot = pathlib.Path(work) / "headed.png"
                headed.tool("browser_take_screenshot", {"filename": str(shot)})
                procs = headed.processes()
                xvfb = [p for p, c, _ in procs if "Xvfb" in c]
                chrome = [c for _, c, _ in procs if "/chrome" in c and "--type=" not in c]
                check(bool(xvfb) and chrome and "--headless" not in chrome[0], f"headed: Xvfb runs for it ({len(xvfb)}), Chromium without --headless")
                check(shot.is_file() and shot.stat().st_size > 1000, "headed: screenshot written")
                headed_pids = {p for p, _, _ in procs}
                headed.close()
                time.sleep(2)
                check(not [p for p in headed_pids if pathlib.Path(f"/proc/{p}").exists()], "headed: Xvfb and the browser ended with the run")
            except RuntimeError as error:
                check(False, f"headed: {error}")

        # ── A person's sign-in ────────────────────────────────────────────────────────────────────────────────────
        me = pwd.getpwuid(os.getuid()).pw_name
        # The wrapper reads its sign-in accounts from the system's file only (a configuration of the caller's own widens
        # nothing); AGENT_BROWSER_SYSTEM_CONFIG names that file for a wrapper copy under test.
        try:
            system = json.loads(pathlib.Path(os.environ.get("AGENT_BROWSER_SYSTEM_CONFIG", "/etc/dokulab/browser.json")).read_text())
        except (OSError, ValueError):
            system = {}
        listed = me in system.get("signin_accounts", [])
        if not args.skip_profile and not args.skip_signin and not listed:
            refused = subprocess.run([WRAPPER, "signin", name, "--minutes", "1"], capture_output=True, text=True, timeout=60)
            check(refused.returncode == 77 and f"no sign-in for {me}" in refused.stderr,
                  f"sign-in: refused for {me}, not in signin_accounts ({refused.stderr.strip()[:120]})")
        if not args.skip_profile and not args.skip_signin and listed:
            signin = subprocess.Popen([WRAPPER, "signin", name, "--minutes", "1"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, start_new_session=True)
            port, printed = None, []
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not any("password" in l for l in printed):
                line = signin.stdout.readline()
                if not line:
                    break
                printed.append(line)
                found = re.search(r"ssh -N -L 5901:127\.0\.0\.1:(\d+) ", line)
                port = int(found.group(1)) if found else port
            check(port is not None and any("password" in l for l in printed), f"sign-in: the instructions printed (port {port})")
            if port:
                time.sleep(2)
                listening = [l.split()[3] for l in subprocess.run(["ss", "-Hltn"], capture_output=True, text=True).stdout.splitlines()
                             if l.split()[3].endswith(f":{port}")]
                check(listening == [f"127.0.0.1:{port}"], f"sign-in: VNC listens on 127.0.0.1 only ({listening})")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=10) as vnc:
                        banner = vnc.recv(12)
                        vnc.sendall(banner)
                        count = vnc.recv(1)
                        types = list(vnc.recv(count[0])) if count and count[0] else []
                    check(banner.startswith(b"RFB 003.") and 2 in types and 1 not in types,
                          f"sign-in: VNC asks for a password, never none (security types {types})")
                except OSError as error:
                    check(False, f"sign-in: VNC answers ({error})")
            chromes = roots(tree(signin.pid))
            if chromes:
                group = cgroup_of(chromes[0])
                if scoped:
                    check("/dokulabbrowsers.slice/dokulab-browser-" in group, f"sign-in: the browser in a user scope of its own ({group})")
                else:
                    print(f"info sign-in: the browser's group {group}")
            else:
                check(False, "sign-in: its browser runs")
            signin_pids = {p for p, _, _ in tree(signin.pid)}
            if signin.poll() is None:
                os.killpg(signin.pid, signal.SIGTERM)
            try:
                signin.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(signin.pid, signal.SIGKILL)
                signin.wait()
            time.sleep(2)
            check(not [p for p in signin_pids if pathlib.Path(f"/proc/{p}").exists()], "sign-in: the browser, Xvfb and x11vnc ended with it")
        if not args.skip_profile:
            removed = subprocess.run([WRAPPER, "profile", "remove", name], capture_output=True, text=True)
            check(removed.returncode == 0, f"profile {name} removed")

    for server in servers:
        server.shutdown()
    failed = [w for ok, w in results if not ok]
    print(f"{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
