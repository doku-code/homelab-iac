"""A machine without a usable system serial or UUID (#1294, the operator's rule of 2027-01-01): identified by its wired
cards and its component serials, through observation, input, plan, envelope and result; each refusal at the stage that
refuses it; a machine with a serial unchanged.

The synthetic machine is shaped like the first one that needed it: placeholders in the firmware's serial and UUID, two
wired cards on the PCI bus, a wireless one, a USB card, one memory module with a serial and one with a placeholder, two
fixed disks and a USB stick. Its card addresses are from the documentation range (RFC 7042: 00-00-5E-00-53-00 to -FF),
globally administered, as the rule needs, and reserved: no real card has one.
"""
import copy
import datetime
import hashlib
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import (Refused, answer, cli, contracts, deployment_input, envelope, identity,  # noqa: E402
                                    installation_result, media, observation, plan)
from doku_proxmox_bootstrap.tui import model  # noqa: E402
from test_contracts import INSTALLED, VERIFIED, fixture_input, fixture_plan  # noqa: E402
from test_generator import NOW, SETTINGS, checked, rendered  # noqa: E402

FIXTURES = HERE / "fixtures"
SEEN = json.loads((FIXTURES / "hardware-observation.json").read_text())
CARD_A, CARD_B, CARD_USB = "00:00:5e:00:53:01", "00:00:5e:00:53:02", "00:00:5e:00:53:03"
COMPONENTS = {"wired_macs": [CARD_A, CARD_B], "memory_serials": ["SYN-DIMM-0101"],
              "disk_serials": ["SYN-DISK-0001", "SYN-DISK-0002"]}


def card(name, mac, slot, wireless=False):
    return {"name_kernel": name, "mac_permanent": mac, "mac_current": mac, "driver": "driver", "pci_slot": slot,
            "wireless": wireless, "link": {"carrier": True, "state": "up", "speed_mbps": 1000}, "pci_link": None,
            "udev": {"ID_NET_NAME_MAC": "enx" + mac.replace(":", "")} if mac else {}}


def serialless(change=None):
    """The observation of the synthetic machine without a usable system serial or UUID."""
    seen = copy.deepcopy(SEEN)
    seen["identity"]["system"].update(serial="Default string", uuid=None)
    seen["identity"]["baseboard"]["serial"] = "Default string"
    seen["network"] = [card("enp1s0", CARD_A, "0000:01:00.0"), card("enp2s0", CARD_B, "0000:02:00.0"),
                       card("wlp3s0", "00:00:5e:00:53:04", None, wireless=True), card("enx0", CARD_USB, None)]
    module = dict(seen["memory"]["modules"][0], serial="SYN-DIMM-0101")
    seen["memory"]["modules"] = [module, dict(module, locator="DIMM 1", serial="Unknown")]
    if change:
        change(seen)
    return seen


def serialless_input(seen=None):
    """The deployment input of the synthetic machine, made from its observation as the input stage does (identity,
    cards, disks), its management card the first wired one; checked."""
    seen = seen or serialless()
    document = json.loads((FIXTURES / "deployment-input.json").read_text())
    document["source"]["observation"] = observation.source(seen)
    document["target"]["identity"] = observation.identity(seen)
    document["network"]["interfaces"] = observation.interfaces(seen, CARD_A)
    (target,) = [d for d in seen["storage"] if d["udev"].get("ID_SERIAL") == "SYN_NVMe_512_SYN-DISK-0001"]
    document["disks"] = observation.disks(seen, ["SYN_NVMe_512_SYN-DISK-0001"], [g["fingerprint"] for g in target["signatures"]])
    return checked(document)


def installed(**change):
    """What the installed synthetic machine shows over SSH: its two cards, placeholders in the firmware, its module."""
    observed = copy.deepcopy(INSTALLED["observed"])
    observed.update(
        addresses=json.dumps([{"ifname": "lo", "addr_info": []}, {"ifname": "enp2s0", "address": CARD_B.upper()},
                              {"ifname": "vmbr0", "address": CARD_A,
                               "addr_info": [{"family": "inet", "local": "192.0.2.10", "prefixlen": 24}]}]),
        system_uuid="03000200-0400-0500-0006-000700080009\n", system_serial="Default string\n",
        memory="Memory Device\n\tSerial Number: SYN-DIMM-0101\nMemory Device\n\tSerial Number: Unknown\n",
        disks_udev="ID_SERIAL=SYN_NVMe_512_SYN-DISK-0001\nID_SERIAL_SHORT=SYN-DISK-0001\nDOKU_REMOVABLE=0\n\n"
                   "ID_SERIAL=SYN_SATA_1000_SYN-DISK-0002\nID_SERIAL_SHORT=SYN-DISK-0002\nDOKU_REMOVABLE=0\n\n"
                   "ID_BUS=usb\nID_SERIAL=SYN_Stick_SYN-STICK-0001\nDOKU_REMOVABLE=1\n\n")
    observed.update(change)
    return observed


def result_of(document, observed):
    made = plan.build(document, rendered(document), cli.FIRST_BOOT.read_bytes(), SETTINGS, NOW)
    checks = installation_result.verification(document, observed, INSTALLED["pinned_host_key"])
    return made, installation_result.build(made, document, observed, checks, verified=VERIFIED)


class TheRule(unittest.TestCase):
    def test_a_usable_serial_or_uuid_is_the_identity_and_nothing_else_is_read(self):
        self.assertEqual(identity.of(SEEN), {"system_serial": "SYN-SYS-0001",
                                             "system_uuid": "00000000-0000-4000-8000-0000000000ab"})
        # Rule 1 also when the components would agree, and when only one of the two is usable.
        seen = serialless(lambda s: s["identity"]["system"].update(uuid="00000000-0000-4000-8000-0000000000cd"))
        self.assertEqual(identity.of(seen), {"system_uuid": "00000000-0000-4000-8000-0000000000cd"})

    def test_without_either_the_wired_cards_and_component_serials(self):
        """Wireless, USB and locally administered addresses left out; the placeholder module left out; the USB stick is
        not a fixed disk."""
        self.assertEqual(identity.of(serialless()), COMPONENTS)
        local = serialless(lambda s: s["network"].append(card("enp4s0", "02:00:00:00:10:09", "0000:04:00.0")))
        self.assertEqual(identity.of(local), COMPONENTS, "a locally administered address is chosen by software")

    def test_each_refusal(self):
        cases = {
            "permanent address could not be read": lambda s: s["network"].append(card("enp5s0", None, "0000:05:00.0")),
            "at least one card address and one component serial": lambda s: [c.update(mac_permanent="02" + c["mac_permanent"][2:])
                                                                              for c in s["network"]],
            "two memory modules report the same value": lambda s: s["memory"]["modules"][1].update(serial="SYN-DIMM-0101"),
        }
        for words, change in cases.items():
            with self.subTest(words), self.assertRaisesRegex(Refused, words):
                identity.of(serialless(change))
        alone = serialless(lambda s: (s["memory"].update(modules=[]), [d["udev"].pop("ID_SERIAL_SHORT", None) or
                                                                         d["udev"].pop("ID_SERIAL", None) for d in s["storage"]],
                                      [d["udev"].pop("ID_SERIAL", None) for d in s["storage"]]))
        with self.assertRaisesRegex(Refused, "a card address alone is never enough|at least one card address and one component"):
            identity.of(alone)

    def test_a_document_carries_one_form(self):
        for value, words in (({}, "never an empty one"), ({"system_serial": "SYN-SYS-0001", **COMPONENTS}, "never a mix"),
                             ({"wired_macs": [CARD_A]}, "each"), (dict(COMPONENTS, wired_macs=[CARD_B, CARD_A]), "sorted"),
                             (dict(COMPONENTS, wired_macs=[]), "a card address is needed"),
                             (dict(COMPONENTS, memory_serials=[], disk_serials=[]), "a component serial is needed"),
                             (dict(COMPONENTS, wired_macs=["02:00:00:00:10:01"]), "globally administered")):
            with self.subTest(words):
                self.assertTrue(any(words in p for p in identity.problems(value)), identity.problems(value))
        self.assertEqual(identity.problems(COMPONENTS), [])
        self.assertEqual(identity.problems({"system_uuid": "00000000-0000-4000-8000-0000000000ab"}), [])

    def test_how_the_machine_was_identified_in_words(self):
        self.assertEqual(identity.describe(COMPONENTS), "2 wired cards, 1 memory module serial, 2 disk serials "
                                                        "(no usable system serial or UUID)")
        self.assertEqual(identity.describe({"system_serial": "x", "system_uuid": "y"}), "its system serial and system UUID")
        summary = cli.summary(serialless())
        self.assertIn("identified by 2 wired cards, 1 memory module serial, 2 disk serials", summary)
        short = identity.shown(COMPONENTS, lambda v, n: "…" + v[-n:])
        self.assertNotIn("SYN-DIMM-0101", short)
        self.assertNotIn(CARD_A, short)


class TheContracts(unittest.TestCase):
    def test_the_synthetic_machine_through_input_plan_envelope_and_result(self):
        document = serialless_input()
        self.assertEqual(document["target"]["identity"], COMPONENTS)
        made, result = result_of(document, installed())
        self.assertEqual(made["bound"]["system_identity"], COMPONENTS)
        self.assertIn("identified by 2 wired cards", plan.text(document, made, SETTINGS,
                                                              SETTINGS["deployment_profiles"][document["profile"]]))
        read = installation_result.read(json.loads(json.dumps(result)))
        self.assertEqual(read["status"], "passed", [c for c in read["checks"] if not c["ok"]])
        self.assertEqual(read["device"]["system_identity"], COMPONENTS)
        check = next(c for c in read["checks"] if c["name"] == "installed.identity")
        self.assertEqual(check["detail"], "management card found; identified by its cards and component serials: 2 of 2 "
                                          "wired cards found, a memory module serial matches")
        self.assertEqual(envelope.device(document)["system_identity"], COMPONENTS)

    def test_the_consumers_refuse_a_mix(self):
        mixed = dict(COMPONENTS, system_serial="SYN-SYS-0001")
        document = serialless_input()
        document["target"]["identity"] = mixed
        with self.assertRaisesRegex(Refused, "never a mix"):
            deployment_input.check(document, SETTINGS["deployment_profiles"], SETTINGS["iso"]["release"])
        made, result = result_of(serialless_input(), installed())
        made_envelope = json.loads((FIXTURES / "authorization-envelope.json").read_text())
        for contract, value, where in (("doku.deployment-plan/1", made, "bound"), ("doku.installation-result/1", result, "device"),
                                       ("doku.authorization-envelope/1", made_envelope, "device")):
            with self.subTest(contract):
                value = copy.deepcopy(value)
                value[where]["system_identity"] = mixed
                self.assertTrue(any("never a mix" in e for e in contracts.errors(value, contract)))
        with self.assertRaisesRegex(Refused, "never a mix"):
            result = copy.deepcopy(result)
            result["device"]["system_identity"] = mixed
            installation_result.read(result)

    def test_after_the_installation_the_same_form_is_verified(self):
        document = serialless_input()
        for change, words in ((dict(addresses=installed()["addresses"].replace(CARD_B.upper(), "00:00:5E:00:53:09")),
                               "1 of 2 wired cards found"),
                              (dict(memory="Memory Device\n\tSerial Number: SYN-DIMM-0999\n"),
                               "a memory module serial does NOT match"),
                              (dict(memory=""), "a memory module serial does NOT match")):
            with self.subTest(words):
                _, result = result_of(document, installed(**change))
                failed = [c for c in result["checks"] if not c["ok"]]
                self.assertEqual([c["name"] for c in failed], ["installed.identity"])
                self.assertIn(words, failed[0]["detail"])
                self.assertNotRegex(failed[0]["detail"], r"(?i)([0-9a-f]{2}:){5}[0-9a-f]{2}|SYN-DIMM", "no value in the detail")
                self.assertEqual(result["status"], "failed")
        # A plan that names no memory module: a fixed disk's serial instead.
        no_module = serialless_input(serialless(lambda s: s["memory"].update(modules=[])))
        self.assertEqual(no_module["target"]["identity"]["memory_serials"], [])
        _, result = result_of(no_module, installed(memory=""))
        self.assertIn("a fixed disk serial matches", next(c for c in result["checks"] if c["name"] == "installed.identity")["detail"])

    def test_a_changed_card_or_module_makes_the_plan_stale(self):
        """The stick and the console compare a fresh observation with the input: another module or card is another
        identity, refused; a fresh discovery is needed. The target disk stays bound by its own pin."""
        document = serialless_input()
        for change in (lambda s: s["memory"]["modules"][0].update(serial="SYN-DIMM-0102"),
                       lambda s: s["network"][1].update(mac_permanent="00:00:5e:00:53:05", mac_current="00:00:5e:00:53:05"),
                       lambda s: s["network"].append(card("enp6s0", "00:00:5e:00:53:06", "0000:06:00.0"))):
            fresh = serialless(change)
            self.assertFalse(media.named_by(fresh, document))
            self.assertTrue(media.maybe_named_by(fresh, document), "a known machine with one part changed is not a new one")
            self.assertTrue(any(r.startswith(model.IDENTITY_DIFFERS) and "observe it again" in r
                                for r in model.agreement(document, fresh, model_context())))
        self.assertTrue(media.named_by(serialless(), document))
        other = copy.deepcopy(SEEN)
        for disk in other["storage"]:
            disk["udev"] = {k: v.replace("SYN-DISK-", "SYN-OTHER-") for k, v in disk["udev"].items()}
        self.assertFalse(media.maybe_named_by(other, document), "another machine shares no value")
        self.assertTrue(media.maybe_named_by(SEEN, document), "a disk serial in common: it may be this machine")

    def test_a_usb_card_or_unreadable_cards(self):
        """Review 5623: A, a USB adapter moved from an installed machine proves nothing about the new one; C, an input
        whose cards cannot be read still names its machine by its identity."""
        document = serialless_input()
        other = copy.deepcopy(SEEN)
        for disk in other["storage"]:
            disk["udev"] = {k: v.replace("SYN-DISK-", "SYN-OTHER-") for k, v in disk["udev"].items()}
        other["network"] = [card("enx0", CARD_A, None), card("wlp3s0", CARD_B, None, wireless=True)]
        self.assertFalse(media.maybe_named_by(other, document), "a USB or wireless card carries no identity")
        other["network"].append(card("enp1s0", CARD_A, "0000:01:00.0"))
        self.assertTrue(media.maybe_named_by(other, document), "the same card on the PCI bus does")
        for broken in (None, [{"name": "x"}], "cards"):
            with self.subTest(broken=broken):
                unreadable = copy.deepcopy(document)
                unreadable["network"]["interfaces"] = broken
                self.assertTrue(media.maybe_named_by(serialless(), unreadable))
        self.assertEqual(document["disks"][0]["udev"]["ID_SERIAL"], "SYN_NVMe_512_SYN-DISK-0001")


class TheReview(unittest.TestCase):
    """#1294 review 5612: the findings 2 to 6, each on what a person sees or what is read."""

    def components_world(self, other=False):
        """A console session on a machine identified by its components: the synthetic machine with placeholders and
        one more PCI card, globally administered (the management card stays the input's); other: the input names
        another module."""
        from test_tui_model import world, base_input, SEEN as TUI_SEEN
        seen = copy.deepcopy(TUI_SEEN)
        seen["identity"]["system"].update(serial="Default string", uuid=None)
        seen["network"].append(card("enp9s0", "00:00:5e:00:53:21", "0000:09:00.0"))
        base = base_input(TUI_SEEN)
        base["target"]["identity"] = observation.identity(seen)
        if other:
            base["target"]["identity"]["memory_serials"] = ["SYN-DIMM-0999"]
        return world(seen=seen, base=base), base

    def test_2_the_identity_screen_compares_the_identities(self):
        from doku_proxmox_bootstrap.tui import screens
        from test_tui_model import world, base_input, SEEN as TUI_SEEN
        other = base_input(TUI_SEEN)
        other["target"]["identity"] = {"system_serial": "SYN-OTHER-0001"}
        for session, words in ((world(), "its system serial and system UUID (exact)"),
                               (world(base=other), "its system serial: DOES NOT MATCH this machine"),
                               (self.components_world()[0], "(exact)"),
                               (self.components_world(other=True)[0], ": DOES NOT MATCH this machine")):
            with self.subTest(words):
                shown = "\n".join(screens.identity(session, screens.View(screen=2)))
                self.assertIn(words, shown)
                self.assertTrue(any(f.text.startswith("hardware: ") for f in session.findings) or "(exact)" in words,
                                "a differing identity is a finding, stored with its prefix")

    def test_3_a_disk_serial_that_is_only_its_model_is_none(self):
        self.assertEqual(identity.disk_serial({"ID_SERIAL_SHORT": "SYN-DISK-0001", "ID_SERIAL": "M_SYN-DISK-0001"}),
                         "SYN-DISK-0001")
        self.assertEqual(identity.disk_serial({"ID_SERIAL": "SYN_Model_X", "ID_MODEL": "SYN_Model_X"}), None)
        self.assertEqual(identity.disk_serial({"ID_SERIAL": "SYN_Model_X_0042", "ID_MODEL": "SYN_Model_X"}),
                         "SYN_Model_X_0042")
        self.assertEqual(identity.disk_serial({"ID_SERIAL_SHORT": "Default string", "ID_SERIAL": "SYN_0042"}), None,
                         "a placeholder short serial is none; the long one is not read then")
        model_only = serialless(lambda s: [d["udev"].update(ID_SERIAL=d["udev"].get("ID_MODEL", "SYN_Model"),
                                                            ID_MODEL=d["udev"].get("ID_MODEL", "SYN_Model"))
                                           or d["udev"].pop("ID_SERIAL_SHORT", None) for d in s["storage"]])
        self.assertEqual(identity.of(model_only)["disk_serials"], [])
        with self.assertRaisesRegex(Refused, "permanent address could not be read"):
            identity.of(serialless(lambda s: s["network"][0].update(mac_permanent="00:00:00:00:00:00")))

    def test_4_after_the_installation_the_disk_serial_is_udevs(self):
        text = ("ID_SERIAL=SYN_SAS_0001\nID_SERIAL_SHORT=SYN-SAS-0001\nID_BUS=scsi\nDOKU_REMOVABLE=0\n\n"
                "ID_SERIAL=SYN_Model\nID_MODEL=SYN_Model\nDOKU_REMOVABLE=0\n\n"
                "ID_BUS=usb\nID_SERIAL_SHORT=SYN-STICK-0001\nDOKU_REMOVABLE=0\n\n"
                "ID_SERIAL_SHORT=SYN-CARD-0001\nDOKU_REMOVABLE=1\n")
        self.assertEqual(installation_result.disk_serials(text), {"SYN-SAS-0001"})
        self.assertIn("udevadm info --query=property", installation_result.VERIFY_COMMANDS["disks_udev"])
        no_module = serialless_input(serialless(lambda s: s["memory"].update(modules=[])))
        _, result = result_of(no_module, installed(memory="", disks_udev=text.replace("SYN-SAS-0001", "SYN-DISK-0002")))
        self.assertIn("a fixed disk serial matches", next(c for c in result["checks"] if c["name"] == "installed.identity")["detail"])

    def test_5_the_plan_text_prints_the_ends(self):
        document = serialless_input()
        made = plan.build(document, rendered(document), cli.FIRST_BOOT.read_bytes(), SETTINGS, NOW)
        whole = plan.text(document, made, SETTINGS, SETTINGS["deployment_profiles"][document["profile"]])
        # The identity's section (the management card and the disks' stable ids were printed before #1294, for every
        # machine: they select the card and the disks, and are not this finding's).
        shown = whole.split("Confirmed hardware identity")[1].split("Hardware discrepancies")[0]
        for value in (CARD_A, CARD_B, "SYN-DIMM-0101", "SYN-DISK-0001"):
            self.assertNotIn(value, shown)
        self.assertIn("wired macs …53:01, …53:02", shown)
        self.assertEqual(made["bound"]["system_identity"], COMPONENTS, "the full values stay in plan.json")

    def test_6_the_plan_and_approval_screens_say_what_identifies_it(self):
        from doku_proxmox_bootstrap.tui import screens
        session, _ = self.components_world()
        self.assertIsNotNone(session.plan, "; ".join(model.blocking(session)))  # never skipped (review 5623)
        for screen in (screens.plan_screen, screens.approve):
            shown = "\n".join(screen(session, screens.View()))
            self.assertNotIn("serial and UUID bound", shown)
            self.assertNotIn("UUID not read", shown)
            self.assertIn("wired card", shown)


def model_context():
    """The smallest console context model.agreement reads: no stick disk to leave out."""
    return type("Context", (), {"stick": None, "stick_partuuid": None, "mode": model.OFFLINE, "envelope": None})()


class AMachineWithASerial(unittest.TestCase):
    def test_nothing_changes(self):
        """Its identity, salt, plan digest and result are what they were before #1294: the salt's seed as it was
        written, the committed plan and result fixtures (byte for byte in test_contracts) unchanged."""
        document = fixture_input()
        old_seed = "\0".join(["doku-proxmox-bootstrap/salt/1", document["target"]["asset_tag"],
                              document["target"]["identity"].get("system_serial", ""),
                              document["target"]["identity"].get("system_uuid", "")])
        import base64
        old = base64.b64encode(hashlib.sha256(old_seed.encode()).digest(), altchars=b"./").decode()[:16]
        self.assertEqual(answer.salt(document), old)
        self.assertEqual(fixture_plan()["digest"], json.loads((FIXTURES / "deployment-plan.json").read_text())["digest"])

    def test_the_components_seed_another_salt(self):
        one, other = serialless_input(), serialless_input(serialless(lambda s: s["memory"]["modules"][0].update(serial="SYN-DIMM-0102")))
        self.assertNotEqual(answer.salt(one), answer.salt(other))


if __name__ == "__main__":
    unittest.main()
