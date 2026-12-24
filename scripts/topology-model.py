#!/usr/bin/env python3
"""The topology model (work package #430, docs/architecture/topology-in-grafana.md, ADR-032): NetBox and the
relationships Git declares, projected into a small set of bounded series in VictoriaMetrics, which every topology view
reads.

    topology-model.py print [--series]   read and project; print the counts by kind and confidence (and the series)
    topology-model.py push               read, project, push once (scripts/job_metrics.py)

Three parts, kept apart so that the projection is tested without NetBox, a network or a token (tests/topology-model.py):

- read: NetBox over its API with the read-only token (NETBOX_READ_TOKEN, store path /netbox; GET only, every list read
  to its announced count), the Git declarations (ansible/vars/edge.yml, ansible/vars/postgresql-apps.yml,
  services/garage/buckets.yaml) and what the inventory job itself observed (.local/netbox/: the hosts' hardware facts,
  the Proxmox snapshot), with the time each was taken;
- project: a pure function from those inputs to entities and links, each with its evidence, its confidence and the time
  its evidence was last seen;
- push: the whole model in one request, or nothing.

All or nothing: a read that fails, times out or returns fewer records than its count publishes nothing; the reason is
printed and the exit status is 1. The previous model stays in VictoriaMetrics, and the views read it with
`last_over_time`. `make netbox-autosync` runs `push` after the inventory sync and ignores its status, so the sync's own
result is never changed by it.

Only private and reserved address space enters the model: a prefix or an address outside it is left out and counted,
never published or printed (by its NetBox id only).

Beside the model, the same push carries three series per disposable-VM slot (#816; docs/guides/disposable-vm.md),
from what this job already reads: the lease's expiry (the slot's NetBox record whenever it carries a lease id, its
status aside: a stopped VM's record is offline; 0 without a lease), whether a guest
with the slot's VMID exists (the Proxmox snapshot; not written without one) and whether the slot is kept past its lease
on purpose (services/netbox/disposable-kept.yaml). The alerts DisposableLeaseExpired and DisposableGuestWithoutLease
read them; nothing is ever removed by them.
"""
from __future__ import annotations

import datetime
import ipaddress
import json
import os
import re
import sys
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule (scripts/http_json.py)
import job_metrics  # noqa: E402 - VictoriaMetrics' address and the push (scripts/job_metrics.py)

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "services/netbox/inventory.yaml"
SNAPSHOTS = ROOT / ".local/netbox"
LEASE_POOLS = ROOT / "services/netbox/doku-netbox.yaml"
KEPT = ROOT / "services/netbox/disposable-kept.yaml"
NETBOX_URL = os.environ.get("NETBOX_URL", "https://netbox.doku-lab.net")
PRODUCER = "netbox-autosync"
PAGE = 250
TIMEOUT = 30

# What is read from NetBox: name -> API list. GET only, with the read-only token.
LISTS = {
    "devices": "dcim/devices",
    "interfaces": "dcim/interfaces",
    "cables": "dcim/cables",
    "prefixes": "ipam/prefixes",
    "addresses": "ipam/ip-addresses",
    "vms": "virtualization/virtual-machines",
}

# The only address space that may appear: private (RFC 1918, RFC 4193), shared (RFC 6598: the tailnet), loopback and
# link-local. Anything else, documentation ranges included, is left out.
ALLOWED = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "fc00::/7", "fe80::/10", "::1/128"))

LAYERS = ("l2", "l3", "workloads", "applications")
CONFIDENCE = ("confirmed", "observed", "declared", "inferred", "unknown")
EVIDENCE = ("netbox-entered", "lldp-heard", "proxmox", "netbox-ipam", "git-edge", "git-postgresql", "git-garage")
NODE_KINDS = ("device", "port", "prefix", "vm", "service", "bucket")
EDGE_KINDS = ("cable", "contains", "member", "route", "uses")
NODE_LABELS = ("id", "kind", "name", "layer", "parent", "group", "evidence", "confidence")
EDGE_LABELS = ("id", "source", "target", "layer", "kind", "source_port", "target_port", "evidence", "confidence")
NAME = re.compile(r"[A-Za-z0-9._@+-]+")
VALUE = re.compile(r"[A-Za-z0-9._@+:/>-]{0,200}")


class ReadError(Exception):
    """A source that could not be read completely: nothing is published."""


class ProjectionError(Exception):
    """Inputs that cannot be projected safely (two entities with one id): nothing is published."""


@dataclass
class Model:
    nodes: dict = field(default_factory=dict)      # id -> labels
    edges: dict = field(default_factory=dict)      # id -> labels
    seen: dict = field(default_factory=dict)       # id -> unix time the evidence was last seen
    notes: list = field(default_factory=list)      # what was left out, and why (no address, no secret)


# ───────────────────────── read ─────────────────────────

def read_netbox(url, token, request=http_json.request):
    """Every list of LISTS, complete: the pages are followed by offset and their total must equal the announced count."""
    if not token:
        raise ReadError("NETBOX_READ_TOKEN is not set (store path /netbox)")
    auth = f"{'Bearer' if token.startswith('nbt_') else 'Token'} {token}"
    data = {}
    for name, path in LISTS.items():
        records, count, offset = [], None, 0
        while True:
            query = urllib.parse.urlencode({"limit": PAGE, "offset": offset, "exclude": "config_context"})
            target = f"{url.rstrip('/')}/api/{path}/?{query}"
            try:
                answer = request("GET", target, auth=auth, timeout=TIMEOUT)
            except OSError as error:
                raise ReadError(http_json.redact(f"{path}: {error}", [token])) from None
            if answer.status != 200:
                raise ReadError(f"{path}: HTTP {answer.status}")
            page = answer.json(invalid="none")
            if not isinstance(page, dict) or not isinstance(page.get("results"), list) or not isinstance(page.get("count"), int):
                raise ReadError(f"{path}: not a NetBox list")
            if count is not None and page["count"] != count:
                raise ReadError(f"{path}: the count changed while reading ({count} -> {page['count']})")
            count = page["count"]
            records += page["results"]
            offset += len(page["results"])
            if not page["results"] or offset >= count:
                break
        if len(records) != count:
            raise ReadError(f"{path}: {len(records)} of {count} records read")
        data[name] = records
    return data


def read_declarations(root=ROOT):
    """The relationships Git declares, as the files hold them."""
    edge = yaml.safe_load((root / "ansible/vars/edge.yml").read_text())
    postgresql = yaml.safe_load((root / "ansible/vars/postgresql-apps.yml").read_text())
    garage = yaml.safe_load((root / "services/garage/buckets.yaml").read_text())
    return {"edge_sites": edge.get("edge_sites", []), "postgresql_apps": postgresql.get("postgresql_apps", []),
            "garage_keys": garage.get("keys", {}), "garage_buckets": garage.get("buckets", {})}


def read_observations(seed_path=SEED, snapshots=SNAPSHOTS):
    """What the inventory job observed, with when: each host's hardware facts (the ports on which it heard a
    neighbour by LLDP; written only after a successful read, so the file's time is the read's) and the Proxmox
    snapshot of the first source (the guests it listed; same rule). A missing file is no observation, not an error."""
    seed = yaml.safe_load(seed_path.read_text())
    facts = {}
    for device in seed.get("devices", []):
        path = snapshots / f"hardware-{device.get('facts')}.json"
        if device.get("facts") and path.exists():
            facts[device["name"]] = {"time": path.stat().st_mtime,
                                     "heard": sorted(json.loads(path.read_text()).get("neighbours", {}))}
    source = next(iter(seed.get("sources", {})), None)
    path = snapshots / f"observed-{source}.json"
    guests = None
    if source and path.exists():
        listed = json.loads(path.read_text()).get("guests", [])
        guests = {"time": path.stat().st_mtime, "names": sorted(g["name"] for g in listed if g.get("name")),
                  "vmids": sorted(g["vmid"] for g in listed if isinstance(g.get("vmid"), int))}
    return {"facts": facts, "guests": guests}


def read_disposable(pools_path=LEASE_POOLS, kept_path=KEPT):
    """The disposable slots (name, vmid) of the lease pool doku-netbox uses, and the slots kept past their lease on
    purpose: name -> its entry (reason required; `until`, a date, ends the mark after that day)."""
    pools = yaml.safe_load(pools_path.read_text())["leases"]["pools"]
    slots = [(s["name"], s["vmid"]) for pool in pools if pool["role"] == "disposable" for s in pool["slots"]]
    kept = {}
    for entry in (yaml.safe_load(kept_path.read_text()) or {}).get("kept") or []:
        if set(entry) - {"name", "reason", "until", "work_package"} or not entry.get("reason") or \
                entry.get("name") not in {name for name, _ in slots}:
            raise ValueError(f"{kept_path.name}: {entry!r} is not a slot with a reason")
        kept[entry["name"]] = entry
    return slots, kept


# ───────────────────────── project (pure) ─────────────────────────

def disposable_series(netbox_vms, observations, slots, kept, now):
    """Per slot (#816): homelab_disposable_lease_expires_timestamp_seconds (the lease's `lease_expires` whenever the slot's
    NetBox record carries a lease id, whatever its status: a stopped VM's record is offline and its lease still held;
    a released slot has no lease id; else 0; an expiry that cannot be read counts as 1, long expired, and is
    noted), homelab_disposable_guest_present (1 when the Proxmox snapshot lists a guest with the slot's VMID on any node;
    no sample without a snapshot) and homelab_disposable_kept (1 while services/netbox/disposable-kept.yaml marks it).
    Returns (samples, notes)."""
    records = {v.get("name"): v for v in netbox_vms}
    guests = observations.get("guests")
    present = set(guests.get("vmids") or []) if guests else None
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    samples, notes = [], []
    for name, vmid in slots:
        record = records.get(name) or {}
        fields = record.get("custom_fields") or {}
        expires = 0
        if fields.get("lease_id"):
            try:
                expires = round(datetime.datetime.fromisoformat(str(fields.get("lease_expires")).replace("Z", "+00:00")).timestamp())
            except ValueError:
                expires = 1
                notes.append(f"disposable slot {name}: the lease's expiry cannot be read, counted as expired")
        samples.append(("homelab_disposable_lease_expires_timestamp_seconds", {"name": name}, expires))
        if present is not None:
            samples.append(("homelab_disposable_guest_present", {"name": name}, int(vmid in present)))
        mark = kept.get(name)
        until = mark and mark.get("until")
        active = bool(mark) and (until is None or today <= (until if isinstance(until, datetime.date) else datetime.date.fromisoformat(str(until))))
        samples.append(("homelab_disposable_kept", {"name": name}, int(active)))
    if present is None:
        notes.append("disposable slots: no Proxmox snapshot, whether their guests exist is not published")
    return samples, notes


def allowed(value):
    """True when the address or prefix lies inside private or reserved space (ALLOWED)."""
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError:
        return False
    return any(network.version == space.version and network.subnet_of(space) for space in ALLOWED)


def clean(value):
    """A name as a label part: characters outside NAME become '_' (uniqueness is checked afterwards)."""
    return "_".join(NAME.findall(str(value))) or "_"


def updated(record):
    """NetBox's `last_updated` of a record, as unix time (0 when absent or unreadable)."""
    text = record.get("last_updated") or ""
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def slug(value):
    return clean((value or {}).get("slug") or (value or {}).get("name") or "") if isinstance(value, dict) else ""


def project(netbox, declarations, observations, now):
    """Inputs to the model. Links come only from a cable, a containment or a declaration; an address puts its holder
    into the prefix that contains it (`member`, inferred), never next to another holder."""
    m = Model()

    def node(id_, kind, name, layer, evidence, confidence, seen, parent="", group=""):
        if id_ in m.nodes:
            raise ProjectionError(f"two entities with the id {id_}")
        m.nodes[id_] = dict(zip(NODE_LABELS, (id_, kind, name, layer, parent, group, evidence, confidence)))
        m.seen[id_] = seen

    def edge(kind, source, target, layer, evidence, confidence, seen, source_port="", target_port=""):
        id_ = f"{kind}:{source}>{target}"
        if id_ in m.edges:
            return
        m.edges[id_] = dict(zip(EDGE_LABELS, (id_, source, target, layer, kind, source_port, target_port, evidence, confidence)))
        m.seen[id_] = seen

    # Devices, from inventory.yaml through NetBox: declared, as current as the read.
    devices = {}
    for d in sorted(netbox["devices"], key=lambda d: d["id"]):
        if not d.get("name"):
            m.notes.append(f"device id {d['id']} has no name: left out")
            continue
        devices[d["id"]] = f"device/{clean(d['name'])}"
        node(devices[d["id"]], "device", clean(d["name"]), "l2", "netbox-entered", "declared", now, group=slug(d.get("role")))

    # Ports: those a cable ends on, and every port of a switch.
    interfaces = {i["id"]: i for i in netbox["interfaces"]}
    cabled = {t.get("object_id") for c in netbox["cables"] for t in (c.get("a_terminations") or []) + (c.get("b_terminations") or [])
              if t.get("object_type") == "dcim.interface"}
    switches = {d["id"] for d in netbox["devices"] if slug(d.get("role")) == "switch"}
    ports = {}
    for i in sorted(netbox["interfaces"], key=lambda i: i["id"]):
        owner = (i.get("device") or {}).get("id")
        if owner not in devices or not (i["id"] in cabled or owner in switches):
            continue
        ports[i["id"]] = f"port/{devices[owner][len('device/'):]}/{clean(i['name'])}"
        node(ports[i["id"]], "port", clean(i["name"]), "l2", "netbox-entered", "declared", now, parent=devices[owner])
        edge("contains", devices[owner], ports[i["id"]], "l2", "netbox-entered", "declared", now)

    # Cables: heard (tag `observed`, recorded from LLDP by netbox-sync.py) or entered by a person.
    facts = observations.get("facts") or {}
    for c in sorted(netbox["cables"], key=lambda c: c["id"]):
        ends = [t.get("object_id") for t in (c.get("a_terminations") or []) + (c.get("b_terminations") or [])
                if t.get("object_type") == "dcim.interface"]
        if len(ends) != 2 or not all(e in ports for e in ends):
            m.notes.append(f"cable id {c['id']}: not two device ports, left out")
            continue
        a, b = sorted(ends, key=lambda e: ports[e])
        heard = "observed" in {t.get("slug") for t in c.get("tags") or []}
        if heard:
            # Last seen: the hardware facts of a host at either end that still hear a neighbour on that port; else
            # NetBox's record time, which is when the sync wrote it (old, hence stale: no longer heard).
            times = [facts[name]["time"] for e in (a, b)
                     for name in [(interfaces[e].get("device") or {}).get("name")]
                     if name in facts and interfaces[e]["name"] in facts[name]["heard"]]
            seen, evidence, confidence = (max(times) if times else updated(c)), "lldp-heard", "observed"
        else:
            seen, evidence, confidence = now, "netbox-entered", "declared"
        edge("cable", ports[a], ports[b], "l2", evidence, confidence, seen,
             clean(interfaces[a]["name"]), clean(interfaces[b]["name"]))

    # Prefixes (declared) and the holders of addresses inside them (member, inferred).
    prefixes = []
    for p in sorted(netbox["prefixes"], key=lambda p: p["id"]):
        if not allowed(p.get("prefix", "")):
            m.notes.append(f"prefix id {p['id']}: outside private and reserved space, left out")
            continue
        network = ipaddress.ip_network(p["prefix"], strict=False)
        prefixes.append((network, f"prefix/{network}"))
        node(f"prefix/{network}", "prefix", str(network), "l3", "netbox-entered", "declared", now)
    vms = {v["id"]: f"vm/{clean(v['name'])}" for v in netbox["vms"] if v.get("name")}
    holders = {}          # address -> {holder ids}
    for a in sorted(netbox["addresses"], key=lambda a: a["id"]):
        if not allowed(a.get("address", "")):
            m.notes.append(f"ip-address id {a['id']}: outside private and reserved space, left out")
            continue
        assigned = a.get("assigned_object") or {}
        owner = None
        if a.get("assigned_object_type") == "dcim.interface":
            owner = devices.get((assigned.get("device") or {}).get("id"))
        elif a.get("assigned_object_type") == "virtualization.vminterface":
            owner = vms.get((assigned.get("virtual_machine") or {}).get("id"))
        if owner is None:
            continue
        address = ipaddress.ip_interface(a["address"]).ip
        holders.setdefault(address, set()).add(owner)
        inside = [(net, id_) for net, id_ in prefixes if net.version == address.version and address in net]
        if inside:
            _, prefix_id = max(inside, key=lambda pair: pair[0].prefixlen)   # the most specific prefix only
            edge("member", owner, prefix_id, "l3", "netbox-ipam", "inferred", now)

    # Virtual machines on their Proxmox host: observed through the Proxmox snapshot of the inventory job.
    guests = observations.get("guests") or {}
    listed = set(guests.get("names") or [])
    for v in sorted(netbox["vms"], key=lambda v: v["id"]):
        if v["id"] not in vms:
            continue
        seen = guests["time"] if v["name"] in listed else updated(v)
        host = devices.get((v.get("device") or {}).get("id"))
        node(vms[v["id"]], "vm", clean(v["name"]), "workloads", "proxmox", "observed", seen, parent=host or "",
             group=slug(v.get("role")) or slug(v.get("cluster")))
        if host:
            edge("contains", host, vms[v["id"]], "workloads", "proxmox", "observed", seen)

    # Declared in Git: the edge's routes, the shared PostgreSQL's applications, Garage's buckets and their consumers.
    def service(name, evidence):
        id_ = f"svc/{clean(name)}"
        if id_ not in m.nodes:
            node(id_, "service", clean(name), "applications", evidence, "declared", now)
        return id_

    for site in declarations.get("edge_sites", []):
        source = service(site["name"], "git-edge")
        backends = [site.get("backend")] + [p.get("backend") for p in site.get("paths") or []]
        for backend in filter(None, backends):
            host = urllib.parse.urlsplit(backend).hostname or ""
            try:
                owners = holders.get(ipaddress.ip_address(host), set())
            except ValueError:
                owners = set()
            if len(owners) == 1:
                edge("route", source, next(iter(owners)), "applications", "git-edge", "declared", now)
            else:
                m.notes.append(f"route {site['name']}: backend held by {len(owners)} entities in NetBox, no link")
    apps = declarations.get("postgresql_apps") or []
    if apps:
        database = service("postgresql", "git-postgresql")
        for app in apps:
            edge("uses", service(app["name"], "git-postgresql"), database, "applications", "git-postgresql", "declared", now)
    buckets = declarations.get("garage_buckets") or {}
    if buckets:
        garage = service("garage", "git-garage")
        keys = declarations.get("garage_keys") or {}
        for name, bucket in sorted(buckets.items()):
            id_ = f"bucket/{clean(name)}"
            node(id_, "bucket", clean(name), "applications", "git-garage", "declared", now, parent=garage)
            edge("contains", garage, id_, "applications", "git-garage", "declared", now)
            for key in sorted((bucket or {}).get("grants") or {}):
                store = (keys.get(key) or {}).get("store", "").strip("/")
                if store:
                    edge("uses", service(store, "git-garage"), id_, "applications", "git-garage", "declared", now)

    # An entity no link touches has no relationship evidence: present, unconnected, confidence unknown.
    touched = {e[k] for e in m.edges.values() for k in ("source", "target")}
    for id_, labels in m.nodes.items():
        if id_ not in touched:
            labels["confidence"] = "unknown"
    check(m)
    return m


def check(m):
    """The bounds every series keeps: known values for the enumerated labels, a restricted character set for ids and
    names, and links whose ends exist."""
    for labels in m.nodes.values():
        assert labels["kind"] in NODE_KINDS and labels["layer"] in LAYERS, labels
        assert labels["evidence"] in EVIDENCE and labels["confidence"] in CONFIDENCE, labels
    for labels in m.edges.values():
        assert labels["kind"] in EDGE_KINDS and labels["layer"] in LAYERS, labels
        assert labels["evidence"] in EVIDENCE and labels["confidence"] in CONFIDENCE, labels
        if labels["source"] not in m.nodes or labels["target"] not in m.nodes:
            raise ProjectionError(f"link {labels['id']} ends outside the model")
    for labels in [*m.nodes.values(), *m.edges.values()]:
        for key, value in labels.items():
            if not VALUE.fullmatch(value):
                raise ProjectionError(f"label {key} of {labels['id']!r} is not a bounded value")


# ───────────────────────── series ─────────────────────────

def escape(value):
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def series(m, now):
    """(name, labels, value) of every sample: one info series per entity and link, one last-seen time per entity and
    link, one snapshot time."""
    out = [("homelab_topology_node_info", labels, 1) for _, labels in sorted(m.nodes.items())]
    out += [("homelab_topology_edge_info", labels, 1) for _, labels in sorted(m.edges.items())]
    out += [("homelab_topology_last_seen_timestamp_seconds", {"id": id_}, round(t)) for id_, t in sorted(m.seen.items())]
    out.append(("homelab_topology_snapshot_timestamp_seconds", {"producer": PRODUCER}, round(now)))
    return out


def render(samples):
    """Prometheus text; every label value escaped (backslash, double quote, newline), whatever check() let through."""
    lines = []
    for name, labels, value in samples:
        pairs = ",".join('%s="%s"' % (key, escape(str(text))) for key, text in labels.items())
        lines.append("%s{%s} %s\n" % (name, pairs, value))
    return "".join(lines)


def counts(m):
    """The model's size by kind and by confidence: what the dry run prints, to compare with NetBox."""
    lines = [f"entities {len(m.nodes)}, links {len(m.edges)}, series {len(m.nodes) + len(m.edges) + len(m.seen) + 1}"]
    for what, items in (("entity", m.nodes.values()), ("link", m.edges.values())):
        lines.append(f"{what} kinds: " + ", ".join(f"{k} {n}" for k, n in sorted(Counter(i["kind"] for i in items).items())))
        lines.append(f"{what} confidence: " + ", ".join(f"{k} {n}" for k, n in sorted(Counter(i["confidence"] for i in items).items())))
    return lines


# ───────────────────────── command ─────────────────────────

def build(now):
    """The model and the disposable slots' series (#816), from one read."""
    netbox = read_netbox(NETBOX_URL, os.environ.get("NETBOX_READ_TOKEN"))
    try:
        declarations = read_declarations()
        observations = read_observations()
        slots, kept = read_disposable()
    except (OSError, ValueError, KeyError, yaml.YAMLError) as error:
        raise ReadError(f"a local source: {error}") from None
    m = project(netbox, declarations, observations, now)
    disposable, notes = disposable_series(netbox["vms"], observations, slots, kept, now)
    m.notes.extend(notes)
    return m, disposable


def main(argv):
    if not argv or argv[0] not in ("print", "push") or argv[1:] not in ([], ["--series"]) or (argv[0] == "push" and argv[1:]):
        sys.exit("usage: topology-model.py print [--series] | push")
    now = time.time()
    try:
        m, disposable = build(now)
    except (ReadError, ProjectionError) as error:
        print(f"topology-model: nothing published: {error}", file=sys.stderr)
        return 1
    for line in counts(m) + [f"left out: {note}" for note in m.notes]:
        print(f"topology-model: {line}")
    text = render(series(m, now) + disposable)
    if argv[0] == "print":
        if argv[1:]:
            sys.stdout.write(text)
        return 0
    url = job_metrics.url_from("TOPOLOGY_METRICS_URL")
    if url is None:
        print("topology-model: TOPOLOGY_METRICS_URL=off, nothing pushed")
        return 0
    try:
        job_metrics.push(text, url)
    except OSError as error:
        print(f"topology-model: nothing published: push to {url} failed ({error})", file=sys.stderr)
        return 1
    print(f"topology-model: pushed {text.count(chr(10))} samples")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
