"""The single-media flow on the stick's live system (#1236 increment 3; the lead's decisions, comment 5488), offline.

A fake live system (FakeHost) stands for the commands; three directories stand for the stick's mounted partitions.
The console is driven by keys through app.handle, as an operator would: one change of the proposed target among the
envelope's candidates before the confirmation (point 4). Each boot of the stick is one call of media.main.
"""
import contextlib
import copy
import curses
import datetime
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, envelope, media, stick  # noqa: E402
from doku_proxmox_bootstrap.tui import app, model, screens  # noqa: E402
from test_envelope import base_plan  # noqa: E402
from test_generator import NOW, PASSWORD, SETTINGS, hashed  # noqa: E402
from test_tui_cli import driven  # noqa: E402
from test_tui_model import NVME, PROFILES, SATA, SEEN, STICK, base_input  # noqa: E402

CONFIRM = ["4", curses.KEY_DOWN, " ", "7", *"syn-pve-01", "\r", "h", app.ESC, "q"]  # the SATA disk instead of the NVMe
LATER = NOW + datetime.timedelta(minutes=10)


def grub_cleared():
    """The block GRUB's own save_env leaves after the menu cleared the flag: next_entry= with nothing after it."""
    return stick.grubenv(True).replace(b"next_entry=install\n", b"next_entry=\n" + b"#" * 7)


PARTUUID = "0a0a0a0a-0000-4000-8000-00000000000{}"


def stick_devices(disk="/dev/sdb", labels=None, uuids=None, tran="usb", rm=True):
    """lsblk's flat listing of one stick: the disk and its five partitions, each with its own UUIDs."""
    labels = dict(media.LABELS) if labels is None else labels
    listing = [{"name": disk, "type": "disk", "pkname": None, "partn": None, "label": None, "uuid": None,
                "partuuid": None, "tran": tran, "rm": rm}]
    for n, label in labels.items():
        listing.append({"name": f"{disk}{n}", "type": "part", "pkname": disk, "partn": n, "label": label,
                        "uuid": (uuids or {}).get(n, f"SYN{n}-{disk[-1].upper()}"), "partuuid": PARTUUID.format(n)
                        if disk == "/dev/sdb" else PARTUUID.format(n).replace("0a0a", "0b0b"), "tran": None, "rm": rm})
    return listing


def internal_disk(disk="/dev/sda", label="", uuid="SYN-ROOT", partuuid=None):
    return [{"name": disk, "type": "disk", "pkname": None, "partn": None, "label": None, "uuid": None, "partuuid": None,
             "tran": "sata", "rm": False},
            {"name": f"{disk}1", "type": "part", "pkname": disk, "partn": 1, "label": label, "uuid": uuid,
             "partuuid": partuuid or "0c0c0c0c-0000-4000-8000-000000000001", "tran": None, "rm": False}]


class FakeHost:
    """The live system's commands: the stick sdb (removable USB) beside an internal disk, the mounts, the collector,
    the power."""

    def __init__(self, root):
        self.root, self.seen, self.events, self.mounted = root, copy.deepcopy(SEEN), [], []
        self.source = "/dev/sdb3"
        self.listing = stick_devices() + internal_disk()
        self.command_line = f"BOOT_IMAGE=/live/vmlinuz boot=live findiso=/live.iso doku.partuuid={PARTUUID.format(3)}"
        self.properties = {"ID_SERIAL": STICK}
        self.collections = 0
        self.links, self.link_reads = {}, 0

    def read_links(self):
        self.link_reads += 1
        return copy.deepcopy(self.links)

    def source_of(self, path):
        assert path == media.FINDISO
        return self.source

    def cmdline(self):
        return self.command_line

    def devices(self):
        return copy.deepcopy(self.listing)

    def udev(self, disk):
        return dict(self.properties)

    def mount(self, device, where, fstype):
        assert where.parent == self.root and where.name in ("boot", "answer", "data"), where
        assert (device, fstype) in (("/dev/sdb1", "vfat"), ("/dev/sdb4", "vfat"), ("/dev/sdb5", "ext4")), (device, fstype)
        self.mounted.append((device, where.name, fstype))

    def collect(self):
        """A fresh reading, as the collector gives one: the same machine, a new session id each time (#1236 review
        5565, M4: a digest then names one reading only)."""
        self.collections += 1
        seen = copy.deepcopy(self.seen)
        if isinstance(seen.get("session"), dict):
            seen["session"]["id"] = f"{seen['session'].get('id')}-{self.collections}"
        return seen

    def sync(self):
        self.events.append("sync")

    def reboot(self):
        self.events.append("reboot")

    def poweroff(self):
        self.events.append("poweroff")

    def settle(self):
        self.settled = getattr(self, "settled", 0) + 1

    def pause(self, prompt):
        self.events.append("pause")
        self.paused = prompt

    answers = ()  # what the operator types when asked (the host name of a bundle), in order

    def ask(self, prompt):
        self.events.append("ask")
        self.asked = prompt
        answers = list(self.answers)
        self.answers = tuple(answers[1:])
        return answers[0] if answers else ""


class TerminalPrompts(unittest.TestCase):
    """Host.pause and Host.ask on a real terminal (a pty; the third single-media run): a key sent the moment the prompt
    shows is the answer, even when setting the terminal's mode is slow; a key typed before the prompt is not."""

    SLOW_MODE = 0.5  # setcbreak made slow, so a key sent right after the prompt arrives before it returns if it came last

    def prompt(self, method, before=b"", answer=b"\r", wait=5.0):
        """The child calls Host().<method>("PROMPT") on the pty, then prints DONE; `before` is sent at once, `answer`
        the moment PROMPT shows. Whether DONE came within `wait` seconds of the answer."""
        import pty
        import select
        import time
        import tty
        pid, fd = pty.fork()
        if pid == 0:  # the child: nothing of unittest's, only the call and its end
            try:
                real = tty.setcbreak

                def slow(*args, **kwargs):
                    time.sleep(self.SLOW_MODE)
                    return real(*args, **kwargs)
                tty.setcbreak = slow
                getattr(media.Host(), method)("PROMPT")
                print("DONE", flush=True)
            finally:
                os._exit(0)
        try:
            os.write(fd, before)
            seen, ends = b"", time.monotonic() + 10
            while b"PROMPT" not in seen and time.monotonic() < ends:
                if select.select([fd], [], [], 0.5)[0]:
                    seen += os.read(fd, 1024)
            self.assertIn(b"PROMPT", seen)
            os.write(fd, answer)
            seen, ends = b"", time.monotonic() + wait
            while b"DONE" not in seen and time.monotonic() < ends:
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        seen += os.read(fd, 1024)
                    except OSError:
                        break
            return b"DONE" in seen
        finally:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)
            os.close(fd)

    def test_a_key_sent_the_moment_the_prompt_shows_is_taken(self):
        self.assertTrue(self.prompt("pause"), "the answer to the prompt was flushed")

    def test_a_key_typed_before_the_prompt_is_not_the_answer(self):
        self.assertFalse(self.prompt("pause", before=b"x", answer=b"", wait=2 * self.SLOW_MODE + 1),
                         "a key typed before the prompt answered it")

    def test_a_line_typed_before_the_question_is_not_its_answer(self):
        self.assertFalse(self.prompt("ask", before=b"lab-disp-01\r", answer=b"", wait=1.5),
                         "a line typed before the question answered it")
        self.assertTrue(self.prompt("ask", answer=b"lab-disp-01\r"))


class Stick(unittest.TestCase):
    """A stick image's three partitions as directories, a bundle for the synthetic machine, and its boots."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="doku-media-"))
        self.addCleanup(shutil.rmtree, self.root)
        self.boot, self.answer, self.data = (self.root / n for n in ("boot", "answer", "data"))
        (self.boot / "EFI" / "debian").mkdir(parents=True)
        self.answer.mkdir()
        self.data.mkdir()
        self.env = self.boot / "EFI" / "debian" / "grubenv"
        self.env.write_bytes(stick.grubenv(False))
        (self.data / "settings.json").write_text(json.dumps(SETTINGS))
        self.host = FakeHost(self.root)
        self.base = base_input()
        self.crypt = hashed(self.base)

    def bundle(self, base=None, name="syn-pve-01", created=NOW, hours=24, crypt=True):
        base = base or self.base
        made = envelope.build(base, PROFILES, SETTINGS, base_plan=base_plan(base), decision="#1236 comment 5488",
                              created=created, expires=created + datetime.timedelta(hours=hours),
                              candidates=[{"id": SATA, "approved": []}])
        directory = self.data / "bundle" / name
        directory.mkdir(parents=True)
        for file, value in (("input.json", base), ("envelope.json", made), ("settings.json", SETTINGS)):
            (directory / file).write_text(json.dumps(value))
        if crypt:
            (directory / media.CRYPT_FILE).write_text(hashed(base) + "\n")
        return directory

    def boot_once(self, keys=("q",), at=NOW):
        said = []
        code = media.main(host=self.host, clock=lambda: at, loop=driven(list(keys)), say=said.append, mounts=self.root)
        return code, said

    def handoff(self):
        return self.data / "session" / "handoff"

    def assert_never_said(self, said):
        for line in said:
            self.assertNotIn(self.crypt, line)
            self.assertNotIn(PASSWORD, line)


class Identify(Stick):
    def test_the_stick_by_its_own_partition(self):
        found = media.identify(self.host, self.root)
        self.assertEqual((found.disk, found.value), ("/dev/sdb", STICK))
        media.mount(self.host, found)
        self.assertEqual(self.host.mounted, [("/dev/sdb1", "boot", "vfat"), ("/dev/sdb4", "answer", "vfat"),
                                             ("/dev/sdb5", "data", "ext4")])
        self.assertEqual(media.OPTIONS["ext4"], "nosuid,nodev,noexec")
        self.assertTrue(media.OPTIONS["vfat"].startswith("nosuid,nodev,noexec,"))

    def test_anything_else_is_refused_before_a_mount(self):
        other_labels = {**media.LABELS, 5: "OTHER"}
        fewer = {n: l for n, l in media.LABELS.items() if n != 2}
        old_copy = stick_devices("/dev/sdc")  # an old stick image on another disk: the same labels
        same_uuid = internal_disk(uuid="SYN5-B")  # an internal disk with the stick's PROVDATA UUID, no label
        same_partuuid = internal_disk(partuuid=PARTUUID.format(3))
        for change, words in ((lambda h: setattr(h, "listing", stick_devices(labels=other_labels)), "is not a provisioning stick"),
                              (lambda h: setattr(h, "listing", stick_devices(labels=fewer)), "is not a provisioning stick"),
                              (lambda h: setattr(h, "source", "/dev/sdb2"), "not on the stick's PROVLIVE"),
                              (lambda h: setattr(h, "source", ""), "is not known"),
                              (lambda h: setattr(h, "source", "/dev/sdb3 x"), "is not known"),
                              (lambda h: setattr(h, "source", "/dev/sdz3"), "the disk of /dev/sdz3 is not known"),
                              (lambda h: setattr(h, "properties", {"ID_PATH": "pci-0"}), "cannot be named"),
                              (lambda h: setattr(h, "command_line", "boot=live"), "names no doku.partuuid="),
                              (lambda h: setattr(h, "command_line", "doku.partuuid="), "names no doku.partuuid="),
                              (lambda h: setattr(h, "command_line", "doku.partuuid=" + PARTUUID.format(4)),
                               "is not the partition GRUB started from"),
                              (lambda h: setattr(h, "listing", stick_devices(tran="sata")), "is not a removable USB disk"),
                              (lambda h: setattr(h, "listing", stick_devices(rm=False)), "is not a removable USB disk"),
                              (lambda h: setattr(h, "listing", stick_devices() + old_copy), "/dev/sdc1, /dev/sdc2, /dev/sdc3, /dev/sdc4, /dev/sdc5 carry"),
                              (lambda h: setattr(h, "listing", stick_devices() + same_uuid), "/dev/sda1 carry the stick's"),
                              (lambda h: setattr(h, "listing", stick_devices() + same_partuuid),
                               "/dev/sda1 carry the stick's"),
                              (lambda h: setattr(h, "listing", stick_devices() + internal_disk(label="PVEREL")),
                               "/dev/sda1 carry the stick's")):
            host = FakeHost(self.root)
            change(host)
            with self.assertRaises(Refused) as caught:
                media.main(host=host, clock=lambda: NOW, loop=driven(["q"]), say=lambda _: None, mounts=self.root)
            self.assertIn(words, str(caught.exception))
            self.assertEqual(host.mounted, [], words)

    def test_the_stick_on_the_other_disk_name(self):
        """The stick enumerated as sdc, a copy-free internal sdb: found by what GRUB passed, not by its name."""
        self.host.listing = stick_devices("/dev/sdc") + internal_disk("/dev/sdb")
        self.host.source = "/dev/sdc3"
        self.host.command_line = "doku.partuuid=" + PARTUUID.format(3).replace("0a0a", "0b0b").upper()
        self.assertEqual(media.identify(self.host, self.root).disk, "/dev/sdc")
        self.assertEqual(media.removable_usb({"tran": "usb", "rm": "1"}), True)
        self.assertEqual(media.removable_usb({"tran": "usb", "rm": "0"}), False)

    def test_the_menu_tells_live_boot_and_the_flow(self):
        text = stick.menu(SETTINGS["live"], serial=True, media=True)
        lines = text.splitlines()
        probe = lines.index("  probe --part-uuid --set=doku_partuuid ($doku_disk,gpt3)")
        (linux,) = [i for i, l in enumerate(lines) if l.startswith("  linux (loop)")]
        self.assertEqual((lines[probe - 1], probe < linux), ("  set root=($doku_disk,gpt3)", True))
        self.assertIn(" live-media=removable-usb ", lines[linux])
        self.assertIn(" doku.partuuid=$doku_partuuid", lines[linux])
        self.assertEqual(media.started_from("x doku.partuuid=$doku_partuuid"), None, "an unexpanded variable names none")
        self.assertNotIn("probe", stick.menu(SETTINGS["live"], serial=True))

    def test_the_package_imports_without_pyyaml(self):
        """The live image has no PyYAML: the flow never imports it."""
        code = ("import sys; sys.modules['yaml'] = None; sys.path.insert(0, sys.argv[1]); "
                "import doku_proxmox_bootstrap.media, doku_proxmox_bootstrap.tui.app; print('ok')")
        done = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(SRC)], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "ok"), done.stderr)


class Universal(Stick):
    def test_no_bundle_discovers_and_reports_only(self):
        code, said = self.boot_once(["7", "q"])
        self.assertEqual(code, 0)
        self.assertEqual(self.host.events, ["sync", "poweroff"])
        self.assertIn(f"{media.MARK} bundles: none names this machine: review and report only", said)
        files = sorted((self.data / "observations").iterdir())
        (kept,) = [f for f in files if "-console" not in f.name]  # discovery's; the console's readings beside it
        self.assertEqual(json.loads(kept.read_text())["identity"], SEEN["identity"])
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o600)
        (line,) = [s for s in said if s.startswith(f"{media.MARK} stick {STICK}:")]
        self.assertIn("1 disk(s), signatures ", line)
        self.assertIn("nothing handed off", said[-1])
        self.assertFalse(self.handoff().exists())
        self.assertFalse((self.answer / "answer.toml").exists())

    def test_a_bundle_for_another_machine_is_not_offered(self):
        other = copy.deepcopy(self.base)
        other["target"]["identity"] = {"system_serial": "SYN-OTHER-0001"}
        for card in other["network"]["interfaces"]:  # another machine shares no card either (#1294 review 5612, 1)
            card["mac"] = "02:00:00:00:99:" + card["mac"][-2:]
        self.bundle(other)
        _, said = self.boot_once(CONFIRM)
        self.assertIn(f"{media.MARK} bundles: none names this machine: review and report only", said)
        self.assertFalse(self.handoff().exists(), "nothing can be installed from the universal stick")
        self.assertEqual(self.host.events[-1], "poweroff")

    def test_two_bundles_for_this_machine_offer_none(self):
        self.bundle()
        twin = copy.deepcopy(self.base)
        twin["host"]["hostname"] = "syn-pve-02"
        self.bundle(twin, name="syn-pve-02")
        _, said = self.boot_once(CONFIRM)
        self.assertIn(f"{media.MARK} bundles: 2 name this machine: none is offered", said)
        self.assertFalse(self.handoff().exists())

    def test_a_malformed_bundle_is_skipped_and_the_others_stay(self):
        """Review 1, finding 2: an error that is not a refusal (its host a string) stops nothing but that bundle."""
        self.bundle()
        bad = self.bundle(name="syn-pve-09")
        document = json.loads((bad / "input.json").read_text())
        document["host"] = "syn-pve-09"
        (bad / "input.json").write_text(json.dumps(document))
        _, said = self.boot_once(CONFIRM)
        self.assertTrue(any(s.startswith(f"{media.MARK} bundle syn-pve-09: not usable: AttributeError") for s in said), said)
        self.assertIn(f"{media.MARK} bundle syn-pve-01: offered", said)
        self.assertTrue(self.handoff().is_dir())

    def test_a_bundle_whose_input_names_another_host_is_not_usable(self):
        self.bundle(name="syn-pve-09")
        _, said = self.boot_once(CONFIRM)
        self.assertTrue(any("bundle syn-pve-09: not usable: bundle syn-pve-09: its input is for another host" in s
                            for s in said), said)
        self.assertFalse(self.handoff().exists())


class Flow(Stick):
    def test_discovery_confirmation_boot_step_installer_and_no_second_install(self):
        directory = self.bundle()
        # Boot 1: discovery, the bundle offered, the target changed to the SATA disk (point 4), confirmed, handed off.
        _, said = self.boot_once(CONFIRM)
        self.assertIn(f"{media.MARK} bundle syn-pve-01: offered", said)
        self.assertEqual(self.host.events, ["sync", "reboot"])
        self.assertTrue(self.handoff().is_dir())
        self.assertEqual(sorted(p.name for p in self.handoff().iterdir()),
                         ["answer.toml", "confirmation.json", "input.json", "observation.json", "plan.json", "report.txt"])
        confirmed = json.loads((self.handoff() / "plan.json").read_text())
        self.assertEqual(confirmed["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": SATA}])
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None, "the console arms nothing")
        self.assertFalse((self.answer / "answer.toml").exists())
        # Boot 2: the boot step, everything read again; armed.
        self.host.events.clear()
        _, said = self.boot_once(["q"], at=LATER)
        self.assertIn(f"{media.MARK} boot-step armed: plan {confirmed['digest']}; the machine restarts into the installer, "
                      "once", said)
        # the crypt's removal synced before the flag is written, then everything before the restart (review 5559)
        self.assertEqual(self.host.events, ["sync", "sync", "reboot"])
        self.assertEqual(stick.flag_of(self.env.read_bytes()), "install")
        written = (self.answer / "answer.toml").read_text()
        self.assertIn(SATA, written)
        self.assertNotIn(NVME, written.split("[disk-setup]")[1].split("\n\n")[0])
        self.assertFalse(self.handoff().exists())
        (used,) = list((self.data / "used").iterdir())
        self.assertTrue(used.name.endswith(confirmed["digest"][:12]))
        self.assertEqual(sorted(p.name for p in used.iterdir()), ["confirmation.json", "input.json", "observation.json", "plan.json", "report.txt"])
        self.assertFalse((directory / media.CRYPT_FILE).exists(), "the used machine's crypt is removed")
        self.assertIn(f"{media.MARK} bundle syn-pve-01: its crypt was removed", said)
        self.assert_never_said(said)
        for path in self.data.rglob("*"):
            if path.is_file():
                self.assertNotIn(PASSWORD, path.read_text(errors="replace"), path)
                self.assertNotIn(self.crypt, path.read_text(errors="replace"), path)
        # The installer entry clears the flag itself (the menu, GRUB's block); boot 3, the stick still attached: no
        # second install, and no false word of a flag still set (review 1, finding 9).
        self.env.write_bytes(grub_cleared())
        self.host.events.clear()
        _, said = self.boot_once(CONFIRM, at=LATER)
        self.assertIn(f"{media.MARK} housekeeping: an answer file left from an earlier plan was removed", said)
        self.assertFalse([s for s in said if "flag" in s], said)
        self.assertEqual(self.env.read_bytes(), grub_cleared(), "GRUB's cleared block is left as it is")
        self.assertFalse((self.answer / "answer.toml").exists())
        self.assertTrue(any(line.startswith(f"{media.MARK} bundles: this machine was installed from this stick already "
                                            "(used/") for line in said), said)
        self.assertFalse(self.handoff().exists(), "no credential: nothing can be confirmed again")
        self.assertEqual(self.host.events, ["sync", "poweroff"])

    def test_a_flag_still_set_at_a_live_boot_is_cleared_with_the_answer(self):
        self.env.write_bytes(stick.grubenv(True))
        (self.answer / "answer.toml").write_text("left")
        _, said = self.boot_once()
        self.assertIn(f"{media.MARK} housekeeping: the one-time flag was still set at a live boot: cleared", said)
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)
        self.assertFalse((self.answer / "answer.toml").exists())

    def test_an_unreadable_flag_block_never_keeps_the_answer(self):
        """Review 1, finding 8: grubenv cut short by a power loss inside its write, the answer file beside it."""
        for block in (stick.grubenv(True)[:300], b"", None):
            with self.subTest(block=block if block is None else len(block)):
                if block is None:
                    self.env.unlink(missing_ok=True)
                else:
                    self.env.write_bytes(block)
                (self.answer / "answer.toml").write_text("left")
                _, said = self.boot_once()
                self.assertFalse((self.answer / "answer.toml").exists())
                self.assertEqual(self.env.read_bytes(), stick.grubenv(False))
                self.assertIn(f"{media.MARK} housekeeping: the one-time flag's block was unreadable: rewritten as cleared",
                              said)
                self.assertLess(said.index(f"{media.MARK} housekeeping: an answer file left from an earlier plan was "
                                           "removed"), said.index(f"{media.MARK} housekeeping: the one-time flag's block "
                                                                  "was unreadable: rewritten as cleared"))

    def test_an_unfinished_handoff_is_removed_and_never_read(self):
        partial = self.data / "session" / "handoff.partial-x"
        partial.mkdir(parents=True)
        (partial / "plan.json").write_text("{}")
        _, said = self.boot_once()
        self.assertFalse(partial.exists())
        self.assertIn(f"{media.MARK} housekeeping: an unfinished handoff was removed", said)
        self.assertFalse(any("boot-step" in s for s in said))


class Refusals(Stick):
    """Point 12: the boot step itself refuses a stale or altered plan; nothing is armed, no disk is written, the handoff
    is moved aside, the machine's crypt removed."""

    def confirmed(self, **bundle):
        self.directory = self.bundle(**bundle)
        self.boot_once(CONFIRM)
        self.assertTrue(self.handoff().is_dir())
        self.host.events.clear()

    def refused(self, at=LATER, *words):
        _, said = self.boot_once(["q"], at=at)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        reasons = " | ".join(s for s in said if s.startswith(f"{media.MARK} boot-step reason: "))
        for word in words:
            self.assertIn(word, reasons)
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)
        self.assertFalse((self.answer / "answer.toml").exists())
        self.assertFalse(self.handoff().exists())
        (moved,) = list((self.data / "refused").iterdir())
        self.assertFalse((moved / "answer.toml").exists(), "the refused handoff's answer file is deleted")
        self.assertFalse((self.directory / media.CRYPT_FILE).exists(), "the refused machine's crypt is removed")
        self.assertEqual(self.host.events[-1], "poweroff", "no restart into an installer")
        # The reasons stay: written beside the refused handoff, and on the screen until a key (review 1, finding 6).
        self.assertEqual((moved / "refusal.txt").read_text().splitlines(),
                         [s.split("boot-step reason: ", 1)[1] for s in said if "boot-step reason: " in s])
        self.assertEqual(self.host.events.count("pause"), 1)
        self.assertLess(self.host.events.index("pause"), self.host.events.index("poweroff"))
        self.assertIn("press a key for discovery", self.host.paused)
        self.assert_never_said(said)
        return reasons

    def edit(self, name, change):
        path = self.handoff() / name
        value = json.loads(path.read_text())
        change(value)
        path.write_text(json.dumps(value))

    def test_an_expired_envelope(self):
        self.confirmed(hours=1)
        self.refused(NOW + datetime.timedelta(hours=2), "envelope: the envelope expired")

    def test_a_stale_plan(self):
        """Past the plan's own expiry (the observation's time plus plan_validity_days), the envelope expired with it."""
        self.confirmed()
        until = json.loads((self.handoff() / "plan.json").read_text())["valid_until"]
        after = datetime.datetime.strptime(until, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        reasons = self.refused(after + datetime.timedelta(minutes=1), "older than plan_validity_days")
        self.assertIn("the envelope expired", reasons)

    def test_a_clock_before_the_envelope(self):
        self.confirmed()
        self.refused(NOW - datetime.timedelta(hours=1), "envelope: the clock is before the envelope was made")

    def test_a_plan_altered_after_the_confirmation(self):
        self.confirmed()
        self.edit("plan.json", lambda p: p.update(valid_until="2099-01-01T00:00:00Z"))
        self.refused(LATER, "plan: the saved plan was altered after it was made")

    def test_a_plan_replaced_with_its_digest_recomputed(self):
        self.confirmed()
        from doku_proxmox_bootstrap import plan as planning

        def swap(p):
            p["bound"]["target_disks"] = [{"property": "ID_SERIAL", "value": NVME}]
            p["digest"] = planning.plan_digest(p)
        self.edit("plan.json", swap)
        reasons = self.refused(LATER, "plan: the plan changed since it was made")
        self.assertIn("the handed-off plan is not the one confirmed on the console", reasons)

    def test_an_input_altered_to_a_disk_outside_the_envelope(self):
        self.confirmed()
        self.edit("input.json", lambda d: [x.update(role="target") for x in d["disks"] if x["udev"].get("ID_SERIAL") == STICK])
        reasons = self.refused(LATER, "the provisioning stick is the target")
        self.assertIn("not a candidate of the envelope", reasons)

    def test_an_answer_file_altered(self):
        self.confirmed()
        path = self.handoff() / "answer.toml"
        path.write_text(path.read_text().replace(SATA, NVME))
        self.refused(LATER, "the handed-off answer file is not the one this plan renders")

    def test_a_report_of_another_confirmation(self):
        self.confirmed()
        path = self.handoff() / "report.txt"
        path.write_text(path.read_text().replace("confirmed: ", "confirmed: " + "0" * 64 + "\nwas: "))
        self.refused(LATER, "the handed-off plan is not the one confirmed on the console")

    def test_the_hardware_changed_since_the_confirmation(self):
        self.confirmed()
        self.host.seen["storage"] = [d for d in self.host.seen["storage"] if d["udev"].get("ID_SERIAL") != NVME]
        self.refused(LATER, "the storage differ from what was confirmed")

    def test_a_handoff_file_that_is_a_link(self):
        self.confirmed()
        (self.handoff() / "plan.json").unlink()
        (self.handoff() / "plan.json").symlink_to(self.data / "settings.json")
        self.refused(LATER, "plan.json: not readable")

    def test_a_handoff_without_its_bundle(self):
        self.confirmed()
        shutil.move(str(self.directory), str(self.root / "elsewhere"))
        self.directory = self.root / "elsewhere"
        (self.directory / media.CRYPT_FILE).unlink()
        self.refused(LATER, "bundle 'syn-pve-01': not a bundle directory")

    def test_any_failure_of_the_checks_is_a_refusal(self):
        """Review 1, finding 2: not only Refused. Each leaves the handoff moved aside, the crypt removed, nothing armed."""
        cases = (
            ("input without its target", lambda: self.edit("input.json", lambda d: d.pop("target")), "KeyError"),
            ("host a string", lambda: self.edit("input.json", lambda d: d.update(host="syn-pve-01")), ""),
            ("a digest with a slash", lambda: self.edit("plan.json", lambda p: p.update(digest="../../x/" + "0" * 56)), "plan:"),
            ("observation a list", lambda: (self.handoff() / "observation.json").write_text("[]"), "not a JSON object"),
        )
        for case, change, words in cases:
            with self.subTest(case):
                self.setUp()
                self.confirmed()
                change()
                self.refused(LATER, words)
                (moved,) = list((self.data / "refused").iterdir())
                self.assertRegex(moved.name, r"^[0-9]{8}T[0-9]{6}Z-([0-9a-f]{12}|unread)$")

    def test_a_handoff_that_is_a_file(self):
        self.directory = self.bundle()
        self.handoff().parent.mkdir(parents=True)
        self.handoff().write_text("not a directory")
        reasons = self.refused(LATER, "")
        self.assertTrue(reasons)
        (moved,) = list((self.data / "refused").iterdir())
        self.assertTrue(moved.name.endswith("-unread"))

    def test_a_read_error_is_a_refusal(self):
        self.confirmed()
        real = os.read

        def failing(fd, n):
            if os.readlink(f"/proc/self/fd/{fd}").endswith("/handoff/plan.json"):
                raise OSError(5, "Input/output error")
            return real(fd, n)
        with unittest.mock.patch.object(media.os, "read", failing):
            self.refused(LATER, "plan.json: not readable (Input/output error)")

    def test_the_crypt_goes_when_the_collector_fails(self):
        """Review 1, finding 7: the handoff's host is read before the collector runs."""
        self.confirmed()
        host = self.host

        def broken():
            raise Refused("the collector failed (exit 1)")
        host.collect = broken
        with self.assertRaises(Refused) as caught:
            self.boot_once(["q"], at=LATER)
        self.assertIn("the refusal is incomplete: the machine could not be observed", str(caught.exception))
        self.assertFalse((self.directory / media.CRYPT_FILE).exists())
        self.assertFalse(self.handoff().exists())
        (moved,) = list((self.data / "refused").iterdir())
        self.assertIn("the collector failed", (moved / "refusal.txt").read_text())
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)

    def test_a_confirmation_older_than_15_minutes(self):
        """Review 1, finding 4: a confirmation is for the restart that follows it, not for a boot days later."""
        self.confirmed()
        self.assertEqual(json.loads((self.handoff() / "confirmation.json").read_text()),
                         {"confirmed_at": envelope.stamp(NOW)})
        self.refused(NOW + datetime.timedelta(minutes=16), "is more than 15 minutes old by this clock")

    def test_a_confirmation_from_the_future(self):
        self.confirmed()
        self.edit("confirmation.json", lambda c: c.update(confirmed_at=envelope.stamp(LATER + datetime.timedelta(hours=1))))
        self.refused(LATER, "is later than this clock")

    def test_a_handoff_without_its_confirmation_time(self):
        for change, words in ((lambda: (self.handoff() / "confirmation.json").unlink(), "confirmation.json: not readable"),
                              (lambda: self.edit("confirmation.json", lambda c: c.update(confirmed_at="yesterday")),
                               "no readable time of its confirmation"),
                              (lambda: self.edit("confirmation.json", lambda c: c.clear()),
                               "no readable time of its confirmation")):
            with self.subTest(words):
                self.setUp()
                self.confirmed()
                change()
                self.refused(LATER, words)

    def test_the_crypt_of_the_observed_machine_goes_even_when_the_handoff_names_another(self):
        self.confirmed()
        self.edit("input.json", lambda d: d["host"].update(hostname="syn-pve-77"))
        self.refused(LATER, "bundle 'syn-pve-77': not a bundle directory")


class ConsoleEnds(Stick):
    """Review 1, finding 4: only a confirmed handoff the operator left with q survives into the next boot."""
    THROUGH_H = CONFIRM[:CONFIRM.index("h") + 1]

    def handed(self, after=()):
        """The console driven through h (and the keys after it); the last session and the view it was left on."""
        self.bundle()
        kept = {}

        def loop(session, environment):
            view = screens.View()
            for key in [*self.THROUGH_H, *after]:
                session, view, _ = app.handle(session, view, key, environment)
            kept.update(session=session, view=view)
            return session
        media.main(host=self.host, clock=lambda: NOW, loop=loop, say=lambda _: None, mounts=self.root)
        return kept["session"], kept["view"]

    def test_every_screen_says_what_q_and_x_do_while_the_handoff_is_in_force(self):
        """Review 2, finding 4: the rendered screen at 80x24, each of the seven, and after r on screen 1."""
        session, _ = self.handed()
        self.assertTrue(session.message.startswith("Handed off: "), session.message)
        for number in range(1, 8):
            lines = screens.render(session, screens.View(screen=number), 24, 80)
            self.assertEqual(len(lines), 24)
            self.assertTrue(all(len(line) == 80 for line in lines))
            self.assertIn(" HANDED OFF: q RESTARTS INTO THE INSTALLATION; x cancels the handoff",
                          [line.rstrip() for line in lines], number)
        self.setUp()
        again, view = self.handed(["1", "r"])
        self.assertTrue(again.confirmed)
        lines = [line.rstrip() for line in screens.render(again, view, 24, 80)]
        self.assertIn(" HANDED OFF: q RESTARTS INTO THE INSTALLATION; x cancels the handoff", lines)

    def test_any_lost_confirmation_drops_the_banner_with_the_handoff(self):
        """The hardware read again (r) differs: the confirmation is lost, and the handoff and the banner with it."""
        host = self.host
        real = host.collect

        def collect():
            seen = real()
            if self.handoff().exists():  # after h: a disk gone
                seen["storage"] = [d for d in seen["storage"] if d["udev"].get("ID_SERIAL") != NVME]
            return seen
        host.collect = collect
        session, view = self.handed(["1", "r"])
        self.assertIn("storage differ", session.message)
        self.assertIsNone(session.confirmed)
        self.assertEqual(session.handed_banner, "")
        self.assertFalse(self.handoff().exists())
        self.assertFalse([line for line in screens.render(session, view, 24, 80) if "HANDED OFF" in line])

    def test_below_80x24_q_does_not_restart_into_the_installation(self):
        """Round 3, finding 7: with the handoff in force on a terminal below 80x24, q is ignored and the screen says
        why; x still cancels the handoff."""
        session, view = self.handed()
        env = app.Environment(clock=lambda: NOW, observe=lambda: SEEN, deliver=lambda a: None,
                              void=lambda: self.events_void.append("void"))
        self.events_void = []
        after, _, done = app.handle(session, view, "q", env, rows=20, cols=70)
        self.assertFalse(done, "q does not end the console: it would restart into the installation unseen")
        self.assertEqual(after.confirmed, session.confirmed)
        shown = " ".join(line.strip() for line in screens.render(session, view, 20, 70))
        self.assertIn("terminal too small (needs 80x24): the handoff is in force; q restarts into the installation only "
                      "at 80x24 or larger; x cancels the handoff", shown)
        cancelled, _, done = app.handle(session, view, "x", env, rows=20, cols=70)
        self.assertFalse(done)
        self.assertIsNone(cancelled.confirmed)
        self.assertEqual(cancelled.handed_banner, "")
        self.assertEqual(self.events_void, ["void"])
        self.assertTrue(app.handle(cancelled, view, "q", env, rows=20, cols=70)[2], "without a handoff q quits")
        self.assertEqual(len(screens.render(session, view, 3, 20)), 3)

    def test_x_cancels_the_handoff_on_every_screen(self):
        for number in "123456":
            with self.subTest(screen=number):
                self.setUp()
                session, view = self.handed([number, "x"])
                self.assertIsNone(session.confirmed)
                self.assertEqual(session.handed_banner, "")
                self.assertFalse(self.handoff().exists(), "cleared through the console's void")
                lines = screens.render(session, view, 24, 80)
                self.assertFalse([line for line in lines if "HANDED OFF" in line])
                self.assertEqual(self.host.events[-1], "poweroff")

    def test_the_handoff_carries_the_confirmations_time_not_its_own(self):
        """Confirmed at NOW, handed off 20 minutes later: the boot step reads NOW, and refuses."""
        self.bundle()
        current = {"t": NOW}

        def loop(session, environment):
            view = screens.View()
            for key in self.THROUGH_H:
                if key == "h":
                    current["t"] = NOW + datetime.timedelta(minutes=20)
                session, view, _ = app.handle(session, view, key, environment)
            return session
        media.main(host=self.host, clock=lambda: current["t"], loop=loop, say=lambda _: None, mounts=self.root)
        self.assertEqual(json.loads((self.handoff() / "confirmation.json").read_text()),
                         {"confirmed_at": envelope.stamp(NOW)})
        said = []
        self.host.events.clear()
        media.main(host=self.host, clock=lambda: NOW + datetime.timedelta(minutes=21), loop=driven(["q"]),
                   say=said.append, mounts=self.root)
        self.assertTrue(any("is more than 15 minutes old" in s for s in said), said)

    def test_x_cancels_the_handoff(self):
        self.bundle()
        messages = []
        media.main(host=self.host, clock=lambda: NOW, loop=driven([*self.THROUGH_H, "x", "q"], seen_by=messages),
                   say=lambda _: None, mounts=self.root)
        self.assertIn("Cancelled: no confirmation and no handoff; nothing will be installed.", messages)
        self.assertFalse(self.handoff().exists())
        self.assertEqual(self.host.events[-1], "poweroff")

    def stopped(self, stop):
        self.bundle()
        keys = driven(self.THROUGH_H)

        def loop(session, environment):
            keys(session, environment)
            assert (self.data / "session" / "handoff").is_dir(), "handed off before the stop"
            stop()
        said = []
        with self.assertRaises(Refused) as caught:
            media.main(host=self.host, clock=lambda: NOW, loop=loop, say=said.append, mounts=self.root)
        self.assertFalse(self.handoff().exists(), "the handoff is cleared")
        self.assertIn("the handoff was cleared", str(caught.exception))
        self.assertTrue(any("console stopped" in s and "nothing will be installed" in s for s in said), said)
        self.assertNotIn("reboot", self.host.events)
        return str(caught.exception)

    def test_an_interrupt_after_h(self):
        def interrupt():
            raise KeyboardInterrupt
        self.assertIn("KeyboardInterrupt", self.stopped(interrupt))

    def test_the_terminal_gone_after_h(self):
        self.assertIn("SIGHUP", self.stopped(lambda: os.kill(os.getpid(), signal.SIGHUP)))

    def test_a_termination_after_h(self):
        self.assertIn("SIGTERM", self.stopped(lambda: os.kill(os.getpid(), signal.SIGTERM)))

    def test_a_crash_after_h(self):
        def crash():
            raise RuntimeError("curses gave up")
        self.assertIn("RuntimeError: curses gave up", self.stopped(crash))

    def test_the_signal_handlers_are_restored(self):
        before = signal.getsignal(signal.SIGHUP)
        self.bundle()
        media.main(host=self.host, clock=lambda: NOW, loop=driven(["q"]), say=lambda _: None, mounts=self.root)
        self.assertEqual(signal.getsignal(signal.SIGHUP), before)


def exchanged(seen):
    """The same machine after a restart whose kernel enumerated the SATA disk and the USB stick the other way round:
    sda and sdb exchanged, in the disks' names and their signatures' device names, and listed in the other order."""
    again = copy.deepcopy(seen)
    names = {"sda": "sdb", "sdb": "sda"}
    for disk in again["storage"]:
        disk["name_kernel"] = names.get(disk["name_kernel"], disk["name_kernel"])
        for signature in disk.get("signatures") or []:
            base = signature["device"].removeprefix("/dev/")
            for old, new in names.items():
                if base.startswith(old):
                    signature["device"] = "/dev/" + new + base[len(old):]
                    break
        if disk.get("signatures"):
            disk["signatures"].reverse()  # listed in the other order too (the NVMe's two)
    again["storage"].reverse()
    again["network"].reverse()
    return again


class AcrossBoots(Stick):
    """Review 1, finding 5: the boot step compares the two boots' observations without kernel names, in no
    enumeration order; inside one boot the comparison stays exact."""

    def test_sda_and_sdb_exchanged_after_the_restart(self):
        self.directory = self.bundle()
        self.boot_once(CONFIRM)
        self.host.seen = exchanged(SEEN)
        self.assertEqual([d["name_kernel"] for d in self.host.seen["storage"]], ["sda", "sdb", "nvme0n1"])
        self.assertEqual(model.hardware_differences(SEEN, self.host.seen), ["storage", "network"],
                         "inside one boot the same exchange is a difference")
        self.assertEqual(model.across_boots_differences(SEEN, self.host.seen), [])
        self.host.events.clear()
        _, said = self.boot_once(["q"], at=LATER)
        self.assertTrue(any(s.startswith(f"{media.MARK} boot-step armed: ") for s in said), said)
        self.assertEqual(stick.flag_of(self.env.read_bytes()), "install")
        self.assertGreaterEqual(self.host.settled, 1, "udev settled before the boot's reads")

    def test_what_still_counts_across_boots(self):
        for change in (lambda seen: seen["storage"].pop(0),
                       lambda seen: seen["storage"][0].update(size_bytes=seen["storage"][0]["size_bytes"] + 512),
                       lambda seen: seen["storage"][0]["signatures"][0].update(fingerprint="0" * 32),
                       lambda seen: seen["storage"][2]["udev"].update(ID_SERIAL="SYN_Stick_OTHER"),
                       lambda seen: seen["network"][0].update(mac_permanent="02:00:00:00:10:09"),
                       lambda seen: seen["identity"].update(system_serial="SYN-OTHER")):
            other = exchanged(SEEN)
            change(other)
            self.assertTrue(model.across_boots_differences(SEEN, other), change)
        lost = exchanged(SEEN)
        lost["network"][0]["link"].update(carrier=False, state="down", speed_mbps=None)
        self.assertEqual(model.across_boots_differences(SEEN, lost), [],
                         "a card's link is the console's, read up in one boot and down in the next (comment 5510)")
        same_boot = copy.deepcopy(SEEN)
        same_boot["network"][0]["link"]["carrier"] = False
        self.assertEqual(model.hardware_differences(SEEN, same_boot), ["network"], "inside one boot a lost link counts")

    def test_udev_not_settling_is_no_stop(self):
        def slow():
            raise Refused("udevadm settle failed (exit 1)")
        self.host.settle = slow
        code, said = self.boot_once()
        self.assertEqual(code, 0)
        self.assertTrue(any("udev did not settle" in s for s in said), said)


class Links(Stick):
    """The lead's decision on a card's link (#1236 comment 5510): read with the card up for a moment, IPv6 off, no
    address; shown by the console; left out of the comparison across boots."""

    def sys_tree(self, cards):
        root = self.root / "fake-root"
        for name, (state, carrier, speed, wireless) in cards.items():
            card = root / "sys/class/net" / name
            (card / "device").mkdir(parents=True)
            if wireless:
                (card / "wireless").mkdir()
            (card / "operstate").write_text(("down" if state == "up-no-carrier" else state) + "\n")
            (card / "flags").write_text(("0x1002" if state == "down" else "0x1003") + "\n")
            (card / "carrier").write_text(carrier + "\n")
            (card / "speed").write_text(speed + "\n")
            ipv6 = root / "proc/sys/net/ipv6/conf" / name
            ipv6.mkdir(parents=True)
            (ipv6 / "disable_ipv6").write_text("0\n")
        (root / "sys/class/net/lo").mkdir(parents=True, exist_ok=True)  # no device: never touched
        return root

    def real_host(self, fail=()):
        host, commands = media.Host(), []

        def run(argv, timeout=120):
            commands.append(argv)
            if argv[-1] in fail:
                raise Refused(f"{' '.join(argv)} failed")
            return ""
        host.run = run
        return host, commands

    def test_a_card_down_is_read_with_ipv6_off_then_set_down(self):
        root = self.sys_tree({"eth0": ("down", "1", "1000", False), "eth1": ("up", "1", "100", False),
                              "wlan0": ("down", "1", "54", True)})
        host, commands = self.real_host()
        found = host.read_links(root, sleep=lambda _: None)
        self.assertEqual(found, {"eth0": {"carrier": True, "speed_mbps": 1000, "before": "down"},
                                 "eth1": {"carrier": None, "speed_mbps": None, "before": "up"}})
        self.assertEqual(commands, [["ip", "link", "set", "dev", "eth0", "up"], ["ip", "link", "set", "dev", "eth0", "down"]])
        self.assertEqual((root / "proc/sys/net/ipv6/conf/eth0/disable_ipv6").read_text(), "1\n", "before the link is up")
        self.assertEqual((root / "proc/sys/net/ipv6/conf/eth1/disable_ipv6").read_text(), "0\n", "a card up: untouched")

    def test_every_card_is_set_up_first_then_one_wait(self):
        """Round 3, finding 2: two cards set up, then one wait for both, up to 20 s; a port whose carrier shows after
        12 s is read as linked, not as without a link."""
        root = self.sys_tree({"eth0": ("down", "0", "2500", False), "eth1": ("down", "1", "1000", False)})
        naps = []

        def nap(seconds):
            naps.append(seconds)
            if len(naps) == 24:  # after 12 s the slow port negotiates
                (root / "sys/class/net/eth0/carrier").write_text("1\n")
        host, commands = self.real_host()
        found = host.read_links(root, sleep=nap)
        self.assertEqual(found["eth0"], {"carrier": True, "speed_mbps": 2500, "before": "down"})
        self.assertEqual(found["eth1"]["carrier"], True)
        self.assertEqual(len(naps), 24, "one wait, ended when both showed their carrier")
        self.assertEqual(commands, [["ip", "link", "set", "dev", "eth0", "up"], ["ip", "link", "set", "dev", "eth1", "up"],
                                    ["ip", "link", "set", "dev", "eth0", "down"],
                                    ["ip", "link", "set", "dev", "eth1", "down"]])
        self.assertEqual(media.LINK_WAIT, 20)
        (root / "sys/class/net/eth0/carrier").write_text("0\n")
        (root / "sys/class/net/eth1").rename(root / "eth1-gone")
        naps.clear()
        self.assertEqual(self.real_host()[0].read_links(root, sleep=naps.append)["eth0"]["carrier"], False)
        self.assertEqual(len(naps), 40, "20 s at most")

    def test_a_card_set_up_without_carrier_is_not_touched(self):
        """Round 3, finding 6: operstate says down for a card set up without carrier; IFF_UP in flags says it is up."""
        root = self.sys_tree({"eth0": ("up-no-carrier", "0", "-1", False)})
        host, commands = self.real_host()
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth0"],
                         {"carrier": None, "speed_mbps": None, "before": "down"})
        self.assertEqual(commands, [], "neither set up nor set down")
        (root / "sys/class/net/eth0/flags").unlink()
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth0"]["carrier"], None)
        self.assertEqual(commands, [], "flags unreadable: not touched")

    def test_a_card_that_cannot_be_set_up_is_set_down_and_not_read(self):
        root = self.sys_tree({"eth0": ("down", "1", "1000", False)})
        host, commands = self.real_host(fail=("up",))
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth0"]["carrier"], None)
        self.assertEqual(commands[-1], ["ip", "link", "set", "dev", "eth0", "down"])

    def test_ipv6_not_disabled_leaves_the_card_down(self):
        root = self.sys_tree({"eth0": ("down", "1", "1000", False)})
        (root / "proc/sys/net/ipv6/conf/eth0/disable_ipv6").unlink()
        (root / "proc/sys/net/ipv6/conf/eth0/disable_ipv6").mkdir()  # cannot be written
        host, commands = self.real_host()
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth0"]["carrier"], None)
        self.assertEqual(commands, [], "never set up")

    def test_ipv6_that_does_not_read_back_leaves_the_card_down(self):
        root = self.sys_tree({"eth0": ("down", "1", "1000", False)})
        host, commands = self.real_host()
        real = host.sysfs
        host.sysfs = lambda path: "0" if path.name == "disable_ipv6" else real(path)
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth0"]["carrier"], None)
        self.assertEqual(commands, [], "never set up")

    def test_a_carrier_the_collector_read_is_kept(self):
        seen = copy.deepcopy(SEEN)
        seen["network"][0]["link"].update(carrier=False, speed_mbps=None)
        shown = media.with_links(seen, {"enp2s0": {"carrier": True, "speed_mbps": 1000, "before": "up"}})
        self.assertEqual(shown["network"][0]["link"]["carrier"], False)
        self.assertEqual(seen["network"][0]["link"]["carrier"], False, "the observation itself is not changed")

    def test_no_carrier_and_a_card_left_up(self):
        root = self.sys_tree({"eth0": ("down", "0", "-1", False)})
        naps = []
        host, commands = self.real_host()
        self.assertEqual(host.read_links(root, wait=2, sleep=naps.append)["eth0"],
                         {"carrier": False, "speed_mbps": None, "before": "down"})
        self.assertEqual(len(naps), 4, "waited for the carrier")
        host, commands = self.real_host(fail=("down",))
        root = self.sys_tree({"eth9": ("down", "1", "1000", False)})
        self.assertEqual(host.read_links(root, sleep=lambda _: None)["eth9"]["carrier"], None,
                         "a card that could not be set down again: nothing to stand by")

    def test_the_console_shows_the_link_and_the_boot_step_ignores_it(self):
        self.directory = self.bundle()
        for card in self.host.seen["network"]:
            card["link"].update(carrier=None, speed_mbps=None, state="down")
        self.host.links = {"enp2s0": {"carrier": True, "speed_mbps": 1000, "before": "down"}}
        kept = {}

        def loop(session, environment):
            kept["seen"] = session.seen
            kept["again"] = environment.observe()
            return driven(CONFIRM)(session, environment)
        said = []
        media.main(host=self.host, clock=lambda: NOW, loop=loop, say=said.append, mounts=self.root)
        (card,) = [c for c in kept["seen"]["network"] if c["name_kernel"] == "enp2s0"]
        self.assertEqual((card["link"]["carrier"], card["link"]["speed_mbps"]), (True, 1000))
        self.assertTrue(any(c["link"]["carrier"] for c in kept["again"]["network"]), "the re-read reads them again")
        self.assertGreaterEqual(self.host.link_reads, 2)
        self.assertIn(f"{media.MARK} links, each card up for a moment with IPv6 off and no address: enp2s0 carrier "
                      "1000 Mb/s (was down)", said)
        handed = json.loads((self.handoff() / "observation.json").read_text())
        self.assertTrue([c for c in handed["network"] if c["link"]["carrier"]], "the handoff holds what was shown")
        # Boot 2: the collector with the cards down again; the link is left out of the comparison.
        self.host.events.clear()
        code, said = self.boot_once(["q"], at=NOW + datetime.timedelta(minutes=5))
        self.assertTrue(any(s.startswith(f"{media.MARK} boot-step armed") for s in said), said)
        other = copy.deepcopy(self.host.seen)
        other["network"][0]["mac_permanent"] = "02:00:00:00:10:09"
        self.assertEqual(model.across_boots_differences(self.host.seen, other), ["network"], "the MAC still counts")

    def test_not_read_on_the_screens(self):
        self.assertEqual([screens.carrier(link) for link in ({"carrier": True}, {"carrier": False}, {"carrier": None},
                                                             None)], ["link up", "no carrier", "not read", "not read"])


class Results(Stick):
    """Point 10: the first-boot report an installed system wrote onto the stick, read back at the next live boot."""

    def test_each_result_is_named_on_the_console(self):
        results = self.data / "results"
        results.mkdir()
        good = (HERE / "fixtures/first-boot-report.json").read_bytes()
        (results / "syn-pve-01-20270101T120000Z.json").write_bytes(good)
        (results / "syn-pve-01-20270101T130000Z.json").write_text("{}")
        _, said = self.boot_once()
        import hashlib
        claimed = json.loads(good)
        self.assertIn(f"{media.MARK} result syn-pve-01-20270101T120000Z.json: host "
                      f"{claimed['hostname'].splitlines()[0]}, done {claimed['done'].splitlines()[0]}, sha256 "
                      f"{hashlib.sha256(good).hexdigest()}", said)
        self.assertTrue([s for s in said if s.startswith(f"{media.MARK} result syn-pve-01-20270101T130000Z.json: not "
                                                         "read (")], said)
        self.assertLess(next(i for i, s in enumerate(said) if " result " in s),
                        next(i for i, s in enumerate(said) if s.startswith(f"{media.MARK} observation ")))

    def test_results_as_a_link_are_not_read(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "x.json").write_text("{}")
        (self.data / "results").symlink_to(elsewhere)
        _, said = self.boot_once()
        self.assertFalse([s for s in said if " result " in s])


class AfterTheFirstWrite(Stick):
    """Review 1, finding 3: once the answer file is written, any failure clears the flag and removes the answer, reads
    both back, and says what holds or what could not be undone."""

    def confirmed(self):
        self.directory = self.bundle()
        self.boot_once(CONFIRM)
        self.host.events.clear()

    def test_the_restart_fails(self):
        self.confirmed()

        def failing():
            raise Refused("systemctl reboot failed (exit 1)")
        self.host.reboot = failing
        with self.assertRaises(Refused) as caught:
            self.boot_once(["q"], at=LATER)
        self.assertIn("the boot step failed after its first write (systemctl reboot failed (exit 1)); the flag was "
                      "cleared and the answer file removed, both read back: nothing is armed", str(caught.exception))
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)
        self.assertFalse((self.answer / "answer.toml").exists())

    def test_the_flag_does_not_read_back(self):
        self.confirmed()
        real = media.write_synced

        def lossy(path, data):
            real(path, data[:100] if data == stick.grubenv(True) else data)
        with unittest.mock.patch.object(media, "write_synced", lossy):
            with self.assertRaises(Refused) as caught:
                self.boot_once(["q"], at=LATER)
        self.assertIn("the boot step failed after its first write", str(caught.exception))
        self.assertIn("nothing is armed", str(caught.exception))
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)
        self.assertFalse((self.answer / "answer.toml").exists())
        self.assertNotIn("reboot", self.host.events)

    def test_the_print_after_the_flag_fails(self):
        """Review 2, finding 1: the terminal gone at the line that says the stick is armed."""
        self.confirmed()
        said = []

        def gone(line):
            if "boot-step armed" in line:
                raise OSError(5, "Input/output error")
            said.append(line)
        with self.assertRaises(Refused) as caught:
            media.main(host=self.host, clock=lambda: LATER, loop=driven(["q"]), say=gone, mounts=self.root)
        self.assertIn("the boot step failed after its first write (OSError: [Errno 5] Input/output error)",
                      str(caught.exception))
        self.assertIn("nothing is armed", str(caught.exception))
        self.assertEqual(stick.flag_of(self.env.read_bytes()), None)
        self.assertFalse((self.answer / "answer.toml").exists())
        self.assertNotIn("reboot", self.host.events)

    def test_a_signal_between_the_flag_and_the_restart(self):
        """Review 2, finding 1: SIGHUP and SIGTERM are ignored from the first write on: the restart still comes."""
        self.confirmed()
        host, seen = self.host, {}
        real_sync = host.sync

        def hang_up():
            real_sync()
            if stick.flag_of(self.env.read_bytes()) == "install":
                os.kill(os.getpid(), signal.SIGHUP)
                os.kill(os.getpid(), signal.SIGTERM)

        def reboot():
            seen["handlers"] = (signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM))
            host.events.append("reboot")
        host.sync, host.reboot = hang_up, reboot
        for number in (signal.SIGHUP, signal.SIGTERM):  # known handlers, whatever an earlier test left
            self.addCleanup(signal.signal, number, signal.getsignal(number))
            signal.signal(number, signal.SIG_DFL)
        before = (signal.SIG_DFL, signal.SIG_DFL)
        code, said = self.boot_once(["q"], at=LATER)
        self.assertEqual(code, 0)
        self.assertEqual(seen["handlers"], (signal.SIG_IGN, signal.SIG_IGN))
        self.assertEqual(host.events[-1], "reboot")
        self.assertEqual(stick.flag_of(self.env.read_bytes()), "install")
        self.assertEqual((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGTERM)), before)

    def test_a_failure_before_the_handoff_is_retired(self):
        """Review 2, finding 6: the answer file cannot be written: the handoff is moved aside and the crypt removed too,
        so no boot within the 15 minutes arms without a new confirmation."""
        self.confirmed()
        real = media.write_synced

        def full(path, data):
            if path.name == "answer.toml":
                raise OSError(28, "No space left on device")
            real(path, data)
        with unittest.mock.patch.object(media, "write_synced", full):
            with self.assertRaises(Refused) as caught:
                self.boot_once(["q"], at=LATER)
        text = str(caught.exception)
        self.assertIn("nothing is armed", text)
        self.assertIn("the handoff was moved aside to refused/", text)
        self.assertFalse(self.handoff().exists())
        self.assertFalse((self.directory / media.CRYPT_FILE).exists())
        (moved,) = list((self.data / "refused").iterdir())
        self.assertIn("No space left on device", (moved / "refusal.txt").read_text())
        self.assertEqual(self.host.events[-1], "sync", "the undo reaches the stick before anything else (round 3, "
                                                       "finding 5)")

    def test_a_clearing_that_does_not_hold_is_named(self):
        """The write of the cleared block returns, but the medium keeps the flag: the read-back says so."""
        self.confirmed()
        real = media.write_synced

        def ignored(path, data):
            if data != stick.grubenv(False):
                real(path, data)

        def failing():
            raise Refused("systemctl reboot failed (exit 1)")
        self.host.reboot = failing
        with unittest.mock.patch.object(media, "write_synced", ignored):
            with self.assertRaises(Refused) as caught:
                self.boot_once(["q"], at=LATER)
        self.assertIn("NOT undone: the one-time flag (still there after the attempt)", str(caught.exception))

    def test_what_could_not_be_undone_is_named(self):
        self.confirmed()
        real = media.write_synced
        calls = []

        def stuck(path, data):
            calls.append(data)
            if data == stick.grubenv(False):
                raise OSError(30, "Read-only file system")
            real(path, data)

        def failing():
            raise Refused("systemctl reboot failed (exit 1)")
        self.host.reboot = failing
        with unittest.mock.patch.object(media, "write_synced", stuck):
            with self.assertRaises(Refused) as caught:
                self.boot_once(["q"], at=LATER)
        text = str(caught.exception)
        self.assertIn("NOT undone: the one-time flag (OSError: [Errno 30] Read-only file system)", text)
        self.assertNotIn("nothing is armed", text)
        self.assertIn("do not boot from it again", text)
        self.assertFalse((self.answer / "answer.toml").exists(), "the answer file is still removed")


class CryptsAndEntry(Stick):
    def test_every_crypt_is_tried(self):
        """Review 2, finding 8: a crypt that cannot be removed does not keep the next one."""
        first, second = self.bundle(name="syn-pve-01"), self.bundle(name="syn-pve-02")
        real, said = media.remove, []

        def stuck(path):
            if path.parent == first and path.name == media.CRYPT_FILE:
                raise OSError(30, "Read-only file system")
            real(path)
        with unittest.mock.patch.object(media, "remove", stuck):
            with self.assertRaises(Refused) as caught:
                media.drop_crypt(types.SimpleNamespace(data=self.data), ["syn-pve-01", "syn-pve-02"], said.append)
        self.assertIn("bundle syn-pve-01 (OSError: [Errno 30] Read-only file system)", str(caught.exception))
        self.assertTrue((first / media.CRYPT_FILE).exists())
        self.assertFalse((second / media.CRYPT_FILE).exists())
        self.assertIn(f"{media.MARK} bundle syn-pve-02: its crypt was removed", said)

    def test_the_reasons_not_written_is_its_own_message(self):
        self.directory = self.bundle()
        self.boot_once(CONFIRM)
        (self.handoff() / "plan.json").write_text("{}")
        real = media.write_synced

        def no_reasons(path, data):
            if path.name == "refusal.txt":
                raise OSError(28, "No space left on device")
            real(path, data)
        with unittest.mock.patch.object(media, "write_synced", no_reasons):
            with self.assertRaises(Refused) as caught:
                self.boot_once(["q"], at=LATER)
        text = str(caught.exception)
        self.assertIn("the handoff was moved aside to refused/", text)
        self.assertIn("but its reasons could not be written there", text)
        self.assertNotIn("could not be moved aside", text)
        self.assertFalse(self.handoff().exists())

    def test_entry_catches_every_exception(self):
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(media.entry(lambda: (_ for _ in ()).throw(RuntimeError("curses gave up"))), 1)
            self.assertEqual(media.entry(lambda: (_ for _ in ()).throw(Refused("no stick"))), 1)
        self.assertEqual(printed.getvalue().splitlines(),
                         [f"{media.MARK} stopped: RuntimeError: curses gave up", f"{media.MARK} refused: no stick"])

        def gone(*_args, **_kwargs):
            raise OSError(5, "Input/output error")
        with unittest.mock.patch("builtins.print", gone):
            self.assertEqual(media.entry(lambda: (_ for _ in ()).throw(RuntimeError("x"))), 1)


class Launcher(unittest.TestCase):
    """The launcher's check of itself and the package before any of it runs; a failure leaves a shell, never goes on."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-launch-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.doku, self.bin = self.dir / "doku", self.dir / "bin"
        (self.doku / "pkg" / "doku_proxmox_bootstrap").mkdir(parents=True)
        self.bin.mkdir()
        shutil.copy(media.LAUNCHER, self.doku / "launch")
        (self.doku / "pkg" / "doku_proxmox_bootstrap" / "media.py").write_text("# stand-in\n")
        bash = shutil.which("bash")
        # python3 stands in for the flow: it records its arguments and exits with the code asked for.
        (self.bin / "python3").write_text(f"#!{bash}\necho \"python3 $*\" >> \"$LOG\"\n"
                                          f"grep SigIgn /proc/$$/status >> \"$LOG\"\nexit \"${{FLOW_EXIT:-0}}\"\n")
        (self.bin / "python3").chmod(0o755)
        self.sums()

    def sums(self):
        files = sorted(p for p in self.doku.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
        import hashlib
        lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(self.doku)}" for p in files]
        (self.doku / "SHA256SUMS").write_text("\n".join(lines) + "\n")

    def launch(self, flow_exit=0):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "LOG": str(self.dir / "log"), "FLOW_EXIT": str(flow_exit),
               "HOME": str(self.dir)}
        done = subprocess.run([shutil.which("bash"), str(self.doku / "launch"), "--on-console"], capture_output=True,
                              text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        log = (self.dir / "log").read_text() if (self.dir / "log").exists() else ""
        return done, log

    def test_a_checked_copy_runs_the_flow(self):
        done, log = self.launch()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("DOKU-MEDIA launcher: 2 files checked against SHA256SUMS", done.stdout)
        self.assertIn(f"python3 -I -B -c ", log)
        self.assertIn(f"{self.doku}/pkg", log)
        self.assertNotIn("a shell follows", done.stdout)

    def test_each_damage_stops_before_the_flow_with_a_shell(self):
        cases = (
            (lambda: (self.doku / "pkg" / "doku_proxmox_bootstrap" / "media.py").write_text("# changed\n"),
             "a file beside the launcher does not match SHA256SUMS"),
            (lambda: (self.doku / "pkg" / "extra.py").write_text(""), "the files beside the launcher are not the ones SHA256SUMS lists"),
            (lambda: (self.doku / "SHA256SUMS").unlink(), "SHA256SUMS is missing beside the launcher"),
            (lambda: (self.doku / "pkg" / "link").symlink_to("/etc/hostname"), "a link beside the launcher"),
            (lambda: (self.doku / "SHA256SUMS").write_text((self.doku / "SHA256SUMS").read_text() + "junk\n"),
             "SHA256SUMS has a line that is not 'digest  ./path'"),
            (lambda: (self.doku / "pkg" / "doku_proxmox_bootstrap" / "media.py").unlink(),
             "the files beside the launcher are not the ones SHA256SUMS lists"),
        )
        for damage, words in cases:
            self.setUp()
            damage()
            done, log = self.launch()
            self.assertIn(f"DOKU-MEDIA launcher: {words}: nothing more is started; a shell follows", done.stdout, words)
            self.assertEqual(log, "", f"the flow never started: {words}")

    def test_the_flow_runs_with_ctrl_c_ignored(self):
        """Review 1, finding 4: an interrupt reaches neither the flow nor the launcher, so a shell is left."""
        _, log = self.launch()
        (line,) = [l for l in log.splitlines() if l.startswith("SigIgn:")]
        self.assertTrue(int(line.split()[1], 16) & (1 << (2 - 1)), line)

    def console_of(self, cmdline, ports=(), driver=None):
        """The launcher's console() on a stand-in command line, a stand-in /dev holding the ports given and, when given,
        the serial driver's list of ports (/proc/tty/driver/serial); without it, a list that cannot be read."""
        dev = self.dir / "dev"
        dev.mkdir(exist_ok=True)
        for port in ports:
            (dev / port).write_text("")
        (self.dir / "cmdline").write_text(cmdline + "\n")
        (self.dir / "serial").unlink(missing_ok=True)
        if driver is not None:
            (self.dir / "serial").write_text(driver)
        text = (self.doku / "launch").read_text()
        function = text[text.index("console() {"):text.index("\n}\n", text.index("console() {")) + 3]
        done = subprocess.run([shutil.which("bash"), "-c", function + '\nconsole "$1" "$2" "$3"', "-",
                               str(self.dir / "cmdline"), str(dev), str(self.dir / "serial")],
                              capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(done.stderr, "")
        return done.stdout.strip().removeprefix(str(dev) + "/")

    def test_the_console_is_the_last_console_the_kernel_was_given(self):
        self.assertEqual(self.console_of("quiet console=tty0 console=ttyS0,115200n8", ["ttyS0", "tty1"]), "ttyS0")
        self.assertEqual(self.console_of("console=ttyS0,115200n8 console=tty0", ["ttyS0", "tty1"]), "tty1")
        self.assertEqual(self.console_of("quiet", ["tty1"]), "tty1")
        self.assertEqual(self.console_of("console=ttyS12", ["ttyS12", "tty1"]), "tty1", "one digit only")
        self.assertEqual(self.console_of("console=/dev/sda", ["tty1"]), "tty1")

    def test_a_serial_console_that_cannot_be_opened_falls_back_to_tty1(self):
        """Review 1, finding 10: a stick built for a serial console, on a machine without that port."""
        self.assertEqual(self.console_of("console=ttyS1,115200n8", ["ttyS0", "tty1"]), "tty1")
        self.assertFalse((self.dir / "dev" / "ttyS1").exists(), "the test opens, never creates")

    def test_a_serial_port_without_a_uart_falls_back_to_tty1(self):
        """Review 2, finding 9: the driver reserves ttyS0 to ttyS3 whether or not the machine has them; their open works."""
        driver = ("serinfo:1.0 driver revision:\n"
                  "0: uart:16550A port:000003F8 irq:4 tx:0 rx:0\n"
                  "1: uart:unknown port:000002F8 irq:3\n")
        ports = ["ttyS0", "ttyS1", "tty1"]
        self.assertEqual(self.console_of("console=ttyS0,115200n8", ports, driver), "ttyS0")
        self.assertEqual(self.console_of("console=ttyS1,115200n8", ports, driver), "tty1")
        self.assertEqual(self.console_of("console=ttyS2,115200n8", ports + ["ttyS2"], driver), "tty1", "not listed")
        self.assertEqual(self.console_of("console=ttyS1", ports, driver + "11: uart:16550A port:000002E8 irq:3\n"),
                         "tty1", "port 11's line is not port 1's")
        self.assertEqual(self.console_of("console=ttyS1", ports), "ttyS1", "no list to read: the open decides")

    def test_a_flow_that_stops_leaves_a_shell(self):
        done, log = self.launch(flow_exit=1)
        self.assertIn("python3 -I -B", log)
        self.assertIn("DOKU-MEDIA launcher: the single-media flow stopped (exit 1): nothing more is started; a shell "
                      "follows", done.stdout)


if __name__ == "__main__":
    unittest.main()
