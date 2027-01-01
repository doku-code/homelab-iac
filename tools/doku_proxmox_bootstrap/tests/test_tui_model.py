"""The terminal interface's model (#1235): the rules, offline, with the synthetic fixtures; no terminal.

The acceptance criteria's four tests first (a disk change recomputes the plan and its digest and voids the
confirmation; the stick is never a target; a wrong host name confirms nothing; an observation changed after the
confirmation refuses the handoff), then the envelope's conditions as the console meets them (comment 5292).
"""
import copy
import dataclasses
import datetime
import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, cli, envelope, observation, validation  # noqa: E402
from doku_proxmox_bootstrap.tui import model  # noqa: E402
from test_envelope import MIRROR_SETTINGS, base_plan, mirror_envelope  # noqa: E402
from test_generator import FIXTURE, NOW, PASSWORD, SETTINGS, hashed  # noqa: E402

SEEN = json.loads((HERE / "fixtures/hardware-observation.json").read_text())
PROFILES = SETTINGS["deployment_profiles"]
NVME, SATA, STICK = "SYN_NVMe_512_SYN-DISK-0001", "SYN_SATA_1000_SYN-DISK-0002", "SYN_Stick_SYN-STICK-0001"
CARD, SECOND = "02:00:00:00:10:01", "02:00:00:00:10:03"
LATER = NOW + datetime.timedelta(minutes=5)


def second_card(seen):
    """The observation with a second wired card, linked."""
    seen = copy.deepcopy(seen)
    card = copy.deepcopy(seen["network"][0])
    card.update(name_kernel="enp4s0", mac_current=SECOND, mac_permanent=SECOND, pci_slot="0000:04:00.0")
    card["udev"] = {"ID_NET_NAME_MAC": "enx" + SECOND.replace(":", ""), "ID_NET_NAME_PATH": "enp4s0"}
    seen["network"].append(card)
    return seen


def base_input(seen=SEEN, profile="single-zfs"):
    """The deployment input of the synthetic machine: the NVMe the target, its signatures approved; the SATA disk and
    the stick kept."""
    wired = [c for c in seen["network"] if not c["wireless"]]
    one = copy.deepcopy(seen)
    one["network"] = [c for c in seen["network"] if c["wireless"] or c is wired[0]]
    document = validation.vm_input(one, name="syn-pve-01", target_serial="SYN-DISK-0001", address="192.0.2.10/24",
                                   gateway="192.0.2.1", dns="192.0.2.53", domain="example.test",
                                   ssh_public_keys=FIXTURE["ssh_public_keys"], release=SETTINGS["iso"]["release"],
                                   password_key="SYN_ROOT_PASSWORD", device_id=9001,
                                   last_updated="2026-12-31T00:00:00Z", profile=profile)
    (nvme,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
    document["disks"] = observation.disks(seen, [NVME], [s["fingerprint"] for s in nvme["signatures"]])
    document["network"]["interfaces"] = observation.interfaces(seen, CARD)
    document["source"]["observation"] = observation.source(seen)
    return document


def world(seen=SEEN, candidates=((SATA, ()),), cards=(), envelope_now=NOW, hash_ok=True, stick=STICK, base=None,
          with_envelope=True):
    base = base or base_input(seen)
    made = envelope.build(base, PROFILES, SETTINGS, base_plan=base_plan(base), decision="#1 comment 1", created=envelope_now,
                          expires=envelope_now + datetime.timedelta(hours=24),
                          candidates=[{"id": i, "approved": list(a)} for i, a in candidates], cards=cards) \
        if with_envelope else None
    context = model.Context(settings=SETTINGS, first_boot=cli.FIRST_BOOT.read_bytes(), base=base, envelope=made,
                            password_hash=hashed(base) if hash_ok else None, stick=stick)
    return model.start(context, seen, NOW)


def blocking(session):
    return " | ".join(model.blocking(session))


class Acceptance(unittest.TestCase):
    def test_a_disk_change_recomputes_the_plan_and_voids_the_confirmation(self):
        session = model.confirm(world(), "syn-pve-01")
        before = session.plan["digest"]
        self.assertEqual(session.confirmed, before)
        changed = model.select_target(session, SATA, NOW)
        self.assertIsNotNone(changed.plan, blocking(changed))
        self.assertNotEqual(changed.plan["digest"], before)
        self.assertEqual(changed.plan["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": SATA}])
        self.assertIn({"property": "ID_SERIAL", "value": NVME}, changed.plan["bound"]["excluded_disks"])
        self.assertIsNone(changed.confirmed)
        self.assertIn("confirmation is void", changed.message)
        self.assertIn(f"digest {before[:8]} -> {changed.plan['digest'][:8]}", changed.message)
        self.assertFalse(model.permitted(changed)[0])
        back = model.undo(changed, NOW)
        self.assertEqual(back.plan["digest"], before, "undo gives the same plan, not its confirmation")
        self.assertIsNone(back.confirmed)

    def test_the_stick_is_never_a_target(self):
        session = world()
        refused = model.select_target(session, STICK, NOW)
        self.assertIn("provisioning stick: never a target", refused.message)
        self.assertEqual(refused.derived, session.derived)
        # Even a stick that reports itself fixed, on another bus, and that an envelope offers as a candidate.
        seen = copy.deepcopy(SEEN)
        (stick,) = [d for d in seen["storage"] if d["name_kernel"] == "sdb"]
        stick.update(removable=False, kind="sata", size_bytes=128000000000)
        fingerprints = [s["fingerprint"] for s in stick["signatures"]]
        session = world(seen, candidates=((SATA, ()), (STICK, fingerprints)))
        self.assertIn(STICK, [c["value"] for c in session.context.envelope["candidate_disks"]])
        refused = model.select_target(session, STICK, NOW)
        self.assertIn("provisioning stick: never a target", refused.message)
        # And were it the target, the rules would refuse the plan (the input made around the console).
        forced = envelope.with_target(session.derived, session.context.envelope["candidate_disks"][2])
        self.assertIn("the provisioning stick is the target", blocking(model.recompute(session, forced, NOW)))

    def test_an_unidentified_stick_blocks(self):
        for stick in (None, "SYN-NOT-OBSERVED"):
            with self.subTest(stick=stick):
                session = world(stick=stick)
                self.assertIn("provisioning stick is not identified", blocking(session))
                self.assertFalse(model.permitted(session)[0])

    def test_a_wrong_host_name_confirms_nothing(self):
        session = world()
        for typed in ("syn-pve-0", "SYN-PVE-01", "syn-pve-01 ", "syn-pve-01.example.test", ""):
            with self.subTest(typed=typed):
                wrong = model.confirm(session, typed)
                self.assertIsNone(wrong.confirmed)
                self.assertIn("nothing is confirmed", wrong.message)
                self.assertFalse(model.permitted(wrong)[0])
        right = model.confirm(session, "syn-pve-01")
        self.assertEqual(model.permitted(right), (True, []))

    def test_an_observation_changed_after_the_confirmation_refuses_the_handoff(self):
        session = model.confirm(world(), "syn-pve-01")
        delivered = []

        def changed(change):
            seen = copy.deepcopy(SEEN)
            change(seen)
            return seen

        cases = {
            "another machine": changed(lambda s: s["identity"]["system"].update(serial="SYN-SYS-0002")),
            "its size or signatures changed": changed(lambda s: s["storage"][1].update(signatures=[
                {"device": "/dev/sda", "fingerprint": "a" * 32, "kind": "ext4"}])),
            "observed, not in the input": changed(lambda s: s["storage"].append(
                {**copy.deepcopy(s["storage"][1]), "name_kernel": "sdc",
                 "udev": {"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0003"}})),
            "observed 0 times": changed(lambda s: s["storage"].pop(1)),
            "is not observed": changed(lambda s: s["network"][0].update(mac_permanent="02:00:00:00:10:09")),
            "the provisioning stick is not identified": changed(lambda s: s["storage"].pop(2)),
        }
        for needle, fresh in cases.items():
            with self.subTest(needle), self.assertRaisesRegex(Refused, needle):
                model.handoff(session, fresh, LATER, delivered.append)
        self.assertEqual(delivered, [], "nothing was handed off")
        model.handoff(session, copy.deepcopy(SEEN), LATER, delivered.append)
        (approved,) = delivered
        self.assertEqual(approved.plan["digest"], session.confirmed)


class Envelope(unittest.TestCase):
    """Comment 5292 as the console meets it."""

    def test_offline_without_an_envelope_nothing_is_permitted(self):
        session = world(with_envelope=False)
        self.assertIn("no authorization envelope", blocking(session))
        self.assertIsNotNone(session.plan, "discovery and review stay useful: the plan is still shown")
        self.assertIn("No envelope", model.select_target(session, SATA, NOW).message)
        self.assertIsNone(model.confirm(session, "syn-pve-01").confirmed)
        with self.assertRaisesRegex(Refused, "no authorization envelope"):
            model.handoff(session, SEEN, NOW, lambda approved: None)

    def test_no_inventory_is_review_only(self):
        context = model.Context(settings=SETTINGS, first_boot=b"", stick=STICK)
        session = model.start(context, SEEN, NOW)
        self.assertIsNone(session.plan)
        self.assertIn("no deployment input", blocking(session))

    def test_an_altered_envelope_is_not_used(self):
        session = world()
        forged = copy.deepcopy(session.context.envelope)
        forged["management_macs"].append(SECOND)
        context = dataclasses.replace(session.context, envelope=forged)
        started = model.start(context, SEEN, NOW)
        self.assertIsNone(started.context.envelope)
        self.assertIn("altered after it was made", started.message)
        self.assertIn("no authorization envelope", blocking(started))

    def test_the_clock(self):
        """The machine's clock before the creation or after the expiry blocks, with both times on the screen."""
        for created, needle in ((NOW + datetime.timedelta(hours=1), "before the envelope was made"),
                                (NOW - datetime.timedelta(hours=25), "expired")):
            with self.subTest(needle):
                base = base_input()
                made = envelope.build(base, PROFILES, SETTINGS, base_plan=base_plan(base), decision="#1", created=NOW, expires=LATER)
                made = copy.deepcopy(made)
                made.update(created=envelope.stamp(created), expires=envelope.stamp(created + datetime.timedelta(hours=24)))
                made["digest"] = envelope.envelope_digest(made)
                context = model.Context(settings=SETTINGS, first_boot=cli.FIRST_BOOT.read_bytes(), base=base,
                                        envelope=made, password_hash=hashed(base), stick=STICK)
                session = model.start(context, SEEN, NOW)
                self.assertIn(needle, blocking(session))
                self.assertIn(made["created"], session.envelope_line)
                self.assertIn(made["expires"], session.envelope_line)
                self.assertIsNone(model.confirm(session, "syn-pve-01").confirmed)

    def test_the_expiry_between_confirmation_and_handoff(self):
        session = model.confirm(world(), "syn-pve-01")
        with self.assertRaisesRegex(Refused, "expired"):
            model.handoff(session, SEEN, NOW + datetime.timedelta(hours=25), lambda approved: None)

    def test_a_disk_outside_the_candidates(self):
        session = world(candidates=())
        refused = model.select_target(session, SATA, NOW)
        self.assertIn("not a candidate of the envelope", refused.message)
        self.assertIn("change for the controller", refused.message)
        self.assertIn("not a candidate", model.keep_out(session, SATA, NOW).message)

    def test_keeping_the_target_out_leaves_no_plan(self):
        kept = model.keep_out(world(), NVME, NOW)
        self.assertIsNone(kept.plan)
        self.assertIn("selects 0", blocking(kept))
        chosen = model.select_target(kept, SATA, NOW)
        self.assertIsNotNone(chosen.plan, blocking(chosen))

    def test_the_management_card(self):
        seen = second_card(SEEN)
        session = world(seen, cards=(SECOND,))
        before = session.plan["digest"]
        moved = model.select_card(session, SECOND, NOW)
        self.assertEqual(moved.plan["bound"]["management_mac"], SECOND, blocking(moved))
        self.assertNotEqual(moved.plan["digest"], before)
        self.assertIn("a line to review", moved.message)
        not_allowed = world(seen)
        self.assertIn("not a card the envelope allows", model.select_card(not_allowed, SECOND, NOW).message)
        unlinked = copy.deepcopy(seen)
        unlinked["network"][-1]["link"]["carrier"] = False
        session = world(unlinked, cards=(SECOND,))
        self.assertIn("no link observed", model.select_card(session, SECOND, NOW).message)
        misnamed = copy.deepcopy(seen)
        misnamed["network"][-1]["udev"]["ID_NET_NAME_MAC"] = "enp4s0"
        session = world(misnamed, cards=(SECOND,), base=base_input(seen))
        self.assertIn("would match nothing", model.select_card(session, SECOND, NOW).message)

    def test_a_change_for_the_controller_is_a_request(self):
        session = world()
        asked = model.request(session, "hostname", "syn-pve-02")
        self.assertEqual(asked.derived, session.derived)
        self.assertEqual(asked.plan, session.plan)
        self.assertEqual(asked.requests, (model.Request("hostname", "syn-pve-02"),))
        self.assertIn("needs a new bundle", asked.message)
        self.assertIn("request for the controller: hostname -> syn-pve-02", model.report(asked))
        connected = dataclasses.replace(session, context=dataclasses.replace(session.context, mode=model.CONNECTED))
        self.assertIn("returns a new envelope", model.request(connected, "address", "192.0.2.11/24").message)
        self.assertIn("not a field", model.request(session, "root password", "x").message)

    def test_the_console_never_makes_an_envelope(self):
        """Condition 1: nothing of the interface calls the producer."""
        for path in (HERE.parent / "src/doku_proxmox_bootstrap/tui").glob("*.py"):
            with self.subTest(path.name):
                self.assertNotIn("envelope.build", path.read_text())


class Credentials(unittest.TestCase):
    def test_missing_credentials_permit_nothing(self):
        session = world(hash_ok=False)
        self.assertIsNone(session.plan)
        self.assertIn("credentials not ready", blocking(session))
        self.assertEqual(model.credentials_ready(session.context, session.derived)[1],
                         "root password: missing (not in the bundle)")

    def test_another_hosts_crypt(self):
        session = world()
        other = copy.deepcopy(session.derived)
        other["target"]["asset_tag"] = "SYN-ASSET-0002"
        self.assertIn("not this host's", model.credentials_ready(session.context, other)[1])

    def test_no_secret_value_is_shown(self):
        session = model.confirm(world(), "syn-pve-01")
        crypt = session.context.password_hash
        shown = [session.message, session.envelope_line, model.report(session),
                 model.credentials_ready(session.context, session.derived)[1], *[f.text for f in session.findings]]
        for text in shown:
            self.assertNotIn(crypt, text)
            self.assertNotIn(crypt[:12], text)
            self.assertNotIn(PASSWORD, text)


class Handoff(unittest.TestCase):
    def test_the_file_handoff_writes_privately(self):
        session = model.confirm(world(), "syn-pve-01")
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "handoff"
            model.handoff(session, copy.deepcopy(SEEN), LATER, model.FileHandoff(out))
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)
            names = sorted(p.name for p in out.iterdir())
            self.assertEqual(names, ["answer.toml", "confirmation.json", "input.json", "observation.json", "plan.json", "report.txt"])
            for path in out.iterdir():
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path.name)
            self.assertEqual(json.loads((out / "plan.json").read_text())["digest"], session.confirmed)
            self.assertNotIn(session.context.password_hash, (out / "report.txt").read_text())

    def test_a_handoff_before_the_confirmation(self):
        with self.assertRaisesRegex(Refused, "not confirmed"):
            model.handoff(world(), SEEN, LATER, lambda approved: None)


if __name__ == "__main__":
    unittest.main()


class Mirror(unittest.TestCase):
    """A mirror on the console (#1236 comment 5526): the set confirmed as the envelope authorizes it; a member is never
    exchanged (the refusal says where that is done); a target kept out and the undo."""

    def setUp(self):
        base = base_input(profile="mirror-zfs")
        approvals = [s["fingerprint"] for d in SEEN["storage"] if d["name_kernel"] in ("nvme0n1", "sda")
                     for s in d["signatures"]]
        base["disks"] = observation.disks(SEEN, [NVME, SATA], approvals)
        _, made = mirror_envelope(base)
        context = model.Context(settings=MIRROR_SETTINGS, first_boot=cli.FIRST_BOOT.read_bytes(), base=base,
                                envelope=made, password_hash=hashed(base), stick=STICK)
        self.session = model.start(context, SEEN, NOW)

    def test_the_set_as_authorized(self):
        self.assertIsNotNone(self.session.plan, blocking(self.session))
        self.assertEqual(blocking(self.session), "")

    def test_a_member_is_never_exchanged(self):
        for value in (SATA, NVME):
            refused = model.select_target(self.session, value, NOW)
            self.assertIn("installs on 2 disks: A mirror's targets are changed on the controller, with a new plan and "
                          "a new authorization, never exchanged here", refused.message)
            self.assertEqual(refused.plan, self.session.plan)
            self.assertEqual(refused.derived, self.session.derived)

    def test_keep_out_and_undo(self):
        kept = model.keep_out(self.session, SATA, NOW)
        self.assertIsNone(kept.plan)
        self.assertIn("selects 1", blocking(kept))
        self.assertIn("installs on 2 disks", model.select_target(kept, SATA, NOW).message, "no way back but u")
        back = model.undo(kept, NOW)
        self.assertEqual(back.plan["digest"], self.session.plan["digest"])
