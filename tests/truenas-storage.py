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
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("truenas_storage", ROOT / "scripts/truenas-storage.py")
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)
GiB = 1024 ** 3
WRITES = {"pool.dataset.create", "pool.dataset.update", "sharing.nfs.create", "sharing.nfs.update", "filesystem.setperm"}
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


def set_prop(entry, key, value):
    if key in ("recordsize", "volblocksize"):
        entry[key] = prop(value, str(storage.size(value)), value)
    elif key == "compression":
        entry[key] = prop(value.lower(), value.lower(), value)
    elif key in ("comments",):
        entry["user_properties"]["comments"] = prop(value, value, value)  # where TrueNAS 25.10.7 returns it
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
        if method == "pool.dataset.query":
            assert params == ([], {"extra": {"flat": True}}), params
            return copy.deepcopy(list(self.datasets.values()))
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
         dataset("fast-pool/apps", size=928 * GiB), dataset("fast-pool/apps/forgejo", size=928 * GiB),
         dataset("fast-pool/ix-apps", size=928 * GiB), dataset("tank"), dataset("tank/plex_media")],
        [{"id": 1, "path": "/mnt/tank/plex_media", "hosts": [], "networks": ["192.168.0.0/24"]},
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
    # Every backup copy under backup-pool/backups/ belongs to the uid its copying job runs as and that the NFS export
    # squashes every user to (nobody, 65534), mode 0700: required on each one, not merely allowed. The parent has none.
    copies = [d for d in document["datasets"] if d["name"].startswith("backup-pool/backups/")]
    assert copies and all(d.get("owner") == {"user": 65534, "group": 65534, "mode": 0o700} for d in copies), copies
    assert "owner" not in entry(document, "backup-pool/backups"), "the parent is never re-owned"
    assert not any("owner" in d for d in document["datasets"]
                   if not d["name"].startswith(("fast-pool/garage/", "backup-pool/backups/"))), "only where an app needs it"
    without = variant(lambda d: [x.pop("owner", None) for x in d["datasets"]])
    nas = today()
    assert run(storage.cmd_apply, nas, without)[0] == 0
    assert not [c for c in nas.calls if c[0].startswith("filesystem.")], "a dataset without owner is never touched"

    # Live state: created without an owner (root:root 0755), empty.
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and out.count("  owner: 0:0 0755 -> 568:568 0750") == 2 and "fast-pool/garage/data: 1 to change" in out, out
    assert "  owner: 0:0 0755 -> 65534:65534 0700" in out, out
    assert not [c for c in nas.calls if c[0] == "filesystem.stat" and "media" in c[1]], "datasets without owner are not read"
    mark = len(nas.writes())
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0 and "/mnt/fast-pool/garage/meta: owner set to 568:568 0750" in out, out
    assert [c[1]["path"] for c in nas.writes()[mark:]] == ["/mnt/backup-pool/backups/penpot-assets", "/mnt/fast-pool/garage/data",
                                                          "/mnt/fast-pool/garage/meta"]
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


def main():
    document = storage.load()

    # The committed allocation (TASK-065, operator 2026-12-04).
    pbs = entry(document, "backup-pool/pbs-datastore")
    assert pbs["type"] == "volume" and pbs["volsize"] == 500 * GiB and pbs["sparse"] is False and pbs["volblocksize"] >= 16 * 1024
    assert entry(document, "backup-pool/media")["quota"] == 100 * GiB
    assert entry(document, "fast-pool/garage/data")["quota"] == 120 * GiB
    meta = entry(document, "fast-pool/garage/meta")
    assert meta["quota"] == 10 * GiB and meta["recordsize"] <= 32 * 1024, "small records for the metadata database"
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
        return sum(d["volsize"] if d["type"] == "volume" else d.get("quota", 0) for d in document["datasets"] if d["name"].startswith(pool + "/"))
    # PBS's zvol, the media and the backup copies (#685): at most 75 % of backup-pool's usable capacity promised (the
    # operator's decision of 2026-12-21, #726; it was two thirds when the pool held only PBS's zvol and the media, and it
    # is not raised further without another decision). What the figures are: the disk is 1 TB (931 GiB), the pool's
    # usable ZFS capacity 899 GiB; promised = reservations (PBS's 500 GiB zvol, 502 GiB with its metadata) plus quotas
    # (media 100 GiB, Penpot's copy 50 GiB) = 650 GiB by this file's count, 652 GiB on the pool: 72.5 %; actually
    # written: 3 GiB. A quota is a ceiling, not consumption. A quarter (225 GiB) stays unpromised: 23 GiB of it under
    # the ceiling for further copies, the rest the headroom ZFS keeps its copy-on-write allocation fast with.
    assert promised("backup-pool") == 650 * GiB and promised("backup-pool") <= 0.75 * 899 * GiB, "a quarter of backup-pool stays unpromised"
    copy = entry(document, "backup-pool/backups/penpot-assets")
    assert copy["quota"] == 50 * GiB and copy["owner"] == {"user": 65534, "group": 65534, "mode": 0o700}, copy
    assert "quota" not in entry(document, "backup-pool/backups"), "each copy carries its own quota"
    assert promised("fast-pool") == 162 * GiB, "Garage's quotas and the PBS system disk's rollback copy; the apps' datasets are not capped"
    assert promised("app-pool") == 32 * GiB, "the PBS system disk"
    share, copy_share = document["nfs"]
    assert share["path"] == "/mnt/backup-pool/media" and share["ro"] is False and share["enabled"] is True
    # Penpot's assets copy (#685): the three k3s nodes by address (pods leave with their node's), every user squashed
    # to the dataset's owner; no network range, no kube-vip address.
    assert copy_share["path"] == "/mnt/backup-pool/backups/penpot-assets" and copy_share["enabled"] is True
    assert copy_share["hosts"] == ["192.168.0.40", "192.168.0.41", "192.168.0.42"] and not copy_share.get("networks"), copy_share
    assert copy_share["mapall_user"] == "nobody" and copy_share["mapall_group"] == "nogroup", copy_share
    assert not any(k.startswith("maproot") for k in copy_share), "nobody is root on the copy"
    assert share["hosts"] == sorted(f"192.168.0.{n}" for n in (10, 11, 12, 14, 16)) and share["maproot_user"] == "root"
    assert not any(k.startswith("mapall") for k in share), "Proxmox writes as root: maproot, never mapall"
    assert [d["name"].count("/") for d in document["datasets"]] == sorted(d["name"].count("/") for d in document["datasets"])

    # Plan against the NAS of today: everything to create, nothing written, the leftovers reported and left alone.
    nas = today()
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and not nas.writes(), out
    assert "backup-pool/pbs-datastore: create volume, volsize 500.0 GiB, volblocksize 64K, sparse False, compression LZ4" in out, out
    assert "apps-pool" not in out
    assert "fast-pool/apps: on TrueNAS, not in the file (left alone, with 1 below it)" in out and "fast-pool/apps/forgejo:" not in out
    assert "nfs /mnt/tank/plex_media: on TrueNAS, not in the file (left alone)" in out and "\ntank/plex_media:" not in out
    assert "backup-pool: the file reserves or caps 650.0 GiB of 899.0 GiB (72 %)" in out, out
    assert "fast-pool: the file reserves or caps 162.0 GiB of 928.0 GiB (17 %)" in out, out
    assert "app-pool: the file reserves or caps 32.0 GiB of 360.0 GiB (9 %)" in out, out

    # Apply: parents before children, datasets before the share, then read again: no difference left.
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0, out
    created = [call[1]["name"] if call[0] == "pool.dataset.create" else call[1]["path"] for call in nas.writes()]
    assert created == ["backup-pool/pbs-datastore", "backup-pool/media", "backup-pool/backups", "fast-pool/garage", "fast-pool/vms",
                       "app-pool/vms", "backup-pool/backups/penpot-assets", "fast-pool/garage/data", "fast-pool/garage/meta",
                       "fast-pool/vms/pbs-os", "app-pool/vms/pbs-os",
                       "/mnt/backup-pool/backups/penpot-assets", "/mnt/fast-pool/garage/data", "/mnt/fast-pool/garage/meta",
                       "/mnt/backup-pool/media", "/mnt/backup-pool/backups/penpot-assets"], created
    volume = nas.writes()[0][1]
    assert volume == {"name": "backup-pool/pbs-datastore", "type": "VOLUME", "volsize": 500 * GiB, "volblocksize": "64K",
                      "sparse": False, "compression": "LZ4", "comments": entry(document, "backup-pool/pbs-datastore")["comments"]}, volume
    assert {"recordsize": "16K", "quota": 10 * GiB}.items() <= nas.writes()[8][1].items()
    assert all(call[0].endswith(".create") or call[0] == "filesystem.setperm" for call in nas.writes()), "a new layout only creates"
    assert [c[1] for c in nas.writes() if c[0] == "filesystem.setperm"] == [
        {"path": "/mnt/backup-pool/backups/penpot-assets", "uid": 65534, "gid": 65534, "mode": "700", "options": SETPERM_OPTIONS}] + [
        {"path": f"/mnt/fast-pool/garage/{d}", "uid": 568, "gid": 568, "mode": "750", "options": SETPERM_OPTIONS} for d in ("data", "meta")]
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
    assert all(nas_live.datasets[n]["user_properties"]["comments"]["value"] == label for n, label in labels.items())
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
    set_prop(nas.datasets["fast-pool/garage/data"], "quota", 200 * GiB)
    nas.shares[-2]["hosts"] = ["192.168.0.10"]
    code, out = run(storage.cmd_plan, nas, document)
    assert code == 2 and "  compression: OFF -> LZ4" in out and "  quota: 200.0 GiB -> 120.0 GiB" in out, out
    code, out = run(storage.cmd_apply, nas, document)
    assert code == 0, out
    assert nas.writes()[before:] == [("pool.dataset.update", "backup-pool/media", {"compression": "LZ4"}),
                                     ("pool.dataset.update", "fast-pool/garage/data", {"quota": 120 * GiB}),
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

    # Refusals: nothing at all is written, not even the changes that would be allowed.
    def refused(session, doc, expected):
        mark = len(session.writes())
        code, out = run(storage.cmd_plan, session, doc)
        assert code == 1 and f"REFUSED {expected}" in out, (expected, out)
        code, out = run(storage.cmd_apply, session, doc)
        assert code == 1 and "nothing applied" in out and len(session.writes()) == mark, (expected, out)

    nas = today()
    run(storage.cmd_apply, nas, document)
    set_prop(nas.datasets["backup-pool/media"], "compression", "OFF")  # an allowed change, held back by the refusals
    set_prop(nas.datasets["backup-pool/pbs-datastore"], "volsize", 600 * GiB)
    refused(nas, document, "backup-pool/pbs-datastore: volsize 600.0 GiB -> 500.0 GiB would shrink the zvol")
    set_prop(nas.datasets["backup-pool/pbs-datastore"], "volsize", 500 * GiB)
    nas.datasets["fast-pool/garage/data"]["used"] = prop(130 * GiB)
    set_prop(nas.datasets["fast-pool/garage/data"], "quota", 150 * GiB)
    refused(nas, document, "fast-pool/garage/data: quota 120.0 GiB would be below the 130.0 GiB already used")
    nas.datasets["fast-pool/garage/data"]["used"] = prop(1 * GiB)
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
    orphan = variant(lambda d: d["datasets"].remove([x for x in d["datasets"] if x["name"] == "fast-pool/garage"][0]))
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
    named = set(re.findall(r'"((?:pool|sharing|zfs|filesystem)\.[a-z_.]+)"', source))
    assert named == {"pool.query", "pool.dataset.query", "sharing.nfs.query", "filesystem.stat", "filesystem.listdir"} | WRITES, named
    assert not re.search(r"\.delete|destroy", source), "no delete anywhere in the script"

    owners(document)

    # The file is checked before any connection: pools, types, sizes, shares.
    invalid(lambda d: entry_of(d, "fast-pool/garage/data").update(owner={"user": 568, "group": 568, "mode": "999"}), "owner is {user")
    invalid(lambda d: entry_of(d, "fast-pool/garage/data").update(owner={"user": "apps", "group": 568, "mode": "0750"}), "owner is {user")
    invalid(lambda d: entry_of(d, "fast-pool/vms/pbs-os").update(owner={"user": 568, "group": 568, "mode": "0750"}), "not a field of a volume: owner")
    invalid(lambda d: d["datasets"].append({"name": "tank/other", "type": "filesystem"}), "tank/other: not under one of the pools")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "volume", "volsize": "1GiB", "volblocksize": "16K"}), "states volsize, sparse")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "volume", "volsize": "1GiB", "sparse": True, "volblocksize": "3K"}), "volblocksize is one of")
    invalid(lambda d: d["datasets"].append({"name": "backup-pool/x", "type": "filesystem", "quota": "100MiB"}), "quota is at least 1 GiB")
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
    nas.datasets["fast-pool/garage/data"]["used"] = prop(100 * GiB)
    answers = {"system.info": {"version": "TrueNAS-25.10.7"}, "disk.query": [], "disk.temperatures": {}, "app.query": [], "alert.list": []}

    class Read:
        def call(self, method, *params):
            if method == "pool.dataset.query":
                assert params[1]["extra"]["properties"] == ["used", "available", "quota"], params
                return nas.call(method, [], {"extra": {"flat": True}})
            if method == "pool.query":
                return [{**pool, "status": "ONLINE", "size": 0} for pool in nas.call(method)]
            return answers[method]

        def close(self):
            pass

    exporter.connect = Read
    lines = [line for line in exporter.collect() if not line.startswith("#")]
    assert f'truenas_dataset_quota_bytes{{dataset="fast-pool/garage/data"}} {float(120 * GiB)}' in lines, lines
    assert f'truenas_dataset_used_bytes{{dataset="fast-pool/garage/data"}} {float(100 * GiB)}' in lines
    assert 'truenas_dataset_available_bytes{dataset="backup-pool"} ' + str(float(899 * GiB)) in lines
    assert {line.split('"')[1] for line in lines if line.startswith("truenas_dataset_quota_bytes")} == {
        "backup-pool/backups/penpot-assets", "backup-pool/media", "fast-pool/garage/data", "fast-pool/garage/meta"}, "only datasets with a quota"
    assert not any('"apps-pool/apps/forgejo"' in line for line in lines), "deeper datasets without a quota stay out"
    print("PASS: allocation as decided, plan, create, update, idempotent re-read; shrink, quota below usage, block size,"
          " type, unknown pool, orphan and duplicate share refused before any write; nothing deleted; apply gated;"
          " used and quota exported for every dataset with a quota; owner set on empty datasets only, never recursively")


if __name__ == "__main__":
    main()
