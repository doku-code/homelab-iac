"""first-boot.sh's step 4 (#1236, comments 5488 and 5493): the first-boot report onto the provisioning stick, as
doku.first-boot-report/1, when exactly one stick is attached. The script's own step, run alone in sh against a fake
/sys/block, with stand-ins for lsblk, mount, umount, hostname, date and sync that log their arguments; perl is the
real one (the installed system's)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from doku_proxmox_bootstrap import cli, contracts, installation_result, stick  # noqa: E402

STAMP = "20270101T120000Z"
BEGIN, END = "# doku-stick-result: begin\n", "# doku-stick-result: end\n"
OPTIONS = "nosuid,nodev,noexec,nosymfollow"
RO = f"mount -t ext4 -o ro,noload,errors=remount-ro,{OPTIONS}"  # the manifest's check (review 2, finding 3)
RW = f"mount -t ext4 -o errors=remount-ro,{OPTIONS}"  # the write, after a manifest was found


def heredoc(name):
    """What the script's step 4 writes from its heredoc <<'name' (the step itself, or its perl)."""
    text = cli.FIRST_BOOT.read_text()
    step = text[text.index(BEGIN):text.index(END)]
    start = step.index(f"<<'{name}'\n") + len(f"<<'{name}'\n")
    return step[start:step.index(f"\n{name}\n", start) + 1]


class World:
    """A fake /sys/block and the stand-ins. disks: name -> dict(removable="0"|"1", usb=bool, parts=[(name, label)]);
    filesystems: partition name -> directory the stand-in mount shows at the mount point."""

    def __init__(self, base):
        self.base = Path(base)
        self.sys, self.run, self.report, self.bin = (self.base / n for n in ("sys-block", "run", "report", "bin"))
        for path in (self.sys, self.run, self.report, self.bin):
            path.mkdir()
        self.log = self.base / "log"
        self.log.write_text("")
        self.stand_ins()

    def stand_ins(self):
        sh = shutil.which("sh")
        log = self.log
        scripts = {
            "lsblk": f'echo "lsblk $*" >> "{log}"\nfor a in "$@"; do last=$a; done\ncat "{self.base}/lsblk-${{last##*/}}"\n',
            # The mount point becomes the partition's directory (a link: the stand-in's way to "mount" it).
            "mount": f'echo "mount $*" >> "{log}"\nfor a in "$@"; do prev=$dev; dev=$a; done\n'
                     f'part=${{prev##*/}}\n[ -d "{self.base}/fs-$part" ] || exit 32\n'
                     f'rmdir "$dev" && ln -s "{self.base}/fs-$part" "$dev"\n',
            "umount": f'echo "umount $*" >> "{log}"\nfor a in "$@"; do last=$a; done\n'
                      f'[ -L "$last" ] || exit 32\nrm "$last" && mkdir "$last"\n',
            # A mount point is mounted when the stand-in mount made it a link.
            "mountpoint": f'echo "mountpoint $*" >> "{log}"\nfor a in "$@"; do last=$a; done\n[ -L "$last" ] || exit 32\n',
            "hostname": "echo syn-pve-01\n",
            "date": f"echo {STAMP}\n",
            "sync": f'echo "sync" >> "{log}"\n',
        }
        for name, body in scripts.items():
            (self.bin / name).write_text(f"#!{sh}\n{body}")
            (self.bin / name).chmod(0o755)

    def disk(self, name, parts, removable="1", usb=True, device=True):
        if usb:
            real = self.base / "devices" / "pci0000:00" / "usb1" / "1-1" / "host0" / "block" / name
            real.mkdir(parents=True)
            (self.sys / name).symlink_to(real)
        else:
            (self.sys / name).mkdir()
        target = self.sys / name
        (target / "removable").write_text(removable + "\n")
        if device:
            (target / "device").mkdir()
        lines = [f"disk {name} "] + [f"part {p} {label}" for p, label in parts]
        (self.base / f"lsblk-{name}").write_text("\n".join(lines) + "\n")

    def stick(self, name="sdb", contract=stick.STICK_CONTRACT, **kwargs):
        self.disk(name, [(f"{name}1", "PROVBOOT"), (f"{name}2", "PVEREL"), (f"{name}3", "PROVLIVE"),
                         (f"{name}4", "PROXMOX-AIS"), (f"{name}5", "PROVDATA")], **kwargs)
        data = self.base / f"fs-{name}5"
        data.mkdir()
        if contract is not None:
            (data / "stick.json").write_text(json.dumps({"contract": contract, "generator": "0.0.0"}))
        return data

    def reports(self, entries):
        for name, text in entries.items():
            (self.report / name).write_text(text)

    def run_step(self, perl=True):
        """The step as systemd-run starts it: the two files the script writes, then sh on the step's."""
        (self.report / "stick-step.sh").write_text(heredoc("STEP"))
        (self.report / "stick-write.pl").write_text(heredoc("PERL"))
        path = f"{self.bin}:/usr/bin:/bin"
        if not perl:
            hidden = self.base / "no-perl"
            hidden.mkdir()
            for tool in ("sh", "cat", "readlink", "awk", "wc", "mktemp", "rmdir", "timeout", "printf", "rm", "ln",
                         "mkdir"):
                if shutil.which(tool):
                    (hidden / tool).symlink_to(shutil.which(tool))
            path = f"{self.bin}:{hidden}"
        done = subprocess.run(["sh", str(self.report / "stick-step.sh"), str(self.sys), str(self.run), str(self.report)],
                              capture_output=True, text=True, timeout=120, env={"PATH": path, "LC_ALL": "C"})
        return done.returncode, done.stdout + done.stderr, self.log.read_text().splitlines()


def report_entries(observed):
    """The first-boot report files as the verification reads them (installation_result.report_of)."""
    return installation_result.report_of(observed)


class Step(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="doku-first-boot-stick-")
        self.addCleanup(shutil.rmtree, self.base)
        self.world = World(self.base)
        self.world.reports({"status": "hostname 0\n", "done": "2027-01-01T12:00:00Z\n", "cluster": "standalone\n",
                            "host-keys": "256 SHA256:" + "A" * 43 + " root@syn-pve-01 (ED25519)\n",
                            "hostname": "syn-pve-01.example.test\n", "pveversion": "proxmox-ve: 9.3.1\n"})

    def written(self, data):
        results = data / "results"
        return sorted(p.name for p in results.iterdir()) if results.is_dir() else []

    def assert_unmounted(self, log):
        mounts = [line for line in log if line.startswith("mount ")]
        self.assertEqual(len([line for line in log if line.startswith("umount ")]), len(mounts))
        self.assertEqual(list(self.world.run.iterdir()), [], "the mount point is removed")

    def mounts(self, log):
        return [line.split(" /dev/")[0] for line in log if line.startswith("mount ")]

    def test_the_report_onto_the_one_stick(self):
        data = self.world.stick()
        self.world.disk("sda", [("sda1", "EFI"), ("sda3", "PROVDATA")], removable="0")
        code, out, log = self.world.run_step()
        self.assertEqual(code, 0, out)
        self.assertIn(f"written: results/syn-pve-01-{STAMP}.json", out)
        (name,) = self.written(data)
        path = data / "results" / name
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct((data / "results").stat().st_mode & 0o777), "0o700")
        document = json.loads(path.read_text())
        self.assertEqual(contracts.errors(document, installation_result.FIRST_BOOT_REPORT), [])
        self.assertEqual(installation_result.read_report(document),
                         {n: (self.world.report / n).read_text() for n in installation_result.REPORT_ENTRIES})
        self.assertEqual(self.mounts(log), [RO, RW], "the manifest read-only first, then the write")
        self.assertTrue(all(" /dev/sdb5 " in line for line in log if line.startswith("mount ")))
        self.assertIn("sync", log)
        self.assertLess(log.index("sync"), max(i for i, l in enumerate(log) if l.startswith("umount ")))
        self.assert_unmounted(log)
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["results", "stick.json"], "nothing else written")


    def test_left_alone(self):
        """No stick, a fixed disk with the labels, a disk with only one of them, one without a device: no mount."""
        for case in ("none", "fixed", "usb-not-removable", "removable-not-usb", "one-label", "virtual"):
            with self.subTest(case):
                self.setUp()
                if case == "fixed":
                    self.world.stick(removable="0", usb=False)
                elif case == "usb-not-removable":  # review 2, finding 7: both, as the live system requires
                    self.world.stick(removable="0")
                elif case == "removable-not-usb":  # a hot-swap or eSATA port the kernel marks removable
                    self.world.stick(usb=False)
                elif case == "one-label":
                    self.world.disk("sdb", [("sdb5", "PROVDATA")])
                elif case == "virtual":
                    self.world.stick(device=False)
                code, out, log = self.world.run_step()
                self.assertEqual(code, 0)
                self.assertIn("no provisioning stick attached: nothing written", out)
                self.assertFalse([line for line in log if line.startswith(("mount ", "umount "))], log)
                self.assertEqual(list(self.world.run.iterdir()), [])

    def test_two_sticks_none_is_used(self):
        first, second = self.world.stick("sdb"), self.world.stick("sdc")
        code, out, log = self.world.run_step()
        self.assertEqual(code, 0)
        self.assertIn("2 provisioning sticks attached: none is used", out)
        self.assertFalse([line for line in log if line.startswith("mount ")])
        self.assertEqual((self.written(first), self.written(second)), ([], []))

    def test_a_disk_with_two_data_partitions_is_not_a_stick(self):
        self.world.disk("sdb", [("sdb1", "PROVBOOT"), ("sdb5", "PROVDATA"), ("sdb6", "PROVDATA")])
        self.assertIn("no provisioning stick attached", self.world.run_step()[1])

    def test_without_the_manifest_nothing_is_written(self):
        for contract in (None, "doku.provisioning-stick/2", "other"):
            with self.subTest(contract):
                self.setUp()
                data = self.world.stick(contract=contract)
                code, out, log = self.world.run_step()
                self.assertEqual(code, 0)
                self.assertIn("nothing written" if contract else "no readable stick.json", out)
                self.assertIn("not a provisioning stick's manifest: never mounted read-write, nothing written", out)
                self.assertEqual(self.mounts(log), [RO], "never mounted read-write (review 2, finding 3)")
                self.assertEqual(self.written(data), [])
                self.assertFalse((data / "results").exists())
                self.assert_unmounted(log)

    def test_a_manifest_that_is_a_link_is_not_read(self):
        data = self.world.stick(contract=None)
        real = Path(self.base) / "elsewhere.json"
        real.write_text(json.dumps({"contract": stick.STICK_CONTRACT}))
        (data / "stick.json").symlink_to(real)
        _, out, _ = self.world.run_step()
        self.assertIn("no readable stick.json", out)
        self.assertEqual(self.written(data), [])

    def test_an_existing_result_is_never_overwritten(self):
        data = self.world.stick()
        (data / "results").mkdir()
        earlier = data / "results" / f"syn-pve-01-{STAMP}.json"
        earlier.write_text("earlier\n")
        code, out, log = self.world.run_step()
        self.assertEqual(code, 0)
        self.assertIn("File exists: nothing written", out)
        self.assertEqual(earlier.read_text(), "earlier\n")
        self.assert_unmounted(log)

    def test_results_as_a_link_is_refused(self):
        data = self.world.stick()
        elsewhere = Path(self.base) / "elsewhere"
        elsewhere.mkdir()
        (data / "results").symlink_to(elsewhere)
        _, out, log = self.world.run_step()
        self.assertIn("results is not a directory: nothing written", out)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assert_unmounted(log)

    def test_a_report_file_that_is_a_link_or_missing_is_empty(self):
        data = self.world.stick()
        (self.world.report / "pveversion").unlink()
        (self.world.report / "pveversion").symlink_to("/etc/hostname")
        (self.world.report / "cluster").unlink()
        self.world.run_step()
        (name,) = self.written(data)
        document = json.loads((data / "results" / name).read_text())
        self.assertEqual((document["pveversion"], document["cluster"]), ("", ""))

    def test_never_fails_the_first_boot(self):
        """Mount refused, perl missing: logged, exit 0, nothing left mounted."""
        self.world.stick()
        shutil.rmtree(Path(self.base) / "fs-sdb5")
        code, out, log = self.world.run_step()
        self.assertEqual(code, 0)
        self.assertIn("the stick's PROVDATA could not be mounted read-only", out)
        self.assertIn("never mounted read-write, nothing written", out)
        self.assertEqual(self.mounts(log), [RO])
        self.assertEqual(list(self.world.run.iterdir()), [])
        self.setUp()
        data = self.world.stick()
        code, out, log = self.world.run_step(perl=False)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.written(data), [])
        self.assert_unmounted(log)

    def test_a_mount_that_times_out_but_happened_is_unmounted(self):
        """Review 2, finding 2: timeout returns 124 and the kernel mounted all the same."""
        data = self.world.stick()
        mount = self.world.bin / "mount"
        mount.write_text(mount.read_text() + "exit 124\n")
        code, out, log = self.world.run_step()
        self.assertEqual(code, 0)
        self.assertEqual(self.written(data), [])
        self.assertTrue([line for line in log if line.startswith("umount ")], log)
        self.assert_unmounted(log)

    def test_a_mountpoint_that_cannot_say_still_unmounts(self):
        """mountpoint hung (timeout's 124) or failing (1): the mount point is unmounted all the same; only 32, "not a
        mount point", skips it."""
        for code in ("124", "1"):
            with self.subTest(code):
                self.setUp()
                self.world.stick()
                (self.world.bin / "mountpoint").write_text(f"#!{shutil.which('sh')}\nexit {code}\n")
                _, _, log = self.world.run_step()
                self.assert_unmounted(log)

    def test_every_command_is_bounded_with_a_kill(self):
        step = heredoc("STEP")
        self.assertIn('timeout -k 5 20 "$@"', step)
        for command in ("mount", "perl", "umount", "lsblk", "sync", "mountpoint"):
            for line in step.splitlines():
                words = line.split()
                if command in words and words.index(command) == 0:
                    self.fail(f"{command} unbounded: {line}")
        self.assertNotIn("timeout 20", step, "every bound has its kill")

    def call(self, systemd_run="exit 0"):
        """The script's step 4 as the first boot runs it, with a stand-in systemd-run that logs its arguments."""
        sh = shutil.which("sh")
        (self.world.bin / "systemd-run").write_text(f'#!{sh}\necho "systemd-run $*" >> "{self.world.log}"\n{systemd_run}\n')
        (self.world.bin / "systemd-run").chmod(0o755)
        text = cli.FIRST_BOOT.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        done = subprocess.run(["sh", "-c", f'set -u\numask 077\nreport="{self.world.report}"\n' + block],
                              capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{self.world.bin}:/usr/bin:/bin", "LC_ALL": "C"})
        return done.returncode, self.world.log.read_text().splitlines()

    def test_the_call_runs_once_detached_and_its_errors_are_ignored(self):
        """Review 2, finding 2: started with systemd-run --no-block, bounded, the marker written before it starts."""
        text = cli.FIRST_BOOT.read_text()
        self.assertLess(text.index('> "$report/done"'), text.index(BEGIN), "after the report is complete")
        self.assertEqual(text.index(END) + len(END), len(text), "the script's last step")
        code, log = self.call()
        self.assertEqual(code, 0)
        (started,) = [line for line in log if line.startswith("systemd-run ")]
        self.assertEqual(started, f"systemd-run --no-block --collect --quiet --unit=doku-first-boot-stick "
                                  f"-p RuntimeMaxSec=300 -p PrivateMounts=yes "
                                  f"-p StandardOutput=append:{self.world.report}/stick "
                                  f"-p StandardError=append:{self.world.report}/stick /bin/sh "
                                  f"{self.world.report}/stick-step.sh /sys/block /run {self.world.report}")
        self.assertEqual((self.world.report / "stick-step.sh").read_text(), heredoc("STEP"))
        self.assertEqual((self.world.report / "stick-write.pl").read_text(), heredoc("PERL"))
        self.assertEqual(oct((self.world.report / "stick-step.sh").stat().st_mode & 0o777), "0o600")
        self.assertTrue((self.world.report / "stick").read_text().startswith(STAMP + "\n"), "the marker, first")
        code, log = self.call()
        self.assertEqual(len([line for line in log if line.startswith("systemd-run ")]), 1, "once")

    def test_a_step_that_cannot_be_started_is_logged(self):
        code, _ = self.call("exit 1")
        self.assertEqual(code, 0)
        self.assertIn("the step could not be started: nothing written", (self.world.report / "stick").read_text())


if __name__ == "__main__":
    unittest.main()
