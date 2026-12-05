#!/usr/bin/env python3
"""Proxmox Backup Server (TASK-066), offline: the shared settings agree everywhere, the answer file selects only the
system disk, the role formats only an empty disk, the configuration helper and the cluster and restore scripts behave
on fakes (create, update, never remove, refuse), the coverage of every guest, and the Make gates. Nothing is contacted.
"""
import base64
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
    (cdrom,) = [d for d in vm["devices"] if d["dtype"] == "CDROM"]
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
    assert re.fullmatch(r"[0-9a-f]{64}", SETTINGS["iso"]["sha256"]) and SETTINGS["iso"]["url"].startswith("https://enterprise.proxmox.com/iso/")
    assert re.fullmatch(r"docker\.io/library/debian:13-slim@sha256:[0-9a-f]{64}", SETTINGS["assistant"]["image"])
    assert re.fullmatch(r"[0-9a-f]{64}", SETTINGS["assistant"]["keyring_sha256"])
    cards = (ROOT / "services/homepage/config/services.yaml").read_text()
    assert "id: pbs-service" in cards and '"pbs-service": "pbs"' in (ROOT / "services/homepage/config/custom.js").read_text()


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
    assert disk["filesystem"] == "ext4" and disk["filter"] == {"ID_SERIAL": "PBS-OS"} and "disk-list" not in disk
    assert "PBS-DATASTORE" not in text and answer["first-boot"]["source"] == "from-iso"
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


def identities_for(defaults, environment, **overrides):
    """identities.yml.j2 rendered as Ansible would, lookup('ansible.builtin.env', …) answered from `environment`."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    env.globals["lookup"] = lambda kind, name: environment.get(name, "") if kind == "ansible.builtin.env" else None
    env.filters["bool"] = lambda value: value in (True, "true", "True", "yes", 1)
    values = {**defaults, "pbs_datastore": "main", "pbs_exporter_token_lost": False, **overrides}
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
    with tempfile.TemporaryDirectory(prefix="pbs-disk-") as directory:
        for name, body in FAKE_TOOLS.items():
            path = Path(directory) / name
            path.write_text(f"#!/bin/bash\n{body}\n")
            path.chmod(0o755)

        def examine(**fake):
            env = {"PATH": f"{directory}:/usr/bin:/bin", "FAKE_DISK": "/dev/vdb", "FAKE_ROOT": "/dev/mapper/pbs-root",
                   "FAKE_SIZE": str(500 * 2**30), "FAKE_LSBLK": LSBLK_PBS_LVM, "FAKE_BLKID_OUT": "", "FAKE_BLKID_ERR": "",
                   "FAKE_BLKID_RC": "2", "FAKE_WIPEFS": "", **fake}
            result = subprocess.run(["bash", str(script), "/dev/disk/by-id/virtio-PBS-DATASTORE", "pbs-datastore", "xfs",
                                     str(400 * 2**30)], capture_output=True, text=True, env=env)
            return result.returncode, (json.loads(result.stdout) if result.returncode == 0 else result.stderr)

        assert examine() == (0, {"disk": "/dev/vdb", "bytes": 500 * 2**30, "state": "empty"})
        assert examine(FAKE_BLKID_RC="0", FAKE_BLKID_OUT="UUID=1\nTYPE=xfs\nLABEL=pbs-datastore\n")[1]["state"] == "ours"
        for fake, message in (
                ({"FAKE_DISK": "/dev/vda"}, "is the system disk"),                            # LVM: the disk under pbs-root
                ({"FAKE_DISK": "/dev/sda", "FAKE_ROOT": "/dev/sda2", "FAKE_LSBLK": LSBLK_PARTITION}, "is the system disk"),
                ({"FAKE_LSBLK": ""}, "no disk found under the root filesystem"),
                ({"FAKE_SIZE": str(32 * 2**30)}, "not the datastore disk"),
                ({"FAKE_SIZE": ""}, "cannot be read"),
                ({"FAKE_BLKID_ERR": "blkid: /dev/vdb: Permission denied\n"}, "could not be probed"),  # exit 2 with an error
                ({"FAKE_BLKID_RC": "4"}, "could not be probed"),
                ({"FAKE_WIPEFS": "xfs\n"}, "though blkid found nothing"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "PTUUID=x\nPTTYPE=gpt\n"}, "already carries"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "TYPE=ext4\nLABEL=pbs-datastore\n"}, "already carries"),
                ({"FAKE_BLKID_RC": "0", "FAKE_BLKID_OUT": "TYPE=xfs\nLABEL=other\n"}, "already carries")):
            code, text = examine(**fake)
            assert code == 1 and message in text and "nothing formatted" in text, (fake, code, text)
    # The tree form the first version parsed prints glyphs: never used again.
    code = "\n".join(line for line in script.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert "lsblk -nso NAME" not in code and "lsblk -rnso NAME,TYPE" in code


def role():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    # Retention and schedules as TASK-066 sets them.
    assert {k: v for k, v in defaults["pbs_prune"].items() if k.startswith("keep-")} == {"keep-last": 3, "keep-daily": 7, "keep-weekly": 4, "keep-monthly": 3}
    assert defaults["pbs_gc_schedule"].split()[0] in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"), "weekly"
    assert defaults["pbs_verify"]["schedule"] and defaults["pbs_verify"]["outdated-after"] == 30
    # The disk: formatted only when blkid finds nothing; refused when it is the system disk, too small, or carries
    # anything but our own filesystem; mounted by UUID; the mount point immutable while empty.
    mkfs = by_name["Create the datastore filesystem on the empty disk"]
    assert mkfs["when"] == "pbs_disk_facts.state == 'empty'" and mkfs["ansible.builtin.command"].startswith("mkfs.xfs -L ")
    for text in ((ROLE / "tasks/main.yml").read_text(), (ROLE / "files/datastore-disk.sh").read_text()):
        for line in [l for l in text.splitlines() if "mkfs" in l and not l.lstrip().startswith("#")]:
            assert not re.search(r"\s-[a-zA-Z]*f\b|--force", line), f"mkfs is never forced: {line}"
    assert defaults["pbs_datastore_filesystem"] == "xfs" and defaults["pbs_datastore_disk"] == "/dev/disk/by-id/virtio-PBS-DATASTORE"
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
    assert [u["userid"] for u in identities["users"]] == ["doku-lab@pbs", "metrics@pbs"]
    assert {(a["path"], a["role"], a["auth_id"]) for a in identities["acls"]} == {
        ("/datastore/main", "DatastoreBackup", "doku-lab@pbs"), ("/datastore/main", "DatastoreBackup", "doku-lab@pbs!pve"),
        ("/", "Audit", "metrics@pbs"), ("/", "Audit", "metrics@pbs!exporter"), ("/", "Admin", "someone@authentik")}
    assert identities["tokens"][0] == {"userid": "doku-lab@pbs", "name": "pve", "comment": "Proxmox VE cluster doku-lab (storage pbs)",
                                       "store_as": "PBS_DOKU_LAB_TOKEN_SECRET", "stored": False}
    assert identities["tokens"][1]["stored"] is True, "the exporter's environment file exists"
    # `stored` follows the run's environment (the store's /pbs path) and the exporter's file, never a default.
    assert identities_for(defaults, {"PBS_DOKU_LAB_TOKEN_SECRET": "x"})["tokens"][0]["stored"] is True
    assert identities_for(defaults, {}, pbs_exporter_token_lost=True)["tokens"][1]["stored"] is False
    assert JOBS["storage"]["username"] == "doku-lab@pbs!pve"
    firewall = env.from_string((ROLE / "templates/firewall.nft.j2").read_text()).render(**defaults)
    assert "tcp dport 10019 ip saddr != { 192.168.0.55 } drop" in firewall and "flush ruleset" not in firewall
    body = json.loads((ROLE / "files/alertmanager-body.json").read_text().replace("{{ escape title }}", "t").replace("{{ escape message }}", "m"))
    assert body[0]["labels"]["alertname"] == "PBSJobFailed" and defaults["pbs_alertmanager_url"].endswith(":9093/api/v2/alerts")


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
            self.tokens[tokenid] = f"synthetic-secret-{len(self.tokens)}"
            return json.dumps({"tokenid": tokenid, "value": self.tokens[tokenid]})
        if verb == "delete-token":
            tokenid = f"{rest[0]}!{rest[1]}"
            del self.tokens[tokenid]
            # Like PBS (inferred, not verified on 4.2): a deleted token's ACL entries go with it.
            self.state["acl"] = [a for a in self.state["acl"] if a["ugid"] != tokenid]
            return ""
        if kind == "acl":
            self.state["acl"].append({"path": rest[0], "roleid": rest[1], "ugid": single["auth-id"]})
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
    description = {
        "datastores": [{"name": "main", "path": "/mnt/datastore/main", "gc-schedule": "sun 05:30",
                        "notification-mode": "notification-system", "comment": "c", "namespaces": ["restore-test"]}],
        "prune_jobs": [dict({"id": "main-retention", "store": "main", "max-depth": 0}, **defaults["pbs_prune"]),
                       {"id": "main-restore-test", "store": "main", "ns": "restore-test", "schedule": "daily 04:30", "keep-last": 1}],
        "verify_jobs": [dict({"id": "main-verify", "store": "main"}, **defaults["pbs_verify"])],
        "openid": [dict(defaults["pbs_oidc"], **{"rotate-client-key": False})],
        "webhooks": [{"name": "alertmanager", "url": "http://192.168.0.55:9093/api/v2/alerts", "method": "post", "comment": "c",
                      "header": [{"name": "Content-Type", "value": "application/json"}],
                      "body": (ROLE / "files/alertmanager-body.json").read_text().strip()}],
        "matchers": [{"name": "failures", "target": ["alertmanager"], "match-severity": ["error"], "comment": "c"}],
        **identities,
    }
    fake, made = FakePBS(), []
    mounted = {"/mnt/datastore/main"}
    server = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={"PBS_OIDC_CLIENT_KEY": "synthetic-oidc"},
                          isdir=lambda p: p in made, mkdir=made.append)
    # Check mode on a fresh server: everything is listed, nothing is changed, no secret appears.
    answer = server.apply(dict(description, check=True))
    assert answer["changed"] is False and answer["secrets"] == {} and len(answer["actions"]) >= 14
    assert all(c[1] in ("datastore", "prune-job", "verify-job", "user", "acl", "openid", "notification") and
               ("list" in c or "list-tokens" in c or "show" in c) for c in fake.calls), "check mode only reads"
    # Apply: the datastore, its namespace, the jobs, the identities, the realm, the target and the matcher.
    server = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={"PBS_OIDC_CLIENT_KEY": "synthetic-oidc"},
                          isdir=lambda p: p in made, mkdir=made.append)
    answer = server.apply(description)
    assert answer["changed"] and set(answer["secrets"]) == {"PBS_DOKU_LAB_TOKEN_SECRET", "PBS_EXPORTER_TOKEN"}
    # Tokens come after everything else that can fail, and their rights right after them.
    verbs = [" ".join(c[1:4]) for c in fake.calls]
    first_token = verbs.index("user generate-token doku-lab@pbs")
    assert first_token > max(i for i, v in enumerate(verbs) if v.startswith(("notification matcher create", "openid create")))
    token_grant = next(i for i, c in enumerate(fake.calls) if c[1:3] == ["acl", "update"] and "!" in c[-1])
    assert token_grant > first_token and all("!" not in c[-1] for c in fake.calls[:first_token] if c[1:3] == ["acl", "update"])
    assert made == ["/mnt/datastore/main/ns/restore-test"]
    store = fake.state["datastore"][0]
    assert store["path"] == "/mnt/datastore/main" and store["gc-schedule"] == "sun 05:30" and "reuse-datastore" not in store
    (retention,) = [j for j in fake.state["prune-job"] if j["id"] == "main-retention"]
    assert (retention["keep-last"], retention["keep-daily"], retention["keep-weekly"], retention["keep-monthly"], retention["max-depth"]) == ("3", "7", "4", "3", "0")
    assert {(a["path"], a["roleid"], a["ugid"]) for a in fake.state["acl"]} >= {("/datastore/main", "DatastoreBackup", "doku-lab@pbs!pve")}
    (realm,) = fake.state["openid"]
    assert realm["client-key"] == "synthetic-oidc" and realm["issuer-url"] == "https://auth.doku-lab.net/application/o/pbs/"
    (hook,) = fake.state["webhook"]
    assert base64.b64decode(hook["body"]).decode().startswith('[{"labels": {"alertname": "PBSJobFailed"')
    assert hook["header"] == [f"name=Content-Type,value={base64.b64encode(b'application/json').decode()}"]
    assert fake.state["matcher"][0]["target"] == ["alertmanager"] and fake.state["matcher"][0]["match-severity"] == ["error"]
    assert not [c for c in fake.calls if any(w in c for w in ("remove", "delete"))], "nothing removed"
    secret_calls = [c for c in fake.calls if "synthetic-oidc" in c]
    assert len(secret_calls) == 1 and "create" in secret_calls[0]
    # A second run, its secrets now in the store, changes nothing and creates no token (secrets cannot be read back).
    description = dict(description, **identities_for(defaults, {"PBS_DOKU_LAB_TOKEN_SECRET": "stored"}))
    fake.calls.clear()
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=made.append).apply(description)
    assert again == {"changed": False, "actions": [], "secrets": {}}, again
    # A changed schedule is an update of that key only.
    changed = copy.deepcopy(description)
    changed["prune_jobs"][0]["schedule"] = "daily 05:00"
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=made.append).apply(changed)
    assert again["actions"] == ["update prune-job main-retention: schedule"]
    # A token whose secret the store lacks (said explicitly: stored false) is replaced, and its rights granted again
    # (PBS drops a deleted token's ACL entries); the only deletion there is.
    lost = dict(description, **identities_for(defaults, {}, pbs_exporter_token_lost=True))
    again = apply.Server(runner=fake, ismount=lambda p: p in mounted, environ={}, isdir=lambda p: p in made, mkdir=made.append).apply(lost)
    assert [a for a in again["actions"] if "token" in a or "!" in a] == [
        "delete token doku-lab@pbs!pve (the secret store holds no secret for it; replaced)", "generate token doku-lab@pbs!pve",
        "delete token metrics@pbs!exporter (the secret store holds no secret for it; replaced)", "generate token metrics@pbs!exporter",
        "grant DatastoreBackup on /datastore/main to doku-lab@pbs!pve", "grant Audit on / to metrics@pbs!exporter"]
    assert set(again["secrets"]) == {"PBS_DOKU_LAB_TOKEN_SECRET", "PBS_EXPORTER_TOKEN"}
    # Never silently: a token without `stored` or `store_as` is refused before anything is generated.
    for key in ("stored", "store_as"):
        unsaid = copy.deepcopy(description)
        del unsaid["tokens"][0][key]
        try:
            never = FakePBS()
            apply.Server(runner=never, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"}, isdir=lambda p: False,
                         mkdir=lambda p: None).apply(unsaid)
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
        server = apply.Server(runner=FakePBS(), ismount=lambda p: p in mounted, environ={}, isdir=lambda p: False, mkdir=lambda p: None)
        broken(description_copy, server.__dict__)
        try:
            server.apply(description_copy)
            raise AssertionError(message)
        except apply.Failure as error:
            assert message in str(error), (message, error)
    moved = FakePBS()
    moved.state["datastore"].append({"name": "main", "path": "/srv/elsewhere"})
    try:
        apply.Server(runner=moved, ismount=lambda p: True, environ={}, isdir=lambda p: False, mkdir=lambda p: None).apply(description)
        raise AssertionError("a datastore at another path must be refused")
    except apply.Failure as error:
        assert "not /mnt/datastore/main" in str(error)
    # A reinstalled server finds the chunks of the surviving disk: the datastore is taken over.
    reused = FakePBS()
    apply.Server(runner=reused, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"},
                 isdir=lambda p: p.endswith("/.chunks"), mkdir=lambda p: None).apply(description)
    assert reused.state["datastore"][0]["reuse-datastore"] == "true"


def failures_keep_secrets(apply, description):
    """Whatever fails after a token was generated (a refusal, an unexpected CLI answer), the helper's answer still
    carries its secret, and main() prints it with failed: true for the role to write before it stops."""
    fresh = dict(description, tokens=[dict(t, stored=False) for t in description["tokens"]])

    def run_main(fake):
        server = apply.Server(runner=fake, ismount=lambda p: True, environ={"PBS_OIDC_CLIENT_KEY": "k"},
                              isdir=lambda p: False, mkdir=lambda p: None)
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
    assert code == 1 and "no 'value'" in answer["msg"] and "synthetic-secret-0" in answer["secrets"]["PBS_DOKU_LAB_TOKEN_SECRET_UNPARSED"]


class FakeCluster:
    """ssh to pve-management and to the server: pvesh, pvesm and proxmox-backup-manager cert info, from memory."""

    def __init__(self, fingerprint="aa:" * 31 + "aa", cert_info="json"):
        self.storages, self.jobs, self.hooks, self.matchers = [], [], [], []
        self.fingerprint, self.calls, self.cert_info = fingerprint, [], cert_info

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
        if text.startswith("pvesh get /cluster/notifications/endpoints/webhook"):
            return json.dumps(self.hooks)
        if text.startswith("pvesh get /cluster/notifications/matchers"):
            return json.dumps(self.matchers)
        if "pvesm add pbs" in text:
            words = shlex.split(command.split("pvesm add pbs ", 1)[1].split(' --password')[0])
            record = {"storage": words[0], "type": "pbs", **dict(zip([w[2:] for w in words[1::2]], words[2::2]))}
            self.storages.append(record)
            return ""
        if text.startswith("pvesh create /cluster/backup"):
            options = dict(zip([w[2:] for w in command[3::2]], command[4::2]))
            self.jobs.append(options)
            return ""
        if text.startswith("pvesh create /cluster/notifications/endpoints/webhook"):
            self.hooks.append({"name": command[command.index("--name") + 1]})
            return ""
        if text.startswith("pvesh create /cluster/notifications/matchers"):
            self.matchers.append({"name": command[command.index("--name") + 1]})
            return ""
        if "pvesm set " in text:
            assert text.startswith("set -eu; IFS= read -r secret; ") and text.endswith(' --password "$secret"') and stdin, text
            words = shlex.split(command.split("pvesm set ", 1)[1].split(' --password')[0])
            record = next(s for s in self.storages if s["storage"] == words[0])
            record.update(dict(zip([w[2:] for w in words[1::2]], words[2::2])), password=stdin.strip())
            return ""
        if text.startswith("pvesh set /cluster/backup/"):
            return ""
        raise AssertionError(f"unexpected command {text}")


def coverage():
    """Every guest of the cluster once: in a job or excluded with a reason; the Windows VMs excluded."""
    listed = [g for job in JOBS["jobs"] for g in job["guests"]] + JOBS["excluded"]
    vmids = [g["vmid"] for g in listed]
    assert len(vmids) == len(set(vmids)) == 30, len(vmids)
    windows = {g["vmid"] for g in JOBS["excluded"] if g["name"].startswith(("w10-", "w11-"))}
    assert windows == {501, 502, 700, 701} and sum(g["gib"] for g in JOBS["excluded"] if g["vmid"] in windows) == 788
    assert all(g.get("reason") for g in JOBS["excluded"]) and all(g.get("why") for job in JOBS["jobs"] for g in job["guests"])
    daily = {g["vmid"] for g in JOBS["jobs"][0]["guests"]}
    # Recovery-critical (ADR-020, ADR-015) and management guests every night.
    assert {100, 308, 309, 354, 355, 361, 362, 363, 370, 371, 372, 373} <= daily and JOBS["jobs"][0]["schedule"] == "01:30"
    assert {g["vmid"] for g in JOBS["jobs"][1]["guests"]} == {381, 382, 383, 384, 385}, "the media containers"
    assert round(sum(g["gib"] for g in JOBS["jobs"][0]["guests"]), 1) == 421.2


def proxmox():
    global PROXMOX
    module = PROXMOX = load("pbs_proxmox", "scripts/pbs-proxmox.py")
    document = module.load()
    fake = FakeCluster()
    cluster = module.Cluster("192.168.0.10", "192.168.0.15", runner=fake, fingerprint=lambda host: "AA:" * 31 + "AA")
    changes = cluster.plan(document)
    assert [kind for kind, _, _ in changes] == ["storage-create", "storage-create", "job-create", "job-create", "job-create",
                                               "webhook-create", "matcher-create"]
    try:
        cluster.apply("")
        raise AssertionError("the storage needs its token secret")
    except module.Failure as error:
        assert "PBS_DOKU_LAB_TOKEN_SECRET" in str(error)
    cluster.apply("synthetic-token-secret")
    adds = [(c, s) for _, c, s in fake.calls if isinstance(c, str) and "pvesm add pbs" in c]
    assert len(adds) == 2 and all(s == "synthetic-token-secret\n" and "synthetic-token-secret" not in c for c, s in adds), "the secret on stdin only"
    assert all('--fingerprint ' + "aa:" * 31 + "aa" in c and "--prune-backups keep-all=1" in c for c, _ in adds)
    (test,) = [s for s in fake.storages if s["storage"] == "pbs-restore-test"]
    assert test["namespace"] == "restore-test" and test["nodes"] == "pve-lab"
    jobs = {j["id"]: j for j in fake.jobs}
    assert jobs["pbs-recovery-daily"]["vmid"].split(",")[0] == "100" and jobs["pbs-k3s-weekly"]["schedule"] == "sun 02:30"
    assert all(j["storage"] == "pbs" and j["notification-mode"] == "notification-system" for j in jobs.values())
    assert "501" not in ",".join(j["vmid"] for j in jobs.values()).split(","), "the Windows VMs are not backed up"
    # Applied: the next plan is empty; a job of the cluster not in the file is left alone.
    fake.jobs.append({"id": "operator-own", "schedule": "sat 12:00"})
    again = module.Cluster("192.168.0.10", "192.168.0.15", runner=fake, fingerprint=lambda host: "aa:" * 31 + "aa")
    assert again.plan(document) == [] and "job operator-own: on the cluster without an entry here (left alone)" in again.lines
    # A drifted job is updated, never recreated.
    fake.jobs[0]["schedule"] = "02:00"
    again = module.Cluster("192.168.0.10", "192.168.0.15", runner=fake, fingerprint=lambda host: "aa:" * 31 + "aa")
    assert again.plan(document) == [("job-update", "pbs-recovery-daily", {"schedule": "01:30"})]
    # Refusals: a certificate on the network that is not the server's own; a storage of that name of another type.
    mismatch = module.Cluster("192.168.0.10", "192.168.0.15", runner=FakeCluster(), fingerprint=lambda host: "bb:" * 31 + "bb")
    try:
        mismatch.plan(document)
        raise AssertionError("fingerprint mismatch accepted")
    except module.Failure as error:
        assert "not the server's own" in str(error)
    other = FakeCluster()
    other.storages.append({"storage": "pbs", "type": "nfs"})
    try:
        module.Cluster("192.168.0.10", "192.168.0.15", runner=other, fingerprint=lambda host: "aa:" * 31 + "aa").plan(document)
        raise AssertionError("another storage named pbs accepted")
    except module.Failure as error:
        assert "not a Proxmox Backup Server storage" in str(error)
    # The certificate read with openssl when cert info has no JSON form (or no such command): same check, same refusal.
    for form in ("text", "missing"):
        for presented, accepted in (("aa:" * 31 + "aa", True), ("bb:" * 31 + "bb", False)):
            cluster = module.Cluster("192.168.0.10", "192.168.0.15", runner=FakeCluster(cert_info=form), fingerprint=lambda host: presented)
            try:
                cluster.plan(document)
                assert accepted, form
            except module.Failure as error:
                assert not accepted and "not the server's own" in str(error), (form, error)
    # A storage of that name pointing at another server, datastore or user is refused, never repointed.
    for key, value in (("server", "192.168.0.99"), ("username", "root@pam"), ("datastore", "old")):
        elsewhere = FakeCluster()
        elsewhere.storages.append(dict(fake.storages[0], **{key: value}))
        try:
            module.Cluster("192.168.0.10", "192.168.0.15", runner=elsewhere, fingerprint=lambda host: "aa:" * 31 + "aa").plan(document)
            raise AssertionError(key)
        except module.Failure as error:
            assert "points elsewhere" in str(error) and key in str(error)
    # A rebuilt server (new certificate): the storages are updated with the fingerprint and the token secret, which
    # travels on standard input; without the secret nothing is written.
    rebuilt = FakeCluster(fingerprint="cc:" * 31 + "cc")
    rebuilt.storages, rebuilt.jobs, rebuilt.hooks, rebuilt.matchers = copy.deepcopy(fake.storages), copy.deepcopy(fake.jobs), fake.hooks, fake.matchers
    rebuilt.jobs[0]["schedule"] = "01:30"
    cluster = module.Cluster("192.168.0.10", "192.168.0.15", runner=rebuilt, fingerprint=lambda host: "cc:" * 31 + "cc")
    assert [(k, n, o) for k, n, o in cluster.plan(document)] == [("storage-update", "pbs", {"fingerprint": "cc:" * 31 + "cc"}),
                                                                ("storage-update", "pbs-restore-test", {"fingerprint": "cc:" * 31 + "cc"})]
    assert "storage pbs: to update fingerprint, token secret to write" in cluster.lines
    try:
        cluster.apply("")
        raise AssertionError("an update without the secret")
    except module.Failure as error:
        assert "PBS_DOKU_LAB_TOKEN_SECRET" in str(error) and not [c for _, c, _ in rebuilt.calls if "pvesm set" in str(c)]
    cluster.apply("new-synthetic-secret")
    assert all(s["password"] == "new-synthetic-secret" and s["fingerprint"] == "cc:" * 31 + "cc" for s in rebuilt.storages)
    assert not [c for _, c, _ in rebuilt.calls if "new-synthetic-secret" in str(c)], "the secret never on a command line here"
    # After pbs-configure replaced the token, only the secret differs: PBS_PROXMOX_SET_PASSWORD writes it.
    quiet_plan = module.Cluster("192.168.0.10", "192.168.0.15", runner=rebuilt, fingerprint=lambda host: "cc:" * 31 + "cc")
    assert quiet_plan.plan(document) == []
    forced = module.Cluster("192.168.0.10", "192.168.0.15", runner=rebuilt, fingerprint=lambda host: "cc:" * 31 + "cc", set_password=True)
    assert forced.plan(document) == [("storage-update", "pbs", {}), ("storage-update", "pbs-restore-test", {})]
    forced.apply("third-synthetic-secret")
    assert all(s["password"] == "third-synthetic-secret" for s in rebuilt.storages)
    source = (ROOT / "scripts/pbs-proxmox.py").read_text()
    assert not re.search(r"pvesm (remove|delete)|pvesh delete|qm destroy", source), "never removes"


class FakeLab:
    """ssh to pve-lab and to the server for the restore test: a running disposable VM 901 with an agent."""

    def __init__(self, marker_survives=True, target_exists=False):
        self.vms = {901: {"vmid": 901, "name": "lab-disp-01", "status": "running"}}
        if target_exists:
            self.vms[999] = {"vmid": 999, "name": "someone-elses", "status": "stopped"}
        self.files, self.backups, self.calls, self.marker_survives = {}, [], [], marker_survives

    def __call__(self, host, command, stdin=None):
        self.calls.append((host, command))
        if host == "192.168.0.15":
            assert command[:3] == ["proxmox-backup-manager", "verify", "main"] and "--ns" in command
            for backup in self.backups:
                backup["verification"] = {"state": "ok"}
            return ""
        assert host == "192.168.0.16"
        c = command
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
            self.vms[999] = {"vmid": 999, "name": "lab-disp-01", "status": "stopped"}
            return ""
        if c[:3] == ["pvesh", "get", "/nodes/pve-lab/qemu/999/config"]:
            return json.dumps({"net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0"})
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
    lab = FakeLab()
    result = RESTORE.RestoreTest(runner=lab, sleep=lambda s: None, nonce="synthetic-nonce").test(901)
    assert result["exit_code"] == 0, result
    assert result["checks"] == {"backup": "ok", "verify": "ok", "restore": "ok", "boot": "ok", "marker": "ok", "cleanup": "removed"}
    assert 999 not in lab.vms and lab.vms[901]["status"] == "running", "the copy is gone, the source untouched"
    assert not [c for _, c in lab.calls if c[:2] in (["qm", "destroy"], ["qm", "stop"]) and c[2] != "999"]
    # A marker that differs fails the test (4) and the copy is still removed.
    lab = FakeLab(marker_survives=False)
    result = RESTORE.RestoreTest(runner=lab, sleep=lambda s: None, nonce="synthetic-nonce").test(901)
    assert result["exit_code"] == 4 and result["checks"]["marker"] == "differs" and result["checks"]["cleanup"] == "removed"
    # Guards: only a disposable VM as source; an existing 999 is never touched.
    result = RESTORE.RestoreTest(runner=FakeLab(), sleep=lambda s: None).test(100)
    assert result["exit_code"] == 2 and "disposable" in result["result"]
    lab = FakeLab(target_exists=True)
    result = RESTORE.RestoreTest(runner=lab, sleep=lambda s: None).test(901)
    assert result["exit_code"] == 2 and lab.vms[999]["name"] == "someone-elses" and "cleanup" not in result["checks"]
    assert not [c for _, c in lab.calls if c[0] in ("vzdump", "qmrestore") or c[:2] == ["qm", "destroy"]]


def gates():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PBS_", "SSO_"))}
    for target, variable in (("pbs-configure", "PBS_CONFIGURE_APPROVED"), ("pbs-proxmox-apply", "PBS_PROXMOX_APPROVED"),
                             ("pbs-restore-test", "PBS_RESTORE_TEST_APPROVED"), ("pbs-secrets", "PBS_SECRETS_APPROVED")):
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


def main():
    settings()
    answer_file()
    datastore_disk()
    role()
    helper()
    coverage()
    proxmox()
    restore_test()
    gates()
    print("PASS: shared settings agree, answer file selects the system disk only, the disk examined with real lsblk output "
          "and formatted only when both probes find nothing, configuration helper (tokens last, secrets kept on failure, "
          "replaced only when said lost), cluster registration (openssl fallback, no repointing, secret on stdin), restore "
          "test on fakes, coverage of the 30 guests, Make gates")


if __name__ == "__main__":
    main()
