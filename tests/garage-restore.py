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
        self.datasets, self.shares, self.calls = {}, [], []

    def call(self, method, *params):
        self.calls.append((method, params))
        if method == "pool.snapshot.query":
            (filters,), options = params[0], params[1]
            assert filters[:2] == ["dataset", "in"] and options["extra"] == {"properties": ["creation"]}
            return [s for s in self.snapshots if s["dataset"] in filters[2]]
        if method == "pool.dataset.query":
            (flt,), options = params[0], params[1]
            assert flt[:2] == ["id", "^"] and options["extra"]["flat"]
            return [dict(d) for name, d in self.datasets.items() if name.startswith(flt[2])]
        if method == "pool.dataset.create":
            (data,) = params
            assert data["name"] == restore.PARENT and data["comments"] == restore.MARKER and data["quota"] == 2 * 1024 ** 3
            self.datasets[data["name"]] = {"id": data["name"], "user_properties": {"comments": {"value": data["comments"]}}}
            return {}
        if method == "pool.snapshot.clone":
            (data,) = params
            assert data["snapshot"].startswith(restore.REPLICA + "/") and data["dataset_dst"] in restore.CLONES.values(), data
            assert data["dataset_properties"] == {"readonly": "off"}
            self.datasets[data["dataset_dst"]] = {"id": data["dataset_dst"], "origin": {"value": data["snapshot"]}}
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
    result, out = quiet(restore.prepare, nas, "192.168.0.242", LIVE)
    assert result["snapshot"] == "garage-hourly-2025-12-21_07-00", "the newest hourly snapshot"
    assert result["pitr_target"] == "2025-12-21 06:15:00+00", result["pitr_target"]   # 07:00 UTC minus 45 minutes
    assert [c[1][0]["snapshot"] for c in nas.calls if c[0] == "pool.snapshot.clone"] == [
        f"{restore.REPLICA}/{c}@garage-hourly-2025-12-21_07-00" for c in restore.CHILDREN]
    assert [(s["path"], s["hosts"], s["ro"]) for s in nas.shares] == [
        ("/mnt/backup-pool/garage-restore/data", ["192.168.0.242"], False),
        ("/mnt/backup-pool/garage-restore/meta", ["192.168.0.242"], True),
        ("/mnt/backup-pool/garage-restore/metadata-snapshots", ["192.168.0.242"], True)]
    assert not [c for c in nas.calls if c[0].endswith(".delete") or "update" in c[0]], "prepare deletes and changes nothing"
    # A second run before the cleanup: refused, nothing created.
    mark = len(nas.calls)
    refused(restore.prepare, nas, "192.168.0.242", LIVE, expected="left from an earlier run")
    assert not [c for c in nas.calls[mark:] if c[0].endswith((".create", ".clone"))]
    # Only a disposable address.
    refused(restore.prepare, FakeTrueNAS(), "192.168.0.13", LIVE, expected="disposable VM")
    refused(restore.prepare, FakeTrueNAS(), "192.168.0.0/24", LIVE, expected="disposable VM")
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
    quiet(restore.prepare, nas, "192.168.0.241", LIVE)
    nas.datasets[restore.CLONES["data"]]["origin"] = {"value": "fast-pool/garage/data@x"}
    nas.datasets[f"{restore.PARENT}/someone"] = {"id": f"{restore.PARENT}/someone"}
    nas.shares.append({"id": 99, "path": f"/mnt/{restore.PARENT}/someone", "comment": "not ours"})
    code, out = quiet(restore.cleanup, nas)
    assert code == 1 and restore.CLONES["data"] in nas.datasets and restore.PARENT in nas.datasets, out
    assert f"{restore.PARENT}/someone" in nas.datasets and [s["id"] for s in nas.shares] == [99], out
    assert restore.CLONES["meta"] not in nas.datasets, "the exercise's own clones still go"
    assert "left alone" in out and f"{restore.PARENT}: kept" in out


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
    assert total == 2 and large == 0 and all(ok for _, ok, _ in results), results
    assert "uploaded in parts" in results[1][2]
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

    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\ngarage-restore-exercise:", 1)[1].split("\n\n", 1)[0]
    assert recipe.lstrip().startswith('@test "$(GARAGE_RESTORE_APPROVED)" = yes'), "approval first"
    assert "trap cleanup EXIT" in recipe and "$(GARAGE_RESTORE) cleanup" in recipe and "garage_restore_stop=true" in recipe
    assert recipe.index("trap cleanup EXIT") < recipe.index("prepare"), "the cleanup is armed before anything is created"
    assert "POSTGRESQL_RESTORE_GARAGE=restored" in recipe and "lab-disp-0[1-4]" in recipe
    drill = makefile.split("\npostgresql-restore-drill:", 1)[1].split("\n\n", 1)[0]
    assert "$(if $(filter restored,$(POSTGRESQL_RESTORE_GARAGE)),-e pgbackrest_s3_address=127.0.0.1 -e pgbackrest_s3_storage_host=http://127.0.0.1:3900)" in drill
    assert "run: make garage-restore-check" in (ROOT / ".forgejo/workflows/validate.yml").read_text(), "run by the validation"
    cleanup = makefile.split("\ngarage-restore-cleanup:", 1)[1].split("\n\n", 1)[0]
    assert cleanup.lstrip().startswith('@test "$(GARAGE_RESTORE_APPROVED)" = yes')
    source = (ROOT / "scripts/garage-restore.py").read_text()
    assert set(re.findall(r'session\.call\("([a-z_.]+)"', source)) == {
        "pool.snapshot.query", "pool.dataset.query", "pool.dataset.create", "pool.snapshot.clone", "sharing.nfs.query",
        "sharing.nfs.create", "sharing.nfs.delete", "pool.dataset.delete"}, "no other TrueNAS call"
    assert '"recursive": False, "force": False' in source and "pool.snapshot.delete" not in source
    # Every Garage admin call to the live node is a read; the writes (CreateKey, AllowBucketKey) are the check's, on
    # the restored node only (GARAGE_RESTORE_ADMIN_URL, 127.0.0.1).
    check = source.split("def check(", 1)[1].split("\ndef ", 1)[0]
    assert "CreateKey" in check and "AllowBucketKey" in check and "GARAGE_RESTORE_ADMIN_URL" in check
    assert not re.search(r"CreateKey|AllowBucketKey|Delete|Update", source.split("def check(", 1)[0]), "nothing written before check"


def main():
    test_guard()
    test_prepare_and_cleanup()
    test_compare()
    test_sample()
    test_playbook_and_make()
    print("PASS: clones of one replicated snapshot only, exported to one disposable address, leftovers refused; cleanup removes"
          " only the exercise's shares and clones, never recursively; identity, buckets, keys and grants compared, sampled"
          " objects checked by size and MD5; every port on 127.0.0.1 with throwaway secrets and a pinned binary; the Make"
          " targets approval-gated and always cleaning up")


if __name__ == "__main__":
    main()
