#!/usr/bin/env python3
"""Offline: Penpot on k3s (#683), as services/penpot, services/argocd/apps/penpot.yaml and the Makefile declare it.

- pins: the chart (Argo CD and the Makefile agree), the five images by digest, all of one release;
- values: the specification of #682 ("Chosen architecture") and the defaults of decision #695 (registration closed,
  OIDC with Authentik, password sign-in for the local administrator, admin console off, no SMTP, MCP on), the shared
  PostgreSQL over TLS, Garage, no PVC, no Ingress, no credential (every one from a Secret), requests and limits;
- access.yaml: the namespace, the LAN-only route to the frontend, the Valkey (NetBox's pin, nothing persisted, a
  password), the network policies;
- the Secrets: each name and key the values and manifests refer to is written by make penpot-secrets, from the
  environment only (a stand-in kubectl logs every command line: no value on one); the approval guards of every
  mutating target; penpot-compat and penpot-admin build their workloads with scripts/penpot-oneoff.py;
- scripts/penpot-oneoff.py on a backend Deployment: the compatibility namespace and the administrator's pod;
- the rendering (the operator's condition, #695): the committed tests/fixtures/penpot/rendered.yaml is from the
  current values and chart pin and holds five Deployments, the MCP locations, no PVC and no credential; where helm
  and the chart download are available the live rendering must equal it (`make penpot-render` writes it again).
No cluster, no network beyond the chart download (and only where helm is installed).
"""
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests"))
from chart_render import ChartUnavailable, template  # noqa: E402

sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - the processes a test starts end with it (TASK-122)
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)

DIR = ROOT / "services/penpot"
APP = ROOT / "services/argocd/apps/penpot.yaml"
FIXTURE = ROOT / "tests/fixtures/penpot/rendered.yaml"
ONEOFF = ROOT / "scripts/penpot-oneoff.py"
COMPONENTS = {"backend": "backend", "frontend": "frontend", "exporter": "exporter", "mcp": "mcp", "adminConsole": "admin-console"}
VERSION = "2.20.0"
FLAGS = {"disable-registration", "enable-login-with-password", "enable-login-with-oidc", "enable-oidc-registration",
         "disable-email-verification", "enable-mcp", "disable-admin-console"}
SECRET_ENV = re.compile(r"PASSWORD|SECRET|_KEY$|_KEY_ID$|ACCESS_KEY|DATABASE_URI|REDIS_URI")
SYNTHETIC = {"PENPOT_SECRET_KEY": "k" * 64, "PENPOT_VALKEY_PASSWORD": "v" * 40, "PG_APP_PENPOT_PASSWORD": "p" * 40,
             "PENPOT_ASSETS_ACCESS_KEY_ID": "GKsyntheticaccesskey", "PENPOT_ASSETS_SECRET_ACCESS_KEY": "s" * 64,
             "SSO_PENPOT_CLIENT_SECRET": "o" * 48, "PENPOT_ASSETS_READ_ACCESS_KEY_ID": "GKsyntheticreadkey",
             "PENPOT_ASSETS_READ_SECRET_ACCESS_KEY": "r" * 64}


def load_all(path):
    return [d for d in yaml.safe_load_all(Path(path).read_text()) if d]


def make_var(name):
    match = re.search(rf"^{name} [:?]?= ?(.*)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def recipe(target):
    text = (ROOT / "Makefile").read_text()
    match = re.search(rf"^{re.escape(target)}:.*\n((?:\t.*\n)+)", text, re.M)
    assert match, target
    return match.group(1)


def values():
    return yaml.safe_load((DIR / "values.yaml").read_text())


def application():
    (app,) = load_all(APP)
    return app


def pins():
    app = application()
    chart, ref, manifests = app["spec"]["sources"]
    assert (chart["repoURL"], chart["chart"], chart["targetRevision"]) == (make_var("PENPOT_REPO"), "penpot", make_var("PENPOT_CHART_VERSION"))
    assert chart["targetRevision"] == "1.17.0", "the chart #682 assessed (appVersion 2.20.0)"
    assert chart["helm"] == {"releaseName": "penpot", "valueFiles": ["$values/services/penpot/values.yaml"]} and ref["ref"] == "values"
    assert manifests["path"] == "services/penpot" and manifests["directory"] == {"include": "{access.yaml,assets-backup.yaml}"}, \
        "access.yaml and the assets copy (#685); never restore-copy.yaml"
    assert app["spec"]["destination"]["namespace"] == "penpot"
    assert app["spec"]["syncPolicy"]["automated"] == {"prune": False, "selfHeal": True}
    data = values()
    for key, image in COMPONENTS.items():
        pinned = data[key]["image"]
        assert pinned["repository"] == f"docker.io/penpotapp/{image}", key
        assert re.fullmatch(rf"{re.escape(VERSION)}@sha256:[0-9a-f]{{64}}", pinned["tag"]), f"{key}: one release, pinned by digest"
    digests = [data[key]["image"]["tag"] for key in COMPONENTS]
    assert len(set(digests)) == len(digests), "a digest of each image, not one copied"
    # The Renovate group keeps the five together; the Makefile pin carries the Renovate annotation.
    rules = json.loads((ROOT / "renovate.json").read_text())["packageRules"]
    assert any(r.get("groupName") == "Penpot images" and r.get("matchFileNames") == ["services/penpot/values.yaml"] for r in rules)
    assert "# renovate: datasource=helm depName=penpot registryUrl=https://helm.penpot.app\nPENPOT_CHART_VERSION :=" in (ROOT / "Makefile").read_text()
    return data


def configuration(data):
    config = data["config"]
    assert config["publicUri"] == "https://penpot.doku-lab.net"
    assert set(config["flags"].split()) == FLAGS and len(config["flags"].split()) == len(FLAGS), config["flags"]
    assert config["telemetryEnabled"] is False and config["cspMode"] == "report-only"
    assert config["existingSecret"] == "penpot-secrets" and config["secretKeys"] == {"apiSecretKey": "secret-key"}
    assert "apiSecretKey" not in config, "the chart's default key is public: never a value here"
    pg = config["postgresql"]
    assert pg == {"existingSecret": "penpot-database", "secretKeys": {"postgresqlUriKey": "uri", "usernameKey": "username", "passwordKey": "password"}}
    assert config["redis"] == {"existingSecret": "penpot-valkey", "secretKeys": {"redisUriKey": "uri"}}
    store = config["objectsStorage"]
    assert store["storageBackend"] == "s3" and store["s3"]["region"] == "garage" and store["s3"]["bucket"] == "penpot-assets"
    assert store["s3"]["endpointURI"] == "https://s3.doku-lab.net" and store["s3"]["existingSecret"] == "penpot-s3"
    assert not {"accessKeyID", "secretAccessKey"} & set(store["s3"]), "the key pair comes from the Secret only"
    assert config["fileDataBackend"] == "db", "legacy-db is a read-only alias in 2.20.0"
    assert config["smtp"] == {"enabled": False}, "no SMTP relay exists (decision #695)"
    assert "extraEnvs" not in config, "config.extraEnvs reaches every component: each setting goes to its own component"
    assert data["persistence"] == {"assets": {"enabled": False}} and data["ingress"] == {"enabled": False} and data["gateway"] == {"enabled": False}
    backend_env = {e["name"]: e["value"] for e in data["backend"]["extraEnvs"]}
    assert backend_env == {"JVM_OPTS": "-Xms512m -Xmx1792m", "PENPOT_DATABASE_MAX_POOL_SIZE": "10",
                           "PENPOT_SSRF_ALLOWED_HOSTS": "auth.doku-lab.net"}, \
        "an explicit heap (#754); a small pool on the shared cluster; Authentik's site-local address allowed for OIDC (#682)"
    heap = int(re.search(r"-Xmx(\d+)m", backend_env["JVM_OPTS"]).group(1))
    limit = data["backend"]["resources"]["limits"]["memory"]
    assert limit.endswith("Gi") and heap + 768 <= int(limit[:-2]) * 1024, \
        "the backend's limit leaves 768 MiB above the heap for the JVM's other memory (#754: 0.7 GiB observed)"
    assert {e["name"]: e["value"] for e in data["mcp"]["extraEnvs"]} == {"PENPOT_MCP_AUTH_URI": "https://penpot.doku-lab.net/api/mcp/oauth"}
    assert data["adminConsole"]["replicaCount"] == 0, "admin console off (#695): no pod, no database connection"
    for key in COMPONENTS:
        resources = data[key]["resources"]
        assert resources["requests"]["memory"] and resources["limits"]["memory"] and resources["requests"]["cpu"], key
        assert data[key].get("replicaCount", 1) <= 1, f"{key}: one replica (operator's rule)"
    # Nothing in the values looks like a credential.
    def literals(node, path=()):
        """(path, value) of every scalar outside a secretKeys map (those hold key names of a Secret, not values)."""
        if isinstance(node, dict):
            for key, value in node.items():
                if key != "secretKeys":
                    yield from literals(value, path + (key,))
        elif isinstance(node, list):
            for item in node:
                yield from literals(item, path)
        else:
            yield path, node
    credential = re.compile(r"(?i)password|secret(?!Keys)|accesskey|clientsecret|token")
    found = [p for p, v in literals(data) if p and credential.search(p[-1]) and p[-1] != "existingSecret" and v not in (None, "")]
    assert not found, f"a credential in values.yaml: {found}"
    requests = {key: data[key]["resources"]["requests"]["memory"] for key in COMPONENTS if data[key].get("replicaCount", 1)}
    return requests


def access():
    docs = load_all(DIR / "access.yaml")
    by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
    assert ("Namespace", "penpot") in by and all(d["metadata"].get("namespace", "penpot") == "penpot" for d in docs)
    lan = by[("Middleware", "admin-lan")]["spec"]["ipAllowList"]["sourceRange"]
    assert lan == ["192.168.0.0/24", "10.42.0.0/16"], "the administration LAN and the cluster's pods: not public"
    (route,) = by[("IngressRoute", "penpot")]["spec"]["routes"]
    assert route["match"] == "Host(`penpot.doku-lab.net`)" and route["middlewares"] == [{"name": "admin-lan"}]
    assert route["services"] == [{"name": "penpot", "port": 8080}], "the frontend's Service (chart 1.17.0: the release name)"
    assert by[("IngressRoute", "penpot")]["spec"]["entryPoints"] == ["websecure"] and by[("IngressRoute", "penpot")]["spec"]["tls"] == {}
    # The Valkey: NetBox's pin, nothing persisted, a password from the Secret.
    valkey = by[("Deployment", "penpot-valkey")]["spec"]["template"]["spec"]
    (container,) = valkey["containers"]
    netbox = [d for d in load_all(ROOT / "services/netbox/access.yaml") if d["kind"] == "Deployment"][0]
    assert container["image"] == netbox["spec"]["template"]["spec"]["containers"][0]["image"], "one Valkey pin in the cluster"
    args = container["args"]
    assert args[args.index("--save") + 1] == "" and args[args.index("--appendonly") + 1] == "no" and "noeviction" in args
    assert args[args.index("--requirepass") + 1] == "$(VALKEY_PASSWORD)"
    assert container["env"] == [{"name": "VALKEY_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "penpot-valkey", "key": "password"}}}]
    assert valkey["automountServiceAccountToken"] is False and container["securityContext"]["readOnlyRootFilesystem"] is True
    assert all("emptyDir" in v for v in valkey["volumes"]), "no persistent volume"
    # Network policies: everything denied but what is admitted below.
    assert by[("NetworkPolicy", "default-deny-ingress")]["spec"] == {"podSelector": {}, "policyTypes": ["Ingress"]}
    clients = by[("NetworkPolicy", "clients-to-valkey")]["spec"]
    (rule,) = clients["ingress"]
    release, oneoff_pod = rule["from"]
    expressions = {e["key"]: e["values"] for e in release["podSelector"]["matchExpressions"]}
    assert expressions == {"app.kubernetes.io/instance": ["penpot"], "app.kubernetes.io/name": ["penpot-backend", "penpot-exporter", "penpot-mcp"]}
    assert oneoff_pod == {"podSelector": {"matchLabels": {"app.kubernetes.io/instance": "penpot-oneoff", "app.kubernetes.io/name": "penpot-admin"}}}, \
        "the administrator's one-off pod, outside the release (scripts/penpot-oneoff.py)"
    assert rule["ports"] == [{"protocol": "TCP", "port": 6379}]
    internal = by[("NetworkPolicy", "release-internal")]["spec"]
    assert internal["podSelector"] == {"matchLabels": {"app.kubernetes.io/instance": "penpot"}} == internal["ingress"][0]["from"][0]["podSelector"]
    traefik = by[("NetworkPolicy", "traefik-to-frontend")]["spec"]
    assert traefik["podSelector"]["matchLabels"]["app.kubernetes.io/name"] == "penpot-frontend" and traefik["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 8080}]
    metrics = by[("NetworkPolicy", "alloy-to-backend-metrics")]["spec"]
    assert metrics["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 6060}]
    assert not [d for d in docs if d["kind"] == "Secret"], "no Secret in Git"
    return container["resources"]["requests"]["memory"]


FAKE_KUBECTL = r'''
"""Stand-in for kubectl: `create ... --dry-run=client -o yaml` prints the object, `apply -f -` records it; every
command line is logged so the test can prove no value is on one."""
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_KUBECTL_ARGV"], "a") as out:
    out.write(json.dumps(args) + "\n")
if "get" in args and "appproject" in args:
    path = [a for a in args if a.startswith("jsonpath=")][0]
    print(os.environ["FAKE_PROJECT_REPOS" if "sourceRepos" in path else "FAKE_PROJECT_NAMESPACES"], end="")
elif "wait" in args:
    pass
elif "apply" in args:
    with open(os.environ["FAKE_KUBECTL_LOG"], "a") as out:
        out.write(json.dumps({"args": args, "stdin": sys.stdin.read() if args[-1] == "-" else ""}) + "\n")
elif args[args.index("create") + 1] == "namespace":
    print("apiVersion: v1\nkind: Namespace\nmetadata:\n  name: " + args[args.index("namespace") + 1])
else:
    name = args[args.index("generic") + 1]
    namespace = args[args.index("-n") + 1]
    env_files = [a.split("=", 1)[1] for a in args if a.startswith("--from-env-file=")]
    assert len(env_files) == 1 and not [a for a in args if a.startswith("--from-literal")], args
    data = dict(line.split("=", 1) for line in open(env_files[0]).read().splitlines() if line)
    print(json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": name, "namespace": namespace}, "stringData": data}))
'''


def referenced_secrets(data):
    """Secret name -> the keys the values and access.yaml read from it."""
    config = data["config"]
    wanted = {config["existingSecret"]: set(config["secretKeys"].values()),
              config["postgresql"]["existingSecret"]: set(config["postgresql"]["secretKeys"].values()),
              config["redis"]["existingSecret"]: set(config["redis"]["secretKeys"].values()),
              config["objectsStorage"]["s3"]["existingSecret"]: set(config["objectsStorage"]["s3"]["secretKeys"].values()),
              config["providers"]["existingSecret"]: set(config["providers"]["secretKeys"].values())}
    for doc in load_all(DIR / "access.yaml") + load_all(DIR / "assets-backup.yaml"):
        spec = doc.get("spec", {})
        pod = (spec.get("jobTemplate", {}).get("spec", {}) if doc.get("kind") == "CronJob" else spec).get("template", {}).get("spec", {})
        for container in (pod.get("containers") or []):
            for env in container.get("env") or []:
                ref = env.get("valueFrom", {}).get("secretKeyRef")
                if ref:
                    wanted.setdefault(ref["name"], set()).add(ref["key"])
    return wanted


def make_targets(data):
    """Each mutating target behind its approval; penpot-secrets and penpot-deploy against a stand-in kubectl."""
    for target, variable in (("penpot-secrets-init", "PENPOT_SECRETS_INIT_APPROVED"), ("penpot-secrets", "PENPOT_SECRETS_APPROVED"),
                             ("penpot-compat", "PENPOT_COMPAT_APPROVED"), ("penpot-compat-drop", "PENPOT_COMPAT_APPROVED"),
                             ("penpot-deploy", "PENPOT_DEPLOY_APPROVED"),
                             ("penpot-admin", "PENPOT_ADMIN_APPROVED"),
                             ("penpot-persistence-check", "PENPOT_PERSISTENCE_APPROVED"),
                             ("penpot-persistence-cleanup", "PENPOT_PERSISTENCE_APPROVED")):
        assert recipe(target).lstrip().startswith(f'@test "$({variable})" = yes ||'), f"{target}: the approval comes first"
    assert recipe("penpot-render").strip() == "$(VENV)/bin/python tests/penpot.py --write-fixture", "only helm template: no cluster"
    assert recipe("penpot-check").strip().splitlines() == ["$(VENV)/bin/python tests/penpot.py",
                                                           "\t$(VENV)/bin/python tests/penpot-persistence.py"], "offline only (#758: its check)"
    inputs = re.search(r"^PENPOT_SECRET_INPUTS := ((?:.*\\\n)*.*)$", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert set(inputs.replace("\\", " ").split()) == set(SYNTHETIC), inputs
    init = recipe("penpot-secrets-init")
    assert "/postgresql PG_APP_PENPOT_PASSWORD" in init and "--mixed /penpot PENPOT_ADMIN_PASSWORD" in init
    assert "--hex-chars 128 /penpot PENPOT_SECRET_KEY\n" in init, "512 bits, as the investigation specifies (#683 review)"
    compat = recipe("penpot-compat")
    assert "--show-only templates/backend-deployment.yml | $(PENPOT_ONEOFF) compat" in compat
    # Disposable resources only (the operator's condition, #695): the database penpot_compat, created and dropped here.
    assert compat.index("trap cleanup EXIT") < compat.index("database create;"), "the cleanup is armed before anything is created"
    cleanup = compat[compat.index("cleanup() {"):compat.index("rm -f \"$$manifests\"; exit $$rc; }")]
    assert cleanup.index("logs deployment/penpot-compat-backend") < cleanup.index("delete namespace penpot-compat") < cleanup.index("database drop"), \
        "log saved, then the namespace (no restart loop on the shared cluster), then the database and role, pass or fail"
    assert '.local/penpot-compat/backend-' in compat
    assert "timed out" in cleanup and cleanup.count("rc=1;") == 2, "a namespace that stays and a failed drop each fail the target"
    assert 'out="$$(database drop 2>&1)"' in cleanup and 'printf \'%s\\n\' "$$out" >&2' in cleanup, "a failed drop shows Ansible's output"
    assert "5432/penpot?" not in compat and "username=penpot\\n" not in compat and "5432/$(PENPOT_COMPAT_DATABASE)?sslmode=require" in compat
    assert compat.count("create secret generic") == 3 and "penpot-s3" not in compat and "penpot-oidc" not in compat, \
        "secret key, database and Valkey only, throwaway values"
    assert "secrets.token_hex(32)" in compat and "PENPOT_SECRET_KEY" not in compat and "PG_APP_PENPOT_PASSWORD" not in compat, "nothing from the store"
    assert "REDISCLI_AUTH=" in compat and "-a " not in compat, "the Valkey password never in argv"
    assert recipe("penpot-compat").lstrip().splitlines()[1].strip().startswith('@test "$(PENPOT_COMPAT_DATABASE)" = penpot_compat ||')
    assert recipe("penpot-compat-drop").rstrip().endswith("-e penpot_scratch_name=penpot_compat -e penpot_scratch_action=drop")
    admin = recipe("penpot-admin")
    assert "$(PENPOT_ONEOFF) admin" in admin and "< <(printf '%s\\n' \"$$PENPOT_ADMIN_PASSWORD\")" in admin, "the password on stdin"
    assert "-p " not in admin and "--password" not in admin, "never on a command line"
    assert "delete pod penpot-admin-once" in admin and "trap" in admin, "the one-off pod is removed, also on a failure"
    assert not [l for l in admin.splitlines() if "echo" in l and "PENPOT_ADMIN_EMAIL" in l and "Set PENPOT_ADMIN_EMAIL" not in l], \
        "the address is not printed: the output goes on the work package"
    assert '"$(PENPOT_ADMIN_EMAIL)" < <(printf' in admin and ') >/dev/null;' in admin, "manage.py's own output (it names the profile) discarded"
    assert "no Authentik account holds" in (ROOT / "Makefile").read_text().split("PENPOT_ADMIN_EMAIL ?=")[0][-600:], \
        "an OIDC sign-in is matched to a profile by its address (app.auth.oidc)"
    compat_database()
    restore_drill_dump()
    restore_script()
    restore_targets()

    wanted = referenced_secrets(data)
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/nonexistent")}
    with tempfile.TemporaryDirectory(prefix="penpot-test-") as tmp:
        kubectl = Path(tmp) / "kubectl"
        kubectl.write_text(f"#!{sys.executable}\n" + FAKE_KUBECTL)
        kubectl.chmod(kubectl.stat().st_mode | stat.S_IXUSR)
        log, argv = Path(tmp) / "applied.jsonl", Path(tmp) / "argv.jsonl"
        allowed = {"FAKE_PROJECT_REPOS": f"https://charts.example {make_var('PENPOT_REPO')}", "FAKE_PROJECT_NAMESPACES": "wiki penpot"}

        def run(extra, target="penpot-secrets"):
            for path in (log, argv):
                if path.exists():
                    path.unlink()
            env = {**base, **SYNTHETIC, "PATH": f"{tmp}:{base['PATH']}", "FAKE_KUBECTL_LOG": str(log), "FAKE_KUBECTL_ARGV": str(argv),
                   "PENPOT_SECRETS_APPROVED": "yes", **allowed, **extra}
            env = {k: v for k, v in env.items() if v is not None}
            result = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), target, "RUN_PREFLIGHT=echo preflight: ok, stubbed"],
                                capture_output=True, text=True, env=env, timeout=120)
            applied = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            lines = argv.read_text() if argv.exists() else ""
            return result, applied, lines

        for namespace in ("penpot",):
            result, applied, lines = run({})
            assert result.returncode == 0, result.stderr
            assert result.stdout.strip().splitlines()[-1] == f"secrets penpot-secrets penpot-database penpot-valkey penpot-s3 penpot-oidc penpot-assets-read applied in {namespace}"
            for value in SYNTHETIC.values():
                assert value not in lines and value not in result.stdout + result.stderr, "a value on a command line or in the output"
            secrets = {}
            for entry in applied:
                doc = yaml.safe_load(entry["stdin"])
                if doc["kind"] == "Secret":
                    assert doc["metadata"]["namespace"] == namespace
                    secrets[doc["metadata"]["name"]] = doc["stringData"]
            assert set(secrets) == set(wanted), f"written {sorted(secrets)}, referenced {sorted(wanted)}"
            for name, keys in wanted.items():
                assert set(secrets[name]) == keys, f"{name}: written {sorted(secrets[name])}, read {sorted(keys)}"
            assert secrets["penpot-database"]["uri"] == "postgresql://192.168.0.60:5432/penpot?sslmode=require", "hostssl only"
            assert secrets["penpot-database"]["username"] == "penpot" and secrets["penpot-database"]["password"] == SYNTHETIC["PG_APP_PENPOT_PASSWORD"]
            assert secrets["penpot-valkey"]["uri"] == f"redis://:{SYNTHETIC['PENPOT_VALKEY_PASSWORD']}@penpot-valkey:6379/0"
            assert secrets["penpot-oidc"] == {"client-id": "penpot", "client-secret": SYNTHETIC["SSO_PENPOT_CLIENT_SECRET"]}
            assert secrets["penpot-s3"] == {"access-key-id": SYNTHETIC["PENPOT_ASSETS_ACCESS_KEY_ID"], "secret-access-key": SYNTHETIC["PENPOT_ASSETS_SECRET_ACCESS_KEY"]}
            assert secrets["penpot-assets-read"] == {"access-key-id": SYNTHETIC["PENPOT_ASSETS_READ_ACCESS_KEY_ID"],
                                                     "secret-access-key": SYNTHETIC["PENPOT_ASSETS_READ_SECRET_ACCESS_KEY"]}, "the read-only key only"
        # Refusals before anything is written: no approval, a missing value, a value with a character the env file
        # would misread, another namespace.
        for extra, why in (({"PENPOT_SECRETS_APPROVED": None}, "Approve writing the Penpot Secrets"),
                           ({"SSO_PENPOT_CLIENT_SECRET": None}, "Set SSO_PENPOT_CLIENT_SECRET in the environment"),
                           ({"PENPOT_VALKEY_PASSWORD": "a\nb"}, "PENPOT_VALKEY_PASSWORD: letters, digits")):
            result, applied, _ = run(extra)
            assert result.returncode != 0 and why in result.stderr and not applied, (extra, result.stderr)
        # The deployment: refused while Argo CD's project does not allow the repository and the namespace.
        result, applied, _ = run({"PENPOT_DEPLOY_APPROVED": "yes", "FAKE_PROJECT_NAMESPACES": "wiki"}, "penpot-deploy")
        assert result.returncode != 0 and not applied and "make argocd-access ARGOCD_ACCESS_APPROVED=yes first" in result.stderr
        result, applied, lines = run({"PENPOT_DEPLOY_APPROVED": "yes"}, "penpot-deploy")
        assert result.returncode == 0, result.stderr
        assert [a["args"][-1] for a in applied][-1] == "services/argocd/apps/penpot.yaml" and len(applied) == 8, "namespace, six Secrets, the application"
        assert '"wait"' in lines and "application/penpot" in lines
        assert "preflight: ok, stubbed --values services/penpot/values.yaml --key backend.resources.requests.memory" in result.stdout
        # The compatibility check never on the database penpot: refused before any tool runs.
        for database in ("penpot", "penpot_other"):
            result, applied, lines = run({"PENPOT_COMPAT_APPROVED": "yes", "PENPOT_COMPAT_DATABASE": database}, "penpot-compat")
            assert result.returncode != 0 and not applied and not lines and "must be penpot_compat" in result.stderr, result.stderr


def compat_database():
    """ansible/playbooks/penpot-scratch-database.yml: penpot_compat or penpot_restore only, created as an application
    login, loaded (penpot_restore only) from a dump under .local/penpot-restore/ with every object owned by the scratch
    role, the dump removed from the primary pass or fail, dropped whole."""
    path = ROOT / "ansible/playbooks/penpot-scratch-database.yml"
    (play,) = yaml.safe_load(path.read_text())
    assert play["hosts"] == "postgresql" and play["vars"]["penpot_scratch_name"] == "", "no default name: the target names it"
    assert "../roles/patroni_postgresql/defaults/main.yml" in play["vars_files"], "the group the pg_hba rule names, from the role"
    tasks = {t["name"]: t for t in play["tasks"]}
    guard = tasks["Refuse an unknown action or another database"]["ansible.builtin.assert"]["that"]
    assert "penpot_scratch_name in ['penpot_compat', 'penpot_restore']" in guard
    assert "penpot_scratch_action in ['create', 'load', 'drop']" in guard
    assert "penpot_scratch_action != 'load' or penpot_scratch_name == 'penpot_restore'" in guard
    on_primary = [t for t in play["tasks"] if "community.postgresql" in " ".join(t)]
    assert on_primary and all("inventory_hostname == pgbackrest_leaders[0]" in t["when"] for t in on_primary), "the primary only"
    assert all(t.get("no_log") for t in on_primary if "password" in str(t)), "the password never logged"
    role = tasks["Create the role"]["community.postgresql.postgresql_user"]
    assert role["role_attr_flags"] == "LOGIN,NOSUPERUSER,NOCREATEDB,NOCREATEROLE,NOREPLICATION"
    assert tasks["Mark it as an application login"]["community.postgresql.postgresql_membership"]["groups"] == ["{{ postgresql_app_group }}"]
    drop = tasks["Drop the database, ending its connections"]["community.postgresql.postgresql_db"]
    assert drop["state"] == "absent" and drop["force"] is True and drop["name"] == "{{ penpot_scratch_name }}"
    assert tasks["Drop the role"]["community.postgresql.postgresql_user"]["state"] == "absent"
    where = tasks["Require the dump, the file to inventory and where the inventory goes, under .local/penpot-restore/"]
    assert where["delegate_to"] == "localhost" and where["when"] == "penpot_scratch_action == 'load'"
    assert any(r"\\.local/penpot-restore/[^/]+\\.dump$" in c for c in where["ansible.builtin.assert"]["that"])
    load = tasks["Load the dump and inventory the synthetic file"]
    assert load["when"] == "penpot_scratch_action == 'load' and inventory_hostname == pgbackrest_leaders[0]"
    steps = {t["name"]: t for t in load["block"]}
    restore = steps["Restore the dump into {{ penpot_scratch_name }}"]["ansible.builtin.command"]["argv"]
    assert {"--no-owner", "--no-privileges", "--role={{ penpot_scratch_name }}", "--exit-on-error",
            "--dbname={{ penpot_scratch_name }}"} <= set(restore), restore
    read = steps["Read the synthetic file, its images and their storage objects"]["ansible.builtin.command"]["argv"]
    assert "--dbname={{ penpot_scratch_name }}" in read and "ON_ERROR_STOP=1" in read
    sql = steps["Read the synthetic file, its images and their storage objects"]["ansible.builtin.command"]["stdin"]
    assert "-c" not in read, "psql does not replace a variable in -c: the query is read from standard input"
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE)\b", sql, re.I), "the inventory only reads"
    assert ":'name'" in sql and "name={{ penpot_scratch_file }}" in read, "the file's name as a psql variable, quoted by psql"
    assert [t["ansible.builtin.file"] for t in load["always"]] == [{"path": "{{ penpot_scratch_remote_dump }}", "state": "absent"}], \
        "the dump leaves the primary, pass or fail"
    assert play["vars"]["penpot_scratch_remote_dump"] == "{{ patroni_data_mount }}/{{ penpot_scratch_name }}.dump"
    text = path.read_text()
    assert "penpot\"" not in text and "name: penpot\n" not in text and "=penpot " not in text
    # No .. in the controller's paths (a dump or an inventory outside .local/penpot-restore/).
    dots = [c for c in where["ansible.builtin.assert"]["that"] if "is not search(" in c]
    assert dots and refuses_dots(dots[0]), dots
    # Room on the data disk (#685, review round 3): every member before the copy (the primary with the dump's copy too),
    # the primary again before pg_restore; the copy is removed by the block's always when the second check fails.
    order = [t["name"] for t in play["tasks"]]
    assert order.index("Require one primary, named alike by every member that answered, and reachable") \
        < order.index("Read the free space of the data disk on every member that answered") \
        < order.index("Require room for the load on every member's data disk") < order.index("Load the dump and inventory the synthetic file")
    # Round 4: one check over every member's figure (a member missing from it refuses), and the play stops for all
    # hosts at the first failure, so no replica short of space drops out while the primary loads.
    room_task = tasks["Require room for the load on every member's data disk"]
    room = " ".join(room_task["ansible.builtin.assert"]["that"])
    assert room_task["run_once"] is True and room_task["loop"] == "{{ groups['postgresql'] }}", "every member, in one check"
    assert "hostvars[item].penpot_scratch_free.stdout_lines is defined" in room, "a member that did not answer refuses the load"
    assert "penpot_scratch_space_factor" in room and "penpot_scratch_space_headroom" in room and "item == pgbackrest_leaders[0]" in room
    assert play["any_errors_fatal"] is True
    assert play["vars"]["penpot_scratch_space_factor"] >= 10 and play["vars"]["penpot_scratch_space_headroom"] >= 2 * 1024 ** 3
    assert "/var/lib/postgresql" not in path.read_text(), "the role's patroni_data_mount, never a copy of its value"
    df = tasks["Read the free space of the data disk on every member that answered"]["ansible.builtin.command"]["argv"]
    assert df == ["df", "-B1", "--output=avail", "{{ patroni_data_mount }}"]
    assert "when" in tasks["Read the free space of the data disk on every member that answered"]
    names = [s["name"] for s in load["block"]]
    assert names.index("Copy the dump to the primary, readable by postgres only") < names.index("Require room for the restored database before pg_restore") \
        < names.index("Restore the dump into {{ penpot_scratch_name }}")


def refuses_dots(condition):
    """The playbooks' `x is not search('<regex>')` against .. as a path element: Jinja's search is Python's re.search."""
    regex = re.search(r"is not search\('(.+)'\)", condition).group(1).replace("\\\\", "\\")
    bad = ["/r/.local/../etc/x.dump", "/r/.local/penpot-restore/../x.dump", "../x.dump"]
    good = ["/r/.local/penpot-restore/x.dump", "/r/.local/penpot-restore/a..b.dump"]
    return all(re.search(regex, b) for b in bad) and not any(re.search(regex, g) for g in good)


def restore_drill_dump():
    """ansible/playbooks/restore-drill-postgresql.yml: the optional dump of one restored database, fetched under .local/,
    removed from the VM with the rest of the drill."""
    plays = yaml.safe_load((ROOT / "ansible/playbooks/restore-drill-postgresql.yml").read_text())
    restore = plays[1]
    assert restore["vars"]["drill_dump_database"] == "" and restore["vars"]["drill_dump_dest"] == "", "off unless asked"
    pre = {t["name"]: t for t in restore["pre_tasks"]}
    that = pre["Require a dump's database name and a destination under .local/, or neither"]["ansible.builtin.assert"]["that"]
    assert any("\\.local/" in c for c in that) and any("[a-z_][a-z0-9_]{0,62}" in c for c in that)
    (dots,) = [c for c in that if "is not search(" in c]
    assert "drill_dump_dest" in dots and refuses_dots(dots), "a destination with .. is refused"
    (block,) = [t for t in restore["tasks"] if "block" in t]
    names = [t["name"] for t in block["block"]]
    assert names.index("Prove the restore") < names.index("Require the database to dump among the restored ones") \
        < names.index("Dump {{ drill_dump_database }} from the restored copy") < names.index("Fetch the dump to the controller"), \
        "dumped only after the proof passed"
    dump = block["block"][names.index("Dump {{ drill_dump_database }} from the restored copy")]["ansible.builtin.command"]["argv"]
    assert "{{ drill_socket }}" in dump and "5433" in dump and "--format=custom" in dump, "from the restored copy on the VM"
    removal = [t for t in block["always"] if t["name"] == "Remove the restored data, the key and the passphrase from the VM"][0]
    assert "{{ drill_dump_file }}" in removal["loop"], "the dump leaves the VM, pass or fail"


def restore_module():
    spec = importlib.util.spec_from_file_location("penpot_restore", ROOT / "scripts/penpot-restore.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeAdmin:
    """Garage's admin API as far as the restore exercise uses it, recording every call."""

    def __init__(self, buckets=(), keys=()):
        self.buckets, self.keys, self.calls = [dict(b) for b in buckets], [dict(k) for k in keys], []

    def call(self, endpoint, query=None, body=None):
        self.calls.append((endpoint, query, body))
        if endpoint == "ListBuckets":
            return self.buckets
        if endpoint == "ListKeys":
            return self.keys
        if endpoint == "CreateKey":
            self.keys.append({"id": "GKrestore", "name": body["name"]})
            return {"accessKeyId": "GKrestore", "secretAccessKey": "z" * 64}
        if endpoint == "CreateBucket":
            self.buckets.append({"id": "b-restore", "globalAliases": [body["globalAlias"]]})
            return {"id": "b-restore"}
        if endpoint == "GetKeyInfo":
            return {"accessKeyId": query["id"], "secretAccessKey": "z" * 64}
        return {}


def restore_script():
    """scripts/penpot-restore.py: every refusal path of the restore exercise, the manifests, the bucket's lifecycle."""
    module = restore_module()
    # The names: the live ones refused one by one, anything but the restore names refused, the restore names accepted.
    good = ("penpot_restore", "penpot-restore", "penpot-restore")
    for position, live in ((0, "penpot"), (1, "penpot"), (2, "penpot-assets")):
        names = list(good)
        names[position] = live
        result = reaper.run([sys.executable, str(ROOT / "scripts/penpot-restore.py"), "guard", *names], capture_output=True, text=True)
        assert result.returncode == 1 and "is the live one" in result.stderr, (names, result.stderr)
    for position, other in ((0, "penpot_compat"), (1, "penpot-compat"), (2, "penpot-assets-copy")):
        names = list(good)
        names[position] = other
        try:
            module.guard(*names)
        except module.Refused as error:
            assert "must be" in str(error)
        else:
            raise AssertionError(f"accepted {names}")
    module.guard(*good)
    # The manifests: the namespace only, the restore bucket, the port-forward's address, no OIDC, no MCP, no token.
    for uri in ("https://penpot.doku-lab.net", "http://penpot.example:9001", "http://localhost"):
        try:
            module.manifests(uri)
        except module.Refused:
            pass
        else:
            raise AssertionError(f"accepted the public address {uri}")
    docs = module.manifests("http://localhost:9001")
    kinds = [(d["kind"], d["metadata"]["name"]) for d in docs]
    assert kinds == [("Namespace", "penpot-restore"), ("NetworkPolicy", "default-deny-ingress"), ("NetworkPolicy", "namespace-internal"),
                     ("Deployment", "penpot-valkey"), ("Service", "penpot-valkey"), ("Deployment", "penpot-backend"),
                     ("Service", "penpot-backend"), ("Deployment", "penpot-frontend"), ("Service", "penpot-frontend"),
                     ("Service", "penpot-exporter")], kinds
    assert all(d["metadata"].get("namespace", "penpot-restore") == "penpot-restore" for d in docs)
    assert "selector" not in docs[-1]["spec"], "the exporter is a name the frontend resolves, nothing answers behind it"
    for doc in docs:
        if doc["kind"] != "Deployment":
            continue
        pod = doc["spec"]["template"]["spec"]
        (container,) = pod["containers"]
        env = {e["name"]: e for e in container.get("env") or []}
        if doc["metadata"]["name"] != "penpot-valkey":
            assert pod["automountServiceAccountToken"] is False and "serviceAccountName" not in pod
            assert env["PENPOT_PUBLIC_URI"]["value"] == "http://localhost:9001"
            flags = set(env["PENPOT_FLAGS"]["value"].split())
            assert "enable-login-with-password" in flags and not flags & {"enable-login-with-oidc", "enable-oidc-registration", "enable-mcp"}
            assert not [n for n in env if n.startswith(("PENPOT_OIDC_", "PENPOT_MCP_")) or n == "PENPOT_ADMIN_CONSOLE_URI"]
        for item in env.values():
            ref = item.get("valueFrom", {}).get("secretKeyRef")
            assert not ref or ref["name"] in {"penpot-secrets", "penpot-database", "penpot-valkey", "penpot-s3"}, ref
            assert "penpot.doku-lab.net" not in str(item.get("value", "")) and ".penpot.svc" not in str(item.get("value", ""))
        if doc["metadata"]["name"] == "penpot-backend":
            assert env["PENPOT_OBJECTS_STORAGE_S3_BUCKET"]["value"] == "penpot-restore"
            assert env["PENPOT_SECRET_KEY"]["valueFrom"]["secretKeyRef"]["name"] == "penpot-secrets", "the live key, from the store"
            assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    # The last line of defence: a document that points at a live resource is refused.
    for mutate, why in ((lambda d: d[5]["metadata"].__setitem__("namespace", "penpot"), "namespace penpot"),
                        (lambda d: d[5]["spec"]["template"]["spec"]["containers"][0]["env"].append(
                            {"name": "X", "valueFrom": {"secretKeyRef": {"name": "penpot-oidc", "key": "client-secret"}}}), "Secret penpot-oidc"),
                        (lambda d: module.set_env(d[5]["spec"]["template"]["spec"]["containers"][0], "PENPOT_OBJECTS_STORAGE_S3_BUCKET", "penpot-assets"), "bucket"),
                        (lambda d: module.set_env(d[7]["spec"]["template"]["spec"]["containers"][0], "PENPOT_BACKEND_URI", "http://penpot-backend.penpot.svc:6060"), "live")):
        copy_ = module.manifests("http://localhost:9001")
        mutate(copy_)
        try:
            module.verify(copy_)
        except module.Refused as error:
            assert why.split()[-1] in str(error) or "live" in str(error), (why, error)
        else:
            raise AssertionError(f"verify accepted {why}")
    # The bucket: created only under .local/penpot-restore/, never over a leftover, read and write, a 1 GiB quota.
    local = Path(tempfile.mkdtemp(prefix="penpot-restore-")) / ".local/penpot-restore"
    local.mkdir(parents=True)
    quota = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())["buckets"]["penpot-assets"]["quota"]["max_size"]
    for path in ("/tmp/key.env", str(local / "key.txt"), str(local.parent / "key.env")):
        try:
            module.bucket_create(path)
        except module.Refused as error:
            assert ".local/penpot-restore/" in str(error)
        else:
            raise AssertionError(path)
    live = {"id": "b-live", "globalAliases": ["penpot-assets"]}
    config = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    for leftover in ({"buckets": [live, {"id": "b-old", "globalAliases": ["penpot-restore"]}]}, {"keys": [{"id": "GKold", "name": "penpot-restore"}]}):
        fake = FakeAdmin(**leftover)
        module.admin = lambda fake=fake: (None, fake, config)
        try:
            module.bucket_create(str(local / "key.env"))
        except module.Refused as error:
            assert "make penpot-restore-cleanup first" in str(error)
        else:
            raise AssertionError(leftover)
        assert not [c for c in fake.calls if c[0].startswith(("Create", "Allow", "Update", "Delete"))], "nothing written"
    fake = FakeAdmin(buckets=[live])
    module.admin = lambda: (None, fake, config)
    module.bucket_create(str(local / "key.env"))
    assert stat.S_IMODE((local / "key.env").stat().st_mode) == 0o600 and "secret-access-key=" + "z" * 64 in (local / "key.env").read_text()
    allow = [c for c in fake.calls if c[0] == "AllowBucketKey"][0][2]
    assert allow == {"bucketId": "b-restore", "accessKeyId": "GKrestore", "permissions": {"read": True, "write": True}}, "never owner"
    assert [c for c in fake.calls if c[0] == "UpdateBucket"][0][2]["quotas"] == {"maxSize": 1024 ** 3, "maxObjects": None}, \
        "1 GiB: the two-thirds bound of Garage's capacity holds while the throwaway bucket exists"
    assert quota > 1024 ** 3, "smaller than the live bucket's quota"
    assert not [c for c in fake.calls if c[0] in ("CreateBucket", "AllowBucketKey") and "b-live" in json.dumps(c)]
    # The deletion: refused for a bucket that also answers to the live name; otherwise emptied, removed, keys removed.
    fake = FakeAdmin(buckets=[{"id": "b-live", "globalAliases": ["penpot-assets", "penpot-restore"]}], keys=[{"id": "GKrestore", "name": "penpot-restore"}])
    module.admin = lambda: (None, fake, config)
    try:
        module.bucket_delete()
    except module.Refused as error:
        assert "left alone" in str(error)
    else:
        raise AssertionError("deleted a bucket that answers to penpot-assets")
    assert not [c for c in fake.calls if c[0].startswith("Delete")]
    deleted = []

    class FakeS3:
        def __init__(self, *args):
            pass

        def request(self, method, bucket, query=None):
            assert bucket == "penpot-restore"
            return 200, {}, b"<ListBucketResult><Contents><Key>a/1</Key></Contents><Contents><Key>b/2</Key></Contents></ListBucketResult>"

        def delete(self, bucket, key):
            assert bucket == "penpot-restore"
            deleted.append(key)

    real_module = module.module
    module.module = lambda name, path: type("selftest", (), {"S3": FakeS3, "DEFAULT_URL": "https://s3.example", "DEFAULT_REGION": "garage"}) \
        if name == "garage_selftest" else real_module(name, path)
    fake = FakeAdmin(buckets=[live, {"id": "b-restore", "globalAliases": ["penpot-restore"]}],
                     keys=[{"id": "GKrestore", "name": "penpot-restore"}, {"id": "GKlive", "name": "penpot-assets"}])
    module.admin = lambda: (None, fake, config)
    module.bucket_delete()
    assert deleted == ["a/1", "b/2"]
    removals = [(c[0], c[1]) for c in fake.calls if c[0].startswith("Delete")]
    assert removals == [("DeleteBucket", {"id": "b-restore"}), ("DeleteKey", {"id": "GKrestore"})], removals
    fake = FakeAdmin(buckets=[live])
    module.admin = lambda: (None, fake, config)
    module.bucket_delete()
    assert not [c for c in fake.calls if c[0].startswith("Delete")], "nothing left: nothing removed"
    # The check: against the port-forward only, with the test identity.
    for url, env in (("https://penpot.doku-lab.net", {"PENPOT_RESTORE_TEST_EMAIL": "t@example", "PENPOT_RESTORE_TEST_PASSWORD": "x"}),
                     ("http://localhost:9001", {})):
        result = reaper.run([sys.executable, str(ROOT / "scripts/penpot-restore.py"), "check", url, "/nonexistent", "/nonexistent"],
                            capture_output=True, text=True, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env})
        assert result.returncode == 1 and ("port-forward" in result.stderr or "PENPOT_RESTORE_TEST_EMAIL" in result.stderr), result.stderr


def restore_targets():
    """make penpot-restore-exercise and penpot-restore-cleanup, read from the Makefile (they reach the cluster, Garage
    and the members, so the offline test reads their recipes): every refusal before anything runs, the cleanup armed
    before anything is created and removing everything in order, pass or fail; values never on a command line."""
    module = restore_module()
    for name, value in (("PENPOT_RESTORE_DATABASE", "penpot_restore"), ("PENPOT_RESTORE_NAMESPACE", "penpot-restore"),
                        ("PENPOT_RESTORE_BUCKET", "penpot-restore"), ("PENPOT_RESTORE_ASSETS_FROM", "copy")):
        assert make_var(name) == value, name
    module.guard(make_var("PENPOT_RESTORE_DATABASE"), make_var("PENPOT_RESTORE_NAMESPACE"), make_var("PENPOT_RESTORE_BUCKET"))
    inputs = re.search(r"^PENPOT_RESTORE_INPUTS := ((?:.*\\\n)*.*)$", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert set(inputs.replace("\\", " ").split()) == {"PENPOT_SECRET_KEY", "PENPOT_ASSETS_READ_ACCESS_KEY_ID", "PENPOT_ASSETS_READ_SECRET_ACCESS_KEY",
                                                      "GARAGE_ADMIN_TOKEN", "PENPOT_RESTORE_TEST_EMAIL", "PENPOT_RESTORE_TEST_PASSWORD",
                                                      "$(POSTGRESQL_DRILL_SECRETS)"}, inputs
    exercise = recipe("penpot-restore-exercise")
    lines = [line.strip() for line in exercise.splitlines()]
    first_action = next(i for i, line in enumerate(lines) if "$(POSTGRESQL_INVENTORY)" in line)
    refusals = [
        '@test "$(PENPOT_RESTORE_APPROVED)" = yes ||',
        '@$(PENPOT_RESTORE) guard "$(PENPOT_RESTORE_DATABASE)" "$(PENPOT_RESTORE_NAMESPACE)" "$(PENPOT_RESTORE_BUCKET)"',
        '@case "$(PENPOT_RESTORE_ASSETS_FROM)" in bucket|copy) ;;',
        '@case "$(PENPOT_RESTORE_ASSETS_POINT)" in "") ;;',
        '@case "$(DISPOSABLE_NAME)" in lab-disp-0[1-4]) ;;',
        '@case "$(PENPOT_RESTORE_PORT)" in',
        "@test -f .local/penpot-restore/expect.json ||",
        "@for v in $(PENPOT_RESTORE_INPUTS); do test -n",
        "@safe='^[A-Za-z0-9._~-]+$$'; for v in PENPOT_SECRET_KEY PENPOT_ASSETS_READ_ACCESS_KEY_ID PENPOT_ASSETS_READ_SECRET_ACCESS_KEY;",
        # Review round 4: a volume left by an earlier run keeps its old claim's uid (the new claim would wait 1800 s).
        '@pv="$$(kubectl --context doku-lab get persistentvolume penpot-restore-copy --ignore-not-found -o name)" ||',
    ]
    at = [next(i for i, line in enumerate(lines) if line.startswith(r)) for r in refusals]
    assert at == sorted(at) and at[0] == 0 and at[-1] < first_action, "the approval first, then every refusal, all before any action"
    body = exercise[exercise.index("$(POSTGRESQL_INVENTORY)"):]
    armed = body.index("trap cleanup EXIT")
    for step in ("postgresql-restore-drill", "database create;", "bucket-create", "create namespace", "copy-job", "manifests"):
        assert armed < body.index(step), f"the cleanup is armed before {step}"
    cleanup = body[body.index("cleanup() {"):armed]
    order = ["kill \"$$pf\"", "logs \"$$w\"", "delete namespace \"$$ns\"", "delete persistentvolume penpot-restore-copy",
             "$(PENPOT_RESTORE) bucket-delete", "database drop",
             'rm -f "$$dump" "$$facts" "$$vars" "$$keyfile"', "exit $$rc"]
    assert [cleanup.index(o) for o in order] == sorted(cleanup.index(o) for o in order), \
        "port-forward stopped, logs saved, then the namespace, the copy's volume, the bucket, the database, the local files"
    assert cleanup.count("rc=1;") == 4, "a namespace or a volume that stays, a bucket or a database left each fail the target"
    assert "make penpot-restore-cleanup PENPOT_RESTORE_APPROVED=yes" in cleanup
    # The database is read from the backup only, its dump goes under .local/, and the throwaway database is written.
    assert "POSTGRESQL_RESTORE_DUMP_DATABASE=penpot POSTGRESQL_RESTORE_DUMP_DEST=\"$$dump\"" in body
    assert 'dir="$(CURDIR)/.local/penpot-restore"' in body and 'dump="$$dir/penpot-$$run.dump"' in body
    assert "-e penpot_scratch_name=$(PENPOT_RESTORE_DATABASE)" in body and "database load -e \"@$$vars\"" in body
    assert "5432/$(PENPOT_RESTORE_DATABASE)?sslmode=require\\nusername=$(PENPOT_RESTORE_DATABASE)" in body
    assert "5432/penpot?" not in body and "username=penpot\\n" not in body and "-n penpot " not in body
    # The Secrets: the live secret key and the read-only key from the environment, the rest throwaway; never a literal.
    assert body.count("create secret generic") == 5 and "--from-literal" not in body
    assert "penpot-s3 --dry-run=client -o yaml --from-env-file=\"$$keyfile\"" in body, "the throwaway key from bucket-create's file"
    assert "\"$$PENPOT_ASSETS_READ_ACCESS_KEY_ID\" \"$$PENPOT_ASSETS_READ_SECRET_ACCESS_KEY\"" in body and "penpot-restore-source" in body
    assert "secrets.token_hex(32)" in body and "PG_APP_PENPOT_PASSWORD" not in body and "PENPOT_ASSETS_ACCESS_KEY_ID" not in body, \
        "neither the live database's password nor the live bucket's write key"
    # The copy Job with the objects' types from the restored database (the inventory, after the load); refused, it stops
    # the exercise there with its reason.
    assert 'copy="$$($(PENPOT_RESTORE) copy-job $(PENPOT_RESTORE_ASSETS_FROM) "$$facts" $(PENPOT_RESTORE_ASSETS_POINT))" || {' in body
    assert body.index('database load -e "@$$vars"') < body.index("copy-job")
    assert "FAIL, the copy Job was refused" in body and \
        body.index("copy-job") < body.index('printf \'%s\\n\' "$$copy" | kubectl --context doku-lab apply -f -') < body.index("wait job/penpot-restore-copy")
    assert make_var("PENPOT_RESTORE_ASSETS_POINT") == "", "no recovery point by default: current/ only"
    assert '$(PENPOT_RESTORE) manifests "http://localhost:$(PENPOT_RESTORE_PORT)"' in body
    assert body.index("wait job/penpot-restore-copy") < body.index("manifests \"http") < body.index("port-forward") < body.index(") check "), \
        "assets copied, then Penpot, then the checks"
    assert 'check "http://localhost:$(PENPOT_RESTORE_PORT)" "$$facts" .local/penpot-restore/expect.json' in body
    assert body.count("mark \"") == 6 and "total $$(( $$(date +%s) - start )) s" in body, "every step timed, and the total"
    assert 'if [ "$(PENPOT_RESTORE_HOLD)" = yes ]' in body and "read -r _ < /dev/tty" in body
    # The way out: approval, the names, the token, then the four removals; nothing else.
    out = recipe("penpot-restore-cleanup")
    assert out.lstrip().startswith('@test "$(PENPOT_RESTORE_APPROVED)" = yes ||')
    assert out.index("guard") < out.index("GARAGE_ADMIN_TOKEN") < out.index("delete namespace") \
        < out.index("delete persistentvolume penpot-restore-copy --ignore-not-found") < out.index("bucket-delete") \
        < out.index("penpot_scratch_action=drop")
    assert out.count("kubectl") == 2 and "-e penpot_scratch_name=$(PENPOT_RESTORE_DATABASE)" in out

    # The copy Job: the committed templates pass, one per source; every way to touch more is refused.
    types = {"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": "image/png", "ffeeddcc-bbaa-4998-8776-655443322110": "image/svg+xml"}
    (job,) = module.copy_job("bucket")
    script, volume, claim, from_copy = module.copy_job("copy", content_types=types)
    # The objects' types beside the script, at Penpot's object paths (app.storage.impl/id->path).
    assert script["data"]["content-types"] == "image/png\t0a/1b/2c3d4e5f4a6b8c7d9e0f1a2b3c4d\nimage/svg+xml\tff/ee/ddccbbaa49988776655443322110\n"
    (copy_container,) = from_copy["spec"]["template"]["spec"]["containers"]
    assert {"name": "CONTENT_TYPES", "value": "/opt/assets-copy/content-types"} in copy_container["env"]
    for bad in (None, {}, {"not-a-uuid": "image/png"}, {"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": "image/png\tx"},
                {"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": "png"}, {"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": "image/png\nx/y"},
                {"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": None}):
        try:
            module.copy_job("copy", content_types=bad)
        except module.Refused:
            pass
        else:
            raise AssertionError(f"copy-job took the types {bad!r}")
    assert module.content_types_file({"0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d": "text/plain; charset=utf-8"}) == \
        "text/plain; charset=utf-8\t0a/1b/2c3d4e5f4a6b8c7d9e0f1a2b3c4d\n", "a type with parameters"
    # The inventory query reads both of Penpot's metadata encodings, S3 objects only.
    playbook = (ROOT / "ansible/playbooks/penpot-scratch-database.yml").read_text()
    assert "'content_types', (SELECT coalesce(json_object_agg(id, coalesce(metadata->>'~:content-type'," in playbook
    assert "metadata->>'content-type')), '{}') FROM storage_object" in playbook and "WHERE backend = 's3'" in playbook
    # From the command line: the inventory's content_types, and a refusal when it has none.
    inventory = Path(tempfile.mkdtemp(prefix="penpot-inventory-")) / "inventory.json"
    inventory.write_text(json.dumps({"content_types": types}))
    cli = subprocess.run([sys.executable, str(ROOT / "scripts/penpot-restore.py"), "copy-job", "copy", str(inventory)],
                         capture_output=True, text=True, timeout=60)
    printed = [d for d in yaml.safe_load_all(cli.stdout) if d] if cli.returncode == 0 else []
    assert cli.returncode == 0 and printed[0]["data"]["content-types"] == script["data"]["content-types"], cli.stderr
    inventory.write_text(json.dumps({"files": 1}))
    cli = subprocess.run([sys.executable, str(ROOT / "scripts/penpot-restore.py"), "copy-job", "copy", str(inventory)],
                         capture_output=True, text=True, timeout=60)
    assert cli.returncode == 1 and "application/octet-stream" in cli.stderr and not cli.stdout, cli.stderr
    assert [d["kind"] for d in (volume, claim)] == ["PersistentVolume", "PersistentVolumeClaim"]
    assert "soft" in volume["spec"]["mountOptions"] and "ro" in volume["spec"]["mountOptions"], "read-only, and soft as the copy's own"
    (copy_volume,) = load_all(ROOT / "services/storage/backup-copies.yaml")
    assert volume["spec"]["nfs"]["path"] == copy_volume["spec"]["nfs"]["path"] and \
        set(copy_volume["spec"]["mountOptions"]) <= set(volume["spec"]["mountOptions"]), "the same export, the same soft mount"
    for one in (job, from_copy):
        (container,) = one["spec"]["template"]["spec"]["containers"]
        assert re.fullmatch(r"docker\.io/rclone/rclone:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", container["image"]), "pinned by digest"
        assert container["securityContext"]["readOnlyRootFilesystem"] is True and one["spec"]["backoffLimit"] == 0
        assert one["metadata"]["name"] == "penpot-restore-copy" and one["metadata"]["namespace"] == "penpot-restore"
    (live_config,) = [d for d in load_all(DIR / "assets-backup.yaml") if d["kind"] == "ConfigMap"]
    assert script["kind"] == "ConfigMap" and script["metadata"]["namespace"] == "penpot-restore" and \
        script["data"]["assets-copy.sh"] == live_config["data"]["assets-copy.sh"] and set(script["data"]) == {"assets-copy.sh", "content-types"}, \
        "the copy's own script, in the throwaway namespace, and the types"
    (container,) = from_copy["spec"]["template"]["spec"]["containers"]
    assert container["args"] == ["restore", "target:penpot-restore"]
    assert module.copy_job("copy", "2026-12-20T031500Z", types)[-1]["spec"]["template"]["spec"]["containers"][0]["args"][-1] == "2026-12-20T031500Z"
    for source, point in (("volume", ""), ("penpot-assets", ""), ("", ""), ("bucket", "2026-12-20T031500Z"), ("copy", "yesterday"),
                          ("copy", "2026-12-20T03:15:00Z")):
        try:
            module.copy_job(source, point, types)
        except module.Refused:
            pass
        else:
            raise AssertionError((source, point))
    original = module.COPY_JOB
    tmp = Path(tempfile.mkdtemp(prefix="penpot-copy-")) / "job.yaml"
    module.COPY_JOB = tmp

    def refused(mutate, source="bucket", kind="Job"):
        docs = list(yaml.safe_load_all(original.read_text()))
        (doc,) = [d for d in docs if d["metadata"]["annotations"]["doku-lab.net/assets-from"] == source and d["kind"] == kind]
        mutate(doc)
        tmp.write_text(yaml.safe_dump_all(docs))
        try:
            module.copy_job(source, content_types=types)
        except module.Refused:
            return True
        return False

    def pod(doc):
        return doc["spec"]["template"]["spec"]

    def args(doc):
        return pod(doc)["containers"][0]["args"]

    def env(doc, name):
        return [e for e in pod(doc)["containers"][0]["env"] if e["name"] == name][0]

    assert not refused(lambda d: None) and not refused(lambda d: None, "copy"), "the committed file passes"
    for source in ("bucket", "copy"):
        assert refused(lambda d: d["metadata"].__setitem__("namespace", "penpot"), source), "another namespace"
        assert refused(lambda d: d["metadata"]["annotations"].__setitem__("doku-lab.net/assets-from", "other"), source), "no template"
        assert refused(lambda d: pod(d).__setitem__("automountServiceAccountToken", True), source)
        assert refused(lambda d: env(d, "RCLONE_CONFIG_TARGET_ACCESS_KEY_ID")["valueFrom"]["secretKeyRef"].__setitem__("name", "penpot-assets-read"), source)
    assert refused(lambda d: args(d).__setitem__(0, "sync")), "sync deletes at the target"
    assert refused(lambda d: args(d).insert(1, "--delete-after") or args(d).insert(0, "delete")), "a deleting command"
    assert refused(lambda d: args(d).__setitem__(args(d).index("target:penpot-restore"), "target:penpot-assets")), "the live bucket as target"
    assert refused(lambda d: args(d).__setitem__(args(d).index("source:penpot-assets"), "source:openproject-attachments")), "another source"
    assert refused(lambda d: env(d, "RCLONE_CONFIG_TARGET_ACCESS_KEY_ID")["valueFrom"]["secretKeyRef"].__setitem__("name", "penpot-restore-source"))
    assert refused(lambda d: env(d, "RCLONE_CONFIG_SOURCE_SECRET_ACCESS_KEY")["valueFrom"]["secretKeyRef"].__setitem__("name", "penpot-s3"))
    # From the copy: read-only everywhere, restore mode into the throwaway bucket, no key of the live bucket.
    assert refused(lambda d: args(d).__setitem__(1, "target:penpot-assets"), "copy"), "the live bucket as target"
    assert refused(lambda d: args(d).__setitem__(0, "copy"), "copy"), "the copy mode writes to the copy"
    copy_vol = "PersistentVolume"
    assert refused(lambda d: d["spec"]["nfs"].pop("readOnly"), "copy", copy_vol), "a writable export"
    assert refused(lambda d: d["spec"]["nfs"].__setitem__("path", "/mnt/backup-pool/media"), "copy", copy_vol), "another export"
    # The mount soft (review round 3): a hard mount, or one without timeo or retrans, or writable, is refused.
    for options in (["ro", "hard", "timeo=100", "retrans=3"], ["ro", "soft", "retrans=3"], ["ro", "soft", "timeo=100"],
                    ["soft", "timeo=100", "retrans=3"], ["ro", "rw", "soft", "timeo=100", "retrans=3"], None):
        assert refused(lambda d: d["spec"].__setitem__("mountOptions", options), "copy", copy_vol), options
    assert refused(lambda d: d["spec"].__setitem__("accessModes", ["ReadWriteMany"]), "copy", copy_vol)
    assert refused(lambda d: d["spec"].__setitem__("persistentVolumeReclaimPolicy", "Delete"), "copy", copy_vol), "never deletes on the NAS"
    assert refused(lambda d: d["spec"]["claimRef"].__setitem__("namespace", "penpot"), "copy", copy_vol), "bound in the throwaway namespace"
    assert refused(lambda d: d["metadata"].__setitem__("name", "penpot-assets-copy"), "copy", copy_vol), "the live copy's volume"
    assert refused(lambda d: d["metadata"]["labels"].pop("app.kubernetes.io/instance"), "copy", copy_vol)
    assert refused(lambda d: d["spec"].__setitem__("csi", {"driver": "nfs.csi.k8s.io"}), "copy", copy_vol), "nothing but the export"
    assert refused(lambda d: d["spec"].__setitem__("volumeName", "penpot-assets-copy"), "copy", "PersistentVolumeClaim")
    assert refused(lambda d: d["metadata"].__setitem__("namespace", "penpot"), "copy", "PersistentVolumeClaim")
    assert refused(lambda d: d["spec"].__setitem__("accessModes", ["ReadWriteMany"]), "copy", "PersistentVolumeClaim")
    assert refused(lambda d: d["metadata"]["annotations"].__setitem__("doku-lab.net/assets-from", "bucket"), "copy", "PersistentVolumeClaim"), \
        "the copy from the bucket mounts nothing"
    assert refused(lambda d: [m for m in pod(d)["containers"][0]["volumeMounts"] if m["name"] == "copy"][0].pop("readOnly"), "copy")
    assert refused(lambda d: [v for v in pod(d)["volumes"] if v["name"] == "copy"][0]["persistentVolumeClaim"].pop("readOnly"), "copy")
    assert refused(lambda d: [v for v in pod(d)["volumes"] if v["name"] == "copy"][0].update(
        {"nfs": {"server": "192.168.0.13", "path": "/mnt/backup-pool/backups/penpot-assets", "readOnly": True}}) or
        [v for v in pod(d)["volumes"] if v["name"] == "copy"][0].pop("persistentVolumeClaim"), "copy"), "an inline (hard) mount"
    assert refused(lambda d: pod(d)["containers"][0]["env"].append(
        {"name": "RCLONE_CONFIG_SOURCE_ACCESS_KEY_ID", "valueFrom": {"secretKeyRef": {"name": "penpot-restore-source", "key": "access-key-id"}}}), "copy"), \
        "no key of the live bucket"
    assert refused(lambda d: pod(d)["containers"][0].__setitem__("command", ["/bin/sh", "-c", "rm -rf /copy"]), "copy")
    assert refused(lambda d: pod(d)["containers"][0]["env"].remove({"name": "CONTENT_TYPES", "value": "/opt/assets-copy/content-types"}), "copy"), \
        "a restore without the objects' types"
    module.COPY_JOB = original
    app = yaml.safe_load(APP.read_text())
    included = [s.get("directory", {}).get("include") for s in app["spec"]["sources"] if s.get("path") == "services/penpot"]
    assert included == ["{access.yaml,assets-backup.yaml}"], "Argo CD never applies the copy Job: the exercise does, in its own namespace"


# A stand-in wget for the same script's push of its figures: records its arguments and the posted file's content as
# JSON in $FAKE_WGET_LOG; FAKE_WGET_FAIL makes it fail as wget does when the server cannot be reached.
FAKE_WGET = r"""
import json, os, sys
argv = sys.argv[1:]
body = None
for arg in argv:
    if arg.startswith("--post-file="):
        with open(arg.split("=", 1)[1]) as posted:
            body = posted.read()
with open(os.environ["FAKE_WGET_LOG"], "a") as log:
    log.write(json.dumps({"argv": argv, "body": body}) + "\n")
sys.exit(4 if os.environ.get("FAKE_WGET_FAIL") else 0)
"""


# A stand-in rclone for services/penpot/assets-backup.yaml's script: "<remote>:<bucket>" is $FAKE_S3/<bucket>, a path is
# itself. lsf, sync (with --backup-dir and --max-delete), check (--one-way, --combined), copy and size --json (as rclone
# prints it), on whole files; every call is logged as JSON. FAKE_RCLONE_FAIL=lsf-remote makes a remote's listing fail,
# =size every size.
FAKE_RCLONE = r"""
import filecmp, json, os, shutil, sys
from pathlib import Path
argv = sys.argv[1:]
with open(os.environ["FAKE_RCLONE_LOG"], "a") as log:
    log.write(json.dumps(argv) + "\n")
def where(spec):
    if ":" in spec and not spec.startswith("/"):
        return Path(os.environ["FAKE_S3"]) / spec.split(":", 1)[1], True
    return Path(spec), False
def files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
def option(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default
VALUED = ("--backup-dir", "--max-delete", "--checkers", "--transfers", "--stats", "--stats-log-level", "--combined", "--min-age",
          "--files-from-raw", "--header-upload")
positional = [a for i, a in enumerate(argv[1:], 1) if not a.startswith("-") and argv[i - 1] not in VALUED]
command = argv[0]
if command == "lsf":
    root, remote = where(positional[0])
    if remote and os.environ.get("FAKE_RCLONE_FAIL") == "lsf-remote":
        sys.exit("listing failed")
    names = files(root)
    print("\n".join(names), end="\n" if names else "")
elif command in ("sync", "copy"):
    if command == "sync" and os.environ.get("FAKE_RCLONE_FAIL") == "sync":
        sys.exit("sync failed")
    (src, _), (dst, to_bucket) = where(positional[0]), where(positional[1])
    wanted, present = set(files(src)), set(files(dst))
    listed = option("--files-from-raw")
    if listed:  # only these; one that is not in the source is an error here (the script lists only what it holds)
        chosen = set(Path(listed).read_text().splitlines())
        if chosen - wanted:
            sys.exit(f"files-from: not in the source: {sorted(chosen - wanted)}")
        wanted = chosen
    differ = {f for f in wanted & present if not filecmp.cmp(src / f, dst / f, shallow=False)}
    # A bucket keeps each object's Content-Type (a sidecar beside it): the --header-upload type, otherwise what rclone
    # guesses for a file without extension. A local copy keeps none.
    header = option("--header-upload")
    kind = header.split(":", 1)[1].strip() if header and header.lower().startswith("content-type:") else "application/octet-stream"
    types_file = dst.parent / (dst.name + ".content-types.json")
    types = json.loads(types_file.read_text()) if to_bucket and types_file.exists() else {}
    gone = present - wanted if command == "sync" else set()
    backup = option("--backup-dir")

    def away(f):
        if backup:
            (Path(backup) / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(dst / f, Path(backup) / f)
        else:
            (dst / f).unlink()
    # As rclone with --delete-after: the transfers first (a replaced object's old version moved away), then the
    # removals, stopping at --max-delete with an error after as many as it allows.
    for f in sorted(differ if backup else set()):
        away(f)
    for f in sorted((wanted - present) | differ):
        (dst / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / f, dst / f)
        types[f] = kind
    if to_bucket:
        types_file.write_text(json.dumps(types, sort_keys=True))
    limit = int(option("--max-delete", "-1"))
    for n, f in enumerate(sorted(gone)):
        if 0 <= limit <= n:
            sys.exit("max-delete exceeded")
        away(f)
elif command == "check":
    (src, _), (dst, _) = where(positional[0]), where(positional[1])
    lines = []
    for f in files(src):
        if not (dst / f).is_file():
            lines.append(f"- {f}")
        elif not filecmp.cmp(src / f, dst / f, shallow=False):
            lines.append(f"* {f}")
        else:
            lines.append(f"= {f}")
    Path(option("--combined")).write_text("\n".join(lines) + "\n")
    sys.exit(1 if any(not line.startswith("=") for line in lines) else 0)
elif command == "size":
    if os.environ.get("FAKE_RCLONE_FAIL") == "size" or "--json" not in argv:
        sys.exit("size failed")
    root, _ = where(positional[0])
    names = files(root)
    print(json.dumps({"count": len(names), "bytes": sum((root / n).stat().st_size for n in names), "sizeless": 0}, separators=(",", ":")))
else:
    sys.exit(f"the fake does not know {command}")
"""


def assets_copy_declared():
    """The ConfigMap and the two CronJobs of services/penpot/assets-backup.yaml as #685 specifies them."""
    config, claim, copy_job, verify_job = load_all(DIR / "assets-backup.yaml")
    assert config["kind"] == "ConfigMap" and config["metadata"]["name"] == "penpot-assets-copy" and config["metadata"]["namespace"] == "penpot"
    nfs = {"server": "192.168.0.13", "path": "/mnt/backup-pool/backups/penpot-assets"}
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    assert any(s["path"] == nfs["path"] and s.get("mapall_user") == "nobody" for s in storage["nfs"]), "the export is declared"
    # The export through a PersistentVolume mounted soft (review round 3): a backup-pool that stops answering fails the
    # I/O instead of leaving a pod Terminating in uninterruptible sleep. Cluster-wide, so the storage application applies
    # it; reserved to the claim of the namespace penpot.
    (volume,) = load_all(ROOT / "services/storage/backup-copies.yaml")
    spec = volume["spec"]
    assert volume["kind"] == "PersistentVolume" and volume["metadata"]["name"] == "penpot-assets-copy" and spec["nfs"] == nfs
    options = set(spec["mountOptions"])
    assert "soft" in options and "hard" not in options and any(o.startswith("timeo=") for o in options) \
        and any(o.startswith("retrans=") for o in options), options
    assert spec["claimRef"] == {"namespace": "penpot", "name": "penpot-assets-copy"} and spec["persistentVolumeReclaimPolicy"] == "Retain"
    assert spec["storageClassName"] == "" and spec["accessModes"] == ["ReadWriteMany"]
    assert claim["kind"] == "PersistentVolumeClaim" and claim["metadata"] == {**claim["metadata"], "name": "penpot-assets-copy", "namespace": "penpot"}
    assert claim["spec"]["volumeName"] == "penpot-assets-copy" and claim["spec"]["storageClassName"] == ""
    storage_app = yaml.safe_load((ROOT / "services/argocd/apps/storage.yaml").read_text())
    assert storage_app["spec"]["project"] == "infrastructure"
    assert [s["directory"]["include"] for s in storage_app["spec"]["sources"] if s.get("path") == "services/storage"] == [
        "{storageclass.yaml,backup-copies.yaml}"], "the storage application applies the volume"
    for job, mode, schedule in ((copy_job, "copy", "20 * * * *"), (verify_job, "verify", "40 4 * * *")):
        spec = job["spec"]
        assert job["kind"] == "CronJob" and job["metadata"]["namespace"] == "penpot" and spec["schedule"] == schedule
        assert job["metadata"]["name"] == f"penpot-assets-{mode}" and spec["timeZone"] == "Etc/UTC"
        assert spec["concurrencyPolicy"] == "Forbid" and spec["jobTemplate"]["spec"]["backoffLimit"] == 0
        pod = spec["jobTemplate"]["spec"]["template"]["spec"]
        assert pod["automountServiceAccountToken"] is False and pod["securityContext"]["runAsUser"] == 65534, "nobody, the export's mapall"
        (container,) = pod["containers"]
        assert container["command"] == ["/bin/sh", "/opt/assets-copy/assets-copy.sh"] and container["args"] == [mode]
        assert re.fullmatch(r"docker\.io/rclone/rclone:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", container["image"])
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        refs = {e["valueFrom"]["secretKeyRef"]["name"] for e in container["env"] if "valueFrom" in e}
        assert refs == {"penpot-assets-read"}, "the read-only key only: nothing here can write to the bucket"
        env = {e["name"]: e.get("value") for e in container["env"]}
        assert env["SOURCE"] == "source:penpot-assets" and env["COPY_ROOT"] == "/copy"
        (mounted,) = [v for v in pod["volumes"] if v["name"] == "copy"]
        assert mounted == {"name": "copy", "persistentVolumeClaim": {"claimName": "penpot-assets-copy"}}, "never an inline (hard) NFS mount"
        assert ("METRICS_URL" in env) is (mode == "copy"), "the copy sends its figures, the check does not"
        (mount,) = [m for m in container["volumeMounts"] if m["name"] == "copy"]
        assert mount.get("readOnly", False) is (mode == "verify"), "the check only reads the copy"
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    assert buckets["buckets"]["penpot-assets"]["grants"]["penpot-assets-read"] == ["read"]
    # The marker's one-off Job (review round 4): the copy's script in init mode, the claim mounted writable, no key,
    # the dataset's quota as storage.yaml declares it; applied and removed by make penpot-assets-copy-init only.
    (init,) = load_all(DIR / "assets-copy-init.yaml")
    assert init["kind"] == "Job" and init["metadata"]["name"] == "penpot-assets-copy-init" and init["metadata"]["namespace"] == "penpot"
    assert init["spec"]["backoffLimit"] == 0 and init["spec"]["activeDeadlineSeconds"] <= 600
    pod = init["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False and pod["securityContext"]["runAsUser"] == 65534
    (container,) = pod["containers"]
    (copy_container,) = copy_job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    assert container["image"] == copy_container["image"] and container["command"] == copy_container["command"] and container["args"] == ["init"]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True and not [e for e in container["env"] if "valueFrom" in e], "no key"
    env = {e["name"]: e["value"] for e in container["env"]}
    (dataset,) = [d for d in storage["datasets"] if d["name"] == "backup-pool/backups/penpot-assets"]
    gib = re.fullmatch(r"(\d+)GiB", dataset["quota"])
    assert gib and env["COPY_QUOTA_KIB"] == str(int(gib.group(1)) * 1024 * 1024) and env["COPY_ROOT"] == "/copy", (env, dataset["quota"])
    assert [v for v in pod["volumes"] if v["name"] == "copy"] == [{"name": "copy", "persistentVolumeClaim": {"claimName": "penpot-assets-copy"}}]
    assert [m for m in container["volumeMounts"] if m["name"] == "copy"] == [{"name": "copy", "mountPath": "/copy"}], "writable: it writes the marker"
    assert {"name": "script", "configMap": {"name": "penpot-assets-copy"}} in pod["volumes"], "the copy's own script"
    target = recipe("penpot-assets-copy-init")
    assert target.lstrip().startswith('@test "$(PENPOT_ASSETS_COPY_INIT_APPROVED)" = yes ||')
    assert target.index("get persistentvolumeclaim penpot-assets-copy") < target.index("test \"$$phase\" = Bound") \
        < target.index("apply -f services/penpot/assets-copy-init.yaml") < target.index("logs job/penpot-assets-copy-init") \
        < target.rindex("delete job penpot-assets-copy-init"), "the claim bound first; the Job removed at the end, pass or fail"
    assert "exit $$rc" in target and "PENPOT_ASSETS_COPY_INIT_APPROVED=yes" in (ROOT / "docs/guides/penpot.md").read_text()
    return config["data"]["assets-copy.sh"]


def assets_copy():
    """The copy's script with the system's sh and, where it is installed, busybox's (the rclone image is Alpine's)."""
    script = assets_copy_declared()
    shells = [["sh"]] + ([["busybox", "sh"]] if shutil.which("busybox") else [])
    for shell in shells:
        assets_copy_script(script, shell)
    return shells


def assets_copy_script(script, shell):
    """The copy's script against a stand-in rclone and a stand-in wget for its figures (nothing listens). The refusals (a listing that fails, an empty or shrunken
    source, a copy that is not mounted, not the copy's dataset (no marker) or not writable, a restore into the live
    bucket) write nothing and prune nothing; removals are moves into removed/<UTC time>, pruned after 35 days before the
    sync, and counted to the metrics URL; the check fails on a damaged copy; a restore takes the point's versions."""
    tmp = Path(tempfile.mkdtemp(prefix="penpot-assets-copy-"))
    (tmp / "bin").mkdir()
    fake = tmp / "bin/rclone"
    fake.write_text(f"#!{sys.executable}\n" + FAKE_RCLONE)
    fake.chmod(0o755)
    (tmp / "assets-copy.sh").write_text(script)
    s3, root, log = tmp / "s3", tmp / "copy", tmp / "rclone.jsonl"
    bucket = s3 / "penpot-assets"
    bucket.mkdir(parents=True)
    root.mkdir()
    marker = ".penpot-assets-copy"
    (root / marker).write_text("")

    # The import API: a stand-in wget first in PATH records its arguments and the file it posts (FAKE_WGET_FAIL: it
    # fails). Nothing listens: the merge gate's steps have no loopback. busybox sh runs its own wget applet whatever PATH
    # says, as in the Alpine image: under it the stand-in is never called, every push takes the warning path (the URL's
    # name is in .invalid and resolves nowhere), and the applet's options are checked against its own help instead.
    applet = "busybox" in shell[0]
    wget_log = tmp / "wget.jsonl"
    fake_wget = tmp / "bin/wget"
    fake_wget.write_text(f"#!{sys.executable}\n" + FAKE_WGET)
    fake_wget.chmod(0o755)
    metrics_url = "http://victoria-metrics.invalid/api/v1/import/prometheus"
    if applet:
        usage = reaper.run(["busybox", "wget", "--help"], capture_output=True, text=True, timeout=30)
        for option in ("-q", "-T SEC", "-O FILE", "--post-file"):
            assert option in usage.stdout + usage.stderr, f"busybox wget lacks {option}, which the script uses"

    def sent():
        return [json.loads(line) for line in wget_log.read_text().splitlines()] if wget_log.exists() else []

    def figures(result):
        """The figures the run posted (dash), or None under busybox, where the warning is asserted instead."""
        if applet:
            assert not sent() and "WARNING: the run's figures could not be sent" in result.stdout, result.stdout
            return None
        (call,) = sent()
        assert call["argv"][:5] == ["-q", "-T", "20", "-O", "/dev/null"] and call["argv"][-1] == metrics_url, call
        assert call["argv"][5].startswith("--post-file=") and len(call["argv"]) == 7, call
        return {line.split("{")[0]: int(line.rsplit(" ", 1)[1]) for line in call["body"].splitlines()
                if '{job="penpot-assets-copy"} ' in line}

    def run(*args, **extra):
        log.write_text("")
        wget_log.write_text("")
        env = {"PATH": f"{tmp / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}", "FAKE_S3": str(s3), "FAKE_RCLONE_LOG": str(log),
               "FAKE_WGET_LOG": str(wget_log),
               "SOURCE": "source:penpot-assets", "COPY_ROOT": str(root), "HOME": str(tmp), **extra}
        result = reaper.run([*shell, str(tmp / "assets-copy.sh"), *args], capture_output=True, text=True, env=env, timeout=60)
        return result, [json.loads(line) for line in log.read_text().splitlines()]

    def put(name, body):
        (bucket / name).parent.mkdir(parents=True, exist_ok=True)
        (bucket / name).write_text(body)

    def nbytes(path):
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())

    def tree(path):
        return sorted(str(p.relative_to(path)) for p in path.rglob("*") if p.is_file() and p.name != marker) if path.is_dir() else []

    put("ab/cd/1", "one")
    put("ab/cd/2", "two")
    put("ef/3", "three")
    result, calls = run("copy")
    assert result.returncode == 0, result.stdout + result.stderr
    assert tree(root / "current") == ["ab/cd/1", "ab/cd/2", "ef/3"] and tree(root / "removed") == []
    (sync,) = [c for c in calls if c[0] == "sync"]
    assert sync[1:3] == ["source:penpot-assets", str(root / "current")] and "--use-server-modtime" in sync
    stamp = sync[sync.index("--backup-dir") + 1].rsplit("/", 1)[1]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d{6}Z", stamp) and sync[sync.index("--max-delete") + 1] == "20"

    # A removed and a replaced object move to removed/<stamp>; an interrupted transfer's leftover is dropped first.
    (bucket / "ab/cd/2").unlink()
    put("ef/3", "three, replaced")
    put("gh/4", "four")
    (root / "current/ef/x.abc123.partial").write_text("half")
    result, calls = run("copy", METRICS_URL=metrics_url)
    assert result.returncode == 0, result.stdout + result.stderr
    assert tree(root / "current") == ["ab/cd/1", "ef/3", "gh/4"] and (root / "current/ef/3").read_text() == "three, replaced"
    (moved,) = list((root / "removed").iterdir())
    assert tree(moved) == ["ab/cd/2", "ef/3"] and (moved / "ef/3").read_text() == "three", "the version the copy held"
    assert figures(result) in (None, {"homelab_penpot_assets_copy_removed_objects": 2, "homelab_penpot_assets_copy_source_objects": 3,
                                      "homelab_penpot_assets_copy_copy_objects": 3,
                                      # #743: the bucket's bytes (3 + 15 + 4) and all of removed/'s (3 + 5)
                                      "homelab_penpot_assets_copy_source_bytes": 22,
                                      "homelab_penpot_assets_copy_removed_bytes": 8}), "what this run moved to removed/"
    # A size that cannot be read is left out, never sent as 0; the counts still go.
    result, _ = run("copy", METRICS_URL=metrics_url, FAKE_RCLONE_FAIL="size")
    sizeless = figures(result)
    assert result.returncode == 0 and (sizeless is None or set(sizeless) == {
        "homelab_penpot_assets_copy_removed_objects", "homelab_penpot_assets_copy_source_objects",
        "homelab_penpot_assets_copy_copy_objects"}), (result.stdout, sizeless)
    # The figures are sent only with METRICS_URL; a push that fails is a warning, never a failed copy.
    result, _ = run("copy", METRICS_URL=metrics_url, FAKE_WGET_FAIL="1")
    assert result.returncode == 0 and "WARNING: the run's figures could not be sent" in result.stdout, result.stdout
    assert len(sent()) == (0 if applet else 1), "tried once"
    result, _ = run("copy")
    assert result.returncode == 0 and not sent() and "WARNING" not in result.stdout

    # Refusals: nothing listed while the copy holds objects, a listing that fails, a shrink past the bound; rclone sync
    # never runs and the copy is untouched.
    before = tree(root)
    for name in tree(bucket):
        (bucket / name).unlink()
    result, calls = run("copy")
    assert result.returncode == 3 and "REFUSED: the source lists no object while the copy holds 3" in result.stdout, result.stdout
    assert not [c for c in calls if c[0] == "sync"] and tree(root) == before
    put("ab/cd/1", "one")
    result, calls = run("copy", FAKE_RCLONE_FAIL="lsf-remote")
    assert result.returncode == 3 and "REFUSED: the source source:penpot-assets cannot be listed" in result.stdout, result.stdout
    assert not [c for c in calls if c[0] == "sync"] and tree(root) == before
    for n in range(30):
        put(f"bulk/{n:02d}", f"object {n}")
    assert run("copy")[0].returncode == 0 and len(tree(root / "current")) == 31
    for n in range(10):
        (bucket / f"bulk/{n:02d}").unlink()  # 21 of 31: a third fewer
    expired = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime(time.time() - 40 * 86400))
    (root / "removed" / expired).mkdir()
    (root / "removed" / expired / "kept").write_text("what an earlier run removed")
    before = tree(root)
    result, calls = run("copy")
    assert result.returncode == 3 and "more than 20 % fewer than the copy's 31" in result.stdout, result.stdout
    assert not [c for c in calls if c[0] == "sync"] and tree(root) == before, "a refused run prunes nothing either"
    # A run that gets past the guards prunes before the sync: a sync that then fails has already freed the space.
    result, calls = run("copy", FAKE_RCLONE_FAIL="sync", MAX_SHRINK_PERCENT="40")
    assert result.returncode != 0 and [c[0] for c in calls].count("sync") == 1 and not (root / "removed" / expired).exists(), result.stdout
    assert f"removed/{expired} is older than 35 days: pruned" in result.stdout
    result, calls = run("copy", MAX_SHRINK_PERCENT="40")  # a bound widened on purpose lets it through
    assert result.returncode == 0 and len(tree(root / "current")) == 21, result.stdout
    # --max-delete: as many objects renamed as the copy holds a fifth of passes the count guard (the source is no
    # smaller), and rclone stops at the bound (the larger of a fifth of the copy and GUARD_MIN_OBJECTS) after moving
    # that many to removed/: the run fails (PenpotAssetsCopyStale if it goes on) and still sends what it moved
    # (review round 4: the figures are sent at exit once the guards have passed, pass or fail).
    for n in range(30, 100):
        put(f"bulk/{n:02d}", f"object {n}")  # 91 objects
    assert run("copy")[0].returncode == 0 and len(tree(root / "current")) == 91
    for n in range(10, 35):  # 25 renamed: more than max(91 / 5, 20) = 20
        (bucket / f"bulk/{n:02d}").rename(bucket / f"bulk/renamed-{n:02d}")
    time.sleep(1.1)  # a stamp of its own: stamps are per second, and the runs above may share this one
    result, calls = run("copy", METRICS_URL=metrics_url)
    (sync,) = [c for c in calls if c[0] == "sync"]
    assert result.returncode != 0 and sync[sync.index("--max-delete") + 1] == "20", result.stdout
    stopped = root / "removed" / sync[sync.index("--backup-dir") + 1].rsplit("/", 1)[1]
    assert len(tree(stopped)) == 20 and "FAILED (exit 1) after moving 20 objects" in result.stdout, result.stdout
    assert figures(result) in (None, {"homelab_penpot_assets_copy_removed_objects": 20, "homelab_penpot_assets_copy_source_objects": 91,
                                      "homelab_penpot_assets_copy_copy_objects": 96,
                                      "homelab_penpot_assets_copy_source_bytes": nbytes(bucket),
                                      "homelab_penpot_assets_copy_removed_bytes": nbytes(root / "removed")}), "a stopped run still counts what it moved"
    # A run refused by a guard sends nothing (PenpotAssetsCopyStale and PenpotAssetsCopyFiguresMissing cover it).
    result, _ = run("copy", COPY_ROOT=str(tmp / "absent"), METRICS_URL=metrics_url)
    assert result.returncode == 3 and not sent() and "WARNING" not in result.stdout, result.stdout
    for n in range(10, 35):
        (bucket / f"bulk/renamed-{n:02d}").rename(bucket / f"bulk/{n:02d}")
    # The stopped run left the 25 renamed copies in current/: a bound widened on purpose settles them in one run.
    result, _ = run("copy", MAX_SHRINK_PERCENT="40")
    assert result.returncode == 0 and len(tree(root / "current")) == 91, result.stdout
    small = tmp / "small"  # under GUARD_MIN_OBJECTS the shrink bound does not apply (a first copy, a small bucket)
    small.mkdir()
    (small / marker).write_text("")
    assert run("copy", COPY_ROOT=str(small))[0].returncode == 0
    # ... nor to a small copy shrinking below it: 10 objects down to 2 pass, every one of the 8 moved to removed/ and
    # counted (PenpotAssetsRemovalsHigh judges the day, not the run).
    shrink_s3, small = tmp / "shrink-s3", tmp / "shrink"
    (shrink_s3 / "penpot-assets").mkdir(parents=True)
    small.mkdir()
    (small / marker).write_text("")
    for n in range(10):
        (shrink_s3 / "penpot-assets" / f"o{n}").write_text(str(n))
    assert run("copy", COPY_ROOT=str(small), FAKE_S3=str(shrink_s3))[0].returncode == 0 and len(tree(small / "current")) == 10
    for n in range(2, 10):
        (shrink_s3 / "penpot-assets" / f"o{n}").unlink()
    result, _ = run("copy", COPY_ROOT=str(small), FAKE_S3=str(shrink_s3), METRICS_URL=metrics_url)
    assert result.returncode == 0 and tree(small / "current") == ["o0", "o1"] and len(tree(small / "removed")) == 8, result.stdout
    assert (figures(result) or {"homelab_penpot_assets_copy_removed_objects": 8})["homelab_penpot_assets_copy_removed_objects"] == 8
    # Not mounted, not the copy's dataset, not writable: refused before any listing.
    result, calls = run("copy", COPY_ROOT=str(tmp / "absent"))
    assert result.returncode == 3 and "is not mounted" in result.stdout and not calls, result.stdout
    unmarked = tmp / "unmarked"  # an empty mount point, the parent dataset: no marker
    unmarked.mkdir()
    for mode in (("copy",), ("verify",), ("restore", "target:penpot-restore")):
        result, calls = run(*mode, COPY_ROOT=str(unmarked))
        assert result.returncode == 3 and f"no {marker} in it" in result.stdout and not calls and not any(unmarked.iterdir()), (mode, result.stdout)
    if os.geteuid() != 0:
        frozen = tmp / "frozen"
        frozen.mkdir()
        (frozen / marker).write_text("")
        frozen.chmod(0o555)
        result, calls = run("copy", COPY_ROOT=str(frozen))
        frozen.chmod(0o755)
        assert result.returncode == 3 and "cannot be written" in result.stdout and not calls, result.stdout

    # Retention: removed/<stamp> older than 35 days is pruned; younger ones and anything else are kept.
    now = time.time()
    old = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime(now - 36 * 86400))
    young = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime(now - 34 * 86400))
    for name in (old, young, "notes"):
        (root / "removed" / name).mkdir(parents=True)
        (root / "removed" / name / "ef").mkdir()
        (root / "removed" / name / "ef/3").write_text("three" if name == young else name)
    result, _ = run("copy")
    assert result.returncode == 0 and f"removed/{old} is older than 35 days: pruned" in result.stdout, result.stdout
    kept = {d.name for d in (root / "removed").iterdir()}
    assert old not in kept and {young, "notes"} <= kept, kept

    # Verify: every object in the copy with its content; a damaged copy fails the run.
    result, calls = run("verify")
    assert result.returncode == 0, result.stdout + result.stderr
    (check,) = calls
    assert check[:3] == ["check", "source:penpot-assets", str(root / "current")] and "--one-way" in check
    assert check[check.index("--min-age") + 1] == "90m", "objects the hourly copy may not have yet are left out"
    (root / "current/ab/cd/1").write_text("bit rot")
    result, _ = run("verify")
    assert result.returncode == 1 and "* ab/cd/1" in result.stdout, result.stdout
    (root / "current/ab/cd/1").write_text("one")
    assert run("verify", SOURCE="")[0].returncode != 0, "copy and verify need their source"

    # Restore: current/, then what was removed since the point, newest first; never into the live bucket. Each object
    # with the Content-Type the restored database gives it (CONTENT_TYPES; the restore exercise of 2026-12-22 served
    # every asset as application/octet-stream without them); an object the database does not type keeps rclone's guess.
    target = s3 / "penpot-restore"
    target.mkdir()
    target_types = s3 / "penpot-restore.content-types.json"
    types = tmp / "content-types"
    # ef/3 is only in removed/ by now: typed when the recovery point brings its version back.
    types.write_text("image/png\tab/cd/1\nimage/svg+xml\tbulk/10\nimage/svg+xml\tef/3\nimage/jpeg\tzz/zz/not-in-the-copy\n")
    typed = {"CONTENT_TYPES": str(types)}
    result, calls = run("restore", "target:penpot-assets", **typed)
    assert result.returncode == 3 and "the live bucket is never a restore target" in result.stdout and not calls
    result, calls = run("restore", "target:penpot-restore", "yesterday", **typed)
    assert result.returncode == 3 and "UTC YYYY-MM-DDTHHMMSSZ" in result.stdout and not calls
    for bad in ({}, {"CONTENT_TYPES": str(tmp / "absent-types")}, {"CONTENT_TYPES": str(tmp / "empty-types")}):
        (tmp / "empty-types").write_text("")
        result, calls = run("restore", "target:penpot-restore", **bad)
        assert result.returncode == 3 and "CONTENT_TYPES" in result.stdout and not calls and not any(target.iterdir()), (bad, result.stdout)
    for line in ("image/png ab/cd/1\n", "image/png\t\n", "\tab/cd/1\n", "image/png\tab/cd/1\textra\n"):
        (tmp / "bad-types").write_text(line)
        result, calls = run("restore", "target:penpot-restore", CONTENT_TYPES=str(tmp / "bad-types"))
        assert result.returncode == 3 and "a line is not <type><TAB><path>" in result.stdout and not calls, (line, result.stdout)
    result, calls = run("restore", "target:penpot-restore", SOURCE="", **typed)
    assert result.returncode == 0 and tree(target) == tree(root / "current"), result.stdout
    # One upload per type present in current/ (the absent jpeg's path never listed), then the rest as it is.
    uploads = [(c[c.index("--header-upload") + 1] if "--header-upload" in c else None,
                Path(c[c.index("--files-from-raw") + 1]).name if "--files-from-raw" in c else None) for c in calls]
    assert [c[0] for c in calls] == ["copy"] * 3 and [u[0] for u in uploads] == ["Content-Type: image/png", "Content-Type: image/svg+xml", None], \
        (calls, result.stdout)
    restored = json.loads(target_types.read_text())
    assert restored["ab/cd/1"] == "image/png" and restored["bulk/10"] == "image/svg+xml" and "ef/3" not in restored, restored
    assert all(kind == "application/octet-stream" for path, kind in restored.items() if path not in ("ab/cd/1", "bulk/10")), restored
    assert "current: 2 objects with the type the database gives" in result.stdout, result.stdout
    stamps = sorted(d.name for d in (root / "removed").iterdir() if re.fullmatch(r"\d{4}-\d\d-\d\dT\d{6}Z", d.name))
    result, calls = run("restore", "target:penpot-restore", young, **typed)
    assert result.returncode == 0, result.stdout + result.stderr
    applied = list(dict.fromkeys(c[1].rsplit("/", 1)[1] for c in calls if "/removed/" in c[1]))
    assert applied == sorted((s for s in stamps if s >= young), reverse=True) and applied[-1] == young, (applied, stamps)
    assert (target / "ef/3").read_text() == "three", "the version the recovery point saw"
    assert json.loads(target_types.read_text())["ef/3"] == "image/svg+xml", "the point's version uploaded with its type too"
    # Init (review round 4, make penpot-assets-copy-init): the marker only into an empty directory whose filesystem is
    # the dataset's quota (within 1 %; here the scratch directory's own filesystem stands for the dataset); already
    # there, nothing written; another size (the parent dataset), a directory that holds anything, or no quota: refused.
    fresh = tmp / "fresh"
    fresh.mkdir()
    fs = os.statvfs(fresh)
    quota = fs.f_blocks * fs.f_frsize // 1024
    result, calls = run("init", COPY_ROOT=str(fresh), COPY_QUOTA_KIB=str(quota * 2))
    assert result.returncode == 3 and "not the dataset's quota" in result.stdout and not any(fresh.iterdir()) and not calls, result.stdout
    (fresh / "other").write_text("")
    result, _ = run("init", COPY_ROOT=str(fresh), COPY_QUOTA_KIB=str(quota))
    assert result.returncode == 3 and "is not empty" in result.stdout and not (fresh / marker).exists(), result.stdout
    (fresh / "other").unlink()
    assert run("init", COPY_ROOT=str(fresh))[0].returncode != 0 and not (fresh / marker).exists(), "no quota, no marker"
    result, _ = run("init", COPY_ROOT=str(tmp / "absent"), COPY_QUOTA_KIB=str(quota))
    assert result.returncode == 3 and "is not mounted" in result.stdout, result.stdout
    result, calls = run("init", COPY_ROOT=str(fresh), COPY_QUOTA_KIB=str(quota))
    assert result.returncode == 0 and (fresh / marker).is_file() and [p.name for p in fresh.iterdir()] == [marker] and not calls, result.stdout
    result, _ = run("init", COPY_ROOT=str(fresh), COPY_QUOTA_KIB=str(quota))
    assert result.returncode == 0 and "already in" in result.stdout, result.stdout
    for args in ((), ("unknown",)):
        assert run(*args)[0].returncode == 2


def synthetic_backend():
    """A backend Deployment in the shape chart 1.17.0 renders (names and references only, no value)."""
    ref = lambda name, key: {"valueFrom": {"secretKeyRef": {"name": name, "key": key}}}  # noqa: E731
    env = [{"name": "PENPOT_PUBLIC_URI", "value": "https://penpot.doku-lab.net"},
           {"name": "PENPOT_FLAGS", "value": "$PENPOT_FLAGS " + values()["config"]["flags"]},
           {"name": "PENPOT_SECRET_KEY", **ref("penpot-secrets", "secret-key")},
           {"name": "PENPOT_DATABASE_URI", **ref("penpot-database", "uri")},
           {"name": "PENPOT_REDIS_URI", **ref("penpot-valkey", "uri")},
           {"name": "PENPOT_OBJECTS_STORAGE_BACKEND", "value": "s3"},
           {"name": "PENPOT_OBJECTS_STORAGE_S3_BUCKET", "value": "penpot-assets"},
           {"name": "PENPOT_OBJECTS_STORAGE_S3_ACCESS_KEY_ID", **ref("penpot-s3", "access-key-id")},
           {"name": "PENPOT_OIDC_CLIENT_SECRET", **ref("penpot-oidc", "client-secret")}]
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "penpot-backend", "namespace": "penpot"},
            "spec": {"template": {"metadata": {"labels": {"app.kubernetes.io/name": "penpot-backend"}}, "spec": {
                "serviceAccountName": "penpot", "containers": [{"name": "penpot-backend", "image": "docker.io/penpotapp/backend:x",
                                                                 "env": env, "startupProbe": {"httpGet": {"path": "/readyz", "port": "http"}},
                                                                 "ports": [{"name": "http", "containerPort": 6060}]}],
                "volumes": [{"name": "app-data", "emptyDir": {}}]}}}}


def oneoff(mode, deployment, expect=0):
    result = subprocess.run([sys.executable, str(ONEOFF), mode], input=yaml.safe_dump(deployment), capture_output=True, text=True, timeout=60)
    assert result.returncode == expect, result.stderr
    return [d for d in yaml.safe_load_all(result.stdout) if d] if expect == 0 else result.stderr


def oneoff_workloads(backend=None):
    backend = backend or synthetic_backend()
    docs = oneoff("compat", backend)
    by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
    assert set(by) == {("Namespace", "penpot-compat"), ("Deployment", "penpot-valkey"), ("Service", "penpot-valkey"), ("Deployment", "penpot-compat-backend")}
    assert all(d["metadata"].get("namespace", "penpot-compat") == "penpot-compat" for d in docs), "everything in the disposable namespace"
    access_valkey = [d for d in load_all(DIR / "access.yaml") if d["kind"] == "Deployment"][0]
    assert by[("Deployment", "penpot-valkey")]["spec"]["template"] == access_valkey["spec"]["template"], "the Valkey Penpot runs on"
    spec = by[("Deployment", "penpot-compat-backend")]["spec"]["template"]["spec"]
    (container,) = spec["containers"]
    env = {e["name"]: e for e in container["env"]}
    assert env["PENPOT_OBJECTS_STORAGE_BACKEND"]["value"] == "fs" and not [n for n in env if n.startswith("PENPOT_OBJECTS_STORAGE_S3_")], "Garage untouched"
    assert env["PENPOT_DATABASE_URI"] == {"name": "PENPOT_DATABASE_URI", "valueFrom": {"secretKeyRef": {"name": "penpot-database", "key": "uri"}}}
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz" and spec["automountServiceAccountToken"] is False and "serviceAccountName" not in spec
    assert {"name": "app-data", "emptyDir": {}} in spec["volumes"]
    read = {e["valueFrom"]["secretKeyRef"]["name"] for e in container["env"] if "secretKeyRef" in e.get("valueFrom", {})}
    assert read <= {"penpot-secrets", "penpot-database", "penpot-valkey"} and {"penpot-database", "penpot-valkey"} <= read, \
        f"compat reads {read}: no Garage key, no OIDC client in the disposable namespace"
    assert "envFrom" not in container
    (pod,) = oneoff("admin", backend)
    assert pod["kind"] == "Pod" and pod["metadata"]["name"] == "penpot-admin-once" and pod["metadata"]["namespace"] == "penpot"
    assert pod["metadata"]["labels"] == {"app.kubernetes.io/instance": "penpot-oneoff", "app.kubernetes.io/name": "penpot-admin"}, \
        "outside the release: no Service sends traffic to it, the release-internal policy does not cover it"
    (container,) = pod["spec"]["containers"]
    flags = {e["name"]: e for e in container["env"]}["PENPOT_FLAGS"]["value"].split()
    assert {e["name"]: e for e in container["env"]}["PENPOT_PREPL_HOST"] == {"name": "PENPOT_PREPL_HOST", "value": "localhost"}
    assert "enable-prepl-server" in flags and pod["spec"]["restartPolicy"] == "Never" and "startupProbe" not in container
    for doc in docs + [pod]:
        for c in doc.get("spec", {}).get("template", {}).get("spec", doc.get("spec", {})).get("containers") or []:
            for item in c.get("env") or []:
                if SECRET_ENV.search(item["name"]) and item["name"] != "VALKEY_PASSWORD":
                    assert "value" not in item, f"{item['name']}: a value instead of a Secret reference"
    # Refusals: anything but one penpot-backend Deployment.
    assert "expected exactly one Deployment named penpot-backend" in oneoff("compat", {**backend, "metadata": {"name": "other"}}, expect=1)
    result = subprocess.run([sys.executable, str(ONEOFF), "drop"], input="", capture_output=True, text=True, timeout=60)
    assert result.returncode == 2


def provenance(values_text):
    chart = application()["spec"]["sources"][0]
    return {"chart": f"{chart['chart']} {chart['targetRevision']} {chart['repoURL']}",
            "values.yaml sha256": hashlib.sha256(values_text.encode()).hexdigest()}


def render_live():
    """The pinned chart rendered by helm with our values (raw text); None, with one SKIPPED line, where it cannot."""
    chart = application()["spec"]["sources"][0]
    try:
        return template(["penpot", chart["chart"], "--repo", chart["repoURL"], "--version", chart["targetRevision"],
                         "--namespace", "penpot", "-f", str(DIR / "values.yaml")])
    except ChartUnavailable as reason:
        print(f"SKIPPED: the live chart rendering ({reason}): the committed rendering ({FIXTURE.relative_to(ROOT)}) "
              "was checked instead; where helm is, it must equal the live one")
        return None


def fixture_text(raw, values_text):
    origin = yaml.safe_dump({"provenance": provenance(values_text)}, sort_keys=False)
    docs = [d for d in yaml.safe_load_all(raw) if d]
    return ("# Written by `make penpot-render` (tests/penpot.py --write-fixture): the pinned chart rendered by helm with\n"
            "# services/penpot/values.yaml. Never edited by hand.\n" + origin + "---\n" + yaml.safe_dump_all(docs, sort_keys=True))


def write_fixture():
    raw = render_live()
    assert raw is not None, "helm and the chart download are needed to render"
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(fixture_text(raw, (DIR / "values.yaml").read_text()))
    print(f"wrote {FIXTURE.relative_to(ROOT)}")


def fixture():
    """The committed rendering: from the current values and chart pin, and equal to a live rendering where helm is."""
    assert FIXTURE.exists(), (f"{FIXTURE.relative_to(ROOT)} is missing: the chart rendered with the chosen values is a condition "
                              "before deployment (#695); write it with `make penpot-render` (helm, the chart download, no cluster)")
    head, *docs = [d for d in yaml.safe_load_all(FIXTURE.read_text()) if d]
    expected = provenance((DIR / "values.yaml").read_text())
    stale = [k for k in expected if head["provenance"].get(k) != expected[k]]
    assert not stale, f"{FIXTURE.relative_to(ROOT)} was rendered from another {', '.join(stale)}: render again with `make penpot-render`"
    raw = render_live()
    if raw is not None:
        live = [d for d in yaml.safe_load_all(raw) if d]
        assert sorted(json.dumps(d, sort_keys=True) for d in live) == sorted(json.dumps(d, sort_keys=True) for d in docs), \
            "the live rendering differs from the committed one: render again with `make penpot-render`"
    return docs


def check_rendered(docs, data):
    kinds = {(d["kind"], d["metadata"]["name"]) for d in docs}
    deployments = {n for k, n in kinds if k == "Deployment"}
    assert deployments == {"penpot-backend", "penpot-frontend", "penpot-exporter", "penpot-mcp", "penpot-admin-console"}, deployments
    assert not {k for k, _ in kinds} & {"PersistentVolumeClaim", "Ingress", "HTTPRoute", "Route", "Secret", "StatefulSet"}, kinds
    by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
    assert by[("Deployment", "penpot-admin-console")]["spec"]["replicas"] == 0
    assert ("Service", "penpot") in kinds and ("Service", "penpot-backend") in kinds and ("Service", "penpot-mcp") in kinds
    images = {}
    for name in deployments:
        spec = by[("Deployment", name)]["spec"]["template"]["spec"]
        for container in spec["containers"]:
            images[name] = container["image"]
            assert container["resources"]["requests"] and container["resources"]["limits"], f"{name}: requests and limits"
            for item in container.get("env") or []:
                if SECRET_ENV.search(item["name"]):
                    assert "valueFrom" in item, f"{name}: {item['name']} is a literal, not a Secret reference"
        assert not any("persistentVolumeClaim" in v for v in spec.get("volumes") or []), f"{name}: a PVC"
    for key, image in COMPONENTS.items():
        assert images[f"penpot-{image}"] == f"docker.io/penpotapp/{image}:{data[key]['image']['tag']}", key
    frontend = {e["name"]: e.get("value") for e in by[("Deployment", "penpot-frontend")]["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert "PENPOT_MCP_URI" in frontend and "PENPOT_MCP_URI_WS" in frontend, "the frontend proxies /mcp/stream and /mcp/ws"
    assert "PENPOT_SSRF_ALLOWED_HOSTS" not in frontend, "backend settings stay on the backend"
    backend = {e["name"]: e for e in by[("Deployment", "penpot-backend")]["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert backend["PENPOT_SSRF_ALLOWED_HOSTS"]["value"] == "auth.doku-lab.net" and backend["PENPOT_TELEMETRY_ENABLED"]["value"] == "false"
    assert backend["PENPOT_DATABASE_URI"]["valueFrom"]["secretKeyRef"] == {"name": "penpot-database", "key": "uri"}
    assert backend["PENPOT_OIDC_BASE_URI"]["value"] == "https://auth.doku-lab.net/application/o/penpot/"
    assert "PENPOT_OIDC_ROLES" not in backend and "PENPOT_OIDC_ROLES_ATTR" not in backend, "no role check of Penpot's own"
    mcp = {e["name"]: e for e in by[("Deployment", "penpot-mcp")]["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert mcp["PENPOT_MCP_REDIS_URI"]["valueFrom"]["secretKeyRef"] == {"name": "penpot-valkey", "key": "uri"}
    # scripts/penpot-oneoff.py on the real rendering, too.
    oneoff_workloads(by[("Deployment", "penpot-backend")])


def slug(heading):
    """The anchor a Markdown heading gets (GitHub's and Wiki.js's rule for these headings)."""
    return re.sub(r"[^a-z0-9 _-]", "", heading.strip().lower()).replace(" ", "-")


def onboarding_guide():
    """#684: the project onboarding guide's links resolve (files and anchors), the Penpot guide links it, and its Claude
    Code entry references the key from the environment instead of holding one."""
    guides = ROOT / "docs/guides"
    path = guides / "penpot-project-onboarding.md"
    text = path.read_text()
    assert re.search(r"^id: GUIDE-penpot-project-onboarding$", text, re.M)
    anchors = lambda p: {slug(h) for h in re.findall(r"^#+ (.+)$", p.read_text(), re.M)}  # noqa: E731
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    assert links, "the guide links its sources"
    for link in links:
        if re.match(r"[a-z][a-z0-9+.-]*:", link):
            continue
        target, _, anchor = link.partition("#")
        file = (guides / target).resolve() if target else path
        assert file.is_file(), f"{link}: no file"
        assert not anchor or anchor in anchors(file), f"{link}: no heading #{anchor} in {file.name}"
    assert "](penpot-project-onboarding.md)" in (guides / "penpot.md").read_text(), "the Penpot guide links the onboarding"
    entry = json.loads(re.search(r"```json\n(.*?)```", text, re.S).group(1))["mcpServers"]["penpot"]
    assert entry["type"] == "http" and entry["url"] == "https://penpot.doku-lab.net/mcp/stream", entry
    assert entry["headers"] == {"Authorization": "Bearer ${PENPOT_MCP_KEY}"}, "the key comes from the environment"
    # The command-line form keeps the variable unexpanded (single quotes): double quotes would store the value.
    adds = re.findall(r"claude mcp add [^`]*", text)
    assert adds and all("--scope project" in c and "'Authorization: Bearer ${PENPOT_MCP_KEY}'" in c for c in adds), adds
    assert not re.search(r"Bearer (?!\$\{PENPOT_MCP_KEY\})", text), "no key value in the guide"


def main():
    onboarding_guide()
    data = pins()
    requests = configuration(data)
    valkey = access()
    # The placement declares what the rendering requests (services/scheduling/placement.yaml; tests/node-placement.py
    # recomputes it from the rendering where helm is).
    mib = lambda q: int(q[:-2]) * (1024 if q.endswith("Gi") else 1)  # noqa: E731
    declared = yaml.safe_load((ROOT / "services/scheduling/placement.yaml").read_text())["applications"]["penpot"]
    assert declared["slot"] == "compute" and declared["requests_mib"] == sum(mib(q) for q in requests.values()) + mib(valkey)
    make_targets(data)
    assets_copy()
    oneoff_workloads()
    check_rendered(fixture(), data)
    print("PASS: Penpot pinned (chart 1.17.0, five images of 2.20.0 by digest), values as #682 and #695 specify (registration "
          "closed, Authentik OIDC, local administrator, admin console off, no SMTP, MCP on), shared PostgreSQL over TLS, "
          "Garage, own Valkey, no credential in Git, the Secrets written from the environment only, guarded targets, "
          "the one-off workloads, the committed rendering (five Deployments, no PVC, no credential), and the project "
          "onboarding guide (links, the key read from the environment)")


if __name__ == "__main__":
    write_fixture() if sys.argv[1:] == ["--write-fixture"] else main()
