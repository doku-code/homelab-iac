#!/usr/bin/env python3
"""Plane Community Edition (TASK-055): render services/plane (the pinned chart plane-ce through kustomize, with its
patches) and check pins, replicas, resources, Secrets, route, hooks and the database connection; run
`make plane-secrets` against a stand-in kubectl.

Needs `kubectl` (its built-in kustomize), `helm` and the chart download; no cluster access.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/plane"
HOST = "plane.doku-lab.net"
VERSION = "v1.5.1"
DATABASE = "192.168.0.60"
NAMESPACE = "plane"
SECRETS = {"plane-app-keys", "plane-app-env", "plane-live-env", "plane-doc-store", "plane-rabbitmq"}
# Also written by `make plane-secrets`, for the bundled MinIO and its bucket Job only (TASK-071): no value names it.
MINIO_SECRET = "plane-minio"
# The chart's public example values: they must never reach the cluster.
PUBLIC_DEFAULTS = ("60gp0byfz2dvffa45cxl20p1scy9xbpf6d8c5y0geejgkyp1b5", "htbqvBJAgpm9bzvf3r4urJer0ENReatceh")
SYNTHETIC = {  # shapes of the real values (hexadecimal, from scripts/ensure-secrets.py), not values
    "PLANE_SECRET_KEY": "a1" * 32, "PLANE_LIVE_SERVER_SECRET_KEY": "b2" * 32, "PLANE_MINIO_ROOT_PASSWORD": "c3" * 32,
    "PLANE_RABBITMQ_PASSWORD": "d4" * 32, "PG_APP_PLANE_PASSWORD": "e5" * 32,
}
# Plane's Garage key in the shapes garage-buckets.py writes to /plane (TASK-071), not values.
GARAGE_KEY = {"PLANE_UPLOADS_ACCESS_KEY_ID": "GK" + "f6" * 12, "PLANE_UPLOADS_SECRET_ACCESS_KEY": "a7" * 32}
sys.dont_write_bytecode = True


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def recipe(target):
    match = re.search(rf"^{target}:.*\n((?:\t.*\n)+)", (ROOT / "Makefile").read_text(), re.M)
    assert match, target
    return match.group(1)


def mebibytes(quantity):
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}
    match = re.fullmatch(r"(\d+)(Ki|Mi|Gi)?", str(quantity))
    assert match, quantity
    return int(match.group(1)) * units[match.group(2)] if match.group(2) else int(match.group(1)) / 2**20


def build(edit_values=None):
    """What Argo CD renders from services/plane, in two steps on a copy: `helm template` of the chart exactly as the
    kustomization's helmCharts entry names it, then kustomize with the same resources and patches on that output.
    (kubectl's built-in kustomize runs its Helm step only with Helm 3; Argo CD's repo server ships Helm 3, this
    workstation Helm 4. The patches are applied by kustomize itself either way.)"""
    with tempfile.TemporaryDirectory(prefix="plane-test-") as tmp:
        work = Path(tmp) / "plane"
        shutil.copytree(DIR, work, ignore=shutil.ignore_patterns("charts"))
        if edit_values:
            values = yaml.safe_load((work / "values.yaml").read_text())
            edit_values(values)
            (work / "values.yaml").write_text(yaml.safe_dump(values))
        kustomization = yaml.safe_load((work / "kustomization.yaml").read_text())
        (chart,) = kustomization.pop("helmCharts")
        helm = subprocess.run(["helm", "template", chart["releaseName"], chart["name"], "--repo", chart["repo"], "--version",
                               chart["version"], "--namespace", chart["namespace"], "-f", str(work / chart["valuesFile"])],
                              capture_output=True, text=True)
        if helm.returncode != 0:
            return helm
        (work / "chart-rendered.yaml").write_text(helm.stdout)
        kustomization["resources"] = ["chart-rendered.yaml", *kustomization["resources"]]
        (work / "kustomization.yaml").write_text(yaml.safe_dump(kustomization))
        return subprocess.run(["kubectl", "kustomize", str(work)], capture_output=True, text=True)


def pins():
    application = yaml.safe_load((ROOT / "services/argocd/apps/plane.yaml").read_text())
    spec = application["spec"]
    assert spec["project"] == "platform" and spec["destination"]["namespace"] == NAMESPACE
    assert spec["sources"] == [{"repoURL": "https://git.doku-lab.net/Homelab/homelab-iac.git", "targetRevision": "main",
                                "path": "services/plane"}], "one source: the kustomization renders the chart"
    assert spec["syncPolicy"]["automated"] == {"prune": False, "selfHeal": True}
    kustomization = yaml.safe_load((DIR / "kustomization.yaml").read_text())
    (chart,) = kustomization["helmCharts"]
    assert chart == {"name": "plane-ce", "repo": make_var("PLANE_REPO"), "version": make_var("PLANE_CHART_VERSION"),
                     "releaseName": "plane", "namespace": NAMESPACE, "valuesFile": "values.yaml"}
    assert chart["repo"] == "https://helm.plane.so" and chart["version"] == "1.9.2"
    values = yaml.safe_load((DIR / "values.yaml").read_text())
    assert values["planeVersion"] == VERSION
    assert values["ingress"]["ingressClass"] == "traefik" and values["ingress"]["appHost"] == HOST
    assert values["ingress"]["traefik"]["entryPoints"] == ["websecure"] and values["ssl"]["externalTermination"] is True
    assert values["env"]["requireExplicitSecrets"] is True
    assert values["postgres"]["local_setup"] is False, "the shared PostgreSQL, not a bundled one"
    assert values["minio"]["local_setup"] is True and values["minio"]["storageClass"] == "nvme-shared", "uploads on the shared NVMe"
    assert set(values["external_secrets"].values()) >= SECRETS
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    assert "plane" in [a["name"] for a in apps], "database and role plane on the shared PostgreSQL"
    project = (ROOT / "services/argocd/access.yaml").read_text()
    assert f"namespace: {NAMESPACE}}}" in project
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites[HOST] == "192.168.0.45", "served in k3s: the name answers with the cluster's ingress"
    # No credential in Git: the chart's public defaults are blanked, every secret-looking value is empty.
    text = "".join(p.read_text() for p in sorted(DIR.rglob("*")) if p.is_file())
    assert not any(d in text for d in PUBLIC_DEFAULTS)
    for section, key in (("env", "secret_key"), ("env", "live_server_secret_key"), ("env", "pgdb_password"),
                         ("rabbitmq", "default_password"), ("minio", "root_password")):
        assert values[section][key] == "", f"{section}.{key} comes from a Secret"


def rendered():
    result = build()
    assert result.returncode == 0, result.stderr
    docs = [d for d in yaml.safe_load_all(result.stdout) if d]
    assert all(d["metadata"].get("namespace", NAMESPACE) == NAMESPACE for d in docs)
    kinds = [d["kind"] for d in docs]
    assert "Secret" not in kinds, "every credential comes from the Secrets written by `make plane-secrets`"
    assert not any(d in result.stdout for d in PUBLIC_DEFAULTS)
    by = lambda kind: {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}  # noqa: E731

    deployments, statefulsets, jobs = by("Deployment"), by("StatefulSet"), by("Job")
    assert set(deployments) == {f"plane-{c}-wl" for c in ("web", "space", "admin", "live", "api", "worker", "beat-worker")}
    assert set(statefulsets) == {"plane-redis-wl", "plane-rabbitmq-wl", "plane-minio-wl"}, "no bundled PostgreSQL"
    assert set(jobs) == {"plane-api-migrate-1", "plane-minio-bucket-1"}
    requested = 0
    for name, workload in {**deployments, **statefulsets, **jobs}.items():
        if workload["kind"] != "Job":
            assert workload["spec"].get("replicas", 1) == 1, f"{name}: one replica"
        pod = workload["spec"]["template"]["spec"]
        for container in pod.get("initContainers", []) + pod["containers"]:
            image = container["image"]
            assert re.search(r":(v?\d+\.\d+\.\d+|RELEASE\.[0-9TZ-]+|\d+\.\d+\.\d+-[a-z0-9.-]+)$", image), f"{name}: {image} is not pinned"
            if "makeplane" in image:
                assert image.endswith(f":{VERSION}") and container["imagePullPolicy"] == "IfNotPresent", image
            resources = container.get("resources", {})
            for part in ("requests", "limits"):
                assert resources.get(part, {}).get("memory") and resources[part].get("cpu"), f"{name}/{container['name']}: {part}"
            if workload["kind"] != "Job" and container in pod["containers"]:
                requested += mebibytes(resources["requests"]["memory"])
            # No literal credential in a pod: they come by reference only.
            for entry in container.get("env", []):
                assert "valueFrom" in entry or not re.search(r"PASS|SECRET|KEY", entry["name"]), f"{name}: {entry['name']}"
    assert requested <= 2048, f"{requested} MiB requested: sized for one user, about 2 GiB at most"

    # Secrets by reference, all required; the signing keys last (they win over anything in the other Secrets).
    referenced = set()
    for name in [*deployments, "plane-api-migrate-1"]:
        workload = deployments.get(name) or jobs[name]
        (container,) = workload["spec"]["template"]["spec"]["containers"]
        refs = [e["secretRef"] for e in container.get("envFrom", []) if "secretRef" in e]
        assert all(r["optional"] is False for r in refs), name
        referenced |= {r["name"] for r in refs}
        if name.startswith(("plane-web", "plane-space", "plane-admin")):
            assert not refs, f"{name}: the frontends need no credential"
        else:
            assert refs[-1]["name"] == "plane-app-keys", f"{name}: the shared keys come last"
    for name in statefulsets:
        (container,) = statefulsets[name]["spec"]["template"]["spec"]["containers"]
        referenced |= {e["secretRef"]["name"] for e in container.get("envFrom", []) if "secretRef" in e}
    assert referenced == SECRETS | {MINIO_SECRET}, referenced ^ (SECRETS | {MINIO_SECRET})
    # TASK-071: the bundled MinIO and its bucket Job read their own Secret only, never plane-doc-store (which points
    # Plane at the store services/plane/object-store.yaml selects); Plane's workloads never read MinIO's.
    for workload in (statefulsets["plane-minio-wl"], jobs["plane-minio-bucket-1"]):
        (container,) = workload["spec"]["template"]["spec"]["containers"]
        assert container["envFrom"] == [{"secretRef": {"name": MINIO_SECRET, "optional": False}}], workload["metadata"]["name"]
    for name in ("plane-api-wl", "plane-worker-wl", "plane-beat-worker-wl", "plane-api-migrate-1"):
        (container,) = (deployments.get(name) or jobs[name])["spec"]["template"]["spec"]["containers"]
        refs = [e["secretRef"]["name"] for e in container["envFrom"] if "secretRef" in e]
        assert "plane-doc-store" in refs and MINIO_SECRET not in refs, name

    # Volumes: MinIO on the shared NVMe, the transient services on the node.
    classes = {n: s["spec"]["volumeClaimTemplates"][0]["spec"]["storageClassName"] for n, s in statefulsets.items()}
    assert classes == {"plane-redis-wl": "local-path", "plane-rabbitmq-wl": "local-path", "plane-minio-wl": "nvme-shared"}

    # The chart's Jobs as Argo CD Sync hooks, recreated at each sync.
    for name, job in jobs.items():
        annotations = job["metadata"].get("annotations", {})
        assert annotations.get("argocd.argoproj.io/hook") == "Sync", name
        assert annotations.get("argocd.argoproj.io/hook-delete-policy") == "BeforeHookCreation", name
        assert 0 < job["spec"]["activeDeadlineSeconds"] <= 900 and job["spec"]["backoffLimit"] <= 3, f"{name}: a hook cannot hold the sync"
    (migrator,) = jobs["plane-api-migrate-1"]["spec"]["template"]["spec"]["containers"]
    assert migrator["command"] == ["./bin/docker-entrypoint-migrator.sh"]
    # The bucket: no anonymous access (Plane serves files by presigned URL), and a failure fails the Job.
    (bucket,) = jobs["plane-minio-bucket-1"]["spec"]["template"]["spec"]["containers"]
    script = "\n".join(bucket["command"] + bucket["args"])
    assert not re.search(r"anonymous set (download|public|upload)|policy set", script), "the uploads are not readable without an account"
    assert "mc anonymous set none" in script and "mc mb --ignore-existing" in script
    assert "set -eu" in script and "exit 0" not in script, "an error fails the Job"
    assert re.search(r"until /usr/bin/mc alias set .*\n(.*\n)*.*-ge 60 \].*exit 1", script), "waits for MinIO, bounded"
    for name, deployment in deployments.items():
        assert "argocd.argoproj.io/hook" not in deployment["metadata"].get("annotations", {}), f"{name} stays a tracked resource"

    # The route: Traefik's websecure, the default TLS store, LAN only on every path, the app's name only.
    (route,) = by("IngressRoute").values()
    assert route["metadata"]["name"] == "plane-ingress"
    assert route["spec"]["entryPoints"] == ["websecure"] and route["spec"]["tls"] == {}
    paths = []
    for rule in route["spec"]["routes"]:
        match = re.fullmatch(rf"Host\(`{re.escape(HOST)}`\) && PathPrefix\(`([^`]+)`\)", rule["match"])
        assert match, rule["match"]
        paths.append(match.group(1))
        assert rule["middlewares"][0] == {"name": "admin-lan"}, f"{rule['match']}: LAN only"
        # The single-page apps under a base path get their trailing slash (the bare path renders an empty page).
        redirected = {"name": "trailing-slash"} in rule["middlewares"]
        assert redirected == (match.group(1) in ("/spaces", "/god-mode")), f"{rule['match']}: trailing-slash redirect"
    assert paths == ["/spaces", "/god-mode", "/api", "/auth", "/static/", "/live", "/uploads", "/"], paths
    assert len(by("IngressRoute")) == 1, "no route to the MinIO or RabbitMQ consoles"
    middlewares = by("Middleware")
    assert middlewares["admin-lan"]["spec"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24", "10.42.0.0/16"]
    assert "plane-body-limit" in middlewares
    trailing_slash(middlewares["trailing-slash"]["spec"]["redirectRegex"])
    assert not by("Certificate") and not by("Issuer") and not by("Ingress"), "the certificate is the cluster's wildcard"
    config = by("ConfigMap")["plane-app-vars"]["data"]
    assert config["WEB_URL"] == f"https://{HOST}" and config["DEBUG"] == "0"
    assert config["ENABLE_SIGNUP"] == "0", "no open sign-up: invited addresses and the first administrator only"
    assert ("Namespace", NAMESPACE) in {(d["kind"], d["metadata"]["name"]) for d in docs}
    network_policies(docs)


def trailing_slash(redirect):
    """The redirect as Traefik applies it: Go's regexp on the full URL with its query, `${n}` in the replacement
    (Python's re agrees with RE2 on this pattern). Only the bare /god-mode and /spaces move, keeping the query."""
    assert redirect["permanent"] is True
    replacement = re.sub(r"\$\{(\d+)\}", r"\\g<\1>", redirect["replacement"])
    cases = {
        f"https://{HOST}/god-mode": f"https://{HOST}/god-mode/",
        f"https://{HOST}/spaces": f"https://{HOST}/spaces/",
        f"https://{HOST}/god-mode?error_code=5155": f"https://{HOST}/god-mode/?error_code=5155",
        f"https://{HOST}/god-mode/": None,
        f"https://{HOST}/god-mode/?error_code=5155": None,
        f"https://{HOST}/god-mode/general/": None,
        f"https://{HOST}/spaces/issues/abc": None,
        f"https://{HOST}/spacesx": None,
        f"https://{HOST}/": None,
        f"https://{HOST}/api/instances/": None,
    }
    for url, expected in cases.items():
        match = re.search(redirect["regex"], url)
        result = re.sub(redirect["regex"], replacement, url) if match else None
        assert result == expected, f"{url}: {result} instead of {expected}"


def selects(selector, labels):
    """Kubernetes label-selector semantics for matchLabels and the In operator (all the policies here use)."""
    if any(labels.get(k) != v for k, v in (selector.get("matchLabels") or {}).items()):
        return False
    for expression in selector.get("matchExpressions") or []:
        assert expression["operator"] == "In", expression
        if labels.get(expression["key"]) not in expression["values"]:
            return False
    return True


def admitted(policies, pod_labels, source_namespace, source_labels):
    """Ports on which a pod of the namespace admits a source under these policies ("all" for every port)."""
    selecting = [p for p in policies if selects(p["spec"]["podSelector"], pod_labels)]
    assert selecting, f"{pod_labels}: no policy selects this pod"
    ports = set()
    for policy in selecting:
        for rule in policy["spec"].get("ingress", []):
            for peer in rule.get("from", []):
                assert "ipBlock" not in peer, "no address-based exceptions"
                if "namespaceSelector" in peer:
                    namespace_ok = selects(peer["namespaceSelector"], {"kubernetes.io/metadata.name": source_namespace})
                else:
                    namespace_ok = source_namespace == NAMESPACE
                if namespace_ok and selects(peer.get("podSelector", {}), source_labels):
                    ports |= {p["port"] for p in rule["ports"]} if rule.get("ports") else {"all"}
    return ports


def network_policies(docs):
    policies = [d for d in docs if d["kind"] == "NetworkPolicy"]
    deny = [p for p in policies if p["spec"]["podSelector"] == {} and not p["spec"].get("ingress")]
    assert deny and all(p["spec"]["policyTypes"] == ["Ingress"] for p in policies), "default deny for ingress"
    pods = {d["metadata"]["name"]: d["spec"]["template"]["metadata"].get("labels", {})
            for d in docs if d["kind"] in ("Deployment", "StatefulSet", "Job")}
    traefik = ("kube-system", {"app.kubernetes.io/name": "traefik", "app.kubernetes.io/instance": "traefik-kube-system"})
    others = [("kube-system", {"k8s-app": "kube-dns"}), ("homepage", {"app.kubernetes.io/name": "homepage"}),
              ("windmill", {"app": "windmill-workers"}), ("default", {})]
    expected = {"plane-web-wl": {3000}, "plane-space-wl": {3000}, "plane-admin-wl": {3000}, "plane-live-wl": {3000},
                "plane-api-wl": {8000}, "plane-minio-wl": {9000}}
    for name, labels in pods.items():
        assert admitted(policies, labels, NAMESPACE, {"app.name": "plane-plane-api"}) == {"all"}, f"{name}: Plane's own pods connect"
        # Valkey, RabbitMQ, the workers and the Jobs (the PostgreSQL clients apart from api) admit nothing from outside.
        assert admitted(policies, labels, *traefik) == expected.get(name, set()), f"{name}: Traefik on the service port only"
        for source in others:
            assert admitted(policies, labels, *source) == set(), f"{name}: {source[0]} cannot connect"
    assert {"plane-redis-wl", "plane-rabbitmq-wl", "plane-worker-wl", "plane-beat-worker-wl", "plane-api-migrate-1"} <= set(pods)
    services = {d["metadata"]["name"]: d["spec"] for d in docs if d["kind"] == "Service"}
    for name, ports in expected.items():
        service = services[name.removesuffix("-wl")]
        assert ports == {p["targetPort"] for p in service["ports"]} & ports, f"{name}: the admitted port is the service's"
        assert selects({"matchLabels": service["selector"]}, pods[name]), name


def explicit_secrets():
    """Should the chart ever render its own Secrets again, the render fails instead of using its public example keys."""
    def drop(values):
        for name in ("app_keys_existingSecret", "app_env_existingSecret", "live_env_existingSecret"):
            values["external_secrets"][name] = ""
    result = build(drop)
    assert result.returncode != 0 and "requireExplicitSecrets" in result.stderr, result.stderr[-500:]


FAKE_KUBECTL = r'''#!/usr/bin/env python3
"""Stand-in for kubectl: `create ... --dry-run=client -o yaml` prints the object, `apply -f -` records it."""
import json, os, sys
args = sys.argv[1:]
log = os.environ["FAKE_KUBECTL_LOG"]
if "apply" in args:
    with open(log, "a") as out:
        out.write(json.dumps({"args": args, "stdin": sys.stdin.read()}) + "\n")
elif args[args.index("create") + 1] == "namespace":
    print("apiVersion: v1\nkind: Namespace\nmetadata:\n  name: " + args[args.index("namespace") + 1])
else:
    name = args[args.index("generic") + 1]
    (source,) = [a.split("=", 1)[1] for a in args if a.startswith("--from-env-file=")]
    data = dict(line.split("=", 1) for line in open(source).read().splitlines() if line)
    print(json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": name}, "stringData": data}))
'''


def make_targets():
    for target, guard in (("plane-secrets", "PLANE_SECRETS_APPROVED"), ("plane-secrets-init", "PLANE_SECRETS_INIT_APPROVED"),
                          ("plane-deploy", "PLANE_DEPLOY_APPROVED")):
        assert f'test "$({guard})" = yes' in recipe(target), target
        refused = subprocess.run(["make", "-C", str(ROOT), target], capture_output=True, text=True, env={**os.environ, guard: ""})
        assert refused.returncode != 0 and "Approve" in refused.stderr, target
    assert "scripts/ensure-secrets.py /plane" in recipe("plane-secrets-init") and "PG_APP_PLANE_PASSWORD" in recipe("plane-secrets-init")
    assert "apply -f services/argocd/apps/plane.yaml" in recipe("plane-deploy") and "helm " not in recipe("plane-deploy")
    assert "tests/plane.py" in recipe("plane-check")

    def plane_secrets(tmp, extra, config=None):
        """`make plane-secrets` against the stand-in kubectl: (result, {Secret: data} or None when nothing was applied)."""
        log = Path(tmp) / "applied.jsonl"
        if log.exists():
            log.unlink()
        env = {**os.environ, **SYNTHETIC, "PATH": f"{tmp}:{os.environ['PATH']}", "FAKE_KUBECTL_LOG": str(log), **extra}
        env.pop("PLANE_OBJECTS_CONFIG", None)
        if config:
            env["PLANE_OBJECTS_CONFIG"] = str(config)
        result = subprocess.run(["make", "-C", str(ROOT), "--no-print-directory", "plane-secrets", "PLANE_SECRETS_APPROVED=yes"],
                                capture_output=True, text=True, env=env)
        if not log.exists():
            return result, None
        applied = [json.loads(line) for line in log.read_text().splitlines()]
        objects = [yaml.safe_load(a["stdin"]) for a in applied]
        assert all(a["args"][:2] == ["--context", "doku-lab"] for a in applied)
        assert all(a["args"][2:4] == ["-n", NAMESPACE] for a in applied[1:]), "the Secrets go to the namespace plane"
        assert objects[0]["kind"] == "Namespace"
        return result, {o["metadata"]["name"]: o["stringData"] for o in objects[1:]}

    with tempfile.TemporaryDirectory(prefix="plane-kubectl-") as tmp:
        fake = Path(tmp) / "kubectl"
        fake.write_text(FAKE_KUBECTL)
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        missing, applied = plane_secrets(tmp, {"PG_APP_PLANE_PASSWORD": ""})
        assert missing.returncode != 0 and "PG_APP_PLANE_PASSWORD" in missing.stderr and applied is None
        unsafe, applied = plane_secrets(tmp, {"PLANE_RABBITMQ_PASSWORD": "a@b/c"})
        assert unsafe.returncode != 0 and "goes into a URL" in unsafe.stderr and applied is None
        # Both positions of the switch (TASK-071): the committed file with `store: minio` and with `store: garage`,
        # nothing else changed; the committed file itself is one of them.
        committed = (DIR / "object-store.yaml").read_text()
        assert len(re.findall(r"^store: (?:minio|garage)$", committed, re.M)) == 1, "one store line"
        position = {}
        for name in ("minio", "garage"):
            position[name] = Path(tmp) / f"object-store-{name}.yaml"
            position[name].write_text(re.sub(r"^store: \w+$", f"store: {name}", committed, flags=re.M))
        default, _ = plane_secrets(tmp, GARAGE_KEY)
        assert default.returncode == 0, default.stderr
        assert f"Plane's object store: {yaml.safe_load(committed)['store']} " in default.stdout, "the committed position is used"
        done, secrets = plane_secrets(tmp, {}, position["minio"])
        assert done.returncode == 0, done.stderr
        printed = done.stdout + done.stderr
        assert not any(v in printed for v in SYNTHETIC.values()), "no value is printed"
        assert "Plane's object store: minio (http://plane-minio:9000, bucket uploads)" in done.stdout, done.stdout
        switched = position["garage"]
        without_key, applied = plane_secrets(tmp, {}, switched)
        assert without_key.returncode != 0 and "PLANE_UPLOADS_ACCESS_KEY_ID" in without_key.stderr and not applied, \
            "without Plane's Garage key no Secret is applied, not even the others (the namespace may be)"
        on_garage, garage_secrets = plane_secrets(tmp, GARAGE_KEY, switched)
        assert on_garage.returncode == 0, on_garage.stderr
        assert not any(v in on_garage.stdout + on_garage.stderr for v in [*SYNTHETIC.values(), *GARAGE_KEY.values()])
        assert "Plane's object store: garage (https://s3.doku-lab.net, bucket plane-uploads)" in on_garage.stdout, on_garage.stdout
    assert set(secrets) == set(garage_secrets) == SECRETS | {MINIO_SECRET}
    s = SYNTHETIC
    values = yaml.safe_load((DIR / "values.yaml").read_text())
    # In both positions MinIO keeps its own root account, so the bundled store runs on whichever store Plane uses.
    minio = {"MINIO_ROOT_USER": "plane", "MINIO_ROOT_PASSWORD": s["PLANE_MINIO_ROOT_PASSWORD"], "AWS_ACCESS_KEY_ID": "plane",
             "AWS_SECRET_ACCESS_KEY": s["PLANE_MINIO_ROOT_PASSWORD"], "AWS_S3_BUCKET_NAME": "uploads",
             "AWS_S3_ENDPOINT_URL": "http://plane-minio:9000"}
    assert secrets[MINIO_SECRET] == garage_secrets[MINIO_SECRET] == minio
    assert {k: v for k, v in secrets.items() if k != "plane-doc-store"} == {k: v for k, v in garage_secrets.items() if k != "plane-doc-store"}, \
        "the switch changes plane-doc-store and nothing else"
    # On Garage: Plane's own key, Garage's endpoint, region and bucket, USE_MINIO=0 (presigned URLs for the endpoint);
    # no MinIO credential reaches Plane.
    assert garage_secrets["plane-doc-store"] == {
        "FILE_SIZE_LIMIT": values["env"]["doc_upload_size_limit"], "AWS_S3_BUCKET_NAME": "plane-uploads", "USE_MINIO": "0",
        "AWS_ACCESS_KEY_ID": GARAGE_KEY["PLANE_UPLOADS_ACCESS_KEY_ID"], "AWS_SECRET_ACCESS_KEY": GARAGE_KEY["PLANE_UPLOADS_SECRET_ACCESS_KEY"],
        "AWS_S3_ENDPOINT_URL": "https://s3.doku-lab.net", "AWS_REGION": "garage"}
    assert secrets["plane-app-keys"] == {"SECRET_KEY": s["PLANE_SECRET_KEY"], "LIVE_SERVER_SECRET_KEY": s["PLANE_LIVE_SERVER_SECRET_KEY"]}
    assert secrets["plane-app-keys"] == {"SECRET_KEY": s["PLANE_SECRET_KEY"], "LIVE_SERVER_SECRET_KEY": s["PLANE_LIVE_SERVER_SECRET_KEY"]}
    app = secrets["plane-app-env"]
    assert app["DATABASE_URL"] == f"postgresql://plane:{s['PG_APP_PLANE_PASSWORD']}@{DATABASE}:5432/plane?sslmode=require", \
        "role and database plane on the shared PostgreSQL, encrypted"
    assert app["REDIS_URL"] == secrets["plane-live-env"]["REDIS_URL"] == "redis://plane-redis.plane.svc.cluster.local:6379/"
    assert app["AMQP_URL"] == f"amqp://plane:{s['PLANE_RABBITMQ_PASSWORD']}@plane-rabbitmq.plane.svc.cluster.local:5672/"
    assert secrets["plane-rabbitmq"] == {"RABBITMQ_DEFAULT_USER": "plane", "RABBITMQ_DEFAULT_PASS": s["PLANE_RABBITMQ_PASSWORD"]}
    store = secrets["plane-doc-store"]
    assert store["USE_MINIO"] == "1" and store["AWS_S3_BUCKET_NAME"] == "uploads" and store["AWS_S3_ENDPOINT_URL"] == "http://plane-minio:9000"
    assert store["MINIO_ROOT_USER"] == store["AWS_ACCESS_KEY_ID"] and store["MINIO_ROOT_PASSWORD"] == store["AWS_SECRET_ACCESS_KEY"] == s["PLANE_MINIO_ROOT_PASSWORD"]
    assert set(store) == {"FILE_SIZE_LIMIT", "AWS_S3_BUCKET_NAME", "USE_MINIO", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD",
                          "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_S3_ENDPOINT_URL"}, "on MinIO: as before TASK-071"
    assert store["FILE_SIZE_LIMIT"] == values["env"]["doc_upload_size_limit"]


def documentation():
    guide = (ROOT / "docs/guides/plane.md").read_text()
    for needle in ("ADR-017", "pg_dump", "uploads", "SECRET_KEY", "LIVE_SERVER_SECRET_KEY", "sign-up", "make plane-secrets"):
        assert needle in guide, needle


def main():
    pins()
    rendered()
    explicit_secrets()
    make_targets()
    documentation()
    print(f"PASS: Plane {VERSION} (chart plane-ce {make_var('PLANE_CHART_VERSION')}) rendered through kustomize: one replica each, "
          "resources on every container within 2 GiB requested, no Secret and no public default key, every credential by "
          "reference, shared PostgreSQL with sslmode=require, MinIO on nvme-shared, migrator and bucket Jobs as bounded Sync "
          "hooks (BeforeHookCreation), bucket without anonymous access, ingress denied except within the namespace and "
          "from Traefik on the service ports, LAN-only route on websecure with the wildcard certificate, bare /god-mode and /spaces redirected to the trailing slash, open sign-up off; plane-secrets writes six Secrets "
          "without printing a value, MinIO on its own Secret, plane-doc-store for MinIO or Garage as object-store.yaml selects")


if __name__ == "__main__":
    main()
