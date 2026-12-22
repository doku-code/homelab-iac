#!/usr/bin/env python3
"""A bounded persistence check of Penpot's saves (#758, after #754), run by the lead: make penpot-persistence-check.

  penpot-persistence-check.py run <url> <state-file>       the workloads below; exit 0 when every save and the reopen pass
  penpot-persistence-check.py cleanup <url> <state-file>   deletes the file and team a run recorded, nothing else
  penpot-persistence-check.py plan                         the workloads' counts and the bounds, offline

<url> is http://127.0.0.1:<port>, a port-forward to the backend's Service (port 6060: its API and its /metrics) that
kubectl opened on a port it chose (scripts/penpot-persistence-forward.sh, which the Make targets run). The check signs in as the test identity: PENPOT_MCP_TEST_EMAIL and PENPOT_MCP_TEST_PASSWORD (the store's names,
/penpot), or the restore exercise's PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD when the first pair is unset,
with the restore exercise's RPC client (scripts/penpot-restore.py, Api), creates a team named "persistence-check
<UTC time>" and one file in its default project, and touches nothing else: every call that changes or reads a file or
team carries an id this run created (recorded in <state-file> before it is used), and a team of that name left from
an earlier run stops it before anything is created (cleanup first). It reads no other team's projects or files; it
lists the teams once, by name, for that leftover check. It deletes only its team (Penpot deletes the team's project and
file with it, and keeps them, marked deleted, until its own garbage collection); never a file on its own.

Workloads, serial, through update-file as the editor sends it (transit, with the file's features, revn and vern): 20
small saves of one shape; one save of a board with 400 shapes; 10 components (main board and one shape each) then 30
instances; 10 boards given a flex layout, then its direction changed; 5 boards of 40 shapes in one save, then 5 more
saved one by one; a board growing by 100 shapes in each of 5 saves; then the file reopened (get-file at the last
revision, get-page with every shape created). The bounds below are fixed and checked before each save; the first
answer other than 200, or no answer, stops the workloads and is reported (HTTP status and Penpot's error type and
code). MAX_SECONDS bounds the whole run, samples and reopen included, deletion excepted: it is checked before each save,
sample and the reopen, and each kubectl call's own timeout is cut to what is left. It is not a load test.

Around each step it reads, from the backend pod: heap used and committed, then heap used after a requested collection
(jcmd GC.heap_info, GC.run, GC.heap_info; the maximum from VM.flags; never a heap dump, never another jcmd command),
the collectors' count and time (the backend's own /metrics, jvm_gc_collection_seconds), the container's working set and
the node's available memory (the kubelet's stats summary). The table it prints holds counts, sizes and durations only:
no shape name, no content, no address, no credential. The team is deleted at the end; if that fails, cleanup, which
deletes only recorded teams that the test identity still has under the check's name, and counts one already gone as
done.
Environment: KUBECTL (default "kubectl --context doku-lab").
"""
import datetime
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "penpot"
SELECTOR = "app.kubernetes.io/name=penpot-backend"
CONTAINER = "penpot-backend"
TEAM_PREFIX = "persistence-check "
FILE_NAME = "persistence-check"
CLIENT = "penpot-persistence-check"
ZERO = uuid.UUID(int=0)  # the root frame of a page
JCMD = ("GC.heap_info", "GC.run", "VM.flags")  # the only diagnostic commands sent; `jcmd -l` finds the process
# Hard bounds (tests/penpot-persistence.py checks the plan against them).
MAX_CHANGES = 2000             # changes sent, all saves together
MAX_REQUEST_BYTES = 16 << 20   # bytes sent in update-file requests, all together
MAX_SAVE_BYTES = 2 << 20       # one update-file request
MAX_FILE_SHAPES = 2000         # shapes the file holds at the end
MAX_SECONDS = 900              # the run, sign-in to reopen (deletion excepted)
PAUSE_SECONDS = 1.0            # between two saves
MIB = 1 << 20


def restore_module():
    spec = importlib.util.spec_from_file_location("penpot_restore", ROOT / "scripts/penpot-restore.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = restore_module()
Refused = R.Refused


class OutOfTime(Refused):
    """MAX_SECONDS reached."""


class Deadline:
    def __init__(self, clock, seconds):
        self.clock, self.end = clock, clock() + seconds

    def left(self):
        return self.end - self.clock()

    def check(self, what):
        if self.left() <= 0:
            raise OutOfTime(f"{what}: the time bound ({MAX_SECONDS} s)")


# Transit (JSON, uncached), as Penpot's backend reads a request with Content-Type application/transit+json: keywords
# and uuids and the tagged records (shape, rect, point, matrix: app.common.types.shape and app.common.geom, 2.20.0)
# that a JSON body cannot carry. Map keys are keywords.
class Kw(str):
    """A keyword value."""


class Tagged:
    def __init__(self, tag, rep):
        self.tag, self.rep = tag, rep


def transit(value):
    if isinstance(value, Kw):
        return "~:" + value
    if isinstance(value, uuid.UUID):
        return "~u" + str(value)
    if isinstance(value, Tagged):
        return ["~#" + value.tag, transit(value.rep)]
    if isinstance(value, (set, frozenset)):
        return ["~#set", [transit(v) for v in sorted(value, key=str)]]
    if isinstance(value, dict):
        out = ["^ "]
        for key, item in value.items():
            out += ["~:" + key, transit(item)]
        return out
    if isinstance(value, (list, tuple)):
        return [transit(v) for v in value]
    if isinstance(value, str) and value[:1] in ("~", "^", "`"):
        return "~" + value
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError(f"no transit form for {type(value).__name__}")


def encode(value):
    return json.dumps(transit(value), separators=(",", ":")).encode()


IDENTITY = Tagged("matrix", {"a": 1, "b": 0, "c": 0, "d": 1, "e": 0, "f": 0})


def shape(kind, ident, name, parent, frame, x, y, width, height, **extra):
    """A shape as the editor sends it in add-obj: the base and geometry attributes the 2.20.0 schema requires."""
    corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
    attrs = {"id": ident, "name": name, "type": Kw(kind), "parent-id": parent, "frame-id": frame,
             "x": x, "y": y, "width": width, "height": height, "rotation": 0,
             "selrect": Tagged("rect", {"x": x, "y": y, "width": width, "height": height,
                                        "x1": x, "y1": y, "x2": x + width, "y2": y + height}),
             "points": [Tagged("point", {"x": px, "y": py}) for px, py in corners],
             "transform": IDENTITY, "transform-inverse": IDENTITY, "fills": [], "strokes": []}
    if kind == "frame":
        attrs["shapes"] = []
    attrs.update(extra)
    return Tagged("shape", attrs)


class Workload:
    """The workloads: steps of saves, each save a list of changes, every id made here. `alive` is every shape the file
    holds at the end (nothing is deleted)."""

    def __init__(self, page, file_id, new_id=uuid.uuid4):
        self.page, self.file_id, self.new_id, self.alive = page, file_id, new_id, []
        self.steps = []
        self.steps.append(("small saves", [[self.rect(ZERO, 40 * i, 0)] for i in range(20)]))
        self.steps.append(("one large batch", [self.board(0, 200, 400)]))
        mains, saves = [], [[]]
        for i in range(10):
            board, child = self.new_id(), self.new_id()
            saves[0] += [self.add(board, shape("frame", board, f"main {i}", ZERO, ZERO, 60 * i, 2000, 50, 50, **{
                "component-id": board, "component-file": file_id, "component-root": True, "main-instance": True})),
                self.add(child, shape("rect", child, "part", board, board, 60 * i + 5, 2005, 20, 20), parent=board, frame=board),
                {"type": Kw("add-component"), "id": board, "name": f"component {i}", "path": "",
                 "main-instance-id": board, "main-instance-page": page}]
            mains.append((board, child))
        saves.append([])
        for j in range(30):
            main, part = mains[j % 10]
            copy, copy_child = self.new_id(), self.new_id()
            saves[1] += [self.add(copy, shape("frame", copy, f"copy {j}", ZERO, ZERO, 60 * j, 2100, 50, 50, **{
                "component-id": main, "component-file": file_id, "component-root": True, "shape-ref": main})),
                self.add(copy_child, shape("rect", copy_child, "part", copy, copy, 60 * j + 5, 2105, 20, 20,
                                           **{"shape-ref": part}), parent=copy, frame=copy)]
        self.steps.append(("components and instances", saves))
        boards = [self.board(70 * i, 2300, 5) for i in range(10)]
        ids = [b[0]["id"] for b in boards]
        layout = {"layout": Kw("flex"), "layout-flex-dir": Kw("row"), "layout-gap-type": Kw("simple"),
                  "layout-gap": {"row-gap": 4, "column-gap": 4}, "layout-padding-type": Kw("simple"),
                  "layout-padding": {"p1": 4, "p2": 4, "p3": 4, "p4": 4}, "layout-align-items": Kw("start"),
                  "layout-justify-content": Kw("start"), "layout-wrap-type": Kw("nowrap")}
        self.steps.append(("flex layout", [[c for b in boards for c in b], [self.modify(i, layout) for i in ids],
                                           [self.modify(i, {"layout-flex-dir": Kw("column")}) for i in ids]]))
        self.steps.append(("5 boards in one save", [[c for i in range(5) for c in self.board(300 * i, 2600, 40)]]))
        self.steps.append(("5 boards one by one", [self.board(300 * i, 3000, 40) for i in range(5)]))
        growing = self.new_id()
        grow = [[self.add(growing, shape("frame", growing, "growing", ZERO, ZERO, 0, 3400, 2000, 2000))]]
        for round_ in range(5):
            batch = [self.rect(growing, 20 * (k % 50), 3400 + 20 * (k // 50) + 200 * round_) for k in range(100)]
            if round_ == 0:
                grow[0] += batch
            else:
                grow.append(batch)
        self.steps.append(("growing file", grow))

    def add(self, ident, obj, parent=ZERO, frame=ZERO):
        self.alive.append(ident)
        return {"type": Kw("add-obj"), "id": ident, "page-id": self.page, "frame-id": frame, "parent-id": parent, "obj": obj}

    def rect(self, board, x, y):
        ident = self.new_id()
        return self.add(ident, shape("rect", ident, "shape", board, board, x, y, 10, 10), parent=board, frame=board)

    def board(self, x, y, count):
        ident = self.new_id()
        return [self.add(ident, shape("frame", ident, "board", ZERO, ZERO, x, y, 280, 280))] + [
            self.rect(ident, x + 12 * (k % 20), y + 12 * (k // 20)) for k in range(count)]

    def modify(self, ident, attrs):
        return {"type": Kw("mod-obj"), "id": ident, "page-id": self.page,
                "operations": [{"type": Kw("set"), "attr": Kw(k), "val": v} for k, v in attrs.items()]}

    def totals(self):
        saves = [s for _, step in self.steps for s in step]
        return {"saves": len(saves), "changes": sum(len(s) for s in saves), "shapes": len(self.alive)}


class Probe:
    """The backend pod's memory, read with kubectl (jcmd in the container, the kubelet's stats summary) and its own
    /metrics through the port-forward."""

    def __init__(self, api, kubectl=None, deadline=None):
        self.api, self.kubectl_cmd = api, shlex.split(kubectl or os.environ.get("KUBECTL") or "kubectl --context doku-lab")
        self.deadline = deadline
        pods = json.loads(self.kubectl("-n", NAMESPACE, "get", "pods", "-l", SELECTOR, "-o", "json"))["items"]
        running = sorted((p for p in pods if p["status"].get("phase") == "Running"), key=lambda p: p["metadata"]["name"])
        if len(running) != 1:
            raise Refused(f"{len(running)} running backend pods (one expected: a rollout in progress?)")
        self.pod, self.node = running[0]["metadata"]["name"], running[0]["spec"]["nodeName"]
        listed = [line.split(None, 1) for line in self.exec("jcmd", "-l").splitlines() if line.strip()]
        jvms = [fields[0] for fields in listed if len(fields) == 2 and fields[0].isdigit() and "jdk.jcmd" not in fields[1]]
        if len(jvms) != 1:
            raise Refused(f"{len(jvms)} Java processes in the backend container (one expected)")
        self.pid = jvms[0]
        flags = re.search(r"-XX:MaxHeapSize=(\d+)", self.jcmd("VM.flags"))
        self.max_heap = int(flags.group(1)) if flags else 0

    def kubectl(self, *args):
        timeout = 120 if self.deadline is None else max(1, min(120, self.deadline.left()))
        result = subprocess.run([*self.kubectl_cmd, *args], capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise Refused(f"kubectl {args[2] if len(args) > 2 else ''}: exit {result.returncode}")
        return result.stdout

    def exec(self, *command):
        return self.kubectl("-n", NAMESPACE, "exec", self.pod, "-c", CONTAINER, "--", *command)

    def jcmd(self, command):
        if command not in JCMD:
            raise Refused(f"jcmd {command}: not one of {', '.join(JCMD)}")
        return self.exec("jcmd", self.pid, command)

    def heap(self):
        """(used, committed) bytes from GC.heap_info: G1's or Parallel's heap line, ZGC's, or the sum of a generational
        collector's generations."""
        text = self.jcmd("GC.heap_info")
        g1 = re.search(r"heap\s+total (?:reserved \d+K, committed (\d+)K|(\d+)K), used (\d+)K", text)
        if g1:
            return int(g1.group(3)) * 1024, int(g1.group(1) or g1.group(2)) * 1024
        z = re.search(r"used (\d+)M, capacity (\d+)M", text)
        if z:
            return int(z.group(1)) * MIB, int(z.group(2)) * MIB
        generations = re.findall(r"generation\s+total (\d+)K, used (\d+)K", text)
        if generations:
            return sum(int(u) for _, u in generations) * 1024, sum(int(t) for t, _ in generations) * 1024
        raise Refused("GC.heap_info: an answer this check cannot read")

    def gc(self):
        status, _, body = self.api.open(urllib.request.Request(f"{self.api.url}/metrics"), timeout=30)
        if status != 200:
            raise Refused(f"/metrics: HTTP {status}")
        count = seconds = 0.0
        for line in body.decode().splitlines():
            name, _, value = line.rpartition(" ")
            if name.startswith("jvm_gc_collection_seconds_count"):
                count += float(value)
            elif name.startswith("jvm_gc_collection_seconds_sum"):
                seconds += float(value)
        return count, seconds

    def memory(self):
        summary = json.loads(self.kubectl("get", "--raw", f"/api/v1/nodes/{self.node}/proxy/stats/summary"))
        pod = next((p for p in summary.get("pods", []) if p["podRef"]["name"] == self.pod), {})
        container = next((c for c in pod.get("containers", []) if c["name"] == CONTAINER), {})
        return (container.get("memory") or {}).get("workingSetBytes", 0), summary["node"]["memory"].get("availableBytes", 0)

    def sample(self):
        used, committed = self.heap()
        self.jcmd("GC.run")
        after, _ = self.heap()
        count, seconds = self.gc()
        working_set, available = self.memory()
        return {"heap": used, "committed": committed, "after_gc": after, "gc_count": count, "gc_seconds": seconds,
                "working_set": working_set, "node_available": available}


def write_state(path, state):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(state, indent=2) + "\n")


# The test identity: the store's names (/penpot, the agent sessions' test identity), or the restore exercise's. One pair
# is taken whole, never one value of each; neither value is ever printed.
TEST_IDENTITY_VARS = (("PENPOT_MCP_TEST_EMAIL", "PENPOT_MCP_TEST_PASSWORD"), ("PENPOT_RESTORE_TEST_EMAIL", "PENPOT_RESTORE_TEST_PASSWORD"))


def identity():
    for email_var, password_var in TEST_IDENTITY_VARS:
        email, password = os.environ.get(email_var), os.environ.get(password_var)
        if email and password:
            return email, password
    raise Refused("set PENPOT_MCP_TEST_EMAIL and PENPOT_MCP_TEST_PASSWORD (the test identity, /penpot), or "
                  "PENPOT_RESTORE_TEST_EMAIL and PENPOT_RESTORE_TEST_PASSWORD")


def sign_in(url):
    if not R.PUBLIC_URI.match(url.rstrip("/")):
        raise Refused(f"the check runs against a port-forward, http://localhost:<port> (got {url!r})")
    email, password = identity()
    api = R.Api(url)
    api.rpc("login-with-password", {"email": email, "password": password}, client=CLIENT)
    if not api.cookie:
        raise Refused("login-with-password: no session")
    return api


class Owned:
    """The ids this run created; any other refused before a call that names it (the team's projects, the file's read)."""

    def __init__(self, state, path):
        self.state, self.path = state, path

    def record(self, kind, ident):
        self.state[kind].append(ident)
        write_state(self.path, self.state)

    def check(self, kind, ident):
        if ident not in self.state[kind]:
            raise Refused(f"{kind[:-1]} {ident}: not created by this check")
        return ident


ROW = "{:<26} {:>5} {:>7} {:>8} {:>8} {:>7} {:>8} {:>9} {:>8} {:>8} {:>7} {:>8} {:>9}"
HEAD = ("step", "saves", "changes", "KiB sent", "slowest", "status", "heap MiB", "committed", "after GC", "GC count",
        "GC s", "WSS MiB", "node MiB")


def row(step, saves, changes, sent, slowest, status, sample):
    if sample is None:
        return ROW.format(step, saves, changes, f"{sent / 1024:.0f}", f"{slowest:.2f}s", status, *["-"] * 7)
    mib = lambda v: f"{v / MIB:.0f}"
    return ROW.format(step, saves, changes, f"{sent / 1024:.0f}", f"{slowest:.2f}s", status, mib(sample["heap"]),
                      mib(sample["committed"]), mib(sample["after_gc"]), f"{sample['gc_count']:.0f}",
                      f"{sample['gc_seconds']:.1f}", mib(sample["working_set"]), mib(sample["node_available"]))


ERRORS = (Refused, OSError, KeyError, ValueError, TypeError, subprocess.TimeoutExpired)


def remove_teams(api, state, state_path, known=None):
    """Deletes the recorded teams one at a time, the state saved after each; Penpot deletes a team's projects and files
    with it, so no file id is ever deleted on its own. `known` (cleanup): the test identity's teams, id to name; a
    recorded team not among them is gone already, one under another name is left alone and reported. A team Penpot
    answers not-found for is gone too. Every error is collected, none raised: the next team is still tried."""
    problems = []
    for team_id in list(state["teams"]):
        try:
            if known is not None and team_id in known and not known[team_id].startswith(TEAM_PREFIX):
                problems.append(f"team {team_id}: not a team named {TEAM_PREFIX.strip()!r} of the test identity, left alone")
                continue
            if known is None or team_id in known:
                api.last = {}
                api.rpc("delete-team", {"id": team_id}, client=CLIENT)
        except Exception as error:  # every error, a timeout included: reported, and the state still says what is left
            if not (api.last.get("method") == "delete-team" and str(api.last.get("error", "")).startswith("not-found")):
                problems.append(f"team {team_id}: {error}")
                continue
        state["teams"].remove(team_id)
        write_state(state_path, state)
    if not state["teams"] and state["files"]:
        state["files"] = []
        write_state(state_path, state)
    return problems


def run(url, state_path, kubectl=None, pause=PAUSE_SECONDS, clock=time.monotonic):
    started, deadline = clock(), Deadline(clock, MAX_SECONDS)
    api = sign_in(url)
    leftovers = [t for t in api.rpc("get-teams", {}, client=CLIENT) or [] if str(t.get("name", "")).startswith(TEAM_PREFIX)]
    if leftovers:
        raise Refused(f"{len(leftovers)} team(s) named {TEAM_PREFIX.strip()!r} left from an earlier run: make penpot-persistence-cleanup")
    probe = Probe(api, kubectl, deadline)
    owned = Owned({"teams": [], "files": []}, state_path)
    write_state(state_path, owned.state)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    team = api.rpc("create-team", {"name": TEAM_PREFIX + stamp}, client=CLIENT)
    owned.record("teams", team["id"])
    result, report, notes = {"ok": False, "failed": ""}, [], []

    def fail(text):
        result["failed"] = result["failed"] or text  # the first failure is the one reported

    def sample(step):
        """The pod's figures, or None: a failed sample never hides the failure before it."""
        try:
            deadline.check(f"{step}: the sample")
            return probe.sample()
        except ERRORS as error:
            notes.append(f"{step}: no sample ({error})")
            fail(f"{step}: no sample ({error})")
            return None

    problems = ["not reached"]
    try:
        projects = api.rpc("get-projects", {"teamId": owned.check("teams", team["id"])}, client=CLIENT) or []
        if not projects:
            raise Refused("get-projects: the new team has no project")
        project = next((p for p in projects if p.get("isDefault")), projects[0])
        created = api.rpc("create-file", {"name": FILE_NAME, "projectId": project["id"]}, client=CLIENT)
        file_id = created["id"]
        owned.record("files", file_id)
        opened = api.rpc("get-file", {"id": owned.check("files", file_id)}, client=CLIENT)
        pages = (opened.get("data") or {}).get("pages") or []
        if not pages:
            raise Refused("get-file: the new file has no page")
        page, revn, vern = pages[0], opened["revn"], opened.get("vern", 0)
        first_revn, saved = revn, 0
        features = set(opened.get("features") or [])
        plan = Workload(uuid.UUID(page), uuid.UUID(file_id))
        totals = plan.totals()
        if totals["changes"] > MAX_CHANGES or totals["shapes"] > MAX_FILE_SHAPES:
            raise Refused(f"the plan exceeds its bounds: {totals}")
        session, sent_total, changes_total = uuid.uuid4(), 0, 0
        print(f"backend pod: heap maximum {probe.max_heap / MIB:.0f} MiB (VM.flags); {totals['saves']} saves, "
              f"{totals['changes']} changes, {totals['shapes']} shapes planned")
        report += [ROW.format(*HEAD), row("before", 0, 0, 0, 0.0, "-", sample("before"))]
        for name, saves in plan.steps:
            if result["failed"]:
                break
            sent = changes = done = 0
            slowest, status = 0.0, 200
            for save in saves:
                body = encode({"id": uuid.UUID(file_id), "session-id": session, "revn": revn, "vern": vern,
                               "features": features, "changes": save})
                if len(body) > MAX_SAVE_BYTES or sent_total + len(body) > MAX_REQUEST_BYTES:
                    status = "bound"
                    fail(f"{name}: the request bounds ({len(body)} bytes in this save, {sent_total + len(body)} in all; "
                         f"at most {MAX_SAVE_BYTES} and {MAX_REQUEST_BYTES})")
                    break
                if deadline.left() <= 0:
                    status = "time"
                    fail(f"{name}: the time bound ({MAX_SECONDS} s)")
                    break
                api.last = {}
                try:
                    answer = api.rpc("update-file", None, body=body, content_type="application/transit+json", client=CLIENT) or {}
                except Refused:
                    status = api.last.get("status", 0)
                    fail(f"{name}: update-file HTTP {status} {api.last.get('error', '')}".strip())
                    break
                except OSError as error:
                    status = "none"
                    fail(f"{name}: update-file: no answer ({type(error).__name__})")
                    break
                finally:
                    sent, sent_total = sent + len(body), sent_total + len(body)
                    slowest = max(slowest, api.last.get("seconds", 0.0))
                # 2.20.0 answers with the revision the save was based on (the file's before it) and stores the file
                # at that plus one: the next save is based on that. A save based on another revision (another writer),
                # a repair (plus two) or a change rejected is not the editor's work persisted as sent.
                if not isinstance(answer, dict) or answer.get("rejected") is not None:
                    status = "rejected"
                    fail(f"{name}: update-file rejected changes of the save")
                    break
                if answer.get("revn") != revn:
                    status = "revision"
                    fail(f"{name}: update-file based the save on revision {answer.get('revn')}, not {revn}")
                    break
                revn, saved = revn + 1, saved + 1
                changes, changes_total, done = changes + len(save), changes_total + len(save), done + 1
                time.sleep(pause)
            report.append(row(name, done, changes, sent, slowest, status, sample(name)))
        if not result["failed"]:
            deadline.check("the reopen")
            reopened = api.rpc("get-file", {"id": owned.check("files", file_id)}, client=CLIENT)
            objects = (api.rpc("get-page", {"fileId": file_id, "pageId": page}, client=CLIENT) or {}).get("objects") or {}
            present = sum(str(i) in objects for i in plan.alive)
            # Each save adds one revision: after n saves a file opened at revision r is at r + n (a new file: n).
            expected = f"expected {revn}: {saved} saves from revision {first_revn}"
            result["ok"] = reopened.get("revn") == revn and present == len(plan.alive)
            if not result["ok"]:
                fail(f"reopen: revision {reopened.get('revn')} ({expected}), {present} of {len(plan.alive)} shapes persisted")
            report.append(f"reopen: revision {reopened.get('revn')} ({expected}); {present} of {len(plan.alive)} shapes "
                          f"persisted; {changes_total} changes, {sent_total / 1024:.0f} KiB sent; {clock() - started:.0f} s")
    except ERRORS as error:
        fail(str(error) if isinstance(error, Refused) else f"{type(error).__name__}: {error}")
    finally:
        print("\n".join(report + notes))
        if result["failed"]:
            print(f"FAIL {result['failed']}")
        problems = remove_teams(api, owned.state, state_path)
        for problem in problems:
            print(f"penpot-persistence-check: not removed: {problem}", file=sys.stderr)
        if problems:
            print("penpot-persistence-check: what it created is still recorded in the state file: make penpot-persistence-cleanup", file=sys.stderr)
        else:
            print("the check's team is deleted, with its project and file")
    return 0 if result["ok"] and not result["failed"] and not problems else 1


def cleanup(url, state_path):
    state = json.loads(Path(state_path).read_text())
    api = sign_in(url)
    known = {t["id"]: str(t.get("name", "")) for t in api.rpc("get-teams", {}, client=CLIENT) or []}
    problems = remove_teams(api, state, state_path, known)
    for problem in problems:
        print(f"penpot-persistence-cleanup: {problem}", file=sys.stderr)
    if problems:
        return 1
    print("removed what the recorded run created")
    return 0


def main(argv):
    try:
        if argv[:1] == ["run"] and len(argv) == 3:
            return run(argv[1], argv[2])
        if argv[:1] == ["cleanup"] and len(argv) == 3:
            return cleanup(argv[1], argv[2])
        if argv == ["plan"]:
            plan = Workload(uuid.uuid4(), uuid.uuid4())
            print(json.dumps({"steps": [(n, len(s), sum(len(c) for c in s)) for n, s in plan.steps], **plan.totals(),
                              "bounds": {"changes": MAX_CHANGES, "request_bytes": MAX_REQUEST_BYTES, "save_bytes": MAX_SAVE_BYTES,
                                         "shapes": MAX_FILE_SHAPES, "seconds": MAX_SECONDS, "pause": PAUSE_SECONDS}}))
            return 0
    except (Refused, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"penpot-persistence-check: {error}", file=sys.stderr)
        return 1
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
