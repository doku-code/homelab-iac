"""The single stick (#1236): its layout, menus, one-time flag, recipes, release and assembly, offline with fakes; and
the layout's file systems written for real at their offsets when sfdisk, mkfs.fat, mke2fs and blkid are at hand."""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import contextlib  # noqa: E402
import io  # noqa: E402
import unittest.mock  # noqa: E402

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, answer, cli, plan, stick  # noqa: E402
from test_generator import FIXTURE, NOW, PASSWORD, SETTINGS, FakeRun  # noqa: E402

FIRST_BOOT = b"#!/bin/sh\n# synthetic first-boot script\n"
ISO = b"synthetic official iso"
LIVE = b"synthetic live image"


def settings():
    s = copy.deepcopy(SETTINGS)
    s["iso"]["sha256"] = hashlib.sha256(ISO).hexdigest()
    s["live"]["sha256"] = hashlib.sha256(LIVE).hexdigest()
    return s


def sbin(name):
    return shutil.which(name) or shutil.which(name, path="/usr/sbin:/sbin")


# What the container's xorriso reads back from a --pxe output (run 1 of #1236, comment 5246: the mode file, the disk
# info as the cd builder writes it, the known SORRY), for the synthetic release.
# What the release's read-back wrote from the real 9.3-1 --pxe image (#1236 comment 5250, the pinned container): the
# files byte for byte; the log as xorriso printed it, the known SORRY and its notes.
READBACK = {
    "auto-installer-mode.toml": 'mode = "partition"\npartition_label = "proxmox-ais"\n\n[http]\n',
    "disk-info": "RELEASE='9.3'\nISORELEASE='1'\nISONAME='proxmox-ve'\nARCH='amd64'\nPRODUCT='pve'\nPRODUCTLONG='Proxmox VE'\n",
    "answer": "absent\n",
    "xorriso.log": """xorriso 1.5.6 : RockRidge filesystem manipulator, libburnia project.

Copying of file objects from ISO image to disk filesystem is: Enabled
xorriso : NOTE : Loading ISO image tree from LBA 0
libisofs: WARNING : Found hidden El-Torito image. Its size could not be figured out, so image modify or boot image patching may lead to bad results.
libburn : SORRY : Read start address 882848s larger than number of readable blocks 835840
libisofs: NOTE : Found Protective MBR with size range larger than the medium capacity
xorriso : UPDATE :     925 nodes read in 1 seconds
xorriso : NOTE : Detected El-Torito boot information which currently is set to be discarded
Drive current: -indev '/r/pve.iso'
Media current: stdio file, overwriteable
Media status : is written , is appendable
Boot record  : El Torito , MBR protective-msdos-label cyl-align-off GPT APM
Media summary: 1 session, 835648 data blocks, 1632m data, 12.2g free
Volume id    : 'PVE'
xorriso : NOTE : Tolerated problem event of severity 'SORRY'
xorriso : UPDATE :       1 files restored (    59b) in 1 seconds = 0.0xD
Extracted from ISO image: file '/auto-installer-mode.toml'='/o/auto-installer-mode.toml'
xorriso : UPDATE :       1 files restored (   102b) in 1 seconds = 0.0xD
Extracted from ISO image: file '/.disk/info'='/o/disk-info'
""",
}


class Engine:
    """docker run …: plays the release or the assembly recipe, writing what each would leave in /work. readback: the
    files the release's xorriso read-back writes, changed (a value) or missing (None)."""
    def __init__(self, fail=False, readback=None, sums=None, size=None):
        self.fail, self.sums, self.size, self.calls, self.envs = fail, sums, size, [], []
        self.readback = {**READBACK, **(readback or {})}

    def __call__(self, argv, env=None, **kwargs):
        self.calls.append(argv)
        self.envs.append(env)
        mounts = {}
        for i, a in enumerate(argv):
            if a == "-v":
                host, inside, mode = argv[i + 1].rsplit(":", 2)
                mounts[inside] = (Path(host), mode)
        work, script = mounts["/work"][0], argv[-1]
        if self.fail:
            return subprocess.CompletedProcess(argv, 1)
        if "prepare-iso" in script:
            release = work / "release"
            (release / "loaders").mkdir(parents=True)
            for name in stick.RELEASE_FILES:
                (release / name).write_bytes(f"synthetic {name}".encode())
            lines = self.sums if self.sums is not None else [
                f"{hashlib.sha256((release / n).read_bytes()).hexdigest()}  {n}" for n in stick.RELEASE_FILES]
            (release / "SHA256SUMS").write_text("\n".join(lines) + "\n")
            (work / "readback").mkdir()
            # prepare-iso embeds the first-boot script it was given (/work/first-boot.sh) as /proxmox-first-boot
            (work / "readback" / "proxmox-first-boot").write_bytes((work / "first-boot.sh").read_bytes())
            for name, text in self.readback.items():
                if text is not None:
                    (work / "readback" / name).write_text(text)
                else:
                    (work / "readback" / name).unlink(missing_ok=True)
        else:
            total = int(re.search(r"truncate -s ([0-9]+) stick\.img", script).group(1))
            with open(work / "stick.img", "wb") as image:
                image.truncate(self.size if self.size is not None else total)
            (work / "loaders.sha256").write_text("a" * 64 + "  esp/EFI/BOOT/BOOTX64.EFI\n" + "b" * 64 + "  esp/EFI/BOOT/grubx64.efi\n")
        return subprocess.CompletedProcess(argv, 0)


class Layout(unittest.TestCase):
    def test_partitions_follow_each_other_on_mib_boundaries(self):
        parts, total = stick.layout(1800 * stick.MIB, 1400 * stick.MIB)
        self.assertEqual([p["label"] for p in parts], ["PROVBOOT", "PVEREL", "PROVLIVE", "PROXMOX-AIS", "PROVDATA"])
        self.assertEqual(parts[0]["start"], stick.MIB // stick.SECTOR)
        for before, after in zip(parts, parts[1:]):
            self.assertEqual(before["start"] + before["sectors"], after["start"])
        for p in parts:
            self.assertEqual(p["start"] % (stick.MIB // stick.SECTOR), 0)
        end = (parts[-1]["start"] + parts[-1]["sectors"]) * stick.SECTOR
        self.assertEqual(total, end + stick.MIB, "a MiB after the last partition for the backup GPT")
        self.assertGreater(parts[1]["sectors"] * stick.SECTOR, 1800 * stick.MIB * 1.02)
        self.assertGreater(parts[2]["sectors"] * stick.SECTOR, 1400 * stick.MIB * 1.02)
        self.assertLess(total, 4 * 1024 * stick.MIB, "no larger than its content needs")

    def test_answer_label_is_the_installers(self):
        """The installer looks for prepare-iso's label as given, then in upper and lower case; FAT keeps upper case."""
        (ais,) = [p for p in stick.PARTITIONS if p["number"] == 4]
        self.assertEqual(ais["label"], stick.ANSWER_LABEL.upper())
        self.assertLessEqual(len(ais["label"]), 11, "a FAT label holds 11 characters")

    def test_sfdisk_script(self):
        parts, _ = stick.layout(0, 0)
        text = stick.sfdisk_script(parts)
        self.assertTrue(text.startswith("label: gpt\nunit: sectors\nfirst-lba: 2048\n"))
        self.assertIn(f'start=2048, size={64 * 2048}, type={stick.TYPES["esp"]}, name="PROVBOOT"', text)
        self.assertEqual(text.count("start="), 5)


class Flag(unittest.TestCase):
    def test_grubenv_block(self):
        for armed, flag in ((True, "install"), (False, None)):
            block = stick.grubenv(armed)
            self.assertEqual(len(block), 1024)
            self.assertEqual(stick.flag_of(block), flag)
        cleared = stick.grubenv(True).replace(b"next_entry=install\n", b"next_entry=\n" + b"#" * 7)
        self.assertEqual(stick.flag_of(cleared), "")
        with self.assertRaises(Refused):
            stick.flag_of(b"# GRUB Environment Block\n")

    def test_menu_defaults_to_discovery_and_arms_only_after_clearing(self):
        text = stick.menu(SETTINGS["live"])
        lines = text.splitlines()
        self.assertIn("set default=discovery", lines)
        self.assertIn("set doku_armed=no", lines)
        # The flag is cleared, saved and read back before the installer becomes the default.
        order = [lines.index(s) for s in ('if [ "$next_entry" = "install" ]; then', "  set next_entry=",
                                          "  save_env --file $prefix/grubenv next_entry", "  set next_entry=unread",
                                          "  load_env --file $prefix/grubenv next_entry", '  if [ -z "$next_entry" ]; then',
                                          "    set doku_armed=yes", "    set default=install")]
        self.assertEqual(order, sorted(order))
        # The installer entry exists only inside the armed branch.
        start = lines.index('if [ "$doku_armed" = "yes" ]; then')
        entry = next(i for i, l in enumerate(lines) if "--id install" in l)
        self.assertGreater(entry, start)
        self.assertEqual(lines[-1], "fi")
        self.assertEqual(text.count("--id install"), 1)
        self.assertIn("chainloader /EFI/pve-installer/shimx64.efi", text)
        # The discovery system from the stick's own disk, not found by label.
        self.assertIn("  set root=($doku_disk,gpt3)", lines)
        self.assertNotIn("search", text)
        self.assertIn(f"  linux (loop){SETTINGS['live']['kernel']} boot=live components quiet splash findiso=/live.iso", lines)

    def test_serial_console(self):
        text = stick.menu(SETTINGS["live"], serial=True)
        self.assertIn("terminal_output console serial", text)
        self.assertIn("boot=live components findiso=/live.iso console=tty0 console=ttyS0,115200", text)
        installer = stick.installer_menu(serial=True)
        self.assertIn("linux /vmlinuz ro ramdisk_size=16777216 rw proxmox-start-auto-installer console=tty0 "
                      "console=ttyS0,115200", installer)
        self.assertNotIn("serial", stick.installer_menu())

    def test_installer_entry(self):
        lines = stick.installer_menu().splitlines()
        self.assertIn("set root=($doku_disk,gpt2)", lines)
        self.assertIn("initrd /initrd.img newc:proxmox.iso:/pve.iso", lines)
        self.assertIn("linux /vmlinuz ro ramdisk_size=16777216 rw quiet splash=silent proxmox-start-auto-installer", lines)
        self.assertLess(lines.index("rmmod tpm"), lines.index("initrd /initrd.img newc:proxmox.iso:/pve.iso"))
        self.assertEqual(lines[-1], "boot")
        self.assertIn("initrd /initrd.img", stick.installer_menu(newc=False).splitlines())
        self.assertNotIn("newc", stick.installer_menu(newc=False))


class Recipes(unittest.TestCase):
    def test_release_recipe(self):
        script = stick.release_script(SETTINGS["assistant"], "/source/proxmox-ve_9.3-1.iso", "proxmox-ve_9.3-1")
        self.assertIn("prepare-iso /source/proxmox-ve_9.3-1.iso --fetch-from partition --on-first-boot /work/first-boot.sh "
                      "--pxe --output /work/release --tmp /work", script)
        self.assertIn("mv /work/release/proxmox-ve_9.3-1-auto-from-partition.iso /work/release/pve.iso", script)
        for absent in ("--answer-file", "validate-answer", "--show-sensitive", "--partition-label", "inspect-iso"):
            self.assertNotIn(absent, script)
        # The read-back by the container's xorriso at the threshold FAILURE (comment 5246): the known SORRY of a --pxe
        # image passes, a missing file does not; whether /answer.toml is there is asked apart.
        steps = script.split(" && ")
        self.assertIn("xorriso -return_with FAILURE 32 -osirrox on -indev /work/release/pve.iso -extract /auto-installer-mode.toml "
                      "/work/readback/auto-installer-mode.toml -extract /proxmox-first-boot /work/readback/proxmox-first-boot "
                      "-extract /.disk/info /work/readback/disk-info 2> /work/readback/xorriso.log", steps)
        self.assertLess(steps.index("mv /work/release/proxmox-ve_9.3-1-auto-from-partition.iso /work/release/pve.iso"),
                        [i for i, s in enumerate(steps) if "-extract /.disk/info" in s][0])
        self.assertIn("if xorriso -return_with FAILURE 32 -osirrox on -indev /work/release/pve.iso -extract /answer.toml "
                      "/work/readback/answer.toml 2>/dev/null; then echo present; else echo absent; fi > /work/readback/answer", steps)
        # Every exit hands the run's directory back, before anything is written into it (run 1: a root-owned release left).
        self.assertEqual(steps[:4], ["trap 'chown -R \"$HOST_IDS\" /work 2>/dev/null || true' EXIT", "trap 'exit 143' TERM",
                                     "trap 'exit 129' HUP", "trap 'exit 130' INT"])
        self.assertEqual(subprocess.run(["sh", "-n", "-c", script]).returncode, 0)
        self.assertIn("ca-certificates curl xorriso mtools", script)
        self.assertLess(script.index("sha256sum -c"), script.index("proxmox-auto-install-assistant="))
        self.assertIn("-indev /source/proxmox-ve_9.3-1.iso -extract /efi.img", script)
        self.assertIn("sha256sum vmlinuz initrd.img pve.iso loaders/shimx64.efi loaders/grubx64.efi > SHA256SUMS", script)

    def test_assembly_recipe(self):
        s = settings()
        parts, total = stick.layout(10 * stick.MIB, 10 * stick.MIB)
        script = stick.assembly_script(s["stick"], parts, total, True)
        steps = script.split(" && ")
        build = stick.BUILD
        for name in ("shim", "grub"):
            fetch = steps.index(f"curl -fsSL -o {build}/{name}.deb '{s['stick'][name]['url']}'")
            self.assertEqual(steps[fetch + 1], f"echo '{s['stick'][name]['sha256']}  {build}/{name}.deb' | sha256sum -c --quiet")
            self.assertGreater(steps.index(f"dpkg-deb -x {build}/{name}.deb {build}/debs"), fetch + 1)
        # Nothing but the image and the loaders' sums is written into the mounted work directory (finding 7): every
        # directory a step makes is under the container's own /tmp.
        self.assertTrue(build.startswith("/tmp/") and steps.index(f"mkdir -p {build}") < steps.index("cd /work"))
        for step in steps:
            words = step.split()
            written = (words[2:] if step.startswith("mkdir -p ") else words[-1:] if step.startswith(("cp ", "dpkg-deb -x "))
                       else [words[words.index("-o") + 1]] if step.startswith("curl ") else [])
            for path in written:
                self.assertTrue(path.startswith(build), (step, path))
        self.assertIn(f"(cd {build}; sha256sum esp/EFI/BOOT/BOOTX64.EFI esp/EFI/BOOT/grubx64.efi) > loaders.sha256", steps)
        self.assertLess(steps.index("(cd /release; sha256sum -c --quiet SHA256SUMS)"), steps.index(f"truncate -s {total} stick.img"))
        by = {p["label"]: p for p in parts}
        self.assertIn(f"mkfs.fat -F 32 -s 1 -n PROVBOOT --offset {by['PROVBOOT']['start']} stick.img "
                      f"{by['PROVBOOT']['sectors'] // 2} >/dev/null", steps)
        self.assertIn(f"mcopy -i stick.img@@{by['PROXMOX-AIS']['start'] * 512} ais/answer.toml ::/answer.toml", steps)
        self.assertIn(f"mke2fs -q -t ext4 -L PROVLIVE -m 0 -E offset={by['PROVLIVE']['start'] * 512},root_owner=0:0 -d /livefs "
                      f"stick.img {by['PROVLIVE']['sectors'] // 2}k", steps)
        self.assertNotIn("answer.toml", stick.assembly_script(s["stick"], parts, total, False))
        for word in ("losetup", "mount ", "sudo", "--privileged"):
            self.assertNotIn(word, script)

    def test_loader_pins(self):
        stick.check_loaders(settings()["stick"])
        for change, words in ((lambda l: l["shim"].update(url="https://deb.debian.org/debian/pool/main/s/x/x_1_amd64.deb"),
                               "snapshot.debian.org"),
                              (lambda l: l["grub"].update(sha256="0" * 63), "SHA-256"),
                              (lambda l: l.pop("grub"), "missing")):
            loaders = copy.deepcopy(settings()["stick"])
            change(loaders)
            with self.subTest(words=words), self.assertRaises(Refused) as caught:
                stick.check_loaders(loaders)
            self.assertIn(words, str(caught.exception))


class Build(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-stick-test-"))
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "cache").mkdir()
        self.source = self.dir / "cache/proxmox-ve_9.3-1.iso"
        self.source.write_bytes(ISO)
        self.live = self.dir / "cache/debian-live.iso"
        self.live.write_bytes(LIVE)
        self.work = self.dir / "work"
        self.work.mkdir(mode=0o700)
        self.settings = settings()

    def release(self, engine=None):
        return stick.build_release(self.settings, self.work, self.source, FIRST_BOOT, "docker", engine or Engine())

    def test_release(self):
        engine = Engine()
        path, record = self.release(engine)
        self.assertEqual(path, self.work / "release")
        self.assertEqual(sorted(record["files"]), sorted(stick.RELEASE_FILES))
        self.assertEqual(record["first_boot_sha256"], hashlib.sha256(FIRST_BOOT).hexdigest())
        self.assertEqual(json.loads((path / "release.json").read_text()), record)
        (argv,) = engine.calls
        self.assertIn(f"{self.source.parent.resolve()}:/source:ro", argv)
        self.assertEqual([p.name for p in self.work.iterdir()], ["release"], "the run's own directory is removed")
        self.assertEqual(stick.check_release(path, self.settings, FIRST_BOOT), record)
        # Built again: the new release replaces the old one.
        self.release()
        self.assertEqual([p.name for p in self.work.iterdir()], ["release"])

    def test_release_refusals(self):
        mode, info = READBACK["auto-installer-mode.toml"], READBACK["disk-info"]
        bad = [(Engine(fail=True), "the assistant failed"),
               (Engine(readback={"auto-installer-mode.toml": mode.replace('"partition"\n', '"iso"\n', 1)}), "fetch mode partition"),
               (Engine(readback={"auto-installer-mode.toml": mode.replace("proxmox-ais", "other")}), "fetch mode partition"),
               (Engine(readback={"auto-installer-mode.toml": mode + 'url = "https://example.test/answer"\n'}), "fetch mode partition"),
               (Engine(readback={"auto-installer-mode.toml": mode + "[other]\n"}), "fetch mode partition"),
               (Engine(readback={"auto-installer-mode.toml": "mode = partition\n"}), "is not TOML"),
               (Engine(readback={"disk-info": info.replace("RELEASE='9.3'", "RELEASE='9.2'")}), "not Proxmox VE 9.3-1"),
               (Engine(readback={"disk-info": info.replace("ISORELEASE='1'", "ISORELEASE='2'")}), "not Proxmox VE 9.3-1"),
               (Engine(readback={"disk-info": info.replace("PRODUCT='pve'", "PRODUCT='pbs'")}), "not Proxmox VE 9.3-1"),
               (Engine(readback={"disk-info": info.replace("PRODUCTLONG='Proxmox VE'", "PRODUCTLONG='Proxmox Backup Server'")}),
                "not Proxmox VE 9.3-1"),
               (Engine(readback={"proxmox-first-boot": "#!/bin/sh\n# another script\n"}), "first-boot script is not the planned one"),
               (Engine(readback={"answer": "present\n"}), "holds an answer file"),
               (Engine(readback={"answer.toml": "[global]\n"}), "holds an answer file"),
               (Engine(readback={"xorriso.log": READBACK["xorriso.log"] + "libisofs: SORRY : Cannot read file\n"}),
                "more than the known SORRY"),
               (Engine(readback={"xorriso.log": "libburn : FAILURE : Cannot read\n"}), "more than the known SORRY"),
               (Engine(sums=["0" * 64 + "  vmlinuz"]), "SHA256SUMS does not list")]
        bad += [(Engine(readback={name: None}), "not read back in full") for name in READBACK]
        bad += [(Engine(readback={"proxmox-first-boot": None}), "not read back in full")]
        for engine, words in bad:
            with self.subTest(words=words), self.assertRaises(Refused) as caught:
                self.release(engine)
            self.assertIn(words, str(caught.exception))
            self.assertEqual(list(self.work.iterdir()), [], "nothing is kept")
        # A run's directory that cannot be removed (root-owned after an interrupted rootful run): the refusal says so,
        # never that nothing is kept.
        from unittest import mock
        with mock.patch.object(stick.shutil, "rmtree"), self.assertRaises(Refused) as caught:
            self.release(Engine(readback={"answer": "present\n"}))
        (left,) = self.work.iterdir()
        self.assertIn(f"holds an answer file: no release is kept; the run's directory {left} is left", str(caught.exception))
        shutil.rmtree(left)
        self.source.write_bytes(b"other")
        engine = Engine()
        with self.assertRaises(Refused) as caught:
            self.release(engine)
        self.assertIn("differs from the pinned one", str(caught.exception))
        self.assertEqual(engine.calls, [])

    def test_check_release(self):
        path, _ = self.release()
        (path / "pve.iso").write_bytes(b"changed")
        with self.assertRaises(Refused) as caught:
            stick.check_release(path, self.settings, FIRST_BOOT)
        self.assertIn("pve.iso: missing or not the file the release recorded", str(caught.exception))
        path, _ = self.release()
        with self.assertRaises(Refused) as caught:
            stick.check_release(path, self.settings, b"#!/bin/sh\n# another script\n")
        self.assertIn("first_boot_sha256", str(caught.exception))
        other = copy.deepcopy(self.settings)
        other["stick"]["grub"]["version"] = "1+2.0+other"
        with self.assertRaises(Refused) as caught:
            stick.check_release(path, other, FIRST_BOOT)
        self.assertIn("recipe", str(caught.exception))

    def plan(self, answer):
        return {"digest": "d" * 64, "valid_until": "2027-01-07T00:00:00Z",
                "digests": {"first_boot": hashlib.sha256(FIRST_BOOT).hexdigest(), "source_iso": self.settings["iso"]["sha256"],
                            "answer": hashlib.sha256(answer.encode()).hexdigest()}}

    def assemble(self, answer, engine=None, **kwargs):
        release, _ = self.release()
        return stick.assemble(self.settings, release, self.live, answer, self.work, "syn-pve-01-stick", "docker",
                              engine or Engine(), FIRST_BOOT, **kwargs)

    def test_assemble_with_the_plans_answer(self):
        answer = '[global]\nroot-password-hashed = "$6$synthetic"\n'
        engine = Engine()
        image, manifest = self.assemble(answer, engine, plan=self.plan(answer))
        self.assertEqual(oct(image.stat().st_mode & 0o777), "0o600")
        self.assertEqual(manifest["image"]["bytes"], image.stat().st_size)
        self.assertEqual((manifest["armed"], manifest["newc"], manifest["plan_digest"]), (True, True, "d" * 64))
        self.assertEqual(manifest["loaders"]["shim"], {"version": "1.0+syn", "sha256": "a" * 64})
        self.assertEqual(manifest["loaders"]["grub"], {"version": "1+2.0+syn", "sha256": "b" * 64})
        self.assertIn("sensitive", manifest["disposal"])
        text = (self.work / "syn-pve-01-stick.json").read_text()
        self.assertNotIn("$6$synthetic", text, "the manifest holds no password hash")
        argv = engine.calls[-1]
        self.assertIn(f"{(self.work / 'release').resolve()}:/release:ro", argv)
        self.assertIn(f"{self.live.resolve()}:/livefs/live.iso:ro", argv)
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["release", "syn-pve-01-stick.img", "syn-pve-01-stick.json"])

    def test_reusable_stick_holds_no_answer(self):
        image, manifest = self.assemble(None)
        self.assertEqual((manifest["armed"], manifest["answer_sha256"]), (False, None))
        self.assertEqual(manifest["disposal"], "holds no answer and no secret")

    def test_assembly_refusals(self):
        answer = "[global]\n"
        for kwargs, words in ((dict(plan=self.plan("[other]\n")), "the answer is not the plan's"),):
            with self.subTest(words=words), self.assertRaises(Refused) as caught:
                self.assemble(answer, **kwargs)
            self.assertIn(words, str(caught.exception))
        plan = self.plan(answer)
        plan["digests"]["first_boot"] = "0" * 64
        with self.assertRaises(Refused) as caught:
            self.assemble(answer, plan=plan)
        self.assertIn("another first-boot script or ISO", str(caught.exception))
        self.live.write_bytes(b"other live image")
        with self.assertRaises(Refused) as caught:
            self.assemble(answer)
        self.assertIn("differs from the pinned live image", str(caught.exception))
        self.live.write_bytes(LIVE)
        for engine in (Engine(fail=True), Engine(size=1)):
            with self.assertRaises(Refused) as caught:
                self.assemble(answer, engine)
            self.assertIn("not assembled", str(caught.exception))
            self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["release"])
        with self.assertRaises(Refused) as caught:
            stick.assemble(self.settings, self.work / "release", self.live, answer, self.work, "../x", "docker", Engine(),
                           FIRST_BOOT)
        self.assertIn("not a stick name", str(caught.exception))


class Cli(unittest.TestCase):
    """The release and stick commands: the stick goes through the iso stage's gate (plan, digest, expiry)."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-stick-cli-"))
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "cache").mkdir()
        self.source = self.dir / "cache/proxmox-ve_9.3-1.iso"
        self.source.write_bytes(ISO)
        self.live = self.dir / "cache/debian-live.iso"
        self.live.write_bytes(LIVE)
        self.settings = self.dir / "settings.yaml"
        self.settings.write_text(yaml.safe_dump(settings()))
        self.input = self.dir / "input.json"
        self.input.write_text(json.dumps(FIXTURE))
        self.work, self.releases = self.dir / "work", self.dir / "releases"

    def cli(self, *args, engine=None):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.dict(os.environ, {FIXTURE["secrets"]["root_password"]["key"]: PASSWORD}), \
                unittest.mock.patch.object(plan, "utcnow", lambda: NOW), \
                unittest.mock.patch.object(answer.subprocess, "run", FakeRun()), \
                unittest.mock.patch.object(cli, "FIRST_BOOT", self.dir / "first-boot.sh"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            (self.dir / "first-boot.sh").write_bytes(FIRST_BOOT)
            code = cli.main(list(args), run=engine or Engine())
        return code, out.getvalue(), err.getvalue()

    def common(self):
        return ["--settings", str(self.settings), "--input", str(self.input), "--workdir", str(self.work)]

    def test_release_then_stick(self):
        code, out, err = self.cli("release", "--settings", str(self.settings), "--workdir", str(self.releases),
                                  "--source-iso", str(self.source), "--engine", "docker")
        self.assertEqual(code, 0, err)
        self.assertIn("for the single stick", out)
        stick_args = ["stick", *self.common(), "--release", str(self.releases / "release"), "--live-iso", str(self.live),
                      "--engine", "docker"]
        code, _, err = self.cli(*stick_args, "--authorized-digest", "0" * 64)
        self.assertEqual(code, 1)
        self.assertIn("no plan", err)
        code, _, err = self.cli("plan", *self.common())
        self.assertEqual(code, 0, err)
        digest = json.loads((self.work / "plan.json").read_text())["digest"]
        engine = Engine()
        code, _, err = self.cli(*stick_args, "--authorized-digest", "e" * 64, engine=engine)
        self.assertEqual((code, engine.calls), (1, []))
        self.assertIn("is not this plan's", err)
        code, out, err = self.cli(*stick_args, "--authorized-digest", digest, "--serial-console", engine=engine)
        self.assertEqual(code, 0, err)
        manifest = json.loads((self.work / "syn-pve-01-stick.json").read_text())
        self.assertEqual((manifest["plan_digest"], manifest["armed"], manifest["serial_console"]), (digest, True, True))
        self.assertEqual(manifest["answer_sha256"], json.loads((self.work / "plan.json").read_text())["digests"]["answer"])
        self.assertNotIn(FIXTURE["secrets"]["root_password"]["key"], engine.envs[-1], "the engine never holds the password")
        self.assertNotIn(PASSWORD, out + err + " ".join(engine.calls[-1]))


@unittest.skipUnless(all(sbin(t) for t in ("sfdisk", "mkfs.fat", "mke2fs", "blkid")),
                     "sfdisk, mkfs.fat, mke2fs and blkid are needed")
class RealLayout(unittest.TestCase):
    """The assembly recipe's partition and file-system steps, run as they are on a small sparse image, without root:
    the GPT and every file system where the layout says, with its label (mcopy and the downloads are the container's)."""
    def test_file_systems_at_their_offsets(self):
        workdir = Path(tempfile.mkdtemp(prefix="doku-stick-real-"))
        self.addCleanup(shutil.rmtree, workdir)
        (workdir / "menu").mkdir()
        (workdir / "livefs").mkdir()
        (workdir / "livefs/live.iso").write_bytes(b"x" * 4096)
        parts, total = stick.layout(4 * stick.MIB, 4 * stick.MIB)
        (workdir / "menu/layout.sfdisk").write_text(stick.sfdisk_script(parts))
        script = stick.assembly_script(settings()["stick"], parts, total, False)
        wanted = [s for s in script.split(" && ") if re.match(r"(truncate|sfdisk|mkfs\.fat|mke2fs) ", s)]
        env = {**os.environ, "PATH": os.environ.get("PATH", "") + ":/usr/sbin:/sbin"}
        for step in wanted:
            step = step.replace("-d /livefs", f"-d {workdir / 'livefs'}")
            done = subprocess.run(["sh", "-c", step], cwd=workdir, env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, f"{step}: {done.stderr}")
        image = workdir / "stick.img"
        self.assertEqual(image.stat().st_size, total)
        table = json.loads(subprocess.run([sbin("sfdisk"), "--json", str(image)], capture_output=True, text=True,
                                          check=True).stdout)["partitiontable"]
        self.assertEqual([(p["start"], p["size"], p["name"]) for p in table["partitions"]],
                         [(p["start"], p["sectors"], p["label"]) for p in parts])
        for p in parts:
            seen = subprocess.run([sbin("blkid"), "-p", "-O", str(p["start"] * stick.SECTOR), "-o", "export", str(image)],
                                  capture_output=True, text=True, env=env).stdout
            self.assertIn(f"LABEL={p['label']}", seen.splitlines(), p["label"])
            self.assertIn(f"TYPE={p['fs']}", seen.splitlines(), p["label"])


if __name__ == "__main__":
    unittest.main()
