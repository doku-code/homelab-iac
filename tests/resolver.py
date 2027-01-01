#!/usr/bin/env python3
"""Guests keep resolving internal names (TASK-091, ADR-026 option (a)): the internal_resolvers role, its drop-in,
where it runs, and the roots whose resolver list puts a public server beside the internal pair.

Offline: no guest, no network, no loopback listener, no helm, no root. The role runs end to end with Ansible's local
connection against stub systemctl, ip, networkctl and resolvectl commands, in check mode and for real, writing its
drop-in into a temporary directory.
"""
import concurrent.futures
import functools
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import budget  # noqa: E402 - the workers a pool may start: TEST_JOBS or the granted CPUs (TASK-118)
ROLE = ROOT / "ansible/collections/ansible_collections/doku/infra/roles/internal_resolvers"
INPUTS = ROOT / "ansible/vars/internal-resolvers.yml"
PLAYBOOKS = ROOT / "ansible/playbooks"
ANSIBLE = str(ROOT / ".venv/bin/ansible-playbook")
PAIR = ["192.168.0.70", "192.168.0.71"]
PUBLIC = re.compile(r"^(?!10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)\d+\.\d+\.\d+\.\d+$")
UNIT = "10-netplan-eth0.network"

# Roots whose default list holds an internal server and a public one, and why each is covered or not.
# VM: systemd-networkd + systemd-resolved (sticky current server) -> the role, in the guest's own playbook and
# configure-resolver.yml. LXC: glibc reads /etc/resolv.conf in order on every lookup: no change. Home Assistant OS is
# not a Debian guest and runs no Ansible from this repository.
MIXED_ROOTS = {
    "observability": ("vm", "configure-observability.yml"),
    "phase": ("vm", "configure-phase.yml"),
    "authentik": ("vm", "configure-authentik.yml"),
    "disposable-vm": ("vm", "configure-disposable-vm.yml"),
    "provisioning": ("vm", "configure-provisioning.yml"),
    "edge": ("lxc", "configure-edge.yml"),
    "vaultwarden": ("lxc", "configure-vaultwarden.yml"),
    "media": ("lxc", "configure-media.yml"),
    "home-assistant": ("haos", None),
}

# Stand-ins for the guest's commands. They answer like systemd 257 and iproute2 on a Debian 13 VM (fact C of the
# review: the netplan-generated unit, search domain doku-lab.net) and log every call to $STUB/log.
STUB = r"""#!/bin/sh
echo "$(basename "$0") $*" >> "$STUB/log"
case "$(basename "$0") $*" in
  "systemctl is-active systemd-networkd") cat "$STUB/networkd"; [ "$(cat "$STUB/networkd")" = active ] ;;
  "ip -o -4 route show default") cat "$STUB/routes" ;;
  "ip -o -4 addr show dev eth0")
    if [ -f "$STUB/reloaded" ] && [ -f "$STUB/address-after" ]; then cat "$STUB/address-after"
    else echo "2: eth0    inet 192.168.0.55/24 brd 192.168.0.255 scope global eth0\       valid_lft forever preferred_lft forever"; fi ;;
  "networkctl status --no-pager eth0")
    state="routable (configured)"
    if [ -f "$STUB/reloaded" ]; then
      n=$(cat "$STUB/configuring" 2>/dev/null || echo 0)
      if [ -f "$STUB/never-configured" ]; then state="configuring (configuring)"
      elif [ "$n" -gt 0 ]; then state="configuring (configuring)"; echo $((n - 1)) > "$STUB/configuring"; fi
    fi
    printf '%s\n' "* 2: eth0" "                   Link File: /usr/lib/systemd/network/99-default.link" \
      "                Network File: $STUB/run/10-netplan-eth0.network" "                       State: $state" \
      "                 DNS Domain: doku-lab.net"
    cat "$STUB/status-extra" 2>/dev/null; true ;;
  "networkctl reload") touch "$STUB/reloaded"; echo 2 > "$STUB/configuring" ;;
  "resolvectl dns eth0")
    if [ -f "$STUB/reloaded" ] && [ ! -f "$STUB/dns-stuck" ]; then echo "Link 2 (eth0): 192.168.0.70 192.168.0.71"
    else echo "Link 2 (eth0): 192.168.0.70 192.168.0.71 9.9.9.9"; fi ;;
  "resolvectl dns")
    echo "Global: $(cat "$STUB/global" 2>/dev/null)"
    if [ -f "$STUB/reloaded" ]; then echo "Link 2 (eth0): 192.168.0.70 192.168.0.71"
    else echo "Link 2 (eth0): 192.168.0.70 192.168.0.71 9.9.9.9"; fi
    echo "Link 3 (docker0):" ;;
  *) echo "unexpected: $(basename "$0") $*" >&2; exit 99 ;;
esac
"""


def default_lists(root):
    """Every literal list of resolver addresses a root defines (variable defaults and inline profiles)."""
    text = "\n".join(p.read_text() for p in sorted((ROOT / "terraform/stacks" / root).glob("*.tf")))
    lists = [json.loads(m.group(1)) for m in re.finditer(r'variable "dns_servers" \{.*?default\s*=\s*(\[[^\]]*\])', text, re.S)]
    return lists + [json.loads(m.group(1)) for m in re.finditer(r"dns_servers\s*=\s*(\[[^\]]*\])", text)]


def roles_of(playbook):
    return [r if isinstance(r, str) else r["role"] for play in yaml.safe_load((PLAYBOOKS / playbook).read_text()) for r in play.get("roles", [])]


def roots():
    mixed = {}
    for directory in sorted(p for p in (ROOT / "terraform/stacks").iterdir() if p.is_dir()):
        for servers in default_lists(directory.name):
            if any(PUBLIC.match(s) for s in servers) and not all(PUBLIC.match(s) for s in servers):
                mixed[directory.name] = servers
    assert set(mixed) == set(MIXED_ROOTS), f"a root lists a public resolver beside an internal one: classify it here {sorted(set(mixed) ^ set(MIXED_ROOTS))}"
    for root, (kind, playbook) in MIXED_ROOTS.items():
        roles = roles_of(playbook) if playbook else []
        if kind == "vm":
            assert set(PAIR) <= set(mixed[root]), root
            assert roles.index("doku.infra.internal_resolvers") == roles.index("doku.infra.headless_baseline") + 1, \
                f"{playbook}: the resolvers right after the baseline, so a new guest is born with them"
        else:
            assert "doku.infra.internal_resolvers" not in roles, f"{playbook}: {root} runs no systemd-networkd ({kind})"
    # The DNS guests ask public resolvers only, so they never depend on themselves; their playbook leaves them alone.
    assert default_lists("dns") == [["9.9.9.9", "1.1.1.1"]] and "doku.infra.internal_resolvers" not in roles_of("configure-dns.yml")
    (play,) = yaml.safe_load((PLAYBOOKS / "configure-resolver.yml").read_text())
    assert play["hosts"] == "observability:phase:authentik:disposable" and play["roles"] == ["doku.infra.internal_resolvers"] and play["become"] is True
    assert not (ROOT / "ansible/roles/resolver_routing").exists(), "option (b)'s role is gone"
    return mixed


def defaults_and_template():
    defaults = {**yaml.safe_load((ROLE / "defaults/main.yml").read_text()), **yaml.safe_load(INPUTS.read_text())}
    assert defaults["internal_resolvers_servers"] == PAIR, "the pair only: no shared address, no public resolver"
    assert defaults["internal_resolvers_network_dir"] == "/etc/systemd/network" and defaults["internal_resolvers_owner"] == "root"
    handlers = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
    assert handlers == [{"name": "Reload systemd-networkd", "ansible.builtin.command": {"argv": ["networkctl", "reload"]}, "changed_when": True}]
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks] + [t["name"] for t in tasks[-1]["block"]]
    # Every check before the first change (review finding 4).
    first_change = names.index("Create the drop-in directory")
    for check in ("Refuse an excluded host, a host that is one of the servers, and a public server in the list",
                  "Refuse anything but one interface with a default route", "Refuse a link that no .network file configures",
                  "Refuse a link configured by DHCPv4"):
        assert names.index(check) < first_change, check


def ansible(base, task_vars=None, check=False, host="guest", host_vars=None, expect_ok=True):
    """Run the role on a stub guest; returns (output, recap of the host)."""
    inventory = {"all": {"hosts": {"guest": {"ansible_connection": "local", "ansible_host": "192.168.0.55",
                                             "ansible_python_interpreter": str(ROOT / ".venv/bin/python"), **(host_vars or {})}},
                         "children": {"dns": {"hosts": {"dns-01": {"ansible_connection": "local", "ansible_host": "192.168.0.70",
                                                                   "ansible_python_interpreter": str(ROOT / ".venv/bin/python")}}}}}}
    (base / "inventory.json").write_text(json.dumps(inventory))
    (base / "play.yml").write_text(yaml.safe_dump([{"hosts": host, "gather_facts": False, "vars_files": [str(INPUTS)],
                                               "roles": ["doku.infra.internal_resolvers"]}]))
    (base / "vars.json").write_text(json.dumps({"internal_resolvers_network_dir": str(base / "network"),
                                                "internal_resolvers_wait_retries": 4, "internal_resolvers_wait_delay": 0,
                                                "internal_resolvers_owner": os.getuid() and __import__("pwd").getpwuid(os.getuid()).pw_name or "root",
                                                **(task_vars or {})}))
    args = [ANSIBLE, "-i", str(base / "inventory.json"), str(base / "play.yml"), "-e", f"@{base / 'vars.json'}"] + (["--check", "--diff"] if check else [])
    result = subprocess.run(args, capture_output=True, text=True, cwd=ROOT,
                            env={**os.environ, "ANSIBLE_NOCOLOR": "1",
                                 "PATH": f"{base / 'bin'}:{os.environ['PATH']}", "STUB": str(base)})
    output = result.stdout + result.stderr
    assert (result.returncode == 0) == expect_ok, output[-2500:]
    recap = re.search(rf"^{host}\s*:\s*(.+)$", result.stdout, re.M)
    return output, (dict(re.findall(r"(\w+)=(\d+)", recap.group(1))) if recap else {})


def guest(directory, networkd="active", routes="default via 192.168.0.1 dev eth0 proto static\n", dhcp=None):
    base = Path(directory)
    (base / "bin").mkdir(exist_ok=True)
    for name in ("systemctl", "ip", "networkctl", "resolvectl"):
        path = base / "bin" / name
        path.write_text(STUB)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    (base / "networkd").write_text(networkd + "\n")
    (base / "routes").write_text(routes)
    (base / "log").write_text("")
    (base / "network").mkdir(exist_ok=True)
    (base / "run").mkdir(exist_ok=True)
    (base / "run" / UNIT).write_text("[Match]\nName=eth0\n\n[Network]\n" + (dhcp or "") +
                                     "Address=192.168.0.55/24\nGateway=192.168.0.1\nDNS=192.168.0.70\nDNS=192.168.0.71\nDNS=9.9.9.9\nDomains=doku-lab.net\n")
    return base


def log(base):
    return (base / "log").read_text().splitlines()


def end_to_end():
    dropin = Path(UNIT + ".d") / "50-internal-resolvers.conf"
    expected = ["[Network]", "DNS=", "DNS=192.168.0.70", "DNS=192.168.0.71"]

    # Check mode on a fresh guest (review finding 3): a diff, no failure, nothing written, networkd not reloaded.
    def check_mode_on_a_fresh_guest():
        with tempfile.TemporaryDirectory() as d:
            base = guest(d)
            output, recap = ansible(base, check=True)
            assert "would be:" in output and "DNS=192.168.0.70" in output and not (base / "network" / dropin).exists()
            assert "networkctl reload" not in log(base) and recap["failed"] == "0" and recap["changed"] == "2", recap
            assert "Wait for networkd to finish configuring the link" in output and not [c for c in log(base) if c.startswith("resolvectl")]

    # For real: the drop-in, one reload, then the checks of the list, the address and the default route; a second run
    # changes nothing. Check mode afterwards shows no difference.
    def for_real_then_idempotent():
        with tempfile.TemporaryDirectory() as d:
            base = guest(d)
            output, recap = ansible(base)
            lines = [line for line in (base / "network" / dropin).read_text().splitlines() if line and not line.startswith("#")]
            assert lines == expected, lines
            assert log(base).count("networkctl reload") == 1 and recap["changed"] == "3" and recap["failed"] == "0", recap
            calls = log(base)
            assert calls.index("networkctl reload") > calls.index("ip -o -4 addr show dev eth0"), "the address is read before"
            # The stand-in answers "configuring" twice after the reload: the role waits, then reads the list (finding 1).
            after = calls[calls.index("networkctl reload"):]
            assert after.count("networkctl status --no-pager eth0") == 3 and after.index("resolvectl dns eth0") > after.index("networkctl status --no-pager eth0")
            assert "resolvectl dns" in after and "ip -o -4 route show default" in after, after
            (base / "log").write_text("")
            output, recap = ansible(base)
            assert "networkctl reload" not in log(base) and recap["changed"] == "0", recap
            output, recap = ansible(base, check=True)
            assert recap["changed"] == "0", recap

    # The reload did not leave the pair alone on the link, or the address changed: the run fails, after the reload.
    # A link that never reaches the configured state, or a public server left globally: the same, with what did not hold
    # and how to look at it.
    failures = (("dns-stuck", "", "Wait for the link to list the internal pair only"),
                ("address-after", "2: eth0    inet 192.168.0.99/24 scope global eth0\n", "Check that the interface keeps its addresses"),
                ("never-configured", "", "Wait for networkd to finish configuring the link"),
                ("global", "9.9.9.9", "Check that no link and no global setting lists another server"))

    def failure_after_the_reload(marker, content, failed):
        with tempfile.TemporaryDirectory() as d:
            base = guest(d)
            (base / marker).write_text(content)
            output, _ = ansible(base, expect_ok=False)
            assert "after the reload" in output and failed in output and "journalctl -u systemd-networkd" in output, output[-1500:]
            assert "Rollback: rm" in output and log(base).count("networkctl reload") == 1

    # A DHCPv4 link, in the unit or in networkctl's status: refused before any change (finding 2).
    dhcp_links = (({"dhcp": "DHCP=ipv4\n"}, None), ({}, "        DHCPv4 Client ID: IAID:0x1/DUID\n"))

    def dhcp_refused(kwargs, extra):
        with tempfile.TemporaryDirectory() as d:
            base = guest(d, **kwargs)
            if extra:
                (base / "status-extra").write_text(extra)
            output, _ = ansible(base, expect_ok=False)
            assert "uses DHCPv4" in output and not any((base / "network").iterdir()) and "networkctl reload" not in log(base), output[-800:]

    # A guest without systemd-networkd (a container): reported, nothing read beyond that, nothing written.
    def without_networkd():
        with tempfile.TemporaryDirectory() as d:
            base = guest(d, networkd="inactive")
            output, recap = ansible(base)
            assert "systemd-networkd is not running" in output and "systemctl is-active systemd-networkd" in log(base)
            assert not [c for c in log(base) if c.startswith(("networkctl", "resolvectl", "ip -o"))], log(base)
            assert recap["changed"] == "0" and not any((base / "network").iterdir())

    # Refused before any change: two interfaces with a default route; a DNS guest by group or by address; a public server.
    def two_default_routes():
        with tempfile.TemporaryDirectory() as d:
            base = guest(d, routes="default via 192.168.0.1 dev eth0\ndefault via 10.0.0.1 dev eth1\n")
            output, _ = ansible(base, expect_ok=False)
            assert "one interface with a default route" in output and not any((base / "network").iterdir())

    dns_guests = ({"host": "dns-01"}, {"host_vars": {"ansible_host": "192.168.0.71"}},
                  {"task_vars": {"internal_resolvers_servers": ["192.168.0.70", "9.9.9.9"]}})

    def never_on_a_dns_guest(kwargs):
        with tempfile.TemporaryDirectory() as d:
            base = guest(d)
            output, _ = ansible(base, expect_ok=False, **kwargs)
            assert "never on a host of a group in internal_resolvers_excluded_groups" in output and not [c for c in log(base) if c != "ip link"], kwargs

    # Every case has its own stub guest in its own directory: they run side by side.
    cases = [check_mode_on_a_fresh_guest, for_real_then_idempotent, without_networkd, two_default_routes]
    cases += [functools.partial(failure_after_the_reload, *item) for item in failures]
    cases += [functools.partial(dhcp_refused, *item) for item in dhcp_links]
    cases += [functools.partial(never_on_a_dns_guest, item) for item in dns_guests]
    jobs = budget.jobs(len(cases))
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        for future in [pool.submit(case) for case in cases]:
            future.result()

def syntax_and_make():
    result = subprocess.run([ANSIBLE, "--syntax-check", "-i", "ansible/inventories/homelab.yml", "ansible/playbooks/configure-resolver.yml"],
                            capture_output=True, text=True, cwd=ROOT, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"^RESOLVER_ROOTS := observability phase authentik$", (ROOT / "Makefile").read_text(), re.M)
    result = subprocess.run(["make", "--no-print-directory", "resolver-configure"], cwd=ROOT, capture_output=True, text=True,
                            env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
    assert result.returncode != 0 and "RESOLVER_CONFIGURE_APPROVED" in result.stderr, result.stderr


def main():
    mixed = roots()
    defaults_and_template()
    end_to_end()
    syntax_and_make()
    print(f"PASS: {len(mixed)} roots with a public resolver beside the internal pair classified; the role run end to end on a "
          "stub guest (check mode diff on a fresh guest, drop-in, one reload, list/address/route checked, idempotent, "
          "waits for the configured state, no other server anywhere, skip without networkd, refusals before any change "
          "including DHCPv4); Make guard")


if __name__ == "__main__":
    main()
