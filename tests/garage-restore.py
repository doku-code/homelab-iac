#!/usr/bin/env python3
"""The restore exercise of Garage (#720): scripts/garage-restore.py, its playbook and its Make targets, offline.

prepare clones only the replica's snapshot, the same one on its three datasets, into the exercise's own datasets,
exports them to one disposable address and refuses leftovers; cleanup removes only the exercise's shares and clones
(origin checked, never recursive) and leaves anything else; the check compares identity, buckets, keys and grants and
reads sampled objects by size and MD5; the playbook binds every port to 127.0.0.1 with throwaway secrets and a pinned
binary; the Make targets are approval-gated and always clean up.
"""
import hashlib
import importlib.util
import io
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("garage_restore", ROOT / "scripts/garage-restore.py")
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)
HOUR = 1_766_300_400


def creation(seconds):
    return {"creation": {"rawvalue": str(seconds), "parsed": None}}


class FakeTrueNAS:
    """The calls the exercise makes, as TrueNAS 25.10 answers them; anything else fails the test."""

    def __init__(self, snapshots=None):
        self.snapshots = snapshots if snapshots is not None else [
            {"dataset": f"{restore.REPLICA}/{c}", "snapshot_name": f"garage-hourly-2025-12-21_0{h}-00", "properties": creation(HOUR + (h - 7) * 3600)}
            for c in restore.CHILDREN for h in (6, 7)]
        # holds: {snapshot name: set of tags}, as ZFS keeps them (one hold per tag).
        self.datasets, self.shares, self.calls, self.holds = {}, [], [], {}

    def call(self, method, *params):
        self.calls.append((method, params))
        if method == "pool.snapshot.query":
            (filters,), options = params[0], params[1]
            # #793: one `=` filter per call, never `in` or `^`, which list every snapshot of the NAS.
            assert len(filters) == 3 and filters[1] == "=", f"one dataset per call: {params}"
            if options["extra"] == {"holds": True}:   # hold and release: the replica's top dataset, with its holds
                assert filters[2] == restore.REPLICA and "holds" in options["select"]
                names = sorted({s["snapshot_name"] for s in self.snapshots})
                return [{"dataset": restore.REPLICA, "snapshot_name": n,
                         **({"holds": {tag: 1 for tag in sorted(self.holds[n])}} if self.holds.get(n) else {})} for n in names]
            assert options["extra"] == {"properties": ["creation"]} and filters[2] != restore.REPLICA, params
            return [s for s in self.snapshots if s["dataset"] == filters[2]]
        if method in ("pool.snapshot.hold", "pool.snapshot.release"):
            snapshot, options = params
            assert snapshot.startswith(restore.REPLICA + "@") and options == {"recursive": True}, params
            name = snapshot.split("@", 1)[1]
            tags = self.holds.setdefault(name, set())
            if method == "pool.snapshot.hold":
                assert "truenas" not in tags, "only what lacks the tag: ZFS refuses a tag held twice"
                tags.add("truenas")
            else:
                assert tags, "only what is held"
                tags.clear()   # pool.snapshot.release drops every tag
            return None
        if method == "pool.dataset.query":
            (flt,), options = params[0], params[1]
            assert flt[:2] == ["id", "^"] and options["extra"]["flat"]
            return [dict(d) for name, d in self.datasets.items() if name.startswith(flt[2])]
        if method == "pool.dataset.create":
            (data,) = params
            assert data["name"] == restore.PARENT and data["comments"] == restore.MARKER and data["quota"] == 2 * 1024 ** 3
            # As TrueNAS 25.10.7 answers (#765): `value` upper-cased, `rawvalue` and `parsed` as written.
            self.datasets[data["name"]] = {"id": data["name"], "user_properties": {"comments": {
                "value": data["comments"].upper(), "rawvalue": data["comments"], "parsed": data["comments"]}}}
            return {}
        if method == "pool.snapshot.clone":
            (data,) = params
            assert data["snapshot"].startswith(restore.REPLICA + "/") and data["dataset_dst"] in restore.CLONES.values(), data
            assert data["dataset_properties"] == {"readonly": "off"}
            # The live answer of 2026-12-22 (#765): value BACKUP-POOL/BACKUPS/GARAGE/...@GARAGE-HOURLY-..., rawvalue as written.
            self.datasets[data["dataset_dst"]] = {"id": data["dataset_dst"], "origin": {
                "value": data["snapshot"].upper(), "rawvalue": data["snapshot"], "parsed": data["snapshot"]}}
            return True
        if method == "sharing.nfs.query":
            return [dict(s) for s in self.shares]
        if method == "sharing.nfs.create":
            (data,) = params
            assert data["mapall_user"] is None and data["maproot_user"] is None and data["networks"] == []
            self.shares.append({"id": len(self.shares) + 1, **data})
            return self.shares[-1]
        if method == "sharing.nfs.delete":
            self.shares = [s for s in self.shares if s["id"] != params[0]]
            return True
        if method == "pool.dataset.delete":
            name, options = params
            assert options == {"recursive": False, "force": False}, "never recursive, never forced"
            assert not any(n.startswith(name + "/") for n in self.datasets), "ZFS refuses a dataset with children"
            del self.datasets[name]
            return True
        raise AssertionError(f"the exercise called {method}")


LIVE = {"nodes": ["n1"], "layout_version": 3, "roles": [("n1", "garage", 400)],
        "buckets": {"b1": {"aliases": ["doku-pg-backup"], "created": "2026-12-01T00:00:00Z", "quotas": {"maxSize": 1},
                           "objects": 3, "bytes": 30, "grants": {"k1": ["read", "write"], "k2": ["read"]}}},
        "keys": {"k1": {"name": "doku-pg-backup", "created": "2026-12-01T00:00:00Z"}, "k2": {"name": "doku-pg-backup-read", "created": None}}}


# What services/garage/buckets.yaml declares, as declared() writes it into the inventory: the reference without a live
# Garage (comment 1968 of #720).
DECLARED = restore.declared(yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text()))


def quiet(call, *args):
    out = io.StringIO()
    with redirect_stdout(out):
        result = call(*args)
    return result, out.getvalue()


def refused(call, *args, expected):
    try:
        quiet(call, *args)
    except restore.Refused as error:
        assert expected in str(error), (expected, str(error))
        return
    raise AssertionError(f"accepted although {expected}")


def test_guard():
    for name in ("fast-pool/garage/data", restore.REPLICA, f"{restore.REPLICA}/meta", "backup-pool/backups/garage",
                 "backup-pool/media", "backup-pool/garage-restore/other"):
        refused(restore.guard, [name], expected="")
    restore.guard([restore.PARENT, *restore.CLONES.values()])


def test_prepare_and_cleanup():
    nas = FakeTrueNAS()
    result, out = quiet(restore.prepare, nas, "192.168.0.242", DECLARED)
    assert result["snapshot"] == "garage-hourly-2025-12-21_07-00", "the newest hourly snapshot"
    assert result["pitr_target"] == "2025-12-21 06:15:00+00", result["pitr_target"]   # 07:00 UTC minus 45 minutes
    assert result["declared"] == DECLARED and result["live"] is None, "nothing live by default"
    assert DECLARED["buckets"]["doku-pg-backup"] == {"grants": {"doku-pg-backup": ["read", "write"], "doku-pg-backup-read": ["read"]},
                                                     "quotas": {"maxSize": 42949672960, "maxObjects": None}}
    assert [c[1][0]["snapshot"] for c in nas.calls if c[0] == "pool.snapshot.clone"] == [
        f"{restore.REPLICA}/{c}@garage-hourly-2025-12-21_07-00" for c in restore.CHILDREN]
    assert [(s["path"], s["hosts"], s["ro"]) for s in nas.shares] == [
        ("/mnt/backup-pool/garage-restore/data", ["192.168.0.242"], False),
        ("/mnt/backup-pool/garage-restore/meta", ["192.168.0.242"], True),
        ("/mnt/backup-pool/garage-restore/metadata-snapshots", ["192.168.0.242"], True)]
    assert not [c for c in nas.calls if c[0].endswith(".delete") or "update" in c[0]], "prepare deletes and changes nothing"
    # A second run before the cleanup: refused, nothing created.
    mark = len(nas.calls)
    refused(restore.prepare, nas, "192.168.0.242", DECLARED, expected="left from an earlier run")
    assert not [c for c in nas.calls[mark:] if c[0].endswith((".create", ".clone"))]
    # Only a disposable address.
    refused(restore.prepare, FakeTrueNAS(), "192.168.0.13", DECLARED, expected="disposable VM")
    refused(restore.prepare, FakeTrueNAS(), "192.168.0.0/24", DECLARED, expected="disposable VM")
    # A snapshot missing on one dataset, or taken at different instants: refused.
    partial = FakeTrueNAS([s for s in FakeTrueNAS().snapshots if not s["dataset"].endswith("/meta") or "06-00" in s["snapshot_name"]])
    assert quiet(restore.pick, partial)[0][0] == "garage-hourly-2025-12-21_06-00", "only a snapshot on all three"
    split = FakeTrueNAS()
    split.snapshots[-1]["properties"] = creation(HOUR + 5)
    refused(restore.pick, split, "garage-hourly-2025-12-21_07-00", expected="not taken at one instant")
    refused(restore.pick, FakeTrueNAS([]), expected="no garage-hourly snapshot")
    refused(restore.pick, FakeTrueNAS(), "garage-hourly-2020-01-01_00-00", expected="not on all three")

    # cleanup: the shares, the clones (children first), the parent; the origin snapshots stay untouched.
    code, out = quiet(restore.cleanup, nas)
    assert code == 0 and not nas.shares and not nas.datasets, out
    assert [c[1][0] for c in nas.calls if c[0] == "pool.dataset.delete"] == [*restore.CLONES.values(), restore.PARENT]
    assert "the snapshot itself stays" in out
    assert quiet(restore.cleanup, nas)[0] == 0, "nothing left: nothing to do"

    # Something that is not the exercise's: left alone, and the parent kept.
    nas = FakeTrueNAS()
    quiet(restore.prepare, nas, "192.168.0.241", DECLARED)
    nas.datasets[restore.CLONES["data"]]["origin"] = {"value": "FAST-POOL/GARAGE/DATA@X", "rawvalue": "fast-pool/garage/data@x",
                                                      "parsed": "fast-pool/garage/data@x"}
    nas.datasets[f"{restore.PARENT}/someone"] = {"id": f"{restore.PARENT}/someone"}
    nas.shares.append({"id": 99, "path": f"/mnt/{restore.PARENT}/someone", "comment": "not ours"})
    code, out = quiet(restore.cleanup, nas)
    assert code == 1 and restore.CLONES["data"] in nas.datasets and restore.PARENT in nas.datasets, out
    assert f"{restore.PARENT}/someone" in nas.datasets and [s["id"] for s in nas.shares] == [99], out
    assert restore.CLONES["meta"] not in nas.datasets, "the exercise's own clones still go"
    assert "left alone" in out and f"{restore.PARENT}: kept" in out

    # A parent of that name without the exercise's comment: kept, even when empty (not the exercise's to remove).
    nas = FakeTrueNAS()
    nas.datasets[restore.PARENT] = {"id": restore.PARENT, "user_properties": {"comments": {"value": "someone else's"}}}
    code, out = quiet(restore.cleanup, nas)
    assert code == 1 and restore.PARENT in nas.datasets and f"{restore.PARENT}: kept (not the exercise)" in out, out
    assert not [c for c in nas.calls if c[0] == "pool.dataset.delete"], "nothing deleted"
    # preflight refuses the same leftovers prepare refuses, and creates nothing.
    refused(restore.preflight, nas, expected="left from an earlier run")
    assert quiet(restore.preflight, FakeTrueNAS())[0] is None
    assert not [c for c in nas.calls if c[0].endswith((".create", ".clone", ".delete"))]


def test_text():
    """#765: the case as written, whatever `value` says (the refusal of a clone of anything else is tested above)."""
    real = f"{restore.REPLICA}/data@garage-hourly-2026-12-22_19-00"
    assert restore.text({"value": real.upper(), "rawvalue": real, "parsed": real, "source": "-"}) == real
    assert restore.text({"value": real.upper(), "parsed": real}) == real
    assert restore.text({"value": real}) == real and restore.text(real) == real
    assert restore.text({"value": "-", "rawvalue": "-"}) == "" and restore.text(None) == "" and restore.text({}) == ""


def test_hold_and_release():
    nas = FakeTrueNAS()
    nas.holds["garage-hourly-2025-12-21_06-00"] = {"truenas"}              # held already: not held twice
    nas.holds["garage-hourly-2025-12-21_07-00"] = {"homelab-iac-guard"}    # the guard's tag only: still held here
    code, out = quiet(restore.hold, nas)
    assert code == 0 and nas.holds == {"garage-hourly-2025-12-21_06-00": {"truenas"},
                                       "garage-hourly-2025-12-21_07-00": {"homelab-iac-guard", "truenas"}}, out
    assert [c[1][0] for c in nas.calls if c[0] == "pool.snapshot.hold"] == [f"{restore.REPLICA}@garage-hourly-2025-12-21_07-00"]
    assert "TrueNASReplicationFailed" in out and "garage-replica-release" in out
    code, out = quiet(restore.release, nas)
    assert code == 0 and not any(nas.holds.values()), out
    assert len([c for c in nas.calls if c[0] == "pool.snapshot.release"]) == 2
    assert "The guard's hold on the newest copy went too" in out, "release says it drops the guard's tag"
    assert quiet(restore.release, nas)[0] == 0, "nothing held: nothing to do"
    refused(restore.hold, FakeTrueNAS([]), expected="holds no snapshot")
    assert not [c for c in nas.calls if c[0] not in ("pool.snapshot.query", "pool.snapshot.hold", "pool.snapshot.release")]


def test_pick_metadata():
    import struct
    import tempfile

    def lmdb(psize, last_pages, txnids, length):
        pages = bytearray()
        for last, txnid in zip(last_pages, txnids):
            page = bytearray(psize)
            struct.pack_into("<I", page, 16, 0xBEEFC0DE)
            struct.pack_into("<I", page, 40, psize)
            struct.pack_into("<QQ", page, 136, last, txnid)
            pages += page
        return bytes(pages) + bytes(max(0, length - len(pages)))

    def sqlite(page_size, pages, length):
        head = bytearray(b"SQLite format 3\0" + bytes(84))
        struct.pack_into(">H", head, 16, page_size)
        struct.pack_into(">I", head, 28, pages)
        return bytes(head) + bytes(length - 100)

    # Garage 2.6's layout (#796): <time>/db.lmdb, one file (a compacted LMDB copy), or <time>/db.sqlite.
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        for name, body in (("2026-12-21T09:00:00Z", lmdb(4096, (9, 7), (6, 5), 10 * 4096)),
                           ("2026-12-21T10:00:00Z", lmdb(4096, (9, 12), (7, 8), 10 * 4096)),   # the newer meta wants 13 pages
                           ("2026-12-21T11:00:00Z", b"")):                                     # written as the snapshot was taken
            (base / name).mkdir()
            (base / name / "db.lmdb").write_bytes(body)
        (base / "notes").mkdir()
        assert restore.pick_metadata(directory, "lmdb") == ("2026-12-21T09:00:00Z", ["2026-12-21T11:00:00Z", "2026-12-21T10:00:00Z"])
        # The live layout (a db.lmdb directory with data.mdb) is not a snapshot of 2.6, and neither is a bare data.mdb.
        (base / "2026-12-21T12:00:00Z" / "db.lmdb").mkdir(parents=True)
        (base / "2026-12-21T12:00:00Z" / "db.lmdb" / "data.mdb").write_bytes(lmdb(4096, (9, 7), (6, 5), 10 * 4096))
        (base / "2026-12-21T13:00:00Z").mkdir()
        (base / "2026-12-21T13:00:00Z" / "data.mdb").write_bytes(lmdb(4096, (9, 7), (6, 5), 10 * 4096))
        assert restore.pick_metadata(directory, "lmdb")[0] == "2026-12-21T09:00:00Z"
        (base / "2026-12-21T09:00:00Z" / "db.lmdb").write_bytes(lmdb(4096, (9, 7), (6, 5), 5 * 4096))
        refused(restore.pick_metadata, directory, "lmdb", expected="all incomplete")
    with tempfile.TemporaryDirectory() as directory:
        for name, length in (("2026-12-21T10:00:00Z", 2 * 4096), ("2026-12-21T09:00:00Z", 3 * 4096)):
            Path(directory, name).mkdir()
            Path(directory, name, "db.sqlite").write_bytes(sqlite(4096, 3, length))
        Path(directory, "2026-12-21T11:00:00Z").write_bytes(sqlite(4096, 3, 3 * 4096))  # a bare file: not 2.6's layout
        assert restore.pick_metadata(directory, "sqlite") == ("2026-12-21T09:00:00Z", ["2026-12-21T11:00:00Z", "2026-12-21T10:00:00Z"])
    return lmdb, sqlite


def test_snapshot_put_in_place(lmdb, sqlite):
    """#796: the playbook's step, run as written (uid 568's setpriv and the template variables substituted), puts the
    chosen snapshot where Garage opens it: <metadata>/db.lmdb/data.mdb in a new directory, or db.sqlite without the
    copied node's -wal and -shm."""
    import shutil
    import subprocess
    import tempfile
    plays = yaml.safe_load((ROOT / "ansible/playbooks/restore-exercise-garage.yml").read_text())
    (step,) = [task for task in plays[0]["tasks"][0]["block"] if task["name"].startswith("Take Garage's newest complete")]
    script = step["ansible.builtin.shell"].replace("setpriv --reuid=568 --regid=568 --clear-groups -- ", "")
    assert "setpriv" not in script, "every command of the step runs through as568"
    for engine in ("lmdb", "sqlite"):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            for sub in ("check", "meta", "nfs/metadata-snapshots"):
                (base / sub).mkdir(parents=True)
            shutil.copy(ROOT / "scripts/garage-restore.py", base / "check/garage-restore.py")
            shutil.copy(ROOT / "scripts/http_json.py", base / "check/http_json.py")
            snapshots = base / "nfs/metadata-snapshots"
            newest = lmdb(4096, (9, 7), (6, 5), 10 * 4096) if engine == "lmdb" else sqlite(4096, 3, 3 * 4096)
            older = newest + b"older"
            for name, body in (("2026-12-23T05:19:28Z", newest), ("2026-12-23T04:19:28Z", older)):
                (snapshots / name).mkdir()
                (snapshots / name / restore.SNAPSHOT_FILE[engine]).write_bytes(body)
            meta = base / "meta"
            if engine == "lmdb":  # the copied node's live database
                (meta / "db.lmdb").mkdir()
                (meta / "db.lmdb/data.mdb").write_bytes(b"live")
                (meta / "db.lmdb/lock.mdb").write_bytes(b"lock")
            else:
                for name in ("db.sqlite", "db.sqlite-wal", "db.sqlite-shm"):
                    (meta / name).write_bytes(b"live")
            rendered = (script.replace("{{ garage_restore_root }}", root)
                        .replace("{{ garage_restore_engine.stdout_lines[-1] }}", engine)
                        .replace("as568 python3 ", f"as568 {sys.executable} "))
            assert "{{" not in rendered, rendered
            result = subprocess.run(["bash", "-c", rendered], capture_output=True, text=True, timeout=60)
            assert result.returncode == 0, result.stderr
            assert result.stdout.splitlines()[-1] == "2026-12-23T05:19:28Z", result.stdout
            if engine == "lmdb":
                assert sorted(p.name for p in (meta / "db.lmdb").iterdir()) == ["data.mdb"], list((meta / "db.lmdb").iterdir())
                assert (meta / "db.lmdb/data.mdb").read_bytes() == newest
            else:
                assert sorted(p.name for p in meta.iterdir()) == ["db.sqlite"], list(meta.iterdir())
                assert (meta / "db.sqlite").read_bytes() == newest
            assert (snapshots / "2026-12-23T05:19:28Z" / restore.SNAPSHOT_FILE[engine]).read_bytes() == newest, "read only"


def test_read_buckets():
    body = b"x" * 1000
    whole = (body, hashlib.md5(body).hexdigest())
    calls = []

    def call(endpoint, body=None):
        calls.append((endpoint, body))
        return {}

    class Buckets(FakeS3):
        def __init__(self, by_bucket):
            self.by_bucket = by_bucket

        def request(self, method, bucket="", key="", query=None):
            self.objects = self.by_bucket[bucket]
            return FakeS3.request(self, method, bucket, key, query)

    alias = restore.CHECK_ALIAS.format("b2aaaaaaaaaa")
    buckets = {"b1": {"aliases": ["doku-pg-backup"], "objects": 1}, "b2aaaaaaaaaaaaaa": {"aliases": [], "objects": 1},
               "b3": {"aliases": ["empty"], "objects": 0}}
    s3 = Buckets({"doku-pg-backup": {"a": whole}, alias: {"p": (b"y" * 10, "0" * 32 + "-2")}, "empty": {}})
    results = restore.read_buckets(call, s3, "GK1", buckets)
    assert all(ok for _, ok, _ in results), results
    assert ("AddBucketAlias", {"bucketId": "b2aaaaaaaaaaaaaa", "globalAlias": alias}) in calls, "a bucket without an alias is read too"
    assert all(b["permissions"] == {"read": True, "write": False, "owner": False} for e, b in calls if e == "AllowBucketKey")
    assert results[-1] == ("objects verified by MD5", True, "1")
    # Nothing verified by MD5 (multipart only): the check fails.
    results = restore.read_buckets(call, Buckets({alias: {"p": (b"y" * 10, "0" * 32 + "-2")}}), "GK1",
                                   {"b2aaaaaaaaaaaaaa": {"aliases": [], "objects": 1}})
    assert results[-1][1] is False and "none" in results[-1][2], results
    # Listed but none read (all over the limit), or listing nothing while the bucket counts objects: failures.
    big = (b"z" * (restore.SAMPLE_BYTES + 1), "0" * 32)
    results = restore.read_buckets(call, Buckets({"doku-pg-backup": {"big": big}}), "GK1", {"b1": {"aliases": ["doku-pg-backup"], "objects": 1}})
    assert [d for n, ok, d in results if n == "objects of doku-pg-backup"] == ["lists 1 objects and none could be read (1 over 64 MiB)"]
    assert not results[0][1]
    results = restore.read_buckets(call, Buckets({"doku-pg-backup": {}}), "GK1", {"b1": {"aliases": ["doku-pg-backup"], "objects": 2}})
    assert not results[0][1] and "counts 2 objects" in results[0][2], results


def restored_as_declared():
    """A restored node holding what the file declares, plus a bucket and a key the file no longer has (Plane's)."""
    keys = {f"GK{i}": {"name": name, "created": None} for i, name in enumerate(DECLARED["keys"] + ["plane-uploads"])}
    ids = {k["name"]: ident for ident, k in keys.items()}
    buckets = {f"b{i}": {"aliases": [name], "created": None, "objects": 1, "bytes": 10,
                         "quotas": bucket["quotas"] or {"maxSize": None, "maxObjects": None},
                         "grants": {ids[key]: perms for key, perms in bucket["grants"].items()}}
               for i, (name, bucket) in enumerate(sorted(DECLARED["buckets"].items()))}
    buckets["bplane"] = {"aliases": ["plane-uploads"], "created": None, "objects": 0, "quotas": {}, "grants": {"GK99": []}}
    return {"nodes": ["n1"], "layout_version": 1, "roles": [["n1", DECLARED["layout"]["zone"], DECLARED["layout"]["capacity"]]],
            "buckets": buckets, "keys": keys}


def without(mapping, drop):
    return {k: v for k, v in mapping.items() if not drop(k, v)}


def test_against_declared():
    """Comment 1968 of #720: the restore checked without the live Garage, against Git and itself."""
    import copy as copying
    restored = restored_as_declared()
    results = restore.against_declared(restored, DECLARED)
    assert all(ok for _, ok, _ in results), [r for r in results if not r[1]]
    assert ("bucket ['plane-uploads']", True, "in the restore, not in the file (listed only)") in results
    assert ("key plane-uploads", True, "in the restore, not in services/garage/buckets.yaml (listed only)") in results
    # A declared bucket missing, a grant or a quota that differs, a key missing, another node's layout: failures.
    broken = {**restored, "buckets": without(restored["buckets"], lambda i, b: b["aliases"] == ["penpot-assets"])}
    assert [n for n, ok, _ in restore.against_declared(broken, DECLARED) if not ok] == ["bucket penpot-assets"]
    broken = copying.deepcopy(restored)
    pg = next(b for b in broken["buckets"].values() if b["aliases"] == ["doku-pg-backup"])
    pg["quotas"] = {"maxSize": 1, "maxObjects": None}
    pg["grants"][next(iter(pg["grants"]))] = ["owner", "read", "write"]
    assert [d for n, ok, d in restore.against_declared(broken, DECLARED) if not ok] == ["differs from the file: grants, quota"]
    broken = {**restored, "keys": without(restored["keys"], lambda i, k: k["name"] == "doku-pg-backup-read")}
    failed = [n for n, ok, _ in restore.against_declared(broken, DECLARED) if not ok]
    assert "key doku-pg-backup-read" in failed, failed
    for change in ({"nodes": ["n2"]}, {"roles": [["n1", "elsewhere", 1]]}, {"roles": []}):
        assert not all(ok for n, ok, _ in restore.against_declared({**restored, **change}, DECLARED)
                       if n in ("node identity", "layout")), change

    # The RECOVERY lines: one per kind of data, from the results; a failure shows as NOT SHOWN, never as a pass.
    reads = [("object doku-pg-backup/a", True, "1000 bytes, MD5 = ETag"), ("objects of openproject-attachments", True, "1 read"),
             ("objects of penpot-assets", True, "1 read"), ("objects verified by MD5", True, "1")]
    lines = restore.statement(results + reads, DECLARED)
    kinds = [n.split(" ", 1)[1] for n, _, _ in lines]
    assert kinds == ["object data", "object metadata", "bucket configuration", "access configuration",
                     "credentials and recovery material", "application assets", "the PostgreSQL repository and its archived WAL"]
    assert all(ok for _, ok, _ in lines) and lines[0][2].startswith("suffices: ") and lines[4][2].startswith("not this check: ")
    lines = restore.statement(restore.against_declared(broken, DECLARED) + reads[:1] + [("objects verified by MD5", False, "none")], DECLARED)
    shown = {n.split(" ", 1)[1]: (ok, d.split(":")[0]) for n, ok, d in lines}
    assert shown["object data"] == (False, "NOT SHOWN") and shown["access configuration"] == (False, "NOT SHOWN")
    assert shown["application assets"] == (False, "NOT SHOWN"), "no read of the assets buckets: not shown"


def test_compare():
    restored = {**LIVE, "buckets": dict(LIVE["buckets"]), "keys": dict(LIVE["keys"])}
    results = restore.compare(restored, LIVE, HOUR)
    assert all(ok for _, ok, _ in results) and len(results) == 2 + 1 + 2, results
    # A bucket created live after the snapshot: allowed; one older than the snapshot and missing: a failure.
    later = {**LIVE, "buckets": {**LIVE["buckets"], "b2": {"aliases": ["new"], "created": "2026-01-01T00:00:00Z", "grants": {}}}}
    assert all(ok for _, ok, _ in restore.compare(restored, later, HOUR))
    older = {**LIVE, "buckets": {**LIVE["buckets"], "b2": {"aliases": ["old"], "created": "2025-01-01T00:00:00Z", "grants": {}}}}
    assert [n for n, ok, _ in restore.compare(restored, older, HOUR) if not ok] == ["bucket ['old']"]
    # A grant, a node id or a key name that differs: a failure each.
    changed = {**restored, "buckets": {"b1": {**LIVE["buckets"]["b1"], "grants": {"k1": ["read"]}}}}
    assert [d for n, ok, d in restore.compare(changed, LIVE, HOUR) if not ok] == ["differs: grants"]
    assert not restore.compare({**restored, "nodes": ["other"]}, LIVE, HOUR)[0][1], "another node id is not the restored node"
    renamed = {**restored, "keys": {**LIVE["keys"], "k2": {"name": "x"}}}
    assert [d for n, ok, d in restore.compare(renamed, LIVE, HOUR) if not ok] == ["differs: name"]


class FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def request(self, method, bucket="", key="", query=None):
        if not key:
            rows = "".join(f"<Contents><Key>{k}</Key><Size>{len(v)}</Size><ETag>\"{e}\"</ETag></Contents>"
                           for k, (v, e) in self.objects.items())
            return 200, {}, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{rows}</ListBucketResult>'.encode()
        return 200, {}, self.objects[key][0]


def test_sample():
    body = b"x" * 1000
    good = {"a": (body, hashlib.md5(body).hexdigest()), "b": (b"y" * 10, "0" * 32 + "-2")}
    results, total, large = restore.sample(FakeS3(good), "bucket")
    assert total == 2 and large == 0 and all(ok for _, ok, _, _ in results), results
    assert "uploaded in parts" in results[1][2] and [r[3] for r in results] == [True, False], "only the whole upload is MD5-verified"
    bad = {"a": (body, hashlib.md5(b"other").hexdigest())}
    assert not restore.sample(FakeS3(bad), "bucket")[0][0][1], "an MD5 that differs from the ETag fails"
    big = {"a": (body, hashlib.md5(body).hexdigest())}
    assert restore.sample(FakeS3(big), "bucket", largest=10)[1:] == (1, 1), "an object over the limit is counted, not read"


def test_playbook_and_make():
    plays = yaml.safe_load((ROOT / "ansible/playbooks/restore-exercise-garage.yml").read_text())
    text = (ROOT / "ansible/playbooks/restore-exercise-garage.yml").read_text()
    config = next(t for t in plays[0]["tasks"][0]["block"] if t["name"].startswith("Write the configuration"))["ansible.builtin.copy"]["content"]
    binds = re.findall(r'(?:bind|public)_addr = "([^"]+)"', config)
    assert binds and all(b.startswith("127.0.0.1:") for b in binds), binds
    assert "bootstrap_peers = []" in config and "GARAGE_RPC_SECRET" not in text and "GARAGE_ADMIN_TOKEN" not in text, "throwaway secrets only"
    assert "rm -f {{ garage_restore_root }}/meta/peer_list" in text, "the copy never knows the live peer"
    assert re.search(r"garage_restore_sha256: [0-9a-f]{64}\n", text) and 'checksum: "sha256:{{ garage_restore_sha256 }}"' in text
    assert "garage_restore_version: v2.6.0" in text, "the live version (TASK-068)"
    assert "--uid=568" in text and "inventory_hostname is match('^lab-disp-0[1-4]$')" in text
    assert "'ro'" in text and "'rw' if item == 'data'" in text, "only the data clone is mounted read-write"
    removal = yaml.safe_load((ROOT / "ansible/playbooks/tasks/garage-restore-remove.yml").read_text())
    assert removal[0]["ansible.builtin.assert"]["that"] == "garage_restore_root == '/var/lib/garage-restore'"
    assert [t["name"] for t in removal].index("Unmount the clones") < [t["name"] for t in removal].index(
        "Remove the copy, the binary, the configuration and the secrets"), "never delete through a mounted clone"
    assert "rescue" in plays[0]["tasks"][0] and "always" in plays[0]["tasks"][0]
    # #720 review: the shares map no user, so root on the VM is nobody to the NAS: every read of a clone is uid 568's.
    block = plays[0]["tasks"][0]["block"]
    by_name = {task["name"]: task for task in block}
    copy = next(task for name, task in by_name.items() if name.startswith("Copy the metadata"))["ansible.builtin.shell"]
    assert "as568 cp -a {{ garage_restore_root }}/nfs/meta/." in copy and "setpriv --reuid=568 --regid=568 --clear-groups" in copy
    pick = next(task for name, task in by_name.items() if name.startswith("Take Garage's newest complete"))["ansible.builtin.shell"]
    assert "as568 python3" in pick and "pick-metadata" in pick and "ls -1" not in pick, "the newest complete one, read as 568"
    assert [n for n in by_name].index(next(n for n in by_name if n.startswith("Copy the scripts"))) < \
        [n for n in by_name].index(next(n for n in by_name if n.startswith("Take Garage's newest complete"))), "the script is there first"
    dirs = next(task for name, task in by_name.items() if name == "Create the exercise's directories")["loop"]
    passed = {d["path"].replace("{{ garage_restore_root }}", "") or "/": d["group"] for d in dirs}
    assert passed["/"] == passed["/bin"] == passed["/nfs"] == passed["/check"] == "garage-restore", "uid 568 reaches what it runs"
    check_task = by_name["Check the restored Garage against the repository's declaration and itself"]
    assert check_task.get("no_log") is True and "GARAGE_RESTORE_ADMIN_TOKEN" in check_task["environment"]

    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\ngarage-restore-exercise:", 1)[1].split("\n\n", 1)[0]
    assert recipe.lstrip().startswith('@test "$(GARAGE_RESTORE_APPROVED)" = yes'), "approval first"
    assert "trap cleanup EXIT" in recipe and "$(GARAGE_RESTORE) cleanup" in recipe and "garage_restore_stop=true" in recipe
    assert recipe.index("trap cleanup EXIT") < recipe.index("prepare"), "the cleanup is armed before anything is created"
    assert recipe.index("$(GARAGE_RESTORE) preflight") < recipe.index("trap cleanup EXIT"), \
        "leftovers are refused before the cleanup is armed: that refusal removes nothing"
    assert "POSTGRESQL_RESTORE_GARAGE=restored" in recipe and "lab-disp-0[1-4]" in recipe
    drill = makefile.split("\npostgresql-restore-drill:", 1)[1].split("\n\n", 1)[0]
    assert "$(if $(filter restored,$(POSTGRESQL_RESTORE_GARAGE)),-e drill_repository=restored -e pgbackrest_s3_address=127.0.0.1 -e pgbackrest_s3_storage_host=http://127.0.0.1:3900)" in drill
    # Comment 1968: nothing live. The drill in restored mode gets no cluster inventory (no primary, no original
    # repository); the exercise needs no Garage token unless the optional live comparison is asked for.
    assert "$(if $(filter restored,$(POSTGRESQL_RESTORE_GARAGE)),set -euo pipefail; umask 077; cluster=(),$(POSTGRESQL_INVENTORY)" in drill
    assert '"$${cluster[@]}"' in drill and 'inventory"' not in drill.split("$(POSTGRESQL_DRILL_ENV_FILTER)")[1]
    exercise = makefile.split("\ngarage-restore-exercise:", 1)[1].split("\n\n", 1)[0]
    assert "$(if $(GARAGE_RESTORE_COMPARE_LIVE),GARAGE_ADMIN_TOKEN)" in exercise and "TRUENAS_API_KEY GARAGE_ADMIN_TOKEN" not in exercise
    assert "GARAGE_RESTORE_COMPARE_LIVE='$(GARAGE_RESTORE_COMPARE_LIVE)' $(GARAGE_RESTORE) prepare" in exercise
    main_source = (ROOT / "scripts/garage-restore.py").read_text().split("def main(", 1)[1]
    assert main_source.index('os.environ.get("GARAGE_RESTORE_COMPARE_LIVE") == "yes"') < main_source.index("inventory(")
    assert "run: make garage-restore-check" in (ROOT / ".forgejo/workflows/validate.yml").read_text(), "run by the validation"
    cleanup = makefile.split("\ngarage-restore-cleanup:", 1)[1].split("\n\n", 1)[0]
    assert cleanup.lstrip().startswith('@test "$(GARAGE_RESTORE_APPROVED)" = yes')
    for target, command in (("garage-replica-hold", "hold"), ("garage-replica-release", "release")):
        recipe = makefile.split(f"\n{target}:", 1)[1].split("\n\n", 1)[0]
        assert recipe.lstrip().startswith('@test "$(GARAGE_REPLICA_APPROVED)" = yes') and f"$(GARAGE_RESTORE) {command}" in recipe, target
    source = (ROOT / "scripts/garage-restore.py").read_text()
    assert set(re.findall(r'session\.call\("([a-z_.]+)"', source)) == {
        "pool.snapshot.query", "pool.dataset.query", "pool.dataset.create", "pool.snapshot.clone", "sharing.nfs.query",
        "sharing.nfs.create", "sharing.nfs.delete", "pool.dataset.delete", "pool.snapshot.hold", "pool.snapshot.release"}, \
        "no other TrueNAS call"
    assert '"recursive": False, "force": False' in source and "pool.snapshot.delete" not in source
    # Every Garage admin call to the live node is a read; the writes (CreateKey, AllowBucketKey) are the check's, on
    # the restored node only (GARAGE_RESTORE_ADMIN_URL, 127.0.0.1).
    check = source.split("def check(", 1)[1].split("\ndef ", 1)[0]
    assert "CreateKey" in check and "read_buckets(" in check and "GARAGE_RESTORE_ADMIN_URL" in check
    reader = source.split("def read_buckets(", 1)[1].split("\ndef ", 1)[0]
    assert "admin(" not in reader and 'call("AllowBucketKey"' in reader and 'call("AddBucketAlias"' in reader, \
        "read_buckets writes only through the call check gives it: the restored node's"
    before = source.split("def read_buckets(", 1)[0]
    assert not re.search(r"CreateKey|AllowBucketKey|AddBucketAlias|Delete|Update", before), "nothing written to Garage before check"


def main():
    test_guard()
    test_prepare_and_cleanup()
    test_text()
    test_against_declared()
    test_compare()
    test_sample()
    test_hold_and_release()
    test_snapshot_put_in_place(*test_pick_metadata())
    test_read_buckets()
    test_playbook_and_make()
    print("PASS: clones of one replicated snapshot only, exported to one disposable address, leftovers refused; cleanup removes"
          " only the exercise's shares and clones, never recursively; the restore checked against the repository's"
          " declaration and itself, nothing live read (an optional live comparison apart), sampled objects by size and MD5,"
          " one RECOVERY line per kind of data; every port on 127.0.0.1 with throwaway secrets and a pinned binary; the Make"
          " targets approval-gated and always cleaning up")


if __name__ == "__main__":
    main()
