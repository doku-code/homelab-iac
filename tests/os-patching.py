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
- the playbook and the probe are read-only (modules allowed per play, no apt action but a simulation); the probe runs
  here (it only reads) and prints the expected fields; the playbook runs here against this machine, unprivileged,
  and writes the report into a temporary directory.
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

import yaml

ROOT = Path(__file__).resolve().parents[1]
INVENTORIES = ROOT / "ansible/inventories"
PLAYBOOK = ROOT / "ansible/playbooks/report-os-patching.yml"
PROBE = ROOT / "ansible/playbooks/files/os-patching-probe.py"
FIELDS = ("id", "title", "os", "members", "mechanism", "source", "verified", "owner", "restarts", "window",
          "pending_reboot", "last_patch", "collected", "not_managed")

spec = importlib.util.spec_from_file_location("os_patching", ROOT / "scripts/os-patching.py")
os_patching = importlib.util.module_from_spec(spec)
spec.loader.exec_module(os_patching)
INVENTORY = os_patching.load()
CLASSES = INVENTORY["classes"]


def static_inventories():
    """file -> {host: set of its groups in that file}, and file -> set of groups, for the files without a plugin."""
    hosts, groups = {}, {}
    for path in sorted(INVENTORIES.glob("*.yml")):
        data = yaml.safe_load(path.read_text()) or {}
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
        for play in yaml.safe_load(path.read_text()) or []:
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
        for member in item["members"]:
            assert len(member) == 1 and next(iter(member)) in ("group", "host", "guests"), f"{item['id']}: {member}"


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


def test_guide_table_current():
    text = os_patching.GUIDE.read_text()
    assert text.count(os_patching.START) == 1 and text.count(os_patching.END) == 1
    assert text == os_patching.render_guide(text, INVENTORY), "run scripts/os-patching.py table"
    for item in CLASSES:
        assert item["title"] in text


def test_metrics_bounded():
    report = {"collected_at": 1800000000, "hosts": {
        "pg-01": {"groups": ["pg_standby"], "probe": {
            "upgrades_pending": 4, "security_upgrades_pending": 1, "reboot_required": True,
            "reboot_required_since_timestamp": 1799000000, "unattended_upgrades_enabled": False,
            "unattended_upgrades_last_success_timestamp": None, "last_upgrade_timestamp": 1798000000,
            "package_lists_timestamp": 1799900000, "kernel": {"running_is_newest": False}}},
        "edge-01": {"groups": ["edge"], "probe": {
            "upgrades_pending": 0, "security_upgrades_pending": 0, "reboot_required": False,
            "reboot_required_since_timestamp": None, "unattended_upgrades_enabled": False,
            "kernel": {"running_is_newest": None}}},
        "pve-core": {"groups": ["proxmox_hosts"], "probe": {"upgrades_pending": None}},
        "mystery": {"groups": ["nothing"], "probe": {"upgrades_pending": 2}},
    }}
    text = os_patching.metrics(report, INVENTORY)
    series = text.splitlines()
    assert len(series) == len(set(series))
    pattern = re.compile(r'^homelab_os_patch_[a-z_]+\{job="os-patching",instance="([a-z0-9-]+)",class="([a-z-]+)"\} (\d+)$')
    for line in series:
        assert pattern.match(line), line
    assert 'homelab_os_patch_reboot_required{job="os-patching",instance="pg-01",class="postgresql-members"} 1' in series
    assert 'homelab_os_patch_kernel_running_is_newest{job="os-patching",instance="pg-01",class="postgresql-members"} 0' in series
    assert 'homelab_os_patch_security_upgrades_pending{job="os-patching",instance="pg-01",class="postgresql-members"} 1' in series
    assert not any("unattended_upgrades_last_success" in s and "pg-01" in s for s in series), "None is left out"
    assert not any("kernel_running_is_newest" in s and "edge-01" in s for s in series), "containers have no kernel series"
    assert [s for s in series if 'instance="pve-core"'in s] == [
        'homelab_os_patch_collected_timestamp_seconds{job="os-patching",instance="pve-core",class="proxmox-ve"} 1800000000']
    assert 'class="unclassified"' in text and 'instance="mystery"' in text
    # One series per host and measure: at most len(MEASURES) + 1 per host.
    for host in report["hosts"]:
        assert sum(f'instance="{host}"' in s for s in series) <= len(os_patching.MEASURES) + 1


def test_playbook_read_only():
    plays = yaml.safe_load(PLAYBOOK.read_text())
    allowed_remote = {"ansible.builtin.setup", "ansible.builtin.command"}
    allowed_local = {"ansible.builtin.set_fact", "ansible.builtin.file", "ansible.builtin.copy"}
    for play in plays:
        local = play["hosts"] == "localhost"
        for task in play["tasks"]:
            module = next(k for k in task if k.startswith("ansible."))
            assert module in (allowed_local if local else allowed_remote), f"{play['name']}: {module} not allowed"
            if module == "ansible.builtin.command":
                assert task.get("changed_when") is False and task.get("check_mode") is False
                assert task[module]["argv"][:3] == ["/usr/bin/python3", "-I", "-c"]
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
    if not playbook.exists() or not shutil.which("python3"):
        print("SKIPPED playbook run: no .venv/bin/ansible-playbook")
        return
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


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
    print(f"os-patching: {len(tests)} tests passed")
