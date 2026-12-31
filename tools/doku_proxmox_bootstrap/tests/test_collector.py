"""The discovery collector and the observation contract, offline: a synthetic /sys, /proc and udev database, fake tool
outputs; the observation turned into a deployment input that the generator accepts. Synthetic data only.
"""
import ast
import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, collector, deployment_input, observation  # noqa: E402

SETTINGS = yaml.safe_load((HERE / "fixtures/settings.yaml").read_text())
INPUT = json.loads((HERE / "fixtures/deployment-input.json").read_text())
CLOCK = lambda: (2026, 12, 31, 0, 10, 0, 3, 365, 0)  # noqa: E731
MAC = "02:00:00:00:10:01"

DMIDECODE = """# dmidecode 3.6
Handle 0x0040, DMI type 17, 92 bytes
Memory Device
\tSize: 8 GB
\tLocator: DIMM 0
\tBank Locator: BANK 0
\tType: DDR4
\tSpeed: 2933 MT/s
\tManufacturer: SYN
\tSerial Number: SYN-DIMM-0001
\tPart Number: SYN-PART-8G

Handle 0x0041, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tLocator: DIMM 1
"""
WIPEFS = {
    "/dev/nvme0n1": [{"device": "nvme0n1", "offset": "0x200", "type": "gpt", "uuid": "syn-uuid-gpt", "label": None}],
    "/dev/nvme0n1p1": [{"device": "nvme0n1p1", "offset": "0x438", "type": "ext4", "uuid": "syn-uuid-ext4", "label": "SYNLABEL"}],
    "/dev/sda": [],
    "/dev/sdb": [{"device": "sdb", "offset": "0x8001", "type": "iso9660", "uuid": "syn-uuid-iso", "label": "SYN_LIVE"}],
}


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def synthetic_machine(root):
    """A machine of synthetic parts: one NVMe target candidate with a partition, one SATA disk, the USB stick, a
    loop device, one wired card, one wireless card, the loopback."""
    dmi = {"sys_vendor": "SYN Vendor", "product_name": "SYN Box 1", "product_version": "Default string",
           "product_serial": "SYN-SYS-0001", "product_uuid": "00000000-0000-4000-8000-0000000000AB",
           "product_sku": "SKU", "product_family": "SYN Family", "board_vendor": "SYN Vendor", "board_name": "SYN Board",
           "board_serial": "SYN-BOARD-0001", "board_asset_tag": "To be filled by O.E.M.", "chassis_type": "35",
           "chassis_serial": "Default string", "chassis_asset_tag": "", "bios_vendor": "SYN BIOS",
           "bios_version": "1.0", "bios_date": "01/01/2026"}
    for name, value in dmi.items():
        write(root, f"sys/class/dmi/id/{name}", value + "\n")
    (root / "sys/firmware/efi/efivars").mkdir(parents=True)
    (root / "sys/firmware" / collector.SECURE_BOOT).write_bytes(b"\x06\x00\x00\x00\x01")
    write(root, "sys/class/tpm/tpm0/tpm_version_major", "2\n")
    write(root, "proc/cpuinfo", "".join(f"processor\t: {i}\nmodel name\t: SYN CPU N0000\nphysical id\t: 0\ncore id\t\t: {i}\n"
                                        "flags\t\t: fpu vmx sse\n\n" for i in range(4)))
    write(root, "proc/meminfo", "MemTotal:        8000000 kB\nMemFree: 1 kB\n")
    # NVMe: the block device's device is the controller, whose device is the PCI function with the link.
    pci = root / "sys/devices/pci0000:00/0000:00:1d.0/0000:01:00.0"
    for name, value in (("max_link_speed", "8.0 GT/s PCIe"), ("current_link_speed", "8.0 GT/s PCIe"),
                        ("max_link_width", "4"), ("current_link_width", "2")):
        write(pci, name, value + "\n")
    controller = pci / "nvme/nvme0"
    controller.mkdir(parents=True)
    os.symlink(pci, controller / "device")
    disks = {"nvme0n1": ("259:0", 1000215216, "0", "SYN NVMe 512", controller),
             "sda": ("8:0", 1953525168, "0", "SYN SATA 1000", None),
             "sdb": ("8:16", 60437492, "1", "SYN Stick", None),
             "loop0": ("7:0", 1000, "0", None, None)}
    for name, (dev, sectors, removable, model, device) in disks.items():
        base = root / "sys/block" / name
        write(base, "dev", dev + "\n")
        write(base, "size", f"{sectors}\n")
        write(base, "removable", removable + "\n")
        write(base, "queue/rotational", "0\n" if name.startswith("nvme") else "1\n")
        write(base, "queue/logical_block_size", "512\n")
        write(base, "queue/physical_block_size", "4096\n")
        if device:
            os.symlink(device, base / "device")
        elif model:
            write(base, "device/model", model + "  \n")
    write(root, "sys/block/nvme0n1/nvme0n1p1/partition", "1\n")
    udev = {"b259:0": {"ID_SERIAL": "SYN_NVMe_512_SYN-DISK-0001", "ID_SERIAL_SHORT": "SYN-DISK-0001",
                       "ID_WWN": "eui.0000000000000001", "ID_MODEL": "SYN NVMe 512", "ID_PATH": "pci-0000:01:00.0-nvme-1"},
            "b8:0": {"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0002", "ID_SERIAL_SHORT": "SYN-DISK-0002", "ID_BUS": "ata",
                     "ID_MODEL": "SYN_SATA_1000"},
            "b8:16": {"ID_SERIAL": "SYN_Stick_SYN-STICK-0001", "ID_BUS": "usb", "ID_USB_DRIVER": "usb-storage"},
            "n2": {"ID_NET_NAME_MAC": "enx020000001001", "ID_NET_NAME_PATH": "enp2s0"}}
    for name, props in udev.items():
        write(root, f"run/udev/data/{name}", "".join(f"E:{k}={v}\n" for k, v in props.items()) + "G:systemd\n")
    card_pci = root / "sys/devices/pci0000:00/0000:00:1c.0/0000:02:00.0"
    for name, value in (("max_link_speed", "5.0 GT/s PCIe"), ("current_link_speed", "5.0 GT/s PCIe"),
                        ("max_link_width", "1"), ("current_link_width", "1")):
        write(card_pci, name, value + "\n")
    (card_pci / "driver").mkdir()
    for name, ifindex, mac, device, wireless in (("enp2s0", "2", MAC, card_pci, False),
                                                  ("wlp3s0", "3", "02:00:00:00:10:02", root / "sys/devices/wifi", True),
                                                  ("lo", "1", "00:00:00:00:00:00", None, False)):
        base = root / "sys/class/net" / name
        write(base, "ifindex", ifindex + "\n")
        write(base, "address", mac + "\n")
        write(base, "carrier", "1\n")
        write(base, "operstate", "up\n")
        write(base, "speed", "1000\n")
        if device:
            device.mkdir(parents=True, exist_ok=True)
            os.symlink(device, base / "device")
        if wireless:
            (base / "wireless").mkdir()


class FakeTools:
    def __init__(self, failing=()):
        self.calls, self.failing = [], set(failing)

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[0] in self.failing or argv[-1] in self.failing:
            return 1, ""
        if argv[0] == "dmidecode":
            return 0, DMIDECODE
        if argv[0] == "ethtool":
            return 0, f"Permanent address: {MAC if argv[-1] == 'enp2s0' else '02:00:00:00:10:02'}\n"
        if argv[0] == "wipefs":
            return 0, json.dumps({"signatures": WIPEFS[argv[-1]]}) if WIPEFS[argv[-1]] else ""
        raise AssertionError(argv)


def tree_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        digest.update(str(path.relative_to(root)).encode())
        if path.is_file() and not path.is_symlink():
            digest.update(path.read_bytes())
    return digest.hexdigest()


class Collect(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="doku-collector-test-"))
        self.addCleanup(shutil.rmtree, self.root)
        synthetic_machine(self.root)

    def collect(self, tools=None):
        return collector.Collector(str(self.root), tools or FakeTools()).collect(session="syn-session-0001", clock=CLOCK)

    def test_observation(self):
        before = tree_digest(self.root)
        tools = FakeTools()
        seen = self.collect(tools)
        self.assertEqual(tree_digest(self.root), before, "the collector changed nothing it read")
        observation.check(seen)
        system = seen["identity"]["system"]
        self.assertEqual((system["serial"], system["uuid"], system["version"], system["sku"]),
                         ("SYN-SYS-0001", "00000000-0000-4000-8000-0000000000ab", None, None), "placeholders dropped")
        self.assertEqual(seen["identity"]["baseboard"]["asset_tag"], None)
        self.assertEqual(seen["boot"], {"mode": "uefi", "secure_boot": "enabled", "tpm": {"present": True, "version": 2}})
        self.assertEqual(seen["cpu"], {"model": "SYN CPU N0000", "sockets": 1, "cores": 4, "threads": 4, "virtualization": True})
        self.assertEqual(seen["memory"]["total_bytes"], 8000000 * 1024)
        self.assertEqual([(m["locator"], m["size_bytes"], m["speed_mts"]) for m in seen["memory"]["modules"]],
                         [("DIMM 0", 8 << 30, 2933)], "the empty slot is not a module")
        disks = {d["name_kernel"]: d for d in seen["storage"]}
        self.assertEqual(sorted(disks), ["nvme0n1", "sda", "sdb"], "loop devices are not disks")
        nvme, sata, stick = disks["nvme0n1"], disks["sda"], disks["sdb"]
        self.assertEqual((nvme["kind"], sata["kind"], stick["kind"]), ("nvme", "sata", "usb"))
        self.assertEqual(nvme["link"], {"speed_cap": 8.0, "speed_neg": 8.0, "width_cap": 4, "width_neg": 2})
        self.assertEqual(nvme["size_bytes"], 1000215216 * 512)
        self.assertTrue(stick["removable"])
        self.assertEqual(sata["model"], "SYN SATA 1000")
        self.assertEqual([s["kind"] for s in nvme["signatures"]], ["gpt", "ext4"], "the partition's signature too")
        text = json.dumps(seen)
        for raw in ("syn-uuid-gpt", "syn-uuid-ext4", "SYNLABEL", "SYN_LIVE"):
            self.assertNotIn(raw, text, "signatures leave as fingerprints only")
        cards = seen["network"]
        self.assertEqual([(c["name_kernel"], c["mac_permanent"], c["wireless"]) for c in cards],
                         [("enp2s0", MAC, False), ("wlp3s0", "02:00:00:00:10:02", True)], "the loopback is skipped")
        self.assertEqual(cards[0]["udev"]["ID_NET_NAME_MAC"], "enx020000001001")
        self.assertEqual(cards[0]["pci_slot"], "0000:02:00.0")
        self.assertEqual(seen["anomalies"], [])
        self.assertEqual(sorted({c[0] for c in tools.calls}), ["dmidecode", "ethtool", "wipefs"])
        self.assertTrue(all("--no-act" in c for c in tools.calls if c[0] == "wipefs"))

    def test_failures_are_recorded_and_refused(self):
        seen = self.collect(FakeTools(failing={"/dev/sda", "ethtool"}))
        codes = {a["code"] for a in seen["anomalies"]}
        self.assertTrue({"tool-failed", "no-permanent-mac"} <= codes, codes)
        self.assertEqual({d["name_kernel"]: d["signatures_status"] for d in seen["storage"]}["sda"], "failed")
        self.assertEqual(seen["network"][0]["mac_permanent"], None)
        self.assertEqual(seen["network"][0]["mac_current"], MAC)
        with self.assertRaises(Refused) as caught:
            observation.check(seen)
        self.assertIn("could not be read", str(caught.exception))

    def test_usb_bridge_and_fingerprint_contract(self):
        # A disk in a USB enclosure that udev reports on the ATA bus is still a USB disk.
        write(self.root, "run/udev/data/b8:0", "E:ID_SERIAL=SYN_SATA_1000_SYN-DISK-0002\nE:ID_BUS=ata\nE:ID_USB_DRIVER=uas\n")
        seen = self.collect()
        self.assertEqual({d["name_kernel"]: d["kind"] for d in seen["storage"]}["sda"], "usb")
        # The fingerprint is a contract (approvals are matched against it across runs): SHA-256 of type, offset, UUID
        # and label joined by NUL, the first 32 hex digits.
        nvme = next(d for d in seen["storage"] if d["name_kernel"] == "nvme0n1")
        expected = hashlib.sha256("\0".join(["ext4", "0x438", "syn-uuid-ext4", "SYNLABEL"]).encode()).hexdigest()[:32]
        self.assertEqual(nvme["signatures"][1], {"device": "/dev/nvme0n1p1", "kind": "ext4", "fingerprint": expected})
        self.assertEqual(seen, self.collect(), "the same machine gives the same observation")

    def test_system_version_is_kept(self):
        """Some makers put the product's marketing name in the system version (Lenovo: the model there, the machine
        type in the product name); doku-netbox reads it, so a real value is kept, only a placeholder dropped."""
        write(self.root, "sys/class/dmi/id/product_version", "SYN Station Tiny\n")
        self.assertEqual(self.collect()["identity"]["system"]["version"], "SYN Station Tiny")

    def test_run_refuses_any_other_command(self):
        c = collector.Collector(str(self.root), FakeTools())
        for argv in (["wipefs", "--json", "/dev/sda"], ["wipefs", "-a", "/dev/sda"], ["dd", "if=/dev/zero"],
                     ["dmidecode", "-t", "1"], ["ethtool", "-s", "enp2s0"], ["sh", "-c", "true"]):
            with self.subTest(argv=argv), self.assertRaises(PermissionError):
                c.run(argv)

    def test_the_file_is_self_contained_and_writes_nothing(self):
        source = Path(collector.__file__).read_text()
        tree = ast.parse(source)
        imports = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imports |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 0}
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level], "no relative import")
        self.assertLessEqual(imports, {"hashlib", "json", "os", "re", "subprocess", "sys", "time", "uuid"})
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "open":
                modes = [a.value for a in node.args[1:] if isinstance(a, ast.Constant)]
                modes += [k.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                self.assertFalse([m for m in modes if isinstance(m, str) and set(m) & set("wax+")], "opened for writing")
            if isinstance(node, ast.Attribute) and node.attr in ("remove", "unlink", "rmdir", "mkdir", "makedirs",
                                                                  "rename", "replace", "write", "chmod", "symlink"):
                if node.attr == "write" and getattr(node.value, "attr", None) == "stdout":
                    continue
                self.fail(f"the collector calls {node.attr}")
        self.assertEqual(source.count("subprocess.run("), 1, "one place starts a program: run(), behind ALLOWED")

    def test_unreadable_dmi_and_empty_machine(self):
        empty = Path(tempfile.mkdtemp(prefix="doku-collector-empty-"))
        self.addCleanup(shutil.rmtree, empty)
        seen = collector.Collector(str(empty), FakeTools()).collect(session="syn-session-0002", clock=CLOCK)
        self.assertEqual({a["code"] for a in seen["anomalies"]} >= {"empty", "unreadable"}, True)
        self.assertEqual(seen["boot"]["mode"], "bios")
        observation.check(seen)
        with self.assertRaises(Refused):
            observation.identity(seen)


class Derive(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp(prefix="doku-collector-test-"))
        self.addCleanup(shutil.rmtree, root)
        synthetic_machine(root)
        self.seen = collector.Collector(str(root), FakeTools()).collect(session="syn-session-0001", clock=CLOCK)

    def deployment(self, approve_all=True):
        nvme = next(d for d in self.seen["storage"] if d["name_kernel"] == "nvme0n1")
        approved = [s["fingerprint"] for s in nvme["signatures"]] if approve_all else []
        document = copy.deepcopy(INPUT)
        document["target"]["identity"] = observation.identity(self.seen)
        document["source"]["observation"] = observation.source(self.seen)
        document["disks"] = observation.disks(self.seen, {"SYN-DISK-0001"}, approved)
        document["network"]["interfaces"] = observation.interfaces(self.seen, MAC)
        return document

    def test_observation_to_an_accepted_input(self):
        document = self.deployment()
        deployment_input.check(document, SETTINGS["profiles"], SETTINGS["iso"]["release"])
        roles = {d["udev"]["ID_SERIAL"]: (d["role"], d["kind"], d["removable"]) for d in document["disks"]}
        self.assertEqual(roles, {"SYN_NVMe_512_SYN-DISK-0001": ("target", "nvme", False),
                                 "SYN_SATA_1000_SYN-DISK-0002": ("excluded", "sata", False),
                                 "SYN_Stick_SYN-STICK-0001": ("excluded", "usb", True)})
        self.assertEqual(document["target"]["identity"], {"system_serial": "SYN-SYS-0001",
                                                          "system_uuid": "00000000-0000-4000-8000-0000000000ab"})
        self.assertEqual(document["network"]["interfaces"], [{"mac": MAC, "management": True}], "wireless left out")
        self.assertEqual(document["source"]["observation"]["sha256"], observation.digest(self.seen))

    def test_unknown_signature_kinds_become_other(self):
        seen = copy.deepcopy(self.seen)
        nvme = next(d for d in seen["storage"] if d["name_kernel"] == "nvme0n1")
        nvme["signatures"][1]["kind"] = "vmfs_volume_member"
        disks = observation.disks(seen, {"SYN-DISK-0001"}, [s["fingerprint"] for s in nvme["signatures"]])
        self.assertEqual([s["kind"] for s in disks[0]["signatures"]], ["gpt", "other"])
        document = self.deployment()
        document["disks"] = disks
        deployment_input.check(document, SETTINGS["profiles"], SETTINGS["iso"]["release"])

    def test_approvals_only_on_the_target(self):
        stick = next(d for d in self.seen["storage"] if d["name_kernel"] == "sdb")
        disks = observation.disks(self.seen, {"SYN-DISK-0001"}, [s["fingerprint"] for s in stick["signatures"]])
        self.assertEqual([d["approved_for_destruction"] for d in disks], [[], [], []],
                         "an excluded disk's signature is never approved, whatever the caller passes")

    def test_unapproved_signatures_are_refused_downstream(self):
        with self.assertRaises(Refused) as caught:
            deployment_input.check(self.deployment(approve_all=False), SETTINGS["profiles"], SETTINGS["iso"]["release"])
        self.assertIn("not approved for destruction", str(caught.exception))

    def test_refusals(self):
        with self.assertRaises(Refused):
            observation.disks(self.seen, {"SYN-NOT-THERE"})
        with self.assertRaises(Refused):
            observation.interfaces(self.seen, "02:00:00:00:99:99")
        broken = copy.deepcopy(self.seen)
        broken["storage"][0]["kind"] = "floppy"
        with self.assertRaises(Refused):
            observation.disks(broken, {"SYN-DISK-0001"})
        broken = copy.deepcopy(self.seen)
        broken["storage"][1]["udev"] = {}
        with self.assertRaises(Refused):
            observation.disks(broken, {"SYN-DISK-0001"})
        broken = copy.deepcopy(self.seen)
        broken["schema"] = "doku.hardware-observation/2"
        with self.assertRaises(Refused):
            observation.check(broken)

    def test_check_observation_command(self):
        import contextlib
        import io
        from doku_proxmox_bootstrap import cli
        path = Path(tempfile.mkdtemp(prefix="doku-collector-cli-")) / "observation.json"
        self.addCleanup(shutil.rmtree, path.parent)
        path.write_text(json.dumps(self.seen))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["check-observation", "--observation", str(path)]), 0)
        text = out.getvalue()
        for words in ("system serial read, UUID read", "nvme0n1: nvme, 512.1 GB, ID_SERIAL=SYN_NVMe_512_SYN-DISK-0001",
                      "sdb: usb", ", removable", "enp2s0: 02:00:00:00:10:01, carrier, 1000 Mb/s", "wlp3s0", "(wireless)",
                      "anomalies: 0"):
            self.assertIn(words, text)
        broken = copy.deepcopy(self.seen)
        broken["storage"][0]["signatures_status"] = "failed"
        path.write_text(json.dumps(broken))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["check-observation", "--observation", str(path)]), 1)

    def test_digest_changes_with_the_machine(self):
        other = copy.deepcopy(self.seen)
        other["storage"][0]["size_bytes"] += 512
        self.assertNotEqual(observation.digest(other), observation.digest(self.seen))


if __name__ == "__main__":
    unittest.main()
