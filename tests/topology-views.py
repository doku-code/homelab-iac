#!/usr/bin/env python3
"""The topology views (work package #463): the five dashboards of the folder Topology, their queries, and the panel
code services/observability/panels/topology.js run under Node as the plugin runs it, on the model's series as the
projection (scripts/topology-model.py) writes them. Development data: an invented site with today's live counts (9
devices, 27 ports, 9 cables; 5 prefixes, 40 memberships; 35 guests on 5 hosts; 36 services, 4 buckets, 23 routes, 16
uses), private range 10.20.0.0/16, projected by the real projection. No Grafana, browser, network or NetBox: what
the pictures look like is the lead's rendering. A missing `node` fails the test.
"""
import copy
import importlib.util
import json
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PANELS = ROOT / "services/observability/panels"
BOARDS = ROOT / "services/observability/dashboards/Topology"
PLUGIN = "volkovlabs-echarts-panel"
NOW = 1_800_000_000
VIEWS = {"topology-overview": "overview", "topology-l2": "l2", "topology-l3": "l3", "topology-workloads": "workloads",
         "topology-applications": "applications"}
TITLES = {"topology-overview": "Infrastructure Overview", "topology-l2": "Physical Network — L2",
          "topology-l3": "Logical Network — L3", "topology-workloads": "Workloads and Virtualization",
          "topology-applications": "Application Dependencies"}
# A and B keep, per id, only the series pushed last: an entity whose labels changed (a guest moved to another host) has two
# series in the 7-day window, and two nodes with one id stop ECharts from drawing the whole view (seen 2026-12-12).
QUERIES = {"A": "tlast_over_time(homelab_topology_node_info[7d]) == on (id) group_left max by (id) (tlast_over_time(homelab_topology_node_info[7d]))",
           "B": "tlast_over_time(homelab_topology_edge_info[7d]) == on (id) group_left max by (id) (tlast_over_time(homelab_topology_edge_info[7d]))",
           "C": "last_over_time(homelab_topology_last_seen_timestamp_seconds[7d])",
           "D": "last_over_time(homelab_topology_snapshot_timestamp_seconds[7d])"}
# Panel sizes in pixels: a panel of 22 rows under the text row, full width, at the four screens of the work package
# (2560×720, 1920×1080 kiosk, 1920×1080 with the menu, 1440×900), and a short one.
SIZES = [(2544, 800), (1904, 800), (1600, 800), (1424, 800), (2544, 600)]
MAIN = (1904, 800)

sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("topology_model", ROOT / "scripts/topology-model.py")
T = sys.modules["topology_model"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)
spec = importlib.util.spec_from_file_location("panel_build", PANELS / "build.py")
BUILD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(BUILD)


# ───────────────────────── development data ─────────────────────────

def site():
    """NetBox lists and Git declarations of an invented site shaped like the live one."""
    devices, interfaces, cables, addresses, vms = [], [], [], [], []
    ids = iter(range(1000, 100000))

    def device(name, role):
        devices.append({"id": next(ids), "name": name, "role": {"slug": role}, "last_updated": "2026-12-01T10:00:00Z"})
        return devices[-1]["id"]

    def port(dev, name):
        interfaces.append({"id": next(ids), "name": name, "device": {"id": dev, "name": [d["name"] for d in devices if d["id"] == dev][0]}})
        return interfaces[-1]["id"]

    def address(text, kind, owner):
        obj = {"device": {"id": owner}} if kind == "dcim.interface" else {"virtual_machine": {"id": owner}}
        addresses.append({"id": next(ids), "address": text, "assigned_object_type": kind, "assigned_object": obj})

    fw, sw, ap, nas = device("edge-fw", "router"), device("core-switch", "switch"), device("wifi-ap", "access-point"), device("nas-01", "nas")
    hosts = [device(f"hv-{c}", "hypervisor") for c in "abcde"]
    sw_ports = {n: port(sw, str(n)) for n in range(1, 19)}
    host_ports = {h: [port(h, "nic0")] + ([port(h, "enp1s0np0")] if i < 3 else []) for i, h in enumerate(hosts)}
    pairs = [(port(fw, "lan"), 1, False), (port(ap, "eth0"), 3, False), (port(nas, "enp1s0"), 14, False),
             (host_ports[hosts[0]][0], 5, True), (host_ports[hosts[1]][0], 6, True), (host_ports[hosts[2]][0], 7, True),
             (host_ports[hosts[3]][0], 8, True), (host_ports[hosts[2]][1], 15, True), (host_ports[hosts[4]][0], 16, True)]
    for a, n, heard in pairs:
        cables.append({"id": next(ids), "a_terminations": [{"object_type": "dcim.interface", "object_id": a}],
                       "b_terminations": [{"object_type": "dcim.interface", "object_id": sw_ports[n]}],
                       "tags": [{"slug": "observed"}] if heard else [], "last_updated": "2026-12-01T10:00:00Z"})
    for i, d in enumerate([fw, sw, ap, nas, *hosts]):
        address(f"10.20.0.{i + 1}/24", "dcim.interface", d)
    guests = {0: 6, 1: 8, 2: 10, 3: 7, 4: 4}
    roles = ["observability", "identity", "postgresql", "storage", "k3s-server", "media", "dns", "edge", "secrets", "runner"]
    n = 0
    for h, count in guests.items():
        for j in range(count):
            name = f"{roles[n % len(roles)]}-{n:02d}" if n % 3 else f"infra-{roles[n % len(roles)]}-service-{n:02d}"
            vms.append({"id": next(ids), "name": name, "device": {"id": hosts[h]}, "role": {"slug": roles[n % len(roles)]},
                        "cluster": {"name": "lab"}, "last_updated": "2026-12-01T10:00:00Z"})
            if n < 28:
                address(f"10.20.1.{n + 10}/24", "virtualization.vminterface", vms[-1]["id"])
            n += 1
    for j in range(3):
        address(f"100.64.0.{j + 1}/32", "virtualization.vminterface", vms[j]["id"])
    prefixes = [{"id": 1, "prefix": "10.20.0.0/24"}, {"id": 2, "prefix": "10.20.1.0/24"}, {"id": 3, "prefix": "10.42.0.0/16"},
                {"id": 4, "prefix": "10.43.0.0/16"}, {"id": 5, "prefix": "100.64.0.0/10"}]
    netbox = {"devices": devices, "interfaces": interfaces, "cables": cables, "prefixes": prefixes, "addresses": addresses, "vms": vms}
    words = ["grafana", "metrics-write-path", "logs", "identity-provider", "password-vault", "source-forge", "file-cloud", "nas-admin",
             "media-server", "downloads", "backup-console", "documentation-portal", "home-automation", "secret-store", "inventory",
             "workflows", "project-tracker", "object-storage", "dns-admin", "status-page", "media-requests", "series-manager",
             "film-manager", "indexer-manager"]
    sites = [{"name": w, "backend": f"http://10.20.1.{10 + i}:8080"} for i, w in enumerate(words[:23])]
    sites.append({"name": "unresolved-route", "backend": "http://10.20.9.9:80"})
    apps = [{"name": w} for w in words[:6]] + [{"name": f"database-only-{i}"} for i in range(6)]
    keys = {f"key-{i}": {"store": f"/bucket-user-{i}"} for i in range(4)}
    buckets = {f"bucket-{i}": {"grants": {f"key-{i}": ["read", "write"]}} for i in range(4)}
    declarations = {"edge_sites": sites, "postgresql_apps": apps, "garage_keys": keys, "garage_buckets": buckets}
    heard = {"hv-a": ["nic0"], "hv-b": ["nic0"], "hv-c": ["nic0", "enp1s0np0"], "hv-d": ["nic0"], "hv-e": ["nic0"]}
    observations = {"facts": {h: {"time": NOW - 300, "heard": p} for h, p in heard.items()},
                    "guests": {"time": NOW - 300, "names": [v["name"] for v in vms]}}
    return netbox, declarations, observations


def live_model():
    m = T.project(*site(), NOW)
    kinds = {}
    for labels in m.nodes.values():
        kinds[labels["kind"]] = kinds.get(labels["kind"], 0) + 1
    links = {}
    for labels in m.edges.values():
        links[labels["kind"]] = links.get(labels["kind"], 0) + 1
    assert kinds == {"device": 9, "port": 27, "prefix": 5, "vm": 35, "service": 36, "bucket": 4}, kinds
    assert links == {"contains": 66, "cable": 9, "member": 40, "route": 23, "uses": 16}, links
    assert (len(m.nodes), len(m.edges)) == (116, 154), "the live model's size on 2026-12-12"
    return m


def frames(m, seen_shift=None, snapshot=NOW - 120, extra=None):
    """The four queries' answers as Grafana gives them to the panel: one frame per series, labels on the value."""
    def frame(ref, labels, value):
        return {"refId": ref, "length": 1, "fields": [{"name": "Time", "type": "time", "values": [NOW * 1000]},
                                                      {"name": "Value", "type": "number", "labels": labels, "values": [value]}]}
    out = [frame("A", {"__name__": "homelab_topology_node_info", **labels}, NOW - 120) for labels in m.nodes.values()]
    out += [frame("B", {"__name__": "homelab_topology_edge_info", **labels}, NOW - 120) for labels in m.edges.values()]
    for id_, t in m.seen.items():
        out.append(frame("C", {"__name__": "homelab_topology_last_seen_timestamp_seconds", "id": id_}, (seen_shift or {}).get(id_, t)))
    out.append(frame("D", {"__name__": "homelab_topology_snapshot_timestamp_seconds", "producer": "netbox-autosync"}, snapshot))
    return out + (extra or [])


# ───────────────────────── the code under Node ─────────────────────────

HARNESS = r"""
const fs = require('fs');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const code = fs.readFileSync(process.argv[2], 'utf8');
const results = [];
for (const c of cases) {
  Date.now = () => c.now;
  const handlers = [];
  const chart = {
    getWidth: () => c.size[0], getHeight: () => c.size[1],
    on: (type, fn) => handlers.push(type), dispatchAction: () => {},
    getZr: () => ({ on: () => {} }),
  };
  const context = { panel: { chart, data: { series: c.frames } }, echarts: {} };
  const ret = new Function('context', `const VIEW = ${JSON.stringify(c.view)};\n` + code)(context);
  const option = ret.option;
  const series = option.series[0];
  const fmt = option.tooltip.formatter;
  const label = series.label.formatter;
  results.push({
    version: ret.version, notMerge: ret.notMerge,
    keys: Object.keys(option), seriesKeys: Object.keys(series),
    layout: series.layout, roam: series.roam, scaleLimit: series.scaleLimit, nodeScaleRatio: series.nodeScaleRatio,
    legend: option.legend.data, banner: option.graphic[0].style.text, bannerHidden: option.graphic[0].invisible,
    handlers,
    nodes: series.data.map((d) => ({ id: d.id, x: d.x, y: d.y, size: d.symbolSize, symbol: d.symbol, cell: d.cell, box: d.box,
      category: d.category, hasName: 'name' in d, text: label({ data: d }), tip: fmt({ data: d }), style: d.itemStyle })),
    links: series.links.map((l) => ({ source: l.source, target: l.target, hasName: 'name' in l, type: l.lineStyle.type, color: l.lineStyle.color, tip: fmt({ data: l }) })),
    categories: series.categories.map((c) => c.name),
  });
}
process.stdout.write(JSON.stringify(results));
"""


def run(cases):
    node = shutil.which("node")
    assert node, "node is not on PATH: the panel code's layout is tested under Node"
    ran = subprocess.run([node, "-e", HARNESS, "-", str(PANELS / "topology.js")], input=json.dumps(cases),
                         capture_output=True, text=True, timeout=120)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def case(view, m, size=MAIN, **kw):
    return {"view": view, "size": list(size), "now": NOW * 1000, "frames": frames(m, **kw)}


def rects(result):
    """Entity rectangles (icon and name under it: the cell) and box rectangles, without the anchors."""
    cells, boxes = {}, {}
    for n in result["nodes"]:
        if n["id"].startswith("anchor:"):
            continue
        if n.get("box"):
            w, h = n["box"]
            boxes[n["id"]] = (n["x"] - w / 2, n["y"] - h / 2, w, h)
        else:
            w, h = n.get("cell") or (0, 0)
            icon = n["size"]
            cells[n["id"]] = (n["x"] - w / 2, n["y"] - icon / 2 - 4, w, h)
    return cells, boxes


def overlap(a, b):
    return a[0] < b[0] + b[2] - 0.01 and b[0] < a[0] + a[2] - 0.01 and a[1] < b[1] + b[3] - 0.01 and b[1] < a[1] + a[3] - 0.01


def inside(r, size):
    return r[0] >= -0.01 and r[1] >= -0.01 and r[0] + r[2] <= size[0] + 0.01 and r[1] + r[3] <= size[1] + 0.01


def positions(result):
    return {n["id"]: (round(n["x"], 3), round(n["y"], 3)) for n in result["nodes"]}


def layout_rules(m):
    views = list(VIEWS.values())
    results = run([case(v, m, s) for v in views for s in SIZES])
    by = {(v, tuple(s)): r for (v, s), r in zip([(v, s) for v in views for s in SIZES], results)}
    for (view, size), r in by.items():
        cells, boxes = rects(r)
        assert cells, (view, size)
        # Names are 11 px text whatever the scale: the cell holds the icon, the gap and one line of it.
        for n in r["nodes"]:
            if n.get("cell"):
                assert n["size"] / 2 + 3 + 14 <= n["cell"][1] - n["size"] / 2 - 4, (view, size, "a name runs into the row below")
                assert n["cell"][0] >= 90, (view, size, "names truncated below 90 px")
        for key, rect in {**cells, **boxes}.items():
            assert inside(rect, size), f"{view} at {size}: {key} leaves the panel {rect}"
        anchors = [n for n in r["nodes"] if n["id"].startswith("anchor:")]
        assert [(a["x"], a["y"]) for a in anchors] == [(0, 0), tuple(size)], "the anchors hold the panel's corners"
        if size == MAIN or view in ("l2", "workloads"):
            items = sorted(cells.items())
            for i, (ka, a) in enumerate(items):
                for kb, b in items[i + 1:]:
                    assert not overlap(a, b), f"{view} at {size}: {ka} and {kb} overlap"
            boxed = sorted(boxes.items())
            for i, (ka, a) in enumerate(boxed):
                for kb, b in boxed[i + 1:]:
                    assert not overlap(a, b), f"{view} at {size}: boxes {ka} and {kb} overlap"
        # No item has a name (GHSA-fgmj-fm8m-jvvx); the option never sets zoom or centre (a refresh keeps them).
        assert not any(n["hasName"] for n in r["nodes"]) and not any(l["hasName"] for l in r["links"])
        assert "zoom" not in r["seriesKeys"] and "center" not in r["seriesKeys"]
        assert (r["layout"], r["roam"], r["nodeScaleRatio"], r["scaleLimit"]) == ("none", True, 1, {"min": 1, "max": 5})
        assert (r["version"], r["notMerge"]) == (2, False)
        assert r["legend"] == ["confirmed", "observed", "declared", "inferred", "unknown", "stale"]
        assert r["bannerHidden"] and r["handlers"] == ["click"]
    return by


def contents(by):
    r = {v: by[(v, MAIN)] for v in VIEWS.values()}
    ids = lambda view, prefix: [n["id"] for n in r[view]["nodes"] if n["id"].startswith(prefix)]
    # L2: every device a box holding its ports, every cable between two ports.
    assert len(ids("l2", "box:device/")) == 9 and len(ids("l2", "port/")) == 27
    assert len(r["l2"]["links"]) == 9 and all(l["source"].startswith("port/") and l["target"].startswith("port/") for l in r["l2"]["links"])
    assert sum(l["type"] == "solid" for l in r["l2"]["links"]) == 6 and sum(l["type"] == "dashed" for l in r["l2"]["links"]) == 3
    # L3: five prefixes holding 40 memberships, no link at all; what has no address is shown apart.
    assert len(ids("l3", "box:prefix/")) == 5 and len([n for n in r["l3"]["nodes"] if "|" in n["id"] and n["id"].startswith("prefix/")]) == 40
    assert not r["l3"]["links"] and len(ids("l3", "vm/")) == 7 and len(ids("l3", "box:group/outside")) == 1  # 7 guests without an address
    # Workloads: 35 guests in 5 hosts.
    assert len(ids("workloads", "box:device/")) == 5 and len(ids("workloads", "vm/")) == 35 and not r["workloads"]["links"]
    # Applications: 36 services, 4 buckets inside Garage, 23 routes and 16 uses.
    assert len([i for i in ids("applications", "svc/") if "|" not in i]) + len(ids("applications", "box:svc/")) == 36
    assert len(ids("applications", "box:svc/garage")) == 1 and len(ids("applications", "svc/garage|bucket/")) == 4
    assert len(r["applications"]["links"]) == 39 and {l["type"] for l in r["applications"]["links"]} == {"dashed"}
    # Overview: devices, the hosts holding their guests, cables drawn device to device.
    assert len(ids("overview", "vm/")) == 35 and len(ids("overview", "box:device/hv-")) == 5
    # Nine cables, eight pairs of devices: hv-c's two cables are one line whose tooltip names both.
    assert len(r["overview"]["links"]) == 8 and not any(l["source"].startswith("port/") for l in r["overview"]["links"])
    for v in r.values():
        nodes = {n["id"] for n in v["nodes"]}
        assert all(l["source"] in nodes and l["target"] in nodes for l in v["links"]), "a link to no node"
    (double,) = [l for l in r["overview"]["links"] if "box:device/hv-c" in (l["source"], l["target"])]
    assert double["tip"].count("<b>ports</b>") == 2
    # Unconnected and unknown: the route nobody resolves, drawn alone and hollow.
    (lonely,) = [n for n in r["applications"]["nodes"] if n["id"] == "svc/unresolved-route"]
    assert lonely["style"]["color"] == "transparent" and lonely["style"]["borderType"] == "dashed"
    assert not [l for l in r["applications"]["links"] if "svc/unresolved-route" in (l["source"], l["target"])]
    # Labels are the names; the tooltip names kind, evidence, confidence, state, last seen (and ports for a cable).
    (port,) = [n for n in r["l2"]["nodes"] if n["id"] == "port/core-switch/5"]
    assert port["text"] == "5" and "<b>evidence</b> netbox-entered" in port["tip"] and "<b>last seen</b>" in port["tip"]
    cable = [l for l in r["l2"]["links"] if "port/core-switch/5" in (l["source"], l["target"])][0]
    assert "<b>ports</b> 5 – nic0" in cable["tip"] and "lldp-heard" in cable["tip"] and "→" in cable["tip"]


def stable(m, by):
    # Same data in another order: the same picture.
    for view in VIEWS.values():
        shuffled = case(view, m)
        random.Random(3).shuffle(shuffled["frames"])
        again = run([shuffled])[0]
        assert positions(again) == positions(by[(view, MAIN)]), f"{view}: another order of the same series moved something"
    # One more guest on a host with a free cell (hv-a: 6 guests, 9 cells in Workloads, 8 in the overview) moves only that
    # host's guests: the box keeps its size and place. A box grows by one row only when its last free cell is taken;
    # then the boxes after it may move (the guide says so).
    bigger = copy.deepcopy(m)
    bigger.nodes["vm/added-guest"] = {**m.nodes["vm/identity-01"], "id": "vm/added-guest", "name": "added-guest"}
    bigger.edges["contains:device/hv-a>vm/added-guest"] = {**m.edges["contains:device/hv-a>vm/identity-01"],
                                                          "id": "contains:device/hv-a>vm/added-guest", "target": "vm/added-guest"}
    bigger.seen["vm/added-guest"] = NOW - 300
    host_a = {e["target"] for e in m.edges.values() if e["kind"] == "contains" and e["source"] == "device/hv-a" and e["target"].startswith("vm/")}
    assert len(host_a) == 6
    for view in ("workloads", "overview"):
        before, after = positions(by[(view, MAIN)]), positions(run([case(view, bigger)])[0])
        moved = {k for k in before if before[k] != after.get(k)}
        assert moved <= host_a, f"{view}: {sorted(moved)} moved"
        assert "vm/added-guest" in after


def honesty(m):
    # Stale evidence is drawn grey and named; an old snapshot shows the banner; no model says so.
    keys = [k for k in m.edges if k.startswith("cable:") and "core-switch/5" in k]
    old = {"vm/observability-10": NOW - 7200, keys[0]: NOW - 7200}
    r = run([case("workloads", m, seen_shift=old), case("l2", m, seen_shift=old, snapshot=NOW - 4000),
             {"view": "l2", "size": list(MAIN), "now": NOW * 1000, "frames": []}])
    (vm,) = [n for n in r[0]["nodes"] if n["id"] == "vm/observability-10"]
    assert r[0]["categories"][vm["category"]] == "stale" and "<b>state</b> stale" in vm["tip"] and "<b>last seen</b> 2 h ago" in vm["tip"]
    assert any(l["color"] == "#6b7078" and l["type"] == "dotted" for l in r[1]["links"])
    assert not r[1]["bannerHidden"] and "67 min old" in r[1]["banner"]
    assert not r[2]["bannerHidden"] and "No topology model" in r[2]["banner"]
    # A label set that changed within the seven days: the newest is drawn, once.
    changed = case("workloads", m)
    newer = {**m.nodes["vm/observability-10"], "confidence": "unknown"}
    changed["frames"].append({"refId": "A", "length": 1, "fields": [{"name": "Time", "type": "time", "values": [NOW * 1000]},
                              {"name": "Value", "type": "number", "labels": {"__name__": "homelab_topology_node_info", **newer}, "values": [NOW - 60]}]})
    (vm,) = [n for n in run([changed])[0]["nodes"] if n["id"] == "vm/observability-10"]
    assert vm["style"]["color"] == "transparent", "the label set pushed last wins"
    # Whatever reaches the tooltip is escaped.
    odd = copy.deepcopy(m)
    odd.nodes["vm/observability-10"]["name"] = '<img src=x onerror="alert(1)">'
    (vm,) = [n for n in run([case("workloads", odd)])[0]["nodes"] if n["id"] == "vm/observability-10"]
    assert "<img" not in vm["tip"] and "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in vm["tip"]


def dashboards():
    uids = []
    for stem, view in VIEWS.items():
        board = json.loads((BOARDS / f"{stem}.json").read_text())
        uids.append(board["uid"])
        assert board["uid"] == stem and board["title"] == TITLES[stem] and board["refresh"] == "1m" and not board["editable"]
        assert sorted(l["url"] for l in board["links"]) == sorted(f"/d/{s}" for s in VIEWS if s != stem), "each view links to the others"
        (text,) = [p for p in board["panels"] if p["type"] == "text"]
        assert len(text["options"]["content"].splitlines()) == 1 and len(text["options"]["content"]) < 260, "what the layer lacks, in one line"
        (panel,) = [p for p in board["panels"] if p["type"] == PLUGIN]
        assert panel["pluginVersion"] == "7.3.0" and panel["datasource"] == {"type": "prometheus", "uid": "prometheus"}
        assert (panel["options"]["renderer"], panel["options"]["map"], panel["options"]["editorMode"]) == ("canvas", "none", "code")
        assert panel["options"]["getOption"] == f"const VIEW = '{view}';\n" + (PANELS / "topology.js").read_text(), "run build.py"
        assert {t["refId"]: t["expr"] for t in panel["targets"]} == QUERIES, "the model's series only"
        assert all(t["instant"] and not t["range"] for t in panel["targets"])
        assert panel["gridPos"]["w"] == 24 and panel["gridPos"]["h"] == 22
        assert not re.search(r"https?://", (BOARDS / f"{stem}.json").read_text()), "nothing from outside"
    assert BUILD.TOPOLOGY == VIEWS
    assert subprocess.run([sys.executable, str(PANELS / "build.py"), "--check"]).returncode == 0
    code = (PANELS / "topology.js").read_text()
    configured = set(re.findall(r"^  (\w+): \{ title:", code, re.M))
    assert configured == set(VIEWS.values()), "one configuration per view in VIEWS"
    for forbidden in ("fetch(", "innerHTML", "document.", "eval(", "force", "setInterval", "setTimeout", "http"):
        assert forbidden not in code, forbidden
    assert "layout: 'none'" in code and "formatter: (p) => (p.data && p.data.tip) || ''" in code
    # The homepage has no card for these views (work package #463).
    homepage = " ".join(p.read_text() for p in (ROOT / "services/homepage").rglob("*") if p.is_file() and p.suffix in (".yaml", ".yml", ".json"))
    assert "/d/topology-" not in homepage


def main():
    dashboards()
    m = live_model()
    by = layout_rules(m)
    contents(by)
    stable(m, by)
    honesty(m)
    small = T.project(json.loads((ROOT / "tests/fixtures/topology-netbox.json").read_text()), {}, {}, NOW)
    for r in run([case(v, small) for v in VIEWS.values()]):
        assert all(inside(rect, MAIN) for rect in {**rects(r)[0], **rects(r)[1]}.values())
    print("PASS: topology views (#463): five dashboards from the model's four series; under Node at five panel sizes every "
          "entity and box inside the panel, none overlapping, positions independent of the series' order, one more "
          "guest moving only its host's guests; stale, unknown, banner and escaping as the design says")


if __name__ == "__main__":
    main()
