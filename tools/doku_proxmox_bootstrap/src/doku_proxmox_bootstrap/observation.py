"""The hardware observation (doku.hardware-observation/1): checked against its schema, digested, and turned into the
parts of a deployment input it is the source of (the system identity, the disks, the cards).

Which disk is the target and which signatures may be destroyed are not the observation's to say: the caller passes them
(from NetBox's intent and the operator's approval); every other disk the observation saw is listed as excluded, so the
deployment input always accounts for all of them.
"""
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from . import Refused, contracts
from .collector import identity_value, uuid_value
from .deployment_input import schema as input_schema

SCHEMA_FILE = Path(__file__).resolve().parent / "schemas/hardware-observation-1.schema.json"
SCHEMA_ID = "doku.hardware-observation/1"
DISK_KINDS = {"nvme": "nvme", "sata": "sata", "sas": "sas", "virtio": "virtio", "scsi": "scsi", "usb": "usb", "mmc": "mmc"}
FILTER_KEYS = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")


def schema():
    return json.loads(SCHEMA_FILE.read_text())


def printable(value):
    """A value that came from the observed host, safe to show on one line: every control, format or line-separator
    character (escape sequences, newlines, tabs, bidirectional overrides) becomes '?'. Applied to each value before it
    is formatted, so a value can neither move the cursor nor forge a line of its own."""
    return "".join("?" if unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") else c
                   for c in str(value))


# Anomalies that leave a disk of the machine undescribed: planning stops, since the input must account for every disk.
UNDESCRIBED = ("disk-skipped",)


def check(observation):
    """The observation is one (schema, and signatures present exactly when read): it may be kept and reported, even
    when it cannot be planned on (usable)."""
    errors = contracts.errors(observation, SCHEMA_ID)  # another major named as such (#1152)
    if not errors:
        errors = [f"storage {d['name_kernel']}: signatures_status {d['signatures_status']} with signatures "
                  f"{'listed' if d['signatures'] is not None else 'missing'}" for d in observation["storage"]
                  if (d["signatures_status"] == "ok") != (d["signatures"] is not None)]
    if errors:
        raise Refused("hardware observation refused:\n  " + "\n  ".join(printable(e) for e in errors))
    return observation


def problems(observation):
    """Why a checked observation cannot be planned on: a disk whose contents are unknown, a disk that could not be
    described, or no disk at all."""
    found = [f"the storage signatures of {printable(d['name_kernel'])} could not be read: its contents are unknown"
             for d in observation["storage"] if d["signatures_status"] != "ok"]
    found += [f"{printable(a['path'])} was seen but not described ({printable(a['message'])})"
              for a in observation["anomalies"] if a["code"] in UNDESCRIBED]
    if not observation["storage"]:
        found.append("no disk was observed: an empty list is a failure to read, not an empty machine")
    return found


def usable(observation):
    """The observation if a deployment input may be made from it; Refused with every reason otherwise."""
    found = problems(check(observation))
    if found:
        raise Refused("hardware observation not usable for planning:\n  " + "\n  ".join(found))
    return observation


def digest(observation):
    return hashlib.sha256(json.dumps(observation, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def identity(observation):
    """The deployment input's target.identity: the system serial and UUID the observation read (at least one)."""
    system = observation["identity"]["system"]
    found = {}
    # The placeholder rules again (collector.identity_value, uuid_value): an observation written by an older collector
    # or by hand gets no placeholder into an input.
    serial, uuid = identity_value(system["serial"]), uuid_value(system["uuid"])
    if serial and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", serial):
        found["system_serial"] = serial
    if uuid:
        found["system_uuid"] = uuid
    if not found:
        raise Refused("the observation has no usable system serial or UUID: the machine cannot be identified")
    return found


def disks(observation, targets, approved=()):
    """The deployment input's disks: each observed disk, a target when one of its filter identities is in targets,
    excluded otherwise; approved: signature fingerprints the operator approved for destruction (targets only)."""
    usable(observation)
    targets, approved = set(targets), set(approved)
    # The input's closed list of signature kinds; what wipefs reports beyond it is `other` (still listed, still needing
    # an approval on a target).
    kinds = set(input_schema()["properties"]["disks"]["items"]["properties"]["signatures"]["items"]["properties"]["kind"]["enum"])
    out, matched = [], set()
    for disk in observation["storage"]:
        udev = {k: disk["udev"][k] for k in FILTER_KEYS if k in disk["udev"]}
        if not udev:
            raise Refused(f"{printable(disk['name_kernel'])}: no udev identity (serial or WWN): it cannot be pinned or excluded "
                          "with certainty")
        kind = DISK_KINDS.get(disk["kind"])
        if kind is None:
            raise Refused(f"{printable(disk['name_kernel'])}: unknown bus {printable(disk['kind'])!r}")
        hit = targets & set(udev.values())
        matched |= hit
        role = "target" if hit else "excluded"
        if hit and disk["removable"] is None:
            raise Refused(f"{printable(disk['name_kernel'])}: whether it is removable could not be read: never a target")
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
    """The deployment input's cards: each wired card by its permanent MAC, one marked management. A card whose
    permanent MAC is unknown is left out (its current one may be a bond's); the management card must have one, and the
    name the installer's filter matches (ID_NET_NAME_MAC) must be `enx` and that MAC, or the filter would match
    nothing. management_mac None: every card listed, none the management card yet (an on-site selection before the
    operator chose one, #1236 comment 5546; the input is refused until one is)."""
    wanted, cards, found = management_mac.lower() if management_mac is not None else None, [], False
    for card in observation["network"]:
        if card["wireless"]:
            continue
        mac = card["mac_permanent"]
        if mac is None:
            if wanted is not None and card["mac_current"] == wanted:  # no card chosen yet matches nothing (review 5559)
                raise Refused(f"{printable(card['name_kernel'])}: its permanent MAC is unknown (the current one may not be the "
                              "card's own): it cannot be the management card")
            continue
        management = mac == wanted
        if management and card["udev"].get("ID_NET_NAME_MAC") != "enx" + mac.replace(":", ""):
            raise Refused(f"{printable(card['name_kernel'])}: udev names it "
                          f"{printable(card['udev'].get('ID_NET_NAME_MAC'))!r}, not "
                          f"'enx{mac.replace(':', '')}': the installer's card filter would match nothing")
        found |= management
        cards.append({"mac": mac, "management": management})
    if not found and wanted is not None:
        raise Refused("the management card's MAC is not among the observed wired cards")
    return cards


def source(observation):
    """The deployment input's source.observation."""
    return {"sha256": digest(observation), "session": observation["session"]["id"],
            "collected": observation["session"]["finished"]}
