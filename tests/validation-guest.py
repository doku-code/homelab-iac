#!/usr/bin/env python3
"""The merge gate's validation guest (TASK-118, docs/guides/validation-guest.md), offline: no host, no key, no
credential. `make validation-guest-check` runs it after the root's mocked `tofu test` and the playbook's syntax check.

It checks what the root's own tests cannot:
- one allocation, the same everywhere: the root's VMID and address, NetBox's range, context and iac root, and the two
  CI roots that no longer admit 305/.35;
- the role reuses the agent_worker role's merge_gate tasks (never a copy) with the driving account in the lead's part,
  and holds nothing of a runner or a secret;
- the sudo rule names exactly the commands scripts/lead-integrate.sh runs with `sudo -n`;
- the packet filter, rendered from the role's template: its denied destinations are main's GATE_NETWORK (the fallback)
  or what the proof derived, and on the LAN it admits only the resolver and the edge on 443, SSH from the workstation
  and the node exporter for the observability VM;
- the integrations: scrape target, Homepage card and status line, OS patching class, Renovate, CI and harness entries;
- the Make targets' guards refuse without their approvals, and the plan passes available_mib and runs the preflight
  before printing a checksum.
"""
import importlib.util
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/validation_guest"
STACK = ROOT / "terraform/stacks/validation-guest"
NAME, VMID, ADDRESS, NODE = "validation-01", 305, "192.168.0.35", "pve-compute"
LEAD, READER, RESOLVER, EDGE = "192.168.0.39", "192.168.0.55", "192.168.0.20", "192.168.0.21"


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


def steps_module():
    spec = importlib.util.spec_from_file_location("merge_gate_steps", ROOT / "scripts/merge-gate-steps.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_one_allocation():
    variables = (STACK / "variables.tf").read_text()
    assert f"var.vm_id == {VMID}" in variables and f'var.ipv4 == "{ADDRESS}/24"' in variables
    assert f'var.node == "{NODE}"' in variables and f'var.name == "{NAME}"' in variables
    # The guard against overcommitting the host: available_mib has no default.
    block = variables.split('variable "available_mib" {', 1)[1].split("\n}\n", 1)[0]
    assert not re.search(r"^\s*default\s*=", block, re.M), "available_mib must stay without a default"
    assert "var.memory_mib + var.host_reserve_mib <= var.available_mib" in variables
    assert re.search(r'variable "memory_mib" \{[^}]*default\s+= 4096', variables)
    assert re.search(r'variable "cores" \{[^}]*default\s+= 12', variables)
    assert re.search(r'variable "disk_gb" \{[^}]*default\s+= 32', variables)

    seed = load("services/netbox/inventory.yaml")
    ranges = {(r["start"], r["end"]): r for r in seed["ranges"]}
    assert ranges[(ADDRESS, ADDRESS)]["role"] == "validation-guest"
    assert ranges[("192.168.0.33", "192.168.0.34")]["role"] == "ci-runner", "the CI runner range ends at .34"
    for (start, end), r in ranges.items():
        if (start, end) != (ADDRESS, ADDRESS):
            assert not ipaddress.ip_address(start) <= ipaddress.ip_address(ADDRESS) <= ipaddress.ip_address(end), r
    contexts = {c["name"]: c for c in seed["config_contexts"]}
    provisioning = contexts["role-validation-guest"]["data"]["provisioning"]
    assert provisioning["vmid_range"] == [VMID, VMID] and provisioning["proxmox_hosts"] == [NODE]
    assert provisioning["opentofu_root"] == "terraform/stacks/validation-guest" and provisioning["ansible_group"] == "validation_guest"
    others = [c for c in contexts.values() if c is not contexts["role-validation-guest"] and "provisioning" in c.get("data", {})]
    assert not any(c["data"]["provisioning"]["vmid_range"][0] <= VMID <= c["data"]["provisioning"]["vmid_range"][1] for c in others)
    roots = {r["root"]: r for r in seed["iac_roots"]}
    assert roots["validation-guest"] == {"root": "validation-guest", "group": "validation_guest", "role": "validation-guest",
                                         "platform": "debian-13", "unapplied": True}
    assert "validation-guest" in {r["slug"] for r in seed["roles"]}
    generated = load("services/netbox/doku-netbox.yaml")
    assert any(r["start"] == ADDRESS and r["role"] == "validation-guest" for r in generated["ranges"]), \
        "run scripts/netbox-sync.py doku-config"

    # Neither CI root admits the slot any more.
    pool = (ROOT / "terraform/stacks/ci-runner-pool/variables.tf").read_text()
    assert "^ci-runner-0[23]$" not in pool and '"^ci-runner-02$"' in pool
    runner = (ROOT / "terraform/stacks/ci-runner/variables.tf").read_text()
    assert "var.profile.vm_id <= 304" in runner and "3[34]/24" in runner


def test_role_reuses_the_gate_tasks():
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    include = [t for t in tasks if "ansible.builtin.include_role" in t]
    assert len(include) == 1
    assert include[0]["ansible.builtin.include_role"] == {"name": "agent_worker", "tasks_from": "merge_gate.yml"}
    assert include[0]["vars"] == {"agent_worker_lead": "{{ validation_guest_driver }}", "agent_gate_review_tree": False}
    names = [t["name"] for t in tasks]
    # The account and its sudo rule exist before the proof runs as that account; the filter comes after the proof.
    assert names.index("Create the driving account (password locked, no privileged group)") < names.index(include[0]["name"])
    assert names.index("Allow the driving account the gate's root commands, without a password") < names.index(include[0]["name"])
    assert names.index(include[0]["name"]) < names.index("Write the packet filter")
    text = "\n".join(p.read_text() for p in ROLE.rglob("*") if p.is_file())
    # Reused, not copied: the gate's account, tools and mirror are defined only in agent_worker.
    for marker in ("agent_gate_tools:", "providers.tfrc", "--provider-locks", "gitleaks"):
        assert marker not in text, marker
    # Nothing of a runner, a registration or a secret.
    for marker in ("forgejo", "runner", "token", "secrets.py", "password:"):
        hits = [line for line in text.splitlines() if marker in line.lower() and not line.lstrip().startswith(("#", "//"))]
        if marker == "password:":
            hits = [h for h in hits if '"!"' not in h]
        assert not hits, (marker, hits)
    gate = (ROOT / "ansible/roles/agent_worker/tasks/merge_gate.yml").read_text()
    review = gate.split("- name: Create the lead-owned review tree for worker verification", 1)[1].split("\n- name:", 1)[0]
    assert "when: agent_gate_review_tree | bool" in review
    assert load("ansible/roles/agent_worker/defaults/main.yml")["agent_gate_review_tree"] is True
    budget = (ROOT / "ansible/roles/agent_worker/tasks/main.yml").read_text()
    assert "import_tasks: budget.yml" in budget and "budget" not in (ROLE / "tasks/main.yml").read_text().replace(
        "No execution budget (budget.yml)", "")


def test_sudo_rule_is_lead_integrates_commands():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    script = (ROOT / "scripts/lead-integrate.sh").read_text()
    used = set(re.findall(r"\bsudo -n (?!itself)([a-z][a-z-]*)", script))
    argv = re.search(r"gate_argv=\((\S+)", script).group(1)
    assert '"${gate_argv[@]}"' in script and argv == "systemd-run"
    used.add(argv)
    granted = {Path(c).name for c in defaults["validation_guest_sudo_commands"]}
    assert granted == used, f"the sudo rule grants {sorted(granted)}, lead-integrate.sh runs {sorted(used)} with sudo -n"
    assert all(c.startswith("/usr/bin/") for c in defaults["validation_guest_sudo_commands"])
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    rule = next(t for t in tasks if t["name"].startswith("Allow the driving account"))["ansible.builtin.copy"]
    assert rule["validate"] == "/usr/sbin/visudo -cf %s" and rule["mode"] == "0440" and rule["owner"] == "root"
    assert "ALL=(root) NOPASSWD: {{ validation_guest_sudo_commands | join(', ') }}" in rule["content"]
    keys = next(t for t in tasks if t["name"] == "Authorize the lead's key for the driving account")["ansible.builtin.copy"]
    assert keys["owner"] == "root" and keys["dest"].startswith("/etc/ssh/authorized_keys/")
    assert 'restrict,from="{{ validation_guest_lead_address }}" {{ validation_guest_driver_key }}' in keys["content"]
    sshd = next(t for t in tasks if t["name"].startswith("Harden SSH"))["ansible.builtin.copy"]["content"]
    for line in ("PasswordAuthentication no", "AllowAgentForwarding no", "AllowTcpForwarding no", "PermitRootLogin no",
                 "AuthorizedKeysFile /etc/ssh/authorized_keys/%u .ssh/authorized_keys"):
        assert line in sshd, line
    assert defaults["validation_guest_lead_address"] == LEAD
    key = next(t for t in tasks if t["name"] == "Require the driving account's Ed25519 public key")["ansible.builtin.assert"]
    pattern = re.search(r"match\('(.+)'\)", key["that"][1]).group(1)
    assert re.match(pattern, "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey lead@mgmt-control-01")
    for bad in ("-----BEGIN OPENSSH PRIVATE KEY-----", "ssh-rsa AAAAB3Nza lead@x",
                'command="sh" ssh-ed25519 AAAAC3Nza x', "ssh-ed25519 AAAA x\nssh-ed25519 BBBB y"):
        assert not re.match(pattern + r"\Z", bad), bad


def render(denied):
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.tests["search"] = lambda value, pattern: re.search(pattern, value) is not None
    template = env.from_string((ROLE / "templates/nftables.conf.j2").read_text())
    return template.render(**defaults, validation_guest_denied=denied)


def chain(text, name):
    return re.search(r"chain " + name + r" \{\n(.*?)\n  \}", text, re.S).group(1)


def test_packet_filter():
    steps = steps_module()
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert tuple(defaults["validation_guest_denied_fallback"]) == steps.GATE_NETWORK["deny"], \
        "the fallback is main's GATE_NETWORK deny list"
    assert steps.GATE_NETWORK["hosts"] == ("git.doku-lab.net",), "a new host of the steps needs a rule here"
    dns = load("ansible/vars/dns.yml")
    assert defaults["validation_guest_edge_address"] == EDGE and defaults["validation_guest_edge_ports"] == [443]
    assert defaults["validation_guest_resolver"] == RESOLVER and defaults["validation_guest_metrics_reader"] == READER
    assert f'default     = ["{RESOLVER}"]' in (STACK / "variables.tf").read_text()
    assert EDGE in (ROOT / "ansible/vars/dns.yml").read_text() and dns is not None

    for denied in (defaults["validation_guest_denied_fallback"],
                   defaults["validation_guest_denied_fallback"] + ["2001:db8::5/128", "203.0.113.7/32"]):
        text = render(denied)
        assert text.startswith("#!/usr/sbin/nft -f\n") and "\nflush ruleset\n" in text
        v4 = re.search(r"set denied_v4 \{.*?elements = \{ (.*?) \}", text, re.S).group(1).split(", ")
        v6 = re.search(r"set denied_v6 \{.*?elements = \{ (.*?) \}", text, re.S).group(1).split(", ")
        assert sorted(v4 + v6) == sorted(denied) and all(":" not in a for a in v4) and all(":" in a for a in v6)
        inbound = chain(text, "input")
        assert "policy drop;" in inbound
        accepts = [line.strip() for line in inbound.splitlines() if line.strip().endswith("accept")]
        assert accepts == [
            'iif "lo" accept', "ct state established,related accept",
            f"ip saddr {LEAD} tcp dport 22 accept", f"ip saddr {READER} tcp dport 9100 accept",
            "ip protocol icmp icmp type { echo-request, destination-unreachable, time-exceeded, parameter-problem } accept",
            "ip6 nexthdr icmpv6 icmpv6 type { echo-request, destination-unreachable, packet-too-big, time-exceeded, "
            "parameter-problem, nd-neighbor-solicit, nd-neighbor-advert, nd-router-advert } accept"], accepts
        assert "policy drop;" in chain(text, "forward") and "accept" not in chain(text, "forward")
        outbound = [line.strip() for line in chain(text, "output").splitlines() if line.strip() and not line.strip().startswith("type ")]
        assert outbound == [
            'oif "lo" accept', "ct state established,related accept", "ct state invalid drop",
            f"ip daddr {RESOLVER} udp dport 53 accept", f"ip daddr {RESOLVER} tcp dport 53 accept",
            f"ip daddr {EDGE} tcp dport {{ 443 }} accept",
            "ip6 nexthdr icmpv6 icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert, nd-router-solicit, mld2-listener-report } accept",
            "ip daddr @denied_v4 drop", "ip6 daddr @denied_v6 drop",
            "meta nfproto ipv4 accept", "meta nfproto ipv6 accept"], outbound
        # Every LAN address but the two admitted ones falls in a denied range: the Proxmox hosts, the workstation,
        # the other guests, the gateway.
        lan = ipaddress.ip_network("192.168.0.0/24")
        for host in (lan.network_address + 1, ipaddress.ip_address("192.168.0.14"), ipaddress.ip_address(LEAD)):
            assert any(host in ipaddress.ip_network(n) for n in v4), host

    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    write = next(t for t in tasks if t["name"] == "Write the packet filter")["ansible.builtin.template"]
    assert write["validate"] == "/usr/sbin/nft -c -f %s" and write["dest"] == "/etc/nftables.conf"
    source = next(t for t in tasks if t["name"].startswith("Take the denied destinations"))["ansible.builtin.set_fact"]
    assert "^IPAddressDeny=" in source["validation_guest_denied"] and "validation_guest_denied_fallback" in source["validation_guest_denied"]


def test_integrations():
    alloy = (ROOT / "services/observability/infrastructure.alloy").read_text()
    assert f'{{"__address__" = "{ADDRESS}:9100", "instance" = "{NAME}"}}' in alloy
    edge = load("ansible/vars/edge.yml")
    assert not any(ipaddress.ip_address(ADDRESS) in ipaddress.ip_network(n) for n in edge["edge_managed_hosts"]), \
        "candidate code runs on the guest: it pushes nothing"
    services = (ROOT / "services/homepage/config/services.yaml").read_text()
    assert "id: validation-guest-service" in services and "href: https://wiki.doku-lab.net/docs/guides/validation-guest" in services
    assert (ROOT / "docs/guides/validation-guest.md").exists(), "the card opens the guide"
    sources = json.loads((ROOT / "services/homepage/metrics/sources.json").read_text())
    assert sources["services"]["validation"] == {"label": "Validation guest", "kind": "hosts", "instances": [NAME]}
    assert '"validation-guest-service": "validation"' in (ROOT / "services/homepage/config/custom.js").read_text()
    patching = load("services/os-patching/inventory.yaml")
    classes = [c for c in patching["classes"] if {"group": "validation_guest"} in c["members"]]
    assert len(classes) == 1 and classes[0]["mechanism"] == "unattended-upgrades"
    renovate = json.loads((ROOT / "renovate.json").read_text())
    rules = [r for r in renovate["packageRules"] if "terraform/stacks/ci-runner-pool/**" in r.get("matchFileNames", [])]
    assert rules and all("terraform/stacks/validation-guest/**" in r["matchFileNames"] for r in rules)
    coverage = load("services/renovate/coverage.yaml")
    assert any("terraform/stacks/validation-guest/*.tf" in c.get("covers", []) for c in coverage["components"])
    validate = load(".forgejo/workflows/validate.yml")
    runs = [s.get("run") for job in validate["jobs"].values() for s in job["steps"]]
    assert "make validation-guest-check" in runs
    harness = load("harness.yaml")
    assert any(c["run"] == "make validation-guest-check" for c in harness["verification"]["commands"])
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert 'Unattended-Upgrade::Automatic-Reboot "false"' in tasks and 'APT::Periodic::Unattended-Upgrade "1"' in tasks


def make(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VALIDATION_GUEST_", "MGMT_", "INFISICAL_", "PROXMOX_"))}
    return subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, capture_output=True, text=True, env=env)


def test_make_guards():
    makefile = (ROOT / "Makefile").read_text()
    plan = makefile.split("\nvalidation-guest-plan:")[1].split("\n\n")[0]
    assert "-var available_mib=$(VALIDATION_GUEST_AVAILABLE_MIB)" in plan
    assert "scripts/ci-runner-pool-preflight.py --plan-json" in plan and "validation-guest.refused.tfplan" in plan
    assert plan.index("ci-runner-pool-preflight.py") < plan.index("shasum -a 256"), "no checksum for a refused plan"
    assert "NETBOX_ALLOCATION,validation-guest" in plan
    configure = makefile.split("\nvalidation-guest-configure:")[1].split("\n\n")[0]
    assert "ANSIBLE_HOST_KEY_CHECKING=True" in configure and "secrets.py" not in configure
    # The guards in their order, each before anything that reaches a host or a credential (read from the recipes, so no
    # approval is ever given here).
    def before_first_command(recipe, guards, first):
        positions = [recipe.index(g) for g in guards]
        assert positions == sorted(positions) and positions[-1] < recipe.index(first), (guards, first)
    before_first_command(plan, ['"$(VALIDATION_GUEST_ALLOCATION_REVIEWED)" = yes', "VALIDATION_GUEST_AVAILABLE_MIB)\" | grep -Eq '^[1-9][0-9]{2,4}$$'",
                                'case "$(VALIDATION_GUEST_PREFLIGHT)" in enforce|report', "$(MGMT_REQUIRE_SOURCE)"], "$(TOFU)")
    apply = makefile.split("\nvalidation-guest-apply:")[1].split("\n\n")[0]
    before_first_command(apply, ['"$(VALIDATION_GUEST_APPLY_APPROVED)" = yes', 'test -n "$(VALIDATION_GUEST_PLAN_SHA256)"',
                                 "$(MGMT_REQUIRE_SOURCE)", "shasum -a 256 -c"], "$(TOFU)")
    before_first_command(configure, ['"$(VALIDATION_GUEST_CONFIGURE_APPROVED)" = yes', 'test -f "$(VALIDATION_GUEST_DRIVER_KEY)"',
                                     'case "$(VALIDATION_GUEST_DRIVER_KEY)" in *.pub)'], "$(TOFU)")
    # The first guard of each, run: without its approval a target stops before any command.
    for args, message in ((["validation-guest-plan"], "VALIDATION_GUEST_ALLOCATION_REVIEWED=yes"),
                          (["validation-guest-apply"], "VALIDATION_GUEST_APPLY_APPROVED=yes"),
                          (["validation-guest-configure"], "VALIDATION_GUEST_CONFIGURE_APPROVED=yes")):
        result = make(*args)
        assert result.returncode != 0 and message in result.stderr, (args, result.stdout[-300:], result.stderr[-300:])
        assert "tofu" not in result.stdout and "ansible-playbook" not in result.stdout, args


def main():
    tests = [test_one_allocation, test_role_reuses_the_gate_tasks, test_sudo_rule_is_lead_integrates_commands,
             test_packet_filter, test_integrations, test_make_guards]
    for test in tests:
        test()
    print(f"validation-guest: {len(tests)} tests passed")


if __name__ == "__main__":
    sys.exit(main())
