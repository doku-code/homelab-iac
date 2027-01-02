#!/usr/bin/env python3
"""TASK-053: scripts/netbox-sync.py on doku-netbox gives what the script gave before it delegated to the package.

Offline: an in-memory NetBox, synthetic Proxmox snapshots, host facts, a tunnel member's report and a saved
OpenTofu plan. No NetBox, Proxmox or credential is needed.

  tests/netbox-equivalence.py                      compare scripts/netbox-sync.py with the golden file
  tests/netbox-equivalence.py --write              write the golden file from the script before TASK-053
                                                   (tests/fixtures/netbox/netbox-sync-d846c79.py)
  tests/netbox-equivalence.py --differences [--accept NAME ...]
                                                   print the differences; write them to the differences file only
                                                   when every new or changed one is named with --accept

The golden file (tests/fixtures/netbox/golden.json) is what the script printed and wrote before it used the
package; it is never edited by hand. It records the SHA-256 of the script it was written from: the test checks it
against `git show d846c79:scripts/netbox-sync.py` when the history is there, and against the vendored copy
tests/fixtures/netbox/netbox-sync-d846c79.py always, and writes the golden results again from that copy to prove
they are its own. Both scripts read the inventory the golden file was written from,
tests/fixtures/netbox/inventory-50beb8a/inventory.yaml (services/netbox/inventory.yaml of 50beb8a839, SHA-256 checked
the same way), never the live one: an edit to services/netbox/inventory.yaml changes nothing here (TASK-123). Every way the delegated script differs from it is listed in tests/fixtures/netbox/differences.json
(reviewed, committed): the test fails when a difference appears that the file does not list, or when a listed one
disappears.
"""
import contextlib
import copy
import datetime
import hashlib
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
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/netbox"
GOLDEN = FIXTURES / "golden.json"
DIFFERENCES = FIXTURES / "differences.json"
BEFORE_COMMIT = "d846c79"
BEFORE = FIXTURES / f"netbox-sync-{BEFORE_COMMIT}.py"  # scripts/netbox-sync.py at that commit, byte for byte
URL = "https://netbox.doku-lab.net"
# The inventory the golden file was written from (TASK-123): services/netbox/inventory.yaml of the commit that wrote
# golden.json, byte for byte, never the live file, so an inventory edit cannot change the results. Both scripts and the
# scenarios below read it. The file keeps its name, which the results quote ("inventory.yaml").
INVENTORY_COMMIT = "50beb8a839"
INVENTORY = FIXTURES / "inventory-50beb8a/inventory.yaml"
INVENTORY_SHA256 = "782ccbab174e03a5ac9cf20c687b01af442e2ef5083f2a2d08496e56988d91fd"


def vendored(path, digest, commit, source):
    """A vendored input: its SHA-256 always, and Git's copy at <commit> when the history is there."""
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == digest, \
        f"{path.relative_to(ROOT)} is not the file the golden results were written from (SHA-256 {digest})"
    try:
        shown = subprocess.run(["git", "show", f"{commit}:{source}"], cwd=ROOT, capture_output=True, timeout=30)
    except OSError:
        shown = None
    if shown is not None and shown.returncode == 0:
        assert shown.stdout == data, f"{path.relative_to(ROOT)} is not {source} of {commit}"
        return data, f"against git show {commit}"
    return data, "against the vendored copy (no Git history here)"


SEED = yaml.safe_load(vendored(INVENTORY, INVENTORY_SHA256, INVENTORY_COMMIT, "services/netbox/inventory.yaml")[0])


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    # No __pycache__ beside the vendored script or in scripts/: the test writes nothing into the checkout (CI runs it
    # beside other steps).
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = written
    # A copy of the script kept outside scripts/ runs as if it were in this repository; both read the vendored inventory.
    module.ROOT, module.SEED = ROOT, INVENTORY
    return module


# ───────────────────────── an in-memory NetBox ─────────────────────────

class FakeNetBox:
    """Stores what is posted and filters as NetBox does for the queries both implementations send. It cannot
    delete. An address filter without a mask matches the host whatever its mask, as NetBox's does; custom
    fields are merged on PATCH, as NetBox merges them."""

    url = URL
    PARENTS = {("ipam/services", "virtual_machine_id"): ("parent_object_type", "virtualization.virtualmachine", "parent_object_id"),
               ("ipam/services", "device_id"): ("parent_object_type", "dcim.device", "parent_object_id"),
               ("dcim/mac-addresses", "interface_id"): ("assigned_object_type", "dcim.interface", "assigned_object_id"),
               ("dcim/mac-addresses", "vminterface_id"): ("assigned_object_type", "virtualization.vminterface", "assigned_object_id"),
               ("vpn/tunnel-terminations", "vminterface_id"): ("termination_type", "virtualization.vminterface", "termination_id")}

    # The filters each endpoint of NetBox 4 has, among the ones the two scripts send. NetBox ignores a filter it does
    # not know and answers as if it were not there, so a wrong lookup key would match everything: here it fails.
    # A custom-field filter (cf_NAME) counts only while that custom field exists, for the same reason.
    FILTERS = {
        "dcim/sites": {"slug"}, "dcim/manufacturers": {"slug"}, "dcim/device-types": {"slug"}, "dcim/device-roles": {"slug"},
        "dcim/platforms": {"slug"}, "dcim/racks": {"name", "site_id"}, "dcim/devices": {"id", "name", "site_id"},
        "dcim/interface-templates": {"device_type_id", "name"}, "dcim/interfaces": {"id", "name", "device", "device_id"},
        "dcim/inventory-item-roles": {"slug"}, "dcim/inventory-items": {"device_id", "name", "serial"},
        "dcim/mac-addresses": {"mac_address", "interface_id", "vminterface_id"}, "dcim/cables": {"id"},
        "extras/tags": {"slug"}, "extras/custom-fields": {"name"}, "extras/config-contexts": {"id", "name"},
        "ipam/roles": {"slug"}, "ipam/prefixes": {"prefix"}, "ipam/ip-ranges": {"start_address"}, "ipam/ip-addresses": {"id", "address"},
        "ipam/services": {"name", "device_id", "virtual_machine_id"},
        "virtualization/cluster-types": {"slug"}, "virtualization/clusters": {"name"},
        "virtualization/virtual-machines": {"id", "name", "cluster", "cluster_id"},
        "virtualization/interfaces": {"id", "name", "virtual_machine_id"}, "virtualization/virtual-disks": {"name", "virtual_machine_id"},
        "vpn/tunnel-groups": {"slug"}, "vpn/tunnels": {"name"}, "vpn/tunnel-terminations": {"tunnel_id", "vminterface_id"},
        "wireless/wireless-lan-groups": {"slug"}, "wireless/wireless-lans": {"ssid"},
    }

    def __init__(self):
        self.objects, self.writes, self.next_id = {}, [], 1

    def list(self, path, query=None):
        fields = {f["name"] for f in self.objects.get("extras/custom-fields", [])}
        for key in query or {}:
            known = key in self.FILTERS.get(path, ()) or (key.startswith("cf_") and key[3:] in fields)
            assert known, f"GET {path} ?{key}=: NetBox would ignore this filter and match every record"

        def matches(item):
            for key, value in (query or {}).items():
                if (path, key) in self.PARENTS:
                    kind_field, kind, id_field = self.PARENTS[(path, key)]
                    if item.get(kind_field) != kind or item.get(id_field) != value:
                        return False
                    continue
                if path == "ipam/ip-addresses" and key == "address" and "/" not in str(value):
                    try:
                        if ipaddress.ip_interface(item.get("address", "")).ip != ipaddress.ip_address(value):
                            return False
                    except ValueError:
                        return False
                    continue
                if path == "dcim/interfaces" and key == "device" and isinstance(value, str):
                    actual = next((d["name"] for d in self.objects.get("dcim/devices", []) if d["id"] == item.get("device")), None)
                elif path == "virtualization/virtual-machines" and key == "cluster":
                    actual = next((c["name"] for c in self.objects.get("virtualization/clusters", []) if c["id"] == item.get("cluster")), None)
                elif key.startswith("cf_"):
                    actual = item.get("custom_fields", {}).get(key[3:])
                elif key.endswith("_id"):
                    actual = item.get(key[:-3])
                else:
                    actual = item.get(key)
                if actual != value:
                    return False
            return True
        return [copy.deepcopy(item) for item in self.objects.get(path, []) if matches(item)]

    def create(self, path, body):
        item = {"id": self.next_id, **copy.deepcopy(body)}
        self.next_id += 1
        self.objects.setdefault(path, []).append(item)
        self.writes.append(("create", path, item["id"]))
        if path == "dcim/cables":  # NetBox shows the cable on both ports
            for end in item["a_terminations"] + item["b_terminations"]:
                self.get("dcim/interfaces", id=end["object_id"])["cable"] = item["id"]
        return copy.deepcopy(item)

    def update(self, path, object_id, body):
        item = next(i for i in self.objects[path] if i["id"] == object_id)
        body = copy.deepcopy(body)
        if isinstance(body.get("custom_fields"), dict):
            body["custom_fields"] = {**(item.get("custom_fields") or {}), **body["custom_fields"]}
        item.update(body)
        self.writes.append(("update", path, object_id))
        return copy.deepcopy(item)

    def get(self, path, **match):
        (item,) = [i for i in self.objects[path] if all(i.get(k) == v for k, v in match.items())]
        return item


# Fields that hold the id of another record. Everything else that is a number is a value.
REFERENCES = {"tags", "device", "device_type", "role", "site", "platform", "cluster", "type", "manufacturer", "rack", "bridge", "lag",
              "parent", "primary_ip4", "primary_mac_address", "virtual_machine", "scope_id", "group", "tunnel", "termination_id",
              "outside_ip", "wireless_lans", "sites", "platforms", "roles", "cable", "assigned_object_id", "parent_object_id", "object_id"}
PARENT_FIELDS = ("device", "virtual_machine", "device_type", "parent_object_id", "assigned_object_id", "tunnel", "termination_id", "cluster", "site")
NATURAL = ("slug", "ssid", "address", "prefix", "start_address", "mac_address", "name")


def namer(api):
    """A name for each record of the fake NetBox that does not depend on the order in which it was created."""
    by_id = {item["id"]: (path, item) for path, items in api.objects.items() for item in items}
    names = {}

    def name(object_id):
        if object_id not in by_id:
            return f"#unknown-{object_id}"  # an id a person typed (a tag of their own), not a record of the fake
        if object_id not in names:
            path, item = by_id[object_id]
            names[object_id] = "?"  # a cycle shows up instead of recursing forever
            parts = [name(item[f]) for f in PARENT_FIELDS if isinstance(item.get(f), int) and not isinstance(item.get(f), bool)
                     and not (path == "virtualization/virtual-machines" and f == "site")]
            if path == "dcim/cables":
                parts += sorted(name(t["object_id"]) for t in item.get("a_terminations", []) + item.get("b_terminations", []))
            elif path == "virtualization/virtual-machines" and (item.get("custom_fields") or {}).get("proxmox_vmid") is not None:
                parts.append(str(item["custom_fields"]["proxmox_vmid"]))
            else:
                parts += [str(item[f]) for f in NATURAL if item.get(f) is not None][:1]
            names[object_id] = f"{path}[{' / '.join(parts)}]"
        return names[object_id]

    return name


SHOWN_ID = re.compile(r"#(\d+)\b|\b(" + "|".join(sorted(REFERENCES)) + r"): (\d+) -> (\d+)\b")


def readable(lines, api):
    """Printed lines with the ids of records (`#12`, `device: 3 -> 4`) replaced by their names: ids depend on the
    order in which records were created, which is not part of what the reconciliation promises."""
    name = namer(api)

    def replace(match):
        if match.group(1):
            return f"#{name(int(match.group(1)))}"
        return f"{match.group(2)}: {name(int(match.group(3)))} -> {name(int(match.group(4)))}"
    return None if lines is None else [SHOWN_ID.sub(replace, line) for line in lines]


def state(api):
    """The records of the fake NetBox with every id replaced by its name (see `namer`): two implementations that
    write the same records in another order give the same state."""
    name = namer(api)

    def plain(key, value):
        if key in REFERENCES and isinstance(value, int) and not isinstance(value, bool):
            return name(value)
        if key in REFERENCES and isinstance(value, list):
            return sorted((name(v) if isinstance(v, int) and not isinstance(v, bool) else v for v in value), key=str)
        if isinstance(value, dict):
            return {k: plain(k, v) for k, v in sorted(value.items())}
        if isinstance(value, list):
            return [plain(key, v) for v in value]
        return value

    return {path: sorted(json.dumps({"id": name(item["id"]), **{k: plain(k, v) for k, v in sorted(item.items()) if k != "id"}}, sort_keys=True)
                         for item in items)
            for path, items in sorted(api.objects.items())}


# ───────────────────────── fixtures (the ones of tests/netbox.py) ─────────────────────────

MACHINES = [
    {"name": "k3s-server-01", "vmid": 310, "node": "pve-lab", "address": "192.168.0.40", "role": "k3s-server", "platform": "debian-13", "root": "k3s"},
    {"name": "dns-01", "vmid": 370, "node": "pve-infra", "address": "192.168.0.70", "role": "dns", "platform": "debian-13", "root": "dns"},
]


def guest(vmid, name, node, kind="qemu", status="running", ip=None, memory=4096, disks=(), ostype="l26"):
    return {"vmid": vmid, "name": name, "node": node, "type": kind, "status": status, "vcpus": 2, "memory_mb": memory,
            "disk_mb": 32768, "ostype": ostype, "onboot": vmid == 310, "disks": [{"name": n, "storage": "local-lvm", "size_mb": s} for n, s in disks],
            "nics": [{"name": "net0", "mac": f"BC:24:11:00:{vmid // 256:02X}:{vmid % 256:02X}", "bridge": "vmbr0", "ip": ip}]}


def second_environment(seed):
    seed["sources"]["legacy"] = {"endpoint": "https://192.0.2.14:8006", "insecure": True, "cluster": "homelab",
                                 "description": "Second environment (tests)", "device_names": {"pve-lab": "pve-lab-legacy"}}
    seed["devices"].append({"name": "pve-lab-legacy", "type": "custom-ryzen-9-9950x3d-tower", "role": "hypervisor", "platform": "proxmox-ve-9",
                            "cluster": "homelab", "description": "Second environment (tests)", "review": True,
                            "ports": [{"name": "vmbr0", "type": "bridge", "members": ["enp1s0f1np1"], "address": "192.0.2.14/24", "primary": True}]})
    seed.setdefault("guests", {})["homelab"] = [
        {"vmid": 204, "role": "legacy-service", "description": "Caddy and the public tunnel"},
        {"vmids": [400, 699], "role": "desktop", "description": "Desktop or development VM, started by hand when needed"}]
    seed["wireless_lans"] = [{"ssid": "synthetic-net", "group": "Home", "auth_type": "wpa-personal", "auth_cipher": "aes",
                              "description": "Fixture", "radios": [["access-point", "wlan0"], ["access-point", "wlan1"]]}]
    return seed


def taken(hours):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)).isoformat(timespec="seconds")


def snapshots(two=True, age=0.1):
    found = {"doku-lab": {"taken": taken(age), "age_hours": age, "guests": [
        guest(310, "k3s-server-01", "pve-lab", ip="192.168.0.40/24", disks=[("scsi0", 65536), ("scsi1", 1024)]),
        guest(370, "dns-01", "pve-infra", ip="192.168.0.70/24"),
        guest(999, "scratch", "pve-core"),
        guest(306, "ts-router-01", "pve-core", kind="lxc", ip="192.168.0.36/24", ostype="debian"),
        guest(307, "ts-router-02", "pve-management", kind="lxc", ip="192.168.0.37/24", ostype="debian")]}}
    if two:
        found["legacy"] = {"taken": taken(age), "age_hours": age, "guests": [
            guest(204, "caddy", "pve-lab", kind="lxc", ip="192.168.0.24/24", ostype="debian"),
            guest(208, "old-monitoring", "pve-lab", status="stopped"),
            guest(203, "print-server", "pve-lab", kind="lxc", status="stopped"),
            guest(501, "desktop", "pve-lab", status="stopped", ostype="win11")]}
    return found


def facts():
    return {"pve-core": {
        "system": {"manufacturer": "LENOVO", "product": "30EF006DUS", "version": "ThinkStation P350 Tiny", "serial": "SERIAL-SYNTHETIC-1"},
        "cpu": {"model": "11th Gen Intel(R) Core(TM) i7-11700 @ 2.50GHz", "sockets": 1, "cores": 8, "threads": 16},
        "memory_modules": [{"slot": "DIMM 0", "size_mb": 16384, "type": "DDR4", "speed": "3200 MT/s", "manufacturer": "Kingston",
                            "part_number": "9905700", "serial": "MEM-SYNTHETIC"},
                           {"slot": "DIMM 0", "size_mb": 16384, "type": "DDR4", "speed": "3200 MT/s", "manufacturer": "Unknown",
                            "part_number": "Unknown", "serial": "00000000"}],
        "disks": [{"name": "nvme0n1", "model": "KINGSTON SNVS1000G", "serial": "DISK-SYNTHETIC", "size_gb": 1000, "transport": "nvme"}],
        "interfaces": [{"name": "nic0", "kind": "physical", "mac": "6C:24:08:00:00:01", "carrier": True, "speed_mbps": 1000},
                       {"name": "vmbr0", "kind": "bridge", "mac": "6C:24:08:00:00:01", "carrier": True, "speed_mbps": 10000},
                       {"name": "wlo1", "kind": "wireless", "mac": "70:D8:23:00:00:01", "carrier": False, "speed_mbps": None},
                       {"name": "enx0", "kind": "physical", "mac": "00:00:5E:00:53:01", "carrier": False, "speed_mbps": None}],
        "neighbours": {"nic0": {"chassis_id": "24:5E:BE:00:00:01", "port_id": "8", "system_name": "QSW-M3216R-8S8T",
                                "management_address": "192.168.0.3"}}}}


OVERLAY = {"306": {"hostname": "ts-router-01", "addresses": ["100.64.0.6"], "routes": ["192.168.0.0/24"],
                   "dns_name": "ts-router-01.synthetic.ts.net", "version": "1.102.4", "online": True}}
TOFU_PLAN = {"planned_values": {"root_module": {"child_modules": [{"resources": [
    {"type": "proxmox_virtual_environment_vm", "values": {"name": "k3s-server-01", "vm_id": 310, "node_name": "pve-lab",
                                                          "initialization": [{"ip_config": [{"ipv4": [{"address": "192.168.0.40/24"}]}]}]}},
    {"type": "proxmox_virtual_environment_vm", "values": {"name": "k3s-agent-01", "vm_id": 320, "node_name": "pve-core",
                                                          "initialization": [{"ip_config": [{"ipv4": [{"address": "dhcp"}]}]}]}},
    {"type": "terraform_data", "values": {"name": "not a machine"}}]}]}}}
CONFLICTING_PLAN = {"planned_values": {"root_module": {"resources": [
    {"type": "proxmox_virtual_environment_vm", "values": {"name": "k3s-agent-01", "vm_id": 370, "node_name": "pve-core", "initialization": [
        {"ip_config": [{"ipv4": [{"address": "192.168.0.40/24"}]}, {"ipv4": [{"address": "192.168.0.11/24"}]}, {"ipv4": [{"address": "192.168.0.60/24"}]}]}]}}]}}}


class ProxmoxRecording:
    """What a Proxmox API answers (tests/netbox.py `discovery`); `limited` is a token without Sys.Audit."""

    def __init__(self, limited=False):
        self.limited = limited

    def get(self, path):
        if self.limited:
            if path == "/nodes":
                return [{"node": "pve-core", "status": "online"}]
            if path == "/cluster/status" or path.endswith(("/status", "/network")):
                raise RuntimeError("HTTP 403 Permission check failed (/, Sys.Audit)")
        if path == "/cluster/status":
            return [{"type": "cluster", "name": "doku-lab"}, {"type": "node", "name": "pve-core", "ip": "192.168.0.11", "online": 1},
                    {"type": "node", "name": "gone", "online": 0}]
        if path == "/cluster/resources?type=vm":
            return [{"vmid": 311, "name": "k3s-server-02", "node": "pve-core", "type": "qemu", "status": "running", "maxcpu": 4,
                     "maxmem": 8 * 2**30, "maxdisk": 64 * 2**30},
                    {"vmid": 204, "name": "caddy", "node": "pve-core", "type": "lxc", "status": "stopped", "maxcpu": 1,
                     "maxmem": 2**30, "maxdisk": 8 * 2**30},
                    {"vmid": 9000, "name": "template", "node": "pve-core", "type": "qemu", "status": "stopped", "template": 1}]
        if path.endswith("/status"):
            return {"cpuinfo": {"model": "cpu", "cpus": 16}, "memory": {"total": 32 * 2**30}, "pveversion": "pve-manager/9"}
        if path.endswith("/network"):
            return [{"iface": "vmbr0", "type": "bridge", "cidr": "192.168.0.11/24", "bridge_ports": "nic0", "active": 1},
                    {"iface": "nic0", "type": "eth", "active": 1}, {"iface": "tap311i0", "type": "unknown"}]
        if path.endswith("/qemu/311/config"):
            return {"net0": "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0", "ipconfig0": "ip=192.168.0.41/24,gw=192.168.0.1", "ostype": "l26", "onboot": 1,
                    "scsi0": "local-lvm:vm-311-disk-0,iothread=1,size=64G", "scsi1": "local-lvm:vm-311-disk-1,size=512M",
                    "ide2": "local:iso/debian.iso,media=cdrom,size=700M", "efidisk0": "local-lvm:vm-311-disk-2,size=4M"}
        if path.endswith("/lxc/204/config"):
            return {"net0": "name=eth0,bridge=vmbr0,hwaddr=BC:24:11:C4:3D:9D,ip=192.168.0.24/24,gw=192.168.0.1", "ostype": "debian",
                    "rootfs": "local-lvm:vm-204-disk-0,size=8G", "mp0": "/mnt/data,mp=/data"}
        raise RuntimeError(f"HTTP 404 {path}")


# ───────────────────────── scenarios ─────────────────────────

def outcome(call):
    """What a call printed and how it ended: its result, or the exit code of a refusal."""
    out, err = io.StringIO(), io.StringIO()
    code, result = 0, None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            result = call()
        except SystemExit as error:
            code = error.code if isinstance(error.code, int) else (2 if error.code else 0)
    return result, {"exit": code, "stdout": out.getvalue().splitlines(), "stderr": err.getvalue().splitlines()}


def run(sync):
    results = {}

    def reconcile(key, seed, machines, observed, api, apply, seen=None, overlay=OVERLAY):
        writes = len(api.writes)
        r, printed = outcome(lambda: sync.reconcile(copy.deepcopy(seed), copy.deepcopy(machines), copy.deepcopy(observed), api, apply,
                                                    facts() if seen is None else seen, overlay))
        results[key] = {"operations": readable(r and r.operations, api), "review": readable(r and r.review, api), "exit": printed["exit"],
                        "stderr": printed["stderr"], "wrote": len(api.writes) > writes}
        return r

    # The production inventory as it is (one Proxmox environment), against an empty NetBox: plan, apply, plan.
    production = copy.deepcopy(SEED)
    api = FakeNetBox()
    reconcile("production/plan-empty", production, MACHINES, snapshots(two=False), api, False)
    reconcile("production/apply-empty", production, MACHINES, snapshots(two=False), api, True)
    results["production/state"] = state(api)
    reconcile("production/plan-after-apply", production, MACHINES, snapshots(two=False), api, False)

    # Two environments, Wi-Fi from the private file, a tunnel member that reported.
    seed = second_environment(copy.deepcopy(SEED))
    api = FakeNetBox()
    reconcile("two/plan-empty", seed, MACHINES, snapshots(), api, False)
    clash = snapshots()
    clash["legacy"]["guests"].append(guest(200, "adguard", "pve-lab", kind="lxc", status="stopped", ip="192.168.0.20/24"))
    reconcile("two/plan-empty-clash", seed, MACHINES, clash, api, False)
    reconcile("two/apply-empty", seed, MACHINES, snapshots(), api, True)
    results["two/state-after-apply"] = state(api)
    reconcile("two/plan-after-apply", seed, MACHINES, snapshots(), api, False)
    reconcile("two/plan-without-overlay", seed, MACHINES, snapshots(), api, False, overlay=None)

    moved = snapshots()
    next(g for g in moved["doku-lab"]["guests"] if g["vmid"] == 310)["node"] = "pve-core"
    reconcile("two/plan-moved-guest", seed, MACHINES, moved, api, False)
    replugged = facts()
    replugged["pve-core"]["neighbours"]["nic0"]["port_id"] = "3"
    reconcile("two/plan-replugged", seed, MACHINES, snapshots(), api, False, seen=replugged)
    stranger = facts()
    stranger["pve-core"]["neighbours"]["nic0"]["management_address"] = "192.168.0.250"
    reconcile("two/plan-stranger", seed, MACHINES, snapshots(), api, False, seen=stranger)
    reconcile("two/plan-address-taken", seed, [MACHINES[0], dict(MACHINES[1], address="192.168.0.24")], snapshots(), api, False)
    described = snapshots()
    described["doku-lab"]["guests"].append(guest(510, "desk-01", "pve-core"))  # running, described in inventory.yaml, no static address
    reconcile("two/plan-described-guest-without-address", seed, MACHINES, described, api, False)

    # What people changed in NetBox; what Git changed.
    vms = "virtualization/virtual-machines"
    tags = {t["slug"]: t["id"] for t in api.objects["extras/tags"]}
    api.get("extras/config-contexts", name="site-network")["data"] = {"network": {"gateway": "192.168.0.254"}}
    api.get(vms, name="caddy")["tags"] = [tags["discovered"], tags["lxc"], tags["needs-review"], 777]
    api.get("dcim/devices", name="switch")["tags"] = [tags["needs-review"], 888]
    api.get("dcim/devices", name="pve-core").update(comments="left shelf", asset_tag="A-1", rack=55555, description="edited in NetBox")
    api.get(vms, name="caddy").update(memory=1, name="caddy-renamed", comments="mine")
    api.get(vms, name="k3s-server-01")["tags"].append(12345)
    reconcile("two/plan-after-edits", seed, MACHINES, snapshots(), api, False)
    reconcile("two/apply-after-edits", seed, MACHINES, snapshots(), api, True)
    results["two/state-after-edits"] = state(api)
    racked = copy.deepcopy(seed)
    next(d for d in racked["devices"] if d["name"] == "switch").update(position=3, face="front")
    racked["cables"] = [{"a": ["truenas", "enp1s0"], "b": ["switch", 9], "type": "dac-passive"}]
    reconcile("two/apply-racked-and-cabled", racked, MACHINES, snapshots(), api, True)
    reconcile("two/apply-renamed-in-git", seed, [dict(MACHINES[0], name="k3s-server-99"), MACHINES[1]], snapshots(), api, True)
    reconcile("two/apply-back", seed, MACHINES, snapshots(), api, True)

    # Guests that vanished, a root that no longer defines a machine, then found again.
    gone = snapshots()
    gone["legacy"]["guests"] = gone["legacy"]["guests"][:1]
    reconcile("two/apply-vanished", seed, MACHINES[:1], gone, api, True)
    results["two/state-vanished"] = state(api)
    reconcile("two/plan-vanished-again", seed, MACHINES[:1], gone, api, False)
    reconcile("two/apply-found-again", seed, MACHINES, snapshots(), api, True)
    api.create("ipam/ip-addresses", {"address": "192.168.0.99/24", "status": "reserved", "description": "entered by hand"})
    lone = snapshots()
    lone["legacy"]["guests"].append(guest(215, "nas-proxy", "pve-lab", kind="lxc", ip="192.168.0.99/24"))
    reconcile("two/apply-unowned-address", seed, MACHINES, lone, api, True)
    stale = snapshots()
    stale["legacy"].update(age_hours=30, taken=taken(30))
    reconcile("two/plan-stale", seed, MACHINES, stale, api, False)
    reconcile("two/apply-stale", seed, MACHINES, stale, api, True)
    api.create("dcim/manufacturers", {"name": "Unknown", "slug": "unknown"})
    api.create("dcim/devices", {"name": "pbs"})
    reconcile("two/plan-retired", seed, MACHINES, snapshots(), api, False)
    results["two/state-final"] = state(api)

    # A cable heard through LLDP and a cable inventory.yaml states, on the same port, both new in one run: the heard
    # one is recorded, the stated one reported (pve-core nic0 hears switch port 8; inventory.yaml says port 5).
    both = copy.deepcopy(SEED)
    both["cables"] = [*both.get("cables", []), {"a": ["pve-core", "nic0"], "b": ["switch", 5]}]
    api = FakeNetBox()
    reconcile("cables/apply-heard-and-stated", both, MACHINES, snapshots(two=False), api, True)
    reconcile("cables/plan-after-apply", both, MACHINES, snapshots(two=False), api, False)
    results["cables/state"] = state(api)

    # A memory maker spelled otherwise than a device type's manufacturer of the same slug ("LENOVO", "Lenovo"): the
    # name stays as the first request spelled it, run after run.
    spelled = facts()
    spelled["pve-core"]["memory_modules"][0]["manufacturer"] = "LENOVO"
    api = FakeNetBox()
    reconcile("makers/apply", SEED, MACHINES, snapshots(two=False), api, True, seen=spelled)
    reconcile("makers/plan-after-apply", SEED, MACHINES, snapshots(two=False), api, False, seen=spelled)
    reconcile("makers/apply-again", SEED, MACHINES, snapshots(two=False), api, True, seen=spelled)
    results["makers/manufacturers"] = sorted((m["slug"], m["name"]) for m in api.objects["dcim/manufacturers"])

    # The allocation check of a saved plan.
    planned = sync.planned_machines(TOFU_PLAN)
    results["allocation/planned"] = [planned_dict(m) for m in planned]
    results["allocation/empty"] = list(sync.allocation(planned, FakeNetBox(), "doku-lab"))
    results["allocation/agree"] = list(sync.allocation(planned, api, "doku-lab"))
    results["allocation/conflicts"] = list(sync.allocation(sync.planned_machines(CONFLICTING_PLAN), api, "doku-lab"))
    results.update(check_plan(sync, api))

    # Discovery of one Proxmox environment (the time it was taken left out).
    for key, client in (("discover/full", ProxmoxRecording()), ("discover/limited", ProxmoxRecording(limited=True))):
        snapshot = sync.discover("doku-lab", SEED["sources"]["doku-lab"], client)
        results[key] = {k: v for k, v in snapshot.items() if k != "taken"}

    # The commands as `make netbox-plan` and `make netbox-apply` run them: output and exit code.
    results.update(commands(sync))
    return results


def planned_dict(machine):
    return machine if isinstance(machine, dict) else {"name": machine.name, "vmid": machine.vmid, "node": machine.node, "addresses": machine.addresses}


@contextlib.contextmanager
def patched(sync, **values):
    saved = {name: getattr(sync, name) for name in values}
    for name, value in values.items():
        setattr(sync, name, value)
    try:
        yield
    finally:
        for name, value in saved.items():
            setattr(sync, name, value)


@contextlib.contextmanager
def environment(**values):
    saved = {name: os.environ.get(name) for name in values}
    for name, value in values.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def check_plan(sync, api):
    """`check-plan <root> <plan>` with a stand-in for tofu that prints the saved plan as `tofu show -json` does."""
    results = {}
    seed = copy.deepcopy(SEED)
    with tempfile.TemporaryDirectory(prefix="netbox-equivalence-") as directory:
        tofu = Path(directory) / "tofu"
        for key, plan, token in (("check-plan/agree", TOFU_PLAN, "synthetic-read-token"), ("check-plan/conflict", CONFLICTING_PLAN, "synthetic-read-token"),
                                 ("check-plan/no-token", TOFU_PLAN, None)):
            (Path(directory) / "plan.json").write_text(json.dumps(plan))
            tofu.write_text(f"#!/bin/sh\ncat {directory}/plan.json\n")
            tofu.chmod(tofu.stat().st_mode | stat.S_IXUSR)
            with environment(TOFU=str(tofu), NETBOX_READ_TOKEN=token), patched(sync, NetBox=lambda url, token_: api):
                _, results[key] = outcome(lambda: sync.cmd_check_plan(seed, ["k3s", "k3s.tfplan"]))

        class Down:
            def list(self, path, query=None):
                raise RuntimeError("GET /api/virtualization/clusters/: <urlopen error [Errno 111] Connection refused>")

        with environment(TOFU=str(tofu), NETBOX_READ_TOKEN="synthetic-read-token"), patched(sync, NetBox=lambda url, token_: Down()):
            _, results["check-plan/netbox-down"] = outcome(lambda: sync.cmd_check_plan(seed, ["k3s", "k3s.tfplan"]))
        tofu.write_text("#!/bin/sh\necho 'Error: no plan' >&2\nexit 1\n")
        with environment(TOFU=str(tofu), NETBOX_READ_TOKEN="synthetic-read-token"), patched(sync, NetBox=lambda url, token_: api):
            _, results["check-plan/tofu-fails"] = outcome(lambda: sync.cmd_check_plan(seed, ["k3s", "k3s.tfplan"]))
        _, results["check-plan/usage"] = outcome(lambda: sync.cmd_check_plan(seed, ["k3s"]))
    for key, printed in results.items():
        assert not any("synthetic-read-token" in line for line in printed["stdout"] + printed["stderr"]), f"{key}: the token was printed"
    return results


def accepted_inventory(sync):
    """The vendored inventory as the script reads it since #1299: without the retired entries that name a device's part
    on every device (its two `nic2` entries, which matched nothing in the golden run). The script refuses the file as
    it is, before anything is read or written; every other line is the vendored one, read in memory at the vendored
    file's own place (the results quote its name and path): nothing is written."""
    unsafe = [entry for entry in SEED["retired"] if sync.unsafe_retired([entry])]
    assert [(e["path"], e.get("name")) for e in unsafe] == [("dcim/interfaces", "nic2"), ("dcim/interface-templates", "nic2")], unsafe
    with patched(sync, SEED=INVENTORY), contextlib.redirect_stderr(io.StringIO()) as refused:
        try:
            sync.load_seed()
            raise AssertionError("the script read the vendored inventory's unsafe retired entries")
        except SystemExit:
            assert "nic2" in refused.getvalue(), refused.getvalue()
    lines = INVENTORY.read_text().splitlines(keepends=True)
    kept = [line for line in lines if not any(line.strip() == f"- {{path: {e['path']}, name: {e['name']}, reason: \"{e['reason']}\"}}"
                                              for e in unsafe)]
    assert len(lines) - len(kept) == len(unsafe), "each unsafe entry is one line of the vendored file"
    text = "".join(kept)

    class Accepted(type(INVENTORY)):  # the vendored file's own place (the results quote it), its text without them
        def read_text(self, *args, **kwargs):
            return text
    return Accepted(INVENTORY)


def commands(sync):
    """`plan` and `apply` through main(): what the operator and the timer see. Since #1104 `apply` writes the plan
    `plan` saved, given the digest it printed (the script before wrote what it computed again); the saved file's
    place and the digest are shown as `<plan file>` and `sha256:<digest>`, so that the results do not change from one
    run to the next."""
    results = {}
    api = FakeNetBox()
    observed = snapshots(two=False)
    reviewed = hasattr(sync, "cmd_apply")
    with tempfile.TemporaryDirectory(prefix="netbox-equivalence-") as directory:
        missing = Path(directory) / "missing.json"
        plan_file = Path(directory) / "plan.json"
        stubs = dict(load_iac=lambda seed: copy.deepcopy(MACHINES), load_snapshots=lambda seed: (copy.deepcopy(observed), []),
                     load_facts=lambda seed: facts(), NetBox=lambda url, token: api, OVERLAY=missing, PRIVATE=missing)
        if reviewed:
            stubs["PLAN_FILE"] = plan_file
        if hasattr(sync, "unsafe_retired"):
            stubs["SEED"] = accepted_inventory(sync)
        with patched(sync, **stubs):
            digest = None
            for key, argv, token in (("command/plan", ["plan"], "synthetic-sync-token"), ("command/apply", ["apply"], "synthetic-sync-token"),
                                     ("command/plan-after-apply", ["plan"], "synthetic-sync-token"), ("command/plan-no-token", ["plan"], None),
                                     ("command/usage", ["nonsense"], "synthetic-sync-token")):
                if reviewed and argv == ["apply"]:
                    argv = ["apply", "--digest", digest]
                with environment(NETBOX_SYNC_TOKEN=token):
                    _, results[key] = outcome(lambda: sync.main(argv))
                for line in results[key]["stdout"]:
                    if line.startswith("digest: sha256:") and digest is None:
                        digest = line.removeprefix("digest: ")
                results[key] = {name: [re.sub(r"^digest: sha256:[0-9a-f]{64}$", "digest: sha256:<digest>", line.replace(str(plan_file), "<plan file>"))
                                       for line in lines] if isinstance(lines, list) else lines for name, lines in results[key].items()}
            results["command/state"] = state(api)
    for key, printed in results.items():
        if "stdout" in printed:
            assert not any("synthetic-sync-token" in line for line in printed["stdout"] + printed["stderr"]), f"{key}: the token was printed"
    return results


# ───────────────────────── comparison ─────────────────────────

def compare(old, new):
    """Every difference between two sets of results, as data: lines only before or only after (as often as they
    differ), lines that are the same but in another order, and other values before and after."""
    return {key: diff(old.get(key), new.get(key)) for key in sorted(set(old) | set(new)) if old.get(key) != new.get(key)}


def diff(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return {k: diff(a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}
    if isinstance(a, list) and isinstance(b, list) and all(isinstance(x, str) for x in a + b):
        only_old, only_new = Counter(a) - Counter(b), Counter(b) - Counter(a)
        if not only_old and not only_new:
            return {"same lines, other order": True}
        found = {"only before": sorted(only_old.elements()), "only after": sorted(only_new.elements())}
        if in_common(a, b) != in_common(b, a):
            found["lines in common, other order"] = True
        return found
    return {"before": a, "after": b}


def in_common(lines, other):
    """The lines of `lines` that `other` has too, in the order of `lines`."""
    left = Counter(other)
    kept = []
    for line in lines:
        if left[line]:
            left[line] -= 1
            kept.append(line)
    return kept


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def before_script():
    """The vendored script before TASK-053, checked against Git's copy when the history is there."""
    data = BEFORE.read_bytes()
    try:
        shown = subprocess.run(["git", "show", f"{BEFORE_COMMIT}:scripts/netbox-sync.py"], cwd=ROOT, capture_output=True, timeout=30)
    except OSError:
        shown = None
    if shown is not None and shown.returncode == 0:
        assert shown.stdout == data, f"{BEFORE.relative_to(ROOT)} is not scripts/netbox-sync.py of {BEFORE_COMMIT}"
        checked = f"against git show {BEFORE_COMMIT}"
    else:
        checked = "against the vendored copy (no Git history here)"
    return data, checked


def main(argv):
    before, checked = before_script()
    if argv == ["--write"]:
        results = run(load(BEFORE, "netbox_sync_before"))
        GOLDEN.write_text(json.dumps({"source": {"commit": BEFORE_COMMIT, "path": "scripts/netbox-sync.py", "sha256": sha256(before)},
                                      "results": results}, indent=1, sort_keys=True) + "\n")
        print(f"{GOLDEN.relative_to(ROOT)}: {len(results)} results from {BEFORE.relative_to(ROOT)}")
        return
    accept = argv[2::2] if argv[:1] == ["--differences"] and argv[1::2] == ["--accept"] * len(argv[2::2]) else None
    if argv and accept is None:
        sys.exit("usage: tests/netbox-equivalence.py [--write | --differences [--accept NAME ...]]")
    written = json.loads(GOLDEN.read_text())
    assert written["source"] == {"commit": BEFORE_COMMIT, "path": "scripts/netbox-sync.py", "sha256": sha256(before)}, \
        f"{GOLDEN.relative_to(ROOT)} was not written from scripts/netbox-sync.py of {BEFORE_COMMIT}"
    golden = written["results"]
    again = json.loads(json.dumps(run(load(BEFORE, "netbox_sync_before"))))
    assert again == golden, "the golden results are not what the script before TASK-053 gives: " + ", ".join(sorted(compare(golden, again)))
    found = compare(golden, json.loads(json.dumps(run(load(ROOT / "scripts/netbox-sync.py", "netbox_sync")))))
    listed = json.loads(DIFFERENCES.read_text()) if DIFFERENCES.exists() else {}
    if accept is not None:
        changed = sorted(key for key in found if found[key] != listed.get(key))
        gone = sorted(set(listed) - set(found))
        print(json.dumps({key: found[key] for key in changed}, indent=1, sort_keys=True))
        unnamed, stray = sorted(set(changed) - set(accept)), sorted(set(accept) - set(changed))
        if unnamed or stray:
            sys.exit(f"NOT WRITTEN: new or changed differences not accepted: {', '.join(unnamed) or 'none'}; "
                     f"--accept naming no new or changed difference: {', '.join(stray) or 'none'}")
        DIFFERENCES.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
        print(f"{len(found)} of {len(golden)} results differ -> {DIFFERENCES.relative_to(ROOT)} "
              f"(accepted: {', '.join(changed) or 'none'}; no longer different: {', '.join(gone) or 'none'})")
        return
    if found != listed:
        print(json.dumps(compare(listed, found), indent=1, sort_keys=True), file=sys.stderr)
        sys.exit(f"FAIL: the results differ from the golden file otherwise than {DIFFERENCES.relative_to(ROOT)} lists (above: listed -> found)")
    inventory_checked = vendored(INVENTORY, INVENTORY_SHA256, INVENTORY_COMMIT, "services/netbox/inventory.yaml")[1]
    print(f"PASS: golden file written from netbox-sync.py of {BEFORE_COMMIT} (SHA-256 checked {checked}, results reproduced) "
          f"and inventory.yaml of {INVENTORY_COMMIT} (SHA-256 checked {inventory_checked}); "
          f"{len(golden)} results compared: {len(golden) - len(found)} identical, {len(found)} differ exactly as "
          f"{DIFFERENCES.relative_to(ROOT)} lists")


if __name__ == "__main__":
    main(sys.argv[1:])
