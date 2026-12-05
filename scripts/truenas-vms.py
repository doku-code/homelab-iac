#!/usr/bin/env python3
"""The virtual machines of the NAS as files (TASK-066): services/truenas/vms/<name>.yaml is what TrueNAS should run.

  plan [vm…]     compare the files with TrueNAS; exit 2 when something would change, 1 when something differs
                 that this tool cannot change (it says what to do instead)
  apply [vm…]    create the VMs and devices that are missing and update VM settings (TRUENAS_VMS_APPROVED=yes);
                 refused while the plan lists a manual difference
  start <vm>     start a VM that has a file (TRUENAS_VMS_APPROVED=yes); its autostart covers every later boot

A device marked `attach: after-install` (a disk the installer must never see) is attached only when the run says
the installation is over: --installed (make … TRUENAS_VMS_INSTALLED=yes).

A VM this tool manages carries MARKER in its description (each file's description ends with it, so a VM it creates
has it). A VM of the same name without it (an older one, someone else's) is left alone and blocks the run, unless
--adopt says to take it over (make … TRUENAS_VMS_ADOPT=yes): the next update writes the marker.

Never deletes a VM or a device, never touches a VM without a file, never attaches a disk another VM uses, and only
calls the methods of the installed API (TrueNAS 25.10.7: .reference/truenas-api-25.10.7.json, and vm.device.update,
listed live by core.get_methods on 2026-12-05). A disk is created with the file's serial; a disk whose serial differs
(TrueNAS 25.10.7 stored a generated one on the first live run) is corrected through vm.device.update, only while the VM
is stopped ("serial to set"; otherwise manual). Every other device difference is reported as manual, with what to
change in the TrueNAS interface: this tool changes no other device setting, and the run ends with 1 until it matches.
Environment: TRUENAS_API_KEY, TRUENAS_URL and TRUENAS_VERIFY as for services/observability/truenas-exporter.py.
"""
import argparse
import importlib.util
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
VMS = ROOT / "services/truenas/vms"
# What vm.update accepts (the rest of vm.create is fixed at creation).
UPDATABLE = {"command_line_args", "cpu_mode", "cpu_model", "name", "description", "vcpus", "cores", "threads", "cpuset",
             "nodeset", "enable_cpu_topology_extension", "pin_vcpus", "suspend_on_snapshot", "trusted_platform_module",
             "memory", "min_memory", "hyperv_enlightenments", "bootloader", "autostart", "hide_from_msr",
             "ensure_display_device", "time", "shutdown_timeout", "arch_type", "machine_type", "uuid"}
CREATE_ONLY = {"bootloader_ovmf", "enable_secure_boot"}
DEVICE_KEYS = {
    "DISK": {"path", "type", "serial", "iotype", "logical_sectorsize", "physical_sectorsize"},
    "CDROM": {"path"},
    "NIC": {"type", "nic_attach", "mac", "trust_guest_rx_filters"},
    "DISPLAY": {"type", "resolution", "bind", "web", "port", "web_port"},
}
OWN_KEYS = {"dtype", "order", "attach"}
MARKER = "Managed by scripts/truenas-vms.py"


def die(message, code=1):
    print(f"truenas-vms: {message}", file=sys.stderr)
    sys.exit(code)


def connect():
    """The WebSocket client lives with the exporter, which must stay a single file."""
    os.environ.setdefault("TRUENAS_VERIFY", "false")  # the certificate TrueNAS was installed with
    if not os.environ.get("TRUENAS_API_KEY"):
        die("set TRUENAS_API_KEY in the environment (scripts/secrets.py run /truenas -- …)")
    spec = importlib.util.spec_from_file_location("truenas_exporter", ROOT / "services/observability/truenas-exporter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.connect()


def validate(name, document):
    """A file names its VM, uses only the settings and devices this tool knows, and declares each disk once."""
    problems = []
    if document.get("name") != name:
        problems.append(f"name must be {name!r}, the file's name")
    unknown = set(document) - UPDATABLE - CREATE_ONLY - {"devices"}
    if unknown:
        problems.append(f"unknown settings: {', '.join(sorted(unknown))}")
    if not isinstance(document.get("memory"), int):
        problems.append("memory (MiB) is required")
    if not str(document.get("description", "")).endswith(MARKER):
        problems.append(f"description must end with {MARKER!r} (how this tool knows its own VMs)")
    paths = []
    for index, device in enumerate(document.get("devices") or []):
        dtype = device.get("dtype")
        if dtype not in DEVICE_KEYS:
            problems.append(f"devices[{index}]: dtype must be one of {', '.join(sorted(DEVICE_KEYS))}")
            continue
        extra = set(device) - DEVICE_KEYS[dtype] - OWN_KEYS
        if extra:
            problems.append(f"devices[{index}]: unknown keys for {dtype}: {', '.join(sorted(extra))}")
        if device.get("attach", "always") not in ("always", "after-install"):
            problems.append(f"devices[{index}]: attach is always or after-install")
        if dtype in ("DISK", "CDROM") and not device.get("path"):
            problems.append(f"devices[{index}]: a {dtype} names its path")
        if dtype == "DISK":
            if not str(device.get("path", "")).startswith("/dev/zvol/"):
                problems.append(f"devices[{index}]: a disk is an existing zvol (/dev/zvol/…); this tool creates none")
            paths.append(device.get("path"))
        if dtype == "CDROM" and not str(device.get("path", "")).startswith("/mnt/"):
            problems.append(f"devices[{index}]: a CD-ROM image lies under /mnt/")
    if len(paths) != len(set(paths)):
        problems.append("a disk is declared twice")
    if problems:
        die(f"{name}.yaml: " + "; ".join(problems))
    return document


def load(names):
    documents = {path.stem: validate(path.stem, yaml.safe_load(path.read_text())) for path in sorted(VMS.glob("*.yaml"))}
    unknown = set(names) - set(documents)
    if unknown:
        die(f"no file for {', '.join(sorted(unknown))} in {VMS.relative_to(ROOT)}")
    return {name: document for name, document in documents.items() if not names or name in names}


def attributes(device):
    """The device's own attributes, in the shape of vm.device.create."""
    return {key: value for key, value in device.items() if key not in OWN_KEYS} | {"dtype": device["dtype"]}


def live_dtype(device):
    return device.get("attributes", {}).get("dtype") or device.get("dtype")


def match(wanted, live):
    """Pairs each device of the file with a live one: a disk by its path, the others by their rank in their type."""
    pairs, used, ranks = [], set(), {}
    for device in wanted:
        if device["dtype"] == "DISK":
            found = [d for d in live if live_dtype(d) == "DISK" and d["attributes"].get("path") == device["path"]]
        else:
            rank = ranks[device["dtype"]] = ranks.get(device["dtype"], -1) + 1
            same = sorted((d for d in live if live_dtype(d) == device["dtype"]), key=lambda d: d["id"])
            found = same[rank:rank + 1]
        pairs.append((device, found[0] if found else None))
        used.update(d["id"] for d in found[:1])
    return pairs, [d for d in live if d["id"] not in used]


def describe(device):
    attrs = device.get("attributes", device)
    return f"{live_dtype(device) or attrs.get('dtype')} {attrs.get('path') or attrs.get('nic_attach') or ''}".strip()


class Plan:
    def __init__(self):
        self.create_vm, self.update_vm, self.create_devices, self.update_devices = {}, {}, {}, {}
        self.waiting, self.manual, self.lines, self.foreign = {}, [], [], []

    def changes(self):
        return bool(self.create_vm or self.update_vm or self.create_devices or self.update_devices)


def managed(vm):
    return MARKER in (vm.get("description") or "")


def compare(session, documents, installed=False, adopt=False):
    vms = {vm["name"]: vm for vm in session.call("vm.query")}
    in_use = {d["attributes"].get("path"): vm["name"] for vm in vms.values() for d in vm.get("devices", [])
              if live_dtype(d) == "DISK"}
    plan = Plan()
    disks = nics = None
    for name, document in documents.items():
        settings = {key: value for key, value in document.items() if key != "devices"}
        wanted = document.get("devices") or []
        vm = vms.get(name)
        out = plan.lines.append
        if vm is None:
            if installed and any(device.get("attach") == "after-install" for device in wanted):
                die(f"{name}: --installed for a VM that does not exist yet; create it and install it first")
            plan.create_vm[name] = settings
            pairs, extra = [(device, None) for device in wanted], []
            out(f"{name}: to create ({settings['vcpus'] if 'vcpus' in settings else 1} vCPU, {settings['memory']} MiB)")
        elif not managed(vm) and not adopt:
            # Same name, not ours (no marker): nothing is changed or attached; the run stops until someone decides.
            plan.foreign.append(name)
            plan.manual.append(f"{name}: a VM of this name exists (id {vm['id']}) without {MARKER!r} in its "
                               "description; left alone. Rename or remove it in TrueNAS, or take it over with --adopt "
                               "(TRUENAS_VMS_ADOPT=yes) after checking its disks")
            out(f"{name}: exists (id {vm['id']}) and is not managed here (left alone)")
            continue
        else:
            changed = {key: value for key, value in settings.items() if key in UPDATABLE and vm.get(key) != value}
            fixed = {key: value for key, value in settings.items() if key in CREATE_ONLY and vm.get(key) != value}
            out(f"{name}: exists (id {vm['id']}, {vm.get('status', {}).get('state', 'state unknown')})"
                + ("" if managed(vm) else "; adopted: the description takes the marker"))
            for key, value in changed.items():
                out(f"  {key}: {vm.get(key)!r} -> {value!r}")
            if changed:
                plan.update_vm[name] = (vm["id"], changed)
            for key, value in fixed.items():
                plan.manual.append(f"{name}: {key} is {vm.get(key)!r}, the file says {value!r}; fixed at creation, "
                                   "change it in the TrueNAS interface or the file")
            pairs, extra = match(wanted, vm.get("devices", []))
        for device, live in pairs:
            if live is not None:
                differs = {key: (live["attributes"].get(key), value) for key, value in device.items()
                           if key not in OWN_KEYS and live["attributes"].get(key) != value}
                if "order" in device and live.get("order") != device["order"]:
                    differs["order"] = (live.get("order"), device["order"])
                if device["dtype"] == "DISK" and "serial" in differs:
                    now, then = differs.pop("serial")
                    state = vm.get("status", {}).get("state")
                    if state == "STOPPED":
                        # The whole attribute set as TrueNAS holds it, with the file's serial: nothing else changes.
                        attrs = dict(live["attributes"], serial=then)
                        plan.update_devices.setdefault(name, []).append((live["id"], attrs, device))
                        out(f"  device {describe(device)} (id {live['id']}): serial to set ({now!r} -> {then!r})")
                    else:
                        plan.manual.append(f"{name}: device {describe(device)} serial is {now!r}, the file says {then!r}; "
                                           f"this tool sets it only while the VM is stopped (it is {state or 'in an unknown state'}): "
                                           "stop the VM, then apply")
                for key, (now, then) in differs.items():
                    plan.manual.append(f"{name}: device {describe(device)} {key} is {now!r}, the file says {then!r}; this "
                                       "tool changes no device setting but a disk's serial: edit it in the TrueNAS interface")
                continue
            if device.get("attach") == "after-install" and not installed:
                plan.waiting.setdefault(name, []).append(device)
                out(f"  device {describe(device)}: attached after the installation (run again with --installed)")
                continue
            if device.get("attach") == "after-install" and vm is not None and vm.get("status", {}).get("state") != "STOPPED":
                die(f"{name}: stop the VM before {describe(device)} is attached (the installer powers it off when done)")
            if device["dtype"] == "DISK":
                if in_use.get(device["path"]) not in (None, name):
                    die(f"{name}: {device['path']} is a disk of the VM {in_use[device['path']]}; refused")
                disks = disks if disks is not None else session.call("vm.device.disk_choices")
                if device["path"] not in disks and device["path"].removeprefix("/dev/zvol/") not in disks:
                    die(f"{name}: {device['path']} is not a zvol TrueNAS offers for a VM (it is created by the storage "
                        "file, make truenas-storage-apply, TASK-065)")
            if device["dtype"] == "CDROM":
                try:
                    session.call("filesystem.stat", device["path"])
                except RuntimeError:
                    die(f"{name}: {device['path']} does not exist on the NAS (prepare it: scripts/pbs-iso.py)")
            if device["dtype"] == "NIC" and device.get("nic_attach"):
                nics = nics if nics is not None else session.call("vm.device.nic_attach_choices")
                if device["nic_attach"] not in nics:
                    die(f"{name}: {device['nic_attach']} is not an interface a VM may use ({', '.join(sorted(nics))})")
            plan.create_devices.setdefault(name, []).append(device)
            out(f"  device {describe(device)}: to attach" + (f" (order {device['order']})" if "order" in device else ""))
        for live in extra:
            out(f"  device {describe(live)} (id {live['id']}): not in the file (left alone)")
    for name in sorted(set(vms) - {path.stem for path in VMS.glob("*.yaml")}):
        plan.lines.append(f"{name}: runs on TrueNAS without a file here (left alone)")
    for line in plan.manual:
        plan.lines.append(f"  manual: {line}")
    return plan


def set_serials(session, plan):
    """The disks whose serial differs, on stopped VMs: vm.device.update with the attributes as read and the file's
    serial, then read back (TrueNAS must have kept it)."""
    for name, updates in plan.update_devices.items():
        for device_id, attrs, device in updates:
            session.call("vm.device.update", device_id, {"attributes": attrs})
            (kept,) = [d for vm in session.call("vm.query") if vm["name"] == name for d in vm.get("devices", [])
                       if d["id"] == device_id] or [{}]
            if kept.get("attributes", {}).get("serial") != attrs["serial"]:
                die(f"{name}: TrueNAS did not keep serial {attrs['serial']!r} on {describe(device)} (it reads "
                    f"{kept.get('attributes', {}).get('serial')!r}): set it in the TrueNAS interface (the VM's devices, "
                    "the disk, Serial) and run the plan again")
            print(f"{name}: set the serial of {describe(device)} to {attrs['serial']!r}")


def apply(session, documents, installed=False, adopt=False):
    plan = compare(session, documents, installed, adopt)
    print("\n".join(plan.lines))
    if plan.manual:
        print("truenas-vms: nothing applied: resolve the manual differences first (the plan lists them)", file=sys.stderr)
        return 1
    ids = {}
    for name, settings in plan.create_vm.items():
        ids[name] = session.call("vm.create", settings)["id"]
        print(f"{name}: created (id {ids[name]})")
    for name, (vm_id, changed) in plan.update_vm.items():
        session.call("vm.update", vm_id, changed)
        print(f"{name}: updated {', '.join(sorted(changed))} (a running VM takes it at its next start)")
    set_serials(session, plan)
    if plan.create_devices:
        vms = {vm["name"]: vm["id"] for vm in session.call("vm.query")}
        for name, devices in plan.create_devices.items():
            for device in devices:
                payload = {"vm": ids.get(name, vms.get(name)), "attributes": attributes(device)}
                if "order" in device:
                    payload["order"] = device["order"]
                session.call("vm.device.create", payload)
                print(f"{name}: attached {describe(device)}")
    left = compare(session, documents, installed, adopt)
    if left.update_devices and not (left.manual or left.create_vm or left.update_vm or left.create_devices):
        # A disk just created with a serial TrueNAS replaced (seen on 25.10.7): the VM is still stopped, set it now.
        set_serials(session, left)
        left = compare(session, documents, installed, adopt)
    return 1 if left.changes() or left.manual else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "apply", "start"))
    parser.add_argument("vms", nargs="*")
    parser.add_argument("--installed", action="store_true", help="attach the devices marked attach: after-install")
    parser.add_argument("--adopt", action="store_true", help=f"take over a VM of the same name without {MARKER!r}")
    args = parser.parse_args(argv)
    if args.command in ("apply", "start") and os.environ.get("TRUENAS_VMS_APPROVED") != "yes":
        die("read the plan first, then approve with TRUENAS_VMS_APPROVED=yes")
    if args.command == "start" and len(args.vms) != 1:
        die("usage: truenas-vms.py start <vm>")
    documents = load(args.vms)
    session = connect()
    try:
        if args.command == "plan":
            plan = compare(session, documents, args.installed, args.adopt)
            print("\n".join(plan.lines))
            return 1 if plan.manual else 2 if plan.changes() else 0
        if args.command == "apply":
            return apply(session, documents, args.installed, args.adopt)
        (name,) = args.vms
        (vm,) = [vm for vm in session.call("vm.query") if vm["name"] == name] or die(f"{name}: not on TrueNAS; apply first")
        if not managed(vm):
            die(f"{name}: the VM of this name is not managed here (no {MARKER!r}); not started")
        session.call("vm.start", vm["id"])
        print(f"{name}: started (console: the VM's display in the TrueNAS interface)")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main())
