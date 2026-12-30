#!/usr/bin/env python3
"""Offline: the Alloy agent on the workstation mgmt-control-01 (TASK-120), rendered by the role for every kind of host.

- The other hosts' configuration is the role's at BASE, the commit before the workstation joined: rendered from both,
  compared line by line. A later change that means to change another host's agent names its lines in LATER in the
  same change (the history is complete in CI, fetch-depth 0, and in the merge gate).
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

import difflib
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
WORKSTATION = "agent-compute-01"
GROUPS = {
    "postgresql": {"pg-01": {"ansible_host": "192.168.0.61"}},
    "storage": {"storage-01": {"ansible_host": "192.168.0.50"}},
    "k3s_cluster": {"k3s-server-03": {"ansible_host": "192.168.0.42"}},
    "observability": {"infra-observability-01": {"ansible_host": "192.168.0.55"}},
    "edge": {"infra-edge-01": {"ansible_host": "192.168.0.72"}},
    "deploy_runner": {"deploy-runner-01": {"ansible_host": "192.168.0.48"}},
    "proxmox_hosts": {"pve-core": {"ansible_host": "192.168.0.11", "alloy_agent_hardware": True}},
    "disposable": {"lab-disp-01": {"ansible_host": "192.168.0.241", "alloy_agent_external_labels": {"lifecycle": "disposable"}}},
    "agent_compute": {WORKSTATION: {"ansible_host": "192.168.0.30"}},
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


# Later changes that meant to change another host's agent, each as the lines it may add or remove on that host. BASE
# cannot move past TASK-120 (the workstation's configuration must differ from BASE's), so such a change is named here.
LATER = {
    "infra-observability-01": [
        ("TASK-127: the PBS exporter's kept series (the server's CPU, memory and system disk instead of job results)",
         re.compile(r'\t\tregex +=  ?"up\|pbs_\([a-z_|]+\)"|// (only\. Datastore size and use, the last backup and verification of '
                    r"each guest, .*|disk\. The exporter reports no job result \(tests/pbs\.py EXPORTER_METRICS\)\.)")),
        ("TASK-104: the cluster ingress probe, the seven web probes by name retired for the access probes, three more "
         "probe measures kept (the generated access block itself is left out below: tests/access.py owns it)",
         re.compile("|".join(re.escape(line) for line in (
             "\t// The other front door (ADR-020): Traefik in k3s on the cluster's shared address, which every name of an",
             '\t// application in k3s answers (TASK-104: its loss is one alert, ClusterIngressDown, not one per name).',
             '\ttarget {',
             '\t\tname    = "cluster-ingress"',
             '\t\taddress = "192.168.0.45:443"',
             '\t\tmodule  = "tcp"',
             '\t}',
             '',
             '// By address (the backend itself, behind no front door) and the two application health checks the access probes do',
             "// not ask (openproject /health_checks/default, phase /api/health). What is reached by name is the access probes'",
             '// (TASK-104, below): grafana, authentik, netbox, wiki, vaultwarden, forgejo and nextcloud were retired from here,',
             '// each asked by the access probes at the same URL (or its page), so a failure is one alert, not two.',
             '\t\tname    = "grafana"',
             '\t\taddress = "https://grafana.doku-lab.net/api/health"',
             '\t\tmodule  = "http"',
             '\t\tname    = "authentik"',
             '\t\taddress = "https://auth.doku-lab.net/-/health/ready/"',
             '\t\tname    = "netbox"',
             '\t\taddress = "https://netbox.doku-lab.net/login/"',
             '\t\tname    = "wiki"',
             '\t\taddress = "https://wiki.doku-lab.net/"',
             '\t\tname    = "vaultwarden"',
             '\t\taddress = "https://vault.doku-lab.net/alive"',
             '\t\tname    = "forgejo"',
             '\t\taddress = "https://git.doku-lab.net/api/v1/version"',
             '\t\tname    = "nextcloud"',
             '\t\taddress = "https://cloud.doku-lab.net/status.php"',
             "// One series per probe and measure. The access probes (TASK-104) add what a person meets: the certificate's end,",
             '// the redirects followed, and whether the body check (sign-in page or not) failed.',
             '\t\tregex         = "probe_(success|duration_seconds|http_status_code|dns_lookup_time_seconds)"',
             '\t\tregex         = "probe_(success|duration_seconds|http_status_code|dns_lookup_time_seconds|ssl_earliest_cert_expiry|http_redirects|failed_due_to_regex)"',
         )))),
        ("TASK-118: the scrape of the merge gate's validation guest (its node exporter, the runners' relabelling)",
         re.compile("|".join(re.escape(line) for line in (
             "// The merge gate's validation guest (TASK-118, terraform/stacks/validation-guest): candidate code runs on it, so like",
             '// the CI runners it pushes nothing; its node exporter listens on the LAN address and its packet filter answers this',
             '// VM only (roles/validation_guest). Same series as the runners (their relabel); the Homepage card reads node_load1.',
             'prometheus.scrape "validation_guest" {',
             '\ttargets = [',
             '\t\t{"__address__" = "192.168.0.35:9100", "instance" = "validation-01"},',
             '\t]',
             '\tjob_name        = "validation-guest"',
             '\tscrape_interval = "60s"',
             '\tforward_to      = [prometheus.relabel.ci_runners.receiver]',
             '}',
             '',
         )))),
    ],
}

# #319 changes every other host's agent: the node exporter's unread series dropped by name, and the serial console
# loop of the cloud-image VMs dropped from the journal; on the observability VM also the switch read every 60 s and the
# edge pair's request counters no longer kept.
ISSUE_319_AGENT = ("#319: unread node exporter series dropped by name; the serial console loop dropped from the journal",
                   re.compile("|".join(re.escape(line) for line in (
                       '',
                       "  // Node exporter series no dashboard, rule or script reads (#319, about 500 series): device and clocksource info,",
                       "  // voltages and the lower temperature limits of the sensors, the exporter's own error counter. The collectors stay.",
                       '  rule {',
                       '    source_labels = ["__name__"]',
                       '    regex         = "node_disk_(info|device_mapper_info|filesystem_info)|node_time_clocksource_(available|current)_info|node_hwmon_in_.+|node_hwmon_temp_min_celsius|promhttp_metric_handler_errors_total"',
                       '    action        = "drop"',
                       '  }',
                       "  // The cloud-image VMs have no serial port: serial-getty@ttyS0 fails and is restarted every 10 seconds (#319, about",
                       "  // 27 MB a day). Its own two lines, and systemd's three lines about it, which on these hosts keep their message text",
                       "  // (only the workstation rebuilds init.scope lines). Any other line of either unit stays.",
                       '  stage.match {',
                       '    selector            = "{unit=\\"serial-getty@ttyS0.service\\"} |~ \\"^(-: failed to get terminal attributes: Input/output error|could not get terminal name: -22)$\\""',
                       '    selector            = "{unit=\\"init.scope\\"} |~ \\"^(serial-getty@ttyS0\\\\\\\\.service: (Scheduled restart job, restart counter is at [0-9]+|Deactivated successfully)|Started serial-getty@ttyS0\\\\\\\\.service - Serial Getty on ttyS0)\\\\\\\\.$\\""',
                       '    action              = "drop"',
                       '    drop_counter_reason = "serial_getty_loop"',
                   ))))
ISSUE_319_INFRA = ("#319: the switch read every 60 s; the edge pair's request counters and times no longer kept",
                   re.compile("|".join(re.escape(line) for line in (
                       "// written by the role from the secret store (path /switch). The switch only has 32-bit byte counters, which wrap",
                       "// after 4 GiB: read every 15 seconds they stay correct up to about 2.3 Gbit/s.",
                       "// written by the role from the secret store (path /switch). Read once a minute like everything else of its size",
                       "// (#319). The switch only has 32-bit byte counters, which wrap after 4 GiB: read every 60 seconds a port's rate stays",
                       "// correct up to about 570 Mbit/s averaged over the minute; above that a wrap is taken for a reset and the rate reads low.",
                       '\tscrape_interval = "15s"',
                       '\tscrape_interval = "60s"',
                       "// and metrics port. Requests and time per service and code, and the end date of the certificate each one holds.",
                       "// and metrics port. Open connections and the end date of the certificate each one holds; the request counters",
                       "// and times are not kept (#319: nothing read them; the access logs answer per request).",
                       '\t\tregex         = "up|traefik_service_requests_total|traefik_service_request_duration_seconds_(sum|count)|traefik_entrypoint_requests_total|traefik_open_connections|traefik_tls_certs_not_after"',
                       '\t\tregex         = "up|traefik_open_connections|traefik_tls_certs_not_after"',
                   ))))
ISSUE_406_INFRA = ("#406: the GeoIP databases' state through node_exporter's textfile collector on the observability VM",
                   re.compile("|".join(re.escape(line) for line in (
                       '  set_collectors = ["cpu", "meminfo", "filesystem", "diskstats", "netdev", "loadavg", "pressure", "uname", "time", "vmstat"]',
                       '  set_collectors = ["cpu", "meminfo", "filesystem", "diskstats", "netdev", "loadavg", "pressure", "uname", "time", "vmstat", "textfile"]',
                       "  // Metrics other tools on this host write as files (*.prom): the GeoIP databases' build time and last update (#406).",
                       '  textfile {',
                       '    directory = "/var/lib/alloy-geoip-metrics"',
                       '  }',
                       '',
                   ))))
ISSUE_1044_INFRA = ("#1044: the access point read over SNMP v2c, its own exporter, scrape and relabelling beside the switch's",
                    re.compile("|".join(re.escape(line) for line in (
                        '// (infra-observability-01) only. What is watched here must not depend on k3s: the switch, pfSense, the edge',
                        '// (infra-observability-01) only. What is watched here must not depend on k3s: the switch, the access point, pfSense, the edge',
                        '// The access point (TP-Link EAP720, 192.168.0.2, #1044) over SNMP v2c, which it answers from this VM only: state,',
                        '// bytes, frames, errors and discards of its uplink, bridge and two radios, and the number of connected clients',
                        '// (module eap_if of snmp.yml). Its own component and sign-in file (/etc/alloy-snmp/access-point.yml, the community from',
                        '// the secret store, path /access-point), so that a failure on one device never silences the other. Once a minute, like',
                        '// the switch: its 32-bit byte counters wrap after 4 GiB, so a rate stays correct up to about 570 Mbit/s averaged over',
                        '// the minute; above that (the 2.5 Gbit/s uplink can wrap in 14 s) it reads low, which the dashboard says.',
                        'prometheus.exporter.snmp "access_point" {',
                        '\tconfig_files = ["/etc/alloy/snmp.yml", "/etc/alloy-snmp/access-point.yml"]',
                        '',
                        '\ttarget "access_point" {',
                        '\t\taddress = "192.168.0.2"',
                        '\t\tmodule  = "eap_if"',
                        '\t\tauth    = "access_point_v2c"',
                        '\t}',
                        '}',
                        'prometheus.scrape "access_point" {',
                        '\ttargets         = prometheus.exporter.snmp.access_point.targets',
                        '\tscrape_interval = "60s"',
                        '\tscrape_timeout  = "12s"',
                        '\tforward_to      = [prometheus.relabel.access_point.receiver]',
                        'prometheus.relabel "access_point" {',
                        '\tforward_to = [prometheus.remote_write.default.receiver]',
                        '\trule {',
                        '\t\tsource_labels = ["__name__"]',
                        '\t\tregex         = "up|sysUpTime|eapClientCount|ifOperStatus|ifSpeed|if(In|Out)(Octets|UcastPkts|Discards|Errors)"',
                        '\t\taction        = "keep"',
                        '\t// The uplink, the bridge and the two radios, by name; ath0 and ath10 repeat the radios and the other interfaces',
                        '\t// carry nothing of their own. A series without an interface (up, sysUpTime, the clients) has an empty ifDescr.',
                        '\t\tsource_labels = ["ifDescr"]',
                        '\t\tregex         = "|eth0|br0|wifi0|wifi1"',
                        '\t\ttarget_label = "job"',
                        '\t\treplacement  = "access-point"',
                        '\t\ttarget_label = "instance"',
                    ))))
for _host in sorted({host for hosts in GROUPS.values() for host in hosts} - {WORKSTATION}):
    LATER.setdefault(_host, []).append(ISSUE_319_AGENT)
LATER["infra-observability-01"].append(ISSUE_319_INFRA)
LATER["infra-observability-01"].append(ISSUE_406_INFRA)
LATER["infra-observability-01"].append(ISSUE_1044_INFRA)


def test_other_hosts_unchanged(head, base):
    used = set()
    for host, text in head.items():
        if host == WORKSTATION:
            continue
        # The access probes' block is generated from ansible/vars/dns.yml and checked by tests/access.py
        # (scripts/access-probes.py --check): a name added there changes it without touching the workstation.
        text = re.sub(r"(?s)// BEGIN access probes.*?// END access probes\n", "", text)
        # The firewall log pipeline (#399) is a file of its own appended on the observability VM only, checked by
        # tests/pfsense-filterlog.py: exactly that file is left out here, on that host and nowhere else.
        pipeline = "\n" + (ROOT / "services/observability/firewall-log.alloy").read_text().rstrip("\n") + "\n"
        assert (pipeline in text) == (host == "infra-observability-01"), f"{host}: the firewall log pipeline belongs to the observability VM only"
        text = text.replace(pipeline, "")
        # Suricata's EVE pipeline (#542): the same, a file of its own on the observability VM only, checked by
        # tests/suricata-eve.py.
        eve = "\n" + (ROOT / "services/observability/suricata-eve.alloy").read_text().rstrip("\n") + "\n"
        assert (eve in text) == (host == "infra-observability-01"), f"{host}: the Suricata EVE pipeline belongs to the observability VM only"
        text = text.replace(eve, "")
        # The platform's own metrics (#426): a block of its own in infrastructure.alloy, on the observability VM only,
        # checked by tests/observability.py (platform_metrics).
        own = re.compile(r"(?s)// BEGIN observability self-metrics.*?// END observability self-metrics\n\n")
        assert bool(own.search(text)) == (host == "infra-observability-01"), f"{host}: the platform's own metrics belong to the observability VM only"
        text = own.sub("", text)
        changed = [line[2:] for line in difflib.ndiff(base[host].splitlines(), text.splitlines()) if line[:2] in ("+ ", "- ")]
        for line in changed:
            allowed = [why for why, pattern in LATER.get(host, []) if pattern.fullmatch(line)]
            assert allowed, f"{host}: its agent configuration changed (the workstation's change must not touch it): {line[:120]!r}"
            used.update(allowed)
    assert used == {why for entries in LATER.values() for why, _ in entries}, "an entry of LATER that no host's change uses: remove it"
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
    # one journal source, as JSON, through the workstation's process and then the redaction; its first start sends no
    # history (the lead's decision after review 120)
    assert re.search(r'loki\.source\.journal "journal" \{\n  max_age        = "1m"\n', text), "the workstation's journal reads history"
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


# --- The workstation's loki.process stages, parsed from the rendered file and run on journal entries (review 120,
# finding 8). The semantics are Loki's pipeline as documented: the extracted map starts with the entry's labels;
# stage.drop matches `value` exactly or searches `expression` in its source (the line without one), a missing source
# drops nothing; stage.json copies the named top-level fields; stage.output replaces the line when its source exists;
# stage.template renders Go's text/template (the subset used: if/with/else/end, and, or, fields); stage.match takes a
# label matcher and an optional line filter, then drops (action "drop") or runs its own stages. Not Alloy itself.

def parse_stages(lines, i=0):
    """The stages from lines[i] to the closing brace of their block: [(kind, attributes, nested stages)]."""
    stages = []
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if line == "}":
            return stages, i
        start = re.fullmatch(r"stage\.(\w+) \{", line)
        if not start:
            continue
        kind, attrs, nested = start.group(1), {}, []
        while True:
            line = lines[i].strip()
            if line == "}":
                i += 1
                break
            if line.startswith("stage."):
                # a match's own stages come last in it and end with its closing brace
                nested, i = parse_stages(lines, i)
                break
            if line.endswith("= {"):
                name, mapping = line.split()[0], {}
                i += 1
                while lines[i].strip() != "}":
                    key, value = re.fullmatch(r'(\w+)\s*=\s*(".*"),', lines[i].strip()).groups()
                    mapping[key] = json.loads(value)
                    i += 1
                attrs[name] = mapping
            elif "=" in line:
                name, value = re.fullmatch(r"(\w+)\s*=\s*(.+)", line).groups()
                attrs[name] = json.loads(value)
            i += 1
        stages.append((kind, attrs, nested))
    return stages, i


def parse_process(text):
    stages, _ = parse_stages(block(text, 'loki.process "journal" {').splitlines()[1:])
    return stages


def run_with(tokens, data):
    """Evaluates the tokens: if/with/else/end blocks are resolved before their body is rendered."""
    def value(expr, dot):
        expr = expr.strip()
        if expr.startswith("(") and expr.endswith(")"):
            return value(expr[1:-1], dot)
        words = re.findall(r"\([^()]*\)|\S+", expr)
        if words[0] in ("and", "or"):
            values = [value(w, dot) for w in words[1:]]
            pick = (lambda v: not v) if words[0] == "and" else (lambda v: bool(v))
            return next((v for v in values if pick(v)), values[-1])
        return dot if expr == "." else data.get(expr[1:])

    def parse(pos):
        """[(text) | ('value', expr) | ('if'/'with', expr, body, otherwise)] up to end/else."""
        items = []
        while pos < len(tokens):
            piece = tokens[pos]
            pos += 1
            if not piece.startswith("{{"):
                items.append(piece)
                continue
            action = piece[2:-2].strip()
            if action in ("end", "else"):
                return items, pos, action
            kind = re.match(r"(if|with) (.*)", action)
            if kind:
                body, pos, end = parse(pos)
                otherwise = []
                if end == "else":
                    otherwise, pos, _ = parse(pos)
                items.append((kind.group(1), kind.group(2), body, otherwise))
            else:
                items.append(("value", action))
        return items, pos, None

    def render(items, dot):
        out = []
        for item in items:
            if isinstance(item, str):
                out.append(item)
            elif item[0] == "value":
                v = value(item[1], dot)
                out.append("<no value>" if v is None else str(v))
            else:
                condition = value(item[1], dot)
                if condition:
                    out.append(render(item[2], condition if item[0] == "with" else dot))
                else:
                    out.append(render(item[3], dot))
        return "".join(out)
    return render(parse(0)[0], None)


def selector_matches(selector, labels, line):
    match = re.fullmatch(r'\{(\w+)="([^"]*)"\}(?:\s*(!~|\|~)\s*"((?:\\.|[^"\\])*)")?', selector)
    assert match, f"selector not understood: {selector}"
    name, wanted, operator, pattern = match.groups()
    if labels.get(name, "") != wanted:
        return False
    if operator is None:
        return True
    found = re.search(json.loads(f'"{pattern}"'), line) is not None
    return found if operator == "|~" else not found


def run_process(stages, labels, line):
    """The line as it leaves the workstation's process for the redaction, or None when a stage drops it."""
    extracted = dict(labels)

    def run(stages, line):
        for kind, attrs, nested in stages:
            if kind == "drop":
                source = attrs.get("source")
                if source is not None and source not in extracted:
                    continue
                subject = str(extracted[source]) if source is not None else line
                if "value" in attrs and subject == attrs["value"]:
                    return None
                if "expression" in attrs and re.search(attrs["expression"], subject):
                    return None
            elif kind == "json":
                try:
                    document = json.loads(line)
                except ValueError:
                    continue
                for name, field in attrs["expressions"].items():
                    if field in document:
                        extracted[name] = document[field]
            elif kind == "output":
                if attrs["source"] in extracted:
                    line = str(extracted[attrs["source"]])
            elif kind == "template":
                extracted[attrs["source"]] = run_with(re.split(r"(\{\{.*?\}\})", attrs["template"]), extracted)
            elif kind == "match":
                if selector_matches(attrs["selector"], extracted, line):
                    if attrs.get("action") == "drop":
                        return None
                    line = run(nested, line)
                    if line is None:
                        return None
            else:
                raise AssertionError(f"stage.{kind} is not simulated")
        return line
    return run(stages, line)


def shipped(text, fields):
    """The relabelling then the process, on one journal entry: the line handed to the redaction, or None."""
    if not collected(relabel_rules(text), fields):
        return None
    labels = {"job": "journal", "instance": WORKSTATION}
    if fields.get("_SYSTEMD_UNIT"):
        labels["unit"] = fields["_SYSTEMD_UNIT"]
    labels["level"] = fields.get("PRIORITY_KEYWORD", "info")
    entry = {k: v for k, v in fields.items() if k != "PRIORITY_KEYWORD"}
    return run_process(parse_process(text), labels, json.dumps(entry, separators=(",", ":")))


SUDO = "Started run-p4242-i4243.scope - /usr/bin/sudo -n -u claude-worker bash -lc 'claude --bg'"
# (what, journal fields, the line shipped or None)
PROCESSED = [
    ("a kernel line, verbatim", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "kernel",
                                 "MESSAGE": "Out of memory: Killed process 4242 (cc1plus)"}, "Out of memory: Killed process 4242 (cc1plus)"),
    ("the kernel's audit record", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "0", "SYSLOG_IDENTIFIER": "kernel",
                                   "MESSAGE": "audit: type=1400 apparmor=\"DENIED\" name=\"/home/u/x\""}, None),
    ("ssh, its message", {"_TRANSPORT": "syslog", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0", "SYSLOG_IDENTIFIER": "sshd",
                          "MESSAGE": "Accepted publickey for ubuntu"}, "Accepted publickey for ubuntu"),
    ("a debug line of an allowed unit", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0",
                                         "PRIORITY_KEYWORD": "debug", "MESSAGE": "debug1: x"}, None),
    ("an entry without MESSAGE stays JSON: dropped", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "ssh.service", "_UID": "0",
                                                      "_CMDLINE": "sshd -D"}, None),
    ("systemd starts a worker's scope: rebuilt", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0",
                                                  "MESSAGE": SUDO, "UNIT": "run-p4242-i4243.scope", "JOB_TYPE": "start",
                                                  "JOB_RESULT": "done", "_CMDLINE": "/sbin/init splash"},
     "unit=run-p4242-i4243.scope job=start result=done"),
    ("a unit's end with its CPU: rebuilt", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0",
                                           "MESSAGE": "merge-gate-0a-main-steps-1.service: Consumed 25min CPU time.",
                                           "UNIT": "merge-gate-0a-main-steps-1.service", "CPU_USAGE_NSEC": "1500000000000"},
     "unit=merge-gate-0a-main-steps-1.service cpu_nsec=1500000000000"),
    ("systemd's text without fields: dropped", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0", "MESSAGE": SUDO}, None),
    ("systemd on a login session: dropped", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0", "MESSAGE": SUDO,
                                             "UNIT": "session-3.scope", "JOB_TYPE": "start"}, None),
    ("systemd with a unit but no job, result or CPU: dropped", {"_TRANSPORT": "journal", "_SYSTEMD_UNIT": "init.scope", "_UID": "0",
                                                                "MESSAGE": SUDO, "UNIT": "run-p1-i2.scope"}, None),
    # Alloy's own lines (review 120, finding 2): journald records its stdout at info whatever Alloy's level
    ("Alloy warns", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "alloy.service", "_UID": "997",
                     "MESSAGE": 'ts=2026-12-07T23:00:00Z level=warn msg="error sending batch, will retry"'},
     'ts=2026-12-07T23:00:00Z level=warn msg="error sending batch, will retry"'),
    ("Alloy fails", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "alloy.service", "_UID": "997",
                     "MESSAGE": 'ts=2026-12-07T23:00:00Z level=error msg="failed to start"'}, 'ts=2026-12-07T23:00:00Z level=error msg="failed to start"'),
    ("Alloy's debug echo of a line", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "alloy.service", "_UID": "997",
                                      "MESSAGE": r'ts=2026-12-07T23:00:00Z level=debug msg="stage failed" line="{\"_CMDLINE\":\"sudo -n\"}"'}, None),
    ("Alloy at info", {"_TRANSPORT": "stdout", "_SYSTEMD_UNIT": "alloy.service", "_UID": "997",
                       "MESSAGE": 'ts=2026-12-07T23:00:00Z level=info msg="tailing journal"'}, None),
    ("systemd's line through kmsg: dropped", {"_TRANSPORT": "kernel", "SYSLOG_FACILITY": "3", "SYSLOG_IDENTIFIER": "systemd",
                                              "_PID": "1", "MESSAGE": SUDO}, None),
]


def test_workstation_process(head):
    text = head[WORKSTATION]
    # Alloy's own level pinned to info, on the workstation (the other hosts are byte-identical to BASE)
    assert re.search(r'\nlogging \{\n  level  = "info"\n', text), "the workstation's Alloy log level is not pinned"
    wrong = [(what, shipped(text, fields), want) for what, fields, want in PROCESSED if shipped(text, fields) != want]
    assert not wrong, f"shipped the wrong line: {wrong}"
    # nothing shipped names a command line, sudo or the JSON form
    for _, fields, _ in PROCESSED:
        line = shipped(text, fields)
        assert line is None or not re.search(r"sudo|claude-worker|_CMDLINE|^\{", line), line


def test_no_process_collection(head):
    for host, text in head.items():
        assert "prometheus.exporter.process" not in text, host
        collectors = json.loads(re.search(r"set_collectors = (\[.*\])", text).group(1))
        assert not {"processes", "process", "perf", "interrupts", "tcpstat"} & set(collectors), (host, collectors)
        guard = 'expression = "\\"_(CMDLINE|EXE|COMM|SYSTEMD_UNIT|TRANSPORT)\\":"'
        code = "\n".join(line for line in text.replace(guard, "").splitlines() if not line.lstrip().startswith("//"))
        assert "cmdline" not in code.lower(), f"{host}: a command line is named outside the JSON guard"


def test_workstation_filesystems(head):
    # review 120, finding 3: no mount path chosen by an account becomes a label; the node exporter searches its regexes
    def excludes(text):
        found = dict(re.findall(r'^\s*(fs_types_exclude|mount_points_exclude)\s*=\s*(".*")$', text, re.M))
        return {name: json.loads(value) for name, value in found.items()}
    workstation, other = excludes(head[WORKSTATION]), excludes(head["storage-01"])
    for fstype in ("fuse", "fuse.sshfs", "fuse.rclone", "devtmpfs", "nfs4"):
        assert re.search(workstation["fs_types_exclude"], fstype), fstype
    for fstype in ("ext4", "btrfs", "xfs", "zfs", "tmpfs"):  # tmpfs: statted, then /tmp only kept (TASK-125)
        assert not re.search(workstation["fs_types_exclude"], fstype), fstype
    assert re.search(other["fs_types_exclude"], "tmpfs"), "the other hosts still exclude tmpfs"
    for path in ("/home/ubuntu/remote", "/media/ubuntu/usb-disk", "/srv/agent-work/task-1/mnt", "/run/user/1000", "/mnt/pve/x"):
        assert re.search(workstation["mount_points_exclude"], path), path
    for path in ("/", "/home", "/boot/efi", "/srv", "/srv/agent-work", "/var"):
        assert not re.search(workstation["mount_points_exclude"], path), path
    assert not re.search(other["fs_types_exclude"], "fuse.sshfs") and not re.search(other["mount_points_exclude"], "/home/x")


def metric_relabel(text, labels):
    """The rules of `prometheus.relabel "host"` on one series: replace (the default), keep, drop, labeldrop; RE2 full-match."""
    labels = dict(labels)
    for body in re.findall(r"\n  rule \{\n(.*?)\n  \}", block(text, 'prometheus.relabel "host" {'), re.S):
        rule = {name: json.loads(value) for name, value in re.findall(r"^\s*(\w+)\s*=\s*(.+)$", body, re.M)}
        action, regex = rule.get("action", "replace"), rule.get("regex", "(.*)")
        if action == "labeldrop":
            labels = {k: v for k, v in labels.items() if not re.fullmatch(regex, k)}
            continue
        value = rule.get("separator", ";").join(labels.get(name, "") for name in rule.get("source_labels", []))
        match = re.fullmatch(regex, value)
        if action == "keep" and not match or action == "drop" and match:
            return None
        if action == "replace" and match:
            labels[rule["target_label"]] = re.sub(r"\$(\d+)", lambda m: match.group(int(m.group(1))) or "", rule.get("replacement", "$1"))
    return labels


def test_workstation_tmpfs(head):
    # TASK-125: of tmpfs, /tmp only reaches VictoriaMetrics from the workstation; no marker label leaves the agent
    series = lambda fstype, mountpoint: {"__name__": "node_filesystem_avail_bytes", "fstype": fstype, "mountpoint": mountpoint}  # noqa: E731
    kept = metric_relabel(head[WORKSTATION], series("tmpfs", "/tmp"))
    assert kept == {**series("tmpfs", "/tmp"), "instance": WORKSTATION}, kept
    for mountpoint in ("/run", "/run/user/1000", "/dev/shm", "/run/lock", "/var/tmp", "/tmp/x", "/tmpfoo", "/srv/agent-work/s/tmp"):
        assert metric_relabel(head[WORKSTATION], series("tmpfs", mountpoint)) is None, mountpoint
    for mountpoint in ("/", "/srv/agent-work"):
        assert metric_relabel(head[WORKSTATION], series("ext4", mountpoint)) == {**series("ext4", mountpoint), "instance": WORKSTATION}
    assert metric_relabel(head[WORKSTATION], {"__name__": "node_load1"}) == {"__name__": "node_load1", "instance": WORKSTATION}
    assert "__tmpfs_measured" not in block(head["storage-01"], 'prometheus.relabel "host" {')


def test_alloy_groups(head):
    # review 120, finding 7: on the workstation the alloy account is in systemd-journal only, not adm (auth.log)
    import jinja2
    tasks = yaml.safe_load((ROOT / "ansible/roles/alloy_agent/tasks/main.yml").read_text())
    task = next(t for t in tasks if t.get("name") == "Let Alloy read the systemd journal")["ansible.builtin.user"]
    assert isinstance(task["groups"], str) and isinstance(task["append"], str), f"the alloy account's groups are not chosen per host: {task}"
    env = jinja2.Environment()
    env.filters["bool"] = lambda value: str(value).lower() in ("true", "1", "yes")

    def evaluate(expression, workstation):
        return env.from_string(f"{{{{ ({expression.strip()[2:-2]}) | tojson }}}}").render(alloy_agent_workstation=workstation)
    assert json.loads(evaluate(task["groups"], True)) == ["systemd-journal"] and json.loads(evaluate(task["append"], True)) is False
    assert json.loads(evaluate(task["groups"], False)) == ["systemd-journal", "adm"] and json.loads(evaluate(task["append"], False)) is True
    # nothing on the workstation reads a file that adm would open
    assert not re.search(r"loki\.source\.file|local\.file", head[WORKSTATION])


def test_workstation_write_path(head):
    text = head[WORKSTATION]
    assert 'url = "http://192.168.0.55:8428/api/v1/write"' in text and 'url = "http://192.168.0.55:3100/loki/api/v1/push"' in text
    assert 'replacement  = "agent-compute-01"' in text and 'instance = "agent-compute-01"' in text
    assert 'job = "journal"' in text and 'target_label  = "unit"' in text and 'target_label  = "level"' in text
    # the storage VM keeps the edge path
    assert 'url = "https://metrics.doku-lab.net/api/v1/write"' in head["storage-01"]


def test_playbook_and_make():
    plays = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())
    workstation = [p for p in plays if p["hosts"] == "agent_compute"]
    assert len(workstation) == 1 and workstation[0]["roles"] == ["alloy_agent"] and workstation[0]["become"] is True
    make = (ROOT / "Makefile").read_text()
    target = make[make.index("\nobservability-agent-compute:"):]
    target = target[:target.index("\n\n")]
    assert 'test "$(OBSERVABILITY_AGENT_COMPUTE_APPROVED)" = yes' in target and "--limit agent_compute" in target and "$(AGENT_COMPUTE_DIR)" in target


def main():
    head = render_all(ROOT)
    base = render_all(base_tree())
    test_other_hosts_unchanged(head, base)
    test_workstation_journal(head)
    test_workstation_process(head)
    test_workstation_filesystems(head)
    test_alloy_groups(head)
    test_workstation_tmpfs(head)
    test_no_process_collection(head)
    test_workstation_write_path(head)
    test_playbook_and_make()
    print(f"PASS: the other {len(head) - 1} hosts' agent configuration is {BASE[:12]}'s except the named later changes; the workstation's journal "
          f"allow-list ({len(ENTRIES)} entries), its process stages run on {len(PROCESSED)} entries, no process collection, its write path")


if __name__ == "__main__":
    main()
