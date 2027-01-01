#!/usr/bin/env python3
"""Disposable Linux VM on pve-lab in one command (TASK-058): claim a NetBox slot, plan, guard, apply, configure,
verify; and the reverse.

Usage (through the Make targets, which wrap it in `doku-secrets run ... -- ...`):
  disposable-vm.py up   --owner WHO [--size small|medium] [--machine standard|live-discovery|installer|single-stick|storage-protection] [--ttl 24h] [--keep-on-failure]
  disposable-vm.py down --name lab-disp-0N [--owner WHO]
  disposable-vm.py list

Secrets reach this script only as environment variables set by `doku-secrets run`: PROXMOX_VE_API_TOKEN (/pve-management)
for the read-only preflight and for OpenTofu, NETBOX_SYNC_TOKEN (/netbox) for doku-netbox. OpenTofu gets the Proxmox
token; doku-netbox gets the NetBox token as DOKU_NETBOX_TOKEN, the only name it reads, with DOKU_NETBOX_CONFIG
(services/netbox/doku-netbox.yaml) and DOKU_NETBOX_URL. Every child's environment is built from an allowlist (the
session: PATH, HOME, locale, terminal, SSH agent...) plus what that child needs, so nothing else the store injects
(NetBox's own secret key, its administrator password, any value under any name) reaches any child. Secrets are never
put on a command line and never printed. JSON result on stdout, log on stderr.

Exit codes: 0 done, 1 tool failure, 2 refused by a guard, 3 conflict (lock, lease, slot), 4 verification failed.
"""

import argparse
import datetime
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import job_metrics  # noqa: E402 - VictoriaMetrics' address (scripts/job_metrics.py)
import local_state  # noqa: E402 - the scripts' state files and locks (scripts/local_state.py)
from proxmox_read import ProxmoxReader  # noqa: E402 - the scripts' shared Proxmox client
STACK = ROOT / "terraform/stacks/disposable-vm"
PLAYBOOK = ROOT / "ansible/playbooks/configure-disposable-vm.yml"
PIN_HOSTKEY = ROOT / "scripts/pin-guest-hostkey.sh"

EXIT_OK, EXIT_ERROR, EXIT_GUARD, EXIT_CONFLICT, EXIT_VERIFY = 0, 1, 2, 3, 4

NODE = "pve-lab"
CLUSTER = "doku-lab"  # the NetBox cluster of the slots' VM records (the allocation check's --cluster)
NODE_ADDRESS = "192.168.0.16"
TAG = "disposable"
# The four slots of TASK-058 (192.168.0.240/29 above the DHCP pool): NetBox hands them out, this table checks them.
SLOTS = {f"lab-disp-0{i}": (900 + i, f"192.168.0.{240 + i}") for i in range(1, 5)}
NAME_RE = re.compile(r"^lab-disp-0[1-4]\Z")
VMID_RANGE = range(901, 905)
SIZES = {"small": {"cores": 1, "memory_mib": 1024, "disk_gb": 8}, "medium": {"cores": 2, "memory_mib": 2048, "disk_gb": 16}}
# The machines the root renders (its variable `machine`) and the shape the plan policy accepts for each: firmware, EFI
# disks, the disks by interface with their size in GB (None: the size's OS disk) and the memory in MiB (None: the
# size's). live-discovery (#1107 step 3): UEFI, an 8 GB disk the run prepares as an old Proxmox VE disk, a 1 GB stick;
# installer (#1107 step 3): UEFI, 4 GiB, a 32 GB installation target and a 4 GB disk that must survive; single-stick
# (#1236): the installer's disks with 8 GiB, for the installer image held in memory (the run attaches its stick image
# as a USB disk itself); storage-protection (#1236 increment 2, comment 5317): the single stick's machine with two 32 GB
# targets (a ZFS mirror) and two 4 GB disks that must survive (the run attaches its NVMe disks by `args` itself). All
# four scripts/proxmox-install-validate.py.
MACHINES = {
    "standard": {"bios": "seabios", "efi_disks": 0, "disks": {"scsi0": None}, "memory_mib": None, "sizes": ("small", "medium")},
    "live-discovery": {"bios": "ovmf", "efi_disks": 1, "disks": {"scsi0": None, "scsi1": 8, "scsi2": 1}, "memory_mib": None,
                       "sizes": ("medium",)},
    "installer": {"bios": "ovmf", "efi_disks": 1, "disks": {"scsi0": None, "scsi1": 32, "scsi2": 4}, "memory_mib": 4096,
                  "sizes": ("medium",)},
    "single-stick": {"bios": "ovmf", "efi_disks": 1, "disks": {"scsi0": None, "scsi1": 32, "scsi2": 4}, "memory_mib": 8192,
                     "sizes": ("medium",)},
    "storage-protection": {"bios": "ovmf", "efi_disks": 1, "disks": {"scsi0": None, "scsi1": 32, "scsi2": 32, "scsi3": 4, "scsi4": 4},
                           "memory_mib": 8192, "sizes": ("medium",)},
}
VM_DATASTORE = "local-lvm"


def memory_mib(machine, size):
    """The memory a machine of a size gets: the machine's own, else the size's."""
    return MACHINES[machine]["memory_mib"] or SIZES[size]["memory_mib"]


def disk_bytes(machine, size):
    """A machine's disks of a size in full, counted in GiB (what the root asks for), its EFI disks at 1 GiB each."""
    shape = MACHINES[machine]
    gib = sum(SIZES[size]["disk_gb"] if gb is None else gb for gb in shape["disks"].values()) + shape["efi_disks"]
    return gib * 1024 ** 3


OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}\Z")
TTL_RE = re.compile(r"^[1-9][0-9]{0,2}[hd]\Z")
# Installation media come from the shared storage only (TASK-067): no fallback to node-local storage.
MEDIA_DATASTORE = "media"
IMAGE_RE = re.compile(rf"^{MEDIA_DATASTORE}:import/[A-Za-z0-9._-]*debian-13-genericcloud-amd64[A-Za-z0-9._-]*\.qcow2\Z")
LEASE_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}\Z")
SECRET_NAME_RE = re.compile(r"(_TOKEN|_SECRET|_PASSWORD|_KEY|_PEPPER)\Z")  # never set through `extra`
# All a child inherits from this process: the session. The secret store injects values under names no pattern can
# predict (NETBOX_SECRET_KEY, NETBOX_API_TOKEN_PEPPER, ...), so the environment is allowed, not filtered.
SESSION_VARIABLES = ("PATH", "HOME", "LANG", "TERM", "TMPDIR", "SSH_AUTH_SOCK", "USER", "SSL_CERT_FILE", "SSL_CERT_DIR")
SESSION_PREFIXES = ("LC_", "XDG_")
# The secrets a child gets, as {name it reads: name this process holds it under}; nothing else that looks like a
# secret reaches any child. There is no DOKU_NETBOX_TOKEN in the store: the NetBox write token is NETBOX_SYNC_TOKEN.
TOFU_SECRETS = {"PROXMOX_VE_API_TOKEN": "PROXMOX_VE_API_TOKEN"}
NETBOX_SECRETS = {"DOKU_NETBOX_TOKEN": "NETBOX_SYNC_TOKEN"}
NETBOX_URL = "https://netbox.doku-lab.net"
# Generated from services/netbox/inventory.yaml (scripts/netbox-sync.py doku-config): the lease pool and max_ttl.
NETBOX_CONFIG = ROOT / "services/netbox/doku-netbox.yaml"
MAX_TTL = "7d"  # leases.max_ttl of that file: a longer --ttl is refused here, before anything runs
SERVICES = ["qemu-guest-agent", "systemd-timesyncd", "alloy", "ssh"]
MEMORY_HEADROOM = 1024 ** 3  # free memory the node keeps after the VM starts
# What the thin pool VM_DATASTORE keeps free beyond a machine's disks written in full, for the guests beside it (the
# review of #1236 increment 2, finding 5): the disks are thin, so their whole size is the most the VM can take.
DISK_HEADROOM = 8 * 1024 ** 3
METRICS_WAIT = 180
SCRAPE_INTERVAL = 60  # alloy_agent_scrape_interval
SSH_USER = "debian"
# doku-netbox lease states (free, leased, expired, missing, inconsistent): what an apply accepts for our lease id.
CREATE_STATES = ("leased",)
DESTROY_STATES = ("leased", "expired")
ACQUIRE_ATTEMPTS = 3  # doku-netbox exit 3 (slot taken meanwhile) is retried; any other failure is not
# What a malformed answer from a tool or an API raises: turned into a Failure at the boundaries, never a traceback.
TOOL_ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError)


class Failure(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def as_failure(error):
    if isinstance(error, Failure):
        return error
    return Failure(EXIT_ERROR, f"{type(error).__name__}: {error}")


def log(message):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%SZ")
    print(f"[{stamp}] {message}", file=sys.stderr, flush=True)


def child_env(extra=None, secrets=None):
    """The environment of a child process: the session variables, `extra` (non-secret, named by the caller) and the
    secrets `secrets` grants it ({name in the child: name here}); nothing else of this process's environment."""
    if any(SECRET_NAME_RE.search(name) for name in extra or {}):
        raise ValueError("a secret is granted through `secrets`, never through `extra`")
    base = {k: v for k, v in os.environ.items() if k in SESSION_VARIABLES or k.startswith(SESSION_PREFIXES)}
    granted = {child: os.environ[name] for child, name in (secrets or {}).items() if os.environ.get(name)}
    return {**base, **(extra or {}), **granted}


# ── Interfaces the tests fake ──────────────────────────────────────────────────────────────────────────────────


class Runner:
    """Child processes. `secrets` only for OpenTofu (TOFU_SECRETS) and doku-netbox (NETBOX_SECRETS); `env` adds
    non-secret variables."""

    def run(self, argv, env=None, capture=False, secrets=None):
        argv = [str(a) for a in argv]
        log("$ " + " ".join(argv))
        try:
            result = subprocess.run(argv, env=child_env(env, secrets), text=True,
                                    stdout=subprocess.PIPE if capture else sys.stderr, stderr=sys.stderr)
        except OSError as error:
            log(f"cannot run {argv[0]}: {error.strerror}")
            return 127, ""
        return result.returncode, result.stdout if capture else ""


class Proxmox:
    """Read-only Proxmox VE API: GET requests with verified TLS. The token is read at the first request (list needs
    none) and never printed."""

    def __init__(self, endpoint, cafile=None):
        self.endpoint = endpoint
        self.cafile = cafile
        self.reader = None
        self.context = None

    def connect(self):
        if self.reader is None:
            token = os.environ.get("PROXMOX_VE_API_TOKEN")
            if not token:
                raise Failure(EXIT_GUARD, "PROXMOX_VE_API_TOKEN missing: run through doku-secrets run /pve-management")
            self.reader = ProxmoxReader(self.endpoint, token, cafile=self.cafile)  # scripts/proxmox_read.py: GET only
            self.context = self.reader.context

    def get(self, path, **params):
        self.connect()
        return self.reader.get(path, **params)

    def nodes(self):
        return self.get("/nodes")

    def node_status(self, node):
        return self.get(f"/nodes/{node}/status")

    def vms(self):
        return self.get("/cluster/resources", type="vm")

    def vm_config(self, node, vmid):
        return self.get(f"/nodes/{node}/qemu/{vmid}/config")

    def vm_status(self, node, vmid):
        return self.get(f"/nodes/{node}/qemu/{vmid}/status/current")

    def agent_interfaces(self, node, vmid):
        return self.get(f"/nodes/{node}/qemu/{vmid}/agent/network-get-interfaces").get("result", [])

    def storages(self, node):
        return self.get(f"/nodes/{node}/storage")

    def storage_content(self, node, storage, content=None):
        return self.get(f"/nodes/{node}/storage/{storage}/content", **({"content": content} if content else {}))


class Metrics:
    """VictoriaMetrics instant queries; no credential (the observability VM admits the workstation)."""

    def __init__(self, url):
        self.url = url.rstrip("/")

    def query(self, expression):
        url = f"{self.url}/api/v1/query?" + urllib.parse.urlencode({"query": expression})
        with urllib.request.urlopen(url, timeout=20) as response:
            return json.load(response)["data"]["result"]


class Deps:
    def __init__(self, runner, proxmox, metrics, state_dir, known_hosts, doku_netbox="doku-netbox", tofu="tofu",
                 ansible="ansible-playbook", sleep=time.sleep, clock=time.monotonic):
        self.runner, self.proxmox, self.metrics = runner, proxmox, metrics
        self.state_dir, self.known_hosts = Path(state_dir), Path(known_hosts)
        self.doku_netbox, self.tofu, self.ansible = doku_netbox, tofu, ansible
        self.sleep, self.clock = sleep, clock


CLOUD_INIT_WAIT = 600  # seconds; package_upgrade took about 3 minutes in the measured runs


def cloud_init_done(code, out):
    """cloud-init finished without an error. Exit code 2 is "done with recoverable errors" (cloud-init 23.4 and
    later): accepted only when the error list is empty, which is the case of a deprecation warning. Proxmox writes
    the user data's `user:` key as a string, which cloud-init 25 reports as deprecated on every guest (observed on
    lab-disp-01, 2026-12-04: `extended_status: degraded done`, `errors: []`). With --wait, cloud-init writes one dot
    per poll and then the status on the same line (25.1.4, cmd/status.py: the prefix is empty), so the first line of
    a run that really waited is `.....status: done`: the dots are dropped (found live, 2026-12-05: both measured runs
    failed here although cloud-init had finished)."""
    lines = out.lstrip(".").splitlines()
    if "status: done" not in lines:
        return False
    return code == 0 or (code == 2 and "errors: []" in lines)


# ── Plan policy ─────────────────────────────────────────────────────────────────────────────────────────────────


def host(address):
    try:
        return str(ipaddress.ip_interface(address).ip) if address else None
    except ValueError:
        return None


def plan_address(values):
    try:
        return host(values["initialization"][0]["ip_config"][0]["ipv4"][0]["address"])
    except (KeyError, IndexError, TypeError):
        return None


def machine_violations(address, values, machine, size):
    """What differs from the lease's machine. A plan without the field (the hand-written fixtures) is not judged on it
    for the standard machine; the others need every field."""
    shape, problems = MACHINES[machine], []
    strict = machine != "standard"
    if strict or "bios" in values:
        if (values.get("bios") or "seabios") != shape["bios"]:
            problems.append(f"{address}: bios {values.get('bios')!r}, the {machine} machine has {shape['bios']!r}")
    if strict or "efi_disk" in values:
        efi = values.get("efi_disk") or []
        if len(efi) != shape["efi_disks"] or any(d.get("datastore_id") != VM_DATASTORE or d.get("pre_enrolled_keys") for d in efi):
            problems.append(f"{address}: EFI disks {efi!r}, the {machine} machine has {shape['efi_disks']} on {VM_DATASTORE} "
                            "without enrolled keys")
    if strict or "disk" in values:
        want = {i: SIZES[size]["disk_gb"] if gb is None else gb for i, gb in shape["disks"].items()} if size in SIZES else None
        found = {d.get("interface"): d.get("size") for d in values.get("disk") or []}
        stores = {d.get("datastore_id") for d in values.get("disk") or []}
        if found != want or len(found) != len(values.get("disk") or []) or stores - {VM_DATASTORE}:
            problems.append(f"{address}: disks {found} on {sorted(map(str, stores))}, the {machine} machine has {want} on "
                            f"{VM_DATASTORE}")
    if strict or "memory" in values:
        found = [m.get("dedicated") for m in values.get("memory") or []]
        want = memory_mib(machine, size) if size in SIZES else None
        if found != [want]:
            problems.append(f"{address}: memory {found} MiB, the {machine} machine has {want} MiB")
    return problems


def plan_violations(plan, lease, action):
    """Everything wrong with a plan: it must hold exactly one `action` ("create"|"delete") of the leased VM, nothing
    else, in the shape of the lease's machine. A create is judged by its `after` values, a delete by its `before`
    values."""
    if action not in ("create", "delete"):
        raise ValueError(action)
    problems = []
    changes = plan.get("resource_changes") or []
    for change in changes:
        if change.get("mode") == "data" and set(change["change"]["actions"]) - {"read", "no-op"}:
            problems.append(f"{change['address']}: data source with actions {change['change']['actions']}")
    managed = [c for c in changes if c.get("mode", "managed") == "managed"]
    vms = [c for c in managed if c.get("type") == "proxmox_virtual_environment_vm"]
    problems += [f"{c['address']}: resource other than the VM ({c['change']['actions']})" for c in managed if c not in vms]
    if len(vms) != 1:
        problems.append(f"expected exactly one proxmox_virtual_environment_vm, found {len(vms)}")
    for change in vms:
        actions = change["change"]["actions"]
        if actions != [action]:
            problems.append(f"{change['address']}: actions {actions}, only [{action!r}] is allowed")
        values = change["change"].get("after" if action == "create" else "before") or {}
        for key, want in {"node_name": NODE, "vm_id": lease["vmid"], "name": lease["name"]}.items():
            if values.get(key) != want:
                problems.append(f"{change['address']}: {key} {values.get(key)!r}, expected {want!r}")
        if TAG not in (values.get("tags") or []):
            problems.append(f"{change['address']}: tag {TAG!r} missing")
        if str(lease["lease_id"]) not in (values.get("description") or ""):
            problems.append(f"{change['address']}: lease id not in the description")
        if plan_address(values) != host(lease["address"]):
            problems.append(f"{change['address']}: address {plan_address(values)!r}, expected {host(lease['address'])!r}")
        problems += machine_violations(change["address"], values, lease.get("machine", "standard"), lease.get("size", "small"))
    return problems


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ── Inputs, leases, files ───────────────────────────────────────────────────────────────────────────────────────


def valid_name(name):
    return isinstance(name, str) and bool(NAME_RE.match(name))


def check_lease(lease):
    """A lease must name one of the four slots, with that slot's VMID and address."""
    if not isinstance(lease, dict):
        raise Failure(EXIT_GUARD, "lease is not a JSON object")
    for key in ("name", "vmid", "address", "lease_id", "owner", "expires"):
        if key not in lease:
            raise Failure(EXIT_GUARD, f"lease without {key}")
    if not valid_name(lease["name"]):
        raise Failure(EXIT_GUARD, f"lease names {lease['name']!r}, not a disposable slot")
    vmid, address = SLOTS[lease["name"]]
    if lease["vmid"] != vmid or host(lease["address"]) != address:
        raise Failure(EXIT_GUARD, f"lease {lease['name']}: VMID {lease['vmid']} / {lease['address']} differ from the slot ({vmid} / {address})")
    if not LEASE_ID_RE.match(str(lease["lease_id"])):
        raise Failure(EXIT_GUARD, "lease id has an unexpected form")
    if lease.get("machine", "standard") not in MACHINES or lease.get("size", "small") not in MACHINES[lease.get("machine", "standard")]["sizes"]:
        raise Failure(EXIT_GUARD, f"lease machine {lease.get('machine')!r} with size {lease.get('size')!r} is not one the root renders")


class Lock(local_state.Lock):
    """An exclusive flock on a file (scripts/local_state.py); waits up to `timeout` seconds, then exit 3."""

    def __init__(self, path, deps, what):
        super().__init__(path, dir_mode=0o700)
        self.deps, self.what = deps, what

    def acquire(self, timeout):
        if not super().acquire(timeout, poll=2, sleep=self.deps.sleep, clock=self.deps.clock):
            raise Failure(EXIT_CONFLICT, f"{self.what} is locked by another run ({self.path})")
        return self


def write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


# ── The workflow ────────────────────────────────────────────────────────────────────────────────────────────────


class Workflow:
    def __init__(self, deps, endpoint):
        self.d = deps
        self.endpoint = endpoint

    def lease_dir(self, name):
        # Every path below the state directory is built from a validated slot name: no traversal, no other directory.
        if not valid_name(name):
            raise Failure(EXIT_GUARD, f"{name!r} is not a disposable slot (lab-disp-01..04)")
        return self.d.state_dir / name

    def slot_lock(self, name):
        return Lock(self.lease_dir(name) / ".lock", self.d, name)

    def tofu(self, name, *args, capture=False):
        # One TF_DATA_DIR and one state per lease: nothing shared between slots, no workspaces.
        env = {"TF_DATA_DIR": str(self.lease_dir(name) / "tf-data"), "PROXMOX_VE_ENDPOINT": self.endpoint, "TF_IN_AUTOMATION": "1"}
        code, out = self.d.runner.run([self.d.tofu, f"-chdir={STACK}", *args], env=env, capture=capture, secrets=TOFU_SECRETS)
        if code != 0:
            raise Failure(EXIT_ERROR, f"tofu {args[0]} failed with exit code {code}")
        return out

    def tofu_init(self, name):
        self.tofu(name, "init", "-input=false", "-lockfile=readonly", f"-backend-config=path={self.lease_dir(name) / 'terraform.tfstate'}")

    def netbox(self, *args, capture=True):
        # doku-netbox reads its token from DOKU_NETBOX_TOKEN only: the store's NETBOX_SYNC_TOKEN, mapped in its
        # environment alone. Configuration and address are not secret.
        if not os.environ.get(NETBOX_SECRETS["DOKU_NETBOX_TOKEN"]):
            raise Failure(EXIT_GUARD, "NETBOX_SYNC_TOKEN missing: run through doku-secrets run /netbox")
        env = {"DOKU_NETBOX_CONFIG": str(NETBOX_CONFIG), "DOKU_NETBOX_URL": NETBOX_URL}
        return self.d.runner.run([self.d.doku_netbox, *args], env=env, capture=capture, secrets=NETBOX_SECRETS)

    def vm_present(self, vmid):
        return any(r.get("vmid") == vmid for r in self.d.proxmox.vms())

    def volumes(self, vmid):
        """Volumes of a VMID on any image storage of pve-lab (an orphan would be removed by the next destroy)."""
        found = []
        for storage in self.d.proxmox.storages(NODE):
            if "images" in (storage.get("content") or "").split(",") and storage.get("active", 1):
                found += [v["volid"] for v in self.d.proxmox.storage_content(NODE, storage["storage"])
                          if re.search(rf"(^|[:/])(base|vm)-{vmid}-", v.get("volid", ""))]
        return found

    # ── up ──
    def preflight(self, size, image_id, machine="standard"):
        checks = {}
        nodes = {n.get("node"): n for n in self.d.proxmox.nodes()}
        if nodes.get(NODE, {}).get("status") != "online":
            raise Failure(EXIT_GUARD, f"{NODE} is not online")
        checks["node_online"] = True
        free = self.d.proxmox.node_status(NODE).get("memory", {}).get("free", 0)
        need = memory_mib(machine, size) * 1024 ** 2 + MEMORY_HEADROOM
        if free < need:
            raise Failure(EXIT_GUARD, f"{NODE} has {free // 1024 ** 2} MiB free, needs {need // 1024 ** 2} MiB")
        checks["free_memory"] = True
        pool = next((s for s in self.d.proxmox.storages(NODE) if s.get("storage") == VM_DATASTORE), None)
        avail = pool.get("avail") if pool and pool.get("active") else None
        need = disk_bytes(machine, size) + DISK_HEADROOM
        if not isinstance(avail, int) or isinstance(avail, bool):
            raise Failure(EXIT_GUARD, f"the free space of {VM_DATASTORE} on {NODE} was not read (not active, or no avail)")
        if avail < need:
            raise Failure(EXIT_GUARD, f"{VM_DATASTORE} on {NODE} has {avail / 1024 ** 3:.1f} GiB free, needs "
                                      f"{need / 1024 ** 3:.1f} GiB (the machine's disks in full and "
                                      f"{DISK_HEADROOM // 1024 ** 3} GiB for the guests beside it)")
        checks["free_disk"] = True
        media = next((s for s in self.d.proxmox.storages(NODE) if s.get("storage") == MEDIA_DATASTORE), None)
        if not media or not media.get("active") or not media.get("shared") or "import" not in (media.get("content") or "").split(","):
            raise Failure(EXIT_GUARD, f"storage {MEDIA_DATASTORE} is not active and shared with content import on {NODE} "
                                      "(NAS down, not registered, or the token lacks Datastore.Audit on it); no fallback to node-local storage")
        checks["media_storage"] = True
        images = sorted(v["volid"] for v in self.d.proxmox.storage_content(NODE, MEDIA_DATASTORE, "import") if IMAGE_RE.match(v.get("volid", "")))
        if image_id and image_id not in images:
            raise Failure(EXIT_GUARD, f"image {image_id} not present on {MEDIA_DATASTORE} (seen from {NODE})")
        if not images:
            raise Failure(EXIT_GUARD, f"no Debian 13 cloud image in {MEDIA_DATASTORE}:import (the workflow downloads nothing: make pve-media-apply)")
        image_id = image_id or images[-1]
        checks["image"] = image_id
        used = {r.get("vmid") for r in self.d.proxmox.vms()}
        if all(vmid in used or self.volumes(vmid) for vmid, _ in SLOTS.values()):
            raise Failure(EXIT_CONFLICT, "every slot VMID (901-904) exists on the cluster or has volumes on pve-lab")
        checks["slot_free"] = True
        return checks, image_id

    def acquire(self, owner, ttl):
        for attempt in range(1, ACQUIRE_ATTEMPTS + 1):
            code, out = self.netbox("lease", "acquire", "--role", "disposable", "--owner", owner, "--ttl", ttl)
            if code == 0:
                return out
            if code != 3:
                raise Failure(EXIT_ERROR, f"lease acquire failed with exit code {code}")
            log(f"lease acquire: conflict (attempt {attempt} of {ACQUIRE_ATTEMPTS})")
        raise Failure(EXIT_CONFLICT, "no slot could be leased (doku-netbox reported a conflict on every attempt)")

    def up(self, owner, size, ttl, image_id, ssh_public_key, keep_on_failure, lock_timeout, machine="standard"):
        result = {"action": "up", "node": NODE, "owner": owner, "size": size, "machine": machine, "checks": {}}
        lease, valid, owns_dir, applied = None, False, False, False
        claim, slot = Lock(self.d.state_dir / ".lock", self.d, "the slot claim"), None
        try:
            # The claim is serialised: preflight, lease and lease directory under one lock; the slot's own lock is
            # taken before the claim lock is let go, so no other run can reach the slot in between.
            if machine not in MACHINES or size not in MACHINES[machine]["sizes"]:
                raise Failure(EXIT_GUARD, f"machine {machine!r} with size {size!r}: not a shape the root renders")
            claim.acquire(lock_timeout)
            result["checks"]["preflight"], image_id = self.preflight(size, image_id, machine)
            out = self.acquire(owner, ttl)
            try:
                lease = json.loads(out)
            except ValueError:
                raise Failure(EXIT_ERROR, "lease acquire printed no JSON: a lease may exist, see make disposable-vm-list") from None
            if isinstance(lease, dict):
                result.update(name=lease.get("name"), vmid=lease.get("vmid"), address=lease.get("address"),
                              lease=lease.get("lease_id"), expires=lease.get("expires"))
            check_lease(lease)
            valid = True
            lease = {**lease, "size": size, "machine": machine}
            vmid = lease["vmid"]
            if self.vm_present(vmid):
                raise Failure(EXIT_CONFLICT, f"VMID {vmid} already exists on the cluster")
            orphans = self.volumes(vmid)
            if orphans:
                raise Failure(EXIT_CONFLICT, f"VMID {vmid} has volumes on {NODE} without a VM: {orphans}")
            directory = self.lease_dir(lease["name"])
            if directory.exists():
                raise Failure(EXIT_CONFLICT, f"{directory} exists: an earlier run of {lease['name']} was not archived")
            directory.mkdir(mode=0o700, parents=True)
            os.chmod(directory, 0o700)
            owns_dir = True
            slot = self.slot_lock(lease["name"]).acquire(0)
            write_private(directory / "lease.json", json.dumps({**lease, "image_id": image_id}, indent=2) + "\n")
            claim.release()
            result["plan_sha256"] = digest = self.plan_up(lease, size, image_id, ssh_public_key)
            self.ready_to_apply(lease, "up.tfplan", digest)
            applied = True
            self.tofu(lease["name"], "apply", "-input=false", str(self.lease_dir(lease["name"]) / "up.tfplan"))
            self.configure(lease)
            result["checks"]["verification"] = self.verify_up(lease)
            result["status"] = "ok"
            return EXIT_OK, result
        except (Failure, *TOOL_ERRORS) as error:
            failure = as_failure(error)
            claim.release()
            result.update(status="failed", error=str(failure))
            log(f"FAILED: {failure}")
            if lease is not None and not valid:
                # Never release, and never build a path from, a lease that failed validation.
                name = lease.get("name") if isinstance(lease, dict) else None
                result["teardown"] = {"status": "manual", "reason": "lease left for manual release", "name": name,
                                      "lease_id": lease.get("lease_id") if isinstance(lease, dict) else None}
            elif lease is None and "lease acquire printed" in str(failure):
                result["teardown"] = {"status": "manual", "reason": "lease left for manual release", "name": None}
            elif valid and keep_on_failure:
                result["teardown"] = {"status": "kept", "reason": "--keep-on-failure"}
            elif valid:
                result["teardown"] = self.teardown_after_failure(lease, applied, owns_dir)
            return failure.code, result
        finally:
            claim.release()
            if slot is not None:
                slot.release()

    def plan_up(self, lease, size, image_id, ssh_public_key):
        name, directory = lease["name"], self.lease_dir(lease["name"])
        tfvars = {"name": name, "vmid": lease["vmid"], "address": lease["address"], "node": NODE, "size": size,
                  "machine": lease.get("machine", "standard"), "lease_id": lease["lease_id"], "image_id": image_id,
                  "ssh_public_key": ssh_public_key}
        write_private(directory / "disposable.tfvars.json", json.dumps(tfvars, indent=2) + "\n")
        self.tofu_init(name)
        plan = directory / "up.tfplan"
        self.tofu(name, "plan", "-input=false", f"-var-file={directory / 'disposable.tfvars.json'}", f"-out={plan}")
        return self.guard_plan(lease, plan, "create")

    def guard_plan(self, lease, plan, action):
        directory = self.lease_dir(lease["name"])
        digest = sha256(plan)  # first: what is shown, guarded and checked is what gets applied, or nothing is
        shown = json.loads(self.tofu(lease["name"], "show", "-json", str(plan), capture=True))
        if not isinstance(shown, dict):
            raise Failure(EXIT_GUARD, "plan JSON is not an object")
        plan_json = directory / f"{plan.stem}.plan.json"
        write_private(plan_json, json.dumps(shown) + "\n")
        problems = plan_violations(shown, lease, action)
        if problems:
            raise Failure(EXIT_GUARD, "plan refused: " + "; ".join(problems))
        if action == "create":
            code, _ = self.netbox("allocation-check", "--cluster", CLUSTER, "--plan-json", str(plan_json), capture=False)
            if code != 0:
                raise Failure(EXIT_CONFLICT if code == 3 else EXIT_GUARD, f"NetBox allocation check failed with exit code {code}")
        write_private(directory / f"{plan.stem}.sha256", f"{digest}  {plan.name}\n")
        log(f"{plan.name} SHA256 {digest}")
        return digest

    def lease_entry(self, name):
        """NetBox's view of one slot (`lease show`). Any failure stops the run: since doku-netbox 0.2.0, exit 2 is a
        configuration or usage error, never a missing command, so there is no fallback."""
        code, out = self.netbox("lease", "show", name)
        if code != 0:
            raise Failure(EXIT_CONFLICT if code == 3 else EXIT_ERROR, f"lease show failed with exit code {code}")
        entry = json.loads(out)
        return entry if isinstance(entry, dict) and entry.get("name") == name else None

    def confirm_lease(self, lease, states=CREATE_STATES):
        """Right before an apply: NetBox holds this slot under our lease id in one of `states`, or exit 3.
        Ownership is the lease id; expiry only marks a slot for reclaim, so a destroy accepts "expired" too."""
        entry = self.lease_entry(lease["name"])
        if not entry or entry.get("state") not in states or entry.get("lease_id") != lease["lease_id"]:
            raise Failure(EXIT_CONFLICT, f"NetBox does not hold {lease['name']} under lease {lease['lease_id']} "
                                         f"(state {entry.get('state') if entry else None!r}, needs {'/'.join(states)}): not applied")
        return True

    def ready_to_apply(self, lease, plan_name, digest, states=CREATE_STATES):
        """Right before an apply: the lease is still ours and the plan file is the one that was guarded."""
        self.confirm_lease(lease, states)
        if sha256(self.lease_dir(lease["name"]) / plan_name) != digest:
            raise Failure(EXIT_GUARD, f"{plan_name} changed after the guard: not applied")

    def configure(self, lease):
        name, ip = lease["name"], host(lease["address"])
        code, _ = self.d.runner.run(["bash", PIN_HOSTKEY, NODE_ADDRESS, lease["vmid"], ip], env={"KNOWN_HOSTS": str(self.d.known_hosts)})
        if code != 0:
            raise Failure(EXIT_VERIFY, f"host key of {ip} not pinned (exit code {code})")
        # The root no longer waits for the guest agent (agent_timeout, TASK-083), so the apply returns while
        # cloud-init still runs package_upgrade. Ansible starts only once cloud-init is done: the two never run apt
        # at the same time. An ordering gate, not a check moved: verify_up still checks cloud_init_done afterwards.
        code, out = self.ssh(ip, f"timeout {CLOUD_INIT_WAIT} cloud-init status --wait --long")
        if not cloud_init_done(code, out):
            # What cloud-init said, on stderr (status lines only: no user data, no key), so a refusal can be read.
            print(f"cloud-init status on {ip}:\n{out[-2000:]}", file=sys.stderr)
            raise Failure(EXIT_VERIFY, f"cloud-init on {ip} did not finish before configuration (exit code {code})")
        inventory = self.lease_dir(name) / "inventory.json"
        write_private(inventory, self.tofu(name, "output", "-json", "ansible_inventory", capture=True))
        hosts = json.loads(inventory.read_text())["all"]["children"]["disposable"]["hosts"]
        if list(hosts) != [name] or hosts[name].get("ansible_host") != ip:
            raise Failure(EXIT_GUARD, f"the root's inventory does not describe exactly {name} at {ip}")
        code, _ = self.d.runner.run([self.d.ansible, "-i", inventory, PLAYBOOK, "--diff",
                                     "-e", f"ansible_ssh_common_args='-o UserKnownHostsFile={self.d.known_hosts}'"],
                                    env={"ANSIBLE_HOST_KEY_CHECKING": "True"})
        if code != 0:
            raise Failure(EXIT_ERROR, f"configure-disposable-vm.yml failed with exit code {code}")

    def ssh(self, ip, command):
        return self.d.runner.run(["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
                                  f"UserKnownHostsFile={self.d.known_hosts}", "-o", "ConnectTimeout=10",
                                  f"{SSH_USER}@{ip}", command], capture=True)

    def verify_up(self, lease):
        name, vmid, ip = lease["name"], lease["vmid"], host(lease["address"])
        checks = {"vm_running": self.d.proxmox.vm_status(NODE, vmid).get("status") == "running"}
        addresses = {a.get("ip-address") for i in self.d.proxmox.agent_interfaces(NODE, vmid) for a in i.get("ip-addresses") or []}
        checks["guest_agent_address"] = ip in addresses
        code, out = self.ssh(ip, "hostname")
        checks["ssh_hostname"] = code == 0 and out.strip() == name
        code, out = self.ssh(ip, f"timeout {CLOUD_INIT_WAIT} cloud-init status --wait --long")
        checks["cloud_init_done"] = cloud_init_done(code, out)
        code, out = self.ssh(ip, "systemctl is-active " + " ".join(SERVICES))
        checks["services_active"] = code == 0 and out.split() == ["active"] * len(SERVICES)
        checks["metrics_node_load1"] = self.wait_for_metrics(name)
        try:
            checks["netbox_active"] = self.confirm_lease(lease)
        except Failure:
            checks["netbox_active"] = False
        failed = [k for k, v in checks.items() if not v]
        if failed:
            raise Failure(EXIT_VERIFY, "verification failed: " + ", ".join(failed))
        return checks

    def wait_for_metrics(self, name):
        deadline = self.d.clock() + METRICS_WAIT
        while True:
            try:
                if self.d.metrics.query(f'node_load1{{instance="{name}"}}'):
                    return True
            except TOOL_ERRORS as error:
                log(f"metrics query failed: {error}")
            if self.d.clock() >= deadline:
                return False
            self.d.sleep(15)

    def leases(self):
        code, out = self.netbox("lease", "list")
        if code != 0:
            raise Failure(EXIT_ERROR, f"lease list failed with exit code {code}")
        data = json.loads(out)
        return data.get("leases", []) if isinstance(data, dict) else data

    def teardown_after_failure(self, lease, applied, owns_dir):
        """Undo a failed up for a validated lease. The caller still holds the slot's lock."""
        try:
            if applied:
                code, outcome = self.down(lease["name"], None, lock_timeout=0, locked=True)
                return {"status": "ok" if code == EXIT_OK else "failed", "error": outcome.get("error"), "checks": outcome.get("checks")}
            self.release(lease)
            return {"status": "ok", "released": True, "archived": self.archive(lease["name"]) if owns_dir else None}
        except (Failure, *TOOL_ERRORS) as error:
            log(f"teardown failed: {as_failure(error)}")
            return {"status": "failed", "error": str(as_failure(error))}

    def release(self, lease):
        code, _ = self.netbox("lease", "release", lease["name"], "--lease-id", lease["lease_id"], capture=False)
        if code != 0:
            raise Failure(EXIT_CONFLICT if code == 3 else EXIT_ERROR, f"lease release failed with exit code {code}")

    def archive(self, name):
        source = self.lease_dir(name)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.d.state_dir / "archive" / f"{name}-{stamp}"
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        return str(target)

    # ── down ──
    def ownership(self, name, owner):
        """Refuse unless everything says the VM is this workflow's own, under this lease. Returns (lease, config|None)."""
        lease_file = self.lease_dir(name) / "lease.json"
        lease = json.loads(lease_file.read_text())
        check_lease(lease)
        if lease["name"] != name:
            raise Failure(EXIT_GUARD, f"lease file names {lease['name']}, not {name}")
        if owner and lease["owner"] != owner:
            raise Failure(EXIT_GUARD, f"{name} is leased to {lease['owner']}, not {owner}")
        vmid = lease["vmid"]
        if vmid not in VMID_RANGE:
            raise Failure(EXIT_GUARD, f"VMID {vmid} outside 901-904")
        located = [r for r in self.d.proxmox.vms() if r.get("vmid") == vmid]
        if not located:
            return lease, None
        if located[0].get("node") != NODE:
            raise Failure(EXIT_GUARD, f"VMID {vmid} is on {located[0].get('node')}, not {NODE}")
        config = self.d.proxmox.vm_config(NODE, vmid)
        if str(lease["lease_id"]) not in urllib.parse.unquote(config.get("description") or ""):
            raise Failure(EXIT_GUARD, f"VM {vmid}'s description does not hold lease {lease['lease_id']}: not ours")
        if TAG not in re.split(r"[;, ]+", config.get("tags") or ""):
            raise Failure(EXIT_GUARD, f"VM {vmid} has no {TAG!r} tag")
        if config.get("name") not in (None, name):
            raise Failure(EXIT_GUARD, f"VM {vmid} is named {config.get('name')}, not {name}")
        return lease, config

    def down(self, name, owner, lock_timeout, locked=False):
        result = {"action": "down", "name": name, "node": NODE, "checks": {}}
        slot = None
        try:
            if not (self.lease_dir(name) / "lease.json").is_file():
                raise Failure(EXIT_GUARD, f"no lease file {self.lease_dir(name) / 'lease.json'}: this workstation did not create {name}")
            if not locked:
                slot = self.slot_lock(name).acquire(lock_timeout)
            lease, config = self.ownership(name, owner)
            result.update(vmid=lease["vmid"], address=lease["address"], lease=lease["lease_id"],
                          owner=lease["owner"], expires=lease["expires"])
            self.tofu_init(name)
            in_state = self.tofu(name, "state", "list", capture=True).split()
            if config is None and in_state:
                raise Failure(EXIT_GUARD, f"VMID {lease['vmid']} is gone but the state still holds {in_state}: resolve by hand")
            if config is not None:
                plan = self.lease_dir(name) / "down.tfplan"
                self.tofu(name, "plan", "-destroy", "-input=false",
                          f"-var-file={self.lease_dir(name) / 'disposable.tfvars.json'}", f"-out={plan}")
                result["plan_sha256"] = digest = self.guard_plan(lease, plan, "delete")
                self.ready_to_apply(lease, "down.tfplan", digest, DESTROY_STATES)
                self.tofu(name, "apply", "-input=false", str(plan))
            destroyed = self.d.clock()
            result["checks"]["known_hosts_cleaned"] = self.forget_host_key(host(lease["address"]))
            self.release(lease)
            result["checks"].update(self.verify_down(lease, destroyed, result["checks"]))
            result["archived"] = self.archive(name)  # still under the slot's lock
            result["status"] = "ok"
            return EXIT_OK, result
        except (Failure, *TOOL_ERRORS) as error:
            failure = as_failure(error)
            result.update(status="failed", error=str(failure))
            log(f"FAILED: {failure}")
            return failure.code, result
        finally:
            if slot is not None:
                slot.release()

    def forget_host_key(self, ip):
        if not self.d.known_hosts.exists():
            return True  # nothing was pinned in this file
        code, _ = self.d.runner.run(["ssh-keygen", "-R", ip, "-f", self.d.known_hosts])
        return code == 0

    def verify_down(self, lease, destroyed, earlier):
        name, vmid = lease["name"], lease["vmid"]
        checks = {"state_empty": self.tofu(name, "state", "list", capture=True).strip() == "",
                  "vmid_absent": not self.vm_present(vmid)}
        leftovers = self.volumes(vmid)
        checks["volumes_absent"] = not leftovers
        checks["slot_reserved"] = not any(isinstance(e, dict) and e.get("name") == name and (e.get("lease_id") or e.get("state") == "leased")
                                          for e in self.leases())
        wait = destroyed + 2 * SCRAPE_INTERVAL - self.d.clock()
        if wait > 0:
            self.d.sleep(wait)
        try:
            # Two scrape intervals after the destroy, the last interval holds no sample of the VM.
            checks["series_stale"] = not self.d.metrics.query(f'count_over_time(node_load1{{instance="{name}"}}[{SCRAPE_INTERVAL}s])')
        except TOOL_ERRORS as error:
            log(f"metrics query failed: {error}")
            checks["series_stale"] = False
        failed = [k for k, v in {**earlier, **checks}.items() if not v]
        if failed:
            raise Failure(EXIT_VERIFY, "teardown verification failed: " + ", ".join(failed) + (f" {leftovers}" if leftovers else ""))
        return checks

    # ── list ──
    def list(self):
        """NetBox's leases and this workstation's lease directories, and what does not match (#816): a directory whose
        lease id NetBox no longer holds (up of that slot exits 3 until it is archived by hand), a lease with no
        directory here (taken elsewhere, or its directory lost). Proxmox is not read: a guest or a volume without a
        lease is DisposableGuestWithoutLease's (the guide)."""
        local = []
        for lease_file in sorted(self.d.state_dir.glob("lab-disp-0*/lease.json")):
            lease = json.loads(lease_file.read_text())
            local.append({k: lease.get(k) for k in ("name", "vmid", "address", "lease_id", "owner", "expires", "size")})
        leases = self.leases()
        held = {(entry.get("name"), entry.get("lease_id")) for entry in leases if entry.get("lease_id")}
        orphans = {"directories_without_lease": [e["name"] for e in local if (e["name"], e["lease_id"]) not in held],
                   "leases_without_directory": sorted(name for name, _ in held if name not in {e["name"] for e in local})}
        return EXIT_OK, {"action": "list", "node": NODE, "leases": leases, "local": local, "orphans": orphans, "status": "ok"}


# ── Entry point ─────────────────────────────────────────────────────────────────────────────────────────────────


def tool(name, override):
    """The program the environment variable `override` names (an operator's or a test's choice), else the one in
    the repository environment, else the one on PATH."""
    if os.environ.get(override):
        return os.environ[override]
    candidate = ROOT / ".venv/bin" / name
    return str(candidate) if candidate.exists() else name


def ttl_seconds(ttl):
    return int(ttl[:-1]) * {"h": 3600, "d": 86400}[ttl[-1]]


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", default=str(ROOT / ".local/disposable"))
    parser.add_argument("--pve-endpoint", default=os.environ.get("DISPOSABLE_PVE_ENDPOINT", f"https://{NODE_ADDRESS}:8006/"))
    parser.add_argument("--cafile", default=os.environ.get("PVE_CA_FILE") or None)
    parser.add_argument("--metrics-url", default=os.environ.get("DISPOSABLE_METRICS_URL", job_metrics.VICTORIAMETRICS_URL))
    parser.add_argument("--known-hosts", default=os.environ.get("KNOWN_HOSTS", str(Path.home() / ".ssh/known_hosts")))
    parser.add_argument("--lock-timeout", type=int, default=300, help="seconds to wait for another run's lock")
    sub = parser.add_subparsers(dest="command", required=True)
    up = sub.add_parser("up")
    up.add_argument("--owner", required=True)
    up.add_argument("--size", choices=sorted(SIZES), default="small")
    up.add_argument("--machine", choices=sorted(MACHINES), default="standard")
    up.add_argument("--ttl", default="24h")
    up.add_argument("--image-id", default=os.environ.get("DISPOSABLE_IMAGE_ID") or None)
    up.add_argument("--ssh-public-key-file", default=str(Path.home() / ".ssh/id_ed25519.pub"))
    up.add_argument("--keep-on-failure", action="store_true")
    down = sub.add_parser("down")
    down.add_argument("--name", required=True)
    down.add_argument("--owner")
    sub.add_parser("list")
    return parser.parse_args(argv)


def execute(args, deps):
    workflow = Workflow(deps, args.pve_endpoint)
    if args.command == "list":
        return workflow.list()
    if args.command == "down":
        if args.owner is not None and not OWNER_RE.match(args.owner):
            raise Failure(EXIT_GUARD, "--owner: letters, digits and . _ @ - only, at most 64 characters")
        return workflow.down(args.name, args.owner, args.lock_timeout)
    if not OWNER_RE.match(args.owner):
        raise Failure(EXIT_GUARD, "--owner: letters, digits and . _ @ - only, at most 64 characters")
    if not TTL_RE.match(args.ttl):
        raise Failure(EXIT_GUARD, "--ttl: a number of hours or days, e.g. 24h or 3d")
    if ttl_seconds(args.ttl) > ttl_seconds(MAX_TTL):
        raise Failure(EXIT_GUARD, f"--ttl: at most {MAX_TTL} (leases.max_ttl of {NETBOX_CONFIG.relative_to(ROOT)})")
    if args.image_id and not IMAGE_RE.match(args.image_id):
        # Only `up` chooses an image; `down` reuses the lease's stored tfvars, whatever storage they name.
        raise Failure(EXIT_GUARD, f"--image-id must be a Debian 13 cloud image in {MEDIA_DATASTORE}:import, not {args.image_id}")
    key_file = Path(args.ssh_public_key_file)
    key = key_file.read_text().strip() if key_file.is_file() else ""
    # Ed25519 only, as the root and its module accept: refused here, before any lease is taken.
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/]+=*( [^\r\n]*)?", key):
        raise Failure(EXIT_GUARD, f"no Ed25519 public SSH key (ssh-ed25519 AAAA… [comment]) in {key_file}")
    return workflow.up(args.owner, args.size, args.ttl, args.image_id, key, args.keep_on_failure, args.lock_timeout,
                       machine=args.machine)


def main(argv=None, deps=None):
    args = parse(argv)
    try:
        if deps is None:
            # The Proxmox client reads its token at the first request: `list` (run with /netbox only) needs none.
            deps = Deps(Runner(), Proxmox(args.pve_endpoint, args.cafile), Metrics(args.metrics_url), args.state_dir,
                        args.known_hosts, doku_netbox=tool("doku-netbox", "DISPOSABLE_DOKU_NETBOX"),
                        tofu=os.environ.get("TOFU", "tofu"), ansible=tool("ansible-playbook", "DISPOSABLE_ANSIBLE_PLAYBOOK"))
        code, result = execute(args, deps)
    except (Failure, *TOOL_ERRORS) as error:
        failure = as_failure(error)
        log(f"FAILED: {failure}")
        code, result = failure.code, {"action": args.command, "status": "failed", "error": str(failure)}
    result["exit_code"] = code
    print(json.dumps(result, indent=2, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
