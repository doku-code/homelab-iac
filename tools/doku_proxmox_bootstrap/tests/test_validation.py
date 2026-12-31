"""doku_proxmox_bootstrap.validation offline (#1107 step 3): the validation machine's input from its observation, the
marked negative answers, each check's parser, the assumptions and the report. Synthetic data only.

  python3 -m unittest discover -s tools/doku_proxmox_bootstrap/tests
"""
import copy
import datetime
import hashlib
import json
import sys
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
    document = deployment_input.check(built(), SETTINGS["profiles"], SETTINGS["iso"]["release"])
    text = answer.render(document, SETTINGS["profiles"]["single-ext4"], hashed(document))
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

    def test_refusals(self):
        with self.assertRaises(Refused) as caught:
            built(target_serial="SYN-DISK-0009")
        self.assertIn("0 observed disks carry the target serial", str(caught.exception))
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
            deployment_input.check(built(target_serial="SYN_Stick_SYN-STICK-0001"), SETTINGS["profiles"],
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
        self.assertTrue(validation.first_boot_check("hostkeys 0\nnetwork 0\n", "done\n", listed, KEY)["ok"])
        self.assertFalse(validation.first_boot_check("hostkeys 0\n", "", listed, KEY)["ok"], "not finished")
        failing = validation.first_boot_check("hostkeys 0\nnetwork 1\n", "done\n", listed, KEY)
        self.assertFalse(failing["ok"])
        self.assertIn("network", failing["detail"])
        other = "256 SHA256:" + "A" * 43 + " root@x (ED25519)\n"
        self.assertFalse(validation.first_boot_check("", "done\n", other, KEY)["ok"], "another key")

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
        generated = "/etc/ssh/ssh_host_ed25519_key\n/etc/pve/priv/authkey.key\n/etc/pve/nodes/syn-val-01/pve-ssl.key\n"
        self.assertTrue(validation.secrets_check(generated, "")["ok"])
        foreign = validation.secrets_check(generated + "/root/deploy.pem\n", "")
        self.assertFalse(foreign["ok"])
        self.assertIn("/root/deploy.pem", foreign["detail"])
        self.assertFalse(validation.secrets_check(generated, "/etc/shadow-copy\n")["ok"])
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


class Report(unittest.TestCase):
    def test_assumption_states(self):
        every = {c for item in validation.ASSUMPTIONS for c in item["checks"]}
        states = {i["id"]: i["state"] for i in validation.assumptions({c: {"ok": True} for c in every})}
        self.assertEqual(states, {1: "proven", 2: "proven", 3: "not provable on a VM", 4: "proven", 5: "partly proven",
                                  6: "not provable on a VM", 7: "proven", 8: "proven", 9: "partly proven", 10: "proven"})
        states = {i["id"]: i["state"] for i in validation.assumptions({"install.powered_off": {"ok": False}})}
        self.assertEqual((states[4], states[1]), ("failed", "not run"))
        self.assertEqual(len(validation.ASSUMPTIONS), 10)

    def test_report(self):
        result = {"machine": "syn-val-01", "status": "ok", "plan_digest": "c" * 64, "release": "9.3-1",
                  "checks": {"installed.release": {"ok": True, "detail": "proxmox-ve 9.3.0"}}}
        text = validation.report(result)
        self.assertTrue(text.startswith("**Installation validation on syn-val-01: passed** (plan cccccccccccccccc…"))
        self.assertEqual(text.count("\n| "), 11, "the header and the ten assumptions")
        result["checks"]["installed.address"] = {"ok": False, "detail": "none"}
        result["error"] = "the installation did not power off"
        text = validation.report(result)
        self.assertIn("FAILED", text.splitlines()[0])
        self.assertIn("- `installed.address`: FAILED: none", text)
        self.assertTrue(text.rstrip().endswith("Stopped: the installation did not power off"))


if __name__ == "__main__":
    unittest.main()
