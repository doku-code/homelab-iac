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

from . import Refused, answer, contracts, deployment_input, observation

NEGATIVE_MARK = ("# NEGATIVE VALIDATION ANSWER, case {case}: made by doku_proxmox_bootstrap.validation from a validated "
                 "answer to prove a refusal. Never for a real machine.")
ABSENT_SERIAL = "DOKU-NEGATIVE-NO-SUCH-DISK-0001"
# A locally administered address with a fixed tail; refused if it happens to be the machine's own.
OTHER_MAC = "02:00:00:00:ba:d1"
NEGATIVE_CASES = ("absent-disk", "other-card")
# Private keys a Proxmox VE installation generates on the target itself: SSH host keys, the cluster file system's
# keys and TLS keys (the web interface's CSRF key pve-www.key among them), root's own key (pve-cluster), Debian's
# snake-oil certificate. Any other private key is reported.
GENERATED_KEYS = re.compile(r"/etc/ssh/ssh_host_[a-z0-9]+_key|/etc/pve/priv/(authkey|pve-root-ca)\.key"
                            r"|/etc/pve/(local|nodes/[a-z0-9-]+)/pve-ssl\.key|/etc/pve/pve-www\.key"
                            r"|/root/\.ssh/id_(rsa|ed25519)|/etc/ssl/private/ssl-cert-snakeoil\.key")
# The host keys every installation generates: at least one must be found, or the key scan did not read /etc.
HOST_KEY_FILE = re.compile(r"/etc/ssh/ssh_host_[a-z0-9]+_key")
SCAN_EXIT = "DOKU-SCAN-EXIT"
# The armour line of a PEM private key, assembled so that this file does not hold it.
KEY_ARMOUR = "-----BEGIN ([A-Z0-9]+ )*" + "PRIV" + "ATE KEY-----"
SCAN_DIRS = ("/etc", "/root", "/home", "/var", "/opt", "/srv", "/tmp", "/usr/local", "/boot")
# Left out of both scans: lxcfs's view of /proc under /var/lib/lxcfs (not files a key or a password is written to, and
# not all readable). A file that vanishes while a scan runs is tolerated; every other error fails it (review 2,
# finding 4).
SCAN_SKIP_DIRS = ("lxcfs",)
VANISHED = ": No such file or directory"
# What first-boot.sh records in its report's `status`, one line "<fact> <exit status>" each; all must be there with 0.
FIRST_BOOT_FACTS = ("hostname", "pveversion", "disks", "addresses", "host-keys", "root-login")


# ── The input ────────────────────────────────────────────────────────────────────────────────────────────────────


def vm_input(seen, *, name, target_serial, address, gateway, dns, domain, ssh_public_keys, release, password_key,
             device_id, last_updated, profile="single-ext4", country="ch", keyboard="en-us", timezone="Europe/Zurich"):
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
        # throw-away password it never stores or prints (an input with any discrepancy would be refused).
        "secrets": {"root_password": {"store": "phase", "path": f"/validation/{name}", "key": password_key}},
        "discrepancies": [],
    }
    # A producer checks what it emits (#1152, review 1 finding 8); check-input still makes the checks of meaning.
    return contracts.check(document, deployment_input.SCHEMA_ID, "the validation machine's deployment input")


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
    """The first-boot report exists, finished, has every fact of FIRST_BOOT_FACTS with exit status 0 (review 2,
    finding 8: a missing or empty status proves nothing), and lists the fingerprint of the key the controller pinned."""
    if not (done_text or "").strip():
        return check(False, "the first-boot report has no `done` mark")
    statuses = {}
    for line in (status_text or "").splitlines():
        parts = line.split()
        if len(parts) == 2:
            statuses[parts[0]] = parts[1]
    missing = [f for f in FIRST_BOOT_FACTS if f not in statuses]
    failed = [f for f in FIRST_BOOT_FACTS if statuses.get(f, "0") != "0"]
    listed = re.findall(r"SHA256:[A-Za-z0-9+/]{43}", host_keys_text or "")
    wanted = fingerprint(pinned_key)
    return check(wanted in listed and not failed and not missing,
                 f"pinned {wanted} {'listed' if wanted in listed else 'NOT listed'} among {len(listed)} key(s)"
                 + (f"; report steps failed: {', '.join(failed)}" if failed else "")
                 + (f"; report steps missing: {', '.join(missing)}" if missing else ""))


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


SKIP = " ".join(f"--exclude-dir={d}" for d in SCAN_SKIP_DIRS)


def private_key_scan_command():
    """The read-only command listing files that hold a PEM private key (paths only, never contents), then grep's exit
    status: its errors are printed (`grep: …` lines), never hidden."""
    return ("grep -rIlE --devices=skip " + SKIP + " -e '" + KEY_ARMOUR + "' " + " ".join(SCAN_DIRS)
            + f" 2>&1; echo \"{SCAN_EXIT} $?\"")


def password_scan_command():
    """The read-only command listing files that hold the password given on its standard input (never an argument),
    then grep's exit status; its errors printed."""
    return "grep -rIlF --devices=skip " + SKIP + " -f /dev/stdin " + " ".join(SCAN_DIRS) + f" 2>&1; echo \"{SCAN_EXIT} $?\""


def scan_output(text):
    """A scan's (paths, errors, vanished, exit status): `vanished` the files that went away while it ran (tolerated),
    `errors` every other grep error; exit None when the status line is missing (the scan did not finish)."""
    paths, errors, vanished, status = [], [], [], None
    for line in (text or "").splitlines():
        if line.startswith(SCAN_EXIT + " "):
            status = int(line.split()[1]) if line.split()[1].isdigit() else -1
        elif line.startswith("grep: ") and line.endswith(VANISHED):
            vanished.append(line)
        elif line.startswith("grep: "):
            errors.append(line)
        elif line.strip():
            paths.append(line.strip())
    return sorted(set(paths)), errors, vanished, status


def scan_ran(name, status, errors, vanished=()):
    """Why a scan proves nothing: it did not finish, or grep failed (its errors shown); None when it ran. Exit status 2
    is grep's for any error: tolerated only when every error was a file that vanished."""
    if status is None:
        return f"the {name} scan did not finish (no exit status)"
    if errors or status not in (0, 1, 2) or (status == 2 and not vanished):
        return f"the {name} scan failed (exit {status}): {'; '.join(errors[:3]) or 'no error printed'}"
    return None


def secrets_check(private_key_output, password_output):
    """No plain password anywhere; no private key but those the installation generates on the target; and proof that
    both scans ran: each finished without an error, and the key scan found the host keys an installation has."""
    keys, key_errors, key_vanished, key_status = scan_output(private_key_output)
    plain, password_errors, password_vanished, password_status = scan_output(password_output)
    problems = [p for p in (scan_ran("private key", key_status, key_errors, key_vanished),
                            scan_ran("password", password_status, password_errors, password_vanished)) if p]
    if key_status is not None and not any(HOST_KEY_FILE.fullmatch(k) for k in keys):
        problems.append("the private key scan found no SSH host key: it did not read /etc/ssh")
    foreign = [k for k in keys if not GENERATED_KEYS.fullmatch(k)]
    return check(not problems and not foreign and not plain,
                 f"{len(keys)} private key file(s), {len(foreign)} not generated on the target"
                 + (f" ({', '.join(foreign)})" if foreign else "") + f"; password found in {len(plain)} file(s)"
                 + (f" ({', '.join(plain)})" if plain else "")
                 + (f"; {len(key_vanished) + len(password_vanished)} file(s) vanished during the scans"
                    if key_vanished or password_vanished else "")
                 + "".join(f"; {p}" for p in problems))


def answer_secrets_check(answer_text, password):
    """The answer (as embedded in the ISO) holds neither the plain password nor a private key."""
    found = [what for what, hit in (("the plain password", password and password in answer_text),
                                    ("a private key", re.search(KEY_ARMOUR, answer_text))) if hit]
    return check(not found, "answer holds " + (", ".join(found) if found else "neither the password nor a private key"))


DIGEST = re.compile(r"[0-9a-f]{64}")


def host_key_check(network_key, disk_keys):
    """The Ed25519 host key the installed system shows on the network is the one read from its disk with the machine
    off: two independent channels agree, only then is it pinned."""
    wanted = " ".join((network_key or "").split()[:2])
    found = [" ".join(k.split()[:2]) for k in disk_keys or [] if k.startswith("ssh-ed25519 ")]
    if not wanted.startswith("ssh-ed25519 "):
        return check(False, "no Ed25519 host key on the network")
    if not found:
        return check(False, "no Ed25519 host key read from the disk")
    return check(found == [wanted], f"network {fingerprint(wanted)}, disk {', '.join(fingerprint(k) for k in found)}")


def login_screen_check(issue_text, pinned_key):
    """The first-boot script put the pinned key's fingerprint on the console's login screen (its /etc/issue.d file, as
    read from the disk: the screen itself is not seen on a VM)."""
    wanted = fingerprint(pinned_key) if (pinned_key or "").startswith("ssh-") else None
    listed = re.findall(r"SHA256:[A-Za-z0-9+/]{43}", issue_text or "")
    return check(wanted is not None and wanted in listed,
                 f"{len(listed)} fingerprint(s) on the login screen, the pinned key's {'among them' if wanted in listed else 'NOT'}")


def once_check(first_done, later_done):
    """The first-boot script ran once: its `done` mark after the first boot (read from the disk) is the same after a
    second boot (read over SSH)."""
    first, later = (first_done or "").strip(), (later_done or "").strip()
    return check(bool(first) and first == later, f"done {first or 'missing'} after the first boot, "
                                                 f"{later or 'missing'} after the second")


def boots_clean_check(hostname_text, name, state_text):
    """The Debian system on the first disk still boots, answers as itself and is `running` after the installation
    (`systemctl is-system-running`; `degraded`, a unit failed, does not pass: review 2, finding 8)."""
    seen, state = (hostname_text or "").strip(), (state_text or "").strip() or "unknown"
    return check(seen == name and state == "running", f"hostname {seen!r} (wanted {name!r}), system {state}")


def blank_check(digest, size):
    """The target's first `size` bytes are zeros, as an empty disk's (review 2, finding 8)."""
    zeros = hashlib.sha256(bytes(size)).hexdigest()
    return check(digest == zeros, f"the target's first {size // 1024 ** 2} MiB "
                                  + ("are zeros" if digest == zeros else f"are not blank ({str(digest)[:16]}…)"))


def bound_check(install_seconds, bound):
    """A negative run's bound proves something only if the real installation powered off within it."""
    if install_seconds is None:
        return check(False, f"the installation's duration is unknown: a wait of {bound} s proves nothing")
    return check(install_seconds < bound, f"the installation powered off after {install_seconds} s; a negative run "
                                          f"waits {bound} s")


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


# ── Scripts run in the validation machine's Debian system (root, from the run's SSH) ─────────────────────────────
# Disks by udev identity only (QEMU names a SCSI disk without a serial after its drive), their size checked, never
# the system's own disk (scsi0).

EXCLUDED_DISK = r"""set -euo pipefail
disk="$1"; size="$2"
case "$disk" in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi[1-7]) ;; *) echo "refused: $disk" >&2; exit 2 ;; esac
test -b "$disk"
test "$(blockdev --getsize64 "$disk")" = "$size" || { echo "refused: $disk is not $size bytes" >&2; exit 2; }
test -z "$(lsblk -nro MOUNTPOINTS "$disk" | tr -d '\n')" || { echo "refused: $disk is in use" >&2; exit 2; }
mkfs.ext4 -q -F -L DOKUKEEP "$disk"
mount "$disk" /mnt
echo "a disk the installation must leave alone (doku validation)" > /mnt/keep-marker
umount /mnt
sync
echo "excluded disk ready"
"""

# The installed system read with it powered off, from the Debian system: the root volume of the target's `pve`
# group mounted read-only without replaying its journal (noload: nothing written), its SSH host keys and the
# first-boot report printed between markers, then unmounted and the group deactivated again. Only a `pve` group
# whose every physical volume is on the target is read.
INSTALLED_MARK = "DOKU-INSTALLED"
READ_INSTALLED = r"""set -euo pipefail
disk="$1"
case "$disk" in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi[1-7]) ;; *) echo "refused: $disk" >&2; exit 2 ;; esac
target="$(readlink -f "$disk")"
export DEBIAN_FRONTEND=noninteractive
command -v lvs >/dev/null || apt-get install -y -q --no-install-recommends lvm2 >/dev/null
udevadm settle
pvs="$(pvs --noheadings -o pv_name -S vg_name=pve | tr -d ' ')"
test -n "$pvs" || { echo "refused: no volume group pve" >&2; exit 2; }
for pv in $pvs; do
  case "$(readlink -f "$pv")" in "$target"[0-9]*) ;; *) echo "refused: pve has $pv, not on $disk" >&2; exit 2 ;; esac
done
mkdir -p /mnt/installed
cleanup() { umount /mnt/installed 2>/dev/null || true; vgchange -q -an pve >/dev/null || true; }
trap cleanup EXIT
lvchange -q -ay pve/root
mount -o ro,noload /dev/pve/root /mnt/installed
echo DOKU-INSTALLED-KEYS
cat /mnt/installed/etc/ssh/ssh_host_*_key.pub
for name in status done cluster host-keys hostname; do
  echo "DOKU-INSTALLED-REPORT $name"
  cat "/mnt/installed/root/doku-install-report/$name" 2>/dev/null || true
done
echo "DOKU-INSTALLED-REPORT issue"
cat /mnt/installed/etc/issue.d/ssh-host-keys.issue 2>/dev/null || true
echo DOKU-INSTALLED-END
"""


def installed_of(text):
    """What READ_INSTALLED printed: {"keys": [public key lines], "report": {name: text}}; None without its end mark."""
    lines = (text or "").split("\n")
    if f"{INSTALLED_MARK}-KEYS" not in lines or f"{INSTALLED_MARK}-END" not in lines:
        return None
    found, current = {"keys": [], "report": {}}, None
    for line in lines[lines.index(f"{INSTALLED_MARK}-KEYS") + 1:lines.index(f"{INSTALLED_MARK}-END")]:
        if line.startswith(f"{INSTALLED_MARK}-REPORT "):
            current = line.split(" ", 1)[1]
            found["report"][current] = ""
        elif current is None:
            if line.strip():
                found["keys"].append(line.strip())
        else:
            found["report"][current] += line + "\n"
    return found


# ── The step 1 review's assumptions (comment 4670) ───────────────────────────────────────────────────────────────

# The two-disk ZFS mirror of the storage-protection runs (#1236 increment 2): in the validation run's settings only,
# never among the site's deployment profiles, until a machine's plan confirms a layout (the lead, comment 5322). The
# site's `validation` profile with the mirror's storage.
MIRROR_PROFILE = "validation-mirror-zfs"


def validation_profiles(settings):
    """The site's deployment profiles plus the validation mirror (checked as any profile): what the run plans with."""
    base = settings["deployment_profiles"]["validation"]
    mirror = {**{k: v for k, v in base.items() if k not in ("lvm", "zfs", "description")},
              "description": "the storage-protection runs' two-disk ZFS mirror (#1236); validation only",
              "disks": 2, "filesystem": "zfs", "zfs": {"raid": "raid1"}}
    if MIRROR_PROFILE in settings["deployment_profiles"]:
        raise Refused(f"{MIRROR_PROFILE}: a validation profile, never one of the site's deployment profiles")
    return answer.check_profiles({**settings["deployment_profiles"], MIRROR_PROFILE: mirror})


ASSUMPTIONS = [
    {"id": 1, "text": "a disk filter with no match stops before any write, the machine stays on the error",
     "checks": ["negative.absent-disk.no_power_off", "negative.absent-disk.screen", "negative.absent-disk.target_unchanged",
                "negative.absent-disk.os_unchanged", "negative.absent-disk.excluded_unchanged"],
     "confirm": "the screenshots"},
    {"id": 2, "text": "a wrong MAC stops before partitioning",
     "checks": ["negative.other-card.no_power_off", "negative.other-card.screen", "negative.other-card.target_unchanged",
                "negative.other-card.os_unchanged", "negative.other-card.excluded_unchanged"],
     "confirm": "the screenshots"},
    {"id": 3, "text": "the installation stick is never a candidate disk",
     "checks": [], "not_provable": "in the two-stick run the ISO is a CD-ROM, which the disk filter never sees; a USB "
                                   "stick needs a physical machine"},
    {"id": 4, "text": "ID_SERIAL is the same in the discovery system and the installer",
     "checks": ["install.powered_off", "install.target_written", "install.excluded_unchanged", "install.os_unchanged"]},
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
     "checks": ["installed.first_boot", "installed.first_boot_once", "installed.login_screen"],
     "partly": "the login screen's file is read from the disk; the screen itself is not seen on a VM"},
    {"id": 10, "text": "power-off after a successful installation; ID_NET_NAME_MAC exists for the VM's card",
     "checks": ["install.powered_off", "installed.address"]},
]


# In the single-stick run the stick is a disk the installer sees (#1236 run 3, comment 5284): assumption 3 has checks
# there. The planned target written and the same stick booting its live system afterwards show the installer did not
# take it; a QEMU USB disk is not a real stick on a real machine.
SINGLE_STICK = {3: {"checks": ["install.target_written", "stick.default.live_reached"],
                    "partly": "the stick is a QEMU USB disk the installer sees: it wrote the planned target and the stick "
                              "boots its live system afterwards; a real stick on a real machine is not proven"}}


def assumptions(results, single_stick=False):
    """Each assumption with the outcome of its checks: proven, failed, partly, not run, or not provable. single_stick:
    the single-stick run's mapping (SINGLE_STICK), where the stick is a disk the installer sees."""
    out = []
    for item in ASSUMPTIONS:
        if single_stick and item["id"] in SINGLE_STICK:
            item = {"id": item["id"], "text": item["text"], **SINGLE_STICK[item["id"]]}
        outcomes = [results.get(c, {}).get("ok") if c in results else None for c in item["checks"]]
        if not item["checks"]:
            state = "not provable on a VM"
        elif any(o is False for o in outcomes):
            state = "failed"
        elif any(o is None for o in outcomes):
            state = "not run"
        elif item.get("confirm"):
            # The machine stayed on and wrote nothing, but only its screen shows that it stayed on the installer's own
            # error (review 2, finding 1): a person reads it.
            state = f"to be confirmed on {item['confirm']}"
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
    evidence = result.get("evidence") or {}
    if evidence:
        lines += ["", "Screens to read (assumptions 1 and 2: each must show the installer's own error for its case): "
                  + "; ".join(f"{case}: `{shot}`" for case, shot in sorted(evidence.items()))]
    lines += ["", "| # | Assumption | State | Note |", "|---|---|---|---|"]
    for item in result.get("assumptions") or assumptions(checks):  # the run's own mapping when it recorded one
        lines.append(f"| {item['id']} | {item['assumption']} | {item['state']} | {item['note'] or ''} |")
    if result.get("error"):
        lines += ["", f"Stopped: {result['error']}"]
    return "\n".join(lines) + "\n"
