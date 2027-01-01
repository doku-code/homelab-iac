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


def holding(kinds, seen=None):
    """The one-NVMe machine whose NVMe holds signatures of these kinds (synthetic fingerprints)."""
    seen = one_nvme(seen or SEEN)
    (nvme,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
    nvme["signatures"] = [{"device": f"/dev/nvme0n1{'p' + str(i) if i else ''}", "kind": kind,
                           "fingerprint": f"{i + 1:032x}"} for i, kind in enumerate(kinds)]
    return seen


def screen_text(state, screen, rows=24, cols=80, **view):
    return "\n".join(screens.render(state, screens.View(screen=screen, **view), rows, cols))


class ExistingInstallation(unittest.TestCase):
    """Review 5559, finding 2: the approval screen names every signature kind of the target, the machine's serial and
    an existing installation; on site such a disk is confirmed with its short identity as well as the host name."""

    def test_the_approval_screen_at_80x24(self):
        for kinds, warned in ((["gpt", "pmbr", "vfat", "zfs_member"], "zfs_member"), (["lvm2_member"], "lvm2_member"),
                              (["gpt", "ext4"], None)):
            with self.subTest(kinds=kinds):
                state = chosen(session(holding(kinds)))
                self.assertEqual(model.blocking(state), [])
                shown = screen_text(state, 7)
                self.assertIn("holds: " + ", ".join(sorted(kinds)), shown)
                self.assertIn(f"serial {SEEN['identity']['system']['serial']}", shown)
                self.assertNotIn("PgUp/PgDn", shown, "the prompt is in view at 80x24")
                self.assertIn("   > _", shown)
                if warned:
                    self.assertIn(f"! THIS DISK HOLDS AN EXISTING INSTALLATION ({warned})", shown)
                    self.assertIn(f"the disk's short identity {model.short_identity(model.disk_by_value(state.derived, NVME))}",
                                  shown)
                else:
                    self.assertNotIn("EXISTING INSTALLATION", shown)
                    self.assertIn("Type the host name to confirm", shown)
                self.assertTrue(all(len(line) == 80 for line in shown.split("\n")))

    def test_such_a_disk_needs_its_short_identity_typed(self):
        state = chosen(session(holding(["gpt", "lvm2_member"])))
        short = model.short_identity(model.disk_by_value(state.derived, NVME))
        self.assertEqual(len(short), model.SHORT_IDENTITY)
        self.assertEqual(model.confirmation_text(state), f"{HOST} {short}")
        self.assertIsNone(model.confirm(state, HOST, NOW).confirmed)
        self.assertIn("the host name and the disk's short identity", model.confirm(state, HOST, NOW).message)
        self.assertIsNone(model.confirm(state, f"{HOST} XXXXXX", NOW).confirmed)
        self.assertEqual(model.confirm(state, f"{HOST} {short}", NOW).confirmed, state.plan["digest"])
        plain = chosen(session(holding(["gpt", "ext4"])))
        self.assertEqual(model.confirm(plain, HOST, NOW).confirmed, plain.plan["digest"])

    def test_a_known_machine_types_the_host_name_only(self):
        from test_tui_model import world
        state = world()
        self.assertFalse(model.onsite(state.context))
        self.assertEqual(model.confirmation_text(state), state.derived["host"]["hostname"])

    def test_the_typed_keys_reach_the_confirmation(self):
        state = chosen(session(holding(["zfs_member"])))
        short = model.short_identity(model.disk_by_value(state.derived, NVME))
        view = screens.View(screen=7)
        env = type("Env", (), {"clock": staticmethod(lambda: NOW), "void": staticmethod(lambda: None)})()
        for key in f"{HOST} {short}":
            state, view, _ = app.handle(state, view, key, env)
        state, view, _ = app.handle(state, view, "\r", env)
        self.assertEqual(state.confirmed, state.plan["digest"])


class Minors(unittest.TestCase):
    """Review 5559's minors and the tests it found missing."""

    def test_the_disk_list_follows_the_cursor_at_80x24(self):
        seen = one_nvme()
        (nvme,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
        for n in range(1, 7):
            extra = copy.deepcopy(nvme)
            extra["name_kernel"] = f"nvme{n}n1"
            extra["signatures"] = []
            extra["udev"].update(ID_SERIAL=f"SYN_NVMe_512_SYN-DISK-01{n:02d}", ID_SERIAL_SHORT=f"SYN-DISK-01{n:02d}",
                                 ID_WWN=f"eui.00000000000001{n:02d}", ID_PATH=f"pci-0000:0{n}:00.0-nvme-1")
            seen["storage"].append(extra)
        state = session(seen)
        last = len(state.derived["disks"]) - 1
        shown = screen_text(state, 4, cursor=last)
        (marked,) = [line for line in shown.split("\n") if line.startswith(" > ")]
        self.assertIn(screens.observed_name(state, state.derived["disks"][last]), marked)
        self.assertIn("PgUp/PgDn", shown)
        # review 5565, M5: PgDn from the first disk reaches the end of the body, and PgUp climbs back from the line
        # shown; moving the cursor follows it again
        env = type("Env", (), {"clock": staticmethod(lambda: NOW), "void": staticmethod(lambda: None)})()
        body = screens.body_lines(state, screens.View(screen=4))
        view = screens.View(screen=4)
        for _ in range(len(body)):
            state, view, _ = app.handle(state, view, curses.KEY_NPAGE, env)
        self.assertIn(body[-1].strip(), "\n".join(screens.render(state, view, 24, 80)))
        _, height, top = screens.layout(state, view, 24, 80)
        self.assertEqual(top, len(body) - (height - 1))  # the last shown line is the scroll note
        state, up, _ = app.handle(state, view, curses.KEY_PPAGE, env)
        self.assertEqual(screens.layout(state, up, 24, 80)[2], max(0, top - (24 - 10)))
        state, moved, _ = app.handle(state, up, curses.KEY_DOWN, env)
        self.assertTrue(moved.follow)

    def test_no_card_chosen_matches_no_card_without_a_mac(self):
        seen = copy.deepcopy(SEEN)
        wired = next(c for c in seen["network"] if not c["wireless"])
        wired["mac_permanent"] = wired["mac_current"] = None
        cards = observation.interfaces(seen, None)
        self.assertFalse(any(c["management"] for c in cards))

    def test_a_usb_disk_not_removable_and_a_disk_of_unknown_removability_are_never_targets(self):
        for field, value, word in (("kind", "usb", "USB"), ("removable", None, "removab")):
            with self.subTest(field=field):
                seen = one_nvme()
                (nvme,) = [d for d in seen["storage"] if d["name_kernel"] == "nvme0n1"]
                nvme[field] = value
                if field == "kind":
                    nvme["removable"] = False
                state = model.select_target(session(seen), NVME, NOW)
                self.assertIsNone(state.plan)
                self.assertIn(word, state.message)
                self.assertFalse(any(d["role"] == "target" for d in state.derived["disks"]))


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
        self.other_onsite("syn-pve-02")  # another host's on-site bundle still on the stick (review 5565, scenario c)
        self.host.answers = ("syn-pve-02",)
        _, said = self.boot_once(self.KEYS, at=LATER)
        # used/ names this machine: no bundle at all, on-site or known (#1236 review 5559, finding 1, scenario c)
        self.assertTrue(any(line.startswith(f"{media.MARK} bundles: this machine was installed from this stick "
                                            "already (used/") for line in said), said)
        self.assertFalse(any(": offered" in line for line in said), said)
        self.assertNotIn("ask", self.host.events)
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

    def other_onsite(self, name):
        other = intent()
        other["host"]["hostname"] = other["target"]["name"] = name
        return self.onsite_bundle(authorization(other), name=name)

    def test_the_operator_picks_the_host_by_name(self):
        """Several on-site bundles and none naming this machine: the operator types the host name; anything else is
        review only."""
        self.onsite_bundle()
        self.other_onsite("syn-pve-02")
        for typed, offered in (("syn-pve-02", "syn-pve-02: offered for on-site selection"),
                               (HOST, f"{HOST}: offered for on-site selection"), ("", None), ("syn-pve-09", None)):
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

    def test_a_known_machine_is_never_offered_an_on_site_bundle(self):
        """A bundle whose input names this machine: its bundle alone, without a question (review 5559, finding 1,
        scenario a); the same when that bundle is not usable: review only, never an on-site one (scenario b)."""
        self.other_onsite("syn-pve-02")
        known = self.bundle()  # syn-pve-01's input names this machine
        self.host.answers = ("syn-pve-02",)
        _, said = self.boot_once()
        self.assertNotIn("ask", self.host.events)
        self.assertIn(f"{media.MARK} bundles: {HOST} names this machine: no on-site bundle is offered to it", said)
        self.assertIn(f"{media.MARK} bundle {HOST}: offered", said)
        self.host.events.clear()
        (known / "settings.json").write_text("{not json")
        _, said = self.boot_once()
        self.assertNotIn("ask", self.host.events)
        self.assertIn(f"{media.MARK} bundles: {HOST} is not usable: review and report only", said)
        self.assertFalse(any("offered for on-site selection" in s for s in said), said)

    def test_an_on_site_handoff_booted_on_another_machine_is_refused(self):
        self.onsite_bundle()
        self.host.seen = one_nvme()
        self.boot_once(self.KEYS)
        other = copy.deepcopy(self.host.seen)
        other["identity"]["system"]["serial"] = "SYN-OTHER-0009"
        other["identity"]["system"]["uuid"] = "00000000-0000-4000-8000-000000000999"
        self.host.seen = other
        _, said = self.boot_once(["q"], at=LATER)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        self.assertIsNone(stick.flag_of(self.env.read_bytes()))
        self.assertFalse((self.data / "bundle" / HOST / media.CRYPT_FILE).exists(), "its crypt is removed")

    def test_an_unreadable_on_site_handoff_drops_every_on_site_crypt(self):
        """Which on-site bundle an unreadable handoff came from is unknown: every on-site crypt goes (review 5559)."""
        self.onsite_bundle()
        second = self.other_onsite("syn-pve-02")
        self.host.seen = one_nvme()
        self.host.answers = (HOST,)  # two on-site bundles: the host name is asked for
        self.boot_once(self.KEYS)
        self.assertTrue(self.handoff().is_dir())
        (self.handoff() / "input.json").write_text("{not json")
        _, said = self.boot_once(["q"], at=LATER)
        self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
        self.assertFalse((self.data / "bundle" / HOST / media.CRYPT_FILE).exists())
        self.assertFalse((second / media.CRYPT_FILE).exists())

    def test_a_removable_or_usb_target_in_a_handoff_is_refused_by_the_boot_step(self):
        for field, value in (("removable", True), ("kind", "usb")):
            with self.subTest(field=field):
                self.onsite_bundle()
                self.host.seen = one_nvme()
                self.boot_once(self.KEYS)
                path = self.handoff() / "input.json"
                handed = json.loads(path.read_text())
                (target,) = [d for d in handed["disks"] if d["role"] == "target"]
                target[field] = value
                path.write_text(json.dumps(handed))
                _, said = self.boot_once(["q"], at=LATER)
                self.assertIn(f"{media.MARK} boot-step refused: nothing was armed and no disk was written", said)
                self.assertIsNone(stick.flag_of(self.env.read_bytes()))
                shutil.rmtree(self.data / "bundle")
                for kept in ("refused", "used"):
                    shutil.rmtree(self.data / kept, ignore_errors=True)

    def test_an_expired_authorization_is_reported_and_refused_and_its_crypt_stays(self):
        """Review 5565, M3: a clock that runs ahead must not cost the next machines their crypts."""
        made = authorization(created=NOW - datetime.timedelta(hours=2), hours=1)
        directory = self.onsite_bundle(made)
        _, said = self.boot_once()
        self.assertTrue((directory / media.CRYPT_FILE).exists(), "the crypt stays")
        self.assertIn(f"{media.MARK} bundle {HOST}: its authorization expired at {made['expires']} by this clock: not "
                      "offered (the crypt stays on the stick)", said)
        (directory / media.CRYPT_FILE).unlink()
        _, said = self.boot_once()
        self.assertIn(f"{media.MARK} bundle {HOST}: its authorization expired at {made['expires']} by this clock: not "
                      "offered (it holds no crypt)", said)
        self.assertIn(f"{media.MARK} bundles: none names this machine: review and report only", said)

    def test_an_unreadable_input_blocks_every_on_site_bundle(self):
        """Review 5565, M1: a bundle whose input.json cannot be read may name this machine."""
        self.onsite_bundle()
        known = self.bundle(name="syn-pve-05")
        (known / "input.json").write_text("{not json")
        _, said = self.boot_once()
        self.assertIn(f"{media.MARK} bundles: the input of syn-pve-05 cannot be read, so it may name this machine: no "
                      "on-site bundle is offered", said)
        self.assertFalse(any("offered for on-site selection" in line for line in said), said)

    def test_one_matching_value_of_the_identity_blocks(self):
        """Review 5565, M2: the same serial with another UUID (and the other way round) is still a known machine, for a
        bundle's input and for a used/ handoff."""
        system = SEEN["identity"]["system"]
        for kept in ("system_serial", "system_uuid"):
            with self.subTest(kept=kept):
                shutil.rmtree(self.data / "bundle", ignore_errors=True)
                shutil.rmtree(self.data / "used", ignore_errors=True)
                self.onsite_bundle()
                base = copy.deepcopy(self.base)
                base["host"]["hostname"] = "syn-pve-05"
                base["target"]["identity"] = {"system_serial": "SYN-OTHER-0009",
                                              "system_uuid": "00000000-0000-4000-8000-000000000999"}
                base["target"]["identity"][kept] = system["serial" if kept == "system_serial" else "uuid"]
                (self.data / "bundle" / "syn-pve-05").mkdir(parents=True)
                (self.data / "bundle" / "syn-pve-05" / "input.json").write_text(json.dumps(base))
                _, said = self.boot_once()
                self.assertIn(f"{media.MARK} bundles: syn-pve-05 names this machine: no on-site bundle is offered to "
                              "it", said)
                self.assertFalse(any("offered for on-site selection" in line for line in said), said)
                shutil.rmtree(self.data / "bundle" / "syn-pve-05")
                used = self.data / "used" / "20270101T000000Z-syn-pve-05"
                used.mkdir(parents=True)
                (used / "input.json").write_text(json.dumps(base))
                _, said = self.boot_once()
                self.assertTrue(any("this machine was installed from this stick already (used/" in line
                                    for line in said), said)

    def test_a_known_machine_whose_identity_changed_form_blocks(self):
        """#1294 review 5612, finding 1, both directions through offered(): a machine installed once whose firmware now
        shows placeholders (its input named it by its serial) is still known by its card; a machine whose input names
        it by its components, now with a usable serial, is still known by a memory module's serial. A machine sharing
        nothing is not."""
        placeholders = copy.deepcopy(one_nvme())
        placeholders["identity"]["system"].update(serial="Default string", uuid=None)
        by_components = {"wired_macs": ["00:00:5e:00:53:41"], "memory_serials": [SEEN["memory"]["modules"][0]["serial"]],
                         "disk_serials": []}
        for seen, identity, cards, known in ((placeholders, {"system_serial": "SYN-OLD-0001"}, None, True),
                                             (one_nvme(), by_components, "02:00:00:00:99:01", True),
                                             (one_nvme(), dict(by_components, memory_serials=["SYN-DIMM-0999"]),
                                              "02:00:00:00:99:01", False)):
            with self.subTest(identity=identity, known=known):
                shutil.rmtree(self.data / "bundle", ignore_errors=True)
                self.onsite_bundle()
                self.host.seen = seen
                base = copy.deepcopy(self.base)
                base["host"]["hostname"] = "syn-pve-05"
                base["target"]["identity"] = identity
                if cards:
                    for card in base["network"]["interfaces"]:
                        card["mac"] = cards
                (self.data / "bundle" / "syn-pve-05").mkdir(parents=True)
                (self.data / "bundle" / "syn-pve-05" / "input.json").write_text(json.dumps(base))
                _, said = self.boot_once()
                blocked = f"{media.MARK} bundles: syn-pve-05 names this machine: no on-site bundle is offered to it"
                self.assertEqual(blocked in said, known, said)

    def test_the_inputs_observation_digest_is_a_kept_reading(self):
        self.onsite_bundle()
        self.host.seen = one_nvme()
        wired = next(c for c in self.host.seen["network"] if not c["wireless"])
        wired["link"].update(carrier=None, speed_mbps=None, state="down")  # only the console's reading has the link
        self.host.links = {wired["name_kernel"]: {"carrier": True, "speed_mbps": 1000, "before": "down"}}
        self.boot_once(self.KEYS)
        handed = json.loads((self.handoff() / "input.json").read_text())
        kept = {observation.digest(json.loads(p.read_text())) for p in (self.data / "observations").iterdir()}
        self.assertIn(handed["source"]["observation"]["sha256"], kept)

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
