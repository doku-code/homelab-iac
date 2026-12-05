#!/usr/bin/env python3
"""Client-side encryption keys of Proxmox Backup Server (TASK-066, ADR-024), on the operator workstation.

  create  [--client doku-lab]                         make pbs-keys
  check   --copy phase|bundle --master-key <file>     make pbs-key-check

`create` makes what the store's path /pbs does not hold yet, with proxmox-backup-client in the pinned Debian container
of services/pbs/pbs.yaml (the workstation is Ubuntu):
  - the client's encryption key (`key create --kdf none`: Proxmox VE keeps it unprotected in
    /etc/pve/priv/storage/<storage>.enc, root only), for the store under the client's `encryption_key_as`;
  - once for all clients, the master RSA key pair (`key create-master-key`: it asks for the master passphrase, which
    the operator keeps on paper and outside the homelab); the public half for the store (PBS_MASTER_PUBKEY, base64),
    the private half (passphrase-protected) and its paper copy (`key paperkey --output-format text`) in
    .local/pbs/keys/ for `make pbs-recovery-export` and the printer, never in the store, on PBS or on a Proxmox host.
The values for the store are written to .local/pbs/new-keys.env, which the Make target stores and removes.

`check` proves the key can be recovered without the cluster and that a copy is the same key: from the newest backup
of the restore test's storage it fetches rsa-encrypted.key (the client's key encrypted to the master key, in every
backup), decrypts it with the master private key given (asks for the passphrase), and compares the recovered key's
fingerprint with the storage's (`encryption-key` in the cluster's storage configuration) and with the copy in the
environment (PBS_DOKU_LAB_ENCRYPTION_KEY, from the store: --copy phase, or from the recovery bundle: --copy bundle). On
success it records the copy in .local/pbs/key-copies-verified.json, which scripts/pbs-proxmox.py requires before it
creates backup jobs. The recovered key is removed with the working directory; nothing is printed but fingerprints.
"""
import argparse
import base64
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "services/pbs/pbs.yaml"
LOCAL = ROOT / ".local/pbs"
KEYS = LOCAL / "keys"
NEW_KEYS = LOCAL / "new-keys.env"


def proxmox():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pbs_proxmox", ROOT / "scripts/pbs-proxmox.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PROXMOX = proxmox()
Failure = PROXMOX.Failure


def install_lines(settings):
    """The Proxmox repository with its checked keyring, then the pinned proxmox-backup-client."""
    a, version = settings["assistant"], settings["encryption"]["client_package_version"]
    return [
        "set -eu",
        "apt-get update -qq",
        "apt-get install -y -qq --no-install-recommends ca-certificates curl >/dev/null",
        f"curl -fsSL -o /usr/share/keyrings/proxmox-archive-keyring.gpg {a['keyring_url']}",
        f"echo '{a['keyring_sha256']}  /usr/share/keyrings/proxmox-archive-keyring.gpg' | sha256sum -c --quiet",
        f"printf 'Types: deb\\nURIs: {a['repository']}\\nSuites: {a['suite']}\\nComponents: {a['component']}\\n"
        "Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg\\n' > /etc/apt/sources.list.d/proxmox.sources",
        "apt-get update -qq",
        f"apt-get install -y -qq --no-install-recommends proxmox-backup-client={version} >/dev/null",
    ]


def container(settings, lines, workdir, env_names=(), interactive=None):
    """Runs the lines in the pinned container with workdir as /work; values pass by name (-e NAME), never on argv."""
    engine = shutil.which("docker") or shutil.which("podman")
    if not engine:
        raise Failure("docker or podman is needed for proxmox-backup-client")
    interactive = sys.stdin.isatty() if interactive is None else interactive
    argv = [engine, "run", "--rm", *(["-it"] if interactive else ["-i"]), "-e", f"HOST_IDS={os.getuid()}:{os.getgid()}",
            *[part for name in env_names for part in ("-e", name)], "-v", f"{workdir}:/work", settings["assistant"]["image"],
            "sh", "-c", " && ".join([*install_lines(settings), *lines, 'chown -R "$HOST_IDS" /work'])]
    return subprocess.run(argv).returncode


def workdir():
    LOCAL.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="work-", dir=LOCAL))


class Keys:
    def __init__(self, settings=None, runner=container, environ=os.environ, keys=KEYS, new_keys=NEW_KEYS,
                 record=None, now=None, work=workdir):
        self.settings = settings or yaml.safe_load(SETTINGS.read_text())
        self.run, self.environ, self.keys, self.new_keys = runner, environ, Path(keys), Path(new_keys)
        self.record_path = Path(record) if record else PROXMOX.VERIFIED
        self.now = now or (lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.workdir = work

    def client(self, name=None):
        clients = {c["name"]: c for c in self.settings["clients"]}
        name = name or self.settings["clients"][0]["name"]
        if name not in clients:
            raise Failure(f"client {name!r} is not in services/pbs/pbs.yaml clients")
        return clients[name]

    def create(self, client_name=None):
        client = self.client(client_name)
        key_name, master_name = client["encryption_key_as"], self.settings["encryption"]["master_pubkey_as"]
        if self.new_keys.exists():
            raise Failure(f"{self.new_keys} exists: keys of an earlier run are not stored yet (scripts/secrets.py set /pbs < it); nothing created")
        want_key, want_master = not self.environ.get(key_name), not self.environ.get(master_name)
        if not want_master and not want_key:
            print(f"/pbs holds {key_name} and {master_name}: kept, nothing created")
            return 0
        if want_master and (self.keys / "master-private.pem").exists():
            raise Failure(f"{self.keys}/master-private.pem exists but {master_name} is not in the store: store its public half, "
                          "never make a second master key silently; nothing created")
        lines = []
        if want_key:
            lines.append("proxmox-backup-client key create --kdf none /work/encryption-key.json")
        if want_master:
            lines += ["cd /work", "proxmox-backup-client key create-master-key",
                      "proxmox-backup-client key paperkey /work/master-private.pem --output-format text > /work/master-paperkey.txt"]
        work = self.workdir()
        try:
            if self.run(self.settings, lines, work, interactive=want_master or None) != 0:
                raise Failure("proxmox-backup-client failed in the container; nothing stored")
            values = {}
            if want_key:
                text = (work / "encryption-key.json").read_text()
                fingerprint = PROXMOX.key_fingerprint(text, key_name)
                values[key_name] = json.dumps(json.loads(text), separators=(",", ":"))
                print(f"{key_name}: encryption key {fingerprint} created")
            if want_master:
                values[master_name] = base64.b64encode((work / "master-public.pem").read_bytes()).decode()
                self.keys.mkdir(mode=0o700, parents=True, exist_ok=True)
                for name in ("master-private.pem", "master-public.pem", "master-paperkey.txt"):
                    shutil.move(str(work / name), self.keys / name)
                    (self.keys / name).chmod(0o600)
                print(f"{master_name}: master key pair created; private half and paper copy in {self.keys}/ "
                      "(print master-paperkey.txt, then make pbs-recovery-export)")
            old = os.umask(0o077)
            try:
                self.new_keys.write_text("".join(f"{name}={value}\n" for name, value in values.items()))
            finally:
                os.umask(old)
            return 0
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def recover(self, storage, snapshot, master_key, client):
        """The client's key recovered from a backup's rsa-encrypted.key with the master private key: its JSON text."""
        if not Path(master_key).is_file():
            raise Failure(f"no master private key at {master_key} (from the recovery bundle's companion file or the paper copy)")
        secret = self.environ.get(client["store_as"])
        if not secret:
            raise Failure(f"{client['store_as']} is not set (store path /pbs): the backup cannot be read without it")
        work = self.workdir()
        try:
            shutil.copyfile(master_key, work / "master-private.pem")
            env = {"PBS_PASSWORD": secret, "PBS_FINGERPRINT": storage["fingerprint"],
                   "PBS_REPOSITORY": f"{storage['username']}@{storage['server']}:{storage['datastore']}",
                   "PBS_NS": storage.get("namespace", ""), "PBS_SNAPSHOT": snapshot}
            lines = ['proxmox-backup-client restore "$PBS_SNAPSHOT" rsa-encrypted.key /work/rsa-encrypted.key --ns "$PBS_NS"',
                     "proxmox-backup-client key import-with-master-key /work/recovered.json --master-keyfile /work/master-private.pem "
                     "--encrypted-keyfile /work/rsa-encrypted.key --kdf none"]
            saved = {name: os.environ.get(name) for name in env}
            os.environ.update(env)
            try:
                code = self.run(self.settings, lines, work, env_names=tuple(env))
            finally:
                for name, value in saved.items():
                    os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)
            if code != 0 or not (work / "recovered.json").is_file():
                raise Failure(f"the key could not be recovered from {snapshot} with the master key (exit {code})")
            return (work / "recovered.json").read_text()
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def write_record(self, fingerprint, **updates):
        try:
            record = json.loads(self.record_path.read_text())
        except (OSError, ValueError):
            record = {}
        if record.get("fingerprint") != fingerprint:
            record = {"fingerprint": fingerprint}
        for key, value in updates.items():
            if key == "copies":
                record.setdefault("copies", {}).update(value)
            else:
                record[key] = value
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        self.record_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        return record

    def check(self, cluster, copy, master_key):
        """Recover the key from the restore test's newest backup with the master key; compare with the storage and the copy."""
        document = cluster.document
        client, test = document["_client"], document["restore_test_storage"]
        key_name = client["encryption_key_as"]
        storages = {s["storage"]: s for s in cluster.get("/storage")}
        storage = storages.get(test["id"])
        if not storage or not storage.get("encryption-key"):
            raise Failure(f"storage {test['id']} is not on the cluster or not encrypted: make pbs-proxmox-apply first")
        storage_fp = str(storage["encryption-key"]).lower()
        backups = [s for s in cluster.get(f"/nodes/{test['nodes']}/storage/{test['id']}/content") if s.get("content") == "backup"]
        if not backups:
            raise Failure(f"no backup on {test['id']}: make pbs-restore-test first (it makes one)")
        volid = max(backups, key=lambda s: s.get("ctime", 0))["volid"]
        snapshot = volid.split(":", 1)[1].removeprefix("backup/")
        recovered = PROXMOX.key_fingerprint(self.recover(storage, snapshot, master_key, client), "the recovered key")
        copy_text = self.environ.get(key_name)
        if not copy_text:
            raise Failure(f"{key_name} is not in the environment: run under the {copy} copy (guide, 'Key custody')")
        copy_fp = PROXMOX.key_fingerprint(copy_text, f"{key_name} ({copy})")
        result = {"snapshot": snapshot, "recovered": recovered, "storage": storage_fp, copy: copy_fp}
        print(json.dumps(result, indent=2))
        if not recovered == storage_fp == copy_fp:
            raise Failure("the fingerprints differ: the key copies are not verified; no job may be created")
        self.write_record(recovered, copies={copy: {"at": self.now(), "snapshot": snapshot}})
        print(f"{copy} copy of the encryption key verified; recorded in {self.record_path}")
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--client")
    check = sub.add_parser("check")
    check.add_argument("--copy", choices=("phase", "bundle"), required=True)
    check.add_argument("--master-key", required=True, type=Path)
    check.add_argument("--file", type=Path, default=PROXMOX.JOBS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        keys = Keys()
        if args.command == "create":
            return keys.create(args.client)
        document = PROXMOX.load(args.file)
        host = os.environ.get("PBS_PROXMOX_HOST", document["_client"]["hosts"][0])
        if host not in document["_client"]["hosts"]:
            raise Failure(f"{host} is not one of the hosts of client {document['_client']['name']}; refused")
        return keys.check(PROXMOX.Cluster(host, document), args.copy, args.master_key)
    except Failure as error:
        print(f"pbs-keys: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
