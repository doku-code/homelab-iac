#!/usr/bin/env python3
"""The Security folder's dashboards (work packages #402, #417): what their queries select on, that they stay bounded,
how many queries Security Operations sends per refresh and to which data source, that the map gets numbers, and that
variables and links lead somewhere. Static: no Grafana, Loki or VictoriaMetrics, so no query is run.
"""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DASHBOARDS = ROOT / "services/observability/dashboards"
LABELS = {"job", "firewall", "interface", "zone", "action", "direction", "ip_version", "protocol", "parse"}
METADATA = {"src_ip", "src_port", "dst_ip", "dst_port", "rule", "tcp_flags", "src_country_code", "src_country",
            "src_city", "src_lat", "src_lon", "src_asn", "src_as_org"}
# Fields whose number of values has no useful bound: a grouping on one is cut by topk, or only counted.
OPEN_ENDED = METADATA
CLAIMS = re.compile(r"attack|threat|malicious|intrusion|hacker", re.I)

boards = {name: json.loads((DASHBOARDS / "Security" / f"{name}.json").read_text())
          for name in ("security-operations", "firewall-analytics")}
DENIAL = "Blocked traffic is not a confirmed attack"
# DB-IP Lite's licence (CC BY 4.0, work package #406): the one outside link, visible directly under each map.
ATTRIBUTION = "[IP Geolocation by DB-IP](https://db-ip.com)"
# The panel's whole text, exactly: a link and nothing loaded from outside (an image form `![...](...)` would be).
CREDIT = "Locations: " + ATTRIBUTION + " (CC BY 4.0), looked up on the observability VM."
MAPS = {"security-operations": "Blocked inbound connections, live", "firewall-analytics": "Approximate source locations"}
uids = {json.loads(p.read_text())["uid"] for p in DASHBOARDS.glob("*/*.json")}


def panel_of(board, title):
    (panel,) = [p for p in boards[board]["panels"] if p["title"] == title]
    return panel


def strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value)


def query(expr, where):
    plain = re.sub(r"\$\{[^}]*\}", "x", expr)
    selectors = re.findall(r"\{([^{}]*)\}", plain)
    assert selectors, where
    for selector in selectors:
        names = set(re.findall(r"(\w+)\s*(?:=~|!=|!~|=)", selector))
        assert 'job="pfsense-filterlog"' in selector, (where, "no job selector")
        assert names <= LABELS, (where, "not a stream label", names - LABELS)
    filtered = set(re.findall(r"\|\s*(\w+)\s*(?:=~|!=|!~|=)", plain))
    assert filtered <= METADATA, (where, "not structured metadata", filtered - METADATA)
    assert set(re.findall(r"\[([^\]]*)\]", plain)) <= {"$__range", "$__interval"}, (where, "a range of its own")


VM = {"type": "prometheus", "uid": "prometheus"}
DASHBOARD = {"type": "datasource", "uid": "-- Dashboard --"}
# The metrics Loki's ruler records from the firewall log (work package #416's contract), with their labels, and the
# GeoIP database's build time written by alloy-geoip (#406). No metric carries a source address.
CONTRACT = {
    "pfsense:firewall_events:count1m": {"zone", "action", "direction", "protocol"},
    "pfsense:firewall_blocked_inbound:country:count1m": {"src_country_code", "src_country"},
    "pfsense:firewall_blocked_inbound:port:count1h": {"dst_port", "protocol"},
    "pfsense:firewall_blocked_inbound:network:count1h": {"src_asn", "src_as_org"},
    "pfsense:firewall_blocked_inbound:sources:count1h": set(),
    "pfsense:firewall_parse_failed:count1m": set(),
    "alloy_geoip_database_build_timestamp_seconds": {"database", "source"},
}


def metrics(expr, where):
    """A query on VictoriaMetrics reads only the contract's metrics and groups or selects only on their labels."""
    names = set(re.findall(r"\b(pfsense:[a-z0-9_:]+|alloy_[a-z0-9_]+)", expr))
    assert names and names <= set(CONTRACT), (where, names - set(CONTRACT))
    known = set().union(*(CONTRACT[n] for n in names))
    for metric, selector in re.findall(r"(pfsense:[a-z0-9_:]+|alloy_[a-z0-9_]+)\{([^}]*)\}", expr):
        assert set(re.findall(r"(\w+)\s*(?:=~|!=|!~|=)", selector)) <= CONTRACT[metric], (where, selector)
    for grouped in re.findall(r"by \(([^)]*)\)", expr):
        assert {g.strip() for g in grouped.split(",")} <= known, (where, grouped)
    assert "src_ip" not in expr, (where, "addresses stay in Loki")


def links(node):
    if isinstance(node, dict):
        if "url" in node:
            yield node
        for value in node.values():
            yield from links(value)
    elif isinstance(node, list):
        for value in node:
            yield from links(value)


def px(rows):
    """Height of a block of grid rows: Grafana's rows are 30 px with 8 px between them."""
    return rows * 30 + max(rows - 1, 0) * 8


def readable(name, board):
    """Every panel has room for its content (work package #423; the operator saw panels squeezed to invisibility). The
    minimum sizes are in grid columns (a 1920 px screen has about 80 px per column, a 1440 px one 60 px) and rows."""
    panels = board["panels"]
    for panel in panels:
        g, kind = panel["gridPos"], panel["type"]
        where = (name, panel["title"], g)
        if kind == "stat":
            # One value in a tile of at least 6 columns; more values need 6 more columns for each.
            assert g["w"] >= 6 and g["h"] >= 5 and len(panel["targets"]) <= g["w"] // 6, where
        elif kind in ("bargauge", "table"):
            # Text labels (a network, an address with its country) and several columns: 8 columns at least, and the
            # six ranked bars of a bar gauge their height.
            assert g["w"] >= 8 and g["h"] >= (9 if kind == "bargauge" else 8), where
            if kind == "bargauge" and panel["options"]["reduceOptions"]["values"]:
                # A bar is titled by its value field's display name when that field has one, and `organize` gives the
                # renamed value column one: every bar would read "events" and the row's text columns would never show
                # (work package #423, round 2). The override names the bar from its own row, and the numeric fields
                # are read (the filter `/^events$/` no longer matches the display name).
                renamed = {n for t in panel["transformations"] if t["id"] == "organize"
                           for n in t["options"].get("renameByName", {}).values()}
                texts = [c for c in next(t for t in panel["transformations"] if t["id"] == "organize")["options"]["indexByName"]
                         if c not in renamed]
                (override,) = [o for o in panel["fieldConfig"]["overrides"] if o["matcher"] == {"id": "byName", "options": "events"}]
                (property,) = override["properties"]
                assert property["id"] == "displayName" and property["value"], where
                assert re.findall(r"\$\{__data\.fields\.(\w+)\}", property["value"]) == texts, (where, "a bar is named by its row's text columns")
                assert re.sub(r"\$\{__data\.fields\.\w+\}", "", property["value"]).strip(" ·") == "", where
                assert panel["options"]["reduceOptions"]["fields"] == "", (where, "the numeric fields")
        elif kind in ("timeseries", "geomap", "volkovlabs-echarts-panel"):
            assert g["w"] >= 12 and g["h"] >= 7, where
    # At most three panels in a row of the grid (the credit line under a map is a caption, not a panel).
    rows = {}
    for panel in panels:
        if panel["type"] != "text":
            for y in range(panel["gridPos"]["y"], panel["gridPos"]["y"] + panel["gridPos"]["h"]):
                rows.setdefault(y, set()).add(panel["id"])
    assert max(map(len, rows.values())) <= 3, (name, "more than three panels in a row")
    # The map is the first thing and the largest panel (a long table of events may be taller further down).
    geo = panel_of(name, MAPS[name])
    area = lambda p: p["gridPos"]["w"] * p["gridPos"]["h"]
    assert (geo["gridPos"]["x"], geo["gridPos"]["y"]) == (0, 0 if name == "security-operations" else 2), name
    assert all(area(geo) > area(p) for p in panels if p is not geo and p["type"] != "table"), (name, "the map is not the largest panel")


for name, board in boards.items():
    text = (DASHBOARDS / "Security" / f"{name}.json").read_text()
    assert board["uid"] == name and text == json.dumps(board, indent=2, ensure_ascii=False) + "\n"
    assert text.count(ATTRIBUTION) == 1, (name, "the DB-IP attribution, once")
    assert not re.search(r"https?://|//[a-z0-9-]+\.[a-z]{2,}/", text.replace(CREDIT, "")), (name, "an outside URL")
    geo = panel_of(name, MAPS[name])["gridPos"]
    (credit,) = [p for p in board["panels"] if p["type"] == "text" and ATTRIBUTION in p["options"]["content"]]
    assert credit["gridPos"] == {"x": geo["x"], "y": geo["y"] + geo["h"], "w": geo["w"], "h": 2}, (name, "not under the map, two rows high: one cuts the letters in half")
    assert credit["options"] == {"mode": "markdown", "content": CREDIT}, (name, "the attribution's exact text")
    assert "description" not in credit and credit["title"] == "", (name, "visible, not on hover")
    panels = board["panels"]
    assert len({p["id"] for p in panels}) == len(panels), (name, "panel ids")
    readable(name, board)
    cells = [(x, y) for p in panels for g in [p["gridPos"]]
             for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])]
    assert len(set(cells)) == len(cells) and max(x for x, _ in cells) < 24, (name, "panels overlap")

    # Every string: titles, descriptions, display names, `noValue`, legends, text panels and the live map's code. The one
    # use of the word is the sentence that denies it, which both dashboards carry.
    assert any(DENIAL in value for value in strings(board)), (name, "no sentence about what blocked traffic is")
    for value in strings(board):
        assert not CLAIMS.search(value.replace(DENIAL, "")), (name, value)

    for panel in panels:
        for target in panel.get("targets", []):
            where = (name, panel["title"], target["refId"])
            if target["datasource"] == VM:
                assert name == "security-operations", (where, "Firewall Analytics reads the logs")
                metrics(target["expr"], where)
                continue
            if target["datasource"] == DASHBOARD:
                assert set(target) <= {"refId", "datasource", "panelId", "withTransforms"}, where
                continue
            assert target["datasource"] == {"type": "loki", "uid": "loki"}, where
            expr = target["expr"]
            query(expr, where)
            if not expr.startswith("{"):
                # Outside a `sum`, Loki would answer one series per value of every structured-metadata field.
                wrapped = len(re.findall(r"sum(?: by \([^)]*\) )?\((?:count_over_time|rate)\(", expr))
                assert wrapped == len(re.findall(r"count_over_time\(|rate\(", expr)), (where, "no sum around")
                for grouped in re.findall(r"sum by \(([^)]*)\)", expr):
                    if OPEN_ENDED & set(grouped.replace(" ", "").split(",")):
                        assert expr.startswith("topk(") or expr.startswith("count(sum by"), (where, "unbounded")
            elif panel["type"] != "volkovlabs-echarts-panel":
                assert 0 < target["maxLines"] <= 500, (where, "a log query without a limit")

    # Every variable is read somewhere: by a query, or by the live map's code.
    used = json.dumps([p.get("targets") for p in panels]) + json.dumps([p.get("options") for p in panels])
    for variable in board["templating"]["list"]:
        # The live map's code names the constant it reads (`value('site_lon', …)`) instead of writing `$site_lon`.
        assert re.search(r"(\$\{?|value\(')" + variable["name"] + r"\b", used), (name, variable["name"], "unused")

    for link in links(board):
        url = urlsplit(link["url"])
        assert not url.scheme and not url.netloc, link["url"]
        if url.path.startswith("/d/"):
            assert url.path[3:] in uids, link["url"]
            for key in parse_qs(url.query):
                names = {v["name"] for v in boards[url.path[3:]]["templating"]["list"]}
                assert key in ("from", "to") or key.startswith("var-") and key[4:] in names, link["url"]
        else:
            assert url.path == "/explore", link["url"]
            (pane,) = json.loads(parse_qs(url.query)["panes"][0]).values()
            assert pane["datasource"] == "loki"
            for item in pane["queries"]:
                query(item["expr"], link["url"])

# Security Operations (work package #417): a wall that refreshes every 10 s. No panel follows the picked range, so none
# can scan a long one; the logs answer at most one log query (the live map's) and one instant query per refresh; every
# other number comes from VictoriaMetrics; the ticker reuses the map's answer. Ranked bars and no pie. The layout is
# read by the rules of `readable()` below, not by a one-screen bound (work package #423).
operations = boards["security-operations"]
assert operations["refresh"] == "10s"
assert all(p.get("timeFrom") in ("30s", "1h", "6h") for p in operations["panels"] if p["type"] != "text" and
           p.get("datasource") != DASHBOARD)
targets = [t for p in operations["panels"] for t in p.get("targets", [])]
by_source = {}
for target in targets:
    by_source.setdefault(target["datasource"]["uid"], []).append(target)
logs = [t for t in by_source["loki"] if t["expr"].startswith("{")]
assert len(logs) == 1 and logs[0]["queryType"] == "range" and logs[0]["maxLines"] <= 500, "one bounded log query"
assert [t["queryType"] for t in by_source["loki"] if t not in logs] == ["instant"], "one instant query, no Loki range metric query"
assert set(by_source) == {"loki", "prometheus", "-- Dashboard --"} and len(by_source["-- Dashboard --"]) == 1
assert len(by_source["prometheus"]) <= 10, "VictoriaMetrics answers the rest, cheaply"
# In kiosk mode on a 1080p screen the map, the attribution and the rate are in view without scrolling (the page may
# scroll for the rest).
rate = panel_of("security-operations", "Blocked inbound per minute")["gridPos"]
assert px(rate["y"] + rate["h"]) <= 1040, "the rate is not in view in kiosk mode at 1080p"
assert len(operations["panels"]) <= 10 and not [p for p in operations["panels"] if p["type"] == "piechart"]
ranked = [p for p in operations["panels"] if p["type"] == "bargauge"]
assert len(ranked) == 4 and all(p["options"]["reduceOptions"]["values"] and
                                p["transformations"][-1]["options"]["sort"] == [{"field": "events", "desc": True}] for p in ranked)
# Targeted services: the name of the service usually found on the port, and the number beside it.
services = panel_of("security-operations", "Targeted services (1 h)")["fieldConfig"]["overrides"][0]
assert services["matcher"]["options"] == "dst_port"
mapped = services["properties"][0]["value"][0]["options"]
assert {p: mapped[p]["text"] for p in ("22", "23", "445", "3389")} == {
    "22": "SSH · 22", "23": "Telnet · 23", "445": "SMB · 445", "3389": "RDP · 3389"}
assert all(m["text"].endswith(" · " + port) for port, m in mapped.items())
# Every VictoriaMetrics query, exactly: what each number means rests on its window, its divisor and its function.
# The rate is the mean per minute of the last ten one-minute samples, 0 after ten quiet minutes, yesterday's "no data"
# until a day is recorded; the feed's age is that of the series the map shows (blocked inbound on the WAN), read with
# MetricsQL's tlast_over_time (the time of the last sample, not its value), a day when there is none, so it turns red.
BLOCKED_IN = 'pfsense:firewall_events:count1m{zone="wan", direction="in", action=~"block|reject"}'
expected = {
    ("Blocked inbound per minute", "A"): f"sum(sum_over_time({BLOCKED_IN}[10m])) / 10 or vector(0)",
    ("Blocked inbound per minute", "B"): f"sum(sum_over_time({BLOCKED_IN}[10m] offset 1d)) / 10",
    ("Distinct sources (1 h)", "A"): "max(last_over_time(pfsense:firewall_blocked_inbound:sources:count1h[5m]))",
    ("Source countries (1 h)", "A"):
        "sort_desc(topk(6, sum by (src_country) (sum_over_time(pfsense:firewall_blocked_inbound:country:count1m[1h]))))",
    ("Targeted services (1 h)", "A"):
        "sort_desc(topk(6, sum by (dst_port) (last_over_time(pfsense:firewall_blocked_inbound:port:count1h[3m]))))",
    ("Source networks (1 h)", "A"): "sort_desc(topk(6, sum by (src_as_org, src_asn) "
                                    "(last_over_time(pfsense:firewall_blocked_inbound:network:count1h[3m]))))",
    ("Feed health", "A"): f"time() - max(tlast_over_time({BLOCKED_IN}[1d])) or vector(86400)",
    ("Feed health", "B"): "(time() - min(alloy_geoip_database_build_timestamp_seconds)) / 86400",
    ("Feed health", "C"): "sum(sum_over_time(pfsense:firewall_parse_failed:count1m[1h])) or vector(0)",
}
actual = {(p["title"], t["refId"]): t["expr"] for p in operations["panels"] for t in p.get("targets", [])
          if t["datasource"] == VM}
assert actual == expected, {k: v for k, v in actual.items() if expected.get(k) != v}
health = panel_of("security-operations", "Feed health")
assert health["options"]["colorMode"] == "background"
assert [t["legendFormat"] for t in health["targets"]] == ["last event", "GeoIP database", "parse failures (1 h)"]
steps = {o["matcher"]["options"]: [s["value"] for s in next(x["value"] for x in o["properties"] if x["id"] == "thresholds")["steps"]]
         for o in health["fieldConfig"]["overrides"]}
assert steps == {"last event": [None, 300, 600], "GeoIP database": [None, 35, 45], "parse failures (1 h)": [None, 1, 100]}
# Three tiles side by side: `vertical` lays the stat's values out as tiles in a row, `horizontal` as full-width bars one
# above the other (seen rendered, work package #423 round 2).
assert health["options"]["orientation"] == "vertical" and len(health["targets"]) == 3
# An empty cell reads as a dash: a message in `noValue` shows in every empty cell of a table's rows (an ICMP event's
# port); an empty table says Grafana's own "No data".
for board_name, board_ in boards.items():
    for table in [p for p in board_["panels"] if p["type"] == "table"]:
        assert table["fieldConfig"]["defaults"]["noValue"] == "-", (board_name, table["title"])
# The port and network rankings are Loki's ranking over the hour (#429), read as the latest recorded value: never added
# up, and their descriptions say how they are made.
for title in ("Targeted services (1 h)", "Source networks (1 h)"):
    description = panel_of("security-operations", title)["description"]
    assert "over the hour" in description and "10 largest" in description and "lower bounds" not in description, title
assert "mean of the last ten minutes" in panel_of("security-operations", "Blocked inbound per minute")["description"]
analytics = boards["firewall-analytics"]
assert analytics["refresh"] == "1m" and analytics["time"] == {"from": "now-6h", "to": "now"}

# The default view is what was blocked coming in from the Internet, and every filter reaches every query.
variables = {v["name"]: v for v in analytics["templating"]["list"]}
assert {n: variables[n]["current"]["value"] for n in ("zone", "direction", "action", "country", "port")} == {
    "zone": "wan", "direction": "in", "action": "block|reject", "country": ".*", "port": ".*"}
for panel in analytics["panels"]:
    for target in panel.get("targets", []):
        # The filters; the hidden constants (the site's coordinates) are read by the map's code, not by a query.
        missing = [n for n, v in variables.items() if v["type"] != "constant" and "$" + n not in target["expr"]]
        assert not missing, (panel["title"], missing)

# The map (work package #540) is Security Operations' map for the filters and range: the same plugin, geometry and
# site constants, the code from Git (panels/firewall-map.js, copied by panels/build.py), the present query unchanged
# (instant, so one number per location for the whole range), and nothing else between the query and the code.
code = (ROOT / "services/observability/panels/firewall-map.js").read_text()
shape = panel_of("firewall-analytics", "Approximate source locations")
assert shape["type"] == "volkovlabs-echarts-panel" and shape["pluginVersion"] == "7.3.0", "no new plugin"
assert shape["options"]["getOption"] == code, "run services/observability/panels/build.py"
assert (shape["options"]["renderer"], shape["options"]["map"], shape["options"]["editorMode"]) == ("canvas", "none", "code")
assert "transformations" not in shape and "timeFrom" not in shape, "the dashboard's own range and no reshaping"
(target,) = shape["targets"]
assert target["expr"].startswith("topk(300, sum by (src_lat, src_lon, src_country, src_city) (count_over_time(")
assert target["expr"].endswith("[$__range])))") and target["queryType"] == "instant"
constants = {n: v for n, v in variables.items() if v["type"] == "constant"}
assert {n: (v["query"], v["hide"]) for n, v in constants.items()} == {"site_lon": ("-73.6", 2), "site_lat": ("45.5", 2)}
assert constants == {n: v for v in operations["templating"]["list"] for n in [v["name"]] if v["type"] == "constant"}, "the same site"
for word in ("roam: false", "tooltip: { show: false }", "mapUrl: '/public/homelab-geo/world-110m.geojson'",
             "mapName: 'homelab-world'", "function geoLayout(", "function worldAspect(", "function siteCoord("):
    assert word in code, word
ours = (ROOT / "services/observability/panels/security-map.js").read_text()
for name in ("geoLayout", "worldAspect", "siteCoord"):
    # the geometry's fit is the same function as the live map's (a verbatim copy is the build's contract)
    body = lambda text: re.search(r"function " + name + r"\(.*?\n}\n", text, re.S).group(0)
    assert body(code) == body(ours), name
assert re.findall(r"\bname:", code) == [] and "formatter" not in code and "innerHTML" not in code, "GHSA-fgmj-fm8m-jvvx"
for looping in ("effect:", "trailLength", "rippleEffect", "effectScatter", "setInterval", "setTimeout", "requestAnimationFrame", "loop: true"):
    assert looping not in code, looping
assert "animation: false" in code
ratio = shape["gridPos"]["w"] * 80 / px(shape["gridPos"]["h"])
assert 1.3 <= ratio <= 2.1, ratio
assert "not a live view" in shape["description"] and "approximate" in shape["description"] and "illustrative" in shape["description"]
assert "Action filter" in shape["description"], "blocked or allowed depends on the filters"


# A rate compares across ranges; both time field names.
(over,) = panel_of("firewall-analytics", "Events over time, by action")["targets"]
assert over["expr"].startswith("sum by (action) (rate(") and over["expr"].endswith(" * 60")
organize = panel_of("firewall-analytics", "Recent events")["transformations"][-1]["options"]
assert organize["renameByName"]["Time"] == organize["renameByName"]["timestamp"] == "time"
(note,) = [p for p in analytics["panels"] if p["type"] == "text" and ATTRIBUTION not in p["options"]["content"]]
assert "not a confirmed attack" in note["options"]["content"] and "approximate" in note["options"]["content"]
print("PASS: the Security dashboards select on stream labels and contract metrics only, stay bounded (Security "
      "Operations: one log and one instant query to Loki per 10 s refresh, the rest from VictoriaMetrics), every panel has room "
      "for its content, Firewall Analytics' map is Security Operations' for the filters and range, "
      "and their links and map fields resolve; the DB-IP attribution under each map is their one outside link")
