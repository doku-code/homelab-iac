#!/usr/bin/env python3
"""Restore test of Proxmox Backup Server (TASK-066): back up a disposable VM, verify the snapshot on the server, restore
it to a new VM on pve-lab with its network cut, boot it, read back a marker, remove the copy. Prints one JSON result.

  make pbs-restore-test PBS_RESTORE_TEST_APPROVED=yes PBS_RESTORE_SOURCE=<901..904>

The source is a disposable VM of TASK-058 (make disposable-vm-up), never another guest: the test writes a marker file
into it through its guest agent. The copy gets VMID 999 and the name pbs-restore-test; the test refuses to start when
999 exists and only ever stops or destroys a VM with that VMID and that name. Its network card is disconnected
(link_down=1): the copy has the source's address. Backups go to the storage pbs-restore-test, namespace
restore-test (only the last one is kept by the server's prune job).

Checks, in order: backup task ok; the snapshot verified by the server (its verify API on the namespace,
then the snapshot's verification state "ok" as the cluster lists it); restore ok; the copy boots and its agent answers;
the marker read inside the copy equals the one written before the backup. Exit 0 all passed, 2 refused by a guard,
4 a check failed, 1 a tool failed. Runs as root over SSH on pve-lab and on the server, like the other live targets.

Unencrypted storage (declared, #1040): the copy is restored from the storage itself; no master key is needed.

Key-recovery drill (the storage is encrypted, ADR-024): the restore does not use the cluster's key. The backup's
rsa-encrypted.key is fetched and decrypted with the master private key given (PBS_MASTER_KEY_FILE: a recovery copy,
decrypted from the recovery bundle's companion file or rebuilt from the paper copy, PBS_MASTER_SOURCE companion|paper;
never the original in .local/pbs/keys, which is refused; scripts/pbs-keys.py asks for its passphrase); the recovered
key's fingerprint must equal the storage's; a temporary storage pbs-key-drill (pve-lab only, same server, datastore,
identity and namespace, the recovered key, no master key) is added (the key and the token secret as files and standard
input, never arguments: scripts/pbs-proxmox.py pvesm_command), the copy restored from it, and the temporary storage
removed (only that name, only when this run added it; Proxmox VE removes its key file with it). A passed drill is
recorded under the key's fingerprint in .local/pbs/key-copies-verified.json (restore_drill), which the jobs wait for.

Clients: the test is the cluster client's (doku-lab: pve-lab, the disposable VMs, the storage pbs-restore-test). A
standalone Proxmox VE client has no restore test or key drill yet, so its encrypted jobs stay held (guide, Clients).
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PBS_HOST = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())["address"]
NODE, NODE_ADDRESS = "pve-lab", "192.168.0.16"
SOURCES = range(901, 905)
TARGET, TARGET_NAME = 999, "pbs-restore-test"
MARKER = "/var/lib/pbs-restore-test"
DRILL = "pbs-key-drill"


def module(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


class Stop(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def ssh(host, command, stdin=None):
    # The server's root key comes from the secret store (path /pbs) as a file the Make target writes and removes.
    identity = os.environ.get("PBS_SSH_IDENTITY") if host == PBS_HOST else None
    remote = command if isinstance(command, str) else shlex.join(command)
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", *(["-i", identity, "-o", "IdentitiesOnly=yes"] if identity else []), f"root@{host}", remote],
                            input=stdin, capture_output=True, text=True)
    if result.returncode != 0:
        raise Stop(1, f"{host}: {remote[:40]}…: {result.stderr.strip()[:300]}")
    return result.stdout


class RestoreTest:
    def __init__(self, runner=ssh, sleep=time.sleep, nonce=None, disk_storage="local-lvm", keys=None, master_key=None,
                 environ=os.environ, master_source=None, jobs=None):
        proxmox = module("pbs_proxmox", "scripts/pbs-proxmox.py")
        self.pvesm_command = proxmox.pvesm_command
        settings = proxmox.load(jobs) if jobs else proxmox.load()  # its mode declared there (#1040)
        self.key_fingerprint, self.client = proxmox.key_fingerprint, settings["_client"]
        self.storage = settings["restore_test_storage"]["id"]
        self.namespace = settings["restore_test_storage"]["namespace"]
        self.datastore = settings["storage"]["datastore"]
        self.server = settings["storage"]["server"]
        self.encrypted = settings["storage"]["encrypted"]  # a bool: pbs-proxmox.py load() refuses anything else
        self.run, self.sleep, self.environ = runner, sleep, environ
        self.keys = keys if keys is not None or not self.encrypted else module("pbs_keys", "scripts/pbs-keys.py").Keys()
        self.master_key, self.master_source = master_key, master_source
        self.nonce = nonce or os.urandom(16).hex()  # not the module secrets: scripts/secrets.py would shadow it
        self.checks, self.created, self.disk_storage, self.source_name = {}, False, disk_storage, None
        self.drill_created, self.recovered_fp = False, None

    def pve(self, *command):
        return self.run(NODE_ADDRESS, list(command))

    def pve_json(self, *command):
        return json.loads(self.pve(*command, "--output-format", "json") or "null")

    def guests(self):
        return {g["vmid"]: g for g in self.pve_json("pvesh", "get", f"/nodes/{NODE}/qemu")}

    def wait_agent(self, vmid, minutes=5):
        for _ in range(minutes * 6):
            try:
                self.pve("qm", "agent", str(vmid), "ping")
                return True
            except Stop:
                self.sleep(10)
        return False

    def guest_exec(self, vmid, script):
        # qm guest exec prints JSON itself; everything after "--" is the guest's command.
        answer = json.loads(self.pve("qm", "guest", "exec", str(vmid), "--timeout", "60", "--", "sh", "-c", script) or "{}")
        if answer.get("exitcode", 1) != 0:
            raise Stop(4, f"guest command failed in VM {vmid}")
        return answer.get("out-data", "")

    def preflight(self, source):
        if source not in SOURCES:
            raise Stop(2, f"the source must be a disposable VM (VMID 901-904), not {source}")
        guests = self.guests()
        if source not in guests or guests[source].get("status") != "running":
            raise Stop(2, f"VM {source} is not running on {NODE} (make disposable-vm-up first)")
        self.source_name = guests[source].get("name")
        if TARGET in guests:
            raise Stop(2, f"VMID {TARGET} exists on {NODE}; remove the previous test's copy first")
        if not self.wait_agent(source, minutes=1):
            raise Stop(2, f"the guest agent of VM {source} does not answer")
        if self.encrypted:
            if not self.master_key:
                raise Stop(2, "the storage is encrypted: give the master private key's recovery copy (PBS_MASTER_KEY_FILE)")
            if self.master_source not in ("companion", "paper"):
                raise Stop(2, f"PBS_MASTER_SOURCE must be companion or paper (set by make pbs-restore-test), not {self.master_source!r}")
            try:
                self.keys.refuse_original(self.master_key)
            except Exception as error:  # the key tools' Failure
                raise Stop(2, str(error)) from None
            if not self.environ.get(self.client["store_as"]):
                raise Stop(2, f"{self.client['store_as']} is not set (store path /pbs): the drill's storage needs it")
            if DRILL in {s["storage"] for s in self.pve_json("pvesh", "get", "/storage")}:
                raise Stop(2, f"a storage {DRILL} exists: remove the previous drill's storage first")
        # The storage's mode on the cluster is the declared one (#1040): a key where none is declared, or none where one
        # is, means the cluster differs from backup-jobs.yaml (make pbs-proxmox-plan says how)
        live = {s["storage"]: s for s in self.pve_json("pvesh", "get", "/storage")}.get(self.storage)
        if live is None:
            raise Stop(2, f"storage {self.storage} is not registered on the cluster (make pbs-proxmox-apply)")
        keyed = bool(live.get("encryption-key")) or bool(live.get("master-pubkey"))
        if keyed != self.encrypted or (self.encrypted and not live.get("encryption-key")):
            raise Stop(2, f"storage {self.storage} is {'encrypted' if keyed else 'not encrypted'} on the cluster and "
                          f"backup-jobs.yaml declares it {'encrypted' if self.encrypted else 'unencrypted'}: refused "
                          "(make pbs-proxmox-plan)")

    def backup(self, source):
        self.guest_exec(source, f"echo {self.nonce} > {MARKER} && sync")
        self.pve("vzdump", str(source), "--storage", self.storage, "--mode", "snapshot",
                 "--notes-template", "restore test {{guestname}}")
        self.checks["backup"] = "ok"
        snapshots = [s for s in self.pve_json("pvesh", "get", f"/nodes/{NODE}/storage/{self.storage}/content",
                                              "--vmid", str(source)) if s.get("content") == "backup"]
        if not snapshots:
            raise Stop(4, "the backup is not listed on the storage")
        return max(snapshots, key=lambda s: s.get("ctime", 0))["volid"]

    def verify(self, source, volid):
        # the API call itself: `proxmox-backup-manager verify` takes no namespace (4.2.16); it waits for the task and
        # prints its log, and the state is read back from the snapshot below
        self.run(self.server, ["proxmox-backup-debug", "api", "create", f"/admin/datastore/{self.datastore}/verify",
                               "--ns", self.namespace, "--ignore-verified", "true"])
        listed = [s for s in self.pve_json("pvesh", "get", f"/nodes/{NODE}/storage/{self.storage}/content",
                                           "--vmid", str(source)) if s.get("volid") == volid]
        state = (listed[0].get("verification") or {}).get("state") if listed else None
        self.checks["verify"] = state or "missing"
        if state != "ok":
            raise Stop(4, f"the snapshot {volid} is not verified ok ({state})")

    def drill(self, volid):
        """The key recovered from the backup with the master key, and a temporary storage that holds only that key."""
        storage = {s["storage"]: s for s in self.pve_json("pvesh", "get", "/storage")}[self.storage]
        snapshot = volid.split(":", 1)[1].removeprefix("backup/")
        try:
            key = self.keys.recover(storage, snapshot, self.master_key, self.client)
            self.recovered_fp = self.key_fingerprint(key, "the recovered key")
        except Exception as error:  # the key tools' Failure: a check that failed, not a tool of this script
            self.checks["key_recovered"] = "failed"
            raise Stop(4, f"the key could not be recovered with the master key: {error}") from None
        if self.recovered_fp != str(storage.get("encryption-key", "")).lower():
            self.checks["key_recovered"] = "differs"
            raise Stop(4, f"the recovered key {self.recovered_fp} is not the storage's ({storage.get('encryption-key')})")
        self.checks["key_recovered"] = "ok"
        options = {"server": storage["server"], "datastore": storage["datastore"], "username": storage["username"],
                   "namespace": storage["namespace"], "fingerprint": storage["fingerprint"], "content": "backup",
                   "nodes": NODE, "prune-backups": "keep-all=1"}
        command, stdin = self.pvesm_command(["pvesm", "add", "pbs", DRILL], options,
                                            {"password": self.environ[self.client["store_as"]], "encryption-key": key},
                                            ("password", "encryption-key"))
        self.drill_created = True
        self.run(NODE_ADDRESS, command, stdin=stdin)
        return f"{DRILL}:{volid.split(':', 1)[1]}"

    def restore(self, volid):
        try:
            self.pve("qmrestore", volid, str(TARGET), "--unique", "1", "--storage", self.disk_storage)
        except Stop:
            # #824: the VM is this run's only once qmrestore succeeded; a VM at the target after a failed qmrestore
            # (another run's, say) is reported and never destroyed
            try:
                present = TARGET in self.guests()
            except Stop:
                present = None
            if present is not False:
                self.checks["cleanup"] = (f"left: VM {TARGET} {'exists' if present else 'may exist'} after a failed "
                                          "qmrestore; not destroyed (not known to be this run's)")
            raise
        self.created = True
        config = self.pve_json("pvesh", "get", f"/nodes/{NODE}/qemu/{TARGET}/config")
        self.pve("qm", "set", str(TARGET), "--name", TARGET_NAME, "--tags", "restore-test",
                 "--net0", config["net0"] + ",link_down=1", "--onboot", "0")
        self.checks["restore"] = "ok"

    def boot(self):
        self.pve("qm", "start", str(TARGET))
        if not self.wait_agent(TARGET):
            raise Stop(4, "the restored VM's agent did not answer within 5 minutes")
        self.checks["boot"] = "ok"
        found = self.guest_exec(TARGET, f"cat {MARKER}").strip()
        self.checks["marker"] = "ok" if found == self.nonce else "differs"
        if found != self.nonce:
            raise Stop(4, "the marker read in the restored VM differs from the one written before the backup")

    def cleanup(self):
        if not self.created:
            return
        guest = self.guests().get(TARGET)
        if guest is None:
            return
        # Ours: absent at the preflight, created by this run, named as the copy or still as its source.
        if guest.get("name") not in (TARGET_NAME, self.source_name):
            self.checks["cleanup"] = f"left: VM {TARGET} is named {guest.get('name')}"
            return
        if guest.get("status") == "running":
            self.pve("qm", "stop", str(TARGET))
        self.pve("qm", "destroy", str(TARGET), "--purge", "1")
        self.checks["cleanup"] = "removed"

    def remove_drill(self):
        if self.drill_created:
            self.pve("pvesm", "remove", DRILL)
            self.checks["drill_storage"] = "removed"

    def test(self, source):
        self.source = source
        try:
            self.preflight(source)
            volid = self.backup(source)
            self.verify(source, volid)
            self.restore(self.drill(volid) if self.encrypted else volid)
            self.boot()
            code, message = 0, "restore test passed" + (" with the key recovered by the master key" if self.encrypted else "")
            if self.encrypted:
                snapshot = volid.split(":", 1)[1]
                self.keys.write_record(self.recovered_fp, restore_drill={"source": source, "snapshot": snapshot,
                                                                         "master_key": self.master_source},
                                       master_key_checks={self.master_source: {"snapshot": snapshot, "by": "restore drill"}})
        except Stop as stop:
            code, message = stop.code, str(stop)
        except Exception as error:  # noqa: BLE001 - #824: a result object, never a traceback (its type, not its text)
            code, message = 1, f"unexpected {type(error).__name__} in the restore test"
        finally:
            try:
                self.cleanup()
            except Stop as stop:
                self.checks["cleanup"] = f"failed: {stop}"
            except Exception as error:  # noqa: BLE001
                self.checks["cleanup"] = f"failed: unexpected {type(error).__name__}"
            try:
                self.remove_drill()
            except Stop as stop:
                self.checks["drill_storage"] = f"left: {stop}"
            except Exception as error:  # noqa: BLE001
                self.checks["drill_storage"] = f"left: unexpected {type(error).__name__}"
        return {"source": source, "target": TARGET, "storage": self.storage, "encrypted": self.encrypted,
                "checks": self.checks, "result": message, "exit_code": code}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=int, required=True, help="VMID of a running disposable VM (901-904)")
    parser.add_argument("--storage", default="local-lvm", help="where the copy's disks go on pve-lab (the disposable VMs' own)")
    parser.add_argument("--master-key", default=os.environ.get("PBS_MASTER_KEY_FILE") or None,
                        help="the master private key's recovery copy (encrypted storage)")
    parser.add_argument("--master-source", default=os.environ.get("PBS_MASTER_SOURCE") or None,
                        choices=("companion", "paper"), help="where the master key's recovery copy comes from")
    args = parser.parse_args(argv)
    result = RestoreTest(disk_storage=args.storage, master_key=args.master_key,
                         master_source=args.master_source).test(args.source)
    print(json.dumps(result, indent=2))
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
