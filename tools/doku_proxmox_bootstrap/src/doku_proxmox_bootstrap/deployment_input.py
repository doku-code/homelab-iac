"""The deployment input (doku.deployment-input/1): structure from the schema file, then what a schema cannot say.

check() returns the input unchanged or raises Refused with every reason found. The structural part interprets the
subset of JSON Schema the schema file uses and refuses a keyword it does not know, so the file cannot promise a check
this code does not make.
"""
import base64
import binascii
import hashlib
import ipaddress
import json
import re
from pathlib import Path

from . import Refused, contracts


SCHEMA_FILE = Path(__file__).resolve().parent / "schemas/deployment-input-1.schema.json"
SCHEMA_ID = "doku.deployment-input/1"
# The udev properties a disk may be pinned by, in the order the answer file prefers them: ID_SERIAL is what udev builds
# for every bus (virtio: the serial alone; ATA, SCSI and NVMe: model and serial), the others where it is missing.
PIN_ORDER = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")
GLOB = re.compile(r"[*?\[\]!{}]")
INSTALLABLE = ("planned", "staged")
# Signatures that make an excluded disk unsafe beside a new installation of that filesystem. The automated installer
# renames what it finds with its own name, writing to that disk (Proxmox/Install.pm of pve-installer 9.2.14:
# zfs_create_rpool calls zfs_ask_existing_zpool_rename, which renames an existing pool of the new pool's name to
# <name>-OLD-<id>; create_lvm_volumes calls ask_existing_vg_rename_or_abort, which renames an existing volume group
# `pve` to pve-OLD-<hex>; the automated mode sets existing_storage_auto_rename, so neither asks). Each rename belongs to
# its own filesystem: an LVM disk beside a ZFS installation is not touched by it. The observation records signature
# kinds, not pool or group names, so any ZFS or LVM member is refused; a RAID member (md, Intel's or DDF firmware
# RAID) is refused beside LVM too (the lead, #1236 comment 5167; security review, finding 8): a volume group `pve`
# assembled behind it cannot be ruled out.
RAID_MEMBERS = {"linux_raid_member", "isw_raid_member", "ddf_raid_member"}
EXCLUDED_CONFLICTS = {"zfs": {"zfs_member"}, "ext4": {"lvm2_member", *RAID_MEMBERS}, "xfs": {"lvm2_member", *RAID_MEMBERS}}


def schema():
    return json.loads(SCHEMA_FILE.read_text())


def public_key_ok(key):
    """The base64 blob decodes and names the key's own type first (RFC 4253: a length-prefixed string)."""
    kind, blob = key.split(" ")[:2]
    try:
        raw = base64.b64decode(blob, validate=True)
    except (binascii.Error, ValueError):
        return False
    size = int.from_bytes(raw[:4], "big") if len(raw) >= 4 else -1
    return raw[4:4 + size] == kind.encode() and len(raw) > 4 + size


def pin(disk):
    """(property, value) the answer file selects this disk by: the first of PIN_ORDER the disk has."""
    for name in PIN_ORDER:
        if name in disk["udev"]:
            return name, disk["udev"][name]
    raise Refused("a disk has no udev identity")  # unreachable after the schema (minProperties)


def cleared(document):
    """The disks to clear (#1237, comment 5667): excluded disks the input marks `clear`, each as the live system finds it
    again (its pin, the first of PIN_ORDER it has, and its size). Only the network installation clears them, just
    before the installer starts: signatures and partition tables, nothing else. An excluded disk not marked is never
    touched."""
    return [{"property": name, "value": value, "size_bytes": d["size_bytes"]}
            for d in document["disks"] if d.get("clear") for name, value in [pin(d)]]


def filters(document):
    """(disk, property, value) of each target, as the answer file selects it (answer.render, the plan's binding). One
    target: its pin. Two, a ZFS mirror (filter-match any, #1236): the first target by its pin, the second by the first
    key of PIN_ORDER it has that the first does not use, since an answer file holds one value per key. Refused when the
    second has no such key."""
    found, used = [], set()
    for disk in (d for d in document["disks"] if d["role"] == "target"):
        name = next((n for n in PIN_ORDER if n in disk["udev"] and n not in used), None)
        if name is None:
            raise Refused(f"target {pin(disk)[1]!r}: no identity of {PIN_ORDER} that another target's filter does not "
                          "already use: one answer file cannot name both disks")
        used.add(name)
        found.append((disk, name, disk["udev"][name]))
    return found


def intent_meaning(document, profile):
    """What the schema cannot say about the intent, the hardware aside (the target's lifecycle and membership, the
    addresses, the keys, the name): the part an on-site authorization fixes (#1236, comment 5546) and meaning()'s."""
    errors = []
    target = document["target"]
    if target["lifecycle"] not in INSTALLABLE:
        errors.append(f"target: NetBox status {target['lifecycle']!r}: only a planned or staged device is installed")
    if target["in_cluster"]:
        errors.append("target: the device is a cluster member: it is retired from the cluster first")
    # The profile says standalone or member; the input's intended cluster must agree. Neither joins anything here.
    if profile["cluster"] == "standalone" and target["intended_cluster"] is not None:
        errors.append(f"target.intended_cluster: profile {document['profile']} installs a standalone host, the input "
                      f"intends cluster {target['intended_cluster']}")
    if profile["cluster"] == "member" and target["intended_cluster"] is None:
        errors.append(f"target.intended_cluster: profile {document['profile']} installs a future cluster member, the "
                      "input names no cluster")
    if target["kind"] == "new" and target["previous"] is not None:
        errors.append("target.previous: a new device has no previous identity")
    if target["kind"] != "new":
        if target["previous"] is None:
            errors.append(f"target.previous: a {target['kind']} device names the identity it replaces")
        elif not target["previous"]["retired"]:
            errors.append(f"target.previous: {target['previous']['name']} is not recorded as retired: an active host "
                          "is never installed over")
    host, net = document["host"], document["network"]
    try:
        address = ipaddress.ip_interface(net["address"])
        gateway, dns = ipaddress.ip_address(net["gateway"]), ipaddress.ip_address(net["dns"])
        if address.version != 4 or gateway.version != 4 or dns.version != 4:
            errors.append("network: IPv4 only")
        elif gateway not in address.network or gateway == address.ip:
            errors.append(f"network: gateway {gateway} is not another address of {address.network}")
        elif address.ip in (address.network.network_address, address.network.broadcast_address):
            errors.append(f"network: {address} is not a host address")
    except ValueError as error:
        errors.append(f"network: {error}")
    for index, key in enumerate(document["ssh_public_keys"]):
        if not public_key_ok(key):
            errors.append(f"ssh_public_keys[{index}]: not a public key of its stated type (value not shown)")
    if len(f"{host['hostname']}.{host['domain']}") > 253:
        errors.append("host: the FQDN is longer than 253 characters")
    if document["discrepancies"]:
        errors.append(f"discrepancies: {len(document['discrepancies'])} between NetBox and the observation: resolved in "
                      "NetBox (reconcile) before an installer is made")
    return errors


def meaning(document, profile):
    """What the schema cannot say: one target identity, no ambiguity, nothing installed over a live or unapproved disk."""
    errors = intent_meaning(document, profile)
    net = document["network"]
    macs = [i["mac"] for i in net["interfaces"]]
    if len(set(macs)) != len(macs):
        errors.append("network.interfaces: a MAC address appears twice: the card is ambiguous")
    management = [i for i in net["interfaces"] if i["management"]]
    if len(management) != 1:
        errors.append(f"network.interfaces: exactly one management interface, not {len(management)}")
    for mac in macs:
        first = int(mac[:2], 16)
        if first & 1 or mac == "00:00:00:00:00:00":
            errors.append(f"network.interfaces: {mac} is not a unicast card address")
    disks = document["disks"]
    targets = [d for d in disks if d["role"] == "target"]
    if len(targets) != profile["disks"]:
        errors.append(f"disks: profile {document['profile']} installs on {profile['disks']} disk(s), the input "
                      f"selects {len(targets)}")
    # Each target's filter (its key and value) must match that disk and no other of the input: with filter-match any
    # the installer takes every disk one filter matches, so a second match is a disk written that was not chosen.
    try:
        keyed = {id(disk): (name, value) for disk, name, value in filters(document)}
    except Refused as refusal:
        errors.append(f"disks: {refusal}")
        keyed = {id(d): pin(d) for d in targets}
    for index, disk in enumerate(disks):
        where = f"disks[{index}]"
        for name, value in disk["udev"].items():
            if GLOB.search(value):
                errors.append(f"{where}.udev.{name}: {value!r} holds a glob character: a filter must match exactly")
            if re.search(r"-part[0-9]+\Z", value):
                errors.append(f"{where}.udev.{name}: {value!r} names a partition, not a disk")
        known = {s["fingerprint"] for s in disk["signatures"]}
        stale = [f for f in disk["approved_for_destruction"] if f not in known]
        if stale:
            errors.append(f"{where}: approved_for_destruction names {len(stale)} signature(s) the observation did not see")
        if disk.get("clear"):
            # The installed disk, a removable one (the boot medium among them) and one the live system could not find
            # again exactly are never cleared: each refusal here stops the plan, so nothing is ever cleared by guess.
            if disk["role"] != "excluded":
                errors.append(f"{where}: only an excluded disk is cleared; a target is installed over, never cleared")
            if disk["removable"] is not False or disk["kind"] in ("usb", "mmc"):
                errors.append(f"{where}: a removable disk, or one of unknown removability, is never cleared (the boot "
                              "medium is one)")
            name, value = pin(disk)
            twins = [i for i, other in enumerate(disks) if i != index and name in other["udev"]
                     and other["udev"][name].casefold() == value.casefold()]
            if twins:
                errors.append(f"{where}: {name} {value!r} is also the {name} of disks{twins}: the disk to clear is "
                              "ambiguous")
        if disk["role"] == "excluded":
            if disk["approved_for_destruction"]:
                errors.append(f"{where}: an excluded disk approves no destruction")
            conflicts = sorted({s["kind"] for s in disk["signatures"]} & EXCLUDED_CONFLICTS[profile["filesystem"]])
            if conflicts:
                zfs = profile["filesystem"] == "zfs"
                errors.append(f"{where}: an excluded disk holds {', '.join(conflicts)}: the installer's new "
                              f"{'pool' if zfs else 'volume group'} would meet an existing one, and the automated "
                              f"installer renames an existing {'pool rpool to rpool-OLD-<id>' if zfs else 'volume group pve to pve-OLD-<hex>'}"
                              " without asking, writing to this disk (a pool or group behind it cannot be ruled out); "
                              "detach the disk or approve its destruction as a target")
            continue
        if disk["removable"] is None:
            errors.append(f"{where}: whether it is removable is unknown: never an installation target")
        elif disk["removable"] or disk["kind"] == "usb":
            errors.append(f"{where}: a removable disk is never an installation target")
        unapproved = [s for s in disk["signatures"] if s["fingerprint"] not in disk["approved_for_destruction"]]
        if unapproved:
            kinds = ", ".join(sorted({s["kind"] for s in unapproved}))
            errors.append(f"{where}: the target holds {len(unapproved)} signature(s) not approved for destruction ({kinds})")
        if disk["size_bytes"] < profile["min_size_bytes"]:
            errors.append(f"{where}: {disk['size_bytes']} bytes, the profile needs at least {profile['min_size_bytes']}")
        name, value = keyed[id(disk)]
        twins = [i for i, other in enumerate(disks) if i != index and other["udev"].get(name) == value]
        if twins:
            errors.append(f"{where}: {name} {value!r} is also the {name} of disks{twins}: the filter would match both")
    return errors


# The storage-protection runs' own profiles (validation.MIRROR_PROFILE, validation.NVME_PROFILE) are for a validation
# machine only: refused for an input whose domain is not the validation runs' reserved one (the review of #1236
# increment 2, round 2, finding 5).
VALIDATION_ONLY_PROFILES = ("validation-mirror-zfs", "validation-nvme-ext4")
VALIDATION_DOMAIN = "validation.invalid"


def check(document, profiles, release):
    """The input if it may be planned; Refused with every reason otherwise. profiles: the site's, by name (checked by
    profile.check); release: the ISO release the site pins."""
    errors = contracts.errors(document, SCHEMA_ID)  # another major named as such (#1152)
    if errors:
        raise Refused("deployment input refused:\n  " + "\n  ".join(errors))
    if document["profile"] not in profiles:
        raise Refused(f"deployment input refused: unknown profile {document['profile']!r} (known: {sorted(profiles)})")
    if document["profile"] in VALIDATION_ONLY_PROFILES and document["host"]["domain"] != VALIDATION_DOMAIN:
        raise Refused(f"deployment input refused: {document['profile']} is a validation profile, for a machine of the "
                      f"domain {VALIDATION_DOMAIN} only")
    if document["os"]["release"] != release:
        raise Refused(f"deployment input refused: it asks for Proxmox VE {document['os']['release']}, the pinned ISO "
                      f"is {release}")
    errors = meaning(document, profiles[document["profile"]])
    if errors:
        raise Refused("deployment input refused:\n  " + "\n  ".join(errors))
    return document


def canonical(document):
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def digest(document):
    return hashlib.sha256(canonical(document)).hexdigest()


def load(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise Refused(f"{path}: not a readable JSON document ({error.__class__.__name__})") from None
