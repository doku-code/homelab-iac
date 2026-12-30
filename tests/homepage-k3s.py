#!/usr/bin/env python3
"""Dashboard on k3s (TASK-027): render services/homepage, check the pod, the route behind Authentik, that cards,
widgets and data sources name each other consistently, that nothing personal is in Git, and exercise the
widget data API on canned data.

Needs `kubectl` (for kustomize); no cluster, Proxmox or network access.
"""
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/homepage"
HOST = "home.doku-lab.net"


def render():
    return [d for d in yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(DIR)], text=True)) if d]


def files():
    """The files Argo CD turns into the two ConfigMaps."""
    return sorted(p for p in [*DIR.glob("config/*"), *DIR.glob("metrics/*")] if p.is_file())


def config_digest():
    digest = hashlib.sha256()
    for path in files():
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:16]


def load_server():
    sys.dont_write_bytecode = True  # no __pycache__ beside the files of the ConfigMap
    spec = importlib.util.spec_from_file_location("homelab_metrics", DIR / "metrics/server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def recipe(target):
    text = (ROOT / "Makefile").read_text()
    return re.search(rf"^{re.escape(target)}:.*\n((?:\t.*\n)+)", text, re.M).group(1)


def manifests():
    objects = render()
    kinds = sorted(o["kind"] for o in objects)
    assert kinds == ["ConfigMap", "ConfigMap", "Deployment", "IngressRoute", "Middleware", "Middleware", "Middleware",
                     "Namespace", "Service"], kinds
    assert all(o["metadata"].get("namespace", "homepage") == "homepage" for o in objects)
    assert "Secret" not in kinds, "credentials and personal additions are written by make homepage-deploy, never from Git"
    (deployment,) = [o for o in objects if o["kind"] == "Deployment"]
    spec = deployment["spec"]
    assert spec["replicas"] == 1, "one replica"
    assert spec["strategy"] == {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}, \
        "the new pod first: a Recreate rollout waits on an old pod whose node is lost and leaves no dashboard"
    assert not any("persistentVolumeClaim" in v for v in spec["template"]["spec"]["volumes"]), \
        "a volume one pod holds at a time needs another strategy: read the rollout again"
    pod = spec["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False, "the dashboard gets no Kubernetes credentials"
    assert pod["securityContext"]["runAsNonRoot"] is True
    containers = {c["name"]: c for c in pod["containers"] + pod["initContainers"]}
    assert set(containers) == {"config", "homepage", "metrics"}
    for name, container in containers.items():
        assert re.search(r":v?\d+\.\d+\.\d+", container["image"]) and "latest" not in container["image"], f"{name}: pinned image"
        assert container["securityContext"]["allowPrivilegeEscalation"] is False and container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
        if name != "config":
            assert container["resources"]["limits"]["memory"] and container["resources"]["requests"]["memory"], name
    homepage = containers["homepage"]
    assert {"name": "HOMEPAGE_ALLOWED_HOSTS", "value": HOST} in homepage["env"]
    assert containers["metrics"]["envFrom"] == [{"secretRef": {"name": "homepage-metrics", "optional": True}}], "the page starts without any credential"
    # Homepage itself holds one credential, by its key from its own Secret (not the widget API's), optional (TASK-127).
    assert "envFrom" not in homepage and [e for e in homepage["env"] if "valueFrom" in e] == [
        {"name": "HOMEPAGE_VAR_PBS_TOKEN", "valueFrom": {"secretKeyRef": {"name": "homepage-widgets", "key": "PBS_TOKEN", "optional": True}}}]
    # ...and nothing else does: no other container (env, envFrom, any field) and no volume names that Secret.
    for name, container in containers.items():
        if name != "homepage":
            assert "homepage-widgets" not in json.dumps(container), f"{name}: the PBS token's Secret is Homepage's alone"
    assert "homepage-widgets" not in json.dumps(pod["volumes"]), "the PBS token's Secret is never mounted"
    assert json.dumps(homepage).count("homepage-widgets") == 1
    volumes = {v["name"]: v for v in pod["volumes"]}
    assert volumes["personal"]["secret"] == {"secretName": "homepage-personal", "optional": True}
    expected = config_digest()
    found = spec["template"]["metadata"]["annotations"]["homelab.doku-lab.net/config-digest"]
    assert found == expected, f"config/ or metrics/ changed: set config-digest in deployment.yaml to \"{expected}\" so the pod restarts"
    # No volume: the page has no background image any more (operator, 2026-11-27), so nothing of it is kept outside Git.
    assert not [v for v in spec["template"]["spec"]["volumes"] if "persistentVolumeClaim" in v]
    maps = {o["metadata"]["name"]: o for o in objects if o["kind"] == "ConfigMap"}
    assert set(maps["homepage-config"]["data"]) | set(maps["homepage-metrics"]["data"]) == {p.name for p in files()}
    ignored = subprocess.run(["git", "-C", str(ROOT), "check-ignore", *map(str, files())], capture_output=True, text=True).stdout.split()
    assert not ignored, f"ignored by Git, so Argo CD would not find them: {ignored}"
    return objects


def route(objects):
    middlewares = {o["metadata"]["name"]: o["spec"] for o in objects if o["kind"] == "Middleware"}
    assert middlewares["admin-lan"] == {"ipAllowList": {"sourceRange": ["192.168.0.0/24"]}}, "LAN only"
    assert middlewares["authentik"]["forwardAuth"]["address"].startswith("http://authentik-server.authentik.svc.cluster.local/outpost.goauthentik.io/")
    (ingress,) = [o for o in objects if o["kind"] == "IngressRoute"]
    assert ingress["spec"]["entryPoints"] == ["websecure"] and ingress["spec"]["tls"] == {}
    old, api, page = ingress["spec"]["routes"]
    assert old["match"] == "Host(`homepage.doku-lab.net`)" and {"name": "canonical-name"} in old["middlewares"]
    for rule in (api, page):
        assert rule["middlewares"] == [{"name": "admin-lan"}, {"name": "authentik"}], "nothing of the dashboard is served without a session"
    assert api["match"] == f"Host(`{HOST}`) && (Path(`/api/snapshot`) || PathPrefix(`/api/rdp/`))" and api["services"] == [{"name": "homepage", "port": 9101}]
    assert page["match"] == f"Host(`{HOST}`)" and page["services"] == [{"name": "homepage", "port": 3000}]
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites[HOST] == rewrites["homepage.doku-lab.net"] == "192.168.0.45", "both names reach Traefik"
    assert not (ROOT / "services/ingress/legacy-routes.yaml").exists(), "the routes of the legacy proxy are gone: the name is served by services/homepage"
    application = yaml.safe_load((ROOT / "services/argocd/apps/homepage.yaml").read_text())
    assert application["spec"]["sources"][0]["path"] == "services/homepage"


def cards_and_widgets():
    """custom.js finds cards by id and data by key: every name it uses exists on the other side."""
    services = yaml.safe_load((DIR / "config/services.yaml").read_text())
    ids = [card[name]["id"] for group in services for cards in group.values() for card in cards for name in card]
    assert len(ids) == len(set(ids)), "card ids are unique"
    script = (DIR / "config/custom.js").read_text()
    sources = json.loads((DIR / "metrics/sources.json").read_text())

    def table(name):
        body = re.search(rf"var {name} = \{{(.*?)\}};", script, re.S).group(1)
        return dict(re.findall(r'"([\w-]+)": "(\w+)"', body))

    def listing(name):
        return re.findall(r'"([\w-]+)"', re.search(rf"var {name} = \[(.*?)\];", script, re.S).group(1))

    nodes, health = table("NODE_CARDS"), table("HEALTH_CARDS")
    node_keys = {spec["key"] for cluster in sources["proxmox"] for spec in cluster["nodes"].values()}
    assert set(nodes) <= set(ids) and set(nodes.values()) == node_keys, "one card per Proxmox node of sources.json"
    assert set(health) <= set(ids) and set(health.values()) <= set(sources["services"]), set(health.values()) - set(sources["services"])
    assert set(listing("TALL_CARDS")) <= set(ids)
    remote = {machine["card"] for machine in sources["remote"].values()}
    assert set(listing("REMOTE_CARDS")) == remote and remote <= set(ids)
    hrefs = {card[name]["id"]: card[name]["href"] for group in services for cards in group.values() for card in cards for name in card}
    for name, machine in sources["remote"].items():
        assert hrefs[machine["card"]] == f"/api/rdp/{name}", "the launcher is served by the widget API under the same name"
    assert [c["id"] for c in sources["proxmox"] if c.get("summary")] == ["doku-lab"], "the header sums the new cluster only"
    new = next(c for c in sources["proxmox"] if c["id"] == "doku-lab")
    assert new.get("verify", True) is True and (DIR / "metrics" / new["ca_file"]).read_text().startswith("-----BEGIN CERTIFICATE-----")
    assert all(e.startswith("https://192.168.0.14:") for c in sources["proxmox"] if c["id"] != "doku-lab" for e in c["endpoints"])
    assert "PRIVATE KEY" not in "".join(p.read_text() for p in files())
    # The page asks one address, on its own origin, with the visitor's session.
    assert re.findall(r'fetch\("([^"]+)"', script) == ["/api/snapshot"] and "192.168." not in script
    settings = yaml.safe_load((DIR / "config/settings.yaml").read_text())
    groups = [name for group in services for name in group]
    assert set(groups) <= set(settings["layout"]), "every group has a layout"
    # Short cards first, cards with a widget last: that is what lets custom.js pair them up two by two (the media
    # group ends with Jellyfin and qBittorrent).
    assert groups[:2] == ["Services", "Media"]
    for group in services[:2]:
        kinds = [card[name]["id"] in listing("TALL_CARDS") for cards in group.values() for card in cards for name in card]
        assert kinds == sorted(kinds), f"{list(group)[0]}: cards with a widget after the short ones"
    assert kinds[-2:] == [True, True]
    # Nothing personal in a public repository: links and the weather location come from the Secret.
    public = "".join(p.read_text() for p in files()).lower()
    for word in ("linkedin", "latitude", "openmeteo:", "gmail", "d2jsp"):
        assert word not in public, f"{word}: personal additions belong in the Secret homepage-personal"
    for name in ("bookmarks.yaml", "docker.yaml", "kubernetes.yaml", "proxmox.yaml", "widgets.yaml"):
        yaml.safe_load((DIR / "config" / name).read_text())
    assert yaml.safe_load((DIR / "config/kubernetes.yaml").read_text()) == {"mode": "disabled"}


# Homepage's proxmoxbackupserver widget at the pinned version (src/widgets/proxmoxbackupserver, read at v2.8.0): its
# fields, and the paths its proxy maps. A new image means reading the widget again (TASK-127).
PBS_WIDGET_VERSION = "v2.8.0"
PBS_WIDGET_FIELDS = {"datastore_usage", "failed_tasks_24h", "cpu_usage", "memory_usage"}


def pbs_widget(objects):
    """The PBS card's widget: Homepage's own, server-side, with the role pbs's audit-only identity, the address and the
    datastore of services/pbs/pbs.yaml; its text says "being installed" until NetBox records the VM as active."""
    (deployment,) = [o for o in objects if o["kind"] == "Deployment"]
    (homepage,) = [c for c in deployment["spec"]["template"]["spec"]["containers"] if c["name"] == "homepage"]
    assert homepage["image"].split("@")[0].rsplit(":", 1)[-1] == PBS_WIDGET_VERSION, "a new Homepage: read its proxmoxbackupserver widget again"
    services = yaml.safe_load((DIR / "config/services.yaml").read_text())
    cards = {card[name]["id"]: card[name] for group in services for cards in group.values() for card in cards for name in card}
    card = cards["pbs-service"]
    pbs = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())
    role = yaml.safe_load((ROOT / "ansible/roles/pbs/defaults/main.yml").read_text())
    widget = card["widget"]
    assert widget == {"type": "proxmoxbackupserver", "url": f"https://{pbs['address']}:8007",
                      "username": f"{role['pbs_dashboard_user']}!{role['pbs_dashboard_token']}",
                      "password": "{{HOMEPAGE_VAR_PBS_TOKEN}}", "datastore": pbs["datastore"],
                      "fields": sorted(PBS_WIDGET_FIELDS, key=["datastore_usage", "failed_tasks_24h", "cpu_usage", "memory_usage"].index)}, widget
    # Homepage substitutes {{HOMEPAGE_VAR_…}} and {{HOMEPAGE_FILE_…}} anywhere in its configuration files, so such a
    # name in a field it sends to the browser (href, description, widgets.yaml, …) would hand it the secret: they appear
    # only as a widget's password, key or token, and nowhere else under config/, comments included.
    placed = [str((spec.get("widget") or {}).get(key)) for spec in cards.values() for key in ("password", "key", "token")
              if (spec.get("widget") or {}).get(key) is not None]
    mentions = [m for path in sorted((DIR / "config").iterdir()) for m in re.findall(r"HOMEPAGE_(?:VAR|FILE)_[A-Z0-9_]*", path.read_text())]
    assert sorted(mentions) == sorted(m for value in placed for m in re.findall(r"HOMEPAGE_(?:VAR|FILE)_[A-Z0-9_]*", value)), mentions
    # Every credential of a native widget is a variable Homepage substitutes on its server, and the container has it.
    names = {e["name"] for e in homepage["env"]}
    for card_id, spec in cards.items():
        for key in ("password", "key", "token"):
            value = (spec.get("widget") or {}).get(key)
            if value is not None:
                variable = re.fullmatch(r"\{\{(HOMEPAGE_VAR_[A-Z0-9_]+)\}\}", str(value))
                assert variable and variable.group(1) in names, f"{card_id}: {key} must come from the environment"
    # The status line stays: the card's own check of the interface (custom.js HEALTH_CARDS, sources.json).
    script = (DIR / "config/custom.js").read_text()
    assert '"pbs-service": "pbs"' in script
    sources = json.loads((DIR / "metrics/sources.json").read_text())
    assert sources["services"]["pbs"]["url"] == f"https://{pbs['address']}:8007/"
    # "being installed" until the NetBox record of the VM is active (set after the restore drill and the alert check).
    inventory = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    (vm,) = [v for v in inventory["virtual_machines"] if v["name"] == "pbs"]
    installing = "being installed" in card["description"]
    assert installing == (vm["status"] != "active"), (
        f"NetBox records the VM pbs as {vm['status']}: the card's description must "
        + ("say" if vm["status"] != "active" else "no longer say") + " \"being installed\"")
    assert "operational" not in card["description"].lower()


def widget_api():
    server = load_server()
    sources = server.load_sources(DIR / "metrics/sources.json")
    cluster = sources["proxmox"][0]
    gib = 1024 ** 3
    resources = [
        {"type": "node", "node": "pve-core", "status": "online", "cpu": 0.25, "maxcpu": 16, "mem": 8 * gib, "maxmem": 32 * gib, "uptime": 90000},
        {"type": "node", "node": "pve-lab", "status": "offline"},
        {"type": "qemu", "node": "pve-core", "vmid": 311, "name": "k3s-server-02", "status": "running", "maxmem": 12 * gib, "mem": 12 * gib},
        {"type": "qemu", "node": "pve-core", "vmid": 9000, "name": "template", "status": "stopped", "template": 1, "maxmem": 2 * gib},
        {"type": "lxc", "node": "pve-core", "vmid": 120, "name": "ct", "status": "stopped", "maxmem": 1 * gib},
        {"type": "storage", "node": "pve-core", "storage": "local-lvm", "status": "available", "disk": 10 * gib, "maxdisk": 100 * gib},
        {"type": "storage", "node": "pve-core", "storage": "nfs", "shared": 1, "status": "available", "disk": 5 * gib, "maxdisk": 50 * gib},
        {"type": "storage", "node": "pve-compute", "storage": "nfs", "shared": 1, "status": "available", "disk": 5 * gib, "maxdisk": 50 * gib},
    ]
    nodes = server.proxmox_nodes(cluster, resources, {"pve-core": 0.5})
    core = nodes["pve_core"]
    assert (core["online"], core["cpu_percent"], core["cores"], core["load1"], core["ram_percent"]) == (True, 25.0, 16, 0.5, 25.0)
    assert (core["vms_running"], core["vms_total"], core["lxc_running"], core["lxc_total"]) == (1, 1, 0, 1), "templates are not guests"
    assert (core["storage_used_bytes"], core["storage_total_bytes"]) == (10 * gib, 100 * gib), "a node's storage is what it holds itself"
    assert core["ram_allocated_bytes"] == 12 * gib, "allocated: memory configured on the running guests, not templates or stopped ones"
    assert nodes["pve_lab"]["ram_allocated_bytes"] == 0
    script = (DIR / "config/custom.js").read_text()
    assert '"Allocated"' in script and '"Available"' in script and "compute.ram_allocated_bytes" in script, "the header shows allocated beside available memory"
    assert nodes["pve_lab"]["online"] is False and nodes["pve_lab"]["error"] == "offline"
    assert nodes["pve_management"]["error"] == "not in the cluster"
    assert server.shared_storage(resources) == (5 * gib, 50 * gib), "shared storage is counted once"
    assert server.guest_states(resources)["311"]["status"] == "running"
    remote = server.remote_machines(sources, {"doku-lab": {"502": {"status": "running"}}})["services"]
    assert remote["win11-dev-service"]["running"] is True and remote["win11-game-service"]["status"] == "missing"

    postgres = server.postgres_members({"pg-01": 1, "pg-02": 1, "pg-03": 0}, {"pg-01": 0, "pg-02": 1, "pg-03": 0},
                                       {"pg-01": 0, "pg-02": 1000, "pg-03": 0}, {"pg-01": 900, "pg-02": 0, "pg-03": 400}, {"pg-02": 170012})
    assert (postgres["online"], postgres["leader"], postgres["members_running"], postgres["version"]) == (True, "pg-02", 2, "17.12")
    assert [m["lag_bytes"] for m in postgres["members"]] == [100, None, 600]
    assert server.postgres_members({}, {}, {}, {}, {})["online"] is False

    sessions = server.plex_sessions({"Metadata": [{"title": "Pilot", "grandparentTitle": "Show", "parentIndex": 1, "index": 2, "duration": 2000,
                                                   "viewOffset": 500, "User": {"title": "someone"}, "Player": {"title": "TV", "state": "playing"}}]})
    assert sessions == [{"title": "Pilot", "subtitle": "Show · S1E2", "user": "someone", "player": "TV", "state": "playing",
                         "elapsed_ms": 500, "duration_ms": 2000, "percent": 25.0}]
    playing = server.jellyfin_sessions([{"UserName": "someone", "DeviceName": "TV", "PlayState": {"PositionTicks": 5000000, "IsPaused": False},
                                         "NowPlayingItem": {"Name": "Pilot", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 2, "RunTimeTicks": 20000000}},
                                        {"UserName": "idle", "DeviceName": "Phone"}])
    assert playing == sessions, "Jellyfin's sessions take the shape of Plex's: the two cards share one widget"
    assert server.rdp_file({"host": "192.168.0.51"}).startswith(b"full address:s:192.168.0.51\r\n")

    # Without credentials every source says so and nothing is contacted.
    # The NAS comes from the monitoring stack: the page holds no NAS key and never calls the NAS's API.
    collector = (ROOT / "services/homepage/metrics/server.py").read_text()
    assert "TRUENAS_API_KEY" not in collector and "/api/v2.0" not in collector and sources["truenas"] == {"from": "prometheus"}
    nas = server.truenas_snapshot(1.0, {"25.10.7": 1.0}, 2.5, 3600.9, 4.0, 16e9, {"tank": "ONLINE", "old": "OFFLINE"}, {"tank": 1.0, "old": 0.0},
                                  {"tank": 100.0}, {"tank": 81.0}, {"tank": 19.0}, {"plex": 1.0, "nextcloud": 0.0})
    assert (nas["online"], nas["healthy"]) == (True, False)
    assert nas["system"] == {"load1": 2.5, "uptime_seconds": 3600, "cores": 4, "ram_total_bytes": 16000000000, "version": "25.10.7"}
    assert nas["disks"][1] == {"label": "tank", "status": "ONLINE", "healthy": True, "used_bytes": 81, "free_bytes": 19, "total_bytes": 100, "percent": 81.0}
    assert nas["disks"][0]["total_bytes"] == 0 and nas["apps"] == [{"id": "nextcloud", "running": False}, {"id": "plex", "running": True}]
    assert server.truenas_snapshot(0.0, {}, 0, 0, 0, 0, {}, {}, {}, {}, {}, {}) == {"configured": True, "online": False, "error": "no metrics from the NAS", "disks": []}

    # qBittorrent's login: both answers of a success, none of a refusal.
    assert server.qbit_login_accepted(200, b"Ok.", 1) and server.qbit_login_accepted(204, b"", 1)
    assert not any(server.qbit_login_accepted(*case) for case in ((200, b"Fails.", 0), (204, b"", 0), (403, b"", 0), (401, b"", 1), (502, b"", 1)))

    for name in ("PVE_TOKEN", "PVE_LEGACY_TOKEN", "PLEX_TOKEN", "QBIT_USERNAME", "QBIT_PASSWORD"):
        server.os.environ.pop(name, None)

    def no_network(*_args, **_kwargs):
        raise AssertionError("a source without its credential must not be contacted")

    server.fetch = no_network
    state = server.State()
    server.collect_proxmox(state, sources)
    server.collect_plex(state, sources)
    server.collect_jellyfin(state, sources)
    server.Qbit().collect(state, sources)
    snapshot = state.snapshot()
    assert all(node["error"] == "not connected yet" for node in snapshot["nodes"].values()) and len(snapshot["nodes"]) == 4
    assert snapshot["plex"] == snapshot["jellyfin"] == snapshot["qbit"] == {"configured": False} and "truenas" not in snapshot
    assert snapshot["summary"]["compute"]["cores"] == 0

    text = (DIR / "metrics/server.py").read_text()
    assert "do_POST" not in text and "do_PUT" not in text and "do_DELETE" not in text
    for line in text.splitlines():
        assert not re.search(r"print\(.*(token|password|key)", line, re.I), "credentials are never printed"
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED widget_api server: no loopback in the merge gate's steps unit (CI runs it)")
        return
    # The server answers three kinds of address and nothing else, and never anything but GET.
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(state, sources))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/api/snapshot", timeout=5) as response:
            assert set(json.load(response)) >= {"nodes", "summary", "remote", "meta"}
        with urllib.request.urlopen(f"{base}/health", timeout=5) as response:
            assert json.load(response)["status"] == "ok"
        with urllib.request.urlopen(f"{base}/api/rdp/win11-dev", timeout=5) as response:
            assert response.headers["Content-Type"] == "application/x-rdp" and b"192.168.0.51" in response.read()
        for path, method in (("/api/rdp/unknown", "GET"), ("/etc/passwd", "GET"), ("/api/snapshot", "POST")):
            try:
                urllib.request.urlopen(urllib.request.Request(base + path, method=method, data=b"" if method == "POST" else None), timeout=5)
                raise AssertionError(f"{method} {path} must be refused")
            except urllib.error.HTTPError as error:
                assert error.code in (404, 501), (path, error.code)
    finally:
        httpd.shutdown()


def make_targets():
    deploy = recipe("homepage-deploy")
    assert 'test "$(HOMEPAGE_DEPLOY_APPROVED)" = yes' in deploy and "--from-env-file=<(" in deploy and "helm " not in deploy
    assert "homepage-metrics" in deploy and "homepage-personal" in deploy and "services/argocd/apps/homepage.yaml" in deploy
    assert "homepage-widgets" in deploy and "PBS_TOKEN=%s" in deploy and '"$${HOMEPAGE_PBS_TOKEN:-}"' in deploy
    assert "get secret homepage-metrics homepage-widgets homepage-personal" in deploy, "a changed token restarts the pod"
    token = recipe("homepage-pve-token")
    assert 'test "$(HOMEPAGE_PVE_TOKEN_APPROVED)" = yes' in token and "--roles PVEAuditor" in token, "read-only, and only when approved"
    assert "scripts/secrets.py set /homepage" in token and "echo $$" not in token
    ignored = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", ".local/homepage/personal.yaml"]).returncode
    assert ignored == 0, "personal additions stay outside Git"


def credentials_not_redirected():
    """#823 review: the Proxmox token (and every credential header) goes out as an unredirected header; a redirect to
    another origin is refused before anything reaches it; to the same origin it is followed without the credential."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    server = load_server()
    token = "PVEAPIToken=automation@pve!audit=synthetic-secret"

    # In process, no socket (the merge gate runs these too): the split of fetch()'s headers, and SameOrigin's decision.
    source = (DIR / "metrics/server.py").read_text()
    assert "urlopen(" not in source.split("def fetch", 1)[1].split("def fetch_json", 1)[0], "fetch goes through SameOrigin"
    sent = []

    class Capture:
        def open(self, request, timeout=None):
            sent.append(request)
            raise urllib.error.HTTPError(request.full_url, 204, "No Content", {}, io.BytesIO(b""))

    credentials = {"Authorization": token, "X-Plex-Token": "synthetic-plex", "X-Emby-Token": "synthetic-emby"}
    assert server.fetch("https://pve.invalid/api2/json/x", headers={**credentials, "Accept": "application/json"},
                        opener=Capture())[0] == 204
    (request,) = sent
    assert {k.lower() for k in request.unredirected_hdrs} == {k.lower() for k in credentials}, request.unredirected_hdrs
    assert {k.lower() for k in request.headers} == {"user-agent", "accept"}, request.headers   # nothing that follows
    same = server.SameOrigin().redirect_request(request, None, 302, "Found", {}, "/data")
    assert same.full_url == "https://pve.invalid/data" and not same.unredirected_hdrs and \
        not any(k.lower() in server.CREDENTIAL_HEADERS for k in same.headers), "a redirect never carries the credential"
    for elsewhere in ("https://other.invalid/data", "http://pve.invalid/data", "https://pve.invalid:8443/data",
                      "https://user@pve.invalid/data"):
        try:
            server.SameOrigin().redirect_request(request, None, 302, "Found", {}, elsewhere)
            raise AssertionError(f"a credentialed redirect to {elsewhere} allowed")
        except urllib.error.URLError as error:
            assert "refused (another origin, with a credential)" in str(error) and "synthetic" not in str(error), error
    plain = urllib.request.Request("https://pve.invalid/x")
    assert server.SameOrigin().redirect_request(plain, None, 302, "Found", {}, "https://other.invalid/y") is not None

    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED credentials_not_redirected servers: no loopback in the merge gate's steps unit (CI runs it)")
        return

    def serve(moved_to=None):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802
                seen.append((self.path, self.headers.get("Authorization"), self.headers.get("X-Plex-Token")))
                if self.path.startswith("/moved"):
                    self.send_response(302)
                    self.send_header("Location", (moved_to[0] if moved_to else "") + "/data")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = json.dumps({"data": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        return http, f"http://127.0.0.1:{http.server_address[1]}", seen

    target = []
    endpoint, url, seen = serve(target)
    elsewhere, other_url, other_seen = serve()
    try:
        assert server.fetch(url + "/plain", headers={"Authorization": token})[0] == 200 and seen[-1][1] == token
        target.append(other_url)
        try:
            server.fetch(url + "/moved", headers={"Authorization": token})
            raise AssertionError("a credentialed redirect to another origin followed")
        except urllib.error.URLError as error:
            assert "refused (another origin, with a credential)" in str(error) and "synthetic" not in str(error), error
        assert other_seen == [], other_seen
        target[0] = url   # the same origin: followed, the credential not sent again
        seen.clear()
        assert server.fetch(url + "/moved", headers={"Authorization": token, "X-Plex-Token": "synthetic-plex"})[0] == 200
        assert seen == [("/moved", token, "synthetic-plex"), ("/data", None, None)], seen
        # without a credential, a redirect elsewhere is followed as before
        target[0] = other_url
        assert server.fetch(url + "/moved")[0] == 200 and [p for p, _, _ in other_seen] == ["/data"]
    finally:
        endpoint.shutdown(), elsewhere.shutdown()


def main():
    objects = manifests()
    route(objects)
    cards_and_widgets()
    pbs_widget(objects)
    widget_api()
    make_targets()
    credentials_not_redirected()
    print("PASS: dashboard with one replica, no Kubernetes credentials, pinned images and optional secrets; LAN-only route with "
          "Authentik on every path; cards, widgets and data sources agree; the PBS card's own widget server-side with the "
          "audit-only identity, its text following NetBox; nothing personal in Git; widget API read-only and "
          "correct on canned data")


if __name__ == "__main__":
    main()
