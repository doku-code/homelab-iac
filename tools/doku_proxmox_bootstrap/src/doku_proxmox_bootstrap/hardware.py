"""Hardware profiles: what describes a machine model, apart from the deployment profiles (what is installed on it).

A hardware profile names the inventory's device types it covers, the inventory that holds the machines, how a
machine of it is discovered, its management interface and what it can do, and the deployment profiles it may receive.
Machines of one model share a hardware profile; each keeps its own physical identity (serial, UUID, cards, disks),
which comes from its observation and its inventory record, never from a profile. The deployment input names its
deployment profile as before; the hardware profile is chosen by the device's type, by whoever makes the input.

The deployment profiles a hardware profile may receive are declared and checked against the site's, but nothing yet
refuses an input whose profile its machine's hardware profile does not allow: the input carries no device type, and
`deployment_input.check` never sees the hardware profiles. `profile_of` with that allowed-list check becomes part of the
input stage when the input is built from NetBox (doku-netbox 0.5.0, #1104).
"""
import re

from . import Refused

INVENTORIES = ("netbox",)
DISCOVERY = ("live-stick",)
# The management interface out of band: none (power button and screen only), Intel AMT, later IPMI and Redfish.
MANAGEMENT = ("none", "amt", "ipmi", "redfish")
# What a profile may claim. remote-power and remote-console need a management interface.
CAPABILITIES = ("usb-boot", "uefi", "nvme", "sata", "remote-power", "remote-console")
REMOTE = ("remote-power", "remote-console")
KEYS = {"description", "device_types", "inventory", "discovery", "management", "capabilities", "deployment_profiles"}
SLUG = re.compile(r"[a-z0-9]([a-z0-9-]{0,98}[a-z0-9])?")


def check_profiles(hardware, deployment_profiles):
    """The site's hardware profiles, refused when one is malformed, a device type belongs to two of them, or one names
    a deployment profile the site does not declare."""
    if not isinstance(hardware, dict) or not hardware:
        raise Refused("hardware_profiles: a mapping of at least one profile")
    owner = {}
    for name, p in hardware.items():
        where = f"hardware_profiles.{name}"
        if not SLUG.fullmatch(str(name)) or not isinstance(p, dict):
            raise Refused(f"{where}: a lower-case name and a mapping")
        unknown, missing = set(p) - KEYS, KEYS - {"description", "capabilities"} - set(p)
        if unknown or missing:
            raise Refused(f"{where}: " + "; ".join(([f"unknown keys {sorted(unknown)}"] if unknown else [])
                                                   + ([f"missing keys {sorted(missing)}"] if missing else [])))
        types = p["device_types"]
        if not isinstance(types, list) or not types or not all(isinstance(t, str) and SLUG.fullmatch(t) for t in types):
            raise Refused(f"{where}.device_types: a list of the inventory's device type slugs")
        for t in types:
            if t in owner:
                raise Refused(f"{where}.device_types: {t} is already {owner[t]}'s: a device type has one hardware profile")
            owner[t] = name
        if p["inventory"] not in INVENTORIES:
            raise Refused(f"{where}.inventory: one of {INVENTORIES}")
        if not isinstance(p["discovery"], list) or not p["discovery"] or set(p["discovery"]) - set(DISCOVERY):
            raise Refused(f"{where}.discovery: a list of {DISCOVERY}")
        if p["management"] not in MANAGEMENT:
            raise Refused(f"{where}.management: one of {MANAGEMENT}")
        capabilities = p.get("capabilities", [])
        if not isinstance(capabilities, list) or set(capabilities) - set(CAPABILITIES) or \
                len(set(capabilities)) != len(capabilities):
            raise Refused(f"{where}.capabilities: distinct values of {CAPABILITIES}")
        if p["management"] == "none" and set(capabilities) & set(REMOTE):
            raise Refused(f"{where}.capabilities: {sorted(set(capabilities) & set(REMOTE))} need a management interface")
        allowed = p["deployment_profiles"]
        if not isinstance(allowed, list) or not allowed or set(allowed) - set(deployment_profiles):
            raise Refused(f"{where}.deployment_profiles: a list of the site's deployment profiles "
                          f"({', '.join(sorted(deployment_profiles))})")
    return hardware


def profile_of(hardware, device_type):
    """The name of the hardware profile of a device type; Refused when none covers it."""
    for name, p in hardware.items():
        if device_type in p["device_types"]:
            return name
    raise Refused(f"no hardware profile covers the device type {device_type}")
