#!/usr/bin/env python3
"""Live validation of a Penpot design session (#696, docs/guides/penpot-agent-sessions.md "Live validation").

Run by the lead on agent-compute-01, as a consumer of the session (`make penpot-session-validate`), with the identity's
MCP key in PENPOT_MCP_KEY or PENPOT_MCP_TEST_KEY (never printed). It uses only the two disposable files it is given and
creates and removes one scratch page in the first. Each step prints PASS or FAIL with its time; the exit status is the
number of failed steps (0: everything passed).

 1 readiness      start A: ready, with a session id; status shows it
 2 lease          connect A: session id and lease; a second connect without the lease is refused
 3 round trip     on A through the MCP endpoint, with A's session id: a scratch page, a board with a rectangle and a
                  text, and a second board the rectangle's click leads to (navigate-to, #794); read back, changed,
                  exported (export_shape), read back again
 4 two sessions   start and connect B: another session id; each answers with its own file; a call without a session
                  id is refused by the server because two sessions are connected
 5 lease rules    release with a wrong lease is refused; stop is refused while a lease is held; the sandbox is
                  engaged (every renderer in a user namespace other than the browser's, seccomp filtering on)
 6 kill, recovery the browser killed (sudo pkill as the session's account): the session comes back by itself with both
                  tabs ready, new session ids, no lease; the scratch board is still there, changed
 7 release        leases released; stop; the unit is inactive (the scratch page kept for step 8)
 8 viewer         the prototype viewer on A's scratch page (#762), the session started again by it: no plugin tab
                  opened; the layout of the scratch board, ids and boxes from the file's data, the rectangle among them
                  (#794: the board is drawn on a canvas); a click and a hover on the viewer's header refused, the viewer
                  where it was (#791); a click on the rectangle by its id leads to the second board; a scroll; a
                  screenshot the consumer can read and others cannot; the errors since; a file's tab beside the viewer
                  up to max_tabs and not beyond; close, stop
 9 no port        nothing listens on TCP or UDP as the session's account, before and while the browser runs
10 non-member     an account in neither consumers' group (nobody, through sudo) is refused before it reaches the
                  session: exit 3, "not a consumer"
11 cleanup        A started and connected again; the scratch page removed; lease released; stop; the unit is inactive
"""
import argparse
import grp
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = "https://penpot.doku-lab.net"
CLI = os.environ.get("PENPOT_SESSION_CLI", "penpot-session")
SCRATCH = "penpot-session-validation"
# A point on the viewer's header, never on the prototype: the middle of the top row at the phone viewport (390 px wide),
# where Penpot 2.20's viewer header spans the whole width above data-viewer-section.
HEADER_POINT = (195, 4)


class Mcp:
    """A minimal client of the MCP endpoint (Streamable HTTP), as an agent would call it."""

    def __init__(self, key):
        self.key, self.session, self.version, self.next_id = key, None, "2025-06-18", 0

    def post(self, body):
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json"}
        if self.session:
            headers.update({"Mcp-Session-Id": self.session, "MCP-Protocol-Version": self.version})
        request = urllib.request.Request(f"{BASE}/mcp/stream", json.dumps(body).encode(), headers, method="POST")
        with urllib.request.urlopen(request, timeout=150) as response:
            self.session = response.headers.get("mcp-session-id") or self.session
            return response.headers.get("content-type", ""), response.read().decode()

    def call(self, method, params=None):
        self.next_id += 1
        kind, text = self.post({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        chunks = [l[5:].strip() for l in text.splitlines() if l.startswith("data:")] if "event-stream" in kind else [text]
        for chunk in chunks:
            try:
                message = json.loads(chunk)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == self.next_id:
                if "error" in message:
                    raise RuntimeError(message["error"].get("message", str(message["error"])))
                return message["result"]
        raise RuntimeError(f"no answer to {method}")

    def open(self):
        result = self.call("initialize", {"protocolVersion": self.version, "capabilities": {},
                                          "clientInfo": {"name": "penpot-session-validate", "version": "1"}})
        self.version = result.get("protocolVersion", self.version)
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def tool(self, name, arguments):
        result = self.call("tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise RuntimeError(text[:300])
        return result, text

    def run(self, code, session_id):
        _, text = self.tool("execute_code", {"code": code, **({"sessionId": session_id} if session_id else {})})
        # The tool answers {"result": <what the code returned>, "log": "..."}: the object that starts at {"check": is
        # decoded alone (raw_decode), whatever follows it.
        plain = text.replace('\\"', '"')
        start = plain.find('{"check":')
        if start < 0:
            raise RuntimeError(f"no result in the tool's answer: {text[:200]}")
        return json.JSONDecoder().raw_decode(plain, start)[0]["check"]

    def on_page(self, page_id, session_id):
        """Open the page and wait until it is the tab's current page (at most 20 s)."""
        for _ in range(20):
            seen = self.run(scratch_open(page_id), session_id)
            if not seen["found"]:
                raise RuntimeError("the scratch page is not in the file")
            if seen["current"]:
                return
            time.sleep(1)
        raise RuntimeError("the scratch page did not become the current page in 20 s")


def cli(*args, check=True):
    result = subprocess.run([CLI, "--json", *args], capture_output=True, text=True, timeout=300)
    answer = json.loads(result.stdout) if result.stdout.strip().startswith("{") else {}
    if check and result.returncode != 0:
        raise RuntimeError(f"penpot-session {args[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result.returncode, answer


def sandboxed(account):
    """Chromium's sandbox, as the kernel shows it: every renderer in a user namespace of its own (not the browser
    process's) and under a seccomp filter (Seccomp: 2). The namespace links need sudo (another account's processes)."""
    pids = subprocess.run(["pgrep", "-u", account, "-f", "chrom"], capture_output=True, text=True).stdout.split()
    argv = {}
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline") as handle:
                # Chromium rewrites its title: the arguments come separated by NUL or by spaces
                argv[pid] = re.split(r"[\0 ]+", handle.read().strip("\0 "))
        except OSError:
            continue
    renderers = [pid for pid, a in argv.items() if "--type=renderer" in a]
    browsers = [pid for pid, a in argv.items() if not any(x.startswith("--type=") for x in a) and "chrom" in a[0]]
    assert renderers and len(browsers) == 1, f"renderers {renderers}, browser processes {browsers}"

    def userns(pid):
        return subprocess.run(["sudo", "-n", "readlink", f"/proc/{pid}/ns/user"], capture_output=True, text=True, check=True).stdout.strip()
    browser_ns = userns(browsers[0])
    for pid in renderers:
        with open(f"/proc/{pid}/status") as handle:
            seccomp = next((l.split()[1] for l in handle if l.startswith("Seccomp:")), None)
        assert seccomp == "2", f"renderer {pid}: Seccomp {seccomp}"
        assert userns(pid) != browser_ns, f"renderer {pid} shares the browser's user namespace"
    return len(renderers)


def non_member(project):
    """`status` as an account that is in no penpot-use-<key> group: refused by the socket's mode and group (exit 3)."""
    cli_path = shutil.which(CLI) or CLI
    result = subprocess.run(["sudo", "-n", "-u", "nobody", cli_path, "status", project], capture_output=True, text=True, timeout=60)
    assert result.returncode == 3 and "not a consumer" in result.stderr, (result.returncode, result.stderr.strip())
    return f"nobody refused before the session: exit 3 ({result.stderr.strip()})"


def listening(uid):
    out = subprocess.run(["ss", "-H", "-t", "-u", "-l", "-n", "-e"], capture_output=True, text=True, check=True).stdout
    return [l for l in out.splitlines() if f" uid:{uid} " in l]


# penpot.openPage takes effect after the call returns: a page is opened in one call (scratch_open) and worked on in
# the next, once it is the current page (Mcp.on_page waits for that). Shapes are made on the current page only.
SCRATCH_PAGE = f"""
const page = penpot.createPage(); page.name = "{SCRATCH}"; penpot.openPage(page);
return JSON.stringify({{check: {{page: page.id}}}});
"""

# The rectangle and the text placed on the board (x and y are the page's); the rectangle's click leads to a second board
# beside it, so step 8 has an interaction to follow on the viewer (#794).
SCRATCH_CREATE = f"""
const page = penpot.currentPage;
const board = penpot.createBoard(); board.name = "check-board"; board.resize(400, 300);
const rect = penpot.createRectangle(); rect.name = "check-rect"; board.appendChild(rect);
rect.resize(120, 80); rect.x = board.x + 20; rect.y = board.y + 20;
rect.fills = [{{ fillColor: "#3366ff", fillOpacity: 1 }}];
const text = penpot.createText("session check"); text.name = "check-text"; board.appendChild(text);
text.x = board.x + 20; text.y = board.y + 150;
const target = penpot.createBoard(); target.name = "check-target"; target.resize(400, 300);
target.x = board.x + 500; target.y = board.y;
rect.addInteraction("click", {{ type: "navigate-to", destination: target }});
return JSON.stringify({{check: {{page: page.id, board: board.id, rect: rect.id, text: text.id, target: target.id,
  interactions: rect.interactions.length}}}});
"""


def scratch_open(page_id):
    return f"""
const page = penpot.currentFile.pages.find((p) => p.id === "{page_id}");
if (page && penpot.currentPage.id !== page.id) penpot.openPage(page);
return JSON.stringify({{check: {{found: Boolean(page), current: penpot.currentPage.id === "{page_id}"}}}});
"""


def scratch_read(ids):
    return f"""
const page = penpot.currentPage;
if (page.id !== "{ids['page']}") return JSON.stringify({{check: {{page: null}}}});
const rect = page.getShapeById("{ids['rect']}"), text = page.getShapeById("{ids['text']}");
return JSON.stringify({{check: {{page: page.id, fill: rect && rect.fills[0] && rect.fills[0].fillColor,
  text: text && text.characters, board: Boolean(page.getShapeById("{ids['board']}"))}}}});
"""


def scratch_change(ids):
    return f"""
const page = penpot.currentPage;
if (page.id !== "{ids['page']}") throw new Error("the scratch page is not the current page");
page.getShapeById("{ids['rect']}").fills = [{{ fillColor: "#ff6633", fillOpacity: 1 }}];
page.getShapeById("{ids['text']}").characters = "session check changed";
return JSON.stringify({{check: {{changed: true}}}});
"""


def scratch_remove(ids):
    return f"""
const scratch = penpot.currentFile.pages.filter((p) => p.name === "{SCRATCH}");
const keep = penpot.currentFile.pages.find((p) => p.name !== "{SCRATCH}");
if (scratch.some((p) => p.id === penpot.currentPage.id)) {{
  penpot.openPage(keep);
  return JSON.stringify({{check: {{removed: false, left: scratch.length}}}});
}}
for (const p of scratch) p.remove();
return JSON.stringify({{check: {{removed: !penpot.currentFile.pages.some((p) => p.name === "{SCRATCH}"), left: 0}}}});
"""


OPEN_FILE = 'return JSON.stringify({check: {file: penpot.currentFile ? penpot.currentFile.id : null}});'


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", default="infra-validation")
    parser.add_argument("--file-a", required=True)
    parser.add_argument("--file-b", required=True)
    parser.add_argument("--recovery-timeout", type=int, default=300)
    args = parser.parse_args(argv)
    key = os.environ.get("PENPOT_MCP_KEY") or os.environ.get("PENPOT_MCP_TEST_KEY")
    if not key:
        print("The identity's MCP key is not in the environment (PENPOT_MCP_KEY or PENPOT_MCP_TEST_KEY).", file=sys.stderr)
        return 2
    account = f"penpot-session-{args.project}"
    uid = pwd.getpwnam(account).pw_uid
    failures, state = 0, {}

    def step(name, work):
        nonlocal failures
        started = time.monotonic()
        try:
            detail = work()
            print(f"PASS {name} ({time.monotonic() - started:.1f} s){': ' + detail if detail else ''}", flush=True)
            return True
        except Exception as error:  # every step reports, the run goes on where it can
            failures += 1
            print(f"FAIL {name} ({time.monotonic() - started:.1f} s): {error}", flush=True)
            return False

    def readiness():
        assert not listening(uid), "a port is open before the browser runs"
        _, answer = cli("start", args.project, args.file_a)
        _, status = cli("status", args.project)
        tab = next(t for t in status["tabs"] if t["file"] == args.file_a)
        assert tab["state"] == "ready" and tab["sessionId"] == answer["sessionId"], tab
        return f"session id received, {'reused' if answer['reused'] else 'new tab'}"

    def lease():
        _, a = cli("connect", args.project, args.file_a)
        state["a"] = a
        code, refused = cli("connect", args.project, args.file_a, check=False)
        assert code == 1 and "leased" in refused.get("error", ""), refused
        return f"lease until {a['leaseExpires']}; a second consumer refused"

    def round_trip():
        mcp = Mcp(key).open()
        sid = state["a"]["sessionId"]
        page = mcp.run(SCRATCH_PAGE, sid)["page"]
        state["ids"] = {"page": page}
        mcp.on_page(page, sid)
        ids = mcp.run(SCRATCH_CREATE, sid)
        state["ids"] = ids
        assert ids["interactions"] == 1, ids
        before = mcp.run(scratch_read(ids), state["a"]["sessionId"])
        assert before["fill"].lower() == "#3366ff" and before["text"] == "session check", before
        mcp.run(scratch_change(ids), state["a"]["sessionId"])
        after = mcp.run(scratch_read(ids), state["a"]["sessionId"])
        assert after["fill"].lower() == "#ff6633" and after["text"] == "session check changed", after
        tools = {t["name"]: t for t in mcp.call("tools/list")["tools"]}
        schema = tools["export_shape"]["inputSchema"].get("properties", {})
        arguments = {"sessionId": state["a"]["sessionId"]}
        for name in schema:
            if re.search("shape", name, re.I):
                arguments[name] = ids["board"]
            elif re.search("format", name, re.I):
                arguments[name] = "png"
        result, _ = mcp.tool("export_shape", arguments)
        images = [c for c in result.get("content", []) if c.get("type") == "image"]
        assert images and len(images[0].get("data", "")) > 100, "no image in export_shape's answer"
        return f"created, read, changed, exported ({len(images[0]['data'])} characters of PNG)"

    def two_sessions():
        cli("start", args.project, args.file_b)
        _, b = cli("connect", args.project, args.file_b)
        state["b"] = b
        assert b["sessionId"] != state["a"]["sessionId"]
        mcp = Mcp(key).open()
        assert mcp.run(OPEN_FILE, state["a"]["sessionId"])["file"] == args.file_a
        assert mcp.run(OPEN_FILE, state["b"]["sessionId"])["file"] == args.file_b
        try:
            mcp.run(OPEN_FILE, None)
        except RuntimeError as error:
            assert "ultiple" in str(error), error
        else:
            raise AssertionError("a call without a session id was accepted with two sessions connected")
        return "two session ids, each with its own file; a call without one refused"

    def lease_rules():
        code, answer = cli("release", args.project, args.file_a, "--lease", "0" * 32, check=False)
        assert code == 1 and "not the tab's" in answer.get("error", ""), answer
        code, answer = cli("stop", args.project, check=False)
        assert code == 1 and "lease is held" in answer.get("error", ""), answer
        assert not listening(uid), "a port is open while the browser runs"
        renderers = sandboxed(account)
        return f"wrong lease refused, stop refused while leased, no port open, {renderers} renderer(s) sandboxed"

    def recovery():
        subprocess.run(["sudo", "-n", "pkill", "-KILL", "-u", account, "-f", "chrom"], check=True)
        started, deadline = time.monotonic(), time.monotonic() + args.recovery_timeout
        while True:
            time.sleep(5)
            try:
                _, status = cli("status", args.project)
            except Exception:  # the unit is restarting
                status = {"tabs": []}
            tabs = {t["file"]: t for t in status["tabs"]}
            # After a failed run the supervisor restores one tab, the first saved (core.mjs, restorePlan): file A.
            if tabs.get(args.file_a, {}).get("state") == "ready":
                break
            if time.monotonic() > deadline:
                raise AssertionError(f"not ready again after {args.recovery_timeout} s: {tabs}")
        took = time.monotonic() - started
        assert not any(t["leased"] for t in tabs.values()), "a lease survived the restart"
        _, a = cli("connect", args.project, args.file_a)
        assert a["sessionId"] != state["a"]["sessionId"], "the session id did not change"
        state["a"] = a
        assert args.file_b not in tabs, "the second tab was restored after a failed run"
        cli("start", args.project, args.file_b)
        _, b = cli("connect", args.project, args.file_b)
        state["b"] = b
        mcp = Mcp(key).open()
        mcp.on_page(state["ids"]["page"], a["sessionId"])
        seen = mcp.run(scratch_read(state["ids"]), a["sessionId"])
        assert seen["fill"].lower() == "#ff6633" and seen["text"] == "session check changed", seen
        return f"the first tab ready again {took:.0f} s after the kill, the second started again, new session ids, no lease; the change persisted"

    def stopped():
        time.sleep(3)
        active = subprocess.run(["systemctl", "is-active", f"penpot-session@{args.project}.service"],
                                capture_output=True, text=True).stdout.strip()
        assert active in ("inactive", "deactivating"), active
        return active

    def release():
        for name in ("a", "b"):
            if name in state:
                cli("release", args.project, args.file_a if name == "a" else args.file_b, "--lease", state[name]["lease"])
        cli("stop", args.project)
        return f"leases released, unit {stopped()}, the scratch page kept for the viewer"

    def cleanup():
        if "ids" not in state:
            return "no scratch page was made"
        cli("start", args.project, args.file_a)
        _, a = cli("connect", args.project, args.file_a)
        mcp = Mcp(key).open()
        for _ in range(20):  # the first call leaves the scratch page, a later one removes every page of that name
            removed = mcp.run(scratch_remove(state["ids"]), a["sessionId"])
            if removed["removed"]:
                break
            time.sleep(1)
        cli("release", args.project, args.file_a, "--lease", a["lease"])
        cli("stop", args.project)
        assert removed["removed"], "the scratch page is still there"
        return f"scratch page removed, lease released, unit {stopped()}"

    def viewer():
        # On the scratch page (step 3): its board, the rectangle whose click leads to the second board (#794). Without
        # it (step 3 failed), the file's first page and its first shape.
        ids = state.get("ids", {})
        scratch = {"page", "board", "rect", "target"} <= set(ids)
        _, opened = cli("view", "open", args.project, args.file_a, "--viewport", "phone", *(["--page", ids["page"]] if scratch else []))
        assert opened["file"] == args.file_a and opened["viewport"] == "phone", opened
        _, status = cli("status", args.project)
        assert status["tabs"] == [] and status["viewer"]["file"] == args.file_a, "the viewer opened no plugin tab"
        _, layout = cli("view", "layout", args.project)
        if scratch and layout["board"] != ids["board"]:  # the viewer orders the page's two boards itself
            cli("view", "goto", args.project, "--index", "1" if layout["index"] == 0 else "0")
            _, layout = cli("view", "layout", args.project)
        assert layout["board"] and all(set(c) == {"id", "x", "y", "width", "height"} for c in layout["children"]), layout
        if scratch:
            assert layout["board"] == ids["board"] and "unavailable" not in layout, layout
            assert ids["rect"] in {c["id"] for c in layout["children"]}, ("the rectangle is not in the layout", layout)
        # The header's top row (share, export, Edit live there in Penpot's viewer): refused before anything is reached,
        # the viewer on the same board and page (#791; the stand-in's version: tests/fixtures/penpot-session).
        for kind in ("click", "hover"):
            code, refused = cli("view", kind, args.project, "--at", f"{HEADER_POINT[0]},{HEADER_POINT[1]}", check=False)
            assert code == 1 and "outside the prototype" in refused.get("error", ""), (kind, code, refused)
        _, after = cli("view", "layout", args.project)
        assert (after["board"], after["index"]) == (layout["board"], layout["index"]), "the header refusal changed nothing"
        shape = ids["rect"] if scratch else (layout["children"][0]["id"] if layout["children"] else None)
        if shape:
            cli("view", "click", args.project, "--shape", shape)
        if scratch:
            _, followed = cli("view", "layout", args.project)
            assert followed["board"] == ids["target"], ("the rectangle's click did not lead to the second board", followed)
        cli("view", "scroll", args.project, "--by", "0,200")
        _, shot = cli("view", "screenshot", args.project)
        with open(shot["path"], "rb") as handle:
            assert handle.read(8) == b"\x89PNG\r\n\x1a\n", "not a PNG"
        # Written under the unit's restrictions (RestrictSUIDSGID=yes): the directory 0750 without a setgid bit, the file
        # 0640 and given the consumers' group, so a consumer reads it and nobody else does.
        consumers = grp.getgrnam(f"penpot-use-{args.project}").gr_gid
        info, folder = os.stat(shot["path"]), os.stat(os.path.dirname(shot["path"]))
        assert info.st_mode & 0o7777 == 0o640 and info.st_gid == consumers, (oct(info.st_mode), info.st_gid, consumers)
        assert folder.st_mode & 0o7777 == 0o750 and folder.st_gid == consumers, (oct(folder.st_mode), folder.st_gid)
        _, errors = cli("view", "errors", args.project)
        cli("start", args.project, args.file_b)  # one file's tab beside the viewer: two of max_tabs 2
        code, refused = cli("start", args.project, args.file_a, check=False)
        assert code == 1 and "tab limit reached" in refused.get("error", ""), refused
        cli("view", "close", args.project)
        cli("stop", args.project)
        return (f"board {layout['board']}, {len(layout['children'])} shape(s), header click and hover refused, "
                f"{'the rectangle led to the second board, ' if scratch else 'no scratch page, '}screenshot {shot['bytes']} bytes (0640, the consumers' group; directory 0750), "
                f"{len(errors['errors'])} error(s) reported, the tab limit counted the viewer")

    if step("1 readiness", readiness) and step("2 lease", lease):
        step("3 round trip", round_trip)
        if step("4 two sessions", two_sessions):
            step("5 lease rules", lease_rules)
            step("6 kill and recovery", recovery)
    step("7 release", release)
    step("8 viewer", viewer)
    step("9 no port", lambda: "none" if not listening(uid) else (_ for _ in ()).throw(AssertionError(listening(uid))))
    step("10 non-member", lambda: non_member(args.project))
    step("11 cleanup", cleanup)
    print(f"penpot-session-validate: {'PASS' if not failures else f'{failures} step(s) failed'}")
    return failures


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
