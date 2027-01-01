"""The first security review of the terminal interface (#1235, comment 5326; the lead's decisions, comment 5327): each
finding's scenario, which passed before its fix and is refused now.

Synthetic fixtures only; no terminal except where a finding is about one.
"""
import copy
import curses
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
from test_tui_model import LATER, SEEN, second_card, world  # noqa: E402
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
        with unittest.mock.patch.object(iso, "write_private", failing), self.assertRaises(OSError):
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


if __name__ == "__main__":
    unittest.main()
