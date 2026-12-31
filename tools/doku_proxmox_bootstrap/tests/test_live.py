"""The live-stick discovery route (#1107 step 3, comment 4769): the console dialogue against a simulated live system,
the transcript's reading, the verdicts and the report. Synthetic values only."""
import base64
import copy
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from doku_proxmox_bootstrap import Refused, live, observation  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures/hardware-observation.json"
OLD = "0QEMU_QEMU_HARDDISK_drive-scsi1"
STICK = "0QEMU_QEMU_HARDDISK_drive-scsi2"
KERNEL = "/live/vmlinuz-6.12.117+deb13-amd64"
INITRD = "/live/initrd.img-6.12.117+deb13-amd64"
STOCK = "boot=live components quiet splash findiso=${iso_path}"
BEFORE, AFTER = "a" * 64, "b" * 64
LINE = live.kernel_line(KERNEL, STOCK)
# lvs in the live system with the old disk's group seen and left alone (lv_attr's fifth character `-`).
INACTIVE = "  pve data          twi---tz--\n  pve root          -wi-------\n  pve swap          -wi-------\n  pve vm-100-disk-0 Vwi---tz--"
# As seen on the VM (2026-12-31): the stock live system activates the group.
ACTIVE = "  pve data          twi-a-tz--\n  pve root          -wi-a-----\n  pve swap          -wi-a-----\n  pve vm-100-disk-0 Vwi-a-tz--"


def vm_disk(name, serial, kinds, size):
    signatures = [{"device": f"/dev/{name}{'' if i == 0 else i}", "kind": kind, "fingerprint": f"{i:032x}"}
                  for i, kind in enumerate(kinds)]
    return {"name_kernel": name, "kind": "scsi", "model": "QEMU HARDDISK", "size_bytes": size, "logical_block": 512,
            "physical_block": 512, "rotational": True, "removable": False,
            "udev": {"ID_SERIAL": serial, "ID_MODEL": "QEMU_HARDDISK", "ID_BUS": "scsi"}, "link": None,
            "signatures": signatures, "signatures_status": "ok"}


def vm_observation():
    """The synthetic fixture with the VM's three disks: the OS disk, the old Proxmox VE disk and the stick."""
    seen = json.loads(FIXTURE.read_text())
    seen["storage"] = [vm_disk("sda", "0QEMU_QEMU_HARDDISK_drive-scsi0", ["gpt", "pmbr", "ext4"], 16 * 1024 ** 3),
                       vm_disk("sdb", OLD, ["gpt", "pmbr", "vfat", "lvm2_member"], 8 * 1024 ** 3),
                       vm_disk("sdc", STICK, ["gpt", "pmbr", "vfat"], 1024 ** 3)]
    return observation.check(seen)


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class LiveSystem:
    """A Debian live system behind a VM's serial port, as far as the run sees it: OVMF's lines, GRUB's menu (no timeout,
    drawn on the graphics terminal: nothing on the serial port), its command line once `terminal_output console`, the
    kernel, a login or an autologin, bash with bracketed paste and echo, and the commands the run types."""

    def __init__(self, clock, seen=None, autologin=True, lost_keys=0, lvm=INACTIVE, swaps="", mounts="", missing=(), code=0,
                 obs_text=None, late_line=False, asks_enter=False, lost_word=None, grub_error=None):
        self.clock, self.autologin, self.lost_keys = clock, autologin, lost_keys
        self.late_line, self.asks_enter, self.lost_word, self.grub_error = late_line, asks_enter, lost_word, grub_error
        self.nudges = 0
        self.lvm, self.swaps, self.mounts, self.missing, self.code = lvm, swaps, mounts, missing, code
        payload = json.dumps(seen if seen is not None else vm_observation()).encode()
        self.obs_text = obs_text if obs_text is not None else base64.b64encode(payload).decode()
        self.out = bytearray(b"BdsDxe: loading Boot0002 \"UEFI QEMU DVD-ROM QM00003 \" from PciRoot(0x0)\r\n"
                             b"BdsDxe: starting Boot0002\r\n")
        self.stage, self.line, self.prompt = "menu", b"", "user@debian:~$ "
        self.grub, self.shell, self.raw_keys = [], [], []

    def read(self, timeout):
        if not self.out:
            self.clock.sleep(timeout)
            return b""
        data = bytes(self.out[:700])  # in pieces, so escape sequences and lines arrive split
        del self.out[:700]
        return data

    def emit(self, text):
        self.out += text.encode() if isinstance(text, str) else text

    def write(self, data):
        for value in data:
            self.key(bytes([value]))

    def key(self, byte):
        self.raw_keys.append(byte)
        if self.stage == "off":
            raise AssertionError(f"typed after the power-off: {byte!r}")
        if self.stage == "enter":
            assert byte == b"\r", byte
            self.stage = "off"
            self.emit("reboot: Power down\r\n")
            return
        if self.stage == "menu":
            if byte == b"c" and self.lost_keys:
                self.lost_keys -= 1
            elif byte == b"c":
                self.stage = "grub-hidden"
            elif byte == b"e":
                self.stage = "editor"  # the menu's `e`: what follows lands in the entry editor
            elif byte == b"l":
                raise AssertionError("the menu's hotkey l booted the stock entry")
            return
        if self.stage == "editor":
            if byte == b"\x1b":
                self.stage = "menu"
            return
        if byte == b"\x1b" and self.stage in ("grub-hidden", "grub"):
            self.stage, self.line = "menu", b""
            return
        if byte != b"\r":
            self.line += byte
            return
        line, self.line = self.line.decode(), b""
        getattr(self, "on_" + self.stage.replace("-", "_"))(line)

    def on_grub_hidden(self, line):
        if line == "terminal_output console":
            self.stage = "grub"
            self.emit("\r\ngrub> ")

    def on_grub(self, line):
        self.grub.append(line)
        self.emit(line + "\r\n")
        if self.grub_error and line.startswith(self.grub_error):
            self.emit("error: file `/live/vmlinuz-x' not found.\r\n")
        if line == "boot":
            self.emit("[    0.000000] Linux version 6.12.117+deb13-amd64\r\n\x1b[0;32m  OK  \x1b[0m Reached target.\r\n")
            if self.autologin:
                self.stage = "shell"
                self.emit(f"\x1b[?2004h{self.prompt}")
                if self.late_line:  # a status line after the prompt: the prompt no longer ends the output
                    self.emit("\r\n[   42.000000] systemd[1]: Startup finished in 41.9s.\r\n")
            else:
                self.stage = "login"
                self.emit("\r\nDebian GNU/Linux 13 debian ttyS0\r\n\r\ndebian login: ")
            return
        self.emit("grub> ")

    def on_login(self, line):
        if not line:
            self.emit("\r\ndebian login: ")
        elif line == live.LIVE_USER:
            self.stage = "password"
            self.emit(line + "\r\nPassword: ")

    def on_password(self, line):
        assert line == live.LIVE_LOGIN_WORD
        self.stage = "shell"
        self.emit(f"\r\nThe programs included with the Debian GNU/Linux system are free software\r\n\x1b[?2004h{self.prompt}")

    def section(self, step, name, lines):
        return f"{live.MARK}-{step}-{name}\r\n" + "".join(f"{line}\r\n" for line in lines)

    def on_shell(self, line):
        if not line:
            self.nudges += 1
            self.emit(f"\r\n\x1b[?2004h{self.prompt}")
            return
        self.shell.append(line)
        # bash echoes the line (wrapped as a serial terminal would), then leaves bracketed paste.
        self.emit("\r".join(line[i:i + 80] for i in range(0, len(line), 80)) + "\r\n\x1b[?2004l\r")
        if line == live.SHELL_SETUP:
            self.prompt = "DOKU-PROMPT$ "
        elif line in (live.diagnostics("BOOT"), live.diagnostics("END")):
            step = "BOOT" if line == live.diagnostics("BOOT") else "END"
            tools = [f"missing {t}" if t in self.missing else f"/usr/sbin/{t}" for t in live.TOOLS]
            self.emit(self.section(step, "LVM", self.lvm.splitlines())
                      + self.section(step, "SWAPS", ["Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority",
                                                     *self.swaps.splitlines()])
                      + self.section(step, "MOUNTS", ["/dev/sr0 /run/live/medium iso9660 ro,noatime 0 0",
                                                      "/dev/loop0 /run/live/rootfs/filesystem.squashfs squashfs ro 0 0",
                                                      *self.mounts.splitlines()])
                      + self.section(step, "TOOLS", tools)
                      + self.section(step, "CMDLINE", [f"BOOT_IMAGE={KERNEL} " + " ".join(
                          w.replace("${iso_path}", "") for w in self.grub[0].split()[2:] if w != self.lost_word)])
                      + f"{live.MARK}-{step}-END\r\n")
        elif line == live.OPERATOR[1]:
            self.emit(f"collector exit {self.code}\r\n")
        elif line == live.fetch_observation():
            self.emit(f"{live.MARK}-OBS\r\n{self.obs_text}\r\n{live.MARK}-OBS-END\r\n")
        elif line == live.POWER_OFF:
            self.stage = "enter" if self.asks_enter else "off"
            self.emit("[  OK  ] Reached target poweroff.target.\r\n" + (
                "Please remove the installation medium, then press ENTER: " if self.asks_enter else "reboot: Power down\r\n"))
            return
        elif line not in (live.OPERATOR[0], live.OPERATOR[2]):
            self.emit(f"-bash: {line.split()[0]}: command not found\r\n")
        self.emit(f"\x1b[?2004h{self.prompt}")


def boot(system, clock, **kwargs):
    console = live.Console(system.read, system.write, clock=clock, sleep=clock.sleep)
    live.grub_boot(console, live.kernel_line(KERNEL, STOCK, kwargs.pop("extra", "")), INITRD, **kwargs)
    live.session(console)
    return console


class Dialogue(unittest.TestCase):
    def test_the_whole_run(self):
        clock = Clock()
        system = LiveSystem(clock)
        console = boot(system, clock)
        self.assertEqual(system.grub, [f"linux {KERNEL} boot=live components findiso=${{iso_path}} {live.CONSOLE_PARAMETERS}",
                                       f"initrd {INITRD}", "boot"])
        self.assertEqual(system.stage, "off")
        operator = [t["line"] for t in console.typed if t["by"] == "operator"]
        self.assertEqual(operator, [*live.OPERATOR, live.POWER_OFF])
        self.assertEqual(system.shell, [live.SHELL_SETUP, live.diagnostics("BOOT"), *live.OPERATOR[:2], live.fetch_observation(),
                                        live.OPERATOR[2], live.diagnostics("END"), live.POWER_OFF])
        results = live.checks(console.transcript, BEFORE, BEFORE, OLD, STICK, system.grub[0])
        self.assertEqual(sorted(k for k, v in results.items() if not v["ok"]), [], results)
        self.assertEqual(set(results), {
            "old_disk.unchanged", "live.boot.no_disk_swap", "live.boot.old_disk_unmounted",
            "live.tools", "live.cmdline", "live.end.no_disk_swap", "live.end.old_disk_unmounted",
            "collector.exit", "observation.valid", "observation.old_disk", "observation.stick"})
        self.assertIn("console=ttyS0", results["live.cmdline"]["detail"])
        self.assertNotIn("\x1b", console.transcript)

    def test_a_login_prompt(self):
        clock = Clock()
        system = LiveSystem(clock, autologin=False)
        console = boot(system, clock)
        self.assertEqual([t["line"] for t in console.typed if t["line"] in ("user", "live")], ["user", "live"])
        self.assertEqual(system.stage, "off")

    def test_grub_keys_lost_before_its_menu(self):
        """A `c` that GRUB did not take: the line lands in the menu (whose `e` opens the entry editor, never the `l`
        that boots the stock entry); Escape and another attempt reach the command line."""
        clock = Clock()
        system = LiveSystem(clock, lost_keys=2)
        boot(system, clock)
        self.assertEqual(system.raw_keys.count(b"\x1b"), 2)
        self.assertEqual(system.stage, "off")
        clock = Clock()
        system = LiveSystem(clock, lost_keys=9)
        with self.assertRaisesRegex(Refused, "GRUB's command line did not answer"):
            boot(system, clock)

    def test_a_line_after_the_first_prompt(self):
        """A status line after the first prompt hides it: a carriage return after a quiet minute asks again."""
        clock = Clock()
        system = LiveSystem(clock, late_line=True)
        boot(system, clock)
        self.assertEqual((system.nudges, system.stage), (1, "off"))
        clock = Clock()
        system = LiveSystem(clock, late_line=True, autologin=True)
        console = live.Console(system.read, system.write, clock=clock, sleep=clock.sleep)
        system.out.clear()
        with self.assertRaisesRegex(Refused, "within"):
            live.first_prompt(console, 300)
        self.assertGreaterEqual(clock.now, 300)

    def test_grub_errors(self):
        for command in ("linux", "initrd"):
            clock = Clock()
            with self.subTest(command), self.assertRaisesRegex(Refused, f"GRUB refused {command}"):
                boot(LiveSystem(clock, grub_error=command), clock)

    def test_the_power_off_asks_for_enter(self):
        clock = Clock()
        system = LiveSystem(clock, asks_enter=True)
        console = boot(system, clock)
        self.assertEqual(system.stage, "off")
        self.assertEqual([t["line"] for t in console.typed if t["by"] == "operator"], [*live.OPERATOR, live.POWER_OFF, ""])
        self.assertIn("Enter, when asked to remove the medium", live.report({"typed": console.typed, "checks": {}}))

    def test_the_old_volumes_are_the_scripts(self):
        for volume in live.OLD_VOLUMES:
            self.assertRegex(live.OLD_DISK, rf"-n {volume} " if volume != "vm-100-disk-0" else r"-n vm-100-disk-0 ")

    def test_extra_parameters(self):
        clock = Clock()
        system = LiveSystem(clock)
        boot(system, clock, extra="nolvm")
        self.assertTrue(system.grub[0].endswith(f"{live.CONSOLE_PARAMETERS} nolvm"))
        for bad in ("a;b", "x\ny", "$(id)", "a b c d e f g h i", "", " x"):
            if bad:
                with self.assertRaises(Refused):
                    live.kernel_line(KERNEL, STOCK, bad)
        self.assertNotIn("quiet", live.kernel_line(KERNEL, STOCK))
        self.assertNotIn("splash", live.kernel_line(KERNEL, STOCK))

    def test_one_line_at_a_time(self):
        console = live.Console(lambda t: b"", lambda d: None, clock=Clock())
        with self.assertRaises(Refused):
            console.line("a\nb")

    def test_a_silent_console_times_out(self):
        clock = Clock()
        console = live.Console(lambda t: clock.sleep(t) or b"", lambda d: None, clock=clock)
        with self.assertRaisesRegex(Refused, "within 30 s"):
            console.expect([live.PROMPT], 30)


class Verdicts(unittest.TestCase):
    def run_with(self, before=BEFORE, after=BEFORE, extra="", **kwargs):
        clock = Clock()
        system = LiveSystem(clock, **kwargs)
        console = boot(system, clock, extra=extra)
        results = live.checks(console.transcript, before, after, OLD, STICK, system.grub[0])
        return sorted(k for k, v in results.items() if not v["ok"]), results

    def test_each_failure_is_its_own(self):
        broken = vm_observation()
        broken["storage"][1]["signatures"] = [s for s in broken["storage"][1]["signatures"] if s["kind"] != "lvm2_member"]
        unread = vm_observation()
        unread["storage"][2].update(signatures=None, signatures_status="failed")
        cases = {
            "the old disk changed": ({"after": AFTER}, ["old_disk.unchanged"]),
            # The old disk's group activated, or not seen: recorded, not a failure (measured: the live system activates
            # it and writes nothing; the hash decides).
            "pve activated": ({"lvm": ACTIVE}, []),
            "lvs saw nothing": ({"lvm": ""}, []),
            "a word of the kernel line lost": ({"lost_word": "console=ttyS0,115200n8"}, ["live.cmdline"]),
            "boot=live lost": ({"lost_word": "boot=live"}, ["live.cmdline"]),
            "swap on the old disk": ({"swaps": "/dev/dm-1  partition  524284  0  -2"},
                                     ["live.boot.no_disk_swap", "live.end.no_disk_swap"]),
            "a partition of the old disk mounted": ({"mounts": "/dev/sdb1 /boot/efi vfat ro 0 0"},
                                                    ["live.boot.old_disk_unmounted", "live.end.old_disk_unmounted"]),
            "its root volume mounted": ({"mounts": "/dev/mapper/pve-root /mnt ext4 ro 0 0"},
                                        ["live.boot.old_disk_unmounted", "live.end.old_disk_unmounted"]),
            "a tool missing": ({"missing": ("ethtool",)}, ["live.tools"]),
            "the collector failed": ({"code": 1}, ["collector.exit"]),
            "the observation mangled": ({"obs_text": "@@not base64@@"},
                                        ["live.boot.old_disk_unmounted", "live.end.old_disk_unmounted", "observation.read"]),
            "the old disk without its volume group": ({"seen": broken}, ["observation.old_disk"]),
            "the stick unread": ({"seen": unread}, ["observation.stick"]),
        }
        for name, (kwargs, failed) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.run_with(**kwargs)[0], failed)
        failed, results = self.run_with(extra="nolvm", lost_word="nolvm")
        self.assertEqual(failed, ["live.cmdline"])
        self.assertIn("missing: nolvm", results["live.cmdline"]["detail"])
        self.assertEqual(self.run_with(extra="nolvm")[0], [])
        twice = vm_observation()
        twice["storage"].append({**copy.deepcopy(twice["storage"][1]), "name_kernel": "sdd"})
        self.assertEqual(self.run_with(seen=twice)[0], ["observation.old_disk"])
        # zram swap and the live medium's own mounts are not the old disk's.
        self.assertEqual(self.run_with(swaps="/dev/zram0  partition  1000  0  100", mounts="/dev/sdc1 /mnt vfat rw 0 0")[0], [])

    def test_an_invalid_observation(self):
        bad = vm_observation()
        bad["schema"] = "something/else"
        failed, results = self.run_with(seen=bad)
        self.assertIn("observation.valid", failed)
        self.assertIn("hardware observation refused", results["observation.valid"]["detail"])

    def test_no_state_read(self):
        results = live.checks("nothing came", BEFORE, BEFORE, OLD, STICK, LINE)
        self.assertEqual(sorted(k for k, v in results.items() if not v["ok"]),
                         ["collector.exit", "live.boot.state_read", "live.end.state_read", "observation.read"])
        self.assertFalse(live.checks("", "", BEFORE, OLD, STICK, LINE)["old_disk.unchanged"]["ok"])

    def test_tools_not_read(self):
        clock = Clock()
        transcript = boot(LiveSystem(clock), clock).transcript.replace(f"\n{live.MARK}-BOOT-CMDLINE\n", "\n")
        results = live.checks(transcript, BEFORE, BEFORE, OLD, STICK, LINE)
        self.assertEqual(sorted(k for k, v in results.items() if not v["ok"]), ["live.cmdline", "live.tools"])
        self.assertEqual(results["live.tools"]["detail"], "missing: not read")

    def test_markers_in_the_typed_line_are_not_sections(self):
        echoed = live.diagnostics("BOOT") + "\n"
        self.assertIsNone(live.section(echoed, "BOOT", "LVM", "SWAPS"))
        self.assertEqual(live.state(echoed, "BOOT")["volumes"], None)

    def test_cmdline_check(self):
        self.assertTrue(live.cmdline_check("BOOT_IMAGE=/k boot=live components findiso= x", "linux /k boot=live components findiso=${iso_path} x")["ok"])
        self.assertFalse(live.cmdline_check("BOOT_IMAGE=/k components", "linux /k components")["ok"], "boot=live is always required")
        self.assertFalse(live.cmdline_check(None, LINE)["ok"])
        self.assertIn("missing: x", live.cmdline_check("boot=live components", "linux /k boot=live components x")["detail"])

    def test_clean(self):
        self.assertEqual(live.clean("\x1b[?2004l\rDOKU-RUN-BOOT-LVM\r\n\x1b[0;32mok\x1b[0m\r\n"), "DOKU-RUN-BOOT-LVM\nok\n")
        self.assertEqual(live.clean("progress 10%\rprogress 100%\n"), "progress 100%\n")


class Observations(unittest.TestCase):
    def seen(self, **kwargs):
        clock = Clock()
        return live.observations(boot(LiveSystem(clock, **kwargs), clock).transcript)

    def test_the_volume_group(self):
        self.assertEqual(set(self.seen()), {"live.boot.pve_volumes", "live.end.pve_volumes"})
        cases = {
            "inactive": ({}, False, "not activated: data, root, swap, vm-100-disk-0 listed, all inactive"),
            "activated": ({"lvm": ACTIVE}, True, "activated: pve/data (twi-a-tz--), pve/root (-wi-a-----), "
                                                   "pve/swap (-wi-a-----), pve/vm-100-disk-0 (Vwi-a-tz--)"),
            "one suspended": ({"lvm": INACTIVE.replace("Vwi---tz--", "Vwi-s-tz--")}, True,
                              "activated: pve/vm-100-disk-0 (Vwi-s-tz--)"),
            "nothing listed": ({"lvm": ""}, None, "not read; not listed: pve/data, pve/root, pve/swap, pve/vm-100-disk-0"),
            "lvs failed": ({"lvm": "sudo: lvs: command not found"}, None, "not read; not listed: pve/data, pve/root, "
                                                                        "pve/swap, pve/vm-100-disk-0"),
            "one not listed, rest inactive": ({"lvm": INACTIVE.rsplit("\n", 1)[0]}, None,
                                              "not read; not listed: pve/vm-100-disk-0"),
            "one not listed, one active": ({"lvm": ACTIVE.rsplit("\n", 1)[0]}, True,
                                           "activated: pve/data (twi-a-tz--), pve/root (-wi-a-----), pve/swap (-wi-a-----); "
                                           "not listed: pve/vm-100-disk-0"),
        }
        for name, (kwargs, activated, detail) in cases.items():
            with self.subTest(name):
                for at in ("boot", "end"):
                    found = self.seen(**kwargs)[f"live.{at}.pve_volumes"]
                    self.assertEqual((found["activated"], found["detail"]), (activated, detail))
        lines = self.seen(lvm=ACTIVE)["live.boot.pve_volumes"]["lines"]
        self.assertEqual(lines, [line.strip() for line in ACTIVE.splitlines()])
        self.assertEqual(live.observations("nothing came"), {
            f"live.{at}.pve_volumes": {"activated": None, "detail": "not read", "lines": None} for at in ("boot", "end")})

    def test_in_the_report(self):
        text = live.report({"status": "ok", "checks": {}, "observations": self.seen(lvm=ACTIVE)})
        self.assertIn("**Observed** (recorded, does not decide the run)", text)
        self.assertIn("- `live.boot.pve_volumes`: activated: pve/data (twi-a-tz--)", text)
        self.assertIn("  - `pve root          -wi-a-----`", text)
        self.assertIn(": passed**", text)
        self.assertNotIn("Observed", live.report({"status": "ok", "checks": {}}))


class Report(unittest.TestCase):
    def test_report(self):
        clock = Clock()
        console = boot(LiveSystem(clock, code=1), clock)
        result = {"status": "failed", "machine": "lab-disp-02", "image": "debian-live-13.8.0-amd64-standard.iso",
                  "checks": live.checks(console.transcript, BEFORE, BEFORE, OLD, STICK, LINE), "typed": console.typed,
                  "error": "checks failed: collector.exit"}
        text = live.report(result)
        self.assertIn("Live-stick discovery on lab-disp-02: FAILED", text)
        self.assertIn("- `collector.exit`: FAILED: exit 1", text)
        self.assertIn("- `old_disk.unchanged`: ok", text)
        block = text.split("```\n")[1].split("\n```")[0].splitlines()
        self.assertEqual(block, [*live.OPERATOR, live.POWER_OFF])
        self.assertIn("Not provable on a VM", text)
        self.assertIn("Stopped: checks failed", text)
        passed = live.report({**result, "status": "ok", "checks": {"a": {"ok": True, "detail": "x"}}, "error": None})
        self.assertIn(": passed**", passed)


class Settings(unittest.TestCase):
    PINS = {"url": "https://cdimage.example.invalid/debian-cd/13.8.0-live/amd64/iso-hybrid/debian-live-13.8.0-amd64-standard.iso",
            "sha256": "0" * 64, "kernel": KERNEL, "initrd": INITRD, "parameters": STOCK}

    def test_the_pins(self):
        from doku_proxmox_bootstrap import cli
        self.assertEqual(cli.check_live(dict(self.PINS)), self.PINS)
        for key, value in (("url", "http://x.invalid/debian-live-13.8.0-amd64-standard.iso"),
                           ("url", "https://x.invalid/debian-live-13.8.0-amd64-gnome.iso"),
                           ("url", "https://x.invalid/a b/debian-live-13.8.0-amd64-standard.iso"),
                           ("sha256", "0" * 63), ("kernel", "/boot/vmlinuz"), ("initrd", "/live/initrd img"),
                           ("parameters", "components quiet"), ("parameters", "boot=live; reboot")):
            with self.subTest(key=key, value=value), self.assertRaises(Refused):
                cli.check_live({**self.PINS, key: value})
        with self.assertRaisesRegex(Refused, "settings.live: missing"):
            cli.check_live({})


class Scripts(unittest.TestCase):
    def test_they_refuse_any_other_disk(self):
        """The preparation scripts stop at their first lines for a disk that is not one of the VM's extra SCSI disks
        (scsi0 is the VM's own system); nothing else runs."""
        for script in (live.OLD_DISK, live.STICK):
            for disk in ("/dev/sda", "/dev/nvme0n1", "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0",
                         "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1/../../sda", "/dev/disk/by-id/usb-x"):
                done = subprocess.run([shutil.which("bash"), "-c", script, "doku", disk, "1"], capture_output=True, text=True,
                                      timeout=30, env={"PATH": "/nonexistent"})
                self.assertEqual((done.returncode, done.stderr.strip()), (2, f"refused: {disk}"))

    def test_operator_lines(self):
        """The operator's lines: the stick by its label, the collector as root writing nowhere but stdout, which the
        user's shell sends to the stick."""
        mount, collect, unmount = live.OPERATOR
        self.assertIn(f"LABEL={live.STICK_LABEL}", mount)
        self.assertTrue(collect.startswith("sudo python3 -I -B /mnt/collector.py > /mnt/observation.json"))
        self.assertIn(f"-n {live.STICK_LABEL} ", live.STICK)
        self.assertEqual(unmount, "sync; sudo umount /mnt")
        for line in live.OPERATOR:
            self.assertNotIn(live.MARK, line)


if __name__ == "__main__":
    unittest.main()
