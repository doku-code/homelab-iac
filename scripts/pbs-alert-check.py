#!/usr/bin/env python3
"""Induced failures for the backup alert path (TASK-066, guide step 12): a failed backup and a datastore alert.

  make pbs-alert-check PBS_ALERT_CHECK_APPROVED=yes PBS_RESTORE_SOURCE=<901..904>

The slot must be unleased in NetBox, or leased by this workstation (the lease id in NetBox equals the one in
.local/disposable/<slot>/lease.json): the Make target passes `disposable-vm.py list` (--leases). Another run's VM,
or an expired or inconsistent lease, is refused.

1. A failed backup on pve-lab: the source must be a disposable VM of TASK-058 (VMID 901-904, named lab-disp-0N, tagged
   disposable) with no lock. It is locked (`qm set --lock backup`), backed up to pbs-restore-test (vzdump fails on the
   lock and writes "ERROR: Backup of VM <id> failed" to pve-lab's journal: ProxmoxBackupFailed from Loki's ruler), then
   unlocked; the unlock is checked (its exit status, then the configuration shows no lock). If the unlock fails, the
   command to run by hand is printed and the exit status is 3. A VM that already has a lock is refused: `qm set --lock`
   would overwrite it.
2. A test alert named like the datastore one (PBSDatastoreAbove80, label induced=pbs-alert-check), posted to
   Alertmanager on its own VM over SSH, proves the route to Discord.
Root on pve-lab over the existing SSH access: pvesh get (the VM's configuration), qm set --lock backup, vzdump, qm unlock.
Exit 0 both induced, 2 refused, 1 a step failed, 3 the VM is left locked. SIGTERM, SIGHUP and SIGINT during the
backup still unlock (and check) the VM before exiting (130); from the unlock on, they are ignored.
"""
import argparse
import json
import shlex
import signal
import subprocess
import sys

NODE, NODE_ADDRESS = "pve-lab", "192.168.0.16"
SOURCES = range(901, 905)
STORAGE = "pbs-restore-test"
ALERT = [{"labels": {"alertname": "PBSDatastoreAbove80", "severity": "warning", "datastore": "main", "induced": "pbs-alert-check"},
          "annotations": {"summary": "Induced by make pbs-alert-check: the datastore alert route works (not a real fill level)"}}]


class Interrupted(Exception):
    pass


SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)


def interrupted(signum, frame):
    raise Interrupted(signal.Signals(signum).name)


def lease_refusal(vmid, listing):
    """Why the slot may not be used, or None: unleased, or leased by this workstation (same lease id locally)."""
    name = f"lab-disp-0{vmid - 900}"
    if not isinstance(listing, dict) or not isinstance(listing.get("leases"), list):
        return "no lease list (disposable-vm.py list)"
    netbox = [lease for lease in listing["leases"] if isinstance(lease, dict) and lease.get("name") == name]
    state = netbox[0].get("state", "leased") if netbox else "free"
    if state == "free":
        return None
    if state != "leased":
        return f"the slot's lease is {state}"
    local = [lease for lease in listing.get("local") or [] if isinstance(lease, dict) and lease.get("name") == name]
    if not local or str(local[0].get("lease_id")) != str(netbox[0].get("lease_id")):
        return f"{name} is leased by {netbox[0].get('owner')!r} (lease {netbox[0].get('lease_id')}), not by this workstation"
    return None


def ssh(command):
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", f"root@{NODE_ADDRESS}", shlex.join(command)], capture_output=True, text=True)
    return result.returncode, result.stdout


def post(url, body):
    """Post on the observability VM itself: from the network Alertmanager only answers reads (#503)."""
    command = ("curl -fsS -m 20 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' --data-binary @- "
               "http://127.0.0.1:19093/api/v2/alerts")
    try:
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", url, command], input=json.dumps(body), capture_output=True, text=True, timeout=40)
    except subprocess.TimeoutExpired as error:
        raise OSError(f"ssh {url}: no answer in 40 s") from error
    if result.returncode != 0:
        raise OSError(f"ssh {url}: exit {result.returncode}: {result.stderr.strip()[:200]}")
    return int(result.stdout)


class AlertCheck:
    def __init__(self, vmid, alertmanager, runner=ssh, poster=post, out=print, leases=None):
        self.vmid, self.alertmanager, self.run, self.post, self.out, self.leases = vmid, alertmanager, runner, poster, out, leases

    def config(self):
        code, text = self.run(["pvesh", "get", f"/nodes/{NODE}/qemu/{self.vmid}/config", "--output-format", "json"])
        if code != 0:
            raise SystemExit(self.fail(2, f"VM {self.vmid} is not on {NODE} (make disposable-vm-up first)"))
        return json.loads(text or "{}")

    def fail(self, code, message):
        print(f"pbs-alert-check: {message}", file=sys.stderr)
        return code

    def unlock(self):
        manual = f"ssh root@{NODE_ADDRESS} qm unlock {self.vmid}"
        try:
            code, _ = self.run(["qm", "unlock", str(self.vmid)])
        except (OSError, ValueError, Interrupted) as error:
            code = f"{type(error).__name__}"
        try:
            locked = self.config().get("lock") if code == 0 else "unknown"
        except (SystemExit, OSError, ValueError, Interrupted):
            locked = "unknown"
        if code != 0 or locked:
            print(f"pbs-alert-check: VM {self.vmid} IS STILL LOCKED ({'unlock exit ' + str(code) if code else 'lock ' + str(locked)}): "
                  f"unlock it by hand: {manual}", file=sys.stderr)
            return False
        self.out(f"VM {self.vmid} unlocked")
        return True

    def failed_backup(self):
        if self.vmid not in SOURCES:
            return self.fail(2, f"the source must be a disposable VM (VMID 901-904), not {self.vmid}")
        refusal = lease_refusal(self.vmid, self.leases)
        if refusal:
            return self.fail(2, f"VM {self.vmid}: {refusal}; refused")
        config = self.config()
        name, tags = config.get("name"), str(config.get("tags", "")).replace(",", ";").split(";")
        if name != f"lab-disp-0{self.vmid - 900}" or "disposable" not in tags:
            return self.fail(2, f"VM {self.vmid} is {name!r} with tags {config.get('tags')!r}, not the disposable slot "
                                f"lab-disp-0{self.vmid - 900} tagged disposable; refused")
        if config.get("lock"):
            return self.fail(2, f"VM {self.vmid} already has the lock {config['lock']!r}: qm set --lock would overwrite it; refused")
        code, error, stop = None, None, None
        try:
            # From here on the VM may be locked: whatever happens, the unlock runs and is checked.
            code, _ = self.run(["qm", "set", str(self.vmid), "--lock", "backup"])
            if code != 0:
                error = f"qm set --lock backup failed on VM {self.vmid} (exit {code})"
            else:
                code, _ = self.run(["vzdump", str(self.vmid), "--storage", STORAGE, "--mode", "snapshot"])
        except Interrupted as signal_name:
            stop = str(signal_name)
        except (OSError, ValueError) as failure:
            error = f"{type(failure).__name__}: {failure}"
        finally:
            # A second signal from here on would escape outside unlock()'s own handlers as a traceback, with the VM
            # perhaps still locked: from now on they are ignored (the run ends after the alert post).
            for number in SIGNALS:
                signal.signal(number, signal.SIG_IGN)
            unlocked = self.unlock()
        if not unlocked:
            return 3
        if stop:
            return self.fail(130, f"interrupted ({stop}); VM {self.vmid} unlocked, nothing induced")
        if error:
            return self.fail(1, error)
        if code == 0:
            return self.fail(1, "the backup did not fail: nothing induced")
        self.out(f"induced: a failed backup of VM {self.vmid}; expect ProxmoxBackupFailed (instance {NODE}) in Discord within about 2 minutes")
        return 0

    def datastore_alert(self):
        try:
            self.post(self.alertmanager, ALERT)
        except OSError as error:
            return self.fail(1, f"the test alert could not be posted to {self.alertmanager}: {error}")
        self.out("posted: a test PBSDatastoreAbove80 (label induced=pbs-alert-check); expect it in Discord, then it resolves after 5 minutes")
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=int, required=True)
    parser.add_argument("--alertmanager", required=True)
    parser.add_argument("--leases", required=True, help="the JSON of disposable-vm.py list")
    args = parser.parse_args(argv)
    for number in SIGNALS:
        signal.signal(number, interrupted)
    try:
        with open(args.leases) as listing:
            leases = json.load(listing)
    except (OSError, ValueError) as error:
        print(f"pbs-alert-check: the lease list could not be read: {error}", file=sys.stderr)
        return 2
    check = AlertCheck(args.source, args.alertmanager, leases=leases)
    code = check.failed_backup()
    return code if code else check.datastore_alert()


if __name__ == "__main__":
    sys.exit(main())
