#!/usr/bin/env python3
"""The merge gate's validation guest (TASK-118, docs/guides/validation-guest.md), offline: no host, no key, no
credential. `make validation-guest-check` runs it after the root's mocked `tofu test` and the playbook's syntax check.

It checks what the root's own tests cannot:
- one allocation, the same everywhere: the root's VMID and address, NetBox's range, context and iac root, and the two
  CI roots that no longer admit 305/.35;
- the role reuses the agent_worker role's merge_gate tasks (never a copy) with the driving account in the lead's part,
  and holds nothing of a runner or a secret;
- the sudo rule names exactly the commands scripts/lead-integrate.sh runs with `sudo -n`, each in the narrow form of
  the runner review (regular expressions that admit the gate's command lines and nothing beside them);
- sshd is reloaded whenever its configuration changes, and gate-driver's keys come from the root-owned file only;
- the driving account's task leaves its supplementary groups alone (#799: `groups: []` with `append: false` took the
  gate's group away on every run until merge_gate.yml added it back); the exact membership is asserted after the
  include;
- the packet filter, rendered from the role's template: its denied destinations are main's GATE_NETWORK (the fallback)
  or what the proof derived, and on the LAN it admits only the resolver and the edge on 443, SSH from the workstation
  and the node exporter for the observability VM; it is loaded right after its template and asserted live; in check
  mode without the proof it is not compared (a message says so) instead of a "changed" from the fallback list, run
  with ansible-playbook on this host: a dry run with and without the proof's output, and a real run (#799);
- the integrations: scrape target, Homepage card and status line, OS patching class, Renovate, CI and harness entries;
- the Make targets' guards refuse without their approvals, and the plan passes available_mib and memory_mib and
  always runs the preflight (no report mode) before printing a checksum.
"""
import importlib.util
import ipaddress
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/validation_guest"
STACK = ROOT / "terraform/stacks/validation-guest"
NAME, VMID, ADDRESS, NODE = "validation-01", 305, "192.168.0.35", "pve-compute"
READER, RESOLVER, EDGE = "192.168.0.55", "192.168.0.20", "192.168.0.21"
# The lead's hosts: the workstation mgmt-control-01 and its successor agent-compute-01 while both run (#634).
LEADS = ("192.168.0.39", "192.168.0.30")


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
    memory = variables.split('variable "memory_mib" {', 1)[1].split("\n}\n", 1)[0]
    assert re.search(r"^\s*default\s+= 3500$", memory, re.M) and "var.memory_mib >= 2560" in memory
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
                                         "platform": "debian-13"}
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


RUN = "/srv/merge-gate/runs/run.0123456789ab.cd.123456.42"


def sudoers_admits(rule, command_line):
    r"""Whether one sudoers command specification admits a command line (sudo 1.9.10 semantics, enough for these
    rules: a bare command admits any arguments, ^…$ is a regular expression over the argument string with `\:` for
    `:`, anything else is literal)."""
    command, _, args = rule.partition(" ")
    line_command, _, line_args = command_line.partition(" ")
    if command != line_command:
        return False
    if not args:
        return True
    if args.startswith("^"):
        return re.fullmatch(args.replace("\\:", ":")[1:].rstrip("$"), line_args) is not None
    return args == line_args


def test_sudo_rule_is_lead_integrates_commands():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    script = (ROOT / "scripts/lead-integrate.sh").read_text()
    used = set(re.findall(r"\bsudo -n (?!itself)([a-z][a-z-]*)", script))
    argv = re.search(r"gate_argv=\((\S+)", script).group(1)
    assert '"${gate_argv[@]}"' in script and argv == "systemd-run"
    used.add(argv)
    rules = defaults["validation_guest_sudo_rules"]
    assert "validation_guest_sudo_commands" not in defaults, "one variable holds the rule set"
    granted = [Path(r.split(" ", 1)[0]).name for r in rules]
    assert sorted(granted) == sorted(used), f"the sudo rule grants {sorted(granted)}, lead-integrate.sh runs {sorted(used)} with sudo -n"
    assert all(r.startswith("/usr/bin/") for r in rules)
    # Only systemd-run is bare (it cannot be narrowed); every other rule is anchored or one exact line.
    bare = [r for r in rules if " " not in r]
    assert bare == ["/usr/bin/systemd-run"], bare
    for r in rules:
        args = r.partition(" ")[2]
        assert not args or (args.startswith("^") and args.endswith("$")) or "*" not in args, r
    admitted = [
        "/usr/bin/systemctl stop -- merge-gate-0123456789ab-candidate-steps-1-2.service",
        "/usr/bin/systemctl stop -- merge-gate-0123456789ab-main-steps-10-3.service",
        f"/usr/bin/rm -rf --one-file-system -- {RUN}",
        f"/usr/bin/install -d -o claude-gate -g claude-gate -m 0700 -- {RUN} {RUN}/home",
        f"/usr/bin/stat -c %U:%G:%a:%F -- {RUN}/home",
        f"/usr/bin/stat -c %U:%G:%a:%F -- {RUN}",
        "/usr/bin/find / /tmp /var/tmp /dev/shm /run -mindepth 1 -xdev -path /srv/merge-gate/runs -prune -o -user claude-gate -print",
    ]
    refused = [
        "/usr/bin/systemctl start -- merge-gate-0123456789ab-candidate-steps-1-2.service",
        "/usr/bin/systemctl stop -- sshd.service",
        "/usr/bin/systemctl stop -- merge-gate-0123456789ab-candidate-steps-1-2.service nftables.service",
        f"/usr/bin/rm -rf --one-file-system -- {RUN} /",
        "/usr/bin/rm -rf --one-file-system -- /srv/merge-gate/runs/run.x /",
        "/usr/bin/rm -rf --one-file-system -- /srv/merge-gate/runs/../../etc",
        f"/usr/bin/install -d -o claude-gate -g claude-gate -m 0700 -- /etc /etc/home",
        f"/usr/bin/install -d -o claude-gate -g claude-gate -m 0700 -- {RUN} {RUN}/home /etc",
        f"/usr/bin/stat -c %U:%G:%a:%F -- /etc/shadow",
        "/usr/bin/find / -exec /bin/sh ;",
        "/usr/bin/find / /tmp /var/tmp /dev/shm /run -mindepth 1 -xdev -path /srv/merge-gate/runs -prune -o -user claude-gate -print -delete",
    ]
    for line in admitted:
        assert any(sudoers_admits(r, line) for r in rules), f"not admitted: {line}"
    for line in refused:
        assert not any(sudoers_admits(r, line) for r in rules if not r.endswith("systemd-run")), f"admitted: {line}"
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    rule = next(t for t in tasks if t["name"].startswith("Allow the driving account"))["ansible.builtin.copy"]
    assert rule["validate"] == "/usr/sbin/visudo -cf %s" and rule["mode"] == "0440" and rule["owner"] == "root"
    assert "{% for rule in validation_guest_sudo_rules %}" in rule["content"]
    assert "{{ validation_guest_driver }} ALL=(root) NOPASSWD: {{ rule }}" in rule["content"]
    names = [t["name"] for t in tasks]
    assert names.index("Require sudo 1.9.10 or later") < names.index(next(n for n in names if n.startswith("Allow the driving account")))
    keys = next(t for t in tasks if t["name"] == "Authorize the lead's key for the driving account")["ansible.builtin.copy"]
    assert keys["owner"] == "root" and keys["dest"].startswith("/etc/ssh/authorized_keys/")
    assert 'restrict,from="{{ validation_guest_lead_addresses | join(\',\') }}" {{ validation_guest_driver_key }}' in keys["content"]
    harden = next(t for t in tasks if t["name"].startswith("Harden SSH"))
    sshd = harden["ansible.builtin.copy"]["content"]
    # Review of TASK-118, finding 1: the reload hangs on the tasks that change the configuration, not on a check that
    # never reports a change.
    match = next(t for t in tasks if t["name"] == "Read the driving account's keys from the root-owned file only")
    assert harden.get("notify") == "Reload SSH" and match.get("notify") == "Reload SSH"
    block = match["ansible.builtin.blockinfile"]
    assert block["path"] == "/etc/ssh/sshd_config" and block["insertafter"] == "EOF" and block["validate"] == "/usr/sbin/sshd -t -f %s"
    assert block["block"].split("\n")[:2] == ["Match User {{ validation_guest_driver }}",
                                               "    AuthorizedKeysFile /etc/ssh/authorized_keys/%u"]
    check = next(t for t in tasks if t["name"].startswith("Check the SSH server's whole configuration"))
    assert "notify" not in check and check["ansible.builtin.command"]["argv"] == ["/usr/sbin/sshd", "-t"]
    handlers = {h["name"]: h for h in yaml.safe_load((ROLE / "handlers/main.yml").read_text())}
    assert handlers["Reload SSH"]["ansible.builtin.systemd_service"]["state"] == "reloaded"
    for line in ("PasswordAuthentication no", "AllowAgentForwarding no", "AllowTcpForwarding no", "PermitRootLogin no",
                 "AuthorizedKeysFile /etc/ssh/authorized_keys/%u .ssh/authorized_keys"):
        assert line in sshd, line
    assert tuple(defaults["validation_guest_lead_addresses"]) == LEADS
    # Rendered: each of the lead's hosts, one address each, for both accounts and in the key's from=; nothing else.
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["product"] = lambda a, b: list(itertools.product(a, b))
    values = {**defaults, "validation_guest_driver_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey lead"}
    assert env.from_string(keys["content"]).render(**values).splitlines()[1] == \
        'restrict,from="192.168.0.39,192.168.0.30" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey lead'
    (allow,) = [line for line in env.from_string(sshd).render(**values).splitlines() if line.startswith("AllowUsers")]
    assert allow == "AllowUsers debian@192.168.0.39 debian@192.168.0.30 gate-driver@192.168.0.39 gate-driver@192.168.0.30", allow
    key = next(t for t in tasks if t["name"] == "Require the driving account's Ed25519 public key")["ansible.builtin.assert"]
    pattern = re.search(r"match\('(.+)'\)", key["that"][1]).group(1)
    assert re.match(pattern, "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey lead@mgmt-control-01")
    for bad in ("-----BEGIN OPENSSH " + "PRIVATE KEY-----", "ssh-rsa AAAAB3Nza lead@x",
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
            f"ip saddr {{ {', '.join(LEADS)} }} tcp dport 22 accept", f"ip saddr {READER} tcp dport 9100 accept",
            "ip protocol icmp icmp type { echo-request, destination-unreachable, time-exceeded, parameter-problem } accept",
            "meta l4proto icmpv6 icmpv6 type { echo-request, destination-unreachable, packet-too-big, time-exceeded, "
            "parameter-problem, nd-neighbor-solicit, nd-neighbor-advert, nd-router-advert } accept"], accepts
        assert "policy drop;" in chain(text, "forward") and "accept" not in chain(text, "forward")
        outbound = [line.strip() for line in chain(text, "output").splitlines() if line.strip() and not line.strip().startswith("type ")]
        assert outbound == [
            'oif "lo" accept', "ct state established,related accept", "ct state invalid drop",
            f"ip daddr {RESOLVER} udp dport 53 accept", f"ip daddr {RESOLVER} tcp dport 53 accept",
            f"ip daddr {EDGE} tcp dport {{ 443 }} accept",
            "meta l4proto icmpv6 icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert, nd-router-solicit, mld2-listener-report } accept",
            "ip daddr @denied_v4 drop", "ip6 daddr @denied_v6 drop",
            "meta nfproto ipv4 accept", "meta nfproto ipv6 accept"], outbound
        # Every LAN address but the two admitted ones falls in a denied range: the Proxmox hosts, the workstation,
        # the other guests, the gateway.
        lan = ipaddress.ip_network("192.168.0.0/24")
        for host in (lan.network_address + 1, ipaddress.ip_address("192.168.0.14"), *map(ipaddress.ip_address, LEADS)):
            assert any(host in ipaddress.ip_network(n) for n in v4), host

    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    task = next(t for t in tasks if t["name"] == "Write the packet filter")
    write = task["ansible.builtin.template"]
    assert write["validate"] == "/usr/sbin/nft -c -f %s" and write["dest"] == "/etc/nftables.conf"
    # Minor 7: the deny set holds the site's public IPv4; configure runs with --diff.
    assert task.get("diff") is False and task.get("notify") == "Load the packet filter"
    # Finding 2: loaded right after the template, the service started, the table asserted live before the play ends.
    names = [t["name"] for t in tasks]
    at = names.index("Write the packet filter")
    assert tasks[at + 1].get("ansible.builtin.meta") == "flush_handlers"
    service = tasks[at + 2]["ansible.builtin.systemd_service"]
    assert service == {"name": "nftables", "enabled": True, "state": "started"}
    live = tasks[at + 3]
    assert live["ansible.builtin.command"]["argv"] == ["nft", "list", "table", "inet", "validation_guest"]
    assert live.get("failed_when") is False and live.get("check_mode") is False
    proof = tasks[at + 4]["ansible.builtin.assert"]["that"]
    assert proof[0] == "validation_guest_live_filter.rc == 0"
    # Minor 6: router advertisements ignored.
    ra = next(t for t in tasks if t["name"] == "Ignore IPv6 router advertisements")
    assert "net.ipv6.conf.all.accept_ra = 0" in ra["ansible.builtin.copy"]["content"]
    handlers = {h["name"] for h in yaml.safe_load((ROLE / "handlers/main.yml").read_text())}
    assert {"Load the packet filter", "Reload SSH", "Apply the kernel settings"} <= handlers
    # Minor 8: the remote runner's own needs (pgrep, flock, findmnt, tar) installed explicitly.
    assert {"procps", "util-linux", "tar"} <= set(defaults["validation_guest_packages"])
    # #979: age and age-keygen from Debian, so the gate runs tests/secrets.py's end-to-end part instead of skipping it.
    assert "age" in defaults["validation_guest_packages"]
    source = next(t for t in tasks if t["name"].startswith("Take the denied destinations"))["ansible.builtin.set_fact"]
    assert "^IPAddressDeny=" in source["validation_guest_denied"] and "validation_guest_denied_fallback" in source["validation_guest_denied"]


def test_integrations():
    alloy = (ROOT / "services/observability/infrastructure.alloy").read_text()
    assert f'{{"__address__" = "{ADDRESS}:9100", "instance" = "{NAME}"}}' in alloy
    edge = load("ansible/vars/edge.yml")
    assert not any(ipaddress.ip_address(ADDRESS) in ipaddress.ip_network(n) for n in edge["edge_managed_hosts"]), \
        "candidate code runs on the guest: it pushes nothing"
    # No Homepage card (the operator's decision of 2026-12-09, tests/service-integration.py NO_CARD); the scrape stays.
    assert "validation-guest-service" not in (ROOT / "services/homepage/config/services.yaml").read_text()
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
    alerts = {r["alert"]: r for g in load("services/observability/alerts.yml")["groups"] for r in g["rules"]}
    # #319: it fires on a failed scrape and on a missing one (the scrape not deployed).
    assert alerts["ValidationGuestDown"]["expr"] == 'up{job="validation-guest"} == 0 or absent(up{job="validation-guest"})'
    assert 'job_name        = "validation-guest"' in alloy or '"validation-guest"' in alloy
    # The stale mentions of ci-runner-03 at 305/.35 are gone (minor 10).
    assert "303-305" not in (ROOT / "terraform/stacks/ci-runner-pool/terraform.tfvars.example").read_text()
    assert "(`ci-runner-03`, VM 305" not in (ROOT / "docs/guides/ci-runners.md").read_text()
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert 'Unattended-Upgrade::Automatic-Reboot "false"' in tasks and 'APT::Periodic::Unattended-Upgrade "1"' in tasks


def make(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VALIDATION_GUEST_", "MGMT_", "INFISICAL_", "PROXMOX_"))}
    return subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, capture_output=True, text=True, env=env)


def test_make_guards():
    makefile = (ROOT / "Makefile").read_text()
    plan = makefile.split("\nvalidation-guest-plan:")[1].split("\n\n")[0]
    assert "-var available_mib=$(VALIDATION_GUEST_AVAILABLE_MIB) -var memory_mib=$(VALIDATION_GUEST_MEMORY_MIB)" in plan
    # The operator (2026-12-08): "Do not bypass the capacity preflight." No report mode, no other way past it: a refusal
    # or a failure to read moves the plan aside and exits before the checksum.
    assert "VALIDATION_GUEST_PREFLIGHT" not in makefile and "report" not in plan
    preflight = [line for line in plan.splitlines() if "ci-runner-pool-preflight.py" in line]
    assert len(preflight) == 1 and '--plan-json $(CURDIR)/.local/validation-guest-plan.json --exclude-stopped "$(VALIDATION_GUEST_EXCLUDE_STOPPED)")' in preflight[0]
    after = plan.split(preflight[0], 1)[1].splitlines()[1:]
    assert after[0].strip().startswith("{ rm -f") and 'validation-guest.refused.tfplan"; exit 1; }' in after[0]
    assert plan.index("ci-runner-pool-preflight.py") < plan.index("shasum -a 256"), "no checksum for a refused plan"
    assert re.search(r"^VALIDATION_GUEST_MEMORY_MIB \?= 3500$", makefile, re.M)
    assert re.search(r"^VALIDATION_GUEST_EXCLUDE_STOPPED \?=$", makefile, re.M)
    assert "exclude_stopped=$(or $(VALIDATION_GUEST_EXCLUDE_STOPPED),none)" in plan, "the plan prints the excluded guests"
    assert "NETBOX_ALLOCATION,validation-guest" in plan
    configure = makefile.split("\nvalidation-guest-configure:")[1].split("\n\n")[0]
    assert "ANSIBLE_HOST_KEY_CHECKING=True" in configure and "secrets.py" not in configure
    # The guards in their order, each before anything that reaches a host or a credential (read from the recipes, so no
    # approval is ever given here).
    def before_first_command(recipe, guards, first):
        positions = [recipe.index(g) for g in guards]
        assert positions == sorted(positions) and positions[-1] < recipe.index(first), (guards, first)
    before_first_command(plan, ['"$(VALIDATION_GUEST_ALLOCATION_REVIEWED)" = yes', "VALIDATION_GUEST_AVAILABLE_MIB)\" | grep -Eq '^[1-9][0-9]{2,4}$$'",
                                "VALIDATION_GUEST_MEMORY_MIB)\" | grep -Eq", "VALIDATION_GUEST_EXCLUDE_STOPPED)\" | grep -Eq '^([0-9]{3,4}(,[0-9]{3,4})*)?$$'",
                                "$(MGMT_REQUIRE_SOURCE)", 'test -f "$(VALIDATION_GUEST_DIR)/terraform.tfvars"',
                                'test "$(VALIDATION_GUEST_NEW_STATE)" = yes'], "$(TOFU)")
    # The VMID list the preflight gets is only digits and commas (nothing a shell would read otherwise).
    exclude = re.search(r"VALIDATION_GUEST_EXCLUDE_STOPPED\)\" \| grep -Eq '(.+?)'", plan).group(1).replace("$$", "$")
    assert re.fullmatch(exclude, "") and re.fullmatch(exclude, "501,700") and not re.fullmatch(exclude, "501;rm") \
        and not re.fullmatch(exclude, "501,")
    apply = makefile.split("\nvalidation-guest-apply:")[1].split("\n\n")[0]
    before_first_command(apply, ['"$(VALIDATION_GUEST_APPLY_APPROVED)" = yes', '$(call PLAN_SHA256_REQUIRED,VALIDATION_GUEST_PLAN_SHA256)',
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


def test_driving_account_groups():
    """#799: the account task manages no supplementary group; merge_gate.yml appends the gate's group; the exact set
    (its own group and the gate's) is asserted after the include, where an extra group fails the play."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks]
    account = tasks[names.index("Create the driving account (password locked, no privileged group)")]["ansible.builtin.user"]
    assert "groups" not in account and "append" not in account, account
    assert account["password"] == "!" and account["password_lock"] is True and account["name"] == "{{ validation_guest_driver }}"
    gate = yaml.safe_load((ROOT / "ansible/roles/agent_worker/tasks/merge_gate.yml").read_text())
    added = next(t for t in gate if t.get("name") == "Add the lead to the gate's group")["ansible.builtin.user"]
    assert added == {"name": "{{ agent_worker_lead }}", "groups": ["{{ agent_gate_user }}"], "append": True}, added
    include = next(i for i, t in enumerate(tasks) if "ansible.builtin.include_role" in t)
    assert tasks[include]["vars"]["agent_worker_lead"] == "{{ validation_guest_driver }}"
    at = names.index("Require the driving account in its own group and the gate's only, with the gate's commands only")
    assert include < names.index("Read the driving account's groups") < at
    assert ("validation_guest_driver_groups.stdout.split() | sort == [validation_guest_driver, agent_gate_user | default('claude-gate')] | sort"
            in tasks[at]["ansible.builtin.assert"]["that"]), "the exact membership stays the control"


def test_packet_filter_check_mode():
    """#799: the filter's three tasks (the set_fact, the message, the write with its template swapped for a copy of the
    denied list) run with ansible-playbook on this host. Check mode without the proof: the write is skipped and the
    message says why, the file untouched. Check mode with the proof's output: compared (changed, nothing written). A
    real run without the proof: written from the fallback."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks]
    source = tasks[names.index("Take the denied destinations from the gate's own network definition")]
    message = tasks[names.index("Say the packet filter is not compared in check mode without the proof")]
    write = tasks[names.index("Write the packet filter")]
    assert names.index(message["name"]) + 1 == names.index(write["name"])
    assert message["ansible.builtin.debug"]["msg"] == "/etc/nftables.conf not compared in check mode: the denied set comes from the proof"
    assert write.get("diff") is False, "diff stays off for this file"
    defaults = load(ROLE / "defaults/main.yml")
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        dest = tmp / "nftables.conf"
        copy = {k: v for k, v in write.items() if k not in ("ansible.builtin.template", "notify")}
        copy["ansible.builtin.copy"] = {"content": "{{ validation_guest_denied | join(' ') }}\n", "dest": str(dest)}
        play = tmp / "filter.yml"
        play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "tasks": [source, message, copy]}]))
        proof = {"agent_gate_unit_net": {"stdout_lines": ["IPAddressDeny=192.0.2.0/24 2001:db8::/32",
                                                           f"IPAddressAllow={defaults['validation_guest_edge_address']}/32"]}}

        def run(*options, extra=None):
            variables = {"validation_guest_denied_fallback": defaults["validation_guest_denied_fallback"],
                         "validation_guest_edge_address": defaults["validation_guest_edge_address"], **(extra or {})}
            result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local", *options,
                                     "-e", json.dumps(variables), str(play)], capture_output=True, text=True,
                                    env={**os.environ, "ANSIBLE_STDOUT_CALLBACK": "json", "ANSIBLE_NOCOLOR": "1",
                                         "ANSIBLE_HOME": str(tmp / "ansible"), "ANSIBLE_LOCAL_TEMP": str(tmp / "ansible/tmp"),
                                         "ANSIBLE_CONFIG": str(tmp / "none.cfg"), "ANSIBLE_LOCALHOST_WARNING": "0"})
            assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
            ran = json.loads(result.stdout)["plays"][0]["tasks"]
            return {task["task"]["name"]: task["hosts"]["localhost"] for task in ran}

        dest.write_text("the last real run's list\n")
        dry = run("--check", "--diff")
        assert dry[message["name"]].get("msg") == message["ansible.builtin.debug"]["msg"], dry[message["name"]]
        assert dry[write["name"]].get("skipped") is True and not dry[write["name"]].get("changed"), dry[write["name"]]
        assert dest.read_text() == "the last real run's list\n"
        proven = run("--check", "--diff", extra=proof)
        assert proven[message["name"]].get("skipped") is True, "no message when the proof gave the list"
        assert proven[write["name"]].get("changed") is True and dest.read_text() == "the last real run's list\n", proven[write["name"]]
        assert "the last real run" not in json.dumps(proven[write["name"]]), "diff off: the file's content is never shown"
        real = run()
        assert real[message["name"]].get("skipped") is True and real[write["name"]].get("changed") is True, real
        assert dest.read_text() == " ".join(defaults["validation_guest_denied_fallback"]) + "\n"
        again = run()
        assert again[write["name"]].get("changed") is False, ("a second real run changes nothing", again[write["name"]])


def main():
    tests = [test_one_allocation, test_role_reuses_the_gate_tasks, test_driving_account_groups, test_sudo_rule_is_lead_integrates_commands,
             test_packet_filter, test_packet_filter_check_mode, test_integrations, test_make_guards]
    for test in tests:
        test()
    print(f"validation-guest: {len(tests)} tests passed")


if __name__ == "__main__":
    sys.exit(main())
