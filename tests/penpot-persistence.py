#!/usr/bin/env python3
"""The Penpot persistence check (#758, scripts/penpot-persistence-check.py), offline: a stub of Penpot's API (the RPC
methods the check calls and the backend's /metrics) and a stand-in kubectl. Checked: the workloads stay inside the
declared bounds; the transit the check sends decodes to what Penpot's schema needs (keywords, uuids, the shape, rect,
point and matrix records); a run creates one team and one file, touches no other id, reopens the file and deletes both;
the first save answered 5xx stops it and is reported, and cleanup still runs; leftovers, a non-local address and missing
credentials are refused before anything is created; cleanup deletes only what a state file names; only jcmd's
GC.heap_info, GC.run and VM.flags are sent; the output holds counts only; the Make targets are gated."""
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import threading
import uuid
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("penpot_persistence", ROOT / "scripts/penpot-persistence-check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
EMAIL, PASSWORD = "tester@example.invalid", "a-test-password-7f3"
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
    """What the check may call, with the answers 2.20.0 gives in JSON (camelCase keys)."""

    def __init__(self, fail_update_at=None, teams=()):
        self.calls, self.teams, self.files, self.fail_update_at, self.updates = [], {}, {}, fail_update_at, 0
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
            self.teams[team] = {"name": params["name"], "projects": [project]}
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
                         "features": ["fdata/pointer-map", "components/v2", "layout/grid"], "data": {"pages": [self.page]}}, None
        if method == "get-page":
            assert params["pageId"] == self.page
            return 200, {"objects": {k: {"id": k} for k in self.files[params["fileId"]]["objects"]}}, None
        if method == "delete-file":
            del self.files[params["id"]]
            return 200, None, None
        if method == "delete-team":
            del self.teams[params["id"]]
            return 200, None, None
        raise AssertionError(f"unexpected method {method}")

    def update(self, params):
        self.updates += 1
        if self.updates == self.fail_update_at:
            return 500, {"type": "internal", "code": "unhandled", "hint": "Java heap space"}, None
        data = self.files[str(params[kw("id")])]
        assert isinstance(params[kw("session-id")], uuid.UUID) and params[kw("revn")] == data["revn"] and params[kw("vern")] == 0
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
        data["revn"] += 1
        return 200, {"revn": data["revn"], "lagged": []}, None


def serve(penpot):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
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
            body = json.dumps(payload).encode() if payload is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if cookie:
                self.send_header("Set-Cookie", cookie + "; Path=/; HttpOnly")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://localhost:{server.server_address[1]}"


FAKE_KUBECTL = r'''
import json, sys
from pathlib import Path
log = Path(sys.argv[1]); args = sys.argv[2:]
log.open("a").write(json.dumps(args) + "\n")
state = log.with_suffix(".gc")
if args[2:4] == ["get", "pods"]:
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


def run_check(penpot, url, work, **kwargs):
    log = work / f"kubectl-{uuid.uuid4().hex}.log"
    fake = work / "kubectl.py"
    fake.write_text(FAKE_KUBECTL)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = check.run(url, str(work / "state.json"), kubectl=f"{sys.executable} {fake} {log}", pause=0, **kwargs)
        except check.Refused as error:
            code = f"refused: {error}"
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return code, out.getvalue(), err.getvalue(), calls


def test_plan():
    plan = check.Plan(uuid.uuid4(), uuid.uuid4())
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
    os.environ["PENPOT_RESTORE_TEST_EMAIL"], os.environ["PENPOT_RESTORE_TEST_PASSWORD"] = EMAIL, PASSWORD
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
        assert len(rows) == 4 and "reopen: revision 37 (last save 37); 1472 of 1472 shapes persisted" in out, out
        assert "heap maximum 1792 MiB" in out and " 671 " in out and " 403 " in out and " 1565 " in out, out
        assert "the check's file and team are deleted" in out
        assert penpot.teams.keys() == {penpot.other} and not penpot.files, "what it created is gone, the other team untouched"
        assert json.loads((work / "state.json").read_text()) == {"teams": [], "files": []}
        assert penpot.calls.count("update-file") == 37 and penpot.calls.count("create-team") == 1 and penpot.calls.count("create-file") == 1
        assert set(penpot.calls) <= {"login-with-password", "get-teams", "create-team", "get-projects", "create-file", "get-file",
                                     "update-file", "get-page", "delete-file", "delete-team"}, set(penpot.calls)
        # Counts only: no credential, no shape or file name, no address of the cluster.
        for secret in (EMAIL, PASSWORD, "main 0", "copy 1", "component 3", "part", "Design team", "persistence-check 2", "192.168."):
            assert secret not in out + err, secret
        sent = {c[9] for c in calls if c[7:9] == ["jcmd", "1"]}
        assert sent == {"GC.heap_info", "GC.run", "VM.flags"}, sent
        assert sum(c[7:10] == ["jcmd", "1", "GC.run"] for c in calls) == 8, "before and after each of the seven steps"
        assert all("heap_dump" not in " ".join(c) and "Thread.print" not in " ".join(c) for c in calls)


def test_failures():
    os.environ["PENPOT_RESTORE_TEST_EMAIL"], os.environ["PENPOT_RESTORE_TEST_PASSWORD"] = EMAIL, PASSWORD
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
            del os.environ["PENPOT_RESTORE_TEST_PASSWORD"]
            calls_before = len(penpot.calls)
            code, *_ = run_check(penpot, url, work)
            assert str(code).startswith("refused: set PENPOT_RESTORE_TEST_EMAIL") and len(penpot.calls) == calls_before, code
            os.environ["PENPOT_RESTORE_TEST_PASSWORD"] = PASSWORD
            # cleanup deletes what the state names, after checking each team is one of the check's.
            team, project = str(uuid.uuid4()), str(uuid.uuid4())
            penpot.teams[team] = {"name": "persistence-check 2026-12-22T130000Z", "projects": [project]}
            file_id = str(uuid.uuid4())
            penpot.files[file_id] = {"revn": 3, "vern": 0, "objects": {}, "components": set(), "project": project}
            state = work / "left.json"
            state.write_text(json.dumps({"teams": [team], "files": [file_id]}))
            with redirect_stdout(io.StringIO()):
                assert check.cleanup(url, str(state)) == 0
            assert team not in penpot.teams and file_id not in penpot.files and penpot.other in penpot.teams
            assert json.loads(state.read_text()) == {"teams": [], "files": []}
            state.write_text(json.dumps({"teams": [penpot.other], "files": []}))
            try:
                check.cleanup(url, str(state))
                raise AssertionError("another team deleted")
            except check.Refused as error:
                assert "not a team named 'persistence-check'" in str(error)
            assert penpot.other in penpot.teams
        finally:
            server.shutdown()
    owned = check.Owned({"teams": ["a"], "files": []}, os.devnull)
    try:
        owned.check("files", "b")
        raise AssertionError("an id it did not create accepted")
    except check.Refused as error:
        assert "not created by this check" in str(error)


def recipe(text, target):
    match = re.search(rf"^{re.escape(target)}:.*?\n((?:\t.*\n)+)", text, re.M)
    return match.group(1)


def test_make():
    text = (ROOT / "Makefile").read_text()
    for target in ("penpot-persistence-check", "penpot-persistence-cleanup"):
        body = recipe(text, target)
        lines = body.splitlines()
        assert lines[0].startswith('\t@test "$(PENPOT_PERSISTENCE_APPROVED)" = yes ||'), target
        assert "port-forward service/penpot-backend $(PENPOT_PERSISTENCE_PORT):6060" in body and "trap 'kill $$pf 2>/dev/null' EXIT" in body
        assert "--context doku-lab -n penpot" in body and f" {target.rsplit('-', 1)[1]} " in body.replace('"http', ' "http')
        assert re.search(r"\.PHONY:[^\n]*\b" + target + r"\b", text), target
    assert '"http://localhost:$(PENPOT_PERSISTENCE_PORT)" $(PENPOT_PERSISTENCE_STATE)' in recipe(text, "penpot-persistence-check")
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
    test_make()
    print("PASS: the persistence check (#758): 37 saves, 1502 changes and 1472 shapes inside the declared bounds; its transit"
          " decodes to Penpot's records; one team and one file created, reopened and deleted, no other id touched; the first"
          " 5xx stops it and cleanup still runs; leftovers, a non-local address and missing credentials refused first;"
          " cleanup limited to the state file; only jcmd GC.heap_info, GC.run, VM.flags; counts only in the output; gated targets")
