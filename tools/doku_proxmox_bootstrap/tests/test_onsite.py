"""On-site selection (#1236, the lead's comment of 2027-01-01, comment 5546): doku.onsite-authorization/1, one named
host's intent with no hardware identity; the console derives the input from the fresh observation and the operator's
choices (the one target disk, each of its signatures acknowledged; the management card), and everything after it is
the known machine's flow. Synthetic fixtures only: one NVMe, two identical NVMe models with different serials, disks
that cannot be told apart, the stick, a removable disk."""
import contextlib
import copy
import curses
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, __version__, answer, cli, contracts, envelope, media, observation, stick  # noqa: E402
from doku_proxmox_bootstrap.tui import app, model, screens  # noqa: E402
from test_contracts import FIXTURES, WRITE_ENV, text  # noqa: E402
from test_envelope import MIRROR_SETTINGS  # noqa: E402
from test_generator import NOW, PASSWORD, SETTINGS, FakeRun  # noqa: E402
from test_media import FakeHost, Stick  # noqa: E402
from test_tui_cli import driven  # noqa: E402
from test_tui_model import CARD, NVME, SATA, SEEN, STICK, base_input  # noqa: E402

FIRST_BOOT = cli.FIRST_BOOT.read_bytes()
DECISION = "#1236 comment 5546"
HOST = "syn-pve-01"
LATER = NOW + datetime.timedelta(minutes=10)
TWIN = "SYN_NVMe_512_SYN-DISK-0003"  # the second NVMe: the same model, another serial


def intent():
    return envelope.intent_of(base_input(profile="single-ext4"))


def authorization(made_intent=None, created=NOW, hours=24, settings=SETTINGS):
    return envelope.build_onsite(made_intent or intent(), settings, FIRST_BOOT, decision=DECISION, created=created,
                                 expires=created + datetime.timedelta(hours=hours))


def crypt(made_intent=None):
    return answer.hash_password(PASSWORD, answer.onsite_salt(made_intent or intent()), run=FakeRun())


def one_nvme(seen=SEEN):
    """The machine with one NVMe and the stick (no second internal disk)."""
    seen = copy.deepcopy(seen)
    seen["storage"] = [d for d in seen["storage"] if d["name_kernel"] != "sda"]
    return seen


def twin_nvme(seen=SEEN, serial="SYN-DISK-0003"):
    """Two NVMe disks of the same model, told apart by their serials; the SATA disk gone."""
    seen = one_nvme(seen)
    (first,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
    second = copy.deepcopy(first)
    second["name_kernel"] = "nvme1n1"
    second["udev"].update(ID_SERIAL=f"SYN_NVMe_512_{serial}", ID_SERIAL_SHORT=serial, ID_WWN="eui.0000000000000003",
                          ID_PATH="pci-0000:05:00.0-nvme-1")
    second["signatures"] = []
    if "pci_slot" in second:
        second["pci_slot"] = "0000:05:00.0"
    seen["storage"].insert(1, second)
    return seen


def identical_nvme(seen=SEEN):
    """Two NVMe disks no stable identity tells apart (the same serial, WWN and model)."""
    seen = twin_nvme(seen, serial="SYN-DISK-0001")
    seen["storage"][1]["udev"]["ID_WWN"] = seen["storage"][0]["udev"]["ID_WWN"]
    return seen


def session(seen=SEEN, made=None, password_hash=None, now=NOW):
    made = made or authorization()
    context = model.Context(settings=SETTINGS, first_boot=FIRST_BOOT, base=None, envelope=made,
                            password_hash=password_hash or crypt(made["intent"]), stick=STICK)
    return model.start(context, seen, now)


def blocking(state):
    return " | ".join(model.blocking(state))


def chosen(state, value=NVME, card=CARD, now=NOW):
    """The target `value`, each of its signatures acknowledged, the card `card`."""
    state = model.select_target(state, value, now)
    disk = model.disk_by_value(state.derived, value)
    for _ in disk["signatures"]:
        state = model.acknowledge(state, now)
    return model.select_card(state, card, now)


class Producer(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_producer_makes(self):
        made = text(authorization())
        if os.environ.get(WRITE_ENV):
            (FIXTURES / "onsite-authorization.json").write_text(made)
        self.assertEqual((FIXTURES / "onsite-authorization.json").read_text(), made,
                         f"regenerate with {WRITE_ENV}=1 and review the difference")

    def test_no_hardware_identity_in_it(self):
        made = authorization()
        written = json.dumps(made)
        for disk in SEEN["storage"]:
            for value in disk["udev"].values():
                self.assertNotIn(value, written)
        for card in SEEN["network"]:
            self.assertNotIn(card["mac_permanent"], written)
        self.assertNotIn(SEEN["identity"]["system"]["serial"], written)
        self.assertNotIn(SEEN["identity"]["system"]["uuid"], written)
        self.assertEqual(made["selection"], "on-site")
        self.assertEqual(made["generator"], __version__)
        self.assertEqual(made["plan_inputs"], envelope.plan_inputs(SETTINGS, FIRST_BOOT))

    def test_the_window_is_at_most_72_hours(self):
        self.assertEqual(envelope.parse(authorization(hours=72)["expires"]) - NOW, datetime.timedelta(hours=72))
        with self.assertRaisesRegex(Refused, "at most 72 hours"):
            authorization(hours=73)
        with self.assertRaisesRegex(Refused, "before it is made"):
            authorization(hours=0)

    def test_refusals(self):
        cases = {
            "a hardware field": (lambda i: i["network"].update(interfaces=[]), r"\$\.intent\.network"),
            "the disks": (lambda i: i.update(disks=[]), r"\$\.intent"),
            "a serial": (lambda i: i["target"].update(identity={"system_serial": "SYN-SYS-0001"}), r"\$\.intent\.target"),
            "the gateway": (lambda i: i["network"].update(gateway="198.51.100.1"), "gateway 198.51.100.1 is not"),
            "the release": (lambda i: i["os"].update(release="8.4-1"), "the pinned ISO is"),
            "an unknown profile": (lambda i: i.update(profile="nowhere"), "not among the settings' profiles"),
            "a cluster member": (lambda i: i["target"].update(in_cluster=True), "a cluster member"),
        }
        for name, (change, pattern) in cases.items():
            with self.subTest(name):
                changed = intent()
                change(changed)
                with self.assertRaisesRegex(Refused, pattern):
                    authorization(changed)
        with self.assertRaisesRegex(Refused, "the decision"):
            envelope.build_onsite(intent(), SETTINGS, FIRST_BOOT, decision="", created=NOW,
                                  expires=NOW + datetime.timedelta(hours=1))

    def test_a_profile_of_more_than_one_disk_is_refused(self):
        mirror = intent()
        mirror["profile"] = "mirror-zfs"
        with self.assertRaisesRegex(Refused, "exactly one target disk"):
            authorization(mirror, settings=MIRROR_SETTINGS)

    def test_the_intent_schema_is_the_inputs_without_its_hardware(self):
        """The intent's parts are the deployment input's schema, the hardware fields (envelope.HARDWARE_FIELDS) removed:
        one definition of each field, so an intent and the input derived from it can never disagree on what is valid."""
        wanted = copy.deepcopy(contracts.schema("doku.deployment-input/1"))
        for path in envelope.HARDWARE_FIELDS:
            node = wanted
            for key in path[:-1]:
                node = node["properties"][key]
            del node["properties"][path[-1]]
            node["required"] = [r for r in node["required"] if r != path[-1]]
        del wanted["properties"]["schema"]
        wanted["required"] = [r for r in wanted["required"] if r != "schema"]
        got = contracts.schema(envelope.ONSITE)["properties"]["intent"]
        self.assertEqual(got["properties"], wanted["properties"])
        self.assertEqual(sorted(got["required"]), sorted(wanted["required"]))
        self.assertIs(got["additionalProperties"], False)

    def test_what_the_operator_authorizes(self):
        lines = envelope.authorization_lines(authorization())
        self.assertTrue(lines[0].startswith(f"HOST  {HOST}.example.test"), lines)
        self.assertIn("MAY BE ERASED  exactly one internal, non-removable disk", lines[-1])
        self.assertIn("every other disk is excluded and never written", lines[-1])


class Reading(unittest.TestCase):
    def test_an_altered_or_foreign_authorization_is_refused(self):
        made = authorization()
        self.assertEqual(envelope.read_onsite(copy.deepcopy(made), SETTINGS, FIRST_BOOT, LATER), made)
        altered = copy.deepcopy(made)
        altered["intent"]["network"]["address"] = "192.0.2.11/24"
        with self.assertRaisesRegex(Refused, "altered"):
            envelope.verify_onsite(altered, SETTINGS, FIRST_BOOT)
        other = copy.deepcopy(SETTINGS)
        other["plan_validity_days"] = SETTINGS["plan_validity_days"] + 1
        with self.assertRaisesRegex(Refused, "other settings or another first-boot script"):
            envelope.verify_onsite(made, other, FIRST_BOOT)
        with self.assertRaisesRegex(Refused, "other settings or another first-boot script"):
            envelope.verify_onsite(made, SETTINGS, FIRST_BOOT + b"\n# changed\n")
        older = copy.deepcopy(made)
        older["generator"] = "0.0.1"
        older["digest"] = envelope.envelope_digest(older)
        with self.assertRaisesRegex(Refused, "made by doku_proxmox_bootstrap 0.0.1"):
            envelope.verify_onsite(older, SETTINGS, FIRST_BOOT)
        longer = copy.deepcopy(made)
        longer["expires"] = envelope.stamp(NOW + datetime.timedelta(hours=80))
        longer["digest"] = envelope.envelope_digest(longer)
        with self.assertRaisesRegex(Refused, "longer than 72 hours"):
            envelope.verify_onsite(longer, SETTINGS, FIRST_BOOT)
        with self.assertRaisesRegex(Refused, "expired"):
            envelope.read_onsite(made, SETTINGS, FIRST_BOOT, NOW + datetime.timedelta(hours=25))
        with self.assertRaisesRegex(Refused, "before the envelope was made"):
            envelope.read_onsite(made, SETTINGS, FIRST_BOOT, NOW - datetime.timedelta(minutes=1))
        known = json.loads((FIXTURES / "authorization-envelope.json").read_text())
        self.assertFalse(envelope.is_onsite(known))
        self.assertTrue(contracts.errors(known, envelope.ONSITE))


class Console(unittest.TestCase):
    def test_nothing_is_preselected(self):
        state = session()
        self.assertEqual([d["role"] for d in state.derived["disks"]], ["excluded"] * 3)
        self.assertFalse(any(c["management"] for c in state.derived["network"]["interfaces"]))
        self.assertIsNone(state.plan)
        self.assertIn("selects 0", blocking(state))
        self.assertIn("exactly one management interface, not 0", blocking(state))
        self.assertIn("nothing is preselected", state.message)
        self.assertFalse(model.permitted(state)[0])

    def test_one_nvme(self):
        state = model.select_target(session(one_nvme()), NVME, NOW)
        self.assertIn("It holds 2 signature(s): a acknowledges each", state.message)
        self.assertIn("2 signature(s) not approved for destruction", blocking(state))
        state = model.acknowledge(state, NOW)
        self.assertIn("(1 of 2)", state.message)
        self.assertIn("1 signature(s) not approved", blocking(state))
        state = model.acknowledge(model.select_card(state, CARD, NOW), NOW)
        self.assertEqual(model.blocking(state), [])
        self.assertIn("every signature is acknowledged", model.acknowledge(state, NOW).message)
        self.assertEqual(state.plan["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": NVME}])
        self.assertEqual(state.plan["bound"]["excluded_disks"], [{"property": "ID_SERIAL", "value": STICK}])
        self.assertEqual(state.plan["bound"]["system_identity"], observation.identity(SEEN))
        self.assertEqual(state.plan["bound"]["management_mac"], CARD)
        state = model.confirm(state, HOST, NOW)
        self.assertEqual(state.confirmed, state.plan["digest"])
        handed = []
        model.handoff(state, one_nvme(), LATER, handed.append)
        (approved,) = handed
        disk_setup = tomllib.loads(approved.answer_text)["disk-setup"]
        self.assertEqual(disk_setup["filter"], {"ID_SERIAL": NVME})
        self.assertEqual(envelope.intent_of(approved.document), intent(), "every other field is the intent's")

    def test_two_identical_nvme_models_with_different_serials(self):
        seen = twin_nvme()
        state = chosen(session(seen), TWIN)
        self.assertEqual(model.blocking(state), [])
        self.assertEqual(state.plan["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": TWIN}])
        self.assertIn({"property": "ID_SERIAL", "value": NVME}, state.plan["bound"]["excluded_disks"])
        self.assertEqual(tomllib.loads(state.answer_text)["disk-setup"]["filter"], {"ID_SERIAL": TWIN})
        first = model.disk_by_value(state.derived, NVME)
        self.assertEqual((first["role"], first["approved_for_destruction"]), ("excluded", []))
        drawn = "\n".join(screens.render(state, screens.View(screen=4), 24, 80))
        self.assertIn("serial SYN-DISK-0001", drawn)
        self.assertIn("serial SYN-DISK-0003", drawn)
        self.assertEqual(drawn.count("SYN NVMe 512"), 2, "the same model twice: the serial tells them apart")
        self.assertIn("a acknowledge erase", drawn)
        # Another choice moves the digest and voids the confirmation.
        confirmed = model.confirm(state, HOST, NOW)
        other = chosen(confirmed, NVME)
        self.assertIsNone(other.confirmed)
        self.assertNotEqual(other.plan["digest"], state.plan["digest"])

    def test_two_disks_no_stable_identity_tells_apart_are_refused(self):
        state = session(identical_nvme())
        refused = model.select_target(state, NVME, NOW)
        self.assertIn("2 disks carry that identity: no stable identity tells them apart", refused.message)
        self.assertEqual([d["role"] for d in refused.derived["disks"]], ["excluded"] * 3)
        self.assertIsNone(refused.plan)
        self.assertRegex(blocking(refused), "observed 2 times")
        drawn = "\n".join(screens.render(state, screens.View(screen=4), 24, 80))
        self.assertEqual(drawn.count(" never"), 3, "both NVMe disks and the stick")

    def test_the_stick_and_a_removable_disk_are_never_targets(self):
        state = session()
        self.assertIn("provisioning stick", model.select_target(state, STICK, NOW).message)
        seen = copy.deepcopy(SEEN)
        (sata,) = [d for d in seen["storage"] if d["name_kernel"] == "sda"]
        sata["removable"] = True
        refused = model.select_target(session(seen), SATA, NOW)
        self.assertIn("a removable or USB disk", refused.message)
        self.assertEqual([d["role"] for d in refused.derived["disks"]], ["excluded"] * 3)
        drawn = "\n".join(screens.render(session(seen), screens.View(screen=4), 24, 80))
        self.assertEqual(drawn.count(" never"), 2, "the removable disk and the stick")

    def test_a_disk_without_stable_identity_gives_no_input(self):
        seen = copy.deepcopy(SEEN)
        (sata,) = [d for d in seen["storage"] if d["name_kernel"] == "sda"]
        sata["udev"] = {"ID_BUS": "ata"}
        state = session(seen)
        self.assertIsNone(state.derived)
        self.assertIn("cannot be installed by on-site selection", state.message)
        self.assertFalse(model.permitted(state)[0])

    def test_the_intent_is_never_changed_here(self):
        state = chosen(session())
        self.assertEqual(model.blocking(state), [])
        changed = copy.deepcopy(state.derived)
        changed["network"]["address"] = "192.0.2.11/24"
        self.assertEqual(envelope.onsite_refusals(state.context.envelope, changed, SETTINGS["deployment_profiles"]),
                         ["$.network.address: differs from the authorized intent: a change for the controller (a new "
                          "bundle), not made here"])
        request = model.request(state, "address", "192.0.2.11/24")
        self.assertEqual(request.derived, state.derived, "a request is recorded, never applied")

    def test_keeping_the_target_out_and_the_window(self):
        state = chosen(session())
        kept = model.keep_out(state, NVME, NOW)
        self.assertIsNone(kept.plan)
        self.assertEqual(model.undo(kept, NOW).plan["digest"], state.plan["digest"])
        late = model.recompute(state, state.derived, NOW + datetime.timedelta(hours=25))
        self.assertIn("expired", blocking(late))

    def test_a_signature_that_appears_is_acknowledged_again(self):
        state = model.confirm(chosen(session()), HOST, NOW)
        seen = copy.deepcopy(SEEN)
        (nvme,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
        nvme["signatures"].append({**nvme["signatures"][0], "fingerprint": "f" * 32})
        again = model.reobserve(state, seen, NOW)
        self.assertIsNone(again.confirmed)
        self.assertIn("1 signature(s) not approved", blocking(again))
        self.assertEqual(model.acknowledge(again, NOW).plan is not None, True)

    def test_the_crypt_must_carry_the_intents_salt(self):
        state = chosen(session(password_hash=answer.hash_password(PASSWORD, answer.salt(base_input()), run=FakeRun())))
        self.assertIn("credentials not ready", blocking(state))

    def test_a_known_machine_keeps_its_rules(self):
        from test_tui_model import world
        state = world()
        self.assertFalse(model.onsite(state.context))
        self.assertIn("Nothing to acknowledge", model.acknowledge(state, NOW).message)
        self.assertEqual(screens.footer(state, 4), screens.FOOTERS[4])


class OnsiteStick(Stick):
    """The stick's flow with an on-site bundle: the launcher, the console, the boot step."""

    KEYS = ["4", " ", "a", "a", "3", " ", "7", *HOST, "\r", "h", app.ESC, "q"]

    def onsite_bundle(self, made=None, name=HOST, with_crypt=True):
        made = made or authorization()
        directory = self.data / "bundle" / name
        directory.mkdir(parents=True)
        (directory / "envelope.json").write_text(json.dumps(made))
        (directory / "settings.json").write_text(json.dumps(SETTINGS))
        if with_crypt:
            (directory / media.CRYPT_FILE).write_text(crypt(made["intent"]) + "\n")
        return directory

    def test_boot_choose_install_and_no_second_install(self):
        directory = self.onsite_bundle()
        self.host.seen = one_nvme()
        _, said = self.boot_once(self.KEYS)
        self.assertIn(f"{media.MARK} bundle {HOST}: offered for on-site selection", said)
        self.assertEqual(self.host.events, ["sync", "reboot"])
        confirmed = json.loads((self.handoff() / "plan.json").read_text())
        self.assertEqual(confirmed["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": NVME}])
        self.host.events.clear()
        _, said = self.boot_once(["q"], at=LATER)
        self.assertIn(f"{media.MARK} boot-step armed: plan {confirmed['digest']}; the machine restarts into the "
                      "installer, once", said)
        self.assertEqual(stick.flag_of(self.env.read_bytes()), "install")
        self.assertEqual(tomllib.loads((self.answer / "answer.toml").read_text())["disk-setup"]["filter"],
                         {"ID_SERIAL": NVME})
        self.assertFalse((directory / media.CRYPT_FILE).exists(), "the used crypt is removed")
        self.assertIn(f"{media.MARK} bundle {HOST}: its crypt was removed", said)
        self.env.write_bytes(stick.grubenv(False))
        self.host.events.clear()
        _, said = self.boot_once(self.KEYS, at=LATER)
        self.assertIn(f"{media.MARK} bundle {HOST}: offered for on-site selection (no credential left: review only)",
                      said)
        self.assertFalse(self.handoff().exists())
        self.assertEqual(self.host.events, ["sync", "poweroff"])
        self.assert_never_said(said)

    def test_the_second_disk_is_excluded_and_its_listing_unchanged(self):
        """Two identical NVMe models: the one chosen is the only disk the answer selects; the other is excluded in the
        plan, and its listing is the same in the observation of the boot step as in the console's."""
        self.onsite_bundle()
        self.host.seen = twin_nvme()
        keys = ["4", curses.KEY_DOWN, " ", "3", " ", "7", *HOST, "\r", "h", app.ESC, "q"]
        self.boot_once(keys)
        before = json.loads((self.handoff() / "observation.json").read_text())
        plan_doc = json.loads((self.handoff() / "plan.json").read_text())
        self.assertEqual(plan_doc["bound"]["target_disks"], [{"property": "ID_SERIAL", "value": TWIN}])
        self.assertIn({"property": "ID_SERIAL", "value": NVME}, plan_doc["bound"]["excluded_disks"])
        self.boot_once(["q"], at=LATER)
        written = tomllib.loads((self.answer / "answer.toml").read_text())["disk-setup"]
        self.assertEqual(written["filter"], {"ID_SERIAL": TWIN})
        (kept,) = [d for d in before["storage"] if d["name_kernel"] == "nvme0n1"]
        (now,) = [d for d in self.host.seen["storage"] if d["name_kernel"] == "nvme0n1"]
        self.assertEqual(kept, now)

    def test_a_changed_intent_in_the_handoff_is_refused_by_the_boot_step(self):
        self.onsite_bundle()
        self.host.seen = one_nvme()
        self.boot_once(self.KEYS)
        path = self.handoff() / "input.json"
        handed = json.loads(path.read_text())
        handed["network"]["address"] = "192.0.2.11/24"
        path.write_text(json.dumps(handed))
        self.host.events.clear()
        _, said = self.boot_once(["q"], at=LATER)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        self.assertTrue(any("differs from the authorized intent" in s for s in said), said)
        self.assertIsNone(stick.flag_of(self.env.read_bytes()))

    def test_an_expired_authorization_is_refused_by_the_boot_step(self):
        self.onsite_bundle(authorization(created=NOW - datetime.timedelta(hours=1), hours=1))
        self.host.seen = one_nvme()
        self.boot_once(self.KEYS, at=NOW - datetime.timedelta(minutes=5))
        self.assertTrue(self.handoff().is_dir())
        _, said = self.boot_once(["q"], at=NOW + datetime.timedelta(minutes=1))
        self.assertTrue(any(s.startswith(f"{media.MARK} boot-step reason: ") and "expired" in s for s in said), said)
        self.assertIsNone(stick.flag_of(self.env.read_bytes()))

    def test_the_operator_picks_the_host_by_name(self):
        for name in ("syn-pve-02", "syn-pve-03"):
            other = intent()
            other["host"]["hostname"] = other["target"]["name"] = name
            self.onsite_bundle(authorization(other), name=name)
        self.bundle()  # the known machine's bundle (syn-pve-01), which names this machine
        for typed, offered in (("syn-pve-02", "syn-pve-02: offered for on-site selection"),
                               (HOST, f"{HOST}: offered"), ("", None), ("syn-pve-09", None)):
            with self.subTest(typed=typed):
                self.host.answers = (typed,)
                _, said = self.boot_once()
                self.assertIn("ask", self.host.events)
                self.assertTrue(any(s.startswith(f"{media.MARK} bundles offered: ") for s in said), said)
                if offered:
                    self.assertTrue(any(s.startswith(f"{media.MARK} bundle {offered}") for s in said), said)
                else:
                    self.assertTrue(any("review and report only" in s for s in said), said)
                self.host.events.clear()

    def test_an_on_site_bundle_holds_no_input(self):
        directory = self.onsite_bundle()
        (directory / "input.json").write_text(json.dumps(self.base))
        _, said = self.boot_once()
        self.assertIn(f"{media.MARK} bundle {HOST}: not usable: bundle {HOST}: an on-site selection's bundle holds no "
                      "input", said)


class Bundles(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-onsite-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.site = json.loads(json.dumps(SETTINGS))

    def write(self, made=None, with_crypt=None, name=HOST, label="in"):
        made = made or authorization()
        directory = self.dir / label / name
        directory.mkdir(parents=True)
        (directory / "envelope.json").write_text(json.dumps(made))
        (directory / "settings.json").write_text(json.dumps(self.site))
        (directory / stick.CRYPT_FILE).write_text((with_crypt or crypt(made["intent"])) + "\n")
        return directory

    def test_the_stick_stage_checks_and_copies_an_on_site_bundle(self):
        directory = self.write()
        self.assertEqual(stick.check_bundle(directory, self.site, LATER, FIRST_BOOT)[0], HOST)
        with self.assertRaisesRegex(Refused, "checked against the first-boot script"):
            stick.check_bundle(directory, self.site, LATER)
        (self.dir / "box").mkdir()
        tree, names = stick.data_tree(self.dir / "box", self.site, [directory], LATER, first_boot=FIRST_BOOT)
        self.assertEqual(names, [HOST])
        self.assertEqual(sorted(p.name for p in (tree / "bundle" / HOST).iterdir()),
                         ["envelope.json", "password.crypt", "settings.json"])

    def test_refusals(self):
        salted = answer.hash_password(PASSWORD, answer.salt(base_input()), run=FakeRun())
        with self.assertRaisesRegex(Refused, "not this host's root-password crypt"):
            stick.check_bundle(self.write(with_crypt=salted, label="a"), self.site, LATER, FIRST_BOOT)
        with self.assertRaisesRegex(Refused, "authorization is for host"):
            stick.check_bundle(self.write(name="b"), self.site, LATER, FIRST_BOOT)
        with self.assertRaisesRegex(Refused, "expired"):
            stick.check_bundle(self.write(name=HOST), self.site, NOW + datetime.timedelta(days=2), FIRST_BOOT)
        extra = self.dir / "in" / HOST
        (extra / "notes.txt").write_text("x")
        with self.assertRaisesRegex(Refused, "not exactly"):
            stick.check_bundle(extra, self.site, LATER, FIRST_BOOT)


class Stage(unittest.TestCase):
    """The onsite-bundle stage's two steps: nothing usable before the digest is authorized."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-onsite-stage-"))
        self.addCleanup(shutil.rmtree, self.dir)
        import yaml
        self.settings = self.dir / "settings.yaml"
        self.settings.write_text(yaml.safe_dump(SETTINGS))
        self.intent = self.dir / "intent.json"
        self.intent.write_text(json.dumps(intent()))
        self.workdir = self.dir / "work"

    def run_stage(self, *extra, env=None):
        out, err, real = io.StringIO(), io.StringIO(), answer.hash_password
        argv = ["onsite-bundle", "--settings", str(self.settings), "--intent", str(self.intent), "--workdir",
                str(self.workdir), "--decision", DECISION, *extra]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                unittest.mock.patch.dict(os.environ, env or {}, clear=False), \
                unittest.mock.patch.object(cli.plan, "utcnow", lambda: NOW), \
                unittest.mock.patch.object(cli.answer, "hash_password",
                                           lambda p, s, run=None: real(p, s, run=FakeRun())):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_two_steps(self):
        code, out, _ = self.run_stage()
        self.assertEqual(code, 0)
        self.assertIn("MAY BE ERASED  exactly one internal, non-removable disk", out)
        digest = out.split("authorization digest ")[1].split()[0]
        self.assertFalse((self.workdir / "bundle" / HOST).exists(), "nothing usable before the authorization")
        self.assertTrue((self.workdir / "onsite" / f"{HOST}-pending.json").is_file())
        code, _, err = self.run_stage("--authorized-digest", "0" * 64, env={"SYN_ROOT_PASSWORD": PASSWORD})
        self.assertEqual(code, 1)
        self.assertIn("is not this authorization's", err)
        code, _, err = self.run_stage("--authorized-digest", digest)
        self.assertEqual(code, 1)
        self.assertIn("SYN_ROOT_PASSWORD is not in the environment", err)
        code, out, err = self.run_stage("--authorized-digest", digest, env={"SYN_ROOT_PASSWORD": PASSWORD})
        self.assertEqual(code, 0, err)
        directory = self.workdir / "bundle" / HOST
        self.assertEqual(stick.check_bundle(directory, SETTINGS, LATER, FIRST_BOOT)[0], HOST)
        self.assertFalse((self.workdir / "onsite" / f"{HOST}-pending.json").exists())
        self.assertNotIn(PASSWORD, out + err)
        self.assertEqual(oct(directory.stat().st_mode & 0o777), "0o700")

    def test_a_changed_intent_between_the_steps_is_refused(self):
        _, out, _ = self.run_stage()
        digest = out.split("authorization digest ")[1].split()[0]
        changed = intent()
        changed["network"]["dns"] = "192.0.2.54"
        self.intent.write_text(json.dumps(changed))
        code, _, err = self.run_stage("--authorized-digest", digest, env={"SYN_ROOT_PASSWORD": PASSWORD})
        self.assertEqual(code, 1)
        self.assertIn("is not the one waiting", err)
        self.assertFalse((self.workdir / "bundle" / HOST).exists())

    def test_the_window_option(self):
        code, _, err = self.run_stage("--valid-hours", "73")
        self.assertEqual(code, 1)
        self.assertIn("--valid-hours: from 1 to 72", err)


if __name__ == "__main__":
    unittest.main()
