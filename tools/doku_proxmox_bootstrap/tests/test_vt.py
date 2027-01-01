"""vt.Screen (#1236): the serial console's screen rebuilt from the bytes it received. Sequences by hand, then what
ncurses itself sends for TERM=vt220 when the terminal interface draws its screens, frame after frame, on a pseudo
terminal: the screen rebuilt must be the one drawn."""
import dataclasses
import fcntl
import json
import os
import pty
import select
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

from doku_proxmox_bootstrap import vt  # noqa: E402
from doku_proxmox_bootstrap.tui import model, screens  # noqa: E402
from test_tui_model import NOW, SATA, world  # noqa: E402


def shown(data, rows=4, cols=10):
    screen = vt.Screen(rows, cols)
    screen.feed(data)
    return screen.lines()


class Sequences(unittest.TestCase):
    def test_addressing_and_erasing(self):
        self.assertEqual(shown("abc\x1b[2;3Hxy\x1b[1;2H\x1b[K"), ["a", "  xy", "", ""])
        self.assertEqual(shown("abcdef\x1b[1;3H\x1b[1K"), ["   def", "", "", ""])
        self.assertEqual(shown("ab\r\ncd\r\nef\x1b[2;1H\x1b[J"), ["ab", "", "", ""])
        self.assertEqual(shown("ab\r\ncd\r\nef\x1b[2;2H\x1b[1J"), ["", "", "ef", ""])
        self.assertEqual(shown("ab\r\ncde\r\nef\x1b[2;2H\x1b[1J"), ["", "  e", "ef", ""])
        self.assertEqual(shown("ab\x1b[2J"), ["", "", "", ""])
        self.assertEqual(shown("abcdef\x1b[1;2H\x1b[2X"), ["a  def", "", "", ""])
        self.assertEqual(shown("abcdef\x1b[1;2H\x1b[X"), ["a cdef", "", "", ""])
        self.assertEqual(shown("abcdef\x1b[1;3H\x1b[?K\r\nxy\x1b[?2J"), ["", "", "", ""], "the selective erase")
        self.assertEqual(shown("abcdef\x1b[1;2H\x1b[2P"), ["adef", "", "", ""])
        self.assertEqual(shown("abcdef\x1b[1;2H\x1b[2@"), ["a  bcdef", "", "", ""])
        self.assertEqual(shown("x\x1b[3;4Hy\x1b[Az\x1b[2Cw\x1b[5Dv\x1b[Bu"), ["x", "   vz  w", "   yu", ""])
        self.assertEqual(shown("\x1b[3Ga\x1b[2db"), ["  a", "   b", "", ""])

    def test_the_last_column_wraps_only_when_the_next_character_comes(self):
        self.assertEqual(shown("0123456789"), ["0123456789", "", "", ""])
        self.assertEqual(shown("0123456789\r\x1b[Kx"), ["x", "", "", ""], "the deferred wrap is dropped by a CR")
        self.assertEqual(shown("0123456789a"), ["0123456789", "a", "", ""])
        self.assertEqual(shown("\x1b[4;1H0123456789a"), ["", "", "0123456789", "a"], "wrapping the last row scrolls")

    def test_scrolling_region_index_and_reverse_index(self):
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[2;3r\x1b[3;1H\n"), ["a", "c", "", "d"])
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[2;3r\x1b[2;1H\x1bM"), ["a", "", "b", "d"])
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[2;4r\x1b[2;1H\x1b[L"), ["a", "", "b", "c"])
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[2;4r\x1b[2;1H\x1b[M"), ["a", "c", "d", ""])
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[S"), ["b", "c", "d", ""])
        self.assertEqual(shown("a\r\nb\r\nc\r\nd\x1b[T"), ["", "a", "b", "c"])
        self.assertEqual(shown("\x1b[2;3r\x1b[r\x1b[4;1H\n"), ["", "", "", ""], "the region reset to the screen")

    def test_saved_cursor_charsets_attributes_and_modes(self):
        self.assertEqual(shown("ab\x1b7\x1b[3;3Hc\x1b8d"), ["abd", "", "  c", ""])
        self.assertEqual(shown("\x1b(0lqqk\x1b(B x\x0e\x1b)0q\x0fq"), ["+--+ x-q", "", "", ""])
        self.assertEqual(shown("\x1b[1;7ma\x1b[0mb\x1b[?25l\x1b[?1049hc\x1b]0;title\x07d\x1b=\x1b>"), ["abcd", "", "", ""])
        self.assertEqual(shown("ab\x1bcx"), ["x", "", "", ""], "a reset clears the screen")
        self.assertEqual(shown("a\tb\x08c"), ["a       c", "", "", ""])
        self.assertEqual(shown(b"\xc3\xa9t\xc3\xa9"), ["été", "", "", ""])

    def test_contains_reads_a_line_or_the_lines_joined(self):
        screen = vt.Screen(4, 10)
        screen.feed("HANDED OFF\r\nq restarts")
        self.assertIn("HANDED OFF", screen)
        self.assertIn("OFF q restarts", screen)
        self.assertNotIn("x cancels", screen)
        self.assertEqual(screen.text(), "HANDED OFF\nq restarts\n")


CHILD = r"""
import curses, json, sys
sys.path.insert(0, sys.argv[1])
from doku_proxmox_bootstrap.tui import app
frames = json.load(open(sys.argv[2]))
def main(stdscr):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    for lines in frames:
        app.draw(stdscr, lines)
        stdscr.getch()
curses.wrapper(main)
"""


class Ncurses(unittest.TestCase):
    """The terminal interface's own draw() through ncurses for vt220 on a 24x80 pseudo terminal, as on the stick's
    serial console: each frame rebuilt from the bytes exactly as it was drawn, ncurses' updates between frames (its
    optimised moves, erasures, inserted and deleted lines) included."""

    def frames(self):
        session = world()
        changed = model.select_target(session, SATA, NOW)
        handed = dataclasses.replace(changed, handed_banner="HANDED OFF: q RESTARTS INTO THE INSTALLATION; x cancels")
        found = []
        for state in (session, changed, handed):
            for number in range(1, 8):
                found.append(screens.render(state, screens.View(screen=number), 24, 80))
        found.append(screens.render(session, screens.View(screen=4, cursor=1, details=True), 24, 80))
        return found

    def read_quiet(self, master, screen, quiet=0.4, limit=20):
        ends, got = time.monotonic() + limit, False
        while time.monotonic() < ends:
            ready, _, _ = select.select([master], [], [], quiet)
            if not ready:
                if got:
                    return
                continue
            try:
                data = os.read(master, 65536)
            except OSError:
                return
            if not data:
                return
            got = True
            screen.feed(data)

    def test_every_frame_rebuilt_as_drawn(self):
        frames = self.frames()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.json"
            path.write_text(json.dumps(frames))
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            env = {k: v for k, v in os.environ.items() if k not in ("LINES", "COLUMNS")}
            env.update(TERM="vt220", LANG="C.UTF-8")
            child = subprocess.Popen([sys.executable, "-I", "-c", CHILD, str(HERE.parent / "src"), str(path)],
                                     stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
            os.close(slave)
            screen = vt.Screen(24, 80)
            try:
                for index, lines in enumerate(frames):
                    self.read_quiet(master, screen)
                    expected = [line.rstrip() for line in lines[:23]] + [lines[23][:79].rstrip() if len(lines) > 23 else ""]
                    expected += [""] * (24 - len(expected))
                    self.assertEqual(screen.lines(), expected, f"frame {index}")
                    os.write(master, b"k")
            finally:
                child.wait(timeout=20)
                os.close(master)
            self.assertEqual(child.returncode, 0)


if __name__ == "__main__":
    unittest.main()
