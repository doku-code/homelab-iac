#!/usr/bin/env python3
"""The rack display (work package #467), offline: five dashboards for a 2560 x 720 screen, the playlist Git owns and the
kiosk's identity. No Grafana is reached.

  * every series a Rack Display query uses is one the other dashboards, the recording rules or the alert rules already use
    (nothing invented; what no series gives is listed in the guide as unavailable, never drawn empty);
  * the grid fits one screen: two rows of panels, at most 18 grid rows, the same heights on all five, refresh >= 30 s;
  * the playlist file: five items, 30 s, stable uid, every item an existing Rack Display dashboard uid, in the folder;
  * the identity: the service account is created as Viewer and put back to Viewer, never Editor or Admin; the token goes
    to Phase on standard input under no_log; no anonymous access and no security setting of grafana.ini touched.
"""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
DASHBOARDS = OBS / "dashboards"
ROLE = ROOT / "ansible/roles/observability"
PAGES = ["rack-infrastructure", "rack-kubernetes", "rack-network", "rack-storage", "rack-security"]
TITLES = ["Infrastructure Overview", "Kubernetes and Applications", "Network", "Storage and Power", "Security and Operations"]
MAX_ROWS = 18
KEYWORDS = {
    "by", "on", "without", "ignoring", "group_left", "group_right", "bool", "and", "or", "unless", "offset", "vector", "time",
    "sum", "avg", "min", "max", "count", "topk", "bottomk", "rate", "increase", "irate", "sort", "sort_desc", "sort_asc",
    "label_replace", "last_over_time", "sum_over_time", "avg_over_time", "max_over_time", "min_over_time", "tlast_over_time",
    "count_over_time", "histogram_quantile", "abs", "round", "clamp_min", "clamp_max", "delta", "deriv", "quantile", "stddev",
    "absent", "ceil", "floor", "scalar", "present_over_time", "changes", "resets", "label_join",
}


def strip(expr):
    """The metric names of a query: strings, selectors' matchers, by/on label lists and numbers removed."""
    expr = re.sub(r'"(?:[^"\\]|\\.)*"', '""', expr)
    expr = re.sub(r"\{[^}]*\}", "", expr)
    expr = re.sub(r"\b(?:by|on|without|ignoring|group_left|group_right)\s*\([^)]*\)", " ", expr)
    expr = re.sub(r"\[[^\]]*\]", "", expr)
    return {t for t in re.findall(r"[A-Za-z_:][A-Za-z0-9_:]*", expr) if t not in KEYWORDS}


def board(uid):
    return json.loads(next(DASHBOARDS.glob(f"*/{uid}.json")).read_text())


def rack_boards():
    return {uid: board(uid) for uid in PAGES}


def known_series():
    """Every metric name used by a dashboard outside the Rack Display folder, a recording rule, an alert rule or the
    firewall metrics' declarations."""
    known = set()
    for path in DASHBOARDS.glob("*/*.json"):
        if path.parent.name == "Rack Display":
            continue
        for panel in json.loads(path.read_text())["panels"]:
            for target in panel.get("targets", []):
                known |= strip(target.get("expr", ""))
    for name in ("alerts.yml", "firewall-metrics.yml", "log-alerts.yml"):
        for group in yaml.safe_load((OBS / name).read_text()).get("groups", []):
            for rule in group.get("rules", []):
                known |= strip(rule.get("expr", ""))
                if "record" in rule:
                    known.add(rule["record"])
    return known


def queries_use_known_series():
    known = known_series()
    unknown = {}
    for uid, data in rack_boards().items():
        for panel in data["panels"]:
            assert panel.get("targets"), (uid, panel["title"], "no empty panel")
            for target in panel["targets"]:
                missing = {t for t in strip(target["expr"]) if t not in known}
                if missing:
                    unknown[(uid, panel["title"])] = sorted(missing)
    assert not unknown, unknown
    print("PASS: every series of the five pages is one another dashboard, a recording rule or an alert rule already uses")


def grid_fits_the_screen():
    assert [data["title"] for data in rack_boards().values()] == TITLES
    heights = set()
    for uid, data in rack_boards().items():
        rows = {}
        for panel in data["panels"]:
            pos = panel["gridPos"]
            rows.setdefault(pos["y"], []).append(pos)
        assert len(rows) <= 2, (uid, "one or two rows of panels")
        for y, row in rows.items():
            row.sort(key=lambda pos: pos["x"])
            assert sum(pos["w"] for pos in row) == 24 and len({pos["h"] for pos in row}) == 1, (uid, y, "a row fills 24 columns")
            assert row[0]["x"] == 0 and all(a["x"] + a["w"] == b["x"] for a, b in zip(row, row[1:])), (uid, y, "no gap, no overlap")
        bottom = max(pos["y"] + pos["h"] for row in rows.values() for pos in row)
        assert bottom <= MAX_ROWS, (uid, bottom, "more than 18 grid rows scrolls")
        assert sorted(rows) == [0, min(pos["h"] for pos in rows[0])], (uid, "the second row starts under the first")
        heights.add(tuple(sorted((y, row[0]["h"]) for y, row in rows.items())))
        refresh = data["refresh"]
        assert re.fullmatch(r"\d+[ms]", refresh), refresh
        seconds = int(refresh[:-1]) * (60 if refresh.endswith("m") else 1)
        assert seconds >= 30, (uid, "no refresh faster than 30 s")
        assert data["timepicker"] == {"hidden": True} and data["editable"] is False and data["tags"] == ["rack-display"]
        assert len({panel["id"] for panel in data["panels"]}) == len(data["panels"])
        # colour only for state: every stat tile colours by threshold steps, nothing a saturated blue
        for panel in data["panels"]:
            text = json.dumps(panel).lower()
            assert not re.search(r'"(?:blue|dark-blue|light-blue|semi-dark-blue|super-light-blue|purple)"', text), (uid, panel["title"])
            if panel["type"] == "stat":
                assert panel["fieldConfig"]["defaults"]["color"] == {"mode": "thresholds"}, (uid, panel["title"])
    assert len(heights) == 1, heights  # the same heights on all five pages
    print(f"PASS: five pages, two rows each, {MAX_ROWS} grid rows at most, the same heights, refresh no faster than 30 s, no blue")


def the_playlist():
    playlist = yaml.safe_load((OBS / "rack-display-playlist.yml").read_text())
    assert playlist["uid"] == "rack-display" and playlist["title"] == "DokuLab — Rack Display" and playlist["interval"] == "30s"
    assert [item["value"] for item in playlist["items"]] == PAGES and {item["type"] for item in playlist["items"]} == {"dashboard_by_uid"}
    assert set(playlist) == {"uid", "title", "interval", "items"} and all(set(item) == {"type", "value"} for item in playlist["items"])
    for uid in PAGES:
        assert [p.parent.name for p in DASHBOARDS.glob(f"*/{uid}.json")] == ["Rack Display"], uid
    assert sorted(p.stem for p in (DASHBOARDS / "Rack Display").glob("*.json")) == sorted(PAGES)
    # the role reconciles it through the resource API, with the uid as the object's name, by PUT with the resourceVersion
    text = (ROLE / "tasks/rack-display.yml").read_text()
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["observability_playlist_url"].endswith("/apis/playlist.grafana.app/v1/namespaces/default/playlists")
    assert defaults["observability_playlist_object"]["apiVersion"] == "playlist.grafana.app/v1"
    assert "resourceVersion" in text and "status_code: [200, 404]" in text and "/api/playlists" not in text
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in main]
    assert names[-1].startswith("Reconcile the rack display") and names.index("Wait until the five services answer") < len(names) - 1
    print("PASS: the playlist file has the stable uid, 30 s, five items naming the Rack Display uids; reconciled by the resource API after Grafana answers")


def the_identity():
    tasks = yaml.safe_load((ROLE / "tasks/rack-display.yml").read_text())
    text = (ROLE / "tasks/rack-display.yml").read_text()
    roles = set(re.findall(r"role:\s*(\w+)", text))
    assert roles == {"Viewer"}, roles  # created and put back as Viewer; never Editor, Admin or None
    assert not re.search(r"Editor|Admin\b(?!\))", re.sub(r"observability_grafana_admin_\w+", "", text).replace("administrator", "")), "no role above Viewer"
    leaves = [step for task in tasks for step in (task.get("block", []) + task.get("rescue", []) or [task])]
    for step in leaves:
        uses = json.dumps(step)
        if any(word in uses for word in ("Bearer", "GRAFANA_KIOSK_TOKEN", "url_password", ".json.key")):
            assert step.get("no_log") is True, step.get("name")
    by_name = {step["name"]: step for step in leaves + tasks if "name" in step}
    write = by_name["Write the token to Phase, on standard input"]
    argv = write["ansible.builtin.command"]["argv"]
    assert argv[-2:] == ["set", "/kiosk"] and "GRAFANA_KIOSK_TOKEN" in write["ansible.builtin.command"]["stdin"] and write["no_log"] is True
    assert "kiosk_new.json.key" not in " ".join(argv) and write["delegate_to"] == "localhost"
    read = by_name["Read the kiosk's token from Phase, if there is one"]
    assert read["no_log"] is True and "/kiosk" in read["ansible.builtin.command"]["argv"]
    assert by_name["Replace the kiosk's token"]["when"] == "not observability_kiosk_token_ok and not ansible_check_mode"
    # no anonymous access, none of grafana.ini's security settings touched, no plugin, no Homepage card
    ini = (ROLE / "templates/grafana.ini.j2").read_text()
    assert not re.search(r"auth\.anonymous|enable_anonymous|anonymous", ini, re.I) or re.search(r"enabled\s*=\s*false", ini)
    assert "allow_loading_unsigned_plugins" not in ini and "disable_sanitize_html" not in ini
    assert "serviceaccounts" not in ini.lower()
    homepage = ROOT / "services/homepage"
    if homepage.exists():
        assert "rack-display" not in "".join(p.read_text() for p in homepage.rglob("*") if p.is_file() and p.suffix in {".yaml", ".yml"})
    print("PASS: the kiosk's account is created and restored as Viewer only; its token goes to Phase /kiosk on standard input under no_log; "
          "no anonymous access, no security setting, no card")


def the_store_paths():
    makefile = (ROOT / "Makefile").read_text()
    assert "/authentik /kiosk -- make observability-configure" in makefile, "the documented run line holds the /kiosk store path"
    print("PASS: make observability-configure holds the /kiosk store path")


if __name__ == "__main__":
    queries_use_known_series()
    grid_fits_the_screen()
    the_playlist()
    the_identity()
    the_store_paths()
