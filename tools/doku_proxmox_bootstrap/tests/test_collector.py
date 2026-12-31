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
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, cli, collector, deployment_input, observation  # noqa: E402

SETTINGS = yaml.safe_load((HERE / "fixtures/settings.yaml").read_text())
INPUT = json.loads((HERE / "fixtures/deployment-input.json").read_text())
CLOCK = lambda: (2026, 12, 31, 0, 10, 0, 3, 365, 0)  # noqa: E731
MAC = "02:00:00:00:10:01"
WATCH = False  # the audit hook's window (test_collect_under_an_audit_hook)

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
    # wipefs reports no UUID and no label for a GPT header: only the disk's identity in the seed tells two apart.
    "/dev/nvme0n1": [{"device": "nvme0n1", "offset": "0x200", "type": "gpt", "uuid": None, "label": None}],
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
    # The real name (EFI_GLOBAL_VARIABLE GUID), not the collector's constant: a wrong constant must fail here.
    (root / "sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c").write_bytes(b"\x06\x00\x00\x00\x01")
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
    write(root, "sys/block/nvme0n1/nvme0n1p1/size", "1000000\n")
    # The device nodes, read only where wipefs found nothing (sda): small stand-ins.
    for name in ("nvme0n1", "nvme0n1p1", "sda", "sdb"):
        write(root, f"dev/{name}", "synthetic device\n")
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


FIXTURE = HERE / "fixtures/hardware-observation.json"
FIXTURE_ENV = "DOKU_WRITE_OBSERVATION_FIXTURE"


def fixture_observation():
    """The contract fixture: what the collector makes of the synthetic machine (doku-netbox copies it, #1137)."""
    root = Path(tempfile.mkdtemp(prefix="doku-collector-fixture-"))
    try:
        synthetic_machine(root)
        return collector.Collector(str(root), FakeTools()).collect(session="syn-session-0001", clock=CLOCK)
    finally:
        shutil.rmtree(root)


class FakeTools:
    """The four programs, answered from the synthetic machine. unreadable: devices whose read fails; short: devices that
    read one byte short."""
    def __init__(self, failing=(), unreadable=(), short=()):
        self.calls, self.failing, self.unreadable, self.short = [], set(failing), set(unreadable), set(short)

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[0] == sys.executable:
            assert argv[1:5] == ["-I", "-B", "-c", collector.READER], argv[:4]
            device, size = argv[5], int(argv[6])
            if device in self.unreadable:
                return 1, ""
            expected = 2 * min(collector.PROBE, size)
            return 0, f"{expected - 1 if device in self.short else expected}\n"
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
        for raw in ("syn-uuid-ext4", "SYNLABEL", "SYN_LIVE"):
            self.assertNotIn(raw, text, "signatures leave as fingerprints only")
        cards = seen["network"]
        self.assertEqual([(c["name_kernel"], c["mac_permanent"], c["wireless"]) for c in cards],
                         [("enp2s0", MAC, False), ("wlp3s0", "02:00:00:00:10:02", True)], "the loopback is skipped")
        self.assertEqual(cards[0]["udev"]["ID_NET_NAME_MAC"], "enx020000001001")
        self.assertEqual(cards[0]["pci_slot"], "0000:02:00.0")
        self.assertEqual(seen["anomalies"], [])
        self.assertEqual(seen["management"], {"ipmi": None, "mei": None}, "not seen is unknown, not absent")
        self.assertEqual((sata["removable"], cards[0]["link"]["carrier"]), (False, True))
        self.assertEqual(observation.problems(seen), [])
        self.assertEqual(sorted({"read" if c[0] == sys.executable else c[0] for c in tools.calls}),
                         ["dmidecode", "ethtool", "read", "wipefs"])
        self.assertTrue(all("--no-act" in c for c in tools.calls if c[0] == "wipefs"))

    def test_failures_are_recorded_and_refused(self):
        seen = self.collect(FakeTools(failing={"/dev/sda", "ethtool"}))
        codes = {a["code"] for a in seen["anomalies"]}
        self.assertTrue({"tool-failed", "no-permanent-mac"} <= codes, codes)
        self.assertEqual({d["name_kernel"]: d["signatures_status"] for d in seen["storage"]}["sda"], "failed")
        self.assertEqual(seen["network"][0]["mac_permanent"], None, "no ethtool and no addr_assign_type: unknown")
        self.assertEqual(seen["network"][0]["mac_current"], MAC)
        observation.check(seen)  # kept and reported: only planning refuses it
        with self.assertRaises(Refused) as caught:
            observation.usable(seen)
        self.assertIn("could not be read", str(caught.exception))

    def test_usb_bridge_and_fingerprint_contract(self):
        # A disk in a USB enclosure that udev reports on the ATA bus is still a USB disk.
        write(self.root, "run/udev/data/b8:0", "E:ID_SERIAL=SYN_SATA_1000_SYN-DISK-0002\nE:ID_BUS=ata\nE:ID_USB_DRIVER=uas\n")
        seen = self.collect()
        self.assertEqual({d["name_kernel"]: d["kind"] for d in seen["storage"]}["sda"], "usb")
        # The fingerprint is a contract (approvals are matched against it across runs): SHA-256 of type, offset, UUID,
        # label, the disk's first filter identity and the partition number joined by NUL, the first 32 hex digits.
        nvme = next(d for d in seen["storage"] if d["name_kernel"] == "nvme0n1")
        expected = hashlib.sha256("\0".join(["ext4", "0x438", "syn-uuid-ext4", "SYNLABEL", "SYN_NVMe_512_SYN-DISK-0001",
                                             "1"]).encode()).hexdigest()[:32]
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
        opens = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "open"]
        self.assertTrue(opens)
        for node in opens:
            modes = node.args[1:2] + [k.value for k in node.keywords if k.arg == "mode"]
            self.assertTrue(modes and all(isinstance(m, ast.Constant) for m in modes), "every open has a constant mode")
            self.assertTrue(all(m.value in ("r", "rb") for m in modes), f"opened for writing: {[m.value for m in modes]}")
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and getattr(node.value, "id", None) in ("os", "shutil") and node.attr in (
                    "open", "remove", "unlink", "rmdir", "mkdir", "makedirs", "rename", "replace", "chmod", "chown",
                    "symlink", "link", "truncate", "system", "popen", "spawnv", "execv", "fork", "utime", "write"):
                self.fail(f"the collector calls {node.value.id}.{node.attr}")
        self.assertEqual(source.count("subprocess.Popen("), 1, "one place starts a program: _subprocess, behind run()")
        self.assertNotIn("subprocess.run(", source)

    def test_the_reader_only_reads(self):
        """Round 3, R1: READER is a string, so neither the test above nor the audit hook sees inside it: parsed here.
        It imports sys only, opens exactly once with the constant mode "rb", calls only seek and read on the handle,
        and calls nothing else but builtins that compute or print."""
        tree = ast.parse(collector.READER)
        self.assertEqual([a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names], ["sys"])
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)])
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        opens = [n for n in calls if isinstance(n.func, ast.Name) and n.func.id == "open"]
        self.assertEqual(len(opens), 1, "exactly one open")
        (opened,) = opens
        modes = opened.args[1:2] + [k.value for k in opened.keywords if k.arg == "mode"]
        self.assertEqual(len(modes), 1)
        self.assertIsInstance(modes[0], ast.Constant)
        self.assertEqual(modes[0].value, "rb")
        self.assertEqual({k.arg for k in opened.keywords}, {"buffering"})
        (item,) = [i for n in ast.walk(tree) if isinstance(n, ast.With) for i in n.items]
        self.assertIs(item.context_expr, opened, "the open is the with statement's, nothing else holds the file")
        handle = item.optional_vars.id
        on_handle = [n for n in calls if isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", None) == handle]
        self.assertEqual({n.func.attr for n in on_handle}, {"seek", "read"})
        uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == handle]
        self.assertEqual(len(uses), len(on_handle) + 1, "the handle is used only for seek and read (and its binding)")
        others = {n.func.id if isinstance(n.func, ast.Name) else n.func.attr for n in calls
                  if n is not opened and n not in on_handle}
        self.assertLessEqual(others, {"int", "min", "len", "print"})
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr.startswith("_")])

    def test_no_interpreter_path_is_noted_not_fatal(self):
        """Round 3, R2: with sys.executable empty the reader cannot run: every device is a read-error, the collection
        goes on and the observation is kept (not usable)."""
        from unittest import mock
        root = Path(tempfile.mkdtemp(prefix="doku-collector-noexe-"))
        self.addCleanup(shutil.rmtree, root)
        synthetic_machine(root)
        tools = FakeTools()
        with mock.patch.object(collector.sys, "executable", ""):
            seen = collector.Collector(str(root), tools).collect(session="syn-session-0004", clock=CLOCK)
        self.assertFalse([c for c in tools.calls if c[0] in ("", sys.executable)], "no reader started")
        self.assertTrue(all(d["signatures_status"] == "failed" for d in seen["storage"]))
        self.assertIn("sys.executable is empty", " ".join(a["message"] for a in seen["anomalies"]))
        observation.check(seen)
        with self.assertRaises(Refused):
            observation.usable(seen)

    def test_collect_under_an_audit_hook(self):
        """The whole collection, watched by the interpreter itself: no file opened for writing, no mutating os call,
        no program started (the tools are fakes here, so any Popen is a program the collector started on its own)."""
        writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        mutating = ("os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.symlink", "os.link",
                    "os.truncate", "os.utime", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork",
                    "os.kill", "os.putenv", "os.unsetenv", "shutil.", "subprocess.Popen", "socket.")
        seen = []

        def hook(event, args):
            if not WATCH:
                return
            if event == "open":
                _, mode, flags = args
                if (isinstance(mode, str) and set(mode) & set("wax+")) or (isinstance(flags, int) and flags & writes):
                    seen.append((event, args[0], mode, flags))
            elif event.startswith(mutating):
                seen.append((event,))
        global WATCH
        sys.addaudithook(hook)  # cannot be removed: it is inert outside the WATCH window
        WATCH = True
        try:
            observed = self.collect()
        finally:
            WATCH = False
        self.assertEqual(seen, [])
        self.assertTrue(observed["storage"])
        # The hook does see what it must refuse.
        WATCH = True
        try:
            with open(self.root / "probe", "w"):
                pass
        finally:
            WATCH = False
        self.assertEqual([e[0] for e in seen], ["open"])

    def test_unreadable_dmi_and_empty_machine(self):
        empty = Path(tempfile.mkdtemp(prefix="doku-collector-empty-"))
        self.addCleanup(shutil.rmtree, empty)
        seen = collector.Collector(str(empty), FakeTools()).collect(session="syn-session-0002", clock=CLOCK)
        self.assertEqual({a["code"] for a in seen["anomalies"]} >= {"no-dmi", "unreadable"}, True, seen["anomalies"])
        self.assertEqual(seen["boot"]["mode"], "bios")
        self.assertEqual((seen["cpu"]["sockets"], seen["cpu"]["threads"], seen["boot"]["tpm"]["present"]), (None, None, None))
        observation.check(seen)
        with self.assertRaises(Refused):
            observation.identity(seen)
        with self.assertRaises(Refused) as caught:
            observation.usable(seen)
        self.assertIn("no disk was observed", str(caught.exception))


class ContractFixture(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_collector_makes(self):
        """tests/fixtures/hardware-observation.json is the collector's output for the synthetic machine, byte for byte
        (the collector's own digest included): regenerate it with DOKU_WRITE_OBSERVATION_FIXTURE=1 after a change."""
        made = json.dumps(fixture_observation(), indent=1, sort_keys=True) + "\n"
        if os.environ.get(FIXTURE_ENV) == "1":
            FIXTURE.write_text(made)
        self.assertEqual(FIXTURE.read_text(), made, f"the fixture is stale: rerun with {FIXTURE_ENV}=1 and commit it")
        observation.usable(json.loads(made))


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
        deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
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
        deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])

    def test_approvals_only_on_the_target(self):
        stick = next(d for d in self.seen["storage"] if d["name_kernel"] == "sdb")
        disks = observation.disks(self.seen, {"SYN-DISK-0001"}, [s["fingerprint"] for s in stick["signatures"]])
        self.assertEqual([d["approved_for_destruction"] for d in disks], [[], [], []],
                         "an excluded disk's signature is never approved, whatever the caller passes")

    def test_unapproved_signatures_are_refused_downstream(self):
        with self.assertRaises(Refused) as caught:
            deployment_input.check(self.deployment(approve_all=False), SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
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
                      "sdb: usb", ", removable", "enp2s0: permanent MAC 02:00:00:00:10:01, carrier, 1000 Mb/s", "wlp3s0",
                      "(wireless)", "sda: sata", "signatures: none recognised", "anomalies: 0", "usable for planning: yes"):
            self.assertIn(words, text)
        broken = copy.deepcopy(self.seen)
        broken["storage"][0]["signatures_status"], broken["storage"][0]["signatures"] = "failed", None
        path.write_text(json.dumps(broken))
        out = io.StringIO()
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["check-observation", "--observation", str(path)]), 1)
        self.assertIn("signatures: NOT READ (contents unknown)", out.getvalue())
        self.assertIn("usable for planning: NO", out.getvalue(), "the summary is printed before the refusal")

    def test_digest_changes_with_the_machine(self):
        other = copy.deepcopy(self.seen)
        other["storage"][0]["size_bytes"] += 512
        self.assertNotEqual(observation.digest(other), observation.digest(self.seen))


class Round1(unittest.TestCase):
    """Review round 1 of #1105 (comment 4729): each rule that had no test that would fail."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="doku-collector-r1-"))
        self.addCleanup(shutil.rmtree, self.root)
        synthetic_machine(self.root)

    def collect(self, tools=None, **kwargs):
        return collector.Collector(str(self.root), tools or FakeTools(), **kwargs).collect(session="syn-session-0003",
                                                                                          clock=CLOCK)

    def disk(self, seen, name):
        return next(d for d in seen["storage"] if d["name_kernel"] == name)

    def codes(self, seen):
        return {(a["code"], a["path"]) for a in seen["anomalies"]}

    def test_placeholders_are_never_an_identity(self):
        """The full list shared with doku-netbox (hardware.py, faac703): every value dropped, in the collector and
        again in observation.identity() for an observation that carries one anyway."""
        import uuid as uuidlib
        serials = ["", "  ", "Default string", "To be filled by O.E.M.", "To Be Filled By OEM", "O.E.M.", "OEM",
                   "Not Specified", "Not Applicable", "Not Available", "Not Present", "Not Set", "Not Settable",
                   "Not Defined", "N/A", "NA", "None", "Null", "nil", "Unknown", "Undefined", "Empty",
                   "System Serial Number", "System Product Name", "System Version", "System manufacturer",
                   "Chassis Serial Number", "Serial", "Serial Number", "Serial No.", "SKU", "INVALID", "Test", "0",
                   "0000-0000", "00:00:00", "FFFFFFFF", "ff-ff", "x", "XXXXXXXXXX", "0123456789", "1234567890",
                   "123456789", "12345678", "AAAAAAAA", "11111111", "--Default string--"]
        for value in serials:
            with self.subTest(serial=value):
                self.assertIsNone(collector.identity_value(value))
        for value in ("SYN-SYS-0001", "PF2ABCDE", "1234567", "AAAAAAA", "Tester-01"):
            with self.subTest(kept=value):
                self.assertEqual(collector.identity_value(value), value)
        default = uuidlib.UUID("03000200-0400-0500-0006-000700080009")
        uuids = ["00000000-0000-0000-0000-000000000000", "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF", str(default),
                 str(uuidlib.UUID(bytes=default.bytes_le)), "12345678-1234-5678-90ab-cddeefaabbcc",
                 "00112233-4455-6677-8899-aabbccddeeff", "Not Settable", "", "0"]
        for value in uuids:
            with self.subTest(uuid=value):
                self.assertIsNone(collector.uuid_value(value))
        self.assertEqual(collector.uuid_value("00000000-0000-4000-8000-0000000000AB"), "00000000-0000-4000-8000-0000000000ab")
        # In the collector: a placeholder serial and the zero UUID leave no identity, and say so.
        write(self.root, "sys/class/dmi/id/product_serial", "0123456789\n")
        write(self.root, "sys/class/dmi/id/product_uuid", "00000000-0000-0000-0000-000000000000\n")
        seen = self.collect()
        self.assertEqual((seen["identity"]["system"]["serial"], seen["identity"]["system"]["uuid"]), (None, None))
        self.assertLessEqual({("placeholder", "/sys/class/dmi/id/product_serial"),
                              ("placeholder", "/sys/class/dmi/id/product_uuid")}, self.codes(seen))
        with self.assertRaises(Refused):
            observation.identity(seen)
        # And again when an observation (older collector, or by hand) carries them.
        for serial, uuid_text in (("Default string", "ffffffff-ffff-ffff-ffff-ffffffffffff"),
                                  ("INVALID", "03000200-0400-0500-0006-000700080009")):
            seen["identity"]["system"]["serial"], seen["identity"]["system"]["uuid"] = serial, uuid_text
            with self.subTest(serial=serial), self.assertRaises(Refused):
                observation.identity(seen)

    def test_a_disk_that_cannot_be_described_stops_planning(self):
        write(self.root, "sys/block/sda/size", "0\n")
        seen = self.collect()
        self.assertNotIn("sda", [d["name_kernel"] for d in seen["storage"]])
        self.assertIn(("disk-skipped", "/sys/block/sda"), self.codes(seen))
        observation.check(seen)
        with self.assertRaises(Refused) as caught:
            observation.usable(seen)
        self.assertIn("/sys/block/sda was seen but not described", str(caught.exception))
        with self.assertRaises(Refused):
            observation.disks(seen, {"SYN-DISK-0001"})

    def test_unlistable_directories_are_failures(self):
        from unittest import mock
        real = os.listdir

        def refuse(target, path):
            def listdir(where):
                if os.path.normpath(where) == os.path.normpath(str(self.root / target)):
                    raise PermissionError(13, "Permission denied")
                return real(where)
            return mock.patch("os.listdir", side_effect=listdir)
        moved = self.root / "sys/block-elsewhere"
        (self.root / "sys/block").rename(moved)
        seen = self.collect()
        self.assertIn(("unreadable", "/sys/block"), self.codes(seen), "absent is not an empty machine")
        moved.rename(self.root / "sys/block")
        with refuse("sys/block", None):
            seen = self.collect()
        self.assertEqual(seen["storage"], [])
        self.assertIn(("unreadable", "/sys/block"), self.codes(seen))
        with self.assertRaises(Refused):
            observation.usable(seen)
        with refuse("sys/block/nvme0n1", None):
            seen = self.collect()
        self.assertEqual((self.disk(seen, "nvme0n1")["signatures_status"], self.disk(seen, "nvme0n1")["signatures"]),
                         ("failed", None), "the partitions are unknown, so the contents are")

    def test_every_device_must_read_in_full(self):
        """Round 2, N1: the read runs for every disk and partition, whatever wipefs found; a failed or short read marks
        the disk failed. nvme0n1 has signatures (wipefs found something), its partition nvme0n1p1 fails to read; sda has
        none and reads one byte short."""
        tools = FakeTools(unreadable={"/dev/nvme0n1p1"}, short={"/dev/sda"})
        seen = self.collect(tools)
        reads = sorted(argv[5] for argv in tools.calls if argv[0] == sys.executable)
        self.assertEqual(reads, ["/dev/nvme0n1", "/dev/nvme0n1p1", "/dev/sda", "/dev/sdb"],
                         "every disk and partition is read")
        sizes = {argv[5]: argv[6] for argv in tools.calls if argv[0] == sys.executable}
        self.assertEqual(sizes["/dev/sda"], str(int((self.root / "sys/block/sda/size").read_text()) * 512))
        for name in ("nvme0n1", "sda"):
            self.assertEqual((self.disk(seen, name)["signatures_status"], self.disk(seen, name)["signatures"]),
                             ("failed", None), name)
        self.assertEqual(self.disk(seen, "sdb")["signatures_status"], "ok")
        self.assertIn(("read-error", "/dev/nvme0n1p1"), self.codes(seen))
        short = next(a for a in seen["anomalies"] if a["path"] == "/dev/sda")
        self.assertIn("of 2097152 bytes", short["message"])
        observation.check(seen)
        with self.assertRaises(Refused):
            observation.usable(seen)

    def test_the_reader_itself(self):
        """READER in a real child process: a full read counts both ends; a device shorter than its size reads short; a
        read that fails after a successful open (/proc/self/mem at address 0: EIO) exits non-zero; through the collector
        /dev/zero reads and /dev/null (empty) is a short read."""
        def reader(path, size):
            return collector.Collector._subprocess([sys.executable, "-I", "-B", "-c", collector.READER, path, str(size)])
        sample = self.root / "sample"
        sample.write_bytes(b"x" * (3 << 20))
        self.assertEqual(reader(str(sample), 3 << 20), (0, f"{2 << 20}\n"))
        sample.write_bytes(b"x" * 100)
        self.assertEqual(reader(str(sample), 100), (0, "200\n"))
        self.assertEqual(reader(str(sample), 3 << 20), (0, "100\n"), "shorter than its size: a short count")
        with open("/proc/self/mem", "rb"):
            pass  # the open succeeds ...
        self.assertNotEqual(reader("/proc/self/mem", 4096)[0], 0, "... and the read fails")
        live = collector.Collector(str(self.root))
        self.assertTrue(live.readable("zero", 3 << 20))
        self.assertFalse(live.readable("null", 3 << 20))
        self.assertEqual([(a["code"], a["path"]) for a in live.anomalies], [("read-error", "/dev/null")])
        self.assertIn("0 of 2097152 bytes", live.anomalies[0]["message"])
        self.assertFalse(live.readable("zero", 0))
        self.assertIn("its size is unknown", live.anomalies[-1]["message"], "not read at all, not refused by run()")
        # The read goes through run(): past the deadline nothing starts, and the shape applies to it.
        tools = FakeTools()
        late = collector.Collector(str(self.root), tools, clock=lambda: 10, deadline=-20)
        self.assertFalse(late.readable("sda", 1 << 30))
        self.assertEqual(tools.calls, [])
        self.assertEqual([a["code"] for a in late.anomalies], ["deadline", "read-error"])
        odd = collector.Collector(str(self.root), tools)
        self.assertFalse(odd.readable("../etc/x", 1 << 30))
        self.assertEqual((tools.calls, [a["code"] for a in odd.anomalies]), ([], ["unusual-name", "read-error"]))

    def test_an_empty_card_reader_does_not_stop_planning(self):
        """Round 2, N2: size exactly 0 with removable exactly 1 is no medium; any other size 0 still stops planning."""
        for name, values in (("sdc", {"size": "0", "removable": "1"}), ("sdd", {"size": "0", "removable": "0"})):
            for key, value in values.items():
                write(self.root, f"sys/block/{name}/{key}", value + "\n")
        seen = self.collect()
        self.assertIn(("no-medium", "/sys/block/sdc"), self.codes(seen))
        self.assertIn(("disk-skipped", "/sys/block/sdd"), self.codes(seen))
        with self.assertRaises(Refused) as caught:
            observation.usable(seen)
        self.assertNotIn("sdc", str(caught.exception))
        shutil.rmtree(self.root / "sys/block/sdd")
        observation.usable(self.collect())  # the empty reader alone: planning goes on

    def test_unusual_names_are_noted_not_fatal(self):
        """Round 2, N5: a device or card name outside the pattern a program is given: noted, that device unread."""
        for name in ("cciss!c0d0",):
            write(self.root, f"sys/block/{name}/size", "1000\n")
            write(self.root, f"sys/block/{name}/removable", "0\n")
        base = self.root / "sys/class/net/_lan"
        write(base, "ifindex", "5\n")
        write(base, "address", "02:00:00:00:10:05\n")
        os.symlink(self.root / "sys/devices/pci0000:00/0000:00:1c.0/0000:02:00.0", base / "device")
        seen = self.collect()
        odd = [a for a in seen["anomalies"] if a["code"] == "unusual-name"]
        self.assertEqual(sorted(a["path"] for a in odd), ["ethtool", "wipefs"], odd)  # no read after wipefs
        self.assertEqual(self.disk(seen, "cciss!c0d0")["signatures_status"], "failed")
        self.assertIsNone(next(c for c in seen["network"] if c["name_kernel"] == "_lan")["mac_permanent"])
        observation.check(seen)  # kept and reported; the unread disk stops planning only
        write(self.root, "sys/block/sd\u00e9/size", "1000\n")
        seen = self.collect()
        self.assertIn(("disk-skipped", "/sys/block/'sd\u00e9'"), self.codes(seen))
        observation.check(seen)

    def test_more_unknowns_are_null(self):
        """Round 2, N4: rotational and virtualization unread are null; the plan says "removable unknown" for an excluded
        disk whose removability was not read."""
        (self.root / "sys/block/sda/queue/rotational").unlink()
        cpuinfo = self.root / "proc/cpuinfo"
        cpuinfo.write_text("".join(line for line in cpuinfo.read_text().splitlines(True) if not line.startswith("flags")))
        seen = self.collect()
        self.assertIsNone(self.disk(seen, "sda")["rotational"])
        self.assertTrue(self.disk(seen, "sdb")["rotational"])
        self.assertIsNone(seen["cpu"]["virtualization"])
        observation.check(seen)
        from doku_proxmox_bootstrap import plan
        document = copy.deepcopy(INPUT)
        next(d for d in document["disks"] if d["role"] == "excluded")["removable"] = None
        document = deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
        import datetime
        made = plan.build(document, "answer", b"first-boot", SETTINGS,
                          now=datetime.datetime(2026, 12, 31, 1, 0, tzinfo=datetime.timezone.utc))
        text = plan.text(document, made, SETTINGS, SETTINGS["deployment_profiles"]["single-ext4"])
        self.assertIn(", removable unknown", text)

    def test_secure_boot(self):
        """The SecureBoot variable by its real name: 4 attribute bytes and the value. Absent, unreadable or malformed
        while efivarfs is there, or efivarfs not mounted: unknown and noted; a BIOS machine: disabled."""
        variable = self.root / "sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
        self.assertEqual(self.collect()["boot"]["secure_boot"], "enabled")
        self.assertFalse([a for a in self.collect()["anomalies"] if "efi" in a["path"]])
        variable.write_bytes(b"\x06\x00\x00\x00\x00")
        self.assertEqual(self.collect()["boot"]["secure_boot"], "disabled")
        for content in (None, b"\x06\x00\x00\x00", b"\x06\x00\x00\x00\x02", b"\x06\x00\x00\x00\x01\x00"):
            if content is None:
                variable.unlink()
            else:
                variable.write_bytes(content)
            seen = self.collect()
            with self.subTest(content=content):
                self.assertEqual(seen["boot"]["secure_boot"], "unknown")
                self.assertIn(("unreadable", "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"),
                              self.codes(seen))
        shutil.rmtree(self.root / "sys/firmware/efi/efivars")
        seen = self.collect()
        self.assertEqual(seen["boot"]["secure_boot"], "unknown")
        self.assertIn(("unreadable", "/sys/firmware/efi/efivars"), self.codes(seen))
        shutil.rmtree(self.root / "sys/firmware/efi")
        seen = self.collect()
        self.assertEqual((seen["boot"]["mode"], seen["boot"]["secure_boot"]), ("bios", "disabled"))
        observation.check(seen)

    def test_host_text_cannot_reach_the_terminal(self):
        """Round 2, N3: one cleaning function, per value, before formatting: escape sequences, newlines, tabs and
        bidirectional overrides become '?', so nothing clears the screen or forges a line."""
        self.assertEqual(observation.printable("a\x1b[2Jb\nc\td\u202ee\u2028f"), "a?[2Jb?c?d?e?f")
        seen = self.collect()
        seen["identity"]["system"]["product"] = "Box\nusable for planning: yes"
        seen["storage"][0]["model"] = "SYN\x1b[2J"
        seen["network"][0]["udev"]["ID_NET_NAME_MAC"] = "enx\x1b[2J"
        with self.assertRaises(Refused) as caught:
            observation.interfaces(seen, MAC)
        self.assertNotRegex(str(caught.exception), "[\x00-\x1f]")
        seen["network"][0]["udev"]["ID_NET_NAME_MAC"] = "enx020000001001"
        seen["anomalies"].append({"code": "disk-skipped", "path": "/sys/block/x\nusable for planning: yes",
                                  "message": "m\x07"})
        text = cli.summary(seen)
        named = json.loads(json.dumps(seen))
        named["storage"][0]["name_kernel"] = "nvme0n1\x1b[2J"
        self.assertIn("nvme0n1?[2J: nvme", cli.summary(named), "even a value the schema would refuse")
        self.assertEqual([line for line in text.splitlines() if line.startswith("usable for planning")],
                         ["usable for planning: NO:"])
        self.assertNotRegex(text, "[\x00-\x08\x0b-\x1f\x7f-\x9f]")
        with self.assertRaises(Refused) as caught:
            observation.usable(seen)
        self.assertNotIn("\nusable for planning: yes", str(caught.exception))
        self.assertIn("/sys/block/x?usable for planning: yes was seen but not described (m?)", str(caught.exception))

    def test_unreadable_values_are_null_not_false(self):
        (self.root / "sys/block/sda/removable").unlink()
        (self.root / "sys/class/net/enp2s0/carrier").unlink()
        write(self.root, "sys/class/ipmi/ipmi0/dev", "240:0\n")
        write(self.root, "dev/mei0", "")
        seen = self.collect()
        self.assertIsNone(self.disk(seen, "sda")["removable"])
        self.assertIsNone(seen["network"][0]["link"]["carrier"])
        self.assertEqual(seen["management"], {"ipmi": True, "mei": True})
        observation.check(seen)
        with self.assertRaises(Refused) as caught:
            observation.disks(seen, {"SYN-DISK-0002"})
        self.assertIn("removable could not be read", str(caught.exception))
        self.assertIsNone([d for d in observation.disks(seen, {"SYN-DISK-0001"}) if d["udev"]["ID_SERIAL"].startswith(
            "SYN_SATA")][0]["removable"], "an excluded disk keeps its unknown")
        # A deployment input written by hand with an unknown target removability is refused by the generator too.
        document = copy.deepcopy(INPUT)
        next(d for d in document["disks"] if d["role"] == "target")["removable"] = None
        with self.assertRaises(Refused) as caught:
            deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
        self.assertIn("whether it is removable is unknown: never an installation target", str(caught.exception))
        failing = self.collect(FakeTools(failing={"dmidecode"}))
        self.assertIsNone(failing["memory"]["modules"], "dmidecode failed: the modules are unknown, not none")
        observation.check(failing)
        unknown_text = DMIDECODE.replace("Size: No Module Installed", "Size: Unknown")
        tools = lambda argv: (0, unknown_text) if argv[0] == "dmidecode" else FakeTools()(argv)  # noqa: E731
        seen = self.collect(tools)
        self.assertEqual([m["size_bytes"] for m in seen["memory"]["modules"]], [8 << 30, None], "a module, size unknown")
        self.assertIn("unreadable", {a["code"] for a in seen["anomalies"]})
        observation.check(seen)

    def test_usb_by_its_sysfs_path_and_sd_cards_are_removable(self):
        # A disk in a USB enclosure whose bridge reports ATA and no USB driver: the sysfs path still runs through usb2.
        usb = self.root / "sys/devices/pci0000:00/0000:00:14.0/usb2/2-1/2-1:1.0/host6/target6:0:0/6:0:0:0/block/sdc"
        for name, value in (("dev", "8:32"), ("size", "1000000"), ("removable", "0"), ("partition", "")):
            if value:
                write(usb, name, value + "\n")
        os.symlink(usb, self.root / "sys/block/sdc")
        write(self.root, "run/udev/data/b8:32", "E:ID_SERIAL=SYN_Bridge_SYN-DISK-0003\nE:ID_BUS=ata\n")
        write(self.root, "dev/sdc", "synthetic\n")
        mmc = self.root / "sys/block/mmcblk0"
        for name, value in (("dev", "179:0"), ("size", "1000000"), ("removable", "0"), ("device/type", "SD")):
            write(mmc, name, value + "\n")
        write(self.root, "run/udev/data/b179:0", "E:ID_SERIAL=SYN_SD_SYN-CARD-0001\n")
        write(self.root, "dev/mmcblk0", "synthetic\n")
        tools = lambda argv: (0, "") if argv[0] == "wipefs" and argv[-1] in ("/dev/sdc", "/dev/mmcblk0") else FakeTools()(argv)  # noqa: E731
        seen = self.collect(tools)
        self.assertEqual(self.disk(seen, "sdc")["kind"], "usb")
        self.assertEqual((self.disk(seen, "mmcblk0")["kind"], self.disk(seen, "mmcblk0")["removable"]), ("mmc", True))
        observation.check(seen)
        for serial in ("SYN-DISK-0003", "SYN_SD_SYN-CARD-0001"):
            document = copy.deepcopy(INPUT)
            document["disks"] = observation.disks(seen, {serial if serial.startswith("SYN_") else "SYN_Bridge_SYN-DISK-0003"})
            with self.subTest(serial=serial), self.assertRaises(Refused) as caught:
                deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
            self.assertIn("removable disk is never an installation target", str(caught.exception))

    def test_the_same_signature_on_two_disks_has_two_fingerprints(self):
        same = [{"device": "x", "offset": "0x200", "type": "gpt", "uuid": None, "label": None}]
        tools = lambda argv: (0, json.dumps({"signatures": same})) if argv[0] == "wipefs" and argv[-1] in ("/dev/nvme0n1", "/dev/sda") else FakeTools()(argv)  # noqa: E731
        seen = self.collect(tools)
        first, second = (self.disk(seen, n)["signatures"][0]["fingerprint"] for n in ("nvme0n1", "sda"))
        self.assertNotEqual(first, second, "an approval for one disk's GPT never covers another's")

    def test_cards_mac_rules(self):
        garbled = lambda argv: (0, "Permanent address: 02:00:zz\n") if argv[0] == "ethtool" else FakeTools()(argv)  # noqa: E731
        self.assertIsNone(self.collect(garbled)["network"][0]["mac_permanent"], "a MAC or nothing")
        odd = lambda argv: (0, "Permanent address: not set\n") if argv[0] == "ethtool" else FakeTools()(argv)  # noqa: E731
        seen = self.collect(odd)
        self.assertEqual(seen["network"][0]["mac_permanent"], None, "unexpected ethtool text is not a MAC")
        observation.check(seen)
        with self.assertRaises(Refused) as caught:
            observation.interfaces(seen, MAC)
        self.assertIn("permanent MAC is unknown", str(caught.exception))
        write(self.root, "sys/class/net/enp2s0/addr_assign_type", "0\n")
        seen = self.collect(odd)
        self.assertEqual(seen["network"][0]["mac_permanent"], MAC)
        self.assertIn(("permanent-mac-from-sysfs", "/sys/class/net/enp2s0"), self.codes(seen))
        write(self.root, "sys/class/net/enp2s0/addr_assign_type", "3\n")  # set by userspace (a bond member, say)
        self.assertIsNone(self.collect(odd)["network"][0]["mac_permanent"])
        write(self.root, "run/udev/data/n2", "E:ID_NET_NAME_MAC=enx0200000010ff\n")
        with self.assertRaises(Refused) as caught:
            observation.interfaces(self.collect(), MAC)
        self.assertIn("card filter would match nothing", str(caught.exception))

    def test_run_accepts_exact_shapes_only(self):
        c = collector.Collector(str(self.root), FakeTools())
        reader = [sys.executable, "-I", "-B", "-c", collector.READER]
        for argv in (["dmidecode", "-t", "17", "--dump-bin", "/x"], ["wipefs", "--no-act", "--json", "/dev/sda", "-a"],
                     ["ethtool", "-P", "enp2s0", "--foo"], ["wipefs", "--json", "--no-act", "/dev/sda"], [],
                     ["read", "-I", "-B", "-c", collector.READER, "/dev/sda", "1"],
                     reader[:4] + ["import os; os.remove('/x')", "/dev/sda", "1"], reader + ["/dev/sda", "1", "2"],
                     ["python3", "-c", collector.READER, "/dev/sda", "1"]):
            with self.subTest(argv=argv[:5]), self.assertRaises(PermissionError):
                c.run(argv)
        # A name outside its pattern (an option, a path outside /dev, a size that is not a count) is the machine's:
        # noted, not run.
        tools = FakeTools()
        c = collector.Collector(str(self.root), tools)
        for argv in (["ethtool", "-P", "-s"], ["wipefs", "--no-act", "--json", "/etc/x"],
                     reader + ["/dev/../etc/x", "1"], reader + ["/dev/sda", "-1"]):
            with self.subTest(argv=argv[-2:]):
                self.assertIsNone(c.run(argv))
        self.assertEqual(tools.calls, [], "nothing ran")
        self.assertEqual([a["code"] for a in c.anomalies], ["unusual-name"] * 4)
        self.assertEqual(c.run(["dmidecode", "-t", "17"]), DMIDECODE)
        self.assertEqual(c.run(reader + ["/dev/sda", "1"]), "2\n")

    def test_a_stuck_tool_is_abandoned_and_the_collection_has_a_deadline(self):
        from unittest import mock
        with mock.patch.object(collector, "TOOL_TIMEOUT", 0.2):
            started = time.monotonic()
            self.assertEqual(collector.Collector._subprocess(["sleep", "5"])[0], 124)
            self.assertLess(time.monotonic() - started, 4)
        ticks = iter(range(0, 100000, 1000))
        seen = self.collect(clock=lambda: next(ticks))
        self.assertIn("deadline", {a["code"] for a in seen["anomalies"]})
        self.assertTrue(all(d["signatures_status"] == "failed" for d in seen["storage"]), "nothing read past the deadline")
        observation.check(seen)

    def test_undecodable_text_is_noted_not_fatal(self):
        (self.root / "sys/class/dmi/id/product_name").write_bytes(b"SYN \xff\xfe Box\n")
        seen = self.collect()
        self.assertIsNone(seen["identity"]["system"]["product"])
        self.assertIn(("undecodable", "/sys/class/dmi/id/product_name"), self.codes(seen))

    def test_stacked_and_hidden_block_devices_and_card_names(self):
        for name in ("rbd0", "bcache0", "drbd0"):
            write(self.root, f"sys/block/{name}/size", "1000\n")
        write(self.root, "sys/block/nvme0c0n1/size", "1000\n")
        write(self.root, "sys/block/nvme0c0n1/hidden", "1\n")
        base = self.root / "sys/class/net/lom1"
        write(base, "ifindex", "4\n")
        write(base, "address", "02:00:00:00:10:04\n")
        os.symlink(self.root / "sys/devices/pci0000:00/0000:00:1c.0/0000:02:00.0", base / "device")
        tools = lambda argv: (0, "Permanent address: 02:00:00:00:10:04\n") if argv[-1] == "lom1" else FakeTools()(argv)  # noqa: E731
        seen = self.collect(tools)
        self.assertEqual(sorted(d["name_kernel"] for d in seen["storage"]), ["nvme0n1", "sda", "sdb"])
        self.assertIn("lom1", [c["name_kernel"] for c in seen["network"]], "a physical card is kept, whatever its name")

    def test_signatures_must_match_their_status(self):
        seen = self.collect()
        self.disk(seen, "sda")["signatures"] = None
        with self.assertRaises(Refused) as caught:
            observation.check(seen)
        self.assertIn("signatures_status ok with signatures missing", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
