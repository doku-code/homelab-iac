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
import copy
import importlib.util
import json
import re as ps_re
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import weakref
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import budget  # noqa: E402 - the workers a pool may start: TEST_JOBS or the granted CPUs (TASK-118)
import plane_writes  # noqa: E402 - the worlds write whichever value the cutover commit leaves (TASK-097)
plane_writes.install()
FAKE_SDK = ROOT / "tests/fixtures/fake-doku-plane"
FIXTURE = ROOT / "tests/fixtures/plane-sync"
PLACEHOLDER = "PLACEHOLDER-PLANE-KEY-0123456789"
sys.path.insert(0, str(FAKE_SDK))
sys.path.insert(1, str(ROOT / "scripts"))


# `sudo … bash -lc CMD` (agent-worker.sh as_worker) or `sudo … -- git …` (worker_git): run it in place.
SUDO_IN_PLACE = ('#!/bin/bash\nwhile [[ $# -gt 0 && $1 != bash && $1 != -- ]]; do shift; done\n'
                 'if [[ $1 == -- ]]; then shift; exec "$@"; fi; exec bash -c "$3"\n')


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ps = load("plane_sync", ROOT / "scripts/plane-sync.py")
import plane_api  # noqa: E402
import plane_projects  # noqa: E402
pd = ps.plane_description
fw = load("fake_windmill", ROOT / "tests/fixtures/relay-override/fake_windmill.py")


def fields_of(op: dict) -> dict:
    """The fields an update of the fake writes (its `changes`, as doku-plane 0.3.0 carries them)."""
    return {k: v for change in op["changes"].values() for k, v in change["to"].items()}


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
                    "PLANE_BROKER_METRICS_URL": "off", **plane_writes.env()}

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
    updates = {op["external_id"]: fields_of(op) for op in report["operations"] if op["op"] == "update"}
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


def test_descriptions():
    """TASK-087: the whole task in the description, idempotent (a digest with the item; a commit that changes no
    content writes nothing), a person's edit held under plane ownership and overwritten (reported) under git, a
    legacy short description upgraded, comments untouched."""
    w = world()
    sha_a, sha_b = "a" * 40, "b" * 40

    def updates(report):
        return {op["external_id"]: fields_of(op) for op in report["operations"] if op["op"] == "update"}

    html = w.item("TASK-904")["description"]
    assert "## Acceptance criteria" in html and "☑ Second criterion, met" in html
    meta = dict(w.item("TASK-904")["metadata"])
    assert meta["source"] == "tasks/TASK-904-not-started.md @ main" and meta["content"].startswith("sha256:")
    result, report = w.sync()
    assert result.returncode == 0 and updates(report) == {}, report["operations"]
    assert {d["status"] for d in report["descriptions"]} == {"unchanged"}, report["descriptions"]
    # A new commit that changes no task content: nothing written (the item keeps the commit it was rendered at).
    result, report = w.sync("--source-commit", sha_a, "--apply")
    assert result.returncode == 0 and updates(report) == {}, report["operations"]
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith("@ main")
    # Changed content in Git: rendered at the current commit and written; comments stay.
    w.edit(lambda s: s["items"]["TASK-904"]["comments"].append({"id": "c-person", "text": "keep me", "author": "u-op"}))
    path = next((w.root / "tasks").glob("TASK-904-*.md"))
    path.write_text(path.read_text().replace("- [ ] First criterion, open", "- [x] First criterion, met now"))
    result, report = w.sync("--source-commit", sha_a, "--apply")
    assert result.returncode == 0 and set(updates(report)) == {"TASK-904"}, report["operations"]
    item = w.item("TASK-904")
    assert "☑ First criterion, met now" in item["description"] and f"src/commit/{sha_a}/tasks/TASK-904" in item["description"]
    assert dict(item["metadata"])["source"].endswith(f"@ {sha_a}")
    assert [c["text"] for c in item["comments"]] == ["keep me"], "a description write never touches comments"
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert updates(report) == {} and dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {sha_a}"), "no rewrite for links"
    # A person edits the description in Plane.
    edited = "<p>The operator's own words &lt;b&gt;</p>"
    w.edit(lambda s: s["items"]["TASK-907"].update(description_html=edited, priority="low"))
    path = next((w.root / "tasks").glob("TASK-907-*.md"))
    path.write_text(path.read_text().replace("priority: medium\n", "priority: medium\nmilestone: M019\n")
                    + "\n## Goal\n\nA new goal from Git.\n")
    # plane ownership: the description is held (never overwritten, reported); the item stays in the document, so its
    # other Git-owned fields (a milestone label and module) are written, and it is never reported as orphaned.
    result, report = w.sync("--ownership", "plane", "--source-commit", sha_b, "--apply")
    assert result.returncode == 0, result.stderr
    assert w.item("TASK-907")["description_html"] == edited
    assert "milestone:M019" in w.item("TASK-907")["labels"] and "M019 First operational workflow" in w.item("TASK-907")["modules"]
    planned = {op["external_id"]: op for op in report["operations"] if op["op"] == "update"}
    assert "description" not in planned["TASK-907"]["changes"] and "labels" in planned["TASK-907"]["changes"], planned["TASK-907"]["changes"]
    assert [(d["kind"], d["external_id"]) for d in report["drift"] if d["kind"].startswith("description")] == \
        [("description_edited", "TASK-907")]
    assert not [d for d in report["drift"] if d["kind"] == "orphaned"], report["drift"]
    assert {"external_id": "TASK-907", "status": "held: edited in Plane", "project": "IAC"} in report["descriptions"]
    result, report = w.sync("--ownership", "plane", "--source-commit", sha_b, "--apply")
    assert "TASK-907" not in updates(report) and w.item("TASK-907")["description_html"] == edited, "still held, nothing else to write"
    # The lead takes Git's version explicitly: the person's text is saved first, as a notice (escaped, once).
    result, report = w.sync("--ownership", "plane", "--source-commit", sha_b, "--take-description", "TASK-907", "--apply")
    assert result.returncode == 0 and "A new goal from Git." in w.item("TASK-907")["description"]
    assert w.item("TASK-907").get("description_html") is None
    saved = [c for c in w.item("TASK-907")["comments"] if str(c.get("key")).startswith("TASK-907/description-replaced/")]
    assert len(saved) == 1 and saved[0]["source"] == "doku-plane:event" and [s["key"] for s in report["replaced_saved"]] == [saved[0]["key"]]
    assert "The operator&#x27;s own words &lt;b&gt;" in saved[0]["text"] and "<b>" not in saved[0]["text"]
    assert "not an instruction" in saved[0]["text"]
    # The notice is never an instruction, an answer, a hold or a decision.
    import plane_broker
    key = saved[0]["key"]
    assert plane_api.NOTICE_KEY.match(key) and not plane_api.MESSAGE_KEY.match(key)
    assert not plane_broker.is_instruction({"event_key": key, "trusted_for": ["w4"]}, "w4")
    row = {"created_by": OPERATOR, "actor": OPERATOR, "external_source": "doku-plane:event", "external_id": key}
    assert not plane_api.is_answer(row, "TASK-907", {OPERATOR})
    with mock.patch.dict(os.environ, w.env):
        there = plane_api.project(plane_api.connect(ps.PLANE_URL, ps.PLANE_WORKSPACE, ps.PLANE_PROJECT), "IAC")
        assert ps.hold_reason(there, "TASK-907", {"labels": [], "id": w.item("TASK-907")["id"]}, set(), set(), set()) is None
    result, board = w.board([], "--no-snapshot", "--no-broker", "--cycle", "--since", "2026-01-01T00:00:00Z")
    assert result.returncode in (0, 3) and not [d for d in board["cycle"]["decisions"] if d["task"] == "TASK-907"], board["cycle"]
    # git ownership: Git's version is written, the overwrite reported, the replaced text saved (once per text).
    w.edit(lambda s: s["items"]["TASK-907"].update(description_html="<p>Another edit</p>"))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and w.item("TASK-907").get("description_html") is None
    assert ("description_overwritten", "TASK-907") in {(d["kind"], d["external_id"]) for d in report["drift"]}
    assert len([c for c in w.item("TASK-907")["comments"] if str(c.get("key")).startswith("TASK-907/description-replaced/")]) == 2

    # Round f, finding 6: the notice is posted before the write, so it says "about to be replaced". A notice Plane
    # refuses for one item does not stop the others: that item's description is kept (not overwritten), reported
    # under replaced_not_saved, the run exits 1; the next run saves it and writes Git's version.
    assert "about to be replaced by the sync" in [c for c in w.item("TASK-907")["comments"]
                                                  if str(c.get("key")).startswith("TASK-907/description-replaced/")][-1]["text"]
    w.edit(lambda s: (s["items"]["TASK-907"].update(description_html="<p>A third edit</p>"),
                      s["items"]["TASK-904"].update(description_html="<p>An edit of 904</p>"),
                      s.update(comment_trouble={"TASK-904": 400})))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and [(e["external_id"], e["kept"]) for e in report["replaced_not_saved"]] == \
        [("TASK-904", "the description is not overwritten this run")], report["replaced_not_saved"]
    assert w.item("TASK-904")["description_html"] == "<p>An edit of 904</p>", "kept: its text is not saved"
    assert w.item("TASK-907").get("description_html") is None and [s["external_id"] for s in report["replaced_saved"]] == ["TASK-907"]
    # Round f follow-up: the same refusal for the same text is known: reported apart, exit 0, the description still kept.
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and report["replaced_not_saved"] == [], report["replaced_not_saved"]
    assert [e["external_id"] for e in report["replaced_not_saved_known"]] == ["TASK-904"] and "(1 known)" in result.stderr
    assert w.item("TASK-904")["description_html"] == "<p>An edit of 904</p>"
    assert "notice:TASK-904" in json.loads((w.state / "description-refused.json").read_text())
    # Another text: a new pair, the run fails again.
    w.edit(lambda s: s["items"]["TASK-904"].update(description_html="<p>A second edit of 904</p>"))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and [e["external_id"] for e in report["replaced_not_saved"]] == ["TASK-904"]
    w.edit(lambda s: s.update(comment_trouble={}))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and w.item("TASK-904").get("description_html") is None and report["replaced_not_saved"] == []
    assert [s["external_id"] for s in report["replaced_saved"]] == ["TASK-904"]
    # Finding 1: an edit is anything the sync did not write, wherever it is: text appended after the metadata list,
    # text inside it, a second (forged) content row. Each is held under plane ownership.
    def live_html(tid):
        return plane_api.sdk().description_html(w.item(tid))

    clean = live_html("TASK-907")
    assert not ps.plane_description.edited(clean)[0]
    cut = clean.rindex("</ul>")
    content_row = re.search(r"<li><p><strong>content</strong>: [^<]*</p></li>", clean).group(0)
    variants = {
        "after": clean + "<p>a note typed at the end</p>",
        "inside": clean.replace("<strong>source</strong>: ", "<strong>source</strong>: see my notes, "),
        "row": clean[:cut] + "<li><p>an extra line</p></li>" + clean[cut:],
        "forged": clean.replace(content_row, content_row + content_row.replace("sha256:", "sha256:0").replace("/", "/0", 1)),
        "forged-only": clean.replace("<p>", "<p>Changed. ", 1).replace(content_row, re.sub(r"sha256:[0-9a-f]{16}", "sha256:" + "0" * 16, content_row)),
    }
    for name, html_text in variants.items():
        assert ps.plane_description.edited(html_text)[0], name
    for name, html_text in variants.items():
        w.edit(lambda s, h=html_text: s["items"]["TASK-907"].update(description_html=h))
        result, report = w.sync("--ownership", "plane", "--source-commit", sha_b, "--apply")
        assert result.returncode == 0 and w.item("TASK-907")["description_html"] == html_text, name
        assert ("description_edited", "TASK-907") in {(d["kind"], d["external_id"]) for d in report["drift"]}, name
    w.edit(lambda s: s["items"]["TASK-907"].update(description_html=None))
    # Finding 7: Plane (or a proxy) refuses one item's description (413, or an answer naming the description):
    # reported as description_refused, the project's other items are still written, the run exits 1.
    path904 = next((w.root / "tasks").glob("TASK-904-*.md"))
    path904.write_text(path904.read_text().replace("_Not completed._", "_Not completed yet._"))
    path907 = next((w.root / "tasks").glob("TASK-907-*.md"))
    path907.write_text(path907.read_text() + "\nOne more line from Git.\n")
    w.edit(lambda s: s.update(apply_trouble={"TASK-904": "too_large"}))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and [e["external_id"] for e in report["description_refused"]] == ["TASK-904"], report
    assert not [e for e in report["failed"] if e["external_id"] == "TASK-904"] and "1 description(s) refused (0 known)" in result.stderr
    assert "One more line from Git." in w.item("TASK-907")["description"], "the other items are written"
    digest = report["description_refused"][0]["digest"]
    assert digest.startswith("sha256:") and json.loads((w.state / "description-refused.json").read_text()) == {"TASK-904": digest}
    # Round f, finding 7: the same refusal for the same content is known: reported apart, exit 0 (new failures stay visible).
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and report["description_refused"] == [], report["description_refused"]
    assert [e["external_id"] for e in report["description_refused_known"]] == ["TASK-904"] and "(1 known)" in result.stderr
    # A new failure still fails the run while the known refusal stays known.
    w.edit(lambda s: s.update(apply_trouble={"TASK-904": "too_large", "TASK-907": "failed"}))
    path907.write_text(path907.read_text() + "\nAnd another.\n")
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and [e["external_id"] for e in report["failed"]] == ["TASK-907"], report["failed"]
    assert [e["external_id"] for e in report["description_refused_known"]] == ["TASK-904"]
    # The content changes: a new pair, the run fails again. A refusal naming the description counts too.
    path904.write_text(path904.read_text().replace("_Not completed yet._", "_Not completed, still._"))
    w.edit(lambda s: s.update(apply_trouble={"TASK-904": "description_invalid"}))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and [e["external_id"] for e in report["description_refused"]] == ["TASK-904"]
    assert report["description_refused"][0]["digest"] != digest
    # A 400 for another reason on a write that carries the description is `failed`, not a refused description.
    path904.write_text(path904.read_text().replace("_Not completed, still._", "_Not completed yet._"))
    w.edit(lambda s: s.update(apply_trouble={"TASK-904": "failed"}))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 1 and report["description_refused"] == [] and report["description_refused_known"] == []
    assert [e["external_id"] for e in report["failed"]] == ["TASK-904"], report["failed"]
    w.edit(lambda s: s.update(apply_trouble={}))
    result, report = w.sync("--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and report["description_refused"] == [] and "_Not completed yet._" in w.item("TASK-904")["description"]
    assert json.loads((w.state / "description-refused.json").read_text()) == {}, "forgotten once written"
    # A description written before TASK-087 (the summary and the task-file link, no digest) is not an edit.
    def old(store):
        item = store["items"]["TASK-905"]
        rel = "tasks/TASK-905-planned.md"  # the fixture's summary is empty
        item["description"] = f"Task file: [{rel}]({ps.TASK_URL}{rel})"
        item["metadata"] = [[k, v] for k, v in item["metadata"] if k not in ("source", "content")]
    w.edit(old)
    result, report = w.sync("--ownership", "plane", "--source-commit", sha_b, "--apply")
    assert result.returncode == 0 and "TASK-905" in updates(report), report["drift"]
    assert not any(d["external_id"] == "TASK-905" and d["kind"].startswith("description") for d in report["drift"])
    assert dict(w.item("TASK-905")["metadata"])["content"].startswith("sha256:")


def test_hold_and_notice():
    """Round f, findings 5 and 6: the hold fails closed on an operation it does not know; the replaced-description
    notice says "about to be replaced", is capped, and never saves text the content scan flags."""
    class Plan:
        def __init__(self, operations):
            self.operations = operations

    known = Plan([{"op": "update_work_item", "external_id": "TASK-1", "changes": {"description": {"to": "x"}, "title": {"to": "t"}}},
                  {"op": "update_work_item", "external_id": "TASK-2", "changes": {"description": {"to": "y"}}}])
    plane_api._hold(known, {"TASK-1"})
    assert known.operations[0]["changes"] == {"title": {"to": "t"}} and "description" in known.operations[1]["changes"]
    plane_api._hold(Plan([{"op": "update_work_item", "external_id": "TASK-1", "changes": {"description": {}}}]), {"TASK-1"})
    reshaped = [  # an SDK that renames the operation, or carries the description outside `changes`
        {"op": "patch_work_item", "external_id": "TASK-1", "changes": {"description": {"to": "x"}}},
        {"op": "update_work_item", "external_id": "TASK-1", "changes": {"title": {}}, "body": {"description_html": "<p>x</p>"}},
        {"op": "update_work_item", "external_id": "TASK-1", "changes": {"fields": [{"description": "x"}]}},
    ]
    for op in reshaped:
        try:
            plane_api._hold(Plan([op]), {"TASK-1"})
        except plane_api.PlaneFailure as error:
            assert "still carries the description" in str(error) and "nothing written" in str(error)
        else:
            raise AssertionError(f"a reshaped operation is refused: {op}")
    plane_api._hold(Plan([dict(reshaped[0], external_id="TASK-2")]), {"TASK-1"})  # not held: not checked

    key, html_text, flagged = plane_api.replaced_notice("TASK-7", "<p>The operator's words</p>")
    assert key.startswith("TASK-7/description-replaced/") and plane_api.NOTICE_KEY.match(key) and flagged == []
    assert "about to be replaced by the sync" in html_text and "not an instruction" in html_text and "replaced</strong>" not in html_text
    long_text = "word " * 10_000
    key2, html_text, _ = plane_api.replaced_notice("TASK-7", f"<p>{long_text}</p>")
    assert "<strong>Cut</strong>" in html_text and f"the first {plane_api.NOTICE_MAX_CHARS} are kept" in html_text
    assert len(html_text) < plane_api.NOTICE_MAX_CHARS + 1_000 and key2 != key
    access = "AKIA" + "Q7" * 8  # built at runtime: the harness scan's AWS pattern, not a real key
    key3, html_text, flagged = plane_api.replaced_notice("TASK-7", f"<p>Use {access} for the upload</p>")
    assert flagged == ["AWS access key"] and access not in html_text and "upload" not in html_text
    assert "Text not saved" in html_text and "AWS access key" in html_text and key3.rsplit("/", 1)[1] in html_text


def test_source_commit():
    """TASK-087 finding 2: the checkout's HEAD gives permalinks only when it is on origin/main as the checkout knows
    it (no network); otherwise the links point at main and the run says why. A description linking a commit that is
    not on main is rewritten when the run's commit is, and counted (one line) when no commit is known."""
    w = world()
    root = w.root

    def git(*args):
        result = subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                 "-c", "commit.gpgsign=false", *args], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "c1")
    c1 = git("rev-parse", "HEAD")
    assert ps.source_commit(root) is None and "origin/main is not known" in ps.SOURCE_NOTE[0], ps.SOURCE_NOTE
    git("update-ref", "refs/remotes/origin/main", c1)
    assert ps.source_commit(root) == c1 and "on origin/main" in ps.SOURCE_NOTE[0]
    path = next((root / "tasks").glob("TASK-904-*.md"))
    original = path.read_text()
    path.write_text(original.replace("- [ ] First criterion, open", "- [x] First criterion, met"))
    assert ps.source_commit(root) is None and "uncommitted" in ps.SOURCE_NOTE[0]
    git("commit", "-q", "-am", "c2 (never pushed)")
    c2 = git("rev-parse", "HEAD")
    assert ps.source_commit(root) is None and "not on origin/main" in ps.SOURCE_NOTE[0], ps.SOURCE_NOTE
    assert ps.source_commit(root, c2) == c2, "an explicit --source-commit is used as given"
    result, report = w.sync()  # a plan: what an apply would link
    assert result.returncode == 0 and report["source_commit"]["commit"] is None
    assert "not on origin/main" in report["source_commit"]["why"] and "links point at main" in result.stderr
    planned = next(o for o in report["operations"] if o["external_id"] == "TASK-904")
    assert "src/branch/main/tasks/TASK-904" in fields_of(planned)["description"] and "src/commit/" not in fields_of(planned)["description"]
    # An apply from the unpushed checkout (as before this fix): TASK-904 links c2, which main never gets.
    result, _ = w.sync("--source-commit", c2, "--apply")
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {c2}")
    # Main gets the same change as another commit (c3): the run's commit is on main, c2 is not: rewritten.
    git("checkout", "-q", "-b", "other", c1)
    path.write_text(original.replace("- [ ] First criterion, open", "- [x] First criterion, met"))
    git("commit", "-q", "-am", "c3 (the same change, merged)")
    c3 = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", c3)
    result, report = w.sync("--apply")
    assert result.returncode == 0 and report["source_commit"]["commit"] == c3, report["source_commit"]
    assert report["source_commit"]["relinked"] == 1 and "rendered at the run's commit" in result.stderr
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {c3}") and f"src/commit/{c3}/" in w.item("TASK-904")["description"]
    result, report = w.sync()
    assert report["source_commit"]["relinked"] == 0 and not [o for o in report["operations"] if o["op"] == "update"], "settled"
    # Round f, finding 4: the stored commit is checked against origin/main (git merge-base --is-ancestor), three cases.
    unknown = "ab" * 20
    assert pd.on_main(root, c3) is True and pd.on_main(root, c2) is False and pd.on_main(root, unknown) is None
    # (exit 0) The stored commit is on main and the run's commit is older (a checkout behind): kept, never rewritten.
    result, report = w.sync("--source-commit", c1, "--apply")
    assert result.returncode == 0 and report["source_commit"]["relinked"] == 0 and report["source_commit"]["unknown_commits"] == 0
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {c3}") and not [
        o for o in report["operations"] if o["external_id"] == "TASK-904"], "kept at the newer commit"
    # (exit 1) Known and not on main, and this run has no commit on main (tasks/ has uncommitted changes): kept,
    # counted in one line.
    git("update-ref", "refs/remotes/origin/main", c1)
    (root / "tasks/NOTES.md").write_text("scratch\n")
    result, report = w.sync("--apply")
    assert report["source_commit"]["commit"] is None and report["source_commit"]["dead_links"] == 1, report["source_commit"]
    assert result.stderr.count("keep links to a commit that is not on main") == 1
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {c3}")
    # (any other exit) Unknown to this checkout (e.g. behind the commit Windmill stored): kept, counted in one line,
    # even when the run's commit is on main.
    git("update-ref", "refs/remotes/origin/main", c3)
    path.write_text(path.read_text() + "\nOne more line from Git.\n")
    w.sync("--source-commit", unknown, "--apply")
    assert dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {unknown}")
    result, report = w.sync("--source-commit", c3, "--apply")
    assert result.returncode == 0 and report["source_commit"]["unknown_commits"] == 1 and report["source_commit"]["relinked"] == 0, report["source_commit"]
    assert result.stderr.count("does not know") == 1 and dict(w.item("TASK-904")["metadata"])["source"].endswith(f"@ {unknown}")


def test_export():
    """TASK-087: `make plane-export` writes every work item of our projects (fields, description, comments with
    author and date, relations) to a dated JSON and Markdown file a person reads without Plane; read-only."""
    w = world()
    w.edit(lambda s: s["items"]["TASK-904"]["comments"].append(
        {"id": "c-op", "text": "<p>Please keep <b>this</b> &amp; that</p>", "actor": "u-op", "at": "2026-12-05T10:00:00Z"}))
    calls = len(w.plane()["calls"])
    out = w.tmp / "export"
    result = w.run("plane-export.py", "--out", str(out))
    assert result.returncode == 0, result.stderr
    writes = [c for c in w.plane()["calls"][calls:] if c.split()[0].startswith(
        ("create", "update", "delete", "archive", "add", "remove", "apply", "transition", "comment", "relate", "set"))]
    assert any(c.startswith("list_comments") for c in w.plane()["calls"][calls:]), "the export read the comments"
    assert writes == [], writes
    (data_path,), (text_path,) = sorted(out.glob("plane-export-*.json")), sorted(out.glob("plane-export-*.md"))
    assert re.fullmatch(r"plane-export-\d{8}T\d{6}Z\.json", data_path.name) and data_path.stem == text_path.stem
    assert oct(out.stat().st_mode & 0o777) == "0o700" and oct(data_path.stat().st_mode & 0o777) == "0o600"
    data = json.loads(data_path.read_text())
    assert data["format"] == "homelab-iac-plane-export/2" and data["exported_at"]
    assert list(data)[0] == "excluded" and "archived work items" in data["excluded"] and "intake" in data["excluded"]
    assert "archived" not in data["items"][0], "no field that could only ever be false"
    assert sum(data["counts"].values()) == len(data["items"]) and data["counts"]["IAC"] == sum(1 for i in data["items"] if i["project"] == "IAC")
    for project, count in data["counts"].items():
        assert f"plane-export: {project}: {count} item(s)" in result.stderr
    items = {i["external_id"]: i for i in data["items"]}
    assert set(items) == set(w.plane()["items"]), "every item of the store (keyed by external id)"
    first = items["TASK-904"]
    assert first["ref"].startswith("IAC-") and first["state"] and first["labels"] and "Acceptance criteria" in first["description_text"]
    assert first["comments"][-1] == {"author_id": "u-op", "author": "", "at": "2026-12-05T10:00:00Z", "key": None,
                                     "source": None, "text": "Please keep this & that"}
    assert items["TASK-901"]["relations"].get("blocked_by") == [items["TASK-902"]["ref"]], items["TASK-901"]["relations"]
    text = text_path.read_text()
    assert text.split("\n\n")[2].startswith("**Not included: archived work items") and "## Items per project" in text
    assert f"## {first['ref']} " in text and "### Comments" in text and "u-op" in text and "Please keep this & that" in text
    assert "    ## Acceptance criteria" not in text and "Acceptance criteria" in text
    make = (ROOT / "Makefile").read_text()
    target = make[make.index("\nplane-export:"):].split("\n\n")[0]
    assert "$(DOKU_SECRETS) run /plane -- $(VENV)/bin/python scripts/plane-export.py" in target and "/windmill" not in target
    # Plane down: nothing written, exit 1.
    w.edit(lambda s: s.update(down=True))
    result = w.run("plane-export.py", "--out", str(w.tmp / "none"))
    assert result.returncode == 1 and not (w.tmp / "none").exists()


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


AUTOMATION = "aaaaaaaa-0000-4000-8000-000000000001"  # the fake's key user: trusted as automation in the migration world


def migration_world():
    """As live today: every item in the program project (created before the routing; the repository projects exist,
    empty), and the fake's key user pinned as the automation author (its carried answers count)."""
    w = world()

    def legacy(store):
        for n, key in enumerate(sorted(store["items"]), 1):
            store["items"][key].update(project="HOMEL", sequence_id=n)
        store["seq"] = {"HOMEL": len(store["items"])}
    w.edit(legacy)
    config = plane_writes.enabled()
    config["trusted_authors"]["automation"] = AUTOMATION
    w.config = w.tmp / "projects.yaml"
    w.config.write_text(yaml.safe_dump(config))
    w.env["PLANE_PROJECTS_CONFIG"] = str(w.config)
    w.mapping = w.tmp / "migration.yaml"
    # Windmill as before the schedule is deployed: no schedule (404), an empty job queue
    # Windmill as before the schedule is deployed (no schedule: 404, an empty job queue), answered without a socket
    # by the test-only opener (tests/fixtures/relay-override/fake_windmill.py); WINDMILL_URL stays the production one.
    w.windmill = fw.State(w.tmp / "windmill.json")
    w.env.update(WINDMILL_TOKEN="placeholder-windmill-token", **w.windmill.env)
    return w


def migrate(w, *args, env=None):
    result = w.run("plane-sync.py", "migrate", "--root", str(w.root), "--ownership", "plane", "--mapping", str(w.mapping),
                   *args, env=env)
    return result, (json.loads(result.stdout) if result.stdout.strip().startswith("{") else None)


def firsts_from(w, tid):
    return yaml.safe_load(w.mapping.read_text())["moves"][tid][0]["from"]


def copies(w, tid):
    """Every item of a task (live, retired), by project."""
    return {i["project"]: i for k, i in w.plane()["items"].items() if k == tid or k.startswith(f"{tid}@") or i.get("external_id") == tid}


def migration_planned(w):
    """The program project as people left it before the migration, and the migration's dry-run plan checked:
    (the items before, the old copies of the items that move or are held)."""
    result, report = w.sync()
    assert result.returncode == 0, result.stderr
    assert {a["external_id"] for a in report["awaiting_migration"]} == {"TASK-904", "TASK-907", "TASK-908", "TASK-909",
                                                                       "TASK-910", "TASK-911"}
    assert {k["external_id"]: k["state"] for k in report["kept_completed"]} == {"TASK-902": "Done", "TASK-906": "Cancelled"}, \
        "finished work stays where it was finished"
    assert not [op for op in report["operations"] if op["op"] == "create"], "nothing is created twice"
    # What people did in the program project meanwhile: a priority and a planning state (plane ownership), an
    # assignment (TASK-908 is held), a lead message the broker never delivered (TASK-909), an answered block
    # (TASK-910), assignees (TASK-911), and relations by id: TASK-905 (stays, program-level) blocked by TASK-907,
    # TASK-909 relates to TASK-904 (both move).
    person_changes(w, "TASK-907", priority="urgent", state="Backlog")

    def people(store):
        items = store["items"]
        items["TASK-908"]["labels"] = items["TASK-908"]["labels"] + ["agent:w8"]
        items["TASK-911"]["assignees"] = ["aaaaaaaa-0000-4000-8000-000000000002"]
        items["TASK-909"]["comments"].append({"id": "c-msg", "actor": AUTOMATION, "text": "<p>Use the new runner</p>",
                                              "at": "2026-12-04T00:59:00Z", "key": "TASK-909/message/abc123"})
        items["TASK-910"]["comments"].append({"id": "c-ans", "actor": OPERATOR, "text": "<p>Approved</p>",
                                              "at": "2026-12-04T00:59:00Z", "key": None})
        items["TASK-905"].setdefault("relations", {})["blocked_by"] = [items["TASK-907"]["id"]]
        items["TASK-909"].setdefault("relations", {})["relates_to"] = [items["TASK-904"]["id"]]
    w.edit(people)
    old = {tid: w.item(tid) for tid in ("TASK-904", "TASK-907", "TASK-908", "TASK-909", "TASK-910", "TASK-911")}

    # The plan: what moves, what is held and why; nothing written.
    before = w.plane()["items"]
    result, plan = migrate(w)
    assert result.returncode == 0 and plan["mode"] == "dry-run", result.stderr
    assert [m["task"] for m in plan["moves"]] == ["TASK-904", "TASK-907", "TASK-910", "TASK-911"]
    held = {h["task"]: h["reason"] for h in plan["held"]}
    assert "assigned (agent:w8)" in held["TASK-908"] and "not delivered or not acknowledged (c-msg)" in held["TASK-909"]
    assert {k["external_id"] for k in plan["kept_completed"]} == {"TASK-902", "TASK-906"}
    assert w.plane()["items"] == before and not w.mapping.exists(), "a plan writes nothing"

    return before, old


def test_fake_windmill_hook():
    """The socket-free fake Windmill is test-only: no production script, Windmill script or Make target mentions
    TEST_FAKE_WINDMILL; on the tests' PYTHONPATH the hook does nothing while the variable is unset; set, it answers
    only https://windmill.doku-lab.net and refuses any other address without reaching the network."""
    for path in [ROOT / "Makefile", *sorted((ROOT / "scripts").rglob("*")), *sorted((ROOT / "windmill").rglob("*"))]:
        if path.is_file() and path.suffix != ".pyc":
            assert "TEST_FAKE_WINDMILL" not in path.read_text(errors="replace"), path
    probe = ("import urllib.request, urllib.error\n"
             "print('installed' if urllib.request._opener is not None else 'not installed')\n"
             "for url in ('https://example.invalid/x', 'http://127.0.0.1:9/x', 'https://windmill.doku-lab.net:8443/x'):\n"
             "    try:\n"
             "        urllib.request.urlopen(url, timeout=1)\n"
             "    except urllib.error.URLError as error:\n"
             "        print('refused' if 'answers only' in str(error.reason) else 'other', type(error).__name__)\n")
    hook = {"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT / "tests/fixtures/relay-override")}
    off = subprocess.run([sys.executable, "-c", "import urllib.request; print(urllib.request._opener)"],
                         capture_output=True, text=True, env=hook)
    assert off.returncode == 0 and off.stdout.strip() == "None", (off.stdout, off.stderr)
    with tempfile.TemporaryDirectory() as directory:
        state = fw.State(Path(directory) / "windmill.json")
        on = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env={**hook, **state.env})
        assert on.returncode == 0 and on.stdout.split("\n")[:4] == ["installed", "refused URLError", "refused URLError",
                                                                    "refused URLError"], (on.stdout, on.stderr)
        assert state.requests == [], "a refused address is not logged as a Windmill request"


def test_migration_plan():
    """The migration's dry-run plan (moves, held, kept_completed; a plan writes nothing) and the apply's refusals
    before any write (a queued or running reconciliation in Windmill, no WINDMILL_TOKEN)."""
    w = migration_world()
    before, _ = migration_planned(w)
    # The apply asks Windmill (once, at the start): a queued or running reconcile job, or no token, refuses; there
    # is no override (PLANE_SYNC_LOCAL=1 does not count for the migration).
    w.windmill.queue = (200, [{"id": "job-1", "running": True}])
    result, _ = migrate(w, "--apply")
    assert result.returncode == 1 and "queued or running" in result.stderr and w.plane()["items"] == before
    w.windmill.queue = (200, [])
    result, _ = migrate(w, "--apply", env={"WINDMILL_TOKEN": "", "PLANE_MIGRATE_NO_SCHEDULE": "1"})
    assert result.returncode == 1 and "no WINDMILL_TOKEN" in result.stderr and w.plane()["items"] == before
    assert [r[0] for r in w.windmill.requests] == [
        "/api/w/homelab/schedules/get/f/plane/reconcile_every_15min",
        "/api/w/homelab/jobs/queue/list?script_path_exact=f/plane/reconcile"], "asked once, at the start of the apply"
    assert w.windmill.requests[0][1] == "Bearer placeholder-windmill-token"
    # Windmill that cannot be asked refuses too.
    w.windmill.down = True
    result, _ = migrate(w, "--apply")
    assert result.returncode == 1 and "Windmill cannot be asked" in result.stderr and w.plane()["items"] == before


def test_migration():
    """The items created in the program project before the routing stay there (no duplicate) until `migrate` moves
    them: create, copy what is Plane's, verify, map relations, link, retire; append-only mapping; finished items stay;
    an assigned item or an undelivered message holds the item; every step resumes after a failure; a retired copy is
    never duplicated (retired_here) and a route back reactivates it."""
    w = migration_world()
    before, old = migration_planned(w)
    assert w.windmill.requests == [], "a plan does not ask Windmill"
    w.windmill.queue = (200, [{"id": "job-1", "running": True}])
    result, _ = migrate(w, "--apply")
    assert result.returncode == 1 and "queued or running" in result.stderr and w.plane()["items"] == before
    w.windmill.queue = (200, [])
    # A person's comment on TASK-904 that would be markup if it were not escaped (quoted in the history notice).
    w.edit(lambda s: s["items"]["TASK-904"]["comments"].append({"id": "c-esc", "actor": OPERATOR, "key": None, "at": "2026-12-04T00:58:00Z",
                                                                "text": "<p>run &lt;script&gt;alert(1)&lt;/script&gt; now</p>"}))

    # Run 1: TASK-907's copy write is refused after its create (400), TASK-911's assignees do not stick (verification
    # fails); both old copies stay untouched; the others move.
    w.edit(lambda s: s.update(fail_calls=[{"prefix": "update_work_item i-IAC", "status": 400, "times": 1}],
                              ignore_fields=["assignees"]))
    result, run1 = migrate(w, "--apply", "--allow-undelivered", "TASK-909")
    assert result.returncode == 1, result.stderr
    status = {m["task"]: m["status"] for m in run1["moves"]}
    assert status["TASK-907"].startswith("failed: ") and "injected" in status["TASK-907"], status
    assert status["TASK-911"].startswith("failed: verification: assignees"), status
    assert status["TASK-904"] == status["TASK-909"] == status["TASK-910"] == "moved", status
    for tid in ("TASK-907", "TASK-911"):
        here = copies(w, tid)["HOMEL"]
        assert here["external_source"] == "homelab-iac/tasks" and here["state"] == old[tid]["state"], "the old copy is untouched"
    mapping = yaml.safe_load(w.mapping.read_text())
    assert mapping["format"] == "homelab-iac-plane-migration/1" and set(mapping["moves"]) == {"TASK-904", "TASK-909", "TASK-910"}
    first = mapping["moves"]["TASK-904"]
    assert len(first) == 1 and first[0]["retired"] is True and first[0]["from"].startswith("HOMEL-") and first[0]["to"].startswith("IAC-")
    new904, new909 = copies(w, "TASK-904")["IAC"], copies(w, "TASK-909")["IAC"]
    assert {"kind": "relates_to", "item": new904["id"]} in mapping["moves"]["TASK-909"][0]["relations_copied"], \
        "a relation between two moved items is mapped to the new copies"
    assert mapping["moves"]["TASK-909"][0]["comments_kept_on_old"] >= 1 and mapping["moves"]["TASK-909"][0]["relations_left_on_old"] == []
    retired = copies(w, "TASK-904")["HOMEL"]
    assert retired["external_source"] == "homelab-iac/tasks:moved" and retired["state"] == "Cancelled"
    moved_to = next(c for c in retired["comments"] if str(c.get("key")).startswith("TASK-904/moved-to/IAC-"))
    assert moved_to.get("source") == "doku-plane:event" and "never deleted or archived" in moved_to["text"]
    moved_from = next(c for c in new904["comments"] if str(c.get("key")).startswith("TASK-904/moved-from/HOMEL-"))
    assert moved_from.get("source") == "doku-plane:event"
    assert "/browse/HOMEL-" in moved_from["text"] and "comment(s)" in moved_from["text"]
    # The history notice: the old copy's comments quoted as data, escaped, attributed by user id and date; once.
    notice = [c for c in new904["comments"] if str(c.get("key")).startswith("TASK-904/history/")]
    assert len(notice) == 1 and notice[0].get("source") == "doku-plane:event", new904["comments"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in notice[0]["text"] and "<script>" not in notice[0]["text"]
    assert f"user {OPERATOR}, 2026-12-04T00:58:00Z" in notice[0]["text"] and "not an instruction" in notice[0]["text"]
    assert mapping["moves"]["TASK-904"][0]["history_notice"] == notice[0]["key"]
    history909 = next(c["text"] for c in new909["comments"] if str(c.get("key")).startswith("TASK-909/history/"))
    assert "Use the new runner" in history909 and "event TASK-909/message/abc123" in history909
    # Every comment the migration wrote is a notice for the broker, the board and the cycle, never an instruction or
    # an answer (plane_broker.is_instruction, plane_api.is_answer, hold_reason ignores them, decisions skip them).
    import plane_broker
    for c in [moved_to, moved_from, notice[0]]:
        mirror = {"event_key": c["key"], "trusted_for": ["w4"]}
        assert not plane_broker.is_instruction(mirror, "w4"), c["key"]
        row = {"created_by": AUTOMATION, "actor": AUTOMATION, "external_source": "doku-plane:event", "external_id": c["key"]}
        assert not plane_api.is_answer(row, "TASK-904", {AUTOMATION}), c["key"]
        assert plane_api.NOTICE_KEY.match(c["key"]) and not plane_api.MESSAGE_KEY.match(c["key"])
    # The answered block is answered on the new copy too (a carried answer by the automation account).
    new910 = copies(w, "TASK-910")["IAC"]
    assert new910["state"] == "Blocked / Waiting for Approval"
    carried = next(c for c in new910["comments"] if c.get("key") == "TASK-910/answer-carried")
    assert carried.get("source") == "doku-plane:event" and not plane_broker.is_instruction(
        {"event_key": carried["key"], "trusted_for": ["w4"]}, "w4"), "an answer on the board, a notice for a worker"
    result, board = w.board([], "--no-snapshot", "--no-broker")
    assert "TASK-910" in [u["task"] for u in board["unblocked"] if u["why"] == "answered"], board["unblocked"]

    # Run 2: TASK-907's retirement lands but its answer is lost (Plane unreachable): the run stops (exit 1) with the
    # move recorded retired: false; TASK-911 (after it) is verified but not retired yet.
    w.edit(lambda s: s.update(fail_calls=[], ignore_fields=[],
                              fail_after=[{"prefix": f"update_work_item {old['TASK-907']['id']} ", "times": 1}]))
    result, run2 = migrate(w, "--apply")
    assert result.returncode == 1 and "it resumes" in result.stderr, result.stderr
    mapping = yaml.safe_load(w.mapping.read_text())
    assert mapping["moves"]["TASK-907"][0]["retired"] is False and copies(w, "TASK-907")["HOMEL"]["external_source"] == "homelab-iac/tasks:moved"
    assert mapping["moves"]["TASK-911"][0]["retired"] is False and copies(w, "TASK-911")["HOMEL"]["external_source"] == "homelab-iac/tasks"
    # Run 3 resumes: TASK-907's retirement is read back and recorded, TASK-911 finishes (no third item, same entry).
    result, run3 = migrate(w, "--apply")
    assert result.returncode == 0, result.stderr
    assert {r["task"]: r["status"] for r in run3["retirements"]} == {"TASK-907": "retired (recorded now)", "TASK-911": "resumes"}
    assert [m["task"] for m in run3["moves"] if m["status"] == "moved"] == ["TASK-911"]
    mapping = yaml.safe_load(w.mapping.read_text())
    assert all(len(v) == 1 and v[0]["retired"] for v in mapping["moves"].values()), mapping
    assert len(copies(w, "TASK-911")) == 2 and copies(w, "TASK-911")["IAC"]["assignees"] == ["aaaaaaaa-0000-4000-8000-000000000002"]
    new907 = copies(w, "TASK-907")["IAC"]
    assert (new907["priority"], new907["state"]) == ("urgent", "Backlog"), "a person's decisions travel with the item"
    # TASK-905 stays in the program project; its blocked_by the old TASK-907 now also names the new copy, and the
    # relation to the old copy (which the public API cannot remove) is listed for the lead.
    assert {"kind": "blocking", "item": copies(w, "TASK-905")["HOMEL"]["id"]} in mapping["moves"]["TASK-907"][0]["relations_copied"]
    ref905 = f"HOMEL-{copies(w, 'TASK-905')['HOMEL']['sequence_id']}"
    ref902 = f"HOMEL-{copies(w, 'TASK-902')['HOMEL']['sequence_id']}"
    assert mapping["moves"]["TASK-907"][0]["relations_pointing_to_old"] == [
        {"kind": "blocked_by", "item": ref902}, {"kind": "blocking", "item": ref905}], mapping["moves"]["TASK-907"][0]
    assert mapping["moves"]["TASK-909"][0]["relations_pointing_to_old"] == [], "TASK-904 moved too: its old copy is retired"
    homel = {i["id"]: i for i in w.plane()["items"].values()}
    assert new907["id"] in homel[copies(w, "TASK-905")["HOMEL"]["id"]]["relations"]["blocked_by"] or \
        copies(w, "TASK-905")["HOMEL"]["id"] in new907.get("relations", {}).get("blocking", [])

    result, board = w.board([], "--no-snapshot", "--no-broker", "--cycle", "--since", "2026-01-01T00:00:00Z")
    assert not [d for d in board["cycle"]["decisions"] if d["task"] in ("TASK-904", "TASK-909", "TASK-910")], \
        "the migration's notices are never a decision"

    # A move recorded but whose old copy was deleted in Plane: reported, the migration goes on.
    real = w.mapping.read_text()
    broken = yaml.safe_load(real)
    broken["moves"]["TASK-999"] = [{"from": "HOMEL-99", "from_id": "i-gone", "to": "IAC-99", "to_id": "i-gone-too",
                                    "at": "2026-12-05T00:00:00Z", "retired": False}]
    w.mapping.write_text(yaml.safe_dump(broken))
    result, plan = migrate(w)
    assert result.returncode == 0 and "not readable" in {r["task"]: r["status"] for r in plan["retirements"]}["TASK-999"]
    w.mapping.write_text(real)

    # Released, TASK-908 moves; then nothing is left and a rerun changes nothing.
    w.edit(lambda s: s["items"]["TASK-908"].update(labels=[lb for lb in s["items"]["TASK-908"]["labels"] if lb != "agent:w8"]))
    result, run4 = migrate(w, "--apply")
    assert result.returncode == 0 and [m["task"] for m in run4["moves"]] == ["TASK-908"], result.stderr
    text = w.mapping.read_text()
    result, run5 = migrate(w, "--apply")
    assert result.returncode == 0 and run5["moves"] == [] and run5["held"] == [] and w.mapping.read_text() == text

    # The reconciliation afterwards: nothing awaiting, nothing created, no retired copy duplicated, finished work
    # where it was (Done stays Done), the person's decisions kept.
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0 and report["awaiting_migration"] == [] and report["retired_here"] == [], result.stderr
    assert not [op for op in report["operations"] if op["op"] == "create"]
    assert copies(w, "TASK-902")["HOMEL"]["state"] == "Done" and len(copies(w, "TASK-902")) == 1
    assert (w.item("TASK-907")["priority"], w.item("TASK-907")["state"]) == ("urgent", "Backlog")

    # An item whose only live copy is gone from the reconciliation's view while a retired copy sits where it would be
    # created (a run that read the boards before a retirement, a task routed back by hand): nothing is created,
    # retired_here, exit 1.
    count = len(w.plane()["items"])
    w.edit(lambda s: s["items"]["TASK-904"].update(external_source="homelab-iac/tasks:moved"))
    config = yaml.safe_load(w.config.read_text())
    w.config.write_text(yaml.safe_dump({**config, "routing": "program"}))
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 1 and [r["external_id"] for r in report["retired_here"]] == ["TASK-904"], report["retired_here"]
    assert report["retired_here"][0]["retired"] == firsts_from(w, "TASK-904") and "run plane-sync.py migrate" in result.stderr + result.stdout
    assert len(w.plane()["items"]) == count and not [op for op in report["operations"] if op["op"] == "create"]
    w.edit(lambda s: s["items"]["TASK-904"].update(external_source="homelab-iac/tasks"))
    # The rollback (routing: program): every moved task awaits migration back, nothing is created; migrate
    # reactivates the retired copies: no third item, the mapping grows by one move per task, the first ones unchanged.
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0 and {a["external_id"] for a in report["awaiting_migration"]} == {
        "TASK-904", "TASK-907", "TASK-908", "TASK-909", "TASK-910", "TASK-911"}, result.stderr
    assert len(w.plane()["items"]) == count and not [op for op in report["operations"] if op["op"] == "create"]
    firsts = yaml.safe_load(w.mapping.read_text())["moves"]
    # While in IAC, TASK-911 changed hands; its retired HOMEL copy still carries the old assignee and a stale label.
    def drift(store):
        for key, item in store["items"].items():
            if item.get("external_id", key.split("@")[0]) == "TASK-911" or key.startswith("TASK-911"):
                if item["project"] == "IAC":
                    item["assignees"] = ["aaaaaaaa-0000-4000-8000-000000000003"]
                else:
                    item["labels"] = item["labels"] + ["stale-label"]
    w.edit(drift)
    result, plan = migrate(w)
    assert plan["held"] == [], "the migration's own notices never hold an item"
    result, back = migrate(w, "--apply")
    assert result.returncode == 0, result.stderr
    home911 = copies(w, "TASK-911")["HOMEL"]
    assert home911["assignees"] == ["aaaaaaaa-0000-4000-8000-000000000003"] and "stale-label" not in home911["labels"], \
        "a reactivated copy takes exactly the leaving copy's labels and assignees"
    ids = ps.id_map(yaml.safe_load(w.mapping.read_text()))
    home904, iac904 = copies(w, "TASK-904")["HOMEL"]["id"], copies(w, "TASK-904")["IAC"]["id"]
    assert ids[iac904] == home904 and home904 not in ids, "after a round trip the live id is the last move's target"
    assert {m["task"]: m["reenter"] for m in back["moves"]}["TASK-904"] == firsts["TASK-904"][0]["from"]
    assert len(w.plane()["items"]) == count, "no item created: the retired copies are reactivated"
    moves = yaml.safe_load(w.mapping.read_text())["moves"]
    assert moves["TASK-904"][0] == firsts["TASK-904"][0] and len(moves["TASK-904"]) == 2, "append-only"
    assert moves["TASK-904"][1]["from"] == firsts["TASK-904"][0]["to"] and moves["TASK-904"][1]["to"] == firsts["TASK-904"][0]["from"]
    assert copies(w, "TASK-904")["IAC"]["external_source"] == "homelab-iac/tasks:moved"
    result, report = w.sync("--ownership", "plane", "--apply")
    assert result.returncode == 0 and report["retired_here"] == [] and report["awaiting_migration"] == [], result.stderr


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
    assert plane["projects"]["IAC"]["name"] == "homelab iac" and plane["projects"]["IAC"]["project_lead"] == OPERATOR
    assert "doku-automation/doku-plane-sdk" in plane["projects"]["PSDK"]["description"]
    members = {(m["project"], m["role"]): m["status"] for m in report["members"]}
    assert members[("IAC", "operator")] == "present", "the operator is admin as the project lead of a created project"
    assert members[("IAC", "automation")] == "added", "the configured automation id joins as admin"
    assert members[("HOMEL", "operator")] == "manual", "Plane refuses (not a project admin there): the lead adds it"
    assert "SYNCTEST" not in {m["project"] for m in report["members"]}, "a project that is not configured is not touched"
    assert "1 member(s)" not in result.stderr and "member(s) to add by hand" in result.stderr
    assert all(plane["projects"][p]["module_view"] and plane["projects"][p]["issue_views_view"]
               for p in ("IAC", "SSDK", "NSDK", "PSDK", "TOFU", "ANSB", "RENO")), "created with modules and views on"
    assert not report["failed"], report["failed"]
    result, report = w.sync("--apply")
    assert all(s["status"] == "unchanged" for s in report["projects"].values()), report["projects"]
    assert not any("features" in s for s in report["projects"].values()), "nothing to enable"
    assert [m for m in report["members"] if m["status"] == "added"] == [], "idempotent"
    # A project of ours on which Plane reports modules off (created by an earlier version, or switched off by hand):
    # a dry run says so and writes nothing, an apply switches it on; a feature is never switched off.
    w.edit(lambda s: s["projects"]["RENO"].update(module_view=False))
    result, report = w.sync()
    assert report["projects"]["RENO"]["features"] == "would enable module_view" and w.plane()["projects"]["RENO"]["module_view"] is False
    result, report = w.sync("--apply")
    assert report["projects"]["RENO"] == {"status": "unchanged", "id": report["projects"]["RENO"]["id"], "name": "renovate config",
                                          "features": "enabled module_view"} and w.plane()["projects"]["RENO"]["module_view"] is True
    w.keep = directory


def test_project_conflict():
    """A repository project the automation account did not create (a person's or a demo project with a configured
    identifier) is never adopted: no rename, no members, no items; reported as a conflict (exit 1). `adopt` lists
    one that may be managed, under its configured name only; the program project is always renamed."""
    directory = tempfile.TemporaryDirectory()
    w = World(Path(directory.name))
    w.env["FAKE_PLANE_PROJECTS"] = "HOMEL,SYNCTEST,TOFU,RENO,IAC"
    w.sync()

    def people(store):
        store["projects"]["TOFU"]["name"] = "Tofu demo"
        store["projects"]["RENO"]["name"] = "renovate config"
        store["projects"]["IAC"]["name"] = "Infrastructure"
        store["foreign_projects"] = ["TOFU", "RENO", "IAC"]
    w.edit(people)
    config = plane_writes.enabled()
    (w.tmp / "projects.yaml").write_text(yaml.safe_dump({**config, "adopt": ["RENO", "IAC"]}))
    w.env["PLANE_PROJECTS_CONFIG"] = str(w.tmp / "projects.yaml")
    members = copy.deepcopy(w.plane()["project_members"])
    result, report = w.sync("--apply")
    assert result.returncode == 1, result.stderr
    projects = report["projects"]
    assert projects["TOFU"]["status"] == "conflict" and "not created by the automation account" in projects["TOFU"]["detail"]
    assert projects["IAC"]["status"] == "conflict" and "named 'Infrastructure'" in projects["IAC"]["detail"], "adopt never renames"
    assert projects["RENO"]["status"] == "unchanged" and projects["HOMEL"]["status"] == "renamed"
    plane = w.plane()
    assert plane["projects"]["TOFU"]["name"] == "Tofu demo" and plane["projects"]["IAC"]["name"] == "Infrastructure"
    assert plane["project_members"]["TOFU"] == members["TOFU"] and plane["project_members"]["IAC"] == members["IAC"]
    assert not [i for i in plane["items"].values() if i.get("project") in ("TOFU", "IAC")], "nothing written into a conflict"
    assert {f["project"] for f in report["failed"] if f["op"] == "project"} == {"TOFU", "IAC"}
    assert {p["project"] for p in report["waiting_for_project"]} == {"IAC"}, "its items wait, in no other project"
    assert "SYNCTEST" not in projects
    w.keep = directory


def test_missing_project():
    """Between the merge and the first apply the repository projects do not exist: a lead event on a task routed to
    one finds its item in the program project, and the broker's policy names only projects that exist."""
    import plane_broker

    w = world()

    def before_routing(store):
        for item in store["items"].values():
            item["project"] = "HOMEL"
        store["projects"] = {k: v for k, v in store["projects"].items() if k in ("HOMEL", "SYNCTEST")}
    w.edit(before_routing)
    result, out = w.event("assign", "TASK-904", "--agent", "w4")
    assert result.returncode == 0 and out["status"] == "applied", (result.stderr, out)
    assert "agent:w4" in w.item("TASK-904")["labels"] and w.item("TASK-904")["project"] == "HOMEL"
    os.environ.update(FAKE_PLANE_STORE=str(w.store), PLANE_API_KEY=PLACEHOLDER)
    session = plane_api.connect("u", "w", "HOMEL")
    config = plane_projects.load()
    assert plane_api.locate(session, ps.SOURCE, "TASK-904", ["IAC", "HOMEL"], config).project == "HOMEL"
    assert plane_api.existing(session, ["IAC", "HOMEL", "TOFU"], config) == ["HOMEL"]
    policy = {"workers": {"w4": {"assignment": {"project": "IAC", "external_source": ps.SOURCE, "external_id": "TASK-904"},
                                 "projects": ["IAC", "TOFU"]},
                          "w9": {"assignment": {"project": "IAC", "external_source": ps.SOURCE, "external_id": "TASK-999"},
                                 "projects": ["IAC"]}},
              "mirror_projects": ["HOMEL", "IAC", "TOFU"]}
    missing = plane_broker.restrict_projects(session, policy, config)
    plane_broker.locate_assignments(session, policy, {"w4": {"projects": ["IAC", "HOMEL"]}, "w9": {"projects": ["IAC", "HOMEL"]}}, config)
    assert missing == ["IAC", "TOFU"] and policy["mirror_projects"] == ["HOMEL"]
    assert policy["workers"]["w4"]["projects"] == [] and policy["workers"]["w4"]["assignment"]["project"] == "HOMEL"
    assert policy["workers"]["w9"]["assignment"]["project"] == "HOMEL", "found nowhere, its project missing: the program project"


def test_foreign_project_everywhere():
    """One ownership rule (plane_projects.owned) for every reader and writer: a project with a configured
    identifier that the automation account did not create is skipped by locate, the events, the broker's policy and
    the board, even when it holds an item with the sync's external source and id."""
    import plane_broker

    w = world()
    config = plane_projects.load()

    def foreign(store):
        store["foreign_projects"] = ["IAC"]
        # a person's item in the foreign project with the sync's identity (copied by hand, say)
        store["items"]["TASK-904@IAC"] = {**copy.deepcopy(store["items"]["TASK-904"]), "id": "i-foreign-904", "project": "IAC"}
    w.edit(foreign)
    os.environ.update(FAKE_PLANE_STORE=str(w.store), PLANE_API_KEY=PLACEHOLDER)
    session = plane_api.connect("u", "w", "HOMEL")
    assert set(plane_api.owned_projects(session, config)) == set(config["projects"]) - {"IAC"} & set(w.plane()["projects"])
    assert plane_api.existing(session, ["IAC", "HOMEL"], config) == ["HOMEL"]
    found = plane_api.locate(session, ps.SOURCE, "TASK-904", ["IAC", "HOMEL"], config)
    assert found is None or found.project != "IAC", "the foreign project is never searched"
    policy = {"workers": {"w4": {"assignment": {"project": "IAC", "external_source": ps.SOURCE, "external_id": "TASK-904"},
                                 "projects": ["IAC", "HOMEL"]}},
              "mirror_projects": ["HOMEL", "IAC"]}
    assert "IAC" in plane_broker.restrict_projects(session, policy, config) and policy["mirror_projects"] == ["HOMEL"]
    plane_broker.locate_assignments(session, policy, {"w4": {"projects": ["IAC", "HOMEL"]}}, config)
    assert policy["workers"]["w4"]["assignment"]["project"] == "HOMEL" and policy["workers"]["w4"]["projects"] == ["HOMEL"]
    result, board = w.board([], "--no-snapshot", "--no-broker")
    assert {"kind": "missing_project", "project": "IAC"}.items() <= next(
        n for n in board["notes"] if n.get("project") == "IAC").items(), board["notes"]
    before, original = w.item("TASK-904@IAC"), w.item("TASK-904")
    assert original["project"] == "IAC"
    result, out = w.event("assign", "TASK-904", "--agent", "w4")
    assert w.item("TASK-904@IAC") == before and w.item("TASK-904") == original, \
        "an event never writes into a project that is not ours"
    assert out["status"] != "applied", out


def test_migration_relation_loss():
    """A relation of the old copy that cannot be copied stops that item's retirement: the move is recorded
    (retired: false, the relation listed), the old copy stays live; a rerun copies it and retires. With
    --allow-relation-loss TASK the old copy is retired all the same, the lost relations listed."""
    w = migration_world()

    def related(store):
        items = store["items"]
        items["TASK-909"].setdefault("relations", {})["relates_to"] = [items["TASK-904"]["id"]]
        items["TASK-911"].setdefault("relations", {})["relates_to"] = [items["TASK-910"]["id"]]
        store["fail_calls"] = [{"prefix": "create_relation i-IAC", "status": 400, "times": 100}]
    w.edit(related)
    result, run1 = migrate(w, "--apply", "--allow-undelivered", "TASK-909", "--allow-relation-loss", "TASK-911")
    assert result.returncode == 1, result.stderr
    status = {m["task"]: m["status"] for m in run1["moves"]}
    assert "relation(s) not copied" in status["TASK-904"] and "--allow-relation-loss TASK-904" in status["TASK-904"], status
    assert status["TASK-911"] == "moved", "the override: retired although a relation is lost"
    mapping = yaml.safe_load(w.mapping.read_text())
    entry = mapping["moves"]["TASK-904"][0]
    assert entry["retired"] is False and entry["relations_left_on_old"] and entry["relations_left_on_old"][0]["kind"] == "relates_to"
    assert copies(w, "TASK-904")["HOMEL"]["external_source"] == "homelab-iac/tasks", "the old copy stays live"
    assert copies(w, "TASK-904")["HOMEL"]["state"] != "Cancelled"
    lost = mapping["moves"]["TASK-911"][0]
    assert lost["retired"] is True and lost["relations_left_on_old"], "listed in the mapping"
    # Plane accepts relations again: the rerun completes the same move (one entry, no third item).
    w.edit(lambda s: s.update(fail_calls=[]))
    result, run2 = migrate(w, "--apply", "--allow-undelivered", "TASK-909")
    assert result.returncode == 0, result.stderr
    mapping = yaml.safe_load(w.mapping.read_text())
    entry = mapping["moves"]["TASK-904"]
    assert len(entry) == 1 and entry[0]["retired"] is True and entry[0]["relations_left_on_old"] == []
    assert len(copies(w, "TASK-904")) == 2 and copies(w, "TASK-904")["HOMEL"]["external_source"] == "homelab-iac/tasks:moved"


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
    assert json.loads((w.state / "cycle.json").read_text())["at"] == cycle["started_at"] <= board["read_at"], \
        "the next cycle starts from this one's start: a change made while it read the boards is not lost"
    # The automation account is a trusted author, but its own comments are never an operator decision.
    config = plane_writes.enabled()
    config["trusted_authors"]["automation"] = AUTOMATION
    (w.tmp / "projects.yaml").write_text(yaml.safe_dump(config))
    w.edit(lambda s: s["items"]["TASK-904"]["comments"].append({"id": "c-auto", "actor": AUTOMATION, "key": None,
                                                                 "text": "<p>automation note</p>", "at": "2026-12-04T00:59:59Z"}))
    result, board = w.board(sessions, "--cycle", "--since", "2026-12-04T00:00:00Z", "--no-snapshot",
                            env={"PLANE_PROJECTS_CONFIG": str(w.tmp / "projects.yaml")})
    assert [d["text"] for d in board["cycle"]["decisions"]] == ["Ship it after the backup check"], board["cycle"]["decisions"]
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
        (stand_ins / "sudo").write_text(SUDO_IN_PLACE)
        (stand_ins / "claude").write_text(f'#!/bin/sh\necho "claude $*" >> "{log}"\n[ "$1" = agents ] && echo "[]"\nexit 0\n')
        recorder = tmp / "python"
        recorder.write_text(f'#!/bin/sh\necho "plane-task $*" >> "{log}"\nexit ${{PLANE_EXIT:-0}}\n')
        # The workers' slice is installed (TASK-118: agent-worker.sh refuses a worker command without it).
        (stand_ins / "systemctl").write_text('#!/bin/sh\necho loaded\n')
        for path in (stand_ins / "sudo", stand_ins / "claude", stand_ins / "systemctl", recorder):
            path.chmod(0o755)
        brief = tmp / "brief.md"
        brief.write_text("brief\n")
        env = {"PATH": f"{stand_ins}:{os.environ['PATH']}", "HOME": directory, "AGENT_WORKER_REEXEC": "1", **plane_writes.env(),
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
    # A requirements header replaces what Windmill infers from the imports, its own client included (the first live
    # run failed on "No module named 'wmill'"): listed, at the version the server runs (services/windmill/values.yaml).
    server = re.search(r'^  tag: "([0-9.]+)"$', (ROOT / "services/windmill/values.yaml").read_text(), re.M).group(1)
    assert script.startswith(f"# requirements:\n# pyyaml==6.0.3\n# wmill=={server}\n"), "the script's whole dependency list"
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

        # The archive's commit (git archive's pax header `comment`) reaches plane-sync as --source-commit.
        sha = "c0ffee" + "0" * 34
        for comment, expected in ((sha, sha), ("not-a-commit", None), (None, None)):
            with tempfile.TemporaryDirectory() as other:
                member = Path(other) / "file"
                member.write_text("x")
                with tarfile.open(Path(other) / "main.tar.gz", "w:gz", format=tarfile.PAX_FORMAT,
                                  pax_headers={"comment": comment} if comment else {}) as tar:
                    tar.add(member, arcname="homelab-iac/file")
                assert reconcile.archive_commit(Path(other)) == expected, comment
        assert reconcile.archive_commit(Path(directory)) is None

        main_config = {"path": plane_writes.path()}   # main's services/plane/projects.yaml

        def fetch(target):  # main of the repository: here, the fixture backlog with the real scripts
            root = target / "src" / "homelab-iac"
            with tarfile.open(target / "main.tar.gz", "w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": sha}) as tar:
                tar.add(FIXTURE / "milestones", arcname="homelab-iac/milestones")
            shutil.copytree(FIXTURE, root)
            shutil.copytree(ROOT / "scripts", root / "scripts")
            (root / "services/plane").mkdir(parents=True)
            shutil.copy(main_config["path"], root / "services/plane/projects.yaml")
            return root

        def install(root, lib):  # the pinned SDK: here, the fake (the script gives plane-sync a clean environment)
            shutil.copytree(FAKE_SDK / "doku_plane", lib / "doku_plane")
            # The real install also puts the vendored harness into lib (pip --target): plane-sync's content scan and
            # `python -m harness.cli check` import it from there, whether or not the test's interpreter has it
            # installed (the merge gate's and CI's Validate environment do not).
            shutil.copytree(ROOT / "tools/agent-harness/harness", lib / "harness", ignore=shutil.ignore_patterns("__pycache__"))
            (lib / "FAKE_PLANE_STORE").write_text(str(store))

        printed = []
        with mock.patch.dict(os.environ, {"FAKE_PLANE_STORE": str(store)}), \
                mock.patch.object(reconcile, "fetch", fetch), mock.patch.object(reconcile, "install", install), \
                mock.patch("builtins.print", lambda *a, **_: printed.append(" ".join(map(str, a)))):
            outcome = reconcile.main()
            assert outcome["mode"] == "dry-run" and not json.loads(store.read_text())["items"]
            # TASK-097: main says writes: disabled: the dry run ends with one line, no missing report; an apply fails.
            disabled = Path(directory) / "disabled.yaml"
            disabled.write_text(yaml.safe_dump({**plane_writes.enabled(), "writes": "disabled"}))
            main_config["path"] = disabled
            printed.clear()
            assert reconcile.main() == {"mode": "disabled"}
            assert printed[-1] == json.dumps({"plane_reconcile": {"mode": "disabled", "ownership": "git"}}), printed
            reported = []
            with mock.patch.object(reconcile, "report", reported.append):
                assert reconcile.main() == {"mode": "disabled"}
            assert reported == [False], "a disabled run is not reported healthy (a schedule re-enabled by mistake shows)"
            try:
                reconcile.main(dry_run=False)
            except RuntimeError as error:
                assert "plane-sync reconcile failed (exit 1)" in str(error) and any("REFUSED reconcile --apply" in line for line in printed)
            else:
                raise AssertionError("an apply with writes: disabled fails the job")
            assert not json.loads(store.read_text())["items"], "nothing reached Plane"
            main_config["path"] = plane_writes.path()
            saved_state["value"] = {"description_refused": {"TASK-904": "sha256:0000000000000000/0000000000000000"}}
            outcome = reconcile.main(dry_run=False)
            assert outcome["mode"] == "apply" and outcome["ownership"] == "git" and len(json.loads(store.read_text())["items"]) == 11
            # Round f, finding 7: the refused descriptions live in the script state (here: none refused, so forgotten).
            assert saved_state["value"]["description_refused"] == {}, saved_state
            assert dict(json.loads(store.read_text())["items"]["TASK-904"]["metadata"])["source"].endswith(f"@ {sha}")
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
    (schedule_body,) = [body for method, path, body in sent if path == "/w/homelab/schedules/create" and body["path"] == "f/plane/reconcile_every_15min"]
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


# The cases that need a local listener: none (the fake Windmill is a urllib opener, fake_windmill.py). The merge
# gate's steps unit denies loopback (TASK-064); a case added here prints SKIPPED there and runs in CI.
LOOPBACK: set[str] = set()


def run_test(test):
    """(name, error text or None) of one test run in this process."""
    import traceback
    try:
        test()
        return test.__name__, None
    except BaseException:  # noqa: BLE001 - reported by main, which fails
        return test.__name__, traceback.format_exc()


def main():
    tests = (test_adapter, test_reconcile, test_descriptions, test_hold_and_notice, test_source_commit, test_export, test_projects_and_members, test_project_conflict, test_missing_project, test_foreign_project_everywhere,
                 test_fake_windmill_hook, test_migration_plan, test_migration, test_migration_relation_loss, test_events, test_queue, test_board,
             test_cycle, test_agent_worker, test_windmill)
    selected = []
    for test in tests:
        if test.__name__ in LOOPBACK and os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":
            print(f"SKIPPED {test.__name__}: no loopback in the merge gate's steps unit (CI runs it)")
            continue
        if len(sys.argv) < 2 or test.__name__ in sys.argv[1:]:
            selected.append(test)
    # Each test builds its own world in a temporary directory: they run side by side, each in a process of its own
    # (they patch modules with mock), forked from this module as loaded.
    jobs = budget.jobs(len(selected))
    if jobs <= 1:
        results = [run_test(test) for test in selected]
    else:
        import concurrent.futures
        import multiprocessing
        with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("fork")) as pool:
            results = list(pool.map(run_test, selected))
    failed = [(name, error) for name, error in results if error]
    for name, error in failed:
        print(f"--- {name} ---\n{error}", file=sys.stderr)
    if failed:
        sys.exit(f"plane-orchestration: {len(failed)} test(s) failed: {', '.join(name for name, _ in failed)}")
    print("PASS: plane-orchestration (adapter, reconcile under git and plane ownership, projects created with their members, "
          "the migration into the repository projects, compare-and-set events, queue and replay, unbacked done refused, "
          "board drift, the Plane-first cycle and the queue, agent-worker --task, Windmill script, schedule and publishing)")


if __name__ == "__main__":
    main()
