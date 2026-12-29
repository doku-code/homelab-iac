#!/usr/bin/env python3
"""Operating-system patching (TASK-132): services/os-patching/inventory.yaml, its guide table, the read-only report
and its metrics. Offline: no host, no network.

- every class names its mechanism (one of the vocabulary, "none, manual" included) and fills every field;
- every host and group of the static Ansible inventories, every group of ansible/inventories/netbox.yml, of the
  OpenTofu roots (services/netbox/inventory.yaml iac_roots) and of group_vars, every NetBox device, VM and guest
  range, and every group a play targets belongs to exactly one class, or is stale or a subgroup; every class member
  exists;
- the guide's table is the one scripts/os-patching.py renders;
- the metrics: one series per host and measure, labels job, instance and class only, absent values left out;
- the playbook and the probe are read-only (modules allowed per play, no become, no apt action but a simulation that
  writes no cache file); the play's pattern leaves out exactly the groups of the classes not collected; the probe runs
  here (it only reads) and prints the expected fields; the playbook runs here against this machine, unprivileged,
  and writes the report into a temporary directory;
- make os-patching-report with a stand-in ansible-playbook: a failing run still writes the metrics of the report it
  wrote and fails with ansible's exit code; an old report never becomes metrics.
Playbooks and inventories are read with a loader that accepts Ansible's tags (!unsafe, !vault).
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2
import yaml

sys.path.append(str(Path(__file__).resolve().parents[1] / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)

ROOT = Path(__file__).resolve().parents[1]
INVENTORIES = ROOT / "ansible/inventories"
PLAYBOOK = ROOT / "ansible/playbooks/report-os-patching.yml"
PROBE = ROOT / "ansible/playbooks/files/os-patching-probe.py"
FIELDS = ("id", "title", "os", "members", "mechanism", "source", "verified", "owner", "restarts", "window",
          "pending_reboot", "last_patch", "collected", "not_managed")

class AnsibleLoader(yaml.SafeLoader):
    """Safe loading that reads Ansible's own tags (!unsafe, !vault, ...) as the plain value they wrap."""


def _untagged(loader, suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


AnsibleLoader.add_multi_constructor("!", _untagged)


def load_ansible(path):
    return yaml.load(path.read_text(), Loader=AnsibleLoader)  # noqa: S506 - SafeLoader plus plain tag values


spec = importlib.util.spec_from_file_location("os_patching", ROOT / "scripts/os-patching.py")
os_patching = importlib.util.module_from_spec(spec)
spec.loader.exec_module(os_patching)
INVENTORY = os_patching.load()
CLASSES = INVENTORY["classes"]


def static_inventories():
    """file -> {host: set of its groups in that file}, and file -> set of groups, for the files without a plugin."""
    hosts, groups = {}, {}
    for path in sorted(INVENTORIES.glob("*.yml")):
        data = load_ansible(path) or {}
        if "plugin" in data:
            continue
        rel = str(path.relative_to(ROOT))
        hosts[rel], groups[rel] = {}, set()

        def walk(name, node, parents):
            node = node or {}
            chain = parents + ([name] if name != "all" else [])
            if name != "all":
                groups[rel].add(name)
            for host in (node.get("hosts") or {}):
                hosts[rel].setdefault(host, set()).update(chain)
            for child, sub in (node.get("children") or {}).items():
                walk(child, sub, chain)

        for name, node in data.items():
            walk(name, node, [])
    return hosts, groups


def play_groups():
    names = set()
    for path in sorted((ROOT / "ansible/playbooks").glob("*.yml")):
        for play in load_ansible(path) or []:
            pattern = play.get("hosts") if isinstance(play, dict) else None
            if not isinstance(pattern, str) or "{{" in pattern:
                continue
            for part in re.split(r"[:,]", pattern):
                part = part.strip().lstrip("!&")
                if part and part not in ("all", "localhost") and "*" not in part:
                    names.add(part)
    return names


def test_classes_complete():
    ids = [c["id"] for c in CLASSES]
    assert len(ids) == len(set(ids)), f"duplicate class ids: {ids}"
    for item in CLASSES:
        missing = [f for f in FIELDS if item.get(f) in (None, "", [])]
        assert not missing, f"{item.get('id')}: missing {missing}"
        assert item["mechanism"] in os_patching.MECHANISMS, \
            f"{item['id']}: mechanism {item['mechanism']!r} is not one of {os_patching.MECHANISMS} (say 'none, manual')"
        for field in FIELDS:
            if field not in ("members", "not_managed", "verified", "collected"):
                assert isinstance(item[field], str), f"{item['id']}.{field} is not text (a stray ': ' in YAML?)"
        assert isinstance(item["verified"], bool) and isinstance(item["collected"], bool)
        assert all(isinstance(n, str) for n in item["not_managed"]), f"{item['id']}: not_managed entries are text"
        # A ' #' in unquoted YAML starts a comment and cuts the text: every text keeps its parentheses balanced.
        for text in [v for v in item.values() if isinstance(v, str)] + item["not_managed"]:
            assert text.count("(") == text.count(")"), f"{item['id']}: {text!r} is cut (quote a text with ' #')"
        for member in item["members"]:
            assert len(member) == 1 and next(iter(member)) in ("group", "host", "guests"), f"{item['id']}: {member}"
        if item["collected"]:
            assert "not_collected_because" not in item, item["id"]
        else:
            assert isinstance(item.get("not_collected_because"), str) and item["not_collected_because"], \
                f"{item['id']}: collected false needs not_collected_because"


def test_pattern_matches_collected():
    """The play leaves out the groups of every class that is not collected, and none of a class that is."""
    pattern = load_ansible(PLAYBOOK)[0]["hosts"]
    excluded = {part[1:] for part in pattern.split(":") if part.startswith("!")}
    for item in CLASSES:
        groups = {m["group"] for m in item["members"] if "group" in m}
        if item["collected"]:
            assert not groups & excluded, f"{item['id']} is collected but the play leaves out {groups & excluded}"
        else:
            assert groups <= excluded, f"{item['id']} is not collected but the play reaches {groups - excluded}"


def test_every_host_in_exactly_one_class():
    hosts, file_groups = static_inventories()
    netbox_inventory = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    netbox_groups = set(yaml.safe_load((INVENTORIES / "netbox.yml").read_text())["groups"])
    root_groups = {r["group"] for r in netbox_inventory["iac_roots"] if r.get("group")}
    vars_groups = {p.stem for p in (INVENTORIES / "group_vars").glob("*.yml")}
    subgroups = INVENTORY.get("subgroups") or {}
    stale = INVENTORY.get("stale") or []
    stale_hosts = {(s["file"], s["host"]) for s in stale if "host" in s and "file" in s}
    stale_groups = {s["group"] for s in stale if "group" in s}

    by_group, by_host, by_guests = {}, {}, {}
    for item in CLASSES:
        for member in item["members"]:
            kind, value = next(iter(member.items()))
            target = {"group": by_group, "host": by_host, "guests": by_guests}[kind]
            target.setdefault(str(value), set()).add(item["id"])
    errors = [f"group {g} is in {sorted(c)}" for g, c in by_group.items() if len(c) > 1]

    def classes_of_group(group):
        if group in subgroups:
            parent = subgroups[group]
            if isinstance(parent, str):
                return classes_of_group(parent)
            children = [classes_of_group(child) for child in parent]
            return set().union(*children) if all(len(c) == 1 for c in children) else set()
        return by_group.get(group, set())

    all_groups = set().union(*file_groups.values()) | netbox_groups | root_groups | vars_groups | play_groups()
    static_names = {h for m in hosts.values() for h in m}
    for group in sorted(all_groups):
        if group in stale_groups or group in static_names:  # a play may name a host; the hosts are checked below
            continue
        found = classes_of_group(group)
        if len(found) != 1 and not (group in subgroups and isinstance(subgroups[group], list) and found):
            errors.append(f"group {group}: in {sorted(found) or 'no class'} (add it to one class, `subgroups` or `stale`)")

    live_names = {}
    for rel, members in hosts.items():
        for host, groups in members.items():
            if (rel, host) in stale_hosts:
                continue
            found = set(by_host.get(host, set()))
            for group in groups:
                found |= classes_of_group(group)
            live_names.setdefault(host, set()).update(found)
            if len(found) != 1:
                errors.append(f"host {host} ({rel}): in {sorted(found) or 'no class'}")

    netbox_names = [d["name"] for d in netbox_inventory["devices"]] + [v["name"] for v in netbox_inventory.get("virtual_machines", [])]
    for name in netbox_names:
        found = set(by_host.get(name, set())) | live_names.get(name, set())
        if len(found) != 1:
            errors.append(f"NetBox {name}: in {sorted(found) or 'no class'}")
    ranges = [f"{g['vmids'][0]}-{g['vmids'][-1]}" for guests in netbox_inventory["guests"].values() for g in guests]
    for vmids in ranges:
        if len(by_guests.get(vmids, set())) != 1:
            errors.append(f"NetBox guests {vmids}: in {sorted(by_guests.get(vmids, set())) or 'no class'}")

    # Every member names something that exists, and nothing stale is also a member.
    for group in by_group:
        if group not in all_groups:
            errors.append(f"class member group {group} is in no inventory, root or play")
        if group in stale_groups:
            errors.append(f"group {group} is both a member and stale")
    known_hosts = {h for m in hosts.values() for h in m} | set(netbox_names)
    errors += [f"class member host {h} is in no inventory" for h in by_host if h not in known_hosts]
    errors += [f"class member guests {g} is not a NetBox guest range" for g in by_guests if g not in ranges]
    errors += [f"stale {s} names nothing in its file" for s in stale
               if "file" in s and ("host" in s and s["host"] not in hosts.get(s["file"], {})
                                   or "group" in s and s["group"] not in file_groups.get(s["file"], set()))]
    assert not errors, "\n".join(errors)


def test_runner_migration_reaches_no_host():
    data = yaml.safe_load((INVENTORIES / "runner-migration.yml").read_text())
    assert data == {"all": {"hosts": {}}}, "runner-migration.yml: 192.168.0.31 is mgmt-vault-01 now; keep it empty"


def test_default_inventory_reaches_no_host():
    """#826: ansible.cfg's default inventory lists no host. Its last one, deb13-monitoring at 192.168.0.28 (VM 208,
    deleted 2026-11-21), kept destroy-monitoring.yml (Compose volumes removed) aimed at whatever machine NetBox hands
    that address next; a bare `ansible-playbook` must reach nothing."""
    config = (ROOT / "ansible.cfg").read_text()
    assert re.search(r"^inventory = \./ansible/inventories/homelab\.yml$", config, re.M), "the default inventory moved"

    def hosts(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "hosts" and value:
                    yield from (value if isinstance(value, dict) else {value: None})
                else:
                    yield from hosts(value)

    found = sorted(hosts(yaml.safe_load((INVENTORIES / "homelab.yml").read_text())))
    assert not found, f"homelab.yml (the default inventory) lists hosts {found}: a guest's own inventory, not this file"
    # the tracked files only (an ignored leftover in a working tree is not the repository); the three retired names
    # only (a future playbook for another monitoring service is not forbidden)
    tracked = set(subprocess.run(["git", "-C", str(ROOT), "ls-files", "ansible/playbooks", "services/monitoring"],
                                 capture_output=True, text=True, check=True).stdout.split())
    retired = {f"ansible/playbooks/{name}-monitoring.yml" for name in ("bootstrap", "deploy", "destroy")}
    assert not tracked & retired, f"the playbooks of the deleted VM 208 came back: {sorted(tracked & retired)}"
    assert not [f for f in tracked if f.startswith("services/monitoring/")], "the Compose stack of VM 208 came back"


def test_guide_table_current():
    text = os_patching.GUIDE.read_text()
    assert text.count(os_patching.START) == 1 and text.count(os_patching.END) == 1
    assert text == os_patching.render_guide(text, INVENTORY), "run scripts/os-patching.py table"
    for item in CLASSES:
        assert item["title"] in text


def test_metrics_bounded():
    report = {"collected_at": 1800000000, "limit": "", "hosts": {
        "pg-01": {"os": "Debian GNU/Linux 13 (trixie)", "groups": ["pg_standby"], "probe": {
            "upgrades_pending": 4, "security_upgrades_pending": 1, "reboot_required": True,
            "reboot_required_since_timestamp": 1799000000, "unattended_upgrades_enabled": False,
            "unattended_upgrades_last_success_timestamp": None, "last_upgrade_timestamp": 1798000000,
            "package_lists_timestamp": 1799900000,
            "kernel": {"running": "6.12.57+deb13-amd64", "newest_installed": "6.12.63+deb13-amd64", "running_is_newest": False}}},
        "edge-01": {"groups": ["edge"], "probe": {
            "upgrades_pending": 0, "security_upgrades_pending": 0, "reboot_required": False,
            "reboot_required_since_timestamp": None, "unattended_upgrades_enabled": False,
            "kernel": {"running_is_newest": None}}},
        "pve-core": {"groups": ["proxmox_hosts"], "probe": {"upgrades_pending": None}},
        "mystery": {"groups": ["nothing"], "probe": {"upgrades_pending": 2}},
    }, "not_collected": ["ha-01", "pbs", "stray"],
        "not_collected_groups": {"ha-01": ["home_assistant"], "pbs": ["pbs_servers"], "stray": []}}
    text = os_patching.metrics(report, INVENTORY)
    series = text.splitlines()
    assert len(series) == len(set(series))
    per_host = re.compile(r'^homelab_os_patch_[a-z_]+\{job="os-patching",instance="([a-z0-9-]+)",class="([a-z-]+)"\} (\d+)$')
    info = re.compile(r'^homelab_os_patch_(os_info\{job="os-patching",instance="[a-z0-9-]+",class="[a-z-]+",os="[^"]+"\}'
                      r'|kernel_info\{job="os-patching",instance="[a-z0-9-]+",class="[a-z-]+",running="[^"]+",newest="[^"]+"\}) 1$')
    run = re.compile(r'^homelab_os_patch_(report_timestamp_seconds\{job="os-patching"\} \d+'
                     r'|report_hosts\{job="os-patching",state="(collected|not_collected_expected|not_collected_by_design|not_collected_parked)"\} \d+)$')
    for line in series:
        assert per_host.match(line) or info.match(line) or run.match(line), line
    assert 'homelab_os_patch_reboot_required{job="os-patching",instance="pg-01",class="postgresql-members"} 1' in series
    assert 'homelab_os_patch_kernel_running_is_newest{job="os-patching",instance="pg-01",class="postgresql-members"} 0' in series
    assert 'homelab_os_patch_security_upgrades_pending{job="os-patching",instance="pg-01",class="postgresql-members"} 1' in series
    assert ('homelab_os_patch_kernel_info{job="os-patching",instance="pg-01",class="postgresql-members",'
            'running="6.12.57+deb13-amd64",newest="6.12.63+deb13-amd64"} 1') in series
    assert 'homelab_os_patch_os_info{job="os-patching",instance="pg-01",class="postgresql-members",os="Debian GNU/Linux 13 (trixie)"} 1' in series
    assert not any("unattended_upgrades_last_success" in s and "pg-01" in s for s in series), "None is left out"
    assert not any("kernel_running_is_newest" in s and "edge-01" in s for s in series), "containers have no kernel series"
    assert [s for s in series if 'instance="pve-core"' in s] == [
        'homelab_os_patch_collected_timestamp_seconds{job="os-patching",instance="pve-core",class="proxmox-ve"} 1800000000',
        'homelab_os_patch_host_collected{job="os-patching",instance="pve-core",class="proxmox-ve"} 1']
    assert 'class="unclassified"' in text and 'instance="mystery"' in text
    # Not collected: 0 for a host whose class expects a report (or that has no class), nothing for one left out by design.
    assert 'homelab_os_patch_host_collected{job="os-patching",instance="pbs",class="proxmox-backup-server"} 0' in series
    assert 'homelab_os_patch_host_collected{job="os-patching",instance="stray",class="unclassified"} 0' in series
    assert not any('instance="ha-01"' in s for s in series)
    assert [s for s in series if s.startswith("homelab_os_patch_report_")] == [
        'homelab_os_patch_report_timestamp_seconds{job="os-patching"} 1800000000',
        'homelab_os_patch_report_hosts{job="os-patching",state="collected"} 4',
        'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_expected"} 2',
        'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_by_design"} 1',
        'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_parked"} 0']
    # Bounded: per host the measures, its time, collected, and two info series; labels never carry a package.
    for host in report["hosts"]:
        assert sum(f'instance="{host}"' in s for s in series) <= len(os_patching.MEASURES) + 4
    # A run with --limit: its hosts' series only, no 0 for the hosts it left out and no freshness of a full report.
    limited = os_patching.metrics(dict(report, limit="pg-01:localhost"), INVENTORY)
    assert "report_" not in limited and not any(l.startswith("homelab_os_patch_host_collected") and l.endswith(" 0") for l in limited.splitlines())
    assert 'instance="pbs"' not in limited and 'instance="pg-01"' in limited
    # The floor: a report with no host collected, or, with netbox.yml among its sources, none of a class NetBox
    # supplies, is no report: its hosts' series, no host marked missing, no freshness.
    sources = ["netbox.yml", "proxmox-hosts.yml", "pbs.yml"]
    empty = dict(report, hosts={}, sources=sources)
    assert os_patching.floor_problem(empty, INVENTORY) == "no host collected"
    assert os_patching.floor_problem(dict(empty, sources=["proxmox-hosts.yml"]), INVENTORY) == "no host collected"
    assert os_patching.metrics(empty, INVENTORY) == ""
    static = dict(report, hosts={"pve-core": report["hosts"]["pve-core"]}, sources=sources)
    assert "NetBox" in os_patching.floor_problem(static, INVENTORY)
    text = os_patching.metrics(static, INVENTORY)
    assert "report_" not in text and not any(l.endswith(" 0") and "host_collected" in l for l in text.splitlines())
    assert 'instance="pve-core"' in text, "the hosts that answered are still written"
    assert os_patching.floor_problem(dict(static, sources=["proxmox-hosts.yml", "pbs.yml"]), INVENTORY) is None, "NetBox not asked"
    assert os_patching.floor_problem(dict(report, sources=sources), INVENTORY) is None


PARKED = yaml.safe_load((ROOT / "services/parked-hosts.yaml").read_text())["parked"]


def test_parked_hosts():
    """A parked host (services/parked-hosts.yaml, #764) is not contacted, and the report says parked, not missing: no
    host_collected 0, no OsPatchHostNotCollected; one that answers anyway is still reported, and named."""
    assert PARKED
    assert os_patching.parked() == {p["host"]: p for p in PARKED}
    play = load_ansible(PLAYBOOK)[0]
    assert play["vars_files"] == ["../../services/parked-hosts.yaml"], play.get("vars_files")
    assert play["tasks"][0]["ansible.builtin.meta"] == "end_host"
    assert play["tasks"][0]["when"] == "inventory_hostname in (parked | map(attribute='host') | list)"
    host = PARKED[0]["host"]
    report = {"collected_at": 1800000000, "limit": "", "sources": ["hosts.yml"],
              "hosts": {"pg-01": {"groups": ["pg_standby"], "probe": {"upgrades_pending": 0}}},
              "not_collected": [host, "pbs"], "not_collected_groups": {host: ["mgmt_control"], "pbs": ["pbs_servers"]}}
    series = os_patching.metrics(report, INVENTORY).splitlines()
    assert f'homelab_os_patch_host_parked{{job="os-patching",instance="{host}",class="admin-workstation"}} 1' in series
    assert not any(f'instance="{host}"' in s and "host_collected" in s for s in series), series
    assert 'homelab_os_patch_host_collected{job="os-patching",instance="pbs",class="proxmox-backup-server"} 0' in series
    assert 'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_parked"} 1' in series
    assert 'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_expected"} 1' in series
    # Not parked any more (the entry removed): missing again, as before.
    unparked = os_patching.metrics(report, INVENTORY, parked_hosts={}).splitlines()
    assert f'homelab_os_patch_host_collected{{job="os-patching",instance="{host}",class="admin-workstation"}} 0' in unparked
    # A parked host that answered: its series as any host's, marked parked, and named on stderr.
    answered = dict(report, hosts={**report["hosts"], host: {"groups": ["mgmt_control"], "probe": {"upgrades_pending": 1}}},
                    not_collected=["pbs"], not_collected_groups={"pbs": ["pbs_servers"]})
    series = os_patching.metrics(answered, INVENTORY).splitlines()
    assert f'homelab_os_patch_host_collected{{job="os-patching",instance="{host}",class="admin-workstation"}} 1' in series
    assert f'homelab_os_patch_host_parked{{job="os-patching",instance="{host}",class="admin-workstation"}} 1' in series
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "report.json"
        path.write_text(json.dumps(answered))
        run = subprocess.run([sys.executable, str(ROOT / "scripts/os-patching.py"), "metrics", str(path), "--out",
                              str(Path(directory) / "m.prom")], capture_output=True, text=True, check=False,
                             env=dict(os.environ, OS_PATCHING_METRICS_URL="off"))
        assert run.returncode == 0 and f"parked but answered (end its entry in services/parked-hosts.yaml, or stop it): {host}" in run.stderr, run.stderr
    # The alert: a host missing for days stops being missing at its first report as parked; another host stays missing.
    rules = _rules()
    observability = _observability()
    times = report_times(6)
    def daily(name, instance, value, until=None):
        return ({"__name__": f"homelab_os_patch_{name}", "job": "os-patching", "instance": instance, "class": "x"},
                [(t, float(value)) for t in times if until is None or t < until])
    parked_from = 4 * DAY
    series = [daily("host_collected", host, 0, until=parked_from), daily("host_collected", "pg-09", 0),
              ({"__name__": "homelab_os_patch_host_parked", "job": "os-patching", "instance": host, "class": "x"},
               [(t, 1.0) for t in times if t >= parked_from])]
    before = observability.firing(rules["OsPatchHostNotCollected"], series, parked_from - 3600)
    # Two hours after the first report that marks it parked: its 0s of days 2 and 3 are still within the rule's
    # windows, so only the parked series keeps it quiet (without it, it would fire until they age out, 60 hours).
    after = observability.firing(rules["OsPatchHostNotCollected"], series, parked_from + 11 * 3600)
    assert before == {(("class", "x"), ("instance", host), ("job", "os-patching")),
                      (("class", "x"), ("instance", "pg-09"), ("job", "os-patching"))}, before
    assert after == {(("class", "x"), ("instance", "pg-09"), ("job", "os-patching"))}, after


def test_pbs_report_login():
    """The report reaches the PBS guest as the unprivileged login the pbs role declares (#764), never as root: root's
    key is in the secret store only (make pbs-configure). The login: no password, no sudo, a key file it cannot change,
    the controller's key from the controller's address only, no terminal or forwarding."""
    pbs = load_ansible(INVENTORIES / "pbs.yml")["all"]["children"]["pbs_servers"]["hosts"]["pbs"]
    assert pbs["ansible_user"] == "{{ pbs_ansible_user | default('root') }}", pbs
    defaults = yaml.safe_load((ROOT / "ansible/roles/pbs/defaults/main.yml").read_text())
    play = load_ansible(PLAYBOOK)[0]
    assert play["vars"]["pbs_ansible_user"] == defaults["pbs_report_user"] == "os-patching"
    assert "pbs_ansible_user" not in (ROOT / "ansible/playbooks/configure-pbs.yml").read_text(), "pbs-configure stays root"
    assert defaults["pbs_report_key"] == "{{ lookup('ansible.builtin.file', playbook_dir ~ '/../../keys/mgmt-control-01.pub') }}"
    assert (ROOT / "keys/mgmt-control-01.pub").read_text().startswith("ssh-ed25519 ")
    # The address is derived from the workstation's declared range (NetBox's), not written: rendered as Ansible would.
    netbox = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    controller = next(r for r in netbox["ranges"] if r.get("role") == "agent-compute")
    assert controller["start"] == controller["end"], controller
    assert "services/netbox/inventory.yaml" in defaults["pbs_report_from"] and "192.168." not in defaults["pbs_report_from"]
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["from_yaml"] = yaml.safe_load
    rendered = env.from_string(defaults["pbs_report_from"]).render(
        playbook_dir=str(ROOT / "ansible/playbooks"),
        lookup=lambda kind, path: (Path(path).resolve().read_text() if kind == "ansible.builtin.file" else None))
    assert rendered == str([controller["start"]]), rendered
    text = (ROOT / "ansible/roles/pbs/defaults/main.yml").read_text()
    for said in ("any command as itself", "forced command", "Residual risk", "id_ed25519", "agent-compute-01", "operator's decision",
                 "make pbs-configure creates the account"):
        assert said in text, f"the role states what the login is: {said!r}"
    pbs_class = next(c for c in CLASSES if c["id"] == "proxmox-backup-server")
    assert "os-patching" in pbs_class["report_access"] and "not as root" in pbs_class["report_access"], pbs_class
    tasks = {t["name"]: t for t in yaml.safe_load((ROOT / "ansible/roles/pbs/tasks/main.yml").read_text())}
    user = tasks["Create the patch report's login"]["ansible.builtin.user"]
    assert user == {"name": "{{ pbs_report_user }}", "system": True, "shell": "/bin/sh",
                    "home": "/var/lib/{{ pbs_report_user }}", "create_home": True, "password": "!"}, user
    directory = tasks["Create the patch report login's SSH directory (root's)"]["ansible.builtin.file"]
    assert (directory["owner"], directory["group"], directory["mode"]) == ("root", "root", "0755")
    keys = tasks["Authorize the controller's key for the patch report, from the controller's address only"]["ansible.builtin.copy"]
    assert (keys["owner"], keys["group"], keys["mode"]) == ("root", "root", "0644")
    assert keys["content"] == "from=\"{{ pbs_report_from | join(',') }}\",restrict {{ pbs_report_key | trim }}\n", keys["content"]
    role = (ROOT / "ansible/roles/pbs/tasks/main.yml").read_text()
    assert "sudoers" not in role and "groups:" not in role, "the login gets no privilege"
    # The probe reads as any user (no become): the play has none, nor any task.
    assert all("become" not in p and all("become" not in t for t in p["tasks"]) for p in load_ansible(PLAYBOOK))


def test_static_classes():
    """The floor's static classes are exactly the classes of the hosts of the static inventories the report reads."""
    hosts, _ = static_inventories()
    classes = {os_patching.class_of(host, sorted(groups), INVENTORY)
               for name in ("ansible/inventories/proxmox-hosts.yml", "ansible/inventories/pbs.yml")
               for host, groups in hosts[name].items()}
    assert classes == set(os_patching.STATIC_CLASSES), classes
    default = re.search(r"^OS_PATCHING_INVENTORY \?= (.+)$", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert default.split() == ["-i", "ansible/inventories/netbox.yml", "-i", "ansible/inventories/proxmox-hosts.yml",
                               "-i", "ansible/inventories/pbs.yml"], default


def test_timer_units():
    """The daily timer, on the pattern of netbox-autosync: a oneshot user unit that reads the read-only NetBox token from
    the secret store when it runs (nothing in the file), pushes, and lets a partial report succeed."""
    import configparser

    def unit(path):
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read_string((ROOT / path).read_text())
        return parser

    service, timer = unit("services/os-patching/os-patching-report.service"), unit("services/os-patching/os-patching-report.timer")
    pattern = unit("services/netbox/autosync/netbox-autosync.service")
    assert dict(service["Service"]) == {
        "Type": "oneshot", "WorkingDirectory": "@REPOSITORY@", "Environment": "PATH=@PATH@",
        "ExecStart": "/bin/bash -c 'scripts/secrets.py run /netbox -- make --no-print-directory os-patching-report "
                     "OS_PATCHING_ARGS= OS_PATCHING_PUSH=yes OS_PATCHING_PARTIAL_OK=yes'",
        "UnsetEnvironment": "OS_PATCHING_ARGS OS_PATCHING_INVENTORY OS_PATCHING_DIR OS_PATCHING_METRICS_URL "
                            "OS_PATCHING_TIMER_APPROVED MAKEFLAGS GNUMAKEFLAGS MAKEFILES MAKEOVERRIDES "
                            "ANSIBLE_CONFIG ANSIBLE_BECOME",
        "TimeoutStartSec": "20min"}
    # Exact: every variable the recipe reads is on the command line, cleared, or fixed with := (an environment value
    # never overrides a := assignment); make's own flags, which can carry assignments, are cleared.
    makefile = (ROOT / "Makefile").read_text()
    report_recipe = makefile.split("\nos-patching-report:\n")[1].split("\n\n")[0]
    pinned = set(re.findall(r"(\w+)=", service["Service"]["ExecStart"].split("os-patching-report", 1)[1]))
    cleared = set(service["Service"]["UnsetEnvironment"].split())
    for name in set(re.findall(r"\$\((\w+)\)", report_recipe)) - {"CURDIR", "MAKE"}:
        fixed = re.search(rf"^{name} :=", makefile, re.M)
        assert name in pinned | cleared or fixed, f"{name}: the user manager's environment could set it"
    assert {"MAKEFLAGS", "MAKEOVERRIDES"} <= cleared and "OS_PATCHING_METRICS_URL" in cleared
    assert {"ANSIBLE_CONFIG", "ANSIBLE_BECOME"} <= cleared, "another configuration file or become would change what the run does"
    assert {k: pattern["Service"][k] for k in ("Type", "WorkingDirectory", "Environment")} == {
        k: service["Service"][k] for k in ("Type", "WorkingDirectory", "Environment")}
    # Its freshness is its own push: job-success-metric.py would feed AutomationJobStale, which wants 30 minutes.
    assert "ExecStartPost" not in service["Service"]
    assert service["Unit"]["After"] == "network-online.target"
    assert dict(timer["Timer"]) == {"OnCalendar": "*-*-* 09:00:00", "RandomizedDelaySec": "15min", "Persistent": "true"}
    assert dict(timer["Install"]) == {"WantedBy": "timers.target"}
    text = (ROOT / "services/os-patching/os-patching-report.service").read_text()
    assert not re.search(r"(?i)token\s*=|password|secret=|https?://", text), "no credential or address in the unit"
    recipe = makefile.split("\nos-patching-report-install:\n")[1].split("\n\n")[0]
    assert 'test "$(OS_PATCHING_TIMER_APPROVED)" = yes' in recipe
    assert "s#@REPOSITORY@#$(CURDIR)#g" in recipe and "s#@PATH@#" in recipe and "command -v phase" in recipe
    assert "install -m 0644 services/os-patching/os-patching-report.timer" in recipe
    assert 'install -m 0644 "$(HOME)/.config/systemd/user/os-patching-report.service.new" "$(HOME)/.config/systemd/user/os-patching-report.service"' in recipe, \
        "the rendered unit gets its mode from install, not from the caller's umask (0664 seen on 2026-12-08)"
    assert "/dev/stdin" not in recipe, "uutils install (Ubuntu 26) cannot read /dev/stdin: the timer was not reinstalled on 2026-12-13"
    assert "systemctl --user enable --now os-patching-report.timer" in recipe and 'loginctl enable-linger "$(USER)"' in recipe
    assert "secrets.py" not in recipe and "TOKEN" not in recipe
    # systemd reads the rendered unit (when systemd-analyze is here; system mode, which needs no user manager): no
    # unknown key, no syntax error. A unit with an unknown key shows the check sees one.
    analyze = shutil.which("systemd-analyze")
    if not analyze:
        print("SKIPPED unit verification: no systemd-analyze")
        return
    with tempfile.TemporaryDirectory() as directory:

        def problems(name, content):
            path = Path(directory) / name
            path.write_text(content)
            result = subprocess.run([analyze, "verify", str(path)], capture_output=True, text=True, timeout=60, check=False)
            return [l for l in result.stderr.splitlines() if re.search(r"Unknown key|Unknown section|Invalid|Failed to parse|Missing", l)]

        assert problems("bogus.service", "[Service]\nType=oneshot\nNoSuchKey=1\nExecStart=/bin/true\n"), "the check sees nothing"
        found = problems("os-patching-report.service", text.replace("@REPOSITORY@", str(ROOT)).replace("@PATH@", "/usr/bin:/bin"))
        assert not found, found


def test_playbook_read_only():
    plays = load_ansible(PLAYBOOK)
    allowed_remote = {"ansible.builtin.setup", "ansible.builtin.command", "ansible.builtin.meta"}
    allowed_local = {"ansible.builtin.set_fact", "ansible.builtin.file", "ansible.builtin.copy"}
    for play in plays:
        local = play["hosts"] == "localhost"
        assert "become" not in play, f"{play['name']}: no become (every read works as the login user)"
        for task in play["tasks"]:
            assert "become" not in task, f"{task['name']}: no become"
            module = next(k for k in task if k.startswith("ansible."))
            assert module in (allowed_local if local else allowed_remote), f"{play['name']}: {module} not allowed"
            if module == "ansible.builtin.meta":  # only the parked hosts' end, before anything reaches a host
                assert task[module] == "end_host" and "parked" in task["when"] and task is play["tasks"][0], task
            if module == "ansible.builtin.command":
                assert task.get("changed_when") is False and task.get("check_mode") is False
                assert task[module]["argv"][1:3] == ["-I", "-c"] and "ansible_python_interpreter" in task[module]["argv"][0]
            if module in ("ansible.builtin.file", "ansible.builtin.copy"):
                assert "os_patching_dir" in json.dumps(task[module]), "the controller play writes only its report"
    remote = plays[0]["hosts"]
    for excluded in ("home_assistant", "windows", "disposable"):
        assert f"!{excluded}" in remote
    source = PROBE.read_text()
    for forbidden in (r"apt-get\", \"(update|upgrade|install|remove)", r"\"apt\"", r"open\([^)]*['\"][wa]",
                      r"systemctl", r"reboot\"", r"os\.(remove|unlink|rename|replace|makedirs|mkdir|chmod)", r"shutil"):
        assert not re.search(forbidden, source), f"probe: {forbidden}"
    assert '"apt-get", "-s"' in source
    assert '"Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache="' in source, "apt writes no cache file, even as root"
    assert 'ctime("/boot/vmlinuz-"' in source, "the kernel's install time is the inode's change time, not dpkg's mtime"


def test_probe_version_key():
    namespace = {}
    head = PROBE.read_text().rsplit("\nmain()", 1)[0]
    exec(compile(head, str(PROBE), "exec"), namespace)  # noqa: S102 - the repository's own probe, without main()
    key = namespace["_version_key"]
    names = ["6.8.12-4-pve", "6.8.12-rc1-pve", "6.14.8-2-bpo12-pve", "7.0.14-29-pve", "7.0.14-28-pve", "6.8.12"]
    max(names + ["foo", "vmlinuz-old"], key=key)  # mixed parts never raise
    assert max(names, key=key) == "7.0.14-29-pve"
    assert sorted(["6.8.a", "6.8.12"], key=key) == ["6.8.12", "6.8.a"]


def test_probe_runs_here():
    if not sys.platform.startswith("linux"):
        print("SKIPPED probe: not Linux")
        return
    result = subprocess.run([sys.executable, "-I", "-c", PROBE.read_text()], capture_output=True, text=True,
                            timeout=600, check=True)
    probe = json.loads(result.stdout)
    for key in ("upgrades_pending", "security_upgrades_pending", "reboot_required", "kernel",
                "unattended_upgrades_enabled", "last_upgrade_timestamp", "package_lists_timestamp"):
        assert key in probe, key
    assert isinstance(probe["reboot_required"], bool)
    assert probe["kernel"]["running"] == os.uname().release
    if probe["upgrades_pending"] is not None:
        assert 0 <= probe["security_upgrades_pending"] <= probe["upgrades_pending"]


def test_playbook_runs_here():
    playbook = ROOT / ".venv/bin/ansible-playbook"
    if not playbook.exists():
        print("SKIPPED playbook run: no .venv/bin/ansible-playbook")
        return
    # The probe runs with the interpreter the inventory names, as on a real host: here this test's own.
    with tempfile.TemporaryDirectory() as directory:
        inventory = Path(directory) / "hosts.yml"
        inventory.write_text(yaml.safe_dump({"all": {"children": {"dns": {"hosts": {"probe-here": {
            "ansible_connection": "local", "ansible_python_interpreter": sys.executable, "ansible_become": False}}}}}}))
        out = Path(directory) / "out"
        env = dict(os.environ, ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"), ANSIBLE_NOCOLOR="1")
        result = subprocess.run([str(playbook), "-i", str(inventory), str(PLAYBOOK), "-e",
                                 f"os_patching_report_dir={out}"], capture_output=True, text=True, env=env,
                                timeout=600, check=False, cwd=ROOT)
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        report = json.loads((out / "report.json").read_text())
        assert oct((out / "report.json").stat().st_mode & 0o777) == "0o600"
        if "probe-here" in report["hosts"]:
            assert report["hosts"]["probe-here"]["groups"] == ["dns"]
            assert os_patching.class_of("probe-here", ["dns"], INVENTORY) == "debian-service-vms"
            text = os_patching.metrics(report, INVENTORY)
            assert 'instance="probe-here",class="debian-service-vms"' in text
        else:
            assert report["not_collected"] == ["probe-here"], report  # not an apt host
        assert report["sources"] == ["hosts.yml"] and report["limit"] == ""
        # Through the Make target, with the real ansible-playbook: a source no plugin parses beside the good one is
        # fatal (without the setting it is a warning and the run goes on with the good source).
        broken = Path(directory) / "broken.yml"
        broken.write_text("plugin: no.such.collection.inventory\n")
        result = reaper.run(["make", "--no-print-directory", "os-patching-report", f"OS_PATCHING_INVENTORY=-i {inventory} -i {broken}",
                             f"OS_PATCHING_DIR={out}", "OS_PATCHING_PUSH=", "OS_PATCHING_PARTIAL_OK=yes"],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=600, check=False)
        assert result.returncode != 0 and "No report written" in result.stderr, result.stdout[-2000:] + result.stderr[-2000:]
        assert "Failed to parse" in result.stdout + result.stderr and not (out / "report.json").exists()
        warned = subprocess.run([str(playbook), "-i", str(inventory), "-i", str(broken), str(PLAYBOOK), "--list-hosts"],
                                capture_output=True, text=True, env=env, timeout=300, check=False, cwd=ROOT)
        assert warned.returncode == 0 and "Failed to parse" in warned.stdout + warned.stderr, "the default only warns"


FAKE_ANSIBLE = """#!/bin/sh
# Stand-in for ansible-playbook: writes a report into the directory passed with -e, then exits with $FAKE_RC. With
# FAKE_UNPARSED=yes an inventory source cannot be parsed: as ansible-core 2.21, fatal (exit 1, nothing run) when
# ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED is true, else a warning and the report of the other sources.
for arg in "$@"; do case "$arg" in os_patching_report_dir=*) dir="${arg#os_patching_report_dir=}";; esac; done
if [ "$FAKE_UNPARSED" = yes ]; then
  echo "[WARNING]: Failed to parse inventory with 'auto' plugin" >&2
  case "$ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED" in True|true|yes|1) exit 1;; esac
fi
if [ "$FAKE_WRITE" = yes ]; then mkdir -p "$dir"; printf '%s' "$FAKE_REPORT" > "$dir/report.json"; fi
exit "$FAKE_RC"
"""


def lead_report(hosts=None):
    """The lead's report of 2026-12-08 in the report's shape: 16 collected (15 named in the lead's brief, the
    sixteenth assumed ci-runner-01), 5 that did not answer, all three sources."""
    groups = {**{h: [g] for h, g in (("deploy-runner-01", "deploy_runner"), ("dns-02", "dns"), ("infra-identity-01", "authentik"),
                                      ("infra-observability-01", "observability"), ("mgmt-secrets-01", "phase"),
                                      ("storage-01", "storage"), ("ci-runner-01", "ci_runner"), ("mgmt-control-01", "mgmt_control"))},
              **{h: ["k3s_cluster"] for h in ("k3s-server-01", "k3s-server-03")}, **{h: ["postgresql"] for h in ("pg-02", "pg-03")},
              **{h: ["proxmox_hosts"] for h in PROXMOX}}
    missing = {"pbs": ["pbs_servers"], "pve-core": ["proxmox_hosts"], "dns-01": ["dns"], "k3s-server-02": ["k3s_cluster"],
               "pg-01": ["postgresql"]}
    chosen = groups if hosts is None else {h: groups[h] for h in hosts}
    return {"collected_at": 1800000000, "limit": "", "sources": ["netbox.yml", "proxmox-hosts.yml", "pbs.yml"],
            "hosts": {h: {"groups": g, "probe": {"upgrades_pending": 1, "security_upgrades_pending": 0}} for h, g in chosen.items()},
            "not_collected": sorted(missing), "not_collected_groups": missing}


def test_make_target_keeps_metrics_and_exit_code():
    """Without OS_PATCHING_PARTIAL_OK (by hand): any failure fails, metrics of the hosts that answered still written.
    With it (the timer): exit 2 or 4 with a report is a partial report and succeeds; no report, a failed push or any
    other ansible-playbook code fails, and a failed push is never hidden behind a partial report."""
    python = ROOT / ".venv/bin/python"
    if not shutil.which("make") or not python.exists():
        print("SKIPPED make target: no make or no .venv/bin/python")
        return
    report = json.dumps({"collected_at": 1800000000, "limit": "", "hosts": {"k3s-server-01": {"groups": ["k3s_cluster"], "probe": {
        "upgrades_pending": 3, "security_upgrades_pending": 1}}}, "not_collected": ["pbs"], "not_collected_groups": {"pbs": ["pbs_servers"]}})
    with tempfile.TemporaryDirectory() as directory:
        fake = Path(directory) / "ansible-playbook"
        fake.write_text(FAKE_ANSIBLE)
        fake.chmod(0o755)
        out = Path(directory) / "out"

        def run(rc, write, partial="", push="", given=None, unparsed=""):
            # A push that cannot succeed offline: a file URL to nothing (urllib raises, as for a refused connection).
            env = {"PATH": os.environ["PATH"], "HOME": directory, "FAKE_RC": str(rc), "FAKE_WRITE": write,
                   "FAKE_REPORT": json.dumps(given) if given else report, "FAKE_UNPARSED": unparsed,
                   "OS_PATCHING_METRICS_URL": f"file://{directory}/no-such-import-api"}
            return reaper.run(["make", "--no-print-directory", "os-patching-report", f"ANSIBLE={fake}",
                               "OS_PATCHING_INVENTORY=-i none.yml", f"OS_PATCHING_DIR={out}", f"OS_PATCHING_PUSH={push}",
                               f"OS_PATCHING_PARTIAL_OK={partial}"],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)

        result = run(4, "yes")  # one host unreachable: ansible-playbook exits 4 after writing the report
        assert result.returncode != 0 and "Error 4" in result.stderr, (result.returncode, result.stderr)
        metrics = (out / "metrics.prom").read_text()
        assert 'homelab_os_patch_upgrades_pending{job="os-patching",instance="k3s-server-01",class="k3s-servers"} 3' in metrics
        assert 'homelab_os_patch_host_collected{job="os-patching",instance="pbs",class="proxmox-backup-server"} 0' in metrics

        result = run(2, "no")  # every host failed, no report: the old one is not turned into metrics
        assert result.returncode != 0 and not (out / "report.json").exists() and not (out / "metrics.prom").exists()
        assert "No report written" in result.stderr

        result = run(0, "yes")
        assert result.returncode == 0, result.stderr
        assert (out / "metrics.prom").exists()

        result = run(0, "yes", push="yes")  # by hand, the push failed: fails with the reason, the file is kept
        assert result.returncode != 0 and "failed" in result.stderr and (out / "metrics.prom").exists(), result.stderr

        # The timer's rule: (ansible-playbook's code, report written, push) -> the unit succeeds.
        cases = {(0, "yes", ""): True, (2, "yes", ""): True, (4, "yes", ""): True,
                 (2, "no", ""): False, (4, "no", ""): False, (0, "no", ""): False,
                 (1, "yes", ""): False, (3, "yes", ""): False, (5, "yes", ""): False, (99, "yes", ""): False, (250, "yes", ""): False,
                 (0, "yes", "yes"): False, (2, "yes", "yes"): False, (4, "yes", "yes"): False}
        for (rc, write, push), succeeds in cases.items():
            result = run(rc, write, partial="yes", push=push)
            assert (result.returncode == 0) == succeeds, (rc, write, push, result.returncode, result.stderr)
            if succeeds and rc:
                assert f"Partial report: ansible-playbook exited {rc}" in result.stderr
            if not succeeds and rc not in (0, 2, 4):
                assert f"Error {rc}" in result.stderr, (rc, result.stderr)
            if push and write == "yes":
                assert "failed" in result.stderr and (out / "metrics.prom").exists(), result.stderr

        # Today's partial result (16 collected, 5 did not answer: exit 2 or 4) is a report; the timer succeeds.
        for rc in (2, 4):
            result = run(rc, "yes", partial="yes", given=lead_report())
            assert result.returncode == 0, result.stderr
            metrics = (out / "metrics.prom").read_text()
            assert 'homelab_os_patch_report_hosts{job="os-patching",state="collected"} 16' in metrics
            assert 'homelab_os_patch_report_hosts{job="os-patching",state="not_collected_expected"} 5' in metrics
        # NetBox's source cannot be parsed: fatal (the recipe exports the setting), no report, the unit fails.
        for partial in ("yes", ""):
            result = run(0, "yes", partial=partial, given=lead_report(PROXMOX), unparsed="yes")
            assert result.returncode != 0 and not (out / "report.json").exists() and "No report written" in result.stderr, result.stderr
        # Zero hosts collected (SSH broken in the unit: every host unreachable, exit 4): fails, no freshness written.
        result = run(4, "yes", partial="yes", given=lead_report([]))
        assert result.returncode != 0 and "Error 3" in result.stderr and "no host collected" in result.stderr, (result.returncode, result.stderr)
        assert "report_timestamp" not in (out / "metrics.prom").read_text()
        # NetBox parsed but returned no host: only the static sources' hosts collected. Fails, no freshness, no 0.
        result = run(0, "yes", partial="yes", given=lead_report(PROXMOX))
        assert result.returncode != 0 and "Error 3" in result.stderr and "NetBox" in result.stderr, (result.returncode, result.stderr)
        metrics = (out / "metrics.prom").read_text()
        assert "report_timestamp" not in metrics and 'instance="pve-lab"' in metrics
        assert not [l for l in metrics.splitlines() if l.startswith("homelab_os_patch_host_collected") and l.endswith(" 0")]
        result = run(0, "yes", given=lead_report(PROXMOX))  # by hand too
        assert result.returncode != 0 and "Error 3" in result.stderr, result.stderr


def _observability():
    spec = importlib.util.spec_from_file_location("observability_rules", ROOT / "tests/observability.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Today's state as the lead read it on 2026-12-08 (all hosts, no push): every collected Debian VM upgraded today with
# automatic updates; ten of them need a reboot (a newer kernel installed); the four reachable Proxmox nodes have 3 or 4
# security upgrades pending and no unattended-upgrades; the workstation has 63 pending, none for security; pbs (stopped),
# pve-core (down, hardware) and its three guests gave no result.
REBOOT = {"deploy-runner-01": "debian-service-vms", "dns-02": "debian-service-vms", "infra-identity-01": "debian-service-vms",
          "infra-observability-01": "debian-service-vms", "mgmt-secrets-01": "debian-service-vms", "storage-01": "debian-service-vms",
          "k3s-server-01": "k3s-servers", "k3s-server-03": "k3s-servers", "pg-02": "postgresql-members", "pg-03": "postgresql-members"}
PROXMOX = ("pve-management", "pve-infra", "pve-lab", "pve-compute")
MISSING = {"pbs": "proxmox-backup-server", "pve-core": "proxmox-ve", "dns-01": "debian-service-vms",
           "k3s-server-02": "k3s-servers", "pg-01": "postgresql-members"}
DAY = 86400
# The timer: 09:00 plus up to 15 minutes; yesterday 09:01, today 09:14, alternating (the reviewer's case).
JITTER = (60, 14 * 60)


def report_times(days, missed=(), stop=None):
    """The report times of `days` days (day 0 is the first report), the timer's delay alternating, none on a missed day."""
    return [d * DAY + 9 * 3600 + JITTER[d % 2] for d in range(days) if d not in missed and (stop is None or d < stop)]


def todays_state(days, missed=(), stop=None, rebooted=None, back=None):
    """The series of daily reports that all read today's state. `rebooted` (host, day): its reboot reported from that
    day; `back` (host, day): the host answers again from that day."""
    times = report_times(days, missed, stop)
    series = []

    def daily(measure, host, klass, value):
        labels = {"__name__": f"homelab_os_patch_{measure}", "job": "os-patching", "instance": host, "class": klass}
        samples = [(t, float(value(t) if callable(value) else value)) for t in times]
        samples = [(t, v) for t, v in samples if v == v]  # NaN: not pushed at that report
        if samples:
            series.append((labels, samples))

    def after(host, change):
        return lambda t: change is not None and change[0] == host and t >= change[1] * DAY

    since = float(9 * 3600 + JITTER[0])  # the need began at the first report (the lead's day)
    hosts = {**{h: (c, 0, 1, True) for h, c in REBOOT.items()}, **{h: ("proxmox-ve", 3, 0, False) for h in PROXMOX},
             "mgmt-control-01": ("admin-workstation", 0, 1, False), "ci-runner-01": ("debian-service-vms", 0, 1, False)}
    for host, (klass, security, automatic, reboot) in hosts.items():
        done = after(host, rebooted)
        daily("host_collected", host, klass, 1)
        daily("security_upgrades_pending", host, klass, security)
        daily("unattended_upgrades_enabled", host, klass, automatic)
        daily("upgrades_pending", host, klass, 1)
        daily("reboot_required", host, klass, lambda t, r=reboot, d=done: 0 if d(t) else int(r))
        daily("collected_timestamp_seconds", host, klass, lambda t: t)
        if reboot:
            daily("reboot_required_since_timestamp_seconds", host, klass, lambda t, d=done: float("nan") if d(t) else since)
    for host, klass in MISSING.items():
        answered = after(host, back)
        daily("host_collected", host, klass, lambda t, a=answered: 1 if a(t) else 0)
        daily("upgrades_pending", host, klass, lambda t, a=answered: 2 if a(t) else float("nan"))
        daily("collected_timestamp_seconds", host, klass, lambda t, a=answered: t if a(t) else float("nan"))
    series.append(({"__name__": "homelab_os_patch_report_timestamp_seconds", "job": "os-patching"}, [(t, float(t)) for t in times]))
    return series


def _rules():
    return {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
            if g["name"] == "os-patching" for r in g["rules"]}


def simulate(series, rules, end, step=300):
    """vmalert over [0, end], every `step` seconds: per rule, the firing label sets at each day's 23:00 and every
    resolution (a firing alert no longer active), as (rule, key, time)."""
    observability = _observability()
    days, resolved = {}, []
    for name, rule in rules.items():
        query, wait = observability.PromQL(rule["expr"]), observability.duration(rule["for"])
        since, firing = {}, set()
        for at in range(0, end + 1, step):
            active = {observability.PromQL.key(labels, None) for labels, _ in query.evaluate(series, at)}
            for key in list(since):
                if key not in active:
                    if key in firing:
                        resolved.append((name, dict(key).get("instance") or dict(key).get("class") or "", at))
                        firing.discard(key)
                    del since[key]
            for key in active:
                since.setdefault(key, at)
                if at - since[key] >= wait:
                    firing.add(key)
            if at % DAY == 23 * 3600:
                days.setdefault(at // DAY, {})[name] = sorted(dict(k).get("instance") or dict(k).get("class") or "" for k in firing)
    return days, resolved


def counts(day):
    return {name: len(keys) for name, keys in day.items() if keys}


def test_alerts_on_todays_state():
    """Today's state, unchanged, through 16 days of daily reports at 09:00 plus the timer's delay, evaluated every 5
    minutes (between yesterday's 09:01 and today's 09:14 too): day 1 nothing; day 3 the five hosts that gave no result;
    day 8 and the four Proxmox nodes; day 15 and the ten VMs waiting for a reboot as three alerts, one per class.
    Nothing resolves and fires again, with or without a day missed."""
    rules = _rules()
    days, resolved = simulate(todays_state(16), rules, 16 * DAY - 1)
    assert not resolved, resolved
    assert counts(days[0]) == {}, days[0]
    assert counts(days[2]) == {"OsPatchHostNotCollected": 5} and days[2]["OsPatchHostNotCollected"] == sorted(MISSING), days[2]
    assert counts(days[7]) == {"OsPatchHostNotCollected": 5, "OsPatchSecurityPendingWithoutAutomaticUpdates": 4}, days[7]
    assert days[7]["OsPatchSecurityPendingWithoutAutomaticUpdates"] == sorted(PROXMOX)
    assert counts(days[13]) == counts(days[7]), "13 days and 14 hours: not yet"
    assert counts(days[14]) == {"OsPatchHostNotCollected": 5, "OsPatchSecurityPendingWithoutAutomaticUpdates": 4,
                                "OsPatchRebootPendingLong": 3}, days[14]
    assert days[14]["OsPatchRebootPendingLong"] == ["debian-service-vms", "k3s-servers", "postgresql-members"]
    assert all(rules[n]["labels"]["severity"] == "warning" for n in rules), "no critical: the ten VMs do not page"
    assert counts(days[1]) == {} and counts(days[6]) == {"OsPatchHostNotCollected": 5}
    print("today's state: alerts on day 1, 3, 8, 15: " + ", ".join(str(sum(counts(days[d]).values())) for d in (0, 2, 7, 14))
          + f" (messages a day: {', '.join(str(len(counts(days[d]))) for d in (0, 2, 7, 14))}); none resolves and fires again")

    # One day without a report (day 9, the workstation off): only the stale rule fires, once, until the next report.
    days, resolved = simulate(todays_state(16, missed=(9,)), rules, 16 * DAY - 1)
    assert [r[:2] for r in resolved] == [("OsPatchReportStale", "")], resolved
    assert 10 * DAY + 9 * 3600 <= resolved[0][2] <= 10 * DAY + 9 * 3600 + 20 * 60, resolved
    assert days[9]["OsPatchReportStale"] == [""] and "OsPatchReportStale" not in counts(days[10])
    assert counts(days[15]) == {"OsPatchHostNotCollected": 5, "OsPatchSecurityPendingWithoutAutomaticUpdates": 4,
                                "OsPatchRebootPendingLong": 3}, days[15]
    assert {n: v for n, v in counts(days[9]).items() if n != "OsPatchReportStale"} == counts(days[8]), "the others hold"

    # The report stops: stale 36 hours after the last one, not before; never installed is stale too.
    stopped = todays_state(8, stop=5)
    observability = _observability()
    last = report_times(5)[-1]
    assert not observability.firing(rules["OsPatchReportStale"], stopped, last + 36 * 3600)
    assert observability.firing(rules["OsPatchReportStale"], stopped, last + 37 * 3600 + 60)
    assert observability.firing(rules["OsPatchReportStale"], [], 6 * DAY)

    # A host that answers again leaves at its report; a reboot ends its part of the class alert at its report.
    days, resolved = simulate(todays_state(17, back=("pbs", 16), rebooted=("pg-02", 15)), rules, 17 * DAY - 1)
    assert {(n, k) for n, k, _ in resolved} == {("OsPatchHostNotCollected", "pbs")}, resolved
    assert all(16 * DAY + 9 * 3600 <= t <= 16 * DAY + 9 * 3600 + 20 * 60 for _, _, t in resolved), resolved
    assert days[16]["OsPatchRebootPendingLong"] == ["debian-service-vms", "k3s-servers", "postgresql-members"], "pg-03 still waits"

    # Manual runs with push, hours apart, cannot raise OsPatchHostNotCollected for a host the timer collected yesterday.
    manual = todays_state(3)
    for labels, samples in manual:
        if labels["__name__"] == "homelab_os_patch_host_collected" and labels["instance"] == "pve-lab":
            samples[-1:] = [(samples[-1][0] + h * 3600, 0.0) for h in range(0, 4)]
    days, _ = simulate(manual, {"OsPatchHostNotCollected": rules["OsPatchHostNotCollected"]}, 3 * DAY - 1)
    assert "pve-lab" not in days[2]["OsPatchHostNotCollected"], days[2]


def test_dashboard_host_table():
    """The host table as the guide says: a host that stopped answering reads "not collected" with its value cells
    empty (Last collected excepted); Reboot pending for is empty once Reboot required is no."""
    observability = _observability()
    board = json.loads((ROOT / "services/observability/dashboards/Maintenance/os-patching.json").read_text())
    (table,) = [p for p in board["panels"] if p["type"] == "table"]
    names = {o["matcher"]["options"]: i for i, o in enumerate(table["fieldConfig"]["overrides"])}
    columns = dict(zip(["Collected", "OS", "Pending", "Security pending", "Reboot required", "Reboot pending for", "Kernel",
                        "Automatic updates", "Last upgrade", "Last collected"], [t["expr"] for t in table["targets"]]))
    assert set(names) <= set(columns)
    # pbs answered on day 0 and 1, then stopped; pg-02 was rebooted on day 2.
    series = todays_state(4, back=("pbs", 0), rebooted=("pg-02", 2))
    for labels, samples in series:
        if labels.get("instance") == "pbs" and labels["__name__"] == "homelab_os_patch_host_collected":
            samples[:] = [(t, 1.0 if t < 2 * DAY else 0.0) for t, _ in samples]
        if labels.get("instance") == "pbs" and labels["__name__"] != "homelab_os_patch_host_collected":
            samples[:] = [(t, v) for t, v in samples if t < 2 * DAY]
    at = 3 * DAY + 12 * 3600

    def cell(column, host):
        expr = columns[column].replace('class=~"$class"', 'class=~".+"')
        values = [v for labels, v in observability.PromQL(expr).evaluate(series, at) if labels.get("instance") == host]
        return values[0] if values else None

    assert cell("Collected", "pbs") == 0 and cell("Pending", "pbs") is None and cell("Last upgrade", "pbs") is None
    assert cell("Last collected", "pbs") is not None, "when it last answered"
    assert cell("Collected", "pve-core") == 0 and cell("Pending", "pve-core") is None
    assert cell("Reboot required", "pg-02") == 0 and cell("Reboot pending for", "pg-02") is None
    assert cell("Reboot required", "pg-03") == 1 and cell("Reboot pending for", "pg-03") > 3 * DAY
    assert cell("Pending", "pve-lab") == 1 and cell("Security pending", "pve-lab") == 3


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"os-patching: {len(tests)} tests passed")
