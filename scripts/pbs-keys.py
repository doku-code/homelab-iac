#!/usr/bin/env python3
"""Client-side encryption keys of Proxmox Backup Server (TASK-066, ADR-024), on the operator workstation.

  create  [--client doku-lab]                         make pbs-keys
  check   --copy phase|bundle --master-key <file> --master-source companion|paper     make pbs-key-check
  forget-check                                        make pbs-forget-check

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
backup), decrypts it with the master private key given (asks for the passphrase), and compares
  - the recovered key's fingerprint with both storages' (`encryption-key` in the cluster's storage configuration);
  - the recovered key's bytes (`data`, both made with --kdf none) with the copy's in the environment
    (PBS_DOKU_LAB_ENCRYPTION_KEY). The fingerprint is a label stored beside the key: equal labels prove nothing.
The copy's label must match the active store, read from .local/secret-store as scripts/secrets.py reads it: `phase`
for --copy phase, `recovery` (the bundle) for --copy bundle. The master key given must not be the original in
.local/pbs/keys: the check exercises a recovery copy, the companion file's (--master-source companion) or one rebuilt
from the paper copy (--master-source paper). On success it records the copy and the master key's source under the key's
fingerprint in .local/pbs/key-copies-verified.json (other keys' entries are kept), which scripts/pbs-proxmox.py
requires before it creates backup jobs. Nothing is printed but fingerprints.

`forget-check` proves the client cannot remove backups: as the cluster's token it asks PBS to forget the restore
test's newest snapshot (`proxmox-backup-client snapshot forget`, the token's DatastoreBackup gives no Datastore.Prune)
and passes only when PBS refuses with 403. If PBS removed it, the right is too broad: the run fails loudly (only a
restore-test snapshot is lost). The client can still fill the datastore or crowd out the retention with many
backups; the second copy (follow-up) is the defence against that.

Working directories (the recovered key, a copy of the master key) are made under $XDG_RUNTIME_DIR (memory, the
operator's only) when it exists, else .local/pbs; removed on exit, on SIGTERM and SIGHUP, and a directory left by a
killed run (its process gone) is removed by the next run.
"""
import argparse
import base64
import datetime
import json
import os
import re
import shutil
import signal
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
STORE_FILE = ROOT / ".local/secret-store"
# The copy's label and the store that must be active when it is checked (scripts/secrets.py store names).
COPY_STORES = {"phase": "phase", "bundle": "recovery"}
MASTER_SOURCES = ("companion", "paper")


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


def work_parents():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return [Path(runtime)] if runtime and Path(runtime).is_dir() else [LOCAL]


def sweep(parents=None):
    """Removes working directories of runs whose process is gone (named pbs-work-<pid>-…); returns what it removed."""
    removed = []
    for parent in parents or [*work_parents(), LOCAL]:
        for path in Path(parent).glob("pbs-work-*") if Path(parent).is_dir() else []:
            pid = path.name.split("-")[2]
            alive = pid.isdigit() and Path(f"/proc/{pid}").exists() and int(pid) != 0
            if not alive and path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
                removed.append(path)
    return removed


def workdir():
    parent = work_parents()[0]
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"pbs-work-{os.getpid()}-", dir=parent))


def active_store(path=STORE_FILE, environ=os.environ):
    """The store scripts/secrets.py uses, as it chooses it: the environment variable SECRET_STORE first (which
    `secrets.py run` also passes to the command it runs), else the one word in .local/secret-store."""
    chosen = (environ.get("SECRET_STORE") or "").strip()
    if chosen:
        return chosen
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def under(path, directory):
    try:
        Path(path).resolve().relative_to(Path(directory).resolve())
        return True
    except ValueError:
        return False


class Keys:
    def __init__(self, settings=None, runner=container, environ=os.environ, keys=KEYS, new_keys=NEW_KEYS,
                 record=None, now=None, work=workdir, store_file=STORE_FILE):
        self.settings = settings or yaml.safe_load(SETTINGS.read_text())
        self.run, self.environ, self.keys, self.new_keys = runner, environ, Path(keys), Path(new_keys)
        self.record_path = Path(record) if record else PROXMOX.VERIFIED
        self.now = now or (lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.workdir, self.store_file = work, Path(store_file)

    def refuse_original(self, master_key):
        """A check or drill exercises a recovery copy of the master key, never the original that pbs-keys made."""
        if under(master_key, self.keys):
            raise Failure(f"{master_key} is the original master key in {self.keys}: give the recovery copy (decrypted from "
                          "the bundle's companion file, or rebuilt from the paper copy), outside that directory")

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

    def in_container(self, lines, work, env):
        """Runs the lines with the values in the container's environment (by name, never on a command line)."""
        saved = {name: os.environ.get(name) for name in env}
        os.environ.update(env)
        try:
            return self.run(self.settings, lines, work, env_names=tuple(env))
        finally:
            for name, value in saved.items():
                os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)

    @staticmethod
    def client_env(storage, secret, snapshot):
        return {"PBS_PASSWORD": secret, "PBS_FINGERPRINT": storage["fingerprint"],
                "PBS_REPOSITORY": f"{storage['username']}@{storage['server']}:{storage['datastore']}",
                "PBS_NS": storage.get("namespace", ""), "PBS_SNAPSHOT": snapshot}

    @staticmethod
    def newest_test_snapshot(cluster, sid=None):
        """The newest backup on the restore test's storage, or on `sid` (read on the restore test's node, pve-lab)."""
        test = cluster.document["restore_test_storage"]
        sid = sid or test["id"]
        backups = [s for s in cluster.get(f"/nodes/{test['nodes']}/storage/{sid}/content") if s.get("content") == "backup"]
        if not backups:
            hint = "make pbs-restore-test first (it makes one)" if sid == test["id"] else "wait for the first job's backup"
            raise Failure(f"no backup on {sid}: {hint}")
        volid = max(backups, key=lambda s: s.get("ctime", 0))["volid"]
        return volid.split(":", 1)[1].removeprefix("backup/")

    # A snapshot that cannot exist (backup id 0, a date before the datastore): what the probes of the other namespaces
    # ask PBS to forget. PBS checks the namespace's privileges (Datastore.Modify or Datastore.Prune) before it looks the
    # snapshot up (proxmox-backup src/api2/admin/datastore.rs, delete_snapshot: check_privs_and_load_store first), so a
    # client with DatastoreBackup only gets 403, and one with more gets "not found": nothing real is at risk there.
    PROBE_SNAPSHOT = "ct/0/2000-01-01T00:00:00Z"
    # PBS's own refusal only: its message ("permission check failed") or the HTTP status 403. A local "Permission
    # denied (os error 13)" (a key file, the working directory) is not PBS refusing anything and fails the check.
    PBS_REFUSAL = re.compile(r"permission check failed|\(403\)|\b403 Forbidden\b|status(?: code)?:? 403\b")

    def forget(self, storage, secret, snapshot):
        work = self.workdir()
        try:
            lines = ['if proxmox-backup-client snapshot forget "$PBS_SNAPSHOT" --ns "$PBS_NS" 2> /work/forget.err; '
                     'then echo removed > /work/result; else echo refused > /work/result; fi']
            code = self.in_container(lines, work, self.client_env(storage, secret, snapshot))
            result = (work / "result").read_text().strip() if (work / "result").is_file() else ""
            error = (work / "forget.err").read_text().strip() if (work / "forget.err").is_file() else ""
        finally:
            shutil.rmtree(work, ignore_errors=True)
        if code != 0 or not result:
            raise Failure(f"the forget check did not run (container exit {code})")
        return result, error, bool(self.PBS_REFUSAL.search(error))

    def forget_check(self, cluster):
        """The cluster's token asks PBS to forget the restore test's newest snapshot, then a snapshot that cannot exist
        in each other namespace the declaration writes to (the client's, and those of `storages` such as doku-lab/k3s):
        passes only on PBS's 403 for every one. Server, datastore, identity and namespace are the declaration's
        (storage_identity); a live storage that differs in any of them is refused before anything is asked, so the
        token goes only to the declared server and every declared namespace is the one tested. Only the server's
        certificate fingerprint is read from the live storage."""
        document = cluster.document
        client, test = document["_client"], document["restore_test_storage"]
        secret = self.environ.get(client["store_as"])
        if not secret:
            raise Failure(f"{client['store_as']} is not set (store path /pbs)")
        live = {s["storage"]: s for s in cluster.get("/storage")}
        wanted = PROXMOX.all_storages(document)
        missing = [entry["id"] for entry in wanted if entry["id"] not in live]
        if missing:
            raise Failure(f"storage {', '.join(missing)} is not on the cluster: make pbs-proxmox-apply first")
        declared = {}
        for entry in wanted:
            identity = PROXMOX.storage_identity(document, entry)
            elsewhere = PROXMOX.points_elsewhere(identity, live[entry["id"]])
            if elsewhere:
                raise Failure(f"{PROXMOX.elsewhere_message(entry['id'], elsewhere)}: not the declared storage; nothing "
                              "was asked (make pbs-proxmox-plan says what differs)")
            fingerprint = live[entry["id"]].get("fingerprint")
            if not fingerprint:
                raise Failure(f"storage {entry['id']} has no fingerprint on the cluster: nothing was asked "
                              "(make pbs-proxmox-plan, then make pbs-proxmox-apply writes it)")
            declared[entry["id"]] = dict(identity, fingerprint=fingerprint)
        storage = declared[test["id"]]
        snapshot = self.newest_test_snapshot(cluster)
        result, error, permission = self.forget(storage, secret, snapshot)
        if result == "removed":
            raise Failure(f"PBS REMOVED {snapshot} for {storage['username']}: the client has prune or removal rights; "
                          "fix its ACL (role pbs) before any job")
        if not permission:
            raise Failure(f"forget was refused, but not for permissions ({error[:200]!r}): not verified")
        print(f"forget {snapshot} as {storage['username']}: refused by PBS ({error.splitlines()[-1][:160] if error else '403'}); "
              "the client cannot remove backups")
        for entry in wanted:
            if entry["id"] == test["id"]:
                continue
            probe = declared[entry["id"]]
            result, error, permission = self.forget(probe, secret, self.PROBE_SNAPSHOT)
            if result == "removed":
                raise Failure(f"PBS ACCEPTED the forget of {self.PROBE_SNAPSHOT} in namespace {probe['namespace']!r} (storage "
                              f"{entry['id']}) for {probe['username']}: the client holds Modify or Prune there and could remove "
                              "every backup of it; fix its ACL (role pbs) before any job")
            if not permission:
                raise Failure(f"namespace {probe.get('namespace')!r} (storage {entry['id']}): PBS did not refuse the forget for "
                              f"permissions ({error[:200]!r}): the client may hold Modify or Prune there; fix its ACL (role pbs)")
            print(f"forget in namespace {probe.get('namespace')} ({entry['id']}) as {probe['username']}: refused by PBS "
                  "(403) before the snapshot was looked up")
        return 0

    def recover(self, storage, snapshot, master_key, client):
        """The client's key recovered from a backup's rsa-encrypted.key with the master private key: its JSON text."""
        self.refuse_original(master_key)
        if not Path(master_key).is_file():
            raise Failure(f"no master private key at {master_key} (from the recovery bundle's companion file or the paper copy)")
        secret = self.environ.get(client["store_as"])
        if not secret:
            raise Failure(f"{client['store_as']} is not set (store path /pbs): the backup cannot be read without it")
        work = self.workdir()
        try:
            shutil.copyfile(master_key, work / "master-private.pem")
            env = self.client_env(storage, secret, snapshot)
            lines = ['proxmox-backup-client restore "$PBS_SNAPSHOT" rsa-encrypted.key /work/rsa-encrypted.key --ns "$PBS_NS"',
                     "proxmox-backup-client key import-with-master-key /work/recovered.json --master-keyfile /work/master-private.pem "
                     "--encrypted-keyfile /work/rsa-encrypted.key --kdf none"]
            code = self.in_container(lines, work, env)
            if code != 0 or not (work / "recovered.json").is_file():
                raise Failure(f"the key could not be recovered from {snapshot} with the master key (exit {code})")
            return (work / "recovered.json").read_text()
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def write_record(self, fingerprint, **updates):
        """Updates the entry of one key (by fingerprint); the entries of other keys are kept as they are."""
        try:
            record = json.loads(self.record_path.read_text())
        except (OSError, ValueError):
            record = {}
        if not isinstance(record, dict) or not isinstance(record.get("keys"), dict):
            record = {"keys": {}}
        entry = record["keys"].setdefault(fingerprint, {})
        for key, value in updates.items():
            if key in ("copies", "master_key_checks"):
                entry.setdefault(key, {}).update(value)
            else:
                entry[key] = value
        PROXMOX.write_json(self.record_path, record)
        return entry

    def check(self, cluster, copy, master_key, master_source, from_storage=None):
        """Recover the key from the newest backup of the restore test's storage (or of `from_storage`, the client's
        storage once a job has run) with the master key; compare with the storages and the copy."""
        if copy not in COPY_STORES or master_source not in MASTER_SOURCES:
            raise Failure(f"--copy must be one of {', '.join(COPY_STORES)} and --master-source one of {', '.join(MASTER_SOURCES)}")
        store = active_store(self.store_file, self.environ)
        if store != COPY_STORES[copy]:
            source = "SECRET_STORE in the environment" if (self.environ.get("SECRET_STORE") or "").strip() else str(self.store_file)
            raise Failure(f"the active store is {store or 'not set'!r} ({source}), not {COPY_STORES[copy]!r}: the "
                          f"{copy} copy is checked only while its store is selected (guide step 11)")
        self.refuse_original(master_key)
        document = cluster.document
        client, test = document["_client"], document["restore_test_storage"]
        key_name = client["encryption_key_as"]
        copy_text = self.environ.get(key_name)
        if not copy_text:
            raise Failure(f"{key_name} is not in the environment: run under the {copy} copy (guide, 'Key custody')")
        copy_fp, copy_data = PROXMOX.key_material(copy_text, f"{key_name} ({copy})")
        storages = {s["storage"]: s for s in cluster.get("/storage")}
        storage = storages.get(test["id"])
        if not storage or not storage.get("encryption-key"):
            raise Failure(f"storage {test['id']} is not on the cluster or not encrypted: make pbs-proxmox-apply first")
        # Every storage of the declaration (the client's, the restore test's, those of `storages` such as pbs-k3s)
        # must hold the recovered key; a missing or unencrypted one shows as null and fails the comparison.
        choices = [entry["id"] for entry in PROXMOX.all_storages(document)]
        storage_fps = {sid: str((storages.get(sid) or {}).get("encryption-key") or "").lower() or None for sid in choices}
        source = from_storage or test["id"]
        if source not in choices:
            raise Failure(f"--from-storage is one of {', '.join(choices)}, not {source}")
        snapshot = self.newest_test_snapshot(cluster, source)
        recovered, recovered_data = PROXMOX.key_material(self.recover(storages.get(source) or storage, snapshot, master_key, client),
                                                         "the recovered key")
        data_match = recovered_data == copy_data
        result = {"storage": source, "snapshot": snapshot, "recovered": recovered, **storage_fps, copy: copy_fp,
                  "key_data_equal": data_match, "master_key": master_source}
        print(json.dumps(result, indent=2))
        if not (recovered == copy_fp and all(fp == recovered for fp in storage_fps.values())):
            raise Failure("the fingerprints differ: the key copies are not verified; no job may be created")
        if not data_match:
            raise Failure(f"the {copy} copy carries the right fingerprint but not the same key data: it is damaged; "
                          "the key copies are not verified; no job may be created")
        self.write_record(recovered, copies={copy: {"at": self.now(), "snapshot": snapshot, "storage": source, "data_match": True}},
                          master_key_checks={master_source: {"at": self.now(), "snapshot": snapshot, "storage": source}})
        print(f"{copy} copy of the encryption key verified with the {master_source} master key; recorded in {self.record_path}")
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("--client")
    check = sub.add_parser("check")
    check.add_argument("--copy", choices=tuple(COPY_STORES), required=True)
    check.add_argument("--master-key", required=True, type=Path)
    check.add_argument("--master-source", choices=MASTER_SOURCES, required=True,
                       help="where the master key given comes from: the bundle's companion file, or rebuilt from the paper copy")
    check.add_argument("--from-storage", help="the storage whose newest backup is read: pbs-restore-test (default) or, "
                                              "once a job has run, pbs")
    sub.add_parser("sweep", help="remove working directories left by killed runs")
    forget = sub.add_parser("forget-check", help="the cluster's token may not remove a backup (expects PBS's 403)")
    for command in (check, forget):
        command.add_argument("--file", type=Path, default=PROXMOX.JOBS)
    args = parser.parse_args(argv)
    os.umask(0o077)
    for number in (signal.SIGTERM, signal.SIGHUP):  # unwind, so the working directory is removed
        signal.signal(number, lambda signum, frame: sys.exit(128 + signum))
    for path in sweep():
        print(f"removed {path}, left by a killed run", file=sys.stderr)
    if args.command == "sweep":
        return 0
    try:
        keys = Keys()
        if args.command == "create":
            return keys.create(args.client)
        document = PROXMOX.load(args.file)
        host = os.environ.get("PBS_PROXMOX_HOST", document["_client"]["hosts"][0])
        if host not in document["_client"]["hosts"]:
            raise Failure(f"{host} is not one of the hosts of client {document['_client']['name']}; refused")
        cluster = PROXMOX.Cluster(host, document)
        if args.command == "forget-check":
            return keys.forget_check(cluster)
        return keys.check(cluster, args.copy, args.master_key, args.master_source, args.from_storage)
    except Failure as error:
        print(f"pbs-keys: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
