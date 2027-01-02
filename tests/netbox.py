#!/usr/bin/env python3
"""NetBox (M013): render the pinned official chart with our values, and run the inventory reconciliation
against an in-memory NetBox.

Needs `helm` and the chart download; no cluster, NetBox or Proxmox access.
"""
import contextlib
import copy
import datetime
import importlib.util
import io
import ipaddress
import re
import subprocess
import tempfile
from pathlib import Path

import yaml
from chart_render import ChartUnavailable, template

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/netbox"
# The `retired` list before #1299 emptied it (every entry executed): the mechanism's fixture.
FORMER_RETIRED = yaml.safe_load((Path(__file__).resolve().parent / "fixtures/netbox-retired.yaml").read_text())["retired"]
HOST = "netbox.doku-lab.net"
SECRET = "netbox-secrets"

spec = importlib.util.spec_from_file_location("netbox_sync", ROOT / "scripts/netbox-sync.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def containers(doc):
    pod = doc["spec"]["template"]["spec"]
    return pod.get("initContainers", []) + pod["containers"]


def chart():
    # The chart and its version are pinned where Argo CD reads them.
    application = yaml.safe_load((ROOT / "services/argocd/apps/netbox.yaml").read_text())
    source = application["spec"]["sources"][0]
    assert re.fullmatch(r"\d+\.\d+\.\d+", source["targetRevision"]) and source["helm"]["releaseName"] == "netbox"
    rendered = template(["netbox", f"oci://{source['repoURL']}/{source['chart']}", "--version", source["targetRevision"],
                         "--namespace", "netbox", "-f", str(DIR / "values.yaml")])
    docs = [d for d in yaml.safe_load_all(rendered) if d]
    kinds = [d["kind"] for d in docs]
    assert "Secret" not in kinds, "every credential comes from the Secret made by `make netbox-deploy`"
    assert "StatefulSet" not in kinds, "no bundled PostgreSQL or Valkey"
    deployments = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
    assert set(deployments) == {"netbox", "netbox-worker"}
    for name, deployment in deployments.items():
        assert deployment["spec"]["replicas"] == 1, f"{name}: one replica per service for now"
        for container in containers(deployment):
            assert "bitnami" not in container["image"] and not container["image"].endswith(":latest"), container["image"]
        main = deployment["spec"]["template"]["spec"]["containers"][0]
        assert main["image"] == "ghcr.io/netbox-community/netbox:v4.7.5" and main["resources"]["requests"]["memory"]
        assert main["securityContext"]["readOnlyRootFilesystem"] and main["securityContext"]["runAsNonRoot"]
        # Every projected secret is ours, and every key it asks for is one the Make target writes.
        (secrets,) = [v for v in deployment["spec"]["template"]["spec"]["volumes"] if v["name"] == "secrets"]
        wanted = set()
        for source in secrets["projected"]["sources"]:
            assert source["secret"]["name"] == SECRET, source
            wanted |= {item["key"] for item in source["secret"]["items"]}
        assert wanted <= secret_keys(), wanted - secret_keys()
    web_env = {e["name"]: e.get("value") for e in deployments["netbox"]["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert web_env["GRANIAN_WORKERS"] == "2"
    config = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "netbox")
    settings = yaml.safe_load(config["data"]["netbox.yaml"])
    assert settings["ALLOWED_HOSTS"] == [HOST] and settings["LOGIN_REQUIRED"] is True, "no anonymous reading of the inventory"
    assert settings["CSRF_TRUSTED_ORIGINS"] == [f"https://{HOST}"]
    database = settings["DATABASES"]["default"]
    assert (database["HOST"], database["NAME"], database["USER"]) == ("192.168.0.60", "netbox", "netbox"), "shared PostgreSQL (ADR-015)"
    assert database["OPTIONS"]["sslmode"] == "require"
    assert settings["REDIS"]["tasks"]["HOST"] == settings["REDIS"]["caching"]["HOST"] == "netbox-valkey"
    plugins(deployments, settings)
    (claim,) = [d for d in docs if d["kind"] == "PersistentVolumeClaim"]
    assert claim["metadata"]["name"] == "netbox-media" and claim["spec"]["storageClassName"] == "nvme-shared" and claim["spec"]["accessModes"] == ["ReadWriteMany"], \
        "web and worker share the media volume; live data on the NVMe storage outside k3s (ADR-012)"
    assert not [d for d in docs if d["kind"] in ("Ingress", "HTTPRoute")], "the route is in access.yaml"


def plugins(deployments, settings):
    """The diagram plugins (ADR-018): pinned files with checksums, installed once per release on a volume by an
    init container of the same image, read from there by the web and the worker; nothing else changes."""
    import hashlib

    access = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d}
    data = access[("ConfigMap", "netbox-plugins")]["data"]
    lines = data["requirements.txt"].split("\n")[:-1]
    assert all(re.fullmatch(r"[a-z-]+==\d+\.\d+\.\d+ --hash=sha256:[0-9a-f]{64}", line) for line in lines), "one pinned file each, by checksum"
    assert [line.split("==")[0] for line in lines] == ["netbox-topology-views", "netbox-floorplan-plugin", "netbox-reorder-rack"]
    assert settings["PLUGINS"] == ["netbox_topology_views", "netbox_floorplan", "netbox_reorder_rack", "netbox_charcoal_titanium"]
    # The appearance plugin (TASK-039) is three files of a ConfigMap: a stylesheet in the head of the pages and nothing else.
    theme = access[("ConfigMap", "netbox-theme")]["data"]
    assert set(theme) == {"__init__.py", "template_content.py", "theme.css"} and 'name = "netbox_charcoal_titanium"' in theme["__init__.py"]
    compile(theme["__init__.py"], "__init__.py", "exec"), compile(theme["template_content.py"], "template_content.py", "exec")
    assert "def head(self)" in theme["template_content.py"] and not re.search(r"models|urls|migrat|request|subprocess|open\(", theme["template_content.py"])
    assert "--tblr-body-bg: var(--ct-canvas);" in theme["theme.css"] and "url(" not in theme["theme.css"].split("/* tokens:end */")[1]
    install = data["install.sh"]
    assert "--require-hashes --no-deps --only-binary :all:" in install and "-r /config/requirements.txt" in install
    assert not re.search(r"curl|wget|pip install [a-z]|sudo|chmod", install), "nothing but the pinned files is fetched"
    claim = access[("PersistentVolumeClaim", "netbox-plugins")]["spec"]
    assert claim["storageClassName"] == "nvme-shared" and claim["accessModes"] == ["ReadWriteMany"], "web and worker read the same volume"
    # A change of NetBox's version or of the pinned files changes the release, and with it the directory read.
    release = "v4.7.5-" + hashlib.sha256((data["requirements.txt"] + install).encode()).hexdigest()[:12]
    for name, deployment in deployments.items():
        pod = deployment["spec"]["template"]["spec"]
        main = pod["containers"][0]
        (init,) = [c for c in pod["initContainers"] if c["name"] == "plugins"]
        # The same tag; the init container's line also carries that tag's digest (Renovate's pin, 2026-12-08), which the
        # chart's own image line cannot yet (TASK-130: both by digest, moved together).
        assert init["image"].split("@")[0] == main["image"].split("@")[0], "the plugins are installed with the interpreter that will load them"
        assert init["command"] == ["sh", "/config/install.sh"] and init["env"] == [{"name": "PLUGINS_RELEASE", "value": release}], \
            f"{name}: the release name in values.yaml must be {release}"
        security = init["securityContext"]
        assert security["readOnlyRootFilesystem"] and security["runAsNonRoot"] and security["capabilities"] == {"drop": ["ALL"]}
        assert {m["name"]: m["mountPath"] for m in init["volumeMounts"]} == {"plugins": "/plugins", "plugins-config": "/config", "plugins-tmp": "/tmp"}
        volumes = {v["name"]: v for v in pod["volumes"]}
        assert volumes["plugins"]["persistentVolumeClaim"] == {"claimName": "netbox-plugins"} and volumes["plugins-config"]["configMap"] == {"name": "netbox-plugins"}
        mounts = {m["mountPath"]: m for m in main["volumeMounts"] if m["name"] == "plugins"}
        assert mounts["/opt/netbox/plugins"] == {"name": "plugins", "mountPath": "/opt/netbox/plugins", "subPath": f"{release}/packages", "readOnly": True}
        assert {e["name"]: e.get("value") for e in main["env"]}["PYTHONPATH"] == "/opt/netbox/plugins:/opt/netbox/theme"
        assert volumes["theme"]["configMap"] == {"name": "netbox-theme"}
        assert {"name": "theme", "mountPath": "/opt/netbox/theme/netbox_charcoal_titanium", "readOnly": True} in main["volumeMounts"]
        # Only the web serves static files: NetBox's own and the plugins', from the same release.
        static = mounts.get("/opt/netbox/netbox/static")
        assert (static == {"name": "plugins", "mountPath": "/opt/netbox/netbox/static", "subPath": f"{release}/static", "readOnly": True}) == (name == "netbox")


def secret_keys():
    recipe = re.search(r"^netbox-deploy:.*?(?=^\S)", (ROOT / "Makefile").read_text(), re.M | re.S).group(0)
    line = next(l for l in recipe.splitlines() if "printf 'secret_key=" in l)
    return set(re.findall(r"(?:^|\\n|')([a-z_]+)=", line.split("printf", 1)[1]))


def access():
    docs = [d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d]
    assert all(d["metadata"].get("namespace", "netbox") == "netbox" for d in docs if d["kind"] != "Namespace")
    (valkey,) = [d for d in docs if d["kind"] == "Deployment"]
    (container,) = containers(valkey)
    assert valkey["spec"]["replicas"] == 1 and re.fullmatch(r"docker\.io/valkey/valkey:\d+\.\d+\.\d+-alpine@sha256:[0-9a-f]{64}", container["image"])
    assert container["env"] == [{"name": "VALKEY_PASSWORD", "valueFrom": {"secretKeyRef": {"name": SECRET, "key": "valkey_password"}}}]
    assert "--requirepass" in container["args"] and container["securityContext"]["readOnlyRootFilesystem"]
    assert not [v for v in valkey["spec"]["template"]["spec"]["volumes"] if "persistentVolumeClaim" in v], "queue and cache only"
    (route,) = [d for d in docs if d["kind"] == "IngressRoute"]
    (rule,) = route["spec"]["routes"]
    assert rule["match"] == f"Host(`{HOST}`)" and rule["middlewares"] == [{"name": "admin-lan"}] and route["spec"]["tls"] == {}
    assert rule["services"] == [{"name": "netbox", "port": 80}] and route["spec"]["entryPoints"] == ["websecure"]
    (lan,) = [d for d in docs if d["kind"] == "Middleware"]
    assert lan["spec"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24", "10.42.0.0/16"], "the LAN and the pods of this cluster"
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites[HOST] == "192.168.0.45"
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    assert {"name": "netbox"} in apps


def sso_pipeline():
    """The step added to the sign-in pipeline (ADR-017): superuser exactly while Authentik lists the person in
    homelab-admins, and nothing written when nothing changes."""
    (config,) = [d for d in yaml.safe_load_all((DIR / "access.yaml").read_text())
                 if d and d["kind"] == "ConfigMap" and d["metadata"]["name"] == "netbox-sso-pipeline"]
    assert config["metadata"] == {"name": "netbox-sso-pipeline", "namespace": "netbox"}
    module = {}
    exec(compile(config["data"]["sso_pipeline.py"], "sso_pipeline.py", "exec"), module)  # noqa: S102 - our own file

    class User:
        def __init__(self, is_superuser):
            self.is_superuser, self.saved = is_superuser, []

        def save(self, update_fields):
            self.saved.append(update_fields)

    for groups, before, after, writes in ((["homelab-admins", "other"], False, True, 1), (["other"], True, False, 1),
                                          ("homelab-admins", False, True, 1), (["homelab-admins"], True, True, 0),
                                          (None, False, False, 0)):
        user = User(before)
        module["set_superuser"]({"groups": groups} if groups is not None else {}, user, backend=None)
        assert user.is_superuser is after and len(user.saved) == writes, (groups, before)
        assert all(fields == ["is_superuser"] for fields in user.saved)
    values = yaml.safe_load((DIR / "values.yaml").read_text())
    mount = values["extraVolumeMounts"][0]
    assert mount["mountPath"] == "/opt/netbox/netbox/netbox/sso_pipeline.py" and mount["subPath"] == "sso_pipeline.py"
    assert values["extraVolumes"][0] == {"name": "sso-pipeline", "configMap": {"name": "netbox-sso-pipeline"}}


def make_guards():
    make = (ROOT / "Makefile").read_text()
    for target, guard in (("netbox-deploy", "NETBOX_DEPLOY_APPROVED"), ("netbox-apply", "NETBOX_APPLY_APPROVED"),
                          ("netbox-identities", "NETBOX_IDENTITIES_APPROVED"), ("netbox-prune", "NETBOX_PRUNE_APPROVED"),
                          ("netbox-autosync", "NETBOX_AUTOSYNC_APPROVED"), ("netbox-autosync-install", "NETBOX_AUTOSYNC_APPROVED")):
        recipe = re.search(rf"^{target}:.*?(?=^\S)", make, re.M | re.S).group(0)
        assert f'test "$({guard})" = yes' in recipe, target
        refused = subprocess.run(["make", "-C", str(ROOT), target], capture_output=True, text=True)
        assert refused.returncode != 0 and "Approve" in refused.stderr + refused.stdout or "approve" in refused.stderr, target
    # The unattended write: reads the cluster, then the same reconciliation as netbox-apply; never the prune.
    autosync = re.search(r"^netbox-autosync:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert "discover doku-lab" in autosync and "$(NETBOX_SYNC) sync" in autosync and "prune" not in autosync
    assert autosync.index("discover-hardware") < autosync.index("$(NETBOX_SYNC) sync"), "the hosts' hardware and switch ports too"
    assert " apply" not in autosync, "the timer never applies a saved plan: that is the reviewed path"
    # The reviewed path (ADR-034, #1104): netbox-plan saves the plan, netbox-apply is given its digest.
    plan_recipe = re.search(r"^netbox-plan:.*?(?=^\S)", make, re.M | re.S).group(0)
    apply_recipe = re.search(r"^netbox-apply:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert '$(NETBOX_SYNC) plan --output "$(NETBOX_PLAN)"' in plan_recipe
    assert '$(NETBOX_SYNC) apply --plan "$(NETBOX_PLAN)" --digest "$(NETBOX_PLAN_DIGEST)"' in apply_recipe
    for digest in ("", "sha256:abc", "0" * 64):
        refused = subprocess.run(["make", "-C", str(ROOT), "netbox-apply", "NETBOX_APPLY_APPROVED=yes", f"NETBOX_PLAN_DIGEST={digest}"],
                                 capture_output=True, text=True)
        assert refused.returncode != 0 and "Give the digest" in refused.stderr, (digest, refused.stderr)
    repurpose_recipe = re.search(r"^netbox-repurpose:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert '$(NETBOX_SYNC) repurpose "$(NETBOX_DEVICE)" --observation "$(NETBOX_OBSERVATION)" --output "$(NETBOX_REPURPOSE_PLAN)"' in repurpose_recipe
    assert "apply" not in repurpose_recipe, "the repurpose saves its plan; netbox-apply writes it"
    machine_recipe = re.search(r"^netbox-machine:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert "$(NETBOX_SYNC) machine" in machine_recipe and "apply" not in machine_recipe, "it saves its plan; netbox-apply writes it"
    for given in ([], ["NETBOX_DEVICE=pve-rack"], ["NETBOX_OBSERVATION=x.json"]):
        refused = subprocess.run(["make", "-C", str(ROOT), "netbox-repurpose", *given], capture_output=True, text=True)
        assert refused.returncode != 0 and "Name the renamed device" in refused.stderr, (given, refused.stderr)
    unit = (DIR / "autosync/netbox-autosync.service").read_text()
    assert "make --no-print-directory netbox-autosync NETBOX_AUTOSYNC_APPROVED=yes" in unit and "prune" not in unit
    assert not re.search(r"(?i)(token|password)\s*=", unit), "credentials come from the secret store at run time"
    assert "OnCalendar=*:0/15" in (DIR / "autosync/netbox-autosync.timer").read_text()
    # A run that succeeds pushes its time; AutomationJobStale (group automation) fires after 30 minutes without one.
    assert "\nExecStartPost=-/usr/bin/python3 scripts/job-success-metric.py netbox-autosync %H\n" in unit
    pusher = importlib.util.spec_from_file_location("job_success_metric", ROOT / "scripts/job-success-metric.py")
    metric = importlib.util.module_from_spec(pusher)
    pusher.loader.exec_module(metric)
    assert metric.metrics_text("netbox-autosync", "mgmt-control-01", 1800000000.4) == \
        'homelab_job_last_success_timestamp_seconds{job="netbox-autosync",instance="mgmt-control-01"} 1800000000\n'
    alerts = (ROOT / "services/observability/alerts.yml").read_text()
    assert "alert: AutomationJobStale" in alerts and "homelab_job_last_success_timestamp_seconds[7d])) > 1800" in alerts
    deploy = re.search(r"^netbox-deploy:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert "helm " not in deploy and "apply -f services/argocd/apps/netbox.yaml" in deploy, "Argo CD installs the chart, not Make"
    assert "NETBOX_SUPERUSER_API_TOKEN" not in make and "api_token=\\nvalkey_password" in make, "no standing superuser token"
    assert secret_keys() == {"secret_key", "api_token_peppers", "email_password", "username", "email", "password", "api_token",
                             "valkey_password", "db_password"}


class FakeNetBox:
    """Stores what is posted and filters the way the reconciliation asks. Like the real client, it cannot delete.
    As NetBox does, an address filter without a mask matches the host whatever its mask, and custom fields are
    merged on PATCH."""

    url = "https://netbox.doku-lab.net"

    # Filters that do not carry the name of the stored field.
    PARENTS = {("ipam/services", "virtual_machine_id"): ("parent_object_type", "virtualization.virtualmachine", "parent_object_id"),
               ("ipam/services", "device_id"): ("parent_object_type", "dcim.device", "parent_object_id"),
               ("dcim/mac-addresses", "interface_id"): ("assigned_object_type", "dcim.interface", "assigned_object_id"),
               ("dcim/mac-addresses", "vminterface_id"): ("assigned_object_type", "virtualization.vminterface", "assigned_object_id"),
               ("vpn/tunnel-terminations", "vminterface_id"): ("termination_type", "virtualization.vminterface", "termination_id")}

    strict_devices = False

    def __init__(self):
        self.objects, self.writes, self.next_id = {}, [], 1

    def list(self, path, query=None):
        # NetBox refuses a port filter naming a device it does not have (HTTP 400 "Select a valid choice", seen on
        # 4.7.5, #1104 comment 5278), as it refuses an unknown cluster: never an empty list. strict_devices: from the
        # moment the fake holds the inventory's devices (a plan against an empty NetBox would meet the same refusal
        # for every retired cable; the library's fix, an unknown name as no match, is doku-netbox-sdk's).
        device = (query or {}).get("device")
        if self.strict_devices and path == "dcim/interfaces" and isinstance(device, str) and \
                not any(d.get("name") == device for d in self.objects.get("dcim/devices", [])):
            from doku_netbox.client import NetBoxError
            raise NetBoxError(f"GET {path}: HTTP 400 Select a valid choice. {device} is not one of the "
                                                 "available choices.", method="GET", path=path, status=400)
        def matches(item):
            for key, value in (query or {}).items():
                if (path, key) in self.PARENTS:
                    kind_field, kind, id_field = self.PARENTS[(path, key)]
                    if item.get(kind_field) != kind or item.get(id_field) != value:
                        return False
                    continue
                if path == "ipam/ip-addresses" and key == "address" and "/" not in str(value):
                    if ipaddress.ip_interface(item.get("address", "0.0.0.0/32")).ip != ipaddress.ip_address(value):
                        return False
                    continue
                if path == "dcim/interfaces" and key == "device" and isinstance(value, str):  # and ports by the name of their device
                    actual = next((d["name"] for d in self.objects.get("dcim/devices", []) if d["id"] == item.get("device")), None)
                elif path == "virtualization/virtual-machines" and key == "cluster":  # NetBox filters guests by cluster name
                    actual = next((c["name"] for c in self.objects.get("virtualization/clusters", []) if c["id"] == item.get("cluster")), None)
                elif key.startswith("cf_"):
                    actual = item.get("custom_fields", {}).get(key[3:])
                elif key.endswith("_id"):
                    actual = item.get(key[:-3])
                else:
                    actual = item.get(key)
                if actual != value:
                    return False
            return True
        return [copy.deepcopy(item) for item in self.objects.get(path, []) if matches(item)]

    def create(self, path, body):
        item = {"id": self.next_id, **copy.deepcopy(body)}
        self.next_id += 1
        self.objects.setdefault(path, []).append(item)
        self.writes.append(("create", path, item["id"]))
        if path == "dcim/cables":  # NetBox shows the cable on both ports
            for end in item["a_terminations"] + item["b_terminations"]:
                self.get("dcim/interfaces", id=end["object_id"])["cable"] = item["id"]
        return copy.deepcopy(item)

    def update(self, path, object_id, body):
        item = next(i for i in self.objects[path] if i["id"] == object_id)
        body = copy.deepcopy(body)
        if isinstance(body.get("custom_fields"), dict):
            body["custom_fields"] = {**(item.get("custom_fields") or {}), **body["custom_fields"]}
        item.update(body)
        self.writes.append(("update", path, object_id))
        return copy.deepcopy(item)

    def get(self, path, **match):
        (item,) = [i for i in self.objects[path] if all(i.get(k) == v for k, v in match.items())]
        return item


MACHINES = [
    {"name": "k3s-server-01", "vmid": 310, "node": "pve-lab", "address": "192.168.0.40", "role": "k3s-server", "platform": "debian-13", "root": "k3s"},
    {"name": "dns-01", "vmid": 370, "node": "pve-infra", "address": "192.168.0.70", "role": "dns", "platform": "debian-13", "root": "dns"},
]
SERIAL, HOST_MAC, GUEST_MAC = "SERIAL-SYNTHETIC-1", "6C:24:08:00:00:01", "BC:24:11:00:01:36"


def guest(vmid, name, node, kind="qemu", status="running", ip=None, memory=4096, disks=(), ostype="l26"):
    return {"vmid": vmid, "name": name, "node": node, "type": kind, "status": status, "vcpus": 2, "memory_mb": memory,
            "disk_mb": 32768, "ostype": ostype, "onboot": vmid == 310, "disks": [{"name": n, "storage": "local-lvm", "size_mb": s} for n, s in disks],
            "nics": [{"name": "net0", "mac": f"BC:24:11:00:{vmid // 256:02X}:{vmid % 256:02X}", "bridge": "vmbr0", "ip": ip}]}


def second_environment(seed):
    """The seed plus a synthetic second Proxmox environment (what the old environment was until 2026-11-24): a
    cluster of its own whose node shares a name with a node of doku-lab, and the guests known on it."""
    seed["sources"]["legacy"] = {"endpoint": "https://192.0.2.14:8006", "insecure": True, "cluster": "homelab",
                                 "description": "Second environment (tests)", "device_names": {"pve-lab": "pve-lab-legacy"}}
    seed["devices"].append({"name": "pve-lab-legacy", "type": "custom-ryzen-9-9950x3d-tower", "role": "hypervisor", "platform": "proxmox-ve-9",
                            "cluster": "homelab", "description": "Second environment (tests)", "review": True,
                            "ports": [{"name": "vmbr0", "type": "bridge", "members": ["enp1s0f1np1"], "address": "192.0.2.14/24", "primary": True}]})
    seed.setdefault("guests", {})["homelab"] = [
        {"vmid": 204, "role": "legacy-service", "description": "Caddy and the public tunnel"},
        {"vmids": [400, 699], "role": "desktop", "description": "Desktop or development VM, started by hand when needed"}]
    return seed


def snapshots():
    taken = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=6)).isoformat(timespec="seconds")
    return {
        "doku-lab": {"taken": taken, "age_hours": 0.1, "guests": [guest(310, "k3s-server-01", "pve-lab", ip="192.168.0.40/24", disks=[("scsi0", 65536), ("scsi1", 1024)]),
                                                   guest(370, "dns-01", "pve-infra", ip="192.168.0.70/24"),
                                                   guest(999, "scratch", "pve-core")]},
        "legacy": {"taken": taken, "age_hours": 0.1, "guests": [guest(204, "caddy", "pve-lab", kind="lxc", ip="192.168.0.24/24", ostype="debian"),
                                                 guest(208, "old-monitoring", "pve-lab", status="stopped"),
                                                 guest(203, "print-server", "pve-lab", kind="lxc", status="stopped"),
                                                 guest(501, "desktop", "pve-lab", status="stopped", ostype="win11")]},
    }


def facts():
    """What scripts/host-facts.py reports for one host: pve-core, plugged into port 8 of the switch."""
    return {"pve-core": {
        "system": {"manufacturer": "LENOVO", "product": "30EF006DUS", "version": "ThinkStation P350 Tiny", "serial": SERIAL},
        "cpu": {"model": "11th Gen Intel(R) Core(TM) i7-11700 @ 2.50GHz", "sockets": 1, "cores": 8, "threads": 16},
        "memory_modules": [{"slot": "DIMM 0", "size_mb": 16384, "type": "DDR4", "speed": "3200 MT/s", "manufacturer": "Kingston",
                            "part_number": "9905700", "serial": "MEM-SYNTHETIC"},
                           {"slot": "DIMM 0", "size_mb": 16384, "type": "DDR4", "speed": "3200 MT/s", "manufacturer": "Unknown",
                            "part_number": "Unknown", "serial": "00000000"}],
        "disks": [{"name": "nvme0n1", "model": "KINGSTON SNVS1000G", "serial": "DISK-SYNTHETIC", "size_gb": 1000, "transport": "nvme"}],
        "interfaces": [{"name": "nic0", "kind": "physical", "mac": HOST_MAC, "carrier": True, "speed_mbps": 1000},
                       {"name": "vmbr0", "kind": "bridge", "mac": HOST_MAC, "carrier": True, "speed_mbps": 10000},
                       {"name": "wlo1", "kind": "wireless", "mac": "70:D8:23:00:00:01", "carrier": False, "speed_mbps": None},
                       {"name": "enx0", "kind": "physical", "mac": "00:00:5E:00:53:01", "carrier": False, "speed_mbps": None}],
        "neighbours": {"nic0": {"chassis_id": "24:5E:BE:00:00:01", "port_id": "8", "system_name": "QSW-M3216R-8S8T",
                                "management_address": "192.168.0.3"}}}}


def reconciliation():
    seed = second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text()))
    assert seed["retired"] == [], "every entry was executed (#1299): the mechanism is tested on the former list"
    seed["retired"] = FORMER_RETIRED
    seed["cables"] = []  # the cables this file states are checked in seed_and_inventory; here only the heard one counts
    api = FakeNetBox()

    def run(apply, machines=MACHINES, observed=None, seen=None, inventory=seed):
        return sync.reconcile(inventory, machines, snapshots() if observed is None else observed, api, apply, facts() if seen is None else seen)

    # A plan against an empty NetBox lists everything and writes nothing.
    plan = run(False)
    assert not api.writes and len(plan.operations) > 150 and all(op.startswith(("create", "update")) for op in plan.operations)
    assert "create  vm k3s-server-01" in plan.operations and "create  device pve-core" in plan.operations
    assert plan.operations.count("create  manufacturer Lenovo") == 1, "a shared object is planned once"
    assert "create  cable pve-core nic0 - switch 8" in plan.operations
    # Two machines claiming one address: the one Git defines keeps it, the other is reported (the old AdGuard
    # container still carries 192.168.0.20, which dns-01 serves now).
    clash = snapshots()
    clash["legacy"]["guests"].append(guest(200, "adguard", "pve-lab", kind="lxc", status="stopped", ip="192.168.0.20/24"))
    clashing = run(False, observed=clash)
    assert any("adguard" in line and "192.168.0.20/24 already belongs to 'address 192.168.0.20/24'" in line for line in clashing.review)
    assert not api.writes

    applied = run(True)
    assert api.writes and not hasattr(api, "delete") and not hasattr(sync.NetBox, "delete"), "the reconciliation cannot delete"
    api.strict_devices = True  # NetBox holds the inventory's devices now: a port filter on an unknown device is refused
    again = run(False)
    assert again.operations == [], f"a second run changes nothing: {again.operations}"
    # A retired cable naming a device NetBox does not have (the pve-infra entry after the rename to pve-rack, #1104 review
    # finding 2) matches nothing since doku-netbox 0.5.1 (#1264): NetBox's HTTP 400 to the port filter of an unknown
    # device no longer stops every plan and sync.
    gone = copy.deepcopy(seed)
    gone["retired"] = [*gone.get("retired", []), {"path": "dcim/cables", "between": [["pve-infra", "nic0"], ["switch", "7"]],
                                                  "reason": "synthetic: a device renamed since"}]
    quiet = run(False, inventory=gone)
    assert quiet.operations == [], f"nothing to retire and nothing else changes: {quiet.operations}"
    # Serial numbers and hardware addresses go to NetBox, never to the output.
    printed = "\n".join(plan.operations + applied.operations + applied.review)
    assert not any(value in printed for value in (SERIAL, HOST_MAC, GUEST_MAC, "MEM-SYNTHETIC", "DISK-SYNTHETIC"))

    vms, ips, ports = "virtualization/virtual-machines", "ipam/ip-addresses", "dcim/interfaces"
    tags = {t["slug"]: t["id"] for t in api.objects["extras/tags"]}
    cluster = {c["name"]: c["id"] for c in api.objects["virtualization/clusters"]}
    role = {r["slug"]: r["id"] for r in api.objects["dcim/device-roles"]}
    platform = {p["slug"]: p["id"] for p in api.objects["dcim/platforms"]}
    device = {d["name"]: d for d in api.objects["dcim/devices"]}
    k3s = api.get(vms, name="k3s-server-01")
    assert k3s["cluster"] == cluster["doku-lab"] and k3s["tags"] == [tags["iac"]]
    assert k3s["custom_fields"] == {"proxmox_vmid": 310, "defined_in": sync.SOURCE_URL + "terraform/stacks/k3s"}
    assert k3s["memory"] == 4096 and k3s["device"] == device["pve-lab"]["id"], "sizing and host observed"
    # #1104: a machine bought and not connected is a lifecycle device with only what the operator stated: no serial,
    # port, cluster, rack or address until discovery; nothing observed is invented for it; created planned.
    planned = [d for d in seed["devices"] if d["name"].startswith("pve-k3s-")]
    assert {d["name"] for d in planned} == {"pve-k3s-01", "pve-k3s-02", "pve-k3s-03"}
    assert all(d.get("lifecycle") is True and "status" not in d for d in planned), "the lifecycle owns their status"
    for entry in planned:
        assert device[entry["name"]]["status"] == "planned" and not device[entry["name"]].get("serial"), entry["name"]
    for entry in planned:
        assert not set(entry) & {"serial", "ports", "cluster", "rack", "position", "address", "facts"}, entry["name"]
        made = device[entry["name"]]
        assert made["status"] == "planned" and not made.get("serial") and not made.get("cluster") and not made.get("rack")
        assert not [i for i in api.objects.get(ports, []) if i.get("device") == made["id"]], entry["name"]
    # A guest moved by hand before its root follows: NetBox records where it runs, and the difference is reported.
    moved = snapshots()
    next(g for g in moved["doku-lab"]["guests"] if g["vmid"] == 310)["node"] = "pve-core"
    elsewhere = run(False, observed=moved)
    assert any("vm k3s-server-01" in line and "device" in line for line in elsewhere.operations), elsewhere.operations
    assert any("host is 'pve-lab' in Git and 'pve-core' on Proxmox" in line for line in elsewhere.review)
    assert k3s["start_on_boot"] == "on" and api.get(vms, name="dns-01").get("start_on_boot", "off") == "off", "starts with its host: as Proxmox says"
    address = api.get(ips, address="192.168.0.40/24")
    assert address["assigned_object_type"] == "virtualization.vminterface" and k3s["primary_ip4"] == address["id"]
    service = api.get(ips, address="192.168.0.20/24")
    assert service["role"] == "secondary" and service["assigned_object_id"] == api.get(
        "virtualization/interfaces", virtual_machine=api.get(vms, name="dns-01")["id"], name="net0")["id"]
    assert api.get(ips, address="192.168.0.60/24")["role"] == "vip" and "assigned_object_id" not in api.get(ips, address="192.168.0.60/24")
    # Disks listed one by one: NetBox adds them up, so the total is not sent; without a list the total is.
    disks = {d["name"]: d for d in api.objects["virtualization/virtual-disks"] if d["virtual_machine"] == k3s["id"]}
    assert {n: d["size"] for n, d in disks.items()} == {"scsi0": 65536, "scsi1": 1024} and "disk" not in k3s
    assert api.get(vms, name="dns-01")["disk"] == 32768
    # A guest's hardware address is its port's primary one.
    net0 = api.get("virtualization/interfaces", virtual_machine=k3s["id"], name="net0")
    mac = api.get("dcim/mac-addresses", mac_address=GUEST_MAC)
    assert (mac["assigned_object_type"], mac["assigned_object_id"]) == ("virtualization.vminterface", net0["id"]) and net0["primary_mac_address"] == mac["id"]

    # Parameters automation reads: per site, platform and role, with the values the roots enforce.
    contexts = {c["name"]: c for c in api.objects["extras/config-contexts"]}
    assert contexts["role-k3s-server"]["roles"] == [role["k3s-server"]] and contexts["role-k3s-server"]["sites"] == []
    assert contexts["role-k3s-server"]["data"]["provisioning"]["vmid_range"] == [310, 349]
    assert contexts["site-network"]["data"]["network"]["dns_servers"] == ["192.168.0.20"]
    variables = (ROOT / "terraform/stacks/k3s/variables.tf").read_text()
    assert "k3s VMIDs are 310-349" in variables and "192.168.0.40-49/24" in variables, "the context repeats what the root enforces"
    # A range is tied to the machines that use it through an IPAM role of the same slug.
    address_role = {r["slug"]: r["id"] for r in api.objects["ipam/roles"]}
    assert api.get("ipam/ip-ranges", start_address="192.168.0.40/24")["role"] == address_role["k3s-server"]
    assert "role" not in api.get("ipam/ip-ranges", start_address="192.168.0.100/24")
    # Networks that exist only inside the cluster belong to no site.
    pods = api.get("ipam/prefixes", prefix="10.42.0.0/16")
    assert pods["role"] == address_role["kubernetes"] and "scope_id" not in pods and "scope_id" in api.get("ipam/prefixes", prefix="192.168.0.0/24")
    # The disposable-VM slots (TASK-058): a reserved block and four reserved addresses, written once from the lease
    # pool (inventory.yaml `leases`). A lease that sets its slot active is not undone by the next run.
    assert api.get("ipam/prefixes", prefix="192.168.0.240/29")["status"] == "reserved"
    slots = [api.get(ips, address=f"192.168.0.{n}/24") for n in range(241, 245)]
    assert [s["status"] for s in slots] == ["reserved"] * 4 and not any(s.get("tags") or s.get("assigned_object_id") for s in slots)
    assert [s["description"] for s in slots] == [f"Lease slot lab-disp-0{i} (VMID {900 + i})" for i in range(1, 5)]
    assert "disposable" in role
    slots[0]["status"] = "active"
    assert run(False).operations == [] and slots[0]["status"] == "active", "the lease owns the status of a slot"
    slots[0]["status"] = "reserved"
    services = {(s["parent_object_type"], s["parent_object_id"], s["name"]): s for s in api.objects["ipam/services"]}
    machine = "virtualization.virtualmachine"
    assert services[(machine, k3s["id"], "Kubernetes API")]["ports"] == [6443] and services[(machine, k3s["id"], "Ingress (Traefik)")]["ports"] == [80, 443]
    assert services[(machine, api.get(vms, name="dns-01")["id"], "DNS")]["protocol"] == "udp"
    assert services[("dcim.device", device["truenas"]["id"], "Forgejo")]["ports"] == [30142, 30143]
    # Git owns the contexts: a change made in NetBox is overwritten.
    api.get("extras/config-contexts", name="site-network")["data"] = {"network": {"gateway": "192.168.0.254"}}
    restored = run(True)
    assert any(op.startswith("update  config context site-network") for op in restored.operations)
    assert api.get("extras/config-contexts", name="site-network")["data"]["network"]["gateway"] == "192.168.0.1"
    assert run(False).operations == []

    # Hardware models: named, with their ports; a numbered range gives one port per number.
    switch_type = api.get("dcim/device-types", slug="qnap-qsw-m3216r-8s8t")
    assert switch_type["u_height"] == 1 and switch_type["model"] == "QSW-M3216R-8S8T"
    templates = {t["name"]: t["type"] for t in api.objects["dcim/interface-templates"] if t["device_type"] == switch_type["id"]}
    assert len(templates) == 17 and templates["1"] == "10gbase-t" and templates["16"] == "10gbase-x-sfpp" and templates["mgmt"] == "1000base-t"
    assert not [t for t in api.objects["dcim/device-types"] if "unknown" in t["slug"]], "no device type is called unknown"
    assert all(d["device_type"] == api.get("dcim/device-types", slug=e["type"])["id"] for e in seed["devices"] for d in [device[e["name"]]])
    # A device has the ports of its type and its own; bridge, aggregate and parent tie them together.
    port = {(p["device"], p["name"]): p for p in api.objects[ports]}
    core, nas, switch = device["pve-core"]["id"], device["truenas"]["id"], device["switch"]["id"]
    assert port[(core, "enp1s0np0")]["bridge"] == port[(core, "vmbr0")]["id"] and port[(core, "vmbr0")]["type"] == "bridge"
    assert port[(core, "amt")]["parent"] == port[(core, "nic0")]["id"] and port[(core, "amt")]["mgmt_only"] is True
    assert port[(nas, "enp1s0")]["lag"] == port[(nas, "bond0")]["id"] and port[(nas, "enp3s0")].get("lag") is None
    assert port[(core, "wlo1")]["enabled"] is False and len([p for p in port if p[0] == switch]) == 18
    assert device["pve-core"]["primary_ip4"] == api.get(ips, address="192.168.0.11/24")["id"]
    assert api.get(ips, address="192.168.0.11/24")["assigned_object_id"] == port[(core, "vmbr0")]["id"]
    # The names of the switch and of pfSense answer the ingress, not these addresses: no name is recorded on them.
    assert api.get(ips, address="192.168.0.3/24")["dns_name"] == "" == api.get(ips, address="192.168.0.1/24")["dns_name"]
    assert api.get(ips, address="192.168.0.20/24")["dns_name"] == "adguard.doku-lab.net"
    assert api.get(ips, address="192.168.0.3/24")["assigned_object_id"] == port[(switch, "vlan1")]["id"]
    # Observed on the host: serial number, link speed, hardware address of the physical port (not of the bridge),
    # processor, memory and disks; what the firmware calls unknown is left empty.
    assert device["pve-core"]["serial"] == SERIAL and "serial" not in device["pve-lab"]
    assert port[(core, "nic0")]["speed"] == 1000000 and "speed" not in port[(core, "vmbr0")]
    host_mac = api.get("dcim/mac-addresses", mac_address=HOST_MAC)
    assert host_mac["assigned_object_id"] == port[(core, "nic0")]["id"] and port[(core, "nic0")]["primary_mac_address"] == host_mac["id"]
    assert len([m for m in api.objects["dcim/mac-addresses"] if m["mac_address"] == HOST_MAC]) == 1
    items = {i["name"]: i for i in api.objects["dcim/inventory-items"] if i["device"] == core}
    assert set(items) == {"CPU", "Memory 1", "Memory 2", "nvme0n1"} and items["CPU"]["part_id"].startswith("11th Gen Intel")
    assert items["Memory 1"]["serial"] == "MEM-SYNTHETIC" and items["Memory 1"]["manufacturer"] == api.get("dcim/manufacturers", slug="kingston")["id"]
    assert "serial" not in items["Memory 2"] and "manufacturer" not in items["Memory 2"] and items["Memory 2"]["part_id"] == ""
    assert items["nvme0n1"]["description"] == "1000 GB nvme" and all(i["discovered"] is True for i in items.values())
    assert any("pve-core" in line and "reports a port enx0" in line for line in applied.review)
    assert any("pve-lab" in line and "no hardware facts read yet" in line for line in applied.review)
    # The cable to the switch is the one the host heard the switch announce.
    (cable,) = api.objects["dcim/cables"]
    assert cable["a_terminations"] == [{"object_type": "dcim.interface", "object_id": port[(core, "nic0")]["id"]}]
    assert cable["b_terminations"] == [{"object_type": "dcim.interface", "object_id": port[(switch, "8")]["id"]}]
    assert cable["tags"] == [tags["observed"]] and cable["status"] == "connected"
    moved = facts()
    moved["pve-core"]["neighbours"]["nic0"]["port_id"] = "3"
    replugged = run(True, seen=moved)
    assert len(api.objects["dcim/cables"]) == 1 and any("already has another cable" in line for line in replugged.review)
    stranger = facts()
    stranger["pve-core"]["neighbours"]["nic0"]["management_address"] = "192.168.0.250"
    assert any("not a device and port of inventory.yaml" in line for line in run(False, seen=stranger).review)
    # TASK-061: a switch that names its port by a hardware address (LLDP port id subtype MAC): the lines this script
    # formats show it shortened, as the package shows every one (doku_netbox.redact_text).
    stranger["pve-core"]["neighbours"]["nic0"]["port_id"] = "24:5e:be:00:00:09"
    heard = run(False, seen=stranger).review
    assert "device pve-core: port nic0 hears QSW-M3216R-8S8T (port 24:5e:be:…) which is not a device and port of inventory.yaml; " \
        "no cable recorded" in heard and not any("00:00:09" in line for line in heard)

    # Guests no root defines: created once, on the right cluster and host; containers marked as such. What
    # inventory.yaml describes has a role and is not flagged; what nobody described is.
    caddy, scratch = api.get(vms, name="caddy"), api.get(vms, name="scratch")
    assert caddy["cluster"] == cluster["homelab"] and set(caddy["tags"]) == {tags["discovered"], tags["lxc"]}
    assert caddy["role"] == role["legacy-service"] and caddy["description"].startswith("Caddy") and caddy["platform"] == platform["debian"]
    assert caddy["device"] == device["pve-lab-legacy"]["id"], "the old host is not the new pve-lab"
    # Nobody described this one: Proxmox says it is stopped and runs Linux, and it stays flagged.
    monitoring = api.get(vms, name="old-monitoring")
    assert monitoring["status"] == "offline" and monitoring["platform"] == platform["linux"] and tags["needs-review"] in monitoring["tags"]
    assert set(scratch["tags"]) == {tags["discovered"], tags["needs-review"]} and "role" not in scratch
    assert set(api.get(vms, name="print-server")["tags"]) == {tags["discovered"], tags["lxc"], tags["needs-review"]}, "described, but still to verify"
    assert api.get(vms, name="desktop")["role"] == role["desktop"] and api.get(vms, name="desktop")["platform"] == platform["windows-11"]
    assert any("scratch" in line and "no static address" in line for line in applied.review)
    assert not any("old-monitoring" in line and "no static address" in line for line in applied.review), "a stopped guest is not worth a line"
    # Unverified devices are flagged, verified ones are not; the backup server is a VM on the NAS, stopped.
    assert device["pve-lab-legacy"]["tags"] == [tags["needs-review"]] and device["pve-core"]["tags"] == [] and "pbs" not in device
    pbs = api.get(vms, name="pbs")
    assert (pbs["cluster"], pbs["device"], pbs["status"]) == (cluster["truenas"], device["truenas"]["id"], "offline")
    assert api.get(ips, address="192.168.0.15/24")["status"] == "reserved" and pbs["primary_ip4"] == api.get(ips, address="192.168.0.15/24")["id"]

    # A record flagged earlier loses the flag once inventory.yaml describes it; a person's own tag stays.
    api.get(vms, name="caddy")["tags"] = [tags["discovered"], tags["lxc"], tags["needs-review"], 777]
    api.get("dcim/devices", name="switch")["tags"] = [tags["needs-review"], 888]
    cleared = run(True)
    assert set(api.get(vms, name="caddy")["tags"]) == {tags["discovered"], tags["lxc"], 777}
    assert api.get("dcim/devices", name="switch")["tags"] == [888] and len(cleared.operations) == 2

    # What belongs to people survives: placement, asset tag, comments, tags, and the name of a discovered guest.
    # What Git states or a machine reports is put back.
    api.get("dcim/devices", name="pve-core").update(comments="left shelf", asset_tag="A-1", rack=55, description="edited in NetBox")
    api.get(vms, name="caddy").update(memory=1, name="caddy-renamed", comments="mine")
    api.get(vms, name="k3s-server-01")["tags"].append(12345)
    edited = run(True)
    assert len(edited.operations) == 2 and any(op.startswith("update  device pve-core: description:") for op in edited.operations)
    assert any(op.startswith("update  lxc caddy (homelab 204): memory: 1 -> 4096") for op in edited.operations)
    core_device = api.get("dcim/devices", name="pve-core")
    assert (core_device["comments"], core_device["asset_tag"], core_device["rack"]) == ("left shelf", "A-1", 55)
    assert api.get(vms, name="caddy-renamed")["comments"] == "mine" and api.get(vms, name="caddy-renamed")["memory"] == 4096
    assert any("name is 'caddy-renamed' in NetBox and 'caddy' on Proxmox" in line for line in edited.review)
    api.get(vms, name="caddy-renamed")["name"] = "caddy"

    # A rack and a place in it, stated in inventory.yaml, are written while NetBox has none; afterwards the
    # place belongs to NetBox.
    rack = api.get("dcim/racks", name="rack-01")
    assert (rack["u_height"], rack["width"], rack["form_factor"], rack["outer_depth"], rack["outer_unit"]) == (27, 19, "4-post-cabinet", 610, "mm")
    assert api.get("dcim/devices", name="switch")["rack"] == rack["id"] and "position" not in api.get("dcim/devices", name="switch")
    assert "rack" not in api.get("dcim/devices", name="access-point"), "only what is known to be in the rack is put there"
    racked = copy.deepcopy(seed)
    next(d for d in racked["devices"] if d["name"] == "switch").update(position=3, face="front")
    placed = run(True, inventory=racked)
    assert any(op.startswith("update  device switch:") and "position" in op for op in placed.operations)
    assert (api.get("dcim/devices", name="switch")["rack"], api.get("dcim/devices", name="switch")["position"]) == (rack["id"], 3)
    api.get("dcim/devices", name="switch")["position"] = 7
    assert run(True, inventory=racked).operations == [] and api.get("dcim/devices", name="switch")["position"] == 7
    # A cable nobody can read from a machine is stated in inventory.yaml.
    racked["cables"] = [{"a": ["truenas", "enp1s0"], "b": ["switch", 9], "type": "dac-passive"}]
    assert run(True, inventory=racked).operations == ["create  cable truenas enp1s0 - switch 9"]
    assert sorted(c.get("type", "") for c in api.objects["dcim/cables"]) == ["", "dac-passive"] and run(False, inventory=racked).operations == []

    # Git owns the IaC fields: a rename in Git is written, and the person's tag stays.
    renamed = [dict(MACHINES[0], name="k3s-server-99"), MACHINES[1]]
    result = run(True, machines=renamed)
    assert any(op.startswith("update  vm k3s-server-99: name: 'k3s-server-01' -> 'k3s-server-99'") for op in result.operations)
    assert any("name is 'k3s-server-99' in Git and 'k3s-server-01' on Proxmox" in line for line in result.review)
    assert api.get(vms, name="k3s-server-99")["tags"] == [tags["iac"], 12345]
    run(True)  # back to the real name

    # An address held by something else is never taken; a vanished guest and an undefined IaC record are reported.
    moved = [MACHINES[0], dict(MACHINES[1], address="192.168.0.24")]
    conflict = run(False, machines=moved)
    assert any("192.168.0.24/24 is assigned to another object" in line for line in conflict.review)
    assert not any("192.168.0.24" in op for op in conflict.operations)
    gone = snapshots()
    gone["legacy"]["guests"] = gone["legacy"]["guests"][:1]
    count = len(api.objects[vms])
    vanished = run(True, machines=MACHINES[:1], observed=gone)
    assert len(api.objects[vms]) == count, "nothing is deleted"
    assert any("old-monitoring" in line and "no longer on Proxmox" in line for line in vanished.review)
    assert any("dns-01" in line and "no root defines it" in line for line in vanished.review)
    flagged = api.get(vms, name="old-monitoring")
    assert tags["gone"] in flagged["tags"] and flagged["status"] == "decommissioning", "an out-of-date record says so"
    assert not run(False, machines=MACHINES[:1], observed=gone).operations, "flagged once"
    run(True)  # found again: the flag goes away, Proxmox decides the status again
    found = api.get(vms, name="old-monitoring")
    assert tags["gone"] not in found["tags"] and found["status"] == "offline"

    # An address a person entered without an owner is not handed to a discovered guest automatically.
    api.create(ips, {"address": "192.168.0.99/24", "status": "reserved", "description": "entered by hand"})
    lone = snapshots()
    lone["legacy"]["guests"].append(guest(215, "nas-proxy", "pve-lab", kind="lxc", ip="192.168.0.99/24"))
    unowned = run(True, observed=lone)
    assert any("nas-proxy" in line and "192.168.0.99/24 exists in NetBox without an owner" in line for line in unowned.review)
    assert "assigned_object_id" not in api.get(ips, address="192.168.0.99/24") and "primary_ip4" not in api.get(vms, name="nas-proxy")

    # An old snapshot may be planned from, never applied.
    stale = snapshots()
    stale["legacy"].update(age_hours=30, taken=(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=30)).isoformat())
    assert any("30 h old" in line for line in run(False, observed=stale).review)
    try:
        run(True, observed=stale)
    except SystemExit:
        pass
    else:
        raise AssertionError("a stale snapshot must not be applied")

    # The picture of a role in the topology diagram: one of the plugin's own files, by role id.
    icons = sync.role_icons(seed, api)
    assert icons[str(role["hypervisor"])] == "/static/netbox_topology_views/img/server.svg" and str(role["dns"]) not in icons
    assert "icon" not in api.get("dcim/device-roles", slug="hypervisor"), "the picture is the plugin's, not a field of the role"
    assert {r["icon"] for r in seed["roles"] if "icon" in r} <= {"server", "router", "switch", "wireless-ap", "storage", "backup", "firewall"}

    # Retired records: reported by the plan, removed only by the separate command, one named record at a time.
    api.create("dcim/manufacturers", {"name": "Unknown", "slug": "unknown"})
    api.create("dcim/devices", {"name": "pbs"})
    assert any("retired record still in NetBox: dcim/devices {'name': 'pbs'}" in line for line in run(False).review)
    removed = []

    def remove(path, object_id):
        if path == "dcim/manufacturers":
            raise RuntimeError("HTTP 409 Unable to delete object. 1 dependent objects were found")
        removed.append((path, object_id))
        api.objects[path] = [item for item in api.objects[path] if item["id"] != object_id]

    # A retired cable is named by its two ports: only the cable that joins exactly those two.
    wired = {"path": "dcim/cables", "between": [["access-point", "eth0"], ["switch", 3]], "reason": "test"}
    ends = [api.list("dcim/interfaces", {"device": name, "name": port})[0]["id"] for name, port in (("access-point", "eth0"), ("switch", "3"), ("switch", "4"), ("pfsense", "wan"))]
    assert sync.retired_records(api, wired)[1] == [], "no cable yet"
    first, second = (api.create("dcim/cables", {"a_terminations": [{"object_type": "dcim.interface", "object_id": a}],
                                                "b_terminations": [{"object_type": "dcim.interface", "object_id": b}]}) for a, b in (ends[:2], ends[2:]))
    assert [c["id"] for c in sync.retired_records(api, wired)[1]] == [first["id"]]
    assert sync.retired_records(api, {**wired, "between": [["access-point", "eth0"], ["switch", "4"]]})[1] == [], "two cables, not one"
    assert sync.retired_records(api, {**wired, "between": [["access-point", "eth0"], ["switch", "2"]]})[1] == [], "a port without cable"
    api.objects["dcim/cables"] = [c for c in api.objects["dcim/cables"] if c["id"] not in (first["id"], second["id"])]
    for port in api.objects["dcim/interfaces"]:
        if port["id"] in ends:
            port.pop("cable", None)
    lines, refused = sync.prune(seed, api, remove)
    paths = [path for path, _ in removed]
    assert refused == 1 and paths.count("dcim/devices") == 1, "only what inventory.yaml retires, and NetBox may refuse"
    # A cluster that no longer exists: every record of it goes (`every: true`), then the cluster itself.
    assert paths.count("virtualization/virtual-machines") >= 2 and paths[-1] != "dcim/devices"
    assert set(paths) == {"dcim/devices", "virtualization/virtual-machines", "virtualization/clusters"}
    assert not api.list("virtualization/clusters", {"name": "homelab"}), "nothing of that cluster is left"
    assert api.objects["virtualization/virtual-machines"], "the guests of the other cluster stay"
    # NetBox refuses a filter on a cluster it no longer has: the entries that name it are simply gone.
    strict = api.list

    def refusing(path, query=None):
        if path == "virtualization/virtual-machines" and (query or {}).get("cluster") == "homelab":
            raise RuntimeError("HTTP 400 Select a valid choice. homelab is not one of the available choices.")
        return strict(path, query)

    api.list = refusing
    again, refused_again = sync.prune(seed, api, remove)
    api.list = strict
    assert sum("'cluster': 'homelab'" in line and line.startswith("gone") for line in again) >= 3 and refused_again == 1
    assert any(line.startswith("removed  dcim/devices {'name': 'pbs'}") for line in lines)
    assert any(line.startswith("refused  dcim/manufacturers {'slug': 'unknown'}") for line in lines)
    assert sum(line.startswith("gone") for line in lines) == len(seed["retired"]) - 4


OFFLINE_NODE = "pve-core"
NODES = ("pve-compute", "pve-core", "pve-infra", "pve-lab", "pve-management")
ON_CORE = [  # the five guests of pve-core on 2026-12-07: four the roots define, one discovered container (a tunnel end)
    {"name": "k3s-server-02", "vmid": 311, "node": OFFLINE_NODE, "address": "192.168.0.41", "role": "k3s-server", "platform": "debian-13", "root": "k3s"},
    {"name": "pg-01", "vmid": 361, "node": OFFLINE_NODE, "address": "192.168.0.61", "role": "postgresql", "platform": "debian-13", "root": "postgresql"},
    {"name": "dns-01", "vmid": 370, "node": OFFLINE_NODE, "address": "192.168.0.70", "role": "dns", "platform": "debian-13", "root": "dns"},
    {"name": "infra-edge-02", "vmid": 373, "node": OFFLINE_NODE, "address": "192.168.0.23", "role": "edge", "platform": "debian-13", "root": "edge"},
]
CORE_MACHINES = [MACHINES[0], *ON_CORE]  # with k3s-server-01 (310) on pve-lab, which stays observed


def core_snapshot(offline=False, unknown=(), gone=(), memory_310=4096):
    """doku-lab as `discover` writes it: five nodes, and the guests of pve-core either described (the node is up) or
    as Proxmox lists them while the node is down: no name, state unknown, no size, no configuration."""
    taken = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=6)).isoformat(timespec="seconds")
    guests = [guest(310, "k3s-server-01", "pve-lab", ip="192.168.0.40/24", memory=memory_310), guest(999, "scratch", "pve-lab")]
    for m in ON_CORE:
        guests.append(guest(m["vmid"], m["name"], OFFLINE_NODE, kind="lxc" if m["vmid"] == 373 else "qemu", ip=m["address"] + "/24",
                            memory=8192, disks=[("scsi0", 65536)] if m["vmid"] == 311 else ()))
    guests.append(guest(306, "ts-router-01", OFFLINE_NODE, kind="lxc", ip="192.168.0.36/24", ostype="debian"))
    if offline:
        guests = [g if g["node"] != OFFLINE_NODE else
                  {"vmid": g["vmid"], "name": None, "node": OFFLINE_NODE, "type": g["type"], "status": "unknown", "vcpus": None,
                   "memory_mb": 0, "disk_mb": 0, "nics": [], "disks": [], "ostype": None} for g in guests]
    for g in guests:
        if g["vmid"] in unknown:
            g.update(status="unknown", name=None, vcpus=None, memory_mb=0, disk_mb=0, nics=[], disks=[], ostype=None)
            g.pop("onboot", None)
    return {"doku-lab": {"taken": taken, "age_hours": 0.1, "cluster": "doku-lab",
                         "nodes": [{"name": n, "online": not (offline and n == OFFLINE_NODE)} for n in NODES],
                         "guests": sorted((g for g in guests if g["vmid"] not in gone), key=lambda g: g["vmid"])}}


def lifecycle_serial():
    """#1104, comment 4914: the serial a host reports is added to its planned create only through the package's
    lifecycle check. A device under the lifecycle (`lifecycle: true`) is created without it, the review says so, and
    its parts are left to the lifecycle; without the mark the serial is written as before (TASK-053)."""
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []

    def create(inventory):
        plan = sync.reconcile(inventory, MACHINES, {"doku-lab": snapshots()["doku-lab"]}, FakeNetBox(), False, facts())
        op = next(op for op in plan.plan.operations if op.action == "create" and op.path == "dcim/devices" and op.body.get("name") == "pve-core")
        return op, plan

    op, plan = create(copy.deepcopy(seed))
    assert op.body.get("serial") == SERIAL, "without the mark the reported serial is written (unchanged)"
    assert any(o.path == "dcim/inventory-items" for o in plan.plan.operations)
    marked = copy.deepcopy(seed)
    next(entry for entry in marked["devices"] if entry["name"] == "pve-core")["lifecycle"] = True
    op, plan = create(marked)
    assert "serial" not in op.body, op.body
    assert "device pve-core: serial belong to the lifecycle of this host; not written by the synchronization" in plan.review, plan.review
    assert not any(SERIAL in str(o.body) for o in plan.plan.operations), "the serial is in no operation of the plan"


def offline_node():
    """A node that is down (pve-core, 2026-12-07): Proxmox lists its guests without describing them. They are not
    observed: nothing about them is planned or written, one review line names them, the other changes still apply,
    and they are compared again once the node is back. A guest gone from a node that is up is still reported."""
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    overlay = {"306": {"hostname": "ts-router-01", "addresses": ["100.64.0.6"], "routes": ["192.168.0.0/24"],
                       "dns_name": "ts-router-01.synthetic.ts.net", "version": "1.102.4", "online": True}}
    api = FakeNetBox()

    def run(apply, observed, machines=CORE_MACHINES):
        return sync.reconcile(seed, machines, observed, api, apply, {}, overlay)

    run(True, core_snapshot())
    assert run(False, core_snapshot()).operations == [], "the healthy state is in NetBox"
    vms = "virtualization/virtual-machines"
    held = {vmid: api.get(vms, name=name) for vmid, name in ((311, "k3s-server-02"), (306, "ts-router-01"))}
    before = copy.deepcopy(api.objects)
    assert held[311]["memory"] == 8192 and api.get("virtualization/virtual-disks", virtual_machine=held[311]["id"])["size"] == 65536

    # pve-core is down, and k3s-server-01 (on pve-lab) really changed: only that change is planned.
    down = core_snapshot(offline=True, memory_310=8192)
    plan = run(False, down)
    names = ("k3s-server-02", "pg-01", "dns-01", "infra-edge-02", "ts-router-01", "None", "doku-lab 3")
    assert plan.operations == ["update  vm k3s-server-01: memory: 4096 -> 8192"], plan.operations
    line = ("doku-lab: Proxmox node pve-core is offline: 5 guest(s) not observed (306 ts-router-01, 311 k3s-server-02, 361 pg-01, 370 dns-01, "
            "373 infra-edge-02); NetBox keeps what it holds for them, they are compared again once Proxmox describes them")
    assert plan.review.count(line) == 1, plan.review
    assert not [r for r in plan.review if r != line and any(name in r for name in names)], plan.review
    assert not any("on Proxmox" in r or "not defined" in r or "nothing read" in r for r in plan.review), plan.review

    # apply: that one write, nothing about the five guests (their records, ports, disks, addresses, tunnel end), and
    # the command ends 0 with the review line printed.
    writes = len(api.writes)
    saved = {name: getattr(sync, name) for name in ("load_seed", "load_snapshots", "load_iac", "load_facts", "NetBox", "OVERLAY", "CONFLICTS")}
    printed = []
    reports = tempfile.TemporaryDirectory()
    try:
        sync.CONFLICTS = Path(reports.name) / "sync-conflicts.txt"  # never the checkout's report
        sync.load_seed, sync.load_iac, sync.load_facts = (lambda: seed), (lambda _: CORE_MACHINES), (lambda _: {})
        sync.load_snapshots = lambda _: ({k: dict(v) for k, v in core_snapshot(offline=True, memory_310=8192).items()}, [])
        sync.NetBox, sync.OVERLAY = (lambda url, token: api), ROOT / ".local/netbox/absent-in-tests.json"
        sync.os.environ["NETBOX_SYNC_TOKEN"] = "synthetic-token"
        sync.print = lambda *args, **kw: printed.append(" ".join(str(a) for a in args))
        sync.main(["sync"])  # SystemExit here would be a failed autosync
    finally:
        del sync.print
        sync.os.environ.pop("NETBOX_SYNC_TOKEN", None)
        for name, value in saved.items():
            setattr(sync, name, value)
        reports.cleanup()
    assert api.writes[writes:] == [("update", vms, api.get(vms, name="k3s-server-01")["id"])], api.writes[writes:]
    assert f"review: {line}" in printed, printed
    after = copy.deepcopy(api.objects)
    after[vms] = [vm for vm in after[vms] if vm["name"] != "k3s-server-01"]
    before[vms] = [vm for vm in before[vms] if vm["name"] != "k3s-server-01"]
    assert after == before, "nothing else in NetBox changed"
    assert run(False, down).operations == [], "and the next run while the node is down changes nothing"

    # The node is back: its guests are compared again, as before (a size that changed meanwhile is written).
    back = core_snapshot(memory_310=8192)
    next(g for g in back["doku-lab"]["guests"] if g["vmid"] == 361)["memory_mb"] = 16384
    plan = run(False, back)
    assert plan.operations == ["update  vm pg-01: memory: 8192 -> 16384"] and not any("not observed" in r for r in plan.review), (plan.operations, plan.review)

    # A guest gone from a node that is up is reported as before (a root's, and a discovered one flagged), even while
    # pve-core is down.
    gone = core_snapshot(offline=True, memory_310=8192, gone=(310, 999))
    plan = run(False, gone)
    assert "vm k3s-server-01: defined in Git (VMID 310) but not found on Proxmox" in plan.review
    assert any(r.startswith("vm scratch (doku-lab 999): in NetBox but no longer on Proxmox") for r in plan.review), plan.review
    assert any(op.startswith("update  vm scratch (doku-lab 999): status: 'active' -> 'decommissioning'") for op in plan.operations), plan.operations
    assert not any(any(n in op for n in names[:5]) for op in plan.operations), plan.operations

    # The rulings: a guest Proxmox reports as `unknown` on a node that is up is not observed either (Proxmox says it
    # cannot describe it); a guest of a node that is down is not observed even if the resource list still carries
    # values for it (its configuration, disks and ports cannot be read); a guest without a name on a node that is up,
    # in a known state, is observed and today's review line stays.
    plan = run(False, core_snapshot(unknown=(310,), memory_310=8192))
    assert plan.operations == [] and ("doku-lab: Proxmox node pve-lab reports 1 guest(s) in state unknown: 1 guest(s) not observed (310 k3s-server-01); "
                                      "NetBox keeps what it holds for them, they are compared again once Proxmox describes them") in plan.review, plan.review
    cached = core_snapshot(offline=True)
    for g in cached["doku-lab"]["guests"]:
        if g["node"] == OFFLINE_NODE:
            g.update(name={306: "ts-router-01"}.get(g["vmid"], next((m["name"] for m in ON_CORE if m["vmid"] == g["vmid"]), None)), vcpus=2, memory_mb=4096,
                     disk_mb=32768, status="running")
    plan = run(False, cached)
    assert plan.operations == ["update  vm k3s-server-01: memory: 8192 -> 4096"] and line in plan.review, (plan.operations, plan.review)
    nameless = core_snapshot(memory_310=8192)
    next(g for g in nameless["doku-lab"]["guests"] if g["vmid"] == 310)["name"] = None
    plan = run(False, nameless)
    assert "vm k3s-server-01: name is 'k3s-server-01' in Git and None on Proxmox" in plan.review and not any("not observed" in r for r in plan.review)
    # A snapshot without node states (written before they were recorded) behaves as before.
    old = core_snapshot(memory_310=8192)
    del old["doku-lab"]["nodes"]
    assert run(False, old).operations == []


def wireless_and_tunnels():
    """Wi-Fi networks come from the private file and sit on the radios; a tunnel's ends are what its members report."""
    seed = second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text()))
    assert seed["wireless_lans"] == [], "the names of the Wi-Fi networks are not in Git"
    radios = [p["name"] for p in next(t for t in seed["device_types"] if t["slug"] == "tp-link-eap720")["ports"] if p.get("rf_role") == "ap"]
    assert radios == ["wlan0", "wlan1"]
    inventory = copy.deepcopy(seed)
    inventory["wireless_lans"] = [{"ssid": "synthetic-net", "group": "Home", "auth_type": "wpa-personal", "auth_cipher": "aes",
                                   "description": "Fixture", "radios": [["access-point", "wlan0"], ["access-point", "wlan1"]]}]
    observed = snapshots()
    observed["doku-lab"]["guests"] += [guest(306, "ts-router-01", "pve-core", kind="lxc", ip="192.168.0.36/24", ostype="debian"),
                                       guest(307, "ts-router-02", "pve-management", kind="lxc", ip="192.168.0.37/24", ostype="debian")]
    overlay = {"306": {"hostname": "ts-router-01", "addresses": ["100.64.0.6"], "routes": ["192.168.0.0/24"],
                       "dns_name": "ts-router-01.synthetic.ts.net", "version": "1.102.4", "online": True}}
    api = FakeNetBox()

    def run(apply, seen=overlay):
        return sync.reconcile(inventory, MACHINES, observed, api, apply, facts(), seen)

    plan = run(False)
    assert not api.writes and {"create  wireless LAN synthetic-net", "create  tunnel tailscale-lan", "create  tunnel group tailscale"} <= set(plan.operations)
    run(True)
    assert run(False).operations == [], f"a second run changes nothing: {run(False).operations}"

    network = api.get("wireless/wireless-lans", ssid="synthetic-net")
    assert network["auth_type"] == "wpa-personal" and "auth_psk" not in network, "the passphrase is never recorded"
    assert network["group"] == api.get("wireless/wireless-lan-groups", slug="home")["id"] and network["scope_type"] == "dcim.site"
    point = api.get("dcim/devices", name="access-point")["id"]
    for name in radios:
        radio = api.get("dcim/interfaces", device=point, name=name)
        assert radio["rf_role"] == "ap" and radio["wireless_lans"] == [network["id"]]
    uplink = api.get("dcim/interfaces", device=point, name="eth0")
    assert uplink["poe_mode"] == "pd" and "wireless_lans" not in uplink and "rf_role" not in uplink
    wrong = copy.deepcopy(inventory)
    wrong["wireless_lans"][0]["radios"] = [["access-point", "eth0"]]
    for bad in (wrong, {**inventory, "wireless_lans": [{"ssid": "x", "radios": [["access-point", "wlan9"]]}]}):
        try:
            sync.reconcile(bad, MACHINES, observed, FakeNetBox(), False, facts(), overlay)
        except SystemExit:
            pass
        else:
            raise AssertionError("a wireless LAN on a port that is not a radio of the device must be refused")

    # The tunnel: the router that reported gets its port, its tailnet address and its end; the other is reported.
    tunnel = api.get("vpn/tunnels", name="tailscale-lan")
    assert tunnel["encapsulation"] == "wireguard" and tunnel["group"] == api.get("vpn/tunnel-groups", slug="tailscale")["id"]
    router = api.get("virtualization/virtual-machines", name="ts-router-01")
    assert router["role"] == api.get("dcim/device-roles", slug="tailscale-router")["id"]
    assert api.get("extras/tags", slug="needs-review")["id"] not in router["tags"]
    port = api.get("virtualization/interfaces", virtual_machine=router["id"], name="tailscale0")
    assert "advertises 192.168.0.0/24" in port["description"]
    inside = api.get("ipam/ip-addresses", address="100.64.0.6/32")
    assert inside["assigned_object_id"] == port["id"] and inside["dns_name"] == "ts-router-01.synthetic.ts.net"
    (end,) = api.objects["vpn/tunnel-terminations"]
    assert end["tunnel"] == tunnel["id"] and end["termination_id"] == port["id"] and end["role"] == "peer"
    assert end["outside_ip"] == api.get("ipam/ip-addresses", address="192.168.0.36/24")["id"], "the LAN address is the outside of the tunnel"
    assert any("ts-router-02" in line and "make netbox-discover-tailscale" in line for line in run(False).review)
    assert not any("ts-router-01" in line for line in run(False).review)
    assert any("ts-router-01" in line and "netbox-discover-tailscale" in line for line in run(False, seen=None).review)

    # The private file may only add Wi-Fi networks; anything else there is refused.
    with tempfile.TemporaryDirectory(prefix="netbox-private-") as directory:
        private = Path(directory) / "private.yaml"
        private.write_text(yaml.safe_dump({"wireless_lans": inventory["wireless_lans"]}))
        original = sync.PRIVATE
        sync.PRIVATE = private
        try:
            assert [n["ssid"] for n in sync.load_seed()["wireless_lans"]] == ["synthetic-net"]
            private.write_text(yaml.safe_dump({"devices": []}))
            try:
                sync.load_seed()
            except SystemExit:
                pass
            else:
                raise AssertionError("the private file must not replace what Git owns")
        finally:
            sync.PRIVATE = original

    # A guest that moved keeps its name: the retired record is the one of the old cluster only.
    old = api.create("virtualization/virtual-machines", {"name": "ts-router-01", "cluster": api.get("virtualization/clusters", name="homelab")["id"]})
    removed = []
    lines, refused = sync.prune({**seed, "retired": FORMER_RETIRED}, api, lambda path, object_id: removed.append((path, object_id)))
    assert ("virtualization/virtual-machines", old["id"]) in removed and ("virtualization/virtual-machines", router["id"]) not in removed
    assert refused == 0 and any(line.startswith("removed  virtualization/virtual-machines {'name': 'ts-router-01', 'cluster': 'homelab'}") for line in lines)


def allocation():
    """A root's plan is compared with NetBox before its checksum is printed: a VMID or an address of another
    machine is a conflict; without NetBox the check passes and says that it did not run."""
    plan = {"planned_values": {"root_module": {"child_modules": [{"resources": [
        {"type": "proxmox_virtual_environment_vm", "values": {"name": "k3s-server-01", "vm_id": 310, "node_name": "pve-lab",
                                                              "initialization": [{"ip_config": [{"ipv4": [{"address": "192.168.0.40/24"}]}]}]}},
        {"type": "proxmox_virtual_environment_vm", "values": {"name": "k3s-agent-01", "vm_id": 320, "node_name": "pve-core",
                                                              "initialization": [{"ip_config": [{"ipv4": [{"address": "dhcp"}]}]}]}},
        {"type": "terraform_data", "values": {"name": "not a machine"}}]}]}}}
    machines = sync.planned_machines(plan)
    assert [vars(m) for m in machines] == [{"name": "k3s-server-01", "vmid": 310, "node": "pve-lab", "addresses": ["192.168.0.40/24"]},
                                           {"name": "k3s-agent-01", "vmid": 320, "node": "pve-core", "addresses": []}]
    api = FakeNetBox()
    assert sync.allocation(machines, api, "doku-lab") == ([], ["NetBox has no cluster doku-lab; nothing to compare with"])
    seed = second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text()))
    sync.reconcile(seed, MACHINES, snapshots(), api, True, {})
    writes = len(api.writes)
    conflicts, notes = sync.allocation(machines, api, "doku-lab")
    assert conflicts == [] and notes == ["k3s-agent-01: VMID 320 and no fixed address are free in NetBox"]
    taken = [type(machines[0])(name="k3s-agent-01", vmid=370, node="pve-core", addresses=["192.168.0.40/24", "192.168.0.11/24", "192.168.0.60/24"])]
    conflicts, notes = sync.allocation(taken, api, "doku-lab")
    assert conflicts == ["k3s-agent-01: VMID 370 is dns-01 in NetBox", "k3s-agent-01: 192.168.0.40/24 belongs to k3s-server-01 in NetBox",
                         "k3s-agent-01: 192.168.0.11/24 belongs to pve-core in NetBox"]
    assert len(notes) == 1 and "192.168.0.60/24 is in NetBox without a machine (PostgreSQL primary" in notes[0]
    assert len(api.writes) == writes, "the check only reads"
    # Every root that creates VMs runs the check after saving its plan and before printing the checksum.
    make = (ROOT / "Makefile").read_text()
    for root in seed["iac_roots"]:
        (line,) = re.findall(rf"^\t\$\(call NETBOX_ALLOCATION,{re.escape(root['root'])},\$\((\w+)_PLAN\)\)$", make, re.M)
        recipe = make[make.rindex("\n\n", 0, make.index(f"$(call NETBOX_ALLOCATION,{root['root']},")):]
        # A root may pass variables to its plan (the validation guest's memory figures): they stand before -out.
        # The container roots add their adoption options through CONTAINER_PLAN_OPTIONS (#1101).
        saved_plan = re.search(rf"plan -input=false(?: -var \S+)*(?:\$\(call CONTAINER_PLAN_OPTIONS,{line}\))? -out=\$\({line}_PLAN\)", recipe)
        assert saved_plan, f"{root['root']}: the recipe saves no plan"
        assert saved_plan.start() < recipe.index("NETBOX_ALLOCATION") < recipe.index("shasum -a 256")
    macro = re.search(r"^define NETBOX_ALLOCATION\n(.*?)^endef", make, re.M | re.S).group(1)
    assert "check-plan $(1) $(2)" in macro and "exit 3" in macro and "allocation check skipped" in macro
    # Without a token nothing is asked of NetBox and nothing fails.
    import contextlib
    import io
    import os
    saved = os.environ.pop("NETBOX_READ_TOKEN", None)
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sync.cmd_check_plan(seed, ["k3s", "k3s.tfplan"])
        assert "allocation check skipped: no NETBOX_READ_TOKEN" in out.getvalue()
    finally:
        if saved is not None:
            os.environ["NETBOX_READ_TOKEN"] = saved


def host_facts():
    """The script run on the hosts only reads and listens; its decoding of the switch's announcement is checked
    on a frame built here."""
    path = ROOT / "scripts/host-facts.py"
    source = path.read_text()
    assert not re.search(r"open\([^)]*['\"][wa]\+?b?['\"]|\.write_text|\.send(to)?\(|subprocess\.(run|Popen)\([^)]*shell=True|os\.(remove|unlink|system)", source)
    commands = set(re.findall(r'run\("([a-z0-9]+)"', source))
    assert commands == {"dmidecode", "lsblk", "lspci", "ethtool", "ip", "pveversion"}, commands
    spec_ = importlib.util.spec_from_file_location("host_facts", path)
    module = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(module)

    def tlv(kind, value):
        return ((kind << 9) | len(value)).to_bytes(2, "big") + value

    frame = (bytes(14) + tlv(1, b"\x04" + bytes.fromhex("245ebe000001")) + tlv(2, b"\x07" + b"8") + tlv(5, b"QSW-M3216R-8S8T")
             + tlv(8, bytes([5, 1, 192, 168, 0, 116, 2, 0, 0, 0, 1, 0])) + tlv(0, b"") + tlv(5, b"after the end"))
    assert module.decode_lldp(frame) == {"chassis_id": "24:5E:BE:00:00:01", "port_id": "8", "system_name": "QSW-M3216R-8S8T",
                                         "management_address": "192.168.0.116"}
    assert module.lldp([], 5) == {}, "nothing to listen on: returns at once"


def discovery():
    """The Proxmox client can only read; the snapshot keeps what the API says and skips templates."""
    assert [name for name in vars(sync.Proxmox) if not name.startswith("_")] == ["get"]
    assert sync.parse_nic("virtio=bc:24:11:91:6f:c6,bridge=vmbr0") == {"mac": "BC:24:11:91:6F:C6", "bridge": "vmbr0", "ip": None}
    assert sync.parse_nic("name=eth0,bridge=vmbr0,hwaddr=BC:24:11:C4:3D:9D,ip=192.168.0.24/24,gw=192.168.0.1")["ip"] == "192.168.0.24/24"
    assert sync.parse_nic("name=eth0,bridge=vmbr0,hwaddr=BC:24:11:C4:3D:9D,ip=dhcp")["ip"] is None

    class Client:
        paths = []

        def get(self, path):
            self.paths.append(path)
            if path == "/cluster/status":
                return [{"type": "cluster", "name": "doku-lab"}, {"type": "node", "name": "pve-core", "ip": "192.168.0.11", "online": 1},
                        {"type": "node", "name": "gone", "online": 0}]
            if path == "/cluster/resources?type=vm":
                return [{"vmid": 311, "name": "k3s-server-02", "node": "pve-core", "type": "qemu", "status": "running", "maxcpu": 4,
                         "maxmem": 8 * 2**30, "maxdisk": 64 * 2**30},
                        {"vmid": 9000, "name": "template", "node": "pve-core", "type": "qemu", "status": "stopped", "template": 1}]
            if path.endswith("/status"):
                return {"cpuinfo": {"model": "cpu", "cpus": 16}, "memory": {"total": 32 * 2**30}, "pveversion": "pve-manager/9"}
            if path.endswith("/network"):
                return [{"iface": "vmbr0", "type": "bridge", "cidr": "192.168.0.11/24", "bridge_ports": "nic0", "active": 1},
                        {"iface": "nic0", "type": "eth", "active": 1}, {"iface": "tap311i0", "type": "unknown"}]
            if path.endswith("/qemu/311/config"):
                return {"net0": "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0", "ipconfig0": "ip=192.168.0.41/24,gw=192.168.0.1", "ostype": "l26", "onboot": 1,
                        "scsi0": "local-lvm:vm-311-disk-0,iothread=1,size=64G", "scsi1": "local-lvm:vm-311-disk-1,size=512M",
                        "ide2": "local:iso/debian.iso,media=cdrom,size=700M", "efidisk0": "local-lvm:vm-311-disk-2,size=4M"}
            raise AssertionError(path)

    class Limited(Client):
        """A token without Sys.Audit: no cluster status, no node details; guests are still listed."""

        def get(self, path):
            if path == "/nodes":
                return [{"node": "pve-core", "status": "online"}]
            if path == "/cluster/status" or path.endswith(("/status", "/network")):
                raise RuntimeError("HTTP 403 Permission check failed (/, Sys.Audit)")
            return super().get(path)

    limited = sync.discover("doku-lab", {}, Limited())
    # What could not be read is recorded (doku-netbox 0.3.0 and later): the node answered, its details did not come.
    assert limited["cluster"] is None and limited["nodes"] == [{"name": "pve-core", "ip": None, "online": True, "interfaces": [],
                                                                "missing": ["node details (RuntimeError)"], "answered": True}]
    assert [g["vmid"] for g in limited["guests"]] == [311] and limited["guests"][0]["observed"] is True
    assert limited["completeness"]["complete"] is True

    snapshot = sync.discover("doku-lab", {}, Client())
    assert snapshot["cluster"] == "doku-lab" and [n["name"] for n in snapshot["nodes"]] == ["gone", "pve-core"]
    # A node offline did not answer: the discovery is incomplete, and nothing missing from it is decided gone.
    assert [n["answered"] for n in snapshot["nodes"]] == [False, True] and snapshot["completeness"]["complete"] is False
    assert snapshot["completeness"]["nodes_not_answered"] == ["gone"]
    assert snapshot["nodes"][1]["interfaces"] == [
        {"name": "nic0", "type": "eth", "cidr": None, "active": True, "ports": []},
        {"name": "vmbr0", "type": "bridge", "cidr": "192.168.0.11/24", "active": True, "ports": ["nic0"]}], "bridges and ports, not what a guest adds"
    (found,) = snapshot["guests"]
    assert (found["vmid"], found["memory_mb"], found["disk_mb"], found["nics"][0]["ip"]) == (311, 8192, 65536, "192.168.0.41/24")
    # Disks one by one, without the optical drive and the firmware volume; the system kind as Proxmox names it.
    assert found["onboot"] is True
    assert found["ostype"] == "l26" and found["disks"] == [{"name": "scsi0", "storage": "local-lvm", "size_mb": 65536},
                                                           {"name": "scsi1", "storage": "local-lvm", "size_mb": 512}]
    assert sync.parse_disk("rootfs", "local-lvm:vm-204-disk-0,size=8G") == {"name": "rootfs", "storage": "local-lvm", "size_mb": 8192}
    assert sync.parse_disk("scsi2", "/dev/disk/by-id/ata-X,size=8T") is None and sync.parse_disk("mp0", "/mnt/data,mp=/data") is None


def export():
    """The copy for Git: one sorted file per kind, without dates, addresses of the API or counters."""
    import tempfile

    class Api:
        def list(self, path, query=None):
            if path == "dcim/devices":
                return [{"id": 2, "url": "https://x/api/dcim/devices/2/", "display": "b", "name": "b", "created": "2026", "last_updated": "2026",
                         "site": {"id": 1, "url": "https://x/1", "name": "doku-lab", "slug": "doku-lab"}, "status": {"value": "active", "label": "Active"},
                         "interface_count": 3, "comments": "", "tags": [{"id": 5, "url": "https://x/5", "slug": "iac", "name": "IaC"}],
                         "config_context": {"merged": True}},
                        {"id": 1, "url": "u", "display": "a", "name": "a", "created": "2025", "last_updated": "2026", "site": None, "status": None}]
            if path == "extras/config-contexts":
                return [{"id": 1, "url": "u", "name": "site-network", "data": {"network": {"gateway": "192.168.0.1"}}, "sites": []}]
            return []

    with tempfile.TemporaryDirectory() as tmp:
        written = sync.export(Api(), Path(tmp))
        assert written["dcim-devices.yaml"] == 2 and len(written) == len(sync.EXPORTED)
        devices = yaml.safe_load((Path(tmp) / "dcim-devices.yaml").read_text())
        assert devices == [{"id": 1, "name": "a"}, {"id": 2, "name": "b", "site": "doku-lab", "status": "active", "tags": ["iac"]}]
        contexts = yaml.safe_load((Path(tmp) / "extras-config-contexts.yaml").read_text())
        assert contexts == [{"id": 1, "name": "site-network", "data": {"network": {"gateway": "192.168.0.1"}}}]
        first = (Path(tmp) / "dcim-devices.yaml").read_text()
        sync.export(Api(), Path(tmp))
        assert (Path(tmp) / "dcim-devices.yaml").read_text() == first, "an unchanged inventory gives an unchanged file"


def documentation():
    """The inventory page: generated from what the API returns, the same text for the same inventory, without
    serial numbers, hardware addresses or the names of personal machines."""
    def related(name, **more):
        return {"id": 1, "url": "https://x/1", "display": name, "name": name, **more}

    data = {
        "dcim/devices": [{"name": "switch", "role": related("Switch"), "status": {"value": "active", "label": "Active"}, "serial": "SERIAL-1",
                          "device_type": {"id": 1, "model": "QSW-M3216R-8S8T", "slug": "q", "manufacturer": related("QNAP")},
                          "primary_ip4": {"id": 9, "address": "192.168.0.116/24"}, "rack": related("rack-01"), "position": 3.0,
                          "tags": [{"slug": "needs-review"}], "description": "Core | switch"},
                         {"name": "pve-core", "role": related("Hypervisor"), "status": {"value": "active", "label": "Active"}, "tags": [],
                          "device_type": {"id": 2, "model": "ThinkStation P350 Tiny", "manufacturer": related("Lenovo")}, "description": ""}],
        "dcim/cables": [{"a_terminations": [{"object": {"name": "nic0", "device": related("pve-core")}}],
                         "b_terminations": [{"object": {"name": "8", "device": related("switch")}}], "tags": [{"slug": "observed"}], "type": None}],
        "dcim/inventory-items": [{"device": related("pve-core"), "name": "nvme0n1", "role": related("Disk"), "part_id": "KINGSTON", "serial": "DISK-1",
                                  "description": "1000 GB nvme"}],
        "ipam/prefixes": [{"prefix": "192.168.0.0/24", "role": None, "status": {"value": "active", "label": "Active"}, "description": "LAN"},
                          {"prefix": "10.42.0.0/16", "role": related("Kubernetes"), "status": {"value": "active", "label": "Active"}, "description": "pods"},
                          {"prefix": "100.64.0.0/10", "role": related("overlay", slug="overlay"), "status": {"value": "container", "label": "Container"},
                           "description": "tailnet"}],
        "vpn/tunnels": [{"id": 4, "name": "tailscale-lan", "encapsulation": {"value": "wireguard", "label": "WireGuard"}, "group": related("Tailscale"),
                         "description": "Access to the LAN"}],
        "vpn/tunnel-terminations": [{"tunnel": {"id": 4, "name": "tailscale-lan"},
                                     "termination": {"name": "tailscale0", "virtual_machine": related("ts-router-01")}}],
        "dcim/interfaces": [{"device": related("access-point"), "name": "wlan0", "type": {"value": "ieee802.11n", "label": "IEEE 802.11n"},
                             "rf_role": {"value": "ap", "label": "Access point"}, "wireless_lans": [{"id": 1, "ssid": "private-network-name"}],
                             "description": "2.4 GHz radio"},
                            {"device": related("switch"), "name": "8", "type": {"value": "10gbase-t", "label": "10GBASE-T"}, "rf_role": None}],
        "ipam/ip-ranges": [{"start_address": "192.168.0.40/24", "end_address": "192.168.0.49/24", "role": related("k3s server"), "description": "k3s"}],
        "virtualization/virtual-machines": [
            {"name": "k3s-server-01", "cluster": related("doku-lab"), "device": related("pve-lab"), "role": related("k3s server", slug="k3s-server"),
             "platform": related("Debian 13"), "vcpus": 6.0, "memory": 12288, "disk": 65536, "primary_ip4": {"id": 1, "address": "192.168.0.40/24"},
             "status": {"value": "active", "label": "Active"}, "custom_fields": {"proxmox_vmid": 310}, "tags": [{"slug": "iac"}], "description": "terraform/stacks/k3s"},
            {"name": "my-private-desktop", "cluster": related("homelab"), "device": related("pve-lab-legacy"), "role": related("Desktop", slug="desktop"),
             "status": {"value": "offline", "label": "Offline"}, "custom_fields": {"proxmox_vmid": 501}, "tags": [], "description": ""}],
        "ipam/ip-addresses": [{"address": "192.168.0.116/24", "status": {"value": "dhcp", "label": "DHCP"}, "role": None, "dns_name": "",
                               "assigned_object": {"name": "vlan1", "device": related("switch")}, "description": "switch"},
                              {"address": "100.64.0.6/32", "status": {"value": "active", "label": "Active"}, "role": None,
                               "dns_name": "ts-router-01.synthetic.ts.net", "assigned_object": {"name": "tailscale0", "virtual_machine": related("ts-router-01")},
                               "description": "ts-router-01"},
                              {"address": "192.168.0.9/24", "status": {"value": "active", "label": "Active"}, "role": None, "dns_name": "",
                               "assigned_object": None, "description": "free text"}],
        "ipam/services": [{"parent": related("k3s-server-01"), "name": "Kubernetes API", "protocol": {"value": "tcp", "label": "TCP"}, "ports": [6443], "description": ""}],
    }

    class Api:
        def list(self, path, query=None):
            return copy.deepcopy(data[path])

    text = sync.document(Api())
    assert text == sync.document(Api()) and text.endswith("\n")
    # TASK-061: a hardware address a person typed into a description is shown shortened on the page.
    data["ipam/ip-addresses"][2]["description"] = "printer 00:00:5e:00:53:af"
    page = sync.document(Api())
    assert "| printer 00:00:5e:… |" in page and "53:af" not in page
    data["ipam/ip-addresses"][2]["description"] = "free text"
    # #1299: a device or hardware item named with its own serial number refuses the page, and the refusal names neither.
    for path, record, name in (("dcim/inventory-items", 0, "disk SYN-SERIAL-0042 (ada3)"), ("dcim/devices", 0, "switch syn-serial-1")):
        kept = copy.deepcopy(data[path][record])
        data[path][record].update(id=77, name=name, serial=name.split()[1].upper())
        refused, err = io.StringIO(), None
        with contextlib.redirect_stderr(refused):
            try:
                sync.document(Api())
                raise AssertionError(f"{path}: a name holding the serial was printed")
            except SystemExit as stop:
                err = stop.code
        assert err == 2 and f"{path} 77" in refused.getvalue() and "field name" in refused.getvalue(), refused.getvalue()
        shown = refused.getvalue().upper()
        assert name.upper() not in shown and name.split()[1].upper() not in shown, "the refusal shows neither the serial nor the name"
        data[path][record] = kept
    data["dcim/inventory-items"][0].update(name="disk SYN-SER", serial="SYN-SERIAL-0042")
    assert "| pve-core | disk SYN-SER |" in sync.document(Api()), "part of a serial is no serial: the page is written"
    data["dcim/inventory-items"][0].update(name="nvme0n1", serial="DISK-1")
    data["dcim/inventory-items"][0].update(serial="ABC")
    assert "| pve-core | nvme0n1 |" in sync.document(Api()), "a serial shorter than four characters judges no name"
    data["dcim/inventory-items"][0].update(serial="DISK-1")
    assert "| pve-core | Hypervisor | Lenovo ThinkStation P350 Tiny |" in text and text.index("| pve-core |") < text.index("| switch | Switch |"), "sorted by name"
    assert "| switch | Switch | QNAP QSW-M3216R-8S8T | 192.168.0.116/24 | rack-01 U3 | Active (to verify) | Core \\| switch |" in text
    assert "| pve-core nic0 | switch 8 |  | announced by the switch (LLDP) |" in text
    assert "| k3s-server-01 | 310 | pve-lab | k3s server | Debian 13 | 6 | 12 GB | 64 GB | 192.168.0.40/24 | Active | terraform/stacks/k3s |" in text
    assert "my-private-desktop" not in text and "1 desktop and template machines of this cluster are in NetBox and not listed here." in text
    assert "SERIAL-1" not in text and "DISK-1" not in text, "serial numbers stay in NetBox"
    assert text.index("| 192.168.0.9/24 |") < text.index("| 192.168.0.116/24 | switch vlan1 |  | DHCP | switch |"), "addresses in numeric order"
    assert text.index("| 10.42.0.0/16 | Kubernetes |") < text.index("| 192.168.0.0/24 |")
    assert "| tailscale-lan | WireGuard | Tailscale | ts-router-01 tailscale0 | Access to the LAN |" in text
    assert "| access-point | wlan0 | IEEE 802.11n | Access point | 1 | 2.4 GHz radio |" in text and "| switch | 8 |" not in text
    assert "private-network-name" not in text and "100.64.0.6" not in text and "ts.net" not in text, "Wi-Fi names and tailnet addresses stay in NetBox"
    # The committed page: both markers once, nothing a public repository should not hold.
    page = (ROOT / make_var("NETBOX_DOCS_PAGE")).read_text()
    assert page.count(sync.GENERATED[0]) == 1 and page.count(sync.GENERATED[1]) == 1 and page.startswith("---\nid: DOC-infrastructure-inventory")
    generated = page.split(sync.GENERATED[0])[1].split(sync.GENERATED[1])[0]
    assert not re.search(r"(?i)\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b|serial", generated)
    assert "document $(NETBOX_DOCS_PAGE)" in (ROOT / "Makefile").read_text()


def package():
    """TASK-053: discovery, the reconciliation and the allocation check are doku-netbox's, installed from its release file
    on DokuLab's forge and pinned by hash (#1104); the script keeps what the package does not do, and adds no way to
    delete."""
    import importlib.metadata

    import doku_netbox
    import doku_netbox.apply
    import doku_netbox.plan
    text = (ROOT / "requirements-doku.txt").read_text()
    (version,) = re.findall(r"^doku-netbox @ https://git\.doku-lab\.net/doku-automation/doku-netbox-sdk/releases/download/"
                            r"v([0-9.]+)/doku_netbox-\1-py3-none-any\.whl \\\n\s+--hash=sha256:[0-9a-f]{64}$", text, re.M)
    assert version == "0.8.0" and importlib.metadata.version("doku-netbox") == version
    options = [line.split()[0] for line in text.splitlines() if line.startswith("--")]
    # The registry's index only while a registry pin needs it (tests/doku-packages.py); nothing else.
    assert options in ([], ["--index-url"]) and "doku-netbox" not in (ROOT / "requirements-controller.txt").read_text(), "no second source"
    assert (sync.compute_plan.__module__, sync.apply_plan.__module__, sync.allocation_check.__module__, sync.NetBox.__module__, sync.discover.__code__.co_names) \
        == ("doku_netbox.plan", "doku_netbox.apply", "doku_netbox.allocation", "doku_netbox.client", ("observe",))
    source = (ROOT / "scripts/netbox-sync.py").read_text()
    assert not re.search(r"^class (NetBox|Reconciler|Pending)\b|^def (differs|norm|parse_nic|parse_disk|planned_machines|retired_query)\b", source, re.M), \
        "what the package implements is not implemented a second time"
    assert not re.search(r"\.delete\(|\"DELETE\"", source.replace('http("DELETE", f"{api.url}/api/{path}/{object_id}/", headers)', "")), "only prune deletes"
    # The package applies only its own paths; the script's records (hardware, Wi-Fi, tunnels) through `extra_paths`
    # of that one apply: a plan holding them is refused without it, and the package's allowlist is never changed.
    allowed = doku_netbox.plan.WRITABLE_PATHS
    assert not sync.LOCAL_PATHS & allowed and all(path.split("/")[0] in ("dcim", "wireless", "vpn") for path in sync.LOCAL_PATHS)
    api = FakeNetBox()
    observed = snapshots()
    inventory = second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text()))
    planned = sync.reconcile(inventory, MACHINES, observed, FakeNetBox(), False, facts()).plan
    planned = sync.Plan.from_json(planned.to_json())  # as apply_plan is given it
    assert {op.path for op in planned.operations} & sync.LOCAL_PATHS, "the fixture plans the script's own records"
    try:
        doku_netbox.apply.check_plan(planned, netbox_url=planned.netbox_url)
    except doku_netbox.ApplyRefused:
        pass
    else:
        raise AssertionError("the package refuses the script's paths unless the caller names them")
    doku_netbox.apply.check_plan(planned, netbox_url=planned.netbox_url, extra_paths=sync.LOCAL_PATHS)
    sync.reconcile(inventory, MACHINES, observed, api, True, facts())
    assert {action for action, _, _ in api.writes} == {"create", "update"} and {path for _, path, _ in api.writes} <= allowed | sync.LOCAL_PATHS
    assert doku_netbox.plan.WRITABLE_PATHS is allowed and doku_netbox.apply.WRITABLE_PATHS is allowed
    public_api(source)
    # Its own messages too: a refusal that names a hardware address shows it shortened.
    import contextlib
    import io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            sync.die("port BC:24:11:00:01:36 is unknown")
        except SystemExit:
            pass
    assert err.getvalue() == "netbox-sync: port BC:24:11:… is unknown\n"
    # A token the package cannot send is refused without being shown.
    try:
        sync.NetBox("https://netbox.doku-lab.net", "synthetic-token\n")
    except sync.NetBoxError as error:
        assert "synthetic-token" not in str(error) and "synthetic-token" not in repr(error)
    else:
        raise AssertionError("a token with a newline must be refused")


def public_api(source):
    """TASK-061: the script uses only doku-netbox's public interface: no `_`-prefixed name of the package, no
    package module bound to patch one of its globals, nothing of the package assigned to."""
    import ast
    tree = ast.parse(source)
    package_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(alias.name.split(".")[0] == "doku_netbox" for alias in node.names), \
                "no package module is bound (`import doku_netbox...`): nothing to patch its globals through"
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "doku_netbox":
            private = [alias.name for alias in node.names if alias.name.startswith("_")]
            assert not private, f"private names of doku-netbox imported: {private}"
            package_names |= {alias.asname or alias.name for alias in node.names}
    assert {"Planner", "apply_plan", "compute_plan", "redact_text"} <= package_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__"):
            base = node.value
            assert isinstance(base, ast.Name) and base.id == "ssl", f"line {node.lineno}: private attribute {node.attr}"
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
        for target in targets:
            root = target
            while isinstance(root, ast.Attribute):
                root = root.value
            assert not (target is not root and isinstance(root, ast.Name) and root.id in package_names), \
                f"line {node.lineno}: assigns to an attribute of the package's {root.id}"
    # The planner's key is the package's own (`Planner.key`), and the plan is extended through `planner_factory`.
    assert "planner_factory=" in source and "extra_paths=LOCAL_PATHS" in source and "key" not in vars(sync.SharedPlanner)
    assert sync.frozen("dcim/devices", {"name": "a", "site_id": sync.Ref("op1", "site")}) == sync.Planner.key("dcim/devices", {"name": "a", "site_id": sync.Ref("op1", "site")})


def apply_journal():
    """An apply that stops halfway shows what it wrote before the stop, with the real counts (field names only);
    one that completes shows the package's own lines and counts, not the plan's."""
    import contextlib
    import io

    class Failing(FakeNetBox):
        def create(self, path, body):
            if len([w for w in self.writes if w[0] == "create"]) == 5:
                raise sync.NetBoxError("POST /api/dcim/sites/: HTTP 503")
            return super().create(path, body)

    seed = second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text()))
    api, out = Failing(), io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            sync.reconcile(seed, MACHINES, snapshots(), api, True, facts())
        except sync.NetBoxError:
            pass
        else:
            raise AssertionError("the apply did not stop")
    lines = out.getvalue().splitlines()
    assert [line.split()[0] for line in lines if line.startswith("created")] == ["created"] * 5 and len(api.writes) == 5
    assert lines[-1] == "stopped after 5 created, 0 updated, nothing deleted", lines
    api, out = FakeNetBox(), io.StringIO()
    result = sync.reconcile(seed, MACHINES, snapshots(), api, True, facts())
    assert result.applied.created == sum(1 for w in api.writes if w[0] == "create") and result.applied.updated == sum(1 for w in api.writes if w[0] == "update")
    with contextlib.redirect_stdout(out):
        sync.report(result, [], True)
    printed = out.getvalue().splitlines()
    assert printed[:len(result.applied.lines)] == result.applied.lines and result.applied.summary() in printed


def child_environments():
    """tofu and ssh, run by plan, check-plan and discover-hardware, inherit the session and nothing of the secret
    store, whatever the name (autosync runs inside `run /pve-management /netbox`). The only child that keeps the
    environment is the store's own client in `identities`, which needs the store's credentials."""
    import os
    import types
    store = {"NETBOX_SYNC_TOKEN": "PLACEHOLDER-sync", "NETBOX_READ_TOKEN": "PLACEHOLDER-read", "PROXMOX_VE_API_TOKEN": "PLACEHOLDER-pve",
             "NETBOX_SECRET_KEY": "PLACEHOLDER-django", "NETBOX_API_TOKEN_PEPPER": "PLACEHOLDER-pepper",
             "NETBOX_SUPERUSER_PASSWORD": "PLACEHOLDER-admin", "FOO_KEY": "PLACEHOLDER-foo"}
    session = {"PATH": "/usr/bin:/bin", "HOME": "/home/x", "SSH_AUTH_SOCK": "/run/agent", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
               "XDG_RUNTIME_DIR": "/run/user/1", "TERM": "xterm"}
    calls = []

    def recorded(argv, **options):
        calls.append((argv, options.get("env")))
        return types.SimpleNamespace(returncode=1, stdout=b"", stderr=b"")

    saved, real_run = dict(os.environ), sync.subprocess.run
    os.environ.clear()
    os.environ.update(store, **session, EDITOR="vi", TOFU="tofu")
    sync.subprocess.run = recorded
    try:
        seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
        for call in (lambda: sync.load_iac(seed), lambda: sync.cmd_check_plan(seed, ["k3s", "k3s.tfplan"]),
                     lambda: sync.cmd_discover_hardware(seed, [])):
            try:
                call()
            except SystemExit:
                pass
    finally:
        sync.subprocess.run = real_run
        os.environ.clear()
        os.environ.update(saved)
    programs = {argv[0] for argv, _ in calls}
    assert programs == {"tofu", "ssh"} and sum(argv[0] == "ssh" for argv, _ in calls) >= 2, programs
    for argv, env in calls:
        assert env == session, (argv[:2], sorted(env or {}))
    source = (ROOT / "scripts/netbox-sync.py").read_text()
    runs = re.findall(r"subprocess\.run\((.*?)\)\n", source, re.S)
    assert len(runs) == 5 and sum("env=session_env()" in call for call in runs) == 4, runs
    assert ["scripts/secrets.py" in call for call in runs if "env=session_env()" not in call] == [True], runs


def doku_config():
    """The doku-netbox CLI's configuration (services/netbox/doku-netbox.yaml) is inventory.yaml as the package reads
    it: generated, never edited, without the private file, valid for the package, no secret; and the operator
    hints that name this repository's commands survive the package's wording."""
    from doku_netbox import Config as PackageConfig
    path = ROOT / "services/netbox/doku-netbox.yaml"
    text = path.read_text()
    assert text == sync.doku_config_text(), "run scripts/netbox-sync.py doku-config: the file differs from inventory.yaml"
    assert text.startswith("# Generated by `scripts/netbox-sync.py doku-config`")
    data = yaml.safe_load(text)
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    assert set(data) == {key for key in sync.PACKAGE_KEYS if key in seed} | {"tags", "iac", "netbox", "snapshot_max_age_hours"}
    assert not set(data) & set(sync.PRIVATE_KEYS), "the private file never reaches a committed file"
    assert data["netbox"] == {"url": "https://netbox.doku-lab.net"} and data["leases"] == seed["leases"]
    assert not re.search(r"(?i)^\s*-?\s*(password|token|secret)\s*:", text, re.M), "no credential in the configuration"
    config = PackageConfig.load(str(path))
    assert [pool["role"] for pool in config.lease_pools()] == ["disposable"] and config.lease_max_ttl == 7 * 86400
    # The package says "remove it in NetBox" for a retired record; here `make netbox-prune` does it.
    line = "retired record still in NetBox: dcim/devices {'name': 'pbs'} (gone)"
    assert sync.operator_hint(line + "; remove it in NetBox") == line + "; remove it with `make netbox-prune`"
    assert sync.operator_hint("vm x: something; remove it in NetBox") == "vm x: something; remove it in NetBox"
    api = FakeNetBox()
    api.objects.setdefault("dcim/devices", []).append({"id": 4242, "name": "pbs"})
    retired = {**second_environment(yaml.safe_load((DIR / "inventory.yaml").read_text())),
               "retired": [{"path": "dcim/devices", "name": "pbs", "reason": "gone"}]}
    result = sync.reconcile(retired, MACHINES, snapshots(), api, False, facts())
    assert line + "; remove it with `make netbox-prune`" in result.review, result.review
    # The lease schema is part of the reconciliation: a slot's record is the lease commands' to change.
    assert {"create tag disposable", "create custom field lease_id", "create custom field lease_owner",
            "create custom field lease_expires"} <= {" ".join(op.split()) for op in result.operations}


def seed_and_inventory():
    text = (DIR / "inventory.yaml").read_text()
    seed = yaml.safe_load(text)
    assert not re.search(r"(?i)(password|token|secret)\s*:", text), "NetBox holds no credentials, neither does its seed"
    assert list(seed["sources"]) == ["doku-lab"], "one environment since the old host joined the cluster as pve-compute"
    assert seed["sources"]["doku-lab"]["endpoint"] == "https://192.168.0.10:8006" and (ROOT / seed["sources"]["doku-lab"]["ca"]).exists()
    names = [d["name"] for d in seed["devices"]]
    assert len(names) == len(set(names))
    roles, platforms = {r["slug"] for r in seed["roles"]}, {p["slug"] for p in seed["platforms"]}
    types = {t["slug"]: t for t in seed["device_types"]}
    assert len(types) == len(seed["device_types"]) and not [t for t in types.values() if re.search(r"(?i)unknown", t["model"] + t["manufacturer"])]
    racks = {rack["name"] for rack in seed["racks"]}
    for device in seed["devices"]:
        assert device["role"] in roles and device.get("platform", "debian-13") in platforms and device["type"] in types, device["name"]
        assert types[device["type"]]["manufacturer"] != "Unidentified" or device.get("review"), f"{device['name']}: unread hardware must be flagged for review"
        assert device.get("rack") is None or device["rack"] in racks, device["name"]
        sync.device_ports(device, types[device["type"]])  # every member and parent is a port of the device
    # pve-infra left the cluster and is off (#1115): no facts to read, no cluster; the same device becomes pve-rack through
    # the lifecycle's repurpose (#1104): renamed, under the lifecycle, no status of the sync's.
    assert {d["name"] for d in seed["devices"] if d.get("facts")} == {"pve-management", "pve-core", "pve-lab", "pve-compute"}
    rack = next(d for d in seed["devices"] if d["name"] == "pve-rack")
    assert "cluster" in rack and rack["cluster"] is None and "status" not in rack and rack["type"] == "beelink-mini-s"
    assert rack["renamed_from"] == "pve-infra" and rack["lifecycle"] is True and sync.renames(seed) == {"pve-rack": "pve-infra"}
    assert not any(d["name"] == "pve-infra" for d in seed["devices"])
    assert {d["name"] for d in seed["devices"] if d.get("lifecycle")} == {"pve-rack", "pve-k3s-01", "pve-k3s-02", "pve-k3s-03"}, \
        "the running nodes stay outside the lifecycle: the sync keeps writing what it writes for them"
    # Stated cables: both ends are ports of their devices, no port twice, none for a host that hears the switch itself.
    by_name = {d["name"]: d for d in seed["devices"]}
    ends = [tuple(end) for cable in seed["cables"] for end in (cable["a"], cable["b"])]
    for name, port in ends:
        assert str(port) in {p["name"] for p in sync.device_ports(by_name[name], types[by_name[name]["type"]])}, (name, port)
    assert len(set(ends)) == len(ends) and not {name for name, _ in ends} & {d["name"] for d in seed["devices"] if d.get("facts")}
    assert not re.search(r"(?i)\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b|serial\s*:", text), "hardware addresses and serial numbers stay out of Git"
    for cluster, notes in seed["guests"].items():
        assert cluster in {s["cluster"] for s in seed["sources"].values()}
        assert all(n["role"] in roles and n.get("platform", "debian") in platforms and ("vmid" in n) != ("vmids" in n) for n in notes)
    assert set(seed["ostypes"].values()) <= platforms and all(m["role"] in roles for m in seed["virtual_machines"])
    for entries in (seed["retired"], FORMER_RETIRED):  # the present list (empty since #1299) and the fixture's shapes
        assert all(set(e) - {"cluster"} == {"path", "reason", "name"} or set(e) in ({"path", "reason", "slug"}, {"path", "reason", "address"}, {"path", "reason", "cluster", "every"}, {"path", "reason", "between"})
                   for e in entries)
        # A retired guest names the cluster it was in: the one that exists, or the old environment's, itself retired.
        assert all(e["cluster"] in {s["cluster"] for s in seed["sources"].values()} | {"homelab"} for e in entries if "cluster" in e)
    assert any(e["path"] == "virtualization/clusters" and e.get("name") == "homelab" for e in FORMER_RETIRED)
    groups = {g["slug"] for g in seed["tunnel_groups"]}
    assert all(t["group"] in groups and t["members"]["role"] in roles and t["encapsulation"] == "wireguard" for t in seed["tunnels"])
    assert {"wireless.wirelesslan", "vpn.tunnel", "vpn.tunneltermination"} <= set(sync.SYNC_MODELS) and {"wireless", "vpn"} <= set(sync.READ_APPS)
    assert {"dcim.location", "dcim.racktype", "dcim.moduletype", "dcim.modulebay", "dcim.module"} <= set(sync.SYNC_MODELS)
    source = (ROOT / "scripts/netbox-sync.py").read_text()
    assert '"NETBOX_SYNC_TOKEN", True, SYNC_MODELS, ["view", "add", "change"])' in source, "the sync account never deletes"
    assert not {e.get("name") for e in seed["retired"] if e["path"] == "dcim/devices"} & set(names), "a retired device is not also declared"
    for root in seed["iac_roots"]:
        assert root["role"] in roles and root["platform"] in platforms and (ROOT / "terraform/stacks" / root["root"]).is_dir()
    for context in seed["config_contexts"]:
        assert set(context.get("roles", [])) <= roles and set(context.get("platforms", [])) <= platforms, context["name"]
        root = context["data"].get("provisioning", {}).get("opentofu_root")
        assert root is None or (ROOT / root).is_dir(), context["name"]
    assert set(seed["services"]) <= roles and all(r.get("role", "dns") in roles for r in seed["ranges"])
    # The disposable-VM slots (TASK-058): .241-.244 inside the reserved 192.168.0.240/29, above the DHCP pool,
    # outside every range of a root, and not owned by Git (the lease changes their status).
    block = next(p for p in seed["prefixes"] if p["prefix"] == "192.168.0.240/29")
    assert block["status"] == "reserved" and "TASK-058" in block["description"] and "disposable" in roles
    # The lease pool is their one source; `addresses` does not list them again.
    (pool,) = seed["leases"]["pools"]
    slots = pool["slots"]
    assert [a["address"] for a in slots] == [f"192.168.0.{n}/24" for n in range(241, 245)]
    assert all(ipaddress.ip_interface(a["address"]).ip in ipaddress.ip_network(block["prefix"]) for a in slots)
    assert not {ipaddress.ip_interface(a["address"]).ip for a in seed["addresses"]} & {ipaddress.ip_interface(a["address"]).ip for a in slots}
    for entry in seed["ranges"]:
        first, last = ipaddress.ip_address(entry["start"]), ipaddress.ip_address(entry["end"])
        assert not any(first <= ipaddress.ip_interface(a["address"]).ip <= last for a in slots), entry
    assert set(seed["device_services"]) <= set(names)
    # Ansible reads the inventory with the token from the environment and verifies the certificate.
    inventory = yaml.safe_load((ROOT / "ansible/inventories/netbox.yml").read_text())
    assert inventory["plugin"] == "netbox.netbox.nb_inventory" and inventory["api_endpoint"] == f"https://{HOST}"
    assert "token" not in inventory and inventory["validate_certs"] is True
    assert {"tag": "iac"} in inventory["vm_query_filters"], "only machines Git defines are configured through this inventory"
    assert set(inventory["groups"]) == {r["group"] for r in seed["iac_roots"]}, "the group names the playbooks already use"
    pinned = {c["name"]: c["version"] for c in yaml.safe_load((ROOT / "collections/requirements.yml").read_text())["collections"]}
    assert pinned["netbox.netbox"] == "3.24.0"


def unapplied_roots():
    """A root marked `unapplied` is skipped without a tofu call; the mark beside a state file is refused; an unmarked
    root whose `tofu output` fails stops the sync (a state missing on this machine is not "no machines"); check-plan,
    which checks a marked root's first plan, still runs for it."""
    import contextlib
    import io
    import types
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    marked = [r["root"] for r in seed["iac_roots"] if r.get("unapplied")]
    # The repository cannot know whether a root has been applied (its state is an untracked file on the workstation
    # and `<ROOT>_NEW_STATE=yes` is a one-time command-line flag): a mark is only allowed on a root whose plan target
    # has that first-creation path, and on none whose state is in this checkout.
    make = (ROOT / "Makefile").read_text()
    for name in marked:
        prefix = name.upper().replace("-", "_")
        assert f'test "$({prefix}_NEW_STATE)" = yes' in make, name
        assert not (ROOT / "terraform/stacks" / name / "terraform.tfstate").exists(), name
    assert marked == ["ci-runner-pool"], marked
    calls = []

    def tofu(argv, **options):
        calls.append(argv)
        return types.SimpleNamespace(returncode=0, stdout='{"all": {"children": {}}}', stderr="")

    def failing(argv, **options):
        calls.append(argv)
        return types.SimpleNamespace(returncode=1, stdout="", stderr="No outputs found")

    saved = sync.ROOT, sync.SEED, sync.subprocess.run, sync.machines_from_tofu_output
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("applied", "fresh"):
            (root / "terraform/stacks" / name).mkdir(parents=True)
        sync.ROOT, sync.SEED = root, root / "services/netbox/inventory.yaml"
        sync.machines_from_tofu_output = lambda config, name, output: [name]
        test = dict(seed, iac_roots=[{"root": "applied", "group": "ci_runner", "role": "ci-runner", "platform": "debian-13"},
                                     {"root": "fresh", "group": "ci_runner", "role": "ci-runner", "platform": "debian-13", "unapplied": True}])
        try:
            sync.subprocess.run = tofu
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                assert sync.load_iac(test) == ["applied"]
            assert [a[1] for a in calls] == [f"-chdir={root}/terraform/stacks/applied"], calls
            assert "root fresh: not applied yet (marked `unapplied`), skipped" in err.getvalue(), err.getvalue()
            # The mark beside a state file: refused before any tofu call.
            (root / "terraform/stacks/fresh/terraform.tfstate").write_text("{}")
            calls.clear()
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                try:
                    sync.load_iac(dict(test, iac_roots=test["iac_roots"][::-1]))
                    raise AssertionError("a marked root with a state was accepted")
                except SystemExit as stop:
                    assert stop.code == 2
            assert not calls and "root fresh: marked `unapplied` in inventory.yaml but has a terraform.tfstate" in err.getvalue(), err.getvalue()
            # An unmarked root whose output fails stops the run, as before.
            sync.subprocess.run = failing
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                try:
                    sync.load_iac(dict(test, iac_roots=test["iac_roots"][:1]))
                    raise AssertionError("a failing unmarked root was accepted")
                except SystemExit as stop:
                    assert stop.code == 2
            assert "root applied: `tofu output` failed" in err.getvalue(), err.getvalue()
        finally:
            sync.ROOT, sync.SEED, sync.subprocess.run, sync.machines_from_tofu_output = saved
    # check-plan does not read the mark: the first plan of a marked root is checked like any other.
    import os
    calls.clear()
    saved_env, saved_run = dict(os.environ), sync.subprocess.run
    os.environ["NETBOX_READ_TOKEN"] = "PLACEHOLDER-read"
    sync.subprocess.run = failing
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                sync.cmd_check_plan(seed, ["ci-runner-pool", "ci-runner-pool.tfplan"])
            except SystemExit:
                pass
    finally:
        sync.subprocess.run = saved_run
        os.environ.clear()
        os.environ.update(saved_env)
    assert calls and calls[0][1:3] == [f"-chdir={ROOT}/terraform/stacks/ci-runner-pool", "show"], calls


def test_descriptions_fit_netbox():
    """NetBox refuses a description longer than 200 characters (HTTP 400 on 2026-12-07 for an address range: the
    apply stopped at its first object). Every description of the seed file is checked, wherever it sits."""
    def walk(node, path="inventory"):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "description" and isinstance(value, str):
                    assert len(value) <= 200, f"{path}: description of {len(value)} characters (NetBox allows 200)"
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}[{index}]")
    walk(yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text()))


def reviewed_plan():
    """ADR-034, #1104: `plan` saves the plan (mode 0600) and prints its digest; `apply --digest` writes that file as it
    is, nothing recomputed; another digest, an edited file, a missing digest, or a plan whose objects changed in NetBox
    since are refused with nothing written. `sync` (the timer) plans and applies in one run."""
    import json
    import stat
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    api = FakeNetBox()
    saved = {name: getattr(sync, name) for name in ("load_seed", "load_snapshots", "load_iac", "load_facts", "NetBox", "OVERLAY", "PLAN_FILE", "CONFLICTS")}

    def command(argv):
        printed, code = [], 0
        sync.print = lambda *args, **kw: printed.append(" ".join(str(a) for a in args))
        try:
            sync.main(argv)
        except SystemExit as error:
            code = error.code
        finally:
            del sync.print
        return code, "\n".join(printed).splitlines()

    with tempfile.TemporaryDirectory() as directory:
        plan_file = Path(directory) / "netbox" / "plan.json"
        try:
            sync.load_seed, sync.load_iac, sync.load_facts = (lambda: seed), (lambda _: MACHINES), (lambda _: facts())
            sync.load_snapshots = lambda _: ({"doku-lab": snapshots()["doku-lab"]}, [])
            sync.NetBox, sync.OVERLAY, sync.PLAN_FILE = (lambda url, token: api), ROOT / ".local/netbox/absent-in-tests.json", plan_file
            sync.CONFLICTS = Path(directory) / "netbox" / "sync-conflicts.txt"
            sync.os.environ["NETBOX_SYNC_TOKEN"] = "synthetic-token"
            code, out = command(["plan"])
            assert code == 0 and not api.writes and stat.S_IMODE(plan_file.stat().st_mode) == 0o600, (code, out)
            digest = out[-1].removeprefix("digest: ")
            assert out[-2] == f"plan saved: {plan_file}" and digest == json.loads(plan_file.read_text())["digest"], out[-3:]
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and any(line.startswith("create  ") for line in out)
            planned = sync.Plan.from_json(plan_file.read_text())
            # Refused, nothing written: no digest, another digest, an edited file, a missing file.
            for argv, words in ((["apply"], "needs --digest"), (["apply", "--digest", "sha256:" + "0" * 64], "not the one that was reviewed"),
                                (["apply", "--digest", digest, "--plan", str(plan_file) + ".absent"], "no saved plan"),
                                (["apply", "--digest", digest, "--extra", "x"], "usage")):
                errors = []
                sync.sys.stderr, stderr = type("E", (), {"write": lambda self, s: errors.append(s), "flush": lambda self: None})(), sync.sys.stderr
                try:
                    code, out = command(argv)
                finally:
                    sync.sys.stderr = stderr
                assert code != 0 and words in "".join(errors) + "\n".join(out) and not api.writes, (argv, code, errors, out)
            edited = json.loads(plan_file.read_text())
            edited["operations"] = edited["operations"][:1]
            (Path(directory) / "edited.json").write_text(json.dumps(edited))
            code, out = command(["apply", "--digest", digest, "--plan", str(Path(directory) / "edited.json")])
            assert code != 0 and not api.writes
            # The reviewed plan: written as it is, the counts the plan's.
            code, out = command(["apply", "--digest", digest])
            assert code == 0 and len(api.writes) == len(planned.operations), (code, len(api.writes), len(planned.operations), out[-5:])
            assert any(line.endswith("nothing deleted") for line in out) and out[-1].startswith("review: "), out[-3:]
            # The same file again: what it creates exists now with its values, so nothing is written (the package's
            # preflight takes an identical object for the one it would create).
            writes = len(api.writes)
            code, out = command(["apply", "--digest", digest])
            assert code == 0 and len(api.writes) == writes, (code, out[-3:])
            # A plan whose object changed in NetBox after it was made is refused whole.
            changed = {"doku-lab": snapshots()["doku-lab"]}
            next(g for g in changed["doku-lab"]["guests"] if g["vmid"] == 310)["memory_mb"] = 16384
            sync.load_snapshots = lambda _: (copy.deepcopy(changed), [])
            code, out = command(["plan"])
            digest = out[-1].removeprefix("digest: ")
            vm = api.get("virtualization/virtual-machines", name="k3s-server-01")
            vm["memory"] = 2048  # a person's edit in NetBox meanwhile
            code, out = command(["apply", "--digest", digest])
            assert code != 0 and len(api.writes) == writes and vm["memory"] == 2048
            # The timer's run plans and applies at once, no file: the memory is written.
            plan_file.unlink()
            code, out = command(["sync"])
            assert code == 0 and api.get("virtualization/virtual-machines", name="k3s-server-01")["memory"] == 16384 and not plan_file.exists()
            report = sync.CONFLICTS.read_text().splitlines()  # written on every run, the operator's only; no conflict here
            assert stat.S_IMODE(sync.CONFLICTS.stat().st_mode) == 0o600 and len(report) == 1 and report[0].endswith(": 0 conflict(s), left as NetBox holds them")
        finally:
            sync.os.environ.pop("NETBOX_SYNC_TOKEN", None)
            for name, value in saved.items():
                setattr(sync, name, value)


def parked_guests():
    """A Git VM among the parked hosts (services/parked-hosts.yaml, #1101) is recorded `offline`, where the package
    records every Git VM as `active`: created so, changed to it, left alone once there, and back to `active` when its
    entry goes. Stopped as declared, it needs no review line; running while declared parked, it gets one."""
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    jellyfin = {"name": "jellyfin", "vmid": 381, "node": "pve-core", "address": "192.168.0.81", "role": "media", "platform": "debian-13", "root": "media"}
    machines = [*MACHINES, jellyfin]
    vms, stopped_line = "virtualization/virtual-machines", "vm jellyfin: defined in Git but stopped on Proxmox"

    def observed(status):
        taken = {"doku-lab": snapshots()["doku-lab"]}
        taken["doku-lab"]["guests"].append(guest(381, "jellyfin", "pve-core", kind="lxc", status=status, ip="192.168.0.81/24", ostype="debian"))
        return taken

    def run(api, apply, status="stopped", parked=("jellyfin",)):
        return sync.reconcile(seed, machines, observed(status), api, apply, facts(), parked=parked)

    # Created offline; the next plan changes nothing and asks nothing about it; the other Git VMs stay active.
    api = FakeNetBox()
    plan = run(api, False)
    assert "create  vm jellyfin" in plan.operations and stopped_line not in plan.review, plan.review
    run(api, True)
    assert api.get(vms, name="jellyfin")["status"] == "offline" and api.get(vms, name="k3s-server-01")["status"] == "active"
    plan = run(api, False)
    assert plan.operations == [] and not any("jellyfin" in line for line in plan.review), (plan.operations, plan.review)
    # Started while declared parked: one review line, the record stays offline until the entry goes.
    plan = run(api, False, status="running")
    assert plan.operations == [] and [line for line in plan.review if "jellyfin" in line] == [
        "vm jellyfin: declared parked (services/parked-hosts.yaml) but running on Proxmox, recorded offline: remove its entry, or stop it"], plan.review
    # Its node down, Proxmox's stale list still saying running: not observed, so no parked line either (#1104: the
    # package's observation decides it, as it decides the plan).
    down = observed("running")
    down["doku-lab"]["nodes"] = [{"name": "pve-core", "online": False, "interfaces": []}, *[n for n in down["doku-lab"].get("nodes", []) if n["name"] != "pve-core"]]
    plan = sync.reconcile(seed, machines, down, api, False, facts(), parked=("jellyfin",))
    assert not any("declared parked" in line for line in plan.review) and any("not observed" in line and "381" in line for line in plan.review), plan.review
    # Its entry removed: back to active, and the package's own line for a stopped Git VM returns.
    plan = run(api, False, parked=())
    assert plan.operations == ["update  vm jellyfin: status: 'offline' -> 'active'"] and stopped_line in plan.review, (plan.operations, plan.review)
    run(api, True, parked=())
    # An active record of a VM that becomes parked is changed to offline.
    assert run(api, False).operations == ["update  vm jellyfin: status: 'active' -> 'offline'"]
    # A parked name no root defines changes nothing; by default the list is services/parked-hosts.yaml, which names
    # jellyfin (#1101).
    assert run(FakeNetBox(), False, parked=("mgmt-control-01",)).operations == run(FakeNetBox(), False, parked=()).operations
    fresh = FakeNetBox()
    sync.reconcile(seed, machines, observed("stopped"), fresh, True, facts())
    assert fresh.get(vms, name="jellyfin")["status"] == "offline"


def repurpose():
    """#1104 (the operator's decision, comment 5012): pve-infra becomes pve-rack, the same NetBox device. Until the
    lifecycle's repurpose is applied the sync plans nothing for the renamed entry (it would create a second device);
    `repurpose` binds the machine's observation by its identity, never by name, saves the plan with its digest, and
    `apply --digest` renames the device in place; the sync then follows and never brings the old name, role or status
    back. Refused: an entry of the old name, both names in NetBox, an observation of another device, a device that is
    not offline or in inventory (nothing saved)."""
    import json
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    before = copy.deepcopy(seed)  # the entry as it stood: pve-infra, outside the lifecycle, offline
    entry = next(d for d in before["devices"] if d["name"] == "pve-rack")
    for key in ("renamed_from", "lifecycle"):
        del entry[key]
    entry.update(name="pve-infra", status="offline")
    observed = {"doku-lab": snapshots()["doku-lab"]}
    seen = json.loads((ROOT / "tools/doku_proxmox_bootstrap/tests/fixtures/hardware-observation.json").read_text())
    api = FakeNetBox()
    sync.reconcile(before, MACHINES, observed, api, True, facts(), parked=())
    infra = api.get("dcim/devices", name="pve-infra")
    infra["serial"] = seen["identity"]["system"]["serial"]  # what NetBox recorded of the machine before it left
    # The renamed entry before the repurpose: nothing planned for it, a review line says why; the other devices planned as usual.
    plan = sync.reconcile(seed, MACHINES, observed, api, False, facts(), parked=())
    assert not [op for op in plan.operations if "pve-rack" in op or "pve-infra" in op], plan.operations
    assert any(line.startswith("device pve-rack: NetBox still calls it pve-infra; nothing is planned for it") for line in plan.review)
    # Refused before anything is planned: an entry of the old name beside the renamed one; both names in NetBox.
    doubled = copy.deepcopy(seed)
    doubled["devices"].append({**entry})
    refused(lambda: sync.reconcile(doubled, MACHINES, observed, api, False, facts(), parked=()), "an entry of the old name would be a second device")
    saved = {name: getattr(sync, name) for name in ("load_seed", "NetBox", "PLAN_FILE", "SNAPSHOTS")}

    def command(argv):
        printed, code = [], 0
        sync.print = lambda *args, **kw: printed.append(" ".join(str(a) for a in args))
        try:
            sync.main(argv)
        except SystemExit as error:
            code = error.code
        finally:
            del sync.print
        return code, "\n".join(printed).splitlines()

    with tempfile.TemporaryDirectory() as directory:
        observation = Path(directory) / "observation.json"
        observation.write_text(json.dumps(seen))
        output = Path(directory) / "repurpose.json"
        try:
            sync.load_seed, sync.NetBox, sync.SNAPSHOTS = (lambda: seed), (lambda url, token: api), Path(directory)
            sync.os.environ["NETBOX_SYNC_TOKEN"] = "synthetic-token"
            # An observation that selects another device (the identity NetBox holds for pve-core): nothing saved.
            core = api.get("dcim/devices", name="pve-core")
            held, core["serial"], infra["serial"] = (core["serial"], core["status"]), infra["serial"], "SYN-OTHER-0002"
            core["status"] = "offline"  # repurposable itself: only the name of the entry's `renamed_from` refuses it
            code, out = command(["repurpose", "pve-rack", "--observation", str(observation), "--output", str(output)])
            assert code == 2 and "selects the device pve-core, not pve-infra; nothing saved" in out[-1] and not output.exists(), (code, out)
            (core["serial"], core["status"]), infra["serial"] = held, seen["identity"]["system"]["serial"]
            # A device that is not offline or in inventory is a conflict: nothing saved.
            infra["status"] = "active"
            code, out = command(["repurpose", "pve-rack", "--observation", str(observation), "--output", str(output)])
            assert code and any(line.startswith("conflict: ") for line in out) and not output.exists(), (code, out)
            infra["status"] = "offline"
            for argv in (["repurpose", "pve-core", "--observation", str(observation)], ["repurpose", "pve-rack"]):
                code, out = command(argv)
                assert code and not output.exists(), argv
            # The plan: one update of the same device, saved with its digest.
            writes = len(api.writes)
            code, out = command(["repurpose", "pve-rack", "--observation", str(observation), "--output", str(output)])
            assert code == 0 and len(api.writes) == writes, (code, out)
            assert out[0] == "update  device pve-infra: repurposed as pve-rack (hypervisor), planned", out
            digest = out[-1].removeprefix("digest: ")
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and oct(output.stat().st_mode & 0o777) == "0o600"
            # Applied by its digest: the same device object, renamed, planned.
            code, out = command(["apply", "--plan", str(output), "--digest", digest])
            assert code == 0, (code, out)
            rack = api.get("dcim/devices", id=infra["id"])
            assert rack["name"] == "pve-rack" and rack["status"] == "planned" and rack["serial"] == seen["identity"]["system"]["serial"]
            assert len(api.objects["dcim/devices"]) == len({d["id"] for d in api.objects["dcim/devices"]}) and \
                not [d for d in api.objects["dcim/devices"] if d["name"] == "pve-infra"], "no second device"
            code, out = command(["repurpose", "pve-rack", "--observation", str(observation), "--output", str(output)])
            assert code == 0 and out[-1].endswith("nothing to apply"), out
            # #1296: the UUID moves from the JSON to its field, its other keys kept; then the observation fills the rest.
            # Each is a saved plan applied by its digest, no value printed, and a second run plans nothing.
            uuid = seen["identity"]["system"]["uuid"]
            rack["local_context_data"] = {"system_uuid": uuid, "install_profile": "rack-utility"}
            # Another model than the recorded one is a conflict: nothing saved. The declared model is accepted.
            output.unlink(missing_ok=True)
            code, out = command(["machine", "pve-rack", "--observation", str(observation), "--output", str(output)])
            assert code and any("device_type" in line for line in out) and not output.exists(), (code, out)
            observation.write_text(json.dumps({**seen, "identity": {**seen["identity"], "system": {**seen["identity"]["system"], "product": "Mini S"}}}))
            for argv in (["machine"], ["machine", "pve-rack", "--observation", str(observation)]):
                output.unlink(missing_ok=True)
                writes = len(api.writes)
                code, out = command([*argv, "--output", str(output)])
                assert code == 0 and len(api.writes) == writes and output.exists(), (argv, code, out)
                assert not any(secret.lower() in "\n".join(out).lower() for secret in (uuid, rack["serial"])), "no identity is printed"
                code, _ = command(["apply", "--plan", str(output), "--digest", out[-1].removeprefix("digest: ")])
                assert code == 0, argv
                code, out = command([*argv, "--output", str(output)])
                assert code == 0 and out[-1].endswith("nothing to apply"), out
            rack = api.get("dcim/devices", id=infra["id"])
            assert rack["local_context_data"] == {"install_profile": "rack-utility"}
            assert rack["custom_fields"]["system_uuid"].lower() == uuid.lower()
            assert rack["custom_fields"]["hardware_fingerprint"].startswith("system:") and rack["name"] == "pve-rack"
            for argv in (["machine", "pve-rack"], ["machine", "no-such-device", "--observation", str(observation)]):
                assert command(argv)[0], argv
        finally:
            sync.os.environ.pop("NETBOX_SYNC_TOKEN", None)
            for name, value in saved.items():
                setattr(sync, name, value)
    # The sync follows: nothing reverses the name, the role or the lifecycle's status, and nothing creates pve-infra again.
    plan = sync.reconcile(seed, MACHINES, observed, api, True, facts(), parked=())
    assert not [op for op in plan.operations if op.startswith("create  device ")], plan.operations
    rack = api.get("dcim/devices", id=infra["id"])
    assert rack["name"] == "pve-rack" and rack["status"] == "planned", rack
    assert not [op for op in sync.reconcile(seed, MACHINES, observed, api, False, facts(), parked=()).operations if "device pve-rack" in op]
    # Both names in NetBox (a device created meanwhile under the old one): refused.
    api.create("dcim/devices", {**{k: v for k, v in rack.items() if k != "id"}, "name": "pve-infra", "serial": ""})
    refused(lambda: sync.reconcile(seed, MACHINES, observed, api, False, facts(), parked=()), "remove the duplicate first")


def refused(call, words):
    """The call ends as `die` ends it (exit 2), its message naming `words`."""
    import contextlib
    import io
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            call()
    except SystemExit as error:
        assert error.code == 2 and words in err.getvalue(), (error.code, err.getvalue())
    else:
        raise AssertionError(f"not refused: {words}")


def device_out_of_cluster():
    """A device declared with `cluster: null` (#1115, pve-infra) leaves its cluster: the planned update names the
    cluster and the status, the next plan nothing; a device without the key keeps its cluster, as the package does."""
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    # The entry as it stood before its repurpose (#1104): named pve-infra, outside the lifecycle, declared offline.
    entry = next(d for d in seed["devices"] if d["name"] == "pve-rack")
    for key in ("renamed_from", "lifecycle"):
        del entry[key]
    entry.update(name="pve-infra", status="offline")

    def taken():
        return {"doku-lab": snapshots()["doku-lab"]}

    assert sync.unclustered_devices(seed) == {"pve-infra"}
    before = copy.deepcopy(seed)
    old = next(d for d in before["devices"] if d["name"] == "pve-infra")
    old.update(cluster="doku-lab", status="active")
    api = FakeNetBox()
    sync.reconcile(before, MACHINES, taken(), api, True, facts(), parked=())
    cluster = api.get("virtualization/clusters", name="doku-lab")["id"]
    assert api.get("dcim/devices", name="pve-infra")["cluster"] == cluster
    plan = sync.reconcile(seed, MACHINES, taken(), api, False, facts(), parked=())
    devices = [op for op in plan.operations if op.startswith("update  device ")]
    assert devices == [f"update  device pve-infra: cluster: {cluster} -> None, status: 'active' -> 'offline'"], devices
    sync.reconcile(seed, MACHINES, taken(), api, True, facts(), parked=())
    recorded = api.get("dcim/devices", name="pve-infra")
    assert recorded["cluster"] is None and recorded["status"] == "offline", recorded
    assert api.get("dcim/devices", name="pve-core")["cluster"] == cluster, "the other hosts stay in the cluster"
    assert not [op for op in sync.reconcile(seed, MACHINES, taken(), api, False, facts(), parked=()).operations if "device pve-infra" in op]
    # Without the key, the package's behaviour: the cluster NetBox holds stays.
    keyless = copy.deepcopy(before)
    del next(d for d in keyless["devices"] if d["name"] == "pve-infra")["cluster"]
    assert sync.unclustered_devices(keyless) == frozenset()
    kept = FakeNetBox()
    sync.reconcile(before, MACHINES, taken(), kept, True, facts(), parked=())
    assert not [op for op in sync.reconcile(keyless, MACHINES, taken(), kept, False, facts(), parked=()).operations if "cluster" in op]
    # Dropping `facts` (a host that is off reports nothing) leaves what NetBox already holds: the serial, the ports, their
    # hardware addresses and the inventory items stay, and the plan touches none of them (review of #1115).
    read = dict(facts(), **{"pve-infra": copy.deepcopy(facts()["pve-core"])})
    held = FakeNetBox()
    sync.reconcile(before, MACHINES, taken(), held, True, read, parked=())
    device = held.get("dcim/devices", name="pve-infra")
    assert device["serial"] == SERIAL
    ports = {i["id"] for i in held.objects["dcim/interfaces"] if i.get("device") == device["id"]}

    def holding():
        mine = lambda o: o.get("device") == device["id"] or o.get("assigned_object_id") in ports or o.get("id") == device["id"]
        return {path: sorted(repr(sorted(o.items())) for o in held.objects.get(path, []) if mine(o))
                for path in ("dcim/interfaces", "dcim/inventory-items", "dcim/mac-addresses")}

    hold = holding()
    assert hold["dcim/interfaces"] and hold["dcim/inventory-items"] and hold["dcim/mac-addresses"], hold
    plan = sync.reconcile(seed, MACHINES, taken(), held, False, facts(), parked=())
    touching = [op for op in plan.operations if "pve-infra" in op]
    assert touching == [f"update  device pve-infra: cluster: {cluster} -> None, status: 'active' -> 'offline'"], touching
    assert not [op for op in plan.operations if op.startswith("delete")], plan.operations
    sync.reconcile(seed, MACHINES, taken(), held, True, facts(), parked=())
    assert holding() == hold, "ports, hardware addresses and inventory items unchanged"
    assert held.get("dcim/devices", name="pve-infra")["serial"] == SERIAL


def fill_only():
    """#1104 review finding 3 (doku-netbox 0.6.0, #1267): on a device NetBox has, outside the lifecycle, what the host
    reports fills what NetBox holds empty and never replaces what it holds: a different serial number, another primary
    hardware address of a port, a part recorded with another serial number are conflicts, never operations. `plan`
    refuses such a plan with nothing saved, `apply` refuses it with nothing written, `sync` writes its operations and
    prints each conflict and keeps them in a private report. Values are shown only as the package shows them."""
    import json
    import stat
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    seed["cables"] = []
    taken = lambda: {"doku-lab": snapshots()["doku-lab"]}  # noqa: E731
    api = FakeNetBox()
    sync.reconcile(seed, MACHINES, taken(), api, True, facts(), parked=())
    assert sync.reconcile(seed, MACHINES, taken(), api, False, facts(), parked=()).operations == []
    core = api.get("dcim/devices", name="pve-core")
    nic0 = api.get("dcim/interfaces", device=core["id"], name="nic0")
    parts = {i["name"]: i for i in api.objects["dcim/inventory-items"] if i["device"] == core["id"]}

    def plan():
        return sync.reconcile(seed, MACHINES, taken(), api, False, facts(), parked=())

    def touching(result, words):
        return [op for op in result.operations if all(w in op for w in words)]

    # Empty in NetBox: filled. The serial, a port's primary address, a part's part number, a part that is gone.
    core["serial"], parts["CPU"]["part_id"] = "", ""
    nic0["primary_mac_address"] = None
    api.objects["dcim/inventory-items"].remove(parts["nvme0n1"])
    filled = plan()
    assert not filled.plan.conflicts, [c.line() for c in filled.plan.conflicts]
    assert touching(filled, ("update  device pve-core", "serial")), filled.operations
    assert touching(filled, ("pve-core", "nic0")) and touching(filled, ("create", "nvme0n1")), filled.operations
    sync.reconcile(seed, MACHINES, taken(), api, True, facts(), parked=())
    nvme = api.get("dcim/inventory-items", device=core["id"], name="nvme0n1")
    assert core["serial"] == SERIAL and parts["CPU"]["part_id"].startswith("11th Gen Intel")
    assert nvme["serial"] == "DISK-SYNTHETIC" and nvme["discovered"] is True and nvme["role"] == api.get("dcim/inventory-item-roles", slug="disk")["id"]
    assert api.get("dcim/interfaces", id=nic0["id"])["primary_mac_address"] == api.get("dcim/mac-addresses", mac_address=HOST_MAC)["id"]
    assert plan().operations == [], "filled once"
    # A part renamed in NetBox is found by its serial number: not recorded a second time, and what the sync keeps on
    # it besides the observed fields (its role) is kept on that record; so on a part of its own name.
    parts["Memory 1"]["name"] = "DIMM A"
    assert not touching(plan(), ("Memory 1",)) and not plan().plan.conflicts
    memory_role = parts["Memory 1"].pop("role")
    del parts["Memory 2"]["role"]
    sync.reconcile(seed, MACHINES, taken(), api, True, facts(), parked=())
    assert [i["name"] for i in api.objects["dcim/inventory-items"] if i["device"] == core["id"] and i.get("serial") == "MEM-SYNTHETIC"] == ["DIMM A"]
    assert parts["Memory 1"]["role"] == memory_role == parts["Memory 2"]["role"], (parts["Memory 1"], parts["Memory 2"])
    parts["Memory 1"]["name"] = "Memory 1"
    assert plan().operations == []
    # A device under the lifecycle keeps the lifecycle's rule: its serial and parts are not filled by the sync.
    owned = copy.deepcopy(seed)
    next(d for d in owned["devices"] if d["name"] == "pve-core")["lifecycle"] = True
    core["serial"], parts["CPU"]["part_id"] = "", ""
    lifecycle = sync.reconcile(owned, MACHINES, taken(), api, False, facts(), parked=())
    assert not touching(lifecycle, ("device pve-core", "serial")) and not touching(lifecycle, ("CPU",)), lifecycle.operations
    assert not lifecycle.plan.conflicts and any("pve-core" in line and "lifecycle" in line for line in lifecycle.review), lifecycle.review
    core["serial"], parts["CPU"]["part_id"] = SERIAL, facts()["pve-core"]["cpu"]["model"][:50]

    # Held differently: conflicts, no operation, nothing changed by sync.
    core["serial"], parts["Memory 1"]["serial"] = "SYN-HELD-0001", "MEM-HELD"
    other = api.create("dcim/mac-addresses", {"mac_address": "6C:24:08:00:00:99", "assigned_object_type": "dcim.interface", "assigned_object_id": nic0["id"]})
    api.get("dcim/interfaces", id=nic0["id"])["primary_mac_address"] = other["id"]
    held = plan()
    kinds = sorted((c.kind, c.object, c.field) for c in held.plan.conflicts)
    assert kinds == [("hardware_address", "device pve-core port nic0", "mac_address"), ("inventory", "pve-core Memory 1", "serial"),
                     ("serial", "pve-core", "serial")], kinds
    assert not touching(held, ("device pve-core",)) and not touching(held, ("Memory 1",)) and not touching(held, ("nic0",)), held.operations
    shown = "\n".join(c.line() for c in held.plan.conflicts)
    assert not any(v in shown for v in (SERIAL, "SYN-HELD-0001", "MEM-SYNTHETIC", "MEM-HELD", HOST_MAC, "6C:24:08:00:00:99")), shown
    assert sync.Plan.from_json(held.plan.to_json()).conflicts == held.plan.conflicts, "the conflicts survive the plan file"
    writes = len(api.writes)
    try:
        sync.apply_saved(held.plan, api, api.url)
    except sync.PlanError as error:
        assert "3 conflict(s) that need a person's decision; nothing was written" in str(error) and len(api.writes) == writes, error
    else:
        raise AssertionError("a plan with conflicts is applied only by sync")

    saved = {name: getattr(sync, name) for name in ("load_seed", "load_snapshots", "load_iac", "load_facts", "NetBox", "OVERLAY", "PLAN_FILE", "CONFLICTS")}

    def command(argv):
        printed, errors, code = [], [], 0
        sync.print = lambda *args, **kw: (errors if kw.get("file") is sync.sys.stderr else printed).append(" ".join(str(a) for a in args))
        try:
            sync.main(argv)
        except SystemExit as error:
            code = error.code
        finally:
            del sync.print
        return code, "\n".join(printed).splitlines(), errors

    with tempfile.TemporaryDirectory() as directory:
        try:
            sync.load_seed, sync.load_iac, sync.load_facts = (lambda: seed), (lambda _: MACHINES), (lambda _: facts())
            sync.load_snapshots = lambda _: (taken(), [])
            sync.NetBox, sync.OVERLAY = (lambda url, token: api), ROOT / ".local/netbox/absent-in-tests.json"
            sync.PLAN_FILE, sync.CONFLICTS = Path(directory) / "plan.json", Path(directory) / "sync-conflicts.txt"
            sync.os.environ["NETBOX_SYNC_TOKEN"] = "synthetic-token"
            writes = len(api.writes)
            code, out, errors = command(["plan"])
            assert code == 2 and not sync.PLAN_FILE.exists() and len(api.writes) == writes, (code, out[-3:], errors)
            assert "3 conflict(s) that need a person's decision" in "".join(errors) and "nothing saved" in "".join(errors), errors
            assert len([line for line in out if line.startswith("conflict: ")]) == 3 and not sync.CONFLICTS.exists()
            # A person's edit that is no conflict is still written by sync, beside the three left open.
            vm = api.get("virtualization/virtual-machines", name="k3s-server-01")
            vm["memory"] = 2048
            code, out, errors = command(["sync"])
            assert code == 0, (code, out[-5:], errors)
            assert api.get("virtualization/virtual-machines", name="k3s-server-01")["memory"] == 4096, "the operations are written"
            assert core["serial"] == "SYN-HELD-0001" and parts["Memory 1"]["serial"] == "MEM-HELD"
            assert api.get("dcim/interfaces", id=nic0["id"])["primary_mac_address"] == other["id"]
            printed = [line for line in out if line.startswith("conflict: ")]
            assert len(printed) == 3 and out[-1].startswith("3 conflict(s) left as NetBox holds them, for a person's decision: "), out[-4:]
            report = sync.CONFLICTS.read_text().splitlines()
            assert stat.S_IMODE(sync.CONFLICTS.stat().st_mode) == 0o600 and report[0].endswith(": 3 conflict(s), left as NetBox holds them")
            assert report[1:] == [line.removeprefix("conflict: ") for line in printed], report
            text = "\n".join(out + errors) + sync.CONFLICTS.read_text()
            assert not any(v in text for v in (SERIAL, "SYN-HELD-0001", "MEM-SYNTHETIC", "MEM-HELD", HOST_MAC, "6C:24:08:00:00:99")), text
            # The same saved plan given to `apply`: refused, nothing written (the package's rule, kept).
            (Path(directory) / "held.json").write_text(held.plan.to_json())
            writes = len(api.writes)
            code, out, errors = command(["apply", "--digest", held.plan.digest(), "--plan", str(Path(directory) / "held.json")])
            assert code == 2 and len(api.writes) == writes and "conflict(s) that need a person's decision" in "".join(errors), (code, errors)
            # Resolved in NetBox: the next sync reports none, and the report says so.
            core["serial"], parts["Memory 1"]["serial"] = SERIAL, "MEM-SYNTHETIC"
            api.get("dcim/interfaces", id=nic0["id"])["primary_mac_address"] = api.get("dcim/mac-addresses", mac_address=HOST_MAC)["id"]
            code, out, errors = command(["sync"])
            assert code == 0 and not [line for line in out if line.startswith("conflict: ")]
            assert sync.CONFLICTS.read_text().splitlines()[0].endswith(": 0 conflict(s), left as NetBox holds them")
            assert json.loads(held.plan.to_json())["conflicts"], "the plan file names its conflicts"
        finally:
            sync.os.environ.pop("NETBOX_SYNC_TOKEN", None)
            for name, value in saved.items():
                setattr(sync, name, value)


def retired_entries():
    """#1299 change 2: no retired entry may name another device's object (the executed `nic2` did: every device's port
    nic2). netbox-sync.py refuses one before it reads or writes anything (load_seed, doku-config): the former list's
    two `nic2` entries, a part or template by name, a cable not named by both its ends; a device, a cable by both ends,
    a guest in its cluster, a type pass. The mechanism works with the present empty list."""
    seed = yaml.safe_load((DIR / "inventory.yaml").read_text())
    assert seed["retired"] == [] and sync.unsafe_retired(seed["retired"]) == []
    assert sync.unsafe_retired(FORMER_RETIRED) == [], "the fixture holds no unsafe entry"
    former_with_nic2 = FORMER_RETIRED + [{"path": "dcim/interfaces", "name": "nic2", "reason": "synthetic, as before #1299"},
                                         {"path": "dcim/interface-templates", "name": "nic2", "reason": "synthetic, as before #1299"}]
    assert [line.split()[0] for line in sync.unsafe_retired(former_with_nic2)] == ["dcim/interfaces", "dcim/interface-templates"]
    parts = [{"path": "dcim/inventory-items", "name": "disk 3", "reason": "synthetic"},
             {"path": "dcim/module-bays", "name": "slot 1", "reason": "synthetic"},
             {"path": "dcim/front-port-templates", "name": "1", "reason": "synthetic"},
             {"path": "dcim/cables", "name": "cable 7", "reason": "synthetic: no ends"},
             {"path": "dcim/cables", "between": [["syn-host", "nic0"], ["", "3"]], "reason": "synthetic: one end names no device"}]
    assert len(sync.unsafe_retired(parts)) == len(parts)
    own = [{"path": "dcim/devices", "name": "syn-old-host", "reason": "synthetic"},
           {"path": "dcim/cables", "between": [["syn-host", "nic0"], ["switch", "3"]], "reason": "synthetic"},
           {"path": "virtualization/virtual-machines", "name": "syn-vm", "cluster": "doku-lab", "reason": "synthetic"},
           {"path": "dcim/device-types", "slug": "syn-type", "reason": "synthetic"}]
    assert sync.unsafe_retired(own) == []
    for seed_ in ({"retired": parts[:1]}, {"retired": former_with_nic2}):
        refused = io.StringIO()
        with contextlib.redirect_stderr(refused):
            try:
                sync.checked_retired(seed_)
                raise AssertionError("an unsafe retired entry was accepted")
            except SystemExit as stop:
                assert stop.code == 2 and "by hand" in refused.getvalue(), refused.getvalue()
    assert sync.checked_retired({"retired": []}) == {"retired": []} and sync.checked_retired({}) == {}
    # What the commands read: refused before anything else, the generated configuration as well.
    saved = sync.SEED
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "inventory.yaml"
        bad.write_text((DIR / "inventory.yaml").read_text().replace("retired: []", "retired:\n  - {path: dcim/interfaces, name: nic2, reason: synthetic}"))
        sync.SEED = bad
        try:
            for call in (sync.load_seed, sync.doku_config_text):
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        call()
                        raise AssertionError(f"{call.__name__} read an unsafe retired entry")
                    except SystemExit:
                        pass
        finally:
            sync.SEED = saved


def main():
    try:
        chart()
    except ChartUnavailable as reason:  # the reconciliation, guards and units below need no chart
        print(f"SKIPPED: the chart rendering ({reason}); run tests/netbox.py where helm and the chart download are")
    access()
    sso_pipeline()
    make_guards()
    reconciliation()
    offline_node()
    lifecycle_serial()
    fill_only()
    reviewed_plan()
    parked_guests()
    device_out_of_cluster()
    repurpose()
    wireless_and_tunnels()
    allocation()
    host_facts()
    discovery()
    package()
    doku_config()
    retired_entries()
    child_environments()
    unapplied_roots()
    apply_journal()
    export()
    documentation()
    seed_and_inventory()
    test_descriptions_fit_netbox()
    print("PASS: chart pinned with single replicas, shared PostgreSQL, pinned Valkey, no secret in Git, LAN-only route; "
          "diagram plugins pinned by checksum and installed on a volume; reconciliation idempotent, never deletes, never overwrites what people entered, never prints serial numbers or "
          "hardware addresses; hosts report their hardware and switch port; Wi-Fi names stay out of Git; tunnel ends are what the members report; discovery read-only; "
          "discovery, reconciliation and allocation check on the hash-pinned doku-netbox; a root never applied is skipped only when marked; a parked Git VM is recorded offline; its CLI configuration generated from inventory.yaml")


if __name__ == "__main__":
    main()
