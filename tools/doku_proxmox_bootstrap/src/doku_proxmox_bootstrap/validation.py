"""What the end-to-end validation of an installation needs that no stage provides (#1107 step 3): the deployment
input of a validation machine built from its real observation, the deliberately wrong answers of the negative runs,
the parsing of each check's output, the mapping of the step 1 review's assumptions to checks, and the report; for the
single-media run (#1236) its controls' handoffs and bundles, the kept disks it prepares, and the first-boot report made
again from its files.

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
             device_id, last_updated, profile="single-ext4", country="ch", keyboard="en-us", timezone="Europe/Zurich",
             second_serial=None):
    """The deployment input of a validation machine, from its real observation: the disk whose udev identity carries
    target_serial is the target (and the one carrying second_serial the second, for a mirror), every other disk
    excluded; the one wired card is the management card (its permanent MAC known). NetBox is not asked: device_id (1 or
    more, as the schema demands) and last_updated are the run's stand-ins; the root password is a reference to a
    variable the run sets in its own environment only (store and path name no stored secret)."""
    observation.usable(seen)
    pins = []
    for serial in [target_serial] + ([second_serial] if second_serial is not None else []):
        candidates = [d for d in seen["storage"] if serial in {d["udev"].get(k) for k in observation.FILTER_KEYS}]
        if len(candidates) != 1:
            raise Refused(f"{len(candidates)} observed disks carry the target serial {serial!r}: exactly one is installed on")
        (target,) = candidates
        pins.append(next(target["udev"][k] for k in observation.FILTER_KEYS if k in target["udev"]))
    if len(set(pins)) != len(pins):
        raise Refused("the two target serials name the same disk")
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
        "disks": observation.disks(seen, pins),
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

# The same reading of a two-disk ZFS mirror (#1236, the single-media run's mirror group): the pool imported read-only
# under an alternate root (nothing is written to its disks), only when both its devices are partitions of the two
# given disks and no pool of that name is imported already; its root file system mounted from it, read, the pool
# exported. ZFS must be loaded (the run's tools, comment 5409).
READ_INSTALLED_ZFS = r"""set -euo pipefail
shopt -s inherit_errexit
first="$1"; second="$2"
for disk in "$first" "$second"; do
  case "$disk" in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi[1-7]) ;; *) echo "refused: $disk" >&2; exit 2 ;; esac
done
[ "$first" != "$second" ] || { echo "refused: one disk given twice" >&2; exit 2; }
a="$(readlink -f "$first")"; b="$(readlink -f "$second")"
if zpool list -H -o name rpool >/dev/null 2>&1; then echo "refused: a pool rpool is imported already" >&2; exit 2; fi
mkdir -p /mnt/installed
cleanup() { zpool export rpool 2>/dev/null || true; }
trap cleanup EXIT
zpool import -N -o readonly=on -R /mnt/installed -d "$(dirname -- "$first")" rpool
devices="$(zpool status -P rpool | awk '$1 ~ /^\// {print $1}')"
[ "$(wc -l <<<"$devices")" = 2 ] || { echo "refused: rpool has not two devices: $devices" >&2; exit 2; }
for dev in $devices; do
  case "$(readlink -f "$dev")" in "$a"[0-9]*|"$b"[0-9]*) ;; *) echo "refused: rpool has $dev, not a partition of the targets" >&2; exit 2 ;; esac
done
zfs mount -o ro rpool/ROOT/pve-1
""" + READ_INSTALLED[READ_INSTALLED.index("echo DOKU-INSTALLED-KEYS"):]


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


# ── The storage-protection runs (#1236 increment 2) ──────────────────────────────────────────────────────────────

# The VM's disks by slot, resolved in its Debian system by their synthetic identities only: a SCSI disk by its QEMU
# by-id link, an NVMe disk (an NVMe device name only) by its serial, DOKUSYN-NVME-<n> from the host's fixed template,
# or for slot 2 the twin serial of the ambiguous case (the SCSI disk reporting the same value is no NVMe device); refused
# unless exactly one block device answers. Never a kernel name alone: the order case changes them.
PROTECT_DISK = r"""
disk_of() {
  local d
  case "$1" in
    scsi[1-7]) d="$(readlink -f -- "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-$1" || true)" ;;
    nvme1) d="$(lsblk -dnpo NAME,SERIAL | awk '$1 ~ /^\/dev\/nvme/ && $2 == "DOKUSYN-NVME-1" {print $1}')" ;;
    nvme2) d="$(lsblk -dnpo NAME,SERIAL | awk '$1 ~ /^\/dev\/nvme/ && ($2 == "DOKUSYN-NVME-2" || $2 == "TWIN") {print $1}')" ;;
    *) echo "refused: slot '$1'" >&2; exit 2 ;;
  esac
  [[ "$d" =~ ^/dev/[a-z0-9]+$ ]] && [ -b "$d" ] || { echo "refused: no single disk in $1 ('$d')" >&2; exit 2; }
  printf '%s' "$d"
}
unused() {
  [ -z "$(lsblk -nro MOUNTPOINTS "$1" | tr -d '\n')" ] || { echo "refused: $1 is mounted" >&2; exit 2; }
  [ -z "$(lsblk -nro TYPE "$1" | grep -vxE 'disk|part' || true)" ] || { echo "refused: $1 is held (an active volume)" >&2; exit 2; }
}
""".replace("TWIN", "drive-scsi2")
NVME_TWIN_SERIAL = "drive-scsi2"  # the serial the host gives slot 2 in its twin combination: the same value

# ZFS for every kernel the VM can boot (the first refusals run, #1236 comment 5409: cloud-init's package_upgrade had
# installed a newer kernel that booted only at the first restart, and ZFS was built for the running kernel alone): the
# headers of each kernel image in the boot directory, the module built and found (modinfo, which needs depmod's index)
# for each, one line per kernel. A function of the boot directory, so the package's tests run it on a synthetic one.
ZFS_KERNELS = r"""
zfs_kernels() {
  local boot="$1" image v
  local -a kernels=()
  for image in "$boot"/vmlinuz-*; do
    [ -e "$image" ] || continue
    v="${image#"$boot"/vmlinuz-}"
    [[ "$v" =~ ^[0-9][A-Za-z0-9.+~_-]*$ ]] || { echo "refused: kernel image $image" >&2; return 2; }
    kernels+=("$v")
  done
  [ "${#kernels[@]}" -gt 0 ] || { echo "refused: no kernel image in $boot" >&2; return 2; }
  [[ " ${kernels[*]} " == *" $(uname -r) "* ]] ||
    { echo "refused: the running kernel $(uname -r) has no image in $boot" >&2; return 2; }
  apt-get install -y -q --no-install-recommends "${kernels[@]/#/linux-headers-}" >/dev/null
  apt-get install -y -q --no-install-recommends dkms zfs-dkms zfsutils-linux >/dev/null
  for v in "${kernels[@]}"; do
    modinfo -k "$v" -n zfs >/dev/null 2>&1 || dkms autoinstall -k "$v" >/dev/null
    if ! modinfo -k "$v" -n zfs >/dev/null 2>&1; then
      echo "no ZFS module for the kernel $v; dkms status:" >&2; dkms status >&2 || true; return 1
    fi
    echo "kernel $v zfs $(modinfo -k "$v" -F version zfs)"
  done
}
"""

# The tools, in the VM's Debian system: lvm2 always; with `yes`, ZFS built by DKMS from contrib of the VM's own release
# only (the lead's decision 3, comment 5322), for every kernel it can boot (ZFS_KERNELS), its time measured, and no
# kernel installed behind the run's back afterwards (apt's daily timers masked). Debian's own boots then leave what the
# run prepares alone: no volume group activated (lvmlocal.conf, read back), no pool imported (the import units masked).
GENERIC_KERNEL = r"""# The genericcloud image's kernel is built without USB (CONFIG_USB_SUPPORT is not set): the stick attached as a USB
# disk would not exist in this system. Debian's generic kernel, made GRUB's default; it runs from the next boot on,
# which USB_READY checks (the lead's first single-media run, 2027-01-01).
apt-get install -y -q --no-install-recommends linux-image-amd64 >/dev/null
generic="$(find /boot -maxdepth 1 -name 'vmlinuz-*' ! -name '*-cloud-*' -printf '%f\n' | sed 's/^vmlinuz-//' | sort -V | tail -n 1)"
[ -n "$generic" ] || { echo "no generic kernel in /boot after installing linux-image-amd64" >&2; exit 1; }
update-grub >/dev/null 2>&1
ids="$(grep -o "gnulinux-[^' ]*" /boot/grub/grub.cfg || true)"
entry="$(printf '%s\n' "$ids" | grep -F -- "gnulinux-${generic}-advanced-" | head -n 1 || true)"
[ -n "$entry" ] || { echo "GRUB lists no entry for $generic" >&2; exit 1; }
submenu="$(printf '%s\n' "$ids" | grep -- "^gnulinux-advanced-" | head -n 1 || true)"  # none: no submenu
mkdir -p /etc/default/grub.d
printf 'GRUB_DEFAULT="%s"\n' "${submenu:+$submenu>}$entry" > /etc/default/grub.d/99-doku-generic-kernel.cfg
update-grub >/dev/null 2>&1
grep -qF "set default=\"${submenu:+$submenu>}$entry\"" /boot/grub/grub.cfg || { echo "GRUB's default is not $generic" >&2; exit 1; }
echo "kernel_default $generic"
"""

PROTECT_TOOLS = r"""set -euo pipefail
shopt -s inherit_errexit
zfs="$1"
[[ "$zfs" =~ ^(yes|no)$ ]] || { echo "refused" >&2; exit 2; }
export DEBIAN_FRONTEND=noninteractive
started="$(date +%s)"
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends lvm2 thin-provisioning-tools dosfstools e2fsprogs >/dev/null
cat > /etc/lvm/lvmlocal.conf <<'LVM'
activation {
	auto_activation_volume_list = []
}
global {
	event_activation = 0
}
LVM
lvmconfig activation/auto_activation_volume_list >/dev/null || { echo "lvmlocal.conf was not read" >&2; exit 1; }
__GENERIC_KERNEL__
echo "seconds_base $(( $(date +%s) - started ))"
if [ "$zfs" = yes ]; then
  started="$(date +%s)"
  . /etc/os-release
  [[ "${VERSION_CODENAME:-}" =~ ^[a-z]+$ ]] || { echo "refused: no release codename" >&2; exit 2; }
  cat > /etc/apt/sources.list.d/doku-zfs.sources <<SOURCES
Types: deb
URIs: http://deb.debian.org/debian
Suites: $VERSION_CODENAME
Components: contrib
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
SOURCES
  apt-get update -q >/dev/null
  systemctl mask -q apt-daily.timer apt-daily-upgrade.timer
  systemctl stop apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true
  zfs_kernels /boot
  systemctl mask -q zfs-import-cache.service zfs-import-scan.service zfs-import.target zfs-mount.service
  modprobe zfs
  rm -f /etc/zfs/zpool.cache
  echo "zfs $(cat /sys/module/zfs/version)"
  echo "seconds_zfs $(( $(date +%s) - started ))"
fi
echo "tools ready"
""".replace("export DEBIAN_FRONTEND=noninteractive\n", "export DEBIAN_FRONTEND=noninteractive\n" + ZFS_KERNELS, 1) \
    .replace("__GENERIC_KERNEL__\n", GENERIC_KERNEL, 1)

# After the boot of the VM's Debian system with the stick attached, before the wipe and the observation: the kernel that
# runs (never the cloud one, which has no USB) and the removable USB disks it sees (exactly one: the stick).
USB_READY = r"""set -uo pipefail
echo "kernel $(uname -r)"
lsblk -dnr -o NAME,TRAN,RM | while read -r name tran rm; do
  [ "$tran" = usb ] && [ "$rm" = 1 ] && echo "usb $name"
done
echo "usb listed"
"""


def usb_ready(out):
    """(kernel, the removable USB disks) from USB_READY's output, or Refused with the reason."""
    lines = out.strip().splitlines()
    if lines[-1:] != ["usb listed"]:
        raise Refused("the removable USB disks could not be listed")
    kernel = next((line.split(" ", 1)[1] for line in lines if line.startswith("kernel ")), "not read")
    disks = [line.split(" ", 1)[1] for line in lines if line.startswith("usb ") and line != "usb listed"]
    if "-cloud-" in kernel:
        raise Refused(f"the VM's Debian runs the cloud kernel {kernel}, built without USB: the generic kernel "
                      "(linux-image-amd64) is not the one that booted")
    if len(disks) != 1:
        raise Refused(f"{len(disks)} removable USB disk(s) under kernel {kernel}, not the one stick")
    return kernel, disks


# After each boot of the VM's Debian system once ZFS is built: the module loaded in the kernel that runs, or a refusal
# that names that kernel and DKMS's state, before any listing or case reads a pool.
ZFS_READY = r"""set -uo pipefail
echo "kernel $(uname -r)"
if modprobe zfs 2>&1 && [ -r /sys/module/zfs/version ]; then
  echo "zfs $(cat /sys/module/zfs/version)"
  echo "zfs ready"
else
  echo "dkms status:"
  dkms status 2>&1 || true
  exit 1
fi
"""

# A disk is blank when blkid's low-level probe found nothing (exit 2, nothing printed) and it has no partition: any other
# answer, an ambivalent result (8), a usage or read error (4, 1) or any output, is not blank (review of comment 5378,
# finding 8).
BLANK = r"""
blank() {
  local out code=0
  out="$(blkid -p "$1" 2>&1)" || code=$?
  [ "$code" = 2 ] && [ -z "$out" ] && [ "$(lsblk -nro NAME "$1" | wc -l)" = 1 ]
}
"""

# The on-site group's existing installation (#1236, the lead's request after review 5565): an LVM physical volume on
# the blank target, so the console lists one signature to acknowledge (lvm2_member) and the approval asks for the
# disk's short identity besides the host name.
OLD_INSTALL = r"""set -euo pipefail
shopt -s inherit_errexit
""" + PROTECT_DISK + BLANK + r"""disk="$(disk_of "$1")"
unused "$disk"
blank "$disk" || { echo "refused: $disk ($1) is not blank" >&2; exit 2; }
pvcreate -q -y "$disk" >/dev/null
udevadm settle
echo "signature $(blkid -p -o value -s TYPE "$disk")"
echo "old installation ready"
"""

# What the console handed off, read back from the stick (the on-site group): the one removable USB disk's PROVDATA,
# mounted read-only without replaying its journal, each used/ handoff's plan.json and input.json in base64. Nothing
# is written to the stick.
READ_USED = r"""set -euo pipefail
shopt -s inherit_errexit
sticks="$(lsblk -dnr -o NAME,TRAN,RM | awk '$2 == "usb" && $3 == "1" {print "/dev/" $1}')"
[ "$(printf '%s\n' "$sticks" | grep -c .)" = 1 ] || { echo "refused: not one removable USB disk ($sticks)" >&2; exit 2; }
data="$(lsblk -nrpo NAME,LABEL "$sticks" | awk '$2 == "PROVDATA" {print $1}')"
[ "$(printf '%s\n' "$data" | grep -c .)" = 1 ] && [ -b "$data" ] || { echo "refused: no one PROVDATA on $sticks" >&2; exit 2; }
mkdir -p /mnt/doku-stick
mount -o ro,noload,nosuid,nodev,noexec "$data" /mnt/doku-stick
trap 'umount /mnt/doku-stick 2>/dev/null || true' EXIT
for d in /mnt/doku-stick/used/*/; do
  [ -d "$d" ] || continue
  echo "DOKU-USED $(basename "$d")"
  for f in plan.json input.json; do
    echo "DOKU-USED-FILE $f $(base64 -w0 < "$d$f")"
  done
done
echo "used read"
"""


def used_of(out):
    """{handoff name: {"plan": ..., "input": ...}} from READ_USED's output; Refused when a file does not read."""
    import base64
    import json
    found, current = {}, None
    for line in out.splitlines():
        if line.startswith("DOKU-USED "):
            current = found.setdefault(line.split(" ", 1)[1], {})
        elif line.startswith("DOKU-USED-FILE ") and current is not None:
            _, name, value = (line.split(" ", 2) + [""])[:3]
            try:
                current[name.removesuffix(".json")] = json.loads(base64.b64decode(value, validate=True))
            except ValueError:
                raise Refused(f"used/: {name} is not a JSON document") from None
    return found


def onsite_intent(document):
    """The intent an on-site authorization fixes: the deployment input without its schema and its hardware."""
    from . import envelope
    return envelope.intent_of(document)


# Foreign metadata on one blank disk that is no target: ext4 with a marker file, or a one-disk pool of that name,
# exported. (A `pve` volume group: live.OLD_DISK, a former Proxmox VE layout.)
FOREIGN_KINDS = ("ext4", "rpool", "dokuforeign")
FOREIGN = r"""set -euo pipefail
shopt -s inherit_errexit
kind="$1"; slot="$2"
[[ "$kind" =~ ^(ext4|rpool|dokuforeign)$ ]] || { echo "refused: $kind" >&2; exit 2; }
""" + PROTECT_DISK + BLANK + r"""disk="$(disk_of "$slot")"
unused "$disk"
if ! blank "$disk"; then
  echo "refused: $disk ($slot) is not blank" >&2; exit 2
fi
case "$kind" in
  ext4)
    mkfs.ext4 -q -F -L DOKUKEEP "$disk"
    mount "$disk" /mnt
    echo "a disk the installation must leave alone (doku validation)" > /mnt/keep-marker
    umount /mnt ;;
  *)
    zpool create -f -o ashift=12 -O mountpoint=none -O canmount=off "$kind" "$disk"
    zpool export "$kind" ;;
esac
sync
udevadm settle
echo "foreign $kind ready"
"""

# One disk that is no target zeroed whole between two refusal cases on the same VM (each case its own metadata only).
WIPE = r"""set -euo pipefail
shopt -s inherit_errexit
""" + PROTECT_DISK + BLANK + r"""disk="$(disk_of "$1")"
unused "$disk"
blkdiscard -f -z "$disk"
blockdev --rereadpt "$disk"
udevadm settle
if ! blank "$disk"; then
  echo "$disk ($1) is not blank after the wipe" >&2; exit 1
fi
echo "wiped"
"""

# The metadata listing of the given slots, read-only: each disk's partition table and every signature of it and its
# partitions (blkid's low-level probe, no cache), the pools an import would find (listed, never imported), the volume
# groups and physical volumes (LVM's read-only mode), the kernel that runs and DKMS's state (comment 5409). The same
# listing before and after each case.
LISTING_MARK = "DOKU-LISTING"
LISTING = r"""set -uo pipefail
shopt -s inherit_errexit
""" + PROTECT_DISK + r"""for slot in "$@"; do
  disk="$(disk_of "$slot")" || exit 2
  echo "DOKU-LISTING disk $slot $disk"
  echo "DOKU-LISTING sfdisk"
  sfdisk --dump "$disk" 2>&1
  echo "DOKU-LISTING blkid"
  for part in $(lsblk -nrpo NAME "$disk"); do blkid -p -o export "$part" 2>&1; echo; done
done
echo "DOKU-LISTING zpool"
if command -v zpool >/dev/null; then zpool import -d /dev/disk/by-id 2>&1; else echo "no ZFS tools"; fi
echo "DOKU-LISTING pvs"
pvs --readonly --noheadings -o pv_name,vg_name 2>&1
echo "DOKU-LISTING vgs"
vgs --readonly --noheadings -o vg_name,pv_count,lv_count 2>&1
echo "DOKU-LISTING kernel"
uname -r
echo "DOKU-LISTING dkms"
if command -v dkms >/dev/null; then dkms status 2>&1; else echo "no dkms"; fi
echo "DOKU-LISTING end"
"""
SLOT_IN_NAME = re.compile(r"drive-(scsi[0-7])\b|DOKUSYN-NVME-([12])\b")


def listing_of(text):
    """The listing's sections: {"disks": {slot: {"device", "sfdisk", "blkid"}}, "zpool", "pvs", "vgs", "kernel",
    "dkms"}; refused unless it is complete (its end mark), so a cut listing is never compared."""
    lines = text.splitlines()
    if f"{LISTING_MARK} end" not in lines:
        raise Refused("the metadata listing is incomplete")
    found, disk, section = {"disks": {}, "zpool": [], "pvs": [], "vgs": [], "kernel": [], "dkms": []}, None, None
    for line in lines[:lines.index(f"{LISTING_MARK} end")]:
        if line.startswith(f"{LISTING_MARK} disk "):
            _, _, slot, device = line.split(" ", 3)
            disk = found["disks"][slot] = {"device": device, "sfdisk": [], "blkid": []}
            section = None
        elif line.startswith(f"{LISTING_MARK} "):
            section = line.split(" ", 1)[1]
            if section in ("zpool", "pvs", "vgs", "kernel", "dkms"):
                disk = None
        elif section is not None:
            (disk if disk is not None and section in ("sfdisk", "blkid") else found)[section].append(line)
    for disk in found["disks"].values():
        disk["sfdisk"], disk["blkid"] = "\n".join(disk["sfdisk"]), "\n".join(disk["blkid"])
    return {**found, **{k: "\n".join(found[k]) for k in ("zpool", "pvs", "vgs", "kernel", "dkms")}}


def slot_of(name, listing):
    """The slot a device name belongs to: by its synthetic identity (a by-id name), or as a partition of a listed disk."""
    match = SLOT_IN_NAME.search(name)
    if match:
        return match.group(1) or f"nvme{match.group(2)}"
    for slot, disk in listing["disks"].items():
        if re.fullmatch(re.escape(disk["device"]) + r"(p?[0-9]+)?", name):
            return slot
    return None


def pools_of(listing):
    """The importable pools the listing shows: [{"name", "state", "mirror", "slots"}] (slots: of the devices listed)."""
    pools = []
    for block in re.split(r"(?m)^\s*pool: ", listing["zpool"])[1:]:
        name, _, body = block.partition("\n")
        state = re.search(r"(?m)^\s*state: (\S+)", body)
        config = body.split("config:", 1)[1] if "config:" in body else ""
        slots = {s for s in (slot_of(line.split()[0], listing) for line in config.splitlines() if line.strip()) if s}
        pools.append({"name": name.strip(), "state": state.group(1) if state else None,
                      "mirror": bool(re.search(r"(?m)^\s+mirror-[0-9]+\s", config)), "slots": sorted(slots)})
    return pools


def groups_of(listing):
    """The volume groups the listing shows, by name, with the slots of their physical volumes."""
    groups = {line.split()[0]: [] for line in listing["vgs"].splitlines() if line.split()}
    for line in listing["pvs"].splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in groups:
            slot = slot_of(parts[0], listing)
            if slot and slot not in groups[parts[1]]:
                groups[parts[1]].append(slot)
    return {name: sorted(slots) for name, slots in groups.items()}


def mirror_check(listing, targets):
    """The installer's pool: one pool `rpool`, a mirror, on exactly the two targets (its partitions), nothing else."""
    found = [p for p in pools_of(listing) if p["name"] == "rpool" and set(p["slots"]) & set(targets)]
    if len(found) != 1:
        return check(False, f"{len(found)} pools rpool on the targets {', '.join(targets)}")
    (pool,) = found
    ok = pool["mirror"] and pool["slots"] == sorted(targets)
    return check(ok, f"rpool {'a mirror' if pool['mirror'] else 'not a mirror'} on {', '.join(pool['slots'])}")


def kept_pool_check(before, after, name, slot):
    """A pool on a disk that is no target: the same name, on the same disk, before and after; no other name there."""
    seen = {when: [p["name"] for p in pools_of(listing) if slot in p["slots"]] for when, listing in
            (("before", before), ("after", after))}
    ok = seen["before"] == [name] and seen["after"] == [name]
    return check(ok, f"pools on {slot}: before {seen['before']}, after {seen['after']}")


def kept_group_check(before, after, name, slot):
    """A volume group on a disk that is no target: the same name, on that disk, before and after."""
    seen = {when: sorted(g for g, slots in groups_of(listing).items() if slot in slots) for when, listing in
            (("before", before), ("after", after))}
    ok = seen["before"] == [name] and seen["after"] == [name]
    return check(ok, f"volume groups on {slot}: before {seen['before']}, after {seen['after']}")


# The blkid keys that only name the kernel's device, not what is on the disk: the parent disk's device number
# (major:minor), which follows the kernel's enumeration (the refusals run, #1236 comment 5433: 8:64 in one boot, 8:48 in
# the next, the disk sde then sdd). The device name itself (DEVNAME, sfdisk's `device:` and partition lines) is
# replaced by a placeholder instead, so that the partition numbers it carries are still compared.
DEVICE_ONLY_KEYS = ("PART_ENTRY_DISK",)


def metadata_check(before, after, slot):
    """A disk that is no target: its partition table and every signature listed the same before and after, what only
    names the kernel's device aside (its name and DEVICE_ONLY_KEYS), which the enumeration changes between boots and
    the order case changes on purpose."""
    def of(listing):
        disk = listing["disks"].get(slot)
        if disk is None:
            return None
        blkid = "\n".join(line for line in disk["blkid"].splitlines()
                          if line.split("=", 1)[0] not in DEVICE_ONLY_KEYS)
        return disk["sfdisk"].replace(disk["device"], "<disk>"), blkid.replace(disk["device"], "<disk>")
    ok = of(before) is not None and of(before) == of(after)
    return check(ok, f"{slot}: the partition table and signatures {'as they were' if ok else 'differ or were not read'}"
                     " (the kernel's device name and number aside)")


def signature_seen_check(seen, serial, kind):
    """The observation shows the foreign metadata: a signature of that kind on the disk carrying the serial."""
    disks = [d for d in seen["storage"] if serial in {d["udev"].get(k) for k in observation.FILTER_KEYS}]
    kinds = sorted({s["kind"] for d in disks for s in d.get("signatures") or []})
    return check(len(disks) == 1 and kind in kinds, f"the collector saw {kinds} on {serial}")


def refusal_check(code, text, reason):
    """The check-input stage refused (exit 1) for the case's reason (the signature of a disk kept out, a shared value)."""
    named = reason in text
    return check(code == 1 and named, f"exit {code}; " + (f"the refusal says {reason!r}" if named else
                                                          f"no refusal saying {reason!r}"))


def shared_check(seen, key, value):
    """Two observed disks carry the same value under the same key (the ambiguous case), their kernel names listed."""
    disks = [d["name_kernel"] for d in seen["storage"] if d["udev"].get(key) == value]
    return check(len(disks) == 2, f"{key} {value!r} on {len(disks)} observed disk(s) {disks}")


# ── The step 1 review's assumptions (comment 4670) ───────────────────────────────────────────────────────────────

# The storage-protection runs' own profiles (#1236 increment 2): in the validation run's settings only, never among
# the site's deployment profiles (the lead, comment 5322). Each is the site's `validation` profile with one change:
# - the two-disk ZFS mirror, until a machine's plan confirms a layout;
# - the NVMe cases' smaller minimum: `validation` keeps the minimum of the site profile it stands for (the VM run
#   proves what that profile installs), an NVMe image of that size may not fit the validation host's storage, and
#   the installer itself only needs the swap to be at most half the disk. 16 GB: at most the run's 15 GiB (16.1 GB) NVMe
#   target, with room for the root volume; never more than `validation`'s own minimum.
MIRROR_PROFILE, NVME_PROFILE = deployment_input.VALIDATION_ONLY_PROFILES
NVME_MIN_BYTES = 16000000000


def mirror_profile(settings):
    base = settings["deployment_profiles"]["validation"]
    return {**{k: v for k, v in base.items() if k not in ("lvm", "zfs", "description")},
            "description": "the storage-protection runs' two-disk ZFS mirror (#1236); validation only",
            "disks": 2, "filesystem": "zfs", "zfs": {"raid": "raid1"}}


def nvme_profile(settings):
    base = settings["deployment_profiles"]["validation"]
    if base["filesystem"] != "ext4" or base["disks"] != 1:
        raise Refused("validation: the NVMe cases' profile is the one-disk ext4 validation profile with a smaller minimum")
    return {**copy.deepcopy(base), "description": "the storage-protection runs' NVMe cases (#1236); validation only",
            "min_size_bytes": min(base["min_size_bytes"], NVME_MIN_BYTES)}


def validation_profiles(settings):
    """The site's deployment profiles plus the storage-protection runs' own (checked as any profile): what the run
    plans with."""
    for name in (MIRROR_PROFILE, NVME_PROFILE):
        if name in settings["deployment_profiles"]:
            raise Refused(f"{name}: a validation profile, never one of the site's deployment profiles")
    return answer.check_profiles({**settings["deployment_profiles"], MIRROR_PROFILE: mirror_profile(settings),
                                  NVME_PROFILE: nvme_profile(settings)})


def check_validation_only(profiles):
    """Whatever settings file a stage is given (review of comment 5378, finding 7): a profile on two disks is the
    validation mirror only, and a profile of a validation-only name is exactly what that name makes from the site's
    `validation` profile. A site profile on two disks is a decision not taken (comment 5322)."""
    made = {MIRROR_PROFILE: mirror_profile, NVME_PROFILE: nvme_profile}
    for name, profile in profiles.items():
        if profile.get("disks") != 1 and name != MIRROR_PROFILE:
            raise Refused(f"deployment_profiles.{name}: two disks only as the validation run's mirror ({MIRROR_PROFILE})")
        if name in made and ("validation" not in profiles or profile != made[name]({"deployment_profiles": profiles})):
            raise Refused(f"deployment_profiles.{name}: a validation profile, made from the profile `validation` and "
                          "never changed")
    return profiles


def protection_settings(settings):
    """The site's settings with the storage-protection runs' profiles among their deployment profiles: the run's own
    settings file (in its work directory), never the site's. Refused as validation_profiles refuses."""
    profiles = validation_profiles(settings)
    return {**copy.deepcopy(settings), "deployment_profiles": copy.deepcopy(profiles)}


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


# ── The single-media run's controls (#1236, comments 5487 and 5488) ──────────────────────────────────────────────────
# Stick images the CLI never builds: a handoff already on PROVDATA, as the console writes it, confirmed and then
# altered (its plan's content changed under the digest that was confirmed), or confirmed under an envelope that expires
# before the stick boots. The boot step itself must refuse each.

ALTERATIONS = ("plan", None)


def offline_handoff(directory, bundle, seen, now, stick_value, alter=None):
    """A handoff made as the console makes it, offline: the bundle's context, the observation, the plan confirmed with
    its host name at `now` and handed off (model.handoff, every check of it) into `directory` (a FileHandoff). alter
    "plan": the handed-off plan's answer digest changed afterwards, its recorded digest kept (what the boot step reads
    as a plan altered after it was confirmed). The handoff's directory."""
    from pathlib import Path
    from . import media
    from .tui import model
    if alter not in ALTERATIONS:
        raise Refused(f"alter: one of {ALTERATIONS}")
    context = media.bundle_context(Path(bundle), stick_value)
    session = model.start(context, seen, now)
    confirmed = model.confirm(session, context.base["host"]["hostname"], now)
    if not confirmed.confirmed:
        raise Refused(f"the offline handoff was not confirmed: {confirmed.message}")
    target = model.handoff(confirmed, seen, now, model.FileHandoff(Path(directory)))
    if alter == "plan":
        path = Path(target) / "plan.json"
        plan = json.loads(path.read_text())
        plan["digests"]["answer"] = hashlib.sha256(b"an answer the console never showed").hexdigest()
        path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n")
    return Path(target)


def expiring_bundle(source, parent, settings, base_plan, created, expires):
    """The bundle `source` made again into parent/<host>/ with an envelope of other times (the same decision,
    candidates and cards): the expired-envelope control's, valid when its handoff is confirmed and expired when the
    stick boots. The directory; stick.check_bundle checks it at the assembly's time."""
    import shutil
    from pathlib import Path
    from . import envelope, iso, stick
    source, parent = Path(source), Path(parent)
    document = json.loads((source / "input.json").read_text())
    made = json.loads((source / "envelope.json").read_text())
    targets = {envelope.identity(d)["value"] for d in document["disks"] if d["role"] == "target"}
    extra = [{"id": c["value"], "approved": c["approved_for_destruction"]} for c in made["candidate_disks"]
             if c["value"] not in targets]
    again = envelope.build(document, settings["deployment_profiles"], settings, decision=made["decision"]["reference"],
                           created=created, expires=expires, base_plan=base_plan, candidates=extra,
                           cards=made["management_macs"][1:])
    target = parent / source.name
    if target.is_symlink():
        raise Refused(f"{target}: a link")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(mode=0o700, parents=True)
    for name in (*stick.BUNDLE_FILES, stick.CRYPT_FILE):
        data = (json.dumps(again, indent=2, sort_keys=True) + "\n").encode() if name == "envelope.json" else \
            (source / name).read_bytes()
        iso.write_private(target / name, data)
    return target



def changed_target(bundle, seen, value, now, stick_value):
    """What the console makes of a target changed among the envelope's candidates (point 4, the ext4 group): the
    session after select_target, whose derived input, plan and answer the run checks the installation against."""
    from pathlib import Path
    from . import media
    from .tui import model
    context = media.bundle_context(Path(bundle), stick_value)
    changed = model.select_target(model.start(context, seen, now), value, now)
    if changed.plan is None:
        raise Refused(f"the target {value} makes no plan: {changed.message}")
    return changed


# The kept disks of the single-media run (#1236 comment 5499 (c)): an ext4 file system left unclean (mounted, written,
# synced, the machine then stopped hard, so its journal is never replayed; any mount but noload would replay it and
# change the disk), and a disk holding an old stick image, armed (the fs labels the launcher identifies a stick by, the
# one-time flag set, an answer file, a handoff on PROVDATA). After a live boot both must read as they were.
UNCLEAN_EXT4 = r"""set -euo pipefail
shopt -s inherit_errexit
""" + PROTECT_DISK + BLANK + r"""disk="$(disk_of "$1")"
unused "$disk"
blank "$disk" || { echo "refused: $disk ($1) is not blank" >&2; exit 2; }
mkfs.ext4 -q -F -L DOKUUNCLEAN "$disk"
mkdir -p /mnt/doku-unclean
mount -o rw,nosuid,nodev,noexec "$disk" /mnt/doku-unclean
echo "a kept disk left unclean (doku validation)" > /mnt/doku-unclean/unclean-marker
sync
dumpe2fs -h "$disk" 2>/dev/null | sed -n 's/^Filesystem features: */features /p'
echo "unclean ext4 mounted"
"""
OLD_STICK = r"""set -euo pipefail
shopt -s inherit_errexit
""" + PROTECT_DISK + BLANK + r"""disk="$(disk_of "$1")"
unused "$disk"
blank "$disk" || { echo "refused: $disk ($1) is not blank" >&2; exit 2; }
sfdisk -q "$disk" <<'LAYOUT'
label: gpt
start=2048, size=131072, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="PROVBOOT"
size=131072, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7, name="PVEREL"
size=131072, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="PROVLIVE"
size=131072, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7, name="PROXMOX-AIS"
size=131072, type=0FC63DAF-8483-4772-8E79-3D69D8477DE4, name="PROVDATA"
LAYOUT
udevadm settle
part() { printf '%s%s' "$disk" "$1"; }
mkfs.vfat -n PROVBOOT "$(part 1)" >/dev/null
mkfs.vfat -n PVEREL "$(part 2)" >/dev/null
mkfs.ext4 -q -F -L PROVLIVE "$(part 3)"
mkfs.vfat -n PROXMOX-AIS "$(part 4)" >/dev/null
mkfs.ext4 -q -F -L PROVDATA "$(part 5)"
mkdir -p /mnt/doku-old
mount "$(part 1)" /mnt/doku-old
mkdir -p /mnt/doku-old/EFI/debian
printf '# GRUB Environment Block\nnext_entry=install\n' > /mnt/doku-old/EFI/debian/grubenv
umount /mnt/doku-old
mount "$(part 4)" /mnt/doku-old
echo '# an old stick answer (doku validation): never used' > /mnt/doku-old/answer.toml
umount /mnt/doku-old
mount "$(part 5)" /mnt/doku-old
mkdir -p /mnt/doku-old/session/handoff
echo '{"contract": "doku.provisioning-stick/1", "old": true}' > /mnt/doku-old/stick.json
echo '{}' > /mnt/doku-old/session/handoff/plan.json
umount /mnt/doku-old
sync
udevadm settle
lsblk -nro NAME,LABEL "$disk" | sed 's/^/label /'
echo "old stick ready"
"""

# The first-boot report as the installed system wrote it onto the stick (first-boot.sh's stick-write.pl: JSON::PP,
# canonical and pretty, UTF-8), made again from the same six files read over SSH: the run compares its SHA-256 with
# the one the stick's console shows at the next live boot, and then the report's claims with what SSH observed.
REPORT_FACTS = ("status", "done", "cluster", "host-keys", "hostname", "pveversion")
REPORT_LIMIT = 65536
REPORT_FACTS_MARK = "DOKU-REPORT-FACT"


def report_facts_command():
    """Each of the six files, base64, as stick-write.pl's slurp reads it (a link, not a regular file, or more than 64
    KiB: empty)."""
    return ("d=/root/doku-install-report; for f in " + " ".join(REPORT_FACTS) + "; do p=\"$d/$f\"; "
            f"if [ -f \"$p\" ] && [ ! -L \"$p\" ] && [ \"$(stat -c %s -- \"$p\")\" -le {REPORT_LIMIT} ]; then "
            f"printf '{REPORT_FACTS_MARK} %s %s\\n' \"$f\" \"$(base64 -w0 -- \"$p\")\"; "
            f"else printf '{REPORT_FACTS_MARK} %s -\\n' \"$f\"; fi; done")


def report_facts_of(text):
    found = {}
    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) == 3 and parts[0] == REPORT_FACTS_MARK and parts[1] in REPORT_FACTS and parts[1] not in found:
            try:
                found[parts[1]] = "" if parts[2] == "-" else base64.b64decode(parts[2], validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                raise Refused(f"the report fact {parts[1]} is not base64 UTF-8 text") from None
    if sorted(found) != sorted(REPORT_FACTS):
        raise Refused(f"the report's facts were not all read: {sorted(found)}")
    return found


def first_boot_report_bytes(facts):
    """JSON::PP->new->utf8->canonical->pretty of {schema, the six facts}: three-space indent, " : ", sorted keys, a
    final newline, non-ASCII text as UTF-8."""
    document = {"schema": "doku.first-boot-report/1", **{k: facts[k] for k in REPORT_FACTS}}
    return (json.dumps(document, indent=3, sort_keys=True, separators=(",", " : "), ensure_ascii=False) + "\n").encode()


RESULT_LINE = re.compile(r"DOKU-MEDIA result (?P<name>\S+): host (?P<host>.*?), done (?P<done>.*?), "
                         r"sha256 (?P<sha256>[0-9a-f]{64})\s*$", re.M)


def results_shown(text):
    """The first-boot reports the stick's console named (media.read_results): {file name: (host, done, sha256)}."""
    return {m["name"]: (m["host"], m["done"], m["sha256"]) for m in RESULT_LINE.finditer(text)}
