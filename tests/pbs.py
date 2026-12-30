#!/usr/bin/env python3
"""Proxmox Backup Server (TASK-066), offline: the shared settings agree everywhere, the answer file selects only the
system disk, the role formats only an empty disk, the configuration helper and the cluster and restore scripts behave
on fakes (create, update, never remove, refuse), the coverage of every guest, and the Make gates. Nothing is contacted.
"""
import base64
import contextlib
import copy
import importlib.util
import io
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/pbs"
SETTINGS = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())
JOBS = yaml.safe_load((ROOT / "services/pbs/backup-jobs.yaml").read_text())
HASH = "$6$synthetic$" + "a" * 86  # the shape of a SHA-512 crypt string, not one of a real password
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISYNTHETICSYNTHETICSYNTHETICSYNTHETIC00 root@pbs.doku-lab.net (homelab-iac)"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def recipe(target):
    return re.search(rf"^{target}:.*?(?=^\S)", (ROOT / "Makefile").read_text() + "\nend:\n", re.M | re.S).group(0)


def settings():
    """One address, one name, one card: the VM file, the edge, DNS, NetBox and the inventory agree with pbs.yaml."""
    vm = yaml.safe_load((ROOT / "services/truenas/vms/pbs.yaml").read_text())
    (nic,) = [d for d in vm["devices"] if d["dtype"] == "NIC"]
    assert nic["mac"] == SETTINGS["mac"]
    # The installed VM declares no CD-ROM (#787); the guide's block for a reinstallation names the ISO of pbs.yaml.
    assert not [d for d in vm["devices"] if d["dtype"] == "CDROM"]
    guide = (ROOT / "docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md").read_text()
    (block,) = re.findall(r"```yaml\n(  - dtype: CDROM\n.*?)```", guide, re.S)
    (cdrom,) = yaml.safe_load(block)
    assert cdrom["path"] == SETTINGS["nas_iso_path"]
    address = SETTINGS["address"]
    assert ipaddress.ip_address(address) in ipaddress.ip_network("192.168.0.0/24") and SETTINGS["fqdn"] == "pbs.doku-lab.net"
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    assert edge["pbs"]["backend"] == f"https://{address}:8007" and edge["pbs"]["lan_only"] is True
    rewrites = {r["domain"]: r["answer"] for r in yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]}
    assert rewrites["pbs.doku-lab.net"] == "192.168.0.21", "served by the edge pair"
    netbox = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    (record,) = [v for v in netbox["virtual_machines"] if v["name"] == "pbs"]
    assert record["address"] == f"{address}/24" and (record["vcpus"], record["memory"]) == (vm["vcpus"], vm["memory"])
    inventory = yaml.safe_load((ROOT / "ansible/inventories/pbs.yml").read_text())
    assert inventory["all"]["children"]["pbs_servers"]["hosts"]["pbs"]["ansible_host"] == address
    assert JOBS["storage"]["server"] == address and JOBS["storage"]["datastore"] == SETTINGS["datastore"]
    (cluster_client,) = [c for c in SETTINGS["clients"] if c["name"] == JOBS["client"]]
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert JOBS["restore_test_storage"]["namespace"] == defaults["pbs_restore_test_namespace"] == cluster_client["namespace"] + "/restore-test"
    # The namespaces with a retention of their own: the declaration's storages and the role's prune jobs name the same
    # ones, all below the client's (its propagating ACL covers them: no ACL entry of their own).
    assert sorted(s["namespace"] for s in JOBS["storages"]) == sorted(e["namespace"] for e in defaults["pbs_namespace_prune"]) == ["doku-lab/k3s"]
    assert all(s["namespace"].startswith(cluster_client["namespace"] + "/") for s in JOBS["storages"])
    k3s_jobs = [j for j in JOBS["jobs"] if j["id"].startswith("pbs-k3s-weekly")]
    assert {j["storage"] for j in k3s_jobs} == {"pbs-k3s"} and {j.get("storage") for j in JOBS["jobs"] if j not in k3s_jobs} == {None}
    assert sorted(g["name"] for j in k3s_jobs for g in j["guests"]) == ["k3s-server-01", "k3s-server-02", "k3s-server-03"]
    etcd_members_alone(JOBS)
    # Unencrypted, declared (the operator's decision of 2026-12-26, #1040, ADR-024 amendment); the encrypted mode is
    # tested on a copy of the file that declares it (encrypted_jobs())
    assert "username" not in JOBS["storage"] and JOBS["storage"]["encrypted"] is False and "notifications" not in JOBS
    assert "192.168.0.10" in cluster_client["hosts"], "pve-management is a member of doku-lab: the cluster's identity covers it"
    names = [n for c in SETTINGS["clients"] for n in (c["store_as"], c["encryption_key_as"])] + [SETTINGS["encryption"]["master_pubkey_as"]]
    assert len(names) == len(set(names)) and all(re.fullmatch(r"PBS_[A-Z0-9_]+", n) for n in names)
    assert len({c["namespace"] for c in SETTINGS["clients"]}) == len(SETTINGS["clients"]), "one namespace per client"
    assert re.fullmatch(r"[0-9a-f]{64}", SETTINGS["iso"]["sha256"]) and SETTINGS["iso"]["url"].startswith("https://enterprise.proxmox.com/iso/")
    assert re.fullmatch(r"docker\.io/library/debian:13-slim@sha256:[0-9a-f]{64}", SETTINGS["assistant"]["image"])
    assert re.fullmatch(r"[0-9a-f]{64}", SETTINGS["assistant"]["keyring_sha256"])
    cards = (ROOT / "services/homepage/config/services.yaml").read_text()
    assert "id: pbs-service" in cards and '"pbs-service": "pbs"' in (ROOT / "services/homepage/config/custom.js").read_text()


def etcd_members_alone(document):
    """#1040: the members of one etcd cluster (the k3s servers; the shared PostgreSQL's VMs, which carry etcd, ADR-015)
    are never backed up together: each alone in a job, the jobs on the same days at least 40 minutes apart. Proxmox VE
    runs one job's guests of different nodes at once, so a job with two members would stall both."""
    clusters = {"k3s": {310, 311, 312}, "postgresql": {361, 362, 363}}

    def minutes(schedule):
        day, _, clock = schedule.rpartition(" ")
        hours, mins = clock.split(":")
        return day, int(hours) * 60 + int(mins)

    for name, members in clusters.items():
        jobs = [j for j in document["jobs"] if members & {g["vmid"] for g in j["guests"]}]
        assert all(len(j["guests"]) == 1 for j in jobs), f"{name}: an etcd member shares its job: {[j['id'] for j in jobs]}"
        assert sorted(g["vmid"] for j in jobs for g in j["guests"]) == sorted(members), name
        times = sorted(minutes(j["schedule"]) for j in jobs)
        assert len({day for day, _ in times}) == 1, f"{name}: the members' jobs run on different days"
        gaps = [b[1] - a[1] for a, b in zip(times, times[1:])]
        assert min(gaps) >= 40, f"{name}: members' jobs {gaps} minutes apart, at least 40"
    # the rule itself refuses a job holding two members, and two jobs at the same minute
    together = copy.deepcopy(document)
    together["jobs"][0]["guests"].append(together["jobs"][1]["guests"][0])
    for bad, words in ((together, "shares its job"),
                       (dict(document, jobs=[dict(j, schedule="00:00") if j["id"].startswith("pbs-postgresql") else j
                                             for j in document["jobs"]]), "minutes apart")):
        try:
            etcd_members_alone(bad)
        except AssertionError as error:
            assert words in str(error), (words, error)
        else:
            raise AssertionError(f"accepted: {words}")


def answer_file():
    iso = load("pbs_iso", "scripts/pbs-iso.py")
    text = iso.render_answer(SETTINGS, HASH, KEY)
    answer = tomllib.loads(text)
    g, net, disk = answer["global"], answer["network"], answer["disk-setup"]
    assert g["fqdn"] == "pbs.doku-lab.net" and g["root-password-hashed"] == HASH and g["root-ssh-keys"] == [KEY]
    assert "root-password" not in g, "only the hash is in the ISO"
    assert g["reboot-mode"] == "power-off", "the datastore disk is attached to a stopped VM"
    assert net == {"source": "from-answer", "cidr": "192.168.0.15/24", "gateway": "192.168.0.1", "dns": "192.168.0.20",
                   "filter": {"ID_NET_NAME_MAC": "enx00a098660015"}}
    # One source for the serial: the VM file's system disk (never the datastore's), no literal in the template.
    vm = yaml.safe_load((ROOT / "services/truenas/vms/pbs.yaml").read_text())
    system = [d for d in vm["devices"] if d["dtype"] == "DISK" and d.get("attach", "always") != "after-install"]
    datastore = [d for d in vm["devices"] if d["dtype"] == "DISK" and d.get("attach") == "after-install"]
    assert len(system) == len(datastore) == 1
    assert disk["filesystem"] == "ext4" and disk["filter"] == {"ID_SERIAL": system[0]["serial"]} and "disk-list" not in disk
    assert datastore[0]["serial"] not in text and answer["first-boot"]["source"] == "from-iso"
    # The reference's example matches the file's serial exactly, as the answer file does (no glob, no old value).
    reference = (ROOT / "docs/reference/external/proxmox-backup-server-4-2-unattended-installation-proxmox-ba.md").read_text()
    assert f"device-match disk ID_SERIAL='{system[0]['serial']}'`" in reference and "PBS-OS" not in reference
    template = (ROOT / "services/pbs/answer.toml.j2").read_text()
    assert 'filter.ID_SERIAL = "{{ pbs_system_serial }}"' in template and system[0]["serial"] not in template
    # Another serial in the file is what the answer file selects; a file without one, or with two system disks, or with
    # a serial udev would not keep as is, is refused.
    other = {**vm, "devices": [dict(system[0], serial="Ab3dE6gH")] + datastore}
    assert tomllib.loads(iso.render_answer(SETTINGS, HASH, KEY, other))["disk-setup"]["filter"] == {"ID_SERIAL": "Ab3dE6gH"}
    for devices in ([{k: v for k, v in system[0].items() if k != "serial"}] + datastore, system * 2 + datastore,
                    [dict(system[0], serial="A" * 21)], [dict(system[0], serial='x" y')], datastore,
                    [dict(system[0], serial="Ab3dE6gH-part1")] + datastore,
                    system + [dict(datastore[0], serial=system[0]["serial"])]):
        try:
            iso.render_answer(SETTINGS, HASH, KEY, {**vm, "devices": devices})
            raise AssertionError(f"accepted {devices}")
        except SystemExit as stop:
            assert stop.code == 1
    assert not [k for section in answer.values() for k in section if "_" in k], "kebab-case keys (snake_case is deprecated)"
    # Refusals: a clear password or a broken key line never reaches the file.
    for password_hash, key in (("clear-text-password", KEY), (HASH, 'ssh-ed25519 AAAA"; injected = "x'), (HASH, "not a key")):
        try:
            iso.render_answer(SETTINGS, password_hash, key)
            raise AssertionError("accepted")
        except SystemExit as stop:
            assert stop.code == 1
    script = iso.container_script(SETTINGS, "proxmox-backup-server_4.2-1.iso")
    assert f"{SETTINGS['assistant']['keyring_sha256']}  /usr/share/keyrings/proxmox-archive-keyring.gpg' | sha256sum -c" in script
    assert f"proxmox-auto-install-assistant={SETTINGS['assistant']['package_version']}" in script
    assert script.index("sha256sum -c") < script.index("apt-get install -y -qq --no-install-recommends proxmox-auto-install-assistant")
    assert "validate-answer /work/answer.toml" in script and "--fetch-from iso" in script and "--on-first-boot /work/first-boot.sh" in script
    source = (ROOT / "scripts/pbs-iso.py").read_text()
    assert '"-stdin"' in source and "PBS_ROOT_PASSWORD" in source and "print(os.environ" not in source
    first_boot = (ROOT / "services/pbs/first-boot.sh").read_text()
    assert first_boot.startswith("#!/bin/sh\n") and "ssh-keygen -lf" in first_boot
    # No display (#753): the fingerprints are read on the serial console. The first boot writes them, then enables the
    # login and starts it without waiting for the job (inside the boot transaction); the role keeps it enabled.
    commands = [line for line in first_boot.splitlines() if line and not line.startswith("#")]
    written = max(i for i, line in enumerate(commands) if "/etc/issue.d/ssh-host-keys.issue" in line)
    assert commands[written + 1:] == ["systemctl enable serial-getty@ttyS0.service",
                                      "systemctl restart --no-block serial-getty@ttyS0.service"], commands
    assert "--now" not in first_boot, "no synchronous start from a unit of the boot transaction"
    tasks = {task["name"]: task for task in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    assert tasks["Keep a login on the serial console"]["ansible.builtin.systemd_service"] == {
        "name": "serial-getty@ttyS0.service", "enabled": True, "state": "started"}


def identities_for(defaults, environment, **overrides):
    """identities.yml.j2 rendered as Ansible would, lookup('ansible.builtin.env', …) answered from `environment`."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.globals["lookup"] = lambda kind, name: environment.get(name, "") if kind == "ansible.builtin.env" else None
    env.filters["bool"] = lambda value: value in (True, "true", "True", "yes", 1)
    env.filters["combine"] = lambda a, b: {**a, **b}
    env.filters["to_json"] = json.dumps
    values = {**defaults, "pbs_datastore": "main", "pbs_exporter_token_lost": False, "pbs_clients": SETTINGS["clients"], **overrides}
    # Ansible renders the defaults' own templates lazily: the dashboard's rights name the datastore.
    values["pbs_dashboard_rights"] = [{k: env.from_string(v).render(**values) if isinstance(v, str) else v for k, v in right.items()}
                                      for right in values["pbs_dashboard_rights"]]
    return yaml.safe_load(env.from_string((ROLE / "templates/identities.yml.j2").read_text()).render(**values))


# What `lsblk -rnso NAME,TYPE <root device>` prints: on a PBS installed on LVM (the installer's ext4 layout: root is
# pbs/root on the third partition) and, observed 2026-12-05 on mgmt-control-01, on a plain partition.
LSBLK_PBS_LVM = "pbs-root lvm\nvda3 part\nvda disk\n"
LSBLK_PARTITION = "sda2 part\nsda disk\n"
FAKE_TOOLS = {
    "readlink": 'case "$2" in /dev/disk/by-id/*) echo "$FAKE_DISK";; /dev/mapper/pbs-root) echo /dev/dm-0;; *) echo "$2";; esac',
    "findmnt": 'echo "$FAKE_ROOT"',
    "blockdev": '[ -n "$FAKE_SIZE" ] && echo "$FAKE_SIZE"',
    "lsblk": '[ "$1" = -rnso ] && [ "$2" = NAME,TYPE ] || exit 9; printf "$FAKE_LSBLK"',
    "blkid": '[ "$1" = -p ] || exit 9; printf "%b" "$FAKE_BLKID_OUT"; printf "%b" "$FAKE_BLKID_ERR" >&2; exit "$FAKE_BLKID_RC"',
    "wipefs": 'case "$*" in *-a*|*--all*) exit 9;; esac; printf "%b" "$FAKE_WIPEFS"',
}


def datastore_disk():
    """files/datastore-disk.sh with fake tools fed real lsblk output: it never calls the system disk or a disk it
    could not probe empty, and only an agreeing pair of probes makes a disk "empty"."""
    import tempfile
    script = ROLE / "files/datastore-disk.sh"
    # The label is the role's own. An XFS label holds at most 12 bytes: mkfs.xfs refused the 13 of "pbs-datastore" on
    # the first live run (2026-12-08, nothing formatted), and the role now refuses such a label before it examines a disk.
    LABEL = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["pbs_datastore_label"]
    assert 0 < len(LABEL.encode()) <= 12, LABEL
    assert "Refuse a filesystem label the filesystem cannot hold" in (ROLE / "tasks/main.yml").read_text()
    with tempfile.TemporaryDirectory(prefix="pbs-disk-") as directory:
        for name, body in FAKE_TOOLS.items():
            path = Path(directory) / name
            path.write_text(f"#!/bin/bash\n{body}\n")
            path.chmod(0o755)

        def examine(**fake):
            env = {"PATH": f"{directory}:/usr/bin:/bin", "FAKE_DISK": "/dev/vdb", "FAKE_ROOT": "/dev/mapper/pbs-root",
                   "FAKE_SIZE": str(500 * 2**30), "FAKE_LSBLK": LSBLK_PBS_LVM, "FAKE_BLKID_OUT": "", "FAKE_BLKID_ERR": "",
                   "FAKE_BLKID_RC": "2", "FAKE_WIPEFS": "", **fake}
            result = subprocess.run(["bash", str(script), "/dev/disk/by-id/virtio-PBS-DATASTORE", LABEL, "xfs",
                                     str(500 * 2**30)], capture_output=True, text=True, env=env)
            return result.returncode, (json.loads(result.stdout) if result.returncode == 0 else result.stderr)

        assert examine() == (0, {"disk": "/dev/vdb", "bytes": 500 * 2**30, "state": "empty"})
        assert examine(FAKE_BLKID_RC="0", FAKE_BLKID_OUT="UUID=1\nTYPE=xfs\nLABEL=" + LABEL + "\n")[1]["state"] == "ours"
        for fake, message in (
                ({"FAKE_DISK": "/dev/vda"}, "is the system disk"),                            # LVM: the disk under pbs-root
                ({"FAKE_DISK": "/dev/sda", "FAKE_ROOT": "/dev/sda2", "FAKE_LSBLK": LSBLK_PARTITION}, "is the system disk"),
                ({"FAKE_LSBLK": ""}, "no disk found under the root filesystem"),
                ({"FAKE_SIZE": str(32 * 2**30)}, "not the datastore disk"),
                ({"FAKE_SIZE": str(600 * 2**30)}, "not the 536870912000 of the datastore zvol"),   # larger: wrong too
                ({"FAKE_SIZE": str(500 * 2**30 - 512)}, "not the datastore disk"),
                ({"FAKE_SIZE": ""}, "cannot be read"),
                ({"FAKE_BLKID_ERR": "blkid: /dev/vdb: Permission denied\n"}, "could not be probed"),  # exit 2 with an error
                ({"FAKE_BLKID_RC": "4"}, "could not be probed"),
                ({"FAKE_WIPEFS": "xfs\n"}, "though blkid found nothing"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "PTUUID=x\nPTTYPE=gpt\n"}, "already carries"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "TYPE=ext4\nLABEL=" + LABEL + "\n"}, "already carries"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "TYPE=xfs\nLABEL=other\n"}, "already carries")):
            code, text = examine(**fake)
            assert code == 1 and message in text and "nothing formatted" in text, (fake, code, text)
    # The tree form the first version parsed prints glyphs: never used again.
    code = "\n".join(line for line in script.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert "lsblk -nso NAME" not in code and "lsblk -rnso NAME,TYPE" in code


def role_values(defaults, vm=None, volsize=None):
    """The role's derived datastore values, rendered as Ansible renders them (native types), the two files answered
    from the repository or from the arguments."""
    from jinja2.nativetypes import NativeEnvironment
    env = NativeEnvironment(undefined=jinja2.StrictUndefined)
    files = {"services/truenas/vms/pbs.yaml": vm if vm is not None else yaml.safe_load((ROOT / "services/truenas/vms/pbs.yaml").read_text()),
             "services/truenas/storage.yaml": yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())}
    if volsize is not None:
        for dataset in files["services/truenas/storage.yaml"]["datasets"]:
            if dataset["name"] == "backup-pool/pbs-datastore":
                dataset["volsize"] = volsize
    env.globals["lookup"] = lambda kind, path: next(yaml.safe_dump(v) for k, v in files.items() if path.endswith("/../../" + k))
    env.filters["from_yaml"] = yaml.safe_load
    env.filters["regex_replace"] = lambda value, pattern, replacement="": re.sub(pattern, replacement, str(value))  # to_text

    def regex_search(value, pattern, *groups, ignorecase=False):
        """Ansible's regex_search with back-references: the list of those groups, None without a match."""
        found = re.search(pattern, str(value), re.I if ignorecase else 0)
        # Jinja alone reads the template's '\1' as chr(1); Ansible passes it on as written: both name group 1.
        index = [ord(g) if len(g) == 1 and ord(g) < 10 else int(g.lstrip("\\")) for g in groups]
        return None if found is None else [found.group(i) for i in index]
    env.filters["regex_search"] = regex_search
    values = {"playbook_dir": "ansible/playbooks"}
    names = ("pbs_vm", "pbs_storage", "pbs_datastore_devices", "pbs_datastore_serial", "pbs_datastore_disk",
             "pbs_datastore_zvols", "pbs_datastore_volsize", "pbs_datastore_size_pattern", "pbs_datastore_size_parts",
             "pbs_datastore_bytes")
    for name in names:
        values[name] = env.from_string(defaults[name]).render(values)
    return values


def identifies(defaults, conditions, vm=None, volsize=None):
    """The role's "Refuse a datastore disk the files do not identify" conditions, evaluated on the derived values."""
    values = role_values(defaults, vm=vm, volsize=volsize)
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.tests["match"] = lambda value, pattern, ignorecase=False: re.match(pattern, str(value), re.I if ignorecase else 0) is not None
    env.tests["search"] = lambda value, pattern: re.search(pattern, str(value)) is not None
    # Ansible passes a string literal's backslashes on as written ('\Z' stays \Z); plain jinja2 would read them as
    # escapes: doubled here, the stand-in sees what Ansible sees.
    return all(env.compile_expression(condition.replace("\\", "\\\\"))(**values) for condition in conditions)


def derive(defaults, identify, present, cases, stats):
    """Each case (a VM file, a volsize) rendered with the role's defaults, and the role's conditions on it: through
    ansible-playbook on localhost when Ansible is importable, else the jinja2 stand-ins. Returns the results per case,
    the presence condition per stat stand-in, and which engine ran."""
    try:
        import ansible  # noqa: F401
        from ansible.release import __version__
    except ImportError:
        results = {}
        for name, (vm, volsize) in cases.items():
            values = role_values(defaults, vm=vm, volsize=volsize)
            results[name] = {"disk": values["pbs_datastore_disk"], "bytes": int(values["pbs_datastore_bytes"]),
                             "zvols": [z["name"] for z in values["pbs_datastore_zvols"]],
                             "devices": len(values["pbs_datastore_devices"]),
                             "identify": identifies(defaults, identify, vm=vm, volsize=volsize)}
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        held = {name: bool(env.compile_expression(present)(pbs_disk=stat)) for name, stat in stats.items()}
        return results, held, "jinja2 stand-ins (Ansible is not importable here)"
    return derive_ansible(identify, present, cases, stats) + (f"ansible-playbook {__version__} on localhost",)


def derive_ansible(identify, present, cases, stats):
    """One ansible-playbook run on localhost: the defaults read the repository's two files through their own lookups
    (the playbook lies at playbook_dir/../.. of copies of them); each case then replaces pbs_vm and pbs_storage with
    set_fact (above include_vars) and the derived values follow; every result is written to a JSON file there."""
    import tempfile
    playbook_bin = Path(sys.executable).parent / "ansible-playbook"
    with tempfile.TemporaryDirectory(prefix="pbs-role-") as tmp:
        work = Path(tmp)
        (work / "ansible/playbooks").mkdir(parents=True)
        (work / "services/truenas/vms").mkdir(parents=True)
        for path in ("services/truenas/vms/pbs.yaml", "services/truenas/storage.yaml"):
            (work / path).write_text((ROOT / path).read_text())
        storage_doc = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
        items = []
        for index, (name, (vm, volsize)) in enumerate(cases.items()):
            storage = copy.deepcopy(storage_doc)
            if volsize is not None:
                for dataset in storage["datasets"]:
                    if dataset["name"] == "backup-pool/pbs-datastore":
                        dataset["volsize"] = volsize
            items.append({"name": name, "index": index, "vm": vm, "storage": storage})
        condition = " and ".join(f"({c})" for c in identify)
        values = ("{'disk': pbs_datastore_disk, 'bytes': pbs_datastore_bytes | int, "
                  "'zvols': pbs_datastore_zvols | map(attribute='name') | list, "
                  "'devices': pbs_datastore_devices | length, 'identify': (" + condition + ") | bool}")
        result = "{{ " + values + " | to_json }}"
        # set_fact runs on the controller (no module process per case); one copy writes every result at the end.
        (work / "ansible/playbooks/case.yml").write_text(json.dumps([
            {"ansible.builtin.set_fact": {"pbs_vm": "{{ item.vm }}", "pbs_storage": "{{ item.storage }}"}},
            {"ansible.builtin.set_fact": {"role_results": "{{ role_results | default({}) | combine({item.index | string: " + values + "}) }}"}}]))
        tasks = [{"ansible.builtin.include_vars": str(ROLE / "defaults/main.yml")},
                 {"ansible.builtin.copy": {"dest": str(work / "out-files.json"), "content": result, "mode": "0600"}}]
        for index, stat in enumerate(stats.values()):
            tasks.append({"ansible.builtin.set_fact": {"pbs_disk": stat}})
            tasks.append({"ansible.builtin.set_fact": {f"held_{index}": "{{ " + present + " }}"}})
        held = "{{ {" + ", ".join(f"{json.dumps(n)}: held_{i} | bool" for i, n in enumerate(stats)) + "} | to_json }}"
        tasks.append({"ansible.builtin.copy": {"dest": str(work / "out-stats.json"), "content": held, "mode": "0600"}})
        tasks.append({"ansible.builtin.include_tasks": str(work / "ansible/playbooks/case.yml"),
                      "loop": items, "loop_control": {"label": "{{ item.name }}"}})
        tasks.append({"ansible.builtin.copy": {"dest": str(work / "out-cases.json"), "content": "{{ role_results | to_json }}",
                                               "mode": "0600"}})
        book = work / "ansible/playbooks/role-values.yml"
        book.write_text(json.dumps([{"hosts": "localhost", "connection": "local", "gather_facts": False,
                                      "vars": {"ansible_python_interpreter": sys.executable}, "tasks": tasks}]))
        env = {**os.environ, "ANSIBLE_LOCALHOST_WARNING": "false", "ANSIBLE_INVENTORY_UNPARSED_WARNING": "false",
               "ANSIBLE_LOCAL_TEMP": str(work / "local"), "ANSIBLE_REMOTE_TEMP": str(work / "remote"),
               "ANSIBLE_NOCOLOR": "1", "ANSIBLE_RETRY_FILES_ENABLED": "false"}
        run = subprocess.run([str(playbook_bin), "-i", "localhost,", str(book)], capture_output=True, text=True, env=env, cwd=tmp)
        assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]
        cases_out = json.loads((work / "out-cases.json").read_text())
        results = {item["name"]: cases_out[str(item["index"])] for item in items}
        files = json.loads((work / "out-files.json").read_text())
        # The repository case through the defaults' own lookups equals the same case through set_fact.
        if "repository" in results:
            assert files == results["repository"], (files, results["repository"])
        return results, json.loads((work / "out-stats.json").read_text())


def role():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    # Retention and schedules as TASK-066 sets them.
    # The retention chosen by the guide's rule (keep-daily >= 7, keep-weekly >= 2, the longest history under the 80% alert
    # at 2%/day for the measured use); the k3s namespace keeps the last two.
    assert {k: v for k, v in defaults["pbs_prune"].items() if k.startswith("keep-")} == {"keep-last": 3, "keep-daily": 7, "keep-weekly": 3, "keep-monthly": 1}
    assert defaults["pbs_namespace_prune"] == [{"id": "k3s", "namespace": "doku-lab/k3s", "prune": {"keep-last": 2}}]
    assert defaults["pbs_gc_schedule"].split()[0] in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"), "weekly"
    assert defaults["pbs_verify"]["schedule"] and defaults["pbs_verify"]["outdated-after"] == 30
    # A calendar event is a keyword alone ("daily" = 00:00) or weekdays and a time: the server refused
    # "daily 04:30" live (2026-12-08); a time alone means every day (the server's own calendar-events page).
    keywords = {"minutely", "hourly", "daily", "weekly", "monthly", "yearly", "annually", "quarterly", "semiannually", "semi-annually"}
    for schedule in (defaults["pbs_prune"]["schedule"], defaults["pbs_verify"]["schedule"], defaults["pbs_gc_schedule"]):
        words = schedule.split()
        assert words and not (words[0] in keywords and len(words) > 1), f"a keyword takes no time: {schedule!r}"
    # The disk: formatted only when blkid finds nothing; refused when it is the system disk, too small, or carries
    # anything but our own filesystem; mounted by UUID; the mount point immutable while empty.
    mkfs = by_name["Create the datastore filesystem on the empty disk"]
    assert mkfs["when"] == "pbs_disk_facts.state == 'empty'" and mkfs["ansible.builtin.command"].startswith("mkfs.xfs -L ")
    for text in ((ROLE / "tasks/main.yml").read_text(), (ROLE / "files/datastore-disk.sh").read_text()):
        for line in [l for l in text.splitlines() if "mkfs" in l and not l.lstrip().startswith("#")]:
            assert not re.search(r"\s-[a-zA-Z]*f\b|--force", line), f"mkfs is never forced: {line}"
    assert defaults["pbs_datastore_filesystem"] == "xfs"
    # The device path and size derive from the VM and storage files: the datastore disk's serial, never the system's.
    # Every case below is rendered by Ansible itself when it is importable (the jinja2 stand-in otherwise; which one
    # ran is printed), the role's own conditions evaluated on it.
    vm = yaml.safe_load((ROOT / "services/truenas/vms/pbs.yaml").read_text())
    (datastore,) = [d for d in vm["devices"] if d["dtype"] == "DISK" and d.get("attach") == "after-install"]
    (system,) = [d for d in vm["devices"] if d["dtype"] == "DISK" and d.get("attach", "always") != "after-install"]
    identify = by_name["Refuse a datastore disk the files do not identify"]["ansible.builtin.assert"]["that"]
    present = by_name["Refuse to go on without the datastore disk"]["ansible.builtin.assert"]["that"]

    def with_serial(serial):
        return {**vm, "devices": [d if d is not datastore else dict(d, serial=serial) for d in vm["devices"]]}
    storage = load("truenas_storage", "scripts/truenas-storage.py")
    accepted = ("500GiB", "1TiB", 536870912000, "536870912000", "64MiB", "500G", "500 GiB", "500GB", "500gib", " 500 g ",
                "64K", "1M", "500B", "500 b")
    refused = ("500 PiB", "500GiBs", "5.5GiB", "", "GiB", True, "-1G")
    bad_serials = (system["serial"], system["serial"] + "-part3", "PBS-part1", "A" * 21, "a/b", "PBS-DATASTORE\n",
                   "PBS-part1\n")
    cases = {"repository": (vm, None), "other": (with_serial("Xy12ab34"), None), "partition-like": (with_serial("PBS-partition"), None),
             "no datastore disk": ({**vm, "devices": [d for d in vm["devices"] if d is not datastore]}, None)}
    cases.update({f"serial {serial}": (with_serial(serial), None) for serial in bad_serials})
    cases.update({f"volsize {volsize!r}": (vm, volsize) for volsize in accepted + refused})
    # pbs_disk as ansible.builtin.stat (follow: true) returns it: missing, a link to a regular file, a block device.
    stats = {"missing": {"stat": {"exists": False}}, "a file": {"stat": {"exists": True, "isblk": False, "isreg": True}},
             "a block device": {"stat": {"exists": True, "isblk": True}}}
    results, held, engine = derive(defaults, identify, present, cases, stats)
    print(f"role values and conditions: {engine}")
    base = results["repository"]
    assert base["disk"] == f"/dev/disk/by-id/virtio-{datastore['serial']}" != f"/dev/disk/by-id/virtio-{system['serial']}"
    assert base["bytes"] == 500 * 2**30 and base["zvols"] == ["backup-pool/pbs-datastore"] and base["identify"] is True
    assert results["other"]["disk"] == "/dev/disk/by-id/virtio-Xy12ab34"
    assert "PBS-DATASTORE" not in (ROLE / "defaults/main.yml").read_text().replace("# ", "")
    # The role refuses, before it looks at any disk, files that do not identify the datastore disk; then a path that
    # does not exist or is not a block device; then (the script) the system disk or another size.
    assert by_name["Find the datastore disk"]["ansible.builtin.stat"]["follow"] is True
    assert held == {"missing": False, "a file": False, "a block device": True}, held
    names = [t["name"] for t in tasks]
    assert names.index("Refuse a datastore disk the files do not identify") < names.index("Find the datastore disk") < \
        names.index("Refuse to go on without the datastore disk") < names.index("Examine the datastore disk (system disk, size, signatures)")
    serial_rule = next(c for c in identify if "pbs_datastore_serial is match" in c)
    pattern = re.search(r"match\('(.*)'\)", serial_rule).group(1)
    for serial, ok in (("PBS-DATASTORE", True), ("LvZQ5aZp", True), ("A" * 20, True), ("A" * 21, False), ("PBS DS", False),
                       ("", False), ("a/b", False), ("PBS-DATASTORE\n", False)):
        assert bool(re.match(pattern, serial)) == ok, serial
    no_disk = results["no datastore disk"]
    assert no_disk["devices"] == 0 and no_disk["identify"] is False
    # The identification refuses a serial that is another disk's, or that ends in -part<N> (udev's name of a partition
    # of the disk with the serial before it).
    for serial in bad_serials:
        assert results[f"serial {serial}"]["identify"] is False, serial
    assert results["partition-like"]["identify"] is True
    # One parser: every form scripts/truenas-storage.py accepts gives the role the same bytes; what it refuses, the role
    # refuses too (before any disk is looked at).
    for volsize in accepted:
        result = results[f"volsize {volsize!r}"]
        assert result["bytes"] == storage.size(volsize) and result["identify"] is True, (volsize, result)
    # The guide says how to grow the datastore without tripping the exact-size refusal: storage file, apply, VM restart,
    # then the role.
    guide = " ".join((ROOT / "docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md").read_text().split())
    growth = guide[guide.index("Growing the datastore therefore goes in this order"):]
    assert growth.index("services/truenas/storage.yaml") < growth.index("make truenas-storage-apply") < \
        growth.index("restart the VM at a quiet moment") < growth.index("make pbs-configure")
    for volsize in refused:
        try:
            storage.size(volsize)
            raise AssertionError(f"the storage tool accepted {volsize!r}")
        except storage.Invalid:
            pass
        assert results[f"volsize {volsize!r}"]["identify"] is False, volsize
    order = [t["name"] for t in tasks]
    examine = by_name["Examine the datastore disk (system disk, size, signatures)"]
    assert order.index(examine["name"]) < order.index(mkfs["name"]) and examine["ansible.builtin.script"].startswith("datastore-disk.sh ")
    assert examine["check_mode"] is False and "failed_when" not in examine, "a refusal of the script stops the run"
    mount = by_name["Mount the datastore filesystem by UUID"]["ansible.posix.mount"]
    assert mount["src"] == "UUID={{ pbs_uuid.stdout }}" and "noatime" not in mount["opts"], "garbage collection relies on access times"
    assert order.index("Make the empty mount point immutable") < order.index("Mount the datastore filesystem by UUID")
    # Repository: the subscription-less one, the enterprise one disabled, nothing removed.
    repo = by_name["Use the subscription-less repository"]["ansible.builtin.copy"]["content"]
    assert "Components: pbs-no-subscription" in repo and "Enabled: false" == by_name["Disable the enterprise repository"]["ansible.builtin.lineinfile"]["line"]
    assert not [t for t in tasks if "state" in str(t.get("ansible.builtin.file", {})) and "absent" in str(t)], "the role removes nothing"
    # Secrets: never logged; client tokens to .local on the workstation only; the exporter's token on the server only.
    write = "Write the new client token secrets for the secret store (workstation, .local only)"
    for name in ("Make the configuration match", "Read the helper's answer", write, "Write the exporter's environment (its token)"):
        assert by_name[name]["no_log"] is True, name
    assert by_name[write]["delegate_to"] == "localhost"
    # A generated secret is never lost: the helper's failure does not stop the play before the secrets are written,
    # and where they go is checked (and not holding an earlier run's secrets) before anything is generated.
    helper_task = by_name["Make the configuration match"]
    assert helper_task["failed_when"] is False and helper_task["changed_when"] is False
    stop = "Stop when the configuration could not be made to match"
    assert by_name[stop]["when"] == "pbs_answer.failed | default(false)"
    assert order.index("Make the configuration match") < order.index(write) < order.index(stop)
    for check in ("Require the secret store's /pbs path in the environment", "Check where new token secrets will be written (workstation, .local only)",
                  "Refuse to overwrite token secrets an earlier run left unstored", "Create the directory of new token secrets"):
        assert order.index(check) < order.index("Make the configuration match"), check
    assert "PBS_ROOT_PASSWORD" in by_name["Require the secret store's /pbs path in the environment"]["ansible.builtin.assert"]["that"]
    # Without the Authentik client secret (recovery without the store) the realm is left alone: not described at all.
    description = by_name["Describe the configuration"]["ansible.builtin.set_fact"]["pbs_description"]
    assert description["openid"].endswith("if pbs_oidc_client_key | length > 0 else [] }}")
    assert by_name["Warn that the sign-in realm is left alone without its client secret"]["when"] == "pbs_oidc_client_key | length == 0"
    assert defaults["pbs_new_secrets_file"].endswith("/.local/pbs/new-secrets.env")
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(defaults["pbs_exporter_version"])) and re.fullmatch(r"[0-9a-f]{64}", defaults["pbs_exporter_sha256"])
    assert "# renovate: datasource=github-releases depName=natrontech/pbs-exporter" in (ROLE / "defaults/main.yml").read_text()
    # Identities: one backup identity per client with DatastoreBackup on the datastore only; the exporter only audits.
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    values = dict(defaults, pbs_datastore="main", pbs_exporter_token_lost=False, pbs_admins=["someone@authentik"])
    identities = identities_for(defaults, {}, pbs_exporter_token_lost=False, pbs_admins=["someone@authentik"])
    assert [u["userid"] for u in identities["users"]] == ["doku-lab@pbs", "metrics@pbs", "homepage@pbs"]
    assert {(a["path"], a["role"], a["auth_id"]) for a in identities["acls"]} == {
        ("/datastore/main/doku-lab", "DatastoreBackup", "doku-lab@pbs"), ("/datastore/main/doku-lab", "DatastoreBackup", "doku-lab@pbs!pve"),
        ("/", "Audit", "metrics@pbs"), ("/", "Audit", "metrics@pbs!exporter"), ("/", "Admin", "someone@authentik"),
        ("/datastore/main", "DatastoreAudit", "homepage@pbs"), ("/system/status", "Audit", "homepage@pbs"),
        ("/system/tasks", "Audit", "homepage@pbs")}
    assert identities["tokens"][0] == {"userid": "doku-lab@pbs", "name": "pve", "comment": "Proxmox VE cluster doku-lab (storage pbs)",
                                       "store_as": "PBS_DOKU_LAB_TOKEN_SECRET", "stored": False}
    assert identities["tokens"][1]["stored"] is True, "the exporter's environment file exists"
    # `stored` follows the run's environment (the store's /pbs path) and the exporter's file, never a default.
    assert identities_for(defaults, {"PBS_DOKU_LAB_TOKEN_SECRET": "x"})["tokens"][0]["stored"] is True
    assert identities_for(defaults, {}, pbs_exporter_token_lost=True)["tokens"][1]["stored"] is False
    # Retention per client namespace on the server (the clients cannot prune): the client's own (not below it), and the
    # restore test's namespace below it with only its last backup.
    assert identities["prune_jobs"] == [
        dict({"id": "main-doku-lab", "store": "main", "ns": "doku-lab", "max-depth": 0}, **defaults["pbs_prune"]),
        {"id": "main-restore-test", "store": "main", "ns": "doku-lab/restore-test", "schedule": "04:30", "keep-last": 1},
        {"id": "main-k3s", "store": "main", "ns": "doku-lab/k3s", "max-depth": 0, "schedule": "04:30", "keep-last": 2}]
    # No ACL on a namespace below a client's: the client's DatastoreBackup propagates (acl update's default), and
    # nothing grants more than DatastoreBackup to a client, anywhere.
    client_paths = {f"/datastore/main/{c['namespace']}" for c in SETTINGS["clients"]}
    for acl in identities["acls"]:
        if acl["auth_id"].startswith("doku-lab@pbs"):
            assert acl["path"] in client_paths and acl["role"] == "DatastoreBackup" and "propagate" not in acl, acl
    # A standalone host is one more entry in pbs.yaml: its user, token, namespace, rights and retention, no code change.
    host = {"name": "standalone", "token": "pve", "namespace": "standalone", "comment": "c", "hosts": ["192.168.0.30"],
            "store_as": "PBS_STANDALONE_TOKEN_SECRET", "encryption_key_as": "PBS_STANDALONE_ENCRYPTION_KEY"}
    two = identities_for(defaults, {}, pbs_clients=SETTINGS["clients"] + [host])
    assert ("/datastore/main/standalone", "DatastoreBackup", "standalone@pbs!pve") in {(a["path"], a["role"], a["auth_id"]) for a in two["acls"]}
    assert [j["ns"] for j in two["prune_jobs"]] == ["doku-lab", "standalone", "doku-lab/restore-test", "doku-lab/k3s"]
    assert [t["store_as"] for t in two["tokens"]] == ["PBS_DOKU_LAB_TOKEN_SECRET", "PBS_STANDALONE_TOKEN_SECRET", "PBS_EXPORTER_TOKEN"]
    assert defaults["pbs_clients"] == "{{ pbs_settings.clients }}"
    # The namespaces the role creates, rendered: parents first (PBS creates a namespace only below an existing one).
    assert role_value("pbs_namespaces", defaults) == ["doku-lab", "doku-lab/restore-test", "doku-lab/k3s"]
    assert role_value("pbs_prune_job_ids", defaults) == ["doku-lab", "restore-test", "k3s"]
    # Refused before any change: a namespace or a prune job id used twice (a client named k3s or restore-test).
    (guard,) = [t for t in tasks if t["name"] == "Refuse a namespace or a prune job id used twice"]
    assert tasks.index(guard) < tasks.index(by_name["Use the subscription-less repository"]), "before the first change"
    holds = lambda **over: all(role_value(that, defaults, **over) is True for that in guard["ansible.builtin.assert"]["that"])
    assert holds() and holds(pbs_clients=SETTINGS["clients"] + [host])
    for name in ("k3s", "restore-test"):
        assert not holds(pbs_clients=SETTINGS["clients"] + [dict(host, name=name)]), name
    assert not holds(pbs_clients=SETTINGS["clients"] + [dict(host, namespace="doku-lab/k3s")])
    assert not holds(pbs_namespace_prune=defaults["pbs_namespace_prune"] + [{"id": "k3s-2", "namespace": "doku-lab/restore-test", "prune": {}}])
    assert description["datastores"][0]["namespaces"] == "{{ pbs_namespaces }}" and "prune_jobs" not in description
    assert "webhooks" not in description and "matchers" not in description, "PBS sends nothing: its exporter's metrics alert"
    firewall = env.from_string((ROLE / "templates/firewall.nft.j2").read_text()).render(**defaults)
    assert "tcp dport 10019 ip saddr != { 192.168.0.55 } drop" in firewall and "flush ruleset" not in firewall
    assert "pbs_alertmanager_url" not in defaults and not (ROLE / "files/alertmanager-body.json").exists()


class FakePBS:
    """proxmox-backup-manager on a fresh server: lists and creates from memory, records every command."""

    def __init__(self):
        self.state = {"datastore": [], "prune-job": [], "verify-job": [], "user": [], "acl": [], "openid": [],
                      "webhook": [], "matcher": []}
        self.tokens, self.calls, self.namespaces = {}, [], set()

    def __call__(self, argv):
        self.calls.append(argv)
        assert argv[0] == "proxmox-backup-manager"
        args = [a for a in argv[1:]]
        if args[-2:] == ["--output-format", "json"]:
            assert args[:2] != ["user", "generate-token"], "generate-token takes no --output-format (PBS 4.2, live 2026-12-09)"
            args = args[:-2]
        options = {}
        positional = []
        i = 0
        while i < len(args):
            if args[i].startswith("--"):
                options.setdefault(args[i][2:], []).append(args[i + 1])
                i += 2
            else:
                positional.append(args[i])
                i += 1
        single = {k: (v if len(v) > 1 or k in ("target", "match-severity", "header") else v[0]) for k, v in options.items()}
        kind = {"notification": positional[2] if positional[1] == "endpoint" else "matcher"}.get(positional[0], positional[0])
        verb = positional[{"notification": 3 if positional[1] == "endpoint" else 2}.get(positional[0], 1)]
        rest = positional[positional.index(verb) + 1:]
        if verb == "list":
            return json.dumps(self.state[kind])
        if verb == "show":
            return json.dumps(next(d for d in self.state["datastore"] if d["name"] == rest[0]))
        if verb == "list-tokens":
            return json.dumps([{"tokenid": t} for t in self.tokens if t.startswith(rest[0] + "!")])
        if verb == "generate-token":
            tokenid = f"{rest[0]}!{rest[1]}"
            assert tokenid not in self.tokens
            self.generated = getattr(self, "generated", 0) + 1
            self.tokens[tokenid] = f"5ec7e700-0000-4000-8000-{self.generated:012d}"  # a token secret's shape, synthetic
            return "Result: " + json.dumps({"tokenid": tokenid, "value": self.tokens[tokenid]}, indent=2)
        if verb == "delete-token":
            tokenid = f"{rest[0]}!{rest[1]}"
            del self.tokens[tokenid]
            # Like PBS (inferred, not verified on 4.2): a deleted token's ACL entries go with it.
            self.state["acl"] = [a for a in self.state["acl"] if a["ugid"] != tokenid]
            return ""
        if kind == "acl":
            # acl update sets an existing entry's propagate flag; a new entry propagates unless told otherwise.
            entry = next((a for a in self.state["acl"] if (a["path"], a["roleid"], a["ugid"]) == (rest[0], rest[1], single["auth-id"])), None)
            if entry is None:
                entry = {"path": rest[0], "roleid": rest[1], "ugid": single["auth-id"], "propagate": True}
                self.state["acl"].append(entry)
            if "propagate" in single:
                entry["propagate"] = {"true": True, "false": False}[single["propagate"]]
            return ""
        key = {"datastore": "name", "user": "userid", "openid": "realm", "webhook": "name", "matcher": "name"}.get(kind, "id")
        if verb == "create":
            record = {key: rest[0], **single}
            if kind == "datastore":
                record["path"] = rest[1]
            self.state[kind].append(record)
            return ""
        if verb == "update":
            next(r for r in self.state[kind] if r[key] == rest[0]).update(single)
            return ""
        raise AssertionError(f"unexpected command {argv}")


def helper():
    apply = load("pbs_apply", "ansible/roles/pbs/files/pbs-apply.py")
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    identities = identities_for(defaults, {})  # a fresh server: the store holds no client secret yet
    identities.pop("dashboard")  # the role's run leaves it out (tasks/main.yml): make homepage-pbs-token's part
    description = {
        "datastores": [{"name": "main", "path": "/mnt/datastore/main", "gc-schedule": "sun 05:30",
                        "notification-mode": "notification-system", "comment": "c", "namespaces": ["doku-lab/restore-test", "doku-lab"]}],
        "verify_jobs": [dict({"id": "main-verify", "store": "main"}, **defaults["pbs_verify"])],
        "openid": [dict(defaults["pbs_oidc"], **{"rotate-client-key": False})],
        **identities,
    }
    fake, made = FakePBS(), []
    mounted = {"/mnt/datastore/main"}
    server = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={"PBS_OIDC_CLIENT_KEY": "synthetic-oidc"},
                          isdir=lambda p: p in made, mkdir=lambda store, ns: made.append(apply.namespace_path(store, ns)))
    # Check mode on a fresh server: everything is listed, nothing is changed, no secret appears.
    answer = server.apply(dict(description, check=True))
    assert answer["changed"] is False and answer["secrets"] == {} and len(answer["actions"]) >= 14
    assert all(c[1] in ("datastore", "prune-job", "verify-job", "user", "acl", "openid", "notification") and
               ("list" in c or "list-tokens" in c or "show" in c) for c in fake.calls), "check mode only reads"
    # Apply: the datastore, its namespace, the jobs, the identities, the realm, the target and the matcher.
    server = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={"PBS_OIDC_CLIENT_KEY": "synthetic-oidc"},
                          isdir=lambda p: p in made, mkdir=lambda store, ns: made.append(apply.namespace_path(store, ns)))
    answer = server.apply(description)
    assert answer["changed"] and set(answer["secrets"]) == {"PBS_DOKU_LAB_TOKEN_SECRET", "PBS_EXPORTER_TOKEN"}
    # Tokens come after everything else that can fail, and their rights right after them.
    verbs = [" ".join(c[1:4]) for c in fake.calls]
    first_token = verbs.index("user generate-token doku-lab@pbs")
    assert first_token > max(i for i, v in enumerate(verbs) if v.startswith("openid create"))
    # Namespaces: parents first, nested as PBS lays them out (ns/a/ns/b); no notification object is made.
    assert made == ["/mnt/datastore/main/ns/doku-lab", "/mnt/datastore/main/ns/doku-lab/ns/restore-test"], made
    assert not [v for v in verbs if v.startswith("notification")]
    token_grant = next(i for i, c in enumerate(fake.calls) if c[1:3] == ["acl", "update"] and "!" in c[-1])
    assert token_grant > first_token and all("!" not in c[-1] for c in fake.calls[:first_token] if c[1:3] == ["acl", "update"])
    store = fake.state["datastore"][0]
    assert store["path"] == "/mnt/datastore/main" and store["gc-schedule"] == "sun 05:30" and "reuse-datastore" not in store
    (retention,) = [j for j in fake.state["prune-job"] if j["id"] == "main-doku-lab"]
    assert (retention["keep-last"], retention["keep-daily"], retention["keep-weekly"], retention["keep-monthly"], retention["max-depth"]) == ("3", "7", "3", "1", "0")
    assert {(a["path"], a["roleid"], a["ugid"]) for a in fake.state["acl"]} >= {("/datastore/main/doku-lab", "DatastoreBackup", "doku-lab@pbs!pve")}
    on_store = {(a["roleid"], a["ugid"]) for a in fake.state["acl"] if a["path"] == "/datastore/main"}
    assert on_store == {("DatastoreAudit", "homepage@pbs")}, f"no client holds rights on the whole datastore; the dashboard audits it: {on_store}"
    (realm,) = fake.state["openid"]
    assert realm["client-key"] == "synthetic-oidc" and realm["issuer-url"] == "https://auth.doku-lab.net/application/o/pbs/"
    assert not [c for c in fake.calls if any(w in c for w in ("remove", "delete"))], "nothing removed"
    secret_calls = [c for c in fake.calls if "synthetic-oidc" in c]
    assert len(secret_calls) == 1 and "create" in secret_calls[0]
    # A second run, its secrets now in the store, changes nothing and creates no token (secrets cannot be read back).
    description = dict(description, **identities_for(defaults, {"PBS_DOKU_LAB_TOKEN_SECRET": "stored"}))
    description.pop("dashboard")
    fake.calls.clear()
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=lambda store, ns: made.append(apply.namespace_path(store, ns))).apply(description)
    assert again == {"changed": False, "actions": [], "secrets": {}}, again
    # A changed schedule is an update of that key only.
    changed = copy.deepcopy(description)
    changed["prune_jobs"][0]["schedule"] = "05:00"
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=lambda store, ns: made.append(apply.namespace_path(store, ns))).apply(changed)
    assert again["actions"] == ["update prune-job main-doku-lab: schedule"]
    # A token whose secret the store lacks (said explicitly: stored false) is replaced, and its rights granted again
    # (PBS drops a deleted token's ACL entries); the only deletion there is.
    lost = dict(description, **identities_for(defaults, {}, pbs_exporter_token_lost=True))
    lost.pop("dashboard")
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=lambda store, ns: made.append(apply.namespace_path(store, ns))).apply(lost)
    assert [a for a in again["actions"] if "token" in a or "!" in a] == [
        "delete token doku-lab@pbs!pve (the secret store holds no secret for it; replaced)", "generate token doku-lab@pbs!pve",
        "delete token metrics@pbs!exporter (the secret store holds no secret for it; replaced)", "generate token metrics@pbs!exporter",
        "grant DatastoreBackup on /datastore/main/doku-lab to doku-lab@pbs!pve", "grant Audit on / to metrics@pbs!exporter"]
    assert set(again["secrets"]) == {"PBS_DOKU_LAB_TOKEN_SECRET", "PBS_EXPORTER_TOKEN"}
    # Never silently: a token without `stored` or `store_as` is refused before anything is generated.
    for key in ("stored", "store_as"):
        unsaid = copy.deepcopy(description)
        del unsaid["tokens"][0][key]
        try:
            never = FakePBS()
            apply.Server(runner=never, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"}, isdir=lambda p: False,
                         mkdir=lambda store, ns: None).apply(unsaid)
            raise AssertionError(key)
        except apply.Failure as error:
            assert "stored: true or false" in str(error) and not never.tokens, error
    failures_keep_secrets(apply, description)
    # Refusals: an unmounted datastore path, a datastore elsewhere, a system account, a realm without its key.
    for broken, message in (
            (lambda d, s: s.update(ismount=lambda p: False), "not a mounted filesystem"),
            (lambda d, s: d["datastores"][0].update(path="/mnt/other"), "not a mounted filesystem"),
            (lambda d, s: d["users"].append({"userid": "root@pam"}), "system accounts"),
            (lambda d, s: d["openid"][0].update(realm="other"), "PBS_OIDC_CLIENT_KEY")):
        description_copy = copy.deepcopy(description)
        server = apply.Server(runner=FakePBS(), ismount=lambda p: p in mounted, environ={}, isdir=lambda p: False, mkdir=lambda store, ns: None)
        broken(description_copy, server.__dict__)
        try:
            server.apply(description_copy)
            raise AssertionError(message)
        except apply.Failure as error:
            assert message in str(error), (message, error)
    moved = FakePBS()
    moved.state["datastore"].append({"name": "main", "path": "/srv/elsewhere"})
    try:
        apply.Server(runner=moved, ismount=lambda p: True, environ={}, isdir=lambda p: False, mkdir=lambda store, ns: None).apply(description)
        raise AssertionError("a datastore at another path must be refused")
    except apply.Failure as error:
        assert "not /mnt/datastore/main" in str(error)
    # A reinstalled server finds the chunks of the surviving disk: the datastore is taken over.
    reused = FakePBS()
    apply.Server(runner=reused, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"},
                 isdir=lambda p: p.endswith("/.chunks"), mkdir=lambda store, ns: None).apply(description)
    assert reused.state["datastore"][0]["reuse-datastore"] == "true"


# What each role grants (pbs-api-types acl.rs, PBS 4.x): only the roles this file may meet. A role not listed here fails.
ROLE_PRIVILEGES = {
    "DatastoreAudit": {"Datastore.Audit"},
    "Audit": {"Sys.Audit", "Datastore.Audit"},
}
# The paths the widget calls (Homepage v2.8.0 src/widgets/proxmoxbackupserver/widget.js) and the right PBS checks for
# each (proxmox-backup src/api2/status/mod.rs, node/status.rs, node/tasks.rs): the minimum, and enough.
WIDGET_PATHS = {
    "status/datastore-usage": ("/datastore/main", "Datastore.Audit"),
    "nodes/localhost/status": ("/system/status", "Sys.Audit"),
    "nodes/localhost/tasks": ("/system/tasks", "Sys.Audit"),
}


def dashboard_identity():
    """The dashboard's identity (TASK-127): audit rights only, on exactly the paths the widget needs, not propagated, the
    same for the user and its token; the token is generated only by make homepage-pbs-token, its secret for /homepage."""
    apply = load("pbs_apply", "ansible/roles/pbs/files/pbs-apply.py")
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    identities = identities_for(defaults, {})
    user, tokenid = "homepage@pbs", "homepage@pbs!dashboard"
    dashboard = identities["dashboard"]
    granted = {}
    for acl in identities["acls"] + dashboard["acls"]:
        if acl["auth_id"] in (user, tokenid):
            assert acl["role"] in ROLE_PRIVILEGES, f"{acl['role']}: not an audit role"
            assert acl.get("propagate") is False, acl
            granted.setdefault(acl["auth_id"], {}).setdefault(acl["path"], set()).update(ROLE_PRIVILEGES[acl["role"]])
    # Nothing but Sys.Audit and Datastore.Audit, anywhere; the token exactly as its user (the intersection is all of it).
    assert set(granted) == {user, tokenid} and granted[user] == granted[tokenid], granted
    privileges = {p for paths in granted.values() for privs in paths.values() for p in privs}
    assert privileges == {"Sys.Audit", "Datastore.Audit"}, privileges
    assert set(granted[user]) == {path for path, _ in WIDGET_PATHS.values()}, granted[user]
    for endpoint, (path, privilege) in WIDGET_PATHS.items():
        assert privilege in granted[user][path], endpoint
    assert "/" not in granted[user] and "/datastore/main/doku-lab" not in granted[user], "nothing broader, nothing on backups"
    # The role's own run never generates it (its secret is not for /pbs): only the description for the target has it.
    assert tokenid not in {f"{t['userid']}!{t['name']}" for t in identities["tokens"]}
    assert dashboard["tokens"] == [{"userid": user, "name": "dashboard", "comment": "Homepage widget, read-only",
                                    "store_as": "HOMEPAGE_PBS_TOKEN", "stored": False}]
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    assert "rejectattr('key', 'equalto', 'dashboard')" in by_name["Make the configuration match"]["args"]["stdin"]
    described = by_name["Describe the dashboard's token for make homepage-pbs-token (user, token, audit rights; no secret)"]["ansible.builtin.copy"]
    assert described["dest"] == "{{ pbs_dashboard_description }}" and described["mode"] == "0600" and "pbs_identities.dashboard" in described["content"]
    # The helper on that description: the token generated, its secret returned under HOMEPAGE_PBS_TOKEN only, its rights
    # after it, none propagated; run again with the secret stored: nothing; a differing propagate flag is corrected.
    fake = FakePBS()
    answer = apply.Server(runner=fake, environ={}).apply(dashboard)
    assert set(answer["secrets"]) == {"HOMEPAGE_PBS_TOKEN"} and not answer.get("failed"), answer
    verbs = [" ".join(c[1:4]) for c in fake.calls]
    generated = verbs.index("user generate-token homepage@pbs")
    grants = [c for c in fake.calls if c[1:3] == ["acl", "update"]]
    assert len(grants) == 6 and all(c[-2:] == ["--propagate", "false"] for c in grants), grants
    assert all(fake.calls.index(c) > generated for c in grants if "!" in c[c.index("--auth-id") + 1])
    assert {(a["path"], a["roleid"], a["ugid"], a["propagate"]) for a in fake.state["acl"]} == {
        (right["path"], right["role"], who, False) for right in dashboard["acls"] for who in (right["auth_id"],)}
    again = apply.Server(runner=fake, environ={}).apply(dict(dashboard, tokens=[dict(dashboard["tokens"][0], stored=True)]))
    assert again == {"changed": False, "actions": [], "secrets": {}}, again
    fake.state["acl"][0]["propagate"] = True
    again = apply.Server(runner=fake, environ={}).apply(dict(dashboard, tokens=[dict(dashboard["tokens"][0], stored=True)]))
    assert again["actions"] == [f"grant DatastoreAudit on /datastore/main to {user} (propagate false)"], again
    try:
        apply.Server(runner=FakePBS(), environ={}).apply({"acls": [dict(dashboard["acls"][0], propagate="no")]})
        raise AssertionError("propagate must be a boolean")
    except apply.Failure as error:
        assert "propagate is true or false" in str(error)
    # The target: approved, refuses an unreadable /homepage, stores only in /homepage, never prints the secret, and
    # hands the server the description the role wrote.
    token = recipe("homepage-pbs-token")
    assert 'test "$(HOMEPAGE_PBS_TOKEN_APPROVED)" = yes' in token and "scripts/secrets.py set /homepage" in token
    assert "secrets.py set /pbs" not in token and "echo $$lines" not in token and "echo \"$$lines" not in token
    assert "could not be read (exit $$rc): nothing done" in token and "exit 10" in token
    makefile = (ROOT / "Makefile").read_text()
    assert f"PBS_DASHBOARD_DESCRIPTION := {defaults['pbs_dashboard_description']}" in makefile
    dry = subprocess.run(["make", "-n", "homepage-pbs-token", "HOMEPAGE_PBS_TOKEN_APPROVED=yes"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    program = next(p for p in re.findall(r"\.venv/bin/python -c '([^']+)'", dry) if "answer" in p)
    uuid = "5ec7e700-0000-4000-8000-00000000abcd"
    for answer, out, code in (
            ({"changed": True, "actions": ["generate token x"], "secrets": {"HOMEPAGE_PBS_TOKEN": uuid}}, f"HOMEPAGE_PBS_TOKEN={uuid}\n", 0),
            ({"failed": True, "msg": "boom", "actions": [], "secrets": {"HOMEPAGE_PBS_TOKEN": uuid}}, f"HOMEPAGE_PBS_TOKEN={uuid}\n", 1),
            ({"changed": False, "actions": [], "secrets": {}}, "", 0),
            # Only HOMEPAGE_PBS_TOKEN, only a token secret's shape: another key, a second line, another shape are refused.
            ({"changed": True, "actions": [], "secrets": {"HOMEPAGE_PVE_TOKEN": uuid}}, "", 1),
            ({"changed": True, "actions": [], "secrets": {"HOMEPAGE_PBS_TOKEN": uuid, "HOMEPAGE_PERSONAL_SERVICES_B64": uuid}},
             f"HOMEPAGE_PBS_TOKEN={uuid}\n", 1),
            ({"changed": True, "actions": [], "secrets": {"HOMEPAGE_PBS_TOKEN": uuid + "\nHOMEPAGE_PVE_TOKEN=x"}}, "", 1),
            ({"changed": True, "actions": [], "secrets": {"HOMEPAGE_PBS_TOKEN": uuid.upper()}}, "", 1),
            ({"changed": True, "actions": [], "secrets": {"HOMEPAGE_PBS_TOKEN": ["x"]}}, "", 1)):
        ran = subprocess.run([sys.executable, "-c", program], input=json.dumps(answer), capture_output=True, text=True)
        assert (ran.stdout, ran.returncode) == (out, code) and uuid not in ran.stderr, (answer, ran)
        assert ("refused, not stored" in ran.stderr) == (len(answer["secrets"]) > (1 if out else 0)), (answer, ran.stderr)
    shaped = {"HOMEPAGE_PBS_TOKEN": "Synthetic-Value 9\n"}
    ran = subprocess.run([sys.executable, "-c", program], input=json.dumps({"secrets": shaped}), capture_output=True, text=True)
    assert ran.returncode == 1 and ran.stdout == "" and "Synthetic" not in ran.stderr and "Value" not in ran.stderr, ran.stderr
    assert "refused, not stored: HOMEPAGE_PBS_TOKEN (length 18; a-f:4 g-z:8 A-Z:2 0-9:1 -:1 whitespace:2 other:0)" in ran.stderr, ran.stderr
    assert "refused a second time the same way: the shape check is wrong: do not rotate again" in ran.stderr
    ran = subprocess.run([sys.executable, "-c", program], input=json.dumps({"secrets": {"HOMEPAGE_PBS_TOKEN": ["x"]}}), capture_output=True, text=True)
    assert "HOMEPAGE_PBS_TOKEN (not a string)" in ran.stderr, ran.stderr
    describe = next(p for p in re.findall(r"\.venv/bin/python -c '([^']+)'", dry) if "description" in p and "answer" not in p)
    good = {"users": [{"userid": "homepage@pbs"}], "acls": [{"path": "/system/status", "role": "Audit", "auth_id": "homepage@pbs!dashboard"}],
            "tokens": [{"userid": "homepage@pbs", "name": "dashboard", "store_as": "HOMEPAGE_PBS_TOKEN"}]}
    ran = subprocess.run([sys.executable, "-c", describe], input=json.dumps(good), capture_output=True, text=True, env=dict(os.environ, PBS_TOKEN_STORED="true"))
    assert ran.returncode == 0 and json.loads(ran.stdout)["tokens"][0]["stored"] is True, ran
    for bad in ({**good, "tokens": [dict(good["tokens"][0], store_as="HOMEPAGE_PVE_TOKEN")]},
                {**good, "tokens": [dict(good["tokens"][0], name="other")]},
                {**good, "tokens": [dict(good["tokens"][0], userid="root@pam")]},
                {**good, "users": [{"userid": "doku-lab@pbs"}]},
                {**good, "acls": [{"path": "/", "role": "Admin", "auth_id": "metrics@pbs"}]},
                {**good, "datastores": [{"name": "main"}]}):
        ran = subprocess.run([sys.executable, "-c", describe], input=json.dumps(bad), capture_output=True, text=True, env=dict(os.environ, PBS_TOKEN_STORED="true"))
        assert ran.returncode != 0 and ran.stdout == "" and "refused" in ran.stderr, (bad, ran)
    ran = subprocess.run([sys.executable, "-c", program], input="ssh: connect refused", capture_output=True, text=True)
    assert ran.returncode == 1 and ran.stdout == "" and "no answer" in ran.stderr

# make homepage-pbs-token in a sandbox (TASK-127 review): `ssh` runs the real pbs-apply.py on a FakePBS kept in a file,
# scripts/secrets.py is a store in a file. Nothing leaves the temporary directory.
FAKE_SSH = """#!/usr/bin/env python3
import importlib.util, json, os, sys
state_dir = os.environ["FAKE_PBS_DIR"]
command = sys.argv[-1]
os.makedirs(state_dir, exist_ok=True)
with open(os.path.join(state_dir, "calls"), "a") as log:
    log.write(command + "\\n")
if command.startswith("cat "):
    sys.stdout.write(open(os.path.join(state_dir, "description.json")).read())
    sys.exit(0)
saved = os.path.join(state_dir, "server.json")
if command == "proxmox-backup-manager user list --output-format json":
    users = json.load(open(saved))["state"]["user"] if os.path.exists(saved) else []
    print(json.dumps(users))
    sys.exit(0)
if command.startswith("proxmox-backup-manager user list-tokens "):
    assert command == "proxmox-backup-manager user list-tokens homepage@pbs --output-format json", command
    if os.path.exists(os.path.join(state_dir, "fail-list-tokens")):
        print("unable to acquire lock (synthetic)", file=sys.stderr)
        sys.exit(255 if open(os.path.join(state_dir, "fail-list-tokens")).read() == "ssh" else 1)
    tokens = json.load(open(saved))["tokens"]
    print(json.dumps([{"tokenid": t} for t in tokens if t.startswith("homepage@pbs!")]))
    sys.exit(0)
assert command == "/usr/local/sbin/pbs-apply", command
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
root = os.environ["FAKE_ROOT"]
tests = load("pbs_tests", os.path.join(root, "tests/pbs.py"))
apply = load("pbs_apply", os.path.join(root, "ansible/roles/pbs/files/pbs-apply.py"))
fake = tests.FakePBS()
if os.path.exists(saved):
    data = json.load(open(saved))
    fake.state, fake.tokens, fake.generated = data["state"], data["tokens"], data["generated"]
fail = os.path.join(state_dir, "fail-token-acl")
def runner(argv):
    if argv[1:3] == ["acl", "update"] and "!" in argv[argv.index("--auth-id") + 1] and os.path.exists(fail):
        os.remove(fail)
        raise apply.Failure("acl update: unable to acquire lock (synthetic)")
    return fake(argv)
server = apply.Server(runner=runner, environ={})
try:
    answer = server.apply(json.load(sys.stdin))
except apply.Failure as error:
    answer = server.answer(str(error))
json.dump({"state": fake.state, "tokens": fake.tokens, "generated": getattr(fake, "generated", 0)}, open(saved, "w"))
tamper = os.path.join(state_dir, "tamper.json")
if os.path.exists(tamper):
    answer["secrets"] = json.load(open(tamper))
    os.remove(tamper)
print(json.dumps(answer))
sys.exit(1 if answer.get("failed") else 0)
"""
FAKE_SECRETS = """#!/usr/bin/env python3
import json, os, subprocess, sys
store = os.environ["FAKE_STORE"]
values = json.load(open(store)) if os.path.exists(store) else {}
if os.environ.get("FAKE_STORE_UNREADABLE") == "1":
    sys.exit(3)
if sys.argv[1] == "run":
    assert sys.argv[2:4] == ["/homepage", "--"], sys.argv
    sys.exit(subprocess.run(sys.argv[4:], env=dict(os.environ, **values)).returncode)
assert sys.argv[1:3] == ["set", "/homepage"], sys.argv
for line in sys.stdin.read().splitlines():
    name, _, value = line.partition("=")
    values[name] = value
json.dump(values, open(store, "w"))
print("stored: " + ", ".join(sorted(values)))
"""


def token_target(tmp):
    """make homepage-pbs-token: kept when stored (rights repaired, no rotation), generated when the store has none or the
    server lost it, replaced only with HOMEPAGE_PBS_TOKEN_ROTATE=yes; a failed run says so, exits 1 and the next repairs."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    work, server_dir, store = tmp / "work", tmp / "pbs", tmp / "store.json"
    (work / "scripts").mkdir(parents=True)
    (work / "bin").mkdir()
    for name, text in (("bin/ssh", FAKE_SSH), ("scripts/secrets.py", FAKE_SECRETS)):
        (work / name).write_text(text.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1))
        (work / name).chmod(0o755)
    (work / ".venv").symlink_to(ROOT / ".venv")
    (work / "services").symlink_to(ROOT / "services")
    (work / ".infisical.json").write_text('{"workspaceId": "none"}')
    description = identities_for(defaults, {})["dashboard"]

    def server(fresh=False):
        if fresh and server_dir.exists():
            for f in server_dir.iterdir():
                f.unlink()
        server_dir.mkdir(exist_ok=True)
        (server_dir / "description.json").write_text(json.dumps(description))
        return server_dir

    def run(*extra, unreadable=False):
        if (server_dir / "calls").exists():
            (server_dir / "calls").unlink()
        env = dict(os.environ, PATH=f"{work / 'bin'}:{os.environ['PATH']}", FAKE_PBS_DIR=str(server_dir), FAKE_ROOT=str(ROOT),
                   FAKE_STORE=str(store), PBS_ROOT_SSH_PRIVATE_KEY=base64.b64encode(b"synthetic key").decode(),
                   FAKE_STORE_UNREADABLE="1" if unreadable else "0")
        ran = subprocess.run(["make", "-s", "-f", str(ROOT / "Makefile"), "-C", str(work), "homepage-pbs-token",
                              "HOMEPAGE_PBS_TOKEN_APPROVED=yes", *extra], capture_output=True, text=True, env=env)
        calls = (server_dir / "calls").read_text().splitlines() if (server_dir / "calls").exists() else []
        secret = json.loads(store.read_text()).get("HOMEPAGE_PBS_TOKEN") if store.exists() else None
        assert not secret or (secret not in ran.stdout and secret not in ran.stderr), "the secret is never printed"
        return ran, calls, secret

    def fake_state():
        return json.loads((server_dir / "server.json").read_text())

    token_rights = {(a["path"], a["role"], a["auth_id"]) for a in description["acls"] if "!" in a["auth_id"]}

    def rights():
        return {(a["path"], a["roleid"], a["ugid"]) for a in fake_state()["state"]["acl"] if a["ugid"] == "homepage@pbs!dashboard" and a["propagate"] is False}

    # Unreadable store: nothing asked of the server.
    server(fresh=True)
    ran, calls, _ = run(unreadable=True)
    assert ran.returncode != 0 and calls == [] and "could not be read" in ran.stderr, ran
    # Fresh: generated, stored, deploy next.
    ran, calls, first = run()
    assert ran.returncode == 0 and first and "next: make homepage-deploy" in ran.stdout, (ran.stdout, ran.stderr)
    users = "proxmox-backup-manager user list --output-format json"
    listed = "proxmox-backup-manager user list-tokens homepage@pbs --output-format json"
    assert calls == [users, "cat /etc/pbs-apply/dashboard-token.json", "/usr/local/sbin/pbs-apply"] and rights() == token_rights, calls
    # Again: kept, nothing generated, the propagate flag corrected when someone changed it.
    state = fake_state()
    for acl in state["state"]["acl"]:
        acl["propagate"] = True
    (server_dir / "server.json").write_text(json.dumps(state))
    ran, _, again = run()
    assert ran.returncode == 0 and again == first and "token kept" in ran.stdout and "generate token" not in ran.stderr, (ran.stdout, ran.stderr)
    assert rights() == token_rights and "(propagate false)" in ran.stderr
    # The token's rights fail after it was generated: its secret is stored, the run fails without "deploy"; the next run
    # (secret in the store) grants the rights without generating another token.
    server(fresh=True)
    store.unlink()
    (server_dir / "fail-token-acl").write_text("")
    ran, _, kept = run()
    assert ran.returncode != 0 and kept and "run this target again" in ran.stderr and "homepage-deploy" not in ran.stdout, (ran.stdout, ran.stderr)
    assert rights() != token_rights
    ran, _, repaired = run()
    assert ran.returncode == 0 and repaired == kept and "generate token" not in ran.stderr and rights() == token_rights, (ran.stdout, ran.stderr)
    # A rebuilt server, the old secret still in the store: the missing token is generated and its secret replaces it.
    server(fresh=True)
    ran, _, rebuilt = run()
    assert ran.returncode == 0 and rebuilt == fake_state()["tokens"]["homepage@pbs!dashboard"] and "generate token homepage@pbs!dashboard" in ran.stderr, (ran.stdout, ran.stderr)
    assert "delete token" not in ran.stderr and rights() == token_rights
    # Rotation only when asked.
    ran, _, rotated = run("HOMEPAGE_PBS_TOKEN_ROTATE=yes")
    assert ran.returncode == 0 and rotated == fake_state()["tokens"]["homepage@pbs!dashboard"] and rights() == token_rights, (ran.stdout, ran.stderr)
    assert "delete token homepage@pbs!dashboard" in ran.stderr and "generate token homepage@pbs!dashboard" in ran.stderr
    # The store lost the key (another store selected, removed by hand) while the token exists: refused, nothing deleted.
    values = json.loads(store.read_text())
    store.write_text(json.dumps({k: v for k, v in values.items() if k != "HOMEPAGE_PBS_TOKEN"}))
    before = fake_state()["tokens"]
    ran, calls, none = run()
    assert ran.returncode != 0 and none is None and calls == [users, listed] and fake_state()["tokens"] == before, (ran, calls)
    assert "exists on 192.168.0.15 but /homepage holds no secret" in ran.stderr and "HOMEPAGE_PBS_TOKEN_ROTATE=yes" in ran.stderr
    # The token list cannot be read (a lock, a PBM error, ssh failing): refused, nothing sent after it, the store unchanged;
    # a failure is never read as "no token".
    for how in ("pbm", "ssh"):
        (server_dir / "fail-list-tokens").write_text(how)
        ran, calls, none = run()
        assert ran.returncode != 0 and none is None and calls == [users, listed] and fake_state()["tokens"] == before, (how, ran, calls)
        assert "could not be read" in ran.stderr and "nothing done" in ran.stderr, ran.stderr
        assert json.loads(store.read_text()) == {k: v for k, v in values.items() if k != "HOMEPAGE_PBS_TOKEN"}
    (server_dir / "fail-list-tokens").unlink()
    store.write_text(json.dumps(values))
    # Only HOMEPAGE_PBS_TOKEN, only a token secret's shape, reaches the store: a value carrying a second line (another
    # key) is refused whole; another key beside a good one is refused and the run fails.
    good = "5ec7e700-0000-4000-8000-0000000000ff"
    for tampered, kept in (({"HOMEPAGE_PBS_TOKEN": good + "\nHOMEPAGE_PERSONAL_SERVICES_B64=c3ludGhldGlj"}, False),
                           ({"HOMEPAGE_PBS_TOKEN": "not-a-token"}, False),
                           ({"HOMEPAGE_PBS_TOKEN": good, "HOMEPAGE_PVE_TOKEN": "synthetic"}, True)):
        before = json.loads(store.read_text())
        (server_dir / "tamper.json").write_text(json.dumps(tampered))
        ran, _, after = run("HOMEPAGE_PBS_TOKEN_ROTATE=yes")
        stored_now = json.loads(store.read_text())
        assert ran.returncode != 0 and "refused, not stored" in ran.stderr and "homepage-deploy" not in ran.stdout, (tampered, ran)
        assert "do not rotate again" in ran.stderr and not any(v and v in ran.stdout + ran.stderr for v in tampered.values()), ran.stderr
        assert set(stored_now) == set(before) and "HOMEPAGE_PERSONAL_SERVICES_B64" not in stored_now, stored_now
        assert stored_now["HOMEPAGE_PBS_TOKEN"] == (good if kept else before["HOMEPAGE_PBS_TOKEN"]), (tampered, stored_now)
        assert stored_now.get("HOMEPAGE_PVE_TOKEN") == before.get("HOMEPAGE_PVE_TOKEN")
    # A description that is not the dashboard token's (store_as changed, another identity granted): refused, no helper run.
    for broken in (dict(description, tokens=[dict(description["tokens"][0], store_as="HOMEPAGE_PVE_TOKEN")]),
                   dict(description, acls=description["acls"] + [{"path": "/", "role": "Admin", "auth_id": "someone@pam"}]),
                   dict(description, users=description["users"] + [{"userid": "other@pbs"}]),
                   dict(description, datastores=[{"name": "x"}])):
        (server_dir / "description.json").write_text(json.dumps(broken))
        ran, calls, _ = run()
        assert ran.returncode != 0 and "/usr/local/sbin/pbs-apply" not in calls and "nothing done" in ran.stderr, (broken, ran)
    (server_dir / "description.json").write_text(json.dumps(description))
    # The check of what the token reads: the secret only on curl's standard input, never in its arguments or the output;
    # one status per path, the system report among them; refused without the secret in the environment.
    curl = work / "bin/curl"
    curl.write_text(f"#!{sys.executable}\n" + """import json, os, sys
with open(os.environ["FAKE_CURL_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "stdin": sys.stdin.read()}) + "\\n")
body = os.environ.get("FAKE_REPORT", "") if sys.argv[-1].endswith("/report") else "{}"
sys.stdout.write(body + "\\n200")
""")
    curl.chmod(0o755)
    log = tmp / "curl.log"
    realm_key = "synthetic-realm-key-Zq9"
    report = '{"data":"openid list: client-id pbs\\nclient-key ' + realm_key + '\\nclient-key again\\n/etc/hosts …"}'
    env = dict(os.environ, PATH=f"{work / 'bin'}:{os.environ['PATH']}", FAKE_CURL_LOG=str(log), HOMEPAGE_PBS_TOKEN="synthetic-token-value",
               FAKE_REPORT=report)
    env.pop("SSO_PBS_CLIENT_SECRET", None)
    check = ["make", "-s", "-f", str(ROOT / "Makefile"), "-C", str(work), "homepage-pbs-token-check"]
    ran = subprocess.run(check, capture_output=True, text=True, env=env)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert ran.returncode == 0 and "synthetic-token-value" not in ran.stdout + ran.stderr, ran
    lines = ran.stdout.splitlines()
    assert lines[:4] == ["200 status/datastore-usage", "200 nodes/localhost/status", "200 nodes/localhost/tasks",
                         "200 nodes/localhost/rrd?timeframe=hour&cf=AVERAGE"] and len(lines) == len(calls) == 5, ran.stdout
    assert lines[4] == ('200 nodes/localhost/report (body not shown): "client-key" named 2 times; the realm\'s client key: '
                        "not compared (SSO_PBS_CLIENT_SECRET not set: add /authentik)"), lines[4]
    assert realm_key not in ran.stdout + ran.stderr and "/etc/hosts" not in ran.stdout, "the body is never shown"
    for secret, verdict in ((realm_key, "PRESENT"), ("another-synthetic-key", "absent")):
        log.unlink()
        ran = subprocess.run(check, capture_output=True, text=True, env=dict(env, SSO_PBS_CLIENT_SECRET=secret))
        assert ran.returncode == 0 and ran.stdout.splitlines()[4].endswith(f"the realm's client key: {verdict}"), ran.stdout
        assert secret not in ran.stdout + ran.stderr and not any(secret in a for c in map(json.loads, log.read_text().splitlines()) for a in c["argv"])
    log.unlink()
    ran = subprocess.run(check, capture_output=True, text=True, env=env)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    for call in calls:
        assert not any("synthetic-token-value" in a for a in call["argv"]) and "-H" in call["argv"] and "@-" in call["argv"], call
        assert call["argv"][0] == "-q", "curl reads no curlrc (a verbose or trace line there would write the header)"
        assert call["stdin"] == "Authorization: PBSAPIToken=homepage@pbs!dashboard:synthetic-token-value\n", call
        assert call["argv"][-1].startswith("https://192.168.0.15:8007/api2/json/"), call
    without = subprocess.run(["make", "-s", "-f", str(ROOT / "Makefile"), "-C", str(work), "homepage-pbs-token-check"], capture_output=True, text=True,
                             env={k: v for k, v in env.items() if k != "HOMEPAGE_PBS_TOKEN"})
    assert without.returncode != 0 and "scripts/secrets.py run /homepage" in without.stderr, without
    # A server without the role's description: nothing done.
    (server_dir / "description.json").write_text(json.dumps(dict(description, tokens=[])))
    ran, calls, _ = run()
    assert ran.returncode != 0 and calls == ["cat /etc/pbs-apply/dashboard-token.json"] and "nothing done" in ran.stderr, ran


def failures_keep_secrets(apply, description):
    """Whatever fails after a token was generated (a refusal, an unexpected CLI answer), the helper's answer still
    carries its secret, and main() prints it with failed: true for the role to write before it stops."""
    fresh = dict(description, tokens=[dict(t, stored=False) for t in description["tokens"]])

    def run_main(fake):
        server = apply.Server(runner=fake, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"},
                              isdir=lambda p: False, mkdir=lambda store, ns: None)
        saved = apply.Server, sys.stdin, sys.stdout
        apply.Server, sys.stdin, sys.stdout = (lambda: server), io.StringIO(json.dumps(fresh)), io.StringIO()
        try:
            code = apply.main()
            return code, json.loads(sys.stdout.getvalue())
        finally:
            apply.Server, sys.stdin, sys.stdout = saved

    class GrantFails(FakePBS):  # the token's rights cannot be granted: a Failure after the token exists
        def __call__(self, argv):
            if argv[1:3] == ["acl", "update"] and "!" in argv[-1]:
                raise apply.Failure("acl update: synthetic refusal")
            return super().__call__(argv)

    class ListBreaks(FakePBS):  # an inferred field is missing: a KeyError, not a Failure
        def __call__(self, argv):
            if argv[1:3] == ["acl", "list"] and any(c[1:3] == ["user", "generate-token"] for c in self.calls):
                self.calls.append(argv)
                return json.dumps([{"path": "/"}])
            return super().__call__(argv)

    class OtherField(FakePBS):  # generate-token answers without "value"
        def __call__(self, argv):
            out = super().__call__(argv)
            return out.replace('"value"', '"secret"') if argv[1:3] == ["user", "generate-token"] else out

    for fake, message in ((GrantFails(), "synthetic refusal"), (ListBreaks(), "KeyError")):
        code, answer = run_main(fake)
        assert code == 1 and answer["failed"] and message in answer["msg"], answer
        assert answer["secrets"] == {n: fake.tokens[t] for n, t in (("PBS_DOKU_LAB_TOKEN_SECRET", "doku-lab@pbs!pve"),
                                                                    ("PBS_EXPORTER_TOKEN", "metrics@pbs!exporter"))}
    code, answer = run_main(OtherField())
    assert code == 1 and "no 'value'" in answer["msg"] and "5ec7e700-0000-4000-8000-000000000001" in answer["secrets"]["PBS_DOKU_LAB_TOKEN_SECRET_UNPARSED"]


def coverage():
    """Every guest of the cluster once: in a job or excluded with a reason; the Windows VMs excluded."""
    listed = [g for job in JOBS["jobs"] for g in job["guests"]] + JOBS["excluded"]
    vmids = [g["vmid"] for g in listed]
    assert len(vmids) == len(set(vmids)) == 34, len(vmids)
    windows = {g["vmid"] for g in JOBS["excluded"] if g["name"].startswith(("w10-", "w11-"))}
    assert windows == {501, 502, 700, 701} and sum(g["gib"] for g in JOBS["excluded"] if g["vmid"] in windows) == 788
    assert all(g.get("reason") for g in JOBS["excluded"]) and all(g.get("why") for job in JOBS["jobs"] for g in job["guests"])
    by_id = {j["id"]: j for j in JOBS["jobs"]}
    recovery = by_id["pbs-recovery-daily"]
    daily = {g["vmid"] for j in JOBS["jobs"] if j["schedule"][0].isdigit() for g in j["guests"]}
    # Recovery-critical (ADR-020, ADR-015) and management guests every night; the PostgreSQL members alone (#1040).
    assert {300, 308, 309, 354, 355, 361, 362, 363, 370, 371, 372, 373} <= daily and recovery["schedule"] == "01:30"
    # The former workstation, stopped and kept (#1040): excluded, its last copy kept on purpose; nothing else is.
    kept = {g["vmid"]: g["kept_copy"] for g in JOBS["excluded"] if "kept_copy" in g}
    assert kept == {100: "2026-12-28"} and 100 not in daily, kept
    assert [by_id[f"pbs-postgresql-0{i}"]["schedule"] for i in (1, 2, 3)] == ["00:00", "00:40", "01:20"]
    assert {g["vmid"] for g in by_id["pbs-media-daily"]["guests"]} == {381, 382, 383, 384, 385}, "the media containers"
    assert 386 in {g["vmid"] for g in JOBS["excluded"]}, "FlareSolverr (#601) holds no data"
    assert round(sum(g["gib"] + g.get("data_gib", 0) for g in recovery["guests"]), 1) == 649.2


# Synthetic key material in the shape proxmox-backup-client writes (`key create --kdf none`): not a real key.
KEY_FP = "ab:" * 31 + "ab"
KEY_DATA = base64.b64encode(b"synthetic-key-data-32-bytes-long").decode()
KEY_JSON = json.dumps({"kdf": None, "created": "2026-12-05T10:00:00Z", "modified": "2026-12-05T10:00:00Z",
                       "data": KEY_DATA, "fingerprint": KEY_FP}, indent=2)
OTHER_KEY_JSON = KEY_JSON.replace(KEY_FP, "cd:" * 31 + "cd")
# The right label, other key bytes: what a mangled copy that still parses looks like.
DAMAGED_KEY_JSON = KEY_JSON.replace(KEY_DATA, base64.b64encode(b"synthetic-key-data-32-bytes-LONG").decode())
PVESM_SANDBOX = []
# The fake pvesm: what pve-storage's PVE/CLI/pvesm.pm does with the options this repository passes. encryption-key and
# master-pubkey are file names (the master key's content is base64-encoded); --password without a value is read from
# standard input when that is not a terminal (PVE/JSONSchema.pm get_options, PVE/PTY.pm read_password).
FAKE_PVESM = """import base64, json, os, sys
args = sys.argv[1:]
record = {"argv": args, "files": {}}
verb = args[0]
name, rest = (args[2], args[3:]) if verb == "add" else (args[1], args[2:])
assert (verb == "add" and args[1] == "pbs") or verb == "set", args
record.update(verb=verb, name=name, options={})
i = 0
while i < len(rest):
    option = rest[i][2:]
    if option == "password" and (i + 1 == len(rest) or rest[i + 1].startswith("--")):
        assert not sys.stdin.isatty()
        record["options"]["password"] = sys.stdin.readline().rstrip("\\n")
        i += 1
        continue
    value = rest[i + 1]
    if option in ("encryption-key", "master-pubkey"):
        record["files"][option] = value
        content = open(value, "rb").read()
        value = base64.b64encode(content).decode() if option == "master-pubkey" else content.decode()
    record["options"][option] = value
    i += 2
with open(os.environ["PVESM_LOG"], "a") as log:
    log.write(json.dumps(record) + "\\n")
"""


def pvesm_sandbox():
    if not PVESM_SANDBOX:
        import atexit
        import shutil
        import tempfile
        directory = Path(tempfile.mkdtemp(prefix="pbs-pvesm-"))
        atexit.register(shutil.rmtree, directory, True)
        (directory / "bin").mkdir()
        (directory / "bin/pvesm").write_text(f"#!{sys.executable}\n" + FAKE_PVESM)
        (directory / "bin/pvesm").chmod(0o755)
        PVESM_SANDBOX.append(directory)
    return PVESM_SANDBOX[0]


PUNCTUATION = set("();<>|&")


def assert_pvesm_shape(command, verbs=(("pvesm", "add", "pbs"), ("pvesm", "set"))):
    """The only form of a remote shell command (ADR-024 item 2, review-066 m2): a fixed prelude, one `read` per value,
    the two fixed file writes, and one pvesm add|set whose words hold no shell operator and no expansion but the two
    file names. Returns the pvesm words."""
    parts = command.split("; ")
    assert parts[:5] == ["set -eu", "umask 077", "d=$(mktemp -d -p /run pbs-pvesm.XXXXXX)", """trap 'rm -rf "$d"' EXIT""",
                         "trap 'exit 129' HUP INT TERM"], command
    rest = parts[5:]
    while rest and rest[0].startswith("IFS= read -r "):
        assert re.fullmatch(r"IFS= read -r (password|encryption_key|master_pubkey)", rest.pop(0)), command
    writes = {"""printf '%s\\n' "$encryption_key" > "$d/key.json\"""", """printf '%s' "$master_pubkey" | base64 -d > "$d/master-public.pem\""""}
    while len(rest) > 1:
        assert rest.pop(0) in writes, command
    match = re.fullmatch(r"""printf '%s\\n' "\$password" \| (pvesm [^;\n]*) --password""", rest[0])
    assert match, command
    lexer = shlex.shlex(match.group(1), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    words = list(lexer)
    assert not [w for w in words if set(w) <= PUNCTUATION], ("a shell operator", words)
    assert not [w for w in words if "\n" in w or "\r" in w], ("a newline in a word", words)
    files = {"--encryption-key": "$d/key.json", "--master-pubkey": "$d/master-public.pem"}
    for i, word in enumerate(words):
        assert "$" not in word and "`" not in word or (words[i - 1] in files and files[words[i - 1]] == word), ("an expansion", word)
    assert any(tuple(words[:len(v)]) == v for v in verbs), words
    return words


def run_pvesm(command, stdin):
    """Runs the remote shell command for real against the fake pvesm: what pvesm received, and the temporary directory
    removed."""
    assert_pvesm_shape(command)
    sandbox = pvesm_sandbox()
    log = sandbox / "pvesm.log"
    log.unlink(missing_ok=True)
    # /run is the node's; here the sandbox stands in for it (the shape above was checked with /run).
    command = command.replace("mktemp -d -p /run ", f"mktemp -d -p {sandbox} ")
    result = subprocess.run(["sh", "-c", command], input=stdin, capture_output=True, text=True,
                            env={"PATH": f"{sandbox / 'bin'}:{os.environ['PATH']}", "PVESM_LOG": str(log), "TMPDIR": str(sandbox)})
    assert result.returncode == 0, result.stderr
    (record,) = [json.loads(line) for line in log.read_text().splitlines()]
    assert not [p for p in sandbox.iterdir() if p.name.startswith("pbs-pvesm.")], "the remote temporary directory is removed"
    assert all(not Path(f).exists() for f in record["files"].values())
    return record
MASTER_B64 = base64.b64encode(b"-----BEGIN PUBLIC KEY-----\nc3ludGhldGlj\n-----END PUBLIC KEY-----\n").decode()
SECRETS = {"password": "synthetic-token-secret", "encryption-key": KEY_JSON, "master-pubkey": MASTER_B64}


class FakeCluster:
    """ssh to pve-management and to the server: pvesh, pvesm and proxmox-backup-manager cert info, from memory.
    A storage keeps what Proxmox VE keeps: the key's fingerprint under encryption-key, 1 under master-pubkey."""

    def __init__(self, fingerprint="aa:" * 31 + "aa", cert_info="json"):
        self.storages, self.jobs, self.backups = [], [], []
        self.fingerprint, self.calls, self.cert_info = fingerprint, [], cert_info
        self.pvesm_argv = []

    def __call__(self, host, command, stdin=None):
        self.calls.append((host, command, stdin))
        text = command if isinstance(command, str) else " ".join(command)
        if host == "192.168.0.15":
            if command == ["proxmox-backup-manager", "cert", "info", "--output-format", "json"]:
                if self.cert_info == "missing":
                    raise PROXMOX.Failure("192.168.0.15: proxmox-backup-manager cert info…: unknown option")
                if self.cert_info == "text":
                    return f"Subject: CN=pbs\nFingerprint (sha256): {self.fingerprint}\n"
                return json.dumps({"fingerprint": self.fingerprint})
            assert command == ["openssl", "x509", "-in", "/etc/proxmox-backup/proxy.pem", "-noout", "-fingerprint", "-sha256"], command
            return f"sha256 Fingerprint={self.fingerprint.upper()}\n"
        assert host == "192.168.0.10"
        if text.startswith("pvesh get /storage"):
            return json.dumps(self.storages)
        if text.startswith("pvesh get /cluster/backup"):
            return json.dumps(self.jobs)
        if text.startswith("pvesh get /nodes/pve-lab/storage/pbs-restore-test/content"):
            return json.dumps(self.backups)
        if text.startswith("pvesh get /nodes/pve-lab/storage/pbs/content"):
            return json.dumps(getattr(self, "main_backups", []))
        if isinstance(command, str):
            # The sensitive values: on standard input, then files and a piped password on pve-management; run for real
            # against a fake pvesm, which also sees its own arguments.
            received = run_pvesm(command, stdin)
            self.pvesm_argv.append(received["argv"])
            options = dict(received["options"])
            if "encryption-key" in options:
                options["_key"] = options["encryption-key"].strip()
                options["encryption-key"] = json.loads(options["_key"])["fingerprint"]
            if "master-pubkey" in options:
                options["_master"], options["master-pubkey"] = options["master-pubkey"], 1
            if received["verb"] == "add":
                self.storages.append({"storage": received["name"], "type": "pbs", **options})
            else:
                next(s for s in self.storages if s["storage"] == received["name"]).update(options)
            return ""
        if text.startswith("pvesh create /cluster/backup"):
            self.jobs.append(dict(zip([w[2:] for w in command[3::2]], command[4::2])))
            return ""
        if text.startswith("pvesh set /cluster/backup/"):
            return ""
        raise AssertionError(f"unexpected command {text}")


def verified_record(path, fingerprint=KEY_FP, drill=True, copies=("phase", "bundle"), data_match=True, paper=False,
                    companion=True, jobs_created_at=None):
    entry = {"copies": {c: {"at": "2026-12-05T12:00:00Z", "data_match": data_match} for c in copies},
             "master_key_checks": {**({"companion": {"at": "2026-12-05T12:00:00Z"}} if companion else {}),
                                   **({"paper": {"at": "2026-12-06"}} if paper else {})}}
    if drill:
        entry["restore_drill"] = {"source": 901}
    if jobs_created_at:
        entry["jobs_created_at"] = jobs_created_at
    path.write_text(json.dumps({"keys": {fingerprint: entry, "ef:" * 31 + "ef": {"restore_drill": {"source": 902}}}}))


def assert_allowed_on_cluster(command):
    if isinstance(command, str):
        assert_pvesm_shape(command)
        return
    assert all(isinstance(w, str) for w in command) and len(command) >= 3, command
    allowed = (command[:2] == ["pvesh", "get"] and re.fullmatch(r"(/[A-Za-z0-9_.-]+)+", command[2]) and ".." not in command[2]
               or command[:3] == ["pvesh", "create", "/cluster/backup"]
               or command[:2] == ["pvesh", "set"] and re.fullmatch(r"/cluster/backup/[A-Za-z0-9_-]+", command[2]))
    assert allowed, f"not an allowed command on the cluster: {command}"


def expect_failure(module, call, *words):
    try:
        call()
    except module.Failure as error:
        assert all(w in str(error) for w in words), (words, str(error))
        return str(error)
    raise AssertionError(f"accepted, expected a refusal naming {words}")


def role_value(expression, defaults, **overrides):
    """A role default (by name) or an expression, rendered as Ansible would, with pbs_clients from pbs.yaml."""
    from jinja2.nativetypes import NativeEnvironment
    env = NativeEnvironment(undefined=jinja2.StrictUndefined)
    values = dict(defaults, pbs_clients=SETTINGS["clients"])
    values.update(overrides)
    for name in ("pbs_namespaces", "pbs_prune_job_ids"):
        if name not in overrides:
            values[name] = env.from_string(defaults[name]).render(**values)
    return values[expression] if expression in values else env.from_string("{{ " + expression + " }}").render(**values)


_ENCRYPTED_JOBS = []


def encrypted_jobs():
    """services/pbs/backup-jobs.yaml as it would be back in the encrypted mode (encrypted: true, nothing else changed),
    for the tests of that mode, which stays in the code for later (#1040)."""
    if not _ENCRYPTED_JOBS:
        import atexit
        text = (ROOT / "services/pbs/backup-jobs.yaml").read_text()
        assert text.count("\n  encrypted: false\n") == 1, "the declaration's mode line"
        handle = tempfile.NamedTemporaryFile("w", suffix="-backup-jobs.yaml", delete=False)
        handle.write(text.replace("\n  encrypted: false\n", "\n  encrypted: true\n"))
        handle.close()
        atexit.register(os.unlink, handle.name)
        _ENCRYPTED_JOBS.append(Path(handle.name))
    return _ENCRYPTED_JOBS[0]


def proxmox(tmp):
    global PROXMOX
    module = PROXMOX = load("pbs_proxmox", "scripts/pbs-proxmox.py")
    document = module.load(encrypted_jobs())  # the encrypted mode; proxmox_unencrypted() tests the file as it is
    client = document["_client"]
    assert client["hosts"][0] == "192.168.0.10" and module.username(client) == "doku-lab@pbs!pve"
    # A storage of its own only below the client's namespace (its ACL propagates there and nowhere else); a job only to a
    # storage of the file; ids once.
    assert [(e["id"], e["namespace"]) for e in module.all_storages(document)] == [
        ("pbs", "doku-lab"), ("pbs-restore-test", "doku-lab/restore-test"), ("pbs-k3s", "doku-lab/k3s")]
    source = yaml.safe_load(module.JOBS.read_text())
    for change, words in ((lambda d: d["storages"][0].update(namespace="k3s"), "is not below the client's"),
                          (lambda d: d["storages"][0].update(namespace="doku-labx/k3s"), "is not below the client's"),
                          (lambda d: d["jobs"][2].update(storage="pbs-restore-test"), "is not a storage of"),
                          (lambda d: d["storages"][0].update(id="pbs"), "used twice"),
                          (lambda d: d["storages"][0].update(namespace="doku-lab/restore-test"),
                           "namespace doku-lab/restore-test is used by two storages"),
                          (lambda d: d["storages"].append(dict(d["storages"][0], id="pbs-k3s-2")),
                           "namespace doku-lab/k3s is used by two storages"),
                          # the mode is declared (#1040): never a default, never a string, one for every storage
                          (lambda d: d["storage"].pop("encrypted"), "storage.encrypted must be declared true or false"),
                          (lambda d: d["storage"].update(encrypted=None), "storage.encrypted must be declared true or false"),
                          (lambda d: d["storage"].update(encrypted="false"), "storage.encrypted must be declared true or false"),
                          (lambda d: d["storage"].update(encrypted=0), "storage.encrypted must be declared true or false"),
                          (lambda d: d["storages"][0].update(encrypted=True), "storage pbs-k3s declares its own mode"),
                          (lambda d: d["restore_test_storage"].update(encrypted=False),
                           "storage pbs-restore-test declares its own mode")):
        changed = copy.deepcopy(source)
        change(changed)
        bad = tmp / "bad-jobs.yaml"
        bad.write_text(yaml.safe_dump(changed))
        expect_failure(module, lambda: module.load(bad), words)
    record = tmp / "key-copies-verified.json"
    same = lambda host: "AA:" * 31 + "AA"
    original = tmp / "keys/master-private.pem"
    cluster_for = lambda fake, **kw: module.Cluster("192.168.0.10", document, runner=fake, fingerprint=kw.pop("presented", same),
                                                    verified=record, master_original=original,
                                                    **{"secrets": dict(SECRETS), "jobs": "create", **kw})
    job_ids = [j["id"] for j in document["jobs"]]
    assert len(job_ids) == 8
    fake = FakeCluster()
    cluster = cluster_for(fake)
    changes = cluster.plan()
    # Encrypted from the first backup: the storages are created with the key and the master public key; the jobs wait.
    assert [(kind, name, sensitive) for kind, name, _, sensitive in changes] == [
        ("storage-create", "pbs", ("password", "encryption-key", "master-pubkey")),
        ("storage-create", "pbs-restore-test", ("password", "encryption-key", "master-pubkey")),
        ("storage-create", "pbs-k3s", ("password", "encryption-key", "master-pubkey"))]
    assert [name for _, name, _, _ in cluster.held] == job_ids
    assert f"storage pbs-k3s: to create on 192.168.0.15 (main, namespace doku-lab/k3s), to encrypt with {KEY_FP}, master public key to write" in cluster.lines
    assert "job pbs-recovery-daily: to create (01:30, 14 guests): held until the key's recovery is verified (no record of the key's recovery)" in cluster.lines
    assert f"storage pbs: to create on 192.168.0.15 (main, namespace doku-lab), to encrypt with {KEY_FP}, master public key to write" in cluster.lines
    # Nothing is written without every sensitive value; each refusal names the store's name for it.
    for missing, name in (("password", "PBS_DOKU_LAB_TOKEN_SECRET"), ("encryption-key", "PBS_DOKU_LAB_ENCRYPTION_KEY"),
                          ("master-pubkey", "PBS_MASTER_PUBKEY")):
        lacking = cluster_for(fake, secrets=dict(SECRETS, **{missing: ""}))
        lacking.plan()
        expect_failure(module, lacking.apply, name, "nothing applied")
    assert not [c for _, c, _ in fake.calls if "pvesm" in str(c)]
    cluster.apply()
    (main_storage,) = [s for s in fake.storages if s["storage"] == "pbs"]
    (test,) = [s for s in fake.storages if s["storage"] == "pbs-restore-test"]
    (k3s,) = [s for s in fake.storages if s["storage"] == "pbs-k3s"]
    assert main_storage["namespace"] == "doku-lab" and main_storage["username"] == "doku-lab@pbs!pve"
    assert test["namespace"] == "doku-lab/restore-test" and test["nodes"] == "pve-lab" and test["namespace"].startswith(main_storage["namespace"] + "/")
    assert k3s["namespace"] == "doku-lab/k3s" and "nodes" not in k3s and k3s["username"] == main_storage["username"], "every node, the same identity"
    for storage in (main_storage, test, k3s):
        assert storage["encryption-key"] == KEY_FP and storage["master-pubkey"] == 1 and storage["_master"] == MASTER_B64
        assert json.loads(storage["_key"]) == json.loads(KEY_JSON) and "\n" not in storage["_key"], "the key file as one line"
        assert storage["password"] == "synthetic-token-secret" and storage["prune-backups"] == "keep-all=1"
        assert storage["fingerprint"] == "aa:" * 31 + "aa"
    commands = [c for _, c, _ in fake.calls if "pvesm" in str(c)]
    assert len(commands) == 3 and not [c for c in commands if "synthetic" in c or "c3ludGhldGlj" in c], "secrets on stdin only"
    # Nor on pvesm's command line on the host, where /proc/<pid>/cmdline is readable by every local account (m5).
    assert len(fake.pvesm_argv) == 3 and not [a for a in fake.pvesm_argv if "synthetic" in " ".join(a) or "c3ludGhldGlj" in " ".join(a)]
    assert fake.pvesm_argv[0][-1] == "--password", "the password option last, without a value: read from standard input"
    assert not fake.jobs, "no job before the key's recovery is verified"
    # Every command run on the cluster is exactly one of the allowed forms (ADR-024 item 2): pvesh get; pvesh create
    # /cluster/backup; pvesh set /cluster/backup/<id>; the pvesm add pbs|set shell command, matched whole.
    for host, command, _ in fake.calls:
        if host == "192.168.0.10":
            assert_allowed_on_cluster(command)
    for bad in (["pvesh", "set", "/cluster/backup/x/../../access"], ["pvesh", "create", "/access/users"], ["pvesh", "delete", "/storage/pbs"],
                ["pvesm", "remove", "pbs"], "x; " + commands[0], commands[0] + "; pvesm remove pbs", commands[0].replace("--password", "--password; id"),
                commands[0].replace("pvesm add pbs pbs", "pvesm add pbs pbs $(id)"),
                # A newline is a command separator to the shell: neither between words nor inside a quoted word.
                commands[0].replace("pvesm add pbs pbs", "pvesm add pbs pbs\nid"),
                commands[0].replace("pvesm add pbs pbs", "pvesm add pbs pbs --content 'backup\nid'"),
                commands[0].replace("trap 'exit 129' HUP INT TERM; ", "")):
        try:
            assert_allowed_on_cluster(bad)
        except AssertionError:
            continue
        raise AssertionError(f"the allow-list accepted {bad}")
    # The record of pbs-restore-test and pbs-key-check releases the jobs, and only when complete and for this key.
    for partial, why in ((dict(drill=False), "no restore with the key recovered"), (dict(copies=("phase",)), "copies not verified: bundle"),
                         (dict(data_match=False), "copies not verified: phase, bundle"),
                         (dict(fingerprint="cd:" * 31 + "cd"), f"no record for key {KEY_FP}")):
        verified_record(record, **partial)
        held = cluster_for(fake)
        assert held.plan() == [] and len(held.held) == 8 and any(why in line for line in held.lines), (partial, held.lines)
    # The original master private key still on the workstation (backed up nightly): held.
    verified_record(record)
    original.parent.mkdir()
    original.write_text("synthetic")
    held = cluster_for(fake)
    assert held.plan() == [] and len(held.held) == 8 and any("master-private.pem is still in .local/pbs/keys" in l for l in held.lines)
    original.unlink()
    # The two storages with different keys (the key not in the environment, so not compared): held, both named.
    split = FakeCluster()
    split.storages = copy.deepcopy(fake.storages)
    split.storages[1]["encryption-key"] = "cd:" * 31 + "cd"
    held = cluster_for(split, secrets=dict(SECRETS, **{"encryption-key": ""}))
    assert held.plan() == [] and any("the storages hold different keys" in l and "pbs-restore-test cd:" in l for l in held.lines), held.lines
    # Only a check with the companion file's master key counts (a self-declared one cannot stand in for it).
    verified_record(record, companion=False)
    held = cluster_for(fake)
    assert held.plan() == [] and any("no check with the companion file's master key" in line for line in held.lines)
    verified_record(record)
    # #1040: verified, a job is still created only when the run says PBS_PROXMOX_JOBS=create
    unsaid = cluster_for(fake, jobs="")
    assert unsaid.plan() == [] and unsaid.create_unsaid == job_ids and len(unsaid.held) == 8
    assert any(l.endswith("held: a job is created only with PBS_PROXMOX_JOBS=create (after the restore test) or held "
                          "with PBS_PROXMOX_JOBS=hold") for l in unsaid.lines), unsaid.lines
    smuggled = cluster_for(fake, jobs="")
    smuggled.plan()
    smuggled.changes.append(("job-create", "pbs-recovery-daily", {}, ()))
    expect_failure(module, smuggled.apply, "a job to create without PBS_PROXMOX_JOBS=create", "nothing applied")
    released = cluster_for(fake)
    assert [kind for kind, *_ in released.plan()] == ["job-create"] * 8 and released.held == []
    assert any("paper copy of the master key: NOT verified yet; job changes are held 7 days after the first job" in line for line in released.lines)
    # The paper copy unchecked: job changes held 7 days after the first job (plan and apply exit 3), or from the start
    # with PBS_PAPER_GATE=yes; before the 7 days the plan names the date.
    import datetime
    at = lambda text: (lambda: datetime.datetime.fromisoformat(text))
    verified_record(record, jobs_created_at="2026-12-06T02:00:00Z")
    early = cluster_for(fake, now=at("2026-12-10T00:00:00+00:00"))
    assert len(early.plan()) == 8 and not early.paper_hold and any("held from 2026-12-13" in line for line in early.lines)
    late = cluster_for(fake, now=at("2026-12-13T03:00:00+00:00"))
    assert late.plan() == [] and late.paper_hold and len(late.held) == 8
    assert any(line.startswith("HOLD: the paper copy of the master key is still not verified 7 days after the first job") for line in late.lines)
    verified_record(record)
    gated = cluster_for(fake, paper_gate=True)
    assert gated.plan() == [] and any("PBS_PAPER_GATE=yes" in line for line in gated.lines) and not gated.paper_hold
    verified_record(record, paper=True, jobs_created_at="2026-11-01T00:00:00Z")
    checked = cluster_for(fake, paper_gate=True)
    assert len(checked.plan()) == 8 and not any("paper copy" in line for line in checked.lines)
    verified_record(record, paper=True)
    released.apply()
    first = json.loads(record.read_text())["keys"][KEY_FP]["jobs_created_at"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", first), "the first job's date is recorded once"
    released.record_first_jobs()
    assert json.loads(record.read_text())["keys"][KEY_FP]["jobs_created_at"] == first
    jobs = {j["id"]: j for j in fake.jobs}
    assert jobs["pbs-recovery-daily"]["vmid"].split(",")[0] == "300" and jobs["pbs-k3s-weekly-01"]["schedule"] == "sun 02:30"
    assert {i: j["storage"] for i, j in jobs.items()} == {i: "pbs-k3s" if i.startswith("pbs-k3s") else "pbs" for i in job_ids}
    assert [jobs[f"pbs-postgresql-0{n}"]["vmid"] for n in (1, 2, 3)] == ["361", "362", "363"]
    assert all(j["notification-mode"] == "notification-system" for j in jobs.values())
    assert "501" not in ",".join(j["vmid"] for j in jobs.values()).split(","), "the Windows VMs are not backed up"
    # During the paper hold, PBS_PAPER_HOLD_OVERRIDE lets job updates through (a safety fix), never creates; the reason
    # and the date are recorded in the key's entry.
    verified_record(record, jobs_created_at="2026-11-01T00:00:00Z")
    saved = [dict(j) for j in fake.jobs]
    recovery = lambda: next(j for j in fake.jobs if j["id"] == "pbs-recovery-daily")
    recovery()["schedule"] = "05:00"
    fake.jobs.pop()
    held_all = cluster_for(fake)
    assert held_all.plan() == [] and held_all.paper_hold and sorted(k for k, *_ in held_all.held) == ["job-create", "job-update"]
    reason = "pbs-recovery-daily: drop a destroyed guest"
    overriding = cluster_for(fake, paper_override=reason, now=at("2026-12-20T09:00:00+00:00"))
    changes = overriding.plan()
    assert [(k, n) for k, n, *_ in changes] == [("job-update", "pbs-recovery-daily")] and [k for k, *_ in overriding.held] == ["job-create"]
    assert any(line.endswith(f"paper hold overridden ({reason})") for line in overriding.lines)
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        overriding.apply()
    assert "paper hold overridden for pbs-recovery-daily" in printed.getvalue()
    entry = json.loads(record.read_text())["keys"][KEY_FP]
    assert entry["paper_hold_overrides"] == [{"at": "2026-12-20T09:00:00Z", "reason": reason, "jobs": ["pbs-recovery-daily"]}]
    assert entry["jobs_created_at"] == "2026-11-01T00:00:00Z", "kept"
    assert module.override_reason(None) is None and module.override_reason("  ") is None and module.override_reason(" x ") == "x"
    for bad in ("two\nlines", "x" * 201):
        expect_failure(module, lambda: module.override_reason(bad), "PBS_PAPER_HOLD_OVERRIDE")
    # The record is written atomically: no temporary file is left beside it.
    assert [p.name for p in record.parent.iterdir() if p.name.startswith(f".{record.name}.")] == []
    before = record.read_text()
    try:
        module.write_json(record, {"unserializable": object()})
    except TypeError:
        pass
    assert record.read_text() == before, "a failed write leaves the record whole"
    assert [p.name for p in record.parent.iterdir() if p.name.startswith(f".{record.name}.")] == [], "and no temporary file"
    fake.jobs[:] = saved
    verified_record(record, paper=True)
    # Applied: the next plan is empty; a job of the cluster not in the file is left alone; the key is not needed to plan.
    fake.jobs.append({"id": "operator-own", "schedule": "sat 12:00"})
    again = cluster_for(fake, presented=lambda host: "aa:" * 31 + "aa", secrets=dict(SECRETS, **{"encryption-key": ""}))
    assert again.plan() == [] and "job operator-own: on the cluster without an entry here (left alone)" in again.lines
    assert f"storage pbs: no change, encryption key {KEY_FP} (not compared: PBS_DOKU_LAB_ENCRYPTION_KEY is not in the environment)" in again.lines
    # A drifted job is updated, never recreated.
    recovery()["schedule"] = "02:00"
    assert cluster_for(fake).plan() == [("job-update", "pbs-recovery-daily", {"schedule": "01:30"}, ())]
    # #1040: PBS_PROXMOX_JOBS=hold holds a job update too, and no word is needed for one
    held_update = cluster_for(fake, jobs="hold")
    assert held_update.plan() == [] and [(k, n) for k, n, *_ in held_update.held] == [("job-update", "pbs-recovery-daily")]
    assert "job pbs-recovery-daily: to update schedule: held for this run (PBS_PROXMOX_JOBS=hold)" in held_update.lines
    assert cluster_for(fake, jobs="").plan() == [("job-update", "pbs-recovery-daily", {"schedule": "01:30"}, ())]
    recovery()["schedule"] = "01:30"
    # Another key in the store than on the cluster: refused, the cluster's backups would lose their key.
    expect_failure(module, cluster_for(fake, secrets=dict(SECRETS, **{"encryption-key": OTHER_KEY_JSON})).plan, "another key", "refused")
    # A storage made before encryption gets the key and the master key, and its jobs wait again for the record.
    plain = FakeCluster()
    plain.storages = [{k: v for k, v in s.items() if k not in ("encryption-key", "master-pubkey", "_key", "_master")} for s in fake.storages]
    record.unlink()
    upgrade = cluster_for(plain)
    assert [(k, n, s) for k, n, _, s in upgrade.plan()] == [(("storage-update", sid, ("password", "encryption-key", "master-pubkey")))
                                                           for sid in ("pbs", "pbs-restore-test", "pbs-k3s")]
    assert (f"storage pbs: to encrypt with {KEY_FP}, backups made before stay unencrypted, master public key to write, "
            "token secret to write") in upgrade.lines, upgrade.lines
    upgrade.apply()
    assert all(s["encryption-key"] == KEY_FP and s["master-pubkey"] == 1 for s in plain.storages)
    # Refusals: a certificate on the network that is not the server's own; a storage of that name of another type.
    expect_failure(module, cluster_for(FakeCluster(), presented=lambda host: "bb:" * 31 + "bb").plan, "not the server's own")
    other = FakeCluster()
    other.storages.append({"storage": "pbs", "type": "nfs"})
    expect_failure(module, cluster_for(other).plan, "not a Proxmox Backup Server storage")
    # The certificate read with openssl when cert info has no JSON form (or no such command): same check, same refusal.
    for form in ("text", "missing"):
        for presented, accepted in (("aa:" * 31 + "aa", True), ("bb:" * 31 + "bb", False)):
            cluster = cluster_for(FakeCluster(cert_info=form), presented=lambda host: presented)
            try:
                cluster.plan()
                assert accepted, form
            except module.Failure as error:
                assert not accepted and "not the server's own" in str(error), (form, error)
    # A storage of that name pointing at another server, datastore, user or namespace is refused, never repointed.
    for key, value in (("server", "192.168.0.99"), ("username", "root@pam"), ("datastore", "old"), ("namespace", "")):
        elsewhere = FakeCluster()
        elsewhere.storages.append(dict(fake.storages[0], **{key: value}))
        expect_failure(module, cluster_for(elsewhere).plan, "points elsewhere", key)
    # A rebuilt server (new certificate): the storages are updated with the fingerprint and the token secret, which
    # travels on standard input; the key is not sent again (the storage has it).
    rebuilt = FakeCluster(fingerprint="cc:" * 31 + "cc")
    rebuilt.storages, rebuilt.jobs = copy.deepcopy(fake.storages), copy.deepcopy(fake.jobs)
    verified_record(record)
    cluster = cluster_for(rebuilt, presented=lambda host: "cc:" * 31 + "cc", secrets=dict(SECRETS, password="new-synthetic-secret"))
    assert [(k, n, o, s) for k, n, o, s in cluster.plan()] == [("storage-update", sid, {"fingerprint": "cc:" * 31 + "cc"}, ("password",))
                                                              for sid in ("pbs", "pbs-restore-test", "pbs-k3s")]
    assert "storage pbs: to update fingerprint, token secret to write" in cluster.lines
    cluster.apply()
    assert all(s["password"] == "new-synthetic-secret" and s["fingerprint"] == "cc:" * 31 + "cc" for s in rebuilt.storages)
    assert not [c for _, c, _ in rebuilt.calls if "new-synthetic-secret" in str(c)], "the secret never on a command line here"
    # After pbs-configure replaced the token, only the secret differs: PBS_PROXMOX_SET_PASSWORD writes it.
    assert cluster_for(rebuilt, presented=lambda host: "cc:" * 31 + "cc").plan() == []
    forced = cluster_for(rebuilt, presented=lambda host: "cc:" * 31 + "cc", set_password=True, secrets=dict(SECRETS, password="third-synthetic-secret"))
    assert forced.plan() == [("storage-update", sid, {}, ("password",)) for sid in ("pbs", "pbs-restore-test", "pbs-k3s")]
    forced.apply()
    assert all(s["password"] == "third-synthetic-secret" for s in rebuilt.storages)
    # Values pbs-configure / pbs-keys could not store yet are newer than the environment's; the file is read as data.
    newer = tmp / "new-secrets.env"
    newer.write_text("PBS_DOKU_LAB_TOKEN_SECRET=from-file\n$(touch /tmp/never)=x\nnot a line\n")
    picked = module.secrets_for(client, document["_encryption"], {"PBS_DOKU_LAB_TOKEN_SECRET": "from-env", "PBS_MASTER_PUBKEY": "m"}, newer)
    assert picked == {"password": "from-file", "encryption-key": "", "master-pubkey": "m"}
    # The key's bytes, not its label: a KDF-protected key, short key data or data that is not base64 are refused.
    assert module.key_material(KEY_JSON) == (KEY_FP, b"synthetic-key-data-32-bytes-long")
    for broken, words in ((KEY_JSON.replace('"kdf": null', '"kdf": "scrypt"'), "KDF"), (KEY_JSON.replace(KEY_DATA, "c2hvcnQ="), "5 bytes"),
                          (KEY_JSON.replace(KEY_DATA, "not base64!"), "not base64")):
        expect_failure(module, lambda: module.key_material(broken), words)
    # The read-only plan with the automation token: it checks its privileges first and names what is missing, and runs
    # nothing over SSH (nothing as root, not even on the server).
    class FakeApi:
        def __init__(self, privileges):
            self.privileges, self.paths = privileges, []

        def get(self, api_path, **params):
            path = api_path
            self.paths.append((path, params))
            if path == "/access/permissions":
                return {params["path"]: {p: 1 for p in self.privileges.get(params["path"], [])}}
            return json.loads(fake(("192.168.0.10"), ["pvesh", "get", path, "--output-format", "json"]))

    full = {"/": ["Sys.Audit"], "/storage/pbs": ["Datastore.Audit"], "/storage/pbs-restore-test": ["Datastore.Audit"],
            "/storage/pbs-k3s": ["Datastore.Audit"]}
    assert module.required_privileges(document) == full
    no_ssh = lambda host, command, stdin=None: (_ for _ in ()).throw(AssertionError(f"ssh in API mode: {command}"))
    for lacking, words in (("/", ("Sys.Audit on /",)), ("/storage/pbs", ("Datastore.Audit on /storage/pbs",))):
        api = FakeApi({k: v for k, v in full.items() if k != lacking})
        expect_failure(module, module.Cluster("192.168.0.10", document, runner=no_ssh, fingerprint=same, api=api, verified=record).plan, *words)
    api = FakeApi(full)
    read_only = module.Cluster("192.168.0.10", document, runner=no_ssh, fingerprint=lambda host: "aa:" * 31 + "aa", api=api,
                               verified=record, secrets=dict(SECRETS))
    assert read_only.plan() == [] and any("compared with what port 8007 presents only" in line for line in read_only.lines)
    assert {p for p, _ in api.paths} == {"/access/permissions", "/storage", "/cluster/backup"}
    # Only the client's hosts; apply never with --api; the gate first.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PBS_")}
    for argv, extra, message in ((["apply"], {"PBS_PROXMOX_APPROVED": "yes", "PBS_PROXMOX_HOST": "192.168.0.99"}, "not one of the hosts"),
                                 (["apply", "--api"], {"PBS_PROXMOX_APPROVED": "yes"}, "--api is read-only"),
                                 (["plan", "--api"], {"PROXMOX_VE_ENDPOINT": ""}, "PROXMOX_VE_ENDPOINT")):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/pbs-proxmox.py"), *argv], capture_output=True, text=True,
                                env={**{k: v for k, v in env.items() if k != "PROXMOX_VE_API_TOKEN"}, **extra})
        assert result.returncode == 1 and message in result.stderr, (argv, result.stderr)
    source = (ROOT / "scripts/pbs-proxmox.py").read_text()
    assert not re.search(r"pvesm (remove|delete)|pvesh delete|qm destroy|notifications", source), "never removes; no notification objects"


def keys(tmp):
    """scripts/pbs-keys.py on a fake container: what is created, where it goes, the recovery check and its record."""
    module = load("pbs_keys", "scripts/pbs-keys.py")
    calls = []

    def container(settings, lines, workdir, env_names=(), interactive=None, recovered=KEY_JSON):
        script = " && ".join(lines)
        calls.append((script, env_names, interactive, {n: os.environ.get(n) for n in env_names}))
        assert "PBS_PASSWORD" not in script and "synthetic" not in script, "values pass by name, never in the command"
        if "key create --kdf none /work/encryption-key.json" in script:
            (workdir / "encryption-key.json").write_text(KEY_JSON)
        if "key create-master-key" in script:
            assert interactive is True, "the master passphrase is typed"
            (workdir / "master-public.pem").write_text("-----BEGIN PUBLIC KEY-----\nsynthetic\n-----END PUBLIC KEY-----\n")
            (workdir / "master-private.pem").write_text("-----BEGIN ENCRYPTED PRIVATE KEY-----\nsynthetic\n-----END ENCRYPTED PRIVATE KEY-----\n")
            assert "key paperkey /work/master-private.pem --output-format text > /work/master-paperkey.txt" in script
            (workdir / "master-paperkey.txt").write_text("paper\n")
        if "import-with-master-key" in script:
            assert "--master-keyfile /work/master-private.pem --encrypted-keyfile /work/rsa-encrypted.key --kdf none" in script
            assert 'restore "$PBS_SNAPSHOT" rsa-encrypted.key' in script and (workdir / "master-private.pem").is_file()
            (workdir / "recovered.json").write_text(container.recovered)
        return 0
    container.recovered = KEY_JSON
    works = []

    def work():
        path = tmp / f"work-{len(works)}"
        path.mkdir()
        works.append(path)
        return path

    store = tmp / "secret-store"

    def keys_for(environ, **kw):
        return module.Keys(settings=SETTINGS, runner=container, environ=environ, keys=tmp / "keys", new_keys=tmp / "new-keys.env",
                           record=tmp / "record.json", now=lambda: "2026-12-05T12:00:00Z", work=work, store_file=store, **kw)

    # create: the key and the master key pair; the store gets the key and the public half, the private half and its
    # paper copy stay in .local/pbs/keys (0600); the working directory is removed.
    assert keys_for({}).create() == 0
    stored = PROXMOX.read_env_file(tmp / "new-keys.env")
    assert set(stored) == {"PBS_DOKU_LAB_ENCRYPTION_KEY", "PBS_MASTER_PUBKEY"} and PROXMOX.key_fingerprint(stored["PBS_DOKU_LAB_ENCRYPTION_KEY"]) == KEY_FP
    assert base64.b64decode(stored["PBS_MASTER_PUBKEY"]).startswith(b"-----BEGIN PUBLIC KEY-----")
    assert "PRIVATE" not in (tmp / "new-keys.env").read_text(), "the master private key never goes to the store"
    assert sorted(p.name for p in (tmp / "keys").iterdir()) == ["master-paperkey.txt", "master-private.pem", "master-public.pem"]
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in (tmp / "keys").iterdir())
    assert not any(p.exists() for p in works), "the working directory is removed"
    expect_failure(module, keys_for({}).create, "not stored yet", "nothing created")
    (tmp / "new-keys.env").unlink()
    # Never a second master key while one exists; a second client gets only its key; nothing when the store has both.
    expect_failure(module, keys_for({}).create, "master-private.pem exists", "nothing created")
    calls.clear()
    assert keys_for({"PBS_MASTER_PUBKEY": "m"}).create() == 0 and "create-master-key" not in calls[0][0]
    assert set(PROXMOX.read_env_file(tmp / "new-keys.env")) == {"PBS_DOKU_LAB_ENCRYPTION_KEY"}
    (tmp / "new-keys.env").unlink()
    calls.clear()
    assert keys_for({"PBS_MASTER_PUBKEY": "m", "PBS_DOKU_LAB_ENCRYPTION_KEY": KEY_JSON}).create() == 0 and not calls
    # check: the key recovered with the master key from the restore test's newest backup equals the storage's and the
    # copy's; each copy is recorded; a difference records nothing.
    document = PROXMOX.load(encrypted_jobs())
    fake = FakeCluster()
    fake.storages = [{"storage": "pbs-restore-test", "type": "pbs", "server": "192.168.0.15", "datastore": "main",
                      "username": "doku-lab@pbs!pve", "namespace": "doku-lab/restore-test", "fingerprint": "aa:" * 31 + "aa",
                      "encryption-key": KEY_FP, "master-pubkey": 1}]
    fake.backups = [{"volid": "pbs-restore-test:backup/vm/901/2026-12-05T10:00:00Z", "content": "backup", "ctime": 2},
                    {"volid": "pbs-restore-test:backup/vm/901/2026-12-04T10:00:00Z", "content": "backup", "ctime": 1}]
    fake.storages.append(dict(fake.storages[0], storage="pbs", namespace="doku-lab"))
    fake.storages.append(dict(fake.storages[0], storage="pbs-k3s", namespace="doku-lab/k3s"))
    cluster = PROXMOX.Cluster("192.168.0.10", document, runner=fake)
    # The original master key in .local/pbs/keys is refused (also through a link to it): a recovery copy is exercised.
    original = tmp / "keys/master-private.pem"
    (tmp / "recovery").mkdir()
    master = tmp / "recovery/master-private.pem"
    master.write_text(original.read_text())
    (tmp / "recovery/link.pem").symlink_to(original)
    environ = {"PBS_DOKU_LAB_TOKEN_SECRET": "synthetic-token-secret", "PBS_DOKU_LAB_ENCRYPTION_KEY": KEY_JSON}
    store.write_text("phase\n")
    for given in (original, tmp / "recovery/link.pem", tmp / "keys/../keys/master-private.pem"):
        expect_failure(module, lambda: keys_for(environ).check(cluster, "phase", given, "companion"), "the original master key")
    expect_failure(module, lambda: keys_for(environ).check(cluster, "phase", tmp / "absent.pem", "companion"), "no master private key")
    expect_failure(module, lambda: keys_for({"PBS_DOKU_LAB_ENCRYPTION_KEY": KEY_JSON}).check(cluster, "phase", master, "companion"), "PBS_DOKU_LAB_TOKEN_SECRET")
    # The copy's label must be the active store's (.local/secret-store): bundle only with the recovery store selected.
    for word, copy_label in (("phase", "bundle"), ("recovery", "phase"), ("", "phase"), ("infisical", "bundle")):
        store.write_text(word + "\n")
        expect_failure(module, lambda: keys_for(environ).check(cluster, copy_label, master, "companion"), "the active store")
    # As scripts/secrets.py: SECRET_STORE in the environment first, the file only without it.
    store.write_text("phase\n")
    error = expect_failure(module, lambda: keys_for(dict(environ, SECRET_STORE="recovery")).check(cluster, "phase", master, "companion"),
                           "the active store is 'recovery'", "SECRET_STORE in the environment")
    assert module.active_store(store, {"SECRET_STORE": "recovery"}) == "recovery" and module.active_store(store, {"SECRET_STORE": ""}) == "phase"
    assert module.active_store(store, {}) == "phase"
    calls.clear()
    assert keys_for(environ).check(cluster, "phase", master, "companion") == 0
    script, names, _, values = calls[0]
    assert set(names) == {"PBS_PASSWORD", "PBS_FINGERPRINT", "PBS_REPOSITORY", "PBS_NS", "PBS_SNAPSHOT"}
    assert values["PBS_SNAPSHOT"] == "vm/901/2026-12-05T10:00:00Z" and values["PBS_NS"] == "doku-lab/restore-test", "the newest backup"
    assert values["PBS_REPOSITORY"] == "doku-lab@pbs!pve@192.168.0.15:main" and values["PBS_PASSWORD"] == "synthetic-token-secret"
    assert "PBS_PASSWORD" not in os.environ or os.environ["PBS_PASSWORD"] != "synthetic-token-secret", "restored after the run"
    store.write_text("recovery\n")
    keys_for(environ).check(cluster, "bundle", master, "paper")
    entry = json.loads((tmp / "record.json").read_text())["keys"][KEY_FP]
    assert set(entry["copies"]) == {"phase", "bundle"} and all(c["data_match"] is True for c in entry["copies"].values())
    assert set(entry["master_key_checks"]) == {"companion", "paper"}
    # Optional once a job has run: the same check against the newest backup of the client's storage (namespace doku-lab).
    store.write_text("phase\n")
    expect_failure(module, lambda: keys_for(environ).check(cluster, "phase", master, "companion", "pbs"), "no backup on pbs", "first job")
    expect_failure(module, lambda: keys_for(environ).check(cluster, "phase", master, "companion", "local"), "--from-storage")
    fake.main_backups = [{"volid": "pbs:backup/vm/100/2026-12-07T01:30:00Z", "content": "backup", "ctime": 2},
                         {"volid": "pbs:backup/ct/300/2026-12-06T01:30:00Z", "content": "backup", "ctime": 1}]
    calls.clear()
    assert keys_for(environ).check(cluster, "phase", master, "companion", "pbs") == 0
    values = calls[0][3]
    assert values["PBS_SNAPSHOT"] == "vm/100/2026-12-07T01:30:00Z" and values["PBS_NS"] == "doku-lab", "the client's namespace"
    entry = json.loads((tmp / "record.json").read_text())["keys"][KEY_FP]
    assert entry["master_key_checks"]["companion"]["storage"] == "pbs" and entry["copies"]["bundle"]["storage"] == "pbs-restore-test"
    store.write_text("recovery\n")
    before = (tmp / "record.json").read_text()
    # A recovered key with another label, a copy with another label, a copy with the right label and other key bytes
    # (damaged): refused, nothing recorded.
    container.recovered = OTHER_KEY_JSON
    expect_failure(module, lambda: keys_for(environ).check(cluster, "bundle", master, "companion"), "fingerprints differ")
    container.recovered = KEY_JSON
    expect_failure(module, lambda: keys_for(dict(environ, PBS_DOKU_LAB_ENCRYPTION_KEY=OTHER_KEY_JSON)).check(cluster, "bundle", master, "companion"), "fingerprints differ")
    expect_failure(module, lambda: keys_for(dict(environ, PBS_DOKU_LAB_ENCRYPTION_KEY=DAMAGED_KEY_JSON)).check(cluster, "bundle", master, "companion"),
                   "not the same key data", "damaged")
    container.recovered = DAMAGED_KEY_JSON
    expect_failure(module, lambda: keys_for(environ).check(cluster, "bundle", master, "companion"), "not the same key data")
    container.recovered = KEY_JSON
    # A storage of the cluster with another key, or none: refused, for every storage of the declaration (pbs-k3s too).
    for index in range(3):
        for other in ("cd:" * 31 + "cd", None):
            fake.storages[index]["encryption-key"] = other
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                expect_failure(module, lambda: keys_for(environ).check(cluster, "bundle", master, "companion"),
                               "fingerprints differ" if other or index else "not encrypted")
            if other or index:
                shown = json.loads(printed.getvalue())
                assert set(shown) >= {"pbs", "pbs-restore-test", "pbs-k3s"} and shown[fake.storages[index]["storage"]] == other
            fake.storages[index]["encryption-key"] = KEY_FP
    assert (tmp / "record.json").read_text() == before, "a failed check records nothing"
    # The record is keyed by the key's fingerprint: another key's entry never resets this one.
    keys_for(environ).write_record("cd:" * 31 + "cd", restore_drill={"source": 901})
    keys = json.loads((tmp / "record.json").read_text())["keys"]
    assert keys["cd:" * 31 + "cd"] == {"restore_drill": {"source": 901}} and keys[KEY_FP] == entry
    # Working directories left by a killed run (its process gone) are removed; a live run's are not.
    (tmp / "sweep").mkdir()
    dead, alive = tmp / "sweep/pbs-work-999999999-x", tmp / f"sweep/pbs-work-{os.getpid()}-y"
    dead.mkdir()
    alive.mkdir()
    (dead / "recovered.json").write_text("synthetic")
    assert module.sweep([tmp / "sweep"]) == [dead] and alive.is_dir() and not dead.exists()
    # forget-check: the cluster's token asks PBS to forget the newest restore-test snapshot; only a 403 passes.
    # Then a snapshot that cannot exist in every other namespace the cluster writes to (doku-lab, doku-lab/k3s).
    asked = []

    def forgetting(answer, probes=("refused", "Error: permission check failed. (403)")):
        def run(settings, lines, workdir, env_names=(), interactive=None):
            script = " && ".join(lines)
            assert 'snapshot forget "$PBS_SNAPSHOT" --ns "$PBS_NS"' in script and "synthetic" not in script
            # The declared repository and namespace, never the live storage's.
            assert os.environ["PBS_REPOSITORY"] == "doku-lab@pbs!pve@192.168.0.15:main", os.environ["PBS_REPOSITORY"]
            asked.append((os.environ["PBS_NS"], os.environ["PBS_SNAPSHOT"]))
            real = os.environ["PBS_NS"] == "doku-lab/restore-test"
            if real:
                assert os.environ["PBS_SNAPSHOT"] == "vm/901/2026-12-05T10:00:00Z"
            else:
                assert os.environ["PBS_SNAPSHOT"] == "ct/0/2000-01-01T00:00:00Z", "never a real snapshot outside the restore test"
            result, error = answer if real else probes
            (workdir / "result").write_text(result + "\n")
            (workdir / "forget.err").write_text(error)
            return 0
        return module.Keys(settings=SETTINGS, runner=run, environ=environ, keys=tmp / "keys", record=tmp / "record.json", work=work)
    assert forgetting(("refused", "Error: permission check failed. (403)")).forget_check(cluster) == 0
    assert [ns for ns, _ in asked] == ["doku-lab/restore-test", "doku-lab", "doku-lab/k3s"]
    expect_failure(module, lambda: forgetting(("refused", "Error: permission check failed. (403)"),
                                              ("refused", "Error: no such snapshot")).forget_check(cluster),
                   "namespace 'doku-lab'", "Modify or Prune")
    gone = [s for s in fake.storages if s["storage"] != "pbs-k3s"]
    saved_storages, fake.storages = fake.storages, gone
    expect_failure(module, lambda: forgetting(("refused", "403")).forget_check(cluster), "pbs-k3s is not on the cluster")
    fake.storages = saved_storages
    # A live storage that is not the declared one (pbs-k3s registered without its namespace: the probe would test the
    # root namespace; or pointing at another server: the token would go there) is refused before anything is asked.
    for field, value, shown in (("namespace", "", "namespace ''"), ("server", "192.0.2.9", "server '192.0.2.9'"),
                                ("datastore", "other", "datastore 'other'"), ("username", "root@pam!x", "username 'root@pam!x'")):
        fake.storages = [dict(s, **{field: value}) if s["storage"] == "pbs-k3s" else s for s in saved_storages]
        asked.clear()
        expect_failure(module, lambda: forgetting(("refused", "Error: permission check failed. (403)")).forget_check(cluster),
                       "storage pbs-k3s exists and points elsewhere", shown, "nothing was asked")
        assert asked == [], field
    # A live storage without a fingerprint: a Failure naming it, before anything is asked (no KeyError).
    fake.storages = [{k: v for k, v in s.items() if k != "fingerprint"} if s["storage"] == "pbs-k3s" else s for s in saved_storages]
    asked.clear()
    expect_failure(module, lambda: forgetting(("refused", "Error: permission check failed. (403)")).forget_check(cluster),
                   "storage pbs-k3s has no fingerprint", "make pbs-proxmox-apply")
    assert asked == []
    fake.storages = saved_storages
    expect_failure(module, lambda: forgetting(("removed", "")).forget_check(cluster), "PBS REMOVED", "before any job")
    # A probe that PBS accepts (it holds Modify or Prune there): fails loudly, before the next namespace is asked.
    asked.clear()
    expect_failure(module, lambda: forgetting(("refused", "Error: permission check failed. (403)"), ("removed", "")).forget_check(cluster),
                   "PBS ACCEPTED the forget of ct/0/2000-01-01T00:00:00Z in namespace 'doku-lab'", "Modify or Prune", "before any job")
    assert [ns for ns, _ in asked] == ["doku-lab/restore-test", "doku-lab"]
    expect_failure(module, lambda: forgetting(("refused", "Error: connection refused")).forget_check(cluster), "not for permissions")
    # Only PBS's refusal counts: a local permission error (the client could not read a file) fails the check.
    local = "Error: unable to open file - Permission denied (os error 13)"
    expect_failure(module, lambda: forgetting(("refused", local)).forget_check(cluster), "not for permissions")
    expect_failure(module, lambda: forgetting(("refused", "Error: permission check failed. (403)"), ("refused", local)).forget_check(cluster),
                   "namespace 'doku-lab'", "did not refuse the forget for permissions")
    for refusal in ("Error: permission check failed.", "Error: HTTP Error 403 Forbidden: permission check failed"):
        assert forgetting(("refused", refusal), ("refused", refusal)).forget_check(cluster) == 0, refusal
    for other in ("Error: snapshot 1403 not found", "Permission denied (publickey)", "403"):
        assert not module.Keys.PBS_REFUSAL.search(other), other
    expect_failure(PROXMOX, lambda: PROXMOX.key_fingerprint('{"data": "x"}'), "no key data or no fingerprint")
    expect_failure(PROXMOX, lambda: PROXMOX.key_fingerprint("not json"), "not a proxmox-backup-client key file")
    lines = " && ".join(module.install_lines(SETTINGS))
    assert f"proxmox-backup-client={SETTINGS['encryption']['client_package_version']}" in lines and "sha256sum -c" in lines


def proxmox_unencrypted(tmp):
    """The mode the file declares (#1040): storages without a key or master public key, the jobs created at once, every
    other check kept; a storage that shows a key is refused, never stripped; a job is created only with
    PBS_PROXMOX_JOBS=create and PBS_PROXMOX_JOBS=hold holds the jobs for a run; back to encrypted, the plan says the
    earlier backups stay unencrypted, and it is refused while a job is enabled and the key's recovery unverified."""
    module = PROXMOX
    document = module.load()
    assert document["storage"]["encrypted"] is False
    record = tmp / "key-copies-verified.json"
    cluster_for = lambda fake, doc=document, **kw: module.Cluster(
        "192.168.0.10", doc, runner=fake, fingerprint=lambda host: "AA:" * 31 + "AA", verified=record,
        master_original=tmp / "keys/master-private.pem",
        **{"secrets": {"password": "synthetic-token-secret"}, "jobs": "create", **kw})
    job_ids = [j["id"] for j in document["jobs"]]
    fake = FakeCluster()
    cluster = cluster_for(fake)
    changes = cluster.plan()
    assert [(kind, name, sensitive) for kind, name, _, sensitive in changes] == [
        ("storage-create", "pbs", ("password",)), ("storage-create", "pbs-restore-test", ("password",)),
        ("storage-create", "pbs-k3s", ("password",))] + [("job-create", i, ()) for i in job_ids]
    assert not cluster.held and not record.exists(), "no job waits for a key record"
    assert "storage pbs: to create on 192.168.0.15 (main, namespace doku-lab), unencrypted (declared)" in cluster.lines
    assert any(line.startswith("encryption: none (declared") for line in cluster.lines), cluster.lines
    assert "job pbs-recovery-daily: to create (01:30, 14 guests)" in cluster.lines
    assert "job pbs-postgresql-02: to create (00:40, 1 guest)" in cluster.lines
    # the other checks stay: another server's certificate, a repointed storage
    expect_failure(module, cluster_for(FakeCluster(fingerprint="bb:" * 31 + "bb")).plan, "is not the server's own")
    elsewhere = FakeCluster()
    elsewhere.storages = [{"storage": "pbs", "type": "pbs", "server": "192.168.0.99", "datastore": "main",
                           "username": "doku-lab@pbs!pve", "namespace": "doku-lab"}]
    expect_failure(module, cluster_for(elsewhere).plan, "refused")
    # PBS_PROXMOX_JOBS=hold: the storages alone, the jobs reported held for this run
    hold = cluster_for(FakeCluster(), jobs="hold")
    assert [kind for kind, *_ in hold.plan()] == ["storage-create"] * 3 and len(hold.held) == 8
    assert "job pbs-k3s-weekly-01: to create (sun 02:30, 1 guest): held for this run (PBS_PROXMOX_JOBS=hold)" in hold.lines
    hold.apply()
    assert not hold.run.jobs and len(hold.run.storages) == 3
    # apply: no key and no master public key on any storage, no key secret needed; then the jobs
    cluster.apply()
    assert len(fake.storages) == 3 and [j["id"] for j in fake.jobs] == job_ids
    for storage in fake.storages:
        assert "encryption-key" not in storage and "master-pubkey" not in storage and storage["password"] == "synthetic-token-secret"
    assert not [a for a in fake.pvesm_argv if "--encryption-key" in a or "--master-pubkey" in a]
    for host, command, _ in fake.calls:
        if host == "192.168.0.10":
            assert_allowed_on_cluster(command)
    again = cluster_for(fake)
    assert again.plan() == [] and not again.held
    assert "storage pbs: no change" in again.lines and "job pbs-media-daily: no change" in again.lines
    # a registered storage that shows a key, or a master public key, is refused: never stripped by omission
    for shown, words in (({"encryption-key": KEY_FP}, f"storage pbs-k3s is encrypted (key {KEY_FP})"),
                         ({"master-pubkey": 1}, "storage pbs-k3s is encrypted (a master public key)")):
        keyed = FakeCluster()
        keyed.storages = [dict(s) for s in fake.storages]
        keyed.storages[2].update(shown)
        expect_failure(module, cluster_for(keyed).plan, words, "declares it unencrypted")
    # back to encrypted (a declared change), while the jobs exist and are enabled and the key's recovery is not
    # verified: refused (jobs that exist are updated, never held back, and would write with an unrecovered key)
    encrypted = module.load(encrypted_jobs())
    expect_failure(module, cluster_for(fake, doc=encrypted, secrets=dict(SECRETS)).plan,
                   "would be encrypted while job", "pbs-postgresql-01", "is enabled", "disable those jobs first")
    # one enabled job is enough to refuse
    for job in fake.jobs[1:]:
        job["enabled"] = "0"
    expect_failure(module, cluster_for(fake, doc=encrypted, secrets=dict(SECRETS)).plan, "while job pbs-postgresql-01 is enabled")
    # every job disabled: the storages get the key, the plan says the earlier backups stay unencrypted, and the jobs'
    # changes (enabled again) wait for the key's record
    fake.jobs[0]["enabled"] = "0"
    back = cluster_for(fake, doc=encrypted, secrets=dict(SECRETS))
    assert [(kind, sensitive) for kind, _, _, sensitive in back.plan()] == [
        ("storage-update", ("password", "encryption-key", "master-pubkey"))] * 3
    assert f"storage pbs: to encrypt with {KEY_FP}, backups made before stay unencrypted, master public key to write, token secret to write" in back.lines, back.lines
    assert [(k, n) for k, n, *_ in back.held] == [("job-update", i) for i in job_ids]
    # with the key's recovery verified, enabled jobs do not stop it
    for job in fake.jobs:
        job["enabled"] = "1"
    verified_record(record)
    assert len(cluster_for(fake, doc=encrypted, secrets=dict(SECRETS)).plan()) == 3
    record.unlink()
    # the environment: PBS_PROXMOX_JOBS is create, hold or unset, nothing else
    saved = os.environ.get("PBS_PROXMOX_JOBS")
    os.environ["PBS_PROXMOX_JOBS"] = "yes"
    try:
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            assert module.main(["plan"]) == 1
        assert "PBS_PROXMOX_JOBS is create, hold or unset, not 'yes'" in err.getvalue(), err.getvalue()
        # main() on a fresh cluster (#1040): without the word, plan names the jobs and exits 2, apply refuses and
        # writes nothing, not even the storages; with PBS_PROXMOX_JOBS=create every job is created
        os.environ.pop("PBS_PROXMOX_JOBS")
        fresh = FakeCluster()
        real = module.Cluster
        module.Cluster = lambda host, doc, **kw: real(host, doc, runner=fresh, fingerprint=lambda h: "AA:" * 31 + "AA",
                                                      verified=record, master_original=tmp / "keys/master-private.pem", **kw)
        approved = {"PBS_PROXMOX_APPROVED": "yes", "PBS_DOKU_LAB_TOKEN_SECRET": "synthetic-token-secret"}
        saved_env = {k: os.environ.get(k) for k in approved}
        os.environ.update(approved)
        try:
            for command, code in (("plan", 2), ("apply", 1)):
                err, out = io.StringIO(), io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                    assert module.main([command]) == code, (command, err.getvalue())
                assert "job pbs-postgresql-01, " in err.getvalue() and "say PBS_PROXMOX_JOBS=create" in err.getvalue()
                assert ("nothing applied" in err.getvalue()) == (command == "apply")
            assert not fresh.storages and not fresh.jobs, "a refused apply writes nothing"
            os.environ["PBS_PROXMOX_JOBS"] = "create"
            with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                assert module.main(["apply"]) == 0, err.getvalue()
            assert [j["id"] for j in fresh.jobs] == job_ids and len(fresh.storages) == 3
        finally:
            module.Cluster = real
            for k, v in saved_env.items():
                os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
    finally:
        if saved is None:
            os.environ.pop("PBS_PROXMOX_JOBS", None)
        else:
            os.environ["PBS_PROXMOX_JOBS"] = saved


def capacity():
    """scripts/pbs-capacity.py on the inventory the declaration records (2026-12-04): PBS's prune selection, disks from
    each guest's configuration, per node, estimate, retention, no verdict without every guest's use."""
    module = load("pbs_capacity", "scripts/pbs-capacity.py")
    gib = module.GIB
    import datetime
    # PBS's prune selection: the options in order, each only on periods no previous option kept (PBS docs, "Prune").
    day = lambda d, h=2: datetime.datetime(2027, 3, 1, h) - datetime.timedelta(days=d)
    two_a_day = [day(d, h) for d in range(10) for h in (2, 14)]
    kept = module.prune_keep(two_a_day, {"keep-last": 1, "keep-daily": 2})
    assert kept == [day(0, 14), day(1, 14), day(2, 14)], "keep-last takes today's newest; keep-daily skips today, the newest of each older day"
    daily_runs = [day(d) for d in range(400)]
    keep = {"keep-last": 3, "keep-daily": 7, "keep-weekly": 4, "keep-monthly": 3}  # the first retention, as reference
    kept = module.prune_keep(daily_runs, keep)
    assert len(kept) == 17 and kept[:10] == daily_runs[:10], "3 last + 7 daily + 4 weekly + 3 monthly: stacked, not overlapping"
    assert len({t.isocalendar()[:2] for t in kept[10:14]}) == 4 and len({(t.year, t.month) for t in kept[14:]}) == 3
    weekly_runs = [t for t in daily_runs if t.weekday() == 6]
    assert len(module.prune_keep(weekly_runs, keep)) == 17, "keep-daily keeps seven more weekly snapshots, one per day it ran"
    factors = module.retention_factors(keep)
    assert factors["daily"]["snapshots"] == 17 and factors["weekly"]["snapshots"] == 17
    assert 3.5 < factors["daily"][0.02] < 3.9 and 4.6 < factors["weekly"][0.02] < 5.1, factors
    fewer = module.retention_factors(dict(keep, **{"keep-monthly": 1}))
    assert 0.30 < 1 - fewer["daily"][0.02] / factors["daily"][0.02] < 0.36, "keep-monthly 3 to 1: about a third less"
    # The retention the guide's rule chose (keep-daily >= 7, keep-weekly >= 2, the longest history under the 80% alert
    # at 2%/day for the measurement of 2026-12-05; at equal size and history the fewest daily-spaced snapshots, the
    # lead's tie-break): the role's, 14 snapshots of a daily job (10 daily-spaced), the oldest about 61 days
    # old; the k3s namespace keeps its last two weekly images.
    chosen = module.retention()
    assert chosen == {"keep-last": 3, "keep-daily": 7, "keep-weekly": 3, "keep-monthly": 1}, "the role's pbs_prune"
    # #1040: one job per etcd member, the namespace's retention for each (a PBS prune keeps per backup group, a guest)
    assert module.job_retentions(JOBS) == {j["id"]: {"keep-last": 2} if j["id"].startswith("pbs-k3s-weekly") else chosen
                                           for j in JOBS["jobs"]}
    daily = module.retention_factors(chosen)["daily"]
    k3s = module.retention_factors({"keep-last": 2})["weekly"]
    assert (daily["snapshots"], daily["oldest_days"], k3s["snapshots"], k3s["oldest_days"]) == (14, 61, 2, 7)
    # The alternative 3/14/2/1 models the same size and history with 17 daily-spaced snapshots instead of 10: the
    # tie-break takes the fewer (a block rewritten every day is stored once per daily-spaced snapshot; the model does not
    # see it).
    alternative = module.retention_factors({"keep-last": 3, "keep-daily": 14, "keep-weekly": 2, "keep-monthly": 1})["daily"]
    assert (alternative["snapshots"], alternative["oldest_days"]) == (20, 61)
    assert all(abs(alternative[r] - daily[r]) < 1e-9 for r in (0.01, 0.02, 0.05)), "equal modelled size"
    # The guide's arithmetic: the measured 202.9 GiB, split by job from the three published totals (77.8 GiB weekly,
    # 125.1 GiB daily), stays under 400 GiB at 2%/day with 1.1 GiB to spare; the first retention did not fit.
    assert round(125.1 * daily[0.02] + 77.8 * k3s[0.02], 1) == 398.9 and round(125.1 * daily[0.01] + 77.8 * k3s[0.01], 1) == 300.9
    first = {r: 125.1 * factors["daily"][r] + 77.8 * factors["weekly"][r] for r in (0.01, 0.02, 0.05)}
    assert [round(first[r]) for r in (0.01, 0.02, 0.05)] == [528, 852, 1478], "the published totals of 2026-12-05"
    # --prune: a what-if for every job, or for one job; refusals name what is wrong.
    assert module.parse_prune(["keep-daily=7,keep-weekly=2", "pbs-k3s-weekly-01:keep-last=3"], ["pbs-k3s-weekly-01"]) == (
        {"keep-daily": 7, "keep-weekly": 2}, {"pbs-k3s-weekly-01": {"keep-last": 3}})
    what_if = module.retentions_for(JOBS, ["keep-daily=7,keep-weekly=2", "pbs-k3s-weekly-01:keep-last=1"])
    assert what_if == {j["id"]: {"keep-last": 1} if j["id"] == "pbs-k3s-weekly-01" else {"keep-daily": 7, "keep-weekly": 2}
                       for j in JOBS["jobs"]}
    for bad, words in ((["nope:keep-last=1"], "no job 'nope'"), (["keep-forever=1"], "is not keep-"), (["keep-last=x"], "is not keep-"),
                       (["keep-last=0"], "keeps nothing")):
        try:
            module.parse_prune(bad, list(what_if))
            raise AssertionError(bad)
        except SystemExit as error:
            assert words in str(error), (bad, error)
    assert module.schedule_kind("sun 02:30") == "weekly" and module.schedule_kind("01:30") == "daily"
    # Disks from the configuration: all of a VM's but CD-ROMs and backup=0; a container's rootfs and backup=1 mount points.
    vm = {"scsi0": "local-lvm:vm-361-disk-0,size=16G", "scsi1": "local-lvm:vm-361-disk-1,iothread=1,size=40G",
          "ide2": "local:iso/x.iso,media=cdrom,size=600M", "scsi2": "local-lvm:vm-361-disk-2,backup=0,size=100G",
          "efidisk0": "local-lvm:vm-361-disk-3,efitype=4m,size=528K", "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0", "ide0": "none,media=cdrom"}
    included, excluded = module.disks("qemu", vm)
    assert [k for k, _ in included] == ["efidisk0", "scsi0", "scsi1"] and abs(sum(v for _, v in included) - 56.0005) < 0.001
    assert excluded == [("scsi2", 100.0, "backup=0")]
    ct = {"rootfs": "local-lvm:vm-381-disk-0,size=8G", "mp0": "local-lvm:vm-381-disk-1,mp=/data,backup=1,size=10G",
          "mp1": "local-lvm:vm-381-disk-2,mp=/cache,size=50G", "mp2": "/mnt/nas,mp=/media"}
    included, excluded = module.disks("lxc", ct)
    assert included == [("mp0", 10.0), ("rootfs", 8.0)] and [k for k, *_ in excluded] == ["mp1", "mp2"]
    # The cluster as the declaration records it; each guest's configuration with its boot and data disks.
    guests = [g for job in JOBS["jobs"] for g in job["guests"]]
    resources = [{"vmid": g["vmid"], "name": g["name"], "node": g["node"], "type": g["kind"], "maxdisk": int(g["gib"] * gib),
                  "disk": int(g.get("used", 0) * gib), "status": "running"} for g in guests]
    resources += [{"vmid": g["vmid"], "name": g["name"], "node": g["node"], "type": g["kind"], "maxdisk": int(g["gib"] * gib), "disk": 0}
                  for g in JOBS["excluded"]]
    resources += [{"vmid": 950, "name": "new-guest", "node": "pve-lab", "type": "qemu", "maxdisk": 32 * gib, "disk": 0},
                  {"vmid": 9000, "name": "template", "node": "pve-lab", "type": "qemu", "maxdisk": 8 * gib, "disk": 0, "template": 1},
                  {"id": "storage/pve-lab/local", "type": "storage"}]
    by_id = {g["vmid"]: g for g in guests}

    discard = {"on": False}
    unreadable = set()

    def config(node, kind, vmid):
        g = by_id[vmid]
        if vmid in unreadable:
            return None
        if kind == "lxc":
            return {"rootfs": f"local-lvm:vm-{vmid}-disk-0,size={g['gib']}G"}
        flag = ",discard=on" if discard["on"] else ""
        found = {"scsi0": f"local-lvm:vm-{vmid}-disk-0{flag},size={g['gib']}G", "ide2": "none,media=cdrom"}
        if g.get("data_gib"):
            found["scsi1"] = f"local-lvm:vm-{vmid}-disk-1{flag},size={g['data_gib']}G"
        return found

    def fs(name, mountpoint, used, total, serial, kind="ext4"):
        """One file system of a get-fsinfo answer, as qemu-ga reports it: dev is the partition, serial the disk's."""
        return {"name": name, "mountpoint": mountpoint, "type": kind, "used-bytes": int(used * gib), "total-bytes": int(total * gib),
                "disk": [{"dev": f"/dev/{name}", "serial": serial, "bus-type": "scsi", "bus": 0, "target": 0, "unit": 0}]}

    def answer(used_gib, vmid, keys=None):
        """A get-fsinfo answer for a VM of the declaration: one file system filling each of its disks (or only `keys`),
        with QEMU's default SCSI serials; the used space on the first."""
        g = by_id[vmid]
        sizes = {"scsi0": g["gib"], **({"scsi1": g["data_gib"]} if g.get("data_gib") else {})}
        return {"result": [fs(f"sd{chr(97 + i)}1", f"/m{i}", used_gib if i == 0 else 0, sizes[key] * 0.97,
                              f"0QEMU_QEMU_HARDDISK_drive-{key}") for i, key in enumerate(keys or sizes)]}

    containers = sum(g.get("used", 0) for g in guests if g["kind"] == "lxc")
    vms = sum(g["gib"] + g.get("data_gib", 0) for g in guests if g["kind"] == "qemu")
    assert sum(g.get("data_gib", 0) for g in guests) == 420, "pg-01..03 40 GiB each, storage-01 300 GiB"
    result = module.estimate(resources, JOBS, 500, config=config)
    assert result["total"]["guests"] == 25 and [g["vmid"] for g in result["unlisted_guests"]] == [950]
    assert abs(result["first_backup_gib"]["low"] - containers) < 0.2 and abs(result["first_backup_gib"]["high"] - containers - vms) < 0.5
    assert abs(result["total"]["allocated"] - sum(g["gib"] + g.get("data_gib", 0) for g in guests)) < 0.5, "second disks counted"
    assert sum(n["guests"] for n in result["nodes"].values()) == 25 and set(result["nodes"]) == {"pve-management", "pve-core", "pve-compute", "pve-lab"}, "pve-infra emptied (#1101)"
    assert result["allocation_from_maxdisk_only"] == [] and len(result["use_unknown"]) == sum(g["kind"] == "qemu" for g in guests)
    # Without the configuration: maxdisk (the boot disk), and the guests named.
    boot_only = module.estimate(resources, JOBS, 500)
    assert boot_only["total"]["allocated"] < result["total"]["allocated"] - 419 and len(boot_only["allocation_from_maxdisk_only"]) == 25
    # A running VM's use comes from its agent (get-fsinfo): each device once, read-only images left out; no answer, unknown.
    fsinfo = {"result": [{"name": "sda1", "mountpoint": "/", "type": "ext4", "used-bytes": 6 * gib, "total-bytes": 20 * gib},
                         {"name": "sda1", "mountpoint": "/var/lib/x", "type": "ext4", "used-bytes": 6 * gib, "total-bytes": 20 * gib},
                         {"name": "loop0", "mountpoint": "/snap/core", "type": "squashfs", "used-bytes": 1 * gib, "total-bytes": 1 * gib},
                         {"name": "sdb", "mountpoint": "/data", "type": "xfs", "used-bytes": 2 * gib, "total-bytes": 40 * gib}]}
    assert module.agent_used(fsinfo) == 8.0 and module.agent_used({"result": []}) is None and module.agent_used("refused") is None
    # Disks are matched by serial (serial=, or QEMU's default drive-<key> for SCSI), never counted.
    assert module.expected_serial("scsi1", "local-lvm:vm-1-disk-1,size=8G") == "drive-scsi1"
    assert module.expected_serial("virtio1", "local-lvm:vm-1-disk-1,serial=data1,size=8G") == "data1"
    assert module.expected_serial("virtio1", "local-lvm:vm-1-disk-1,size=8G") is None and module.expected_serial("sata0", "x,size=8G") is None
    assert module.serial_matches("0QEMU_QEMU_HARDDISK_drive-scsi1", "drive-scsi1") and not module.serial_matches("0QEMU_QEMU_HARDDISK_drive-scsi10", "drive-scsi1")
    assert module.agent_disk_cover(fsinfo) == [], "no serial, no match"
    for r in resources:
        if r.get("vmid") == 308:
            r["status"] = "stopped"
    asked = []

    class Source:
        answers = {390: answer(8.0, 390)}

        def resources(self):
            return resources

        def config(self, node, kind, vmid):
            return config(node, kind, vmid)

        def fsinfo(self, node, vmid):
            asked.append(vmid)
            return self.answers.get(vmid)

    # The agent's figure is what vzdump reads only with every data disk reported and discard=on: otherwise unknown.
    without_discard = module.estimate(resources, JOBS, 500, fsinfo=Source().fsinfo, config=config)
    assert "no discard=on on scsi0" in without_discard["why_unknown"][390] and 390 in without_discard["use_unknown"]
    assert without_discard["why_unknown"][308] == "not running" and without_discard["why_unknown"][355] == "no agent answer"
    discard["on"] = True
    asked.clear()
    with_agent = module.estimate(resources, JOBS, 500, fsinfo=Source().fsinfo, config=config)
    assert 308 not in asked and 390 in asked and not [v for v in asked if v in (306, 307, 381)], "only running VMs ask their agent"
    assert 390 not in with_agent["use_unknown"] and 390 not in with_agent["why_unknown"]
    assert abs(with_agent["first_backup_gib"]["low"] - containers - 8.0) < 0.2 and abs(with_agent["first_backup_gib"]["high"] - (containers + vms - 64 + 8)) < 0.5
    Source.answers = {390: answer(8.0, 390), 361: answer(5.0, 361, keys=["scsi0"])}
    partial = module.estimate(resources, JOBS, 500, fsinfo=Source().fsinfo, config=config)
    assert partial["why_unknown"][361].startswith("the agent reports no file system on scsi1 (serial drive-scsi1)"), partial["why_unknown"]
    # review-066 round 4: storage-01 (350), a cloud-image boot disk with / and /boot/efi (two partitions, one disk) and
    # a raw 300 GiB scsi1, all discard=on: two file systems, but nothing on scsi1, so the use is unknown.
    boot = "0QEMU_QEMU_HARDDISK_drive-scsi0"
    two_partitions = {"result": [fs("sda1", "/", 3, 15.4, boot), fs("sda15", "/boot/efi", 0.01, 0.1, boot, "vfat")]}
    vm, why = module.vm_use(two_partitions, config("pve-compute", "qemu", 350), [("scsi0", 16.0), ("scsi1", 300.0)])
    assert vm == 0.0 and "no file system on scsi1" in why, why
    # A mounted disk marked backup=0 cannot stand in for a raw included one.
    found = {"scsi0": "l:vm-1-disk-0,discard=on,size=16G", "scsi1": "l:vm-1-disk-1,discard=on,size=100G",
             "scsi2": "l:vm-1-disk-2,discard=on,backup=0,size=100G"}
    included, _ = module.disks("qemu", found)
    stand_in = {"result": [fs("sda1", "/", 3, 15.5, boot), fs("sdc1", "/scratch", 50, 97, "0QEMU_QEMU_HARDDISK_drive-scsi2")]}
    assert "no file system on scsi1" in module.vm_use(stand_in, found, included)[1]
    # A disk partly covered (a partition left raw, an LVM PV with free extents): unknown. virtio-blk without serial=:
    # unknown; with serial=: matched.
    partly = {"result": [fs("sda1", "/", 3, 15.5, boot), fs("sdb1", "/data", 10, 40, "0QEMU_QEMU_HARDDISK_drive-scsi1")]}
    assert "cover 40 of 100 GiB" in module.vm_use(partly, found, included)[1]
    virtio = {"virtio0": "l:vm-1-disk-0,discard=on,size=16G", "virtio1": "l:vm-1-disk-1,discard=on,size=50G"}
    on_virtio = {"result": [fs("vda1", "/", 3, 15.5, "boot0"), fs("vdb1", "/d", 1, 49, "data1")]}
    assert "virtio0 has no serial" in module.vm_use(on_virtio, virtio, module.disks("qemu", virtio)[0])[1]
    virtio = {"virtio0": "l:vm-1-disk-0,discard=on,serial=boot0,size=16G", "virtio1": "l:vm-1-disk-1,discard=on,serial=data1,size=50G"}
    assert module.vm_use(on_virtio, virtio, module.disks("qemu", virtio)[0]) == (4.0, None)
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        assert module.main([], source=Source()) == 0
    text = out.getvalue()
    assert "first backup:" in text and "with retention, 2%/day changed" in text and "950 new-guest on pve-lab" in text
    assert "w11-game" not in text, "excluded guests are not unlisted"
    assert "fits" not in text and text.count("no verdict: the use or the disks of some guests are unknown") == 3, "no verdict from an estimate without agent data"
    assert "VM 361: use unknown, the agent reports no file system on scsi1" in text and "VM 308: use unknown, not running" in text
    assert "assumptions:" in text and "pbs-k3s-weekly-03: stored over first backup on the worst day" in text
    assert "no credit for deduplication across guests" in text
    assert "  pbs-recovery-daily (daily, keep-last 3, keep-daily 7, keep-weekly 3, keep-monthly 1): 14 guests" in text
    assert "  pbs-postgresql-01 (daily, keep-last 3, keep-daily 7, keep-weekly 3, keep-monthly 1): 1 guests" in text
    assert "  pbs-k3s-weekly-02 (weekly, keep-last 2): 1 guests" in text and "up to 2 snapshots, the oldest 7 days" in text
    # Every guest's use known (308 running, every agent reporting every disk, discard=on): a verdict.
    resources[[r.get("vmid") for r in resources].index(308)]["status"] = "running"
    Source.answers = {g["vmid"]: answer(1.0, g["vmid"]) for g in guests if g["kind"] == "qemu"}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert module.main([], source=Source()) == 0
    assert "no verdict" not in out.getvalue() and "fits under the 80% alert" in out.getvalue()
    # --json: per node and per job (the used GiB of each job stated, not derived), nothing per guest but the VMIDs
    # whose use is unknown; --from-json recomputes it without reading the cluster, with --prune as a what-if.
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert module.main(["--json"], source=Source()) == 0
    saved = json.loads(out.getvalue())
    assert set(saved["jobs"]) == {j["id"] for j in JOBS["jobs"]} and len(saved["jobs"]) == 8
    assert abs(sum(j["used_known"] for j in saved["jobs"].values()) - saved["total"]["used_known"]) < 0.3
    assert saved["jobs"]["pbs-k3s-weekly-01"]["retention"] == {"keep-last": 2} and saved["jobs"]["pbs-k3s-weekly-01"]["kind"] == "weekly"
    assert saved["jobs"]["pbs-postgresql-03"]["kind"] == "daily"
    assert "guests" not in json.dumps({k: v for k, v in saved.items() if k not in ("nodes", "jobs", "total")}).replace("unlisted_guests", "")

    class Untouchable:
        def __getattr__(self, name):
            raise AssertionError(f"--from-json read the cluster ({name})")

    with tempfile.TemporaryDirectory() as tmp:
        measured = Path(tmp) / "capacity.json"
        measured.write_text(out.getvalue())
        again = io.StringIO()
        with contextlib.redirect_stdout(again):
            assert module.main(["--from-json", str(measured), "--json"], source=Untouchable()) == 0
        assert json.loads(again.getvalue()) == saved, "the same result from the saved measurement"
        what_if = io.StringIO()
        with contextlib.redirect_stdout(what_if):
            assert module.main(["--from-json", str(measured), "--prune", "keep-daily=7,keep-weekly=2", "--prune",
                                "pbs-k3s-weekly-01:keep-last=1"], source=Untouchable()) == 0
        assert "pbs-recovery-daily (daily, keep-daily 7, keep-weekly 2)" in what_if.getvalue()
        assert "pbs-k3s-weekly-01 (weekly, keep-last 1)" in what_if.getvalue()
        # Each job's guests as declared when measured: a saved measurement is recomputed only for the same jobs and guests.
        declaration = yaml.safe_load(module.JOBS.read_text())
        assert {name: row["vmids"] for name, row in saved["jobs"].items()} == {
            job["id"]: sorted(g["vmid"] for g in job["guests"]) for job in declaration["jobs"]}
        assert [saved["jobs"][f"pbs-k3s-weekly-0{n}"]["vmids"] for n in (1, 2, 3)] == [[310], [311], [312]]

        def refused_for(change, *words):
            changed = copy.deepcopy(declaration)
            change(changed)
            other = Path(tmp) / "backup-jobs.yaml"
            other.write_text(yaml.safe_dump(changed))
            with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as printed:
                assert module.main(["--from-json", str(measured), "--file", str(other)], source=Untouchable()) == 1
            assert printed.getvalue() == "" and "measure again" in err.getvalue(), err.getvalue()
            for word in words:
                assert word in err.getvalue(), (word, err.getvalue())

        k3s = lambda d: next(j for j in d["jobs"] if j["id"] == "pbs-k3s-weekly-03")
        daily = lambda d: next(j for j in d["jobs"] if j["id"] == "pbs-recovery-daily")
        refused_for(lambda d: daily(d)["guests"].append(k3s(d)["guests"].pop()), "job pbs-k3s-weekly-03: guests removed [312]",
                    "job pbs-recovery-daily: guests added [312]")
        refused_for(lambda d: d["jobs"].append(dict(k3s(d), id="pbs-new-weekly", guests=[{"vmid": 999, "name": "new"}])),
                    "job pbs-new-weekly is not in the measurement")
        refused_for(lambda d: d["jobs"].remove(k3s(d)), "job pbs-k3s-weekly-03 of the measurement is not in the declaration")
        no_list = copy.deepcopy(saved)
        del no_list["jobs"]["pbs-media-daily"]["vmids"]
        measured.write_text(json.dumps(no_list))
        refused_for(lambda d: None, "job pbs-media-daily has no guest list in the measurement")
        # --from-json reads no cluster: --ssh with it is refused, nothing printed on stdout.
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as printed:
            assert module.main(["--from-json", str(measured), "--ssh", "192.168.0.10"], source=Untouchable()) == 2
        assert "--ssh with it is refused" in err.getvalue() and printed.getvalue() == ""
        measured.write_text(json.dumps({k: v for k, v in saved.items() if k != "jobs"}))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            assert module.main(["--from-json", str(measured)], source=Untouchable()) == 1
        assert "measure again" in err.getvalue()
    # A guest whose configuration cannot be read (here a container: its mount points would count as nothing): no verdict.
    unreadable.add(381)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert module.main([], source=Source()) == 0
    assert "fits" not in out.getvalue() and "configuration not readable: 381" in out.getvalue()
    unreadable.clear()
    discard["on"] = False
    for r in resources:
        r.pop("status", None)
    preview = module.render(module.estimate(resources, JOBS, 500, config=config))
    return result, preview


class FakeKeys:
    def __init__(self, recovered=KEY_JSON):
        self.recovered, self.records, self.asked = recovered, [], []

    def recover(self, storage, snapshot, master_key, client):
        self.asked.append((storage["storage"], snapshot, master_key, client["name"]))
        if self.recovered is None:
            raise PROXMOX.Failure("proxmox-backup-client failed")
        return self.recovered

    def write_record(self, fingerprint, **updates):
        self.records.append((fingerprint, updates))

    def refuse_original(self, master_key):
        if str(master_key).startswith("/synthetic/keys/"):
            raise PROXMOX.Failure(f"{master_key} is the original master key")


class FakeLab:
    """ssh to pve-lab and to the server for the restore test: a running disposable VM 901 with an agent, the encrypted
    storage pbs-restore-test, and the drill's temporary storage when the test adds it."""

    def __init__(self, marker_survives=True, target_exists=False, drill_exists=False, keyed=True):
        self.vms = {901: {"vmid": 901, "name": "lab-disp-01", "status": "running"}}
        if target_exists:
            self.vms[999] = {"vmid": 999, "name": "someone-elses", "status": "stopped"}
        self.storages = [{"storage": "pbs-restore-test", "type": "pbs", "server": "192.168.0.15", "datastore": "main",
                          "username": "doku-lab@pbs!pve", "namespace": "doku-lab/restore-test", "fingerprint": "aa:" * 31 + "aa",
                          **({"encryption-key": KEY_FP, "master-pubkey": 1} if keyed else {})}]
        if drill_exists:
            self.storages.append({"storage": "pbs-key-drill", "type": "pbs"})
        self.files, self.backups, self.calls, self.marker_survives, self.restored_from = {}, [], [], marker_survives, None
        self.pvesm_argv = []
        self.restore_fails = self.no_net0 = False   # #824: qmrestore refused; a config without net0

    def __call__(self, host, command, stdin=None):
        self.calls.append((host, command, stdin))
        if host == "192.168.0.15":
            # as the server took it on 2026-12-27 (4.2.16); `proxmox-backup-manager verify` refuses --ns there
            assert command == ["proxmox-backup-debug", "api", "create", "/admin/datastore/main/verify", "--ns", "doku-lab/restore-test",
                               "--ignore-verified", "true"], command
            for backup in self.backups:
                backup["verification"] = {"state": "ok"}
            return ""
        assert host == "192.168.0.16"
        if isinstance(command, str):
            assert "--master-pubkey" not in command
            received = run_pvesm(command, stdin)
            assert received["verb"] == "add" and received["name"] == "pbs-key-drill"
            self.pvesm_argv.append(received["argv"])
            options = dict(received["options"])
            options["encryption-key"] = json.loads(options["encryption-key"])["fingerprint"]
            self.storages.append({"storage": received["name"], **options})
            return ""
        c = command
        if c[:3] == ["pvesh", "get", "/storage"]:
            return json.dumps(self.storages)
        if c[:3] == ["pvesm", "remove", "pbs-key-drill"]:
            self.storages = [s for s in self.storages if s["storage"] != "pbs-key-drill"]
            return ""
        if c[:3] == ["pvesh", "get", "/nodes/pve-lab/qemu"]:
            return json.dumps(list(self.vms.values()))
        if c[:2] == ["qm", "agent"]:
            if int(c[2]) not in self.vms or self.vms[int(c[2])]["status"] != "running":
                raise RESTORE.Stop(1, "agent not running")
            return ""
        if c[:3] == ["qm", "guest", "exec"]:
            vmid, script = int(c[3]), c[-1]
            if script.startswith("echo "):
                self.files[vmid] = script.split()[1]
                return json.dumps({"exitcode": 0})
            return json.dumps({"exitcode": 0, "out-data": (self.files.get(901, "") if self.marker_survives else "other") + "\n"})
        if c[0] == "vzdump":
            assert c[1] == "901" and c[c.index("--storage") + 1] == "pbs-restore-test"
            self.backups.append({"volid": "pbs-restore-test:backup/vm/901/2026-12-04T10:00:00Z", "content": "backup", "ctime": 1})
            return ""
        if c[:3] == ["pvesh", "get", "/nodes/pve-lab/storage/pbs-restore-test/content"]:
            return json.dumps(self.backups)
        if c[0] == "qmrestore":
            assert c[2] == "999" and "--unique" in c
            if self.restore_fails:
                # another run's VM appears at the target, named as the source: qmrestore refuses (#824)
                self.vms[999] = {"vmid": 999, "name": "lab-disp-01", "status": "running"}
                raise RESTORE.Stop(1, "qmrestore: unable to restore VM 999 - VM 999 already exists")
            self.restored_from = c[1]
            drill = [s for s in self.storages if s["storage"] == c[1].split(":")[0]]
            assert drill, "restored from a registered storage"
            if drill[0]["storage"] == "pbs-key-drill" or drill[0].get("encryption-key"):
                assert drill[0]["encryption-key"] == KEY_FP, "restored through a storage holding the recovered key"
            self.vms[999] = {"vmid": 999, "name": "lab-disp-01", "status": "stopped"}
            return ""
        if c[:3] == ["pvesh", "get", "/nodes/pve-lab/qemu/999/config"]:
            return json.dumps({} if self.no_net0 else {"net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0"})
        if c[:3] == ["qm", "set", "999"]:
            assert c[c.index("--net0") + 1].endswith(",link_down=1"), "the copy is cut from the network"
            self.vms[999]["name"] = c[c.index("--name") + 1]
            return ""
        if c[:2] == ["qm", "start"]:
            self.vms[int(c[2])]["status"] = "running"
            return ""
        if c[:2] == ["qm", "stop"]:
            assert c[2] == "999"
            self.vms[999]["status"] = "stopped"
            return ""
        if c[:2] == ["qm", "destroy"]:
            assert c[2] == "999" and self.vms[999]["name"] in ("pbs-restore-test", "lab-disp-01")
            del self.vms[999]
            return ""
        raise AssertionError(f"unexpected command {c}")


def restore_test():
    global RESTORE
    RESTORE = load("pbs_restore_test", "scripts/pbs-restore-test.py")
    environ = {"PBS_DOKU_LAB_TOKEN_SECRET": "synthetic-token-secret"}
    test = lambda lab, keys=None, master="/synthetic/master-private.pem", **kw: RESTORE.RestoreTest(
        runner=lab, sleep=lambda s: None, nonce="synthetic-nonce", keys=keys or FakeKeys(), master_key=master, environ=environ,
        **{"master_source": "companion", "jobs": encrypted_jobs(), **kw})
    # Unencrypted, as declared (#1040): no master key, no drill, the copy restored from the storage itself
    plain = lambda lab, keys_: RESTORE.RestoreTest(runner=lab, sleep=lambda s: None, nonce="synthetic-nonce", keys=keys_,
                                                   environ=environ)
    lab, keys_ = FakeLab(keyed=False), FakeKeys()
    result = plain(lab, keys_).test(901)
    assert result["exit_code"] == 0 and result["result"] == "restore test passed" and result["encrypted"] is False, result
    assert "key_recovered" not in result["checks"] and "drill_storage" not in result["checks"], result
    assert lab.restored_from == "pbs-restore-test:backup/vm/901/2026-12-04T10:00:00Z" and not keys_.asked and not keys_.records
    assert not lab.pvesm_argv and 999 not in lab.vms, "no temporary storage, the copy removed"
    # #1040: the live storage's mode is the declared one, or nothing runs: a key (or only a master public key) on a
    # storage declared unencrypted, no key on one declared encrypted, an unregistered storage
    lab = FakeLab()
    result = plain(lab, FakeKeys()).test(901)
    assert result["exit_code"] == 2 and result["encrypted"] is False and "is encrypted on the cluster and backup-jobs.yaml " \
        "declares it unencrypted" in result["result"] and not lab.backups and not lab.restored_from, result
    lab = FakeLab(keyed=False)
    lab.storages[0]["master-pubkey"] = 1
    assert plain(lab, FakeKeys()).test(901)["exit_code"] == 2 and not lab.backups
    lab = FakeLab(keyed=False)
    result = test(lab).test(901)
    assert result["exit_code"] == 2 and result["encrypted"] is True and "is not encrypted on the cluster and " \
        "backup-jobs.yaml declares it encrypted" in result["result"] and not lab.backups, result
    lab = FakeLab()
    del lab.storages[0]["encryption-key"]
    assert test(lab).test(901)["exit_code"] == 2 and not lab.backups, "a master public key alone is not the declared key"
    lab = FakeLab()
    lab.storages.clear()
    result = test(lab).test(901)
    assert result["exit_code"] == 2 and "is not registered on the cluster" in result["result"], result
    # the encrypted mode without the master key's recovery copy: refused before anything runs
    lab = FakeLab()
    result = test(lab, master=None).test(901)
    assert result["exit_code"] == 2 and "give the master private key's recovery copy" in result["result"], result
    # The drill: the key recovered from this backup with the master key, the copy restored through a temporary storage
    # that holds only that key, then the copy and the temporary storage removed; the record says the drill passed.
    lab, keys_ = FakeLab(), FakeKeys()
    result = test(lab, keys_).test(901)
    assert result["exit_code"] == 0 and "with the key recovered by the master key" in result["result"], result
    assert result["checks"] == {"backup": "ok", "verify": "ok", "key_recovered": "ok", "restore": "ok", "boot": "ok", "marker": "ok",
                                "cleanup": "removed", "drill_storage": "removed"}
    assert lab.restored_from == "pbs-key-drill:backup/vm/901/2026-12-04T10:00:00Z", "not through the cluster's own key"
    assert keys_.asked == [("pbs-restore-test", "vm/901/2026-12-04T10:00:00Z", "/synthetic/master-private.pem", "doku-lab")]
    assert keys_.records == [(KEY_FP, {"restore_drill": {"source": 901, "snapshot": "backup/vm/901/2026-12-04T10:00:00Z", "master_key": "companion"},
                                       "master_key_checks": {"companion": {"snapshot": "backup/vm/901/2026-12-04T10:00:00Z", "by": "restore drill"}}})]
    assert len(lab.pvesm_argv) == 1 and "synthetic" not in " ".join(lab.pvesm_argv[0]) and lab.pvesm_argv[0][-1] == "--password"
    assert [s["storage"] for s in lab.storages] == ["pbs-restore-test"] and 999 not in lab.vms and lab.vms[901]["status"] == "running"
    drill_commands = [c for _, c, _ in lab.calls if isinstance(c, str)]
    assert len(drill_commands) == 1 and "synthetic-token-secret" not in drill_commands[0] and "c3ludGhldGlj" not in drill_commands[0]
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and c[:2] in (["qm", "destroy"], ["qm", "stop"]) and c[2] != "999"]
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and c[:2] == ["pvesm", "remove"] and c[2] != "pbs-key-drill"]
    # A recovered key that is not the storage's, or no recovery at all: failed (4), no temporary storage, no record.
    for recovered, state in ((OTHER_KEY_JSON, "differs"), (None, "failed")):
        lab, keys_ = FakeLab(), FakeKeys(recovered)
        result = test(lab, keys_).test(901)
        assert result["exit_code"] == 4 and result["checks"]["key_recovered"] == state and not keys_.records, result
        assert "drill_storage" not in result["checks"] and not [c for _, c, _ in lab.calls if isinstance(c, str)] and 999 not in lab.vms
    # A marker that differs fails the test (4); the copy and the temporary storage are still removed; no record.
    lab, keys_ = FakeLab(marker_survives=False), FakeKeys()
    result = test(lab, keys_).test(901)
    assert result["exit_code"] == 4 and result["checks"]["marker"] == "differs" and result["checks"]["cleanup"] == "removed"
    assert result["checks"]["drill_storage"] == "removed" and not keys_.records
    # Guards: only a disposable VM as source; an existing 999 or drill storage is never touched; an encrypted storage
    # needs the master key's recovery copy and the token secret.
    assert test(FakeLab()).test(100)["exit_code"] == 2
    lab = FakeLab(target_exists=True)
    result = test(lab).test(901)
    assert result["exit_code"] == 2 and lab.vms[999]["name"] == "someone-elses" and "cleanup" not in result["checks"]
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and (c[0] in ("vzdump", "qmrestore") or c[:2] == ["qm", "destroy"])]
    lab = FakeLab(drill_exists=True)
    result = test(lab).test(901)
    assert result["exit_code"] == 2 and "pbs-key-drill exists" in result["result"] and len(lab.storages) == 2
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and c[0] in ("vzdump", "pvesm")]
    result = test(FakeLab(), master=None).test(901)
    assert result["exit_code"] == 2 and "PBS_MASTER_KEY_FILE" in result["result"]
    lab = FakeLab()
    result = test(lab, master="/synthetic/keys/master-private.pem").test(901)
    assert result["exit_code"] == 2 and "the original master key" in result["result"]
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and c[0] in ("vzdump", "pvesm")]
    result = RESTORE.RestoreTest(runner=FakeLab(), sleep=lambda s: None, keys=FakeKeys(), master_key="/m", environ={}, master_source="companion",
                                 jobs=encrypted_jobs()).test(901)
    assert result["exit_code"] == 2 and "PBS_DOKU_LAB_TOKEN_SECRET" in result["result"]
    # #824: qmrestore fails because a VM appeared at 999 after the preflight, named as the source: never destroyed, the
    # result says it was left; the temporary storage is still removed
    lab = FakeLab()
    lab.restore_fails = True
    result = test(lab).test(901)
    assert result["exit_code"] == 1 and "already exists" in result["result"] and 999 in lab.vms, result
    assert result["checks"]["cleanup"] == "left: VM 999 exists after a failed qmrestore; not destroyed (not known to be this run's)"
    assert not [c for _, c, _ in lab.calls if not isinstance(c, str) and c[:2] in (["qm", "destroy"], ["qm", "stop"])]
    assert result["checks"]["drill_storage"] == "removed" and "restore" not in result["checks"], result
    # #824: an exception other than Stop (here a config without net0) is a result with exit 1, the copy still removed
    lab = FakeLab()
    lab.no_net0 = True
    result = test(lab).test(901)
    assert result["exit_code"] == 1 and result["result"] == "unexpected KeyError in the restore test", result
    assert result["checks"]["cleanup"] == "removed" and result["checks"]["drill_storage"] == "removed" and 999 not in lab.vms
    result = RESTORE.RestoreTest(runner=FakeLab(), sleep=lambda s: None, keys=FakeKeys(), master_key="/m", environ=environ,
                                 jobs=encrypted_jobs()).test(901)
    assert result["exit_code"] == 2 and "PBS_MASTER_SOURCE must be companion or paper" in result["result"], "no default source"


def gates():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PBS_", "SSO_"))}
    for target, variable in (("pbs-configure", "PBS_CONFIGURE_APPROVED"), ("pbs-proxmox-apply", "PBS_PROXMOX_APPROVED"),
                             ("pbs-restore-test", "PBS_RESTORE_TEST_APPROVED"), ("pbs-secrets", "PBS_SECRETS_APPROVED"),
                             ("pbs-keys", "PBS_KEYS_APPROVED"), ("pbs-alert-check", "PBS_ALERT_CHECK_APPROVED"),
                             ("pbs-key-check", "PBS_KEY_COPY")):
        refused = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True, env=env)
        assert refused.returncode != 0 and variable in refused.stderr, (target, refused.stderr)
    refused = subprocess.run(["make", "--no-print-directory", "pbs-restore-test", "PBS_RESTORE_TEST_APPROVED=yes", "PBS_RESTORE_SOURCE=100"],
                             cwd=ROOT, capture_output=True, text=True, env=env)
    assert refused.returncode != 0 and "901-904" in refused.stderr
    script = subprocess.run([sys.executable, str(ROOT / "scripts/pbs-proxmox.py"), "apply"], capture_output=True, text=True, env=env)
    assert script.returncode == 1 and "PBS_PROXMOX_APPROVED=yes" in script.stderr
    for target in ("pbs-configure", "pbs-proxmox-plan", "pbs-proxmox-apply", "pbs-restore-test", "pbs-config-backup"):
        assert "PBS_WITH_KEY" in recipe(target), f"{target}: the key comes from the store, through a file removed after the run"
    assert 'trap \'rm -f "$$key"\' EXIT' in (ROOT / "Makefile").read_text()
    # #1040: the apply's approval and options go through env(1), and the jobs word reaches the script in plan and apply
    assert 'PBS_WITH_KEY,env PBS_PROXMOX_APPROVED=yes ' in recipe("pbs-proxmox-apply")
    assert all('PBS_PROXMOX_JOBS="$(PBS_PROXMOX_JOBS)"' in recipe(t) for t in ("pbs-proxmox-plan", "pbs-proxmox-apply"))
    configure = recipe("pbs-configure")
    assert "scripts/secrets.py set /pbs" in configure and 'rm -f "$(PBS_NEW_SECRETS)"' in configure
    # The secrets are stored even when the playbook failed, the file kept when storing fails, the playbook's status kept.
    assert "|| rc=$$?" in configure and configure.index("|| rc=$$?") < configure.index("scripts/secrets.py set /pbs") < configure.index("exit $$rc")
    assert "they stay in $(PBS_NEW_SECRETS)" in configure
    # Without the Authentik client secret: a warning, not a refusal (recovery without the store).
    assert "warning: SSO_PBS_CLIENT_SECRET is not set" in configure and "SSO_PBS_CLIENT_SECRET:-}\" || {" not in configure
    # pbs-secrets: "no key" (exit 10 of the inner shell) is not "the store failed" (anything else stops).
    secrets_recipe = recipe("pbs-secrets")
    assert "|| exit 10" in secrets_recipe and '"$$rc" -ne 10' in secrets_recipe and "nothing created" in secrets_recipe
    assert ".local/" in (ROOT / ".gitignore").read_text()
    refused = subprocess.run(["make", "--no-print-directory", "pbs-alert-check", "PBS_ALERT_CHECK_APPROVED=yes", "PBS_RESTORE_SOURCE=100"],
                             cwd=ROOT, capture_output=True, text=True, env=env)
    assert refused.returncode != 0 and "901-904" in refused.stderr
    refused = subprocess.run(["make", "--no-print-directory", "pbs-key-check", "PBS_KEY_COPY=phase"], cwd=ROOT, capture_output=True, text=True, env=env)
    assert refused.returncode != 0 and "PBS_MASTER_KEY_FILE" in refused.stderr
    # The read-only plan and the capacity estimate need no root key; the apply passes no secret itself (the script reads
    # the environment and .local/pbs/new-secrets.env as data).
    for target in ("pbs-proxmox-plan-api", "pbs-capacity", "pbs-key-check"):
        assert "PBS_WITH_KEY" not in recipe(target), target
    assert "plan --api" in recipe("pbs-proxmox-plan-api") and "new-secrets" not in recipe("pbs-proxmox-apply").split("\n", 1)[1]
    # #1040: the master key's shell only when a recovery copy is given (an unencrypted storage needs none; the script
    # refuses an encrypted one without it); PBS_PROXMOX_JOBS reaches plan and apply
    assert "$(if $(PBS_RECOVERY_FILE)$(PBS_MASTER_KEY_FILE),$(PBS_MASTER_SHELL))" in recipe("pbs-restore-test")
    assert all('PBS_PROXMOX_JOBS="$(PBS_PROXMOX_JOBS)"' in recipe(t) for t in ("pbs-proxmox-plan", "pbs-proxmox-apply"))
    keys_recipe = recipe("pbs-keys")
    assert "scripts/secrets.py set /pbs < .local/pbs/new-keys.env" in keys_recipe and "rm -f .local/pbs/new-keys.env" in keys_recipe
    export = recipe("pbs-recovery-export")
    assert 'age -R "$(AGE_RECIPIENTS_FILE)"' in export and "keys/master-private.pem" in export and "config-*.tar.gz" in export
    assert "scripts/pbs-alert-check.py --source" in recipe("pbs-alert-check")
    export = recipe("pbs-recovery-export")
    assert export.index("age -R") < export.index("rm -f .local/pbs/config-*.tar.gz"), "the archives go once encrypted"
    assert 'for old in .local/pbs/config-*.tar.gz; do [ "$$old" = "$$out" ] || rm -f "$$old"; done' in recipe("pbs-config-backup")
    assert "PBS_MASTER_SHELL" in recipe("pbs-restore-test") and """ "$${key:-}"' EXIT;""" in (ROOT / "Makefile").read_text(), \
        "the wrapper's trap keeps removing PBS_WITH_KEY's root key file"
    master_wrapper(env)
    # The recovery bundle holds /pbs (ADR-024 item 4).
    assert "/pbs" in tomllib.loads((ROOT / "doku-secrets.toml").read_text())["recovery"]["bootstrap_paths"]


def master_wrapper(env):
    """PBS_MASTER_SHELL, run for real with fake age and a fake interpreter that fails: the companion's master key is
    decrypted into a directory in memory, given to the script with its source, and removed although the step failed."""
    import shutil
    import tarfile
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "bin").mkdir()
        (tmp / "venv/bin").mkdir(parents=True)
        (tmp / "run").mkdir()
        payload = tmp / "companion.tar"
        (tmp / "keys").mkdir()
        (tmp / "keys/master-private.pem").write_text("synthetic master key\n")
        with tarfile.open(payload, "w") as archive:
            archive.add(tmp / "keys/master-private.pem", arcname="keys/master-private.pem")
        (tmp / "bin/age").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {tmp}/age-args\nexec cat {payload}\n")
        (tmp / "venv/bin/python").write_text("#!/bin/sh\n"
                                              f'echo "$@ $PBS_MASTER_SOURCE" > {tmp}/seen; cat "$PBS_MASTER_KEY_FILE" >> {tmp}/seen; '
                                              f'dirname "$PBS_MASTER_KEY_FILE" >> {tmp}/seen; exit 7\n')
        for name in ("bin/age", "venv/bin/python"):
            (tmp / name).chmod(0o755)
        identity = tmp / "identity.txt"
        identity.write_text("synthetic")
        result = subprocess.run(["make", "--no-print-directory", "pbs-key-check", "PBS_KEY_COPY=bundle", f"PBS_RECOVERY_FILE={payload}",
                                 f"VENV={tmp / 'venv'}"], cwd=ROOT, capture_output=True, text=True,
                                env={**env, "PATH": f"{tmp / 'bin'}:{env['PATH']}", "XDG_RUNTIME_DIR": str(tmp / "run"),
                                     "DOKU_SECRETS_AGE_IDENTITY": str(identity)})
        assert result.returncode != 0, result
        seen = (tmp / "seen").read_text().splitlines()
        assert "--copy bundle" in seen[0] and seen[0].endswith("--master-source companion companion") and seen[1] == "synthetic master key"
        assert seen[2].startswith(str(tmp / "run" / "pbs-master-")), "decrypted into memory ($XDG_RUNTIME_DIR)"
        assert not list((tmp / "run").iterdir()), "the decrypted master key is removed although the step failed"
        assert (tmp / "age-args").read_text().splitlines()[:3] == ["-d", "-i", str(identity)]
        # The identity as scripts/secrets.py also finds it: DOKU_SECRETS_AGE_IDENTITY, else AGE_IDENTITY_FILE; neither, refused.
        bare = {k: v for k, v in env.items() if k not in ("DOKU_SECRETS_AGE_IDENTITY", "AGE_IDENTITY_FILE")}
        fallback = tmp / "fallback.txt"
        fallback.write_text("synthetic")
        for extra, expected in (({"AGE_IDENTITY_FILE": str(fallback)}, str(fallback)), ({}, None)):
            (tmp / "seen").unlink(missing_ok=True)
            result = subprocess.run(["make", "--no-print-directory", "pbs-key-check", "PBS_KEY_COPY=bundle", f"PBS_RECOVERY_FILE={payload}",
                                     f"VENV={tmp / 'venv'}"], cwd=ROOT, capture_output=True, text=True,
                                    env={**bare, **extra, "PATH": f"{tmp / 'bin'}:{env['PATH']}", "XDG_RUNTIME_DIR": str(tmp / "run")})
            if expected:
                assert (tmp / "age-args").read_text().splitlines()[2] == expected and (tmp / "seen").is_file()
            else:
                assert result.returncode != 0 and "Set DOKU_SECRETS_AGE_IDENTITY or AGE_IDENTITY_FILE" in result.stderr
                assert not (tmp / "seen").exists(), "nothing runs without the identity"
        # A copy rebuilt from the paper: given as it is, recorded as paper whatever PBS_MASTER_SOURCE says.
        for claim in ([], ["PBS_MASTER_SOURCE=companion"]):
            result = subprocess.run(["make", "--no-print-directory", "pbs-key-check", "PBS_KEY_COPY=phase", f"PBS_MASTER_KEY_FILE={tmp / 'keys/master-private.pem'}",
                                     f"VENV={tmp / 'venv'}", *claim], cwd=ROOT, capture_output=True, text=True,
                                    env={**env, "PBS_MASTER_SOURCE": "companion"})
            assert (tmp / "seen").read_text().splitlines()[0].endswith("--master-source paper paper"), claim
        shutil.rmtree(tmp / "run", ignore_errors=True)


def api_endpoint_default():
    """make pbs-capacity and pbs-proxmox-plan-api: pve-management's endpoint (MGMT_ENDPOINT) when the environment has
    none (store path /pve-management holds only the token); an endpoint in the environment wins."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "venv/bin").mkdir(parents=True)
        fake = tmp / "venv/bin/python"
        fake.write_text(f'#!/bin/sh\necho "$PROXMOX_VE_ENDPOINT" >> {tmp}/seen\n')
        fake.chmod(0o755)
        bare = {k: v for k, v in os.environ.items() if k not in ("PROXMOX_VE_ENDPOINT", "MGMT_ENDPOINT")}
        for target in ("pbs-capacity", "pbs-proxmox-plan-api"):
            for extra, expected in (({}, "https://192.168.0.10:8006/"), ({"PROXMOX_VE_ENDPOINT": "https://192.168.0.11:8006/"}, "https://192.168.0.11:8006/")):
                (tmp / "seen").unlink(missing_ok=True)
                result = subprocess.run(["make", "--no-print-directory", target, f"VENV={tmp / 'venv'}"], cwd=ROOT,
                                        capture_output=True, text=True, env={**bare, **extra})
                assert result.returncode == 0, result.stderr
                assert (tmp / "seen").read_text().strip() == expected, (target, extra)


def alert_check():
    """scripts/pbs-alert-check.py on a fake pve-lab: only the disposable slot without a lock; the unlock is checked."""
    import contextlib
    module = load("pbs_alert_check", "scripts/pbs-alert-check.py")

    class Lab:
        def __init__(self, config, unlock_code=0, unlock_clears=True, vzdump_code=255):
            self.config, self.calls, self.unlock_code, self.unlock_clears, self.vzdump_code = config, [], unlock_code, unlock_clears, vzdump_code

        def __call__(self, command):
            self.calls.append(command)
            if command[:2] == ["pvesh", "get"]:
                assert command[2] == "/nodes/pve-lab/qemu/901/config"
                return 0, json.dumps(self.config)
            if command == ["qm", "set", "901", "--lock", "backup"]:
                self.config["lock"] = "backup"
                return 0, ""
            if command[0] == "vzdump":
                assert command[1:] == ["901", "--storage", "pbs-restore-test", "--mode", "snapshot"]
                return self.vzdump_code, ""
            if command == ["qm", "unlock", "901"]:
                if self.unlock_clears and self.unlock_code == 0:
                    self.config.pop("lock", None)
                return self.unlock_code, ""
            raise AssertionError(f"unexpected command {command}")

    # The post itself: over SSH, the body on standard input, a failure or a silence is an OSError the caller reports.
    calls, real = [], module.subprocess.run

    def fake(argv, **kw):
        calls.append((argv, kw))
        return outcome(argv)
    module.subprocess.run = fake
    try:
        outcome = lambda argv: subprocess.CompletedProcess(argv, 0, "200", "")
        assert module.post("debian@vm", [{"labels": {"a": "it's"}}]) == 200
        argv, kw = calls[0]
        assert argv[:4] == ["ssh", "-o", "BatchMode=yes", "debian@vm"] and len(argv) == 5 and json.loads(kw["input"]) == [{"labels": {"a": "it's"}}]
        words = shlex.split(argv[4])
        assert words[0] == "curl" and words[-1] == "http://127.0.0.1:19093/api/v2/alerts" and words[words.index("-w") + 1] == "%{http_code}"

        def silent(argv):
            raise subprocess.TimeoutExpired(argv, 40)
        for outcome in (lambda argv: subprocess.CompletedProcess(argv, 22, "404", "refused"), silent):
            try:
                module.post("debian@vm", [])
            except OSError as error:
                assert "debian@vm" in str(error)
            else:
                raise AssertionError("a failed post passed for a sent alert")
    finally:
        module.subprocess.run = real

    posted = []
    free = {"leases": [], "local": []}
    run = lambda lab, leases=free: module.AlertCheck(901, "http://alertmanager", runner=lab, poster=lambda url, body: posted.append(body),
                                                     out=lambda m: None, leases=leases)
    disposable = {"name": "lab-disp-01", "tags": "disposable"}
    lab = Lab(dict(disposable))
    check = run(lab)
    assert check.failed_backup() == 0 and check.datastore_alert() == 0 and "lock" not in lab.config
    assert [c[:2] for c in lab.calls] == [["pvesh", "get"], ["qm", "set"], ["vzdump", "901"], ["qm", "unlock"], ["pvesh", "get"]]
    assert posted[0][0]["labels"]["alertname"] == "PBSDatastoreAbove80" and posted[0][0]["labels"]["induced"] == "pbs-alert-check"
    # Refused before anything changes: a lock already there (qm set --lock would overwrite it), not the slot's name or tag.
    for config in (dict(disposable, lock="migrate"), {"name": "pg-01", "tags": "disposable"}, {"name": "lab-disp-01", "tags": "keep"}):
        lab = Lab(dict(config))
        assert run(lab).failed_backup() == 2 and len(lab.calls) == 1, config
    never = Lab({})
    assert module.AlertCheck(100, "x", runner=never, poster=None, out=print, leases=free).failed_backup() == 2 and not never.calls
    # The slot's NetBox lease (disposable-vm.py list): unleased, or this workstation's lease id; anything else refused
    # before a command runs.
    lease = {"name": "lab-disp-01", "vmid": 901, "lease_id": "11", "owner": "someone", "state": "leased"}
    ours = {"leases": [lease], "local": [{"name": "lab-disp-01", "lease_id": "11"}]}
    other_slot = {"leases": [dict(lease, name="lab-disp-02")], "local": []}
    for leases in (ours, other_slot):
        lab = Lab(dict(disposable))
        with contextlib.redirect_stderr(io.StringIO()):
            assert run(lab, leases).failed_backup() == 0, leases
    for leases, why in (({"leases": [lease], "local": []}, "leased by 'someone' (lease 11), not by this workstation"),
                        ({"leases": [lease], "local": [{"name": "lab-disp-01", "lease_id": "12"}]}, "not by this workstation"),
                        ({"leases": [dict(lease, state="expired")], "local": [{"name": "lab-disp-01", "lease_id": "11"}]}, "lease is expired"),
                        ({"leases": [dict(lease, state="inconsistent")], "local": []}, "lease is inconsistent"),
                        (None, "no lease list"), ({"error": "x"}, "no lease list")):
        lab, err = Lab(dict(disposable)), io.StringIO()
        with contextlib.redirect_stderr(err):
            assert run(lab, leases).failed_backup() == 2 and not lab.calls, leases
        assert why in err.getvalue(), err.getvalue()
    # A failed unlock, or one that leaves the lock: exit 3, the manual command printed; a backup that did not fail: 1.
    for lab in (Lab(dict(disposable), unlock_code=2), Lab(dict(disposable), unlock_clears=False)):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            assert run(lab).failed_backup() == 3
        assert "IS STILL LOCKED" in err.getvalue() and "ssh root@192.168.0.16 qm unlock 901" in err.getvalue()
    lab = Lab(dict(disposable), vzdump_code=0)
    with contextlib.redirect_stderr(io.StringIO()):
        assert run(lab).failed_backup() == 1 and "lock" not in lab.config, "unlocked whatever the backup did"

    # The unlock's own failure (the runner raises, the configuration is not JSON): exit 3 with the manual command.
    class Raising(Lab):
        def __init__(self, config, on, error):
            super().__init__(config)
            self.on, self.error = on, error

        def __call__(self, command):
            # Armed once the lock is set: the check's own reads before it work.
            if command[:len(self.on)] == self.on and ["qm", "set", "901", "--lock", "backup"] in self.calls:
                self.calls.append(command)
                raise self.error
            return super().__call__(command)

    for on, error in ((["qm", "unlock"], OSError("ssh: connection reset")), (["pvesh", "get"], ValueError("not JSON"))):
        lab, err = Raising(dict(disposable), on, error), io.StringIO()
        with contextlib.redirect_stderr(err):
            assert run(lab).failed_backup() == 3, on
        assert "IS STILL LOCKED" in err.getvalue() and "qm unlock 901" in err.getvalue()
    # A signal during the backup (SIGTERM, SIGHUP, SIGINT): the VM is still unlocked and checked, then exit 130.
    interrupted = Raising(dict(disposable), ["vzdump"], module.Interrupted("SIGTERM"))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert run(interrupted).failed_backup() == 130
    assert "lock" not in interrupted.config and interrupted.calls[-2] == ["qm", "unlock", "901"] and "interrupted (SIGTERM)" in err.getvalue()
    import signal as signals
    # A real SIGTERM delivered during the unlock (the handlers of main() installed): ignored, the unlock completes.
    previous = {n: signals.getsignal(n) for n in module.SIGNALS}

    class SignalledLab(Lab):
        def __call__(self, command):
            if command == ["qm", "unlock", "901"]:
                os.kill(os.getpid(), signals.SIGTERM)
            return super().__call__(command)

    try:
        for number in module.SIGNALS:
            signals.signal(number, module.interrupted)
        lab = SignalledLab(dict(disposable))
        assert run(lab).failed_backup() == 0 and "lock" not in lab.config and lab.calls[-1][:2] == ["pvesh", "get"]
        assert all(signals.getsignal(n) == signals.SIG_IGN for n in module.SIGNALS)
    finally:
        for number, handler in previous.items():
            signals.signal(number, handler)
    previous = {n: signals.getsignal(n) for n in (signals.SIGTERM, signals.SIGHUP, signals.SIGINT)}
    try:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()) as err:
            assert module.main(["--source", "901", "--alertmanager", "x", "--leases", str(Path(tmp) / "missing.json")]) == 2
            assert "the lease list could not be read" in err.getvalue()
            assert signals.getsignal(signals.SIGTERM) is module.interrupted and signals.getsignal(signals.SIGHUP) is module.interrupted
    finally:
        for number, handler in previous.items():
            signals.signal(number, handler)


# Every metric pbs-exporter 0.11.0 exposes (main.go, every prometheus.NewDesc, read 2026-12-08). No job result among
# them: a rule on pbs_job_* would never fire (PBSJobFailed did, until TASK-127). A new version: read its main.go again.
EXPORTER_VERSION = "0.11.0"
EXPORTER_METRICS = {
    "pbs_up", "pbs_version", "pbs_available", "pbs_size", "pbs_used", "pbs_snapshot_count", "pbs_snapshot_vm_count",
    "pbs_snapshot_vm_incomplete_count", "pbs_snapshot_vm_last_timestamp", "pbs_snapshot_vm_last_verify",
    "pbs_host_subscription_due_timestamp_seconds", "pbs_host_subscription_info", "pbs_host_subscription_status",
    "pbs_host_cpu_usage", "pbs_host_memory_free", "pbs_host_memory_total", "pbs_host_memory_used", "pbs_host_swap_free",
    "pbs_host_swap_total", "pbs_host_swap_used", "pbs_host_disk_available", "pbs_host_disk_total", "pbs_host_disk_used",
    "pbs_host_uptime", "pbs_host_io_wait", "pbs_host_load1", "pbs_host_load5", "pbs_host_load15",
}


def alert_replays(rules):
    """The rules of TASK-127 on replayed series, with the PromQL evaluator of tests/observability.py."""
    obs = load("observability_rules", "tests/observability.py")
    day, start = 86400, 20 * 86400  # a day boundary: start is 00:00 UTC
    guest = {"job": "pbs", "instance": "pbs", "datastore": "main", "namespace": "doku-lab", "backup_type": "vm", "vm_id": "309", "vm_name": "guest"}

    def verify(state):
        return [obs.series_of(start, start + 8 * day, {"__name__": "pbs_snapshot_vm_last_verify", **guest}, state, step=240)]

    def daily(failing_from=None, extra=()):
        """Backups at 01:30 (and at the `extra` times), the verify job at 06:00; from `failing_from` on it fails."""
        def state(t):
            backups = [b for d in range(-1, 9) for b in (start + d * day + 5400,)] + list(extra)
            newest = max(b for b in backups if b <= t)
            verified = [v for d in range(-1, 9) for v in (start + d * day + 21600,) if newest <= v <= t]
            if not verified:
                return 0.0
            return 0.0 if failing_from is not None and verified[0] >= failing_from else 1.0
        return state

    rule = rules["PBSBackupNotVerified"]
    every = lambda series, since, until: next((at for at in range(since, until, 1800) if obs.firing(rule, series, at)), None)  # noqa: E731
    # A week of good days; then one with a backup by hand at 14:00, unverified until 06:00 the next day: silent.
    assert every(verify(daily()), start + day, start + 8 * day) is None
    assert every(verify(daily(extra=[start + 3 * day + 50400])), start + day, start + 8 * day) is None
    # One failed verification (day 3, 06:00), the next day's backup verified ok: fires at 03:30 on day 4, before that
    # verification, and is no longer active once it is ok.
    once = daily(failing_from=start + 3 * day + 21600)
    one_bad = lambda t: 1.0 if t >= start + 4 * day + 21600 else once(t)  # noqa: E731
    at = every(verify(one_bad), start + day, start + 8 * day)
    assert at is not None and start + 4 * day + 3 * 3600 <= at <= start + 4 * day + 4 * 3600, ("first firing, hours", at and (at - start) / 3600)
    assert not obs.firing(rule, verify(one_bad), start + 4 * day + 7 * 3600)
    # Verification failing from day 3 on, or the verify job stopped: fires about a day after the 01:30 backup.
    at = every(verify(daily(failing_from=start + 3 * day + 21600)), start + day, start + 8 * day)
    assert at is not None and start + 4 * day + 3 * 3600 <= at <= start + 4 * day + 4 * 3600, ("first firing, hours", at and (at - start) / 3600)
    stopped = every(verify(lambda t: daily()(t) if t < start + 3 * day else (1.0 if t < start + 3 * day + 5400 else 0.0)), start + day, start + 8 * day)
    assert stopped is not None and stopped <= start + 4 * day + 4 * 3600, stopped
    # The server's system disk and memory: a level held for 30 minutes fires, a 10-minute spike does not.
    noon = start + day // 2
    for name, used, total in (("PBSSystemDiskAbove85", "pbs_host_disk_used", "pbs_host_disk_total"),
                              ("PBSMemoryHigh", "pbs_host_memory_used", "pbs_host_memory_total")):
        limit = 0.85 if "Disk" in name else 0.9
        for over, fires in ((2400, True), (600, False)):
            series = [obs.series_of(start, start + day, {"__name__": total, "job": "pbs", "instance": "pbs"}, 4e9, step=60),
                      obs.series_of(start, start + day, {"__name__": used, "job": "pbs", "instance": "pbs"},
                                    lambda t, over=over: 4e9 * ((limit + 0.02) if noon <= t < noon + over else (limit - 0.1)), step=60)]
            assert bool(obs.firing(rules[name], series, noon + over - 60)) == fires, (name, over)
            assert not obs.firing(rules[name], series, noon - 60), name


def backstop_replay(rule, daily_guests, late):
    """#793: PBSBackupSeriesMissing on replayed series. Every daily guest with a series: quiet. One guest with none
    (its job never ran) while the others have theirs: fires for that guest alone, after 36 hours, not before. Its only
    series in another namespace (the restore test's) does not count. PBS not answering (PBSDown's case): quiet."""
    obs = load("observability_rules", "tests/observability.py")
    start, until = 20 * 86400, 20 * 86400 + 40 * 3600

    def guest(namespace, vmid):
        return ({"__name__": "pbs_snapshot_vm_last_timestamp", "job": "pbs", "instance": "pbs", "datastore": "main",
                 "namespace": namespace, "backup_type": "vm", "vm_id": str(vmid)}, [(t, float(t - 3600)) for t in range(start, until + 1, 60)])  # fresh: an hour old
    up = ({"__name__": "pbs_up", "job": "pbs", "instance": "pbs"}, [(t, 1.0) for t in range(start, until + 1, 60)])
    every = [guest(n, v) for n, v in daily_guests]
    assert not obs.firing(rule, every + [up], until), "every daily guest has its series"
    missing_ns, missing = daily_guests[0]
    others = [guest(n, v) for n, v in daily_guests[1:]] + [guest("doku-lab/restore-test", missing)]
    assert not obs.firing(rule, others + [up], start + 35 * 3600), "36 hours first"
    (labels,) = obs.firing(rule, others + [up], until)
    assert dict(labels) == {"job": "pbs", "namespace": missing_ns, "vm_id": str(missing)}, labels
    assert not obs.firing(rule, others, until), "PBS silent: PBSDown, not one alert per guest"
    assert not obs.firing(late, others + [up], until), "the defect: PBSBackupMissing never sees a guest without a series"


def kept_copies(late, declaration):
    """#1040: PBSBackupMissing leaves out exactly the excluded guests whose last copy is kept on purpose (`kept_copy`),
    by one vm_id!~ that the dashboards' oldest-backup panels share; any other daily guest that ages still fires."""
    obs = load("observability_rules", "tests/observability.py")
    kept = sorted(str(g["vmid"]) for g in declaration["excluded"] if "kept_copy" in g)
    daily = sorted(str(g["vmid"]) for job in declaration["jobs"] if job["schedule"][0].isdigit() for g in job["guests"])
    assert kept == ["100"] and not set(kept) & set(daily), (kept, daily)
    selector = f'namespace!~"doku-lab/(restore-test|k3s)",vm_id!~"{"|".join(kept)}"'
    assert late["expr"] == f"time() - pbs_snapshot_vm_last_timestamp{{job=\"pbs\",{selector}}} > 129600", late["expr"]
    dashboards = load("grafana_dashboards", "scripts/grafana-dashboards.py")
    assert dashboards.DAILY_BACKUPS == selector, dashboards.DAILY_BACKUPS
    oldest = [t["expr"] for path in ("Maintenance/backups.json", "Rack Display/rack-security.json")
              for panel in json.loads((ROOT / "services/observability/dashboards" / path).read_text())["panels"]
              if panel.get("title") in ("Oldest last backup", "Oldest backup") for t in panel["targets"]]
    assert len(oldest) == 2 and all(selector in e for e in oldest), oldest
    start, at = 20 * 86400, 26 * 86400

    def guest(vmid, age, namespace="doku-lab"):
        return ({"__name__": "pbs_snapshot_vm_last_timestamp", "job": "pbs", "namespace": namespace, "vm_id": vmid},
                [(t, float(t - age)) for t in range(start, at + 1, 60)])
    week = 7 * 86400
    assert not obs.firing(late, [guest("100", week)] + [guest(v, 3600) for v in daily], at), "the kept copy ages quietly"
    for vmid in daily + ["1000", "10"]:
        (labels,) = obs.firing(late, [guest(vmid, week), guest("100", week)], at)
        assert dict(labels)["vm_id"] == vmid, (vmid, labels)


def alerts():
    """The exporter scraped from the observability VM, and every backup alert asks only for what is kept and selects the
    declared namespaces. Moved from tests/observability.py, which needs helm: this part needs nothing but the files, so
    Validate runs it with the rest of this file."""
    infra = (ROOT / "services/observability/infrastructure.alloy").read_text()
    rules = [rule for group in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"] for rule in group["rules"]]
    assert '{"__address__" = "192.168.0.15:10019", "instance" = "pbs"}' in infra and 'job_name        = "pbs"' in infra
    keep = re.search(r'prometheus.relabel "pbs".*?regex\s*=\s*"([^"]+)"', infra, re.S).group(1)
    backup_rules = {r["alert"]: r for r in rules if r["alert"].startswith("PBS")}
    assert set(backup_rules) == {"PBSDown", "PBSDatastoreAbove80", "PBSDatastoreAbove90", "PBSBackupMissing",
                                 "PBSBackupSeriesMissing", "PBSWeeklyBackupMissing", "PBSWeeklyBackupSeriesMissing", "PBSBackupNotVerified",
                                 "PBSSystemDiskAbove85", "PBSMemoryHigh"}, sorted(backup_rules)
    # Only what the pinned exporter has: a rule on a metric it never exposes is silent forever, a cosmetic green.
    assert str(yaml.safe_load((ROLE / "defaults/main.yml").read_text())["pbs_exporter_version"]) == EXPORTER_VERSION, \
        "another pbs-exporter: read its main.go and update EXPORTER_METRICS"
    kept = {"pbs_" + name for name in re.fullmatch(r"up\|pbs_\((.+)\)", keep).group(1).split("|")}
    assert kept <= EXPORTER_METRICS, f"allow-listed but never exposed by pbs-exporter {EXPORTER_VERSION}: {sorted(kept - EXPORTER_METRICS)}"
    for rule in backup_rules.values():
        for metric in re.findall(r"\bpbs_[a-z_]+", rule["expr"]):
            assert metric in EXPORTER_METRICS, f"{rule['alert']}: {metric} is not a metric of pbs-exporter {EXPORTER_VERSION}"
            assert re.fullmatch(keep, metric), f"{rule['alert']}: {metric} is dropped by the PBS allow-list"
        assert 'job="pbs"' in rule["expr"], rule["alert"]
    alert_replays(backup_rules)
    # The live comparison (checklist step 7) on a sample: unlisted names fail, absent data-dependent ones do not.
    sample = "# HELP pbs_up x\npbs_up 1\npbs_used{datastore=\"main\"} 5\n"
    for text, code in ((sample, 0), (sample + "pbs_job_last_run_success{id=\"x\"} 1\n", 1), ("", 1)):
        ran = subprocess.run([sys.executable, str(ROOT / "tests/pbs.py"), "--exporter-metrics"], input=text, capture_output=True, text=True)
        assert ran.returncode == code, (text, ran)
    # The backups dashboard (TASK-127) asks only for what the exporter has and the allow-list keeps, and for the
    # pgBackRest series the PostgreSQL backup rules already use (tests/postgresql-backup.py covers those).
    board = json.loads((ROOT / "services/observability/dashboards/Maintenance/backups.json").read_text())
    queries = [t["expr"] for panel in board["panels"] for t in panel.get("targets", [])]
    asked = {m for q in queries for m in re.findall(r"\bpbs_[a-z_]+", q)}
    assert asked and asked <= EXPORTER_METRICS and all(re.fullmatch(keep, m) for m in asked), sorted(asked)
    rules_text = (ROOT / "services/observability/alerts.yml").read_text()
    assert all(m in rules_text for q in queries for m in re.findall(r"\bpgbackrest_[a-z_]+", q))
    assert not any("job_last_run" in q for q in queries), "no panel for what no metric records"
    # A stat that is green at 0 shows "No data" for a missing series, never a green 0 made up by vector(0).
    for panel in board["panels"]:
        steps = panel.get("fieldConfig", {}).get("defaults", {}).get("thresholds", {}).get("steps", [])
        if panel["type"] == "stat" and steps and steps[0]["color"] == "green" and any(s["color"] == "red" for s in steps):
            assert "vector(0)" not in panel["targets"][0]["expr"], panel["title"]
    assert "> 0.8" in backup_rules["PBSDatastoreAbove80"]["expr"] and "> 0.9" in backup_rules["PBSDatastoreAbove90"]["expr"]
    assert backup_rules["PBSDatastoreAbove90"]["labels"]["severity"] == "critical"
    # The weekly k3s job (its own namespace) is not late after a day; the restore test's namespace is never late. The
    # rules select by namespace, so every weekly job writes to the k3s namespace and every daily job to another.
    declaration = yaml.safe_load((ROOT / "services/pbs/backup-jobs.yaml").read_text())
    namespaces = {s["id"]: s["namespace"] for s in declaration.get("storages", [])}
    (client,) = [c for c in yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())["clients"] if c["name"] == declaration["client"]]
    namespaces[declaration["storage"]["id"]] = client["namespace"]
    daily_ns = re.search(r'namespace!~"([^"]+)"', backup_rules["PBSBackupMissing"]["expr"]).group(1)
    weekly_ns = re.escape(re.search(r'namespace="([^"]+)"', backup_rules["PBSWeeklyBackupMissing"]["expr"]).group(1))
    # Anchored to the declared names: another client's namespace ending in k3s stays in the daily rule.
    assert daily_ns == "doku-lab/(restore-test|k3s)" and weekly_ns == re.escape("doku-lab/k3s"), (daily_ns, weekly_ns)
    for other in ("other/k3s", "k3s", "doku-lab/k3s-old", "other/restore-test"):
        assert not re.fullmatch(daily_ns, other) and not re.fullmatch(weekly_ns, other), other
    for job in declaration["jobs"]:
        namespace = namespaces[job.get("storage", declaration["storage"]["id"])]
        weekly = not job["schedule"][0].isdigit()
        assert bool(re.fullmatch(weekly_ns, namespace)) == weekly and bool(re.fullmatch(daily_ns, namespace)) == weekly, (job["id"], namespace)
    weekly_guests = {g["vmid"] for job in declaration["jobs"] if not job["schedule"][0].isdigit() for g in job["guests"]}
    assert weekly_guests == {310, 311, 312}
    kept_copies(backup_rules["PBSBackupMissing"], declaration)
    # The guard: fewer weekly series than declared k3s guests (or none at all), held past one weekly interval.
    guard = backup_rules["PBSWeeklyBackupSeriesMissing"]
    weekly_namespaces = {namespaces[job.get("storage", declaration["storage"]["id"])] for job in declaration["jobs"] if not job["schedule"][0].isdigit()}
    assert weekly_namespaces == {"doku-lab/k3s"}, weekly_namespaces
    series = 'pbs_snapshot_vm_last_timestamp{job="pbs",namespace="doku-lab/k3s"}'
    # One label set for "none" and "too few" (vector(0) when count() is empty): one `for` timer, never restarted.
    assert guard["expr"] == f"(count({series}) or vector(0)) < {len(weekly_guests)}", guard["expr"]
    assert "absent(" not in guard["expr"]
    assert guard["for"] == "8d" and series in backup_rules["PBSWeeklyBackupMissing"]["expr"]
    assert guard["labels"] == {"severity": "warning"}, guard["labels"]
    # #793: the daily backstop, one absent() per guest of the daily jobs in its job's namespace (never a count, never
    # the restore test's or the k3s namespace), only while PBS answers its exporter.
    daily_guests = [(namespaces[job.get("storage", declaration["storage"]["id"])], g["vmid"])
                    for job in declaration["jobs"] if job["schedule"][0].isdigit() for g in job["guests"]]
    backstop = backup_rules["PBSBackupSeriesMissing"]
    assert backstop["expr"] == "(" + " or ".join(
        f'absent(pbs_snapshot_vm_last_timestamp{{job="pbs",namespace="{n}",vm_id="{v}"}})' for n, v in daily_guests) + \
        ') and on() pbs_up{job="pbs"} == 1', "one term per daily guest of services/pbs/backup-jobs.yaml"
    assert len(daily_guests) == 22 and {n for n, _ in daily_guests} == {"doku-lab"}, daily_guests
    assert backstop["for"] == "36h" and backstop["labels"] == {"severity": "warning"}
    backstop_replay(backstop, daily_guests, backup_rules["PBSBackupMissing"])
    restore_ns = declaration["restore_test_storage"]["namespace"]
    assert re.fullmatch(daily_ns, restore_ns) and not re.fullmatch(weekly_ns, restore_ns), restore_ns
    # Failed vzdump runs: Loki's ruler on the journal the Proxmox hosts already ship; no host posts to Alertmanager.
    log_rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/log-alerts.yml").read_text())["groups"] for r in g["rules"]}
    failed = log_rules["ProxmoxBackupFailed"]["expr"]
    assert '{job="journal"}' in failed and "count_over_time" in failed
    pattern = re.search(r'\|~ "([^"]+)"', failed).group(1)
    for line in ("ERROR: Backup of VM 100 failed - VM is locked (backup)", "ERROR: Backup job failed - storage 'pbs' is not online"):
        assert re.search(pattern, line), line
    for line in ("INFO: Backup of VM 100 finished", "INFO: Backup job finished successfully", "INFO: Backup job finished with errors"):
        assert not re.search(pattern, line), line


def exporter_metrics(text):
    """Checklist step 7: the exporter's own /metrics (standard input) against EXPORTER_METRICS; exit 1 on a difference."""
    seen = set(re.findall(r"^(pbs_[a-z0-9_]+)", text, re.M))
    if not seen:
        sys.exit("no pbs_ metric on standard input: is the exporter running?")
    missing, extra = sorted(EXPORTER_METRICS - seen), sorted(seen - EXPORTER_METRICS)
    print(f"pbs-exporter {EXPORTER_VERSION}: {len(seen)} metric names; listed but not seen: {missing or 'none'}; "
          f"seen but not listed: {extra or 'none'}")
    # Series that need data (a backup, a subscription) may be absent at first: only an unlisted name is a failure.
    sys.exit(1 if extra else 0)


def main():
    if "--exporter-metrics" in sys.argv:
        exporter_metrics(sys.stdin.read())
    settings()
    answer_file()
    datastore_disk()
    role()
    helper()
    dashboard_identity()
    with tempfile.TemporaryDirectory() as tmp:
        token_target(Path(tmp))
    coverage()
    with tempfile.TemporaryDirectory() as tmp:
        proxmox(Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        proxmox_unencrypted(Path(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        keys(Path(tmp))
    result, text = capacity()
    restore_test()
    import signal
    handlers = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        alert_check()  # the check ignores these signals from its unlock on: the test process gets its own back
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
    gates()
    api_endpoint_default()
    alerts()
    if "-v" in sys.argv:
        print(text)
    print("PASS: shared settings agree, answer file selects the system disk only, the disk examined with real lsblk output "
          "and formatted only when both probes find nothing, configuration helper (tokens last, secrets kept on failure, "
          "replaced only when said lost, namespaces per client), cluster registration (the mode declared: unencrypted as the "
          "file says, jobs at once; encrypted, jobs held until the key's recovery is recorded; pvesm/pvesh only, read-only API plan, no repointing, secrets on stdin), keys (created, "
          "recovered with the master key, copies compared by their bytes), restore test with the key drill on fakes, alert check (no existing lock, unlock checked), master key decrypted in memory and removed on failure, "
          "capacity (PBS's prune selection, disks from the configuration, no verdict without every guest's use), coverage of the 32 guests, Make gates, backup alerts")


if __name__ == "__main__":
    main()
