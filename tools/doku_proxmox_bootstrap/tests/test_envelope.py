"""doku.authorization-envelope/1 (#1235, the lead's comment 5292): its producer, its reader and the derived-input check.

Each of the comment's conditions has its test here: who writes an envelope (1), what it binds (2), what a local change
may be (3), the clock (5); the fixture is synthetic and the producer's output (6, 7). What the confirmation binds (4)
is the terminal interface's model's (test_tui_model).
"""
import copy
import datetime
import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, answer, cli, contracts, deployment_input, envelope, plan  # noqa: E402
from test_contracts import FIXTURES, WRITE_ENV, fixture_input, text  # noqa: E402
from test_generator import NOW, PASSWORD, SETTINGS, Iso, checked, hashed  # noqa: E402

PROFILES = SETTINGS["deployment_profiles"]
DECISION = "#1 comment 1"
EXPIRES = NOW + datetime.timedelta(hours=24)
SECOND_CARD = "02:00:00:00:00:02"
SATA = "SYN_SATA_1000_SYN-DISK-0002"


def base_plan(document, settings=SETTINGS):
    """The base input's plan as the plan stage makes it (its digest is what the operator authorizes)."""
    text = answer.render(document, settings["deployment_profiles"][document["profile"]], hashed(document))
    return plan.build(document, text, cli.FIRST_BOOT.read_bytes(), settings, NOW)


def fixture_envelope():
    """What the producer makes of the input fixture: its target the one candidate, a second card allowed."""
    return envelope.build(fixture_input(), PROFILES, SETTINGS, base_plan=base_plan(fixture_input()), decision=DECISION, created=NOW, expires=EXPIRES,
                          cards=[SECOND_CARD])


def zfs_input():
    """The input fixture on ZFS: the SATA disk's ext4 may stay beside it, and the NVMe's LVM beside a ZFS target, so
    either disk may be the target."""
    document = copy.deepcopy(fixture_input())
    document["profile"] = "single-zfs"
    return checked(document)


def sata_approvals(document):
    (sata,) = [d for d in document["disks"] if d["udev"]["ID_SERIAL"] == SATA]
    return [s["fingerprint"] for s in sata["signatures"]]


def zfs_envelope(**extra):
    document = zfs_input()
    return document, envelope.build(document, PROFILES, SETTINGS, base_plan=base_plan(document), decision=DECISION, created=NOW, expires=EXPIRES,
                                    candidates=[{"id": SATA, "approved": sata_approvals(document)}], **extra)


def resigned(made):
    made = copy.deepcopy(made)
    made["digest"] = envelope.envelope_digest(made)
    return made



MIRROR_SETTINGS = copy.deepcopy(SETTINGS)
MIRROR_SETTINGS["deployment_profiles"]["mirror-zfs"] = {
    **copy.deepcopy(PROFILES["single-zfs"]), "disks": 2,
    "zfs": {**copy.deepcopy(PROFILES["single-zfs"]["zfs"]), "raid": "raid1"}}
MIRROR_PROFILES = MIRROR_SETTINGS["deployment_profiles"]


def mirror_input(approve_sata=True):
    """The ZFS input as a two-disk mirror: the NVMe and the SATA disk the targets, their signatures approved."""
    document = copy.deepcopy(zfs_input())
    document["profile"] = "mirror-zfs"
    (sata,) = [d for d in document["disks"] if d["udev"]["ID_SERIAL"] == SATA]
    sata["role"], sata["approved_for_destruction"] = "target", sorted(sata_approvals(document)) if approve_sata else []
    return document


def mirror_envelope(document=None, **extra):
    document = document or mirror_input()
    return document, envelope.build(document, MIRROR_PROFILES, MIRROR_SETTINGS,
                                    base_plan=base_plan(document, MIRROR_SETTINGS), decision=DECISION, created=NOW,
                                    expires=EXPIRES, **extra)

class Fixture(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_producer_makes(self):
        made = text(fixture_envelope())
        if os.environ.get(WRITE_ENV):
            (FIXTURES / "authorization-envelope.json").write_text(made)
        self.assertEqual((FIXTURES / "authorization-envelope.json").read_text(), made,
                         f"regenerate with {WRITE_ENV}=1 and review the difference")


class Binds(unittest.TestCase):
    """Condition 2: the device, the base input's SHA-256, the candidates by stable identity with their approvals, the
    cards, the layouts, the creation time, the expiry, the decision."""

    def test_what_it_binds(self):
        document, made = fixture_input(), fixture_envelope()
        self.assertEqual(made["device"], {"netbox_device_id": 9001, "asset_tag": "SYN-ASSET-0001",
                                          "system_identity": document["target"]["identity"]})
        self.assertEqual(made["base_input"], {"sha256": deployment_input.digest(document)})
        (target,) = [d for d in document["disks"] if d["role"] == "target"]
        self.assertEqual(made["candidate_disks"], [{"property": "ID_SERIAL", "value": target["udev"]["ID_SERIAL"],
                                                    "approved_for_destruction": sorted(target["approved_for_destruction"])}],
                         "by default exactly the disks the intent names")
        self.assertEqual(made["management_macs"], ["02:00:00:00:00:01", SECOND_CARD], "the base input's card first")
        self.assertEqual(made["layouts"], ["single-ext4"], "today the base input's profile, no alternative layout")
        self.assertEqual((made["created"], made["expires"], made["decision"]),
                         ("2026-12-31T12:00:00Z", "2027-01-01T12:00:00Z", {"reference": DECISION}))
        self.assertEqual(made["digest"], envelope.envelope_digest(made))

    def test_a_second_candidate_comes_only_from_the_controller_side(self):
        document, made = zfs_envelope()
        self.assertEqual([c["value"] for c in made["candidate_disks"]], [document["disks"][0]["udev"]["ID_SERIAL"], SATA])
        self.assertEqual(made["candidate_disks"][1]["approved_for_destruction"], sorted(sata_approvals(document)))


class Producer(unittest.TestCase):
    def build(self, document=None, **kwargs):
        args = {"decision": DECISION, "created": NOW, "expires": EXPIRES, **kwargs}
        return envelope.build(document or zfs_input(), PROFILES, SETTINGS, base_plan=base_plan(document or zfs_input()), **args)

    def test_it_refuses(self):
        document = zfs_input()
        approved = sata_approvals(document)
        cases = {
            "the decision: where": dict(decision=""),
            "lists 0 disks": dict(candidates=[{"id": "SYN-NOT-THERE", "approved": []}]),
            "it does not hold": dict(candidates=[{"id": SATA, "approved": approved + ["f" * 32]}]),
            "not approved for destruction": dict(candidates=[{"id": SATA, "approved": []}]),
            "already a candidate": dict(candidates=[{"id": "SYN-DISK-0001", "approved": [
                s["fingerprint"] for s in document["disks"][0]["signatures"]]}]),
            "not a card of the base input": dict(cards=["02:00:00:00:00:99"]),
            "before it is made": dict(expires=NOW),
            "outlive the base input's plan": dict(expires=NOW + datetime.timedelta(days=30)),
        }
        for needle, kwargs in cases.items():
            with self.subTest(needle), self.assertRaisesRegex(Refused, needle):
                self.build(document, **kwargs)
        for forged in ("#1\nforged", "#1\tx", "x" * 121):
            with self.subTest(forged=forged), self.assertRaisesRegex(Refused, "the decision: where"):
                self.build(document, decision=forged)

    def test_the_base_plan_is_the_inputs(self):
        with self.assertRaisesRegex(Refused, "not this input's plan"):
            envelope.build(zfs_input(), PROFILES, SETTINGS, decision=DECISION, created=NOW, expires=EXPIRES,
                           base_plan=base_plan(fixture_input()))

    def test_a_removable_disk_is_never_a_candidate(self):
        for removable, kind in ((True, "sata"), (None, "sata"), (False, "usb")):
            document = copy.deepcopy(zfs_input())
            document["disks"][1].update(removable=removable, kind=kind)
            with self.subTest(removable=removable, kind=kind), self.assertRaisesRegex(Refused, "never a candidate"):
                self.build(document, candidates=[{"id": SATA, "approved": sata_approvals(document)}])

    def test_a_candidate_the_input_checks_would_refuse_is_refused(self):
        """On ext4 the SATA disk as the target keeps the NVMe, whose LVM the new volume group would meet
        (EXCLUDED_CONFLICTS): the envelope never offers a choice the existing checks refuse."""
        document = fixture_input()
        with self.assertRaisesRegex(Refused, f"candidate {SATA}: as the target, the input would be refused:\n.*lvm2_member"):
            self.build(document, candidates=[{"id": SATA, "approved": sata_approvals(document)}])

    def test_the_producer_checks_what_it_emits(self):
        made = self.build()
        self.assertEqual(contracts.errors(made, envelope.SCHEMA), [])


class Reader(unittest.TestCase):
    """Condition 1 (an altered or widened envelope is refused) and 5 (the clock)."""

    def test_reads_its_own(self):
        document, made = zfs_envelope()
        self.assertIs(envelope.read(made, document, NOW + datetime.timedelta(hours=1)), made)

    def test_a_widened_envelope_fails_its_digest(self):
        document, made = zfs_envelope()
        widened = {
            "a candidate": lambda e: e["candidate_disks"].append({"property": "ID_SERIAL", "value": "SYN-OTHER",
                                                                  "approved_for_destruction": []}),
            "an approval": lambda e: e["candidate_disks"][1]["approved_for_destruction"].append("e" * 32),
            "a card": lambda e: e["management_macs"].append("02:00:00:00:00:77"),
            "a later expiry": lambda e: e.update(expires="2027-01-06T00:00:00Z"),
            "a layout": lambda e: e["layouts"].append("single-ext4"),
        }
        for name, change in widened.items():
            altered = copy.deepcopy(made)
            change(altered)
            with self.subTest(name), self.assertRaisesRegex(Refused, "altered after it was made"):
                envelope.read(altered, document, NOW)

    def test_another_input_or_device(self):
        document, made = zfs_envelope()
        other = copy.deepcopy(document)
        other["host"]["hostname"] = "syn-pve-02"
        with self.assertRaisesRegex(Refused, "for another deployment input"):
            envelope.read(made, other, NOW)
        moved = resigned(made)
        moved["device"]["netbox_device_id"] = 9002
        with self.assertRaisesRegex(Refused, "another device"):
            envelope.read(resigned(moved), document, NOW)

    def test_the_clock(self):
        """Refused before the creation time as after the expiry; the line shows both times and the clock's."""
        document, made = zfs_envelope()
        early, late = NOW - datetime.timedelta(minutes=1), EXPIRES + datetime.timedelta(seconds=1)
        for now, needle in ((early, "before the envelope was made"), (late, "expired")):
            with self.subTest(needle), self.assertRaisesRegex(Refused, needle) as caught:
                envelope.read(made, document, now)
            for shown in (made["created"], made["expires"], envelope.stamp(now)):
                self.assertIn(shown, str(caught.exception))
        self.assertEqual(envelope.window(made, EXPIRES)[0], True, "valid up to its expiry")
        self.assertIn("only as good as this clock", envelope.window(made, NOW)[1])

    def test_another_major(self):
        document, made = zfs_envelope()
        made = copy.deepcopy(made)
        made["schema"] = "doku.authorization-envelope/2"
        with self.assertRaisesRegex(Refused, "another major"):
            envelope.read(made, document, NOW)


class Derived(unittest.TestCase):
    """Condition 3: a derived input differs from the base only in the fields the envelope opens."""

    def setUp(self):
        self.base, self.made = zfs_envelope(cards=[SECOND_CARD])

    def refusals(self, derived):
        return envelope.derived_refusals(self.made, self.base, derived)

    def test_the_opened_choices_are_accepted_and_still_checked(self):
        swapped = envelope.with_target(self.base, self.made["candidate_disks"][1])
        self.assertEqual(self.refusals(swapped), [])
        deployment_input.check(swapped, PROFILES, SETTINGS["iso"]["release"])
        carded = envelope.with_card(self.base, SECOND_CARD)
        self.assertEqual(self.refusals(carded), [])
        self.assertEqual(self.refusals(self.base), [], "the base input is inside its own envelope")

    def test_every_other_difference_is_a_change_for_the_controller(self):
        changes = {
            "$.host.hostname": lambda d: d["host"].update(hostname="syn-pve-02"),
            "$.host.domain": lambda d: d["host"].update(domain="other.test"),
            "$.network.address": lambda d: d["network"].update(address="192.0.2.11/24"),
            "$.network.gateway": lambda d: d["network"].update(gateway="192.0.2.254"),
            "$.network.dns": lambda d: d["network"].update(dns="192.0.2.54"),
            "$.profile": lambda d: d.update(profile="single-ext4"),
            "$.target.intended_cluster": lambda d: d["target"].update(intended_cluster="syn-cluster"),
            "$.ssh_public_keys": lambda d: d["ssh_public_keys"].append(d["ssh_public_keys"][0]),
            "$.disks[1].size_bytes": lambda d: d["disks"][1].update(size_bytes=1),
            "$.network.interfaces[1].mac": lambda d: d["network"]["interfaces"][1].update(mac="02:00:00:00:00:03"),
        }
        for path, change in changes.items():
            derived = copy.deepcopy(self.base)
            change(derived)
            with self.subTest(path):
                found = self.refusals(derived)
                self.assertTrue(found and found[0].startswith(path) and "a change for the controller" in found[0], found)

    def test_approvals_come_from_the_envelope(self):
        swapped = envelope.with_target(self.base, self.made["candidate_disks"][1])
        swapped["disks"][1]["approved_for_destruction"] = []
        self.assertIn("its approvals are not the envelope's", " ".join(self.refusals(swapped)))
        kept = copy.deepcopy(self.base)
        kept["disks"][1]["approved_for_destruction"] = sata_approvals(self.base)
        self.assertIn("a kept disk approves no destruction", " ".join(self.refusals(kept)))

    def test_a_disk_outside_the_candidates(self):
        base, made = self.base, envelope.build(self.base, PROFILES, SETTINGS, base_plan=base_plan(self.base), decision=DECISION, created=NOW,
                                               expires=EXPIRES)
        derived = copy.deepcopy(base)
        derived["disks"][1]["role"] = "target"
        derived["disks"][1]["approved_for_destruction"] = sata_approvals(base)
        self.assertIn("not a candidate of the envelope", " ".join(envelope.derived_refusals(made, base, derived)))

    def test_a_card_outside_the_envelope(self):
        base, made = self.base, envelope.build(self.base, PROFILES, SETTINGS, base_plan=base_plan(self.base), decision=DECISION, created=NOW,
                                               expires=EXPIRES)
        self.assertIn("not one the envelope allows",
                      " ".join(envelope.derived_refusals(made, base, envelope.with_card(base, SECOND_CARD))))
        both = copy.deepcopy(base)
        for card in both["network"]["interfaces"]:
            card["management"] = True
        self.assertIn("2 management cards", " ".join(envelope.derived_refusals(made, base, both)))


class Stage(unittest.TestCase):
    """The envelope stage: the controller side's, behind the stick stage's gate (condition 1), writing privately."""
    setUp, cli, plan = Iso.setUp, Iso.cli, Iso.plan

    def envelope(self, *extra, digest=None):
        return self.cli("envelope", "--workdir", str(self.work), "--authorized-digest", digest or self.authorized,
                        "--decision", DECISION, "--valid-hours", "24", *extra)

    def test_behind_the_gate(self):
        code, _, err = self.envelope(digest="0" * 64)
        self.assertEqual((code, "no plan" in err), (1, True), err)
        self.plan()
        code, _, err = self.envelope(digest="1" * 64)
        self.assertEqual((code, "is not this plan's" in err), (1, True), err)
        self.assertFalse((self.work / "envelope.json").exists())

    def test_writes_the_envelope_privately(self):
        """An envelope that opens nothing beyond the authorized plan is written at once."""
        self.plan()
        code, out, err = self.envelope()
        self.assertEqual(code, 0, err)
        path = self.work / "envelope.json"
        self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        made = json.loads(path.read_text())
        document = json.loads(self.input_path.read_text())
        self.assertIs(envelope.read(made, document, NOW), made)
        self.assertEqual(made["base_plan"], {"digest": self.authorized}, "the plan the operator authorized")
        self.assertEqual(made["management_macs"], ["02:00:00:00:00:01"])
        self.assertEqual(made["expires"], envelope.stamp(NOW + datetime.timedelta(hours=24)))
        self.assertIn(made["digest"], out)
        self.assertNotIn(PASSWORD, out + err)
        self.assertNotIn("MAY", out)

    def two_steps(self, *options):
        """The first step: nothing usable written, what it opens printed with its digest."""
        code, out, err = self.envelope(*options)
        self.assertEqual(code, 0, err)
        self.assertFalse((self.work / "envelope.json").exists(), "nothing usable before its own authorization")
        pending = json.loads((self.work / "envelope-pending.json").read_text())
        self.assertEqual(oct((self.work / "envelope-pending.json").stat().st_mode & 0o777), "0o600")
        with self.assertRaises(Refused):
            envelope.verify(pending, json.loads(self.input_path.read_text()))  # not an envelope a console reads
        digest = out.split("envelope digest ", 1)[1].split()[0]
        self.assertEqual(digest, pending["pending_envelope"]["digest"])
        return out, digest

    def test_an_extra_card_needs_its_own_authorization(self):
        """#1235 review 1, finding 5 (the lead's comment 5327)."""
        self.plan()
        out, digest = self.two_steps("--card", SECOND_CARD.upper())
        self.assertIn(f"MAY CARRY THE MANAGEMENT ADDRESS  card {SECOND_CARD}", out)
        code, _, err = self.envelope("--card", SECOND_CARD, "--authorized-envelope-digest", "2" * 64)
        self.assertEqual((code, "is not this envelope's" in err), (1, True), err)
        code, _, err = self.envelope("--authorized-envelope-digest", digest)  # the card left out
        self.assertEqual((code, "not the one waiting" in err), (1, True), err)
        code, _, err = self.cli("envelope", "--workdir", str(self.work), "--authorized-digest", self.authorized,
                                "--decision", DECISION, "--valid-hours", "48", "--card", SECOND_CARD,
                                "--authorized-envelope-digest", digest)
        self.assertEqual((code, "not the one waiting" in err), (1, True), "another validity is another envelope")
        self.assertFalse((self.work / "envelope.json").exists())
        self.now = NOW + datetime.timedelta(hours=1)  # the second step later: the first step's times are kept
        code, out, err = self.envelope("--card", SECOND_CARD, "--authorized-envelope-digest", digest)
        self.assertEqual(code, 0, err)
        made = json.loads((self.work / "envelope.json").read_text())
        self.assertEqual((made["digest"], made["management_macs"]), (digest, ["02:00:00:00:00:01", SECOND_CARD]))
        self.assertEqual(made["created"], envelope.stamp(NOW))
        self.assertFalse((self.work / "envelope-pending.json").exists())
        code, _, err = self.envelope("--card", SECOND_CARD, "--authorized-envelope-digest", digest)
        self.assertEqual((code, "no envelope waits" in err), (1, True), "an authorization is used once")

    def test_a_candidate_the_plan_keeps_is_printed_as_erasable(self):
        self.input_path.write_text(json.dumps(zfs_input()))
        self.plan()
        document = json.loads(self.input_path.read_text())
        out, digest = self.two_steps("--candidate", f"{SATA}=" + ",".join(sata_approvals(document)))
        (line,) = [line for line in out.splitlines() if "MAY BE ERASED" in line]
        self.assertIn(f"ID_SERIAL={SATA}", line)
        self.assertIn("932 GiB  SYN SATA 1000", line)
        self.assertIn("kept by the plan", line)
        self.now = NOW + datetime.timedelta(hours=25)
        code, _, err = self.envelope("--candidate", f"{SATA}=" + ",".join(sata_approvals(document)),
                                     "--authorized-envelope-digest", digest)
        self.assertEqual((code, "expired" in err), (1, True), err)
        self.assertFalse((self.work / "envelope.json").exists())

    def test_a_new_plan_discards_the_envelopes(self):
        self.plan()
        self.assertEqual(self.envelope()[0], 0)
        self.two_steps("--card", SECOND_CARD)
        (self.work / "envelope.json").write_text("{}")
        self.input_path.write_text(json.dumps(zfs_input()))
        self.plan()
        self.assertEqual([p for p in ("envelope.json", "envelope-pending.json") if (self.work / p).exists()], [])

    def test_an_altered_or_expired_plan(self):
        """(d) of the review: the producer's gate refuses an altered and an expired saved plan."""
        self.plan()
        saved = json.loads((self.work / "plan.json").read_text())
        altered = {**saved, "valid_until": "2099-01-01T00:00:00Z"}
        (self.work / "plan.json").write_text(json.dumps(altered))
        code, _, err = self.envelope()
        self.assertEqual((code, "altered" in err), (1, True), err)
        (self.work / "plan.json").write_text(json.dumps(saved))
        self.now = NOW + datetime.timedelta(days=SETTINGS["plan_validity_days"] + 1)
        code, _, err = self.envelope()
        self.assertEqual((code, "expired" in err or "older than" in err), (1, True), err)
        self.assertFalse((self.work / "envelope.json").exists())

    def test_refusals(self):
        self.plan()
        document = json.loads(self.input_path.read_text())
        code, _, err = self.envelope("--candidate", f"{SATA}=" + ",".join(sata_approvals(document)))
        self.assertEqual((code, "as the target, the input would be refused" in err), (1, True), err)
        with self.assertRaises(SystemExit) as usage:
            self.envelope("--candidate", SATA)
        self.assertEqual(usage.exception.code, 2, "ID=FP,FP: the fingerprints are named")
        for hours in ("0", "721"):
            code, _, err = self.cli("envelope", "--workdir", str(self.work), "--authorized-digest", self.authorized,
                                    "--decision", DECISION, "--valid-hours", hours)
            self.assertEqual((code, "--valid-hours" in err), (1, True), err)
        self.assertFalse((self.work / "envelope.json").exists())


class Mirror(unittest.TestCase):
    """The lead's decision for a profile of more than one disk (#1236 comment 5526, option A): the envelope authorizes
    exactly the base plan's target set, checked once as a set; an extra candidate is refused at the producer. Every
    envelope a one-disk profile gets is the same as before (Binds and Derived above, the fixture unchanged)."""

    def test_the_envelope_is_the_base_plans_target_set(self):
        document, made = mirror_envelope()
        targets = [d["udev"]["ID_SERIAL"] for d in document["disks"] if d["role"] == "target"]
        self.assertEqual(len(targets), 2)
        self.assertEqual([c["value"] for c in made["candidate_disks"]], targets)
        self.assertEqual(envelope.opened(made, document), [], "the plan's own authorization covers it")
        self.assertEqual(envelope.read(made, document, NOW), made)
        self.assertEqual(envelope.derived_refusals(made, document, document), [])
        self.assertEqual(made["layouts"], ["mirror-zfs"])

    def test_an_extra_candidate_is_refused_at_the_producer(self):
        for extra in ({"id": "SYN_Stick_SYN-STICK-0001", "approved": []}, {"id": "no-such-disk", "approved": []}):
            with self.assertRaises(Refused) as refused:
                mirror_envelope(candidates=[extra])
            self.assertIn("installs on 2 disks: the envelope authorizes exactly the base plan's targets", str(refused.exception))
            self.assertIn(envelope.MIRROR_FIXED, str(refused.exception))
        with self.assertRaises(Refused):  # a card stays the controller's to add, as for one disk
            mirror_envelope(cards=["02:00:00:00:00:99"])

    def test_the_set_is_checked_once_as_a_set(self):
        with self.assertRaises(Refused) as refused:
            mirror_envelope(mirror_input(approve_sata=False))
        self.assertIn("the base input's targets, as a set, would be refused", str(refused.exception))
        self.assertNotIn("as the target", str(refused.exception), "no member is checked as the one target")

    def test_a_one_disk_envelope_and_a_two_disk_plan_never_mix(self):
        single, one = zfs_input(), zfs_envelope()[1]
        mirror, two = mirror_envelope()
        for document, settings, other in ((single, SETTINGS, mirror), (mirror, MIRROR_SETTINGS, single)):
            with self.assertRaises(Refused) as refused:  # an envelope made with the other profile's plan
                envelope.build(document, settings["deployment_profiles"], settings, decision=DECISION, created=NOW,
                               expires=EXPIRES, base_plan=base_plan(other, MIRROR_SETTINGS))
            self.assertIn("the base plan is not this input's plan", str(refused.exception))
        for made, document in ((one, mirror), (two, single)):
            with self.assertRaises(Refused) as refused:  # an envelope read with the other profile's input
                envelope.read(made, document, NOW)
            self.assertIn("the envelope is for another deployment input", str(refused.exception))
        for made, base, derived in ((one, single, mirror), (two, mirror, single)):  # derived into the other profile
            self.assertEqual(envelope.derived_refusals(made, base, derived)[:1], [
                "$.profile: differs from the decided input: a change for the controller (a new envelope), not made here"])


if __name__ == "__main__":
    unittest.main()
