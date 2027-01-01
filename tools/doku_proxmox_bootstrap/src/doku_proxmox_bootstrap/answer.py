"""The answer file of the Proxmox VE automated installer, rendered from a checked deployment input and a profile.

Keys in kebab-case (snake_case is deprecated since 9.0). The disk and the card are selected by one exact udev
property each (deployment_input.pin, ID_NET_NAME_MAC), never by a device name and never by a glob. What the installer
does with a filter is in the guide: zero matches stop it; several matches would not (ext4 takes the first, ZFS all),
which is why deployment_input refuses a value another disk shares and the target-side gate re-checks (#1107 step 3).
A ZFS mirror names its two disks by two different keys with filter-match any (deployment_input.filters, #1236); that
the installer then takes exactly those two is an assumption until the validation run shows it.

The password hash is SHA-512 crypt with a salt derived from the asset (salt()), so the same password on the same host
gives the same answer file, byte for byte, and the plan's digest holds from plan to iso.
"""
import base64
import hashlib
import re
import subprocess

from . import Refused
from .deployment_input import filters

FILESYSTEMS = ("ext4", "xfs", "zfs")
LVM_KEYS = {"swapsize", "maxroot", "maxvz", "minfree", "hdsize"}
ZFS_KEYS = {"raid", "ashift", "arc-max", "compress", "checksum", "copies", "hdsize"}
ZFS_RAID = {1: ("raid0",), 2: ("raid1",)}  # by the number of disks: one disk, or a two-disk mirror (#1236)
REBOOT_MODES = ("power-off", "reboot")
ORDERINGS = ("before-network", "network-online", "fully-up")
# Whether the host is to stay standalone or to become a cluster member (#1189): a deployment decision, independent of
# the hardware's management interface. Neither value makes the installation join anything: joining a cluster is a
# separate, approved operation, and nothing this package generates contains a cluster command.
CLUSTER = ("standalone", "member")
ROLE = re.compile(r"[a-z0-9][a-z0-9 ,;:()'/.-]{0,119}")
PROFILE_KEYS = {"description", "role", "cluster", "disks", "filesystem", "min_size_bytes", "lvm", "zfs", "reboot_mode",
                "first_boot_ordering"}
HASH = re.compile(r"\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}")
SAFE = re.compile(r'[^"\\\x00-\x1f\x7f]*')


def check_profiles(profiles):
    """The site's deployment profiles (what is installed and for what: the role, standalone or cluster member, the
    storage, power-off, first-boot ordering), refused when one asks for what this generator cannot install exactly."""
    if not isinstance(profiles, dict) or not profiles:
        raise Refused("deployment_profiles: a mapping of at least one profile")
    for name, p in profiles.items():
        where = f"deployment_profiles.{name}"
        unknown = set(p) - PROFILE_KEYS
        if unknown:
            raise Refused(f"{where}: unknown keys {sorted(unknown)}")
        if not isinstance(p.get("role"), str) or not ROLE.fullmatch(p["role"]):
            raise Refused(f"{where}: role, one short line in lower case (what the host is for)")
        if p.get("cluster") not in CLUSTER:
            raise Refused(f"{where}: cluster one of {CLUSTER}")
        if p.get("filesystem") not in FILESYSTEMS:
            raise Refused(f"{where}: filesystem one of {FILESYSTEMS}")
        # One disk, or two as a ZFS mirror only (#1236): the two are named by two different udev keys with
        # filter-match any (deployment_input.filters), the one way an answer file names two exact disks. ext4 and xfs
        # take the first match whatever filter-match says, and no other layout is exercised.
        if p.get("disks") not in ZFS_RAID or isinstance(p.get("disks"), bool):
            raise Refused(f"{where}: disks must be 1, or 2 for a ZFS mirror")
        if p["disks"] == 2 and (p["filesystem"] != "zfs" or (p.get("zfs") or {}).get("raid") != "raid1"):
            raise Refused(f"{where}: two disks only as a ZFS mirror (filesystem zfs, zfs.raid raid1)")
        if not isinstance(p.get("min_size_bytes"), int) or p["min_size_bytes"] < 1:
            raise Refused(f"{where}: min_size_bytes, a positive integer")
        lvm, zfs = p.get("lvm", {}), p.get("zfs", {})
        if p["filesystem"] == "zfs":
            if lvm or set(zfs) - ZFS_KEYS or zfs.get("raid") not in ZFS_RAID[p["disks"]]:
                raise Refused(f"{where}: zfs takes zfs keys {sorted(ZFS_KEYS)} only, raid one of {ZFS_RAID[p['disks']]} "
                              f"on {p['disks']} disk(s)")
        elif zfs or set(lvm) - LVM_KEYS:
            raise Refused(f"{where}: {p['filesystem']} takes lvm keys {sorted(LVM_KEYS)} only")
        for key, value in {**lvm, **zfs}.items():
            if not isinstance(value, (int, float, str)) or isinstance(value, bool) or \
                    (isinstance(value, str) and not re.fullmatch(r"[a-z0-9-]{1,16}", value)):
                raise Refused(f"{where}: {key} must be a number or a short word")
        if p.get("reboot_mode") not in REBOOT_MODES:
            raise Refused(f"{where}: reboot_mode one of {REBOOT_MODES}")
        if p.get("first_boot_ordering") not in ORDERINGS:
            raise Refused(f"{where}: first_boot_ordering one of {ORDERINGS}")
    return profiles


def salt(document):
    """16 crypt-alphabet characters from the asset: unique per host, stable across runs (a salt need not be secret)."""
    target = document["target"]
    seed = "\0".join(["doku-proxmox-bootstrap/salt/1", target["asset_tag"],
                      target["identity"].get("system_serial", ""), target["identity"].get("system_uuid", "")])
    return base64.b64encode(hashlib.sha256(seed.encode()).digest(), altchars=b"./").decode()[:16]


def onsite_salt(intent):
    """The salt of an on-site selection's crypt (#1236 comment 5546): the machine's serial and UUID are read only on
    site, so the asset, the NetBox device and the host name give it, under a seed of its own (never salt()'s)."""
    seed = "\0".join(["doku-proxmox-bootstrap/salt/onsite/1", intent["target"]["asset_tag"],
                      str(intent["source"]["netbox"]["device_id"]), intent["host"]["hostname"]])
    return base64.b64encode(hashlib.sha256(seed.encode()).digest(), altchars=b"./").decode()[:16]


def hash_password(password, salt_value, run=None):
    """SHA-512 crypt through openssl, the password on standard input only; never printed, never in an argument."""
    if not isinstance(password, str) or len(password) < 16:
        raise Refused("the root password is shorter than 16 characters (the secrets stage generates it)")
    if "\n" in password or "\r" in password:
        raise Refused("the root password holds a line break")
    result = (run or subprocess.run)(["openssl", "passwd", "-6", "-salt", salt_value, "-stdin"], input=password + "\n",
                 capture_output=True, text=True)
    hashed = result.stdout.strip()
    if result.returncode != 0 or not HASH.fullmatch(hashed) or not hashed.startswith(f"$6${salt_value}$"):
        raise Refused("openssl passwd did not return a SHA-512 crypt string")
    return hashed


def quoted(value):
    if not isinstance(value, str) or not SAFE.fullmatch(value):
        raise Refused(f"a value holds a quote, a backslash or a control character: {value[:20]!r}…")
    return f'"{value}"'


def scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return quoted(value)


def render(document, profile, password_hash, salt_value=None):
    """The answer file's text for a checked input (deployment_input.check) and its profile. salt_value: the salt the
    crypt must carry, salt(document) when None (an on-site selection's is onsite_salt, #1236)."""
    if not HASH.fullmatch(password_hash or "") or \
            not password_hash.startswith(f"$6${salt(document) if salt_value is None else salt_value}$"):
        raise Refused("the password hash is not the SHA-512 crypt of this host's salt")
    host, net = document["host"], document["network"]
    (card,) = [i for i in net["interfaces"] if i["management"]]
    selected = filters(document)
    if len(selected) != profile["disks"]:
        raise Refused(f"the input selects {len(selected)} target(s), the profile installs on {profile['disks']}")
    fqdn = f"{host['hostname']}.{host['domain']}"
    lines = [
        "# Proxmox VE automated installation answer file, generated by doku_proxmox_bootstrap: never edit, never commit.",
        f"# Input {document['target']['name']} (NetBox device {document['source']['netbox']['device_id']}), profile "
        f"{document['profile']}.",
        "[global]",
        f"keyboard = {quoted(host['keyboard'])}",
        f"country = {quoted(host['country'])}",
        f"fqdn = {quoted(fqdn)}",
        f"mailto = {quoted(host['mailto'])}",
        f"timezone = {quoted(host['timezone'])}",
        f"root-password-hashed = {quoted(password_hash)}",
        "root-ssh-keys = [" + ", ".join(quoted(k) for k in document["ssh_public_keys"]) + "]",
        "reboot-on-error = false",
        f"reboot-mode = {quoted(profile['reboot_mode'])}",
        "",
        "[network]",
        'source = "from-answer"',
        f"cidr = {quoted(net['address'])}",
        f"gateway = {quoted(net['gateway'])}",
        f"dns = {quoted(net['dns'])}",
        f"filter.ID_NET_NAME_MAC = {quoted('enx' + card['mac'].replace(':', ''))}",
        "",
        "[disk-setup]",
        f"filesystem = {quoted(profile['filesystem'])}",
        *[f"filter.{prop} = {quoted(value)}" for _, prop, value in selected],
        *(['filter-match = "any"'] if len(selected) > 1 else []),
    ]
    for section in ("lvm", "zfs"):
        for key, item in sorted(profile.get(section, {}).items()):
            lines.append(f"{section}.{key} = {scalar(item)}")
    lines += ["", "[first-boot]", 'source = "from-iso"', f"ordering = {quoted(profile['first_boot_ordering'])}", ""]
    return "\n".join(lines)
