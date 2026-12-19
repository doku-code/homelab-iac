#!/usr/bin/env python3
"""Phase on its own VM (ADR-020, TASK-043): the role, its Compose project, the edge route and the Make guards. Offline."""
import os
import re
import subprocess
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_protected_vm  # noqa: E402

ROLE = ROOT / "ansible/roles/phase_console"
SECRETS = {"phase_secret_key": "k" * 64, "phase_server_secret": "s" * 64, "phase_redis_password": "r" * 32, "phase_database_password": "d" * 32}


def render(name):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values.update(SECRETS)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**values)


def main():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    for name, variable in (("phase_secret_key", "PHASE_SECRET_KEY"), ("phase_server_secret", "PHASE_SERVER_SECRET"),
                           ("phase_redis_password", "PHASE_REDIS_PASSWORD"), ("phase_database_password", "PG_APP_PHASE_PASSWORD")):
        assert f"lookup('ansible.builtin.env', '{variable}')" in defaults[name], f"{name} is never in Git"
    # The release is pinned; the name and the database are the ones the chart in k3s used until 2026-12-02.
    assert re.fullmatch(r"v\d+\.\d+\.\d+", defaults["phase_version"]) and defaults["phase_host"] == "phase.doku-lab.net"
    assert (defaults["phase_database_host"], defaults["phase_database_name"], defaults["phase_database_user"]) == ("192.168.0.60", "phase", "phase")
    assert not (ROOT / "services/phase").exists() and not (ROOT / "services/argocd/apps/phase.yaml").exists(), "one deployment of the store, not two"
    patroni = yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/defaults/main.yml").read_text())
    assert "192.168.0.38/32" in patroni["patroni_clients"], "the PostgreSQL servers admit the VM, and only its address"
    example = (ROOT / "terraform/stacks/phase/terraform.tfvars.example").read_text()
    assert '"192.168.0.38/24"' in example and "vm_id      = 308" in example

    # The project: the publisher's services without their database, on the VM's network, Redis on the loopback.
    project = yaml.safe_load(render("compose.yml.j2"))
    services = project["services"]
    assert set(services) == {"redis", "migrations", "backend", "worker", "frontend"}, "no postgres and no nginx of its own"
    for name, service in services.items():
        assert service["network_mode"] == "host" and "ports" not in service, f"{name}: the VM's firewall is the only door"
        assert service["restart"] == ("no" if name == "migrations" else "unless-stopped")
    assert services["redis"]["env_file"] == "redis.env", "Redis gets its password and none of Phase's keys"
    assert "--bind 127.0.0.1" in services["redis"]["command"][2] and "--requirepass" in services["redis"]["command"][2]
    for name in ("migrations", "backend", "worker"):
        assert services[name]["image"] == f"docker.io/phasehq/backend:{defaults['phase_version']}" and services[name]["env_file"] == "phase.env"
        assert services[name]["environment"]["ALLOWED_HOSTS"] == "phase.doku-lab.net,127.0.0.1,localhost"
    assert services["backend"]["environment"]["EXTERNAL_MIGRATION"] == "true"
    assert services["backend"]["depends_on"]["migrations"]["condition"] == "service_completed_successfully"
    frontend = services["frontend"]
    assert frontend["image"] == f"docker.io/phasehq/frontend:{defaults['phase_version']}"
    assert frontend["environment"]["BACKEND_API_BASE"] == "http://127.0.0.1:8000"
    assert frontend["environment"]["NEXT_PUBLIC_BACKEND_API_BASE"] == "https://phase.doku-lab.net/service"
    # The password rule is rewritten at start and the container refuses to start when the code changed; a restarted
    # container, whose files are already rewritten, starts.
    script = frontend["command"][0]
    assert frontend["entrypoint"] == ["/bin/bash", "-euc"] and "min=10" in script and "minLength:16" in script
    assert script.count("exec /app/scripts/start.sh") == 2 and "exit 1" in script
    assert "$" not in render("compose.yml.j2").replace("$$", ""), "every dollar sign is doubled: Compose substitutes nothing, the shell in the container does"
    for secret in SECRETS.values():
        assert secret not in render("compose.yml.j2"), "keys only in the environment files"

    settings = dict(line.split("=", 1) for line in render("phase.env.j2").splitlines() if line and not line.startswith("#"))
    assert settings["DATABASE_HOST"] == "192.168.0.60" and settings["DATABASE_SSL"] == "True" and settings["REDIS_HOST"] == "127.0.0.1"
    assert settings["HOST"] == settings["SESSION_COOKIE_DOMAIN"] == "phase.doku-lab.net" and settings["ENABLE_PASSWORD_AUTH"] == "true"
    assert (settings["SECRET_KEY"], settings["SERVER_SECRET"]) == (SECRETS["phase_secret_key"], SECRETS["phase_server_secret"])

    firewall = render("firewall.nft.j2")
    assert "policy drop;" in firewall and "ip saddr 192.168.0.0/24 tcp dport 22 accept" in firewall
    assert "ip saddr { 192.168.0.72, 192.168.0.73, 192.168.0.39, 192.168.0.30 } tcp dport { 3000, 8000 } accept" in firewall, \
        "the edge pair, the workstation and agent-compute-01 only"
    assert "6379" not in firewall
    daemon = yaml.safe_load(render("daemon.json.j2"))
    assert daemon["iptables"] is False and daemon["bridge"] == "none", "Docker adds no network and no packet rule of its own"

    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    for name in ("Check that the four bootstrap secrets are in the environment", "Write Phase's settings and keys", "Write Redis' password"):
        assert tasks[name].get("no_log") is True, name
    for name in ("Write Phase's settings and keys", "Write Redis' password", "Write the Compose project"):
        module = tasks[name].get("ansible.builtin.template") or tasks[name]["ansible.builtin.copy"]
        assert module["mode"] == "0600", name
    order = list(tasks)
    assert order.index("Write the firewall") < order.index("Bring the project to the state of its files") < order.index("Wait until the backend answers")

    # The edge serves the name: the frontend, and the API under /service without the prefix, for the LAN only.
    site = next(s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"] if s["name"] == "phase")
    assert site == {"name": "phase", "backend": "http://192.168.0.38:3000", "lan_only": True,
                    "paths": [{"prefix": "/service", "backend": "http://192.168.0.38:8000", "strip": True}]}
    assert "domain: phase.doku-lab.net, answer: 192.168.0.21" in (ROOT / "ansible/vars/dns.yml").read_text()

    def make(*args, env=None):
        hidden = ("PHASE_SECRET_KEY", "PHASE_SERVER_SECRET", "PHASE_REDIS_PASSWORD", "PG_APP_PHASE_PASSWORD")
        return subprocess.run(["make", *args], cwd=ROOT, capture_output=True, text=True,
                              env={k: v for k, v in {**os.environ, **(env or {})}.items() if k not in hidden or env})
    # The guard is the module's: headless-vm carries prevent_destroy, headless-vm-disposable does not (WP #353).
    assert_protected_vm(ROOT / "terraform/stacks/phase", "phase", "the VM holds the secret store")
    for target, variable in (("phase-plan", "PHASE_ALLOCATION_REVIEWED"), ("phase-apply", "PHASE_APPLY_APPROVED"), ("phase-configure", "PHASE_CONFIGURE_APPROVED")):
        refused = make(target)
        assert refused.returncode != 0 and variable in refused.stderr, target
    refused = make("phase-configure", "PHASE_CONFIGURE_APPROVED=yes")
    assert refused.returncode != 0 and "PHASE_SECRET_KEY" in refused.stderr
    print("PASS: Phase on its VM, pinned release, containers on the VM's network behind its firewall, "
          "keys only from the environment, password rule kept, edge route with /service, Make guards")


if __name__ == "__main__":
    main()
