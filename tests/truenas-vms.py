#!/usr/bin/env python3
"""Offline tests of the NAS's virtual machines as files: scripts/truenas-vms.py and services/truenas/vms (TASK-066).

A fake session stands for TrueNAS: it answers the query and choice methods from memory and records every call, so
plan, creation, update, the late attachment of the datastore disk and every refusal are exercised without a
network. The committed files and the methods called are checked against the installed API's schema: a committed,
reduced copy of core.get_methods (tests/fixtures/truenas-api/, public schema only, read live on TrueNAS 25.10.7).
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("truenas_vms", ROOT / "scripts/truenas-vms.py")
vms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vms)

ISO = "/mnt/backup-pool/media/template/iso/pbs-installer.iso"
DISPLAY_SECRET = "synthetic-display-secret-0123456789"
API = json.loads((ROOT / "tests/fixtures/truenas-api/truenas-api-25.10.7-vm.json").read_text())
# TrueNAS 25.10.7's answer to a serial change, as the lead saw it live (2026-12-05).
READ_ONLY = "vm.device.update: [EINVAL] attributes.serial: This field is read-only."


class FakeTrueNAS:
    """vm.query, vm.create, vm.update, vm.device.create and update, the choice methods, filesystem.stat and vm.start.

    As TrueNAS 25.10.7 was seen to behave (2026-12-05): a disk created without a serial gets a generated one of 8
    characters; with generated_serial=True every disk created gets one, whatever was sent (the first live run stored
    'LvZQ5aZp' for the system disk), and vm.device.update refuses a serial ("attributes.serial: This field is
    read-only.", seen live)."""

    def __init__(self, vms=None, zvols=("app-pool/vms/pbs-os", "backup-pool/pbs-datastore"), files=(ISO,),
                 generated_serial=False, creates=(), error_reads=0, hide_password=False):
        self.vms = copy.deepcopy(vms or [])
        self.zvols, self.files, self.calls = set(zvols), set(files), []
        self.next_id = 100
        self.generated_serial = generated_serial
        # hide_password: vm.query gives a display's password as null (whether TrueNAS returns it is unobserved).
        self.hide_password = hide_password
        # vm.create's answers in turn, as seen live: "libvirt" (refused, nothing made), "timeout" (made, no answer in
        # time); then "ok". A VM made reads ERROR for error_reads vm.query calls, then STOPPED.
        self.creates, self.error_reads, self.hidden, self.query_timeouts = list(creates), error_reads, [], 0
        self.sock = FakeSocket(self)

    def call(self, method, *params):
        self.calls.append((method, copy.deepcopy(params)))
        if method == "vm.query":
            if self.query_timeouts:
                self.query_timeouts -= 1
                raise TimeoutError("The read operation timed out")
            for vm in self.vms:
                if vm.get("_error_reads"):
                    vm["_error_reads"] -= 1
                    vm["status"] = {"state": "ERROR"} if vm["_error_reads"] else {"state": "STOPPED"}
            answer = [{k: v for k, v in vm.items() if k != "_error_reads"} for vm in copy.deepcopy(self.vms)]
            for device in (d for vm in answer for d in vm.get("devices", [])) if self.hide_password else ():
                if device["attributes"].get("dtype") == "DISPLAY":
                    device["attributes"]["password"] = None
            return answer
        if method == "vm.device.disk_choices":
            used = {d["attributes"]["path"] for vm in self.vms for d in vm["devices"] if d["attributes"]["dtype"] == "DISK"}
            return {f"/dev/zvol/{z}": z for z in self.zvols if f"/dev/zvol/{z}" not in used}
        if method == "vm.device.nic_attach_choices":
            return {"bond0": "bond0", "enp1s0": "enp1s0"}
        if method == "filesystem.stat":
            if params[0] not in self.files:
                raise RuntimeError(f"filesystem.stat: {params[0]} not found")
            return {"type": "FILE"}
        if method == "vm.create":
            self.sock.waited.append(("vm.create", self.sock.timeout))
            outcome = self.creates.pop(0) if self.creates else "ok"
            if outcome == "libvirt":
                raise RuntimeError("vm.create: [EFAULT] Failed to connect to libvirt")
            if outcome == "domain":
                raise RuntimeError("vm.create: [EFAULT] Libvirt Domain for pbs does not exist")
            if outcome == "exists":  # an earlier, unanswered create became visible just now
                self.vms.extend(self.hidden)
                self.hidden.clear()
                raise RuntimeError("vm.create: [EINVAL] vm_create.name: Virtual machine with this name already exists")
            if outcome == "foreign":  # someone else's VM of that name appears while this run creates
                self.next_id += 1
                self.vms.append({"id": self.next_id, "name": params[0]["name"], "description": "not ours",
                                 "devices": [], "status": {"state": "STOPPED"}})
                raise TimeoutError("The read operation timed out")
            self.next_id += 1
            vm = dict(params[0], id=self.next_id, devices=[], status={"state": "ERROR" if self.error_reads else "STOPPED"})
            if self.error_reads:
                vm["_error_reads"] = self.error_reads + 1
            self.vms.append(vm)
            if outcome == "timeout":
                raise TimeoutError("The read operation timed out")
            if outcome == "late":  # made, no answer, and not visible to the next vm.query yet
                self.vms.remove(vm)
                self.hidden.append(vm)
                raise TimeoutError("The read operation timed out")
            return {"id": vm["id"]}
        if method == "vm.update":
            (vm,) = [v for v in self.vms if v["id"] == params[0]]
            vm.update(params[1])
            return vm
        if method == "vm.device.create":
            (vm,) = [v for v in self.vms if v["id"] == params[0]["vm"]]
            self.next_id += 1
            attrs = dict(params[0]["attributes"])
            if attrs["dtype"] == "DISPLAY" and not attrs.get("password"):
                raise RuntimeError("vm.device.create: [EINVAL] attributes.password" + ": Password is required for display devices")
            if attrs["dtype"] == "DISK" and (self.generated_serial or not attrs.get("serial")):
                attrs["serial"] = f"Gq{self.next_id:06d}"  # generated: 8 characters, never the one sent
            vm["devices"].append({"id": self.next_id, "vm": vm["id"], "order": params[0].get("order", 1000 + self.next_id),
                                  "attributes": attrs})
            return vm["devices"][-1]
        if method == "vm.device.update":
            # As the installed API's accepts: (id: integer, vm_device_update: {attributes: object, vm, order}, no
            # other key). The schema leaves attributes an open object: what the server does with them is checked live.
            id_schema, body = API["methods"]["vm.device.update"]["accepts"]
            assert id_schema["type"] == "integer" and isinstance(params[0], int) and len(params) == 2, params
            extra = set(params[1]) - set(body["properties"])
            if extra and body["additionalProperties"] is False:
                raise RuntimeError(f"vm.device.update: [EINVAL] vm_device_update.{sorted(extra)[0]}: Extra inputs are not permitted")
            assert body["properties"]["attributes"]["type"] == "object" and isinstance(params[1].get("attributes", {}), dict)
            if "serial" in params[1].get("attributes", {}):
                raise RuntimeError(READ_ONLY)
            raise AssertionError("the tool calls vm.device.update for nothing but a serial, which it must not")
        if method == "vm.start":
            self.sock.waited.append(("vm.start", self.sock.timeout))
            (vm,) = [v for v in self.vms if v["id"] == params[0]]
            vm["status"] = {"state": "RUNNING"}
            return None
        raise AssertionError(f"the tool called {method}, which it must not")

    def close(self):
        pass

    def methods(self):
        return {method for method, _ in self.calls}


class FakeSocket:
    """The session's socket: its timeout, 30 s as the exporter's Session sets it, and what each long call waited."""

    def __init__(self, owner):
        self.timeout, self.waited = 30, []

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.timeout = value


def not_ready_names():
    """The not-ready line names the VM it is about, never a fixed one."""
    assert "Virtualization → pbs" not in (ROOT / "scripts/truenas-vms.py").read_text()
    assert vms.not_ready("lab-vm").endswith("Virtualization → lab-vm)") and vms.not_ready().endswith("Virtualization → the VM)")
    fake = FakeTrueNAS(vms=[{"id": 9, "name": "pbs", "description": vms.MARKER, "devices": [], "status": {"state": "ERROR"}}])
    plan = vms.compare(fake, {"pbs": vms.load(["pbs"])["pbs"]})
    assert "pbs: exists (id 9, ERROR): " + vms.not_ready("pbs") in plan.lines


def flat_text(text):
    return " ".join(text.split())


def quiet(function, *args, **kwargs):
    """Runs function, returns (result or exit code, printed text)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            result = function(*args, **kwargs)
        except SystemExit as stop:
            result = stop.code
    return result, out.getvalue() + err.getvalue()


GUIDE = ROOT / "docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md"


def rollback_display():
    """The display the guide's rollback re-declares (#753), from its one YAML block: what it documents is what is tested."""
    (block,) = re.findall(r"```yaml\n(  - dtype: DISPLAY\n.*?)```", GUIDE.read_text(), re.S)
    (device,) = yaml.safe_load(block)
    return device


def with_display(documents):
    """The VM files with the rollback's display added at the end of pbs's devices."""
    variant = copy.deepcopy(documents)
    variant["pbs"]["devices"].append(rollback_display())
    return variant


def installer_cdrom():
    """The CD-ROM a reinstallation declares again (#787), from the guide's one YAML block for it."""
    (block,) = re.findall(r"```yaml\n(  - dtype: CDROM\n.*?)```", GUIDE.read_text(), re.S)
    (device,) = yaml.safe_load(block)
    return device


def for_installation(documents):
    """The VM files as an installation declares them: the guide's CD-ROM between the system disk and the card."""
    variant = copy.deepcopy(documents)
    variant["pbs"]["devices"].insert(1, installer_cdrom())
    return variant


@contextlib.contextmanager
def vm_files(documents):
    """vms.main reads the files: pointed at a temporary tree holding these documents where the repository holds its own
    (services/truenas/vms, the tool's messages name that path)."""
    with tempfile.TemporaryDirectory(prefix="truenas-vms-") as tmp:
        directory = Path(tmp) / "services/truenas/vms"
        directory.mkdir(parents=True)
        for name, document in documents.items():
            (directory / f"{name}.yaml").write_text(yaml.safe_dump(document, sort_keys=False))
        original = vms.ROOT, vms.VMS
        vms.ROOT, vms.VMS = Path(tmp), directory
        try:
            yield
        finally:
            vms.ROOT, vms.VMS = original


def rollback_files(documents):
    """vms.main reads the files: pointed at a directory holding pbs.yaml with the rollback's display."""
    return vm_files(with_display(documents))


def committed():
    """The committed file: the PBS VM as TASK-066 sizes it, its datastore disk kept from the installer."""
    files = sorted((ROOT / "services/truenas/vms").glob("*.yaml"))
    assert [path.stem for path in files] == ["pbs"], files
    documents = vms.load([])
    pbs = documents["pbs"]
    assert (pbs["vcpus"] * pbs.get("cores", 1), pbs["memory"], pbs["bootloader"], pbs["autostart"]) == (2, 4096, "UEFI", True), \
        "installed on 2026-12-08: the VM comes back with the NAS (before, an unattended start sat in the installer)"
    disks = [d for d in pbs["devices"] if d["dtype"] == "DISK"]
    assert [(d["path"], d["type"], d.get("attach", "always")) for d in disks] == [
        ("/dev/zvol/app-pool/vms/pbs-os", "VIRTIO", "always"),
        ("/dev/zvol/backup-pool/pbs-datastore", "VIRTIO", "after-install")], "the installer never sees the datastore disk"
    assert [d["serial"] for d in disks] == ["LvZQ5aZp", "pt2uzfEL"]
    assert all(re.fullmatch(vms.SERIAL_PATTERN, d["serial"]) for d in disks), "what udev keeps of a virtio serial"
    (nic,) = [d for d in pbs["devices"] if d["dtype"] == "NIC"]
    # No CD-ROM for the installed VM (#787): detached live on 2026-12-23, and the tool never detaches what a file
    # declares. A reinstallation declares the guide's block again, between the system disk and the card.
    cdrom = installer_cdrom()
    assert cdrom == {"dtype": "CDROM", "path": ISO, "order": 1001} and vms.validate("pbs", for_installation(documents)["pbs"])
    assert disks[0]["order"] < cdrom["order"] < nic["order"], "an installed system boots from its disk, not again from the installer"
    assert [d["dtype"] for d in for_installation(documents)["pbs"]["devices"]] == ["DISK", "CDROM", "NIC", "DISK"]
    assert nic["type"] == "VIRTIO" and nic["nic_attach"] == "bond0" and re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", nic["mac"])
    # No display (#745, #753): TrueNAS 25.10 gives every display the QXL model, whose guest driver blocked the
    # shutdown; the console is the serial one. The guide's rollback re-declares the display as it was.
    assert [d["dtype"] for d in pbs["devices"]] == ["DISK", "NIC", "DISK"] and pbs["ensure_display_device"] is True
    display = rollback_display()
    assert (display["type"], display["bind"], display["web"], display["order"]) == ("SPICE", "127.0.0.1", True, 1004) \
        and "password" not in display, "on the NAS's loopback only, the password from the store"
    assert vms.validate("pbs", with_display(documents)["pbs"])
    assert pbs["description"].endswith(vms.MARKER), "the tool knows its own VMs by the marker"
    # The answer file selects exactly these: the system disk's serial (rendered from this file by scripts/pbs-iso.py,
    # no literal in the template: tests/pbs.py) and this card's name.
    answer = (ROOT / "services/pbs/answer.toml.j2").read_text()
    assert 'filter.ID_SERIAL = "{{ pbs_system_serial }}"' in answer and "LvZQ5aZp" not in answer and "pt2uzfEL" not in answer
    assert "filter.ID_NET_NAME_MAC = \"enx{{ pbs_mac | replace(':', '') }}\"" in answer  # the address: tests/pbs.py
    # Only settings the installed API knows (vm.create's properties), and only its device types: always checked,
    # against the committed fixture.
    assert API["version"] == "TrueNAS-25.10.7" and "Reduced for tests/truenas-vms.py" in API["source"]
    methods = API["methods"]
    accepted = set(methods["vm.create"]["accepts"][0]["properties"])
    assert set(pbs) - {"devices"} <= accepted and vms.UPDATABLE == set(methods["vm.update"]["accepts"][1]["properties"])
    assert vms.CREATE_ONLY <= accepted
    # Each device's keys are attributes of its type in vm.device.create (VMDiskDevice, VMDisplayDevice, …).
    schemas = {}
    for variant in methods["vm.device.create"]["accepts"][0]["properties"]["attributes"]["oneOf"]:
        schemas[variant["properties"]["dtype"]["const"]] = variant
    for device in pbs["devices"] + [display, cdrom]:
        schema = schemas[device["dtype"]]
        assert set(device) - vms.OWN_KEYS <= set(schema["properties"]) | {"dtype"}, device
        for key, value in device.items():
            allowed = schema["properties"].get(key, {}).get("enum")
            assert key in vms.OWN_KEYS or allowed is None or value in allowed, (key, value)
    return documents


def installed(documents):
    """The installed VM as it runs since 2026-12-23 (#787): system disk, card, datastore disk, no CD-ROM. The committed
    file plans nothing against it; the file as an installation declares it would attach the CD-ROM again."""
    fake = FakeTrueNAS()
    installing = for_installation(documents)
    quiet(vms.apply, fake, installing)
    code, _ = quiet(vms.apply, fake, installing, installed=True)
    (vm,) = fake.vms
    assert code == 0 and [d["attributes"]["dtype"] for d in vm["devices"]] == ["DISK", "CDROM", "NIC", "DISK"]
    cdrom = vm["devices"].pop(1)  # detached in TrueNAS (#745)
    vm["status"] = {"state": "RUNNING"}
    plan = vms.compare(fake, documents)
    assert not plan.changes() and not plan.manual and not plan.waiting and not plan.extra_disks, plan.lines
    assert plan.lines == [f"pbs: exists (id {vm['id']}, RUNNING)"], plan.lines
    original = vms.connect
    vms.connect = lambda: fake
    try:
        code, text = quiet(vms.main, ["plan", "pbs"])
        assert code == 0 and "to attach" not in text and "not in the file" not in text and "manual" not in text, text
        # With the CD-ROM declared (an installation's file), the plan would attach it again: why the file has none.
        again = vms.compare(fake, installing)
        assert [d["dtype"] for d in again.create_devices["pbs"]] == ["CDROM"]
        assert f"  device CDROM {ISO}: to attach (order 1001)" in again.lines
        # A CD-ROM still attached while the file has none is left alone: neither a change nor a disk that stops a start.
        vm["devices"].insert(1, cdrom)
        plan = vms.compare(fake, documents)
        assert not plan.changes() and not plan.manual and not plan.extra_disks
        assert f"  device CDROM {ISO} (id {cdrom['id']}): not in the file (left alone)" in plan.lines
    finally:
        vms.connect = original


def lifecycle(documents):
    # Nothing exists: plan lists the VM and three devices; the datastore disk waits for the installation.
    fake = FakeTrueNAS(vms=[{"id": 7, "name": "windows", "devices": [], "status": {"state": "STOPPED"}}])
    plan = vms.compare(fake, documents)
    assert set(plan.create_vm) == {"pbs"} and [d["dtype"] for d in plan.create_devices["pbs"]] == ["DISK", "CDROM", "NIC"]
    assert [d["serial"] for d in plan.waiting["pbs"]] == ["pt2uzfEL"]
    assert "windows: runs on TrueNAS without a file here (left alone)" in plan.lines
    assert fake.methods() <= {"vm.query", "vm.device.disk_choices", "filesystem.stat", "vm.device.nic_attach_choices"}, "plan only reads"
    # --installed before the VM exists would let the installer see the datastore disk: refused.
    code, text = quiet(vms.compare, fake, documents, installed=True)
    assert code == 1 and "does not exist yet" in text

    # Apply: the VM, then its devices with their order; the datastore disk is not attached; the Windows VM untouched.
    code, _ = quiet(vms.apply, fake, documents)
    assert code == 0, "nothing left but what waits for the installation"
    (created,) = [vm for vm in fake.vms if vm["name"] == "pbs"]
    assert created["memory"] == 4096 and created["cpu_mode"] == "HOST-PASSTHROUGH" and "devices" not in fake.calls[[m for m, _ in fake.calls].index("vm.create")][1][0]
    assert [(d["attributes"]["dtype"], d["order"]) for d in created["devices"]] == [("DISK", 1000), ("CDROM", 1001), ("NIC", 1002)]
    assert created["description"].endswith(vms.MARKER)
    assert "attach" not in created["devices"][0]["attributes"] and created["devices"][0]["attributes"]["serial"] == "LvZQ5aZp"
    assert next(vm for vm in fake.vms if vm["name"] == "windows")["devices"] == []
    # A second plan is empty but for the waiting disk.
    again = vms.compare(fake, documents)
    assert not again.changes() and not again.manual and again.waiting

    # Start: gated, and only a VM with a file.
    os.environ["TRUENAS_VMS_APPROVED"] = "yes"
    original = vms.connect
    vms.connect = lambda: fake
    try:
        code, text = quiet(vms.main, ["start", "pbs"])
        assert code == 0 and created["status"]["state"] == "RUNNING"
        code, text = quiet(vms.main, ["start", "windows"])
        assert code == 1 and "no file for windows" in text
        # The datastore disk is never attached to a running VM (the installer could still be at work).
        code, text = quiet(vms.main, ["apply", "pbs", "--installed"])
        assert code == 1 and "stop the VM" in text and len(created["devices"]) == 3
        created["status"] = {"state": "STOPPED"}
        code, text = quiet(vms.main, ["apply", "pbs", "--installed"])
        assert code == 0 and created["devices"][-1]["attributes"]["serial"] == "pt2uzfEL" and created["devices"][-1]["order"] == 1003
        code, text = quiet(vms.main, ["plan", "pbs", "--installed"])
        assert code == 0, text
    finally:
        vms.connect = original
        del os.environ["TRUENAS_VMS_APPROVED"]

    # An update of a setting goes through vm.update, only with what changed.
    fake.calls.clear()
    created["memory"] = 2048
    code, _ = quiet(vms.apply, fake, documents, True)
    assert code == 0 and [p for m, p in fake.calls if m == "vm.update"] == [(created["id"], {"memory": 4096})]
    # The live VM until 2026-12-08 (autostart false while nothing was installed): the file turns autostart on with
    # one vm.update of that key alone; no device is touched.
    fake.calls.clear()
    created["autostart"] = False
    code, text = quiet(vms.apply, fake, documents, True)
    assert code == 0 and [p for m, p in fake.calls if m == "vm.update"] == [(created["id"], {"autostart": True})], text
    assert not fake.methods() & {"vm.device.create", "vm.device.update", "vm.create", "vm.start"}

    # A device that differs cannot be changed by this API: reported as manual, never removed or recreated.
    created["devices"][1]["attributes"]["path"] = "/mnt/backup-pool/media/template/iso/other.iso"
    fake.calls.clear()
    code, text = quiet(vms.apply, fake, documents, True)
    assert code == 1 and "this tool changes no device setting: edit it in the TrueNAS interface" in text
    assert fake.methods() <= {"vm.query", "vm.device.disk_choices", "filesystem.stat", "vm.device.nic_attach_choices"}
    assert len(created["devices"]) == 4
    # A manual difference blocks the whole apply, even what could be changed (a setting): nothing half-done.
    created["memory"] = 1024
    fake.calls.clear()
    code, text = quiet(vms.apply, fake, documents, True)
    assert code == 1 and "nothing applied" in text and not fake.methods() & {"vm.update", "vm.create", "vm.device.create"}
    created["memory"] = 4096
    # A device on the VM that the file does not name is left alone.
    created["devices"][1]["attributes"]["path"] = ISO
    created["devices"].append({"id": 999, "vm": created["id"], "order": 1005, "attributes": {"dtype": "USB", "device": "x"}})
    plan = vms.compare(fake, documents, True)
    assert not plan.changes() and not plan.manual and any("USB" in line and "left alone" in line for line in plan.lines)
    # A setting fixed at creation is reported, not changed.
    created["enable_secure_boot"] = True
    variant = copy.deepcopy(documents)
    variant["pbs"]["enable_secure_boot"] = False
    plan = vms.compare(fake, variant, True)
    assert not plan.update_vm and any("fixed at creation" in line for line in plan.manual)


def serials(documents):
    """A disk's serial is fixed at creation (TrueNAS 25.10.7: read-only in vm.device.update): sent at creation, read
    back at once, and a difference is a manual line with the remedy (the file follows TrueNAS); never an update."""
    system = documents["pbs"]["devices"][0]
    assert system["serial"] == "LvZQ5aZp", "the file records the serial TrueNAS generated on the first live run"
    # A fresh NAS that keeps the serial sent: created with it, exit 0.
    fake = FakeTrueNAS()
    code, text = quiet(vms.apply, fake, documents)
    sent = [p[0]["attributes"] for m, p in fake.calls if m == "vm.device.create" and p[0]["attributes"]["dtype"] == "DISK"]
    assert sent == [{"dtype": "DISK", "path": "/dev/zvol/app-pool/vms/pbs-os", "type": "VIRTIO", "serial": "LvZQ5aZp"}], sent
    assert code == 0 and fake.vms[0]["devices"][0]["attributes"]["serial"] == "LvZQ5aZp", text
    # A fresh NAS that stores another serial: said at once with the remedy, the other devices still attached, exit 1;
    # the plan then shows the manual line (and running it is safe); no update is ever tried.
    fake = FakeTrueNAS(generated_serial=True)
    code, text = quiet(vms.apply, fake, documents)
    (created,) = fake.vms
    stored = created["devices"][0]["attributes"]["serial"]
    assert code == 1 and stored != "LvZQ5aZp" and len(created["devices"]) == 3, text
    assert (f"pbs: TrueNAS stored serial {stored!r} for DISK /dev/zvol/app-pool/vms/pbs-os, not the 'LvZQ5aZp' sent; "
            "TrueNAS 25.10.7 does not change a disk's serial after creation") in text
    assert f"record the live serial in services/truenas/vms/pbs.yaml (serial: '{stored}'), then rebuild" in text
    assert "make pbs-iso" in text and "every device of this run is attached" in text and "running the plan again is safe" in text
    plan = vms.compare(fake, documents)
    assert not plan.changes() and len(plan.manual) == 1 and f"serial is {stored!r}, the file says 'LvZQ5aZp'" in plan.manual[0]
    assert "vm.device.update" not in fake.methods()
    # The VM as it is live since 2026-12-22 (#753; id 2, installed and running, its datastore disk attached, no display):
    # nothing to do, with or without --installed (exit 0); start is allowed.
    live = {"dtype": "DISK", "path": "/dev/zvol/app-pool/vms/pbs-os", "type": "VIRTIO", "create_zvol": False,
            "zvol_name": None, "zvol_volsize": None, "logical_sectorsize": None, "physical_sectorsize": None,
            "iotype": "THREADS", "serial": "LvZQ5aZp"}
    today = [{"id": 2, "name": "pbs", "status": {"state": "RUNNING"}, **{k: v for k, v in documents["pbs"].items() if k != "devices"},
              "devices": [{"id": 6, "order": 1000, "attributes": live},
                          {"id": 7, "order": 1001, "attributes": {"dtype": "CDROM", "path": ISO}},
                          {"id": 8, "order": 1002, "attributes": {"dtype": "NIC", "type": "VIRTIO", "nic_attach": "bond0",
                                                                  "mac": "00:a0:98:66:00:15", "trust_guest_rx_filters": False}},
                          {"id": 9, "order": 1003, "attributes": dict(live, path="/dev/zvol/backup-pool/pbs-datastore", serial="pt2uzfEL")}]}]
    fake = FakeTrueNAS(vms=today)
    vm = fake.vms[0]
    original = vms.connect
    vms.connect = lambda: fake
    os.environ["TRUENAS_VMS_APPROVED"] = "yes"
    try:
        for argv in (["plan", "pbs"], ["plan", "pbs", "--installed"]):
            code, text = quiet(vms.main, argv)
            assert code == 0 and text.splitlines() == ["pbs: exists (id 2, RUNNING)"], (argv, text)
        assert not fake.methods() & {"vm.device.create", "vm.device.update", "vm.update", "vm.create"}
        vm["status"] = {"state": "STOPPED"}
        code, text = quiet(vms.main, ["start", "pbs"])
        assert code == 0 and vm["status"]["state"] == "RUNNING" and "console: the VM's Serial Shell" in text, text
        # A serial that differs (whatever the VM's state): the manual line with the error and the remedy, exit 1, start
        # refused, nothing changed.
        for state in ("RUNNING", "STOPPED"):
            vm["status"] = {"state": state}
            vm["devices"][0]["attributes"]["serial"] = "PBS-OS"
            fake.calls.clear()
            code, text = quiet(vms.main, ["plan", "pbs"])
            assert code == 1 and ("manual: pbs: device DISK /dev/zvol/app-pool/vms/pbs-os serial is 'PBS-OS', the file says "
                                  f"'LvZQ5aZp'; TrueNAS 25.10.7 does not change a disk's serial after creation ({READ_ONLY})") in text
            assert "record the live serial in services/truenas/vms/pbs.yaml (serial: 'PBS-OS'), then rebuild" in text
            code, text = quiet(vms.main, ["apply", "pbs"])
            assert code == 1 and "nothing applied" in text
            vm["status"] = {"state": "STOPPED"}
            code, text = quiet(vms.main, ["start", "pbs"])
            assert code == 1 and "not started: the plan above" in text
            assert not fake.methods() & {"vm.device.update", "vm.update", "vm.device.create", "vm.start"}
        vm["devices"][0]["attributes"]["serial"] = "LvZQ5aZp"
        # Any other difference of a device stays manual, never changed.
        vm["devices"][0]["attributes"]["type"] = "AHCI"
        fake.calls.clear()
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and "type is 'AHCI', the file says 'VIRTIO'; this tool changes no device setting" in text
        assert "vm.device.update" not in fake.methods()
    finally:
        vms.connect = original
        del os.environ["TRUENAS_VMS_APPROVED"]
    # The rollback (the guide's "Console"): the display re-declared, the VM stopped: the plan shows it to attach (exit 2),
    # apply attaches it with the store's password, the plan is clean again and start goes on. vm.query without the
    # display's password (unobserved live): the plan's "not comparable" line, still exit 0.
    for hidden in (False, True):
        fake = FakeTrueNAS(vms=today, hide_password=hidden)
        vm = fake.vms[0]
        vm["status"] = {"state": "STOPPED"}
        vms.connect = lambda fake=fake: fake
        os.environ["TRUENAS_VMS_APPROVED"] = "yes"
        try:
            with rollback_files(documents):
                code, text = quiet(vms.main, ["plan", "pbs"])
                assert code == 2 and text.splitlines() == [
                    "pbs: exists (id 2, STOPPED)",
                    "  device DISPLAY: to attach (order 1004); password: set from the environment"], text
                code, text = quiet(vms.main, ["apply", "pbs"])
                assert code == 0 and "pbs: attached DISPLAY" in text and DISPLAY_SECRET not in text, text
                (display,) = [d for d in vm["devices"] if d["attributes"]["dtype"] == "DISPLAY"]
                assert display["order"] == 1004 and display["attributes"]["bind"] == "127.0.0.1"
                code, text = quiet(vms.main, ["plan", "pbs", "--installed"])
                expected = ["pbs: exists (id 2, STOPPED)"]
                if hidden:
                    expected.append(f"  device DISPLAY (id {display['id']}): password: not comparable (TrueNAS does not return it)")
                assert code == 0 and text.splitlines() == expected, text
                code, text = quiet(vms.main, ["start", "pbs"])
                assert code == 0 and vm["status"]["state"] == "RUNNING", text
        finally:
            vms.connect = original
            del os.environ["TRUENAS_VMS_APPROVED"]
    # vm.query fails in the read-back right after a disk's creation: said with the state the run leaves, exit 1.
    class FailingReadBack(FakeTrueNAS):
        def call(self, method, *params):
            if method == "vm.query" and any(m == "vm.device.create" for m, _ in self.calls):
                self.calls.append((method, params))
                for error in self.errors:
                    raise error
            return super().call(method, *params)
    for error in (RuntimeError("vm.query: [EFAULT] middleware busy"), TimeoutError("The read operation timed out")):
        fake = FailingReadBack()
        fake.errors = [error]
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and len(fake.vms[0]["devices"]) == 1, (error, text)
        assert (f"pbs: DISK /dev/zvol/app-pool/vms/pbs-os was attached, but its serial could not be read back ({error}); "
                "the remaining devices of this run were not attached: run the plan again, it shows the state") in text
    # The fake refuses a serial change as TrueNAS does; the tool's source never calls vm.device.update.
    try:
        fake.call("vm.device.update", 6, {"attributes": dict(live, serial="PBS-OS")})
        raise AssertionError("a serial change was accepted")
    except RuntimeError as error:
        assert str(error) == READ_ONLY
    # Each serial meets what udev keeps (20 bytes of a virtio serial, characters a by-id name keeps as is).
    # As YAML reads them: `serial:` and `serial: null` (None), `serial: 12345` and `serial: 0x1F` (integers) are refused
    # as pbs-iso.py refuses them; a string of digits is a serial like any other.
    read = [yaml.safe_load(f"serial: {text}")["serial"] for text in ("", "null", "12345", "0x1F", "''")]
    assert read == [None, None, 12345, 31, ""]
    for bad in ("A" * 21, "PBS OS", "PBS/OS", "", "é", *read):
        broken = copy.deepcopy(documents["pbs"])
        broken["devices"][0]["serial"] = bad
        code, text = quiet(vms.validate, "pbs", broken)
        assert code == 1 and "a disk's serial is a quoted string of 1 to 20 characters" in text, bad
    # A serial ending in -part<N> (udev's name of another disk's partition), two disks with one serial: refused.
    for serial in ("LvZQ5aZp-part3", "PBS-part1"):
        broken = copy.deepcopy(documents["pbs"])
        broken["devices"][3]["serial"] = serial
        code, text = quiet(vms.validate, "pbs", broken)
        assert code == 1 and "never ends in -part<N>" in text, serial
    broken = copy.deepcopy(documents["pbs"])
    broken["devices"][3]["serial"] = broken["devices"][0]["serial"]
    code, text = quiet(vms.validate, "pbs", broken)
    assert code == 1 and "two disks have the same serial" in text
    fine = copy.deepcopy(documents["pbs"])
    fine["devices"][3]["serial"] = "PBS-partition"
    assert vms.validate("pbs", fine)
    # Across the VMs of the directory as well.
    other = copy.deepcopy(documents["pbs"])
    other["devices"] = [dict(other["devices"][0], path="/dev/zvol/apps-pool/vms/other")]
    code, text = quiet(vms.unique_serials, {"pbs": documents["pbs"], "other": other})
    assert code == 1 and "serial 'LvZQ5aZp' is also a disk's of pbs.yaml" in text
    assert quiet(vms.unique_serials, {"pbs": documents["pbs"]}) == (None, "")
    digits = copy.deepcopy(documents["pbs"])
    digits["devices"][0]["serial"] = "12345"
    assert vms.validate("pbs", digits)
    assert vms.validate("pbs", copy.deepcopy(documents["pbs"]))


def ensure_lengths():
    """ensure-secrets --hex-chars N: N hexadecimal characters (the display password: 32); the default stays 64."""
    spec = importlib.util.spec_from_file_location("ensure_secrets", ROOT / "scripts/ensure-secrets.py")
    ensure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ensure)
    stored = []

    class Result:
        returncode, stdout, stderr = 0, "", ""

    def fake_run(argv, **kwargs):
        if "set" in argv:
            stored.append(kwargs["input"])
        return Result()

    real_run = subprocess.run  # the module's subprocess is this process's: put it back afterwards
    ensure.subprocess.run = fake_run
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            ensure.main(["--hex-chars", "32", "/truenas", "TRUENAS_VM_DISPLAY_PASSWORD_PBS"])
            ensure.main(["/demo", "OTHER"])
        refusals = [quiet(ensure.main, bad) for bad in (["--hex-chars", "130", "/x", "K"], ["--hex-chars", "31", "/x", "K"],
                                                         ["--hex-chars", "8", "/x", "K"], ["--hex-chars"])]
    finally:
        subprocess.run = real_run
    assert re.fullmatch(r"TRUENAS_VM_DISPLAY_PASSWORD_PBS=[0-9a-f]{32}\n", stored[0]), "32 characters, under SPICE's 60"
    assert re.fullmatch(r"OTHER=[0-9a-f]{64}\n", stored[1]), "the default is unchanged"
    for code, text in refusals:
        assert code == 2 and "--hex-chars takes an even number from 16 to 128" in text, text
    assert len(stored) == 2


def display_password(documents):
    """TrueNAS 25.10.7 requires a display password: from the environment only, never printed, never in Git."""
    assert vms.display_variable("pbs") == "TRUENAS_VM_DISPLAY_PASSWORD_PBS" and vms.display_variable("a-b.c") == "TRUENAS_VM_DISPLAY_PASSWORD_A_B_C"
    saved = os.environ.pop("TRUENAS_VM_DISPLAY_PASSWORD_PBS")
    try:
        # Without it: the display is not attached (manual, naming the variable), nothing at all applied.
        fake = FakeTrueNAS()
        plan = vms.compare(fake, documents)
        assert [d["dtype"] for d in plan.create_devices["pbs"]] == ["DISK", "CDROM", "NIC"]
        assert any("TRUENAS_VM_DISPLAY_PASSWORD_PBS is not set" in line and "make truenas-vms-secrets" in line
                   and "run /truenas --" in line for line in plan.manual)
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and "nothing applied" in text and not fake.methods() & {"vm.create", "vm.device.create"}
    finally:
        os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = saved
    # With it: sent as the display's password, said only as "set from the environment".
    fake = FakeTrueNAS()
    plan = vms.compare(fake, documents)
    assert "  device DISPLAY: to attach (order 1004); password: set from the environment" in plan.lines
    code, text = quiet(vms.apply, fake, documents)
    assert code == 0 and DISPLAY_SECRET not in text and DISPLAY_SECRET not in "\n".join(plan.lines)
    (display,) = [p[0]["attributes"] for m, p in fake.calls if m == "vm.device.create" and p[0]["attributes"]["dtype"] == "DISPLAY"]
    assert display["password"] == DISPLAY_SECRET and display["bind"] == "127.0.0.1"
    assert all("password" not in p[0]["attributes"] for m, p in fake.calls if m == "vm.device.create" and p[0]["attributes"]["dtype"] != "DISPLAY")
    # An error from TrueNAS that repeats the value: redacted.
    class Echo(FakeTrueNAS):
        def call(self, method, *params):
            if method == "vm.device.create" and params[0]["attributes"]["dtype"] == "DISPLAY":
                raise RuntimeError("vm.device.create: [EINVAL] attributes.password" + f": {params[0]['attributes']['password']} is too short")
            return super().call(method, *params)
    code, text = quiet(vms.apply, Echo(), documents)
    assert code == 1 and DISPLAY_SECRET not in text and "is too short" not in text, text
    assert "DISPLAY could not be attached: vm.device.create refused it (EINVAL; fields: attributes.password); TrueNAS's text is not shown" in text
    # Part of the value echoed (a prefix, a suffix): nothing of the server's text is printed, so none of it either.
    for part in (DISPLAY_SECRET[:12], DISPLAY_SECRET[-10:], DISPLAY_SECRET[5:20]):
        class Partial(FakeTrueNAS):
            def call(self, method, *params, part=part):
                if method == "vm.device.create" and params[0]["attributes"]["dtype"] == "DISPLAY":
                    raise RuntimeError(f"vm.device.create: [EINVAL] attributes.password: starts with {part}")
                return super().call(method, *params)
        code, text = quiet(vms.apply, Partial(), documents)
        assert code == 1 and part not in text and "fields: attributes.password" in text, text
    # Another device's refusal keeps TrueNAS's text (no password is in it).
    class NicRefused(FakeTrueNAS):
        def call(self, method, *params):
            if method == "vm.device.create" and params[0]["attributes"]["dtype"] == "NIC":
                raise RuntimeError("vm.device.create: [EINVAL] attributes.mac: MAC in use")
            return super().call(method, *params)
    code, text = quiet(vms.apply, NicRefused(), documents)
    assert code == 1 and "NIC bond0 could not be attached: vm.device.create: [EINVAL] attributes.mac: MAC in use" in text
    # Never in a file: a password key in a VM file is refused.
    document = copy.deepcopy(documents["pbs"])
    next(d for d in document["devices"] if d["dtype"] == "DISPLAY")["password"] = "x"
    code, text = quiet(vms.validate, "pbs", document)
    assert code == 1 and "unknown keys for DISPLAY: password" in text
    # SPICE caps a ticket at 60 characters: a value outside 16 to 60 is refused, naming the variable, never the value.
    for bad in ("x" * 61, "y" * 64, "z" * 15):
        os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = bad
        fake = FakeTrueNAS()
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and "TRUENAS_VM_DISPLAY_PASSWORD_PBS must have 16 to 60 characters" in text and bad not in text
        assert not fake.methods() & {"vm.create", "vm.device.create"}
    for good in ("a" * 16, "b" * 32, "c" * 60):
        os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = good
        assert vms.display_password("pbs") == (good, None)
    os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = DISPLAY_SECRET
    # In the tool's own path /truenas (the VM targets never get /pbs: root password, SSH key): make truenas-vms-secrets
    # creates it when missing and keeps an existing one (ensure-secrets), 32 characters, one per VM with a display.
    makefile = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^truenas-vms-secrets:.*?(?=^\S)", makefile, re.M | re.S).group(0)
    assert 'test "$(TRUENAS_VMS_SECRETS_APPROVED)" = yes' in recipe
    assert "scripts/ensure-secrets.py --hex-chars 32 /truenas $(TRUENAS_VM_DISPLAY_PASSWORDS)" in recipe
    with_display = {vms.display_variable(n) for n, d in documents.items() if any(x["dtype"] == "DISPLAY" for x in d["devices"])}
    assert set(re.search(r"^TRUENAS_VM_DISPLAY_PASSWORDS = (.+)$", makefile, re.M).group(1).split()) == with_display
    assert "TRUENAS_VM_DISPLAY_PASSWORD" not in re.search(r"^pbs-secrets:.*?(?=^\S)", makefile, re.M | re.S).group(0)
    guide = (ROOT / "docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md").read_text()
    assert "run /truenas /pbs --" not in guide and "run /truenas /pbs --" not in makefile
    # An existing display: its password compared for equality only, neither value printed.
    fake = FakeTrueNAS()
    quiet(vms.apply, fake, documents)
    (display_device,) = [d for d in fake.vms[0]["devices"] if d["attributes"]["dtype"] == "DISPLAY"]
    assert display_device["attributes"]["password"] == DISPLAY_SECRET
    plan = vms.compare(fake, documents)
    assert not plan.manual and DISPLAY_SECRET not in "\n".join(plan.lines)
    live_value = "live-display-value-0123456789abcdef"
    display_device["attributes"]["password"] = live_value
    plan = vms.compare(fake, documents)
    assert any("device DISPLAY password: differs from the store" in line for line in plan.manual)
    code, text = quiet(vms.apply, fake, documents)
    assert code == 1 and live_value not in text and DISPLAY_SECRET not in text and "differs from the store" in text
    os.environ.pop("TRUENAS_VM_DISPLAY_PASSWORD_PBS")
    try:
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and "device DISPLAY password: not compared" in text and live_value not in text
    finally:
        os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = DISPLAY_SECRET
    # vm.query without the password itself (null, empty, a mask): "not comparable", a plan line; no manual line, the
    # plan is clean, start is not refused. A value that only looks like a mask in part is compared.
    for hidden in (None, "", "********", "••••••••", "*"):
        display_device["attributes"]["password"] = hidden
        plan = vms.compare(fake, documents)
        assert not plan.manual and not plan.changes(), (hidden, plan.manual)
        assert any(line.endswith("password: not comparable (TrueNAS does not return it)") for line in plan.lines)
    for partial in ("*•*•*•*•", "****a***"):
        display_device["attributes"]["password"] = partial
        plan = vms.compare(fake, documents)
        assert any("differs from the store" in line for line in plan.manual), partial
    display_device["attributes"]["password"] = None
    original_connect = vms.connect
    vms.connect = lambda: fake
    os.environ["TRUENAS_VMS_APPROVED"] = "yes"
    try:
        fake.calls.clear()
        code, text = quiet(vms.main, ["start", "pbs"])
        assert code == 0 and "vm.start" in fake.methods(), text
        fake.vms[0]["status"] = {"state": "STOPPED"}
    finally:
        vms.connect = original_connect
        del os.environ["TRUENAS_VMS_APPROVED"]
    display_device["attributes"]["password"] = DISPLAY_SECRET
    # Every place that prints a live device prints only its type and path: an extra display left alone too.
    fake.vms[0]["devices"].append({"id": 990, "order": 1010, "attributes": {"dtype": "DISPLAY", "type": "SPICE", "password": live_value}})
    plan = vms.compare(fake, documents)
    assert any("DISPLAY (id 990): not in the file (left alone)" in line for line in plan.lines)
    assert live_value not in "\n".join(plan.lines + plan.manual)
    ensure_lengths()


def libvirt_first_use(documents):
    """The first apply on a NAS that never ran a VM, as seen live on 25.10.7: "Failed to connect to libvirt" (nothing
    made), then a vm.create that made the VM but gave no answer in time, then the VM in ERROR for a while."""
    paused = []
    original = vms.pause
    vms.pause = paused.append
    try:
        fake = FakeTrueNAS(creates=("libvirt", "timeout"), error_reads=3)
        code, text = quiet(vms.apply, fake, documents)
        creates = [p for m, p in fake.calls if m == "vm.create"]
        assert len(creates) == 2 and len(fake.vms) == 1, "one VM, never created twice"
        assert paused == [vms.CREATE_PAUSE_SECONDS] * 2
        assert "try 1 of 4: libvirt is not running yet" in text and "try 2 of 4: no answer within 300 s" in text
        assert f"pbs: found (id {fake.vms[0]['id']}): created by an earlier vm.create that gave no answer" in text
        # vm.query before every try: after the refusal (nothing there) and after the timeout (found, not created again).
        methods = [m for m, _ in fake.calls]
        first, second = [i for i, m in enumerate(methods) if m == "vm.create"]
        assert "vm.query" in methods[first + 1:second] and methods[second + 1] == "vm.query"
        # ERROR right after the creation: no device yet, exit 3 (not ready) and the line to run the plan again.
        assert code == 3 and "pbs: libvirt not ready yet: run the plan again" in text and fake.vms[0]["devices"] == []
        assert fake.sock.waited == [("vm.create", 300), ("vm.create", 300)] and fake.sock.timeout == 30, "30 s again after"
        plan = vms.compare(fake, documents)
        assert plan.not_ready == ["pbs"] and "pbs: exists (id 101, ERROR): libvirt not ready yet: run the plan again (if it still says so after ten minutes, look at the VM in the TrueNAS interface: Virtualization → pbs)" in plan.lines
        assert not plan.manual and not plan.create_devices
        # Minutes later: STOPPED, the devices are attached.
        while fake.vms[0].get("_error_reads"):
            fake.call("vm.query")
        code, text = quiet(vms.apply, fake, documents)
        assert code == 0 and len(fake.vms) == 1 and [d["attributes"]["dtype"] for d in fake.vms[0]["devices"]] == ["DISK", "CDROM", "NIC"], text
        # libvirt never comes up: CREATE_ATTEMPTS tries, nothing made, exit 3 with the same advice.
        paused.clear()
        fake = FakeTrueNAS(creates=("libvirt",) * vms.CREATE_ATTEMPTS)
        code, text = quiet(vms.apply, fake, documents)
        assert code == 3 and fake.vms == [] and len(paused) == vms.CREATE_ATTEMPTS - 1
        assert f"not created after {vms.CREATE_ATTEMPTS} tries" in text and "libvirt not ready yet: run the plan again" in text
        # Any other refusal is not retried.
        class Refusing(FakeTrueNAS):
            def call(self, method, *params):
                if method == "vm.create":
                    raise RuntimeError("vm.create: [EINVAL] memory: too much")
                return super().call(method, *params)
        code, text = quiet(vms.apply, Refusing(), documents)
        assert code == 1 and "not created: vm.create: [EINVAL] memory: too much" in text
        # vm.start waits as long, then the socket is back at 30 s.
        os.environ["TRUENAS_VMS_APPROVED"] = "yes"
        start_fake = FakeTrueNAS()
        quiet(vms.apply, start_fake, documents)
        saved_connect = vms.connect
        vms.connect = lambda: start_fake
        try:
            code, text = quiet(vms.main, ["start", "pbs"])
        finally:
            vms.connect = saved_connect
            del os.environ["TRUENAS_VMS_APPROVED"]
        assert code == 0 and start_fake.sock.waited[-1] == ("vm.start", 300) and start_fake.sock.timeout == 30
        # A start TrueNAS refuses (a root-only ISO, say) is said in one line, not a traceback.
        class NoStart(FakeTrueNAS):
            def call(self, method, *params):
                if method == "vm.start":
                    raise RuntimeError(f"vm.start: [EFAULT] Could not open '{ISO}': Permission denied")
                return super().call(method, *params)
        refusing = NoStart()
        quiet(vms.apply, refusing, documents)
        os.environ["TRUENAS_VMS_APPROVED"] = "yes"
        vms.connect = lambda: refusing
        try:
            code, text = quiet(vms.main, ["start", "pbs"])
        finally:
            vms.connect = saved_connect
            del os.environ["TRUENAS_VMS_APPROVED"]
        assert code == 1 and f"pbs: not started: vm.start: [EFAULT] Could not open '{ISO}': Permission denied" in text
    finally:
        vms.pause = original
    # The exporter keeps its 30 s for its own use.
    exporter = (ROOT / "services/observability/truenas-exporter.py").read_text()
    assert "def __init__(self, url, verify=True, timeout=30):" in exporter and "session = Session(URL, VERIFY)" in exporter


def more_paths(documents):
    """The paths the review listed: the last try's timeout (then found, then not), vm.start's timeout, the datastore
    disk's serial after --installed, the serial on a VM in an unknown or SUSPENDED state, a failing vm.query, and a
    serial update the server rejects."""
    paused = []
    original_pause, original_connect = vms.pause, vms.connect
    vms.pause = paused.append
    try:
        last = ("libvirt",) * (vms.CREATE_ATTEMPTS - 1)
        fake = FakeTrueNAS(creates=last + ("timeout",))
        code, text = quiet(vms.apply, fake, documents)
        assert code == 0 and len(fake.vms) == 1 and "pbs: found (id" in text, text
        fake = FakeTrueNAS(creates=last + ("late",))
        code, text = quiet(vms.apply, fake, documents)
        assert code == 3 and fake.vms == [] and f"not created after {vms.CREATE_ATTEMPTS} tries (no answer within 300 s" in text
        # vm.start gives no answer: said in one line, exit 1, the session opened again.
        os.environ["TRUENAS_VMS_APPROVED"] = "yes"

        class SlowStart(FakeTrueNAS):
            def call(self, method, *params):
                if method == "vm.start":
                    raise TimeoutError("The read operation timed out")
                return super().call(method, *params)
        slow = SlowStart()
        quiet(vms.apply, slow, documents)
        vms.connect = lambda: slow
        code, text = quiet(vms.main, ["start", "pbs"])
        assert code == 1 and "pbs: vm.start gave no answer within 300 s (The read operation timed out)" in text
        assert "may have started all the same; run the plan" in text and "Traceback" not in text
        # The datastore disk, attached after the installation, gets a serial of TrueNAS's own: said at once with the
        # remedy (the file records it; configure-pbs.yml derives its path from the file), exit 1, never an update.
        fake = FakeTrueNAS()
        quiet(vms.apply, fake, documents)
        fake.generated_serial = True
        code, text = quiet(vms.apply, fake, documents, True)
        datastore = [d for d in fake.vms[0]["devices"] if d["attributes"].get("path") == "/dev/zvol/backup-pool/pbs-datastore"]
        stored = datastore[0]["attributes"]["serial"]
        assert code == 1 and stored != "pt2uzfEL", text
        assert f"TrueNAS stored serial {stored!r} for DISK /dev/zvol/backup-pool/pbs-datastore, not the 'pt2uzfEL' sent" in text
        assert "vm.device.update" not in fake.methods()
        # A failing vm.query: one line from main, no traceback; a vm.query without answer: not ready, exit 3.
        class Failing(FakeTrueNAS):
            def call(self, method, *params):
                if method == "vm.query":
                    raise RuntimeError("vm.query: [ENOTAUTHENTICATED] Not authenticated")
                return super().call(method, *params)
        vms.connect = lambda: Failing()
        code, text = quiet(vms.main, ["plan", "pbs"])
        assert code == 1 and "truenas-vms: TrueNAS: vm.query: [ENOTAUTHENTICATED] Not authenticated" in text and "Traceback" not in text
        silent = FakeTrueNAS()
        silent.query_timeouts = 1
        vms.connect = lambda: silent
        code, text = quiet(vms.main, ["plan", "pbs"])
        assert code == 3 and "TrueNAS gave no answer" in text and "not ready" in text
    finally:
        vms.pause, vms.connect = original_pause, original_connect
        os.environ.pop("TRUENAS_VMS_APPROVED", None)


def plan_target_exit():
    """make truenas-vms-plan: 0 (nothing to do) and 2 (changes to apply) succeed; 1 (an error, a manual difference)
    and 3 (a VM not ready yet) fail the target with the script's code."""
    recipe = re.search(r"^truenas-vms-plan:.*?(?=^\S|\Z)", (ROOT / "Makefile").read_text(), re.M | re.S).group(0)
    assert "|| true" not in recipe, recipe
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        fake = Path(tmp) / "bin/python"
        fake.parent.mkdir()
        for code in (0, 1, 2, 3):
            fake.write_text(f"#!/bin/sh\nexit {code}\n")
            fake.chmod(0o755)
            result = subprocess.run(["make", "--no-print-directory", "truenas-vms-plan", f"VENV={tmp}"], cwd=ROOT,
                                    capture_output=True, text=True)
            assert (result.returncode == 0) == (code in (0, 2)), (code, result.returncode)
            if code in (1, 3):
                assert f"Error {code}" in result.stderr, result.stderr
    # The script's plan: 3 for a VM not ready, before 2 (changes) and after 1 (manual); 2 for changes alone.
    os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = DISPLAY_SECRET
    original = vms.connect
    try:
        for state_vms, expected in (([], 2), ([{"id": 9, "name": "pbs", "description": vms.MARKER, "devices": [],
                                                 "status": {"state": "ERROR"}}], 3)):
            fake = FakeTrueNAS(vms=state_vms)
            vms.connect = lambda: fake
            code, text = quiet(vms.main, ["plan", "pbs"])
            assert code == expected, (expected, code, text)
        assert "if it still says so after ten minutes" in text
    finally:
        vms.connect = original


def reconnects(documents):
    """After a timeout the session is opened again; vm.query waits as long and its timeout is "not ready"; a create
    refused as already existing or for a missing libvirt domain is followed by a re-read; a VM that appears without
    the marker is named as such."""
    paused = []
    original = vms.pause
    vms.pause = paused.append
    try:
        fake = FakeTrueNAS(creates=("timeout",))
        session = vms.Reconnecting(lambda: fake)
        code, text = quiet(vms.apply, session, documents)
        assert code == 0 and session.reconnects == 1 and len(fake.vms) == 1, text
        assert ("vm.query", ()) in fake.calls and fake.sock.timeout == 30
        # vm.query under load: 300 s too, and its timeout ends the run as "not ready" (exit 3), not a traceback.

        class SlowQuery(FakeTrueNAS):
            def call(self, method, *params):
                if method == "vm.query" and any(m == "vm.create" for m, _ in self.calls):
                    self.calls.append((method, params))
                    raise TimeoutError("The read operation timed out")
                return super().call(method, *params)
        slow = SlowQuery(creates=("libvirt",))
        session = vms.Reconnecting(lambda: slow)
        code, text = quiet(vms.apply, session, documents)
        assert code == 3 and "vm.query gave no answer within 300 s: libvirt not ready yet: run the plan again" in text
        assert session.reconnects == 1 and "Traceback" not in text
        # A create that became visible late: refused as existing, re-read, taken; one VM.
        paused.clear()
        fake = FakeTrueNAS(creates=("late", "exists"))
        code, text = quiet(vms.apply, fake, documents)
        assert code == 0 and len(fake.vms) == 1 and "already exists" in text and "pbs: found (id" in text, text
        # "Libvirt Domain … does not exist" on create: another look, then created.
        fake = FakeTrueNAS(creates=("domain",))
        code, text = quiet(vms.apply, fake, documents)
        assert code == 0 and len(fake.vms) == 1 and "Libvirt Domain for pbs does not exist" in text
        # A VM of that name without the marker appears during the create: said so, never "libvirt not ready".
        fake = FakeTrueNAS(creates=("foreign",))
        code, text = quiet(vms.apply, fake, documents)
        assert code == 1 and "appeared without 'Managed by scripts/truenas-vms.py'" in text and "not ready" not in text
        assert fake.vms[0]["devices"] == [] and fake.vms[0]["description"] == "not ours"
        # The reconnect itself fails (the factory's second call): one line, exit 3, the old session still the one held
        # and closed only by main; no call on a closed session, nothing created.
        class Closable(FakeTrueNAS):
            closed = False

            def call(self, method, *params):
                assert not self.closed, f"{method} on a closed session"
                return super().call(method, *params)

            def close(self):
                self.closed = True
        first = Closable(creates=("timeout",))
        opened = []

        def factory():
            opened.append(1)
            if len(opened) > 1:
                raise TimeoutError("timed out")
            return first
        original_connect = vms.connect
        vms.connect = factory
        os.environ["TRUENAS_VMS_APPROVED"] = "yes"
        try:
            code, text = quiet(vms.main, ["apply", "pbs"])
        finally:
            vms.connect = original_connect
            del os.environ["TRUENAS_VMS_APPROVED"]
        assert code == 3 and "the session could not be opened again after a timeout (timed out)" in text, text
        assert "Traceback" not in text and first.closed and len(opened) == 2
        # A socket error in a call: main says it in one line (exit 1), no traceback.
        class Broken(FakeTrueNAS):
            def call(self, method, *params):
                raise OSError(9, "Bad file descriptor")  # a closed socket, not a ConnectionError
        vms.connect = lambda: Broken()
        try:
            code, text = quiet(vms.main, ["plan", "pbs"])
        finally:
            vms.connect = original_connect
        assert code == 1 and "TrueNAS: the connection failed ([Errno 9] Bad file descriptor)" in text and "Traceback" not in text
    finally:
        vms.pause = original


def start_refusals(documents):
    """start runs the VM's plan first: refused, with the plan's lines, while anything is to create or update, a manual
    line exists or the VM is not ready; a clean plan (the datastore disk still waiting) starts."""
    fake = FakeTrueNAS()
    quiet(vms.apply, fake, documents)
    (vm,) = fake.vms
    disk = vm["devices"][0]
    original = vms.connect
    vms.connect = lambda: fake
    os.environ["TRUENAS_VMS_APPROVED"] = "yes"

    def start():
        fake.calls.clear()
        code, text = quiet(vms.main, ["start", "pbs"])
        return code, text, "vm.start" in fake.methods()

    try:
        disk["attributes"]["serial"] = "PBS-OS"
        code, text, started = start()
        assert code == 1 and not started and "serial is 'PBS-OS', the file says 'LvZQ5aZp'" in text and "not started: the plan above" in text
        disk["attributes"]["serial"] = "LvZQ5aZp"
        removed = vm["devices"].pop()  # the card: to create
        code, text, started = start()
        assert code == 1 and not started and "device NIC bond0: to attach" in text
        vm["devices"].append(removed)
        vm["memory"] = 1024  # a setting to update
        code, text, started = start()
        assert code == 1 and not started and "memory: 1024 -> 4096" in text
        vm["memory"] = 4096
        vm["devices"][1]["attributes"]["path"] = "/mnt/backup-pool/media/template/iso/other.iso"  # manual
        code, text, started = start()
        assert code == 1 and not started and "manual:" in text
        vm["devices"][1]["attributes"]["path"] = ISO
        vm["status"] = {"state": "ERROR"}
        code, text, started = start()
        # Not ready (a VM in ERROR: its plan reads nothing else) refuses with 3; every other refusal above is 1.
        assert code == 3 and not started and "pbs: not started: libvirt not ready yet" in text
        vm["status"] = {"state": "STOPPED"}
        # A DISK or RAW device not in the file: start refuses, naming its path and order; apply leaves it alone.
        for extra in ({"id": 801, "order": 1020, "attributes": {"dtype": "DISK", "path": "/dev/zvol/apps-pool/other",
                                                               "serial": "X"}},
                      {"id": 802, "order": 1021, "attributes": {"dtype": "RAW", "path": "/mnt/apps-pool/raw.img"}}):
            vm["devices"].append(extra)
            code, text, started = start()
            path = extra["attributes"]["path"]
            assert code == 1 and not started, text
            assert f"a disk not in the file is attached ({extra['attributes']['dtype']} {path} (order {extra['order']}))" in text
            code, text = quiet(vms.apply, fake, documents)
            assert code == 0 and extra in vm["devices"] and "not in the file (left alone)" in text
            vm["devices"].remove(extra)
        # Other extra device types (a second NIC, a display) stay "left alone" and do not stop the start; a display's
        # attributes are never printed.
        vm["devices"].append({"id": 803, "order": 1022, "attributes": {"dtype": "NIC", "type": "VIRTIO", "nic_attach": "br1"}})
        vm["devices"].append({"id": 804, "order": 1023, "attributes": {"dtype": "DISPLAY", "type": "SPICE", "password": "x" * 20}})
        code, text, started = start()
        assert code == 0 and started and vm["status"]["state"] == "RUNNING", text
        assert "x" * 20 not in text
    finally:
        vms.connect = original
        del os.environ["TRUENAS_VMS_APPROVED"]


def guide_iso_steps():
    """The guide's ISO copies: the prepared ISO (root's password hash) never ends up readable by others: our own file at
    that name removed first (scp keeps an existing file's mode), 0600 after the copy, "600 0" a stop condition, and the
    only 0644 is the official ISO's (step 4); the fallback is chown and 0400."""
    text = (ROOT / "docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md").read_text()
    step2 = text[text.index("# 2. The prepared ISO"):text.index("# 3. The VM without its datastore disk")]
    remove = step2.index("ssh root@192.168.0.10 rm -f /mnt/pve/media/template/iso/pbs-installer.iso")
    copy_at = step2.index("scp .local/pbs/pbs-installer.iso root@192.168.0.10:/mnt/pve/media/template/iso/pbs-installer.iso")
    restrict = step2.index("chmod 0600 /mnt/pve/media/template/iso/pbs-installer.iso")
    assert remove < copy_at < restrict and '"600 0" is a stop' in step2.replace("\n#    ", " ")
    assert "chmod 0644" not in step2
    step3 = text[text.index("# 3. The VM without its datastore disk"):text.index("# 4. Installed and powered off")]
    assert "chmod 0400" in step3 and "chown <uid>:<gid>" in step3 and "chmod 0644" not in step3
    step4 = text[text.index("# 4. Installed and powered off"):text.index("# 5. Attach the datastore disk")]
    assert "scp .local/pbs/proxmox-backup-server_4.2-1.iso" in step4 and "chmod 0644" in step4
    assert "never widened to 0644" in text
    # The guide reads make's lines right (1 and 3 are make's "Error 1"/"Error 3"; 2 is a plan's success) and states
    # the serial as the product has it: read-only after creation, never set in the TrueNAS interface.
    assert "Error 3" in text and "Error 1" in text
    assert "vm.device.update: [EINVAL] attributes.serial: This field is read-only." in flat_text(text)
    assert "set it in the TrueNAS interface" not in text and "Serial)" not in text and "serial to set" not in text
    assert "PBS-OS" not in text.replace("(it selected\n#    PBS-OS", "").replace("(it selected PBS-OS", "")
    # Step 2: the ISO prepared again (its filter follows the file), copied, mode and both checksums checked.
    step2 = text[text.index("# 2. The prepared ISO"):text.index("# 3. The VM without its datastore disk")]
    assert "grep '^filter.ID_SERIAL' .local/pbs/answer.toml" in step2 and 'filter.ID_SERIAL = "LvZQ5aZp"' in step2
    assert "rm -f /mnt/pve/media/template/iso/pbs-installer.iso" in step2 and '"600 0"' in step2 and "same hex twice" in step2
    # Step 3: the exact plan of a VM with its system disk only (the datastore disk waiting, no display: #753), and the
    # fresh NAS.
    step3 = text[text.index("# 3. The VM without its datastore disk"):text.index("# 4. Installed and powered off")]
    assert ("#      pbs: exists (id 2, STOPPED)\n"
            "#        device DISK /dev/zvol/backup-pool/pbs-datastore: attached after the installation (run again with --installed)\n") in step3
    assert "TrueNAS stored serial 'X' for DISK /dev/zvol/app-pool/vms/pbs-os, not the 'LvZQ5aZp' sent" in step3
    assert "DISPLAY" not in step3 and "TRUENAS_VM_DISPLAY_PASSWORD" not in step3, "no display to attach or to watch"
    assert "exits 0 (nothing to do), 2 (changes to apply: the plan's other success), 3 (a VM not ready" in text.replace("\n", " ")
    assert "`make truenas-vms-plan` succeeds on 0 and 2" in text
    # The console is the serial one (#753): the host key's second channel in step 6, and in the evidence list.
    step6 = text[text.index("# 6. Pin the host key"):text.index("# 7. Record the installed version")]
    assert "Serial Shell" in step6 and "display" not in step6
    assert "the serial console's login screen in step 6" in flat_text(text) and "display password in step 3" not in flat_text(text)
    # Apply's exit 1 for changes left, start's 3 only for "not ready" alone; no "Error 2 for an apply".
    flat = " ".join(text.split())
    assert "apply uses 3 for \"not ready\" too, and 1 when changes are left after it" in flat
    assert "start uses 3 when \"not ready\" is its only reason to refuse" in flat
    assert "for an apply that left changes" not in flat and "apply and start use 3" not in flat
    assert "the shape `vm.device.update` accepts (its `accepts` was" not in text
    step5 = text[text.index("# 5. Attach the datastore disk"):text.index("# 6. Pin the host key")]
    # Step 5 reads the datastore disk's stored serial (the plan after --installed) before make pbs-configure.
    assert "not the\n#    'PBS-DATASTORE' sent" in step5 and 'prints exactly "pbs: exists (id N, STOPPED)" (exit 0)' in step5
    assert "not comparable" not in step5
    # A stale ISO is caught by nothing in the code: step 3's last commands before the start are the filter's grep and
    # the checksum of the NAS copy against the local ISO, and every remedy that changes the serial repeats step 2, in bold.
    start = step3.index("make truenas-vms-start")
    last = step3[step3.rindex("make truenas-vms-plan"):start]
    assert last.index("**The last check before the start") < last.index("grep '^filter.ID_SERIAL' .local/pbs/answer.toml") \
        < last.index("ssh root@192.168.0.10 sha256sum /mnt/pve/media/template/iso/pbs-installer.iso") \
        < last.index("sha256sum .local/pbs/pbs-installer.iso") and "**repeat step 2 first**" in last
    assert step3.count('**repeat step 2 (make pbs-iso, the\n#    copy, "600 0", both checksums)**') + \
        step3.count('**repeat step 2 (make pbs-iso, the copy, "600 0",\n#    both checksums)**') == 2
    assert step5.count("make truenas-vms-plan TRUENAS_VMS=pbs TRUENAS_VMS_INSTALLED=yes") == 2
    assert step5.rindex("make truenas-vms-plan") < step5.index("make truenas-vms-start")


def foreign(documents):
    """A VM of the same name that this tool did not create (NetBox still records an old "pbs" on TrueNAS)."""
    old = {"id": 5, "name": "pbs", "description": "the old backup server", "memory": 2048, "status": {"state": "STOPPED"},
           "devices": [{"id": 50, "order": 1000, "attributes": {"dtype": "DISK", "path": "/dev/zvol/tank/old-pbs"}}]}
    fake = FakeTrueNAS(vms=[old], zvols=("app-pool/vms/pbs-os", "backup-pool/pbs-datastore", "tank/old-pbs"))
    plan = vms.compare(fake, documents)
    assert plan.foreign == ["pbs"] and not plan.changes() and any("--adopt" in line for line in plan.manual)
    code, text = quiet(vms.apply, fake, documents)
    assert code == 1 and not fake.methods() & {"vm.update", "vm.create", "vm.device.create"}, "nothing taken over"
    assert fake.vms[0]["memory"] == 2048 and len(fake.vms[0]["devices"]) == 1
    os.environ["TRUENAS_VMS_APPROVED"] = "yes"
    original = vms.connect
    vms.connect = lambda: fake
    try:
        code, text = quiet(vms.main, ["start", "pbs"])
        assert code == 1 and "not managed here" in text and fake.vms[0]["status"]["state"] == "STOPPED"
        code, text = quiet(vms.main, ["plan", "pbs"])
        assert code == 1 and "not managed here" in text
        # --adopt: the settings, the marker and the missing devices; its own disk stays (left alone, never removed).
        code, text = quiet(vms.main, ["apply", "pbs", "--adopt"])
        assert code == 0, text
        assert fake.vms[0]["description"].endswith(vms.MARKER) and fake.vms[0]["memory"] == 4096
        assert [d["attributes"].get("path") for d in fake.vms[0]["devices"]][0] == "/dev/zvol/tank/old-pbs"
        # Adopted: managed from now on, without the flag.
        assert not vms.compare(fake, documents).manual
    finally:
        vms.connect = original
        del os.environ["TRUENAS_VMS_APPROVED"]


def refusals(documents):
    # A disk another VM uses is never attached.
    other = {"id": 3, "name": "old", "status": {"state": "STOPPED"},
             "devices": [{"id": 30, "order": 1000, "attributes": {"dtype": "DISK", "path": "/dev/zvol/app-pool/vms/pbs-os"}}]}
    code, text = quiet(vms.compare, FakeTrueNAS(vms=[other]), documents)
    assert code == 1 and "is a disk of the VM old" in text
    # The zvols come from the storage file (TASK-065); this tool creates none.
    code, text = quiet(vms.compare, FakeTrueNAS(zvols=("backup-pool/pbs-datastore",)), documents)
    assert code == 1 and "app-pool/vms/pbs-os is not a zvol" in text
    # The ISO must be on the NAS first.
    code, text = quiet(vms.compare, FakeTrueNAS(files=()), documents)
    assert code == 1 and "does not exist on the NAS" in text
    # An interface a VM may not use.
    variant = copy.deepcopy(documents)
    next(d for d in variant["pbs"]["devices"] if d["dtype"] == "NIC")["nic_attach"] = "br9"
    code, text = quiet(vms.compare, FakeTrueNAS(), variant)
    assert code == 1 and "br9 is not an interface" in text
    # File validation: unknown settings, a disk that is not a zvol, a disk declared twice, a wrong name.
    for change, message in ((lambda d: d.update(colour="red"), "unknown settings: colour"),
                            (lambda d: d["devices"][0].update(path="/mnt/tank/disk.img"), "existing zvol"),
                            (lambda d: d["devices"].append(dict(d["devices"][0])), "declared twice"),
                            (lambda d: d.update(name="other"), "the file's name"),
                            (lambda d: d["devices"][0].update(attach="sometimes"), "attach is always or after-install"),
                            (lambda d: d["devices"].append({"dtype": "PCI", "pptdev": "x"}), "dtype must be one of"),
                            (lambda d: d.update(description="no marker"), "description must end with")):
        document = copy.deepcopy(documents["pbs"])
        change(document)
        code, text = quiet(vms.validate, "pbs", document)
        assert code == 1 and message in text, (message, text)


def gates():
    script = [sys.executable, str(ROOT / "scripts/truenas-vms.py")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRUENAS_")}
    for command in (["apply"], ["start", "pbs"]):
        refused = subprocess.run(script + command, capture_output=True, text=True, env=env)
        assert refused.returncode == 1 and "TRUENAS_VMS_APPROVED=yes" in refused.stderr, command
    no_key = subprocess.run(script + ["plan"], capture_output=True, text=True, env=env)
    assert no_key.returncode == 1 and "TRUENAS_API_KEY" in no_key.stderr
    source = (ROOT / "scripts/truenas-vms.py").read_text()
    called = set(re.findall(r'(?:session\.call|long_call)\((?:session, )?"([a-z_.]+)"', source))
    assert called == {"vm.query", "vm.create", "vm.update", "vm.device.create", "vm.device.disk_choices",
                      "vm.device.nic_attach_choices", "filesystem.stat", "vm.start"}, called
    # A disk's serial is read-only after creation (25.10.7): the tool never calls vm.device.update, in any form.
    assert "vm.device.update" not in called and not re.search(r'call\([^)]*"vm\.device\.update"', source)
    assert not re.search(r"\.delete|\.stop|poweroff", source), "never deletes or stops"
    # Every method called is one of the installed API's, and each vm.* one has its schema in the fixture.
    assert called <= set(API["method_names"]), called - set(API["method_names"])
    # The fixture holds what the tool calls, and vm.device.update for the fake's refusal of a serial.
    assert {m for m in called if m.startswith("vm.")} | {"vm.device.update"} == set(API["methods"])
    makefile = (ROOT / "Makefile").read_text()
    for target in ("truenas-vms-apply", "truenas-vms-start"):
        recipe = re.search(rf"^{target}:.*?(?=^\S)", makefile, re.M | re.S).group(0)
        assert 'test "$(TRUENAS_VMS_APPROVED)" = yes' in recipe, target
        refused = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True, env=env)
        assert refused.returncode != 0 and "TRUENAS_VMS_APPROVED" in refused.stderr, target


def main():
    os.environ["TRUENAS_VM_DISPLAY_PASSWORD_PBS"] = DISPLAY_SECRET
    documents = committed()
    installed(documents)
    # The installation (a fresh NAS, a reinstallation): the files with the guide's CD-ROM declared again.
    installing = for_installation(documents)
    with vm_files(installing):
        lifecycle(installing)
        serials(installing)
        display_password(with_display(installing))
        libvirt_first_use(installing)
        start_refusals(installing)
        reconnects(installing)
        plan_target_exit()
        not_ready_names()
        more_paths(installing)
        foreign(installing)
        refusals(installing)
    guide_iso_steps()
    gates()
    print("PASS: the PBS file, the installed VM without its CD-ROM, create and update without deletion, the datastore "
          "disk only after the installation, a VM not created here left alone unless adopted, no apply with manual "
          "differences, refusals, gates, API methods")


if __name__ == "__main__":
    main()
