"""The hardware observation (doku.hardware-observation/1): checked against its schema, digested, and turned into the
parts of a deployment input it is the source of (the system identity, the disks, the cards).

Which disk is the target and which signatures may be destroyed are not the observation's to say: the caller passes them
(from NetBox's intent and the operator's approval); every other disk the observation saw is listed as excluded, so the
deployment input always accounts for all of them.
"""
import hashlib
import json
import re
from pathlib import Path

from . import Refused
from .deployment_input import schema as input_schema, structure

SCHEMA_FILE = Path(__file__).resolve().parent / "schemas/hardware-observation-1.schema.json"
SCHEMA_ID = "doku.hardware-observation/1"
DISK_KINDS = {"nvme": "nvme", "sata": "sata", "sas": "sas", "virtio": "virtio", "scsi": "scsi", "usb": "usb", "mmc": "mmc"}
FILTER_KEYS = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")


def schema():
    return json.loads(SCHEMA_FILE.read_text())


def check(observation):
    errors = structure(observation, schema())
    if errors:
        raise Refused("hardware observation refused:\n  " + "\n  ".join(errors))
    failed = [d["name_kernel"] for d in observation["storage"] if d["signatures_status"] != "ok"]
    if failed:
        raise Refused(f"hardware observation refused: the storage signatures of {', '.join(failed)} could not be read; "
                      "a disk whose contents are unknown is never planned for")
    return observation


def digest(observation):
    return hashlib.sha256(json.dumps(observation, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def identity(observation):
    """The deployment input's target.identity: the system serial and UUID the observation read (at least one)."""
    system = observation["identity"]["system"]
    found = {}
    if system["serial"] and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", system["serial"]):
        found["system_serial"] = system["serial"]
    if system["uuid"] and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", system["uuid"]):
        found["system_uuid"] = system["uuid"]
    if not found:
        raise Refused("the observation has no usable system serial or UUID: the machine cannot be identified")
    return found


def disks(observation, targets, approved=()):
    """The deployment input's disks: each observed disk, a target when one of its filter identities is in targets,
    excluded otherwise; approved: signature fingerprints the operator approved for destruction (targets only)."""
    targets, approved = set(targets), set(approved)
    # The input's closed list of signature kinds; what wipefs reports beyond it is `other` (still listed, still needing
    # an approval on a target).
    kinds = set(input_schema()["properties"]["disks"]["items"]["properties"]["signatures"]["items"]["properties"]["kind"]["enum"])
    out, matched = [], set()
    for disk in observation["storage"]:
        udev = {k: disk["udev"][k] for k in FILTER_KEYS if k in disk["udev"]}
        if not udev:
            raise Refused(f"{disk['name_kernel']}: no udev identity (serial or WWN): it cannot be pinned or excluded "
                          "with certainty")
        kind = DISK_KINDS.get(disk["kind"])
        if kind is None:
            raise Refused(f"{disk['name_kernel']}: unknown bus {disk['kind']!r}")
        hit = targets & set(udev.values())
        matched |= hit
        role = "target" if hit else "excluded"
        signatures = [{"kind": s["kind"] if s["kind"] in kinds else "other", "fingerprint": s["fingerprint"]}
                      for s in disk["signatures"]]
        out.append({
            "role": role, "kind": kind,
            "model": re.sub(r"[^A-Za-z0-9 ._()/-]", "_", (disk["model"] or disk["udev"].get("ID_MODEL") or "unknown"))[:64],
            "size_bytes": disk["size_bytes"], "removable": disk["removable"], "udev": udev, "signatures": signatures,
            "approved_for_destruction": sorted(s["fingerprint"] for s in signatures
                                               if role == "target" and s["fingerprint"] in approved),
        })
    missing = targets - matched
    if missing:
        raise Refused(f"{len(missing)} target identit(y/ies) not seen by this observation: the disk is not there")
    return out


def interfaces(observation, management_mac):
    """The deployment input's cards: each wired card by its permanent MAC (else current), one marked management."""
    cards, found = [], False
    for card in observation["network"]:
        mac = card["mac_permanent"] or card["mac_current"]
        if mac is None or card["wireless"]:
            continue
        management = mac == management_mac.lower()
        found |= management
        cards.append({"mac": mac, "management": management})
    if not found:
        raise Refused("the management card's MAC is not among the observed wired cards")
    return cards


def source(observation):
    """The deployment input's source.observation."""
    return {"sha256": digest(observation), "session": observation["session"]["id"],
            "collected": observation["session"]["finished"]}
