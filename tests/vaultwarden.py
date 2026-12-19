#!/usr/bin/env python3
"""Vaultwarden in its own container outside k3s (ADR-020, TASK-044): pinned image, vault in the shared
PostgreSQL, no secret in Git, nobody can register, firewall, edge route for the LAN, guarded Make targets. Offline."""
import configparser
import os
import re
import subprocess
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_container_module  # noqa: E402
ROLE = ROOT / "ansible/roles/vaultwarden"
PASSWORD = "p" * 40  # shape of a password, not one


def render(name):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values["vaultwarden_database_password"] = PASSWORD
    return env.from_string((ROLE / "templates" / name).read_text()).render(**values)


def main():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    # The strict module (WP #354): a mount point or device added on the host still shows in a plan.
    assert_container_module(ROOT / "terraform/stacks/vaultwarden", "vault", "lxc-container", "the container has no host mounts")
    assert re.fullmatch(r"docker\.io/vaultwarden/server:\d+\.\d+\.\d+", defaults["vaultwarden_image"]), "pinned release, never latest"
    assert "lookup('ansible.builtin.env', 'PG_APP_VAULTWARDEN_PASSWORD')" in defaults["vaultwarden_database_password"], "the password is never in Git"
    assert (defaults["vaultwarden_database_host"], defaults["vaultwarden_database_name"]) == ("192.168.0.60", "vaultwarden"), "vault in the shared PostgreSQL"
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    assert {"name": "vaultwarden"} in apps
    patroni = yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/defaults/main.yml").read_text())
    assert "192.168.0.31/32" in patroni["patroni_clients"], "the PostgreSQL servers admit the container, and only its address"
    assert '"192.168.0.31/24"' in (ROOT / "terraform/stacks/vaultwarden/terraform.tfvars.example").read_text()

    # The service: the image as an unprivileged user on a read-only root, registration off, no administration page.
    unit = configparser.RawConfigParser(strict=False)
    unit.optionxform = str
    text = render("vaultwarden.container.j2")
    unit.read_string(text)
    container = unit["Container"]
    settings = dict(line.split("=", 2)[1:] for line in text.splitlines() if line.startswith("Environment="))
    assert container["Image"] == defaults["vaultwarden_image"] and container["Network"] == "host" and container["User"] == "1000:1000"
    assert container["ReadOnly"] == "true" and container["DropCapability"] == "ALL" and container["NoNewPrivileges"] == "true"
    assert container["Volume"] == "/var/lib/vaultwarden:/data" and container["EnvironmentFile"] == "/etc/vaultwarden/vaultwarden.env"
    assert settings["DOMAIN"] == "https://vault.doku-lab.net" and settings["ROCKET_PORT"] == "8080"
    assert settings["SIGNUPS_ALLOWED"] == "false" and settings["INVITATIONS_ALLOWED"] == "false" and settings["SHOW_PASSWORD_HINT"] == "false"
    assert settings["IP_HEADER"] == "X-Forwarded-For", "the edge proxy passes the client's address"
    assert "ADMIN_TOKEN" not in text, "the administration page stays off"
    assert "postgresql://" not in text and PASSWORD not in text, "the database address with its password is only in the root-only file"
    assert unit["Service"]["Restart"] == "always" and unit["Install"]["WantedBy"] == "multi-user.target"

    firewall = render("firewall.nft.j2")
    assert "policy drop;" in firewall and "ip saddr 192.168.0.0/24 tcp dport 22 accept" in firewall
    assert "ip saddr { 192.168.0.72, 192.168.0.73, 192.168.0.39, 192.168.0.30 } tcp dport 8080 accept" in firewall, \
        "the edge pair, the workstation and agent-compute-01 only"

    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    for name in ("Check that the database password is in the environment", "Write the database address with its password"):
        assert tasks[name].get("no_log") is True, name
    secret = tasks["Write the database address with its password"]["ansible.builtin.copy"]
    assert secret["mode"] == "0600" and "sslmode=require" in secret["content"]
    assert tasks["Create the data directory"]["ansible.builtin.file"]["mode"] == "0700"

    # One deployment, served by the edge pair to the LAN only.
    assert not (ROOT / "services/vaultwarden").exists() and not (ROOT / "services/argocd/apps/vaultwarden.yaml").exists()
    site = next(s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"] if s["name"] == "vault")
    assert site == {"name": "vault", "backend": "http://192.168.0.31:8080", "lan_only": True, "hsts": True}
    assert "domain: vault.doku-lab.net, answer: 192.168.0.21" in (ROOT / "ansible/vars/dns.yml").read_text()
    assert not (ROOT / "services/ingress/legacy-routes.yaml").exists()

    environment = {k: v for k, v in os.environ.items() if k != "PG_APP_VAULTWARDEN_PASSWORD"}
    for target, variable in (("vaultwarden-secrets", "VAULTWARDEN_SECRETS_APPROVED"), ("vaultwarden-plan", "VAULTWARDEN_ALLOCATION_REVIEWED"),
                             ("vaultwarden-apply", "VAULTWARDEN_APPLY_APPROVED"), ("vaultwarden-configure", "VAULTWARDEN_CONFIGURE_APPROVED")):
        result = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True, env=environment)
        assert result.returncode != 0 and variable in result.stderr, target
    refused = subprocess.run(["make", "--no-print-directory", "vaultwarden-configure", "VAULTWARDEN_CONFIGURE_APPROVED=yes"],
                             cwd=ROOT, capture_output=True, text=True, env=environment)
    assert refused.returncode != 0 and "PG_APP_VAULTWARDEN_PASSWORD" in refused.stderr
    print("PASS: Vaultwarden pinned in its own container, vault in the shared PostgreSQL, no secret in Git, registration off, "
          "read-only unprivileged service behind the container's firewall, LAN-only edge route, Make guards")


if __name__ == "__main__":
    main()
