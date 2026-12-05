#!/usr/bin/env python3
"""The doku-lab cluster's side of Proxmox Backup Server (TASK-066): services/pbs/backup-jobs.yaml.

  plan     compare the cluster with the file; exit 2 when something would change
  apply    register the storage, create or update the jobs and the failure notification (PBS_PROXMOX_APPROVED=yes;
           PBS_DOKU_LAB_TOKEN_SECRET in the environment, store path /pbs, whenever a storage is created or updated)

PBS_PROXMOX_SET_PASSWORD=yes writes the token secret to both storages even when nothing else differs: after
`make pbs-configure` replaced the token (its secret was lost), the cluster's copy is stale and no plan can see it.

Runs as root over SSH on pve-management (PBS_PROXMOX_HOST, default 192.168.0.10), the way `make proxmox-sso` does:
no Proxmox API token gets the rights this needs (decision in docs/guides/proxmox-backup-server-on-truenas-install-configure-register.md). The server's
fingerprint is read from the server itself over SSH (its host key pinned; `proxmox-backup-manager cert info`, or
openssl on /etc/proxmox-backup/proxy.pem when that has no JSON form) and must equal the certificate it presents on
port 8007; only then is it written to the storage. The token secret travels from this workstation on standard input,
never on its command lines; on pve-management it is an argument of pvesm (root-only host, no other way in). An
existing storage that names another server, datastore or user is refused, never repointed. Never removes a storage,
a job or a notification object; a job of the cluster that is not in the file is reported and left alone.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PBS_HOST = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())["address"]
JOBS = ROOT / "services/pbs/backup-jobs.yaml"
BODY = ROOT / "ansible/roles/pbs/files/alertmanager-body.json"
NODES = {"192.168.0.10", "192.168.0.11", "192.168.0.12", "192.168.0.14", "192.168.0.16"}
FINGERPRINT = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}\b")
# The storage's identity: what it points at. A difference there is another storage, not a drift to correct.
IDENTITY = ("server", "datastore", "username")


class Failure(Exception):
    pass


def ssh(host, command, stdin=None):
    """Runs one command as root on host; the command is a list, quoted for the remote shell."""
    # The server's root key comes from the secret store (path /pbs) as a file the Make target writes and removes.
    identity = os.environ.get("PBS_SSH_IDENTITY") if host == PBS_HOST else None
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", *(["-i", identity, "-o", "IdentitiesOnly=yes"] if identity else []), f"root@{host}",
                             command if isinstance(command, str) else shlex.join(command)],
                            input=stdin, capture_output=True, text=True)
    if result.returncode != 0:
        raise Failure(f"{host}: {(command if isinstance(command, str) else ' '.join(command[:3]))}…: {result.stderr.strip()[:300]}")
    return result.stdout


def tls_fingerprint(host, port=8007):
    pem = ssl.get_server_certificate((host, port))
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    return ":".join(digest[i:i + 2] for i in range(0, 64, 2))


def b64(text):
    return base64.b64encode(text.encode()).decode()


def load():
    document = yaml.safe_load(JOBS.read_text())
    vmids = [g["vmid"] for job in document["jobs"] for g in job["guests"]] + [g["vmid"] for g in document["excluded"]]
    if len(vmids) != len(set(vmids)):
        raise Failure("a guest is listed twice in services/pbs/backup-jobs.yaml")
    return document


def job_options(job, storage):
    return {"schedule": job["schedule"], "storage": storage, "mode": job["mode"], "comment": job["comment"],
            "vmid": ",".join(str(g["vmid"]) for g in job["guests"]), "enabled": 1,
            "notification-mode": "notification-system"}


def same(wanted, live):
    return {key: value for key, value in wanted.items() if str(live.get(key, "")).lower() != str(value).lower()}


class Cluster:
    def __init__(self, host, pbs_host, runner=ssh, fingerprint=tls_fingerprint, set_password=False):
        self.host, self.pbs_host, self.run, self.fingerprint = host, pbs_host, runner, fingerprint
        self.changes, self.lines, self.set_password = [], [], set_password

    def get(self, path):
        return json.loads(self.run(self.host, ["pvesh", "get", path, "--output-format", "json"]) or "[]")

    def certificate_fingerprint(self):
        """The server's own certificate fingerprint, read on the server: the CLI's JSON when it has one, else openssl."""
        try:
            info = json.loads(self.run(self.pbs_host, ["proxmox-backup-manager", "cert", "info", "--output-format", "json"]))
            found = FINGERPRINT.search(str(info.get("fingerprint", ""))) if isinstance(info, dict) else None
            if found:
                return found.group(0)
        except (Failure, ValueError):
            pass
        text = self.run(self.pbs_host, ["openssl", "x509", "-in", "/etc/proxmox-backup/proxy.pem", "-noout", "-fingerprint", "-sha256"])
        found = FINGERPRINT.search(text)  # "sha256 Fingerprint=AA:BB:…" (OpenSSL 3) or "SHA256 Fingerprint=…"
        if not found:
            raise Failure(f"no SHA-256 fingerprint in the answer of openssl on {self.pbs_host}")
        return found.group(0)

    def server_fingerprint(self):
        over_ssh = self.certificate_fingerprint().lower()
        presented = self.fingerprint(self.pbs_host).lower()
        if over_ssh != presented:
            raise Failure(f"the certificate on {self.pbs_host}:8007 ({presented}) is not the server's own ({over_ssh}); refused")
        return over_ssh

    def plan(self, document):
        storage, test = document["storage"], document["restore_test_storage"]
        storages = {s["storage"]: s for s in self.get("/storage")}
        fingerprint = self.server_fingerprint()
        base = {"server": storage["server"], "datastore": storage["datastore"], "username": storage["username"],
                "content": storage["content"], "prune-backups": storage["prune-backups"], "fingerprint": fingerprint}
        for sid, wanted in ((storage["id"], base),
                            (test["id"], dict(base, namespace=test["namespace"], nodes=test["nodes"]))):
            if sid not in storages:
                self.changes.append(("storage-create", sid, wanted))
                self.lines.append(f"storage {sid}: to create on {storage['server']} ({storage['datastore']})")
                continue
            if storages[sid].get("type") != "pbs":
                raise Failure(f"storage {sid} exists and is not a Proxmox Backup Server storage; refused")
            elsewhere = {key: storages[sid].get(key) for key in IDENTITY if storages[sid].get(key) != wanted[key]}
            if elsewhere:
                raise Failure(f"storage {sid} exists and points elsewhere ({', '.join(f'{k} {v!r}' for k, v in sorted(elsewhere.items()))}); "
                              "refused: rename or remove it on the cluster first")
            changed = same(wanted, storages[sid])
            if changed or self.set_password:
                # The password cannot be read back: every update writes it, so a rebuilt server's new token gets in.
                self.changes.append(("storage-update", sid, changed))
                what = [f"to update {', '.join(sorted(changed))}"] if changed else []
                self.lines.append(f"storage {sid}: " + ", ".join(what + ["token secret to write"]))
            else:
                self.lines.append(f"storage {sid}: no change")
        live_jobs = {j["id"]: j for j in self.get("/cluster/backup")}
        for job in document["jobs"]:
            wanted = job_options(job, storage["id"])
            if job["id"] not in live_jobs:
                self.changes.append(("job-create", job["id"], wanted))
                self.lines.append(f"job {job['id']}: to create ({job['schedule']}, {len(job['guests'])} guests)")
                continue
            changed = same(wanted, live_jobs[job["id"]])
            self.lines.append(f"job {job['id']}: " + (f"to update {', '.join(sorted(changed))}" if changed else "no change"))
            if changed:
                self.changes.append(("job-update", job["id"], changed))
        for jid in sorted(set(live_jobs) - {j["id"] for j in document["jobs"]}):
            self.lines.append(f"job {jid}: on the cluster without an entry here (left alone)")
        notes = document["notifications"]
        hooks = {e["name"] for e in self.get("/cluster/notifications/endpoints/webhook")}
        if notes["webhook"] not in hooks:
            self.changes.append(("webhook-create", notes["webhook"], {
                "url": notes["url"], "method": "post", "header": f"name=Content-Type,value={b64('application/json')}",
                "body": b64(BODY.read_text().strip()), "comment": "Alertmanager on infra-observability-01 (TASK-066)"}))
            self.lines.append(f"notification target {notes['webhook']}: to create")
        matchers = {m["name"] for m in self.get("/cluster/notifications/matchers")}
        if notes["matcher"] not in matchers:
            self.changes.append(("matcher-create", notes["matcher"], {
                "target": notes["webhook"], "match-severity": "error", "match-field": "exact:type=vzdump",
                "comment": "Failed backup jobs to Alertmanager (TASK-066)"}))
            self.lines.append(f"notification matcher {notes['matcher']}: to create")
        return self.changes

    def apply(self, secret):
        def flags(options):
            return [part for key, value in options.items() for part in (f"--{key}", str(value))]
        if any(kind.startswith("storage-") for kind, _, _ in self.changes) and not secret:
            raise Failure("PBS_DOKU_LAB_TOKEN_SECRET is not set (store path /pbs; make pbs-configure writes it): a storage "
                          "is created or updated only together with its token secret")
        for kind, name, options in self.changes:
            if kind in ("storage-create", "storage-update"):
                # The secret is read from standard input by the remote shell; it never is an argument on this side.
                verb = ["pvesm", "add", "pbs", name] if kind == "storage-create" else ["pvesm", "set", name]
                command = shlex.join([*verb, *flags(options)]) + ' --password "$secret"'
                self.run(self.host, f"set -eu; IFS= read -r secret; {command}", stdin=secret + "\n")
            elif kind == "job-create":
                self.run(self.host, ["pvesh", "create", "/cluster/backup", "--id", name, *flags(options)])
            elif kind == "job-update":
                self.run(self.host, ["pvesh", "set", f"/cluster/backup/{name}", *flags(options)])
            elif kind == "webhook-create":
                self.run(self.host, ["pvesh", "create", "/cluster/notifications/endpoints/webhook", "--name", name, *flags(options)])
            elif kind == "matcher-create":
                self.run(self.host, ["pvesh", "create", "/cluster/notifications/matchers", "--name", name, *flags(options)])
            print(f"{kind} {name}: done")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "apply"))
    args = parser.parse_args(argv)
    if args.command == "apply" and os.environ.get("PBS_PROXMOX_APPROVED") != "yes":
        print("pbs-proxmox: read the plan first, then approve with PBS_PROXMOX_APPROVED=yes", file=sys.stderr)
        return 1
    host = os.environ.get("PBS_PROXMOX_HOST", "192.168.0.10")
    if host not in NODES:
        print(f"pbs-proxmox: {host} is not a node of doku-lab; refused", file=sys.stderr)
        return 1
    try:
        document = load()
        cluster = Cluster(host, document["storage"]["server"], set_password=os.environ.get("PBS_PROXMOX_SET_PASSWORD") == "yes")
        changes = cluster.plan(document)
        print("\n".join(cluster.lines))
        if args.command == "plan":
            return 2 if changes else 0
        cluster.apply(os.environ.get("PBS_DOKU_LAB_TOKEN_SECRET", ""))
        again = Cluster(host, document["storage"]["server"])
        return 1 if again.plan(document) else 0
    except Failure as error:
        print(f"pbs-proxmox: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
