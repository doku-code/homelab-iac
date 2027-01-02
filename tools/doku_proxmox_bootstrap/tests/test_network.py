"""The network installation (#1237, brief 5611): the authorization bundle behind the plan's gate (a stale digest, a
changed input, an old or disagreeing observation, a profile other than one ext4 disk refused), the network answer that
differs from the plan's only in a throw-away crypt and the notice section, validated by the assistant; the network
release in fetch mode http, pinned, with no token, never taken for the stick's. Offline, with the fake engine."""
import contextlib
import copy
import datetime
import hashlib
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

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, answer, cli, network, plan, stick  # noqa: E402
from test_generator import NOW, PASSWORD, FakeRun  # noqa: E402
from test_identity import CARD_A, CARD_B, serialless, serialless_input  # noqa: E402
from test_stick import FIRST_BOOT, ISO, READBACK, Engine, settings  # noqa: E402

PIN = ":".join(["AB"] * 32)
SERVER = "192.0.2.57"
LATER = NOW + datetime.timedelta(hours=1)  # the observation finished at NOW - 11h50 (the fixture's session)


def observed_at(seen, moment):
    seen = copy.deepcopy(seen)
    seen["session"].update(started=network.stamp(moment), finished=network.stamp(moment))
    return seen


class ValidatingEngine(Engine):
    """The fake engine, also playing validate-answer: it keeps the answer it was given, and fails when told to."""
    def __init__(self, refuse=False, **kwargs):
        super().__init__(**kwargs)
        self.refuse, self.validated = refuse, []

    def __call__(self, argv, env=None, **kwargs):
        if "validate-answer" in argv[-1]:
            self.calls.append(argv)
            self.envs.append(env)
            work = next(Path(argv[i + 1].rsplit(":", 2)[0]) for i, a in enumerate(argv) if a == "-v")
            self.validated.append((work / "answer.toml").read_text())
            import subprocess
            return subprocess.CompletedProcess(argv, 1 if self.refuse else 0)
        return super().__call__(argv, env=env, **kwargs)


class Authorize(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-network-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.site = settings()
        self.settings = self.dir / "settings.yaml"
        self.settings.write_text(yaml.safe_dump(self.site))
        self.seen = observed_at(serialless(), NOW - datetime.timedelta(hours=2))
        self.document = serialless_input(self.seen)
        self.input = self.dir / "input.json"
        self.input.write_text(json.dumps(self.document))
        self.observation = self.dir / "observation.json"
        self.observation.write_text(json.dumps(self.seen))
        self.work = self.dir / "work"

    def cli(self, *args, engine=None, at=NOW):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.dict(os.environ, {self.document["secrets"]["root_password"]["key"]: PASSWORD}), \
                unittest.mock.patch.object(plan, "utcnow", lambda: at), \
                unittest.mock.patch.object(answer.subprocess, "run", FakeRun()), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args), run=engine if engine is not None else ValidatingEngine())
        return code, out.getvalue(), err.getvalue()

    def common(self):
        return ["--settings", str(self.settings), "--input", str(self.input), "--workdir", str(self.work)]

    def planned(self):
        code, _, err = self.cli("plan", *self.common())
        self.assertEqual(code, 0, err)
        return json.loads((self.work / "plan.json").read_text())["digest"]

    def authorize(self, digest, *extra, engine=None, at=NOW):
        return self.cli("network-authorize", *self.common(), "--authorized-digest", digest, "--observation",
                        str(self.observation), "--server", SERVER, "--cert-fingerprint", PIN, "--engine", "docker",
                        *extra, engine=engine, at=at)

    def bundle(self):
        return json.loads((self.work / "network-authorization.json").read_text())

    def test_the_bundle_for_the_authorized_plan(self):
        digest = self.planned()
        engine = ValidatingEngine()
        code, out, err = self.authorize(digest, engine=engine)
        self.assertEqual(code, 0, err)
        path = self.work / "network-authorization.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600, "the bundle is private")
        made = self.bundle()
        record, text = made["authorization"], made["answer"]
        self.assertEqual(engine.validated, [text], "the assistant validated exactly the answer sent")
        self.assertEqual(record["match"], {"macs": sorted([CARD_A, CARD_B])}, "every wired card the plan binds")
        self.assertEqual(record["iso"], {"release": "9.3", "isorelease": "1"})
        self.assertEqual(record["plan_digest"], digest)
        self.assertEqual(record["answer_sha256"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual((record["created"], record["expires"]), (network.stamp(NOW), network.stamp(LATER)))
        self.assertRegex(record["id"], r"^[0-9a-f]{32}$")
        parsed = tomllib.loads(text)
        self.assertEqual(parsed[network.WEBHOOK], {"url": f"https://{SERVER}/installed/{record['id']}",
                                                   "cert-fingerprint": PIN})
        planned = (self.work / "plan.json").read_text()
        self.assertNotIn(parsed["global"]["root-password-hashed"], planned)
        self.assertNotIn(PASSWORD, path.read_text() + out + err, "the real password is nowhere")
        self.assertNotIn(record["id"], out.replace(f"authorization {record['id']}", ""))

    def test_a_machine_with_a_serial_is_selected_by_it_too(self):
        self.seen = observed_at(serialless(lambda s: s["identity"]["system"].update(serial="SYN-SYS-0001")),
                                NOW - datetime.timedelta(hours=2))
        self.document = serialless_input(self.seen)
        self.input.write_text(json.dumps(self.document))
        self.observation.write_text(json.dumps(self.seen))
        code, _, err = self.authorize(self.planned())
        self.assertEqual(code, 0, err)
        self.assertEqual(self.bundle()["authorization"]["match"], {"macs": [CARD_A], "system_serial": "SYN-SYS-0001"},
                         "the management card and the serial; the UUID only when the plan has one")

    def test_refusals(self):
        digest = self.planned()
        cases = {
            "is not this plan's": lambda: self.authorize("e" * 64),
            "older than": lambda: self.authorize(digest, at=NOW + datetime.timedelta(hours=23)),
            "between 5 minutes": lambda: self.authorize(digest, "--valid-minutes", "241"),
            "assistant's validate-answer refused": lambda: self.authorize(digest, engine=ValidatingEngine(refuse=True)),
        }
        for reason, attempt in cases.items():
            with self.subTest(reason):
                code, _, err = attempt()
                self.assertNotEqual(code, 0)
                self.assertIn(reason, err)
                self.assertFalse((self.work / "network-authorization.json").exists(), "no bundle left behind")

    def test_a_disagreeing_observation_or_changed_input_is_refused(self):
        digest = self.planned()
        self.observation.write_text(json.dumps(observed_at(
            serialless(lambda s: s["memory"]["modules"][0].update(serial="SYN-DIMM-0102")), NOW - datetime.timedelta(hours=1))))
        code, _, err = self.authorize(digest)
        self.assertNotEqual(code, 0)
        self.assertIn("does not show the input's machine", err)
        self.observation.write_text(json.dumps(self.seen))
        self.document["host"]["hostname"] = "syn-pve-02"
        self.input.write_text(json.dumps(self.document))
        code, _, err = self.authorize(digest)
        self.assertNotEqual(code, 0, "a stale plan: the input changed since it was authorized")
        self.assertFalse((self.work / "network-authorization.json").exists())

    def test_only_one_ext4_target(self):
        self.site["deployment_profiles"]["single-ext4"]["filesystem"] = "zfs"
        with self.assertRaisesRegex(Refused, "exactly one ext4 target disk"):
            network.checked_profile(self.document, self.site)


class NetworkAnswer(unittest.TestCase):
    PLAN = '[global]\nkeyboard = "en-us"\nroot-password-hashed = "$6$a$b"\n\n[disk-setup]\nfilesystem = "ext4"\n'

    def test_two_changes_only(self):
        text = network.network_answer(self.PLAN, "$6$c$d", "https://192.0.2.57/installed/" + "0" * 32, PIN)
        self.assertIn('root-password-hashed = "$6$c$d"', text)
        self.assertTrue(text.startswith('[global]\nkeyboard = "en-us"\n'))
        for plan_text in (self.PLAN + f"\n[{network.WEBHOOK}]\nurl = \"x\"\n",
                          self.PLAN.replace('root-password-hashed = "$6$a$b"\n', ""),
                          self.PLAN + 'root-password-hashed = "$6$e$f"\n'):
            with self.subTest(plan_text), self.assertRaises((Refused, tomllib.TOMLDecodeError)):
                network.network_answer(plan_text, "$6$c$d", "https://192.0.2.57/installed/" + "0" * 32, PIN)

    def test_the_throwaway_crypt_is_new_each_time(self):
        run = FakeRun()
        first, second = network.throwaway_hash(run), network.throwaway_hash(run)
        self.assertNotEqual(first, second)
        self.assertRegex(first, answer.HASH)
        self.assertTrue(all(PASSWORD not in given for _, given in run.calls))


class Release(unittest.TestCase):
    FETCH = {"url": "https://192.0.2.57/answer", "cert_fingerprint": PIN}

    def build(self, readback=None, fetch=FETCH):
        box = Path(tempfile.mkdtemp(prefix="doku-network-release-"))
        self.addCleanup(shutil.rmtree, box)
        source = box / "proxmox-ve_9.3-1.iso"
        source.write_bytes(ISO)
        engine = Engine(readback=readback)
        path, record = stick.build_release(settings(), box, source, FIRST_BOOT, "docker", engine, now=NOW, fetch=fetch)
        return path, record, engine

    def http_mode(self, fetch=FETCH):
        return f'mode = "http"\npartition_label = "proxmox-ais"\n\n[http]\nurl = "{fetch["url"]}"\ncert_fingerprint = "{fetch["cert_fingerprint"]}"\n'

    def test_fetch_mode_http_pinned(self):
        path, record, engine = self.build({"auto-installer-mode.toml": self.http_mode()})
        script = engine.calls[0][-1]
        self.assertIn(f"--fetch-from http --url {self.FETCH['url']} --cert-fingerprint {PIN} ", script)
        self.assertIn("mv /work/release/proxmox-ve_9.3-1-auto-from-http-url-fp.iso /work/release/pve.iso", script)
        self.assertEqual(record["fetch"], {"mode": "http", **self.FETCH})
        with self.assertRaisesRegex(Refused, "network installation's release, not the stick's"):
            stick.check_release(path, settings(), FIRST_BOOT)

    def test_a_partition_release_token_or_other_pin_is_refused(self):
        for mode in (READBACK["auto-installer-mode.toml"],
                     self.http_mode().replace("[http]\n", '[http]\ntoken = "t"\n'),
                     self.http_mode({**self.FETCH, "cert_fingerprint": ":".join(["CD"] * 32)})):
            with self.subTest(mode), self.assertRaisesRegex(Refused, "fetch mode http"):
                self.build({"auto-installer-mode.toml": mode})
        for fetch in ({**self.FETCH, "url": "http://192.0.2.57/answer"}, {**self.FETCH, "token": "t"},
                      {**self.FETCH, "cert_fingerprint": "ab:" * 31 + "ab"}):
            with self.subTest(fetch), self.assertRaisesRegex(Refused, "network release needs"):
                self.build(fetch=fetch)

    def test_the_stick_release_is_unchanged(self):
        _, record, engine = self.build(fetch=None)
        self.assertIn("--fetch-from partition --on-first-boot", engine.calls[0][-1])
        self.assertNotIn("fetch", record)


if __name__ == "__main__":
    unittest.main()
