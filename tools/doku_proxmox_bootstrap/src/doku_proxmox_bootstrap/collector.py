#!/usr/bin/env python3
"""Hardware observation (doku.hardware-observation/1) of the machine it runs on, as JSON on standard output.

One file, standard library only: copied to a live system (the discovery stick) or piped over SSH to an installed one,
run as root, it leaves nothing behind and writes nothing: no file, no mount, no device write. The operator redirects
the output where it should go (the stick's data partition, or the SSH channel back to the controller).

  python3 collector.py

What it reads: /sys (DMI, block devices, network devices, PCIe links, firmware), /proc (CPU, memory), udev's database
under /run/udev/data (the exact properties an installer filter matches), and three tools, each in a read-only form:
`dmidecode -t 17` (memory modules), `ethtool -P <card>` (permanent MAC), `wipefs --no-act --json <device>` (storage
signatures; --no-act never erases). Any other program is refused by run(). A missing tool or file is recorded in
`anomalies`, never fatal: a partial observation says so, it does not pretend.

Storage signatures leave as fingerprints (SHA-256 of type, offset, UUID and label): what the plan needs to approve a
destruction, without the labels or UUIDs themselves.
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
VERSION = "0.1.0"
# Programs run() may start, and the arguments each must carry: nothing that writes.
ALLOWED = {"dmidecode": ("-t", "17"), "ethtool": ("-P",), "wipefs": ("--no-act", "--json")}
PLACEHOLDER = re.compile(r"^(|default string|to be filled by o\.e\.m\.|system (product name|version|manufacturer|serial number)"
                         r"|not (specified|applicable|present)|none|sku|o\.e\.m\.|0+|x+|123456789|chassis serial number"
                         r"|base board serial number)$", re.I)
SKIPPED_BLOCK = re.compile(r"^(loop|ram|zram|dm-|md|sr|zd|nbd|fd)")
VIRTUAL_NET = ("lo", "veth", "tap", "fwbr", "fwpr", "fwln", "vmbr", "bond", "docker", "virbr", "tun", "wg")
SECURE_BOOT = "efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-e7e5d2b7e7c3"


class Collector:
    def __init__(self, root="/", runner=None):
        self.root = root
        self.runner = runner or self._subprocess
        self.anomalies = []

    # --- reading -----------------------------------------------------------------------------------------------
    def path(self, *parts):
        return os.path.join(self.root, *[p.lstrip("/") for p in parts])

    def read(self, *parts, binary=False):
        try:
            with open(self.path(*parts), "rb" if binary else "r") as handle:
                data = handle.read()
            return data if binary else data.strip()
        except OSError:
            return None

    def listdir(self, *parts):
        try:
            return sorted(os.listdir(self.path(*parts)))
        except OSError:
            return []

    def note(self, code, path, message):
        self.anomalies.append({"code": code, "path": path, "message": message[:200]})

    @staticmethod
    def _subprocess(argv):
        try:
            result = subprocess.run(argv, capture_output=True, text=True, timeout=60)
            return result.returncode, result.stdout
        except (OSError, subprocess.TimeoutExpired) as error:
            return 127, str(error)

    def run(self, argv):
        """A tool's output, or None. Only ALLOWED programs, each with its read-only arguments."""
        required = ALLOWED.get(argv[0])
        if required is None or any(flag not in argv for flag in required):
            raise PermissionError(f"not a read-only command of this collector: {argv}")
        code, out = self.runner(argv)
        if code != 0:
            self.note("tool-failed", argv[0], f"{' '.join(argv)} exited {code}")
            return None
        return out

    # --- sections ----------------------------------------------------------------------------------------------
    def dmi(self, name):
        value = self.read("sys/class/dmi/id", name)
        if value is None:
            return None
        return None if PLACEHOLDER.match(value.strip()) else value.strip()

    def identity(self):
        d = self.dmi
        uuid_value = (d("product_uuid") or "").lower() or None
        if self.read("sys/class/dmi/id/product_serial") is None and os.path.isdir(self.path("sys/class/dmi/id")):
            self.note("unreadable", "/sys/class/dmi/id/product_serial", "the system serial needs root")
        return {
            "system": {"manufacturer": d("sys_vendor"), "product": d("product_name"), "version": d("product_version"),
                       "serial": d("product_serial"), "uuid": uuid_value, "sku": d("product_sku"),
                       "family": d("product_family")},
            "baseboard": {"manufacturer": d("board_vendor"), "product": d("board_name"), "serial": d("board_serial"),
                          "asset_tag": d("board_asset_tag")},
            "chassis": {"type": d("chassis_type"), "serial": d("chassis_serial"), "asset_tag": d("chassis_asset_tag")},
            "bios": {"vendor": d("bios_vendor"), "version": d("bios_version"), "date": d("bios_date")},
        }

    def boot(self):
        uefi = os.path.isdir(self.path("sys/firmware/efi"))
        secure = "unknown"
        if uefi:
            raw = self.read("sys/firmware", SECURE_BOOT, binary=True)
            secure = "unknown" if not raw else ("enabled" if raw[-1] == 1 else "disabled")
        else:
            secure = "disabled"
        tpm = os.path.isdir(self.path("sys/class/tpm/tpm0"))
        major = self.read("sys/class/tpm/tpm0/tpm_version_major") if tpm else None
        return {"mode": "uefi" if uefi else "bios", "secure_boot": secure,
                "tpm": {"present": tpm, "version": int(major) if major and major.isdigit() else None}}

    def cpu(self):
        info = self.read("proc/cpuinfo") or ""
        if not info:
            self.note("unreadable", "/proc/cpuinfo", "no CPU information")
        models = re.findall(r"^model name\s*: (.+)$", info, re.M)
        sockets = len(set(re.findall(r"^physical id\s*: (\d+)$", info, re.M))) or (1 if models else 0)
        cores = set(re.findall(r"^physical id\s*: (\d+)$.*?^core id\s*: (\d+)$", info, re.M | re.S))
        flags = set((re.search(r"^flags\s*: (.+)$", info, re.M) or [None, ""])[1].split())
        return {"model": models[0].strip() if models else None, "sockets": sockets, "cores": len(cores) or None,
                "threads": len(models), "virtualization": bool(flags & {"vmx", "svm"})}

    def memory(self):
        total = re.search(r"MemTotal:\s+(\d+) kB", self.read("proc/meminfo") or "")
        modules = []
        text = self.run(["dmidecode", "-t", "17"])
        for block in (text or "").split("\n\n"):
            if "Memory Device" not in block:
                continue
            fields = dict(line.strip().split(": ", 1) for line in block.splitlines() if ": " in line)
            size = re.match(r"(\d+) (MB|GB)", fields.get("Size", ""))
            if not size:
                continue  # an empty slot
            speed = re.match(r"(\d+) MT/s", fields.get("Speed", ""))
            clean = lambda v: None if v is None or PLACEHOLDER.match(v.strip()) else v.strip()  # noqa: E731
            modules.append({"locator": clean(fields.get("Locator")), "bank": clean(fields.get("Bank Locator")),
                            "size_bytes": int(size.group(1)) * (1 << 30 if size.group(2) == "GB" else 1 << 20),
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
                with open(os.path.join(device_dir, name)) as handle:
                    value = handle.read().strip()
            except OSError:
                value = None
            if value is None:
                return None
            number = re.match(r"([0-9.]+)", value)
            link[key] = (float(number.group(1)) if key.startswith("speed") else int(number.group(1))) if number else None
        return link

    def signatures(self, device):
        out = self.run(["wipefs", "--no-act", "--json", f"/dev/{device}"])
        if out is None:
            return None
        try:
            found = json.loads(out).get("signatures", []) if out.strip() else []
        except ValueError:
            self.note("unreadable", f"/dev/{device}", "wipefs printed no JSON")
            return None
        result = []
        for s in found:
            kind = re.sub(r"[^a-z0-9_]", "_", str(s.get("type", "unknown")).lower())[:32] or "unknown"
            seed = "\0".join(str(s.get(k) or "") for k in ("type", "offset", "uuid", "label"))
            result.append({"device": f"/dev/{device}", "kind": kind,
                           "fingerprint": hashlib.sha256(seed.encode()).hexdigest()[:32]})
        return result

    def storage(self):
        disks = []
        for name in self.listdir("sys/block"):
            if SKIPPED_BLOCK.match(name):
                continue
            base = f"sys/block/{name}"
            dev = self.read(base, "dev") or ""
            props = self.udev("b", dev)
            sectors = self.read(base, "size")
            if not sectors or not sectors.isdigit() or int(sectors) == 0:
                continue
            if not props:
                self.note("no-udev", f"/{base}", "udev's database has no entry: no filter identity")
            kind = "nvme" if name.startswith("nvme") else ("virtio" if name.startswith("vd") else
                   "mmc" if name.startswith("mmcblk") else (props.get("ID_BUS") or "unknown").lower())
            if kind == "ata":
                kind = "sata"
            if props.get("ID_BUS") == "usb" or props.get("ID_USB_DRIVER"):
                kind = "usb"
            partitions = [p for p in self.listdir(base) if p.startswith(name) and self.read(base, p, "partition")]
            signed = []
            for device in [name] + partitions:
                found = self.signatures(device)
                if found is None:
                    signed = None
                    break
                signed += found
            controller = self.path(base, "device")
            link = None
            if kind == "nvme":
                # nvme0n1/device is the controller; its device is the PCI function.
                link = self.pci_link(os.path.join(os.path.realpath(controller), "device"))
            disks.append({
                "name_kernel": name, "kind": kind,
                "model": (self.read(base, "device/model") or props.get("ID_MODEL") or "").strip() or None,
                "size_bytes": int(sectors) * 512,
                "logical_block": int(self.read(base, "queue/logical_block_size") or 0) or None,
                "physical_block": int(self.read(base, "queue/physical_block_size") or 0) or None,
                "rotational": self.read(base, "queue/rotational") == "1",
                "removable": self.read(base, "removable") == "1",
                "udev": {k: props[k] for k in ("ID_SERIAL", "ID_SERIAL_SHORT", "ID_WWN", "ID_MODEL", "ID_PATH", "ID_BUS")
                         if props.get(k)},
                "link": link,
                "signatures": signed,
                "signatures_status": "ok" if signed is not None else "failed",
            })
        if not disks:
            self.note("empty", "/sys/block", "no disk found")
        return disks

    def network(self):
        cards = []
        for name in self.listdir("sys/class/net"):
            base = f"sys/class/net/{name}"
            if name.startswith(VIRTUAL_NET) or not os.path.exists(self.path(base, "device")):
                continue
            ifindex = self.read(base, "ifindex") or ""
            props = self.udev("n", ifindex)
            permanent = self.run(["ethtool", "-P", name])
            permanent = (permanent or "").split("address: ")[-1].strip().lower() or None
            current = (self.read(base, "address") or "").lower() or None
            if permanent in (None, "00:00:00:00:00:00"):
                permanent = None
                self.note("no-permanent-mac", f"/{base}", "ethtool gave no permanent address: the current one is used")
            speed = self.read(base, "speed")
            device = os.path.realpath(self.path(base, "device"))
            cards.append({
                "name_kernel": name,
                "mac_permanent": permanent, "mac_current": current,
                "driver": os.path.basename(os.path.realpath(os.path.join(device, "driver")))
                if os.path.exists(os.path.join(device, "driver")) else None,
                "pci_slot": os.path.basename(device) if re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-9a-f]",
                                                                     os.path.basename(device)) else None,
                "wireless": os.path.isdir(self.path(base, "wireless")),
                "link": {"carrier": self.read(base, "carrier") == "1", "state": self.read(base, "operstate"),
                         "speed_mbps": int(speed) if speed and speed.isdigit() and int(speed) > 0 else None},
                "pci_link": self.pci_link(device),
                "udev": {k: props[k] for k in ("ID_NET_NAME_MAC", "ID_NET_NAME_PATH", "ID_NET_NAME_ONBOARD", "ID_NET_NAME")
                         if props.get(k)},
            })
        if not cards:
            self.note("empty", "/sys/class/net", "no physical network card found")
        return cards

    def management(self):
        return {"ipmi": os.path.exists(self.path("dev/ipmi0")), "mei": os.path.exists(self.path("dev/mei0"))}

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
        return None  # piped through `python3 -` over SSH: no file to hash


def main():
    # The machine's own root only: the tools read the real devices, so a substituted tree would mix two machines.
    json.dump(Collector("/").collect(), sys.stdout, indent=1, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
