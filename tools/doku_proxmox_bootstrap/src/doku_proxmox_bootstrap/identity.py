"""How a machine is identified (#1294, the operator's rule of 2027-01-01): the one definition. The observation, the
contracts that carry an identity, the stick, the console, the envelope, the answer's salt and the post-installation
check use it from here.

1. The firmware's system serial or UUID, when at least one is usable (collector.identity_value, uuid_value): the
   identity is {system_serial, system_uuid}, either or both. Nothing below is read, also when it would agree.
2. Neither is usable (the maker left placeholders): every permanent address of the machine's wired cards, and its
   component serials (memory modules, fixed disks): {wired_macs, memory_serials, disk_serials}, each sorted.
   - A wired card is one on the PCI bus that is not wireless: a USB card has no PCI slot, and a virtual one has no
     device behind it (the collector leaves it out). Its permanent address counts when it is globally administered and
     unicast: a locally administered address is chosen by software.
   - A fixed disk is one the kernel reports as not removable, on a bus other than USB; its serial is udev's
     ID_SERIAL_SHORT (else ID_SERIAL).
   - Placeholders are left out, and so is a serial that is not of the plain form (letters, digits, `._-`).
   - A card address alone is never enough, and a component serial alone is never enough: at least one of each.
3. A contradiction refuses with its reason: a wired card whose permanent address is unknown, two cards or two
   components with one value. Nothing is guessed, and a name or an IP address proves nothing.
A document carries one form, never a mix and never an empty one (problems()).
"""
import json
import re

from . import Refused
from .collector import identity_value, uuid_value

SYSTEM = ("system_serial", "system_uuid")
COMPONENTS = ("wired_macs", "memory_serials", "disk_serials")
SERIAL = re.compile(r"[A-Za-z0-9._-]{1,64}")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")
NONE_USABLE = "no usable system serial or UUID"


def system(seen):
    """The first form from an observation: the usable system serial and UUID ({} when neither is usable)."""
    found = {}
    serial, uuid = identity_value(seen["identity"]["system"]["serial"]), uuid_value(seen["identity"]["system"]["uuid"])
    if serial and SERIAL.fullmatch(serial):
        found["system_serial"] = serial
    if uuid:
        found["system_uuid"] = uuid
    return found


def globally_administered(mac):
    first = int(mac[:2], 16)
    return not first & 0x02 and not first & 0x01


def plain(value):
    """A component serial as an identity: None when empty, a placeholder or not of the plain form."""
    text = identity_value(value)
    return text if text and SERIAL.fullmatch(text) else None


def unique(values, what):
    if len(set(values)) != len(values):
        raise Refused(f"two {what} report the same value: not an identity; nothing is guessed")
    return sorted(values)


def components(seen):
    """The second form from an observation, or Refused with the reason it cannot be one."""
    macs = []
    for card in seen["network"]:
        if card["wireless"] or card["pci_slot"] is None:
            continue
        if card["mac_permanent"] is None:
            raise Refused("a wired card's permanent address could not be read: the machine cannot be identified by its "
                          "cards; nothing is guessed")
        if globally_administered(card["mac_permanent"]):
            macs.append(card["mac_permanent"])
    memory = [s for s in (plain(m["serial"]) for m in seen["memory"]["modules"] or []) if s]
    disks = [s for s in (plain(d["udev"].get("ID_SERIAL_SHORT") or d["udev"].get("ID_SERIAL"))
                         for d in seen["storage"] if d["removable"] is False and d["kind"] != "usb") if s]
    found = {"wired_macs": unique(macs, "wired cards"), "memory_serials": unique(memory, "memory modules"),
             "disk_serials": unique(disks, "fixed disks")}
    if not found["wired_macs"] or not (found["memory_serials"] or found["disk_serials"]):
        raise Refused(f"the observation has {NONE_USABLE}, and its wired cards and component serials are not enough "
                      f"either ({describe_counts(found)}: at least one card address and one component serial are "
                      "needed): the machine cannot be identified")
    return found


def of(seen):
    """The machine's identity by the rule above (first form when usable, else the second), or Refused."""
    return system(seen) or components(seen)


def form(identity):
    return "system" if set(identity) <= set(SYSTEM) else "components"


def problems(identity, path="$"):
    """Why a document's identity is not one of the two forms (the schema cannot say "one form, never a mix")."""
    if not isinstance(identity, dict) or not identity:
        return [f"{path}: an identity, never an empty one"]
    keys = set(identity)
    if keys & set(SYSTEM) and keys & set(COMPONENTS):
        return [f"{path}: the system serial or UUID, or the components, never a mix"]
    if keys <= set(SYSTEM):
        return []
    if keys != set(COMPONENTS):
        return [f"{path}: the components form names wired_macs, memory_serials and disk_serials, each"]
    found = []
    for key in COMPONENTS:
        values = identity[key]
        if not isinstance(values, list) or values != sorted(set(values)):
            found.append(f"{path}.{key}: sorted, each value once")
    if not found and not identity["wired_macs"]:
        found.append(f"{path}.wired_macs: a card address is needed (a component serial alone is never enough)")
    if not found and not (identity["memory_serials"] or identity["disk_serials"]):
        found.append(f"{path}: a component serial is needed (a card address alone is never enough)")
    if not found and not all(globally_administered(m) for m in identity["wired_macs"]):
        found.append(f"{path}.wired_macs: globally administered unicast addresses only")
    return found


def describe_counts(identity):
    count = lambda n, one, many: f"{n} {one if n == 1 else many}"  # noqa: E731
    return ", ".join((count(len(identity["wired_macs"]), "wired card", "wired cards"),
                      count(len(identity["memory_serials"]), "memory module serial", "memory module serials"),
                      count(len(identity["disk_serials"]), "disk serial", "disk serials")))


def describe(identity):
    """How the machine was identified, in words a person can check (no value)."""
    if form(identity) == "system":
        return "its " + " and ".join(k.replace("system_", "system ").replace("uuid", "UUID") for k in sorted(identity))
    return f"{describe_counts(identity)} ({NONE_USABLE})"


def shown(identity, tail):
    """The identity for a printed line, each value shortened by tail (the wrapper's redaction: the end of a short
    identifier, enough to compare with a label)."""
    if form(identity) == "system":
        return ", ".join(f"{k.replace('system_', 'system ')} {tail(v, 4)}" for k, v in sorted(identity.items()))
    return "; ".join(f"{k.replace('_', ' ')} " + (", ".join(tail(v, 5) for v in identity[k]) or "none") for k in COMPONENTS)


def overlaps(mine, theirs):
    """Whether two identities share a value: may they be one machine? (the stick's guard against a known machine taken
    for a new one, media.maybe_named_by)."""
    def values(identity):
        return {(k, v) for k, value in identity.items() for v in (value if isinstance(value, list) else [value])
                if v is not None}
    return bool(values(mine) & values(theirs))


def salt_seed(identity):
    """What of the identity seeds the answer's salt: the serial and UUID as before (a machine with a serial keeps its
    salt, so its answer and its plan's digest do not change), the canonical components otherwise."""
    if form(identity) == "system":
        return [identity.get("system_serial", ""), identity.get("system_uuid", "")]
    return ["components", json.dumps({k: identity[k] for k in COMPONENTS}, sort_keys=True, separators=(",", ":"))]
