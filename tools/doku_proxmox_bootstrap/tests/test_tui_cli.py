"""The terminal interface's entry point (#1235): `tui` reads its files, starts the console and hands off to files.

The curses loop is replaced by a key-driven one (app.handle, the same mapping); the pseudo-terminal tests run the real
loop (test_tui_screens). The collector is a stand-in: the console runs it in one exact form.
"""
import contextlib
import datetime
import copy
import curses
import io
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from doku_proxmox_bootstrap import answer, cli, collector, envelope, plan  # noqa: E402
from doku_proxmox_bootstrap.tui import app, screens  # noqa: E402
from test_envelope import base_plan  # noqa: E402
from test_generator import NOW, PASSWORD, SETTINGS, hashed  # noqa: E402
from test_tui_model import PROFILES, SATA, SEEN, STICK, base_input  # noqa: E402


def driven(keys, seen_by=None):
    """A loop that applies the keys through app.handle and returns the last session, as app.main does."""
    def loop(session, environment, on_frame=None):
        view = screens.View()
        for key in keys:
            session, view, done = app.handle(session, view, key, environment)
            if seen_by is not None:
                seen_by.append(session.message)
            if done:
                break
        return session
    return loop


class Entry(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-proxmox-bootstrap-tui-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.base = base_input()
        crypt = hashed(self.base)
        made = envelope.build(self.base, PROFILES, SETTINGS, base_plan=base_plan(self.base), decision="#1 comment 1", created=NOW,
                              expires=NOW + datetime.timedelta(hours=24),
                              candidates=[{"id": SATA, "approved": []}])
        self.paths = {"settings": self.dir / "settings.yaml", "observation": self.dir / "observation.json",
                      "input": self.dir / "input.json", "envelope": self.dir / "envelope.json",
                      "answer": self.dir / "answer.toml"}
        self.paths["settings"].write_text(yaml.safe_dump(SETTINGS))
        self.paths["observation"].write_text(json.dumps(SEEN))
        self.paths["input"].write_text(json.dumps(self.base))
        self.paths["envelope"].write_text(json.dumps(made))
        self.paths["answer"].write_text(answer.render(self.base, PROFILES[self.base["profile"]], crypt))
        self.crypt = crypt
        self.out = self.dir / "out"

    def tui(self, keys, *only, run=None, messages=None):
        names = only or ("settings", "observation", "input", "envelope", "answer")
        args = ["tui", "--out", str(self.out), "--stick", STICK]
        for name in names:
            args += [f"--{name}", str(self.paths[name])]
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(app, "main", driven(keys, messages)), \
                unittest.mock.patch.object(plan, "utcnow", lambda: NOW), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(args + (["--collect"] if run else []), run=run or subprocess.run)
        return code, out.getvalue(), err.getvalue()

    def test_a_confirmed_handoff_writes_the_files_privately(self):
        before = self.paths["envelope"].read_bytes()
        code, out, err = self.tui(["4", curses.KEY_DOWN, " ", "7", *"syn-pve-01", "\r", "h", app.ESC, "q"])
        self.assertEqual(code, 0, err)
        handoff = self.out / "handoff"
        self.assertEqual(stat.S_IMODE(handoff.stat().st_mode), 0o700)
        files = sorted(p.name for p in handoff.iterdir())
        self.assertEqual(files, ["answer.toml", "confirmation.json", "input.json", "observation.json", "plan.json", "report.txt"])
        self.assertTrue(all(stat.S_IMODE((handoff / f).stat().st_mode) == 0o600 for f in files))
        derived, made = json.loads((handoff / "input.json").read_text()), json.loads((handoff / "plan.json").read_text())
        self.assertEqual([d["udev"]["ID_SERIAL"] for d in derived["disks"] if d["role"] == "target"], [SATA])
        self.assertIn(f"plan {made['digest']}, confirmed {made['digest']}", out)
        self.assertEqual(self.paths["envelope"].read_bytes(), before, "the console never writes the envelope")
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["handoff"], "no envelope of its own either")
        for text in (out, err, (handoff / "report.txt").read_text()):
            self.assertNotIn(self.crypt, text)
            self.assertNotIn(PASSWORD, text)

    def test_no_stale_handoff(self):
        """#1235 review 1, finding 2: the handoff directory holds only the confirmation in force."""
        code, out, err = self.tui(["4", curses.KEY_DOWN, " ", "7", *"syn-pve-01", "\r", "h", app.ESC, "4",
                                   curses.KEY_UP, " ", "q"])
        self.assertEqual(code, 0, err)
        self.assertIn("confirmed no", out)
        self.assertFalse((self.out / "handoff").exists(), "handed off, then another disk chosen: nothing left")
        code, out, err = self.tui(["7", *"syn-pve-01", "\r", "h", app.ESC, "q"])
        self.assertTrue((self.out / "handoff" / "answer.toml").exists(), err)
        code, out, err = self.tui(["q"])
        self.assertEqual((code, "confirmed no" in out), (0, True), err)
        self.assertFalse((self.out / "handoff").exists(), "a new session starts without the last one's handoff")

    def test_review_only_without_an_input(self):
        code, out, err = self.tui(["7", "q"], "settings", "observation")
        self.assertEqual((code, out.strip()), (0, "plan none, confirmed no; 0 request(s) for the controller"), err)

    def test_refusals(self):
        code, _, err = self.tui(["q"], "settings", "observation", "envelope")
        self.assertEqual((code, "give --input too" in err), (1, True), err)
        self.paths["answer"].write_text('root-password-hashed = "not a crypt"\n')
        code, _, err = self.tui(["q"])
        self.assertEqual((code, "one root-password-hashed crypt" in err), (1, True), err)
        self.assertNotIn("not a crypt", err)

    def test_the_session_report(self):
        code, _, err = self.tui(["6", "w", "q"])
        self.assertEqual(code, 0, err)
        report = self.out / "session-report.txt"
        self.assertEqual(stat.S_IMODE(report.stat().st_mode), 0o600)
        self.assertNotIn(self.crypt, report.read_text())

    def test_the_collector_reads_the_hardware_again(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            changed = copy.deepcopy(SEEN)
            changed["storage"].pop(1)
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(changed), stderr="")
        messages = []
        code, _, err = self.tui(["7", *"syn-pve-01", "\r", "h", app.ESC, "q"], run=run, messages=messages)
        self.assertEqual(code, 0, err)
        self.assertEqual(calls, [[sys.executable, "-I", "-B", collector.__file__]])
        self.assertTrue(any("handoff refused" in m for m in messages), messages)
        self.assertFalse((self.out / "handoff").exists())

        def failing(argv, **kwargs):
            return subprocess.CompletedProcess(argv, 3, stdout="", stderr="")
        messages = []
        self.tui(["1", "r", "q"], run=failing, messages=messages)
        self.assertIn("the collector failed (exit 3)", messages[1])


if __name__ == "__main__":
    unittest.main()
