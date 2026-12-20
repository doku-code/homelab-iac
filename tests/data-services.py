#!/usr/bin/env python3
"""Data-service policy (ADR-023, TASK-069): no bundled database, cache, broker or object store unless it is the
central instance or a listed exception.

What it scans, offline (standard library and PyYAML; no cluster, no network, no chart download):
- every YAML file under services/ and gitops/ (manifests, kustomizations, Helm values, Compose files): the images;
- the Helm charts deployed from this repository (Argo CD Applications, kustomize helmCharts, the Makefile's helm
  arguments): their data-service toggles, read from the values with the chart's default when a value is absent
  (CHART_TOGGLES). A chart missing from that table fails the test until its toggles are listed;
- the Ansible roles: images in defaults, tasks and templates (Compose files, Podman quadlets), and the server
  packages their tasks install;
- the TrueNAS apps of services/truenas/apps: a custom app's Compose images, a catalog app's bundled services
  (CATALOG_APPS; an unknown catalog app fails until listed).

Every finding (service, component) must be in services/data-services.yaml (the central instances) or in
services/data-services-exceptions.yaml (service, component, reason, task). An entry that no longer matches a finding
fails too, except an exception marked `unmanaged` (a deployment that is not described in this repository yet).
"""
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/data-services"

# Component -> pattern for one token of an image's name (its last path component, split at - _ .).
FAMILIES = {
    "postgresql": r"postgres|postgresql|postgis|timescaledb|pgvector",
    "mysql": r"mysql|mariadb|percona",
    "mongodb": r"mongo|mongodb",
    # Kvrocks: a persistent store that speaks the Redis protocol (RocksDB underneath), counted with the Redis family.
    "redis": r"redis|valkey|keydb|dragonfly|dragonflydb|kvrocks",
    "memcached": r"memcached",
    "rabbitmq": r"rabbitmq",
    "kafka": r"kafka|redpanda",
    "nats": r"nats",
    "object-storage": r"minio|silo|seaweedfs|garage|rustfs",
    "etcd": r"etcd",
}
# A token that makes an image a companion of a data service rather than the server itself.
NOT_A_SERVER = {"exporter", "client", "cli", "mc", "operator", "backup", "ui"}
# Per values file, keys whose image runs a client of a data service, not a server (its subtree is skipped there only):
# file -> {key: what it runs}.
CLIENT_KEYS = {
    "services/openproject/values.yaml": {
        "dbInit": "OpenProject's chart: pg_isready against the shared cluster in the seeder's init container (TASK-092)",
    },
}
# Component -> Debian package names of the server (with or without a version or a Jinja expression).
PACKAGES = {
    "postgresql": r"postgresql(-\d+|-\{\{.*\}\})?",
    "mysql": r"(mariadb|mysql)-server(-.*)?",
    "mongodb": r"mongodb(-org)?(-server)?",
    "redis": r"(redis|valkey)(-server)?",
    "memcached": r"memcached",
    "rabbitmq": r"rabbitmq-server",
    "etcd": r"etcd(-server)?",
    "object-storage": r"minio|garage",
}
PACKAGE_MODULES = {"apt", "ansible.builtin.apt", "package", "ansible.builtin.package", "dnf", "ansible.builtin.dnf"}

# Chart -> the values that switch on a bundled data service: (key path, the chart's default, component). Defaults
# from the pinned charts' values (docs/reference/external/helm-charts-and-truenas-apps-bundled-data-services.md);
# the rendering tests (tests/netbox.py, tests/argocd.py, ...) see the rendered result. A chart
# without a data service is listed with an empty list, so that a new chart is a decision, not an oversight.
CHART_TOGGLES = {
    "argo-cd": [(("redis", "enabled"), True, "redis"), (("redis-ha", "enabled"), False, "redis")],
    "netbox": [(("postgresql", "enabled"), True, "postgresql"), (("valkey", "enabled"), True, "redis")],
    # plane-ce: Plane is decommissioned (TASK-126); the row stays for the scanner's own fixture (chart-app).
    "plane-ce": [(("postgres", "local_setup"), True, "postgresql"), (("redis", "local_setup"), True, "redis"),
                 (("rabbitmq", "local_setup"), True, "rabbitmq"), (("minio", "local_setup"), True, "object-storage")],
    "windmill": [(("postgresql", "enabled"), True, "postgresql"), (("minio", "enabled"), False, "object-storage")],
    "wiki": [(("postgresql", "enabled"), True, "postgresql")],
    "openproject": [(("postgresql", "bundled"), True, "postgresql"), (("memcached", "bundled"), True, "memcached"),
                    (("rustfs", "bundled"), False, "object-storage")],
    # penpot 1.17.0 has no sub-chart: install-validation.yaml fails a render that sets the old Bitnami switches
    # (global.postgresqlEnabled, valkeyEnabled, redisEnabled), so nothing can switch one on (#682).
    "penpot": [],
    "headlamp": [],
    "cert-manager": [],
    "kube-state-metrics": [],
    "alloy": [],
    "csi-driver-nfs": [],
}
# TrueNAS catalog app -> the data services its chart always deploys beside the application.
CATALOG_APPS = {
    "plex": [],  # its library database is SQLite inside the application (embedded)
    "forgejo": ["postgresql"],
    "nextcloud": ["postgresql", "redis"],
    "garage": ["object-storage"],  # the app is the central S3 service itself (TASK-068)
}


def image_component(image):
    """The component an image reference runs, or None."""
    name = image.split("@", 1)[0]
    last = name.rsplit("/", 1)[-1].split(":", 1)[0].lower()
    tokens = set(re.split(r"[-_.]", last))
    if tokens & NOT_A_SERVER:
        return None
    for component, pattern in FAMILIES.items():
        if any(re.fullmatch(pattern, token) for token in tokens):
            return component
    return None


def package_component(package):
    name = package.split("=", 1)[0].strip().lower()
    for component, pattern in PACKAGES.items():
        if re.fullmatch(pattern, name):
            return component
    return None


def images(node, client_keys=()):
    """Image references in parsed YAML: `image` strings, `*_image` strings, {repository: ...} under `image`; the keys
    in client_keys (at any depth) are skipped."""
    if isinstance(node, dict):
        for key, value in node.items():
            key = str(key)
            if key in client_keys:
                continue
            if (key == "image" or key.endswith("_image")) and isinstance(value, str):
                yield value
            elif key == "image" and isinstance(value, dict) and isinstance(value.get("repository"), str):
                yield value["repository"]
            elif key.endswith("_images") and isinstance(value, dict):
                yield from (v for v in value.values() if isinstance(v, str))
            else:
                yield from images(value, client_keys)
    elif isinstance(node, list):
        for item in node:
            yield from images(item, client_keys)


class Loader(yaml.SafeLoader):
    """Safe loading that keeps application-specific tags (Authentik's !Env, !KeyOf, ...) as plain values."""


def _untagged(loader, _suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


Loader.add_multi_constructor("!", _untagged)


def load_all(path):
    try:
        return [d for d in yaml.load_all(path.read_text(), Loader=Loader) if d is not None]
    except yaml.YAMLError as error:
        raise SystemExit(f"FAIL: {path}: not readable as YAML ({error.__class__.__name__}); the data-service scan needs it")


def first(path):
    documents = load_all(path)
    return documents[0] if documents and isinstance(documents[0], dict) else {}


def dig(data, path):
    for part in path:
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


class Scan:
    def __init__(self, root):
        self.root = root
        self.findings = {}  # (service, component) -> [where]
        self.failures = []

    def add(self, service, component, where):
        self.findings.setdefault((service, component), []).append(where)

    def rel(self, path):
        return str(path.relative_to(self.root))

    def manifests(self):
        """YAML under services/ and gitops/: images. The TrueNAS apps are read by truenas()."""
        for top in ("services", "gitops"):
            for path in sorted((self.root / top).rglob("*.y*ml")):
                if path.is_relative_to(self.root / "services/truenas/apps"):
                    continue
                parts = path.relative_to(self.root).parts
                service = parts[1] if top == "services" else f"gitops/{parts[1]}"
                for document in load_all(path):
                    for image in images(document, CLIENT_KEYS.get(self.rel(path), {})):
                        component = image_component(image)
                        if component:
                            self.add(service, component, f"{self.rel(path)}: image {image}")

    def charts(self):
        """(chart, values file) pairs deployed from this repository, then their toggles."""
        deployed = []
        for path in sorted((self.root / "services/argocd/apps").glob("*.yaml")):
            for document in load_all(path):
                spec = document.get("spec", {})
                for source in spec.get("sources", [spec["source"]] if spec.get("source") else []):
                    if source.get("chart"):
                        for values in source.get("helm", {}).get("valueFiles", []):
                            deployed.append((source["chart"], values.removeprefix("$values/"), self.rel(path)))
        for path in sorted((self.root / "services").glob("*/kustomization.yaml")):
            for chart in first(path).get("helmCharts", []):
                values = (path.parent / chart["valuesFile"]).relative_to(self.root)
                deployed.append((chart["name"], str(values), self.rel(path)))
        makefile = self.root / "Makefile"
        if makefile.exists():
            for chart, values in re.findall(r"^\w+_HELM_ARGS\s*:=\s*\S+\s+(\S+)\s.*?-f\s+(\S+)", makefile.read_text(), re.M):
                deployed.append((chart, values, "Makefile"))
        for chart, values, source in deployed:
            if chart not in CHART_TOGGLES:
                self.failures.append(f"{source}: chart {chart} is not in CHART_TOGGLES of tests/data-services.py; "
                                     "list the values that switch on its bundled data services (or none)")
                continue
            data = first(self.root / values)
            service = Path(values).parts[1]
            for key, default, component in CHART_TOGGLES[chart]:
                value = dig(data, key)
                if (default if value is None else value) is True:
                    shown = "chart default" if value is None else "set"
                    self.add(service, component, f"{values}: {'.'.join(key)} true ({shown}, chart {chart})")

    def roles(self):
        """Ansible roles: images in defaults, vars, tasks and templates; server packages in tasks."""
        for role in sorted(p for p in (self.root / "ansible/roles").iterdir() if p.is_dir()):
            defaults = {}
            for name in ("defaults/main.yml", "vars/main.yml"):
                if (role / name).exists():
                    defaults.update(first(role / name))
            for image in images(defaults):
                if image_component(image):
                    self.add(role.name, image_component(image), f"ansible/roles/{role.name}/defaults: image {image}")
            for path in sorted(role.glob("templates/**/*")):
                if not path.is_file():
                    continue
                for image in re.findall(r"^\s*(?:image:|Image=)\s*[\"']?([^\s\"']+)", path.read_text(errors="replace"), re.M):
                    literal = image.split("{{", 1)[0].rstrip(":")
                    if literal and image_component(literal):
                        self.add(role.name, image_component(literal), f"{self.rel(path)}: image {image}")
            for path in sorted(role.glob("tasks/*.y*ml")):
                for task in self.tasks(load_all(path)):
                    for module, arguments in task.items():
                        if module in PACKAGE_MODULES and isinstance(arguments, dict):
                            names = arguments.get("name", [])
                            if isinstance(names, str):
                                match = re.fullmatch(r"\{\{\s*(\w+)\s*\}\}", names)
                                names = defaults.get(match.group(1), []) if match else [names]
                            for package in names if isinstance(names, list) else []:
                                if package_component(str(package)):
                                    self.add(role.name, package_component(str(package)), f"{self.rel(path)}: package {package}")
                    for image in images({k: v for k, v in task.items() if k not in ("block", "rescue", "always")}):
                        if image_component(image):
                            self.add(role.name, image_component(image), f"{self.rel(path)}: image {image}")

    def tasks(self, documents):
        for document in documents:
            for task in document if isinstance(document, list) else []:
                if isinstance(task, dict):
                    yield task
                    for block in ("block", "rescue", "always"):
                        yield from self.tasks([task.get(block) or []])

    def truenas(self):
        for path in sorted((self.root / "services/truenas/apps").glob("*.yaml")):
            app = first(path)
            name, kind = app.get("name", path.stem), app.get("kind")
            if kind == "custom":
                for image in images(app.get("compose", {})):
                    if image_component(image):
                        self.add(name, image_component(image), f"{self.rel(path)}: image {image}")
            elif kind == "catalog" and name in CATALOG_APPS:
                for component in CATALOG_APPS[name]:
                    self.add(name, component, f"{self.rel(path)}: catalog app {name} bundles {component}")
            else:
                self.failures.append(f"{self.rel(path)}: {kind} app {name} is not in CATALOG_APPS of tests/data-services.py; "
                                     "list the data services its chart deploys (or none)")

    def run(self):
        self.manifests()
        self.charts()
        self.roles()
        self.truenas()
        return self


def known_references(root):
    found = set()
    for pattern, regex in (("tasks/TASK-*.md", r"TASK-\d+"), ("docs/decisions/ADR-*.md", r"ADR-\d+")):
        found |= {re.match(regex, p.name).group(0) for p in root.glob(pattern)}
    return found


def check(findings, centralized, exceptions, references):
    """The policy on collected data; returns the failures (none when it holds)."""
    failures = []
    central = {}
    for entry in centralized:
        key = (entry.get("service"), entry.get("component"))
        if key in central:
            failures.append(f"data-services.yaml: {key[0]}/{key[1]} listed twice")
        central[key] = entry
        if key[1] not in FAMILIES:
            failures.append(f"data-services.yaml: {key[0]}: unknown component {key[1]!r} (one of {', '.join(FAMILIES)})")
        if not str(entry.get("instance") or "").strip():
            failures.append(f"data-services.yaml: {key[0]}/{key[1]}: no instance (what consumers connect to)")
    allowed = {}
    for entry in exceptions:
        key = (entry.get("service"), entry.get("component"))
        name = f"data-services-exceptions.yaml: {key[0]}/{key[1]}"
        if key in allowed:
            failures.append(f"{name}: listed twice")
        allowed[key] = entry
        if key[1] not in FAMILIES:
            failures.append(f"{name}: unknown component {key[1]!r} (one of {', '.join(FAMILIES)})")
        if not str(entry.get("reason") or "").strip():
            failures.append(f"{name}: no reason")
        task = str(entry.get("task") or "")
        if not re.fullmatch(r"(TASK|ADR)-\d+", task):
            failures.append(f"{name}: task must be the consolidation task (TASK-nnn) or, for a permanent exception, the ADR")
        elif task not in references:
            failures.append(f"{name}: {task} does not exist")
        if key in central:
            failures.append(f"{name}: also listed as centralized; it is one or the other")
    for key, wheres in sorted(findings.items()):
        if key not in central and key not in allowed:
            failures.append(f"{key[0]}: bundled {key[1]} ({'; '.join(wheres)}) is neither the central instance nor a listed "
                            "exception; use the shared service (ADR-023) or add an exception with its reason and task")
    for key in sorted(set(central) - set(findings), key=str):
        failures.append(f"data-services.yaml: {key[0]}/{key[1]} is not found any more; remove the entry")
    for key, entry in sorted(allowed.items(), key=lambda item: str(item[0])):
        if entry.get("unmanaged") and key in findings:
            failures.append(f"data-services-exceptions.yaml: {key[0]}/{key[1]} is described in the repository now; drop `unmanaged`")
        elif not entry.get("unmanaged") and key not in findings:
            failures.append(f"data-services-exceptions.yaml: {key[0]}/{key[1]} is not found any more; remove the exception")
    return failures


def load(root):
    centralized = yaml.safe_load((root / "services/data-services.yaml").read_text())["centralized"]
    exceptions = yaml.safe_load((root / "services/data-services-exceptions.yaml").read_text())["exceptions"]
    return centralized, exceptions


def self_test():
    """The scanner on a small synthetic repository, then each kind of policy failure on synthetic data."""
    assert image_component("docker.io/valkey/valkey:9.1.3-alpine") == "redis"
    assert image_component("docker.io/pgsty/silo:RELEASE.2026-09-16T00-00-00Z") == "object-storage"
    assert image_component("postgres:18@sha256:" + "0" * 64) == "postgresql"
    assert image_component("rabbitmq:3.13.6-management-alpine") == "rabbitmq"
    assert image_component("quay.io/prometheuscommunity/postgres-exporter:v0.17.1") is None, "an exporter is no server"
    assert image_component("docker.io/pgsty/mc:RELEASE.2026-09-16T00-00-00Z") is None, "the MinIO client is no server"
    assert image_component("ghcr.io/netbox-community/netbox:v4.7.5") is None
    assert package_component("postgresql-{{ patroni_postgresql_version }}") == "postgresql"
    assert package_component("postgresql-client") is None and package_component("postgresql-common") is None
    assert package_component("etcd-server") == "etcd" and package_component("etcd-client") is None
    assert package_component("sqlite3") is None, "embedded engines are not data services to centralize"
    client = {"dbInit": {"image": {"repository": "postgres", "tag": "18"}}, "memcached": {"image": {"repository": "memcached"}}}
    assert list(images(client, {"dbInit"})) == ["memcached"], "a client key's image is skipped, its neighbours are not"
    assert list(images(client)) == ["postgres", "memcached"], "only in the file that names the key"

    scan = Scan(FIXTURE).run()
    found = scan.findings
    assert set(found) == {
        ("cache-app", "redis"),  # an image in a Deployment
        ("chart-app", "object-storage"),  # plane-ce minio.local_setup left at its default
        ("chart-app", "rabbitmq"),  # set true explicitly
        ("argocd", "redis"),  # argo-cd through the Makefile, redis.enabled absent: the default is true
        ("db", "postgresql"),  # role: the server package and an image in its defaults
        ("db", "etcd"),
        ("queue", "redis"),  # role: literal image in a Compose template
        ("nextcloud", "postgresql"), ("nextcloud", "redis"),  # TrueNAS catalog app
        ("downloads", "mysql"),  # TrueNAS custom app
    }, sorted(found)
    assert len(found[("db", "postgresql")]) == 2, found[("db", "postgresql")]
    assert sorted(scan.failures) == sorted([
        "services/argocd/apps/mystery.yaml: chart mystery is not in CHART_TOGGLES of tests/data-services.py; "
        "list the values that switch on its bundled data services (or none)",
        "services/truenas/apps/unknown.yaml: catalog app unknown is not in CATALOG_APPS of tests/data-services.py; "
        "list the data services its chart deploys (or none)"]), scan.failures

    references = {"TASK-1", "ADR-1"}
    centralized, exceptions = load(FIXTURE)
    assert check(found, centralized, exceptions, references) == [], check(found, centralized, exceptions, references)
    assert any("neither the central instance" in f and f.startswith("queue:")
               for f in check(found, centralized, [e for e in exceptions if e["service"] != "queue"], references))
    assert any("not found any more; remove the exception" in f
               for f in check({k: v for k, v in found.items() if k[0] != "queue"}, centralized, exceptions, references))
    assert any("not found any more; remove the entry" in f
               for f in check({k: v for k, v in found.items() if k[0] != "db"}, centralized, exceptions, references))
    unmanaged = [{"service": "forgejo", "component": "postgresql", "reason": "r", "task": "TASK-1", "unmanaged": "installed by hand"}]
    assert check(found, centralized, exceptions + unmanaged, references) == [], "an unmanaged deployment has no file to find"
    assert any("drop `unmanaged`" in f for f in check({**found, ("forgejo", "postgresql"): ["x"]}, centralized,
                                                       exceptions + unmanaged, references))
    one, rest = exceptions[0], exceptions[1:]
    assert any("no reason" in f for f in check(found, centralized, [dict(one, reason=" ")] + rest, references))
    assert any("TASK-nnn" in f for f in check(found, centralized, [dict(one, task="later")] + rest, references))
    assert any("does not exist" in f for f in check(found, centralized, [dict(one, task="TASK-9")] + rest, references))
    assert any("unknown component" in f for f in check(found, centralized, exceptions + [dict(one, service="x", component="cache")], references))
    assert any("listed twice" in f for f in check(found, centralized, exceptions + [one], references))
    both = [{"service": "db", "component": "postgresql", "reason": "r", "task": "TASK-1"}]
    assert any("one or the other" in f for f in check(found, centralized, exceptions + both, references))
    assert any("no instance" in f for f in check(found, [dict(centralized[0], instance="")] + centralized[1:], exceptions, references))


def main():
    self_test()
    scan = Scan(ROOT).run()
    centralized, exceptions = load(ROOT)
    failures = scan.failures + check(scan.findings, centralized, exceptions, known_references(ROOT))
    if failures:
        print("FAIL: data-service policy (ADR-023)\n  " + "\n  ".join(failures))
        sys.exit(1)
    # The audit's findings (TASK-069): a change to the scanner that stops seeing one fails here.
    expected = {("argocd", "redis"), ("netbox", "redis"), ("openproject", "memcached"), ("penpot", "redis"), ("phase_console", "redis"),
                ("patroni_postgresql", "postgresql"), ("patroni_postgresql", "etcd")}
    assert expected <= set(scan.findings), sorted(expected - set(scan.findings))
    assert {service for service, component in scan.findings if component == "postgresql"} == {
        "patroni_postgresql"}, "only the shared cluster runs PostgreSQL (the retired definitions left with TASK-075)"
    # Plane and its bundled Silo, Valkey and RabbitMQ are decommissioned (TASK-126): none is found, none is excepted.
    assert not any(service == "plane" for service, _ in scan.findings), "Plane's bundled data services are gone"
    assert not any(e["service"] == "plane" for e in exceptions)
    unmanaged = sorted(f"{e['service']}/{e['component']}" for e in exceptions if e.get("unmanaged"))
    print(f"PASS: {len(scan.findings)} bundled or central data services found in the repository; {len(centralized)} central, "
          f"{len(exceptions)} exceptions with reason and task ({len(unmanaged)} not described in the repository yet: "
          f"{', '.join(unmanaged)}); scanner and policy checked on fixtures")


if __name__ == "__main__":
    main()
