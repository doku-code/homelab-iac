#!/usr/bin/env python3
"""Runs in the live system of an authorized installation (the menu's doku.install), as root, in memory, once the
installer's files passed their checksums and just before it starts (#1237, comment 5667): clears the excluded disks the
operator's authorization lists, and only those, so that no other disk's system starts before the installed one.

The list comes from the authorization, never from this machine: fetched from the answer service over HTTPS pinned to
the certificate fingerprint the installer pins for its answer (the same server, the same rule: exactly one open
authorization names this machine). Each entry names one disk by its pin (ID_SERIAL, ID_SERIAL_SHORT or ID_WWN, as the
plan shows it) and its size. Everything is checked before anything is written; a single failed check writes nothing:
- each entry matches exactly one whole disk by that udev property, of that size, fixed (not removable, not on USB);
- no two entries name the same disk;
- nothing on that disk is mounted or used as swap, and nothing holds it or a partition of it (LVM, RAID, encryption).
Then only signatures and partition tables are removed (wipefs --all, each partition first, then the disk); the data
behind them is not overwritten. An excluded disk the list does not name is never opened for writing.
Exit: 0 done (also with nothing to clear), 1 refused before any write, 3 stopped after writing (the screen says what)."""
import hashlib
import http.client
import json
import re
import ssl
import subprocess
import sys
from pathlib import Path

PROPERTIES = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")
VALUE = re.compile(r"[A-Za-z0-9#+.:=@_-]{1,128}")
FINGERPRINT = re.compile(r"([0-9A-F]{2}:){31}[0-9A-F]{2}")
MAX_CLEAR = 16
LIMIT = 1 << 16


class NotCleared(Exception):
    """A check failed before anything was written."""


def say(line):
    print(f"  {line}", flush=True)


def identifiers(sysfs=Path("/sys")):
    """What this machine claims, in the installer's own request form: the firmware's serial and UUID, every card."""
    def read(path):
        try:
            return path.read_text().strip()
        except OSError:
            return ""
    dmi = sysfs / "class/dmi/id"
    cards = sorted(read(card / "address").lower() for card in (sysfs / "class/net").glob("*") if (card / "device").exists())
    return {"dmi": {"system": {"serial": read(dmi / "product_serial"), "uuid": read(dmi / "product_uuid").lower()}},
            "network_interfaces": [{"mac": mac} for mac in cards if mac]}


class Unpinned(Exception):
    """The server's certificate is not the pinned one: nothing was sent."""


def ask(server, fingerprint, path, body, connection=http.client.HTTPSConnection):
    """(status, body of at most LIMIT + 1 bytes) of POST <path> to the answer service, over TLS whose certificate must have
    this SHA-256 fingerprint; the pin is checked before the request is sent (the certificate is self-signed: it is the
    pin that is trusted, as the installer does for its answer). Also for wait.py, the machine that waits (#1304).
    Raises Unpinned, OSError or http.client.HTTPException."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    link = connection(server, 443, timeout=30, context=context)
    try:
        link.connect()
        seen = hashlib.sha256(link.sock.getpeercert(binary_form=True)).hexdigest()
        if seen != fingerprint.replace(":", "").lower():
            raise Unpinned("the provisioning server's certificate is not the pinned one")
        link.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        response = link.getresponse()
        return response.status, response.read(LIMIT + 1)
    finally:
        link.close()


def fetch(server, fingerprint, body, connection=http.client.HTTPSConnection):
    """The service's answer to POST /clear (ask)."""
    try:
        status, data = ask(server, fingerprint, "/clear", body, connection)
    except Unpinned as refusal:
        raise NotCleared(str(refusal)) from None
    except (OSError, http.client.HTTPException) as error:
        raise NotCleared(f"the provisioning server could not be asked for the disks to clear ({error.__class__.__name__})") from None
    if status != 200 or len(data) > LIMIT:
        raise NotCleared("the provisioning server gave no list of disks to clear (is the authorization still open?)")
    return data


def listed(data):
    """The entries of the service's answer, each checked for its form, or NotCleared."""
    try:
        document = json.loads(data)
    except ValueError:
        raise NotCleared("the list of disks to clear is not JSON") from None
    entries = document.get("clear") if isinstance(document, dict) else None
    if not (isinstance(entries, list) and len(entries) <= MAX_CLEAR and all(
            isinstance(e, dict) and set(e) == {"property", "value", "size_bytes"} and e["property"] in PROPERTIES
            and isinstance(e["value"], str) and VALUE.fullmatch(e["value"])
            and type(e["size_bytes"]) is int and e["size_bytes"] > 0 for e in entries)):
        raise NotCleared("the list of disks to clear is not of its form")
    return entries


def tree(run):
    """Every block device lsblk shows, as a tree (whole disks at the top), with sizes in bytes."""
    done = run(["lsblk", "--json", "--bytes", "--output", "NAME,PATH,TYPE,SIZE,RM,TRAN,MOUNTPOINTS"],
               capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise NotCleared("lsblk failed")
    return json.loads(done.stdout)["blockdevices"]


def properties(path, run):
    done = run(["udevadm", "info", "--query=property", f"--name={path}"], capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise NotCleared(f"udevadm could not read {path}")
    return dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)


def below(device):
    """The device and everything below it in lsblk's tree."""
    yield device
    for child in device.get("children") or []:
        yield from below(child)


def in_use(disk, swaps):
    """Why a disk cannot be cleared now (mounted, swap, held by another device), or None."""
    for device in below(disk):
        if any(point for point in device.get("mountpoints") or [] if point):
            return f"{device['path']} is mounted"
        if device["path"] in swaps:
            return f"{device['path']} is used as swap"
        if device is not disk and device.get("type") != "part":
            return f"{device['path']} ({device.get('type')}) is built on it"
    return None


def chosen(entries, run, swaps):
    """The whole disks the entries name, each exactly once, all checked; NotCleared before any write otherwise."""
    disks = [d for d in tree(run) if d.get("type") == "disk"]
    found = {d["path"]: properties(d["path"], run) for d in disks}
    picked = []
    for entry in entries:
        shown = f"{entry['property']}={entry['value']}"
        same = [d for d in disks if found[d["path"]].get(entry["property"]) == entry["value"]]
        if len(same) != 1:
            raise NotCleared(f"{shown}: {len(same)} disks carry it, exactly one must")
        (disk,) = same
        if int(disk.get("size") or 0) != entry["size_bytes"]:
            raise NotCleared(f"{shown}: {disk['path']} is {disk.get('size')} bytes, the plan's disk {entry['size_bytes']}")
        if disk.get("rm") not in (False, 0, "0") or disk.get("tran") == "usb" or found[disk["path"]].get("ID_BUS") == "usb":
            raise NotCleared(f"{shown}: {disk['path']} is removable or on USB")
        reason = in_use(disk, swaps)
        if reason:
            raise NotCleared(f"{shown}: {reason}")
        if any(disk is other for other, _ in picked):
            raise NotCleared(f"{shown}: {disk['path']} is named twice")
        picked.append((disk, shown))
    return picked


def active_swaps(path=Path("/proc/swaps")):
    try:
        return {line.split()[0] for line in path.read_text().splitlines()[1:] if line.split()}
    except OSError:
        return set()


def wipe(picked, run):
    """wipefs --all on each partition, then on the disk; True when every disk shows no signature afterwards."""
    for disk, shown in picked:
        for device in [d for d in below(disk) if d is not disk] + [disk]:
            done = run(["wipefs", "--all", "--quiet", device["path"]], capture_output=True, text=True, timeout=120)
            if done.returncode != 0:
                say(f"STOPPED while clearing {shown} ({device['path']}): {done.stderr.strip()[-200:]}")
                return False
        left = run(["wipefs", "--no-act", "--noheadings", disk["path"]], capture_output=True, text=True, timeout=120)
        if left.returncode != 0 or left.stdout.strip():
            say(f"STOPPED: {shown} ({disk['path']}) still shows a signature")
            return False
        say(f"cleared: {shown} ({disk['path']}, {disk.get('size')} bytes)")
    return True


def main(argv, fetch=fetch, run=subprocess.run, swaps=active_swaps, sysfs=Path("/sys")):
    if len(argv) != 2 or not FINGERPRINT.fullmatch(argv[1]):
        say("usage: clear.py <server> <certificate fingerprint>")
        return 1
    try:
        entries = listed(fetch(argv[0], argv[1], json.dumps(identifiers(sysfs)).encode()))
        if not entries:
            say("The authorization lists no disk to clear: the other disks stay as they are.")
            return 0
        picked = chosen(entries, run, swaps())
    except NotCleared as refusal:
        say(f"NOTHING CLEARED: {refusal}")
        return 1
    say(f"Clearing {len(picked)} disk(s) the operator's authorization lists (signatures and partition tables only).")
    try:
        return 0 if wipe(picked, run) else 3
    except Exception as error:  # noqa: BLE001 - after the first write, any stop is reported as one part way
        say(f"STOPPED while clearing ({error.__class__.__name__})")
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
