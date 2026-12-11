#!/usr/bin/env python3
"""The Security folder's dashboards (work package #402): what their queries select on, that they stay bounded, that
the map gets numbers, and that variables and links lead somewhere. Static: no Grafana or Loki, so no query is run.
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


def links(node):
    if isinstance(node, dict):
        if "url" in node:
            yield node
        for value in node.values():
            yield from links(value)
    elif isinstance(node, list):
        for value in node:
            yield from links(value)


for name, board in boards.items():
    text = (DASHBOARDS / "Security" / f"{name}.json").read_text()
    assert board["uid"] == name and text == json.dumps(board, indent=2, ensure_ascii=False) + "\n"
    assert text.count(ATTRIBUTION) == 1, (name, "the DB-IP attribution, once")
    assert not re.search(r"https?://|//[a-z0-9-]+\.[a-z]{2,}/", text.replace(CREDIT, "")), (name, "an outside URL")
    geo = panel_of(name, MAPS[name])["gridPos"]
    (credit,) = [p for p in board["panels"] if p["type"] == "text" and ATTRIBUTION in p["options"]["content"]]
    assert credit["gridPos"] == {"x": geo["x"], "y": geo["y"] + geo["h"], "w": geo["w"], "h": 1}, (name, "not under the map")
    assert credit["options"] == {"mode": "markdown", "content": CREDIT}, (name, "the attribution's exact text")
    assert "description" not in credit and credit["title"] == "", (name, "visible, not on hover")
    panels = board["panels"]
    assert len({p["id"] for p in panels}) == len(panels), (name, "panel ids")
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

# Security Operations refreshes every 5 s: no panel of it follows the picked range, so none can scan a long one.
assert all(p.get("timeFrom") in ("5m", "1h", "6h") for p in boards["security-operations"]["panels"] if p["type"] != "text")
analytics = boards["firewall-analytics"]
assert analytics["refresh"] == "1m" and analytics["time"] == {"from": "now-6h", "to": "now"}

# The default view is what was blocked coming in from the Internet, and every filter reaches every query.
variables = {v["name"]: v for v in analytics["templating"]["list"]}
assert {n: variables[n]["current"]["value"] for n in ("zone", "direction", "action", "country", "port")} == {
    "zone": "wan", "direction": "in", "action": "block|reject", "country": ".*", "port": ".*"}
for panel in analytics["panels"]:
    for target in panel.get("targets", []):
        missing = [n for n in variables if "$" + n not in target["expr"]]
        assert not missing, (panel["title"], missing)

# The map: coordinates become numbers before the layer reads them, and the basemap asks no tile server.
geomap = panel_of("firewall-analytics", "Approximate source locations")
(convert, organize) = geomap["transformations"]
assert (convert["id"], organize["id"]) == ("convertFieldType", "organize")
assert {(c["targetField"], c["destinationType"]) for c in convert["options"]["conversions"]} == {
    ("src_lat", "number"), ("src_lon", "number")}
renamed = organize["options"]["renameByName"]
(markers,) = geomap["options"]["layers"]
assert markers["location"] == {"mode": "coords", "latitude": renamed["src_lat"], "longitude": renamed["src_lon"]}
assert markers["config"]["style"]["size"]["field"] == renamed["Value #A"]
(target,) = geomap["targets"]
assert target["expr"].startswith("topk(300, sum by (src_lat, src_lon, ") and target["queryType"] == "instant"
assert geomap["options"]["basemap"]["type"] == "geojson"

# The port link carries the window its number was counted over; a rate compares across ranges; both time field names.
assert panel_of("security-operations", "Most targeted destination port (1 h)")["fieldConfig"]["defaults"]["links"][0][
    "url"].endswith("&from=now-1h&to=now")
(over,) = panel_of("firewall-analytics", "Events over time, by action")["targets"]
assert over["expr"].startswith("sum by (action) (rate(") and over["expr"].endswith(" * 60")
organize = panel_of("firewall-analytics", "Recent events")["transformations"][-1]["options"]
assert organize["renameByName"]["Time"] == organize["renameByName"]["timestamp"] == "time"
(note,) = [p for p in analytics["panels"] if p["type"] == "text" and ATTRIBUTION not in p["options"]["content"]]
assert "not a confirmed attack" in note["options"]["content"] and "approximate" in note["options"]["content"]
print("PASS: the Security dashboards select on stream labels only, stay bounded, and their links and map fields resolve; "
      "the DB-IP attribution under each map is their one outside link")
