#!/usr/bin/env python3
"""Offline tests of the PostgreSQL native backups (TASK-070): the WAL-archiving switch in the Patroni settings, the
role pgbackrest (templates, secrets, what it never touches), its scheduled-run script against fake commands, the
alerts and the textfile collector that feeds them, the restore drill's guards, the Garage bucket and the Make gates.

No infrastructure, no network, no loopback listener, no helm: templates render with ansible-playbook on localhost,
the script runs in this process with its commands replaced, Make runs with an empty environment.
"""
import concurrent.futures
import datetime
import fcntl
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import budget  # noqa: E402 - TEST_JOBS or the granted CPUs (TASK-118)
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
PATRONI = ROOT / "ansible/roles/patroni_postgresql"
ROLE = ROOT / "ansible/roles/pgbackrest"
ALLOY = ROOT / "ansible/roles/alloy_agent"
MEMBERS = {"pg-01": "192.168.0.61", "pg-02": "192.168.0.62", "pg-03": "192.168.0.63"}
SYNTHETIC = {"PG_SUPERUSER_PASSWORD": "s" * 40, "PG_REPLICATION_PASSWORD": "r" * 40, "PG_REWIND_PASSWORD": "w" * 40,
             "PG_RESTAPI_PASSWORD": "a" * 40, "DOKU_PG_BACKUP_ACCESS_KEY_ID": "GKsynthetic0000000000000000",
             "DOKU_PG_BACKUP_SECRET_ACCESS_KEY": "synthetic-secret-" + "k" * 40, "PG_BACKUP_CIPHER_PASS": "synthetic-pass-" + "p" * 40}


def parallel_jobs():
    """Side by side at most: TEST_JOBS, or half the CPUs granted (at most 8)."""
    return budget.jobs(1 << 16, most=8)


def load_yaml(path):
    return yaml.safe_load((ROOT / path).read_text())


# Renders and evaluations a test announces first (prerender, preevaluate) run in one ansible-playbook start; render
# and ansible_eval then return them as if they had started their own (TASK-118: each start costs about a second, the
# step made 33). Keyed by every argument, so a call that was not announced, or differs, starts its own as before.
RENDERED = {}
EVALUATED = {}


def render_key(role_dir, template, extra=None, host="pg-02", groups=None):
    return json.dumps([str(role_dir), template, extra or {}, host, groups], sort_keys=True)


def render_many(role_dir, requests, groups=None):
    """Templates of one role rendered by ONE ansible-playbook on localhost, the role's defaults at group "all": one play
    per (template, extra, host), extra as that task's variables (as -e before: nothing between them sets these names).
    Returns the texts in order."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        defaults = yaml.safe_load((role_dir / "defaults/main.yml").read_text())
        children = groups or {"postgresql": {"vars": {"patroni_virtual_ip": "192.168.0.60", "ansible_connection": "local"},
                                             "hosts": {name: {"ansible_host": ip} for name, ip in MEMBERS.items()}}}
        (base / "inventory.json").write_text(json.dumps({"all": {"vars": {**defaults, "role_path": str(role_dir)}, "children": children}}))
        plays = [{"hosts": host, "gather_facts": False, "tasks": [
            {"ansible.builtin.template": {"src": str(role_dir / "templates" / template), "dest": str(base / f"out-{index}")},
             **({"vars": extra} if extra else {})}]} for index, (template, extra, host) in enumerate(requests)]
        (base / "render.yml").write_text(yaml.safe_dump(plays))
        facts = {"ansible_facts": {"memtotal_mb": 3916}}
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(base / "inventory.json"), "-e", json.dumps(facts),
                                 str(base / "render.yml")], capture_output=True, text=True,
                                env={**os.environ, "ANSIBLE_NOCOLOR": "1", **SYNTHETIC})
        assert result.returncode == 0, result.stdout + result.stderr
        return [(base / f"out-{index}").read_text() for index in range(len(requests))]


def prerender(role_dir, requests, groups=None):
    """requests: [(template, extra, host)], rendered in one start for the render() calls that follow."""
    for (template, extra, host), text in zip(requests, render_many(role_dir, requests, groups)):
        RENDERED[render_key(role_dir, template, extra, host, groups)] = text


def render(role_dir, template, extra=None, host="pg-02", groups=None):
    """One template of a role, rendered by ansible-playbook on localhost with the role's defaults at group "all"."""
    key = render_key(role_dir, template, extra, host, groups)
    if key not in RENDERED:
        RENDERED[key] = render_many(role_dir, [(template, extra, host)], groups)[0]
    return RENDERED[key]


def tasks_of(path):
    return {t["name"]: t for t in yaml.safe_load((ROOT / path).read_text())}


def test_archive_switch():
    """The switch adds exactly the archive parameters to the cluster-wide settings, and the way back archives nothing."""
    switch = load_yaml("ansible/vars/postgresql-backup.yml")["postgresql_wal_archive"]
    assert switch in ("off", "pgbackrest", "retiring"), switch
    prerender(PATRONI, [(template, {"postgresql_wal_archive": value}, "pg-02") for value in ("off", "pgbackrest", "retiring")
                        for template in ("dcs.yml.j2", "patroni.yml.j2")])
    params = {}
    for value in ("off", "pgbackrest", "retiring"):
        dcs = yaml.safe_load(render(PATRONI, "dcs.yml.j2", {"postgresql_wal_archive": value}))
        params[value] = dcs["postgresql"]["parameters"]
        bootstrap = yaml.safe_load(render(PATRONI, "patroni.yml.j2", {"postgresql_wal_archive": value}))["bootstrap"]["dcs"]
        assert bootstrap == dcs, f"{value}: the bootstrap settings and the applied ones agree"
        # Nothing else changes: replication, synchronous mode and every other parameter stay as they are.
        assert {k: v for k, v in dcs.items() if k != "postgresql"} == {k: v for k, v in load_yaml(
            "ansible/roles/patroni_postgresql/defaults/main.yml")["patroni_dcs"].items() if k != "postgresql"}
    assert not {k for k in params["off"] if k.startswith("archive_")}
    archive = {k: v for k, v in params["pgbackrest"].items() if k.startswith("archive_")}
    assert archive == {"archive_mode": "on", "archive_command": "pgbackrest --stanza=doku-pg archive-push %p", "archive_timeout": 900}, archive
    assert {k: v for k, v in params["retiring"].items() if k.startswith("archive_")} == {"archive_mode": "off", "archive_command": "/bin/true"}
    base = {k: v for k, v in params["off"].items()}
    assert {k: v for k, v in params["pgbackrest"].items() if not k.startswith("archive_")} == base
    # The stanza in archive_command is the role's.
    assert load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_stanza"] == load_yaml(
        "ansible/roles/patroni_postgresql/defaults/main.yml")["patroni_scope"]

    # The Patroni role refuses "pgbackrest" before pgBackRest is configured, and checks before it writes the settings.
    names = [t["name"] for t in yaml.safe_load((PATRONI / "tasks/main.yml").read_text())]
    guard = names.index("Refuse WAL archiving before pgBackRest is configured on this member")
    assert names.index("Check the WAL-archiving switch") < guard < names.index("Write the cluster-wide Patroni settings")
    looked = tasks_of("ansible/roles/patroni_postgresql/tasks/main.yml")["Look for pgBackRest and its configuration"]["loop"]
    assert looked == ["/usr/bin/pgbackrest", "/etc/pgbackrest/pgbackrest.conf", "/etc/pgbackrest/conf.d/secrets.conf"]
    # "off" is accepted only where archive_mode is known to be off: a member holding a database must answer "off" (a
    # failed read refuses); a member being built (no PG_VERSION) has nothing to keep. The check reads only.
    tasks = tasks_of("ansible/roles/patroni_postgresql/tasks/main.yml")
    has_database = tasks["Find whether this member holds a database"]
    assert has_database["ansible.builtin.stat"]["path"] == "{{ patroni_data_dir }}/PG_VERSION"
    live = tasks["Read whether WAL archiving is in effect on this member"]
    assert live["ansible.builtin.command"]["argv"] == ["psql", "-X", "-At", "-c", "SHOW archive_mode"]
    assert live["when"] == "postgresql_wal_archive == 'off' and patroni_has_database.stat.exists"
    assert live["failed_when"] is False and live["changed_when"] is False
    refusal = tasks['Refuse "off" unless archive_mode is known to be off']
    assert refusal["when"] == "postgresql_wal_archive == 'off'" and '"retiring"' in refusal["ansible.builtin.assert"]["fail_msg"]
    assert "could not be read" in refusal["ansible.builtin.assert"]["fail_msg"]
    condition = refusal["ansible.builtin.assert"]["that"]
    scenarios = ((True, {"rc": 0, "stdout": "on"}, True), (True, {"rc": 0, "stdout": "off"}, False),
                 (True, {"rc": 2, "stdout": "", "stderr": "connection refused"}, True),
                 (False, {"skipped": True, "changed": False}, False))
    refusal_cases = [(condition, {"patroni_has_database": {"stat": {"exists": exists}}, "patroni_live_archive_mode": read})
                     for exists, read, _ in scenarios]
    missing = tasks["Name what the cluster-wide write lacks"]
    expression_text = missing["ansible.builtin.set_fact"]["patroni_cluster_write_missing"]
    cluster = {"json": {"members": [{"name": "pg-01", "role": "leader"}, {"name": "pg-02", "role": "replica"}]}}

    def lacks_cases(switch):
        return [(expression_text, {"patroni_cluster": cluster, "postgresql_wal_archive": switch,
                                   "patroni_leader_name": missing["vars"]["patroni_leader_name"]})]
    preevaluate([(refusal_cases, "localhost")] + [(lacks_cases(switch), hosts) for hosts, switch in (
        ("postgresql", "off"), ("postgresql", "pgbackrest"), ("pg-01", "pgbackrest"), ("pg-01", "off"), ("pg-03", "pgbackrest"),
        ("pg-03", "off"))])
    values = ansible_values(refusal_cases)
    assert values == [not refused for _, _, refused in scenarios], values
    order = list(tasks)
    assert order.index("Find whether this member holds a database") < order.index("Read whether WAL archiving is in effect on this member") \
        < order.index(refusal["name"]) < order.index("Write the cluster-wide Patroni settings")
    # The cluster-wide write only from a play that reached the leader (its checks ran there); "off" also needs every
    # member of the group, each having read off. Otherwise a message.
    names = list(tasks)
    missing = tasks["Name what the cluster-wide write lacks"]
    apply = tasks["Apply the cluster-wide Patroni settings"]
    skipped = tasks["Say why the cluster-wide settings are not applied"]
    assert names.index(refusal["name"]) < names.index(missing["name"]) < names.index(skipped["name"]) < names.index(apply["name"])
    assert apply["when"] == "patroni_cluster_write_missing | length == 0" and skipped["when"] == "patroni_cluster_write_missing | length > 0"

    def lacks(hosts, switch):
        return ansible_eval(lacks_cases(switch), hosts=hosts)[0]
    assert set(map(tuple, lacks("postgresql", "off").values())) == {()}, "every member reached: the write"
    assert set(map(tuple, lacks("postgresql", "pgbackrest").values())) == {()}
    assert lacks("pg-01", "pgbackrest") == {"pg-01": []}, "the leader alone suffices for other switches"
    assert lacks("pg-01", "off") == {"pg-01": ["pg-02", "pg-03"]}, "--limit <leader> with off: skipped"
    assert lacks("pg-03", "pgbackrest") == {"pg-03": ["the leader pg-01"]}
    assert lacks("pg-03", "off") == {"pg-03": ["the leader pg-01", "pg-01", "pg-02"]}
    # The upgrade applies the role to the leader alone, then one standby at a time: with "off" the write is skipped
    # there, so its last play says so and the upgrade procedure ends with a full configure.
    upgrade = load_yaml("ansible/playbooks/upgrade-postgresql.yml")
    role_plays = [play for play in upgrade if any(r.get("role") == "patroni_postgresql" for r in play.get("roles", []))]
    assert [play["hosts"] for play in role_plays] == ["pg_leader", "pg_standby"] and role_plays[1]["serial"] == 1
    assert lacks("pg-01", "off") != {"pg-01": []}, "the leader's play alone cannot write off"
    finish = upgrade[-1]["tasks"][-1]
    assert upgrade[-1]["hosts"] == "pg_leader" and finish["name"] == "Say that the cluster-wide settings still need a full configure"
    assert finish["when"] == "patroni_cluster_write_missing | default([]) | length > 0"
    assert "make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes" in " ".join(finish["ansible.builtin.debug"]["msg"].split())
    procedure = (ROOT / "docs/guides/postgresql-major-version-upgrade-how-the-shared-cluster-move.md").read_text()
    steps = procedure.split("## The upgrade", 1)[1].split("```", 2)[1]
    assert steps.index("make postgresql-upgrade") < steps.index("# 3.") < steps.index("make postgresql-configure POSTGRESQL_CONFIGURE_APPROVED=yes")
    assert "expected:" in steps.split("# 3.", 1)[1]
    # Every play that applies the Patroni role reads the switch; one that did not would drop the archive parameters.
    for playbook in ("configure-postgresql.yml", "upgrade-postgresql.yml"):
        for play in load_yaml(f"ansible/playbooks/{playbook}"):
            roles = [r if isinstance(r, str) else r["role"] for r in play.get("roles", [])]
            if "patroni_postgresql" in roles:
                assert "../vars/postgresql-backup.yml" in play["vars_files"], f"{playbook}: {play['name']}"


def test_role():
    defaults = load_yaml("ansible/roles/pgbackrest/defaults/main.yml")
    assert re.fullmatch(r"\d+\.\d+\.\d+-\d+\.pgdg13\+\d+", defaults["pgbackrest_version"]), "pinned, from trixie-pgdg"
    patroni = load_yaml("ansible/roles/patroni_postgresql/defaults/main.yml")
    assert defaults["pgbackrest_pg_path"] == f"/var/lib/postgresql/{patroni['patroni_postgresql_version']}/{patroni['patroni_scope']}"
    prerender(ROLE, [("pgbackrest.conf.j2", None, "pg-02"), ("pgbackrest.conf.j2", {"pgbackrest_s3_storage_host": "http://192.168.0.13:30188"}, "pg-02"),
                     ("secrets.conf.j2", None, "pg-02"), ("pgbackrest-run.default.j2", None, "pg-03")]
              + [(f"{name}.j2", None, "pg-02") for name in ("pgbackrest-backup@.service", "pgbackrest-backup.timer",
                                                             "pgbackrest-metrics.service", "pgbackrest-metrics.timer")])
    conf = render(ROLE, "pgbackrest.conf.j2")
    settings = dict(line.split("=", 1) for line in conf.splitlines() if "=" in line and not line.startswith("#"))
    expected = {"repo1-type": "s3", "repo1-s3-endpoint": "s3.doku-lab.net", "repo1-s3-bucket": "doku-pg-backup",
                "repo1-s3-region": "garage", "repo1-s3-uri-style": "path", "repo1-storage-verify-tls": "y",
                "repo1-cipher-type": "aes-256-cbc", "repo1-retention-full": "2", "backup-standby": "n",
                "archive-async": "y", "pg1-path": "/var/lib/postgresql/18/doku-pg", "process-max": "1", "start-fast": "n"}
    assert {k: settings.get(k) for k in expected} == expected, settings
    assert "[doku-pg]" in conf
    # Through the edge pair by default; straight to Garage's port only while the edge pair is being rebuilt.
    assert "repo1-storage-host" not in settings
    direct = render(ROLE, "pgbackrest.conf.j2", {"pgbackrest_s3_storage_host": "http://192.168.0.13:30188"})
    assert "repo1-storage-host=http://192.168.0.13:30188" in direct.splitlines()
    garage_port = re.search(r"backend: \"http://([0-9.]+:\d+)\"", next(
        line for line in (ROOT / "ansible/vars/edge.yml").read_text().splitlines() if "name: s3," in line)).group(1)
    order = (ROOT / "docs/architecture/backup-and-recovery.md").read_text()
    assert f"http://{garage_port}" in order and order.index("→ the edge pair") < order.index("→ the shared PostgreSQL")
    for secret in ("DOKU_PG_BACKUP_SECRET_ACCESS_KEY", "PG_BACKUP_CIPHER_PASS", "DOKU_PG_BACKUP_ACCESS_KEY_ID"):
        assert SYNTHETIC[secret] not in conf, "no secret in pgbackrest.conf"
    secrets_conf = render(ROLE, "secrets.conf.j2")
    assert {line.split("=", 1)[0] for line in secrets_conf.splitlines() if "=" in line} == {"repo1-s3-key", "repo1-s3-key-secret", "repo1-cipher-pass"}
    assert f"repo1-cipher-pass={SYNTHETIC['PG_BACKUP_CIPHER_PASS']}" in secrets_conf

    tasks = tasks_of("ansible/roles/pgbackrest/tasks/main.yml")
    assert tasks["Require the backup credentials from the environment"]["no_log"] is True
    written = tasks["Write the repository's key and passphrase"]
    assert written["no_log"] is True and written["ansible.builtin.template"]["mode"] == "0640" and written["ansible.builtin.template"]["group"] == "postgres"
    assert tasks["Install pgBackRest {{ pgbackrest_version }}"]["ansible.builtin.apt"]["name"] == "pgbackrest={{ pgbackrest_version }}"
    # Never touches PostgreSQL itself: no service of the cluster, no pg_hba, no firewall, no Patroni settings.
    text = "\n".join(line for line in (ROLE / "tasks/main.yml").read_text().splitlines() if not line.lstrip().startswith("#"))
    for forbidden in ("patroni.service", "name: patroni", "postgresql@", "nftables", "pg_hba", "edit-config", "reloaded", "restarted",
                      "patronictl", "pg_ctl"):
        assert forbidden not in text, forbidden
    services = [t for t in tasks.values() if "ansible.builtin.systemd_service" in t]
    assert {t["ansible.builtin.systemd_service"]["name"] for t in services} == {"pgbackrest-metrics.timer", "pgbackrest-backup.timer"}
    scheduled = tasks["Schedule the daily backup"]["ansible.builtin.systemd_service"]
    assert scheduled["enabled"] == "{{ postgresql_wal_archive == 'pgbackrest' }}", "no backups without archived WAL"
    # Writes to the bucket happen on the primary only; the end-to-end check only once archiving is in effect.
    assert tasks["Create or check the stanza (on the primary)"]["when"] == "inventory_hostname == pgbackrest_leader"
    # After a major upgrade stanza-create fails with pgBackRest's mismatch text: the role says what to run instead.
    upgrade = tasks["Stop with what to run when the stanza is of an earlier database system"]
    generic = tasks["Stop when the stanza could not be created or checked"]
    assert "stanza upgrade" in upgrade["ansible.builtin.fail"]["msg"] and "After a major-version upgrade" in upgrade["ansible.builtin.fail"]["msg"]
    names = list(tasks)
    assert names.index("Create or check the stanza (on the primary)") < names.index(upgrade["name"]) < names.index(generic["name"])
    mismatch = "ERROR: [028]: backup and archive info files exist but do not match the database\nHINT: is this the correct stanza?"
    scenarios = (({"rc": 28, "stderr": mismatch, "stdout": ""}, True, True),
                 ({"rc": 0, "stderr": "", "stdout": "already exists"}, False, False),
                 ({"rc": 82, "stderr": "ERROR: [082]: other", "stdout": ""}, False, True),
                 ({"skipped": True}, False, False))
    cases = []
    for stanza_result, _, _ in scenarios:
        values = {"pgbackrest_leader": "localhost", "pgbackrest_stanza_create": stanza_result}
        cases.append((" and ".join(f"({c})" for c in upgrade["when"]), values))
        cases.append((" and ".join(f"({c})" for c in generic["when"]), values))
    values = ansible_values(cases)
    assert values == [v for _, up, gen in scenarios for v in (up, gen)], values
    guide = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    section = guide[guide.index("## After a major-version upgrade"):guide.index("## Limits")]
    assert section.index("make postgresql-backup-configure") < section.index("stanza-upgrade\"") < section.index("POSTGRESQL_BACKUP_TYPE=full")
    assert "in `pg_wal`**" in section and "waits in the spool" not in guide
    assert "pgbackrest_archive_mode.stdout == 'on'" in tasks["Check archiving end to end (on the primary, after the restart)"]["when"]
    # Garage's name resolves without DNS to the edge pair, which answers for s3 to the LAN.
    dns = {r["domain"]: r["answer"] for r in load_yaml("ansible/vars/dns.yml")["dns_rewrites"]} if "dns_rewrites" in load_yaml("ansible/vars/dns.yml") else None
    answers = re.findall(r"\{domain: s3\.doku-lab\.net, answer: ([0-9.]+)[,}]", (ROOT / "ansible/vars/dns.yml").read_text())
    assert answers == [defaults["pgbackrest_s3_address"]], (answers, dns)
    site = next(s for s in load_yaml("ansible/vars/edge.yml")["edge_sites"] if s["name"] == "s3")
    assert site["lan_only"] is True and "192.168.0.13:30188" in site["backend"]

    units = {name: render(ROLE, f"{name}.j2") for name in ("pgbackrest-backup@.service", "pgbackrest-backup.timer",
                                                           "pgbackrest-metrics.service", "pgbackrest-metrics.timer")}
    for name in ("pgbackrest-backup@.service", "pgbackrest-metrics.service"):
        assert "User=postgres" in units[name] and "EnvironmentFile=/etc/default/pgbackrest-run" in units[name]
    assert "IOSchedulingClass=idle" in units["pgbackrest-backup@.service"] and "backup %i" in units["pgbackrest-backup@.service"]
    assert "Unit=pgbackrest-backup@auto.service" in units["pgbackrest-backup.timer"]
    assert "OnCalendar=*-*-* 04:15:00" in units["pgbackrest-backup.timer"], "after the PBS jobs of 01:30 and 03:00"
    jobs = load_yaml("services/pbs/backup-jobs.yaml")["jobs"]
    assert all(job["schedule"] < "04:15" for job in jobs if job["schedule"][0].isdigit())
    default = render(ROLE, "pgbackrest-run.default.j2", host="pg-03")
    assert "PATRONI_API=http://192.168.0.63:8008" in default and "STANZA=doku-pg" in default


def script():
    spec = importlib.util.spec_from_file_location("pgbackrest_run", ROLE / "files/pgbackrest-run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeCommands:
    """psql and pgbackrest as the script calls them, recording every command."""

    def __init__(self, archive_mode="on", backup_rc=0, recovery="f", info=None, marker_exists=True, markers=()):
        self.calls, self.archive_mode, self.backup_rc, self.recovery = [], archive_mode, backup_rc, recovery
        self.info, self.marker_exists, self.markers = info, marker_exists, list(markers)  # (id, taken_at epoch, nonce)
        self.archive_command = "pgbackrest --stanza=doku-pg archive-push %p"
        self.last_wal = "000000010000000A000000F0"
        self.archived_at = 1766000000  # last_archived_time the drill's coverage check reads
        self.failed_count, self.data_directory = 3, "/nonexistent-data"
        self.listing = None  # `pgbackrest repo-ls` of the WAL archive: lines, or None for a failed listing

    def select_marker(self, sql):
        """The drill's marker query against the rows in self.markers."""
        rows = self.markers
        if match := re.search(r"WHERE id = (\d+) ", sql):
            rows = [r for r in rows if r[0] == int(match.group(1))]
        elif match := re.search(r"WHERE taken_at (<=?) to_timestamp\((\d+)\) ", sql):
            bound = int(match.group(2))
            rows = [r for r in rows if (r[1] <= bound if match.group(1) == "<=" else r[1] < bound)]
        else:
            raise AssertionError(sql)
        assert sql.endswith("ORDER BY id DESC LIMIT 1"), sql
        return "\n".join(f"{r[0]}:{r[2]}" for r in sorted(rows, reverse=True)[:1])

    def __call__(self, argv, check=True):
        self.calls.append(argv)
        out, rc = "", 0
        if argv[0] == "psql":
            sql = argv[-1]
            if sql == "SHOW archive_mode":
                out = self.archive_mode
            elif sql == "SHOW archive_command":
                out = self.archive_command
            elif sql.startswith("SELECT 1 FROM pg_database"):
                out = "1" if self.marker_exists else ""
            elif sql.startswith("INSERT INTO marker"):
                out = "42\nINSERT 0 1"
            elif sql == "SELECT pg_is_in_recovery()":
                out = self.recovery
            elif sql.startswith("SELECT id || ':' || nonce FROM marker"):
                out = self.select_marker(sql)
            elif "archive_timeout" in sql:
                out = f"{self.archived_at}|{self.last_wal}|900|16777216"
            elif "pg_stat_archiver" in sql:
                out = f"1765000000|1764990000|{self.failed_count}|{self.last_wal}|16777216|{self.data_directory}"
        elif argv[0] == "pgbackrest" and argv[-1] == "backup":
            rc = self.backup_rc
        elif argv[0] == "pgbackrest" and argv[-1] == "info":
            rc, out = (0, json.dumps(self.info)) if self.info is not None else (1, "")
        elif argv[0] == "pgbackrest" and "repo-ls" in argv:
            rc, out = (0, "\n".join(self.listing)) if self.listing is not None else (1, "")
        result = subprocess.CompletedProcess(argv, rc, out, "ERROR: [039]: synthetic" if rc else "")
        if check and rc:
            raise run_module.Failure("synthetic failure")
        return result


class Answer:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


run_module = script()
INFO = [{"name": "doku-pg", "status": {"code": 0, "message": "ok"}, "archive": [
    {"id": "18-1", "database": {"id": 1, "repo-key": 1}, "min": "000000010000000A00000001", "max": "000000010000000A000000F0"}],
    "backup": [
    {"label": "20261206-041500F", "type": "full", "timestamp": {"start": 1765000000, "stop": 1765000600},
     "info": {"size": 2_000_000_000, "repository": {"size": 400_000_000, "delta": 400_000_000}}},
    {"label": "20261207-041500F_20261207-041500D", "type": "diff", "timestamp": {"start": 1765086900, "stop": 1765087000},
     "info": {"size": 2_100_000_000, "repository": {"size": 410_000_000, "delta": 30_000_000}}},
    {"label": "20261208-041500F_20261208-041500D", "type": "diff", "error": True, "timestamp": {"start": 1765173300, "stop": 1765173400},
     "info": {"size": 2_100_000_000, "repository": {"size": 410_000_000, "delta": 30_000_000}}}]}]


def test_script():
    config = run_module.settings({"PATRONI_API": "http://192.168.0.61:8008", "METRICS_DIRECTORY": "/nonexistent",
                                  "LOCK_FILE": os.path.join(tempfile.mkdtemp(prefix="pgbackrest-run-"), "run.lock")})
    sunday, monday = datetime.date(2026, 12, 6), datetime.date(2026, 12, 7)
    primary = lambda url, timeout: Answer(200)  # noqa: E731

    # Not the primary: nothing runs, the timer's run succeeds.
    def standby(url, timeout):
        raise run_module.urllib.error.HTTPError(url, 503, "standby", {}, None)
    fake = FakeCommands()
    out = io.StringIO()
    with redirect_stdout(out):
        assert run_module.backup("auto", config, runner=fake, opener=standby, today=sunday) == 0
    assert not fake.calls and "not the primary" in out.getvalue()

    # The primary: archiving checked, the marker written, then the backup of the day's type.
    for today, kind in ((sunday, "full"), (monday, "diff")):
        fake = FakeCommands(marker_exists=False)
        with redirect_stdout(io.StringIO()) as out:
            assert run_module.backup("auto", config, runner=fake, opener=primary, today=today) == 0
        sql = [c[-1] for c in fake.calls if c[0] == "psql"]
        assert sql[0] == "SHOW archive_mode" and "CREATE DATABASE backup_marker" in sql and "REVOKE ALL ON DATABASE backup_marker FROM PUBLIC" in sql
        assert ["pgbackrest", "--stanza=doku-pg", f"--type={kind}", "--annotation=marker=42", "backup"] in fake.calls
        assert fake.calls[-1][-1] == "info", "the finished backup is checked for page checksum errors"
        assert re.search(r"pgbackrest-run: backup succeeded \(type %s, marker 42, \d+ s\)" % kind, out.getvalue())
    assert run_module.backup_type("full", monday, 7) == "full"

    # A backup that found invalid page checksums exits 0 in pgBackRest: the run reports it as a failure, not a success.
    fake = FakeCommands(info=INFO)  # the newest backup in INFO is flagged error: true
    out = io.StringIO()
    try:
        with redirect_stdout(out):
            run_module.backup("auto", config, runner=fake, opener=primary, today=monday)
        raise AssertionError("a backup with checksum errors must fail")
    except run_module.Failure as error:
        assert "20261208-041500F_20261208-041500D completed with invalid page checksums" in str(error), error
        assert "succeeded" not in out.getvalue()
    clean = [{**INFO[0], "backup": INFO[0]["backup"][:2]}]
    with redirect_stdout(io.StringIO()) as out:
        assert run_module.backup("auto", config, runner=FakeCommands(info=clean), opener=primary, today=monday) == 0
    assert "backup succeeded" in out.getvalue()

    # One run at a time: a second run while the lock is held does nothing (no marker, no backup, no FAILED line).
    with tempfile.TemporaryDirectory() as directory:
        locked = {**config, "lock_file": os.path.join(directory, "run.lock")}
        with open(locked["lock_file"], "a") as holder:
            run_module.fcntl.flock(holder, run_module.fcntl.LOCK_EX | run_module.fcntl.LOCK_NB)
            # The timer's run: a quiet skip, exit 0.
            fake = FakeCommands()
            with redirect_stdout(io.StringIO()) as out:
                assert run_module.backup("auto", locked, runner=fake, opener=primary, today=monday) == 0
            assert not fake.calls and "holds the lock" in out.getvalue()
            # An explicit run waits up to the bound, then ends as its own outcome: not a failed backup.
            clock = iter(range(0, 100000, 30))
            naps = []
            fake = FakeCommands()
            try:
                run_module.backup("full", {**locked, "lock_wait": 1800}, runner=fake, opener=primary, today=monday,
                                  sleep=naps.append, clock=lambda: next(clock))
                raise AssertionError("an explicit run behind the lock must not start")
            except run_module.LockBusy as error:
                assert "held the lock for 1800 s; no full backup was started" in str(error)
                assert not isinstance(error, run_module.Failure)
            assert not fake.calls and 25 <= len(naps) <= 60 and max(naps) <= 30, len(naps)  # 30-s naps over 1800 s
            assert run_module.settings({})["lock_wait"] == 1800 and run_module.settings({"LOCK_WAIT_SECONDS": "60"})["lock_wait"] == 60
            # Through main: the distinct line and exit 75, no "backup FAILED" line, which the log alert matches.
            busy = mock.patch.object(run_module, "backup", side_effect=run_module.LockBusy("another backup run held the lock"))
            with busy, mock.patch.object(run_module, "metrics", return_value=0), redirect_stdout(io.StringIO()) as out:
                assert run_module.main(["backup", "full"]) == 75
            assert "pgbackrest-run: backup NOT STARTED: another backup run held the lock" in out.getvalue()
            assert "FAILED" not in out.getvalue()
        fake = FakeCommands()
        with redirect_stdout(io.StringIO()):
            assert run_module.backup("full", locked, runner=fake, opener=primary, today=monday) == 0
        assert any(c[-1] == "backup" for c in fake.calls), "the lock is free again"
        # Released while the explicit run waits: it takes the backup.
        holder = open(locked["lock_file"], "a")
        run_module.fcntl.flock(holder, run_module.fcntl.LOCK_EX | run_module.fcntl.LOCK_NB)

        def release(_seconds):
            holder.close()
        fake = FakeCommands()
        with redirect_stdout(io.StringIO()):
            assert run_module.backup("diff", locked, runner=fake, opener=primary, today=monday, sleep=release) == 0
        assert any(c[-1] == "backup" for c in fake.calls), "taken once the lock was free"
        # The timer's catch-up on a new primary: a backup of that kind less than twelve hours old, so nothing; an
        # explicit full or diff (make postgresql-backup-now) still runs, and so does an older one's kind.
        recent = [{**INFO[0], "backup": INFO[0]["backup"][:2]}]  # the diff stopped at 1765087000
        fake = FakeCommands(info=recent)
        with redirect_stdout(io.StringIO()) as out:
            assert run_module.backup("auto", locked, runner=fake, opener=primary, today=monday, now=1765087000 + 3600) == 0
        assert "a diff backup finished 1.0 h ago" in out.getvalue() and not any("INSERT" in c[-1] or c[-1] == "backup" for c in fake.calls)
        fake = FakeCommands(info=recent)
        with redirect_stdout(io.StringIO()):
            run_module.backup("auto", locked, runner=fake, opener=primary, today=monday, now=1765087000 + 13 * 3600)
        assert any(c[-1] == "backup" for c in fake.calls), "older than twelve hours: the backup runs"
        fake = FakeCommands(info=recent)
        with redirect_stdout(io.StringIO()):
            run_module.backup("diff", locked, runner=fake, opener=primary, today=monday, now=1765087000 + 3600)
        assert any(c[-1] == "backup" for c in fake.calls), "an explicit run is never skipped"

    # Without archiving there is no backup: a failure before anything is written.
    fake = FakeCommands(archive_mode="off")
    try:
        run_module.backup("auto", config, runner=fake, opener=primary, today=monday)
        raise AssertionError("archive_mode off must fail")
    except run_module.Failure as error:
        assert "archive_mode is not on" in str(error)
    assert not [c for c in fake.calls if c[0] == "pgbackrest" or "INSERT" in c[-1]]

    # A full quota: a manual expire, on the primary only, keeping one or two full backups; nothing elsewhere.
    fake = FakeCommands()
    with redirect_stdout(io.StringIO()) as out:
        assert run_module.expire("1", config, runner=fake, opener=primary) == 0
    assert fake.calls == [["pgbackrest", "--stanza=doku-pg", "--repo1-retention-full=1", "expire"]] and "1 full backup(s) kept" in out.getvalue()
    fake = FakeCommands()
    with redirect_stdout(io.StringIO()):
        assert run_module.expire("2", config, runner=fake, opener=standby) == 0
    assert not fake.calls
    for keep in ("0", "3", "all"):
        try:
            run_module.expire(keep, config, runner=FakeCommands(), opener=primary)
            raise AssertionError(keep)
        except run_module.Failure as error:
            assert "1 or 2" in str(error)

    # Patroni's API silent (2026-12-07 review: the timer's catch-up at boot runs before the API listens; a standby
    # with Patroni stopped): asked every 10 s for PATRONI_WAIT_SECONDS, then undecided, never a guess and never a
    # failed backup. An answer within the wait decides as usual.
    def silent(url, timeout):
        raise run_module.urllib.error.URLError("refused")
    assert run_module.settings({})["patroni_wait"] == 180 and run_module.settings({"PATRONI_WAIT_SECONDS": "5"})["patroni_wait"] == 5
    for kind in ("auto", "full"):
        clock, naps, fake = iter(range(0, 10000, 10)), [], FakeCommands()
        try:
            run_module.backup(kind, config, runner=fake, opener=silent, sleep=naps.append, clock=lambda: next(clock))
            raise AssertionError("no answer decides nothing")
        except run_module.Undecided as error:
            assert "did not answer for 180 s" in str(error) and not isinstance(error, run_module.Failure)
        assert not fake.calls and 8 <= len(naps) <= 18 and max(naps) <= 10, len(naps)

    def late(answer, after):
        calls = []

        def opener(url, timeout):
            calls.append(url)
            if len(calls) <= after:
                raise run_module.urllib.error.URLError("refused")
            return answer(url, timeout)
        return opener
    clock = iter(range(0, 10000, 10))
    with redirect_stdout(io.StringIO()) as out:
        assert run_module.backup("auto", config, runner=FakeCommands(), opener=late(standby, 3), sleep=lambda _: None,
                                 clock=lambda: next(clock)) == 0
    assert "not the primary" in out.getvalue()
    clock, fake = iter(range(0, 10000, 10)), FakeCommands()
    with redirect_stdout(io.StringIO()):
        assert run_module.backup("auto", config, runner=fake,
                                 opener=late(primary, 3), today=monday, sleep=lambda _: None, clock=lambda: next(clock)) == 0
    assert any(c[-1] == "backup" for c in fake.calls), "the primary, once its API answers, backs up"
    clock = iter(range(0, 10000, 10))
    try:
        run_module.expire("1", config, runner=FakeCommands(), opener=silent, sleep=lambda _: None, clock=lambda: next(clock))
        raise AssertionError("an expire that cannot tell does nothing")
    except run_module.Undecided:
        pass

    # main(): a failed backup prints the line the log alert matches, and still writes the metrics.
    with tempfile.TemporaryDirectory() as directory:
        saved = (run_module.settings, run_module.backup, run_module.run, run_module.expire)
        run_module.settings = lambda env=os.environ: {**config, "metrics_directory": directory}
        run_module.run = FakeCommands(info=INFO)
        try:
            for raised in (run_module.Failure("pgbackrest backup --type=diff exited 39: ERROR"), KeyError("boom")):
                def failing(*_args, raised=raised, **_kwargs):
                    raise raised
                run_module.backup = failing
                with redirect_stdout(io.StringIO()) as out:
                    assert run_module.main(["backup", "auto"]) == 1
                line = out.getvalue().splitlines()[0]
                assert line.startswith("pgbackrest-run: backup FAILED: "), line
                assert re.search(log_alert_pattern()[0], line), line
            prom = (Path(directory) / "pgbackrest.prom").read_text()
            assert "pgbackrest_info_success 1" in prom
            assert oct((Path(directory) / "pgbackrest.prom").stat().st_mode & 0o777) == "0o644"
            assert not list(Path(directory).glob(".pgbackrest-*")), "written atomically, no temporary file left"
            with redirect_stdout(io.StringIO()):
                assert run_module.main(["nonsense"]) == 2
            # Undecided: its own line and exit 75, which the backup alert does not match (log_alert_pattern).
            def undecided(*_args, **_kwargs):
                raise run_module.Undecided("Patroni's API at http://192.168.0.61:8008 did not answer for 180 s")
            run_module.backup = undecided
            with redirect_stdout(io.StringIO()) as out:
                assert run_module.main(["backup", "auto"]) == 75
            line = out.getvalue().splitlines()[0]
            assert line.startswith("pgbackrest-run: backup NOT DECIDED: ") and "FAILED" not in out.getvalue(), line
            pattern, exclusion = log_alert_pattern()
            assert not re.search(pattern, line)
            assert re.search(exclusion, "pgbackrest-backup@auto.service: Main process exited, code=exited, status=75/TEMPFAIL")
            # The manual expire's path through main: undecided is 75 with its own line, a failure 1.
            def expire_failing(*_args, **_kwargs):
                raise run_module.Failure("pgbackrest expire exited 56")
            run_module.expire = undecided
            with redirect_stdout(io.StringIO()) as out:
                assert run_module.main(["expire", "1"]) == 75
            assert out.getvalue().startswith("pgbackrest-run: expire NOT DECIDED: Patroni's API"), out.getvalue()
            run_module.expire = expire_failing
            with redirect_stdout(io.StringIO()) as out:
                assert run_module.main(["expire", "1"]) == 1
            assert out.getvalue().startswith("pgbackrest-run: expire FAILED: "), out.getvalue()
            # #793: a backup that succeeded and a metrics run that breaks afterwards: exit 0, the backup's code, and a
            # line of its own that the backup alert does not match.
            saved_metrics = run_module.metrics
            run_module.backup = lambda *_args, **_kwargs: 0
            run_module.metrics = lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError("synthetic: metrics directory"))
            try:
                with redirect_stdout(io.StringIO()) as out:
                    assert run_module.main(["backup", "auto"]) == 0, "a successful backup is not failed by its metrics"
            finally:
                run_module.metrics = saved_metrics
            (line,) = out.getvalue().splitlines()
            assert line == "pgbackrest-run: metrics FAILED after the backup: PermissionError: synthetic: metrics directory", line
            assert not re.search(pattern, line), "not a failed backup for the log alert"
        finally:
            run_module.settings, run_module.backup, run_module.run, run_module.expire = saved

    # Metrics: the newest good backup of each type; a backup with errors does not count.
    archiver = run_module.read_archiver(FakeCommands())
    assert archiver == {"archived": 1765000000, "failed": 1764990000, "failed_count": 3, "last_wal": "000000010000000A000000F0",
                        "segment_size": 16777216, "data_directory": "/nonexistent-data"}, archiver
    text = run_module.render_metrics(INFO, {**archiver, "ready_bytes": 0, "queue_max": 4 * 1024 ** 3}, 1765090000,
                                       {"detected": 1765080000, "dropped": 3}, 1, {"timelines": {"00000001": 0}})
    assert 'pgbackrest_archive_missing_segments{timeline="00000001"} 0' in text and "pgbackrest_archive_listing_success 1" in text
    assert "pgbackrest_wal_archiving_expected 1" in text
    assert "pgbackrest_archive_repository_behind_segments 0" in text and "pgbackrest_archive_gap_timestamp_seconds 1765080000" in text
    assert 'pgbackrest_backup_last_completed_timestamp_seconds{stanza="doku-pg",type="diff"} 1765087000' in text
    assert 'pgbackrest_backup_last_completed_timestamp_seconds{stanza="doku-pg",type="full"} 1765000600' in text
    assert 'pgbackrest_backup_error_count{stanza="doku-pg"} 1' in text
    assert 'pgbackrest_backup_count{stanza="doku-pg"} 2' in text and 'pgbackrest_stanza_status_code{stanza="doku-pg"} 0' in text
    assert "pgbackrest_archive_last_archived_timestamp_seconds 1765000000" in text and "pgbackrest_archive_failed_count 3" in text
    # A standby reports the repository but no archiver; an unreadable repository is info_success 0. Every member says
    # whether archiving is configured (ARCHIVING_EXPECTED, from postgresql_wal_archive).
    standby_text = run_module.render_metrics(None, None, 1765090000, expected=1)
    assert "pgbackrest_info_success 0" in standby_text and "pgbackrest_archive_" not in standby_text
    assert "pgbackrest_wal_archiving_expected 1" in standby_text
    assert run_module.settings({})["archiving_expected"] == 0 and run_module.settings({"ARCHIVING_EXPECTED": "1"})["archiving_expected"] == 1
    prerender(ROLE, [("pgbackrest-run.default.j2", {"postgresql_wal_archive": switch}, "pg-02") for switch in ("pgbackrest", "retiring", "off")])
    for switch, value in (("pgbackrest", "1"), ("retiring", "0"), ("off", "0")):
        default_file = render(ROLE, "pgbackrest-run.default.j2", {"postgresql_wal_archive": switch})
        assert f"\nARCHIVING_EXPECTED={value}\n" in default_file + "\n", (switch, default_file)
    assert run_module.read_archiver(FakeCommands(recovery="t")) is None
    test_dropped_wal(archiver)
    test_garage_outage()
    test_missing_segments()
    test_demoted_member()
    # No archiver series unless archiving is in effect: switch set but not yet restarted (mode off), "retiring"
    # (/bin/true, mode still on until the restart), a rollback to "off" (mode off, or on with an empty command).
    for mode, command in (("off", "pgbackrest --stanza=doku-pg archive-push %p"), ("on", "/bin/true"), ("off", "(disabled)"),
                          ("on", "")):
        fake = FakeCommands(archive_mode=mode)
        fake.archive_command = command
        assert run_module.read_archiver(fake) is None, (mode, command)
        assert "pgbackrest_archive_" not in run_module.render_metrics(INFO, run_module.read_archiver(fake), 1765090000)
    for line in text.splitlines():
        assert line.startswith("#") or re.fullmatch(r'[a-z_]+(\{[a-z_]+="[^"]*"(,[a-z_]+="[^"]*")*\})? -?\d+', line), line
    return text


def listed(timeline, number, partial=False):
    """A WAL segment as `pgbackrest repo-ls --recurse` lists it below archive/<stanza>/<archive id>."""
    segment = f"{timeline:08X}{number >> 8:08X}{number & 0xFF:08X}"
    return f"{segment[:16]}/{segment}{'.partial' if partial else ''}-{'a' * 40}.zst"


def test_missing_segments():
    """#722: the missing-segment figure from the repository's own listing, per timeline, read only. The shape of the
    investigation's listing (timelines 22, 23, 24, a .partial at each switch, a history file and a backup label)."""
    size = 16 * 1024 ** 2
    names = [listed(0x16, n) for n in range(0xA00, 0xA53)] + [listed(0x16, 0xA53, True)]
    names += [listed(0x17, n) for n in range(0xA53, 0xC3C)] + [listed(0x17, 0xC3C, True)]
    names += [listed(0x18, n) for n in range(0xC3C, 0xD85)]
    names += ["0000001600000000", "00000018.history", "000000160000000A/000000160000000A00000010.00000028.backup"]
    start = "000000160000000A00000010"
    assert run_module.missing_segments(names, start, size) == {"00000016": 0, "00000017": 0, "00000018": 0}
    cases = (
        (listed(0x17, 0xB00), {"00000017": 1}, "a hole inside a timeline"),
        (listed(0x18, 0xC3C), {"00000018": 1}, "a new timeline's first segment, after the old one's .partial"),
        (listed(0x16, 0xA52), {"00000016": 1}, "the old timeline's last segment before its .partial"),
        (listed(0x16, 0xA10), {"00000016": 1}, "the oldest backup's start segment"),
    )
    for gone, expected, why in cases:
        result = run_module.missing_segments([n for n in names if n != gone], start, size)
        assert result == {"00000016": 0, "00000017": 0, "00000018": 0, **expected}, (why, result)
    # Before the oldest backup's start, and on an earlier timeline: expire's business, not counted.
    assert run_module.missing_segments([n for n in names if n not in (listed(0x16, 0xA05),)] + [listed(0x15, 0x900)],
                                       start, size)["00000016"] == 0
    # A branch from an older point (a restore to a past time on timeline 25) starts below timeline 24's end: no hole.
    branch = names + [listed(0x19, n) for n in range(0xB00, 0xB10)]
    assert run_module.missing_segments(branch, start, size)["00000019"] == 0
    assert run_module.missing_segments([], start, size) == {"00000016": 1}
    # Across log ids (0x...FF to the next log's 00): consecutive, as segment_number counts them.
    across = [listed(0x16, n) for n in range(0xA10, 0xB05)]
    assert run_module.missing_segments(across, start, size) == {"00000016": 0}

    # The metrics run: the current archive id and the oldest good backup's start from info, one read-only listing on
    # the primary, nothing on a standby or without a backup that says where it started.
    info = [{**INFO[0], "archive": [{"id": "17-1", "database": {"id": 1}, "max": "000000010000000100000001"},
                                    {"id": "18-2", "database": {"id": 2}, "max": "000000180000000D00000084"}],
             "backup": [{**INFO[0]["backup"][0], "database": {"id": 2},
                         "archive": {"start": start, "stop": "000000160000000A00000011"}},
                        {**INFO[0]["backup"][1], "database": {"id": 2},
                         "archive": {"start": "000000180000000D00000000", "stop": "000000180000000D00000001"}},
                        {**INFO[0]["backup"][2], "database": {"id": 2}, "timestamp": {"start": 1, "stop": 2},
                         "archive": {"start": "000000140000000100000000", "stop": "000000140000000100000001"}},
                        {**INFO[0]["backup"][0], "label": "old", "database": {"id": 1}, "timestamp": {"start": 0, "stop": 1},
                         "archive": {"start": "000000010000000100000000", "stop": "000000010000000100000001"}}]}]
    assert run_module.oldest_backup_start(info) == ("18-2", start), "the errored backup and the old database's are left out"
    assert run_module.oldest_backup_start(INFO) is None, "no backup records its start"
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        for path in (base / "metrics", base / "log"):
            path.mkdir()
        config = {**run_module.settings({"LOG_DIRECTORY": str(base / "log")}), "metrics_directory": str(base / "metrics")}

        def run(fake):
            with redirect_stdout(io.StringIO()) as out:
                code = run_module.metrics(config, runner=fake, now=1766300000)
            return code, (base / "metrics" / "pgbackrest.prom").read_text(), out.getvalue()

        fake = FakeCommands(info=info)
        fake.listing = [n for n in names if n != listed(0x17, 0xB00)]
        code, prom, _ = run(fake)
        listings = [c for c in fake.calls if "repo-ls" in c]
        assert listings == [["pgbackrest", "--recurse", "--output=text", "repo-ls", "archive/doku-pg/18-2"]], listings
        assert code == 0 and "pgbackrest_archive_listing_success 1" in prom
        assert 'pgbackrest_archive_missing_segments{timeline="00000017"} 1' in prom
        assert 'pgbackrest_archive_missing_segments{timeline="00000016"} 0' in prom
        assert 'pgbackrest_archive_missing_segments{timeline="00000018"} 0' in prom
        # Read only: info and repo-ls, never expire, backup, archive-push or any repository writer.
        commands = {next(a for a in c[1:] if not a.startswith("-")) for c in fake.calls if c[0] == "pgbackrest"}
        assert commands == {"info", "repo-ls"}, commands
        # A failed listing: its own series at 0 (PostgreSQLWALArchiveUnlisted), no figure, the run still succeeds.
        fake = FakeCommands(info=info)
        code, prom, out = run(fake)
        assert code == 0 and "pgbackrest_archive_listing_success 0" in prom and "missing_segments{" not in prom
        assert "WAL archive could not be listed (exit 1)" in out
        # A standby lists nothing, and neither does a primary whose repository holds no backup with a start.
        for fake in (FakeCommands(info=info, recovery="t"), FakeCommands(info=INFO)):
            fake.listing = names
            code, prom, _ = run(fake)
            assert not [c for c in fake.calls if "repo-ls" in c] and "listing_success" not in prom
    # The waiting segments: .ready files, in segments.
    text = run_module.render_metrics(INFO, {"archived": 1, "failed": 0, "failed_count": 0, "last_wal": "", "segment_size": size,
                                            "data_directory": "/x", "ready_bytes": 5 * size, "queue_max": 4 * 1024 ** 3}, 1766300000)
    assert "pgbackrest_archive_ready_segments 5" in text


class BrokenPsql(FakeCommands):
    """PostgreSQL does not answer psql (the metrics run cannot tell the member's role)."""

    def __call__(self, argv, check=True):
        if argv[0] == "psql":
            self.calls.append(argv)
            raise run_module.Failure("psql: connection refused")
        return super().__call__(argv, check)


def test_demoted_member():
    """archiver.json belongs to the member's time as primary: a standby removes it, so that a promotion days later is
    not compared against it (a false gap, PostgreSQLWALDropped, when info is unreadable and a push failed since). A
    run that cannot read PostgreSQL at all keeps it."""
    with tempfile.TemporaryDirectory() as directory:
        config = {**run_module.settings({"LOG_DIRECTORY": directory}), "metrics_directory": directory}
        state, prom = Path(directory) / "archiver.json", Path(directory) / "pgbackrest.prom"
        with redirect_stdout(io.StringIO()):
            run_module.metrics(config, runner=FakeCommands(info=INFO), now=1765100000)
            assert json.loads(state.read_text())["last_wal"] == "000000010000000A000000F0"
            run_module.metrics(config, runner=BrokenPsql(info=INFO), now=1765100600)
            assert state.exists(), "PostgreSQL not answering: still the primary's state"
            run_module.metrics(config, runner=FakeCommands(recovery="t", info=INFO), now=1765101200)
            assert not state.exists(), "a standby forgets it"
            run_module.metrics(config, runner=FakeCommands(recovery="t", info=INFO), now=1765101800)
            # Promoted again a week later: the repository unreadable, pushes failed meanwhile, the segment far ahead.
            again = FakeCommands(info=None)
            again.last_wal, again.failed_count = "000000020000000C00000010", 9
            run_module.metrics(config, runner=again, now=1765700000)
        assert "pgbackrest_archive_gap_timestamp_seconds" not in prom.read_text() and not (Path(directory) / "wal-gap.json").exists()
        assert json.loads(state.read_text())["last_wal"] == "000000020000000C00000010", "the new primary's state from now on"


def test_dropped_wal(archiver):
    """pgBackRest past archive-push-queue-max reports WAL as archived and drops it: the repository's newest segment lags
    behind PostgreSQL's last archived one. The record of the gap outlives the catch-up until a later backup completes."""
    number = run_module.segment_number
    assert number("000000010000000A000000F0", 16777216) == 0xA * 256 + 0xF0
    assert number("000000020000000A000000F0", 16777216) == number("000000010000000A000000F0", 16777216), "timeline ignored"
    assert number("00000002.history", 16777216) is None and number("000000010000000A000000F0.00000028.backup", 16777216) is None
    assert run_module.segments_behind(INFO, archiver) == 0
    dropped = {**archiver, "last_wal": "000000010000000B00000010"}
    assert run_module.segments_behind(INFO, dropped) == 0x20, "0x0A F0 to 0x0B 10: 32 segments"
    # The repository ahead (look-ahead of the asynchronous push) is no gap; unknown sides give no series.
    assert run_module.segments_behind(INFO, {**archiver, "last_wal": "000000010000000A000000E0"}) == 0
    assert run_module.segments_behind(None, archiver) is None
    assert run_module.segments_behind(INFO, {**archiver, "last_wal": ""}) is None
    # After a major upgrade the current database's archive (the highest id) counts, not the old one.
    upgraded = [{**INFO[0], "archive": INFO[0]["archive"] + [
        {"id": "19-2", "database": {"id": 2}, "min": "000000010000000100000001", "max": "000000010000000100000002"}]}]
    assert run_module.repository_newest_segment(upgraded) == "000000010000000100000002"

    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "wal-gap.json")
        assert run_module.update_gap(path, INFO, archiver, 1765100000) is None and not os.path.exists(path)
        gap = run_module.update_gap(path, INFO, dropped, 1765100000)
        assert gap["detected"] == 1765100000 and gap["segment"] == "000000010000000B00000010"
        # The queue drained, the repository caught up: the gap is still there; no backup started after it.
        assert run_module.update_gap(path, INFO, archiver, 1765110000)["detected"] == 1765100000
        assert run_module.update_gap(path, None, None, 1765110000)["detected"] == 1765100000, "unreadable: kept"
        later = [{**INFO[0], "backup": INFO[0]["backup"] + [
            {"label": "F", "type": "full", "timestamp": {"start": 1765100500, "stop": 1765101000}, "info": {}}]}]
        assert run_module.update_gap(path, later, archiver, 1765120000) is None and not os.path.exists(path)
        # The metrics run: the archiver read before info, the gap rendered.
        fake = FakeCommands(info=INFO)
        fake.last_wal = "000000010000000B00000010"
        with redirect_stdout(io.StringIO()):
            assert run_module.metrics({**run_module.settings({"LOG_DIRECTORY": directory}), "metrics_directory": directory}, runner=fake, now=1765130000) == 0
        order = [c[-1] for c in fake.calls]
        assert order.index("info") > max(i for i, c in enumerate(order) if "pg_stat_archiver" in c)
        prom = (Path(directory) / "pgbackrest.prom").read_text()
        assert "pgbackrest_archive_repository_behind_segments 32" in prom
        assert "pgbackrest_archive_gap_timestamp_seconds 1765130000" in prom
        # A second metrics run while one holds the lock: nothing read, nothing written, no output, exit 0.
        config = {**run_module.settings({"LOG_DIRECTORY": directory}), "metrics_directory": directory}
        before = (Path(directory) / "pgbackrest.prom").stat().st_mtime_ns
        with open(Path(directory) / ".metrics.lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            quiet, busy = io.StringIO(), FakeCommands(info=INFO)
            with redirect_stdout(quiet):
                assert run_module.metrics(config, runner=busy, now=1765130100) == 0
            assert busy.calls == [] and quiet.getvalue() == ""
            assert (Path(directory) / "pgbackrest.prom").stat().st_mtime_ns == before
        with redirect_stdout(io.StringIO()):
            assert run_module.metrics(config, runner=FakeCommands(info=INFO), now=1765130200) == 0, "free again"

    # #793: the log positions are saved after the gap file. A failed gap write leaves the drop lines to the next run,
    # which records them; saved first, the next run would start past them and the drop would go unreported.
    with tempfile.TemporaryDirectory() as directory:
        config = {**run_module.settings({"LOG_DIRECTORY": directory}), "metrics_directory": directory}
        log = Path(directory) / "doku-pg-archive-push-async.log"
        log.write_text("2026-12-05 09:50:00.000 P00   INFO: pushed WAL file '000000010000000A000000F0' to the archive\n")
        with redirect_stdout(io.StringIO()):  # first sight: read from its end
            assert run_module.metrics(config, runner=FakeCommands(info=INFO), now=1765129400) == 0
        positions = (Path(directory) / "archive-push-log.json").read_text()
        with open(log, "a") as handle:
            handle.write("2026-12-05 10:00:00.000 P00   WARN: dropped WAL file '000000010000000A000000F1' because archive queue exceeded 4GB\n")
        write = run_module.write_json

        def refused(path, value):
            if path.endswith("wal-gap.json"):
                raise OSError("synthetic: disk full")
            return write(path, value)
        run_module.write_json = refused
        try:
            with redirect_stdout(io.StringIO()):
                run_module.metrics(config, runner=FakeCommands(info=INFO), now=1765130000)
            raise AssertionError("the failed gap write is not hidden")
        except OSError:
            pass
        finally:
            run_module.write_json = write
        assert (Path(directory) / "archive-push-log.json").read_text() == positions, "positions not saved before the gap"
        with redirect_stdout(io.StringIO()):
            assert run_module.metrics(config, runner=FakeCommands(info=INFO), now=1765130600) == 0
        gap = json.loads((Path(directory) / "wal-gap.json").read_text())
        assert gap["dropped"] == 1 and gap["last_segment"] == "000000010000000A000000F1" and "dropped" in gap["reasons"], gap
        assert (Path(directory) / "archive-push-log.json").read_text() != positions, "saved once the gap is written"


def test_garage_outage():
    """The main drop case, end to end through the metrics run: Garage unreachable, pushes fail and so does info, the
    ready queue grows (warned at 75 %), pgBackRest drops it (its warning in both archive-push logs), Garage comes back
    and the repository catches up within seconds. The gap stays reported until a backup that started after the drop."""
    segment = 16777216
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        metrics_dir, logs, data = base / "metrics", base / "log", base / "data"
        for path in (metrics_dir, logs, data / "pg_wal" / "archive_status"):
            path.mkdir(parents=True)
        config = {**run_module.settings({"LOG_DIRECTORY": str(logs), "ARCHIVE_PUSH_QUEUE_MAX": "4GiB"}),
                  "metrics_directory": str(metrics_dir)}
        assert config["queue_max"] == 4 * 1024 ** 3 and run_module.size_bytes("512MB") == 512 * 1024 ** 2
        async_log, sync_log = logs / "doku-pg-archive-push-async.log", logs / "doku-pg-archive-push.log"
        old_drop = "2026-12-01 03:00:00.001 P00   WARN: dropped WAL file '000000010000000A00000001' because archive queue exceeded 4GB\n"
        async_log.write_text(old_drop)  # before the metrics existed: not counted
        # pgBackRest starts each process's section of a log file with this banner (src/common/log.c LOG_BANNER).
        banner = "-------------------PROCESS START-------------------\n"
        sync_log.write_text(banner + "2026-12-05 04:00:00.000 P00   INFO: pushed WAL file '000000010000000A000000F0' to the archive asynchronously\n")
        fake = FakeCommands(info=INFO)
        fake.data_directory = str(data)

        def run(now):
            with redirect_stdout(io.StringIO()) as out:
                code = run_module.metrics(config, runner=fake, now=now)
            return code, (metrics_dir / "pgbackrest.prom").read_text(), out.getvalue()

        def ready(count):
            status = data / "pg_wal" / "archive_status"
            for item in status.iterdir():
                item.unlink()
            for index in range(count):
                (status / f"000000010000000B{index:08X}.ready").touch()
                (status / f"000000010000000A{index:08X}.done").touch()

        def drops(log, first, count):
            with open(log, "a") as handle:
                for index in range(first, first + count):
                    handle.write(f"2026-12-05 10:{index % 60:02d}:00.000 P00   WARN: dropped WAL file "
                                 f"'000000010000000B{index:08X}' because archive queue exceeded 4GB\n")

        # 1. Healthy: nothing in the queue, no gap.
        code, prom, _ = run(1765100000)
        assert code == 0 and "pgbackrest_archive_ready_bytes 0" in prom and "gap" not in prom
        assert f"pgbackrest_archive_push_queue_max_bytes {4 * 1024 ** 3}" in prom
        # 2. Garage unreachable: pushes fail (failed_count grows), info fails, the queue grows to 200 segments (78 %).
        fake.info, fake.failed_count = None, 40
        ready(200)
        code, prom, out = run(1765103600)
        assert code == 1 and "pgbackrest info FAILED" in out
        assert f"pgbackrest_archive_ready_bytes {200 * segment}" in prom and "gap" not in prom
        # 3. Past 4 GiB: pgBackRest drops the queue, reports it archived (last_archived_wal jumps), logs the warning in
        #    both logs (the same segments: counted once), info still fails.
        drops(async_log, 0, 257)
        drops(sync_log, 0, 257)
        ready(0)
        fake.last_wal, fake.failed_count = "000000010000000B00000100", 55  # pushes failed until the drop
        code, prom, out = run(1765107200)
        gap = json.loads((metrics_dir / "wal-gap.json").read_text())
        assert gap["detected"] == 1765107200 and gap["dropped"] == 257 and gap["reasons"] == ["advanced-unreadable", "dropped"]
        assert "pgbackrest_archive_gap_timestamp_seconds 1765107200" in prom and "pgbackrest_archive_dropped_segments 257" in prom
        assert "dropped 257 WAL segment(s), 000000010000000B00000000 to 000000010000000B00000100" in out
        # 4. Garage back: the repository caught up within seconds (not behind), no new drop line, the async log
        #    rotated meanwhile: the gap is still reported; the old lines are not counted again.
        fake.info = [{**INFO[0], "archive": [{**INFO[0]["archive"][0], "max": "000000010000000B00000101"}]}]
        fake.last_wal = "000000010000000B00000101"
        async_log.rename(logs / "doku-pg-archive-push-async.log.1")
        async_log.write_text("2026-12-05 11:00:00.000 P00   INFO: archive-push command end: completed successfully\n")
        code, prom, _ = run(1765110800)
        assert code == 0 and "pgbackrest_archive_repository_behind_segments 0" in prom
        assert "pgbackrest_archive_gap_timestamp_seconds 1765107200" in prom and "pgbackrest_archive_dropped_segments 257" in prom
        # A drop written to the rotated file after the last run is still read, once.
        drops(logs / "doku-pg-archive-push-async.log.1", 300, 1)
        async_log.rename(logs / "doku-pg-archive-push-async.log.2")  # rotated again: an unknown inode, from the start
        (logs / "doku-pg-archive-push-async.log.1").rename(logs / "doku-pg-archive-push-async.log.3")
        async_log.write_text("")
        code, prom, _ = run(1765112000)
        assert "pgbackrest_archive_dropped_segments 257" in prom, "a log rotated twice loses its tail: documented"
        # copytruncate, as pgbackrest's logrotate file does: what was written since the last run is in .1, the log
        # truncated in place (same inode) and written again, here past the old offset before the next run, starting
        # with the same banner line as the old one: same inode, same first line, larger than the offset.
        assert sync_log.read_text().startswith(banner)
        offset = sync_log.stat().st_size  # where the last run stopped
        drops(sync_log, 400, 2)  # unread yet
        (logs / "doku-pg-archive-push.log.1").write_bytes(sync_log.read_bytes())
        inode = sync_log.stat().st_ino
        with open(sync_log, "r+") as handle:
            handle.truncate(0)
        with open(sync_log, "a") as handle:
            handle.write(banner)
            i = 0
            while handle.tell() <= offset + 200:
                handle.write(f"2026-12-05 12:{i // 60 % 60:02d}:{i % 60:02d}.{i // 3600:03d} P00   INFO: archive-push command begin 2.60.1\n")
                i += 1
        assert sync_log.stat().st_ino == inode and sync_log.stat().st_size > offset
        drops(sync_log, 402, 1)
        code, prom, _ = run(1765113000)
        assert "pgbackrest_archive_dropped_segments 260" in prom, "400, 401 from .1 and 402 from the log, once each"
        code, prom, _ = run(1765113100)
        assert "pgbackrest_archive_dropped_segments 260" in prom, "nothing counted twice"
        # The same segments named by the other log a run later (a run boundary between the two), and by an overlapping
        # run: not counted again. The gap keeps first, last and the count, not the names.
        drops(async_log, 401, 2)
        code, prom, _ = run(1765113150)
        assert "pgbackrest_archive_dropped_segments 260" in prom
        gap = json.loads((metrics_dir / "wal-gap.json").read_text())
        assert (gap["first_segment"], gap["last_segment"]) == ("000000010000000B00000000", "000000010000000B00000192"), gap
        # A log missing for a while keeps its position; the new one is read from its start.
        sync_log.unlink()
        code, prom, _ = run(1765113200)
        drops(sync_log, 403, 1)
        code, prom, _ = run(1765113300)
        assert "pgbackrest_archive_dropped_segments 261" in prom
        gap = json.loads((metrics_dir / "wal-gap.json").read_text())
        assert gap["detected"] == 1765107200 and gap["last"] == 1765113300
        # 5. The backup taken before the last drop does not clear it; one that started after it does.
        fake.info = [{**fake.info[0], "backup": INFO[0]["backup"] + [
            {"label": "F1", "type": "full", "timestamp": {"start": 1765113200, "stop": 1765113500}, "info": {}}]}]
        code, prom, _ = run(1765114000)
        assert "pgbackrest_archive_gap_timestamp_seconds" in prom
        fake.info[0]["backup"].append({"label": "F2", "type": "full", "timestamp": {"start": 1765113400, "stop": 1765114100}, "info": {}})
        code, prom, _ = run(1765115000)
        assert "gap" not in prom and not (metrics_dir / "wal-gap.json").exists()

        # (b) alone: the archived segment advanced while info could not read the repository, no log line (a log
        # unreadable or elsewhere). Without a failed push since the last run it is pushes that worked while info alone
        # did not (Garage restarting, an edge reload, PBS loading the disk): nothing recorded.
        fake.info = None
        code, prom, _ = run(1765116000)
        assert "gap" not in prom
        fake.last_wal = "000000010000000B00000110"
        code, prom, _ = run(1765117000)
        assert "gap" not in prom and not (metrics_dir / "wal-gap.json").exists(), "an advance without failures is no drop"
        # With failures since the last run (failed_count grew): a gap.
        fake.last_wal, fake.failed_count = "000000010000000B00000120", 60
        code, prom, _ = run(1765118000)
        assert json.loads((metrics_dir / "wal-gap.json").read_text())["reasons"] == ["advanced-unreadable"]
        state = json.loads((metrics_dir / "archiver.json").read_text())
        assert state == {"last_wal": "000000010000000B00000120", "failed_count": 60, "failed": 1764990000}, state
    # The rule alone: after a statistics reset failed_count is lower, a newer last_failed_time still counts; an old
    # state file without the counts records nothing.
    gap_path = os.path.join(tempfile.mkdtemp(prefix="gap-"), "wal-gap.json")
    now_archiver = {"last_wal": "000000010000000B00000020", "segment_size": segment, "failed_count": 0, "failed": 1765200000}
    before = {"last_wal": "000000010000000B00000010", "failed_count": 70, "failed": 1765100000}
    assert run_module.update_gap(gap_path, None, now_archiver, 1765200100, previous=before)["reasons"] == ["advanced-unreadable"]
    os.remove(gap_path)
    assert run_module.update_gap(gap_path, None, now_archiver, 1765200100, previous={**before, "failed": 1765200000}) is None
    assert run_module.update_gap(gap_path, None, now_archiver, 1765200100, previous={"last_wal": before["last_wal"]}) is None

    # Never from the middle of a line: a first look ends at the last complete line; the rest is read once complete.
    with tempfile.TemporaryDirectory() as directory:
        log = Path(directory) / "doku-pg-archive-push.log"
        log.write_text("2026-12-05 10:00:00.000 P00   INFO: begin\n2026-12-05 10:00:01.000 P00   WARN: dropped WAL fi")
        positions = {}
        assert run_module.new_log_lines(str(log), positions) == [] and positions[log.name]["offset"] == 42
        with open(log, "a") as handle:
            handle.write("le '000000010000000C00000001' because archive queue exceeded 4GB\n")
        assert [run_module.DROP_LINE.search(line).group(1) for line in run_module.new_log_lines(str(log), positions)] == ["000000010000000C00000001"]
    # The package's logrotate mode, recorded in the guide and the reference.
    guide = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    assert "copytruncate" in guide and "handled)" not in guide
    # The warning text is the one pgBackRest 2.60.1 writes (push.c archivePushDropWarning, recorded in the reference).
    assert run_module.DROP_LINE.search(old_drop) and "because archive queue exceeded" in run_module.DROP_LINE.pattern
    reference = (ROOT / "docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md").read_text()
    assert "dropped WAL file '%s' because archive queue exceeded %s" in reference


def test_drill_expect():
    """The drill's backup and marker: by the annotation, in the same second as the start, on the first backup, and by
    the start time only for a backup without an annotation; with a target, the set and the marker before it."""
    config = run_module.settings({})
    start = 1765000000

    def repository(*backups):
        return [{"name": "doku-pg", "status": {"code": 0}, "backup": list(backups)}]

    def backup(label, start_time, stop, annotation=None, error=None, kind="full"):
        item = {"label": label, "type": kind, "timestamp": {"start": start_time, "stop": stop}, "info": {"size": 7}}
        if annotation is not None:
            item["annotation"] = annotation
        if error is not None:
            item["error"] = error
        return item

    # The previous day's marker, then today's written 0.2 s before pgBackRest's start (the same whole second).
    markers = [(41, start - 86400 + 0.5, "a" * 32), (42, start + 0.2, "b" * 32)]
    first = backup("F1", start, start + 600, {"marker": "42"})
    fake = FakeCommands(info=repository(first), markers=markers)
    expected = run_module.drill_expect(config, runner=fake)
    assert expected["marker"] == "42:" + "b" * 32 and expected["marker_source"] == "annotation", expected
    assert expected["label"] == "F1" and expected["database_bytes"] == 7
    # Read only on the cluster: pgbackrest info and queries in a read-only session.
    assert [c[0] for c in fake.calls] == ["pgbackrest", "psql"] and fake.calls[0][-1] == "info"
    assert fake.calls[1][-4:-1] == ["-c", "SET default_transaction_read_only = on", "-c"], fake.calls[1]

    # The first backup ever: its marker is the only row, found by its id.
    fake = FakeCommands(info=repository(first), markers=markers[1:])
    assert run_module.drill_expect(config, runner=fake)["marker"] == "42:" + "b" * 32

    # Without an annotation (a backup taken by hand): the newest row before the second after the start, which still
    # includes a row of the same second; a row taken a second later is not this backup's.
    plain = backup("F2", start, start + 600)
    fake = FakeCommands(info=repository(plain), markers=markers + [(43, start + 1.1, "c" * 32)])
    expected = run_module.drill_expect(config, runner=fake)
    assert expected["marker"] == "42:" + "b" * 32 and expected["marker_source"] == "start time", expected
    # No row at all: a clear refusal, never an index error.
    try:
        run_module.drill_expect(config, runner=FakeCommands(info=repository(plain), markers=[]))
        raise AssertionError("no marker must fail")
    except run_module.Failure as error:
        assert "no marker row for backup F2" in str(error)

    # A backup with errors is never the drill's; with a target, the newest good backup that ended before it.
    later = backup("F1_D2", start + 86400, start + 86500, {"marker": "44"}, kind="diff")
    broken = backup("F1_D3", start + 2 * 86400, start + 2 * 86400 + 100, {"marker": "45"}, error=True, kind="diff")
    rows = markers + [(44, start + 86400.3, "d" * 32), (45, start + 2 * 86400.3, "e" * 32), (46, start + 2 * 86400 + 3600, "f" * 32)]
    fake = FakeCommands(info=repository(first, later, broken), markers=rows)
    assert run_module.drill_expect(config, runner=fake)["label"] == "F1_D2"
    target = datetime.datetime.fromtimestamp(start + 2 * 86400 + 7200, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")
    expected = run_module.drill_expect(config, target, runner=fake)
    assert expected["label"] == "F1_D2" and expected["marker"] == "46:" + "f" * 32 and expected["target"] == target, expected
    early = datetime.datetime.fromtimestamp(start + 60, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")
    for bad in (early, "yesterday"):
        try:
            run_module.drill_expect(config, bad, runner=fake)
            raise AssertionError(bad)
        except run_module.Failure as error:
            assert "ended before" in str(error) or "is not a time like" in str(error), error

    # A target newer than what is archived: refused before anything is restored, with the time to wait for. The
    # coverage query runs in the read-only session too; nothing forces a WAL switch.
    late = start + 2 * 86400 + 7200
    fake.archived_at = late + 60
    try:
        run_module.drill_expect(config, target, runner=fake)
        raise AssertionError("an unarchived target must be refused")
    except run_module.Failure as error:
        wait = datetime.datetime.fromtimestamp(late + 900 + 120, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
        assert f"the segment holding the target is not archived yet: wait until {wait} UTC" in str(error), error
    fake.archived_at = late + 121
    assert run_module.drill_expect(config, target, runner=fake)["label"] == "F1_D2"
    coverage = [c for c in fake.calls if c[0] == "psql" and "archive_timeout" in c[-1]]
    assert coverage and all("SET default_transaction_read_only = on" in c for c in coverage)
    assert not any("pg_switch_wal" in " ".join(c) for c in fake.calls)
    # Dropped WAL (the repository behind the primary's archiver): no target past the gap is reachable.
    with_archive = [{**repository(first, later, broken)[0], "archive": [
        {"id": "18-1", "database": {"id": 1}, "min": "000000010000000A00000001", "max": "000000010000000A000000E0"}]}]
    fake = FakeCommands(info=with_archive, markers=rows)
    try:
        run_module.drill_expect(config, target, runner=fake)
        raise AssertionError("dropped WAL must be refused")
    except run_module.Failure as error:
        assert "dropped WAL" in str(error), error


def log_alert_pattern():
    rules = {r["alert"]: r for g in load_yaml("services/observability/log-alerts.yml")["groups"] for r in g["rules"]}
    expr = rules["PostgreSQLBackupFailed"]["expr"]
    assert '{job="journal"}' in expr and "count_over_time" in expr
    pattern, exclusion = re.search(r'\|~ "([^"]+)"\s*!~ "([^"]+)"', expr).groups()
    return pattern.replace("\\\\", "\\"), exclusion


def test_alerts(metrics_text):
    rules = {r["alert"]: r for g in load_yaml("services/observability/alerts.yml")["groups"] if g["name"] == "postgresql-backups" for r in g["rules"]}
    assert set(rules) == {"PostgreSQLBackupTooOld", "PostgreSQLBackupNeverCompleted", "PostgreSQLBackupRepositoryUnreadable",
                          "PostgreSQLWALArchiveFailing", "PostgreSQLWALArchiveStale", "PostgreSQLBackupUnobserved",
                          "PostgreSQLWALDropped", "PostgreSQLWALArchiveRetrying", "PostgreSQLBackupChecksumErrors",
                          "PostgreSQLWALArchiveQueueFilling", "PostgreSQLWALArchiveUnreported", "PostgreSQLFullBackupTooOld",
                          "PostgreSQLDifferentialBackupTooOld", "PostgreSQLWALArchiveWaiting", "PostgreSQLWALSegmentsMissing",
                          "PostgreSQLWALArchiveUnlisted"}, sorted(rules)
    # #722: per type (a weekly full, daily differentials), the thresholds the investigation set.
    assert rules["PostgreSQLFullBackupTooOld"]["expr"] == \
        'time() - max(pgbackrest_backup_last_completed_timestamp_seconds{type="full"}) > 691200', "8 days"
    assert rules["PostgreSQLDifferentialBackupTooOld"]["expr"] == \
        'time() - max(pgbackrest_backup_last_completed_timestamp_seconds{type="diff"}) > 172800', "2 days"
    assert load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_full_weekday"] == 7, "the 8 days assume a weekly full"
    assert rules["PostgreSQLWALArchiveStale"]["expr"].endswith("> 2700"), "45 minutes"
    assert rules["PostgreSQLBackupRepositoryUnreadable"]["for"] == "30m"
    waiting = rules["PostgreSQLWALArchiveWaiting"]
    assert waiting["expr"] == "max(pgbackrest_archive_ready_segments) >= 4" and waiting["for"] == "10m"
    missing = rules["PostgreSQLWALSegmentsMissing"]
    assert missing["expr"] == "max by (timeline) (pgbackrest_archive_missing_segments) > 0" and missing["labels"]["severity"] == "critical"
    assert rules["PostgreSQLWALArchiveUnlisted"]["expr"] == "max(pgbackrest_archive_listing_success) == 0"
    # Archiving configured and no member reporting the archiver (the primary's export broken, or promoted without
    # archiving in effect): the series every member writes, against the one only the primary writes.
    unreported = rules["PostgreSQLWALArchiveUnreported"]
    assert unreported["expr"] == ("max(pgbackrest_wal_archiving_expected) == 1 unless on() "
                                  "count(pgbackrest_archive_last_archived_timestamp_seconds)")
    assert unreported["for"] == "30m" and unreported["labels"]["severity"] == "critical", "longer than a switchover's metrics run"
    assert load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_metrics_interval"] == "10min"
    assert rules["PostgreSQLBackupChecksumErrors"]["labels"]["severity"] == "critical"
    # Unobserved only for a reporter that existed: seen in seven days and missing for an hour (no absent(): it would
    # fire from the moment the rules are deployed until the first metrics exist), or a file no longer rewritten.
    unobserved = rules["PostgreSQLBackupUnobserved"]["expr"]
    assert "absent(" not in unobserved, unobserved
    seen, gone = re.search(r"\(max\(last_over_time\((\w+)\[7d\]\)\) unless "
                           r"max\(last_over_time\((\w+)\[1h\]\)\)\)", unobserved).groups()
    assert seen == gone == "pgbackrest_metrics_timestamp_seconds"
    assert unobserved.endswith("or time() - max(pgbackrest_metrics_timestamp_seconds) > 3600")
    assert rules["PostgreSQLWALDropped"]["labels"]["severity"] == "critical"
    dropped = rules["PostgreSQLWALDropped"]["expr"]
    assert "pgbackrest_archive_repository_behind_segments" in dropped and "pgbackrest_archive_gap_timestamp_seconds" in dropped
    assert "increase(pgbackrest_archive_failed_count" in rules["PostgreSQLWALArchiveRetrying"]["expr"]
    produced = set(re.findall(r"^(pgbackrest_[a-z_]+)", metrics_text, re.M))
    for name, rule in rules.items():
        assert rule["for"] and rule["labels"]["severity"] in ("warning", "critical") and rule["annotations"]["summary"]
        used = set(re.findall(r"\bpgbackrest_[a-z_]+", rule["expr"]))
        assert used and used <= produced, f"{name}: {sorted(used - produced)} is never written"
        # Selected by name alone, as the other host alerts: the agent's unix exporter labels its series
        # job="integrations/unix" whatever the scrape's job_name says (read live on 2026-12-07: a job="node"
        # selector matched nothing, so no backup alert could fire).
        assert "job=" not in rule["expr"], f"{name}: no job selector on the textfile collector's series"
        # Every member reports; the rules take the newest over all of them, so a failover changes nothing.
        assert re.search(r"\bmax( by \([a-z_, ]+\) )?\(", rule["expr"]), name
    assert "> 129600" in rules["PostgreSQLBackupTooOld"]["expr"], "36 hours for a daily backup"
    assert rules["PostgreSQLWALArchiveFailing"]["labels"]["severity"] == "critical"
    pattern, exclusion = log_alert_pattern()

    def alerts(line):
        return bool(re.search(pattern, line)) and not re.search(exclusion, line)
    for line in ("pgbackrest-run: backup FAILED: archive_mode is not on",
                 "pgbackrest-backup@auto.service: Failed with result 'timeout'.",
                 "pgbackrest-backup@full.service: Main process exited, code=exited, status=1/FAILURE",
                 "pgbackrest-backup@full.service: Main process exited, code=exited, status=203/EXEC"):
        assert alerts(line), line
    for line in ("pgbackrest-run: backup succeeded (type full, marker 42, 300 s)", "pgbackrest-run: not the primary; the primary takes the backup",
                 "pgbackrest-metrics.service: Deactivated successfully.",
                 "pgbackrest-run: backup NOT STARTED: another backup run of this member held the lock for 1800 s",
                 "pgbackrest-backup@full.service: Main process exited, code=exited, status=75/TEMPFAIL",
                 "pgbackrest-backup@full.service: Failed with result 'exit-code'."):
        assert not alerts(line), line
    # The Make target shows the run's own lines whatever the start returned, and keeps its exit status: the members
    # playbook (test_member_targets) reads the journal after a start that may fail, then fails for it.
    tasks = [t["name"] for t in load_yaml("ansible/playbooks/postgresql-backup-members.yml")[0]["tasks"]]
    assert tasks.index("Start the backup on the primary and wait for it") < tasks.index("Read this run's lines (after the mark)") \
        < tasks.index("Stop when the backup did not succeed")

    # The textfile collector reads the role's directory on the PostgreSQL members only.
    groups = {"postgresql": {"vars": {"ansible_connection": "local"}, "hosts": {"pg-01": {"ansible_host": "192.168.0.61"}}},
              "storage": {"vars": {"ansible_connection": "local"}, "hosts": {"storage-01": {"ansible_host": "192.168.0.50"}}}}
    prerender(ALLOY, [("config.alloy.j2", None, "pg-01"), ("config.alloy.j2", None, "storage-01")], groups=groups)
    member = render(ALLOY, "config.alloy.j2", host="pg-01", groups=groups)
    other = render(ALLOY, "config.alloy.j2", host="storage-01", groups=groups)
    directory = load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_metrics_directory"]
    assert f'textfile {{\n    directory = "{directory}"\n  }}' in member and '"textfile"' in member
    # The block was read in the source of the Alloy version the agents run; a new version is read again first.
    version = load_yaml("ansible/roles/alloy_agent/defaults/main.yml")["alloy_agent_version"].split("-")[0]
    reference = (ROOT / "docs/reference/external/pgbackrest-2-60-s3-repository-on-garage-encryption-and-patro.md").read_text()
    assert f"Alloy **{version}**" in reference and f"Alloy v{version} source" in reference, version
    # The first rollout: one member, Alloy active and the series seen, then the other two.
    guide = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    step = guide[guide.index("# 6. Metrics and alerts"):guide.index("# 7. The switch")]
    assert step.index('--limit $first"') < step.index("systemctl is-active alloy") < step.index(
        'pgbackrest_metrics_timestamp_seconds{instance="<that member>"}') < step.index("--limit 'postgresql:!'$first")
    assert guide.index("\nfirst=pg-01   # or pg-02, pg-03") < guide.index("# 6. Metrics and alerts"), "the member that goes first, named once"
    assert "textfile" not in other


def test_drill():
    plays = load_yaml("ansible/playbooks/restore-drill-postgresql.yml")
    read, restore = plays
    assert read["hosts"] == "postgresql" and restore["hosts"] == "disposable"
    # On the cluster: reads only. One command, pgbackrest-run drill-expect (pgbackrest info and a read-only session,
    # test_drill_expect); nothing else is run there.
    commands = [t["ansible.builtin.command"]["argv"] for t in read["tasks"] if "ansible.builtin.command" in t]
    assert len(commands) == 1 and "'/usr/local/sbin/pgbackrest-run', 'drill-expect'" in commands[0], commands
    restore_argv = next(t for t in next(t for t in restore["tasks"] if "block" in t)["block"]
                        if t["name"] == "Restore the backup")["ansible.builtin.command"]["argv"]
    assert "'--set=' ~ drill_expected.label]" in restore_argv, "the drill's set, also with a time target"
    assert not any(k in t for t in read["tasks"] for k in ("ansible.builtin.copy", "ansible.builtin.template", "ansible.builtin.file", "ansible.builtin.apt"))
    # A member that is down does not stop the drill (2026-12-07: pg-01's node was down and the first member alone was
    # asked): every member is asked, an unreachable one is passed over, and the play does not end at it (Ansible ends
    # a play with any_errors_fatal at an unreachable host even when the task ignores it). What stops the drill is
    # asserted: one primary that answered, and at the start of the restore what it read.
    find = read["tasks"][0]
    assert find["ansible.builtin.include_tasks"] == "../roles/pgbackrest/tasks/primary.yml"
    ask = load_yaml("ansible/roles/pgbackrest/tasks/primary.yml")[0]
    assert "8008/cluster" in ask["ansible.builtin.uri"]["url"] and ask["ignore_unreachable"] is True and "run_once" not in ask
    assert ask["failed_when"] is False and ask["ansible.builtin.uri"]["timeout"] == 10, "Patroni stopped: passed over, not failed"
    assert "any_errors_fatal" not in read
    one_primary = next(t for t in read["tasks"] if "ansible.builtin.assert" in t)["ansible.builtin.assert"]["that"]
    assert one_primary == ["pgbackrest_leaders | length == 1", "pgbackrest_unsure | length == 0",
                           "pgbackrest_leaders[0] in groups['postgresql']",
                           "pgbackrest_leaders[0] in pgbackrest_answered"], one_primary
    names = [t["name"] for t in read["tasks"]]
    assert names.index(next(n for n in names if n.startswith("Require one primary"))) < names.index(
        "Read the backup to restore and the marker row the restored copy must hold")
    assert all(t["when"] == "inventory_hostname == drill_leader" for t in read["tasks"]
               if "ansible.builtin.command" in t or t["name"] == "Keep what the drill compares")
    answered = restore["pre_tasks"][0]["ansible.builtin.assert"]["that"]
    assert answered == ["groups['postgresql'] | map('extract', hostvars) | selectattr('drill_expected', 'defined') | list | length == 1"]
    assert restore["any_errors_fatal"] is True
    # On the disposable VM only: one of the four slots, the read-only key, archiving off, cleaned up in any case.
    guard = restore["pre_tasks"][1]["ansible.builtin.assert"]["that"]
    assert "inventory_hostname is match('^lab-disp-0[1-4]$')" in guard and "groups['disposable'] | length == 1" in guard
    assert "DOKU_PG_BACKUP_READ_ACCESS_KEY_ID" in restore["vars"]["drill_s3_key"]
    assert restore["pre_tasks"][2]["no_log"] is True
    block = next(t for t in restore["tasks"] if "block" in t)
    steps = {t["name"]: t for t in block["block"]}
    secrets_task = steps["Write the read-only key and the passphrase"]
    assert secrets_task["no_log"] is True and secrets_task["vars"]["pgbackrest_s3_key"] == "{{ drill_s3_key }}"
    assert "--archive-mode=off" in steps["Restore the backup"]["ansible.builtin.command"]["argv"]
    start = " ".join(steps["Start the restored copy on a local socket only"]["ansible.builtin.command"]["argv"])
    assert "listen_addresses=''" in start and "archive_mode=off" in start
    proof = steps["Prove the restore"]["ansible.builtin.assert"]["that"][0]
    assert proof.startswith("drill_marker.stdout == drill_expected.marker if drill_repository == 'live' else"), proof
    assert ">= (drill_expected.marker_min_id | int)" in proof, "restored: at least the annotated marker row"
    # Restored mode (#720, the restored Garage after the loss of fast-pool): no cluster, the restored repository alone.
    assert restore["vars"]["drill_repository"] == "live" and "drill_local_expected if drill_repository == 'restored'" in restore["vars"]["drill_expected"]
    assert restore["pre_tasks"][0]["when"] == "(drill_repository | default('live')) == 'live'"
    alone = next(t for t in restore["pre_tasks"] if t["name"].startswith("Require the restored repository alone"))
    assert "groups['postgresql'] | default([]) | length == 0" in alone["ansible.builtin.assert"]["that"][1]
    assert "pgbackrest_s3_address == '127.0.0.1'" in alone["ansible.builtin.assert"]["that"][1]
    chooser = steps["Read the backup to restore from the restored repository"]
    assert "'drill-choose'" in chooser["ansible.builtin.command"]["argv"] and chooser["when"] == "drill_repository == 'restored'"
    order = [t["name"] for t in block["block"]]
    assert order.index("Write the read-only key and the passphrase") < order.index(chooser["name"]) < order.index("Restore the backup")
    assert "/usr/local/sbin/pgbackrest-run" in cleanup_list(block)
    # Every database read to the end by pg_dump (table data, not statistics); its exit code is the proof.
    reads = steps["Read every restored database to the end"]
    assert reads["ansible.builtin.command"]["argv"][0] == "{{ drill_bin }}/pg_dump" and reads["ansible.builtin.command"]["argv"][-2:] == ["-f", "/dev/null"]
    assert reads["loop"] == "{{ drill_databases.stdout_lines }}" and reads["register"] == "drill_reads"
    assert "drill_reads.results | map(attribute='rc') | max == 0" in steps["Prove the restore"]["ansible.builtin.assert"]["that"]
    assert "n_live_tup" not in (ROOT / "ansible/playbooks/restore-drill-postgresql.yml").read_text()
    cleanup = {t["name"]: t for t in block["always"]}
    removed = cleanup["Remove the restored data, the key and the passphrase from the VM"]["loop"]
    assert "/etc/pgbackrest/conf.d/secrets.conf" in removed and "{{ pgbackrest_pg_path }}" in removed
    # First live drill (2026-12-07): a fresh VM has no setfacl, so every become_user: postgres task failed before it
    # ran, the stop among them, and the removal after it was skipped: the key and the passphrase stayed on the VM.
    # acl is installed before the first task that acts as postgres, and a stop that cannot start no longer ends the
    # clean-up; the last task fails for it after everything is removed.
    names = [t.get("name") for t in restore["tasks"]]
    acl = next(t for t in restore["tasks"] if t.get("ansible.builtin.apt", {}).get("name") == "acl")
    assert names.index(acl["name"]) < names.index(block["name"]), "acl before the block that acts as postgres"
    assert not any("become_user" in t for t in restore["tasks"][:names.index(acl["name"])])
    order = [t["name"] for t in block["always"]]
    assert order.index("Stop the restored copy") < order.index("Remove the restored data, the key and the passphrase from the VM")
    assert cleanup["Stop the restored copy"]["ignore_errors"] is True and cleanup["Stop the restored copy"]["failed_when"] is False
    assert not any(t.get("become_user") for t in block["always"][1:]), "nothing after the stop needs postgres"
    assert "drill_stop is not failed" in cleanup["Require that nothing of the drill is left but its logs"]["ansible.builtin.assert"]["that"]
    # The marker the drill compares is the one the scheduled backup writes, in the database the drill reads.
    source = (ROLE / "files/pgbackrest-run.py").read_text()
    assert 'MARKER_DATABASE = "backup_marker"' in source and "-d, backup_marker" in (ROOT / "ansible/playbooks/restore-drill-postgresql.yml").read_text()


def cleanup_list(block):
    return next(t for t in block["always"] if t["name"] == "Remove the restored data, the key and the passphrase from the VM")["loop"]


def test_drill_choose():
    """The repository alone (#720): drill-expect's choice of backup, no psql at all, the annotation as the lowest
    marker id the restored copy must hold (0 without one)."""
    config = run_module.settings({})
    start = 1765000000
    first = {"label": "F1", "type": "full", "timestamp": {"start": start, "stop": start + 600}, "info": {"size": 7},
             "annotation": {"marker": "42"}}
    later = {"label": "F1_D2", "type": "diff", "timestamp": {"start": start + 86400, "stop": start + 86500}, "info": {"size": 9}}
    broken = {**later, "label": "F1_D3", "timestamp": {"start": start + 2 * 86400, "stop": start + 2 * 86400 + 100}, "error": True}
    fake = FakeCommands(info=[{"name": "doku-pg", "status": {"code": 0}, "backup": [first, later, broken]}], markers=[])
    chosen = run_module.drill_choose(config, runner=fake)
    assert (chosen["label"], chosen["marker"], chosen["marker_min_id"], chosen["database_bytes"]) == ("F1_D2", "", 0, 9), chosen
    target = datetime.datetime.fromtimestamp(start + 3600, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00")
    chosen = run_module.drill_choose(config, target, runner=fake)
    assert (chosen["label"], chosen["marker_min_id"], chosen["target"]) == ("F1", 42, target), chosen
    assert {c[0] for c in fake.calls} == {"pgbackrest"}, "the repository only: no session on any PostgreSQL"
    try:
        run_module.drill_choose(config, datetime.datetime.fromtimestamp(start, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00"), runner=fake)
        raise AssertionError("no backup before the target")
    except run_module.Failure as error:
        assert "ended before" in str(error)


def test_drill_members():
    """The drill's first play run for real (Ansible, stand-ins for Patroni and the commands, a stand-in connection for a
    member whose node is down), followed by the restore's first check on localhost, the drill target's stand-in: a
    member down or with its Patroni stopped is passed over and the drill passes with exit 0; members that disagree or
    a primary that does not answer stop it before anything reaches the drill target."""
    plays = load_yaml("ansible/playbooks/restore-drill-postgresql.yml")
    target = {"name": "The drill target's first check", "hosts": "localhost", "gather_facts": False,
              "tasks": [plays[1]["pre_tasks"][0]]}
    first = plays[1]["pre_tasks"][0]["name"]
    one, three = patroni_answer("pg-01"), patroni_answer("pg-03")
    scenarios = (
        # name, Patroni per member, members down, passes, text
        ("all answer", {"pg-01": one, "pg-02": one, "pg-03": one}, (), True, ""),
        ("a member down", {"pg-01": one, "pg-03": one}, ("pg-02",), True, ""),
        ("a member with Patroni stopped", {"pg-01": one, "pg-02": one, "pg-03": "stopped"}, (), True, ""),
        ("after a failover, the old primary down", {"pg-02": three, "pg-03": three}, ("pg-01",), True, ""),
        ("two primaries named", {"pg-01": one, "pg-02": one, "pg-03": three}, (), False, "name 2 primary (pg-01, pg-03)"),
        ("the named primary down", {"pg-02": one, "pg-03": one}, ("pg-01",), False, "or the primary itself did not answer"),
        ("the named primary's Patroni stopped", {"pg-01": "stopped", "pg-02": one, "pg-03": one}, (), False,
         "The members that answered (pg-02, pg-03)"),
        ("nobody answers", {}, ("pg-01", "pg-02", "pg-03"), False, ""),
        # Every member that answers names exactly one leader, and only a 200 is an answer.
        ("a member names no leader (a failover in progress)", {"pg-01": one, "pg-02": patroni_answer(None), "pg-03": one}, (),
         False, "pg-02 named no single leader"),
        ("an error response carrying members is no answer", {"pg-01": one, "pg-02": {"error": 503, "json": three}, "pg-03": one},
         (), True, ""),
        ("a lone member that answers, not the leader", {"pg-02": one}, ("pg-01", "pg-03"), False,
         "or the primary itself did not answer"),
        ("a lone member that answers, the leader itself", {"pg-01": one}, ("pg-02", "pg-03"), True, ""),
    )

    def ran(scenario):
        name, patroni, down, passes, text = scenario
        rc, out, state = member_play([dict(plays[0]), dict(target)], patroni, down=down)
        expect = [c for c in state["calls"] if "drill-expect" in " ".join(c)]
        if passes:
            leader = next(m["name"] for m in next(iter(patroni.values()))["members"] if m["role"] == "leader")
            assert rc == 0, (name, out[-3000:])
            assert [c[0] for c in expect] == [leader], (name, state["calls"])
            assert f"TASK [{first}]" in out, name
        else:
            assert rc != 0 and not expect, (name, rc, state["calls"])
            assert f"TASK [{first}]" not in out, f"{name}: the drill target was reached"
            assert text in " ".join(out.split()), (name, out[-3000:])
        return name
    with concurrent.futures.ThreadPoolExecutor(parallel_jobs()) as pool:
        assert len(list(pool.map(ran, scenarios))) == len(scenarios)


def test_member_targets():
    """make postgresql-backup-now, -expire, -size, -info (postgresql-backup-members.yml) and postgresql-status with a
    member down: the work is done, one line names the member, exit 0; no member answering is said and fails."""
    plays = load_yaml("ansible/playbooks/postgresql-backup-members.yml")
    assert not any("any_errors_fatal" in play for play in plays), "with it, a play ends at an unreachable member"
    one, three = patroni_answer("pg-01"), patroni_answer("pg-03")
    leaderless = {"members": [{"name": name, "role": "replica", "state": "streaming"} for name in MEMBERS]}
    after = {"pg-02": three, "pg-03": three}
    unit_name = "pgbackrest-backup@full.service"
    running = ["systemctl", "show", "-p", "ActiveState", "--value", unit_name]
    now = {"pg_action": "now", "pg_backup_type": "full"}
    keep_one = {"pg_action": "expire", "pg_expire_keep": "1"}

    mark = ["journalctl", "-q", "-n", "0", "--show-cursor", "--no-pager"]
    lines = ["journalctl", "-q", "-u", unit_name, "--after-cursor=s=0639;i=5350a;b=267d;m=c0ea;t=6620;x=e634", "--no-pager",
             "-o", "cat"]
    quick = {"pg_journal_retries": 2, "pg_journal_delay": 0}

    def backup_calls(member, reads=1):
        """The state read, the journal's position, the start that waits for the unit, then the unit's lines after that
        position (never an older run's), read again while no pgbackrest-run line is there."""
        return [[member] + running, [member] + mark, [member, "systemctl", "start", unit_name]] + [[member] + lines] * reads
    expire = "/usr/local/sbin/pgbackrest-run expire 1"
    scenarios = (
        # name, action, Patroni per member, down, extra state, exit 0, the calls (member, words) or a text
        ("info, one down", {"pg_action": "info"}, after, ("pg-01",), {}, True,
         [["pg-02", "pgbackrest", "--stanza=doku-pg", "info"], ["pg-03", "pgbackrest", "--stanza=doku-pg", "info"]]),
        ("size, one down", {"pg_action": "size"}, after, ("pg-02",), {}, True, ["pg-01", "pg-03"]),
        ("info, all answer", {"pg_action": "info"}, {}, (), {}, True, ["pg-01", "pg-02", "pg-03"]),
        ("info, none answers", {"pg_action": "info"}, {}, ("pg-01", "pg-02", "pg-03"), {}, False, "No member of doku-pg answered"),
        ("now, the old primary down", now, after, ("pg-01",), {}, True, backup_calls("pg-03")),
        ("now, a member's Patroni stopped", now, {"pg-01": one, "pg-02": one, "pg-03": "stopped"}, (), {}, True,
         backup_calls("pg-01")),
        ("now, the unit fails: its lines, then the failure", now, after, ("pg-01",), {"fails": ["systemctl start pgbackrest"]},
         False, backup_calls("pg-03")),
        # A second make postgresql-backup-now while the first runs: refused, never the old run's lines as this one's.
        ("now, a backup of that type already runs", now, after, ("pg-01",), {"active_state": "activating"}, False,
         [["pg-03"] + running]),
        # A switchover between the lookup and the run's own question: the run backs nothing up and exits 0.
        ("now, the picked member is no longer the primary", now, after, ("pg-01",),
         {"journal": "pgbackrest-run: not the primary; the primary takes the backup"}, False, backup_calls("pg-03")),
        # Positive evidence only: no line from the run (lost, or later than the retries) fails, never a silent success.
        ("now, no line from the run", {**now, **quick}, after, ("pg-01",), {"journal": ""}, False, backup_calls("pg-03", 3)),
        ("now, the run's line reaches the journal late", {**now, **quick}, after, ("pg-01",), {"journal_late": 2}, True,
         backup_calls("pg-03", 3)),
        ("now, not decided", now, after, ("pg-01",),
         {"journal": "pgbackrest-run: backup NOT DECIDED: Patroni's API did not answer for 180 s",
          "fails": ["systemctl start pgbackrest"]}, False, backup_calls("pg-03")),
        ("now, no journal position", now, after, ("pg-01",), {"mark": "-- No entries --"}, False,
         [["pg-03"] + running, ["pg-03"] + mark]),
        ("now, the named primary down", now, {"pg-02": one, "pg-03": one}, ("pg-01",), {}, False,
         "or the primary itself did not answer"),
        ("now, two primaries named", now, {"pg-01": one, "pg-02": three, "pg-03": three}, (), {}, False, "name 2 primary"),
        # Expire deletes backups: the same refusals as a backup, and every way its run can fail fails the target.
        ("expire, two primaries named", keep_one, {"pg-01": one, "pg-02": three, "pg-03": three}, (), {}, False, "name 2 primary"),
        ("expire, the named primary down", keep_one, {"pg-02": one, "pg-03": one}, ("pg-01",), {}, False,
         "or the primary itself did not answer"),
        ("expire, the named primary's Patroni stopped", keep_one, {"pg-01": "stopped", "pg-02": one, "pg-03": one}, (), {},
         False, "The members that answered (pg-02, pg-03)"),
        ("expire, a member names no leader", keep_one, {"pg-01": one, "pg-02": leaderless, "pg-03": one}, (), {}, False,
         "pg-02 named no single leader"),
        ("expire, one down", keep_one, after, ("pg-01",), {}, True, ["pg-03 " + expire]),
        ("now, an error response carrying members is no answer", now,
         {"pg-01": one, "pg-02": {"error": 500, "json": three}, "pg-03": one}, (), {}, True, backup_calls("pg-01")),
        ("expire, not decided (exit 75)", keep_one, after, ("pg-01",),
         {"answers": {expire: [75, "pgbackrest-run: expire NOT DECIDED: Patroni's API did not answer for 180 s"]}}, False,
         ["pg-03 " + expire]),
        ("expire, failed (exit 1)", keep_one, after, ("pg-01",),
         {"answers": {expire: [1, "pgbackrest-run: expire FAILED: pgbackrest expire exited 56"]}}, False, ["pg-03 " + expire]),
        ("expire, the picked member is no longer the primary", keep_one, after, ("pg-01",),
         {"answers": {expire: [0, "pgbackrest-run: not the primary; the primary expires"]}}, False, ["pg-03 " + expire]),
        ("size, psql fails on a member that answers", {"pg_action": "size"}, after, ("pg-01",), {"fails": ["psql"]}, False,
         ["pg-02", "pg-03"]),
        ("an unknown action", {"pg_action": "drop"}, after, (), {}, False, "pg_action is now"),
    )

    def ran(scenario):
        name, extra, patroni, down, state_extra, passes, expected = scenario
        rc, out, state = member_play([dict(play) for play in plays], patroni, down=down, extra_vars=extra, **state_extra)
        flat = " ".join(out.split())
        assert (rc == 0) == passes, (name, rc, out[-3000:])
        if isinstance(expected, str):
            assert expected in flat, (name, out[-3000:])
            assert all("expire" not in " ".join(c) and "systemctl" not in c for c in state["calls"]), (name, state["calls"])
        elif expected and isinstance(expected[0], str) and " " in expected[0]:
            assert [" ".join(c[:1] + c[-3:]) for c in state["calls"]] == expected, (name, state["calls"])
        elif expected and isinstance(expected[0], str):
            assert sorted(c[0] for c in state["calls"]) == expected, (name, state["calls"])
        else:
            assert state["calls"] == expected, (name, state["calls"])
        if passes and down:
            assert f"Could not reach {', '.join(down)}: passed over; the other members answered." in flat, (name, out[-2000:])
        if "unit fails" in name:
            assert "pgbackrest-run: backup succeeded" in flat and "did not succeed: the unit failed" in flat, "its lines, then the failure"
        if "no longer the primary" in name and "now" in name:
            assert "not the primary; the primary takes the backup" in flat and "nothing was backed up" in flat, out[-3000:]
        if name == "now, no line from the run":
            assert 'no "pgbackrest-run: backup succeeded" line from this run' in flat, out[-3000:]
        if name == "now, not decided":
            assert "Patroni did not say whether it is the primary (NOT DECIDED)" in flat, out[-3000:]
        if name == "now, no journal position":
            assert "gave no cursor" in flat and "nothing was started" in flat, out[-3000:]
        if "already runs" in name:
            assert "A full backup already runs on pg-03 (activating): nothing was started" in flat, out[-3000:]
        return name
    with concurrent.futures.ThreadPoolExecutor(parallel_jobs()) as pool:
        assert len(list(pool.map(ran, scenarios))) == len(scenarios)

    # The four targets run that playbook; the status target names a member it cannot reach and fails when none answers.
    recipes = {}
    for target, approval in (("postgresql-backup-now", "POSTGRESQL_BACKUP_NOW_APPROVED=yes"),
                             ("postgresql-backup-expire", "POSTGRESQL_BACKUP_EXPIRE_APPROVED=yes"), ("postgresql-backup-size", ""),
                             ("postgresql-backup-info", "")):
        recipes[target] = subprocess.run(["make", "--no-print-directory", "-n", target, *filter(None, [approval]),
                                          "POSTGRESQL_BACKUP_EXPIRE_KEEP=1"], cwd=ROOT, capture_output=True, text=True).stdout
    assert recipes["postgresql-backup-now"].rstrip().endswith("postgresql-backup-members.yml -e pg_action=now -e pg_backup_type=full")
    assert recipes["postgresql-backup-expire"].rstrip().endswith("-e pg_action=expire -e pg_expire_keep=1")
    assert recipes["postgresql-backup-size"].rstrip().endswith("-e pg_action=size")
    assert recipes["postgresql-backup-info"].rstrip().endswith("-e pg_action=info")
    assert all("bin/ansible postgresql" not in recipe and "set -euo pipefail" in recipe for recipe in recipes.values())
    with tempfile.TemporaryDirectory() as directory:
        bin_dir = Path(directory)
        inventory = {"all": {"children": {"postgresql": {"vars": {"patroni_virtual_ip": "192.168.0.60"}, "hosts": {
            name: {"ansible_user": "admin", "ansible_host": address} for name, address in MEMBERS.items()}}}}}
        (bin_dir / "tofu").write_text("#!/bin/sh\ncat " + str(bin_dir / "inventory.json") + "\n")
        (bin_dir / "inventory.json").write_text(json.dumps(inventory))
        # ssh: refused for the addresses in STANDIN_DOWN; patronictl list and the virtual IP answered otherwise.
        (bin_dir / "ssh").write_text("""#!/bin/sh
for arg; do case "$arg" in admin@*) target="${arg#admin@}";; esac; last="$arg"; done
case " $STANDIN_DOWN " in *" $target "*) echo "ssh: connect to host $target port 22: No route to host" >&2; exit 255;; esac
case "$last" in *patronictl*) echo "+ Cluster: doku-pg (list from $target)";; esac
exit 0
""")
        for name in ("tofu", "ssh"):
            (bin_dir / name).chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin"}

        def status(*down):
            result = subprocess.run(["make", "--no-print-directory", "postgresql-status", f"TOFU={bin_dir / 'tofu'}"], cwd=ROOT,
                                    capture_output=True, text=True, env={**env, "STANDIN_DOWN": " ".join(MEMBERS[n] for n in down)})
            return result.returncode, result.stdout + result.stderr
        rc, out = status("pg-01")
        assert rc == 0 and "pg-01: unreachable" in out and "list from 192.168.0.62" in out, out
        assert out.count("unreachable") == 1, out
        rc, out = status("pg-01", "pg-02", "pg-03")
        assert rc != 0 and "no member answered patronictl list" in out, out


def eval_key(cases, hosts, host_vars):
    return json.dumps([cases, hosts, host_vars], sort_keys=True)


def ansible_evals(batches, host_vars=None):
    """Jinja expressions of the roles and playbooks evaluated by ansible-playbook itself (plain Jinja differs: this
    Ansible passes backslashes in string literals through unchanged), in ONE start. batches: [(cases, hosts)], one play
    each on its hosts; cases: [(expression, task variables)], an expression in braces or a bare condition. Each case is a
    set_fact on the controller with its variables (no module runs), and one file per host and play holds the play's
    values (one copy per host, not one per case). Inventory: localhost, and the group postgresql (pg-01..03, local
    connection, with host_vars). Returns, per batch and case, {host: value} for every host of its play."""
    members = {name: {"ansible_connection": "local", **(host_vars or {}).get(name, {})} for name in MEMBERS}
    inventory = {"all": {"hosts": {"localhost": {"ansible_connection": "local"}},
                         "children": {"postgresql": {"hosts": members}}}}
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        plays = []
        for play, (cases, hosts) in enumerate(batches):
            tasks, names = [], []
            for index, (text, values) in enumerate(cases):
                text = text.strip()
                expression_text = text if text.startswith("{{") else "{{ " + text + " }}"
                names.append(f"__case_{play}_{index}")
                tasks.append({"name": f"case {play}.{index}", "ansible.builtin.set_fact": {names[-1]: expression_text}, "vars": values})
            tasks.append({"name": f"write the values of play {play}", "ansible.builtin.copy": {
                "content": "{{ [" + ", ".join(names) + "] | to_json }}", "dest": f"{base}/{{{{ inventory_hostname }}}}-{play}.json",
                "mode": "0600"}})
            plays.append({"hosts": hosts, "gather_facts": False, "tasks": tasks})
        (base / "inventory.json").write_text(json.dumps(inventory))
        (base / "eval.yml").write_text(yaml.safe_dump(plays))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(base / "inventory.json"), str(base / "eval.yml")],
                                capture_output=True, text=True, env=ansible_env(base), cwd=base)
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        found = [[{} for _ in cases] for cases, _ in batches]
        for item in base.glob("*-*.json"):
            host, play = item.stem.rsplit("-", 1)
            values = json.loads(item.read_text())
            assert len(values) == len(found[int(play)]), item
            for index, value in enumerate(values):
                found[int(play)][index][host] = value
        return found


def preevaluate(batches, host_vars=None):
    """batches: [(cases, hosts)], evaluated in one start for the ansible_eval() calls that follow."""
    for (cases, hosts), values in zip(batches, ansible_evals(batches, host_vars)):
        EVALUATED[eval_key(cases, hosts, host_vars)] = values


def ansible_eval(cases, hosts="localhost", host_vars=None):
    """Per case, {host: value} for every host of `hosts` (ansible_evals, one batch)."""
    key = eval_key(cases, hosts, host_vars)
    if key not in EVALUATED:
        EVALUATED[key] = ansible_evals([(cases, hosts)], host_vars)[0]
    return EVALUATED[key]


def ansible_values(cases):
    """ansible_eval on localhost: one value per case."""
    return [result["localhost"] for result in ansible_eval(cases)]


def test_package_simulation():
    """The role installs pgBackRest only: a simulation that would upgrade or remove PostgreSQL, Patroni or libpq refuses."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks]
    simulate = names.index("Simulate the installation")
    refuse = names.index("Refuse an installation that would upgrade or remove the PostgreSQL and Patroni stack")
    understood = names.index("Refuse a simulation it does not understand")
    assert names.index("Refresh the package lists") < simulate < understood < refuse < names.index("Install pgBackRest {{ pgbackrest_version }}")
    by_name = {t["name"]: t for t in tasks}
    argv = by_name["Simulate the installation"]["ansible.builtin.command"]["argv"]
    assert argv[:3] == ["apt-get", "-s", "install"] and argv[-1] == "pgbackrest={{ pgbackrest_version }}"
    assert by_name["Simulate the installation"]["check_mode"] is False
    assert by_name["Simulate the installation"]["environment"] == {"LC_ALL": "C"}, "the checks read apt's English lines"
    side_effects = by_name[names[refuse]]["vars"]["pgbackrest_side_effects"]
    clean = ["Reading package lists...", "The following NEW packages will be installed:", "  pgbackrest",
             "Inst libssh2-1t64 (1.11.1-1 Debian:13.8/stable [amd64])", "Inst pgbackrest (2.60.1-1.pgdg13+1 apt.postgresql.org [amd64])",
             "Conf libssh2-1t64 (1.11.1-1 Debian:13.8/stable [amd64])", "Conf pgbackrest (2.60.1-1.pgdg13+1 apt.postgresql.org [amd64])"]
    simulations = (
        (clean, []),
        (clean + ["Inst libpq5 [18.0-1.pgdg13+3] (18.1-1.pgdg13+1 apt.postgresql.org [amd64])"], ["libpq5"]),
        (clean + ["Inst postgresql-18 [18.0-1.pgdg13+3] (18.1-1.pgdg13+1 apt.postgresql.org [amd64])",
                  "Remv patroni [4.0.7-3~deb13u1]"], ["postgresql-18", "patroni"]),
        # A new package of that family (not an upgrade) is not a change of the running server.
        (clean + ["Inst postgresql-client-common (283.pgdg13+1 apt.postgresql.org [all])"], []))
    # The rest of the Patroni stack as the role patroni_postgresql installs it is guarded too.
    patroni_packages = next(t for t in yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/tasks/main.yml").read_text())
                            if t["name"] == "Install Patroni, etcd and vip-manager from Debian")["ansible.builtin.apt"]["name"]
    upgrades = [f"Inst {name} [1.0-1] (1.0-2 Debian:13.9/stable [amd64])" for name in patroni_packages]
    # Output it does not understand refuses: neither an install line for pgBackRest nor "already the newest version".
    understood_that = by_name["Refuse a simulation it does not understand"]["ansible.builtin.assert"]["that"]
    outputs = ((clean, True),
               (["Reading package lists...", "pgbackrest is already the newest version (2.60.1-1.pgdg13+1).",
                 "0 upgraded, 0 newly installed, 0 to remove and 3 not upgraded."], True),
               (["E: Version '2.60.1-1.pgdg13+1' for 'pgbackrest' was not found"], False),
               (["Reading package lists...", "Inst pgbackrest-doc (2.60.1-1.pgdg13+1 apt.postgresql.org [all])"], False), ([], False))
    batches = [[(side_effects, {"pgbackrest_simulation": {"stdout_lines": lines}}) for lines, _ in simulations],
               [(side_effects, {"pgbackrest_simulation": {"stdout_lines": clean + upgrades}})],
               [(understood_that, {"pgbackrest_simulation": {"stdout_lines": lines, "stdout": "\n".join(lines)}}) for lines, _ in outputs]]
    preevaluate([(cases, "localhost") for cases in batches])
    found = ansible_values(batches[0])
    assert found == [expected for _, expected in simulations], found
    found = ansible_values(batches[1])[0]
    assert found == patroni_packages, found
    values = ansible_values(batches[2])
    assert values == [ok for _, ok in outputs], values
    guide = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    assert "apt-get -s install --no-install-recommends pgbackrest=" + load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_version"] in guide


def test_rebuilt_member():
    """A member being built: the role writes everything first and asks each member's own Patroni for the leader; the
    stanza step runs only where a leader is known, with a message when no member answers. The Patroni role refuses
    archiving into a repository without the stanza, read only."""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    names = [t["name"] for t in tasks]
    ask = names.index("Find the primary (each member of this run that answers says who it is)")
    assert tasks[ask]["ansible.builtin.include_tasks"] == "primary.yml", "the restore drill's rule"
    for written in ("Install pgBackRest {{ pgbackrest_version }}", "Write pgBackRest's configuration",
                    "Write the repository's key and passphrase", "Install the backup and metrics units"):
        assert names.index(written) < ask, written
    assert ask < names.index("Create or check the stanza (on the primary)")
    by_name = {t["name"]: t for t in tasks}
    for stanza_task in ("Create or check the stanza (on the primary)", "Read whether WAL archiving is in effect"):
        assert "inventory_hostname == pgbackrest_leader" in str(by_name[stanza_task]["when"]), stanza_task
    # The configuration play refuses a degraded cluster on purpose (a member left out would keep an older
    # configuration): any_errors_fatal stays, and a run with a member down names the others with --limit.
    configure = load_yaml("ansible/playbooks/configure-postgresql-backup.yml")[0]
    assert configure["any_errors_fatal"] is True and configure["gather_facts"] is True

    # The role's own tasks from the lookup to the stanza, run for real with stand-ins (member_play): the leader is the
    # one the members of this run name alike, never the first in the inventory; one that is not in the run (--limit)
    # or no answer at all skips the stanza with a message; disagreement refuses.
    steps = tasks[ask:names.index("Create or check the stanza (on the primary)") + 1]
    play = {"name": "The role's primary and stanza steps", "hosts": "postgresql", "gather_facts": False,
            "vars": {"pgbackrest_stanza": "doku-pg"}, "tasks": [dict(t) for t in steps]}
    play["tasks"][0] = {**play["tasks"][0], "ansible.builtin.include_tasks": "../roles/pgbackrest/tasks/primary.yml"}
    one, three = patroni_answer("pg-01"), patroni_answer("pg-03")
    scenarios = (
        # name, Patroni per member, --limit, exit 0, the member that creates the stanza, a text
        ("whole cluster, the rebuilt member silent", {"pg-01": one, "pg-02": one, "pg-03": "stopped"}, None, True, "pg-01", ""),
        ("after a failover: the third member leads", {"pg-01": three, "pg-02": three, "pg-03": three}, None, True, "pg-03", ""),
        ("the rebuilt member alone, Patroni not running", {"pg-03": "stopped"}, "pg-03", True, None,
         "No member of this run has a running Patroni (pg-03)"),
        ("a member down, left out with --limit", {"pg-02": three, "pg-03": three}, "pg-02,pg-03", True, "pg-03", ""),
        ("the primary left out with --limit", {"pg-02": one, "pg-03": one}, "pg-02,pg-03", True, None,
         "The primary pg-01 is not in this run (--limit)"),
        ("members disagree", {"pg-01": one, "pg-02": one, "pg-03": three}, None, False, None, "name 2 leader(s) (pg-01, pg-03"),
        ("no leader", {"pg-01": {"members": [{"name": n, "role": "replica", "state": "running"} for n in MEMBERS]}}, None,
         False, None, "name 0 leader(s) (none"),
        ("a member names no leader", {"pg-01": one, "pg-02": patroni_answer(None), "pg-03": one}, None, False, None,
         "pg-02 named no single leader"),
        ("an error response carrying members is no answer", {"pg-01": {"error": 500, "json": three}, "pg-02": one, "pg-03": one},
         None, True, "pg-01", ""),
        # Unlike the drill, a lone replica of the run naming the leader is enough (configure, the primary left out).
        ("a lone replica of the run names the leader", {"pg-02": one}, "pg-02", True, None,
         "The primary pg-01 is not in this run (--limit)"),
    )

    def ran(scenario):
        name, patroni, limit, passes, creator, text = scenario
        rc, out, state = member_play([dict(play)], patroni, limit=limit)
        assert (rc == 0) == passes, (name, rc, out[-3000:])
        stanza = [c[0] for c in state["calls"] if "stanza-create" in c]
        assert stanza == ([creator] if creator else []), (name, state["calls"])
        assert text in " ".join(out.split()), (name, out[-3000:])
        return name
    with concurrent.futures.ThreadPoolExecutor(parallel_jobs()) as pool:
        assert len(list(pool.map(ran, scenarios))) == len(scenarios)

    # The Patroni role: the stanza, not only the files.
    patroni = tasks_of("ansible/roles/patroni_postgresql/tasks/main.yml")
    read = patroni["Read the repository's stanza"]
    assert read["ansible.builtin.command"]["argv"][-2:] == ["--output=json", "info"] and read["failed_when"] is False
    refuse = patroni["Refuse WAL archiving into a repository without the stanza"]
    condition = refuse["ansible.builtin.assert"]["that"]
    scenarios = ((0, 0, True), (0, 2, True), (0, 1, False), (0, 3, False), (1, None, True))
    cases = [(condition, {"patroni_pgbackrest_info": {"rc": rc, "stdout": json.dumps([{"name": "doku-pg", "status": {"code": code}}])
                                                      if code is not None else ""}}) for rc, code, _ in scenarios]
    assert ansible_values(cases) == [allowed for _, _, allowed in scenarios]
    order = list(patroni)
    assert order.index("Refuse WAL archiving before pgBackRest is configured on this member") < order.index(refuse["name"]) \
        < order.index("Write the cluster-wide Patroni settings")


def test_restart_pending():
    """The rolling restart: a healthy cluster first, standbys one at a time, the primary last and only when every
    standby streams again; every refusal names the member. Patroni 4.0.7's /cluster fields (source: patroni/utils.py
    cluster_as_json)."""
    plays = load_yaml("ansible/playbooks/restart-postgresql-pending.yml")
    check, rolling, last = plays
    assert rolling["tasks"][1]["name"] == "Refuse this member's turn unless the cluster is healthy"
    assert rolling["vars"]["pg_cluster_problems"] == check["vars"]["pg_cluster_problems"]
    assert check["tasks"][0]["name"] == "Require the approval" and "POSTGRESQL_RESTART_APPROVED" in check["tasks"][0]["ansible.builtin.assert"]["that"]
    assert [t["name"] for t in check["tasks"]] == ["Require the approval", "Read the cluster", "Refuse unless the cluster is healthy"]
    assert not any("ansible.builtin.command" in t for t in check["tasks"]), "the check play restarts nothing"
    assert rolling["serial"] == 1 and rolling["any_errors_fatal"] is True
    problems = check["vars"]["pg_cluster_problems"]
    assert last["vars"]["pg_cluster_problems"] == problems
    assert last["tasks"][1]["name"] == "Refuse the primary's turn unless every standby streams again"

    def member(name, role="replica", state="streaming", lag=0, pending=None):
        item = {"name": name, "role": role, "state": state, "api_url": f"http://{name}:8008/patroni"}
        if role != "leader":
            item["lag"] = lag
        if pending is not None:
            item["pending_restart"] = pending
        return item

    healthy = [member("pg-01", "leader", "running", pending=True), member("pg-02", pending=True), member("pg-03", pending=True)]
    refusals = (
            (healthy, {"pause": True}, "Patroni is paused"),
            ([member("pg-01"), member("pg-02"), member("pg-03")], {}, "the cluster has 0 leaders, not one"),
            (healthy[:2], {}, "pg-03 is not a member of the cluster"),
            ([member("pg-01", "leader", "stopped")] + healthy[1:], {}, "pg-01, the leader, is not running"),
            (healthy[:2] + [member("pg-03", state="running")], {}, "pg-03 is not streaming from the leader"),
            (healthy[:2] + [member("pg-03", "sync_standby", state="starting")], {}, "pg-03 is not streaming from the leader"),
            (healthy[:2] + [member("pg-03", lag="unknown")], {}, "pg-03 has an unknown replication lag"))
    found = ansible_values([(problems, {"pg_cluster": {"json": {"members": healthy}}})]
                           + [(problems, {"pg_cluster": {"json": {"members": members, **extra}}}) for members, extra, _ in refusals])
    assert found[0] == [], found[0]
    for (_, _, expected), problems_found in zip(refusals, found[1:]):
        assert any(expected in p for p in problems_found), (expected, problems_found)
        assert not any("\\" in p or "\x01" in p for p in problems_found), problems_found

    # patronictl's restart and switchover: the role's scope (no scope field in /cluster), no prompt.
    facts = {t["name"]: t for t in rolling["tasks"]}
    argv = facts["Restart PostgreSQL on this member"]["ansible.builtin.command"]["argv"]
    assert "'restart', pg_scope, inventory_hostname, '--pending', '--force'" in argv
    assert rolling["vars"]["pg_scope"] == last["vars"]["pg_scope"] == load_yaml("ansible/roles/patroni_postgresql/defaults/main.yml")["patroni_scope"]
    text = (ROOT / "ansible/playbooks/restart-postgresql-pending.yml").read_text()
    assert "json.scope" not in text
    assert "'switchover', pg_scope, '--leader', pg_old_leader, '--candidate', pg_candidate, '--force'" in text
    assert last["vars"]["pg_max_lag"] == load_yaml("ansible/roles/patroni_postgresql/defaults/main.yml")["patroni_dcs"]["maximum_lag_on_failover"]

    # The scenarios' ansible-playbook sees none of the caller's Ansible settings and runs the linear strategy.
    caller = {"ANSIBLE_STRATEGY": "free", "ANSIBLE_FORKS": "9", "POSTGRESQL_PRIMARY_IN_PLACE": "yes"}
    with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ, caller):
        env = ansible_env(Path(directory))
        assert env["ANSIBLE_STRATEGY"] == "linear" and "ANSIBLE_FORKS" not in env and "POSTGRESQL_PRIMARY_IN_PLACE" not in env
        assert Path(env["ANSIBLE_CONFIG"]).read_text() == "[defaults]\n"
    # End to end through ansible-playbook, /cluster and patronictl replaced by stand-ins over a scripted cluster.
    def cluster(**changes):
        members = [member("pg-01", "leader", "running", pending=True), member("pg-02", pending=True), member("pg-03", pending=True)]
        for item in members:
            item["timeline"] = 3
            item.update(changes.get(item["name"], {}))
        return {"members": members}

    def leader_of(state):
        return [m["name"] for m in state["cluster"]["members"] if m["role"] == "leader"]

    # Every scenario has its own directory and state file: all of them run side by side first (each an
    # ansible-playbook process), and the assertions below read their results in the order written.
    failback = {"pg-01": {"role": "leader", "state": "running"}, "pg-02": {"role": "replica", "state": "streaming", "lag": 0}}
    primary_turn = "Read the cluster again"
    fast = [[0, {"state": "streaming", "lag": 0}]]
    slow = [[0, {"state": "running", "lag": 3 * 1048576}], [25, {"state": "streaming", "lag": 0}]]
    standby_wait = ["Wait until /cluster shows this member streaming again", "Stop unless this member streams again"]
    late_standby = {"pg-01": fast, "pg-02": fast, "pg-03": slow}
    primary_wait = ["Wait until /cluster shows the old primary streaming as a replica", "Stop unless the old primary streams as a replica"]
    late_primary = {"pg-01": slow, "pg-02": fast, "pg-03": fast}
    scenarios = [
        lambda: restart_play(cluster()),  # 0
        lambda: restart_play(cluster(**{"pg-02": {"tags": {"nofailover": True}}})),  # 1
        lambda: restart_play(cluster(), switchover="keeps-pending"),  # 2
        lambda: restart_play(cluster(), switchover="keeps-pending", on_task={"Read the old primary's role before restarting it": {"now": failback}}),  # 3
        lambda: restart_play(cluster(), switchover="refuse"),  # 4
        lambda: restart_play(cluster(), switchover="hang"),  # 5
        lambda: restart_play(cluster(**{n: {"tags": {"nofailover": True}} for n in ("pg-02", "pg-03")})),  # 6
        lambda: restart_play(cluster(), in_place=True),  # 7
        lambda: restart_play(cluster(**{"pg-03": {"state": "running"}})),  # 8
        lambda: restart_play(cluster(), on_task={"Wait until /cluster shows this member streaming again": {"now": {"pg-03": {"state": "starting"}}}}),  # 9
        lambda: restart_play(cluster(), on_task={primary_turn: {"now": {"pg-03": {"lag": 2 * 1048576}}}}, after_restart=AFTER_RESTART[:2]),  # 10
        lambda: restart_play(cluster(), on_task={primary_turn: {"now": {"pg-02": {"lag": 4096}}}}),  # 11
        lambda: restart_play(cluster(), on_task={primary_turn: {"now": {"pg-02": {"lag": 4096}, "pg-03": {"lag": 8192}}, "later": [[3, "pg-03", {"lag": 0}]]}}),  # 12
        lambda: restart_play(cluster(), on_task={primary_turn: {"now": {"pg-02": {"lag": 4096}, "pg-03": {"lag": 8192}}}}, after_restart=AFTER_RESTART[:2]),  # 13
        lambda: restart_play(cluster(), after_restart=[[0, {"state": "running", "lag": 3 * 1048576}]]),  # 14
        lambda: restart_play(cluster(), after_switchover=AFTER_SWITCHOVER[:3]),  # 15
        lambda: restart_play(cluster(), after_restart=late_standby),  # 16
        lambda: restart_play(cluster(), after_restart=late_standby, drop=standby_wait),  # 17
        lambda: restart_play(cluster(), switchover="keeps-pending", after_restart=late_primary),  # 18
        lambda: restart_play(cluster(), switchover="keeps-pending", after_restart=late_primary, drop=primary_wait),  # 19
        lambda: restart_play({"members": [{**m, "pending_restart": False} for m in cluster()["members"]]}),  # 20
    ]
    with concurrent.futures.ThreadPoolExecutor(parallel_jobs()) as pool:
        results = [pool.submit(scenario) for scenario in scenarios]

    def ran(index):
        return results[index].result()

    # The switchover: standbys one at a time, then leadership to the first qualified standby by name, on the next
    # timeline; the demoted primary needs no restart of its own; applications see one switchover.
    rc, out, state = ran(0)
    assert rc == 0, out[-3000:]
    assert state["calls"] == ["restart doku-pg pg-02 --pending --force", "restart doku-pg pg-03 --pending --force",
                              "switchover doku-pg --leader pg-01 --candidate pg-02 --force"], state["calls"]
    assert leader_of(state) == ["pg-02"] and {m["timeline"] for m in state["cluster"]["members"]} == {4}
    # The candidate: not one tagged nofailover; pg-03 then.
    rc, out, state = ran(1)
    assert rc == 0 and state["calls"][-1] == "switchover doku-pg --leader pg-01 --candidate pg-03 --force", state["calls"]
    # The demoted primary still pending: restarted as a replica after the switchover.
    rc, out, state = ran(2)
    assert rc == 0 and state["calls"][-2:] == ["switchover doku-pg --leader pg-01 --candidate pg-02 --force",
                                               "restart doku-pg pg-01 --pending --force"], state["calls"]
    # A failback between the switchover and the old primary's restart: refused, never an in-place restart.
    rc, out, state = ran(3)
    assert rc != 0 and "pg-01 leads again" in out and "not restarted in place" in out, out[-2000:]
    assert not any(c.startswith("restart doku-pg pg-01") for c in state["calls"]), state["calls"]
    # Refused by the leader's API (patronictl exits 0): the play stops, nothing in place.
    rc, out, state = ran(4)
    assert rc != 0 and "did not complete" in out and "Nothing was restarted in place" in out and "412" in out
    # A refusal stops at once: any_errors_fatal sends every host to the rescue, so the run_once wait never runs.
    assert "TASK [Wait until the candidate leads" not in out and "TASK [Stop with the cluster as it is]" in out, out[-3000:]
    assert state["calls"][-1].startswith("switchover") and leader_of(state) == ["pg-01"], state["calls"]
    # Accepted but never completed: the wait times out, same stop.
    rc, out, state = ran(5)
    assert rc != 0 and "did not complete" in out and "pg-02 is not the running leader" in out
    assert not any(c.startswith("restart doku-pg pg-01") for c in state["calls"])
    # No qualified standby: refused before any switchover.
    rc, out, state = ran(6)
    assert rc != 0 and "no standby is restarted, streaming, without lag" in out and not any("switchover" in c for c in state["calls"])
    assert "pg-02 streaming, lag 0, nofailover; pg-03 streaming, lag 0, nofailover)" in " ".join(out.split()), out[-2000:]
    # The lesser path, only by name: in place, the same timeline.
    rc, out, state = ran(7)
    assert rc == 0, out[-3000:]
    assert state["calls"][-1] == "restart doku-pg pg-01 --pending --force" and not any("switchover" in c for c in state["calls"])
    assert leader_of(state) == ["pg-01"] and {m["timeline"] for m in state["cluster"]["members"]} == {3}
    # An unhealthy cluster: nothing at all.
    rc, out, state = ran(8)
    assert rc != 0 and state["calls"] == [] and "pg-03 is not streaming from the leader" in out
    # The health check at the start of every member's turn: pg-03 stops streaming while pg-02 restarts (seen by
    # pg-02's wait): pg-03's turn is refused, nothing after it.
    rc, out, state = ran(9)
    assert rc != 0 and state["calls"] == ["restart doku-pg pg-02 --pending --force"], state["calls"]
    assert "Stopped before pg-03's turn: pg-03 is not streaming from the leader" in out
    # Before the primary's turn: a standby past maximum_lag_on_failover refuses (after a minute of reads); one with a
    # small lag is only not the candidate.
    rc, out, state = ran(10)  # no later "lag 0" to undo it
    assert rc != 0 and "pg-03 lags more than 1048576 bytes" in out and not any("switchover" in c for c in state["calls"])
    rc, out, state = ran(11)
    assert rc == 0 and state["calls"][-1] == "switchover doku-pg --leader pg-01 --candidate pg-03 --force", state["calls"]
    # Lag values in /cluster are up to a loop old: no standby at lag 0 at first, one after a few reads; the candidate
    # selection reads again for up to a minute. Never at 0: refused.
    rc, out, state = ran(12)
    assert rc == 0 and state["calls"][-1] == "switchover doku-pg --leader pg-01 --candidate pg-03 --force", (state["calls"], out[-2000:])
    rc, out, state = ran(13)
    assert rc != 0 and "no standby is restarted, streaming, without lag" in out and not any("switchover" in c for c in state["calls"])
    assert "as /cluster shows them: pg-02 streaming, lag 4096; pg-03 streaming, lag 8192)" in " ".join(out.split()), out[-2000:]
    # A restarted member that never streams: its wait ends with the state it last saw; nothing after it.
    rc, out, state = ran(14)
    assert rc != 0 and state["calls"] == ["restart doku-pg pg-02 --pending --force"], state["calls"]
    assert ("pg-02 was restarted but did not settle within five minutes: pg-02 is not yet a streaming replica (replica, "
            "running); pg-02 lag 3145728, bound 1048576 bytes") in out, out[-2000:]
    # The demoted primary keeps the old timeline for a few reads (above, the default); one that never follows the new
    # timeline stops in its own settle wait, which only its timeline clause keeps waiting.
    rc, out, state = ran(15)
    assert rc != 0 and "pg-01 did not settle as a replica within five minutes: pg-01 is on timeline 3, the leader on 4" in out, out[-2000:]
    # Waits that no later retrying read can stand in for: the last standby settling after 25 reads (more than "Read the
    # cluster again" retries), and the old primary restarted after the switchover (keeps-pending) settling after 25
    # reads (more than the final read retries). Each passes with its wait and fails without it.
    rc, out, state = ran(16)
    assert rc == 0 and state["calls"][-1].startswith("switchover"), (state["calls"], out[-2000:])
    rc, out, state = ran(17)
    assert rc != 0 and "The primary was not touched: pg-03 is not streaming from the leader" in out, out[-2000:]
    rc, out, state = ran(18)
    assert rc == 0 and state["calls"][-1] == "restart doku-pg pg-01 --pending --force", (state["calls"], out[-2000:])
    rc, out, state = ran(19)
    assert rc != 0 and "After the restart: pg-01 is not streaming from the leader" in out, out[-2000:]
    # Nothing pending: nothing called, the final check passes.
    rc, out, state = ran(20)
    assert rc == 0 and state["calls"] == [], (state["calls"], out[-2000:])


STANDIN_URI = """#!/usr/bin/python
import json, os, urllib.parse
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(url=dict(type="str", required=True), return_content=dict(type="bool", default=False),
                                          status_code=dict(type="raw", default=200), task=dict(type="str", default="")),
                       supports_check_mode=True)
path = os.environ["STANDIN_STATE"]
with open(path) as handle:
    state = json.load(handle)
members = {m["name"]: m for m in state["cluster"]["members"]}
# Changes keyed on events, not on a read count: the first read of a named task, then reads after it; a restart or a
# switchover schedules its own (patronictl stand-in).
trigger = state.get("on_task", {}).pop(module.params["task"], None)
if trigger:
    for name, fields in trigger.get("now", {}).items():
        members[name].update(fields)
    state.setdefault("scheduled", []).extend({"in": n, "member": name, "fields": fields} for n, name, fields in trigger.get("later", []))
remaining = []
for item in state.get("scheduled", []):
    if item["in"] <= 1:
        members[item["member"]].update(item["fields"])
    else:
        remaining.append({**item, "in": item["in"] - 1})
state["scheduled"] = remaining
with open(path, "w") as handle:
    json.dump(state, handle)
url = urllib.parse.urlsplit(module.params["url"])
me = members.get(url.hostname, {})
if url.path == "/cluster":
    status = 200
elif url.path == "/primary":
    status = 200 if me.get("role") == "leader" and me.get("state") == "running" else 503
else:
    module.fail_json(msg="unexpected " + url.path)
wanted = module.params["status_code"]
wanted = [int(w) for w in (wanted if isinstance(wanted, list) else [wanted])]
if status not in wanted:
    module.fail_json(msg="Status code was %d" % status, status=status)
module.exit_json(changed=False, status=status, json=state["cluster"])
"""

# Patroni publishes a member's state once per HA loop: a restarted standby reads "running" with its old lag until the
# loop after its WAL receiver streams; lag then shrinks (patroni/ha.py touch_member, patroni/utils.py cluster_as_json).
AFTER_RESTART = [[0, {"state": "running", "lag": 3 * 1048576}], [2, {"state": "streaming", "lag": 4096}], [3, {"lag": 0}]]
# The demoted primary keeps the old timeline in its key until a loop after it follows the new one ("next": the new
# leader's timeline).
AFTER_SWITCHOVER = [[0, {"role": "replica", "state": "running", "lag": "unknown"}], [2, {"state": "streaming", "lag": 8192}],
                    [3, {"lag": 0}], [5, {"timeline": "next"}]]

STANDIN_PATRONICTL = """#!/usr/bin/python
import json, os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(argv=dict(type="list", elements="str", required=True)))
argv = module.params["argv"]
assert argv[:3] == ["patronictl", "-c", "/etc/patroni/config.yml"], argv
path = os.environ["STANDIN_STATE"]
with open(path) as handle:
    state = json.load(handle)
state["calls"].append(" ".join(argv[3:]))
members = {m["name"]: m for m in state["cluster"]["members"]}


def settle(name, sequence, timeline=None):
    if isinstance(sequence, dict):  # per member
        sequence = sequence[name]
    for reads, fields in sequence:
        fields = {k: (timeline if v == "next" else v) for k, v in fields.items()}
        if reads == 0:
            members[name].update(fields)
        else:
            state.setdefault("scheduled", []).append({"in": reads, "member": name, "fields": fields})


stdout = ""
if argv[3] == "restart":
    item = members[argv[5]]
    item.pop("pending_restart", None)
    if item["role"] != "leader":
        settle(argv[5], state["after_restart"])
elif argv[3] == "switchover":
    old, new = argv[argv.index("--leader") + 1], argv[argv.index("--candidate") + 1]
    mode = state.get("switchover", "ok")
    if mode == "refuse":
        stdout = "Switchover failed, details: 412, switchover is not possible: no good candidates have been found"
    elif mode == "hang":
        stdout = "Could not switchover using Patroni api, falling back to DCS"
    else:
        timeline = members[old]["timeline"] + 1
        members[new].update(role="leader", state="running")
        members[new].pop("lag", None)
        for name, item in members.items():
            if name != old:
                item["timeline"] = timeline
        settle(old, state["after_switchover"], timeline)
        if mode != "keeps-pending":
            members[old].pop("pending_restart", None)
        stdout = 'Successfully switched over to "%s"' % new
with open(path, "w") as handle:
    json.dump(state, handle)
module.exit_json(changed=True, rc=0, stdout=stdout, stdout_lines=stdout.splitlines())
"""


def ansible_env(base, **values):
    """The environment for an ansible-playbook a test starts in the directory base: the caller's ANSIBLE_* and
    POSTGRESQL_* removed (a strategy, callback or forks setting would change what the scenarios see), an empty
    ansible.cfg of its own (none of the repository, the user or /etc), the linear strategy named, colour off."""
    (base / "ansible.cfg").write_text("[defaults]\n")
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "POSTGRESQL_"))}
    return {**clean, "ANSIBLE_CONFIG": str(base / "ansible.cfg"), "ANSIBLE_STRATEGY": "linear", "ANSIBLE_NOCOLOR": "1", **values}


def restart_play(cluster, switchover="ok", in_place=False, drop=(), **extra):
    """restart-postgresql-pending.yml run by ansible-playbook against three local hosts, with /cluster (and /primary,
    /replica) and patronictl replaced by stand-ins over one scripted cluster: (exit code, output, final state). drop:
    names of tasks removed, to show that a scenario depends on them."""
    plays = load_yaml("ansible/playbooks/restart-postgresql-pending.yml")
    for play in plays:
        kept = [task for task in play["tasks"] if task["name"] not in drop]
        assert len(play["tasks"]) - len(kept) == len([n for n in drop if n in {task["name"] for task in play["tasks"]}])
        play["tasks"] = kept
    assert all(any(task["name"] == n for play in load_yaml("ansible/playbooks/restart-postgresql-pending.yml") for task in play["tasks"])
               for n in drop), drop

    def stand_in(tasks):
        for task in tasks:
            for key in ("block", "rescue", "always"):
                stand_in(task.get(key, []))
            if "ansible.builtin.uri" in task:
                task["pg_uri_standin"] = {**task.pop("ansible.builtin.uri"), "task": task["name"]}
            if "ansible.builtin.command" in task:
                task["pg_patronictl_standin"] = task.pop("ansible.builtin.command")
            task.pop("become_user", None)
            if "delay" in task:
                task["delay"] = 0
    for play in plays:
        assert "strategy" not in play, "the scenarios assume the default, linear strategy"
        play["become"] = False
        play["strategy"] = "linear"
        stand_in(play["tasks"])
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        (base / "library").mkdir()
        (base / "library" / "pg_uri_standin.py").write_text(STANDIN_URI)
        (base / "library" / "pg_patronictl_standin.py").write_text(STANDIN_PATRONICTL)
        (base / "play.yml").write_text(yaml.safe_dump(plays))
        hosts = {name: {"ansible_connection": "local", "ansible_host": name, "ansible_python_interpreter": sys.executable}
                 for name in MEMBERS}
        (base / "inventory.json").write_text(json.dumps({"all": {"children": {"postgresql": {"hosts": hosts}}}}))
        state_path = base / "state.json"
        state_path.write_text(json.dumps({"cluster": cluster, "calls": [], "switchover": switchover, "after_restart": AFTER_RESTART,
                                          "after_switchover": AFTER_SWITCHOVER, **extra}))
        env = ansible_env(base, ANSIBLE_LIBRARY=str(base / "library"), STANDIN_STATE=str(state_path), POSTGRESQL_RESTART_APPROVED="yes",
                          ANSIBLE_FORKS="1", POSTGRESQL_PRIMARY_IN_PLACE="yes" if in_place else "")
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(base / "inventory.json"), str(base / "play.yml")],
                                capture_output=True, text=True, env=env, cwd=base)
        return result.returncode, result.stdout + result.stderr, json.loads(state_path.read_text())


MEMBER_STANDINS = {
    # The members' Patroni, as scripted per member: the cluster it answers with, "stopped" (SSH answers, :8008
    # refuses: what ansible.builtin.uri reports for a refused connection), or {"error": status, "json": body} (an error
    # response: ansible.builtin.uri fails and still returns the parsed body).
    "pg_uri_member": """#!/usr/bin/python
import json, os, urllib.parse
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(url=dict(type="str", required=True), return_content=dict(type="bool", default=False),
                                          timeout=dict(type="int", default=30), member=dict(type="str", required=True)),
                       supports_check_mode=True)
with open(os.environ["STANDIN_STATE"]) as handle:
    state = json.load(handle)
answer = state["patroni"].get(module.params["member"], "stopped")
if answer == "stopped":
    module.fail_json(msg="Status code was -1 and not [200]: Request failed: <urlopen error [Errno 111] Connection refused>",
                     status=-1, url=module.params["url"])
if "error" in answer:
    module.fail_json(msg="Status code was %d and not [200]: HTTP Error %d" % (answer["error"], answer["error"]),
                     status=answer["error"], json=answer["json"], url=module.params["url"])
module.exit_json(changed=False, status=200, json=answer)
""",
    # Every command a member runs: recorded with its member; drill-expect answers with the expected backup, journalctl
    # with state["journal"] (a succeeded backup), systemctl show with state["active_state"] (inactive) or an invocation
    # id, the rest with "read on <member>"; a command named in state["fails"] fails; state["answers"]: {words: [rc,
    # stdout]} for a command that contains those words.
    "pg_command_member": """#!/usr/bin/python
import json, os
from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec=dict(argv=dict(type="list", elements="str"), cmd=dict(type="str"), name=dict(type="str"),
                                          state=dict(type="str"), member=dict(type="str", required=True)))
path = os.environ["STANDIN_STATE"]
with open(path) as handle:
    state = json.load(handle)
words = module.params["argv"] or (module.params["cmd"] or "").split() or ["systemctl", module.params["state"], module.params["name"]]
member = module.params["member"]
state["calls"].append([member] + words)
with open(path, "w") as handle:
    json.dump(state, handle)
text = " ".join(words)
if any(fail in text for fail in state.get("fails", [])):
    module.fail_json(msg="failed: " + text, rc=1, stdout="", stdout_lines=[])
for match, (rc, stdout) in state.get("answers", {}).items():
    if match in text:
        if rc:
            module.fail_json(msg="non-zero return code", rc=rc, stdout=stdout, stdout_lines=stdout.splitlines(), stderr="")
        module.exit_json(changed=True, rc=0, stdout=stdout, stdout_lines=stdout.splitlines(), stderr="")
if "drill-expect" in text:
    stdout = json.dumps({"label": "20261207-041500F", "marker": "42"})
elif words[0] == "journalctl" and "--show-cursor" in words:
    # systemd 259: "-n 0 --show-cursor" shows no entry, then the cursor of the journal's last one.
    stdout = state.get("mark", "-- No entries --\\n-- cursor: s=0639;i=5350a;b=267d;m=c0ea;t=6620;x=e634")
elif words[0] == "journalctl" and any(word.startswith("--after-cursor=") for word in words):
    # The unit's lines after the mark: state["journal"] (a succeeded backup), empty for the first state["journal_late"]
    # reads (journald reads the unit's output asynchronously).
    reads = sum(1 for call in state["calls"] if call[0] == member and call[1] == "journalctl" and "-u" in call)
    stdout = "" if reads <= state.get("journal_late", 0) else state.get(
        "journal", "pgbackrest-run: backup succeeded (type full, marker 42, 300 s)")
elif words[0] == "journalctl":
    stdout = state.get("journal", "pgbackrest-run: backup succeeded (type full, marker 42, 300 s)")
elif words[:4] == ["systemctl", "show", "-p", "ActiveState"]:
    stdout = state.get("active_state", "inactive")
elif words[:4] == ["systemctl", "show", "-p", "InvocationID"]:
    # As live (2026-12-07): empty once the finished instance is unloaded.
    stdout = ""
else:
    stdout = "read on " + member
module.exit_json(changed=True, rc=0, stdout=stdout, stdout_lines=stdout.splitlines(), stderr="")
""",
}

# A member whose node is down: every connection fails, which Ansible reports as unreachable.
CONNECTION_DOWN = """from ansible.errors import AnsibleConnectionFailure
from ansible.plugins.connection import ConnectionBase


class Connection(ConnectionBase):
    transport = "pg_down"
    has_pipelining = False

    def _connect(self):
        raise AnsibleConnectionFailure("pg_down: no route to host")

    def exec_command(self, cmd, in_data=None, sudoable=True):
        self._connect()

    def put_file(self, in_path, out_path):
        self._connect()

    def fetch_file(self, in_path, out_path):
        self._connect()

    def close(self):
        pass
"""


def patroni_answer(leader, members=MEMBERS):
    """/cluster as a member's Patroni answers it when it names leader the primary."""
    return {"members": [{"name": name, "role": "leader" if name == leader else "replica",
                         "state": "running" if name == leader else "streaming"} for name in members]}


def member_play(plays, patroni, down=(), limit=None, extra_vars=None, **state):
    """Plays on the group postgresql (and localhost) run by ansible-playbook, the members local but for those in down
    (their node unreachable), Patroni's /cluster and every command, unit and shell replaced by stand-ins; the role's
    task file primary.yml with the same stand-ins. patroni: {member: /cluster answer or "stopped"}. Returns (exit code,
    output, state with the calls each member made)."""
    def stand_in(tasks):
        for task in tasks:
            for key in ("block", "rescue", "always"):
                stand_in(task.get(key, []))
            for module, standin in (("ansible.builtin.uri", "pg_uri_member"), ("ansible.builtin.command", "pg_command_member"),
                                    ("ansible.builtin.shell", "pg_command_member"),
                                    ("ansible.builtin.systemd_service", "pg_command_member")):
                if module in task:
                    args = task.pop(module)
                    task[standin] = {**({"argv": args} if isinstance(args, list) else args), "member": "{{ inventory_hostname }}"}
                    if standin == "pg_uri_member":
                        task[standin].pop("status_code", None)
            task.pop("become_user", None)
            task.pop("environment", None)
        return tasks

    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        for name, text in MEMBER_STANDINS.items():
            (base / "library").mkdir(exist_ok=True)
            (base / "library" / f"{name}.py").write_text(text)
        (base / "connection_plugins").mkdir()
        (base / "connection_plugins" / "pg_down.py").write_text(CONNECTION_DOWN)
        role = base / "roles" / "pgbackrest"
        (role / "tasks").mkdir(parents=True)
        (role / "defaults").mkdir()
        (role / "defaults" / "main.yml").write_text((ROLE / "defaults/main.yml").read_text())
        (role / "tasks" / "primary.yml").write_text(yaml.safe_dump(stand_in(load_yaml("ansible/roles/pgbackrest/tasks/primary.yml"))))
        for play in plays:
            play["become"] = False
            play["strategy"] = "linear"
            stand_in(play.get("pre_tasks", []))
            stand_in(play.get("tasks", []))
        (base / "playbooks").mkdir()
        (base / "playbooks" / "play.yml").write_text(yaml.safe_dump(plays))
        hosts = {name: {"ansible_connection": "pg_down" if name in down else "local", "ansible_host": name,
                        "ansible_python_interpreter": sys.executable} for name in MEMBERS}
        inventory = {"all": {"hosts": {"localhost": {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}},
                             "children": {"postgresql": {"hosts": hosts}}}}
        (base / "inventory.json").write_text(json.dumps(inventory))
        state_path = base / "state.json"
        state_path.write_text(json.dumps({"patroni": patroni, "calls": [], **state}))
        env = ansible_env(base, ANSIBLE_LIBRARY=str(base / "library"), ANSIBLE_CONNECTION_PLUGINS=str(base / "connection_plugins"),
                          STANDIN_STATE=str(state_path), ANSIBLE_FORKS="1")
        command = [str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(base / "inventory.json"), str(base / "playbooks" / "play.yml")]
        if limit:
            command += ["--limit", limit]
        if extra_vars:
            command += ["-e", json.dumps(extra_vars)]
        result = subprocess.run(command, capture_output=True, text=True, env=env, cwd=base)
        return result.returncode, result.stdout + result.stderr, json.loads(state_path.read_text())


def test_keys_and_gates():
    buckets = load_yaml("services/garage/buckets.yaml")
    assert buckets["buckets"]["doku-pg-backup"]["grants"] == {"doku-pg-backup": ["read", "write"], "doku-pg-backup-read": ["read"]}
    defaults = (ROLE / "defaults/main.yml").read_text()
    # The keys' secrets land in /postgresql under the names the role and the drill read.
    assert buckets["keys"]["doku-pg-backup"]["store"] == buckets["keys"]["doku-pg-backup-read"]["store"] == "/postgresql"
    assert "'DOKU_PG_BACKUP_ACCESS_KEY_ID'" in defaults and "'DOKU_PG_BACKUP_SECRET_ACCESS_KEY'" in defaults
    assert load_yaml("ansible/roles/pgbackrest/defaults/main.yml")["pgbackrest_s3_bucket"] == "doku-pg-backup"
    # Key custody: /postgresql is a bootstrap path of the recovery bundle, so neither Phase (whose database is in
    # these backups), nor Garage, nor PBS holds the only copy of the passphrase or the read key.
    recovery = tomllib.loads((ROOT / "doku-secrets.toml").read_text())["recovery"]
    assert "/postgresql" in recovery["bootstrap_paths"]

    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "TMPDIR": os.environ["TMPDIR"]}
    for target, variable in (("postgresql-backup-secrets", "POSTGRESQL_BACKUP_SECRETS_APPROVED"),
                             ("postgresql-backup-configure", "POSTGRESQL_BACKUP_CONFIGURE_APPROVED"),
                             ("postgresql-restart-pending", "POSTGRESQL_RESTART_APPROVED"),
                             ("postgresql-backup-now", "POSTGRESQL_BACKUP_NOW_APPROVED"),
                             ("postgresql-restore-drill", "POSTGRESQL_RESTORE_DRILL_APPROVED"),
                             ("postgresql-backup-expire", "POSTGRESQL_BACKUP_EXPIRE_APPROVED")):
        result = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True, env=env)
        assert result.returncode != 0 and variable in result.stderr, (target, result.stderr)
    for extra, message in ((["DISPOSABLE_NAME=pg-01"], "lab-disp-01..04"),
                           (["DISPOSABLE_NAME=lab-disp-02", "POSTGRESQL_RESTORE_TARGET=yesterday"], "a time like"),
                           (["DISPOSABLE_NAME=lab-disp-09"], "lab-disp-01..04")):
        result = subprocess.run(["make", "--no-print-directory", "postgresql-restore-drill", "POSTGRESQL_RESTORE_DRILL_APPROVED=yes", *extra],
                                cwd=ROOT, capture_output=True, text=True, env=env)
        assert result.returncode != 0 and message in result.stderr, (extra, result.stderr)
    result = subprocess.run(["make", "--no-print-directory", "postgresql-backup-configure", "POSTGRESQL_BACKUP_CONFIGURE_APPROVED=yes"],
                            cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "DOKU_PG_BACKUP_ACCESS_KEY_ID" in result.stderr, result.stderr
    # The drill's Ansible sees only its three secrets: the rest of /postgresql is unset before it starts. The recipe's
    # filter, run with a synthetic /postgresql environment (no tofu, no ansible: compgen lists what stays exported).
    synthetic = {**env, **SYNTHETIC, "DOKU_PG_BACKUP_READ_ACCESS_KEY_ID": "GKread", "DOKU_PG_BACKUP_READ_SECRET_ACCESS_KEY": "r" * 40,
                 "PG_APP_PLANE_PASSWORD": "p" * 40, "ANSIBLE_CONFIG": "/nonexistent.cfg",
                 # Look-alikes: names that contain, start or end like one of the three are not the three.
                 "OLD_PG_BACKUP_CIPHER_PASS": "o" * 40, "PG_BACKUP_CIPHER_PASS_PREVIOUS": "q" * 40,
                 "DOKU_PG_BACKUP_READ_SECRET_ACCESS_KEY2": "s" * 40, "PG_BACKUP_CIPHER": "c" * 40}
    probe = ('drill-env-names: ; @set -euo pipefail; $(POSTGRESQL_DRILL_ENV_FILTER); compgen -e | sort | tr "\\n" " "')
    result = subprocess.run(["make", "--no-print-directory", "--eval", probe, "drill-env-names"], cwd=ROOT, capture_output=True,
                            text=True, env=synthetic)
    kept = set(result.stdout.split())
    assert result.returncode == 0 and {"DOKU_PG_BACKUP_READ_ACCESS_KEY_ID", "DOKU_PG_BACKUP_READ_SECRET_ACCESS_KEY",
                                       "PG_BACKUP_CIPHER_PASS", "ANSIBLE_CONFIG", "PATH"} <= kept, (result.stdout, result.stderr)
    for gone in ("PG_SUPERUSER_PASSWORD", "PG_REPLICATION_PASSWORD", "PG_REWIND_PASSWORD", "PG_RESTAPI_PASSWORD",
                 "DOKU_PG_BACKUP_ACCESS_KEY_ID", "DOKU_PG_BACKUP_SECRET_ACCESS_KEY", "PG_APP_PLANE_PASSWORD",
                 "OLD_PG_BACKUP_CIPHER_PASS", "PG_BACKUP_CIPHER_PASS_PREVIOUS", "DOKU_PG_BACKUP_READ_SECRET_ACCESS_KEY2",
                 "PG_BACKUP_CIPHER"):
        assert gone not in kept, gone
    recipe = subprocess.run(["make", "-n", "--no-print-directory", "postgresql-restore-drill", "POSTGRESQL_RESTORE_DRILL_APPROVED=yes",
                             "DISPOSABLE_NAME=lab-disp-01"], cwd=ROOT, capture_output=True, text=True, env=env).stdout
    assert recipe.index("compgen -e") < recipe.index("restore-drill-postgresql.yml"), "filtered before ansible-playbook starts"
    # The limits name the unplanned-failover gap and what to do; the follow-ups are listed, not built.
    limits = (ROOT / "docs/guides/postgresql-backups.md").read_text().split("## Limits", 1)[1].split("\n## ", 1)[0]
    assert "An unplanned failover leaves a gap" in limits and "POSTGRESQL_BACKUP_TYPE=diff" in limits and "26.2.9" in limits
    notes = (ROOT / "docs/architecture/backup-and-recovery.md").read_text().split("## Design notes for the rest of TASK-070", 1)[1]
    assert "archive-mode-check=n" in notes and "pgbackrest verify" in notes and "Neither is built" in notes
    assert "archive-mode-check" not in (ROLE / "templates/pgbackrest.conf.j2").read_text()
    assert "verify" not in (ROLE / "files/pgbackrest-run.py").read_text().split("def main", 1)[1]
    # The reviewer's stop points stay explicit in the checklist.
    checklist = (ROOT / "docs/guides/postgresql-backups.md").read_text().split("## Live checklist (the lead)", 1)[1].split("\n## ", 1)[0]
    for step, mark in (("# 5.", "STOP POINT: read the simulation's output"), ("# 6.", 'STOP POINT: "active"'),
                       ("# 7.", "STOP POINT after the check mode"), ("# 9.", "STOP POINT: before"),
                       ("# 9.", "STOP POINT right after the switchover"), ("# 11.", "STOP POINT: the fields the metrics")):
        section = checklist.split(step, 1)[1].split(f"\n# {int(step[2:-1]) + 1}.", 1)[0]
        assert mark in section, (step, mark)
    assert "Read `make postgresql-backup-info` first" in (ROOT / "docs/guides/postgresql-backups.md").read_text()
    # The second sign of a drop states its blind spot (covered by the log) and its false positive.
    second = (ROOT / "docs/guides/postgresql-backups.md").read_text().split("2. **An advance after failing pushes", 1)[1].split("\n3. **", 1)[0]
    assert "the log sign covers that case" in " ".join(second.split()) and "can fire falsely" in second, second
    # Rollback: "never straight to off" belongs to "After step 9"; the lag expected after the switchover.
    guide = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    after = guide.split("- **After step 9**", 1)[1].split("\n- **", 1)[0]
    halfway = guide.split("- **A switchover that stopped half way**", 1)[1].split("\n- **", 1)[0]
    assert 'Never straight from "pgbackrest" to "off"' in after and "Never straight" not in halfway, halfway
    assert "within 1 MiB of lag, 0 after a minute" in guide
    # backup-now decides on positive evidence (the run's success line after a journal position taken before the start).
    monitoring = " ".join(guide.split("**Which member backs up.**", 1)[1].split("\n### ", 1)[0].split())
    assert "it succeeds only when they hold `pgbackrest-run: backup succeeded`" in monitoring, monitoring
    assert "this run's own" not in guide and "InvocationID" not in guide
    # Switching to "retiring" ahead of a drop: the backup role writes ARCHIVING_EXPECTED, so the emergency path runs
    # both targets, as the rollback does; otherwise PostgreSQLWALArchiveUnreported pages during the Garage outage.
    before_drop = " ".join(guide.split("**Before the drop.**", 1)[1].split("\n\n", 1)[0].split())
    assert "make postgresql-backup-configure` right after `make postgresql-configure`" in before_drop, before_drop
    assert "PostgreSQLWALArchiveUnreported" in before_drop
    assert "`make postgresql-backup-configure` (the timer stops)" in " ".join(after.split()), after
    # No step names pg-01 where it means the primary or any member (2026-12-07: pg-01 was the member that was down);
    # the first rollout picks one member to go first, by a variable.
    lines = (ROOT / "docs/guides/postgresql-backups.md").read_text().splitlines()
    named = [line for line in lines if re.search(r"\bpg-0[1-3]\b", line)]
    allowed = ("pg-01..03", "first=pg-01   # or pg-02, pg-03", '--limit pg-02,pg-03"` (the members that are up)')
    assert all(any(text in line for text in allowed) for line in named), [line for line in named if not any(t in line for t in allowed)]
    # The lead's live list stays in the guide until the first run reads each item.
    unverified = (ROOT / "docs/guides/postgresql-backups.md").read_text().split("**Unverified until read live.**", 1)[1].split("```sh", 1)[0]
    for item in ("`/cluster` fields", "`stanza-create`", "queue-max drop", "point-in-time restore selects", "redacted",
                 "Alloy 1.22's textfile block", "`annotation` in `info`", "`archive[].max` in `info`"):
        assert item in unverified, item
    # The guide does not call the bundle's copy independent while its copy outside the homelab is the open blocker.
    custody = (ROOT / "docs/guides/postgresql-backups.md").read_text()
    row = next(line for line in custody.splitlines() if line.startswith("| Bundle copy |"))
    assert "off the machine" not in row and "blocker" in row, row
    result = subprocess.run(["make", "--no-print-directory", "postgresql-backup-expire", "POSTGRESQL_BACKUP_EXPIRE_APPROVED=yes",
                             "POSTGRESQL_BACKUP_EXPIRE_KEEP=0"], cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "1 or 2" in result.stderr, result.stderr
    result = subprocess.run(["make", "--no-print-directory", "postgresql-backup-now", "POSTGRESQL_BACKUP_NOW_APPROVED=yes",
                             "POSTGRESQL_BACKUP_TYPE=incr"], cwd=ROOT, capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "full or diff" in result.stderr


def script_and_alerts():
    test_alerts(test_script())


def drill_and_gates():
    test_drill_expect()
    test_drill()
    test_drill_choose()
    test_drill_members()
    test_member_targets()
    test_keys_and_gates()


# Independent groups, the longest first: each in a process of its own (they patch this module and os.environ), each
# with its own temporary directories.
GROUPS = (test_restart_pending, test_archive_switch, test_role, test_package_simulation, test_rebuilt_member,
          script_and_alerts, drill_and_gates)


def run_group(group):
    """(name, seconds, error text or None) of one group run in this process."""
    import time
    import traceback
    started = time.monotonic()
    try:
        group()
        return group.__name__, time.monotonic() - started, None
    except BaseException:  # noqa: BLE001 - reported by main, which fails
        return group.__name__, time.monotonic() - started, traceback.format_exc()


# The parts the validation runs as separate steps (TASK-112): POSTGRESQL_BACKUP_PART=<part> runs that part's groups;
# unset, all of them, as before. Balanced from measured seconds with one worker (2026-12-08: test_restart_pending 335,
# drill_and_gates 169, the other five 78 together). Every group is in exactly one part and validate.yml runs each part
# once, as its own step (check_parts).
PARTS = {
    "restart": ("test_restart_pending",),
    "drill": ("drill_and_gates",),
    "rest": ("test_archive_switch", "test_role", "test_package_simulation", "test_rebuilt_member", "script_and_alerts"),
}
PART_STEP = re.compile(r"^POSTGRESQL_BACKUP_PART=([a-z0-9-]+) \.venv/bin/python tests/postgresql-backup\.py$")


def check_parts():
    listed = [name for names in PARTS.values() for name in names]
    groups = [group.__name__ for group in GROUPS]
    assert sorted(listed) == sorted(groups) and len(set(listed)) == len(listed), \
        f"parts and groups differ: {sorted(set(listed) ^ set(groups))} (each group in exactly one part)"
    validate = yaml.safe_load((ROOT / ".forgejo/workflows/validate.yml").read_text())
    runs = [line.strip() for job in validate["jobs"].values() for step in job["steps"]
            for line in str(step.get("run") or "").splitlines() if "tests/postgresql-backup.py" in line]
    found = [m.group(1) for m in map(PART_STEP.match, runs) if m]
    assert len(found) == len(runs) and sorted(found) == sorted(PARTS), \
        f"validate.yml must run each part of tests/postgresql-backup.py once, as `POSTGRESQL_BACKUP_PART=<part> .venv/bin/python tests/postgresql-backup.py`: {runs}"
    steps = [str(step.get("run") or "").strip() for job in validate["jobs"].values() for step in job["steps"]]
    assert "make postgresql-backup-syntax-check" in steps, "validate.yml runs the playbooks' syntax checks"


def main():
    check_parts()
    part = os.environ.get("POSTGRESQL_BACKUP_PART", "")
    if part and part not in PARTS:
        sys.exit(f"postgresql-backup: POSTGRESQL_BACKUP_PART={part!r} is not one of {', '.join(PARTS)}")
    groups = [group for group in GROUPS if not part or group.__name__ in PARTS[part]]
    jobs = min(len(groups), parallel_jobs())
    if jobs == 1:
        results = [run_group(group) for group in groups]
    else:
        import multiprocessing
        # fork: the children start from this module as loaded (no forkserver socket in TMPDIR).
        with concurrent.futures.ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("fork")) as pool:
            results = list(pool.map(run_group, groups))
    for name, seconds, error in results:
        print(f"{'FAIL' if error else 'ok  '} {name} ({seconds:.1f}s)")
    failed = [(name, error) for name, _, error in results if error]
    for name, error in failed:
        print(f"--- {name} ---\n{error}", file=sys.stderr)
    if failed:
        sys.exit(f"postgresql-backup: {len(failed)} group(s) failed: {', '.join(name for name, _ in failed)}")
    if part:
        print(f"PASS: part {part} ({', '.join(PARTS[part])}), {len(groups)} of {len(GROUPS)} groups")
        return
    print("PASS: WAL-archiving switch (off, pgbackrest, retiring) in the Patroni settings with its guard; pgBackRest role "
          "(encrypted S3 repository in Garage, secrets apart and unlogged, nothing of PostgreSQL restarted or opened); "
          "scheduled runs on the primary only with a marker; alerts on metrics the script writes and on its failure line; "
          "the drill reads only on the cluster and cleans up the disposable VM; keys in a bootstrap path; Make gates")


if __name__ == "__main__":
    main()
