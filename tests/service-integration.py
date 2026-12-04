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
    "pbs.doku-lab.net": "backup server not running (ansible/vars/edge.yml); gets a card when it is back",
    "dropper.doku-lab.net": "the operator's own service on a Windows VM, not running (ansible/vars/edge.yml)",
}

# Services without a route of their own (no interface): their card links to an existing page and its status line
# comes from the workload. Directory under services/ -> card id.
HEADLESS = {
    "renovate": "renovate-service",
}

# Cards whose state is a widget of their own rather than a line of HEALTH_CARDS (custom.js).
WIDGET_CARDS = {"k3s-service", "postgres-service", "remote-desktop-service"}

HOST = re.compile(r"Host\(`([^`]+)`\)")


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
    """Card id -> card (with its name and group), from services.yaml."""
    groups = yaml.safe_load((HOMEPAGE / "config/services.yaml").read_text())
    return {card[name]["id"]: dict(card[name], name=name, group=group_name)
            for group in groups for group_name, entries in group.items() for card in entries for name in card}


def card_tables():
    script = (HOMEPAGE / "config/custom.js").read_text()

    def table(name):
        return dict(re.findall(r'"([\w-]+)": "(\w+)"', re.search(rf"var {name} = \{{(.*?)\}};", script, re.S).group(1)))

    return table("HEALTH_CARDS"), table("NODE_CARDS")


def check(hosts, entries, health, nodes, sources, dns, service_dirs):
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
    for directory, card_id in sorted(HEADLESS.items()):
        if directory not in service_dirs:
            failures.append(f"services/{directory}: listed as headless but the directory is gone")
        if card_id not in entries:
            failures.append(f"services/{directory}: headless service without its operational card {card_id}")
    for card_id, card in sorted(entries.items()):
        for field in ("icon", "href", "description"):
            if not card.get(field):
                failures.append(f"{card_id}: no {field}")
        if card_id not in health and card_id not in nodes and card_id not in WIDGET_CARDS and card["group"] != "Remote desktop":
            failures.append(f"{card_id}: no status line (HEALTH_CARDS in custom.js) and no widget of its own")
    for card_id, key in sorted(health.items()):
        if key not in sources["services"]:
            failures.append(f"{card_id}: status key {key} has no check in metrics/sources.json")
    return failures


def self_test():
    """The check finds each kind of gap on synthetic data."""
    entries = {"a-service": {"href": "https://a.doku-lab.net", "icon": "a.png", "description": "A", "group": "Services"},
               "renovate-service": {"href": "https://git.doku-lab.net/doku-renovate", "icon": "r.png", "description": "R", "group": "Services"}}
    health, nodes = {"a-service": "a", "renovate-service": "renovate"}, {}
    sources = {"services": {"a": {}, "renovate": {}}}
    hosts = {"a.doku-lab.net": "x", **{h: "x" for h in EXEMPT}}
    dirs = {"renovate"}
    assert check(hosts, entries, health, nodes, sources, {}, dirs) == []
    assert any("b.doku-lab.net" in f for f in check({**hosts, "b.doku-lab.net": "x"}, entries, health, nodes, sources, {}, dirs))
    assert any("DNS sends" in f for f in check(hosts, entries, health, nodes, sources, {"c.doku-lab.net": CLUSTER}, dirs))
    assert any("operational card" in f for f in check(hosts, {"a-service": entries["a-service"]}, {"a-service": "a"}, nodes, sources, {}, dirs))
    assert any("status line" in f for f in check(hosts, entries, {"a-service": "a"}, nodes, sources, {}, dirs))
    assert any("no check" in f for f in check(hosts, entries, health, nodes, {"services": {"a": {}}}, {}, dirs))
    assert any("no longer routed" in f for f in check({"a.doku-lab.net": "x"}, entries, health, nodes, sources, {}, dirs))
    assert any("remove its exemption" in f for f in check(hosts, {**entries, "h": dict(entries["a-service"], href="https://home.doku-lab.net")},
                                                          {**health, "h": "a"}, nodes, sources, {}, dirs))


def cronjob_status():
    """The status line of a headless card: the last run of its CronJob, on canned kube-state-metrics data."""
    sys.dont_write_bytecode = True  # no __pycache__ beside the files of the ConfigMap
    spec = importlib.util.spec_from_file_location("homelab_metrics", HOMEPAGE / "metrics/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    check = {"label": "Renovate", "kind": "cronjob", "namespace": "renovate", "cronjob": "renovate", "max_age_hours": 9}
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
    late = server.cronjob_state(check, {last: 0.0}, {f"{last}-fghij": "Succeeded"}, now + 10 * 3600)
    assert (late["state"], late["late"], late["online"]) == ("succeeded", True, False), "a missed schedule shows"
    assert server.cronjob_state(check, {}, {}, now) == {"label": "Renovate", "kind": "cronjob", "online": False, "error": "no run yet"}

    def unreachable(*_args):
        raise OSError("no network in tests")

    server.prom = unreachable
    assert server.check_cronjob(check, "http://victoria-metrics.invalid")["error"].startswith("Prometheus: ")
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
    service_dirs = {p.name for p in (ROOT / "services").iterdir() if p.is_dir()}
    failures = check(hosts, entries, health, nodes, sources, dns, service_dirs)
    if failures:
        print("FAIL: service integration contract\n  " + "\n  ".join(failures))
        sys.exit(1)
    # Plane and Renovate (TASK-062): the application card and the headless card, each with its check.
    assert entries["plane-service"]["href"] == "https://plane.doku-lab.net" and health["plane-service"] == "plane"
    renovate = sources["services"]["renovate"]
    cronjob = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    assert renovate["kind"] == "cronjob" and health["renovate-service"] == "renovate"
    assert (cronjob["kind"], cronjob["metadata"]["namespace"], cronjob["metadata"]["name"]) == ("CronJob", renovate["namespace"], renovate["cronjob"])
    print(f"PASS: {len(hosts)} routed names, each with a Homepage card or a recorded exemption ({len(EXEMPT)}); "
          f"{len(entries)} cards with icon, link, description and a status line; headless services have their card; "
          "CronJob status correct on canned data")


if __name__ == "__main__":
    main()
