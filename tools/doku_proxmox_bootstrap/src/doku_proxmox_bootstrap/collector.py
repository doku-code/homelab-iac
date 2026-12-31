#!/usr/bin/env python3
"""Hardware observation (doku.hardware-observation/1) of the machine it runs on, as JSON on standard output.

One file, standard library only: copied to a live system (the discovery stick) or piped over SSH to an installed one,
run as root. It writes no file, mounts nothing and writes to no device; what the login itself leaves on the host (its
journal, login records) is the host's. The operator redirects the output where it should go (the stick's data
partition, or the SSH channel back to the controller).

  python3 -I -B collector.py

What it reads: /sys (DMI, block devices, network devices, PCIe links, firmware), /proc (CPU, memory), udev's database
under /run/udev/data (the exact properties an installer filter matches), and runs four programs, each in one exact
read-only form: `dmidecode -t 17` (memory modules), `ethtool -P <card>` (permanent MAC), `wipefs --no-act --json
<device>` (storage signatures; --no-act never erases), and this interpreter with the constant READER below, which reads
the first and last MiB of every disk and partition (opened read-only; to tell "nothing there" from "could not read").
Each runs in a child process, killed after TOOL_TIMEOUT and abandoned if it does not die; none starts after the
DEADLINE. Any other program or form is refused by run().

A failure is never reported as an absence: what could not be read is null or listed in `anomalies`, a disk that could
not be described is an anomaly that stops planning, a placeholder the firmware ships is never an identity.

Storage signatures leave as fingerprints (SHA-256 of type, offset, UUID, label, the disk's identity and the partition
number): what the plan needs to approve a destruction, without the labels or UUIDs themselves, and never the same on
two disks.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid

SCHEMA = "doku.hardware-observation/1"
VERSION = "0.3.2"
TOOL_TIMEOUT = 60  # seconds per child process
DEADLINE = 900  # seconds for the whole collection: afterwards no child starts, what is left is recorded as unread
PROBE = 1 << 20  # bytes READER reads at each end of every disk and partition
# The device reader, run as `<this interpreter> -I -B -c READER /dev/<device> <size in bytes>`: it opens the device
# read-only, reads min(PROBE, size) bytes at its start and at its end, and prints how many it got. A read error exits
# non-zero; a short read prints fewer than expected. In a child process so that a device stuck in I/O costs
# TOOL_TIMEOUT, not the collection (a thread stuck in the kernel would keep the output open).
READER = """import sys
device, size = sys.argv[1], int(sys.argv[2])
want, got = min(%d, size), 0
with open(device, "rb", buffering=0) as handle:
    for offset in (0, size - want):
        handle.seek(offset)
        part = 0
        while part < want:
            block = handle.read(want - part)
            if not block:
                break
            part += len(block)
        got += part
print(got)
""" % PROBE
DEVICE = re.compile(r"/dev/[A-Za-z0-9_-]{1,64}")
CARD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,14}")  # never a leading dash: not an option
COUNT = re.compile(r"[1-9][0-9]{0,19}")
# Kernel names the observation can carry (printable ASCII, no space: cciss!c0d0 and _lan included); outside them a disk
# is not described (planning stops) and a card is left out, each noted.
DISK_NAME = re.compile(r"[!-~]{1,64}")
CARD_NAME = re.compile(r"[!-~]{1,15}")
# The exact forms run() may start, argument by argument: a string must be equal, a pattern must match whole. Nothing
# that writes, nothing more. A device or card name outside its pattern is not passed: that device stays unread.
SHAPES = {
    "dmidecode": ("dmidecode", "-t", "17"),
    "ethtool": ("ethtool", "-P", CARD),
    "wipefs": ("wipefs", "--no-act", "--json", DEVICE),
    "read": (sys.executable, "-I", "-B", "-c", READER, DEVICE, COUNT),
}

# What firmware reports when the maker did not fill a field in: never an identity. A copy of doku-netbox's
# doku_netbox/hardware.py PLACEHOLDER and DEFAULT_UUIDS (doku-netbox-sdk, wp/1137-host-lifecycle, faac703): this file
# runs alone on the observed machine and imports nothing, so the two lists are copies by necessity; change both
# together (tests/test_collector.py pins every value).
PLACEHOLDER = re.compile(
    r"^\W*("
    r"default string|to be filled.*|o\.?e\.?m\.?|not (specified|applicable|available|present|set|settable|defined)|n/?a|none|null|nil|unknown|undefined|empty|"
    r"system (serial number|product name|version|manufacturer)|chassis serial number|serial ?(number|no\.?)?|sku|invalid|test|"
    r"0[-: 0]*|f[-: f]*|x{1,20}|0123456789|1234567890|123456789|12345678|(?P<c>.)(?P=c){7,}"
    r")\W*$",
    re.IGNORECASE,
)
# UUIDs of firmware that never set one, in the order a vendor tool shows them; the swapped order is checked as well.
DEFAULT_UUIDS = frozenset(
    int(text.replace("-", ""), 16)
    for text in ("03000200-0400-0500-0006-000700080009", "12345678-1234-5678-90ab-cddeefaabbcc", "00112233-4455-6677-8899-aabbccddeeff")
)
# Block devices that are not disks of this machine: virtual, remote, stacked or optical.
SKIPPED_BLOCK = re.compile(r"^(loop|ram|zram|dm-|md|sr|zd|nbd|fd|rbd|bcache|drbd)")
# The UEFI global variable SecureBoot (EFI_GLOBAL_VARIABLE GUID) in efivarfs: four bytes of attributes, then the value
# (1 enabled, 0 disabled).
SECURE_BOOT = "efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")
FILTER_KEYS = ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN")


def identity_value(value):
    """A serial as an identity: None when empty or a placeholder."""
    text = str(value).strip() if value is not None else ""
    return None if not text or PLACEHOLDER.match(text) else text


def uuid_value(value):
    """A system UUID as an identity, lower case: None when not a UUID, all zeros or all F in either byte order, or a
    default some firmware ships."""
    text = str(value).strip() if value is not None else ""
    try:
        parsed = uuid.UUID(text)
    except ValueError:
        return None
    useless = {0, 2 ** 128 - 1} | DEFAULT_UUIDS
    return None if {parsed.int, uuid.UUID(bytes=parsed.bytes_le).int} & useless else str(parsed)


class Collector:
    def __init__(self, root="/", runner=None, clock=time.monotonic, deadline=DEADLINE):
        self.root = root
        self.runner = runner or self._subprocess
        self.clock = clock
        self.ends = clock() + deadline
        self.anomalies = []

    # --- reading -----------------------------------------------------------------------------------------------
    def path(self, *parts):
        return os.path.join(self.root, *[p.lstrip("/") for p in parts])

    def read(self, *parts):
        """A text file's stripped content, or None (missing, unreadable, or not text: the last is noted)."""
        try:
            with open(self.path(*parts), "r", encoding="utf-8") as handle:
                return handle.read().strip()
        except UnicodeDecodeError:
            self.note("undecodable", "/" + "/".join(p.strip("/") for p in parts), "not UTF-8 text: not read")
            return None
        except OSError:
            return None

    def read_bytes(self, *parts):
        try:
            with open(self.path(*parts), "rb") as handle:
                return handle.read()
        except OSError:
            return None

    def listdir(self, *parts):
        """A directory's entries, or None when it cannot be listed (noted unless it does not exist)."""
        try:
            return sorted(os.listdir(self.path(*parts)))
        except FileNotFoundError:
            return None
        except OSError as error:
            self.note("unreadable", "/" + "/".join(p.strip("/") for p in parts), f"cannot list: {error.strerror}")
            return None

    def note(self, code, path, message):
        self.anomalies.append({"code": code, "path": path, "message": message[:200]})

    @staticmethod
    def _subprocess(argv):
        """(exit code, standard output). A tool past its time is killed and, if it does not die (a device in
        uninterruptible I/O), abandoned rather than waited for."""
        try:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as error:
            return 127, str(error)
        try:
            out, _ = child.communicate(timeout=TOOL_TIMEOUT)
        except subprocess.TimeoutExpired:
            child.kill()
            try:
                child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            return 124, ""
        return child.returncode, out.decode("utf-8", "replace")

    def run(self, argv):
        """A child's output, or None. Only the exact SHAPES, argument by argument: a constant that differs, a missing
        or an extra argument is a fault of this file (PermissionError); a device or card name outside its pattern is
        the machine's, noted, and not run."""
        name = "read" if argv and sys.executable and argv[0] == sys.executable else (argv[0] if argv else None)
        shape = SHAPES.get(name)
        if shape is None or not shape[0] or len(argv) != len(shape) or \
                any(isinstance(p, str) and a != p for p, a in zip(shape, argv)):
            raise PermissionError(f"not a read-only command of this collector: {argv[:4]}")
        shown = f"read {argv[5]}" if name == "read" else " ".join(argv)
        odd = [a for p, a in zip(shape, argv) if not isinstance(p, str) and not p.fullmatch(a)]
        if odd:
            self.note("unusual-name", name, f"{shown} not run: {odd[0]!r} is outside the names passed to a program")
            return None
        if self.clock() > self.ends:
            self.note("deadline", name, f"{shown} not run: the collection's {DEADLINE} s are over")
            return None
        code, out = self.runner(list(argv))
        if code != 0:
            self.note("tool-failed", name, f"{shown} exited {code}")
            return None
        return out

    # --- sections ----------------------------------------------------------------------------------------------
    def dmi(self, name):
        value = self.read("sys/class/dmi/id", name)
        return None if value is None else identity_value(value)

    def identity(self):
        d, base = self.dmi, "sys/class/dmi/id"
        if not os.path.isdir(self.path(base)):
            self.note("no-dmi", f"/{base}", "no DMI tables: no system identity can be read")
        else:
            for name in ("product_serial", "product_uuid"):
                raw = self.read(base, name)
                if raw is None:
                    self.note("unreadable", f"/{base}/{name}", "not readable (it needs root)")
                elif (uuid_value(raw) if name == "product_uuid" else identity_value(raw)) is None:
                    self.note("placeholder", f"/{base}/{name}", "the firmware's value is a placeholder: not an identity")
        return {
            "system": {"manufacturer": d("sys_vendor"), "product": d("product_name"), "version": d("product_version"),
                       "serial": d("product_serial"), "uuid": uuid_value(self.read(base, "product_uuid")),
                       "sku": d("product_sku"), "family": d("product_family")},
            "baseboard": {"manufacturer": d("board_vendor"), "product": d("board_name"), "serial": d("board_serial"),
                          "asset_tag": d("board_asset_tag")},
            "chassis": {"type": d("chassis_type"), "serial": d("chassis_serial"), "asset_tag": d("chassis_asset_tag")},
            "bios": {"vendor": d("bios_vendor"), "version": d("bios_version"), "date": d("bios_date")},
        }

    def boot(self):
        uefi = os.path.isdir(self.path("sys/firmware/efi"))
        secure = "disabled" if not uefi else "unknown"
        if uefi and not os.path.isdir(self.path("sys/firmware/efi/efivars")):
            self.note("unreadable", "/sys/firmware/efi/efivars", "efivarfs is not mounted: Secure Boot is unknown")
        elif uefi:
            raw = self.read_bytes("sys/firmware", SECURE_BOOT)
            if raw is None:
                self.note("unreadable", f"/sys/firmware/{SECURE_BOOT}", "absent or unreadable: Secure Boot is unknown")
            elif len(raw) != 5 or raw[4] not in (0, 1):
                self.note("unreadable", f"/sys/firmware/{SECURE_BOOT}",
                          f"{len(raw)} bytes, not attributes and a 0 or 1: Secure Boot is unknown")
            else:
                secure = "enabled" if raw[4] == 1 else "disabled"
        # Without the driver there is no tpm0: absence here is unknown, not "no TPM".
        tpm = os.path.isdir(self.path("sys/class/tpm/tpm0")) or None
        major = self.read("sys/class/tpm/tpm0/tpm_version_major") if tpm else None
        return {"mode": "uefi" if uefi else "bios", "secure_boot": secure,
                "tpm": {"present": tpm, "version": int(major) if major and major.isdigit() else None}}

    def cpu(self):
        info = self.read("proc/cpuinfo") or ""
        if not info:
            self.note("unreadable", "/proc/cpuinfo", "no CPU information")
        models = re.findall(r"^model name\s*: (.+)$", info, re.M)
        sockets = len(set(re.findall(r"^physical id\s*: (\d+)$", info, re.M))) or (1 if models else None)
        cores = set(re.findall(r"^physical id\s*: (\d+)$.*?^core id\s*: (\d+)$", info, re.M | re.S))
        line = re.search(r"^flags\s*: (.+)$", info, re.M)
        flags = set(line.group(1).split()) if line else None
        return {"model": models[0].strip() if models else None, "sockets": sockets, "cores": len(cores) or None,
                "threads": len(models) or None, "virtualization": bool(flags & {"vmx", "svm"}) if flags is not None else None}

    def memory(self):
        total = re.search(r"MemTotal:\s+(\d+) kB", self.read("proc/meminfo") or "")
        text = self.run(["dmidecode", "-t", "17"])
        if text is None:
            return {"total_bytes": int(total.group(1)) * 1024 if total else None, "modules": None}
        modules = []
        for block in text.split("\n\n"):
            if "Memory Device" not in block:
                continue
            fields = dict(line.strip().split(": ", 1) for line in block.splitlines() if ": " in line)
            raw = fields.get("Size", "")
            if re.match(r"(No Module Installed|Not Installed)", raw):
                continue  # an empty slot
            size = re.match(r"(\d+) (MB|GB)", raw)
            if not size:
                self.note("unreadable", "dmidecode", f"{fields.get('Locator') or 'a module'}: size {raw[:30]!r} not read")
            speed = re.match(r"(\d+) MT/s", fields.get("Speed", ""))
            clean = lambda v: None if v is None or PLACEHOLDER.match(v.strip()) else v.strip()  # noqa: E731
            modules.append({"locator": clean(fields.get("Locator")), "bank": clean(fields.get("Bank Locator")),
                            "size_bytes": int(size.group(1)) * (1 << 30 if size.group(2) == "GB" else 1 << 20) if size else None,
                            "type": clean(fields.get("Type")), "speed_mts": int(speed.group(1)) if speed else None,
                            "manufacturer": clean(fields.get("Manufacturer")), "part_number": clean(fields.get("Part Number")),
                            "serial": clean(fields.get("Serial Number"))})
        return {"total_bytes": int(total.group(1)) * 1024 if total else None, "modules": modules}

    def udev(self, kind, number):
        """udev's properties of a device (b<major>:<minor> or n<ifindex>), from its database: what a filter matches."""
        text = self.read("run/udev/data", f"{kind}{number}")
        if text is None:
            return {}
        return dict(line[2:].split("=", 1) for line in text.splitlines() if line.startswith("E:") and "=" in line)

    def pci_link(self, device_dir):
        """The negotiated and maximum PCIe link of the PCI function at device_dir (a resolved path, the root already in
        it), if it is one."""
        link = {}
        for key, name in (("speed_cap", "max_link_speed"), ("speed_neg", "current_link_speed"),
                          ("width_cap", "max_link_width"), ("width_neg", "current_link_width")):
            try:
                with open(os.path.join(device_dir, name), "r", encoding="utf-8") as handle:
                    value = handle.read().strip()
            except (OSError, UnicodeDecodeError):
                return None
            number = re.match(r"([0-9.]+)", value)
            link[key] = (float(number.group(1)) if key.startswith("speed") else int(number.group(1))) if number else None
        return link

    def readable(self, device, size_bytes):
        """Both ends of the device read in full by READER in a child process: what wipefs reported (or did not) is
        then believed. A failure, a short read or an unknown size means the contents are unknown."""
        if not size_bytes:
            self.note("read-error", f"/dev/{device}", "its size is unknown: it cannot be read, its contents are unknown")
            return False
        if not sys.executable:
            self.note("read-error", f"/dev/{device}", "this interpreter's path is unknown (sys.executable is empty): the "
                                                      "reader cannot run, the contents are unknown")
            return False
        expected = 2 * min(PROBE, size_bytes)
        out = self.run([sys.executable, "-I", "-B", "-c", READER, f"/dev/{device}", str(size_bytes)])
        got = (out or "").strip()
        if got != str(expected):
            self.note("read-error", f"/dev/{device}", "the device could not be read in full ("
                      + (f"{got[:20]} of {expected} bytes" if out is not None else "the reader failed or did not run")
                      + "): its contents are unknown")
            return False
        return True

    def signatures(self, device, disk_id, number, sectors):
        """Fingerprints of what wipefs finds on a disk (number 0) or its partition; None when that is unknown."""
        out = self.run(["wipefs", "--no-act", "--json", f"/dev/{device}"])
        if out is None:
            return None
        try:
            found = json.loads(out).get("signatures", []) if out.strip() else []
            if not isinstance(found, list) or not all(isinstance(s, dict) for s in found):
                raise ValueError(found)
        except (ValueError, AttributeError, RecursionError):
            self.note("unreadable", f"/dev/{device}", "wipefs printed no signature list")
            return None
        if not self.readable(device, sectors * 512):
            return None
        result = []
        for s in found:
            kind = re.sub(r"[^a-z0-9_]", "_", str(s.get("type", "unknown")).lower())[:32] or "unknown"
            # The disk's identity and the partition number are in the seed: a GPT header or an unlabelled vfat looks
            # the same on every disk, and an approval for one disk must never cover another.
            seed = "\0".join([str(s.get(k) or "") for k in ("type", "offset", "uuid", "label")] + [disk_id, str(number)])
            result.append({"device": f"/dev/{device}", "kind": kind,
                           "fingerprint": hashlib.sha256(seed.encode()).hexdigest()[:32]})
        return result

    def storage(self):
        disks = []
        names = self.listdir("sys/block")
        if names is None:
            self.note("unreadable", "/sys/block", "the block devices cannot be listed: no disk is known")
            return disks
        for name in names:
            base = f"sys/block/{name}"
            if SKIPPED_BLOCK.match(name) or self.read(base, "hidden") == "1":
                continue  # not a disk of this machine, or a multipath path node without /dev entry
            if not DISK_NAME.fullmatch(name):
                self.note("disk-skipped", f"/sys/block/{name!r}"[:120], "a name outside printable ASCII: not described")
                continue
            dev = self.read(base, "dev") or ""
            props = self.udev("b", dev)
            sectors = self.read(base, "size")
            flag = self.read(base, "removable")
            if sectors == "0" and flag == "1":
                # A card reader without a card, a BMC's virtual media: removable and empty, not a disk now.
                self.note("no-medium", f"/{base}", "removable with no medium: not described, does not stop planning")
                continue
            if not sectors or not sectors.isdigit() or int(sectors) == 0:
                self.note("disk-skipped", f"/{base}", "size unreadable or 0: this disk is not described, so nothing "
                                                      "is planned on this machine until it is")
                continue
            sectors = int(sectors)
            if not props:
                self.note("no-udev", f"/{base}", "udev's database has no entry: no filter identity")
            kind = "nvme" if name.startswith("nvme") else ("virtio" if name.startswith("vd") else
                   "mmc" if name.startswith("mmcblk") else (props.get("ID_BUS") or "unknown").lower())
            if kind == "ata":
                kind = "sata"
            # A disk behind USB is USB, whatever bus its bridge reports: the sysfs path says so even when udev does not.
            if props.get("ID_BUS") == "usb" or props.get("ID_USB_DRIVER") or \
                    re.search(r"/usb[0-9]+/", os.path.realpath(self.path(base))):
                kind = "usb"
            removable = flag == "1" if flag in ("0", "1") else None
            if removable is None:
                self.note("unreadable", f"/{base}/removable", "whether the disk is removable is unknown")
            if self.read(base, "device/type") == "SD":
                removable = True  # an SD card in a built-in reader reports removable 0
            disk_id = next((props[k] for k in FILTER_KEYS if props.get(k)), "")
            entries = self.listdir(base)
            signed = None
            if entries is None:
                self.note("unreadable", f"/{base}", "the partitions cannot be listed: the contents are unknown")
            else:
                signed = []
                partitions = []
                for entry in entries:
                    number = self.read(base, entry, "partition")
                    size = self.read(base, entry, "size")
                    if entry.startswith(name) and number:
                        partitions.append((entry, number, int(size) if size and size.isdigit() else 0))
                for device, number, size in [(name, "0", sectors)] + partitions:
                    found = self.signatures(device, disk_id, number, size)
                    if found is None:
                        signed = None
                        break
                    signed += found
            link = None
            if kind == "nvme":
                # nvme0n1/device is the controller; its device is the PCI function.
                link = self.pci_link(os.path.join(os.path.realpath(self.path(base, "device")), "device"))
            disks.append({
                "name_kernel": name, "kind": kind,
                "model": (self.read(base, "device/model") or props.get("ID_MODEL") or "").strip() or None,
                "size_bytes": sectors * 512,
                "logical_block": int(self.read(base, "queue/logical_block_size") or 0) or None,
                "physical_block": int(self.read(base, "queue/physical_block_size") or 0) or None,
                "rotational": {"1": True, "0": False}.get(self.read(base, "queue/rotational")),
                "removable": removable,
                "udev": {k: props[k] for k in ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN", "ID_MODEL", "ID_PATH", "ID_BUS")
                         if props.get(k)},
                "link": link,
                "signatures": signed,
                "signatures_status": "ok" if signed is not None else "failed",
            })
        if not disks:
            self.note("empty", "/sys/block", "no disk found")
        return disks

    def mac_of(self, base, name):
        """(permanent, current) MAC of a card. The permanent one from ethtool; failing that, the current one only when
        the kernel says it is the permanent one (addr_assign_type 0), else unknown: a bond member's current address is
        the bond's."""
        current = (self.read(base, "address") or "").lower()
        current = current if MAC.fullmatch(current) and current != "00:00:00:00:00:00" else None
        found = re.search(r"^permanent address: (\S+)$", (self.run(["ethtool", "-P", name]) or "").lower(), re.M)
        permanent = found.group(1) if found and MAC.fullmatch(found.group(1)) and found.group(1) != "00:00:00:00:00:00" else None
        if permanent is None and current and self.read(base, "addr_assign_type") == "0":
            self.note("permanent-mac-from-sysfs", f"/{base}", "no permanent address from ethtool; the kernel marks the "
                                                              "current one as the card's own (addr_assign_type 0)")
            permanent = current
        elif permanent is None:
            self.note("no-permanent-mac", f"/{base}", "the permanent address is unknown: the card cannot be the "
                                                      "management card")
        return permanent, current

    def network(self):
        cards = []
        names = self.listdir("sys/class/net")
        if names is None:
            self.note("unreadable", "/sys/class/net", "the network devices cannot be listed")
            return cards
        for name in names:
            base = f"sys/class/net/{name}"
            if not os.path.exists(self.path(base, "device")):
                continue  # no device behind it: loopback, bridges, bonds, taps, tunnels
            if not CARD_NAME.fullmatch(name):
                self.note("unusual-name", f"/sys/class/net/{name!r}"[:120], "a card name outside printable ASCII: left out")
                continue
            ifindex = self.read(base, "ifindex") or ""
            props = self.udev("n", ifindex)
            permanent, current = self.mac_of(base, name)
            speed = self.read(base, "speed")
            carrier = self.read(base, "carrier")  # unreadable (EINVAL) while the interface is down
            device = os.path.realpath(self.path(base, "device"))
            cards.append({
                "name_kernel": name,
                "mac_permanent": permanent, "mac_current": current,
                "driver": os.path.basename(os.path.realpath(os.path.join(device, "driver")))
                if os.path.exists(os.path.join(device, "driver")) else None,
                "pci_slot": os.path.basename(device) if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]",
                                                                     os.path.basename(device)) else None,
                "wireless": os.path.isdir(self.path(base, "wireless")),
                "link": {"carrier": carrier == "1" if carrier in ("0", "1") else None, "state": self.read(base, "operstate"),
                         "speed_mbps": int(speed) if speed and speed.isdigit() and int(speed) > 0 else None},
                "pci_link": self.pci_link(device),
                "udev": {k: props[k] for k in ("ID_NET_NAME_MAC", "ID_NET_NAME_PATH", "ID_NET_NAME_ONBOARD", "ID_NET_NAME")
                         if props.get(k)},
            })
        if not cards:
            self.note("empty", "/sys/class/net", "no physical network card found")
        return cards

    def management(self):
        """True when the device is seen; null otherwise: without its driver (ipmi_devintf, mei) a BMC or an ME leaves
        no trace here, so not seeing one is not "none"."""
        ipmi = os.path.exists(self.path("dev/ipmi0")) or os.path.exists(self.path("sys/class/ipmi/ipmi0"))
        mei = os.path.exists(self.path("dev/mei0")) or os.path.exists(self.path("sys/class/mei/mei0"))
        return {"ipmi": ipmi or None, "mei": mei or None}

    def collect(self, session=None, clock=time.gmtime):
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", clock())
        observation = {
            "schema": SCHEMA,
            "collector": {"name": "doku_proxmox_bootstrap.collector", "version": VERSION, "sha256": self_digest()},
            "session": {"id": session or str(uuid.uuid4()), "started": started},
            "identity": self.identity(), "boot": self.boot(), "cpu": self.cpu(), "memory": self.memory(),
            "storage": self.storage(), "network": self.network(), "management": self.management(),
        }
        observation["session"]["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", clock())
        observation["anomalies"] = self.anomalies
        return observation


def self_digest():
    try:
        with open(os.path.abspath(__file__), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except (OSError, NameError):
        return None  # piped through `python3 -` over SSH: no file to hash (the controller hashes what it sent)


def main():
    # The machine's own root only: the tools read the real devices, so a substituted tree would mix two machines.
    json.dump(Collector("/").collect(), sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
