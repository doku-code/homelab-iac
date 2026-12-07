#!/usr/bin/env python3
"""Windmill on k3s (M009): render the pinned official chart with our values, check the route, the database
roles and the scripts of windmill/.

Needs `helm` and the chart download; no cluster or Windmill access. (tests/windmill.py covers the retired
Compose deployment.)
"""
import ast
import re
import sys
from pathlib import Path

import yaml
from chart_render import ChartUnavailable, template

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/windmill"
HOST = "windmill.doku-lab.net"
# The image tag the chart deploys: scripts pin Windmill's client (the `wmill` package) to it.
WINDMILL_VERSION = re.search(r'^  tag: "([0-9.]+)"$', (DIR / "values.yaml").read_text(), re.M).group(1)
REQUIREMENT_OF = {"pyyaml": "yaml"}  # package name -> the module it provides, where they differ


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", (ROOT / "Makefile").read_text(), re.M)
    assert match, name
    return match.group(1).strip()


def chart():
    rendered = template(["windmill", "windmill", "--repo", make_var("WINDMILL_K3S_REPO"), "--version",
                         make_var("WINDMILL_K3S_CHART_VERSION"), "--namespace", "windmill", "-f", str(DIR / "values.yaml")])
    docs = [d for d in yaml.safe_load_all(rendered) if d]
    kinds = [d["kind"] for d in docs]
    assert "Secret" not in kinds and "StatefulSet" not in kinds and "Ingress" not in kinds, "no bundled database, no secret, no chart ingress"
    deployments = {d["metadata"]["name"]: d for d in docs if d["kind"] == "Deployment"}
    assert set(deployments) == {"windmill-app", "windmill-workers-default", "windmill-workers-native"}
    for name, deployment in deployments.items():
        assert deployment["spec"]["replicas"] == 1, f"{name}: one replica per service for now"
        (container,) = deployment["spec"]["template"]["spec"]["containers"]
        assert re.fullmatch(r"ghcr\.io/windmill-labs/windmill:\d+\.\d+\.\d+", container["image"]), container["image"]
        assert container["imagePullPolicy"] == "IfNotPresent" and container["resources"]["requests"]["memory"]
        assert not (container.get("securityContext") or {}).get("privileged"), f"{name}: no privileged container"
        env = {e["name"]: e for e in container["env"]}
        assert env["DATABASE_URL"]["valueFrom"]["secretKeyRef"] == {"name": "windmill-secrets", "key": "url"}
        assert env["BASE_URL"]["value"] == f"https://{HOST}"
    make = (ROOT / "Makefile").read_text()
    recipe = re.search(r"^windmill-deploy:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert "@192.168.0.60:5432/windmill?sslmode=require" in recipe and "helm " not in recipe, "shared PostgreSQL over TLS; Argo CD installs the chart"
    for target, guard in (("windmill-deploy", "WINDMILL_DEPLOY_APPROVED"), ("windmill-bootstrap", "WINDMILL_BOOTSTRAP_APPROVED")):
        assert f'test "$({guard})" = yes' in re.search(rf"^{target}:.*?(?=^\S)", make, re.M | re.S).group(0), target


def access_and_database():
    docs = [d for d in yaml.safe_load_all((DIR / "access.yaml").read_text()) if d]
    (route,) = [d for d in docs if d["kind"] == "IngressRoute"]
    (rule,) = route["spec"]["routes"]
    assert rule["match"] == f"Host(`{HOST}`)" and rule["middlewares"] == [{"name": "admin-lan"}] and route["spec"]["tls"] == {}
    assert rule["services"] == [{"name": "windmill-app", "port": 8000}]
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites[HOST] == "192.168.0.45"
    apps = {a["name"]: a for a in yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]}
    helpers = {r["name"]: r for r in apps["windmill"]["helper_roles"]}
    assert set(helpers) == {"windmill_user", "windmill_admin"} and helpers["windmill_admin"]["bypass_rls"] is True
    assert "bypass_rls" not in helpers["windmill_user"]


def scripts():
    """Scripts live in Git: each has its metadata, parses, and reads NetBox through the workspace variable only."""
    folder = ROOT / "windmill"
    sources = sorted(folder.glob("f/*/*.py"))
    assert sources, "at least one script"
    for source in sources:
        metadata = yaml.safe_load(source.with_suffix(".script.yaml").read_text())
        assert metadata["summary"] and metadata["description"], source
        text = source.read_text()
        tree = ast.parse(text)
        assert any(isinstance(node, ast.FunctionDef) and node.name == "main" for node in tree.body), f"{source}: no main()"
        assert not re.search(r"nbt_[A-Za-z0-9]{6,}|Bearer [A-Za-z0-9]{20,}", text), f"{source}: a token in a script"
        # A `# requirements:` header is the script's whole dependency list: Windmill then installs nothing it would
        # have inferred from the imports, its own client included (found live on 2026-12-05: "No module named
        # 'wmill'"). So every import that is not the standard library is listed there, pinned.
        header = re.match(r"# requirements:\n((?:# \S+\n)+)", text)
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names} | {
            node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module and not node.level}
        third_party = {name for name in imported if name not in sys.stdlib_module_names}
        # DokuLab's own packages come from the DokuLab index, hash-pinned inside the script (tests/windmill-netbox.py),
        # never from the header: Windmill would resolve a header line against pypi.org (dependency confusion).
        if "doku_netbox" in third_party:
            assert "DOKU_NETBOX = " in text and "--require-hashes" in text, f"{source}: doku-netbox without its pinned install"
            third_party.discard("doku_netbox")
        if header:
            assert not any(line.startswith("# doku") for line in header.group(1).splitlines()), f"{source}: a DokuLab package in the header"
            pins = dict(line[2:].split("==") for line in header.group(1).splitlines())
            assert all(re.fullmatch(r"[0-9]+(\.[0-9]+)+", version) for version in pins.values()), f"{source}: every requirement pinned"
            assert third_party <= {REQUIREMENT_OF.get(name.lower(), name) for name in pins}, f"{source}: imports {sorted(third_party)}, lists {sorted(pins)}"
            if "wmill" in pins:  # the client of the server's own version (services/windmill: the chart's appVersion)
                assert pins["wmill"] == WINDMILL_VERSION, f"{source}: wmill {pins['wmill']}, the server runs {WINDMILL_VERSION}"
        if "plane" in source.parts:  # the Plane key comes from the workspace variable only (tests/plane-orchestration.py)
            assert 'wmill.get_variable("f/plane/api_key")' in text and "PLANE_API_KEY=" not in text, source
        if "wiki" in source.parts:  # anonymous and read-only: no variable, no token, only the metrics push writes
            assert "get_variable" not in text and "Authorization" not in text and 'method="POST"' in text and text.count("method=") == 1, source
        if "netbox" in source.parts:
            assert 'wmill.get_variable("f/netbox/read_token")' in text and "netbox.doku-lab.net" not in text.replace(
                'NETBOX_URL = "https://netbox.doku-lab.net"', ""), source
            for call in re.findall(r"method=\"(\w+)\"", text):
                assert call == "GET", f"{source}: the inventory is only read"


def admin_tool():
    """The publishing tool: forms come from the signature of main(), and it has no call that deletes."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("windmill_admin", ROOT / "scripts/windmill-admin.py")
    admin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(admin)
    schema = admin.signature_schema((ROOT / "windmill/f/netbox/next_free.py").read_text())
    assert schema["properties"]["role"] == {"type": "string", "description": "", "default": "k3s-server"} and schema["required"] == []
    assert admin.signature_schema("def main(count: int, name: str = 'x'):\n    pass\n")["required"] == ["count"]
    assert set(admin.local_scripts()) == {"f/netbox/inventory_summary", "f/netbox/list_roles", "f/netbox/next_free", "f/plane/reconcile", "f/wiki/freshness"}
    assert set(admin.local_schedules()) == {"f/plane/reconcile_every_15min", "f/wiki/freshness_every_15min"}
    text = (ROOT / "scripts/windmill-admin.py").read_text()
    assert '"DELETE"' not in text and "/delete" not in text, "publishing never deletes"
    assert "print(token" not in text and "print(password" not in text


def main():
    try:
        chart()
    except ChartUnavailable as reason:  # the scripts' checks below need no chart
        print(f"SKIPPED: the chart rendering ({reason}); run tests/windmill-k3s.py where helm and the chart download are")
    admin_tool()
    access_and_database()
    scripts()
    print("PASS: Windmill chart pinned with single replicas, unprivileged workers, shared PostgreSQL over TLS, LAN-only route, "
          "helper roles without login, scripts in Git reading NetBox with the workspace token only")


if __name__ == "__main__":
    main()
