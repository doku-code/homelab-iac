#!/usr/bin/env python3
"""One-off workloads from Penpot's backend Deployment (#683), so a procedure runs the backend exactly as the chart
configures it, without touching the Deployment Argo CD keeps in sync.

  scripts/penpot-oneoff.py compat < backend-deployment.yaml   the compatibility check before the first sync
  scripts/penpot-oneoff.py admin  < backend-deployment.json   a pod for manage.py (local administrator)

Input: one Deployment named penpot-backend (YAML or JSON: `helm template ... --show-only templates/backend-deployment.yml`
for compat, `kubectl get deployment penpot-backend -o json` for admin). Output: the manifests on stdout, YAML. Reads
and writes no credential: the environment keeps its references to the Secrets (secretKeyRef), never a value.

compat: the namespace penpot-compat with its own Valkey (the Deployment and Service of services/penpot/access.yaml,
the same pinned image) and the backend as Deployment penpot-compat-backend: assets on an emptyDir (the backend never
touches Garage), a readiness probe on /readyz. Only three Secrets are read there, penpot-secrets, penpot-database and
penpot-valkey (make penpot-compat writes them with throwaway values and the disposable database penpot_compat): every
other Secret reference (the Garage key, the OIDC client) is left out, and the backend's OIDC settings with it. Its
migrations run against the database the Secret penpot-database names (docs/guides/penpot.md, runbook step 8).

admin: Pod penpot-admin-once in penpot with the backend's environment plus the flag enable-prepl-server, which opens
the REPL manage.py talks to, bound to localhost:6063 (PENPOT_PREPL_HOST set explicitly) inside this pod only, never
the Deployment's. Labelled instance penpot-oneoff, name penpot-admin: outside the release, so the release-internal
policy neither admits it to the release's pods nor anything to it, and no Service sends traffic to it; the Valkey's
policy admits it by those two labels.
"""
import copy
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ACCESS = ROOT / "services/penpot/access.yaml"
COMPAT_NAMESPACE = "penpot-compat"
COMPAT_SECRETS = {"penpot-secrets", "penpot-database", "penpot-valkey"}
ONEOFF_LABELS = {"app.kubernetes.io/instance": "penpot-oneoff", "app.kubernetes.io/name": "penpot-admin"}
READYZ = {"httpGet": {"path": "/readyz", "port": "http"}, "periodSeconds": 10}


class Refused(Exception):
    pass


def backend(text):
    docs = [d for d in yaml.safe_load_all(text) if d]
    if len(docs) != 1 or docs[0].get("kind") != "Deployment" or docs[0].get("metadata", {}).get("name") != "penpot-backend":
        raise Refused("expected exactly one Deployment named penpot-backend on stdin")
    pod = docs[0]["spec"]["template"]["spec"]
    containers = pod.get("containers") or []
    if len(containers) != 1:
        raise Refused("expected one container in penpot-backend")
    return docs[0]


def env_list(container):
    return container.setdefault("env", [])


def set_env(container, name, value):
    env = env_list(container)
    for item in env:
        if item["name"] == name:
            item.clear()
            item.update({"name": name, "value": value})
            return
    env.append({"name": name, "value": value})


def get_env(container, name):
    for item in env_list(container):
        if item["name"] == name:
            return item.get("value")
    return None


def secret_of(item):
    """The Secret an environment entry reads, or None for a literal or another source."""
    return ((item.get("valueFrom") or {}).get("secretKeyRef") or {}).get("name")


def add_flag(container, flag):
    flags = get_env(container, "PENPOT_FLAGS")
    if flags is None:
        raise Refused("the backend has no literal PENPOT_FLAGS")
    if flag not in flags.split():
        set_env(container, "PENPOT_FLAGS", f"{flags} {flag}")


def pod_template(deployment):
    """The pod spec, cleaned of what belongs to the Deployment's own life (status, owner fields)."""
    spec = copy.deepcopy(deployment["spec"]["template"]["spec"])
    for key in ("nodeName",):
        spec.pop(key, None)
    return spec


def compat(deployment):
    access = [d for d in yaml.safe_load_all(ACCESS.read_text()) if d]
    valkey = [copy.deepcopy(d) for d in access if d["metadata"]["name"] == "penpot-valkey" and d["kind"] in ("Deployment", "Service")]
    if len(valkey) != 2:
        raise Refused(f"{ACCESS}: the Valkey Deployment and Service are missing")
    for item in valkey:
        item["metadata"]["namespace"] = COMPAT_NAMESPACE
    spec = pod_template(deployment)
    (container,) = spec["containers"]
    set_env(container, "PENPOT_OBJECTS_STORAGE_BACKEND", "fs")
    set_env(container, "PENPOT_OBJECTS_STORAGE_FS_DIRECTORY", "/opt/data/assets")
    container["env"] = [e for e in env_list(container) if not e["name"].startswith("PENPOT_OBJECTS_STORAGE_S3_")
                        and secret_of(e) in COMPAT_SECRETS | {None}]
    container.pop("envFrom", None)
    container["readinessProbe"] = READYZ
    spec["volumes"] = [{"name": "app-data", "emptyDir": {}}] + [v for v in spec.get("volumes") or [] if v["name"] != "app-data"]
    spec["automountServiceAccountToken"] = False
    spec.pop("serviceAccountName", None)
    spec.pop("serviceAccount", None)
    labels = {"app.kubernetes.io/name": "penpot-compat-backend"}
    workload = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "penpot-compat-backend", "namespace": COMPAT_NAMESPACE, "labels": labels},
        "spec": {"replicas": 1, "strategy": {"type": "Recreate"}, "selector": {"matchLabels": labels},
                 "template": {"metadata": {"labels": labels}, "spec": spec}},
    }
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": COMPAT_NAMESPACE}}
    return [namespace, *valkey, workload]


def admin(deployment):
    spec = pod_template(deployment)
    (container,) = spec["containers"]
    add_flag(container, "enable-prepl-server")
    set_env(container, "PENPOT_PREPL_HOST", "localhost")
    container["readinessProbe"] = READYZ
    container.pop("startupProbe", None)
    container.pop("livenessProbe", None)
    spec["restartPolicy"] = "Never"
    namespace = deployment["metadata"].get("namespace") or "penpot"
    pod = {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": "penpot-admin-once", "namespace": namespace,
                     "labels": dict(ONEOFF_LABELS)},
        "spec": spec,
    }
    return [pod]


def main(argv):
    if len(argv) != 1 or argv[0] not in ("compat", "admin"):
        print("usage: penpot-oneoff.py compat|admin < deployment", file=sys.stderr)
        return 2
    try:
        deployment = backend(sys.stdin.read())
        docs = compat(deployment) if argv[0] == "compat" else admin(deployment)
    except (Refused, yaml.YAMLError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"penpot-oneoff: {error}", file=sys.stderr)
        return 1
    sys.stdout.write(yaml.safe_dump_all(docs, sort_keys=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
