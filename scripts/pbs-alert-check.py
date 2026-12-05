#!/usr/bin/env python3
"""Induced failures for the backup alert path (TASK-066, guide step 12): a failed backup and a datastore alert.

  make pbs-alert-check PBS_ALERT_CHECK_APPROVED=yes PBS_RESTORE_SOURCE=<901..904>

1. A failed backup on pve-lab: the source must be a disposable VM of TASK-058 (VMID 901-904, named lab-disp-0N, tagged
   disposable) with no lock. It is locked (`qm set --lock backup`), backed up to pbs-restore-test (vzdump fails on the
   lock and writes "ERROR: Backup of VM <id> failed" to pve-lab's journal: ProxmoxBackupFailed from Loki's ruler), then
   unlocked; the unlock is checked (its exit status, then the configuration shows no lock). If the unlock fails, the
   command to run by hand is printed and the exit status is 3. A VM that already has a lock is refused: `qm set --lock`
   would overwrite it.
2. A test alert named like the datastore one (PBSDatastoreAbove80, label induced=pbs-alert-check), posted from this
   workstation to Alertmanager, proves the route to Discord.
Root on pve-lab over the existing SSH access: pvesh get (the VM's configuration), qm set --lock backup, vzdump, qm unlock.
Exit 0 both induced, 2 refused, 1 a step failed, 3 the VM is left locked.
"""
import argparse
import json
import shlex
import subprocess
import sys
import urllib.request

NODE, NODE_ADDRESS = "pve-lab", "192.168.0.16"
SOURCES = range(901, 905)
STORAGE = "pbs-restore-test"
ALERT = [{"labels": {"alertname": "PBSDatastoreAbove80", "severity": "warning", "datastore": "main", "induced": "pbs-alert-check"},
          "annotations": {"summary": "Induced by make pbs-alert-check: the datastore alert route works (not a real fill level)"}}]


def ssh(command):
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", f"root@{NODE_ADDRESS}", shlex.join(command)], capture_output=True, text=True)
    return result.returncode, result.stdout


def post(url, body):
    request = urllib.request.Request(url.rstrip("/") + "/api/v2/alerts", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status


class AlertCheck:
    def __init__(self, vmid, alertmanager, runner=ssh, poster=post, out=print):
        self.vmid, self.alertmanager, self.run, self.post, self.out = vmid, alertmanager, runner, poster, out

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
        code, _ = self.run(["qm", "unlock", str(self.vmid)])
        try:
            locked = self.config().get("lock") if code == 0 else "unknown"
        except SystemExit:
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
        config = self.config()
        name, tags = config.get("name"), str(config.get("tags", "")).replace(",", ";").split(";")
        if name != f"lab-disp-0{self.vmid - 900}" or "disposable" not in tags:
            return self.fail(2, f"VM {self.vmid} is {name!r} with tags {config.get('tags')!r}, not the disposable slot "
                                f"lab-disp-0{self.vmid - 900} tagged disposable; refused")
        if config.get("lock"):
            return self.fail(2, f"VM {self.vmid} already has the lock {config['lock']!r}: qm set --lock would overwrite it; refused")
        code, _ = self.run(["qm", "set", str(self.vmid), "--lock", "backup"])
        if code != 0:
            return self.fail(1, f"qm set --lock backup failed on VM {self.vmid} (exit {code})")
        try:
            code, _ = self.run(["vzdump", str(self.vmid), "--storage", STORAGE, "--mode", "snapshot"])
        finally:
            unlocked = self.unlock()
        if not unlocked:
            return 3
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
    args = parser.parse_args(argv)
    check = AlertCheck(args.source, args.alertmanager)
    code = check.failed_backup()
    return code if code else check.datastore_alert()


if __name__ == "__main__":
    sys.exit(main())
