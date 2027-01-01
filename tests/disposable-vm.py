#!/usr/bin/env python3
"""Offline checks of the disposable-VM workflow (TASK-058, package C): the plan policy guard against fixtures, the
up/down orchestration against a fake Proxmox, fake doku-netbox, fake tofu and fake SSH, ownership refusals, exit
codes and the JSON contract under tool failures, lease confirmation before apply, the locks, the Make guards, that
no secret reaches a command line, an output or a child that does not need it (the NetBox token reaches doku-netbox
alone, as DOKU_NETBOX_TOKEN), that every doku-netbox call parses with the pinned package's own parser, and that the
lease pool of services/netbox/doku-netbox.yaml is the slot table of the script and of the OpenTofu root. Nothing is
contacted."""
import contextlib
import fcntl
import importlib.util
import io
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path

import yaml
from doku_netbox.cli import build_parser as doku_netbox_parser

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/disposable-vm"
SCRIPT = ROOT / "scripts/disposable-vm.py"
spec = importlib.util.spec_from_file_location("disposable_vm", SCRIPT)
dv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dv)

LEASE = json.loads((FIXTURES / "lease.json").read_text())
# Placeholder values standing in for what doku-secrets would inject; none may appear on a command line or an output.
PLACEHOLDERS = {"PROXMOX_VE_API_TOKEN": "tofu@pve!disp=PLACEHOLDER-VALUE-pve-0000", "NETBOX_TOKEN": "PLACEHOLDER-VALUE-netbox-1111",
                "NETBOX_READ_TOKEN": "PLACEHOLDER-VALUE-netbox-2222", "PHASE_SERVICE_SECRET": "PLACEHOLDER-VALUE-phase-3333",
                "SOME_ADMIN_PASSWORD": "PLACEHOLDER-VALUE-pw-4444", "NETBOX_SYNC_TOKEN": "PLACEHOLDER-VALUE-netbox-sync-5555",
                # What else /netbox holds (NetBox's own keys and administrator password), and a name no rule predicts.
                "NETBOX_SECRET_KEY": "PLACEHOLDER-VALUE-django-7777", "NETBOX_API_TOKEN_PEPPER": "PLACEHOLDER-VALUE-pepper-8888",
                "NETBOX_SUPERUSER_PASSWORD": "PLACEHOLDER-VALUE-admin-9999", "FOO_KEY": "PLACEHOLDER-VALUE-foo-0000"}
# The session variables any child may inherit (the review's allowlist, plus the TLS trust-store paths).
SESSION = {"PATH", "HOME", "LANG", "TERM", "TMPDIR", "SSH_AUTH_SOCK", "USER", "SSL_CERT_FILE", "SSL_CERT_DIR"}
# Exactly the other variables each child gets: what the script adds for it and the secrets granted to it.
CHILD_VARIABLES = {"tofu": {"TF_DATA_DIR", "PROXMOX_VE_ENDPOINT", "TF_IN_AUTOMATION", "PROXMOX_VE_API_TOKEN"},
                   "doku-netbox": {"DOKU_NETBOX_CONFIG", "DOKU_NETBOX_URL", "DOKU_NETBOX_TOKEN"},
                   "ansible-playbook": {"ANSIBLE_HOST_KEY_CHECKING"}, "bash": {"KNOWN_HOSTS"}, "ssh": set(), "ssh-keygen": set()}


def own_variables(env):
    """The variables of a child's environment that are not the session's."""
    return {k for k in env if k not in SESSION and not k.startswith(("LC_", "XDG_"))}
# What each child may be granted; every other child gets no secret at all.
GRANTS = {"tofu": {"PROXMOX_VE_API_TOKEN": "PROXMOX_VE_API_TOKEN"}, "doku-netbox": {"DOKU_NETBOX_TOKEN": "NETBOX_SYNC_TOKEN"}}
NETBOX_ENV = {"DOKU_NETBOX_CONFIG": str(ROOT / "services/netbox/doku-netbox.yaml"), "DOKU_NETBOX_URL": "https://netbox.doku-lab.net"}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


# ── Plan guard ──────────────────────────────────────────────────────────────────────────────────────────────────

ONLY_CREATE, ONLY_DELETE = "only ['create']", "only ['delete']"
# Each fixture with the refusal expected when it is offered as a create plan and as a destroy plan.
REASONS = {
    "reject-update.json": (ONLY_CREATE, ONLY_DELETE),
    "reject-replace.json": (ONLY_CREATE, ONLY_DELETE),
    "reject-extra-resource.json": ("other than the VM", "other than the VM"),
    "reject-wrong-node.json": (": node_name 'pve-core'", ONLY_DELETE),
    "reject-wrong-name.json": (": name 'lab-disp-03'", ONLY_DELETE),
    "reject-two-vms.json": ("exactly one", "exactly one"),
    "reject-wrong-vmid.json": (": vm_id 903", ONLY_DELETE),
    "reject-wrong-address.json": (": address '192.168.0.243'", ONLY_DELETE),
    "reject-wrong-lease.json": ("lease id not in the description", ONLY_DELETE),
    "reject-no-tag.json": ("tag 'disposable' missing", ONLY_DELETE),
    "reject-empty.json": ("exactly one", "exactly one"),
    "reject-data-write.json": ("data source", "data source"),
    "reject-delete-wrong-vmid.json": (ONLY_CREATE, ": vm_id 903"),
    "reject-delete-wrong-node.json": (ONLY_CREATE, ": node_name 'pve-core'"),
    "reject-delete-wrong-name.json": (ONLY_CREATE, ": name 'lab-disp-03'"),
    "reject-delete-no-tag.json": (ONLY_CREATE, "tag 'disposable' missing"),
    "reject-delete-wrong-lease.json": (ONLY_CREATE, "lease id not in the description"),
    "reject-delete-wrong-address.json": (ONLY_CREATE, ": address '192.168.0.243'"),
    "reject-delete-extra-resource.json": ("other than the VM", "other than the VM"),
}


def test_plan_guard():
    assert dv.plan_violations(fixture("accept-create.json"), LEASE, "create") == []
    assert dv.plan_violations(fixture("accept-delete.json"), LEASE, "delete") == []
    assert any(ONLY_DELETE in p for p in dv.plan_violations(fixture("accept-create.json"), LEASE, "delete"))
    assert any(ONLY_CREATE in p for p in dv.plan_violations(fixture("accept-delete.json"), LEASE, "create"))
    assert set(REASONS) == {p.name for p in FIXTURES.glob("reject-*.json")}, "every fixture has its expected reasons"
    for name, reasons in REASONS.items():
        for action, reason in zip(("create", "delete"), reasons):
            problems = dv.plan_violations(fixture(name), LEASE, action)
            assert any(reason in p for p in problems), (name, action, reason, problems)
    # A destroy plan is judged by `before`: the destroy fixtures differ from accept-delete only there, so each must be
    # refused for exactly the one wrong value (plus nothing about actions).
    for name in [n for n in REASONS if n.startswith("reject-delete-wrong") or n == "reject-delete-no-tag.json"]:
        problems = dv.plan_violations(fixture(name), LEASE, "delete")
        assert len(problems) == 1 and REASONS[name][1] in problems[0], (name, problems)
    # The lease decides: the same plan for another lease is refused.
    other = {**LEASE, "name": "lab-disp-03", "vmid": 903, "address": "192.168.0.243"}
    assert dv.plan_violations(fixture("accept-create.json"), other, "create")
    # A bare address in the lease and a CIDR in the plan are the same host.
    assert dv.plan_violations(fixture("accept-create.json"), {**LEASE, "address": "192.168.0.242"}, "create") == []


# A plan of the real root (terraform/stacks/disposable-vm), not hand-written: regenerate it with
# tests/fixtures/disposable-vm/make-root-plan.sh after any change to the root or its module tag.


def test_root_plan():
    plan = fixture("root-plan-create.json")
    (change,) = plan["resource_changes"]
    assert change["mode"] == "managed" and change["type"] == "proxmox_virtual_environment_vm"
    assert dv.plan_violations(plan, LEASE, "create") == [], dv.plan_violations(plan, LEASE, "create")
    assert f"lease {LEASE['lease_id']}" in change["change"]["after"]["description"]
    # The lease decides: the same plan is refused for another slot, and for another lease id.
    other = {**LEASE, "name": "lab-disp-03", "vmid": 903, "address": "192.168.0.243"}
    problems = dv.plan_violations(plan, other, "create")
    assert [p.split(": ", 1)[1].split(" ")[0] for p in problems] == ["vm_id", "name", "address"], problems
    problems = dv.plan_violations(plan, {**LEASE, "lease_id": "0000aaaa-other-lease"}, "create")
    assert len(problems) == 1 and "lease id not in the description" in problems[0], problems
    # The inventory output the orchestrator writes and checks after apply (Workflow.configure).
    hosts = plan["planned_values"]["outputs"]["ansible_inventory"]["value"]["all"]["children"]["disposable"]["hosts"]
    assert list(hosts) == [LEASE["name"]] and hosts[LEASE["name"]]["ansible_host"] == dv.host(LEASE["address"])
    assert hosts[LEASE["name"]] == {"ansible_host": "192.168.0.242", "ansible_user": "debian", "proxmox_node": "pve-lab",
                                    "ansible_python_interpreter": "/usr/bin/python3", "vm_id": LEASE["vmid"]}
    assert plan["planned_values"]["outputs"]["vm"]["sensitive"] is True


def test_machines():
    """#1107 step 3: the live-discovery machine of the real root is accepted for a live-discovery lease only, in exactly
    its shape; the standard machine keeps its own."""
    live = fixture("root-plan-live-discovery.json")
    standard = fixture("root-plan-create.json")
    live_lease = {**LEASE, "machine": "live-discovery", "size": "medium"}
    assert dv.plan_violations(live, live_lease, "create") == [], dv.plan_violations(live, live_lease, "create")
    assert dv.plan_violations(standard, LEASE, "create") == []
    # A small lease's VM has 1 GiB, a medium one's 2 GiB: the memory differs too between those.
    for plan, lease, wrong in ((live, LEASE, ("bios", "EFI disks", "disks", "memory")),
                               (standard, live_lease, ("bios", "EFI disks", "disks", "memory")),
                               (live, {**live_lease, "machine": "standard"}, ("bios", "EFI disks", "disks"))):
        problems = dv.plan_violations(plan, lease, "create")
        assert [p.split(": ", 1)[1].split(" ")[0] for p in problems] == [w.split()[0] for w in wrong], problems

    def changed(edit):
        plan = json.loads(json.dumps(live))
        edit(plan["resource_changes"][0]["change"]["after"])
        return dv.plan_violations(plan, live_lease, "create")

    edits = {
        "a fourth disk": lambda a: a["disk"].append({**a["disk"][2], "interface": "scsi3"}),
        "a bigger old disk": lambda a: a["disk"][1].update(size=9),
        "a disk on other storage": lambda a: a["disk"][2].update(datastore_id="lab-vms"),
        "two disks on one interface": lambda a: a["disk"].append(dict(a["disk"][2])),
        "a small OS disk": lambda a: a["disk"][0].update(size=8),
        "SeaBIOS": lambda a: a.update(bios="seabios"),
        "no firmware field": lambda a: a.pop("bios"),
        "enrolled keys": lambda a: a["efi_disk"][0].update(pre_enrolled_keys=True),
        "no EFI disk": lambda a: a.update(efi_disk=[]),
        "the EFI disk elsewhere": lambda a: a["efi_disk"][0].update(datastore_id="lab-vms"),
        "no disk field": lambda a: a.pop("disk"),
        "more memory": lambda a: a["memory"][0].update(dedicated=4096),
        "no memory field": lambda a: a.pop("memory"),
    }
    for name, edit in edits.items():
        assert len(changed(edit)) == 1, (name, changed(edit))
    # A delete is judged on its `before` values in the same shape.
    delete = json.loads(json.dumps(live))
    change = delete["resource_changes"][0]["change"]
    change.update(actions=["delete"], before=change["after"], after=None)
    assert dv.plan_violations(delete, live_lease, "delete") == []
    assert dv.plan_violations(delete, LEASE, "delete")
    # The lease names a machine the root renders, in a size it allows.
    for bad in ({**LEASE, "machine": "netboot"}, {**LEASE, "machine": "live-discovery", "size": "small"},
                {**LEASE, "machine": "live-discovery"}, {**LEASE, "size": "large"}, {**LEASE, "machine": "installer"}):
        try:
            dv.check_lease(bad)
            raise AssertionError(f"accepted {bad}")
        except dv.Failure as error:
            assert error.code == dv.EXIT_GUARD
    dv.check_lease(live_lease)
    # The root's own table is the policy's: the same machines, the same disks.
    main_tf = (ROOT / "terraform/stacks/disposable-vm/main.tf").read_text()
    variables = (ROOT / "terraform/stacks/disposable-vm/variables.tf").read_text()
    assert 'contains(["standard", "live-discovery", "installer", "single-stick", "storage-protection"], var.machine)' in variables
    assert set(dv.MACHINES) == {"standard", "live-discovery", "installer", "single-stick", "storage-protection"}
    assert '[{ interface = "scsi1", size = 8 }, { interface = "scsi2", size = 1 }]' in main_tf
    assert '[{ interface = "scsi1", size = 32 }, { interface = "scsi2", size = 4 }]' in main_tf
    assert 'memory     = local.stick || local.protect ? 6144 : local.installer ? 4096 : local.sizes[var.size].memory' in main_tf
    assert ('local.protect ? [{ interface = "scsi1", size = 32 }, { interface = "scsi2", size = 32 }, { interface = "scsi3", size = 4 }, '
            '{ interface = "scsi4", size = 4 }] : []') in main_tf
    assert 'uefi       = local.live || local.installer || local.protect' in main_tf
    assert 'installer  = var.machine == "installer" || local.stick' in main_tf
    # up: a live-discovery VM is planned with its machine, stored with its lease; a small one is refused before any lease.
    with world() as w:
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "small", "--machine", "live-discovery")
        assert code == dv.EXIT_GUARD and "not a shape the root renders" in result["error"], result
        assert not w.commands("doku-netbox") and not w.commands("tofu")
    with world() as w:
        w.up_plan = live
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "live-discovery")
        assert code == 0, result
        assert result["machine"] == "live-discovery"
        tfvars = json.loads((lease_dir(w) / "disposable.tfvars.json").read_text())
        assert (tfvars["machine"], tfvars["size"]) == ("live-discovery", "medium")
        stored = json.loads((lease_dir(w) / "lease.json").read_text())
        assert (stored["machine"], stored["size"]) == ("live-discovery", "medium")
    with world() as w:
        # The standard plan for a live-discovery lease is refused by the guard, so nothing is applied.
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "live-discovery")
        assert code == dv.EXIT_GUARD and "the live-discovery machine has" in result["error"] and w.applies() == [], result


def test_installer_machine():
    """#1107 step 3: the installer machine of the real root (UEFI, 4 GiB, a 32 GB target, a 4 GB kept disk) is accepted
    for an installer lease only; its memory is checked, and the node must have it free."""
    installer = fixture("root-plan-installer.json")
    lease = {**LEASE, "machine": "installer", "size": "medium"}
    assert dv.plan_violations(installer, lease, "create") == [], dv.plan_violations(installer, lease, "create")
    live = fixture("root-plan-live-discovery.json")
    for plan, other in ((installer, {**lease, "machine": "live-discovery"}), (live, lease)):
        problems = dv.plan_violations(plan, other, "create")
        assert [p.split(": ", 1)[1].split(" ")[0] for p in problems] == ["disks", "memory"], problems
    assert dv.memory_mib("installer", "medium") == 4096 and dv.memory_mib("live-discovery", "medium") == 2048
    assert dv.memory_mib("standard", "small") == 1024
    dv.check_lease(lease)
    with world() as w:
        w.proxmox.free = 4096 * 1024 ** 2  # enough for a medium VM, not for the installer's 4 GiB and the headroom
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "installer")
        assert code == dv.EXIT_GUARD and "needs" in result["error"] and not w.commands("doku-netbox"), result
    with world() as w:
        w.up_plan = installer
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "installer")
        assert code == 0, result
        stored = json.loads((lease_dir(w) / "lease.json").read_text())
        assert (stored["machine"], stored["size"]) == ("installer", "medium")


def test_single_stick_machine():
    """#1236: the single-stick machine (the installer's disks, 6 GiB) is accepted for its own lease only; the installer
    plan is refused for it on its memory alone, and the node must have 6 GiB and the headroom free."""
    stick = fixture("root-plan-single-stick.json")
    lease = {**LEASE, "machine": "single-stick", "size": "medium"}
    assert dv.plan_violations(stick, lease, "create") == [], dv.plan_violations(stick, lease, "create")
    installer = fixture("root-plan-installer.json")
    for plan, other in ((stick, {**lease, "machine": "installer"}), (installer, lease)):
        problems = dv.plan_violations(plan, other, "create")
        assert [p.split(": ", 1)[1].split(" ")[0] for p in problems] == ["memory"], problems
    assert dv.memory_mib("single-stick", "medium") == 6144
    dv.check_lease(lease)
    for bad in ({**lease, "size": "small"},):
        try:
            dv.check_lease(bad)
            raise AssertionError(f"accepted {bad}")
        except dv.Failure as error:
            assert error.code == dv.EXIT_GUARD
    with world() as w:
        w.proxmox.free = 6144 * 1024 ** 2  # 6 GiB, but not the headroom too
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "single-stick")
        assert code == dv.EXIT_GUARD and "needs" in result["error"] and not w.commands("doku-netbox"), result
    with world() as w:
        w.proxmox.free = 16 * 1024 ** 3
        w.up_plan = stick
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "single-stick")
        assert code == 0, result
        stored = json.loads((lease_dir(w) / "lease.json").read_text())
        assert (stored["machine"], stored["size"]) == ("single-stick", "medium")


def test_storage_protection_machine():
    """#1236 increment 2: the storage-protection machine (UEFI, 6 GiB, two 32 GB targets, two 4 GB kept disks) is
    accepted for its own lease only; the single-stick plan is refused for it on its disks alone, and the reverse."""
    protect = fixture("root-plan-storage-protection.json")
    lease = {**LEASE, "machine": "storage-protection", "size": "medium"}
    assert dv.plan_violations(protect, lease, "create") == [], dv.plan_violations(protect, lease, "create")
    stick = fixture("root-plan-single-stick.json")
    for plan, other in ((protect, {**lease, "machine": "single-stick"}), (stick, lease)):
        problems = dv.plan_violations(plan, other, "create")
        assert [p.split(": ", 1)[1].split(" ")[0] for p in problems] == ["disks"], problems
    assert dv.MACHINES["storage-protection"]["disks"] == {"scsi0": None, "scsi1": 32, "scsi2": 32, "scsi3": 4, "scsi4": 4}
    assert dv.memory_mib("storage-protection", "medium") == 6144
    dv.check_lease(lease)
    try:
        dv.check_lease({**lease, "size": "small"})
        raise AssertionError("accepted a small storage-protection lease")
    except dv.Failure as error:
        assert error.code == dv.EXIT_GUARD
    with world() as w:
        w.proxmox.free = 6144 * 1024 ** 2  # 6 GiB, but not the headroom too
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "storage-protection")
        assert code == dv.EXIT_GUARD and "needs" in result["error"] and not w.commands("doku-netbox"), result
    # The memory pve-lab reported on 2027-01-01 (about 9.1 GiB free, #1236 comment 5400): enough for 6 GiB and the
    # headroom, exactly 6 GiB and the headroom too.
    for free in (int(9.1 * 1024 ** 3), 6144 * 1024 ** 2 + dv.MEMORY_HEADROOM):
        with world() as w:
            w.proxmox.free, w.up_plan = free, protect
            code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "storage-protection")
            assert code == 0, (free, result)
    # The thin pool local-lvm (review of #1236 increment 2, finding 5): the machine's disks in full (16 + 32 + 32 + 4 +
    # 4 GiB and the EFI disk) and the headroom free, or refused before the lease; not read, refused too.
    assert dv.disk_bytes("storage-protection", "medium") == 89 * 1024 ** 3
    assert dv.disk_bytes("standard", "small") == 8 * 1024 ** 3
    need = dv.disk_bytes("storage-protection", "medium") + dv.DISK_HEADROOM
    for free, words in ((need - 1, "local-lvm on pve-lab has 97.0 GiB free, needs 97.0 GiB"),
                        (None, "the free space of local-lvm on pve-lab was not read"),
                        ("97", "the free space of local-lvm on pve-lab was not read"),
                        (True, "the free space of local-lvm on pve-lab was not read")):
        with world() as w:
            w.proxmox.free, w.proxmox.pool_free = 16 * 1024 ** 3, free
            code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "storage-protection")
            assert code == dv.EXIT_GUARD and words in result["error"] and not w.commands("doku-netbox"), (free, result)
    with world() as w:
        w.proxmox.free, w.proxmox.pool_free = 16 * 1024 ** 3, need
        w.up_plan = protect
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "storage-protection")
        assert code == 0 and result["checks"]["preflight"]["free_disk"] is True, result
    with world() as w:
        w.proxmox.free = 16 * 1024 ** 3
        w.up_plan = protect
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "medium", "--machine", "storage-protection")
        assert code == 0, result
        stored = json.loads((lease_dir(w) / "lease.json").read_text())
        assert (stored["machine"], stored["size"]) == ("storage-protection", "medium")


def test_lease_validation():
    dv.check_lease(LEASE)
    for bad in ({**LEASE, "name": "lab-disp-05"}, {**LEASE, "vmid": 903}, {**LEASE, "address": "192.168.0.50/24"},
                {**LEASE, "lease_id": "x"}, {k: v for k, v in LEASE.items() if k != "lease_id"}, {**LEASE, "name": "k3s-server-01"},
                {**LEASE, "name": "lab-disp-02\n"}, {**LEASE, "name": ["lab-disp-02"]}, [LEASE], "lab-disp-02"):
        try:
            dv.check_lease(bad)
        except dv.Failure as failure:
            assert failure.code == dv.EXIT_GUARD
        else:
            raise AssertionError(f"lease accepted: {bad}")
    assert dv.SLOTS == {"lab-disp-01": (901, "192.168.0.241"), "lab-disp-02": (902, "192.168.0.242"),
                        "lab-disp-03": (903, "192.168.0.243"), "lab-disp-04": (904, "192.168.0.244")}


def test_cloud_init_status():
    # What the guest answers to `cloud-init status --wait --long`, and whether it counts as finished.
    degraded = ("status: done\nextended_status: degraded done\nerrors: []\nrecoverable_errors:\nDEPRECATED:\n"
                "\t- 'user' of type string is deprecated in 22.2\n")
    assert dv.cloud_init_done(0, "status: done\nextended_status: done\nerrors: []\n")
    assert dv.cloud_init_done(2, degraded)                        # a deprecation warning only (Proxmox's user data)
    assert not dv.cloud_init_done(2, degraded.replace("errors: []", "errors:\n\t- module failed", 1))
    assert not dv.cloud_init_done(2, "status: done\n")           # exit 2 without an empty error list
    assert not dv.cloud_init_done(1, "status: error\nerrors: []\n")
    assert not dv.cloud_init_done(0, "status: running\nerrors: []\n")
    assert not dv.cloud_init_done(124, "")                        # timeout
    assert not dv.cloud_init_done(0, "extended_status: done\ndetail: status: done\n")
    # cloud-init 25.1.4 with --wait: one dot per poll, then the status on the same line (seen live, 2026-12-05).
    assert dv.cloud_init_done(2, "......." + degraded) and dv.cloud_init_done(0, "..status: done\nerrors: []\n")
    assert not dv.cloud_init_done(0, "..status: running\nerrors: []\n")
    assert not dv.cloud_init_done(2, "...status: done\nerrors:\n\t- module failed\n")
    assert not dv.cloud_init_done(0, "extended_status: done\n..status: done\n")  # dots only before the first line


def test_child_environment():
    saved = dict(os.environ)
    try:
        os.environ.clear()
        os.environ.update(PLACEHOLDERS, PATH="/usr/bin", HOME="/home/x", SSH_AUTH_SOCK="/run/agent", LANG="C.UTF-8", LC_ALL="C.UTF-8",
                          XDG_RUNTIME_DIR="/run/user/1", EDITOR="vi", NETBOX_URL="https://elsewhere", PYTHONPATH="/x")
        session = {"PATH", "HOME", "SSH_AUTH_SOCK", "LANG", "LC_ALL", "XDG_RUNTIME_DIR"}
        assert set(dv.child_env()) == session, "the session only: no store value under any name, nothing else either"
        assert set(dv.child_env({"KNOWN_HOSTS": "/k"})) == session | {"KNOWN_HOSTS"}
        assert (dv.TOFU_SECRETS, dv.NETBOX_SECRETS) == (GRANTS["tofu"], GRANTS["doku-netbox"])
        # doku-netbox: the store's NETBOX_SYNC_TOKEN under the one name it reads, its configuration and address.
        netbox = dv.child_env(NETBOX_ENV, dv.NETBOX_SECRETS)
        assert set(netbox) == session | CHILD_VARIABLES["doku-netbox"], set(netbox)
        assert netbox["DOKU_NETBOX_TOKEN"] == PLACEHOLDERS["NETBOX_SYNC_TOKEN"] and {k: netbox[k] for k in NETBOX_ENV} == NETBOX_ENV
        # OpenTofu: the Proxmox token, never the NetBox token under either name.
        tofu = dv.child_env({"TF_DATA_DIR": "/d", "PROXMOX_VE_ENDPOINT": "https://e", "TF_IN_AUTOMATION": "1"}, dv.TOFU_SECRETS)
        assert set(tofu) == session | CHILD_VARIABLES["tofu"] and tofu["PROXMOX_VE_API_TOKEN"] == PLACEHOLDERS["PROXMOX_VE_API_TOKEN"]
        # A DOKU_NETBOX_TOKEN already in this environment reaches nobody; without NETBOX_SYNC_TOKEN none is made up.
        os.environ["DOKU_NETBOX_TOKEN"] = "PLACEHOLDER-VALUE-stray-6666"
        del os.environ["NETBOX_SYNC_TOKEN"]
        assert "DOKU_NETBOX_TOKEN" not in dv.child_env(secrets=dv.NETBOX_SECRETS) and "DOKU_NETBOX_TOKEN" not in dv.child_env()
        for name in ("DOKU_NETBOX_TOKEN", "NETBOX_SECRET_KEY", "NETBOX_API_TOKEN_PEPPER"):
            try:
                dv.child_env({name: "x"})
            except ValueError:
                pass
            else:
                raise AssertionError(f"a secret ({name}) passed through `extra`")
    finally:
        os.environ.clear()
        os.environ.update(saved)


# ── Fake world ──────────────────────────────────────────────────────────────────────────────────────────────────


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeProxmox:
    def __init__(self):
        self.online = True
        self.free = 8 * 1024 ** 3
        self.pool_free = 500 * 1024 ** 3  # the thin pool local-lvm
        self.images = ["media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2", "media:import/haos_ova-18.4.qcow2"]
        # A copy left on node-local storage: never used, even when media is unusable.
        self.local_images = ["local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"]
        self.media = {"storage": "media", "type": "nfs", "content": "import,iso,snippets,vztmpl", "active": 1, "shared": 1}
        self.vm = {}  # vmid -> {"node", "config", "status"}
        self.other_vmids = [100, 201]
        self.volumes = []
        self.fail = {}  # method name -> exception to raise

    def _maybe_fail(self, method):
        if method in self.fail:
            raise self.fail[method]

    def nodes(self):
        self._maybe_fail("nodes")
        return [{"node": "pve-lab", "status": "online" if self.online else "offline"}, {"node": "pve-core", "status": "online"}]

    def node_status(self, node):
        return {"memory": {"free": self.free, "total": 32 * 1024 ** 3}}

    def vms(self):
        return [{"vmid": v, "node": "pve-core"} for v in self.other_vmids] + [{"vmid": k, "node": v["node"]} for k, v in self.vm.items()]

    def vm_config(self, node, vmid):
        return self.vm[vmid]["config"]

    def vm_status(self, node, vmid):
        self._maybe_fail("vm_status")
        return {"status": self.vm[vmid]["status"]}

    def agent_interfaces(self, node, vmid):
        return [{"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1"}]},
                {"name": "eth0", "ip-addresses": [{"ip-address": dv.SLOTS[self.vm[vmid]["config"]["name"]][1]}]}]

    def storages(self, node):
        return [{"storage": "local", "content": "import,iso", "active": 1, "shared": 0},
                {"storage": "local-lvm", "content": "images,rootdir", "active": 1, "shared": 0, "avail": self.pool_free}] + ([self.media] if self.media else [])

    def storage_content(self, node, storage, content=None):
        if storage == "media":
            return [{"volid": v} for v in self.images]
        if storage == "local":
            return [{"volid": v} for v in self.local_images]
        return [{"volid": v} for v in self.volumes]


class FakeMetrics:
    def __init__(self):
        self.series = set()

    def query(self, expression):
        name = expression.split('instance="')[1].split('"')[0]
        return [{"metric": {"instance": name}, "value": [0, "0.1"]}] if name in self.series else []


class Calls(list):
    """The command lines a World ran, and beside them the environment each child would have had."""

    def __init__(self):
        super().__init__()
        self.environments = []

    def clear(self):
        super().clear()
        self.environments.clear()


class World:
    """doku-netbox, tofu, ssh and Ansible as one consistent fake; records every command line, its added environment
    and whether it was given the secrets."""

    def __init__(self, base):
        self.base = base
        self.proxmox = FakeProxmox()
        self.metrics = FakeMetrics()
        self.clock = Clock()
        self.calls = Calls()
        self.leases = {}  # name -> lease held in NetBox
        self.acquire_codes = []  # exit codes of the next acquires, then 0
        self.acquire_output = None
        self.show_code = None  # exit code of a failing `lease show`
        self.now_iso = "2026-12-04T12:00:00Z"  # NetBox's clock; the fixture lease expires 2026-12-05T12:00:00Z
        self.lease = dict(LEASE)
        self.up_plan = fixture("accept-create.json")
        self.down_plan = fixture("accept-delete.json")
        self.hooks = {}  # "allocation-check" | "init" | "apply" -> callable
        self.metrics_appear = True
        self.cloud_init = (0, "status: done\nextended_status: done\nerrors: []\n")
        self.cloud_init_calls = []  # for each cloud-init wait: how many Ansible runs came before it
        self.state = []
        self.ansible_code = 0
        self.keygen_code = 0
        self.show_output = None
        self.inventory = None
        self.key = base / "id_ed25519.pub"
        self.key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixtureFixtureFixtureFixtureFixture fixture@offline\n")
        (base / "known_hosts").write_text("")

    def deps(self):
        return dv.Deps(self, self.proxmox, self.metrics, self.base / "state", self.base / "known_hosts", doku_netbox="doku-netbox",
                       tofu="tofu", ansible="ansible-playbook", sleep=self.clock.sleep, clock=self.clock)

    def commands(self, program):
        return [argv for argv, _, _ in self.calls if argv[0] == program]

    def applies(self):
        return [a[-1].rsplit("/", 1)[-1] for a in self.commands("tofu") if a[2] == "apply"]

    def run(self, argv, env=None, capture=False, secrets=None):
        argv = [str(a) for a in argv]
        self.calls.append((argv, dict(env or {}), secrets))
        self.calls.environments.append(dv.child_env(env, secrets))  # what the real Runner would give this child
        program = argv[0]
        if program == "doku-netbox":
            return self.netbox(argv[1:])
        if program == "tofu":
            return self.tofu(argv[2:], env)
        if program == "bash" and argv[1].endswith("pin-guest-hostkey.sh"):
            return 0, ""
        if program == "ansible-playbook":
            if self.ansible_code == 0 and self.metrics_appear:
                self.metrics.series.add(self.lease["name"])
            return self.ansible_code, ""
        if program == "ssh":
            command = argv[-1]
            if command == "hostname":
                return 0, self.lease["name"] + "\n"
            if "cloud-init" in command:
                assert command == "timeout 600 cloud-init status --wait --long", command
                self.cloud_init_calls.append(len([c for c in self.calls if c[0][0] == "ansible-playbook"]))
                return self.cloud_init
            if command.startswith("systemctl is-active"):
                return 0, "active\n" * len(dv.SERVICES)
        if program == "ssh-keygen":
            return self.keygen_code, ""
        raise AssertionError(f"unexpected command {argv}")

    def netbox(self, args):
        # Every call must be one the pinned doku-netbox accepts (exit 2 otherwise, as argparse would).
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                parsed = doku_netbox_parser().parse_args(args)
            except SystemExit:
                raise AssertionError(f"doku-netbox would refuse {args}") from None
        if args[:2] == ["lease", "acquire"]:
            if self.acquire_codes:
                return self.acquire_codes.pop(0), ""
            if self.acquire_output is not None:
                return 0, self.acquire_output
            self.leases[self.lease["name"]] = {**self.lease, "state": "leased"}
            return 0, json.dumps(self.lease)
        if args[:2] == ["lease", "release"]:
            name, lease_id = args[2], args[args.index("--lease-id") + 1]
            if self.leases.get(name, {}).get("lease_id") != lease_id:
                return 3, ""  # not our lease (any more)
            del self.leases[name]
            return 0, ""
        if args[:2] == ["lease", "show"]:
            if self.show_code is not None:
                return self.show_code, ""
            entry = self.leases.get(args[2])
            return 0, json.dumps(self.with_state(entry) if entry else {"name": args[2], "state": "free", "lease_id": None})
        if args[:2] == ["lease", "list"]:
            return 0, json.dumps([self.with_state(e) for e in self.leases.values()])
        if args[0] == "allocation-check":
            assert parsed.cluster == "doku-lab" and Path(parsed.plan_json).is_file() and not parsed.optional
            self.hooks.get("allocation-check", lambda: None)()
            return 0, ""
        raise AssertionError(args)

    def with_state(self, entry):
        # As doku-netbox (since 0.2.0): a lease past its expiry reports "expired" with the same lease id.
        return {**entry, "state": "expired" if entry["expires"] < self.now_iso else "leased"}

    def tofu(self, args, env):
        assert env["TF_DATA_DIR"].startswith(str(self.base / "state" / self.lease["name"]))
        verb = args[0]
        self.hooks.get(verb, lambda: None)()
        if verb == "init":
            assert args[-1] == f"-backend-config=path={self.base / 'state' / self.lease['name'] / 'terraform.tfstate'}"
            return 0, ""
        if verb == "plan":
            out = Path(next(a for a in args if a.startswith("-out="))[5:])
            out.write_text(("destroy" if "-destroy" in args else "create") + " plan bytes")
            return 0, ""
        if verb == "show":
            if self.show_output is not None:
                return 0, self.show_output
            return 0, json.dumps(self.down_plan if args[-1].endswith("down.tfplan") else self.up_plan)
        if verb == "apply":
            vmid = self.lease["vmid"]
            if args[-1].endswith("up.tfplan"):
                after = self.up_plan["resource_changes"][0]["change"]["after"]
                self.proxmox.vm[vmid] = {"node": "pve-lab", "status": "running", "config": {
                    "name": self.lease["name"], "tags": "disposable;terraform", "description": after["description"]}}
                self.proxmox.volumes.append(f"local-lvm:vm-{vmid}-disk-0")
                self.state = ["module.vm.proxmox_virtual_environment_vm.this"]
            else:
                self.proxmox.vm.pop(vmid, None)
                self.proxmox.volumes = [v for v in self.proxmox.volumes if f"vm-{vmid}-" not in v]
                self.metrics.series.discard(self.lease["name"])
                self.state = []
            return 0, ""
        if verb == "output":
            if self.inventory is not None:
                return 0, self.inventory
            ip = dv.host(self.lease["address"])
            return 0, json.dumps({"all": {"children": {"disposable": {"hosts": {self.lease["name"]: {
                "ansible_host": ip, "ansible_user": "debian", "proxmox_node": "pve-lab", "vm_id": self.lease["vmid"]}}}}}})
        if verb == "state":
            return 0, "\n".join(self.state) + ("\n" if self.state else "")
        raise AssertionError(args)


@contextlib.contextmanager
def world():
    with tempfile.TemporaryDirectory() as tmp:
        yield World(Path(tmp))


def run(w, *argv):
    """main() against the fake world with placeholder secrets in the environment; returns (exit code, JSON result)."""
    out, err = io.StringIO(), io.StringIO()
    args = ["--state-dir", str(w.base / "state"), "--known-hosts", str(w.base / "known_hosts"), "--lock-timeout", "0", *argv]
    if argv[0] == "up":
        args += ["--ssh-public-key-file", str(w.key)]
    saved = {k: os.environ.get(k) for k in PLACEHOLDERS}
    os.environ.update(PLACEHOLDERS)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dv.main(args, deps=w.deps())
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    for value in PLACEHOLDERS.values():
        assert value not in out.getvalue() and value not in err.getvalue(), "a secret reached an output"
    assert "Traceback" not in err.getvalue(), err.getvalue()
    result = json.loads(out.getvalue())  # stdout is exactly one JSON document
    assert result["exit_code"] == code and result["status"] == ("ok" if code == 0 else "failed")
    return code, result


def assert_secrets_contained(w):
    """No secret on a command line or in an added environment; OpenTofu is granted the Proxmox token, doku-netbox the
    NetBox token (with its configuration and address), every other child nothing."""
    assert w.calls and len(w.calls) == len(w.calls.environments)
    for (argv, _, _), environment in zip(w.calls, w.calls.environments):
        assert own_variables(environment) == CHILD_VARIABLES[argv[0]], (argv[0], sorted(own_variables(environment)))
        assert not set(PLACEHOLDERS) - set(GRANTS.get(argv[0], {}).values()) & set(environment)
    for argv, env, secrets in w.calls:
        text = " ".join(argv) + " " + " ".join(f"{k}={v}" for k, v in env.items())
        assert "PLACEHOLDER-VALUE" not in text, f"a secret on the command line of {argv[0]}"
        assert (secrets or None) == GRANTS.get(argv[0]), f"{argv[0]} secrets={secrets}"
        if argv[0] == "doku-netbox":
            assert env == NETBOX_ENV, env


def lease_dir(w, name="lab-disp-02"):
    return w.base / "state" / name


# ── Up and down ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_up_and_down():
    with world() as w:
        code, result = run(w, "up", "--owner", "fixture-owner", "--size", "small", "--ttl", "24h")
        assert code == 0, result
        # cloud-init is awaited once before Ansible (the ordering gate) and checked again after it (verification).
        assert w.cloud_init_calls == [0, 1], w.cloud_init_calls
        assert {"name", "vmid", "node", "address", "lease", "owner", "expires", "plan_sha256", "checks", "status", "exit_code"} <= set(result)
        assert (result["name"], result["vmid"], result["node"], result["lease"]) == ("lab-disp-02", 902, "pve-lab", LEASE["lease_id"])
        assert len(result["plan_sha256"]) == 64
        assert set(result["checks"]["verification"]) == {"vm_running", "guest_agent_address", "ssh_hostname", "cloud_init_done",
                                                         "services_active", "metrics_node_load1", "netbox_active"}
        assert all(result["checks"]["verification"].values())
        d = lease_dir(w)
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
        for f in ("lease.json", "disposable.tfvars.json", "up.plan.json", "up.sha256", "inventory.json"):
            assert stat.S_IMODE((d / f).stat().st_mode) == 0o600, f
        assert (d / "up.sha256").read_text().split()[0] == result["plan_sha256"]
        tfvars = json.loads((d / "disposable.tfvars.json").read_text())
        assert set(tfvars) == {"name", "vmid", "address", "node", "size", "machine", "lease_id", "image_id", "ssh_public_key"}
        assert tfvars["machine"] == "standard" and json.loads((d / "lease.json").read_text())["machine"] == "standard"
        assert tfvars["node"] == "pve-lab" and tfvars["image_id"].startswith("media:import/debian-13-genericcloud-amd64")
        tofu = w.commands("tofu")
        assert [a[2] for a in tofu] == ["init", "plan", "show", "apply", "output"]
        assert tofu[3][3:] == ["-input=false", str(d / "up.tfplan")], "apply exactly the guarded plan file"
        order = [" ".join(a[:3]) if a[0] == "doku-netbox" else a[0] + (" " + a[2] if a[0] == "tofu" else "") for a, _, _ in w.calls]
        assert order.index("doku-netbox lease acquire") < order.index("tofu init") < order.index("doku-netbox allocation-check --cluster")
        assert order.index("doku-netbox allocation-check --cluster") < order.index("doku-netbox lease show") < order.index("tofu apply")
        ansible = w.commands("ansible-playbook")[0]
        assert ansible[ansible.index("-i") + 1] == str(d / "inventory.json") and ansible[3].endswith("configure-disposable-vm.yml")
        assert next(e for a, e, _ in w.calls if a[0] == "ansible-playbook")["ANSIBLE_HOST_KEY_CHECKING"] == "True"
        assert w.commands("bash")[0][2:] == ["192.168.0.16", "902", "192.168.0.242"]
        ssh = w.commands("ssh")[0]
        assert "StrictHostKeyChecking=yes" in ssh and ssh[-2] == "debian@192.168.0.242"
        assert w.leases["lab-disp-02"]["state"] == "leased"

        code, listing = run(w, "list")
        assert code == 0 and listing["leases"][0]["name"] == "lab-disp-02" and listing["local"][0]["lease_id"] == LEASE["lease_id"]
        assert listing["orphans"] == {"directories_without_lease": [], "leases_without_directory": []}, listing["orphans"]
        # #816: a directory whose lease NetBox no longer holds, and a lease with no directory here, are named.
        held = w.leases.pop("lab-disp-02")
        w.leases["lab-disp-04"] = dict(held, name="lab-disp-04", lease_id="5f0c1e2a-8d3b-4e7a-9c61-0000000000bb")
        code, listing = run(w, "list")
        assert code == 0 and listing["orphans"] == {"directories_without_lease": ["lab-disp-02"], "leases_without_directory": ["lab-disp-04"]}, listing
        w.leases.pop("lab-disp-04")
        w.leases["lab-disp-02"] = held

        w.calls.clear()
        code, result = run(w, "down", "--name", "lab-disp-02", "--owner", "fixture-owner")
        assert code == 0, result
        assert {"name", "vmid", "node", "lease", "plan_sha256", "checks", "archived", "status", "exit_code"} <= set(result)
        assert set(result["checks"]) == {"known_hosts_cleaned", "state_empty", "vmid_absent", "volumes_absent", "slot_reserved", "series_stale"}
        assert all(result["checks"].values())
        order = [" ".join(a[:3]) if a[0] == "doku-netbox" else a[0] + (" " + a[2] if a[0] == "tofu" else "") for a, _, _ in w.calls]
        assert order.index("tofu show") < order.index("doku-netbox lease show") < order.index("tofu apply"), "lease confirmed before the destroy"
        down = [a for a in w.commands("tofu") if a[2] in ("plan", "apply")]
        assert "-destroy" in down[0] and down[1][-1].endswith("down.tfplan")
        assert w.commands("ssh-keygen")[0][:3] == ["ssh-keygen", "-R", "192.168.0.242"]
        assert "lab-disp-02" not in w.leases and 902 not in w.proxmox.vm
        assert not d.exists() and (Path(result["archived"]) / "lease.json").is_file()
        assert w.clock.now >= 1000 + 2 * dv.SCRAPE_INTERVAL, "two scrape intervals before the staleness check"
        assert_secrets_contained(w)

    # `lease show` failing (exit 2 is a configuration or usage error since doku-netbox 0.2.0): no fallback, nothing
    # applied, the lease released; on down, the VM stays.
    for show_code, code in ((2, dv.EXIT_ERROR), (1, dv.EXIT_ERROR), (3, dv.EXIT_CONFLICT)):
        with world() as w:
            w.show_code = show_code
            got, result = run(w, "up", "--owner", "fixture-owner")
            assert got == code and not w.applies() and f"lease show failed with exit code {show_code}" in result["error"], result
            assert ["doku-netbox", "lease", "list"] not in w.commands("doku-netbox") and not w.leases
        with world() as w:
            assert run(w, "up", "--owner", "fixture-owner")[0] == 0
            w.show_code = show_code
            got, result = run(w, "down", "--name", "lab-disp-02")
            assert got == code and w.applies() == ["up.tfplan"] and 902 in w.proxmox.vm, result

    # A lease created before TASK-067 stored image_id local:import/…: down still plans and applies its destroy.
    with world() as w:
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        tfvars_file = lease_dir(w) / "disposable.tfvars.json"
        old = {**json.loads(tfvars_file.read_text()), "image_id": "local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"}
        tfvars_file.write_text(json.dumps(old))
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 0, result
        assert w.applies() == ["up.tfplan", "down.tfplan"] and 902 not in w.proxmox.vm and not w.leases
        assert any("disposable.tfvars.json" in " ".join(c) for c in w.commands("tofu")), "down plans with the stored tfvars"

    # A lease past its expiry is still ours (same lease id): down removes the VM.
    with world() as w:
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        w.now_iso = "2026-12-06T00:00:00Z"
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 0, result
        assert w.applies() == ["up.tfplan", "down.tfplan"] and 902 not in w.proxmox.vm and not w.leases


def test_up_refusals_and_failures():
    # Preflight refusals: nothing claimed, nothing planned.
    for setup, code in ((lambda w: setattr(w.proxmox, "online", False), 2), (lambda w: setattr(w.proxmox, "free", 1024 ** 3), 2),
                        (lambda w: setattr(w.proxmox, "images", []), 2),
                        # media unusable on pve-lab: refused, although local:import holds a matching image (no fallback)
                        (lambda w: setattr(w.proxmox, "media", None), 2),
                        (lambda w: w.proxmox.media.update(active=0), 2),
                        (lambda w: w.proxmox.media.update(shared=0), 2),
                        (lambda w: w.proxmox.media.update(content="iso,vztmpl"), 2),
                        (lambda w: w.proxmox.other_vmids.extend([901, 902, 903, 904]), 3),
                        (lambda w: w.proxmox.fail.update(nodes=urllib.error.URLError("unreachable")), 1)):
        with world() as w:
            setup(w)
            got, result = run(w, "up", "--owner", "fixture-owner")
            assert got == code, result
            assert not w.commands("doku-netbox") and not w.commands("tofu") and "teardown" not in result

    # Input refusals.
    with world() as w:
        for args in (["--owner", "bad owner"], ["--owner", "x\ny"], ["--owner", "x", "--ttl", "forever"], ["--owner", "x", "--ttl", "8d"],
                     ["--owner", "x", "--ttl", "169h"],
                     ["--owner", "x", "--image-id", "local:import/other.qcow2"],
                     ["--owner", "x", "--image-id", "local:import/debian-13-genericcloud-amd64-20261116-2664.qcow2"]):
            assert run(w, "up", *args)[0] == 2
        w.key.write_text("not a key\n")
        assert run(w, "up", "--owner", "x")[0] == 2
        assert not w.calls
    # Only Ed25519, as the root accepts: any other key type, or two lines, is refused before the lease is acquired.
    for key in ("ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQFixture fixture@offline",
                "ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYFixture fixture@offline",
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixture a\nssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixture b"):
        with world() as w:
            w.key.write_text(key + "\n")
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 2 and "Ed25519" in result["error"], result
            assert not w.commands("doku-netbox") and not w.commands("tofu") and not w.leases and not w.calls

    # doku-netbox exit 3 (slot taken meanwhile) is retried; three conflicts are exit 3; exit 1 is not retried.
    with world() as w:
        w.acquire_codes = [3]
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        assert len([a for a in w.commands("doku-netbox") if a[2] == "acquire"]) == 2
    with world() as w:
        w.acquire_codes = [3, 3, 3]
        assert run(w, "up", "--owner", "fixture-owner")[0] == 3 and not w.commands("tofu")
        assert len(w.commands("doku-netbox")) == dv.ACQUIRE_ATTEMPTS
    with world() as w:
        w.acquire_codes = [1]
        assert run(w, "up", "--owner", "fixture-owner")[0] == 1 and len(w.commands("doku-netbox")) == 1

    # Unreadable acquire output: exit 1, JSON, and the operator is told a lease may be left.
    with world() as w:
        w.acquire_output = "Traceback (most recent call last): ..."
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 1 and result["teardown"]["status"] == "manual" and not w.commands("tofu")

    # The slot's VMID appeared, or an orphan volume of it exists: conflict, the lease goes back.
    for race in (lambda w: w.proxmox.other_vmids.append(902), lambda w: w.proxmox.volumes.append("local-lvm:vm-902-disk-0")):
        with world() as w:
            real = w.netbox

            def racing(args, real=real, w=w, race=race):
                if args[:2] == ["lease", "acquire"]:
                    race(w)
                return real(args)
            w.netbox = racing
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 3 and "lab-disp-02" not in w.leases and result["teardown"]["released"], result
            assert not w.commands("tofu") and not lease_dir(w).exists()

    # A lease that fails validation: never released, never used for a path; left for manual release, by name.
    for bad in ({**LEASE, "vmid": 950}, {**LEASE, "name": "../../etc"}, {**LEASE, "name": "lab-disp-05"}, {**LEASE, "lease_id": "x"}):
        with world() as w:
            w.acquire_output = json.dumps(bad)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 2, result
            assert result["teardown"] == {"status": "manual", "reason": "lease left for manual release", "name": bad["name"],
                                          "lease_id": bad["lease_id"]}
            assert not [a for a in w.commands("doku-netbox") if a[1] == "release"] and not w.commands("tofu")
            assert sorted(p.name for p in (w.base / "state").iterdir()) == [".lock"], "nothing created beside the claim lock"

    # An unarchived directory of the same slot: conflict, the new lease goes back, the old directory stays as it was.
    with world() as w:
        lease_dir(w).mkdir(parents=True)
        (lease_dir(w) / "lease.json").write_text(json.dumps({**LEASE, "lease_id": "older-lease-0000"}))
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 3 and not w.leases and result["teardown"]["archived"] is None
        assert json.loads((lease_dir(w) / "lease.json").read_text())["lease_id"] == "older-lease-0000"

    # Every create-side reject fixture stops the run before apply, releases the lease and archives the directory.
    for name in sorted(REASONS):
        with world() as w:
            w.up_plan = fixture(name)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 2 and "plan refused" in result["error"] and REASONS[name][0] in result["error"], (name, result)
            assert not w.applies() and not any(a[1] == "allocation-check" for a in w.commands("doku-netbox")), name
            assert not w.leases and not lease_dir(w).exists() and result["teardown"]["status"] == "ok"

    # Unparseable `tofu show`: exit 1 with JSON, lease released, nothing applied.
    with world() as w:
        w.show_output = "not json"
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 1 and "JSONDecodeError" in result["error"] and not w.applies() and not w.leases

    # The plan file changes after the guard: not applied.
    with world() as w:
        w.hooks["allocation-check"] = lambda: (lease_dir(w) / "up.tfplan").write_text("swapped")
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 2 and "changed after the guard" in result["error"] and not w.applies() and not w.leases

    # The lease was overwritten by another acquire before the apply: exit 3, nothing applied, our lease not released.
    with world() as w:
        w.hooks["allocation-check"] = lambda: w.leases["lab-disp-02"].update(lease_id="stolen-lease-0000")
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 3 and "does not hold" in result["error"] and not w.applies(), result
        assert result["teardown"]["status"] == "failed" and w.leases["lab-disp-02"]["lease_id"] == "stolen-lease-0000"

    # The lease expired between the guard and the apply: a create needs state "leased", so nothing is applied (exit 3);
    # the expired lease is still ours and goes back.
    with world() as w:
        w.hooks["allocation-check"] = lambda: setattr(w, "now_iso", "2026-12-06T00:00:00Z")
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 3 and "state 'expired'" in result["error"] and not w.applies(), result
        assert result["teardown"]["status"] == "ok" and not w.leases

    # Tool failures after the apply (Proxmox API error, malformed inventory): exit 1 with JSON, torn down.
    for setup in (lambda w: w.proxmox.fail.update(vm_status=urllib.error.HTTPError("u", 500, "Internal", {}, None)),
                  lambda w: setattr(w, "inventory", json.dumps({"all": {"children": {}}}))):
        with world() as w:
            setup(w)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 1 and result["teardown"]["status"] == "ok", result
            assert w.applies() == ["up.tfplan", "down.tfplan"] and 902 not in w.proxmox.vm and not w.leases

    # Verification fails (no metrics within 3 minutes): exit 4, torn down through the guarded destroy.
    with world() as w:
        w.metrics_appear = False
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 4 and "metrics_node_load1" in result["error"], result
        assert result["teardown"]["status"] == "ok" and 902 not in w.proxmox.vm and not w.leases
        assert w.applies() == ["up.tfplan", "down.tfplan"] and w.clock.now - 1000 >= dv.METRICS_WAIT

    # --keep-on-failure keeps the VM, the lease and the directory.
    with world() as w:
        w.metrics_appear = False
        code, result = run(w, "up", "--owner", "fixture-owner", "--keep-on-failure")
        assert code == 4 and result["teardown"]["status"] == "kept"
        assert 902 in w.proxmox.vm and "lab-disp-02" in w.leases and lease_dir(w).is_dir() and w.applies() == ["up.tfplan"]

    # Configuration fails: exit 1, torn down.
    with world() as w:
        w.ansible_code = 2
        code, result = run(w, "up", "--owner", "fixture-owner")
        assert code == 1 and result["teardown"]["status"] == "ok" and 902 not in w.proxmox.vm
        # cloud-init not finished (a timeout, or a real error) before configuration: Ansible never starts, the VM
        # and the lease are removed.
        w.ansible_code = 0
        for answer in ((124, ""), (1, "status: error\nerrors:\n\t- module failed\n")):
            w.cloud_init = answer
            before = len([c for c in w.calls if c[0][0] == "ansible-playbook"])
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == dv.EXIT_VERIFY and "cloud-init" in result["error"] and "before configuration" in result["error"], result
            assert len([c for c in w.calls if c[0][0] == "ansible-playbook"]) == before, "Ansible must not run"
            assert result["teardown"]["status"] == "ok" and not w.proxmox.vm, result
        w.cloud_init = (0, "status: done\nextended_status: done\nerrors: []\n")
        assert_secrets_contained(w)


# ── Down: ownership guards ──────────────────────────────────────────────────────────────────────────────────────


@contextlib.contextmanager
def provisioned():
    with world() as w:
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        w.calls.clear()
        yield w


def refused(w, *args, code=2):
    got, result = run(w, "down", *(args or ("--name", "lab-disp-02")))
    assert got == code, result
    assert not [a for a in w.commands("tofu") if a[2] in ("plan", "apply")], "refused before any plan"
    assert not [a for a in w.commands("doku-netbox") if a[1] == "release"], "refused before any release"
    return result


def test_down_refusals():
    with world() as w:
        for name in ("lab-disp-05", "lab-disp-1", "k3s-server-01", "../lab-disp-02", "lab-disp-02/../../x", "lab-disp-02\n", ""):
            refused(w, "--name", name)
        refused(w)  # no lease file
        refused(w, "--name", "lab-disp-02", "--owner", "bad owner")
        assert not (w.base / "state").exists(), "a refusal creates nothing"

    cases = {
        "description without the lease id": lambda w: w.proxmox.vm[902]["config"].update(description="someone else's VM"),
        "no disposable tag": lambda w: w.proxmox.vm[902]["config"].update(tags="terraform"),
        "other node": lambda w: w.proxmox.vm[902].update(node="pve-core"),
        "other name": lambda w: w.proxmox.vm[902]["config"].update(name="lab-disp-03"),
        "lease file with a foreign VMID": lambda w: (lease_dir(w) / "lease.json").write_text(json.dumps({**LEASE, "vmid": 120})),
        "lease file of another slot": lambda w: (lease_dir(w) / "lease.json").write_text(
            json.dumps({**LEASE, "name": "lab-disp-03", "vmid": 903, "address": "192.168.0.243"})),
    }
    for label, damage in cases.items():
        with provisioned() as w:
            damage(w)
            refused(w)
            assert 902 in w.proxmox.vm and "lab-disp-02" in w.leases, label

    with provisioned() as w:
        refused(w, "--name", "lab-disp-02", "--owner", "someone-else")
        # The destroy plan must delete exactly that VM; every fixture is refused for its destroy-side reason.
        for name in ["accept-create.json", *sorted(REASONS)]:
            w.down_plan = fixture(name)
            w.calls.clear()
            code, result = run(w, "down", "--name", "lab-disp-02")
            reason = ONLY_DELETE if name == "accept-create.json" else REASONS[name][1]
            assert code == 2 and "plan refused" in result["error"] and reason in result["error"], (name, result)
            assert not w.applies() and 902 in w.proxmox.vm and "lab-disp-02" in w.leases
        w.down_plan = fixture("accept-delete.json")
        # Any state but leased/expired is refused even with our lease id (fake answers through `lease show`).
        real_netbox = w.netbox
        for state in ("free", "missing", "inconsistent"):
            w.netbox = lambda args, state=state: (0, json.dumps({**LEASE, "state": state})) if args[:2] == ["lease", "show"] else real_netbox(args)
            w.calls.clear()
            code, result = run(w, "down", "--name", "lab-disp-02")
            assert code == 3 and not w.applies() and 902 in w.proxmox.vm, (state, result)
        w.netbox = real_netbox
        # NetBox no longer holds our lease: the destroy is not applied (exit 3).
        w.leases["lab-disp-02"]["lease_id"] = "stolen-lease-0000"
        w.calls.clear()
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 3 and not w.applies() and 902 in w.proxmox.vm
        w.leases["lab-disp-02"]["lease_id"] = LEASE["lease_id"]
        # VM gone while the state still holds it: refused, resolved by hand.
        saved = w.proxmox.vm.pop(902)
        assert run(w, "down", "--name", "lab-disp-02")[0] == 2 and "lab-disp-02" in w.leases
        w.proxmox.vm[902] = saved
        # A volume left behind fails the teardown verification (exit 4); the lease directory is kept.
        real = w.tofu

        def leaky(args, env):
            answer = real(args, env)
            if args[0] == "apply":
                w.proxmox.volumes.append("local-lvm:vm-902-cloudinit")
            return answer
        w.tofu = leaky
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 4 and "volumes_absent" in result["error"] and lease_dir(w).is_dir()

    # ssh-keygen failing is a failed check, not a silent success.
    with provisioned() as w:
        w.keygen_code = 1
        code, result = run(w, "down", "--name", "lab-disp-02")
        assert code == 4 and result["checks"]["known_hosts_cleaned"] is False and "known_hosts_cleaned" in result["error"]


# ── Locks ───────────────────────────────────────────────────────────────────────────────────────────────────────


def held_elsewhere(path):
    with open(path, "a") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def test_lock():
    with world() as w:
        (w.base / "state").mkdir()
        with open(w.base / "state/.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, result = run(w, "up", "--owner", "fixture-owner")
            assert code == 3 and "locked" in result["error"] and not w.commands("doku-netbox")
        assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        with open(lease_dir(w) / ".lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            w.calls.clear()
            assert run(w, "down", "--name", "lab-disp-02")[0] == 3 and not w.commands("tofu")
        assert run(w, "down", "--name", "lab-disp-02")[0] == 0

    # No gap between the claim lock and the slot lock: when the claim lock is let go, the slot is already locked,
    # and a down of the same name during the up is refused.
    with world() as w:
        releases = []
        original = dv.Lock.release

        def watched(lock):
            if lock.handle is not None and lock.path.name == ".lock" and lock.path.parent == w.base / "state":
                releases.append(held_elsewhere(lease_dir(w) / ".lock"))
            original(lock)
        dv.Lock.release = watched
        concurrent = []
        w.hooks["init"] = lambda: concurrent.append(run(w, "down", "--name", "lab-disp-02")) if not concurrent else None
        try:
            assert run(w, "up", "--owner", "fixture-owner")[0] == 0
        finally:
            dv.Lock.release = original
        assert releases and all(releases), releases
        assert concurrent[0][0] == 3 and "locked" in concurrent[0][1]["error"], concurrent
        assert w.applies() == ["up.tfplan"] and 902 in w.proxmox.vm

    # Another process holding the claim lock blocks the claim too: an flock, not an in-process convention.
    with world() as w:
        (w.base / "state").mkdir()
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'a'); "
                                   "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)",
                                   str(w.base / "state/.lock")], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout.readline().strip() == "held"
            assert run(w, "up", "--owner", "fixture-owner")[0] == 3 and not w.commands("doku-netbox")
        finally:
            holder.kill()
            holder.wait()


# ── The real entry point: lazy Proxmox client, read-only ────────────────────────────────────────────────────────


def fake_tools(directory):
    """A doku-netbox stub that answers `lease list` with no lease and fails anything else. It records its arguments
    and what it was given (the token under each name, configuration, address) in doku-netbox.seen beside it."""
    netbox = Path(directory) / "doku-netbox"
    netbox.write_text('#!/bin/sh\n'
                      '{ printf "argv=%s\\n" "$*"; printf "token=%s\\n" "${DOKU_NETBOX_TOKEN:-}"; printf "sync=%s\\n" "${NETBOX_SYNC_TOKEN:-}"\n'
                      '  printf "pve=%s\\n" "${PROXMOX_VE_API_TOKEN:-}"; printf "config=%s\\nurl=%s\\n" "${DOKU_NETBOX_CONFIG:-}" "${DOKU_NETBOX_URL:-}"\n'
                      '  printf "names=%s\\n" "$(env | sed "s/=.*//" | sort | tr "\\n" " ")"\n'
                      '} > "$(dirname "$0")/doku-netbox.seen"\n'
                      '[ "$1 $2" = "lease list" ] && { echo "[]"; exit 0; }\nexit 9\n')
    netbox.chmod(0o755)
    return str(netbox)


def seen(stub):
    path = Path(stub).parent / "doku-netbox.seen"
    if not path.exists():
        return None
    found = dict(line.split("=", 1) for line in path.read_text().splitlines())
    path.unlink()
    return found


def test_entry_point():
    # The binaries can be named explicitly; the repository environment's are the default, then PATH.
    saved = {k: os.environ.pop(k, None) for k in ("DISPOSABLE_DOKU_NETBOX", "DISPOSABLE_ANSIBLE_PLAYBOOK")}
    try:
        for name, override in (("doku-netbox", "DISPOSABLE_DOKU_NETBOX"), ("ansible-playbook", "DISPOSABLE_ANSIBLE_PLAYBOOK")):
            venv = ROOT / ".venv/bin" / name
            assert dv.tool(name, override) == (str(venv) if venv.exists() else name)
            os.environ[override] = "/opt/chosen/" + name
            assert dv.tool(name, override) == "/opt/chosen/" + name, "an explicit choice wins over .venv/bin"
            del os.environ[override]
    finally:
        os.environ.update({k: v for k, v in saved.items() if v is not None})
    with tempfile.TemporaryDirectory() as tmp:
        stub = fake_tools(tmp)
        base = {"PATH": "/usr/bin:/bin", "HOME": tmp, "DISPOSABLE_DOKU_NETBOX": stub}
        secrets = dict(PLACEHOLDERS)  # everything doku-secrets run /pve-management /netbox would inject, and more

        def script(*argv, env):
            out = subprocess.run([sys.executable, str(SCRIPT), "--state-dir", f"{tmp}/state", *argv], capture_output=True, text=True, env=env)
            for value in PLACEHOLDERS.values():
                assert value not in out.stdout and value not in out.stderr, "a secret reached an output"
            assert "Traceback" not in out.stderr, out.stderr
            return out.returncode, json.loads(out.stdout)

        # list needs no Proxmox token (it runs with /netbox only). The real doku-netbox in .venv/bin is not used.
        code, result = script("list", env={**base, **secrets})
        assert code == 0, result
        assert result == {"action": "list", "node": "pve-lab", "leases": [], "local": [], "status": "ok", "exit_code": 0,
                          "orphans": {"directories_without_lease": [], "leases_without_directory": []}}
        # doku-netbox got the store's NETBOX_SYNC_TOKEN as DOKU_NETBOX_TOKEN, under no other name, and no other secret.
        got = seen(stub)
        # Less what the shell running the stub adds, and the locale Python itself coerces (LC_CTYPE, a session name).
        names = {n for n in got.pop("names").split() if n not in {"PWD", "SHLVL", "_", "OLDPWD"} and not n.startswith("LC_")}
        assert got == {"argv": "lease list", "token": PLACEHOLDERS["NETBOX_SYNC_TOKEN"], "sync": "", "pve": "",
                       "config": NETBOX_ENV["DOKU_NETBOX_CONFIG"], "url": NETBOX_ENV["DOKU_NETBOX_URL"]}
        assert names == {"PATH", "HOME"} | CHILD_VARIABLES["doku-netbox"], sorted(names)
        assert Path(NETBOX_ENV["DOKU_NETBOX_CONFIG"]).is_file()
        # Without the NetBox token: a guard refusal before doku-netbox runs.
        code, result = script("list", env=base)
        assert code == 2 and "NETBOX_SYNC_TOKEN" in result["error"] and seen(stub) is None
        # up without the Proxmox token: a guard refusal with JSON, before anything runs.
        key = Path(tmp) / "key.pub"
        key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFixtureFixture fixture\n")
        code, result = script("up", "--owner", "x", "--ssh-public-key-file", str(key), env={**base, "NETBOX_SYNC_TOKEN": secrets["NETBOX_SYNC_TOKEN"]})
        assert code == 2 and "PROXMOX_VE_API_TOKEN" in result["error"] and seen(stub) is None
        # A missing tool is exit 1 with JSON, not a traceback.
        code, result = script("list", env={**base, **secrets, "DISPOSABLE_DOKU_NETBOX": f"{tmp}/absent/doku-netbox"})
        assert code == 1 and result["exit_code"] == 1
    client = dv.Proxmox("https://192.0.2.1:8006/")
    saved = os.environ.pop("PROXMOX_VE_API_TOKEN", None)
    try:
        try:
            client.nodes()
        except dv.Failure as failure:
            assert failure.code == 2
        else:
            raise AssertionError("Proxmox request without a token")
        os.environ["PROXMOX_VE_API_TOKEN"] = PLACEHOLDERS["PROXMOX_VE_API_TOKEN"]
        client.connect()
        assert client.context.verify_mode.name == "CERT_REQUIRED" and client.context.check_hostname
    finally:
        os.environ.pop("PROXMOX_VE_API_TOKEN", None)
        if saved is not None:
            os.environ["PROXMOX_VE_API_TOKEN"] = saved
    source = SCRIPT.read_text()
    reader = (ROOT / "scripts/proxmox_read.py").read_text()
    assert "urllib.request.Request(" not in source and "ProxmoxReader(" in source, "Proxmox through the shared client"
    assert reader.count("urllib.request.Request(") == 1 and 'method="GET"' in reader, "the Proxmox client only reads"
    assert "secrets.py" not in source, "never call scripts/secrets.py"
    assert "print(os.environ" not in source and "--token" not in source


# ── Make guards, playbook, CI ───────────────────────────────────────────────────────────────────────────────────


def test_make_guards():
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "calls.log"
        fake = Path(tmp) / "doku-secrets"
        # Logs its arguments one per line; with EXEC=1 runs the command after `--`, like the real one.
        fake.write_text(f'#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done >> "{log}"\n'
                        'if [ -n "$EXEC" ]; then while [ "$1" != "--" ]; do shift; done; shift; exec "$@"; fi\n')
        fake.chmod(0o755)
        tools = Path(tmp) / "tools"
        tools.mkdir()
        stub = fake_tools(tools)

        steps = []

        def make(*args, execute=False):
            env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "DISPOSABLE_DOKU_NETBOX": stub, **({"EXEC": "1"} if execute else {}),
                   "NETBOX_SYNC_TOKEN": PLACEHOLDERS["NETBOX_SYNC_TOKEN"]}
            # disposable-vm-up reinstalls the verified doku.infra release first; offline (and outside the checkout's
            # ansible/collections) the step only records the call, ahead of the doku-secrets arguments.
            step = f'COLLECTIONS_STEP=echo "make collections" >> "{log}"'
            result = subprocess.run(["make", "--no-print-directory", "-s", *args, f"DOKU_SECRETS={fake}", step], cwd=ROOT,
                                    capture_output=True, text=True, env=env)
            calls = log.read_text().splitlines() if log.exists() else []
            log.unlink(missing_ok=True)
            steps.append(calls[:1] == ["make collections"])
            return result, calls[1:] if steps[-1] else calls

        script = [".venv/bin/python", "scripts/disposable-vm.py"]
        result, calls = make("disposable-vm-up", "DISPOSABLE_OWNER=alice")
        assert result.returncode != 0 and "DISPOSABLE_VM_APPROVED=yes" in result.stderr and not calls
        result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes")
        assert result.returncode != 0 and "DISPOSABLE_OWNER" in result.stderr and not calls
        marker = Path(tmp) / "injected"
        for bad in ("DISPOSABLE_OWNER=a b", "DISPOSABLE_OWNER=-x", f"DISPOSABLE_OWNER=a$$(touch {marker})", f"DISPOSABLE_OWNER=a';touch {marker};'",
                    f'DISPOSABLE_OWNER=a";touch {marker};"', "DISPOSABLE_OWNER=evil\nalice", "DISPOSABLE_SIZE=huge", "DISPOSABLE_TTL=1y",
                    "DISPOSABLE_SIZE=small\nmedium"):
            result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=alice", bad)
            assert result.returncode != 0 and not calls, bad
        assert not marker.exists(), "an owner value reached the shell unquoted"
        result, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=alice")
        assert result.returncode == 0, result.stderr
        assert calls == ["run", "/pve-management", "/netbox", "--", *script, "up", "--owner", "alice", "--size", "small", "--ttl", "24h"]
        assert steps[-1], "the verified collection is reinstalled before the script runs"
        _, calls = make("disposable-vm-up", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_OWNER=a.b@c-d_e", "DISPOSABLE_SIZE=medium",
                        "DISPOSABLE_TTL=3d", "DISPOSABLE_KEEP_ON_FAILURE=yes")
        assert calls[-7:] == ["--owner", "a.b@c-d_e", "--size", "medium", "--ttl", "3d", "--keep-on-failure"]

        result, calls = make("disposable-vm-down", "DISPOSABLE_NAME=lab-disp-01")
        assert result.returncode != 0 and "DISPOSABLE_VM_APPROVED=yes" in result.stderr and not calls
        for bad in ("DISPOSABLE_NAME=", "DISPOSABLE_NAME=lab-disp-05", "DISPOSABLE_NAME=k3s-server-01", "DISPOSABLE_NAME=lab-disp-01\nx",
                    f"DISPOSABLE_NAME=lab-disp-01$$(touch {marker})"):
            result, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", bad)
            assert result.returncode != 0 and "DISPOSABLE_NAME" in result.stderr and not calls, bad
        result, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-01", "DISPOSABLE_OWNER=a b")
        assert result.returncode != 0 and not calls and not marker.exists()
        result, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-03")
        assert result.returncode == 0 and calls == ["run", "/pve-management", "/netbox", "--", *script, "down", "--name", "lab-disp-03"]
        _, calls = make("disposable-vm-down", "DISPOSABLE_VM_APPROVED=yes", "DISPOSABLE_NAME=lab-disp-03", "DISPOSABLE_OWNER=alice")
        assert calls[-4:] == ["--name", "lab-disp-03", "--owner", "alice"]

        result, calls = make("disposable-vm-list")
        assert result.returncode == 0 and calls == ["run", "/netbox", "--", *script, "list"]
        # Run for real through the fake doku-secrets: list succeeds with /netbox only (no Proxmox token).
        result, _ = make("disposable-vm-list", execute=True)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["exit_code"] == 0
        assert seen(stub)["token"] == PLACEHOLDERS["NETBOX_SYNC_TOKEN"] and PLACEHOLDERS["NETBOX_SYNC_TOKEN"] not in result.stdout + result.stderr

    section = (ROOT / "Makefile").read_text().split("# Disposable Linux VM on pve-lab (TASK-058)")[1].split("\n# ─────")[1]
    assert "secrets.py" not in section and "$(TOFU)" not in section, "credentials through doku-secrets; OpenTofu only in the script"
    recipes = "\n".join(line for line in section.splitlines() if line.startswith("\t"))
    for variable in ("DISPOSABLE_OWNER", "DISPOSABLE_NAME", "DISPOSABLE_SIZE", "DISPOSABLE_TTL"):
        assert f"$({variable})" not in recipes, f"{variable} expanded by make into a recipe"


def test_playbook_and_ci():
    (play,) = yaml.safe_load((ROOT / "ansible/playbooks/configure-disposable-vm.yml").read_text())
    assert play["hosts"] == "disposable" and play["roles"] == ["doku.infra.headless_baseline", "doku.infra.internal_resolvers", "alloy_agent"]
    assert play["vars"]["alloy_agent_external_labels"] == {"lifecycle": "disposable"}
    assert play["vars"]["stage_a_hostname"] == "{{ inventory_hostname }}"
    assert "lab-disp-0[1-4]" in play["pre_tasks"][0]["ansible.builtin.assert"]["that"][0]
    assert "run: .venv/bin/python tests/disposable-vm.py" in (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert (ROOT / "terraform/stacks/disposable-vm/README.md").is_file()


# ── One slot table: the doku-netbox configuration, the script, the OpenTofu root ────────────────────────────────


def hcl_pattern(text, variable):
    """The regular expression a validation of the root applies to `variable` (HCL string escapes undone)."""
    (pattern,) = set(re.findall(rf'can\(regex\("([^"]+)", var\.{variable}\)\)', text))
    return re.compile(pattern.replace("\\\\", "\\"))


def test_slot_tables():
    config = yaml.safe_load((ROOT / "services/netbox/doku-netbox.yaml").read_text())
    leases = config["leases"]
    (pool,) = leases["pools"]
    slots = [(s["name"], s["vmid"], s["address"]) for s in pool["slots"]]
    # The pool is exactly the four slots, in the order they are taken, each address with its /24.
    assert slots == [(f"lab-disp-0{i}", 900 + i, f"192.168.0.{240 + i}/24") for i in range(1, 5)], slots
    assert slots == [(name, vmid, f"{address}/24") for name, (vmid, address) in dv.SLOTS.items()], "the script's SLOTS"
    assert pool["role"] == "disposable" and '"--role", "disposable"' in SCRIPT.read_text()
    assert pool["cluster"] == dv.CLUSTER == "doku-lab" and pool["cluster"] in {s["cluster"] for s in config["sources"].values()}
    assert leases["max_ttl"] == dv.MAX_TTL == "7d" and dv.ttl_seconds(dv.MAX_TTL) == 7 * 86400
    assert all(dv.valid_name(name) and vmid in dv.VMID_RANGE for name, vmid, _ in slots) and len(dv.VMID_RANGE) == len(slots)
    # The root's validations accept exactly these slots: evaluate them over a wider range of candidates.
    text = (ROOT / "terraform/stacks/disposable-vm/variables.tf").read_text()
    name_re, address_re = hcl_pattern(text, "name"), hcl_pattern(text, "address")
    low, high = map(int, re.search(r"var\.vmid >= (\d+) && var\.vmid <= (\d+)", text).groups())
    assert "var.vmid == 900 + tonumber(substr(var.name, 10, 1))" in text
    assert 'split("/", var.address)[0] == "192.168.0.24${substr(var.name, 10, 1)}"' in text
    assert 'condition     = var.node == "pve-lab"' in text and dv.NODE == "pve-lab"

    def root_accepts(name, vmid, address):
        if not (name_re.search(name) and low <= vmid <= high and address_re.search(address)):
            return False
        return vmid == 900 + int(name[10]) and address.split("/")[0] == f"192.168.0.24{name[10]}"

    accepted = [(f"lab-disp-0{n}", vmid, f"192.168.0.{last}/24") for n in range(10) for vmid in range(890, 915) for last in range(230, 256)
                if root_accepts(f"lab-disp-0{n}", vmid, f"192.168.0.{last}/24")]
    assert accepted == slots, accepted
    assert '"${split("/", var.address)[0]}/24"' in (ROOT / "terraform/stacks/disposable-vm/main.tf").read_text(), "the root's /24"
    # `leases` is the one source of the slots in inventory.yaml: `addresses` does not list them a second time, and
    # they lie in the workflow's /29.
    seed = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    assert seed["leases"] == leases
    hosts = {address.split("/")[0] for _, _, address in slots}
    assert not [a for a in seed["addresses"] if a["address"].split("/")[0] in hosts], "slot addresses listed twice"
    assert any(p["prefix"] == "192.168.0.240/29" for p in seed["prefixes"])
    assert all(ipaddress.ip_interface(a).ip in ipaddress.ip_network("192.168.0.240/29") for _, _, a in slots)


def main():
    for test in (test_plan_guard, test_root_plan, test_machines, test_installer_machine, test_single_stick_machine, test_storage_protection_machine, test_lease_validation, test_cloud_init_status, test_child_environment, test_up_and_down, test_up_refusals_and_failures,
                 test_down_refusals, test_lock, test_entry_point, test_make_guards, test_playbook_and_ci, test_slot_tables):
        test()
        print(f"ok {test.__name__}")
    print("disposable-vm: all checks passed")


if __name__ == "__main__":
    main()
