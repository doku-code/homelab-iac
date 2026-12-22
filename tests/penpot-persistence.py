#!/usr/bin/env python3
"""The Penpot persistence check (#758, scripts/penpot-persistence-check.py), offline: a stub of Penpot's API (the RPC
methods the check calls and the backend's /metrics) and a stand-in kubectl. Checked: the workloads stay inside the
declared bounds; the transit the check sends decodes to what Penpot's schema needs (keywords, uuids, the shape, rect,
point and matrix records); a run creates one team and one file, touches no other id, reopens the file and deletes its
team (never a file on its own); the first save answered 5xx, or not answered, stops it and is reported even when the
sample after it fails, and the deletion still runs; the byte and time bounds stop a run; an empty project list or page
list is refused; leftovers, a non-local address and missing credentials are refused before anything is created; a
deletion that failed leaves the state for cleanup, which deletes only recorded teams the test identity still has under
the check's name, counts a team already gone as done and leaves another alone; only jcmd's GC.heap_info, GC.run and
VM.flags are sent; the output holds counts only; the forward script starts the check only through a forward kubectl
opened and reported, alive and ready; the Make targets are gated (review 1 of #758).

Nothing here listens on loopback (the merge gate's steps unit denies it): the stub serves HTTP on an abstract Unix
socket, reached through a handler added to the RPC client's opener for the stub's placeholder address, and the forward
script's test stands in for curl and the check as well as for kubectl."""
import http.client
import importlib.util
import io
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import urllib.request
import uuid
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("penpot_persistence", ROOT / "scripts/penpot-persistence-check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
EMAIL, PASSWORD = "tester@example.invalid", "a-test-password-7f3"

# The stubs' transport: HTTP on abstract Unix sockets (no path length limit, no file), one per stub, named by the
# placeholder port of the stub's URL. The URL keeps the form the check requires (http://127.0.0.1:<port>); no TCP
# socket is ever opened.
SOCKETS = {}


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        if self.port not in SOCKETS:
            raise ConnectionRefusedError(f"no stub behind port {self.port}")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
            self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKETS[self.port])


class UnixHandler(urllib.request.HTTPHandler):
    handler_order = 100  # before urllib's own HTTP handler

    def http_open(self, req):
        return self.do_open(UnixConnection, req)


_api_init = check.R.Api.__init__


def _api_over_unix(self, url):
    _api_init(self, url)
    self.opener.add_handler(UnixHandler())


check.R.Api.__init__ = _api_over_unix
ZERO = str(uuid.UUID(int=0))


def decode(value):
    """Transit JSON back to Python, as a reader would: ("kw", name), uuid.UUID, ("tag", tag, value), dicts, lists."""
    if isinstance(value, str):
        if value.startswith("~:"):
            return ("kw", value[2:])
        if value.startswith("~u"):
            return uuid.UUID(value[2:])
        if value.startswith("~~") or value.startswith("~^") or value.startswith("~`"):
            return value[1:]
        assert not value.startswith("~"), f"an unknown transit escape: {value[:4]}"
        return value
    if isinstance(value, list):
        if value[:1] == ["^ "]:
            items = value[1:]
            assert len(items) % 2 == 0
            return {decode(items[i]): decode(items[i + 1]) for i in range(0, len(items), 2)}
        if len(value) == 2 and isinstance(value[0], str) and value[0].startswith("~#"):
            return ("tag", value[0][2:], decode(value[1]))
        return [decode(v) for v in value]
    return value


def kw(name):
    return ("kw", name)


class Penpot:
    """What the check may call, with the answers 2.20.0 gives in JSON (camelCase keys). update-file as files_update.clj
    has it: a save based on a revision above the file's is a conflict, one below it is answered with the changes since
    (lagged), the answer's revn is the revision the save was based on and the file is stored at the next one (two
    after a repair; unchanged when the first change is rejected). A method returning nothing answers 204, no body
    (delete-team: the first live run, #760)."""

    def __init__(self, fail_update_at=None, teams=(), drop_update_at=None, delete_answers=(), projects=True, pages=True,
                 repair_at=None, reject_at=None, writer_at=None):
        self.calls, self.teams, self.files, self.fail_update_at, self.updates = [], {}, {}, fail_update_at, 0
        self.drop_update_at, self.delete_answers, self.projects, self.pages = drop_update_at, list(delete_answers), projects, pages
        self.repair_at, self.reject_at, self.writer_at, self.stale = repair_at, reject_at, writer_at, 0
        self.ready = True
        self.page = str(uuid.uuid4())
        for name in teams:
            self.teams[str(uuid.uuid4())] = {"name": name, "projects": []}
        self.other = str(uuid.uuid4())
        self.teams[self.other] = {"name": "Design team", "projects": [str(uuid.uuid4())]}
        self.gc = 0

    def answer(self, method, raw, content_type, cookie):
        self.calls.append(method)
        if method == "login-with-password":
            params = json.loads(raw)
            if params != {"email": EMAIL, "password": PASSWORD}:
                return 400, {"type": "validation", "code": "wrong-credentials"}, None
            return 200, {"id": "profile"}, "auth-token=session-1"
        assert cookie == "auth-token=session-1", f"{method} without the session"
        if method == "update-file":
            assert content_type == "application/transit+json", content_type
            return self.update(decode(json.loads(raw)))
        params = json.loads(raw)
        if method == "get-teams":
            return 200, [{"id": i, "name": t["name"]} for i, t in self.teams.items()], None
        if method == "create-team":
            team, project = str(uuid.uuid4()), str(uuid.uuid4())
            self.teams[team] = {"name": params["name"], "projects": [project] if self.projects else []}
            return 200, {"id": team, "name": params["name"]}, None
        if method == "get-projects":
            assert params["teamId"] != self.other, "another team's projects listed"
            return 200, [{"id": p, "isDefault": True, "name": "Drafts"} for p in self.teams[params["teamId"]]["projects"]], None
        if method == "create-file":
            file_id = str(uuid.uuid4())
            self.files[file_id] = {"revn": 0, "vern": 0, "objects": {ZERO: "root"}, "components": set(), "project": params["projectId"]}
            return 200, {"id": file_id, "revn": 0}, None
        if method == "get-file":
            data = self.files[params["id"]]
            return 200, {"id": params["id"], "revn": data["revn"], "vern": data["vern"],
                         "features": ["fdata/pointer-map", "components/v2", "layout/grid"],
                         "data": {"pages": [self.page] if self.pages else []}}, None
        if method == "get-page":
            assert params["pageId"] == self.page
            return 200, {"objects": {k: {"id": k} for k in self.files[params["fileId"]]["objects"]}}, None
        if method == "delete-file":
            del self.files[params["id"]]
            return 200, None, None
        if method == "delete-team":
            answer = self.delete_answers.pop(0) if self.delete_answers else 204
            if answer == 500:
                return 500, {"type": "internal", "code": "unhandled"}, None
            if params["id"] not in self.teams or answer == 404:
                return 404, {"type": "not-found", "code": "object-not-found"}, None
            projects = self.teams.pop(params["id"])["projects"]
            for file_id in [f for f, data in self.files.items() if data["project"] in projects]:
                del self.files[file_id]
            return ("drop", None, None) if answer == "drop" else (answer, None, None)
        raise AssertionError(f"unexpected method {method}")

    def update(self, params):
        self.updates += 1
        if self.updates == self.drop_update_at:
            return "drop", None, None
        if self.updates == self.fail_update_at:
            return 500, {"type": "internal", "code": "unhandled", "hint": "Java heap space"}, None
        data = self.files[str(params[kw("id")])]
        assert isinstance(params[kw("session-id")], uuid.UUID) and params[kw("vern")] == 0
        if self.updates == self.writer_at:  # another session saved the file just before this save
            data["revn"] += 1
        based, sent = data["revn"], params[kw("revn")]
        if sent > based:
            return 400, {"type": "validation", "code": "revn-conflict"}, None
        self.stale += sent < based
        if self.updates == self.reject_at:
            return 200, {"revn": based, "lagged": [], "rejected": {"index": 0}}, None
        assert params[kw("features")] == ("tag", "set", ["components/v2", "fdata/pointer-map", "layout/grid"]), params[kw("features")]
        for change in params[kw("changes")]:
            kind = change[kw("type")]
            if kind == kw("add-obj"):
                tag, name, obj = change[kw("obj")]
                assert (tag, name) == ("tag", "shape")
                required = {"id", "name", "type", "selrect", "points", "transform", "transform-inverse", "parent-id", "frame-id",
                            "x", "y", "width", "height"}
                assert {k[1] for k in obj} >= required, sorted(required - {k[1] for k in obj})
                assert obj[kw("type")] in (kw("rect"), kw("frame")) and obj[kw("id")] == change[kw("id")]
                assert obj[kw("selrect")][:2] == ("tag", "rect") and set(obj[kw("selrect")][2]) == {kw(k) for k in ("x", "y", "width", "height", "x1", "y1", "x2", "y2")}
                assert len(obj[kw("points")]) == 4 and all(p[:2] == ("tag", "point") for p in obj[kw("points")])
                assert obj[kw("transform")] == ("tag", "matrix", {kw("a"): 1, kw("b"): 0, kw("c"): 0, kw("d"): 1, kw("e"): 0, kw("f"): 0})
                assert str(change[kw("parent-id")]) in data["objects"], "a child before its board"
                if obj[kw("type")] == kw("frame"):
                    assert obj[kw("shapes")] == []
                if kw("shape-ref") in obj:
                    assert str(obj[kw("shape-ref")]) in data["objects"], "a copy of something that does not exist"
                data["objects"][str(change[kw("id")])] = obj[kw("type")][1]
            elif kind == kw("mod-obj"):
                assert str(change[kw("id")]) in data["objects"]
                assert all(op[kw("type")] == kw("set") and op[kw("attr")][0] == "kw" for op in change[kw("operations")])
            elif kind == kw("add-component"):
                assert str(change[kw("main-instance-id")]) in data["objects"] and str(change[kw("main-instance-page")]) == self.page
                data["components"].add(change[kw("id")])
            else:
                raise AssertionError(kind)
        data["revn"] += 2 if self.updates == self.repair_at else 1
        lagged = [{"revn": r, "changes": []} for r in range(sent + 1, data["revn"] + 1)]  # its own change included
        return 200, {"revn": based, "lagged": lagged}, None


def serve(penpot):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/readyz":
                self.send_response(200 if penpot.ready else 503)
                self.end_headers()
                self.wfile.write(b"OK" if penpot.ready else b"")
                return
            assert self.path == "/metrics", self.path
            penpot.gc += 3
            body = (f'# TYPE jvm_gc_collection_seconds summary\njvm_gc_collection_seconds_count{{gc="G1 Young Generation",}} {penpot.gc}.0\n'
                    f'jvm_gc_collection_seconds_sum{{gc="G1 Young Generation",}} 0.25\njvm_gc_collection_seconds_count{{gc="G1 Old Generation",}} 1.0\n'
                    f'jvm_gc_collection_seconds_sum{{gc="G1 Old Generation",}} 0.5\n').encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            method = self.path.rsplit("/", 1)[1]
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            status, payload, cookie = penpot.answer(method, raw, self.headers["Content-Type"], self.headers.get("Cookie"))
            if status == "drop":  # the connection closed without an answer
                self.close_connection = True
                return
            body = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if cookie:
                self.send_header("Set-Cookie", cookie + "; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(body)

    name = f"\0penpot-persistence-{uuid.uuid4().hex}"
    server = UnixHTTPServer(name, Handler)
    port = 20000 + len(SOCKETS)
    SOCKETS[port] = name
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{port}"


FAKE_KUBECTL = r'''
import json, os, sys, time
from pathlib import Path
log = Path(sys.argv[1]); args = sys.argv[2:]
with log.open("a") as out:
    out.write(json.dumps(args) + "\n")
state = log.with_suffix(".gc")
execs = sum('"exec"' in line for line in log.read_text().splitlines())
if args[2:3] == ["exec"] and execs > int(os.environ.get("FAKE_EXEC_LIMIT", "1000")):
    sys.exit("error: the pod is gone")
if args == ["-n", "penpot", "port-forward", "--address", "127.0.0.1", "service/penpot-backend", ":6060"]:
    if os.environ.get("FAKE_FORWARD") == "fail":
        sys.exit("Unable to listen on any of the requested ports")
    print(f"Forwarding from 127.0.0.1:{os.environ['FAKE_FORWARD_PORT']} -> 6060", flush=True)
    time.sleep(1.5 if os.environ.get("FAKE_FORWARD") == "short" else 120)
elif args[2:4] == ["get", "pods"]:
    print(json.dumps({"items": [{"metadata": {"name": "penpot-backend-6d9f-x2kqz"}, "spec": {"nodeName": "k3s-server-02"},
                                 "status": {"phase": "Running"}}]}))
elif args[:2] == ["get", "--raw"]:
    assert args[2] == "/api/v1/nodes/k3s-server-02/proxy/stats/summary", args
    print(json.dumps({"node": {"memory": {"availableBytes": 3 << 30}}, "pods": [{"podRef": {"name": "penpot-backend-6d9f-x2kqz"},
          "containers": [{"name": "penpot-backend", "memory": {"workingSetBytes": 1565 << 20}}]}]}))
elif args[2:6] == ["exec", "penpot-backend-6d9f-x2kqz", "-c", "penpot-backend"] and args[6] == "--":
    command = args[7:]
    if command == ["jcmd", "-l"]:
        print("1 app.main\n214 jdk.jcmd/sun.tools.jcmd.JCmd -l")
    elif command == ["jcmd", "1", "VM.flags"]:
        print("1:\n-XX:CICompilerCount=2 -XX:InitialHeapSize=536870912 -XX:MaxHeapSize=1879048192 -XX:+UseG1GC")
    elif command == ["jcmd", "1", "GC.run"]:
        state.write_text("collected")
        print("1:\nCommand executed successfully")
    elif command == ["jcmd", "1", "GC.heap_info"]:
        used = 412345 if state.exists() and state.read_text() == "collected" else 687345
        state.write_text("")
        print(f"1:\n garbage-first heap   total reserved 1835008K, committed 1202176K, used {used}K [0x0000000090000000, 0x0000000100000000)\n"
              "  region size 1024K, 3 young (3072K), 1 survivors (1024K)\n Metaspace       used 160000K, committed 162000K, reserved 1245184K")
    else:
        sys.exit(f"unexpected command {command}")
else:
    sys.exit(f"unexpected kubectl {args}")
'''


def run_check(penpot, url, work, exec_limit=None, **kwargs):
    log = work / f"kubectl-{uuid.uuid4().hex}.log"
    fake = work / "kubectl.py"
    fake.write_text(FAKE_KUBECTL)
    out, err = io.StringIO(), io.StringIO()
    if exec_limit is not None:
        os.environ["FAKE_EXEC_LIMIT"] = str(exec_limit)
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = check.run(url, str(work / "state.json"), kubectl=f"{sys.executable} {fake} {log}", pause=0, **kwargs)
        except check.Refused as error:
            code = f"refused: {error}"
        finally:
            os.environ.pop("FAKE_EXEC_LIMIT", None)
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return code, out.getvalue(), err.getvalue(), calls


def test_plan():
    plan = check.Workload(uuid.uuid4(), uuid.uuid4())
    totals = plan.totals()
    assert totals["changes"] <= check.MAX_CHANGES and totals["shapes"] <= check.MAX_FILE_SHAPES, totals
    assert [name for name, _ in plan.steps] == ["small saves", "one large batch", "components and instances", "flex layout",
                                                "5 boards in one save", "5 boards one by one", "growing file"]
    sizes = [len(check.encode({"changes": save})) for _, saves in plan.steps for save in saves]
    assert max(sizes) <= check.MAX_SAVE_BYTES and sum(sizes) <= check.MAX_REQUEST_BYTES, (max(sizes), sum(sizes))
    assert len(set(plan.alive)) == len(plan.alive) == totals["shapes"], "every shape id is new"
    assert check.PAUSE_SECONDS >= 1 and check.MAX_SECONDS <= 900 and check.JCMD == ("GC.heap_info", "GC.run", "VM.flags")
    # Each kind the brief names is there: small saves, one large batch, components and instances, flex layout, boards
    # together and one by one, a growing file.
    kinds = {name: {c["type"] for save in saves for c in save} for name, saves in plan.steps}
    assert kinds["components and instances"] == {"add-obj", "add-component"} and "mod-obj" in kinds["flex layout"]
    counts = {name: [len(s) for s in saves] for name, saves in plan.steps}
    assert counts["small saves"] == [1] * 20 and counts["one large batch"] == [401] and counts["growing file"] == [101, 100, 100, 100, 100]
    assert sum(counts["5 boards in one save"]) == sum(counts["5 boards one by one"]) and len(counts["5 boards one by one"]) == 5


def test_transit():
    ident = uuid.UUID("0b8a7c9e-1d2f-4a3b-8c4d-5e6f7a8b9c0d")
    sent = json.loads(check.encode({"id": ident, "type": check.Kw("rect"), "name": "~odd", "flags": {"a", "b"},
                                    "m": check.Tagged("matrix", {"a": 1}), "n": None, "list": [1, 2.5, True]}))
    assert sent == ["^ ", "~:id", "~u0b8a7c9e-1d2f-4a3b-8c4d-5e6f7a8b9c0d", "~:type", "~:rect", "~:name", "~~odd",
                    "~:flags", ["~#set", ["a", "b"]], "~:m", ["~#matrix", ["^ ", "~:a", 1]], "~:n", None, "~:list", [1, 2.5, True]], sent
    assert decode(sent)[kw("name")] == "~odd"
    try:
        check.encode({"x": object()})
        raise AssertionError("an unknown type encoded")
    except TypeError:
        pass


def test_heap_parsing():
    class Fake(check.Probe):
        def __init__(self, text):
            self.text = text

        def jcmd(self, command):
            return self.text
    assert Fake(" garbage-first heap   total reserved 1835008K, committed 1202176K, used 687345K [0x0").heap() == (687345 * 1024, 1202176 * 1024)
    assert Fake(" garbage-first heap   total 1202176K, used 687345K [0x0").heap() == (687345 * 1024, 1202176 * 1024)
    assert Fake(" ZHeap           used 700M, capacity 1200M, max capacity 1792M").heap() == (700 << 20, 1200 << 20)
    assert Fake(" def new generation   total 157248K, used 50000K [0x\n tenured generation   total 349568K, used 200000K [0x").heap() == (
        250000 * 1024, 506816 * 1024)
    try:
        Fake("nothing").heap()
        raise AssertionError("an unreadable answer read")
    except check.Refused:
        pass


def test_run():
    os.environ["PENPOT_MCP_TEST_EMAIL"], os.environ["PENPOT_MCP_TEST_PASSWORD"] = EMAIL, PASSWORD
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        penpot = Penpot()
        server, url = serve(penpot)
        try:
            code, out, err, calls = run_check(penpot, url, work)
        finally:
            server.shutdown()
        assert code == 0, (code, out, err)
        rows = [line for line in out.splitlines() if line.split("  ")[0] in ("before", "small saves", "one large batch", "growing file")]
        assert len(rows) == 4 and "reopen: revision 37 (expected 37: 37 saves from revision 0); 1472 of 1472 shapes persisted" in out, out
        assert penpot.stale == 0, "every save sent at the file's current revision, as the editor does"
        assert "FAIL" not in out and "not removed" not in err, (out, err)
        assert "heap maximum 1792 MiB" in out and " 671 " in out and " 403 " in out and " 1565 " in out, out
        assert "the check's team is deleted, with its project and file" in out
        assert penpot.teams.keys() == {penpot.other} and not penpot.files, "what it created is gone, the other team untouched"
        assert json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}
        assert penpot.calls.count("update-file") == 37 and penpot.calls.count("create-team") == 1 and penpot.calls.count("create-file") == 1
        assert set(penpot.calls) <= {"login-with-password", "get-teams", "create-team", "get-projects", "create-file", "get-file",
                                     "update-file", "get-page", "delete-team"}, set(penpot.calls)
        assert penpot.calls.count("delete-team") == 1, "the team only: its file goes with it"
        # Counts only: no credential, no shape or file name, no address of the cluster.
        for secret in (EMAIL, PASSWORD, "main 0", "copy 1", "component 3", "part", "Design team", "persistence-check 2", "192.168."):
            assert secret not in out + err, secret
        sent = {c[9] for c in calls if c[7:9] == ["jcmd", "1"]}
        assert sent == {"GC.heap_info", "GC.run", "VM.flags"}, sent
        assert sum(c[7:10] == ["jcmd", "1", "GC.run"] for c in calls) == 8, "before and after each of the seven steps"
        assert all("heap_dump" not in " ".join(c) and "Thread.print" not in " ".join(c) for c in calls)


def test_failures():
    os.environ["PENPOT_MCP_TEST_EMAIL"], os.environ["PENPOT_MCP_TEST_PASSWORD"] = EMAIL, PASSWORD
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # The third save answered 500: the workloads stop there, the step's row shows it, the file and team still go.
        penpot = Penpot(fail_update_at=3)
        server, url = serve(penpot)
        try:
            code, out, err, _ = run_check(penpot, url, work)
            assert code == 1 and penpot.updates == 3, (code, penpot.updates)
            assert "FAIL small saves: update-file HTTP 500 internal/unhandled" in out and "Java heap space" not in out, out
            assert "small saves" in out and "one large batch" not in out and "reopen" not in out
            assert penpot.teams.keys() == {penpot.other} and not penpot.files
            # A team of the check's name left from an earlier run: refused before anything is created.
            leftover = Penpot(teams=["persistence-check 2026-12-22T120000Z"])
            server2, url2 = serve(leftover)
            code, out, err, calls = run_check(leftover, url2, work)
            server2.shutdown()
            assert str(code).startswith("refused: 1 team(s) named 'persistence-check' left") and "create-team" not in leftover.calls, code
            assert not calls, "nothing read from the cluster either"
            # Not a port-forward, and no credentials: refused before any call.
            for bad in ("https://penpot.doku-lab.net", "http://192.168.0.40:6060"):
                code, *_ = run_check(penpot, bad, work)
                assert str(code).startswith("refused: the check runs against a port-forward"), code
            # The test identity: one pair whole (the store's names, or the restore exercise's), never one of each.
            del os.environ["PENPOT_MCP_TEST_PASSWORD"]
            os.environ["PENPOT_RESTORE_TEST_PASSWORD"] = PASSWORD
            calls_before = len(penpot.calls)
            code, *_ = run_check(penpot, url, work)
            assert str(code).startswith("refused: set PENPOT_MCP_TEST_EMAIL and PENPOT_MCP_TEST_PASSWORD") and len(penpot.calls) == calls_before, code
            os.environ["PENPOT_RESTORE_TEST_EMAIL"] = EMAIL
            assert check.identity() == (EMAIL, PASSWORD)
            os.environ["PENPOT_MCP_TEST_EMAIL"], os.environ["PENPOT_MCP_TEST_PASSWORD"] = "mcp@example.invalid", "mcp-pass"
            assert check.identity() == ("mcp@example.invalid", "mcp-pass"), "the store's names first"
            for name in ("PENPOT_RESTORE_TEST_EMAIL", "PENPOT_RESTORE_TEST_PASSWORD"):
                del os.environ[name]
            os.environ["PENPOT_MCP_TEST_EMAIL"], os.environ["PENPOT_MCP_TEST_PASSWORD"] = EMAIL, PASSWORD
            # cleanup deletes the recorded team (its file with it), after checking it is one of the check's; it never
            # deletes a file id on its own, even one the state names.
            team, project = str(uuid.uuid4()), str(uuid.uuid4())
            penpot.teams[team] = {"name": "persistence-check 2026-12-22T130000Z", "projects": [project]}
            file_id, foreign_file = str(uuid.uuid4()), str(uuid.uuid4())
            penpot.files[file_id] = {"revn": 3, "vern": 0, "objects": {}, "components": set(), "project": project}
            penpot.files[foreign_file] = {"revn": 1, "vern": 0, "objects": {}, "components": set(), "project": penpot.teams[penpot.other]["projects"][0]}
            state = work / "left.json"
            state.write_text(json.dumps({"teams": [team], "files": [file_id, foreign_file]}))
            with redirect_stdout(io.StringIO()):
                assert check.cleanup(url, str(state)) == 0
            assert team not in penpot.teams and file_id not in penpot.files and penpot.other in penpot.teams
            assert foreign_file in penpot.files and "delete-file" not in penpot.calls, "a file id in the state is never deleted"
            assert json.loads(state.read_text()) == {"teams": [], "files": []}
            # Another team named in the state: left alone, reported, exit 1, still in the state.
            state.write_text(json.dumps({"teams": [penpot.other], "files": []}))
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                assert check.cleanup(url, str(state)) == 1
            assert "not a team named 'persistence-check' of the test identity, left alone" in err.getvalue()
            assert penpot.other in penpot.teams and json.loads(state.read_text())["teams"] == [penpot.other]
            # A recorded team already gone (an earlier deletion whose answer was lost): done, no call.
            gone = str(uuid.uuid4())
            state.write_text(json.dumps({"teams": [gone], "files": [str(uuid.uuid4())]}))
            deletes = penpot.calls.count("delete-team")
            with redirect_stdout(io.StringIO()):
                assert check.cleanup(url, str(state)) == 0
            assert penpot.calls.count("delete-team") == deletes and json.loads(state.read_text()) == {"teams": [], "files": []}
        finally:
            server.shutdown()
    owned = check.Owned({"teams": ["a"], "files": []}, os.devnull)
    try:
        owned.check("files", "b")
        raise AssertionError("an id it did not create accepted")
    except check.Refused as error:
        assert "not created by this check" in str(error)


def test_revisions():
    """#760: the revision Penpot 2.20.0 answers with, and its 204 for a deletion. A healthy run passes whatever success
    status the deletion gets; a save based on another revision, a repair, a rejected change or a reopen at another
    revision fails the run, and the team is still deleted."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for answer in (204, 200):
            penpot = Penpot(delete_answers=[answer])
            server, url = serve(penpot)
            try:
                code, out, err, _ = run_check(penpot, url, work)
            finally:
                server.shutdown()
            assert code == 0 and "not removed" not in err and "the check's team is deleted" in out, (answer, code, out, err)
            assert json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}
        cases = ((Penpot(writer_at=4), "FAIL small saves: update-file based the save on revision 4, not 3"),
                 (Penpot(repair_at=25), "FAIL flex layout: update-file based the save on revision 26, not 25"),
                 (Penpot(reject_at=2), "FAIL small saves: update-file rejected changes of the save"))
        for penpot, message in cases:
            server, url = serve(penpot)
            try:
                code, out, err, _ = run_check(penpot, url, work)
            finally:
                server.shutdown()
            assert code == 1 and message in out and "reopen" not in out, (message, out)
            assert penpot.teams.keys() == {penpot.other} and not penpot.files, "the team still deleted"
        # Another writer between the last save and the reopen: the reopen sees the extra revision.
        penpot = Penpot()
        server, url = serve(penpot)
        answer = penpot.answer

        def writer_before_reopen(method, raw, content_type, cookie):
            if method == "get-file" and penpot.updates == 37:
                for data in penpot.files.values():
                    data["revn"] = 38
            return answer(method, raw, content_type, cookie)
        penpot.answer = writer_before_reopen
        try:
            code, out, err, _ = run_check(penpot, url, work)
        finally:
            server.shutdown()
        assert code == 1 and "FAIL reopen: revision 38 (expected 37: 37 saves from revision 0), 1472 of 1472" in out, out


def test_review_failures():
    """Review 1 of #758: the bounds reached during a run, no answer to a save, the sample after a failure, an empty
    project or page list, a deletion that failed or whose answer was lost, then cleanup."""
    os.environ["PENPOT_MCP_TEST_EMAIL"], os.environ["PENPOT_MCP_TEST_PASSWORD"] = EMAIL, PASSWORD
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)

        def once(penpot, **kwargs):
            server, url = serve(penpot)
            try:
                return (*run_check(penpot, url, work, **kwargs), url, server)
            finally:
                server.shutdown()

        def clean(penpot):
            return penpot.teams.keys() == {penpot.other} and not penpot.files
        # The byte bound: the large batch would pass 100 KiB in all; stopped before it is sent.
        saved = check.MAX_REQUEST_BYTES
        check.MAX_REQUEST_BYTES = 100 << 10
        try:
            penpot = Penpot()
            code, out, err, *_ = once(penpot)
        finally:
            check.MAX_REQUEST_BYTES = saved
        assert code == 1 and penpot.updates == 20 and "FAIL one large batch: the request bounds" in out and clean(penpot), out
        # The time bound, on an injected clock (30 s a reading): stopped, the reopen never reached, the team still deleted.
        ticks = iter(range(0, 10 ** 6, 30))
        penpot = Penpot()
        code, out, err, *_ = once(penpot, clock=lambda: next(ticks))
        assert code == 1 and "the time bound (900 s)" in out and "reopen" not in out and penpot.updates < 37 and clean(penpot), out
        # No answer to the fifth save: reported as such, the deletion still runs.
        penpot = Penpot(drop_update_at=5)
        code, out, err, *_ = once(penpot)
        assert code == 1 and "FAIL small saves: update-file: no answer (" in out and penpot.updates == 5 and clean(penpot), out
        # A 500, then the sample after it fails (the pod gone): the 500 is the failure printed, the sample's a note.
        penpot = Penpot(fail_update_at=3)
        code, out, err, *_ = once(penpot, exec_limit=5)
        assert code == 1 and "FAIL small saves: update-file HTTP 500 internal/unhandled" in out, out
        assert "small saves: no sample (kubectl exec: exit 1)" in out and clean(penpot), out
        # The sample alone failing stops the run too.
        penpot = Penpot()
        code, out, err, *_ = once(penpot, exec_limit=5)
        assert code == 1 and "FAIL small saves: no sample" in out and "one large batch" not in out and clean(penpot), out
        # No project in the new team, no page in the new file: refused, reported, the team deleted.
        for penpot, message in ((Penpot(projects=False), "get-projects: the new team has no project"),
                                (Penpot(pages=False), "get-file: the new file has no page")):
            code, out, err, *_ = once(penpot)
            assert code == 1 and f"FAIL {message}" in out and "update-file" not in penpot.calls and clean(penpot), (message, out)
        # Penpot answers not-found to the deletion (gone already): done.
        penpot = Penpot(delete_answers=[404])
        code, out, err, *_ = once(penpot)
        assert code == 0 and json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}, (code, out, err)
        # The deletion refused (500): the state keeps the team and its file, cleanup then finishes the work.
        penpot = Penpot(delete_answers=[500])
        server, url = serve(penpot)
        try:
            code, out, err, _ = run_check(penpot, url, work)
            state = json.loads((work / "state.json").read_text())
            assert code == 1 and "make penpot-persistence-cleanup" in err and len(state["teams"]) == 1 and len(state["files"]) == 1, (code, err)
            assert "reopen: revision 37 (expected 37" in out and "FAIL" not in out, "the run itself passed"
            with redirect_stdout(io.StringIO()):
                assert check.cleanup(url, str(work / "state.json")) == 0
            assert clean(penpot) and json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}
            # The team deleted but the answer lost (the connection closed): reported, then cleanup finds it gone.
            penpot.delete_answers = ["drop"]
            code, out, err, _ = run_check(penpot, url, work)
            assert code == 1 and "not removed" in err and clean(penpot), (code, err)
            with redirect_stdout(io.StringIO()):
                assert check.cleanup(url, str(work / "state.json")) == 0
            assert json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}
        finally:
            server.shutdown()


FAKE_CURL = """#!/bin/sh
echo "$*" >> "$FAKE_CURL_LOG"
[ "${FAKE_READY:-yes}" = yes ] || exit 22
exit 0
"""
FAKE_PYTHON = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_PYTHON_ARGS"
sleep "${FAKE_PYTHON_SLEEP:-0}"
exit 0
"""


def test_forward():
    """The forward script (review 1 of #758), with stand-ins for kubectl, curl and the check: the check runs only through
    the forward kubectl opened and reported, alive, once /readyz answers 2xx through it (curl -f); a forward that ends,
    or a backend not ready, stops it before it starts (no password sent); a forward that ends during the check fails
    the target."""
    script = ROOT / "scripts/penpot-persistence-forward.sh"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        bindir = work / "bin"
        bindir.mkdir()
        for name, text in (("curl", FAKE_CURL), ("python", FAKE_PYTHON)):
            (bindir / name).write_text(text)
            (bindir / name).chmod(0o755)
        fake = work / "kubectl.py"
        fake.write_text(FAKE_KUBECTL)
        state, args, curl_log = work / "state.json", work / "check.args", work / "curl.log"

        def forward(log, **extra):
            args.unlink(missing_ok=True)
            env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "KUBECTL": f"{sys.executable} {fake} {log}",
                   "FAKE_FORWARD_PORT": "43117", "PENPOT_FORWARD_WAIT": "6", "FAKE_CURL_LOG": str(curl_log),
                   "FAKE_PYTHON_ARGS": str(args), **extra}
            return subprocess.run([str(script), str(bindir / "python"), "cleanup", str(state)], env=env, capture_output=True,
                                  text=True, timeout=60)
        # Not ready: refused, the check never started.
        result = forward(work / "k1.log", FAKE_READY="no")
        assert result.returncode == 1 and "no ready backend through the port-forward (port 43117)" in result.stderr, result.stderr
        assert not args.exists()
        assert "-fsS --max-time 2 -o /dev/null http://127.0.0.1:43117/readyz" in curl_log.read_text(), curl_log.read_text()
        # The forward ends (its port taken): refused with kubectl's own words, the check never started.
        result = forward(work / "k2.log", FAKE_FORWARD="fail")
        assert result.returncode == 1 and "the port-forward ended before the check started" in result.stderr, result.stderr
        assert "Unable to listen on any of the requested ports" in result.stderr and not args.exists()
        # Reported, alive, ready: the check runs on that port with the action and state given.
        result = forward(work / "k3.log")
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert args.read_text().splitlines() == [str(script.parent / "penpot-persistence-check.py"), "cleanup",
                                                 "http://127.0.0.1:43117", str(state)], args.read_text()
        first = json.loads((work / "k3.log").read_text().splitlines()[0])
        assert first == ["-n", "penpot", "port-forward", "--address", "127.0.0.1", "service/penpot-backend", ":6060"], first
        # The forward ends while the check runs: the target fails, with kubectl's output.
        result = forward(work / "k4.log", FAKE_FORWARD="short", FAKE_PYTHON_SLEEP="3")
        assert result.returncode == 1 and "the port-forward ended during the check" in result.stderr, result.stderr
        assert args.exists()

def recipe(text, target):
    match = re.search(rf"^{re.escape(target)}:.*?\n((?:\t.*\n)+)", text, re.M)
    return match.group(1)


def test_make():
    text = (ROOT / "Makefile").read_text()
    for target in ("penpot-persistence-check", "penpot-persistence-cleanup"):
        body = recipe(text, target)
        lines = body.splitlines()
        assert lines[0].startswith('\t@test "$(PENPOT_PERSISTENCE_APPROVED)" = yes ||'), target
        action = {"penpot-persistence-check": "run", "penpot-persistence-cleanup": "cleanup"}[target]
        assert lines[-1] == f"\t@scripts/penpot-persistence-forward.sh $(VENV)/bin/python {action} $(PENPOT_PERSISTENCE_STATE)", lines[-1]
        assert "port-forward" not in body and "curl" not in body, "the forward is the script's, not a recipe's"
        assert re.search(r"\.PHONY:[^\n]*\b" + target + r"\b", text), target
    assert "PENPOT_PERSISTENCE_PORT" not in text, "no port fixed in advance"
    forward = (ROOT / "scripts/penpot-persistence-forward.sh").read_text()
    assert "port-forward --address 127.0.0.1 service/penpot-backend :6060" in forward and "curl -fsS" in forward
    assert 'kill -0 "$pf"' in forward and "${KUBECTL:-kubectl --context doku-lab}" in forward
    assert "PENPOT_PERSISTENCE_STATE := .local/penpot-persistence/state.json" in text
    assert "\t$(VENV)/bin/python tests/penpot-persistence.py\n" in recipe(text, "penpot-check")
    script = (ROOT / "scripts/penpot-persistence-check.py").read_text()
    assert "class Api" not in script and "R.Api(url)" in script, "the restore exercise's RPC client, not a second one"
    assert "heap_dump" not in script.replace("never a heap dump", "") and "Thread.print" not in script


if __name__ == "__main__":
    test_plan()
    test_transit()
    test_heap_parsing()
    test_run()
    test_failures()
    test_revisions()
    test_review_failures()
    test_forward()
    test_make()
    print("PASS: the persistence check (#758): 37 saves, 1502 changes and 1472 shapes inside the declared bounds; its transit"
          " decodes to Penpot's records; one team and one file created, reopened, the team deleted, no other id touched; the"
          " first 5xx or lost answer stops it and is printed, the deletion still runs; the byte and time bounds stop it;"
          " leftovers, a non-local address, missing credentials, no project or page refused; cleanup finishes a failed"
          " deletion, counts a gone team done and leaves another alone; only jcmd GC.heap_info, GC.run, VM.flags; counts only"
          " in the output; the forward checked before the password is sent; gated targets")
