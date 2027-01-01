"""The terminal interface's drawing, its keys and its loop on a pseudo-terminal (#1235).

render() is tested as text at 80x24 and 132x43; handle() key by key, without a terminal; the real curses loop in a child
process on a pseudo-terminal of each size, driven by keys, its frames and the terminal's bytes read back.

DOKU_WRITE_TUI_CAPTURES=<file> writes the 80x24 capture of each screen (the delivery evidence) to that file.
"""
import copy
import dataclasses
import fcntl
import json
import os
import pty
import select
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import curses  # noqa: E402

from doku_proxmox_bootstrap.tui import app, model, screens  # noqa: E402
from test_generator import NOW  # noqa: E402
from test_tui_model import LATER, NVME, SATA, SEEN, STICK, world  # noqa: E402

SIZES = ((24, 80), (43, 132))


def render(session, rows=24, cols=80, **view):
    return screens.render(session, screens.View(**view), rows, cols)


def text(lines):
    return "\n".join(lines)


def env(observe=None, deliver=None, report_path=None):
    return app.Environment(clock=lambda: NOW, observe=observe or (lambda: copy.deepcopy(SEEN)),
                           deliver=deliver or (lambda approved: "delivered"), report_path=report_path)


def keys(session, sequence, environment=None, view=None):
    environment, view = environment or env(), view or screens.View()
    for key in sequence:
        session, view, done = app.handle(session, view, key, environment)
        if done:
            break
    return session, view


class Render(unittest.TestCase):
    def states(self):
        base = world()
        return {"base": base, "changed": model.select_target(base, SATA, NOW),
                "confirmed": model.confirm(base, "syn-pve-01"), "no envelope": world(with_envelope=False),
                "no credentials": world(hash_ok=False), "no stick": world(stick=None),
                "no input": model.start(model.Context(settings=base.context.settings, first_boot=b"", stick=STICK),
                                        SEEN, NOW)}

    def test_every_screen_fits_every_size(self):
        for name, session in self.states().items():
            for rows, cols in SIZES:
                for screen in range(1, 8):
                    for details in (False, True):
                        with self.subTest(state=name, size=(rows, cols), screen=screen, details=details):
                            lines = render(session, rows, cols, screen=screen, details=details)
                            self.assertEqual(len(lines), rows)
                            self.assertTrue(all(len(line) == cols for line in lines))
                            self.assertTrue(lines[0].startswith(f"=== {screen} {screens.TITLES[screen - 1]} "))

    def test_too_small(self):
        for rows, cols in ((24, 79), (23, 80), (10, 40)):
            lines = screens.render(world(), screens.View(), rows, cols)
            self.assertEqual((len(lines), lines[0].strip()), (rows, "terminal too small (needs 80x24)"[:cols]))
            self.assertEqual("".join(lines[1:]).strip(), "")

    def test_no_secret_value_and_no_control_character(self):
        seen = copy.deepcopy(SEEN)
        seen["storage"][0]["model"] = "SYN\x1b[2J\x1b]0;forged\x07 NVMe"
        seen["identity"]["system"]["product"] = "SYN Box\r\n Blocking   none"
        base = world()
        session = model.reobserve(base, seen, NOW)
        crypt = session.context.password_hash
        for screen in range(1, 8):
            for details in (False, True):
                shown = text(render(session, screen=screen, details=details))
                self.assertNotIn(crypt[:12], shown)
                self.assertFalse(any(ord(c) < 32 and c != "\n" for c in shown), repr(shown))
        self.assertIn("SYN?[2J?]0;forge", text(render(session, 43, 132, screen=1, details=True)))
        self.assertIn("SYN Box?? Blocking   none", text(render(session, screen=1)), "no forged line of its own")

    def test_the_markers(self):
        states = self.states()
        storage = text(render(states["changed"], screen=4))
        self.assertRegex(storage, r"sda .* ERASE +candidate")
        self.assertRegex(storage, r"nvme0n1 .* KEEP +candidate")
        self.assertRegex(storage, r"sdb .* THIS STICK")
        self.assertIn("the profile lists no alternative layout", storage)
        self.assertIn("[controller]", text(render(states["base"], screen=2)))
        self.assertIn("a line to review", text(render(states["base"], screen=3)))
        approve = text(render(states["changed"], screen=7, typing="syn-pve"))
        self.assertIn("THIS ERASES:  sda", approve)
        self.assertIn("inside the authorized envelope: permitted after confirmation", approve)
        self.assertIn("> syn-pve_", approve)
        self.assertIn("NOT CONFIRMED", approve)
        self.assertIn("CONFIRMED. h hands off", text(render(states["confirmed"], screen=7)))
        refused = text(render(states["no envelope"], screen=7))
        self.assertIn("INSTALLATION NOT PERMITTED:", refused)
        self.assertIn("! no authorization envelope", refused)
        self.assertIn("NOT PERMITTED", refused.splitlines()[1])
        self.assertIn("root password: missing", text(render(states["no credentials"], screen=5)))
        self.assertIn("provisioning stick is not identified", text(render(states["no stick"], screen=1)))
        self.assertIn("review only", text(render(states["no input"], screen=2)))

    def test_the_hardware_screen_lists_what_the_instruction_asks(self):
        """Memory modules per slot, the Intel ME state, existing filesystems per disk on the details view."""
        session = world()
        shown = text(render(session, screen=1))
        self.assertIn("DIMM 0: 8 GiB DDR4 2933 MT/s", shown)
        self.assertIn("Intel ME unknown", shown)
        self.assertIn("AMT state not observed", shown)
        details = text(render(session, 43, 132, screen=1, details=True))
        self.assertIn("existing: ext4 on /dev/nvme0n1p1", details)
        self.assertIn("ID_SERIAL=" + NVME, details)

    def test_the_clock_on_the_approval_screen(self):
        session = world()
        shown = text(render(session, screen=7))
        self.assertIn("made 2026-12-31T12:00:00Z, expires 2027-01-01T12:00:00Z", shown)
        self.assertIn("this clock 2026-12-31T12:00:00Z (offline: only as good as it)", shown)

    def test_scrolling(self):
        session = model.reobserve(world(), SEEN, NOW)
        session = dataclasses.replace(session, findings=session.findings + tuple(
            model.Finding(model.WARNING, f"synthetic finding {i}") for i in range(20)))
        first = render(session, screen=6)
        self.assertRegex(text(first), r"\(1-14 of [0-9]+ lines: PgUp/PgDn\)")
        later = render(session, screen=6, scroll=14)
        self.assertRegex(text(later), r"\(15-")

    def test_captures(self):
        """The 80x24 capture of each screen; written to a file for the evidence when asked."""
        states = self.states()
        order = [("base", 1, {}), ("base", 1, {"details": True}), ("base", 2, {}), ("base", 3, {}),
                 ("changed", 4, {}), ("base", 5, {}), ("changed", 6, {}), ("changed", 7, {"typing": "syn-pve-0"}),
                 ("confirmed", 7, {}), ("no envelope", 7, {})]
        captured = []
        for name, screen, view in order:
            lines = render(states[name], screen=screen, **view)
            captured.append(f"--- screen {screen}, {name}{', details' if view.get('details') else ''} (80x24) ---")
            captured += [line.rstrip() for line in lines]
        target = os.environ.get("DOKU_WRITE_TUI_CAPTURES")
        if target:
            Path(target).write_text("\n".join(captured) + "\n")
        self.assertEqual(len(captured), len(order) * 25)


class Keys(unittest.TestCase):
    def test_screens_and_quit(self):
        session = world()
        for key in "1234567":
            _, view, done = app.handle(session, screens.View(), key, env())
            self.assertEqual((view.screen, done), (int(key), False))
        self.assertTrue(app.handle(session, screens.View(screen=3), "q", env())[2])

    def test_choose_a_disk_keep_out_undo(self):
        session = world()
        changed, view = keys(session, ["4", curses.KEY_DOWN, " "])
        self.assertEqual(changed.plan["bound"]["target_disks"][0]["value"], SATA)
        kept, _ = keys(changed, ["k"], view=view)
        self.assertIsNone(kept.plan)
        back, _ = keys(kept, ["u"], view=view)
        self.assertEqual(back.plan["digest"], changed.plan["digest"])
        stick, _ = keys(session, ["4", curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_DOWN, " "])
        self.assertIn("never a target", stick.message, "the cursor stops at the last disk, the stick")

    def test_confirm_and_hand_off(self):
        delivered = []
        environment = env(deliver=lambda approved: delivered.append(approved) or "the test")
        session, view = keys(world(), ["7", *"syn-pve-01", "\r"], environment)
        self.assertEqual(session.confirmed, session.plan["digest"], session.message)
        self.assertEqual(view.screen, 7, "the digits were part of the host name")
        session, view = keys(session, ["h"], environment, view)
        self.assertEqual(len(delivered), 1)
        self.assertIn("Handed off: the test", session.message)

    def test_a_wrong_name_and_escape(self):
        session, view = keys(world(), ["7", *"syn-pve-02", "\r"])
        self.assertIsNone(session.confirmed)
        self.assertIn("nothing is confirmed", session.message)
        session, view = keys(session, ["q", app.ESC], view=view)
        self.assertEqual(view.screen, 6, "q typed a letter, Esc left the screen")

    def test_a_refused_handoff_is_a_message(self):
        changed = copy.deepcopy(SEEN)
        changed["storage"].pop(1)
        session, view = keys(world(), ["7", *"syn-pve-01", "\r"])
        session, _ = keys(session, ["h"], env(observe=lambda: changed), view)
        self.assertIn("handoff refused", session.message)
        self.assertNotIn("\n", session.message)

    def test_a_request_for_the_controller(self):
        session, view = keys(world(), ["2", "c", *"hostname syn-pve-02", "\r"])
        self.assertEqual(session.requests, (model.Request("hostname", "syn-pve-02"),))
        self.assertFalse(view.prompting)
        session, _ = keys(world(), ["2", "c", *"colour blue", "\r"])
        self.assertEqual(session.requests, ())
        self.assertIn("Write a field and its value", session.message)

    def test_the_report(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.txt"
            session, _ = keys(world(), ["6", "w"], env(report_path=path))
            self.assertIn("Session report written", session.message)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertIn("plan:", path.read_text())

    def test_the_management_card_by_key(self):
        from test_tui_model import SECOND, second_card
        seen = second_card(SEEN)
        session, _ = keys(world(seen, cards=(SECOND,)), ["3", curses.KEY_DOWN, curses.KEY_DOWN, " "])
        self.assertEqual(session.plan["bound"]["management_mac"], SECOND, session.message)


CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
import copy
from doku_proxmox_bootstrap.tui import app, model
from test_generator import NOW
from test_tui_model import SEEN, world
frames = open(sys.argv[3], "a")
delivered = []
def on_frame(view, lines):
    frames.write(json.dumps({"screen": view.screen, "lines": lines}) + "\n"); frames.flush()
environment = app.Environment(clock=lambda: NOW, observe=lambda: copy.deepcopy(SEEN),
                              deliver=lambda approved: delivered.append(approved.plan["digest"]) or "the pty test")
last = app.main(world(), environment, on_frame)
print("\nRESULT " + json.dumps({"confirmed": last.confirmed, "delivered": delivered}))
"""


class PseudoTerminal(unittest.TestCase):
    """The real curses loop in a child process on a pseudo-terminal: it draws, answers the keys and quits."""

    def drive(self, rows, cols, typed):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        with tempfile.TemporaryDirectory() as directory:
            frames = Path(directory) / "frames.jsonl"
            child = subprocess.Popen([sys.executable, "-c", CHILD, str(HERE.parent / "src"), str(HERE), str(frames)],
                                     stdin=slave, stdout=slave, stderr=slave, close_fds=True,
                                     env={**os.environ, "TERM": "xterm", "LINES": str(rows), "COLUMNS": str(cols),
                                          "ESCDELAY": "25"})
            os.close(slave)
            output = b""

            def pump(seconds):
                nonlocal output
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    ready, _, _ = select.select([master], [], [], 0.05)
                    if ready:
                        try:
                            output += os.read(master, 65536)
                        except OSError:
                            return

            def frame_count():
                return len(frames.read_text().splitlines()) if frames.exists() else 0

            try:
                deadline = time.monotonic() + 20
                while frame_count() == 0 and time.monotonic() < deadline:
                    pump(0.1)
                for chunk in typed:
                    before = frame_count()
                    os.write(master, chunk)
                    deadline = time.monotonic() + 10
                    while frame_count() == before and child.poll() is None and time.monotonic() < deadline:
                        pump(0.05)
                child.wait(timeout=20)
                pump(0.3)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                os.close(master)
            drawn = [json.loads(line) for line in frames.read_text().splitlines()]
        return child.returncode, output, drawn

    def test_both_sizes(self):
        curses.setupterm("xterm", sys.stdout.fileno() if sys.stdout.isatty() else os.open(os.devnull, os.O_WRONLY))
        down = curses.tigetstr("kcud1") or b"\x1bOB"
        for rows, cols in SIZES:
            with self.subTest(size=(rows, cols)):
                typed = [b"4", down, b" ", b"7", *[bytes([c]) for c in b"syn-pve-01"], b"\r", b"h", b"\x1b", b"q"]
                code, output, drawn = self.drive(rows, cols, typed)
                self.assertEqual(code, 0, output[-2000:])
                self.assertTrue(drawn, "the loop drew")
                for frame in drawn:
                    self.assertEqual(len(frame["lines"]), rows)
                    self.assertTrue(all(len(line) == cols for line in frame["lines"]))
                self.assertEqual([f["screen"] for f in drawn][:2], [1, 4])
                self.assertIn(b"Hardware", output)
                self.assertIn(b"\x1b[", output, "curses drove the terminal")
                result = json.loads(output.split(b"RESULT ", 1)[1].split(b"\n", 1)[0])
                self.assertEqual(len(result["delivered"]), 1, "the keys reached the handoff")
                self.assertEqual(result["delivered"][0], result["confirmed"])
                storage = "\n".join(next(f["lines"] for f in drawn if f["screen"] == 4 and
                                         any("ERASE" in line and "sda" in line for line in f["lines"])))
                self.assertIn("THIS STICK", storage)


if __name__ == "__main__":
    unittest.main()
