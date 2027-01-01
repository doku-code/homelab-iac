"""The single-media stick (#1236 increment 3; the lead's decisions, comment 5488): the bundle stage behind the plan's
gate and the envelope, the bundle's checks, the trees written onto PROVLIVE and PROVDATA, the menu's launcher, the
assembly's recipe; offline with fakes, and PROVDATA's tree written for real where mke2fs and debugfs are at hand."""
import contextlib
import copy
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import yaml  # noqa: E402

from doku_proxmox_bootstrap import Refused, answer, cli, envelope, media, plan, stick  # noqa: E402
from test_generator import FIXTURE, NOW, PASSWORD, FakeRun  # noqa: E402
from test_stick import FIRST_BOOT, ISO, LIVE, Engine, sbin, settings  # noqa: E402


class KeepingEngine(Engine):
    """The fake container engine, keeping a copy of the trees mounted for the media stick before the run's directory
    is removed."""
    def __init__(self, keep, **kwargs):
        super().__init__(**kwargs)
        self.keep, self.mounts = keep, []

    def __call__(self, argv, env=None, **kwargs):
        for i, a in enumerate(argv):
            if a == "-v":
                host, inside, mode = argv[i + 1].rsplit(":", 2)
                self.mounts.append((inside, mode))
                if inside.startswith(stick.MEDIA_SOURCE):
                    shutil.copytree(host, self.keep / Path(inside).name, symlinks=True)
        return super().__call__(argv, env=env, **kwargs)


class Cli(unittest.TestCase):
    """plan, envelope, bundle, release and media-stick, as the controller runs them."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-media-stick-"))
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "cache").mkdir()
        self.source = self.dir / "cache/proxmox-ve_9.3-1.iso"
        self.source.write_bytes(ISO)
        self.live = self.dir / "cache/debian-live.iso"
        self.live.write_bytes(LIVE)
        self.site = settings()
        self.settings = self.dir / "settings.yaml"
        self.settings.write_text(yaml.safe_dump(self.site))
        self.input = self.dir / "input.json"
        self.input.write_text(json.dumps(FIXTURE))
        self.work, self.releases, self.keep = self.dir / "work", self.dir / "releases", self.dir / "kept"
        self.keep.mkdir()

    def cli(self, *args, engine=None, at=NOW):
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.dict(os.environ, {FIXTURE["secrets"]["root_password"]["key"]: PASSWORD}), \
                unittest.mock.patch.object(plan, "utcnow", lambda: at), \
                unittest.mock.patch.object(answer.subprocess, "run", FakeRun()), \
                unittest.mock.patch.object(cli, "FIRST_BOOT", self.dir / "first-boot.sh"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            (self.dir / "first-boot.sh").write_bytes(FIRST_BOOT)
            code = cli.main(list(args), run=engine or Engine())
        return code, out.getvalue(), err.getvalue()

    def common(self):
        return ["--settings", str(self.settings), "--input", str(self.input), "--workdir", str(self.work)]

    def planned(self):
        code, _, err = self.cli("plan", *self.common())
        self.assertEqual(code, 0, err)
        return json.loads((self.work / "plan.json").read_text())["digest"]

    def enveloped(self, digest, hours=24):
        code, _, err = self.cli("envelope", *self.common(), "--authorized-digest", digest, "--decision", "#1236 5488",
                                "--valid-hours", str(hours))
        self.assertEqual(code, 0, err)

    def media_stick(self, *bundles, engine=None):
        code, _, err = self.cli("release", "--settings", str(self.settings), "--workdir", str(self.releases),
                                "--source-iso", str(self.source), "--engine", "docker")
        self.assertEqual(code, 0, err)
        args = ["media-stick", "--settings", str(self.settings), "--workdir", str(self.work), "--release",
                str(self.releases / "release"), "--live-iso", str(self.live), "--engine", "docker", "--serial-console"]
        for bundle in bundles:
            args += ["--bundle", str(bundle)]
        return self.cli(*args, engine=engine or KeepingEngine(self.keep))

    def test_bundle_behind_the_gate_then_the_stick(self):
        digest = self.planned()
        code, _, err = self.cli("bundle", *self.common(), "--authorized-digest", "e" * 64)
        self.assertEqual(code, 1)
        self.assertIn("is not this plan's", err)
        code, _, err = self.cli("bundle", *self.common(), "--authorized-digest", digest)
        self.assertEqual(code, 1)
        self.assertIn("no envelope: run the envelope stage first", err)
        self.enveloped(digest)
        code, out, err = self.cli("bundle", *self.common(), "--authorized-digest", digest)
        self.assertEqual(code, 0, err)
        host = FIXTURE["host"]["hostname"]
        bundle = self.work / "bundle" / host
        self.assertEqual(sorted(p.name for p in bundle.iterdir()),
                         ["envelope.json", "input.json", "password.crypt", "settings.json"])
        self.assertEqual(oct(bundle.stat().st_mode & 0o777), "0o700")
        for path in bundle.iterdir():
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600", path.name)
            self.assertNotIn(PASSWORD, path.read_text(), path.name)
        crypt = (bundle / "password.crypt").read_text().strip()
        self.assertTrue(answer.HASH.fullmatch(crypt))
        self.assertIn(f'root-password-hashed = "{crypt}"', _answer_of(self.work, self.input, self.settings))
        self.assertNotIn(crypt, out + err, "the crypt is never printed")
        self.assertEqual(json.loads((bundle / "settings.json").read_text()), self.site)
        # The stick: the bundle on PROVDATA, the launcher and the package on PROVLIVE, no answer and no flag.
        engine = KeepingEngine(self.keep)
        code, out, err = self.media_stick(bundle, engine=engine)
        self.assertEqual(code, 0, err)
        self.assertIn(f"bundles {host}", out)
        self.assertNotIn(crypt, out + err)
        manifest = json.loads((self.work / "media-stick.json").read_text())
        self.assertEqual((manifest["armed"], manifest["answer_sha256"], manifest["plan_digest"]), (False, None, None))
        self.assertEqual(manifest["media"]["bundles"], [host])
        self.assertIn("sensitive (the root-password crypts of " + host, manifest["disposal"])
        self.assertEqual(manifest["menu_sha256"],
                         hashlib.sha256(stick.menu(self.site["live"], True, True).encode()).hexdigest())
        self.assertIn((f"{stick.MEDIA_SOURCE}/doku", "ro"), engine.mounts)
        self.assertIn((f"{stick.MEDIA_SOURCE}/datafs", "ro"), engine.mounts)
        data = self.keep / "datafs"
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["bundle", "settings.json", "stick.json"])
        self.assertEqual(json.loads((data / "stick.json").read_text())["contract"], stick.STICK_CONTRACT)
        self.assertEqual((data / "bundle" / host / "password.crypt").read_text().strip(), crypt)
        sums = (self.keep / "doku" / "SHA256SUMS").read_text()
        self.assertEqual(hashlib.sha256(sums.encode()).hexdigest(), manifest["media"]["launcher_sums_sha256"])
        self.assertIn("  ./launch\n", sums)
        self.assertIn("  ./pkg/doku_proxmox_bootstrap/media.py\n", sums)
        self.assertNotIn("__pycache__", sums)
        self.assertNotIn(".pyc", sums)
        for path in (self.work / "media-stick.json",):
            self.assertNotIn(crypt, path.read_text())

    def test_the_bundle_goes_with_its_plan_and_its_envelope(self):
        digest = self.planned()
        self.enveloped(digest)
        bundle = self.work / "bundle"
        self.assertEqual(self.cli("bundle", *self.common(), "--authorized-digest", digest)[0], 0)
        self.enveloped(digest)
        self.assertFalse(bundle.exists(), "a new envelope removes the bundle made with the earlier one")
        self.assertEqual(self.cli("bundle", *self.common(), "--authorized-digest", digest)[0], 0)
        self.assertEqual(self.cli("plan", *self.common())[0], 0)
        self.assertTrue(bundle.exists(), "the same plan made again keeps it")
        document = json.loads(self.input.read_text())
        document["host"]["timezone"] = "UTC"
        self.input.write_text(json.dumps(document))
        self.assertEqual(self.cli("plan", *self.common())[0], 0)
        self.assertFalse(bundle.exists(), "another plan removes it, with the envelope")
        self.assertFalse((self.work / "envelope.json").exists())

    def test_the_universal_stick_holds_no_credential(self):
        code, out, err = self.media_stick()
        self.assertEqual(code, 0, err)
        self.assertIn("bundles none (the universal stick: it discovers and reports only)", out)
        manifest = json.loads((self.work / "media-stick.json").read_text())
        self.assertEqual((manifest["media"]["bundles"], manifest["disposal"]), ([], "holds no answer and no secret"))
        self.assertEqual(sorted(p.name for p in (self.keep / "datafs").iterdir()), ["settings.json", "stick.json"])

    def test_an_expired_envelope_gives_no_bundle(self):
        digest = self.planned()
        self.enveloped(digest, hours=1)
        code, _, err = self.cli("bundle", *self.common(), "--authorized-digest", digest, at=NOW + datetime.timedelta(hours=2))
        self.assertEqual(code, 1)
        self.assertIn("the envelope expired", err)
        self.assertFalse((self.work / "bundle").exists())

    def test_an_envelope_of_another_plan_gives_no_bundle(self):
        """The same input, another plan (its digest recomputed, as an envelope stage for that plan would write it)."""
        digest = self.planned()
        self.enveloped(digest)
        path = self.work / "envelope.json"
        made = json.loads(path.read_text())
        made["base_plan"]["digest"] = "f" * 64
        made["digest"] = envelope.envelope_digest(made)
        path.write_text(json.dumps(made))
        code, _, err = self.cli("bundle", *self.common(), "--authorized-digest", digest)
        self.assertEqual(code, 1)
        self.assertIn("the envelope is not the authorized plan's", err)
        self.assertFalse((self.work / "bundle").exists())

    def test_a_bundle_altered_after_the_stage_is_refused_by_the_stick(self):
        digest = self.planned()
        self.enveloped(digest)
        self.assertEqual(self.cli("bundle", *self.common(), "--authorized-digest", digest)[0], 0)
        bundle = self.work / "bundle" / FIXTURE["host"]["hostname"]
        document = json.loads((bundle / "input.json").read_text())
        document["disks"][0]["role"] = "keep"
        (bundle / "input.json").write_text(json.dumps(document))
        engine = KeepingEngine(self.keep)
        code, _, err = self.media_stick(bundle, engine=engine)
        self.assertEqual(code, 1)
        self.assertIn(f"bundle {bundle.name}: deployment input refused", err)
        self.assertNotIn(f"{stick.MEDIA_SOURCE}/datafs", [m for m, _ in engine.mounts])
        self.assertFalse((self.work / "media-stick.img").exists())


def _answer_of(work, input_path, settings_path):
    """The answer file the plan renders now: the crypt the bundle holds is its."""
    site = cli.load_settings(settings_path)
    document = cli.deployment_input.check(cli.deployment_input.load(input_path), site["deployment_profiles"],
                                          site["iso"]["release"])
    with unittest.mock.patch.dict(os.environ, {FIXTURE["secrets"]["root_password"]["key"]: PASSWORD}), \
            unittest.mock.patch.object(answer.subprocess, "run", FakeRun()), \
            unittest.mock.patch.object(cli, "FIRST_BOOT", work.parent / "first-boot.sh"):
        return cli.rendered(site, document)[0]


class Bundle(unittest.TestCase):
    """check_bundle: exactly its files, its name the input's host, the envelope open now, the crypt this host's."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="doku-bundle-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.site = settings()
        self.document = copy.deepcopy(FIXTURE)
        self.site_checked = json.loads(json.dumps(self.site))
        with unittest.mock.patch.object(answer.subprocess, "run", FakeRun()):
            self.crypt = answer.hash_password(PASSWORD, answer.salt(self.document))
        self.directory = self.make()

    def make(self, name=None, document=None, crypt=None, hours=24):
        document = document or self.document
        name = name or document["host"]["hostname"]
        checked = cli.deployment_input.check(copy.deepcopy(document), self.site["deployment_profiles"],
                                             self.site["iso"]["release"])
        base = {"digest": "d" * 64, "digests": {"input": envelope.input_digest(checked)},
                "valid_until": envelope.stamp(NOW + datetime.timedelta(days=7))}
        made = envelope.build(checked, self.site["deployment_profiles"], self.site, decision="#1236 5488", created=NOW,
                              expires=NOW + datetime.timedelta(hours=hours), base_plan=base)
        directory = self.dir / name
        directory.mkdir()
        for file, value in (("input.json", document), ("envelope.json", made), ("settings.json", self.site)):
            (directory / file).write_text(json.dumps(value))
        (directory / stick.CRYPT_FILE).write_text((crypt or self.crypt) + "\n")
        return directory

    def refused(self, directory, words, at=NOW):
        with self.assertRaises(Refused) as caught:
            stick.check_bundle(directory, self.site_checked, at)
        self.assertIn(words, str(caught.exception))
        self.assertNotIn(self.crypt, str(caught.exception))

    def test_a_good_bundle(self):
        self.assertEqual(stick.check_bundle(self.directory, self.site_checked, NOW)[0], self.document["host"]["hostname"])

    def test_refusals(self):
        host = self.document["host"]["hostname"]
        self.refused(self.make(name="syn-other"), "its input is for host " + host)
        (self.directory / "extra").write_text("")
        self.refused(self.directory, "not exactly")
        (self.directory / "extra").unlink()
        (self.directory / stick.CRYPT_FILE).unlink()
        self.refused(self.directory, "not exactly")
        (self.directory / stick.CRYPT_FILE).symlink_to(self.dir / "elsewhere")
        self.refused(self.directory, "not exactly")
        (self.directory / stick.CRYPT_FILE).unlink()
        (self.directory / stick.CRYPT_FILE).write_text(self.crypt.replace(answer.salt(self.document), "A" * 16) + "\n")
        self.refused(self.directory, "is not this host's root-password crypt")
        (self.directory / stick.CRYPT_FILE).write_text(PASSWORD + "\n")
        self.refused(self.directory, "is not this host's root-password crypt")
        (self.directory / stick.CRYPT_FILE).write_text(self.crypt + "\n")
        self.refused(self.directory, "the envelope expired", at=NOW + datetime.timedelta(days=2))
        other = copy.deepcopy(self.site)
        other["live"]["sha256"] = "0" * 64
        with self.assertRaises(Refused) as caught:
            stick.check_bundle(self.directory, other, NOW)
        self.assertIn("made with other settings than this stick's", str(caught.exception))
        (self.directory / "input.json").write_text("{")
        self.refused(self.directory, "a file is not JSON")
        link = self.dir / "syn-link"
        link.symlink_to(self.make(name="syn-target", document=_renamed(self.document, "syn-target")))
        self.refused(link, "not a bundle directory")
        self.refused(self.dir / "Not_A_Host", "not a bundle directory")

    def test_a_bundle_whose_input_was_changed_after_its_envelope(self):
        document = json.loads((self.directory / "input.json").read_text())
        document["host"]["timezone"] = "UTC"
        (self.directory / "input.json").write_text(json.dumps(document))
        self.refused(self.directory, f"bundle {self.directory.name}: ")

    def test_two_bundles_of_one_host_and_the_tree(self):
        (self.dir / "box1").mkdir()
        tree, names = stick.data_tree(self.dir / "box1", self.site, [self.directory], NOW)
        self.assertEqual(names, [self.document["host"]["hostname"]])
        self.assertEqual(oct((tree / "bundle" / names[0]).stat().st_mode & 0o777), "0o700")
        for path in (tree / "bundle" / names[0]).iterdir():
            self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
        (self.dir / "box2").mkdir()
        with self.assertRaises(Refused) as caught:
            stick.data_tree(self.dir / "box2", self.site, [self.directory, self.directory], NOW)
        self.assertIn("given twice", str(caught.exception))
        # The universal stick's tree: the marker and the settings, nothing secret.
        (self.dir / "box3").mkdir()
        tree, names = stick.data_tree(self.dir / "box3", self.site, [], NOW)
        self.assertEqual((sorted(p.name for p in tree.iterdir()), names), (["settings.json", "stick.json"], []))
        # What the stick's live system reads back: the settings as JSON, the same checks as the controller's.
        self.assertEqual(cli.check_settings(json.loads((tree / "settings.json").read_text())), cli.check_settings(self.site))


def _renamed(document, name):
    other = copy.deepcopy(document)
    other["host"]["hostname"] = name
    return other


class Trees(unittest.TestCase):
    def test_the_launcher_accepts_the_tree_the_stick_stage_writes(self):
        """media_tree's SHA256SUMS is what launch.sh checks: the real launcher, a stand-in python3 for the flow."""
        box = Path(tempfile.mkdtemp(prefix="doku-media-tree-"))
        self.addCleanup(shutil.rmtree, box)
        doku, digest, size = stick.media_tree(box)
        self.assertEqual(digest, hashlib.sha256((doku / "SHA256SUMS").read_bytes()).hexdigest())
        self.assertEqual(size, sum(p.stat().st_size for p in doku.rglob("*") if p.is_file()))
        self.assertEqual(oct((doku / "launch").stat().st_mode & 0o777), "0o755")
        self.assertEqual((doku / "launch").read_bytes(), media.LAUNCHER.read_bytes())
        package = doku / "pkg" / "doku_proxmox_bootstrap"
        for name in ("media.py", "collector.py", "first-boot.sh", "tui/app.py", "tui/model.py"):
            self.assertTrue((package / name).is_file(), name)
        self.assertFalse(any(p.name == "__pycache__" or p.suffix == ".pyc" for p in doku.rglob("*")))
        bin_dir = box / "bin"
        bin_dir.mkdir()
        (bin_dir / "python3").write_text(f"#!{shutil.which('bash')}\necho ran >> \"$LOG\"\n")
        (bin_dir / "python3").chmod(0o755)
        done = subprocess.run([shutil.which("bash"), str(doku / "launch"), "--on-console"], capture_output=True, text=True,
                              timeout=120, stdin=subprocess.DEVNULL,
                              env={"PATH": f"{bin_dir}:/usr/bin:/bin", "LOG": str(box / "log"), "HOME": str(box)})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((box / "log").read_text(), "ran\n")

    def test_the_menu_starts_the_launcher(self):
        site = settings()
        text = stick.menu(site["live"], serial=True, media=True)
        (line,) = [l for l in text.splitlines() if l.startswith("  linux (loop)")]
        self.assertIn(" findiso=/live.iso " + " ".join(stick.MEDIA_PARAMETERS) + " console=", line)
        self.assertIn("console=ttyS0,115200", line)
        self.assertIn("nonetworking", line.split())  # no card up before the launcher (#1236, run 5)
        self.assertIn(f"systemd.run=/run/live/findiso/{stick.MEDIA_DIR}/launch", line)
        plain = text.replace(" " + " ".join(stick.MEDIA_PARAMETERS), "").replace(
            "  probe --part-uuid --set=doku_partuuid ($doku_disk,gpt3)\n", "")
        self.assertEqual(plain, stick.menu(site["live"], serial=True))

    def test_the_recipe_owns_the_trees_by_root(self):
        site = settings()
        parts, total = stick.layout(10 * stick.MIB, 10 * stick.MIB)
        steps = stick.assembly_script(site["stick"], parts, total, False, media=True).split(" && ")
        build, src = stick.BUILD, stick.MEDIA_SOURCE
        own = steps.index(f"chown -R 0:0 /livefs/doku {build}/datafs")
        self.assertLess(steps.index(f"cp -R {src}/doku /livefs/doku"), own)
        self.assertLess(steps.index(f"cp -R {src}/datafs {build}/datafs"), own)
        by = {p["label"]: p for p in parts}
        live = steps.index(f"mke2fs -q -t ext4 -L PROVLIVE -m 0 -E offset={by['PROVLIVE']['start'] * 512},root_owner=0:0 "
                           f"-d /livefs stick.img {by['PROVLIVE']['sectors'] // 2}k")
        data = steps.index(f"mke2fs -q -t ext4 -L PROVDATA -m 0 -E offset={by['PROVDATA']['start'] * 512},root_owner=0:0 "
                           f"-d {build}/datafs stick.img {by['PROVDATA']['sectors'] // 2}k")
        self.assertLess(own, min(live, data))
        self.assertLess(steps.index("chmod -R go-w /livefs/doku"), live)
        self.assertLess(steps.index(f"chmod -R go-rwx {build}/datafs"), data)
        self.assertNotIn("answer.toml", " ".join(steps))
        self.assertNotIn("-d /datafs", " ".join(steps), "never straight from the controller's files")
        plain = stick.assembly_script(site["stick"], parts, total, False)
        self.assertNotIn("chown -R", plain)
        self.assertNotIn(src, plain)

    def test_no_answer_flag_or_plan_on_a_media_stick(self):
        work = Path(tempfile.mkdtemp(prefix="doku-media-refuse-"))
        self.addCleanup(shutil.rmtree, work)
        for kwargs in (dict(answer_text="[global]\n"), dict(answer_text=None, armed=True),
                       dict(answer_text=None, plan={"digest": "d" * 64})):
            with self.subTest(kwargs=kwargs), self.assertRaises(Refused) as caught:
                text = kwargs.pop("answer_text")
                stick.assemble(settings(), work / "release", work / "live.iso", text, work, "media-stick", "docker",
                               Engine(), FIRST_BOOT, media=[], **kwargs)
            self.assertIn("a single-media stick holds no answer, no flag and no plan", str(caught.exception))


@unittest.skipUnless(all(sbin(t) for t in ("mke2fs", "debugfs")), "mke2fs and debugfs are needed")
class RealData(unittest.TestCase):
    """PROVDATA written for real from a tree as the stick stage writes it: the files where media.py looks for them."""
    def test_the_data_partition(self):
        box = Path(tempfile.mkdtemp(prefix="doku-media-real-"))
        self.addCleanup(shutil.rmtree, box)
        tree, _ = stick.data_tree(box, settings(), [], NOW)
        image = box / "data.img"
        env = {**os.environ, "PATH": os.environ.get("PATH", "") + ":/usr/sbin:/sbin"}
        subprocess.run([sbin("mke2fs"), "-q", "-t", "ext4", "-L", "PROVDATA", "-m", "0", "-E", "root_owner=0:0", "-d",
                        str(tree), str(image), "8m"], check=True, env=env, capture_output=True)
        listing = subprocess.run([sbin("debugfs"), "-R", "ls -l /", str(image)], capture_output=True, text=True,
                                 env=env, check=True).stdout
        for name in ("settings.json", "stick.json"):
            self.assertRegex(listing, rf"100600 .*{re.escape(name)}")
        dumped = subprocess.run([sbin("debugfs"), "-R", "cat /stick.json", str(image)], capture_output=True, text=True,
                                env=env, check=True).stdout
        self.assertEqual(json.loads(dumped)["contract"], stick.STICK_CONTRACT)
        self.assertEqual(media.SETTINGS_FILE, "settings.json")


if __name__ == "__main__":
    unittest.main()
