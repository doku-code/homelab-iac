#!/usr/bin/env python3
"""Service integration contract (TASK-062, AGENTS.md "Service integration contract"): every routed name has its
Homepage card, every card has a status line, and every headless service has its operational card, except the internal
engineering mechanisms of NO_CARD.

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
    "vulnerability-api.doku-lab.net": "Vulnerability-Lookup's API for machines (/api/ only, observability VM and cluster); "
                                      "the card is on vulnerability.doku-lab.net",
    "s3.doku-lab.net": "Garage's S3 API: a machine endpoint with no page; the Garage card opens the guide until its "
                       "administration interface and the object browser are routed (TASK-101)",
}

# Services without a route of their own (no interface): their card links to an existing page and its status line
# comes from the workload. Directory under services/ -> card id.
HEADLESS = {
    "renovate": "renovate-service",
}

# Internal engineering mechanisms without a card: Homepage is the operator's portal, and such a mechanism gets a card
# only with the operator's approval (the operator's decision of 2026-12-09). Card id -> the mechanism; their
# monitoring (scrape targets, probes, alerts, Grafana dashboards) is unaffected.
NO_CARD = {
    "accessibility-service": "the access probes (TASK-104); the accessibility dashboard in Grafana stays",
    "ci-runners-service": "the Forgejo Actions runner VMs",
    "validation-guest-service": "the merge gate's validation guest (TASK-118)",
    "agent-compute-service": "the headless orchestration VM agent-compute-01 (#595); no card without the operator's approval",
    "flaresolverr-service": "Prowlarr's internal helper against Cloudflare's check (#601): no name, no route; its probe "
                            "(ServiceNotAnswering) and make media-status stay",
}

# The same kind of mechanism by directory, where it runs a CronJob without a route (which would otherwise ask for an
# operational card): directory under services/ -> the mechanism. No card without the operator's approval.
NO_CARD_DIRS = {
    "scheduling": "the descheduler that returns pods to their preferred node (#544); alert NodePreferenceReturnStale",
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
        if cronjob and not routed and directory not in HEADLESS and directory not in NO_CARD_DIRS:
            failures.append(f"services/{directory}: a CronJob and no route, but not in HEADLESS; give it an operational card")
    for directory, card_id in sorted(HEADLESS.items()):
        if directory not in dirs:
            failures.append(f"services/{directory}: listed as headless but the directory is gone")
        if card_id not in entries:
            failures.append(f"services/{directory}: headless service without its operational card {card_id}")
    for card_id in sorted(set(NO_CARD) & set(entries)):
        failures.append(f"{card_id}: an internal engineering mechanism ({NO_CARD[card_id]}); no card without the operator's approval")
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
    mechanism = dict(entries["a-service"], id="ci-runners-service", href="https://git.doku-lab.net/Homelab/homelab-iac/actions")
    assert any("operator's approval" in f for f in check(hosts, {**entries, "ci-runners-service": mechanism},
                                                         {**health, "ci-runners-service": "a"}, nodes, sources, {}, dirs))
    assert any("status line" in f for f in check(hosts, entries, {"a-service": "a"}, nodes, sources, {}, dirs))
    assert any("no check" in f for f in check(hosts, entries, health, nodes, {"services": {"a": {}}}, {}, dirs))
    assert any("no longer routed" in f for f in check({"a.doku-lab.net": "x"}, entries, health, nodes, sources, {}, dirs))
    assert any("not in HEADLESS" in f for f in check(hosts, entries, health, nodes, sources, {}, {**dirs, "backup": (True, False)}))
    assert check(hosts, entries, health, nodes, sources, {}, {**dirs, "job": (True, True)}) == [], "a routed service with a CronJob has its card by name"
    assert check(hosts, entries, health, nodes, sources, {}, {**dirs, "scheduling": (True, False)}) == [], "an internal mechanism needs no card"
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


# ── What a card says (TASK-133): reachable destination, one icon family, no retired or placeholder text ──────────

# Names a card may open over plain HTTP, one reason each (the dashboard is LAN only; everything else is HTTPS).
PLAIN_HTTP = {"adguard.doku-lab.net": "AdGuard Home serves its own interface on port 80 of the shared address, no TLS"}

# Services retired from the dashboard: no card may name or open them.
RETIRED = {"plane": "OpenProject replaced it (TASK-126)", "plex": "card removed by the operator (c72c8fb)"}

# Machines defined in Git but not deployed: no card may name or watch them. The change that deploys one removes its
# entry here (static on purpose: the backlog's state is not read from tasks/, which becomes frozen history).
PENDING = {"ci-runner-02": "TASK-078 deploys the pool runner"}

# Cards whose text another task owns at the moment: exempt from the placeholder rule only, with the task.
PLACEHOLDER_OWNED = {"pbs-service": "TASK-127 reworks the PBS card (native widget, state from NetBox)"}

PLACEHOLDER = re.compile(r"being installed|coming soon|placeholder|\btodo\b|not yet|opens its guide|\b20\d\d-\d\d-\d\d\b", re.I)
MACHINE_NAME = re.compile(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)*-\d\d\b")  # dns-01, ci-runner-02, mgmt-control-01
RAW_ADDRESS = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
ICON = re.compile(r"[a-z0-9-]+\.png")  # the dashboard-icons family, PNG, as Homepage resolves "<name>.png"


def wiki_pages():
    """The page paths the wiki really publishes from this repository, by the exporter's own rules
    (scripts/wiki-export.py: sources() with its exclusions and private pages, page_path(), and a page that looks like
    it holds a credential stops the export, so it is never a page either)."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("wiki_export", ROOT / "scripts/wiki-export.py")
    export = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(export)
    pages = set()
    for source in export.sources(ROOT):
        if source == "README.md":
            continue  # the repository's home page, not a path under docs/
        try:
            export.check_sensitive(source, export.content(ROOT, source) or "")
        except ValueError:
            continue
        pages.add(export.page_path(source))
    return pages


# A node card prints facts of NetBox's record: sizes with their unit and model names (letters and digits). The words
# around them may differ, so a wording edit of inventory.yaml ("GiB" for "GB", another order) does not fail this test.
FACT = re.compile(r"\b\d+(?:\.\d+)?\s*(?:gb|tb|threads|cores)\b|\b(?=[a-z0-9-]*\d)(?=[a-z0-9-]*[a-z])[a-z0-9-]{3,}\b")


def facts(text):
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s*(g|t)i?b\b", r"\1 \2b", text.lower())
    return {re.sub(r"\s+", " ", fact) for fact in FACT.findall(text)}


def node_hardware(sources, nodes):
    """Card id of a Proxmox node -> NetBox's description of the device (services/netbox/inventory.yaml)."""
    devices = {d["name"]: d.get("description", "") for d in yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())["devices"]}
    keys = {spec["key"]: name for cluster in sources["proxmox"] for name, spec in cluster["nodes"].items()}
    return {card_id: devices.get(keys.get(key), "") for card_id, key in nodes.items()}


def card_content(entries, dns, hardware, sources, pending, pages):
    """The text and link of every card; returns the failures."""
    failures = []
    watched = " ".join(json.dumps(check) for check in sources["services"].values())
    for card_id, card in sorted(entries.items()):
        href = str(card.get("href", ""))
        text = f"{card['name']} {card_id} {href}".lower()  # not the description: "control plane" is no service
        url = urlsplit(href)
        if card["group"] == "Remote desktop" and href.startswith("/api/rdp/"):
            pass  # the launchers, served by the widget API on the dashboard's own name
        elif url.scheme not in ("https", "http") or not url.hostname:
            failures.append(f"{card_id}: link {href!r} is not an address a browser opens")
        elif RAW_ADDRESS.match(url.hostname):
            failures.append(f"{card_id}: link to the raw address {url.hostname}; open the service by its name")
        elif url.scheme == "http" and url.hostname not in PLAIN_HTTP:
            failures.append(f"{card_id}: plain HTTP to {url.hostname}; use HTTPS or record why in PLAIN_HTTP")
        elif url.hostname.endswith(DOMAIN) and url.hostname not in dns:
            failures.append(f"{card_id}: {url.hostname} has no answer in ansible/vars/dns.yml, the link cannot open")
        elif url.path.startswith("/api/") or url.path.startswith("/v2/"):
            failures.append(f"{card_id}: link to an API path {url.path}; a card opens a page for people")
        if url.hostname == "wiki.doku-lab.net" and url.path.strip("/") and url.path.strip("/") not in pages:
            failures.append(f"{card_id}: {href} names no published page of docs/")
        icon = str(card.get("icon", ""))
        if card["group"] != "Remote desktop" and not ICON.fullmatch(icon):
            failures.append(f"{card_id}: icon {icon!r} is not of the dashboard-icons PNG family the other cards use")
        description = str(card.get("description", ""))
        if card_id not in PLACEHOLDER_OWNED and PLACEHOLDER.search(description):
            failures.append(f"{card_id}: {description!r} reads as an installation placeholder or a dated note")
        if card["group"] != "Remote desktop" and MACHINE_NAME.search(description):
            failures.append(f"{card_id}: {description!r} names a machine; machines move, the status line names them")
        for word, reason in RETIRED.items():
            if re.search(rf"\b{word}\b", text):
                failures.append(f"{card_id}: names the retired {word} ({reason})")
        if card_id in hardware:
            printed, recorded = facts(description), facts(hardware[card_id])
            if not printed:
                failures.append(f"{card_id}: a node card's description gives its hardware from NetBox's record; {description!r} gives none")
            for fact in sorted(printed - recorded):
                failures.append(f"{card_id}: {fact!r} is not in NetBox's record of the node (services/netbox/inventory.yaml)")
    for machine, reason in pending.items():
        if machine in watched or any(machine in str(card.get("description", "")) for card in entries.values()):
            failures.append(f"{machine}: on the dashboard but not deployed ({reason}; remove it from PENDING in that change)")
    return failures


def card_content_self_test():
    good = {"id": "a-service", "name": "A", "href": "https://a.doku-lab.net", "icon": "a.png", "description": "A thing", "group": "Services"}
    dns, sources, pages = {"a.doku-lab.net": "x"}, {"services": {}}, {"docs/guides/a"}

    def failures(**change):
        return card_content({"a-service": dict(good, **change)}, dns, {}, sources, {}, pages)

    assert failures() == []
    assert any("raw address" in f for f in failures(href="http://192.168.0.20"))
    assert any("no answer" in f for f in failures(href="https://b.doku-lab.net"))
    assert any("plain HTTP" in f for f in failures(href="http://a.doku-lab.net"))
    assert any("API path" in f for f in failures(href="https://a.doku-lab.net/api/v1/version"))
    assert any("not an address" in f for f in failures(href="#"))
    assert any("published page" in f for f in card_content({"w": dict(good, id="w", href="https://wiki.doku-lab.net/docs/guides/b")},
                                                         {"wiki.doku-lab.net": "x"}, {}, sources, {}, pages))
    assert any("icon" in f for f in failures(icon="mdi-desktop"))
    assert any("placeholder" in f for f in failures(description="Backups · being installed"))
    assert any("dated" in f for f in failures(description="joined on 2026-11-24"))
    assert any("names a machine" in f for f in failures(description="Pool ci-runner-02"))
    assert any("retired plane" in f for f in failures(name="Plane"))
    node = {"a-service": "Intel Core i7-11700, 32 GB RAM, 1 TB NVMe for the guests"}
    assert card_content({"a-service": dict(good, description="Core i7-11700 · 32 GiB RAM · 1 TB NVMe")}, dns, node, sources, {}, pages) == []
    assert any("'64 gb' is not in NetBox" in f for f in card_content({"a-service": dict(good, description="i7-11700 · 64 GB RAM")},
                                                                     dns, node, sources, {}, pages))
    assert any("'k3s' is not in NetBox" in f for f in card_content({"a-service": dict(good, description="k3s · DNS")}, dns, node, sources, {}, pages))
    assert any("gives none" in f for f in card_content({"a-service": dict(good, description="Storage · DNS")}, dns, node, sources, {}, pages))
    assert any("not deployed" in f for f in card_content({"a-service": good}, dns, {}, {"services": {"r": {"instances": ["ci-runner-02"]}}},
                                                         {"ci-runner-02": "TASK-078"}, pages))


def members_status():
    """Status lines of a service with several members (kinds "urls" and "deployments") and of a headless machine
    (kind "hosts") on canned answers."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("homelab_metrics", HOMEPAGE / "metrics/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    sources = json.loads((HOMEPAGE / "metrics/sources.json").read_text())["services"]
    adguard, hubble = sources["adguard"], sources["hubble"]
    assert adguard["kind"] == "urls" and set(adguard["urls"]) == {"dns-01", "dns-02"}, "both resolvers, not the shared address only"
    # The same pair the guests resolve with (ansible/vars/internal-resolvers.yml): when the resolvers move, both move.
    pair = yaml.safe_load((ROOT / "ansible/vars/internal-resolvers.yml").read_text())["internal_resolvers_servers"]
    assert [urlsplit(adguard["urls"][name]).hostname for name in ("dns-01", "dns-02")] == [str(a) for a in pair], (adguard["urls"], pair)
    answering = {"http://192.168.0.70/login.html"}
    server.check_service = lambda check: {"online": check["url"] in answering}
    one = server.check_urls(adguard)
    assert (one["online"], one["reporting"], one["total"], one["missing"], one["verb"]) == (False, 1, 2, ["dns-02"], "answering"), one
    answering.add("http://192.168.0.71/login.html")
    assert server.check_urls(adguard)["online"] is True
    assert hubble["kind"] == "deployments" and hubble["deployments"] == ["hubble-ui", "hubble-relay"], "the interface and the relay it reads"
    queries = []
    server.prom = lambda base, query: queries.append(query) or [{"metric": {"deployment": "hubble-ui"}}]
    relay_down = server.check_deployments(hubble, "http://victoria-metrics.invalid")
    assert (relay_down["online"], relay_down["missing"], relay_down["verb"]) == (False, ["hubble-relay"], "ready"), relay_down
    assert 'namespace="kube-system"' in queries[0] and "> 0" in queries[0], "a Deployment scaled to zero is not ready"
    bad = server.check_deployments({**hubble, "deployments": ['x"} or vector(1']}, "http://victoria-metrics.invalid")
    assert bad["online"] is False and bad["error"].startswith("invalid")

    def unreachable(*_args):
        raise OSError("no network in tests")

    server.prom = unreachable
    assert server.check_deployments(hubble, "http://victoria-metrics.invalid")["error"].startswith("Prometheus: ")
    # kind "hosts": the management workstation's card, online when its agent has sent node_load1 in the last minutes.
    workstation = sources["workstation"]
    assert workstation["kind"] == "hosts" and workstation["instances"] == ["mgmt-control-01"]
    pair = {**workstation, "instances": ["mgmt-control-01", "other-01"]}
    ok = server.hosts_state(pair, {"mgmt-control-01": 0.4, "other-01": 1.25})
    assert (ok["online"], ok["reporting"], ok["total"], ok["load"], ok["missing"]) == (True, 2, 2, 1.25, [])
    silent = server.hosts_state(pair, {"mgmt-control-01": 0.4})
    assert (silent["online"], silent["missing"]) == (False, ["other-01"])
    assert server.hosts_state(workstation, {})["online"] is False
    assert server.check_hosts({"label": "x", "instances": ['a"}']}, "http://unused.invalid")["error"] == "invalid instance names"
    script = (HOMEPAGE / "config/custom.js").read_text()
    assert "check.verb" in script, "custom.js says answering or ready, not reporting, for a service's members"
    # A status line never keeps its colour when the checks stopped: the collector's age, and the page's own refreshes.
    assert "STALE_SECONDS" in script and "staleSince(data.meta)" in script and "No fresh data" in script


def main():
    self_test()
    cronjob_status()
    card_content_self_test()
    members_status()
    hosts = routed_hosts()
    assert {"hubble.doku-lab.net", "git.doku-lab.net", "media.doku-lab.net"} <= set(hosts), sorted(hosts)
    entries = cards()
    health, nodes = card_tables()
    sources = json.loads((HOMEPAGE / "metrics/sources.json").read_text())
    dns = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    failures = check(hosts, entries, health, nodes, sources, dns, service_dirs())
    failures += card_content(entries, dns, node_hardware(sources, nodes), sources, PENDING, wiki_pages())
    if failures:
        print("FAIL: service integration contract\n  " + "\n  ".join(failures))
        sys.exit(1)
    # Plane is decommissioned (the operator, 2026-12-08; TASK-126): no card, no route, no DNS answer, no exemption.
    assert "plane-service" not in entries and "plane-service" not in health and "plane" not in sources["services"]
    assert "plane.doku-lab.net" not in hosts and "plane.doku-lab.net" not in dns and "plane.doku-lab.net" not in EXEMPT
    # OpenProject (TASK-092): routed by its IngressRoute, card in the Services group, status from the health check.
    assert hosts["openproject.doku-lab.net"] == "services/openproject/access.yaml" and dns["openproject.doku-lab.net"] == CLUSTER
    assert entries["openproject-service"]["href"] == "https://openproject.doku-lab.net" and health["openproject-service"] == "openproject"
    assert entries["openproject-service"]["group"] == "Services" and entries["openproject-service"]["icon"] == "openproject.png"
    assert sources["services"]["openproject"]["url"] == "https://openproject.doku-lab.net/health_checks/default", "the application and its database"
    # Penpot (#683): routed by its IngressRoute, card in the Services group, status from the backend's readiness.
    assert hosts["penpot.doku-lab.net"] == "services/penpot/access.yaml" and dns["penpot.doku-lab.net"] == CLUSTER
    assert entries["penpot-service"]["href"] == "https://penpot.doku-lab.net" and health["penpot-service"] == "penpot"
    assert entries["penpot-service"]["group"] == "Services" and entries["penpot-service"]["icon"] == "penpot.png"
    assert sources["services"]["penpot"]["url"] == "https://penpot.doku-lab.net/readyz", "the backend and its database"
    # The operator's portal (2026-12-09): the media applications in their own group, the workstation beside the
    # remote desktops; the engineering mechanisms of NO_CARD have neither a card nor a status line.
    assert [card_id for card_id, card in entries.items() if card["group"] == "Media"] == [
        "seerr-service", "radarr-service", "sonarr-service", "prowlarr-service", "jellyfin-service", "qbit-service"]
    workstation = entries["workstation-service"]
    assert (workstation["name"], workstation["group"], health["workstation-service"]) == ("Management Workstation", "Remote desktop", "workstation")
    # #829: the dashboard's workstation row (what CpuPressureHigh, SwapFilling and the others read) names one host
    # the workstation's agent reports from, never a parked one.
    parked = {entry["host"] for entry in yaml.safe_load((ROOT / "services/parked-hosts.yaml").read_text())["parked"]}
    dashboard = json.loads((ROOT / "services/observability/dashboards/Infrastructure/virtual-machines.json").read_text())
    (row,) = [panel["title"] for panel in dashboard["panels"] if panel.get("type") == "row" and panel["title"].startswith("Workstation (")]
    assert row[len("Workstation ("):-1] not in parked, f"the dashboard's {row} row reads a parked host"
    assert not set(NO_CARD) & set(health), "a status line without its card"
    renovate = sources["services"]["renovate"]
    cronjob = yaml.safe_load((ROOT / "services/renovate/cronjob.yaml").read_text())
    assert renovate["kind"] == "cronjob" and health["renovate-service"] == "renovate"
    assert (cronjob["kind"], cronjob["metadata"]["namespace"], cronjob["metadata"]["name"]) == ("CronJob", renovate["namespace"], renovate["cronjob"])
    print(f"PASS: {len(hosts)} routed names, each with a Homepage card or a recorded exemption ({len(EXEMPT)}); "
          f"{len(entries)} cards with icon, link, description and a status line; headless services have their card, none for NO_CARD; "
          "CronJob status correct on canned data")


if __name__ == "__main__":
    main()
