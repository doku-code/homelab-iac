#!/usr/bin/env python3
"""Contract: scripts/plane_api.py (and plane-task.py's run_spec) against the real doku-plane package (TASK-056).

The offline tests run against a fake SDK (tests/fixtures/fake-doku-plane); this test checks that the adapter's
calls and the names it reads match the real package: output formats and result names (`failed`, apply-time
`conflicts`), the StateGuard, the owned label group set up before the sync, `failed` events classified by HTTP
status, the exclusive `agent:` prefix, release after Done (`after = before` on a conflict), sync-state provenance,
the board, promotion's adoption and refusal classification. Plane is the SDK's own HTTP fake
(`tests/fakeplane.py` of the doku-plane source, Plane CE v1.5.1 semantics) on a loopback port.

Needs: doku_plane importable (a wheel built from the SDK source or the pinned release) and
DOKU_PLANE_FAKEPLANE=<the SDK source's tests directory> (fakeplane.py; it needs nh3 and lxml). Without either it
prints SKIP and exits 0, unless PLANE_CONTRACT_REQUIRED=yes (then exit 1). Nothing outside the loopback is contacted.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/plane-sync"
KEY = "-".join(("contract", "placeholder", "not", "a", "credential"))  # built at runtime
WORKSPACE = "homelab-iac"
# tests/ (this file's directory, first on the path) has a secrets.py of its own: off the path, like any test helper.
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != ROOT / "tests"]
sys.path.insert(0, str(ROOT / "scripts"))


def skip(reason: str) -> None:
    if os.environ.get("PLANE_CONTRACT_REQUIRED") == "yes":
        print(f"FAIL: plane-contract cannot run: {reason}")
        sys.exit(1)
    print(f"SKIP: plane-contract ({reason})")
    sys.exit(0)


# As in production: scripts/ first on the path (scripts/secrets.py shadows the standard library's `secrets`, which
# doku-plane's broker imports); plane_api imports the SDK past it.
import plane_api  # noqa: E402

try:
    dp = plane_api.sdk()
except plane_api.PlaneFailure as error:
    skip(f"doku_plane is not importable here ({error})")
assert hasattr(sys.modules["doku_plane.broker"].secrets, "token_hex"), "doku-plane got the standard library's secrets"
if "fake-doku-plane" in str(Path(dp.__file__)):
    skip("the fake SDK is first on the path; run with the real package")
FAKES = os.environ.get("DOKU_PLANE_FAKEPLANE")
if not FAKES or not (Path(FAKES) / "fakeplane.py").exists():
    skip("DOKU_PLANE_FAKEPLANE does not name the SDK's tests directory (fakeplane.py)")
sys.path.insert(0, FAKES)
try:
    from fakeplane import FakePlane  # noqa: E402
except ImportError as error:
    skip(f"the SDK's fake Plane cannot be imported ({error})")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


import plane_projects  # noqa: E402

ps = load("plane_sync", ROOT / "scripts/plane-sync.py")
pt = load("plane_task", ROOT / "scripts/plane-task.py")


def session(server, identifier="HOMEL") -> plane_api.Session:
    api = dp.Plane(server.url, KEY, WORKSPACE, sleep=lambda _: None, backoff=0.0)
    record = api.resolve_project(identifier)
    return plane_api.Session(api=api, project_id=str(record["id"]), project=identifier)


def documents(root=FIXTURE):
    document, errors = ps.build(root, True)
    assert not errors, errors
    return ps.split(document, plane_projects.load())[0]


def program(server):
    return server.store.projects[0]["id"]


def item(server, tid, pid=None):
    return server.store.item(pid or program(server), tid)


def state_of(server, tid):
    pid = program(server)
    return server.store.state_name(pid, item(server, tid).get("state"))


def new_server():
    server = FakePlane(KEY, WORKSPACE).__enter__()
    server.store.add_project("Program", "HOMEL")
    server.store.add_project("Infrastructure as code", "IAC")
    return server


def reconcile(server, ownership="git", apply=True, docs=None):
    part = (docs or documents())["HOMEL"]
    return plane_api.reconcile(session(server), part, ps.policy(ownership, ps.SOURCE), apply=apply)


def test_reconcile_and_setup():
    server = new_server()
    try:
        planned = reconcile(server, apply=False)
        assert planned["failed"] == [], f"a dry run before the first apply has no problems: {planned['failed']}"
        # The SDK plans no item whose state is still to be set up (the apply sets the states up first).
        assert 0 < planned["summary"].get("create_work_item", 0) <= 11, planned["summary"]
        assert planned["labels"]["format"] == "doku-plane-setup/1" and planned["states"]["format"] == "doku-plane-setup/1"
        done = reconcile(server)
        assert done["failed"] == [] and done["conflicts"] == [], (done["failed"], done["conflicts"])
        pid = program(server)
        names = {s["name"] for s in server.store.states[pid]}
        assert {s["name"] for s in ps.STATES} <= names and "In Progress" not in names, "renamed in place"
        labels = {lb["name"]: lb for lb in server.store.labels[pid]}
        group = labels["workstream"]["id"]
        assert labels["workstream/Automation SDK"]["parent"] == group, "the workstream children are in the group"
        assert "workstream/Automation SDK" in [labels_by_id(server)[i] for i in item(server, "TASK-901")["labels"]]
        again = reconcile(server)
        assert again["operations"] == [] and again["failed"] == [], again["operations"]
        board = plane_api.read_board(session(server), ps.SOURCE, ready_state=ps.READY)
        first = next(b for b in board if b["external_id"] == "TASK-904")
        assert first["state"] == "Ready" and first["ref"].startswith("HOMEL-") and first["title"] and first["state_group"]
        assert [b["external_id"] for b in board if b["ready_rank"] is not None], "ready() ranks the Ready items"
        # A write Plane refuses is `failed`; a person's edit between plan and write is an apply-time conflict.
        person = server.store.add_member("person")
        server.store.person_edit(pid, item(server, "TASK-907")["id"], person["id"], priority="urgent")
        server.fail("PATCH", "work-items", status=400, times=5)
        refused = reconcile(server)
        assert refused["failed"] and not refused["conflicts"], refused
        server.rules.clear()
        item_id = item(server, "TASK-907")["id"]
        # between the plan's read and the compare-and-set re-read of the item (GET work-items/<id>)
        server.before("GET", f"work-items/{item_id}", lambda: server.store.person_edit(pid, item_id, person["id"], name="renamed meanwhile"))
        raced = reconcile(server)
        assert raced["conflicts"] and raced["failed"] == [], raced
        assert reconcile(server)["failed"] == [], "the next run converges"
        # Setup failures of an applied run are reported.
        fresh = new_server()
        fresh.fail("POST", "labels", status=400, times=50)
        broken = reconcile(fresh)
        assert any(f["op"].startswith("setup:") for f in broken["failed"]), broken["failed"]
        fresh.__exit__()
    finally:
        server.__exit__()


def labels_by_id(server):
    return {lb["id"]: lb["name"] for lb in server.store.labels[program(server)]}


def test_guard_and_provenance():
    server = new_server()
    try:
        done = reconcile(server, "plane")
        assert done["failed"] == [], done["failed"]
        pid = program(server)
        person = server.store.add_member("person")
        root = Path(os.environ["CONTRACT_TMP"]) / "repo"
        import shutil
        shutil.rmtree(root, ignore_errors=True)
        shutil.copytree(FIXTURE, root)
        path = next((root / "tasks").glob("TASK-904-*.md"))
        path.write_text(path.read_text().replace("  stage: planned\n", "  stage: planned\n  blockers:\n  - operator decision\n"))
        moved = reconcile(server, "plane", docs=documents(root))
        assert state_of(server, "TASK-904") == ps.BLOCKED, (state_of(server, "TASK-904"), moved["drift"])
        assert not [d for d in moved["drift"] if d["external_id"] == "TASK-904"], moved["drift"]
        backlog = server.store.state(pid, ps.BACKLOG)["id"]
        server.store.person_edit(pid, item(server, "TASK-904")["id"], person["id"], state=backlog)
        path.write_text(path.read_text().replace("  blockers:\n  - operator decision\n", ""))
        kept = reconcile(server, "plane", docs=documents(root))
        assert state_of(server, "TASK-904") == ps.BACKLOG
        assert ("people_state", "TASK-904") in {(d["kind"], d["external_id"]) for d in kept["drift"]}, kept["drift"]
        # An unbacked Done is reverted under the guard.
        done_state = server.store.state(pid, ps.DONE)["id"]
        server.store.person_edit(pid, item(server, "TASK-907")["id"], person["id"], state=done_state)
        reverted = reconcile(server, "plane", docs=documents(root))
        assert state_of(server, "TASK-907") == ps.READY and ("unbacked_done", "TASK-907") in {
            (d["kind"], d["external_id"]) for d in reverted["drift"]}, reverted["drift"]
    finally:
        server.__exit__()


def spec(task, event, **fields):
    base = {"task": task, "event": event, "event_key": f"{task}/{event}/{len(json.dumps(fields))}-{id(fields)}",
            "add_labels": [], "remove_labels": [], "remove_label_prefix": None, "release": False, "comment": "contract"}
    return {**base, **fields}


def test_events():
    server = new_server()
    try:
        reconcile(server)
        here = session(server)
        assign = spec("TASK-904", "assign", to_state=ps.IMPLEMENTATION, expect_states=[ps.READY, ps.BLOCKED],
                      add_labels=["agent:w1"], exclusive_label_prefix="agent:")
        assert pt.run_spec(here, assign, dry_run=False)["status"] == "applied"
        assert pt.run_spec(here, assign, dry_run=False)["status"] == "unchanged", "the event key"
        # Exclusive: back to Ready by hand, still labelled; a second agent conflicts.
        pid = program(server)
        person = server.store.add_member("person")
        server.store.person_edit(pid, item(server, "TASK-904")["id"], person["id"], state=server.store.state(pid, ps.READY)["id"])
        second = spec("TASK-904", "assign", to_state=ps.IMPLEMENTATION, expect_states=[ps.READY, ps.BLOCKED],
                      add_labels=["agent:w2"], exclusive_label_prefix="agent:", event_key="second")
        result = pt.run_spec(here, second, dry_run=False)
        assert result["status"] == "conflict" and result["exit"] == pt.EXIT_CONFLICT and "agent:w1" in result["detail"], result
        # Release after Done: the label goes, Done stays (the real SDK reports after = before on a conflict).
        server.store.person_edit(pid, item(server, "TASK-904")["id"], person["id"], state=server.store.state(pid, ps.DONE)["id"])
        release = spec("TASK-904", "release", to_state=None, expect_states=None, remove_labels=["agent:w1", "worker:ready"],
                       release=True, derived=ps.READY)
        result = pt.run_spec(here, release, dry_run=False)
        assert result["status"] == "applied" and state_of(server, "TASK-904") == ps.DONE, result
        assert "agent:w1" not in [labels_by_id(server).get(i) for i in item(server, "TASK-904")["labels"]]
        # Release from an event state moves to the planning state Git derives.
        server.store.person_edit(pid, item(server, "TASK-907")["id"], person["id"], state=server.store.state(pid, ps.REVIEW)["id"])
        result = pt.run_spec(here, spec("TASK-907", "release", to_state=None, expect_states=None, remove_labels=["agent:x"],
                                        release=True, derived=ps.READY), dry_run=False)
        assert result["status"] == "applied" and state_of(server, "TASK-907") == ps.READY, result
        # `failed`: 5xx after the retries, 429 and no answer are Unreachable (queued); a 4xx is a refusal.
        message = spec("TASK-907", "message", to_state=None, expect_states=None)
        server.fail("POST", "comments", status=503, times=10)
        try:
            pt.run_spec(here, message, dry_run=False)
        except plane_api.Unreachable as error:
            assert "503" in str(error)
        else:
            raise AssertionError("a 503 is unreachable")
        server.rules.clear()
        server.fail("POST", "comments", status=400, times=10)
        result = pt.run_spec(here, {**message, "event_key": "refused-400"}, dry_run=False)
        assert result["status"] == "refused" and result["exit"] == pt.EXIT_REFUSED and "(400)" in result["detail"], result
        server.rules.clear()
        assert pt.run_spec(here, message, dry_run=False)["status"] == "applied", "the queued event replays"
    finally:
        server.__exit__()


def test_promotion_and_classification():
    server = new_server()
    try:
        here = session(server, "IAC")
        created = plane_api.create_item(here, name="A person's idea", description_html="<p>context</p>", state="Backlog",
                                        labels=["proposed"], source="contract/worker", key="w1:1", apply=True)
        assert created["status"] == "created" and created["ref"] == "IAC-1"
        again = plane_api.create_item(here, name="A person's idea", description_html="<p>context</p>", state="Backlog",
                                      labels=["proposed"], source="contract/worker", key="w1:1", apply=True)
        assert again["status"] == "unchanged", "filed once per key"
        found = plane_api.item_by_sequence(here, 1)
        adopted = plane_api.adopt(here, {**found, "external_source": None, "external_id": None}, ps.SOURCE, "TASK-950", apply=True)
        assert adopted["status"] == "adopted"
        assert plane_api.item_by_external_id(here, ps.SOURCE, "TASK-950")["ref"] == "IAC-1"
        assert isinstance(plane_api.members(here), dict) and isinstance(plane_api.comments(here, found["id"]), list)
        assert plane_api.relations(here, found["id"]) == {}
        # An unknown project is a refusal, not an outage; no key in the environment is unreachable (queued events).
        with mock.patch.dict(os.environ, {"PLANE_API_KEY": KEY}):
            try:
                plane_api.connect(server.url, WORKSPACE, "NOPE")
            except plane_api.PlaneFailure as error:
                assert "NOPE" in str(error)
            else:
                raise AssertionError("an unknown project is refused")
            assert plane_api.connect(server.url, WORKSPACE, "HOMEL").project == "HOMEL"
    finally:
        server.__exit__()


def main():
    import tempfile
    with tempfile.TemporaryDirectory() as directory:
        os.environ["CONTRACT_TMP"] = directory
        for test in (test_reconcile_and_setup, test_guard_and_provenance, test_events, test_promotion_and_classification):
            test()
    print(f"PASS: plane-contract against doku-plane {dp.__version__} ({Path(dp.__file__).parent}): reconcile, setup, "
          "failed and conflicts, guard and provenance, events, exclusive assign, release, promotion, classification")


if __name__ == "__main__":
    main()
