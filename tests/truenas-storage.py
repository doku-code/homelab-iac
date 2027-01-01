#!/usr/bin/env python3
"""Offline tests of the NAS's storage objects as code: scripts/truenas-storage.py and services/truenas/storage.yaml
(TASK-065).

No call reaches TrueNAS: a fake JSON-RPC session answers with the shapes of TrueNAS 25.10 (pool.dataset.query's
{parsed, rawvalue, value} properties) and acts like ZFS where it matters (a thick zvol reserves more than its size).
"""
import contextlib
import copy
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import mock
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("truenas_storage", ROOT / "scripts/truenas-storage.py")
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)
GiB = 1024 ** 3
# The personal datasets on tank (#1134) are outside the program (the operator, 2026-12-30; AGENTS.md, Safety), and no
# public file names them (#1220). So the guard is an allowlist: on tank, the file names only the pool itself and the
# datasets the program manages there (and what is below them); anything else on tank is the operator's.
TANK_MANAGED = ("tank/forgejo_repos",)
WRITES = {"pool.dataset.create", "pool.dataset.update", "sharing.nfs.create", "sharing.nfs.update", "filesystem.setperm",
          "pool.snapshottask.create", "pool.snapshottask.update", "replication.create", "replication.update",
          "cronjob.create", "cronjob.update"}
SETPERM_OPTIONS = {"recursive": False, "traverse": False, "stripacl": False}


def prop(value, raw=None, shown=None):
    return {"parsed": value, "rawvalue": raw if raw is not None else ("0" if value is None else str(value)),
            "value": shown if shown is not None else (None if value is None else str(value)), "source": "LOCAL"}


def dataset(name, kind="FILESYSTEM", used=0, size=899 * GiB, **props):
    """A dataset as pool.dataset.query answers; sizes in bytes, blocks as "16K", compression as "LZ4"."""
    entry = {"id": name, "name": name, "pool": name.split("/")[0], "type": kind, "used": prop(used),
             "usedbydataset": prop(used), "available": prop(size - used),
             "quota": prop(None), "refquota": prop(None), "reservation": prop(None), "refreservation": prop(None),
             "compression": prop("lz4", "lz4", "LZ4"), "user_properties": {},  # 25.10.7: no top-level comments
             "recordsize": prop("128K", str(128 * 1024), "128K")}
    if kind == "VOLUME":
        entry.update(volsize=prop(0), volblocksize=prop("16K", str(16 * 1024), "16K"))
        del entry["recordsize"]
    for key, value in props.items():
        set_prop(entry, key, value)
    return entry


ACL_KEYS = ("acltype", "aclmode", "aclinherit")
ACL_QUERY_OPTIONS = {"extra": {"flat": True, "retrieve_children": False, "properties": list(ACL_KEYS)}}


def acl_prop(value, source="LOCAL", info=None):
    """An ACL property as pool.dataset.query answers it (25.10): value upper case, parsed and rawvalue lower case."""
    return {"parsed": value.lower(), "rawvalue": value.lower(), "value": value.upper(), "source": source, "source_info": info}


def inherited_acl(entry, parent, acltype="NFSV4", aclmode="PASSTHROUGH", aclinherit="PASSTHROUGH"):
    """The state #980 found on Forgejo's two app datasets: all three inherited from the app's parent dataset."""
    for key, value in zip(ACL_KEYS, (acltype, aclmode, aclinherit)):
        entry[key] = acl_prop(value, "INHERITED", parent)
    return entry


def set_prop(entry, key, value):
    if key in ("recordsize", "volblocksize"):
        entry[key] = prop(value, str(storage.size(value)), value)
    elif key == "compression":
        entry[key] = prop(value.lower(), value.lower(), value)
    elif key in ("comments",):
        # Where TrueNAS 25.10.7 returns it; `value` upper-cased as it answers a clone's origin (#765): the tool reads
        # rawvalue, so a comment compares as written.
        entry["user_properties"]["comments"] = prop(value, value, value.upper())
    elif key in storage.SIZES:
        entry[key] = prop(value or None)
    else:
        raise AssertionError(f"the fake does not know {key}")


class FakeTrueNAS:
    """Answers only the methods the script may call; anything else (a delete above all) fails the test."""

    def __init__(self, pools, datasets, shares=()):
        self.pools = list(pools)
        self.datasets = {d["id"]: d for d in datasets}
        self.shares = [dict(share) for share in shares]
        self.tasks, self.replications = [], []  # pool.snapshottask and replication entries as TrueNAS 25.10 stores them
        self.crons = []  # cronjob entries (TrueNAS 25.10 CronJobEntry: id, enabled, stderr, stdout, schedule, command, description, user)
        self.calls = []
        self.files = {}  # path -> directory state, as a new dataset's mountpoint comes: root:root 0755, empty

    def directory(self, path):
        assert path.startswith("/mnt/") and path[5:] in self.datasets, f"{path}: no dataset there"
        return self.files.setdefault(path, {"uid": 0, "gid": 0, "mode": 0o40755, "acl": False, "entries": []})

    def writes(self):
        return [call for call in self.calls if call[0] in WRITES]

    def call(self, method, *params):
        self.calls.append((method, *copy.deepcopy(params)))
        if method == "pool.query":
            return [{"name": name, "healthy": True} for name in self.pools]
        if method == "pool.dataset.query" and params and params[0]:
            # The ACL properties of one dataset, asked for by name (#982): TrueNAS answers only the properties named
            ((field, op, name),), options = params
            assert (field, op) == ("id", "=") and options == ACL_QUERY_OPTIONS, params
            keep = {"id", "name", "pool", "type", *ACL_KEYS}
            return [{k: copy.deepcopy(v) for k, v in self.datasets[name].items() if k in keep}] if name in self.datasets else []
        if method == "pool.dataset.query":
            assert params == ([], {"extra": {"flat": True}}), params
            # TrueNAS 25.10's default property set: aclinherit null (read live by the lead on 2026-12-24, #982)
            return [{**copy.deepcopy(d), "aclinherit": None} for d in self.datasets.values()]
        if method == "sharing.nfs.query":
            return copy.deepcopy(self.shares)
        if method == "pool.dataset.create":
            (data,) = params
            assert data["name"] not in self.datasets and data["name"].rsplit("/", 1)[0] in self.datasets, "parents first"
            entry = dataset(data["name"], data["type"])
            for key, value in data.items():
                if key in ("name", "type", "sparse"):
                    continue
                set_prop(entry, key, value)
            if data["type"] == "VOLUME" and not data["sparse"]:
                set_prop(entry, "refreservation", data["volsize"] + 64 * 1024 ** 2)  # ZFS adds room for metadata
            self.datasets[data["name"]] = entry
            return entry
        if method == "pool.dataset.update" and set(params[1]) & set(ACL_KEYS):
            name, data = params
            assert set(data) <= {"acltype", "aclmode"}, ("an ACL update carries nothing else", data)
            entry, parent = self.datasets[name], self.datasets[name.rsplit("/", 1)[0]]
            props = {key: ("INHERIT" if value == "INHERIT" else value) for key, value in data.items()}
            # plugins/pool_/dataset.py (25.10.7, do_update): what the middleware adds to the same ZFS update
            if props.get("acltype") == "NFSV4":
                props["aclinherit"] = "PASSTHROUGH"
            elif props.get("acltype") in ("POSIX", "OFF"):
                props.update(aclmode="DISCARD", aclinherit="DISCARD")
            elif props.get("acltype") == "INHERIT":
                props.update(aclmode="INHERIT", aclinherit="INHERIT")
            for key, value in props.items():
                entry[key] = (acl_prop(parent[key]["value"], "INHERITED", parent["id"]) if value == "INHERIT"
                              else acl_prop(value))
            return copy.deepcopy(entry)
        if method == "pool.dataset.update":
            name, data = params
            entry = self.datasets[name]
            if "volsize" in data and "refreservation" not in data and storage.live_value(entry, "refreservation") >= storage.live_value(entry, "volsize"):
                set_prop(entry, "refreservation", data["volsize"] + 64 * 1024 ** 2)  # ZFS keeps a thick zvol thick
            for key, value in data.items():
                set_prop(self.datasets[name], key, value)
            return self.datasets[name]
        if method == "sharing.nfs.create":
            (data,) = params
            self.shares.append({"id": len(self.shares) + 1, "enabled": True, "ro": False, "networks": [], "hosts": [],
                                "security": [], "maproot_user": None, "maproot_group": None, "mapall_user": None,
                                "mapall_group": None, "comment": "", **data})
            return self.shares[-1]
        if method == "filesystem.stat":
            (path,) = params
            state = self.directory(path)
            return {"realpath": path, "type": "DIRECTORY", "uid": state["uid"], "gid": state["gid"], "mode": state["mode"],
                    "acl": state["acl"], "is_mountpoint": True, "size": 2, "nlink": 2}
        if method == "filesystem.listdir":
            path, filters, options = params
            assert filters == [] and options["limit"] == 1, "one entry is enough to know"
            return [{"name": n} for n in self.directory(path)["entries"][:1]]
        if method == "filesystem.setperm":
            (data,) = params
            assert set(data) == {"path", "uid", "gid", "mode", "options"} and data["options"] == SETPERM_OPTIONS, data
            state = self.directory(data["path"])
            state.update(uid=data["uid"], gid=data["gid"], mode=0o40000 | int(data["mode"], 8))
            return 41
        if method == "core.get_jobs":
            return [{"id": params[0][0][2], "state": "SUCCESS"}]
        if method == "pool.snapshottask.query":
            assert params == (), params
            return copy.deepcopy(self.tasks)
        if method == "pool.snapshottask.create":
            (data,) = params
            assert set(data) == {"dataset", "naming_schema", *storage.COMPARED_TASK}, data
            assert data["exclude"] == [] and set(data["schedule"]) == set(storage.CRON_DEFAULTS), data
            self.tasks.append({"id": 100 + len(self.tasks), "state": {"state": "PENDING"}, **copy.deepcopy(data)})
            return self.tasks[-1]
        if method == "pool.snapshottask.update":
            number, data = params
            (task,) = [x for x in self.tasks if x["id"] == number]
            task.update(copy.deepcopy(data))
            return task
        if method == "replication.query":
            assert params == (), params
            # As replication.query answers: the bound tasks expanded, state and job added (middleware's extend).
            return [{**copy.deepcopy(r), "periodic_snapshot_tasks": [copy.deepcopy(x) for x in self.tasks
                                                                     if x["id"] in r["periodic_snapshot_tasks"]],
                     "state": {"state": "PENDING"}, "job": None} for r in self.replications]
        if method in ("replication.create", "replication.update"):
            data = params[-1]
            ids = {x["id"] for x in self.tasks}
            if "periodic_snapshot_tasks" in data:
                assert data["periodic_snapshot_tasks"] and set(data["periodic_snapshot_tasks"]) <= ids, data
            for key, (safe, _) in storage.UNSAFE.items():
                assert data.get(key, safe) == safe, f"{key}: {data.get(key)!r} sent to TrueNAS"
            if method == "replication.create":
                assert data["transport"] == "LOCAL" and data["retention_policy"] == "CUSTOM" and data["lifetime_value"], data
                self.replications.append({"id": 200 + len(self.replications), **copy.deepcopy(data)})
                return self.replications[-1]
            (entry,) = [r for r in self.replications if r["id"] == params[0]]
            entry.update(copy.deepcopy(data))
            return entry
        if method == "cronjob.query":
            assert params == (), params
            return copy.deepcopy(self.crons)
        if method == "cronjob.create":
            (data,) = params
            assert set(data) == {"description", "user", "command", "schedule", "stdout", "stderr", "enabled"}, data
            assert data["user"] == "root" and set(data["schedule"]) == set(storage.CRON_KEYS) and "\n" not in data["command"], data
            self.crons.append({"id": 300 + len(self.crons), **copy.deepcopy(data)})
            return self.crons[-1]
        if method == "cronjob.update":
            number, data = params
            (job,) = [x for x in self.crons if x["id"] == number]
            job.update(copy.deepcopy(data))
            return job
        if method == "sharing.nfs.update":
            number, data = params
            (share,) = [s for s in self.shares if s["id"] == number]
            share.update(data)
            return share
        raise AssertionError(f"the script called {method}")

    def close(self):
        pass


def today():
    """The NAS's pools as since 2026-12-21 (apps-pool destroyed on 2026-12-06, app-pool created on 2026-12-21, empty;
    boot-pool is not in pool.query) with none of this file's objects yet (a rebuild), reduced to what matters here:
    fast-pool holds the apps' own datasets."""
    return FakeTrueNAS(
        ["fastpool", "tank", "backup-pool", "fast-pool", "app-pool"],
        [dataset("app-pool", size=360 * GiB), dataset("backup-pool"), dataset("fast-pool", size=928 * GiB),
         dataset("fast-pool/apps", size=928 * GiB),
         inherited_acl(dataset("fast-pool/apps/forgejo", size=928 * GiB), "fast-pool/apps"),
         inherited_acl(dataset("fast-pool/apps/forgejo/data", size=928 * GiB), "fast-pool/apps/forgejo"),
         inherited_acl(dataset("fast-pool/apps/forgejo/postgres", size=928 * GiB), "fast-pool/apps/forgejo"),
         dataset("tank/forgejo_repos"),
         dataset("fast-pool/ix-apps", size=928 * GiB), dataset("tank"), dataset("tank/library")],
        [{"id": 1, "path": "/mnt/tank/library", "hosts": [], "networks": ["192.168.0.0/24"]},
         {"id": 2, "path": "/mnt/fastpool/downloads", "hosts": [], "networks": ["192.168.0.0/24"]}])


def live():
    """The NAS after the move of 2026-12-06: every object of the file in place with its properties (replicated
    with them) and Garage's directories owned by its user. Garage's old datasets on backup-pool were deleted by the
    operator on 2026-12-07: no copy of Garage is left there."""
    nas = today()
    assert run(storage.cmd_apply, nas, storage.load())[0] == 0
    return nas


def with_old_pool(nas):
    """The NAS of 2026-12-06 before apps-pool was destroyed: a pool the file does not name, holding the sources of
    the move. The plan must not read it either way."""
    nas.pools.append("apps-pool")
    for name in ("apps-pool", "apps-pool/apps", "apps-pool/apps/forgejo", "apps-pool/vms"):
        nas.datasets[name] = dataset(name)
    nas.datasets["apps-pool/vms/pbs-os"] = dataset("apps-pool/vms/pbs-os", "VOLUME")
    return nas


def run(command, session, document):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = command(session, document)
    return code, out.getvalue()


def variant(edit):
    """The committed file changed by edit(document), loaded through a temporary file."""
    document = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    edit(document)
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
        yaml.safe_dump(document, handle)
    try:
        return storage.load(handle.name)
    finally:
        os.unlink(handle.name)


def invalid(edit, expected):
    try:
        variant(edit)
    except storage.Invalid as error:
        assert expected in str(error), (expected, str(error))
        return
    raise AssertionError(f"accepted although {expected}")


def refused(session, doc, expected):
    """Plan and apply both refuse with `expected`; nothing at all is written."""
    mark = len(session.writes())
    code, out = run(storage.cmd_plan, session, doc)
    assert code == 1 and f"REFUSED {expected}" in out, (expected, out)
    code, out = run(storage.cmd_apply, session, doc)
    assert code == 1 and "nothing applied" in out and len(session.writes()) == mark, (expected, out)


def entry(document, name):
    (found,) = [d for d in document["datasets"] if d["name"] == name]
    return found


def entry_of(raw, name):
    (found,) = [d for d in raw["datasets"] if d["name"] == name]
    return found


def owners(document):
    """owner (TASK-068): the datasets as they exist live since 2026-12-04, root:root 0755 and empty, get Garage's
    owner; one that holds files under another owner, or carries an ACL, is refused; others are never looked at."""
    assert entry(document, "fast-pool/garage/data")["owner"] == entry(document, "fast-pool/garage/meta")["owner"] == {
        "user": 568, "group": 568, "mode": 0o750}
    # Every backup copy under backup-pool/backups/ written over NFS belongs to the uid its copying job runs as and that
    # the NFS export squashes every user to (nobody, 65534), mode 0700: required on each one, not merely allowed. The
    # parent has none, and neither has a replica's parent (#720): ZFS receives into it as root, nothing mounts it.
    # A database dump's dataset (#761) is written by root on TrueNAS itself, never over NFS: root's, 0700.
    replica_parents = {r["target"].rsplit("/", 1)[0] for r in document["replications"]}
    dumps = {d["target"] for d in document["dumps"]}
    copies = [d for d in document["datasets"] if d["name"].startswith("backup-pool/backups/") and d["name"] not in replica_parents | dumps]
    assert copies and all(d.get("owner") == {"user": 65534, "group": 65534, "mode": 0o700} for d in copies), copies
    assert dumps == {"backup-pool/backups/forgejo/database-dump"}
    assert all(entry(document, name)["owner"] == {"user": 0, "group": 0, "mode": 0o700} for name in dumps)
    assert replica_parents == {"backup-pool/backups/garage", "backup-pool/backups/forgejo"}
    assert not any("owner" in entry(document, name) for name in replica_parents)
    assert not [s for s in document["nfs"] if s["path"].startswith(("/mnt/backup-pool/backups/garage", "/mnt/backup-pool/backups/forgejo"))], \
        "the replicas and the dumps are exported to nobody"
    assert "owner" not in entry(document, "backup-pool/backups"), "the parent is never re-owned"
    assert not any("owner" in d for d in document["datasets"]
                   if not d["name"].startswith(("fast-pool/garage/", "backup-pool/backups/"))), "only where an app needs it"
    without = variant(lambda d: [x.pop("owner", None) for x in d["datasets"]])
    nas = today()
    assert run(storage.cmd_apply, nas, without)[0] == 0
    assert not [c for c in nas.calls if c[0].startswith("filesystem.")], "a dataset without owner is never touched"

    # Live state: created without an owner (root:root 0755), empty.
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and out.count("  owner: 0:0 0755 -> 568:568 0750") == 3 and "fast-pool/garage/data: 1 to change" in out, out
    assert "  owner: 0:0 0755 -> 65534:65534 0700" in out and "  owner: 0:0 0755 -> 0:0 0700" in out, out
    assert not [c for c in nas.calls if c[0] == "filesystem.stat" and "media" in c[1]], "datasets without owner are not read"
    mark = len(nas.writes())
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0 and "/mnt/fast-pool/garage/meta: owner set to 568:568 0750" in out, out
    assert [c[1]["path"] for c in nas.writes()[mark:]] == ["/mnt/backup-pool/backups/penpot-assets", "/mnt/fast-pool/garage/data",
                                                          "/mnt/fast-pool/garage/meta", "/mnt/fast-pool/garage/metadata-snapshots",
                                                          "/mnt/backup-pool/backups/forgejo/database-dump"]
    assert run(storage.cmd_plan, nas, document)[0] == 0, "idempotent"

    # Files present and the owner already right: nothing to do, nothing refused.
    nas.files["/mnt/fast-pool/garage/data"]["entries"] = ["0a1b"]
    assert run(storage.cmd_plan, nas, document)[0] == 0
    # Files present under another owner: refused, nothing written at all.
    nas.files["/mnt/fast-pool/garage/data"].update(uid=0, gid=0)
    mark = len(nas.writes())
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 1 and "REFUSED fast-pool/garage/data: holds files already and its owner is 0:0 0750" in out and len(nas.writes()) == mark, out
    nas.files["/mnt/fast-pool/garage/data"].update(uid=568, gid=568, entries=[])
    # An extended ACL: refused (setting a mode would need it stripped).
    nas.files["/mnt/fast-pool/garage/meta"].update(acl=True, mode=0o40770)
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 1 and "REFUSED fast-pool/garage/meta: /mnt/fast-pool/garage/meta carries an extended ACL" in out, out
    nas.files["/mnt/fast-pool/garage/meta"].update(acl=False)
    # Only the mode differs: set, still not recursive.
    mark = len(nas.writes())
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert nas.writes()[mark:] == [("filesystem.setperm", {"path": "/mnt/fast-pool/garage/meta", "uid": 568, "gid": 568, "mode": "750",
                                                           "options": SETPERM_OPTIONS})], nas.writes()[mark:]


def test_replication_created(nas, document):
    """#720: what the apply sent for Garage's replication, and what keeps it safe afterwards; #761: Forgejo's three."""
    (rep,) = [r for r in nas.replications if r["name"] == "garage-to-backup-pool"]
    garage = {t["naming_schema"]: t["id"] for t in nas.tasks if t["dataset"] == "fast-pool/garage"}
    assert sorted(rep["periodic_snapshot_tasks"]) == sorted(garage.values()), "sent after both of Garage's tasks"
    assert rep["source_datasets"] == ["fast-pool/garage"] and rep["target_dataset"] == "backup-pool/backups/garage/fast-pool-garage"
    assert {k: rep[k] for k in ("direction", "transport", "replicate", "allow_from_scratch", "retention_policy", "readonly",
                                "hold_pending_snapshots", "recursive", "auto", "schedule", "exclude")} == {
        "direction": "PUSH", "transport": "LOCAL", "replicate": False, "allow_from_scratch": False, "retention_policy": "CUSTOM",
        "readonly": "REQUIRE", "hold_pending_snapshots": True, "recursive": True, "auto": True, "schedule": None, "exclude": []}, rep
    assert (rep["lifetime_value"], rep["lifetime_unit"]) == (48, "HOUR")
    assert rep["lifetimes"] == [{"schedule": {"minute": "30", "hour": "0", "dom": "*", "month": "*", "dow": "*"},
                                 "lifetime_value": 35, "lifetime_unit": "DAY"}], "the daily snapshots: 35 days on backup-pool"
    daily = [t for t in nas.tasks if t["naming_schema"].startswith("garage-daily")][0]
    assert daily["schedule"]["minute"] == "30" and daily["schedule"]["hour"] == "0", "the destination's 35 days match its time"
    hourly = [t for t in nas.tasks if t["naming_schema"].startswith("garage-hourly")][0]
    assert hourly["recursive"] and hourly["exclude"] == [] and (hourly["lifetime_value"], hourly["lifetime_unit"]) == (48, "HOUR")
    assert (daily["lifetime_value"], daily["lifetime_unit"]) == (35, "DAY")
    forgejo = [t for t in nas.tasks if t["naming_schema"].startswith(("forgejo-hourly", "forgejo-daily"))]
    assert len(forgejo) == 6 and not any(t["recursive"] for t in forgejo)
    assert {(t["lifetime_value"], t["lifetime_unit"]) for t in forgejo} == {(48, "HOUR"), (14, "DAY")}
    # #761: each of Forgejo's datasets alone, after its own two tasks, into a child of the 95 GiB parent; the same safe
    # options as Garage's; 48 hours and 14 days on backup-pool.
    sources = {"fast-pool/apps/forgejo/data": "fast-pool-apps-forgejo-data", "fast-pool/apps/forgejo/postgres":
               "fast-pool-apps-forgejo-postgres", "tank/forgejo_repos": "tank-forgejo_repos"}
    replicas = [r for r in nas.replications if r["name"].startswith("forgejo-")]
    assert len(replicas) == 3 and len(nas.replications) == 4, nas.replications
    for forgejo_rep in replicas:
        (source,) = forgejo_rep["source_datasets"]
        mine = {t["id"] for t in forgejo if t["dataset"] == source}
        assert len(mine) == 2 and set(forgejo_rep["periodic_snapshot_tasks"]) == mine, "after its own dataset's two tasks only"
        assert forgejo_rep["target_dataset"] == f"backup-pool/backups/forgejo/{sources[source]}"
        assert {k: forgejo_rep[k] for k in ("direction", "transport", "replicate", "allow_from_scratch", "retention_policy", "readonly",
                                            "hold_pending_snapshots", "recursive", "exclude")} == {
            "direction": "PUSH", "transport": "LOCAL", "replicate": False, "allow_from_scratch": False, "retention_policy": "CUSTOM",
            "readonly": "REQUIRE", "hold_pending_snapshots": True, "recursive": False, "exclude": []}, forgejo_rep
        assert (forgejo_rep["lifetime_value"], forgejo_rep["lifetime_unit"]) == (48, "HOUR")
        assert forgejo_rep["lifetimes"] == [{"schedule": {"minute": "30", "hour": "0", "dom": "*", "month": "*", "dow": "*"},
                                             "lifetime_value": 14, "lifetime_unit": "DAY"}]
    # The database dump's history: one daily snapshot task of its own dataset, after the dump (00:15), not replicated.
    (dump_task,) = [t for t in nas.tasks if t["dataset"] == "backup-pool/backups/forgejo/database-dump"]
    assert dump_task["schedule"]["minute"] == "45" and dump_task["schedule"]["hour"] == "0" and not dump_task["recursive"]
    assert (dump_task["lifetime_value"], dump_task["lifetime_unit"]) == (14, "DAY")
    assert dump_task["id"] not in {i for r in nas.replications for i in r["periodic_snapshot_tasks"]}

    # Its guard (comment 1968 of #720): one cron job as root every 5 minutes, its command the tool's, stderr mailed.
    guards = [c for c in nas.crons if c["description"].startswith(storage.GUARD_PREFIX)]
    assert sorted(c["description"] for c in guards) == sorted(storage.GUARD_PREFIX + r["name"] for r in nas.replications)
    (job,) = [c for c in guards if c["description"] == "homelab-iac replica guard: garage-to-backup-pool"]
    assert job["description"] == "homelab-iac replica guard: garage-to-backup-pool" and job["user"] == "root"
    assert job["command"] == storage.guard_command("backup-pool/backups/garage/fast-pool-garage") and job["enabled"]
    assert job["schedule"] == {"minute": "*/5", "hour": "*", "dom": "*", "month": "*", "dow": "*"}
    assert (job["stdout"], job["stderr"]) == (True, False), "stdout hidden (silent on success), stderr mailed"
    # Disabled by hand (the procedure's step before an accepted loss) or edited: the plan shows it, the apply restores it.
    job.update(enabled=False, command="true", schedule={**job["schedule"], "minute": "0"})
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "guard of replication garage-to-backup-pool: 3 to change" in out and "  enabled: False -> True" in out, out
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert job["enabled"] and job["command"] == storage.guard_command(rep["target_dataset"])
    assert nas.writes()[-1][0] == "cronjob.update" and set(nas.writes()[-1][2]) == {"enabled", "command", "schedule"}
    # Another guard (a scratch test's) is reported and left alone; two of one description are refused.
    before = len(nas.crons)
    nas.crons.append({**copy.deepcopy(job), "id": 399, "description": "homelab-iac replica guard: scratch"})
    nas.crons.append({"id": 398, "description": "a job of the operator's", "user": "root", "command": "true",
                      "schedule": dict(storage.GUARD_SCHEDULE), "stdout": True, "stderr": False, "enabled": True})
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and "cron job 'homelab-iac replica guard: scratch' (id 399): on TrueNAS, not in the file (left alone)" in out, out
    assert "operator" not in out, "cron jobs other than guards are not the file's business"
    nas.crons.append({**copy.deepcopy(job), "id": 397})
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 1 and "REFUSED guard of replication garage-to-backup-pool: 2 cron jobs on TrueNAS have its description" in out, out
    del nas.crons[before:]

    # Somebody loosens the replication on TrueNAS: the plan shows each unsafe value and the apply puts back the safe one.
    rep.update(allow_from_scratch=True, retention_policy="SOURCE", readonly="IGNORE", hold_pending_snapshots=False)
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "replication garage-to-backup-pool: 4 to change" in out, out
    assert "  allow_from_scratch: True -> False (unsafe: on a diverged or unrelated destination it wipes every destination snapshot)" in out, out
    assert "  retention_policy: SOURCE -> CUSTOM (unsafe: SOURCE deletes destination snapshots the source deleted" in out, out
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert (rep["allow_from_scratch"], rep["retention_policy"], rep["readonly"], rep["hold_pending_snapshots"]) == (False, "CUSTOM", "REQUIRE", True)
    # A target changed on TrueNAS is never changed back in place (it would start into another dataset): refused.
    rep["target_dataset"] = "backup-pool/elsewhere"
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 1 and "REFUSED replication garage-to-backup-pool: source or target differ on TrueNAS" in out, out
    rep["target_dataset"] = "backup-pool/backups/garage/fast-pool-garage"
    # Its received datasets are the replication's, not unknown ones; tasks and replications not in the file are left alone.
    for name in ("backup-pool/backups/garage/fast-pool-garage", "backup-pool/backups/garage/fast-pool-garage/data"):
        nas.datasets[name] = dataset(name)
    nas.tasks.append({"id": 900, "dataset": "tank/library", "naming_schema": "auto-%Y-%m-%d_%H-%M", "recursive": False,
                      "exclude": [], "lifetime_value": 2, "lifetime_unit": "WEEK", "schedule": dict(storage.CRON_DEFAULTS),
                      "allow_empty": True, "enabled": True})
    nas.replications.append({"id": 901, "name": "by-hand", "source_datasets": ["tank/library"], "periodic_snapshot_tasks": [900]})
    mark = len(nas.writes())
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and "REFUSED" not in out, out
    assert "backup-pool/backups/garage/fast-pool-garage: written by replication garage-to-backup-pool (left alone, with 1 below it)" in out, out
    assert "snapshot task tank/library auto-%Y-%m-%d_%H-%M (id 900): on TrueNAS, not in the file (left alone)" in out, out
    assert "replication by-hand (id 901): on TrueNAS, not in the file (left alone)" in out, out
    assert "backup-pool/backups/garage/fast-pool-garage: on TrueNAS" not in out
    assert len(nas.writes()) == mark
    nas.tasks.pop(), nas.replications.pop()
    # A task changed by hand comes back to the file's schedule and lifetime, with nothing else sent.
    hourly["lifetime_value"], hourly["schedule"]["minute"] = 6, "15"
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "snapshot task fast-pool/garage garage-hourly-%Y-%m-%d_%H-%M: 2 to change" in out, out
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert nas.writes()[-1][0] == "pool.snapshottask.update" and set(nas.writes()[-1][2]) == {"lifetime_value", "schedule"}


class FakeZFS:
    """`zfs` as the guard calls it (list, holds, hold, release), on a JSON state: {dataset: [snapshot, ...]} oldest first,
    a snapshot {name, guid, hour, holds}. Any other use fails the test (exit 2)."""

    SCRIPT = r'''
import json, os, sys
path = os.environ["FAKE_ZFS"]
state = json.load(open(path))
a = sys.argv[1:]
def snap(full):
    fs, name = full.split("@")
    found = [s for s in state.get(fs, []) if s["name"] == name]
    if not found:
        sys.exit(f"cannot open '{full}': dataset does not exist")
    return found[0]
if a[:6] == ["list", "-H", "-o", "name", "-t", "filesystem"] and a[6] == "-r" and len(a) == 8:
    if os.environ.get("FAKE_ZFS_LIST_FAILS"):
        sys.exit(os.environ["FAKE_ZFS_LIST_FAILS"])
    if a[7] not in state:
        sys.exit(f"cannot open '{a[7]}': dataset does not exist")
    print("\n".join(sorted(d for d in state if d == a[7] or d.startswith(a[7] + "/"))))
elif a[:9] == ["list", "-H", "-o", "name", "-t", "snapshot", "-s", "createtxg", "-d"] and a[9] == "1" and len(a) == 11:
    for s in state[a[10]]:
        print(f"{a[10]}@{s['name']}")
elif a[:2] == ["holds", "-H"] and len(a) > 2:
    for full in a[2:]:
        for tag in snap(full)["holds"]:
            print(f"{full}\t{tag}\tMon Dec 21 07:00 2026")
elif a[0] == "hold" and len(a) == 3:
    s = snap(a[2])
    if a[1] in s["holds"]:
        sys.exit(f"cannot hold snapshot '{a[2]}': tag already exists on this dataset")
    s["holds"].append(a[1])
elif a[0] == "release" and len(a) == 3:
    s = snap(a[2])
    if a[1] not in s["holds"]:
        sys.exit(f"cannot release hold from snapshot '{a[2]}': no such tag on this dataset")
    s["holds"].remove(a[1])
else:
    print("fake zfs: unexpected", a, file=sys.stderr)
    sys.exit(2)
json.dump(state, open(path, "w"))
'''

    def __init__(self, directory):
        self.directory = Path(directory)
        self.binary = self.directory / "zfs"
        self.binary.write_text(f"#!{sys.executable}\n{self.SCRIPT}")
        self.binary.chmod(0o755)
        self.path = self.directory / "state.json"
        self.save({})

    def load(self):
        import json
        return json.loads(self.path.read_text())

    def save(self, state):
        import json
        self.path.write_text(json.dumps(state))

    def guard(self, target, health="ONLINE", stdout=False, flock=None, lock=None, env=None):
        """Runs the tool's command as TrueNAS does (`sh -c`, newlines removed, stdout to /dev/null), with this fake for
        /usr/sbin/zfs, a fake zpool answering `health` (None: the pool cannot be read), the lock in this directory (or
        in the directory `lock`) and flock where the system has it (otherwise a stand-in that takes the lock as
        `flock -n` would). The command derives its lock's path from the target (#797): only the directory part, /run,
        is replaced, so the name the command computes is what is locked (self.lock(target))."""
        command = storage.guard_command(target).replace("\n", "")
        assert command.count(storage.ZFS) == 1, "one place names zfs: the variable z"
        pool = target.split("/")[0]
        zpool = self.directory / "zpool"
        answer = f"print({health!r})" if health else "sys.exit(\"cannot open '%s': no such pool\" % sys.argv[-1])"
        zpool.write_text(f"#!{sys.executable}\nimport sys\nassert sys.argv[1:] == ['list', '-H', '-o', 'health', {pool!r}], sys.argv\n{answer}\n")
        zpool.chmod(0o755)
        lock_prefix = storage.GUARD_LOCK.split("@NAME@")[0]
        assert command.count(lock_prefix) == 1 and command.count(storage.ZPOOL) == 1 and command.count(storage.FLOCK) == 1
        assert command.count(target) == 1, "#797: the target written once (T)"
        flock = flock or shutil.which("flock") or str(self.stand_in_flock())
        command = (command.replace(lock_prefix, f"{lock or self.directory}/guard-").replace(storage.FLOCK, flock)
                   .replace(storage.ZPOOL, str(zpool)).replace(storage.ZFS, str(self.binary)))
        result = subprocess.run(["sh", "-c", command + ("" if stdout else " > /dev/null")],
                                env={**os.environ, "FAKE_ZFS": str(self.path), **(env or {})}, capture_output=True, text=True)
        return (result.returncode, result.stderr) + ((result.stdout,) if stdout else ())

    def lock(self, target):
        return self.directory / f"guard-{target.replace('/', '_')}.lock"

    def stand_in_flock(self):
        path = self.directory / "flock"
        path.write_text(f"#!{sys.executable}\nimport fcntl, sys\nassert sys.argv[1:] == ['-n', '-E', '75', '9']\n"
                        "try:\n    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept OSError:\n    sys.exit(75)\n")
        path.chmod(0o755)
        return path


def replicate(source, destination, target, now=None):
    """A model of one run of the replication as zettarepl 25.10.7 and OpenZFS 2.3.4 do it (the reference doc, "Incremental
    base", "Receive", "What stops it"); returns None or the error the run ends with. Per dataset of the source, in
    order: the base is the newest snapshot whose name both sides have (no GUID check in 25.10.7); none: the run fails
    (allow_from_scratch false). zfs recv -F: the destination's snapshots newer than the base are removed, unless one is
    held (EBUSY) or the base differs in GUID (the stream's from-snapshot is not there), which fails that receive and
    removes nothing. `source` None: unavailable; `destination` None: unavailable."""
    if source is None:
        return "source: dataset does not exist"
    if destination is None:
        return "destination pool: I/O error (SUSPENDED)"
    for rel, snapshots in source.items():
        name = target + rel
        mine = destination.setdefault(name, [])
        theirs = {s["name"]: s for s in snapshots}
        common = [s for s in mine if s["name"] in theirs]
        if not mine:
            mine.extend(copy.deepcopy([{**s, "holds": []} for s in snapshots]))
            continue
        if not common:
            return f"{name}: no incremental base on the destination (replication from scratch is not allowed)"
        base = max(common, key=lambda s: [x["name"] for x in snapshots].index(s["name"]))
        if base["guid"] != theirs[base["name"]]["guid"]:
            return f"{name}: destination has snapshot {base['name']} of another dataset (its GUID differs): receive refused"
        newer = mine[mine.index(base) + 1:]
        if any(s["holds"] for s in newer):
            return f"{name}@{next(s for s in newer if s['holds'])['name']}: dataset is busy (held): forced receive refused"
        del mine[mine.index(base) + 1:]
        order = [x["name"] for x in snapshots]
        mine.extend(copy.deepcopy([{**s, "holds": []} for s in snapshots[order.index(base["name"]) + 1:]]))
    return None


def expire(destination, now, lifetime):
    """The destination's own retention: snapshots older than `lifetime` hours removed, held ones skipped."""
    for name, snapshots in destination.items():
        destination[name] = [s for s in snapshots if s["holds"] or now - s["hour"] < lifetime]


def test_guard_scenarios():
    """Comment 1968 of #720, requirement 1: per scenario the documented behaviour, on the guard's real command against
    a fake zfs, and on a model of the receive (replicate above). What only the live NAS can show (that zettarepl and ZFS
    do what the model says) is the lead's scratch test: docs/guides/garage.md, "Live check of the guard"."""
    target = "backup-pool/backups/garage/fast-pool-garage"
    children = ("", "/data", "/meta")
    with tempfile.TemporaryDirectory() as directory:
        zfs = FakeZFS(directory)
        # Nothing received yet: the guard does nothing and succeeds.
        assert zfs.guard(target) == (0, ""), zfs.guard(target)
        # #793: the replica's listing failing otherwise (not "does not exist") is a failed run, said on stderr; it was
        # hidden by the pipeline's loop, exit 0.
        code, err = zfs.guard(target, env={"FAKE_ZFS_LIST_FAILS": "cannot iterate filesystems: I/O error"})
        assert code == 1 and f"guard: zfs list of {target} failed: cannot iterate filesystems: I/O error" in err, (code, err)

        def source_at(hours, guid="a"):
            return {rel: [{"name": f"garage-hourly-{h:02d}", "guid": f"{guid}{rel}{h}", "hour": h, "holds": []} for h in hours]
                    for rel in children}

        def held(state):
            return {(name, s["name"]) for name, snaps in state.items() for s in snaps if storage.GUARD_TAG in s["holds"]}

        def names(state, rel=""):
            return [s["name"] for s in state[target + rel]]

        def run_guard():
            code, err = zfs.guard(target)
            assert code == 0, err

        def step(source):
            state = zfs.load()
            error = replicate(source, state, target)
            zfs.save(state)
            run_guard()
            return error

        # Normal runs: each newest copy held, the older ones released; the receive is never stopped by the guard
        # (nothing newer than its base exists on the replica).
        assert step(source_at(range(0, 4))) is None
        assert held(zfs.load()) == {(target + rel, "garage-hourly-03") for rel in children}
        for hour in range(4, 8):
            assert step(source_at(range(0, hour + 1))) is None
        assert held(zfs.load()) == {(target + rel, "garage-hourly-07") for rel in children}
        assert zfs.guard(target)[0] == 0 and held(zfs.load()) == {(target + rel, "garage-hourly-07") for rel in children}, "idempotent"
        before = copy.deepcopy(zfs.load())

        # 1. A source snapshot deleted by hand (not the newest): the next run succeeds, the replica keeps its copy
        #    until its own retention.
        source = source_at([h for h in range(0, 9) if h != 4])
        assert step(source) is None and "garage-hourly-04" in names(zfs.load())
        before = copy.deepcopy(zfs.load())
        # 2. The source's newest snapshots deleted, 3. a rollback (which removes them the same way): the run fails on
        #    the held newest copy and removes nothing; it keeps failing (7. repeated failures) and reports each time.
        for rolled_back in (source_at(range(0, 6)), source_at(list(range(0, 6)) + [9])):
            for _ in range(3):
                error = step(rolled_back)
                assert error and "busy (held)" in error, error
                assert zfs.load() == before, "nothing removed from the replica"
        # 4. An inconsistent chain: no common snapshot, or the same names on a recreated source (other GUIDs): refused.
        error = step(source_at(range(20, 22)))
        assert error and "no incremental base" in error and zfs.load() == before, error
        error = step(source_at(range(0, 9), guid="b"))
        assert error and "GUID differs" in error and zfs.load() == before, error
        # 6. The destination unavailable: the run fails, the replica is untouched; the source keeps the snapshots not
        #    yet sent (hold_pending_snapshots: tested as the fixed option above).
        assert replicate(source_at(range(0, 12)), None, target).startswith("destination pool")
        assert zfs.load() == before
        # 5. The source unavailable (fast-pool lost): runs fail; the replica's retention goes on, the guard's hold
        #    keeps the newest copy of each dataset past its lifetime: one recovery point never expires by itself.
        assert replicate(None, zfs.load(), target).startswith("source")
        state = zfs.load()
        expire(state, now=8 + 72, lifetime=48)
        zfs.save(state)
        run_guard()
        assert {rel: names(zfs.load(), rel) for rel in children} == {rel: ["garage-hourly-08"] for rel in children}, zfs.load()

        # The operator's decision after a rollback (the guide's procedure): guard disabled, holds released, one run:
        # then and only then the newer copies go, and the guard holds the new newest again.
        state = copy.deepcopy(before)
        for snaps in state.values():
            for s in snaps:
                s["holds"] = []
        assert replicate(source_at(list(range(0, 6)) + [9]), state, target) is None
        assert names(state)[-2:] == ["garage-hourly-05", "garage-hourly-09"] and "garage-hourly-08" not in names(state)
        zfs.save(state)
        run_guard()
        assert held(zfs.load()) == {(target + rel, "garage-hourly-09") for rel in children}

        # A zfs failure ends the guard non-zero (TrueNAS marks the job failed and mails stderr): a snapshot vanishing
        # under it, here a hold that cannot be placed.
        state = zfs.load()
        state[target][-1]["holds"] = []
        zfs.save(state)
        broken = FakeZFS.SCRIPT.replace('elif a[0] == "hold" and len(a) == 3:', 'elif a[0] == "hold" and len(a) == 3:\n    sys.exit("cannot hold: pool I/O is currently suspended")')
        zfs.binary.write_text(f"#!{sys.executable}\n{broken}")
        code, err = zfs.guard(target)
        assert code != 0 and "suspended" in err, (code, err)
        zfs.binary.write_text(f"#!{sys.executable}\n{FakeZFS.SCRIPT}")

        # Review 1990, finding 1: the destination pool unavailable (SUSPENDED, FAULTED, UNAVAIL: zfs hold and release
        # would block): the run ends at once, exit 0, before any zfs call, one line on stdout (hidden by TrueNAS);
        # TrueNASPoolUnhealthy says it. DEGRADED still guards. A pool zpool cannot read: exit 1 (the job marked failed).
        calls = Path(directory) / "zfs-called"
        trap = f"#!{sys.executable}\nopen({str(calls)!r}, 'a').write('called\\n')\nimport sys\nsys.exit(3)\n"
        saved = zfs.binary.read_text()
        zfs.binary.write_text(trap)
        for health in ("SUSPENDED", "FAULTED", "UNAVAIL", "OFFLINE", "REMOVED"):
            code, err, out = zfs.guard(target, health=health, stdout=True)
            assert (code, err, out) == (0, "", f"guard skipped: backup-pool is {health}\n"), (health, code, err, out)
        assert not calls.exists(), "no zfs call on an unavailable pool"
        code, err = zfs.guard(target, health=None)
        assert code == 1 and "no such pool" in err and not calls.exists(), (code, err)
        zfs.binary.write_text(saved)
        state = zfs.load()
        state[target][-1]["holds"] = []
        zfs.save(state)
        assert zfs.guard(target, health="DEGRADED") == (0, "") and storage.GUARD_TAG in zfs.load()[target][-1]["holds"]
        # Two runs never overlap: while one holds the replica's lock, the next ends at once (exit 0), no zfs call.
        import fcntl
        zfs.binary.write_text(trap)
        with open(zfs.lock(target), "w") as held_lock:
            fcntl.flock(held_lock, fcntl.LOCK_EX)
            assert zfs.guard(target) == (0, "") and not calls.exists(), "a second run while the first holds the lock"
        zfs.guard(target)
        assert calls.exists(), "the lock released: the next run reaches zfs again"
        calls.unlink()
        # Review 1997: only a busy lock (flock's 75) is a quiet skip. A flock that is gone, or a lock file that cannot be
        # opened, fails the run (exit 1, a line on stderr, mailed by TrueNAS) before any zfs call.
        code, err = zfs.guard(target, flock=str(Path(directory) / "no-such-flock"))
        assert code == 1 and "guard: flock exited 127" in err and not calls.exists(), (code, err)
        code, err = zfs.guard(target, lock=Path(directory) / "no-such-dir")
        assert code != 0 and err and not calls.exists(), (code, err)
        failing = Path(directory) / "failing-flock"
        failing.write_text("#!/bin/sh\nexit 1\n")
        failing.chmod(0o755)
        code, err = zfs.guard(target, flock=str(failing))
        assert code == 1 and "guard: flock exited 1" in err and not calls.exists(), (code, err)
        assert "-n -E 75 9" in storage.guard_command(target)
        zfs.binary.write_text(saved)
        # Each replica has its own lock, under /run: the path the command computes is the target with / as _ (#797: the
        # command derives it from T instead of writing the target twice), and a run of another replica is not held up by
        # this one's lock.
        other = "backup-pool/backups/other/x"
        lock_expression = storage.guard_command(other).split(";exec 9>")[1].split("||")[0]
        computed = subprocess.run(["sh", "-c", f"T={other}; echo {lock_expression}"], capture_output=True, text=True).stdout
        assert computed == "/run/homelab-iac-guard-backup-pool_backups_other_x.lock\n", computed
        with open(zfs.lock(target), "w") as held_lock:
            fcntl.flock(held_lock, fcntl.LOCK_EX)
            state = zfs.load()
            state[other] = [{"name": "x-1", "guid": "x1", "hour": 1, "holds": []}]
            zfs.save(state)
            assert zfs.guard(other) == (0, "") and storage.GUARD_TAG in zfs.load()[other][0]["holds"], "another replica's lock"
    # The command names its target only through the tool, after the name is checked.
    for bad in ("backup-pool/x; rm -rf /", "backup-pool/$(id)", "noslash", "backup-pool/a b"):
        try:
            storage.guard_command(bad)
        except storage.Invalid:
            continue
        raise AssertionError(f"{bad!r} accepted")


def test_dump_declarations():
    """#761: the file's dumps refused before any connection when they could not be put in a command safely, or would
    write where a receive rolls back; the cron job created, corrected and never deleted, another reported."""
    (dump,) = storage.load()["dumps"]
    assert dump == {"name": "forgejo", "app": "forgejo", "service": "postgres", "target": "backup-pool/backups/forgejo/database-dump",
                    "schedule": {"minute": "15", "hour": "0", "dom": "*", "month": "*", "dow": "*"}, "enabled": True}, dump

    def change(**values):
        return lambda d: d["dumps"][0].update(values)
    invalid(change(service="postgres; rm -rf /"), "dump forgejo: service is the compose service of the app's PostgreSQL")
    invalid(change(app="Forgejo"), "dump forgejo: app is the TrueNAS app's name")
    invalid(change(name="forgejo dump"), "dump forgejo dump: a name of lower-case letters, digits and -, once")
    invalid(change(target="backup-pool/backups/forgejo/elsewhere"), "target backup-pool/backups/forgejo/elsewhere is a filesystem this file declares")
    invalid(change(target="backup-pool/pbs-datastore"), "target backup-pool/pbs-datastore is a filesystem this file declares")
    invalid(change(target="backup-pool/backups/garage"), "target backup-pool/backups/garage is or holds a replica")
    invalid(change(schedule={"minute": "*/5"}), "schedule gives a fixed minute and hour")
    invalid(change(user="nobody"), "dump forgejo: not a field of a dump: user")
    invalid(lambda d: d["dumps"].append(dict(d["dumps"][0])), "a name of lower-case letters, digits and -, once")
    nas = live()
    document = storage.load()
    (job,) = [c for c in nas.crons if c["description"].startswith(storage.DUMP_PREFIX)]
    assert job["description"] == "homelab-iac database dump: forgejo -> backup-pool/backups/forgejo/database-dump"
    assert job["user"] == "root" and job["enabled"] and (job["stdout"], job["stderr"]) == (True, False), "stderr mailed"
    assert job["command"] == storage.dump_command(dump) and job["schedule"] == {"minute": "15", "hour": "0", "dom": "*", "month": "*", "dow": "*"}
    assert run(storage.cmd_plan, nas, document)[0] == 0
    job.update(enabled=False, command="true")
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "dump forgejo: 2 to change" in out and "  enabled: False -> True" in out, out
    assert run(storage.cmd_apply, nas, document)[0] == 0 and job["enabled"] and job["command"] == storage.dump_command(dump)
    nas.crons.append({**copy.deepcopy(job), "id": 499, "description": storage.DUMP_PREFIX + "old -> backup-pool/backups"})
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and f"cron job '{storage.DUMP_PREFIX}old -> backup-pool/backups' (id 499): on TrueNAS, not in the file (left alone)" in out, out
    nas.crons.append({**copy.deepcopy(job), "id": 498})
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 1 and "REFUSED dump forgejo: 2 cron jobs on TrueNAS have its description" in out, out
    # The command names only what the file says, nothing a shell would expand from the file.
    command = storage.dump_command(dump)
    # #797: the app and service are set once (a="ix-<app> <service>", then $1 and $2 in the labels) and the target once
    # (T, then d=/mnt/$T): the scenarios below check the exact docker and zfs arguments they produce.
    assert 'a="ix-forgejo postgres";set -- $a;' in command
    assert "-f label=com.docker.compose.project=$1 -f label=com.docker.compose.service=$2" in command
    assert command.count("backup-pool/backups/forgejo/database-dump") == 1 and "d=/mnt/$T;" in command
    assert "pg_dump -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\" -Fc" in command
    assert "PGPASSWORD" not in command and "password" not in command.lower(), "no credential on the command line"
    assert "%" not in command, "cron reads an unescaped % as a newline: the command holds none"
    cli = subprocess.run([sys.executable, str(ROOT / "scripts/truenas-storage.py"), "dump-command", "forgejo"], capture_output=True, text=True)
    assert cli.returncode == 0 and cli.stdout.strip() == command, cli


def test_command_lengths():
    """#797: TrueNAS refuses a cron command over 1024 characters (cronjob.update: "data.command: String should have at
    most 1024 characters"), and the apply of 2026-12-23 stopped half way on it (datasets and replications written,
    no Forgejo guard, no dump). Every command the file makes fits; the budget left for the names is stated and measured;
    a file whose command would not fit is refused by load(), so plan and apply stop before connecting."""
    document = storage.load()
    jobs = [storage.guard_job(r) for r in document["replications"]] + [storage.dump_job(d) for d in document["dumps"]]
    assert len(jobs) == 5, [j["description"] for j in jobs]
    lengths = {job["description"]: len(job["command"]) for job in jobs}
    assert all(n <= storage.COMMAND_MAX == 1024 for n in lengths.values()), lengths
    # The budget the module's comment states: a guard has 183 characters for its target (backup-pool's replicas), a
    # dump 116 for name, app, service and target together. One more is refused, naming the job and the length.
    pool = "backup-pool/"
    longest = pool + "r" * (183 - len(pool))
    assert storage.DATASET_NAME.fullmatch(longest) and len(storage.guard_command(longest)) == 1024
    assert len(storage.guard_command(longest + "r")) == 1025
    (dump,) = document["dumps"]
    used = sum(len(dump[k]) for k in ("name", "app", "service", "target"))
    widest = {**dump, "target": dump["target"] + "d" * (116 - used)}
    assert len(storage.dump_command(widest)) == 1024 and len(storage.dump_command({**widest, "target": widest["target"] + "d"})) == 1025
    # At the name patterns' own maxima (63 characters for a dump's name, app and service) the dump keeps 116 - 3 * 63 < 0:
    # the patterns alone do not bound the command; COMMAND_MAX in load() does, for every field at once.
    rep = document["replications"][0]
    problems = storage.command_lengths([{**rep, "target": longest + "r"}], [])
    assert problems == [f"cron job '{storage.GUARD_PREFIX}{rep['name']}': its command is 1025 characters, TrueNAS takes at most "
                        "1024 (shorten the names it holds)"], problems
    problems = storage.command_lengths([], [{**widest, "target": widest["target"] + "d"}])
    assert problems == [f"cron job '{storage.DUMP_PREFIX}forgejo -> {widest['target']}d': its command is 1025 characters, "
                        "TrueNAS takes at most 1024 (shorten the names it holds)"], problems

    # Refused by load(), so `plan` and `apply` stop before any connection: a replica's target and a dump's target too long
    # for their commands, declared like any other (their datasets exist in the file).
    long_rep = "backup-pool/backups/garage/" + "g" * (184 - len("backup-pool/backups/garage/"))
    long_dump = dump["target"] + "-" + "d" * (116 - used)

    def lengthen(document):
        for rep in document["replications"]:
            if rep["name"] == "garage-to-backup-pool":
                rep["target"] = long_rep
        for entry in document["datasets"]:
            if entry["name"] == dump["target"]:
                entry["name"] = long_dump
        for task in document["snapshot_tasks"]:
            if task["dataset"] == dump["target"]:
                task["dataset"] = long_dump
        document["dumps"][0]["target"] = long_dump
    try:
        variant(lengthen)
        raise AssertionError("commands over TrueNAS's limit accepted")
    except storage.Invalid as error:
        lines = str(error).splitlines()
        assert lines == [f"cron job '{storage.GUARD_PREFIX}garage-to-backup-pool': its command is 1025 characters, TrueNAS "
                         "takes at most 1024 (shorten the names it holds)",
                         f"cron job '{storage.DUMP_PREFIX}forgejo -> {long_dump}': its command is 1025 characters, TrueNAS "
                         "takes at most 1024 (shorten the names it holds)"], lines
    document_text = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    lengthen(document_text)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "storage.yaml"
        path.write_text(yaml.safe_dump(document_text))
        real_load = storage.load
        with mock.patch.object(storage, "load", lambda: real_load(path)), mock.patch.object(storage, "ROOT", Path(directory)), \
                mock.patch.object(storage, "FILE", path), \
                mock.patch.object(storage, "connect", lambda: (_ for _ in ()).throw(AssertionError("connected"))):
            for argv in (["plan"], ["apply"]):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"TRUENAS_STORAGE_APPROVED": "yes"}):
                    try:
                        storage.main(argv)
                        raise AssertionError(f"{argv} went on")
                    except SystemExit as stop:
                        assert stop.code == 1 and "its command is 1025 characters" in err.getvalue(), (argv, stop.code, err.getvalue())


def test_guards_before_replications():
    """#797: the apply of 2026-12-23 created Forgejo's three replications, then stopped at their guards (TrueNAS refused
    the commands): the replications ran unguarded. Now every guard is written before any replication, and an apply
    stopped there is resumed by the next one (it plans again from TrueNAS: only what is left)."""
    nas = today()
    document = storage.load()
    assert run(storage.cmd_apply, nas, document)[0] == 0
    writes = [(w[0], w[1]["description"] if w[0] == "cronjob.create" else w[1]["name"] if w[0] == "replication.create" else None)
              for w in nas.writes()]
    for rep in document["replications"]:
        guard = writes.index(("cronjob.create", storage.GUARD_PREFIX + rep["name"]))
        assert guard < min(i for i, w in enumerate(writes) if w[0] == "replication.create"), (rep["name"], writes)
    # TrueNAS refusing a guard (as cronjob.create did with "data.command: String should have at most 1024 characters"):
    # the apply stops with no replication written; the next apply, the refusal gone, creates the rest and ends clean.
    nas = today()
    real_call = nas.call

    def refusing(method, *params):
        if method == "cronjob.create" and params[0]["description"].startswith(storage.GUARD_PREFIX):
            nas.calls.append((method, *copy.deepcopy(params)))
            raise RuntimeError("cronjob.create: [EINVAL] data.command: String should have at most 1024 characters")
        return real_call(method, *params)
    nas.call = refusing
    # #824 G1: the refusal ends the apply with exit 1 and a summary (no exception), still before anything after it
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 1 and "Traceback" not in out, out
    guard = f"cronjob.create {storage.GUARD_PREFIX}"
    assert re.search(rf"truenas-storage: {re.escape(guard)}\S.* failed: cronjob\.create: \[EINVAL\] data\.command: String "
                     r"should have at most 1024 characters; \d+ of \d+ action\(s\) applied before it \(listed above\), the "
                     r"rest not tried", out), out
    assert not [w for w in nas.writes() if w[0].startswith("replication.")], "no replication without its guard"
    assert [w for w in nas.writes() if w[0] == "pool.dataset.create"], "the writes before it stay (no rollback)"
    refused = [w for w in nas.writes() if w[0] == "cronjob.create" and w[1]["description"].startswith(storage.GUARD_PREFIX)]
    assert len(refused) == 1 and nas.writes()[-1] == refused[0], "the refused guard is the last write tried: " \
        f"nothing after it ({nas.writes()[-3:]})"
    nas.call = real_call
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0 and "-- read again from TrueNAS --" in out, out
    assert run(storage.cmd_plan, nas, document)[0] == 0, "nothing left after the resumed apply"


def test_dump_scenarios():
    """#761: the dump's real command (sh -c, stdout discarded, as TrueNAS runs it) against fakes for flock, zpool, zfs and
    docker: the dump replaces the file only after a successful pg_dump that wrote something; every failure keeps the
    previous dump, removes the partial one and says why on stderr; a busy lock or an unavailable pool ends quietly."""
    (dump,) = storage.load()["dumps"]
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        target = work / "mnt" / dump["target"]
        target.mkdir(parents=True)
        state = work / "state"

        def fake(name, body):
            path = work / name
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)
            return str(path)
        zpool = fake("zpool", 'test "$*" = "list -H -o health backup-pool" || exit 9; cat "$FAKE/health"\n')
        zfs = fake("zfs", 'test "$*" = "get -H -o value mounted,mountpoint backup-pool/backups/forgejo/database-dump" || exit 9; cat "$FAKE/mounted"\n')
        docker = fake("docker", 'case "$1" in\n'
                      ' ps) test "$*" = "ps -q -f label=com.docker.compose.project=ix-forgejo -f label=com.docker.compose.service=postgres" || exit 9; cat "$FAKE/containers";;\n'
                      ' exec) test "$2" = c1 && test "$3" = sh && test "$4" = -c || exit 9; echo "$5" > "$FAKE/script"; cat "$FAKE/dump"; exit "$(cat "$FAKE/rc")";;\n'
                      ' *) exit 9;;\nesac\n')
        flock = shutil.which("flock") or FakeZFS(directory).stand_in_flock()
        lock = work / "dump.lock"
        command = storage.dump_command(dump)
        for original, replacement in ((storage.DUMP_LOCK.replace("@NAME@", "$N"), str(lock)), (storage.FLOCK, str(flock)),
                                      (storage.ZPOOL, zpool), (storage.ZFS, zfs), (storage.DOCKER, docker),
                                      ("d=/mnt/$T;", f"d={work}/mnt/$T;")):
            assert original in command, original
            command = command.replace(original, replacement)

        def setup(health="ONLINE", mounted=None, containers="c1\n", dump_bytes="PGDMP-new", rc=0):
            state.mkdir(exist_ok=True)
            (state / "health").write_text(health + "\n")
            (state / "mounted").write_text(mounted if mounted is not None else f"yes\n{target}\n")
            (state / "containers").write_text(containers)
            (state / "dump").write_text(dump_bytes)
            (state / "rc").write_text(str(rc))

        def go():
            result = subprocess.run(["sh", "-c", command + " > /dev/null"], env={**os.environ, "FAKE": str(state)},
                                    capture_output=True, text=True)
            return result.returncode, result.stderr
        final, partial = target / "forgejo.dump", target / "forgejo.dump.partial"
        setup()
        assert go() == (0, "") and final.read_text() == "PGDMP-new" and not partial.exists()
        assert final.stat().st_mode & 0o777 == 0o600, oct(final.stat().st_mode)
        assert (state / "script").read_text().strip() == 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc', "expanded in the container"
        for kwargs, message in (({"rc": 1, "dump_bytes": "PGDMP-trunc"}, "dump: pg_dump in ix-forgejo postgres failed; the previous dump is kept"),
                                ({"dump_bytes": ""}, "dump: pg_dump in ix-forgejo postgres failed; the previous dump is kept"),
                                ({"containers": ""}, "dump: not exactly one running container of ix-forgejo postgres"),
                                ({"containers": "c1\nc2\n"}, "dump: not exactly one running container of ix-forgejo postgres"),
                                ({"mounted": f"no\n{target}\n"}, "is not mounted at"),
                                ({"mounted": "yes\n/mnt/elsewhere\n"}, "is not mounted at")):
            setup(**kwargs)
            code, err = go()
            assert code == 1 and message in err, (kwargs, code, err)
            assert final.read_text() == "PGDMP-new" and not partial.exists(), kwargs
        # A partial left by a crash (no shell left to remove it) is removed by the next run, whatever its outcome.
        partial.write_text("PGDMP-crashed")
        setup(containers="")
        assert go()[0] == 1 and not partial.exists() and final.read_text() == "PGDMP-new"
        # The container list as docker prints it: one id per line, or several on one line: one container only.
        setup(containers="c1 c2\n")
        assert go()[0] == 1 and final.read_text() == "PGDMP-new"
        # The pool unavailable: skipped quietly (TrueNASPoolUnhealthy says it), nothing touched; unreadable: a failure.
        setup(health="SUSPENDED", dump_bytes="PGDMP-other")
        assert go() == (0, "") and final.read_text() == "PGDMP-new"
        (state / "health").write_text("")
        Path(zpool).write_text("#!/bin/sh\nexit 1\n")
        assert go()[0] == 1 and final.read_text() == "PGDMP-new"
        Path(zpool).write_text('#!/bin/sh\ncat "$FAKE/health"\n')
        # A run still going holds the lock: the next one ends at once, exit 0, nothing touched.
        setup(dump_bytes="PGDMP-other")
        holder = subprocess.Popen(["sh", "-c", f"exec 9>{lock}; {flock} -n 9 && exec sleep 5"])
        try:
            import time
            time.sleep(0.5)
            assert go() == (0, "") and final.read_text() == "PGDMP-new", "a busy lock: quiet, the dump untouched"
        finally:
            holder.kill()
            holder.wait()
        assert go() == (0, "") and final.read_text() == "PGDMP-other", "the lock free again: the next run dumps"


def test_acl_declared_locally():
    """#982: an observed dataset's acltype and aclmode made local, never changed; one update of exactly those two."""
    data, postgres = "fast-pool/apps/forgejo/data", "fast-pool/apps/forgejo/postgres"
    document = storage.load()
    assert document["acl"] == {data: {"acltype": "NFSV4", "aclmode": "PASSTHROUGH"},
                               postgres: {"acltype": "NFSV4", "aclmode": "PASSTHROUGH"}}, document["acl"]
    assert "tank/forgejo_repos" in document["observed"] and "tank/forgejo_repos" not in document["acl"]

    def observed_entry(entry):
        return lambda d: d["observed"].__setitem__(0, entry)
    # The file: both properties and nothing else, values TrueNAS takes, combinations its middleware takes.
    for entry, expected in (
            ({"name": data, "acltype": "NFSV4"}, "both properties and nothing else"),
            ({"name": data, "acltype": "NFSV4", "aclmode": "PASSTHROUGH", "aclinherit": "PASSTHROUGH"}, "both properties and nothing else"),
            ({"name": data, "acltype": "NFSV4", "aclmode": "PASSTHROUGH", "recursive": True}, "both properties and nothing else"),
            ({"name": data, "acltype": "INHERIT", "aclmode": "PASSTHROUGH"}, "acltype is one of NFSV4, POSIX, OFF"),
            ({"name": data, "acltype": "NFSV4", "aclmode": "GROUPMASK"}, "aclmode one of PASSTHROUGH, RESTRICTED, DISCARD"),
            ({"name": data, "acltype": "NFSV4", "aclmode": "DISCARD"}, "acltype NFSV4 with aclmode DISCARD"),
            ({"name": data, "acltype": "POSIX", "aclmode": "PASSTHROUGH"}, "acltype POSIX with aclmode PASSTHROUGH"),
            ({"acltype": "NFSV4", "aclmode": "PASSTHROUGH"}, "observed (no name)")):
        invalid(observed_entry(entry), expected)
    invalid(observed_entry({"name": "fast-pool/garage", "acltype": "NFSV4", "aclmode": "PASSTHROUGH"}),
            "observed fast-pool/garage: a dataset path that this file does not declare")
    # Review of #982: an entry listed twice (with or without a declaration); a declaration outside the file's pools.
    invalid(lambda d: d["observed"].append({"name": data, "acltype": "NFSV4", "aclmode": "PASSTHROUGH"}),
            f"observed {data}: listed twice")
    invalid(lambda d: d["observed"].append(data), f"observed {data}: listed twice")
    invalid(lambda d: d["observed"].append("tank/forgejo_repos"), "observed tank/forgejo_repos: listed twice")
    invalid(observed_entry({"name": "tank/other", "acltype": "NFSV4", "aclmode": "PASSTHROUGH"}),
            "observed tank/other: acltype and aclmode are declared only on a dataset of the file's pools (app-pool, backup-pool, fast-pool)")
    assert "tank/other" in variant(lambda d: d["observed"].append("tank/other"))["observed"], "a bare name outside the pools stays allowed"
    assert variant(observed_entry({"name": data, "acltype": "nfsv4", "aclmode": "passthrough"}))["acl"][data] == {
        "acltype": "NFSV4", "aclmode": "PASSTHROUGH"}, "written in either case, compared upper case"
    assert variant(observed_entry({"name": data, "acltype": "POSIX", "aclmode": "DISCARD"}))["acl"][data]["acltype"] == "POSIX"

    # Today (#980): inherited from the app's parent. The plan: values and sources, "set locally", nothing else for them.
    nas = live()   # a rebuild applied: every object in place, the declarations already applied
    assert all(nas.datasets[n][k]["source"] == "LOCAL" for n in (data, postgres) for k in ACL_KEYS)
    nas = today()
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and not nas.writes(), out
    for name in (data, postgres):
        assert (f"{name}: set locally, values unchanged: acltype NFSV4 (INHERITED from fast-pool/apps/forgejo), aclmode "
                "PASSTHROUGH (INHERITED from fast-pool/apps/forgejo)") in out, out
        assert ("  aclinherit PASSTHROUGH (INHERITED from fast-pool/apps/forgejo): set locally too, same value (TrueNAS adds it "
                "to the update)") in out, out
    # The first live plan (2026-12-24) was refused: the default query answers aclinherit null. The three are read by a
    # query that names them, one dataset at a time, and the plan's own query is unchanged.
    assert all(d["aclinherit"] is None for d in nas.call("pool.dataset.query", [], {"extra": {"flat": True}}))
    narrow = [c for c in nas.calls if c[0] == "pool.dataset.query" and c[1]]
    assert [c[1][0][2] for c in narrow] == [data, postgres], narrow
    assert all(c[2] == {"extra": {"flat": True, "retrieve_children": False, "properties": ["acltype", "aclmode", "aclinherit"]}}
               for c in narrow), narrow
    # The replicas, read only: not there before the first run.
    assert ("backup-pool/backups/forgejo/fast-pool-apps-forgejo-data: replica of fast-pool/apps/forgejo/data, not there yet: "
            "whether it carries acltype and aclmode is not known") in out, out
    assert "tank-forgejo_repos: replica of" not in out, "a dataset without a declaration gets no replica line"

    # The apply, alone (every other object in place): one pool.dataset.update per dataset, exactly the two properties,
    # then the read-back; the next plan says no change; a second apply writes nothing.
    nas = live()
    for name in (data, postgres):
        inherited_acl(nas.datasets[name], "fast-pool/apps/forgejo")
    mark = len(nas.writes())
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0, out
    assert nas.writes()[mark:] == [("pool.dataset.update", data, {"acltype": "NFSV4", "aclmode": "PASSTHROUGH"}),
                                   ("pool.dataset.update", postgres, {"acltype": "NFSV4", "aclmode": "PASSTHROUGH"})], nas.writes()[mark:]
    assert not any(c[0] in ("filesystem.setacl", "filesystem.setperm", "filesystem.chown") for c in nas.calls[mark:])
    assert (f"{data}: acltype NFSV4, aclmode PASSTHROUGH set locally (read back: values unchanged, source LOCAL; aclinherit "
            "PASSTHROUGH)") in out, out
    assert f"{data}: acltype NFSV4, aclmode PASSTHROUGH, set locally: no change" in out.split("-- read again from TrueNAS --")[1]
    assert {k: (nas.datasets[data][k]["value"], nas.datasets[data][k]["source"]) for k in ACL_KEYS} == {
        "acltype": ("NFSV4", "LOCAL"), "aclmode": ("PASSTHROUGH", "LOCAL"), "aclinherit": ("PASSTHROUGH", "LOCAL")}
    mark = len(nas.writes())
    assert run(storage.cmd_apply, nas, document)[0] == 0 and len(nas.writes()) == mark, "a second apply changes nothing"

    # Refused, nothing written: a declared value that differs from the effective one (a declaration never changes a
    # value), an aclinherit the middleware's addition would change, an unreadable value or source.
    for state, expected in (
            ({"acltype": acl_prop("POSIX", "INHERITED", "fast-pool/apps/forgejo"), "aclmode": acl_prop("DISCARD", "INHERITED")},
             f"{data}: acltype is POSIX on TrueNAS, the file declares NFSV4: a declaration only makes an inherited value local, it never changes one"),
            ({"aclmode": acl_prop("RESTRICTED", "INHERITED")}, f"{data}: aclmode is RESTRICTED on TrueNAS, the file declares PASSTHROUGH"),
            ({"aclmode": acl_prop("RESTRICTED")}, f"{data}: aclmode is RESTRICTED on TrueNAS"),
            ({"aclinherit": acl_prop("RESTRICTED", "INHERITED")},
             f"{data}: aclinherit is RESTRICTED: TrueNAS's middleware adds aclinherit PASSTHROUGH to an update of acltype NFSV4, which would change it"),
            ({"aclinherit": None}, f"{data}: aclinherit is unreadable"),
            ({"acltype": None}, f"{data}: acltype or its source unreadable on TrueNAS: nothing is set"),
            ({"aclmode": dict(acl_prop("PASSTHROUGH"), source=None)}, f"{data}: aclmode or its source unreadable on TrueNAS")):
        nas = live()
        inherited_acl(nas.datasets[data], "fast-pool/apps/forgejo")
        for key, value in state.items():
            if value is None:
                del nas.datasets[data][key]
            else:
                nas.datasets[data][key] = value
        refused(nas, document, expected)
    # An answer for another dataset, or two answers, is no reading of this one: refused as unreadable.
    for answer in (lambda real: real("pool.dataset.query", [["id", "=", postgres]], ACL_QUERY_OPTIONS),
                   lambda real: real("pool.dataset.query", [["id", "=", data]], ACL_QUERY_OPTIONS) * 2):
        nas = live()
        inherited_acl(nas.datasets[data], "fast-pool/apps/forgejo")
        real = nas.call

        def call(method, *params, real=real, answer=answer):
            if method == "pool.dataset.query" and params and params[0] and params[0][0][2] == data:
                return answer(real)
            return real(method, *params)
        nas.call = call
        refused(nas, document, f"{data}: acltype or its source unreadable on TrueNAS: nothing is set")
    # One local and one inherited: still one call of both.
    nas = live()
    nas.datasets[data]["aclmode"] = acl_prop("PASSTHROUGH", "INHERITED", "fast-pool/apps/forgejo")
    mark = len(nas.writes())
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert nas.writes()[mark:] == [("pool.dataset.update", data, {"acltype": "NFSV4", "aclmode": "PASSTHROUGH"})]

    # Re-read right before the update (review of #982): a value or a source that changed since the plan refuses the
    # update, nothing is set and the rest is not tried. The change happens after the plan's read, before the apply's.
    for change, shown in (
            ({"aclmode": acl_prop("RESTRICTED", "INHERITED", "fast-pool/apps/forgejo")}, "aclmode RESTRICTED (INHERITED from fast-pool/apps/forgejo)"),
            ({"aclinherit": acl_prop("PASSTHROUGH")}, "aclinherit PASSTHROUGH (LOCAL)"),
            ({"acltype": acl_prop("NFSV4", "INHERITED", "fast-pool/apps")}, "acltype NFSV4 (INHERITED from fast-pool/apps)")):
        nas = live()
        for name in (data, postgres):
            inherited_acl(nas.datasets[name], "fast-pool/apps/forgejo")
        real, reads = nas.call, []

        def call(method, *params, real=real, change=change, nas=nas, reads=reads):
            if method == "pool.dataset.query" and params and params[0] and params[0][0][2] == data:
                reads.append(1)
                if len(reads) == 2:   # the first is the plan's, the second the one right before the update
                    nas.datasets[data].update(copy.deepcopy(change))
            return real(method, *params)
        nas.call = call
        mark = len(nas.writes())
        code, out = run(storage.cmd_apply, nas, document)
        assert code == 1 and f"pool.dataset.update {data} failed: {data}: the ACL properties changed since the plan read them (now" in out, out
        assert shown in out.split("changed since the plan read them")[1] and "nothing set, plan again" in out, out
        assert nas.writes()[mark:] == [], "nothing set, the rest not tried"
    nas = live()
    inherited_acl(nas.datasets[data], "fast-pool/apps/forgejo")
    (action,) = [a for a in storage.plan(nas, document)[0] if len(a) > 3 and isinstance(a[3], dict)]
    assert set(action[3]) == {"acl_before", "acl_seen"}, action
    nas.datasets[data]["aclmode"]["source"] = "LOCAL"
    mark = len(nas.writes())
    try:
        storage.apply_action(nas, action)
        raise AssertionError("a source changed since the plan was not refused")
    except RuntimeError as error:
        assert "changed since the plan" in str(error) and nas.writes()[mark:] == [], (str(error), nas.writes()[mark:])

    # The read-back fails the apply when TrueNAS did not do what was asked: a value changed, a source not local, an
    # aclinherit changed (a middleware that would act otherwise than 25.10.7's).
    for broken, expected in (
            ({"acltype": acl_prop("NFSV4", "INHERITED", "fast-pool/apps/forgejo")}, "acltype NFSV4 (INHERITED from fast-pool/apps/forgejo)"),
            ({"aclmode": acl_prop("RESTRICTED")}, "aclmode RESTRICTED (LOCAL)"),
            ({"aclinherit": acl_prop("DISCARD")}, "aclinherit DISCARD (LOCAL)")):
        nas = live()
        inherited_acl(nas.datasets[data], "fast-pool/apps/forgejo")
        real = nas.call

        def call(method, *params, real=real, broken=broken, nas=nas):
            answer = real(method, *params)
            if method == "pool.dataset.update" and params[0] == data:
                nas.datasets[data].update(copy.deepcopy(broken))
            return answer
        nas.call = call
        mark = len(nas.writes())
        code, out = run(storage.cmd_apply, nas, document)
        assert code == 1 and f"pool.dataset.update {data} failed: {data}: read back after the update: {expected}" in out, out
        assert "expected acltype NFSV4 (LOCAL), aclmode PASSTHROUGH (LOCAL), aclinherit PASSTHROUGH" in out and "ACL type declared locally" in out
        assert [c[1] for c in nas.writes()[mark:]] == [data], "the apply stops there"

    # The replicas, read only: received values carry them; inherited POSIX does not; nothing is planned for either.
    nas = live()
    replica = "backup-pool/backups/forgejo/fast-pool-apps-forgejo-data"
    nas.datasets[replica] = dataset(replica)
    for key, value in (("acltype", "POSIX"), ("aclmode", "DISCARD")):
        nas.datasets[replica][key] = acl_prop(value, "INHERITED", "backup-pool")
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and (f"{replica}: replica of {data}: acltype POSIX (INHERITED from backup-pool), aclmode DISCARD (INHERITED "
                          "from backup-pool): does not carry them (a receive after the source holds them locally brings them)") in out, out
    for key, value in (("acltype", "NFSV4"), ("aclmode", "PASSTHROUGH")):
        nas.datasets[replica][key] = acl_prop(value, "RECEIVED")
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and f"{replica}: replica of {data}: acltype NFSV4 (RECEIVED), aclmode PASSTHROUGH (RECEIVED): carries them" in out, out
    nas.datasets[replica]["aclmode"] = acl_prop("PASSTHROUGH", "INHERITED", "backup-pool/backups/forgejo")
    assert "does not carry them" in run(storage.cmd_plan, nas, document)[1], "inherited on the replica is not carried"

    # The guide's rollback, on the fake middleware: INHERIT for both, aclinherit follows, the effective values unchanged.
    nas = live()
    nas.call("pool.dataset.update", data, {"acltype": "INHERIT", "aclmode": "INHERIT"})
    assert {k: (nas.datasets[data][k]["value"], nas.datasets[data][k]["source"]) for k in ACL_KEYS} == {
        k: (v, "INHERITED") for k, v in (("acltype", "NFSV4"), ("aclmode", "PASSTHROUGH"), ("aclinherit", "PASSTHROUGH"))}
    guide = (ROOT / "docs/guides/truenas-metrics-alerts-and-apps-as-files.md").read_text()
    assert "### ACL type declared locally" in guide and \
        """midclt call pool.dataset.update fast-pool/apps/forgejo/data '{"acltype": "INHERIT", "aclmode": "INHERIT"}'""" in guide
    assert "A property the plan showed LOCAL before the apply goes back to its value, not to INHERIT" in guide
    assert "Replicas keep what they received" in guide


def test_task_declarations():
    """#720: the file's snapshot tasks and replications refused before any connection when unsafe or incoherent."""
    def rep(change):
        return lambda d: d["replications"][0].update(change)
    for key, value in (("allow_from_scratch", True), ("retention_policy", "SOURCE"), ("retention_policy", "NONE"),
                       ("readonly", "IGNORE"), ("readonly", "SET"), ("replicate", True), ("hold_pending_snapshots", False),
                       ("transport", "SSH"), ("direction", "PULL"), ("exclude", ["fast-pool/garage/data"])):
        invalid(rep({key: value}), f"replication garage-to-backup-pool: {key} {value!r} refused: {storage.UNSAFE[key][1]}")
    # Stating a safe value is allowed (and changes nothing).
    assert variant(rep({"allow_from_scratch": False, "readonly": "REQUIRE"}))["replications"] == storage.load()["replications"]
    invalid(lambda d: d["snapshot_tasks"][0].update(exclude=["fast-pool/garage/data"]),
            "snapshot task fast-pool/garage garage-hourly-%Y-%m-%d_%H-%M: exclude")
    invalid(rep({"target": "fast-pool/garage-copy"}), "target on the source's own pool: a replica on the same disk is no backup")
    invalid(rep({"target": "backup-pool/elsewhere/garage"}), "is a new child of a dataset this file declares")
    invalid(rep({"target": "backup-pool/backups/garage"}), "is a new child of a dataset this file declares")
    invalid(rep({"snapshot_tasks": ["forgejo-hourly-%Y-%m-%d_%H-%M"]}), "no snapshot task of fast-pool/garage with naming_schema forgejo-hourly")
    invalid(rep({"recursive": False}), "recursive differs from its snapshot task garage-hourly")
    invalid(rep({"lifetime": "forever"}), "a lifetime is a number and h, d, w, m or y")
    invalid(rep({"lifetimes": [{"schedule": {"minute": "30", "hour": "0"}}]}), "a lifetimes entry is {schedule, lifetime}")
    invalid(rep({"source": "tank/library"}), "source tank/library is neither declared nor under `observed`")
    invalid(lambda d: d["snapshot_tasks"][0].update(naming_schema="garage-%Y-%m-%d"), "naming_schema holds %Y, %m, %d, %H and %M")
    invalid(lambda d: d["snapshot_tasks"].append(dict(d["snapshot_tasks"][0])), "listed twice")
    invalid(lambda d: d["snapshot_tasks"][0].update(dataset="tank/library"), "tank/library is neither declared nor under `observed`")
    invalid(lambda d: d["snapshot_tasks"][0].update(schedule={"minute": "0", "second": "1"}), "a schedule has the keys")
    invalid(lambda d: d["observed"].append("fast-pool/garage"), "observed fast-pool/garage: a dataset path that this file does not declare")
    # An observed dataset missing on TrueNAS, and a replication target that exists before its first run: refused.
    nas = today()
    del nas.datasets["tank/forgejo_repos"]
    refused(nas, storage.load(), "observed tank/forgejo_repos: no such dataset on TrueNAS")
    nas = today()
    nas.datasets["backup-pool/backups"] = dataset("backup-pool/backups")
    nas.datasets["backup-pool/backups/garage"] = dataset("backup-pool/backups/garage")
    nas.datasets["backup-pool/backups/garage/fast-pool-garage"] = dataset("backup-pool/backups/garage/fast-pool-garage")
    refused(nas, storage.load(), "replication garage-to-backup-pool: its target backup-pool/backups/garage/fast-pool-garage exists already")
    # Two live tasks with the file's key: refused rather than guessed.
    nas = live()
    nas.tasks.append(dict(nas.tasks[0], id=999))
    refused(nas, storage.load(), "snapshot task fast-pool/garage garage-hourly-%Y-%m-%d_%H-%M: 2 tasks on TrueNAS")


def test_option_a(document):
    """#748 (the operator's modified option A on #743): against the NAS as the file stood before it (media 100 GiB,
    Penpot's copy 50 GiB), the plan shows exactly two quota changes and the apply sends exactly those; a quota below
    what the dataset uses (its data, removed/ and any snapshot: `used`) is refused and nothing at all is written."""
    nas = today()
    assert run(storage.cmd_apply, nas, document)[0] == 0
    set_prop(nas.datasets["backup-pool/media"], "quota", 100 * GiB)
    set_prop(nas.datasets["backup-pool/backups/penpot-assets"], "quota", 50 * GiB)
    nas.datasets["backup-pool/media"]["used"] = prop(3 * GiB)
    nas.datasets["backup-pool/backups/penpot-assets"]["used"] = prop(1 * GiB)
    code, out = run(storage.cmd_plan, nas, document)
    changes = [line for line in out.splitlines() if " -> " in line]
    assert code == 2 and changes == ["  quota: 100.0 GiB -> 25.0 GiB", "  quota: 50.0 GiB -> 10.0 GiB"], out
    assert "backup-pool/media: 1 to change" in out and "backup-pool/backups/penpot-assets: 1 to change" in out, out
    mark = len(nas.writes())
    assert run(storage.cmd_apply, nas, document)[0] == 0
    assert nas.writes()[mark:] == [("pool.dataset.update", "backup-pool/media", {"quota": 25 * GiB}),
                                   ("pool.dataset.update", "backup-pool/backups/penpot-assets", {"quota": 10 * GiB})], nas.writes()[mark:]
    # The copy grown past its 10 GiB before the apply (removed/ after a mass removal): refused, the media's allowed
    # lowering held back with it.
    set_prop(nas.datasets["backup-pool/media"], "quota", 100 * GiB)
    set_prop(nas.datasets["backup-pool/backups/penpot-assets"], "quota", 50 * GiB)
    nas.datasets["backup-pool/backups/penpot-assets"]["used"] = prop(30 * GiB)
    refused(nas, document, "backup-pool/backups/penpot-assets: quota 10.0 GiB would be below the 30.0 GiB already used")
    nas.datasets["backup-pool/backups/penpot-assets"]["used"] = prop(10 * GiB)   # exactly at the ceiling: allowed
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "REFUSED" not in out, out


def live_value_shapes():
    """The reader keeps a comment as written (rawvalue first, #765) and every other property as before: a value that is
    not a string (a bool, an integer) comes back unchanged, so a plan shows no false difference."""
    upper = {"value": "LABEL OF THE DATASET", "rawvalue": "Label of the dataset", "parsed": "Label of the dataset"}
    assert storage.live_value({"user_properties": {"comments": upper}}, "comments") == "Label of the dataset"
    assert storage.live_value({"comments": {"value": "-", "rawvalue": "-", "parsed": None}}, "comments") == ""
    for value in (True, False, 5, 0):
        assert storage.live_value({"readonly": {"value": value, "rawvalue": str(value), "parsed": value}}, "readonly") == value, value
    assert storage.live_value({"atime": {"value": None, "parsed": False}}, "atime") == ""  # as before: parsed or ""
    assert storage.live_value({"atime": {"value": "OFF", "rawvalue": "off", "parsed": False}}, "atime") == "OFF"
    assert storage.live_value({"readonly": True}, "readonly") is True


def apply_refused():
    """#824: TrueNAS refuses the second action: the first is reported applied, the refused one named with TrueNAS's
    reason and the count, nothing after it tried, the plan read again (printed), exit 1, no traceback."""
    class Refusing(FakeTrueNAS):
        def call(self, method, *params):
            if method in WRITES and len(self.writes()) == 1:
                self.calls.append((method, *copy.deepcopy(params)))
                raise RuntimeError(f"{method}: [EINVAL] refused by the fake")
            return super().call(method, *params)
    nas = today()
    nas.__class__ = Refusing
    document = storage.load()
    actions, _ = storage.plan(nas, document)
    nas.calls.clear()
    assert len(actions) > 2, actions
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 1 and "Traceback" not in out, out
    method, target = actions[1][:2]
    shown = " ".join(target) if isinstance(target, tuple) else target
    assert f"truenas-storage: {method} {shown} failed: {method}: [EINVAL] refused by the fake; 1 of {len(actions)} " \
        "action(s) applied before it (listed above), the rest not tried" in out, out
    first = out.split("truenas-storage:")[0]
    assert first.strip() and "-- read again from TrueNAS --" not in first, "the applied action is listed before the failure"
    after = out.split("the rest not tried", 1)[1]
    assert "-- read again from TrueNAS --" in after and "TrueNAS still differs from the file after apply" in after, out
    assert len(nas.writes()) == 2, nas.writes()
    # TrueNAS that cannot be read again: said so, exit 1
    class Gone(Refusing):
        def call(self, method, *params):
            if len(self.writes()) >= 2 and method.endswith(".query"):
                raise RuntimeError("connection lost")
            return super().call(method, *params)
    nas = today()
    nas.__class__ = Gone
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 1 and "TrueNAS could not be read again (connection lost): run the plan" in out, out


def outside_program(name):
    """A dataset on tank that is neither the pool itself nor at or below one the program manages there."""
    return name.startswith("tank/") and not any(name == m or name.startswith(m + "/") for m in TANK_MANAGED)


def personal_names(document):
    """What the file makes TrueNAS hold that names a dataset: datasets, observed entries, snapshot tasks, replications,
    dumps, and the commands of the cron jobs it writes (guards and dumps); those on tank outside the program. (tank
    itself cannot be named: storage.load refuses a bare pool, so no recursive task can start there.)"""
    named = [d["name"] if isinstance(d, dict) else d for d in document["datasets"]]
    named += [o["name"] if isinstance(o, dict) else o for o in document["observed"]]
    named += [t["dataset"] for t in document["snapshot_tasks"]]
    named += [n for r in document["replications"] for n in (r["source"], r["target"])]
    named += [d["target"] for d in document["dumps"]]
    found = [n for n in named if outside_program(n)]
    commands = [storage.guard_job(r)["command"] for r in document["replications"]]
    commands += [storage.dump_job(d)["command"] for d in document["dumps"]]
    found += [n for c in commands for n in re.findall(r"(?<![\w.-])tank/[\w.-]+(?:/[\w.-]+)*", c) if outside_program(n)]
    return found


def personal_boundary(document):
    """#1134: the personal data is outside the program; nothing in the file names it (#1116's part 1 taken out)."""
    assert personal_names(document) == [], personal_names(document)
    # The guard sees each kind of declaration (synthetic changes of the committed file; synthetic names, #1220).
    first, second = "tank/personal-a", "tank/personal-b"
    task = {"recursive": True, "naming_schema": "x-%Y-%m-%d_%H-%M", "schedule": {"minute": "0", "hour": "4"}, "lifetime": "1d"}
    for change in (lambda d: d["observed"].append(second),
                   lambda d: d["observed"].append(first + "/below"),
                   lambda d: d["observed"].append(first) or d["snapshot_tasks"].append({"dataset": first, **task}),
                   lambda d: d["observed"].append("tank/forgejo_repos-other")):  # begins like a managed one: not below it
        assert personal_names(variant(change)), "a dataset outside the program named and not seen"
    # Below a managed dataset is the program's.
    assert personal_names(variant(lambda d: d["observed"].append("tank/forgejo_repos/below"))) == []
    # #1116's two tasks, disabled on TrueNAS before they ran: the plan reports them and leaves them alone; nothing is
    # created, changed or deleted.
    nas = live()
    template = copy.deepcopy(nas.tasks[0])
    for number, name in enumerate((first, second)):
        nas.tasks.append({**copy.deepcopy(template), "id": 900 + number, "dataset": name, "recursive": number == 1,
                          "naming_schema": "personal-daily-%Y-%m-%d_%H-%M", "enabled": False})
    mark = len(nas.writes())
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 0 and len(nas.writes()) == mark, out
    for number, name in enumerate((first, second)):
        assert f"snapshot task {name} personal-daily-%Y-%m-%d_%H-%M (id {900 + number}): on TrueNAS, not in the file (left alone)" in out, out
    assert run(storage.cmd_apply, nas, document)[0] == 0 and len(nas.writes()) == mark, "apply writes nothing for them"


def main():
    live_value_shapes()
    apply_refused()
    document = storage.load()
    personal_boundary(document)

    # The committed allocation (TASK-065, operator 2026-12-04).
    pbs = entry(document, "backup-pool/pbs-datastore")
    assert pbs["type"] == "volume" and pbs["volsize"] == 500 * GiB and pbs["sparse"] is False and pbs["volblocksize"] >= 16 * 1024
    assert entry(document, "backup-pool/media")["quota"] == 25 * GiB, "#743: 100 -> 25 GiB"
    # #720: Garage's live datasets are capped by refquota (their own data), never by a quota that would count the
    # snapshots (48 hourly, 35 daily, and those the replication holds while it fails) against production writes.
    garage_caps = {name: (entry(document, name).get("quota"), entry(document, name).get("refquota")) for name in
                   ("fast-pool/garage/data", "fast-pool/garage/meta", "fast-pool/garage/metadata-snapshots")}
    assert garage_caps == {"fast-pool/garage/data": (0, 120 * GiB), "fast-pool/garage/meta": (0, 10 * GiB),
                           "fast-pool/garage/metadata-snapshots": (0, 1 * GiB)}, garage_caps
    assert all("quota" not in d or d["quota"] == 0 for d in document["datasets"]
               if any(t["dataset"] == d["name"] or t["recursive"] and d["name"].startswith(t["dataset"] + "/")
                      for t in document["snapshot_tasks"])), "no snapshotted dataset of the file carries a quota"
    meta = entry(document, "fast-pool/garage/meta")
    assert meta["recordsize"] <= 32 * 1024, "small records for the metadata database"
    # The PBS system disk on app-pool since 2026-12-22 (#731); the fast-pool zvol it was copied from stays declared, as
    # detached rollback material until 2027-01-05 at least: same properties, so this file can neither shrink nor alter it.
    os_disk = entry(document, "app-pool/vms/pbs-os")
    rollback = entry(document, "fast-pool/vms/pbs-os")
    for disk in (os_disk, rollback):
        assert {k: disk.get(k) for k in ("type", "volsize", "sparse", "volblocksize", "compression")} == {
            "type": "volume", "volsize": 32 * GiB, "sparse": False, "volblocksize": 16 * 1024, "compression": "LZ4"}, disk
        # Live, each zvol carries a label set at the move (the rollback note on fast-pool): the file states none, so the
        # plan never rewrites it.
        assert "comments" not in disk, disk
    vms_file = (ROOT / "services/truenas/vms/pbs.yaml").read_text()
    assert "path: /dev/zvol/app-pool/vms/pbs-os" in vms_file and "path: /dev/zvol/fast-pool/vms/pbs-os" not in vms_file
    assert document["pools"] == ["app-pool", "backup-pool", "fast-pool"], "a pool the file does not name is never read"
    assert not any(d["name"].startswith(("apps-pool/", "backup-pool/garage")) for d in document["datasets"]), "gone from the NAS"
    # app-pool (#741): each move there is its own decision (#730, #731, #732); only the PBS system disk has moved.
    assert sorted(d["name"] for d in document["datasets"] if d["name"].startswith("app-pool/")) == ["app-pool/vms", "app-pool/vms/pbs-os"]
    header = (ROOT / "services/truenas/storage.yaml").read_text().split("\npools:")[0]
    assert "backup-pool/garage" in header and "deleted by the operator on 2026-12-07" in header and "kept" not in header.split("Garage's old datasets")[1].split("apps-pool")[0]
    assert not re.search(r"\b(serial|WWN|wwn-0x|[0-9A-Z]{12,})\b", header.replace("TrueNAS", "")), "no private hardware identifier"

    def promised(pool):
        return sum(d["volsize"] if d["type"] == "volume" else d.get("quota") or d.get("refquota", 0)
                   for d in document["datasets"] if d["name"].startswith(pool + "/"))
    # PBS's zvol, the media and the backup copies (#685): at most 75 % of backup-pool's usable capacity promised (the
    # operator's decision of 2026-12-21, #726; it was two thirds when the pool held only PBS's zvol and the media, and it
    # is not raised further without another decision). What the figures are: the disk is 1 TB (931 GiB), the pool's
    # usable ZFS capacity 899 GiB; promised = reservations (PBS's 500 GiB zvol, 502 GiB with its metadata) plus quotas
    # (media 25 GiB, Penpot's copy 10 GiB, Garage's replica 25 GiB, Forgejo's copy 95 GiB: the operator's modified option
    # A on #743, Forgejo's with #761, 15 GiB moved from Penpot's copy to Forgejo's by #792) = 655 GiB by this file's count, 657 GiB on the pool: 73 %. A quota is a ceiling,
    # not consumption. The configuration copy (8 GiB) comes with its implementation and must still fit under the ceiling
    # then: the operator's target budget of 2026-12-22 (#757), checked below against the file's quotas.
    # The restore exercises' parents (scripts/garage-restore.py and scripts/forgejo-restore.py, PARENT_QUOTA) exist only
    # while each runs, outside this file; they count all the same: 655 + 2 + 4 = 661 GiB, 73.5 % (663 GiB on the pool).
    restores = []
    for name in ("garage-restore", "forgejo-restore"):
        restore_spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / f"scripts/{name}.py")
        restore = importlib.util.module_from_spec(restore_spec)
        restore_spec.loader.exec_module(restore)
        assert restore.PARENT.startswith("backup-pool/") and restore.PARENT not in {d["name"] for d in document["datasets"]}
        restores.append(restore.PARENT_QUOTA)
    assert restores == [2 * GiB, 4 * GiB], restores
    exercises = sum(restores)
    assert promised("backup-pool") == 655 * GiB and promised("backup-pool") + exercises <= 0.75 * 899 * GiB, "a quarter of backup-pool stays unpromised"
    assert promised("backup-pool") + exercises + 8 * GiB <= 0.75 * 899 * GiB, "#743's configuration copy still fits"
    # #757: the target budget (docs/architecture/backup-and-recovery.md, "Storage policy"), reservations and quotas apart.
    budget = {"backup-pool/pbs-datastore": 501.96, "backup-pool/media": 25, "backup-pool/backups/penpot-assets": 10,
              "backup-pool/backups/garage": 25, "backup-pool/backups/forgejo": 95, "configuration copy (planned)": 8}
    assert round(sum(budget.values()), 2) == 664.96 and sum(budget.values()) + exercises / GiB <= 0.75 * 899, budget
    declared = {n: v for n, v in budget.items() if n.startswith("backup-pool/")}
    # A dataset under a budgeted one (Forgejo's database dumps) is inside that one's quota and has no line of its own.
    inside = {d["name"] for d in document["datasets"] if any(d["name"].startswith(n + "/") for n in declared)}
    assert inside == {"backup-pool/backups/forgejo/database-dump"} and all("quota" not in entry(document, n) for n in inside), inside
    assert set(declared) == {d["name"] for d in document["datasets"] if d["name"].startswith("backup-pool/")
                             and d["name"] != "backup-pool/backups" and d["name"] not in inside}, \
        "every dataset the file declares on backup-pool has its line in the budget"
    for name, gib in declared.items():
        size = entry(document, name).get("volsize") or entry(document, name)["quota"]
        assert size <= gib * GiB and (name == "backup-pool/pbs-datastore" or size == gib * GiB), (name, size)
    policy = (ROOT / "docs/architecture/backup-and-recovery.md").read_text().split("### Storage policy", 1)[1].split("\n### ", 1)[0]
    assert "**664.96**" in policy and "| 501.96 | reservation, never reduced |" in policy, "the budget the document states"
    header_text = (ROOT / "services/truenas/storage.yaml").read_text()
    assert "500 + 25 + 10 + 25 + 95 = 655 GiB" in header_text and "655 + 6 = 661 GiB" in header_text, "the file's own arithmetic counts the exercises' parents"
    assert entry(document, "backup-pool/backups/forgejo")["quota"] == 95 * GiB, "#792: Forgejo's copy 95 GiB"
    assert entry(document, "backup-pool/backups/garage")["quota"] == 25 * GiB, "#743: Garage's replica 25 GiB"
    copy = entry(document, "backup-pool/backups/penpot-assets")
    assert copy["quota"] == 10 * GiB and copy["owner"] == {"user": 65534, "group": 65534, "mode": 0o700}, copy
    assert "quota" not in entry(document, "backup-pool/backups"), "each copy carries its own quota"
    assert promised("fast-pool") == 291 * GiB, "Garage's refquotas, the PBS system disk's rollback copy and the network boot images; the apps' datasets are not capped"
    assert promised("app-pool") == 32 * GiB, "the PBS system disk"
    share, copy_share, boot_share = document["nfs"]
    # Network boot images (#1107): one VM, and a quota; no snapshot, no copy (made again from official downloads).
    assert boot_share["path"] == "/mnt/fast-pool/provisioning" and boot_share["hosts"] == ["192.168.0.57"], boot_share
    assert not boot_share.get("networks") and entry(document, "fast-pool/provisioning")["quota"] == 128 * GiB
    assert not [t for t in document["snapshot_tasks"] if t["dataset"].startswith("fast-pool/provisioning")]
    assert share["path"] == "/mnt/backup-pool/media" and share["ro"] is False and share["enabled"] is True
    # Penpot's assets copy (#685): the three k3s nodes by address (pods leave with their node's), every user squashed
    # to the dataset's owner; no network range, no kube-vip address.
    assert copy_share["path"] == "/mnt/backup-pool/backups/penpot-assets" and copy_share["enabled"] is True
    assert copy_share["hosts"] == ["192.168.0.40", "192.168.0.41", "192.168.0.42"] and not copy_share.get("networks"), copy_share
    assert copy_share["mapall_user"] == "nobody" and copy_share["mapall_group"] == "nogroup", copy_share
    assert not any(k.startswith("maproot") for k in copy_share), "nobody is root on the copy"
    assert share["hosts"] == sorted(f"192.168.0.{n}" for n in (10, 11, 14, 16)) and share["maproot_user"] == "root"  # .12 left with pve-infra (#1115)
    assert not any(k.startswith("mapall") for k in share), "Proxmox writes as root: maproot, never mapall"
    assert [d["name"].count("/") for d in document["datasets"]] == sorted(d["name"].count("/") for d in document["datasets"])

    # Plan against the NAS of today: everything to create, nothing written, the leftovers reported and left alone.
    nas = today()
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and not nas.writes(), out
    assert "backup-pool/pbs-datastore: create volume, volsize 500.0 GiB, volblocksize 64K, sparse False, compression LZ4" in out, out
    assert "apps-pool" not in out
    assert "fast-pool/apps: on TrueNAS, not in the file (left alone, with 3 below it)" in out and "fast-pool/apps/forgejo:" not in out
    assert "nfs /mnt/tank/library: on TrueNAS, not in the file (left alone)" in out and "\ntank/library:" not in out
    assert "backup-pool: the file reserves or caps 655.0 GiB of 899.0 GiB (73 %)" in out, out
    assert "fast-pool: the file reserves or caps 291.0 GiB of 928.0 GiB (31 %)" in out, out
    assert "app-pool: the file reserves or caps 32.0 GiB of 360.0 GiB (9 %)" in out, out

    # Apply: parents before children, datasets before the share, then read again: no difference left.
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0, out
    def written(call):
        method, data = call[0], call[1]
        if method == "pool.dataset.create":
            return data["name"]
        if method == "pool.snapshottask.create":
            return f"task {data['dataset']} {data['naming_schema'].split('-%')[0]}"
        if method == "replication.create":
            return f"replication {data['name']}"
        if method == "cronjob.create" and data["description"].startswith(storage.DUMP_PREFIX):
            return f"dump {data['description'].split(': ', 1)[1]}"
        if method == "cronjob.create":
            return f"guard {data['description'].split(': ', 1)[1]}"
        if method == "pool.dataset.update":   # #982: an observed dataset's ACL type declared locally
            return f"acl {data} {call[2]}"
        return data["path"]
    created = [written(call) for call in nas.writes()]
    tasks = [f"task {d} {kind}" for d, kind in (("fast-pool/garage", "garage-hourly"), ("fast-pool/garage", "garage-daily"))] + [
        f"task {d} forgejo-{kind}" for d in ("fast-pool/apps/forgejo/data", "fast-pool/apps/forgejo/postgres", "tank/forgejo_repos")
        for kind in ("hourly", "daily")] + ["task backup-pool/backups/forgejo/database-dump forgejo-dump-daily"]
    forgejo = [f"forgejo-{d}-to-backup-pool" for d in ("data", "postgres", "repos")]
    assert created == ["backup-pool/pbs-datastore", "backup-pool/media", "backup-pool/backups", "fast-pool/garage", "fast-pool/vms",
                       "app-pool/vms", "fast-pool/provisioning", "backup-pool/backups/penpot-assets", "backup-pool/backups/forgejo", "backup-pool/backups/garage",
                       "fast-pool/garage/data", "fast-pool/garage/meta", "fast-pool/garage/metadata-snapshots", "fast-pool/vms/pbs-os",
                       "app-pool/vms/pbs-os", "backup-pool/backups/forgejo/database-dump",
                       "/mnt/backup-pool/backups/penpot-assets", "/mnt/fast-pool/garage/data", "/mnt/fast-pool/garage/meta",
                       "/mnt/fast-pool/garage/metadata-snapshots", "/mnt/backup-pool/backups/forgejo/database-dump",
                       # #982: today's state, exactly two datasets, two properties each, set locally
                       "acl fast-pool/apps/forgejo/data {'acltype': 'NFSV4', 'aclmode': 'PASSTHROUGH'}",
                       "acl fast-pool/apps/forgejo/postgres {'acltype': 'NFSV4', 'aclmode': 'PASSTHROUGH'}",
                       "/mnt/backup-pool/media", "/mnt/backup-pool/backups/penpot-assets", "/mnt/fast-pool/provisioning"] + tasks + [
                       # #797: the guards before the replications (an apply stopped at a guard leaves none unguarded)
                       "guard garage-to-backup-pool"] + [f"guard {r}" for r in forgejo] + [
                       "replication garage-to-backup-pool"] + [f"replication {r}" for r in forgejo] + [
                       "dump forgejo -> backup-pool/backups/forgejo/database-dump"], created
    volume = nas.writes()[0][1]
    assert volume == {"name": "backup-pool/pbs-datastore", "type": "VOLUME", "volsize": 500 * GiB, "volblocksize": "64K",
                      "sparse": False, "compression": "LZ4", "comments": entry(document, "backup-pool/pbs-datastore")["comments"]}, volume
    meta = next(c[1] for c in nas.writes() if c[0] == "pool.dataset.create" and c[1]["name"] == "fast-pool/garage/meta")
    assert {"recordsize": "16K", "refquota": 10 * GiB, "quota": 0}.items() <= meta.items()
    assert all(call[0].endswith(".create") or call[0] == "filesystem.setperm" or call[0] == "pool.dataset.update"
               and call[1] in storage.load()["acl"] for call in nas.writes()), "a new layout only creates (and declares ACL types)"
    assert [c[1] for c in nas.writes() if c[0] == "filesystem.setperm"] == [
        {"path": "/mnt/backup-pool/backups/penpot-assets", "uid": 65534, "gid": 65534, "mode": "700", "options": SETPERM_OPTIONS}] + [
        {"path": f"/mnt/fast-pool/garage/{d}", "uid": 568, "gid": 568, "mode": "750", "options": SETPERM_OPTIONS}
        for d in ("data", "meta", "metadata-snapshots")] + [
        {"path": "/mnt/backup-pool/backups/forgejo/database-dump", "uid": 0, "gid": 0, "mode": "700", "options": SETPERM_OPTIONS}]
    test_replication_created(nas, document)
    assert "  owner: set to 568:568 0750 after creation" in out
    assert out.count("-- read again from TrueNAS --") == 1 and out.split("-- read again from TrueNAS --")[1].count("to change") == 0

    # The NAS as it is since 2026-12-22 (#731): the PBS system disk replicated to app-pool, the fast-pool original
    # detached, each zvol labelled at the move (a user property comments, the rollback note on the original). The plan
    # is clean: no change to either zvol, their labels left as they are; a dataset made on app-pool outside this file
    # is reported and left alone; with apps-pool still there (2026-12-06, before it was destroyed) it was clean too,
    # and nothing is written for any of them.
    nas_live = live()
    labels = {"fast-pool/vms/pbs-os": "ROLLBACK MATERIAL (#731): the PBS system disk until 2026-12-22, keep until 2027-01-05 at least",
              "app-pool/vms/pbs-os": "Proxmox Backup Server system disk (#731)"}
    for name, label in labels.items():
        set_prop(nas_live.datasets[name], "comments", label)
    mark = len(nas_live.writes())
    code, out = run(storage.cmd_plan, nas_live, document)
    assert code == 0 and "to change" not in out and "create" not in out, out
    assert "fast-pool/vms/pbs-os: no change" in out and "app-pool/vms/pbs-os: no change" in out, out
    assert "backup-pool/garage" not in out, out
    assert run(storage.cmd_apply, nas_live, document)[0] == 0 and len(nas_live.writes()) == mark, "the labels stay as they are"
    assert all(nas_live.datasets[n]["user_properties"]["comments"]["rawvalue"] == label for n, label in labels.items())
    assert "apps-pool" not in out and "REFUSED" not in out, out
    nas_live.datasets["app-pool/apps"] = dataset("app-pool/apps", size=360 * GiB)
    code, out = run(storage.cmd_plan, nas_live, document)
    assert code == 0 and "app-pool/apps: on TrueNAS, not in the file (left alone)" in out and "REFUSED" not in out, out
    del nas_live.datasets["app-pool/apps"]
    code, out = run(storage.cmd_plan, with_old_pool(nas_live), document)
    assert code == 0 and "REFUSED" not in out and "to change" not in out and "apps-pool" not in out, out
    assert len(nas_live.writes()) == mark, "plans write nothing"

    # Idempotent: a second plan is empty, a second apply writes nothing.
    before = len(nas.writes())
    assert run(storage.cmd_plan, nas, document)[0] == 0
    assert run(storage.cmd_apply, nas, document)[0] == 0 and len(nas.writes()) == before

    # Update: only what differs is sent; lowering a quota above what is used is allowed; the share is corrected.
    set_prop(nas.datasets["backup-pool/media"], "compression", "OFF")
    set_prop(nas.datasets["fast-pool/garage/data"], "refquota", 200 * GiB)
    # The NAS before #720: Garage's datasets under a quota; the file removes it (raising the ceiling: never refused,
    # however much the dataset and its snapshots use).
    set_prop(nas.datasets["fast-pool/garage/meta"], "quota", 10 * GiB)
    nas.datasets["fast-pool/garage/meta"]["used"] = prop(12 * GiB)
    [s for s in nas.shares if s["path"] == share["path"]][0]["hosts"] = ["192.168.0.10"]
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "  compression: OFF -> LZ4" in out and "  refquota: 200.0 GiB -> 120.0 GiB" in out, out
    assert "  quota: 10.0 GiB -> none" in out and "REFUSED" not in out, out
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0, out
    assert nas.writes()[before:] == [("pool.dataset.update", "backup-pool/media", {"compression": "LZ4"}),
                                     ("pool.dataset.update", "fast-pool/garage/data", {"refquota": 120 * GiB}),
                                     ("pool.dataset.update", "fast-pool/garage/meta", {"quota": 0}),
                                     ("sharing.nfs.update", 3, {"hosts": share["hosts"]})], nas.writes()[before:]
    # A zvol that lost its reservation gets it back; a growing zvol grows.
    set_prop(nas.datasets["fast-pool/vms/pbs-os"], "refreservation", 0)
    grown = variant(lambda d: [x for x in d["datasets"] if x["name"] == "backup-pool/pbs-datastore"][0].update(volsize="600GiB"))
    code, out = run(storage.cmd_plan, nas, grown)
    assert code == 2 and "  volsize: 500.0 GiB -> 600.0 GiB" in out and "  sparse: True -> False" in out, out
    mark = len(nas.writes())
    assert run(storage.cmd_apply, nas, grown)[0] == 0
    assert nas.writes()[mark:] == [("pool.dataset.update", "backup-pool/pbs-datastore", {"volsize": 600 * GiB}),
                                   ("pool.dataset.update", "fast-pool/vms/pbs-os", {"refreservation": 32 * GiB})], nas.writes()[mark:]

    # Refusals: nothing at all is written, not even the changes that would be allowed (refused).

    nas = today()
    run(storage.cmd_apply, nas, document)
    set_prop(nas.datasets["backup-pool/media"], "compression", "OFF")  # an allowed change, held back by the refusals
    set_prop(nas.datasets["backup-pool/pbs-datastore"], "volsize", 600 * GiB)
    refused(nas, document, "backup-pool/pbs-datastore: volsize 600.0 GiB -> 500.0 GiB would shrink the zvol")
    set_prop(nas.datasets["backup-pool/pbs-datastore"], "volsize", 500 * GiB)
    nas.datasets["fast-pool/garage/data"]["usedbydataset"] = prop(130 * GiB)
    set_prop(nas.datasets["fast-pool/garage/data"], "refquota", 150 * GiB)
    refused(nas, document, "fast-pool/garage/data: refquota 120.0 GiB would be below the 130.0 GiB already used")
    nas.datasets["fast-pool/garage/data"]["usedbydataset"] = prop(1 * GiB)
    set_prop(nas.datasets["fast-pool/garage/data"], "refquota", 120 * GiB)
    # A quota (snapshots included in `used`), here the media's, lowered from 100 to 25 GiB by #743: refused while more
    # than 25 GiB is used (review 1990, finding 9).
    used_before = nas.datasets["backup-pool/media"].get("used")
    nas.datasets["backup-pool/media"]["used"] = prop(30 * GiB)
    set_prop(nas.datasets["backup-pool/media"], "quota", 100 * GiB)
    refused(nas, document, "backup-pool/media: quota 25.0 GiB would be below the 30.0 GiB already used")
    nas.datasets["backup-pool/media"]["used"] = prop(25 * GiB)
    code, out = run(storage.cmd_plan, nas, document)
    assert "backup-pool/media: quota 25.0 GiB would be below" not in out and "quota: 100.0 GiB -> 25.0 GiB" in out, out
    if used_before is None:
        nas.datasets["backup-pool/media"].pop("used")
    else:
        nas.datasets["backup-pool/media"]["used"] = used_before
    set_prop(nas.datasets["backup-pool/media"], "quota", 25 * GiB)
    set_prop(nas.datasets["fast-pool/vms/pbs-os"], "volblocksize", "8K")
    refused(nas, document, "fast-pool/vms/pbs-os: volblocksize 8K -> 16K: fixed at creation")
    set_prop(nas.datasets["fast-pool/vms/pbs-os"], "volblocksize", "16K")
    nas.datasets["fast-pool/garage/meta"]["type"] = "VOLUME"
    refused(nas, document, "fast-pool/garage/meta: is a volume on TrueNAS, the file says filesystem")
    nas.datasets["fast-pool/garage/meta"]["type"] = "FILESYSTEM"
    nas.shares.append({"id": 9, "path": "/mnt/backup-pool/media", "hosts": ["192.168.0.99"], "networks": []})
    refused(nas, document, "nfs /mnt/backup-pool/media: 2 shares export it")
    nas.shares.pop()
    assert run(storage.cmd_apply, nas, document)[0] == 0, "with the refusals resolved, the held-back change goes through"
    refused(FakeTrueNAS(["tank", "apps-pool"], [dataset("tank"), dataset("apps-pool")]), document,
            "backup-pool: no such pool on TrueNAS")
    refused(FakeTrueNAS(["backup-pool", "apps-pool"], [dataset("backup-pool"), dataset("apps-pool")]), document,
            "fast-pool: no such pool on TrueNAS")
    # The NAS before 2026-12-21 (no app-pool yet): refused before any write, as every pool the file names must exist.
    refused(FakeTrueNAS(["fastpool", "tank", "backup-pool", "fast-pool"], [dataset("backup-pool"), dataset("fast-pool")]), document,
            "app-pool: no such pool on TrueNAS")
    def drop_garage_parent(d):
        d["datasets"].remove([x for x in d["datasets"] if x["name"] == "fast-pool/garage"][0])
        d["snapshot_tasks"] = [x for x in d["snapshot_tasks"] if x["dataset"] != "fast-pool/garage"]
        d["replications"] = []
    orphan = variant(drop_garage_parent)
    refused(today(), orphan, "fast-pool/garage/data: its parent fast-pool/garage is neither on TrueNAS nor in the file")

    # Delete: a dataset taken out of the file is reported, never removed (the fake fails on any other method).
    nas = today()
    run(storage.cmd_apply, nas, document)
    smaller = variant(lambda d: d["datasets"].remove([x for x in d["datasets"] if x["name"] == "fast-pool/garage/meta"][0]))
    mark = len(nas.calls)
    code, out = run(storage.cmd_apply, nas, smaller)
    assert code == 0 and "fast-pool/garage/meta: on TrueNAS, not in the file (left alone)" in out
    assert "fast-pool/garage/meta" in nas.datasets and not [c for c in nas.calls[mark:] if c[0] in WRITES]
    source = (ROOT / "scripts/truenas-storage.py").read_text()
    named = set(re.findall(r'"((?:pool|sharing|zfs|filesystem|replication|cronjob)\.[a-z_.]+)"', source))
    assert named == {"pool.query", "pool.dataset.query", "sharing.nfs.query", "filesystem.stat", "filesystem.listdir",
                     "pool.snapshottask.query", "replication.query", "cronjob.query"} | WRITES, named
    assert not re.search(r"\.delete|destroy", source), "no delete anywhere in the script"

    owners(document)
    test_task_declarations()
    test_acl_declared_locally()
    test_guard_scenarios()
    test_option_a(document)

    # The file is checked before any connection: pools, types, sizes, shares.
    invalid(lambda d: entry_of(d, "fast-pool/garage/data").update(owner={"user": 568, "group": 568, "mode": "999"}), "owner is {user")
    invalid(lambda d: entry_of(d, "fast-pool/garage/data").update(owner={"user": "apps", "group": 568, "mode": "0750"}), "owner is {user")
    invalid(lambda d: entry_of(d, "fast-pool/vms/pbs-os").update(owner={"user": 568, "group": 568, "mode": "0750"}), "not a field of a volume: owner")
    invalid(lambda d: d["datasets"].append({"name": "tank/other", "type": "filesystem"}), "tank/other: not under one of the pools")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "volume", "volsize": "1GiB", "volblocksize": "16K"}), "states volsize, sparse")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "volume", "volsize": "1GiB", "sparse": True, "volblocksize": "3K"}), "volblocksize is one of")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "quota": "100MiB"}), "quota is at least 1 GiB")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "quota": 0}), "or none")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "refquota": "nothing"}), "not a size")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "volsize": "1GiB"}), "not a field of a filesystem: volsize")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "compression": "brotli"}), "not one TrueNAS knows")
    invalid(lambda d: d["nfs"][0].update(mapall_user="nobody"), "maproot or mapall, not both")
    invalid(lambda d: d["nfs"][0].update(hosts=[]), "empty lists let everyone in")
    invalid(lambda d: d["nfs"][0].update(path="/mnt/backup-pool/pbs-datastore"), "exports /mnt/<a filesystem of this file>")
    assert storage.size("500GiB") == 500 * GiB and storage.size("64K") == 65536 and storage.size("1M") == 1024 ** 2
    assert storage.block(65536) == "64K" and storage.block(1024 ** 2) == "1M"

    # The gates: no apply without the approval, no connection without a key; the Make targets keep both.
    script = [sys.executable, str(ROOT / "scripts/truenas-storage.py")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRUENAS_")}
    refused_run = subprocess.run(script + ["apply"], capture_output=True, text=True, env=env)
    assert refused_run.returncode == 1 and "TRUENAS_STORAGE_APPROVED=yes" in refused_run.stderr
    no_key = subprocess.run(script + ["plan"], capture_output=True, text=True, env=env)
    assert no_key.returncode == 1 and "TRUENAS_API_KEY" in no_key.stderr
    makefile = (ROOT / "Makefile").read_text()
    assert 'test "$(TRUENAS_STORAGE_APPROVED)" = yes' in makefile and "truenas-storage.py plan" in makefile
    assert "make truenas-storage-check" in (ROOT / ".forgejo/workflows/validate.yml").read_text()

    # Capacity: the exporter publishes used and quota of every dataset with a quota, at any depth, for the alerts.
    exporter_spec = importlib.util.spec_from_file_location("truenas_exporter", ROOT / "services/observability/truenas-exporter.py")
    exporter = importlib.util.module_from_spec(exporter_spec)
    exporter_spec.loader.exec_module(exporter)
    nas = today()
    run(storage.cmd_apply, nas, document)
    nas.datasets["backup-pool/media"]["used"] = prop(20 * GiB)
    nas.datasets["fast-pool/garage/data"]["usedbysnapshots"] = prop(3 * GiB)
    nas.datasets["fast-pool/garage/data"]["usedbydataset"] = prop(4 * GiB)
    answers = {"system.info": {"version": "TrueNAS-25.10.7"}, "disk.query": [], "disk.temperatures": {}, "app.query": [], "alert.list": []}
    # Snapshots as pool.snapshot.query answers with extra.properties ["creation"] (rawvalue: epoch seconds); the
    # replication's last run FINISHED at a {"$date": ms}, as the middleware serializes a datetime.
    hour = 1_766_300_400  # 2025-12-21 07:00 UTC, any whole hour
    snapshots = [{"dataset": "fast-pool/garage", "snapshot_name": f"garage-hourly-2025-12-21_0{h}-00",
                  "properties": {"creation": {"rawvalue": str(hour + (h - 7) * 3600), "parsed": None}}} for h in (5, 6, 7)]
    snapshots += [{"dataset": "fast-pool/garage", "snapshot_name": "garage-daily-2025-12-21_00-30",
                   "properties": {"creation": {"rawvalue": str(hour - 6 * 3600 - 1800)}}},
                  {"dataset": "backup-pool/backups/garage/fast-pool-garage", "snapshot_name": "garage-hourly-2025-12-21_06-00",
                   "properties": {"creation": {"rawvalue": str(hour - 3600)}}, "holds": {storage.GUARD_TAG: 1}},
                  # The replica's children: the guard holds each one's newest; the exporter reads them by prefix.
                  {"dataset": "backup-pool/backups/garage/fast-pool-garage/data", "snapshot_name": "garage-hourly-2025-12-21_06-00",
                   "properties": {"creation": {"rawvalue": str(hour - 3600)}}, "holds": {storage.GUARD_TAG: 1}},
                  {"dataset": "backup-pool/backups/garage/fast-pool-garage/data", "snapshot_name": "garage-daily-2025-12-21_00-30",
                   "properties": {"creation": {"rawvalue": str(hour - 6 * 3600 - 1800)}}},
                  {"dataset": "backup-pool/backups/garage/fast-pool-garage-other", "snapshot_name": "garage-hourly-2025-12-21_06-00",
                   "properties": {"creation": {"rawvalue": str(hour - 3600)}}},
                  {"dataset": "backup-pool/backups/garage/fast-pool-garage", "snapshot_name": "garage-daily-2025-12-21_00-30",
                   "properties": {"creation": {"rawvalue": str(hour - 6 * 3600 - 1800)}}, "holds": {"truenas": 1}},
                  {"dataset": "fast-pool/garage", "snapshot_name": "manual-2025-12-21", "properties": {"creation": {"rawvalue": str(hour + 60)}}}]
    nas.tasks[0]["state"] = {"state": "FINISHED"}
    nas.tasks[1]["state"] = {"state": "ERROR", "error": "synthetic"}
    replication_state = {"state": "FINISHED", "datetime": {"$date": (hour + 120) * 1000}}

    class Read:
        def call(self, method, *params):
            if method == "pool.snapshottask.query":
                return nas.call(method)
            if method == "replication.query":
                return [{**r, "state": replication_state} for r in nas.call(method)]
            if method == "pool.snapshot.query":
                ((filters,), options) = params
                assert options["extra"] == {"properties": ["creation"], "holds": True} and "holds" in options["select"], params
                assert filters[:2] == ["dataset", "="], f"one dataset per call (review 1990): {params}"
                queried.append(filters[2])
                return [s for s in snapshots if s["dataset"] == filters[2]]
            if method == "pool.dataset.query":
                assert params[1]["extra"]["properties"] == ["used", "available", "quota", "refquota", "usedbysnapshots", "usedbydataset"], params
                return nas.call(method, [], {"extra": {"flat": True}})
            if method == "pool.query":
                return [{**pool, "status": "ONLINE", "size": 0} for pool in nas.call(method)]
            if method == "cronjob.query":
                return nas.call(method)
            if method == "filesystem.listdir":
                (directory, filters) = params
                assert filters == [["name", "=", "forgejo.dump"]], params
                return [{"name": n} for n in dump_files if n.startswith(directory + "/") and n.rsplit("/", 1)[1] == filters[0][2]]
            if method == "filesystem.stat":
                return dump_files[params[0]]
            return answers[method]

        def close(self):
            pass

    dump_files = {}
    exporter.connect = Read
    queried = []
    # The replica and its child, as pool.dataset.query lists them (the fake NAS holds only the file's datasets); the
    # exporter asks for the snapshots of datasets that exist only (#756).
    for name in ("backup-pool/backups/garage/fast-pool-garage", "backup-pool/backups/garage/fast-pool-garage/data"):
        nas.datasets[name] = {**nas.datasets["backup-pool/backups/garage"], "id": name, "quota": prop(0), "refquota": prop(0)}
    exporter.clock = lambda: hour + 7200
    exporter.Replicated.running.clear()
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert len(queried) == len(set(queried)) and {"backup-pool/backups/garage/fast-pool-garage",
            "backup-pool/backups/garage/fast-pool-garage/data", "tank/forgejo_repos", "fast-pool/garage"} <= set(queried), queried
    assert "backup-pool/backups/garage/fast-pool-garage-other" not in queried, "a sibling is not a child"
    assert f'truenas_dataset_quota_bytes{{dataset="backup-pool/media"}} {float(25 * GiB)}' in lines, lines
    assert f'truenas_dataset_used_bytes{{dataset="backup-pool/media"}} {float(20 * GiB)}' in lines
    # Garage's live datasets: their refquota and what their snapshots hold (TrueNASSnapshotSpaceLarge), nothing else.
    assert f'truenas_dataset_refquota_bytes{{dataset="fast-pool/garage/data"}} {float(120 * GiB)}' in lines, lines
    assert f'truenas_dataset_snapshots_used_bytes{{dataset="fast-pool/garage/data"}} {float(3 * GiB)}' in lines, lines
    assert f'truenas_dataset_live_bytes{{dataset="fast-pool/garage/data"}} {float(4 * GiB)}' in lines, lines
    assert {line.split('"')[1] for line in lines if line.startswith("truenas_dataset_live_bytes")} == {
        "fast-pool/garage/data", "fast-pool/garage/meta", "fast-pool/garage/metadata-snapshots"}
    assert {line.split('"')[1] for line in lines if line.startswith("truenas_dataset_snapshots_used_bytes")} == {
        "fast-pool/garage/data", "fast-pool/garage/meta", "fast-pool/garage/metadata-snapshots"}
    assert 'truenas_dataset_available_bytes{dataset="backup-pool"} ' + str(float(899 * GiB)) in lines
    assert {line.split('"')[1] for line in lines if line.startswith("truenas_dataset_quota_bytes")} == {
        "backup-pool/backups/penpot-assets", "backup-pool/backups/garage", "backup-pool/backups/forgejo", "backup-pool/media", "fast-pool/provisioning"}, (
        "only datasets with a quota: Garage's live datasets have a refquota, watched by GarageAlmostFull")
    assert not any('"apps-pool/apps/forgejo"' in line for line in lines), "deeper datasets without a quota stay out"
    # #720: per task the newest snapshot of its own schema (not a manual one, not the other task's), its period and
    # its failure; per replication its state, last success and the newest snapshot on the destination.
    hourly = 'dataset="fast-pool/garage",naming_schema="garage-hourly-%Y-%m-%d_%H-%M"'
    daily = 'dataset="fast-pool/garage",naming_schema="garage-daily-%Y-%m-%d_%H-%M"'
    assert f"truenas_snapshot_task_last_snapshot_timestamp_seconds{{{hourly}}} {float(hour)}" in lines, lines
    assert f"truenas_snapshot_task_last_snapshot_timestamp_seconds{{{daily}}} {float(hour - 6 * 3600 - 1800)}" in lines
    assert f"truenas_snapshot_task_period_seconds{{{hourly}}} 3600.0" in lines and f"truenas_snapshot_task_period_seconds{{{daily}}} 86400.0" in lines
    assert f"truenas_snapshot_task_failed{{{daily}}} 1.0" in lines and f"truenas_snapshot_task_failed{{{hourly}}} 0.0" in lines
    assert 'truenas_snapshot_task_last_snapshot_timestamp_seconds{dataset="tank/forgejo_repos",naming_schema="forgejo-hourly-%Y-%m-%d_%H-%M"} 0.0' in lines
    assert f'truenas_replication_last_success_timestamp_seconds{{name="garage-to-backup-pool"}} {float(hour + 120)}' in lines
    assert ('truenas_replication_destination_last_snapshot_timestamp_seconds{name="garage-to-backup-pool",'
            f'target="backup-pool/backups/garage/fast-pool-garage"}} {float(hour - 3600)}') in lines
    assert 'truenas_replication_state{name="garage-to-backup-pool",state="FINISHED"} 1.0' in lines
    assert 'truenas_replication_failed{name="garage-to-backup-pool"} 0.0' in lines
    # #756: not RUNNING, 0; its period is the shortest of the tasks it follows (hourly and daily: an hour).
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 0.0' in lines, lines
    assert 'truenas_replication_period_seconds{name="garage-to-backup-pool"} 3600.0' in lines, lines
    replica = 'name="garage-to-backup-pool",target="backup-pool/backups/garage/fast-pool-garage"'
    assert f"truenas_replication_destination_snapshots{{{replica}}} 2.0" in lines, lines
    assert f"truenas_replication_destination_held_snapshots{{{replica}}} 1.0" in lines, "the guard's own hold is not counted"
    # The guard's hold on the newest snapshot of the replica and of its child: guarded. A sibling with a longer name
    # (fast-pool-garage-other) is not a child. The child's newest losing its hold: unguarded.
    assert exporter.GUARD_TAG == storage.GUARD_TAG
    assert f"truenas_replication_destination_guarded{{{replica}}} 1.0" in lines, lines
    snapshots[snapshots.index(next(s for s in snapshots if s["dataset"].endswith("fast-pool-garage/data")))]["holds"] = {"truenas": 1}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert f"truenas_replication_destination_guarded{{{replica}}} 0.0" in lines, lines
    assert "truenas_protection_collect_success 1.0" in lines
    # #756: a replica that does not exist (not received yet, or gone): not asked for, unguarded, nothing copied.
    kept = {name: nas.datasets.pop(name) for name in list(nas.datasets) if name.startswith("backup-pool/backups/garage/fast-pool-garage")}
    queried.clear()
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert not [d for d in queried if d.startswith("backup-pool/backups/garage/fast-pool-garage")], queried
    assert f"truenas_replication_destination_guarded{{{replica}}} 0.0" in lines, "the guard holds nothing and exits 0: unguarded"
    assert f"truenas_replication_destination_snapshots{{{replica}}} 0.0" in lines
    assert f"truenas_replication_destination_last_snapshot_timestamp_seconds{{{replica}}} 0.0" in lines
    nas.datasets.update(kept)
    # A replica that exists with no snapshot: the same.
    saved_snapshots = list(snapshots)
    snapshots[:] = [s for s in snapshots if not s["dataset"].startswith("backup-pool/backups/garage/fast-pool-garage")]
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert f"truenas_replication_destination_guarded{{{replica}}} 0.0" in lines, lines
    snapshots[:] = saved_snapshots
    # #756: a run that loops in RUNNING (a partial receive state on the replica). Its seconds count from the earliest
    # start known while it stays RUNNING (the state's time, or when the exporter first saw it); a later state time at a
    # retry does not reset it; any other state does.
    last_success = dict(exporter.Replicated.last)
    replication_state = {"state": "RUNNING", "datetime": {"$date": (hour + 3600) * 1000}}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 3600.0' in lines, lines
    replication_state = {"state": "RUNNING", "datetime": {"$date": (hour + 7000) * 1000}}
    exporter.clock = lambda: hour + 9000
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 5400.0' in lines, \
        "RUNNING since hour + 3600 without a break: a retry's later state time does not shorten it"
    replication_state = {"state": "RUNNING"}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 5400.0' in lines, "no state time: the start already known"
    exporter.Replicated.running.clear()
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 0.0' in lines, "no state time, first seen now"
    replication_state = {"state": "FINISHED", "datetime": {"$date": (hour + 9000) * 1000}}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_running_seconds{name="garage-to-backup-pool"} 0.0' in lines and not exporter.Replicated.running
    # Its period: its own schedule when it has one; otherwise the tasks it follows, by id or expanded.
    tasks = nas.call("pool.snapshottask.query")
    hourly_task = next(t for t in tasks if t["naming_schema"].startswith("garage-hourly"))
    daily_task = next(t for t in tasks if t["naming_schema"].startswith("garage-daily"))
    assert exporter.replication_period({"periodic_snapshot_tasks": [daily_task["id"], hourly_task["id"]]}, tasks) == 3600
    assert exporter.replication_period({"periodic_snapshot_tasks": [daily_task]}, tasks) == 86400
    assert exporter.replication_period({"schedule": {"minute": "0", "hour": "3", "dom": "*", "month": "*", "dow": "*"},
                                        "periodic_snapshot_tasks": [hourly_task]}, tasks) == 86400
    assert exporter.replication_period({"periodic_snapshot_tasks": []}, tasks) == 0
    replication_state = {"state": "FINISHED", "datetime": {"$date": (hour + 120) * 1000}}
    exporter.Replicated.last = last_success
    # A call answered otherwise than documented costs the snapshot series only: the rest is still served.
    original = Read.call

    def broken(self, method, *params):
        if method == "pool.snapshot.query":
            raise RuntimeError("pool.snapshot.query: synthetic")
        return original(self, method, *params)
    Read.call = broken
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert "truenas_protection_collect_success 0.0" in lines and any(l.startswith("truenas_dataset_quota_bytes") for l in lines)
    assert not any(l.startswith("truenas_replication_") for l in lines)
    Read.call = original
    # #793: a failure after the snapshot tasks' series were built (here in the replications' loop) serves none of the
    # protection series: never the tasks without the replications the replica alerts evaluate on.
    period = exporter.replication_period
    exporter.replication_period = lambda *arguments: (_ for _ in ()).throw(KeyError("synthetic: replication period"))
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    exporter.replication_period = period
    assert "truenas_protection_collect_success 0.0" in lines and any(l.startswith("truenas_dataset_quota_bytes") for l in lines)
    assert not any(l.startswith(("truenas_snapshot_task_", "truenas_replication_")) for l in lines), \
        [l for l in lines if l.startswith(("truenas_snapshot_task_", "truenas_replication_"))][:3]
    assert "truenas_database_dump_collect_success 1.0" in lines, "the dumps are read apart"
    # A failed run keeps the last success seen; TrueNAS shows only the last run.
    replication_state = {"state": "ERROR", "error": "synthetic", "datetime": {"$date": (hour + 3720) * 1000}}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert 'truenas_replication_failed{name="garage-to-backup-pool"} 1.0' in lines
    assert f'truenas_replication_last_success_timestamp_seconds{{name="garage-to-backup-pool"}} {float(hour + 120)}' in lines
    # #761: the database dump, found by its cron job's description; no file yet: 0; then its time and size.
    assert exporter.DUMP_PREFIX == storage.DUMP_PREFIX, "the exporter finds the jobs the tool writes"
    where = 'name="forgejo",target="backup-pool/backups/forgejo/database-dump"'
    assert "truenas_database_dump_collect_success 1.0" in lines and f"truenas_database_dump_enabled{{{where}}} 1.0" in lines, lines
    assert f"truenas_database_dump_last_write_timestamp_seconds{{{where}}} 0.0" in lines and f"truenas_database_dump_bytes{{{where}}} 0.0" in lines
    dump_files["/mnt/backup-pool/backups/forgejo/database-dump/forgejo.dump"] = {"mtime": float(hour - 600), "size": 5 * 1024 ** 2}
    dump_files["/mnt/backup-pool/backups/forgejo/database-dump/other.dump"] = {"mtime": 1.0, "size": 1}
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert f"truenas_database_dump_last_write_timestamp_seconds{{{where}}} {float(hour - 600)}" in lines, lines
    assert f"truenas_database_dump_bytes{{{where}}} {float(5 * 1024 ** 2)}" in lines
    assert sum(l.startswith("truenas_database_dump_bytes") for l in lines) == 1, "one series per declared dump"
    # A failed read costs the dump's series only.
    def unreadable(self, method, *params):
        if method == "filesystem.stat":
            raise RuntimeError("filesystem.stat: synthetic")
        return original(self, method, *params)
    Read.call = unreadable
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert "truenas_database_dump_collect_success 0.0" in lines and "truenas_protection_collect_success 1.0" in lines
    assert not any(l.startswith("truenas_database_dump_bytes") for l in lines)
    Read.call = original
    test_dump_declarations()
    test_dump_scenarios()
    test_command_lengths()
    test_guards_before_replications()
    print("PASS: Forgejo's copy (#761): a 95 GiB parent, three replications after its own snapshot tasks, the daily "
          "database dump (a cron job created and corrected, never deleted, its command run on fakes through its failure "
          "paths), the dump's age and size exported")
    print("PASS: allocation as decided, plan, create, update, idempotent re-read; shrink, quota below usage, block size,"
          " type, unknown pool, orphan and duplicate share refused before any write; nothing deleted; apply gated;"
          " used and quota exported for every dataset with a quota; owner set on empty datasets only, never recursively;"
          " snapshot tasks and replications (#720) created and corrected, never deleted, unsafe replication options refused;"
          " the replica guard (a cron job) created and corrected, its command run on a fake zfs through seven failure scenarios, skipped on an unavailable destination pool and while a run holds its lock")


if __name__ == "__main__":
    main()
