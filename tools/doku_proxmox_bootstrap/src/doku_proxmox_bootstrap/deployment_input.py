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

from . import Refused

SCHEMA_FILE = Path(__file__).resolve().parent / "schemas/deployment-input-1.schema.json"
SCHEMA_ID = "doku.deployment-input/1"
KNOWN = {"$schema", "$id", "title", "description", "type", "additionalProperties", "required", "properties", "const",
         "enum", "pattern", "minimum", "minItems", "items", "minProperties"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
# The udev properties a disk may be pinned by, in the order the answer file prefers them: ID_SERIAL is what udev builds
# for every bus (virtio: the serial alone; ATA, SCSI and NVMe: model and serial), the others where it is missing.
PIN_ORDER = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")
GLOB = re.compile(r"[*?\[\]!{}]")
INSTALLABLE = ("planned", "staged")
# Where a value is never repeated in a refusal: a private key or a password pasted by mistake must not reach a log.
UNSHOWN = ("$.ssh_public_keys", "$.secrets")
# Signatures that make an excluded disk unsafe beside a new installation of that filesystem: the installer's own pool or
# volume group would meet one already there (an existing `pve` volume group is renamed by the installer, ZFS could import
# the old pool as rpool). Refused until the disposable-VM run (#1107 step 3) shows what really happens.
EXCLUDED_CONFLICTS = {"zfs": {"zfs_member"}, "ext4": {"lvm2_member"}, "xfs": {"lvm2_member"}}


def schema():
    return json.loads(SCHEMA_FILE.read_text())


def _type_ok(value, expected):
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        if name == "integer":
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif name == "number":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return True
        elif isinstance(value, TYPES[name]) and not (name != "boolean" and isinstance(value, bool)):
            return True
    return False


def ecma(pattern):
    """JSON Schema patterns are ECMA-262: an unescaped final $ is the end of the input, where Python's also matches
    before a final newline."""
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        return pattern[:-1] + r"\Z"
    return pattern


def structure(value, node, path="$"):
    """The reasons value does not follow node (a schema node of the supported subset)."""
    unknown = set(node) - KNOWN
    if unknown:
        raise ValueError(f"schema node {path} uses unsupported keywords {sorted(unknown)}")
    errors = []
    if "const" in node and value != node["const"]:
        return [f"{path}: must be {node['const']!r}"]
    shown = "(value not shown)" if path.startswith(UNSHOWN) else repr(value)
    if "enum" in node and value not in node["enum"]:
        return [f"{path}: must be one of {node['enum']}, not {shown}"]
    if "type" in node and not _type_ok(value, node["type"]):
        return [f"{path}: must be of type {node['type']}"]
    if isinstance(value, str) and "pattern" in node and not re.search(ecma(node["pattern"]), value):
        errors.append(f"{path}: {shown} does not match {node['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "minimum" in node and value < node["minimum"]:
        errors.append(f"{path}: below {node['minimum']}")
    if isinstance(value, dict):
        for key in node.get("required", []):
            if key not in value:
                errors.append(f"{path}: {key} is missing")
        if node.get("additionalProperties") is False:
            errors += [f"{path}: unknown key {key}" for key in value if key not in node.get("properties", {})]
        if len(value) < node.get("minProperties", 0):
            errors.append(f"{path}: needs at least {node['minProperties']} key(s)")
        for key, child in node.get("properties", {}).items():
            if key in value:
                errors += structure(value[key], child, f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < node.get("minItems", 0):
            errors.append(f"{path}: needs at least {node['minItems']} item(s)")
        if "items" in node:
            for index, item in enumerate(value):
                errors += structure(item, node["items"], f"{path}[{index}]")
    return errors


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


def meaning(document, profile):
    """What the schema cannot say: one target identity, no ambiguity, nothing installed over a live or unapproved disk."""
    errors = []
    target = document["target"]
    if target["lifecycle"] not in INSTALLABLE:
        errors.append(f"target: NetBox status {target['lifecycle']!r}: only a planned or staged device is installed")
    if target["in_cluster"]:
        errors.append("target: the device is a cluster member: it is retired from the cluster first")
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
    for index, key in enumerate(document["ssh_public_keys"]):
        if not public_key_ok(key):
            errors.append(f"ssh_public_keys[{index}]: not a public key of its stated type (value not shown)")
    if len(f"{host['hostname']}.{host['domain']}") > 253:
        errors.append("host: the FQDN is longer than 253 characters")
    disks = document["disks"]
    targets = [d for d in disks if d["role"] == "target"]
    if len(targets) != profile["disks"]:
        errors.append(f"disks: profile {document['profile']} installs on {profile['disks']} disk(s), the input "
                      f"selects {len(targets)}")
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
        if disk["role"] == "excluded":
            if disk["approved_for_destruction"]:
                errors.append(f"{where}: an excluded disk approves no destruction")
            conflicts = sorted({s["kind"] for s in disk["signatures"]} & EXCLUDED_CONFLICTS[profile["filesystem"]])
            if conflicts:
                errors.append(f"{where}: an excluded disk holds {', '.join(conflicts)}: the installer's new "
                              f"{'pool' if profile['filesystem'] == 'zfs' else 'volume group'} would meet an existing one "
                              "(imported or renamed in place of the new one); detach the disk or approve its destruction "
                              "as a target")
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
        name, value = pin(disk)
        twins = [i for i, other in enumerate(disks) if i != index and other["udev"].get(name) == value]
        if twins:
            errors.append(f"{where}: {name} {value!r} is also the {name} of disks{twins}: the filter would match both")
    if document["discrepancies"]:
        errors.append(f"discrepancies: {len(document['discrepancies'])} between NetBox and the observation: resolved in "
                      "NetBox (reconcile) before an installer is made")
    return errors


def check(document, profiles, release):
    """The input if it may be planned; Refused with every reason otherwise. profiles: the site's, by name (checked by
    profile.check); release: the ISO release the site pins."""
    errors = structure(document, schema())
    if errors:
        raise Refused("deployment input refused:\n  " + "\n  ".join(errors))
    if document["profile"] not in profiles:
        raise Refused(f"deployment input refused: unknown profile {document['profile']!r} (known: {sorted(profiles)})")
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
