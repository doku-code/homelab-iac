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
import copy
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
DASHBOARDS = OBS / "dashboards"
ROLE = ROOT / "ansible/roles/observability"
PAGES = ["rack-infrastructure", "rack-kubernetes", "rack-network", "rack-storage", "rack-security"]
TITLES = ["Infrastructure Overview", "Kubernetes and Applications", "Network", "Storage and Power", "Security and Operations"]
MAP_PAGE = "rack-threat-map"  # hand-made: the live map of Security Operations, its code copied by panels/build.py
MAX_ROWS = 18
KEYWORDS = {
    "by", "on", "without", "ignoring", "group_left", "group_right", "bool", "and", "or", "unless", "offset", "vector", "time",
    "sum", "avg", "min", "max", "count", "topk", "bottomk", "rate", "increase", "irate", "sort", "sort_desc", "sort_asc",
    "label_replace", "last_over_time", "sum_over_time", "avg_over_time", "max_over_time", "min_over_time", "tlast_over_time",
    "count_over_time", "topk_avg", "topk_max", "histogram_quantile", "abs", "round", "clamp_min", "clamp_max", "delta", "deriv", "quantile", "stddev",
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
    # what the switch is asked for (snmp.yml) and the VM keeps (the Alloy allow-list), whichever page uses it
    for module in yaml.safe_load((OBS / "snmp.yml").read_text())["modules"].values():
        known |= {metric["name"] for metric in module.get("metrics", [])}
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


def readable_as_rendered():
    """What the lead's rendering found (round 2): lines told apart, no data never green, whole numbers, volume claims only,
    one rule for the bars, the services named as on Security Operations."""
    ops = json.loads(next(DASHBOARDS.glob("Security/security-operations.json")).read_text())
    ops_ports = next(p for p in ops["panels"] if p["title"] == "Targeted services (1 h)")["fieldConfig"]["overrides"]
    for uid, data in rack_boards().items():
        for panel in data["panels"]:
            where = (uid, panel["title"])
            defaults = panel["fieldConfig"]["defaults"]
            if panel["type"] == "timeseries":
                assert panel["options"]["legend"]["showLegend"] is True, where
                tones = [o["properties"][0]["value"]["fixedColor"] for o in panel["fieldConfig"]["overrides"]]
                assert len(tones) == len(panel["targets"]) == len(set(tones)) <= 5, (where, "one distinct tone per line, five at most")
                assert all(t.startswith("#") for t in tones) and all(t["legendFormat"] for t in panel["targets"]), where
                assert not any("integrations/blackbox" in t["legendFormat"] for t in panel["targets"]), where
            if panel["type"] == "bargauge":
                steps = defaults["thresholds"]["steps"]
                assert steps[0]["color"] == "#8a929b" and all(step["color"] != "green" for step in steps), (where, "neutral until a threshold")
            if panel["type"] == "stat":
                expr = panel["targets"][0]["expr"]
                none_yet = [m for m in defaults["mappings"] if m["type"] == "range" and m["options"]["result"]["text"] == "none yet"]
                if "vector(0)" not in expr and panel["title"] != "Guests silent":
                    # a result that can be empty becomes -1, read "none yet" in grey: never a green dash or zero
                    assert expr.endswith(" or vector(-1)") and len(none_yet) == 1, where
                    assert defaults["thresholds"]["steps"][0]["color"] == "#8a929b" and defaults["thresholds"]["steps"][1]["value"] == 0, where
                assert defaults.get("decimals", 0) == 0, (where, "whole numbers; times keep Grafana's own precision")
    # no volume claims on this page: they hold 88 MB each of a 316 GB share; storage-01's exported filesystems instead
    storage = " ".join(t["expr"] for p in board("rack-storage")["panels"] for t in p["targets"])
    assert "kubelet_volume_stats" not in storage and 'instance="storage-01"' in storage
    # the backup tile on Security and Operations says "none yet" with no backup, never a green zero
    security = {p["title"]: p for p in board("rack-security")["panels"]}
    assert "Guests not verified" not in security and security["Oldest backup"]["targets"][0]["expr"].endswith("or vector(-1)")
    # processor by namespace: bounded by the cluster's cores and without the pod-level duplicates
    cpu = " ".join(t["expr"] for p in board("rack-kubernetes")["panels"] if p["title"] == "Processor by namespace" for t in p["targets"])
    assert "clamp_max" in cpu and 'container!=""' in cpu and "kube_node_status_allocatable" in cpu
    # the names a person reads
    trip = {t["legendFormat"] for p in board("rack-network")["panels"] if p["title"] == "Round trip" for t in p["targets"]}
    assert trip == {"pfSense", "Cloudflare", "Quad9"}, trip
    ports = next(p for p in board("rack-security")["panels"] if p["title"] == "Targeted services, 1 h")
    assert ports["fieldConfig"]["overrides"] == ops_ports and "Telnet · 23" in json.dumps(ports, ensure_ascii=False)
    print("PASS: lines told apart by tone and legend, no data reads 'none yet' in grey, whole numbers, volume claims only, one bar rule, services named as on Security Operations")


def round_three():
    """What the renderings of rounds 3 and 4 found: one machine per line, one value per tile, switch ports by their real
    speed, the shared storage that fills up, the axes following the data."""
    for uid, data in rack_boards().items():
        for panel in data["panels"]:
            where = (uid, panel["title"])
            if panel["type"] == "stat" and panel["targets"][0]["expr"].endswith("or vector(-1)"):
                # the fallback replaces an absent result: the left side is one label-less value, never a series beside it
                assert panel["targets"][0]["expr"].startswith("max("), where
            if panel["type"] == "timeseries" and any("topk_avg" in t["expr"] for t in panel["targets"]):
                exprs = [t["expr"] for t in panel["targets"]]
                # five ranks chosen once for the whole range: the first n, minus the first n-1, never a per-step rank
                assert len(exprs) == 5 and exprs[0].startswith("topk_avg(1, "), where
                assert all(f"topk_avg({n}, " in e and f"topk_avg({n - 1}, " in e for n, e in enumerate(exprs, 1) if n > 1), where
                assert not any("avg_over_time" in e or ") and on(" in e for e in exprs), (where, "no per-step ranking")
    temperature = {t["expr"] for p in board("rack-infrastructure")["panels"] if p["title"] == "Processor temperature" for t in p["targets"]}
    assert all("max by (instance) (" in e for e in temperature), "one series per host before ranking"
    network = {p["title"]: p for p in board("rack-network")["panels"]}
    for title in ("Busiest switch port", "Busiest switch ports"):
        expr = network[title]["targets"][0]["expr"]
        # Mbit/s ports (10000 for 10 Gbit/s, read live) are multiplied; bit/s ports kept; no link left out; the ceiling left out
        assert "> 1000000) < 4294967295" in expr and "1000000 * ((ifSpeed" in expr and "<= 1000000" in expr and "> 0)" in expr, title
        assert "Mbit/s" in network[title]["description"] and "4294967295" not in network[title]["description"], title
    trip = network["Round trip"]
    assert trip["fieldConfig"]["defaults"]["unit"] == "ms" and "decimals" not in trip["fieldConfig"]["defaults"]
    assert "max" not in trip["fieldConfig"]["defaults"] and "min" not in trip["fieldConfig"]["defaults"], "the axis follows the data"
    cpu = next(p for p in board("rack-kubernetes")["panels"] if p["title"] == "Processor by namespace")
    assert cpu["fieldConfig"]["defaults"]["unit"] == "suffix: cores" and "decimals" not in cpu["fieldConfig"]["defaults"], "axis decimals automatic"
    shared = {p["title"]: p for p in board("rack-storage")["panels"]}
    for title in ("Shared storage",):
        expr = shared[title]["targets"][0]["expr"]
        assert "node_filesystem_avail_bytes" in expr and "node_filesystem_size_bytes" in expr and 'mountpoint=~"/srv.*"' in expr, title
        assert "tmpfs|overlay" in expr, title
    assert shared["Shared storage"]["type"] in ("stat", "bargauge")
    print("PASS: ranks chosen once per range, one value per tile, switch ports by their real speed, shared storage from storage-01's filesystems, round trip in ms, cores axis automatic")


def the_map_page():
    """The sixth page (work package #540): Security Operations' live map, wide, with compact panels, on one screen."""
    data = board(MAP_PAGE)
    code = (OBS / "panels/security-map.js").read_text()
    config = {k: int(v) for k, v in re.findall(r"^  (\w+): (\d+),", code, re.M)}
    assert data["title"] == "Security Map" and len(data["title"]) <= 20 and data["tags"] == ["rack-display"]
    # the refresh is the live map's: the replay delay is one refresh interval (tests/security-map.py)
    assert data["refresh"] == f"{config['refreshMs'] // 1000}s" == "10s"
    assert data["timepicker"] == {"hidden": True} and data["editable"] is False and data["time"] == {"from": "now-1h", "to": "now"}
    panels = data["panels"]
    assert len({p["id"] for p in panels}) == len(panels) and 2 <= len(panels) <= 4, "the map and at most three compact panels"
    (live,) = [p for p in panels if p["type"] == "volkovlabs-echarts-panel"]
    assert live["options"]["getOption"] == code, "run services/observability/panels/build.py"
    assert live["gridPos"] == {"h": 18, "w": 16, "x": 0, "y": 0}, "the map is the main panel, wide"
    # nothing scrolls at 2560 x 720: the 18 grid rows of the other pages, no panel beyond them, none over another
    cells = [(x, y) for p in panels for g in [p["gridPos"]] for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])]
    assert len(set(cells)) == len(cells) and max(y for _, y in cells) < MAX_ROWS and max(x for x, _ in cells) < 24
    # the compact panels are queries the Security dashboards or the rack's security page already use
    ops = json.loads((DASHBOARDS / "Security/security-operations.json").read_text())
    known = {t["expr"] for p in ops["panels"] + board("rack-security")["panels"] for t in p.get("targets", []) if "expr" in t}
    for panel in panels:
        if panel is not live:
            assert panel["type"] in ("stat", "bargauge") and panel["gridPos"]["x"] == 16, panel["title"]
            assert panel["targets"][0]["expr"] in known, panel["title"]
    # the constants the map reads for the site, and its one query, are Security Operations'
    assert {v["name"]: v["query"] for v in data["templating"]["list"]} == {"site_lon": "-73.6", "site_lat": "45.5"}
    assert live["targets"] == next(p for p in ops["panels"] if p["type"] == "volkovlabs-echarts-panel")["targets"]
    assert live["timeFrom"] == "30s" and live["pluginVersion"] == "7.3.0"
    print("PASS: the Security Map page is Security Operations' live map (its code from Git, its query, its 10 s refresh) beside "
          "compact panels, in 18 grid rows")


def the_playlist():
    playlist = yaml.safe_load((OBS / "rack-display-playlist.yml").read_text())
    assert playlist["uid"] == "rack-display" and playlist["title"] == "DokuLab — Rack Display" and playlist["interval"] == "30s"
    assert [item["value"] for item in playlist["items"]] == PAGES + [MAP_PAGE] and {item["type"] for item in playlist["items"]} == {"dashboard_by_uid"}
    assert set(playlist) == {"uid", "title", "interval", "items"} and all(set(item) == {"type", "value"} for item in playlist["items"])
    for uid in PAGES + [MAP_PAGE]:
        assert [p.parent.name for p in DASHBOARDS.glob(f"*/{uid}.json")] == ["Rack Display"], uid
    assert sorted(p.stem for p in (DASHBOARDS / "Rack Display").glob("*.json")) == sorted(PAGES + [MAP_PAGE])
    # the role reconciles it through the resource API, with the uid as the object's name, by PUT with the resourceVersion
    text = (ROLE / "tasks/rack-display.yml").read_text()
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["observability_playlist_url"].endswith("/apis/playlist.grafana.app/v1/namespaces/default/playlists")
    assert defaults["observability_playlist_object"]["apiVersion"] == "playlist.grafana.app/v1"
    assert "resourceVersion" in text and "status_code: [200, 404]" in text and "/api/playlists" not in text
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in main]
    assert names[-1].startswith("Reconcile the rack display") and names.index("Wait until the services answer, three of them through the gate") < len(names) - 1
    print("PASS: the playlist file has the stable uid, 30 s, six items naming the Rack Display uids; reconciled by the resource API after Grafana answers")


def playlist_in_sync():
    """The role's own comparison task, run on fixtures: the object read back as Grafana answers it (what the file
    says, as written) is in sync and makes no write; a changed title, interval, item or order, or a missing one, is not."""
    file = yaml.safe_load((OBS / "rack-display-playlist.yml").read_text())
    read_back = {"status": 200, "json": {"metadata": {"name": "rack-display", "resourceVersion": "7"},
                                         "spec": {"title": file["title"], "interval": file["interval"], "items": copy.deepcopy(file["items"])}}}
    cases = {"as written": (read_back, True)}
    for name, change in {"title": lambda o: o["json"]["spec"].update(title="x"), "interval": lambda o: o["json"]["spec"].update(interval="1m"),
                         "an item": lambda o: o["json"]["spec"]["items"][0].update(value="other"),
                         "the order": lambda o: o["json"]["spec"]["items"].reverse(),
                         "an item less": lambda o: o["json"]["spec"]["items"].pop(),
                         "its type": lambda o: o["json"]["spec"]["items"][0].update(type="dashboard_by_tag")}.items():
        changed = copy.deepcopy(read_back)
        change(changed)
        cases[name] = (changed, False)
    cases["missing"] = ({"status": 404, "json": {}}, False)
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/rack-display.yml").read_text())}
    compare = tasks["Compare the playlist with Git's"]
    plays = []
    for name, (now, expected) in cases.items():
        plays.append({"name": name, "hosts": "localhost", "gather_facts": False,
                      "vars": {"observability_rack_playlist": file, "observability_playlist_now": now},
                      "tasks": [copy.deepcopy(compare), {"ansible.builtin.assert": {"that": ["observability_playlist_in_sync | bool == " + str(expected)],
                                                                                  "fail_msg": f"{name}: expected in sync = {expected}"}}]})
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "play.yml"
        path.write_text(yaml.safe_dump(plays))
        ran = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local", str(path)],
                             capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
    assert ran.returncode == 0, ran.stdout + ran.stderr
    # a run that finds it in sync writes nothing: both writes wait on the comparison
    assert "when: observability_playlist_now.status == 404" in (ROLE / "tasks/rack-display.yml").read_text()
    assert tasks["Put the rack display's playlist back to Git's"]["when"] == "observability_playlist_now.status == 200 and not observability_playlist_in_sync"
    print("PASS: the playlist read back as written is in sync (no write); a changed title, interval, item, order or type, or a missing one is not")


def the_identity():
    tasks = yaml.safe_load((ROLE / "tasks/rack-display.yml").read_text())
    text = (ROLE / "tasks/rack-display.yml").read_text()
    roles = set(re.findall(r"role:\s*(\w+)", text))
    assert roles == {"Viewer"}, roles  # created and put back as Viewer; never Editor, Admin or None
    assert not re.search(r"Editor|Admin\b(?!\))", re.sub(r"observability_grafana_admin_\w+", "", text).replace("administrator", "")), "no role above Viewer"
    # every task, nested blocks and rescues included, with the conditions it sits under
    def walk(items, conditions=()):
        for step in items:
            here = conditions + ((step["when"],) if "when" in step else ())
            yield step, here
            if "block" in step:
                yield from walk(step["block"] + step.get("rescue", []), here)

    flat = list(walk(tasks))
    leaves = [step for step, _ in flat if "block" not in step]
    for step in leaves:
        uses = json.dumps(step)
        if any(word in uses for word in ("Bearer", "GRAFANA_KIOSK_TOKEN", "url_password", ".json.key")):
            assert step.get("no_log") is True, step.get("name")
    by_name = {step["name"]: step for step, _ in flat if "name" in step}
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
    # the identity is its own approved step: every identity task sits under the approval variable (default off), the playlist
    # tasks and the Git read under none of it
    identity = ["Look for the kiosk's service account", "Create the kiosk's service account, a Viewer and nothing above",
                "Name the kiosk's service account", "Put the kiosk's service account back to an enabled Viewer",
                "Read the kiosk's token from Phase, if there is one", "Ask Grafana whether the stored token is the account's",
                "Decide whether the token must be made again", "Replace the kiosk's token", "List the kiosk's tokens",
                "Delete them, none is known to anyone", "Make the kiosk's token", "Write the token to Phase, on standard input",
                "Delete the token that could not be stored", "Stop, the kiosk's token is not in Phase"]
    conditions = {step.get("name"): here for step, here in flat}
    nested = {t["name"] for t in next(t for t in tasks if t.get("name") == "The kiosk's identity, when approved")["block"]}
    for name in identity:
        assert name in conditions, name
        assert "observability_rack_display_identity | bool" in conditions[name], (name, "runs only when the identity is approved")
    assert set(identity) >= {n for n in nested if n in identity} and "Replace the kiosk's token" in nested
    for name, here in conditions.items():
        if name not in identity and name != "The kiosk's identity, when approved":
            assert not any("observability_rack_display_identity" in c for c in here), (name, "the playlist needs no identity")
    assert any(name.startswith(("Create the rack display's playlist", "Put the rack display's playlist")) for name in conditions)
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["observability_rack_display_identity"] is False, "default off"
    # the Make variable sets it only with yes
    makefile = (ROOT / "Makefile").read_text()
    assert "RACK_DISPLAY_IDENTITY_ARGS = $(if $(filter yes,$(RACK_DISPLAY_IDENTITY_APPROVED)),-e observability_rack_display_identity=true)" in makefile
    assert "$(RACK_DISPLAY_IDENTITY_ARGS) $(OBSERVABILITY_ANSIBLE_ARGS)" in makefile
    for value, expected in (("yes", "-e observability_rack_display_identity=true"), ("", ""), ("no", ""), ("true", "")):
        shown = subprocess.run(["make", "-s", "-f", "-", "show"], input=f"RACK_DISPLAY_IDENTITY_APPROVED={value}\n"
                               "RACK_DISPLAY_IDENTITY_ARGS = $(if $(filter yes,$(RACK_DISPLAY_IDENTITY_APPROVED)),-e observability_rack_display_identity=true)\n"
                               "show:\n\t@echo \"[$(RACK_DISPLAY_IDENTITY_ARGS)]\"\n", capture_output=True, text=True)
        assert shown.stdout.strip() == f"[{expected}]", (value, shown.stdout, shown.stderr)
    print("PASS: the kiosk's account is created and restored as Viewer only; its token goes to Phase /kiosk on standard input under no_log; "
          "no anonymous access, no security setting, no card; "
          "the identity runs only with the approval variable (default off), the playlist without it")


def the_store_paths():
    makefile = (ROOT / "Makefile").read_text()
    assert "/authentik /kiosk -- make observability-configure" in makefile, "the documented run line holds the /kiosk store path"
    print("PASS: make observability-configure holds the /kiosk store path")


if __name__ == "__main__":
    queries_use_known_series()
    grid_fits_the_screen()
    readable_as_rendered()
    round_three()
    the_map_page()
    the_playlist()
    playlist_in_sync()
    the_identity()
    the_store_paths()
