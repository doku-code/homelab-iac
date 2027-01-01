"""The first security review of the terminal interface (#1235, comment 5326; the lead's decisions, comment 5327): each
finding's scenario, which passed before its fix and is refused now.

Synthetic fixtures only; no terminal except where a finding is about one.
"""
import copy
import curses
import json
import dataclasses
import datetime
import shutil
import stat
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import Refused, envelope, iso  # noqa: E402
from doku_proxmox_bootstrap.tui import app, model, screens  # noqa: E402
from test_envelope import base_plan  # noqa: E402
from test_generator import NOW  # noqa: E402
from test_tui_model import LATER, SEEN, base_input, second_card, world  # noqa: E402
from test_tui_screens import env, keys  # noqa: E402

NAME = "syn-pve-01"


def attached(seen=SEEN):
    """The observation with one more disk: a disk attached after the confirmation."""
    seen = copy.deepcopy(seen)
    extra = copy.deepcopy(seen["storage"][1])
    extra.update(name_kernel="sdc", udev={"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0009"})
    seen["storage"].append(extra)
    return seen


def unlinked(seen=SEEN):
    """The observation with the management card's link lost."""
    seen = copy.deepcopy(seen)
    seen["network"][0]["link"].update(carrier=False, state="down", speed_mbps=None)
    return seen


class Recorder:
    """An environment whose observation the test sets, counting deliveries and voids."""

    def __init__(self):
        self.seen, self.delivered, self.voided = copy.deepcopy(SEEN), [], 0

    def environment(self):
        def void():
            self.voided += 1
        return app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(self.seen),
                               deliver=lambda approved: self.delivered.append(approved) or "the test", void=void)


def confirmed(recorder):
    session, view = keys(world(), ["7", *NAME, "\r"], recorder.environment())
    assert session.confirmed, session.message
    return session, view


def screen7(session):
    return "\n".join(screens.render(session, screens.View(screen=7), 24, 80))


class Finding1(unittest.TestCase):
    """A confirmation survives no hardware difference and no refused handoff."""

    def test_a_disk_attached_then_detached(self):
        recorder = Recorder()
        session, view = confirmed(recorder)
        session, view = keys(session, [app.ESC, "1"], recorder.environment(), view)
        recorder.seen = attached()
        session, view = keys(session, ["r"], recorder.environment(), view)
        self.assertIsNone(session.confirmed, session.message)
        self.assertIn("storage differ", session.message)
        self.assertNotIn("CONFIRMED", screen7(session))
        recorder.seen = copy.deepcopy(SEEN)
        session, view = keys(session, ["r", "7", "h"], recorder.environment(), view)
        self.assertIsNone(session.confirmed)
        self.assertEqual(recorder.delivered, [], "the name must be typed again")
        self.assertEqual(recorder.voided, 1)
        self.assertEqual(view.typing, "h", "before a new confirmation, h is a letter of the host name")

    def test_a_refused_handoff_voids(self):
        recorder = Recorder()
        session, view = confirmed(recorder)
        recorder.seen = attached()
        session, view = keys(session, ["h"], recorder.environment(), view)
        self.assertIn("handoff refused", session.message)
        self.assertIn("differ from what was confirmed", session.message)
        self.assertIsNone(session.confirmed)
        recorder.seen = copy.deepcopy(SEEN)
        session, view = keys(session, ["h"], recorder.environment(), view)
        self.assertEqual(recorder.delivered, [], "a second h after the hardware reads as before delivers nothing")
        self.assertEqual(recorder.voided, 1)
        session, view = keys(session, [app.BACKSPACE[0], *NAME, "\r", "h"], recorder.environment(), view)
        self.assertEqual(len(recorder.delivered), 1, "typed again, it hands off")

    def test_a_card_added_or_the_link_lost(self):
        for name, fresh in (("a card added", second_card(SEEN)), ("the link lost", unlinked())):
            with self.subTest(name):
                recorder = Recorder()
                session, view = confirmed(recorder)
                session, view = keys(session, [app.ESC, "1"], recorder.environment(), view)
                recorder.seen = fresh
                session, _ = keys(session, ["r"], recorder.environment(), view)
                self.assertIsNone(session.confirmed, session.message)
                self.assertIn("network differ", session.message)
                self.assertEqual(recorder.voided, 1)
        lost = model.reobserve(world(), unlinked(), LATER)
        self.assertIn("has no link", " | ".join(model.blocking(lost)), "a management card without a link blocks")

    def test_the_handoff_refuses_a_card_the_rules_do_not_see(self):
        """Without the comparison, a card added passes every rule: the handoff compares what was confirmed."""
        session = model.confirm(world(), NAME)
        with self.assertRaisesRegex(Refused, "network differ from what was confirmed"):
            model.handoff(session, second_card(SEEN), LATER, lambda approved: None)

    def test_no_confirmed_state_while_not_permitted(self):
        session = model.confirm(world(), NAME)
        blocked = model.recompute(session, session.derived, NOW + datetime.timedelta(days=2))  # the envelope has expired
        self.assertTrue(model.blocking(blocked))
        self.assertIsNone(blocked.confirmed)
        forged = dataclasses.replace(blocked, confirmed=session.confirmed)  # a state no rule makes
        self.assertNotIn("CONFIRMED", screen7(forged), "the drawing checks the permission as well")


class Finding4(unittest.TestCase):
    """The envelope carries the authorized base plan's digest; the console makes that plan again and compares."""

    def test_a_changed_profile_or_pin_under_the_same_name(self):
        context = world().context
        self.assertEqual(context.envelope["base_plan"]["digest"][:12], base_plan_digest(context)[:12])
        changes = {"the profile's content": lambda s: s["deployment_profiles"]["single-zfs"]["zfs"].update(
                       compress="zstd"),
                   "the reboot mode": lambda s: s["deployment_profiles"]["single-zfs"].update(reboot_mode="reboot"),
                   "an ISO pin": lambda s: s["iso"].update(sha256="e" * 64)}
        for name, change in changes.items():
            with self.subTest(name):
                settings = copy.deepcopy(context.settings)
                change(settings)
                session = model.start(dataclasses.replace(context, settings=settings), SEEN, NOW)
                self.assertIn("is not the plan authorized", " | ".join(model.blocking(session)))
                self.assertIsNone(model.confirm(session, NAME).confirmed)
                self.assertFalse(model.permitted(session)[0])

    def test_the_schema_requires_it(self):
        made = copy.deepcopy(world().context.envelope)
        del made["base_plan"]
        made["digest"] = envelope.envelope_digest(made)
        with self.assertRaisesRegex(Refused, "base_plan"):
            envelope.verify(made, world().context.base)


def base_plan_digest(context):
    return base_plan(context.base, context.settings)["digest"]


class Finding2(unittest.TestCase):
    """The handoff directory exists only complete and only for the confirmation in force."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-proxmox-bootstrap-handoff-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.handoff = model.FileHandoff(self.dir / "handoff")

    def deliver(self, session):
        return model.handoff(session, copy.deepcopy(SEEN), LATER, self.handoff)

    def test_a_voided_confirmation_clears_it(self):
        environment = app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(SEEN), deliver=self.handoff,
                                      void=self.handoff.clear)
        session, view = keys(world(), ["7", *NAME, "\r", "h"], environment)
        self.assertEqual(sorted(p.name for p in (self.dir / "handoff").iterdir()), sorted(model.FileHandoff.FILES))
        session, view = keys(session, [app.ESC, "4", curses.KEY_DOWN, " "], environment, view)
        self.assertIsNone(session.confirmed)
        self.assertFalse((self.dir / "handoff").exists(), "another disk chosen: the old handoff is gone")

    def test_a_failure_midway_leaves_nothing(self):
        session = model.confirm(world(), NAME)
        self.deliver(session)
        calls = []

        def failing(path, data, mode=0o600):
            calls.append(path.name)
            if len(calls) == 3:
                raise OSError("disk full")
            return iso.write_private(path, data, mode)
        with unittest.mock.patch.object(iso, "write_private", failing), \
                self.assertRaisesRegex(Refused, "could not be written .*: nothing was handed off"):
            self.deliver(session)
        self.assertEqual(list(self.dir.iterdir()), [], "neither the old set, nor a mixed one, nor a partial")

    def test_it_appears_by_one_rename_complete(self):
        """Before the rename no handoff directory exists; at it, the sibling holds every file, complete."""
        session, renames = model.confirm(world(), NAME), []
        real = Path.rename

        def rename(source, target):
            renames.append((Path(target).name, sorted(p.name for p in Path(source).iterdir()),
                            (self.dir / "handoff").exists()))
            return real(source, target)
        with unittest.mock.patch.object(Path, "rename", rename):
            self.deliver(session)
        self.assertEqual(renames, [("handoff", sorted(model.FileHandoff.FILES), False)])

    def test_complete_and_private(self):
        self.deliver(model.confirm(world(), NAME))
        out = self.dir / "handoff"
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)
        self.assertEqual(sorted(p.name for p in out.iterdir()), sorted(model.FileHandoff.FILES))
        self.assertEqual([p.name for p in self.dir.iterdir()], ["handoff"], "no partial left beside it")

    def test_clear_removes_a_link_without_following_it(self):
        kept = self.dir / "kept"
        kept.mkdir()
        (kept / "file").write_text("x")
        (self.dir / "handoff").symlink_to(kept)
        self.handoff.clear()
        self.assertFalse((self.dir / "handoff").exists() or (self.dir / "handoff").is_symlink())
        self.assertTrue((kept / "file").exists())


class Finding3(unittest.TestCase):
    """Below the minimum size nothing is drawn, and every key but q is ignored."""

    def test_keys_on_a_too_small_terminal(self):
        for rows, cols in ((23, 80), (24, 79), (10, 40)):
            with self.subTest(size=(rows, cols)):
                recorder = Recorder()
                session, view = world(), screens.View()
                for key in ["7", *NAME, "\r", "h", "4", " ", "c", "u"]:
                    after, view_after, done = app.handle(session, view, key, recorder.environment(), rows, cols)
                    self.assertIs(after, session)
                    self.assertEqual(view_after, view)
                    self.assertFalse(done)
                self.assertEqual(recorder.delivered, [])
                self.assertTrue(app.handle(session, view, "q", recorder.environment(), rows, cols)[2])

    def test_the_minimum_itself_acts(self):
        session, view, _ = app.handle(world(), screens.View(), "7", env(), screens.MIN_ROWS, screens.MIN_COLS)
        self.assertEqual(view.screen, 7)


class Finding6And8(unittest.TestCase):
    """The stick: compared by identity and size only; recognised by the observed disk, whatever identity named it."""

    def stick_of(self, seen):
        (found,) = [d for d in seen["storage"] if d["kind"] == "usb"]
        return found

    def test_the_stick_rewritten(self):
        seen = copy.deepcopy(SEEN)
        self.stick_of(seen)["signatures"] = [{"device": "/dev/sdb", "fingerprint": "b" * 32, "kind": "vfat"}]
        self.assertEqual([r for r in model.blocking(model.reobserve(world(), seen, LATER)) if "hardware" in r], [],
                         "new file systems on the stick are not a difference of the machine")
        self.stick_of(seen)["size_bytes"] += 512
        self.assertIn("the stick's size changed", " | ".join(model.blocking(model.reobserve(world(), seen, LATER))))

    def test_other_disks_are_still_compared_whole(self):
        seen = copy.deepcopy(SEEN)
        seen["storage"][1]["signatures"] = [{"device": "/dev/sda", "fingerprint": "b" * 32, "kind": "vfat"}]
        self.assertIn("its size or signatures changed", " | ".join(model.blocking(model.reobserve(world(), seen,
                                                                                                    LATER))))

    def seen_with_short_serial(self):
        seen = copy.deepcopy(SEEN)
        self.stick_of(seen)["udev"]["ID_SERIAL_SHORT"] = "SYN-STICK-0001"
        return seen

    def test_named_by_an_identity_the_input_does_not_list(self):
        seen = self.seen_with_short_serial()
        session = model.start(dataclasses.replace(world().context, stick="SYN-STICK-0001"), seen, NOW)
        stick_value = self.stick_of(SEEN)["udev"]["ID_SERIAL"]
        self.assertIn("provisioning stick: never a target", model.select_target(session, stick_value, NOW).message)
        forged = copy.deepcopy(session.derived)
        for disk in forged["disks"]:
            disk["role"] = "target" if stick_value in disk["udev"].values() else "excluded"
        self.assertIn("the provisioning stick is the target", model.agreement(forged, seen, session.context))

    def test_two_disks_match_the_stick(self):
        """R9: --stick matching two observed disks identifies none, and nothing is permitted."""
        seen = copy.deepcopy(SEEN)
        seen["storage"][1]["udev"]["ID_WWN"] = "syn.stick.twin"
        self.stick_of(seen)["udev"]["ID_WWN"] = "syn.stick.twin"
        session = model.start(dataclasses.replace(world().context, stick="syn.stick.twin"), seen, NOW)
        self.assertIn("the provisioning stick is not identified", " | ".join(model.blocking(session)))
        self.assertFalse(model.permitted(session, confirmation=False)[0])


class Finding7(unittest.TestCase):
    """A person at a terminal: no keys piped in, no spinning on a terminal that has gone."""

    class Stream:
        def __init__(self, tty):
            self.tty = tty

        def isatty(self):
            return self.tty

    def test_refused_without_a_terminal(self):
        for stdin, stdout in ((False, True), (True, False), (False, False)):
            with self.subTest(stdin=stdin, stdout=stdout), unittest.mock.patch.object(app.curses, "wrapper") as wrap:
                with self.assertRaisesRegex(Refused, "needs a terminal"):
                    app.main(world(), env(), stdin=self.Stream(stdin), stdout=self.Stream(stdout))
                wrap.assert_not_called()

    def test_a_terminal_that_has_gone(self):
        class Gone:
            reads = 0

            def getmaxyx(self):
                return 24, 80

            def keypad(self, flag):
                pass

            erase = refresh = lambda self: None

            def addstr(self, *args):
                pass

            def get_wch(self):
                Gone.reads += 1
                if Gone.reads > 2 * app.NO_INPUT:
                    raise AssertionError("the loop spins on a terminal that has gone")
                raise curses.error("no input")
        with unittest.mock.patch.object(app.curses, "curs_set", lambda n: None), \
                self.assertRaisesRegex(Refused, "no more input"):
            app.run(Gone(), world(), env())
        self.assertEqual(Gone.reads, app.NO_INPUT)

    def test_a_locale_not_installed(self):
        def broken(category, value):
            raise app.locale.Error("unsupported locale setting")
        with unittest.mock.patch.object(app.locale, "setlocale", broken), \
                unittest.mock.patch.object(app.curses, "wrapper") as wrap, \
                self.assertRaisesRegex(Refused, "locale is not installed"):
            app.main(world(), env(), stdin=self.Stream(True), stdout=self.Stream(True))
        wrap.assert_not_called()


class Finding9(unittest.TestCase):
    """Refusals at each boundary, never a traceback."""

    def test_an_impossible_date(self):
        context = world().context
        for name in ("created", "expires"):
            with self.subTest(name):
                made = copy.deepcopy(context.envelope)
                made[name] = "2026-13-01T00:00:00Z"
                made["digest"] = envelope.envelope_digest(made)
                with self.assertRaisesRegex(Refused, f"envelope's {name}: .* is not a time"):
                    envelope.verify(made, context.base)
                with self.assertRaisesRegex(Refused, "is not a time"):
                    envelope.window(made, NOW)
                session = model.start(dataclasses.replace(context, envelope=made), SEEN, NOW)
                self.assertIn("not usable", session.message)
                self.assertFalse(model.permitted(session)[0])

    def test_the_collector_times_out_or_writes_no_json(self):
        import subprocess
        from doku_proxmox_bootstrap import cli

        class Args:
            collect, observation = True, None

        def timeout(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, 1)

        def garbage(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 0, stdout="not json", stderr="")
        for run, needle in ((timeout, "did not finish"), (garbage, "not a JSON document")):
            with self.subTest(needle), self.assertRaisesRegex(Refused, needle):
                cli.observer(Args(), run)()

    def test_the_report_or_the_handoff_cannot_be_written(self):
        environment = app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(SEEN),
                                      deliver=lambda approved: None, report_path=Path("/nonexistent/dir/report.txt"))
        session, _ = keys(world(), ["6", "w"], environment)
        self.assertIn("could not be written", session.message)

        def failing(approved):
            raise Refused("the handoff could not be written (No space left on device): nothing was handed off")
        environment = app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(SEEN), deliver=failing)
        session, _ = keys(world(), ["7", *NAME, "\r", "h"], environment)
        self.assertIn("could not be written", session.message)
        self.assertIsNone(session.confirmed, "a refused handoff voids the confirmation")

    def test_space_without_a_card(self):
        session = dataclasses.replace(world(), seen={**SEEN, "network": []})
        after, _ = keys(session, ["3", " "])
        self.assertIn("No card was observed", after.message)


class Finding10(unittest.TestCase):
    """One character, one column: nothing but printable ASCII is drawn."""

    def test_wide_and_bidirectional_characters(self):
        for model_name in ("\u5bbd" * 30 + " disk", "SYN \u202eKCITS SIHT\u202c", "caf\u00e9 \u200b"):
            with self.subTest(model_name):
                seen = copy.deepcopy(SEEN)
                seen["storage"][1]["model"] = model_name
                session = model.start(world().context, seen, NOW)
                for screen in range(1, 8):
                    for rows, cols in ((24, 80), (43, 132)):
                        lines = screens.render(session, screens.View(screen=screen), rows, cols)
                        self.assertEqual(len(lines), rows)
                        for line in lines:
                            self.assertEqual(len(line), cols)
                            self.assertTrue(all(" " <= c <= "~" for c in line), repr(line))
                first = "\n".join(screens.render(session, screens.View(screen=1), 24, 80))
                self.assertIn("THIS STICK", first)


class ReviewerTests(unittest.TestCase):
    """The tests the lead asked for besides the findings' (comment 5327): R4, R5."""

    def test_r4_identity_twice_added_removed_key_case_variant(self):
        session = world()
        base, made = session.context.base, session.context.envelope
        seen = copy.deepcopy(SEEN)
        seen["storage"][0]["udev"]["ID_WWN"] = seen["storage"][1]["udev"]["ID_SERIAL"]  # the SATA identity twice
        self.assertIn("observed 2 times", " | ".join(model.agreement(base, seen, session.context)))
        added = copy.deepcopy(base)
        added["disks"][1]["udev"]["ID_WWN"] = "syn.added"
        removed = copy.deepcopy(base)
        del removed["disks"][1]["udev"]["ID_SERIAL_SHORT"]
        variant = copy.deepcopy(base)
        variant["disks"][1]["udev"]["ID_SERIAL"] = variant["disks"][1]["udev"]["ID_SERIAL"].lower()
        host = copy.deepcopy(base)
        host["host"]["hostname"] = host["host"]["hostname"] + "x"
        for name, derived, path in (("an added key", added, "$.disks[1].udev.ID_WWN"),
                                    ("a removed key", removed, "$.disks[1].udev.ID_SERIAL_SHORT"),
                                    ("a case variant", variant, "$.disks[1].udev.ID_SERIAL"),
                                    ("another host name", host, "$.host.hostname")):
            with self.subTest(name):
                reasons = envelope.derived_refusals(made, base, derived)
                self.assertTrue(any(r.startswith(path) and "a change for the controller" in r for r in reasons),
                                reasons)

    def test_r5_a_kept_disk_with_a_conflicting_signature(self):
        """The console's own deployment_input.check: a producer that let it through would not make it plannable."""
        seen = copy.deepcopy(SEEN)
        seen["storage"][0]["signatures"].append({"device": "/dev/nvme0n1p2", "fingerprint": "c" * 32,
                                                 "kind": "zfs_member"})
        base = base_input(seen)
        with unittest.mock.patch.object(envelope, "meaning", lambda document, profile: []):
            context = world(seen=seen, base=base).context
        session = model.start(context, seen, NOW)
        moved = model.select_target(session, "SYN_SATA_1000_SYN-DISK-0002", NOW)
        self.assertIn("zfs_member", " | ".join(model.blocking(moved)))
        self.assertIsNone(moved.plan)
        self.assertFalse(model.permitted(moved, confirmation=False)[0])


CLI_CHILD = r"""
import sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
from doku_proxmox_bootstrap import cli, plan
from test_generator import NOW
plan.utcnow = lambda: NOW
sys.exit(cli.main(sys.argv[3:]))
"""


class Review2(unittest.TestCase):
    """The second review (#1235, comment 5346, the lead's decisions at its end): N1 to N4 and the run loop's size."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-proxmox-bootstrap-review2-"))
        self.addCleanup(shutil.rmtree, self.dir)

    def test_n1_a_refused_start_leaves_no_handoff(self):
        from test_tui_cli import Entry
        entry = Entry("setUp")
        entry.setUp()
        self.addCleanup(entry.doCleanups)
        code, _, err = entry.tui(["7", *NAME, "\r", "h", app.ESC, "q"])
        self.assertTrue((entry.out / "handoff" / "answer.toml").exists(), err)
        for name, spoil in (("answer", 'root-password-hashed = "not a crypt"\n'), ("observation", "{}"),
                            ("input", "not json"), ("settings", "{}")):
            with self.subTest(refused=name):
                good = entry.paths[name].read_text()
                code, _, err = entry.tui(["7", *NAME, "\r", "h", app.ESC, "q"])
                self.assertTrue((entry.out / "handoff").exists(), err)
                entry.paths[name].write_text(spoil)
                code, _, err = entry.tui(["q"])
                entry.paths[name].write_text(good)
                self.assertEqual(code, 1, err)
                self.assertFalse((entry.out / "handoff").exists(), f"refused on its {name}: the old handoff is gone")
        with unittest.mock.patch.object(model.FileHandoff, "clear") as clear, \
                unittest.mock.patch.object(cli_module().deployment_input, "load", side_effect=AssertionError("read")):
            clear.side_effect = lambda: calls.append("clear")
            calls = []
            with self.assertRaises(AssertionError):
                entry.tui(["q"])
            self.assertEqual(calls, ["clear"], "cleared before the first file is read")

    def test_n2_a_failing_clear_or_write_is_a_refusal(self):
        handoff = model.FileHandoff(self.dir / "handoff")
        session = model.confirm(world(), NAME)
        handoff_of = lambda: model.handoff(session, copy.deepcopy(SEEN), LATER, handoff)  # noqa: E731
        handoff_of()
        with unittest.mock.patch.object(shutil, "rmtree", side_effect=OSError(30, "Read-only file system")), \
                self.assertRaisesRegex(Refused, "could not be removed .Read-only file system.: an old handoff remains"):
            handoff.clear()
        self.assertTrue((self.dir / "handoff").exists())
        for name, target in (("mkdtemp", "tempfile.mkdtemp"), ("mkdir", "pathlib.Path.mkdir")):
            with self.subTest(failing=name), unittest.mock.patch(target, side_effect=OSError(28, "No space left on device")), \
                    self.assertRaisesRegex(Refused, "could not be written .No space left on device.: nothing was handed off"):
                handoff_of()
            self.assertFalse((self.dir / "handoff").exists())
        environment = app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(SEEN), deliver=handoff,
                                      void=handoff.clear)
        session, view = keys(world(), ["7", *NAME, "\r", "h", app.ESC, "4"], environment)
        self.assertTrue((self.dir / "handoff").exists())
        with unittest.mock.patch.object(shutil, "rmtree", side_effect=OSError(30, "Read-only file system")), \
                self.assertRaisesRegex(Refused, "an old handoff remains"):
            keys(session, [curses.KEY_DOWN, " "], environment, view)  # another disk: the console stops, it says so

    def test_n3_the_screens_recognise_the_stick_as_the_rules_do(self):
        seen = copy.deepcopy(SEEN)
        (stick,) = [d for d in seen["storage"] if d["kind"] == "usb"]
        stick["udev"]["ID_SERIAL_SHORT"] = "SYN-STICK-0001"  # an identity the input does not list
        session = model.start(dataclasses.replace(world().context, stick="SYN-STICK-0001"), seen, NOW)
        drawn = {n: "\n".join(screens.render(session, screens.View(screen=n), 24, 80)) for n in (1, 4, 6)}
        self.assertIn("THIS STICK", drawn[1])
        self.assertIn("THIS STICK", drawn[4])
        self.assertIn("EXCLUDED", drawn[6])
        (line,) = [line for line in drawn[4].splitlines() if "THIS STICK" in line]
        self.assertNotIn("KEEP", line)
        # Two disks match --stick (R9): the rules identify none, and no screen calls either of them the stick.
        seen["storage"][1]["udev"]["ID_WWN"] = stick["udev"]["ID_WWN"] = "syn.stick.twin"
        twins = model.start(dataclasses.replace(world().context, stick="syn.stick.twin"), seen, NOW)
        self.assertIn("the provisioning stick is not identified", " | ".join(model.blocking(twins)))
        for n in (1, 4, 6):
            self.assertNotIn("THIS STICK", "\n".join(screens.render(twins, screens.View(screen=n), 24, 80)), n)

    def test_n4_negotiated_speeds_are_left_out(self):
        slower = copy.deepcopy(SEEN)
        slower["storage"][0]["link"]["speed_neg"] = 2.5
        slower["network"][0]["pci_link"]["speed_neg"] = 2.5
        slower["network"][0]["link"]["speed_mbps"] = 100
        self.assertEqual(model.hardware_differences(SEEN, slower), [])
        delivered = []
        self.assertIsNone(model.handoff(model.confirm(world(), NAME), slower, LATER, delivered.append))
        self.assertEqual(len(delivered), 1, "a link that slowed down by itself does not refuse the handoff")
        for name, change in (("the management card's link", lambda s: s["network"][0]["link"].update(carrier=False)),
                             ("a card's address", lambda s: s["network"][1].update(mac_permanent="02:00:00:00:00:99")),
                             ("a disk's size", lambda s: s["storage"][1].update(size_bytes=s["storage"][1]["size_bytes"] + 512)),
                             ("a negotiated width", lambda s: s["storage"][0]["link"].update(width_neg=1))):
            with self.subTest(still_compared=name):
                changed = copy.deepcopy(SEEN)
                change(changed)
                self.assertNotEqual(model.hardware_differences(SEEN, changed), [])
        recorder = Recorder()
        session, view = confirmed(recorder)
        recorder.seen = attached()
        session, _ = keys(session, ["h"], recorder.environment(), view)
        self.assertIn("read the hardware again (r on screen 1)", session.message)

    def test_the_run_loop_passes_the_terminal_size(self):
        """F3's note: dropping the size between run() and handle() would let keys act on a terminal too narrow."""
        class Narrow:
            def __init__(self, keys):
                self.keys = list(keys)

            def getmaxyx(self):
                return screens.MIN_ROWS, screens.MIN_COLS - 1

            def keypad(self, flag):
                pass

            erase = refresh = lambda self: None

            def addstr(self, *args):
                pass

            def get_wch(self):
                return self.keys.pop(0)
        frames = []
        with unittest.mock.patch.object(app.curses, "curs_set", lambda n: None):
            app.run(Narrow(["7", "q"]), world(), env(), on_frame=lambda view, lines: frames.append(view.screen))
        self.assertEqual(frames, [1, 1], "the 7 was ignored at 79 columns")


def cli_module():
    from doku_proxmox_bootstrap import cli
    return cli


class EndToEnd(unittest.TestCase):
    """(a) of the review: `tui` itself, real curses and the file handoff together, on a pseudo-terminal."""

    def test_cli_tui_on_a_pty(self):
        import fcntl
        import os
        import pty
        import select
        import struct
        import subprocess
        import termios
        import time
        from test_tui_cli import Entry
        entry = Entry("setUp")
        entry.setUp()
        self.addCleanup(entry.doCleanups)
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        argv = ["tui", "--out", str(entry.out), "--stick", "SYN_Stick_SYN-STICK-0001"]
        for name in ("settings", "observation", "input", "envelope", "answer"):
            argv += [f"--{name}", str(entry.paths[name])]
        child = subprocess.Popen([sys.executable, "-c", CLI_CHILD, str(HERE.parent / "src"), str(HERE), *argv],
                                 stdin=slave, stdout=slave, stderr=slave, close_fds=True,
                                 env={**os.environ, "TERM": "xterm", "ESCDELAY": "25", "LANG": "C.UTF-8"})
        os.close(slave)
        output = b""

        def settle(quiet=0.3, limit=15):
            """Read until the terminal has been quiet for `quiet` seconds (the loop waits for a key)."""
            nonlocal output
            end, last = time.monotonic() + limit, time.monotonic()
            while time.monotonic() < end and time.monotonic() - last < quiet:
                if select.select([master], [], [], 0.05)[0]:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        return
                    if not chunk:
                        return
                    output += chunk
                    last = time.monotonic()
        curses.setupterm("xterm", os.open(os.devnull, os.O_WRONLY))
        down = curses.tigetstr("kcud1") or b"\x1bOB"
        try:
            settle(quiet=1.0, limit=30)
            for chunk in (b"4", down, b" ", b"7", NAME.encode(), b"\r", b"h", b"\x1b", b"q"):
                os.write(master, chunk)
                settle()
            child.wait(timeout=30)
            settle(quiet=0.2, limit=2)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            os.close(master)
        self.assertEqual(child.returncode, 0, output[-2000:])
        handoff = entry.out / "handoff"
        self.assertEqual(sorted(p.name for p in handoff.iterdir()), sorted(model.FileHandoff.FILES))
        derived = json.loads((handoff / "input.json").read_text())
        self.assertEqual([d["udev"]["ID_SERIAL"] for d in derived["disks"] if d["role"] == "target"],
                         ["SYN_SATA_1000_SYN-DISK-0002"], "the disk chosen by key is the one handed off")
        digest = json.loads((handoff / "plan.json").read_text())["digest"]
        self.assertIn(f"confirmed {digest}".encode(), output)
        self.assertEqual([p.name for p in entry.out.iterdir()], ["handoff"], "no partial left beside it")


if __name__ == "__main__":
    unittest.main()
