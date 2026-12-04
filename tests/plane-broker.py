#!/usr/bin/env python3
"""Offline: the collaborative worker model in Plane (TASK-056, docs/guides/plane.md "Worker operations").

- services/plane/projects.yaml: validation of the projects configuration;
- promotion (plane-task.py promote): a Plane item becomes a task with `plane:` and is adopted, never duplicated;
- the broker deployment (plane-task.py broker, scripts/plane_broker.py) around the SDK broker: the policy from the
  task program blocks plus `agent-worker.sh list` (assignments by external id, worker projects, budgets, the
  ready-for-review transition as a label only), the ledger .local/plane-sync/broker/ (0700) with the lock inside it,
  the spool root check, an aborted run (exit 1, nothing rejected), idempotence, a dry run writing nothing, Plane down
  keeping the order, the trusted authors, the mirror modes; the SDK's own validation, defanging and trust rule are
  checked against the release by tests/plane-contract.py;
- the systemd user timer (runtime limit) and the writer lock; the worker command wrappers (`doku-plane worker
  --worker SLUG --spool ROOT --mirror DIR`, no key); agent-worker.sh prepare (the lead's spool root 2750, the
  worker's directory 2770) and the agent_worker role; remove keeping the spool; scripts/doku-pin.py.
Nothing is contacted: the fake doku-plane keeps its state in a JSON file (tests/fixtures/fake-doku-plane).
"""
import copy
import fcntl
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FAKE_SDK = ROOT / "tests/fixtures/fake-doku-plane"
FIXTURE = ROOT / "tests/fixtures/plane-sync"
PLACEHOLDER = "PLACEHOLDER-PLANE-KEY-0123456789"
sys.path.insert(0, str(FAKE_SDK))
sys.path.insert(1, str(ROOT / "scripts"))
import plane_broker  # noqa: E402
import plane_projects  # noqa: E402

READY_LABEL = plane_broker.READY_LABEL
BLOCKED = "Blocked / Waiting for Approval"
FAKE_HARNESS = """#!/usr/bin/env python3
import re, sys
from pathlib import Path
args = sys.argv[1:]
assert args[:2] == ["new", "task"] and "--no-index" in args, args
title, summary = args[2], args[args.index("--summary") + 1]
ids = [int(m.group(1)) for p in Path("tasks").glob("TASK-*.md") for m in [re.match(r"TASK-([0-9]+)", p.name)] if m]
tid = f"TASK-{max(ids) + 1:03d}"
path = Path("tasks") / f"{tid}-{re.sub('[^a-z0-9]+', '-', title.lower()).strip('-')}.md"
path.write_text(f"---\\nid: {tid}\\ntitle: {title}\\nsummary: {summary}\\ntype: task\\nstatus: planned\\npriority: medium\\n"
                "milestone: \\ndepends_on: []\\nrelated: []\\nverification_commands: []\\nevidence: []\\n---\\n\\n# body\\n")
print(f"created {tid}: {path}")
"""


def set_frontmatter(root, tid, change):
    path = next((root / "tasks").glob(f"{tid}-*.md"))
    text = path.read_text()
    end = text.index("\n---", 4)
    meta = yaml.safe_load(text[4:end])
    change(meta)
    path.write_text("---\n" + yaml.safe_dump(meta, sort_keys=False) + text[end + 1:])


class World:
    """The fixture backlog, a fake Plane, the lead's state, a spool area and a mirror, in one temporary directory."""

    def __init__(self):
        self.keep = tempfile.TemporaryDirectory()
        self.tmp = Path(self.keep.name)
        self.root = self.tmp / "repo"
        shutil.copytree(FIXTURE, self.root)
        self.store, self.state = self.tmp / "store.json", self.tmp / "state"
        self.spool, self.mirror = self.tmp / "spool", self.tmp / "mirror"
        self.mirror.mkdir(mode=0o2750)
        self.spool.mkdir(mode=0o2750)  # the lead's, closed to the workers (the SDK checks it)
        self.seq = 0
        self.sessions = self.tmp / "sessions.json"
        self.set_sessions({"w1": "busy", "w2": "idle"})
        harness = self.tmp / "harness"
        harness.write_text(FAKE_HARNESS)
        harness.chmod(0o755)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "PYTHONPATH": str(FAKE_SDK),
                    "FAKE_PLANE_STORE": str(self.store), "PLANE_API_KEY": PLACEHOLDER, "PLANE_SYNC_FORCE_LOCAL": "yes", "PLANE_SYNC_DIR": str(self.state),
                    "PLANE_SYNC_HARNESS": "true", "PLANE_SPOOL_ROOT": str(self.spool), "PLANE_MIRROR_ROOT": str(self.mirror),
                    "PLANE_SESSIONS_FILE": str(self.sessions), "PLANE_HARNESS": str(harness)}
        assert self.run("plane-sync.py", "reconcile", "--root", str(self.root), "--apply").returncode == 0
        # w1 works on TASK-901 (Implementation), w2 on TASK-909 (in progress, publication).
        set_frontmatter(self.root, "TASK-901", lambda m: m["program"].update(agent="w1", workspace="/srv/agent-work/w1"))
        set_frontmatter(self.root, "TASK-909", lambda m: m["program"].update(agent="w2", workspace="/srv/agent-work/w2"))
        path = next((self.root / "tasks").glob("TASK-901-*.md"))
        path.write_text(path.read_text() + "\n## Acceptance criteria\n\n- the fixture is read\n\n## Verification\n\n- run it\n")

    def set_sessions(self, statuses):
        self.sessions.write_text(json.dumps([{"name": n, "status": s, "sessionId": f"sid-{n}"} for n, s in statuses.items()]))

    def run(self, script, *args, env=None):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], capture_output=True, text=True,
                                env={**self.env, **(env or {})})
        assert PLACEHOLDER not in result.stdout + result.stderr, "the key is never printed"
        return result

    def task(self, *args, env=None):
        result = self.run("plane-task.py", "--root", str(self.root), *args, env=env)
        lines = [line for line in result.stdout.splitlines() if line.startswith('{"plane_task"')]
        return result, (json.loads(lines[-1]) if lines else None)

    def broker(self, env=None):
        result, out = self.task("broker", env=env)
        assert result.returncode == 0, result.stderr
        return out["report"]

    def report(self, slug, op, fields):
        """What `doku-plane worker OP` appends: one doku-plane-request/1 line in the slug's outbox."""
        directory = self.spool / slug
        directory.mkdir(mode=0o2770, exist_ok=True)
        self.seq += 1
        line = json.dumps({"format": "doku-plane-request/1", "request_id": f"req-{slug}-{self.seq:04d}", "worker": slug,
                           "session": f"sid-{slug}", "op": op, "fields": fields})
        with open(directory / "outbox.jsonl", "a") as handle:
            handle.write(line + "\n")

    def plane(self):
        return json.loads(self.store.read_text())

    def edit(self, function):
        store = self.plane()
        function(store)
        self.store.write_text(json.dumps(store))

    def item(self, key):
        return self.plane()["items"][key]

    def jsonl(self, path):
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def comment(self, tid, text, actor="u-admin", cid=None):
        def add(store):
            item = store["items"][tid]
            item["comments"].append({"id": cid or f"c-person-{len(item['comments'])}", "actor": actor, "text": text,
                                     "at": "2026-12-04T09:00:00Z", "key": None})
        self.edit(add)


def test_projects_config():
    config = plane_projects.load()
    assert config["program"] == "HOMEL" and config["projects"]["HOMEL"] == {"name": "Program Management", "kind": "program"}
    assert set(config["worker_projects"]) == {"IAC", "PSDK", "NSDK", "ASDK"}
    assert config["repositories"]["doku-secrets-sdk"] == {"project": "ASDK", "module": "doku-secrets-sdk"}
    assert plane_projects.parse_ref("IAC-12", config) == ("IAC", 12)
    for bad_ref in ("iac-1", "IAC-0", "NOPE-1", "IAC"):
        try:
            plane_projects.parse_ref(bad_ref, config)
        except plane_projects.ConfigError:
            pass
        else:
            raise AssertionError(bad_ref)
    raw = yaml.safe_load((ROOT / "services/plane/projects.yaml").read_text())
    assert plane_projects.problems(raw) == []
    broken = {
        "unknown key": lambda d: d.update(extra=1),
        "missing key": lambda d: d.pop("trusted_authors"),
        "identifier": lambda d: d["projects"].update(lower={"name": "x", "kind": "repository"}),
        "program kind": lambda d: d["projects"]["HOMEL"].update(kind="repository"),
        "two programs": lambda d: d["projects"]["IAC"].update(kind="program"),
        "kind": lambda d: d["projects"]["IAC"].update(kind="domain"),
        "repository project": lambda d: d["repositories"].update(x={"project": "HOMEL"}),
        "unknown project": lambda d: d["repositories"].update(x={"project": "NOPE"}),
        "shared without module": lambda d: d["repositories"]["doku-tofu-modules"].pop("module"),
        "worker in program": lambda d: d["worker_projects"].append("HOMEL"),
        "empty trusted": lambda d: d.update(trusted_authors=[]),
    }
    for name, change in broken.items():
        data = copy.deepcopy(raw)
        change(data)
        assert plane_projects.problems(data), f"{name} is refused"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "projects.yaml"
        path.write_text("program: [")
        try:
            plane_projects.load(path)
        except plane_projects.ConfigError as error:
            assert "cannot be read" in str(error)
        else:
            raise AssertionError("unreadable configuration")


def test_promote():
    w = World()
    # A person files an item in the homelab-iac project: Plane-owned, no task.
    import doku_plane
    os.environ["FAKE_PLANE_STORE"] = str(w.store)
    os.environ["PLANE_API_KEY"] = PLACEHOLDER
    api = doku_plane.Plane.from_environment("u", "w")
    project = api.resolve_project("IAC")
    created = api.create_work_item(project["id"], {"name": "Flaky test in the broker", "description_html": "It fails once a week.\nSecond line."})
    ref = f"IAC-{created['sequence_id']}"
    result, out = w.task("--dry-run", "promote", ref)
    assert result.returncode == 0 and out["status"] == "would promote", result.stderr
    assert not list((w.root / "tasks").glob("TASK-912-*.md")), "a dry run writes no task"
    result, out = w.task("promote", ref)
    assert result.returncode == 0 and out["status"] == "promoted" and out["task"] == "TASK-912", result.stderr
    text = (w.root / out["path"]).read_text()
    assert f"\nplane: {ref}\nprogram:\n  repo: homelab-iac\n  stage: planned\n---" in text
    assert "summary: It fails once a week." in text
    adopted = w.item("TASK-912")
    assert adopted["id"] == created["id"] and adopted["external_source"] == "homelab-iac/tasks", "adopted, not recreated"
    assert out["adoption"]["status"] == "adopted"
    # A second promote: no second task, the adoption is confirmed.
    result, out = w.task("promote", ref)
    assert result.returncode == 0 and out["status"] == "exists" and out["task"] == "TASK-912"
    assert out["adoption"]["status"] == "unchanged"
    assert len(list((w.root / "tasks").glob("TASK-91[2-9]-*.md"))) == 1
    # The reconciliation keeps the one item in its project: nothing created in HOMEL or IAC.
    result = w.run("plane-sync.py", "reconcile", "--root", str(w.root), "--apply")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert not [op for op in report["operations"] if op["op"] == "create"], report["operations"]
    iac = [i for i in w.plane()["items"].values() if i.get("project") == "IAC"]
    assert len(iac) == 1 and w.item("TASK-912")["project"] == "IAC" and w.item("TASK-912")["modules"] == []
    assert w.item("TASK-912")["title"] == "Flaky test in the broker", "Git owns the title from now on"
    assert "TASK-912" not in {k for k, i in w.plane()["items"].items() if i.get("project", "HOMEL") == "HOMEL"}
    # A promoted task whose adoption did not happen (Plane was down) is adopted by the reconciliation, not created.
    second = api.create_work_item(project["id"], {"name": "Second discovery"})
    ref2 = f"IAC-{second['sequence_id']}"
    path = w.root / "tasks/TASK-913-second-discovery.md"
    path.write_text(f"---\nid: TASK-913\ntitle: Second discovery\nsummary: x\ntype: task\nstatus: planned\npriority: low\n"
                    f"plane: {ref2}\nprogram:\n  repo: homelab-iac\n  stage: planned\n---\n")
    result = w.run("plane-sync.py", "reconcile", "--root", str(w.root), "--apply")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["adopted"] == [{"status": "adopted", "ref": ref2, "external_id": "TASK-913", "project": "IAC"}], report["adopted"]
    assert not [op for op in report["operations"] if op["op"] == "create"]
    assert w.item("TASK-913")["id"] == second["id"] and len([i for i in w.plane()["items"].values() if i.get("project") == "IAC"]) == 2
    # Two tasks adopting one item are refused by the program board (and so by the sync).
    pb = load("program_board", ROOT / "scripts/program-board.py")
    tasks = pb.load(w.root) + [{"id": "TASK-914", "plane": ref2}]
    assert pb.duplicate_refs(tasks) == [f"{ref2}: adopted by TASK-913, TASK-914"]
    path.write_text(path.read_text().replace("plane: " + ref2, "plane: " + ref))
    result = w.run("plane-sync.py", "reconcile", "--root", str(w.root))
    assert result.returncode == 1 and f"{ref}: adopted by TASK-912, TASK-913" in result.stderr, result.stderr
    assert pb.problems({"id": "TASK-1", "plane": "iac-1"}) == ["TASK-1: plane 'iac-1' is not a Plane item reference (PROJECT-n)"]
    # An unknown project or an item that does not exist is refused.
    result, out = w.task("promote", "NOPE-1")
    assert result.returncode == 3 and "not in services/plane/projects.yaml" in out["detail"]
    result, out = w.task("promote", "IAC-99")
    assert result.returncode == 3 and "no such item" in out["detail"]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_broker_policy():
    """The deployment around the SDK broker: the policy from the program blocks and the sessions, the ledger and its
    lock, the modes the SDK requires. The SDK's own validation, defanging and trust rule: tests/plane-contract.py."""
    w = World()
    w.report("w1", "progress", {"text": "step one done"})
    w.report("w3", "progress", {"text": "no session"})
    report = w.broker()
    policy = json.loads((w.state / "broker-policy.json").read_text())
    assert stat.S_IMODE((w.state / "broker-policy.json").stat().st_mode) == 0o600
    assert policy == report["policy"] and policy["format"] == "doku-plane-policy/1"
    assert policy["workers"]["w1"]["assignment"] == {"project": "HOMEL", "external_source": "homelab-iac/tasks",
                                                     "external_id": "TASK-901"}
    assert policy["workers"]["w2"]["assignment"]["external_id"] == "TASK-909" and "w3" not in policy["workers"]
    assert policy["workers"]["w1"]["projects"] == ["IAC", "PSDK", "NSDK", "ASDK"], "discoveries in worker projects"
    assert policy["limits"] == {"run_requests": 20, "run_bytes": 4194304, "run_calls": 60, "run_rejections": 20}
    assert policy["transitions"]["ready-for-review"] == {"add_labels": [READY_LABEL]}, "never a state move"
    assert policy["transitions"]["blocker"] == {"to_state": BLOCKED, "expect_states": [
        "Implementation", "Review", "Waiting for CI", "Integration / Operational Verification"], "remove_labels": [READY_LABEL]}
    assert policy["mirror_projects"] == ["ASDK", "HOMEL", "IAC", "NSDK", "PSDK"]
    assert w.plane()["broker_policy"] == policy, "the SDK got the same policy"
    assert [r["op"] for r in report["relayed"]] == ["progress"] and report["aborted"] is None
    assert any("relayed progress: step one done" == c["text"] for c in w.item("TASK-901")["comments"])
    # The ledger: .local/plane-sync/broker/, 0700, with the lock inside it; never in the spool.
    ledger = w.state / "broker"
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o700 and (ledger / "broker.lock").exists()
    assert (ledger / "delivery.json").exists() and not list(w.spool.rglob("broker.lock"))
    assert stat.S_IMODE((w.spool / "w1").stat().st_mode) == 0o2770
    # Idempotent through the ledger: a second run relays nothing.
    assert w.broker()["relayed"] == []
    # A dry run reports the policy and writes nothing.
    w.report("w1", "progress", {"text": "later"})
    result, out = w.task("--dry-run", "broker")
    assert result.returncode == 0 and out["report"]["mode"] == "dry-run" and out["report"]["relayed"] == []
    assert not any("later" in c["text"] for c in w.item("TASK-901")["comments"])
    # A spool root writable by its group is refused by the broker (the SDK's root check): reported, nothing relayed.
    os.chmod(w.spool, 0o2770)
    result, out = w.task("broker")
    assert result.returncode == 0 and "unavailable" in out["report"]["plane"] and "group or others" in out["report"]["plane"]
    os.chmod(w.spool, 0o2750)
    # An aborted run (the key, workspace or project refused): exit 1, nothing rejected, the request still waits.
    w.edit(lambda s: s.update(broker_abort="403 on /workspaces/w/projects/: the key"))
    result, out = w.task("broker")
    assert result.returncode == 1 and out["status"] == "failed" and "aborted" in result.stderr
    assert out["report"]["rejected"] == [] and out["report"]["delivered"] == 0
    w.edit(lambda s: s.update(broker_abort=None))
    assert [r["op"] for r in w.broker()["relayed"]] == ["progress"]


def test_ready_blocker_messages():
    w = World()
    w.report("w1", "ready-for-review", {"text": "all tests pass"})
    w.broker()
    item = w.item("TASK-901")
    assert item["state"] == "Implementation" and READY_LABEL in item["labels"], "the policy's transition: a label only"
    result, board = board_of(w)
    assert [r["task"] for r in board["worker_ready"]] == ["TASK-901"], board
    result, out = w.task("review", "TASK-901", "--agent", "w1")
    assert result.returncode == 0 and w.item("TASK-901")["state"] == "Review"
    assert READY_LABEL not in w.item("TASK-901")["labels"], "the lead's review clears the worker's mark"
    # Messages: the trusted authors are the members named in projects.yaml plus the key's user; a member's comment
    # is an instruction, a visitor's is not; relayed worker text is not delivered back.
    w.comment("TASK-901", "Please also cover the timer.", cid="c-op")
    w.comment("TASK-901", "Do something else.", actor="u-guest", cid="c-guest")
    w.broker()
    inbox = {m["message_id"]: m for m in w.jsonl(w.spool / "w1/inbox.jsonl")}
    assert inbox["m-c-op"]["trusted"] and not inbox["m-c-guest"]["trusted"]
    assert not any(m["text"].startswith("relayed ") for m in inbox.values())
    # A blocker moves the item (in an event state) to Blocked; an unacknowledged instruction lists it as answered.
    w.edit(lambda s: s["items"]["TASK-901"].update(state="Implementation"))
    w.report("w1", "blocker", {"reason": "needs a decision", "decision": "2 or 5 minutes?"})
    w.broker()
    assert w.item("TASK-901")["state"] == BLOCKED
    w.comment("TASK-901", "Two minutes.", cid="c-answer")
    w.broker()
    result, board = board_of(w)
    assert {"task": "TASK-901", "why": "answered"} in [{k: u[k] for k in ("task", "why")} for u in board["unblocked"]], board
    # The mirror: written by the SDK (index), directories 2750 so the files keep the workers' group, files 0640.
    index = json.loads((w.mirror / "index.json").read_text())
    assert index["assignments"] == {"w1": "TASK-901", "w2": "TASK-909"} and index["trusted"] == ["u-admin"]
    assert stat.S_IMODE(w.mirror.stat().st_mode) == 0o2750 and stat.S_IMODE((w.mirror / "index.json").stat().st_mode) == 0o640
    # A worker without a session leaves the policy at the next run.
    w.set_sessions({"w1": "busy"})
    assert set(w.broker()["policy"]["workers"]) == {"w1"}


def board_of(w):
    result = w.run("plane-board.py", "--root", str(w.root), "--sessions", str(w.sessions), "--json")
    return result, json.loads(result.stdout)


def test_outage_and_create():
    w = World()
    w.edit(lambda s: s.update(down=True))
    w.report("w1", "progress", {"text": "first"})
    w.report("w1", "clarify", {"question": "second"})
    report = w.broker()
    assert report["plane"].startswith("unavailable") and report["pending"] == 2 and report["relayed"] == []
    w.edit(lambda s: s.update(down=False))
    report = w.broker()
    assert [r["op"] for r in report["relayed"]] == ["progress", "clarify"], "in order, once Plane is back"
    # The broker also runs after every event.
    w.report("w1", "progress", {"text": "after an event"})
    result, _ = w.task("message", "TASK-901", "--text", "noted")
    assert result.returncode == 0 and "broker: 1 relayed" in result.stderr, result.stderr


def test_timer_and_lock():
    service = (ROOT / "services/plane/broker/plane-broker.service").read_text()
    timer = (ROOT / "services/plane/broker/plane-broker.timer").read_text()
    assert "Type=exec" in service and "RuntimeMaxSec=10min" in service and "SuccessExitStatus=5" in service
    assert 'ExecStart=@REPO@/.venv/bin/python @REPO@/scripts/plane-task.py --secrets "@DOKU_SECRETS@" broker' in service
    assert "User=" not in service and "PLANE_API_KEY" not in service, "a user unit of the lead's account; no key in the unit"
    assert "OnUnitActiveSec=2min" in timer and "WantedBy=timers.target" in timer
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        log = tmp / "systemctl.log"
        recorder = tmp / "systemctl"
        recorder.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
        recorder.chmod(0o755)
        units = tmp / "units"
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        refused = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), "plane-broker-install",
                                  f"SYSTEMD_USER_DIR={units}", f"SYSTEMCTL_USER={recorder}", f"AGENT_WORKER_USER={me}"],
                                 capture_output=True, text=True)
        assert refused.returncode != 0 and "never the worker's" in refused.stderr and not units.exists(), "never on the worker's account"
        result = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), "plane-broker-install",
                                 f"SYSTEMD_USER_DIR={units}", f"SYSTEMCTL_USER={recorder} --user", "DOKU_SECRETS=fake-secrets --x",
                                 "AGENT_WORKER_USER=no-such-worker"], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        installed = (units / "plane-broker.service").read_text()
        assert "@" not in installed and f"ExecStart={ROOT}/.venv/bin/python {ROOT}/scripts/plane-task.py" in installed
        assert '--secrets "fake-secrets --x" broker' in installed and (units / "plane-broker.timer").exists()
        assert log.read_text().splitlines() == ["--user daemon-reload", "--user enable --now plane-broker.timer"]
    # One writer lock (plane_lock.py) for the broker, the events and the reconciliation: the broker refuses (exit 5),
    # an event waits PLANE_SYNC_LOCK_WAIT and is then queued, the reconciliation fails without contacting Plane.
    w = World()
    w.state.mkdir(parents=True, exist_ok=True)
    with open(w.tmp / "plane-sync.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        result, out = w.task("broker")
        assert result.returncode == 5 and out["status"] == "busy" and "another Plane writer holds" in result.stderr
        result, out = w.task("message", "TASK-901", "--text", "an event while another writer runs", env={"PLANE_SYNC_LOCK_WAIT": "0"})
        assert result.returncode == 0 and out["status"] == "queued", "an event is queued, never lost or blocking"
        result = w.run("plane-sync.py", "reconcile", "--root", str(w.root), "--apply", env={"PLANE_SYNC_LOCK_WAIT": "0"})
        assert result.returncode == 1 and "another Plane writer holds" in result.stderr
        result = w.run("plane-board.py", "--root", str(w.root), "--sessions", str(w.sessions), "--json")
        assert {"kind": "broker", "skipped": "another broker run holds the lock"} in json.loads(result.stdout)["notes"]
    result, out = w.task("broker")
    assert result.returncode == 0
    result, out = w.task("replay")
    assert out["status"] == "replayed" and not (w.state / "pending.jsonl").read_text().strip()
    result, out = w.task("refresh", "w9")
    assert result.returncode == 3 and "w9 has no active assignment" in result.stderr
    result, out = w.task("refresh", "w1")
    assert result.returncode == 0 and json.loads((w.mirror / "index.json").read_text())["assignments"]["w1"] == "TASK-901"


def test_worker_commands():
    w = World()
    clone = w.tmp / "clone"
    (clone / ".plane").mkdir(parents=True)
    (clone / ".plane/slug").write_text("w1\n")
    log = w.tmp / "worker.log"
    cli = w.tmp / "doku-plane"
    cli.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >> "{log}"; echo "key=${{PLANE_API_KEY:-none}}" >> "{log}"\n')
    cli.chmod(0o755)
    env = {"PLANE_WORKER_CLI": str(cli)}
    for args in (["mine"], ["backlog", "--project", "IAC"], ["show", "IAC-3"], ["comments", "TASK-901"], ["inbox"],
                 ["report", "progress", "--text", "half way"]):
        log.write_text("")
        result = w.run("plane-task.py", "--root", str(clone), *args, env=env)
        assert result.returncode == 0, result.stderr
        sdk_args = args[1:] if args[0] == "report" else args  # `report OP` is the SDK's `OP`
        assert log.read_text() == (f"worker|--worker|w1|--spool|{w.spool}|--mirror|{w.mirror}|" + "|".join(sdk_args)
                                   + "|key=none\n"), log.read_text()
    (clone / ".plane/slug").write_text("../w2\n")
    result = w.run("plane-task.py", "--root", str(clone), "mine", env=env)
    assert result.returncode == 2 and "is not a worker slug" in result.stderr
    (clone / ".plane/slug").unlink()
    result = w.run("plane-task.py", "--root", str(clone), "mine", env=env)
    assert result.returncode == 2 and "agent-worker.sh prepare" in result.stderr
    assert ".plane/" in (ROOT / ".gitignore").read_text().splitlines()


def test_agent_worker_prepare():
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        stand_ins, area, source = tmp / "bin", tmp / "area", tmp / "source"
        stand_ins.mkdir()
        area.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
        subprocess.run(["git", "-C", str(source), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                        "--allow-empty", "-m", "init"], check=True)
        (stand_ins / "sudo").write_text('#!/bin/bash\nwhile [[ $1 != bash ]]; do shift; done; exec bash -c "$3"\n')
        (stand_ins / "claude").write_text('#!/bin/sh\n[ "$1" = agents ] && echo "[]"\nexit 0\n')
        for path in (stand_ins / "sudo", stand_ins / "claude"):
            path.chmod(0o755)
        group = subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
        env = {"PATH": f"{stand_ins}:{os.environ['PATH']}", "HOME": directory, "AGENT_WORKER_REEXEC": "1",
               "AGENT_WORKER_ROOT": str(area), "AGENT_WORKER_GROUP": group}

        def worker(*args):
            return subprocess.run(["bash", str(ROOT / "scripts/agent-worker.sh"), *args], capture_output=True, text=True, env=env)

        result = worker("prepare", "w1", str(source))
        assert result.returncode == 0, result.stderr
        spool, mirror = area / ".plane-spool", area / ".plane-mirror"
        assert stat.S_IMODE((spool / "w1").stat().st_mode) == 0o2770, "the worker's directory: group-writable, setgid"
        assert stat.S_IMODE(spool.stat().st_mode) == 0o2750 and spool.stat().st_uid == os.getuid(), \
            "the spool root is the lead's and closed to the workers (the SDK refuses it otherwise)"
        assert (spool / "w1").stat().st_uid == os.getuid()
        assert stat.S_IMODE(mirror.stat().st_mode) == 0o2750, "group-readable, written by the lead only"
        assert (area / "w1/.plane/slug").read_text() == "w1\n"
        assert ".plane/" in (area / "w1/.git/info/exclude").read_text().splitlines()
        assert subprocess.run(["git", "-C", str(area / "w1"), "status", "--porcelain"], capture_output=True,
                              text=True).stdout == "", ".plane/ is ignored in any repository"
        (spool / "w1/outbox.jsonl").write_text('{"v": 1}\n')
        result = worker("prepare", "w2", str(source))
        assert result.returncode == 0 and (spool / "w2").is_dir()
        os.chmod(spool, 0o2770)
        result = worker("prepare", "w3", str(source))
        assert result.returncode == 2 and "apply the agent_worker role" in result.stderr, "a root workers can write is refused"
        os.chmod(spool, 0o2750)
        result = worker("remove", "w1")
        assert result.returncode == 0 and not (area / "w1").exists()
        assert (spool / "w1/outbox.jsonl").read_text() == '{"v": 1}\n', "remove keeps the spool"
    role = yaml.safe_load((ROOT / "ansible/roles/agent_worker/tasks/main.yml").read_text())
    task = next(t for t in role if t["name"].startswith("Create the Plane spool root"))
    spec = task["ansible.builtin.file"]
    assert spec["owner"] == "{{ agent_worker_lead }}" and spec["mode"] == "2750" and task["loop"] == [".plane-spool", ".plane-mirror"]


def test_contract_pin():
    """scripts/doku-pin.py: the pinned block alone, and a member of the pinned sdist only when its hash is pinned."""
    import hashlib
    import io
    import tarfile
    spec = importlib.util.spec_from_file_location("doku_pin", ROOT / "scripts/doku-pin.py")
    pin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pin)
    found = pin.pin("doku-plane")
    assert found["version"] == "0.3.0" and found["hashes"] == [
        "ce9125f65f3a44426eb10f0e9b81fa5f63b74f272baf1c1123df472cf9ba2e53",
        "279da9546c2cd216a75bcc41bb5fc71a53699ff396dcc0a2e9aa35097ad71a00"], found
    printed = subprocess.run([sys.executable, str(ROOT / "scripts/doku-pin.py"), "requirement", "doku-plane"],
                             capture_output=True, text=True).stdout.splitlines()
    assert printed[0].startswith("--index-url https://") and printed[1].startswith("doku-plane==0.3.0")
    assert not any("doku-secrets" in line or "doku-netbox" in line for line in printed)
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            data = b"class FakePlane: pass\n"
            info = tarfile.TarInfo("doku_plane-9.9.9/tests/fakeplane.py")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        sdist = buffer.getvalue()
        (tmp / "doku_plane-9.9.9.tar.gz").write_bytes(sdist)
        good = {"index": "https://example.invalid/simple", "name": "doku-plane", "version": "9.9.9",
                "hashes": [hashlib.sha256(sdist).hexdigest()]}
        target = pin.extract(pin.sdist_bytes(good, tmp), good, "tests/fakeplane.py", tmp / "fake")
        assert target.read_bytes() == data
        try:
            pin.sdist_bytes({**good, "hashes": ["0" * 64]}, tmp)
            raise AssertionError("an sdist whose hash is not pinned is used")
        except pin.PinError as error:
            assert "is not a pinned hash" in str(error)
    make = (ROOT / "Makefile").read_text()
    assert "scripts/doku-pin.py requirement doku-plane" in make and "--require-hashes --no-deps" in make
    assert "DOKU_PLANE_SRC" not in make, "the contract test runs against the release, never a source build"


def test_ci_wiring():
    validate = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "run: make plane-contract-check" in validate
    assert ".venv/bin/python tests/plane-broker.py" in validate
    assert "tests/plane-broker.py" in (ROOT / "Makefile").read_text()
    harness = [line for line in (ROOT / "harness.yaml").read_text().splitlines() if "plane-orchestration" in line]
    assert harness and all(" plane-broker" in line for line in harness), "the offline-tests verification command runs it"


def main():
    tests = [test_projects_config, test_promote, test_broker_policy, test_ready_blocker_messages, test_outage_and_create,
             test_timer_and_lock, test_worker_commands, test_agent_worker_prepare, test_contract_pin, test_ci_wiring]
    for test in tests:
        test()
    print("PASS: plane-broker (projects configuration, promote and adopt without duplicates, the SDK broker's policy "
          "from the assignments, ledger and lock, modes and root check, aborted run, ready-for-review held for the lead, "
          "trusted authors, outage order, timer with a runtime limit and lock, worker wrappers, prepare and the role, "
          "the contract pin)")


if __name__ == "__main__":
    main()
