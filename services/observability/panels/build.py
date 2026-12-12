#!/usr/bin/env python3
"""The files of the panels' code that are derived from something else.

  build.py              copy security-map.js into the panel of the dashboard Security Operations and of the rack's
                        Security Map, firewall-map.js into the map of Firewall Analytics, and topology.js, after the
                        line that names its view, into the panel of each dashboard of the folder Topology
  build.py --check      fail when a dashboard does not hold its file as it is (tests/security-map.py,
                        tests/topology-views.py)
  build.py --world NE   rewrite world-110m.geojson from Natural Earth's ne_110m_admin_0_countries.geojson

The geometry's source is natural-earth-vector at tag v5.1.2 (public domain), SHA-256
NE_SHA256 below: only the outlines and the countries' names are kept, with two decimals, without Antarctica.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE / "security-map.js"
FIREWALL_CODE = HERE / "firewall-map.js"
WORLD = HERE / "world-110m.geojson"
BOARD = HERE.parent / "dashboards/Security/security-operations.json"
FIREWALL_BOARD = HERE.parent / "dashboards/Security/firewall-analytics.json"
RACK_BOARD = HERE.parent / "dashboards/Rack Display/rack-threat-map.json"
PANEL_TYPE = "volkovlabs-echarts-panel"
TOPOLOGY_CODE = HERE / "topology.js"
TOPOLOGY_BOARDS = HERE.parent / "dashboards/Topology"
# The view each dashboard of the folder Topology draws (VIEWS in topology.js): file stem (and uid) -> view.
TOPOLOGY = {"topology-overview": "overview", "topology-l2": "l2", "topology-l3": "l3",
            "topology-workloads": "workloads", "topology-applications": "applications"}
NE_SHA256 = "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f"


def board_text(path=BOARD, code=CODE):
    """The dashboard at `path` with `code` as the getOption of its one Business Charts panel."""
    board = json.loads(path.read_text(encoding="utf-8"))
    (panel,) = [p for p in board["panels"] if p["type"] == PANEL_TYPE]
    panel["options"]["getOption"] = code.read_text(encoding="utf-8")
    return json.dumps(board, indent=2, ensure_ascii=False) + "\n"


# Each dashboard that holds a map's code: the dashboard and the file that is its source.
MAPS = {BOARD: CODE, RACK_BOARD: CODE, FIREWALL_BOARD: FIREWALL_CODE}


def topology_code(view):
    """The panel's code for one view: the line that names it, then topology.js as it is."""
    return f"const VIEW = '{view}';\n" + TOPOLOGY_CODE.read_text(encoding="utf-8")


def topology_text(stem):
    path = TOPOLOGY_BOARDS / f"{stem}.json"
    board = json.loads(path.read_text(encoding="utf-8"))
    (panel,) = [p for p in board["panels"] if p["type"] == PANEL_TYPE]
    panel["options"]["getOption"] = topology_code(TOPOLOGY[stem])
    return json.dumps(board, indent=2, ensure_ascii=False) + "\n"


def ring(points):
    out = []
    for lon, lat in points:
        point = [round(lon, 2), round(lat, 2)]
        if not out or point != out[-1]:
            out.append(point)
    return out if len(out) >= 4 else None


def polygon(rings):
    kept = [ring(r) for r in rings]
    return None if kept[0] is None else [r for r in kept if r]


def world(source):
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != NE_SHA256:
        sys.exit(f"{source}: not the pinned Natural Earth file (SHA-256 {NE_SHA256})")
    features = []
    for feature in json.loads(raw)["features"]:
        name = feature["properties"]["NAME"]
        if name == "Antarctica":
            continue
        geometry = feature["geometry"]
        parts = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
        parts = [p for p in map(polygon, parts) if p]
        features.append({"type": "Feature", "properties": {"name": name},
                         "geometry": {"type": "MultiPolygon", "coordinates": parts}})
    lines = ",\n".join(json.dumps(f, separators=(",", ":"), ensure_ascii=False) for f in features)
    return '{"type":"FeatureCollection","features":[\n' + lines + "\n]}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--world", metavar="NE_GEOJSON")
    args = parser.parse_args()
    if args.world:
        WORLD.write_text(world(args.world), encoding="utf-8")
    elif args.check:
        for path, code in MAPS.items():
            if path.read_text(encoding="utf-8") != board_text(path, code):
                sys.exit(f"{path.name} differs from {code.name}: run services/observability/panels/build.py")
        for stem in TOPOLOGY:
            if (TOPOLOGY_BOARDS / f"{stem}.json").read_text(encoding="utf-8") != topology_text(stem):
                sys.exit(f"{stem}.json differs from {TOPOLOGY_CODE.name}: run services/observability/panels/build.py")
    else:
        for path, code in MAPS.items():
            path.write_text(board_text(path, code), encoding="utf-8")
        for stem in TOPOLOGY:
            (TOPOLOGY_BOARDS / f"{stem}.json").write_text(topology_text(stem), encoding="utf-8")


if __name__ == "__main__":
    main()
