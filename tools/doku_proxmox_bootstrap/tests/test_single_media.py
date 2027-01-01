"""What the single-media run (#1236, comments 5487, 5488, 5499 (c)) takes from the package: its controls' sticks (a
handoff confirmed then altered, a handoff under an envelope that expires before the boot), each refused by the boot
step itself; the console's change of target made again; the first-boot report made again from its six files, byte for
byte what stick-write.pl writes; the result lines the console shows."""
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, envelope, media, stick, validation  # noqa: E402
from test_envelope import base_plan  # noqa: E402
from test_first_boot_stick import heredoc  # noqa: E402
from test_generator import NOW, SETTINGS  # noqa: E402
from test_media import Stick  # noqa: E402
from test_tui_model import PROFILES, SATA, SECOND, SEEN, STICK, base_input, second_card  # noqa: E402

LATER = NOW + datetime.timedelta(minutes=5)


class Controls(Stick):
    """The stale-plan and expired-envelope sticks' handoffs, made offline, and what the boot step makes of them."""

    def reasons(self, said):
        return [s.split("boot-step reason: ", 1)[1] for s in said if " boot-step reason: " in s]

    def test_an_unaltered_offline_handoff_arms(self):
        bundle = self.bundle()
        made = validation.offline_handoff(self.handoff(), bundle, SEEN, NOW, STICK)
        self.assertEqual(sorted(p.name for p in made.iterdir()), sorted(media.model.FileHandoff.FILES))
        _, said = self.boot_once(at=LATER)
        self.assertTrue(any(s.startswith(f"{media.MARK} boot-step armed") for s in said), said)

    def test_the_stale_plan_is_refused_by_the_boot_step(self):
        bundle = self.bundle()
        validation.offline_handoff(self.handoff(), bundle, SEEN, NOW, STICK, alter="plan")
        _, said = self.boot_once(at=LATER)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        self.assertIn("plan: the saved plan was altered after it was made: its digest does not match its content",
                      self.reasons(said))
        self.assertEqual(len(self.reasons(said)), 1, "nothing else differs")
        self.assertFalse((bundle / media.CRYPT_FILE).exists(), "the crypt goes with the refusal")
        self.assertEqual(self.host.events[-1:], ["poweroff"], "the console afterwards, then the power-off: no restart")

    def test_the_expired_envelope_is_refused_by_the_boot_step(self):
        source = self.bundle()
        box = Path(tempfile.mkdtemp(prefix="doku-expiring-"))
        self.addCleanup(shutil.rmtree, box)
        expiring = validation.expiring_bundle(source, box, SETTINGS, base_plan(self.base), NOW - datetime.timedelta(
            minutes=50), NOW + datetime.timedelta(minutes=1))
        self.assertEqual(stick.check_bundle(expiring, json.loads(json.dumps(SETTINGS)), NOW)[0], "syn-pve-01")
        made = json.loads((expiring / "envelope.json").read_text())
        original = json.loads((source / "envelope.json").read_text())
        self.assertEqual({k: made[k] for k in ("candidate_disks", "management_macs", "decision", "base_plan")},
                         {k: original[k] for k in ("candidate_disks", "management_macs", "decision", "base_plan")})
        self.assertEqual((made["created"], made["expires"]), ("2026-12-31T11:10:00Z", "2026-12-31T12:01:00Z"))
        shutil.rmtree(source)
        shutil.copytree(expiring, source)
        validation.offline_handoff(self.handoff(), source, SEEN, NOW, STICK)
        _, said = self.boot_once(at=LATER)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        self.assertTrue([r for r in self.reasons(said) if r.startswith("envelope: the envelope expired")], said)

    def test_the_expiring_bundle_keeps_the_cards(self):
        base = base_input(second_card(SEEN))
        source = self.bundle(base=base)
        made = envelope.build(base, PROFILES, SETTINGS, base_plan=base_plan(base), decision="#1236 comment 5488",
                              created=NOW, expires=NOW + datetime.timedelta(hours=24),
                              candidates=[{"id": SATA, "approved": []}], cards=[SECOND])
        (source / "envelope.json").write_text(json.dumps(made))
        box = Path(tempfile.mkdtemp(prefix="doku-expiring-"))
        self.addCleanup(shutil.rmtree, box)
        again = validation.expiring_bundle(source, box, SETTINGS, base_plan(base), NOW, NOW + datetime.timedelta(hours=1))
        self.assertEqual(json.loads((again / "envelope.json").read_text())["management_macs"], made["management_macs"])
        self.assertEqual(len(made["management_macs"]), 2)

    def test_an_unknown_alteration_and_an_unconfirmable_handoff(self):
        bundle = self.bundle()
        with self.assertRaises(Refused):
            validation.offline_handoff(self.handoff(), bundle, SEEN, NOW, STICK, alter="answer")
        with self.assertRaises(Refused) as refused:  # the envelope expired: nothing can be confirmed
            validation.offline_handoff(self.handoff(), bundle, SEEN, NOW + datetime.timedelta(days=2), STICK)
        self.assertIn("not confirmed", str(refused.exception))
        self.assertFalse(self.handoff().exists())

    def test_the_console_change_of_target_made_again(self):
        changed = validation.changed_target(self.bundle(), SEEN, SATA, NOW, STICK)
        (target,) = [d for d in changed.derived["disks"] if d["role"] == "target"]
        self.assertEqual(target["udev"]["ID_SERIAL"], SATA)
        self.assertIn(f"-> {SATA} (inside the envelope).", changed.message)
        # the plan's change first: the screen keeps two lines of a message, and two long disk names fill them
        self.assertRegex(changed.message, r"^The plan was recomputed: digest [0-9a-f]{8} -> [0-9a-f]{8}\. Target ")
        with self.assertRaises(Refused):
            validation.changed_target(self.bundle(name="syn-pve-02"), SEEN, "no-such-disk", NOW, STICK)

    def test_the_stick_tree_carries_the_handoff(self):
        bundle = self.bundle()
        made = validation.offline_handoff(self.handoff(), bundle, SEEN, NOW, STICK)
        box = Path(tempfile.mkdtemp(prefix="doku-tree-"))
        self.addCleanup(shutil.rmtree, box)
        site = json.loads(json.dumps(SETTINGS))
        tree, names = stick.data_tree(box, site, [bundle], NOW, handoff=made)
        kept = tree / "session/handoff"
        self.assertEqual(sorted(p.name for p in kept.iterdir()), sorted(media.model.FileHandoff.FILES))
        self.assertEqual(oct(kept.stat().st_mode & 0o777), "0o700")
        for path in kept.iterdir():
            self.assertEqual(path.read_bytes(), (made / path.name).read_bytes())
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        (box / "other").mkdir()
        tree, _ = stick.data_tree(box / "other", site, [bundle], NOW)
        self.assertFalse((tree / "session").exists(), "no handoff unless asked")
        with self.assertRaises(Refused) as refused:
            stick.assemble(SETTINGS, box, box, None, box, "x", "docker", None, b"", handoff=made)
        self.assertIn("a handoff goes only onto a single-media stick", str(refused.exception))


FACTS = {"status": "hostname 0\nkeys 0\n", "done": "2027-01-01T12:00:00Z\n", "cluster": "standalone\n",
         "host-keys": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISYN root@syn\n", "hostname": "syn-pve-01\n",
         "pveversion": "pve-manager/9.1.1 (café \"quoted\" \\ \t tab \x01)\n"}


@unittest.skipUnless(shutil.which("perl"), "perl")
class Report(unittest.TestCase):
    """first_boot_report_bytes is stick-write.pl's output for the same files, byte for byte (the real perl, from
    first-boot.sh); report_facts_command reads them as its slurp does."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-report-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.report, self.mnt = self.dir / "report", self.dir / "mnt"
        self.report.mkdir()
        self.mnt.mkdir()
        (self.mnt / "stick.json").write_text('{"contract": "doku.provisioning-stick/1"}')
        (self.report / "stick-write.pl").write_text(heredoc("PERL"))

    def written(self):
        done = subprocess.run(["perl", "-", "write", str(self.mnt), str(self.report), "syn-pve-01", "20270101T120000Z"],
                              stdin=(self.report / "stick-write.pl").open(), capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        path = self.mnt / "results/syn-pve-01-20270101T120000Z.json"
        data = path.read_bytes()
        path.unlink()
        return data

    def facts(self):
        command = validation.report_facts_command().replace("/root/doku-install-report", str(self.report))
        done = subprocess.run(["bash", "-c", command], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return validation.report_facts_of(done.stdout)

    def test_the_same_bytes_as_the_perl(self):
        for name, text in FACTS.items():
            (self.report / name).write_text(text)
        self.assertEqual(self.facts(), FACTS)
        self.assertEqual(validation.first_boot_report_bytes(self.facts()), self.written())

    def test_missing_linked_and_oversized_facts_read_empty_as_the_perl_does(self):
        for name, text in FACTS.items():
            (self.report / name).write_text(text)
        (self.report / "cluster").unlink()
        (self.report / "outside").write_text("not a fact\n")
        (self.report / "hostname").unlink()
        (self.report / "hostname").symlink_to(self.report / "outside")
        (self.report / "status").write_text("x" * (validation.REPORT_LIMIT + 1))
        facts = self.facts()
        self.assertEqual((facts["cluster"], facts["hostname"], facts["status"]), ("", "", ""))
        self.assertEqual(validation.first_boot_report_bytes(facts), self.written())
        (self.report / "status").write_text("x" * validation.REPORT_LIMIT)
        self.assertEqual(validation.first_boot_report_bytes(self.facts()), self.written(), "the limit itself is read")

    def test_the_facts_must_all_be_read(self):
        with self.assertRaises(Refused):
            validation.report_facts_of(f"{validation.REPORT_FACTS_MARK} done -\n")
        with self.assertRaises(Refused):
            validation.report_facts_of("\n".join(f"{validation.REPORT_FACTS_MARK} {f} !!" for f in validation.REPORT_FACTS))


class Results(unittest.TestCase):
    def test_the_lines_read_results_prints(self):
        box = Path(tempfile.mkdtemp(prefix="doku-results-"))
        self.addCleanup(shutil.rmtree, box)
        (box / "results").mkdir()
        data = validation.first_boot_report_bytes(FACTS)
        (box / "results/syn-pve-01-20270101T120000Z.json").write_bytes(data)
        (box / "results/broken.json").write_text("{")
        said = []
        media.read_results(types.SimpleNamespace(data=box), said.append)
        shown = validation.results_shown("\n".join(said) + "\n")
        self.assertEqual(shown, {"syn-pve-01-20270101T120000Z.json": ("syn-pve-01", "2027-01-01T12:00:00Z",
                                                                       hashlib.sha256(data).hexdigest())})


class ReadInstalledZfs(unittest.TestCase):
    """The mirror's offline read (the single-media run's mirror group): two of the VM's target disks, never one twice,
    refused before any command; the pool imported read-only under an alternate root, then READ_INSTALLED's report."""
    SCRIPT = validation.READ_INSTALLED_ZFS
    DISK = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi{}"

    def run_script(self, *args):
        return subprocess.run([shutil.which("bash"), "-c", self.SCRIPT, "doku", *args], capture_output=True, text=True,
                              timeout=30,
                              env={"PATH": "/nonexistent"})

    def test_refused_before_any_command(self):
        for args in ((self.DISK.format(1), self.DISK.format(1)), (self.DISK.format(1), "/dev/sda"),
                     (self.DISK.format(0), self.DISK.format(2)), (self.DISK.format(1), self.DISK.format("2;x")),
                     (self.DISK.format(1),)):
            done = self.run_script(*args)
            self.assertEqual(done.returncode, 2 if len(args) == 2 else 1, (args, done.stderr))
            if len(args) == 2:
                self.assertTrue(done.stderr.startswith("refused"), (args, done.stderr))

    def test_read_only_import_then_the_report(self):
        self.assertEqual(subprocess.run(["bash", "-n", "-c", self.SCRIPT]).returncode, 0)
        self.assertIn("zpool import -N -o readonly=on -R /mnt/installed", self.SCRIPT)
        self.assertIn("zfs mount -o ro rpool/ROOT/pve-1", self.SCRIPT)
        self.assertNotIn("zpool import -f", self.SCRIPT)
        self.assertTrue(self.SCRIPT.endswith(validation.READ_INSTALLED[validation.READ_INSTALLED.index(
            "echo DOKU-INSTALLED-KEYS"):]), "the same report as the LVM read, parsed by installed_of")
        self.assertLess(self.SCRIPT.index("refused: a pool rpool is imported already"), self.SCRIPT.index("zpool import"))
        self.assertLess(self.SCRIPT.index("trap cleanup EXIT"), self.SCRIPT.index("zpool import"))


if __name__ == "__main__":
    unittest.main()
