#!/usr/bin/env python3
"""Accessibility (TASK-104): every user-facing name declares what a person or a machine meets there, in one place
(the `access` fields of ansible/vars/dns.yml), and everything else is derived from it and checked against it.

- The declaration: every name DNS answers has one (page, sign-in, refusal, retired, not-operational), with its path
  and machine paths; a name without one fails here.
- Consistency: the service catalog (docs-maps' applications and blueprints), the Homepage cards and checks, the DNS
  answers, the routes (services/**, the charts, the edge pair) and Authentik's lists (AUTHENTIK_CLIENTS,
  AUTHENTIK_FORWARD_AUTH, the blueprints) agree with it; a synthetic gap of each kind is found (self-test).
- The probes: infrastructure.alloy's generated block is what scripts/access-probes.py writes; each probed name has its
  HTTP and DNS probe with bounded labels, no credential, the certificate verified; retired names have none.
- The modules, on synthetic answers (a model of the blackbox exporter's HTTP and DNS checks, no socket): an expected
  sign-in redirect passes, the same answer under a deliberately wrong expectation fails, and so do a loop, a sign-in
  in front of a machine path and a DNS answer that changed.
- The rules, on synthetic series (the offline PromQL of tests/observability.py): quiet when every name is as
  declared, one alert for a wrong answer, one alert per cause when the edge, the cluster's ingress, the LAN's DNS or
  Authentik's sign-in is down (Alertmanager's inhibition), one certificate alert per front door, the daily repeat.
- The board and the Homepage card ask only for these series; the card's status line on canned data.
Offline: standard library and PyYAML; no network, no listener, no cluster.
"""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
HOMEPAGE = ROOT / "services/homepage"
DOMAIN = ".doku-lab.net"


def load(name, path):
    sys.dont_write_bytecode = True  # no __pycache__ beside the files of a ConfigMap
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probes = load("access_probes", ROOT / "scripts/access-probes.py")
integration = load("service_integration", ROOT / "tests/service-integration.py")
maps = load("docs_maps", ROOT / "scripts/docs-maps.py")
obs = load("observability_checks", ROOT / "tests/observability.py")


# ── The declaration ────────────────────────────────────────────────────────────────────────────────────────

# Paths a service records as a failed sign-in when an anonymous client asks for them (a warning, a notification, a ban
# of the prober: through the edge, the observability VM's address). No probe may ask for one, once a minute or ever.
# Name (without the domain) -> paths; a path ending in / also covers what is below it.
FAILED_SIGN_IN = {
    # Home Assistant's http component counts every unauthenticated /api/ request as a failed login attempt
    # (log warning, persistent notification, an IP ban with login_attempts_threshold).
    "homeassistant": ["/api/"],
}


def counts_as_failed_sign_in(host, path):
    name = host.removesuffix(DOMAIN).split(".")[0]
    return any(path == denied or (denied.endswith("/") and path.startswith(denied)) for denied in FAILED_SIGN_IN.get(name, []))


def declaration(names):
    # The doors and the resolver come from the repository: the edge root's address, the k3s role's VIP, dns.yml's.
    edge = load("edge_checks", ROOT / "tests/edge.py")
    assert probes.DOORS == {edge.SHARED: "edge", "192.168.0.45": "cluster"} and probes.LAN_DNS == "192.168.0.20:53", (probes.DOORS, probes.LAN_DNS)
    rewrites = yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]
    assert [n["host"] for n in names] == [r["domain"] for r in rewrites], "one declaration per DNS answer, in its order"
    assert len({n["host"] for n in names}) == len(names)
    for n in names:
        host, access = n["host"], n["access"]
        if access in probes.NOT_PROBED:
            assert n["reason"] and not n["machine"] and n["path"] == "/", f"{host}: {access} needs a reason, and nothing to probe"
        else:
            assert not n["reason"], f"{host}: a reason only for a name that is not probed"
        for path in [n["path"], *n["machine"]]:
            assert path.startswith("/") and not re.search(r"[?#\s]", path), f"{host}: {path!r} (a path, no query: no label from a query)"
            assert not counts_as_failed_sign_in(host, path), f"{host}{path}: the service records an anonymous request there as a failed sign-in"
        assert len(set(n["machine"])) == len(n["machine"]) and n["path"] not in n["machine"], host
        # Plain HTTP only where the name is not behind a front door (AdGuard's own address, Home Assistant's direct name).
        assert n["scheme"] == "https" or (n["scheme"] == "http" and n["door"] == "direct"), f"{host}: plain HTTP behind a front door"
        assert n["door"] != "direct" or n["answer"] not in probes.DOORS, host
    # The operator's binding cases: Plane retired while its line exists (removing it is deleting that line, nothing
    # else), PBS not presented as operational.
    by_host = {n["host"]: n for n in names}
    assert by_host.get("plane" + DOMAIN, {"access": "retired"})["access"] == "retired"
    assert by_host["pbs" + DOMAIN]["access"] == "not-operational"
    # Machine endpoints are never behind a sign-in: the write paths, S3, and the APIs a machine uses.
    for name in ("metrics", "logs", "s3"):
        assert by_host[name + DOMAIN]["access"] == "refusal", name
    assert "/v2/" in by_host["git" + DOMAIN]["machine"] and "/api/v1/version" in by_host["git" + DOMAIN]["machine"], "Git API and registry"
    # The deny-list works on the declaration it was written for, and on what is below a denied prefix.
    assert counts_as_failed_sign_in("homeassistant" + DOMAIN, "/api/") and counts_as_failed_sign_in("homeassistant.home.arpa", "/api/states")
    assert not counts_as_failed_sign_in("homeassistant" + DOMAIN, "/manifest.json") and not counts_as_failed_sign_in("git" + DOMAIN, "/api/")
    return by_host


# ── Consistency: catalog, Homepage, DNS, routes, Authentik ────────────────────────────────────────────────

def collect():
    """Everything the declaration is compared with, read from the repository."""
    blueprints = {}
    for path in sorted((ROOT / "services/authentik/blueprints").glob("homelab-*.yaml")):
        text = path.read_text()
        launch = re.findall(r"meta_launch_url: https://([a-z0-9.-]+)", text)
        blueprints[path.stem[len("homelab-"):]] = {"hosts": launch, "forward": "mode: forward_single" in text}
    cards = integration.cards()
    sources = json.loads((HOMEPAGE / "metrics/sources.json").read_text())
    return {
        "routed": integration.routed_hosts(),
        "edge": {s["name"] + DOMAIN for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]},
        "cards": {cid: (urlsplit(c.get("href", "")).hostname, c.get("description", "")) for cid, c in cards.items()},
        "checks": {key: [urlsplit(u).hostname for u in ([c["url"]] if "url" in c else list(c.get("urls", {}).values()))]
                   for key, c in sources["services"].items()},
        "catalog": {app["name"]: app["sites"] for app in maps.applications()},
        "blueprints": blueprints,
        "clients": {n.lower() for n in maps.make_list("AUTHENTIK_CLIENTS")},
        "forward": {n.lower() for n in maps.make_list("AUTHENTIK_FORWARD_AUTH")},
        "exempt": set(integration.EXEMPT),
        "canonical": re.findall(r"regex: \^https://([a-z0-9\\.-]+)/\(\.\*\)\n\s+replacement: https://([a-z0-9.-]+)/",
                                (HOMEPAGE / "access.yaml").read_text()),
    }


def consistency(by_host, data):
    """The declaration against the repository's other lists; returns the failures (none when they agree)."""
    failures = []
    probed = {h for h, n in by_host.items() if n["access"] in probes.PROBED}
    for host, source in sorted(data["routed"].items()):
        if host not in by_host:
            failures.append(f"{host} ({source}): routed but not declared in ansible/vars/dns.yml (access: page, sign-in, refusal, ...)")
    for host, n in sorted(by_host.items()):
        if n["door"] == "edge" and host not in data["edge"]:
            failures.append(f"{host}: DNS sends it to the edge pair, which has no site for it")
        if n["door"] == "cluster" and host not in data["routed"]:
            failures.append(f"{host}: DNS sends it to the cluster, where no route serves it")
    for host in sorted(data["edge"] - set(by_host)):
        failures.append(f"{host}: an edge site without a declared name")
    # Homepage: a card opens a declared name; never a retired one; a not-operational one says so on its card.
    for card_id, (host, description) in sorted(data["cards"].items()):
        if host is None or not (host.endswith(DOMAIN) or host.endswith(".home.arpa")):
            continue
        n = by_host.get(host)
        if n is None:
            failures.append(f"{card_id}: opens {host}, which no declaration covers")
        elif n["access"] == "retired":
            failures.append(f"{card_id}: presents the retired name {host} as a service")
        elif n["access"] == "not-operational" and not re.search(r"being installed|not running", description):
            failures.append(f"{card_id}: presents {host} as operational; its declaration says not-operational ({n['reason']})")
    for key, hosts in sorted(data["checks"].items()):
        for host in hosts:
            if host in by_host and by_host[host]["access"] == "retired":
                failures.append(f"metrics/sources.json {key}: checks the retired name {host}")
    for host, n in sorted(by_host.items()):
        if n["access"] == "retired" and host not in data["exempt"]:
            failures.append(f"{host}: retired but still expected to have a Homepage card (tests/service-integration.py EXEMPT)")
    # The service catalog: every site of an application is a declared name.
    for app, sites in sorted(data["catalog"].items()):
        for site in sites:
            if site not in by_host:
                failures.append(f"catalog {app}: site {site} has no declaration")
    # Authentik: forward authentication means a sign-in redirect; an OpenID Connect client keeps its own page; the
    # lists of the Makefile and the blueprints agree; a machine endpoint is never behind forward authentication.
    forward_hosts = {h for b in data["blueprints"].values() if b["forward"] for h in b["hosts"]}
    for name, blueprint in sorted(data["blueprints"].items()):
        if blueprint["forward"] != (name in data["forward"]):
            failures.append(f"homelab-{name}.yaml: forward authentication is {blueprint['forward']}, AUTHENTIK_FORWARD_AUTH says otherwise")
        for host in blueprint["hosts"]:
            n = by_host.get(host)
            if n is None:
                failures.append(f"homelab-{name}.yaml: launches {host}, which has no declaration")
            elif blueprint["forward"] and n["access"] != "sign-in":
                failures.append(f"{host}: behind forward authentication (homelab-{name}.yaml) but declared {n['access']}")
            elif name in data["clients"] and n["access"] not in ("page",) + probes.NOT_PROBED:
                failures.append(f"{host}: an OpenID Connect client (homelab-{name}.yaml) keeps its own page, declared {n['access']}")
    for name in sorted((data["forward"] | data["clients"]) - set(data["blueprints"])):
        failures.append(f"{name}: in the Makefile's Authentik lists without its blueprint")
    aliases = {old: new for old, new in data["canonical"]}
    for host, n in sorted(by_host.items()):
        if n["access"] == "sign-in" and host not in forward_hosts and host != "auth" + DOMAIN:
            target = aliases.get(host.replace(".", "\\."))
            if target not in forward_hosts:
                failures.append(f"{host}: declared sign-in, but no forward authentication (or redirect to one) sends it there")
        if (n["access"] == "refusal" or n["machine"]) and host in forward_hosts:
            failures.append(f"{host}: machine paths behind forward authentication: machines would be sent to a sign-in")
    if not probed:
        failures.append("nothing is probed")
    return failures


def consistency_self_test(by_host, data):
    """Each kind of gap is found on synthetic data derived from the real one."""
    assert consistency(by_host, data) == [], consistency(by_host, data)

    def without(host):
        return {h: n for h, n in by_host.items() if h != host}

    assert any("not declared" in f for f in consistency(without("hubble" + DOMAIN), data)), "a routed name without a declaration"
    wrong = {**by_host, "hubble" + DOMAIN: dict(by_host["hubble" + DOMAIN], access="page")}
    assert any("forward authentication" in f for f in consistency(wrong, data)), "a forward-auth name declared page"
    machine = {**by_host, "s3" + DOMAIN: dict(by_host["s3" + DOMAIN], access="sign-in")}
    assert any("s3.doku-lab.net: declared sign-in" in f for f in consistency(machine, data)), "a machine endpoint declared sign-in"
    # A synthetic retired name (not one of the declaration: removing a real retired name never touches this test).
    gone = "retired-synthetic" + DOMAIN
    retired = {**by_host, gone: dict(by_host["wiki" + DOMAIN], host=gone, access="retired", reason="synthetic", machine=[], door="direct")}
    data = dict(data, exempt=data["exempt"] | {gone})
    assert consistency(retired, data) == [], "a retired name without card or route is fine"
    shown = dict(data, cards={**data["cards"], "retired-synthetic-service": (gone, "Old")})
    assert any("retired" in f for f in consistency(retired, shown)), "a card for a retired name"
    operational = dict(data, cards={**data["cards"], "pbs-service": ("pbs" + DOMAIN, "Guest backups")})
    assert any("as operational" in f for f in consistency(by_host, operational)), "PBS presented as operational"
    catalog = dict(data, catalog={**data["catalog"], "new": ["new" + DOMAIN]})
    assert any("catalog new" in f for f in consistency(by_host, catalog))
    cluster = {**by_host, "lost" + DOMAIN: dict(by_host["netbox" + DOMAIN], host="lost" + DOMAIN)}
    assert any("no route serves it" in f for f in consistency(cluster, data))
    lists = dict(data, forward=data["forward"] - {"hubble"})
    assert any("AUTHENTIK_FORWARD_AUTH" in f for f in consistency(by_host, lists))


# ── The probes infrastructure.alloy runs ──────────────────────────────────────────────────────────────────

def alloy_block(text, component):
    body = text.split(f'prometheus.exporter.blackbox "{component}" {{')[1].split("\n}\n")[0]
    config = yaml.safe_load(re.search(r'config = "([^"\n]+)"', body).group(1))["modules"]
    targets = []
    for chunk in re.findall(r"\ttarget \{\n(.*?)\n\t\}", body, re.S):
        # Only the attributes Alloy 1.22's target block knows (alloy fmt would not catch another one:
        # docs/reference/external/alloy-1-22-prometheus-exporter-blackbox-target-labels-and-wh.md).
        assert re.findall(r"^\t\t(\w+)\s*=", chunk, re.M) == ["name", "address", "module", "labels"], chunk
        fields = dict(re.findall(r'(\w+)\s+= "([^"]*)"', chunk.split("labels")[0]))
        fields["labels"] = dict(re.findall(r'(\w+) = "([^"]*)"', chunk.split("labels", 1)[1]))
        targets.append(fields)
    return config, targets


def probe_config(names, by_host):
    check = subprocess.run([sys.executable, str(ROOT / "scripts/access-probes.py"), "--check"], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    text = (OBS / "infrastructure.alloy").read_text()
    assert text.count(probes.BEGIN) == text.count(probes.END) == 1
    modules, http = alloy_block(text, "access")
    dns_modules, dns = alloy_block(text, "access_dns")
    refusals = {probes.module_of(n) for n in names if n["access"] == "refusal"}
    assert set(modules) == {"page", "sign_in", "machine"} | refusals and modules == json.loads(json.dumps(probes.modules(names)))
    # No credential, no header, no password in any module: no probe signs in or produces a failed sign-in. GET only:
    # a refusal says so explicitly, every other module takes the exporter's default (GET); never a body. The one
    # exception (#319): a refusal declared method POST with status 400 (logs: Loki answers a GET with the edge's 404).
    config = json.dumps([modules, dns_modules]).lower()
    for word in ("password", "basic_auth", "bearer", "authorization", "headers", "cookie", "insecure_skip_verify", "\"body\""):
        assert word not in config, word
    posts = {name for name, m in modules.items() if m.get("http", {}).get("method", "GET") != "GET"}
    assert posts == {"refusal_post_400"}, f"a GET only, except the declared POST refusal: {posts}"
    assert modules["refusal_post_400"]["http"]["method"] == "POST" and modules["refusal_post_400"]["http"]["valid_status_codes"] == [400]
    assert {n["host"] for n in names if n["method"] == "POST"} == {"logs" + DOMAIN}, "only the logs write path is asked with a POST"
    assert by_host["metrics" + DOMAIN]["method"] == "GET" and by_host["metrics" + DOMAIN]["status"] == 204
    # The declaration refuses a POST anywhere else: not with another status, not outside a refusal.
    for bad in ({"access": "refusal", "status": 405, "method": "POST"}, {"access": "page", "method": "POST"},
                {"access": "refusal", "status": 400, "method": "PUT"}):
        try:
            probes.method_of({"domain": "x" + DOMAIN, **bad})
        except AssertionError:
            continue
        raise AssertionError(f"accepted: {bad}")
    assert probes.method_of({"domain": "x" + DOMAIN, "access": "refusal", "status": 400, "method": "POST"}) == "POST"
    assert probes.method_of({"domain": "x" + DOMAIN, "access": "page"}) == "GET"
    assert modules["page"]["http"]["fail_if_body_matches_regexp"] == [probes.SIGN_IN_MARK]
    assert modules["sign_in"]["http"]["fail_if_body_not_matches_regexp"] == [probes.SIGN_IN_MARK]
    for name in ["machine", *refusals]:
        codes = modules[name]["http"]["valid_status_codes"]
        assert modules[name]["http"]["follow_redirects"] is False and not [c for c in codes if 300 <= c < 400], name
    for name in refusals:
        codes = modules[name]["http"]["valid_status_codes"]
        assert len(codes) == 1 and codes[0] in probes.REFUSALS and 404 not in codes, f"{name}: the edge's 404 for a lost route must fail"
    # The write paths are probed where they are routed (the edge serves only that path; anything else is its own 404).
    sites = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    for name in ("metrics", "logs"):
        assert by_host[name + DOMAIN]["path"] == sites[name]["path"], f"{name}: probe the routed write path itself"
    # One target per probed name, one per machine path, one DNS probe per probed name; nothing for the others.
    expected_http = {(f"https://{n['host']}{n['path']}" if n["scheme"] == "https" else n["url"], probes.module_of(n)) for n in names
                     if n["access"] in probes.PROBED}
    expected_http |= {(f"{n['scheme']}://{n['host']}{p}", "machine") for n in names if n["access"] in probes.PROBED for p in n["machine"]}
    assert {(t["address"], t["module"]) for t in http} == expected_http
    assert len({t["name"] for t in http}) == len(http) and len({t["name"] for t in dns}) == len(dns)
    for t in http + dns:
        labels = t["labels"]
        n = by_host[labels["host"]]
        extra = {"monitored"} if n["monitored"] and labels["check"] == "http" else set()
        assert set(labels) == {"host", "access", "door", "check", "path"} | extra, labels
        assert labels.get("monitored", n["monitored"] if extra else "") == (n["monitored"] if extra else ""), labels
        assert n["access"] in probes.PROBED and labels["door"] == n["door"], labels
        assert labels["access"] in ("machine", n["access"]) and "?" not in labels["path"]
    for t in dns:
        n = by_host[t["labels"]["host"]]
        assert t["address"] == probes.LAN_DNS and t["labels"]["check"] == "dns"
        module = dns_modules[t["module"]]["dns"]
        assert module["query_name"] == n["host"] and module["query_type"] == "A"
    assert {t["labels"]["host"] for t in dns} == {n["host"] for n in names if n["access"] in probes.PROBED}
    for n in names:
        if n["access"] in probes.NOT_PROBED:
            assert f'"{n["host"]}' not in text.split(probes.BEGIN)[1], f"{n['host']} is {n['access']}: never probed"
    # No double message: no `web` probe (ServiceNotAnswering) asks a name's page or a URL an access probe asks. By name
    # it keeps only the two health checks no declared path covers; the rest of it goes by address.
    web = text.split('prometheus.exporter.blackbox "web" {')[1].split("\n}\n")[0]
    web_urls = dict(re.findall(r'name    = "([^"]+)"\n\t\taddress = "([^"]+)"', web))
    asked = {t["address"] for t in http}
    pages = {f"https://{n['host']}/" for n in names if n["access"] in probes.PROBED}
    assert not [name for name, url in web_urls.items() if url in asked or url in pages], "a web probe doubles an access probe"
    assert {name for name, url in web_urls.items() if DOMAIN in url} == {"openproject", "phase"}, web_urls
    assert not [url for name, url in web_urls.items() if DOMAIN in url and urlsplit(url).path in
                [p for n in names if n["host"] == urlsplit(url).hostname for p in [n["path"], *n["machine"]]]]
    # Bounded: a handful of series per declared path, never per request or per redirect target.
    assert len(http) <= 4 * len(names) and len(dns) <= len(names)
    keep = re.search(r'prometheus.relabel "probes".*?regex\s*=\s*"([^"]+)"', text, re.S).group(1)
    for metric in ("probe_success", "probe_http_status_code", "probe_ssl_earliest_cert_expiry", "probe_http_redirects",
                   "probe_duration_seconds", "probe_failed_due_to_regex"):
        assert re.fullmatch(keep, metric), metric
    assert not re.fullmatch(keep, "probe_http_duration_seconds") and not re.fullmatch(keep, "probe_http_content_length")
    scrape = text.split('prometheus.scrape "probe_access" {')[1].split("}")[0]
    assert "blackbox.access.targets" in scrape and 'scrape_interval = "60s"' in scrape
    return modules, dns_modules, http, dns


# ── The modules on synthetic answers (a model of the exporter: no socket) ───────────────────────────────

def blackbox_http(module, answers, url):
    """What the blackbox exporter's HTTP prober concludes. answers: url -> (status, location, body); a url without an
    answer is a connection or TLS failure. Redirects are followed up to 10 when the module says so; past that, or
    without following, the last answer is judged (a 3xx then fails a module that wants 2xx)."""
    http, redirects = module["http"], 0
    while True:
        if url not in answers:
            return False
        status, location, body = answers[url]
        if 300 <= status < 400 and location and http.get("follow_redirects", True) and redirects < 10:
            redirects += 1
            url = urljoin(url, location)
            continue
        break
    if status not in (http.get("valid_status_codes") or range(200, 300)):
        return False
    if any(re.search(regex, body) for regex in http.get("fail_if_body_matches_regexp", [])):
        return False
    return all(re.search(regex, body) for regex in http.get("fail_if_body_not_matches_regexp", []))


def blackbox_dns(module, records):
    """The DNS prober's answer check on the answer records (as the exporter prints them)."""
    rules = module["dns"]["validate_answer_rrs"]
    regex = [r.replace("[[:space:]]", r"\s") for r in rules["fail_if_none_matches_regexp"]]
    every = [r.replace("[[:space:]]", r"\s") for r in rules["fail_if_not_matches_regexp"]]
    return any(re.search(r, rr) for r in regex for rr in records) and all(re.search(r, rr) for r in every for rr in records)


def sign_in_chain(host):
    """What Traefik's forward authentication and Authentik answer someone who is not signed in."""
    start = f"https://{host}/outpost.goauthentik.io/start?rd=https://{host}/"
    authorize = "https://auth.doku-lab.net/application/o/authorize/?client_id=synthetic&redirect_uri=x"
    flow = "https://auth.doku-lab.net/if/flow/default-authentication-flow/?next=x"
    return {f"https://{host}/": (302, start, ""), start: (302, authorize, ""),
            authorize: (302, "/flows/-/default/authentication/?next=x", ""),
            "https://auth.doku-lab.net/flows/-/default/authentication/?next=x": (302, flow, ""),
            flow: (200, None, '<html><body><ak-flow-executor flowSlug="default-authentication-flow"></ak-flow-executor></body></html>')}


def module_behaviour(modules, dns_modules, dns, by_host):
    hubble, grafana = "hubble" + DOMAIN, "grafana" + DOMAIN
    chain = sign_in_chain(hubble)
    # Quiet on the expected sign-in redirect; the same answer under a deliberately wrong expectation (page) fails.
    assert by_host[hubble]["access"] == "sign-in" and blackbox_http(modules["sign_in"], chain, f"https://{hubble}/")
    assert not blackbox_http(modules["page"], chain, f"https://{hubble}/"), "a page that ends on the sign-in is not the page"
    # A sign-in name that suddenly serves the application to anyone (forward authentication lost): fails.
    open_app = {f"https://{hubble}/": (200, None, "<html>Hubble UI</html>")}
    assert not blackbox_http(modules["sign_in"], open_app, f"https://{hubble}/")
    # A page with its own login (OpenID Connect client): / redirects within the application, then the page.
    own = {f"https://{grafana}/": (302, "/login", ""), f"https://{grafana}/login": (200, None, "<html>Sign in with Authentik</html>")}
    assert blackbox_http(modules["page"], own, f"https://{grafana}/") and not blackbox_http(modules["sign_in"], own, f"https://{grafana}/")
    # A loop fails both, and so does no answer (connection or certificate).
    loop = {f"https://{grafana}/": (302, f"https://{grafana}/", "")}
    assert not blackbox_http(modules["page"], loop, f"https://{grafana}/") and not blackbox_http(modules["sign_in"], loop, f"https://{grafana}/")
    assert not blackbox_http(modules["page"], {}, f"https://{grafana}/")
    # Machine paths: the application's 200 or 401 passes; a redirect (to a sign-in above all) fails.
    api = f"https://git{DOMAIN}/v2/"
    assert blackbox_http(modules["machine"], {api: (401, None, '{"errors":[]}')}, api)
    assert not blackbox_http(modules["machine"], {api: (302, f"https://git{DOMAIN}/outpost.goauthentik.io/start", "")}, api)
    # Refusal: the write path's 404 or S3's 403 passes; a 200, or a redirect to a sign-in, fails.
    s3 = f"https://s3{DOMAIN}/"
    refusal = modules[probes.module_of(by_host["s3" + DOMAIN])]
    assert blackbox_http(refusal, {s3: (403, None, "<Error><Code>AccessDenied</Code></Error>")}, s3)
    assert not blackbox_http(refusal, {s3: (200, None, "")}, s3)
    assert not blackbox_http(refusal, {s3: (302, "https://auth.doku-lab.net/", "")}, s3)
    assert not blackbox_http(refusal, {s3: (404, None, "404 page not found")}, s3), "the edge's 404: the route is lost"
    write = f"https://metrics{DOMAIN}/api/v1/write"
    metrics = modules[probes.module_of(by_host["metrics" + DOMAIN])]
    assert not blackbox_http(metrics, {write: (404, None, "404 page not found")}, write), "the edge without the write route"
    assert not blackbox_http(metrics, {write: (502, None, "Bad Gateway")}, write), "the edge with VictoriaMetrics down"
    # Logs (#319): Loki's 400 for a POST without a body passes; the edge's 404 (Loki's own answer to a GET) and a 502 fail.
    push = f"https://logs{DOMAIN}/loki/api/v1/push"
    logs = modules[probes.module_of(by_host["logs" + DOMAIN])]
    assert blackbox_http(logs, {push: (400, None, "error parsing push request")}, push)
    assert not blackbox_http(logs, {push: (404, None, "404 page not found")}, push), "the edge without the push route"
    assert not blackbox_http(logs, {push: (502, None, "Bad Gateway")}, push), "the edge with Loki down"
    # DNS: exactly the declared answer.
    target = next(t for t in dns if t["labels"]["host"] == "git" + DOMAIN)
    module = dns_modules[target["module"]]
    assert blackbox_dns(module, ["git.doku-lab.net.\t60\tIN\tA\t192.168.0.21"])
    assert not blackbox_dns(module, ["git.doku-lab.net.\t300\tIN\tA\t104.21.80.1"]), "a public answer"
    assert not blackbox_dns(module, ["git.doku-lab.net.\t60\tIN\tA\t192.168.0.45"]), "the other front door"
    assert not blackbox_dns(module, ["git.doku-lab.net.\t60\tIN\tA\t192.168.0.21", "git.doku-lab.net.\t60\tIN\tA\t192.168.0.211"]), "a second answer"
    assert not blackbox_dns(module, [])


# ── The rules on synthetic series ─────────────────────────────────────────────────────────────────────────

START, END = 1_796_700_000, 1_796_700_000 + 3 * 3600


def probe_series(http, dns, failing=(), dns_failing=(), status=200, slow=(), certificate_days=60):
    """The series of every access probe over three hours: those of `failing` jobs fail from the first hour with the
    given status; `slow` jobs take 4 s; certificates end in certificate_days."""
    series = []
    for t in http + dns:
        labels = {"job": f"integrations/blackbox/{t['name']}", "instance": f"prometheus.exporter.blackbox.{'access' if t in http else 'access_dns'}",
                  **t["labels"]}
        down = t["name"] in failing or t["name"] in dns_failing

        def ok(at, down=down):
            return 0.0 if down and at >= START + 3600 else 1.0
        series.append(obs.series_of(START, END, {"__name__": "probe_success", **labels}, ok, step=60))
        if t in http:
            series.append(obs.series_of(START, END, {"__name__": "probe_http_status_code", **labels},
                                        lambda at, down=down: float(status) if down and at >= START + 3600 else 200.0, step=60))
            series.append(obs.series_of(START, END, {"__name__": "probe_duration_seconds", **labels}, 4.0 if t["name"] in slow else 0.3, step=60))
            if labels["host"].endswith(DOMAIN) and labels["door"] != "direct":
                series.append(obs.series_of(START, END, {"__name__": "probe_ssl_earliest_cert_expiry", **labels}, END + certificate_days * 86400.0, step=60))
    return series


def door(name, up):
    job = {"edge": "edge-shared-address", "cluster": "cluster-ingress", "dns": "dns-shared-address"}[name]
    return obs.series_of(START, END, {"__name__": "probe_success", "job": f"integrations/blackbox/{job}", "instance": "prometheus.exporter.blackbox.net"},
                         lambda at: 1.0 if up or at < START + 3600 else 0.0, step=60)


def alerts(rules, series):
    """The alerts firing at END, as Alertmanager receives them (labels with alertname and severity)."""
    found = []
    for rule in rules:
        for key in obs.firing(rule, series, END) or ():
            found.append({**dict(key), "alertname": rule["alert"], **rule["labels"]})
    return found


def delivered(found, inhibit):
    """What reaches the channel. Alertmanager's inhibitor caches every alert matching a rule's source matchers, held
    or not (inhibit/inhibit.go, processAlert); its documentation does not say so, so a cause must also give one alert
    when an inhibited alert inhibits nothing (strict). Both are asserted equal by the scenarios."""
    held = obs.inhibited(found, inhibit)
    loose = [a for a in found if a not in held]
    # Strict: a target is held only by a source that is itself delivered.
    strict = [t for t in found if t in loose or not obs.inhibited(loose + [t], inhibit)]
    assert [a["alertname"] for a in strict] == [a["alertname"] for a in loose], (
        "a cause holds its consequences only through an inhibited alert", [a["alertname"] for a in strict])
    return loose


def rules_behaviour(http, dns, by_host):
    groups = yaml.safe_load((OBS / "alerts.yml").read_text())["groups"]
    rules = [r for g in groups if g["name"] in ("accessibility", "probes") for r in g["rules"]]
    by_name = {r["alert"]: r for r in rules}
    access = [r for g in groups if g["name"] == "accessibility" for r in g["rules"]]
    assert {r["alert"] for r in access} == {"AccessNotAsDeclared", "AuthentikSignInUnavailable", "AccessCertificateExpiring",
                                            "AccessDnsAnswerChanged", "AccessSlow"}
    alerting = yaml.safe_load(obs.render_vm("alertmanager.yml.j2"))
    inhibit = alerting["inhibit_rules"]
    daily = next(r for r in alerting["route"]["routes"] if "AccessSlow" in r["matchers"][0])
    assert daily["repeat_interval"] == "24h" and set(re.search(r'"([^"]+)"', daily["matchers"][0]).group(1).split("|")) == {
        "AccessCertificateExpiring", "AccessDnsAnswerChanged", "AccessSlow"}, "warnings that last: once a day"
    assert by_name["AccessNotAsDeclared"]["labels"]["severity"] == "warning" and by_name["ClusterIngressDown"]["labels"]["severity"] == "critical"
    # The validation guest scraped (#319: ValidationGuestDown also fires when its series is missing).
    guest = obs.series_of(START, END, {"__name__": "up", "job": "validation-guest", "instance": "validation-01"}, lambda at: 1.0, step=60)
    healthy = [door("edge", True), door("cluster", True), door("dns", True), guest]

    def names_of(found, alertname):
        return sorted(a.get("host", a.get("door", "")) + a.get("path", "") for a in found if a["alertname"] == alertname)

    # Every name as declared (sign-in names redirecting to the sign-in included): nothing fires.
    assert alerts(rules, probe_series(http, dns) + healthy) == []
    # No series of the validation guest at all (its scrape not deployed): ValidationGuestDown fires (#319).
    assert [a["alertname"] for a in alerts(rules, probe_series(http, dns) + healthy[:-1])] == ["ValidationGuestDown"]
    # A deliberately wrong answer on one name: one alert, for it alone, with the status it gave.
    wiki = next(t for t in http if t["labels"]["host"] == "wiki" + DOMAIN and t["labels"]["access"] == "page")
    found = alerts(rules, probe_series(http, dns, failing={wiki["name"]}, status=200) + healthy)
    assert names_of(found, "AccessNotAsDeclared") == ["wiki.doku-lab.net/"] and len(found) == 1, found
    value = obs.PromQL(by_name["AccessNotAsDeclared"]["expr"]).evaluate(probe_series(http, dns, failing={wiki["name"]}) + healthy, END)
    assert [v for _, v in value] == [200.0], "the alert's value is the status the name answered"
    wiki_instance = "prometheus.exporter.blackbox.access"
    # The edge down: every name behind it fails (no answer), Authentik's sign-in with them; delivered: EdgeDown alone.
    edge = {t["name"] for t in http + dns if t["labels"]["door"] == "edge" and t["labels"]["check"] == "http"}
    found = alerts(rules, probe_series(http, dns, failing=edge, status=0) + [door("edge", False), door("cluster", True), door("dns", True), guest])
    assert len(names_of(found, "AccessNotAsDeclared")) == len(edge) > 20 and names_of(found, "AuthentikSignInUnavailable"), found
    assert [a["alertname"] for a in delivered(found, inhibit)] == ["EdgeDown"], [a["alertname"] for a in delivered(found, inhibit)]
    # Transitive: with the edge down the cluster's sign-in names fail too (their chain ends at auth.doku-lab.net, through
    # the edge); held by EdgeDown directly, so still one alert under the strict reading (delivered() checks both).
    cluster_sign_in = {t["name"] for t in http if t["labels"]["door"] == "cluster" and t["labels"]["access"] == "sign-in"}
    assert cluster_sign_in, "some sign-in names are behind the cluster's door"
    found = alerts(rules, probe_series(http, dns, failing=edge | cluster_sign_in, status=0) + [door("edge", False), door("cluster", True), door("dns", True), guest])
    assert {a["host"] + a["path"] for a in found if a.get("door") == "cluster"} == {
        t["labels"]["host"] + t["labels"]["path"] for t in http if t["name"] in cluster_sign_in}
    assert [a["alertname"] for a in delivered(found, inhibit)] == ["EdgeDown"]
    # A door down never holds a changed DNS answer (the DNS probes go through no door).
    behind = {name: next(t for t in dns if t["labels"]["door"] == name) for name in ("edge", "cluster")}
    every_http = {t["name"] for t in http}
    found = alerts(rules, probe_series(http, dns, failing=every_http, dns_failing={t["name"] for t in behind.values()}, status=0)
                   + [door("edge", False), door("cluster", False), door("dns", True), guest])
    assert sorted(a["door"] for a in delivered(found, inhibit) if a["alertname"] == "AccessDnsAnswerChanged") == ["cluster", "edge"]
    # The cluster's ingress down: ClusterIngressDown alone.
    cluster = {t["name"] for t in http if t["labels"]["door"] == "cluster"}
    found = alerts(rules, probe_series(http, dns, failing=cluster, status=0) + [door("edge", True), door("cluster", False), door("dns", True), guest])
    assert len(found) > 10 and [a["alertname"] for a in delivered(found, inhibit)] == ["ClusterIngressDown"]
    # The LAN's DNS down: nothing resolves; LanDnsDown alone.
    everything = {t["name"] for t in http}
    found = alerts(rules, probe_series(http, dns, failing=everything, dns_failing={t["name"] for t in dns}, status=0)
                   + [door("edge", True), door("cluster", True), door("dns", False), guest])
    assert [a["alertname"] for a in delivered(found, inhibit)] == ["LanDnsDown"]
    # Authentik's sign-in gone: every sign-in name fails with it; delivered: AuthentikSignInUnavailable (and nothing per name).
    sign_in = {t["name"] for t in http if t["labels"]["access"] == "sign-in"}
    found = alerts(rules, probe_series(http, dns, failing=sign_in, status=502) + healthy)
    assert len(names_of(found, "AccessNotAsDeclared")) == len(sign_in) >= 4
    assert [a["alertname"] for a in delivered(found, inhibit)] == ["AuthentikSignInUnavailable"]
    # Authentik down: its sign-in page and its own machine paths (health, OpenID discovery) fail with every sign-in name;
    # one delivered alert.
    auth = {t["name"] for t in http if t["labels"]["host"] == "auth" + DOMAIN}
    assert len(auth) >= 3
    found = alerts(rules, probe_series(http, dns, failing=sign_in | auth, status=502) + healthy)
    assert {a["access"] for a in found if a["alertname"] == "AccessNotAsDeclared"} == {"sign-in", "machine"}
    assert [a["alertname"] for a in delivered(found, inhibit)] == ["AuthentikSignInUnavailable"]
    # A monitored host down (pve-core, down today): its page and API fail; HostSilent and ProxmoxHostSilent fire for it;
    # the host's alerts only, nothing per access probe. Another name failing at the same time is not held.
    core = {t["name"] for t in http if t["labels"]["host"] == "pve-core" + DOMAIN}
    assert len(core) == 2 and all(t["labels"].get("monitored") == "pve-core" for t in http if t["name"] in core)
    host_alerts = [{"alertname": name, "severity": "critical", "instance": "pve-core"} for name in ("HostSilent", "ProxmoxHostSilent")]
    found = alerts(rules, probe_series(http, dns, failing=core | {wiki["name"]}, status=0) + healthy)
    assert sorted(a["instance"] for a in found if a["alertname"] == "AccessNotAsDeclared") == sorted(["pve-core", "pve-core", wiki_instance])
    assert sorted(a["alertname"] + a.get("host", "") for a in delivered(found + host_alerts, inhibit)) == [
        "AccessNotAsDeclaredwiki.doku-lab.net", "HostSilent", "ProxmoxHostSilent"]
    # Each host alert alone is enough; another host's silence holds nothing of pve-core's.
    for one in host_alerts:
        assert sorted(a["alertname"] for a in delivered(found + [one], inhibit)) == ["AccessNotAsDeclared", one["alertname"]]
    other = [{"alertname": "ProxmoxHostSilent", "severity": "critical", "instance": "pve-infra"}]
    assert [a["alertname"] for a in delivered(found + other, inhibit)].count("AccessNotAsDeclared") == 3
    # One DNS answer changed: one warning, for that name.
    git = next(t for t in dns if t["labels"]["host"] == "git" + DOMAIN)
    found = alerts(rules, probe_series(http, dns, dns_failing={git["name"]}) + healthy)
    assert names_of(found, "AccessDnsAnswerChanged") == ["git.doku-lab.net"] and len(found) == 1
    # Certificates ending in 10 days: one alert per front door, not one per name; the edge's is EdgeCertificateExpiring's.
    found = alerts(rules, probe_series(http, dns, certificate_days=10) + healthy)
    assert names_of(found, "AccessCertificateExpiring") == ["cluster", "edge"], found
    # A sign-in chain ends on auth.doku-lab.net's certificate (the edge's), whatever its door: not counted. Only the
    # sign-in probes' certificates ending: nothing fires.
    short = obs.PromQL(by_name["AccessCertificateExpiring"]["expr"])
    certificate = "probe_ssl_earliest_cert_expiry"
    mixed = [x for x in probe_series(http, dns) if x[0]["__name__"] != certificate or x[0]["access"] != "sign-in"]
    mixed += [x for x in probe_series(http, dns, certificate_days=10) if x[0]["__name__"] == certificate and x[0]["access"] == "sign-in"]
    assert short.evaluate(mixed, END) == [], "sign-in chains do not count"
    edge_certificate = {"alertname": "EdgeCertificateExpiring", "severity": "warning", "instance": "infra-edge-01"}
    assert [a.get("door") for a in delivered(found + [edge_certificate], inhibit) if a["alertname"] == "AccessCertificateExpiring"] == ["cluster"]
    # Slow but as declared: one warning; a probe that fails is AccessNotAsDeclared's, not also slow.
    grafana = next(t for t in http if t["labels"]["host"] == "grafana" + DOMAIN and t["labels"]["access"] == "page")
    found = alerts(rules, probe_series(http, dns, slow={grafana["name"], wiki["name"]}, failing={wiki["name"]}) + healthy)
    assert names_of(found, "AccessSlow") == ["grafana.doku-lab.net/"] and names_of(found, "AccessNotAsDeclared") == ["wiki.doku-lab.net/"]
    # Retired and not-operational names have no series at all: nothing can fire for them.
    assert not [t for t in http + dns if by_host[t["labels"]["host"]]["access"] in probes.NOT_PROBED]


# ── The board and the Homepage card ───────────────────────────────────────────────────────────────────────

def board_and_card(by_host):
    board = json.loads((OBS / "dashboards/accessibility.json").read_text())
    assert board["uid"] == "accessibility" and board["title"].startswith("Accessibility")
    text = next(p for p in board["panels"] if p["type"] == "text")["options"]["content"]
    for host, n in by_host.items():
        if n["access"] in probes.NOT_PROBED:
            assert f"`{host}` ({n['access']}" in text, f"{host}: listed as not probed on the board"
    for panel in board["panels"]:
        for target in panel.get("targets", []):
            obs.PromQL(target["expr"])  # every query parses
            for metric in re.findall(r"\bprobe_[a-z_]+", target["expr"]):
                assert metric in ("probe_success", "probe_http_status_code", "probe_http_redirects", "probe_duration_seconds",
                                  "probe_ssl_earliest_cert_expiry"), metric
    # "As declared" over both kinds: green only at all of them, red below, red at 0 of 0 (no series).
    stat = next(p for p in board["panels"] if p["title"] == "As declared (HTTP and DNS)")
    steps = stat["fieldConfig"]["defaults"]["thresholds"]["steps"]

    def colour(value):
        return [step["color"] for step in steps if step["value"] is None or value >= step["value"]][-1]
    share = obs.PromQL(stat["targets"][0]["expr"])
    for passing, total, expected in ((3, 3, "green"), (2, 3, "red"), (0, 0, "red"), (0, 2, "red")):
        series = [({"__name__": "probe_success", "check": "http" if i % 2 else "dns", "job": f"j{i}"}, [(END, 1.0 if i < passing else 0.0)])
                  for i in range(total)]
        values = [v for _, v in share.evaluate(series, END)]
        assert len(values) == 1 and colour(values[0]) == expected, (passing, total, values)
    # Linked from Homepage: the Accessibility card opens the board; its status line counts the probes as declared.
    cards = integration.cards()
    card = cards["accessibility-service"]
    assert card["href"] == "https://grafana.doku-lab.net/d/accessibility"
    health, _ = integration.card_tables()
    sources = json.loads((HOMEPAGE / "metrics/sources.json").read_text())["services"]
    assert health["accessibility-service"] == "access" and sources["access"] == {"label": "Accessibility", "kind": "probes"}
    server = load("homelab_metrics_access", HOMEPAGE / "metrics/server.py")
    state = server.probes_state(sources["access"], {"git": True, "git-v2": False, "home": True})
    assert state == {"label": "Accessibility", "kind": "hosts", "verb": "as declared", "online": False, "reporting": 2, "total": 3,
                     "missing": ["git-v2"]}
    assert server.probes_state(sources["access"], {})["online"] is False, "no series is not a healthy platform"
    # Both kinds count: "N of M as declared" over the HTTP and the DNS probes; a DNS probe failing shows by its name.
    answers = [{"metric": {"job": "integrations/blackbox/access-home"}, "value": [0, "1"]},
               {"metric": {"job": "integrations/blackbox/dns-home"}, "value": [0, "0"]}]
    server.prom = lambda base, query: answers if 'check=~"http|dns"' in query else []
    state = server.check_probes(sources["access"], "http://synthetic")
    assert (state["reporting"], state["total"], state["missing"], state["online"]) == (1, 2, ["dns-home"], False), state
    answers[1]["value"] = [0, "1"]
    assert server.check_probes(sources["access"], "http://synthetic")["online"] is True
    script = (HOMEPAGE / "config/custom.js").read_text()
    assert '" of " + check.total + " " + (check.verb' in script and 'check.verb === "as declared" ? " not as declared"' in script
    assert "probes" in (HOMEPAGE / "metrics/server.py").read_text().split("def collect_services")[1]


def main():
    names = probes.declarations()
    by_host = declaration(names)
    consistency_self_test(by_host, collect())
    modules, dns_modules, http, dns = probe_config(names, by_host)
    module_behaviour(modules, dns_modules, dns, by_host)
    rules_behaviour(http, dns, by_host)
    board_and_card(by_host)
    counts = {a: sum(1 for n in names if n["access"] == a) for a in probes.PROBED + probes.NOT_PROBED}
    print(f"PASS: {len(names)} names declared ({', '.join(f'{v} {k}' for k, v in counts.items())}); catalog, Homepage, DNS, routes "
          f"and Authentik agree; {len(http)} HTTP and {len(dns)} DNS probes derived, no credential, certificates verified; an expected "
          "sign-in passes and a wrong expectation fails; quiet when as declared, one alert per cause (edge, ingress, DNS, Authentik), "
          "one certificate alert per front door; the board and the Homepage card")


if __name__ == "__main__":
    main()
