#!/usr/bin/env python3
"""A Proxmox VE client's side of Proxmox Backup Server (TASK-066, ADR-024): a declaration such as services/pbs/backup-jobs.yaml.

  plan [--api]   compare the client with the file; exit 2 when something would change or is held, 3 on the paper hold
  apply          register the storages, create or update the jobs (PBS_PROXMOX_APPROVED=yes)

A job is created only when said (#1040): PBS_PROXMOX_JOBS=create lets this run create jobs, PBS_PROXMOX_JOBS=hold holds
every job change of this run (the storages alone, for a first backup and restore before any job exists, guide step
10u). With neither, a job to create is held and apply refuses, nothing applied; updates of existing jobs need no word.

The declaration names its client (services/pbs/pbs.yaml `clients`): the PBS identity (<name>@pbs!<token>), the
namespace, the hosts it may be applied from, and the names under which the store's path /pbs holds the token secret
and the client's encryption key. The master public key is PBS_MASTER_PUBKEY.

How it reaches the client (ADR-024, item 2). `apply` is a controlled operation of the lead over the SSH access to the
cluster that exists today (root on pve-management, as `make proxmox-sso`); the only commands it runs there as root are
`pvesh get` (read), `pvesm add pbs` / `pvesm set` (the storages) and `pvesh create|set /cluster/backup` (the jobs). No
key, user or token is created on the cluster for it. `plan --api` reads the same objects with the existing automation
token (PROXMOX_VE_ENDPOINT, PROXMOX_VE_API_TOKEN) and needs only Sys.Audit on / and Datastore.Audit on each storage
path; it checks those first (GET /access/permissions) and names any that is missing, because the storage list silently
leaves out what the token may not see.

The server's fingerprint: over SSH it is read on the server (its root key from /pbs; `proxmox-backup-manager cert
info`, or openssl on /etc/proxmox-backup/proxy.pem) and must equal the certificate presented on port 8007; `plan --api`
only compares the storage's fingerprint with the presented certificate. Secrets (token secret, encryption key, master
public key) travel from this workstation on standard input, never on a command line on either side: the remote shell
writes the key and the master public key to files in a root-only temporary directory (pvesm reads both options as
file names, pve-storage PVE/CLI/pvesm.pm) and pipes the token secret to `pvesm … --password` given without a value
(read from standard input when it is not a terminal: pve-common PVE/JSONSchema.pm get_options, PVE/PTY.pm
read_password); the directory is removed when the shell exits. A token secret or key that `make pbs-configure` / `make pbs-keys` could not store yet
(.local/pbs/new-secrets.env, read as data) is newer than the environment's and is used instead.

Refusals: a storage of that name of another type, or naming another server, datastore, user or namespace (never
repointed); a storage encrypted with another key (its backups would lose their key here).

The mode is declared, never inferred: `storage.encrypted` is true or false, and a file without it, or with another
value, is refused (#1040). Unencrypted (false, the operator's decision of 2026-12-26 until the keys exist, ADR-024
amendment): no key or master public key is written, the jobs do not wait for a key record, every other check stays;
a registered storage that shows a key or a master public key is refused, never stripped of it. Back to encrypted
(true): an existing storage without a key gets one, and the plan says that its earlier backups stay unencrypted; refused
while a job of the file is enabled on the cluster and the key's recovery is not verified (jobs that exist are only
updated, never held back: they would write with a key never recovered). Disable them first, then encrypt and verify.

Encryption: the jobs of an encrypted storage are held, never created, until (1) every storage of the file shows the same key, (2)
.local/pbs/key-copies-verified.json holds, under that key's fingerprint, a restore made with the key recovered from a
backup by the master key's recovery copy (make pbs-restore-test), a check with the companion file's master key, and
the store's (phase) and the bundle's copies whose key data equal the recovered key's (make pbs-key-check), and (3) the
original master private key is no longer in .local/pbs/keys (the workstation is itself backed up). The paper copy of
the master key: until its check is recorded, job changes are held, and plan and apply exit 3, from 7 days after the
first job (recorded as jobs_created_at), or from the start with PBS_PAPER_GATE=yes; PBS_PAPER_HOLD_OVERRIDE="<reason>"
lets job updates (not creates) through during that hold and records the reason and date. PBS_PROXMOX_SET_PASSWORD=yes writes the token secret even when nothing else
differs (after `make pbs-configure` replaced a lost token). Never removes a storage or a job; a job of the cluster that
is not in the file is reported and left alone.
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
import urllib.error
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_state  # noqa: E402 - the scripts' state files and locks
from proxmox_read import ProxmoxReader  # noqa: E402 - the scripts' shared Proxmox client (GET only)
SETTINGS = ROOT / "services/pbs/pbs.yaml"
PBS_HOST = yaml.safe_load(SETTINGS.read_text())["address"]
JOBS = ROOT / "services/pbs/backup-jobs.yaml"
VERIFIED = ROOT / ".local/pbs/key-copies-verified.json"
MASTER_ORIGINAL = ROOT / ".local/pbs/keys/master-private.pem"
NEW_SECRETS = ROOT / ".local/pbs/new-secrets.env"
FINGERPRINT = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}\b")
# The storage's identity: what it points at. A difference there is another storage, not a drift to correct.
IDENTITY = ("server", "datastore", "username", "namespace")
# Recorded by make pbs-restore-test (restore_drill) and make pbs-key-check (copies) before any job is created.
REQUIRED_COPIES = ("phase", "bundle")
# The paper copy of the master key (guide step 11b): jobs may be created before it is checked, but their changes are
# held, and every plan and apply exits 3, once this many days have passed since the first job (ADR-024 item 1);
# PBS_PAPER_GATE=yes holds them from the start.
PAPER_GRACE_DAYS = 7


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def write_json(path, data):
    """Writes a JSON record atomically (scripts/local_state.py), so a crash or a full disk leaves the old record
    whole, never a truncated one."""
    local_state.write_json_atomic(path, data, indent=2)


def override_reason(text):
    """PBS_PAPER_HOLD_OVERRIDE: one line of at most 200 printable characters, or None when unset."""
    if text is None or not text.strip():
        return None
    text = text.strip()
    if len(text) > 200 or not text.isprintable():
        raise Failure("PBS_PAPER_HOLD_OVERRIDE: one line of at most 200 characters, the reason for the override")
    return text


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


def key_material(text, name="the encryption key"):
    """(fingerprint, key bytes) of a proxmox-backup-client key file (JSON) made with --kdf none. The fingerprint is a
    label PBS stores beside the key, not computed here from it: comparing copies compares the key bytes (`data`, base64,
    unprotected without a KDF). Proxmox VE writes the label to the storage's `encryption-key` option (PBSPlugin:
    $scfg->{'encryption-key'} = $decoded_key->{fingerprint})."""
    try:
        key = json.loads(text)
    except ValueError:
        raise Failure(f"{name} is not a proxmox-backup-client key file (JSON)") from None
    found = FINGERPRINT.fullmatch(str(key.get("fingerprint", ""))) if isinstance(key, dict) and "data" in key else None
    if not found:
        raise Failure(f"{name} has no key data or no fingerprint")
    if key.get("kdf") not in (None, "none", "None"):
        raise Failure(f"{name} is protected by a KDF ({key.get('kdf')!r}): Proxmox VE needs an unprotected key (--kdf none)")
    try:
        data = base64.b64decode(str(key["data"]), validate=True)
    except ValueError:
        raise Failure(f"{name}: its key data is not base64") from None
    if len(data) != 32:
        raise Failure(f"{name}: its key data is {len(data)} bytes, not the 32 of an unprotected key")
    return found.group(0).lower(), data


def key_fingerprint(text, name="the encryption key"):
    return key_material(text, name)[0]


def pvesm_command(verb, options, secrets, sensitive):
    """The remote shell command and its standard input for `pvesm add|set` with sensitive options. Nothing sensitive is
    an argument on either side: values arrive on standard input, one line each; the key and the master public key are
    written to files in a root-only directory removed on exit (pvesm reads both options as file names), the token secret
    is piped to `--password` given last and without a value (pvesm then reads it from standard input)."""
    lines = {"password": secrets.get("password", ""),
             "encryption-key": json.dumps(json.loads(secrets["encryption-key"]), separators=(",", ":")) if "encryption-key" in sensitive else "",
             "master-pubkey": secrets.get("master-pubkey", "")}
    order = [option for option in ("password", "encryption-key", "master-pubkey") if option in sensitive]
    # /run: tmpfs, root only; the EXIT trap also runs on a fatal signal, which exits through the second trap.
    parts = ["set -eu", "umask 077", "d=$(mktemp -d -p /run pbs-pvesm.XXXXXX)", """trap 'rm -rf "$d"' EXIT""",
             "trap 'exit 129' HUP INT TERM"]
    parts += [f"IFS= read -r {option.replace('-', '_')}" for option in order]
    files = []
    if "encryption-key" in order:
        parts.append("""printf '%s\\n' "$encryption_key" > "$d/key.json\"""")
        files.append('--encryption-key "$d/key.json"')
    if "master-pubkey" in order:
        parts.append("""printf '%s' "$master_pubkey" | base64 -d > "$d/master-public.pem\"""")
        files.append('--master-pubkey "$d/master-public.pem"')
    call = " ".join([shlex.join([*verb, *[part for key, value in options.items() for part in (f"--{key}", str(value))]]), *files])
    if "password" in order:
        call = f"""printf '%s\\n' "$password" | {call} --password"""
    parts.append(call)
    return "; ".join(parts), "".join(lines[option] + "\n" for option in order)


def read_env_file(path):
    """NAME=value lines, read as data (never sourced)."""
    values = {}
    if Path(path).is_file():
        for line in Path(path).read_text().splitlines():
            name, sep, value = line.partition("=")
            if sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
                values[name] = value
    return values


def load(path=JOBS, settings_path=SETTINGS):
    document = yaml.safe_load(Path(path).read_text())
    settings = yaml.safe_load(Path(settings_path).read_text())
    clients = {c["name"]: c for c in settings["clients"]}
    if document.get("client") not in clients:
        raise Failure(f"{Path(path).name}: client {document.get('client')!r} is not in services/pbs/pbs.yaml clients")
    document["_client"], document["_encryption"] = clients[document["client"]], settings["encryption"]
    # The mode is declared (#1040): never a default, so leaving the key out never turns encryption off (or on).
    if not isinstance(document["storage"].get("encrypted"), bool):
        raise Failure(f"{Path(path).name}: storage.encrypted must be declared true or false "
                      f"(it is {document['storage'].get('encrypted', 'missing')!r}); refused")
    for entry in [document["restore_test_storage"], *document.get("storages", [])]:
        if "encrypted" in entry:
            raise Failure(f"{Path(path).name}: storage {entry.get('id')} declares its own mode; every storage of a client "
                          "has the mode of `storage` (one key or none); refused")
    vmids = [g["vmid"] for job in document["jobs"] for g in job["guests"]] + [g["vmid"] for g in document.get("excluded", [])]
    if len(vmids) != len(set(vmids)):
        raise Failure(f"a guest is listed twice in {Path(path).name}")
    namespace = document["_client"]["namespace"]
    ids = [s["id"] for s in all_storages(document)]
    if len(ids) != len(set(ids)):
        raise Failure(f"a storage id is used twice in {Path(path).name}")
    # One storage per namespace: a second storage on the restore test's namespace (or another's) would put its job's
    # backups under that namespace's prune job (the restore test's keeps only the last one).
    namespaces = [s["namespace"] for s in all_storages(document)]
    twice = sorted({n for n in namespaces if namespaces.count(n) > 1})
    if twice:
        raise Failure(f"namespace {', '.join(twice)} is used by two storages in {Path(path).name}")
    for extra in document.get("storages", []):
        if not str(extra.get("namespace", "")).startswith(namespace + "/"):
            raise Failure(f"storage {extra.get('id')}: namespace {extra.get('namespace')!r} is not below the client's ({namespace})")
    job_targets = {document["storage"]["id"], *(s["id"] for s in document.get("storages", []))}
    for job in document["jobs"]:
        if job_storage(document, job) not in job_targets:
            raise Failure(f"job {job['id']}: storage {job_storage(document, job)!r} is not a storage of {Path(path).name}")
    return document


def all_storages(document):
    """Every storage the declaration registers: the client's, the restore test's and those of `storages`, each with
    the namespace it writes to (and the nodes it is limited to, if any)."""
    main, test = document["storage"], document["restore_test_storage"]
    return ([{"id": main["id"], "namespace": document["_client"]["namespace"]}, dict(test)] +
            [dict(extra) for extra in document.get("storages", [])])


def storage_identity(document, entry):
    """What a storage of all_storages() must point at: the declared server, datastore, identity and namespace."""
    storage = document["storage"]
    return {"server": storage["server"], "datastore": storage["datastore"], "username": username(document["_client"]),
            "namespace": entry["namespace"]}


def points_elsewhere(wanted, live):
    """The identity fields (IDENTITY) where the live storage differs from the declared one: another storage, refused."""
    return {key: live.get(key) for key in IDENTITY if (live.get(key) or "") != wanted[key]}


def elsewhere_message(sid, elsewhere):
    return f"storage {sid} exists and points elsewhere ({', '.join(f'{k} {v!r}' for k, v in sorted(elsewhere.items()))})"


def job_storage(document, job):
    return job.get("storage", document["storage"]["id"])


def username(client):
    return f"{client['name']}@pbs!{client['token']}"


def job_options(job, storage):
    return {"schedule": job["schedule"], "storage": storage, "mode": job["mode"], "comment": job["comment"],
            "vmid": ",".join(str(g["vmid"]) for g in job["guests"]), "enabled": 1,
            "notification-mode": "notification-system"}


def same(wanted, live):
    return {key: value for key, value in wanted.items() if str(live.get(key, "")).lower() != str(value).lower()}


def secrets_for(client, encryption, environ, new_secrets=NEW_SECRETS):
    """Token secret, encryption key and master public key: the store's (environment), or newer ones not stored yet."""
    newer = read_env_file(new_secrets)
    pick = lambda name: newer.get(name) or environ.get(name, "")
    return {"password": pick(client["store_as"]), "encryption-key": pick(client["encryption_key_as"]),
            "master-pubkey": pick(encryption["master_pubkey_as"])}


class Api(ProxmoxReader):
    """Read-only Proxmox VE API with the automation token (scripts/proxmox_read.py): GET only."""

    def get(self, api_path, **params):
        try:
            return super().get(api_path, **params)
        except urllib.error.HTTPError as error:
            raise Failure(f"GET {api_path}: HTTP {error.code} {error.reason}") from None


def required_privileges(document):
    """What a read-only comparison needs (pve-manager PVE/API2/Backup.pm index: Sys.Audit on /; pve-storage
    PVE/API2/Storage/Config.pm index: Datastore.Audit or Datastore.AllocateSpace on /storage/<id>)."""
    paths = {"/": ["Sys.Audit"]}
    for entry in all_storages(document):
        paths[f"/storage/{entry['id']}"] = ["Datastore.Audit"]
    return paths


class Cluster:
    def __init__(self, host, document, runner=ssh, fingerprint=tls_fingerprint, set_password=False, api=None,
                 secrets=None, verified=VERIFIED, master_original=MASTER_ORIGINAL, paper_gate=False, now=utcnow,
                 paper_override=None, jobs=""):
        self.host, self.document, self.run, self.fingerprint, self.api = host, document, runner, fingerprint, api
        self.pbs_host = document["storage"]["server"]
        self.changes, self.held, self.lines, self.set_password = [], [], [], set_password
        self.secrets = secrets if secrets is not None else {}
        self.verified = Path(verified)
        self.key_fps = {}
        self.master_original = Path(master_original)
        self.paper_gate, self.now, self.paper_hold, self.verified_key, self.live_jobs = paper_gate, now, False, None, set()
        # PBS_PAPER_HOLD_OVERRIDE: during the paper hold, job updates (a safety fix: a destroyed guest dropped, a
        # schedule moved) go through with this reason, recorded in the key's entry; creates stay held.
        self.paper_override, self.overridden = paper_override, []
        # PBS_PROXMOX_JOBS: "hold" (the storages only, this run), "create" (jobs may be created), or "" (a job to create
        # is held, and apply refuses: create_unsaid)
        if jobs not in ("", "hold", "create"):
            raise Failure(f"PBS_PROXMOX_JOBS is create, hold or unset, not {jobs!r}")
        self.jobs, self.create_unsaid = jobs, []

    def get(self, path):
        if self.api:
            return self.api.get(path)
        return json.loads(self.run(self.host, ["pvesh", "get", path, "--output-format", "json"]) or "[]")

    def check_privileges(self):
        missing = {}
        for path, privileges in required_privileges(self.document).items():
            held = (self.api.get("/access/permissions", path=path) or {}).get(path, {})
            lacking = [p for p in privileges if not held.get(p)]
            if lacking:
                missing[path] = lacking
        if missing:
            raise Failure("the API token lacks " + "; ".join(f"{', '.join(p)} on {path}" for path, p in sorted(missing.items()))
                          + ": a read-only comparison is not possible with it (use make pbs-proxmox-plan over SSH)")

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
        presented = self.fingerprint(self.pbs_host).lower()
        if self.api:
            self.lines.append("server certificate: compared with what port 8007 presents only (the SSH plan also reads it on the server)")
            return presented
        over_ssh = self.certificate_fingerprint().lower()
        if over_ssh != presented:
            raise Failure(f"the certificate on {self.pbs_host}:8007 ({presented}) is not the server's own ({over_ssh}); refused")
        return over_ssh

    def wanted_key(self):
        if not self.document["storage"]["encrypted"]:
            return None
        text = self.secrets.get("encryption-key")
        return key_fingerprint(text, self.document["_client"]["encryption_key_as"]) if text else None

    def encryption(self, sid, live, wanted_fp):
        """The sensitive options a storage needs for its encryption, and the plan's words for them."""
        current = str(live.get("encryption-key", "") or "").lower() if live else ""
        if not self.document["storage"]["encrypted"]:
            if current or (live and live.get("master-pubkey")):
                raise Failure(f"storage {sid} is encrypted ({'key ' + current if current else 'a master public key'}) and "
                              "the file declares it unencrypted; refused: a storage's key is never removed by this script "
                              "(its backups need it), and a mode change is a declared change (ADR-024 amendment)")
            return [], (["unencrypted (declared)"] if live is None else [])
        name = self.document["_client"]["encryption_key_as"]
        needs, words = [], []
        if current:
            if not FINGERPRINT.fullmatch(current):
                raise Failure(f"storage {sid} is encrypted with a key whose fingerprint it does not show ({current!r}); refused")
            if wanted_fp and current != wanted_fp:
                raise Failure(f"storage {sid} is encrypted with another key ({current}, {name} is {wanted_fp}); refused: "
                              "replacing it would leave the backups made with it without their key on the cluster")
            self.key_fps[sid] = current
            if not wanted_fp:
                words.append(f"encryption key {current} (not compared: {name} is not in the environment)")
        else:
            needs.append("encryption-key")
            self.key_fps[sid] = wanted_fp
            words.append(f"to encrypt with {wanted_fp}" if wanted_fp else f"to encrypt ({name} is not in the environment: make pbs-keys)")
            if live:  # a storage registered unencrypted (#1040): only what it writes from now on is encrypted
                words.append("backups made before stay unencrypted")
        if not live or not live.get("master-pubkey"):
            needs.append("master-pubkey")
            words.append("master public key to write")
        return needs, words

    def key_recovery_verified(self):
        """Whether the jobs may be released: every storage holds one key, whose recovery the record shows verified
        (pbs-restore-test and pbs-key-check), and the original master private key is off this workstation."""
        if not self.document["storage"]["encrypted"]:
            return True, ""
        fingerprints = set(self.key_fps.values())
        if None in fingerprints or len(self.key_fps) < len(all_storages(self.document)):
            return False, "the storages' key is not known yet (make pbs-keys, then apply)"
        if len(fingerprints) != 1:
            return False, "the storages hold different keys (" + ", ".join(f"{s} {f}" for s, f in sorted(self.key_fps.items())) + ")"
        key_fp = fingerprints.pop()
        try:
            record = json.loads(self.verified.read_text())
        except (OSError, ValueError):
            return False, "no record of the key's recovery"
        entry = (record.get("keys") or {}).get(key_fp) if isinstance(record, dict) else None
        if not entry:
            return False, f"no record for key {key_fp}"
        if not entry.get("restore_drill"):
            return False, "no restore with the key recovered by the master key (make pbs-restore-test)"
        if not (entry.get("master_key_checks") or {}).get("companion"):
            return False, "no check with the companion file's master key (make pbs-key-check PBS_RECOVERY_FILE=…)"
        copies = entry.get("copies", {})
        missing = [c for c in REQUIRED_COPIES if not (copies.get(c) or {}).get("data_match")]
        if missing:
            return False, f"copies not verified: {', '.join(missing)} (make pbs-key-check)"
        if self.master_original.exists():
            return False, (f"{self.master_original.name} is still in .local/pbs/keys: the workstation is backed up, so the "
                           "master private key would reach PBS (remove .local/pbs/keys after the checks, guide step 11)")
        self.verified_key = key_fp
        if not (entry.get("master_key_checks") or {}).get("paper"):
            check = "guide step 11b: make pbs-key-check PBS_MASTER_KEY_FILE=<rebuilt from the paper>"
            if self.paper_gate:
                return False, f"the paper copy of the master key is not verified and PBS_PAPER_GATE=yes ({check})"
            first = entry.get("jobs_created_at")
            if first:
                since = self.now() - datetime.datetime.fromisoformat(first.replace("Z", "+00:00"))
                if since >= datetime.timedelta(days=PAPER_GRACE_DAYS):
                    self.paper_hold = True
                    self.lines.append(f"HOLD: the paper copy of the master key is still not verified {since.days} days after "
                                      f"the first job ({first}): {check}")
                    return False, f"the paper copy is not verified {since.days} days after the first job"
                due = (datetime.datetime.fromisoformat(first.replace("Z", "+00:00")) + datetime.timedelta(days=PAPER_GRACE_DAYS)).date()
                self.lines.append(f"paper copy of the master key: NOT verified yet; job changes are held from {due} ({check})")
            else:
                self.lines.append(f"paper copy of the master key: NOT verified yet; job changes are held {PAPER_GRACE_DAYS} "
                                  f"days after the first job ({check})")
        return True, ""

    def record_first_jobs(self):
        """The date the first job of this key existed on the cluster, kept once (the paper copy's grace starts there)."""
        if not self.verified_key:
            return
        try:
            record = json.loads(self.verified.read_text())
        except (OSError, ValueError):
            return
        entry = record.get("keys", {}).get(self.verified_key)
        if entry is not None and not entry.get("jobs_created_at"):
            entry["jobs_created_at"] = self.now().strftime("%Y-%m-%dT%H:%M:%SZ")
            write_json(self.verified, record)

    def record_override(self, jobs):
        """Each use of PBS_PAPER_HOLD_OVERRIDE, with its date, reason and the jobs it updated, in the key's entry."""
        record = json.loads(self.verified.read_text())
        entry = record["keys"][self.verified_key]
        entry.setdefault("paper_hold_overrides", []).append(
            {"at": self.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "reason": self.paper_override, "jobs": sorted(jobs)})
        write_json(self.verified, record)

    def plan(self):
        document = self.document
        client, storage, test = document["_client"], document["storage"], document["restore_test_storage"]
        if self.api:
            self.check_privileges()
        storages = {s["storage"]: s for s in self.get("/storage")}
        fingerprint = self.server_fingerprint()
        wanted_fp = self.wanted_key()
        base = {"content": storage["content"], "prune-backups": storage["prune-backups"], "fingerprint": fingerprint}
        for entry in all_storages(document):
            sid = entry["id"]
            wanted = dict(base, **storage_identity(document, entry), **({"nodes": entry["nodes"]} if entry.get("nodes") else {}))
            live = storages.get(sid)
            if live is None:
                needs, words = self.encryption(sid, None, wanted_fp)
                self.changes.append(("storage-create", sid, wanted, tuple(["password", *needs])))
                self.lines.append(f"storage {sid}: to create on {storage['server']} ({storage['datastore']}, namespace "
                                  f"{wanted['namespace']})" + "".join(f", {w}" for w in words))
                continue
            if live.get("type") != "pbs":
                raise Failure(f"storage {sid} exists and is not a Proxmox Backup Server storage; refused")
            elsewhere = points_elsewhere(wanted, live)
            if elsewhere:
                raise Failure(f"{elsewhere_message(sid, elsewhere)}; refused: rename or remove it on the cluster first")
            needs, words = self.encryption(sid, live, wanted_fp)
            changed = same(wanted, live)
            if changed or needs or self.set_password:
                # The password cannot be read back: every update writes it, so a rebuilt server's new token gets in.
                self.changes.append(("storage-update", sid, changed, tuple(["password", *needs])))
                what = [f"to update {', '.join(sorted(changed))}"] if changed else []
                self.lines.append(f"storage {sid}: " + ", ".join(what + words + ["token secret to write"]))
            else:
                self.lines.append(f"storage {sid}: no change" + "".join(f", {w}" for w in words))
        if not storage["encrypted"]:
            self.lines.append("encryption: none (declared, ADR-024 amendment of 2026-12-26): whoever can read the "
                              "datastore can read the guests' disks")
        verified, why = self.key_recovery_verified()
        live_jobs = {j["id"]: j for j in self.get("/cluster/backup")}
        self.live_jobs = set(live_jobs) & {j["id"] for j in document["jobs"]}
        # Back to encryption (#1040): jobs that exist are only updated, never held back, so while one is enabled the
        # storages are not encrypted with a key whose recovery is not verified.
        encrypting = sorted(name for kind, name, _, sensitive in self.changes
                            if kind == "storage-update" and "encryption-key" in sensitive)
        enabled = sorted(j for j in self.live_jobs if str(live_jobs[j].get("enabled", 1)) != "0")
        if storage["encrypted"] and encrypting and enabled and not verified:
            raise Failure(f"storage {', '.join(encrypting)} would be encrypted while job {', '.join(enabled)} is enabled "
                          f"and the key's recovery is not verified ({why}); refused: disable those jobs first (pvesh set "
                          "/cluster/backup/<id> --enabled 0), apply, verify the key (guide, step 11), then apply again")
        for job in document["jobs"]:
            wanted = job_options(job, job_storage(document, job))
            if job["id"] not in live_jobs:
                change, line = ("job-create", job["id"], wanted, ()), f"job {job['id']}: to create ({job['schedule']}, {len(job['guests'])} guest{'' if len(job['guests']) == 1 else 's'})"
            else:
                changed = same(wanted, live_jobs[job["id"]])
                if not changed:
                    self.lines.append(f"job {job['id']}: no change")
                    continue
                change, line = ("job-update", job["id"], changed, ()), f"job {job['id']}: to update {', '.join(sorted(changed))}"
            if self.jobs == "hold":
                self.held.append(change)
                self.lines.append(f"{line}: held for this run (PBS_PROXMOX_JOBS=hold)")
            elif verified and change[0] == "job-create" and self.jobs != "create":
                self.held.append(change)
                self.create_unsaid.append(change[1])
                self.lines.append(f"{line}: held: a job is created only with PBS_PROXMOX_JOBS=create (after the restore "
                                  "test) or held with PBS_PROXMOX_JOBS=hold")
            elif verified:
                self.changes.append(change)
                self.lines.append(line)
            elif self.paper_hold and self.paper_override and change[0] == "job-update":
                self.changes.append(change)
                self.overridden.append(change[1])
                self.lines.append(f"{line}: paper hold overridden ({self.paper_override})")
            else:
                self.held.append(change)
                self.lines.append(f"{line}: held until the key's recovery is verified ({why})")
        for jid in sorted(set(live_jobs) - {j["id"] for j in document["jobs"]}):
            self.lines.append(f"job {jid}: on the cluster without an entry here (left alone)")
        return self.changes

    def apply(self):
        def flags(options):
            return [part for key, value in options.items() for part in (f"--{key}", str(value))]
        client = self.document["_client"]
        names = {"password": client["store_as"], "encryption-key": client["encryption_key_as"],
                 "master-pubkey": self.document["_encryption"]["master_pubkey_as"]}
        if self.jobs != "create" and any(kind == "job-create" for kind, *_ in self.changes):
            raise Failure("a job to create without PBS_PROXMOX_JOBS=create; nothing applied")
        for kind, name, options, sensitive in self.changes:
            for option in sensitive:
                if not self.secrets.get(option):
                    raise Failure(f"{names[option]} is not set (store path /pbs): storage {name} is created or updated "
                                  f"only together with its {option}; nothing applied")
        for kind, name, options, sensitive in self.changes:
            if kind in ("storage-create", "storage-update"):
                verb = ["pvesm", "add", "pbs", name] if kind == "storage-create" else ["pvesm", "set", name]
                command, stdin = pvesm_command(verb, options, self.secrets, sensitive)
                self.run(self.host, command, stdin=stdin)
            elif kind == "job-create":
                self.run(self.host, ["pvesh", "create", "/cluster/backup", "--id", name, *flags(options)])
            elif kind == "job-update":
                self.run(self.host, ["pvesh", "set", f"/cluster/backup/{name}", *flags(options)])
            print(f"{kind} {name}: done")
        if self.live_jobs or any(kind == "job-create" for kind, *_ in self.changes):
            self.record_first_jobs()
        if self.overridden:
            self.record_override(self.overridden)
            print(f"paper hold overridden for {', '.join(sorted(self.overridden))}: {self.paper_override} (recorded)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "apply"))
    parser.add_argument("--file", type=Path, default=JOBS, help="the client's declaration (default services/pbs/backup-jobs.yaml)")
    parser.add_argument("--api", action="store_true", help="plan only: read with the automation token instead of SSH")
    args = parser.parse_args(argv)
    if args.command == "apply" and os.environ.get("PBS_PROXMOX_APPROVED") != "yes":
        print("pbs-proxmox: read the plan first, then approve with PBS_PROXMOX_APPROVED=yes", file=sys.stderr)
        return 1
    if args.command == "apply" and args.api:
        print("pbs-proxmox: --api is read-only; apply runs over SSH", file=sys.stderr)
        return 1
    try:
        document = load(args.file)
        client = document["_client"]
        host = os.environ.get("PBS_PROXMOX_HOST", client["hosts"][0])
        if host not in client["hosts"]:
            raise Failure(f"{host} is not one of the hosts of client {client['name']} (services/pbs/pbs.yaml); refused")
        secrets = secrets_for(client, document["_encryption"], os.environ)
        api = None
        if args.api:
            endpoint, token = os.environ.get("PROXMOX_VE_ENDPOINT"), os.environ.get("PROXMOX_VE_API_TOKEN")
            if not endpoint or not token:
                raise Failure("plan --api needs PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN (store path /pve-management)")
            api = Api(endpoint, token, os.environ.get("PVE_CA_FILE") or None)
        paper_gate = os.environ.get("PBS_PAPER_GATE") == "yes"
        paper_override = override_reason(os.environ.get("PBS_PAPER_HOLD_OVERRIDE"))
        jobs = os.environ.get("PBS_PROXMOX_JOBS", "")
        cluster = Cluster(host, document, set_password=os.environ.get("PBS_PROXMOX_SET_PASSWORD") == "yes", api=api, secrets=secrets,
                          paper_gate=paper_gate, paper_override=paper_override, jobs=jobs)
        changes = cluster.plan()
        print("\n".join(cluster.lines))
        if cluster.create_unsaid:
            print(f"pbs-proxmox: job {', '.join(cluster.create_unsaid)} to create: say PBS_PROXMOX_JOBS=create (after the "
                  "restore test, guide step 10u) or PBS_PROXMOX_JOBS=hold", file=sys.stderr)
            if args.command == "apply":
                print("pbs-proxmox: nothing applied", file=sys.stderr)
                return 1
        if args.command == "plan":
            if cluster.paper_hold and cluster.held:
                print("pbs-proxmox: HOLD: the paper copy of the master key is not verified (guide step 11b)", file=sys.stderr)
                return 3
            return 2 if changes or cluster.held else 0
        cluster.apply()
        again = Cluster(host, document, secrets=secrets, paper_gate=paper_gate, paper_override=paper_override,
                        jobs=jobs)
        if again.plan():
            print("pbs-proxmox: the cluster still differs after apply:\n" + "\n".join(again.lines), file=sys.stderr)
            return 1
        if again.paper_hold and again.held:
            print("pbs-proxmox: HOLD: the paper copy of the master key is not verified (guide step 11b); job changes "
                  "were not applied", file=sys.stderr)
            return 3
        if again.held and jobs == "hold":
            print(f"{len(again.held)} job change(s) held for this run (PBS_PROXMOX_JOBS=hold): apply again without it")
        elif again.held:
            print(f"{len(again.held)} job change(s) held until the key's recovery is verified: make pbs-restore-test, "
                  "make pbs-key-check (phase and bundle), remove .local/pbs/keys, then apply again")
        return 0
    except Failure as error:
        print(f"pbs-proxmox: {error}", file=sys.stderr)
        return 1
    except urllib.error.URLError as error:
        print(f"pbs-proxmox: cannot reach the API: {error.reason}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
