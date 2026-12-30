#!/usr/bin/env python3
"""Edge proxy pair (ADR-020, TASK-042): the role, its routes from Git, the DNS answers and the Make guards. Offline."""
import ipaddress
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_container_module  # noqa: E402
ROLE = ROOT / "ansible/roles/edge_proxy"
SHARED = "192.168.0.21"
CLUSTER = "192.168.0.45"
TOKEN = "synthetic-" + "a" * 30  # shape of a token, not one
# Garage's administration interface (#777): the admin API endpoints the code of web admin 0.2.2 (built into Garage
# 2.6.0, TrueNAS catalog app 1.3.0) calls, read from its source (client.GET/POST("/v2/...") in src/, tag v0.2.2 of
# git.deuxfleurs.fr/Deuxfleurs/garage-webadmin, 2026-12-22). 38 of the API's 51 paths; not called: /check, /health,
# /metrics, GetBlockInfo, GetWorkerInfo, ImportKey, InspectObject, ListBlockErrors, ListBucketsInfo, ListKeysInfo,
# PurgeBlocks, RetryBlockResync, RevertClusterLayout.
GARAGE_WEBADMIN_CALLS = """AddBucketAlias AllowBucketKey ApplyClusterLayout CleanupIncompleteUploads ClusterLayoutSkipDeadNodes
    ConnectClusterNodes CreateAdminToken CreateBucket CreateKey CreateMetadataSnapshot DeleteAdminToken DeleteBucket DeleteKey
    DenyBucketKey GetAdminTokenInfo GetBucketInfo GetClusterHealth GetClusterLayout GetClusterLayoutHistory GetClusterStatistics
    GetClusterStatus GetCurrentAdminTokenInfo GetKeyInfo GetNodeInfo GetNodeStatistics GetWorkerVariable LaunchRepairOperation
    ListAdminTokens ListBuckets ListKeys ListWorkers PreviewClusterLayoutChanges RemoveBucketAlias SetWorkerVariable
    UpdateAdminToken UpdateBucket UpdateClusterLayout UpdateKey""".split()
# What Garage's admin port serves as the interface itself (src/api/admin/webadmin.rs, is_webadmin_path, v2.6.0).
GARAGE_WEBADMIN_STATIC = ["/", "/favicon.ico", "/favicon.svg", "/ui/*"]


def rule_matches(rule, host, path):
    """Whether a rendered router rule of the forms this role writes (Host, Path, PathPrefix, !PathRegexp, && and ||)
    matches. A !PathRegexp is one of the name's refusals: the rule matches no path the expression is found in."""
    clauses = re.findall(r"(!?)(Host|PathRegexp|PathPrefix|Path)\(`([^`]*)`\)", rule)
    assert re.sub(r"!?(Host|PathRegexp|PathPrefix|Path)\(`[^`]*`\)|&&|\|\||[() ]", "", rule) == "", f"a rule this matcher cannot read: {rule}"
    assert all((kind == "PathRegexp") == (negated == "!") for negated, kind, _ in clauses), f"a regular expression is only ever a refusal: {rule}"
    refused = [v for _, k, v in clauses if k == "PathRegexp"]
    assert not refused or "||" not in rule, f"a refusal beside alternatives is not modelled: {rule}"
    hosts = [v for _, k, v in clauses if k == "Host"]
    paths = [(k, v) for _, k, v in clauses if k in ("Path", "PathPrefix")]
    return (hosts == [host] and (not paths or any(path == v if k == "Path" else path.startswith(v) for k, v in paths))
            and not any(re.search(expression, path) for expression in refused))


def render(name, **extra):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.filters["to_json"] = json.dumps
    env.filters["urlsplit"] = lambda url, part: getattr(urlsplit(url), part)
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values.update(yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text()))
    values.update({"edge_service_address": SHARED, "edge_cloudflare_token": TOKEN, "inventory_hostname": "infra-edge-02",
                   "ansible_host": "192.168.0.73", "edge_peers": ["192.168.0.72"],
                   "ansible_facts": {"default_ipv4": {"interface": "eth0"}}}, **extra)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**values)


def main():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    # The strict module (WP #354): a mount point or device added on the host still shows in a plan.
    assert_container_module(ROOT / "terraform/stacks/edge", "edge", "lxc-container", "the edge pair has no host mounts")
    assert defaults["edge_traefik_version"].startswith("3.") and len(defaults["edge_traefik_sha256"]) == 64
    assert "lookup('ansible.builtin.env', 'CLOUDFLARE_API_TOKEN')" in defaults["edge_cloudflare_token"], "the token is never in Git"
    assert defaults["edge_service_address"] == "", "the shared address comes from the inventory"
    dns_defaults = yaml.safe_load((ROOT / "ansible/roles/adguard_home/defaults/main.yml").read_text())
    assert defaults["edge_vrrp_router_id"] != dns_defaults["adguard_vrrp_router_id"], "two pairs on one LAN, two router ids"
    assert defaults["edge_internal_port"] != 9100, "9100 is node_exporter's"

    # The sites: unique names, a backend outside k3s each, and exactly the names DNS answers with the shared address.
    sites = yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]
    names = [s["name"] for s in sites]
    assert len(names) == len(set(names)) >= 16
    cluster_addresses = {f"192.168.0.{n}" for n in range(40, 46)}
    for site in sites:
        backend = urlsplit(site["backend"])
        assert backend.scheme in ("http", "https") and backend.port, site
        assert backend.hostname.startswith("192.168.0.") and backend.hostname not in cluster_addresses, f"{site['name']}: the edge never forwards to the cluster"
        assert site.get("tls") in (None, "insecure", "pve") and (site.get("tls") is None or backend.scheme == "https"), site
        assert set(site) <= {"name", "backend", "tls", "lan_only", "hsts", "paths", "path", "sources", "allow", "authentik", "refuse"}, site
        assert not (site.get("lan_only") and "sources" in site), f"{site['name']}: the whole LAN or named callers, not both"
        assert site.get("authentik") in (None, True) and (not site.get("authentik") or site.get("lan_only")), f"{site['name']}: Authentik's sign-in is for the LAN only"
        assert "allow" not in site or not ({"path", "paths"} & set(site)), f"{site['name']}: allow, path and paths do not combine"
        assert all(p.startswith("/") and "*" not in p.removesuffix("/*") for p in site.get("allow", [])) and len(set(site.get("allow", []))) == len(site.get("allow", [])), site["name"]
        for path in site.get("paths", []):
            part = urlsplit(path["backend"])
            assert path["prefix"].startswith("/") and not path["prefix"].endswith("/") and set(path) <= {"prefix", "backend", "strip"}, path
            assert part.hostname.startswith("192.168.0.") and part.hostname not in cluster_addresses and part.port, path
    assert "media" not in names, "media.doku-lab.net is checked by Authentik and moves with it"
    for name in ("grafana", "auth", "phase", "vault", "pfsense", "switch", "homeassistant", "jellyfin", "seerr", "pve-management", "pve-core", "pve-compute", "pve-lab", "pbs"):
        assert next(s for s in sites if s["name"] == name).get("lan_only") is True, f"{name} is for the LAN only"
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    at_edge = {d.removesuffix(".doku-lab.net") for d, a in rewrites.items() if a == SHARED}
    # #1115: pve-infra left the cluster: no route, no DNS answer, its address no backend and no host that may push.
    edge_vars = yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())
    assert "pve-infra" not in names and "pve-infra.doku-lab.net" not in rewrites
    assert not [s for s in sites if "192.168.0.12:" in str(s)] and "192.168.0.12/32" not in edge_vars["edge_managed_hosts"]
    assert at_edge == set(names), f"DNS and the edge disagree: {sorted(at_edge ^ set(names))}"
    for name in ("argocd", "netbox", "home", "hubble", "media"):
        assert rewrites[f"{name}.doku-lab.net"] == CLUSTER, f"{name} is served in k3s"

    # Routes: one router and one service per site, the middlewares it asks for, the backend's certificate checked as declared.
    routes = yaml.safe_load(render("sites.yml.j2"))["http"]
    parts = {f"{s['name']}-{p['prefix'].strip('/')}": (s, p) for s in sites for p in s.get("paths", [])}
    sign_ins = {f"{s['name']}-outpost" for s in sites if s.get("authentik")}
    assert set(routes["routers"]) == set(routes["services"]) == set(names) | set(parts) | sign_ins
    for slug, (site, path) in parts.items():
        router = routes["routers"][slug]
        assert router["rule"] == f"Host(`{site['name']}.doku-lab.net`) && (Path(`{path['prefix']}`) || PathPrefix(`{path['prefix']}/`))", slug
        assert router["service"] == slug and routes["services"][slug]["loadBalancer"]["servers"] == [{"url": path["backend"]}]
        assert router.get("middlewares", []) == (["lan-only"] if site.get("lan_only") else []) + ([f"{slug}-strip"] if path.get("strip") else []) + (["hsts"] if site.get("hsts") else [])
        if path.get("strip"):
            assert routes["middlewares"][f"{slug}-strip"] == {"stripPrefix": {"prefixes": [path["prefix"]]}}
    # The write paths of metrics and logs: one exact path each, for the managed hosts only. Nothing to read there.
    for name, path, port in (("metrics", "/api/v1/write", 8428), ("logs", "/loki/api/v1/push", 3100)):
        site = next(s for s in sites if s["name"] == name)
        assert site["path"] == path and site["backend"] == f"http://192.168.0.55:{port}" and "lan_only" not in site
        assert "192.168.0.0/24" not in site["sources"] and "192.168.0.40/29" in site["sources"] and "192.168.0.10/31" in site["sources"]
        # The slots of the disposable-VM workflow (TASK-058, 192.168.0.241-.244) write too; the DHCP pool does not.
        assert "192.168.0.240/29" in site["sources"]
        allowed = [ipaddress.ip_network(cidr) for cidr in site["sources"]]
        assert all(any(ipaddress.ip_address(f"192.168.0.{n}") in net for net in allowed) for n in range(241, 245))
        assert not any(ipaddress.ip_address(f"192.168.0.{n}") in net for n in range(100, 201) for net in allowed)
    # The secret store: the Console's frontend at the name, its API under /service without the prefix, LAN only.
    phase = next(s for s in sites if s["name"] == "phase")
    assert phase["lan_only"] is True and phase["backend"] == "http://192.168.0.38:3000"
    assert phase["paths"] == [{"prefix": "/service", "backend": "http://192.168.0.38:8000", "strip": True}]
    assert routes["middlewares"]["lan-only"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24"]
    for site in sites:
        router, service = routes["routers"][site["name"]], routes["services"][site["name"]]["loadBalancer"]
        rule = f"Host(`{site['name']}.doku-lab.net`)" + (f" && Path(`{site['path']}`)" if "path" in site else "")
        rule += "".join(f" && !PathRegexp(`{r}`)" for r in site.get("refuse", []))
        if "allow" in site:
            rule += " && (" + " || ".join(f"PathPrefix(`{p[:-1]}`)" if p.endswith("/*") else f"Path(`{p}`)" for p in site["allow"]) + ")"
        assert router["rule"] == rule and router["entryPoints"] == ["websecure"] and router["service"] == site["name"]
        wanted = (["lan-only"] if site.get("lan_only") else []) + ([f"{site['name']}-sources"] if "sources" in site else []) + (["authentik"] if site.get("authentik") else []) + (["hsts"] if site.get("hsts") else [])
        if "sources" in site:
            assert routes["middlewares"][f"{site['name']}-sources"] == {"ipAllowList": {"sourceRange": site["sources"]}}
        assert router.get("middlewares", []) == wanted, site["name"]
        assert service["servers"] == [{"url": site["backend"]}]
        if site.get("tls") == "pve":
            transport = routes["serversTransports"][site["name"]]
            assert service["serversTransport"] == site["name"] and transport["rootCAs"] == ["/etc/traefik/pve-ca.crt"]
            assert transport["serverName"] == urlsplit(site["backend"]).hostname and "insecureSkipVerify" not in transport
        elif site.get("tls") == "insecure":
            assert service["serversTransport"] == "insecure"
        else:
            assert "serversTransport" not in service
    assert routes["serversTransports"]["insecure"] == {"insecureSkipVerify": True}
    # Forward authentication (ADR-017) at the edge: one middleware asking Authentik's outpost, which receives the
    # session cookie and nothing else of the request; each such name's sign-in paths go to that outpost (tests/authentik.py).
    outpost = defaults["edge_authentik_outpost"]
    assert routes["middlewares"]["authentik"]["forwardAuth"] == {
        "address": f"{outpost}/outpost.goauthentik.io/auth/traefik", "trustForwardHeader": False, "authRequestHeaders": ["Cookie"]}
    for slug in sign_ins:
        name = slug.removesuffix("-outpost")
        assert routes["routers"][slug]["rule"] == f"Host(`{name}.doku-lab.net`) && PathPrefix(`/outpost.goauthentik.io/`)"
        assert routes["routers"][slug]["priority"] == 100000 and routes["routers"][slug]["middlewares"][0] == "lan-only"
        assert routes["services"][slug]["loadBalancer"]["servers"] == [{"url": outpost}]
    plain = yaml.safe_load(render("sites.yml.j2", edge_sites=[s for s in sites if not s.get("authentik")]))["http"]
    assert "authentik" not in plain["middlewares"], "no forward-authentication middleware without a site that asks for it"

    # Garage's administration interface (#777): its admin port, LAN only, behind Authentik, and only the paths the
    # interface loads and calls; the rest of the admin API (/metrics, /health, the endpoints it never calls) is not routed.
    garage = next(s for s in sites if s["name"] == "garage")
    assert garage["backend"] == "http://192.168.0.13:30190" and garage["lan_only"] is True and garage["authentik"] is True
    # The list compared with this test's own copy only keeps the two in step: what protects is the version pin below
    # (the list is read again at each upgrade) and the negative cases (the machine endpoints never match).
    assert garage["allow"] == GARAGE_WEBADMIN_STATIC + [f"/v2/{e}" for e in GARAGE_WEBADMIN_CALLS] and len(GARAGE_WEBADMIN_CALLS) == 38
    garage_app = (ROOT / "services/truenas/apps/garage.yaml").read_text()
    assert re.search(r"^version: 1\.3\.0$", garage_app, re.M), ("Garage's app changed version: read again the admin API calls of the web "
                                                                  "admin it ships, then update GARAGE_WEBADMIN_CALLS and the allow list")
    # rule_matches compares the request path as given. It relies on Traefik's own path sanitisation before routing
    # (dot segments resolved, percent-encoding decoded): a trailing slash, letter case, `..` and encodings are not
    # modelled here.
    host, rule = "garage.doku-lab.net", routes["routers"]["garage"]["rule"]
    for path in ("/", "/favicon.svg", "/ui/", "/ui/assets/index-abc.js", "/ui/buckets/1234", "/v2/GetClusterHealth", "/v2/ListBuckets", "/v2/UpdateKey"):
        assert rule_matches(rule, host, path), path
    for path in ("/metrics", "/health", "/check", "/v1/status", "/v2/", "/v2/InspectObject", "/v2/ImportKey", "/v2/PurgeBlocks",
                 "/v2/GetClusterHealthX", "/ui", "/favicon.icox", "/outpost.goauthentik.io/start"):
        assert not rule_matches(rule, host, path), f"{path} must not reach Garage's admin API through the name"
    assert rule_matches(routes["routers"]["garage-outpost"]["rule"], host, "/outpost.goauthentik.io/callback")
    assert not rule_matches(rule, "s3.doku-lab.net", "/ui/") and rule_matches(routes["routers"]["s3"]["rule"], "s3.doku-lab.net", "/bucket/key")
    # The forge (#1059): no source archive of a repository through the API, for anyone, whatever the spelling Forgejo
    # accepts (read live on 17.0.1: archive, tarball, zipball and bundle, repeated slashes, any letter case of owner and
    # repository; the route's own words only in lower case). Everything else of the name stays routed. Tried with the
    # proxy's own binary (3.7.20) on 2026-12-30: Traefik matches the decoded path (%61rchive is archive) with dot
    # segments resolved, and keeps an encoded slash (%2F) encoded, which Forgejo does not read as a separator either
    # (404). The live check after a deployment asks those spellings again (services/forgejo/README.md).
    git = next(s for s in sites if s["name"] == "git")
    assert set(git) == {"name", "backend", "refuse"} and git["refuse"] == ["^/+api/+v1/+repos/+[^/]+/+[^/]+/+(archive|tarball|zipball|bundle)/"]
    plain_routes = yaml.safe_load(render("sites.yml.j2", edge_sites=[{k: v for k, v in s.items() if k != "refuse"} for s in sites]))["http"]
    assert plain_routes["routers"]["git"]["rule"] == "Host(`git.doku-lab.net`)" and "# refuse:" not in render("sites.yml.j2", edge_sites=[s for s in sites if "refuse" not in s])
    assert render("sites.yml.j2").count("# refuse:") == sum("refuse" in s for s in sites) == 1
    for site in sites:
        for expression in site.get("refuse", []):
            # A refusal holds for the whole name: nothing else of the site may route around it, and a rule is quoted
            # in backticks. Anchored, so that it names one place of the path and not any path that mentions a word.
            assert not {"allow", "paths", "authentik"} & set(site), f"{site['name']}: refuse beside another router of the name is not written by the template"
            assert expression.startswith("^") and "`" not in expression and re.compile(expression), (site["name"], expression)
            # Traefik compiles Go RE2, this test Python's: what only Python accepts would make Traefik drop the
            # name's router (the whole name unrouted).
            assert not re.search(r"\(\?[=!<]|\\[1-9]", expression), f"{site['name']}: lookaround and backreferences are not RE2: {expression}"
    host, rule = "git.doku-lab.net", routes["routers"]["git"]["rule"]
    assert rule == "Host(`git.doku-lab.net`) && !PathRegexp(`^/+api/+v1/+repos/+[^/]+/+[^/]+/+(archive|tarball|zipball|bundle)/`)"
    for path in ("/api/v1/repos/Homelab/homelab-iac/archive/main.zip", "/api/v1/repos/Homelab/homelab-iac/archive/main.tar.gz",
                 "/api/v1/repos/Homelab/homelab-iac/archive/main.bundle", "/api/v1/repos/homelab/HOMELAB-IAC/archive/v1.0.zip",
                 "/api/v1/repos/Homelab/homelab-iac/tarball/main", "/api/v1/repos/Homelab/homelab-iac/zipball/main",
                 "/api/v1/repos/Homelab/homelab-iac/bundle/main", "/api/v1/repos/Homelab/homelab-iac//bundle/main",
                 "/api/v1/repos/Homelab/homelab-iac//archive/main.zip", "/api/v1//repos/Homelab/homelab-iac/archive/main.zip",
                 "//api/v1/repos/Homelab/homelab-iac/archive/main.zip", "/api/v1/repos/Homelab/homelab-iac/archive/main.zip/",
                 "/api/v1/repos/a/archive/archive/x.zip", "/api/v1/repos/Homelab/homelab-iac/archive/feature/branch.zip"):
        assert not rule_matches(rule, host, path), f"{path} must not reach Forgejo through the name"
    for path in ("/", "/Homelab/homelab-iac", "/Homelab/homelab-iac.git/info/refs", "/Homelab/homelab-iac/git-upload-pack",
                 "/Homelab/homelab-iac/raw/branch/main/README.md", "/Homelab/homelab-iac/releases/download/v1/file.tar.gz",
                 "/Homelab/homelab-iac/archive/main.zip",  # the web address: Forgejo's own switch answers it (404)
                 "/api/v1/version", "/api/v1/repos/Homelab/homelab-iac", "/api/v1/repos/Homelab/homelab-iac/raw/README.md",
                 "/api/v1/repos/Homelab/homelab-iac/contents/archive/notes.md", "/api/v1/repos/Homelab/archive",
                 "/api/v1/repos/Homelab/archive/branches", "/api/v1/repos/Homelab/homelab-iac/archive",
                 "/api/v1/repos/Homelab/homelab-iac/releases", "/api/v1/repos/Homelab/homelab-iac/git/trees/main",
                 "/api/v1/repos/Homelab/homelab-iac/archived", "/api/v1/repos/search", "/api/v1/user/repos",
                 "/api/v1/repos/Homelab/homelab-iac/bundle", "/api/v1/repos/Homelab/bundle/branches", "/api/v1/repos/Homelab/homelab-iac/media/README.md",
                 "/api/packages/Homelab/pypi/simple/doku-netbox/", "/v2/", "/v2/homelab/ci-base/manifests/1.1.0",
                 "/api/actions/runner.v1.RunnerService/FetchTask", "/Homelab/homelab-iac/actions"):
        assert rule_matches(rule, host, path), f"{path} must stay routed"
    assert not rule_matches(rule, "cloud.doku-lab.net", "/") and rule_matches(routes["routers"]["cloud"]["rule"], "cloud.doku-lab.net", "/api/v1/repos/a/b/archive/x.zip")
    # The matcher itself: a refusal it cannot model fails, instead of being read as "no refusal".
    for unread in ("Host(`a.doku-lab.net`) && PathRegexp(`^/x`)", "Host(`a.doku-lab.net`) && (Path(`/a`) || Path(`/b`)) && !PathRegexp(`^/x`)"):
        try:
            rule_matches(unread, "a.doku-lab.net", "/a")
        except AssertionError:
            continue
        raise AssertionError(f"read without complaint: {unread}")
    s3 = next(s for s in sites if s["name"] == "s3")
    assert set(s3) == {"name", "backend", "lan_only"}, "the S3 endpoint carries no authentication middleware and no path filter"
    assert (ROOT / "keys/pve-management-root-ca.crt").read_text().startswith("-----BEGIN CERTIFICATE-----")

    # The proxy: HTTP redirected, the wildcard from Let's Encrypt by DNS-01, no dashboard, health and metrics apart.
    static = yaml.safe_load(render("traefik.yml.j2"))
    assert static["entryPoints"]["web"]["http"]["redirections"]["entryPoint"] == {"to": "websecure", "scheme": "https", "permanent": True}
    secure = static["entryPoints"]["websecure"]
    assert secure["address"] == ":443" and secure["http"]["tls"] == {"certResolver": "letsencrypt", "domains": [{"main": "*.doku-lab.net"}]}
    acme = static["certificatesResolvers"]["letsencrypt"]["acme"]
    assert acme["dnsChallenge"]["provider"] == "cloudflare" and acme["storage"] == "/var/lib/traefik/acme.json"
    assert acme["caServer"] == "https://acme-v02.api.letsencrypt.org/directory" and "email" not in acme, "no personal address in a public repository"
    assert "api" not in static and static["ping"] == {"entryPoint": "internal"} and static["metrics"]["prometheus"]["entryPoint"] == "internal"
    assert static["entryPoints"]["internal"]["address"] == ":8082"
    assert static["providers"]["file"] == {"directory": "/etc/traefik/dynamic", "watch": True}
    assert static["global"] == {"checkNewVersion": False, "sendAnonymousUsage": False}

    unit = render("traefik.service.j2")
    assert "User=traefik" in unit and "AmbientCapabilities=CAP_NET_BIND_SERVICE" in unit and "NoNewPrivileges=true" in unit
    assert "EnvironmentFile=/etc/traefik/traefik.env" in unit and "StateDirectoryMode=0700" in unit and TOKEN not in unit

    firewall = render("firewall.nft.j2")
    assert "policy drop;" in firewall and "tcp dport { 80, 443 } accept" in firewall
    assert "ip saddr 192.168.0.0/24 tcp dport { 22, 8082, 2000 } accept" in firewall
    assert "ip saddr { 192.168.0.72 } ip protocol vrrp accept" in firewall, "announcements only from the other container"

    # The shared address: unicast, a failing proxy loses its rank but a lone container keeps the address.
    shared = render("keepalived.conf.j2", edge_vrrp_priority=100)
    assert f"{SHARED}/24" in shared and "unicast_src_ip 192.168.0.73" in shared and "    192.168.0.72\n" in shared
    assert "state BACKUP" in shared and "priority 100" in shared and "virtual_router_id 21" in shared
    assert 'script "/usr/local/sbin/edge-answers"' in shared and "weight -60" in shared and "auth_pass" not in shared
    primary, standby = 150, 100
    assert primary - 60 < standby, "a primary whose proxy fails must rank below a healthy standby"

    # The public tunnel's connector: pinned, unprivileged, its token from the environment, started after the proxy.
    assert re.fullmatch(r"\d{4}\.\d+\.\d+", defaults["edge_cloudflared_version"]) and len(defaults["edge_cloudflared_sha256"]) == 64
    assert "lookup('ansible.builtin.env', 'CLOUDFLARE_TUNNEL_TOKEN')" in defaults["edge_tunnel_token"], "the tunnel's token is never in Git"
    connector = render("cloudflared.service.j2")
    assert "User=cloudflared" in connector and "CapabilityBoundingSet=\n" in connector and "NoNewPrivileges=true" in connector
    assert "ExecStart=/usr/local/bin/cloudflared tunnel --no-autoupdate --metrics 0.0.0.0:2000 run" in connector
    assert "EnvironmentFile=/etc/cloudflared/tunnel.env" in connector and "After=network-online.target traefik.service" in connector
    assert not (ROOT / "services/ingress/tunnel.yaml").exists(), "one place runs the connector: the edge pair, not the cluster"

    text = (ROLE / "tasks/main.yml").read_text()
    tasks = {t["name"]: t for t in yaml.safe_load(text)}
    order = list(tasks)
    for name in ("Check the inputs", "Write the DNS provider's token", "Write the tunnel's token"):
        assert tasks[name].get("no_log") is True, name
    assert tasks["Download the pinned release"]["ansible.builtin.get_url"]["checksum"] == "sha256:{{ edge_traefik_sha256 }}"
    assert tasks["Write the DNS provider's token"]["ansible.builtin.copy"]["mode"] == "0600"
    assert tasks["Write the tunnel's token"]["ansible.builtin.copy"]["mode"] == "0600"
    assert tasks["Download the pinned connector"]["ansible.builtin.get_url"]["checksum"] == "sha256:{{ edge_cloudflared_sha256 }}"
    assert order.index("Wait for the certificate") < order.index("Enable and start the connector")
    assert "--resolve edge-check.{{ edge_domain }}:443:127.0.0.1" in text and " -k" not in text, "the health check verifies the certificate"
    assert order.index("Write the health check of the shared address") < order.index("Wait for the certificate") < order.index("Enable and start keepalived"), \
        "a container takes the shared address only once it serves a certificate"
    play = yaml.safe_load((ROOT / "ansible/playbooks/configure-edge.yml").read_text())[0]
    assert play["serial"] == 1 and play["any_errors_fatal"] is True, "one container at a time, stop at the first failure"

    def make(*args, env=None):
        return subprocess.run(["make", *args], cwd=ROOT, capture_output=True, text=True,
                              env={k: v for k, v in {**os.environ, **(env or {})}.items() if k not in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_TUNNEL_TOKEN") or env})
    for target, variable in (("edge-plan", "EDGE_ALLOCATION_REVIEWED"), ("edge-apply", "EDGE_APPLY_APPROVED"), ("edge-configure", "EDGE_CONFIGURE_APPROVED")):
        refused = make(target)
        assert refused.returncode != 0 and variable in refused.stderr, target
    refused = make("edge-apply", "EDGE_APPLY_APPROVED=yes")
    assert refused.returncode != 0 and "EDGE_PLAN_SHA256" in refused.stderr
    refused = make("edge-configure", "EDGE_CONFIGURE_APPROVED=yes")
    assert refused.returncode != 0 and "CLOUDFLARE_API_TOKEN" in refused.stderr
    refused = make("edge-configure", "EDGE_CONFIGURE_APPROVED=yes", env={"CLOUDFLARE_API_TOKEN": TOKEN, "CLOUDFLARE_TUNNEL_TOKEN": ""})
    assert refused.returncode != 0 and "CLOUDFLARE_TUNNEL_TOKEN" in refused.stderr
    print(f"PASS: Traefik pinned, {len(sites)} sites outside k3s matching the DNS answers, certificate by DNS-01 with the token from the "
          "environment, firewall, shared address by keepalived, public tunnel connector, one container at a time, Make guards")


if __name__ == "__main__":
    main()
