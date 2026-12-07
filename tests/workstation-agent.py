#!/usr/bin/env python3
"""Offline: the Alloy agent on the workstation mgmt-control-01 (TASK-120), rendered by the role for every kind of host.

- The other hosts' configuration is byte-identical to the role's at BASE, the commit before the workstation joined:
  rendered from both, compared. A later change that means to change the other hosts' agent moves BASE to its own
  parent in the same change (the history is complete in CI, fetch-depth 0, and in the merge gate).
- The workstation's journal: its rendered relabel rules are evaluated, in their order and with RE2's full-match, on a
  table of journal entries that says what is collected and what is not (the kernel, the units listed, systemd's state
  changes; not the user sessions, the agents' scopes, sudo, the gate's output, a desktop program).
- systemd's own lines are rebuilt from their structured fields only: the template names no other value, and a guard
  drops any of its lines that is not in the rebuilt form; a line still in the journal's JSON form (with _CMDLINE) is
  dropped.
- No host has a process exporter, and no collector of the node exporter that reads processes.
- The workstation writes straight to the observability VM and through the redaction, like the edge pair.

Not verified here: Alloy's own parsing (no alloy binary where the tests run; the role validates with `alloy fmt`
before it writes the file), and the journal's field names on the workstation (the lead's live check: the guide).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
BASE = "245e6377aea7235023e0d68fdb72c927505f916d"  # lead-base of op5-base2: the role before TASK-120
ROLE_FILES = ["ansible/roles/alloy_agent/defaults/main.yml", "ansible/roles/alloy_agent/templates/config.alloy.j2",
              "services/observability/redaction.alloy", "services/observability/infrastructure.alloy"]
WORKSTATION = "mgmt-control-01"
GROUPS = {
    "postgresql": {"pg-01": {"ansible_host": "192.168.0.61"}},
    "storage": {"storage-01": {"ansible_host": "192.168.0.50"}},
    "k3s_cluster": {"k3s-server-03": {"ansible_host": "192.168.0.42"}},
    "observability": {"infra-observability-01": {"ansible_host": "192.168.0.55"}},
    "edge": {"infra-edge-01": {"ansible_host": "192.168.0.72"}},
    "deploy_runner": {"deploy-runner-01": {"ansible_host": "192.168.0.48"}},
    "proxmox_hosts": {"pve-core": {"ansible_host": "192.168.0.11", "alloy_agent_hardware": True}},
    "disposable": {"lab-disp-01": {"ansible_host": "192.168.0.241", "alloy_agent_external_labels": {"lifecycle": "disposable"}}},
    "mgmt_control": {WORKSTATION: {"ansible_host": "192.168.0.39"}},
}


def render_all(tree: Path) -> dict[str, str]:
    """Every host's config.alloy, rendered by Ansible with the role found under `tree` (its defaults, its template)."""
    role = tree / "ansible/roles/alloy_agent"
    out = Path(tempfile.mkdtemp())
    defaults = yaml.safe_load((role / "defaults/main.yml").read_text())
    inventory = {"all": {"vars": {**defaults, "ansible_connection": "local", "role_path": str(role)},
                         "children": {group: {"hosts": hosts} for group, hosts in GROUPS.items()}}}
    (out / "inventory.json").write_text(json.dumps(inventory))
    (out / "render.yml").write_text(yaml.safe_dump([{"hosts": "all", "gather_facts": False, "tasks": [
        {"ansible.builtin.template": {"src": str(role / "templates/config.alloy.j2"), "dest": str(out) + "/{{ inventory_hostname }}.alloy"}}]}]))
    result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(out / "inventory.json"), str(out / "render.yml")],
                            capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
    return {host: (out / f"{host}.alloy").read_text() for hosts in GROUPS.values() for host in hosts}


def base_tree() -> Path:
    tree = Path(tempfile.mkdtemp())
    for name in ROLE_FILES:
        shown = subprocess.run(["git", "-C", str(ROOT), "show", f"{BASE}:{name}"], capture_output=True)
        assert shown.returncode == 0, f"the base commit {BASE[:12]} is not in this clone's history ({shown.stderr.decode().strip()}): " \
                                      "the comparison needs the full history (fetch-depth 0)"
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_bytes(shown.stdout)
    return tree


def block(text: str, header: str) -> str:
    start = text.index(header)
    return text[start:text.index("\n}\n", start) + 3]


def relabel_rules(text: str) -> list[dict]:
    """The rules of `loki.relabel "journal"`, as dicts of their attributes (strings unquoted, lists parsed)."""
    rules = []
    for body in re.findall(r"\n  rule \{\n(.*?)\n  \}", block(text, 'loki.relabel "journal" {'), re.S):
        rule = {}
        for name, value in re.findall(r"^\s*(\w+)\s*=\s*(.+)$", body, re.M):
            rule[name] = json.loads(value)
        rules.append(rule)
    return rules


def collected(rules: list[dict], fields: dict[str, str]) -> bool:
    """Prometheus/Alloy relabelling of one journal entry: keep/drop on the joined source labels, RE2 full-match."""
    labels = {f"__journal_{k.lower()}": v for k, v in fields.items()}
    for rule in rules:
        if rule.get("action") not in ("keep", "drop"):
            continue
        value = rule.get("separator", ";").join(labels.get(name, "") for name in rule["source_labels"])
        hit = re.fullmatch(rule["regex"], value) is not None
        if (rule["action"] == "drop" and hit) or (rule["action"] == "keep" and not hit):
            return False
    return True


# (what, journal fields, collected?) — field names as journald writes them; the relabel sees them lower-cased.
ENTRIES = [
    ("kernel: the OOM killer", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "kernel"}, True),
    ("kernel: a filesystem error", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "kernel"}, True),
    # user space through /dev/kmsg (review 120, finding 1; the lead's 30-day count: these three pairs besides 0/kernel)
    ("systemd's 'Started <unit> - <description>' through kmsg", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "systemd", "_PID": "1"}, False),
    ("journald through kmsg", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "5", "SYSLOG_IDENTIFIER": "systemd-journald"}, False),
    ("systemd-shutdown through kmsg", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "systemd-shutdown"}, False),
    ("facility 0 without the kernel's identifier", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "systemd"}, False),
    ("the kernel's identifier at another facility", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "1", "SYSLOG_IDENTIFIER": "kernel"}, False),
    ("an allowed unit's name through kmsg", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "systemd", "_SYSTEMD_UNIT": "init.scope"}, False),
    ("an identifier with the separator in it", {"_TRANSPORT": "stdout", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "x;ssh.service", "_SYSTEMD_UNIT": "cron.service", "_UID": "0"}, False),
    ("ssh: a login", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0", "SYSLOG_IDENTIFIER": "sshd"}, True),
    ("unattended upgrades", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "unattended-upgrades.service", "_UID": "0"}, True),
    ("journald itself", {"_TRANSPORT": "driver", "_SYSTEMD_UNIT": "systemd-journald.service", "_UID": "0"}, True),
    ("systemd-oomd", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "systemd-oomd.service", "_UID": "108"}, True),
    ("a filesystem check", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "systemd-fsck@dev-disk-by\\x2duuid-0a1b.service", "_UID": "0"}, True),
    ("Alloy's own errors", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "alloy.service", "_UID": "997"}, True),
    ("systemd: a gate unit started", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0",
                                      "UNIT": "merge-gate-0123456789ab-main-steps-1.service", "JOB_TYPE": "start"}, True),
    ("sudo in a system unit", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0", "SYSLOG_IDENTIFIER": "sudo"}, False),
    ("sudo in a session", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "session-3.scope", "_UID": "0", "SYSLOG_IDENTIFIER": "sudo"}, False),
    ("su", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0", "SYSLOG_IDENTIFIER": "su"}, False),
    ("pkexec", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "polkit.service", "_UID": "0", "SYSLOG_IDENTIFIER": "pkexec"}, False),
    ("the gate's output", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "merge-gate-0123456789ab-main-steps-1.service", "_UID": "996"}, False),
    ("a worker session's scope", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "run-p4242-i4243.scope", "_UID": "1001"}, False),
    ("a worker's scope as root", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "run-p4242-i4243.scope", "_UID": "0"}, False),
    ("the lead's terminal", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "user@1000.service", "_SYSTEMD_USER_UNIT": "vte-spawn-1.scope", "_UID": "1000"}, False),
    ("a desktop program", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "user@1000.service", "_SYSTEMD_USER_UNIT": "app-gnome-firefox-1.scope", "_UID": "1000"}, False),
    ("a user's process in a system unit", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "ssh.service", "_UID": "1000"}, False),
    ("the operator's ssh session", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "session-3.scope", "_UID": "1000"}, False),
    ("nobody", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "ssh.service", "_UID": "65534"}, False),
    ("cron", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "cron.service", "_UID": "0", "SYSLOG_IDENTIFIER": "CRON"}, False),
    ("gdm, the desktop's login", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "gdm.service", "_UID": "0"}, False),
    ("xrdp", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "xrdp.service", "_UID": "0"}, False),
    ("a unit named like an allowed one", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "ssh.service.evil", "_UID": "0"}, False),
    ("a unit that only contains one", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "x-alloy.service", "_UID": "0"}, False),
    ("a unit one character off an allowed one", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "sshxservice", "_UID": "0"}, False),
    ("audit records (their own transport)", {"_TRANSPORT": "audit"}, False),
]


def test_other_hosts_unchanged(head, base):
    for host, text in head.items():
        if host == WORKSTATION:
            continue
        assert text == base[host], f"{host}: its agent configuration changed (the workstation's change must not touch it)"
    assert head[WORKSTATION] != base[WORKSTATION]


def test_workstation_journal(head):
    text = head[WORKSTATION]
    rules = relabel_rules(text)
    # a user unit is dropped by its own rule too, whatever its account (the uid rule is the other layer)
    assert {"source_labels": ["__journal__systemd_user_unit"], "regex": ".+", "action": "drop"} in rules, rules
    assert {"source_labels": ["__journal__uid"], "regex": "[1-9][0-9]{3,}", "action": "drop"} in rules, rules
    wrong = [(what, want) for what, fields, want in ENTRIES if collected(rules, fields) != want]
    assert not wrong, f"collected/not collected the wrong way: {wrong}"
    print("collected:     " + "; ".join(what for what, _, want in ENTRIES if want))
    print("not collected: " + "; ".join(what for what, _, want in ENTRIES if not want))
    # one journal source, as JSON, through the workstation's process and then the redaction
    assert text.count("loki.source.journal ") == 1 and "format_as_json = true" in text
    process = block(text, 'loki.process "journal" {')
    assert "forward_to = [loki.process.redact.receiver]" in process
    assert text.count("loki.write.default.receiver") == 1, "only the redaction writes to Loki"
    # systemd's lines: the rebuilt form names structured fields only, never the message
    match = process[process.index('selector = "{unit=\\"init.scope\\"}"'):]
    template = re.search(r'template = "(.*)"\n', match).group(1)
    assert set(re.findall(r"\.(\w+)", template)) <= {"about", "job_type", "job_result", "unit_result", "exit_code", "exit_status", "cpu_nsec"}, template
    extracted = dict(re.findall(r'^\s*(\w+)\s*=\s*"([A-Z_]+)",$', block(process, "stage.json {"), re.M))
    assert extracted == {"message": "MESSAGE", "about": "UNIT", "job_type": "JOB_TYPE", "job_result": "JOB_RESULT",
                         "unit_result": "UNIT_RESULT", "exit_code": "EXIT_CODE", "exit_status": "EXIT_STATUS",
                         "cpu_nsec": "CPU_USAGE_NSEC"}, extracted
    # the guards, in this order after the rebuild: systemd lines not in the rebuilt form, the JSON form, empty lines
    guard = re.search(r'selector = "\{unit=\\"init.scope\\"\} !~ \\"(.*)\\""\n\s*action\s*=\s*"drop"', process)
    assert guard, "no guard on systemd's lines"
    rebuilt = guard.group(1)
    assert re.fullmatch(rebuilt, "unit=merge-gate-0123456789ab-main-steps-1.service job=start result=done")
    assert re.fullmatch(rebuilt, "unit=run-p4242-i4243.scope unit_result=exit-code exit=exited status=1 cpu_nsec=120000")
    for leaked in ("Started run-p4242-i4243.scope - /usr/bin/sudo -n -u claude-worker bash -lc claude agents",
                   "Started merge-gate-0123456789ab-main-steps-1.service - make validate", "unit=x Started y"):
        assert not re.fullmatch(rebuilt, leaked), leaked
    assert '"\\"_(CMDLINE|EXE|COMM|SYSTEMD_UNIT|TRANSPORT)\\":"' in process
    assert process.index("!~") < process.index("_(CMDLINE") < process.index('"^\\\\s*$"')
    for name in ("sudo", "su", "pkexec"):
        assert name in json.loads(re.search(r'__journal_syslog_identifier"\]\s*\n\s*regex\s*=\s*(".*")', text).group(1)).split("|")


def test_no_process_collection(head):
    for host, text in head.items():
        assert "prometheus.exporter.process" not in text, host
        collectors = json.loads(re.search(r"set_collectors = (\[.*\])", text).group(1))
        assert not {"processes", "process", "perf", "interrupts", "tcpstat"} & set(collectors), (host, collectors)
        guard = 'expression = "\\"_(CMDLINE|EXE|COMM|SYSTEMD_UNIT|TRANSPORT)\\":"'
        code = "\n".join(line for line in text.replace(guard, "").splitlines() if not line.lstrip().startswith("//"))
        assert "cmdline" not in code.lower(), f"{host}: a command line is named outside the JSON guard"


def test_workstation_write_path(head):
    text = head[WORKSTATION]
    assert 'url = "http://192.168.0.55:8428/api/v1/write"' in text and 'url = "http://192.168.0.55:3100/loki/api/v1/push"' in text
    assert 'replacement  = "mgmt-control-01"' in text and 'instance = "mgmt-control-01"' in text
    assert 'job = "journal"' in text and 'target_label  = "unit"' in text and 'target_label  = "level"' in text
    # the storage VM keeps the edge path
    assert 'url = "https://metrics.doku-lab.net/api/v1/write"' in head["storage-01"]


def test_playbook_and_make():
    plays = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())
    workstation = [p for p in plays if p["hosts"] == "mgmt_control"]
    assert len(workstation) == 1 and workstation[0]["roles"] == ["alloy_agent"] and workstation[0]["become"] is True
    make = (ROOT / "Makefile").read_text()
    target = make[make.index("\nobservability-workstation:"):]
    target = target[:target.index("\n\n")]
    assert "OBSERVABILITY_WORKSTATION_APPROVED" in target and "--limit mgmt_control" in target and "$(MGMT_DIR)" in target


def main():
    head = render_all(ROOT)
    base = render_all(base_tree())
    test_other_hosts_unchanged(head, base)
    test_workstation_journal(head)
    test_no_process_collection(head)
    test_workstation_write_path(head)
    test_playbook_and_make()
    print(f"PASS: the other {len(head) - 1} hosts' agent configuration is byte-identical to {BASE[:12]}'s; the workstation's journal "
          f"allow-list ({len(ENTRIES)} entries), systemd's rebuilt lines and their guards, no process collection, its write path")


if __name__ == "__main__":
    main()
