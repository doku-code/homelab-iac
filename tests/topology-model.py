#!/usr/bin/env python3
"""The topology model's projection (work package #430, scripts/topology-model.py), offline: an invented site
(tests/fixtures/topology-netbox.json, private range 10.20.0.0/16) projected into series, the rules the design asks of
them, the NetBox reader's all-or-nothing against a fake API, the hosts' and Proxmox's observation times, the command's
refusal to push after a failed read, and the inventory job's call. No NetBox, network or token.

Run by tests/observability.py (its `topology_model()`), and on its own: .venv/bin/python tests/topology-model.py
"""
from __future__ import annotations

import copy
import datetime
import importlib.util
import ipaddress
import json
import os
import random
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import http_json  # noqa: E402

spec = importlib.util.spec_from_file_location("topology_model", ROOT / "scripts/topology-model.py")
T = sys.modules["topology_model"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)

NETBOX = json.loads((ROOT / "tests/fixtures/topology-netbox.json").read_text())
NOW = 1_800_000_000.0
FACTS_TIME = NOW - 300
GUESTS_TIME = NOW - 600
OBSERVATIONS = {"facts": {"hv-1": {"time": FACTS_TIME, "heard": ["nic0"]}, "hv-2": {"time": FACTS_TIME, "heard": []}},
                "guests": {"time": GUESTS_TIME, "names": ["app-1", "orphan-vm"]}}
DECLARATIONS = {
    "edge_sites": [{"name": "web", "backend": "http://10.20.0.31:8080", "paths": [{"prefix": "/api", "backend": "http://10.20.0.31:9000"}]},
                   {"name": "ghost", "backend": "http://10.20.0.99:80"}],
    "postgresql_apps": [{"name": "web"}, {"name": "wiki"}],
    "garage_keys": {"web-files": {"store": "/web"}},
    "garage_buckets": {"web-files": {"grants": {"web-files": ["read", "write"]}}},
}


def at(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def model(netbox=NETBOX, declarations=DECLARATIONS, observations=OBSERVATIONS):
    return T.project(copy.deepcopy(netbox), copy.deepcopy(declarations), copy.deepcopy(observations), NOW)


def labels_of(text):
    return [dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', line)) for line in text.splitlines()]


def projection_rules():
    m = model()
    text = T.render(T.series(m, NOW))
    nodes, edges = m.nodes, m.edges

    # Ids: unique per series, stable across runs and across the order NetBox lists things in.
    keys = [(line.split("{")[0], labels["id"] if "id" in labels else labels["producer"]) for line, labels in zip(text.splitlines(), labels_of(text))]
    assert len(keys) == len(set(keys)), "an id appears twice in one series"
    shuffled = copy.deepcopy(NETBOX)
    for records in shuffled.values():
        if isinstance(records, list):
            random.Random(7).shuffle(records)
    assert T.render(T.series(model(shuffled), NOW)) == text, "the same inventory in another order gives other series"

    # Bounded labels: fixed label sets, enumerated values, the restricted character set; no address (prefixes aside,
    # which are their ids), no counter, no timestamp: values are on the right of the sample only.
    for line, labels in zip(text.splitlines(), labels_of(text)):
        name = line.split("{")[0]
        expected = {"homelab_topology_node_info": T.NODE_LABELS, "homelab_topology_edge_info": T.EDGE_LABELS,
                    "homelab_topology_last_seen_timestamp_seconds": ("id",), "homelab_topology_snapshot_timestamp_seconds": ("producer",)}[name]
        assert tuple(labels) == expected, (name, labels)
        for key, value in labels.items():
            assert T.VALUE.fullmatch(value), (key, value)
            assert not re.fullmatch(r"\d{6,}(\.\d+)?", value), f"a counter or a time as label {key}={value}"
            if re.search(r"\d+\.\d+\.\d+\.\d+", value):
                assert "prefix/" in value or (key == "name" and labels.get("kind") == "prefix"), f"an address as label {key}={value}"
        if name.endswith("_info"):
            assert line.endswith(" 1"), line
    assert {l["confidence"] for l in [*nodes.values(), *edges.values()]} <= set(T.CONFIDENCE)

    # Links only from a cable, a containment or a declaration. hv-1, hv-2, fw-1, app-1 and app-2 share 10.20.0.0/24:
    # that makes each a member of the prefix, never a neighbour of another.
    for e in edges.values():
        assert e["kind"] in T.EDGE_KINDS, e
        if e["kind"] == "member":
            assert nodes[e["target"]]["kind"] == "prefix" and e["confidence"] == "inferred" and e["evidence"] == "netbox-ipam", e
        else:
            assert e["confidence"] in ("observed", "declared"), e
        holders = {"device", "vm"}
        if nodes[e["source"]]["kind"] in holders and nodes[e["target"]]["kind"] in holders:
            assert e["kind"] == "contains" and nodes[e["source"]]["kind"] == "device" and nodes[e["target"]]["kind"] == "vm", e
    members = {(e["source"], e["target"]) for e in edges.values() if e["kind"] == "member"}
    assert members == {("device/hv-1", "prefix/10.20.0.0/24"), ("device/hv-2", "prefix/10.20.0.0/24"), ("device/fw-1", "prefix/10.20.0.0/24"),
                       ("vm/app-1", "prefix/10.20.0.0/24"), ("vm/app-2", "prefix/10.20.0.0/24")}, members   # the most specific prefix only
    assert "prefix/10.20.0.0/16" in nodes and nodes["prefix/10.20.0.0/16"]["confidence"] == "unknown"

    # Cables: heard (tag observed) and still heard, heard once and no longer, entered by a person.
    cables = {(e["source"], e["target"]): e for e in edges.values() if e["kind"] == "cable"}
    assert set(cables) == {("port/hv-1/nic0", "port/sw-a/1"), ("port/hv-2/nic0", "port/sw-a/2"), ("port/fw-1/lan", "port/sw-a/3")}, set(cables)
    heard, unheard, entered = cables[("port/hv-1/nic0", "port/sw-a/1")], cables[("port/hv-2/nic0", "port/sw-a/2")], cables[("port/fw-1/lan", "port/sw-a/3")]
    assert (heard["evidence"], heard["confidence"], heard["source_port"], heard["target_port"]) == ("lldp-heard", "observed", "nic0", "1")
    assert m.seen[heard["id"]] == FACTS_TIME, "a heard cable is as fresh as the host's last hardware read that still hears it"
    assert m.seen[unheard["id"]] == at("2026-12-02T10:00:00Z"), "no longer heard: NetBox's record time, so it turns stale"
    assert (entered["evidence"], entered["confidence"]) == ("netbox-entered", "declared") and m.seen[entered["id"]] == NOW
    # Ports: the cabled ones and every port of the switch; hv-1's nic1 (no cable) is not drawn.
    ports = {i for i, n in nodes.items() if n["kind"] == "port"}
    assert ports == {"port/sw-a/1", "port/sw-a/2", "port/sw-a/3", "port/sw-a/4", "port/hv-1/nic0", "port/hv-2/nic0", "port/fw-1/lan"}, ports
    assert nodes["port/sw-a/4"]["parent"] == "device/sw-a" and "contains:device/sw-a>port/sw-a/4" in edges

    # Workloads: a VM on its host, observed through the Proxmox snapshot; one the snapshot lacks keeps NetBox's time.
    assert edges["contains:device/hv-1>vm/app-1"]["evidence"] == "proxmox" and m.seen["vm/app-1"] == GUESTS_TIME
    assert m.seen["vm/app-2"] == at("2026-12-03T10:00:00Z") and nodes["vm/app-2"]["parent"] == "device/hv-2"
    assert nodes["vm/app-1"]["group"] == "web"

    # Entities without relationship evidence are present and unconnected.
    touched = {e[k] for e in edges.values() for k in ("source", "target")}
    for lonely in ("device/lonely-1", "vm/orphan-vm"):
        assert lonely in nodes and lonely not in touched and nodes[lonely]["confidence"] == "unknown", lonely

    # Declarations: a route to the one holder of its backend's address; a backend nobody holds gives no link.
    assert edges["route:svc/web>vm/app-1"]["confidence"] == "declared" and edges["route:svc/web>vm/app-1"]["evidence"] == "git-edge"
    assert "svc/ghost" in nodes and not [e for e in edges.values() if e["source"] == "svc/ghost"]
    assert any(n.startswith("route ghost:") for n in m.notes), m.notes
    assert {("svc/web", "svc/postgresql"), ("svc/wiki", "svc/postgresql")} <= {(e["source"], e["target"]) for e in edges.values() if e["kind"] == "uses"}
    assert "uses:svc/web>bucket/web-files" in edges and "contains:svc/garage>bucket/web-files" in edges
    assert nodes["bucket/web-files"]["parent"] == "svc/garage"

    # Public space never reaches the model, the series or a printed line: left out and counted by NetBox id.
    for stand_in in ("203.0.113", "198.51.100"):
        assert stand_in not in text and stand_in not in "\n".join(m.notes + T.counts(m)), stand_in
    assert "prefix id 203: outside private and reserved space, left out" in m.notes
    assert "ip-address id 304: outside private and reserved space, left out" in m.notes
    assert not T.allowed("192.0.2.0/24") and not T.allowed("2001:db8::/32") and not T.allowed("8.8.8.8")
    assert T.allowed("10.0.0.1") and T.allowed("100.64.1.2/32") and T.allowed("fd00::/64") and not T.allowed("not an address")

    # Freshness of declarations: as current as the read that found them.
    assert m.seen["svc/web"] == NOW and m.seen["prefix/10.20.0.0/24"] == NOW
    assert keys[-1] == ("homelab_topology_snapshot_timestamp_seconds", "netbox-autosync")
    assert text.endswith(f'homelab_topology_snapshot_timestamp_seconds{{producer="netbox-autosync"}} {round(NOW)}\n')

    # The dry run's size, by kind and confidence (the numbers the design quotes for this fixture).
    lines = T.counts(m)
    # 23 entities (svc/web is one entity for its route, its database and its bucket), 22 links, 23 + 22 last-seen
    # times and the snapshot time: 91 series.
    assert lines == ["entities 23, links 22, series 91",
                     "entity kinds: bucket 1, device 5, port 7, prefix 2, service 5, vm 3",
                     "entity confidence: declared 17, observed 2, unknown 4",
                     "link kinds: cable 3, contains 10, member 5, route 1, uses 3",
                     "link confidence: declared 13, inferred 5, observed 4"], lines
    return m


def unsafe_inputs():
    # Two names that become one id: the run refuses, nothing is published.
    netbox = copy.deepcopy(NETBOX)
    netbox["devices"].append({"id": 6, "name": "hv 1", "role": {"slug": "x"}})
    netbox["devices"].append({"id": 7, "name": "hv_1", "role": {"slug": "x"}})
    try:
        model(netbox)
    except T.ProjectionError as error:
        assert "device/hv_1" in str(error)
    else:
        raise AssertionError("two devices with one id were accepted")
    # A name with characters outside the set: cleaned, bounded.
    netbox = copy.deepcopy(NETBOX)
    netbox["devices"][4]["name"] = 'odd "name"\\x'
    assert "device/odd_name_x" in model(netbox).nodes
    # Escaping in the text format, whatever reaches it.
    assert T.render([("m", {"id": 'a"b\\c\nd'}, 1)]) == 'm{id="a\\"b\\\\c\\nd"} 1\n'
    # Empty inputs give an empty model and a snapshot time, not an error.
    empty = T.project({k: [] for k in T.LISTS}, {}, {}, NOW)
    assert not empty.nodes and len(T.series(empty, NOW)) == 1


def real_declarations():
    """The repository's own declaration files parse and project with an empty NetBox: every route is unresolved (a
    note), every service and bucket is bounded."""
    declarations = T.read_declarations()
    assert declarations["edge_sites"] and declarations["postgresql_apps"] and declarations["garage_buckets"]
    m = T.project({k: [] for k in T.LISTS}, declarations, {}, NOW)
    assert all(n["kind"] in ("service", "bucket") for n in m.nodes.values())
    assert not [e for e in m.edges.values() if e["kind"] == "route"], "no NetBox, no backend holder, no route"


class FakeNetBox:
    """NetBox's list API over the fixture, paged; `short` drops one record of a list, `fail` answers 500 for one."""

    def __init__(self, page=2, short=None, fail=None, raises=None):
        self.page, self.short, self.fail, self.raises, self.asked = page, short, fail, raises, []

    def __call__(self, method, url, auth=None, timeout=None, **_):
        assert method == "GET" and auth == "Token secret-token-value" and timeout == T.TIMEOUT
        path = url.split("/api/", 1)[1].split("/?", 1)[0]
        query = dict(p.split("=") for p in url.split("?", 1)[1].split("&"))
        self.asked.append(path)
        if path == self.raises:
            raise OSError(f"connection to {url} with secret-token-value failed")
        if path == self.fail:
            return http_json.Answer(500, {}, b"")
        name = next(k for k, v in T.LISTS.items() if v == path)
        records = NETBOX[name][:-1] if name == self.short else NETBOX[name]
        offset, limit = int(query["offset"]), int(query["limit"])
        assert limit == T.PAGE and query["exclude"] == "config_context"
        chunk = records[offset:offset + self.page]
        body = {"count": len(NETBOX[name]), "next": None, "previous": None, "results": chunk}
        return http_json.Answer(200, {}, json.dumps(body).encode())


def reader():
    fake = FakeNetBox()
    data = T.read_netbox("https://netbox.example.test", "secret-token-value", request=fake)
    assert {k: len(v) for k, v in data.items()} == {k: len(NETBOX[k]) for k in T.LISTS}
    assert fake.asked.count("dcim/interfaces") == 5, "nine interfaces in pages of two"
    for fake, why in ((FakeNetBox(short="cables"), "2 of 3 records"), (FakeNetBox(fail="ipam/prefixes"), "HTTP 500"),
                      (FakeNetBox(raises="dcim/devices"), "failed")):
        try:
            T.read_netbox("https://netbox.example.test", "secret-token-value", request=fake)
        except T.ReadError as error:
            assert why in str(error) and "secret-token-value" not in str(error), str(error)
        else:
            raise AssertionError(f"a read that should fail ({why}) passed")
    try:
        T.read_netbox("https://netbox.example.test", None, request=FakeNetBox())
    except T.ReadError as error:
        assert "NETBOX_READ_TOKEN" in str(error)
    else:
        raise AssertionError("no token, no read")


def observations():
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        seed = base / "inventory.yaml"
        seed.write_text("sources: {lab: {}}\ndevices:\n  - {name: hv-1, facts: 10.20.0.11}\n  - {name: hv-2, facts: 10.20.0.12}\n  - {name: sw-a}\n")
        (base / "hardware-10.20.0.11.json").write_text(json.dumps({"neighbours": {"nic0": {"port_id": "1"}}, "interfaces": []}))
        (base / "observed-lab.json").write_text(json.dumps({"guests": [{"name": "app-1"}, {"name": "app-2"}, {"vmid": 9}]}))
        os.utime(base / "hardware-10.20.0.11.json", (FACTS_TIME, FACTS_TIME))
        os.utime(base / "observed-lab.json", (GUESTS_TIME, GUESTS_TIME))
        seen = T.read_observations(seed, base)
        assert seen == {"facts": {"hv-1": {"time": FACTS_TIME, "heard": ["nic0"]}},
                        "guests": {"time": GUESTS_TIME, "names": ["app-1", "app-2"], "vmids": [9]}}, seen
        (base / "observed-lab.json").unlink()
        assert T.read_observations(seed, base)["guests"] is None, "no snapshot: no observation, no error"


def disposable():
    """#816: per slot the lease's expiry (0 without a lease id, whatever the record's status), whether a guest with its VMID exists (only with a
    snapshot) and whether it is kept on purpose (the declared file, until its date). The real files: four slots,
    none kept."""
    slots = [("lab-disp-01", 901), ("lab-disp-02", 902), ("lab-disp-03", 903), ("lab-disp-04", 904)]
    # lab-disp-01 as the lead read it live on 2026-12-23 (#816 round 2): VM 901 stopped, so its record is offline, and
    # its lease, expired on 2026-12-08, still held: the expiry is published, so the slot is an expired lease, never an
    # orphan
    vms = [{"name": "lab-disp-01", "status": {"value": "offline"},
            "custom_fields": {"lease_id": "a", "lease_owner": "lead-1-test", "lease_expires": "2026-12-08T10:00:00Z"}},
           {"name": "lab-disp-02", "status": {"value": "offline"}, "custom_fields": {"lease_id": None, "lease_expires": None}},
           {"name": "lab-disp-03", "status": {"value": "active"}, "custom_fields": {"lease_id": "c", "lease_expires": "soon"}},
           {"name": "lab-disp-04", "status": {"value": "active"},      # no lease id: 0, whatever the rest says
            "custom_fields": {"lease_id": None, "lease_expires": "2026-12-01T00:00:00Z"}},
           {"name": "app-1", "status": {"value": "active"}, "custom_fields": {}}]
    observed = {"guests": {"time": GUESTS_TIME, "names": [], "vmids": [100, 901, 902]}}
    kept = {"lab-disp-01": {"name": "lab-disp-01", "reason": "r"}, "lab-disp-04": {"name": "lab-disp-04", "reason": "r", "until": "2027-01-14"}}
    samples, notes = T.disposable_series(vms, observed, slots, kept, NOW)   # NOW is 2027-01-15
    got = {(name, labels["name"]): value for name, labels, value in samples}
    assert got == {
        ("homelab_disposable_lease_expires_timestamp_seconds", "lab-disp-01"): round(at("2026-12-08T10:00:00Z")),
        ("homelab_disposable_lease_expires_timestamp_seconds", "lab-disp-02"): 0,
        ("homelab_disposable_lease_expires_timestamp_seconds", "lab-disp-03"): 1,
        ("homelab_disposable_lease_expires_timestamp_seconds", "lab-disp-04"): 0,
        ("homelab_disposable_guest_present", "lab-disp-01"): 1, ("homelab_disposable_guest_present", "lab-disp-02"): 1,
        ("homelab_disposable_guest_present", "lab-disp-03"): 0, ("homelab_disposable_guest_present", "lab-disp-04"): 0,
        ("homelab_disposable_kept", "lab-disp-01"): 1, ("homelab_disposable_kept", "lab-disp-02"): 0,
        ("homelab_disposable_kept", "lab-disp-03"): 0, ("homelab_disposable_kept", "lab-disp-04"): 0}, got
    assert notes == ["disposable slot lab-disp-03: the lease's expiry cannot be read, counted as expired"], notes
    assert all(set(labels) == {"name"} for _, labels, _ in samples), "one label, four values: bounded"
    samples, notes = T.disposable_series(vms, {"guests": None}, slots, {}, NOW)
    assert not [s for s in samples if s[0] == "homelab_disposable_guest_present"] and "no Proxmox snapshot" in notes[-1]
    # The real files: the pool's four slots, none kept since lab-disp-01 was retired (#744); a mark that is not a slot is refused.
    slots_real, kept_real = T.read_disposable()
    assert slots_real == slots and kept_real == {}
    with tempfile.TemporaryDirectory() as directory:
        bad = Path(directory) / "kept.yaml"
        bad.write_text("kept: [{name: lab-disp-02, reason: a test needs it, work_package: 1, until: 2027-01-14}]")
        assert list(T.read_disposable(kept_path=bad)[1]) == ["lab-disp-02"], "a valid mark is returned"
        for text in ("kept: [{name: lab-disp-09, reason: x}]", "kept: [{name: lab-disp-02}]", "kept: [{name: lab-disp-02, reason: x, extend: 7d}]"):
            bad.write_text(text)
            try:
                T.read_disposable(kept_path=bad)
                raise AssertionError(text)
            except ValueError:
                pass
    # build() publishes them with the model: one read, one push.
    source = (ROOT / "scripts/topology-model.py").read_text()
    assert "text = render(series(m, now) + disposable)" in source


def command():
    """A failed read publishes nothing and exits 1; the inventory job calls the push after its sync and ignores it."""
    pushed = []
    original_push, original_token = T.job_metrics.push, os.environ.pop("NETBOX_READ_TOKEN", None)
    T.job_metrics.push = lambda text, url: pushed.append(text)
    try:
        assert T.main(["push"]) == 1 and not pushed
        assert T.main(["print"]) == 1
    finally:
        T.job_metrics.push = original_push
        if original_token is not None:
            os.environ["NETBOX_READ_TOKEN"] = original_token
    for wrong in ([], ["push", "--series"], ["print", "--other"], ["delete"]):
        try:
            T.main(wrong)
        except SystemExit as stop:
            assert "usage" in str(stop.code)
        else:
            raise AssertionError(wrong)
    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\nnetbox-autosync:\n", 1)[1].split("\n\n", 1)[0].splitlines()
    assert recipe[-2].endswith("$(NETBOX_SYNC) apply"), recipe
    assert recipe[-1].strip().startswith("@$(VENV)/bin/python scripts/topology-model.py push ||"), "after the sync, its status ignored"
    assert "\ntopology-model-print:\n\t$(VENV)/bin/python scripts/topology-model.py print" in makefile
    unit = (ROOT / "services/netbox/autosync/netbox-autosync.service").read_text()
    assert "/netbox" in unit and "TOPOLOGY" not in unit, "the job's store paths already carry the read token"
    source = (ROOT / "scripts/topology-model.py").read_text()
    assert not re.search(r'"(POST|PUT|PATCH|DELETE)"', source.split("# ───────────────────────── project")[0]), "the reader only reads"
    assert "NETBOX_SYNC_TOKEN" not in source, "the read-only token only"


def main():
    m = projection_rules()
    unsafe_inputs()
    real_declarations()
    reader()
    observations()
    disposable()
    command()
    print(f"PASS: topology model (#430): {T.counts(m)[0]} from the invented site; ids stable, labels bounded, links only from cables, "
          "containment and declarations, public space refused, reads all or nothing, the push after the inventory sync")


if __name__ == "__main__":
    main()
