"""doku_proxmox_bootstrap.validation offline (#1107 step 3): the validation machine's input from its observation, the
marked negative answers, each check's parser, the assumptions and the report. Synthetic data only.

  python3 -m unittest discover -s tools/doku_proxmox_bootstrap/tests
"""
import copy
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, answer, deployment_input, plan, validation  # noqa: E402
from test_generator import SETTINGS, hashed  # noqa: E402

SEEN = json.loads((HERE / "fixtures/hardware-observation.json").read_text())
NOW = datetime.datetime(2026, 12, 31, 1, 0, tzinfo=datetime.timezone.utc)
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBUf1ruXR9sLSYBA2pyzXqGjJKXUfwrqKX1HGJUdb7oP syn-controller"


def built(seen=None, **change):
    arguments = dict(name="syn-val-01", target_serial="SYN-DISK-0002", address="192.0.2.70/24", gateway="192.0.2.1",
                     dns="192.0.2.53", domain="example.test", ssh_public_keys=[KEY], release="9.3-1",
                     password_key="DOKU_VALIDATION_ROOT_PASSWORD", device_id=1, last_updated="2026-12-31T00:00:00Z")
    arguments.update(change)
    return validation.vm_input(copy.deepcopy(seen or SEEN), **arguments)


def validated():
    """The validation machine's checked input, its answer and its plan, as the stages make them."""
    document = deployment_input.check(built(), SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
    text = answer.render(document, SETTINGS["deployment_profiles"]["single-ext4"], hashed(document))
    return document, text, plan.build(document, text, b"first-boot", SETTINGS, now=NOW)


class Input(unittest.TestCase):
    def test_the_input_is_one_the_generator_takes(self):
        document, text, made = validated()
        roles = {d["udev"]["ID_SERIAL"]: d["role"] for d in document["disks"]}
        self.assertEqual(roles, {"SYN_SATA_1000_SYN-DISK-0002": "target", "SYN_NVMe_512_SYN-DISK-0001": "excluded",
                                 "SYN_Stick_SYN-STICK-0001": "excluded"})
        self.assertEqual(document["discrepancies"], [], "an input with any discrepancy is refused by the generator")
        self.assertEqual(document["secrets"]["root_password"]["key"], "DOKU_VALIDATION_ROOT_PASSWORD")
        self.assertEqual(document["target"]["asset_tag"], "VALIDATION-syn-val-01")
        parsed = tomllib.loads(text)
        self.assertEqual(parsed["network"]["filter"]["ID_NET_NAME_MAC"], "enx020000001001")
        self.assertIn("SYN-DISK-0002", json.dumps(parsed["disk-setup"]))
        self.assertNotIn("SYN-DISK-0001", json.dumps(parsed["disk-setup"]))
        self.assertRegex(made["digest"], "^[0-9a-f]{64}$")

    def test_the_timezone_is_one_the_assistant_takes(self):
        """A zone of the zone table, matching the stand-in country: the real assistant refused Etc/UTC at the iso
        stage (#1107, the first installation run on a real host)."""
        document, text, _ = validated()
        self.assertEqual((document["host"]["timezone"], document["host"]["country"]), ("Europe/Zurich", "ch"))
        self.assertEqual(tomllib.loads(text)["global"]["timezone"], "Europe/Zurich")
        fixture = json.loads((HERE / "fixtures" / "deployment-input.json").read_text())
        for zone in (document["host"]["timezone"], fixture["host"]["timezone"]):
            self.assertRegex(zone, r"^(Africa|America|Antarctica|Asia|Atlantic|Australia|Europe|Indian|Pacific)/[A-Z]",
                             "a zone-table zone, never Etc/* or a bare abbreviation")

    def test_refusals(self):
        with self.assertRaises(Refused) as caught:
            built(target_serial="SYN-DISK-0009")
        self.assertIn("0 observed disks carry the target serial", str(caught.exception))
        # The third negative run, offline (comment 4779): a second disk with the target's identity gives no plan,
        # neither through this input builder nor through an input written by hand.
        twin = copy.deepcopy(SEEN)
        twin["storage"].append({**copy.deepcopy(twin["storage"][1]), "name_kernel": "sdz"})
        with self.assertRaises(Refused) as caught:
            built(twin)
        self.assertIn("2 observed disks carry the target serial", str(caught.exception))
        document = built()
        target = next(d for d in document["disks"] if d["role"] == "target")
        document["disks"].append({**copy.deepcopy(target), "role": "excluded"})
        with self.assertRaises(Refused) as caught:
            deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
        self.assertIn("the filter would match both", str(caught.exception))
        twice = copy.deepcopy(SEEN)
        second = copy.deepcopy(twice["network"][0])
        second.update(name_kernel="enp3s0", mac_permanent="02:00:00:00:10:03", mac_current="02:00:00:00:10:03")
        twice["network"].append(second)
        with self.assertRaises(Refused) as caught:
            built(twice)
        self.assertIn("2 wired cards observed", str(caught.exception))
        unknown = copy.deepcopy(SEEN)
        unknown["network"][0]["mac_permanent"] = None
        with self.assertRaises(Refused) as caught:
            built(unknown)
        self.assertIn("permanent MAC is unknown", str(caught.exception))
        failed = copy.deepcopy(SEEN)
        failed["storage"][1]["signatures"], failed["storage"][1]["signatures_status"] = None, "failed"
        with self.assertRaises(Refused):
            built(failed)
        with self.assertRaises(Refused):
            deployment_input.check(built(target_serial="SYN_Stick_SYN-STICK-0001"), SETTINGS["deployment_profiles"],
                                   SETTINGS["iso"]["release"])


class Negative(unittest.TestCase):
    def setUp(self):
        self.document, self.text, self.plan = validated()

    def test_absent_disk_changes_the_disk_filter_only(self):
        made = validation.negative_answer(self.text, "absent-disk")
        self.assertTrue(made.startswith("# NEGATIVE VALIDATION ANSWER, case absent-disk"))
        before, after = tomllib.loads(self.text), tomllib.loads(made)
        self.assertIn(validation.ABSENT_SERIAL, json.dumps(after["disk-setup"]))
        self.assertNotIn("SYN-DISK-0002", json.dumps(after["disk-setup"]))
        after["disk-setup"] = before["disk-setup"]
        self.assertEqual(after, before, "nothing else changed")

    def test_other_card_changes_the_card_filter_only(self):
        made = validation.negative_answer(self.text, "other-card", own_macs=["02:00:00:00:10:01"])
        before, after = tomllib.loads(self.text), tomllib.loads(made)
        self.assertEqual(after["network"]["filter"]["ID_NET_NAME_MAC"], "enx02000000bad1")
        after["network"]["filter"] = before["network"]["filter"]
        self.assertEqual(after, before)

    def test_refusals(self):
        with self.assertRaises(Refused):
            validation.negative_answer(self.text, "duplicate")
        with self.assertRaises(Refused) as caught:
            validation.negative_answer(self.text, "other-card", own_macs=[validation.OTHER_MAC.upper()])
        self.assertIn("the machine's own", str(caught.exception))
        once = validation.negative_answer(self.text, "absent-disk")
        with self.assertRaises(Refused):
            validation.negative_answer(once, "other-card")
        with self.assertRaises(Refused) as caught:
            validation.negative_answer(self.text.replace("[disk-setup]", "[disk-elsewhere]"), "absent-disk")
        self.assertIn("0 filter lines", str(caught.exception))

    def test_a_negative_plan_is_never_authorizable(self):
        made = validation.negative_answer(self.text, "absent-disk")
        thrown = validation.negative_plan(self.plan, made, "absent-disk")
        self.assertEqual(thrown["digests"]["answer"], hashlib.sha256(made.encode()).hexdigest())
        self.assertNotRegex(thrown["digest"], "^[0-9a-f]{64}$", "the iso stage demands 64 hex digits")
        with self.assertRaises(Refused):
            plan.verify(thrown, self.plan, now=NOW)
        self.assertNotEqual(self.plan["digests"]["answer"], thrown["digests"]["answer"])
        self.assertEqual(self.plan["digest"], plan.plan_digest(self.plan), "the validated plan is untouched")
        with self.assertRaises(Refused):
            validation.negative_plan(self.plan, made, "anything")


class Checks(unittest.TestCase):
    def test_release(self):
        text = "proxmox-ve: 9.3.0 (running kernel: 6.17.2-1-pve)\npve-manager: 9.3.1\n"
        self.assertTrue(validation.release_check(text, "9.3-1")["ok"])
        self.assertFalse(validation.release_check(text.replace("9.3.0", "9.2.4"), "9.3-1")["ok"])
        self.assertFalse(validation.release_check("", "9.3-1")["ok"])
        self.assertFalse(validation.release_check(text, "nine")["ok"])

    def test_hostname_and_address(self):
        self.assertTrue(validation.hostname_check("syn-val-01.example.test\n", "syn-val-01.example.test")["ok"])
        self.assertFalse(validation.hostname_check("pve\n", "syn-val-01.example.test")["ok"])
        cards = [{"ifname": "vmbr0", "addr_info": [{"family": "inet", "local": "192.0.2.70", "prefixlen": 24},
                                                    {"family": "inet6", "local": "fe80::1", "prefixlen": 64}]}]
        self.assertTrue(validation.address_check(json.dumps(cards), "192.0.2.70/24")["ok"])
        self.assertFalse(validation.address_check(json.dumps(cards), "192.0.2.70/25")["ok"])
        self.assertFalse(validation.address_check("not json", "192.0.2.70/24")["ok"])

    def test_fingerprint_shape(self):
        printed = validation.fingerprint(KEY)
        self.assertRegex(printed, r"^SHA256:[A-Za-z0-9+/]{43}$")
        self.assertNotEqual(printed, validation.fingerprint(KEY.replace("AAAAIBUf", "AAAAIBUg")))

    def test_first_boot(self):
        listed = f"256 {validation.fingerprint(KEY)} root@syn-val-01 (ED25519)\n"
        full = "".join(f"{fact} 0\n" for fact in validation.FIRST_BOOT_FACTS)
        self.assertEqual(validation.FIRST_BOOT_FACTS[-1], "root-login", "first-boot.sh's facts, root login included")
        self.assertTrue(validation.first_boot_check(full, "done\n", listed, KEY)["ok"])
        self.assertFalse(validation.first_boot_check(full, "", listed, KEY)["ok"], "not finished")
        failing = validation.first_boot_check(full.replace("addresses 0", "addresses 1"), "done\n", listed, KEY)
        self.assertFalse(failing["ok"])
        self.assertIn("failed: addresses", failing["detail"])
        # Review 2, finding 8: a missing or empty status proves nothing.
        for status in ("", "hostname 0\n", full.replace("root-login 0\n", "")):
            with self.subTest(status=status):
                found = validation.first_boot_check(status, "done\n", listed, KEY)
                self.assertFalse(found["ok"])
                self.assertIn("missing:", found["detail"])
        other = "256 SHA256:" + "A" * 43 + " root@x (ED25519)\n"
        self.assertFalse(validation.first_boot_check(full, "done\n", other, KEY)["ok"], "another key")

    def test_standalone_and_root_login(self):
        self.assertTrue(validation.standalone_check("standalone\n", False)["ok"])
        self.assertFalse(validation.standalone_check("standalone\n", True)["ok"])
        self.assertFalse(validation.standalone_check("member\n", False)["ok"])
        for text, ok in (("permitrootlogin prohibit-password\npasswordauthentication yes\n", True),
                         ("permitrootlogin without-password\n", True),
                         ("permitrootlogin yes\npasswordauthentication no\nkbdinteractiveauthentication no\n", True),
                         ("permitrootlogin yes\npasswordauthentication no\nkbdinteractiveauthentication yes\n", False),
                         ("permitrootlogin yes\npasswordauthentication yes\n", False),
                         ("", False)):
            with self.subTest(text=text):
                self.assertEqual(validation.root_login_check(text)["ok"], ok)

    def test_scans_and_secrets(self):
        self.assertIn("-f /dev/stdin", validation.password_scan_command(), "the password never in an argument")
        self.assertIn("PRIV" + "ATE KEY", validation.private_key_scan_command())
        for command in (validation.password_scan_command(), validation.private_key_scan_command()):
            self.assertTrue(command.endswith(' 2>&1; echo "DOKU-SCAN-EXIT $?"'), "errors shown, the status printed")
            self.assertIn(" --exclude-dir=lxcfs ", command, "review 2, finding 4: lxcfs's /proc view left out")
        generated = ("/etc/ssh/ssh_host_ed25519_key\n/etc/pve/priv/authkey.key\n/etc/pve/nodes/syn-val-01/pve-ssl.key\n"
                     "/etc/pve/pve-www.key\nDOKU-SCAN-EXIT 0\n")
        clean = "DOKU-SCAN-EXIT 1\n"
        self.assertTrue(validation.secrets_check(generated, clean)["ok"], validation.secrets_check(generated, clean))
        foreign = validation.secrets_check("/root/deploy.pem\n" + generated, clean)
        self.assertFalse(foreign["ok"])
        self.assertIn("/root/deploy.pem", foreign["detail"])
        self.assertFalse(validation.secrets_check(generated, "/etc/shadow-copy\nDOKU-SCAN-EXIT 0\n")["ok"])
        # Review finding 10: a scan that did not finish, or failed, proves nothing.
        cases = {
            "the key scan cut off": ("/etc/ssh/ssh_host_ed25519_key\n", clean, "private key scan did not finish"),
            "the password scan cut off": (generated, "", "password scan did not finish"),
            "the key scan failed": ("grep: /etc: Permission denied\nDOKU-SCAN-EXIT 2\n", clean,
                                    "private key scan failed (exit 2): grep: /etc: Permission denied"),
            "the password scan failed": (generated, "grep: /dev/stdin: No such file\nDOKU-SCAN-EXIT 2\n",
                                         "password scan failed (exit 2)"),
            "an error with exit 1": (generated, "grep: /var/x: Input/output error\nDOKU-SCAN-EXIT 1\n",
                                     "password scan failed (exit 1): grep: /var/x"),
            "no host key found": ("DOKU-SCAN-EXIT 1\n", clean, "found no SSH host key"),
            "exit 2 without an error": (generated.replace("EXIT 0", "EXIT 2"), clean, "private key scan failed (exit 2)"),
            "a vanished file and another error": (
                "grep: /var/tmp/x: No such file or directory\ngrep: /var/y: Input/output error\n" + generated.replace("EXIT 0", "EXIT 2"),
                clean, "private key scan failed (exit 2): grep: /var/y"),
        }
        for name, (keys, passwords, why) in cases.items():
            with self.subTest(name):
                found = validation.secrets_check(keys, passwords)
                self.assertFalse(found["ok"])
                self.assertIn(why, found["detail"])
        self.assertEqual(validation.scan_output("a\nb\na\ngrep: x\nDOKU-SCAN-EXIT 1\n"), (["a", "b"], ["grep: x"], [], 1))
        # A file that vanished while the scan ran (grep exits 2): tolerated, and counted.
        vanished = "grep: /var/tmp/x: No such file or directory\n" + generated.replace("EXIT 0", "EXIT 2")
        found = validation.secrets_check(vanished, "grep: /var/log/y.1: No such file or directory\nDOKU-SCAN-EXIT 2\n")
        self.assertTrue(found["ok"], found)
        self.assertIn("2 file(s) vanished during the scans", found["detail"])
        _, text, _ = validated()
        self.assertTrue(validation.answer_secrets_check(text, "synthetic-password-0001")["ok"])
        self.assertFalse(validation.answer_secrets_check(text + "\n# synthetic-password-0001",
                                                         "synthetic-password-0001")["ok"])
        armour = "-----BEGIN OPENSSH " + "PRIV" + "ATE KEY-----"
        self.assertFalse(validation.answer_secrets_check(text + "\n" + armour, "x-unused")["ok"])

    def test_digests(self):
        a, b = "a" * 64, "b" * 64
        self.assertTrue(validation.unchanged_check(a, a, "disk C")["ok"])
        self.assertFalse(validation.unchanged_check(a, b, "disk C")["ok"])
        self.assertFalse(validation.unchanged_check(None, None, "disk C")["ok"], "nothing read is no proof")
        self.assertTrue(validation.changed_check(a, b, "disk B")["ok"])
        self.assertFalse(validation.changed_check(a, a, "disk B")["ok"])
        self.assertFalse(validation.changed_check("", b, "disk B")["ok"])
        self.assertEqual(validation.sha256_output(f"{a}  -\n"), a)
        self.assertIsNone(validation.sha256_output("sha256sum: /dev/x: Permission denied\n"))


    def test_host_key(self):
        other = KEY.replace("AAAAIBUf", "AAAAIBUg")
        self.assertTrue(validation.host_key_check(KEY, ["ssh-rsa AAAAB3x root@x", KEY + " root@syn-val-01"])["ok"])
        self.assertTrue(validation.host_key_check(" ".join(KEY.split()[:2]), [KEY])["ok"], "comments aside")
        for network, disk, why in ((KEY, [other], "network SHA256"), (KEY, [], "no Ed25519 host key read from the disk"),
                                   ("", [KEY], "no Ed25519 host key on the network"), (KEY, [KEY, other], "network"),
                                   ("ssh-rsa AAAAB3x", [KEY], "no Ed25519 host key on the network")):
            with self.subTest(why):
                found = validation.host_key_check(network, disk)
                self.assertFalse(found["ok"])
                self.assertIn(why, found["detail"])

    def test_login_screen_and_once(self):
        issue = f"SSH host keys of syn-val-01.example.test (first boot, 2026-12-31T10:00Z):\n256 {validation.fingerprint(KEY)} root@syn (ED25519)\n"
        self.assertTrue(validation.login_screen_check(issue, KEY)["ok"])
        self.assertFalse(validation.login_screen_check(issue, KEY.replace("AAAAIBUf", "AAAAIBUg"))["ok"])
        self.assertFalse(validation.login_screen_check("", KEY)["ok"])
        self.assertFalse(validation.login_screen_check(issue, "")["ok"])
        self.assertTrue(validation.once_check("2026-12-31T10:00:00Z\n", "2026-12-31T10:00:00Z")["ok"])
        self.assertFalse(validation.once_check("2026-12-31T10:00:00Z\n", "2026-12-31T10:09:00Z\n")["ok"], "ran again")
        self.assertFalse(validation.once_check("", "")["ok"], "never ran")

    def test_boots_clean_and_bound(self):
        self.assertTrue(validation.boots_clean_check("lab-disp-02\n", "lab-disp-02", "running\n")["ok"])
        # Review 2, finding 8: the state is judged; a failed unit (`degraded`) does not pass.
        found = validation.boots_clean_check("lab-disp-02\n", "lab-disp-02", "degraded\n")
        self.assertFalse(found["ok"])
        self.assertIn("system degraded", found["detail"])
        self.assertFalse(validation.boots_clean_check("", "lab-disp-02", "running")["ok"])
        self.assertFalse(validation.boots_clean_check("lab-disp-02", "lab-disp-02", "")["ok"])
        zeros = hashlib.sha256(bytes(1024 ** 2)).hexdigest()
        self.assertTrue(validation.blank_check(zeros, 1024 ** 2)["ok"])
        found = validation.blank_check("a" * 64, 1024 ** 2)
        self.assertFalse(found["ok"])
        self.assertIn("not blank", found["detail"])
        self.assertFalse(validation.blank_check(zeros, 2 * 1024 ** 2)["ok"], "the size is part of it")
        self.assertTrue(validation.bound_check(600, 900)["ok"])
        self.assertFalse(validation.bound_check(900, 900)["ok"])
        self.assertFalse(validation.bound_check(None, 900)["ok"])

    def test_installed_of(self):
        text = ("Reading package lists...\nDOKU-INSTALLED-KEYS\n" + KEY + " root@syn\nssh-rsa AAAAB3x root@syn\n"
                "DOKU-INSTALLED-REPORT status\nhostname 0\npveversion 0\nDOKU-INSTALLED-REPORT done\n2026-12-31T10:00:00Z\n"
                "DOKU-INSTALLED-REPORT cluster\nstandalone\nDOKU-INSTALLED-REPORT host-keys\n"
                "DOKU-INSTALLED-REPORT hostname\nsyn-val-01.example.test\nDOKU-INSTALLED-END\n")
        found = validation.installed_of(text)
        self.assertEqual(found["keys"], [KEY + " root@syn", "ssh-rsa AAAAB3x root@syn"])
        self.assertEqual(found["report"]["status"], "hostname 0\npveversion 0\n")
        self.assertEqual(found["report"]["cluster"], "standalone\n")
        self.assertEqual(found["report"]["host-keys"], "")
        self.assertEqual(set(found["report"]), {"status", "done", "cluster", "host-keys", "hostname"})
        self.assertIsNone(validation.installed_of(text.replace("DOKU-INSTALLED-END\n", "")), "cut off")
        self.assertIsNone(validation.installed_of(""))


class GuestScripts(unittest.TestCase):
    """The scripts the run gives the validation machine's Debian system, against stand-in tools."""

    # `readlink -f` for the scripts, independent of the machine's /dev (a unit with PrivateDevices=yes has no /dev/disk,
    # where the real one exits 1): the target's by-id name is /dev/sdb, its partitions /dev/sdb<n>; any other path is
    # its own.
    READLINK = r"""[ "$1" = -f ] || exit 9
target=/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1
case "$2" in
  "$target") echo /dev/sdb ;;
  "$target"[0-9]*) echo "/dev/sdb${2#"$target"}" ;;
  *) echo "$2" ;;
esac
"""

    def run_script(self, script, *args, tools=None):
        with tempfile.TemporaryDirectory() as bin_dir:
            for name, text in ({"readlink": self.READLINK, **tools} if tools else {}).items():
                Path(bin_dir, name).write_text("#!/bin/sh\n" + text)
                os.chmod(Path(bin_dir, name), 0o755)
            for name in ("tr",) if tools else ():
                os.symlink(shutil.which(name), Path(bin_dir, name))
            return subprocess.run([shutil.which("bash"), "-c", script, "doku", *args], capture_output=True, text=True,
                                  timeout=30, env={"PATH": bin_dir if tools else "/nonexistent"})

    def test_they_refuse_any_other_disk(self):
        for script, args in ((validation.EXCLUDED_DISK, ("1",)), (validation.READ_INSTALLED, ())):
            for disk in ("/dev/sda", "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0",
                         "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1/../../sda", "/dev/disk/by-id/usb-x"):
                with self.subTest(disk=disk):
                    done = self.run_script(script, disk, *args)
                    self.assertEqual((done.returncode, done.stderr.strip()), (2, f"refused: {disk}"))

    def test_read_installed_reads_only_the_targets_group(self):
        disk = "/dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1"
        base = {"lvs": "exit 0\n", "udevadm": "exit 0\n", "lvchange": "echo lvchange >&2; exit 1\n", "vgchange": "exit 0\n",
                "mkdir": "exit 0\n", "umount": "exit 0\n"}
        for listed, why in (("", "refused: no volume group pve"),
                            (f"  {disk}3\\n  /dev/sdz1\\n", f"refused: pve has /dev/sdz1, not on {disk}")):
            with self.subTest(why):
                done = self.run_script(validation.READ_INSTALLED, disk, tools={**base, "pvs": f"printf '{listed}'\n"})
                self.assertEqual((done.returncode, done.stderr.strip()), (2, why))
        # The target's own group: its root volume is activated next (the stand-in refuses, so the script stops there).
        done = self.run_script(validation.READ_INSTALLED, disk, tools={**base, "pvs": f"printf '  {disk}3\\n'\n"})
        self.assertEqual((done.returncode, done.stderr.strip()), (1, "lvchange"))

    def test_nothing_written_to_the_target(self):
        self.assertIn("mount -o ro,noload /dev/pve/root /mnt/installed", validation.READ_INSTALLED)
        self.assertIn("-S vg_name=pve", validation.READ_INSTALLED)
        self.assertIn('mkfs.ext4 -q -F -L DOKUKEEP "$disk"', validation.EXCLUDED_DISK)


class OnsiteGroupScripts(unittest.TestCase):
    """The onsite group's guest scripts (#1236, after review 5565): the existing installation made only on a blank disk
    of the allowed slots; the stick's used/ read only from one removable USB disk's PROVDATA, read-only."""

    def run_script(self, script, *args, tools):
        with tempfile.TemporaryDirectory() as bin_dir, tempfile.TemporaryDirectory() as state:
            for name, text in {"readlink": GuestScripts.READLINK, **tools}.items():
                Path(bin_dir, name).write_text("#!/bin/sh\n" + text.replace("STATE", state))
                os.chmod(Path(bin_dir, name), 0o755)
            for name in ("tr", "grep", "wc", "awk", "cat"):
                os.symlink(shutil.which(name), Path(bin_dir, name))
            done = subprocess.run([shutil.which("bash"), "-c", script, "doku", *args], capture_output=True, text=True,
                                  timeout=30, env={"PATH": bin_dir})
            calls = Path(state, "calls").read_text().splitlines() if Path(state, "calls").exists() else []
            return done, calls

    def test_old_install_on_a_blank_disk_only(self):
        # disk_of's `[ -b ]` needs a real block device (none where the merge gate runs): the refusals of any other slot
        # run, the order is read from the script: the disk unused and blank before pvcreate, the signature read back.
        for slot in ("scsi0", "sda", "nvme3", "scsi1;x"):
            done, calls = self.run_script(validation.OLD_INSTALL, slot, tools={"pvcreate": 'echo x >> STATE/calls\n'})
            self.assertEqual((done.returncode, done.stderr.strip(), calls), (2, f"refused: slot '{slot}'", []))
        script = validation.OLD_INSTALL
        order = ['disk="$(disk_of "$1")"', 'unused "$disk"', 'blank "$disk" || { echo "refused: $disk ($1) is not blank"',
                 'pvcreate -q -y "$disk"', 'echo "signature $(blkid -p -o value -s TYPE "$disk")"',
                 'echo "old installation ready"']
        self.assertEqual([script.index(x) for x in order], sorted(script.index(x) for x in order))

    def test_read_used_needs_one_stick_and_mounts_it_read_only(self):
        mount = 'echo "mount $*" >> STATE/calls\n'
        for disks, why in (("sda sata 0\n", "refused: not one removable USB disk ()"),
                           ("sdf usb 1\nsdg usb 1\n", "refused: not one removable USB disk (/dev/sdf\n/dev/sdg)")):
            lsblk = f"case \"$*\" in -dnr*) printf '{disks}' ;; esac\n"
            done, calls = self.run_script(validation.READ_USED, tools={"lsblk": lsblk, "mount": mount})
            self.assertEqual((done.returncode, done.stderr.strip(), calls), (2, why, []))
        lsblk = "case \"$*\" in -dnr*) echo 'sdf usb 1' ;; *) echo '/dev/sdf3 PROVLIVE' ;; esac\n"
        done, calls = self.run_script(validation.READ_USED, tools={"lsblk": lsblk, "mount": mount})
        self.assertEqual((done.returncode, done.stderr.strip(), calls), (2, "refused: no one PROVDATA on /dev/sdf", []))
        self.assertIn('mount -o ro,noload,nosuid,nodev,noexec "$data" /mnt/doku-stick', validation.READ_USED)

    def test_used_of(self):
        import base64
        plan_text = base64.b64encode(json.dumps({"digest": "a" * 64}).encode()).decode()
        out = f"DOKU-USED 20270101T000000Z-aaaaaaaaaaaa\nDOKU-USED-FILE plan.json {plan_text}\nused read\n"
        self.assertEqual(validation.used_of(out), {"20270101T000000Z-aaaaaaaaaaaa": {"plan": {"digest": "a" * 64}}})
        self.assertEqual(validation.used_of("used read\n"), {})
        with self.assertRaises(Refused):
            validation.used_of("DOKU-USED x\nDOKU-USED-FILE input.json not-base64!\n")


class Report(unittest.TestCase):
    def test_assumption_states(self):
        every = {c for item in validation.ASSUMPTIONS for c in item["checks"]}
        states = {i["id"]: i["state"] for i in validation.assumptions({c: {"ok": True} for c in every})}
        # Review 2, finding 1: the negatives are confirmed only by a person reading their screens.
        confirm = "to be confirmed on the screenshots"
        self.assertEqual(states, {1: confirm, 2: confirm, 3: "not provable on a VM", 4: "proven", 5: "partly proven",
                                  6: "not provable on a VM", 7: "proven", 8: "proven", 9: "partly proven", 10: "proven"})
        for case in validation.NEGATIVE_CASES:
            self.assertIn(f"negative.{case}.screen", every)
            self.assertIn(f"negative.{case}.os_unchanged", every)
        missing = {c: {"ok": c != "negative.absent-disk.screen"} for c in every}
        self.assertEqual(validation.assumptions(missing)[0]["state"], "failed", "a screen not taken fails")
        states = {i["id"]: i["state"] for i in validation.assumptions({"install.powered_off": {"ok": False}})}
        self.assertEqual((states[4], states[1]), ("failed", "not run"))
        self.assertEqual(len(validation.ASSUMPTIONS), 10)

    def test_the_single_stick_mapping(self):
        """In the single-stick run the stick is a disk the installer sees: assumption 3 has checks there (#1236)."""
        every = {c for item in validation.ASSUMPTIONS for c in item["checks"]} | set(validation.SINGLE_STICK[3]["checks"])
        passed = {c: {"ok": True} for c in every}
        single = {i["id"]: i for i in validation.assumptions(passed, single_stick=True)}
        self.assertEqual((single[3]["state"], single[3]["checks"]),
                         ("partly proven", ["install.target_written", "stick.default.live_reached"]))
        self.assertIn("QEMU USB disk", single[3]["note"])
        self.assertEqual({k: v["state"] for k, v in single.items() if k != 3},
                         {i["id"]: i["state"] for i in validation.assumptions(passed) if i["id"] != 3})
        self.assertEqual(validation.assumptions(passed)[2]["state"], "not provable on a VM", "the two-stick run")
        for check in validation.SINGLE_STICK[3]["checks"]:
            states = {i["id"]: i["state"] for i in validation.assumptions({**passed, check: {"ok": False}}, single_stick=True)}
            self.assertEqual(states[3], "failed", check)
        self.assertEqual(validation.assumptions({}, single_stick=True)[2]["state"], "not run")

    def test_the_report_uses_the_recorded_mapping(self):
        checks = {"install.target_written": {"ok": True, "detail": "x"}, "stick.default.live_reached": {"ok": True, "detail": "y"}}
        result = {"machine": "syn-val-01", "status": "ok", "checks": checks,
                  "assumptions": validation.assumptions(checks, single_stick=True)}
        self.assertIn("| 3 | the installation stick is never a candidate disk | partly proven | the stick is a QEMU USB",
                      validation.report(result))
        del result["assumptions"]
        self.assertIn("| 3 | the installation stick is never a candidate disk | not provable on a VM | in the two-stick",
                      validation.report(result))

    def test_report(self):
        result = {"machine": "syn-val-01", "status": "ok", "plan_digest": "c" * 64, "release": "9.3-1",
                  "checks": {"installed.release": {"ok": True, "detail": "proxmox-ve 9.3.0"}}}
        text = validation.report(result)
        self.assertTrue(text.startswith("**Installation validation on syn-val-01: passed** (plan cccccccccccccccc…"))
        self.assertEqual(text.count("\n| "), 11, "the header and the ten assumptions")
        self.assertNotIn("Screens to read", text)
        result["evidence"] = {"absent-disk": "negative-absent-disk-screen.png", "other-card": "not taken: x"}
        self.assertIn("Screens to read (assumptions 1 and 2: each must show the installer's own error for its case): "
                      "absent-disk: `negative-absent-disk-screen.png`; other-card: `not taken: x`", validation.report(result))
        result["checks"]["installed.address"] = {"ok": False, "detail": "none"}
        result["error"] = "the installation did not power off"
        text = validation.report(result)
        self.assertIn("FAILED", text.splitlines()[0])
        self.assertIn("- `installed.address`: FAILED: none", text)
        self.assertTrue(text.rstrip().endswith("Stopped: the installation did not power off"))


if __name__ == "__main__":
    unittest.main()
