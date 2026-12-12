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
import os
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
# Panel sizes in pixels (estimates: an 18-row panel, its title and padding, full width) at the four screens of the work
# package: 2560×720, 1920×1080 kiosk, 1920×1080 with the menu docked, 1440×900; and a lower one.
SIZES = [(2512, 620), (1872, 620), (1560, 620), (1392, 620), (1872, 540)]
MAIN = (1872, 620)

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
    sw_ports = {n: port(sw, str(n) if n <= 16 else ("mgmt", "vlan1")[n - 17]) for n in range(1, 19)}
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
  const band = option.graphic[0];
  // What ECharts' graph needs (round 3): per series, ids unique, every link's ends among the series' ids, and nothing
  // undefined or not finite anywhere in data or links.
  const structure = option.series.map((s) => {
    const ids = s.data.map((d) => d.id);
    const known = new Set(ids);
    const bad = [];
    const walk = (v, path) => {
      if (v === undefined) bad.push(path);
      else if (typeof v === 'number' && !Number.isFinite(v)) bad.push(path);
      else if (Array.isArray(v)) v.forEach((x, i) => walk(x, `${path}[${i}]`));
      else if (v && typeof v === 'object') Object.entries(v).forEach(([k, x]) => walk(x, `${path}.${k}`));
    };
    s.data.forEach((d, i) => walk(d, `data[${i}]`));
    s.links.forEach((l, i) => walk(l, `links[${i}]`));
    return { id: s.id, nodes: ids.length, duplicates: ids.filter((id, i) => ids.indexOf(id) !== i),
      missingIds: ids.filter((id) => typeof id !== 'string' || !id).length,
      dangling: s.links.filter((l) => !known.has(l.source) || !known.has(l.target)).map((l) => `${l.source} > ${l.target}`),
      selfLinks: s.links.filter((l) => l.source === l.target).length, bad: bad.slice(0, 5),
      positions: s.data.every((d) => Number.isFinite(d.x) && Number.isFinite(d.y)) };
  });
  const texts = band.children.filter((e) => e.type === 'text');
  results.push({
    version: ret.version, notMerge: ret.notMerge, keys: Object.keys(option), seriesKeys: Object.keys(series), structure,
    layout: series.layout, roam: series.roam, scaleLimit: series.scaleLimit, nodeScaleRatio: series.nodeScaleRatio, handlers,
    band: { id: band.id, action: band.$action, bottom: band.info.bottom, texts: texts.map((t) => ({ id: t.id || '', text: t.style.text, x: t.x, y: t.y, font: t.style.font })),
      shapes: band.children.filter((e) => e.type !== 'text').length, types: band.children.map((e) => e.type) },
    legend: option.series.slice(1).map((s) => ({ id: s.id, type: s.type, roam: s.roam, silent: s.silent, layout: s.layout,
      icons: s.data.filter((d) => String(d.id).startsWith('legend:')).map((d) => ({ id: d.id, y: d.y, symbol: d.symbol, hasName: 'name' in d })) })),
    nodes: series.data.map((d) => ({ id: d.id, x: d.x, y: d.y, size: d.symbolSize, symbol: d.symbol || '', rect: d.rect, radius: d.radius,
      entity: d.entity, port: !!d.port, edge: d.edge || '', offset: d.symbolOffset || [0, 0], band: d.band, font: d.font, hasName: 'name' in d,
      labelSize: d.label && d.label.fontSize, labelWidth: d.label && d.label.width, labelShow: !!(d.label && d.label.show),
      text: label({ data: d }), tip: fmt({ data: d }), style: d.itemStyle || {} })),
    links: series.links.map((l) => ({ source: l.source, target: l.target, hasName: 'name' in l, type: l.lineStyle.type, color: l.lineStyle.color,
      curveness: l.lineStyle.curveness, tip: fmt({ data: l }) })),
  });
}
process.stdout.write(JSON.stringify(results));
"""


def run(cases):
    node = shutil.which("node")
    assert node, "node is not on PATH: the panel code's layout is tested under Node"
    ran = subprocess.run([node, "-e", HARNESS, "-", str(PANELS / "topology.js")], input=json.dumps(cases),
                         capture_output=True, text=True, timeout=300)
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def case(view, m, size=MAIN, **kw):
    return {"view": view, "size": list(size), "now": NOW * 1000, "frames": frames(m, **kw)}


def kind_of(n):
    """box, head, hicon, note, title, anchor, or entity."""
    head = n["id"].split(":", 1)[0]
    return head if ":" in n["id"] and head in ("box", "head", "hicon", "note", "title", "anchor") else "entity"


def overlap(a, b):
    return a[0] < b[0] + b[2] - 0.01 and b[0] < a[0] + a[2] - 0.01 and a[1] < b[1] + b[3] - 0.01 and b[1] < a[1] + a[3] - 0.01


def inside(r, size):
    return r[0] >= -0.01 and r[1] >= -0.01 and r[0] + r[2] <= size[0] + 0.01 and r[1] + r[3] <= size[1] + 0.01


def contains(r, x, y):
    return r[0] - 0.01 <= x <= r[0] + r[2] + 0.01 and r[1] - 0.01 <= y <= r[1] + r[3] + 0.01


def crosses(p, q, r, shrink=1.0):
    """The segment p-q passes through the inside of rectangle r (Liang-Barsky, the border shrunk by `shrink`)."""
    x0, y0, w, h = r[0] + shrink, r[1] + shrink, r[2] - 2 * shrink, r[3] - 2 * shrink
    if w <= 0 or h <= 0:
        return False
    dx, dy = q[0] - p[0], q[1] - p[1]
    t0, t1 = 0.0, 1.0
    for edge_p, edge_q in ((-dx, p[0] - x0), (dx, x0 + w - p[0]), (-dy, p[1] - y0), (dy, y0 + h - p[1])):
        if edge_p == 0:
            if edge_q < 0:
                return False
            continue
        t = edge_q / edge_p
        if edge_p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return t1 - t0 > 1e-6


def positions(result):
    return {n["id"]: (round(n["x"], 3), round(n["y"], 3)) for n in result["nodes"]}


def boxes_of(result):
    return {n["id"][4:]: n["rect"] for n in result["nodes"] if kind_of(n) == "box"}


def layout_rules(m):
    views = list(VIEWS.values())
    pairs = [(v, s) for v in views for s in SIZES]
    by = dict(zip(pairs, run([case(v, m, s) for v, s in pairs])))
    for (view, size), r in by.items():
        where = f"{view} at {size[0]}×{size[1]}"
        nodes = {n["id"]: n for n in r["nodes"]}
        drawn = [n for n in r["nodes"] if n.get("rect")]
        cells = [n for n in drawn if kind_of(n) == "entity"]
        cards = [n for n in drawn if kind_of(n) == "box"]
        assert cells, where
        # Inside the panel, below the band (the note, the banner and the legend).
        anchor = nodes["anchor:0"]
        assert anchor["band"] == r["band"]["bottom"] and (nodes["anchor:0"]["x"], nodes["anchor:0"]["y"]) == (0, 0)
        assert (nodes["anchor:1"]["x"], nodes["anchor:1"]["y"]) == tuple(size), "the anchors hold the panel's corners"
        for n in drawn:
            assert inside(n["rect"], size), f"{where}: {n['id']} leaves the panel {n['rect']}"
            assert n["rect"][1] >= r["band"]["bottom"] - 0.01, f"{where}: {n['id']} is in the legend's band"
        for t in r["band"]["texts"]:
            assert t["x"] >= 0 and all(len(line) * int(re.search(r"(\d+)px", t["font"]).group(1)) * 0.6 <= size[0] - t["x"] + 0.5
                                       for line in t["text"].split("\n")), f"{where}: band text cut at the right edge"
        # Text: 12 px at least, 13 at 1920 wide and more; every name has its cell's height and a useful width.
        assert anchor["font"] >= (13 if size[0] >= 1800 else 12), (where, anchor["font"])
        for n in cells:
            assert n["labelSize"] >= 12 and n["rect"][3] >= n["labelSize"] + 8, (where, n["id"])
            assert n["port"] or n["labelWidth"] >= 70, (where, n["id"], "a name cut below 70 px")
        # Nothing overlaps: cells and ports among themselves, cards among themselves, titles and notes with both.
        loose = cells + [n for n in drawn if kind_of(n) in ("title", "note")]
        for i, a in enumerate(loose):
            for b in loose[i + 1:]:
                assert not overlap(a["rect"], b["rect"]), f"{where}: {a['id']} and {b['id']} overlap"
        for i, a in enumerate(cards):
            assert a["symbol"].startswith("path://M") and a["radius"] <= 8, f"{where}: {a['id']} is not a card with a small radius"
            for b in cards[i + 1:]:
                assert not overlap(a["rect"], b["rect"]), f"{where}: cards {a['id']} and {b['id']} overlap"
        # A link ends on a node or on a card's top or bottom edge (its header, placed there), never inside a card's body; a port
        # with a cable is placed on the edge its cable leaves from. It crosses no other card, and in the overview and L2
        # runs over no other node.
        for l in r["links"]:
            ends = []
            for key in (l["source"], l["target"]):
                n = nodes[key]
                if kind_of(n) == "head":
                    box = nodes[f"box:{key[5:]}"]
                    edge_y = {"top": box["rect"][1], "bottom": box["rect"][1] + box["rect"][3]}.get(n["edge"])
                    assert edge_y is not None and abs(n["y"] - edge_y) < 0.01 and box["rect"][0] <= n["x"] <= box["rect"][0] + box["rect"][2], (where, key)
                else:
                    assert kind_of(n) == "entity", (where, key, "a link ends on something that is not drawn")
                    if n["port"]:
                        rect = n["rect"]
                        assert n["edge"] and abs(n["y"] - (rect[1] if n["edge"] == "top" else rect[1] + rect[3])) < 0.01, (where, key)
                        assert abs(n["y"] + n["offset"][1] - (rect[1] + rect[3] / 2)) < 0.01, "the square stays in its cell"
                ends.append(n)
            p, q = (ends[0]["x"], ends[0]["y"]), (ends[1]["x"], ends[1]["y"])
            for box in cards:
                if any(contains(box["rect"], e["x"], e["y"]) for e in ends):
                    continue
                assert not crosses(p, q, box["rect"]), f"{where}: the link {l['source']} – {l['target']} crosses {box['id']}"
            if view in ("overview", "l2"):
                for n in cells:
                    if n["id"] in (l["source"], l["target"]):
                        continue
                    assert not crosses(p, q, n["rect"], 2), f"{where}: the link {l['source']} – {l['target']} runs over {n['id']}"
        # No item has a name (GHSA-fgmj-fm8m-jvvx); the option never sets zoom or centre (a refresh keeps them).
        assert not any(n["hasName"] for n in r["nodes"]) and not any(l["hasName"] for l in r["links"])
        assert "zoom" not in r["seriesKeys"] and "center" not in r["seriesKeys"] and "legend" not in r["keys"]
        assert (r["layout"], r["roam"], r["nodeScaleRatio"], r["scaleLimit"]) == ("none", True, 1, {"min": 1, "max": 5})
        assert (r["version"], r["notMerge"]) == (2, False) and r["handlers"] == ["click"]
        assert (r["band"]["id"], r["band"]["action"]) == ("band", "replace") and not any(t["id"] == "banner" for t in r["band"]["texts"])
        # The graphic component has text, rect, circle and line, but no path element (ECharts 5.6: "graphic type path can
        # not be found"): the kinds' icons are a second graph, fixed (no roam) and silent, inside the band.
        assert set(r["band"]["types"]) <= {"text", "rect", "circle", "line"}, r["band"]["types"]
        (legend,) = r["legend"]
        assert (legend["id"], legend["type"], legend["roam"], legend["silent"], legend["layout"]) == ("legend", "graph", False, True, "none")
        assert legend["icons"] and all(i["symbol"].startswith("path://") and not i["hasName"] and i["y"] < r["band"]["bottom"] for i in legend["icons"])
    return by


def crossings(pairs):
    return sum(1 for i, (a1, b1) in enumerate(pairs) for a2, b2 in pairs[i + 1:] if (a1 - a2) * (b1 - b2) < 0)


def contents(m, by):
    r = {v: by[(v, MAIN)] for v in VIEWS.values()}
    ids = lambda view, prefix: [n["id"] for n in r[view]["nodes"] if n["id"].startswith(prefix)]
    node = lambda view, key: [n for n in r[view]["nodes"] if n["id"] == key][0]
    # Every view says what its layer lacks, in its band, and explains its kinds, links and states.
    code = (PANELS / "topology.js").read_text()
    notes = dict(re.findall(r"^  (\w+): \{ title: .*?note: '((?:[^'\\]|\\.)*)'", code, re.M | re.S))
    assert set(notes) == set(VIEWS.values())
    for view, result in r.items():
        texts = [t["text"] for t in result["band"]["texts"]]
        assert " ".join(texts[0].split("\n")) == notes[view].replace("\\'", "'"), view
        assert "stale: evidence older than 45 min (label says since when)" in texts and "unknown: no evidence of the relationship" in texts
        assert ("declared link" in texts) == (view in ("overview", "l2", "applications"))
    # L2: the switch a faceplate, its ports in numeric order, then mgmt and vlan1; every device a card holding its
    # ports; nine cables from port to port; a free port is hollow, a port with a cable filled.
    switch_ports = sorted((n for n in r["l2"]["nodes"] if n["id"].startswith("port/core-switch/")), key=lambda n: (n["rect"][1], n["rect"][0]))
    assert [n["text"] for n in switch_ports] == [str(i) for i in range(1, 17)] + ["mgmt", "vlan1"], [n["text"] for n in switch_ports]
    assert len({n["rect"][1] for n in switch_ports}) == 1, "18 ports are one row at 1920"
    assert len(ids("l2", "box:device/")) == 9 and len(ids("l2", "port/")) == 27
    assert len(r["l2"]["links"]) == 9 and all(l["source"].startswith("port/") and l["target"].startswith("port/") for l in r["l2"]["links"])
    assert sum(l["type"] == "solid" for l in r["l2"]["links"]) == 6 and sum(l["type"] == "dashed" for l in r["l2"]["links"]) == 3
    assert node("l2", "port/core-switch/2")["style"]["color"] == "transparent" and node("l2", "port/core-switch/5")["style"]["color"] != "transparent"
    face = boxes_of(r["l2"])["device/core-switch"]
    for d in ("device/hv-a", "device/edge-fw", "device/wifi-ap"):
        card = boxes_of(r["l2"])[d]
        assert card[1] + card[3] <= face[1] or card[1] >= face[1] + face[3], f"{d} is above or below the switch"
    # L3: five prefixes holding 40 memberships, members by kind (router, switch, other devices, hosts, guests); the two
    # empty prefixes are compact cards saying so; what has no address in a card apart; no link.
    assert len(ids("l3", "box:prefix/")) == 5 and len([i for i in ids("l3", "prefix/") if "|" in i]) == 40 and not r["l3"]["links"]
    members = [n for n in r["l3"]["nodes"] if n["id"].startswith("prefix/10.20.0.0/24|")]
    members.sort(key=lambda n: (round(n["y"]), n["x"]))
    assert [n["text"] for n in members] == ["edge-fw", "core-switch", "nas-01", "wifi-ap", "hv-a", "hv-b", "hv-c", "hv-d", "hv-e"], [n["text"] for n in members]
    for empty in ("10.42.0.0/16", "10.43.0.0/16"):
        assert node("l3", f"note:prefix/{empty}")["text"] == "no member recorded"
        assert boxes_of(r["l3"])[f"prefix/{empty}"][3] <= 3 * node("l3", "anchor:0")["font"] + 50, "an empty prefix is a compact card"
    assert len(ids("l3", "vm/")) == 7 and len(ids("l3", "box:group/outside")) == 1
    # Workloads: 35 guests in 5 hosts.
    assert len(ids("workloads", "box:device/")) == 5 and len(ids("workloads", "vm/")) == 35 and not r["workloads"]["links"]
    # Overview: the switch above one row of cards; eight lines (hv-c's two cables are one, whose tooltip names both),
    # each from the switch to a card's top edge or a device.
    assert len(r["overview"]["links"]) == 8 and len(ids("overview", "vm/")) == 35 and len(ids("overview", "box:device/hv-")) == 5
    sw = node("overview", "head:device/core-switch")
    assert sw["edge"] == "bottom"
    for l in r["overview"]["links"]:
        assert "head:device/core-switch" in (l["source"], l["target"])
        other = node("overview", l["target"] if l["source"] == "head:device/core-switch" else l["source"])
        assert other["edge"] == "top" and other["y"] > sw["y"], "every cable leaves the switch downwards to a card's top edge"
    (double,) = [l for l in r["overview"]["links"] if "head:device/hv-c" in (l["source"], l["target"])]
    assert double["tip"].count("<b>ports</b>") == 2
    # Applications: 36 services, three tiers left to right, the route nobody resolves apart and hollow, 23 routes and
    # 16 uses, fewer crossings than in alphabetical order.
    app = r["applications"]
    services = [n for n in app["nodes"] if n["id"].startswith("svc/") and kind_of(n) == "entity" and "|" not in n["id"]]
    assert len(services) + len(ids("applications", "box:svc/")) == 36
    assert len(ids("applications", "svc/garage|")) == 0 and len([n for n in app["nodes"] if n["id"].startswith("bucket/")]) == 4
    assert len(app["links"]) == 39 and {l["type"] for l in app["links"]} == {"dashed"} and all(l["curveness"] > 0 for l in app["links"])
    x = lambda key: node("applications", key)["x"]
    assert x("svc/grafana") < x("vm/infra-observability-service-00") < x("svc/database-only-0") < x("svc/postgresql") < boxes_of(app)["group/no-dependency"][0]
    titles = sorted((n for n in app["nodes"] if kind_of(n) == "title"), key=lambda n: n["x"])
    assert [n["text"] for n in titles] == ["Routed names  (23)", "Guests they route to  (23)", "Applications without a route  (10)", "Data services"]
    assert len({round(n["x"]) for n in services if n["id"] in {e["source"] for e in m.edges.values() if e["kind"] == "route"}}) == 1, "routed names in one column at 1920"
    lonely = node("applications", "svc/unresolved-route")
    assert lonely["style"]["color"] == "transparent" and lonely["style"]["borderType"] == "dashed"
    assert contains(boxes_of(app)["group/no-dependency"], lonely["x"], lonely["y"])
    y = lambda key: node("applications", key)["y"]
    routes = [(y(l["source"]), y(l["target"])) for l in app["links"] if l["target"].startswith("vm/") or l["source"].startswith("vm/")]
    assert len(routes) == 23
    names = sorted({e["source"] for e in m.edges.values() if e["kind"] == "route"}, key=lambda i: m.nodes[i]["name"])
    guests = sorted({e["target"] for e in m.edges.values() if e["kind"] == "route"}, key=lambda i: m.nodes[i]["name"])
    alphabetical = [(names.index(e["source"]), guests.index(e["target"])) for e in m.edges.values() if e["kind"] == "route"]
    assert crossings(routes) < crossings(alphabetical), (crossings(routes), crossings(alphabetical))
    # Labels are the names; the tooltip names kind, evidence, confidence, state, last seen (and ports for a cable).
    port = node("l2", "port/core-switch/5")
    assert port["text"] == "5" and "<b>evidence</b> netbox-entered" in port["tip"] and "<b>cable</b> lldp-heard, observed" in port["tip"]
    cable = [l for l in r["l2"]["links"] if "port/core-switch/5" in (l["source"], l["target"])][0]
    assert "<b>ports</b> 5 – nic0" in cable["tip"] and "lldp-heard" in cable["tip"] and "→" in cable["tip"]


def stable(m, by):
    # Same data in another order: the same picture.
    for view in VIEWS.values():
        shuffled = case(view, m)
        random.Random(3).shuffle(shuffled["frames"])
        assert positions(run([shuffled])[0]) == positions(by[(view, MAIN)]), f"{view}: another order of the same series moved something"
    # One more guest on a host whose card keeps a free cell moves only that host's guests. A card that fills grows by a
    # row and may move the cards after it (the guide says so); at 1920 at least two of the five hosts have room.
    room = 0
    for host in ("hv-a", "hv-b", "hv-c", "hv-d", "hv-e"):
        guests = {e["target"] for e in m.edges.values() if e["kind"] == "contains" and e["source"] == f"device/{host}" and e["target"].startswith("vm/")}
        template = sorted(guests)[0]
        bigger = copy.deepcopy(m)
        bigger.nodes["vm/added-guest"] = {**m.nodes[template], "id": "vm/added-guest", "name": "added-guest"}
        bigger.edges[f"contains:device/{host}>vm/added-guest"] = {**m.edges[f"contains:device/{host}>{template}"],
                                                                 "id": f"contains:device/{host}>vm/added-guest", "target": "vm/added-guest"}
        bigger.seen["vm/added-guest"] = NOW - 300
        for view in ("workloads", "overview"):
            before_result, after_result = by[(view, MAIN)], run([case(view, bigger)])[0]
            if boxes_of(before_result)[f"device/{host}"] != boxes_of(after_result)[f"device/{host}"]:
                continue
            before, after = positions(before_result), positions(after_result)
            moved = {k for k in before if before[k] != after.get(k)}
            assert moved <= guests, f"{view}, one more guest on {host}: {sorted(moved)} moved"
            assert "vm/added-guest" in after
            room += 1
    assert room >= 4, room


def honesty(m):
    # Stale evidence: grey, and the label says since when; a stale cable grey and dotted; an old snapshot shows the
    # banner (above the note); no model says so.
    keys = [k for k in m.edges if k.startswith("cable:") and "core-switch/5" in k]
    old = {"vm/observability-10": NOW - 7200, keys[0]: NOW - 7200}
    r = run([case("workloads", m, seen_shift=old), case("l2", m, seen_shift=old, snapshot=NOW - 4000),
             {"view": "l2", "size": list(MAIN), "now": NOW * 1000, "frames": []}])
    (vm,) = [n for n in r[0]["nodes"] if n["id"] == "vm/observability-10"]
    assert vm["text"] == "observability-10  · 2 h ago" and vm["style"]["color"] == "#6b7078"
    assert "<b>state</b> stale" in vm["tip"] and "<b>last seen</b> 2 h ago" in vm["tip"]
    assert any(l["color"] == "#6b7078" and l["type"] == "dotted" for l in r[1]["links"])
    (port,) = [n for n in r[1]["nodes"] if n["id"] == "port/core-switch/5"]
    assert port["style"]["color"] == "#6b7078"
    texts = r[1]["band"]["texts"]
    assert texts[0]["id"] == "banner" and "67 min old" in texts[0]["text"] and texts[1]["id"] == "note"
    assert r[2]["band"]["texts"][0]["id"] == "banner" and "No topology model" in r[2]["band"]["texts"][0]["text"]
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


def leftovers(m):
    """The live model as the panel reads it over seven days: besides the newest series, what an earlier run pushed.
    A guest that moved from hv-a to hv-b (its old host's containment still in the window), a guest whose newest label
    set names a host the containment does not, and a link to an entity no longer pushed."""
    extra = []

    def series(ref, name, labels, value):
        extra.append({"refId": ref, "length": 1, "fields": [{"name": "Time", "type": "time", "values": [NOW * 1000]},
                      {"name": "Value", "type": "number", "labels": {"__name__": name, **labels}, "values": [value]}]})
    moved = {**m.edges["contains:device/hv-b>vm/observability-10"], "id": "contains:device/hv-a>vm/observability-10", "source": "device/hv-a"}
    series("B", "homelab_topology_edge_info", moved, NOW - 86400)
    series("A", "homelab_topology_node_info", {**m.nodes["vm/identity-01"], "parent": "device/hv-c"}, NOW - 60)
    gone = {**m.edges["route:svc/grafana>vm/infra-observability-service-00"], "id": "route:svc/retired>vm/gone", "source": "svc/retired", "target": "vm/gone"}
    series("B", "homelab_topology_edge_info", gone, NOW - 3 * 86400)
    return extra


def structure(m):
    """What ECharts' graph accepts (round 3: Overview and Workloads threw "Cannot set properties of undefined (setting
    'dataIndex')" on the live model, a guest drawn twice): for each view, on the live-sized model and with the seven
    days' leftovers, in every series the ids are unique strings, every link's ends are among them, nothing is undefined
    or not finite. A moved guest is drawn once, in its current host."""
    cases = [case(v, m, s) for v in VIEWS.values() for s in (MAIN, SIZES[0])]
    cases += [case(v, m, s, extra=leftovers(m)) for v in VIEWS.values() for s in (MAIN, SIZES[0])]
    results = run(cases)
    for c, r in zip(cases, results):
        where = (c["view"], tuple(c["size"]), len(c["frames"]))
        assert [s["id"] for s in r["structure"]] == ["topology", "legend"], where
        for s in r["structure"]:
            assert s["nodes"] and not s["duplicates"] and not s["missingIds"], (where, s["id"], s["duplicates"][:5])
            assert not s["dangling"] and not s["selfLinks"], (where, s["id"], s["dangling"][:5])
            assert not s["bad"] and s["positions"], (where, s["id"], s["bad"])
    for c, r in zip(cases, results):
        if c["view"] in ("workloads", "overview") and len(c["frames"]) > len(frames(m)):
            guests = [n for n in r["nodes"] if n["id"] == "vm/observability-10"]
            boxes = boxes_of(r)
            assert len(guests) == 1 and contains(boxes["device/hv-b"], guests[0]["x"], guests[0]["y"]), "drawn once, in its current host"
            (moved,) = [n for n in r["nodes"] if n["id"] == "vm/identity-01"]
            assert contains(boxes["device/hv-c"], moved["x"], moved["y"]) or not any(contains(b, moved["x"], moved["y"]) for k, b in boxes.items() if k.startswith("device/")), \
                "a guest whose label names another host is not drawn in its old one"
    # ECharts itself, when a copy of the version the plugin bundles is given (TOPOLOGY_ECHARTS=<path to echarts.js>):
    # setOption on each view's option, server-side. Not in CI: no download enters the repository.
    library = os.environ.get("TOPOLOGY_ECHARTS")
    if library:
        script = r"""
const fs = require('fs');
const echarts = require(process.argv[2]);
const code = fs.readFileSync(process.argv[3], 'utf8');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const c of cases) {
  Date.now = () => c.now;
  const chart = echarts.init(null, null, { renderer: 'svg', ssr: true, width: c.size[0], height: c.size[1] });
  const stub = { getWidth: () => c.size[0], getHeight: () => c.size[1], on: () => {}, dispatchAction: () => {}, getZr: () => ({ on: () => {} }) };
  const ret = new Function('context', `const VIEW = ${JSON.stringify(c.view)};\n` + code)({ panel: { chart: stub, data: { series: c.frames } }, echarts });
  chart.setOption(ret.option);
  if (!chart.renderToSVGString().includes('<svg')) throw new Error('nothing drawn: ' + c.view);
  chart.dispose();
}
"""
        ran = subprocess.run(["node", "-e", script, "-", library, str(PANELS / "topology.js")], input=json.dumps(cases),
                             capture_output=True, text=True, timeout=300)
        assert ran.returncode == 0, [line for line in ran.stderr.splitlines() if "Error" in line][:3]
        print(f"ECharts setOption accepted the five views ({len(cases)} options) from {Path(library).name}")


def dashboards():
    for stem, view in VIEWS.items():
        board = json.loads((BOARDS / f"{stem}.json").read_text())
        assert board["uid"] == stem and board["title"] == TITLES[stem] and board["refresh"] == "1m" and not board["editable"]
        assert sorted(l["url"] for l in board["links"]) == sorted(f"/d/{s}" for s in VIEWS if s != stem), "each view links to the others"
        (panel,) = board["panels"]
        assert panel["type"] == PLUGIN and panel["pluginVersion"] == "7.3.0" and panel["datasource"] == {"type": "prometheus", "uid": "prometheus"}
        assert (panel["options"]["renderer"], panel["options"]["map"], panel["options"]["editorMode"]) == ("canvas", "none", "code")
        assert panel["options"]["getOption"] == f"const VIEW = '{view}';\n" + (PANELS / "topology.js").read_text(), "run build.py"
        assert {t["refId"]: t["expr"] for t in panel["targets"]} == QUERIES, "the model's series only"
        assert all(t["instant"] and not t["range"] for t in panel["targets"])
        assert panel["gridPos"] == {"x": 0, "y": 0, "w": 24, "h": 18}, "the whole page, and no taller than a 720 px screen"
        assert not re.search(r"https?://", (BOARDS / f"{stem}.json").read_text()), "nothing from outside"
    assert BUILD.TOPOLOGY == VIEWS
    assert subprocess.run([sys.executable, str(PANELS / "build.py"), "--check"]).returncode == 0
    code = (PANELS / "topology.js").read_text()
    assert set(re.findall(r"^  (\w+): \{ title:", code, re.M)) == set(VIEWS.values()), "one configuration per view in VIEWS"
    for forbidden in ("fetch(", "innerHTML", "document.", "eval(", "force", "setInterval", "setTimeout", "http"):
        assert forbidden not in code, forbidden
    assert "layout: 'none'" in code and "formatter: (p) => (p.data && p.data.tip) || ''" in code
    homepage = " ".join(p.read_text() for p in (ROOT / "services/homepage").rglob("*") if p.is_file() and p.suffix in (".yaml", ".yml", ".json"))
    assert "/d/topology-" not in homepage, "no Homepage card"


def main():
    dashboards()
    m = live_model()
    by = layout_rules(m)
    contents(m, by)
    stable(m, by)
    honesty(m)
    structure(m)
    small = T.project(json.loads((ROOT / "tests/fixtures/topology-netbox.json").read_text()), {}, {}, NOW)
    for r in run([case(v, small) for v in VIEWS.values()]):
        assert all(inside(n["rect"], MAIN) for n in r["nodes"] if n.get("rect"))
    print("PASS: topology views (#463): five dashboards from the model's four series; under Node at five panel sizes "
          "every card and entity inside the panel and below the legend's band, none overlapping, text 12 px and more, "
          "cards with a small radius, links ending on a node or a card's edge and crossing no other card; switch ports "
          "in numeric order, members by kind, applications ordered to fewer crossings; positions independent of the "
          "series' order, one more guest moving only its host's guests; stale, unknown, banner and escaping; every series "
          "as ECharts' graph needs it (unique ids, links between them, nothing undefined), a moved guest drawn once")


if __name__ == "__main__":
    main()
