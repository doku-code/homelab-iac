#!/usr/bin/env python3
"""Offline: Plane as the operational interface (TASK-056) against the fake doku-plane 0.2.0 SDK.

- the adapter (scripts/plane_api.py): version floor, error classification, no key means unreachable;
- reconciliation under both ownerships: git restores state and priority, plane keeps people's planning states and
  priorities, reports an event state a person set, reverts an unbacked Done with a comment, refuses with an unclean
  harness check; retired stage: labels are reported, never removed;
- events (scripts/plane-task.py): compare-and-set conflicts, idempotency by event key, queue and in-order replay,
  secret-store failure, refusal of an unbacked done;
- the board (scripts/plane-board.py): every drift kind against a fake `agent-worker.sh list`, exit codes 0 and 3;
- agent-worker.sh --task: assign and release, never failing the worker command;
- the Windmill script and schedule: committed disabled, concurrency 1, bounded retries, key from the workspace
  variable only, job failure on error; windmill-admin publishes schedules without deleting.
Nothing is contacted: the fake SDK keeps its state in a JSON file (tests/fixtures/fake-doku-plane/README.md).
"""
import importlib.util
import json
import re as ps_re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
FAKE_SDK = ROOT / "tests/fixtures/fake-doku-plane"
FIXTURE = ROOT / "tests/fixtures/plane-sync"
PLACEHOLDER = "PLACEHOLDER-PLANE-KEY-0123456789"
sys.path.insert(0, str(FAKE_SDK))
sys.path.insert(1, str(ROOT / "scripts"))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ps = load("plane_sync", ROOT / "scripts/plane-sync.py")
import plane_api  # noqa: E402


class World:
    """A copy of the fixture backlog, a fake Plane and the lead's state directory, in one temporary directory."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.root = tmp / "repo"
        shutil.copytree(FIXTURE, self.root)
        self.store = tmp / "store.json"
        self.state = tmp / "state"
        # The relay (test-only override: plane_broker's place is fixed) does not exist here: events run no broker.
        self.env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "PYTHONPATH": f"{ROOT / 'tests/fixtures/relay-override'}:{FAKE_SDK}",
                    "FAKE_PLANE_STORE": str(self.store), "PLANE_API_KEY": PLACEHOLDER, "PLANE_SYNC_LOCAL": "1", "PLANE_SYNC_DIR": str(self.state),
                    "PLANE_SYNC_HARNESS": "true", "TEST_PLANE_RELAY_ROOT": str(tmp / "relay"),
                    "PLANE_BROKER_METRICS_URL": "off"}

    def run(self, script, *args, env=None):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], capture_output=True, text=True,
                                env={**self.env, **(env or {})})
        assert PLACEHOLDER not in result.stdout + result.stderr, "the key is never printed"
        return result

    def sync(self, *args, env=None):
        result = self.run("plane-sync.py", "reconcile", "--root", str(self.root), *args, env=env)
        return result, (json.loads(result.stdout) if result.stdout.strip() else None)

    def event(self, *args, env=None):
        result = self.run("plane-task.py", "--root", str(self.root), *args, env=env)
        lines = [line for line in result.stdout.splitlines() if line.startswith('{"plane_task"')]
        return result, (json.loads(lines[-1]) if lines else None)

    def board(self, sessions, *args, env=None):
        path = self.tmp / "sessions.json"
        path.write_text(json.dumps(sessions))
        result = self.run("plane-board.py", "--root", str(self.root), "--sessions", str(path), "--json", *args, env=env)
        return result, (json.loads(result.stdout) if result.stdout.strip().startswith("{") else None)

    def plane(self):
        return json.loads(self.store.read_text())

    def edit(self, function):
        """A person (or an outage) changes Plane."""
        store = self.plane()
        function(store)
        self.store.write_text(json.dumps(store))

    def item(self, tid):
        return self.plane()["items"][tid]

    def queue(self, name="pending.jsonl"):
        path = self.state / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def world():
    directory = tempfile.TemporaryDirectory()
    w = World(Path(directory.name))
    w.keep = directory  # removed with the object
    result, _ = w.sync("--apply")
    assert result.returncode == 0, result.stderr
    return w


def test_adapter():
    sdk = plane_api.sdk()
    assert sdk.__version__ == "0.3.0" and "fake-doku-plane" in sdk.__file__, "the tests run against the fake SDK"
    with mock.patch.object(sdk, "__version__", "0.2.0"):
        try:
            plane_api.sdk()
        except plane_api.PlaneFailure as error:
            assert "0.3.0 or newer is required (installed 0.2.0)" in str(error)
        else:
            raise AssertionError("0.2.0 is refused")
    error = sdk.PlaneError
    for transient in (error("x", method="GET", status=None), error("x", method="GET", status=503),
                      error("x", method="POST", status=429), ConnectionRefusedError()):
        assert isinstance(plane_api.classify(transient), plane_api.Unreachable), transient
    for permanent in (error("x", method="GET", status=400), error("x", method="GET", status=404),
                      error("no project 'X' in workspace 'w'")):  # a local refusal: no method, no status
        assert isinstance(plane_api.classify(permanent), plane_api.PlaneFailure), permanent
    with mock.patch.dict(os.environ, {"PLANE_API_KEY": ""}):
        try:
            plane_api.connect(ps.PLANE_URL, ps.PLANE_WORKSPACE, ps.PLANE_PROJECT)
        except plane_api.Unreachable as failure:
            assert "PLANE_API_KEY" in str(failure)
        else:
            raise AssertionError("no key is unreachable, not a crash")
    # Only the adapter imports the SDK.
    for script in ("plane-sync.py", "plane-board.py", "plane-task.py"):
        text = (ROOT / "scripts" / script).read_text()
        assert "import doku_plane" not in text and "from doku_plane" not in text, script


def test_reconcile():
    w = world()
    plane = w.plane()
    assert [s["name"] for s in plane["states"]][:5] == ["Backlog", "Ready", "Implementation", "Done", "Cancelled"], "renamed in place"
    assert len(plane["states"]) == 9
    assert set(plane["modules"]) == {"M017 Engineering infrastructure", "M018 Automation SDK foundation", "M019 First operational workflow"}
    assert w.item("TASK-901")["modules"] == ["M017 Engineering infrastructure", "M018 Automation SDK foundation"]
    assert "workstream/Automation SDK" in w.item("TASK-901")["labels"]
    # The owned label group exists with the children the items use (the SDK owns a group's label only via its parent).
    parents = w.plane()["label_parents"]
    assert parents["workstream"] is None and parents["workstream/Automation SDK"] == "workstream", parents
    # A setup write Plane refuses fails an applied run (exit 1) and is reported under failed (op setup:...).
    w.edit(lambda s: s.update(setup_fail=True) or s["label_parents"].update({"workstream/Automation SDK": None}))
    result, report = w.sync("--apply")
    assert result.returncode == 1 and {f["op"] for f in report["failed"]} == {"setup:update_label"}, report["failed"]
    w.edit(lambda s: s.update(setup_fail=False))
    result, report = w.sync("--apply")
    assert result.returncode == 0 and report["failed"] == [], result.stderr

    # People work in Plane: a priority, a planning state, an event state, a Done Git does not back, a label and a
    # module of their own, and a leftover stage: label.
    def people(store):
        items = store["items"]
        items["TASK-907"].update(priority="urgent", state="Backlog")
        items["TASK-905"]["state"] = "Implementation"
        items["TASK-904"]["state"] = "Done"
        items["TASK-901"]["labels"] += ["needs-coffee", "stage:implementation"]
        items["TASK-901"]["modules"] += ["Someone's module"]
    w.edit(people)

    # git (today): Git restores state and priority on every apply; other labels and modules are kept.
    result, report = w.sync()
    assert result.returncode == 0, result.stderr
    updates = {op["external_id"]: op["fields"] for op in report["operations"] if op["op"] == "update"}
    assert updates["TASK-907"] == {"priority": "medium", "state": "Ready"}
    assert updates["TASK-905"] == {"state": "Backlog"} and updates["TASK-904"] == {"state": "Ready"}
    assert "TASK-901" not in updates, "labels and modules outside the owned namespaces are never touched"
    assert report["stale_labels"] == [{"external_id": "TASK-901", "label": "stage:implementation"}]
    assert report["mode"] == "dry-run" and w.item("TASK-907")["priority"] == "urgent", "a dry run writes nothing"

    # plane: priority is Plane's, people's planning states stay, an event state set by a person is drift (not
    # reverted: a person may be doing the work), an unbacked Done is reverted with a comment.
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0, result.stderr
    kinds = {(d["kind"], d["external_id"]) for d in report["drift"]}
    assert kinds == {("event_state", "TASK-905"), ("unbacked_done", "TASK-904"), ("people_state", "TASK-907")}, kinds
    assert w.item("TASK-907")["priority"] == "urgent" and w.item("TASK-907")["state"] == "Backlog"
    assert w.item("TASK-905")["state"] == "Implementation"
    assert w.item("TASK-904")["state"] == "Ready" and "Done reverted" in w.item("TASK-904")["comments"][-1]["text"]
    # Provenance (doku-plane 0.3.0, sync-state comments): the sync wrote TASK-904's Ready under the guard, so a new
    # planning state Git derives reaches Plane (no drift); once a person changes it, it is theirs (people_state).
    path = next((w.root / "tasks").glob("TASK-904-*.md"))
    path.write_text(path.read_text().replace("  stage: planned\n", "  stage: planned\n  blockers:\n  - operator decision\n"))
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0 and w.item("TASK-904")["state"] == "Blocked / Waiting for Approval", result.stderr
    assert not any(d["external_id"] == "TASK-904" for d in report["drift"]), report["drift"]
    w.edit(lambda s: s["items"]["TASK-904"].update(state="Backlog"))
    path.write_text(path.read_text().replace("  blockers:\n  - operator decision\n", ""))
    result, report = w.sync("--ownership", "plane", "--apply")
    assert w.item("TASK-904")["state"] == "Backlog" and ("people_state", "TASK-904") in {(d["kind"], d["external_id"]) for d in report["drift"]}
    assert "stage:implementation" in w.item("TASK-901")["labels"], "stale labels are reported, the lead removes them"
    # A backed Done stays; an unclean harness check refuses the guarded run before anything is contacted.
    w.edit(lambda s: s["items"]["TASK-902"].update(state="Done"))
    calls = len(w.plane()["calls"])
    result, report = w.sync("--ownership", "plane", "--apply", env={"PLANE_SYNC_HARNESS": "false"})
    assert result.returncode == 1 and report is None and "Done cannot be judged" in result.stderr
    assert len(w.plane()["calls"]) == calls, "nothing contacted"
    result, report = w.sync("--ownership", "plane")
    assert w.item("TASK-902")["state"] == "Done" and not any(d["kind"] == "unbacked_done" for d in report["drift"])
    # git ownership keeps running with an unclean harness check (today's behaviour does not judge Done).
    result, _ = w.sync(env={"PLANE_SYNC_HARNESS": "false"})
    assert result.returncode == 0, result.stderr
    # A write Plane refuses, or one not made because the item changed meanwhile, fails the run (exit 1, so the
    # Windmill job fails and alerts) and is in the report under the SDK's names (failed, conflicts).
    w.edit(lambda s: s["items"]["TASK-907"].update(priority="low") or s.update(apply_trouble={"TASK-907": "failed"}))
    result, report = w.sync("--apply")
    assert result.returncode == 1 and [f["external_id"] for f in report["failed"]] == ["TASK-907"], result.stderr
    assert "1 failed" in result.stderr and w.item("TASK-907")["priority"] == "low"
    w.edit(lambda s: s.update(apply_trouble={"TASK-907": "conflict"}))
    result, report = w.sync("--apply")
    assert result.returncode == 1 and report["failed"] == [] and [c["external_id"] for c in report["conflicts"]] == ["TASK-907"]
    result, report = w.sync()
    assert result.returncode == 0, "a dry run plans; the conflict is found only while writing"
    w.edit(lambda s: s.update(apply_trouble={}))
    result, report = w.sync("--apply")
    assert result.returncode == 0 and w.item("TASK-907")["priority"] == "medium", "the next run retries"
    # Run directly (not through Make), an apply asks Windmill too: without WINDMILL_TOKEN it cannot tell and refuses.
    calls = len(w.plane()["calls"])
    result, report = w.sync("--apply", env={"PLANE_SYNC_LOCAL": ""})
    assert result.returncode == 1 and "no WINDMILL_TOKEN" in result.stderr and len(w.plane()["calls"]) == calls
    # Plane down: the run fails visibly.
    w.edit(lambda s: s.update(down=True))
    result, report = w.sync("--apply")
    assert result.returncode == 1 and "unreachable" in result.stderr and report is None
    result, _ = w.sync("--ownership", "both")
    assert result.returncode == 2


def test_events():
    w = world()
    # assign: Ready to Implementation with the agent label; a repeat is unchanged; another agent conflicts.
    result, out = w.event("assign", "TASK-907", "--agent", "task-907-w", "--branch", "task/task-907-w")
    assert result.returncode == 0 and out["status"] == "applied", result.stderr
    assert w.item("TASK-907")["state"] == "Implementation" and "agent:task-907-w" in w.item("TASK-907")["labels"]
    assert "Assigned to agent `task-907-w` (repository homelab-iac, branch `task/task-907-w`)" in w.item("TASK-907")["comments"][-1]["text"]
    comments = len(w.item("TASK-907")["comments"])
    result, out = w.event("assign", "TASK-907", "--agent", "task-907-w")
    assert result.returncode == 0 and out["status"] == "unchanged" and len(w.item("TASK-907")["comments"]) == comments
    result, out = w.event("assign", "TASK-907", "--agent", "someone-else")
    assert result.returncode == 4 and out["status"] == "conflict" and "CONFLICT" in result.stderr
    assert "agent:someone-else" not in w.item("TASK-907")["labels"], "a conflict writes nothing: no work runs twice"
    result, out = w.event("assign", "TASK-911", "--agent", "x")
    assert result.returncode == 4 and w.item("TASK-911")["state"] == "Backlog", "only Ready or Blocked is assignable"
    # Exclusive: a Ready item that already carries an agent: label (a person's, or a stale one) is held.
    w.edit(lambda s: s["items"]["TASK-904"]["labels"].append("agent:held-elsewhere"))
    result, out = w.event("assign", "TASK-904", "--agent", "second")
    assert result.returncode == 4 and out["status"] == "conflict" and "agent:held-elsewhere" in out["detail"]
    assert w.item("TASK-904")["state"] == "Ready" and "agent:second" not in w.item("TASK-904")["labels"]
    w.edit(lambda s: s["items"]["TASK-904"]["labels"].remove("agent:held-elsewhere"))

    # Idempotent by event key: the same key twice is applied once, even if the state moved since.
    result, out = w.event("--event-key", "TASK-907/review/abc123", "review", "TASK-907", "--agent", "task-907-w")
    assert out["status"] == "applied" and w.item("TASK-907")["state"] == "Review"
    w.edit(lambda s: s["items"]["TASK-907"].update(state="Implementation"))
    result, out = w.event("--event-key", "TASK-907/review/abc123", "review", "TASK-907", "--agent", "task-907-w")
    assert out["status"] == "unchanged" and [c["key"] for c in w.item("TASK-907")["comments"]].count("TASK-907/review/abc123") == 1
    w.edit(lambda s: s["items"]["TASK-907"].update(state="Review"))

    # Compare-and-set: a person edits between the read and the write: conflict, nothing written.
    w.edit(lambda s: s["race"].append("TASK-907"))
    before = w.item("TASK-907")
    result, out = w.event("ci", "TASK-907", "--pr", "homelab-iac#9", "--sha", "abc1234")
    assert result.returncode == 4 and out["status"] == "conflict" and "updated_at moved" in out["detail"]
    assert w.item("TASK-907")["state"] == before["state"] and w.item("TASK-907")["comments"] == before["comments"]
    result, out = w.event("ci", "TASK-907", "--pr", "homelab-iac#9", "--sha", "abc1234")
    assert out["status"] == "applied" and w.item("TASK-907")["state"] == "Waiting for CI"
    result, out = w.event("integrate", "TASK-907", "--evidence", "published 0.2.0")
    assert out["status"] == "applied" and w.item("TASK-907")["state"] == "Integration / Operational Verification"

    # release from an event state: the label goes, the state follows Git when Git derives a planning state
    # (TASK-907 is planned and free in Git: Ready).
    result, out = w.event("release", "TASK-907", "--agent", "task-907-w")
    assert out["status"] == "applied" and w.item("TASK-907")["state"] == "Ready"
    assert not any(lb.startswith("agent:") for lb in w.item("TASK-907")["labels"])
    assert "The state follows Git: Ready (was Integration / Operational Verification)" in w.item("TASK-907")["comments"][-1]["text"]
    # release after a person cancelled, or after Done: only the label goes, the state stays.
    for final in ("Cancelled", "Done"):
        w.event("assign", "TASK-904", "--agent", "w4")
        w.edit(lambda s, final=final: s["items"]["TASK-904"].update(state=final))
        result, out = w.event("release", "TASK-904", "--agent", "w4")
        assert result.returncode == 0 and out["status"] == "applied", (final, result.stderr)
        assert w.item("TASK-904")["state"] == final and "agent:w4" not in w.item("TASK-904")["labels"], final
        w.edit(lambda s: s["items"]["TASK-904"].update(state="Ready"))
    # release never overwrites a planning state a person chose (Backlog stays, though Git derives Ready).
    w.event("assign", "TASK-904", "--agent", "w4")
    w.edit(lambda s: s["items"]["TASK-904"].update(state="Backlog"))
    result, out = w.event("release", "TASK-904", "--agent", "w4")
    assert out["status"] == "applied" and w.item("TASK-904")["state"] == "Backlog" and "agent:w4" not in w.item("TASK-904")["labels"]
    # release never targets Done: TASK-902 is completed in Git; from Review only the label goes.
    w.edit(lambda s: s["items"]["TASK-902"].update(state="Review") or s["items"]["TASK-902"]["labels"].append("agent:w2"))
    result, out = w.event("release", "TASK-902", "--agent", "w2")
    assert out["status"] == "applied" and w.item("TASK-902")["state"] == "Review" and "agent:w2" not in w.item("TASK-902")["labels"]
    # The state moves between the read and the write (the guard is the event state read): only the label goes.
    w.edit(lambda s: s["items"]["TASK-904"].update(state="Implementation") or s["items"]["TASK-904"]["labels"].append("agent:w5"))
    w.edit(lambda s: s["race"].append("TASK-904"))
    result, out = w.event("release", "TASK-904", "--agent", "w5")
    assert out["status"] == "applied" and "agent:w5" not in w.item("TASK-904")["labels"], result.stderr
    w.edit(lambda s: s["items"]["TASK-904"].update(state="Ready"))

    # blocked without --agent removes every agent label and frees the slot.
    w.edit(lambda s: s["items"]["TASK-901"]["labels"].extend(["agent:a1", "agent:a2"]))
    result, out = w.event("blocked", "TASK-901", "--reason", "needs a token", "--waiting-on", "operator")
    assert out["status"] == "applied" and w.item("TASK-901")["state"] == "Blocked / Waiting for Approval"
    assert not any(lb.startswith("agent:") for lb in w.item("TASK-901")["labels"])
    assert "Waiting on operator" in w.item("TASK-901")["comments"][-1]["text"]

    # done: refused unless Git backs it; a refusal is never queued.
    result, out = w.event("done", "TASK-901")
    assert result.returncode == 3 and out["status"] == "refused" and "not completed" in out["detail"]
    result, out = w.event("done", "TASK-902", env={"PLANE_SYNC_HARNESS": "false"})
    assert result.returncode == 3 and "harness check is not clean" in out["detail"] and w.queue() == []
    w.edit(lambda s: s["items"]["TASK-902"].update(state="Integration / Operational Verification"))
    result, out = w.event("done", "TASK-902")
    assert out["status"] == "applied" and w.item("TASK-902")["state"] == "Done"
    assert w.item("TASK-902")["comments"][-1]["text"].startswith("Done: TASK-902 is completed in Git")
    # Unknown tasks and tasks without a program block are refused; a bad slug is a usage error.
    result, out = w.event("review", "TASK-800", "--agent", "x")
    assert result.returncode == 3 and "no program block" in out["detail"]
    result, out = w.event("review", "TASK-404", "--agent", "x")
    assert result.returncode == 3
    (next((w.root / "tasks").glob("TASK-906-*.md"))).write_text((next((w.root / "tasks").glob("TASK-906-*.md"))).read_text()
                                                               .replace("stage: implementation", "stage: done"))
    result, out = w.event("release", "TASK-906", "--agent", "x")
    assert result.returncode == 3 and "contradicts program.stage done" in out["detail"], "a contradiction is refused, no traceback"
    result, _ = w.event("review", "TASK-901", "--agent", "Bad Slug")
    assert result.returncode != 0
    # PLANE_TASK_SPEC is the secret-store child's input only: without PLANE_TASK_CHILD it is ignored, and in the
    # child the done gate is checked again (an unbacked Done is refused whatever the spec says).
    forged = json.dumps({"task": "TASK-901", "event": "done", "event_key": "forged", "to_state": "Done", "expect_states": None,
                         "add_labels": [], "remove_labels": [], "remove_label_prefix": None, "release": False, "comment": "x"})
    for child in ("", "1"):
        result, out = w.event("done", "TASK-901", env={"PLANE_TASK_SPEC": forged, "PLANE_TASK_CHILD": child})
        assert result.returncode == 3 and "not completed" in out["detail"] and w.item("TASK-901")["state"] != "Done", child
    result, out = w.event("review", "TASK-907", "--agent", "x", env={"PLANE_TASK_SPEC": forged, "PLANE_TASK_CHILD": "1"})
    assert result.returncode == 2 and "does not match" in result.stderr
    # A dry run reads and checks, writes nothing.
    before = w.item("TASK-907")
    result, out = w.event("--dry-run", "blocked", "TASK-907", "--reason", "x")
    assert result.returncode == 0 and out["status"] == "applied" and w.item("TASK-907") == before


def test_queue():
    w = world()
    w.edit(lambda s: s.update(down=True))
    result, out = w.event("assign", "TASK-907", "--agent", "w7")
    assert result.returncode == 0 and out["status"] == "queued" and "queued" in result.stderr
    result, out = w.event("assign", "TASK-904", "--agent", "w4")
    assert out["status"] == "queued" and [e["task"] for e in w.queue()] == ["TASK-907", "TASK-904"]
    assert w.queue()[0]["expect_states"] == ["Ready", "Blocked / Waiting for Approval"], "the compare-and-set travels with the event"
    w.event("--dry-run", "review", "TASK-907", "--agent", "w7")
    assert len(w.queue()) == 2, "a dry run never queues"
    # The secret store fails: the event is queued, the command succeeds.
    w.edit(lambda s: s.update(down=False))
    result, out = w.event("--secrets", "false", "review", "TASK-907", "--agent", "w7", env={"PLANE_API_KEY": ""})
    assert result.returncode == 0 and out["status"] == "queued" and "secret store failed" in result.stderr
    assert [e["event"] for e in w.queue()] == ["assign", "assign", "review"]
    # Back up: the next event replays the queue in order, then runs itself; a person's decision meanwhile wins.
    w.edit(lambda s: s["items"]["TASK-904"].update(state="Cancelled"))
    queued = w.queue()
    result, out = w.event("--dry-run", "replay")
    assert "dry run: it stays queued" in result.stderr and w.queue() == queued and w.queue("rejected.jsonl") == [], \
        "a dry-run replay writes neither the queue nor rejected.jsonl"
    result, out = w.event("ci", "TASK-907", "--pr", "homelab-iac#7", "--sha", "f00")
    assert result.returncode == 0 and out["status"] == "applied", result.stderr
    assert w.queue() == [] and [e["task"] for e in w.queue("rejected.jsonl")] == ["TASK-904"]
    assert "replayed assign TASK-907: applied" in result.stderr and "moved to rejected.jsonl" in result.stderr
    assert w.item("TASK-907")["state"] == "Waiting for CI" and w.item("TASK-904")["state"] == "Cancelled"
    keys = [c["key"] for c in w.item("TASK-907")["comments"]]
    assert len(keys) == len(set(keys)) == 3, "assign, review, ci: each once"
    # Queued while down, replayed by `replay`, in order.
    w.edit(lambda s: s.update(down=True))
    w.event("integrate", "TASK-907", "--evidence", "e1")
    w.event("blocked", "TASK-907", "--reason", "r")
    w.edit(lambda s: s.update(down=False))
    result, out = w.event("replay")
    assert out["status"] == "replayed" and w.queue() == [] and w.item("TASK-907")["state"] == "Blocked / Waiting for Approval"
    # The same queued event replayed twice (a crash after the write, before the queue was rewritten) applies once.
    entry = {"task": "TASK-907", "event": "release", "event_key": "dup", "to_state": "Ready", "expect_states": None,
             "add_labels": [], "remove_labels": [], "remove_label_prefix": None, "release": False, "comment": "x"}
    for _ in range(2):
        (w.state / "pending.jsonl").write_text(json.dumps(entry) + "\n")
        result, _ = w.event("replay")
    assert "unchanged" in result.stderr and [c["key"] for c in w.item("TASK-907")["comments"]].count("dup") == 1
    # doku-plane 0.2.0 reports a write that failed after the read as `failed`: queued like an outage, replayed later.
    before = w.item("TASK-907")["state"]
    w.edit(lambda s: s.update(fail_events=True))
    result, out = w.event("message", "TASK-907", "--text", "a lead message")
    assert result.returncode == 0 and out["status"] == "queued" and [e["event"] for e in w.queue()] == ["message"]
    assert "Plane did not take the event (503" in result.stderr
    for transient in (429, 502, "none"):  # no answer, throttled, a server error: queued, never rejected
        w.edit(lambda s, status=transient: s.update(fail_events=status))
        result, out = w.event("replay")
        assert result.returncode == 0 and [e["event"] for e in w.queue()] == ["message"], transient
        assert not any(r["event"] == "message" for r in w.queue("rejected.jsonl")), transient
    w.edit(lambda s: s.update(fail_events=False))
    result, out = w.event("replay")
    assert out["status"] == "replayed" and w.queue() == []
    message = w.item("TASK-907")["comments"][-1]
    assert message["text"].startswith("**Lead message**") and w.item("TASK-907")["state"] == before, "a message moves nothing"
    assert ps_re.fullmatch(r"TASK-907/message/[0-9a-f]{12}", message["key"]), "the event key marks a message, not its text"
    result, out = w.event("--event-key", "TASK-907/blocked/abc123", "message", "TASK-907", "--text", "x")
    assert result.returncode == 3 and "--event-key must be TASK-907/message/" in out["detail"], "a key never lies about its event"
    # A 4xx `failed` is Plane refusing the request: reported (exit 3), never queued; on replay it is rejected.
    w.edit(lambda s: s.update(fail_events=409))
    result, out = w.event("message", "TASK-907", "--text", "refused")
    assert result.returncode == 3 and out["status"] == "refused" and "Plane refused (409)" in out["detail"]
    assert w.queue() == [], "a refusal is not queued"
    w.edit(lambda s: s.update(fail_events=False))
    w.event("--queue-only", "message", "TASK-907", "--text", "queued, then refused")
    w.edit(lambda s: s.update(fail_events=400))
    rejected = len(w.queue("rejected.jsonl"))
    result, out = w.event("replay")
    assert w.queue() == [] and len(w.queue("rejected.jsonl")) == rejected + 1
    w.edit(lambda s: s.update(fail_events=False))
    # A poisoned entry (an unknown project: a deterministic failure) is rejected with the reason; the entries after
    # it and a new event are still applied. A transient failure keeps its entry queued.
    w.event("--queue-only", "message", "TASK-907", "--text", "poisoned")
    w.event("--queue-only", "message", "TASK-907", "--text", "after the poisoned one")
    entries = w.queue()
    entries[0]["projects"] = ["NOPE"]
    (w.state / "pending.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    rejected = len(w.queue("rejected.jsonl"))
    result, out = w.event("message", "TASK-907", "--text", "a new event")
    assert result.returncode == 0 and out["status"] == "applied", (result.stderr, out)
    assert w.queue() == [] and len(w.queue("rejected.jsonl")) == rejected + 1
    assert "NOPE" in json.dumps(w.queue("rejected.jsonl")[-1]["result"]), "rejected with the reason"
    texts = [c["text"] for c in w.item("TASK-907")["comments"]]
    assert any("after the poisoned one" in x for x in texts) and any("a new event" in x for x in texts)
    w.event("--queue-only", "message", "TASK-907", "--text", "waits for Plane")
    w.edit(lambda s: s.update(fail_events=True))
    result, out = w.event("replay")
    assert [e["event"] for e in w.queue()] == ["message"], "a transient failure keeps its entry"
    w.edit(lambda s: s.update(fail_events=False))
    w.event("replay")


def test_board():
    w = world()
    result, report = w.board([])
    assert result.returncode == 3, result.stderr  # TASK-901 is in Implementation without a session
    assert [r["task"] for r in report["ready"]] == ["TASK-904", "TASK-907"]
    assert {(d["kind"], d.get("task")) for d in report["drift"]} == {("implementation_without_busy_session", "TASK-901")}
    assert report["snapshot"] is False and (w.state / "board.json").exists()

    # Ready order: priority first; a person's priority change and a busy session without an item are drift.
    w.edit(lambda s: s["items"]["TASK-907"].update(priority="urgent"))
    result, report = w.board([{"name": "w1", "status": "busy"}], "--no-snapshot")
    assert [r["task"] for r in report["ready"]] == ["TASK-907", "TASK-904"]
    kinds = {(d["kind"], d.get("task") or d.get("agent")) for d in report["drift"]}
    assert ("human_change", "TASK-907") in kinds and ("session_without_item", "w1") in kinds

    # A clean board once the snapshot has the change: the agent's session is busy.
    w.edit(lambda s: s["items"]["TASK-901"]["labels"].append("agent:w1"))
    sessions = [{"name": "w1", "state": "working"}, {"name": "old", "status": "idle"}]
    result, report = w.board(sessions)
    assert result.returncode == 3 and {d["kind"] for d in report["drift"]} == {"human_change"}, report["drift"]
    result, report = w.board(sessions)
    assert result.returncode == 0 and report["drift"] == [], report
    assert report["in_flight"][0] == {"task": "TASK-901", "state": "Implementation", "agents": [{"agent": "w1", "session": "busy"}]}
    # The orchestrator's own events update the snapshot: they are not reported as a person's change.
    w.event("assign", "TASK-904", "--agent", "w4")
    w.event("blocked", "TASK-904", "--reason", "waits")
    result, report = w.board([{"name": "w1", "status": "busy"}])
    assert result.returncode == 0, report["drift"]

    # Every drift kind at once.
    def people(store):
        items = store["items"]
        items["TASK-905"]["state"] = "Done"                     # Git: planned
        items["TASK-911"]["state"] = "Ready"                    # its dependency TASK-901 is open
        items["TASK-908"]["labels"] += ["agent:gone", "stage:ci"]  # no such session; a retired label (a note)
        items["TASK-909"]["cycle"] = "Week 49"
    w.edit(people)
    result, report = w.board([{"name": "w1", "status": "idle"}, {"name": "stray", "status": "busy"}])
    assert result.returncode == 3
    assert "TASK-911" not in [r["task"] for r in report["ready"]], "an open dependency is never offered as ready work"
    kinds = {(d["kind"], d.get("task") or d.get("agent")) for d in report["drift"]}
    assert kinds == {("implementation_without_busy_session", "TASK-901"), ("agent_label_without_session", "TASK-908"),
                     ("session_without_item", "stray"), ("unbacked_done", "TASK-905"), ("ready_with_open_dependency", "TASK-911"),
                     ("human_change", "TASK-905"), ("human_change", "TASK-911"), ("human_change", "TASK-909")}, kinds
    assert {"kind": "stale_label", "task": "TASK-908", "label": "stage:ci"} in report["notes"]
    # An unreachable Plane is an error with the fallback named; queued events are a note.
    w.edit(lambda s: s.update(down=True))
    w.event("review", "TASK-901", "--agent", "w1")
    result, report = w.board([])
    assert result.returncode == 1 and "orchestration continues from tasks/" in result.stderr
    w.edit(lambda s: s.update(down=False))
    result, report = w.board([], "--no-snapshot")
    assert {"kind": "queued_events", "count": 1, "replay": "scripts/plane-task.py replay"} in report["notes"]
    # The sessions come from a command (agent-worker.sh list by default); a failing command is an error.
    result = w.run("plane-board.py", "--root", str(w.root), "--sessions-command", "false")
    assert result.returncode == 1 and "worker sessions cannot be read" in result.stderr
    text = w.run("plane-board.py", "--root", str(w.root), "--sessions-command", "echo []", "--no-snapshot")
    assert "Ready (assignment order):" in text.stdout and "Drift:" in text.stdout
    assert "default=f\"{HERE / 'agent-worker.sh'} list\"" in (ROOT / "scripts/plane-board.py").read_text()


OPERATOR = "6f4dc0f3-97fc-4c7e-9187-c14a013e566a"  # services/plane/projects.yaml trusted_authors.operator


def person_changes(w, tid, actor=OPERATOR, **fields):
    """A person changes an item directly in Plane: the fields, the activity rows Plane writes, a new updated_at."""
    def change(store):
        item = store["items"][tid]
        store["clock"] += 1
        for field, value in fields.items():
            item.setdefault("activities", []).append({"field": field, "old_value": item.get(field), "new_value": value,
                                                      "actor": actor, "created_at": f"2026-12-04T00:{store['clock'] // 60:02d}:{store['clock'] % 60:02d}Z"})
            item[field] = value
        item["updated_at"], item["updated_by"] = store["clock"], actor
    w.edit(change)


def test_migration():
    """The 55 items were created in the program project before the routing: they stay there (no duplicate) until
    `migrate` moves them; the move copies what is Plane's, verifies, maps and retires the old copy, idempotently."""
    w = world()
    # As live today: every item in the program project (the repository projects exist, empty).
    def legacy(store):
        for n, key in enumerate(sorted(store["items"]), 1):
            store["items"][key].update(project="HOMEL", sequence_id=n)
        store["seq"] = {"HOMEL": len(store["items"])}
    w.edit(legacy)
    result, report = w.sync()
    assert result.returncode == 0, result.stderr
    waiting = {a["external_id"] for a in report["awaiting_migration"]}
    assert waiting == {"TASK-902", "TASK-904", "TASK-906", "TASK-907", "TASK-908", "TASK-909", "TASK-910", "TASK-911"}
    assert not [op for op in report["operations"] if op["op"] == "create"], "nothing is created twice"
    assert not [d for d in report["drift"] if d["kind"] == "orphaned"], "an item awaiting migration is still managed where it is"
    # People work in the program project meanwhile (plane ownership): a priority and a planning state, an assignment.
    person_changes(w, "TASK-907", priority="urgent", state="Backlog")
    w.edit(lambda s: s["items"]["TASK-908"].update(labels=s["items"]["TASK-908"]["labels"] + ["agent:w8"],
                                                   assignees=["aaaaaaaa-0000-4000-8000-000000000002"]))
    mapping = w.tmp / "migration.yaml"
    before = w.plane()["items"]
    result = w.run("plane-sync.py", "migrate", "--root", str(w.root), "--ownership", "plane", "--mapping", str(mapping))
    plan = json.loads(result.stdout)
    assert result.returncode == 0 and plan["mode"] == "dry-run" and len(plan["moves"]) == 8, result.stderr
    assert {m["task"]: m["status"] for m in plan["moves"]}["TASK-907"] == "would move"
    assert next(m for m in plan["moves"] if m["task"] == "TASK-908")["copy"] == ["agent:w8"], "labels outside the sync's"
    assert w.plane()["items"] == before and not mapping.exists(), "a plan writes nothing"
    # A write Plane refuses: that item is not moved, its old copy is untouched, the run fails (exit 1).
    w.edit(lambda s: s.update(apply_trouble={"TASK-911": "failed"}))
    result = w.run("plane-sync.py", "migrate", "--root", str(w.root), "--ownership", "plane", "--mapping", str(mapping), "--apply")
    report = json.loads(result.stdout)
    assert result.returncode == 1, result.stderr
    moves = {m["task"]: m for m in report["moves"]}
    assert moves["TASK-911"]["status"].startswith("failed") and all(
        m["status"] == "moved" for t, m in moves.items() if t != "TASK-911"), moves
    assert w.item("TASK-911")["project"] == "HOMEL" and w.item("TASK-911")["external_source"] == "homelab-iac/tasks"
    # The moved items: in their project with Git's fields and what was Plane's (a person's state and priority, the
    # assignment); the old copy kept, cancelled, out of the sync, linked both ways; old and new ids in the mapping.
    new, old = w.item("TASK-907"), w.plane()["items"]["TASK-907@HOMEL"]
    assert new["project"] == "IAC" and (new["priority"], new["state"]) == ("urgent", "Backlog")
    assert new["id"] != old["id"] and old["state"] == "Cancelled" and old["external_source"] == "homelab-iac/tasks:moved"
    assert any(c.get("key") == "TASK-907/moved-to" and "IAC-" in c["text"] for c in old["comments"])
    assert any(c.get("key") == "TASK-907/moved-from" and "HOMEL-" in c["text"] for c in new["comments"])
    assert "agent:w8" in w.item("TASK-908")["labels"] and w.item("TASK-908")["assignees"] == ["aaaaaaaa-0000-4000-8000-000000000002"]
    assert w.item("TASK-904")["modules"] == w.plane()["items"]["TASK-904@HOMEL"]["modules"] == ["M018 Automation SDK foundation"], \
        "the milestone module, now in the repository project too"
    moved = yaml.safe_load(mapping.read_text())
    assert moved["format"] == "homelab-iac-plane-migration/1" and "TASK-911" not in moved["moved"]
    assert moved["moved"]["TASK-907"]["from"] == f"HOMEL-{old['sequence_id']}" and moved["moved"]["TASK-907"]["to"] == f"IAC-{new['sequence_id']}"
    assert moved["moved"]["TASK-907"]["from_id"] == old["id"] and moved["moved"]["TASK-907"]["to_id"] == new["id"]
    assert moved["moved"]["TASK-907"]["retired"] is True
    # The next run resumes: only TASK-911 is left; then nothing (idempotent, the mapping unchanged).
    w.edit(lambda s: s.update(apply_trouble={}))
    result = w.run("plane-sync.py", "migrate", "--root", str(w.root), "--ownership", "plane", "--mapping", str(mapping), "--apply")
    assert result.returncode == 0 and [m["task"] for m in json.loads(result.stdout)["moves"]] == ["TASK-911"], result.stderr
    text = mapping.read_text()
    result = w.run("plane-sync.py", "migrate", "--root", str(w.root), "--ownership", "plane", "--mapping", str(mapping), "--apply")
    assert result.returncode == 0 and json.loads(result.stdout)["moves"] == [] and mapping.read_text() == text
    # The reconciliation afterwards: nothing awaiting, nothing created, the person's decisions survive; the
    # cross-project dependency (TASK-901 in the program project, blocked by TASK-902 in IAC) is a relation.
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0 and report["awaiting_migration"] == [], result.stderr
    assert not [op for op in report["operations"] if op["op"] == "create"]
    assert (w.item("TASK-907")["priority"], w.item("TASK-907")["state"]) == ("urgent", "Backlog")
    cross = {(c["external_id"], c["blocked_by"]): c["status"] for c in report["cross_project"]}
    assert cross[("TASK-901", "TASK-902")] in ("related", "present"), cross
    assert w.item("TASK-902")["id"] in w.item("TASK-901")["relations"]["blocked_by"]
    result, report = w.sync()
    assert {(c["external_id"], c["blocked_by"]): c["status"] for c in report["cross_project"]}[("TASK-901", "TASK-902")] == "present"
    # Events and the board find the moved items in their project; no item has two live copies.
    result, out = w.event("assign", "TASK-904", "--agent", "w4")
    assert result.returncode == 0 and out["status"] == "applied" and w.item("TASK-904")["project"] == "IAC", result.stderr
    result, board = w.board([{"name": "w4", "status": "busy"}], "--no-snapshot")
    assert board is not None and not [n for n in board["notes"] if n["kind"] == "two_copies"], board
    assert {f["task"] for f in board["in_flight"]} >= {"TASK-904"}


def test_projects_and_members():
    """The reconciliation creates the configured projects that do not exist, as the automation account, with the
    operator as project lead; on an existing project it adds missing members, and lists for the UI those Plane refuses."""
    directory = tempfile.TemporaryDirectory()
    w = World(Path(directory.name))
    result, report = w.sync()
    assert result.returncode == 0 and report["projects"]["IAC"]["status"] == "would create", result.stderr
    assert "IAC" not in w.plane()["projects"], "a dry run creates nothing"
    assert report["waiting_for_project"] and report["members"] == [
        {"role": "automation", "member": "1d13ce47-f4b7-44e0-96dd-1e76893d8707", "status": "would add", "project": "HOMEL"},
        {"role": "operator", "member": OPERATOR, "status": "would add", "project": "HOMEL"}], report["members"]
    w.edit(lambda s: s["members"].extend([{"member": {"id": OPERATOR, "display_name": "operator"}},
                                         {"member": {"id": "1d13ce47-f4b7-44e0-96dd-1e76893d8707", "display_name": "automation"}}]))
    w.edit(lambda s: s.update(members_forbidden=["HOMEL"]))
    result, report = w.sync("--apply")
    assert result.returncode == 0, result.stderr
    plane = w.plane()
    assert set(plane["projects"]) == {"HOMEL", "SYNCTEST", "IAC", "SSDK", "NSDK", "PSDK", "TOFU", "ANSB", "RENO"}
    assert plane["projects"]["IAC"]["name"] == "homelab-iac" and plane["projects"]["IAC"]["project_lead"] == OPERATOR
    assert "doku-automation/doku-plane-sdk" in plane["projects"]["PSDK"]["description"]
    members = {(m["project"], m["role"]): m["status"] for m in report["members"]}
    assert members[("IAC", "operator")] == "present", "the operator is admin as the project lead of a created project"
    assert members[("IAC", "automation")] == "added", "the configured automation id joins as admin"
    assert members[("HOMEL", "operator")] == "manual", "Plane refuses (not a project admin there): the lead adds it"
    assert "SYNCTEST" not in {m["project"] for m in report["members"]}, "a project that is not configured is not touched"
    assert "1 member(s)" not in result.stderr and "member(s) to add by hand" in result.stderr
    result, report = w.sync("--apply")
    assert all(s["status"] == "unchanged" for s in report["projects"].values()), report["projects"]
    assert [m for m in report["members"] if m["status"] == "added"] == [], "idempotent"
    w.keep = directory


def test_cycle():
    """Plane-first: under plane ownership a person's priority and planning state made directly in Plane survive the
    reconciliation and appear in the cycle (read from Plane's activities, not from a terminal message), with the
    filed items, the unanswered blockers, the worker requests, a trusted author's comment and the free slots."""
    w = world()
    result, _ = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0, result.stderr
    person_changes(w, "TASK-904", priority="urgent")
    person_changes(w, "TASK-907", state="Backlog")
    person_changes(w, "TASK-909", actor="aaaaaaaa-0000-4000-8000-000000000001", priority="low")  # the automation's own
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0, result.stderr
    assert w.item("TASK-904")["priority"] == "urgent" and w.item("TASK-907")["state"] == "Backlog", "Plane's decisions stay"
    assert ("people_state", "TASK-907") in {(d["kind"], d["external_id"]) for d in report["drift"]}
    # Filed in Plane by a person, not yet a task; an operator's comment; a worker's relayed question.
    import doku_plane
    os.environ.update(FAKE_PLANE_STORE=str(w.store), PLANE_API_KEY=PLACEHOLDER)
    api = doku_plane.Plane.from_environment("u", "w")
    iac = api.resolve_project("IAC")
    filed = api.create_work_item(iac["id"], {"name": "Renovate PR floods the queue"})
    w.edit(lambda s: s["items"][f"#IAC-{filed['sequence_id']}"].update(created_by=OPERATOR))

    def comments(store):
        store["clock"] += 1
        at = f"2026-12-04T00:{store['clock'] // 60:02d}:{store['clock'] % 60:02d}Z"
        store["items"]["TASK-908"]["comments"].append({"id": "c-op", "actor": OPERATOR, "text": "<p>Ship it after the backup check</p>",
                                                       "at": at, "key": None})
        store["items"]["TASK-909"]["comments"].append({"id": "c-w", "actor": "aaaaaaaa-0000-4000-8000-000000000001",
                                                       "text": "<p>Which runner label?</p>", "at": at, "key": "relay:w9:q-000001"})
    w.edit(comments)
    sessions = [{"name": "w1", "status": "busy"}, {"name": "w9", "status": "waiting"}]
    result, board = w.board(sessions, "--cycle", "--since", "2026-12-04T00:00:00Z")
    assert board is not None and "cycle" in board, result.stderr
    cycle = board["cycle"]
    changes = {(c["task"], c["field"], c["to"]) for c in cycle["plane_changes"]}
    assert ("TASK-904", "priority", "urgent") in changes and ("TASK-907", "state", "Backlog") in changes, changes
    assert all(c["trusted"] for c in cycle["plane_changes"] if c["task"] in ("TASK-904", "TASK-907"))
    assert ("TASK-909", "priority", "low") not in changes, "the automation account's own changes are not people's"
    assert [f["ref"] for f in cycle["filed"]] == [f"IAC-{filed['sequence_id']}"] and "promote" in cycle["filed"][0]["promote"]
    assert [d["text"] for d in cycle["decisions"]] == ["Ship it after the backup check"]
    assert [(r["task"], r["worker"], r["text"]) for r in cycle["worker_requests"]] == [("TASK-909", "w9", "Which runner label?")]
    assert [b["task"] for b in cycle["blocked_waiting"]] == ["TASK-903", "TASK-910"]
    # Actionable: Ready, no agent, dependencies done; priority first (the person's urgent TASK-904 leads).
    assert [a["task"] for a in cycle["actionable"]][:1] == ["TASK-904"], cycle["actionable"]
    assert (cycle["slots"], cycle["active"], cycle["free"]) == (4, 2, 2)
    assert [s["task"] for s in cycle["suggested"]] == [a["task"] for a in cycle["actionable"]][:2]
    assert (w.state / "cycle.json").exists(), "the next cycle starts here"
    text = w.run("plane-board.py", "--root", str(w.root), "--sessions-command", "echo []", "--cycle", "--no-snapshot",
                 "--since", "2026-12-04T00:00:00Z", env={"PLANE_CYCLE_SLOTS": "1"})
    assert "Changed directly in Plane since the last cycle:" in text.stdout and "TASK-904   priority: medium -> urgent" in text.stdout
    assert "Slots: 0 active of 1, 1 free" in text.stdout, text.stdout
    # The queue is the same view, from the command line (read-only).
    result, out = w.event("queue", "dependency-ready")
    assert result.returncode == 0 and out["items"][0]["task"] == "TASK-904", (result.stderr, out)
    result, out = w.event("queue", "blocked", "--project", "IAC")
    assert [i["task"] for i in out["items"]] == ["TASK-910"]
    result, out = w.event("queue")
    assert len(out["views"]) == 10
    result, out = w.event("queue", "nope")
    assert result.returncode == 2 and "no view 'nope'" in out["detail"]


def test_agent_worker():
    """agent-worker.sh with stand-ins on PATH: `sudo` runs the worker's command in place, `claude` lists no session;
    the Plane call goes to a stand-in for plane-task's interpreter that records its arguments."""
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        stand_ins, area = tmp / "bin", tmp / "area"
        stand_ins.mkdir()
        (area / "w1").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "-b", "task/w1", str(area / "w1")], check=True)
        log = tmp / "calls.log"
        (stand_ins / "sudo").write_text('#!/bin/bash\nwhile [[ $1 != bash ]]; do shift; done; exec bash -c "$3"\n')
        (stand_ins / "claude").write_text(f'#!/bin/sh\necho "claude $*" >> "{log}"\n[ "$1" = agents ] && echo "[]"\nexit 0\n')
        recorder = tmp / "python"
        recorder.write_text(f'#!/bin/sh\necho "plane-task $*" >> "{log}"\nexit ${{PLANE_EXIT:-0}}\n')
        for path in (stand_ins / "sudo", stand_ins / "claude", recorder):
            path.chmod(0o755)
        brief = tmp / "brief.md"
        brief.write_text("brief\n")
        env = {"PATH": f"{stand_ins}:{os.environ['PATH']}", "HOME": directory, "AGENT_WORKER_REEXEC": "1",
               "AGENT_WORKER_ROOT": str(area), "PLANE_TASK_PYTHON": str(recorder), "DOKU_SECRETS": "fake-secrets --config x"}

        def worker(*args, **extra):
            log.write_text("")
            result = subprocess.run(["bash", str(ROOT / "scripts/agent-worker.sh"), *args], capture_output=True, text=True,
                                    env={**env, **extra})
            return result, [line for line in log.read_text().splitlines() if line.startswith("plane-task")]

        prefix = f"plane-task {ROOT}/scripts/plane-task.py --secrets fake-secrets --config x"
        result, calls = worker("start", "w1", str(brief), "--task", "TASK-907")
        assert result.returncode == 0, result.stderr
        assert calls == [f"{prefix} assign TASK-907 --agent w1 --branch task/w1"], calls
        result, calls = worker("start", "w1", str(brief))
        assert result.returncode == 0 and calls == [], "without --task nothing changes"
        result, calls = worker("stop", "--task=TASK-907", "w1")
        assert result.returncode == 0 and calls == [f"{prefix} release TASK-907 --agent w1"], calls
        # plane-task failing (conflict, Plane down, anything) never fails the worker command.
        result, calls = worker("stop", "w1", "--task", "TASK-907", PLANE_EXIT="4")
        assert result.returncode == 0 and "warning: Plane event 'release TASK-907' not applied (plane-task exit 4)" in result.stderr
        result, calls = worker("remove", "w1", "--task", "TASK-907")
        assert result.returncode == 0 and not (area / "w1").exists() and calls == [f"{prefix} release TASK-907 --agent w1"]
        result, calls = worker("stop", "w1", "--task", "907")
        assert result.returncode == 2 and calls == [] and "--task needs a task id" in result.stderr
    helper = (ROOT / "scripts/agent-worker.sh").read_text()
    assert "doku-secrets --config $REPO/doku-secrets.toml --store-file $REPO/.local/secret-store" in helper, "the Makefile's store"


def test_windmill():
    folder = ROOT / "windmill/f/plane"
    script = (folder / "reconcile.py").read_text()
    meta = yaml.safe_load((folder / "reconcile.script.yaml").read_text())
    schedule = yaml.safe_load((folder / "reconcile_every_15min.schedule.yaml").read_text())
    assert meta["concurrent_limit"] == 1 and meta["timeout"] <= 900 and meta["summary"] and meta["description"]
    assert schedule["enabled"] is False, "committed disabled: the lead enables it after the live tests"
    assert schedule["schedule"] == "0 */15 * * * *" and schedule["script_path"] == "f/plane/reconcile"
    assert schedule["args"] == {"dry_run": False, "ownership": "plane"} and schedule["no_flow_overlap"] is True
    assert "Never touches Plane-owned fields" not in meta["description"], "true only under plane ownership: said so"
    assert '"PLANE_SYNC_RUNNER": "windmill"' in script, "the scheduled job is exempt from the local schedule check"
    assert 1 <= schedule["retry"]["constant"]["attempts"] <= 3, "bounded retries"
    assert 'wmill.get_variable("f/plane/api_key")' in script and "PLANE_API_KEY=" not in script
    assert 'ARCHIVE = "https://git.doku-lab.net/Homelab/homelab-iac/archive/main.tar.gz"' in script
    assert '"--require-hashes"' in script and "requirements-doku.txt" in script and "extra-index-url" not in script
    assert 'filter="data"' in script
    assert "import doku_plane" not in script and "import yaml" not in script, "Windmill must not resolve the SDK from PyPI"

    wmill = types.ModuleType("wmill")
    wmill.get_variable = lambda path: {"f/plane/api_key": PLACEHOLDER}[path]
    saved_state = {}
    wmill.get_state = lambda: saved_state.get("value")
    wmill.set_state = lambda value: saved_state.update(value=value)
    assert "on_failure" not in schedule, "Community Edition: no schedule error handler; the script reports itself"
    assert 'METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"' in script
    with mock.patch.dict(sys.modules, {"wmill": wmill}):
        reconcile = load("windmill_reconcile", folder / "reconcile.py")
    for name in ("PLANE_URL", "PLANE_WORKSPACE", "PLANE_PROJECT", "SOURCE"):
        assert getattr(reconcile, name) == getattr(ps, name), name

    with tempfile.TemporaryDirectory() as directory:
        store = Path(directory) / "store.json"

        def fetch(target):  # main of the repository: here, the fixture backlog with the real scripts
            root = target / "src" / "homelab-iac"
            shutil.copytree(FIXTURE, root)
            shutil.copytree(ROOT / "scripts", root / "scripts")
            (root / "services/plane").mkdir(parents=True)
            shutil.copy(ROOT / "services/plane/projects.yaml", root / "services/plane/projects.yaml")
            return root

        def install(root, lib):  # the pinned SDK: here, the fake (the script gives plane-sync a clean environment)
            shutil.copytree(FAKE_SDK / "doku_plane", lib / "doku_plane")
            (lib / "FAKE_PLANE_STORE").write_text(str(store))

        printed = []
        with mock.patch.dict(os.environ, {"FAKE_PLANE_STORE": str(store)}), \
                mock.patch.object(reconcile, "fetch", fetch), mock.patch.object(reconcile, "install", install), \
                mock.patch("builtins.print", lambda *a, **_: printed.append(" ".join(map(str, a)))):
            outcome = reconcile.main()
            assert outcome["mode"] == "dry-run" and not json.loads(store.read_text())["items"]
            outcome = reconcile.main(dry_run=False)
            assert outcome["mode"] == "apply" and outcome["ownership"] == "git" and len(json.loads(store.read_text())["items"]) == 11
            try:
                reconcile.main(ownership="both")
            except ValueError:
                pass
            else:
                raise AssertionError("ownership is checked")
            data = json.loads(store.read_text())
            data["down"] = True
            store.write_text(json.dumps(data))
            try:
                reconcile.main(dry_run=False)
            except RuntimeError as error:
                assert "plane-sync reconcile failed" in str(error)
            else:
                raise AssertionError("a failed reconciliation fails the job")
            # Manual runs push nothing; scheduled runs push their status (failures in a row in the script's state).
            pushed = []

            class Answer:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    return False

            def urlopen(request, timeout=None):
                pushed.append((request.full_url, request.data.decode()))
                return Answer()

            def outcome_of():
                series = dict(line.rsplit(" ", 1) for line in pushed[-1][1].splitlines())
                labels = '{job="plane-reconcile",instance="windmill"}'
                return {k.removeprefix("homelab_job_").removesuffix(labels): v for k, v in series.items()}

            with mock.patch.object(reconcile.urllib.request, "urlopen", urlopen):
                assert pushed == [], "the manual runs above pushed nothing"
                with mock.patch.dict(os.environ, {"WM_SCHEDULE_PATH": "f/plane/reconcile_every_15min"}):
                    for n in (1, 2, 3):
                        try:
                            reconcile.main(dry_run=False)
                        except RuntimeError:
                            pass
                        assert outcome_of()["consecutive_failures"] == str(n) and outcome_of()["last_exit_code"] == "1"
                        assert "last_success_timestamp_seconds" not in outcome_of(), "never succeeded"
                    assert pushed[-1][0] == reconcile.METRICS_URL
                    data = json.loads(store.read_text())
                    data["down"] = False
                    store.write_text(json.dumps(data))
                    reconcile.main(dry_run=False)
                    assert outcome_of()["consecutive_failures"] == "0" and outcome_of()["last_exit_code"] == "0"
                    assert abs(int(outcome_of()["last_success_timestamp_seconds"]) - time.time()) < 120
            # The import API unreachable: the job's outcome stands.
            def refuse(request, timeout=None):
                raise OSError("connection refused")
            with mock.patch.object(reconcile.urllib.request, "urlopen", refuse), \
                    mock.patch.dict(os.environ, {"WM_SCHEDULE_PATH": "f/plane/reconcile_every_15min"}):
                assert reconcile.main(dry_run=False)["mode"] == "apply"
            assert any("status: not published" in line for line in printed)
        assert PLACEHOLDER not in "\n".join(printed), "the key is never printed"
        assert any('"plane_reconcile"' in line for line in printed)

    # Publishing: scripts carry their settings, schedules are created with their file's `enabled`, nothing deleted.
    admin = load("windmill_admin", ROOT / "scripts/windmill-admin.py")
    assert "f/plane/reconcile" in admin.local_scripts() and "f/plane/reconcile_every_15min" in admin.local_schedules()
    sent = []

    def call(method, path, token=None, body=None, expect=(200, 201)):
        sent.append((method, path, body))
        return (404, None) if method == "GET" else (201, "ok")
    with mock.patch.dict(os.environ, {"WINDMILL_TOKEN": "t"}), mock.patch.object(admin, "call", call), mock.patch("builtins.print"):
        admin.cmd_push()
    plane_script = next(body for _, _, body in sent if body and body.get("path") == "f/plane/reconcile")
    assert plane_script["concurrent_limit"] == 1 and plane_script["schema"]["properties"]["dry_run"]["default"] is True
    (schedule_body,) = [body for method, path, body in sent if path == "/w/homelab/schedules/create"]
    assert schedule_body["enabled"] is False and schedule_body["script_path"] == "f/plane/reconcile" and schedule_body["is_flow"] is False
    assert not any(m == "DELETE" or "/delete" in p for m, p, _ in sent)
    # An existing schedule follows the file: updated, and disabled again if someone enabled it by hand.
    sent.clear()
    current = {"schedule": "0 0 * * * *", "enabled": True}

    def call_existing(method, path, token=None, body=None, expect=(200, 201)):
        sent.append((method, path, body))
        if method == "GET":
            return (200, current) if "/schedules/" in path else (404, None)
        return (200, "ok")
    with mock.patch.dict(os.environ, {"WINDMILL_TOKEN": "t"}), mock.patch.object(admin, "call", call_existing), mock.patch("builtins.print"):
        admin.cmd_push()
    posted = {path: body for method, path, body in sent if method == "POST"}
    assert posted["/w/homelab/schedules/setenabled/f/plane/reconcile_every_15min"] == {"enabled": False}
    assert posted["/w/homelab/schedules/update/f/plane/reconcile_every_15min"]["schedule"] == "0 */15 * * * *"
    # Bootstrap writes the Plane variable only when the key is given (Phase /plane, key PLANE_API_KEY).
    assert admin.VARIABLES["f/plane/api_key"][0] == "PLANE_API_KEY" and admin.VARIABLES["f/plane/api_key"][2] is False


def main():
    tests = (test_adapter, test_reconcile, test_projects_and_members, test_migration, test_events, test_queue, test_board,
             test_cycle, test_agent_worker, test_windmill)
    for test in tests:
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            test()
    print("PASS: plane-orchestration (adapter, reconcile under git and plane ownership, projects created with their members, "
          "the migration into the repository projects, compare-and-set events, queue and replay, unbacked done refused, "
          "board drift, the Plane-first cycle and the queue, agent-worker --task, Windmill script, schedule and publishing)")


if __name__ == "__main__":
    main()
