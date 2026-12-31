"""What the end-to-end validation of an installation needs that no stage provides (#1107 step 3): the deployment
input of a validation machine built from its real observation, the deliberately wrong answers of the negative runs,
the parsing of each check's output, the mapping of the step 1 review's assumptions to checks, and the report.

Nothing here runs a command or reaches a machine: the site's runner executes, this module decides. The negative
answers are made only here, by editing the validated answer of a throw-away plan, and carry a marker line; the
generator has no flag that produces them, and their throw-away plan's digest is not 64 hex digits, so the iso stage
(which demands an authorized digest) can never take one.
"""
import base64
import copy
import hashlib
import ipaddress
import json
import re

from . import Refused, deployment_input, observation

NEGATIVE_MARK = ("# NEGATIVE VALIDATION ANSWER, case {case}: made by doku_proxmox_bootstrap.validation from a validated "
                 "answer to prove a refusal. Never for a real machine.")
ABSENT_SERIAL = "DOKU-NEGATIVE-NO-SUCH-DISK-0001"
# A locally administered address with a fixed tail; refused if it happens to be the machine's own.
OTHER_MAC = "02:00:00:00:ba:d1"
NEGATIVE_CASES = ("absent-disk", "other-card")
# Private keys a Proxmox VE installation generates on the target itself: SSH host keys, the cluster file system's
# keys and TLS key, root's own key (pve-cluster), Debian's snake-oil certificate. Any other private key is reported.
GENERATED_KEYS = re.compile(r"/etc/ssh/ssh_host_[a-z0-9]+_key|/etc/pve/priv/(authkey|pve-root-ca)\.key"
                            r"|/etc/pve/(local|nodes/[a-z0-9-]+)/pve-ssl\.key|/root/\.ssh/id_(rsa|ed25519)"
                            r"|/etc/ssl/private/ssl-cert-snakeoil\.key")
# The armour line of a PEM private key, assembled so that this file does not hold it.
KEY_ARMOUR = "-----BEGIN ([A-Z0-9]+ )*" + "PRIV" + "ATE KEY-----"
SCAN_DIRS = ("/etc", "/root", "/home", "/var", "/opt", "/srv", "/tmp", "/usr/local", "/boot")


# ── The input ────────────────────────────────────────────────────────────────────────────────────────────────────


def vm_input(seen, *, name, target_serial, address, gateway, dns, domain, ssh_public_keys, release, password_key,
             device_id, last_updated, profile="single-ext4", country="ch", keyboard="en-us", timezone="Etc/UTC"):
    """The deployment input of a validation machine, from its real observation: the disk whose udev identity carries
    target_serial is the target, every other disk excluded; the one wired card is the management card (its permanent
    MAC known). NetBox is not asked: device_id (1 or more, as the schema demands) and last_updated are the run's
    stand-ins; the root password is a reference to a variable the run sets in its own
    environment only (store and path name no stored secret)."""
    observation.usable(seen)
    candidates = [d for d in seen["storage"] if target_serial in {d["udev"].get(k) for k in observation.FILTER_KEYS}]
    if len(candidates) != 1:
        raise Refused(f"{len(candidates)} observed disks carry the target serial: exactly one is installed on")
    (target,) = candidates
    pinned = next(target["udev"][k] for k in observation.FILTER_KEYS if k in target["udev"])
    wired = [c for c in seen["network"] if not c["wireless"]]
    if len(wired) != 1:
        raise Refused(f"{len(wired)} wired cards observed: a validation machine has exactly one")
    if not wired[0]["mac_permanent"]:
        raise Refused(f"{wired[0]['name_kernel']}: its permanent MAC is unknown: it cannot be the management card")
    mac = wired[0]["mac_permanent"]
    document = {
        "schema": deployment_input.SCHEMA_ID,
        "source": {"netbox": {"device_id": device_id, "last_updated": last_updated},
                   "observation": observation.source(seen)},
        "target": {"name": name, "asset_tag": f"VALIDATION-{name}", "kind": "new", "lifecycle": "planned",
                   "in_cluster": False, "intended_cluster": None, "previous": None,
                   "identity": observation.identity(seen)},
        "os": {"product": "proxmox-ve", "release": release},
        "profile": profile,
        "host": {"hostname": name, "domain": domain, "timezone": timezone, "keyboard": keyboard, "country": country,
                 "mailto": f"root@{domain}"},
        "network": {"address": address, "gateway": gateway, "dns": dns,
                    "interfaces": observation.interfaces(seen, mac)},
        "disks": observation.disks(seen, [pinned]),
        "ssh_public_keys": list(ssh_public_keys),
        # The reference names no stored secret: the run sets password_key in its own environment only, to a
        # throw-away password (the report says so; an input with any discrepancy would be refused).
        "secrets": {"root_password": {"store": "phase", "path": f"/validation/{name}", "key": password_key}},
        "discrepancies": [],
    }
    return document


# ── The negative answers ─────────────────────────────────────────────────────────────────────────────────────────


def negative_answer(text, case, own_macs=()):
    """The validated answer `text` with one filter made wrong, and the marker as its first line. absent-disk: the disk
    filter names a serial no disk has; other-card: the card filter names another MAC."""
    if case not in NEGATIVE_CASES:
        raise Refused(f"negative case {case!r}: one of {NEGATIVE_CASES}")
    if NEGATIVE_MARK.split(",")[0] in text:
        raise Refused("the answer is already a negative one")
    lines, section, hits = text.split("\n"), None, []
    for index, line in enumerate(lines):
        if line.startswith("["):
            section = line.strip()
        elif section == "[disk-setup]" and case == "absent-disk" and line.startswith("filter.ID_"):
            key = line.split(" = ", 1)[0]
            hits.append(index)
            lines[index] = f'{key} = "{ABSENT_SERIAL}"'
        elif section == "[network]" and case == "other-card" and line.startswith("filter.ID_NET_NAME_MAC = "):
            if OTHER_MAC in {m.lower() for m in own_macs}:
                raise Refused("the stand-in MAC is the machine's own: the negative run would prove nothing")
            hits.append(index)
            lines[index] = f'filter.ID_NET_NAME_MAC = "enx{OTHER_MAC.replace(":", "")}"'
    if len(hits) != 1:
        raise Refused(f"negative case {case}: {len(hits)} filter lines to change, expected exactly one")
    return NEGATIVE_MARK.format(case=case) + "\n" + "\n".join(lines)


def negative_plan(plan, text, case):
    """A throw-away copy of a plan for a negative answer: its answer digest is the edited answer's, and its digest says
    what it is instead of being one an operator could authorize."""
    if case not in NEGATIVE_CASES:
        raise Refused(f"negative case {case!r}: one of {NEGATIVE_CASES}")
    made = copy.deepcopy(plan)
    made["digests"]["answer"] = hashlib.sha256(text.encode()).hexdigest()
    made["digest"] = f"negative-{case}-not-authorizable"
    return made


# ── Parsing what each check read ─────────────────────────────────────────────────────────────────────────────────


def check(ok, detail):
    return {"ok": bool(ok), "detail": detail}


def release_check(pveversion_text, release):
    """`pveversion -v`: the proxmox-ve package is of the pinned ISO's release (9.3-1 installs proxmox-ve 9.3.x)."""
    wanted = re.fullmatch(r"([0-9]+)\.([0-9]+)-[0-9]+", release)
    found = re.search(r"^proxmox-ve: ([0-9]+)\.([0-9]+)\.[0-9]+", pveversion_text or "", re.M)
    if not wanted or not found:
        return check(False, "no proxmox-ve version in the output" if wanted else f"release {release!r} not understood")
    return check(found.groups() == wanted.groups(), f"proxmox-ve {found.group(0).split(': ')[1]}, pinned {release}")


def hostname_check(text, fqdn):
    seen = (text or "").strip()
    return check(seen == fqdn, f"hostname -f {seen!r}, input {fqdn!r}")


def address_check(ip_json, cidr):
    """`ip -j address`: the input's address with its prefix on some interface."""
    wanted = ipaddress.ip_interface(cidr)
    try:
        cards = json.loads(ip_json)
    except (TypeError, ValueError):
        return check(False, "ip -j address printed no JSON")
    found = [f"{a.get('local')}/{a.get('prefixlen')} on {c.get('ifname')}" for c in cards if isinstance(c, dict)
             for a in c.get("addr_info") or [] if a.get("family") == "inet"]
    return check(f"{wanted.ip}/{wanted.network.prefixlen}" in {f.split(" on ")[0] for f in found},
                 f"input {cidr}; found {', '.join(found) or 'none'}")


def fingerprint(key):
    """The SHA256 fingerprint of an OpenSSH public key line, as ssh-keygen -l prints it."""
    blob = key.split()[1]
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(blob)).digest()).decode().rstrip("=")


def first_boot_check(status_text, done_text, host_keys_text, pinned_key):
    """The first-boot report exists, finished, and lists the fingerprint of the key the controller pinned."""
    if not (done_text or "").strip():
        return check(False, "the first-boot report has no `done` mark")
    failed = [line.split()[0] for line in (status_text or "").splitlines() if len(line.split()) == 2 and line.split()[1] != "0"]
    listed = re.findall(r"SHA256:[A-Za-z0-9+/]{43}", host_keys_text or "")
    wanted = fingerprint(pinned_key)
    return check(wanted in listed and not failed,
                 f"pinned {wanted} {'listed' if wanted in listed else 'NOT listed'} among {len(listed)} key(s)"
                 + (f"; report steps failed: {', '.join(failed)}" if failed else ""))


def standalone_check(cluster_text, corosync_present):
    seen = (cluster_text or "").strip()
    return check(seen == "standalone" and not corosync_present,
                 f"first-boot report {seen!r}, /etc/pve/corosync.conf {'present' if corosync_present else 'absent'}")


def root_login_check(sshd_t_text):
    """`sshd -T`: root logs in with a key only (no password, no keyboard-interactive for root)."""
    options = {}
    for line in (sshd_t_text or "").splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            options.setdefault(parts[0].lower(), parts[1].strip().lower())
    root = options.get("permitrootlogin")
    keyonly = root in ("prohibit-password", "without-password", "forced-commands-only") or (
        root == "yes" and options.get("passwordauthentication") == "no"
        and options.get("kbdinteractiveauthentication", options.get("challengeresponseauthentication")) == "no")
    return check(root is not None and keyonly,
                 f"permitrootlogin {root}, passwordauthentication {options.get('passwordauthentication')}, "
                 f"kbdinteractiveauthentication {options.get('kbdinteractiveauthentication')}")


def private_key_scan_command():
    """The read-only command listing files that hold a PEM private key (paths only, never contents)."""
    return ("grep -rIlE --devices=skip -e '" + KEY_ARMOUR + "' " + " ".join(SCAN_DIRS) + " 2>/dev/null; true")


def password_scan_command():
    """The read-only command listing files that hold the password given on its standard input (never an argument)."""
    return "grep -rIlF --devices=skip -f /dev/stdin " + " ".join(SCAN_DIRS) + " 2>/dev/null; true"


def secrets_check(private_key_paths, password_paths):
    """No plain password anywhere; no private key but those the installation generates on the target."""
    keys = sorted({p for p in (private_key_paths or "").splitlines() if p.strip()})
    foreign = [p for p in keys if not GENERATED_KEYS.fullmatch(p)]
    plain = sorted({p for p in (password_paths or "").splitlines() if p.strip()})
    return check(not foreign and not plain,
                 f"{len(keys)} private key file(s), {len(foreign)} not generated on the target"
                 + (f" ({', '.join(foreign)})" if foreign else "") + f"; password found in {len(plain)} file(s)"
                 + (f" ({', '.join(plain)})" if plain else ""))


def answer_secrets_check(answer_text, password):
    """The answer (as embedded in the ISO) holds neither the plain password nor a private key."""
    found = [what for what, hit in (("the plain password", password and password in answer_text),
                                    ("a private key", re.search(KEY_ARMOUR, answer_text))) if hit]
    return check(not found, "answer holds " + (", ".join(found) if found else "neither the password nor a private key"))


DIGEST = re.compile(r"[0-9a-f]{64}")


def unchanged_check(before, after, what):
    if not (DIGEST.fullmatch(before or "") and DIGEST.fullmatch(after or "")):
        return check(False, f"{what}: no SHA-256 read (before {before!r}, after {after!r})")
    return check(before == after, f"{what}: {'unchanged' if before == after else 'CHANGED'} ({after[:16]}…)")


def changed_check(before, after, what):
    if not (DIGEST.fullmatch(before or "") and DIGEST.fullmatch(after or "")):
        return check(False, f"{what}: no SHA-256 read (before {before!r}, after {after!r})")
    return check(before != after, f"{what}: {'written' if before != after else 'NOT written'}")


def sha256_output(text):
    """The digest `sha256sum` printed (first field), or None."""
    first = (text or "").split()
    return first[0] if first and DIGEST.fullmatch(first[0]) else None


# ── The step 1 review's assumptions (comment 4670) ───────────────────────────────────────────────────────────────

ASSUMPTIONS = [
    {"id": 1, "text": "a disk filter with no match stops before any write, the machine stays on the error",
     "checks": ["negative.absent-disk.no_power_off", "negative.absent-disk.target_unchanged"]},
    {"id": 2, "text": "a wrong MAC stops before partitioning",
     "checks": ["negative.other-card.no_power_off", "negative.other-card.target_unchanged"]},
    {"id": 3, "text": "the installation stick is never a candidate disk",
     "checks": [], "not_provable": "on a VM the ISO is a CD-ROM, which the disk filter never sees; a USB stick needs "
                                   "a physical machine"},
    {"id": 4, "text": "ID_SERIAL is the same in the discovery system and the installer",
     "checks": ["install.powered_off", "install.target_written", "install.excluded_unchanged"]},
    {"id": 5, "text": "what the installer does to an existing volume group or pool on an excluded disk",
     "checks": ["install.excluded_unchanged"],
     "partly": "the excluded disk carries ext4 only: an existing `pve` volume group or `rpool` there is not exercised"},
    {"id": 6, "text": "existing signatures on the target are overwritten without a prompt",
     "checks": [], "not_provable": "the target disk is empty in this run (the brief's disk B); a signature on it would "
                                   "need an approval in the input"},
    {"id": 7, "text": "inspect-iso prints the planned answer with no added defaults",
     "checks": ["iso.built"]},
    {"id": 8, "text": "assistant 9.2.14 produces a working 9.3-1 ISO",
     "checks": ["install.powered_off", "installed.release"]},
    {"id": 9, "text": "the embedded first-boot script is the planned one, runs once as root, shows the fingerprints",
     "checks": ["installed.first_boot"],
     "partly": "run once: one boot after the installation is observed; the console is not read on a VM"},
    {"id": 10, "text": "power-off after a successful installation; ID_NET_NAME_MAC exists for the VM's card",
     "checks": ["install.powered_off", "installed.address"]},
]


def assumptions(results):
    """Each assumption with the outcome of its checks: proven, failed, partly, not run, or not provable."""
    out = []
    for item in ASSUMPTIONS:
        outcomes = [results.get(c, {}).get("ok") if c in results else None for c in item["checks"]]
        if not item["checks"]:
            state = "not provable on a VM"
        elif any(o is False for o in outcomes):
            state = "failed"
        elif any(o is None for o in outcomes):
            state = "not run"
        else:
            state = "partly proven" if item.get("partly") else "proven"
        out.append({"id": item["id"], "assumption": item["text"], "state": state, "checks": item["checks"],
                    "note": item.get("not_provable") or item.get("partly")})
    return out


def report(result):
    """The work package's short Markdown report of a validation result (doku.installation-validation/1)."""
    checks = result.get("checks", {})
    failed = sorted(k for k, v in checks.items() if not v.get("ok"))
    lines = [f"**Installation validation on {result.get('machine', '?')}: "
             f"{'passed' if result.get('status') == 'ok' and not failed else 'FAILED'}** "
             f"(plan {str(result.get('plan_digest', '?'))[:16]}…, release {result.get('release', '?')})", ""]
    for name in sorted(checks):
        lines.append(f"- `{name}`: {'ok' if checks[name]['ok'] else 'FAILED'}: {checks[name]['detail']}")
    lines += ["", "| # | Assumption | State | Note |", "|---|---|---|---|"]
    for item in assumptions(checks):
        lines.append(f"| {item['id']} | {item['assumption']} | {item['state']} | {item['note'] or ''} |")
    if result.get("error"):
        lines += ["", f"Stopped: {result['error']}"]
    return "\n".join(lines) + "\n"
