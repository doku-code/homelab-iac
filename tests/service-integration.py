#!/usr/bin/env python3
"""Service integration contract (TASK-062, AGENTS.md "Service integration contract"): every routed name has its
Homepage card, every card has a status line, and every headless service has its operational card.

Routed names: the Host(`...`) rules of the Traefik routes in services/** (IngressRoutes in Git), the routes a Helm
chart renders from its values (CHART_ROUTES, checked against the values), and the edge routes of
ansible/vars/edge.yml. Every name DNS sends to the cluster must be one of them, so a route this test does not see
fails it instead of slipping through. Offline: standard library and PyYAML; no cluster, no network.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
HOMEPAGE = ROOT / "services/homepage"
DOMAIN = ".doku-lab.net"
CLUSTER = "192.168.0.45"

# Routes rendered by a Helm chart from its values, not written as an IngressRoute in Git: name -> (values file,
# key path). The test reads the value, so a renamed host fails here instead of going unnoticed.
CHART_ROUTES = {
    "plane.doku-lab.net": ("services/plane/values.yaml", ("ingress", "appHost")),
    "headlamp.doku-lab.net": ("services/headlamp/values.yaml", ("ingress", "hosts", 0, "host")),
}

# Routed names without a card, one reason each. Keep it short: a name with people behind it gets a card.
EXEMPT = {
    "home.doku-lab.net": "the dashboard itself",
    "homepage.doku-lab.net": "old name of the dashboard, redirects to home.doku-lab.net",
    "metrics.doku-lab.net": "write endpoint of the agents (/api/v1/write), nothing to open",
    "logs.doku-lab.net": "write endpoint of the agents (/loki/api/v1/push), nothing to open",
    "plex.doku-lab.net": "card removed by the operator (c72c8fb); Jellyfin is the media card, Plex stays a widget source",
    "dropper.doku-lab.net": "the operator's own service on a Windows VM, not running (ansible/vars/edge.yml)",
    "plane.doku-lab.net": "retired from the dashboard by the operator (2026-12-08): OpenProject is the engineering management "
                          "platform; the route stays only for the migration and goes with Plane's decommissioning (TASK-126)",
    "s3.doku-lab.net": "Garage's S3 API: a machine endpoint with no page; the Garage card opens the guide until its "
                       "administration interface and the object browser are routed (TASK-101)",
}

# Services without a route of their own (no interface): their card links to an existing page and its status line
# comes from the workload. Directory under services/ -> card id.
HEADLESS = {
    "renovate": "renovate-service",
}

# Cards whose state is a widget of their own rather than a line of HEALTH_CARDS (custom.js).
WIDGET_CARDS = {"k3s-service", "postgres-service", "remote-desktop-service"}

HOST = re.compile(r"Host\(`([^`]+)`\)")
SUBSTITUTED = re.compile(r"\{\{HOMEPAGE_(VAR|FILE)_[A-Z0-9_]+\}\}")


def dig(data, path):
    for part in path:
        data = data[part]
    return data


def routed_hosts():
    """Routed name -> where it is routed."""
    hosts = {}
    for path in sorted((ROOT / "services").rglob("*.y*ml")):
        if path.is_relative_to(HOMEPAGE / "config"):
            continue
        for host in HOST.findall(path.read_text()):
            hosts.setdefault(host, str(path.relative_to(ROOT)))
    for host, (values, key) in CHART_ROUTES.items():
        found = dig(yaml.safe_load((ROOT / values).read_text()), key)
        assert found == host, f"{values}: {'.'.join(map(str, key))} is {found!r}, CHART_ROUTES says {host}"
        hosts.setdefault(host, values)
    for site in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]:
        hosts.setdefault(site["name"] + DOMAIN, "ansible/vars/edge.yml")
    return hosts


def cards():
    """Card id -> card (with its name and group), from services.yaml; a card without id is keyed by its name."""
    groups = yaml.safe_load((HOMEPAGE / "config/services.yaml").read_text())
    return {card[name].get("id") or f"<no id: {name}>": dict(card[name], name=name, group=group_name)
            for group in groups for group_name, entries in group.items() for card in entries for name in card}


def service_dirs():
    """Directory under services/ -> (holds a CronJob, holds a Host rule or a chart's route of CHART_ROUTES)."""
    found = {}
    chart_routed = {Path(values).parts[1] for values, _ in CHART_ROUTES.values()}
    for directory in sorted(p for p in (ROOT / "services").iterdir() if p.is_dir()):
        text = "".join(p.read_text(errors="replace") for p in directory.rglob("*.y*ml"))
        found[directory.name] = (re.search(r"^kind: CronJob\b", text, re.M) is not None,
                                 "Host(" in text or directory.name in chart_routed)
    return found


def card_tables():
    script = (HOMEPAGE / "config/custom.js").read_text()

    def table(name):
        return dict(re.findall(r'"([\w-]+)": "(\w+)"', re.search(rf"var {name} = \{{(.*?)\}};", script, re.S).group(1)))

    return table("HEALTH_CARDS"), table("NODE_CARDS")


def check(hosts, entries, health, nodes, sources, dns, dirs):
    """The contract on collected data; returns the failures (none when it holds)."""
    failures = []
    linked = {urlsplit(card["href"]).hostname for card in entries.values()} - {None}
    for host, source in sorted(hosts.items()):
        if host in EXEMPT:
            if host in linked:
                failures.append(f"{host}: has a card now, remove its exemption")
        elif host not in linked:
            failures.append(f"{host} ({source}): routed but no Homepage card links to it; add one or exempt it with a reason")
    for host in sorted(set(EXEMPT) - set(hosts)):
        failures.append(f"{host}: exempted but no longer routed, remove the exemption")
    for host, answer in sorted(dns.items()):
        if answer == CLUSTER and host not in hosts:
            failures.append(f"{host}: DNS sends it to the cluster but no route of services/** or CHART_ROUTES serves it")
    for directory, (cronjob, routed) in sorted(dirs.items()):
        if cronjob and not routed and directory not in HEADLESS:
            failures.append(f"services/{directory}: a CronJob and no route, but not in HEADLESS; give it an operational card")
    for directory, card_id in sorted(HEADLESS.items()):
        if directory not in dirs:
            failures.append(f"services/{directory}: listed as headless but the directory is gone")
        if card_id not in entries:
            failures.append(f"services/{directory}: headless service without its operational card {card_id}")
    for card_id, card in sorted(entries.items()):
        if not card.get("id"):
            failures.append(f"{card['name']} ({card['group']}): card without id; custom.js and this test find cards by id")
            continue
        for field in ("icon", "href", "description"):
            if not card.get(field):
                failures.append(f"{card_id}: no {field}")
        if card_id not in health and card_id not in nodes and card_id not in WIDGET_CARDS and card["group"] != "Remote desktop":
            failures.append(f"{card_id}: no status line (HEALTH_CARDS in custom.js) and no widget of its own")
        # Homepage's own widget (TASK-127) shows figures when its API answers: it never replaces the status line, and its
        # credential is a variable Homepage substitutes on its server, never a value in Git.
        widget = card.get("widget") or {}
        if widget and card_id not in health and card_id not in nodes:
            failures.append(f"{card_id}: Homepage's {widget.get('type')} widget but no status line; its figures are not the service's health")
        for key in ("password", "key", "token"):
            if key in widget and not SUBSTITUTED.fullmatch(str(widget[key])):
                failures.append(f"{card_id}: the widget's {key} is not a {{{{HOMEPAGE_VAR_…}}}} or {{{{HOMEPAGE_FILE_…}}}} variable")
    for card_id, key in sorted(health.items()):
        if key not in sources["services"]:
            failures.append(f"{card_id}: status key {key} has no check in metrics/sources.json")
    return failures


def self_test():
    """The check finds each kind of gap on synthetic data."""
    entries = {"a-service": {"id": "a-service", "name": "A", "href": "https://a.doku-lab.net", "icon": "a.png", "description": "A", "group": "Services"},
               "renovate-service": {"id": "renovate-service", "name": "Renovate", "href": "https://git.doku-lab.net/doku-renovate",
                                    "icon": "r.png", "description": "R", "group": "Services"}}
    health, nodes = {"a-service": "a", "renovate-service": "renovate"}, {}
    sources = {"services": {"a": {}, "renovate": {}}}
    hosts = {"a.doku-lab.net": "x", **{h: "x" for h in EXEMPT}}
    dirs = {"renovate": (True, False), "a": (False, True)}
    assert check(hosts, entries, health, nodes, sources, {}, dirs) == []
    assert any("b.doku-lab.net" in f for f in check({**hosts, "b.doku-lab.net": "x"}, entries, health, nodes, sources, {}, dirs))
    assert any("DNS sends" in f for f in check(hosts, entries, health, nodes, sources, {"c.doku-lab.net": CLUSTER}, dirs))
    assert any("operational card" in f for f in check(hosts, {"a-service": entries["a-service"]}, {"a-service": "a"}, nodes, sources, {}, dirs))
    assert any("status line" in f for f in check(hosts, entries, {"a-service": "a"}, nodes, sources, {}, dirs))
    assert any("no check" in f for f in check(hosts, entries, health, nodes, {"services": {"a": {}}}, {}, dirs))
    assert any("no longer routed" in f for f in check({"a.doku-lab.net": "x"}, entries, health, nodes, sources, {}, dirs))
    assert any("not in HEADLESS" in f for f in check(hosts, entries, health, nodes, sources, {}, {**dirs, "backup": (True, False)}))
    assert check(hosts, entries, health, nodes, sources, {}, {**dirs, "job": (True, True)}) == [], "a routed service with a CronJob has its card by name"
    nameless = {**entries, "<no id: X>": {"name": "X", "group": "Services", "href": "https://a.doku-lab.net"}}
    assert any("card without id" in f for f in check(hosts, nameless, health, nodes, sources, {}, dirs))
    native = dict(entries["a-service"], widget={"type": "proxmoxbackupserver", "password": "{{HOMEPAGE_VAR_X}}"})
    assert check(hosts, {**entries, "a-service": native}, health, nodes, sources, {}, dirs) == []
    assert any("not the service's health" in f for f in check(hosts, {**entries, "a-service": native}, {"renovate-service": "renovate"}, nodes, sources, {}, dirs))
    clear = dict(native, widget={"type": "proxmoxbackupserver", "password": "synthetic"})
    assert any("password is not" in f for f in check(hosts, {**entries, "a-service": clear}, health, nodes, sources, {}, dirs))
    assert any("remove its exemption" in f for f in check(hosts, {**entries, "h": dict(entries["a-service"], id="h", href="https://home.doku-lab.net")},
                                                          {**health, "h": "a"}, nodes, sources, {}, dirs))


def cronjob_status():
    """The status line of a headless card: the last run of its CronJob, on canned kube-state-metrics data."""
    sys.dont_write_bytecode = True  # no __pycache__ beside the files of the ConfigMap
    spec = importlib.util.spec_from_file_location("homelab_metrics", HOMEPAGE / "metrics/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    check = json.loads((HOMEPAGE / "metrics/sources.json").read_text())["services"]["renovate"]
    cronjob = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    hours = cronjob["spec"]["schedule"].split()[1]
    assert hours.startswith("*/"), f"schedule hour field {hours!r}: max_age_hours is derived from an every-N-hours schedule only"
    interval = int(hours.removeprefix("*/"))
    # The next run may start late by startingDeadlineSeconds and run up to activeDeadlineSeconds.
    extra = max(cronjob["spec"]["startingDeadlineSeconds"], cronjob["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"])
    assert check["max_age_hours"] == interval + -(-extra // 3600), "late after one missed run: the interval plus the longest deadline"
    minute = 29_000_000  # a scheduled Job is named after its minute since the epoch
    now = minute * 60 + 1800
    assert server.cronjob_run("renovate", f"renovate-{minute}") == minute * 60
    assert server.cronjob_run("renovate", "renovate-manual-1800000000") == 1800000000
    assert server.cronjob_run("renovate", "other-123") is None and server.cronjob_run("renovate", "renovate-config") is None
    older, last = f"renovate-{minute - 240}", f"renovate-{minute}"
    ok = server.cronjob_state(check, {older: 1.0, last: 0.0}, {f"{older}-abcde": "Failed", f"{last}-fghij": "Succeeded"}, now)
    assert (ok["state"], ok["online"], ok["late"], ok["age_seconds"], ok["last_run"]) == ("succeeded", True, False, 1800, last), ok
    failed = server.cronjob_state(check, {older: 0.0, last: 1.0}, {f"{older}-abcde": "Succeeded"}, now)
    assert (failed["state"], failed["online"]) == ("failed", False), "the last run counts, not an older success"
    running = server.cronjob_state(check, {last: 0.0}, {f"{last}-fghij": "Running"}, now)
    assert (running["state"], running["online"]) == ("running", True)
    limit = minute * 60 + check["max_age_hours"] * 3600
    late = server.cronjob_state(check, {last: 0.0}, {f"{last}-fghij": "Succeeded"}, limit + 60)
    assert (late["state"], late["late"], late["online"]) == ("succeeded", True, False), "one missed run shows"
    still = server.cronjob_state(check, {last: 0.0}, {f"{last}-fghij": "Succeeded"}, limit - 60)
    assert (still["late"], still["online"]) == (False, True), "not late before the next run's deadline"
    assert server.cronjob_state(check, {}, {}, now) == {"label": "Renovate", "kind": "cronjob", "online": False, "error": "no run yet"}

    def unreachable(*_args):
        raise OSError("no network in tests")

    server.prom = unreachable
    assert server.check_cronjob(check, "http://victoria-metrics.invalid")["error"].startswith("Prometheus: ")
    for bad in ({"namespace": 'renovate"}) or vector(1'}, {"namespace": "Renovate"}, {"cronjob": "renovate-"}, {"namespace": "a" * 64}, {"namespace": ""}):
        result = server.check_cronjob({**check, **bad}, "http://victoria-metrics.invalid")
        assert result["online"] is False and result["error"] == "invalid namespace or CronJob name", bad
    script = (HOMEPAGE / "config/custom.js").read_text()
    assert 'check.kind === "cronjob"' in script, "custom.js draws the last run, not an HTTP status"


def main():
    self_test()
    cronjob_status()
    hosts = routed_hosts()
    assert {"plane.doku-lab.net", "hubble.doku-lab.net", "git.doku-lab.net", "media.doku-lab.net"} <= set(hosts), sorted(hosts)
    entries = cards()
    health, nodes = card_tables()
    sources = json.loads((HOMEPAGE / "metrics/sources.json").read_text())
    dns = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    failures = check(hosts, entries, health, nodes, sources, dns, service_dirs())
    if failures:
        print("FAIL: service integration contract\n  " + "\n  ".join(failures))
        sys.exit(1)
    # Plane has no card any more (the operator, 2026-12-08): still routed for the migration, exempt by name until it goes.
    assert "plane-service" not in entries and "plane-service" not in health and "plane" not in sources["services"]
    assert "plane.doku-lab.net" in EXEMPT and not any("plane.doku-lab.net" in str(e.get("href")) for e in entries.values())
    # OpenProject (TASK-092): routed by its IngressRoute, card in the Services group, status from the health check.
    assert hosts["openproject.doku-lab.net"] == "services/openproject/access.yaml" and dns["openproject.doku-lab.net"] == CLUSTER
    assert entries["openproject-service"]["href"] == "https://openproject.doku-lab.net" and health["openproject-service"] == "openproject"
    assert entries["openproject-service"]["group"] == "Services" and entries["openproject-service"]["icon"] == "openproject.png"
    assert sources["services"]["openproject"]["url"] == "https://openproject.doku-lab.net/health_checks/default", "the application and its database"
    renovate = sources["services"]["renovate"]
    cronjob = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    assert renovate["kind"] == "cronjob" and health["renovate-service"] == "renovate"
    assert (cronjob["kind"], cronjob["metadata"]["namespace"], cronjob["metadata"]["name"]) == ("CronJob", renovate["namespace"], renovate["cronjob"])
    print(f"PASS: {len(hosts)} routed names, each with a Homepage card or a recorded exemption ({len(EXEMPT)}); "
          f"{len(entries)} cards with icon, link, description and a status line; headless services have their card; "
          "CronJob status correct on canned data")


if __name__ == "__main__":
    main()
