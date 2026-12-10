#!/usr/bin/env python3
"""OpenProject Community Edition (TASK-092): pins, values, route, data services, secrets wiring, the Homepage card,
monitoring and the Make targets, offline; `make openproject-secrets` against a stand-in kubectl (values never on a
command line or in the output); then the pinned chart rendered with our values where helm and the chart download are
available. The rendering is also committed (tests/fixtures/openproject/rendered.yaml, written by
`make openproject-render`): its header names the chart version, the image pins and the SHA-256 of values.yaml it was
rendered from, the rendered checks run on it everywhere, the test fails when the header no longer matches, and where
helm is present the live rendering must equal it (a SKIPPED line otherwise).

No cluster, no secret store, no loopback listener, no harness; standard library and PyYAML.
"""
import hashlib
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

sys.path.append(str(Path(__file__).resolve().parents[1] / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/openproject"
HOST = "openproject.doku-lab.net"
NAMESPACE = "openproject"
DATABASE = "192.168.0.60"
CLUSTER = "192.168.0.45"
BUCKET = "openproject-attachments"
S3_HOST = "s3.doku-lab.net"
# The Secrets `make openproject-secrets` writes -> their keys (the chart reads exactly these names).
SECRETS = {
    "openproject-secret-key-base": {"secret-key-base"},
    "openproject-database": {"password"},
    "openproject-s3-credentials": {"OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID", "OPENPROJECT_FOG_CREDENTIALS_AWS__SECRET__ACCESS__KEY"},
    "openproject-seed-admin": {"OPENPROJECT_SEED_ADMIN_USER_PASSWORD", "OPENPROJECT_SEED_LDAP_AUTHENTIK_BINDPASSWORD",
                               "OPENPROJECT_SEED_LDAP_AUTHENTIK_TLS__CERTIFICATE"},
}
# The LDAP connection (EnvData::LdapSeeder at v18.0.1): the keys it accepts, and the Authentik side it must match.
LDAP_PREFIX = "OPENPROJECT_SEED_LDAP_AUTHENTIK_"
LDAP_KEYS = {"host", "port", "security", "tls_verify", "tls_certificate", "sync_users", "filter", "basedn", "binduser", "bindpassword",
             "login_mapping", "firstname_mapping", "lastname_mapping", "mail_mapping", "admin_mapping", "groupfilter"}
LDAP_BASE = "dc=ldap,dc=doku-lab,dc=net"
IDENTITY_VM = "192.168.0.54"
# The chart's own Secrets: settings only, no credential (the inline admin password "admin" is overridden, see below).
CHART_SECRETS = {"openproject-core", "openproject-s3", "openproject-memcached", "openproject-environment"}
# Every Secret chart 15.0.0 can render, whatever the values (templates/secret_*.yaml; release name openproject).
CHART_SECRETS_ANY = {f"openproject-{n}" for n in ("core", "s3", "memcached", "environment", "oidc", "cron-environment", "backup")} | {
    "secret-key-base-auto-generated", "hocuspocus-secret-auto-generated", "rustfs-credentials-auto-generated",
    "backup-kopia-password-auto-generated", "openproject-postgresql-auto-generated"}
assert CHART_SECRETS <= CHART_SECRETS_ANY and not set(SECRETS) & CHART_SECRETS_ANY, \
    "a Secret the chart can render is never also written by make (two writers: Argo CD would overwrite it)"
FIXTURE = ROOT / "tests/fixtures/openproject/rendered.yaml"
PINNED = re.compile(r"\d+\.\d+(\.\d+)?(-[a-z0-9.]+)?@sha256:[0-9a-f]{64}")
SYNTHETIC = {  # shapes of the real values (scripts/ensure-secrets.py, Garage's keys), not values
    "OPENPROJECT_SECRET_KEY_BASE": "a1" * 32, "OPENPROJECT_ADMIN_PASSWORD": "Aa1-" + "b2" * 32, "PG_APP_OPENPROJECT_PASSWORD": "c3" * 32,
    "OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID": "GK" + "d4" * 12, "OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY": "e5" * 32,
    "LDAP_OPENPROJECT_BIND_PASSWORD": "f6" * 32,
}
# Download failures only (no network, the repository refusing); any other helm error fails the test.
UNREACHABLE = re.compile(r"no such host|dial tcp|connection refused|i/o timeout|network is unreachable|failed to do request|"
                         r"looks like .* is not a valid chart repository|could not be retrieved|"
                         r"temporary failure in name resolution|TLS handshake timeout", re.I)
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
    match = re.fullmatch(r"(\d+)(Mi|Gi)", str(quantity))
    assert match, quantity
    return int(match.group(1)) * (1024 if match.group(2) == "Gi" else 1)


def millicores(quantity):
    text = str(quantity)
    return int(text[:-1]) if text.endswith("m") else int(float(text) * 1000)


def values():
    return yaml.safe_load((DIR / "values.yaml").read_text())


def application():
    (app,) = [d for d in yaml.safe_load_all((ROOT / "services/argocd/apps/openproject.yaml").read_text()) if d]
    return app


def pins():
    """The chart at a pinned release from its repository, every image by tag and digest, Renovate can read both."""
    app = application()
    chart, ref, manifests = app["spec"]["sources"]
    assert (chart["repoURL"], chart["chart"], chart["targetRevision"]) == (make_var("OPENPROJECT_REPO"), "openproject", make_var("OPENPROJECT_CHART_VERSION"))
    assert re.fullmatch(r"\d+\.\d+\.\d+", chart["targetRevision"]) and chart["helm"]["releaseName"] == "openproject"
    assert chart["helm"]["valueFiles"] == ["$values/services/openproject/values.yaml"] and ref["ref"] == "values"
    assert manifests["path"] == "services/openproject" and manifests["directory"] == {"include": "access.yaml"}
    assert app["spec"]["destination"]["namespace"] == NAMESPACE and app["spec"]["project"] == "platform"
    assert app["spec"]["syncPolicy"]["automated"] == {"prune": False, "selfHeal": True}, "nothing is deleted automatically"
    assert app["spec"]["syncPolicy"]["retry"] == {"limit": 3, "backoff": {"duration": "30s", "factor": 2, "maxDuration": "5m"}}, \
        "a failed seeder is retried: automated sync never retries the same revision by itself"
    data = values()
    image = data["image"]
    assert (image["registry"], image["repository"]) == ("docker.io", "openproject/openproject")
    assert re.fullmatch(r"\d+\.\d+\.\d+-slim@sha256:[0-9a-f]{64}", image["tag"]), "a release of the slim image, by tag and digest"
    assert not image.get("sha256"), "with sha256 the chart drops the tag (and Renovate would move one without the other)"
    tags = []

    def walk(node, path):
        if isinstance(node, dict):
            if "tag" in node and "repository" in node:
                tags.append((path, node))
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else key)

    walk(data, "")
    assert {p for p, _ in tags} == {"image", "dbInit.image", "memcached.image"}, tags
    for path, node in tags:
        assert PINNED.fullmatch(str(node["tag"])), f"{path}: tag and digest, never a floating tag"
        assert not re.search(r"latest|rc|nightly|dev", str(node["tag"]).split("@")[0]), f"{path}: a release"
        assert node.get("imagePullPolicy") == "IfNotPresent", f"{path}: a digest never changes"
        assert not node.get("sha256"), path
    # Renovate: the argocd manager reads services/argocd/apps, helm-values reads **/values.yaml (tag@digest together).
    renovate = json.loads((ROOT / "renovate.json").read_text())
    assert re.search(renovate["argocd"]["managerFilePatterns"][0].strip("/"), "services/argocd/apps/openproject.yaml")
    (plain,) = [r for r in renovate["packageRules"] if r.get("matchManagers") == ["kubernetes"]]
    assert "**/values.yaml" in plain["matchFileNames"], "values files belong to the helm-values manager"
    return data


def data_services(data):
    """External PostgreSQL with its extensions, attachments on Garage, the memcached exception; nothing else bundled."""
    database = data["postgresql"]
    assert database["bundled"] is False and database["connection"] == {"host": DATABASE, "port": 5432}
    assert database["auth"] == {"username": "openproject", "database": "openproject", "existingSecret": "openproject-database",
                                "secretKeys": {"userPasswordKey": "password"}}, "the password only by reference"
    assert database["options"] == {"sslmode": "require"}, "encrypted like every client of the cluster"
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    (entry,) = [a for a in apps if a["name"] == "openproject"]
    assert entry["extensions"] == [{"name": n, "schema": "pg_catalog"} for n in ("pg_trgm", "btree_gist", "unaccent")]
    assert data["environment"]["OPENPROJECT_SKIP_OPTIONAL_MIGRATIONS"] == "true", "no pgvector on the cluster"
    s3 = data["s3"]
    assert s3 == {"enabled": True, "auth": {"existingSecret": "openproject-s3-credentials"}, "region": "garage", "bucketName": BUCKET,
                  "endpoint": f"https://{S3_HOST}", "host": S3_HOST, "port": 443, "pathStyle": True, "signatureVersion": 4,
                  "useIamProfile": False, "enableSignatureV4Streaming": False, "directUploads": False}, s3
    assert data["persistence"]["enabled"] is False and data["rustfs"]["bundled"] is False, "no volume, no bundled object store"
    environment = data["environment"]
    assert environment["OPENPROJECT_REMOTE__STORAGE__DOWNLOAD__HOST"] == S3_HOST == environment["OPENPROJECT_REMOTE__STORAGE__UPLOAD__HOST"]
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    assert buckets["keys"][BUCKET] == {"store": "/openproject"}
    assert buckets["buckets"][BUCKET]["grants"] == {BUCKET: ["read", "write"]}
    assert buckets["buckets"][BUCKET]["cors"] == [{"origins": [f"https://{HOST}"], "methods": ["GET", "HEAD"], "max_age": 3600}]
    assert sum(BUCKET in b["grants"] for b in buckets["buckets"].values()) == 1, "its key reaches its bucket only"
    assert data["memcached"]["bundled"] is True and data["openproject"]["cache"]["store"] == "memcache"
    exceptions = yaml.safe_load((ROOT / "services/data-services-exceptions.yaml").read_text())["exceptions"]
    assert [e["component"] for e in exceptions if e["service"] == "openproject"] == ["memcached"], "the one bundled data service"
    assert data["cron"]["enabled"] is False and data["backup"]["enabled"] is False
    assert data["hocuspocus"]["enabled"] is False and data["openproject"]["realtime_collaboration"]["enabled"] is False, "both switches"
    assert data["ingress"]["enabled"] is False and data["metrics"]["enabled"] is False
    assert data["serviceAccount"] == {"create": False}, "the account is access.yaml's, without a token"
    assert "service" not in data, "the chart's Service (openproject:8080) is what the route names"


def secrets_by_reference(data):
    """Every secret is an existing Secret; none of the chart's lookup-based values is used; sign-in is local only."""
    op = data["openproject"]
    assert op["secretKeyBase"] == {"existingSecret": "openproject-secret-key-base", "secretKey": "secret-key-base"}
    assert op["extraEnvVarsSecret"] == "openproject-seed-admin"
    admin = op["admin_user"]
    assert "password" not in admin and admin["secret"] == "" and "secretKeys" not in admin, "never through admin_user.password or .secret"
    assert admin["password_reset"] == "false" and admin["mail"].endswith(".invalid"), "no real person's address"
    assert op["oidc"] == {"enabled": False}, "no OpenID Connect: an Enterprise feature (docs/guides/openproject.md)"
    assert "auth" not in data["hocuspocus"], "hocuspocus is off: no secret for it"
    environment = data["environment"]
    assert not [k for k in environment if re.search(r"PASSWORD|SECRET|TOKEN|KEY__ID|ACCESS__KEY|SECRET_KEY_BASE", k)], "no credential in values"
    assert environment["OPENPROJECT_SELF__REGISTRATION"] == "0", "0 is disabled (Setting::SelfRegistration, v18.0.1)"
    assert environment["OPENPROJECT_LOGIN__REQUIRED"] == "true"
    text = "".join(p.read_text() for p in DIR.rglob("*") if p.is_file())
    assert not re.search(r"OPENID__CONNECT|OPENPROJECT_SAML|ENTERPRISE_TOKEN|OMNIAUTH", text), "no provider seeded around the licence"
    assert data["seederJob"]["annotations"] == {"argocd.argoproj.io/hook": "Sync", "argocd.argoproj.io/hook-delete-policy": "BeforeHookCreation"}, \
        "the seeder as a Sync hook, recreated at each sync (a PreSync hook would wait for the chart's Secrets forever)"
    ldap_connection(environment)


def ldap_connection(environment):
    """Sign-in with the Authentik identity over LDAPS: verified TLS to the identity VM's outpost, members of one group,
    accounts created at the first sign-in, the administrator flag from Authentik; secrets from the Secret, not values."""
    ldap = {k[len(LDAP_PREFIX):].replace("__", "\0").replace("_", ".").replace("\0", "_").lower(): v
            for k, v in environment.items() if k.startswith(LDAP_PREFIX)}
    assert not [k for k in environment if k.startswith("OPENPROJECT_SEED_LDAP_") and not k.startswith(LDAP_PREFIX)], "one connection"
    assert set(ldap) <= LDAP_KEYS, f"keys the seeder refuses: {set(ldap) - LDAP_KEYS}"
    secret_keys = {k[len(LDAP_PREFIX):].lower().replace("__", "_") for k in SECRETS["openproject-seed-admin"] if k.startswith(LDAP_PREFIX)}
    assert secret_keys == {"bindpassword", "tls_certificate"} and not secret_keys & set(ldap), "password and certificate from the Secret only"
    assert set(ldap) | secret_keys == LDAP_KEYS - {"groupfilter"}, "every key set: no default of the seeder decides (no group sync: Enterprise)"
    assert all(isinstance(v, str) for v in ldap.values()), "string values (seed_ldap: string_values)"
    assert (ldap["host"], ldap["port"], ldap["security"], ldap["tls_verify"]) == (IDENTITY_VM, "6636", "simple_tls", "true"), "LDAPS, verified"
    assert ldap["binduser"] == f"cn=openproject-ldap-bind,ou=users,{LDAP_BASE}" and ldap["basedn"] == f"ou=users,{LDAP_BASE}"
    assert ldap["filter"] == f"(memberOf=cn=openproject-users,ou=groups,{LDAP_BASE})", "members of one group only"
    assert ldap["sync_users"] == "true", "on-the-fly registration: the account is created at the first sign-in"
    assert (ldap["login_mapping"], ldap["firstname_mapping"], ldap["lastname_mapping"], ldap["mail_mapping"], ldap["admin_mapping"]) == \
        ("cn", "displayName", "sn", "mail", "ak-superuser"), "attributes the outpost serves (internal/outpost/ldap/entries.go)"
    assert all(len(ldap[k]) <= 30 for k in ldap if k.endswith("_mapping")), "LdapAuthSource limits attribute names to 30 characters"
    # The Authentik side names the same group, bind account, base and port.
    blueprint = (ROOT / "services/authentik/blueprints/homelab-openproject.yaml").read_text()
    for needle in ("{name: openproject-users}", "{username: openproject-ldap-bind}", f"base_dn: {LDAP_BASE}"):
        assert needle in blueprint, needle
    role = yaml.safe_load((ROOT / "ansible/roles/authentik/defaults/main.yml").read_text())
    assert (role["authentik_ldap_address"], str(role["authentik_ldap_port"])) == (ldap["host"], ldap["port"])
    assert environment["OPENPROJECT_SELF__REGISTRATION"] == "0", "LDAP creates accounts; nobody registers"


def resources(data):
    """Requests and limits for every component; one web and one worker replica; the sum fits the cluster's headroom."""
    components = {"web": data["resources"], "worker": data["workers"]["default"]["resources"], "memcached": data["memcached"]["resources"],
                  "seeder": data["seederJob"]["resources"], "init": data["appInit"]["resources"], "db-init": data["dbInit"]["resources"]}
    for name, block in components.items():
        assert {"cpu", "memory"} <= set(block["requests"]) and "memory" in block["limits"], name
        assert mebibytes(block["requests"]["memory"]) <= mebibytes(block["limits"]["memory"]), name
        if "cpu" in block["limits"]:
            assert millicores(block["requests"]["cpu"]) <= millicores(block["limits"]["cpu"]), name
    for owner in (data, data["workers"]["default"], data["memcached"], data["seederJob"], data["appInit"], data["dbInit"]):
        assert owner["resourcesPreset"] == "none", "explicit resources, no preset"
    assert data["replicaCount"] == 1 and data["workers"]["default"]["replicaCount"] == 1 and data["workers"]["default"]["maxThreads"] == 4
    running = sum(mebibytes(components[n]["requests"]["memory"]) for n in ("web", "worker", "memcached"))
    assert running <= 2560, f"{running} MiB requested by the running pods: the cluster has about 11 GiB free across three servers"
    op = data["openproject"]
    assert op["useTmpVolumes"] is True and op["tmpVolumesStorageClassName"] == "local-path" and op["tmpVolumesStorage"] == "1Gi", \
        "the node's disk, released with the pod; never nvme-shared (Retain)"


def route_and_integrations():
    docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d}
    assert set(docs) == {("Namespace", NAMESPACE), ("ServiceAccount", "openproject"), ("Middleware", "admin-lan"), ("IngressRoute", "openproject"),
                         ("NetworkPolicy", "default-deny-ingress"), ("NetworkPolicy", "clients-to-cache"), ("NetworkPolicy", "traefik-to-web")}
    account = docs[("ServiceAccount", "openproject")]
    assert account["metadata"]["namespace"] == NAMESPACE and account["automountServiceAccountToken"] is False, "no pod gets a token"
    assert docs[("Middleware", "admin-lan")]["spec"]["ipAllowList"]["sourceRange"] == ["192.168.0.0/24", "10.42.0.0/16"]
    route = docs[("IngressRoute", "openproject")]["spec"]
    (rule,) = route["routes"]
    assert route["entryPoints"] == ["websecure"] and route["tls"] == {}, "the wildcard certificate of Traefik's default store"
    assert rule["match"] == f"Host(`{HOST}`)" and rule["middlewares"] == [{"name": "admin-lan"}], "LAN only, no forward authentication"
    assert rule["services"] == [{"name": "openproject", "port": 8080}]
    dns = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert dns[HOST] == CLUSTER, "Traefik in k3s is the front door of an application in k3s (ADR-020)"
    project = (ROOT / "services/argocd/access.yaml").read_text()
    assert "    - https://charts.openproject.org\n" in project and "namespace: openproject}" in project
    # Homepage card with its status line, the probe and the alerts.
    groups = yaml.safe_load((ROOT / "services/homepage/config/services.yaml").read_text())
    cards = {card[name]["id"]: dict(card[name], name=name) for group in groups for entries in group.values() for card in entries for name in card}
    card = cards["openproject-service"]
    assert (card["name"], card["href"], card["icon"]) == ("OpenProject", f"https://{HOST}", "openproject.png") and card["description"]
    assert '"openproject-service": "openproject"' in (ROOT / "services/homepage/config/custom.js").read_text()
    sources = json.loads((ROOT / "services/homepage/metrics/sources.json").read_text())["services"]
    assert sources["openproject"]["url"] == f"https://{HOST}/health_checks/default"
    alloy = (ROOT / "services/observability/infrastructure.alloy").read_text()
    assert re.search(r'name\s+= "openproject"\n\s+address = "https://openproject\.doku-lab\.net/health_checks/default"', alloy)
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"] for r in g["rules"]}
    assert 'deployment="openproject-worker-default"' in rules["OpenProjectWorkerUnavailable"]["expr"]
    assert 'job_name=~"openproject-seeder-.+"' in rules["OpenProjectSeederFailed"]["expr"]
    assert "whether or not anything was fixed" in rules["OpenProjectSeederFailed"]["annotations"]["summary"], "the Job's time-to-live ends it"
    # ADR-017's exception is recorded where the Authentik test reads it.
    assert re.search(r'^    "openproject": \("docs/guides/openproject\.md", "services/openproject",', (ROOT / "tests/authentik.py").read_text(), re.M)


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
    env_files = [a.split("=", 1)[1] for a in args if a.startswith("--from-env-file=")]
    files = [a.split("=", 1)[1].split("=", 1) for a in args if a.startswith("--from-file=")]
    assert len(env_files) + bool(files) == 1, "kubectl refuses --from-env-file combined with --from-file"
    data = dict(line.split("=", 1) for source in env_files for line in open(source).read().splitlines() if line)
    data.update({key: open(path).read() for key, path in files})
    print(json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": name}, "stringData": data}))
'''


def make_targets():
    """Each mutating target behind its approval; openproject-secrets against a stand-in kubectl."""
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/nonexistent")}
    for target, guard in (("openproject-secrets-init", "OPENPROJECT_SECRETS_INIT_APPROVED"), ("openproject-secrets", "OPENPROJECT_SECRETS_APPROVED"),
                          ("openproject-deploy", "OPENPROJECT_DEPLOY_APPROVED"), ("argocd-access", "ARGOCD_ACCESS_APPROVED")):
        assert f'test "$({guard})" = yes' in recipe(target), target
        refused = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), target], capture_output=True, text=True, env=base)
        assert refused.returncode != 0 and "Approve" in refused.stderr and guard in refused.stderr, target
    init = recipe("openproject-secrets-init")
    assert "scripts/ensure-secrets.py /postgresql PG_APP_OPENPROJECT_PASSWORD" in init
    assert "scripts/ensure-secrets.py /openproject OPENPROJECT_SECRET_KEY_BASE" in init
    assert "scripts/ensure-secrets.py --mixed /openproject OPENPROJECT_ADMIN_PASSWORD" in init, "OpenProject's default password rules"
    deploy = recipe("openproject-deploy")
    assert "openproject-secrets OPENPROJECT_SECRETS_APPROVED=yes" in deploy and "apply -f services/argocd/apps/openproject.yaml" in deploy
    assert "helm " not in deploy and "ARGOCD_WAIT,openproject" in deploy
    status = recipe("openproject-status")
    assert "secret" not in status.lower() and " delete " not in status and " apply " not in status, "read-only"
    assert "/health_checks/default" in status and "/mcp" in status
    assert status.count("curl ") == status.count("curl -sS --max-time 15 ") == 2, "a status never hangs on an unanswered request"
    assert "tests/openproject.py" in recipe("openproject-check")
    order = re.search(r"Order of a first installation.*?: (.*?)\.\n# ─", (ROOT / "Makefile").read_text(), re.S).group(1)
    named = re.findall(r"[a-z]+(?:-[a-z]+)+", order)
    assert named[:7] == ["openproject-check", "openproject-secrets-init", "postgresql-configure", "garage-buckets-apply", "dns-configure",
                         "argocd-access", "openproject-deploy"], named
    guide = (ROOT / "docs/guides/openproject.md").read_text()
    steps = guide[guide.index("## Deployment"):guide.index("## Live checklist")]
    assert [steps.index(f"make {t}") for t in named[:7]] == sorted(steps.index(f"make {t}") for t in named[:7]), "the guide's order"
    assert recipe("openproject-render").strip() == "$(VENV)/bin/python tests/openproject.py --write-fixture", "only helm template: no cluster"
    inputs = re.search(r"^OPENPROJECT_SECRET_INPUTS := ((?:.*\\\n)*.*)$", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert set(inputs.replace("\\", " ").split()) == set(SYNTHETIC), inputs

    with tempfile.TemporaryDirectory(prefix="openproject-test-") as tmp:
        kubectl = Path(tmp) / "kubectl"
        kubectl.write_text(f"#!{sys.executable}\n" + FAKE_KUBECTL)
        kubectl.chmod(kubectl.stat().st_mode | stat.S_IXUSR)
        log, argv = Path(tmp) / "applied.jsonl", Path(tmp) / "argv.jsonl"

        allowed = {"FAKE_PROJECT_REPOS": f"https://charts.example {make_var('OPENPROJECT_REPO')}", "FAKE_PROJECT_NAMESPACES": "wiki openproject"}
        # The LDAP outpost's certificate as make authentik-deploy copies it (public; a stand-in body here).
        certificate = Path(tmp) / "openproject-ldap.crt"
        certificate.write_text("-----BEGIN CERTIFICATE-----\nc3RhbmQtaW4=\n-----END CERTIFICATE-----\n")
        allowed["OPENPROJECT_LDAP_CERTIFICATE"] = str(certificate)

        def run(extra, target="openproject-secrets"):
            for path in (log, argv):
                if path.exists():
                    path.unlink()
            env = {**base, **SYNTHETIC, "PATH": f"{tmp}:{base['PATH']}", "FAKE_KUBECTL_LOG": str(log), "FAKE_KUBECTL_ARGV": str(argv),
                   "OPENPROJECT_SECRETS_APPROVED": "yes", **allowed, **extra}
            env = {k: v for k, v in env.items() if v is not None}
            # The capacity preflight (scripts/run-preflight.py, TASK-130; tests/run-preflight.py) reads Alertmanager and
            # VictoriaMetrics: replaced here, so that nothing leaves this machine.
            result = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), target, "RUN_PREFLIGHT=echo preflight: ok, stubbed"],
                                capture_output=True, text=True, env=env,
                                stdin=subprocess.DEVNULL, timeout=60)
            applied = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            lines = argv.read_text() if argv.exists() else ""
            return result, applied, lines

        result, applied, lines = run({})
        assert result.returncode == 0, result.stderr
        objects = [yaml.safe_load(a["stdin"]) for a in applied]
        written = {o["metadata"]["name"]: o["stringData"] for o in objects if o["kind"] == "Secret"}
        assert {name: set(data) for name, data in written.items()} == SECRETS, written
        assert written["openproject-secret-key-base"]["secret-key-base"] == SYNTHETIC["OPENPROJECT_SECRET_KEY_BASE"]
        assert written["openproject-database"]["password"] == SYNTHETIC["PG_APP_OPENPROJECT_PASSWORD"]
        assert written["openproject-seed-admin"] == {
            "OPENPROJECT_SEED_ADMIN_USER_PASSWORD": SYNTHETIC["OPENPROJECT_ADMIN_PASSWORD"],
            "OPENPROJECT_SEED_LDAP_AUTHENTIK_BINDPASSWORD": SYNTHETIC["LDAP_OPENPROJECT_BIND_PASSWORD"],
            "OPENPROJECT_SEED_LDAP_AUTHENTIK_TLS__CERTIFICATE": certificate.read_text()}, "exact values: no newline added to a password"
        assert written["openproject-s3-credentials"] == {"OPENPROJECT_FOG_CREDENTIALS_AWS__ACCESS__KEY__ID": SYNTHETIC["OPENPROJECT_ATTACHMENTS_ACCESS_KEY_ID"],
                                             "OPENPROJECT_FOG_CREDENTIALS_AWS__SECRET__ACCESS__KEY": SYNTHETIC["OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY"]}
        assert all("--context" in a["args"] and "doku-lab" in a["args"] for a in applied)
        assert all(a["args"][a["args"].index("-n") + 1] == NAMESPACE for a in applied if "-n" in a["args"])
        for value in SYNTHETIC.values():
            assert value not in result.stdout + result.stderr, "a value is never printed"
            assert value not in lines, "a value is never on a command line"
        assert result.stdout.strip().endswith("secrets openproject-secret-key-base openproject-database openproject-s3-credentials openproject-seed-admin applied")
        # A missing input stops the target before anything is applied, naming it; so does a value that is not plain.
        result, applied, _ = run({"OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY": None})
        assert result.returncode != 0 and "OPENPROJECT_ATTACHMENTS_SECRET_ACCESS_KEY" in result.stderr and not applied
        result, applied, _ = run({"OPENPROJECT_ADMIN_PASSWORD": "has space%s"})
        assert result.returncode != 0 and "OPENPROJECT_ADMIN_PASSWORD" in result.stderr and not applied
        assert "has space" not in result.stderr
        # Without the outpost's certificate nothing is applied: OpenProject could not verify the LDAP server.
        result, applied, _ = run({"OPENPROJECT_LDAP_CERTIFICATE": str(Path(tmp) / "missing.crt")})
        assert result.returncode != 0 and "make authentik-deploy copies it" in result.stderr and not applied
        # Argo CD's project: argocd-access applies that one file; openproject-deploy refuses, before writing anything,
        # while the project does not allow the chart repository and the namespace.
        result, applied, _ = run({"ARGOCD_ACCESS_APPROVED": "yes"}, "argocd-access")
        assert result.returncode == 0 and [a["args"] for a in applied] == [["--context", "doku-lab", "apply", "-f", "services/argocd/access.yaml"]], applied
        for missing in ({"FAKE_PROJECT_REPOS": "https://charts.example"}, {"FAKE_PROJECT_NAMESPACES": "wiki openprojectx"}):
            result, applied, _ = run({"OPENPROJECT_DEPLOY_APPROVED": "yes", **missing}, "openproject-deploy")
            assert result.returncode != 0 and not applied, missing
            assert [l for l in result.stderr.strip().splitlines() if not l.startswith("make: ")] == ["Argo CD's project platform does not allow https://charts.openproject.org and the "
                                                          "namespace openproject yet: make argocd-access ARGOCD_ACCESS_APPROVED=yes first"], result.stderr
        result, applied, lines = run({"OPENPROJECT_DEPLOY_APPROVED": "yes"}, "openproject-deploy")
        assert result.returncode == 0, result.stderr
        assert [a["args"][-1] for a in applied][-1] == "services/argocd/apps/openproject.yaml" and len(applied) == 6, "namespace, four Secrets, the application"
        assert '"wait"' in lines and "application/openproject" in lines
        assert "preflight: ok, stubbed --values services/openproject/values.yaml --key resources.requests.memory" in result.stdout, "the preflight first"


def render_live():
    """The pinned chart rendered by helm with our values (raw text); None, with one SKIPPED line, without helm or download."""
    if not shutil.which("helm"):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "helm is not installed, and CHART_RENDER_REQUIRED=1 requires it"  # tests/chart_render.py
        print("SKIPPED: the live chart rendering (helm is not installed): the committed rendering "
              "(tests/fixtures/openproject/rendered.yaml) was checked instead; where helm is, it must equal the live one")
        return None
    chart = application()["spec"]["sources"][0]
    result = subprocess.run(["helm", "template", "openproject", chart["chart"], "--repo", chart["repoURL"], "--version", chart["targetRevision"],
                             "--namespace", NAMESPACE, "-f", str(DIR / "values.yaml")], capture_output=True, text=True)
    if result.returncode != 0 and UNREACHABLE.search(result.stderr):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "the chart could not be downloaded, and CHART_RENDER_REQUIRED=1 requires the rendering (the runner needs egress to the chart repository): " + result.stderr.strip()[-300:]  # tests/chart_render.py
        print(f"SKIPPED: the live chart rendering (the chart could not be downloaded: {result.stderr.strip()[-160:]})")
        return None
    assert result.returncode == 0, result.stderr[-800:]
    return result.stdout


def provenance(values_text):
    """What a rendering depends on in Git: the chart pin, the SHA-256 of values.yaml and the images it pins."""
    data = yaml.safe_load(values_text)
    chart = application()["spec"]["sources"][0]
    images = [f"{data[k]['image'].get('registry', 'docker.io')}/{data[k]['image']['repository']}:{data[k]['image']['tag']}" for k in ("dbInit", "memcached")]
    images.insert(0, f"{data['image']['registry']}/{data['image']['repository']}:{data['image']['tag']}")
    return {"chart": f"{chart['chart']} {chart['targetRevision']} {chart['repoURL']}",
            "values.yaml sha256": hashlib.sha256(values_text.encode()).hexdigest(), "images": images}


def redact(docs):
    """The values of the chart's Secrets are left out (key names kept): one of them (the S3 host under a CREDENTIALS
    key) has the shape of gitleaks' generic-api-key rule, and the admin password is the chart's public default."""
    out = []
    for doc in docs:
        if doc["kind"] == "Secret":
            doc = {**doc, **{f: {k: "" for k in doc[f]} for f in ("stringData", "data") if doc.get(f)}}
        out.append(doc)
    return out


def fixture_text(raw, values_text):
    origin = provenance(values_text)
    header = ["# Chart openproject as `make openproject-render` renders it with services/openproject/values.yaml (TASK-092).",
              "# Generated, never edited by hand. Values of the chart's Secrets left out (key names kept).",
              f"# chart: {origin['chart']}", f"# values.yaml sha256: {origin['values.yaml sha256']}"]
    header += [f"# image: {image}" for image in origin["images"]]
    docs = redact([d for d in yaml.safe_load_all(raw) if d])
    return "\n".join(header) + "\n" + yaml.safe_dump_all(docs, sort_keys=True, explicit_start=True)


def read_fixture():
    text = FIXTURE.read_text()
    lines = [line for line in text.splitlines() if line.startswith("# ")]
    origin = {"chart": None, "values.yaml sha256": None, "images": []}
    for line in lines:
        key, _, value = line[2:].partition(": ")
        if key == "image":
            origin["images"].append(value)
        elif key in origin:
            origin[key] = value
    return origin, [d for d in yaml.safe_load_all(text) if d]


def write_fixture():
    raw = render_live()
    assert raw is not None, "helm and the chart download are needed to render"
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(fixture_text(raw, (DIR / "values.yaml").read_text()))
    print(f"wrote {FIXTURE.relative_to(ROOT)}")


def fixture():
    """The committed rendering: from the current values and chart pin, and equal to a live rendering where helm is."""
    origin, docs = read_fixture()
    expected = provenance((DIR / "values.yaml").read_text())
    stale = [k for k in expected if origin[k] != expected[k]]
    assert not stale, (f"tests/fixtures/openproject/rendered.yaml was rendered from another {', '.join(stale)} "
                       f"({origin}): render again with `make openproject-render`")
    raw = render_live()
    if raw is not None:
        live = [d for d in yaml.safe_load_all(raw) if d]
        check_rendered(live, values=True)
        assert redact(live) == docs, "the live rendering differs from the committed one: render again with `make openproject-render`"
    return docs


def check_rendered(docs, values=False):
    kinds = {(d["kind"], d["metadata"]["name"]) for d in docs}
    assert not {k for k, _ in kinds} & {"StatefulSet", "PersistentVolumeClaim", "Ingress", "CronJob", "HorizontalPodAutoscaler"}, \
        "no bundled database, no volume, no Ingress (the route is access.yaml), no backup or cron jobs"
    secrets = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Secret"}
    assert set(secrets) == CHART_SECRETS, sorted(secrets)
    assert not set(SECRETS) & set(secrets), "make openproject-secrets and the chart never write the same Secret"
    assert "secret-key-base-auto-generated" not in secrets, "the secret key base is the Secret from the store"
    core, s3 = secrets["openproject-core"]["stringData"], secrets["openproject-s3"]["stringData"]
    environment = secrets["openproject-environment"]["stringData"]
    assert {"DATABASE_HOST", "DATABASE_URL", "OPENPROJECT_DB_SSLMODE", "OPENPROJECT_HOST__NAME", "OPENPROJECT_SEED_ADMIN_USER_PASSWORD_RESET"} <= set(core)
    assert {"OPENPROJECT_FOG_DIRECTORY", "OPENPROJECT_FOG_CREDENTIALS_ENDPOINT", "OPENPROJECT_DIRECT__UPLOADS"} <= set(s3)
    assert not [k for k in s3 if "ACCESS__KEY" in k], "the key is the Secret openproject-s3-credentials from the store"
    assert {"OPENPROJECT_SELF__REGISTRATION", "OPENPROJECT_SKIP_OPTIONAL_MIGRATIONS"} <= set(environment)
    if values:  # a live rendering only: the committed one leaves the values of the chart's Secrets out
        secret_values(core, s3, environment)
    workloads_and_volumes(docs)


def secret_values(core, s3, environment):
    assert (core["DATABASE_HOST"], core["DATABASE_PORT"], core["OPENPROJECT_DB_SSLMODE"]) == (DATABASE, "5432", "require")
    assert core["DATABASE_URL"] == f"postgresql://openproject@{DATABASE}:5432/openproject", "no password in the URL"
    assert core["OPENPROJECT_HOST__NAME"] == HOST and core["OPENPROJECT_HTTPS"] == "true"
    assert core["OPENPROJECT_SEED_ADMIN_USER_PASSWORD_RESET"] == "false"
    assert not [k for k in core if k.startswith("OPENPROJECT_COLLABORATIVE__EDITING")], "no real-time collaboration"
    assert (s3["OPENPROJECT_FOG_DIRECTORY"], s3["OPENPROJECT_FOG_CREDENTIALS_ENDPOINT"], s3["OPENPROJECT_FOG_CREDENTIALS_HOST"]) == (BUCKET, f"https://{S3_HOST}", S3_HOST)
    assert (s3["OPENPROJECT_FOG_CREDENTIALS_PATH__STYLE"], s3["OPENPROJECT_FOG_CREDENTIALS_ENABLE__SIGNATURE__V4__STREAMING"],
            s3["OPENPROJECT_DIRECT__UPLOADS"]) == ("true", "false", "false")
    assert environment["OPENPROJECT_SELF__REGISTRATION"] == "0" and environment["OPENPROJECT_SKIP_OPTIONAL_MIGRATIONS"] == "true"


def workloads_and_volumes(docs):
    workloads = {d["metadata"]["name"]: d for d in docs if d["kind"] in ("Deployment", "Job")}
    # As chart 15.0.0 renders (read with helm on 2026-12-05): the cache Deployment is named <release>-cache, and a
    # disabled cron is still a Deployment, with no replica.
    assert set(workloads) == {"openproject-web", "openproject-worker-default", "openproject-cache", "openproject-cron",
                              "openproject-seeder-1"}, sorted(workloads)
    for name in ("openproject-web", "openproject-worker-default", "openproject-cache"):
        assert workloads[name]["spec"]["replicas"] == 1, name
    assert workloads["openproject-cron"]["spec"]["replicas"] == 0, "no incoming mail: the cron Deployment runs nothing"
    seeder = workloads["openproject-seeder-1"]
    assert seeder["metadata"]["annotations"]["argocd.argoproj.io/hook"] == "Sync"
    assert seeder["metadata"]["annotations"]["argocd.argoproj.io/hook-delete-policy"] == "BeforeHookCreation"
    for name in ("openproject-web", "openproject-worker-default"):
        assert "argocd.argoproj.io/hook" not in (workloads[name]["metadata"].get("annotations") or {}), f"{name} stays a tracked resource"
    for name, workload in workloads.items():
        pod = workload["spec"]["template"]["spec"]
        for container in pod.get("initContainers", []) + pod["containers"]:
            where = f"{name}/{container['name']}"
            assert PINNED.search(container["image"].split(":", 1)[-1]) and re.search(r":[^/@]+@sha256:[0-9a-f]{64}$", container["image"]), \
                f"{where}: {container['image']}: tag and digest"
            limits, requests = container["resources"].get("limits", {}), container["resources"].get("requests", {})
            assert "memory" in limits and "memory" in requests, f"{where}: requests and limits"
            if name == "openproject-cache":
                continue
            sources = [e["secretRef"]["name"] for e in container.get("envFrom", []) if "secretRef" in e]
            if sources:
                # The last source wins. Only the cron Deployment (no replica) has one more after it: its own
                # environment Secret, which the chart does not render when cron is off and which holds IMAP settings.
                after = sources[sources.index("openproject-seed-admin") + 1:]
                assert after == (["openproject-cron-environment"] if name == "openproject-cron" else []), \
                    f"{where}: the administrator's password from the store wins over the chart's inline default ({after})"
                assert {"openproject-core", "openproject-s3", "openproject-s3-credentials"} <= set(sources), where
            references = {e["name"]: e["valueFrom"]["secretKeyRef"] for e in container.get("env", []) if "valueFrom" in e and "secretKeyRef" in e["valueFrom"]}
            if "SECRET_KEY_BASE" in references:
                assert references["SECRET_KEY_BASE"] == {"name": "openproject-secret-key-base", "key": "secret-key-base"}, where
            if "OPENPROJECT_DB_PASSWORD" in references:
                assert references["OPENPROJECT_DB_PASSWORD"] == {"name": "openproject-database", "key": "password"}, where
        for volume in pod.get("volumes", []):
            if "ephemeral" in volume:
                spec = volume["ephemeral"]["volumeClaimTemplate"]["spec"]
                assert spec["storageClassName"] == "local-path" and spec["resources"]["requests"]["storage"] == "1Gi", f"{name}: {volume['name']}"
            assert "persistentVolumeClaim" not in volume, f"{name}: no persistent volume"
    # The account: not the chart's (access.yaml's, without automount); no pod asks for a token back.
    assert not [d for d in docs if d["kind"] in ("ServiceAccount", "Role", "RoleBinding", "ClusterRoleBinding")]
    for name, workload in workloads.items():
        pod = workload["spec"]["template"]["spec"]
        if name == "openproject-cache":  # the chart gives the cache no account of its own and turns the token off itself
            assert pod.get("serviceAccountName", "default") == "default" and pod.get("automountServiceAccountToken") is False, name
            continue
        assert pod.get("serviceAccountName", "default") == "openproject" and pod.get("automountServiceAccountToken") in (None, False), name
    web = workloads["openproject-web"]["spec"]["template"]["spec"]["containers"][0]
    assert {e["name"] for e in web.get("env", [])} >= {"SECRET_KEY_BASE", "OPENPROJECT_DB_PASSWORD"}, "the two secrets of the web"
    (service,) = [d for d in docs if d["kind"] == "Service" and d["metadata"]["name"] == "openproject"]
    assert [p["port"] for p in service["spec"]["ports"]] == [8080], "the port the route names"


def selects(selector, labels):
    """Kubernetes label selector semantics (matchLabels, matchExpressions In/NotIn/Exists/DoesNotExist)."""
    if any(labels.get(k) != v for k, v in (selector.get("matchLabels") or {}).items()):
        return False
    for e in selector.get("matchExpressions") or []:
        present, value = e["key"] in labels, labels.get(e["key"])
        ok = {"In": present and value in e.get("values", []), "NotIn": not present or value not in e.get("values", []),
              "Exists": present, "DoesNotExist": not present}[e["operator"]]
        if not ok:
            return False
    return True


def network_policies(docs):
    """The policies of access.yaml against the pod labels and ports of the rendering: deny by default; the cache on
    11211 only from web, worker and seeder; web on its port only from Traefik; no egress rule."""
    policies = {d["metadata"]["name"]: d["spec"] for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d and d["kind"] == "NetworkPolicy"}
    pods = {d["metadata"]["name"]: d["spec"]["template"] for d in docs if d["kind"] in ("Deployment", "Job")}
    labels = {name: pod["metadata"]["labels"] for name, pod in pods.items()}
    ports = {name: {p["containerPort"] for c in pod["spec"]["containers"] for p in c.get("ports", [])} for name, pod in pods.items()}
    assert all(spec["policyTypes"] == ["Ingress"] for spec in policies.values()), "outgoing traffic is not restricted"
    assert policies["default-deny-ingress"] == {"podSelector": {}, "policyTypes": ["Ingress"]}, "nothing admitted by default"

    def targets(name):
        return {pod for pod, l in labels.items() if selects(policies[name]["podSelector"], l)}

    cache = policies["clients-to-cache"]
    (rule,) = cache["ingress"]
    (source,) = rule["from"]
    assert targets("clients-to-cache") == {"openproject-cache"} and set(source) == {"podSelector"}, "pods of this namespace only"
    assert {pod for pod, l in labels.items() if selects(source["podSelector"], l)} == {"openproject-web", "openproject-worker-default", "openproject-seeder-1"}
    assert rule["ports"] == [{"protocol": "TCP", "port": 11211}] and ports["openproject-cache"] == {11211}
    web = policies["traefik-to-web"]
    (rule,) = web["ingress"]
    assert targets("traefik-to-web") == {"openproject-web"}
    assert rule["from"] == [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
                             "podSelector": {"matchLabels": {"app.kubernetes.io/name": "traefik"}}}], "the ingress controller only"
    assert rule["ports"] == [{"protocol": "TCP", "port": 8080}] and 8080 in ports["openproject-web"]
    (service,) = [d for d in docs if d["kind"] == "Service" and d["metadata"]["name"] == "openproject"]
    assert {pod for pod, l in labels.items() if selects({"matchLabels": service["spec"]["selector"]}, l)} == {"openproject-web"}, \
        "the route's Service reaches the pods the policy opens"
    assert not [d for d in docs if d["kind"] == "NetworkPolicy"], "the chart's networkPolicy stays off"


def documentation():
    guide = (ROOT / "docs/guides/openproject.md").read_text()
    for section in ("## Sign-in: the Authentik identity over LDAP (exception to ADR-017)", "## LDAP sign-in: live order and rollback", "## Live checklist", "## Rollback", "## Backup", "## Resources",
                    "## Recovering from a failed seeder"):
        assert section in guide, section
    # The LDAP live order (review round 1): the sync is held before the merge, Authentik's secrets come first, the
    # rollback empties the connection before deleting it and cleans the VM.
    ldap = guide[guide.index("## LDAP sign-in: live order and rollback"):]
    order = [ldap.index(s) for s in ('"path":"/spec/syncPolicy/automated"', "-- make authentik-secrets", "-- make authentik-deploy", "-- make openproject-deploy")]
    assert order == sorted(order), "hold the sync, then Authentik's secrets, Authentik, then OpenProject"
    assert "users.empty?" in ldap and "/opt/authentik/ldap.env" in ldap and "/opt/authentik/ldap-tls/" in ldap
    for section in ("### Deprovisioning a person", "### Residual risks (accepted, not engineered away)"):
        assert section in guide, section
    for step in ("openproject-secrets-init", "postgresql-configure", "garage-buckets-apply", "openproject-deploy", "/mcp", "401"):
        assert step in guide, step
    # Each integration by the target that deploys it: the probe is Alloy's (agents), the alerts are vmalert's rules,
    # copied by the observability role (configure).
    assert "services/observability/alerts.yml" in (ROOT / "ansible/roles/observability/tasks/main.yml").read_text()
    assert "infrastructure.alloy" in (ROOT / "ansible/roles/alloy_agent/templates/config.alloy.j2").read_text()
    assert re.search(r"the probe .*?make observability-agents .*?the two\s+alerts .*?make observability-configure", guide, re.S)
    demo = re.search(r"^\| \d+ \| Demo data replaced \|(.*)$", guide, re.M).group(1)
    assert demo.index("create the first real project") < demo.index("delete the seeded demonstration projects") and "other order" in demo, \
        "the seeder recreates the demonstration projects whenever no project exists"
    checklist = guide[guide.index("## Live checklist"):guide.index("## Integrations")]
    deployment = guide[guide.index("## Deployment"):guide.index("## Live checklist")]
    assert "pg_available_extensions" in deployment and "pg_available_extensions" not in checklist, "checked before the database step"
    assert deployment.index("pg_available_extensions") < deployment.index("make postgresql-configure")
    assert "`Garage matches services/garage/buckets.yaml`" in checklist, "what garage-buckets.py plan prints"
    assert 'print("Garage matches services/garage/buckets.yaml")' in (ROOT / "scripts/garage-buckets.py").read_text()
    assert not re.search(r"invitation|lost[- ]password mail", guide.replace("no invitations, no lost-password mails", "")), "no SMTP: no mail"
    assert "mail" not in yaml.safe_dump([r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
                                         for r in g["rules"] if r["alert"] == "OpenProjectWorkerUnavailable"])
    assert list((ROOT / "docs/reference/external").glob("openproject-18-0-1-*.md")), "the reference with its sources"


def main():
    data = pins()
    data_services(data)
    secrets_by_reference(data)
    resources(data)
    route_and_integrations()
    documentation()
    make_targets()
    docs = fixture()
    check_rendered(docs)
    network_policies(docs)
    print("PASS: OpenProject chart and images pinned by digest, shared PostgreSQL with its extensions, attachments on Garage, "
          "memcached the one listed exception, every secret by reference and none of the chart's lookups, Sync-hook seeder, "
          "registration off, resources set, LAN-only route, card, probe and alerts; openproject-secrets writes four Secrets "
          "without printing a value or putting one on a command line; the committed rendering matches the values and was checked")


if __name__ == "__main__":
    write_fixture() if sys.argv[1:] == ["--write-fixture"] else main()
