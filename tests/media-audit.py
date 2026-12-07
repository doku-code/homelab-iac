#!/usr/bin/env python3
"""Offline tests of scripts/media-audit.py (TASK-067) with fake Proxmox API answers and a fake SSH runner.

Covers the classification (copy, duplicate, conflict), guest references (CD-ROM, cicustom snippets, a VM template),
copies on several nodes, the checksum mode, the missing-storage case, the guards, and that the audit only reads:
GET requests, and over SSH only `pvesm path` and `sha256sum`.
"""

import importlib.util
import io
import json
import shlex
import subprocess
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("media_audit", ROOT / "scripts/media-audit.py")
ma = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ma)

GIB = 1024 ** 3
DEBIAN = "debian-13-genericcloud-amd64-20261116-2664.qcow2"
TEMPLATE = "debian-13-standard_13.6-1_amd64.tar.zst"
UBUNTU = "ubuntu-26.04.1-desktop-amd64.iso"


class FakeApi:
    """Answers the GET paths the audit uses. Any other method does not exist: the audit can only read."""

    def __init__(self, media_active=True):
        self.calls = []
        media = {"storage": "media", "type": "nfs", "content": "import,iso,vztmpl", "active": 1 if media_active else 0, "shared": 1}
        local = {"storage": "local", "type": "dir", "content": "backup,import,iso,vztmpl,snippets", "active": 1, "shared": 0}
        lvm = {"storage": "local-lvm", "type": "lvmthin", "content": "images,rootdir", "active": 1, "shared": 0}
        self.storages = {n: [local, lvm, media] for n in ("pve-management", "pve-core", "pve-lab")}
        self.media_entry = media
        # GET /storage as PVE answers it (each section of storage.cfg); Datastore.Audit lists it.
        self.index = [{"storage": "local", "type": "dir"}, {"storage": "media", "type": "nfs", "server": "192.168.0.13",
                       "export": "/mnt/backup-pool/media", "path": "/mnt/pve/media", "options": "vers=4.2,hard,timeo=600,retrans=2",
                       "content": "import,iso,vztmpl", "nodes": "pve-compute,pve-core,pve-infra,pve-lab,pve-management"}]
        self.content = {
            ("pve-management", "local"): [
                {"volid": f"local:iso/{UBUNTU}", "content": "iso", "size": 6 * GIB},
                {"volid": f"local:import/deploy-runner-{DEBIAN}", "content": "import", "size": 400_000_000},
                {"volid": "local:backup/vzdump-qemu-100.vma.zst", "content": "backup", "size": 9 * GIB},
            ],
            ("pve-core", "local"): [
                {"volid": f"local:import/{DEBIAN}", "content": "import", "size": 400_000_000},
                {"volid": f"local:vztmpl/{TEMPLATE}", "content": "vztmpl", "size": 120_000_000},
                {"volid": "local:iso/virtio-win.iso", "content": "iso", "size": 700_000_000},
                {"volid": "local:snippets/user-data.yml", "content": "snippets", "size": 900},
            ],
            ("pve-lab", "local"): [
                {"volid": f"local:import/{DEBIAN}", "content": "import", "size": 400_000_000},
                {"volid": f"local:vztmpl/{TEMPLATE}", "content": "vztmpl", "size": 119_000_000},
            ],
            ("pve-management", "media"): [
                {"volid": f"media:import/{DEBIAN}", "content": "import", "size": 400_000_000},
                {"volid": f"media:vztmpl/{TEMPLATE}", "content": "vztmpl", "size": 120_000_000},
                {"volid": f"media:iso/{UBUNTU}", "content": "iso", "size": 6 * GIB},
            ],
        }
        self.content[("pve-core", "media")] = self.content[("pve-management", "media")]
        self.content[("pve-lab", "media")] = self.content[("pve-management", "media")]
        self.guests = [
            {"type": "qemu", "node": "pve-management", "vmid": 100, "name": "mgmt-control-01"},
            {"type": "qemu", "node": "pve-core", "vmid": 701, "name": "w10-d2farmers"},
            {"type": "qemu", "node": "pve-core", "vmid": 9000, "name": "tmpl"},
            {"type": "lxc", "node": "pve-core", "vmid": 373, "name": "infra-edge-02"},
            {"type": "storage", "node": "pve-core", "storage": "local"},
        ]
        self.configs = {
            ("pve-management", "qemu", 100): {"name": "mgmt-control-01", "ide2": f"local:iso/{UBUNTU},media=cdrom,size=6G", "scsi0": "local-lvm:vm-100-disk-0,size=120G"},
            ("pve-core", "qemu", 701): {"name": "w10-d2farmers", "ide0": "local:iso/virtio-win.iso,media=cdrom", "description": "was media:iso/old.iso"},
            ("pve-core", "qemu", 9000): {"name": "tmpl", "template": 1, "cicustom": "user=local:snippets/user-data.yml"},
            ("pve-core", "lxc", 373): {"hostname": "infra-edge-02", "rootfs": "local-lvm:vm-373-disk-0,size=4G"},
        }

    def get(self, path, **params):
        self.calls.append((path, params))
        if path == "/nodes":
            return [{"node": n, "status": "online"} for n in sorted(self.storages)] + [{"node": "pve-infra", "status": "offline"}]
        if path == "/storage":
            return self.index
        if path == "/cluster/resources":
            assert params == {"type": "vm"}
            return self.guests
        parts = path.strip("/").split("/")
        if parts[0] == "nodes" and len(parts) == 3 and parts[2] == "storage":
            return self.storages[parts[1]]
        if parts[0] == "nodes" and len(parts) == 5 and parts[2] == "storage" and parts[4] == "content":
            return self.content.get((parts[1], parts[3]), [])
        if parts[0] == "nodes" and len(parts) == 5 and parts[4] == "config":
            return self.configs[(parts[1], parts[2], int(parts[3]))]
        raise AssertionError(f"unexpected GET {path}")


class FakeSsh:
    def __init__(self, sums):
        self.sums = sums  # volid -> sha256
        self.calls = []

    def __call__(self, node, argv):
        self.calls.append((node, argv))
        if argv[:2] == ["pvesm", "path"]:
            return f"/fake/{argv[2].replace(':', '/')}\n"
        if argv[:2] == ["sha256sum", "--"]:
            volid = argv[2][len("/fake/"):].replace("/", ":", 1)
            return f"{self.sums[volid]}  {argv[2]}\n"
        raise AssertionError(f"unexpected command on {node}: {argv}")


def by_volid(report, node, volid):
    return next(i for i in report["local"] if i["node"] == node and i["volid"] == volid)


def test_classification_and_references():
    api = FakeApi()
    report = ma.audit(api)
    assert report["media"] == {"pve-core": "active", "pve-lab": "active", "pve-management": "active"}
    assert report["offline_nodes"] == ["pve-infra"]
    assert by_volid(report, "pve-management", f"local:iso/{UBUNTU}")["status"] == "duplicate"
    assert by_volid(report, "pve-management", f"local:iso/{UBUNTU}")["referenced_by"] == ["pve-management/100 mgmt-control-01 [ide2]"]
    assert by_volid(report, "pve-management", f"local:import/deploy-runner-{DEBIAN}")["status"] == "copy", "another name: not matched"
    assert by_volid(report, "pve-core", f"local:import/{DEBIAN}")["status"] == "duplicate"
    lab_template = by_volid(report, "pve-lab", f"local:vztmpl/{TEMPLATE}")
    assert lab_template["status"] == "conflict" and "size" in lab_template["reason"]
    assert by_volid(report, "pve-core", "local:iso/virtio-win.iso")["status"] == "copy"
    assert by_volid(report, "pve-core", "local:iso/virtio-win.iso")["referenced_by"] == ["pve-core/701 w10-d2farmers [ide0]"]
    assert by_volid(report, "pve-core", "local:snippets/user-data.yml")["referenced_by"] == ["pve-core/9000 tmpl (template) [cicustom]"]
    assert not any(i["volid"].startswith("local:backup") for i in report["local"]), "backups are not installation media"
    assert not any(i["volid"].startswith("media:") for i in report["local"]), "the shared storage is not a local copy"
    assert report["copies_on_several_nodes"] == {f"import/{DEBIAN}": ["pve-core", "pve-lab"], f"vztmpl/{TEMPLATE}": ["pve-core", "pve-lab"]}
    media = {i["volid"]: i["referenced_by"] for i in report["media_files"]}
    assert media[f"media:import/{DEBIAN}"] == [] and "media:iso/old.iso" not in media, "a description is not a reference"
    s = report["summary"]
    assert (s["copy"], s["duplicate"], s["conflict"]) == (3, 4, 1), s
    assert s["removable_after_approval"] == [], "nothing is removable before the checksums are compared"
    assert any("--checksum" in n for n in report["notes"])
    assert all(isinstance(p, str) for p, _ in api.calls) and not hasattr(api, "post")


def test_checksum_confirms_or_refutes():
    api = FakeApi()
    good, bad = "a" * 64, "b" * 64
    sums = {f"local:iso/{UBUNTU}": good, f"media:iso/{UBUNTU}": good, f"local:import/{DEBIAN}": good, f"media:import/{DEBIAN}": bad,
            f"local:import/deploy-runner-{DEBIAN}": good, f"local:vztmpl/{TEMPLATE}": good, f"media:vztmpl/{TEMPLATE}": good,
            "local:iso/virtio-win.iso": good, "local:snippets/user-data.yml": good}
    ssh = FakeSsh(sums)
    report = ma.audit(api, checksum=True, run=ssh)
    ubuntu = by_volid(report, "pve-management", f"local:iso/{UBUNTU}")
    assert ubuntu["status"] == "duplicate" and ubuntu["checksum_verified"]
    debian = by_volid(report, "pve-core", f"local:import/{DEBIAN}")
    assert debian["status"] == "conflict" and debian["reason"] == "same name and size, another SHA-256"
    template = by_volid(report, "pve-core", f"local:vztmpl/{TEMPLATE}")
    assert template["status"] == "duplicate" and template["checksum_verified"] and not template["referenced_by"]
    # Verified duplicate and unreferenced: the only removal candidate; the referenced ISO of VM 100 is not one.
    assert report["summary"]["removable_after_approval"] == [f"pve-core local:vztmpl/{TEMPLATE}"]
    commands = {tuple(argv[:2]) for _, argv in ssh.calls}
    assert commands == {("pvesm", "path"), ("sha256sum", "--")}, commands
    assert sum(1 for _, argv in ssh.calls if argv[0] == "sha256sum" and "media" in argv[2]) == 3, "each media file is hashed once"


def test_media_unavailable():
    report = ma.audit(FakeApi(media_active=False))
    assert set(report["media"].values()) == {"inactive"}
    assert all(i["status"] == "copy" for i in report["local"]) and report["media_files"] == []
    assert any("not active and shared" in n for n in report["notes"])


def test_main_guards_and_output():
    out = io.StringIO()
    assert ma.main(["--endpoint", "https://192.168.0.14:8006/"], api=FakeApi(), out=out) == ma.EXIT_GUARD
    assert ma.main(["--storage", "local"], api=FakeApi(), out=out) == ma.EXIT_GUARD
    assert ma.main(["--storage", "x;rm"], api=FakeApi(), out=out) == ma.EXIT_GUARD
    assert out.getvalue() == ""
    assert ma.main([], api=FakeApi(), out=out) == ma.EXIT_OK
    text = out.getvalue()
    assert "Nothing was copied, moved or deleted." in text and "conflict" in text and "Offline (not audited): pve-infra" in text
    out = io.StringIO()
    assert ma.main(["--json"], api=FakeApi(), out=out) == ma.EXIT_OK
    assert json.loads(out.getvalue())["summary"]["copy"] == 3


def test_script_only_reads():
    source = (ROOT / "scripts/media-audit.py").read_text()
    assert "POST" not in source and "DELETE" not in source and "PUT" not in source and "urlopen" not in source
    # Proxmox is read through the shared GET-only client (scripts/proxmox_read.py, tests/shared-clients.py).
    assert "ProxmoxReader(" in source and 'method="GET"' in (ROOT / "scripts/proxmox_read.py").read_text()
    for verb in ("rm ", "mv ", "cp ", "rsync", "pvesm free", "pvesm alloc", "unlink", "shutil"):
        assert verb not in source, verb


def test_hostile_file_names_never_reach_a_shell():
    api = FakeApi()
    hostile = ["local:iso/x;reboot;.iso", "local:iso/a b.iso", "local:iso/$(id).iso", "local:iso/`id`.iso", "local:iso/x\nreboot.iso"]
    api.content[("pve-core", "local")] += [{"volid": v, "content": "iso", "size": 1} for v in hostile]
    # The same hostile name on media as well: a "duplicate" by name and size must not be hashed either.
    api.content[("pve-management", "media")].append({"volid": "media:iso/x;reboot;.iso", "content": "iso", "size": 1})
    sums = {v: "c" * 64 for v in [f"local:iso/{UBUNTU}", f"media:iso/{UBUNTU}", f"local:import/{DEBIAN}", f"media:import/{DEBIAN}",
                                    f"local:import/deploy-runner-{DEBIAN}", f"local:vztmpl/{TEMPLATE}", f"media:vztmpl/{TEMPLATE}",
                                    "local:iso/virtio-win.iso", "local:snippets/user-data.yml"]}
    ssh = FakeSsh(sums)
    report = ma.audit(api, checksum=True, run=ssh)
    touched = " ".join(" ".join(argv) for _, argv in ssh.calls)
    for volid in hostile:
        item = by_volid(report, "pve-core", volid)
        assert item.get("checksum_refused") and "sha256" not in item and item["status"] != "duplicate", item
        assert volid not in touched, volid
    assert by_volid(report, "pve-core", "local:iso/x;reboot;.iso")["reason"] == "unsafe file name: inspect by hand"
    # A path answered by the node that is not a plain path is refused before sha256sum.
    try:
        ma.sha256(lambda node, argv: "/var/lib/vz/template/iso/a.iso;reboot\n", "pve-core", "local:iso/a.iso")
        raise AssertionError("unsafe path accepted")
    except ma.Failure:
        pass
    try:
        ma.sha256(ssh, "pve-core", "local:iso/a b.iso")
        raise AssertionError("unsafe volid accepted")
    except ma.Failure as failure:
        assert failure.code == ma.EXIT_GUARD


def test_ssh_quotes_every_remote_argument():
    seen = []
    real = subprocess.run
    try:
        subprocess.run = lambda argv, **kw: seen.append(argv) or subprocess.CompletedProcess(argv, 0, "/x\n", "")
        ma.ssh_runner("pve-core", ["sha256sum", "--", "/var/lib/vz/template/iso/a b;reboot.iso"])
    finally:
        subprocess.run = real
    argv = seen[0]
    assert argv[:5] == ["ssh", "-o", "BatchMode=yes", "root@192.168.0.11", "--"] and len(argv) == 6, argv
    assert shlex.split(argv[5]) == ["sha256sum", "--", "/var/lib/vz/template/iso/a b;reboot.iso"], "the remote shell sees one argument"
    assert argv[5] == "sha256sum -- '/var/lib/vz/template/iso/a b;reboot.iso'"


def test_an_unreadable_guest_does_not_stop_the_audit():
    api = FakeApi()
    real_get = api.get

    def get(path, **params):
        if path == "/nodes/pve-core/qemu/701/config":
            raise urllib.error.HTTPError(path, 403, "Permission check failed", {}, None)
        return real_get(path, **params)
    api.get = get
    report = ma.audit(api)
    assert report["unreadable_guests"] == ["pve-core/qemu/701: HTTP 403"]
    assert any("not read" in n for n in report["notes"])
    assert by_volid(report, "pve-core", "local:iso/virtio-win.iso")["referenced_by"] == []
    assert by_volid(report, "pve-management", f"local:iso/{UBUNTU}")["referenced_by"], "the other guests are still read"
    sums = {v: "d" * 64 for v in [f"local:iso/{UBUNTU}", f"media:iso/{UBUNTU}", f"local:import/{DEBIAN}", f"media:import/{DEBIAN}",
                                    f"local:import/deploy-runner-{DEBIAN}", f"local:vztmpl/{TEMPLATE}", f"media:vztmpl/{TEMPLATE}",
                                    "local:iso/virtio-win.iso", "local:snippets/user-data.yml"]}
    report = ma.audit(api, checksum=True, run=FakeSsh(sums))
    assert report["summary"]["removable_after_approval"] == [], "with a guest unread, nothing is offered for removal"


DESIRED = json.loads((ROOT / "terraform/stacks/pve-media-storage/media-storage.json").read_text())


def test_definition_drift_read_only():
    api = FakeApi()
    report = ma.audit(api, desired=DESIRED)
    assert report["definition_drift"] == {}, report["definition_drift"]
    # Content, options and a missing node are each reported; nothing is written (FakeApi has only get).
    api.media_entry["content"] = "import,iso,snippets,vztmpl"
    api.index[1]["options"] = "vers=4.2,soft"
    api.storages["pve-lab"] = [s for s in api.storages["pve-lab"] if s["storage"] != "media"]
    drift = ma.audit(api, desired=DESIRED)["definition_drift"]
    assert drift["options"] == "vers=4.2,soft, wanted vers=4.2,hard,timeo=600,retrans=2", drift
    assert drift["pve-lab"] == "storage missing" and drift["pve-core"].startswith("content import,iso,snippets,vztmpl"), drift
    # An index without configuration fields (the documented minimum) only yields the per-node comparison.
    api = FakeApi()
    api.index = [{"storage": "media"}]
    assert ma.audit(api, desired=DESIRED)["definition_drift"] == {}
    # main() always compares the definition for media.
    out = io.StringIO()
    assert ma.main([], api=FakeApi(), out=out) == ma.EXIT_OK and "Definition (media-storage.json): matches" in out.getvalue()


def main():
    for name, test in sorted(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok {name}")
    print("media-audit: all checks passed")


if __name__ == "__main__":
    main()
