#!/usr/bin/env python3
"""NetBox inventory reconciliation (M013, ADR-016), on the doku-netbox package (TASK-053).

  scripts/netbox-sync.py discover <source>            read-only snapshot of one Proxmox environment into .local/netbox/
  scripts/netbox-sync.py discover-hardware [device]   hardware facts of the hosts (scripts/host-facts.py over SSH, read-only)
  scripts/netbox-sync.py discover-tailscale           what the members of a tunnel report about themselves (SSH, read-only)
  scripts/netbox-sync.py plan [--output FILE]        what would change in NetBox, and what needs a human decision; the
                                                      plan saved (.local/netbox/plan.json) and its digest printed
  scripts/netbox-sync.py apply --digest D [--plan F]  write that saved plan, as reviewed (refused if it is another one, or
                                                      its objects changed in NetBox since; ADR-034)
  scripts/netbox-sync.py sync                         plan and apply in one run, unreviewed: the 15-minute timer only
  scripts/netbox-sync.py repurpose <device> --observation FILE [--output FILE]
  scripts/netbox-sync.py machine [<device> --observation FILE] [--output FILE]
                                                      the plan that renames the device the machine's identity selects (its
                                                      entry's `renamed_from`), saved with its digest for `apply` (ADR-034)
  scripts/netbox-sync.py icons                        give each device role its picture in the topology diagram (plugin)
  scripts/netbox-sync.py check-plan <root> <plan>     do the VMIDs and addresses of a saved OpenTofu plan agree with NetBox?
  scripts/netbox-sync.py prune                        remove the records inventory.yaml lists under `retired`, nothing else
                                                      (a cable is named by its two ports: `between: [[device, port], [device, port]]`)
  scripts/netbox-sync.py identities                   create the two service accounts and store their API tokens
  scripts/netbox-sync.py export <directory>           write the whole inventory as sorted YAML files (for a history in Git)
  scripts/netbox-sync.py document <page.md>           rewrite the generated part of a documentation page from NetBox
  scripts/netbox-sync.py doku-config [--check]        write services/netbox/doku-netbox.yaml, the configuration the
                                                      doku-netbox CLI reads (leases, allocation check), from inventory.yaml

Three kinds of data, never mixed (services/netbox/inventory.yaml describes the ownership):
  intended   the VMs of the OpenTofu roots (`tofu output`) and what inventory.yaml states (models, devices, ports,
             addresses, what the old guests are): written to NetBox
  observed   what the machines report: a Proxmox API (state, size, disks and hardware addresses of guests; unknown
             guests are created once as "discovered") and the hosts themselves (serial number, processor, memory,
             disks, hardware addresses, link speed, the switch port they are plugged into)
  NetBox     everything a person entered there (rack positions, asset tags, comments, tags, contacts): never
             overwritten outside the fields Git and the observations own

The package doku-netbox (requirements-doku.txt) reads Proxmox answers into a snapshot, computes the plan of the
reconciliation, applies it and checks a saved OpenTofu plan against NetBox. This script holds what is particular
to this homelab: inventory.yaml and its paths, the Proxmox and OpenTofu calls that produce the package's inputs,
and what the package does not do (hardware facts and cables heard through LLDP, Wi-Fi networks, tunnel ends,
prune, identities, icons, export, document). plan and apply create and update; they never delete (`prune`
removes only what inventory.yaml retires). Credentials come from the environment only: PROXMOX_VE_API_TOKEN
(discover), NETBOX_SYNC_TOKEN (plan, apply), NETBOX_READ_TOKEN (check-plan, export, document),
NETBOX_SUPERUSER_PASSWORD (identities, prune).
"""
import datetime
import ipaddress
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import yaml
from doku_netbox import (Config, ConfigError, IntendedMachine, NetBox, NetBoxError, Operation, Plan, PlanError, Planner, Ref, apply_plan,
                         compute_plan, redact_text)
from doku_netbox.allocation import allocation_check, planned_machines
from doku_netbox.hardware import (fill_device, fill_inventory_item, fill_primary_mac, load_observation, plan_device_fields,
                                  reconcile_observation)
from doku_netbox.hosts import plan_repurpose
from doku_netbox.intended import machines_from_tofu_output
from doku_netbox.observe import ObservationError, load_snapshot, observation, parse_disk, parse_nic  # noqa: F401 - parse_* are used by tests/netbox.py
from doku_netbox.observe import discover as observe
from doku_netbox.plan import SENSITIVE, device_ports, guest_note, host, norm, ref, retired_records, slugify, sort_key

sys.path.insert(0, str(Path(__file__).resolve().parent))
from proxmox_read import ProxmoxReader  # noqa: E402 - the scripts' shared Proxmox client
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "services/netbox/inventory.yaml"
# Hosts stopped on purpose and kept (#764): a Git VM named there is recorded `offline`, not `active` (#1101).
PARKED = ROOT / "services/parked-hosts.yaml"
SNAPSHOTS = ROOT / ".local/netbox"
PLAN_FILE = SNAPSHOTS / "plan.json"  # `plan` saves it, `apply --digest` applies it (ADR-034, #1104)
CONFLICTS = SNAPSHOTS / "sync-conflicts.txt"  # `sync` writes the conflicts it left open (fill-only rule, #1104), 0600
NETBOX_DEFAULT_URL = "https://netbox.doku-lab.net"
NETBOX_URL = os.environ.get("NETBOX_URL", NETBOX_DEFAULT_URL)
# The configuration file of the doku-netbox CLI (scripts/disposable-vm.py): generated from inventory.yaml by
# `doku-config`, so inventory.yaml stays the one source; tests/netbox.py fails when the two disagree.
DOKU_CONFIG = ROOT / "services/netbox/doku-netbox.yaml"
SNAPSHOT_MAX_AGE_HOURS = 24
TAGS = {
    "iac": ("IaC", "4caf50", "Defined in Git (OpenTofu roots); the reconciliation overwrites the fields Git owns"),
    "discovered": ("Discovered", "ff9800", "Found on a Proxmox host, not defined in Git; created once, then only compared"),
    "needs-review": ("Needs review", "f44336", "Not verified by a person yet; remove this tag once the record is validated"),
    "lxc": ("LXC", "9e9e9e", "Proxmox container (not a virtual machine)"),
    "gone": ("Not on Proxmox", "b71c1c", "The last discovery did not find this guest on its cluster: the record is out of date. Delete it or "
             "correct it; the tag goes away by itself when the guest is found again"),
    "observed": ("Observed", "03a9f4", "Recorded from what a machine reported (a cable heard through LLDP), not entered by a person"),
}
# What each tag is for in the package (its purposes), and the slug it has here. `observed` is this script's own.
TAG_PURPOSES = {"iac": "iac", "discovered": "discovered", "needs_review": "needs-review", "container": "lxc", "gone": "gone"}
# What the package reconciles from inventory.yaml, as it is written there.
PACKAGE_KEYS = ("site", "sources", "roles", "platforms", "clusters", "address_roles", "prefixes", "ranges", "config_contexts", "device_types",
                "racks", "devices", "cables", "virtual_machines", "addresses", "retired", "services", "device_services", "guests", "ostypes",
                "leases")
# The records only this script writes; the package's apply accepts them in this script's plan (`extra_paths`). The
# inventory items left this list with doku-netbox 0.5.0, whose hardware reconciliation writes them (its own path).
LOCAL_PATHS = frozenset({"dcim/inventory-item-roles", "wireless/wireless-lan-groups", "wireless/wireless-lans",
                         "vpn/tunnel-groups", "vpn/tunnels", "vpn/tunnel-terminations"})
INVENTORY = "dcim/inventory-items"
PART_OBSERVED = ("serial", "part_id", "description")  # a part's fields the host reports: doku-netbox's fill-only rule
PART_KINDS = {"processor": "processor", "memory": "memory module", "disk": "disk"}
ITEM_ROLES = {"processor": ("Processor", "607d8b"), "memory": ("Memory", "3f51b5"), "disk": ("Disk", "795548")}
SOURCE_URL = "https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/"
VMS = "virtualization/virtual-machines"
DEVICES = "dcim/devices"
# What the write account may touch (view, add, change; never delete) and what the read account may see.
SYNC_MODELS = ["dcim.site", "dcim.manufacturer", "dcim.devicetype", "dcim.interfacetemplate", "dcim.devicerole", "dcim.platform",
               "dcim.rack", "dcim.device", "dcim.interface", "dcim.macaddress", "dcim.cable", "dcim.inventoryitem",
               "dcim.inventoryitemrole", "virtualization.clustertype", "virtualization.cluster", "virtualization.virtualmachine",
               "virtualization.vminterface", "virtualization.virtualdisk", "ipam.prefix", "ipam.iprange", "ipam.ipaddress",
               "ipam.role", "ipam.service", "extras.tag", "extras.customfield", "extras.configcontext",
               # the operator, 2027-01-02 (ADR-034): placement and components; created and changed, never deleted
               "dcim.location", "dcim.racktype", "dcim.moduletype", "dcim.modulebay", "dcim.module",
               "wireless.wirelesslangroup", "wireless.wirelesslan", "vpn.tunnelgroup", "vpn.tunnel", "vpn.tunneltermination"]
READ_APPS = ("dcim", "ipam", "virtualization", "tenancy", "extras", "wireless", "vpn")
# What must not be in a public repository (the names of the Wi-Fi networks): an optional file on the workstation
# with the same keys as inventory.yaml; its lists are added to the ones of inventory.yaml.
PRIVATE = SNAPSHOTS / "private.yaml"
PRIVATE_KEYS = ("wireless_lans",)
OVERLAY = SNAPSHOTS / "tailscale.json"
PORT_EXTRAS = ("rf_role", "poe_mode", "poe_type")


# What tofu and ssh inherit: the session, and no value of the secret store under any name (autosync runs this
# script inside `run /pve-management /netbox`, which holds NetBox's own secret key and administrator password).
SESSION_VARIABLES = ("PATH", "HOME", "LANG", "TERM", "TMPDIR", "SSH_AUTH_SOCK", "USER", "SSL_CERT_FILE", "SSL_CERT_DIR")
SESSION_PREFIXES = ("LC_", "XDG_")


def session_env():
    return {k: v for k, v in os.environ.items() if k in SESSION_VARIABLES or k.startswith(SESSION_PREFIXES)}


def die(message):
    print(f"netbox-sync: {redact_text(message)}", file=sys.stderr)
    sys.exit(2)


# ───────────────────────── HTTP (Proxmox, the superuser's token, prune) ─────────────────────────

def http(method, url, headers, body=None):
    try:
        answer = http_json.request(method, url, body=body, headers=headers, timeout=30)
    except http_json.RedirectRefused as error:
        raise RuntimeError(f"{method} {url.split('?')[0]}: {error.reason}") from None
    if answer.status >= 400:
        # The body explains validation errors; it holds field names and messages, not credentials.
        raise RuntimeError(f"{method} {url.split('?')[0]}: HTTP {answer.status} {answer.text[:400]}")
    return answer.json(invalid="raise")


class Proxmox:
    """Read-only client (scripts/proxmox_read.py): it can only send GET requests."""

    def __init__(self, source, token):
        if source.get("insecure"):
            context = ssl._create_unverified_context()  # noqa: S323 - the old host has a self-signed certificate
        else:
            context = ssl.create_default_context(cafile=str(ROOT / source["ca"]))
            # Proxmox node certificates name the host; the endpoint is an IP address listed in the certificate.
        self.reader = ProxmoxReader(source["endpoint"], token, context=context, timeout=30)
        self.base, self.context = self.reader.base, context

    def get(self, path):
        try:
            return self.reader.get(path)
        except urllib.error.HTTPError as error:
            # The body explains validation errors; it holds field names and messages, not credentials.
            raise RuntimeError(f"GET {(self.base + path).split('?')[0]}: HTTP {error.code} {error.read().decode()[:400]}") from None


# ───────────────────────── the package's inputs: configuration, observations, intended machines ─────────────────────────

def package_data(seed, netbox_url=NETBOX_URL):
    """inventory.yaml as the package's configuration: the same lists, and this repository's names for the tags,
    the roots and where they are."""
    data = {key: seed[key] for key in PACKAGE_KEYS if key in seed}
    data["tags"] = {purpose: {"slug": slug, "name": TAGS[slug][0], "color": TAGS[slug][1], "description": TAGS[slug][2]}
                    for purpose, slug in TAG_PURPOSES.items()}
    data["iac"] = {"source": next(iter(seed["sources"])), "description": "terraform/stacks/{root}",
                   "defined_in_url": SOURCE_URL + "terraform/stacks/{root}", "roots": seed.get("iac_roots", [])}
    data["netbox"] = {"url": netbox_url}
    data["snapshot_max_age_hours"] = SNAPSHOT_MAX_AGE_HOURS
    return data


def package_config(seed):
    try:
        return Config(package_data(seed), path=str(SEED.relative_to(ROOT)))
    except ConfigError as error:
        die(str(error))


def doku_config_text():
    """services/netbox/doku-netbox.yaml as it must be: inventory.yaml without the private file (PACKAGE_KEYS never
    name a private key either), the default NetBox address, validated by the package."""
    data = package_data(checked_retired(yaml.safe_load(SEED.read_text())), NETBOX_DEFAULT_URL)
    Config(data, path=str(DOKU_CONFIG.relative_to(ROOT)))
    header = ("# Generated by `scripts/netbox-sync.py doku-config` from services/netbox/inventory.yaml: change that file, then\n"
              "# run the command again (tests/netbox.py fails while this file differs). The configuration of the doku-netbox\n"
              "# CLI (DOKU_NETBOX_CONFIG), as scripts/disposable-vm.py runs it: leases and allocation checks. No secrets: the\n"
              "# token comes from DOKU_NETBOX_TOKEN only.\n")
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=200)


def cmd_doku_config(args):
    if args not in ([], ["--check"]):
        die("usage: netbox-sync.py doku-config [--check]")
    text = doku_config_text()
    if args:
        if not DOKU_CONFIG.exists() or DOKU_CONFIG.read_text() != text:
            die(f"{DOKU_CONFIG.relative_to(ROOT)} differs from inventory.yaml: run `scripts/netbox-sync.py doku-config`")
        print(f"{DOKU_CONFIG.relative_to(ROOT)} agrees with inventory.yaml")
        return
    DOKU_CONFIG.write_text(text)
    print(f"wrote {DOKU_CONFIG.relative_to(ROOT)}")


def discover(source_name, source, client):
    """A snapshot of one Proxmox environment from what `client` answers (GET requests only)."""
    return observe(source_name, client)


def cmd_discover(seed, args):
    if len(args) != 1 or args[0] not in seed["sources"]:
        die(f"usage: netbox-sync.py discover <{'|'.join(seed['sources'])}>")
    token = os.environ.get("PROXMOX_VE_API_TOKEN") or die("set PROXMOX_VE_API_TOKEN in the environment (read access is enough)")
    source = seed["sources"][args[0]]
    snapshot = discover(args[0], source, Proxmox(source, token))
    if snapshot["cluster"] is None:
        print(f"{args[0]}: this token may not read the cluster name; assuming {source['cluster']!r} from inventory.yaml")
        snapshot["cluster"] = source["cluster"]
    elif snapshot["cluster"] != source["cluster"]:
        die(f"{args[0]}: the API reports cluster {snapshot['cluster']!r}, inventory.yaml expects {source['cluster']!r}")
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    target = SNAPSHOTS / f"observed-{args[0]}.json"
    target.write_text(json.dumps(snapshot, indent=1) + "\n")
    print(f"{args[0]}: cluster {snapshot['cluster']}, {len(snapshot['nodes'])} node(s), {len(snapshot['guests'])} guest(s) "
          f"-> {target.relative_to(ROOT)}")


def load_snapshots(seed):
    snapshots, notes = {}, []
    for name in seed["sources"]:
        path = SNAPSHOTS / f"observed-{name}.json"
        if not path.exists():
            notes.append(f"no snapshot of {name}: run `make netbox-discover NETBOX_SOURCE={name}` (its guests are skipped)")
            continue
        snapshots[name] = load_snapshot(json.loads(path.read_text()), name)
    return snapshots, notes


def load_iac(seed):
    """VMs as the roots define them, from `tofu output -json ansible_inventory` of each root. A root marked
    `unapplied: true` (in the repository, never applied: no state anywhere) is skipped without calling tofu; the mark
    beside a state file is refused, so it cannot hide machines that exist. An unmarked root whose output fails stays
    fatal: a state missing on this machine must not read as "no machines"."""
    tofu = os.environ.get("TOFU", "tofu")
    config = package_config(seed)
    machines = []
    for entry in seed["iac_roots"]:
        if entry.get("unapplied"):
            if (ROOT / "terraform/stacks" / entry["root"] / "terraform.tfstate").exists():
                die(f"root {entry['root']}: marked `unapplied` in {SEED.name} but has a terraform.tfstate: "
                    "it has been applied, remove the mark")
            print(f"netbox-sync: root {entry['root']}: not applied yet (marked `unapplied`), skipped", file=sys.stderr)
            continue
        result = subprocess.run([tofu, f"-chdir={ROOT / 'terraform/stacks' / entry['root']}", "output", "-json", "ansible_inventory"],
                                capture_output=True, text=True, env=session_env())
        if result.returncode != 0:
            die(f"root {entry['root']}: `tofu output` failed (the state lives on the operator workstation only)")
        machines += machines_from_tofu_output(config, entry["root"], json.loads(result.stdout))
    return machines


# ───────────────────────── reconciliation ─────────────────────────

class Result:
    """What `reconcile` planned (and, with apply, wrote): the operations as printed, the review lines, and what the
    apply did (doku_netbox ApplyResult: one line per operation, the real counts)."""

    def __init__(self, plan, applied=None):
        self.plan, self.operations, self.review, self.applied = plan, plan.lines(), plan.review, applied


class Journal:
    """NetBox as apply_plan writes to it, with a line for every write: when an apply stops halfway, the package's
    ApplyResult is lost, and this shows what was written before the stop. Field names only, never values."""

    def __init__(self, api):
        self.api, self.lines, self.created, self.updated = api, [], 0, 0

    def list(self, path, query=None):
        return self.api.list(path, query)

    def create(self, path, body):
        created = self.api.create(path, body)
        self.created += 1
        self.lines.append(f"created    {path} #{created['id']}")
        return created

    def update(self, path, object_id, body):
        updated = self.api.update(path, object_id, body)
        self.updated += 1
        self.lines.append(f"updated    {path} #{object_id}: {', '.join(sorted(body))}")
        return updated


class SharedPlanner(Planner):
    """The planner compute_plan builds (`planner_factory`), kept for this script's additions, so that both share
    one cache (an object asked for twice keeps the fields of the first request), the claimed addresses and the
    cabled ports. `requested` remembers which fields each request named. The cables inventory.yaml states are held
    back while `deferred` is a list: the ones a host heard (LLDP) are planned first, as the script always did, and a
    stated cable on a port that has one is reported instead of failing the apply. A Git VM named in `parked` (the
    parked hosts the roots define) is asked for as `offline` where the package asks for every Git VM as `active`, so
    that the package's own comparison plans the create, the change or nothing (#1101). A device declared with
    `cluster: null` (`unclustered`: a host that left its cluster, #1115) is asked for without a cluster, where the
    package names a cluster only when one is given and so would leave the old one in place."""

    def __init__(self, api, parked=frozenset(), unclustered=frozenset()):
        super().__init__(api)
        self.requested, self.deferred, self.parked, self.unclustered = {}, [], frozenset(parked), frozenset(unclustered)

    def ensure(self, label, path, query, fields, update=True, fill=None, **options):
        if path == VMS and fields.get("name") in self.parked and fields.get("status") == "active":
            fields = {**fields, "status": "offline"}
        if path == DEVICES and fields.get("name") in self.unclustered and "device_type" in fields and "cluster" not in fields:
            fields = {**fields, "cluster": None}
        self.requested.setdefault(self.key(path, query), set()).update(fields, fill or {})
        return super().ensure(label, path, query, fields, update, fill, **options)

    def cable(self, label, a, b, fields):
        if self.deferred is None:
            return super().cable(label, a, b, fields)
        self.deferred.append((label, a, b, fields))
        return None

    def heard_cable(self, label, a, b, fields):
        """A cable a host heard (LLDP): planned at once, before the held-back stated ones."""
        return super().cable(label, a, b, fields)

    def stated_cables(self):
        deferred, self.deferred = self.deferred, None
        for cable in deferred:
            self.cable(*cable)


def unclustered_devices(seed):
    """The devices inventory.yaml declares with `cluster: null`: out of every cluster (#1115). A device without the key
    keeps what NetBox holds, as the package does."""
    return frozenset(d["name"] for d in seed.get("devices") or [] if "cluster" in d and d["cluster"] is None)


def parked_hosts(path=PARKED):
    """The names of services/parked-hosts.yaml: hosts stopped on purpose and kept (#764)."""
    return frozenset(entry["host"] for entry in (yaml.safe_load(path.read_text()) or {}).get("parked") or [])


def parked_review(review, machines, snapshot, parked):
    """The package's review lines, with what a parked Git VM changes: stopped is what services/parked-hosts.yaml
    declares (no line), running is the declaration out of date (a line). A guest not observed gets neither (the
    package's reading of the snapshot: its node offline or not answering, its state unknown)."""
    seen = observation(snapshot).observed if snapshot else {}
    expected = {f"vm {m.name}: defined in Git but stopped on Proxmox" for m in machines if m.name in parked}
    lines = [line for line in review if line not in expected]
    for m in machines:
        guest = seen.get(m.vmid)
        if m.name in parked and guest and guest["status"] == "running":
            lines.append(f"vm {m.name}: declared parked ({PARKED.relative_to(ROOT)}) but running on Proxmox, recorded offline: "
                         "remove its entry, or stop it")
    return lines


def reconcile(seed, machines, snapshots, api, apply, facts=None, overlay=None, parked=None):
    """The package's plan for what inventory.yaml, the roots and Proxmox say, completed with what only this script
    reads (hardware facts, Wi-Fi, tunnel ends); with `apply`, that one plan is applied by the package. Guests Proxmox
    cannot describe (their node is offline) are not observed, and the package plans nothing for them (since 0.3.0;
    TASK-116's interim here is gone with the 0.5.0 pin, #1104). A Git VM among the parked hosts
    (`parked`, by default services/parked-hosts.yaml) is recorded `offline`."""
    netbox_url = getattr(api, "url", NETBOX_URL)
    if apply:
        for name, snapshot in snapshots.items():
            if snapshot["age_hours"] > SNAPSHOT_MAX_AGE_HOURS:
                die(f"{name}: snapshot older than {SNAPSHOT_MAX_AGE_HOURS} h; run `make netbox-discover NETBOX_SOURCE={name}`")
    seed, waiting = held_back(seed, api)
    config = package_config(seed)
    try:
        intended = [m if isinstance(m, IntendedMachine) else IntendedMachine.from_mapping(m) for m in machines]
        parked = {m.name for m in intended} & (parked_hosts() if parked is None else frozenset(parked))
        unclustered = unclustered_devices(seed)
        made = []  # compute_plan does not return its planner: the factory keeps the one it builds
        plan = compute_plan(config, intended, snapshots, api, netbox_url=netbox_url,
                            planner_factory=lambda reader: made.append(SharedPlanner(reader, parked, unclustered)) or made[-1])
        (planner,) = made
        assert planner.operations is plan.operations and planner.review is plan.review
        Local(seed, config, plan, planner).complete(intended, snapshots, facts or {}, overlay)
        plan.review[:] = waiting + [operator_hint(line) for line in parked_review(plan.review, intended, snapshots.get(config.iac_source), parked)]
        # The unattended run applies the operations and leaves the conflicts open (the fill-only rule's: never an
        # operation); `plan` and `apply` refuse a plan that holds any (cmd_reconcile, the package's apply).
        applied = apply_saved(Plan.from_json(plan.to_json()), api, netbox_url, accept_conflicts=True) if apply else None
    except PlanError as error:
        die(str(error))
    return Result(plan, applied)


def renames(seed):
    """The renamed devices of inventory.yaml, new name -> old (`renamed_from`, #1104): a repurposed machine keeps its
    NetBox device, which the lifecycle's repurpose renames. The mark stays after the rename: an entry of the old name
    is refused, so that the synchronization can never create the old device again beside the renamed one."""
    names, found = {entry["name"] for entry in seed["devices"]}, {}
    for entry in seed["devices"]:
        old = entry.get("renamed_from")
        if old is None:
            continue
        if not isinstance(old, str) or not old or old == entry["name"] or old in found.values():
            die(f"device {entry['name']}: `renamed_from` must name one other device, once")
        if old in names:
            die(f"device {old}: renamed to {entry['name']} (`renamed_from`); an entry of the old name would be a second device")
        found[entry["name"]] = old
    return found


def held_back(seed, api):
    """inventory.yaml without the renamed devices whose repurpose is not applied yet (NetBox still has the old name and
    not the new one), and a review line for each: planned under its new name, such a device would be created a second
    time. Both names in NetBox is refused. An empty NetBox (no site yet) has nothing to rename: every device is
    created under its name."""
    moved = renames(seed)
    sites = [s for s in api.list("dcim/sites", {"slug": seed["site"]["slug"]}) if s.get("slug") == seed["site"]["slug"]] if moved else []
    if not sites:
        return seed, []
    held, lines = set(), []
    for new, old in sorted(moved.items()):
        has = {name: [d for d in api.list(DEVICES, {"name": name, "site_id": sites[0]["id"]}) if d.get("name") == name] for name in (new, old)}
        if has[new] and has[old]:
            die(f"device {new}: NetBox has a device {new} and a device {old}; the repurpose renames one device: remove the duplicate first")
        if has[old]:
            held.add(new)
            lines.append(f"device {new}: NetBox still calls it {old}; nothing is planned for it until its repurpose is applied "
                         f"(`make netbox-repurpose NETBOX_DEVICE={new} NETBOX_OBSERVATION=<file>`, then `make netbox-apply` with that plan)")
    if not held:
        return seed, []
    kept = dict(seed)
    kept["devices"] = [entry for entry in seed["devices"] if entry["name"] not in held]
    kept["cables"] = [cable for cable in seed.get("cables", []) if not {cable["a"][0], cable["b"][0]} & held]
    return kept, lines


def cmd_repurpose(seed, args):
    """The lifecycle's repurpose of a renamed device (ADR-034; the operator's decision on #1104): the device that holds
    the identity of the machine's hardware observation (`doku.hardware-observation/1`, the collector's; never a name)
    gets the entry's name and role and the state `planned`, the same device object with its history. Reads NetBox only;
    the plan is saved with its digest for `apply`, never applied here. Refused: an observation that selects another
    device than the entry's `renamed_from`, and a plan with conflicts (nothing saved)."""
    if not args or args[0].startswith("-"):
        die("usage: netbox-sync.py repurpose <device> --observation FILE [--output FILE]")
    name, found = args[0], options(args[1:], ("--observation", "--output"))
    old = renames(seed).get(name) or die(f"device {name}: no entry of inventory.yaml with `renamed_from`; a repurpose follows a declared rename")
    entry = next(entry for entry in seed["devices"] if entry["name"] == name)
    source = found.get("--observation") or die("repurpose needs --observation FILE: the machine's doku.hardware-observation/1")
    try:
        data = json.loads(Path(source).read_text())
    except (OSError, ValueError) as error:
        die(f"{source}: not a readable JSON observation ({type(error).__name__})")
    plan = plan_repurpose(NetBox(NETBOX_URL, sync_token()), load_observation(data), name, entry["role"], netbox_url=NETBOX_URL)
    for op in plan.operations:
        if op.before.get("name") not in (old, name):
            die(f"device {name}: the observation selects the device {op.before.get('name')}, not {old}; nothing saved")
    save_for_review(plan, f"device {name}", found.get("--output") or SNAPSHOTS / f"repurpose-{name}.json",
                    "NetBox holds it already under this name and role, planned")


def save_for_review(plan, what, output, nothing):
    """Prints a lifecycle plan and saves it with its digest for `apply`; with a conflict, nothing is saved."""
    for line in plan.lines():
        print(line)
    for line in plan.review:
        print(f"review: {redact_text(line)}")
    if plan.conflicts:
        for conflict in plan.conflicts:
            print(f"conflict: {redact_text(conflict.line())}")
        die(f"{what}: {len(plan.conflicts)} conflict(s) need a person's decision; nothing saved")
    if not plan.operations:
        print(f"{what}: {nothing}; nothing to apply")
        return
    write_private(Path(output), plan.to_json())
    print(f"\nplan saved: {shown(Path(output))}\ndigest: {plan.digest()}")


def cmd_machine(seed, args):
    """What a machine's own hardware observation fills in on its NetBox device (ADR-034, #1296): the serial number, the
    device fields, its parts; only what is empty, a difference is a conflict. Without a device: declares the fields and
    moves each system UUID out of the local context. Reads NetBox only; the plan is saved for `apply`."""
    name = args[0] if args and not args[0].startswith("-") else None
    found = options(args[1 if name else 0:], ("--observation", "--output"))
    api = NetBox(NETBOX_URL, sync_token())
    if name is None:
        plan = plan_device_fields(api, netbox_url=NETBOX_URL)
    else:
        if name not in {entry["name"] for entry in seed["devices"]}:
            die(f"device {name}: not in inventory.yaml")
        source = found.get("--observation") or die("machine <device> needs --observation FILE: its doku.hardware-observation/1")
        try:
            data = json.loads(Path(source).read_text())
        except (OSError, ValueError) as error:
            die(f"{source}: not a readable JSON observation ({type(error).__name__})")
        plan = reconcile_observation(api, load_observation(data), device=name, netbox_url=NETBOX_URL).plan
    save_for_review(plan, f"device {name}" if name else "device fields",
                    found.get("--output") or SNAPSHOTS / f"machine-{name or 'fields'}.json", "NetBox holds all of it already")


def apply_saved(plan, api, netbox_url, expect_digest=None, accept_conflicts=False):
    """The package's apply of one plan, as it was read (nothing recomputed): only the paths its planner writes, and this
    script's records (Wi-Fi, tunnels) for this one apply. With `expect_digest`, any other plan than the reviewed one is
    refused, and so is one whose objects changed in NetBox since it was made (the package's preflight). A plan that holds
    conflicts is refused with nothing written, unless `accept_conflicts` (the unattended `sync` only)."""
    journal = Journal(api)
    try:
        return apply_plan(plan, journal, netbox_url=netbox_url, max_age_hours=SNAPSHOT_MAX_AGE_HOURS, extra_paths=LOCAL_PATHS,
                          expect_digest=expect_digest, accept_conflicts=accept_conflicts)
    except (PlanError, NetBoxError):
        if journal.lines:  # stopped halfway (ApplyRefused writes nothing): what is in NetBox now
            print("\n".join(journal.lines))
            print(f"\nstopped after {journal.created} created, {journal.updated} updated, nothing deleted")
        raise


RETIRED_PREFIX, PACKAGE_RETIRED_HINT = "retired record still in NetBox: ", "; remove it in NetBox"


def operator_hint(line):
    """The package says to remove a retired record in NetBox; here the approved command does it."""
    if line.startswith(RETIRED_PREFIX) and line.endswith(PACKAGE_RETIRED_HINT):
        return line[: -len(PACKAGE_RETIRED_HINT)] + "; remove it with `make netbox-prune`"
    return line


def frozen(path, query):
    """A lookup as a key: the same query, whether it names planned objects or ones NetBox has (the planner's key)."""
    return Planner.key(path, query)


class Local:
    """Adds to the package's plan what only this script knows. An object the plan already creates gets the extra
    fields in its create; an object NetBox has gets them in the plan's update of it, or in an update of its own."""

    def __init__(self, seed, config, plan, planner):
        self.seed, self.config, self.plan = seed, config, plan
        self.r = planner  # the package's own (SharedPlanner): one cache, one set of claims and cabled ports
        self.created = {frozen(op.path, op.lookup): op for op in plan.operations if op.action == "create"}

    def resolve(self, path, query):
        """The object the plan creates (its reference), or the one NetBox has, or None."""
        op = self.created.get(frozen(path, query))
        return Ref(op.id, op.label) if op else self.r.find(path, query)

    def ensure(self, label, path, query, fields, **options):
        """Fields the plan already asked for on the same object stay as the first request set them (a memory maker
        spelled otherwise than the device type's manufacturer of the same slug does not rename it); the others are
        added: to the plan's create, or as an update of the object NetBox has."""
        key = Planner.key(path, query)
        asked = self.r.requested.get(key, set())
        op = self.created.get(frozen(path, query))
        if op is not None:
            added = {name: value for name, value in fields.items() if name not in op.body and name not in asked}
            # The package's lifecycle check, as for its own creates (#1104, comment 4914): a field the lifecycle owns of a
            # device under it (its serial, ...) is not added to the create, and the review says so.
            owned = self.r.lifecycle_owned(path, None, {**op.body, **fields})
            blocked = sorted(added) if owned is None else sorted(name for name in added if name in owned)
            if blocked:
                self.r.review.append(f"{label}: {', '.join(blocked)} belong to the lifecycle of this host; not written by the synchronization")
            op.body.update({name: value for name, value in added.items() if name not in blocked})
            self.r.requested.setdefault(key, set()).update(fields)
            return Ref(op.id, op.label)
        if key in self.r.cache:
            fields = {name: value for name, value in fields.items() if name not in asked}
            if not fields or isinstance(self.r.cache[key], Ref):
                return self.r.cache[key]
            options["current"] = self.r.cache.pop(key)  # read once already: compare the remaining fields with it
        count = len(self.r.operations)
        found = self.r.ensure(label, path, query, fields, **options)
        new = self.r.operations[count:]
        for op in new:
            if op.action == "create":
                self.created[frozen(op.path, op.lookup)] = op
        if len(new) == 1 and new[0].action == "update":
            self.merge(new[0], found)
        return found

    def part(self, label, device, fields, role):
        """One part of a device NetBox has, outside the lifecycle: its observed serial, part number and description by
        doku-netbox's fill-only rule (a part recorded differently is a conflict, never an operation); its role, slot
        label and manufacturer as before, on the record that rule matched (by serial number first, then by name)."""
        observed = {key: fields[key] for key in PART_OBSERVED if fields.get(key)}
        others = {key: value for key, value in fields.items() if key not in PART_OBSERVED and key not in ("device", "name", "discovered")}
        held = [i for i in self.r.api.list(INVENTORY, {"device_id": device["id"]}) if norm(i.get("device")) == device["id"]]

        def same(a, b):  # the rule's matching: a value equal but for case and surrounding space
            return bool(a) and bool(b) and str(a).strip().casefold() == str(b).strip().casefold()
        record = next((i for i in held if same(i.get("serial"), observed.get("serial"))), None) or \
            next((i for i in held if str(i.get("name")).casefold() == fields["name"].casefold()), None)
        start = len(self.r.operations)
        fill_inventory_item(self.r, device, fields["name"], observed, kind=PART_KINDS[role])
        created = [op for op in self.r.operations[start:] if op.action == "create" and op.path == INVENTORY]
        if record is None and created:
            created[0].body.update(others)
        elif record is not None and others:
            self.ensure(f"{label} {fields['name']}", INVENTORY, {"device_id": device["id"], "name": record["name"]}, others)

    def merge(self, op, existing):
        """One update per object, as the reconciliation always printed it: the package's and this one together."""
        earlier = next((o for o in self.r.operations[:-1] if o.action == "update" and o.path == op.path and o.object_id == op.object_id
                        and o.label == op.label and not {"primary_ip4", "primary_mac_address"} & set(o.body)), None)
        if earlier is None:
            return
        self.r.operations.pop()
        earlier.body.update(op.body)
        earlier.before.update(op.before)
        shown = ", ".join(f"{name}: changed" if name in SENSITIVE else f"{name}: {norm(existing.get(name))!r} -> {value!r}"
                          for name, value in sorted(earlier.body.items()))
        earlier.display = f"update  {earlier.label}: {shown}"

    def update(self, label, path, target, body, display):
        """A change written after objects this plan creates exist (their ids are only known then)."""
        before = {name: None if isinstance(target, Ref) else norm(target.get(name)) for name in body}
        self.r.operations.append(Operation(id=f"op{len(self.r.operations) + 1}", action="update", path=path, label=label, display=display,
                                           body=body, object_id=ref(target), before=before))

    def complete(self, machines, snapshots, facts, overlay):
        seed, r = self.seed, self.r
        observed_tag = ref(self.ensure("tag observed", "extras/tags", {"slug": "observed"},
                                       {"name": TAGS["observed"][0], "slug": "observed", "color": TAGS["observed"][1], "description": TAGS["observed"][2]}))
        site = self.resolve("dcim/sites", {"slug": seed["site"]["slug"]})
        item_roles = {slug: self.ensure(f"inventory item role {slug}", "dcim/inventory-item-roles", {"slug": slug}, {"name": name, "slug": slug, "color": color})
                      for slug, (name, color) in ITEM_ROLES.items()} if facts else {}

        # Wi-Fi networks and the radios that carry them. Their names come from the private file (see PRIVATE).
        groups, on_radio = {}, {}
        for entry in seed.get("wireless_lans", []):
            fields = {"ssid": entry["ssid"], "status": entry.get("status", "active"), "description": entry.get("description", ""),
                      "scope_type": "dcim.site", "scope_id": ref(site), **{key: entry[key] for key in ("auth_type", "auth_cipher") if key in entry}}
            if entry.get("group"):
                slug = slugify(entry["group"])
                if slug not in groups:
                    groups[slug] = self.ensure(f"wireless LAN group {slug}", "wireless/wireless-lan-groups", {"slug": slug}, {"name": entry["group"], "slug": slug})
                fields["group"] = ref(groups[slug])
            network = self.ensure(f"wireless LAN {entry['ssid']}", "wireless/wireless-lans", {"ssid": entry["ssid"]}, fields)
            for device_name, port_name in entry.get("radios", []):
                on_radio.setdefault((device_name, str(port_name)), []).append(network)

        # Devices: the serial number, link speed and hardware addresses a host reports, its processor, memory and disks.
        types = {entry["slug"]: entry for entry in seed["device_types"]}
        ports, managed_at, devices = {}, {}, {}
        for entry in seed["devices"]:
            label = f"device {entry['name']}"
            query = {"name": entry["name"], "site_id": ref(site)}
            seen = facts.get(entry["name"])
            serial = seen["system"].get("serial") if seen else None
            # A device NetBox has, outside the lifecycle: what the host reports fills what NetBox holds empty, and a
            # different value is a conflict, never an operation (doku-netbox's fill-only rule, #1104 review finding 3,
            # #1267). A device the plan creates takes the serial in its create; one under the lifecycle goes through the
            # package's lifecycle check, which leaves the serial to the lifecycle.
            found = self.resolve("dcim/devices", query)
            filled = isinstance(found, dict) and entry["name"] not in self.r.lifecycle
            if filled:
                device = devices[entry["name"]] = found
                fill_device(self.r, found, serial=serial)
            else:
                device = devices[entry["name"]] = self.ensure(label, "dcim/devices", query, {"serial": serial}) if serial else found
            heard = {port["name"]: port for port in (seen or {}).get("interfaces", [])}
            own_ports = device_ports(entry, types[entry["type"]])
            for port in own_ports:
                port_label = f"{label} port {port['name']}"
                query = {"device_id": ref(device), "name": port["name"]}
                fields = {}
                carried = on_radio.pop((entry["name"], port["name"]), [])
                if carried and not port.get("rf_role"):
                    die(f"{label}: {port['name']} carries a wireless LAN but is not a radio (no rf_role)")
                if carried and not any(isinstance(network, Ref) for network in carried):
                    fields["wireless_lans"] = sorted(ref(network) for network in carried)
                port_facts = heard.get(port["name"])
                if port_facts and port_facts.get("carrier") and port_facts.get("speed_mbps") and port_facts["kind"] == "physical":
                    fields["speed"] = port_facts["speed_mbps"] * 1000
                interface = ports[(entry["name"], port["name"])] = self.ensure(port_label, "dcim/interfaces", query, fields) if fields else self.resolve(
                    "dcim/interfaces", query)
                if carried and "wireless_lans" not in fields:
                    self.update(port_label, "dcim/interfaces", interface, {"wireless_lans": sorted((ref(n) for n in carried), key=sort_key)},
                                f"update  {port_label}: wireless_lans -> {len(carried)} network(s)")
                if port_facts and port_facts["kind"] != "bridge" and filled and isinstance(interface, dict):
                    fill_primary_mac(r, device, interface, port_facts.get("mac"), label=port_label)  # another primary: a conflict
                elif port_facts and port_facts["kind"] != "bridge":
                    r.hardware_address(port_label, "dcim/interfaces", "interface_id", "dcim.interface", interface, port_facts.get("mac"))
                if port.get("address"):
                    managed_at[host(port["address"])] = entry["name"]
            if seen:
                for name in sorted(set(heard) - {port["name"] for port in own_ports}):
                    r.review.append(f"{label}: the host reports a port {name} that inventory.yaml does not list for {entry['type']}")
                for name in sorted({port["name"] for port in own_ports if port["type"] != "virtual"} - set(heard)):
                    r.review.append(f"{label}: inventory.yaml lists a port {name} that the host does not report")
                for item in hardware_items(seen):
                    role = item.pop("role")
                    fields = {"device": ref(device), "name": item["name"], "role": ref(item_roles[role]), "discovered": True, **item}
                    if item.get("manufacturer"):
                        maker = item["manufacturer"]
                        fields["manufacturer"] = ref(self.ensure(f"manufacturer {maker}", "dcim/manufacturers", {"slug": slugify(maker)},
                                                                 {"name": maker, "slug": slugify(maker)}))
                    if filled:
                        self.part(label, device, fields, role)
                    else:
                        self.ensure(f"{label} {item['name']}", "dcim/inventory-items", {"device_id": ref(device), "name": item["name"]}, fields)
            elif entry.get("facts"):
                r.review.append(f"{label}: no hardware facts read yet; run `make netbox-discover-hardware`")
        for device_name, port_name in sorted(on_radio):
            die(f"wireless_lans: {device_name} has no port {port_name} in inventory.yaml")

        # Cables a host heard the switch announce (LLDP), then the ones inventory.yaml states (planned by the package,
        # held back until now): a port has one cable, the one heard first.
        for name, seen in sorted(facts.items()):
            for local, neighbour in sorted(seen.get("neighbours", {}).items()):
                far = managed_at.get(neighbour.get("management_address"))
                far_port = ports.get((far, neighbour.get("port_id")))
                if ports.get((name, local)) is None or far_port is None:
                    r.review.append(redact_text(f"device {name}: port {local} hears {neighbour.get('system_name') or 'a neighbour'} "
                                                f"(port {neighbour.get('port_id')}) which is not a device and port of inventory.yaml; no cable recorded"))
                    continue
                r.heard_cable(f"cable {name} {local} - {far} {neighbour['port_id']}", ports[(name, local)], far_port,
                        {"tags": [observed_tag], "description": f"As announced by {neighbour.get('system_name') or far} (LLDP)"})
        r.stated_cables()
        self.tunnels(machines, snapshots, overlay, observed_tag)

    def tunnels(self, machines, snapshots, overlay, observed_tag):
        """The end of a tunnel on a guest: the port the overlay gives it, its addresses there and its place in the
        tunnel. Only for guests whose role a tunnel names and that reported (`discover-tailscale`)."""
        seed, r = self.seed, self.r
        tunnel_groups = {entry["slug"]: self.ensure(f"tunnel group {entry['slug']}", "vpn/tunnel-groups", {"slug": entry["slug"]},
                                                    {"name": entry["name"], "slug": entry["slug"], "description": entry.get("description", "")})
                         for entry in seed.get("tunnel_groups", [])}
        tunnels = {}
        for entry in seed.get("tunnels", []):
            tunnels[entry["name"]] = (entry, self.ensure(
                f"tunnel {entry['name']}", "vpn/tunnels", {"name": entry["name"]},
                {"name": entry["name"], "status": entry.get("status", "active"), "encapsulation": entry["encapsulation"],
                 "group": ref(tunnel_groups[entry["group"]]), "description": entry.get("description", "")}))
        source_name = self.config.iac_source
        if source_name not in snapshots:
            return
        cluster_name = self.config.sources[source_name]["cluster"]
        cluster = self.resolve("virtualization/clusters", {"name": cluster_name})
        lan = ipaddress.ip_network(self.config.lan_prefix)
        claimed = {m.vmid for m in machines}
        for guest in snapshots[source_name]["guests"]:
            role = (guest_note(self.config, cluster_name, guest["vmid"]) or {}).get("role")
            if guest["vmid"] in claimed or not role:
                continue
            label = f"{guest['type']} {guest['name']} ({cluster_name} {guest['vmid']})"
            vm = self.resolve(VMS, {"cluster_id": ref(cluster), f"cf_{self.config.custom_fields['vmid']}": guest["vmid"]})
            outside = self.outside(vm, guest, lan)
            for name, (entry, tunnel) in tunnels.items():
                if entry.get("members", {}).get("role") != role:
                    continue
                seen = (overlay or {}).get(str(guest["vmid"]))
                if not seen:
                    r.review.append(f"{label}: member of the tunnel {name} but nothing read from it; run `make netbox-discover-tailscale`")
                    continue
                routes = ", ".join(seen.get("routes") or [])
                port_name = entry["members"]["interface"]
                interface = self.ensure(f"{label} interface {port_name}", "virtualization/interfaces", {"virtual_machine_id": ref(vm), "name": port_name},
                                        {"virtual_machine": ref(vm), "name": port_name,
                                         "description": f"{entry['group'].capitalize()} overlay" + (f"; advertises {routes}" if routes else "")})
                for address in seen.get("addresses", []):
                    fields = {"tags": [observed_tag], "description": seen.get("hostname") or label}
                    if seen.get("dns_name"):
                        fields["dns_name"] = seen["dns_name"]
                    r.address(f"{label} {port_name} address", f"{address}/32", fields, ("virtualization.vminterface", interface))
                fields = {"tunnel": ref(tunnel), "role": entry["members"].get("role_in_tunnel", "peer"),
                          "termination_type": "virtualization.vminterface", "termination_id": ref(interface)}
                if outside is not None:
                    fields["outside_ip"] = ref(outside)
                self.ensure(f"{label} end of the tunnel {name}", "vpn/tunnel-terminations", {"tunnel_id": ref(tunnel), "vminterface_id": ref(interface)},
                            fields)

    def outside(self, vm, guest, lan):
        """The guest's first LAN address, when the plan gives it to the guest's own port: the outside of the tunnel."""
        nic = next((nic for nic in guest["nics"] if nic.get("ip") and ipaddress.ip_interface(nic["ip"]).ip in lan), None)
        if nic is None:
            return None
        interface = self.resolve("virtualization/interfaces", {"virtual_machine_id": ref(vm), "name": nic["name"]})
        query = {"address": host(nic["ip"])}
        op = self.created.get(frozen("ipam/ip-addresses", query))
        if op is not None:
            return Ref(op.id, op.label) if interface is not None and op.body.get("assigned_object_id") == ref(interface) else None
        found = self.r.find("ipam/ip-addresses", query)
        return found if found and interface is not None and found.get("assigned_object_id") == ref(interface) else None


def hardware_items(seen):
    """Processor, memory modules and disks of a host as inventory items (role, name, part, serial, description)."""
    items = []
    cpu = seen.get("cpu") or {}
    if cpu.get("model"):
        items.append({"role": "processor", "name": "CPU", "part_id": cpu["model"][:50],
                      "description": f"{cpu.get('cores')} cores, {cpu.get('threads')} threads"})
    for number, module in enumerate(seen.get("memory_modules", []), 1):
        maker = module.get("manufacturer") or ""
        item = {"role": "memory", "name": f"Memory {number}", "label": (module.get("slot") or "")[:64],
                "part_id": "" if (module.get("part_number") or "Unknown") == "Unknown" else module["part_number"][:50],
                "description": " ".join(str(part) for part in (f"{module['size_mb'] // 1024} GB", module.get("type"), module.get("speed")) if part)}
        if module.get("serial") and not re.fullmatch(r"(?i)unknown|0+|none|not specified", module["serial"]):
            item["serial"] = module["serial"][:50]
        if maker and not re.fullmatch(r"(?i)unknown|0x[0-9a-f]+|not specified", maker):
            item["manufacturer"] = maker
        items.append(item)
    for disk in seen.get("disks", []):
        item = {"role": "disk", "name": disk["name"], "part_id": (disk.get("model") or "")[:50],
                "description": f"{disk['size_gb']} GB {disk.get('transport') or ''}".strip()}
        if disk.get("serial"):
            item["serial"] = disk["serial"][:50]
        items.append(item)
    return items


def load_facts(seed):
    """Hardware facts read by `discover-hardware`, per device name."""
    facts = {}
    for device in seed["devices"]:
        path = SNAPSHOTS / f"hardware-{device.get('facts')}.json"
        if device.get("facts") and path.exists():
            facts[device["name"]] = json.loads(path.read_text())
    return facts


def cmd_discover_hardware(seed, args):
    """Runs scripts/host-facts.py on every device that has `facts` (root SSH, read-only, nothing left behind)."""
    old = {urllib.parse.urlparse(source["endpoint"]).hostname for name, source in seed["sources"].items() if name != next(iter(seed["sources"]))}
    script = (ROOT / "scripts/host-facts.py").read_bytes()
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    failed = 0
    for device in seed["devices"]:
        address = device.get("facts")
        if not address or (args and device["name"] not in args):
            continue
        if address in old:
            die(f"{device['name']}: {address} is the old environment; this command never logs in to it")
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"root@{address}", "python3 - --lldp-seconds 35"],
                                input=script, capture_output=True, timeout=180, env=session_env())
        try:
            read = json.loads(result.stdout)
        except ValueError:
            failed += 1
            print(f"{device['name']}: no facts ({redact_text(result.stderr.decode(errors='replace').strip())[:200]})")
            continue
        target = SNAPSHOTS / f"hardware-{address}.json"
        target.write_text(json.dumps(read, indent=1) + "\n")
        target.chmod(0o600)
        neighbours = ", ".join(f"{port} on {n.get('system_name')} port {n.get('port_id')}" for port, n in sorted(read["neighbours"].items()))
        # A switch may name its port by a hardware address (LLDP port id subtype MAC): shortened, as everywhere.
        print(redact_text(f"{device['name']}: {read['system'].get('manufacturer')} {read['system'].get('version') or read['system'].get('product')}, "
                          f"{len(read['interfaces'])} port(s), {len(read['disks'])} disk(s); {neighbours or 'no neighbour heard'} -> {target.relative_to(ROOT)}"))
    sys.exit(1 if failed else 0)


def cmd_discover_tailscale(seed):
    """Asks every container whose role a tunnel names for its own Tailscale state (`tailscale status`, without
    the other members of the tailnet), through root SSH on its Proxmox node. Reads only; never the old host."""
    source_name = next(iter(seed["sources"]))
    cluster = seed["sources"][source_name]["cluster"]
    config = package_config(seed)
    snapshots, _ = load_snapshots(seed)
    if source_name not in snapshots:
        die(f"no snapshot of {source_name}; run `make netbox-discover NETBOX_SOURCE={source_name}` first")
    wanted = {entry["members"]["role"] for entry in seed.get("tunnels", []) if entry.get("members")}
    nodes = {device["name"]: device["facts"] for device in seed["devices"] if device.get("facts")}
    read, failed = {}, 0
    for guest in snapshots[source_name]["guests"]:
        note = guest_note(config, cluster, guest["vmid"]) or {}
        if note.get("role") not in wanted:
            continue
        label = f"{guest['name']} ({guest['vmid']})"
        node = seed["sources"][source_name].get("device_names", {}).get(guest["node"], guest["node"])
        if guest["type"] != "lxc" or guest["status"] != "running" or node not in nodes:
            failed += 1
            print(f"{label}: not asked (a running container on a node with `facts` is needed)")
            continue
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", f"root@{nodes[node]}",
                                 f"pct exec {int(guest['vmid'])} -- tailscale status --json --peers=false"], capture_output=True, timeout=60,
                                env=session_env())
        try:
            status = json.loads(result.stdout)
            own = status["Self"]
        except (ValueError, KeyError):
            failed += 1
            print(f"{label}: no answer ({redact_text(result.stderr.decode(errors='replace').strip())[:200]})")
            continue
        addresses = [a for a in own.get("TailscaleIPs") or [] if ":" not in a]
        routes = sorted(a for a in own.get("AllowedIPs") or [] if not a.endswith(("/32", "/128")))
        read[str(guest["vmid"])] = {"hostname": own.get("HostName"), "addresses": addresses, "routes": routes,
                                    "dns_name": (own.get("DNSName") or "").rstrip("."), "version": status.get("Version", "").split("-")[0],
                                    "online": bool(own.get("Online"))}
        print(f"{label}: {len(addresses)} address(es), routes {', '.join(routes) or 'none'}, {'online' if own.get('Online') else 'offline'}")
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    OVERLAY.write_text(json.dumps(read, indent=1) + "\n")
    OVERLAY.chmod(0o600)
    print(f"-> {OVERLAY.relative_to(ROOT)}")
    sys.exit(1 if failed else 0)


# A device's parts and the templates of a type: NetBox scopes them by device or device type, a retired entry cannot
# (doku_netbox.plan.retired_query selects by name, slug or address, a guest also by its cluster), so such an entry
# matches that part on every device, as `nic2` did (#1299). A cable names its device at both ends (`between`).
DEVICE_PARTS = re.compile(r"dcim/(interfaces|front-ports|rear-ports|console-ports|console-server-ports|power-ports|"
                          r"power-outlets|device-bays|module-bays|modules|inventory-items|mac-addresses|[a-z-]+-templates)")


def unsafe_retired(entries):
    """The retired entries that could name another device's object: a part or template by its name alone, a cable not
    named by its two ends with their devices."""
    unsafe = []
    for entry in entries or []:
        path = str(entry.get("path", ""))
        if DEVICE_PARTS.fullmatch(path):
            unsafe.append(f"{path} {entry.get('name', '')}: names no device, so it matches that part on every device")
        elif path == "dcim/cables" and not (isinstance(entry.get("between"), list) and len(entry["between"]) == 2
                                            and all(isinstance(end, list) and len(end) == 2 and all(end) for end in entry["between"])):
            unsafe.append(f"{path}: a cable is named by its two ends, [device, port] each (`between`)")
    return unsafe


def checked_retired(seed):
    """The seed, or a stop before anything is read or written: no retired entry may name another device's object."""
    unsafe = unsafe_retired(seed.get("retired"))
    if unsafe:
        die(f"{SEED.name} retired: {'; '.join(unsafe)}. Remove such a record in NetBox by hand, naming its device")
    return seed


def load_seed():
    """inventory.yaml, with the lists of the private file added (PRIVATE_KEYS only); refused with an unsafe retired
    entry."""
    seed = checked_retired(yaml.safe_load(SEED.read_text()))
    if PRIVATE.exists():
        private = yaml.safe_load(PRIVATE.read_text()) or {}
        unknown = sorted(set(private) - set(PRIVATE_KEYS))
        if unknown:
            die(f"{PRIVATE.name}: only {', '.join(PRIVATE_KEYS)} may be given there, not {', '.join(unknown)}")
        for key in PRIVATE_KEYS:
            seed[key] = list(seed.get(key) or []) + list(private.get(key) or [])
    return seed


def report(r, notes, apply):
    if apply:  # what was written, operation by operation, with the real counts
        for line in r.applied.lines:
            print(line)
        print(f"\n{r.applied.summary()}")
    else:
        for line in r.operations:
            print(line)
        creates = sum(1 for line in r.operations if line.startswith("create"))
        print(f"\nplan: {creates} to create, {len(r.operations) - creates} to update, nothing deleted")
    for line in notes + r.review:
        print(f"review: {redact_text(line)}")


def sync_token():
    return os.environ.get("NETBOX_SYNC_TOKEN") or die("set NETBOX_SYNC_TOKEN in the environment (store path /netbox)")


def options(args, allowed):
    """`--name value` pairs of `allowed`; anything else is a usage error."""
    found = {}
    while args:
        if len(args) < 2 or args[0] not in allowed or args[0] in found:
            die(f"usage: {' '.join(f'[{name} …]' for name in allowed)}")
        found[args[0]], args = args[1], args[2:]
    return found


def write_private(path, text):
    """The operator's only: mode 0600 before anything is written, also over an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(text)


def shown(path):
    path = Path(path).resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def cmd_reconcile(seed, apply, output=None):
    """`plan` (saved to `output`, its digest printed: what `apply` is given) or `sync` (`apply`: the timer's unattended
    run, planned and applied at once)."""
    token = sync_token()
    snapshots, notes = load_snapshots(seed)
    overlay = json.loads(OVERLAY.read_text()) if OVERLAY.exists() else None
    r = reconcile(seed, load_iac(seed), snapshots, NetBox(NETBOX_URL, token), apply, load_facts(seed), overlay)
    report(r, notes, apply)
    conflicts = [redact_text(conflict.line()) for conflict in r.plan.conflicts]
    for line in conflicts:
        print(f"conflict: {line}")
    if apply:  # the timer's run: its operations are written, the conflicts wait for a person in the report
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        write_private(CONFLICTS, "".join(f"{line}\n" for line in [f"# netbox-sync {stamp}: {len(conflicts)} conflict(s), left as NetBox holds them", *conflicts]))
        if conflicts:
            print(f"\n{len(conflicts)} conflict(s) left as NetBox holds them, for a person's decision: {shown(CONFLICTS)}")
        return
    if conflicts:
        die(f"the plan holds {len(conflicts)} conflict(s) that need a person's decision (NetBox holds something else than was "
            "observed): nothing saved; correct NetBox or the observation, then plan again")
    if output is not None:
        write_private(output, r.plan.to_json())
        print(f"\nplan saved: {shown(output)}\ndigest: {r.plan.digest()}")


def cmd_plan(seed, args):
    """Refused, nothing saved, when the plan holds a conflict (cmd_reconcile)."""
    cmd_reconcile(seed, False, Path(options(args, ("--output",)).get("--output") or PLAN_FILE))


def cmd_apply(seed, args):
    """The saved plan, applied as it is, by the digest `plan` printed (ADR-034: the reviewed plan is the plan applied):
    another plan, a changed file, a plan older than its snapshots allow or one whose objects changed in NetBox since is
    refused with nothing written. Nothing is recomputed."""
    found = options(args, ("--plan", "--digest"))
    digest = found.get("--digest") or die("apply needs --digest <the digest `make netbox-plan` printed> "
                                          "(the saved plan is applied only as it was reviewed)")
    path = Path(found.get("--plan") or PLAN_FILE)
    try:
        text = path.read_text()
    except FileNotFoundError:
        die(f"{shown(path)}: no saved plan; run `make netbox-plan` and read it first")
    plan = Plan.from_json(text)
    token = sync_token()
    applied = apply_saved(plan, NetBox(NETBOX_URL, token), NETBOX_URL, expect_digest=digest)
    for line in applied.lines:
        print(line)
    print(f"\n{applied.summary()}")
    for line in plan.review:
        print(f"review: {redact_text(line)}")


# ───────────────────────── allocation check for the roots' plans ─────────────────────────

def allocation(machines, api, cluster_name):
    """Compares what a plan wants with what NetBox knows (doku-netbox): a VMID or an address that NetBox gives to
    another machine is a conflict. Read-only."""
    return allocation_check(machines, api, cluster_name)


def cmd_check_plan(seed, args):
    """Run by the roots' plan targets after the plan is saved. Never needed: without NetBox it says so and passes."""
    if len(args) != 2:
        die("usage: netbox-sync.py check-plan <root> <plan file>")
    root, plan_file = args
    token = os.environ.get("NETBOX_READ_TOKEN")
    if not token:
        print("allocation check skipped: no NETBOX_READ_TOKEN in the environment (store path /netbox)")
        return
    shown = subprocess.run([os.environ.get("TOFU", "tofu"), f"-chdir={ROOT / 'terraform/stacks' / root}", "show", "-json", Path(plan_file).name],
                           capture_output=True, text=True, env=session_env())
    if shown.returncode != 0:
        die(f"root {root}: `tofu show` could not read {plan_file}")
    machines = planned_machines(json.loads(shown.stdout))
    cluster = seed["sources"][next(iter(seed["sources"]))]["cluster"]
    try:
        conflicts, notes = allocation(machines, NetBox(NETBOX_URL, token), cluster)
    except (OSError, RuntimeError) as error:
        print(f"allocation check skipped: NetBox did not answer ({redact_text(str(error))[:120]})")
        return
    for line in notes:
        print(f"allocation: {redact_text(line)}")
    for line in conflicts:
        print(f"allocation CONFLICT: {redact_text(line)}", file=sys.stderr)
    if conflicts:
        print("The plan uses a VMID or an address NetBox gives to another machine. Correct terraform.tfvars or the record in NetBox, "
              "then plan again.", file=sys.stderr)
        sys.exit(3)
    print(f"allocation: {len(machines)} machine(s) of the plan agree with NetBox")


# ───────────────────────── service accounts ─────────────────────────

def token_value(created):
    """The string a client sends: v2 tokens are 'nbt_<key>.<token>' (sent as Bearer), v1 tokens are the bare key."""
    if created.get("version") == 2:
        return f"nbt_{created['key']}.{created['token']}"
    return created.get("token") or created.get("key") or die("NetBox returned no token value")


def administrator(purpose):
    """The superuser has no standing API token: one that expires in ten minutes is provisioned from the password.
    Returns the client and the header that `prune` deletes with (the package's client cannot delete)."""
    password = os.environ.get("NETBOX_SUPERUSER_PASSWORD") or die("set NETBOX_SUPERUSER_PASSWORD in the environment (store path /netbox)")
    expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    admin = http("POST", f"{NETBOX_URL}/api/users/tokens/provision/", {}, {
        "username": "admin", "password": password, "expires": expires, "write_enabled": True,
        "description": f"netbox-sync.py {purpose} (expires after ten minutes)"})
    token = token_value(admin)
    return NetBox(NETBOX_URL, token), {"Authorization": f"{'Bearer' if token.startswith('nbt_') else 'Token'} {token}"}


def prune(seed, api, remove):
    """Removes the records inventory.yaml lists under `retired`, and nothing else. `remove(path, id)` deletes one
    record; NetBox refuses when something still refers to it, which is reported and left as it is."""
    lines, refused = [], 0
    for entry in seed.get("retired", []):
        query, found = retired_records(api, entry)
        if len(found) > 1 and not entry.get("every"):
            die(f"retired: {entry['path']} {query} matches {len(found)} records")
        if not found:
            lines.append(f"gone     {entry['path']} {query}")
            continue
        for record in found:
            try:
                remove(entry["path"], record["id"])
                lines.append(f"removed  {entry['path']} {query} ({entry['reason']})")
            except RuntimeError as error:
                refused += 1
                lines.append(f"refused  {entry['path']} {query}: {str(error)[:300]}")
    return lines, refused


def cmd_prune(seed):
    api, headers = administrator("prune")
    lines, refused = prune(seed, api, lambda path, object_id: http("DELETE", f"{api.url}/api/{path}/{object_id}/", headers))
    print("\n".join(lines) or "nothing is listed under retired")
    sys.exit(1 if refused else 0)


def role_icons(seed, api):
    """The picture each device role has in the topology diagram (plugin netbox-topology-views): role id -> file
    of the plugin's own pictures. Roles without `icon` keep the plugin's choice (a file named after the role)."""
    ids = {role["slug"]: role["id"] for role in api.list("dcim/device-roles")}
    return {str(ids[role["slug"]]): f"/static/netbox_topology_views/img/{role['icon']}.svg"
            for role in seed["roles"] if role.get("icon") and role["slug"] in ids}


def cmd_icons(seed):
    token = os.environ.get("NETBOX_SYNC_TOKEN") or die("set NETBOX_SYNC_TOKEN in the environment (store path /netbox)")
    api = NetBox(NETBOX_URL, token)
    icons = role_icons(seed, api)
    try:
        api.create("plugins/netbox_topology_views/images/save", icons)
    except RuntimeError as error:
        die(f"the topology plugin did not take the role pictures: {str(error)[:200]}")
    print(f"topology diagram: {len(icons)} device roles have their picture")


def cmd_identities(seed):
    api, _ = administrator("identities")
    readable = sorted(f"{t['app_label']}.{t['model']}" for app in READ_APPS for t in api.list("core/object-types", {"app_label": app}))
    accounts = (("inventory-sync", "NETBOX_SYNC_TOKEN", True, SYNC_MODELS, ["view", "add", "change"]),
                ("automation-read", "NETBOX_READ_TOKEN", False, readable, ["view"]))
    lines = []
    for username, variable, write, models, actions in accounts:
        found = api.list("users/users", {"username": username})
        user = found[0] if found else api.create("users/users", {"username": username, "password": os.urandom(30).hex(), "is_active": True})
        body = {"name": username, "description": "Managed by scripts/netbox-sync.py identities", "enabled": True,
                "object_types": models, "actions": actions, "users": [user["id"]]}
        permission = api.list("users/permissions", {"name": username})
        api.update("users/permissions", permission[0]["id"], body) if permission else api.create("users/permissions", body)
        if os.environ.get(variable):
            print(f"{username}: account and permission ensured; {variable} is already in the store, no new token")
            continue
        created = api.create("users/tokens", {"user": user["id"], "write_enabled": write, "description": f"{variable} (secret store path /netbox)"})
        lines.append(f"{variable}={token_value(created)}")
        print(f"{username}: account, permission ({', '.join(actions)}) and a new token created")
    if lines:
        stored = subprocess.run([sys.executable, str(ROOT / "scripts/secrets.py"), "set", "/netbox"], input="\n".join(lines) + "\n", text=True)
        if stored.returncode != 0:
            die("the tokens were created but not stored; delete them in NetBox (Admin > API tokens) and run again")


# ───────────────────────── export (a readable copy for a history in Git) ─────────────────────────

EXPORTED = ("dcim/sites", "dcim/manufacturers", "dcim/device-types", "dcim/interface-templates", "dcim/device-roles", "dcim/platforms",
            "dcim/racks", "dcim/devices", "dcim/interfaces", "dcim/cables", "dcim/inventory-items", "virtualization/cluster-types",
            "virtualization/clusters", "virtualization/virtual-machines", "virtualization/interfaces", "virtualization/virtual-disks",
            "ipam/roles", "ipam/prefixes", "ipam/ip-ranges", "ipam/ip-addresses", "ipam/services",
            "wireless/wireless-lan-groups", "wireless/wireless-lans", "vpn/tunnel-groups", "vpn/tunnels", "vpn/tunnel-terminations",
            "extras/tags", "extras/custom-fields", "extras/config-contexts")
VOLATILE = ("url", "display", "display_url", "created", "last_updated", "config_context", "owner")


def plain(value):
    """An API value without what changes on its own: related objects become their name, counters and dates go."""
    if isinstance(value, dict):
        if "id" in value and "url" in value:  # a related object
            return value.get("slug") or value.get("name") or value.get("address") or value.get("display")
        if set(value) == {"value", "label"}:
            return value["value"]
        return {key: plain(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def export(api, directory):
    written = {}
    for path in EXPORTED:
        records = []
        for item in sorted(api.list(path), key=lambda item: item["id"]):
            record = {key: plain(value) for key, value in sorted(item.items())
                      if key not in VOLATILE and not key.endswith("_count") and value not in (None, "", [], {})}
            if path == "extras/config-contexts":
                record["data"] = item["data"]
            records.append(record)
        target = directory / f"{path.replace('/', '-')}.yaml"
        target.write_text(yaml.safe_dump(records, sort_keys=True, allow_unicode=True, width=120))
        written[target.name] = len(records)
    return written


def cmd_export(args):
    if len(args) != 1:
        die("usage: netbox-sync.py export <directory>")
    token = os.environ.get("NETBOX_READ_TOKEN") or die("set NETBOX_READ_TOKEN in the environment (store path /netbox)")
    directory = Path(args[0])
    directory.mkdir(parents=True, exist_ok=True)
    written = export(NetBox(NETBOX_URL, token), directory)
    print(f"{sum(written.values())} records in {len(written)} files -> {directory}")


# ───────────────────────── the inventory as a page of the documentation ─────────────────────────

GENERATED = ("<!-- netbox:generated:start -->", "<!-- netbox:generated:end -->")
UNLISTED_ROLES = ("desktop", "template")  # personal machines: counted, not named, in a public repository


def named(value, *keys):
    """The readable part of a related object as the API nests it."""
    if isinstance(value, dict):
        return next((value[key] for key in (*keys, "name", "model", "address", "label", "display") if value.get(key)), "")
    return "" if value is None else value


def table(headers, rows):
    def cell(value):
        return str("" if value is None else value).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    return "\n".join(lines + ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows])


def size(megabytes):
    return "" if not megabytes else f"{megabytes / 1024:g} GB"


SERIAL_SHORTEST = 4  # a shorter serial is too common a string to judge a name by


def serial_in_name(path, records):
    """The records of one path whose name holds their own serial number, case ignored: their path and NetBox id only,
    never the name or the serial (#1299: disk items named after their serial put it on the public page)."""
    return [f"{path} {record.get('id', '?')}" for record in records
            if len(serial := str(record.get("serial") or "").strip().lower()) >= SERIAL_SHORTEST
            and serial in str(record.get("name") or "").lower()]


def document(api):
    """The inventory as Markdown: what NetBox holds, without serial numbers, hardware addresses or the names of
    personal machines. The same inventory gives the same text. Refused, nothing written, while a device or hardware
    item is named with its own serial number: a name is printed, a serial never."""
    def end(termination):
        port = termination.get("object") or {}
        return f"{named(port.get('device'))} {port.get('name', '')}".strip()

    def tags(item):
        return {tag["slug"] for tag in item.get("tags") or []}

    def address_key(item):
        return ipaddress.ip_interface(item["address"])

    devices = sorted(api.list("dcim/devices"), key=lambda d: d["name"])
    items = sorted(api.list("dcim/inventory-items"), key=lambda i: (named(i.get("device")), named(i.get("role")), i["name"]))
    leaking = serial_in_name("dcim/devices", devices) + serial_in_name("dcim/inventory-items", items)
    if leaking:
        die(f"{len(leaking)} record(s) are named with their own serial number: {', '.join(leaking)}. Rename each in NetBox "
            "(its field name; a disk by its position, for example) and run this again: nothing was written")
    out = ["## Devices", "", table(
        ["Device", "Role", "Model", "Address", "Rack", "Status", "Description"],
        [[d["name"], named(d.get("role")), f"{named((d.get('device_type') or {}).get('manufacturer'))} {named(d.get('device_type'), 'model')}".strip(),
          named(d.get("primary_ip4"), "address"), " ".join(str(x) for x in (named(d.get("rack")), f"U{d['position']:g}" if d.get("position") else "") if x),
          named(d.get("status"), "label") + (" (to verify)" if "needs-review" in tags(d) else ""), d.get("description", "")] for d in devices])]
    cables = sorted(([sorted(end(t) for t in c.get("a_terminations") or []), sorted(end(t) for t in c.get("b_terminations") or []), c] for c in api.list("dcim/cables")),
                    key=lambda row: (row[0], row[1]))
    out += ["", "## Cabling", "", table(["From", "To", "Cable", "Known from"],
                                         [[", ".join(a), ", ".join(b), named(c.get("type"), "label"),
                                           "announced by the switch (LLDP)" if "observed" in tags(c) else "entered"] for a, b, c in cables])
            if cables else "No cable is recorded."]
    out += ["", "## Hardware of the hosts", "", table(["Device", "Part", "Kind", "Model", "Details"],
                                                      [[named(i.get("device")), i["name"], named(i.get("role")), i.get("part_id", ""), i.get("description", "")] for i in items])
            if items else "No hardware was read yet (`make netbox-discover-hardware`)."]
    out += ["", "## Networks", "", table(["Prefix", "Role", "Status", "Description"],
                                         [[x["prefix"], named(x.get("role")), named(x.get("status"), "label"), x.get("description", "")]
                                          for x in sorted(api.list("ipam/prefixes"), key=lambda x: ipaddress.ip_network(x["prefix"]))]),
            "", table(["Address range", "For", "Description"],
                      [[f"{x['start_address'].split('/')[0]} to {x['end_address'].split('/')[0]}", named(x.get("role")), x.get("description", "")]
                       for x in sorted(api.list("ipam/ip-ranges"), key=lambda x: ipaddress.ip_interface(x["start_address"]))])]
    machines = api.list("virtualization/virtual-machines")
    out += ["", "## Virtual machines and containers"]
    for cluster in sorted({named(m.get("cluster")) for m in machines}):
        mine = sorted((m for m in machines if named(m.get("cluster")) == cluster), key=lambda m: ((m.get("custom_fields") or {}).get("proxmox_vmid") or 0, m["name"]))
        listed = [m for m in mine if (m.get("role") or {}).get("slug") not in UNLISTED_ROLES]
        out += ["", f"### Cluster {cluster}", "", table(
            ["Name", "VMID", "Host", "Role", "System", "vCPU", "Memory", "Disk", "Address", "Status", "Description"],
            [[m["name"], (m.get("custom_fields") or {}).get("proxmox_vmid") or "", named(m.get("device")), named(m.get("role")), named(m.get("platform")),
              f"{m['vcpus']:g}" if m.get("vcpus") else "", size(m.get("memory")), size(m.get("disk")), named(m.get("primary_ip4"), "address"),
              named(m.get("status"), "label") + (" (to verify)" if "needs-review" in tags(m) else ""), m.get("description", "")] for m in listed])]
        if len(listed) != len(mine):
            out += ["", f"{len(mine) - len(listed)} desktop and template machines of this cluster are in NetBox and not listed here."]
    # Tunnels and radios: who takes part, not the addresses or names inside the tailnet, nor the Wi-Fi names.
    ends = api.list("vpn/tunnel-terminations")
    tunnels = sorted(api.list("vpn/tunnels"), key=lambda t: t["name"])
    out += ["", "## Tunnels", "", table(
        ["Tunnel", "Kind", "Group", "Members", "Description"],
        [[t["name"], named(t.get("encapsulation"), "label"), named(t.get("group")),
          ", ".join(sorted(f"{named((e.get('termination') or {}).get('virtual_machine') or (e.get('termination') or {}).get('device'))} "
                           f"{(e.get('termination') or {}).get('name', '')}".strip() for e in ends if (e.get("tunnel") or {}).get("id") == t["id"])),
          t.get("description", "")] for t in tunnels]) if tunnels else "No tunnel is recorded."]
    radios = sorted((i for i in api.list("dcim/interfaces") if i.get("rf_role")), key=lambda i: (named(i.get("device")), i["name"]))
    out += ["", "## Wi-Fi radios", "", table(
        ["Device", "Radio", "Standard", "Role", "Networks carried", "Description"],
        [[named(i.get("device")), i["name"], named(i.get("type"), "label"), named(i.get("rf_role"), "label"), len(i.get("wireless_lans") or []),
          i.get("description", "")] for i in radios]) if radios else "No radio is recorded.",
            "", "The names of the Wi-Fi networks and the addresses inside the tailnet are in NetBox only."]
    tailnets = [ipaddress.ip_network(x["prefix"]) for x in api.list("ipam/prefixes") if (x.get("role") or {}).get("slug") == "overlay"]
    addresses = sorted((a for a in api.list("ipam/ip-addresses") if not any(address_key(a).ip in net for net in tailnets)), key=address_key)
    out += ["", "## Addresses", "", table(
        ["Address", "On", "Name", "Kind", "Description"],
        [[a["address"], " ".join(str(x) for x in (named((a.get("assigned_object") or {}).get("device") or (a.get("assigned_object") or {}).get("virtual_machine")),
                                                   (a.get("assigned_object") or {}).get("name", "")) if x),
          a.get("dns_name", ""), " ".join(x for x in (named(a.get("status"), "label"), named(a.get("role"), "label")) if x and x != "Active"),
          a.get("description", "")] for a in addresses])]
    services = sorted(api.list("ipam/services"), key=lambda x: (named(x.get("parent")), x["name"]))
    out += ["", "## Services", "", table(["Machine", "Service", "Protocol", "Ports", "Description"],
                                         [[named(x.get("parent")), x["name"], named(x.get("protocol"), "label"), ", ".join(str(port) for port in x.get("ports") or []),
                                           x.get("description", "")] for x in services])]
    return redact_text("\n".join(out)) + "\n"  # a hardware address a person typed into a description stays out too


def cmd_document(args):
    """Rewrites the generated part of a page (between the two markers); the rest of the page is left as it is."""
    if len(args) != 1:
        die("usage: netbox-sync.py document <page.md>")
    token = os.environ.get("NETBOX_READ_TOKEN") or die("set NETBOX_READ_TOKEN in the environment (store path /netbox)")
    page = Path(args[0])
    text = page.read_text()
    if text.count(GENERATED[0]) != 1 or text.count(GENERATED[1]) != 1:
        die(f"{page}: the page must hold the two markers {GENERATED[0]} and {GENERATED[1]} once each")
    head, rest = text.split(GENERATED[0])
    new = head + GENERATED[0] + "\n" + document(NetBox(NETBOX_URL, token)) + GENERATED[1] + rest.split(GENERATED[1])[1]
    if new == text:
        print(f"{page}: unchanged")
        return
    today = datetime.date.today().isoformat()
    page.write_text(re.sub(r"(?m)^updated: .*$", f"updated: {today}", new, count=1))
    print(f"{page}: rewritten from NetBox")


def run(argv):
    if argv and argv[0] == "export":
        return cmd_export(argv[1:])
    if argv and argv[0] == "document":
        return cmd_document(argv[1:])
    if argv and argv[0] == "doku-config":
        return cmd_doku_config(argv[1:])
    if not argv or argv[0] not in ("discover", "discover-hardware", "discover-tailscale", "plan", "apply", "sync", "repurpose", "machine", "icons",
                                   "prune", "identities", "check-plan"):
        die("usage: netbox-sync.py discover <source> | discover-hardware [device ...] | discover-tailscale | plan [--output FILE] | "
            "apply --digest D [--plan FILE] | sync | repurpose <device> --observation FILE [--output FILE] | machine [<device> --observation FILE] [--output FILE] | icons | prune | identities | check-plan <root> <plan> | export <directory> | "
            "document <page> | doku-config [--check]")
    seed = load_seed()
    if argv[0] == "discover":
        cmd_discover(seed, argv[1:])
    elif argv[0] == "discover-hardware":
        cmd_discover_hardware(seed, argv[1:])
    elif argv[0] == "discover-tailscale":
        cmd_discover_tailscale(seed)
    elif argv[0] == "prune":
        cmd_prune(seed)
    elif argv[0] == "icons":
        cmd_icons(seed)
    elif argv[0] == "check-plan":
        cmd_check_plan(seed, argv[1:])
    elif argv[0] == "identities":
        cmd_identities(seed)
    elif argv[0] == "plan":
        cmd_plan(seed, argv[1:])
    elif argv[0] == "apply":
        cmd_apply(seed, argv[1:])
    elif argv[0] == "repurpose":
        cmd_repurpose(seed, argv[1:])
    elif argv[0] == "machine":
        cmd_machine(seed, argv[1:])
    else:
        if argv[1:]:
            die("usage: netbox-sync.py sync")
        cmd_reconcile(seed, apply=True)


def main(argv):
    """Refusals of the package are reported as the script reported its own: a line on standard error, exit 2 for
    an input that cannot be used, exit 1 when NetBox refused or did not answer. The package never shows the token."""
    try:
        run(argv)
    except (PlanError, ConfigError, ObservationError) as error:
        die(str(error))
    except NetBoxError as error:
        print(f"netbox-sync: {redact_text(str(error))}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
