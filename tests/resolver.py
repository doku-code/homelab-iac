#!/usr/bin/env python3
"""Guests keep resolving internal names (TASK-091, ADR-026): the resolver_routing role, its drop-in, where it runs,
and the roots whose resolver list puts a public server beside the internal pair.

Offline: no guest, no network, no loopback listener, no helm. Ansible runs with the local connection only.
"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/resolver_routing"
PLAYBOOKS = ROOT / "ansible/playbooks"
ANSIBLE = str(ROOT / ".venv/bin/ansible-playbook")
INTERNAL = {"192.168.0.20", "192.168.0.70", "192.168.0.71"}
PUBLIC = re.compile(r"^(?!10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)\d+\.\d+\.\d+\.\d+$")

# Roots whose default list holds an internal server and a public one, and why each is covered or not.
# VM: systemd-resolved, sticky current server -> the role, in the guest's own playbook and configure-resolver.yml.
# LXC: glibc reads /etc/resolv.conf in order on every lookup (no current server to get stuck on): no change.
# Home Assistant OS is not a Debian guest and runs no Ansible from this repository.
MIXED_ROOTS = {
    "observability": ("vm", "configure-observability.yml"),
    "phase": ("vm", "configure-phase.yml"),
    "authentik": ("vm", "configure-authentik.yml"),
    "disposable-vm": ("vm", "configure-disposable-vm.yml"),
    "edge": ("lxc", "configure-edge.yml"),
    "vaultwarden": ("lxc", "configure-vaultwarden.yml"),
    "media": ("lxc", "configure-media.yml"),
    "home-assistant": ("haos", None),
}


def default_lists(root):
    """Every literal list of resolver addresses a root defines (variable defaults and inline profiles)."""
    text = "\n".join(p.read_text() for p in sorted((ROOT / "terraform/stacks" / root).glob("*.tf")))
    lists = []
    for match in re.finditer(r'variable "dns_servers" \{.*?default\s*=\s*(\[[^\]]*\])', text, re.S):
        lists.append(json.loads(match.group(1)))
    for match in re.finditer(r"dns_servers\s*=\s*(\[[^\]]*\])", text):
        lists.append(json.loads(match.group(1)))
    return lists


def roots():
    """The roots, their resolver lists and the playbook coverage."""
    mixed = {}
    for directory in sorted((ROOT / "terraform/stacks").iterdir()):
        for servers in default_lists(directory.name) if directory.is_dir() else []:
            if any(PUBLIC.match(s) for s in servers) and not all(PUBLIC.match(s) for s in servers):
                mixed[directory.name] = servers
    assert set(mixed) == set(MIXED_ROOTS), f"a root lists a public resolver beside an internal one: classify it here {sorted(set(mixed) ^ set(MIXED_ROOTS))}"
    for root, (kind, playbook) in MIXED_ROOTS.items():
        roles = []
        if playbook:
            for play in yaml.safe_load((PLAYBOOKS / playbook).read_text()):
                roles += [r if isinstance(r, str) else r["role"] for r in play.get("roles", [])]
        if kind == "vm":
            assert "doku.infra.headless_baseline" in roles and roles.index("resolver_routing") == roles.index("doku.infra.headless_baseline") + 1, \
                f"{playbook}: the routing right after the baseline, so a new guest is born with it"
        else:
            assert "resolver_routing" not in roles, f"{playbook}: {root} runs no systemd-resolved ({kind})"
    # The DNS guests ask public resolvers only, so they never depend on themselves; their playbook leaves them alone.
    assert default_lists("dns") == [["9.9.9.9", "1.1.1.1"]]
    dns_roles = [r if isinstance(r, str) else r["role"] for play in yaml.safe_load((PLAYBOOKS / "configure-dns.yml").read_text()) for r in play.get("roles", [])]
    assert "resolver_routing" not in dns_roles
    # The standalone playbook covers exactly the VM groups of the mixed roots.
    (play,) = yaml.safe_load((PLAYBOOKS / "configure-resolver.yml").read_text())
    assert play["hosts"] == "observability:phase:authentik:disposable" and play["roles"] == ["resolver_routing"] and play["become"] is True
    return mixed


def dropin(**overrides):
    values = {**yaml.safe_load((ROLE / "defaults/main.yml").read_text()), **overrides}
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(pattern, replacement, value)
    return env.from_string((ROLE / "templates/internal-names.conf.j2").read_text()).render(**values)


def rendered():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert set(defaults["resolver_routing_servers"]) == INTERNAL and defaults["resolver_routing_servers"][0] == "192.168.0.20"
    assert defaults["resolver_routing_domains"] == ["doku-lab.net", "home.arpa", "0.168.192.in-addr.arpa"]
    dns_names = {r["domain"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert all(any(n == d or n.endswith("." + d) for d in defaults["resolver_routing_domains"]) for n in dns_names), \
        "every local answer of the LAN DNS is under a routed domain"
    assert defaults["resolver_routing_dropin"].startswith("/etc/systemd/resolved.conf.d/") and defaults["resolver_routing_dropin"].endswith(".conf")
    text = dropin()
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert lines == ["[Resolve]", "DNS=192.168.0.20 192.168.0.70 192.168.0.71",
                     "Domains=~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa"], lines
    assert "FallbackDNS" not in text and "9.9.9.9" not in text
    # Option (a) of ADR-026 is one variable: the route-only root domain sends every name to the internal servers.
    assert "Domains=~.\n" in dropin(resolver_routing_domains=["."])


def ansible(playbook, extra_vars, expect_ok):
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        (base / "inventory.json").write_text(json.dumps({"all": {"hosts": {"guest": {"ansible_connection": "local"}},
                                                                 "children": {"dns": {"hosts": {"dns-01": {"ansible_connection": "local"}}}}}}))
        (base / "play.yml").write_text(yaml.safe_dump(playbook))
        (base / "vars.json").write_text(json.dumps(extra_vars))
        result = subprocess.run([ANSIBLE, "-i", str(base / "inventory.json"), str(base / "play.yml"), "-e", f"@{base / 'vars.json'}"],
                                capture_output=True, text=True, cwd=ROOT,
                                env={**os.environ, "ANSIBLE_NOCOLOR": "1", "ANSIBLE_ROLES_PATH": str(ROOT / "ansible/roles")})
        assert (result.returncode == 0) == expect_ok, result.stdout[-1500:] + result.stderr[-800:]
        return result.stdout


def tasks():
    """The role's guards, evaluated by Ansible itself on synthetic input (nothing is written: only the assert tasks run)."""
    role_tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in role_tasks}
    block = {t["name"]: t for t in by_name["Route the internal names to the internal servers only"]["block"]}
    assert by_name["Route the internal names to the internal servers only"]["when"] == "resolver_routing_active.stdout == 'active'"
    probe = by_name["Find out whether systemd-resolved answers this guest's lookups"]
    assert probe["check_mode"] is False and probe["changed_when"] is False and probe["failed_when"] is False
    assert block["Write the routing of the internal names"]["notify"] == "Restart systemd-resolved"
    assert block["Write the routing of the internal names"]["ansible.builtin.template"]["mode"] == "0644"
    read = block["Read the routing domains of every link"]
    assert read["ansible.builtin.command"]["argv"] == ["resolvectl", "domain"] and read["check_mode"] is False and read["changed_when"] is False
    handlers = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
    assert handlers == [{"name": "Restart systemd-resolved", "ansible.builtin.systemd_service": {"name": "systemd-resolved", "state": "restarted"}}]

    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    guard = by_name["Refuse a DNS guest and a public server in the internal list"]
    links = block["Refuse a link that also routes an internal domain"]

    def play(hosts, task, **extra):
        return [{"hosts": hosts, "gather_facts": False, "vars": defaults, "tasks": [task]}], extra

    ansible(*play("guest", guard), expect_ok=True)
    ansible(*play("dns-01", guard), expect_ok=False)  # a DNS guest must not depend on itself
    ansible(*play("guest", guard, resolver_routing_servers=["192.168.0.70", "9.9.9.9"]), expect_ok=False)
    clean = "Global: ~doku-lab.net ~home.arpa ~0.168.192.in-addr.arpa\nLink 2 (eth0):\nLink 3 (docker0):"
    ansible(*play("guest", links, resolver_routing_links={"stdout": clean, "stdout_lines": clean.splitlines()}), expect_ok=True)
    for bad in ("Link 2 (eth0): doku-lab.net", "Link 2 (eth0): ~home.arpa lan"):
        output = "Global: ~doku-lab.net\n" + bad
        ansible(*play("guest", links, resolver_routing_links={"stdout": output, "stdout_lines": output.splitlines()}), expect_ok=False)


def syntax_and_make():
    for playbook in ("configure-resolver.yml",):
        result = subprocess.run([ANSIBLE, "--syntax-check", "-i", "ansible/inventories/homelab.yml", f"ansible/playbooks/{playbook}"],
                                capture_output=True, text=True, cwd=ROOT, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        assert result.returncode == 0, result.stdout + result.stderr
    makefile = (ROOT / "Makefile").read_text()
    assert re.search(r"^RESOLVER_ROOTS := observability phase authentik$", makefile, re.M)
    result = subprocess.run(["make", "--no-print-directory", "resolver-configure"], cwd=ROOT, capture_output=True, text=True,
                            env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
    assert result.returncode != 0 and "RESOLVER_CONFIGURE_APPROVED" in result.stderr, result.stderr


def main():
    mixed = roots()
    rendered()
    tasks()
    syntax_and_make()
    print(f"PASS: {len(mixed)} roots with a public resolver beside the internal pair classified, the VMs' playbooks route "
          "internal names to the internal servers only, the drop-in, the DNS guests left alone, the role's guards, Make guard")


if __name__ == "__main__":
    main()
